"""Production action arbitration for NetHack waits and visible doors (#490).

Safety is a bounded command contract, not a promise that the hero survives.
A normal bump may fight a hostile creature or displace a pet. It is allowed
only after visible retreat fails; door opening is limited to a verified
adjacent target and a matching prompt on the next frame. Force-fight and
affirmative confirmations are never generated. See
``docs/games/nethack-progress-contract.md``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .actions import Action
from .nethack_exploration import (
    CARDINAL,
    COMESTIBLE_GLYPHS,
    DIRECTIONS,
    DOMESTIC_PET_GLYPHS,
    ITEM_GLYPHS,
    MOVE_KEYS,
    OPEN_DOOR_GLYPHS,
    _glyph,
    move_target,
    visible_safe_step,
)
from .nethack_food import production_food_item
from .nethack_inventory import (
    parse_visible_inventory,
    production_healing_potion,
    production_throwable_item,
)
from .nethack_observation import NethackObservation
from .nethack_policy import (
    DESCEND_COMMAND, MAX_PRAY_DUNGEON_LEVEL, NethackLayeredPolicy, PRAY_RECOVERY_STEPS,
    PolicyDecision, SEVERE_RECOVERY_COMMAND, STEP_OUT_INTENTS, _has_any,
    _visible_creature_contact, at_extended_command_prompt, creature_glyph, decline_prompt,
    survival_prayer_needed, rest_action_for_hold, step_out_of_hold, turn_ready,
)


DoorKey = tuple[int, int, int]
MELEE_ENGAGE_GLYPHS = frozenset({
    ":", "a", "b", "g", "h", "i", "k", "l", "n", "o", "q",
    "r", "s", "t", "w", "x", "y", "z", "B", "F", "Z", "G",
})
# B (bat class) joined the engage list for the survival-tactics line: a bat is
# speed 20 and cannot be outrun, so the reviewed answer to a bat already in
# contact is the ordinary melee bump, never an endless retreat oscillation
# (validation 2026-12-24: 8+ turns of retreat beside a bat cost 4 HP). Z
# (zombie class) followed after validation val4-b: a kobold zombie beat the
# hero to death during a prayer freeze while the policy never once fought it.
# Zombies are slow melee-only creatures; the lower-case z in this list is the
# unrelated zruty. G is the gnome class (gnome/lord/king/gnomish wizard are
# ordinary early melee); the lower-case g already here is the rare gremlin.

# Reviewed locked-door recovery (#kick extended command), validated by the
# 2026-12-24 harness: a locked door sealed the whole level for 1023 turns in
# val2-b ("This door is locked."). Kicking is the only reviewed way through
# without a key: dokick.c breaks the door when rnl(35) < average ability, so
# a strong early hero succeeds within a few bounded kicks. The command uses
# the same one-key-per-frame extended-command flow as #pray: '#' then the
# word kick + Enter, then the direction of the verified adjacent locked door.
KICK_COMMAND = "#"
KICK_COMMAND_STEPS: tuple[tuple[str, object], ...] = tuple(
    (letter, at_extended_command_prompt) for letter in ("k", "i", "c", "k", "\n")
)
MAX_UNCHANGED_DOOR_CAPTURES = 3
# Acked answers (More / decline) re-sent while the same prompt frame persists.
MAX_ANSWERED_PROMPT_RESENDS = 3
# #2806: a key sent to probe the inventory or answer the eat prompt is given
# this many unchanged captures before the pending flow is abandoned.
MAX_UNCHANGED_INVENTORY_CAPTURES = 3
# A probe that found no safe food is not repeated every turn (viewing
# inventory is free but the listing rarely changes); after an eaten item the
# meal and the hunger state need a few turns to settle before re-probing.
INVENTORY_REPROBE_TURNS = 30
EAT_REPROBE_TURNS = 10

# Selection prompts whose bracket may be answered with a probed inventory letter.
_USE_PROMPT_RES = {
    "e": re.compile(
        r"What do you want to eat\?\s*\[([a-zA-Z$-]+)\s*(?:or\s+\?\*)?\]"),
    "q": re.compile(
        r"What do you want to drink\?\s*\[([a-zA-Z$-]+)\s*(?:or\s+\?\*)?\]"),
    "t": re.compile(
        r"What do you want to throw\?\s*\[([a-zA-Z$-]+)\s*(?:or\s+\?\*)?\]"),
}
_EMPTY_INVENTORY_RE = re.compile(
    r"empty-handed|not carrying anything", re.IGNORECASE)
_USE_START_INTENTS = {"e": "eat_start", "q": "quaff_start", "t": "throw_start"}
_USE_SELECT_INTENTS = {"e": "eat_select", "q": "quaff_select", "t": "throw_select"}
_START_COMMANDS = {intent: command for command, intent in _USE_START_INTENTS.items()}
_SELECT_COMMANDS = {intent: command for command, intent in _USE_SELECT_INTENTS.items()}


def _expand_inventory_letters(compact: str) -> frozenset[str] | None:
    # NetHack compacts contiguous inventory slots in item-use prompts, e.g.
    # [b-gp or ?*]. The range is terminal syntax, not the literal '-' key.
    letters: set[str] = set()
    i = 0
    while i < len(compact):
        char = compact[i]
        if i + 2 < len(compact) and compact[i + 1] == "-":
            end = compact[i + 2]
            same_kind = (
                char.islower() and end.islower()
            ) or (
                char.isupper() and end.isupper()
            )
            if not same_kind or ord(end) < ord(char):
                return None
            letters.update(chr(code) for code in range(ord(char), ord(end) + 1))
            i += 3
            continue
        if char == "-":
            return None
        letters.add(char)
        i += 1
    return frozenset(letters)


def _use_prompt_letters(command: str, obs: NethackObservation) -> frozenset[str] | None:
    raw_lines = obs.raw_text.splitlines()
    if not raw_lines or raw_lines[0].strip() != obs.message.strip():
        return None
    pattern = _USE_PROMPT_RES.get(command)
    match = pattern.fullmatch(obs.message.strip()) if pattern is not None else None
    return _expand_inventory_letters(match.group(1)) if match else None


_FLOOR_EAT_PROMPT_RE = re.compile(
    r"There (?:is|are) .+ here; eat (?:it|one)\? \[ynq\] \(n\)"
)


def _floor_eat_prompt(obs: NethackObservation) -> bool:
    raw_lines = obs.raw_text.splitlines()
    return (
        obs.prompt == "yes_no"
        and bool(raw_lines)
        and raw_lines[0].strip() == obs.message.strip()
        and _FLOOR_EAT_PROMPT_RE.fullmatch(obs.message.strip()) is not None
    )


@dataclass(frozen=True)
class _DoorTarget:
    key: DoorKey
    player: tuple[int, int]
    direction: str


_OPEN_DOOR_DIRECTION_PROMPT = re.compile(
    r"In what direction\?(?:\s*\[[^\r\n]*\])?", re.IGNORECASE
)


def _is_open_door_direction_prompt(obs: NethackObservation) -> bool:
    return (
        obs.prompt == "direction"
        and _OPEN_DOOR_DIRECTION_PROMPT.fullmatch(obs.message.strip()) is not None
    )


def _non_domestic_creature_contact(obs: NethackObservation) -> bool:
    return any(
        creature_glyph(glyph) and glyph not in {"d", "f", "u"}
        for glyph in obs.visible_neighbors()
    )


def _door_action_ready(obs: NethackObservation, *, direction_prompt: bool = False) -> bool:
    allowed_prompts = {"direction"} if direction_prompt else {"none"}
    return (
        obs.prompt in allowed_prompts
        and obs.player is not None
        and obs.vitals.dungeon_level is not None
        and obs.vitals.hp is not None
        and obs.vitals.hp > 0
        and obs.vitals.hp_max is not None
        and obs.vitals.hp_max > 0
        and "Fainted" not in obs.conditions
        and not _has_any(
            obs,
            NethackLayeredPolicy._SEVERE_CONDITIONS
            | NethackLayeredPolicy._MOVEMENT_IMPAIRING,
        )
        and not _non_domestic_creature_contact(obs)
    )


def _door_target_at(obs: NethackObservation, dx: int, dy: int, direction: str) -> _DoorTarget | None:
    if obs.player is None or obs.vitals.dungeon_level is None:
        return None
    x, y = obs.player[0] + dx, obs.player[1] + dy
    if _glyph(obs, (x, y)) != "+":
        return None
    return _DoorTarget((obs.vitals.dungeon_level, x, y), obs.player, direction)


def _next_unattempted_door(
    obs: NethackObservation, attempted_doors: set[DoorKey] | frozenset[DoorKey]
) -> _DoorTarget | None:
    if not _door_action_ready(obs):
        return None
    for dx, dy, direction in CARDINAL:
        target = _door_target_at(obs, dx, dy, direction)
        if target is not None and target.key not in attempted_doors:
            return target
    return None


def _door_target_matches(obs: NethackObservation, target: _DoorTarget | None) -> bool:
    player = obs.player
    if (
        target is None
        or not _is_open_door_direction_prompt(obs)
        or not _door_action_ready(obs, direction_prompt=True)
        or player is None
        or player != target.player
        or obs.vitals.dungeon_level != target.key[0]
    ):
        return False
    for dx, dy, direction in CARDINAL:
        if direction == target.direction:
            return (player[0] + dx, player[1] + dy) == target.key[1:] and _glyph(
                obs, target.key[1:]
            ) == "+"
    return False


HEALING_POTION_HP_RATIO = 0.4
RANGED_TARGET_GLYPHS = frozenset({
    ":", "a", "b", "g", "h", "i", "k", "l", "n", "o", "q", "r", "s",
    "t", "w", "x", "y", "z", "F",
})

_ATTACK_VERBS = r"(?:misses|hits|bites|stings|slashes|claws|kicks|butts|strikes|touches|gores|scratches|pierces)"
_HOSTILE_ATTACK_RE = re.compile(
    r"\bThe ([A-Za-z][A-Za-z -]*?) " + _ATTACK_VERBS + r"!"
)
_INVISIBLE_ATTACK_RE = re.compile(
    r"\bIt (?:misses|hits|bites|stings|slashes|claws|kicks|butts|strikes|touches|gores|scratches|pierces)!"
)
# Melee attack evidence is positional rather than species-wide: jackals share
# ``d`` with pet dogs and cats share ``f`` with pets. Twelve turns covers a
# slow counterattack without condemning an unrelated pet long after combat.
HOSTILE_POSITION_MEMORY_TURNS = 12
_HOSTILE_SPECIES_GLYPHS = {
    "jackal": "d",
    "fox": "d",
    "coyote": "d",
    "wild dog": "d",
    "kitten": "f",
    "housecat": "f",
    "large cat": "f",
    "jaguar": "f",
    "lynx": "f",
    "panther": "f",
    "tiger": "f",
    "pony": "u",
    "horse": "u",
    "warhorse": "u",
    "unicorn": "u",
}


def _hostile_message_glyphs(message: str) -> frozenset[str]:
    glyphs: set[str] = set()
    for match in _HOSTILE_ATTACK_RE.finditer(message):
        species = match.group(1).strip().lower()
        if species.startswith("invisible "):
            species = species[len("invisible "):]
        glyph = _HOSTILE_SPECIES_GLYPHS.get(species)
        if glyph is not None:
            glyphs.add(glyph)
    if _INVISIBLE_ATTACK_RE.search(message):
        # ``I`` is not a species: it is the last known position of an unseen
        # monster. A capital-It attack message is visible evidence that such a
        # creature is hostile, so the ordinary bump surface may target the
        # marker even though an unprovoked ``I`` remains unreviewed.
        glyphs.add("I")
    return frozenset(glyphs)


def _boulder_push_direction(
    obs: NethackObservation,
    explorer,
    *,
    preserve_item_route: bool = False,
) -> str | None:
    """A cardinal push when every visible non-boulder route has been visited.

    A boulder is not a creature and strict exploration treats it as permanent
    rock, so a one-wide corridor sealed by `` ` `` otherwise becomes an endless
    least-visited loop behind the blockage. Trying the ordinary push is safe:
    NetHack itself refuses impossible pushes without bypassing any prompt, and
    the bounded no-turn check marks the direction blocked after a failed push.
    Prefer still-unvisited visible terrain when there is any; only push after
    the visible pocket has been covered.
    """
    if preserve_item_route:
        return None
    if obs.player is None or obs.vitals.dungeon_level is None:
        return None
    memory = explorer.memory.levels.get(obs.vitals.dungeon_level)
    if memory is None:
        return None
    unvisited_route = False
    for _dx, _dy, key in DIRECTIONS:
        if not visible_safe_step(obs, key, explorer.opened_doors):
            continue
        target = move_target(obs, key)
        if target is not None and memory.visits.get(target, 0) == 0:
            unvisited_route = True
            break
    if unvisited_route:
        return None
    # A never-crossed floor item is a cheaper route experiment than pushing a
    # boulder. Once that tile has already been visited it is just part of the
    # explored pocket and must not suppress the push forever.
    for _dx, _dy, key in DIRECTIONS:
        target = move_target(obs, key)
        if (
            target is not None
            and _glyph(obs, target) in ITEM_GLYPHS
            and memory.visits.get(target, 0) == 0
        ):
            return None
    for _dx, _dy, key in CARDINAL:
        target = move_target(obs, key)
        if (
            target is not None
            and _glyph(obs, target) == "`"
            and (obs.player, key) not in explorer.blocked_steps
            and explorer.failed_pushes.get(
                (obs.vitals.dungeon_level, obs.player[0], obs.player[1], key), 0
            ) < 2
        ):
            return key
    return None


def _adjacent_positions(obs: NethackObservation) -> frozenset[tuple[int, int]]:
    if obs.player is None:
        return frozenset()
    return frozenset(
        target
        for target in (move_target(obs, key) for _dx, _dy, key in DIRECTIONS)
        if target is not None
    )


def _adjacent_creature_glyphs(
    obs: NethackObservation,
    hostile_glyphs: set[str] | frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    values: list[str] = []
    if obs.player is None:
        return ()
    for _dx, _dy, key in DIRECTIONS:
        target = move_target(obs, key)
        glyph = _glyph(obs, target) if target is not None else " "
        if creature_glyph(glyph) and (glyph != "I" or glyph in hostile_glyphs):
            values.append(glyph)
    return tuple(values)


def _low_hp_needs_healing(obs: NethackObservation) -> bool:
    ratio = obs.vitals.hp_ratio
    return ratio is not None and ratio <= HEALING_POTION_HP_RATIO


def _ranged_target_key(
    obs: NethackObservation,
    blocked_steps: set[tuple[tuple[int, int] | None, str]] | frozenset[tuple[tuple[int, int] | None, str]],
    extra_glyphs: set[str] | frozenset[str] = frozenset(),
    hostile_positions: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
) -> str | None:
    if obs.player is None:
        return None
    # ``I`` is a last-known-position marker rather than a visible target.
    # Melee evidence may make it bumpable, but the throw flow validates a
    # visible creature again after the selection prompt and must not open for
    # a target it cannot re-verify.
    extra_glyphs = frozenset(extra_glyphs) - {"I"}
    for _dx, _dy, key in DIRECTIONS:
        target = move_target(obs, key)
        if target is None:
            continue
        glyph = _glyph(obs, target)
        if (
            (
                glyph in RANGED_TARGET_GLYPHS
                or (glyph in extra_glyphs and target in hostile_positions)
            )
            and (obs.player, key) not in blocked_steps
        ):
            return key
    return None


def _throw_target_visible(
    obs: NethackObservation,
    pending_throw: tuple[tuple[int, int], int, str] | None,
) -> bool:
    if pending_throw is None or obs.player != pending_throw[0] or obs.vitals.dungeon_level != pending_throw[1]:
        return False
    player, _depth, direction = pending_throw
    for dx, dy, key in DIRECTIONS:
        if key == direction:
            return _glyph(obs, (player[0] + dx, player[1] + dy)) in (RANGED_TARGET_GLYPHS | DOMESTIC_PET_GLYPHS)
    return False


def _throw_target_matches(
    obs: NethackObservation,
    pending_throw: tuple[tuple[int, int], int, str] | None,
) -> bool:
    return _is_open_door_direction_prompt(obs) and _throw_target_visible(obs, pending_throw)


def gameplay_ready(obs: NethackObservation) -> bool:
    """Complete gameplay frame with no condition tier that makes a move unsafe.

    Movement and contact keep this gate (owner decision 2026-09-23): only the
    ``.`` wait became unconditional.
    """
    return (
        obs.prompt == "none" and obs.player is not None
        and obs.vitals.dungeon_level is not None
        and obs.vitals.hp is not None and obs.vitals.hp > 0
        and obs.vitals.hp_max is not None and obs.vitals.hp_max > 0
        and "Fainted" not in obs.conditions
        and not _has_any(obs, NethackLayeredPolicy._SEVERE_CONDITIONS)
    )


def movement_ready(obs: NethackObservation) -> bool:
    return gameplay_ready(obs) and not _has_any(obs, NethackLayeredPolicy._MOVEMENT_IMPAIRING)


def assert_production_safe(
    decision: PolicyDecision,
    obs: NethackObservation,
    *,
    attempted_doors: set[DoorKey] | frozenset[DoorKey] = frozenset(),
    pending_door: _DoorTarget | None = None,
    opened_doors: set[DoorKey] | frozenset[DoorKey] = frozenset(),
    down_stairs: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
    pending_use: tuple[str, str] | None = None,
    inventory_pending: bool = False,
    pending_throw: tuple[tuple[int, int], int, str] | None = None,
    hostile_positions: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
) -> None:
    """Check the observation as well as key shape at the final action boundary.

    In particular, 'n' means southeast on the map and no at a confirmation.
    A syntactic key allowlist alone cannot distinguish these contexts.
    """
    if not decision.actions:
        return
    if len(decision.actions) != 1:
        raise RuntimeError("production action must be one literal key")
    intent = decision.intent
    if intent == "close_inventory":
        # Escape is the cancel default for the inventory menu and for an eat
        # prompt whose bracket lost the probed letter. It is only produced
        # while a bounded inventory flow is pending, and never answers an
        # arbitrary prompt (the pending state, not the frame, authorizes it).
        if (decision.actions[0].type == "special"
                and decision.actions[0].key == "Escape" and inventory_pending):
            return
        raise RuntimeError("production action violates its observed context")
    if intent == "cancel_text_prompt":
        # The parser's ``text`` kind is intentionally narrow: optional call/name
        # prompts only. Escape cancels that cosmetic input without changing the
        # game state; unknown questions remain fail-closed.
        if (decision.actions[0].type == "special"
                and decision.actions[0].key == "Escape" and obs.prompt == "text"):
            return
        raise RuntimeError("production action violates its observed context")
    if decision.actions[0].type != "text":
        raise RuntimeError("production action must be one literal text key")
    key = decision.actions[0].text
    allowed = False
    if intent == "advance_message":
        allowed = key == " " and obs.prompt == "more"
    elif intent in {"decline_save", "decline_attack", "decline_burden"}:
        allowed = key == "n" and decline_prompt(obs) == intent
    elif intent in {"explore_step", "retreat_step"}:
        allowed = movement_ready(obs) and visible_safe_step(obs, key, opened_doors)
    elif intent == "unblock_step":
        # The last-resort step onto a visible floor item when no passable
        # neighbor exists. Items are safe to stand on; `+` (closed door and
        # spellbook share the glyph) stays outside this surface.
        target = move_target(obs, key)
        allowed = (
            movement_ready(obs) and target is not None
            and _glyph(obs, target) in ITEM_GLYPHS
            and not _non_domestic_creature_contact(obs)
        )
    elif intent == "food_item_step":
        target = move_target(obs, key)
        allowed = (
            movement_ready(obs) and target is not None
            and _glyph(obs, target) in COMESTIBLE_GLYPHS
            and not _non_domestic_creature_contact(obs)
        )
    elif intent == "push_boulder":
        target = move_target(obs, key)
        allowed = (
            movement_ready(obs) and target is not None
            and _glyph(obs, target) == "`"
            and key in {k for _dx, _dy, k in CARDINAL}
        )
    elif intent == "search_hidden":
        # One manual search (``s``) spends exactly one turn and never answers a
        # prompt. It is a reviewed recovery for a stagnant pocket, so it keeps
        # the movement gates and stays out of any creature contact -- fighting
        # or fleeing comes first.
        allowed = (
            key == "s"
            and movement_ready(obs)
            and not _non_domestic_creature_contact(obs)
        )
    elif intent == "search_step":
        # Positioning for a search is ordinary visible movement.
        allowed = movement_ready(obs) and visible_safe_step(obs, key, opened_doors)
    elif intent == "kick_step":
        # Positioning for a door kick is ordinary visible movement. The
        # multi-key sequence itself is validated by the resolver-level
        # continuation machine (``assert_action_safe``), never by key shape.
        allowed = movement_ready(obs) and visible_safe_step(obs, key, opened_doors)
    elif intent == "bump_creature":
        target = move_target(obs, key)
        target_glyph = _glyph(obs, target)
        allowed = (
            movement_ready(obs) and target is not None
            and creature_glyph(target_glyph)
            # I is only a last-known-position marker. Attack evidence for an
            # unseen creature can make it reviewed; an unprovoked marker cannot.
            and (target_glyph != "I" or target in hostile_positions)
        )
    elif intent == "rest_turn":
        # Any complete frame may spend one wait turn (owner decision
        # 2026-09-23); turn_ready is what keeps `.` from answering a prompt.
        allowed = turn_ready(obs) and key == "."
    elif intent == "status_recovery":
        # Reviewed prayer recovery (#759): exactly one `#` on a complete frame
        # with a visible severe status and a non-Gehennom dungeon level.  An
        # adjacent creature deliberately does not change the treatment.
        level = obs.vitals.dungeon_level
        allowed = (
            key == SEVERE_RECOVERY_COMMAND
            and turn_ready(obs)
            and level is not None
            and level <= MAX_PRAY_DUNGEON_LEVEL
            and survival_prayer_needed(obs)
        )
    elif intent == "descend_stairs":
        # The hero glyph hides the terrain, so the staircase is proven by the
        # explorer's remembered tile for this depth (#2666). A prompt frame is
        # never allowed to receive '>' because it could answer a question.
        allowed = (
            key == DESCEND_COMMAND
            and turn_ready(obs)
            and obs.player is not None
            and obs.player in down_stairs
        )
    elif intent == "open_door_start":
        allowed = key == "o" and _next_unattempted_door(obs, attempted_doors) is not None
    elif intent == "open_door_direction":
        allowed = (
            pending_door is not None
            and key == pending_door.direction
            and _door_target_matches(obs, pending_door)
        )
    elif intent == "open_inventory":
        # 'i' is read-only and turn-free on a complete gameplay frame.
        allowed = key == "i" and turn_ready(obs)
    elif intent in {"eat_start", "quaff_start", "throw_start"}:
        commands = {"eat_start": "e", "quaff_start": "q", "throw_start": "t"}
        command = commands[intent]
        allowed = (
            key == command
            and turn_ready(obs)
            and pending_use is not None
            and pending_use[0] == command
        )
    elif intent == "decline_floor_food":
        # The eat command asks about edible floor objects before opening the
        # inventory selection. Production food selection is intentionally
        # conservative and only uses the already-probed inventory letter, so
        # decline the floor offer and let NetHack advance to that inventory
        # prompt. The exact generated floor-food shape is required; this is
        # not a generic yes/no answer.
        allowed = (
            key == "n"
            and pending_use is not None
            and pending_use[0] == "e"
            and _floor_eat_prompt(obs)
        )
    elif intent in {"eat_select", "quaff_select", "throw_select"}:
        commands = {"eat_select": "e", "quaff_select": "q", "throw_select": "t"}
        command = commands[intent]
        letters = _use_prompt_letters(command, obs)
        allowed = (
            pending_use is not None
            and pending_use == (command, key)
            and letters is not None
            and key in letters
        )
    elif intent == "throw_direction":
        allowed = (
            pending_throw is not None
            and key == pending_throw[2]
            and _throw_target_matches(obs, pending_throw)
        )
    elif intent == "food_recovery":
        # A meal in progress may only ever spend one wait turn; contact and
        # step fallbacks stay out so the occupation is never interrupted.
        allowed = turn_ready(obs) and key == "."
    if not allowed:
        raise RuntimeError("production action violates its observed context")


class NethackProgressResolver:
    """Resolve reviewed waits and door prompts without changing policy intent.

    Memory is local to a brain/runtime, bounded by the current visible scene.
    Rejected movement/bump edges expire when map, player or depth changes;
    changing messages or a turn counter alone must not re-arm a peaceful attack.
    """

    def __init__(self) -> None:
        self._scene = None
        self._pending: tuple[NethackObservation, str, str] | None = None
        self._failed: dict[str, int] = {}
        self._push_failure_seen = False
        self._answered_prompt: str | None = None
        self._answered_prompt_resends = 0
        self._attempted_doors: set[DoorKey] = set()
        self._pending_door: _DoorTarget | None = None
        self._pending_door_raw_text: str | None = None
        self._pending_door_unchanged_captures = 0
        self._door_result_pending: _DoorTarget | None = None
        self._door_result_raw_text: str | None = None
        self._door_result_unchanged_captures = 0
        self._pray_step: int | None = None
        self._pray_expected: str | None = None
        self._pray_spent = False
        # Bounded #kick flow for verified locked doors. Same shape as the
        # prayer machine: one peeked key per frame, a direction phase once the
        # word is typed, then a result reconciliation against the door glyph.
        self._kick_step: int | None = None
        self._kick_expected: str | None = None
        self._kick_target: _DoorTarget | None = None
        self._kick_raw_text: str | None = None
        self._kick_unchanged = 0
        self._kick_result_pending: _DoorTarget | None = None
        self._kick_result_raw_text: str | None = None
        self._kick_result_unchanged = 0
        # #2806 bounded inventory/use flow. ``_inv_stage`` walks the reviewed
        # sequence: "open" (i sent, awaiting listing) -> "close" (Escape sent,
        # awaiting the gameplay frame) -> "use" (e/q/t sent, awaiting the
        # selection prompt) -> "used" (letter/direction sent, awaiting result).
        self._inv_stage: str | None = None
        self._inv_raw_text: str | None = None
        self._inv_unchanged = 0
        self._use_command: str | None = None
        self._use_letter: str | None = None
        self._inventory_items: tuple = ()
        self._inv_needs: frozenset[str] = frozenset()
        self._throw_target: tuple[tuple[int, int], int, str] | None = None
        self._inv_no_food = False
        self._inv_no_healing = True
        self._inv_no_throwable = True
        self._throw_reuse = False
        # depth -> position -> (glyph, turn expiry, observation expiry) for
        # unambiguous melee evidence. Pet-shaped glyphs are deliberately not
        # level-wide species facts: a jackal and the hero's little dog share ``d``.
        self._hostile_positions: dict[
            int, dict[tuple[int, int], tuple[str, int | None, int]]
        ] = {}
        # Attack text also proves contact pressure even when several identical
        # pet-shaped glyphs make the attacker's coordinate ambiguous. Keep that
        # fact separate from the stricter positional evidence used to target a
        # bump or throw.
        self._attack_evidence: dict[int, tuple[int | None, int]] = {}
        self._observe_tick = 0
        self._inv_turn: int | None = None
        self._inv_block_turns = 0
        # The status line does not always expose "T:" (production 3.6.7 omits
        # it), so the re-probe window also counts acknowledged gameplay actions
        # between probes instead of relying on the turn counter alone.
        self._inv_probed = False
        self._inv_since = 0
        self._meal_pending = False

    def _pending_door_capture_unchanged(self, obs: NethackObservation) -> bool:
        target = self._pending_door
        return (
            target is not None
            and self._pending_door_raw_text is not None
            and obs.prompt == "none"
            and obs.raw_text == self._pending_door_raw_text
            and obs.vitals.dungeon_level == target.key[0]
            and obs.player == target.player
        )

    def _clear_pending_door(self) -> None:
        self._pending_door = None
        self._pending_door_raw_text = None
        self._pending_door_unchanged_captures = 0

    def _door_result_capture_unchanged(self, obs: NethackObservation) -> bool:
        target = self._door_result_pending
        return (
            target is not None
            and self._door_result_raw_text is not None
            and obs.prompt == "none"
            and obs.raw_text == self._door_result_raw_text
            and obs.vitals.dungeon_level == target.key[0]
            and obs.player == target.player
            and _glyph(obs, target.key[1:]) == "+"
        )

    def _clear_door_result(self) -> None:
        self._door_result_pending = None
        self._door_result_raw_text = None
        self._door_result_unchanged_captures = 0

    def _clear_kick(self) -> None:
        self._kick_step = None
        self._kick_expected = None
        self._kick_target = None
        self._kick_raw_text = None
        self._kick_unchanged = 0

    def _clear_inventory(self) -> None:
        """Abandon a pending inventory/use flow; never guess a later key."""
        self._inv_stage = None
        self._inv_raw_text = None
        self._inv_unchanged = 0
        self._use_command = None
        self._use_letter = None
        self._throw_target = None
        self._inv_needs = frozenset()

    def _hostile_context(
        self, obs: NethackObservation
    ) -> tuple[frozenset[tuple[int, int]], frozenset[str]]:
        """Unexpired adjacent positions individually implicated by attack text."""
        depth = obs.vitals.dungeon_level
        if depth is None:
            return frozenset(), frozenset()
        stored = self._hostile_positions.get(depth)
        if not stored:
            return frozenset(), frozenset()
        adjacent = _adjacent_positions(obs)
        active: set[tuple[int, int]] = set()
        for pos, (glyph, turn_expiry, tick_expiry) in list(stored.items()):
            if obs.vitals.turn is not None and turn_expiry is not None:
                expired = obs.vitals.turn > turn_expiry
            else:
                expired = self._observe_tick > tick_expiry
            if expired:
                stored.pop(pos, None)
                continue
            if _glyph(obs, pos) != glyph or pos not in adjacent:
                continue
            active.add(pos)
        glyphs = frozenset(_glyph(obs, pos) for pos in active)
        return frozenset(active), glyphs

    def _attack_active(self, obs: NethackObservation) -> bool:
        depth = obs.vitals.dungeon_level
        if depth is None:
            return False
        evidence = self._attack_evidence.get(depth)
        if evidence is None:
            return False
        turn_expiry, tick_expiry = evidence
        if obs.vitals.turn is not None and turn_expiry is not None:
            expired = obs.vitals.turn > turn_expiry
        else:
            expired = self._observe_tick > tick_expiry
        if expired:
            self._attack_evidence.pop(depth, None)
            return False
        return True

    def observe(self, obs: NethackObservation, explorer) -> None:
        self._observe_tick += 1
        # Movement/terrain memory is observation state, not a side effect of
        # choosing an exploration step. Confusion, prompts, melee and other
        # holds can skip the explorer for several turns; if the next planner
        # call were the first update, it would misdate the old movement edge
        # and keep the one-step anti-backtrack bias active for too long.
        # Side-by-side tty inventory listings leave the dungeon visible but
        # overlay menu text on some map rows. Those rows are not terrain: an
        # enchantment "+" must never become a remembered closed door. Movement
        # and occupancy still update while the read-only menu flow is pending.
        explorer.memory.update(obs, record_terrain=self._inv_stage is None)
        depth = obs.vitals.dungeon_level
        turn_expiry = (
            obs.vitals.turn + HOSTILE_POSITION_MEMORY_TURNS
            if obs.vitals.turn is not None
            else None
        )
        tick_expiry = self._observe_tick + HOSTILE_POSITION_MEMORY_TURNS
        named_attack = bool(_HOSTILE_ATTACK_RE.search(obs.message))
        attack_text = named_attack or bool(_INVISIBLE_ATTACK_RE.search(obs.message))
        if attack_text and depth is not None:
            self._attack_evidence[depth] = (turn_expiry, tick_expiry)
        hostile = _hostile_message_glyphs(obs.message)
        if depth is not None and obs.player is not None:
            adjacent = _adjacent_positions(obs)
            positions = self._hostile_positions.setdefault(depth, {})
            if named_attack:
                # A named melee attacker is necessarily adjacent. Even when the
                # species is outside the small glyph lookup (for example a
                # garter snake), exactly one visible adjacent creature is the
                # attacker rather than a guess among several creatures. Stale
                # ``I`` markers are not visible evidence for that inference.
                creature_matches = [
                    pos
                    for pos in adjacent
                    if creature_glyph(_glyph(obs, pos)) and _glyph(obs, pos) != "I"
                ]
                if len(creature_matches) == 1:
                    pos = creature_matches[0]
                    positions[pos] = (_glyph(obs, pos), turn_expiry, tick_expiry)
        if hostile and depth is not None and obs.player is not None:
            # Attack text names a species but not a position. Mark it only when
            # exactly one adjacent creature carries the matching glyph; with a
            # pet and a wild jackal both visible as ``d``, choosing one would
            # be guessing and can trap the hero in a pet-swap loop.
            adjacent = _adjacent_positions(obs)
            positions = self._hostile_positions.setdefault(depth, {})
            for glyph in hostile:
                matches = [pos for pos in adjacent if _glyph(obs, pos) == glyph]
                if len(matches) == 1:
                    positions[matches[0]] = (glyph, turn_expiry, tick_expiry)
        if turn_ready(obs) and not survival_prayer_needed(obs):
            # Only a *complete* trouble-free frame is reviewed evidence that the
            # prayer episode ended (cured or otherwise resolved).  A frame
            # whose status block is missing (a pager, a partial capture) also
            # shows no condition; treating that as improvement would re-arm the
            # budget and let the same status be prayed for again.
            self._pray_spent = False
        if obs.raw_text != self._answered_prompt:
            self._answered_prompt = None
            self._answered_prompt_resends = 0
        if self._pending_door is not None and obs.prompt == "none":
            target = self._pending_door
            if self._pending_door_capture_unchanged(obs):
                # tmux send_keys acknowledges transport only. A repeated copy
                # of the pre-command frame is not evidence that NetHack
                # rejected `o`; retain the target so a delayed direction
                # prompt can still be answered safely.
                self._pending_door_unchanged_captures = min(
                    self._pending_door_unchanged_captures + 1,
                    MAX_UNCHANGED_DOOR_CAPTURES,
                )
            else:
                if obs.vitals.dungeon_level == target.key[0] and obs.player == target.player:
                    glyph = _glyph(obs, target.key[1:])
                    if glyph in OPEN_DOOR_GLYPHS:
                        explorer.mark_opened_door(target.key)
                    elif glyph == "+":
                        explorer.mark_failed_door(target.key)
                self._clear_pending_door()
        if self._door_result_pending is not None and obs.prompt == "none":
            target = self._door_result_pending
            if self._door_result_capture_unchanged(obs):
                # Direction-key transport may return one or more copies of the
                # pre-open gameplay frame before NetHack publishes the result.
                # That old '+' is not evidence that the open command failed.
                self._door_result_unchanged_captures = min(
                    self._door_result_unchanged_captures + 1,
                    MAX_UNCHANGED_DOOR_CAPTURES,
                )
            else:
                self._clear_door_result()
                if obs.vitals.dungeon_level == target.key[0] and obs.player == target.player:
                    glyph = _glyph(obs, target.key[1:])
                    if glyph in OPEN_DOOR_GLYPHS:
                        explorer.mark_opened_door(target.key)
                    elif glyph == "+":
                        explorer.mark_failed_door(target.key)
        if self._kick_result_pending is not None and obs.prompt == "none":
            target = self._kick_result_pending
            if (
                self._kick_result_raw_text is not None
                and obs.raw_text == self._kick_result_raw_text
                and self._kick_result_unchanged < MAX_UNCHANGED_DOOR_CAPTURES
            ):
                self._kick_result_unchanged = min(
                    self._kick_result_unchanged + 1, MAX_UNCHANGED_DOOR_CAPTURES)
            else:
                self._kick_result_pending = None
                self._kick_result_raw_text = None
                self._kick_result_unchanged = 0
                if obs.vitals.dungeon_level == target.key[0] and obs.player == target.player:
                    if _glyph(obs, target.key[1:]) == "+":
                        # WHAMMM: the door held. One bounded kick is spent;
                        # the cap lives in the explorer's per-door budget.
                        explorer.note_kick(target.key)
                    else:
                        # Crashes open / shatters: the tile is no longer a
                        # closed door, so it must never count as failed again.
                        explorer.mark_opened_door(target.key)
                        explorer.failed_doors.discard(target.key)
        if self._inv_stage is not None and self._inv_raw_text is not None:
            # Same frame after an acked probe/eat key: transport ack is not
            # game acceptance. Bound the wait, then _resolve abandons the flow.
            if obs.raw_text == self._inv_raw_text:
                self._inv_unchanged = min(
                    self._inv_unchanged + 1, MAX_UNCHANGED_INVENTORY_CAPTURES)
        decline = decline_prompt(obs)
        if decline is not None:
            # An observed rejection is causal only if our preceding action
            # targeted this same position/depth. Never infer pet/hostile identity.
            if decline == "decline_attack" and self._pending is not None:
                before, key, _intent = self._pending
                if (obs.player, obs.vitals.dungeon_level) == (before.player, before.vitals.dungeon_level):
                    explorer.blocked_steps.add((before.player, key))
                self._pending = None
            return
        if obs.prompt != "none":
            # Retain pending movement through a More page, but capture the
            # push-failure text now: it only ever appears inside the pager
            # ("You try to move the boulder, but in vain.--More--"), and is
            # gone from the frame that the post-pager reconciliation reads
            # (validation val7-c looped 300 bounded pushes through one).
            if (
                self._pending is not None
                and self._pending[2] == "push_boulder"
                and "try to move the boulder, but in vain" in obs.raw_text.lower()
            ):
                before, push_key, _pi = self._pending
                if before.player is not None and before.vitals.dungeon_level is not None:
                    pkey = (before.vitals.dungeon_level, before.player[0], before.player[1], push_key)
                    explorer.failed_pushes[pkey] = explorer.failed_pushes.get(pkey, 0) + 1
                self._push_failure_seen = True
            return
        scene = (obs.vitals.dungeon_level, obs.player, obs.map_rows)
        if scene != self._scene:
            explorer.blocked_steps.clear()
            self._failed.clear()
            self._scene = scene
            self._pending = None
            # Keep the prayer continuation (``_pray_step`` / ``_pray_expected``)
            # and ``_pray_spent``: an unrelated map change (a distant cell, a
            # rejected fresh capture) must not abandon a half-typed extended
            # command or re-arm the one-prayer budget.  The step is dropped
            # only when its expected prompt is gone (checked in ``_resolve``),
            # and the budget only by a complete severe-free frame.
            return
        if self._pending is None:
            return
        before, key, intent = self._pending
        self._pending = None
        # Same position alone is not failed combat: a hit consumes a turn
        # without moving the hero. Prefer T; without T, identical frames give
        # no evidence of progress, so combat attempts must also be bounded.
        no_turn = (
            before.vitals.turn is not None and obs.vitals.turn == before.vitals.turn
        ) or (
            before.vitals.turn is None
            and obs.raw_text == before.raw_text
        )
        # A failed boulder push can still consume a turn and even squeeze the
        # hero into the boulder's square ("However, you can squeeze ..."), so
        # the generic turn/position progress test misses it. The failure text
        # is explicit; count it even when the frame otherwise advanced.
        push_failed = intent == "push_boulder" and (
            "try to move the boulder, but in vain" in obs.raw_text.lower()
            or self._push_failure_seen
        )
        self._push_failure_seen = False
        if no_turn or push_failed:
            self._failed[key] = self._failed.get(key, 0) + 1
            if self._failed[key] >= 2:
                # Block the direction at the tile the push was made *from*:
                # the squeeze drops the hero into the boulder's own square,
                # so keying on the post-action position never covers the
                # position the loop returns to (validation val7-c).
                explorer.blocked_steps.add((before.player, key))
        else:
            self._failed.pop(key, None)

    def resolve(self, decision: PolicyDecision, obs: NethackObservation, explorer) -> PolicyDecision:
        result = self._resolve(decision, obs, explorer)
        self.assert_action_safe(result, obs, explorer)
        return result

    def assert_action_safe(
        self, decision: PolicyDecision, obs: NethackObservation, explorer
    ) -> None:
        if decision.intent == "kick_door":
            if len(decision.actions) != 1 or decision.actions[0].type != "text":
                raise RuntimeError("production action must be one literal text key")
            key = decision.actions[0].text
            if self._kick_expected is not None:
                if key != self._kick_expected:
                    raise RuntimeError("reviewed kick continuation key is unexpected")
                return
            # The only non-continuation key is the '#' that starts the
            # sequence: it requires the verified adjacent locked door, a calm
            # frame and no creature contact (same gates as generation).
            px, py = obs.player if obs.player is not None else (None, None)
            adjacent_failed = False
            if px is not None and obs.vitals.dungeon_level is not None:
                for dx, dy, _k in CARDINAL:
                    pos = (px + dx, py + dy)
                    if (
                        (obs.vitals.dungeon_level, pos[0], pos[1]) in explorer.failed_doors
                        and _glyph(obs, pos) == "+"
                    ):
                        adjacent_failed = True
                        break
            if (
                key != KICK_COMMAND
                or not movement_ready(obs)
                or _non_domestic_creature_contact(obs)
                or not adjacent_failed
            ):
                raise RuntimeError("production action violates its observed context")
            return
        if decision.intent == "status_recovery":
            if len(decision.actions) != 1 or decision.actions[0].type != "text":
                raise RuntimeError("production action must be one literal text key")
            key = decision.actions[0].text
            if self._pray_expected is not None:
                if key != self._pray_expected:
                    raise RuntimeError("reviewed prayer continuation key is unexpected")
                return
            level = obs.vitals.dungeon_level
            if (
                key != SEVERE_RECOVERY_COMMAND
                or not turn_ready(obs)
                or level is None
                or level > MAX_PRAY_DUNGEON_LEVEL
                or not survival_prayer_needed(obs)
            ):
                raise RuntimeError("production action violates its observed context")
            return
        assert_production_safe(
            decision,
            obs,
            attempted_doors=self._attempted_doors,
            pending_door=self._pending_door,
            opened_doors=getattr(explorer, "opened_doors", frozenset()),
            down_stairs=explorer.memory.down_stairs_at(obs.vitals.dungeon_level),
            hostile_positions=self._hostile_context(obs)[0],
            pending_use=(
                (self._use_command, self._use_letter)
                if self._use_command is not None and self._use_letter is not None
                else None
            ),
            inventory_pending=self._inv_stage is not None,
            pending_throw=self._throw_target,
        )

    def sent(self, decision: PolicyDecision, obs: NethackObservation) -> None:
        """Record only after fresh validation and adapter.act returned normally.

        This acknowledges transport, not game acceptance or turn advancement.
        resolve() alone must never spend retry budgets or create pending edges.
        """
        if decision.actions:
            if decision.intent not in {"open_inventory", "close_inventory"}:
                # Count one acknowledged action toward the turn-free re-probe
                # window (the inventory keys themselves advance no turns).
                self._inv_since += 1
            if decision.intent == "open_door_start":
                target = _next_unattempted_door(obs, self._attempted_doors)
                if target is None:
                    raise RuntimeError("open door action lost its visible target")
                self._attempted_doors.add(target.key)
                self._pending_door = target
                self._pending_door_raw_text = obs.raw_text
                self._pending_door_unchanged_captures = 0
                return
            if decision.intent == "open_door_direction":
                target = self._pending_door
                if not _door_target_matches(obs, target):
                    raise RuntimeError("open door direction lost its prompt context")
                self._door_result_pending = target
                self._door_result_raw_text = self._pending_door_raw_text
                self._door_result_unchanged_captures = 0
                self._clear_pending_door()
                return
            if decision.intent == "open_inventory":
                needs: set[str] = set()
                if _has_any(obs, {"Hungry"} | NethackLayeredPolicy._FOOD_EMERGENCY):
                    needs.add("food")
                if _has_any(obs, NethackLayeredPolicy._FOOD_EMERGENCY):
                    needs.add("food_critical")
                if _low_hp_needs_healing(obs):
                    needs.add("healing")
                if _ranged_target_key(
                    obs,
                    frozenset(),
                    DOMESTIC_PET_GLYPHS,
                    self._hostile_context(obs)[0],
                ) is not None:
                    needs.add("throw")
                self._inv_needs = frozenset(needs)
                self._inv_stage = "open"
                self._inv_raw_text = obs.raw_text
                self._inv_unchanged = 0
                self._mark_probed(obs)
                self._meal_pending = False
                return
            if decision.intent == "close_inventory":
                if self._inv_stage not in {"open", "use"}:
                    raise RuntimeError("inventory close sent outside a pending flow")
                if self._inv_stage == "open":
                    self._inv_stage = "close"
                else:
                    self._inv_stage = "abort_use"
                self._inv_raw_text = obs.raw_text
                self._inv_unchanged = 0
                return
            if decision.intent in _START_COMMANDS:
                command = _START_COMMANDS[decision.intent]
                if (
                    self._inv_stage not in {"close", "ready"}
                    or self._use_command != command
                    or self._use_letter is None
                ):
                    raise RuntimeError("item command sent without a probed safe letter")
                if command == "t" and not _throw_target_visible(obs, self._throw_target):
                    raise RuntimeError("throw command lost its visible target")
                self._inv_stage = "use"
                self._inv_raw_text = obs.raw_text
                self._inv_unchanged = 0
                return
            if decision.intent == "decline_floor_food":
                if self._inv_stage != "use" or self._use_command != "e":
                    raise RuntimeError("floor food decline sent outside a pending eat flow")
                self._inv_raw_text = obs.raw_text
                self._inv_unchanged = 0
                return
            if decision.intent in _SELECT_COMMANDS:
                command = _SELECT_COMMANDS[decision.intent]
                if (
                    self._inv_stage != "use"
                    or self._use_command != command
                    or self._use_letter != decision.actions[0].text
                ):
                    raise RuntimeError("item answer sent without a pending selection prompt")
                self._inv_stage = "throw_direction" if command == "t" else "used"
                self._inv_raw_text = obs.raw_text
                self._inv_unchanged = 0
                return
            if decision.intent == "throw_direction":
                if self._inv_stage != "throw_direction" or self._throw_target is None:
                    raise RuntimeError("throw direction sent without a pending direction prompt")
                self._inv_stage = "used"
                self._inv_raw_text = obs.raw_text
                self._inv_unchanged = 0
                return
            key = decision.actions[0].text
            if decision.intent == "kick_door":
                if key == KICK_COMMAND and self._kick_expected is None and self._kick_step is None:
                    # The extended command has started; the word and the
                    # direction follow one key per frame. The target was
                    # verified and stored when the key was generated.
                    if self._kick_target is None:
                        raise RuntimeError("kick command started without a verified door target")
                    self._kick_step = 0
                    self._kick_raw_text = obs.raw_text
                    self._kick_unchanged = 0
                elif self._kick_expected is not None and key == self._kick_expected:
                    self._kick_expected = None
                    if self._kick_step is not None and self._kick_step < len(KICK_COMMAND_STEPS):
                        self._kick_step += 1
                        if self._kick_step == len(KICK_COMMAND_STEPS):
                            # The word is fully typed; the direction prompt
                            # grace starts from the post-Enter frame.
                            self._kick_raw_text = None
                            self._kick_unchanged = 0
                    elif self._kick_target is not None and key == self._kick_target.direction:
                        # Direction acked: reconcile the door glyph on the
                        # next fresh frame, exactly like a door open result.
                        self._kick_result_pending = self._kick_target
                        self._kick_result_raw_text = obs.raw_text
                        self._kick_result_unchanged = 0
                        self._kick_step = None
                        self._kick_target = None
                        self._kick_raw_text = None
                        self._kick_unchanged = 0
                return
            if decision.intent == "status_recovery":
                if key == SEVERE_RECOVERY_COMMAND and self._pray_expected is None:
                    # The extended command has started; the reviewed word and
                    # the paranoid_confirmation answer follow one key per
                    # frame.  Spend the single-per-episode prayer budget now.
                    self._pray_step = 0
                    self._pray_spent = True
                elif self._pray_expected is not None and key == self._pray_expected:
                    # Transport acked: consume the key we peeked in ``_resolve``.
                    self._pray_expected = None
                    if self._pray_step is not None:
                        self._pray_step += 1
                        if self._pray_step >= len(PRAY_RECOVERY_STEPS):
                            self._pray_step = None
                return
            if decision.intent in {
                "decline_save", "decline_attack", "decline_burden", "advance_message",
                "cancel_text_prompt",
            }:
                # Count only acknowledged re-sends of the same unchanged frame.
                if self._answered_prompt == obs.raw_text:
                    self._answered_prompt_resends += 1
                else:
                    self._answered_prompt_resends = 0
                self._answered_prompt = obs.raw_text
            elif key in MOVE_KEYS:
                self._pending = (obs, key, decision.intent)

    @staticmethod
    def _action(intent: str, reason: str, key: str) -> PolicyDecision:
        return PolicyDecision("tactical", intent, reason, (Action(type="text", text=key),))

    @staticmethod
    def _hold(reason: str) -> PolicyDecision:
        # This is a fail-closed observation state, not a gameplay choice:
        # complete gameplay frames are resolved to an explicit ``.`` below.
        return PolicyDecision("strategic", "progress_blocked", reason, requires_llm=True)

    @staticmethod
    def _special(intent: str, reason: str, key: str) -> PolicyDecision:
        return PolicyDecision("tactical", intent, reason, (Action(type="special", key=key),))

    def _inventory_probe_due(self, obs: NethackObservation) -> bool:
        if self._inv_turn is not None and obs.vitals.turn is not None:
            return obs.vitals.turn - self._inv_turn >= self._inv_block_turns
        # Without a visible turn counter, fall back to acknowledged actions.
        # Treating an unknown turn as "always due" re-opened the probed menu on
        # every capture (open/close flicker on the live stream).
        if not self._inv_probed:
            return True
        return self._inv_since >= self._inv_block_turns

    def _mark_probed(self, obs: NethackObservation) -> None:
        """Restart the re-probe window from the frame that was probed."""
        if obs.vitals.turn is not None:
            self._inv_turn = obs.vitals.turn
        self._inv_probed = True
        self._inv_since = 0

    def _cooldown_probe(self, obs: NethackObservation, turns: int) -> None:
        """Pause probing after an abandoned flow so a weird frame cannot
        re-open the menu every single capture."""
        self._mark_probed(obs)
        self._inv_block_turns = turns

    def _resolve_inventory(
        self, decision: PolicyDecision, obs: NethackObservation
    ) -> PolicyDecision | None:
        """Advance the bounded inventory/use flow, or ``None`` once released.

        Every stage verifies the frame it expected; a changed or unexpected
        screen abandons the flow rather than guessing the next key. Sending
        updates the stage via ``sent`` -- resolve() only proposes the next key.
        """
        stage = self._inv_stage
        if obs.prompt == "more":
            # A pager (including the inventory menu's own --More--) is answered
            # by the existing reviewed answer, never by our pending key.
            return decision
        if obs.raw_text == self._inv_raw_text:
            if self._inv_unchanged >= MAX_UNCHANGED_INVENTORY_CAPTURES:
                self._throw_reuse = False
                self._cooldown_probe(obs, INVENTORY_REPROBE_TURNS)
                self._clear_inventory()
                return self._hold(
                    "inventory/use flow produced no changed frame; abandoned")
            return self._hold("waiting for a fresh frame after the inventory key")
        if stage == "open":
            items = parse_visible_inventory(obs.raw_text)
            if items or _EMPTY_INVENTORY_RE.search(obs.raw_text):
                self._inventory_items = items
                food = production_food_item(items)
                healing = production_healing_potion(items)
                throwable = production_throwable_item(items)
                self._inv_no_food = food is None
                self._inv_no_healing = healing is None
                self._inv_no_throwable = throwable is None
                self._throw_reuse = throwable is not None
                self._inv_block_turns = INVENTORY_REPROBE_TURNS
                self._use_command = None
                self._use_letter = None
                if "food_critical" in self._inv_needs and food is not None:
                    self._use_command = "e"
                    self._use_letter = food.letter
                elif "healing" in self._inv_needs and healing is not None:
                    self._use_command = "q"
                    self._use_letter = healing.letter
                elif "food" in self._inv_needs and food is not None:
                    self._use_command = "e"
                    self._use_letter = food.letter
                elif "throw" in self._inv_needs and throwable is not None:
                    self._use_command = "t"
                    self._use_letter = throwable.letter
                return self._special(
                    "close_inventory",
                    "close the inventory listing after probing", "Escape")
            self._throw_reuse = False
            self._cooldown_probe(obs, MAX_UNCHANGED_INVENTORY_CAPTURES * 2)
            self._clear_inventory()
            return None
        if stage in {"close", "ready"}:
            if self._use_command is None or self._use_letter is None:
                # A completed listing with no needed item is still a successful
                # probe verdict, not an abandoned flow. Keep the normal window
                # regardless of unrelated inventory contents (for example food
                # when the current need was a projectile).
                self._cooldown_probe(obs, INVENTORY_REPROBE_TURNS)
                self._clear_inventory()
                return None
            if not turn_ready(obs):
                self._throw_reuse = False
                self._cooldown_probe(obs, MAX_UNCHANGED_INVENTORY_CAPTURES * 2)
                self._clear_inventory()
                return None
            command = self._use_command
            if command == "t":
                direction = _ranged_target_key(
                    obs,
                    frozenset(),
                    DOMESTIC_PET_GLYPHS,
                    self._hostile_context(obs)[0],
                )
                if direction is None or obs.player is None or obs.vitals.dungeon_level is None:
                    self._throw_reuse = False
                    self._cooldown_probe(obs, MAX_UNCHANGED_INVENTORY_CAPTURES * 2)
                    self._clear_inventory()
                    return None
                self._throw_target = (obs.player, obs.vitals.dungeon_level, direction)
            return self._action(
                _USE_START_INTENTS[command],
                "open the item prompt for the probed visible item",
                command,
            )
        if stage == "use":
            command = self._use_command
            if command == "e" and _floor_eat_prompt(obs):
                return self._action(
                    "decline_floor_food",
                    "decline unpicked floor food so the probed inventory prompt can appear",
                    "n",
                )
            letters = _use_prompt_letters(command, obs) if command is not None else None
            if letters is not None and command is not None:
                letter = self._use_letter
                if letter is None or letter not in letters:
                    if command == "q":
                        self._inv_no_healing = True
                    elif command == "t":
                        self._inv_no_throwable = True
                        self._throw_reuse = False
                    elif command == "e":
                        self._inv_no_food = True
                    return self._special(
                        "close_inventory",
                        "abort the item prompt; probed letter not offered",
                        "Escape")
                return self._action(
                    _USE_SELECT_INTENTS[command],
                    "answer the item prompt with the probed visible item letter",
                    letter)
            self._throw_reuse = False
            self._cooldown_probe(obs, MAX_UNCHANGED_INVENTORY_CAPTURES * 2)
            self._clear_inventory()
            return None
        if stage == "throw_direction":
            target = self._throw_target
            if _throw_target_matches(obs, target):
                assert target is not None
                return self._action(
                    "throw_direction",
                    "throw the probed projectile at the same visible adjacent target",
                    target[2],
                )
            self._throw_reuse = False
            self._cooldown_probe(obs, MAX_UNCHANGED_INVENTORY_CAPTURES * 2)
            self._clear_inventory()
            return None
        if stage == "abort_use":
            self._throw_reuse = False
            self._cooldown_probe(obs, MAX_UNCHANGED_INVENTORY_CAPTURES * 2)
            self._clear_inventory()
            return None
        if stage == "used":
            command = self._use_command
            self._inv_stage = None
            self._use_command = None
            self._use_letter = None
            self._throw_target = None
            self._inv_needs = frozenset()
            if command == "e":
                self._inv_no_food = False
                self._meal_pending = True
                self._inv_block_turns = EAT_REPROBE_TURNS
            else:
                if command == "q":
                    # A quaffed potion is consumed even if the cached inventory
                    # still shows the pre-use listing. Re-probe before using a
                    # second bottle rather than trusting the stale letter.
                    self._inv_no_healing = True
                self._inv_block_turns = EAT_REPROBE_TURNS
            self._mark_probed(obs)
            return None
        return None

    def _resolve(self, decision: PolicyDecision, obs: NethackObservation, explorer) -> PolicyDecision:
        # A reviewed prayer command spans several single-character inputs
        # ('#' then the word `pray` + Enter, then the paranoid_confirmation
        # answer).  While it is in progress, finish it before considering a new
        # policy decision so the game never receives a half-typed command.
        if self._pray_step is not None:
            if self._pray_step >= len(PRAY_RECOVERY_STEPS):
                self._pray_step = None
                self._pray_expected = None
            else:
                key, predicate = PRAY_RECOVERY_STEPS[self._pray_step]
                if predicate(obs):
                    # Peek only: the key is consumed once the send is acked
                    # (``sent``).  A rejected/discarded plan keeps it so the
                    # next replanning re-sends the same key instead of skipping.
                    self._pray_expected = key
                    return self._action("status_recovery", "continue the reviewed prayer recovery", key)
                # The prompt this key expected is gone or changed: abandon the
                # half-typed command and fail closed rather than inventing
                # further keystrokes.
                self._pray_step = None
                self._pray_expected = None
        if self._kick_step is not None:
            if self._kick_step < len(KICK_COMMAND_STEPS):
                key, predicate = KICK_COMMAND_STEPS[self._kick_step]
                if predicate(obs):
                    # Peek only, exactly like the prayer machine: the key is
                    # consumed when the send is acked in ``sent``.
                    self._kick_expected = key
                    return self._action("kick_door", "continue the reviewed door-kick command", key)
                self._clear_kick()
            else:
                # The word is typed; only the verified direction prompt for
                # the same locked door may receive the direction key.
                if _door_target_matches(obs, self._kick_target):
                    self._kick_expected = self._kick_target.direction
                    return self._action(
                        "kick_door",
                        "answer the kick direction prompt for the verified locked door",
                        self._kick_target.direction,
                    )
                if obs.prompt == "none":
                    if self._kick_raw_text == obs.raw_text:
                        self._kick_unchanged += 1
                    else:
                        self._kick_raw_text = obs.raw_text
                        self._kick_unchanged = 0
                    if self._kick_unchanged < MAX_UNCHANGED_DOOR_CAPTURES:
                        return self._hold("waiting for the kick direction prompt")
                # A direction prompt that never arrives means the Enter key
                # was lost or the command was refused; abandon rather than
                # inventing further keystrokes.
                self._clear_kick()
        if self._kick_result_pending is not None:
            if obs.prompt == "more" and decision.intent == "advance_message":
                return decision
            if obs.prompt != "none" or (
                self._kick_result_raw_text is not None
                and obs.raw_text == self._kick_result_raw_text
            ):
                return self._hold("kick result is pending; waiting for a fresh frame")
        decline = decline_prompt(obs)
        if decline == "decline_attack":
            decision = self._action(decline, "decline an observed attack confirmation", "n")
        elif decline == "decline_burden":
            decision = self._action(decline, "decline an item that would worsen encumbrance", "n")
        if (
            decision.intent in {"decline_save", "decline_attack", "decline_burden", "advance_message"}
            and self._answered_prompt == obs.raw_text
        ):
            # The game may drop one acked key without changing the frame.
            # Re-send the same reviewed answer a bounded number of times; the
            # stall guard remains the final backstop once the budget is spent.
            if self._answered_prompt_resends < MAX_ANSWERED_PROMPT_RESENDS:
                return decision
            return self._hold(
                f"prompt already answered; re-sent {self._answered_prompt_resends} times, "
                "waiting for a new frame"
            )
        if decision.intent == "status_recovery" and self._pray_spent:
            return self._hold("prayer recovery already spent for this severe episode")
        if self._pending_door is not None:
            if obs.prompt == "direction":
                if _door_target_matches(obs, self._pending_door):
                    return self._action(
                        "open_door_direction",
                        "answer the direction prompt for the same visible closed door",
                        self._pending_door.direction,
                    )
                return self._hold("direction prompt no longer matches the attempted door")
            if obs.prompt == "more":
                return decision
            if obs.prompt != "none":
                return self._hold("waiting for the attempted door response; unexpected prompt")
            if self._pending_door_capture_unchanged(obs):
                wait_reason = (
                    "door response remains pending after repeated unchanged captures"
                    if self._pending_door_unchanged_captures >= MAX_UNCHANGED_DOOR_CAPTURES
                    else "door response is pending; waiting for a changed frame"
                )
                return self._hold(wait_reason)
            # observe() normally records this failed command. Keep a defensive
            # clear here for direct resolver callers that skipped observe().
            target = self._pending_door
            if (
                obs.vitals.dungeon_level == target.key[0]
                and obs.player == target.player
                and _glyph(obs, target.key[1:]) == "+"
            ):
                explorer.mark_failed_door(target.key)
            self._clear_pending_door()
        if self._door_result_pending is not None:
            # A door result can itself require paging. Advance each fresh More
            # frame once while retaining the pending result for reconciliation.
            if obs.prompt == "more" and decision.intent == "advance_message":
                return decision
            # Do not send another gameplay key while a successfully transported
            # direction command still lacks a fresh result frame.
            if self._door_result_capture_unchanged(obs) or obs.prompt != "none":
                return self._hold("door result is pending; waiting for a fresh frame")
            return self._hold("door result is pending; awaiting observation reconciliation")
        if self._inv_stage is not None:
            handled = self._resolve_inventory(decision, obs)
            if handled is not None:
                return handled
        if decision.intent == "prompt_decision" and obs.prompt == "text":
            if (
                self._answered_prompt == obs.raw_text
                and self._answered_prompt_resends >= MAX_ANSWERED_PROMPT_RESENDS
            ):
                return self._hold(
                    "the unchanged optional naming prompt did not accept bounded cancellation",
                )
            return self._special(
                "cancel_text_prompt",
                "cancel the optional object or creature naming prompt",
                "Escape",
            )
        # #2806: hunger, low HP and throwable combat first prove what the
        # visible inventory holds. Viewing is free and read-only; using an
        # item is gated by the pending flow and final-context check.
        hungry = decision.intent in {"seek_food", "food_emergency"}
        ranged_direction = _ranged_target_key(
            obs,
            explorer.blocked_steps,
            DOMESTIC_PET_GLYPHS,
            self._hostile_context(obs)[0],
        )
        if hungry and not self._meal_pending and not self._inv_no_food and turn_ready(obs):
            food = production_food_item(self._inventory_items)
            if food is not None:
                self._use_command = "e"
                self._use_letter = food.letter
                self._inv_stage = "ready"
                return self._action(
                    "eat_start",
                    "open the eat prompt for a probed safe comestible",
                    "e",
                )
        if (
            _low_hp_needs_healing(obs)
            and not self._inv_no_healing
            and not _has_any(obs, NethackLayeredPolicy._SEVERE_CONDITIONS)
            and turn_ready(obs)
        ):
            healing = production_healing_potion(self._inventory_items)
            if healing is not None:
                self._use_command = "q"
                self._use_letter = healing.letter
                self._inv_stage = "ready"
                return self._action(
                    "quaff_start",
                    "open the drink prompt for a probed healing potion",
                    "q",
                )
        if (
            ranged_direction is not None
            and self._throw_reuse
            and not _has_any(obs, NethackLayeredPolicy._SEVERE_CONDITIONS)
            and turn_ready(obs)
        ):
            throwable = production_throwable_item(self._inventory_items)
            if throwable is not None:
                self._use_command = "t"
                self._use_letter = throwable.letter
                if obs.player is not None and obs.vitals.dungeon_level is not None:
                    self._throw_target = (obs.player, obs.vitals.dungeon_level, ranged_direction)
                self._inv_stage = "ready"
                return self._action(
                    "throw_start",
                    "open the throw prompt for a probed projectile",
                    "t",
                )
        needs_inventory = (
            not _has_any(obs, NethackLayeredPolicy._SEVERE_CONDITIONS)
            and (
                hungry
                or _low_hp_needs_healing(obs)
                or ranged_direction is not None
            )
        )
        if (needs_inventory and turn_ready(obs)
                and self._inventory_probe_due(obs)):
            return self._action(
                "open_inventory",
                "probe the visible inventory before deciding on survival items",
                "i",
            )
        if hungry and self._meal_pending and not self._inventory_probe_due(obs):
            # A meal is an occupation: movement would interrupt it and waste
            # the food. Spend explicit wait turns -- never the generic
            # contact/bump fallback -- until hunger visibly settles or the
            # re-probe window opens.
            return PolicyDecision(
                "midlevel", "food_recovery",
                "ate a probed item; waiting for the meal and hunger to settle",
                (Action(type="text", text="."),),
            )
        if hungry and self._inv_no_food and not self._inventory_probe_due(obs):
            # Probed, nothing safe: keep searching as an explicit goal instead
            # of silently wandering while hungry (fail-closed diagnosis).
            decision = PolicyDecision(
                "midlevel", "food_acquisition",
                "visible inventory holds no safe food; keep looking for food",
            )
        if decision.intent in {
            "explore_step",
            "exploration_blocked",
            "unblock_step",
            "seek_food",
            "food_acquisition",
            "hold_low_hp",
            "survival_emergency",
            "food_emergency",
        }:
            door = _next_unattempted_door(obs, self._attempted_doors)
            if door is not None:
                return self._action(
                    "open_door_start",
                    f"open visible adjacent door at {door.key[1:]}",
                    "o",
                )
        if turn_ready(obs):
            hostile_positions, hostile_glyphs = self._hostile_context(obs)
            adjacent_glyphs = _adjacent_creature_glyphs(obs, hostile_glyphs)
            contact = self._attack_active(obs) or any(
                glyph not in DOMESTIC_PET_GLYPHS or glyph in hostile_glyphs
                for glyph in adjacent_glyphs
            )
            if (
                not contact
                and movement_ready(obs)
                and decision.intent in {
                    "explore_step", "exploration_blocked", "unblock_step", "assess_contact",
                    "seek_food", "food_acquisition", "food_emergency",
                }
            ):
                food_step = explorer.plan_item_step(obs)
                if food_step is not None:
                    if food_step.target_glyph in COMESTIBLE_GLYPHS:
                        return self._action(
                            "food_item_step",
                            "step onto the nearest visible comestible",
                            food_step.key,
                        )
                    return self._action(
                        "explore_step",
                        "move toward the nearest visible comestible",
                        food_step.key,
                    )
        if (
            survival_prayer_needed(obs)
            and not self._pray_spent
            and turn_ready(obs)
            and obs.vitals.dungeon_level is not None
            and obs.vitals.dungeon_level <= MAX_PRAY_DUNGEON_LEVEL
        ):
            return self._action(
                "status_recovery",
                "begin the reviewed prayer for a major survival trouble",
                SEVERE_RECOVERY_COMMAND,
            )
        if (
            movement_ready(obs)
            and decision.intent in {
                "explore_step", "exploration_blocked", "unblock_step", "assess_contact",
                "seek_food", "food_acquisition",
            }
        ):
            push = _boulder_push_direction(
                obs,
                explorer,
                preserve_item_route=(
                    decision.intent == "unblock_step"
                    and decision.protects_fresh_coverage
                ),
            )
            if push is not None:
                return self._action(
                    "push_boulder",
                    "the visible pocket is explored; try the ordinary boulder push",
                    push,
                )

        if (
            movement_ready(obs)
            and decision.intent in {
                "explore_step", "exploration_blocked", "unblock_step", "assess_contact",
                "seek_food", "food_acquisition",
            }
            and not _non_domestic_creature_contact(obs)
        ):
            # A verified locked door is certain progress once the pocket is
            # stagnant: the level is connected behind it, and without a key
            # the bounded #kick sequence is the only reviewed way through
            # (validation val2-b: "This door is locked." then 1023 turns of
            # oscillation). Certain progress beats speculative wall searching.
            kick = explorer.kick_door_direction(obs)
            if kick is not None and self._kick_step is None and self._kick_result_pending is None:
                doorkey, kick_direction = kick
                self._kick_target = _DoorTarget(doorkey, obs.player, kick_direction)
                return self._action(
                    "kick_door",
                    "begin the reviewed kick sequence for the adjacent locked door",
                    KICK_COMMAND,
                )
            approach = explorer.plan_kick_approach(obs)
            if approach is not None and self._kick_step is None and self._kick_result_pending is None:
                return self._action(
                    "kick_step",
                    "move toward the locked door worth kicking",
                    approach.key,
                )
            # A pocket whose terrain stopped changing while the hero keeps
            # re-visiting the same tiles is the classic secret-door deadlock
            # (validation val2-b: 567+567 retreat/explore oscillation in one
            # small room for the whole run). The ordinary explore decisions
            # only re-arm the oscillation, so the reviewed answer preempts
            # them: systematic bounded manual searches along the walls.
            search = explorer.plan_search_step(obs)
            if search is not None:
                if search.key == "s":
                    explorer.note_search(obs)
                    return self._action(
                        "search_hidden",
                        "exploration stagnated; search these walls for a hidden passage",
                        "s",
                    )
                return self._action(
                    "search_step",
                    "move to the least-searched wall-adjacent position",
                    search.key,
                )

        if decision.actions:
            return decision
        # prompt_decision requires LLM context and carries no reviewed action;
        # do not invent a fallback rest/step keystroke (keeps brain in sync
        # with the base policy's direct call).
        if decision.intent == "prompt_decision":
            return decision
        if not turn_ready(obs):
            return decision

        hostile_positions, hostile_glyphs = self._hostile_context(obs)
        adjacent_glyphs = _adjacent_creature_glyphs(obs, hostile_glyphs)
        contact = self._attack_active(obs) or any(
            glyph not in DOMESTIC_PET_GLYPHS or glyph in hostile_glyphs
            for glyph in adjacent_glyphs
        )
        if (
            not contact
            and movement_ready(obs)
            and decision.intent in {"seek_food", "food_acquisition", "food_emergency"}
        ):
            food_step = explorer.plan_item_step(obs)
            if food_step is not None:
                if food_step.target_glyph in COMESTIBLE_GLYPHS:
                    return self._action(
                        "food_item_step",
                        "step onto the nearest visible comestible while looking for food",
                        food_step.key,
                    )
                return self._action(
                    "explore_step",
                    "move toward the nearest visible comestible",
                    food_step.key,
                )
            step = explorer.plan_step(obs)
            if step is not None and visible_safe_step(obs, step.key, explorer.opened_doors):
                return self._action(
                    "explore_step",
                    "no visible comestible; keep exploring for food",
                    step.key,
                )
        # A visible floor item can be the only route through a one-tile
        # corridor. Normal planning never treats items as terrain, so without
        # this bounded last-resort step a hero with no passable neighbor can
        # only rest (2026-12-02 live: boulder west, potion east, corridor
        # beyond; full HP made every wait a no-op). It is still a single
        # movement key onto an observed item tile, never a prompt answer, and
        # a visible creature keeps the retreat/bump path instead. Food
        # emergencies stay excluded through movement_ready.
        if (
            not contact
            and movement_ready(obs)
            and decision.intent in {"exploration_blocked", "seek_food", "food_acquisition"}
        ):
            unblock = explorer.plan_unblock_step(obs)
            if unblock is not None:
                return self._action(
                    "unblock_step",
                    "the only visible route is a floor item; step onto it",
                    unblock.key,
                )
        if contact and movement_ready(obs):
            for _dx, _dy, key in DIRECTIONS:
                target = move_target(obs, key)
                glyph = _glyph(obs, target)
                if (
                    (glyph in MELEE_ENGAGE_GLYPHS or target in hostile_positions)
                    and creature_glyph(glyph)
                    and (glyph != "I" or target in hostile_positions)
                    and (obs.player, key) not in explorer.blocked_steps
                ):
                    return self._action("bump_creature", "engage the adjacent visible creature", key)

        route_exceptions = DOMESTIC_PET_GLYPHS | ITEM_GLYPHS
        # Low-HP holds with no adjacent creature rest instead of stepping out:
        # the contract's wait row covers exactly "no adjacent creature +
        # low-HP decision", movement never out-regenerates resting, and
        # wandering at 4/16 HP only meets new monsters. The step-out exists
        # for creature-contact deadlocks and for intents whose purpose is
        # movement (seek_food/food_acquisition/assess_contact).
        low_hp_creatureless = (
            decision.intent in {"hold_low_hp", "survival_emergency"}
            and not _adjacent_creature_glyphs(obs, hostile_glyphs)
            # Hunger overrides the low-HP rest even at critical HP (contract:
            # "Hungry （critical HPとの同時発生も含む）"): resting cannot find
            # food, so the hero keeps moving toward it instead.
            and not _has_any(obs, {"Hungry"} | NethackLayeredPolicy._FOOD_EMERGENCY)
        )
        step = None if low_hp_creatureless else step_out_of_hold(
            decision, obs, explorer, movable_glyphs=route_exceptions
        )
        if step is not None:
            step_target = move_target(obs, step.text)
            step_glyph = _glyph(obs, step_target)
            if step_glyph in DOMESTIC_PET_GLYPHS:
                return self._action(
                    "bump_creature",
                    "pass through or engage the creature blocking the reviewed route",
                    step.text,
                )
            if step_glyph in ITEM_GLYPHS:
                if not contact:
                    return self._action(
                        "unblock_step",
                        "cross the visible floor item on the freshest exploration route",
                        step.text,
                    )
                # unblock_step's own contract excludes creature contact, and
                # the item tile is not passable terrain for retreat_step
                # either (2026-12-24 validation: bat east, armor west crashed
                # the boundary with "production action violates its observed
                # context"). Fall through to the reviewed contact paths.
            else:
                return self._action("retreat_step", "visible terrain before any creature contact", step.text)

        if movement_ready(obs):
            for _dx, _dy, key in CARDINAL:
                target = move_target(obs, key)
                if (
                    _glyph(obs, target) == "`"
                    and (obs.player, key) not in explorer.blocked_steps
                ):
                    return self._action(
                        "push_boulder",
                        "try the ordinary boulder push blocking the explored corridor",
                        key,
                    )
        if adjacent_glyphs and movement_ready(obs):
            for _dx, _dy, key in DIRECTIONS:
                target = move_target(obs, key)
                glyph = _glyph(obs, target)
                if (
                    creature_glyph(glyph)
                    and (glyph != "I" or target in hostile_positions)
                    and (obs.player, key) not in explorer.blocked_steps
                ):
                    # Deliberate expansion from P3b: ordinary bump preserves
                    # NetHack's pet/peaceful handling. F+direction or y would
                    # bypass that protection and remain forbidden.
                    return self._action("bump_creature", "no visible retreat; one ordinary contact attempt", key)
        rest = rest_action_for_hold(decision, obs)
        if rest is not None:
            return self._action("rest_turn", "no reviewed progress action; spend one explicit wait turn", rest.text)
        return self._hold("prompt, unknown screen or player position is not a gameplay turn")
