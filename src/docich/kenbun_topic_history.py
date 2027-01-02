"""Bounded per-topic selection history for the 見聞コーナー parent.

The shared ``new_corner.json`` owner file is rewritten by the concrete topic
(and also by independent new-corner adapters), so it cannot retain a durable
per-topic selection ordering.  This small sibling ledger is not content or
model output: it maps fixed catalog view ids to the epoch time and monotonic
sequence at which topic selection was confirmed.  Selection order intentionally
updates before the corner starts, because otherwise a topic whose generation
always fails would remain the oldest candidate forever and block every other
topic.  A separate top-level completion map records only the newest owner-state
completion proof, so selection time can never be misread as broadcast evidence.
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


def _valid_epoch(value) -> bool:
    if type(value) not in (int, float) or isinstance(value, bool):
        return False
    # Huge JSON integers must fail validation without raising while converting
    # to float; ordinary int/float comparison handles them exactly.
    return 0.0 <= value <= MAX_EPOCH and (not isinstance(value, float) or math.isfinite(value))


def load(g, valid_games) -> dict[str, dict[str, float | int]]:
    """Read validated last-selection/completion records for catalog topics only."""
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
    completions = raw.get("completions", {})
    if not isinstance(completions, dict) or len(completions) > MAX_TOPIC_ROWS:
        raise KenbunTopicHistoryError("invalid kenbun topic history")
    result: dict[str, dict[str, float | int]] = {}
    for game in valid:
        value = rows.get(game)
        if value is None:
            continue
        # Completion evidence deliberately lives in the separate top-level
        # ``completions`` map.  The pre-completion deployed loader rejected
        # unknown keys inside selection rows but always ignored additional
        # top-level metadata, so this shape remains readable if production is
        # rolled back while evidence exists.
        if not isinstance(value, dict) or not set(value) <= {"at", "sequence"}:
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        at = value.get("at")
        sequence = value.get("sequence")
        if not _valid_epoch(at):
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        if type(sequence) is not int or isinstance(sequence, bool) or not 0 <= sequence <= 2**53:
            raise KenbunTopicHistoryError("invalid kenbun topic history")
        row = {"at": float(at), "sequence": sequence}
        completed_at = completions.get(game)
        if completed_at is not None:
            if not _valid_epoch(completed_at):
                raise KenbunTopicHistoryError("invalid kenbun topic history")
            row["completed_at"] = float(completed_at)
        result[game] = row
    return result


def _payload(rows, valid):
    """Serialize selection rows with completion evidence outside those rows."""
    selected = {}
    completions = {}
    for name in sorted(rows):
        if name not in valid:
            continue
        row = rows[name]
        selected[name] = {"at": row["at"], "sequence": row["sequence"]}
        if "completed_at" in row:
            completions[name] = row["completed_at"]
    payload = {"schema_version": SCHEMA, "topics": selected}
    if completions:
        payload["completions"] = completions
    return payload


def record_use(g, valid_games, game: str, used_at: float) -> None:
    """Atomically mark ``game`` as the newest confirmed topic selection."""
    valid = _valid_game_set(valid_games)
    if game not in valid:
        raise KenbunTopicHistoryError("kenbun topic is outside the catalog")
    if not _valid_epoch(used_at):
        raise KenbunTopicHistoryError("invalid kenbun topic selection time")
    rows = load(g, valid)
    sequence = max((row["sequence"] for row in rows.values()), default=-1) + 1
    if sequence > 2**53:
        raise KenbunTopicHistoryError("kenbun topic history sequence is exhausted")
    row = {"at": float(used_at), "sequence": sequence}
    previous_completed_at = rows.get(game, {}).get("completed_at")
    if previous_completed_at is not None:
        # A new selection starts a new attempt; it does not erase proof that an
        # earlier attempt completed.  Keeping the field here is what lets the
        # diagnostics distinguish "selected but never finished" from "finished
        # before and currently selected again".
        row["completed_at"] = previous_completed_at
    rows[game] = row
    payload = _payload(rows, valid)
    try:
        atomic_write_json(path(g), payload)
    except (OSError, TypeError, ValueError) as exc:
        raise KenbunTopicHistoryError("kenbun topic history could not be written") from exc


def record_completion(g, valid_games, game: str, completed_at: float | int) -> None:
    """Atomically keep the newest proven completion time for one topic.

    Selection rows are the fairness input and remain mandatory.  Completion is
    separate evidence: a topic may be selected and then fail generation or the
    game switch, so ``at`` must never be reinterpreted as proof that the view
    reached the broadcast.  Only a later completion moves the field forward;
    retrying an already completed request therefore cannot rewrite history.
    """
    valid = _valid_game_set(valid_games)
    if game not in valid:
        raise KenbunTopicHistoryError("kenbun topic is outside the catalog")
    if not _valid_epoch(completed_at):
        raise KenbunTopicHistoryError("invalid kenbun topic completion time")
    rows = load(g, valid)
    row = rows.get(game)
    if row is None:
        # Every new selection is recorded before generation starts.  A missing
        # row here means the evidence belongs to a pre-history legacy owner (or
        # to a manually written state file), not to a confirmed selection; do
        # not fabricate the fairness row that the selector depends on.
        raise KenbunTopicHistoryError("kenbun topic completion has no selection row")
    if float(completed_at) <= float(row.get("completed_at", -1.0)):
        return
    row["completed_at"] = float(completed_at)
    payload = _payload(rows, valid)
    try:
        atomic_write_json(path(g), payload)
    except (OSError, TypeError, ValueError) as exc:
        raise KenbunTopicHistoryError("kenbun topic history could not be written") from exc
