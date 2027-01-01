"""astroterm tracked wrapper: animated scenes, location cycle, scorelog, env."""
import json
import os
from pathlib import Path
import subprocess
import time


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
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "astroterm_location_rotation").write_text("not-a-number\n", encoding="utf-8")
    env.update({
        "ASTROTERM_BIN": str(fake),
        "ASTROTERM_SCENE_SECONDS": "1",
        "ASTROTERM_MAX_MATCHES": "2",
        "ASTROTERM_SCORELOG": str(scorelog),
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
    assert all("--color" in line and "--constellations" in line for line in lines)
    assert all("--speed 10000" in line and "--fps 64" in line for line in lines)
    assert "35.6762" in lines[0] and "139.6503" in lines[0]
    assert "51.5074" in lines[1] and "-0.1278" in lines[1]
    assert "-33.8688" in lines[2] and "151.2093" in lines[2]
    assert "1.3521" in lines[3] and "103.8198" in lines[3]
    assert (state_dir / "astroterm_location_rotation").read_text(encoding="utf-8") == "4\n"
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 4
    assert all(row["game"] == "astroterm" and row["score"] == 0 for row in rows)


def test_astroterm_interruption_keeps_completed_scene_rotation(tmp_path):
    calls = tmp_path / "calls"
    fake = tmp_path / "astroterm"
    fake.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(calls)!r}\n"
        "sleep 5\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    env = os.environ.copy()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "astroterm_location_rotation").write_text("not-a-number\n", encoding="utf-8")
    env.update({
        "ASTROTERM_BIN": str(fake),
        "ASTROTERM_SCENE_SECONDS": "1",
        "ASTROTERM_MAX_MATCHES": "3",
        "ASTROTERM_SCORELOG": str(tmp_path / "scores.jsonl"),
        "DOCICH_STATE_DIR": str(state_dir),
    })
    proc = subprocess.Popen(["/bin/sh", str(WRAPPER)], env=env)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if calls.exists() and len(calls.read_text(encoding="utf-8").splitlines()) >= 2:
            break
        time.sleep(0.05)
    else:
        proc.kill()
        proc.wait(timeout=5)
        raise AssertionError("wrapper did not reach the second scene")
    proc.terminate()
    proc.wait(timeout=8)
    # The first scene completed before the interruption.  Saving only after
    # the outer loop exits would erase that progress and repeat the same sky.
    assert (state_dir / "astroterm_location_rotation").read_text(encoding="utf-8") == "1\n"


def test_astroterm_rotation_extends_beyond_legacy_six_locations(tmp_path):
    calls = tmp_path / "calls"
    fake = tmp_path / "astroterm"
    fake.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(calls)!r}\n"
        "sleep 5\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    env = os.environ.copy()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "astroterm_location_rotation").write_text("6\n", encoding="utf-8")
    env.update({
        "ASTROTERM_BIN": str(fake),
        "ASTROTERM_SCENE_SECONDS": "1",
        "ASTROTERM_MAX_MATCHES": "2",
        "ASTROTERM_SCORELOG": str(tmp_path / "scores.jsonl"),
        "DOCICH_STATE_DIR": str(state_dir),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert "-22.9068" in lines[0] and "-43.1729" in lines[0]
    assert "64.1466" in lines[1] and "-21.9426" in lines[1]
    assert (state_dir / "astroterm_location_rotation").read_text(encoding="utf-8") == "8\n"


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
