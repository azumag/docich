"""Canonical Twitch poll worker migration contract."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import time

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "scripts" / "twitch" / "poll_worker.sh"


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


def test_worker_keeps_poll_behavior_wiring() -> None:
    text = WORKER.read_text(encoding="utf-8")
    for needle in (
        "TWITCH_POLL_INTERVAL_SEC:-43200",
        "corner_poll_plan.json",
        "choice_values",
        'ai_generate_list "RADIO_POLL_QUESTION"',
        'ai_generate_list "RADIO_POLL_RESULT"',
        'enqueue_chat_message "アンケート結果：${title:+「${title}」}${commentary}"',
        "手動または別プロセスのアンケートが進行中",
    ):
        assert needle in text
    assert "enqueue_audio_text" not in text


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


def test_missing_eloop_lib_fails_closed(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    soren.mkdir()
    result = subprocess.run(
        ["bash", str(WORKER)],
        env=_env(soren),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 78
    assert "eloop_lib.sh" in result.stderr


def test_worker_writes_runtime_state_under_soren_root(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    soren.mkdir()
    (soren / "eloop_lib.sh").write_text("# test runtime library\n", encoding="utf-8")
    env = _env(soren, TWITCH_POLLS_ENABLED="0", TWITCH_POLL_WORKER_INTERVAL="2")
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
        pid_file = soren / "tmp" / "state" / "poll_worker.pid"
        schedule_file = soren / "tmp" / "state" / "poll_schedule.json"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (pid_file.exists() and schedule_file.exists()):
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                raise AssertionError(f"worker exited early rc={proc.returncode}: {stderr or stdout}")
            time.sleep(0.05)
        assert pid_file.exists(), "runtime pid file was not written"
        assert schedule_file.exists(), "runtime schedule file was not written"
        assert pid_file.read_text(encoding="utf-8").strip() == str(proc.pid)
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
