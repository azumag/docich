"""Safe, bounded summary of VM diagnostics section byte accounting.

Only fixed-shape section names and non-negative byte counts are returned.
No section values or arbitrary diagnostics text cross into GitHub issue bodies.
"""
import json
import re

_SECTION_NAME = re.compile(r"[A-Za-z0-9_]{1,64}\Z")
_MAX_REPORTED_BYTES = 10_000_000
_MAX_TOP_SECTIONS = 32


def _safe_bytes(value):
    if type(value) is int and 0 <= value <= _MAX_REPORTED_BYTES:
        return value
    return 0


def shed_sections(document):
    """Return the names of the sections the collector dropped to fit its budget.

    The collector's drop cascade pins the envelope just under the size alert, so
    a saturated envelope looks healthy by bytes alone while most of its evidence
    is gone (#8446). Only validated names are returned.
    """
    diagnostics = document.get("diagnostics") if isinstance(document, dict) else None
    if not isinstance(diagnostics, dict):
        return []
    return sorted(
        name if isinstance(name, str) and _SECTION_NAME.fullmatch(name) else "?"
        for name, value in diagnostics.items()
        if isinstance(value, dict) and value.get("status") == "output_omitted"
        and value.get("reason") == "hard_ceiling")


def summarize_section_bytes(document):
    """Return up to 32 largest gateway-visible sections, without their values.

    Recompute sizes from the sanitized document returned by the gateway rather
    than relying on the collector's embedded accounting map. Reporting more
    section names reduces the opaque others bucket while keeping issue output
    bounded. Each size includes the JSON key and value; the total excludes
    only outer braces and commas.
    """
    diagnostics = document.get("diagnostics") if isinstance(document, dict) else None
    if not isinstance(diagnostics, dict) or not diagnostics:
        return "unavailable", ["- section_bytes: unavailable"]

    byte_sizes = {}
    for name, value in diagnostics.items():
        try:
            entry = json.dumps(name, ensure_ascii=True) + ":" + json.dumps(
                value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
            size = len(entry.encode("utf-8"))
        except (TypeError, ValueError):
            size = 0
        byte_sizes[name] = _safe_bytes(size)

    ranked_all = sorted(
        byte_sizes.items(),
        key=lambda item: _safe_bytes(item[1]),
        reverse=True,
    )
    ranked = ranked_all[:_MAX_TOP_SECTIONS]
    omitted_sections = max(0, len(ranked_all) - len(ranked))
    total = min(_MAX_REPORTED_BYTES, sum(byte_sizes.values()))
    top_total = sum(_safe_bytes(size) for _, size in ranked)
    others = max(0, total - top_total)

    compact_parts = []
    lines = ["- section_bytes:"]
    for name, raw_size in ranked:
        safe_name = name if isinstance(name, str) and _SECTION_NAME.fullmatch(name) else "?"
        size = _safe_bytes(raw_size)
        percent = (size * 100) // total if total > 0 else 0
        compact_parts.append(f"{safe_name}={size}B ({percent}%)")
        lines.append(f"  - {safe_name}: {size} B ({percent}%)")
    compact_parts.extend((
        f"others={others}B",
        f"omitted={omitted_sections}",
        f"total={total}B",
    ))
    lines.extend((
        f"  - others: {others} B",
        f"  - omitted_sections: {omitted_sections}",
        f"  - total: {total} B",
    ))
    return "; ".join(compact_parts), lines
