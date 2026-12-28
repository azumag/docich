"""Conservative visible-map exploration planner for NetHack (P3b).

The planner uses only the normalized visible TTY map.  It never treats a
monster, item, visible trap, closed door, or blank/unknown cell as passable.
It issues at most one movement key per observation, preferring a currently
visible reachable down staircase before ordinary exploration frontiers, then
cardinal routes and diagonals when no cardinal step remains.

This is intentionally less ambitious than human play: getting stuck at a door
is preferable to silently adding unreviewed door/item/combat semantics.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace

from .nethack_inventory import has_visible_inventory_overlay
from .nethack_observation import NethackObservation


CARDINAL = (
    (0, -1, "k"),
    (0, 1, "j"),
    (-1, 0, "h"),
    (1, 0, "l"),
)
DIAGONAL = ((-1, -1, "y"), (1, -1, "u"), (-1, 1, "b"), (1, 1, "n"))
DIRECTIONS = CARDINAL + DIAGONAL
MOVE_KEYS = frozenset(key for _dx, _dy, key in DIRECTIONS)
REVERSE_MOVE_KEYS = {
    "h": "l", "l": "h", "k": "j", "j": "k",
    "y": "n", "n": "y", "u": "b", "b": "u",
}
# Anti-backtracking is a bounded efficiency bias, not a hard wall. If the
# non-reverse route to the same retained destination costs more than two
# additional steps, the short reverse route is the better use of nutrition.
REVERSE_ROUTE_MAX_EXTRA_STEPS = 2
PASSABLE = frozenset({".", "#", "<", ">"})
OPEN_DOOR_GLYPHS = frozenset({"-", "|", "−"})
WALL_GLYPHS = frozenset({"-", "|", "−"})
TERRAIN_MEMORY_GLYPHS = PASSABLE | OPEN_DOOR_GLYPHS | frozenset({"+"})
SEARCH_STAGNATION_TURNS = 80
# A neutral-luck hero finds a given secret door/passage with roughly
# probability 1/7 per one-turn search (NetHack 3.6 dosearch0:
# rnl(7 - bonus)). Twelve covered attempts leave about a 15% miss; twenty
# cut it to about 5%. The planner makes a twelve-attempt first pass over the
# reachable search frontier before spending the higher-confidence budget on
# any one segment: most levels need only one hidden connection, so full-power
# searching every empty segment in turn wastes the nutrition that exploring
# the rest of the frontier would have conserved. Coverage is counted per
# target wall/rock cell rather than per hero tile because adjacent search
# positions overlap heavily (validation r2: 997 searches covered one wall
# segment up to 84 times).
SEARCH_ATTEMPTS_FIRST_PASS = 12
SEARCH_ATTEMPTS_PER_TARGET = 20
# A locked door breaks in ~2-3 kicks for a strong early hero (dokick.c:
# rnl(35) < average ability, roughly 40-45% per kick at neutral luck), so ten
# bounded kicks per door are generous without risking a whole nutrition
# budget on one unlucky doorway.
KICK_ATTEMPTS_PER_DOOR = 10
# Floor-item glyphs. An item is not a route and stays out of normal planning,
# but the hero can safely stand on its tile, so a single item blocking a
# one-tile corridor must not freeze the run forever. ``+`` is excluded because
# it is also the closed-door glyph; `` ` `` is a boulder, not an item.
ITEM_GLYPHS = frozenset({"!", "?", "%", "$", "(", "[", ")", "/", "=", '"', "*"})
COMESTIBLE_GLYPHS = frozenset({"%"})
# Pet-shaped glyph classes. They are not intrinsically safe/tame, but a
# normal bump never bypasses NetHack's pet/peaceful confirmation; treating
# them as movable only for path planning lets the reviewed resolver either
# displace a pet or engage a creature that is genuinely blocking the corridor.
DOMESTIC_PET_GLYPHS = frozenset({"d", "f", "u"})


@dataclass
class LevelMemory:
    visits: dict[tuple[int, int], int] = field(default_factory=dict)
    seen: dict[tuple[int, int], str] = field(default_factory=dict)
    # Staircase tiles seen on this level. The player glyph replaces the
    # terrain under the hero, so the tile must be remembered before it is
    # stepped on; ``seen`` alone would show '@' exactly when it matters.
    down_stairs: set[tuple[int, int]] = field(default_factory=set)
    up_stairs: set[tuple[int, int]] = field(default_factory=set)
    # Tiles that have been visibly a closed door at least once. Used by the
    # canary catalog to close only a doorway the hero actually opened, never a
    # wall tile that happens to share the '-', '|' glyphs of an open door.
    doors: set[tuple[int, int]] = field(default_factory=set)
    # Terrain-only memory version. Monsters/items passing over a tile do not
    # count as map discovery; a newly seen corridor or a wall turning into a
    # secret door does. ``searches`` is diagnostic per-hero-position evidence;
    # the cap itself lives in ``search_coverage`` because every search covers
    # the eight target cells around the hero and neighbouring positions overlap.
    map_version: int = 0
    searches: dict[tuple[int, int], int] = field(default_factory=dict)
    search_coverage: dict[tuple[int, int], int] = field(default_factory=dict)
    # Most recent one-step movement observed on this level. Exploration uses
    # it only as a first-step anti-backtrack tie-break; it never blocks a
    # dead-end reversal or a staircase route.
    last_move_key: str | None = None
    last_move_turn: int | None = None


class NethackExplorationMemory:
    """Visited/visible memory keyed by visible dungeon level."""

    def __init__(self) -> None:
        self.levels: dict[int, LevelMemory] = {}
        self._last_visit_marker: tuple[int, tuple[int, int], object] | None = None
        self._last_player_position: tuple[int, tuple[int, int]] | None = None
        # depth -> (map_version, turn) of the last terrain change, updated on
        # every observation rather than only when a stagnation planner runs.
        self.last_change: dict[int, tuple[int, int]] = {}

    def level(self, dungeon_level: int) -> LevelMemory:
        return self.levels.setdefault(dungeon_level, LevelMemory())

    def down_stairs_at(self, dungeon_level: int | None) -> frozenset[tuple[int, int]]:
        """Read-only view of the remembered down-staircase tiles."""
        if dungeon_level is None:
            return frozenset()
        memory = self.levels.get(dungeon_level)
        return frozenset(memory.down_stairs) if memory is not None else frozenset()

    def standing_on_down_stairs(self, obs: NethackObservation) -> bool:
        if obs.player is None:
            return False
        return obs.player in self.down_stairs_at(obs.vitals.dungeon_level)

    def up_stairs_at(self, dungeon_level: int | None) -> frozenset[tuple[int, int]]:
        """Read-only view of the remembered up-staircase tiles."""
        if dungeon_level is None:
            return frozenset()
        memory = self.levels.get(dungeon_level)
        return frozenset(memory.up_stairs) if memory is not None else frozenset()

    def standing_on_up_stairs(self, obs: NethackObservation) -> bool:
        if obs.player is None:
            return False
        return obs.player in self.up_stairs_at(obs.vitals.dungeon_level)

    def doors_at(self, dungeon_level: int | None) -> frozenset[tuple[int, int]]:
        """Read-only view of tiles seen as a closed door on this level."""
        if dungeon_level is None:
            return frozenset()
        memory = self.levels.get(dungeon_level)
        return frozenset(memory.doors) if memory is not None else frozenset()

    def forget_down_stairs(self, obs: NethackObservation) -> None:
        """Drop the hero's tile after the game refused to descend there.

        Stale memory (a previous run's level layout, or a tile that changed
        under us) must cost one refused key at most, never a repeated no-op
        that would keep the hero standing still.
        """
        depth = obs.vitals.dungeon_level
        if depth is None or obs.player is None:
            return
        memory = self.levels.get(depth)
        if memory is not None:
            memory.down_stairs.discard(obs.player)

    def update(
        self,
        obs: NethackObservation,
        *,
        record_terrain: bool = True,
    ) -> LevelMemory | None:
        depth = obs.vitals.dungeon_level
        if depth is None:
            return None
        memory = self.level(depth)
        version_before = memory.map_version
        if record_terrain and not has_visible_inventory_overlay(obs.raw_text):
            for y, row in enumerate(obs.map_rows):
                for x, glyph in enumerate(row):
                    if glyph in TERRAIN_MEMORY_GLYPHS:
                        if memory.seen.get((x, y)) != glyph:
                            memory.seen[(x, y)] = glyph
                            memory.map_version += 1
                        if glyph == ">":
                            memory.down_stairs.add((x, y))
                        elif glyph == "<":
                            memory.up_stairs.add((x, y))
                        elif glyph == "+":
                            memory.doors.add((x, y))
        if obs.player is not None:
            # The player glyph hides the terrain underneath. When the hero
            # first steps onto stairs without having seen the glyph, only the
            # floor message proves the tile; retain that direct evidence so
            # the next turn can use the staircase instead of wandering off.
            message = obs.message.lower()
            if "staircase down here" in message:
                memory.down_stairs.add(obs.player)
            if "staircase up here" in message:
                memory.up_stairs.add(obs.player)
            if (
                memory.last_move_key is not None
                and memory.last_move_turn is not None
                and obs.vitals.turn is not None
                and obs.vitals.turn > memory.last_move_turn
            ):
                memory.last_move_key = None
                memory.last_move_turn = None
            prior_position = self._last_player_position
            if prior_position is not None and prior_position[0] == depth:
                dx = obs.player[0] - prior_position[1][0]
                dy = obs.player[1] - prior_position[1][1]
                move_key = next(
                    (key for step_dx, step_dy, key in DIRECTIONS if (step_dx, step_dy) == (dx, dy)),
                    None,
                )
                if move_key is not None:
                    memory.last_move_key = move_key
                    memory.last_move_turn = obs.vitals.turn
                elif (dx, dy) != (0, 0):
                    # A non-adjacent same-level displacement (for example a
                    # teleport) says nothing about the direction that preceded
                    # it; retaining an older one would bias the next plan.
                    memory.last_move_key = None
                    memory.last_move_turn = None
            self._last_player_position = (depth, obs.player)
            # Multiple planners can examine the same capture (base policy,
            # then the production fallback). A tile visit means time/occupancy,
            # not the number of planning passes, so count a frame only once.
            marker = (
                depth,
                obs.player,
                obs.vitals.turn if obs.vitals.turn is not None else hash(obs.raw_text),
            )
            if marker != self._last_visit_marker:
                memory.visits[obs.player] = memory.visits.get(obs.player, 0) + 1
                self._last_visit_marker = marker
        # Stagnation evidence must be independent of which planner runs first:
        # a door/kick/search preemption that wins several frames must not
        # reset or delay the pocket-exhaustion clock (2026-12-24 validation:
        # the open-door flow starved the search baseline past turn 200).
        if obs.vitals.turn is not None:
            prior = self.last_change.get(depth)
            if prior is None or memory.map_version != version_before:
                self.last_change[depth] = (memory.map_version, obs.vitals.turn)
        return memory


def _glyph(obs: NethackObservation, pos: tuple[int, int]) -> str:
    x, y = pos
    if y < 0 or y >= len(obs.map_rows):
        return " "
    row = obs.map_rows[y]
    if x < 0 or x >= len(row):
        return " "
    return row[x]


def _passable(
    obs: NethackObservation,
    pos: tuple[int, int],
    opened_doors: set[tuple[int, int, int]] | frozenset[tuple[int, int, int]] = frozenset(),
) -> bool:
    if pos == obs.player:
        return True
    glyph = _glyph(obs, pos)
    if glyph in PASSABLE:
        return True
    depth = obs.vitals.dungeon_level
    return (
        glyph in OPEN_DOOR_GLYPHS
        and depth is not None
        and (depth, pos[0], pos[1]) in opened_doors
    )


def move_target(obs: NethackObservation, key: str) -> tuple[int, int] | None:
    if obs.player is None:
        return None
    for dx, dy, candidate in DIRECTIONS:
        if key == candidate:
            return obs.player[0] + dx, obs.player[1] + dy
    return None


def visible_safe_step(
    obs: NethackObservation,
    key: str,
    opened_doors: set[tuple[int, int, int]] | frozenset[tuple[int, int, int]] = frozenset(),
) -> bool:
    target = move_target(obs, key)
    return obs.prompt == "none" and target is not None and _passable(obs, target, opened_doors)


def _frontier(
    obs: NethackObservation,
    pos: tuple[int, int],
    failed_doors: set[tuple[int, int, int]] | frozenset[tuple[int, int, int]] = frozenset(),
) -> bool:
    """True when a safe cell borders something not yet visible/passable.

    A closed door is a useful frontier until this runtime has tried and
    failed to open it. Failed doors must not keep drawing the explorer back.
    """
    for dx, dy, _key in CARDINAL:
        target = (pos[0] + dx, pos[1] + dy)
        glyph = _glyph(obs, target)
        if glyph == " ":
            return True
        if glyph == "+":
            depth = obs.vitals.dungeon_level
            if depth is None or (depth, target[0], target[1]) not in failed_doors:
                return True
    return False


@dataclass(frozen=True)
class ExplorationStep:
    key: str
    source: tuple[int, int]
    target: tuple[int, int]
    target_glyph: str
    reason: str
    destination: tuple[int, int] | None = None
    protects_fresh_coverage: bool = False


class NethackExplorer:
    """One-step BFS explorer over currently visible safe terrain."""

    def __init__(self, memory: NethackExplorationMemory | None = None) -> None:
        self.memory = memory or NethackExplorationMemory()
        # Updated only by the production resolver from returned action plans.
        # A visible floor does not prove a diagonal doorway/squeeze is legal.
        self.blocked_steps: set[tuple[tuple[int, int], str]] = set()
        # (depth, x, y) item tiles the hero already stepped onto once. With
        # autopickup enabled a pickable item is collected during that first
        # step, so a glyph still visible afterwards is permanent refuse the
        # configuration refuses to lift (the corpse exclusion) -- harness
        # val5-b oscillated for hundreds of turns between two adjacent goblin
        # corpses it could never pick up. New items dropped on the tile later
        # are a rare, acceptable false negative compared with that loop.
        self.unacquirable_items: set[tuple[int, int, int]] = set()
        # (depth, x, y, key) boulder pushes that NetHack refused "in vain".
        # Unlike blocked_steps this memory deliberately survives position and
        # map changes: the squeeze drops the hero into the boulder's own
        # square, so scene-scoped blocking expired before the loop came back
        # (validation val7-c: 300 pushes through one corridor mouth). Two
        # independent failures are required because a monster -- not the
        # geometry -- can rarely be the obstruction.
        self.failed_pushes: dict[tuple[int, int, int, str], int] = {}
        # '-' and '|' also draw walls. Treat them as passable only after this
        # runtime opened the coordinate from a visible '+' door.
        self.opened_doors: set[tuple[int, int, int]] = set()
        self.failed_doors: set[tuple[int, int, int]] = set()
        # Current coverage destination. Recomputing the least-visited cell on
        # every capture makes narrow corridors degenerate into a reversal
        # loop, especially when a pet occupies the next tile. Keep the chosen
        # destination until it is reached or its route disappears.
        self._travel_target: tuple[int, tuple[int, int]] | None = None
        self._search_target: tuple[int, tuple[int, int]] | None = None
        self.door_kicks: dict[tuple[int, int, int], int] = {}
        self._kick_target: tuple[int, tuple[int, int]] | None = None
        # depth -> map_version at which pocket exhaustion latched. Moving
        # toward a search/kick position visits fresher tiles, which would
        # otherwise disarm the per-position revisit gate mid-approach and
        # thrash between exploration and investigation. New terrain (a found
        # passage, a kicked-open door) invalidates the latch by itself.
        self._stagnant_latch: dict[int, int] = {}

    def mark_opened_door(self, door: tuple[int, int, int]) -> None:
        self.opened_doors.add(door)

    def mark_failed_door(self, door: tuple[int, int, int]) -> None:
        self.failed_doors.add(door)

    def _neighbors(
        self,
        obs: NethackObservation,
        pos: tuple[int, int],
        directions,
        movable_glyphs: frozenset[str] = frozenset(),
    ):
        for dx, dy, key in directions:
            nxt = (pos[0] + dx, pos[1] + dy)
            glyph = _glyph(obs, nxt)
            if (
                (_passable(obs, nxt, self.opened_doors) or glyph in movable_glyphs)
                and (pos, key) not in self.blocked_steps
            ):
                yield nxt, key

    def _item_route_reaches_unvisited(
        self,
        obs: NethackObservation,
        memory: LevelMemory,
        start: tuple[int, int],
    ) -> bool:
        """Whether safe unvisited floor is reachable beyond a floor item."""
        queue = deque([start])
        seen = {start}
        while queue:
            pos = queue.popleft()
            glyph = _glyph(obs, pos)
            if (
                pos != start
                and glyph not in ITEM_GLYPHS
                and _passable(obs, pos, self.opened_doors)
                and memory.visits.get(pos, 0) == 0
            ):
                return True
            for nxt, _key in self._neighbors(
                obs, pos, DIRECTIONS, movable_glyphs=ITEM_GLYPHS
            ):
                if nxt in seen:
                    continue
                seen.add(nxt)
                queue.append(nxt)
        return False

    def plan_step(
        self,
        obs: NethackObservation,
        movable_glyphs: frozenset[str] = frozenset(),
    ) -> ExplorationStep | None:
        memory = self.memory.update(obs)
        if memory is None or obs.player is None or obs.prompt != "none":
            return None

        # Progression beats generic coverage once a currently visible down
        # staircase is reachable through the same reviewed safe cells. Try a
        # cardinal-only route first, then the existing diagonal fallback. A
        # remembered-but-no-longer-visible staircase is deliberately excluded:
        # stale memory may justify one `>` only after the hero actually stands
        # on that coordinate (#2672), but it must not attract exploration.
        stair_step = self._plan_step(obs, memory, CARDINAL, stairs_only=True)
        if stair_step is None:
            stair_step = self._plan_step(obs, memory, DIRECTIONS, stairs_only=True)
        if stair_step is None and movable_glyphs:
            stair_step = self._plan_step(
                obs, memory, CARDINAL,
                stairs_only=True,
                movable_glyphs=movable_glyphs,
            ) or self._plan_step(
                obs, memory, DIRECTIONS,
                stairs_only=True,
                movable_glyphs=movable_glyphs,
            )
        if stair_step is not None:
            return stair_step

        depth = obs.vitals.dungeon_level
        preferred = None
        if depth is not None and self._travel_target is not None:
            preferred_depth, preferred_pos = self._travel_target
            if preferred_depth == depth and preferred_pos != obs.player:
                preferred = preferred_pos
            else:
                self._travel_target = None
        strict_step = self._plan_step(
            obs, memory, CARDINAL, preferred_target=preferred
        ) or self._plan_step(
            obs, memory, DIRECTIONS, preferred_target=preferred
        )
        step = strict_step
        if movable_glyphs:
            movable_step = self._plan_step(
                obs, memory, CARDINAL,
                preferred_target=preferred,
                movable_glyphs=movable_glyphs,
            ) or self._plan_step(
                obs, memory, DIRECTIONS,
                preferred_target=preferred,
                movable_glyphs=movable_glyphs,
            )
            if movable_step is not None and (
                strict_step is None or movable_step.key != strict_step.key
            ):
                prefer_movable = strict_step is None
                if strict_step is not None:
                    strict_destination = strict_step.destination
                    movable_destination = movable_step.destination
                    strict_visits = memory.visits.get(strict_destination, 0)
                    movable_visits = memory.visits.get(movable_destination, 0)
                    strict_frontier = (
                        strict_destination is not None
                        and _frontier(obs, strict_destination, self.failed_doors)
                    )
                    movable_frontier = (
                        movable_destination is not None
                        and _frontier(obs, movable_destination, self.failed_doors)
                    )
                    prefer_movable = (
                        movable_destination == preferred and strict_destination != preferred
                    ) or movable_visits < strict_visits or (
                        movable_visits == strict_visits
                        and movable_frontier
                        and not strict_frontier
                    )
                if prefer_movable:
                    movable_destination = movable_step.destination
                    # Blank rock around a corridor remains blank forever, so
                    # frontier shape or the selected destination's visits alone
                    # must not decide priority. Protect the item route only
                    # while reachable safe floor beyond the item is unvisited;
                    # once those tiles are crossed, certain progress such as a
                    # boulder push may win again.
                    protects_fresh = (
                        movable_step.target_glyph in ITEM_GLYPHS
                        and self._item_route_reaches_unvisited(
                            obs, memory, movable_step.target
                        )
                    )
                    step = replace(
                        movable_step,
                        protects_fresh_coverage=protects_fresh,
                    )
        if step is not None and depth is not None and step.destination is not None:
            self._travel_target = (depth, step.destination)
        return step

    @staticmethod
    def _search_coverage_targets(
        obs: NethackObservation,
        pos: tuple[int, int],
        memory: LevelMemory | None = None,
    ) -> frozenset[tuple[int, int]]:
        """Target cells one manual search can reveal from ``pos``.

        Secret doors hide in wall glyphs. Secret passages hide in apparently
        solid/unmapped rock, but only where a corridor or known doorway ends;
        blank rock beside room floor or the middle of a corridor is just rock.
        Searching those implausible blanks only burns nutrition. Unlike
        NetHack 3.7, the production 3.6.7 generator can put secret doors and
        corridors on shallow levels, so depth must not exclude them. The
        result is deliberately limited to the eight surrounding cells because
        that is exactly what the ``s`` command scans.
        """
        def corridor_link(cell: tuple[int, int]) -> bool:
            glyph = _glyph(obs, cell)
            if glyph == "@" and memory is not None:
                glyph = memory.seen.get(cell, glyph)
            if glyph == "#":
                return True
            return (
                memory is not None
                and cell in memory.doors
                and glyph in OPEN_DOOR_GLYPHS
            )

        standing_terrain = memory.seen.get(pos) if memory is not None else None
        standing_corridor = standing_terrain == "#" or (
            memory is not None
            and pos in memory.doors
            and standing_terrain in OPEN_DOOR_GLYPHS
        )
        links = sum(
            1
            for dx, dy, _key in DIRECTIONS
            if corridor_link((pos[0] + dx, pos[1] + dy))
        )
        # A hidden corridor segment makes the visible corridor end at its
        # boundary. Blank rock is therefore worth scanning only at a corridor
        # or known doorway endpoint (zero/one visible corridor links); scanning
        # every blank beside the middle of a corridor, or worse beside room
        # floor, multiplies the nutrition cost without matching the generator's
        # structure. The hero's very first tile can predate terrain memory; in
        # that one unknown case a single adjacent corridor is weak endpoint
        # evidence, while a tile remembered as room floor remains excluded.
        corridor_endpoint = (
            links == 1 if standing_terrain is None
            else standing_corridor and links <= 1
        )
        targets: set[tuple[int, int]] = set()
        for dx, dy, _key in DIRECTIONS:
            target = (pos[0] + dx, pos[1] + dy)
            glyph = _glyph(obs, target)
            known_door = memory is not None and target in memory.doors
            if glyph in WALL_GLYPHS and not known_door:
                targets.add(target)
            elif corridor_endpoint and glyph == " ":
                targets.add(target)
        return frozenset(targets)

    @classmethod
    def _searchable_position(
        cls,
        obs: NethackObservation,
        pos: tuple[int, int],
        memory: LevelMemory | None = None,
    ) -> bool:
        return bool(cls._search_coverage_targets(obs, pos, memory))

    def _search_stagnant(self, obs: NethackObservation, memory: LevelMemory) -> bool:
        depth = obs.vitals.dungeon_level
        turn = obs.vitals.turn
        if depth is None or turn is None or obs.player is None:
            return False
        prior = self.memory.last_change.get(depth)
        if prior is None or prior[0] != memory.map_version:
            return False
        if self._stagnant_latch.get(depth) == memory.map_version:
            return True
        if (
            turn - prior[1] >= SEARCH_STAGNATION_TURNS
            and memory.visits.get(obs.player, 0) >= 3
        ):
            self._stagnant_latch[depth] = memory.map_version
            return True
        return False

    def note_search(self, obs: NethackObservation) -> None:
        depth = obs.vitals.dungeon_level
        if depth is None or obs.player is None:
            return
        memory = self.memory.level(depth)
        memory.searches[obs.player] = memory.searches.get(obs.player, 0) + 1
        for target in self._search_coverage_targets(obs, obs.player, memory):
            memory.search_coverage[target] = memory.search_coverage.get(target, 0) + 1

    def note_kick(self, door: tuple[int, int, int]) -> None:
        self.door_kicks[door] = self.door_kicks.get(door, 0) + 1

    def _kickable_doors(self, depth: int | None) -> list[tuple[int, int, int]]:
        if depth is None:
            return []
        return [
            door for door in sorted(self.failed_doors)
            if door[0] == depth and self.door_kicks.get(door, 0) < KICK_ATTEMPTS_PER_DOOR
        ]

    def _prune_opened_failed_doors(self, obs: NethackObservation) -> None:
        """Forget failed-door memory once the tile is visible and open/gone.

        A door the hero opened or smashed is progress, not a permanent locked
        obstacle: validation val6-a oscillated for hundreds of turns around a
        door its own earlier kick had already destroyed, because the phantom
        stayed in ``failed_doors`` and kept drawing kick approaches while the
        ``+`` glyph check rightly refused to start another kick. The glyph is
        only trustworthy while visible, but every tile the hero stands next to
        is visible by construction.
        """
        depth = obs.vitals.dungeon_level
        if depth is None:
            return
        for door in list(self.failed_doors):
            if door[0] != depth:
                continue
            glyph = _glyph(obs, (door[1], door[2]))
            if glyph not in {"+", " "}:
                self.failed_doors.discard(door)

    def kick_door_direction(self, obs: NethackObservation) -> tuple[tuple[int, int, int], str] | None:
        """A cardinally adjacent locked door worth kicking, if stagnant.

        Kicking is noisy and abuses a turn, so it stays behind the same
        stagnation evidence as searching: while fresh terrain is still being
        revealed, ordinary exploration is the better use of the turn. Once a
        pocket is provably exhausted, the locked door is certain progress --
        the level is connected behind it -- and the kick preempts wandering.
        """
        memory = self.memory.update(obs)
        if memory is None or obs.player is None or obs.prompt != "none":
            return None
        if not self._search_stagnant(obs, memory):
            return None
        self._prune_opened_failed_doors(obs)
        px, py = obs.player
        for door in self._kickable_doors(obs.vitals.dungeon_level):
            for dx, dy, key in CARDINAL:
                if (px + dx, py + dy) == (door[1], door[2]) and _glyph(obs, (door[1], door[2])) == "+":
                    return door, key
        return None

    def plan_kick_approach(self, obs: NethackObservation) -> ExplorationStep | None:
        """Move toward a tile cardinally adjacent to a kickable locked door."""
        memory = self.memory.update(obs)
        if memory is None or obs.player is None or obs.prompt != "none":
            return None
        if not self._search_stagnant(obs, memory):
            return None
        self._prune_opened_failed_doors(obs)
        doors = self._kickable_doors(obs.vitals.dungeon_level)
        if not doors:
            return None
        targets: set[tuple[int, int]] = set()
        for door in doors:
            for dx, dy, _key in CARDINAL:
                pos = (door[1] + dx, door[2] + dy)
                if pos != obs.player and _passable(obs, pos, self.opened_doors):
                    targets.add(pos)
        if not targets:
            return None
        start = obs.player
        for door in doors:
            for dx, dy, _key in CARDINAL:
                if (start[0] + dx, start[1] + dy) == (door[1], door[2]):
                    # Already standing on a kick position: the direct kick
                    # either fires this frame or is deliberately unavailable
                    # (cap/visibility) -- stepping to a *different* adjacent
                    # tile and back is the val6-a ping-pong, never progress.
                    return None
        queue = deque([start])
        parent: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
        distance = {start: 0}
        found: list[tuple[int, int]] = []
        while queue:
            pos = queue.popleft()
            if pos in targets:
                found.append(pos)
            for nxt, key in self._neighbors(obs, pos, DIRECTIONS):
                if nxt in parent:
                    continue
                parent[nxt] = (pos, key)
                distance[nxt] = distance[pos] + 1
                queue.append(nxt)
        if not found:
            return None
        depth = obs.vitals.dungeon_level
        preferred = None
        if depth is not None and self._kick_target is not None:
            preferred_depth, preferred_pos = self._kick_target
            if preferred_depth == depth and preferred_pos in found:
                preferred = preferred_pos
            else:
                self._kick_target = None
        target = preferred if preferred is not None else min(found, key=lambda p: (distance[p], p[1], p[0]))
        if depth is not None:
            self._kick_target = (depth, target)
        cursor = target
        first_key = None
        first_target = None
        while cursor != start:
            edge = parent.get(cursor)
            if edge is None:
                return None
            prev, key = edge
            first_key = key
            first_target = cursor
            if prev == start:
                break
            cursor = prev
        if first_key is None or first_target is None:
            return None
        glyph = _glyph(obs, first_target)
        if not _passable(obs, first_target, self.opened_doors):
            return None
        return ExplorationStep(
            key=first_key,
            source=start,
            target=first_target,
            target_glyph=glyph,
            reason="move toward the locked door worth kicking",
            destination=target,
        )

    def plan_search_step(self, obs: NethackObservation) -> ExplorationStep | None:
        """Move to a bounded search position, or return ``s`` when already there.

        This planner activates only after terrain discovery has stagnated in a
        much-revisited pocket. It is intentionally systematic rather than a
        numeric-prefix search macro: each ``s`` is one reviewed game turn. A
        target wall/rock cell is exhausted after SEARCH_ATTEMPTS_PER_TARGET
        scans that covered it, so stepping one tile sideways no longer repeats
        the same wall segment dozens of extra times.
        """
        memory = self.memory.update(obs)
        if memory is None or obs.player is None or obs.prompt != "none":
            return None
        start = obs.player

        def available(pos: tuple[int, int], cap: int) -> bool:
            targets = self._search_coverage_targets(obs, pos, memory)
            return any(
                memory.search_coverage.get(target, 0) < cap
                for target in targets
            )

        depth = obs.vitals.dungeon_level
        preferred = None
        if depth is not None and self._search_target is not None:
            preferred_depth, preferred_pos = self._search_target
            if preferred_depth == depth:
                preferred = preferred_pos
            else:
                self._search_target = None

        queue = deque([start])
        parent: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
        distance = {start: 0}
        candidates: list[tuple[int, int]] = []
        repeat_candidates: list[tuple[int, int]] = []
        frontier_reachable = 0
        while queue:
            pos = queue.popleft()
            if pos != start:
                if available(pos, SEARCH_ATTEMPTS_FIRST_PASS):
                    candidates.append(pos)
                elif available(pos, SEARCH_ATTEMPTS_PER_TARGET):
                    repeat_candidates.append(pos)
            if _frontier(obs, pos, self.failed_doors):
                frontier_reachable += 1
            for nxt, key in self._neighbors(obs, pos, DIRECTIONS):
                if nxt in parent:
                    continue
                parent[nxt] = (pos, key)
                distance[nxt] = distance[pos] + 1
                queue.append(nxt)
        if frontier_reachable == 0:
            # The structural sealed-pocket proof must use the same movable
            # obstacles as ordinary exploration. A floor item (or a domestic
            # pet) can be crossed even though it is not terrain; ignoring that
            # route makes an open corridor beyond the item look like a dead
            # end and starts dozens of pointless wall searches.
            movable_queue = deque([start])
            movable_seen = {start}
            while movable_queue:
                pos = movable_queue.popleft()
                if _frontier(obs, pos, self.failed_doors):
                    frontier_reachable += 1
                for nxt, key in self._neighbors(
                    obs, pos, DIRECTIONS,
                    movable_glyphs=DOMESTIC_PET_GLYPHS | ITEM_GLYPHS,
                ):
                    if nxt in movable_seen:
                        continue
                    movable_seen.add(nxt)
                    movable_queue.append(nxt)
        # Activation is the disjunction of two independent proofs of a sealed
        # pocket. The turn timer is the legacy evidence; the structural one is
        # frontier exhaustion -- no reachable tile borders the unmapped at all,
        # so ordinary exploration provably cannot discover anything anywhere in
        # the pocket. The timer alone was starved for hundreds of turns in
        # validation val9-a: least-visited circling kept revealing one dark
        # tile at a time, resetting the 80-turn clock while nothing productive
        # happened. Frontier exhaustion cannot false-fire on an open pocket:
        # unattempted doors and corridor mouths into the unmapped are frontier
        # by definition. The moment a search actually finds a secret passage
        # the frontier reappears and ordinary exploration resumes by itself.
        if not self._search_stagnant(obs, memory) and frontier_reachable > 0:
            return None
        first_pass = bool(candidates or available(start, SEARCH_ATTEMPTS_FIRST_PASS))
        cap = SEARCH_ATTEMPTS_FIRST_PASS if first_pass else SEARCH_ATTEMPTS_PER_TARGET
        if not first_pass:
            candidates = repeat_candidates
        if available(start, cap):
            return ExplorationStep(
                key="s", source=start, target=start,
                target_glyph="@", reason="search this stagnant wall-adjacent position",
                destination=start,
            )
        if not candidates:
            self._search_target = None
            return None
        def coverage_order(pos: tuple[int, int]) -> tuple[int, int, int, int, int, int, int]:
            # Prefer scans that cover still-unproven wall cells. Hidden doors
            # are far more common than hidden corridors, and implausible blank
            # rock is already excluded structurally. Among equal wall choices prefer
            # the scan covering the most not-yet-exhausted target cells; this
            # turns the search into a coarse set-cover pass instead of walking
            # one tile at a time along the same wall. Target coverage, then
            # per-position repeats, distance and coordinates only break ties.
            targets = self._search_coverage_targets(obs, pos, memory)
            uncovered = [
                target for target in targets
                if memory.search_coverage.get(target, 0) < cap
            ]
            wall_count = sum(1 for target in uncovered if _glyph(obs, target) in WALL_GLYPHS)
            blank_count = len(uncovered) - wall_count
            least_covered = min(
                (memory.search_coverage.get(target, 0) for target in uncovered),
                default=cap,
            )
            return (
                0 if wall_count else 1,
                -(wall_count * 2 + blank_count),
                least_covered,
                memory.searches.get(pos, 0),
                distance[pos],
                pos[1],
                pos[0],
            )

        if preferred in candidates:
            target = preferred
        else:
            target = min(candidates, key=coverage_order)
        if depth is not None:
            self._search_target = (depth, target)
        cursor = target
        first_key = None
        first_target = None
        while cursor != start:
            edge = parent.get(cursor)
            if edge is None:
                return None
            prev, key = edge
            first_key = key
            first_target = cursor
            if prev == start:
                break
            cursor = prev
        if first_key is None or first_target is None:
            return None
        glyph = _glyph(obs, first_target)
        if not _passable(obs, first_target, self.opened_doors):
            return None
        return ExplorationStep(
            key=first_key,
            source=start,
            target=first_target,
            target_glyph=glyph,
            reason="move to the most promising stagnant wall-adjacent position",
            destination=target,
        )

    def plan_unblock_step(self, obs: NethackObservation) -> ExplorationStep | None:
        """One adjacent floor-item tile when strict planning has no route.

        Items are deliberately not exploration goals, so ``plan_step`` never
        targets them. A corridor can still be blocked by a single item with no
        other passable neighbor: without this bounded step the hero only rests
        while the screen and turn counter move nowhere useful (live 2026-12-02:
        boulder west, potion east, corridor beyond). Only a movement key onto a
        visible item glyph is produced here; the caller still gates prompts,
        creatures, movement conditions, and the final action assertion.
        """
        if obs.prompt != "none" or obs.player is None:
            return None
        start = obs.player
        for dx, dy, key in DIRECTIONS:
            target = (start[0] + dx, start[1] + dy)
            if _passable(obs, target, self.opened_doors) and (start, key) not in self.blocked_steps:
                return None
        for dx, dy, key in DIRECTIONS:
            target = (start[0] + dx, start[1] + dy)
            glyph = _glyph(obs, target)
            if glyph in ITEM_GLYPHS and (start, key) not in self.blocked_steps:
                return ExplorationStep(
                    key=key,
                    source=start,
                    target=target,
                    target_glyph=glyph,
                    reason="the only visible route is a floor item",
                )
        return None

    def plan_item_step(
        self,
        obs: NethackObservation,
        item_glyphs: frozenset[str] = COMESTIBLE_GLYPHS,
    ) -> ExplorationStep | None:
        """First step toward the nearest reachable visible item glyph."""
        if obs.prompt != "none" or obs.player is None:
            return None
        start = obs.player
        queue = deque([start])
        parent: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
        found_pos: tuple[int, int] | None = None
        found_key: str | None = None
        found_item: tuple[int, int] | None = None

        while queue and found_item is None:
            pos = queue.popleft()
            for dx, dy, key in DIRECTIONS:
                nxt = (pos[0] + dx, pos[1] + dy)
                glyph = _glyph(obs, nxt)
                if (
                    glyph in item_glyphs
                    and (pos, key) not in self.blocked_steps
                    and (obs.vitals.dungeon_level or -1, nxt[0], nxt[1]) not in self.unacquirable_items
                ):
                    found_pos = pos
                    found_key = key
                    found_item = nxt
                    break
                if _passable(obs, nxt, self.opened_doors) and (pos, key) not in self.blocked_steps and nxt not in parent:
                    parent[nxt] = (pos, key)
                    queue.append(nxt)

        if found_pos is None or found_key is None or found_item is None:
            return None
        if found_pos == start:
            first_key = found_key
            first_target = found_item
        else:
            cursor = found_pos
            first_key = None
            first_target = None
            while cursor != start:
                edge = parent.get(cursor)
                if edge is None:
                    return None
                prev, key = edge
                first_key = key
                first_target = cursor
                if prev == start:
                    break
                cursor = prev
            if first_key is None or first_target is None:
                return None
        glyph = _glyph(obs, first_target)
        if first_target != found_item and not _passable(obs, first_target, self.opened_doors):
            return None
        if first_target == found_item and glyph not in item_glyphs:
            return None
        if first_target == found_item:
            depth = obs.vitals.dungeon_level
            if depth is not None:
                self.unacquirable_items.add((depth, found_item[0], found_item[1]))
        return ExplorationStep(
            key=first_key,
            source=start,
            target=first_target,
            target_glyph=glyph,
            reason="nearest visible comestible",
        )

    def _plan_step(
        self,
        obs: NethackObservation,
        memory: LevelMemory,
        directions,
        *,
        stairs_only: bool = False,
        preferred_target: tuple[int, int] | None = None,
        movable_glyphs: frozenset[str] = frozenset(),
    ) -> ExplorationStep | None:
        start = obs.player
        assert start is not None
        reverse_key = REVERSE_MOVE_KEYS.get(memory.last_move_key or "")

        def scan(avoid_reverse: bool):
            queue = deque([start])
            parent: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
            distance: dict[tuple[int, int], int] = {start: 0}
            candidates: list[tuple[int, int]] = []

            while queue:
                pos = queue.popleft()
                if pos != start and _glyph(obs, pos) not in movable_glyphs:
                    candidates.append(pos)
                for nxt, key in self._neighbors(obs, pos, directions, movable_glyphs):
                    if avoid_reverse and pos == start and key == reverse_key:
                        continue
                    if nxt in parent:
                        continue
                    parent[nxt] = (pos, key)
                    distance[nxt] = distance[pos] + 1
                    queue.append(nxt)
            return parent, distance, candidates

        # A least-visited frontier target is often the tile the hero just came
        # from. In a corridor or pet swap that degenerates into a two-step
        # ping-pong (2026-12-28 baselines: 26-34% of movement keys were exact
        # backtracks). Prefer any route whose first step is not the exact
        # reverse, but keep the unrestricted graph as a fallback: backing out
        # of a real dead end remains legal, a visible down staircase can still
        # win behind the hero, and a retained destination does not justify a
        # long loop merely to avoid a short reverse step.
        avoid_reverse = not stairs_only and reverse_key is not None
        parent, distance, candidates = scan(avoid_reverse)
        if avoid_reverse:
            unrestricted_parent, unrestricted_distance, unrestricted_candidates = scan(False)

            def stairs_in(scan_parent):
                return [
                    pos
                    for pos in memory.down_stairs
                    if pos != start and pos in scan_parent and _glyph(obs, pos) == ">"
                ]

            preferred_needs_unrestricted = (
                preferred_target is not None
                and preferred_target in unrestricted_candidates
                and preferred_target in candidates
                and distance[preferred_target]
                > unrestricted_distance[preferred_target] + REVERSE_ROUTE_MAX_EXTRA_STEPS
            )
            if (
                (not candidates or stairs_in(unrestricted_parent)) and not stairs_in(parent)
            ) or preferred_needs_unrestricted:
                parent, distance, candidates = (
                    unrestricted_parent, unrestricted_distance, unrestricted_candidates,
                )

        visible_stairs = [
            pos
            for pos in memory.down_stairs
            if pos != start and pos in parent and _glyph(obs, pos) == ">"
        ]
        if visible_stairs:
            target = min(visible_stairs, key=lambda p: (distance[p], p[1], p[0]))
            reason = "reachable visible down-staircase"
        elif stairs_only:
            return None
        elif preferred_target in candidates:
            target = preferred_target
            reason = "continue toward the current exploration destination"
        elif candidates:
            # Frontier first: a cell bordering unexplored terrain is the only
            # step that can reveal new map. Interior coverage of a lit room
            # reveals nothing, yet least-visited-first ordering spent most of
            # every validation run re-stepping it -- val6 measured only
            # 19-36% of moves reaching a first-time tile, and single dungeon
            # levels churned past turn 1000. Visit count still breaks ties
            # between frontier cells, which keeps dead-end wall edges from
            # dominating: their visits accumulate and younger frontier wins,
            # while the stagnation-triggered wall search handles the truly
            # exhausted pocket.
            target = min(
                candidates,
                key=lambda p: (
                    0 if _frontier(obs, p, self.failed_doors) else 1,
                    memory.visits.get(p, 0),
                    distance[p], p[1], p[0],
                ),
            )
            reason = (
                "visible frontier with lowest visit count"
                if _frontier(obs, target, self.failed_doors)
                else "reachable cell with lowest visit count"
            )
        else:
            direct = [nxt for nxt, _key in self._neighbors(obs, start, directions, movable_glyphs)]
            if not direct:
                return None
            target = min(
                direct,
                key=lambda p: (memory.visits.get(p, 0), p[1], p[0]),
            )
            reason = "no visible frontier; choose least-visited safe neighbor"

        # Walk backward to obtain the first key on the BFS path.
        cursor = target
        first_key: str | None = None
        first_target: tuple[int, int] | None = None
        while cursor != start:
            edge = parent.get(cursor)
            if edge is None:
                # direct fallback candidates are guaranteed adjacent.
                dx = cursor[0] - start[0]
                dy = cursor[1] - start[1]
                match = next((key for ex, ey, key in directions if (ex, ey) == (dx, dy)), None)
                first_key = match
                first_target = cursor
                break
            prev, key = edge
            first_key = key
            first_target = cursor
            if prev == start:
                break
            cursor = prev

        if first_key is None or first_target is None:
            return None
        glyph = _glyph(obs, first_target)
        if not _passable(obs, first_target, self.opened_doors) and glyph not in movable_glyphs:
            # Final fail-closed check: never let a stale parent map move onto a
            # creature, item, trap, door or blank cell. Movable glyphs are the
            # sole reviewed exception requested by the caller.
            return None
        return ExplorationStep(
            key=first_key,
            source=start,
            target=first_target,
            target_glyph=glyph,
            reason=reason,
            destination=target,
        )
