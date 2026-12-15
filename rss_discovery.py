"""Read configured Google Alerts Atom feeds without credentials, arbitrary fetching or redirects."""
import html
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, parse_qs

import requests
import config

FEEDS = (
    ('Vendor empanelment', 'RSS_VENDOR_EMPANELMENT'),
    ('Staffing partnerships', 'RSS_STAFFING_PARTNERSHIPS'),
    ('Vendor onboarding', 'RSS_VENDOR_ONBOARDING'),
    ('Recruitment vendors', 'RSS_RECRUITMENT_VENDORS'),
    ('LinkedIn opportunities', 'RSS_LINKEDIN_OPPORTUNITIES'),
    ('Data engineering', 'RSS_DATA_ENGINEERING'),
    ('Power BI', 'RSS_POWER_BI'),
    ('IT manpower tenders', 'RSS_IT_MANPOWER_TENDERS'),
    ('Data analytics', 'RSS_DATA_ANALYTICS'),
    ('Technology partnerships', 'RSS_TECHNOLOGY_PARTNERSHIPS'),
)
FALLBACK_QUERIES = {
    'Vendor empanelment': '("vendor empanelment" OR "empanelment of agencies") ("IT services" OR manpower OR analytics)',
    'Staffing partnerships': '("staffing partner" OR "staffing vendor") ("data engineering" OR "IT staffing" OR cloud)',
    'Vendor onboarding': '("vendor onboarding" OR "vendor registration") ("IT staffing" OR "IT services") (tender OR procurement OR partner)',
    'Recruitment vendors': '("recruitment vendor" OR "recruitment agency") (empanelment OR tender OR partnership) (IT OR technology)',
    'LinkedIn opportunities': 'site:linkedin.com/posts ("staffing partner" OR empanelment OR "C2C") ("data engineer" OR "Power BI" OR cloud)',
    'Data engineering': '("data engineering" OR "data platform") (tender OR RFP OR "staffing vendor" OR procurement)',
    'Power BI': '"Power BI" (tender OR RFP OR "staffing partner" OR implementation)',
    'IT manpower tenders': '("IT manpower" OR "technical manpower") (tender OR RFP OR empanelment)',
    'Data analytics': '("data analytics" OR "business intelligence") (tender OR RFP OR procurement)',
    'Technology partnerships': '("technology partner" OR "implementation partner") (analytics OR cloud OR data) (tender OR RFP OR empanelment)',
}
ATOM = '{http://www.w3.org/2005/Atom}'
MAX_BYTES = 512 * 1024


def valid_feed(url):
    # The private feed token is never logged or returned to the browser.
    return bool(re.fullmatch(r'https://www\.google\.com/alerts/feeds/[0-9]{1,32}/[0-9]{1,32}', url or ''))


def configured():
    return [(label, config.get(key).strip()) for label, key in FEEDS
            if config.flag('GOOGLE_ALERTS_ENABLED') and valid_feed(config.get(key).strip())]


def status():
    enabled = config.flag('GOOGLE_ALERTS_ENABLED')
    feeds = []
    for label, key in FEEDS:
        url = config.get(key).strip()
        valid = valid_feed(url)
        feeds.append({'label': label, 'setting': key, 'configured': valid, 'invalid': bool(url) and not valid})
    return {'enabled': enabled, 'configured': sum(feed['configured'] for feed in feeds) if enabled else 0,
            'total': len(feeds), 'sources': feeds}


def _clean(text):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]*>', ' ', html.unescape(text or ''))).strip()


def _link(url):
    try:
        p = urlsplit(url)
        if p.scheme == 'https' and p.hostname in ('www.google.com', 'google.com') and p.path == '/url':
            q = parse_qs(p.query)
            url = (q.get('url') or q.get('q') or [''])[0]
            p = urlsplit(url)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.port not in (None,80,443):
            return ''
        # Source links are displayed and analyzed as text only, never fetched here.
        if len(url) > 2048 or not re.fullmatch(r'[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}', p.hostname):
            return ''
        if p.hostname.lower().split('.')[-1] in ('local','localhost','internal','test','invalid','example','onion','lan','home'):
            return ''
        return url
    except (ValueError, TypeError):
        return ''


def parse(data, limit=20, *, stats=None):
    if len(data) > MAX_BYTES:
        raise ValueError('Feed exceeds size limit')
    # Only UTF-8 accepted; reject DTD/entity declarations before parsing.
    text = data.decode('utf-8-sig')
    if '\x00' in text or re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.I):
        raise ValueError('Unsupported XML declaration')
    root = ET.fromstring(text)
    if root.tag != ATOM + 'feed':
        raise ValueError('Expected Google Alerts Atom feed')
    entries = root.findall(ATOM + 'entry')
    if stats is not None:
        stats['entries'] = len(entries)
    out, seen = [], set()
    for entry in entries:
        alternate_links = (_link(link.get('href', '')) for link in entry.findall(ATOM + 'link')
                           if link.get('rel', 'alternate') == 'alternate')
        url = next(filter(None, alternate_links), '')
        title = _clean(entry.findtext(ATOM+'title'))[:300]
        summary = _clean(entry.findtext(ATOM+'content') or entry.findtext(ATOM+'summary'))[:3000]
        if not url or url in seen or len(title+' '+summary) < 15:
            continue
        seen.add(url)
        out.append({'url':url, 'title':title, 'snippet':summary})
        if len(out) >= max(1,min(20,limit)):
            break
    return out


def fetch(url, *, stats=None):
    if not valid_feed(url):
        raise ValueError('Invalid Google Alerts feed configuration')
    with requests.get(url, timeout=(5, 12), stream=True, allow_redirects=False,
                      headers={'Accept':'application/atom+xml, application/xml, text/xml'}) as r:
        if r.status_code != 200:
            raise RuntimeError('Feed request failed')
        chunks, size = [], 0
        for chunk in r.iter_content(chunk_size=16384):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError('Feed exceeds size limit')
            chunks.append(chunk)
    return parse(b''.join(chunks), config.num('RSS_MAX_ITEMS_PER_FEED', 20), stats=stats)
