"""Offline reconciliation of past PAPER experiments against the M3 backtest.

Run as ``python3 -m docich.trading.backtest_reconcile``.  The report is
read-only with respect to both SQLite inputs; unless ``--output`` is explicitly
given inside the private trading state directory, the JSON report is written
only to standard output.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from typing import Iterable, Mapping, Sequence

from .backtest import (
    BOOTSTRAP_ITERATIONS,
    DEFAULT_TIMEOUT_S,
    BacktestResult,
    BacktestTrade,
    run_backtest,
    simulate_symbol,
    summarize_trades,
    make_replay_window,
)
from .ohlcv_store import BAR_MS, day_start_ms, trading_ohlcv_db_path, utc_date_for_ms
from .strategy_lab import (
    StrategyExperiment,
    experiment_from_mapping,
)
from .symbol_slots import COMMON_SLOT, read_slot_layout, validate_symbol

D = Decimal
BPS = D("10000")
RECONCILE_SCHEMA_VERSION = 1
DEFAULT_EXPERIMENT_LIMIT = 20
MATCH_TOLERANCE_S = 300.0
SKIP_NO_CHANGE_INPUTS = "input files are opened read-only; no output is written without --output"


@dataclass(frozen=True)
class PaperFillRow:
    symbol: str
    side: str
    strategy_id: str
    amount: Decimal
    price: Decimal
    filled_at: float
    cost_context: Mapping[str, object] | None


@dataclass(frozen=True)
class RestingOrderRow:
    symbol: str
    side: str
    strategy_id: str
    limit_price: Decimal
    created_at: float
    expires_at: float
    status: str
    close_reason: str | None
    closed_at: float | None


@dataclass(frozen=True)
class PaperState:
    status: str
    reason_code: str | None
    fills: tuple[PaperFillRow, ...]
    resting_orders: tuple[RestingOrderRow, ...]


@dataclass(frozen=True)
class ExperimentRecord:
    slot: str
    experiment_id: str
    activated_at: float | None
    evaluated_at: float | None
    spec: StrategyExperiment | None
    spec_error: str | None
    explicit_symbols: tuple[str, ...]
    symbol_scope_mode: str | None


@dataclass(frozen=True)
class SymbolResolution:
    symbols: tuple[str, ...]
    source: str
    skip_reason: str | None


class OhlcvReadOnly:
    """Tiny read-only facade over the private OHLCV SQLite schema."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.status = "ok"
        self.reason_code: str | None = None
        self._conn: sqlite3.Connection | None = None
        if not self.path.is_file():
            self.status = "unavailable"
            self.reason_code = "ohlcv_missing"
            return
        try:
            resolved = self.path.resolve()
            # The store runs in WAL mode.  A checkpointed store has no -wal
            # sidecar, so immutable=1 lets SQLite read the main file without
            # creating -shm/-wal in the input directory.  When a -wal exists
            # (live writer or a crashed writer with un-checkpointed frames)
            # fall back to mode=ro so WAL content is still read correctly.
            suffix = "?mode=ro&immutable=1" if not resolved.with_name(resolved.name + "-wal").exists() else "?mode=ro"
            self._conn = sqlite3.connect(resolved.as_uri() + suffix, uri=True)
            tables = {
                str(row[0])
                for row in self._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            missing = {"bars", "days"} - tables
            if missing:
                raise sqlite3.Error("missing required tables")
        except (OSError, sqlite3.Error):
            self.status = "unavailable"
            self.reason_code = "ohlcv_read_error"
            if self._conn is not None:
                self._conn.close()
            self._conn = None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @property
    def available(self) -> bool:
        return self._conn is not None

    def complete_days(self, symbol: str, start_date: str, end_date: str) -> list[str]:
        if self._conn is None:
            return []
        try:
            rows = self._conn.execute(
                """SELECT utc_date FROM days
                     WHERE symbol=? AND utc_date>=? AND utc_date<=? AND complete=1
                     ORDER BY utc_date""",
                (str(symbol), str(start_date), str(end_date)),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [str(row[0]) for row in rows]

    def bars_for_day(self, symbol: str, utc_date: str) -> list[dict[str, object]]:
        if self._conn is None:
            return []
        try:
            rows = self._conn.execute(
                """SELECT ts_ms, open, high, low, close, volume, utc_date
                     FROM bars WHERE symbol=? AND utc_date=? ORDER BY ts_ms""",
                (str(symbol), str(utc_date)),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [
            {
                "ts_ms": int(ts_ms), "open": str(open_), "high": str(high),
                "low": str(low), "close": str(close), "volume": str(volume),
                "utc_date": str(day),
            }
            for ts_ms, open_, high, low, close, volume, day in rows
        ]

    def book_tops_between(self, symbol: str, start_ts_ms: int, end_ts_ms: int) -> list[Decimal]:
        if self._conn is None:
            return []
        try:
            rows = self._conn.execute(
                """SELECT spread_bps_median FROM book_top_5m
                     WHERE symbol=? AND ts_ms>=? AND ts_ms<=? ORDER BY ts_ms""",
                (str(symbol), int(start_ts_ms), int(end_ts_ms)),
            ).fetchall()
        except sqlite3.Error:
            return []
        values: list[Decimal] = []
        for (raw,) in rows:
            try:
                value = D(str(raw))
            except (InvalidOperation, ValueError):
                continue
            if value.is_finite() and value >= 0:
                values.append(value)
        return values


def _finite_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and result >= 0 else None


def _decimal_or_none(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _rate(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value)


def _read_json(path: Path) -> Mapping[str, object] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, Mapping) else None


def _entry_list(path: Path) -> list[Mapping[str, object]]:
    data = _read_json(path)
    raw = data.get("entries") if data is not None else None
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, Mapping) and item.get("experiment_id")]


def _parse_scope_symbols(entry: Mapping[str, object]) -> tuple[tuple[str, ...], str | None]:
    scope = entry.get("symbol_scope")
    if not isinstance(scope, Mapping):
        return (), None
    mode = str(scope.get("mode") or "")
    raw = scope.get("symbols")
    if mode not in {"include", "exclude"} or not isinstance(raw, list):
        return (), None
    symbols: list[str] = []
    for item in raw:
        try:
            symbols.append(validate_symbol(item))
        except Exception:
            continue
    return tuple(sorted(set(symbols))), mode


def _record_from_entry(slot: str, entry: Mapping[str, object]) -> ExperimentRecord:
    experiment_id = str(entry.get("experiment_id") or "")[:64]
    spec: StrategyExperiment | None = None
    spec_error: str | None = None
    raw_spec = entry.get("experiment")
    if not isinstance(raw_spec, Mapping):
        spec_error = "spec_unavailable"
    else:
        try:
            spec = experiment_from_mapping(raw_spec)
            if spec.experiment_id != experiment_id:
                spec = None
                spec_error = "spec_mismatch"
        except Exception:
            spec = None
            spec_error = "spec_unavailable"
    activated = _finite_float(entry.get("activated_at"))
    if activated is None and spec is not None:
        activated = _finite_float(spec.activated_at)
    evaluated = _finite_float(entry.get("evaluated_at"))
    explicit_symbols, scope_mode = _parse_scope_symbols(entry)
    return ExperimentRecord(
        slot=str(slot),
        experiment_id=experiment_id,
        activated_at=activated,
        evaluated_at=evaluated,
        spec=spec,
        spec_error=spec_error,
        explicit_symbols=explicit_symbols,
        symbol_scope_mode=scope_mode,
    )


def load_experiment_records(trading_dir: Path, *, limit: int = DEFAULT_EXPERIMENT_LIMIT) -> list[ExperimentRecord]:
    """Load the newest bounded evaluation-history rows across common/symbol slots."""
    root = Path(trading_dir)
    records: list[ExperimentRecord] = []
    for entry in _entry_list(root / "paper_strategy_evaluation_history.json"):
        records.append(_record_from_entry(COMMON_SLOT, entry))
    try:
        # Invalid directories are simply not trusted as slot evidence; they do
        # not make otherwise valid slot histories unreadable for this report.
        dedicated = read_slot_layout(root).dedicated
    except Exception:
        dedicated = ()
    for symbol in dedicated:
        slot_history = root / "slots" / symbol.replace("/", "_") / "paper_strategy_evaluation_history.json"
        for entry in _entry_list(slot_history):
            records.append(_record_from_entry(symbol, entry))

    # One history file already upserts by id+activation, but the same row can
    # be copied or repeated across slot generations.  Keep the freshest row for
    # one exact identity and bound the cross-slot total at the documented 20.
    freshest: dict[tuple[str, str, float | None], ExperimentRecord] = {}
    for record in records:
        key = (record.slot, record.experiment_id, record.activated_at)
        old = freshest.get(key)
        if old is None or (record.evaluated_at or 0.0) >= (old.evaluated_at or 0.0):
            freshest[key] = record
    ordered = sorted(
        freshest.values(),
        key=lambda item: (item.evaluated_at or 0.0, item.activated_at or 0.0, item.experiment_id),
        reverse=True,
    )
    return ordered[:max(0, int(limit))]


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (str(name),),
    ).fetchone()
    return row is not None


def _decode_context(raw: object) -> Mapping[str, object] | None:
    if raw is None:
        return None
    try:
        data = json.loads(str(raw))
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, Mapping) else None


def load_paper_state(trading_dir: Path) -> PaperState:
    """Read the PAPER ledger through SQLite's read-only mode."""
    path = Path(trading_dir) / "paper.sqlite3"
    if not path.is_file():
        return PaperState("unavailable", "ledger_missing", (), ())
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        if not _table_exists(conn, "paper_fills"):
            raise sqlite3.Error("paper_fills missing")
        fill_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(paper_fills)")}
        cost_column = "cost_context" if "cost_context" in fill_columns else "NULL"
        raw_fills = conn.execute(
            f"""SELECT symbol, side, strategy_id, amount, price, filled_at, {cost_column}
                 FROM paper_fills ORDER BY filled_at, rowid"""
        ).fetchall()
        fills: list[PaperFillRow] = []
        invalid_rows = 0
        for symbol, side, strategy_id, amount, price, filled_at, cost_context in raw_fills:
            try:
                quantity = D(str(amount))
                unit_price = D(str(price))
                stamp = float(filled_at)
                if (not str(symbol).strip() or side not in {"buy", "sell"}
                        or not str(strategy_id).strip() or quantity <= 0 or unit_price <= 0
                        or not math.isfinite(stamp) or stamp < 0):
                    raise ValueError("invalid fill")
            except (InvalidOperation, ValueError, TypeError, OverflowError):
                invalid_rows += 1
                continue
            fills.append(PaperFillRow(
                str(symbol), str(side), str(strategy_id), quantity, unit_price, stamp,
                _decode_context(cost_context),
            ))

        resting: list[RestingOrderRow] = []
        if _table_exists(conn, "paper_resting_orders"):
            raw_resting = conn.execute(
                """SELECT symbol, side, strategy_id, limit_price, created_at, expires_at,
                          status, close_reason, closed_at
                     FROM paper_resting_orders ORDER BY created_at, rowid"""
            ).fetchall()
            for symbol, side, strategy_id, limit_price, created_at, expires_at, status, close_reason, closed_at in raw_resting:
                try:
                    limit = D(str(limit_price))
                    created = float(created_at)
                    expires = float(expires_at)
                    closed = None if closed_at is None else float(closed_at)
                    if (not str(symbol).strip() or side not in {"buy", "sell"}
                            or not str(strategy_id).strip() or limit <= 0
                            or not math.isfinite(created) or not math.isfinite(expires)
                            or created < 0 or expires < 0):
                        raise ValueError("invalid resting order")
                except (InvalidOperation, ValueError, TypeError, OverflowError):
                    invalid_rows += 1
                    continue
                resting.append(RestingOrderRow(
                    str(symbol), str(side), str(strategy_id), limit, created, expires,
                    str(status or ""), None if close_reason is None else str(close_reason), closed,
                ))
    except (OSError, sqlite3.Error):
        if conn is not None:
            conn.close()
        return PaperState("unavailable", "ledger_read_error", (), ())
    finally:
        if conn is not None:
            conn.close()
    return PaperState(
        "invalid" if invalid_rows else "ok",
        "ledger_invalid_row" if invalid_rows else None,
        tuple(fills),
        tuple(resting),
    )


def _experiment_prefixes(experiment_id: str) -> tuple[str, str]:
    return f"lab:{experiment_id}:", f"lab-exit:{experiment_id}:"


def _experiment_evidence_symbols(paper: PaperState, experiment_id: str) -> set[str]:
    entry_prefix, exit_prefix = _experiment_prefixes(experiment_id)
    symbols: set[str] = set()
    for row in paper.fills:
        if row.strategy_id.startswith((entry_prefix, exit_prefix)):
            symbols.add(row.symbol)
    for row in paper.resting_orders:
        if row.strategy_id.startswith(entry_prefix):
            symbols.add(row.symbol)
    return symbols


def _status_symbols(trading_dir: Path) -> set[str]:
    data = _read_json(Path(trading_dir) / "status.json")
    raw = data.get("eligible_symbols") if data is not None else None
    if not isinstance(raw, list):
        return set()
    result: set[str] = set()
    for item in raw:
        try:
            result.add(validate_symbol(item))
        except Exception:
            continue
    return result


def resolve_record_symbols(
    record: ExperimentRecord,
    trading_dir: Path,
    paper: PaperState,
) -> SymbolResolution:
    """Resolve the replay universe, marking approximations explicitly."""
    if record.slot != COMMON_SLOT:
        try:
            return SymbolResolution((validate_symbol(record.slot),), "slot", None)
        except Exception:
            return SymbolResolution((), "unavailable", "symbols_unavailable")
    if record.symbol_scope_mode == "include" and record.explicit_symbols:
        return SymbolResolution(record.explicit_symbols, "evaluation_symbol_scope", None)

    evidence = _experiment_evidence_symbols(paper, record.experiment_id)
    current = _status_symbols(trading_dir)
    if record.symbol_scope_mode == "exclude":
        current -= set(record.explicit_symbols)
        evidence -= set(record.explicit_symbols)
    symbols = sorted(current | evidence)
    if not symbols:
        return SymbolResolution((), "unavailable", "symbols_unavailable")
    source_parts = []
    if current:
        source_parts.append("current_status")
    if evidence:
        source_parts.append("ledger_evidence")
    return SymbolResolution(tuple(symbols), "approximate(" + "+".join(source_parts) + ")", None)


def _history_skip_reason(record: ExperimentRecord) -> str | None:
    if not record.experiment_id:
        return "experiment_id_unavailable"
    if record.spec is None:
        return record.spec_error or "spec_unavailable"
    if record.activated_at is None or record.evaluated_at is None:
        return "period_unavailable"
    if record.evaluated_at <= record.activated_at:
        return "period_unavailable"
    return None


def _preactivation_horizon_ms(activated_at: float) -> int:
    # A candidate can only use complete UTC days known before activation.  The
    # activation day's own bars are still incomplete intra-day, so the horizon
    # is the UTC midnight at/just before the activation instant.
    activation_ms = int(float(activated_at) * 1000)
    return day_start_ms(utc_date_for_ms(activation_ms))


def _load_complete_bars(
    ohlcv: OhlcvReadOnly,
    symbol: str,
    *,
    end_ms: int,
) -> tuple[dict[str, object], ...]:
    if not ohlcv.available or end_ms <= 0:
        return ()
    end_date = utc_date_for_ms(end_ms - 1)
    rows: list[dict[str, object]] = []
    for utc_date in ohlcv.complete_days(symbol, "1970-01-01", end_date):
        rows.extend(ohlcv.bars_for_day(symbol, utc_date))
    return tuple(row for row in rows if int(row["ts_ms"]) < int(end_ms))


def _spread_samples_for_symbol(
    paper: PaperState,
    symbol: str,
    *,
    reference_s: float,
) -> list[Decimal]:
    values: list[Decimal] = []
    for row in paper.fills:
        if row.symbol != symbol or row.filled_at > reference_s or row.cost_context is None:
            continue
        raw = row.cost_context.get("spread_bps")
        try:
            value = D(str(raw))
        except (InvalidOperation, ValueError, TypeError):
            continue
        if value.is_finite() and value >= 0:
            values.append(value)
    return values


def _resolve_spreads(
    ohlcv: OhlcvReadOnly,
    paper: PaperState,
    symbols: Sequence[str],
    *,
    reference_s: float,
) -> tuple[dict[str, Decimal], dict[str, str], dict[str, object]]:
    from .backtest import resolve_proxy_spread_bps

    reference_ms = max(0, int(float(reference_s) * 1000))
    start_ms = max(0, reference_ms - 30 * 86400 * 1000)
    spreads: dict[str, Decimal] = {}
    sources: dict[str, str] = {}
    for symbol in symbols:
        book_values = ohlcv.book_tops_between(symbol, start_ms, reference_ms) if reference_ms else []
        value, source = resolve_proxy_spread_bps(
            book_top_medians=book_values,
            paper_fill_spreads=_spread_samples_for_symbol(paper, symbol, reference_s=reference_s),
        )
        spreads[str(symbol)] = value
        sources[str(symbol)] = source
    fixed = sorted(symbol for symbol, source in sources.items() if source == "fixed_fallback")
    ratio = None if not symbols else D(len(fixed)) / D(len(symbols))
    return spreads, sources, {
        "spread_bps": {key: _decimal_or_none(value) for key, value in sorted(spreads.items())},
        "spread_sources": dict(sorted(sources.items())),
        "fixed_fallback_symbols": fixed,
        "fixed_fallback_count": len(fixed),
        "fixed_fallback_ratio": _rate(ratio),
    }


def _run_gate_backtest(
    spec: StrategyExperiment,
    symbols: Sequence[str],
    *,
    scope: str,
    bars_by_symbol: Mapping[str, Sequence[object]],
    horizon_ms: int,
    spreads: Mapping[str, Decimal],
    spread_sources: Mapping[str, str],
    bootstrap_iterations: int,
    timeout_s: float,
    include_v3_comparison: bool,
) -> BacktestResult:
    filtered = {
        str(symbol): tuple(row for row in bars_by_symbol.get(str(symbol), ()) if int(row["ts_ms"]) < int(horizon_ms))
        for symbol in symbols
    }
    return run_backtest(
        spec,
        filtered,
        scope=scope,
        spread_bps_by_symbol=spreads,
        spread_sources=spread_sources,
        cost_model="v4",
        include_v3_comparison=include_v3_comparison,
        bootstrap_iterations=bootstrap_iterations,
        timeout_s=timeout_s,
    )


def _active_window(activated_at: float, evaluated_at: float):
    # ``simulate_symbol`` windows are in bar-start milliseconds.  Convert the
    # wall-clock experiment bounds to the bar-close bounds used by the worker.
    start_ms = max(0, int(float(activated_at) * 1000) - BAR_MS)
    end_ms = max(start_ms, int(float(evaluated_at) * 1000) - BAR_MS + 1)
    return make_replay_window(start_ms, end_ms)


def _run_active_replay(
    spec: StrategyExperiment,
    symbols: Sequence[str],
    *,
    bars_by_symbol: Mapping[str, Sequence[object]],
    activated_at: float,
    evaluated_at: float,
    spreads: Mapping[str, Decimal],
    timeout_s: float,
) -> dict[str, object]:
    window = _active_window(activated_at, evaluated_at)
    trades: list[BacktestTrade] = []
    low_touch = 0
    low_only = 0
    timed_out = False
    per_symbol_limit = max(0.0, float(timeout_s))
    started = time.monotonic()
    for symbol in symbols:
        remaining = max(0.0, per_symbol_limit - (time.monotonic() - started))
        result_trades, touches, only, symbol_timed_out = simulate_symbol(
            bars_by_symbol.get(str(symbol), ()),
            spec,
            symbol=str(symbol),
            spread_bps=spreads.get(str(symbol), D("20")),
            window=window,
            cost_model="v4",
            timeout_s=remaining,
        )
        trades.extend(result_trades)
        low_touch += int(touches)
        low_only += int(only)
        timed_out = timed_out or symbol_timed_out
        if symbol_timed_out:
            break
    ordered = tuple(sorted(trades, key=lambda item: (item.exit_at, item.symbol)))
    stats = summarize_trades(ordered, low_touch_count=low_touch, low_only_count=low_only)
    return {
        "timed_out": timed_out,
        "window": {
            "start_ms": window.start_ms,
            "end_ms": window.end_ms,
            "start_utc": datetime.fromtimestamp(window.start_ms / 1000, tz=timezone.utc).isoformat(),
            "end_utc": datetime.fromtimestamp(max(window.start_ms, window.end_ms - 1) / 1000, tz=timezone.utc).isoformat(),
        },
        "trades": ordered,
        "stats": stats,
    }


@dataclass
class _Lot:
    held: Decimal = D("0")
    cost: Decimal = D("0")
    self_amount: Decimal = D("0")
    self_cost: Decimal = D("0")


def _paper_actual_metrics(
    paper: PaperState,
    experiment_id: str,
    symbols: Sequence[str],
    *,
    start: float,
    end: float,
) -> dict[str, object]:
    """Measure experiment-attributed closes with the ledger's average-cost rules."""
    entry_prefix, exit_prefix = _experiment_prefixes(experiment_id)
    allowed = frozenset(str(symbol) for symbol in symbols)
    lots: dict[str, _Lot] = {}
    entry_events: list[dict[str, object]] = []
    exit_events: list[dict[str, object]] = []
    exit_net_values: list[Decimal] = []
    ignored_unpaired = 0
    closed_sells = 0
    carryover_only_exits = 0
    realized_pnl = D("0")
    carryover_pnl = D("0")
    own_cost_basis_total = D("0")
    exit_rule_counts: dict[str, int] = {}

    for row in paper.fills:
        if row.filled_at > end:
            continue
        if allowed and row.symbol not in allowed:
            continue
        in_period = float(start) <= row.filled_at <= float(end)
        is_entry = in_period and row.strategy_id.startswith(entry_prefix)
        is_exit = in_period and row.strategy_id.startswith(exit_prefix)
        lot = lots.setdefault(row.symbol, _Lot())
        if row.side == "buy":
            lot.held += row.amount
            lot.cost += row.amount * row.price
            if is_entry:
                lot.self_amount += row.amount
                lot.self_cost += row.amount * row.price
                entry_events.append({
                    "symbol": row.symbol,
                    "at": row.filled_at,
                    "rule_id": row.strategy_id[len(entry_prefix):],
                })
            continue

        if is_exit and row.amount > lot.held:
            ignored_unpaired += 1
        if lot.held <= 0:
            continue
        sold = min(row.amount, lot.held)
        average = lot.cost / lot.held
        pnl = sold * (row.price - average)
        # ``self_amount``/``self_cost`` isolate the portion of inventory this
        # experiment bought itself.  Sells deplete the lot pro-rata, so the
        # own share of a sale is the same fraction of ``self_amount``.
        if lot.self_amount > 0:
            if lot.self_amount == lot.held:
                own_amount, own_cost = sold, lot.self_cost * (sold / lot.self_amount)
            elif sold == lot.held:
                own_amount, own_cost = lot.self_amount, lot.self_cost
            else:
                own_amount = sold * lot.self_amount / lot.held
                own_cost = sold * lot.self_cost / lot.held
        else:
            own_amount, own_cost = D("0"), D("0")
        own_pnl = own_amount * row.price - own_cost

        if is_exit:
            closed_sells += 1
            realized_pnl += own_pnl
            carryover_pnl += pnl - own_pnl
            own_cost_basis_total += own_cost
            if own_amount > 0:
                own_average = own_cost / own_amount
                net_bps: Decimal | None = (row.price / own_average - D("1")) * BPS
                exit_net_values.append(net_bps)
            else:
                # The exit sold only carried-over inventory; its return belongs
                # to whichever experiment acquired it, not to this one.
                net_bps = None
                carryover_only_exits += 1
            rule_id = row.strategy_id[len(exit_prefix):]
            exit_rule_counts[rule_id] = exit_rule_counts.get(rule_id, 0) + 1
            exit_events.append({
                "symbol": row.symbol,
                "at": row.filled_at,
                "rule_id": rule_id,
                "net_bps": _decimal_or_none(net_bps),
            })

        if sold == lot.held:
            lots[row.symbol] = _Lot()
        else:
            lot.held -= sold
            lot.cost = max(D("0"), lot.cost - average * sold)
            lot.self_amount -= own_amount
            lot.self_cost = max(D("0"), lot.self_cost - own_cost)

    resting_counts: dict[str, int] = {}
    resting_total = 0
    for row in paper.resting_orders:
        if not (float(start) <= row.created_at <= float(end)):
            continue
        if allowed and row.symbol not in allowed:
            continue
        if not row.strategy_id.startswith(entry_prefix):
            continue
        resting_total += 1
        if row.closed_at is not None and row.closed_at > float(end):
            key = "open_at_period_end"
        else:
            key = row.status or "unknown"
        resting_counts[key] = resting_counts.get(key, 0) + 1

    settle_days = sorted({
        datetime.fromtimestamp(float(event["at"]), tz=timezone.utc).date().isoformat()
        for event in exit_events
    })
    # ``net_mean_bps`` deliberately mirrors ``summarize_trades``: a plain
    # per-exit arithmetic mean so the diff against the backtest is like-for-like.
    # ``weighted_net_mean_bps`` keeps the amount-weighted view for reference.
    mean_bps = None if not exit_net_values else sum(exit_net_values, D("0")) / D(len(exit_net_values))
    weighted_bps = None if own_cost_basis_total <= 0 else realized_pnl / own_cost_basis_total * BPS
    return {
        "fill_count": len(entry_events) + len(exit_events),
        "entry_fill_count": len(entry_events),
        "exit_fill_count": len(exit_events),
        "round_trip_count": closed_sells,
        "settled_days": len(settle_days),
        "forced_close_count": 0,
        "realized_pnl_jpy": _decimal_or_none(realized_pnl),
        "carryover_pnl_jpy": _decimal_or_none(carryover_pnl),
        "carryover_only_exit_count": carryover_only_exits,
        "net_mean_bps": _decimal_or_none(mean_bps),
        "weighted_net_mean_bps": _decimal_or_none(weighted_bps),
        "ignored_unpaired_exit_count": ignored_unpaired,
        "exit_rule_counts": dict(sorted(exit_rule_counts.items())),
        "resting_order_count": resting_total,
        "resting_orders_by_status": dict(sorted(resting_counts.items())),
        "entry_events": entry_events,
        "exit_events": exit_events,
    }


def _match_events(
    expected: Iterable[Mapping[str, object]],
    actual: Iterable[Mapping[str, object]],
    *,
    tolerance_s: float = MATCH_TOLERANCE_S,
) -> tuple[int, int]:
    """Greedily match same-symbol timestamps; return (time_matches, rule_matches)."""
    remaining = sorted(list(actual), key=lambda item: float(item["at"]))
    used: set[int] = set()
    time_matches = 0
    rule_matches = 0
    for wanted in sorted(list(expected), key=lambda item: float(item["at"])):
        best_index: int | None = None
        best_delta: float | None = None
        for index, candidate in enumerate(remaining):
            if index in used or candidate.get("symbol") != wanted.get("symbol"):
                continue
            delta = abs(float(candidate["at"]) - float(wanted["at"]))
            if delta <= tolerance_s and (best_delta is None or delta < best_delta):
                best_index = index
                best_delta = delta
        if best_index is None:
            continue
        used.add(best_index)
        time_matches += 1
        if str(remaining[best_index].get("rule_id")) == str(wanted.get("rule_id")):
            rule_matches += 1
    return time_matches, rule_matches


def _sign(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if value > 0:
        return "positive"
    if value < 0:
        return "negative"
    return "zero"


def _comparison_payload(
    replay: Mapping[str, object],
    actual: Mapping[str, object],
) -> dict[str, object]:
    trades: tuple[BacktestTrade, ...] = replay["trades"]  # type: ignore[assignment]
    stats = replay["stats"]
    # PAPER has no period-end forced close, so exit-side comparisons use only
    # regular exits; forced closes stay visible in the overall counts.
    regular_trades = tuple(trade for trade in trades if not trade.forced_close)
    backtest_payload = {
        "trade_count": len(trades),
        "regular_trade_count": len(regular_trades),
        "entry_fill_count": len(trades),
        "exit_fill_count": len(trades),
        "regular_exit_fill_count": len(regular_trades),
        "fill_count": len(trades) * 2,
        "settled_days": stats.settled_days,
        "forced_close_count": stats.forced_close,
        "net_mean_bps": _decimal_or_none(stats.net_mean_bps),
        "gross_mean_bps": _decimal_or_none(stats.gross_mean_bps),
        "cost_mean_bps": _decimal_or_none(stats.cost_mean_bps),
    }
    paper_payload = {key: value for key, value in actual.items() if key not in {"entry_events", "exit_events"}}

    expected_entries = [
        {"symbol": trade.symbol, "at": trade.entry_at, "rule_id": trade.entry_rule_id}
        for trade in trades
    ]
    expected_exits = [
        {"symbol": trade.symbol, "at": trade.exit_at, "rule_id": trade.exit_rule_id}
        for trade in regular_trades
    ]
    entry_time_matches, entry_rule_matches = _match_events(expected_entries, actual.get("entry_events", ()))
    exit_time_matches, exit_rule_matches = _match_events(expected_exits, actual.get("exit_events", ()))

    bt_mean = stats.net_mean_bps
    raw_actual_mean = actual.get("net_mean_bps")
    actual_mean = None if raw_actual_mean is None else D(str(raw_actual_mean))
    bt_sign = _sign(bt_mean)
    actual_sign = _sign(actual_mean)
    diff_mean = None if bt_mean is None or actual_mean is None else bt_mean - actual_mean
    return {
        "backtest": backtest_payload,
        "paper": paper_payload,
        "diff": {
            "trade_count": len(trades) - int(actual.get("round_trip_count") or 0),
            "entry_fill_count": len(trades) - int(actual.get("entry_fill_count") or 0),
            "exit_fill_count": len(trades) - int(actual.get("exit_fill_count") or 0),
            "regular_exit_fill_count": len(regular_trades) - int(actual.get("exit_fill_count") or 0),
            "fill_count": len(trades) * 2 - int(actual.get("fill_count") or 0),
            "settled_days": stats.settled_days - int(actual.get("settled_days") or 0),
            "forced_close_count": stats.forced_close - int(actual.get("forced_close_count") or 0),
            "entry_fill_vs_resting_filled_count": (
                len(trades) - int((actual.get("resting_orders_by_status") or {}).get("filled", 0))
            ),
            "low_only_vs_resting_expired_count": (
                stats.low_only_count - int((actual.get("resting_orders_by_status") or {}).get("expired", 0))
            ),
            "net_mean_bps": _decimal_or_none(diff_mean),
            "backtest_net_sign": bt_sign,
            "paper_net_sign": actual_sign,
            "net_sign_match": None if bt_sign is None or actual_sign is None else bt_sign == actual_sign,
        },
        "timing": {
            "tolerance_s": MATCH_TOLERANCE_S,
            "entry_time_match_count": entry_time_matches,
            "entry_time_mismatch_count": len(trades) - entry_time_matches,
            "entry_rule_match_count": entry_rule_matches,
            "exit_time_match_count": exit_time_matches,
            "exit_time_mismatch_count": len(regular_trades) - exit_time_matches,
            "exit_reason_match_count": exit_rule_matches,
            "forced_close_excluded_from_exit_match": stats.forced_close,
        },
    }


def _gate_payload(result: BacktestResult) -> dict[str, object]:
    return {
        "decision": result.decision,
        "reason_code": result.reason_code,
        "gate_allows_candidate": result.gate_allows_candidate,
        "is_range": list(result.is_range) if result.is_range else None,
        "oos_range": list(result.oos_range) if result.oos_range else None,
        "is_days": result.is_days,
        "oos_days": result.oos_days,
        "is_stats": result.is_stats.payload() if result.is_stats else None,
        "oos_stats": result.oos_stats.payload() if result.oos_stats else None,
        "comparison_v3_stats": result.comparison_v3_stats.payload() if result.comparison_v3_stats else None,
        "gates": [
            {"gate": gate.gate, "passed": gate.passed, "reason_code": gate.reason_code, "detail": gate.detail}
            for gate in result.gates
        ],
    }


def _coverage_payload(
    ohlcv: OhlcvReadOnly,
    symbols: Sequence[str],
    *,
    start: float,
    end: float,
) -> dict[str, object]:
    if end <= start:
        return {"expected_symbol_days": 0, "complete_symbol_days": 0, "missing_symbol_days": 0, "complete_ratio": None}
    start_day = datetime.fromtimestamp(float(start), tz=timezone.utc).date()
    end_day = datetime.fromtimestamp(float(end) - 0.001, tz=timezone.utc).date()
    expected = (end_day - start_day).days + 1
    if expected <= 0:
        return {"expected_symbol_days": 0, "complete_symbol_days": 0, "missing_symbol_days": 0, "complete_ratio": None}
    total_complete = 0
    total_possible = expected * len(symbols)
    for symbol in symbols:
        complete = set(ohlcv.complete_days(symbol, start_day.isoformat(), end_day.isoformat()))
        current = start_day
        for _ in range(expected):
            total_complete += int(current.isoformat() in complete)
            current += timedelta(days=1)
    missing = max(0, total_possible - total_complete)
    ratio = None if total_possible == 0 else D(total_complete) / D(total_possible)
    return {
        "expected_symbol_days": total_possible,
        "complete_symbol_days": total_complete,
        "missing_symbol_days": missing,
        "complete_ratio": _rate(ratio),
    }


def _experiment_status(
    gate_result: BacktestResult,
    replay: Mapping[str, object],
    ohlcv: OhlcvReadOnly,
    coverage: Mapping[str, object],
) -> tuple[str, dict[str, int], bool]:
    """Classify one reconciled experiment and return its status-count deltas.

    The unavailable/timeout/coverage conditions are independent: an
    ``unavailable`` gate decision must not mask a replay timeout, and a gate
    that ran cleanly still cannot be ``ok`` when the active period has no
    complete OHLCV coverage at all.
    """
    unavailable = gate_result.decision == "unavailable" or not ohlcv.available
    timed_out = gate_result.decision == "timeout" or bool(replay.get("timed_out"))
    expected = int(coverage.get("expected_symbol_days") or 0)
    complete = int(coverage.get("complete_symbol_days") or 0)
    coverage_zero = expected > 0 and complete == 0
    deltas = {"partial": 0, "backtest_unavailable": 0, "backtest_timeout": 0, "ok": 0}
    if unavailable or timed_out or coverage_zero:
        deltas["partial"] = 1
    else:
        deltas["ok"] = 1
    if unavailable:
        deltas["backtest_unavailable"] = 1
    if timed_out:
        deltas["backtest_timeout"] = 1
    status = "partial" if deltas["partial"] else "ok"
    return status, deltas, coverage_zero


def reconcile_experiments(
    trading_dir: Path,
    *,
    limit: int = DEFAULT_EXPERIMENT_LIMIT,
    bootstrap_iterations: int = BOOTSTRAP_ITERATIONS,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    include_v3_comparison: bool = False,
    now: float | None = None,
) -> dict[str, object]:
    """Build the offline reconciliation report without mutating input state."""
    root = Path(trading_dir)
    generated_at = time.time() if now is None else float(now)
    records = load_experiment_records(root, limit=limit)
    paper = load_paper_state(root)
    ohlcv = OhlcvReadOnly(trading_ohlcv_db_path(root))
    experiments: list[dict[str, object]] = []
    gate_rows: list[BacktestResult] = []
    counts = {"ok": 0, "skipped": 0, "partial": 0, "backtest_unavailable": 0, "backtest_timeout": 0}
    valid_ends = [
        int(float(record.evaluated_at) * 1000) + 1
        for record in records
        if record.evaluated_at is not None and record.activated_at is not None
        and record.evaluated_at > record.activated_at
    ]
    cache_end_ms = max(valid_ends, default=0)
    bars_cache: dict[str, tuple[dict[str, object], ...]] = {}

    def cached_bars(symbol: str) -> tuple[dict[str, object], ...]:
        if symbol not in bars_cache:
            bars_cache[symbol] = _load_complete_bars(ohlcv, symbol, end_ms=cache_end_ms)
        return bars_cache[symbol]

    try:
        for record in records:
            base: dict[str, object] = {
                "experiment_id": record.experiment_id,
                "slot": record.slot,
                "scope": "symbol" if record.slot != COMMON_SLOT else "common",
            }
            skip_reason = _history_skip_reason(record)
            symbols_resolution = resolve_record_symbols(record, root, paper) if skip_reason is None else SymbolResolution((), "unavailable", None)
            if skip_reason is None:
                skip_reason = symbols_resolution.skip_reason
            if skip_reason is not None or record.spec is None or record.activated_at is None or record.evaluated_at is None:
                base.update({
                    "status": "skipped",
                    "skip_reason": skip_reason or "spec_unavailable",
                    "period": {
                        "activated_at": record.activated_at,
                        "evaluated_at": record.evaluated_at,
                    },
                })
                experiments.append(base)
                counts["skipped"] += 1
                continue

            symbols = symbols_resolution.symbols
            bars_by_symbol = {symbol: cached_bars(symbol) for symbol in symbols}
            horizon_ms = _preactivation_horizon_ms(record.activated_at)
            spreads, spread_sources, spread_payload = _resolve_spreads(
                ohlcv, paper, symbols, reference_s=max(0, horizon_ms - 1) / 1000.0
            )
            gate_result = _run_gate_backtest(
                record.spec,
                symbols,
                scope="symbol" if record.slot != COMMON_SLOT else "common",
                bars_by_symbol=bars_by_symbol,
                horizon_ms=horizon_ms,
                spreads=spreads,
                spread_sources=spread_sources,
                bootstrap_iterations=bootstrap_iterations,
                timeout_s=timeout_s,
                include_v3_comparison=include_v3_comparison,
            )
            if gate_result.gates:
                gate_rows.append(gate_result)
            replay = _run_active_replay(
                record.spec,
                symbols,
                bars_by_symbol=bars_by_symbol,
                activated_at=record.activated_at,
                evaluated_at=record.evaluated_at,
                spreads=spreads,
                timeout_s=timeout_s,
            )
            actual = _paper_actual_metrics(
                paper,
                record.experiment_id,
                symbols,
                start=record.activated_at,
                end=record.evaluated_at,
            )
            comparison = _comparison_payload(replay, actual)
            stats = replay["stats"]
            coverage = _coverage_payload(
                ohlcv,
                symbols,
                start=replay["window"]["start_ms"] / 1000.0,
                end=replay["window"]["end_ms"] / 1000.0,
            )
            status, status_counts, coverage_zero = _experiment_status(
                gate_result, replay, ohlcv, coverage
            )
            for key, value in status_counts.items():
                counts[key] += value
            base.update({
                "status": status,
                "skip_reason": None,
                "ohlcv_coverage_zero": coverage_zero,
                "symbols": list(symbols),
                "symbol_source": symbols_resolution.source,
                "period": {
                    "activated_at": record.activated_at,
                    "evaluated_at": record.evaluated_at,
                    "activated_utc": datetime.fromtimestamp(record.activated_at, tz=timezone.utc).isoformat(),
                    "evaluated_utc": datetime.fromtimestamp(record.evaluated_at, tz=timezone.utc).isoformat(),
                    "gate_horizon_utc": datetime.fromtimestamp(horizon_ms / 1000, tz=timezone.utc).isoformat(),
                },
                "data_coverage": coverage,
                "gate": _gate_payload(gate_result),
                "active_period_replay": {
                    "timed_out": replay["timed_out"],
                    "window": replay["window"],
                    "trade_count": len(replay["trades"]),
                    "settled_days": stats.settled_days,
                    "forced_close_count": stats.forced_close,
                    "net_mean_bps": _decimal_or_none(stats.net_mean_bps),
                },
                "comparison": comparison,
                "v4_fill_model": {
                    "close_limit_fill_count": len(replay["trades"]),
                    "low_touch_count": stats.low_touch_count,
                    "low_only_count": stats.low_only_count,
                },
                "spread": spread_payload,
                "input_status": {
                    "paper": {"status": paper.status, "reason_code": paper.reason_code},
                    "ohlcv": {"status": ohlcv.status, "reason_code": ohlcv.reason_code},
                },
            })
            experiments.append(base)
    finally:
        ohlcv.close()

    gate_summary: dict[str, object] = {
        "experiments_with_gate_evaluation": len(gate_rows),
        "accepted_count": sum(1 for item in gate_rows if item.decision == "accepted"),
        "rejected_count": sum(1 for item in gate_rows if item.decision == "rejected"),
    }
    gates: dict[str, object] = {}
    for gate_id in ("G1", "G2", "G3", "G4", "G5", "G6"):
        passed = 0
        failed = 0
        for result in gate_rows:
            detail = next((gate for gate in result.gates if gate.gate == gate_id), None)
            if detail is None:
                continue
            passed += int(detail.passed)
            failed += int(not detail.passed)
        evaluated = passed + failed
        gates[gate_id] = {
            "evaluated": evaluated,
            "pass_count": passed,
            "fail_count": failed,
            "pass_rate": None if evaluated == 0 else passed / evaluated,
        }
    gate_summary["gates"] = gates

    return {
        "schema_version": RECONCILE_SCHEMA_VERSION,
        "generated_at": generated_at,
        "experiment_count": len(experiments),
        "evaluated_count": counts["ok"] + counts["partial"],
        "skipped_count": counts["skipped"],
        "status_counts": counts,
        "input_status": {
            "paper": {"status": paper.status, "reason_code": paper.reason_code},
            "ohlcv": {"status": ohlcv.status, "reason_code": ohlcv.reason_code},
        },
        "gate_summary": gate_summary,
        "experiments": experiments,
        "notes": {
            "read_only": True,
            "writes": SKIP_NO_CHANGE_INPUTS,
            "known_approximations": [
                "資金割当・相関フィルター・板の順番待ちは再現しない",
                "common slot の銘柄集合は状態ファイルに履歴が無い場合、current_status/ledger_evidence の近似になる",
                "強制決済はバックテストの期間末処理であり、実PAPERの強制決済ではない",
                "G1-G6 は実験開始直前の UTC 完結日を horizon とする IS/OOS で再評価し、active_period_replay は activated_at-evaluated_at の突き合わせ用",
            ],
        },
    }


def _inside_directory(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def write_report(path: Path, trading_dir: Path, report: Mapping[str, object]) -> Path:
    """Write an explicit report below the private trading state directory."""
    root = Path(trading_dir).expanduser().resolve()
    raw_target = Path(path).expanduser()
    if not raw_target.is_absolute():
        raw_target = root / raw_target
    target = raw_target.resolve()
    if target == root or not _inside_directory(target, root):
        raise ValueError("--output must be a file inside the private trading state directory")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(report), handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        tmp.unlink(missing_ok=True)
    return target


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m docich.trading.backtest_reconcile",
        description="compare past PAPER strategy experiments with the offline M3 backtest (read-only inputs)",
    )
    parser.add_argument("--config", metavar="TOML", help="docich config used to resolve paths.state_dir")
    parser.add_argument("--state-dir", metavar="PATH", help="global state dir, or a trading state dir")
    parser.add_argument("--trading-dir", metavar="PATH", help="private trading state directory (overrides --state-dir)")
    parser.add_argument("--output", metavar="PATH", help="write JSON report inside the private trading state dir; default stdout only")
    parser.add_argument("--limit", type=int, default=DEFAULT_EXPERIMENT_LIMIT, metavar="N", help="maximum past experiments (default 20)")
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S, metavar="SECONDS")
    parser.add_argument("--bootstrap-iterations", type=int, default=BOOTSTRAP_ITERATIONS, metavar="N")
    parser.add_argument("--include-v3-comparison", action="store_true", help="also run the v3 comparison replay in gate evaluation")
    parser.add_argument("--now", type=float, default=None, metavar="EPOCH", help=argparse.SUPPRESS)
    return parser


def _resolve_trading_dir(args) -> Path:
    if args.trading_dir:
        return Path(args.trading_dir).expanduser()
    if args.state_dir:
        candidate = Path(args.state_dir).expanduser()
        markers = (
            candidate / "paper.sqlite3",
            candidate / "paper_strategy_evaluation_history.json",
            candidate / "ohlcv" / "ohlcv_5m.sqlite",
        )
        if candidate.name == "trading" or any(path.exists() for path in markers):
            return candidate
        return candidate / "trading"
    if args.config:
        from ..config import load_global
        config = load_global(Path.cwd(), config_path=Path(args.config).expanduser())
        return config.state_dir / "trading"
    return Path.cwd() / "run" / "trading"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.limit < 0 or args.timeout_s < 0 or args.bootstrap_iterations < 0:
        print("backtest_reconcile: limit/timeout/bootstrap iterations must be non-negative", file=sys.stderr)
        return 2
    trading_dir = _resolve_trading_dir(args)
    try:
        report = reconcile_experiments(
            trading_dir,
            limit=args.limit,
            bootstrap_iterations=args.bootstrap_iterations,
            timeout_s=args.timeout_s,
            include_v3_comparison=args.include_v3_comparison,
            now=args.now,
        )
    except Exception as exc:
        print(f"backtest_reconcile: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.output:
        try:
            written = write_report(Path(args.output), trading_dir, report)
        except (OSError, ValueError) as exc:
            print(f"backtest_reconcile: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({
            "schema_version": RECONCILE_SCHEMA_VERSION,
            "written": True,
            "output": str(written),
            "experiment_count": report["experiment_count"],
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    else:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
