"""Bounded PAPER experiment assessment, draining and pending activation.

The trading worker owns the cheap periodic check. Candidate generation is a
separate operation: an unavailable LLM or a missing corner only delays the
next rotation; it never changes the rules a drain exits with. All callers hold the same short
file lock through observation and their local fill/state writes, never through
network or AI work. No live execution or generated Python is involved.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
import json
import math
from pathlib import Path
from typing import Mapping

from .strategy_lab import (
    EXPERIMENT_FILENAME, PENDING_FILENAME, StrategyExperiment, _atomic_json,
    experiment_to_payload, load_pending_experiment, load_strategy_experiment,
    persist_evaluation, save_pending_experiment, save_strategy_experiment,
)
from .strategy_metrics import evaluate_strategy_experiment
from .symbol_slots import COMMON_SLOT, SlotLayout, evaluation_scope, slot_dir

CONTROL_FILENAME = "paper_experiment_control.json"
MIN_EXPERIMENT_CLOSED_SELLS = 20
MIN_EXPERIMENT_AGE_S = 48 * 3600
# A dedicated (one-symbol) slot sees far fewer exits than the common slot:
# the 20-exit / 48-hour gate would rotate it after 0-2 exits (Issue #3623 §2.9).
SLOT_MIN_EXPERIMENT_CLOSED_SELLS = 10
# Seven days matches the per-symbol improvement's age rule, so a candidate
# queued for a symbol that hardly trades starts as soon as the symbol is flat.
SLOT_MIN_EXPERIMENT_AGE_S = 7 * 86400
# "early-stop" is no longer produced. PAPER money is simulated and a new
# candidate arrives at most once a day, so stopping a losing experiment after
# a handful of exits only paused data collection. It stays a readable drain
# reason so a latch already written to control keeps draining to the next
# candidate instead of becoming an invalid control file.
# "loss-stop" (Issue #7465, owner 2026-12-22) is the one stop that needs no next
# candidate; see ``loss_stop_due``.
DRAIN_REASONS = frozenset({"early-stop", "sample-complete", "max-age", "initial-experiment", "loss-stop"})
CONTROL_STATUSES = frozenset({"active", "draining", "waiting-candidate", "blocked", "legacy"})
CONTROL_REASONS = DRAIN_REASONS | {
    "invalid-active", "evaluation-unavailable", "control-invalid", "control-error",
    "collecting", "pending-activated", "no-experiment",
}


@contextmanager
def experiment_lock(trading_dir):
    """Serialize the worker's local decision/fill phase with candidate writes."""
    target = Path(trading_dir)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (target / ".paper-experiment.lock").open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def experiment_key(spec: StrategyExperiment | None) -> str:
    if spec is None:
        return "legacy"
    payload = json.dumps(experiment_to_payload(spec), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def same_experiment(left: StrategyExperiment, right: StrategyExperiment) -> bool:
    lhs, rhs = experiment_to_payload(left), experiment_to_payload(right)
    lhs.pop("activated_at", None)
    rhs.pop("activated_at", None)
    return lhs == rhs


def usable_pending_experiment(trading_dir, active) -> StrategyExperiment | None:
    """An experiment id cannot identify different rules at one fill boundary."""
    pending = load_pending_experiment(trading_dir)
    if (active is not None and pending is not None
            and active.experiment_id == pending.experiment_id
            and not same_experiment(active, pending)):
        return None
    return pending


def rotation_reason(
    active, evaluation: Mapping[str, object] | None, *, now: float,
    min_closed_sells: int = MIN_EXPERIMENT_CLOSED_SELLS,
    min_age_s: float = MIN_EXPERIMENT_AGE_S,
) -> str | None:
    """Sample/age gates, requiring usable observations; losses alone never rotate."""
    if active is None:
        return "initial-experiment"
    if not evaluation or evaluation.get("status") != "ok":
        return None
    if (evaluation.get("experiment_id") != active.experiment_id
            or evaluation.get("activated_at") != active.activated_at):
        return None
    try:
        stamp = float(now)
        age = stamp - float(active.activated_at)
        count = evaluation.get("closed_sells")
        if type(count) is not int or count < 0 or not math.isfinite(age) or age < 0:
            return None
        pnl = Decimal(str(evaluation.get("realized_pnl_jpy")))
        raw_pf = evaluation.get("profit_factor")
        pf = None if raw_pf is None else Decimal(str(raw_pf))
        if not pnl.is_finite() or (pf is not None and (not pf.is_finite() or pf < 0)):
            return None
    except (ValueError, TypeError, InvalidOperation):
        return None
    if count >= min_closed_sells:
        return "sample-complete"
    if age >= min_age_s:
        return "max-age"
    return None


def loss_stop_due(active, evaluation: Mapping[str, object] | None, *, now: float) -> bool:
    """A dedicated slot's losing experiment that has had its full trial.

    Wide-spread symbols rarely get a candidate through the 2x-spread stress, so
    waiting for one kept losing rules trading for good. Both the exit count and
    the age are required: either alone still allows a loss that is only chance
    or a burst of trades in one market phase.
    """
    both = {"min_closed_sells": SLOT_MIN_EXPERIMENT_CLOSED_SELLS, "min_age_s": math.inf}
    # rotation_reason validates the evaluation's identity, clock and numbers.
    if active is None or rotation_reason(active, evaluation, now=now, **both) != "sample-complete":
        return False
    return (float(now) - float(active.activated_at) >= SLOT_MIN_EXPERIMENT_AGE_S
            and Decimal(str(evaluation["realized_pnl_jpy"])) < 0)


@dataclass(frozen=True)
class ExperimentStep:
    active: StrategyExperiment | None
    evaluation: dict | None
    entries_allowed: bool
    status: str
    reason_code: str
    activated: bool = False


def _read_control(target: Path) -> dict:
    path = target / CONTROL_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {"invalid": True}
    if not isinstance(data, dict):
        return {"invalid": True}
    key, stamp = data.get("active_key"), data.get("updated_at")
    valid_key = key == "legacy" or (
        isinstance(key, str) and len(key) == 64 and all(ch in "0123456789abcdef" for ch in key)
    )
    if (data.get("schema_version") != 1 or not valid_key
            or data.get("status") not in CONTROL_STATUSES
            or data.get("reason_code") not in CONTROL_REASONS
            or type(data.get("entries_allowed")) is not bool
            or type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0
            or data.get("drain_reason_code") not in DRAIN_REASONS | {None}):
        return {"invalid": True}
    return data


def _publish(target, active, evaluation, *, now, status, reason, entries, pending, activated=False):
    previous = _read_control(target)
    # A temporarily missing active file does not erase the known activation or
    # its stop latch. Keep its identity as evidence, never as executable rules.
    preserve_identity = (active is None and reason == "invalid-active"
                         and previous.get("active_key") not in (None, "legacy"))
    active_key = previous["active_key"] if preserve_identity else experiment_key(active)
    drain_reason = reason if status in {"draining", "waiting-candidate"} else None
    if previous.get("active_key") == active_key:
        prior_drain = previous.get("drain_reason_code")
        if prior_drain is None and previous.get("status") in {"draining", "waiting-candidate"}:
            prior_drain = previous.get("reason_code")
        if drain_reason is None and prior_drain in DRAIN_REASONS:
            drain_reason = prior_drain
    _atomic_json(target / CONTROL_FILENAME, {
        "schema_version": 1,
        "active_key": active_key,
        "experiment_id": (previous.get("experiment_id") if preserve_identity else
                          None if active is None else active.experiment_id),
        "activated_at": (previous.get("activated_at") if preserve_identity else
                         None if active is None else active.activated_at),
        "updated_at": float(now),
        "status": status,
        "reason_code": reason,
        "drain_reason_code": drain_reason,
        "entries_allowed": entries,
        "pending_available": pending is not None,
        "evaluation_status": None if evaluation is None else evaluation.get("status"),
        "open_position_count": None if evaluation is None else evaluation.get("open_position_count"),
    })
    return ExperimentStep(active, evaluation, entries, status, reason, activated)


def assess_experiment(
    trading_dir, *, capital_jpy: object, now: float,
    slot: str = COMMON_SLOT, layout: SlotLayout | None = None, ledger_rows=None,
) -> ExperimentStep:
    """Evaluate/drain/advance one slot once; the caller holds ``experiment_lock``.

    ``trading_dir`` always owns the shared ledger. ``slot`` selects whose state
    files and symbols are assessed: the common slot (default) lives in
    ``trading_dir`` and counts every symbol without a dedicated slot; a
    dedicated slot lives in ``slots/<symbol>/`` and counts that symbol only.
    Without ``layout`` (or with no dedicated slot) the common slot is assessed
    exactly as before slots existed. A dedicated slot with neither an active
    nor a pending experiment owns nothing yet and never allows entries.

    An experiment keeps trading, losing or not, until a next candidate exists
    and the sample/age gate is met. The exception is a dedicated slot whose
    experiment lost money over its full trial (``loss_stop_due``): it stops
    buying without a candidate and waits flat for the next one. A latched drain continues exits under the old strategy; changing
    its rules while it still owns inventory is forbidden.
    """
    root = Path(trading_dir)
    if isinstance(now, bool) or not math.isfinite(float(now)) or float(now) < 0:
        raise ValueError("invalid experiment clock")
    dedicated = slot != COMMON_SLOT
    if dedicated and layout is None:
        raise ValueError("a dedicated slot needs the slot layout")
    # Raises on an invalid layout: an unreadable slot may own any symbol.
    scope = {} if layout is None else dict(evaluation_scope(layout, slot))
    if ledger_rows is not None:
        scope["ledger_rows"] = ledger_rows
    target = slot_dir(root, slot)
    gate = ({"min_closed_sells": SLOT_MIN_EXPERIMENT_CLOSED_SELLS, "min_age_s": SLOT_MIN_EXPERIMENT_AGE_S}
            if dedicated else {})
    active = load_strategy_experiment(target)
    pending = usable_pending_experiment(target, active)
    previous = _read_control(target)
    if (previous.get("invalid") or (previous.get("active_key") == experiment_key(active)
                                     and previous.get("reason_code") == "control-invalid")):
        return _publish(target, active, None, now=now, status="blocked", reason="control-invalid",
                        entries=False, pending=pending)
    if active is None and ((target / EXPERIMENT_FILENAME).exists()
                           or previous.get("active_key") not in (None, "legacy")
                           or previous.get("reason_code") == "invalid-active"):
        return _publish(target, None, None, now=now, status="blocked", reason="invalid-active",
                        entries=False, pending=pending)
    if active is None and pending is None:
        if dedicated:
            return ExperimentStep(None, None, False, "waiting-candidate", "no-experiment")
        return ExperimentStep(None, None, True, "legacy", "no-experiment")
    if active is not None and pending is not None and same_experiment(active, pending):
        # An already-consumed candidate must not reset its evaluation clock.
        (target / PENDING_FILENAME).unlink(missing_ok=True)
        pending = None
    observed = active if active is not None else replace(pending, activated_at=float(now))
    evaluation = evaluate_strategy_experiment(root, observed, capital_jpy=capital_jpy, now=now, **scope)
    if active is not None:
        persist_evaluation(target, evaluation, active)
    if (evaluation.get("status") != "ok"
            or evaluation.get("inventory_complete") is not True):
        return _publish(target, active, evaluation, now=now, status="blocked", reason="evaluation-unavailable",
                        entries=False, pending=pending)
    reason = rotation_reason(active, evaluation, now=now, **gate)
    prior_drain = previous.get("drain_reason_code")
    if prior_drain is None and previous.get("status") in {"draining", "waiting-candidate"}:
        prior_drain = previous.get("reason_code")
    draining = previous.get("active_key") == experiment_key(active) and prior_drain is not None
    if draining:
        reason = prior_drain
        if reason not in DRAIN_REASONS:
            return _publish(target, active, evaluation, now=now, status="blocked", reason="control-invalid",
                            entries=False, pending=pending)
    loss_stop = (dedicated and not draining and pending is None
                 and loss_stop_due(active, evaluation, now=now))
    if loss_stop:
        reason = "loss-stop"
    must_drain = draining or loss_stop or (reason is not None and pending is not None)
    if not must_drain:
        return _publish(target, active, evaluation, now=now, status="active", reason=reason or "collecting",
                        entries=True, pending=pending)
    if evaluation.get("open_position_count") != 0:
        return _publish(target, active, evaluation, now=now, status="draining", reason=reason,
                        entries=False, pending=pending)
    if pending is None:
        return _publish(target, active, evaluation, now=now, status="waiting-candidate", reason=reason,
                        entries=False, pending=None)
    save_strategy_experiment(target, pending, activated_at=float(now))
    (target / PENDING_FILENAME).unlink(missing_ok=True)
    active = load_strategy_experiment(target)
    if active is None:
        raise ValueError("activated experiment is unreadable")
    evaluation = evaluate_strategy_experiment(root, active, capital_jpy=capital_jpy, now=now, **scope)
    persist_evaluation(target, evaluation, active)
    if (evaluation.get("status") != "ok"
            or evaluation.get("inventory_complete") is not True):
        return _publish(target, active, evaluation, now=now, status="blocked", reason="evaluation-unavailable",
                        entries=False, pending=None, activated=True)
    return _publish(target, active, evaluation, now=now, status="active", reason="pending-activated",
                    entries=True, pending=None, activated=True)


def stage_candidate(
    trading_dir, candidate, *, expected_key: str, capital_jpy, now: float,
    slot: str = COMMON_SLOT, layout: SlotLayout | None = None,
) -> dict:
    """Commit a validated candidate against its original baseline, under lock.

    ``slot`` / ``layout`` select the slot whose queue receives the candidate
    (see ``assess_experiment``); the ledger always lives in ``trading_dir``.
    """
    root = Path(trading_dir)
    if slot != COMMON_SLOT and layout is None:
        raise ValueError("a dedicated slot needs the slot layout")
    target = slot_dir(root, slot)
    active = load_strategy_experiment(target)
    if experiment_key(active) != expected_key:
        return {"status": "skipped", "changed": False, "reason": "baseline-changed"}
    control = _read_control(target)
    if control.get("invalid") or control.get("reason_code") == "control-invalid":
        return {"status": "skipped", "changed": False, "reason": "control-invalid"}
    if active is None and ((target / EXPERIMENT_FILENAME).exists()
                           or control.get("active_key") not in (None, "legacy")
                           or control.get("reason_code") == "invalid-active"):
        return {"status": "skipped", "changed": False, "reason": "invalid-active"}
    if active is not None and same_experiment(active, candidate):
        return {"status": "improved", "changed": False, "activated": False,
                "decision": "unchanged", "reason_code": "no-change"}
    if active is not None and active.experiment_id == candidate.experiment_id:
        return {"status": "rejected", "changed": False, "activated": False,
                "reason_code": "candidate-invalid", "reason": "experiment-id-reused"}
    pending = usable_pending_experiment(target, active)
    if pending is not None and not same_experiment(pending, candidate):
        # Keep the first validated waiting candidate rather than replacing it
        # after every failed/slow evaluation window.
        return {"status": "skipped", "changed": False, "reason": "pending-exists"}
    # A brand-new installation has no account to drain. Saving a PAPER spec
    # here cannot execute an order or create an account.
    if (slot == COMMON_SLOT and active is None and not (root / "paper.sqlite3").exists()
            and not (target / CONTROL_FILENAME).exists()):
        save_strategy_experiment(target, candidate, activated_at=now)
        (target / PENDING_FILENAME).unlink(missing_ok=True)
        return {"status": "improved", "kind": "strategy-experiment", "changed": True,
                "activated": True, "activated_from": "generated", "pending_queued": False,
                "experiment": experiment_to_payload(load_strategy_experiment(target))}
    save_pending_experiment(target, candidate, proposed_at=now)
    step = assess_experiment(root, capital_jpy=capital_jpy, now=now, slot=slot, layout=layout)
    return {"status": "improved", "kind": "strategy-experiment", "changed": True,
            "activated": step.activated,
            "activated_from": "generated" if step.activated else None,
            "pending": not step.activated, "pending_queued": not step.activated,
            "experiment": experiment_to_payload(step.active if step.activated else candidate),
            "control_status": step.status, "reason_code": step.reason_code}
