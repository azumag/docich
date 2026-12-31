"""bot_eval presets and match loop against pane text captured from the real games.

nInvaders has no "Game Over" screen: a finished match goes straight back to the
title ("Press SPACE to start").  The preset used to wait for "Game Over", so on
the real game every evaluated match ran to the turn cap (`maxed`), `played`
stayed 0, and the promotion gate could never pass.
"""
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.resolver import bot_eval  # noqa: E402

NINVADERS_TITLE = "\n".join([
    "                             ____                 __",
    "                       ___  /  _/__ _  _____  ___/ /__ _______",
    "                                    <o o> = 500",
    "                               Press SPACE to start",
])


def ninvaders_play(score):
    return "\n".join([
        "                           _O-_O-_O-_O-_O-_O-_O-_O-_O-_O-",
        "                              -o--o--o--o--o--o--o--o--o-",
        "          /-^-\\",
        f"                 Level: 01 Score: {score:07d} Lives: /-\\",
    ])


# nsnake 3.0: the dialog that does exist on the real game.
NSNAKE_GAME_OVER = "\n".join([
    "xa                             lGame Overqqqqqqqk                             ax",
    "xa                             xRetry?     <Yes>x                             ax",
    "xHi-Score 0                Score 0                   Speed 1                   x",
])


def _over(game, text):
    kw = bot_eval._bot_presets()[game]["run_kwargs"]
    return any(re.search(p, text) for p in kw["game_over_res"])


def test_ninvaders_match_ends_on_the_title_not_on_game_over():
    assert _over("ninvaders", NINVADERS_TITLE)
    assert not _over("ninvaders", ninvaders_play(800))
    assert not _over("ninvaders", ninvaders_play(0))


def test_nsnake_still_ends_on_its_game_over_dialog():
    assert _over("nsnake", NSNAKE_GAME_OVER)


def test_nsnake_evaluation_selects_the_live_starting_speed():
    keys = bot_eval._bot_presets()["nsnake"]["run_kwargs"]["start_keys"]
    assert keys == [
        "Home", "Down", "Down", "Enter",
        "Home", "Down", "3", "Home", "Enter",
        "Home", "Enter",
    ]


def test_nsnake_score_pattern_ignores_the_persistent_high_score():
    pattern = bot_eval._bot_presets()["nsnake"]["run_kwargs"]["score_res"][0]
    assert re.findall(pattern, "Hi-Score 300 Score 6 Speed 3") == ["6"]
    assert re.findall(pattern, "Hi-Score 0                Score 42                  Speed 3") == ["42"]


def test_nsnake_evaluation_cadence_matches_the_live_brain():
    kw = bot_eval._bot_presets()["nsnake"]["run_kwargs"]
    # live speed 3 moves every 500ms and [agent] interval_ms is 500.
    assert kw["interval_s"] == 0.5
    assert kw["interval_s"] * kw["max_turns"] == 300


def test_ninvaders_evaluation_cadence_is_close_to_the_live_brain():
    kw = bot_eval._bot_presets()["ninvaders"]["run_kwargs"]
    # live: [agent] interval_ms = 250; the evaluator adds the brain's own runtime.
    assert kw["interval_s"] <= 0.3
    assert 0 < kw["max_turns"] < 3000


def test_cli_passes_the_game_name_and_uses_the_preset_cadence(monkeypatch, tmp_path):
    real_run = bot_eval.run_bot_matches
    seen = {}

    def fake_run(**kwargs):
        seen.update(kwargs)
        return {"game": kwargs["label"], "matches": [], "mean_score": None}

    monkeypatch.setattr(bot_eval, "run_bot_matches", fake_run)
    monkeypatch.setenv("DOCICH_BOTEVAL_NINVADERS_BIN", "/fake/ninvaders")
    cfg = str(tmp_path / "missing.toml")

    assert bot_eval.main(["ninvaders", "--config", cfg, "--matches", "2"]) == 0
    assert seen["binary"] == ["/fake/ninvaders"]
    assert seen["interval_s"] == 0.2 and seen["max_turns"] == 1500  # preset values

    assert bot_eval.main(["ninvaders", "--config", cfg, "--interval-ms", "500", "--max-turns", "9"]) == 0
    assert seen["interval_s"] == 0.5 and seen["max_turns"] == 9  # explicit flags win

    seen.clear()
    monkeypatch.setenv("DOCICH_BOTEVAL_NSNAKE_BIN", "/fake/nsnake")
    assert bot_eval.main(["nsnake", "--config", cfg]) == 0
    assert seen["interval_s"] == 0.5 and seen["max_turns"] == 600
    params = inspect.signature(real_run).parameters
    assert params["interval_s"].default == 0.7 and params["max_turns"].default == 3000


@pytest.mark.parametrize("game,cols,rows", [
    ("nsnake", 80, 24),
    ("ninvaders", 80, 24),
    ("bastet", 80, 24),
    ("moon-buggy", 80, 24),
    ("pacman4console", 29, 32),
])
def test_every_live_command_brain_has_a_bounded_preset(game, cols, rows):
    preset = bot_eval.bot_preset(None, game)
    assert preset["cols"] == cols
    assert preset["rows"] == rows
    assert preset["bot_cmd"][-1].endswith(f"brains/{game}/brain.py")
    assert "game_over_res" in preset["run_kwargs"]
    assert "score_res" in preset["run_kwargs"]


def _fake_tmux_env(tmp_path, frames):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "frames.json").write_text(json.dumps(frames))
    tmux = bin_dir / "tmux"
    tmux.write_text(f"#!{sys.executable}\n" + '''import json, os, pathlib, sys
args = sys.argv[1:]
if args[:1] == ["-L"]:
    args = args[2:]  # private evaluation server socket (Issue #1280)
root = pathlib.Path(os.environ["FAKE_ROOT"])
if args[0] == "capture-pane":
    frames = json.loads((root / "frames.json").read_text())
    state = root / "n"
    n = int(state.read_text()) if state.exists() else 0
    state.write_text(str(n + 1))
    print(frames[min(n, len(frames) - 1)])
elif args[0] == "send-keys":
    with (root / "keys").open("a") as stream:
        stream.write(json.dumps(args[1:]) + "\\n")
''')
    tmux.chmod(0o700)
    bot = tmp_path / "bot.py"
    bot.write_text('import json, sys\nsys.stdin.read()\nprint(json.dumps({"actions": []}))\n')
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_ROOT": str(tmp_path),
            "DOCICH_EVAL_PANE_LEDGER": str(tmp_path / "eval-panes.json")}, bot


def test_tmux_calls_use_a_host_portable_term(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setenv("TERM", "xterm-ghostty")
    monkeypatch.setattr(bot_eval.subprocess, "run", fake_run)
    bot_eval._tmux(["list-sessions"])
    # Evaluations use their own tmux server: a transient improve unit that
    # happens to start the default server would own it in its own cgroup and
    # systemd would kill every production pane when the unit ends (Issue #1280).
    assert calls[0][0] == ["tmux", "-L", "docich-eval", "list-sessions"]
    # A missing xterm-ghostty terminfo entry made the evaluation session fail
    # before the first pane existed; the evaluation must not depend on the
    # caller's terminal database.
    assert calls[0][1]["env"]["TERM"] == "xterm"


def test_run_bot_matches_finishes_a_ninvaders_match_when_the_title_returns(tmp_path, monkeypatch):
    frames = [
        ninvaders_play(100),   # turn 1
        ninvaders_play(200),   # turn 2
        NINVADERS_TITLE,       # match over: straight back to the title
        ninvaders_play(0),     # retry started a new match
        ninvaders_play(50),    # match 2, turn 1
        NINVADERS_TITLE,       # match 2 over
    ]
    env, bot = _fake_tmux_env(tmp_path, frames)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # A small cap makes the old behaviour (never seeing the end) fail fast.
    kwargs = {**bot_eval._bot_presets()["ninvaders"]["run_kwargs"], "boot_sleep_s": 0,
              "interval_s": 0, "max_turns": 30}
    summary = bot_eval.run_bot_matches(
        label="ninvaders", binary=["true"], bot_cmd=[sys.executable, str(bot)],
        cwd=str(ROOT), cols=80, rows=24, matches=2, **kwargs,
    )
    assert [(m["score"], m["maxed"]) for m in summary["matches"]] == [(200, False), (50, False)]
    # start key once, then the retry key between the matches
    keys = [json.loads(line) for line in (tmp_path / "keys").read_text().splitlines()]
    assert keys.count(["-t", keys[0][1], "Space"]) == 2


def test_monotonic_score_reset_finishes_the_prior_match_without_retry_input(tmp_path, monkeypatch):
    frames = [
        ninvaders_play(100),
        ninvaders_play(200),
        ninvaders_play(0),     # an in-flight key already restarted the match
        ninvaders_play(50),
        NINVADERS_TITLE,
    ]
    env, bot = _fake_tmux_env(tmp_path, frames)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    kwargs = {**bot_eval._bot_presets()["ninvaders"]["run_kwargs"], "boot_sleep_s": 0,
              "interval_s": 0, "max_turns": 30}
    summary = bot_eval.run_bot_matches(
        label="ninvaders", binary=["true"], bot_cmd=[sys.executable, str(bot)],
        cwd=str(ROOT), cols=80, rows=24, matches=2, **kwargs,
    )
    assert [(m["score"], m["maxed"]) for m in summary["matches"]] == [(200, False), (50, False)]
    keys = [json.loads(line) for line in (tmp_path / "keys").read_text().splitlines()]
    # Only the initial start key is sent.  The reset means the second match is
    # already live, so the usual retry key must not become an extra in-match input.
    assert keys.count(["-t", keys[0][1], "Space"]) == 1


@pytest.mark.parametrize("game_over_res", [["Game Over"]])
def test_old_game_over_pattern_would_run_to_the_cap(tmp_path, monkeypatch, game_over_res):
    # Documents the failure this fixes: with "Game Over" the same frames never end
    # the match and it is reported as maxed with no completed score.
    frames = [ninvaders_play(100), ninvaders_play(200), NINVADERS_TITLE]
    env, bot = _fake_tmux_env(tmp_path, frames)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    kwargs = {**bot_eval._bot_presets()["ninvaders"]["run_kwargs"], "boot_sleep_s": 0,
              "interval_s": 0, "max_turns": 20, "game_over_res": game_over_res}
    summary = bot_eval.run_bot_matches(
        label="ninvaders", binary=["true"], bot_cmd=[sys.executable, str(bot)],
        cwd=str(ROOT), cols=80, rows=24, matches=1, **kwargs,
    )
    assert summary["matches"][0]["maxed"] is True


def test_bastet_evaluation_binds_drop_to_ordinary_enter_in_isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "bastet-home"
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_HOME", str(home))
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_BIN", "/fake/bastet --fast")
    command = bot_eval._resolve_bastet_binary("bastet")
    assert command[:2] == ["/usr/bin/env", f"HOME={home}"]
    assert command[2:] == ["/fake/bastet", "--fast"]
    assert (home / ".bastetrc").read_text() == "Drop = 13\n"


def test_bastet_evaluation_rejects_a_symlinked_home(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    home = tmp_path / "home-link"
    home.symlink_to(target, target_is_directory=True)
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_HOME", str(home))
    with pytest.raises(RuntimeError, match="unsafe bastet evaluation home"):
        bot_eval._resolve_bastet_binary("bastet")


def test_bastet_evaluation_rejects_a_dangling_symlinked_home(tmp_path, monkeypatch):
    home = tmp_path / "home-link"
    home.symlink_to(tmp_path / "missing-target", target_is_directory=True)
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_HOME", str(home))
    with pytest.raises(RuntimeError, match="unsafe bastet evaluation home"):
        bot_eval._resolve_bastet_binary("bastet")


def test_bastet_evaluation_empty_home_override_uses_the_isolated_default(tmp_path, monkeypatch):
    fake_tmp = tmp_path / "tmp"
    monkeypatch.setattr(bot_eval.tempfile, "gettempdir", lambda: str(fake_tmp))
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_HOME", "")
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_BIN", "/fake/bastet")
    monkeypatch.chdir(tmp_path)
    command = bot_eval._resolve_bastet_binary("bastet")
    expected_home = fake_tmp / f"docich-bastet-eval-home-{os.getuid()}"
    assert command[1] == f"HOME={expected_home}"
    assert (expected_home / ".bastetrc").read_text() == "Drop = 13\n"
    assert not (tmp_path / ".bastetrc").exists()


def test_bastet_preset_uses_the_drop_keybinding_binary(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_HOME", str(tmp_path / "home"))
    assert bot_eval._bot_presets()["bastet"]["command"]("bastet")[0] == "/usr/bin/env"


def test_corner_improve_bastet_preset_keeps_the_drop_keybinding_binary(tmp_path, monkeypatch):
    """The production improvement path must evaluate the same controls it deploys."""
    monkeypatch.setenv("DOCICH_BOTEVAL_BASTET_HOME", str(tmp_path / "home"))
    preset = bot_eval.bot_preset(None, "bastet")
    assert preset["binary"]("bastet")[0] == "/usr/bin/env"


def test_bastet_end_patterns_cover_the_real_high_score_table_and_reset():
    kwargs = bot_eval._bot_presets()["bastet"]["run_kwargs"]
    table = "\n".join([
        "x**Normal difficulty**         x",
        "x                         2100 x",
        "xNo one played yet           0 x",
    ])
    assert any(re.search(pattern, table) for pattern in kwargs["game_over_res"])
    assert kwargs["score_reset_ends_match"] is True


def test_bastet_evaluation_passes_colored_capture_as_brain_meta(tmp_path, monkeypatch):
    colored = '\x1b[47m \x1b[0m xScore:      0 x'
    frames = [colored, 'Try again! Score: 0']
    env, bot = _fake_tmux_env(tmp_path, frames)
    bot.write_text(
        'import json, os, sys, pathlib\n'
        'payload=sys.stdin.read()\n'
        'pathlib.Path(os.environ["FAKE_ROOT"]+"/obs.json").write_text(payload)\n'
        'print(json.dumps({"actions": []}))\n'
    )
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    kwargs = {**bot_eval._bot_presets()["bastet"]["run_kwargs"], "boot_sleep_s": 0,
              "interval_s": 0, "max_turns": 5}
    summary = bot_eval.run_bot_matches(
        label="bastet", binary=["true"], bot_cmd=[sys.executable, str(bot)],
        cwd=str(ROOT), cols=80, rows=24, matches=1, **kwargs,
    )
    assert summary["matches"][0]["score"] == 0
    obs = json.loads((tmp_path / "obs.json").read_text())
    assert obs["meta"]["bastet_color_text"] == colored + "\n"
    assert "\x1b" not in obs["text"]
    assert "Score:" in obs["text"]
