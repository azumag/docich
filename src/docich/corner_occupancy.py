"""Append-only terminal occupancy rows for corner airtime measurement.

The active file is ``corner_occupancy.jsonl``. Rows are never edited in
place. Before a row would make the active file exceed ``MAX_ACTIVE_BYTES``,
the active file is rotated to ``corner_occupancy.jsonl.1`` and only that one
previous generation is retained (worst-case footprint is therefore about
2 MiB plus the row being appended). The measurement tool reads both
generations when given a copied state directory.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path

SCHEMA_VERSION = 1
OCCUPANCY_FILE = "corner_occupancy.jsonl"
ROTATED_FILE = "corner_occupancy.jsonl.1"
MAX_ACTIVE_BYTES = 1024 * 1024
TERMINAL_OUTCOMES = frozenset({"completed", "interrupted", "expired"})


def occupancy_paths(state_dir) -> tuple[Path, Path]:
    root = Path(state_dir)
    return root / OCCUPANCY_FILE, root / ROTATED_FILE


def parse_timestamp(value):
    if type(value) in (int, float) and not isinstance(value, bool):
        result = float(value)
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = dt.datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        result = parsed.timestamp()
    else:
        return None
    if not math.isfinite(result) or result < 0:
        return None
    return result


def _line(row) -> bytes:
    return (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _logged_keys(state_dir) -> set[tuple[str, float, float]]:
    keys = set()
    for path in occupancy_paths(state_dir):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            corner = row.get("corner")
            start = parse_timestamp(row.get("started_at"))
            end = parse_timestamp(row.get("ended_at"))
            if isinstance(corner, str) and start is not None and end is not None:
                keys.add((corner, start, end))
    return keys


def _append_row(state_dir, row, *, max_bytes=MAX_ACTIVE_BYTES):
    active, rotated = occupancy_paths(state_dir)
    active.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = _line(row)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        size = active.stat().st_size
    except FileNotFoundError:
        size = 0
    if size and size + len(payload) > max_bytes:
        if active.is_symlink() or rotated.is_symlink():
            raise OSError("corner occupancy log may not be a symlink")
        os.replace(active, rotated)
    fd = os.open(active, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        remaining = memoryview(payload)
        while remaining:
            written = os.write(fd, remaining)
            if written == 0:
                raise OSError("short write")
            remaining = remaining[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def append_terminal_observation(state_dir, corner, observation, *, recorded_at,
                                max_bytes=MAX_ACTIVE_BYTES) -> bool:
    """Record one terminal adapter observation once; return whether a row was appended.

    Rows without a valid start/end pair are skipped: they cannot measure
    occupancy. A request id is retained when the adapter has one, but the exact
    interval itself is enough to suppress duplicate observations of a terminal
    state. The caller treats logging as best-effort auxiliary
    evidence, so this function is intentionally small and side-effect free apart
    from the JSONL append/rotation.
    """
    if not isinstance(corner, str) or not corner or not isinstance(observation, dict):
        return False
    outcome = observation.get("status") or observation.get("outcome")
    if outcome not in TERMINAL_OUTCOMES:
        return False
    started = parse_timestamp(observation.get("started_at"))
    ended = parse_timestamp(observation.get("ended_at"))
    if ended is None:
        ended = parse_timestamp(observation.get("completed_at"))
    request_id = observation.get("rotation_request_id") or observation.get("request_id")
    if started is None or ended is None or ended < started:
        return False
    if not isinstance(request_id, str) or not request_id:
        request_id = None
    key = (corner, started, ended)
    if key in _logged_keys(state_dir):
        return False
    stamp = parse_timestamp(recorded_at)
    row = {
        "schema_version": SCHEMA_VERSION,
        "corner": corner,
        "request_id": request_id,
        "started_at": started,
        "ended_at": ended,
        "outcome": outcome,
        "source": "adapter-state",
        "recorded_at": stamp if stamp is not None else ended,
    }
    _append_row(state_dir, row, max_bytes=max_bytes)
    return True
