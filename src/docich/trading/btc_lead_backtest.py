"""Does a BTC move lead the alts by enough to pay the fees?  (research, 2026-12-13)

Read-only study on the stored 5-minute bars.  It changes no PAPER or LIVE setting, places no
order and writes nothing: the OHLCV store is opened with ``mode=ro``.

The idea comes from cross-asset lead-lag research (other coins' recent returns predict the
next move).  bitbank is spot only, so the usable form is a buy filter: buy an alt only after
BTC has just gone up.  This script asks whether that filter beats the round-trip cost.

For every alt, lookback ``L`` (BTC's trailing return) and horizon ``H`` (how long the alt is
held), a signal fires at the close of bar ``t`` when BTC's return over the last ``L`` minutes
is above the threshold.  The hypothetical trade buys the alt at the OPEN of bar ``t+1`` (no
look-ahead) and sells at the CLOSE of the bar that ends ``H`` minutes later.  Trades of one
alt do not overlap: after an entry the next signal is taken only after the exit.  A window
with any missing bar (leader or alt) is skipped.

Reported per combination, pooled over the alts and per alt:

* ``gross_bps``: mean alt return of the trades;
* ``net_bps``: gross minus the round-trip fee (``--fee-bps``, default 24 = taker 0.12% x 2);
* ``net_spread_bps``: also minus the alt's median stored spread (crossing the book twice
  costs about one full spread), when spread samples exist;
* ``base_bps``: the alt's mean return over the same horizon at every bar, unconditional, so
  ``gross - base`` is what the BTC filter itself adds;
* ``t``: t-statistic of ``net_bps``; ``hit``: share of trades with a positive net.

Many combinations are tried at once (lookbacks x horizons x thresholds), so a single
``t`` near 2 is expected by chance.  ``beats_cost`` needs pooled ``net_bps > 0`` and
``t >= --min-t`` (default 3) with at least ``--min-trades`` trades.

Run on the VM from the repository root::

    PYTHONPATH=src .venv-trading/bin/python -m docich.trading.btc_lead_backtest \\
        --state-dir run-soren-live [--since 2026-12-05] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .ohlcv_store import BAR_MS, trading_ohlcv_db_path

LEADER = "BTC/JPY"
DEFAULT_SINCE = "2026-12-05"
LOOKBACKS_MIN = (15, 30)
HORIZONS_MIN = (30, 60)
THRESHOLDS_BPS = (0.0, 20.0, 50.0)
DEFAULT_FEE_BPS = 24.0
DEFAULT_MIN_T = 3.0
DEFAULT_MIN_TRADES = 30
BAR_MIN = BAR_MS // 60_000

Bars = dict[int, tuple[float, float]]          # ts_ms -> (open, close)


def _connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)


def _since_ms(since: str) -> int:
    day = datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(day.timestamp() * 1000)


def load_bars(conn: sqlite3.Connection, *, since_ms: int,
              symbols: Iterable[str] | None = None) -> dict[str, Bars]:
    """Open and close per bar for every stored symbol (or the given ones) from ``since_ms``."""
    wanted = None if symbols is None else set(symbols)
    out: dict[str, Bars] = {}
    for symbol, ts_ms, open_, close in conn.execute(
            "SELECT symbol, ts_ms, open, close FROM bars WHERE ts_ms >= ? ORDER BY symbol, ts_ms",
            (int(since_ms),)):
        if wanted is not None and symbol not in wanted:
            continue
        try:
            o, c = float(open_), float(close)
        except (TypeError, ValueError):
            continue
        if o > 0 and c > 0 and math.isfinite(o) and math.isfinite(c):
            out.setdefault(str(symbol), {})[int(ts_ms)] = (o, c)
    return out


def median_spreads(conn: sqlite3.Connection, *, since_ms: int) -> dict[str, float]:
    spreads: dict[str, list[float]] = {}
    try:
        rows = conn.execute(
            "SELECT symbol, spread_bps_median FROM book_top_5m WHERE ts_ms >= ?", (int(since_ms),))
        for symbol, value in rows:
            try:
                spreads.setdefault(str(symbol), []).append(float(value))
            except (TypeError, ValueError):
                continue
    except sqlite3.Error:
        return {}
    return {symbol: statistics.median(values) for symbol, values in spreads.items() if values}


def _leader_return_bps(leader: Bars, ts: int, lookback_bars: int) -> float | None:
    start = leader.get(ts - lookback_bars * BAR_MS)
    end = leader.get(ts)
    if start is None or end is None:
        return None
    return (end[1] / start[1] - 1.0) * 10_000


def _trade_bps(alt: Bars, ts: int, horizon_bars: int) -> float | None:
    """Buy at the open of the next bar, sell at the close ``horizon_bars`` bars after ``ts``."""
    entry = alt.get(ts + BAR_MS)
    exit_ = alt.get(ts + horizon_bars * BAR_MS)
    if entry is None or exit_ is None:
        return None
    if any(ts + k * BAR_MS not in alt for k in range(1, horizon_bars + 1)):
        return None
    return (exit_[1] / entry[0] - 1.0) * 10_000


def alt_trades(leader: Bars, alt: Bars, *, lookback_bars: int, horizon_bars: int,
               threshold_bps: float) -> tuple[list[float], list[float]]:
    """(signalled trades, unconditional returns) for one alt and one combination."""
    trades: list[float] = []
    base: list[float] = []
    free_from = None
    for ts in sorted(alt):
        ret = _trade_bps(alt, ts, horizon_bars)
        if ret is None:
            continue
        base.append(ret)
        if free_from is not None and ts < free_from:
            continue
        lead = _leader_return_bps(leader, ts, lookback_bars)
        if lead is None or lead <= threshold_bps:
            continue
        trades.append(ret)
        free_from = ts + horizon_bars * BAR_MS
    return trades, base


def _summary(trades: Sequence[float], base: Sequence[float], *, fee_bps: float,
             spread_bps: float | None) -> dict[str, object]:
    n = len(trades)
    if n == 0:
        return {"trades": 0, "gross_bps": None, "net_bps": None, "net_spread_bps": None,
                "base_bps": round(statistics.fmean(base), 2) if base else None,
                "t": None, "hit": None}
    gross = statistics.fmean(trades)
    net = gross - fee_bps
    sd = statistics.stdev(trades) if n > 1 else 0.0
    t = net / (sd / math.sqrt(n)) if sd > 0 else None
    return {
        "trades": n,
        "gross_bps": round(gross, 2),
        "net_bps": round(net, 2),
        "net_spread_bps": None if spread_bps is None else round(net - spread_bps, 2),
        "base_bps": round(statistics.fmean(base), 2) if base else None,
        "t": None if t is None else round(t, 2),
        "hit": round(sum(1 for x in trades if x - fee_bps > 0) / n, 3),
    }


def run_study(bars: Mapping[str, Bars], spreads: Mapping[str, float] | None = None, *,
              leader: str = LEADER, lookbacks_min: Sequence[int] = LOOKBACKS_MIN,
              horizons_min: Sequence[int] = HORIZONS_MIN,
              thresholds_bps: Sequence[float] = THRESHOLDS_BPS,
              fee_bps: float = DEFAULT_FEE_BPS, min_t: float = DEFAULT_MIN_T,
              min_trades: int = DEFAULT_MIN_TRADES) -> dict[str, object]:
    spreads = dict(spreads or {})
    if leader not in bars:
        return {"leader": leader, "error": "leader_missing", "alts": sorted(bars), "combos": []}
    alts = sorted(symbol for symbol in bars if symbol != leader)
    combos = []
    for lookback in lookbacks_min:
        for horizon in horizons_min:
            for threshold in thresholds_bps:
                pooled_trades: list[float] = []
                pooled_base: list[float] = []
                pooled_spread_cost: list[float] = []
                per_alt = {}
                for alt in alts:
                    trades, base = alt_trades(
                        bars[leader], bars[alt], lookback_bars=lookback // BAR_MIN,
                        horizon_bars=horizon // BAR_MIN, threshold_bps=threshold)
                    per_alt[alt] = _summary(trades, base, fee_bps=fee_bps,
                                            spread_bps=spreads.get(alt))
                    pooled_trades.extend(trades)
                    pooled_base.extend(base)
                    if alt in spreads:
                        pooled_spread_cost.extend([spreads[alt]] * len(trades))
                spread_mean = (statistics.fmean(pooled_spread_cost)
                               if pooled_spread_cost and len(pooled_spread_cost) == len(pooled_trades)
                               else None)
                pooled = _summary(pooled_trades, pooled_base, fee_bps=fee_bps, spread_bps=spread_mean)
                beats = bool(pooled["trades"] >= min_trades and pooled["net_bps"] is not None
                             and pooled["net_bps"] > 0 and pooled["t"] is not None
                             and pooled["t"] >= min_t)
                combos.append({"lookback_min": lookback, "horizon_min": horizon,
                               "threshold_bps": threshold, "pooled": pooled,
                               "beats_cost": beats, "per_alt": per_alt})
    winners = [c for c in combos if c["beats_cost"]]
    return {"leader": leader, "alts": alts, "fee_bps": fee_bps, "min_t": min_t,
            "min_trades": min_trades, "combos_tried": len(combos), "combos": combos,
            "beats_cost": [{"lookback_min": c["lookback_min"], "horizon_min": c["horizon_min"],
                            "threshold_bps": c["threshold_bps"]} for c in winners]}


def _fmt(value: object) -> str:
    return "-" if value is None else str(value)


def render(report: Mapping[str, object]) -> str:
    if report.get("error"):
        return f"btc_lead_backtest: {report['leader']} has no stored bars; alts: {report['alts']}"
    lines = [f"leader {report['leader']}  alts {len(report['alts'])}  fee {report['fee_bps']}bps  "
             f"combos {report['combos_tried']}",
             "look hold  thr |  trades  gross    net  net+spr   base      t   hit  beats"]
    for c in report["combos"]:
        p = c["pooled"]
        lines.append(
            f"{c['lookback_min']:>4} {c['horizon_min']:>4} {c['threshold_bps']:>4.0f} | "
            f"{p['trades']:>7} {_fmt(p['gross_bps']):>6} {_fmt(p['net_bps']):>6} "
            f"{_fmt(p['net_spread_bps']):>8} {_fmt(p['base_bps']):>6} {_fmt(p['t']):>6} "
            f"{_fmt(p['hit']):>5}  {'YES' if c['beats_cost'] else 'no'}")
    winners = report["beats_cost"]
    lines.append("beats cost: " + (", ".join(
        f"{w['lookback_min']}m/{w['horizon_min']}m/>{w['threshold_bps']:.0f}bps" for w in winners)
        if winners else "none"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docich.trading.btc_lead_backtest",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--state-dir", required=True, help="docich state dir (holds trading/ohlcv)")
    parser.add_argument("--since", default=DEFAULT_SINCE, help="first UTC date (YYYY-MM-DD)")
    parser.add_argument("--leader", default=LEADER)
    parser.add_argument("--symbols", nargs="*", help="alts to test (default: every stored symbol)")
    parser.add_argument("--fee-bps", type=float, default=DEFAULT_FEE_BPS)
    parser.add_argument("--min-t", type=float, default=DEFAULT_MIN_T)
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    args = parser.parse_args(argv)
    db_path = trading_ohlcv_db_path(Path(args.state_dir) / "trading")
    if not db_path.is_file():
        print(f"btc_lead_backtest: OHLCV store not found at {db_path}", file=sys.stderr)
        return 2
    try:
        since_ms = _since_ms(args.since)
    except ValueError:
        print("btc_lead_backtest: --since must be YYYY-MM-DD", file=sys.stderr)
        return 2
    symbols = None if args.symbols is None else [args.leader, *args.symbols]
    conn = _connect_ro(db_path)
    try:
        bars = load_bars(conn, since_ms=since_ms, symbols=symbols)
        spreads = median_spreads(conn, since_ms=since_ms)
    finally:
        conn.close()
    report = run_study(bars, spreads, leader=args.leader, fee_bps=args.fee_bps, min_t=args.min_t)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
