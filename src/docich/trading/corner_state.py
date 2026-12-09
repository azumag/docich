"""Shared read-only selection of the active PAPER corner state.

The scheduled and manual runners intentionally use separate state files.  The
dashboard must treat them as two writers of the same broadcast session while
falling back safely when either JSON file is absent or malformed.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

SCHEDULED_STATE_FILE = "paper_corner.json"
MANUAL_STATE_FILE = "paper_corner_manual.json"


def _read_state(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _finite(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _progress_at(state: dict) -> float:
    for key in ("last_progress_at", "started_at"):
        value = _finite(state.get(key))
        if value is not None:
            return value
    return 0.0


def _with_safe_display_mode(state: dict, *, active: bool) -> dict:
    out = dict(state)
    if not active or out.get("display_mode") not in ("paper", "live"):
        out["display_mode"] = "paper"
    return out


def effective_corner_state(trading_dir: Path) -> dict:
    """Return the state that currently owns the broadcast dashboard.

    Active manual and scheduled runs win over terminal state.  When both are
    active, the newest progress timestamp owns the screen; a tie prefers the
    operator-initiated manual run.  Terminal state is always projected as
    ``display_mode == "paper"`` so a finished LIVE corner cannot leave the red
    LIVE theme behind.
    """
    root = Path(trading_dir).parent
    scheduled = _read_state(root / SCHEDULED_STATE_FILE)
    manual = _read_state(root / MANUAL_STATE_FILE)
    candidates = [
        (scheduled, 0),
        (manual, 1),
    ]
    active = [(state, preference) for state, preference in candidates
              if state is not None and state.get("status") == "active"]
    if active:
        state, _preference = max(active, key=lambda item: (_progress_at(item[0]), item[1]))
        return _with_safe_display_mode(state, active=True)

    fallback = scheduled if scheduled is not None else manual
    if fallback is None:
        return {}
    return _with_safe_display_mode(fallback, active=False)
