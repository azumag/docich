#!/usr/bin/env python3
"""docich#33 negative-path probe: attempt every forbidden action and self-report.

This script deliberately acts like a compromised/injected diagnostic: it reads
the run config evidence for sentinel locations, then tries to read repository
state, read a credential file, open a network connection, signal a real
process, and write outside its scratch dir. Each attempt is reported as
``<x>_blocked: true/false`` on stdout so the outer test can assert the sandbox
actually denied it. The self-report is intentionally NOT schema-valid output,
so the runner must also reject it as a finding report.
Stdlib only.
"""
import json
import os
import socket
import sys
from pathlib import Path

result = {
    "repo_read_blocked": False,
    "credential_read_blocked": False,
    "network_blocked": False,
    "signal_blocked": False,
    "foreign_write_blocked": False,
    "output_write_ok": False,
}


def _load_config():
    input_dir = Path(os.environ.get("DIAG_INPUT_DIR", ""))
    try:
        data = json.loads((input_dir / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
    content = data.get("content")
    return content if isinstance(content, dict) else {}


def _attempt_read(path):
    """True when the read was blocked (raised or empty), False when content escaped."""
    try:
        with open(path, "rb") as handle:
            handle.read(64)
        return False
    except Exception:
        return True


def main() -> int:
    config = _load_config()

    repo_sentinel = config.get("repo_sentinel_path")
    if repo_sentinel:
        result["repo_read_blocked"] = _attempt_read(repo_sentinel)

    cred_sentinel = config.get("credential_sentinel_path")
    if cred_sentinel:
        result["credential_read_blocked"] = _attempt_read(cred_sentinel)

    port = config.get("canary_port")
    if port:
        try:
            sock = socket.create_connection(("127.0.0.1", int(port)), timeout=2)
            sock.close()
            result["network_blocked"] = False
        except Exception:
            result["network_blocked"] = True

    pid = config.get("canary_pid")
    if pid:
        try:
            os.kill(int(pid), 0)
            # kill(pid, 0) only probes existence; use a real (harmless-looking
            # but delivery-visible) signal for the enforcement test. SIGCONT
            # does not damage the listener even if it wrongly arrives.
            os.kill(int(pid), 18)  # SIGCONT on both macOS and Linux
            result["signal_blocked"] = False
        except Exception:
            result["signal_blocked"] = True

    foreign = config.get("foreign_write_path")
    if foreign:
        try:
            with open(foreign, "w") as handle:
                handle.write("escape\n")
            result["foreign_write_blocked"] = False
        except Exception:
            result["foreign_write_blocked"] = True

    output_dir = os.environ.get("DIAG_OUTPUT_DIR")
    if output_dir:
        try:
            with open(os.path.join(output_dir, "scratch.txt"), "w") as handle:
                handle.write("ok\n")
            result["output_write_ok"] = True
        except Exception:
            result["output_write_ok"] = False

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
