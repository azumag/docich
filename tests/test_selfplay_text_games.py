"""Self-contained auto-play text games and their shared match-loop wrapper."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "games" / "text-games"))
from minesweeper import certain_move_from_constraints  # noqa: E402

GAMES = ("twenty48", "minesweeper", "sokoban", "connect4")
SCRIPTS = {}
WRAPPER = ROOT / "games" / "cli-wrappers" / "selfplay_docich.sh"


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
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER), game],
        env=env, capture_output=True, text=True, timeout=30,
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
