"""Viewer ``!timetable`` command ingress.

This module deliberately reads only the public ``timetable.json`` projection.
It never opens the rotation ledger or the rotation lock, so a long-running
corner cannot block chat ingestion.  Rate limiting is claimed before the
best-effort queue enqueue; a failed send is not retried within the cooldown.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import time

from .corner_timetable import (
    REMAINING_CONTINUATION,
    REMAINING_HEADING,
    UNAVAILABLE_TEXT,
    explanation_text,
    read_projection,
    schedule_chunks,
    validate_chat_part,
)
from .game_switch import atomic_write_json

COMMAND = "!timetable"
STATE_FILE = "corner_timetable_reply.json"
LOCK_FILE = "locks/corner-timetable-reply.lock"
SCHEMA = 1
COOLDOWN_SECONDS = 120.0
SEEN_TTL_SECONDS = 600.0
SEEN_LIMIT = 64


def is_command(text) -> bool:
    return isinstance(text, str) and text == COMMAND


def _state_path(state_dir) -> Path:
    return Path(state_dir) / STATE_FILE


def _lock_path(state_dir) -> Path:
    return Path(state_dir) / LOCK_FILE


@contextmanager
def _locked(state_dir):
    path = _lock_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a+", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _valid_time(value) -> bool:
    return type(value) in (int, float) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _read_state(state_dir) -> dict:
    path = _state_path(state_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": SCHEMA, "last_reply_at": None, "counter": 0, "seen": {}}
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError("timetable reply state is unreadable") from exc
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise ValueError("invalid timetable reply state")
    last = raw.get("last_reply_at")
    counter = raw.get("counter")
    seen = raw.get("seen")
    if ((last is not None and not _valid_time(last))
            or type(counter) is not int or isinstance(counter, bool) or not 0 <= counter < 10**9
            or not isinstance(seen, dict) or len(seen) > SEEN_LIMIT):
        raise ValueError("invalid timetable reply state")
    clean_seen = {}
    for key, at in seen.items():
        if (not isinstance(key, str) or len(key) != 64
                or any(ch not in "0123456789abcdef" for ch in key)
                or not _valid_time(at)):
            raise ValueError("invalid timetable reply dedup state")
        clean_seen[key] = float(at)
    return {
        "schema": SCHEMA,
        "last_reply_at": None if last is None else float(last),
        "counter": counter,
        "seen": clean_seen,
    }


def _write_state(state_dir, state) -> None:
    atomic_write_json(_state_path(state_dir), state)


def _claim(state_dir, msg_id, now) -> tuple[str, int]:
    """Atomically claim the global cooldown; never mutate caller-visible text."""
    with _locked(state_dir) as acquired:
        if not acquired:
            return "busy", 0
        state = _read_state(state_dir)
        seen = {
            key: at for key, at in state["seen"].items()
            if now - at <= SEEN_TTL_SECONDS
        }
        digest = None
        if isinstance(msg_id, str) and msg_id:
            digest = hashlib.sha256(msg_id.encode("utf-8")).hexdigest()
            if digest in seen:
                return "duplicate", 0
        last = state["last_reply_at"]
        if last is not None:
            if now < last:
                return "clock-regressed", 0
            if now - last < COOLDOWN_SECONDS:
                return "cooldown", 0
        counter = (state["counter"] + 1) % 10**9
        if digest is not None:
            seen[digest] = float(now)
            while len(seen) > SEEN_LIMIT:
                oldest = min(seen, key=lambda key: seen[key])
                del seen[oldest]
        state.update(last_reply_at=float(now), counter=counter, seen=seen)
        _write_state(state_dir, state)
        return "accepted", counter


def _production_sender():
    if os.environ.get("DOCICH_DISABLE_TIMETABLE_CHAT") == "1":
        return lambda text, delivery_key: None
    from .config import load_global
    from .trading.soren_output import enqueue_chat

    root = Path(__file__).resolve().parents[2]
    g = load_global(root, root / "config/docich.soren-live.toml")

    def send(text, delivery_key):
        enqueue_chat(g, text, source="corner-timetable", delivery_key=delivery_key)

    return send


def handle_chat(state_dir, *, text, msg_id=None, clock=time.time, sender=None) -> dict | None:
    """Handle one exact command, returning a fixed bounded status dict.

    The command is best-effort by design: every external failure is collapsed
    into a fixed status so the caller's chat-inbox append can continue.
    """
    if not is_command(text):
        return None
    try:
        now = float(clock())
        if not math.isfinite(now) or now < 0:
            return {"status": "error"}
        claim, counter = _claim(state_dir, msg_id, now)
        if claim != "accepted":
            return {"status": claim}
        projection = read_projection(state_dir)
        entries = projection.get("corners") if projection is not None else []
        if entries:
            parts = schedule_chunks(
                entries,
                heading=REMAINING_HEADING,
                continuation=REMAINING_CONTINUATION,
            )
        else:
            parts = [UNAVAILABLE_TEXT]
        parts.append(explanation_text(now))
        parts = [validate_chat_part(part) for part in parts]
        if sender is None:
            sender = _production_sender()
        failed = False
        for index, part in enumerate(parts, start=1):
            try:
                sender(part, f"corner-timetable:reply:{counter}:{index}")
            except Exception:
                failed = True
                break
        return {"status": "send-failed" if failed else "replied", "parts": len(parts)}
    except Exception:
        return {"status": "error"}
