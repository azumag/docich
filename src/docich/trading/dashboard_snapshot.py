"""Read-only JSON snapshot for the PAPER HTML/canvas dashboard (Issue #198).

The snapshot is the only data the browser page reads. It is allowlisted:
portfolio totals, open positions, P/L summaries, the focus pair's stored
closes, recent fills, decision/skip context, freshness counts and staleness.
It never contains credentials, raw API responses, arbitrary file contents or
prompts, and it never makes a trading decision.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

from .dashboard import (
    HEADER_TITLE,
    _focus_symbol,
    _fresh_count,
    _positions,
    _reason_ja,
    _signal_symbol_states,
    load_snapshot,
)
from .free_strategy.contract import decode as free_strategy_decode
from .free_strategy.evaluation import public_summary as free_strategy_public_summary
from .slot_overview import build_slot_overview
from .corner_interval import get_cursor
from .market_cache import load_cache
from .session_comparison import build_live_prior_comparison
from .arbitrage_probe import latest_arbitrage_probe
from .performance import build_performance, realized_pnl_for_fill, recent_orders
from .session_comparison import build_prior_comparison
from .status import signal_context_payload

DISCLAIMER = "PAPER / 模擬取引（bitbank公開データ・実取引なし）"
MAX_POSITIONS = 8
MAX_FILLS = 5
MAX_SKIPS = 8


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _reason_list(value: object, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(code) for code in value[:limit]]


def _side_ja(value: object) -> str:
    return {"buy": "買い", "sell": "売り"}.get(str(value).lower(), "取引")


def _free_strategy_health(path: Path, *, now: float) -> dict[str, object]:
    """Read the fixed health schema without creating state or exposing details."""
    if not path.is_file():
        return {"status": "absent", "heartbeat_at": None, "age_sec": None,
                "completed_experiments": 0, "error_codes": []}
    try:
        data = free_strategy_decode(path.read_bytes(), limit=4096)
        if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("mode") != "PAPER":
            raise ValueError("bad health schema")
        status = str(data.get("status", ""))
        if status not in {"running", "idle", "degraded"}:
            raise ValueError("bad health status")
        heartbeat = _finite(data.get("heartbeat_at"))
        completed = data.get("completed_experiments", 0)
        if type(completed) is not int or completed < 0:
            raise ValueError("bad completed count")
        raw_codes = data.get("error_codes", [])
        if not isinstance(raw_codes, list) or not all(isinstance(code, str) for code in raw_codes):
            raise ValueError("bad error codes")
        return {
            "status": status,
            "heartbeat_at": heartbeat,
            "age_sec": None if heartbeat is None else max(0, int(now - heartbeat)),
            "completed_experiments": completed,
            "error_codes": raw_codes[:8],
        }
    except (OSError, ValueError, TypeError):
        return {"status": "unavailable", "heartbeat_at": None, "age_sec": None,
                "completed_experiments": 0, "error_codes": ["lab_health_unavailable"]}


def _skip_details(snapshot: Mapping[str, object]) -> list[dict[str, str]]:
    raw = snapshot.get("skipped_decisions")
    result: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw[:MAX_SKIPS]:
            if not isinstance(item, Mapping):
                continue
            code = str(item.get("reason_code") or "")
            symbol = str(item.get("symbol") or "")
            if not code:
                continue
            result.append(
                {
                    "symbol": symbol,
                    "side": str(item.get("side") or "unknown"),
                    "side_label": _side_ja(item.get("side")),
                    "code": code,
                    "label": _reason_ja(code),
                }
            )
    if result:
        return result
    return [
        {"symbol": "", "side": "unknown", "side_label": "取引", "code": code, "label": _reason_ja(code)}
        for code in _reason_list(snapshot.get("skipped_reason_codes"), MAX_SKIPS)
    ]


def _matching_nav_snapshot(db_path: Path, snapshot_id: object, performance: Mapping[str, object]) -> str | None:
    """Publish a snapshot id only when the same immutable NAV row matches."""
    if not isinstance(snapshot_id, str) or not snapshot_id.startswith("paper:"):
        return None
    conn = None
    try:
        conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT cash, positions_value, nav FROM paper_nav_history WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
    except (OSError, sqlite3.Error):
        return None
    finally:
        if conn is not None:
            conn.close()
    if row is None:
        return None
    expected = (performance.get("cash_jpy"), performance.get("positions_value_jpy"), performance.get("nav_jpy"))
    return snapshot_id if tuple(row) == expected else None


def _corner_state(trading_dir: Path) -> dict[str, object]:
    try:
        data = json.loads((Path(trading_dir).parent / "paper_corner.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def build_dashboard_snapshot(trading_dir: Path, *, now: float | None = None) -> dict[str, object]:
    """Build the read-only dashboard snapshot. Never raises on bad input."""
    moment = time.time() if now is None else float(now)
    target = Path(trading_dir)
    snapshot, closes = load_snapshot(target)

    raw_positions = _positions(snapshot)
    prices = {
        str(symbol): values[-1]
        for symbol, values in closes.items()
        if isinstance(values, list) and values
    }
    db_path = target / "paper.sqlite3"
    cursor = get_cursor(db_path, "paper")
    performance = build_performance(
        db_path,
        capital_reference=snapshot.get("capital_reference", "0"),
        positions={symbol: amount for symbol, amount in raw_positions},
        prices=prices,
        now=moment,
        market_cache_path=target / "market_cache.json",
        interval_start=cursor,
    )
    valued_positions = performance.get("positions")
    positions = list(valued_positions)[:MAX_POSITIONS] if isinstance(valued_positions, list) else []
    fresh, total = _fresh_count(snapshot)

    focus = _focus_symbol(snapshot, closes)
    series: list[float] = []
    if focus:
        series = [
            float(value)
            for value in (closes.get(focus) or [])[-24:]
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        ]

    summary = snapshot.get("signal_summary")
    summary = summary if isinstance(summary, dict) else {}
    try:
        candidates = int(summary.get("candidate_count", 0) or 0)
    except (TypeError, ValueError):
        candidates = 0
    reasons = _reason_list(summary.get("candidate_reason_codes"), 4)
    skipped = _skip_details(snapshot)

    fills: list[dict[str, object]] = []
    raw_fills = snapshot.get("recent_fills")
    if not isinstance(raw_fills, list):
        raw_fills = []
    for fill in raw_fills[:MAX_FILLS]:
        if not isinstance(fill, Mapping):
            continue
        fill_id = str(fill.get("fill_id", ""))
        realized = realized_pnl_for_fill(target / "paper.sqlite3", fill_id) if fill_id else None
        fills.append(
            {
                "fill_id": fill_id,
                "symbol": str(fill.get("symbol", "")),
                "side": str(fill.get("side", "")),
                "amount": str(fill.get("amount", "")),
                "price": str(fill.get("price", "")),
                "quote": str(fill.get("quote", "")),
                "filled_at": _finite(fill.get("filled_at")),
                "reason_code": str(fill.get("reason_code", "")),
                "realized_pnl_jpy": None if realized is None else str(realized),
                "signal_context": signal_context_payload(fill.get("signal_context")),
            }
        )

    data_as_of = _finite(snapshot.get("snapshot_generated_at"))
    eligible = snapshot.get("eligible_symbols")
    slots = build_slot_overview(
        target, now=moment,
        universe=[str(item) for item in eligible] if isinstance(eligible, list) else (),
        focus_symbols=[str(item.get("symbol", "")) for item in fills],
    )
    free_directory = target / "free-strategies"
    free_strategies = free_strategy_public_summary(
        free_directory / "lab.sqlite3",
        now=moment,
    )
    free_strategies["health"] = _free_strategy_health(
        free_directory / "health.json",
        now=moment,
    )
    return {
        "schema_version": 1,
        "generated_at": moment,
        "header": {
            "title": HEADER_TITLE,
            "worker_state": str(snapshot.get("worker_state", "unknown")),
            "snapshot_seq": snapshot.get("snapshot_seq"),
            "data_as_of": data_as_of,
            "data_age_sec": None if data_as_of is None else max(0, int(moment - data_as_of)),
        },
        "portfolio": {
            "capital_jpy": str(snapshot.get("capital_reference", "?")),
            "deployed_jpy": str(snapshot.get("deployed_reference", "?")),
            "position_count": len(raw_positions),
            "displayed_position_count": len(positions),
            "positions": positions,
            "fresh_markets": fresh,
            "total_markets": total,
        },
        "performance": {
            **performance,
            **({"snapshot_id": matching_snapshot}
               if (matching_snapshot := _matching_nav_snapshot(db_path, snapshot.get("snapshot_id"), performance)) is not None
               else {}),
        },
        "prior_comparison": build_prior_comparison(target, _corner_state(target)),
        "arbitrage_probe": latest_arbitrage_probe(db_path),
        "chart": {
            "symbol": focus,
            "closes": series,
            "count": len(series),
            "first": series[0] if series else None,
            "last": series[-1] if series else None,
            "reason_codes": [{"code": code, "label": _reason_ja(code)} for code in reasons],
        },
        "decision": {
            "candidate_count": candidates,
            "candidate_symbols": _reason_list(summary.get("candidate_symbols"), 64),
            "selected_symbols": _reason_list(summary.get("selected_symbols"), 64),
            "symbol_states": _signal_symbol_states(snapshot),
            "reasons": [{"code": code, "label": _reason_ja(code)} for code in reasons],
            "skipped": skipped,
        },
        "fills": fills,
        # Dedicated per-symbol slots (Issue #3623 §2.9). Symbols listed here
        # trade on their own experiment, not on the common one.
        "slots": slots,
        "orders": [
            {
                "symbol": order.get("symbol"),
                "side": order.get("side"),
                "amount": order.get("amount"),
                "price": order.get("price"),
                "quote_notional": order.get("quote_notional"),
                "reason_code": order.get("reason_code"),
                "created_at": order.get("created_at"),
            }
            for order in recent_orders(target / "paper.sqlite3", limit=6)
        ],
        # Free-form strategies remain a separate PAPER research projection.
        # Their balances, positions, fills and P/L are never merged into the
        # existing portfolio/performance fields above.
        "free_strategies": free_strategies,
        "disclaimer": DISCLAIMER,
    }


LIVE_TITLE = "暗号通貨コーナー実取引結果"
LIVE_DISCLAIMER = "LIVE / 実取引（bitbank本番口座・約定記録ベース）"
LIVE_MAX_POSITIONS = MAX_POSITIONS
LIVE_MAX_FILLS = MAX_FILLS
_LIVE_ZERO = Decimal("0")


def _decimal(value: object) -> Decimal | None:
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def _decimal_text(value: object) -> str | None:
    number = _decimal(value)
    return None if number is None else str(number)


def _public_entry(cache: Mapping[str, object], symbol: str) -> Mapping[str, object]:
    """Find one public-market cache entry without transforming user data into secrets."""
    candidates = [symbol, symbol.replace("/", "_").lower(), symbol.replace("/", "_"),
                  symbol.upper(), symbol.lower()]
    for key in candidates:
        entry = cache.get(key)
        if isinstance(entry, Mapping):
            return entry
    return {}


def _public_price(entry: Mapping[str, object]) -> Decimal | None:
    for key in ("last_close",):
        price = _decimal(entry.get(key))
        if price is not None and price > 0:
            return price
    closes = entry.get("closes")
    if isinstance(closes, list) and closes:
        price = _decimal(closes[-1])
        if price is not None and price > 0:
            return price
    return None


def _public_closes(entry: Mapping[str, object], *, limit: int = 24) -> list[float]:
    raw = entry.get("closes")
    if not isinstance(raw, list):
        return []
    result: list[float] = []
    for value in raw[-limit:]:
        number = _decimal(value)
        if number is not None and number > 0:
            result.append(float(number))
    return result


def _sell_quote_fee(fill) -> Decimal:
    if fill.fee_status != "known" or fill.fee_amount is None or fill.fee_currency is None:
        return _LIVE_ZERO
    parts = str(fill.symbol).split("/")
    if len(parts) != 2:
        return _LIVE_ZERO
    return Decimal(fill.fee_amount) if fill.fee_currency == parts[1] else _LIVE_ZERO


def _sold_base(fill) -> Decimal:
    sold = Decimal(fill.amount)
    parts = str(fill.symbol).split("/")
    if (len(parts) == 2 and fill.fee_status == "known" and fill.fee_amount is not None
            and fill.fee_currency == parts[0]):
        sold += Decimal(fill.fee_amount)
    return sold


def _fill_key(fill) -> tuple[float, str]:
    return (float(fill.executed_at), str(fill.fill_id))


def _live_realized_sales(ledger) -> dict[str, dict[str, object]]:
    """Realized sell P&L by exchange order, using the same average-cost replay as the overview.

    The returned mapping is internal only: callers project the allowlisted fields and never
    expose the order/fill keys themselves.
    """
    from .live import views

    fills = views.all_fills(ledger)
    with ledger.read_cursor() as cur:
        known_positions = {row[0] for row in cur.execute("SELECT position_id FROM positions")}
    grouped: dict[object, list[object]] = {}
    for fill in fills:
        parts = str(fill.symbol).split("/")
        if len(parts) != 2 or parts[1] != "JPY":
            continue
        grouped.setdefault(fill.position_id, []).append(fill)

    sales: dict[str, dict[str, object]] = {}
    for position_id, position_fills in grouped.items():
        if position_id is None:
            continue
        before = views.CostBasis(_LIVE_ZERO, _LIVE_ZERO, _LIVE_ZERO, None)
        broken = False
        for fill, after in views.cost_basis_steps(position_fills, _LIVE_ZERO):
            if fill.side == "buy":
                before = after
                continue
            if position_id not in known_positions or broken or before.net_base <= 0 or _sold_base(fill) > before.net_base:
                broken = True
                before = after
                continue
            pnl = Decimal(fill.quote_notional) - _sell_quote_fee(fill) - (before.cost - after.cost)
            key = _fill_key(fill)
            row = sales.setdefault(fill.exchange_order_id, {
                "at": 0.0, "key": (0.0, ""), "symbol": fill.symbol,
                "amount": _LIVE_ZERO, "pnl": _LIVE_ZERO, "accounted": True,
            })
            row["at"] = max(float(row["at"]), float(fill.executed_at))
            if key > tuple(row["key"]):
                row["key"] = key
            row["amount"] = Decimal(row["amount"]) + Decimal(fill.amount)
            row["pnl"] = Decimal(row["pnl"]) + pnl
            before = after
    return sales


def _live_recent_orders(ledger, *, limit: int = 6) -> list[dict[str, object]]:
    """Newest LIVE orders projected to the dashboard allowlist (never any ids)."""
    try:
        with ledger.read_cursor() as cur:
            rows = cur.execute(
                "SELECT o.symbol, o.side, o.amount, o.price, o.status, o.executed_amount, "
                "o.remaining_amount, o.last_seen_at, i.reason_code, i.created_at "
                "FROM orders o LEFT JOIN intents i ON i.intent_id=o.intent_id "
                "ORDER BY COALESCE(i.created_at, o.last_seen_at) DESC, o.last_seen_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    except Exception:
        return []
    result = []
    for symbol, side, amount, price, status, executed, remaining, seen_at, reason, created_at in rows:
        amount_dec = _decimal(amount)
        price_dec = _decimal(price)
        result.append({
            "symbol": str(symbol),
            "side": str(side),
            "amount": str(amount),
            "price": None if price is None else str(price),
            "quote_notional": None if amount_dec is None or price_dec is None else str(amount_dec * price_dec),
            "reason_code": "" if reason is None else str(reason),
            "created_at": _finite(created_at if created_at is not None else seen_at),
            "status": str(status),
            "executed_amount": str(executed),
            "remaining_amount": str(remaining),
        })
    return result


def _live_recent_fills(ledger, sales: Mapping[str, Mapping[str, object]], *, limit: int = 5) -> list[dict[str, object]]:
    """Newest LIVE fills plus their order-level realized sell P&L, with no ids exposed."""
    try:
        with ledger.read_cursor() as cur:
            rows = cur.execute(
                "SELECT symbol, side, amount, price, quote_notional, executed_at, exchange_order_id "
                "FROM fills ORDER BY executed_at DESC, fill_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    except Exception:
        return []
    result = []
    for symbol, side, amount, price, quote, executed_at, order_key in rows:
        sale = sales.get(order_key) if side == "sell" else None
        realized = sale.get("pnl") if isinstance(sale, Mapping) and sale.get("accounted") is True else None
        result.append({
            "symbol": str(symbol),
            "side": str(side),
            "amount": str(amount),
            "price": str(price),
            "quote": str(quote),
            "filled_at": _finite(executed_at),
            "reason_code": "",
            "realized_pnl_jpy": None if realized is None else str(realized),
            "signal_context": None,
        })
    return result


def _live_cursor(trading_dir: Path) -> tuple[float, str] | None:
    try:
        return get_cursor(Path(trading_dir) / "paper.sqlite3", "live")
    except Exception:
        return None


def _live_interval_realized(sales: Mapping[str, Mapping[str, object]], cursor: tuple[float, str] | None) -> Decimal | None:
    total = _LIVE_ZERO
    complete = True
    for row in sales.values():
        key = tuple(row.get("key") or (0.0, ""))
        if cursor is not None and key <= cursor:
            continue
        if row.get("accounted") is not True:
            complete = False
            continue
        value = _decimal(row.get("pnl"))
        if value is None:
            complete = False
        else:
            total += value
    return total if complete else None


def _empty_live_performance(moment: float) -> dict[str, object]:
    return {
        "as_of": moment,
        "complete": False,
        "position_count": 0,
        "priced_positions": 0,
        "valued_positions": 0,
        "realized_total_jpy": None,
        "interval_realized_pnl_jpy": None,
        "unrealized_pnl_jpy": None,
        "cumulative_pnl_jpy": None,
        "equity_jpy": None,
        "cash_jpy": None,
        "positions_value_jpy": None,
        "ledger_status": "unavailable",
        "ledger_reason_code": "ledger_missing",
        "theoretical_benchmark": {"status": "unavailable", "reason": "live_not_applicable"},
        "positions": [],
    }


def build_live_dashboard_snapshot(trading_dir: Path, *, now: float | None = None) -> dict[str, object]:
    """Build the read-only LIVE dashboard snapshot.

    This reads the LIVE sqlite ledger read-only plus the public market cache only.  It never
    imports or calls an exchange client, never writes to the ledger, and projects away every
    order/fill/intent/position identifier before returning JSON.
    """
    moment = time.time() if now is None else float(now)
    target = Path(trading_dir)
    cache = load_cache(target / "market_cache.json")
    corner = _corner_state(target)
    empty_performance = _empty_live_performance(moment)
    base = {
        "schema_version": 1,
        "mode": "live",
        "generated_at": moment,
        "available": False,
        "header": {
            "title": LIVE_TITLE,
            "worker_state": "ledger_unavailable",
            "snapshot_seq": corner.get("narration_seq"),
            "data_as_of": None,
            "data_age_sec": None,
        },
        "portfolio": {
            "capital_jpy": None,
            "deployed_jpy": None,
            "position_count": 0,
            "displayed_position_count": 0,
            "positions": [],
            "fresh_markets": 0,
            "total_markets": 0,
        },
        "performance": empty_performance,
        "prior_comparison": build_live_prior_comparison(target, corner),
        "arbitrage_probe": {"status": "not_applicable", "label": "LIVE対象外"},
        "chart": {"symbol": None, "closes": [], "count": 0, "first": None, "last": None, "reason_codes": []},
        "decision": {"candidate_count": 0, "candidate_symbols": [], "selected_symbols": [],
                     "symbol_states": [], "reasons": [], "skipped": []},
        "fills": [],
        "slots": {"slot_count": 0, "entries_allowed_count": 0, "slots": []},
        "orders": [],
        "free_strategies": {"available": False, "experiments": [],
                            "health": {"status": "unavailable", "age_sec": None}},
        "disclaimer": LIVE_DISCLAIMER,
    }
    try:
        from .live.ledger import LiveLedger
        from .live.overview import live_overview
        from .live.paths import live_layout
        from .live import views

        layout = live_layout(target.parent)
        if not layout.ledger_path.is_file():
            return base
        ledger = LiveLedger.open_readonly(layout)
        try:
            overview = live_overview(ledger, now=moment)
            if not overview.get("ledger_readable"):
                return base
            capital = views.capital_quote(ledger, "JPY")
            sales = _live_realized_sales(ledger)
            live_fills = _live_recent_fills(ledger, sales, limit=LIVE_MAX_FILLS)
            orders = _live_recent_orders(ledger)
            active_symbols = list((overview.get("policy") or {}).get("symbols") or [])
            free_symbols: list[str] = []
            digest = ledger.active_policy_set_digest()
            if digest is not None:
                try:
                    active = ledger.load_policy_set(digest)
                    if active.free is not None:
                        free_symbols = [str(symbol) for symbol in active.free.symbols]
                except Exception:
                    free_symbols = []
        finally:
            ledger.close()
    except Exception:
        return base

    positions_raw = [item for item in overview.get("positions") or [] if isinstance(item, Mapping)]
    position_rows: list[dict[str, object]] = []
    deployed = _LIVE_ZERO
    positions_value = _LIVE_ZERO
    unrealized = _LIVE_ZERO
    unpriced = 0
    focus_candidates: list[str] = []
    for item in positions_raw:
        symbol = str(item.get("symbol") or "")
        if symbol:
            focus_candidates.append(symbol)
        entry = _public_entry(cache, symbol)
        price = _public_price(entry)
        amount = _decimal(item.get("net_base")) or _LIVE_ZERO
        cost = _decimal(item.get("cost")) or _LIVE_ZERO
        deployed += cost
        market_value = amount * price if price is not None else None
        pnl = None if market_value is None else market_value - cost
        if market_value is None:
            unpriced += 1
        else:
            positions_value += market_value
            unrealized += pnl if pnl is not None else _LIVE_ZERO
        position_rows.append({
            "symbol": symbol,
            "amount": str(amount),
            "avg_cost": item.get("avg_cost"),
            "last_price": None if price is None else str(price),
            "market_value_jpy": None if market_value is None else str(market_value),
            "unrealized_pnl_jpy": None if pnl is None else str(pnl),
        })
    position_rows.sort(key=lambda row: _decimal(row.get("market_value_jpy")) or _LIVE_ZERO, reverse=True)
    displayed = position_rows[:LIVE_MAX_POSITIONS]

    cash_result = _decimal((overview.get("pnl") or {}).get("total")) or _LIVE_ZERO
    cash = capital + cash_result
    trade = overview.get("trade_pnl") if isinstance(overview.get("trade_pnl"), Mapping) else {}
    realized_total = _decimal(trade.get("total"))
    price_complete = unpriced == 0
    trade_complete = bool(trade.get("complete")) and realized_total is not None
    equity = cash + positions_value if price_complete else None
    cumulative = (realized_total + unrealized) if trade_complete and price_complete else None
    complete = bool(trade_complete and price_complete)

    cursor = _live_cursor(target)
    interval_realized = _live_interval_realized(sales, cursor)
    fills = list(live_fills)

    for symbol in active_symbols:
        if symbol not in focus_candidates:
            focus_candidates.append(symbol)
    focus = None
    series: list[float] = []
    newest_market = None
    fresh = 0
    watched = []
    for symbol in focus_candidates + active_symbols:
        if symbol not in watched:
            watched.append(symbol)
    for symbol in watched:
        entry = _public_entry(cache, symbol)
        if not entry:
            continue
        fetched = _finite(entry.get("fetched_at"))
        if fetched is not None:
            newest_market = max(newest_market or fetched, fetched)
            if moment - fetched <= 180:
                fresh += 1
        if focus is None:
            closes = _public_closes(entry)
            if closes:
                focus = symbol
                series = closes
    data_as_of = newest_market
    latest_fill = _finite((overview.get("recent_fills") or [{}])[0].get("at") if overview.get("recent_fills") else None)
    if latest_fill is not None:
        data_as_of = max(data_as_of or latest_fill, latest_fill)

    trips = list((overview.get("safety") or {}).get("trips") or [])
    unresolved = int((overview.get("safety") or {}).get("unresolved_unknown_submissions") or 0)
    entries_allowed = 0 if trips or unresolved else len(active_symbols)
    slots = [{
        "symbol": symbol,
        "name": "昇格自由戦略" if symbol in free_symbols else "LIVEポリシー",
        "experiment_id": "free_strategy" if symbol in free_symbols else "live_policy",
        "entries_allowed": not (trips or unresolved),
        "closed_sells": None,
        "age_days": None,
    } for symbol in active_symbols[:4]]
    performance = {
        "as_of": moment,
        "complete": complete,
        "position_count": len(position_rows),
        "priced_positions": len(position_rows) - unpriced,
        "valued_positions": len(position_rows) - unpriced,
        "realized_total_jpy": None if realized_total is None else str(realized_total),
        "interval_realized_pnl_jpy": None if interval_realized is None else str(interval_realized),
        "today_realized_pnl_jpy": None if interval_realized is None else str(interval_realized),
        "unrealized_pnl_jpy": str(unrealized) if price_complete else None,
        "cumulative_pnl_jpy": None if cumulative is None else str(cumulative),
        "equity_jpy": None if equity is None else str(equity),
        "cash_jpy": str(cash),
        "positions_value_jpy": str(positions_value) if price_complete else None,
        "ledger_status": "ok" if complete else "partial",
        "ledger_reason_code": "ok" if complete else ("unpriced_position" if not price_complete else "trade_pnl_incomplete"),
        "round_trips": int((overview.get("pnl") or {}).get("round_trips") or 0),
        "wins": int((overview.get("pnl") or {}).get("wins") or 0),
        "theoretical_benchmark": {"status": "unavailable", "reason": "live_not_applicable"},
        "positions": position_rows,
    }
    free_experiments = [{
        "name": "昇格済み自由戦略",
        "family": "free_strategy",
        "phase": "live",
        "net_pnl_jpy": None,
        "stale": bool(trips or unresolved),
    }] if free_symbols else []
    for trip in trips[:2]:
        free_experiments.append({
            "name": f"安全装置 {trip}",
            "family": "safety",
            "phase": "safety_stop",
            "net_pnl_jpy": None,
            "stale": True,
        })
    return {
        "schema_version": 1,
        "mode": "live",
        "generated_at": moment,
        "available": True,
        "header": {
            "title": LIVE_TITLE,
            "worker_state": "safety_stop" if trips else "live",
            "snapshot_seq": corner.get("narration_seq"),
            "data_as_of": data_as_of,
            "data_age_sec": None if data_as_of is None else max(0, int(moment - data_as_of)),
        },
        "portfolio": {
            "capital_jpy": str(capital),
            "deployed_jpy": str(deployed),
            "position_count": len(position_rows),
            "displayed_position_count": len(displayed),
            "positions": displayed,
            "fresh_markets": fresh,
            "total_markets": len(watched),
        },
        "performance": performance,
        "prior_comparison": build_live_prior_comparison(target, corner),
        "arbitrage_probe": {"status": "not_applicable", "label": "LIVE対象外"},
        "chart": {
            "symbol": focus,
            "closes": series,
            "count": len(series),
            "first": series[0] if series else None,
            "last": series[-1] if series else None,
            "reason_codes": [],
        },
        "decision": {
            "candidate_count": len(active_symbols),
            "candidate_symbols": active_symbols,
            "selected_symbols": active_symbols,
            "symbol_states": [{"symbol": symbol, "state": "live_policy", "reason_code": ""}
                              for symbol in active_symbols],
            "reasons": [],
            "skipped": [],
            "safety_trips": trips,
        },
        "fills": fills,
        "slots": {
            "slot_count": len(active_symbols),
            "entries_allowed_count": entries_allowed,
            "entries_blocked": bool(trips or unresolved),
            "slots": slots,
        },
        "orders": orders,
        "free_strategies": {
            "available": bool(free_symbols),
            "symbols": free_symbols[:5],
            "experiments": free_experiments,
            "promotion": {"active": bool(free_symbols), "symbols": free_symbols[:5]},
            "safety_trips": trips[:3],
            "health": {"status": "degraded" if trips or unresolved else "running", "age_sec": None},
        },
        "disclaimer": LIVE_DISCLAIMER,
    }
