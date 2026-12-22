"""Serialize detached stream-category updates before executing the Soren hook."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys


def updater_env(environ=None) -> dict[str, str]:
    """Environment that lets the corner owner's own update through the yield gate.

    While a corner owns the stream, the Soren updater exits silently
    (``broadcast_yield_suppress_or_exit``) so that background Soren jobs cannot
    overwrite the corner's title. Every command started here comes from docich
    itself, which owns the corner, yet it hit the same gate: since the yield is
    raised before the corner is dispatched (#7606), 半熟英雄 ran for an hour
    under the ソ連ゲーム title and category on 2026-12-22. An unreadable yield
    state means "not yielding" to the gate; only this child sees it.
    """
    env = dict(os.environ if environ is None else environ)
    env["BROADCAST_YIELD_STATE_FILE"] = os.devnull
    return env


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        separator = args.index("--")
        lock_path = Path(args[0])
        command = args[separator + 1 :]
    except (ValueError, IndexError):
        return 2
    if separator != 1 or not command:
        return 2

    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        import fcntl

        with lock_path.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return subprocess.run(command, check=False, env=updater_env()).returncode
    return subprocess.run(command, check=False, env=updater_env()).returncode


if __name__ == "__main__":
    raise SystemExit(main())
