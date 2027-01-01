#!/usr/bin/env python3
"""Stateless, stdlib-only pacman4console CommandBrain; wrapper owns transitions.

Verified against Debian's pacman4console_1.3.orig.tar.gz pacman.c:
GetInput accepts arrow keys; DrawWindow renders C, ./ *, & and coloured BLANK
walls. The maze is 28x29 at pane (1,1); lives are outside it (row 30).
https://deb.debian.org/debian/pool/main/p/pacman4console/
Debian patches/levels installs maps in /usr/share/pacman4console/Levels.
Read those maps, never treat every blank as passable. Without a matching map,
only visibly occupied food cells are known passable (degraded baseline).
BFS heads toward food while avoiding ordinary `&` ghosts. During a power-up
the game renders vulnerable blue ghosts as countdown digits; BFS pursues
those high-value digits instead. Custom maps/shifted windows are not
supported. Real-game timing and installed version remain unverified.
"""
from __future__ import annotations

from collections import deque
import json
import math
import os
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
WEIGHTS_PATH = Path(os.environ.get(
    "DOCICH_BRAIN_WEIGHTS", str(REPO_ROOT / "run/brain/pacman4console/weights.json"),
))
DEFAULT_WEIGHTS = {"ghost_radius": 1.0, "vulnerable_pursuit_speed": 2.0}
LEVELS_DIR = Path(os.environ.get("DOCICH_PACMAN_LEVELS_DIR", "/usr/share/pacman4console/Levels"))
WIDTH, HEIGHT = 28, 29
DIRS = (("Up", 0, -1), ("Left", -1, 0), ("Down", 0, 1), ("Right", 1, 0))


def load_weights() -> dict:
    weights = dict(DEFAULT_WEIGHTS)
    try:
        data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in weights:
                value = data.get(key)
                if type(value) in (int, float) and math.isfinite(value):
                    weights[key] = value
    except (OSError, ValueError, OverflowError, RecursionError):
        pass
    return weights


def _read_map_cells(level: int) -> list[int] | None:
    if not 1 <= level <= 9:
        return None
    try:
        tokens = (LEVELS_DIR / f"level{level:02d}.dat").read_text(encoding="utf-8").split()
        cells = [int(v) for v in tokens]
    except (OSError, ValueError):
        return None
    if len(cells) != WIDTH * HEIGHT + 1 or cells[-1] != level:
        return None
    if any(not 0 <= v <= 9 for v in cells[:-1]):
        return None
    return cells[:-1]


def _walkable_cells(cells: list[int], *, include_ghost_door: bool) -> set:
    def passable(value: int) -> bool:
        if value == 1:
            return False
        # pacman.c gives value 4 two different meanings by actor: it is a wall
        # for Pacman (GetInput/MovePacman reject it) but ordinary floor for the
        # ghosts (MoveGhosts rejects only value 1).  Keeping the door out of the
        # ghost graph would both misclassify a ghost crossing it as corrupt
        # input and hide the first step of a ghost leaving the house.
        return include_ghost_door or value != 4

    return {
        (i % WIDTH, i // WIDTH)
        for i, v in enumerate(cells)
        if passable(v)
    }


def load_actor_maps(level: int) -> tuple[set, set] | None:
    """Return the validated (Pacman, ghost) walkability graphs for a level."""
    cells = _read_map_cells(level)
    if cells is None:
        return None
    return (
        _walkable_cells(cells, include_ghost_door=False),
        _walkable_cells(cells, include_ghost_door=True),
    )


def neighbours(cell):
    x, y = cell
    for key, dx, dy in DIRS:
        # The game supports tunnels at both pairs of maze edges.
        yield key, ((x + dx) % WIDTH, (y + dy) % HEIGHT)


def decide(text: str, weights: dict) -> str | None:
    lower = text.lower()
    if any(marker in lower for marker in (
        "press any key", "game over", "main menu", "difficulty", "paused",
        "play again", "enter your name",
    )):
        return None
    lines = text.splitlines()
    if len(lines) < 32:
        return None
    status = lines[31]
    level = re.search(r"\bLevel:\s*([0-9]+)\b", status)
    if level is None or not re.search(r"\bScore:\s*[0-9]+\b", status):
        return None
    rows = [row[1:WIDTH + 1].ljust(WIDTH) for row in lines[1:HEIGHT + 1]]
    heads, food = [], set()
    ghosts, vulnerable_ghosts = set(), {}
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch == "C":
                heads.append((x, y))
            elif ch in ".*":
                food.add((x, y))
            elif ch == "&":
                ghosts.add((x, y))
            elif ch in "0123456789:":
                # pacman.c DrawWindow renders ordinary ghosts as '&', but while
                # a power-up is active it renders every vulnerable ghost as
                # tleft + '0'.  At level 1 the initial 10-second timer is
                # therefore ':' (ASCII 58), not a digit.  Those glyphs are the
                # actual blue ghosts, not wall or HUD noise: they move at half
                # speed and are worth far more than a one-point pellet.
                vulnerable_ghosts[(x, y)] = 10 if ch == ":" else int(ch)
    if len(heads) != 1:
        return None
    head = heads[0]
    visible = food | ghosts | set(vulnerable_ghosts) | {head}
    actor_maps = load_actor_maps(int(level[1]))
    if actor_maps is None:
        walkable = ghost_walkable = None
    else:
        walkable, ghost_walkable = actor_maps
    pacman_visible = food | {head}
    ghost_visible = ghosts | set(vulnerable_ghosts)
    if (walkable is None or ghost_walkable is None
            or not pacman_visible <= walkable
            or not ghost_visible <= ghost_walkable):
        # Missing/mismatched map: do not infer corridors through invisible walls.
        # Validate the two actors against their own graphs; in particular a
        # ghost crossing the house door (map value 4) is a normal frame even
        # though Pacman can never enter that cell.
        walkable = visible
        ghost_walkable = visible
    radius = int(max(0, min(4, weights["ghost_radius"])))
    danger = set(ghosts)
    frontier = set(ghosts)
    for _ in range(radius):
        frontier = {n for c in frontier for _, n in neighbours(c) if n in ghost_walkable} - danger
        danger.update(frontier)

    def route(blocked, targets):
        seen = {head}
        queue = deque([(head, None, 0)])
        while queue:
            cell, first, distance = queue.popleft()
            if cell in targets and first is not None:
                return first, distance
            for key, nxt in neighbours(cell):
                if nxt in walkable and nxt not in blocked and nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, first or key, distance + 1))
        return None

    def route_key(blocked, targets):
        found = route(blocked, targets)
        return found[0] if found is not None else None

    pursuit_speed = float(max(0, min(4, weights["vulnerable_pursuit_speed"])))

    def vulnerable_route(blocked):
        if not vulnerable_ghosts:
            return None
        found = route(blocked, set(vulnerable_ghosts))
        if found is None:
            return None
        first, distance = found
        remaining = max(vulnerable_ghosts.values())
        # pacman.h sets SpeedOfGame to 175ms, so Pacman traverses about 5.7
        # cells/s.  Vulnerable ghosts move at half speed; a directly fleeing
        # ghost can therefore be caught at a theoretical closing rate of about
        # 2.9 cells/s.  The default 2 cells/s is deliberately conservative
        # because turns, tunnels, and the ghost's random choices make the real
        # rate lower.  It prevents cross-maze pursuits that cannot finish
        # before the countdown digit expires.
        if distance <= remaining * pursuit_speed:
            return first
        return None

    # A vulnerable ghost is worth 20 points before the chain multiplier, while
    # a pellet is worth 1.  It also moves at half speed until its countdown
    # expires, so the standard power-up play is to chase a reachable one rather
    # than keep avoiding it as if it were still dangerous.  Food remains the
    # target when the blue ghost is too far away or unreachable (for example
    # inside the ghost house, whose door is impassable to Pacman).
    key = vulnerable_route(danger) or route_key(danger, food)
    if key is None:
        # Emergency movement preserves the previous fail-open behavior when
        # every safe route is blocked by ordinary ghosts.
        key = vulnerable_route(ghosts) or route_key(ghosts, food)
    if key:
        return key
    # Still supply a movement key between levels / when food is unreachable;
    # prefer a known corridor, but never send quit, pause, or transition keys.
    for blocked in (danger, ghosts):
        for key, nxt in neighbours(head):
            if nxt in walkable and nxt not in blocked:
                return key
    return "Right"


def main() -> int:
    code = 0
    key = None
    try:
        obs = json.load(sys.stdin)
        if not isinstance(obs, dict) or not isinstance(obs.get("text"), str):
            code = 2
        else:
            key = decide(obs["text"], load_weights())
    except (ValueError, OSError, RecursionError):
        code = 2
    actions = [] if key is None else [{"type": "key", "keys": [key]}]
    print(json.dumps({"actions": actions}), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
