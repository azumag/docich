#!/usr/bin/env python3
"""Self-playing Sokoban terminal game with a bounded BFS solver."""
from __future__ import annotations

from collections import deque

from _common import parse_args, pause, record_score, render

# Selected small puzzles from David W. Skinner's Microban collection
# (copyright David W. Skinner, revised April 2000,
# http://users.bentonrea.com/~sasquatch/sokoban/).
# The author permits the set to be freely distributed provided proper credit
# is preserved.  The original three ad-hoc boards were solved in six to nine
# moves, so three wrapped matches occupied only a few seconds of the corner.
# These selections keep the same small-grid Sokoban format but are long enough
# for viewers to follow the solver's plan.
LEVELS = [
    # Microban 3
    [
        "  ####",
        "###  ####",
        "#     $ #",
        "# #  #$ #",
        "# . .#@ #",
        "#########",
    ],
    # Microban 6
    [
        "###### #####",
        "#    ###   #",
        "# $$     #@#",
        "# $ #...   #",
        "#   ########",
        "#####",
    ],
    # Microban 8
    [
        "  ######",
        "  # ..@#",
        "  # $$ #",
        "  ## ###",
        "   # #",
        "   # #",
        "#### #",
        "#    ##",
        "# #   #",
        "#   # #",
        "###   #",
        "  #####",
    ],
    # Microban 9
    [
        "#####",
        "#.  ##",
        "#@$$ #",
        "##   #",
        " ##  #",
        "  ##.#",
        "   ###",
    ],
    # Microban 10
    [
        "      #####",
        "      #.  #",
        "      #.# #",
        "#######.# #",
        "# @ $ $ $ #",
        "# # # # ###",
        "#       #",
        "#########",
    ],
    # Microban 11
    [
        "  ######",
        "  #    #",
        "  # ##@##",
        "### # $ #",
        "# ..# $ #",
        "#       #",
        "#  ######",
        "####",
    ],
    # Microban 12
    [
        "#####",
        "#   ##",
        "# $  #",
        "## $ ####",
        " ###@.  #",
        "  #  .# #",
        "  #     #",
        "  #######",
    ],
    # Microban 13
    [
        "####",
        "#. ##",
        "#.@ #",
        "#. $#",
        "##$ ###",
        " # $  #",
        " #    #",
        " #  ###",
        " ####",
    ],
    # Microban 17
    [
        "#####",
        "# @ #",
        "#...#",
        "#$$$##",
        "#    #",
        "#    #",
        "######",
    ],
    # Microban 18
    [
        "#######",
        "#     #",
        "#. .  #",
        "# ## ##",
        "#  $ #",
        "###$ #",
        "  #@ #",
        "  #  #",
        "  ####",
    ],
    # Microban 19
    [
        "########",
        "#   .. #",
        "#  @$$ #",
        "##### ##",
        "   #  #",
        "   #  #",
        "   #  #",
        "   ####",
    ],
    # Microban 20
    [
        "#######",
        "#     ###",
        "#  @$$..#",
        "#### ## #",
        "  #     #",
        "  #  ####",
        "  #  #",
        "  ####",
    ],
]

DIRECTIONS = [(-1, 0, "U"), (1, 0, "D"), (0, -1, "L"), (0, 1, "R")]


def parse_level(lines: list[str]):
    walls: set[tuple[int, int]] = set()
    goals: set[tuple[int, int]] = set()
    boxes: set[tuple[int, int]] = set()
    player = None
    for row, line in enumerate(lines):
        for col, char in enumerate(line):
            cell = (row, col)
            if char == "#":
                walls.add(cell)
            elif char == ".":
                goals.add(cell)
            elif char == "$":
                boxes.add(cell)
            elif char == "@":
                player = cell
    if player is None or len(boxes) != len(goals) or not boxes:
        raise ValueError("invalid Sokoban level")
    return walls, goals, frozenset(boxes), player


def solve(walls, goals, boxes, player, limit=200000):
    start = (player, boxes)
    if boxes <= goals:
        return []
    queue = deque([start])
    parent: dict[tuple[tuple[int, int], frozenset[tuple[int, int]]], tuple] = {start: (None, "")}
    seen = {start}
    while queue and len(seen) < limit:
        current_player, current_boxes = queue.popleft()
        for dr, dc, label in DIRECTIONS:
            nxt = (current_player[0] + dr, current_player[1] + dc)
            if nxt in walls:
                continue
            new_boxes = current_boxes
            if nxt in current_boxes:
                beyond = (nxt[0] + dr, nxt[1] + dc)
                if beyond in walls or beyond in current_boxes:
                    continue
                new_boxes = frozenset((current_boxes - {nxt}) | {beyond})
            state = (nxt, new_boxes)
            if state in seen:
                continue
            seen.add(state)
            parent[state] = ((current_player, current_boxes), label)
            if new_boxes <= goals:
                path = []
                cursor = state
                while parent[cursor][0] is not None:
                    prev, move = parent[cursor]
                    path.append(move)
                    cursor = prev
                return list(reversed(path))
            queue.append(state)
    return None


def frame(lines, walls, goals, boxes, player, status):
    output = []
    for row, line in enumerate(lines):
        chars = []
        for col in range(len(line)):
            cell = (row, col)
            if cell == player:
                chars.append("@")
            elif cell in boxes:
                chars.append("*" if cell in goals else "$")
            elif cell in goals:
                chars.append(".")
            elif cell in walls:
                chars.append("#")
            else:
                chars.append(" ")
        output.append("".join(chars))
    output.append(status)
    return "\n".join(output)


def main() -> int:
    args = parse_args("Sokoban auto-play")
    lines = LEVELS[args.seed % len(LEVELS)]
    walls, goals, boxes, player = parse_level(lines)
    render(frame(lines, walls, goals, boxes, player, "Sokoban | auto-play | solving..."))
    path = solve(walls, goals, boxes, player)
    if path is None:
        render(frame(lines, walls, goals, boxes, player, "RESULT: UNSOLVED score=0"))
        record_score(args.scorelog, "sokoban", 0)
        return 0
    moves = 0
    pushes = 0
    for move in path:
        dr, dc = {"U": (-1, 0), "D": (1, 0), "L": (0, -1), "R": (0, 1)}[move]
        nxt = (player[0] + dr, player[1] + dc)
        if nxt in boxes:
            beyond = (nxt[0] + dr, nxt[1] + dc)
            boxes = frozenset((boxes - {nxt}) | {beyond})
            pushes += 1
        player = nxt
        moves += 1
        render(frame(
            lines, walls, goals, boxes, player,
            f"Sokoban | moves={moves} pushes={pushes}",
        ))
        pause(args.delay)
    # The old coefficients were calibrated for the former six-to-nine-move
    # boards and put every real Microban clear at the 100-point floor.  Keep
    # the same 1500-point scale but spread the longer curated solutions over a
    # useful range: walking still costs less than pushing because pushes are
    # the puzzle-solving work viewers can compare between runs.
    score = max(100, 1500 - moves * 3 - pushes * 6)
    render(frame(
        lines, walls, goals, boxes, player,
        f"RESULT: CLEAR moves={moves} pushes={pushes} score={score}",
    ))
    record_score(args.scorelog, "sokoban", score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
