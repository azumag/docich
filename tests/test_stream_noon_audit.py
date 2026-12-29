"""Canonical stream noon audit worker migration contract."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import time

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "scripts" / "stream" / "stream_noon_audit.sh"


def _env(soren_root: Path, **updates: object) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("DOCICH_ROOT", None)
    env["SOREN_ROOT"] = str(soren_root)
    env.update({key: str(value) for key, value in updates.items()})
    return env


def test_worker_is_executable_and_shell_syntax_is_valid() -> None:
    assert os.access(WORKER, os.X_OK)
    result = subprocess.run(["bash", "-n", str(WORKER)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_signal_handlers_use_deferred_poll_trap() -> None:
    lines = WORKER.read_text(encoding="utf-8").splitlines()
    traps = [line for line in lines if line.startswith("trap '") and not line.endswith(" EXIT")]
    assert traps
    for line in traps:
        assert line.startswith("trap 'docich_poll_trap "), line


def test_worker_keeps_noon_audit_behavior_wiring() -> None:
    text = WORKER.read_text(encoding="utf-8")
    for needle in (
        "docich.stream_supervisor",
        "_twitch_stream_info",
        "_wait_offline_hold",
        "_wait_session_rotated",
        "_restart_stream",
        "restart_session_merged",
        "skipped_bad_owner",
        "tmp/state/${WORKER_NAME}.paused",
        "tmp/state/stream_noon_audit",
        "STREAM_OWNER_STOP_CMD",
        "STREAM_OWNER_RUN_CMD",
    ):
        assert needle in text


def test_missing_soren_root_fails_closed(tmp_path: Path) -> None:
    result = subprocess.run(
        ["bash", str(WORKER)],
        env=_env(tmp_path / "missing"),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 78
    assert "SOREN_ROOT" in result.stderr


def test_missing_owner_commands_fails_closed(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    soren.mkdir()
    empty_docich = tmp_path / "empty-docich"
    empty_docich.mkdir()
    env = _env(soren)
    env["DOCICH_ROOT"] = str(empty_docich)
    result = subprocess.run(
        ["bash", str(WORKER)],
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 78
    assert "stream_owner_commands.sh" in result.stderr


def test_worker_writes_runtime_state_under_soren_root(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    soren.mkdir()
    env = _env(
        soren,
        STREAM_NOON_AUDIT_POLL_SEC="2",
        STREAM_NOON_AUDIT_STATUS_CMD="printf '%s' '{\"running\":false}'",
        STREAM_NOON_AUDIT_NOW_CMD="printf '1'",
    )
    proc = subprocess.Popen(
        ["bash", str(WORKER)],
        cwd="/",
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        pid_file = soren / "tmp" / "state" / "stream_noon_audit.pid"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not pid_file.exists():
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                raise AssertionError(f"worker exited early rc={proc.returncode}: {stderr or stdout}")
            time.sleep(0.05)
        assert pid_file.exists(), "runtime pid file was not written"
        assert pid_file.read_text(encoding="utf-8").strip() == str(proc.pid)
        assert not (ROOT / "tmp" / "state" / "stream_noon_audit.pid").exists()
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=5)
        stdout, stderr = proc.communicate()
    assert proc.returncode in (0, 130, -signal.SIGTERM), stderr or stdout
