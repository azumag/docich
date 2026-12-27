"""Durable rotation tuning written by viewer polls.

The tuning file lives beside the rotation ledger and is deliberately bounded
and optional: deleting it returns rotation to the values in the TOML config.
Only two kinds of adjustment are supported:

* per-duration-class post-corner gap overrides (minutes, 5..60)
* popular-corner boosts (cooldown and post-corner gap factors). Boosts are
  permanent: they stay active until the next popular poll replaces them or
  the tuning file is edited (2026-12-27 owner decision). Entries written by
  the old format keep their finite ``until`` and still expire.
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
BOOST_COOLDOWN_FACTOR = 0.5
BOOST_GAP_FACTOR = 0.5
MAX_BOOSTS = 32


def path(g) -> Path:
    return Path(g.state_dir) / FILE


def _finite(value):
    return type(value) in (int, float) and not isinstance(value, bool) and math.isfinite(value)


def clamp_gap_minutes(value: float) -> float:
    return min(GAP_MAX_MINUTES, max(GAP_MIN_MINUTES, float(value)))


def normalize(raw) -> dict:
    """Return a validated tuning dict, or an empty tuning on bad input."""
    empty = {"schema": SCHEMA, "updated_at": 0.0, "gaps": {}, "boosts": {}}
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        return empty
    gaps = {}
    raw_gaps = raw.get("gaps")
    if isinstance(raw_gaps, dict):
        for duration_class in DURATION_CLASSES:
            value = raw_gaps.get(duration_class)
            if _finite(value) and GAP_MIN_MINUTES <= float(value) <= GAP_MAX_MINUTES:
                gaps[duration_class] = float(value)
    boosts = {}
    raw_boosts = raw.get("boosts")
    if isinstance(raw_boosts, dict):
        for corner, boost in list(raw_boosts.items())[:MAX_BOOSTS]:
            if (not isinstance(corner, str) or not corner or len(corner) > 128
                    or not isinstance(boost, dict)):
                continue
            until = boost.get("until")
            cooldown_factor = boost.get("cooldown_factor", 1.0)
            gap_factor = boost.get("gap_factor", 1.0)
            if ((until is not None and not _finite(until))
                    or not _finite(cooldown_factor) or not 0 < float(cooldown_factor) <= 1.0
                    or not _finite(gap_factor) or not 0 < float(gap_factor) <= 1.0):
                continue
            boosts[corner] = {
                "until": None if until is None else float(until),
                "cooldown_factor": float(cooldown_factor),
                "gap_factor": float(gap_factor),
                "source": str(boost.get("source") or "poll")[:32],
                "at": float(boost["at"]) if _finite(boost.get("at")) else 0.0,
            }
    updated_at = raw.get("updated_at")
    return {
        "schema": SCHEMA,
        "updated_at": float(updated_at) if _finite(updated_at) else 0.0,
        "gaps": gaps,
        "boosts": boosts,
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


def active_boosts(tuning: dict, now: float) -> dict:
    boosts = tuning.get("boosts") if isinstance(tuning, dict) else None
    if not isinstance(boosts, dict):
        return {}
    return {
        corner: boost for corner, boost in boosts.items()
        if isinstance(boost, dict)
        and (boost.get("until") is None or boost.get("until", 0) > now)
    }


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


def apply_boost(g, corner_id: str, now: float) -> dict:
    tuning = read(g)
    boosts = {
        corner: boost for corner, boost in tuning["boosts"].items()
        if isinstance(boost, dict)
        and (boost.get("until") is None or boost.get("until", 0) > now)
        # 人気アンケート由来のブーストは常に最新の勝者1件だけを残す。
        and (corner == corner_id or boost.get("source") != "popular")
    }
    boosts[corner_id] = {
        # 期限なし — 次の人気アンケート結果または手動解除まで有効。
        "until": None,
        "cooldown_factor": BOOST_COOLDOWN_FACTOR,
        "gap_factor": BOOST_GAP_FACTOR,
        "source": "popular",
        "at": float(now),
    }
    if len(boosts) > MAX_BOOSTS:
        ordered = sorted(
            boosts.items(),
            key=lambda item: (
                float("inf") if item[1].get("until") is None else item[1]["until"],
                item[1].get("at", 0)),
            reverse=True)
        boosts = dict(ordered[:MAX_BOOSTS])
    tuning["boosts"] = boosts
    tuning["updated_at"] = float(now)
    return write(g, tuning)
