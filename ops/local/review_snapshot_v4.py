#!/usr/bin/env python3
"""Read-only PAPER v4 review snapshot for the production trading state.

Run from the repository root on the VM::

    PYTHONPATH=src .venv-trading/bin/python ops/local/review_snapshot_v4.py

The default state directory is ``run-soren-live`` next to this checkout.  The
script only reads SQLite files with ``mode=ro`` and fixed JSON state files; it
never creates, modifies, or deletes runtime state.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import datetime as dt
from decimal import Decimal, DecimalException
import json
import math
from pathlib import Path
import re
import sqlite3
import statistics
import sys
import time
from typing import Iterable, Mapping

from docich.trading.cell_metrics import aggregate_cell_metrics
from docich.trading.performance import build_performance
from docich.trading.promotion_shadow import build_promotion_shadow

SCHEMA_VERSION = 1
V4_COST_MODEL = "paper-cost-v4"
MAX_JSON_BYTES = 2 * 1024 * 1024
CACHE_BAR_SECONDS = 300
EDGE_RE = re.compile(r"edge_below_cost(?::[A-Za-z0-9_-]+)?")
BTC_ETH = {"BTC/JPY", "ETH/JPY"}
D = Decimal


def _dec(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = value if isinstance(value, Decimal) else D(str(value))
    except (DecimalException, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def _float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    try:
        return dt.datetime.fromtimestamp(float(epoch), tz=dt.timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _parse_since(text: str) -> float:
    value = str(text).strip()
    try:
        stamp = float(value)
        if math.isfinite(stamp) and stamp >= 0:
            return stamp
    except ValueError:
        pass
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--since must be epoch seconds or ISO 8601") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    stamp = moment.timestamp()
    if not math.isfinite(stamp) or stamp < 0:
        raise argparse.ArgumentTypeError("--since must be a non-negative timestamp")
    return stamp


def _connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _read_fill_rows(db_path: Path) -> tuple[list[dict[str, object]], str | None]:
    """Read every paper fill (malformed rows are dropped, never repaired)."""
    if not db_path.is_file():
        return [], "ledger_missing"
    conn = None
    try:
        conn = _connect_ro(db_path)
        columns = _table_columns(conn, "paper_fills")
        if not columns:
            return [], "paper_fills_missing"
        required = {
            "fill_id", "opportunity_id", "strategy_id", "symbol", "side", "quote",
            "amount", "price", "quote_notional", "reference_notional", "reason_code", "filled_at",
        }
        if not required <= columns:
            return [], "paper_fills_schema_invalid"
        signal_column = "signal_context" if "signal_context" in columns else "NULL"
        cost_column = "cost_context" if "cost_context" in columns else "NULL"
        rows = conn.execute(
            f"""SELECT rowid, fill_id, opportunity_id, strategy_id, symbol, side, quote,
                       amount, price, quote_notional, reference_notional, reason_code,
                       filled_at, {signal_column}, {cost_column}
                  FROM paper_fills ORDER BY filled_at, rowid"""
        ).fetchall()
    except (OSError, sqlite3.Error):
        return [], "ledger_read_error"
    finally:
        if conn is not None:
            conn.close()

    result = []
    for row in rows:
        stamp = _float(row[12])
        amount = _dec(row[7])
        price = _dec(row[8])
        if stamp is None or amount is None or price is None or amount <= 0 or price <= 0:
            continue
        side = str(row[5])
        if side not in {"buy", "sell"}:
            continue
        result.append({
            "rowid": int(row[0]),
            "fill_id": str(row[1]),
            "opportunity_id": str(row[2]),
            "strategy_id": str(row[3]),
            "symbol": str(row[4]),
            "side": side,
            "quote": str(row[6]),
            "amount": amount,
            "price": price,
            "quote_notional": _dec(row[9]),
            "reference_notional": _dec(row[10]),
            "reason_code": str(row[11]),
            "filled_at": stamp,
            "signal_context": row[13],
            "cost_context": row[14],
        })
    return result, None


def _read_resting_rows(db_path: Path) -> tuple[list[dict[str, object]], str | None]:
    if not db_path.is_file():
        return [], "ledger_missing"
    conn = None
    try:
        conn = _connect_ro(db_path)
        columns = _table_columns(conn, "paper_resting_orders")
        if not columns:
            return [], "paper_resting_orders_missing"
        required = {
            "order_id", "opportunity_id", "strategy_id", "symbol", "side", "quote",
            "amount", "limit_price", "quote_notional", "reference_notional", "reason_code",
            "experiment_key", "created_at", "expires_at", "status",
        }
        if not required <= columns:
            return [], "paper_resting_orders_schema_invalid"
        signal_column = "signal_context" if "signal_context" in columns else "NULL"
        placed_column = "placed_bar_start" if "placed_bar_start" in columns else "NULL"
        closed_column = "closed_at" if "closed_at" in columns else "NULL"
        reason_column = "close_reason" if "close_reason" in columns else "NULL"
        rows = conn.execute(
            f"""SELECT rowid, order_id, opportunity_id, strategy_id, symbol, side, quote,
                       amount, limit_price, quote_notional, reference_notional, reason_code,
                       experiment_key, {signal_column}, created_at, expires_at, {placed_column},
                       status, {closed_column}, {reason_column}
                  FROM paper_resting_orders ORDER BY created_at, rowid"""
        ).fetchall()
    except (OSError, sqlite3.Error):
        return [], "ledger_read_error"
    finally:
        if conn is not None:
            conn.close()

    result = []
    for row in rows:
        created = _float(row[14])
        amount = _dec(row[7])
        limit = _dec(row[8])
        if created is None or amount is None or limit is None or amount <= 0 or limit <= 0:
            continue
        result.append({
            "rowid": int(row[0]),
            "order_id": str(row[1]),
            "opportunity_id": str(row[2]),
            "strategy_id": str(row[3]),
            "symbol": str(row[4]),
            "side": str(row[5]),
            "quote": str(row[6]),
            "amount": amount,
            "limit_price": limit,
            "reason_code": str(row[11]),
            "experiment_key": str(row[12]),
            "created_at": created,
            "expires_at": _float(row[15]),
            "placed_bar_start": _float(row[16]),
            "status": str(row[17]),
            "closed_at": _float(row[18]),
            "close_reason": None if row[19] is None else str(row[19]),
        })
    return result, None


def _cost_context(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    try:
        data = json.loads(str(value))
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _cost_model(value: object) -> str:
    if value is None:
        return "missing"
    context = _cost_context(value)
    if context is None:
        return "invalid"
    model = context.get("model")
    return str(model) if isinstance(model, str) and model else "missing"


def _is_v4_buy(fill: Mapping[str, object]) -> bool:
    return fill.get("side") == "buy" and _cost_model(fill.get("cost_context")) == V4_COST_MODEL


def _experiment_key(strategy_id: object) -> str:
    parts = str(strategy_id).split(":")
    if len(parts) >= 3 and parts[0] in {"lab", "lab-exit"} and parts[1]:
        return parts[1]
    return str(strategy_id) or "unknown"


def _infer_since(
    fills: Iterable[Mapping[str, object]],
    resting: Iterable[Mapping[str, object]],
    *,
    now: float,
) -> tuple[float, str]:
    stamps = [float(fill["filled_at"]) for fill in fills if _is_v4_buy(fill)]
    stamps.extend(float(order["created_at"]) for order in resting)
    if stamps:
        return min(stamps), "first_v4_fill_or_resting_order"
    # Without v4 evidence there is no trustworthy deployment time in runtime
    # state.  Be conservative rather than presenting pre-v4 history as
    # "since v4"; the caller can still pass --since explicitly.
    return float(now), "no_v4_evidence_since_set_to_now"


def _fills_summary(fills: list[dict[str, object]], *, since: float) -> dict[str, object]:
    selected = [fill for fill in fills if float(fill["filled_at"]) >= since]
    by_model: Counter[str] = Counter()
    triggers: Counter[str] = Counter()
    symbols: dict[str, Counter[str]] = defaultdict(Counter)
    for fill in selected:
        model = _cost_model(fill.get("cost_context"))
        side = str(fill["side"])
        symbol = str(fill["symbol"])
        by_model[model] += 1
        symbols[symbol]["total"] += 1
        symbols[symbol][side] += 1
        if _is_v4_buy(fill):
            symbols[symbol]["v4_buy"] += 1
            context = _cost_context(fill.get("cost_context")) or {}
            trigger = context.get("fill_trigger")
            triggers[str(trigger) if trigger else "missing"] += 1
    return {
        "total": len(selected),
        "buy": sum(1 for fill in selected if fill["side"] == "buy"),
        "sell": sum(1 for fill in selected if fill["side"] == "sell"),
        "by_model": dict(sorted(by_model.items())),
        "maker_fill_trigger": dict(sorted(triggers.items())),
        "by_symbol": {
            symbol: dict(sorted(counts.items()))
            for symbol, counts in sorted(symbols.items())
        },
    }


def _resting_summary(orders: list[dict[str, object]], *, since: float) -> dict[str, object]:
    selected = [order for order in orders if float(order["created_at"]) >= since]
    by_status: Counter[str] = Counter(str(order["status"]) for order in selected)
    symbols: dict[str, Counter[str]] = defaultdict(Counter)
    for order in selected:
        symbol = str(order["symbol"])
        symbols[symbol]["placed"] += 1
        symbols[symbol][str(order["status"])] += 1
    by_symbol = {}
    for symbol, counts in sorted(symbols.items()):
        placed = int(counts["placed"])
        filled = int(counts["filled"])
        by_symbol[symbol] = {
            **dict(sorted(counts.items())),
            "fill_rate": (filled / placed) if placed else None,
        }
    placed = len(selected)
    filled = int(by_status["filled"])
    return {
        "placed": placed,
        "by_status": dict(sorted(by_status.items())),
        "fill_rate": (filled / placed) if placed else None,
        "by_symbol": by_symbol,
    }


def _new_lot(fill: Mapping[str, object]) -> dict[str, object]:
    context = _cost_context(fill.get("cost_context")) or {}
    return {
        "fill_id": str(fill["fill_id"]),
        "symbol": str(fill["symbol"]),
        "strategy_id": str(fill["strategy_id"]),
        "experiment": _experiment_key(fill["strategy_id"]),
        "original_amount": fill["amount"],
        "remaining": fill["amount"],
        "price": fill["price"],
        "limit": _dec(context.get("limit")),
        "filled_at": float(fill["filled_at"]),
        "is_v4": _is_v4_buy(fill),
    }


def _replay_fifo(fills: list[dict[str, object]]) -> tuple[list[dict[str, object]], dict[str, dict[str, object]], int]:
    """Replay the account FIFO and return v4-lot consumption records.

    The replay uses every fill, including pre-v4 inventory, so a sell consumes
    older lots before a v4 lot.  Only consumption of lots whose buy cost model
    is ``paper-cost-v4`` is returned.
    """
    pools: dict[str, deque[dict[str, object]]] = defaultdict(deque)
    v4_buys: dict[str, dict[str, object]] = {}
    consumptions: list[dict[str, object]] = []
    unpaired = 0
    for fill in fills:
        symbol = str(fill["symbol"])
        amount = fill["amount"]
        assert isinstance(amount, Decimal)
        if fill["side"] == "buy":
            lot = _new_lot(fill)
            pools[symbol].append(lot)
            if lot["is_v4"]:
                v4_buys[lot["fill_id"]] = lot
            continue

        remaining = amount
        if not pools[symbol]:
            unpaired += 1
            continue
        while remaining > 0 and pools[symbol]:
            lot = pools[symbol][0]
            lot_remaining = lot["remaining"]
            assert isinstance(lot_remaining, Decimal)
            take = min(remaining, lot_remaining)
            if lot["is_v4"]:
                consumptions.append({
                    "buy_fill_id": lot["fill_id"],
                    "buy_strategy_id": lot["strategy_id"],
                    "experiment": lot["experiment"],
                    "symbol": symbol,
                    "quantity": take,
                    "buy_price": lot["price"],
                    "buy_limit": lot["limit"],
                    "buy_at": lot["filled_at"],
                    "sell_fill_id": str(fill["fill_id"]),
                    "sell_strategy_id": str(fill["strategy_id"]),
                    "sell_experiment": _experiment_key(fill["strategy_id"]),
                    "sell_price": fill["price"],
                    "sell_at": float(fill["filled_at"]),
                })
            lot["remaining"] = lot_remaining - take
            remaining -= take
            if lot["remaining"] <= 0:
                pools[symbol].popleft()
        if remaining > 0:
            unpaired += 1
    return consumptions, v4_buys, unpaired


def _roundtrip_groups(consumptions: list[dict[str, object]]) -> list[dict[str, object]]:
    groups: dict[tuple[str, str, str], dict[str, object]] = {}
    for item in consumptions:
        key = (str(item["sell_fill_id"]), str(item["symbol"]), str(item["experiment"]))
        group = groups.get(key)
        if group is None:
            group = {
                "sell_fill_id": key[0],
                "symbol": key[1],
                "experiment": key[2],
                "quantity": D("0"),
                "cost": D("0"),
                "proceeds": D("0"),
                "opened_at": float(item["buy_at"]),
                "closed_at": float(item["sell_at"]),
                "sell_strategy_id": item["sell_strategy_id"],
            }
            groups[key] = group
        qty = item["quantity"]
        assert isinstance(qty, Decimal)
        assert isinstance(item["buy_price"], Decimal)
        assert isinstance(item["sell_price"], Decimal)
        group["quantity"] += qty
        group["cost"] += qty * item["buy_price"]
        group["proceeds"] += qty * item["sell_price"]
        group["opened_at"] = min(float(group["opened_at"]), float(item["buy_at"]))
        group["closed_at"] = max(float(group["closed_at"]), float(item["sell_at"]))
    result = []
    for group in groups.values():
        cost = group["cost"]
        if cost <= 0:
            continue
        pnl = group["proceeds"] - cost
        group["net_return"] = pnl / cost
        group["pnl"] = pnl
        result.append(group)
    result.sort(key=lambda item: (float(item["closed_at"]), str(item["sell_fill_id"])))
    return result


def _roundtrip_stats(rows: list[dict[str, object]]) -> dict[str, object]:
    count = len(rows)
    if not rows:
        return {
            "count": 0,
            "wins": 0,
            "win_rate": None,
            "mean_net_return_pct": None,
            "total_realized_pnl_jpy": "0",
        }
    wins = sum(1 for row in rows if row["pnl"] > 0)
    mean_return = sum(float(row["net_return"]) for row in rows) / count
    total_pnl = sum((row["pnl"] for row in rows), D("0"))
    return {
        "count": count,
        "wins": wins,
        "win_rate": wins / count,
        "mean_net_return_pct": mean_return * 100.0,
        "total_realized_pnl_jpy": str(total_pnl),
    }


def _v4_round_trips(fills: list[dict[str, object]], *, since: float) -> tuple[dict[str, object], list[dict[str, object]], dict[str, dict[str, object]]]:
    consumptions, v4_buys, unpaired = _replay_fifo(fills)
    groups = [row for row in _roundtrip_groups(consumptions) if float(row["closed_at"]) >= since]
    by_symbol_rows: dict[str, list[dict[str, object]]] = defaultdict(list)
    by_experiment_rows: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in groups:
        by_symbol_rows[str(row["symbol"])].append(row)
        by_experiment_rows[str(row["experiment"])].append(row)
    payload = {
        "method": "fifo",
        "accounting_note": (
            "全約定を FIFO で再生し、paper-cost-v4 の買いロットが消費された部分だけを "
            "売り約定ごと・買い実験ごとに集計。v4 買い価格にはメイカーリベート、"
            "v3 売り価格にはテイカー費用が既に含まれる。"
        ),
        "experiment_grouping": "entry_strategy_experiment",
        "unpaired_sell_events": unpaired,
        "overall": _roundtrip_stats(groups),
        "btc_eth_only": _roundtrip_stats([row for row in groups if row["symbol"] in BTC_ETH]),
        "by_symbol": {
            symbol: _roundtrip_stats(rows)
            for symbol, rows in sorted(by_symbol_rows.items())
        },
        "by_experiment": {
            experiment: _roundtrip_stats(rows)
            for experiment, rows in sorted(by_experiment_rows.items())
        },
    }
    return payload, consumptions, v4_buys


def _read_json(path: Path) -> tuple[dict[str, object] | None, str | None]:
    try:
        if not path.is_file() or path.stat().st_size > MAX_JSON_BYTES:
            return None, "missing_or_too_large"
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "read_error"
    return (data if isinstance(data, dict) else None), (None if isinstance(data, dict) else "not_an_object")


def _market_histories(cache_path: Path) -> dict[str, list[tuple[float, Decimal]]]:
    data, error = _read_json(cache_path)
    if data is None:
        return {}
    raw_symbols = data.get("symbols")
    result: dict[str, list[tuple[float, Decimal]]] = {}
    if not isinstance(raw_symbols, Mapping):
        return result
    for symbol, entry in raw_symbols.items():
        if not isinstance(entry, Mapping):
            continue
        rows = entry.get("history")
        if not isinstance(rows, list):
            continue
        parsed: list[tuple[float, Decimal]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            stamp = _float(row.get("timestamp"))
            close = _dec(row.get("close"))
            if stamp is not None and close is not None and close > 0:
                parsed.append((stamp, close))
        if parsed:
            result[str(symbol)] = sorted(parsed)
    return result


def _cached_close(rows: list[tuple[float, Decimal]], target: float) -> Decimal | None:
    """Close of the cached 5-minute bar whose end first reaches ``target``.

    ``market_cache.history[].timestamp`` is the bar *start*.  A close exactly at
    the target therefore comes from the bar started ``CACHE_BAR_SECONDS``
    earlier; for a target inside a bar, the first knowable close is that bar's
    end.  Bars starting after the target are not a substitute for a missing
    covering bar.
    """
    for stamp, close in rows:
        if stamp > target + 1e-9:
            return None
        if stamp + CACHE_BAR_SECONDS >= target - 1e-9:
            return close
    return None


def _bps_distribution(values: list[float]) -> dict[str, object]:
    if not values:
        return {"count": 0, "mean_bps": None, "median_bps": None,
                "negative_count": 0, "negative_fraction": None}
    negative = sum(1 for value in values if value < 0)
    return {
        "count": len(values),
        "mean_bps": statistics.fmean(values),
        "median_bps": statistics.median(values),
        "negative_count": negative,
        "negative_fraction": negative / len(values),
    }


def _adverse_selection(
    consumptions: list[dict[str, object]],
    v4_buys: dict[str, dict[str, object]],
    histories: dict[str, list[tuple[float, Decimal]]],
    *,
    since: float,
) -> dict[str, object]:
    by_buy: dict[str, list[dict[str, object]]] = defaultdict(list)
    for item in consumptions:
        by_buy[str(item["buy_fill_id"])].append(item)

    exit_values: list[float] = []
    horizon_values = {5: [], 15: [], 30: []}
    missing = {"exit_not_sold": 0, "exit_missing_price": 0,
               "m5_no_cache": 0, "m15_no_cache": 0, "m30_no_cache": 0}
    selected = [lot for lot in v4_buys.values() if float(lot["filled_at"]) >= since]
    for lot in selected:
        entry = lot["limit"] if isinstance(lot["limit"], Decimal) and lot["limit"] > 0 else lot["price"]
        if not isinstance(entry, Decimal) or entry <= 0:
            missing["exit_missing_price"] += 1
            continue
        rows = by_buy.get(str(lot["fill_id"]), [])
        if rows:
            quantity = sum((row["quantity"] for row in rows), D("0"))
            weighted = sum((row["quantity"] * row["sell_price"] for row in rows), D("0"))
            if quantity > 0:
                exit_price = weighted / quantity
                exit_values.append(float((exit_price / entry - D("1")) * D("10000")))
            else:
                missing["exit_missing_price"] += 1
        else:
            missing["exit_not_sold"] += 1

        history = histories.get(str(lot["symbol"]), [])
        for minutes in (5, 15, 30):
            close = _cached_close(history, float(lot["filled_at"]) + minutes * 60.0)
            key = f"m{minutes}"
            if close is None:
                missing[f"{key}_no_cache"] += 1
                continue
            horizon_values[minutes].append(float((close / entry - D("1")) * D("10000")))

    return {
        "entry_price_basis": "cost_context.limit_when_present_else_fill_price",
        "exit_price_policy": "quantity_weighted_average_of_fifo_consuming_sells",
        "market_lookup": "first_5m_bar_close_at_or_after_target_timestamp_is_bar_start",
        "v4_buy_count": len(selected),
        "exit": _bps_distribution(exit_values),
        "m5": _bps_distribution(horizon_values[5]),
        "m15": _bps_distribution(horizon_values[15]),
        "m30": _bps_distribution(horizon_values[30]),
        "missing": missing,
    }


def _compact_cells(cell_result: Mapping[str, object]) -> dict[str, object]:
    rows = []
    for cell in cell_result.get("cells") if isinstance(cell_result.get("cells"), list) else []:
        if not isinstance(cell, Mapping):
            continue
        blocks_v3 = cell.get("return_blocks_v3")
        blocks = blocks_v3 if isinstance(blocks_v3, list) else []
        rows.append({
            "experiment_id": cell.get("experiment_id"),
            "symbol": cell.get("symbol"),
            "closed_sells": cell.get("closed_sells"),
            "wins": cell.get("wins"),
            "corrected_wins": cell.get("corrected_wins"),
            "realized_pnl_jpy": cell.get("realized_pnl_jpy"),
            "corrected_realized_pnl_jpy": cell.get("corrected_realized_pnl_jpy"),
            "carry_in_fraction": cell.get("carry_in_fraction"),
            "v3_day_blocks": len(blocks),
            "v3_days": [item.get("day") for item in blocks if isinstance(item, Mapping)],
        })
    return {"count": len(rows), "cells": rows}


def _positions_from_fills(fills: list[dict[str, object]]) -> dict[str, Decimal]:
    positions: dict[str, Decimal] = defaultdict(lambda: D("0"))
    for fill in fills:
        amount = fill["amount"]
        assert isinstance(amount, Decimal)
        positions[str(fill["symbol"])] += amount if fill["side"] == "buy" else -amount
    return {symbol: amount for symbol, amount in positions.items() if amount != 0}


def _prices_from_cache(cache_path: Path) -> dict[str, Decimal]:
    data, _error = _read_json(cache_path)
    prices: dict[str, Decimal] = {}
    raw_symbols = data.get("symbols") if isinstance(data, dict) else None
    if not isinstance(raw_symbols, Mapping):
        return prices
    for symbol, entry in raw_symbols.items():
        if not isinstance(entry, Mapping):
            continue
        price = _dec(entry.get("last_close"))
        if price is None:
            rows = entry.get("history")
            if isinstance(rows, list) and rows:
                for row in reversed(rows):
                    if isinstance(row, Mapping):
                        price = _dec(row.get("close"))
                        if price is not None:
                            break
        if price is not None and price > 0:
            prices[str(symbol)] = price
    return prices


def _paper_worker_summary(status: dict[str, object] | None, *, now: float) -> dict[str, object]:
    if status is None:
        return {"available": False}
    last_cycle = _float(status.get("last_cycle_at"))
    heartbeat = _float(status.get("heartbeat_at"))
    return {
        "available": True,
        "worker_state": status.get("worker_state"),
        "last_cycle_at": last_cycle,
        "last_cycle_age_s": None if last_cycle is None else max(0.0, now - last_cycle),
        "heartbeat_at": heartbeat,
        "heartbeat_age_s": None if heartbeat is None else max(0.0, now - heartbeat),
        "snapshot_id": status.get("snapshot_id"),
        "market_count": status.get("market_count"),
        "eligible_symbol_count": len(status.get("eligible_symbols") or []) if isinstance(status.get("eligible_symbols"), list) else None,
        "worker_summary": status.get("worker_summary") if isinstance(status.get("worker_summary"), dict) else {},
        "signal_summary": status.get("signal_summary") if isinstance(status.get("signal_summary"), dict) else {},
    }


def _latest_skips(status: dict[str, object] | None) -> dict[str, object]:
    if status is None:
        return {"available": False, "count": 0, "by_reason": {}, "decisions": []}
    raw_codes = status.get("skipped_reason_codes")
    codes = [str(item) for item in raw_codes] if isinstance(raw_codes, list) else []
    counts = Counter(codes)
    raw_details = status.get("skipped_decisions")
    details = [dict(item) for item in raw_details if isinstance(item, Mapping)] if isinstance(raw_details, list) else []
    return {
        "available": True,
        "count": len(codes),
        "by_reason": dict(sorted(counts.items())),
        "decisions": details[:16],
    }


def _candidate_edge_files(trading_dir: Path) -> list[Path]:
    names = {
        "paper_improve_status.json",
        "paper_improve_slots_status.json",
        "paper_improve_slots_state.json",
        "paper_strategy_evaluation.json",
        "paper_strategy_evaluation_history.json",
    }
    paths = [trading_dir / name for name in sorted(names)]
    slots = trading_dir / "slots"
    try:
        slot_dirs = sorted((item for item in slots.iterdir() if item.is_dir()), key=lambda item: item.name) if slots.is_dir() else []
    except OSError:
        slot_dirs = []
    for directory in slot_dirs:
        paths.extend(directory / name for name in (
            "paper_strategy_evaluation.json",
            "paper_strategy_evaluation_history.json",
        ))
    return paths


def _walk_strings(value: object, path: str = "$", *, depth: int = 0) -> Iterable[tuple[str, str]]:
    if depth > 8:
        return
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _walk_strings(item, f"{path}.{key}", depth=depth + 1)
    elif isinstance(value, list):
        for index, item in enumerate(value[:200]):
            yield from _walk_strings(item, f"{path}[{index}]", depth=depth + 1)


def _edge_below_cost_rejections(trading_dir: Path) -> dict[str, object]:
    occurrences: dict[tuple[str, str, str], None] = {}
    unreadable: list[str] = []
    for path in _candidate_edge_files(trading_dir):
        data, error = _read_json(path)
        rel = str(path.relative_to(trading_dir)) if path.is_relative_to(trading_dir) else path.name
        if data is None:
            if path.exists():
                unreadable.append(rel)
            continue
        for json_path, text in _walk_strings(data):
            for match in EDGE_RE.finditer(text):
                occurrences[(rel, json_path, match.group(0))] = None
    rows = [
        {"file": file, "json_path": json_path, "reason": reason}
        for file, json_path, reason in sorted(occurrences)
    ]
    by_reason = Counter(row["reason"] for row in rows)
    by_file = Counter(row["file"] for row in rows)
    return {
        "total": len(rows),
        "by_reason": dict(sorted(by_reason.items())),
        "by_file": dict(sorted(by_file.items())),
        "occurrences": rows[:200],
        "truncated": len(rows) > 200,
        "unreadable_files": sorted(unreadable),
        "coverage_note": "永続化されている現行/履歴JSONに残る文字列だけを数える。上書き済みの改善statusは遡れない。",
    }


def _live_overview_snapshot(state_dir: Path, *, now: float) -> dict[str, object]:
    try:
        from docich.trading.live.ledger import LiveLedger
        from docich.trading.live.overview import live_overview
        from docich.trading.live.paths import live_layout
    except Exception:
        return {"ledger_readable": False, "reason": "live_modules_unavailable"}
    layout = live_layout(state_dir)
    if not layout.ledger_path.is_file():
        return {"ledger_readable": False, "reason": "ledger_missing"}
    ledger = None
    try:
        ledger = LiveLedger.open_readonly(layout)
        return live_overview(ledger, now=now)
    except Exception:
        return {"ledger_readable": False, "reason": "ledger_read_error"}
    finally:
        if ledger is not None:
            try:
                ledger.close()
            except Exception:
                pass


def _live_control_snapshot(state_dir: Path, *, now: float) -> dict[str, object]:
    try:
        from docich.trading.live.control import describe_control
        from docich.trading.live.paths import live_layout
    except Exception:
        return {"available": False, "error": "live_control_module_unavailable"}
    try:
        described = describe_control(state_dir, now=now)
    except Exception:
        return {"available": False, "error": "live_control_read_error"}
    path = live_layout(state_dir).control_path
    return {
        "available": path.is_file(),
        "state": described.get("state"),
        "mode": described.get("mode"),
        "is_shadow": described.get("mode") == "shadow",
        "updated_at": described.get("updated_at"),
        "updated_by": described.get("updated_by"),
        "reasons": described.get("reasons") if isinstance(described.get("reasons"), list) else [],
    }


def _promotion_status_snapshot(state_dir: Path) -> dict[str, object]:
    try:
        from docich.trading.live.paths import live_layout
        path = live_layout(state_dir).root / "promotion_status.json"
    except Exception:
        path = state_dir / "trading-live" / "promotion_status.json"
    data, error = _read_json(path)
    if data is None:
        return {"available": False, "error": error or "missing"}
    return {
        "available": True,
        "status": data.get("status"),
        "reason": data.get("reason"),
        "judged_at": data.get("judged_at"),
        "changes": data.get("changes") if isinstance(data.get("changes"), list) else [],
        "free": data.get("free"),
        "rejected_count": len(data.get("rejected") or []) if isinstance(data.get("rejected"), list) else 0,
    }


def build_snapshot(state_dir: Path | str, *, since: float | None = None, now: float | None = None) -> dict[str, object]:
    state = Path(state_dir)
    trading = state / "trading"
    paper_db = trading / "paper.sqlite3"
    cache_path = trading / "market_cache.json"
    moment = float(time.time() if now is None else now)

    fills, fills_error = _read_fill_rows(paper_db)
    resting, resting_error = _read_resting_rows(paper_db)
    inferred_since, since_source = _infer_since(fills, resting, now=moment)
    if since is not None:
        since_value = float(since)
        since_source = "argument"
    else:
        since_value = inferred_since

    status, status_error = _read_json(trading / "status.json")
    cell_metrics = aggregate_cell_metrics(paper_db)
    consumptions_payload, consumptions, v4_buys = _v4_round_trips(fills, since=since_value)
    histories = _market_histories(cache_path)
    positions = _positions_from_fills(fills)
    prices = _prices_from_cache(cache_path)
    capital = "10000"
    if isinstance(status, dict) and status.get("capital_reference") is not None:
        capital = str(status.get("capital_reference"))
    try:
        performance = build_performance(
            paper_db,
            capital_reference=capital,
            positions=positions,
            prices=prices,
            now=moment,
            market_cache_path=cache_path,
            interval_start=since_value,
        )
    except Exception as exc:
        performance = {"ledger_status": "unavailable", "ledger_reason_code": f"performance_error:{type(exc).__name__}"}

    errors = [error for error in (fills_error, resting_error, status_error) if error]
    return {
        "schema_version": SCHEMA_VERSION,
        "read_only": True,
        "now": moment,
        "now_iso": _iso(moment),
        "since": since_value,
        "since_iso": _iso(since_value),
        "since_source": since_source,
        "input_errors": errors,
        "fills_since_v4": _fills_summary(fills, since=since_value),
        "resting_orders_since_v4": _resting_summary(resting, since=since_value),
        "v3plus_cells": _compact_cells(cell_metrics),
        "cell_metrics_status": {
            "status": cell_metrics.get("status"),
            "reason_code": cell_metrics.get("reason_code"),
            "ignored_unpaired_sells": cell_metrics.get("ignored_unpaired_sells"),
            "buy_fee_correction": cell_metrics.get("buy_fee_correction"),
        },
        "promotion_shadow_v4": build_promotion_shadow(trading),
        "paper_worker_summary": _paper_worker_summary(status, now=moment),
        "paper_latest_cycle_skips": _latest_skips(status),
        "paper_performance": performance,
        "live": _live_overview_snapshot(state, now=moment),
        "live_promotion_status": _promotion_status_snapshot(state),
        "v4_round_trips": consumptions_payload,
        "v4_adverse_selection": _adverse_selection(
            consumptions, v4_buys, histories, since=since_value
        ),
        "edge_below_cost_rejections": _edge_below_cost_rejections(trading),
        "live_control": _live_control_snapshot(state, now=moment),
    }


def _default_state_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "run-soren-live"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=_default_state_dir(),
                        help="state root containing trading/ and trading-live/ (default: run-soren-live)")
    parser.add_argument("--since", type=_parse_since, default=None,
                        help="epoch seconds or ISO 8601; default is the first v4 fill/resting order, or now when none exists")
    args = parser.parse_args(argv)
    try:
        snapshot = build_snapshot(args.state_dir, since=args.since)
    except Exception as exc:
        print(json.dumps({
            "schema_version": SCHEMA_VERSION,
            "status": "error",
            "error": type(exc).__name__,
        }, ensure_ascii=False, sort_keys=True))
        return 1
    json.dump(snapshot, sys.stdout, ensure_ascii=False, sort_keys=True, allow_nan=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
