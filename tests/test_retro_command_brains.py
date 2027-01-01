"""Offline live-config/CommandBrain wiring; never starts tmux or a real game."""
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.actions import parse_actions
from docich.adapters.cli_game import cli_command_list
from docich.agent.brains import CommandBrain
from docich.config import load_game, load_global
from docich.corner_improve import run_corner_improve
from docich.retro_corner import RetroCornerManager, load_retro_corner_config
from docich.resolver.bot_eval import bot_games, bot_preset

GAMES = ("bastet", "moon-buggy", "pacman4console")
# The five enabled short CLI games are played by command brains (ninvaders included: its
# wrapper runs with the "brain" argument and only starts matches / records scores).
BRAIN_GAMES = ("ninvaders", "nsnake", *GAMES)


def test_live_rolling_games():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    cfg = load_retro_corner_config(g)
    assert cfg.games == [
        "ninvaders", "nsnake", *GAMES, "robots", "gnurobots",
        "twenty48", "minesweeper", "sokoban", "connect4", "astroterm",
        "chess-tui", "pokete",
        "wumpus",
        "awkaster",
        "astra",
        "hanjuku-speedrun",
        "toire-go",
    ]
    assert cfg.daily_each_game and cfg.randomize_start  # mode="daily" へ戻すとき用に残す
    assert cfg.target_matches == 3
    # 24時間を登録ゲーム数で割った間隔。毎時の確率抽選ではない。
    assert cfg.mode == "rotation"
    assert cfg.rotation_period_hours == 24.0
    assert cfg.rotation_period_hours * 3600 / len(cfg.games) == 24 * 3600 / 19
    assert cfg.rotation_wait_minutes == 10
    for name in [
        *BRAIN_GAMES, "nethack", "robots", "gnurobots",
        "twenty48", "minesweeper", "sokoban", "connect4", "astroterm",
        "chess-tui", "pokete",
        "wumpus",
        "awkaster",
        "astra",
    ]:
        required = RetroCornerManager._required_executables(load_game(g, name))
        assert required, name
        if name not in {
            "gnurobots", "twenty48", "minesweeper", "sokoban", "connect4", "astroterm",
            "chess-tui", "pokete",
            "wumpus",
            "awkaster",
            "astra",
        }:
            assert all(path.startswith("/usr/games/") for path in required), name
    for game in BRAIN_GAMES:
        loaded = load_game(g, game)
        if game == "ninvaders":
            assert not loaded.agent.enabled and loaded.agent.brain == "command"
            assert loaded.raw["cli"]["command"].endswith("ninvaders_docich.sh policy")
        else:
            assert loaded.agent.enabled and loaded.agent.brain == "command"
        assert loaded.agent.command == ["python3", f"brains/{game}/brain.py"]
        assert 0 < loaded.agent.interval_ms <= 500
    assert cli_command_list(load_game(g, "ninvaders")) == [
        "/bin/sh", "games/cli-wrappers/ninvaders_docich.sh", "policy",
    ]
    robots = load_game(g, "robots")
    assert robots.agent.enabled and robots.agent.brain == "resolver"
    assert robots.raw["corner"]["self_play"] is True
    assert robots.raw["retro_corner"]["requires"] == ["/usr/games/robots"]
    gnurobots = load_game(g, "gnurobots")
    assert not gnurobots.agent.enabled
    assert gnurobots.raw["corner"]["self_play"] is True
    assert gnurobots.raw["cli"]["command"] == "/bin/sh games/gnurobots/gnurobots_docich.sh"
    assert gnurobots.raw["retro_corner"]["requires"] == ["/usr/local/bin/gnurobots"]
    # GNU Robots has no rock/debris collision mechanic; the viewer-facing
    # intro must describe its actual food/energy/prize loop rather than the
    # similarly named BSD robots game.
    assert "岩や残骸" not in gnurobots.raw["corner"]["intro"]
    assert "賞品" in gnurobots.raw["corner"]["intro"]
    for name in ("twenty48", "minesweeper", "sokoban", "connect4"):
        loaded = load_game(g, name)
        assert not loaded.agent.enabled
        assert loaded.raw["corner"]["self_play"] is True
        assert loaded.raw["cli"]["command"] == f"/bin/sh games/cli-wrappers/selfplay_docich.sh {name}"
        assert loaded.raw["retro_corner"]["requires"] == ["python3"]
    astroterm = load_game(g, "astroterm")
    assert not astroterm.agent.enabled
    assert astroterm.raw["corner"]["self_play"] is True
    assert astroterm.raw["cli"]["command"] == "/bin/sh games/cli-wrappers/astroterm_docich.sh"
    assert astroterm.raw["retro_corner"]["requires"] == ["astroterm"]
    chess = load_game(g, "chess-tui")
    assert not chess.agent.enabled
    assert chess.raw["corner"]["self_play"] is True
    assert chess.raw["cli"]["command"] == "/bin/sh games/cli-wrappers/chess_tui_docich.sh"
    assert chess.raw["retro_corner"]["requires"] == ["chess-tui"]
    pokete = load_game(g, "pokete")
    assert not pokete.agent.enabled
    assert pokete.raw["corner"]["self_play"] is True
    assert pokete.raw["cli"]["command"] == "/bin/sh games/cli-wrappers/pokete_docich.sh"
    assert pokete.raw["retro_corner"]["requires"] == ["pokete"]
    wumpus = load_game(g, "wumpus")
    assert not wumpus.agent.enabled
    assert wumpus.raw["corner"]["self_play"] is True
    assert wumpus.raw["cli"]["command"] == "/bin/sh games/cli-wrappers/wumpus_docich.sh"
    assert wumpus.raw["retro_corner"]["requires"] == ["wumpus"]
    awkaster = load_game(g, "awkaster")
    assert not awkaster.agent.enabled
    assert awkaster.raw["corner"]["self_play"] is True
    assert awkaster.raw["cli"]["command"] == "/bin/sh games/cli-wrappers/awkaster_docich.sh"
    assert awkaster.raw["retro_corner"]["requires"] == ["gawk"]
    astra = load_game(g, "astra")
    assert not astra.agent.enabled
    assert astra.raw["corner"]["self_play"] is True
    assert astra.raw["cli"]["command"] == "/bin/sh games/cli-wrappers/astra_docich.sh"
    assert astra.raw["retro_corner"]["requires"] == ["python3"]
    for name in (
        "twenty48", "minesweeper", "sokoban", "connect4",
        "astroterm", "chess-tui", "pokete", "wumpus", "awkaster",
        "astra", "gnurobots",
    ):
        assert load_game(g, name).lifecycle.require_round_boundary is True, name


def test_live_nethack_is_a_save_safe_bounded_candidate():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    loaded = load_game(g, "nethack")
    assert loaded.agent.enabled and loaded.agent.brain == "nethack"
    assert loaded.agent.interval_ms == 1500
    assert loaded.raw["nethack"]["persistent_run"] is True
    assert RetroCornerManager._required_executables(loaded) == ["/usr/games/nethack"]


@pytest.mark.parametrize("game", BRAIN_GAMES)
def test_each_live_brain_has_an_improvement_preset(game):
    assert game in bot_games()
    preset = bot_preset(None, game)
    assert preset["bot_cmd"][-1] == f"brains/{game}/brain.py"
    assert preset["cols"] == (29 if game == "pacman4console" else 80)
    assert preset["rows"] == (32 if game == "pacman4console" else 24)


@pytest.mark.parametrize("game", BRAIN_GAMES)
def test_improvement_dry_run_accepts_without_live_matches(game, tmp_path):
    state_dir = tmp_path / "run"
    state_dir.mkdir()
    (state_dir / "retro_corner.json").write_text(json.dumps({
        "schema_version": 1,
        "status": "completed",
        "date": "2026-09-18",
        "game": game,
        "previous_game": "sorengame",
        "started_at": "2026-09-18T19:00:00+09:00",
        "ends_at": "2026-09-18T19:20:00+09:00",
        "completed_at": "2026-09-18T19:20:00+09:00",
    }), encoding="utf-8")
    result = run_corner_improve(
        SimpleNamespace(state_dir=state_dir), game=game,
        date_str="2026-09-18", agents="test-only", dry_run=True,
    )
    assert result["status"] == "dry-run"
    assert result["stats"]["n"] == 0
    assert "bounded headless evaluation" in result["stats"]["basis"]


def _bastet_color_capture():
    """Styled capture with the spawned I piece, as CliGameAdapter passes it."""
    rows = ["     lqqqqqqqqqqqqqqqqqqqqk"]
    for y in range(20):
        cells = "".join(
            "\x1b[46m  \x1b[0m" if y == 1 and 3 <= x < 7 else "  " for x in range(10)
        )
        rows.append(f"     x{cells}x")
    rows.append("     mqqqqqqqqqqqqqqqqqqqqj")
    return "\n".join(rows + ["Score: 0", "Lines: 0", "Level: 0"])


def _moon_buggy_play():
    lines = [""] * 24
    baseline = [" "] * 80
    baseline[68:75] = list("(|)-(|)")
    ground = list("#" * 80)
    ground[64] = " "
    ground[65] = " "
    lines[19] = "".join(baseline)
    lines[20] = "".join(ground)
    lines[21] = "#" * 80
    lines[23] = "                                    level: 1    lives: 3     score: 0"
    return "\n".join(lines)


@pytest.mark.parametrize("game,text", [
    ("bastet", "Score: 0\nLines: 0\nLevel: 0"),
    ("moon-buggy", _moon_buggy_play()),
    ("pacman4console", "\n" + " C.\n" + "\n" * 28 + " C C C\nLevel: 1 Score: 0"),
    ("ninvaders", "  _O-_O-\n\n\n /-^-\\\n Level: 01 Score: 0000000 Lives: /-\\"),
])
def test_real_command_brain_contract(game, text, tmp_path, monkeypatch):
    monkeypatch.setenv("DOCICH_BRAIN_WEIGHTS", str(tmp_path / "missing"))
    monkeypatch.setenv("DOCICH_PACMAN_LEVELS_DIR", str(tmp_path / "missing"))
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    loaded = load_game(g, game)
    # Match test interpreter instead of relying on whichever python3 is on PATH.
    loaded.agent.command[0] = sys.executable
    payload = {"text": text, "game": game}
    if game == "bastet":
        # Bastet's brain only acts on the colored board the adapter supplies.
        payload["meta"] = {"bastet_color_text": _bastet_color_capture()}
    obs = SimpleNamespace(to_json=lambda: json.dumps(payload))
    actions = CommandBrain(g, loaded).decide(obs)
    assert len(actions) == 1
    assert actions[0].type == "key"
    assert actions[0].keys[0] in {"Enter", "Down", "Space", "Up", "Left", "Right", "l"}
    assert parse_actions({"actions": [{"type": "key", "keys": actions[0].keys}]})


def test_command_brain_pins_moon_buggy_ab_environment_and_fails_closed_if_state_disappears(tmp_path, monkeypatch):
    from docich import moon_buggy_ab

    g = SimpleNamespace(
        state_dir=tmp_path,
        repo_root=ROOT,
        agent=SimpleNamespace(brain_timeout_s=1.0),
    )
    game = load_game(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), "moon-buggy")
    game.agent.command = [sys.executable, "brains/moon-buggy/brain.py"]
    obs = SimpleNamespace(to_json=lambda: json.dumps({"game": "moon-buggy", "text": "score: 0\nlevel: 1"}))
    calls = []

    def fake_run(command, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(returncode=0, stdout='{"actions":[]}', stderr="")

    monkeypatch.setattr("docich.agent.brains.procs.run", fake_run)
    moon_buggy_ab.stage(
        tmp_path, {"laser_period": 7.0}, {"laser_period": 8.0},
        source_date="2026-09-24", headless_baseline_mean=10.0,
        headless_candidate_mean=5.0,
    )
    experiment_id = moon_buggy_ab.read_experiment(tmp_path)["experiment_id"]
    moon_buggy_ab.select_arm(tmp_path)

    CommandBrain(g, game).decide(obs)
    assert calls[-1]["env_extra"] == {
        "DOCICH_MOON_BUGGY_AB_ACTIVE": str(moon_buggy_ab.active_path(tmp_path)),
        "DOCICH_MOON_BUGGY_AB_EXPERIMENT_ID": experiment_id,
        "DOCICH_MOON_BUGGY_AB_MATCH_INDEX": "0",
    }

    moon_buggy_ab.state_path(tmp_path).unlink()
    CommandBrain(g, game).decide(obs)
    assert calls[-1]["env_extra"]["DOCICH_MOON_BUGGY_AB_ACTIVE"] == str(
        moon_buggy_ab.active_path(tmp_path)
    )
    assert calls[-1]["env_extra"]["DOCICH_MOON_BUGGY_AB_EXPERIMENT_ID"] == ""


@pytest.mark.parametrize("game", ("ninvaders", *GAMES))
def test_default_weight_path_and_numeric_keys(game, monkeypatch):
    monkeypatch.delenv("DOCICH_BRAIN_WEIGHTS", raising=False)
    spec = importlib.util.spec_from_file_location("brain_under_test", ROOT / "brains" / game / "brain.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.WEIGHTS_PATH == ROOT / "run/brain" / game / "weights.json"
    assert module.DEFAULT_WEIGHTS
    assert all(type(v) in (float, int) for v in module.DEFAULT_WEIGHTS.values())
