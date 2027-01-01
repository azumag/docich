"""chess-tui tracked wrapper: PGN auto-play scenes, tmux keys, scorelog."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "chess_tui_docich.sh"


def _pgn_san_tokens(content: str) -> list[str]:
    tokens = []
    for line in content.splitlines():
        if line.startswith("["):
            continue
        for raw_token in line.split():
            san = raw_token.rsplit(".", 1)[-1]
            if not san or san in {"1-0", "0-1", "1/2-1/2", "*"} or san.startswith("$"):
                continue
            san = san.rstrip("!?")
            if san:
                tokens.append(san)
    return tokens


def test_chess_tui_config_and_pgn_assets():
    text = (ROOT / "config" / "games" / "chess-tui.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/chess_tui_docich.sh"' in text
    assert 'requires = ["chess-tui"]' in text
    assert "self_play = true" in text
    expected = {
        "opera_game.pgn": (33, "Rd8#"),
        "immortal_game.pgn": (45, "Be7#"),
        "evergreen_game.pgn": (47, "Bxe7#"),
        "zukertort_immortal.pgn": (65, "Qxe7"),
        "lasker_bauer.pgn": (75, "Qxd3"),
    }
    for name, (ply_count, final_move) in expected.items():
        path = ROOT / "games" / "chess-tui" / "pgn" / name
        content = path.read_text(encoding="utf-8")
        tokens = _pgn_san_tokens(content)
        assert "[Event " in content and "[Result \"1-0\"]" in content
        assert len(tokens) == ply_count
        assert tokens[-1] == final_move
    for relative in (
        "src/docich/comment/sorengame_context.py",
        "scripts/comment/comment.sh",
    ):
        assert "同梱の19世紀の名局をオートプレイで再生する" in (
            ROOT / relative
        ).read_text(encoding="utf-8")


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
        "CHESS_TUI_MAX_MATCHES": "3",
        "CHESS_TUI_SCORELOG": str(scorelog),
        "DOCICH_STATE_DIR": str(tmp_path / "state"),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    game_lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(game_lines) == 3
    assert all("--pgn" in line and "--no-sound" in line and "--skin ASCII" in line for line in game_lines)
    assert "opera_game.pgn" in game_lines[0]
    assert "immortal_game.pgn" in game_lines[1]
    assert "evergreen_game.pgn" in game_lines[2]
    sent = keys.read_text(encoding="utf-8").splitlines()
    assert any("Space" in line for line in sent)
    assert sum(1 for line in sent if line.endswith("+")) == 9
    assert (tmp_path / "state" / "chess_tui_pgn_rotation").read_text(encoding="utf-8") == "3\n"
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert all(row["game"] == "chess-tui" and row["score"] == 0 for row in rows)


def test_chess_tui_wrapper_rotation_reaches_later_canonical_games(tmp_path):
    calls = tmp_path / "calls"
    keys = tmp_path / "keys"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "chess_tui_pgn_rotation").write_text("3\n", encoding="utf-8")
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
    env = os.environ.copy()
    env.update({
        "PATH": f"{bin_dir}:{env.get('PATH', '')}",
        "CHESS_TUI_BIN": str(fake),
        "CHESS_TUI_SCENE_SECONDS": "1",
        "CHESS_TUI_MAX_MATCHES": "2",
        "CHESS_TUI_SCORELOG": str(tmp_path / "scores.jsonl"),
        "DOCICH_STATE_DIR": str(state_dir),
        "DOCICH_ROUND_BOUNDARY_PAUSE": "0",
        "TMUX_PANE": "%10",
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    game_lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(game_lines) == 2
    assert "zukertort_immortal.pgn" in game_lines[0]
    assert "lasker_bauer.pgn" in game_lines[1]
    sent = keys.read_text(encoding="utf-8").splitlines()
    assert sum(1 for line in sent if line.endswith("+")) == 12
    assert (state_dir / "chess_tui_pgn_rotation").read_text(encoding="utf-8") == "0\n"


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


def test_boundary_prompt_starts_at_column_zero_on_a_raw_tty():
    """raw のまま残った端末でも "Another game?" が行末で分断されない。"""
    helper = ROOT / "games" / "cli-wrappers" / "_run_with_driver.sh"
    env = {**os.environ, "DOCICH_ROUND_BOUNDARY_PAUSE": "0"}
    for argument in ("0", ""):
        output = subprocess.run(
            ["/bin/sh", "-c", '. "$1"; docich_wrapper_boundary_pause "$2"',
             "sh", str(helper), argument],
            env=env, capture_output=True, check=True, timeout=10,
        ).stdout
        assert b"\n\rAnother game?\n\r" in output
