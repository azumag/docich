"""astroterm tracked wrapper: animated scenes, location cycle, scorelog, env."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "astroterm_docich.sh"


def test_astroterm_config_launches_tracked_wrapper():
    text = (ROOT / "config" / "games" / "astroterm.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/astroterm_docich.sh"' in text
    assert 'requires = ["astroterm"]' in text
    assert "self_play = true" in text


def test_astroterm_wrapper_cycles_scenes_and_records_scorelog(tmp_path):
    calls = tmp_path / "calls"
    scorelog = tmp_path / "run" / "scores" / "astroterm.jsonl"
    fake = tmp_path / "astroterm"
    fake.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(calls)!r}\n"
        "sleep 5\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    env = os.environ.copy()
    env.pop("ASTROTERM_SCORELOG", None)
    env.update({
        "ASTROTERM_BIN": str(fake),
        "ASTROTERM_SCENE_SECONDS": "1",
        "ASTROTERM_MAX_MATCHES": "2",
        "ASTROTERM_SCORELOG": str(scorelog),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all("--color" in line and "--constellations" in line for line in lines)
    assert all("--speed 10000" in line and "--fps 64" in line for line in lines)
    assert "35.6762" in lines[0] and "139.6503" in lines[0]
    assert "1.3521" in lines[1] and "103.8198" in lines[1]
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert all(row["game"] == "astroterm" and row["score"] == 0 for row in rows)


def test_astroterm_wrapper_rejects_invalid_scene_seconds(tmp_path):
    env = os.environ.copy()
    env.update({
        "ASTROTERM_BIN": "/bin/true",
        "ASTROTERM_SCENE_SECONDS": "0",
        "ASTROTERM_SCORELOG": str(tmp_path / "scores.jsonl"),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
