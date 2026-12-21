#!/usr/bin/env python3
"""Self-playing Connect Four terminal game (7x6, alpha-beta search)."""
from __future__ import annotations

import random

from _common import parse_args, pause, record_score, render

ROWS = 6
COLS = 7
ORDER = [3, 2, 4, 1, 5, 0, 6]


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
    weights = {0: 0, 1: 1, 2: 10, 3: 100}
    windows = []
    for row in range(ROWS):
        for col in range(COLS - 3):
            windows.append([board[row][col + i] for i in range(4)])
    for col in range(COLS):
        for row in range(ROWS - 3):
            windows.append([board[row + i][col] for i in range(4)])
    for row in range(ROWS - 3):
        for col in range(COLS - 3):
            windows.append([board[row + i][col + i] for i in range(4)])
            windows.append([board[row + 3 - i][col + i] for i in range(4)])
    for window in windows:
        if window.count(1) and window.count(2):
            continue
        if window.count(1):
            score += weights[window.count(1)]
        elif window.count(2):
            score -= weights[window.count(2)]
    center = [board[row][3] for row in range(ROWS)]
    score += center.count(1) * 3 - center.count(2) * 3
    return score


def minimax(board, depth, alpha, beta, maximizing):
    moves = [col for col in ORDER if board[ROWS - 1][col] == 0]
    if not moves:
        return 0
    if depth <= 0:
        return evaluate(board)
    if maximizing:
        best = -10**9
        for col in moves:
            row = drop(board, col, 1)
            if wins(board, row, col, 1):
                value = 1_000_000 + depth
            else:
                value = minimax(board, depth - 1, alpha, beta, False)
            board[row][col] = 0
            best = max(best, value)
            alpha = max(alpha, best)
            if alpha >= beta:
                break
        return best
    best = 10**9
    for col in moves:
        row = drop(board, col, 2)
        if wins(board, row, col, 2):
            value = -(1_000_000 + depth)
        else:
            value = minimax(board, depth - 1, alpha, beta, True)
        board[row][col] = 0
        best = min(best, value)
        beta = min(beta, best)
        if alpha >= beta:
            break
    return best


def choose_column(board, player, rng, depth=4):
    moves = [col for col in ORDER if board[ROWS - 1][col] == 0]
    scored = []
    for col in moves:
        row = drop(board, col, player)
        if wins(board, row, col, player):
            value = 1_000_000
        else:
            value = minimax(board, depth - 1, -10**9, 10**9, player == 2)
            if player == 2:
                value = -value
        board[row][col] = 0
        scored.append((value, col))
    best = max(value for value, _ in scored)
    tied = [col for value, col in scored if value >= best - 2]
    return rng.choice(tied)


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
    while True:
        moves = legal_moves(board)
        if not moves:
            break
        player = 1 if move % 2 == 0 else 2
        col = choose_column(board, player, rng)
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
