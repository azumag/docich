#!/usr/bin/env python3
"""Self-playing Connect Four terminal game (7x6, alpha-beta search)."""
from __future__ import annotations

import random

from _common import parse_args, pause, record_score, render

ROWS = 6
COLS = 7
ORDER = [3, 2, 4, 1, 5, 0, 6]
WINDOW_WEIGHTS = (0, 1, 10, 100)
# Alpha-beta transposition entries are a cache, never part of the game state.
# A depth-5 game normally uses only tens of thousands of entries; the hard cap
# prevents a pathological tree from growing memory without changing any value.
MAX_TRANSPOSITION_ENTRIES = 100_000
TT_EXACT = 0
TT_LOWER = 1
TT_UPPER = 2


def _window_coordinates() -> list[tuple[tuple[int, int], ...]]:
    windows = []
    for row in range(ROWS):
        for col in range(COLS - 3):
            windows.append(tuple((row, col + i) for i in range(4)))
    for col in range(COLS):
        for row in range(ROWS - 3):
            windows.append(tuple((row + i, col) for i in range(4)))
    for row in range(ROWS - 3):
        for col in range(COLS - 3):
            windows.append(tuple((row + i, col + i) for i in range(4)))
            windows.append(tuple((row + 3 - i, col + i) for i in range(4)))
    return windows


WINDOW_COORDS = _window_coordinates()


def legal_moves(board: list[list[int]]) -> list[int]:
    return [col for col in range(COLS) if board[ROWS - 1][col] == 0]


def drop(board: list[list[int]], col: int, player: int) -> int:
    for row in range(ROWS):
        if board[row][col] == 0:
            board[row][col] = player
            return row
    raise ValueError("column full")


def wins(board: list[list[int]], row: int, col: int, player: int) -> bool:
    for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
        count = 1
        for sign in (1, -1):
            r, c = row + dr * sign, col + dc * sign
            while 0 <= r < ROWS and 0 <= c < COLS and board[r][c] == player:
                count += 1
                r += dr * sign
                c += dc * sign
        if count >= 4:
            return True
    return False


def evaluate(board: list[list[int]]) -> int:
    score = 0
    # WINDOW_COORDS is built once because minimax evaluates many leaves.  The
    # scoring rule itself intentionally remains the simple industry-standard
    # four-cell-window heuristic: count open windows for each side, ignore
    # windows already blocked by the opponent, and add a small center bias.
    for coords in WINDOW_COORDS:
        player1 = 0
        player2 = 0
        for row, col in coords:
            piece = board[row][col]
            if piece == 1:
                player1 += 1
            elif piece == 2:
                player2 += 1
        if player1 and player2:
            continue
        if player1:
            score += WINDOW_WEIGHTS[player1]
        elif player2:
            score -= WINDOW_WEIGHTS[player2]
    center = [board[row][3] for row in range(ROWS)]
    score += center.count(1) * 3 - center.count(2) * 3
    return score


def _board_key(board: list[list[int]]) -> bytes:
    """Compact immutable key for the transposition table."""
    return bytes(cell for row in board for cell in row)


def minimax(board, depth, alpha, beta, maximizing, cache):
    moves = [col for col in ORDER if board[ROWS - 1][col] == 0]
    if not moves:
        return 0
    if depth <= 0:
        return evaluate(board)

    original_alpha = alpha
    original_beta = beta
    key = (_board_key(board), depth, maximizing)
    cached = cache.get(key)
    if cached is not None:
        cached_value, cached_flag = cached
        # Alpha-beta stores bounds as well as exact values.  Reusing a cutoff
        # value as exact corrupts move ordering, so each entry keeps whether it
        # is exact, a lower bound, or an upper bound.  Depth is part of the key,
        # so a hit always belongs to the same horizon instead of mixing values
        # backed up from different depths.
        if cached_flag == TT_EXACT:
            return cached_value
        if cached_flag == TT_LOWER:
            alpha = max(alpha, cached_value)
        else:
            beta = min(beta, cached_value)
        if alpha >= beta:
            return cached_value

    if maximizing:
        best = -10**9
        for col in moves:
            row = drop(board, col, 1)
            if wins(board, row, col, 1):
                value = 1_000_000 + depth
            else:
                value = minimax(board, depth - 1, alpha, beta, False, cache)
            board[row][col] = 0
            best = max(best, value)
            alpha = max(alpha, best)
            if alpha >= beta:
                break
    else:
        best = 10**9
        for col in moves:
            row = drop(board, col, 2)
            if wins(board, row, col, 2):
                value = -(1_000_000 + depth)
            else:
                value = minimax(board, depth - 1, alpha, beta, True, cache)
            board[row][col] = 0
            best = min(best, value)
            beta = min(beta, best)
            if alpha >= beta:
                break

    if best <= original_alpha:
        flag = TT_UPPER
    elif best >= original_beta:
        flag = TT_LOWER
    else:
        flag = TT_EXACT
    if len(cache) >= MAX_TRANSPOSITION_ENTRIES:
        # Correctness never depends on cached entries.  Dropping the whole
        # table is simpler and safer than an eviction policy whose ordering
        # bugs could hide performance regressions in a self-contained game.
        cache.clear()
    cache[key] = (best, flag)
    return best


def choose_column(board, player, rng, depth=5, cache=None):
    # Depth 5 is the measured sweet spot for this simple heuristic: fixed-seed
    # self-play improves substantially over depth 4, while depth 6 costs several
    # seconds per game and does not improve the production score metric.  The
    # table is owned by the match loop so entries can be reused across moves but
    # never leak into another process or match.
    if cache is None:
        cache = {}
    moves = [col for col in ORDER if board[ROWS - 1][col] == 0]
    scored = []
    for col in moves:
        row = drop(board, col, player)
        if wins(board, row, col, player):
            board[row][col] = 0
            # An immediate win ends the game now, so it outranks every forced
            # win found deeper in the tree.  The search scores terminal wins
            # higher when they are closer to the root; comparing numeric values
            # here can therefore hide a one-ply win behind a three-ply win.
            return col
        value = minimax(board, depth - 1, -10**9, 10**9, player == 2, cache)
        if player == 2:
            value = -value
        board[row][col] = 0
        scored.append((value, col))
    best = max(value for value, _ in scored)
    # Keep randomness only among exactly equal best moves.  The old two-point
    # tolerance was meant to preserve variety, but this heuristic's small
    # center/window terms make one or two points a real tactical difference:
    # fixed-seed self-play fell from 140/150 X wins with exact ties to 124/150
    # when near-ties were also randomized.  Exact ties still occur often in
    # symmetric or flat positions (the empty board alone ties columns 3-5), so
    # this does not collapse the broadcast into one repeated opening.
    tied = [col for value, col in scored if value == best]
    return rng.choice(tied)


def choose_search_depth(board: list[list[int]]) -> int:
    """Use deeper search only when the endgame makes it affordable and exact."""
    empty = sum(1 for row in board for cell in row if cell == 0)
    # Early depth-6 search is both expensive and horizon-sensitive with this
    # simple window evaluation.  Late in the game the branching factor and
    # remaining plies shrink, so deeper search becomes cheap and increasingly
    # tactical instead of relying on distant heuristic leaves.  The thresholds
    # are discrete because transposition keys include depth and can coexist.
    if empty <= 10:
        return 8
    if empty <= 20:
        return 6
    return 5


def frame(board, move, status):
    lines = ["Connect Four | auto-play X vs O", f"Move {move} | {status}"]
    for row in range(ROWS - 1, -1, -1):
        cells = ["." if board[row][col] == 0 else "X" if board[row][col] == 1 else "O" for col in range(COLS)]
        lines.append("|" + "|".join(cells) + "|")
    lines.append("+-------+")
    lines.append(" 1 2 3 4 5 6 7")
    return "\n".join(lines)


def main() -> int:
    args = parse_args("Connect Four auto-play")
    rng = random.Random(args.seed)
    board = [[0] * COLS for _ in range(ROWS)]
    render(frame(board, 0, "start"))
    move = 0
    winner = 0
    search_cache = {}
    while True:
        moves = legal_moves(board)
        if not moves:
            break
        player = 1 if move % 2 == 0 else 2
        col = choose_column(
            board, player, rng, depth=choose_search_depth(board), cache=search_cache
        )
        row = drop(board, col, player)
        move += 1
        if wins(board, row, col, player):
            winner = player
            render(frame(board, move, f"WIN {('X' if player == 1 else 'O')}"))
            break
        render(frame(board, move, f"player {'X' if player == 1 else 'O'} col {col + 1}"))
        pause(args.delay)
    score = 100 if winner == 1 else 50 if winner == 0 else 0
    result = "WIN X" if winner == 1 else "DRAW" if winner == 0 else "WIN O"
    render(frame(board, move, f"RESULT: {result} score={score}"))
    record_score(args.scorelog, "connect4", score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
