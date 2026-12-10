"""PAPER-only intake for researched declarative strategies (design 2026-12-11).

A research routine (or a person) writes one candidate as a JSON spec and submits it::

    PYTHONPATH=src .venv-trading/bin/python -m docich.trading.paper_intake \\
        --trading-dir run-soren-live/trading submit candidate.json [--dry-run]

The spec (``schema`` 1)::

    {"schema": 1,
     "symbol": "XYM/JPY",                      # the per-symbol PAPER slot it goes into
     "experiment": {"name": ..., "thesis": ..., "entry_rules": [...], "exit_rules": [...],
                    "max_pair_correlation": "0.85"},      # optional
     "research": {"source": "...", "summary": "..."}}    # where the idea came from

Every submission goes through the same steps, and stops at the first failure:

1. the shape: known keys only, the experiment passes ``experiment_from_mapping``;
2. the cost rule for new candidates (``strategy_lab.edge_constraint_violation``: take-profit
   >= 100 bps, stop-loss <= -80 bps, time exits >= 60 min); a time stop is added when the
   candidate has none, exactly as the per-symbol improvement does;
3. the symbol is one the PAPER worker trades, and its slot has no queued candidate;
4. at most ``MAX_BACKTESTS_PER_DAY`` submissions reach the backtest per rolling 24 h (each
   backtest is a trial for the multiple-testing count, so the intake cannot be used to try
   ideas until one looks lucky);
5. the offline backtest on the stored 5-minute bars must ACCEPT it (decision ``accepted``),
   whatever the record-only flag of the improvement path says;
6. it is queued in the symbol's PAPER slot as a pending candidate (``experiment_control``
   then starts it when the slot is flat).

The intake never touches LIVE.  A PAPER experiment reaches LIVE only through the normal
promotion rules (v5) after it has its own PAPER record.  Every non-dry submission is logged
to ``paper_intake_log.jsonl`` (0600) in the trading dir, accepted or not.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from . import backtest_store
from .experiment_control import experiment_key, experiment_lock, usable_pending_experiment
from .models import TradingValidationError
from .paper_improve_slots import (
    SlotTarget, _stage, _with_time_stop, assign_experiment_id, load_improve_state, universe_symbols,
)
from .strategy_lab import (
    StrategyLabError, edge_constraint_violation, experiment_from_mapping, experiment_to_payload,
    load_strategy_experiment,
)
from .symbol_slots import (
    SymbolSlotError, experiment_ids_in_use, read_slot_layout, slot_dir, validate_symbol,
)

SCHEMA = 1
LOG_FILENAME = "paper_intake_log.jsonl"
MAX_SPEC_BYTES = 32 * 1024
MAX_TEXT = 600
MAX_BACKTESTS_PER_DAY = 10
DAY_S = 86400
SPEC_KEYS = frozenset({"schema", "symbol", "experiment", "research"})
EXPERIMENT_KEYS = frozenset({"name", "thesis", "entry_rules", "exit_rules", "max_pair_correlation"})
RESEARCH_KEYS = frozenset({"source", "summary"})


class IntakeError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Outcome:
    status: str                     # accepted | rejected | dry-run
    reason: str | None = None
    symbol: str | None = None
    experiment_id: str | None = None
    staged: str | None = None       # queued | activated
    backtest: dict = field(default_factory=dict)

    def payload(self) -> dict:
        data = {"status": self.status, "reason": self.reason, "symbol": self.symbol,
                "experiment_id": self.experiment_id, "staged": self.staged, "backtest": self.backtest}
        return {key: value for key, value in data.items() if value not in (None, {})}


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise IntakeError(f"spec_invalid:{name}")
    return value.strip()


def parse_spec(data: object) -> tuple[str, dict, dict]:
    """(symbol, experiment payload, research) from a decoded spec, or IntakeError."""
    if not isinstance(data, dict) or set(data) - SPEC_KEYS or data.get("schema") != SCHEMA:
        raise IntakeError("spec_invalid:shape")
    try:
        symbol = validate_symbol(data.get("symbol"))
    except SymbolSlotError:
        raise IntakeError("spec_invalid:symbol") from None
    experiment = data.get("experiment")
    if not isinstance(experiment, dict) or set(experiment) - EXPERIMENT_KEYS:
        raise IntakeError("spec_invalid:experiment")
    research = data.get("research")
    if not isinstance(research, dict) or set(research) - RESEARCH_KEYS:
        raise IntakeError("spec_invalid:research")
    cleaned = {"source": _text(research.get("source"), "research.source"),
               "summary": _text(research.get("summary"), "research.summary")}
    return symbol, json.loads(json.dumps(experiment)), cleaned


def candidate_from_payload(payload: dict, *, experiment_id: str):
    """The validated experiment (time stop added) or IntakeError."""
    payload = _with_time_stop(dict(payload))
    if payload is None:
        raise IntakeError("no-time-stop")
    payload["experiment_id"] = experiment_id
    try:
        spec = experiment_from_mapping(payload, activated_at=0.0)
    except (StrategyLabError, TradingValidationError, TypeError, ValueError):
        raise IntakeError("candidate-invalid") from None
    violation = edge_constraint_violation(spec)
    if violation is not None:
        raise IntakeError(violation)
    return spec


def _log_entries(root: Path) -> list[dict]:
    try:
        lines = (root / LOG_FILENAME).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            entries.append(item)
    return entries


def backtests_in_last_day(root: Path, *, now: float) -> int:
    return sum(1 for item in _log_entries(root)
               if item.get("backtest") and isinstance(item.get("at"), (int, float))
               and now - float(item["at"]) < DAY_S)


def _append_log(root: Path, entry: Mapping) -> None:
    path = root / LOG_FILENAME
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(dict(entry), ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def submit(trading_dir, data: object, *, dry_run: bool = False, now: float | None = None,
           capital_jpy: str = "10000",
           backtest: Callable | None = None) -> Outcome:
    """Validate, backtest and queue one spec.  ``backtest`` is for tests."""
    root = Path(trading_dir)
    moment = time.time() if now is None else float(now)
    run_backtest = backtest or backtest_store.run_candidate_backtest
    outcome = Outcome(status="rejected")
    research: dict = {}
    try:
        symbol, payload, research = parse_spec(data)
        outcome.symbol = symbol
        candidate_from_payload(payload, experiment_id="pending-id")   # shape + cost rule first
        with experiment_lock(root):
            layout = read_slot_layout(root)
            if not layout.ok:
                raise IntakeError("slot-layout-invalid")
            if symbol not in set(universe_symbols(root)) | set(layout.dedicated):
                raise IntakeError("symbol_not_traded")
            dedicated = symbol in layout.dedicated
            active = load_strategy_experiment(slot_dir(root, symbol)) if dedicated else None
            if dedicated and usable_pending_experiment(slot_dir(root, symbol), active) is not None:
                raise IntakeError("pending_exists")
            taken = set(experiment_ids_in_use(root, layout))
        taken |= {str(entry.get("last_experiment_id") or "") for entry in load_improve_state(root).values()}
        taken |= {str(item.get("experiment_id") or "") for item in _log_entries(root)}
        candidate = candidate_from_payload(payload, experiment_id=assign_experiment_id(
            symbol, now=moment, taken=taken))
        outcome.experiment_id = candidate.experiment_id
        if dry_run:
            outcome.status = "dry-run"
            return outcome
        if backtests_in_last_day(root, now=moment) >= MAX_BACKTESTS_PER_DAY:
            raise IntakeError("daily_limit")
        result = run_backtest(root, candidate, (symbol,), scope="symbol", now=moment)
        outcome.backtest = {"decision": result.decision, "reason_code": result.reason_code}
        if result.decision != "accepted":
            raise IntakeError(f"backtest_{result.decision}")
        target = SlotTarget(symbol, dedicated, active, experiment_key(active), "intake", 0)
        staged = _stage(root, target, candidate, capital_jpy=capital_jpy, now=moment)
        if staged not in ("queued", "activated"):
            raise IntakeError(f"stage:{staged}")
        outcome.status, outcome.staged = "accepted", staged
        return outcome
    except IntakeError as exc:
        outcome.status, outcome.reason = "rejected", exc.code
        return outcome
    finally:
        if not dry_run and root.is_dir():
            try:
                _append_log(root, {"at": moment, **outcome.payload(), "research": research})
            except OSError:
                pass


def status(trading_dir, *, now: float | None = None, limit: int = 20) -> dict:
    root = Path(trading_dir)
    moment = time.time() if now is None else float(now)
    entries = _log_entries(root)
    return {"backtests_last_24h": backtests_in_last_day(root, now=moment),
            "max_backtests_per_day": MAX_BACKTESTS_PER_DAY,
            "recent": [{key: item.get(key) for key in ("at", "status", "reason", "symbol",
                                                       "experiment_id", "staged", "backtest")}
                       for item in entries[-limit:]]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docich.trading.paper_intake",
                                     description="submit a researched strategy to PAPER only")
    parser.add_argument("--trading-dir", required=True, type=Path)
    sub = parser.add_subparsers(dest="action", required=True)
    sub_submit = sub.add_parser("submit", help="validate, backtest and queue one spec")
    sub_submit.add_argument("spec", type=Path)
    sub_submit.add_argument("--dry-run", action="store_true", help="validate only (no backtest, no log)")
    sub.add_parser("status", help="recent submissions and today's backtest count")
    args = parser.parse_args(argv)
    if args.action == "status":
        print(json.dumps(status(args.trading_dir), ensure_ascii=False, sort_keys=True))
        return 0
    try:
        raw = args.spec.read_bytes()
        if len(raw) > MAX_SPEC_BYTES:
            raise ValueError("too large")
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        data = None
    outcome = submit(args.trading_dir, data, dry_run=args.dry_run)
    print(json.dumps(outcome.payload(), ensure_ascii=False, sort_keys=True))
    return 0 if outcome.status in ("accepted", "dry-run") else 1


__all__ = ["submit", "status", "parse_spec", "candidate_from_payload", "IntakeError", "Outcome",
           "experiment_to_payload"]

if __name__ == "__main__":
    raise SystemExit(main())
