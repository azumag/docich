"""Bounded per-topic selection history for the 見聞コーナー parent.

The shared ``new_corner.json`` owner file is rewritten by the concrete topic
(and also by independent new-corner adapters), so it cannot retain a durable
per-topic selection ordering.  This small sibling ledger is not content or
model output: it maps fixed catalog view ids to the epoch time and monotonic
sequence at which topic selection was confirmed.  Selection order intentionally
updates before the corner starts, because otherwise a topic whose generation
always fails would remain the oldest candidate forever and block every other
topic.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .game_switch import atomic_write_json

FILE = "kenbun_topic_history.json"
SCHEMA = 1
MAX_BYTES = 4096
MAX_TOPIC_ROWS = 32
# 2100-01-01. A far-future finite bound rejects corrupt floating values while
# leaving ordinary clock differences untouched.
MAX_EPOCH = 4102444800.0


class KenbunTopicHistoryError(RuntimeError):
    pass


def path(g) -> Path:
    return Path(g.state_dir) / FILE


def _valid_game_set(valid_games) -> frozenset[str]:
    if not valid_games or any(not isinstance(game, str) or not game for game in valid_games):
        raise KenbunTopicHistoryError("invalid kenbun topic catalog")
    return frozenset(valid_games)


def load(g, valid_games) -> dict[str, dict[str, float | int]]:
    """Read validated last-selection records for catalog topics only."""
    valid = _valid_game_set(valid_games)
    target = path(g)
    try:
        if not target.exists():
            return {}
        if target.is_symlink() or not target.is_file() or target.stat().st_size > MAX_BYTES:
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise KenbunTopicHistoryError("invalid kenbun topic history") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != SCHEMA:
        raise KenbunTopicHistoryError("invalid kenbun topic history")
    rows = raw.get("topics")
    if not isinstance(rows, dict) or len(rows) > MAX_TOPIC_ROWS:
        raise KenbunTopicHistoryError("invalid kenbun topic history")
    result: dict[str, dict[str, float | int]] = {}
    for game in valid:
        value = rows.get(game)
        if value is None:
            continue
        if not isinstance(value, dict) or not set(value) <= {"at", "sequence"}:
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        at = value.get("at")
        sequence = value.get("sequence")
        if (type(at) not in (int, float) or isinstance(at, bool)
                or not math.isfinite(float(at)) or not 0.0 <= float(at) <= MAX_EPOCH):
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        if type(sequence) is not int or isinstance(sequence, bool) or not 0 <= sequence <= 2**53:
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        result[game] = {"at": float(at), "sequence": sequence}
    return result


def record_use(g, valid_games, game: str, used_at: float) -> None:
    """Atomically mark ``game`` as the newest confirmed topic selection."""
    valid = _valid_game_set(valid_games)
    if game not in valid:
        raise KenbunTopicHistoryError("kenbun topic is outside the catalog")
    if (type(used_at) not in (int, float) or isinstance(used_at, bool)
            or not math.isfinite(float(used_at)) or not 0.0 <= float(used_at) <= MAX_EPOCH):
        raise KenbunTopicHistoryError("invalid kenbun topic selection time")
    rows = load(g, valid)
    sequence = max((row["sequence"] for row in rows.values()), default=-1) + 1
    if sequence > 2**53:
        raise KenbunTopicHistoryError("kenbun topic history sequence is exhausted")
    rows[game] = {"at": float(used_at), "sequence": sequence}
    payload = {
        "schema_version": SCHEMA,
        "topics": {name: rows[name] for name in sorted(rows) if name in valid},
    }
    try:
        atomic_write_json(path(g), payload)
    except (OSError, TypeError, ValueError) as exc:
        raise KenbunTopicHistoryError("kenbun topic history could not be written") from exc
