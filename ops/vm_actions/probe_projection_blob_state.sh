#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 0 ]] || exit 64
export PROJECTION_PROBE_ROOT="${PROJECTION_PROBE_ROOT:-/home/ubuntu/soren}"
python3 - <<'PY'
import hashlib
import os
from pathlib import Path
import stat
import sys

root = Path(os.environ["PROJECTION_PROBE_ROOT"])
expected = {
    "docs/corner-statistics.md": "30eb7a35c86532d289473758f02fc33898e3f607087a882226d88eaa1b175765",
    "tests/fake_obs_websocket.cjs": "3c6264387cbd5e1befac44fd27557989b76a1745353bdb356cf66daaedcc4881",
}


def classify(rel, digest_expected):
    path = root / rel
    try:
        if not os.path.lexists(path):
            return 4
        if path.is_symlink() or not path.is_file():
            return 5
        data = path.read_bytes()
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        return 4
    except OSError:
        return 5
    if mode not in (0o644, 0o755):
        return 5
    same = hashlib.sha256(data).hexdigest() == digest_expected
    if same:
        return 0 if mode == 0o644 else 1
    return 2 if mode == 0o644 else 3


docs = classify("docs/corner-statistics.md", expected["docs/corner-statistics.md"])
fake = classify("tests/fake_obs_websocket.cjs", expected["tests/fake_obs_websocket.cjs"])
sys.exit(docs + fake * 6)
PY
