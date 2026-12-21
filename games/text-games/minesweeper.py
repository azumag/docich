#!/usr/bin/env python3
"""Self-playing 9x9 Minesweeper terminal game."""
from __future__ import annotations

import random

from _common import parse_args, pause, record_score, render

SIZE = 9
MINES = 10


class Board:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.mines: set[tuple[int, int]] = set()
        self.revealed: set[tuple[int, int]] = set()
        self.flagged: set[tuple[int, int]] = set()
        self.hit = False
        start = (SIZE // 2, SIZE // 2)
        candidates = [(r, c) for r in range(SIZE) for c in range(SIZE) if (r, c) != start]
        self.mines = set(self.rng.sample(candidates, MINES))

    def neighbors(self, cell: tuple[int, int]) -> list[tuple[int, int]]:
        row, col = cell
        return [
            (nr, nc)
            for nr in range(max(0, row - 1), min(SIZE, row + 2))
            for nc in range(max(0, col - 1), min(SIZE, col + 2))
            if (nr, nc) != cell
        ]

    def adjacent_mines(self, cell: tuple[int, int]) -> int:
        return sum(1 for n in self.neighbors(cell) if n in self.mines)

    def reveal(self, cell: tuple[int, int]) -> None:
        if cell in self.revealed or cell in self.flagged:
            return
        if cell in self.mines:
            self.hit = True
            return
        stack = [cell]
        while stack:
            current = stack.pop()
            if current in self.revealed or current in self.mines:
                continue
            self.revealed.add(current)
            if self.adjacent_mines(current) == 0:
                for nxt in self.neighbors(current):
                    if nxt not in self.revealed and nxt not in self.mines:
                        stack.append(nxt)

    def won(self) -> bool:
        return len(self.revealed) == SIZE * SIZE - MINES

    def step(self) -> tuple[str, tuple[int, int]] | None:
        # Single-point deductions first.
        for cell in sorted(self.revealed):
            count = self.adjacent_mines(cell)
            hidden = [
                n for n in self.neighbors(cell)
                if n not in self.revealed and n not in self.flagged
            ]
            flagged = [n for n in self.neighbors(cell) if n in self.flagged]
            if not hidden:
                continue
            if count == len(flagged):
                return ("reveal", hidden[0])
            if count - len(flagged) == len(hidden):
                return ("flag", hidden[0])
        hidden_all = [
            (r, c)
            for r in range(SIZE)
            for c in range(SIZE)
            if (r, c) not in self.revealed and (r, c) not in self.flagged
        ]
        if not hidden_all:
            return None
        # No certain move: reveal the frontier cell with the lowest estimated risk.
        best_cell = None
        best_risk = 2.0
        for cell in hidden_all:
            risk = 1.0
            for neighbor in self.neighbors(cell):
                if neighbor not in self.revealed:
                    continue
                count = self.adjacent_mines(neighbor)
                hidden = [
                    n for n in self.neighbors(neighbor)
                    if n not in self.revealed and n not in self.flagged
                ]
                if not hidden:
                    continue
                flagged = [n for n in self.neighbors(neighbor) if n in self.flagged]
                remaining = max(0, count - len(flagged))
                risk = min(risk, remaining / len(hidden))
            if risk < best_risk:
                best_risk = risk
                best_cell = cell
        if best_cell is None:
            best_cell = self.rng.choice(hidden_all)
        return ("reveal", best_cell)


def frame(board: Board, action: str) -> str:
    lines = [
        "Minesweeper 9x9 | auto-play",
        "    " + " ".join(chr(ord("A") + c) for c in range(SIZE)),
    ]
    for row in range(SIZE):
        cells = []
        for col in range(SIZE):
            cell = (row, col)
            if board.hit and cell in board.mines:
                cells.append("*")
            elif cell in board.revealed:
                count = board.adjacent_mines(cell)
                cells.append("." if count == 0 else str(count))
            elif cell in board.flagged:
                cells.append("F")
            else:
                cells.append("#")
        lines.append(f"{row + 1:>2}  " + " ".join(cells))
    lines.append(action)
    return "\n".join(lines)


def main() -> int:
    args = parse_args("Minesweeper auto-play")
    board = Board(args.seed)
    actions = 0
    render(frame(board, "START"))
    board.reveal((SIZE // 2, SIZE // 2))
    while not board.hit and not board.won() and actions < 160:
        step = board.step()
        if step is None:
            break
        kind, cell = step
        if kind == "flag":
            board.flagged.add(cell)
            label = f"FLAG {chr(ord('A') + cell[1])}{cell[0] + 1}"
        else:
            board.reveal(cell)
            label = f"REVEAL {chr(ord('A') + cell[1])}{cell[0] + 1}"
        actions += 1
        render(frame(board, label))
        pause(args.delay)
    result = "WIN" if board.won() else "LOSS" if board.hit else "END"
    score = max(0, len(board.revealed) * 10 + (500 if board.won() else 0) - actions * 2)
    render(frame(board, f"RESULT: {result} score={score}"))
    record_score(args.scorelog, "minesweeper", score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
