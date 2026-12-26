"""Public-information NetHack TTY observation normalization.

This parser is intentionally conservative.  It only derives information that
is visibly present in the terminal frame and never attempts to inspect NetHack
process memory, map internals, unseen monsters, unidentified item identity, or
other hidden state.

The normalized contract is shared by the layered gameplay policy.  It is not
coupled to the spectator's graphical tile mapping.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


DEFAULT_COLS = 80
DEFAULT_ROWS = 24

_STATUS_PATTERNS = {
    "hp": re.compile(r"\bHP:\s*(-?\d+)\((\d+)\)", re.IGNORECASE),
    "power": re.compile(r"\bPw:\s*(-?\d+)\((\d+)\)", re.IGNORECASE),
    "ac": re.compile(r"\bAC:\s*(-?\d+)", re.IGNORECASE),
    "experience_level": re.compile(r"\b(?:Exp|Xp):\s*(\d+)", re.IGNORECASE),
    "dungeon_level": re.compile(r"\bDlvl:\s*(\d+)", re.IGNORECASE),
    "gold": re.compile(r"(?:\$|Gold):\s*(\d+)", re.IGNORECASE),
    "turn": re.compile(r"\bT:\s*(\d+)", re.IGNORECASE),
}

# Visible status conditions only.  Keep the canonical spelling in the output
# so downstream policy/config does not depend on capitalization from a port.
_CONDITIONS = (
    "Hungry",
    "Weak",
    "Fainting",
    "Fainted",
    "Starved",
    "Blind",
    "Conf",
    "Stun",
    "Hallu",
    "Sick",
    "Stone",
    "TermIll",
    "FoodPois",
    "Ill",
    "Slime",
    "Strngl",
    "Deaf",
    "Lev",
    "Fly",
    "Ride",
)
VISIBLE_CONDITIONS = frozenset(_CONDITIONS)
PROMPT_KINDS = frozenset({"none", "more", "yes_no", "direction", "selection", "text", "unknown"})


@dataclass(frozen=True)
class Vitals:
    hp: int | None = None
    hp_max: int | None = None
    power: int | None = None
    power_max: int | None = None
    ac: int | None = None
    experience_level: int | None = None
    dungeon_level: int | None = None
    gold: int | None = None
    turn: int | None = None

    @property
    def hp_ratio(self) -> float | None:
        if self.hp is None or self.hp_max is None or self.hp_max <= 0:
            return None
        return max(0.0, min(1.0, self.hp / self.hp_max))


@dataclass(frozen=True)
class NethackObservation:
    raw_text: str
    message: str
    map_rows: tuple[str, ...]
    status_lines: tuple[str, ...]
    player: tuple[int, int] | None
    vitals: Vitals
    conditions: tuple[str, ...]
    prompt: str

    def local_map(self, radius: int = 2) -> tuple[str, ...]:
        """Return a visible square around the player, preserving raw glyphs."""
        if type(radius) is not int or radius < 0 or radius > 8:
            raise ValueError("radius must be an integer between 0 and 8")
        if self.player is None:
            return ()
        px, py = self.player
        result: list[str] = []
        for y in range(py - radius, py + radius + 1):
            chars: list[str] = []
            for x in range(px - radius, px + radius + 1):
                if y < 0 or y >= len(self.map_rows):
                    chars.append(" ")
                    continue
                row = self.map_rows[y]
                chars.append(row[x] if 0 <= x < len(row) else " ")
            result.append("".join(chars))
        return tuple(result)

    def visible_neighbors(self) -> tuple[str, ...]:
        """Return the eight raw visible glyphs around the player."""
        if self.player is None:
            return ()
        px, py = self.player
        values: list[str] = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                y, x = py + dy, px + dx
                if y < 0 or y >= len(self.map_rows):
                    values.append(" ")
                    continue
                row = self.map_rows[y]
                values.append(row[x] if 0 <= x < len(row) else " ")
        return tuple(values)

    def public_summary(self) -> dict[str, object]:
        """Small serializable summary suitable for policy/LLM input."""
        return {
            "message": self.message,
            "prompt": self.prompt,
            "player": list(self.player) if self.player is not None else None,
            "vitals": {
                "hp": self.vitals.hp,
                "hp_max": self.vitals.hp_max,
                "hp_ratio": self.vitals.hp_ratio,
                "power": self.vitals.power,
                "power_max": self.vitals.power_max,
                "ac": self.vitals.ac,
                "experience_level": self.vitals.experience_level,
                "dungeon_level": self.vitals.dungeon_level,
                "gold": self.vitals.gold,
                "turn": self.vitals.turn,
            },
            "conditions": list(self.conditions),
            "local_map": list(self.local_map()),
        }


def _message_may_wrap(raw_lines: list[str], cols: int) -> bool:
    """Reject an ambiguous top line without interpreting map glyphs as prose.

    The message window's own rows are the evidence: a top row that fits below
    the one-column margin never wraps, and a top row that fills the line is a
    wrap only when the row directly under it carries the continuation (NetHack
    pushes the map down by exactly the wrapped rows). Rows further down may be
    walls, corridors or creatures, so they are never consulted.

    This matters because a message that *fits* the full width is common: the
    79-column ``welcome to NetHack! ... Samurai.`` banner measured on
    production 2026-09-23 (cols=80) used to classify as ``unknown``, which
    blocked every input forever (owner decision 2026-09-23: use the presence
    of a continuation row instead of the line length alone). A genuinely
    wrapped question still shows its continuation on the next row and keeps
    the fail-closed ``unknown`` classification; short word-wrapped questions
    without markers remain undetectable exactly as before.
    """
    if not raw_lines or not raw_lines[0].rstrip():
        return False
    if len(raw_lines[0].rstrip()) < cols - 1:
        return False
    # The top row fills the line: only a non-blank next row proves a wrap.
    if len(raw_lines) < 2:
        return True
    return bool(raw_lines[1].rstrip())


def _more_marker_on_next_row(raw_lines: list[str], cols: int) -> bool:
    """True when NetHack had to push ``--More--`` to row one.

    TTY ``more()`` moves the marker to the next row once the cursor reaches
    ``CO - 8``, so on an 80-column terminal a 72-column message is already
    enough. Only a bare marker counts; anything else stays possible wrap text.
    """
    return (
        len(raw_lines) >= 2
        and cols >= len("--More--")
        and len(raw_lines[0].rstrip()) >= cols - len("--More--")
        and raw_lines[1].strip() == "--More--"
    )


_MORE_ROW_SUFFIX_RE = re.compile(r"--more--$", re.IGNORECASE)
_SENTENCE_END_RE = re.compile(r"[.!][\"')\]}]*$")
_INITIAL_WELCOME_RE = re.compile(
    r"^(?:Salutations|Konnichi wa|Aloha|Hello|Velkommen) "
    r"[A-Za-z0-9_]{1,31}, welcome to NetHack!\s+You are\s+an?\s+"
)
# NetHack word-wraps the initial greeting, so the role name can share the
# continuation row with the pager marker: ``Archeologist.--More--``. That
# exact shape is still one visible pager, unlike arbitrary prose beside a
# lower marker.
_WRAPPED_WELCOME_ROLE_MORE_RE = re.compile(r"^[A-Za-z][A-Za-z'\-]{0,39}\.--More--$")


def _more_marker_on_message_row(message: str) -> bool:
    """True when the top row itself ends with the bare pager marker.

    ``more()`` keeps ``--More--`` on the message row while the cursor is still
    below ``CO - 8``, so a ~71-column message plus the marker fills the row.
    The wrap heuristic then saw a full-width row above a non-blank map row and
    classified a pageable statement as ``unknown`` forever (#2271): NetHack is
    turn-based, the frame never changed without input, and the run stalled
    until the corner's stall guard fired. Only a trailing bare marker counts;
    question-bearing rows keep their precedence in :func:`_prompt_kind`.
    """
    return _MORE_ROW_SUFFIX_RE.search(message.strip()) is not None


def _wrapped_statement_more(row: str) -> bool:
    stripped = row.strip()
    if not stripped.lower().endswith("--more--"):
        return False
    statement = stripped[:-len("--More--")].rstrip()
    return bool(statement) and _SENTENCE_END_RE.search(statement) is not None


_PROMPT_STEM_RE = re.compile(
    r"\s*(?:really\b|(?:would|could|should|do|did|can|will|are) you\b)"
)
_BRACKET_PROMPT_RE = re.compile(r"\[[^\]]+\]")
_MENU_PAGE_RE = re.compile(r"\((?:end|\d+ of \d+)\)")


def _is_sentence_message(msg: str) -> bool:
    """True for a sentence-terminated message that is not an input prompt.

    #2271: a resumed run reprinted the dust engraving
    ``Something is written here in the dust. You read: "?d acra ??m".``.
    The blanket "the message contains ``?``" rule classified that statement as
    a blocking question, so the brain held with zero actions for the whole run
    and the corner's stall guard ended it. Real NetHack prompts end with
    ``?``, ``)`` or ``:`` -- never a sentence period -- and every specific
    prompt form keeps its precedence above. A trailing ``.`` therefore marks
    prose, not an input request.
    """
    if not msg.rstrip().endswith("."):
        return False
    return not (
        _PROMPT_STEM_RE.match(msg)
        or msg.rstrip().endswith(":")
        or _BRACKET_PROMPT_RE.search(msg)
        or _MENU_PAGE_RE.search(msg)
    )


def _prompt_kind(message: str, *, may_wrap: bool) -> str:
    # Only row zero is the unambiguous message region of the classic TTY.
    # In particular, armor '[' next to monsters 'y'/'n' in the map is NOT a
    # yes/no question. Lower pager rows reuse this only to reject input;
    # they never authorize a question answer from map vocabulary.
    # Do not reconstruct or authorize wrapped save/attack confirmations.
    if may_wrap:
        return "unknown"
    msg = message.lower()
    if "what direction" in msg:
        return "direction"
    if "(y/n)" in msg or "[yn" in msg or "yes or no" in msg:
        return "yes_no"
    if (
        "call a" in msg
        or "name an" in msg
        or re.search(r"\bwhat do you want to (?:call|name) (?:this|these|the|a|an)\b", msg)
    ):
        return "text"
    if "what do you want to" in msg or "pick an object" in msg:
        return "selection"
    # Unknown questions/menus are blocking, even with a stale map and status
    # behind them. Never interpret a movement key (notably diagonal y/n) as an
    # answer. A known question takes precedence over a stale More marker.
    if (
        # A sentence-terminated statement may quote '?' (engravings, rumors)
        # without asking anything; treating it as a prompt froze #2271 runs.
        ("?" in msg and not _is_sentence_message(msg))
        or msg.rstrip().endswith(":")
        or re.search(r"\[[^\]]+\]", msg)
        or re.search(r"\((?:end|\d+ of \d+)\)", msg)
        # An incomplete, recognizable question stem is blocking on its own.
        # This is NOT general word-wrap detection and never uses a map row.
        or re.match(r"\s*(?:really\b|(?:would|could|should|do|did|can|will|are) you\b)", msg)
    ):
        return "unknown"
    if "--more--" in msg:
        return "more"
    return "none"


def _looks_like_status_attributes(line: str) -> bool:
    """True for the status block's name/attributes row (``St:``/``Dx:`` ...).

    The tty status block is two rows: the name and attribute row sits directly
    above the HP/Dlvl row. Only the HP row carries the fields
    :func:`_looks_like_status` requires, so without this check the attribute
    row is mistaken for the bottom map row. Its letters (``S``, ``D``, ``C``,
    ``I``, ``W``, ``h`` ...) then parse as creature glyphs -- harness val5-a
    spent 840 iterations bumping a phantom ``creature`` that was really the
    ``I`` of ``In:9`` one row below the hero standing on the last map row.
    """
    return bool(
        re.search(r"(?<![A-Za-z])St:\d", line)
        and re.search(r"(?<![A-Za-z])Dx:\d", line)
    )


def _looks_like_status(line: str) -> bool:
    """True when a row carries NetHack's fixed status fields.

    The status block always includes HP (and almost always dungeon level); a
    map row or message row never does. Requiring both keeps a stray ``HP:`` in
    prose from being mistaken for the status block.
    """
    return bool(
        _STATUS_PATTERNS["hp"].search(line)
        and _STATUS_PATTERNS["dungeon_level"].search(line)
    )


def _parse_vitals(status: str) -> Vitals:
    hp_match = _STATUS_PATTERNS["hp"].search(status)
    power_match = _STATUS_PATTERNS["power"].search(status)

    def one(name: str) -> int | None:
        match = _STATUS_PATTERNS[name].search(status)
        return int(match.group(1)) if match else None

    return Vitals(
        hp=int(hp_match.group(1)) if hp_match else None,
        hp_max=int(hp_match.group(2)) if hp_match else None,
        power=int(power_match.group(1)) if power_match else None,
        power_max=int(power_match.group(2)) if power_match else None,
        ac=one("ac"),
        experience_level=one("experience_level"),
        dungeon_level=one("dungeon_level"),
        gold=one("gold"),
        turn=one("turn"),
    )


def normalize_tty(
    text: str,
    *,
    cols: int = DEFAULT_COLS,
    rows: int = DEFAULT_ROWS,
    pane_cursor: tuple[int, int] | None = None,
) -> NethackObservation:
    """Normalize one classic terminal frame using visible information only.

    ``pane_cursor`` is the terminal cursor in pane coordinates ``(x, y)``
    (``y`` counts the message row as row 0).  NetHack leaves that cursor on
    the player square while waiting for input, so it may disambiguate which
    of several ``@`` glyphs is the player; it never invents a player where
    no ``@`` glyph matches, and anything malformed is ignored.
    """
    if type(cols) is not int or cols < 1:
        raise ValueError("cols must be a positive integer")
    if type(rows) is not int or rows < 3:
        raise ValueError("rows must be an integer >= 3")

    raw_lines = text.splitlines()
    lines = [(line[:cols]).ljust(cols) for line in raw_lines[:rows]]
    while len(lines) < rows:
        lines.append(" " * cols)

    message = lines[0].rstrip()
    # NetHack does not always place the status block on the last two rows: the
    # message/--More-- line and the trailing blank row can push it up (for
    # example the intro screen shows ``--More--`` above the status lines). Find
    # the status rows by their fixed vitals fields instead of by position, then
    # treat every earlier non-message row as visible map.
    status_indexes = [
        index
        for index, line in enumerate(lines)
        if index > 0 and _looks_like_status(line)
    ]
    if status_indexes:
        first_status = min(status_indexes)
        # The attributes row (name, St/Dx/Co/In/Wi/Ch, alignment) sits directly
        # above the HP row and carries neither HP nor Dlvl; include it in the
        # status block explicitly or its letters leak into the bottom map row.
        if first_status > 1 and _looks_like_status_attributes(lines[first_status - 1]):
            first_status -= 1
        # Every non-blank row from the first status row down belongs to the
        # status block (it can span multiple rows, e.g. conditions on the next
        # line). The map is the rows between the message and the status block.
        status_lines = tuple(
            line.rstrip() for line in lines[first_status:] if line.rstrip()
        )
        map_rows = tuple(lines[1:first_status])
    else:
        # No status block is visible (menus/prompts). Fall back to the legacy
        # contract so existing callers and fixtures are unchanged.
        status_lines = tuple(line.rstrip() for line in lines[-2:] if line.rstrip())
        map_rows = tuple(lines[1:-2])

    players: list[tuple[int, int]] = []
    for y, row in enumerate(map_rows):
        for x, char in enumerate(row):
            if char == "@":
                players.append((x, y))
    # During menus/prompts '@' may be absent.  Multiple visible '@' glyphs are
    # ambiguous (the player plus a human-class monster/clone glyph), so fail
    # soft rather than guessing -- unless the pane cursor, which NetHack
    # parks on the player square at the input wait, names exactly one of
    # them.  Map rows start at pane row 1 (row 0 is the message), hence the
    # ``- 1`` on y.  A cursor that matches no candidate changes nothing.
    player = players[0] if len(players) == 1 else None
    if (
        player is None
        and len(players) > 1
        and isinstance(pane_cursor, (tuple, list))
        and len(pane_cursor) == 2
    ):
        cursor_x, cursor_y = pane_cursor
        if (
            type(cursor_x) is int
            and type(cursor_y) is int
            and cursor_x >= 0
            and cursor_y >= 1
        ):
            candidate = (cursor_x, cursor_y - 1)
            if candidate in players:
                player = candidate

    status = " ".join(status_lines)
    status_lower = status.lower()
    conditions = tuple(
        condition
        for condition in _CONDITIONS
        if re.search(rf"(?<![A-Za-z]){re.escape(condition.lower())}(?![A-Za-z])", status_lower)
    )
    more_on_next_row = _more_marker_on_next_row(raw_lines, cols)
    # A trailing marker on the message row itself is a visible pager signal and
    # must not be lost to the wrap heuristic (see _more_marker_on_message_row).
    more_on_message_row = _more_marker_on_message_row(message)
    prompt = _prompt_kind(
        message,
        may_wrap=False
        if (more_on_next_row or more_on_message_row)
        else _message_may_wrap(raw_lines, cols),
    )
    wrapped_welcome_more = bool(
        len(lines) >= 2
        and _INITIAL_WELCOME_RE.match(message)
        and not message.rstrip().endswith(".")
        and _WRAPPED_WELCOME_ROLE_MORE_RE.fullmatch(lines[1].strip())
    )
    if wrapped_welcome_more and prompt == "none":
        prompt = "more"
    wrapped_statement = (
        len(lines) >= 2
        and _wrapped_statement_more(lines[1])
        and _SENTENCE_END_RE.search(message.strip()) is None
    )
    if wrapped_statement and prompt in {"none", "unknown"}:
        prompt = "more"
    # Preserve every top-row prompt signal before accepting the next-row marker.
    if more_on_next_row and prompt == "none":
        prompt = "more"
    # A multiline pager can overlay the dungeon after the startup gate has
    # already seen a player and vitals. Its marker is below row one, sometimes
    # beside the remaining wall/floor cells. Accept only a bare marker or one
    # separated from those cells by a space, within the visible pre-status
    # rows. Top-row questions and ambiguous wraps retain their precedence;
    # arbitrary lower-row prose and map prompt vocabulary are not answers.
    pager_end = min(status_indexes) if status_indexes else len(lines) - 2
    marker_row = next((
        index for index in range(2, pager_end)
        if re.fullmatch(r"(?:[ .|+#-]* )?--More--", lines[index].strip())
    ), None)
    # A recognized floor listing is generated text wherever it sits, and its
    # marker can share the row with arbitrary terrain/item glyphs (validation
    # val7-a: "|......<..|  --More--" beside the stairs). The strict scan
    # above deliberately stays conservative for unrecognized pages, so the
    # listing uses row-end detection of its own.
    loose_marker_row = next((
        index for index in range(2, pager_end)
        if lines[index].rstrip().endswith("--More--")
    ), None)
    # The standard legacy intro heading ends in ':', which otherwise denotes
    # an unknown input prompt. Recognize this one upstream dat/quest.lua page
    # by its complete heading and creation-story anchors, not by punctuation
    # alone. A question/selection anywhere in that page still blocks it.
    # The page ends at its marker. The remaining dungeon/status glyphs below
    # it are not prose (notably armor '[' and the player attribute heading).
    # TTY overlay text does not erase the dungeon cells before its starting
    # column. Validation r0 therefore showed ``--- Things that are here:``:
    # the dashes were pre-existing wall glyphs, not part of the generated
    # heading. Treat the exact heading as a row suffix; the trailing
    # ``--More--`` evidence above still has to be present before it can
    # authorize advancing a page.
    floor_heading = re.compile(r"[^A-Za-z]*(?:Other things|Things) that (?:are|you feel) here:$")
    floor_page = lines[1:loose_marker_row] if loose_marker_row is not None else []
    floor_listing = (
        re.fullmatch(
            r"(?:Other things|Things) that (?:are|you feel) here:", message.strip()
        ) is not None
        or any(
            floor_heading.fullmatch(row.strip())
            for row in floor_page
        )
    )
    floor_has_input = any(
        _prompt_kind(row.strip(), may_wrap=False) != "none"
        for row in floor_page
        if not floor_heading.fullmatch(row.strip())
    )
    if (
        loose_marker_row is not None
        and floor_listing
        and not floor_has_input
        and prompt in ("none", "unknown")
    ):
        prompt = "more"
    intro_rows = lines[1:marker_row] if marker_row is not None else []
    # The floor-listing heading itself ends in ':' and would otherwise count
    # as input prompt evidence. It is generated text wherever the overlay
    # places it (row zero or deeper), so exclude it before scanning the page.
    page_has_input = any(
        _prompt_kind(row.strip(), may_wrap=False) != "none"
        for row in intro_rows
        if not floor_heading.fullmatch(row.strip())
    )
    legacy_intro = (
        re.fullmatch(r"It is written in the Book of [A-Za-z][A-Za-z '\-]{0,47}:", message.strip())
        and any(re.match(r"\s*After the Creation,.*\bMoloch\b", row) for row in intro_rows)
        and any("Marduk the Creator" in row for row in intro_rows)
    )
    if marker_row is not None and page_has_input and prompt == "none":
        prompt = "unknown"
    if (marker_row is not None and not page_has_input
            and (prompt == "none" or (prompt == "unknown" and (legacy_intro or floor_listing)))):
        prompt = "more"

    return NethackObservation(
        raw_text=text,
        message=message,
        map_rows=map_rows,
        status_lines=status_lines,
        player=player,
        vitals=_parse_vitals(status),
        conditions=conditions,
        prompt=prompt,
    )
