#!/usr/bin/env python3
"""Self-playing 9x9 Minesweeper terminal game."""
from __future__ import annotations

import math
import random
from fractions import Fraction
from functools import lru_cache

from _common import parse_args, pause, record_score, render

SIZE = 9
MINES = 10
START_CELL = (SIZE // 2, SIZE // 2)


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


# Exact inference is deliberately bounded.  A 1k propagation budget preserved
# the benchmarked natural outcomes while keeping a pathological large frontier
# from monopolising the broadcast command process; harder positions fall back
# to the cheap heuristic below.
MAX_EXACT_SEARCH_NODES = 1000


class _ComponentLimit(Exception):
    pass


def _constraint_components(
    constraints: list[tuple[frozenset[tuple[int, int]], int]],
) -> list[tuple[list[tuple[int, int]], list[tuple[frozenset[tuple[int, int]], int]]]]:
    """Split constraints into independent components that share variables.

    Minesweeper constraints interact only when their hidden-cell sets overlap.
    Independent components can be enumerated separately and recombined with
    combinatorial weights, which avoids enumerating the whole frontier as one
    exponential CSP.
    """
    variables = set().union(*(set(cells) for cells, _ in constraints)) if constraints else set()
    adjacent = {cell: set() for cell in variables}
    for cells, _ in constraints:
        for first in cells:
            adjacent[first].update(cell for cell in cells if cell != first)
    seen = set()
    components = []
    for start in sorted(variables):
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        component_vars = set()
        while stack:
            cell = stack.pop()
            component_vars.add(cell)
            for neighbor in adjacent[cell]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    stack.append(neighbor)
        component_constraints = [
            (cells, needed) for cells, needed in constraints if set(cells) & component_vars
        ]
        components.append((sorted(component_vars), component_constraints))
    return components


def _enumerate_component(
    cells: list[tuple[int, int]],
    constraints: list[tuple[frozenset[tuple[int, int]], int]],
    node_limit: int = MAX_EXACT_SEARCH_NODES,
) -> tuple[tuple[int, ...], tuple[tuple[int, ...], ...]] | None:
    """Count satisfying assignments for one independent constraint component.

    The return value is ``(totals, per_variable)``: ``totals[k]`` is the number
    of assignments containing exactly ``k`` mines, and ``per_variable[i][k]``
    is the number of those assignments in which variable ``i`` is a mine.  The
    counts are grouped by total mines because background cells outside the
    frontier constrain the global mine total and must be weighted later.

    The CSP solver is propagation-first rather than a plain powerset search:
    a constraint with no remaining mines forces all its unassigned cells safe,
    and one whose remaining mine count equals its unassigned-cell count forces
    them all to be mines.  Only after that closure does it branch on the most
    constrained remaining variable.  Memoizing propagated assignments avoids
    recomputing reconvergent states, while ``node_limit`` keeps worst-case
    positions bounded.
    """
    index = {cell: position for position, cell in enumerate(cells)}
    variable_count = len(cells)
    constraint_data = []
    for constraint_cells, needed in constraints:
        mask = 0
        for cell in constraint_cells:
            if cell in index:
                mask |= 1 << index[cell]
        if mask:
            constraint_data.append((mask, needed))
    degree = [
        sum((mask >> position) & 1 for mask, _ in constraint_data)
        for position in range(variable_count)
    ]
    full_mask = (1 << variable_count) - 1
    nodes = 0

    @lru_cache(maxsize=None)
    def search(assigned: int, mines: int):
        nonlocal nodes
        nodes += 1
        if nodes > node_limit:
            raise _ComponentLimit()
        while True:
            changed = False
            for constraint_mask, needed in constraint_data:
                mine_count = (constraint_mask & mines).bit_count()
                unassigned = constraint_mask & ~assigned
                remaining = needed - mine_count
                if remaining < 0 or remaining > unassigned.bit_count():
                    return None
                if unassigned:
                    if remaining == 0:
                        assigned |= unassigned
                        changed = True
                    elif remaining == unassigned.bit_count():
                        assigned |= unassigned
                        mines |= unassigned
                        changed = True
            if not changed:
                break
        if assigned == full_mask:
            total_mines = mines.bit_count()
            totals = [0] * (variable_count + 1)
            totals[total_mines] = 1
            per_variable = [[0] * (variable_count + 1) for _ in range(variable_count)]
            for position in range(variable_count):
                if (mines >> position) & 1:
                    per_variable[position][total_mines] = 1
            return tuple(totals), tuple(tuple(row) for row in per_variable)

        branch_variable = max(
            (
                position
                for position in range(variable_count)
                if not (assigned >> position) & 1
            ),
            key=lambda position: (degree[position], -position),
            default=None,
        )
        if branch_variable is None:
            return None
        bit = 1 << branch_variable
        mine_branch = search(assigned | bit, mines | bit)
        safe_branch = search(assigned | bit, mines)
        if mine_branch is None:
            return safe_branch
        if safe_branch is None:
            return mine_branch
        mine_totals, mine_per_variable = mine_branch
        safe_totals, safe_per_variable = safe_branch
        totals = tuple(
            mine_count + safe_count
            for mine_count, safe_count in zip(mine_totals, safe_totals)
        )
        per_variable = tuple(
            tuple(
                mine_count + safe_count
                for mine_count, safe_count in zip(mine_row, safe_row)
            )
            for mine_row, safe_row in zip(mine_per_variable, safe_per_variable)
        )
        return totals, per_variable

    try:
        result = search(0, 0)
    except _ComponentLimit:
        result = None
    return result


def _convolve_distributions(
    first: dict[int, int], second: dict[int, int]
) -> dict[int, int]:
    combined = {}
    for first_mines, first_count in first.items():
        for second_mines, second_count in second.items():
            key = first_mines + second_mines
            combined[key] = combined.get(key, 0) + first_count * second_count
    return combined


def _background_arrangements(background_count: int, mines: int) -> int:
    """Ways to place ``mines`` in background cells, or zero when impossible."""
    return math.comb(background_count, mines) if 0 <= mines <= background_count else 0


def exact_probabilities(board: "Board") -> dict[tuple[int, int], Fraction] | None:
    """Return exact conditional mine probabilities for every hidden cell.

    Every frontier assignment consistent with the clues is weighted by the
    number of ways the remaining mines can occupy unconstrained background
    cells.  This weighting is essential: a frontier assignment using more
    mines leaves fewer mines for the background and is therefore not always
    as likely as one using fewer mines.  Components are independent only
    conditional on their mine-count totals, so their distributions are
    convolved before either frontier or background marginals are computed.

    The marginals are ``Fraction`` values rather than floats.  Certainty is a
    discrete exact-inference result, and small nonzero probabilities can be
    below any fixed floating-point epsilon (for example one arrangement out of
    ``comb(80, 10)``), so the policy must compare them with exact zero/one
    instead of an approximate threshold.

    If the bounded CSP search cannot complete, the result is ``None`` and the
    caller falls back to the older local heuristic.
    """
    constraints = board.constraints()
    hidden_all = {
        (row, col)
        for row in range(SIZE)
        for col in range(SIZE)
        if (row, col) not in board.revealed and (row, col) not in board.flagged
    }
    if not hidden_all:
        return {}
    if not constraints:
        probability = Fraction(max(0, MINES - len(board.flagged)), len(hidden_all))
        return {cell: probability for cell in hidden_all}

    component_data = []
    frontier = set()
    for component_cells, component_constraints in _constraint_components(constraints):
        result = _enumerate_component(component_cells, component_constraints)
        if result is None or not any(result[0]):
            return None
        totals, per_variable = result
        component_data.append((component_cells, totals, per_variable))
        frontier.update(component_cells)

    background = sorted(hidden_all - frontier)
    background_count = len(background)
    remaining_mines = max(0, MINES - len(board.flagged))
    distributions = [
        {mine_count: count for mine_count, count in enumerate(totals) if count}
        for _, totals, _ in component_data
    ]
    total_distribution = {0: 1}
    for distribution in distributions:
        total_distribution = _convolve_distributions(total_distribution, distribution)

    denominator = 0
    background_weights = {}
    for frontier_mines, count in total_distribution.items():
        background_mines = remaining_mines - frontier_mines
        weight = _background_arrangements(background_count, background_mines)
        background_weights[frontier_mines] = weight
        denominator += count * weight
    if denominator <= 0:
        return None

    probabilities = {}
    for component_index, (component_cells, _totals, per_variable) in enumerate(component_data):
        other_distribution = {0: 1}
        for other_index, distribution in enumerate(distributions):
            if other_index != component_index:
                other_distribution = _convolve_distributions(other_distribution, distribution)
        for position, cell in enumerate(component_cells):
            numerator = 0
            for mine_count, assignments in enumerate(per_variable[position]):
                if not assignments:
                    continue
                for other_mines, other_count in other_distribution.items():
                    background_mines = remaining_mines - mine_count - other_mines
                    weight = _background_arrangements(background_count, background_mines)
                    numerator += assignments * other_count * weight
            probabilities[cell] = Fraction(numerator, denominator)

    if background:
        background_numerator = 0
        for frontier_mines, count in total_distribution.items():
            background_mines = remaining_mines - frontier_mines
            if 0 <= background_mines <= background_count:
                background_numerator += (
                    background_mines * count * background_weights[frontier_mines]
                )
        background_probability = Fraction(background_numerator, denominator * background_count)
        for cell in background:
            probabilities[cell] = background_probability
    return probabilities


class Board:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.mines: set[tuple[int, int]] = set()
        self.revealed: set[tuple[int, int]] = set()
        self.flagged: set[tuple[int, int]] = set()
        self.hit = False
        # The auto-player always opens at the fixed center.  Modern
        # Minesweeper implementations commonly make that first click a zero
        # opening, not merely non-fatal: without it, a lone center number
        # leaves almost every background cell equally likely and the second
        # move is a mostly information-free coin flip.  Excluding the center
        # neighbourhood preserves the same 9x9/10 rules after the opening
        # while ensuring that every broadcast match starts with usable clues.
        opening_safe = {START_CELL} | set(self.neighbors(START_CELL))
        candidates = [
            (r, c)
            for r in range(SIZE)
            for c in range(SIZE)
            if (r, c) not in opening_safe
        ]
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

    def _heuristic_guess(self, hidden_all: list[tuple[int, int]]) -> tuple[int, int]:
        """Fallback guess used only when exact enumeration exceeds its bound."""
        # Compare the rough frontier risk with the background risk of an
        # unconstrained cell.  Local ratios remain a heuristic, while the
        # global ratio is used only for cells or ties without better local
        # evidence.  Keeping this path preserves deterministic behaviour on
        # pathological large frontiers without weakening the exact solver's
        # runtime bound.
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
        return best_cell

    def step(self) -> tuple[str, tuple[int, int]] | None:
        certain = self.deductive_step()
        if certain is not None and certain[0] == "reveal":
            return certain
        hidden_all = [
            (r, c)
            for r in range(SIZE)
            for c in range(SIZE)
            if (r, c) not in self.revealed and (r, c) not in self.flagged
        ]
        if not hidden_all:
            return None
        probabilities = exact_probabilities(self)
        if probabilities is not None:
            # Exact inference can prove certainties that the cheaper subset
            # deduction cannot.  Proved-safe cells are still revealed first.
            # Proved mines are not flagged while any uncertain cell remains:
            # flags are only bookkeeping for the solver, the exact marginals
            # already account for those mines in every consistent assignment,
            # and each flag costs two points without revealing a safe cell.
            # If exact inference is unavailable, any cheap certain flag is
            # still used before heuristic guessing.  We intentionally do not
            # maintain a shadow mine set for the rare fallback path: that would
            # duplicate flag state and make the visible board diverge from the
            # solver's internal memory.
            zero_cells = sorted(
                cell for cell, probability in probabilities.items()
                if probability == 0
            )
            if zero_cells:
                return ("reveal", zero_cells[0])
            uncertain = [
                (probability, cell)
                for cell, probability in probabilities.items()
                if probability < 1
            ]
            if uncertain:
                _probability, best_cell = min(
                    uncertain, key=lambda item: (item[0], item[1])
                )
                return ("reveal", best_cell)
            one_cells = sorted(
                cell for cell, probability in probabilities.items()
                if probability == 1
            )
            if one_cells:
                return ("flag", one_cells[0])
        if certain is not None:
            return certain
        return ("reveal", self._heuristic_guess(hidden_all))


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
    board.reveal(START_CELL)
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
