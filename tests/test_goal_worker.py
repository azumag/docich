"""Canonical Twitch Creator Goals worker migration contract."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "scripts" / "twitch" / "goal_worker.sh"


def _env(soren_root: Path, **updates: object) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("DOCICH_ROOT", None)
    env.pop("EXPLORE_MODE", None)
    env["SOREN_ROOT"] = str(soren_root)
    env.update({key: str(value) for key, value in updates.items()})
    return env


def _run_worker(soren_root: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(WORKER), "--once"],
        cwd=soren_root,
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )


def _write_fake_curl(directory: Path, body: str) -> Path:
    fake_bin = directory / "bin"
    fake_bin.mkdir()
    curl = fake_bin / "curl"
    curl.write_text(body, encoding="utf-8")
    curl.chmod(0o755)
    return fake_bin


def test_worker_is_executable_and_shell_syntax_is_valid() -> None:
    assert os.access(WORKER, os.X_OK)
    result = subprocess.run(["bash", "-n", str(WORKER)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_single_instance_guard_ignores_a_supervisor_recorded_own_pid() -> None:
    lines = WORKER.read_text(encoding="utf-8").splitlines()
    index = next(i for i, line in enumerate(lines) if "already running (PID=$old_pid)" in line)
    assert '[ "$old_pid" != "$$" ] && ' in lines[index - 1]


def test_missing_soren_root_fails_closed(tmp_path: Path) -> None:
    result = subprocess.run(
        ["bash", str(WORKER), "--once"],
        env=_env(tmp_path / "missing"),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 78
    assert "SOREN_ROOT" in result.stderr


def test_crossing_queues_one_synthetic_comment_and_does_not_repeat(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    (soren / "tmp").mkdir(parents=True)
    payload = tmp_path / "payload.json"
    state = tmp_path / "state.json"
    chat = tmp_path / "chat"

    fake_curl = """#!/bin/bash
out=''
while [ $# -gt 0 ]; do
  if [ "$1" = "-o" ]; then out="$2"; shift 2; else shift; fi
done
cp "$GOAL_PAYLOAD" "$out"
printf '200'
"""
    fake_bin = _write_fake_curl(tmp_path, fake_curl)
    base_env = _env(
        soren,
        PATH=f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        GOAL_PAYLOAD=payload,
        TWITCH_GOALS_ENABLED="1",
        TWITCH_GOALS_TOKEN="test-token",
        TWITCH_CLIENT_ID="test-client",
        TWITCH_BROADCASTER_ID="test-broadcaster",
        TWITCH_GOALS_STATE_FILE=state,
        TWITCH_CHAT_DIR=chat,
    )

    def write_goal(current: int) -> None:
        payload.write_text(json.dumps({"data": [{
            "id": "g1",
            "type": "follower",
            "description": "同志100人",
            "current_amount": current,
            "target_amount": 10,
            "created_at": "2026-09-01T00:00:00Z",
        }]}), encoding="utf-8")

    write_goal(9)
    result = _run_worker(soren, base_env)
    assert result.returncode == 0, result.stderr
    assert not (chat / "raw.log").exists()
    # The canonical helper is used even though this runtime root has no Soviet
    # lib/twitch_goal_monitor.py compatibility shim.
    assert not (soren / "lib" / "twitch_goal_monitor.py").exists()
    assert state.exists()

    write_goal(10)
    result = _run_worker(soren, base_env)
    assert result.returncode == 0, result.stderr
    lines = (chat / "raw.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "[配信目標達成] フォロワー目標" in lines[0]
    assert "10/10" in lines[0]

    result = _run_worker(soren, base_env)
    assert result.returncode == 0, result.stderr
    assert (chat / "raw.log").read_text(encoding="utf-8").splitlines() == lines


def test_worker_rereads_rotated_token_from_env_file(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    (soren / "tmp").mkdir(parents=True)
    (soren / ".env").write_text(
        "TWITCH_GOALS_ENABLED=1\nexport TWITCH_PREDICTIONS_TOKEN='fresh-token'\n",
        encoding="utf-8",
    )
    auth_log = tmp_path / "auth.log"
    fake_curl = """#!/bin/bash
out=''
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -H)
      case "$2" in
        Authorization:*) printf '%s\n' "$2" >>"$AUTH_LOG" ;;
      esac
      shift 2 ;;
    *) shift ;;
  esac
done
printf '{"data":[]}' >"$out"
printf '200'
"""
    fake_bin = _write_fake_curl(tmp_path, fake_curl)
    env = _env(
        soren,
        PATH=f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        AUTH_LOG=auth_log,
        TWITCH_GOALS_TOKEN="stale-inherited",
        TWITCH_PREDICTIONS_TOKEN="stale-inherited",
        TWITCH_CLIENT_ID="test-client",
        TWITCH_BROADCASTER_ID="test-broadcaster",
        TWITCH_GOALS_STATE_FILE=tmp_path / "state.json",
        TWITCH_CHAT_DIR=tmp_path / "chat",
    )
    result = _run_worker(soren, env)
    assert result.returncode == 0, result.stderr
    assert auth_log.read_text(encoding="utf-8").splitlines() == ["Authorization: Bearer fresh-token"]


def test_explore_mode_does_not_call_twitch(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    (soren / "tmp").mkdir(parents=True)
    marker = tmp_path / "curl-called"
    fake_curl = f"""#!/bin/bash
printf called >{marker}
exit 99
"""
    fake_bin = _write_fake_curl(tmp_path, fake_curl)
    env = _env(
        soren,
        PATH=f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        EXPLORE_MODE="1",
        TWITCH_GOALS_ENABLED="1",
        TWITCH_GOALS_TOKEN="test-token",
        TWITCH_CLIENT_ID="test-client",
        TWITCH_BROADCASTER_ID="test-broadcaster",
    )
    result = _run_worker(soren, env)
    assert result.returncode == 0, result.stderr
    assert not marker.exists()
