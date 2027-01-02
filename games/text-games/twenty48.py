#!/usr/bin/env python3
"""Self-playing 2048 terminal game (4x4, deterministic with --seed)."""
from __future__ import annotations

import random
from array import array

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
# Expectimax already receives the visible score for a merge it can reach
# inside the search horizon, but every opening leaf still occurs immediately
# after one bounded reply move.  The future value of equal pairs that remain
# adjacent at that leaf is otherwise invisible even though creating mergeable
# pairs is the main way to keep the snake chain alive.  Counting adjacent
# equal pairs is the standard 2048 merge-potential heuristic.  The coefficient
# is deliberately smaller than the dominant snake-layout term: it breaks ties
# toward boards that can merge soon without letting low-value pairs pull the
# large tile out of its corner.  Fixed-seed development games 0-99 won 97/100
# with 20, versus 93/100 without the term and 95/100 with 8.  Independent
# holdout games 100-199 then won 93/100 versus 86/100, with mean raw score
# 20016.32 versus 19804.20, so the coefficient was not selected and accepted
# on the same games.
MERGE_WEIGHT = 20.0

SNAKE_ORIENTATION_WEIGHTS = tuple(
    tuple(
        SNAKE_WEIGHTS[orientation[row][col]]
        for row in range(4)
        for col in range(4)
    )
    for orientation in SNAKE_ORIENTATIONS
)

# Expectimax needs the same board mutations hundreds of thousands of times in
# one game.  The rendered board remains a list of tile values, but search uses
# the standard 2048 bitboard encoding: each cell is one nibble containing the
# tile exponent (0=empty, 1=2, 2=4, ...).  A complete 4x4 board therefore fits
# in one Python int, rows fit in 16 bits, and row moves can be table-driven
# instead of rebuilding list slices for every chance branch.  This is an
# implementation detail only; ``move`` remains the rendered-board reference
# used for the actual game update.
MAX_HEURISTIC_ENTRIES = 50_000
MAX_SEARCH_ENTRIES = 50_000
# The opening has too many empty cells for a second expectimax ply to be
# affordable in Python.  Once five or fewer cells are empty the branching factor
# is small enough, and those are precisely the moves where a bad spawn reply
# can collapse the snake.  The depth is chosen once from the pre-move board so
# every candidate direction is compared at the same horizon.  Fixed-seed games
# 0-99 won 93/100 with this threshold, compared with 79/100 for the former
# one-ply policy and 91/100 when the second ply already started at six empty
# cells.
ENDGAME_EMPTY_MAX = 5
WIN_EXPONENT = 11
# The broadcast match ends as soon as 2048 exists, so a proved win is a
# terminal utility rather than another snake-layout heuristic.  One million is
# far outside the merge-score/heuristic range reachable before that terminal
# point; even a small probability of losing a guaranteed win therefore
# outranks any score gained by delaying it.  The constant is never added to
# the displayed score.
WIN_VALUE = 1_000_000.0

_HEURISTIC_CACHE: dict[int, float] = {}
_BEST_VALUE_CACHE: dict[int, float] = {}
_CHANCE_VALUE_CACHE: dict[int, float] = {}
_MOVE_TABLES = None
_HEURISTIC_TABLES = None


def _encode_board(board: list[list[int]]) -> int:
    encoded = 0
    for row in range(4):
        for col in range(4):
            value = board[row][col]
            if value:
                # Tiles are powers of two because they enter as 2/4 and only
                # double through merges, so this is the exact integer log2.
                encoded |= (value.bit_length() - 1) << (4 * (row * 4 + col))
    return encoded


def _transpose_bits(board: int) -> int:
    # Swizzle whole nibbles rather than looping over 16 cells.  The masks are
    # the standard two-step 4x4 bitboard transpose: first exchange the nibbles
    # one row/column away from the diagonal, then exchange the remaining
    # two-row/two-column corner blocks.  Random-board tests compare this with
    # the list transpose in ``move``.
    first = board & 0xF0F00F0FF0F00F0F
    upper = board & 0x0000F0F00000F0F0
    lower = board & 0x0F0F00000F0F0000
    merged = first | (upper << 12) | (lower >> 12)
    diagonal = merged & 0xFF00FF0000FF00FF
    upper_blocks = merged & 0x00FF00FF00000000
    lower_blocks = merged & 0x00000000FF00FF00
    return diagonal | (upper_blocks >> 24) | (lower_blocks << 24)


def _move_tables():
    global _MOVE_TABLES
    if _MOVE_TABLES is not None:
        return _MOVE_TABLES

    def compress_row(row: int, *, reverse: bool) -> tuple[int, int]:
        cells = [(row >> (4 * index)) & 0xF for index in range(4)]
        if reverse:
            cells.reverse()
        values = [value for value in cells if value]
        out = []
        gained = 0
        index = 0
        while index < len(values):
            if index + 1 < len(values) and values[index] == values[index + 1]:
                merged = values[index] + 1
                out.append(merged)
                # The visible merge score is the tile value, not its exponent.
                gained += 1 << merged
                index += 2
            else:
                out.append(values[index])
                index += 1
        out.extend([0] * (4 - len(out)))
        if reverse:
            out.reverse()
        packed = 0
        for index, value in enumerate(out):
            packed |= value << (4 * index)
        return packed, gained

    left = array("I", [0]) * 0x10000
    right = array("I", [0]) * 0x10000
    left_scores = array("I", [0]) * 0x10000
    right_scores = array("I", [0]) * 0x10000
    for row in range(0x10000):
        left[row], left_scores[row] = compress_row(row, reverse=False)
        right[row], right_scores[row] = compress_row(row, reverse=True)
    _MOVE_TABLES = (left, right, left_scores, right_scores)
    return _MOVE_TABLES


def _move_bits(board: int, direction: str) -> tuple[int, int, bool]:
    left, right, left_scores, right_scores = _move_tables()
    if direction in {"left", "right"}:
        rows = left if direction == "left" else right
        scores = left_scores if direction == "left" else right_scores
        moved = 0
        gained = 0
        for row_index in range(4):
            shift = 16 * row_index
            row = (board >> shift) & 0xFFFF
            moved |= rows[row] << shift
            gained += scores[row]
    else:
        rows = left if direction == "up" else right
        scores = left_scores if direction == "up" else right_scores
        transposed = _transpose_bits(board)
        collapsed = 0
        gained = 0
        for row_index in range(4):
            shift = 16 * row_index
            row = (transposed >> shift) & 0xFFFF
            collapsed |= rows[row] << shift
            gained += scores[row]
        moved = _transpose_bits(collapsed)
    return moved, gained, moved != board


def _heuristic_tables():
    global _HEURISTIC_TABLES
    if _HEURISTIC_TABLES is not None:
        return _HEURISTIC_TABLES

    # Only sixteen distinct row weight tuples occur across the eight snake
    # orientations.  A row has exactly 16 bits in the bitboard, so its snake
    # contribution can be a direct table lookup.  The arrays are about 8 MiB
    # in total and replace the previous 128 floating-point multiplications per
    # heuristic call with 32 lookups.  All contributions are integers despite
    # being stored as floats, so regrouping the sum by rows does not change the
    # exact value.
    unique_weights = []
    weight_indices = {}
    for weights in SNAKE_ORIENTATION_WEIGHTS:
        for row in range(4):
            row_weights = tuple(weights[row * 4:(row + 1) * 4])
            if row_weights not in weight_indices:
                weight_indices[row_weights] = len(unique_weights)
                unique_weights.append(row_weights)
    orientation_rows = tuple(
        tuple(weight_indices[tuple(weights[row * 4:(row + 1) * 4])] for row in range(4))
        for weights in SNAKE_ORIENTATION_WEIGHTS
    )

    snake_rows = []
    for weights in unique_weights:
        # Build the lookup through per-column contribution tables.  This is
        # the same exact integer-valued arithmetic as summing the four cell
        # products, but avoids repeating the bit extraction and multiplication
        # for every row during process startup.
        contributions = [
            [exponent * weights[index] for exponent in range(16)]
            for index in range(4)
        ]
        snake_rows.append(array("d", (
            contributions[0][row & 0xF]
            + contributions[1][(row >> 4) & 0xF]
            + contributions[2][(row >> 8) & 0xF]
            + contributions[3][(row >> 12) & 0xF]
            for row in range(0x10000)
        )))

    empty_rows = array("B", [0]) * 0x10000
    horizontal_smoothness = array("d", [0.0]) * 0x10000
    horizontal_merges = array("B", [0]) * 0x10000
    for row in range(0x10000):
        cells = [(row >> (4 * index)) & 0xF for index in range(4)]
        empty_rows[row] = cells.count(0)
        smoothness = 0.0
        merges = 0
        for index in range(3):
            if cells[index] and cells[index + 1]:
                smoothness -= abs(cells[index] - cells[index + 1])
                if cells[index] == cells[index + 1]:
                    merges += 1
        horizontal_smoothness[row] = smoothness
        horizontal_merges[row] = merges

    _HEURISTIC_TABLES = (orientation_rows, snake_rows, empty_rows, horizontal_smoothness,
                         horizontal_merges)
    return _HEURISTIC_TABLES


def _heuristic_bits(board: int) -> float:
    cached = _HEURISTIC_CACHE.get(board)
    if cached is not None:
        return cached
    orientation_rows, snake_rows, empty_rows, horizontal_smoothness, horizontal_merges = (
        _heuristic_tables()
    )
    rows = tuple((board >> (16 * row)) & 0xFFFF for row in range(4))
    empty = sum(empty_rows[row] for row in rows)
    smoothness = sum(horizontal_smoothness[row] for row in rows)
    merges = sum(horizontal_merges[row] for row in rows)
    # Horizontal neighbour pairs are included in the row tables.  Only the
    # twelve vertical adjacent pairs remain; exponents are already the exact
    # log2 values used by the heuristic.
    for row in range(3):
        upper = rows[row]
        lower = rows[row + 1]
        for col in range(4):
            upper_value = (upper >> (4 * col)) & 0xF
            lower_value = (lower >> (4 * col)) & 0xF
            if upper_value and lower_value:
                smoothness -= abs(upper_value - lower_value)
                if upper_value == lower_value:
                    merges += 1
    snake = 0.0
    for table_indices in orientation_rows:
        value = sum(snake_rows[table_indices[row]][rows[row]] for row in range(4))
        snake = max(snake, value)
    # Empty squares and local smoothness remain useful tie-breakers, but the
    # dominant term is the snake layout.  The old heuristic compared raw tile
    # values row-by-row and column-by-column; near endgames that raw difference
    # overwhelmed the merge-order structure and left boards like 256/128/32
    # stacked beneath a cornered 1024.  Log-scaled snake weights instead price
    # each tile by its merge generation and by where it sits in the chain.
    value = empty * 3.0 + smoothness * 0.5 + snake * SNAKE_WEIGHT_SCALE + merges * MERGE_WEIGHT
    if len(_HEURISTIC_CACHE) >= MAX_HEURISTIC_ENTRIES:
        # Correctness never depends on cached entries.  Dropping the whole
        # table is simpler and safer than an eviction policy whose ordering
        # bugs could hide performance regressions in a self-contained game.
        _HEURISTIC_CACHE.clear()
    _HEURISTIC_CACHE[board] = value
    return value


def heuristic(board: list[list[int]]) -> float:
    return _heuristic_bits(_encode_board(board))


def _store_search_value(cache: dict[int, float], key: int, value: float) -> float:
    if len(cache) >= MAX_SEARCH_ENTRIES:
        cache.clear()
    cache[key] = value
    return value


def _has_win(board: int) -> bool:
    return any(
        ((board >> (4 * index)) & 0xF) >= WIN_EXPONENT
        for index in range(16)
    )


def _move_outcome_value(board: int, gained: int, spawn_depth: int) -> float:
    """Value a player move before the random spawn reply.

    A 2048 tile decides the real match even though the main loop completes
    the current spawn/frame before its outer win condition is rechecked.
    Search therefore must not imagine further spawns or replies after that
    point.  ``spawn_depth < 0`` is the static leaf case used by a depth-zero
    reply; otherwise the value includes exactly ``spawn_depth`` additional
    spawn/reply plies.
    """
    if _has_win(board):
        return gained + WIN_VALUE
    if spawn_depth < 0:
        return gained + _heuristic_bits(board)
    return gained + _chance_value(board, spawn_depth)


def _best_value(board: int, depth: int) -> float:
    # Both depth values used here fit in the low two bits, so shifting the
    # 64-bit board makes an exact transposition key.  Chance branches often
    # converge after merges; caching the pure value halves measured endgame
    # search time without changing any decision.
    key = (board << 2) | depth
    cached = _BEST_VALUE_CACHE.get(key)
    if cached is not None:
        return cached
    valid = []
    for direction in DIRECTIONS:
        nxt, gained, changed = _move_bits(board, direction)
        if changed:
            valid.append((nxt, gained))
    if not valid:
        return _store_search_value(_BEST_VALUE_CACHE, key, 0.0)
    value = max(
        _move_outcome_value(nxt, gained, depth - 1)
        for nxt, gained in valid
    )
    return _store_search_value(_BEST_VALUE_CACHE, key, value)


def _chance_value(board: int, depth: int) -> float:
    key = (board << 2) | depth
    cached = _CHANCE_VALUE_CACHE.get(key)
    if cached is not None:
        return cached
    empty = [index for index in range(16) if not ((board >> (4 * index)) & 0xF)]
    if not empty:
        return _store_search_value(_CHANCE_VALUE_CACHE, key, _best_value(board, depth))
    total = 0.0
    for index in empty:
        shift = 4 * index
        total += 0.9 * _best_value(board | (1 << shift), depth)
        total += 0.1 * _best_value(board | (2 << shift), depth)
    return _store_search_value(_CHANCE_VALUE_CACHE, key, total / len(empty))


def _empty_count(board: int) -> int:
    return sum(1 for index in range(16) if not ((board >> (4 * index)) & 0xF))


def choose_move(board: list[list[int]], rng: random.Random) -> str | None:
    encoded = _encode_board(board)
    depth = 1 if _empty_count(encoded) <= ENDGAME_EMPTY_MAX else 0
    best_direction = None
    best_value = None
    for direction in DIRECTIONS:
        nxt, gained, changed = _move_bits(encoded, direction)
        if not changed:
            continue
        value = _move_outcome_value(nxt, gained, depth)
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
