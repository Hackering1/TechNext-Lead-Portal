"""Lead sources: Brave Search API, public web pages (robots.txt respected), Apollo API.

LinkedIn pages are never fetched. LinkedIn posts reach the portal as search-result
snippets (from the search API), authorized provider feeds or authorized imports.
"""
import re
from html import unescape
import ipaddress
import socket
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

import config

UA = "TechNextPortal/1.0 (+https://www.technnext.com)"
_robots = {}
_last_fetch = [0.0]


def is_linkedin(url):
    try:
        host=(urlparse(url or '').hostname or '').lower().rstrip('.')
        return host=='linkedin.com' or host.endswith('.linkedin.com') or host=='lnkd.in' or host.endswith('.lnkd.in')
    except ValueError: return True


def is_linkedin_post(url):
    """Accept actual post permalinks, not member profiles or company landing pages."""
    try:
        p = urlparse(url or "")
        host = (p.hostname or "").lower().rstrip(".")
        return bool(p.scheme == "https" and (host == "linkedin.com" or host.endswith(".linkedin.com"))
                    and not p.username and not p.password and p.port in (None, 443)
                    and (p.path.startswith("/posts/") or p.path.startswith("/feed/update/"))
                    and re.search(r"(?:activity-|share-|ugcPost-|urn:li:(?:activity|share|ugcPost):)\d+(?:[-/]|$)", p.path, re.I))
    except (ValueError, TypeError):
        return False


# Vacancy aggregators and applicant-tracking platforms are not buyer sources.
JOB_BOARD_HOSTS = frozenset({
    "naukri.com", "naukri.in", "indeed.com", "indeed.co.in", "indeed.co.uk",
    "foundit.in", "foundit.com", "foundit.sg", "foundit.my", "monster.com",
    "monsterindia.com", "glassdoor.com", "glassdoor.co.in", "shine.com",
    "timesjobs.com", "internshala.com", "ziprecruiter.com", "careerbuilder.com",
    "simplyhired.com", "dice.com", "wellfound.com", "talent.com", "jobrapido.com",
    "jooble.org", "cutshort.io", "iimjobs.com", "hirist.com", "freshersworld.com",
    "apna.co", "workindia.in", "jobstreet.com", "jobsdb.com", "seek.com.au",
    "greenhouse.io", "myworkdayjobs.com", "lever.co", "smartrecruiters.com",
    "ashbyhq.com", "bamboohr.com", "recruitee.com", "workable.com",
})
JOB_BOARD_LABELS = frozenset({
    "naukri", "naukri vacancies", "indeed", "indeed vacancies", "foundit",
    "foundit vacancies", "monster", "glassdoor", "shine", "timesjobs",
    "internshala", "linkedin jobs", "linkedin hiring posts", "job board",
})


def is_job_board(url="", source=""):
    if (source or "").strip().casefold() in JOB_BOARD_LABELS:
        return True
    try:
        p = urlparse(url or "")
        host = (p.hostname or "").lower().rstrip(".")
        return (any(host == domain or host.endswith("." + domain) for domain in JOB_BOARD_HOSTS)
                or (is_linkedin(url) and bool(re.match(r"^/jobs?(?:/|$)", p.path, re.I))))
    except (ValueError, TypeError):
        return False


def public_url(url):
    try:
        p=urlparse(url); host=p.hostname
        if p.scheme not in ('http','https') or not host or p.username or p.password or is_linkedin(url) or p.port not in (None,80,443): return False
        ips=socket.getaddrinfo(host,p.port or (443 if p.scheme=='https' else 80),type=socket.SOCK_STREAM)
        return bool(ips) and all(ipaddress.ip_address(x[4][0]).is_global for x in ips)
    except (ValueError,OSError): return False


# ------------------------------------------------------------------ search
def web_search(query, freshness="pw", count=20, *, extra_snippets=False, country=None):
    """Brave Search API. Returns [{title, url, snippet}]."""
    key = config.get("BRAVE_API_KEY")
    if not key:
        raise RuntimeError("BRAVE_API_KEY is not set")
    r = requests.get(
        "https://api.search.brave.com/res/v1/web/search",
        params={"q": query, "count": count, **({"freshness": freshness} if freshness else {}),
                **({"country": country} if country in ("IN", "ALL", "US") else {}),
                **({"extra_snippets": "true"} if extra_snippets else {})},
        headers={"X-Subscription-Token": key, "Accept": "application/json"},
        timeout=25,
    )
    r.raise_for_status()
    out = []
    for x in r.json().get("web", {}).get("results", []):
        clean = lambda value: unescape(re.sub(r"<[^>]+>", "", value))
        out.append({
            "title": clean(x.get("title", "")),
            "url": x.get("url", ""),
            "snippet": clean(x.get("description", "")),
            **({"extra_snippets": [clean(value) for value in x.get("extra_snippets") or [] if isinstance(value, str)]}
               if extra_snippets else {}),
        })
    return out


# ------------------------------------------------------------------ public pages
def _allowed(url):
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    rp = _robots.get(base)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = requests.get(base + "/robots.txt", headers={"User-Agent": UA}, timeout=8, allow_redirects=False)
            rp.parse(r.text.splitlines() if r.status_code == 200 else ([] if r.status_code == 404 else ["User-agent: *", "Disallow: /"]))
        except Exception:
            rp.parse(["User-agent: *", "Disallow: /"])  # cannot read robots, stay out
        _robots[base] = rp
    return rp.can_fetch(UA, url)


def fetch_page(url, max_chars=15000):
    """Plain-text body of a public page, or '' if not allowed / not reachable."""
    if not url or not public_url(url):
        return ""
    try:
        if not _allowed(url):
            return ""
        wait = 1.0 - (time.time() - _last_fetch[0])
        if wait > 0:
            time.sleep(wait)
        _last_fetch[0] = time.time()
        r = requests.get(url, headers={"User-Agent": UA}, timeout=12, allow_redirects=False, stream=True)
        ctype = r.headers.get("content-type", "")
        if r.status_code != 200 or "html" not in ctype and "text" not in ctype:
            r.close()
            return ""
        with r:
            html = next(r.iter_content(chunk_size=400000), b"").decode(r.encoding or "utf-8", errors="replace")
        html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
        text = re.sub(r"<[^>]+>", " ", html)
        return re.sub(r"\s+", " ", text).strip()[:max_chars]
    except Exception:
        return ""


# ------------------------------------------------------------------ Apollo
def _apollo_headers():
    key = config.get("APOLLO_API_KEY")
    if not key:
        raise RuntimeError("APOLLO_API_KEY is not set")
    return {"x-api-key": key, "accept": "application/json", "Cache-Control": "no-cache"}


def apollo_find_people(domain, titles, per_page=5):
    """People search. Apollo returns no emails here; call apollo_enrich for that."""
    r = requests.post(
        "https://api.apollo.io/api/v1/mixed_people/api_search",
        params={"person_titles[]": titles, "q_organization_domains_list[]": [domain],
                "per_page": per_page, "page": 1},
        headers=_apollo_headers(), timeout=25,
    )
    r.raise_for_status()
    out = []
    for p in r.json().get("people", []):
        out.append({
            "id": p.get("id"),
            "first_name": p.get("first_name") or "",
            "last_name": p.get("last_name") or p.get("last_name_obfuscated") or "",
            "title": p.get("title") or "",
        })
    return out


def apollo_enrich(person_id=None, first_name=None, last_name=None, domain=None):
    """Spends Apollo credits. Returns {email, first_name, last_name, title} or {}."""
    params = {"reveal_personal_emails": "false"}
    if person_id:
        params["id"] = person_id
    if first_name:
        params["first_name"] = first_name
    if last_name:
        params["last_name"] = last_name
    if domain:
        params["domain"] = domain
    r = requests.post("https://api.apollo.io/api/v1/people/match", params=params,
                      headers=_apollo_headers(), timeout=25)
    r.raise_for_status()
    p = r.json().get("person") or {}
    email = p.get("email") or ""
    if "not_unlocked" in email:
        email = ""
    return {"email": email, "first_name": p.get("first_name") or "",
            "last_name": p.get("last_name") or "", "title": p.get("title") or ""}
