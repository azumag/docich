"""Durable rotation tuning written by viewer polls.

The tuning file lives beside the rotation ledger and is deliberately bounded
and optional: deleting it returns rotation to the values in the TOML config.
Only two kinds of adjustment are supported:

* per-duration-class post-corner gap overrides (minutes, 5..60)
* popular-poll losses. Every corner that was offered and not chosen gains one
  loss, and each loss adds one more base cooldown to its rolling cooldown.
  There is no upper bound; winning a poll clears the corner's own losses
  (2026-12-30 owner decision). Losses never expire by themselves.

The earlier ``boosts`` map (a shortened cooldown for the winner) is ignored.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .game_switch import atomic_write_json

FILE = "corner_tuning.json"
SCHEMA = 1
MAX_BYTES = 16 * 1024
DURATION_CLASSES = ("very_short", "short", "medium", "long")
GAP_MIN_MINUTES = 5.0
GAP_MAX_MINUTES = 60.0
MAX_LOSS_CORNERS = 128


def path(g) -> Path:
    return Path(g.state_dir) / FILE


def _finite(value):
    return type(value) in (int, float) and not isinstance(value, bool) and math.isfinite(value)


def clamp_gap_minutes(value: float) -> float:
    return min(GAP_MAX_MINUTES, max(GAP_MIN_MINUTES, float(value)))


def normalize(raw) -> dict:
    """Return a validated tuning dict, or an empty tuning on bad input."""
    empty = {"schema": SCHEMA, "updated_at": 0.0, "gaps": {}, "losses": {}}
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        return empty
    gaps = {}
    raw_gaps = raw.get("gaps")
    if isinstance(raw_gaps, dict):
        for duration_class in DURATION_CLASSES:
            value = raw_gaps.get(duration_class)
            if _finite(value) and GAP_MIN_MINUTES <= float(value) <= GAP_MAX_MINUTES:
                gaps[duration_class] = float(value)
    losses = {}
    raw_losses = raw.get("losses")
    if isinstance(raw_losses, dict):
        for corner, count in list(raw_losses.items())[:MAX_LOSS_CORNERS]:
            if (isinstance(corner, str) and corner and len(corner) <= 128
                    and type(count) is int and count > 0):
                losses[corner] = count
    updated_at = raw.get("updated_at")
    return {
        "schema": SCHEMA,
        "updated_at": float(updated_at) if _finite(updated_at) else 0.0,
        "gaps": gaps,
        "losses": losses,
    }


def read(g) -> dict:
    target = path(g)
    try:
        if target.is_symlink() or not target.is_file() or target.stat().st_size > MAX_BYTES:
            return normalize(None)
        return normalize(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, ValueError, UnicodeError):
        return normalize(None)


def write(g, tuning: dict) -> dict:
    clean = normalize(tuning)
    atomic_write_json(path(g), clean)
    return clean


def gap_overrides_seconds(g) -> dict:
    """Overrides in seconds keyed by duration class (only tuned classes)."""
    return {
        duration_class: minutes * 60.0
        for duration_class, minutes in read(g)["gaps"].items()
    }


def cooldown_for(tuning: dict, corner_id: str, base_seconds: float) -> float:
    """Rolling cooldown: one base cooldown plus one more per lost poll."""
    return max(0.0, float(base_seconds)) * (1 + tuning["losses"].get(corner_id, 0))


def apply_gap_delta(g, delta_minutes: int, now: float, base_gaps: dict) -> dict:
    """Adjust all known gap classes together; return the new gap map."""
    tuning = read(g)
    gaps = dict(tuning["gaps"])
    for duration_class in DURATION_CLASSES:
        if duration_class in gaps:
            base = gaps[duration_class]
        else:
            base = base_gaps.get(duration_class)
            if not _finite(base):
                continue
        gaps[duration_class] = clamp_gap_minutes(float(base) + float(delta_minutes))
    tuning["gaps"] = gaps
    tuning["updated_at"] = float(now)
    return write(g, tuning)


def apply_popular_result(g, winner: str, losers, now: float) -> dict:
    """Clear the winner's losses and add one to every other offered corner."""
    tuning = read(g)
    losses = dict(tuning["losses"])
    losses.pop(winner, None)
    for corner in dict.fromkeys(losers):
        if corner != winner:
            losses[corner] = losses.get(corner, 0) + 1
    tuning["losses"] = losses
    tuning["updated_at"] = float(now)
    return write(g, tuning)
