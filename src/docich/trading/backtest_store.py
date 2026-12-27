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
import math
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
RESULTS_LIMIT = 20
TRIAL_WINDOW_DAYS = 14
TRIAL_WARNING_COUNT = 30
TRIALS_LIMIT = 1000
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


def _result_scope_key(row: Mapping[str, object]) -> tuple[str, str]:
    return (str(row.get("scope") or ""), str(row.get("symbol") or ""))


def record_backtest_result(
    trading_dir: Path,
    result: BacktestResult,
    spec: object,
    *,
    symbol: str | None = None,
    executed_at: float | None = None,
) -> dict[str, object]:
    """Prepend one result and keep the newest twenty rows per result slot."""
    root = Path(trading_dir)
    record = result_record(result, spec, symbol=symbol, executed_at=executed_at)
    path = root / RESULTS_FILENAME
    counts: dict[tuple[str, str], int] = {}
    entries = []
    for row in [record, *_entries(path)]:
        key = _result_scope_key(row)
        count = counts.get(key, 0)
        if count >= RESULTS_LIMIT:
            continue
        counts[key] = count + 1
        entries.append(row)
    _atomic_json(path, {"schema_version": STORE_SCHEMA_VERSION, "entries": entries})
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
    _atomic_json(path, {"schema_version": STORE_SCHEMA_VERSION, "entries": entries[:TRIALS_LIMIT]})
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


def consecutive_unavailable_warning(
    entries: Iterable[Mapping[str, object]],
) -> dict[str, object] | None:
    """Flag two newest consecutive bad days in any one backtest slot."""
    grouped: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    for row in entries:
        grouped.setdefault(_result_scope_key(row), []).append(row)
    candidates = []
    for key, rows in grouped.items():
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
        # A real judgment in this same slot breaks its consecutive-unavailable
        # meaning and clears only that slot's older streak. Another slot's
        # success must never suppress this slot's warning.
        if successful:
            latest_ok = max(successful)
            bad = {day for day in bad if day > latest_ok}
        ordered = sorted(bad, reverse=True)
        if len(ordered) >= 2 and ordered[0] - ordered[1] == timedelta(days=1):
            candidates.append((ordered[0], key, ordered))
    if not candidates:
        return None
    _latest, (scope, symbol), ordered = max(candidates, key=lambda item: item[0])
    warning = {
        "kind": "backtest_unavailable_or_timeout",
        "days": [ordered[1].isoformat(), ordered[0].isoformat()],
        "scope": scope,
    }
    if symbol:
        warning["symbol"] = symbol
    return warning


def backtest_warning_state(trading_dir: Path, *, now: float | None = None) -> dict[str, object] | None:
    stamp = time.time() if now is None else float(now)
    warnings: dict[str, object] = {"updated_at": stamp}
    unavailable = consecutive_unavailable_warning(load_backtest_results(trading_dir))
    if unavailable is not None:
        warnings["unavailable_or_timeout"] = unavailable
    trials = oos_trial_warning(load_backtest_trials(trading_dir), now=stamp)
    if trials is not None:
        warnings["oos_trials"] = trials
    return warnings if len(warnings) > 1 else None


def update_backtest_status_warning(trading_dir: Path, *, now: float | None = None) -> dict[str, object] | None:
    """Return the current warning without writing ``status.json``.

    The paper worker is the single writer of the public status document.  It
    rederives this value from the bounded result/trial stores on every cycle;
    keeping this compatibility helper read-only avoids a concurrent stale
    whole-document replace from the improvement lane.
    """
    root = Path(trading_dir)
    stamp = time.time() if now is None else float(now)
    try:
        return backtest_warning_state(root, now=stamp)
    except Exception:
        return None


def paper_fill_spread_samples_by_symbol(
    trading_dir: Path,
    symbols: Sequence[str],
) -> dict[str, tuple[tuple[object, float], ...]]:
    """Read ``(cost_context.spread_bps, filled_at)`` samples from the ledger."""
    path = Path(trading_dir) / "paper.sqlite3"
    wanted = {str(symbol) for symbol in symbols}
    result: dict[str, list[tuple[object, float]]] = {symbol: [] for symbol in wanted}
    if not wanted or not path.is_file():
        return {key: tuple(value) for key, value in result.items()}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(paper_fills)")}
        if "cost_context" not in columns:
            return {key: tuple(value) for key, value in result.items()}
        rows = conn.execute(
            "SELECT symbol, cost_context, filled_at FROM paper_fills ORDER BY filled_at, rowid"
        ).fetchall()
    except (OSError, sqlite3.Error):
        return {key: tuple(value) for key, value in result.items()}
    finally:
        if conn is not None:
            conn.close()
    for symbol, raw_context, filled_at in rows:
        key = str(symbol)
        if key not in wanted:
            continue
        try:
            timestamp = float(filled_at)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(timestamp):
            continue
        try:
            context = json.loads(str(raw_context or "{}"))
        except ValueError:
            continue
        if isinstance(context, Mapping) and "spread_bps" in context:
            result[key].append((context["spread_bps"], timestamp))
    return {key: tuple(value) for key, value in result.items()}


def paper_fill_spreads_by_symbol(trading_dir: Path, symbols: Sequence[str]) -> dict[str, tuple[object, ...]]:
    """Read unbounded spread values for compatibility; validation uses timestamped samples."""
    samples = paper_fill_spread_samples_by_symbol(trading_dir, symbols)
    return {symbol: tuple(value for value, _filled_at in rows) for symbol, rows in samples.items()}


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
                    paper_fill_spread_samples=paper_fill_spread_samples_by_symbol(root, selected),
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
