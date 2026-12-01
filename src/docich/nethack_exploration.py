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
from dataclasses import dataclass, field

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
PASSABLE = frozenset({".", "#", "<", ">"})
OPEN_DOOR_GLYPHS = frozenset({"-", "|", "−"})
# Floor-item glyphs. An item is not a route and stays out of normal planning,
# but the hero can safely stand on its tile, so a single item blocking a
# one-tile corridor must not freeze the run forever. ``+`` is excluded because
# it is also the closed-door glyph; `` ` `` is a boulder, not an item.
ITEM_GLYPHS = frozenset({"!", "?", "%", "$", "(", "[", ")", "/", "=", '"', "*"})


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


class NethackExplorationMemory:
    """Visited/visible memory keyed by visible dungeon level."""

    def __init__(self) -> None:
        self.levels: dict[int, LevelMemory] = {}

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

    def update(self, obs: NethackObservation) -> LevelMemory | None:
        depth = obs.vitals.dungeon_level
        if depth is None:
            return None
        memory = self.level(depth)
        for y, row in enumerate(obs.map_rows):
            for x, glyph in enumerate(row):
                if glyph != " ":
                    memory.seen[(x, y)] = glyph
                    if glyph == ">":
                        memory.down_stairs.add((x, y))
                    elif glyph == "<":
                        memory.up_stairs.add((x, y))
                    elif glyph == "+":
                        memory.doors.add((x, y))
        if obs.player is not None:
            memory.visits[obs.player] = memory.visits.get(obs.player, 0) + 1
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


class NethackExplorer:
    """One-step BFS explorer over currently visible safe terrain."""

    def __init__(self, memory: NethackExplorationMemory | None = None) -> None:
        self.memory = memory or NethackExplorationMemory()
        # Updated only by the production resolver from returned action plans.
        # A visible floor does not prove a diagonal doorway/squeeze is legal.
        self.blocked_steps: set[tuple[tuple[int, int], str]] = set()
        # '-' and '|' also draw walls. Treat them as passable only after this
        # runtime opened the coordinate from a visible '+' door.
        self.opened_doors: set[tuple[int, int, int]] = set()
        self.failed_doors: set[tuple[int, int, int]] = set()

    def mark_opened_door(self, door: tuple[int, int, int]) -> None:
        self.opened_doors.add(door)

    def mark_failed_door(self, door: tuple[int, int, int]) -> None:
        self.failed_doors.add(door)

    def _neighbors(self, obs: NethackObservation, pos: tuple[int, int], directions):
        for dx, dy, key in directions:
            nxt = (pos[0] + dx, pos[1] + dy)
            if _passable(obs, nxt, self.opened_doors) and (pos, key) not in self.blocked_steps:
                yield nxt, key

    def plan_step(self, obs: NethackObservation) -> ExplorationStep | None:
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
        if stair_step is not None:
            return stair_step
        stair_step = self._plan_step(obs, memory, DIRECTIONS, stairs_only=True)
        if stair_step is not None:
            return stair_step

        return self._plan_step(obs, memory, CARDINAL) or self._plan_step(obs, memory, DIRECTIONS)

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

    def _plan_step(
        self,
        obs: NethackObservation,
        memory: LevelMemory,
        directions,
        *,
        stairs_only: bool = False,
    ) -> ExplorationStep | None:
        start = obs.player
        assert start is not None
        queue = deque([start])
        parent: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
        distance: dict[tuple[int, int], int] = {start: 0}
        candidates: list[tuple[int, int]] = []

        while queue:
            pos = queue.popleft()
            if pos != start and _frontier(obs, pos, self.failed_doors):
                candidates.append(pos)
            for nxt, key in self._neighbors(obs, pos, directions):
                if nxt in parent:
                    continue
                parent[nxt] = (pos, key)
                distance[nxt] = distance[pos] + 1
                queue.append(nxt)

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
        elif candidates:
            # Prefer least-visited frontier, then shortest route, then stable
            # coordinate ordering for deterministic tests/replays.
            target = min(
                candidates,
                key=lambda p: (memory.visits.get(p, 0), distance[p], p[1], p[0]),
            )
            reason = "visible frontier with lowest visit count"
        else:
            direct = [nxt for nxt, _key in self._neighbors(obs, start, directions)]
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
        if not _passable(obs, first_target, self.opened_doors):
            # Final fail-closed check: never let a stale parent map move onto a
            # creature, item, trap, door or blank cell.
            return None
        return ExplorationStep(
            key=first_key,
            source=start,
            target=first_target,
            target_glyph=glyph,
            reason=reason,
        )
