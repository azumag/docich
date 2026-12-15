#!/usr/bin/env python3
"""Write the bounded fixed-enum evidence file for staged storage reclaim."""

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

OUT = Path("/tmp/docich-storage-reclaim-staged.json")
MAX_INPUT_BYTES = 4096
MAX_LINES = 32
STAGES = frozenset((
    "journal_vacuum",
    "apt_clean",
    "snap_disabled",
    "snapd_cache",
    "docker_prune",
    "logrotate_install",
    "logrotate_run",
    "sys_tmp_test_artifacts",
))
RESULTS = frozenset(("ok", "failed"))
REASONS = frozenset(("none", "sudo_denied", "command_failed", "not_present", "skipped"))
RUN_RE = re.compile(r"[0-9]{1,20}-[0-9]{1,2}\Z")


def parse(raw):
    try:
        lines = raw.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("non-ascii") from exc
    if len(lines) > MAX_LINES:
        raise ValueError("bad line count")
    stages = {}
    for line in lines:
        parts = line.split(" ")
        if len(parts) != 3:
            raise ValueError("bad line")
        stage, result, reason = parts
        if (stage not in STAGES or result not in RESULTS or reason not in REASONS
                or stage in stages):
            raise ValueError("bad enum")
        stages[stage] = {"result": result, "reason": reason}
    return stages


def main(argv):
    if len(argv) not in (2, 3, 4) or argv[1] not in ("0", "1"):
        return 64
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return 65
    try:
        stages = parse(raw)
    except ValueError:
        return 66

    run = argv[3] if len(argv) == 4 else ""
    if run and not RUN_RE.fullmatch(run):
        return 69
    out = Path(argv[2]) if len(argv) >= 3 and argv[2] else OUT
    payload = {
        "schema": 1,
        "operation": "storage_reclaim_staged",
        "apply": argv[1] == "1",
        "completed_at": int(time.time()),
        "stages": stages,
    }
    if run:
        payload["run"] = run
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_INPUT_BYTES:
        return 67

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=out.name + ".", dir=str(out.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, out)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError:
        return 68
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
