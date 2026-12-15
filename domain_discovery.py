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
_HOME_PATHS = {'', '/', '/home', '/index.html', '/index.aspx'}

# Exact organization names, with the public directory that lists each site.
_DIRECTORY_SITES = {
    'csir ccmb': ('https://www.ccmb.res.in/', 'https://www.csir.res.in/en/csir-laboratoriesinstitutes-contacts-details'),
    'housing and urban planning department uttar pradesh': (
        'https://awas.upsdc.gov.in/Home', 'https://agra.nic.in/departments/'),
}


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


def directory_match(company):
    record = _DIRECTORY_SITES.get(' '.join(_words(company)))
    if not record:
        return None
    url, evidence = record
    return {'domain': _host(url), 'title': company, 'url': url,
            'snippet': 'Listed in an official organization directory.',
            'confidence': 'high', 'evidence_url': evidence}


def lookup(company):
    """Return evidence-ranked candidates. Strong matches are heuristic, not ownership proof."""
    raw = ' '.join(_words(company))
    words = [w for w in _words(company) if w not in _STOP]
    if raw in _UNKNOWN or not words or not 3 <= len(raw) <= 180:
        return []
    acronym = ''.join(w[0] for w in words) if len(words) >= 3 else ''
    # For names like CSIR CCMB, the last distinctive acronym identifies the unit.
    short_units = len(words) > 1 and all(2 <= len(w) <= 7 for w in words)
    results = sources.web_search(raw + ' official website', freshness=None, count=10)
    ranked = {}
    for result in results[:10]:
        host = _host(result.get('url'))
        if not host:
            continue
        title_text = str(result.get('title') or '')[:240]
        snippet_text = str(result.get('snippet') or '')[:500]
        title = set(_words(title_text))
        snippet = set(_words(snippet_text))
        stem = ''.join(_words(host.split('.')[0]))
        title_match = all(w in title for w in words)
        full_evidence = all(w in title | snippet for w in words)
        compact = ''.join(words)
        exact_host = stem == compact or bool(acronym and stem == acronym)
        unit_host = short_units and stem == words[-1] and len(stem) >= 4
        # A parent acronym (e.g. CSIR) must not be assigned to a named unit (CCMB).
        if short_units and stem in words[:-1] and stem != words[-1]:
            continue
        acronym_evidence = len(words) >= 3 and len(stem) >= 4 and stem.upper() in re.findall(r'\b[A-Z]{4,12}\b', title_text) and full_evidence
        name_in_title = title_match or (full_evidence and bool(title.intersection(words)))
        if not ((name_in_title and (exact_host or unit_host)) or acronym_evidence):
            continue
        p = urlsplit(result['url'])
        strong = bool(p.scheme == 'https' and name_in_title and (exact_host or unit_host)
                      and len(stem) >= 4 and p.path.lower().rstrip('/') in _HOME_PATHS)
        candidate = {'domain': host, 'title': title_text, 'snippet': snippet_text,
                     'url': p.scheme + '://' + host + (p.path or '/'),
                     'confidence': 'high' if strong else 'review'}
        score = 2 if strong else 1
        if host not in ranked or score > ranked[host][0]:
            ranked[host] = (score, candidate)
    return [item[1] for item in sorted(ranked.values(), key=lambda item: (-item[0], item[1]['domain']))[:3]]


def suggest(company):
    """Compatibility with the old contact lookup response."""
    return [c['domain'] for c in lookup(company)]


def unique_high(candidates):
    """Allow one strong site and its subdomains, but keep competing sites for review."""
    strong = [candidate['domain'] for candidate in candidates if candidate['confidence'] == 'high']
    if len(strong) != 1:
        return ''
    domain = strong[0]
    if any(c['domain'] != domain and not c['domain'].endswith('.' + domain) for c in candidates):
        return ''
    return domain
