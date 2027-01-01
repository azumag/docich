"""Bounded public Web discovery, HTTPS text retrieval and trusted receipts.

Fetched evidence stays credential-free: only the broker opens arbitrary public
source URLs, with scrubbed workers, pinned DNS answers, verified TLS and no
redirects. Search discovery is a separate capability. The default keyless Exa
worker remains credential-free; an explicitly configured Exa API key is passed
only to the fixed Exa MCP endpoint as its purpose-specific credential. An
explicitly selected Cloudflare Web Search worker receives only its
purpose-specific account/token and can contact only the fixed Cloudflare API
endpoint. Search snippets never become evidence receipts.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit, urlunsplit
import re
import uuid
import xml.etree.ElementTree as ElementTree

MAX_BODY = 131072
MAX_TEXT = 16384
# 8 KiB is the conventional bounded HTTP header-line size used by mainstream
# reverse proxies.  Modern public sites legitimately carry Content-Security-Policy
# lines over the older 4 KiB cap, while the isolated child still bounds worst-case
# header memory to 32 lines * 8 KiB before any body bytes are accepted.
MAX_HEADER_LINE_BYTES = 8192
MAX_REPLY = 65536
MAX_FETCHES = 4
FETCH_TIMEOUT = 8.0
SEARCH_BACKENDS = frozenset({"exa", "cloudflare", "wikipedia", "arxiv"})
CLOUDFLARE_SEARCH_PROVIDERS = frozenset({"ceramic", "exa", "linkup"})
WIKIPEDIA_API_HOSTS = frozenset({"en.wikipedia.org", "ja.wikipedia.org"})
# MediaWiki article HTML normally exceeds the deliberate body/text evidence
# ceilings.  The fixed extracts API shape below is not a search snippet: it is
# a fetched, hash-verified plaintext introduction whose complete response the
# receipt verifier can re-check.  Query construction and response parsing both
# require exactly this shape so generic JSON endpoints cannot become evidence.
WIKIPEDIA_EXTRACT_QUERY_KEYS = frozenset({
    "action", "format", "formatversion", "prop", "explaintext", "exintro", "pageids",
})
ARXIV_ABS_PATH_RE = re.compile(r"^/abs/\d{4}\.\d{4,5}(?:v\d+)?$", re.IGNORECASE)
ARXIV_DISCIPLINE_CATEGORIES = {
    "ai": "cat:cs.AI",
    "biology": "cat:q-bio.*",
    "chemistry": "cat:chem-ph",
    "climate": "cat:physics.ao-ph",
    "computer": "cat:cs.*",
    "computing": "cat:cs.*",
    "materials": "cat:cond-mat.mtrl-sci",
    "math": "cat:math.*",
    "mathematics": "cat:math.*",
    "medicine": "cat:q-bio.*",
    "neuroscience": "cat:q-bio.NC",
    "physics": "cat:physics.*",
    "robotics": "cat:cs.RO",
}
ARXIV_GENERIC_TERMS = frozenset({
    "2024", "2025", "2026", "2027", "abs", "arxiv", "finding", "findings",
    "latest", "method", "methods", "new", "novel", "paper", "papers",
    "preprint", "preprints", "recent", "research", "result", "results",
    "site", "study", "surprising", "unexpected",
})
ARXIV_FALLBACK_QUERY = "cat:cs.AI OR cat:q-bio.* OR cat:physics.*"
# The arXiv API user manual asks clients to make at most one request every
# three seconds. Search backends run as separate child processes, so the
# parent enforces that fixed interval before launching each arXiv child.
ARXIV_MIN_REQUEST_INTERVAL = 3.0
# A Python child plus one HTTPS round trip cannot usefully complete in only
# a few milliseconds.  Below this floor the rate-limit wait has consumed the
# caller's real budget, so fail fast as rate-limited instead of converting the
# same condition into a misleading subprocess transport failure.
ARXIV_MIN_CHILD_LAUNCH_TIMEOUT_S = 0.25
_ARXIV_RATE_LOCK = threading.Lock()
_ARXIV_LAST_REQUEST_AT = 0.0
_CF_ACCOUNT_RE = re.compile(r"^[A-Fa-f0-9]{32}$")
_CF_GATEWAY_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_CF_BYOK_ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Search authentication is a distinct fixed operational class: repeating the
# same credential cannot repair it, and the credential itself must never be
# reflected into the reason, diagnostics or model-visible text.
WEB_FAILURE_REASONS = frozenset({
    'url', 'dns', 'nonpublic_dns', 'deadline', 'http_status', 'encoding',
    'headers', 'body_limit', 'incomplete_body', 'mime', 'charset', 'body',
    'text_limit', 'worker_output_limit', 'transport_failure', 'invalid_worker',
    'search_rate_limited', 'search_auth_failed', 'search_unavailable',
})
EXA_API_KEY_ENV = 'DOCICH_REPLY_WEB_SEARCH_EXA_API_KEY'
SEARCH_BACKEND_ENV = 'DOCICH_REPLY_WEB_SEARCH_BACKEND'
SEARCH_BACKEND_CHAIN_ENV = 'DOCICH_REPLY_WEB_SEARCH_BACKENDS'
MAX_SEARCH_BACKENDS = 3
TEMPORARY_SEARCH_STATUSES = frozenset({'transport_failure', 'search_rate_limited'})



def failure_reason(error):
    """Never export exception text, URLs, headers or DNS addresses."""
    if (type(error) is ValueError and len(error.args) == 1
            and type(error.args[0]) is str and error.args[0] in WEB_FAILURE_REASONS):
        return error.args[0]
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return 'deadline'
    return 'transport_failure'


def canonical_url(value: str) -> str | None:
    """Public candidate syntax only. The worker separately validates ALL DNS IPs."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 512
            or any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value):
        return None
    try:
        p = urlsplit(value); host = p.hostname
        if (p.scheme != "https" or not host or p.username or p.password
                or p.port not in (None, 443) or p.fragment or host.endswith(".")):
            return None
        host = host.encode("idna").decode("ascii").lower()
        if ("." not in host or len(host) > 253 or not re.fullmatch(r"[a-z0-9.-]+", host)
                or any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-") for label in host.split("."))
                or host.endswith((".localhost", ".local", ".internal", ".home", ".lan"))):
            return None
        try:
            ipaddress.ip_address(host); return None
        except ValueError:
            pass
        from urllib.parse import parse_qsl
        private = {"token", "key", "api_key", "apikey", "access_token", "authorization", "secret", "password", "session", "sessionid", "signature", "sig", "cookie"}
        if any(key.lower() in private for key, _ in parse_qsl(p.query, keep_blank_values=True)):
            return None
        if (re.search(r"%(?![0-9a-fA-F]{2})", value)
                or any(ord(c) < 33 or ord(c) == 127 or c == "\\" for c in unquote(p.path + p.query))):
            return None
        path = quote(p.path or "/", safe="/%:,@!()*+=-._~")
        query = quote(p.query, safe="%=&/:,@!()*+-._~")
        result = urlunsplit(("https", host, path, query, ""))
        return result if len(result) <= 512 else None
    except (ValueError, UnicodeError):
        return None


def public_address(value):
    ip = ipaddress.ip_address(value)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not getattr(ip, "ipv4_mapped", None) and not getattr(ip, "sixtofour", None)
            and not getattr(ip, "teredo", None))


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'template', 'head', 'svg', 'noscript'}:
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def extract_text(body: bytes, content_type: str) -> str:
    parts = [part.strip().lower() for part in content_type.split(';')]
    if parts[0] not in {'text/plain', 'text/html'}:
        raise ValueError('mime')
    if any(part not in {'charset=utf-8', 'charset="utf-8"'} for part in parts[1:]):
        raise ValueError('charset')
    text = body.decode('utf-8', errors='strict')
    if '\x00' in text or len(body) > MAX_BODY:
        raise ValueError('body')
    if parts[0] == 'text/html':
        parser = _HTMLText()
        parser.feed(text)
        parser.close()
        text = ' '.join(' '.join(parser.parts).split())
    # No successful truncated evidence. Oversized extracted text holds.
    if not text.strip() or len(text.encode('utf-8')) > MAX_TEXT:
        raise ValueError('text_limit')
    return text


def _wikipedia_extract_url(host: str, pageid: int) -> str | None:
    """Canonical fixed-shape MediaWiki plaintext-introduction evidence URL.

    Search already returns the numeric page id.  Using it in the evidence URL
    keeps the fixed API query short for every legal article title; a title
    parameter would percent-encode long Japanese names beyond the broker's
    deliberate 512-character URL ceiling before the article could be fetched.
    """
    if host not in WIKIPEDIA_API_HOSTS or type(pageid) is not int or not 1 <= pageid < 2**63:
        return None
    query = urlencode([
        ("action", "query"),
        ("format", "json"),
        ("formatversion", "2"),
        ("prop", "extracts"),
        ("explaintext", "1"),
        ("exintro", "1"),
        ("pageids", str(pageid)),
    ])
    return canonical_url(f"https://{host}/w/api.php?{query}")


def _wikipedia_extract_text(url: str, body: bytes) -> str:
    """Extract the one plaintext introduction from a fixed MediaWiki API receipt.

    The API URL itself is part of the evidence contract.  Requiring the exact
    parameter set prevents a generic or caller-shaped JSON endpoint from being
    reinterpreted as article text merely because it happens to contain an
    ``extract`` member.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError('url')
    host = (parts.hostname or "").lower()
    if host not in WIKIPEDIA_API_HOSTS or parts.path != "/w/api.php":
        raise ValueError('mime')
    params = parse_qs(parts.query, keep_blank_values=True)
    expected = {
        "action": ["query"],
        "format": ["json"],
        "formatversion": ["2"],
        "prop": ["extracts"],
        "explaintext": ["1"],
        "exintro": ["1"],
    }
    raw_pageids = params.get("pageids", [])
    pageid = None
    if len(raw_pageids) == 1 and raw_pageids[0].isascii() and raw_pageids[0].isdigit():
        pageid = int(raw_pageids[0])
        # Receipts are URL-shaped evidence, not merely evidence for the same
        # numeric page.  A non-canonical spelling such as a leading zero is a
        # different URL and must not acquire the canonical receipt's trust.
        if raw_pageids[0] != str(pageid):
            pageid = None
    if (set(params) != WIKIPEDIA_EXTRACT_QUERY_KEYS
            or any(params.get(key) != value for key, value in expected.items())
            or pageid is None or not 1 <= pageid < 2**63):
        raise ValueError('mime')
    if len(body) > MAX_BODY:
        raise ValueError('body')
    try:
        value = json.loads(body.decode('utf-8', errors='strict'))
    except (UnicodeDecodeError, ValueError):
        raise ValueError('body')
    query = value.get("query") if type(value) is dict else None
    pages = query.get("pages") if type(query) is dict else None
    if type(pages) is not list or len(pages) != 1 or type(pages[0]) is not dict:
        raise ValueError('body')
    page = pages[0]
    text = page.get("extract")
    title = page.get("title")
    response_pageid = page.get("pageid")
    if (type(response_pageid) is not int or response_pageid != pageid
            or not isinstance(title, str)
            or not 1 <= len(title) <= 256 or any(ord(ch) < 0x20 for ch in title)
            or not isinstance(text, str) or '\x00' in text):
        raise ValueError('body')
    if not text.strip() or len(text.encode('utf-8')) > MAX_TEXT:
        raise ValueError('text_limit')
    return text


def extract_response_text(url: str, body: bytes, content_type: str) -> str:
    """Extract receipt text for the narrow MIME set plus fixed Wikipedia JSON."""
    parts = [part.strip().lower() for part in content_type.split(';')]
    if any(part not in {'charset=utf-8', 'charset="utf-8"'} for part in parts[1:]):
        raise ValueError('charset')
    if parts[0] == 'application/json':
        return _wikipedia_extract_text(url, body)
    return extract_text(body, content_type)


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError('deadline')
    return remaining


def _connect_validated(answers, deadline):
    """Connect to one of the already validated DNS answers, without re-resolving.

    Public resolvers normally return multiple equivalent addresses.  Trying
    only the first answer makes a single unreachable edge address look like a
    provider outage, while re-resolving here would invalidate the SSRF checks
    above.  Every answer is validated before this helper runs, so falling back
    across that fixed answer list preserves the pinned-address boundary.
    """
    last_error = None
    for family, kind, proto, _, address in answers:
        raw = None
        try:
            raw = socket.socket(family, kind, proto)
            raw.settimeout(min(3.0, _remaining(deadline)))
            raw.connect(address)
            raw.settimeout(_remaining(deadline))
            return raw
        except OSError as error:
            last_error = error
            if raw is not None:
                raw.close()
        except Exception:
            if raw is not None:
                raw.close()
            raise
    if last_error is not None:
        raise last_error
    raise ValueError('dns')


def fetch_worker(url: str, timeout: float) -> dict:
    """Runs only in a bounded, credential-free child. Never uses urlopen/proxy."""
    url = canonical_url(url)
    if url is None or not 0 < timeout <= FETCH_TIMEOUT:
        raise ValueError('url')
    p = urlsplit(url)
    deadline = time.monotonic() + timeout
    answers = socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
    if not 1 <= len(answers) <= 64:
        raise ValueError('dns')
    for family, kind, proto, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM
                or not public_address(ip) or address[1] != 443
                or (family == socket.AF_INET6 and (len(address) != 4 or address[3] != 0))):
            raise ValueError('nonpublic_dns')
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    # This process owns these stdlib limits; nothing changes in the host process.
    http.client._MAXLINE = MAX_HEADER_LINE_BYTES
    http.client._MAXHEADERS = 32
    with _connect_validated(answers, deadline) as raw:
        with context.wrap_socket(raw, server_hostname=p.hostname) as conn:
            target = (p.path or '/') + ('?' + p.query if p.query else '')
            conn.settimeout(_remaining(deadline))
            conn.sendall((f'GET {target} HTTP/1.1\r\nHost: {p.hostname}\r\n'
                          'User-Agent: docich-public-evidence/1\r\n'
                          'Accept: text/plain, text/html\r\nAccept-Encoding: identity\r\n'
                          'Connection: close\r\n\r\n').encode('ascii'))
            response = http.client.HTTPResponse(conn)
            response.begin()
            if response.status != 200:
                raise ValueError('http_status')  # All redirects denied, including same-host.
            if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                raise ValueError('encoding')
            types = response.headers.get_all('Content-Type', [])
            lengths = response.headers.get_all('Content-Length', [])
            transfers = response.headers.get_all('Transfer-Encoding', [])
            if (len(types) != 1 or len(lengths) > 1 or len(transfers) > 1
                    or (lengths and transfers)
                    or (transfers and transfers[0].lower() != 'chunked')):
                raise ValueError('headers')
            if lengths and (not lengths[0].isascii() or not lengths[0].isdigit()
                            or int(lengths[0]) > MAX_BODY):
                raise ValueError('body_limit')
            chunks, total = [], 0
            while True:
                conn.settimeout(_remaining(deadline))
                chunk = response.read1(min(8192, MAX_BODY + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk); total += len(chunk)
                if total > MAX_BODY:
                    raise ValueError('body_limit')
            body = b''.join(chunks)
            if lengths and len(body) != int(lengths[0]):
                raise ValueError('incomplete_body')
            text = extract_response_text(url, body, types[0])
            return {'url': url, 'content_type': types[0],
                    'body_b64': base64.b64encode(body).decode('ascii'),
                    'sha256': hashlib.sha256(body).hexdigest(), 'text': text}


def search_worker(query: str, timeout: float, api_key: str = "") -> dict:
    """Runs only in a bounded child. Never uses urlopen/proxy or logs the key."""
    url = "https://mcp.exa.ai/mcp"
    if not isinstance(query, str) or not 1 <= len(query) <= 256 or any(ord(c) < 32 for c in query):
        raise ValueError("query")
    if (not isinstance(api_key, str) or len(api_key) > 4096
            or any(not 33 <= ord(c) <= 126 for c in api_key)):
        raise ValueError("search_unavailable")
    if url is None or not 0 < timeout <= FETCH_TIMEOUT:
        raise ValueError('url')
    p = urlsplit(url)
    deadline = time.monotonic() + timeout
    answers = socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
    if not 1 <= len(answers) <= 64:
        raise ValueError('dns')
    for family, kind, proto, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM
                or not public_address(ip) or address[1] != 443
                or (family == socket.AF_INET6 and (len(address) != 4 or address[3] != 0))):
            raise ValueError('nonpublic_dns')
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    # This process owns these stdlib limits; nothing changes in the host process.
    http.client._MAXLINE = MAX_HEADER_LINE_BYTES
    http.client._MAXHEADERS = 32
    with _connect_validated(answers, deadline) as raw:
        with context.wrap_socket(raw, server_hostname=p.hostname) as conn:
            target = (p.path or '/') + ('?' + p.query if p.query else '')
            conn.settimeout(_remaining(deadline))
            payload = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                  'params': {'name': 'web_search_exa', 'arguments': {'query': query,
                                             'type': 'fast', 'numResults': 8, 'livecrawl': 'preferred',
                                             'contextMaxCharacters': 5000}}}).encode()
            auth_header = f'x-api-key: {api_key}\r\n' if api_key else ''
            conn.sendall((f'POST /mcp HTTP/1.1\r\nHost: {p.hostname}\r\n'
                          'User-Agent: docich-public-evidence/1\r\n'
                          'Accept: application/json, text/event-stream\r\nContent-Type: application/json\r\n'
                          f'Content-Length: {len(payload)}\r\nAccept-Encoding: identity\r\n'
                          f'{auth_header}'
                          'Connection: close\r\n\r\n').encode('ascii') + payload)
            response = http.client.HTTPResponse(conn)
            response.begin()
            if response.status == 429:
                raise ValueError('search_rate_limited')
            if response.status in {401, 403}:
                raise ValueError('search_auth_failed')
            if response.status != 200:
                raise ValueError('http_status')  # All redirects denied, including same-host.
            if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                raise ValueError('encoding')
            types = response.headers.get_all('Content-Type', [])
            lengths = response.headers.get_all('Content-Length', [])
            transfers = response.headers.get_all('Transfer-Encoding', [])
            if (len(types) != 1 or len(lengths) > 1 or len(transfers) > 1
                    or (lengths and transfers)
                    or (transfers and transfers[0].lower() != 'chunked')):
                raise ValueError('headers')
            if lengths and (not lengths[0].isascii() or not lengths[0].isdigit()
                            or int(lengths[0]) > MAX_BODY):
                raise ValueError('body_limit')
            chunks, total = [], 0
            while True:
                conn.settimeout(_remaining(deadline))
                chunk = response.read1(min(8192, MAX_BODY + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk); total += len(chunk)
                if total > MAX_BODY:
                    raise ValueError('body_limit')
            body = b''.join(chunks)
            if lengths and len(body) != int(lengths[0]):
                raise ValueError('incomplete_body')
            raw = body.decode("utf-8")
            messages = [raw] if raw.lstrip().startswith("{") else [line[6:] for line in raw.splitlines() if line.startswith("data: ")]
            urls = []
            for message in messages:
                value = json.loads(message)
                result = value.get("result") if type(value) is dict else None
                if type(result) is not dict:
                    raise ValueError("search_unavailable")
                if result.get("isError"):
                    meta = result.get("_meta")
                    if type(meta) is dict and meta.get("ai.exa/rateLimited") is True:
                        raise ValueError("search_rate_limited")
                    raise ValueError("search_unavailable")
                for item in result.get("content", [])[:8]:
                    if type(item) is dict and item.get("type") == "text" and isinstance(item.get("text"), str):
                        for match in re.findall(r"https://[^\s<>\"']+", item["text"]):
                            candidate = canonical_url(match.rstrip("),.;"))
                            if candidate and candidate not in urls:
                                urls.append(candidate)
            return {"urls": urls[:8]}


def cloudflare_search_worker(
    query: str,
    timeout: float,
    *,
    account_id: str,
    api_token: str,
    gateway_id: str = "default",
    provider: str = "ceramic",
    byok_alias: str = "",
) -> dict:
    """Fixed Cloudflare Web Search request; returns candidate URLs only."""
    if (not isinstance(query, str) or not 1 <= len(query) <= 1024
            or any(ord(c) < 32 for c in query)):
        raise ValueError("query")
    if (not isinstance(account_id, str) or not _CF_ACCOUNT_RE.fullmatch(account_id)
            or not isinstance(api_token, str) or not 1 <= len(api_token) <= 4096
            or any(not 33 <= ord(c) <= 126 for c in api_token)
            or not isinstance(gateway_id, str) or not _CF_GATEWAY_ID_RE.fullmatch(gateway_id)
            or provider not in CLOUDFLARE_SEARCH_PROVIDERS
            or (byok_alias and (not isinstance(byok_alias, str)
                                or not _CF_BYOK_ALIAS_RE.fullmatch(byok_alias)))):
        raise ValueError("search_unavailable")
    if type(timeout) not in (int, float) or not 0 < timeout <= FETCH_TIMEOUT:
        raise ValueError("url")

    host = "api.cloudflare.com"
    deadline = time.monotonic() + timeout
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not 1 <= len(answers) <= 64:
        raise ValueError("dns")
    for family, kind, proto, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM
                or not public_address(ip) or address[1] != 443
                or (family == socket.AF_INET6 and (len(address) != 4 or address[3] != 0))):
            raise ValueError("nonpublic_dns")

    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    http.client._MAXLINE = MAX_HEADER_LINE_BYTES
    http.client._MAXHEADERS = 32
    body = {
        "query": query,
        "provider": provider,
        "limit": 8,
        "options": {"gateway": {"id": gateway_id}},
    }
    if byok_alias:
        body["byokAlias"] = byok_alias
    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path = f"/client/v4/accounts/{account_id}/ai/websearch/"

    with _connect_validated(answers, deadline) as raw:
        with context.wrap_socket(raw, server_hostname=host) as conn:
            conn.settimeout(_remaining(deadline))
            request = (
                f"POST {path} HTTP/1.1\r\nHost: {host}\r\n"
                "User-Agent: docich-public-evidence/1\r\n"
                "Accept: application/json\r\nContent-Type: application/json\r\n"
                f"Authorization: Bearer {api_token}\r\n"
                f"Content-Length: {len(payload)}\r\nAccept-Encoding: identity\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii") + payload
            conn.sendall(request)
            response = http.client.HTTPResponse(conn)
            response.begin()
            if response.status == 429:
                raise ValueError("search_rate_limited")
            if response.status in {401, 403}:
                raise ValueError("search_auth_failed")
            if response.status != 200:
                raise ValueError("http_status")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("encoding")
            types = response.headers.get_all("Content-Type", [])
            lengths = response.headers.get_all("Content-Length", [])
            transfers = response.headers.get_all("Transfer-Encoding", [])
            if (len(types) != 1 or len(lengths) > 1 or len(transfers) > 1
                    or (lengths and transfers)
                    or (transfers and transfers[0].lower() != "chunked")):
                raise ValueError("headers")
            media = types[0].split(";", 1)[0].strip().lower()
            if media != "application/json":
                raise ValueError("mime")
            if lengths and (not lengths[0].isascii() or not lengths[0].isdigit()
                            or int(lengths[0]) > MAX_BODY):
                raise ValueError("body_limit")
            chunks, total = [], 0
            while True:
                conn.settimeout(_remaining(deadline))
                chunk = response.read1(min(8192, MAX_BODY + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_BODY:
                    raise ValueError("body_limit")
            raw_body = b"".join(chunks)
            if lengths and len(raw_body) != int(lengths[0]):
                raise ValueError("incomplete_body")
            value = json.loads(raw_body.decode("utf-8"))
            if type(value) is not dict:
                raise ValueError("search_unavailable")
            if type(value.get("items")) is list:
                items = value["items"]
            elif (value.get("success") is True and type(value.get("result")) is dict
                  and type(value["result"].get("items")) is list):
                items = value["result"]["items"]
            else:
                raise ValueError("search_unavailable")
            urls = []
            for item in items[:10]:
                if type(item) is not dict:
                    continue
                candidate = canonical_url(item.get("url"))
                if candidate and candidate not in urls:
                    urls.append(candidate)
            return {"urls": urls[:8]}


def arxiv_search_query(query: str) -> str:
    """Translate general Web-search syntax into a bounded arXiv API query.

    Live research-paper discovery queries use the search-engine operator
    ``site:arxiv.org/abs``. That operator is meaningless to the arXiv API, and
    the current query templates also contain broad novelty words rather than
    topical terms. The transformation therefore keeps only ASCII topical terms,
    maps known disciplines to arXiv categories, and otherwise ORs a small number
    of terms. Queries with no topical term use a fixed cross-disciplinary
    category set. This intentionally favors stable candidate acquisition:
    relevance ranking and factual trust remain the later primary-source
    adapter's responsibility.
    """
    if (not isinstance(query, str) or not 1 <= len(query) <= 256
            or any(ord(c) < 32 or ord(c) == 127 for c in query)):
        raise ValueError("query")
    parts: list[str] = []
    for raw_token in query.lower().split():
        if raw_token.startswith("site:"):
            continue
        for term in re.findall(r"[a-z0-9]+", raw_token):
            if (term in ARXIV_GENERIC_TERMS or term.isdigit()
                    or not 2 <= len(term) <= 32):
                continue
            replacement = ARXIV_DISCIPLINE_CATEGORIES.get(term, f"all:{term}")
            if replacement not in parts:
                parts.append(replacement)
    return " OR ".join(parts[:6]) if parts else ARXIV_FALLBACK_QUERY


def arxiv_search_worker(query: str, timeout: float) -> dict:
    """Fixed keyless arXiv API search returning canonical abs-page URLs only."""
    search_query = arxiv_search_query(query)
    if type(timeout) not in (int, float) or not 0 < timeout <= FETCH_TIMEOUT:
        raise ValueError("url")

    host = "export.arxiv.org"
    params = {
        "search_query": search_query,
        "start": "0",
        "max_results": "8",
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }
    target = "/api/query?" + urlencode(params)
    deadline = time.monotonic() + timeout
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not 1 <= len(answers) <= 64:
        raise ValueError("dns")
    for family, kind, proto, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM
                or not public_address(ip) or address[1] != 443
                or (family == socket.AF_INET6 and (len(address) != 4 or address[3] != 0))):
            raise ValueError("nonpublic_dns")
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    http.client._MAXLINE = MAX_HEADER_LINE_BYTES
    http.client._MAXHEADERS = 32
    with _connect_validated(answers, deadline) as raw:
        with context.wrap_socket(raw, server_hostname=host) as conn:
            conn.settimeout(_remaining(deadline))
            conn.sendall((
                f"GET {target} HTTP/1.1\r\nHost: {host}\r\n"
                "User-Agent: docich-public-evidence/1.0 (https://github.com/azumag/docich)\r\n"
                "Accept: application/atom+xml, application/xml, text/xml\r\n"
                "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
            ).encode("ascii"))
            response = http.client.HTTPResponse(conn)
            response.begin()
            # arXiv is keyless, so 401/403 cannot indicate a correctable local
            # credential problem. Treat provider refusal as a temporary
            # acquisition failure, allowing the explicit chain to continue.
            if response.status in {401, 403, 429}:
                raise ValueError("search_rate_limited")
            if response.status != 200:
                raise ValueError("http_status")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("encoding")
            types = response.headers.get_all("Content-Type", [])
            lengths = response.headers.get_all("Content-Length", [])
            transfers = response.headers.get_all("Transfer-Encoding", [])
            if (len(types) != 1 or len(lengths) > 1 or len(transfers) > 1
                    or (lengths and transfers)
                    or (transfers and transfers[0].lower() != "chunked")):
                raise ValueError("headers")
            media = types[0].split(";", 1)[0].strip().lower()
            if media not in {"application/atom+xml", "application/xml", "text/xml"}:
                raise ValueError("mime")
            if lengths and (not lengths[0].isascii() or not lengths[0].isdigit()
                            or int(lengths[0]) > MAX_BODY):
                raise ValueError("body_limit")
            chunks, total = [], 0
            while True:
                conn.settimeout(_remaining(deadline))
                chunk = response.read1(min(8192, MAX_BODY + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_BODY:
                    raise ValueError("body_limit")
            raw_body = b"".join(chunks)
            if lengths and len(raw_body) != int(lengths[0]):
                raise ValueError("incomplete_body")
            try:
                root = ElementTree.fromstring(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, ElementTree.ParseError):
                raise ValueError("search_unavailable") from None
            namespace = "{http://www.w3.org/2005/Atom}"
            if root.tag != namespace + "feed":
                raise ValueError("search_unavailable")
            urls: list[str] = []
            for entry in root.findall(namespace + "entry")[:8]:
                identifier = entry.findtext(namespace + "id")
                if not isinstance(identifier, str):
                    continue
                value = identifier.strip()
                if value.startswith("http://arxiv.org/"):
                    value = "https://arxiv.org/" + value[len("http://arxiv.org/"):]
                candidate = canonical_url(value)
                if not candidate:
                    continue
                parsed = urlsplit(candidate)
                if ((parsed.hostname or "").lower() == "arxiv.org"
                        and ARXIV_ABS_PATH_RE.fullmatch(parsed.path)
                        and candidate not in urls):
                    urls.append(candidate)
            return {"urls": urls[:8]}


def wikipedia_search_worker(query: str, timeout: float) -> dict:
    """Fixed keyless Wikipedia search plus citation-link expansion.

    The backend returns only canonical candidate URLs. Article evidence uses
    fixed-shape plaintext-introduction API URLs so the ordinary WebBroker
    receipt path can fetch and re-check complete bounded text; search snippets
    never enter evidence. Article URLs are ordered before citation links for
    general explanatory corners. A caller supplied ``site:`` restriction is
    host-specific primary-source discovery syntax rather than encyclopedia
    intent, so citation links are ordered first for those queries; consumers
    still reject article URLs or non-primary hosts under their own contracts.
    """
    if (not isinstance(query, str) or not 1 <= len(query) <= 256
            or any(ord(c) < 32 for c in query)):
        raise ValueError("query")
    if type(timeout) not in (int, float) or not 0 < timeout <= FETCH_TIMEOUT:
        raise ValueError("url")

    # Search-engine site restrictions are meaningful to the primary backend
    # but not to MediaWiki. They are discovery syntax rather than evidence, so
    # the Wikipedia adaptation drops those tokens instead of treating the
    # operator string as part of the article search text.
    query_tokens = query.split()
    has_site_operator = any(token.lower().startswith("site:") for token in query_tokens)
    mediawiki_query = " ".join(
        token for token in query_tokens if not token.lower().startswith("site:")
    )
    if not mediawiki_query:
        raise ValueError("query")
    # Japanese broadcast themes are usually Japanese queries, while research
    # paper discovery is usually English. One deterministic host keeps the
    # bounded worker to one public API request.
    host = ("ja.wikipedia.org" if any(
        "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" for ch in mediawiki_query
    ) else "en.wikipedia.org")
    params = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "generator": "search",
        "gsrsearch": mediawiki_query,
        "gsrnamespace": "0",
        "gsrlimit": "4",
        "prop": "extlinks",
        "ellimit": "20",
    }
    target = "/w/api.php?" + urlencode(params)
    deadline = time.monotonic() + timeout
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not 1 <= len(answers) <= 64:
        raise ValueError("dns")
    for family, kind, proto, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM
                or not public_address(ip) or address[1] != 443
                or (family == socket.AF_INET6 and (len(address) != 4 or address[3] != 0))):
            raise ValueError("nonpublic_dns")
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    http.client._MAXLINE = MAX_HEADER_LINE_BYTES
    http.client._MAXHEADERS = 32
    with _connect_validated(answers, deadline) as raw:
        with context.wrap_socket(raw, server_hostname=host) as conn:
            conn.settimeout(_remaining(deadline))
            conn.sendall((
                f"GET {target} HTTP/1.1\r\nHost: {host}\r\n"
                "User-Agent: docich-public-evidence/1.0 (https://github.com/azumag/docich)\r\n"
                "Accept: application/json\r\nAccept-Encoding: identity\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii"))
            response = http.client.HTTPResponse(conn)
            response.begin()
            if response.status == 429:
                raise ValueError("search_rate_limited")
            if response.status in {401, 403}:
                raise ValueError("search_auth_failed")
            if response.status != 200:
                raise ValueError("http_status")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("encoding")
            types = response.headers.get_all("Content-Type", [])
            lengths = response.headers.get_all("Content-Length", [])
            transfers = response.headers.get_all("Transfer-Encoding", [])
            if (len(types) != 1 or len(lengths) > 1 or len(transfers) > 1
                    or (lengths and transfers)
                    or (transfers and transfers[0].lower() != "chunked")):
                raise ValueError("headers")
            media = types[0].split(";", 1)[0].strip().lower()
            if media != "application/json":
                raise ValueError("mime")
            if lengths and (not lengths[0].isascii() or not lengths[0].isdigit()
                            or int(lengths[0]) > MAX_BODY):
                raise ValueError("body_limit")
            chunks, total = [], 0
            while True:
                conn.settimeout(_remaining(deadline))
                chunk = response.read1(min(8192, MAX_BODY + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_BODY:
                    raise ValueError("body_limit")
            raw_body = b"".join(chunks)
            if lengths and len(raw_body) != int(lengths[0]):
                raise ValueError("incomplete_body")
            value = json.loads(raw_body.decode("utf-8"))
            if type(value) is not dict or type(value.get("query")) is not dict:
                raise ValueError("search_unavailable")
            pages = value["query"].get("pages")
            if type(pages) is not list:
                raise ValueError("search_unavailable")

            def page_order(page):
                return page.get("index") if type(page) is dict and type(page.get("index")) is int else 999

            external_urls: list[str] = []
            article_urls: list[str] = []
            for page in sorted((p for p in pages if type(p) is dict), key=page_order)[:4]:
                article = _wikipedia_extract_url(host, page.get("pageid"))
                if article and article not in article_urls:
                    article_urls.append(article)
                extlinks = page.get("extlinks", [])
                if not isinstance(extlinks, list):
                    continue
                for link in extlinks[:20]:
                    if type(link) is not dict:
                        continue
                    raw_url = link.get("url", link.get("*"))
                    candidate = canonical_url(raw_url) if type(raw_url) is str else None
                    if candidate and candidate not in external_urls:
                        external_urls.append(candidate)
            urls = []
            ordered_candidates = (
                external_urls + article_urls if has_site_operator
                else article_urls + external_urls
            )
            for candidate in ordered_candidates:
                if candidate not in urls:
                    urls.append(candidate)
            return {"urls": urls[:8]}


@dataclass(frozen=True)
class SearchResult:
    """Fixed-shape public-search outcome with operational backend provenance.

    Backend identifiers are bounded configuration enum values, never provider
    credentials, response text, queries, URLs beyond the candidate contract,
    or exception details. ``fallback_reason`` is set only when an earlier
    backend had a temporary acquisition failure and a later explicitly chained
    backend completed the search.
    """

    urls: tuple[str, ...]
    status: str
    backend: str = ""
    fallback_reason: str = ""
    attempted_backends: tuple[str, ...] = ()


@dataclass(frozen=True)
class Receipt:
    url: str
    receipt: str
    sha256: str
    text_sha256: str
    text: str

    def wire(self):
        return {'status': 'ok', **self.__dict__}


def _kill(proc):
    # The leader may already have exited while its descendants retain stdout.
    # start_new_session gives this worker its own group: always kill that group
    # before draining the pipe, including successful/malformed leader exits.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _bounded_output(proc, deadline):
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while selector.get_map():
            for key, _ in selector.select(min(.2, _remaining(deadline))):
                data = os.read(key.fd, 8192)
                if not data:
                    selector.unregister(key.fileobj)
                else:
                    output.extend(data)
                    if len(output) > 262144:
                        raise ValueError('worker_output_limit')
    proc.wait(timeout=_remaining(deadline))
    return bytes(output)


def _read_line(conn, limit):
    data = bytearray()
    while len(data) <= limit:
        chunk = conn.recv(1)
        if not chunk:
            raise ValueError('incomplete_wire')
        if chunk == b'\n':
            return bytes(data)
        data.extend(chunk)
    raise ValueError('wire_limit')


class WebBroker:
    def __init__(self, path: Path, deadline: float, *, diagnostic=None):
        self.path, self.deadline = Path(path), deadline
        self._diagnostic = diagnostic
        self._lock = threading.Lock()
        self._gate = threading.Lock()
        self._processes = set()
        self._receipts = {}
        self._candidates = set()
        self._attempts = 0
        self._closing = False

    @property
    def receipts(self):
        with self._lock:
            return dict(self._receipts)

    def authorize(self, urls):
        """Called only with successful parent search results; not exposed over wire."""
        with self._lock:
            for value in urls[:8]:
                url = canonical_url(value)
                if url and len(self._candidates) < 16:
                    self._candidates.add(url)

    def fetch(self, url):
        url = canonical_url(url)
        if url is None or not self._gate.acquire(blocking=False):
            return None
        proc = None
        reason = 'invalid_worker'
        try:
            with self._lock:
                if self._closing or url not in self._candidates:
                    return None
                for receipt in self._receipts.values():
                    if receipt.url == url:
                        return receipt
                if self._attempts >= MAX_FETCHES:
                    return None
                self._attempts += 1
            timeout = min(FETCH_TIMEOUT, _remaining(self.deadline))
            proc = subprocess.Popen(
                [sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--fetch', url, str(timeout)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={'PATH': os.defpath, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'},
                close_fds=True, start_new_session=True)
            with self._lock:
                self._processes.add(proc)
                if self._closing:
                    _kill(proc)
            output = _bounded_output(proc, min(self.deadline, time.monotonic() + timeout))
            if proc.returncode != 0 or len(output) > 262144:
                # Failed workers can report only a fixed enum. It never creates
                # a receipt, even if success fields appear beside the reason.
                value = json.loads(output)
                if (proc.returncode == 1 and type(value) is dict
                        and set(value) == {'status', 'reason'}
                        and value['status'] == 'unavailable'
                        and type(value['reason']) is str
                        and value['reason'] in WEB_FAILURE_REASONS):
                    reason = value['reason']
                return None
            value = json.loads(output)
            body = base64.b64decode(value['body_b64'], validate=True)
            if value['url'] != url or len(body) > MAX_BODY:
                return None
            text = extract_response_text(url, body, value['content_type'])
            digest = hashlib.sha256(body).hexdigest()
            if value['sha256'] != digest or value['text'] != text:
                return None
            _remaining(self.deadline)
            receipt = Receipt(url, uuid.uuid4().hex, digest,
                              hashlib.sha256(text.encode()).hexdigest(), text)
            with self._lock:
                if self._closing:
                    return None
                self._receipts[receipt.receipt] = receipt
            reason = None
            return receipt
        except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.TimeoutExpired) as error:
            reason = failure_reason(error)
            return None
        finally:
            if proc is not None:
                _kill(proc)
                proc.communicate()  # Reap on success, timeout, malformed output and cancellation.
                with self._lock:
                    self._processes.discard(proc)
            self._gate.release()
            if proc is not None and reason is not None:
                from .reply_research_diagnostic import emit
                emit(self._diagnostic, {'stage': 'web_fetch', 'web_reason': reason})


def parse_search_backend_chain(env, *, allow_wikipedia: bool = False,
                               allow_arxiv: bool = False) -> tuple[str, ...]:
    """Parse the explicit backend chain; empty means invalid configuration.

    The singular legacy setting remains the default single-backend path. The
    plural chain is authoritative when set, preserving operator-visible order.
    Wikipedia is additionally caller-gated because encyclopedia material is
    appropriate only for static educational topics, never news-shaped input.
    arXiv is separately caller-gated because scholarly discovery is appropriate
    only for consumers that enforce the research primary-source contract.
    """
    if type(allow_wikipedia) is not bool or type(allow_arxiv) is not bool:
        return ()
    chain_value = env.get(SEARCH_BACKEND_CHAIN_ENV)
    if isinstance(chain_value, str) and chain_value.strip():
        raw_parts = chain_value.split(",")
    elif chain_value is None:
        raw_parts = [env.get(SEARCH_BACKEND_ENV, "exa")]
    else:
        return ()
    if not 1 <= len(raw_parts) <= MAX_SEARCH_BACKENDS:
        return ()
    backends: list[str] = []
    has_primary_alias = any(
        isinstance(part, str) and part.strip() == "primary" for part in raw_parts
    )
    for part in raw_parts:
        if not isinstance(part, str):
            return ()
        backend = part.strip()
        # ``primary`` lets a reviewed unit template preserve whichever single
        # backend the operator already selected (including one injected through
        # an optional capability file) while adding fixed keyless fallbacks.
        # Without this indirection a static chain would silently demote that
        # operator-selected backend or exceed the bounded three-backend shape.
        if backend == "primary":
            backend = env.get(SEARCH_BACKEND_ENV, "exa")
            if not isinstance(backend, str):
                return ()
            backend = backend.strip()
        if backend not in SEARCH_BACKENDS:
            return ()
        if backend in backends:
            # A primary alias can resolve to one of the fixed fallback names.
            # Collapse that dynamic duplicate instead of making the whole
            # production chain invalid; literal duplicate chains without the
            # alias remain invalid configuration.
            if has_primary_alias:
                continue
            return ()
        backends.append(backend)
    if not allow_wikipedia:
        backends = [backend for backend in backends if backend != "wikipedia"]
    if not allow_arxiv:
        backends = [backend for backend in backends if backend != "arxiv"]
    return tuple(backends)


def _search_backend_once(backend: str, query, timeout, *, env) -> tuple[list[str], str]:
    global _ARXIV_LAST_REQUEST_AT
    child_env = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'}
    mode = '--search'
    if backend == "exa":
        api_key = env.get(EXA_API_KEY_ENV, "")
        if api_key:
            if (not isinstance(api_key, str) or len(api_key) > 4096
                    or any(not 33 <= ord(c) <= 126 for c in api_key)):
                return [], "invalid_config"
            child_env[EXA_API_KEY_ENV] = api_key
    elif backend == "cloudflare":
        account = env.get("DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID", "")
        token = env.get("DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN", "")
        gateway = env.get("DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_GATEWAY_ID", "default")
        provider = env.get("DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_PROVIDER", "ceramic")
        byok = env.get("DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_BYOK_ALIAS", "")
        if (not _CF_ACCOUNT_RE.fullmatch(account or "")
                or not isinstance(token, str) or not 1 <= len(token) <= 4096
                or any(not 33 <= ord(c) <= 126 for c in token)
                or not _CF_GATEWAY_ID_RE.fullmatch(gateway or "")
                or provider not in CLOUDFLARE_SEARCH_PROVIDERS
                or (byok and not _CF_BYOK_ALIAS_RE.fullmatch(byok))):
            return [], "invalid_config"
        mode = '--search-cloudflare'
        child_env.update({
            'DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID': account,
            'DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN': token,
            'DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_GATEWAY_ID': gateway,
            'DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_PROVIDER': provider,
        })
        if byok:
            child_env['DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_BYOK_ALIAS'] = byok
    elif backend == "wikipedia":
        mode = '--search-wikipedia'
    elif backend == "arxiv":
        mode = '--search-arxiv'
    else:
        return [], "invalid_config"

    if backend == "arxiv":
        started_at = time.monotonic()
        with _ARXIV_RATE_LOCK:
            wait = ARXIV_MIN_REQUEST_INTERVAL - (time.monotonic() - _ARXIV_LAST_REQUEST_AT)
            if wait > 0:
                if time.monotonic() - started_at + wait >= timeout:
                    return [], "search_rate_limited"
                time.sleep(wait)
            timeout -= time.monotonic() - started_at
            if timeout < ARXIV_MIN_CHILD_LAUNCH_TIMEOUT_S:
                # No arXiv request was made, so this fail-fast path must not
                # consume the provider-rate slot needed by a later viable call.
                return [], "search_rate_limited"
            _ARXIV_LAST_REQUEST_AT = time.monotonic()

    proc = None
    try:
        proc = subprocess.Popen([sys.executable, '-I', '-B', str(Path(__file__).resolve()), mode, query, str(timeout)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=child_env, close_fds=True, start_new_session=True)
        raw = _bounded_output(proc, time.monotonic() + timeout)
        if proc.returncode != 0:
            try:
                failure = json.loads(raw)
            except ValueError:
                failure = None
            if (type(failure) is dict and failure.get('status') == 'unavailable'
                    and type(failure.get('reason')) is str
                    and failure.get('reason') in {'search_rate_limited', 'search_auth_failed'}):
                return [], failure['reason']
            return [], "transport_failure"
        value = json.loads(raw)
        if type(value) is dict and type(value.get('urls')) is list:
            return value['urls'], "ok"
        return [], "transport_failure"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return [], "transport_failure"
    finally:
        if proc is not None:
            _kill(proc)
            proc.communicate()


def search_public_chain(query, timeout, *, env=None, allow_wikipedia: bool = False,
                        allow_arxiv: bool = False) -> SearchResult:
    """Search through an explicit backend chain with bounded provenance.

    Fallback is never implicit: without ``DOCICH_REPLY_WEB_SEARCH_BACKENDS``
    the legacy single backend behavior is unchanged. A later backend is tried
    only after ``transport_failure`` or ``search_rate_limited``. Authentication,
    input and configuration errors stop the chain fail-closed. A successful
    empty result is a complete search result, not a fallback trigger.
    """
    from .reply_routing import _has_private_route_input
    if (not isinstance(query, str) or not 1 <= len(query) <= 256
            or any(ord(c) < 32 or ord(c) == 127 for c in query)
            or _has_private_route_input(query) or not 0 < timeout <= FETCH_TIMEOUT):
        return SearchResult((), "invalid_input")
    effective = os.environ if env is None else env
    if not hasattr(effective, "get"):
        return SearchResult((), "invalid_config")
    backends = parse_search_backend_chain(
        effective, allow_wikipedia=allow_wikipedia, allow_arxiv=allow_arxiv
    )
    if not backends:
        return SearchResult((), "invalid_config")

    attempted: list[str] = []
    first_temporary = ""
    last_temporary = ""
    deadline = time.monotonic() + timeout
    for backend in backends:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        attempted.append(backend)
        urls, status = _search_backend_once(backend, query, remaining, env=effective)
        if status == "ok":
            return SearchResult(
                tuple(value for value in urls if isinstance(value, str)),
                "ok", backend, first_temporary, tuple(attempted),
            )
        if status in TEMPORARY_SEARCH_STATUSES:
            if not first_temporary:
                first_temporary = status
            last_temporary = status
            continue
        return SearchResult((), status, backend, "", tuple(attempted))
    return SearchResult((), last_temporary or "transport_failure", backends[-1], "", tuple(attempted))


def search_public_with_status(query, timeout, *, env=None, allow_wikipedia: bool = False,
                              allow_arxiv: bool = False):
    """Search public candidates and report only a fixed operational status.

    ``ok`` means the search transport completed, including when it completed
    with zero results.  No provider name, URL, query, response text or exception
    detail is returned in the status.
    """
    result = search_public_chain(
        query, timeout, env=env, allow_wikipedia=allow_wikipedia,
        allow_arxiv=allow_arxiv,
    )
    return list(result.urls), result.status


def search_public(query, timeout, *, env=None):
    urls, _status = search_public_with_status(query, timeout, env=env)
    return urls


def main():
    try:
        if len(sys.argv) == 4 and sys.argv[1] == '--fetch':
            value = fetch_worker(sys.argv[2], float(sys.argv[3]))
        elif len(sys.argv) == 4 and sys.argv[1] == '--search':
            value = search_worker(
                sys.argv[2], float(sys.argv[3]),
                api_key=os.environ.get(EXA_API_KEY_ENV, ''),
            )
        elif len(sys.argv) == 4 and sys.argv[1] == '--search-wikipedia':
            value = wikipedia_search_worker(sys.argv[2], float(sys.argv[3]))
        elif len(sys.argv) == 4 and sys.argv[1] == '--search-arxiv':
            value = arxiv_search_worker(sys.argv[2], float(sys.argv[3]))
        elif len(sys.argv) == 4 and sys.argv[1] == '--search-cloudflare':
            value = cloudflare_search_worker(
                sys.argv[2], float(sys.argv[3]),
                account_id=os.environ.get('DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID', ''),
                api_token=os.environ.get('DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN', ''),
                gateway_id=os.environ.get('DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_GATEWAY_ID', 'default'),
                provider=os.environ.get('DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_PROVIDER', 'ceramic'),
                byok_alias=os.environ.get('DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_BYOK_ALIAS', ''),
            )
        else:
            return 2
        print(json.dumps(value, ensure_ascii=False)); return 0
    except Exception as error:
        print(json.dumps({'status': 'unavailable', 'reason': failure_reason(error)})); return 1


if __name__ == '__main__':
    raise SystemExit(main())
