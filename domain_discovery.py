"""Suggest organization domains from Brave results; never save or enrich automatically."""
import ipaddress
import re
from urllib.parse import urlsplit

import sources

_STOP = set('the of and for in a an ltd limited private pvt inc llc llp corp corporation plc'.split())
_UNKNOWN = {'unknown', 'unknown company', 'unverified company', 'not known', 'confidential', 'n a', 'na'}
_BLOCKED = set('linkedin.com lnkd.in facebook.com instagram.com x.com twitter.com youtube.com wikipedia.org indeed.com naukri.com glassdoor.com foundit.in crunchbase.com apollo.io zoominfo.com google.com bing.com justdial.com indiamart.com tradeindia.com tendersontime.com tenderdetail.com gem.gov.in eprocure.gov.in etenders.gov.in medium.com reddit.com github.com wordpress.com blogspot.com greenhouse.io lever.co myworkdayjobs.com gmail.com outlook.com yahoo.com'.split())
_RESERVED = set('localhost local internal invalid test example onion home lan arpa alt'.split())
_LABEL = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')


def _words(value):
    return re.findall(r'[a-z0-9]+', str(value or '').lower())


def _host(url):
    try:
        p = urlsplit(str(url or ''))
        if p.scheme not in ('http', 'https') or p.username or p.password or p.port not in (None, 443 if p.scheme == 'https' else 80):
            return ''
        host = (p.hostname or '').lower().rstrip('.')
        if host.startswith('www.'):
            host = host[4:]
        try:
            ipaddress.ip_address(host)
            return ''
        except ValueError:
            pass
        labels = host.split('.')
        if len(host) > 253 or len(labels) < 2 or labels[-1] in _RESERVED or not labels[-1].isalpha() or not all(_LABEL.fullmatch(x) for x in labels):
            return ''
        if any(host == d or host.endswith('.' + d) for d in _BLOCKED):
            return ''
        return host
    except (TypeError, ValueError):
        return ''


def suggest(company):
    raw = ' '.join(_words(company))
    words = [w for w in _words(company) if w not in _STOP]
    if raw in _UNKNOWN or not words or not 3 <= len(raw) <= 180:
        return []
    acronym = ''.join(w[0] for w in words) if len(words) >= 3 else ''
    results = sources.web_search('"' + raw + '" official website', freshness=None, count=10)
    ranked = {}
    for result in results[:10]:
        host = _host(result.get('url'))
        if not host:
            continue
        title = set(_words(result.get('title')))
        snippet = set(_words(result.get('snippet')))
        stem = ''.join(_words(host.split('.')[0]))
        title_match = all(w in title for w in words)
        full_evidence = all(w in title | snippet for w in words)
        host_match = stem == ''.join(words) or bool(acronym and stem == acronym) or (len(stem) >= 4 and stem in words)
        # Acronym-style official sites can have a short title and the full name in their snippet.
        acronym_evidence = len(words) >= 3 and len(stem) >= 4 and stem.upper() in re.findall(r'\b[A-Z]{4,12}\b', str(result.get('title') or '')) and full_evidence
        if not ((title_match and host_match) or acronym_evidence):
            continue
        rank = 3 if host_match and title_match else 2
        ranked[host] = max(rank, ranked.get(host, 0))
    return sorted(ranked, key=lambda h: (-ranked[h], h))[:3]
