"""Bounded, text-only reading of public HTTPS notices during discovery."""
import http.client
import ipaddress
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

from sources import UA, is_linkedin

MAX_BODY = 5 * 1024 * 1024
MAX_TEXT = 100_000
_TLS = ssl.create_default_context()
_REDIRECTS = {301, 302, 303, 307, 308}
_NOTICE_LINK = re.compile(r"\b(?:notice|tender|bid documents?|rfp|rfq|notification|scope of work)\b", re.I)
_AMENDMENT_LINK = re.compile(r"\b(?:addendum|corrigendum|amendment)\b", re.I)


class _Unavailable(ValueError):
    pass


class _PublicConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout)
        self.address = address

    def connect(self):
        # Connect to the validated address and still verify TLS for the original hostname.
        raw = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = _TLS.wrap_socket(raw, server_hostname=self.host)
        except OSError:
            raw.close()
            raise


def _origin(url):
    p = urlsplit(url)
    if (p.scheme != "https" or not p.hostname or p.port not in (None, 443)
            or p.username is not None or p.password is not None or is_linkedin(url)):
        raise ValueError("Unsupported notice URL")
    host = p.hostname.encode("idna").decode("ascii")
    if "." not in host or ":" in host:
        raise ValueError("A public hostname is required")
    return p, host


def _address(host):
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or any(not address.is_global or address.is_multicast or address.is_reserved
                            or getattr(address, "ipv4_mapped", None) for address in addresses):
        raise ValueError("Notice hostname did not resolve exclusively to public addresses")
    return str(next((addr for addr in addresses if addr.version == 4), addresses[0]))


def _request(url, limit):
    parts, host = _origin(url)
    address = _address(host)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=?-._~")
    conn = _PublicConnection(host, address, timeout=6)
    try:
        conn.request("GET", path, headers={
            "User-Agent": UA, "Accept": "text/html, application/pdf, application/json, text/plain",
            "Accept-Encoding": "identity",
        })
        response = conn.getresponse()
        status, headers = response.status, dict((k.lower(), v) for k, v in response.getheaders())
        if status != 200:
            return status, headers, b""
        if headers.get("content-encoding", "identity").lower() != "identity":
            raise _Unavailable("publisher sent an unsupported transfer encoding")
        if int(headers.get("content-length", "0")) > limit:
            raise _Unavailable("document exceeds the download limit")
        deadline = time.monotonic() + 10
        body = bytearray()
        while len(body) <= limit:
            if time.monotonic() > deadline:
                raise TimeoutError("Notice download timed out")
            chunk = response.read1(min(65536, limit + 1 - len(body)))
            if not chunk:
                return status, headers, bytes(body)
            body.extend(chunk)
        raise _Unavailable("document exceeds the download limit")
    finally:
        conn.close()


def _pdf_text(body):
    worker = Path(__file__).with_name("notice_pdf.py")
    environment = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "LANG", "TMP", "TEMP")
                   if name in os.environ}
    result = subprocess.run([sys.executable, str(worker)], input=body, capture_output=True,
                            timeout=10, check=True, env=environment)
    return result.stdout.decode("utf-8").strip()[:MAX_TEXT]


def _html_text(body, url):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(body, "html.parser")
    # ASP.NET Web Forms can wrap the whole notice in a form for page state.
    for form in soup.find_all("form"):
        if form.find("input", attrs={"name": "__VIEWSTATE"}):
            form.unwrap()
        else:
            form.decompose()
    for tag in soup.select("script, style, noscript, template, nav, header, footer, aside, input"):
        tag.decompose()
    outer = soup.body or soup
    main = outer.find("main") or outer.find("article") or outer
    linked = set()
    amendments = set()
    for link in main.find_all("a", href=True, limit=100):
        target = urljoin(url, link["href"])
        try:
            parts, host = _origin(target)
        except (ValueError, UnicodeError):
            continue
        if host != _origin(url)[1] or not parts.path.lower().endswith(".pdf"):
            continue
        filename = parts.path.rsplit("/", 1)[-1]
        label = link.get_text(" ", strip=True) + " " + re.sub(r"[_-]", " ", filename)
        if _AMENDMENT_LINK.search(label):
            amendments.add(target)
        elif _NOTICE_LINK.search(label):
            linked.add(target)
    # Keep each table label with its value while preserving multi-line contact blocks.
    for row in main.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) >= 2 and not any(cell.get_text(strip=True) for cell in cells[2:]):
            row.replace_with(cells[0].get_text(" ", strip=True).rstrip(":") + ": " +
                             cells[1].get_text("\n", strip=True))
    text = main.get_text("\n", strip=True)[:MAX_TEXT]
    attachment = next(iter(linked)) if len(linked) == 1 else ""
    amendment = next(iter(amendments)) if len(amendments) == 1 else ""
    return text, attachment, amendment


class NoticeReader:
    def __init__(self):
        self.robots = {}
        self.last_failure = ""

    def _allowed(self, url):
        _, host = _origin(url)
        if host not in self.robots:
            bot = urllib.robotparser.RobotFileParser()
            status, _, body = _request(f"https://{host}/robots.txt", 128 * 1024)
            if status in (404, 410):
                bot.allow_all = True
            elif status == 200 and not body.lstrip().startswith(b"<"):
                bot.parse(body.decode("utf-8", errors="replace").splitlines())
            else:
                bot.disallow_all = True
            self.robots[host] = bot
        return self.robots[host].can_fetch(UA, url)

    def public_response(self, url, limit=MAX_BODY):
        """Read a bounded public resource using the same redirect and robots checks as notices."""
        for _ in range(3):
            if not self._allowed(url):
                raise _Unavailable("publisher robots policy could not be read or does not allow access")
            status, headers, body = _request(url, limit)
            if status in _REDIRECTS and headers.get("location"):
                url = urljoin(url, headers["location"])
                continue
            if status != 200:
                raise _Unavailable(f"publisher returned HTTP {status}")
            return url, headers, body
        raise _Unavailable("publisher exceeded the redirect limit")

    def _read(self, url, follow_pdf=True):
        url, headers, body = self.public_response(url)
        mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if mime == "application/pdf" or body.startswith(b"%PDF-"):
            try:
                text = _pdf_text(body)
            except subprocess.TimeoutExpired as error:
                raise _Unavailable("PDF text extraction reached its time limit") from error
            except subprocess.SubprocessError as error:
                raise _Unavailable("PDF text extraction failed") from error
            if not text:
                raise _Unavailable("PDF has no readable text layer")
            return {"text": text, "url": url, "format": "pdf"}
        if mime in ("text/html", "application/xhtml+xml"):
            text, attachment, amendment = _html_text(body, url)
            if follow_pdf and (attachment or amendment):
                pdf = self.read(attachment or amendment, follow_pdf=False)
                if pdf and pdf["format"] == "pdf":
                    if attachment:
                        pdf["text"] = (pdf["text"][:80_000] + "\n\nPublisher notice page\n" + text[:18_000])
                        return pdf
                    return {"text": text[:38_000] + "\n\nOfficial amendment\n" + pdf["text"][:60_000],
                            "url": url, "format": "html", "attachment_url": pdf["url"]}
            return {"text": text, "url": url, "format": "html"} if text else None
        if mime == "text/plain":
            text = body.decode("utf-8", errors="replace").strip()[:MAX_TEXT]
            return {"text": text, "url": url, "format": "text"} if text else None
        raise _Unavailable("publisher response is not a supported notice")

    def read(self, url, follow_pdf=True):
        self.last_failure = ""
        try:
            result = self._read(url, follow_pdf)
            self.last_failure = "" if result else "notice did not contain readable text"
            return result
        except _Unavailable as error:
            self.last_failure = str(error)
        except ssl.SSLError:
            self.last_failure = "publisher TLS connection could not be verified"
        except (socket.gaierror, ValueError):
            self.last_failure = "publisher URL or public address could not be verified"
        except (OSError, http.client.HTTPException):
            self.last_failure = "publisher connection timed out or was unavailable"
        return None
