"""Compare maker and taker entries for the ACTIVE LIVE policies on stored 5-minute bars.

Evidence for the owner's switch in ``live/execution.py`` (design 2026-12-11).  For every
symbol of the active LIVE policy set this replays the policy's own entry and exit rules on
the stored 5-minute bars twice, with the offline backtest engine (``backtest.simulate_symbol``):

* ``maker`` (cost model v4): the buy rests at the bid proxy (close minus half the spread) for
  600 s and fills only when a later close goes strictly below it; maker rebate.
* ``taker`` (cost model v3): the buy fills at once at the ask proxy, taker fee.

Exits are the same taker sells in both.  ``low_touch`` counts maker orders whose limit a
bar's low touched (an optimistic upper bound of fills), ``low_only`` those touched only by a
low and never filled.  The spread is the stored book-top proxy, as in the backtest gate.

Run on the VM from the repository root (read-only for the LIVE ledger, which is opened with
``mode=ro``; the OHLCV store is opened as ``backtest_reconcile`` opens it)::

    PYTHONPATH=src .venv-trading/bin/python -m docich.trading.live_entry_compare \\
        --state-dir run-soren-live
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Mapping

from .backtest import (load_complete_symbol_bars, simulate_symbol, store_proxy_spread_bps,
                       summarize_trades)
from .ohlcv_store import OhlcvStore, trading_ohlcv_db_path
from .strategy_lab import StrategyExperiment

SCHEMA_VERSION = 1


def _num(value: Decimal | None, places: int = 1) -> float | None:
    return None if value is None else round(float(value), places)


def _stats(trades, low_touch: int = 0, low_only: int = 0) -> dict[str, object]:
    stats = summarize_trades(trades, low_touch_count=low_touch, low_only_count=low_only)
    return {
        "trades": stats.trades,
        "settled_days": stats.settled_days,
        "gross_mean_bps": _num(stats.gross_mean_bps),
        "cost_mean_bps": _num(stats.cost_mean_bps),
        "net_mean_bps": _num(stats.net_mean_bps),
        "net_sum_bps": _num(sum((t.net_bps for t in trades), Decimal("0"))),
        "win_rate": _num(stats.win_rate, 3),
        "low_touch": low_touch,
        "low_only": low_only,
    }


def compare_entries(policies: Mapping[str, StrategyExperiment],
                    bars: Mapping[str, Iterable[object]],
                    spreads: Mapping[str, Decimal], *,
                    timeout_s: float | None = 120.0) -> dict[str, object]:
    """Per symbol and in total: the maker and taker replays of the same policy."""
    symbols: dict[str, object] = {}
    all_maker: list = []
    all_taker: list = []
    touch = only = 0
    for symbol in sorted(policies):
        rows = tuple(bars.get(symbol, ()))
        spread = spreads.get(symbol, Decimal("20"))
        maker, low_touch, low_only, maker_timeout = simulate_symbol(
            rows, policies[symbol], symbol=symbol, spread_bps=spread, cost_model="v4",
            timeout_s=timeout_s)
        taker, _, _, taker_timeout = simulate_symbol(
            rows, policies[symbol], symbol=symbol, spread_bps=spread, cost_model="v3",
            timeout_s=timeout_s)
        all_maker.extend(maker)
        all_taker.extend(taker)
        touch += low_touch
        only += low_only
        symbols[symbol] = {
            "bars": len(rows),
            "spread_bps": _num(spread),
            "maker": _stats(maker, low_touch, low_only),
            "taker": _stats(taker),
            "timed_out": bool(maker_timeout or taker_timeout),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "symbols": symbols,
        "total": {"maker": _stats(all_maker, touch, only), "taker": _stats(all_taker)},
    }


def active_live_experiments(ledger_path: Path) -> dict[str, StrategyExperiment]:
    """The active LIVE policy set's per-symbol experiments, read with ``mode=ro``."""
    from .live.policy import policy_from_payload
    uri = f"file:{Path(ledger_path).resolve()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        row = conn.execute(
            "SELECT set_digest FROM policy_activations ORDER BY activation_id DESC LIMIT 1").fetchone()
        if row is None:
            return {}
        (payload,) = conn.execute("SELECT payload FROM policy_sets WHERE set_digest=?",
                                  (row[0],)).fetchone()
        result: dict[str, StrategyExperiment] = {}
        for symbol, digest in json.loads(payload)["symbols"].items():
            (text,) = conn.execute("SELECT payload FROM policies WHERE policy_digest=?",
                                   (digest,)).fetchone()
            policy = policy_from_payload(json.loads(text))
            experiment = getattr(policy, "experiment", None)
            if experiment is not None:
                result[symbol] = experiment
    return result


def _text(report: Mapping[str, object]) -> str:
    lines = ["symbol        bars spread | maker n  net/trade  sum  touch | taker n  net/trade  sum"]

    def row(name, item, bars="", spread=""):
        m, t = item["maker"], item["taker"]
        return (f"{name:<12} {bars:>5} {spread:>6} | {m['trades']:>7} {str(m['net_mean_bps']):>10} "
                f"{str(m['net_sum_bps']):>6} {m['low_touch']:>5} | {t['trades']:>7} "
                f"{str(t['net_mean_bps']):>10} {str(t['net_sum_bps']):>6}")

    for symbol, item in report["symbols"].items():
        lines.append(row(symbol, item, item["bars"], item["spread_bps"]))
    lines.append(row("TOTAL", report["total"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docich.trading.live_entry_compare",
                                     description="maker vs taker entries for the active LIVE policies")
    parser.add_argument("--state-dir", type=Path, required=True,
                        help="state root that holds trading/ and trading-live/")
    parser.add_argument("--json", action="store_true", help="print the JSON report instead of a table")
    args = parser.parse_args(argv)
    from .live.paths import live_layout
    ledger_path = live_layout(args.state_dir).ledger_path
    db_path = trading_ohlcv_db_path(Path(args.state_dir) / "trading")
    if not ledger_path.is_file() or not db_path.is_file():
        print("live_entry_compare: LIVE ledger or OHLCV store not found", file=sys.stderr)
        return 2
    policies = active_live_experiments(ledger_path)
    bars: dict[str, tuple] = {}
    spreads: dict[str, Decimal] = {}
    with OhlcvStore(db_path) as store:
        for symbol in sorted(policies):
            rows = load_complete_symbol_bars(store, symbol)
            bars[symbol] = rows
            reference = rows[-1]["ts_ms"] if rows else None
            spreads[symbol], _source = store_proxy_spread_bps(
                store, symbol, reference_ts_ms=int(reference) if reference is not None else None)
    report = compare_entries(policies, bars, spreads)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True) if args.json else _text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
