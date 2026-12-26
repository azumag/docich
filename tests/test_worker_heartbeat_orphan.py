"""A worker's pid-file heartbeat must not outlive the worker.

The heartbeat subshell shares the worker's cmdline. When a crashed worker left
it running, the supervisor adopted it as the worker and did not restart the
real one, so chat replies stopped until the orphan went away.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import signal
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parent.parent
HEARTBEAT = re.compile(
    r"^(?P<indent>\t*)\(\n(?:(?!^\t*\) &).*\n)*?.*WORKER_PID_HEARTBEAT_INTERVAL.*\n(?:.*\n)*?(?P=indent)\) &\n",
    re.MULTILINE,
)


def _running(pid: int) -> bool:
    result = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    state = result.stdout.strip()
    return bool(state) and not state.startswith("Z")


def _wait(predicate, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("script", ["scripts/comment/chat_worker.sh", "scripts/audio/audio_worker.sh"])
def test_heartbeat_exits_when_worker_is_killed(tmp_path: Path, script: str) -> None:
    match = HEARTBEAT.search((ROOT / script).read_text(encoding="utf-8"))
    assert match, f"heartbeat block not found in {script}"
    pid_file = tmp_path / "worker.pid"
    child_file = tmp_path / "heartbeat.pid"
    worker = tmp_path / "worker.sh"
    worker.write_text(
        "#!/bin/bash\n"
        "docich_poll_sleep() { sleep 0.2; }\n"
        f'PID_FILE="{pid_file}"\n'
        f"{match.group(0)}"
        f'echo $! >"{child_file}.tmp"; mv "{child_file}.tmp" "{child_file}"\n'
        "while true; do sleep 0.2; done\n",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        ["/bin/bash", str(worker)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        assert _wait(lambda: child_file.exists() and pid_file.exists() and pid_file.read_text().strip())
        heartbeat = int(child_file.read_text())
        assert pid_file.read_text().strip() == str(process.pid)
        assert _running(heartbeat)

        os.kill(process.pid, signal.SIGKILL)
        process.wait(timeout=5)
        assert _wait(lambda: not _running(heartbeat)), "heartbeat outlived its worker"
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
