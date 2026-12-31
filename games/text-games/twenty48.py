#!/usr/bin/env python3
"""Self-playing 2048 terminal game (4x4, deterministic with --seed)."""
from __future__ import annotations

import random
from operator import mul

from _common import parse_args, pause, record_score, render

DIRECTIONS = ("up", "left", "down", "right")
# The old 150-move stop made the stated goal unreachable: merging preserves
# total tile mass, and 150 random spawns add only about 330 mass while a 2048
# tile alone needs at least 2048.  Fixed-seed evaluation (40 seeds) ended every
# game before 1200 moves and produced the same results at caps 1200/1500/2000,
# so 1200 keeps a hard upper bound without cutting off observed winning runs.
MOVE_LIMIT = 1200


def _compress(line: list[int]) -> tuple[list[int], int]:
    values = [value for value in line if value]
    out: list[int] = []
    gained = 0
    index = 0
    while index < len(values):
        if index + 1 < len(values) and values[index] == values[index + 1]:
            merged = values[index] * 2
            out.append(merged)
            gained += merged
            index += 2
        else:
            out.append(values[index])
            index += 1
    out.extend([0] * (4 - len(out)))
    return out, gained


def move(board: list[list[int]], direction: str) -> tuple[list[list[int]], int, bool]:
    if direction in {"left", "right"}:
        new_board: list[list[int]] = []
        gained = 0
        for row in board:
            line = row if direction == "left" else list(reversed(row))
            compressed, value = _compress(line)
            gained += value
            new_board.append(compressed if direction == "left" else list(reversed(compressed)))
    else:
        columns = [[board[row][col] for row in range(4)] for col in range(4)]
        new_columns: list[list[int]] = []
        gained = 0
        for column in columns:
            line = column if direction == "up" else list(reversed(column))
            compressed, value = _compress(line)
            gained += value
            new_columns.append(compressed if direction == "up" else list(reversed(compressed)))
        new_board = [[new_columns[col][row] for col in range(4)] for row in range(4)]
    return new_board, gained, new_board != board


def spawn(board: list[list[int]], rng: random.Random) -> None:
    empty = [(row, col) for row in range(4) for col in range(4) if board[row][col] == 0]
    if not empty:
        return
    row, col = rng.choice(empty)
    board[row][col] = 4 if rng.random() < 0.1 else 2


# Industry-standard 2048 agents keep large tiles in one corner and arrange the
# rest in a descending "snake" so same-valued tiles become adjacent in merge
# order.  The ranks below describe that snake.  Every rotation/reflection is
# equivalent for a self-playing agent: fixing one corner would be simpler, but
# would arbitrarily discard games whose large tile became established in
# another corner before the policy was applied.
SNAKE_RANKS = (
    (15, 14, 13, 12),
    (8, 9, 10, 11),
    (7, 6, 5, 4),
    (0, 1, 2, 3),
)


def _snake_orientations() -> tuple[tuple[tuple[int, ...], ...], ...]:
    orientations = []
    current = [list(row) for row in SNAKE_RANKS]
    for _rotation in range(4):
        candidates = (current, [list(reversed(row)) for row in current])
        for candidate in candidates:
            frozen = tuple(tuple(row) for row in candidate)
            if frozen not in orientations:
                orientations.append(frozen)
        current = [list(row) for row in zip(*current[::-1])]
    return tuple(orientations)


SNAKE_ORIENTATIONS = _snake_orientations()
# Normalizing by the highest snake weight keeps the layout score dimensionless.
# The factor 100 was selected by fixed-seed evaluation: over seeds 0-99 it
# raised 2048 clears from 23/100 with the former raw-difference monotonicity
# heuristic to 79/100, while the shallower factors tested (1.25/1.5 or scale
# 10) were weaker.  This is a heuristic coefficient, not a score the player
# sees.
SNAKE_WEIGHT_BASE = 2.0
SNAKE_WEIGHTS = tuple(SNAKE_WEIGHT_BASE ** rank for rank in range(16))
SNAKE_WEIGHT_SCALE = 100.0 / SNAKE_WEIGHTS[15]

# ``heuristic`` is the innermost expectimax loop: every move choice evaluates
# it once per legal reply for every possible random spawn.  Keep the board scan
# flat and precompute row-major weights/neighbour pairs.  This changes no
# score term; it only avoids rebuilding the same 4x4 index arithmetic and
# orientation tables hundreds of times per rendered move.
SMOOTHNESS_PAIRS = tuple(
    (row * 4 + col, (row + dr) * 4 + col + dc)
    for row in range(4)
    for col in range(4)
    for dr, dc in ((1, 0), (0, 1))
    if row + dr < 4 and col + dc < 4
)
SNAKE_ORIENTATION_WEIGHTS = tuple(
    tuple(
        SNAKE_WEIGHTS[orientation[row][col]]
        for row in range(4)
        for col in range(4)
    )
    for orientation in SNAKE_ORIENTATIONS
)

# Exact-board memoization for the pure heuristic.  The expectimax walk below
# enumerates every empty-cell spawn for every legal reply.  Different move and
# spawn branches repeatedly converge to the same small 4x4 board even though
# the lists themselves are freshly allocated; one measured seed-0 game asked
# for 152,987 evaluations but only 66,784 distinct boards.  The cache is not
# part of the game state and cannot affect choices because the heuristic is a
# pure function of the 16 cell values.  A hard cap keeps a pathological long
# process from growing memory without changing any value.
MAX_HEURISTIC_ENTRIES = 100_000
_HEURISTIC_CACHE: dict[tuple[int, ...], float] = {}


def heuristic(board: list[list[int]]) -> float:
    cells = tuple(value for row in board for value in row)
    cached = _HEURISTIC_CACHE.get(cells)
    if cached is not None:
        return cached
    # Tiles are always powers of two because they enter as 2/4 and only double
    # through merges.  ``bit_length() - 1`` is therefore the exact integer
    # log2(tile), but avoids a floating-point library call in this hot loop.
    logs = tuple(value.bit_length() - 1 if value else 0 for value in cells)
    smoothness = 0.0
    for first, second in SMOOTHNESS_PAIRS:
        if cells[first] and cells[second]:
            smoothness -= abs(logs[first] - logs[second])
    # ``map(mul, logs, weights)`` keeps the same row-major summation order as
    # the former nested loops while moving the per-cell iteration into small
    # fixed tuples.  The maximum is still taken in SNAKE_ORIENTATIONS order.
    snake = max(
        sum(map(mul, logs, weights))
        for weights in SNAKE_ORIENTATION_WEIGHTS
    )
    # Empty squares and local smoothness remain useful tie-breakers, but the
    # dominant term is the snake layout.  The old heuristic compared raw tile
    # values row-by-row and column-by-column; near endgames that raw difference
    # overwhelmed the merge-order structure and left boards like 256/128/32
    # stacked beneath a cornered 1024.  Log-scaled snake weights instead price
    # each tile by its merge generation and by where it sits in the chain.
    value = cells.count(0) * 3.0 + smoothness * 0.5 + snake * SNAKE_WEIGHT_SCALE
    if len(_HEURISTIC_CACHE) >= MAX_HEURISTIC_ENTRIES:
        # Correctness never depends on cached entries.  Dropping the whole
        # table is simpler and safer than an eviction policy whose ordering
        # bugs could hide performance regressions in a self-contained game.
        _HEURISTIC_CACHE.clear()
    _HEURISTIC_CACHE[cells] = value
    return value


def _chance_value(board: list[list[int]], depth: int) -> float:
    empty = [(row, col) for row in range(4) for col in range(4) if board[row][col] == 0]
    if not empty:
        return _best_value(board, depth)
    total = 0.0
    for row, col in empty:
        for tile, probability in ((2, 0.9), (4, 0.1)):
            nxt = [line[:] for line in board]
            nxt[row][col] = tile
            total += probability * _best_value(nxt, depth)
    return total / len(empty)


def _best_value(board: list[list[int]], depth: int) -> float:
    moves = [move(board, direction) for direction in DIRECTIONS]
    valid = [(nxt, gained) for nxt, gained, changed in moves if changed]
    if not valid:
        return 0.0
    if depth <= 0:
        return max(gained + heuristic(nxt) for nxt, gained in valid)
    best = -1e18
    for nxt, gained in valid:
        best = max(best, gained + _chance_value(nxt, depth - 1))
    return best


def choose_move(board: list[list[int]], rng: random.Random) -> str | None:
    best_direction = None
    best_value = None
    for direction in DIRECTIONS:
        nxt, gained, changed = move(board, direction)
        if not changed:
            continue
        value = gained + _chance_value(nxt, 0)
        if best_value is None or value > best_value:
            best_value = value
            best_direction = direction
    return best_direction


def frame(board: list[list[int]], score: int, moves: int) -> str:
    lines = [
        "2048 | auto-play",
        f"Score: {score}  Moves: {moves}  Max: {max(max(row) for row in board)}",
        "+------+------+------+------+",
    ]
    for row in board:
        cells = "".join(f"| {value if value else '.':>4} " for value in row)
        lines.append(cells + "|")
        lines.append("+------+------+------+------+")
    return "\n".join(lines)


def main() -> int:
    args = parse_args("2048 auto-play")
    rng = random.Random(args.seed)
    board = [[0] * 4 for _ in range(4)]
    spawn(board, rng)
    spawn(board, rng)
    score = 0
    moves = 0
    render(frame(board, score, moves))
    while moves < MOVE_LIMIT and max(max(row) for row in board) < 2048:
        direction = choose_move(board, rng)
        if direction is None:
            break
        board, gained, _ = move(board, direction)
        score += gained
        moves += 1
        spawn(board, rng)
        render(frame(board, score, moves))
        pause(args.delay)
    win = max(max(row) for row in board) >= 2048
    result = "WIN" if win else "END"
    render(frame(board, score, moves) + f"\nRESULT: {result} score={score}")
    record_score(args.scorelog, "twenty48", score + (2048 if win else 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
