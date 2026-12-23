"""The overlay shows the Hanjuku card and left-gap UI for every family member.

The speedrun corner produces the same feed as the original corner; a header
match on ``hanjuku-hero`` alone hid its minimap and decision toasts.
"""
from __future__ import annotations

import re
from pathlib import Path

from docich.hanjuku_family import FAMILY

OVERLAY = Path(__file__).resolve().parents[1] / "overlays" / "direct_broadcast_overlay.html"


def _header_pattern() -> re.Pattern:
    body = OVERLAY.read_text(encoding="utf-8")
    body = body[body.index("function hanjukuView("):]
    found = re.search(r"if \(!/(.+?)/m\.test\(text\)\) return null;", body)
    assert found
    return re.compile(found.group(1).replace("\\/", "/"), re.MULTILINE)


def test_every_family_member_gets_the_hanjuku_view():
    pattern = _header_pattern()
    for game in FAMILY:
        assert pattern.search(f"SOREN/CORNER: RETRO / {game} / 進行中"), game
    assert not pattern.search("SOREN/CORNER: RETRO / nethack / 進行中")
