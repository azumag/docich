"""Bounded fallback cache for verified new-corner Web material.

The live verified-Web collector is always authoritative.  This cache exists
only because keyless/provider search can be rate-limited for hours while the
previously verified material for a static educational theme is still useful.
It is not a freshness proof and never substitutes for search-quality failure:
entries are written only after the normal collector succeeds, are keyed by the
exact corner/theme/query triple, expire after 24 hours, and may be used only
when acquisition failed transiently (rate-limit, transport failure, or loss
of every candidate fetch).  Fixed
themes use only that exact triple; geography-world may instead reuse one whole
validated theme+queries+material package because its theme is generated fresh
before search.

Only excerpts are persisted.  The excerpt hash is re-checked before use as a
state-integrity guard.  That hash does not prove freshness or re-verify the
original HTTP body; the original verification happened when the live collector
wrote the entry, and the state directory remains part of the trusted runtime
plane.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from typing import Mapping, Sequence

from .game_switch import atomic_write_json
from .reply_research_web import canonical_url
from .web_material import MAX_EXCERPT_BYTES, MAX_SOURCES, VerifiedWebMaterial

CACHE_FILENAME = "new_corner_material_cache.json"
CACHE_SCHEMA_VERSION = 1
CACHE_TTL_SEC = 24 * 60 * 60
CACHE_MAX_ENTRIES = 32
GEOGRAPHY_CACHE_MAX_PACKAGES = 5
CACHE_MAX_BYTES = 1024 * 1024
CACHE_MAX_CONSECUTIVE_FALLBACKS = 2
CACHE_STATUSES = frozenset({"ok", "partial"})
MAX_QUERIES = 3
MAX_QUERY_CHARS = 256
MAX_THEME_ID_CHARS = 80
MAX_THEME_TITLE_CHARS = 120
MAX_THEME_DOMAIN_CHARS = 60
MAX_THEME_DESCRIPTION_CHARS = 260
MAX_CACHE_METADATA_BYTES = 8192
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# Muse/owner-approved static educational corners.  Current-affairs corners and
# every unlisted new corner intentionally remain live-only even when their
# topics are usually stable.
MATERIAL_CACHE_CORNERS = frozenset({
    "electronics", "engineering", "geography-world", "mega-infrastructure",
    "research-paper", "world-history",
})


def cache_path(state_dir) -> Path | None:
    if state_dir is None:
        return None
    return Path(state_dir) / CACHE_FILENAME


def _finite_time(value: object) -> float | None:
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    result = float(value)
    return result if result > 0 else None


def _queries(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_QUERIES:
        return None
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            return None
        text = " ".join(item.split())
        if (not 1 <= len(text) <= MAX_QUERY_CHARS
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)):
            return None
        result.append(text)
    return tuple(result)


def _theme_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if not 1 <= len(value) <= MAX_THEME_ID_CHARS:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    return value


def _cache_text(value: object, *, maximum: int) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= maximum:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    lowered = value.lower()
    if "https://" in lowered or "http://" in lowered:
        return None
    return value


def _theme(value: object, theme_id: str) -> dict[str, str] | None:
    """Validated reusable geography theme metadata.

    Exact-match fallback needs only ``theme_id``.  Package fallback must also
    reconstruct the same title/domain/description the draft prompt originally
    used, so those fields are part of the bounded cache package rather than
    being regenerated or mixed across packages.
    """
    required = {"id", "title", "domain", "description"}
    if not isinstance(value, dict) or set(value) != required:
        return None
    clean = {
        "id": _theme_id(value.get("id")),
        "title": _cache_text(value.get("title"), maximum=MAX_THEME_TITLE_CHARS),
        "domain": _cache_text(value.get("domain"), maximum=MAX_THEME_DOMAIN_CHARS),
        "description": _cache_text(value.get("description"), maximum=MAX_THEME_DESCRIPTION_CHARS),
    }
    if (any(item is None for item in clean.values()) or clean["id"] != theme_id
            or not _SLUG_RE.fullmatch(clean["id"]) or not _SLUG_RE.fullmatch(clean["domain"])):
        return None
    return clean


def _clean_excerpt(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    if len(value.encode("utf-8")) > MAX_EXCERPT_BYTES:
        return None
    # Plain-text receipts may keep ordinary line whitespace. Other control
    # characters (especially ESC/NUL) are outside the fixed cache shape even
    # though JSON would escape them on disk.
    if any((ord(ch) < 32 and ch not in "\n\r\t") or ord(ch) == 127 for ch in value):
        return None
    return value


def _material_wire(item: VerifiedWebMaterial) -> dict[str, object] | None:
    if not isinstance(item, VerifiedWebMaterial):
        return None
    url = canonical_url(item.url)
    if url is None or url != item.url:
        return None
    excerpt = _clean_excerpt(item.excerpt)
    if (excerpt is None or excerpt != item.excerpt
            or not isinstance(item.body_sha256, str) or not _HEX64_RE.fullmatch(item.body_sha256)
            or not isinstance(item.text_sha256, str) or not _HEX64_RE.fullmatch(item.text_sha256)
            or not isinstance(item.excerpt_sha256, str) or not _HEX64_RE.fullmatch(item.excerpt_sha256)):
        return None
    if hashlib.sha256(excerpt.encode("utf-8")).hexdigest() != item.excerpt_sha256:
        return None
    if (not isinstance(item.query_indexes, tuple)
            or any(type(index) is not int or not 0 <= index < MAX_QUERIES
                   for index in item.query_indexes)):
        return None
    indexes = tuple(sorted(set(item.query_indexes)))
    if not indexes or indexes != item.query_indexes:
        return None
    return {
        "url": url,
        "body_sha256": item.body_sha256,
        "text_sha256": item.text_sha256,
        "excerpt_sha256": item.excerpt_sha256,
        "excerpt": item.excerpt,
        "query_indexes": list(indexes),
    }


def _material_from_wire(value: object, query_count: int) -> VerifiedWebMaterial | None:
    required = {"url", "body_sha256", "text_sha256", "excerpt_sha256", "excerpt", "query_indexes"}
    if not isinstance(value, dict) or set(value) != required:
        return None
    url = canonical_url(value.get("url"))
    excerpt = value.get("excerpt")
    body_sha = value.get("body_sha256")
    text_sha = value.get("text_sha256")
    excerpt_sha = value.get("excerpt_sha256")
    indexes_value = value.get("query_indexes")
    clean_excerpt = _clean_excerpt(excerpt)
    if (url is None or url != value.get("url")
            or clean_excerpt is None or clean_excerpt != excerpt
            or not isinstance(body_sha, str) or not _HEX64_RE.fullmatch(body_sha)
            or not isinstance(text_sha, str) or not _HEX64_RE.fullmatch(text_sha)
            or not isinstance(excerpt_sha, str) or not _HEX64_RE.fullmatch(excerpt_sha)
            or hashlib.sha256(excerpt.encode("utf-8")).hexdigest() != excerpt_sha
            or not isinstance(indexes_value, list) or not indexes_value):
        return None
    if any(type(index) is not int or not 0 <= index < query_count for index in indexes_value):
        return None
    indexes = tuple(sorted(set(indexes_value)))
    if indexes != tuple(indexes_value):
        return None
    return VerifiedWebMaterial(
        url=url,
        body_sha256=body_sha,
        text_sha256=text_sha,
        excerpt_sha256=excerpt_sha,
        excerpt=excerpt,
        query_indexes=indexes,
    )


def _metadata(value: object) -> dict[str, object] | None:
    """Small corner-specific metadata object (currently paper metadata only).

    The cache is fixed-shape but cannot know every metadata key a corner will
    need.  Bound the JSON bytes and reject containers/scalars outside JSON's
    ordinary data model so this extension cannot become a free-form state
    channel.  Research-paper performs its own stricter metadata validation
    before use.
    """
    if not isinstance(value, dict):
        return None
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return None
    if len(encoded) > MAX_CACHE_METADATA_BYTES:
        return None
    def valid(item, depth=0):
        if depth > 8:
            return False
        if item is None or isinstance(item, (str, bool)):
            return True
        if type(item) is int:
            return -(2 ** 53) <= item <= 2 ** 53
        if type(item) is float:
            return math.isfinite(item)
        if isinstance(item, list):
            return len(item) <= 64 and all(valid(part, depth + 1) for part in item)
        if isinstance(item, dict):
            return (len(item) <= 64
                    and all(isinstance(key, str) and len(key) <= 80 and valid(part, depth + 1)
                            for key, part in item.items()))
        return False
    return dict(value) if valid(value) else None


def _entry(value: object, *, now: float) -> dict[str, object] | None:
    required = {"corner", "theme_id", "queries", "fetched_at", "fallback_count", "status", "items"}
    if (not isinstance(value, dict) or not required.issubset(value)
            or set(value) - (required | {"metadata", "theme"})):
        return None
    corner = value.get("corner")
    theme_id = _theme_id(value.get("theme_id"))
    queries = _queries(value.get("queries"))
    fetched_at = _finite_time(value.get("fetched_at"))
    fallback_count = value.get("fallback_count")
    status = value.get("status")
    items_value = value.get("items")
    if (not isinstance(corner, str) or not _SAFE_ID_RE.fullmatch(corner)
            or corner not in MATERIAL_CACHE_CORNERS
            or theme_id is None or queries is None or fetched_at is None
            or fetched_at > now + 300
            or status not in CACHE_STATUSES
            or type(fallback_count) is not int
            or not 0 <= fallback_count <= CACHE_MAX_CONSECUTIVE_FALLBACKS
            or not isinstance(items_value, list) or not 1 <= len(items_value) <= MAX_SOURCES):
        return None
    items: list[VerifiedWebMaterial] = []
    wires: list[dict[str, object]] = []
    for item_value in items_value:
        item = _material_from_wire(item_value, len(queries))
        if item is None:
            return None
        items.append(item)
        wires.append({
            "url": item.url,
            "body_sha256": item.body_sha256,
            "text_sha256": item.text_sha256,
            "excerpt_sha256": item.excerpt_sha256,
            "excerpt": item.excerpt,
            "query_indexes": list(item.query_indexes),
        })
    row: dict[str, object] = {
        "corner": corner,
        "theme_id": theme_id,
        "queries": list(queries),
        "fetched_at": fetched_at,
        "fallback_count": fallback_count,
        "status": status,
        "items": wires,
    }
    theme = value.get("theme")
    if theme is not None:
        clean_theme = _theme(theme, theme_id)
        if clean_theme is None:
            return None
        row["theme"] = clean_theme
    metadata = value.get("metadata")
    if metadata is not None:
        clean_metadata = _metadata(metadata)
        if clean_metadata is None:
            return None
        row["metadata"] = clean_metadata
    # Internal material objects are attached outside the JSON wire shape so a
    # caller never has to re-validate the same entry.  They are removed before
    # persistence by ``_wire_entries``.
    row["_items"] = tuple(items)
    return row


def _load_entries(path: Path, *, now: float) -> list[dict[str, object]]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(CACHE_MAX_BYTES + 1)
        if len(raw) > CACHE_MAX_BYTES:
            return []
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return []
    if (not isinstance(data, dict) or set(data) != {"schema_version", "entries"}
            or data.get("schema_version") != CACHE_SCHEMA_VERSION
            or not isinstance(data.get("entries"), list)):
        return []
    rows: list[dict[str, object]] = []
    for value in data["entries"][:CACHE_MAX_ENTRIES]:
        row = _entry(value, now=now)
        if row is not None:
            rows.append(row)
    return rows


def _wire_entries(entries: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    rows = []
    for entry in entries[:CACHE_MAX_ENTRIES]:
        row = {key: value for key, value in entry.items() if not key.startswith("_")}
        rows.append(row)
    return rows


def _write_entries(path: Path, entries: Sequence[Mapping[str, object]]) -> bool:
    rows = _wire_entries(entries)
    while rows:
        payload = {"schema_version": CACHE_SCHEMA_VERSION, "entries": rows}
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        if len(encoded) <= CACHE_MAX_BYTES:
            try:
                atomic_write_json(path, payload)
            except Exception:
                return False
            return True
        # Evict the oldest successful material first; newest entries are kept
        # at the front of this list.
        rows = rows[:-1]
    return False


def _write_live_entry(
    state_dir,
    *,
    corner_id: str,
    theme_id: str,
    queries: Sequence[str],
    items: Sequence[VerifiedWebMaterial],
    fetched_at: float,
    status: str = "ok",
    metadata: Mapping[str, object] | None = None,
    theme: Mapping[str, object] | None = None,
) -> bool:
    path = cache_path(state_dir)
    if path is None or corner_id not in MATERIAL_CACHE_CORNERS:
        return False
    clean_queries = _queries(list(queries))
    clean_theme = _theme_id(theme_id)
    now = _finite_time(fetched_at)
    if clean_queries is None or clean_theme is None or now is None or status not in CACHE_STATUSES:
        return False
    wires = []
    for item in items[:MAX_SOURCES]:
        wire = _material_wire(item)
        if wire is None:
            return False
        # Query indexes must reference this exact query tuple, not merely the
        # global maximum.  The stronger check happens here because live items
        # are trusted only after the collector has bounded them.
        if any(index >= len(clean_queries) for index in wire["query_indexes"]):
            return False
        wires.append(wire)
    if not wires:
        return False
    row: dict[str, object] = {
        "corner": corner_id,
        "theme_id": clean_theme,
        "queries": list(clean_queries),
        "fetched_at": now,
        "fallback_count": 0,
        "status": status,
        "items": wires,
    }
    if theme is not None:
        clean_theme_metadata = _theme(theme, clean_theme)
        if clean_theme_metadata is None:
            return False
        row["theme"] = clean_theme_metadata
    if metadata is not None:
        clean_metadata = _metadata(metadata)
        if clean_metadata is None:
            return False
        row["metadata"] = clean_metadata
    entries = [value for value in _load_entries(path, now=now)
               if not (value["corner"] == corner_id and value["theme_id"] == clean_theme
                       and tuple(value["queries"]) == clean_queries)]
    entries.insert(0, row)
    if corner_id == "geography-world":
        kept = []
        geography_count = 0
        for entry in entries:
            if entry["corner"] == "geography-world":
                geography_count += 1
                if geography_count > GEOGRAPHY_CACHE_MAX_PACKAGES:
                    continue
            kept.append(entry)
        entries = kept
    return _write_entries(path, entries)


def store_live_material(
    state_dir,
    *,
    corner_id: str,
    theme_id: str,
    queries: Sequence[str],
    items: Sequence[VerifiedWebMaterial],
    fetched_at: float,
    status: str = "ok",
    metadata: Mapping[str, object] | None = None,
    theme: Mapping[str, object] | None = None,
) -> None:
    """Best-effort live-success write; cache I/O never changes production."""
    try:
        _write_live_entry(
            state_dir, corner_id=corner_id, theme_id=theme_id, queries=queries,
            items=items, fetched_at=fetched_at, status=status, metadata=metadata,
            theme=theme,
        )
    except Exception:
        pass


def take_cached_material(
    state_dir,
    *,
    corner_id: str,
    theme_id: str,
    queries: Sequence[str],
    now: float,
) -> tuple[str, tuple[VerifiedWebMaterial, ...], int, dict[str, object] | None, int] | None:
    """Consume one bounded fallback use for an exact static-theme match.

    The consecutive-use counter is incremented before returning the material.
    If that write cannot be persisted, no cache entry is returned: otherwise a
    crash loop could repeat the same stale material indefinitely and hide a
    backend outage.  The final tuple element is the entry's whole-second age.
    ``None`` means unavailable/rejected, never an exception.
    """
    path = cache_path(state_dir)
    clean_queries = _queries(list(queries))
    clean_theme = _theme_id(theme_id)
    current = _finite_time(now)
    if (path is None or corner_id not in MATERIAL_CACHE_CORNERS
            or clean_queries is None or clean_theme is None or current is None):
        return None
    entries = _load_entries(path, now=current)
    for index, entry in enumerate(entries):
        if (entry["corner"] != corner_id or entry["theme_id"] != clean_theme
                or tuple(entry["queries"]) != clean_queries):
            continue
        if current - float(entry["fetched_at"]) >= CACHE_TTL_SEC:
            return None
        fallback_count = int(entry["fallback_count"])
        if fallback_count >= CACHE_MAX_CONSECUTIVE_FALLBACKS:
            return None
        updated = dict(entry)
        updated["fallback_count"] = fallback_count + 1
        entries[index] = updated
        if not _write_entries(path, entries):
            return None
        metadata = updated.get("metadata")
        return (
            str(updated["status"]),
            tuple(updated["_items"]),
            fallback_count + 1,
            dict(metadata) if isinstance(metadata, dict) else None,
            max(0, int(current - float(updated["fetched_at"]))),
        )
    return None

def take_cached_package(
    state_dir,
    *,
    corner_id: str,
    excluded_themes: Sequence[Mapping[str, str]] = (),
    now: float,
) -> tuple[str, tuple[VerifiedWebMaterial, ...], int, dict[str, object] | None,
           dict[str, str], tuple[str, ...], int] | None:
    """Consume one reusable verified theme+queries+material package.

    This is intentionally narrower than a general cache lookup: only entries
    with validated theme metadata qualify, TTL/hash/count rejection is the
    same as exact fallback, and callers provide recent broadcast themes to
    avoid an immediate repeat.  Entries are newest-first, so the first valid
    candidate is the freshest verified package.  The final tuple element is
    the package's whole-second age.
    """
    path = cache_path(state_dir)
    current = _finite_time(now)
    if path is None or corner_id not in MATERIAL_CACHE_CORNERS or current is None:
        return None
    excluded_ids = set()
    excluded_titles = set()
    for row in excluded_themes:
        if not isinstance(row, Mapping):
            return None
        theme_id = _theme_id(row.get("id"))
        title = _cache_text(row.get("title"), maximum=MAX_THEME_TITLE_CHARS)
        if theme_id is None or title is None:
            return None
        excluded_ids.add(theme_id)
        excluded_titles.add(title)
    entries = _load_entries(path, now=current)
    for index, entry in enumerate(entries):
        if entry["corner"] != corner_id or not isinstance(entry.get("theme"), dict):
            continue
        theme = entry["theme"]
        if theme["id"] in excluded_ids or theme["title"] in excluded_titles:
            continue
        if current - float(entry["fetched_at"]) >= CACHE_TTL_SEC:
            continue
        fallback_count = int(entry["fallback_count"])
        if fallback_count >= CACHE_MAX_CONSECUTIVE_FALLBACKS:
            continue
        updated = dict(entry)
        updated["fallback_count"] = fallback_count + 1
        entries[index] = updated
        if not _write_entries(path, entries):
            return None
        metadata = updated.get("metadata")
        return (
            str(updated["status"]),
            tuple(updated["_items"]),
            fallback_count + 1,
            dict(metadata) if isinstance(metadata, dict) else None,
            dict(theme),
            tuple(str(query) for query in updated["queries"]),
            max(0, int(current - float(updated["fetched_at"]))),
        )
    return None
