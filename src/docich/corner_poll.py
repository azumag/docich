"""Viewer survey planning and rotation tuning for the 12-hour Twitch poll.

The existing Soren poll worker creates the actual Twitch poll, announces it
and writes its result to ``tmp/history/polls.jsonl``.  This module only keeps
a small durable plan for the next poll and applies the result:

* ``popular``: ask which eligible corner viewers want to see more often; the
  offered corner without a single vote has its cooldown extended,
  cumulatively, and any corner with at least one vote returns to the base.
* ``interval``: ask whether the corner gaps should be 5 minutes shorter,
  unchanged or 5 minutes longer; a strict majority moves every known
  ``*_gap_minutes`` value together within 5..60 minutes.
* ``casual``: no rotation effect (the worker's existing AI question).

The plan is mirrored to Soren's ``tmp/state/corner_poll_plan.json`` for the
poll worker.  All failures stay inside this module: rotation must keep
working even when the plan file or history is unreadable.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import random
import time

from . import corner_tuning
from .game_switch import atomic_write_json
from .trading.soren_output import resolve_soren_root

SCHEMA = 1
FILE = "corner_poll.json"
PLAN_NAME = "corner_poll_plan.json"
HISTORY_NAME = "polls.jsonl"
KINDS = ("casual", "popular", "interval")
DEFAULT_CYCLE = ("casual", "popular", "casual", "interval")
QUESTION_POPULAR = "また見たいコーナーは？"
QUESTION_INTERVAL = "コーナーの間隔は？"
INTERVAL_LABELS = ("5分短く", "今のまま", "5分長く")
INTERVAL_VALUES = (-5, 0, 5)
TITLE_MAX_CHARS = 60
CHOICE_MAX_CHARS = 25
MIN_CHOICES = 2
MAX_CHOICES = 5
POPULAR_CANDIDATES = 4
MAX_STATE_BYTES = 64 * 1024
MAX_HISTORY_BYTES = 1024 * 1024
MAX_HISTORY_ROWS = 64
ENV_ENABLED = "DOCICH_CORNER_POLL"
ENV_KINDS = "DOCICH_CORNER_POLL_KINDS"


def state_path(g) -> Path:
    return Path(g.state_dir) / FILE


def plan_path(g) -> Path:
    return resolve_soren_root(g) / "tmp" / "state" / PLAN_NAME


def history_path(g) -> Path:
    return resolve_soren_root(g) / "tmp" / "history" / HISTORY_NAME


def _finite(value):
    return type(value) in (int, float) and not isinstance(value, bool) and math.isfinite(value)


def _now(value):
    return float(value) if _finite(value) else time.time()


def _cycle():
    raw = os.environ.get(ENV_KINDS, "")
    if raw.strip():
        kinds = tuple(item.strip() for item in raw.split(",") if item.strip() in KINDS)
        if kinds:
            return kinds
    return DEFAULT_CYCLE


def _empty_state(now):
    return {
        "schema": SCHEMA,
        "next_sequence": 1,
        "cycle_index": 0,
        "last_applied_sequence": 0,
        "plan": None,
        "history": [],
        "updated_at": float(now),
    }


def _normalize_plan(plan):
    if not isinstance(plan, dict) or plan.get("schema") != SCHEMA:
        return None
    sequence = plan.get("sequence")
    kind = plan.get("kind")
    if type(sequence) is not int or sequence < 1 or kind not in KINDS:
        return None
    created_at = plan.get("created_at")
    created_at = float(created_at) if _finite(created_at) else 0.0
    if kind == "casual":
        return {
            "schema": SCHEMA, "sequence": sequence, "kind": "casual",
            "title": None, "choices": [], "values": [],
            "created_at": created_at,
        }
    title = plan.get("title")
    choices = plan.get("choices")
    values = plan.get("values")
    if (not isinstance(title, str) or not title.strip()
            or len(title) > TITLE_MAX_CHARS
            or not isinstance(choices, list) or not isinstance(values, list)
            or len(choices) != len(values)
            or not MIN_CHOICES <= len(choices) <= MAX_CHOICES):
        return None
    clean_choices = []
    for choice in choices:
        if not isinstance(choice, str) or not choice.strip() or len(choice) > CHOICE_MAX_CHARS:
            return None
        clean_choices.append(choice)
    if len(set(clean_choices)) != len(clean_choices):
        return None
    return {
        "schema": SCHEMA, "sequence": sequence, "kind": kind,
        "title": title, "choices": clean_choices, "values": list(values),
        "created_at": created_at,
    }


def _load_state(g):
    target = state_path(g)
    try:
        if target.is_symlink() or not target.is_file() or target.stat().st_size > MAX_STATE_BYTES:
            return {}
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        return {}
    state = _empty_state(_now(raw.get("updated_at")))
    for key in ("next_sequence", "cycle_index", "last_applied_sequence"):
        value = raw.get(key)
        if type(value) is int and value >= 0:
            state[key] = value
    state["next_sequence"] = max(1, state["next_sequence"])
    plan = _normalize_plan(raw.get("plan"))
    state["plan"] = plan
    history = raw.get("history")
    if isinstance(history, list):
        state["history"] = [row for row in history if isinstance(row, dict)][-MAX_HISTORY_ROWS:]
    return state


def _save_state(g, state):
    atomic_write_json(state_path(g), state)


def _candidate_corners(g, eligible=None):
    from .corner_catalog import load_catalog
    from .corner_notice import corner_label

    catalog = {corner.id: corner for corner in load_catalog(g)}
    if eligible is None:
        ids = []
        for corner in catalog.values():
            if not corner.enabled or corner.paused or corner.manual_only:
                continue
            if (Path(g.state_dir) / "corners" / f"{corner.id}.paused").exists():
                continue
            ids.append(corner.id)
    else:
        ids = [corner_id for corner_id in eligible if corner_id in catalog]
    result = []
    seen_labels = set()
    for corner_id in sorted(set(ids)):
        label = " ".join(str(corner_label(corner_id)).split())[:CHOICE_MAX_CHARS]
        if not label or label in seen_labels:
            continue
        seen_labels.add(label)
        result.append((corner_id, label))
    return result


def _build_plan(g, sequence, kind, now, eligible=None):
    if kind == "popular":
        candidates = _candidate_corners(g, eligible)
        if len(candidates) < MIN_CHOICES:
            kind = "casual"
        else:
            picked = random.Random(sequence).sample(
                candidates, k=min(POPULAR_CANDIDATES, len(candidates)))
            return {
                "schema": SCHEMA, "sequence": sequence, "kind": "popular",
                "title": QUESTION_POPULAR,
                "choices": [label for _corner, label in picked],
                "values": [corner for corner, _label in picked],
                "created_at": float(now),
            }
    if kind == "interval":
        return {
            "schema": SCHEMA, "sequence": sequence, "kind": "interval",
            "title": QUESTION_INTERVAL,
            "choices": list(INTERVAL_LABELS),
            "values": list(INTERVAL_VALUES),
            "created_at": float(now),
        }
    return {
        "schema": SCHEMA, "sequence": sequence, "kind": "casual",
        "title": None, "choices": [], "values": [],
        "created_at": float(now),
    }


def _write_plan(g, plan):
    target = plan_path(g)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    atomic_write_json(target, plan)


def _read_history(g):
    target = history_path(g)
    try:
        if target.is_symlink() or not target.is_file():
            return []
        with target.open("rb") as stream:
            size = target.stat().st_size
            if size > MAX_HISTORY_BYTES:
                stream.seek(size - MAX_HISTORY_BYTES)
            data = stream.read().decode("utf-8", "ignore")
    except OSError:
        return []
    entries = []
    for line in data.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def _votes_and_values(entry):
    poll = entry.get("poll")
    choices = poll.get("choices") if isinstance(poll, dict) else None
    values = entry.get("choice_values")
    if not isinstance(choices, list) or not isinstance(values, list):
        return None, None
    if len(choices) != len(values) or not MIN_CHOICES <= len(choices) <= MAX_CHOICES:
        return None, None
    votes = []
    for choice in choices:
        value = choice.get("votes") if isinstance(choice, dict) else None
        if type(value) is not int or value < 0:
            return None, None
        votes.append(value)
    return votes, values


def _base_gaps(g):
    from .corner_catalog import rotation_config

    raw = rotation_config(g)
    interval = raw.get("interval_minutes")
    gaps = {}
    for duration_class in corner_tuning.DURATION_CLASSES:
        value = raw.get(f"{duration_class}_gap_minutes")
        if _finite(value) and float(value) > 0:
            gaps[duration_class] = float(value)
        elif _finite(interval) and float(interval) > 0:
            factor = {"very_short": 0.25, "short": 0.5}.get(duration_class, 1.0)
            gaps[duration_class] = float(interval) * factor
    return gaps


def _apply_entry(g, entry, now):
    kind = entry.get("kind")
    if kind not in KINDS:
        return None
    votes, values = _votes_and_values(entry)
    if votes is None or values is None:
        return {"kind": kind, "applied": False, "reason": "invalid_result"}
    total = sum(votes)
    if total <= 0:
        return {"kind": kind, "applied": False, "reason": "no_votes", "votes": votes}
    if kind == "popular":
        # Every choice is judged on its own votes, so a tie still counts.
        from .corner_catalog import load_catalog
        catalog = {corner.id for corner in load_catalog(g)}
        known = [(value, count) for value, count in zip(values, votes)
                 if isinstance(value, str) and value in catalog]
        if not known:
            return {"kind": kind, "applied": False, "reason": "unknown_corner", "votes": votes}
        voted = [corner for corner, count in known if count > 0]
        unvoted = [corner for corner, count in known if count == 0]
        tuning = corner_tuning.apply_popular_result(g, voted, unvoted, now)
        return {
            "kind": kind, "applied": True, "voted": voted, "votes": votes,
            "losses": {corner: tuning["losses"][corner] for corner in unvoted},
        }
    top = max(votes)
    top_indexes = [index for index, value in enumerate(votes) if value == top]
    if len(top_indexes) != 1:
        return {"kind": kind, "applied": False, "reason": "tie", "votes": votes}
    winner = top_indexes[0]
    if kind == "interval":
        if top * 2 <= total:
            return {"kind": kind, "applied": False, "reason": "no_majority", "votes": votes}
        delta = values[winner]
        if delta not in INTERVAL_VALUES:
            return {"kind": kind, "applied": False, "reason": "invalid_delta", "votes": votes}
        if delta == 0:
            return {"kind": kind, "applied": False, "reason": "unchanged", "votes": votes}
        tuning = corner_tuning.apply_gap_delta(g, int(delta), now, _base_gaps(g))
        return {
            "kind": kind, "applied": True, "delta_minutes": int(delta),
            "gaps": dict(tuning["gaps"]), "votes": votes,
        }
    return {"kind": kind, "applied": False, "reason": "no_effect", "votes": votes}


def tick(g, *, now=None, eligible=None):
    """Apply completed planned polls and keep the next plan available."""
    try:
        if os.environ.get(ENV_ENABLED, "1") == "0":
            return {"status": "disabled"}
        from .corner_catalog import rotation_enabled
        if not rotation_enabled(g):
            return {"status": "rotation-disabled"}
        now = _now(now)
        state = _load_state(g)
        if not state:
            state = _empty_state(now)
        changed = False
        applied = []
        entries = _read_history(g)
        planned = []
        for entry in entries:
            sequence = entry.get("plan_sequence")
            if (type(sequence) is not int or sequence <= state["last_applied_sequence"]
                    or entry.get("kind") not in KINDS):
                continue
            planned.append((sequence, entry))
        for sequence, entry in sorted(planned, key=lambda item: item[0]):
            summary = _apply_entry(g, entry, now)
            if summary is not None:
                applied.append({**summary, "sequence": sequence})
            state["last_applied_sequence"] = max(state["last_applied_sequence"], sequence)
            changed = True
        if changed:
            state["history"] = (state["history"] + applied)[-MAX_HISTORY_ROWS:]
        plan = state.get("plan")
        if plan is None or plan["sequence"] <= state["last_applied_sequence"]:
            cycle = _cycle()
            sequence = max(state["next_sequence"], state["last_applied_sequence"] + 1)
            kind = cycle[state["cycle_index"] % len(cycle)]
            plan = _build_plan(g, sequence, kind, now, eligible)
            state["plan"] = plan
            state["next_sequence"] = sequence + 1
            state["cycle_index"] = (state["cycle_index"] + 1) % len(cycle)
            changed = True
        _write_plan(g, plan)
        if changed:
            state["updated_at"] = now
            _save_state(g, state)
        return {
            "status": "ok",
            "plan": {"sequence": plan["sequence"], "kind": plan["kind"]},
            "applied": applied,
        }
    except Exception as exc:
        return {"status": "error", "error": type(exc).__name__}
