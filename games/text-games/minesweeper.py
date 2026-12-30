#!/usr/bin/env python3
"""Self-playing 9x9 Minesweeper terminal game."""
from __future__ import annotations

import random

from _common import parse_args, pause, record_score, render

SIZE = 9
MINES = 10


def certain_move_from_constraints(
    constraints: list[tuple[frozenset[tuple[int, int]], int]],
) -> tuple[str, tuple[int, int]] | None:
    """Return a logically certain move, including simple subset inference.

    Single-clue rules only compare one clue with its own hidden cells.  They
    miss the common Minesweeper pattern where one constraint is a subset of
    another: when both need the same number of remaining mines, every extra
    cell in the larger constraint is certainly safe; when the difference in
    remaining mines equals the number of extra cells, every extra cell is
    certainly a mine.  Exact single-clue moves still run first so this remains
    a conservative extension of the previous policy.
    """
    for hidden, remaining in constraints:
        if remaining == 0:
            return ("reveal", sorted(hidden)[0])
        if remaining == len(hidden):
            return ("flag", sorted(hidden)[0])
    for index, (first, first_remaining) in enumerate(constraints):
        for second, second_remaining in constraints[index + 1:]:
            if first == second:
                continue
            if first < second:
                extra = second - first
                difference = second_remaining - first_remaining
            elif second < first:
                extra = first - second
                difference = first_remaining - second_remaining
            else:
                continue
            # A consistent clue pair can never have a negative mine-count
            # difference here.  Ignore such corrupt states instead of using
            # them as evidence for a destructive flag or unsafe reveal.
            if difference < 0:
                continue
            if difference == 0:
                return ("reveal", sorted(extra)[0])
            if difference == len(extra):
                return ("flag", sorted(extra)[0])
    return None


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

    def constraints(self) -> list[tuple[frozenset[tuple[int, int]], int]]:
        """Hidden-neighbour set and remaining mine count for each revealed clue."""
        constraints = []
        for cell in sorted(self.revealed):
            count = self.adjacent_mines(cell)
            hidden = frozenset(
                n for n in self.neighbors(cell)
                if n not in self.revealed and n not in self.flagged
            )
            if not hidden:
                continue
            flagged = sum(1 for n in self.neighbors(cell) if n in self.flagged)
            constraints.append((hidden, count - flagged))
        return constraints

    def deductive_step(self) -> tuple[str, tuple[int, int]] | None:
        return certain_move_from_constraints(self.constraints())

    def step(self) -> tuple[str, tuple[int, int]] | None:
        certain = self.deductive_step()
        if certain is not None:
            return certain
        hidden_all = [
            (r, c)
            for r in range(SIZE)
            for c in range(SIZE)
            if (r, c) not in self.revealed and (r, c) not in self.flagged
        ]
        if not hidden_all:
            return None
        # No certain move: compare the rough frontier risk with the background
        # risk of an unconstrained cell.  The old policy considered only
        # revealed-neighbour constraints, so even a very dangerous frontier was
        # preferred over a far cell that statistically had only the global mine
        # density.  This is not an exact conditional probability solver: local
        # ratios remain a heuristic, while the global ratio is used only for
        # cells or ties without better local evidence.
        global_risk = max(0, MINES - len(self.flagged)) / len(hidden_all)
        best_cell = None
        best_key = None
        for cell in hidden_all:
            risk = global_risk
            constrained = False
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
                constrained = True
            # At equal estimated risk prefer a constrained cell: its local clue
            # is more specific than the global average.  The final coordinate
            # keeps repeated runs deterministic instead of depending on scan state.
            key = (risk, not constrained, cell)
            if best_key is None or key < best_key:
                best_key = key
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
