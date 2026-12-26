"""Signal handlers must be safe while a worker waits in docich_poll_sleep.

bash 5.2 aborts ("longjmp causes uninitialized stack frame") when a trap runs a
command substitution inside `read -t` after the read timer expired (docich#8266).
"""
from __future__ import annotations

from pathlib import Path
import re
import signal
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKERS = ["scripts/audio/audio_worker.sh", "scripts/comment/chat_worker.sh", "scripts/radio/radio_worker.sh"]


def test_slow_handlers_finish_when_signalled_during_the_wait(tmp_path: Path) -> None:
    script = tmp_path / "worker.sh"
    script.write_text(
        f'. "{ROOT / "lib/poll_wait.sh"}"\n'
        'stop() { sleep 1.2; x=$(echo done); echo "cleanup $x"; exit 130; }\n'
        'reload() { sleep 1.2; x=$(echo ok); echo "reload $x $1"; }\n'
        "trap 'docich_poll_trap stop' TERM\n"
        "trap 'docich_poll_trap reload \"a b\"' USR1\n"
        "docich_poll_wait_open || exit 77\n"
        "echo ready\n"
        "while :; do docich_poll_sleep 1; done\n",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        ["/bin/bash", str(script)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline() == "ready\n"
        time.sleep(0.4)
        process.send_signal(signal.SIGUSR1)
        assert process.stdout.readline() == "reload ok a b\n"
        time.sleep(0.4)
        process.send_signal(signal.SIGTERM)
        output, _ = process.communicate(timeout=15)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
    assert output == "cleanup done\n"
    assert process.returncode == 130


def test_handler_runs_immediately_outside_the_wait() -> None:
    result = subprocess.run(
        ["/bin/bash", "-c", f'. "{ROOT / "lib/poll_wait.sh"}"; docich_poll_trap printf "%s|" "a b" c'],
        capture_output=True, text=True, timeout=10, check=True,
    )
    assert result.stdout == "a b|c|"


@pytest.mark.parametrize("worker", WORKERS)
def test_worker_signal_traps_are_deferred(worker: str) -> None:
    source = (ROOT / worker).read_text(encoding="utf-8")
    traps = re.findall(r"^trap '(.+)' (?:INT|TERM|HUP|USR1|USR2)\b.*$", source, re.MULTILINE)
    assert traps
    assert all(command.startswith("docich_poll_trap ") for command in traps), traps
