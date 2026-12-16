"""Optional automatic post polling from an expressly authorized data provider.

This is a generic integration contract, NOT a LinkedIn API or a feed scraper.
Only an administrator-supplied, approved provider may be enabled.
"""
import hashlib
import json
from urllib.parse import urlsplit

import requests

import config
import sources
import store

MAX_BYTES = 512 * 1024
MAX_ITEMS = 30


def _settings():
    if not config.flag("LINKEDIN_POST_FEED_AUTHORIZED"):
        return None
    url = config.get("LINKEDIN_POST_FEED_URL").strip()
    token = config.get("LINKEDIN_POST_FEED_TOKEN").strip()
    try:
        p = urlsplit(url)
        if (not token or len(token) > 4096 or any(c.isspace() for c in token)
                or len(url) > 2048 or not url or any(c.isspace() for c in url)
                or p.scheme != "https" or not p.hostname or p.username is not None
                or p.password is not None or p.port not in (None, 443)
                or p.query or p.fragment or sources.is_linkedin(url) or sources.is_job_board(url)):
            return None
    except (ValueError, TypeError):
        return None
    return url, token


def configured():
    return bool(_settings())


def _identity(settings):
    # Bind verification status to the configuration without storing credentials.
    return hashlib.sha256(settings[0].encode()).hexdigest()


def status():
    settings = _settings()
    if not settings:
        return {"configured": False, "state": "invalid" if config.flag("LINKEDIN_POST_FEED_AUTHORIZED") else "awaiting_provider"}
    result = store.kv_get("linkedin_provider_result")
    if store.kv_get("linkedin_provider_identity") != _identity(settings):
        result = ""
    return {"configured": True, "state": {"ok": "verified", "error": "error"}.get(result, "unverified"),
            "last_attempt": store.kv_get("linkedin_provider_attempt") if result else ""}


def record_result(ok):
    settings = _settings()
    if settings:
        store.kv_set("linkedin_provider_identity", _identity(settings))
        store.kv_set("linkedin_provider_attempt", store.now())
        store.kv_set("linkedin_provider_result", "ok" if ok else "error")


def fetch():
    settings = _settings()
    if not settings:
        raise ValueError("Authorized post provider is not configured")
    url, token = settings
    if not sources.public_url(url):
        raise ValueError("Authorized post provider URL is not public")
    with requests.get(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
                      timeout=(5, 15), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("Authorized post provider request failed")
        raw = bytearray()
        for part in response.iter_content(chunk_size=16384):
            raw.extend(part)
            if len(raw) > MAX_BYTES:
                raise ValueError("Authorized post provider response too large")
    value = json.loads(raw)
    items = value.get("items") if isinstance(value, dict) else None
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError("Invalid authorized post provider response")
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("url"), str)
                or len(item["url"]) > 2048 or not sources.is_linkedin_post(item["url"])
                or not isinstance(item.get("text"), str) or not 15 <= len(item["text"].strip()) <= 8000):
            raise ValueError("Invalid authorized post provider item")
    return [{"url": item["url"], "text": item["text"].strip()} for item in items]
