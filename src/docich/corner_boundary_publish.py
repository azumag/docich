"""Publish confirmed Soren cycle-boundary markers.

The corner scheduler in docich owns the consumer side of
``corner_boundary_<kind>.json``. Producers running inside the Soviet game
runtime still need a tiny write-side helper so they can mark a prediction or
improvement cycle as finished. Keep that write side here as well: the marker
is a cross-repository contract, so its validation and atomic publication must
not diverge into each game implementation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time

KINDS = ("prediction", "improvement")


def publish(root, kind):
    """Atomically publish the confirmed end of one cycle kind."""
    if kind not in KINDS:
        raise ValueError("invalid boundary kind")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".corner-boundary-", dir=root)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump({"completed_at": time.time()}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, root / f"corner_boundary_{kind}.json")
    finally:
        if os.path.exists(name):
            os.unlink(name)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 2:
        print("usage: corner_boundary_publish.py <state-dir> <prediction|improvement>", file=sys.stderr)
        return 2
    publish(args[0], args[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
