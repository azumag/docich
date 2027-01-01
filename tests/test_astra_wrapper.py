"""Astra 3D vendored demo tour wrapper."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "astra_docich.sh"


def test_astra_config_and_vendored_entrypoint():
    text = (ROOT / "config" / "games" / "astra.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/astra_docich.sh"' in text
    assert 'requires = ["python3"]' in text
    assert "self_play = true" in text
    assert (ROOT / "games" / "astra" / "main.py").is_file()
    source = (ROOT / "games" / "astra" / "src" / "game.py").read_text(encoding="utf-8")
    assert "_update_demo_camera" in source


def test_astra_wrapper_runs_demo_scenes_and_records_scores(tmp_path):
    calls = tmp_path / "calls"
    fake_main = tmp_path / "main.py"
    fake_main.write_text(
        "import sys, time, pathlib\n"
        f"pathlib.Path({str(calls)!r}).open('a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )
    scorelog = tmp_path / "run" / "scores" / "astra.jsonl"
    env = os.environ.copy()
    env.pop("ASTRA_SCORELOG", None)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "astra_city_rotation").write_text("not-a-number\n", encoding="utf-8")
    env.update({
        "ASTRA_MAIN": str(fake_main),
        "ASTRA_SCENE_SECONDS": "1",
        "ASTRA_MAX_MATCHES": "2",
        "ASTRA_SCORELOG": str(scorelog),
        "DOCICH_STATE_DIR": str(state_dir),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    assert all("--demo" in line and "--fps 15" in line for line in lines)
    assert "--seed 5" in lines[0]
    assert "--seed 42" in lines[1]
    assert "--seed 101" in lines[2]
    assert "--seed 7" in lines[3]
    assert (state_dir / "astra_city_rotation").read_text(encoding="utf-8") == "4\n"
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 4
    assert all(row["game"] == "astra" and row["score"] == 0 for row in rows)


def test_astra_rotation_extends_beyond_legacy_six_city_seeds(tmp_path):
    calls = tmp_path / "calls"
    fake_main = tmp_path / "main.py"
    fake_main.write_text(
        "import sys, time, pathlib\n"
        f"pathlib.Path({str(calls)!r}).open('a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "astra_city_rotation").write_text("6\n", encoding="utf-8")
    env.update({
        "ASTRA_MAIN": str(fake_main),
        "ASTRA_SCENE_SECONDS": "1",
        "ASTRA_MAX_MATCHES": "2",
        "ASTRA_SCORELOG": str(tmp_path / "scores.jsonl"),
        "DOCICH_STATE_DIR": str(state_dir),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert "--seed 11" in lines[0]
    assert "--seed 19" in lines[1]
    assert (state_dir / "astra_city_rotation").read_text(encoding="utf-8") == "8\n"


def test_astra_wrapper_rejects_invalid_scene_seconds(tmp_path):
    env = os.environ.copy()
    env.update({
        "ASTRA_MAIN": "/bin/true",
        "ASTRA_SCENE_SECONDS": "0",
        "ASTRA_SCORELOG": str(tmp_path / "scores.jsonl"),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
