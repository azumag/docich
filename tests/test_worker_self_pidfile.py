"""A worker must start when the pid file already holds its own PID.

The supervisor writes the new worker's PID to the pid file. When startup was
slow, the worker read its own PID, logged "already running" and exited, and
the supervisor eventually gave up for five minutes.
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUARD = re.compile(r'^if \[ -f "\$PID_FILE" \]; then\n\told_pid=.*?^fi\n', re.MULTILINE | re.DOTALL)


@pytest.mark.parametrize("worker", ["scripts/comment/chat_worker.sh", "scripts/radio/radio_worker.sh"])
@pytest.mark.parametrize("owner,expected", [("$$", "started"), ("$PPID", "already running")])
def test_single_instance_guard(tmp_path: Path, worker: str, owner: str, expected: str) -> None:
    guard = GUARD.search((ROOT / worker).read_text(encoding="utf-8"))
    assert guard, worker
    script = (
        f'PID_FILE="{tmp_path / "worker.pid"}"\n'
        '_log() { echo "$*"; }\n_pid_alive() { kill -0 "$1" 2>/dev/null; }\n'
        f'echo "{owner}" >"$PID_FILE"\n{guard.group(0)}echo started\n'
    )
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=10, check=True)
    assert result.stdout.startswith(expected)
