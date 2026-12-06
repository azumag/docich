"""Private persistence and improvement-job wiring for M3 backtests.

The pure replay engine lives in ``backtest.py``.  This module owns the small
amount of runtime state around it: bounded private JSON result history, OOS
trial accounting, the emergency gate-disable switch, and best-effort status
warnings.  The gate is deliberately fail-open for unavailable data/timeouts;
in PR4 it is also disabled by default and therefore records evidence without
stopping candidates.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from typing import Iterable, Mapping, Sequence

from .backtest import (
    BACKTEST_SCHEMA_VERSION,
    DEFAULT_TIMEOUT_S,
    BacktestResult,
    facts_entry,
    facts_payload,
    run_backtest,
    run_store_backtest,
)
from .ohlcv_store import OhlcvStore, trading_ohlcv_db_path
from .strategy_lab import experiment_to_payload

RESULTS_FILENAME = "paper_backtest_results.json"
TRIALS_FILENAME = "backtest_trials.json"
GATE_DISABLED_FILENAME = "backtest_gate.disabled"
HEALTH_FILENAME = "backtest_health.json"
RESULTS_LIMIT = 20
TRIAL_WINDOW_DAYS = 14
TRIAL_WARNING_COUNT = 30
# Trials only feed the 14-day OOS warning; keep a bounded tail far beyond the
# window so the JSON file cannot grow without limit.
TRIAL_RETENTION_DAYS = 90
# Daily per-slot health rollup retained well beyond the result ring buffer so
# the unavailable/timeout warning survives 20-row eviction.
HEALTH_RETENTION_DAYS = 60
STORE_SCHEMA_VERSION = 1

# PR4 records every candidate but must not reject it.  PR5 flips this constant
# only after the offline reconciliation has been reviewed; tests may monkeypatch
# it or pass an explicit ``enforce`` value to ``backtest_rejection_reason``.
BACKTEST_GATE_ENFORCE = False


def _atomic_json(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _entries(path: Path) -> list[dict[str, object]]:
    raw = _read_json(path).get("entries")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _utc_date(stamp: float) -> str:
    return datetime.fromtimestamp(float(stamp), tz=timezone.utc).date().isoformat()


def experiment_spec_hash(spec: object) -> str:
    """Stable content hash of the exact validated declarative candidate."""
    try:
        payload = experiment_to_payload(spec)
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except Exception:
        encoded = repr(spec)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def result_record(
    result: BacktestResult,
    spec: object,
    *,
    symbol: str | None = None,
    executed_at: float | None = None,
) -> dict[str, object]:
    """One private result-store row, pairing internal evidence with facts-safe output.

    The top level intentionally has the exact shape consumed by
    ``backtest.facts_entry``.  Detailed unrounded evidence is nested below
    ``internal`` so the allowlist filter drops it by default rather than by a
    fragile list of forbidden keys.
    """
    stamp = time.time() if executed_at is None else float(executed_at)
    public = facts_entry(result)
    if symbol is not None:
        public["symbol"] = str(symbol)
    internal = result.payload(include_trades=False)
    is_stats = result.is_stats
    record = {
        "schema_version": STORE_SCHEMA_VERSION,
        "backtest_version": BACKTEST_SCHEMA_VERSION,
        **public,
        "symbols": list(result.symbols),
        "spec_hash": experiment_spec_hash(spec),
        "is_range": list(result.is_range) if result.is_range else None,
        "oos_range": list(result.oos_range) if result.oos_range else None,
        "gate_allows_candidate": bool(result.gate_allows_candidate),
        "forced_close": 0 if is_stats is None else int(is_stats.forced_close),
        "spread_sources": dict(sorted(result.spread_sources.items())),
        "executed_at": stamp,
        "utc_date": _utc_date(stamp),
        "internal": internal,
    }
    return record


def record_backtest_result(
    trading_dir: Path,
    result: BacktestResult,
    spec: object,
    *,
    symbol: str | None = None,
    executed_at: float | None = None,
) -> dict[str, object]:
    """Prepend one result and keep only the newest twenty private rows."""
    root = Path(trading_dir)
    record = result_record(result, spec, symbol=symbol, executed_at=executed_at)
    path = root / RESULTS_FILENAME
    entries = [record, *_entries(path)]
    _atomic_json(path, {"schema_version": STORE_SCHEMA_VERSION, "entries": entries[:RESULTS_LIMIT]})
    _record_backtest_health(root, record)
    return record


def load_backtest_results(
    trading_dir: Path,
    *,
    scope: str | None = None,
    symbol: str | None = None,
    limit: int | None = None,
) -> list[dict[str, object]]:
    """Read newest-first result rows, optionally narrowed for prompt facts."""
    rows = _entries(Path(trading_dir) / RESULTS_FILENAME)
    if scope is not None:
        rows = [row for row in rows if row.get("scope") == scope]
    if symbol is not None:
        rows = [row for row in rows if row.get("symbol") == symbol]
    return rows if limit is None else rows[:max(0, int(limit))]


def backtest_facts_payload(
    trading_dir: Path,
    *,
    scope: str | None = None,
    symbol: str | None = None,
    limit: int = 6,
) -> dict[str, object]:
    """Return exactly the allowlisted ``facts['backtest']`` payload."""
    return facts_payload(load_backtest_results(trading_dir, scope=scope, symbol=symbol), limit=limit)


def record_backtest_trial(
    trading_dir: Path,
    *,
    experiment_id: str,
    scope: str,
    recorded_at: float | None = None,
) -> dict[str, object]:
    """Append one OOS judgment trial; successful and rejected judgments both count."""
    stamp = time.time() if recorded_at is None else float(recorded_at)
    root = Path(trading_dir)
    path = root / TRIALS_FILENAME
    row = {
        "utc_date": _utc_date(stamp),
        "experiment_id": str(experiment_id)[:64],
        "scope": str(scope)[:16],
        "recorded_at": stamp,
    }
    entries = [row, *_entries(path)]
    cutoff = stamp - TRIAL_RETENTION_DAYS * 86400.0
    entries = [
        item for item in entries
        if (ts := _trial_timestamp(item)) is None or ts >= cutoff
    ]
    _atomic_json(path, {"schema_version": STORE_SCHEMA_VERSION, "entries": entries})
    return row


def load_backtest_trials(trading_dir: Path) -> list[dict[str, object]]:
    return _entries(Path(trading_dir) / TRIALS_FILENAME)


def _trial_timestamp(row: Mapping[str, object]) -> float | None:
    try:
        return float(row.get("recorded_at"))
    except (TypeError, ValueError):
        pass
    raw = row.get("utc_date") or row.get("date")
    if isinstance(raw, str):
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            return None
        return datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()
    return None


def oos_trial_count(entries: Iterable[Mapping[str, object]], *, now: float) -> int:
    cutoff = float(now) - TRIAL_WINDOW_DAYS * 86400.0
    count = 0
    for row in entries:
        stamp = _trial_timestamp(row)
        if stamp is not None and cutoff <= stamp <= float(now) + 1.0:
            count += 1
    return count


def oos_trial_warning(entries: Iterable[Mapping[str, object]], *, now: float) -> dict[str, object] | None:
    count = oos_trial_count(entries, now=now)
    if count <= TRIAL_WARNING_COUNT:
        return None
    return {
        "kind": "oos_trials",
        "window_days": TRIAL_WINDOW_DAYS,
        "count": count,
        "threshold": TRIAL_WARNING_COUNT,
    }


def _row_day(row: Mapping[str, object]) -> date | None:
    raw = row.get("utc_date")
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    try:
        stamp = float(row.get("executed_at"))
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(stamp, tz=timezone.utc).date()


def _result_slot_key(row: Mapping[str, object]) -> tuple[str, str]:
    """(scope, symbol) slot identity; ``common`` ignores any carried symbol."""
    scope = str(row.get("scope") or "common")
    if scope == "symbol":
        return (scope, str(row.get("symbol") or ""))
    return (scope, "")


def _unavailable_streak_days(rows: Iterable[Mapping[str, object]]) -> tuple[date, date] | None:
    """The two newest consecutive all-bad days inside one slot, if any."""
    bad: set[date] = set()
    successful: set[date] = set()
    for row in rows:
        day = _row_day(row)
        if day is None:
            continue
        if row.get("decision") in {"unavailable", "timeout"}:
            bad.add(day)
        else:
            successful.add(day)
    # A real judgment on a day breaks the consecutive-unavailable meaning of
    # that day and clears any older consecutive-unavailable streak.
    if successful:
        latest_ok = max(successful)
        bad = {day for day in bad if day > latest_ok}
    ordered = sorted(bad, reverse=True)
    if len(ordered) < 2 or ordered[0] - ordered[1] != timedelta(days=1):
        return None
    return ordered[1], ordered[0]


def _unavailable_warning_payload(scope: str, symbol: str, streak: tuple[date, date]) -> dict[str, object]:
    warning: dict[str, object] = {
        "kind": "backtest_unavailable_or_timeout",
        "days": [streak[0].isoformat(), streak[1].isoformat()],
        "scope": scope,
    }
    if scope == "symbol" and symbol:
        warning["symbol"] = symbol
    return warning


def consecutive_unavailable_warning(
    entries: Iterable[Mapping[str, object]],
) -> dict[str, object] | None:
    """Flag two newest consecutive bad days, evaluated per (scope, symbol) slot.

    Slots are grouped before the streak check so one slot's successful
    judgment can no longer hide another slot's outage.  This is the fallback
    for stores that predate the daily health rollup.
    """
    groups: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    for row in entries:
        groups.setdefault(_result_slot_key(row), []).append(row)
    best: tuple[date, dict[str, object]] | None = None
    for (scope, symbol), rows in groups.items():
        streak = _unavailable_streak_days(rows)
        if streak is None:
            continue
        warning = _unavailable_warning_payload(scope, symbol, streak)
        if best is None or streak[1] > best[0]:
            best = (streak[1], warning)
    return best[1] if best is not None else None


def _health_slot_key(scope: str, symbol: object) -> str:
    scope = str(scope or "common")
    if scope == "symbol":
        return f"symbol:{symbol or ''}"
    return scope


def _record_backtest_health(trading_dir: Path, record: Mapping[str, object]) -> None:
    """Fold one result into the bounded daily per-slot health rollup.

    ``paper_backtest_results.json`` is a 20-row prompt-facts ring; the
    unavailable/timeout warning must survive that eviction, so each recorded
    result also updates ``backtest_health.json`` (per slot, per UTC day:
    ``bad`` for unavailable/timeout, ``ok`` for a real judgment).  Best-effort:
    a health-write failure must never break result persistence.
    """
    try:
        day = str(record.get("utc_date") or "")
        parsed_day = date.fromisoformat(day)
    except (TypeError, ValueError):
        return
    scope = str(record.get("scope") or "common")
    symbol = record.get("symbol") if scope == "symbol" else None
    decision = str(record.get("decision") or "")
    try:
        path = Path(trading_dir) / HEALTH_FILENAME
        payload = _read_json(path)
        raw_slots = payload.get("slots")
        slot_map = dict(raw_slots) if isinstance(raw_slots, Mapping) else {}
        key = _health_slot_key(scope, symbol)
        raw_slot = slot_map.get(key)
        slot_row = dict(raw_slot) if isinstance(raw_slot, Mapping) else {}
        slot_row["scope"] = scope
        slot_row["symbol"] = symbol
        raw_days = slot_row.get("days")
        day_map = dict(raw_days) if isinstance(raw_days, Mapping) else {}
        raw_day_row = day_map.get(day)
        day_row = dict(raw_day_row) if isinstance(raw_day_row, Mapping) else {}
        if decision in {"unavailable", "timeout"}:
            day_row["bad"] = True
        elif decision in {"accepted", "rejected"}:
            day_row["ok"] = True
        day_map[day] = day_row
        cutoff = (parsed_day - timedelta(days=HEALTH_RETENTION_DAYS)).isoformat()
        slot_row["days"] = {d: v for d, v in day_map.items() if str(d) >= cutoff}
        slot_map[key] = slot_row
        _atomic_json(path, {"schema_version": STORE_SCHEMA_VERSION, "slots": slot_map})
    except Exception:
        pass


def load_backtest_health(trading_dir: Path) -> dict[str, object]:
    return _read_json(Path(trading_dir) / HEALTH_FILENAME)


def _health_unavailable_warning(health: Mapping[str, object]) -> dict[str, object] | None:
    """Same streak rule as ``consecutive_unavailable_warning`` over health days."""
    slots = health.get("slots")
    if not isinstance(slots, Mapping):
        return None
    best: tuple[date, dict[str, object]] | None = None
    for slot in slots.values():
        if not isinstance(slot, Mapping):
            continue
        days = slot.get("days")
        if not isinstance(days, Mapping):
            continue
        bad: set[date] = set()
        successful: set[date] = set()
        for raw_day, row in days.items():
            if not isinstance(row, Mapping):
                continue
            try:
                day = date.fromisoformat(str(raw_day))
            except ValueError:
                continue
            if row.get("bad"):
                bad.add(day)
            if row.get("ok"):
                successful.add(day)
        if successful:
            latest_ok = max(successful)
            bad = {d for d in bad if d > latest_ok}
        ordered = sorted(bad, reverse=True)
        if len(ordered) < 2 or ordered[0] - ordered[1] != timedelta(days=1):
            continue
        scope = str(slot.get("scope") or "common")
        symbol = str(slot.get("symbol") or "") if scope == "symbol" else ""
        warning = _unavailable_warning_payload(scope, symbol, (ordered[1], ordered[0]))
        if best is None or ordered[0] > best[0]:
            best = (ordered[0], warning)
    return best[1] if best is not None else None


def backtest_warning_state(trading_dir: Path, *, now: float | None = None) -> dict[str, object] | None:
    stamp = time.time() if now is None else float(now)
    warnings: dict[str, object] = {"updated_at": stamp}
    # The health rollup is authoritative once present (it survives the 20-row
    # result ring); the entries scan remains as the pre-rollup fallback.
    unavailable = _health_unavailable_warning(load_backtest_health(trading_dir))
    if unavailable is None:
        unavailable = consecutive_unavailable_warning(load_backtest_results(trading_dir))
    if unavailable is not None:
        warnings["unavailable_or_timeout"] = unavailable
    trials = oos_trial_warning(load_backtest_trials(trading_dir), now=stamp)
    if trials is not None:
        warnings["oos_trials"] = trials
    return warnings if len(warnings) > 1 else None


def update_backtest_status_warning(trading_dir: Path, *, now: float | None = None) -> dict[str, object] | None:
    """Best-effort merge of the warning into private ``status.json``.

    The worker owns the surrounding status document.  This function preserves
    every existing key and updates only ``worker_summary.backtest_warning``;
    failures are deliberately non-fatal because a warning must never block the
    improvement lane.
    """
    root = Path(trading_dir)
    stamp = time.time() if now is None else float(now)
    warning = backtest_warning_state(root, now=stamp)
    path = root / "status.json"
    try:
        payload = _read_json(path)
        if not payload:
            payload = {"schema_version": 1}
        summary = payload.get("worker_summary")
        worker_summary = dict(summary) if isinstance(summary, Mapping) else {}
        had = worker_summary.get("backtest_warning")
        if warning is None:
            worker_summary.pop("backtest_warning", None)
        else:
            worker_summary["backtest_warning"] = warning
        if had != warning:
            payload["worker_summary"] = worker_summary
            _atomic_json(path, payload)
    except Exception:
        pass
    return warning


def paper_fill_spreads_by_symbol(trading_dir: Path, symbols: Sequence[str]) -> dict[str, tuple[object, ...]]:
    """Read positive ``cost_context.spread_bps`` samples from the private ledger."""
    path = Path(trading_dir) / "paper.sqlite3"
    wanted = {str(symbol) for symbol in symbols}
    result: dict[str, list[object]] = {symbol: [] for symbol in wanted}
    if not wanted or not path.is_file():
        return {key: tuple(value) for key, value in result.items()}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(paper_fills)")}
        if "cost_context" not in columns:
            return {key: tuple(value) for key, value in result.items()}
        rows = conn.execute("SELECT symbol, cost_context FROM paper_fills ORDER BY filled_at, rowid").fetchall()
    except (OSError, sqlite3.Error):
        return {key: tuple(value) for key, value in result.items()}
    finally:
        if conn is not None:
            conn.close()
    for symbol, raw_context in rows:
        key = str(symbol)
        if key not in wanted:
            continue
        try:
            context = json.loads(str(raw_context or "{}"))
        except ValueError:
            continue
        if isinstance(context, Mapping) and "spread_bps" in context:
            result[key].append(context["spread_bps"])
    return {key: tuple(value) for key, value in result.items()}


def _unavailable_result(spec: object, symbols: Sequence[str], *, scope: str, timeout_s: float | None):
    empty_bars = {str(symbol): [] for symbol in symbols}
    return run_backtest(
        spec,
        empty_bars,
        scope=scope,
        include_v3_comparison=False,
        bootstrap_iterations=1,
        timeout_s=timeout_s,
    )


def run_candidate_backtest(
    trading_dir: Path,
    spec: object,
    symbols: Sequence[str],
    *,
    scope: str,
    now: float | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> BacktestResult:
    """Replay, persist, account for OOS, refresh warnings, and return the verdict.

    Missing/corrupt stores are represented as ``backtest_unavailable`` rather
    than as an improvement-job failure.  Only accepted/rejected outcomes count
    as OOS trials; unavailable and timeout outcomes do not contaminate the OOS
    multiplicity budget.
    """
    root = Path(trading_dir)
    selected = tuple(sorted({str(symbol) for symbol in symbols if str(symbol).strip()}))
    stamp = time.time() if now is None else float(now)
    db_path = trading_ohlcv_db_path(root)
    if not selected or not db_path.is_file():
        result = _unavailable_result(spec, selected, scope=scope, timeout_s=timeout_s)
    else:
        try:
            with OhlcvStore(db_path) as store:
                result = run_store_backtest(
                    store,
                    spec,
                    selected,
                    scope=scope,
                    paper_fill_spreads=paper_fill_spreads_by_symbol(root, selected),
                    timeout_s=timeout_s,
                )
        except Exception:
            result = _unavailable_result(spec, selected, scope=scope, timeout_s=timeout_s)
    symbol = selected[0] if scope == "symbol" and len(selected) == 1 else None
    record_backtest_result(root, result, spec, symbol=symbol, executed_at=stamp)
    if result.decision in {"accepted", "rejected"}:
        record_backtest_trial(
            root,
            experiment_id=result.experiment_id,
            scope=result.scope,
            recorded_at=stamp,
        )
    update_backtest_status_warning(root, now=stamp)
    return result


def gate_disabled(trading_dir: Path) -> bool:
    return (Path(trading_dir) / GATE_DISABLED_FILENAME).exists()


def gate_enforced(trading_dir: Path, *, enforce: bool | None = None) -> bool:
    active = BACKTEST_GATE_ENFORCE if enforce is None else bool(enforce)
    return bool(active) and not gate_disabled(trading_dir)


def backtest_rejection_reason(
    trading_dir: Path,
    result: BacktestResult,
    *,
    enforce: bool | None = None,
) -> str | None:
    """The stop reason, or None for pass/record-only/disabled/unavailable/timeout."""
    if result.decision != "rejected" or result.gate_allows_candidate:
        return None
    if not gate_enforced(trading_dir, enforce=enforce):
        return None
    if result.reason_code:
        return str(result.reason_code)
    failed = next((gate.reason_code for gate in result.gates if not gate.passed and gate.reason_code), None)
    return str(failed or "backtest_reject:G1")
