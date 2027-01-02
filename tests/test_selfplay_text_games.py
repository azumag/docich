"""Self-contained auto-play text games and their shared match-loop wrapper."""
import itertools
from fractions import Fraction
import json
import math
import os
import random
import re
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "games" / "text-games"))
import connect4  # noqa: E402
import sokoban  # noqa: E402
import twenty48  # noqa: E402
from minesweeper import (  # noqa: E402
    MINES,
    SIZE,
    START_CELL,
    Board,
    _enumerate_component,
    certain_move_from_constraints,
    exact_probabilities,
)

GAMES = ("twenty48", "minesweeper", "sokoban", "connect4")
SCRIPTS = {}
WRAPPER = ROOT / "games" / "cli-wrappers" / "selfplay_docich.sh"


def test_twenty48_snake_orientations_cover_every_corner():
    assert len(twenty48.SNAKE_ORIENTATIONS) == 8
    ranks = {
        rank
        for orientation in twenty48.SNAKE_ORIENTATIONS
        for row in orientation
        for rank in row
    }
    assert sorted(ranks) == list(range(16))
    assert all(
        any(orientation[row][col] == 15 for orientation in twenty48.SNAKE_ORIENTATIONS)
        for row, col in ((0, 0), (0, 3), (3, 0), (3, 3))
    )


def test_twenty48_heuristic_matches_nested_reference():
    # Keep the straightforward two-dimensional calculation as the executable
    # specification.  The production heuristic is deliberately flattened for
    # speed, and this test catches coordinate-order mistakes that the semantic
    # snake-order tests below cannot distinguish.
    def reference(board):
        empty = sum(1 for row in board for value in row if value == 0)
        smoothness = 0.0
        merges = 0
        logs = [[math.log2(value) if value else 0.0 for value in row] for row in board]
        for row in range(4):
            for col in range(4):
                if not board[row][col]:
                    continue
                for dr, dc in ((1, 0), (0, 1)):
                    nr, nc = row + dr, col + dc
                    if nr < 4 and nc < 4 and board[nr][nc]:
                        smoothness -= abs(logs[row][col] - logs[nr][nc])
                        if board[row][col] == board[nr][nc]:
                            merges += 1
        snake = 0.0
        for orientation in twenty48.SNAKE_ORIENTATIONS:
            value = 0.0
            for row in range(4):
                for col in range(4):
                    if board[row][col]:
                        value += logs[row][col] * twenty48.SNAKE_WEIGHTS[orientation[row][col]]
            snake = max(snake, value)
        return (
            empty * 3.0 + smoothness * 0.5 + snake * twenty48.SNAKE_WEIGHT_SCALE
            + merges * twenty48.MERGE_WEIGHT
        )

    boards = [
        [[0] * 4 for _ in range(4)],
        [
            [1024, 512, 256, 128],
            [8, 16, 32, 64],
            [4, 2, 0, 0],
            [0, 0, 0, 0],
        ],
        [
            [2, 0, 4, 8],
            [0, 16, 0, 32],
            [64, 0, 128, 0],
            [256, 512, 1024, 2],
        ],
        [
            [2, 2, 0, 0],
            [4, 0, 0, 0],
            [4, 0, 0, 0],
            [0, 0, 0, 0],
        ],
    ]
    for board in boards:
        assert twenty48.heuristic(board) == reference(board)


def test_twenty48_heuristic_prefers_snake_merge_order():
    ordered = [
        [1024, 512, 256, 128],
        [8, 16, 32, 64],
        [4, 2, 0, 0],
        [0, 0, 0, 0],
    ]
    disordered = [
        [64, 128, 256, 512],
        [8, 16, 32, 1024],
        [4, 2, 0, 0],
        [0, 0, 0, 0],
    ]
    assert twenty48.heuristic(ordered) > twenty48.heuristic(disordered) + 100


def test_twenty48_heuristic_accepts_any_corner_orientation():
    ordered = [
        [1024, 512, 256, 128],
        [8, 16, 32, 64],
        [4, 2, 0, 0],
        [0, 0, 0, 0],
    ]
    rotated = [list(reversed(row)) for row in reversed(ordered)]
    assert twenty48.heuristic(rotated) == pytest.approx(twenty48.heuristic(ordered))


def test_twenty48_bitboard_moves_match_the_rendered_board_reference():
    rng = random.Random(2048)
    tiles = (0, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)
    for _ in range(100):
        board = [[rng.choice(tiles) for _col in range(4)] for _row in range(4)]
        encoded = twenty48._encode_board(board)
        assert encoded.bit_length() <= 64
        for direction in twenty48.DIRECTIONS:
            reference, reference_gained, reference_changed = twenty48.move(board, direction)
            moved, gained, changed = twenty48._move_bits(encoded, direction)
            assert (gained, changed) == (reference_gained, reference_changed)
            assert moved == twenty48._encode_board(reference)


def test_twenty48_terminal_move_does_not_enter_spawn_search(monkeypatch):
    board = [
        [1024, 1024, 0, 0],
        [0, 0, 0, 0],
        [0, 0, 0, 0],
        [0, 0, 0, 0],
    ]
    chance_boards = []

    def fake_chance(board, depth):
        chance_boards.append(board)
        return 0.0

    monkeypatch.setattr(twenty48, "_chance_value", fake_chance)
    assert twenty48.choose_move(board, random.Random(0)) == "left"
    # Up is unchanged, left/right already end the match, and down is the only
    # valid non-terminal move that still needs a random-spawn reply.
    assert len(chance_boards) == 1


def test_twenty48_endgame_depth_is_uniform_across_candidate_moves(monkeypatch):
    captured_depths = []

    def fake_move(board, direction):
        return 1, 0, True

    def fake_chance(board, depth):
        captured_depths.append(depth)
        return 0.0

    monkeypatch.setattr(twenty48, "_move_bits", fake_move)
    monkeypatch.setattr(twenty48, "_chance_value", fake_chance)

    open_board = [[0] * 4 for _ in range(4)]
    twenty48.choose_move(open_board, random.Random(0))
    assert captured_depths == [0, 0, 0, 0]

    captured_depths.clear()
    endgame_board = [[0] * 4 for _ in range(4)]
    for index in range(11):
        endgame_board[index // 4][index % 4] = 2
    twenty48.choose_move(endgame_board, random.Random(0))
    assert captured_depths == [1, 1, 1, 1]


def test_twenty48_heuristic_cache_reuses_exact_board_key():
    board = [
        [2, 0, 4, 8],
        [0, 16, 0, 32],
        [64, 0, 128, 0],
        [256, 512, 1024, 2],
    ]
    twenty48._HEURISTIC_CACHE.clear()
    try:
        first = twenty48.heuristic(board)
        entries_after_first = len(twenty48._HEURISTIC_CACHE)
        # A fresh list with the same 16 values is the same pure heuristic input.
        # Exact reuse must not append another entry for that board identity.
        identical = [list(row) for row in board]
        assert twenty48.heuristic(identical) == first
        assert len(twenty48._HEURISTIC_CACHE) == entries_after_first
    finally:
        twenty48._HEURISTIC_CACHE.clear()


def test_sokoban_curated_levels_are_solvable_and_broadcast_sized():
    lengths = []
    for lines in sokoban.LEVELS:
        walls, goals, boxes, player = sokoban.parse_level(lines)
        path = sokoban.solve(walls, goals, boxes, player)
        assert path is not None
        lengths.append(len(path))

        max_row = len(lines)
        max_col = max(len(line) for line in lines)
        queue = [player]
        reachable = {player}
        for current in queue:
            row, col = current
            assert 0 <= row < max_row and 0 <= col < max_col
            for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nxt = (row + dr, col + dc)
                if (
                    -1 <= nxt[0] <= max_row
                    and -1 <= nxt[1] <= max_col
                    and nxt not in walls
                    and nxt not in reachable
                ):
                    reachable.add(nxt)
                    queue.append(nxt)
    assert min(lengths) >= 20
    assert max(lengths) <= 120


def test_sokoban_solver_weights_pushes_like_match_score():
    # Microban 11 has a shortest-step solution that spends two avoidable
    # pushes.  Because a push is also a step, its total marginal score cost
    # is three times a walking step (3+6 versus 3), so the solver must prefer
    # the higher-scoring route that reaches goals in the same number of steps
    # with only 16 pushes.
    lines = sokoban.LEVELS[5]
    walls, goals, boxes, player = sokoban.parse_level(lines)
    path = sokoban.solve(walls, goals, boxes, player)
    assert path is not None
    directions = {label: (dr, dc) for dr, dc, label in sokoban.DIRECTIONS}
    pushes = 0
    for move in path:
        dr, dc = directions[move]
        nxt = (player[0] + dr, player[1] + dc)
        if nxt in boxes:
            beyond = (nxt[0] + dr, nxt[1] + dc)
            boxes = frozenset((boxes - {nxt}) | {beyond})
            pushes += 1
        player = nxt
    assert boxes <= goals
    assert pushes <= 16
    assert 1500 - len(path) * 3 - pushes * 6 >= 1170


def test_minesweeper_opening_is_zero_for_fixed_center_start():
    for seed in range(100):
        board = Board(seed)
        opening_safe = {START_CELL} | set(board.neighbors(START_CELL))
        assert len(board.mines) == MINES
        assert not board.mines & opening_safe
        board.reveal(START_CELL)
        # A zero opening exposes the center and all eight neighbours even
        # before any larger blank-region cascade reaches further cells.
        assert len(board.revealed) >= 9
        assert not board.hit


def test_minesweeper_subset_inference_reveals_zero_difference_extra_cell():
    constraints = [
        (frozenset({(0, 0), (0, 1)}), 1),
        (frozenset({(0, 0), (0, 1), (0, 2)}), 1),
    ]
    assert certain_move_from_constraints(constraints) == ("reveal", (0, 2))


def test_minesweeper_subset_inference_flags_full_difference_extra_cell():
    constraints = [
        (frozenset({(0, 0), (0, 1)}), 1),
        (frozenset({(0, 0), (0, 1), (0, 2)}), 2),
    ]
    assert certain_move_from_constraints(constraints) == ("flag", (0, 2))


def test_minesweeper_component_enumeration_groups_counts_by_total_mines():
    cells = [(0, 0), (0, 1), (0, 2)]
    constraints = [
        (frozenset({(0, 0), (0, 1)}), 1),
        (frozenset({(0, 1), (0, 2)}), 1),
    ]
    result = _enumerate_component(cells, constraints)
    assert result is not None
    totals, per_variable = result
    # Solutions are [mine, safe, mine] (2 total) and
    # [safe, mine, safe] (1 total).  Grouping by total preserves the weights
    # needed for unconstrained background cells.
    assert totals == (0, 1, 1, 0)
    assert per_variable[0] == (0, 0, 1, 0)
    assert per_variable[1] == (0, 1, 0, 0)
    assert per_variable[2] == (0, 0, 1, 0)


def _hidden_minesweeper_board(constraints):
    hidden = {(0, col) for col in range(9)} | {(1, col) for col in range(3)}
    board = Board(0)
    board.revealed = {
        (row, col)
        for row in range(SIZE)
        for col in range(SIZE)
    } - hidden
    board.flagged = set()
    board.hit = False
    board.constraints = lambda: constraints
    return board, hidden


def test_minesweeper_exact_probabilities_match_bruteforce_with_background_weights():
    constraints = [
        (frozenset({(0, 0), (0, 1)}), 1),
        (frozenset({(0, 1), (0, 2)}), 1),
        (frozenset({(0, 4), (0, 5), (0, 6)}), 2),
    ]
    board, hidden = _hidden_minesweeper_board(constraints)
    probabilities = exact_probabilities(board)
    assert probabilities is not None
    counts = {cell: 0 for cell in hidden}
    total = 0
    for mine_cells in itertools.combinations(sorted(hidden), MINES):
        mine_set = set(mine_cells)
        if all(
            sum(cell in mine_set for cell in cells) == needed
            for cells, needed in constraints
        ):
            total += 1
            for cell in mine_set:
                counts[cell] += 1
    assert total > 0
    for cell in hidden:
        assert isinstance(probabilities[cell], Fraction)
        assert probabilities[cell] == pytest.approx(counts[cell] / total)


def test_minesweeper_exact_probability_rejects_inconsistent_constraints():
    cell = (0, 0)
    constraints = [(frozenset({cell}), 1), (frozenset({cell}), 0)]
    board, _hidden = _hidden_minesweeper_board(constraints)
    assert exact_probabilities(board) is None


def test_minesweeper_component_enumeration_is_bounded():
    cells = [(0, col) for col in range(8)]
    constraints = [(frozenset(cells), 4)]
    assert _enumerate_component(cells, constraints, node_limit=1) is None


def test_minesweeper_exact_solver_defers_unneeded_flags():
    mine = (0, 0)
    board, _hidden = _hidden_minesweeper_board([(frozenset({mine}), 1)])
    action = board.step()
    assert action is not None
    assert action[0] == "reveal"
    assert action[1] != mine


def test_minesweeper_exact_failure_restores_certain_flag_bookkeeping():
    mine = (0, 0)
    constraints = [(frozenset({mine}), 1), (frozenset({mine}), 0)]
    board, _hidden = _hidden_minesweeper_board(constraints)
    assert board.step() == ("flag", mine)


def test_connect4_choose_immediate_win_and_block():
    board = [[0] * connect4.COLS for _ in range(connect4.ROWS)]
    for col in (0, 1, 2):
        connect4.drop(board, col, 1)
    assert connect4.choose_column(board, 1, random.Random(0)) == 3
    assert connect4.choose_column(board, 2, random.Random(0)) == 3


def test_connect4_near_tie_does_not_randomize_below_best(monkeypatch):
    board = [[0] * connect4.COLS for _ in range(connect4.ROWS)]

    def fake_minimax(board, *_args):
        played = next(col for col in range(connect4.COLS) if board[0][col])
        return {2: 10, 3: 9}.get(played, 0)

    monkeypatch.setattr(connect4, "minimax", fake_minimax)
    # Column 2 (index 2) is only one heuristic point better than column 3.
    # Randomization may choose among exact equals, but must not spend a real
    # move on a merely close inferior line.
    for seed in range(20):
        assert connect4.choose_column(board, 1, random.Random(seed), depth=5, cache={}) == 2


def test_connect4_immediate_win_outranks_deeper_forced_win(monkeypatch):
    board = [[0] * connect4.COLS for _ in range(connect4.ROWS)]
    for col in (0, 1, 2):
        connect4.drop(board, col, 1)
    # A forced win deeper in the tree is scored above the old fixed immediate-
    # win value at endgame depths.  The exact number is not important: the
    # contract is that ending the game now always outranks a later forced win.
    monkeypatch.setattr(connect4, "minimax", lambda *args: 1_000_006)
    assert connect4.choose_column(board, 1, random.Random(0), depth=6) == 3


def test_connect4_transposition_cache_preserves_depth4_line():
    board = [[0] * connect4.COLS for _ in range(connect4.ROWS)]
    rng = random.Random(0)
    cache = {}
    columns = []
    for move in range(12):
        player = 1 if move % 2 == 0 else 2
        col = connect4.choose_column(board, player, rng, depth=4, cache=cache)
        connect4.drop(board, col, player)
        columns.append(col)
    # This fixed opening line is the depth-4 behaviour with a fresh cache at
    # every move.  It is a regression oracle for the exact/bound
    # transposition-table logic: a bound reused as an exact value changes even
    # these early moves.  The line changed intentionally when near-tie random
    # selection was narrowed to exact ties.
    assert columns == [3, 5, 2, 1, 3, 2, 3, 3, 2, 4, 4, 4]


def test_connect4_endgame_depth_thresholds():
    def board_with_empty(count):
        cells = [1] * (connect4.ROWS * connect4.COLS)
        for index in range(count):
            cells[index] = 0
        return [
            cells[row * connect4.COLS:(row + 1) * connect4.COLS]
            for row in range(connect4.ROWS)
        ]
    assert connect4.choose_search_depth(board_with_empty(21)) == 5
    assert connect4.choose_search_depth(board_with_empty(20)) == 6
    assert connect4.choose_search_depth(board_with_empty(11)) == 6
    assert connect4.choose_search_depth(board_with_empty(10)) == 8


@pytest.mark.parametrize("game", GAMES)
def test_game_script_plays_one_match_and_records_score(tmp_path, game):
    scorelog = tmp_path / "scores" / f"{game}.jsonl"
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "games" / "text-games" / SCRIPTS.get(game, f"{game}.py")),
            "--auto", "--delay", "0", "--seed", "1", "--scorelog", str(scorelog),
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "RESULT:" in result.stdout
    if game == "twenty48":
        move_counts = [int(value) for value in re.findall(r"Moves:\s*(\d+)", result.stdout)]
        # Seed 1 survives the old 150-move cut-off.  The regression contract is
        # not the exact move count but that the finite-horizon artifact is gone.
        assert move_counts and move_counts[-1] > 150
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["game"] == game
    assert type(rows[0]["score"]) is int and rows[0]["score"] >= 0
    assert rows[0]["source"] == "wrapper"


@pytest.mark.parametrize("game", GAMES)
def test_wrapper_caps_matches_and_uses_state_dir_scorelog(tmp_path, game):
    state_dir = tmp_path / "run"
    env = os.environ.copy()
    env.update({
        "DOCICH_STATE_DIR": str(state_dir),
        "DOCICH_SELFPLAY_DELAY": "0",
        "DOCICH_SELFPLAY_RESTART_DELAY": "0",
        "DOCICH_SELFPLAY_MAX_MATCHES": "2",
    })
    # twenty48 uses a deeper endgame search and therefore has a legitimate
    # double-digit CPU cost for two complete matches.  Keep the hang guard
    # bounded without making ordinary CI variance look like a deadlock.
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER), game],
        env=env, capture_output=True, text=True,
        timeout=60 if game == "twenty48" else 30,
    )
    assert result.returncode == 0, result.stderr
    assert "Another game?" in result.stdout
    assert result.stdout.rstrip().endswith("Another game?")
    scorelog = state_dir / "scores" / f"{game}.jsonl"
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert all(row["game"] == game for row in rows)


def test_wrapper_rejects_unknown_game_and_invalid_limit(tmp_path):
    env = os.environ.copy()
    env["DOCICH_STATE_DIR"] = str(tmp_path / "run")
    unknown = subprocess.run(
        ["/bin/sh", str(WRAPPER), "not-a-game"],
        env=env, capture_output=True, text=True, timeout=5,
    )
    assert unknown.returncode == 2
    env["DOCICH_SELFPLAY_MAX_MATCHES"] = "0"
    invalid = subprocess.run(
        ["/bin/sh", str(WRAPPER), "twenty48"],
        env=env, capture_output=True, text=True, timeout=5,
    )
    assert invalid.returncode == 2


@pytest.mark.parametrize("game", GAMES)
def test_live_config_registers_selfplay_game(game):
    sys.path.insert(0, str(ROOT / "src"))
    from docich.config import load_game, load_global
    from docich.retro_corner import RetroCornerManager

    g = load_global(ROOT, ROOT / "config" / "docich.soren-live.toml")
    loaded = load_game(g, game)
    assert loaded.adapter == "cli"
    assert not loaded.agent.enabled
    assert loaded.raw["corner"]["self_play"] is True
    assert loaded.raw["retro_corner"]["unattended"] is True
    assert loaded.raw["retro_corner"]["requires"] == ["python3"]
    assert loaded.raw["cli"]["command"] == f"/bin/sh games/cli-wrappers/selfplay_docich.sh {game}"
    assert loaded.lifecycle.require_round_boundary is True
    assert RetroCornerManager._required_executables(loaded) == ["python3"]


def test_cli_wrappers_expose_match_boundary_prompt():
    helper = (ROOT / "games" / "cli-wrappers" / "_run_with_driver.sh").read_text(
        encoding="utf-8"
    )
    assert "\\033[2J\\033[H" in helper
    for rel in (
        "games/cli-wrappers/selfplay_docich.sh",
        "games/cli-wrappers/astra_docich.sh",
        "games/cli-wrappers/astroterm_docich.sh",
        "games/cli-wrappers/chess_tui_docich.sh",
        "games/cli-wrappers/awkaster_docich.sh",
        "games/cli-wrappers/wumpus_docich.sh",
        "games/cli-wrappers/pokete_docich.sh",
        "games/gnurobots/gnurobots_docich.sh",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "docich_wrapper_boundary_pause" in text, rel
        assert "docich_wrapper_clear_boundary" in text, rel
