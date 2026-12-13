"""Read-only projection of independent multi-leg arbitrage probe observations."""
from __future__ import annotations

import math
from pathlib import Path
import sqlite3


def _finite(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def latest_arbitrage_probe(db_path: Path) -> dict[str, object]:
    """Latest constrained multi-leg probe; presentation-only, never account P/L."""
    target = Path(db_path)
    empty = {"status": "unavailable", "label": "観測待ち", "accounting_excluded": True, "legs": []}
    conn = None
    try:
        if not target.is_file():
            return empty
        conn = sqlite3.connect(f"file:{target.resolve()}?mode=ro", uri=True)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"paper_multileg_settlements", "paper_multileg_legs"}.issubset(tables):
            return empty
        rows = conn.execute(
            """SELECT settlement_id, route_id, start_asset, start_amount, final_amount,
                      net_edge_bps, complete, failed_leg_symbol, failure_reason, observed_at, rowid
                 FROM paper_multileg_settlements
                ORDER BY observed_at DESC, rowid DESC LIMIT 12"""
        ).fetchall()
        if not rows:
            return empty
        newest = float(rows[0][9])
        batch = [row for row in rows if abs(float(row[9]) - newest) < 0.001]
        row = next((item for item in batch if bool(item[6])), rows[0])
        leg_rows = conn.execute(
            """SELECT symbol, side, input_amount, output_amount, levels_used,
                      fee_paid_base, fee_paid_quote
                 FROM paper_multileg_legs WHERE settlement_id = ? ORDER BY leg_index LIMIT 6""",
            (str(row[0]),),
        ).fetchall()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return empty
    finally:
        if conn is not None:
            conn.close()
    legs = [
        {
            "symbol": str(item[0]),
            "side": str(item[1]),
            "input_amount": str(item[2]),
            "output_amount": str(item[3]),
            "levels_used": int(item[4]),
            "fee_paid_base": str(item[5]),
            "fee_paid_quote": str(item[6]),
        }
        for item in leg_rows
    ]
    model = str(row[0]).split(":", 1)[0] if ":" in str(row[0]) else "multileg"
    complete = bool(row[6])
    route = str(row[1]).replace("|", " → ").replace(">", "→")
    return {
        "status": "complete" if complete else "failed",
        "label": "成立" if complete else "不成立",
        "settlement_id": str(row[0])[:48],
        "route_id": str(row[1])[:220],
        "route_label": route[:220],
        "start_asset": str(row[2]),
        "assumed_principal": str(row[3]),
        "final_amount": None if row[4] is None else str(row[4]),
        "net_edge_bps": None if row[5] is None else str(row[5]),
        "complete": complete,
        "failed_leg_symbol": None if row[7] is None else str(row[7]),
        "failure_reason": None if row[8] is None else str(row[8]),
        "observed_at": _finite(row[9]),
        "cost_model": f"{model}: 手数料・板厚・数量制約込み試算",
        "accounting_excluded": True,
        "legs": legs,
    }
