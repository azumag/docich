"""Curated public brain-change notes for the Tsuitate corner introduction.

The worker brain owns move selection; this JSON is the canonical reviewed
viewer-facing summary of what changed. It lives beside the broadcast runtime
because worker-only paths do not trigger a docich VM deployment. A version
jump is spoken only when the complete contiguous range is present, so a
missing entry can never silently omit part of the difference.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

MAX_CHANGELOG_BYTES = 64 * 1024
MAX_SUMMARY_CHARS = 120
MAX_NOTE_CHARS = 280
_VERSION_RE = re.compile(r"^tsuitate-brain-v([1-9][0-9]{0,3})$")
CHANGELOG_PATH = Path(__file__).resolve().parent / "tsuitate_brain_changelog.json"


def _valid_summary(value) -> bool:
    return (
        isinstance(value, str)
        and 20 <= len(value) <= MAX_SUMMARY_CHARS
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
        and "http" not in value.lower()
        and "```" not in value
    )


def load_summaries(path: Path = CHANGELOG_PATH) -> dict[str, str]:
    try:
        path = Path(path)
        if path.is_symlink() or path.stat().st_size > MAX_CHANGELOG_BYTES:
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    versions = raw.get("versions")
    if raw.get("schemaVersion") != 1 or not isinstance(versions, dict) or len(versions) > 200:
        return {}
    result = {}
    for version, item in versions.items():
        if _VERSION_RE.fullmatch(version) is None or not isinstance(item, dict):
            return {}
        summary = item.get("summary")
        if not _valid_summary(summary):
            return {}
        result[version] = summary.strip()
    return result


def _version_number(version) -> int | None:
    if not isinstance(version, str):
        return None
    match = _VERSION_RE.fullmatch(version)
    return int(match.group(1)) if match else None


def brain_change_text(previous_version, current_version, *, summaries=None) -> str | None:
    """Viewer-facing cumulative change note, or ``None`` when incomplete.

    The note is emitted only for a forward numeric version jump whose entire
    contiguous range has curated summaries. Rollbacks, same versions, custom
    candidate names, missing previous versions and missing changelog entries
    are silently absent rather than paraphrased into a false claim.
    """
    previous = _version_number(previous_version)
    current = _version_number(current_version)
    if previous is None or current is None or current <= previous or current - previous > 20:
        return None
    if summaries is None:
        summaries = load_summaries()
    parts = []
    for number in range(previous + 1, current + 1):
        summary = summaries.get(f"tsuitate-brain-v{number}") if isinstance(summaries, dict) else None
        if not _valid_summary(summary):
            return None
        parts.append(f"v{number}では{summary}")
    if previous + 1 == current:
        head = f"前回はbrain v{previous}、今回はv{current}です。"
    else:
        head = f"前回はbrain v{previous}、今回はv{current}です。間の更新も含めて紹介します。"
    note = head + "".join(parts) + "いずれも合法と断定せず、候補の順序を変える調整です。"
    return note if len(note) <= MAX_NOTE_CHARS else None
