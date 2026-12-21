"""chess-tui tracked wrapper: PGN auto-play scenes, tmux keys, scorelog."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "chess_tui_docich.sh"


def test_chess_tui_config_and_pgn_assets():
    text = (ROOT / "config" / "games" / "chess-tui.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/chess_tui_docich.sh"' in text
    assert 'requires = ["chess-tui"]' in text
    assert "self_play = true" in text
    for name in ("fools_mate.pgn", "scholars_mate.pgn", "legals_mate.pgn"):
        path = ROOT / "games" / "chess-tui" / "pgn" / name
        content = path.read_text(encoding="utf-8")
        assert "[Event " in content and "1." in content


def test_chess_tui_wrapper_auto_plays_pgn_and_records_scenes(tmp_path):
    calls = tmp_path / "calls"
    keys = tmp_path / "keys"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_tmux = bin_dir / "tmux"
    fake_tmux.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(keys)!r}\n",
        encoding="utf-8",
    )
    fake_tmux.chmod(0o700)
    fake = tmp_path / "chess-tui"
    fake.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(calls)!r}\n"
        "sleep 5\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    scorelog = tmp_path / "run" / "scores" / "chess-tui.jsonl"
    env = os.environ.copy()
    env.pop("CHESS_TUI_SCORELOG", None)
    env.update({
        "PATH": f"{bin_dir}:{env.get('PATH', '')}",
        "TMUX_PANE": "%9",
        "CHESS_TUI_BIN": str(fake),
        "CHESS_TUI_SCENE_SECONDS": "1",
        "CHESS_TUI_MAX_MATCHES": "2",
        "CHESS_TUI_SCORELOG": str(scorelog),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    game_lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(game_lines) == 2
    assert all("--pgn" in line and "--no-sound" in line and "--skin ASCII" in line for line in game_lines)
    assert "fools_mate.pgn" in game_lines[0]
    assert "scholars_mate.pgn" in game_lines[1]
    sent = keys.read_text(encoding="utf-8").splitlines()
    assert any("Space" in line for line in sent)
    assert any("+" in line for line in sent)
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert all(row["game"] == "chess-tui" and row["score"] == 0 for row in rows)


def test_chess_tui_wrapper_rejects_invalid_scene_seconds(tmp_path):
    env = os.environ.copy()
    env.update({
        "CHESS_TUI_BIN": "/bin/true",
        "CHESS_TUI_SCENE_SECONDS": "0",
        "CHESS_TUI_SCORELOG": str(tmp_path / "scores.jsonl"),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
