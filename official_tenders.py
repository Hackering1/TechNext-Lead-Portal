"""Read open procurement notices from first-party public feeds and listings."""
import http.client
import json
import re
from datetime import datetime, timedelta, timezone
from itertools import islice
from urllib.parse import urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

import agent
import config
import domain_discovery
import qualification
import store

DPO_FEED = "https://www.digitalpolicy.gov.hk/open_data/tender/en/index.data.json"
DPO_PATH = "/en/our_work/digital_infrastructure/business_window/tender_eoi_rfp/"
DPO_LIST = "https://www.digitalpolicy.gov.hk" + DPO_PATH
RAJASTHAN_LIST = "https://doitc.rajasthan.gov.in/"
UK_FEED = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
WB_FEED = "https://search.worldbank.org/api/v2/procnotices"
WB_NOTICE = "https://projects.worldbank.org/en/projects-operations/procurement-detail/"
DPO_LABEL = "Hong Kong Digital Policy Office"
RAJASTHAN_LABEL = "Rajasthan DOIT&C"
UK_LABEL = "UK Find a Tender"
WB_LABEL = "World Bank procurement"
SOURCE_LABELS = (RAJASTHAN_LABEL, WB_LABEL, UK_LABEL, DPO_LABEL)
PROJECT_TERMS = re.compile(
    r"\b(?:data (?:engineering|analytics|warehouse|platform|migration|management)"
    r"|business intelligence|power bi|analytics platform|public cloud|cloud (?:services|migration|hosting|platform)"
    r"|(?:it|software development|technical) (?:staffing|manpower|resource augmentation)"
    r"|(?:it|information technology) (?:managed services|support services|consulting|consultancy)"
    r"|managed it services|(?:application|software) (?:development|maintenance|support)"
    r"|staff augmentation|staffing services|manpower outsourcing|workforce outsourcing"
    r"|business process outsourcing|bpo services|(?:contact|call) cent(?:er|re)|back[- ]office (?:services|support)"
    r"|recruitment process outsourcing|web development|UI/UX"
    r"|(?:development|implementation) of .{0,100}(?:portal|software platform)"
    r"|software implementation|software engineering|ERP implementation|enterprise resource planning"
    r"|(?:design|development|implementation|modernization|modernisation|upgrade|maintenance|integration) of .{0,90}(?:information system|digital platform|data system|management system|database|software|web portal)"
    r"|(?:information system|digital platform|management information system|database|software application) (?:development|implementation|maintenance|integration|modernization|modernisation))\b", re.I,
)
RAJASTHAN_CLOSING = re.compile(r"(\d{2}/\d{2}/\d{4})\s+(\d{2}:\d{2})\s*$")
RAJASTHAN_BID_START = re.compile(
    r"\b(?:start date of submission of bid|bid submission start date)\s*:?\s*(\d{2}[/.-]\d{2}[/.-]\d{4})",
    re.I,
)
NOTICE_ID = re.compile(r"\d{6}-\d{4}")


def enabled():
    return config.flag("OFFICIAL_TENDER_DISCOVERY", config.flag("RENDER") and config.flag("RENDER_STAGING", True))


def _read_json(reader, url, limit):
    final, headers, body = reader.public_response(url, limit)
    if urlsplit(final).hostname != urlsplit(url).hostname or "json" not in headers.get("content-type", "").lower():
        raise ValueError("Unexpected tender feed response")
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected tender feed format")
    return payload


def parse_instant(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _official_link(url, host, path_prefix):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc.lower() == host
            and parts.path.lower().startswith(path_prefix.lower()))


def _hk_links(reader):
    try:
        items = _read_json(reader, DPO_FEED, 128_000)["eoi-rfi-rfp"]
        if not isinstance(items, list):
            raise ValueError("Unexpected Hong Kong tender index")
    except (KeyError, ValueError, OSError, http.client.HTTPException):
        from bs4 import BeautifulSoup

        final, headers, body = reader.public_response(DPO_LIST, 512_000)
        if not _official_link(final, "www.digitalpolicy.gov.hk", DPO_PATH) or "html" not in headers.get("content-type", "").lower():
            raise ValueError("Unexpected Hong Kong tender listing")
        soup = BeautifulSoup(body, "html.parser")
        for link in soup.select('a[href*="tender_"]', limit=90):
            title = link.get_text(" ", strip=True)
            url = urljoin(final, link["href"])
            if PROJECT_TERMS.search(title) and _official_link(url, "www.digitalpolicy.gov.hk", DPO_PATH + "tender_"):
                yield title, url
        return

    # The publisher supplies both complete records and single-field objects in one array.
    current_title = ""
    for item in items[:90]:
        if not isinstance(item, dict):
            continue
        if item.get("topic"):
            current_title = str(item["topic"]).strip()
        if item.get("resource"):
            url = str(item["resource"])
            if current_title and PROJECT_TERMS.search(current_title) and _official_link(
                    url, "www.digitalpolicy.gov.hk", DPO_PATH + "tender_"):
                yield current_title, url
            current_title = ""


def _rajasthan_links(reader, now):
    from bs4 import BeautifulSoup

    final, headers, body = reader.public_response(RAJASTHAN_LIST, 2_000_000)
    if not _official_link(final, "doitc.rajasthan.gov.in", "/") or "html" not in headers.get("content-type", "").lower():
        raise ValueError("Unexpected Rajasthan listing response")
    soup = BeautifulSoup(body, "html.parser")
    for link in soup.select('a[href*="TenderDetails.aspx" i]', limit=80):
        title = " ".join(link.stripped_strings)
        url = urljoin(final, link["href"])
        date = RAJASTHAN_CLOSING.search(title)
        if not date or not PROJECT_TERMS.search(title) or not _official_link(
                url, "doitc.rajasthan.gov.in", "/TenderDetails.aspx"):
            continue
        try:
            closing = datetime.strptime(" ".join(date.groups()), "%d/%m/%Y %H:%M").replace(
                tzinfo=ZoneInfo("Asia/Kolkata")
            )
        except ValueError:
            continue
        if closing > now:
            yield title[:date.start()].strip(), url, closing


def _web_notice(reader, title, url, company, domain, now, closing=None):
    # Rajasthan's current detail page carries the amended dates. Avoid replacing it with an older RFP.
    notice = reader.read(url, follow_pdf=closing is None)
    if not notice or urlsplit(notice["url"]).hostname != urlsplit(url).hostname:
        return None
    text = notice["text"]
    if agent.CLOSED_NOTICE_RE.search(text):
        return None
    deadline = agent.notice_deadline(text)
    if not deadline or deadline < now.date().isoformat():
        return None
    if closing:
        # Listing and original notice must agree before this is treated as open.
        if deadline != closing.date().isoformat():
            return None
        if start := RAJASTHAN_BID_START.search(text):
            if (day := agent._parse_date(start[1].replace(".", "/"))) and day > now.astimezone(closing.tzinfo).date().isoformat():
                return None
    primary, _, amendment = text.partition("\n\nOfficial amendment\n")
    contact = agent.notice_contact(primary, designated_only=True)
    if amendment:
        supplement = agent.notice_contact(amendment, designated_only=True)
        for channel in ("email", "phone"):
            if supplement.get(channel):
                contact.setdefault(channel, supplement[channel])
    return {
        "company": company, "domain": domain, "title": title, "requirement": title,
        "url": url, "notice": notice, "deadline": deadline, "closes_at": closing,
        "contact": contact,
    }


def _party_contact(party):
    point = party.get("contactPoint") or {}
    contact = {}
    name = str(point.get("name") or "").strip()[:120]
    email = str(point.get("email") or "").strip()
    phone = str(point.get("telephone") or "").strip()
    if name:
        key = "office" if re.search(r"\b(?:team|office|department|division|desk|unit|branch|authority|services)\b", name, re.I) else "name"
        contact[key] = name
    if agent.EMAIL_RE.fullmatch(email) and email.split("@")[0].lower() not in ("noreply", "no-reply"):
        contact["email"] = email
    if len(phone) <= 50 and 7 <= sum(c.isdigit() for c in phone) <= 15:
        contact["phone"] = phone
    return contact


def _uk_notice(release, now):
    tender = release.get("tender") or {}
    title = str(tender.get("title") or "").strip()
    description = str(tender.get("description") or "").strip()
    period = tender.get("tenderPeriod") or {}
    end = parse_instant(period.get("endDate"))
    start = parse_instant(period.get("startDate"))
    notice_id = str(release.get("id") or "")
    release_id = str(release.get("ocid") or "")
    buyer = tender.get("procuringEntity") or release.get("buyer") or {}
    if (tender.get("status") != "active" or (start and start > now) or not end or end <= now
            or not NOTICE_ID.fullmatch(notice_id) or not release_id or not buyer.get("name")
            or not PROJECT_TERMS.search(title + "\n" + description[:600])):
        return None
    party = next((p for p in release.get("parties", []) if p.get("id") and p["id"] == buyer.get("id")), {})
    url = f"https://www.find-tender.service.gov.uk/Notice/{notice_id}"
    website = (party.get("details") or {}).get("url") or ""
    return {
        "company": str(buyer["name"]).strip(), "domain": domain_discovery._host(website),
        "title": title, "requirement": " ".join((description or title).split())[:300],
        "url": url, "notice": {"format": "feed", "url": url, "text": description or title},
        "deadline": end.date().isoformat(),
        "closes_at": end, "contact": _party_contact(party), "identity": f"fts:{release_id}",
    }


_WB_TYPES = frozenset({
    "invitation for bids", "request for bids", "request for expressions of interest",
    "request for expression of interest", "invitation for prequalification",
    "request for proposals", "request for quotations", "invitation for quotations",
})
_WB_ID = re.compile(r"OP\d{6,12}", re.I)
_WB_INDIVIDUAL = re.compile(r"\b(?:individual consultant(?:s| selection)?|individual expert|individual specialist)\b", re.I)
_WB_QUERIES = (
    '"software development" OR "information system" OR "digital platform" OR "ERP implementation"',
    '"data analytics" OR "data management" OR "business intelligence" OR "software implementation"',
    '"staff augmentation" OR "IT staffing" OR "staffing services" OR "recruitment process outsourcing" OR "IT services"',
)


def _plain_html(value):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(str(value or "")[:180000], "html.parser")
    for tag in soup.select("script,style,noscript"):
        tag.decompose()
    return soup.get_text("\n", strip=True)[:8000]


def _wb_notice(record, now):
    if not isinstance(record, dict):
        return None
    notice_id = str(record.get("id") or "")
    title = str(record.get("bid_description") or "").strip()
    company = str(record.get("contact_organization") or "").strip()
    country = str(record.get("project_ctry_name") or record.get("contact_ctry_name") or "").strip()
    method = str(record.get("procurement_method_name") or "")
    code = str(record.get("procurement_method_code") or "").upper()
    group = str(record.get("procurement_group") or record.get("procurement_group_code") or "").upper()
    deadline_value = str(record.get("submission_deadline_date") or record.get("submission_date") or "")
    end = parse_instant(deadline_value)
    if not end:
        try:
            end = datetime.strptime(deadline_value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    # This API may publish a date without a trustworthy local time zone; treat
    # the entire closing day conservatively rather than claim that bidding is open.
    if (not _WB_ID.fullmatch(notice_id) or not title or not company
            or str(record.get("notice_status") or "").casefold() != "published"
            or str(record.get("notice_type") or "").casefold() not in _WB_TYPES
            or str(record.get("notice_lang_name") or "").casefold() != "english"
            or end.date() <= now.date() or code in {"INDV", "IC", "ICS", "DS", "SSS"}
            or group in {"CW", "WORKS"} or _WB_INDIVIDUAL.search(method + " " + title)):
        return None
    original = _plain_html(record.get("notice_text"))
    if (not original or not PROJECT_TERMS.search(title)
            or qualification.hard_rejection(title, scope_text=title)
            or agent.CLOSED_NOTICE_RE.search(original)):
        return None
    # Expression-of-interest notices also recruit individuals; require affirmative
    # supplier/firm language rather than assume that every consulting request is B2B.
    if ("expression" in str(record.get("notice_type")).casefold()
            and not re.search(r"\b(?:consulting firms?|consultancy firms?|eligible firms?|qualified firms?|companies|service providers?|firms? (?:are |to |with |must ))\b", original, re.I)):
        return None
    contact = _party_contact({"contactPoint": {
        "name": record.get("contact_name"), "email": record.get("contact_email"),
        "telephone": record.get("contact_phone_no"),
    }})
    url = WB_NOTICE + notice_id.upper()
    website = str(record.get("contact_website") or record.get("contact_website_url") or "")
    return {
        "company": company, "domain": domain_discovery._host(website), "title": title,
        "requirement": title[:300], "location": country,
        "url": url, "notice": {"format": "feed", "url": url, "text": original},
        "deadline": end.date().isoformat(), "contact": contact,
        "identity": "worldbank:" + notice_id.upper(),
    }


def _wb_releases(reader, now):
    """Official open-data API, bounded rotating keyword searches.

    Use the documented public data feed, never a logged-in or scraped social feed.
    Verify every returned record independently of the search filters.
    """
    offset = int(store.kv_get("wb_query_cursor", "0")) % len(_WB_QUERIES)
    seen = set()
    for delta in range(len(_WB_QUERIES)):
        index = (offset + delta) % len(_WB_QUERIES)
        # Cursor advances even if the caller reaches its per-source intake cap.
        store.kv_set("wb_query_cursor", str(index + 1))
        for page in range(2):
            url = WB_FEED + "?" + urlencode({
                "format": "json", "rows": 40, "os": page * 40,
                "srt": "noticedate desc,id asc", "qterm": _WB_QUERIES[index],
                "deadline_strdate": (now + timedelta(days=1)).date().isoformat(),
            })
            final, headers, body = reader.public_response(url, 5_000_000)
            if not _official_link(final, "search.worldbank.org", "/api/v2/procnotices"):
                raise ValueError("Unexpected World Bank API origin")
            payload = json.loads(body)
            records = payload.get("procnotices") if isinstance(payload, dict) else None
            # The API may return an array or a notice-id-keyed map.
            if isinstance(records, dict):
                records = list(records.values())
            if not isinstance(records, list) or len(records) > 40:
                raise ValueError("Invalid World Bank procurement response")
            for record in records:
                lead = _wb_notice(record, now)
                if lead and lead["identity"] not in seen:
                    seen.add(lead["identity"])
                    yield lead
            if len(records) < 40:
                break


def _uk_releases(reader, now):
    seen = set()
    backfill = int(store.kv_get("uk_backfill_cursor", "0")) % 14
    # Recent 48 hours on each run; then one rotating two-day historical window.
    windows = [(now-timedelta(days=2), now),
               (now-timedelta(days=4+backfill*2), now-timedelta(days=2+backfill*2))]
    store.kv_set("uk_backfill_cursor", str(backfill+1))
    for start, end in windows:
        url = UK_FEED + "?" + urlencode({
            "updatedFrom": start.strftime("%Y-%m-%dT%H:%M:%S"),
            "updatedTo": end.strftime("%Y-%m-%dT%H:%M:%S"), "stages": "tender", "limit": 70})
        for _ in range(2):
            payload = _read_json(reader, url, 3_000_000)
            for release in payload.get("releases", []):
                identity = release.get("ocid")
                if not identity or identity in seen:
                    continue
                if notice := _uk_notice(release, now):
                    seen.add(identity)
                    yield notice
            candidate = (payload.get("links") or {}).get("next") or ""
            candidate = urljoin(UK_FEED, candidate) if candidate else ""
            if not candidate or candidate == url or not _official_link(
                    candidate, "www.find-tender.service.gov.uk", "/api/1.0/ocdsReleasePackages"):
                break
            url = candidate


def read_source(label, reader, now):
    if label == WB_LABEL:
        yield from _wb_releases(reader, now)
    elif label == UK_LABEL:
        yield from _uk_releases(reader, now)
    elif label == DPO_LABEL:
        for title, url in islice(_hk_links(reader), 6):
            if item := _web_notice(reader, title, url, "Hong Kong Digital Policy Office", "digitalpolicy.gov.hk", now):
                yield item
    elif label == RAJASTHAN_LABEL:
        for title, url, closing in islice(_rajasthan_links(reader, now), 6):
            if item := _web_notice(reader, title, url, "Rajasthan Department of IT & Communication",
                                   "doitc.rajasthan.gov.in", now, closing):
                if re.search(r"/RISL/", item["notice"]["text"], re.I):
                    item["company"] = "RajCOMP Info Services Limited (RISL)"
                    item["domain"] = "risl.rajasthan.gov.in"
                yield item
