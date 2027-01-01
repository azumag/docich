"""Trusted parser for the nInvaders 80x24 tmux pane.

Glyph semantics below were measured on the real game (2026-09-19, 0.1 s
polling) — they are NOT the ones the first bot assumed:

* ``!``  the player's own missile: rises from the cannon, ~25 rows/s, one at a
         time.  It is never a threat.
* ``:``  an alien bomb: falls ~8 rows/s and is the only thing that kills.
* ``#``  destructible barriers (own missiles fired from under one are wasted).
* ``/-^-\\`` the cannon (5 wide, ``^`` is the centre) on the row above the
         status line; the status line is ``Level: NN Score: NNNNNNN Lives: ...``.
* aliens are 3 chars wide and animate between two frames.  The sprite set
  depends on level: rows use ``,^,``/``.-.``, ``_O-``/``-O_``,
  ``-o-``/``/o\\`` at level 1, ``o=o``/``o-o``, ``<O>``/``<o>``,
  ``_x_``/``-x-`` at level 2, and ``*^*``/``o^o``, ``\\_/``/``/~\\``,
  ``o o``/``oo `` at level 3.
* a match ends with a "GAME OVER" screen drawn as giant ``#`` block letters
  (rows ~7-17, ~2 s, the status line stays) and then returns to the title
  screen (``Press SPACE to start``).  The literal text "Game Over" never
  appears, so text matching cannot detect the end of a match.

Everything here is stdlib-only and never raises: policy code (untrusted) only
ever sees the dict returned by :func:`parse`.
"""
from __future__ import annotations

import re

COLS = 80
ROWS = 24
TITLE_MARK = "Press SPACE to start"
CANNON = "/-^-\\"
STATUS_RE = re.compile(r"Level:\s*(\d+)\s+Score:\s*(\d+)")
UFO_RE = re.compile(r"<[ o]{3}>")
ALIEN_SPRITES = frozenset((
    ",^,", "_O-", "-o-", "o=o", "<O>", "_x_", "*^*", "\\_/", "o o",
    ".-.", "-O_", "/o\\", "o-o", "<o>", "-x-", "o^o", "/~\\", "oo ",
))
BANNER_MIN_HASHES = 15  # '#' cells above row 15; barriers never sit that high


def _is_gameover(lines: list[str]) -> bool:
    return sum(line.count("#") for line in lines[:15]) >= BANNER_MIN_HASHES


def classify(text: str) -> str:
    """'title' | 'gameover' | 'play' | 'other' (transition/unknown)."""
    if not isinstance(text, str):
        return "other"
    if TITLE_MARK in text:
        return "title"
    if STATUS_RE.search(text):
        return "gameover" if _is_gameover(text.splitlines()) else "play"
    return "other"


def _status_row(lines: list[str]) -> int | None:
    for y in range(len(lines) - 1, -1, -1):
        if STATUS_RE.search(lines[y]):
            return y
    return None


def _sprite_hit_kind(line: str, centre: int) -> str | None:
    """Return exact/shot for a width-three alien sprite centred at ``centre``.

    Adjacent aliens are drawn with no separating space, so a contiguous-run
    parser cannot recover column positions once some columns are missing.
    Matching the fixed width-three sprites preserves the exact grid position.
    A bomb or our missile can overwrite one cell of a live sprite; accept that
    single-cell overwrite as a hit so the alien still blocks the firing lane.
    """
    start = centre - 1
    if start < 0 or start + 3 > len(line):
        return None
    window = line[start:start + 3]
    if window in ALIEN_SPRITES:
        return "exact"
    if window == "   ":
        return None
    for sprite in ALIEN_SPRITES:
        mismatches = [i for i in range(3) if window[i] != sprite[i]]
        if len(mismatches) == 1 and window[mismatches[0]] in ":!":
            return "shot"
    return None


def _formation_residue(lines: list[str]) -> int | None:
    """Infer the shared x modulo-3 residue of the rigid alien formation.

    Exact sprites are cheap and unambiguous enough to seed the grid.  Only when
    every visible alien is shot-damaged (a rare end-of-wave case) do we fall
    back to the slower one-cell-overwrite match for residue inference.
    """
    counts = [0, 0, 0]
    for line in lines:
        for centre in range(1, len(line) - 1):
            start = centre - 1
            if line[start:start + 3] in ALIEN_SPRITES:
                counts[centre % 3] += 1
    best = max(range(3), key=counts.__getitem__)
    if counts[best] and counts.count(counts[best]) == 1:
        return best

    # Adjacent ``o o``/``oo `` sprites can form one exact-looking window across
    # their boundary.  When that artifact ties with the true grid (or when the
    # only true sprites are shot-damaged), use one-cell-overwrite matches as a
    # tie-break instead of letting residue zero win by tuple ordering.
    hit_counts = [0, 0, 0]
    for line in lines:
        for centre in range(1, len(line) - 1):
            if _sprite_hit_kind(line, centre) is not None:
                hit_counts[centre % 3] += 1
    best = max(range(3), key=lambda r: (counts[r], hit_counts[r]))
    if hit_counts[best]:
        return best
    return None


def _alien_runs(line: str, y: int, residue: int | None) -> list[tuple[int, int]]:
    if residue is None:
        return []
    return [
        (centre, y)
        for centre in range(1, len(line) - 1)
        if centre % 3 == residue and _sprite_hit_kind(line, centre) is not None
    ]


def parse(text: str, tick: int = 0) -> dict:
    """Structured view of one pane capture.  Always returns a full dict."""
    obs: dict = {
        "tick": int(tick), "kind": classify(text), "cols": COLS, "rows": ROWS,
        "player": None, "player_hit": False, "bombs": [], "missiles": [],
        "aliens": [], "barriers": [], "ufo": None,
        "score": None, "level": None, "lives": None, "text": text if isinstance(text, str) else "",
    }
    if not isinstance(text, str):
        return obs
    try:
        lines = [line[:COLS].ljust(COLS) for line in text.splitlines()]
        status_y = _status_row(lines)
        if status_y is not None:
            m = STATUS_RE.search(lines[status_y])
            obs["level"], obs["score"] = int(m.group(1)), int(m.group(2))
            tail = lines[status_y].split("Lives:", 1)
            obs["lives"] = tail[1].count("/-\\") + 1 if len(tail) == 2 else None
        if obs["kind"] != "play":
            return obs
        limit = status_y if status_y is not None else len(lines)
        player = None
        for y in range(limit - 1, -1, -1):
            idx = lines[y].find(CANNON)
            if idx >= 0:
                player = (idx + 2, y)
                break
        obs["player"] = player
        obs["player_hit"] = obs["kind"] == "play" and player is None
        for y in range(limit):
            line = lines[y]
            for x, ch in enumerate(line):
                if ch == ":":
                    obs["bombs"].append((x, y))
                elif ch == "!":
                    obs["missiles"].append((x, y))
                elif ch == "#" and len(obs["barriers"]) < 400:
                    obs["barriers"].append((x, y))
        alien_stop = player[1] if player else limit
        alien_lines = []
        for y in range(alien_stop):
            line = lines[y]
            m = UFO_RE.search(line) if y <= 2 else None
            if m:
                obs["ufo"] = (m.start() + 2, y)
                line = line[: m.start()] + " " * (m.end() - m.start()) + line[m.end():]
            alien_lines.append(line)
        residue = _formation_residue(alien_lines)
        for y, line in enumerate(alien_lines):
            obs["aliens"].extend(_alien_runs(line, y, residue))
    except Exception:  # noqa: BLE001 - parsing must never break the play loop
        pass
    return obs


def obs_for_policy(obs: dict) -> dict:
    """JSON-safe copy handed to (untrusted) policy code."""
    out = dict(obs)
    for key in ("player", "ufo"):
        if out.get(key) is not None:
            out[key] = list(out[key])
    for key in ("bombs", "missiles", "aliens", "barriers"):
        out[key] = [list(p) for p in out[key]]
    return out
