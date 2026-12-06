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


# LIVE snapshots live in a separate module so the PAPER worker/CLI do not depend
# on the LIVE ledger package.  The re-export keeps the public builder easy to find.
from .dashboard_live_snapshot import (  # noqa: E402,F401
    LIVE_DISCLAIMER, LIVE_TITLE, build_live_dashboard_snapshot,
)
