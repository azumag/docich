"""Marker-aware stripping of ===NAME=== auxiliary blocks (docich#7714).

Single implementation shared by the comment guard, the semantic-quality
helper, and the comment shell path. Kept dependency-free so shell-invoked
helpers can import it without booting the heavier docich modules.
"""

from __future__ import annotations

import re

AUXILIARY_MARKER_RE = re.compile(r"^\s*===[A-Z_]+===\s*$")


def strip_auxiliary_blocks(text: str) -> str:
    """Drop ``===NAME===`` auxiliary blocks from a candidate before validation.

    Models append ``===ADVICE===`` / ``===COMMENT_ADVICE===`` /
    ``===CODEX_ADVICE===`` / ``===SING===`` / ``===SOVIET_THEME===`` blocks
    after the spoken reply.  The shell extracts them after candidate
    validation; validating the raw text would make the final marker line fail
    the terminal-punctuation / comma-pause speech-quality checks.

    Blocks are same-name pairs: only ``===NAME===`` closes an open ``NAME``
    block.  A different marker inside an open block is malformed input, not a
    close — treating it as a toggle would leak the memo into the validated
    text or swallow later content that was never inside any block.
    """
    if not isinstance(text, str) or not text:
        return text
    kept = []
    open_marker: str | None = None
    for raw in text.splitlines():
        marker = AUXILIARY_MARKER_RE.match(raw)
        if marker:
            name = raw.strip()
            if open_marker is None:
                open_marker = name
                continue
            if name == open_marker:
                open_marker = None
                continue
            continue
        if open_marker is None:
            kept.append(raw)
    return "\n".join(kept).strip()
