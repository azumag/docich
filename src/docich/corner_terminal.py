"""Read-only terminal observations shared by scheduling and slot ownership."""
import datetime as dt
import json
import math
import os
from pathlib import Path

from .game_switch import GameSwitchStore


def _bounded_timestamp(value):
    """Finite non-negative epoch seconds, or None for anything else."""
    if isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value)
        except (ValueError, OverflowError, OSError):
            return None
        if parsed.tzinfo is None:
            return None
        try:
            value = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def failed_improvement_is_terminal(status, state):
    """Whether a ``failed`` improvement record proves its child already exited.

    The detached improvement child writes ``running`` before its work and a
    terminal record before it exits while it holds the single-flight lock.  A
    ``failed`` record that is fresh for this corner run is therefore durable
    terminal evidence once the caller has observed a free lock.  Missing,
    stale, malformed or recovery-required records stay fail-closed: a
    SIGKILLed child leaves ``running`` metadata behind, and an old record can
    belong to a replacement job that never started.
    """
    if "recovery_required" in status and status.get("recovery_required") is not False:
        return False
    started = _bounded_timestamp(status.get("started_at"))
    completed = _bounded_timestamp(status.get("completed_at"))
    corner_completed = _bounded_timestamp(state.get("completed_at"))
    if started is None or completed is None or corner_completed is None:
        return False
    return started >= corner_completed and completed >= started


def normalize_terminal_paper_failure(state_dir, state, target_game="paper-view"):
    """Treat a failed PAPER record as terminal only after canonical proof.

    A manual PAPER run can record ``failed`` after its restore attempt even
    though a later owner has already returned the canonical display to the
    recorded previous game.  The record is intentionally kept for diagnosis;
    it must not, by itself, pin the unified scheduler forever.  Any missing or
    unstable canonical evidence remains fail-closed.
    """
    if (state.get("status") != "failed"
            or state.get("recovery_required", False) is not False
            or state.get("last_error_code") == "recovery_required"
            or state.get("completed_at") is None
            or state.get("game") not in (None, target_game)):
        return state
    if "previous_game" not in state:
        return state
    # Match the rotation ledger's timestamp contract also when program_lock
    # calls this observation directly, without passing through that ledger.
    if _bounded_timestamp(state.get("completed_at")) is None:
        return state
    previous = state.get("previous_game")
    if previous == target_game or (previous is not None and not isinstance(previous, str)):
        return state
    try:
        canonical, missing = GameSwitchStore(state_dir).canonical.load()
    except Exception:
        return state
    if missing:
        return state
    phase = canonical.get("phase")
    active = canonical.get("active")
    if previous is None:
        terminal = phase == "idle" and active is None
    else:
        terminal = (
            phase == "ready"
            and isinstance(active, dict)
            and active.get("game") == previous
        )
    if not terminal:
        return state
    normalized = dict(state)
    normalized["status"] = "completed"
    return normalized


_RETIRED_CHART_TERMINAL_STATUSES = frozenset({"idle", "completed", "interrupted", "expired"})


def _chart_runtime_alive(state_dir, state):
    """Whether the old chart view's runtime record proves a live PID.

    True: live owner. False: no live record (missing or dead PID). None: the
    record is unreadable/ambiguous, so callers keep the fail-closed canonical
    check instead of guessing.
    """
    identity = state.get("chart_runtime_identity")
    if not isinstance(identity, dict):
        return None
    runtime_id = identity.get("runtime_id")
    if (not isinstance(runtime_id, str) or not runtime_id
            or runtime_id in {".", ".."} or "/" in runtime_id or "\\" in runtime_id):
        return None
    path = Path(state_dir) / "runtimes" / runtime_id / "chart_view_runtime.json"
    try:
        if path.is_symlink():
            return None
        record = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    pid = record.get("pid")
    if record.get("status") != "active" or type(pid) is not int or pid < 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def normalize_terminal_chart_state(state_dir, state, target_game="chart-659"):
    """Treat leftover retired chart-659 state as terminal once no owner remains.

    chart-659 was removed from the catalog. An old ledger can still list it in
    ``known_corners`` and a chart state file may still be ``starting`` or
    ``active``; without this normalization the retired observer would pin the
    shared rotation slot forever. A live view PID or a canonical GameSwitch
    state that still owns chart-659 stays busy (fail closed).
    """
    if (not isinstance(state, dict)
            or state.get("status") in _RETIRED_CHART_TERMINAL_STATUSES):
        return state
    if state.get("game", target_game) != target_game:
        return state
    alive = _chart_runtime_alive(state_dir, state)
    if alive is True:
        return state
    if alive is False:
        normalized = dict(state)
        normalized["status"] = "interrupted"
        return normalized
    try:
        canonical, missing = GameSwitchStore(state_dir).canonical.load()
    except Exception:
        return state
    if missing:
        normalized = dict(state)
        normalized["status"] = "interrupted"
        return normalized
    phase = canonical.get("phase")
    active = canonical.get("active")
    active_game = active.get("game") if isinstance(active, dict) else None
    if phase in {"idle", "ready"} and active_game != target_game:
        normalized = dict(state)
        normalized["status"] = "interrupted"
        return normalized
    return state
