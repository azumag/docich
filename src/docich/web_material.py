"""Verified public-Web material collection shared by non-code consumers.

This adapter deliberately stops at evidence collection. It never chooses a
model, starts OpenCode, executes tools, modifies code, publishes content, or
performs runtime actions. Search output only authorizes candidate URLs; every
material item is derived from a WebBroker receipt whose fetched text hash is
rechecked here.

Consumers such as RADIO/news/education corners can feed the returned typed
material into an ordinary bounded `RADIO:*` generation request.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import tempfile
import re
import time
from typing import Callable, Mapping, Sequence
from urllib.parse import urlsplit

from .reply_research_web import WebBroker, Receipt, canonical_url, search_public_chain
from .reply_routing import _has_private_route_input

MAX_QUERIES = 3
MAX_SOURCES = 4
MAX_QUERY_CHARS = 256
MAX_EXCERPT_BYTES = 8192
MAX_ALLOWED_HOSTS = 16
# The receipt verifier accepts only text/plain or text/html.  A candidate whose
# public path is explicitly a PDF can therefore never become evidence; spending one
# of the four bounded body fetches on it only starves later fetchable sources.
_UNSUPPORTED_EVIDENCE_SUFFIXES = frozenset({".pdf"})
_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _supported_evidence_url(url: str) -> bool:
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return not any(path.endswith(suffix) for suffix in _UNSUPPORTED_EVIDENCE_SUFFIXES)


@dataclass(frozen=True)
class VerifiedWebMaterial:
    url: str
    body_sha256: str
    text_sha256: str
    excerpt_sha256: str
    excerpt: str
    query_indexes: tuple[int, ...] = ()

    def wire(self) -> dict[str, object]:
        return {
            "url": self.url,
            "body_sha256": self.body_sha256,
            "text_sha256": self.text_sha256,
            "excerpt_sha256": self.excerpt_sha256,
            "excerpt": self.excerpt,
            "query_indexes": list(self.query_indexes),
        }


@dataclass(frozen=True)
class VerifiedWebBundle:
    status: str
    items: tuple[VerifiedWebMaterial, ...] = ()
    queries_used: tuple[str, ...] = ()
    # Coarse fixed failure vocabulary for operational evidence.  It is not
    # part of the prompt/record wire shape and never carries provider names,
    # queries, URLs, exceptions, or snippets.
    failure_reason: str = ""
    # Fixed operational provenance for the explicit backend chain. These are
    # bounded backend enum names and failure enums only; they are deliberately
    # kept out of ``wire`` so generation and broadcast payloads do not depend
    # on provider identity. Persistent prepare evidence may project them under
    # the same fixed-vocabulary contract.
    search_backends: tuple[str, ...] = ()
    search_fallback_reasons: tuple[str, ...] = ()
    search_attempted_backends: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status in {"ok", "partial"} and bool(self.items)

    def wire(self) -> dict[str, object]:
        return {
            "status": self.status,
            "items": [item.wire() for item in self.items],
            "queries_used": list(self.queries_used),
        }


def _query(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid_query")
    text = " ".join(value.split())
    if (not 1 <= len(text) <= MAX_QUERY_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)
            or _has_private_route_input(text)):
        raise ValueError("invalid_query")
    return text


def _queries(values: Sequence[str]) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_QUERIES:
        raise ValueError("invalid_query")
    result: list[str] = []
    for value in values:
        text = _query(value)
        if text not in result:
            result.append(text)
    if not result:
        raise ValueError("invalid_query")
    return tuple(result)


def _allowed_hosts(values: Sequence[str] | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_ALLOWED_HOSTS:
        raise ValueError("invalid_hosts")
    result: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("invalid_hosts")
        host = value.strip().lower()
        labels = host.split(".")
        if (len(labels) < 2 or len(host) > 253
                or any(not _HOST_LABEL_RE.fullmatch(label) for label in labels)):
            raise ValueError("invalid_hosts")
        if host not in result:
            result.append(host)
    return tuple(result)


def _host_allowed(url: str, allowed: tuple[str, ...]) -> bool:
    if not allowed:
        return True
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == base or host.endswith("." + base) for base in allowed)


def _excerpt(text: str) -> str:
    if not isinstance(text, str) or not text:
        raise ValueError("invalid_receipt")
    raw = text.encode("utf-8")
    if len(raw) <= MAX_EXCERPT_BYTES:
        return text
    # UTF-8-safe bounded prefix. A truncated excerpt is explicitly re-hashed
    # below; the full verified-text hash remains separate.
    return raw[:MAX_EXCERPT_BYTES].decode("utf-8", errors="ignore").rstrip()


def _material(receipt: object, query_indexes: tuple[int, ...] = ()) -> VerifiedWebMaterial | None:
    if not isinstance(receipt, Receipt):
        return None
    url = canonical_url(receipt.url)
    if url is None or url != receipt.url:
        return None
    text = receipt.text
    if (not isinstance(text, str) or not text
            or hashlib.sha256(text.encode("utf-8")).hexdigest() != receipt.text_sha256):
        return None
    body_sha = receipt.sha256
    text_sha = receipt.text_sha256
    if (not isinstance(body_sha, str) or len(body_sha) != 64
            or not isinstance(text_sha, str) or len(text_sha) != 64):
        return None
    excerpt = _excerpt(text)
    if not excerpt:
        return None
    return VerifiedWebMaterial(
        url=url,
        body_sha256=body_sha,
        text_sha256=text_sha,
        excerpt_sha256=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
        excerpt=excerpt,
        query_indexes=query_indexes,
    )


def _domain_key(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    labels = [label for label in host.split(".") if label]
    if len(labels) >= 3 and ".".join(labels[-2:]) in {"co.jp", "ne.jp", "or.jp", "go.jp"}:
        return ".".join(labels[-3:])
    if len(labels) >= 2:
        return ".".join(labels[-2:])
    return host


def collect_verified_web_material(
    queries: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout_sec: float = 20.0,
    max_sources: int = MAX_SOURCES,
    allowed_hosts: Sequence[str] | None = None,
    searcher: Callable[[str, float], Sequence[str]] | None = None,
    broker=None,
    clock: Callable[[], float] = time.monotonic,
    domain_diverse: bool = False,
    allow_wikipedia: bool = False,
) -> VerifiedWebBundle:
    """Collect verified public material with finite search/fetch budgets.

    Caller owns the feature gate. This function performs at most three search
    calls and at most four public-body fetch attempts. Search failure never
    escalates to OpenCode; backend fallback is only the explicit chain inside
    ``search_public_chain`` and Wikipedia additionally requires this caller's
    static-topic opt-in.
    """
    planned = _queries(queries)
    if (type(timeout_sec) not in (int, float) or not math.isfinite(timeout_sec)
            or not 0 < float(timeout_sec) <= 45):
        raise ValueError("invalid_timeout")
    if type(max_sources) is not int or not 1 <= max_sources <= MAX_SOURCES:
        raise ValueError("invalid_limit")
    if type(domain_diverse) is not bool:
        raise ValueError("invalid_domain_policy")
    if type(allow_wikipedia) is not bool:
        raise ValueError("invalid_wikipedia_policy")
    if not isinstance(env, Mapping):
        raise ValueError("invalid_env")
    hosts = _allowed_hosts(allowed_hosts)

    deadline = clock() + float(timeout_sec)
    search_backends: list[str] = []
    search_fallback_reasons: list[str] = []
    search_attempted_backends: list[str] = []

    def bundle_kwargs() -> dict[str, object]:
        return {
            "search_backends": tuple(search_backends),
            "search_fallback_reasons": tuple(search_fallback_reasons),
            "search_attempted_backends": tuple(search_attempted_backends),
        }

    def unavailable(used: list[str], reason: str) -> VerifiedWebBundle:
        return VerifiedWebBundle("unavailable", (), tuple(used), reason, **bundle_kwargs())

    def run(active_broker) -> VerifiedWebBundle:
        candidates: list[str] = []
        candidate_queries: dict[str, set[int]] = {}
        used: list[str] = []
        search_statuses: list[str] = []
        saw_raw_result = False
        search_deadline_exhausted = False
        for query_index, query in enumerate(planned):
            remaining = deadline - clock()
            if remaining <= 0:
                search_deadline_exhausted = True
                break
            used.append(query)
            if searcher is None:
                try:
                    search_result = search_public_chain(
                        query, min(8.0, remaining), env=env,
                        allow_wikipedia=allow_wikipedia,
                    )
                    found, search_status = list(search_result.urls), search_result.status
                    for backend in search_result.attempted_backends:
                        if backend not in search_attempted_backends:
                            search_attempted_backends.append(backend)
                    if (search_status == "ok" and search_result.backend
                            and search_result.backend not in search_backends):
                        search_backends.append(search_result.backend)
                    if (search_status == "ok" and search_result.fallback_reason
                            and search_result.fallback_reason not in search_fallback_reasons):
                        search_fallback_reasons.append(search_result.fallback_reason)
                except Exception:
                    found, search_status = (), "transport_failure"
            else:
                try:
                    found = searcher(query, min(8.0, remaining))
                    search_status = "ok"
                except Exception:
                    found, search_status = (), "transport_failure"
            search_statuses.append(search_status)
            # Provider-side throttling and credential rejection both make the
            # remaining query variants useless within this short preparation
            # window. Preserve any candidates already discovered, but do not
            # spend more of the provider budget repeating the same capability.
            if search_status in {"search_rate_limited", "search_auth_failed"}:
                break
            if not isinstance(found, (list, tuple)):
                search_statuses[-1] = "transport_failure"
                continue
            if found:
                saw_raw_result = True
            for value in found[:8]:
                url = canonical_url(value)
                if (not url or not _host_allowed(url, hosts)
                        or not _supported_evidence_url(url)):
                    continue
                if url not in candidate_queries and len(candidates) < 16:
                    candidates.append(url)
                    candidate_queries[url] = set()
                if url in candidate_queries:
                    candidate_queries[url].add(query_index)
        if not candidates:
            if len(used) < len(planned) and search_deadline_exhausted:
                reason = "discovery_timeout"
            elif search_statuses and all(status == "invalid_config" for status in search_statuses):
                reason = "search_invalid_config"
            elif search_statuses and all(status == "search_rate_limited" for status in search_statuses):
                reason = "search_rate_limited"
            elif search_statuses and all(status == "search_auth_failed" for status in search_statuses):
                reason = "search_auth_failed"
            elif search_statuses and all(status == "transport_failure" for status in search_statuses):
                reason = "search_transport_failure"
            elif ({"transport_failure", "invalid_config", "search_rate_limited", "search_auth_failed"}
                  & set(search_statuses)):
                reason = "mixed_discovery_failure"
            elif saw_raw_result:
                reason = "candidates_rejected"
            else:
                reason = "search_empty"
            return unavailable(used, reason)

        try:
            active_broker.authorize(candidates)
        except Exception:
            return unavailable(used, "candidates_rejected")
        items: list[VerifiedWebMaterial] = []
        fetch_attempts = 0
        attempted_domains = set()
        for url in candidates:
            if (len(items) >= max_sources or fetch_attempts >= MAX_SOURCES
                    or clock() >= deadline):
                break
            domain = _domain_key(url)
            if domain_diverse and domain and domain in attempted_domains:
                continue
            if domain:
                attempted_domains.add(domain)
            fetch_attempts += 1
            try:
                item = _material(
                    active_broker.fetch(url),
                    tuple(sorted(candidate_queries.get(url, ()))),
                )
            except Exception:
                item = None
            if item is not None and all(existing.url != item.url for existing in items):
                items.append(item)
        if not items:
            reason = "discovery_timeout" if clock() >= deadline else "material_fetch_failure"
            return unavailable(used, reason)
        status = "ok" if len(items) >= min(max_sources, len(candidates)) else "partial"
        return VerifiedWebBundle(status, tuple(items), tuple(used), **bundle_kwargs())

    if broker is not None:
        return run(broker)

    with tempfile.TemporaryDirectory(prefix="docich-web-material-") as directory:
        active = WebBroker(Path(directory) / "unused.sock", deadline)
        return run(active)
