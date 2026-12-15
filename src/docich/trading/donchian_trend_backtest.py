"""Daily Donchian trend ensemble on bitbank JPY spot: does it beat the costs?  (research, 2026-12-15)

Read-only study.  It changes no PAPER or LIVE setting, places no order and touches no docich
state: daily candles come from bitbank's public candlestick API (``/candlestick/1day/YYYY``)
and are only kept in memory, or in the optional ``--cache`` JSON file you name.

The idea comes from Zarattini, Pagani & Barbon, "Catching Crypto Trends" (Swiss Finance
Institute Research Paper 25-80, 2025; an unreviewed working paper, its numbers are not
checked here).  This script is a simplified long-only spot version of it:

* signal per symbol and lookback ``n`` (5, 10, 20, 30, 60, 90, 150, 250, 360 days): enter at
  the close when the close is the highest close of the last ``n`` days; while in, a trailing
  stop is ``max(previous stop, (highest close + lowest close) / 2 over n days)`` and the
  position is closed at the first close below it;
* size per symbol: the share of the 9 lookbacks that are in, times ``target_vol / vol90``
  (annualised std of the last 90 daily returns, ``--target-vol`` default 25%), capped at 1;
  if the symbols together ask for more than 100% of capital, all are scaled down (spot, no
  leverage, no shorts);
* the weights are recomputed at every daily close and held to the next close (no look-ahead:
  the weight set at close ``t`` earns the return from ``t`` to ``t+1``);
* eligibility at close ``t`` uses only data up to ``t``: at least 365 daily bars since the
  symbol's first bar, 90 returns for the volatility, and a 30-day median traded value
  (close x volume) of at least ``--min-value-jpy`` (default 10,000,000 JPY).

Costs are charged on every rebalance, per side: ``gross`` (none), ``taker`` (0.12% on buys
and sells = 0.24% round trip) and ``maker_buy`` (-0.02% on buys, maker rebate, and 0.12% on
sells = 0.10% round trip).  The lookbacks are fixed in advance and never re-selected; the
sample is split once at ``--split`` (default 2023-01-01) into in-sample and out-of-sample.

Reported for two universes (``btc_eth`` and ``all`` fetched symbols) and for BTC/JPY buy and
hold, per segment: annual return (CAGR), annual volatility, Sharpe (daily mean / std x
sqrt(365), no risk-free rate), max drawdown, annual turnover (sum of |weight change|) and
mean exposure.

Run on the VM from the repository root (needs outbound HTTPS to public.bitbank.cc)::

    PYTHONPATH=src .venv-trading/bin/python -m docich.trading.donchian_trend_backtest \\
        [--cache ~/donchian_daily.json] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

LOOKBACKS_DAYS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
VOL_DAYS = 90
LIQUIDITY_DAYS = 30
MIN_HISTORY_DAYS = 365
DEFAULT_TARGET_VOL = 0.25
DEFAULT_MIN_VALUE_JPY = 10_000_000.0
DEFAULT_SPLIT = "2023-01-01"
DEFAULT_HISTORY_FROM = 2017
BENCHMARK = "BTC/JPY"
CORE_UNIVERSE = ("BTC/JPY", "ETH/JPY")
COST_MODELS: Mapping[str, tuple[float, float]] = {   # name -> (buy bps, sell bps)
    "gross": (0.0, 0.0),
    "taker": (12.0, 12.0),
    "maker_buy": (-2.0, 12.0),
}
DAY_MS = 86_400_000
API_BASE = "https://public.bitbank.cc"

Bar = tuple[int, float, float]                 # (ts_ms, close, volume)
Series = list[Bar]


# --------------------------------------------------------------------------- data

def pair_id(symbol: str) -> str:
    return str(symbol).strip().lower().replace("/", "_")


def parse_candles(payload: Mapping) -> Series:
    """Parse one ``/candlestick/1day/YYYY`` response into (ts_ms, close, volume) rows."""
    if not isinstance(payload, Mapping) or payload.get("success") != 1:
        return []
    rows: Series = []
    for block in (payload.get("data") or {}).get("candlestick") or ():
        for item in (block or {}).get("ohlcv") or ():
            try:
                close, volume, ts = float(item[3]), float(item[4]), int(item[5])
            except (TypeError, ValueError, IndexError):
                continue
            if close > 0 and volume >= 0:
                rows.append((ts, close, volume))
    return rows


def http_fetch_year(symbol: str, year: int, *, timeout: float = 15.0) -> Mapping:
    url = f"{API_BASE}/{pair_id(symbol)}/candlestick/1day/{int(year)}"
    request = urllib.request.Request(url, headers={"User-Agent": "docich-research"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (fixed https host)
        return json.loads(response.read().decode("utf-8"))


def fetch_daily(symbols: Iterable[str], *, years: Iterable[int],
                fetch_year: Callable[[str, int], Mapping] = http_fetch_year,
                sleep_s: float = 0.2) -> tuple[dict[str, Series], list[dict]]:
    """Fetch daily bars per symbol and year; a year with no data is simply empty."""
    out: dict[str, Series] = {}
    errors: list[dict] = []
    years = list(years)
    for symbol in symbols:
        merged: dict[int, Bar] = {}
        for year in years:
            try:
                rows = parse_candles(fetch_year(symbol, year))
            except (urllib.error.URLError, OSError, ValueError) as exc:
                code = getattr(exc, "code", None)
                if code != 404:
                    errors.append({"symbol": symbol, "year": year, "error": str(exc)[:200]})
                rows = []
            for row in rows:
                merged[row[0]] = row
            if sleep_s:
                time.sleep(sleep_s)
        if merged:
            out[symbol] = [merged[key] for key in sorted(merged)]
    return out, errors


def discover_jpy_symbols() -> list[str]:
    from .exchanges.bitbank_ccxt import BitbankPublicGateway

    markets = BitbankPublicGateway().discover_markets()
    return sorted(symbol for symbol, info in markets.items() if info.quote == "JPY")


def load_cache(path: Path) -> dict[str, Series]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {str(k): [(int(r[0]), float(r[1]), float(r[2])) for r in v] for k, v in raw.items()}


def save_cache(path: Path, data: Mapping[str, Series]) -> None:
    Path(path).write_text(json.dumps({k: [list(r) for r in v] for k, v in data.items()}),
                          encoding="utf-8")


# --------------------------------------------------------------------------- signals

def rolling_extreme(values: Sequence[float], n: int, *, highest: bool) -> list[float | None]:
    """Max (or min) of ``values[t-n+1 .. t]``; None until ``n`` values exist.  O(len)."""
    out: list[float | None] = [None] * len(values)
    window: deque[int] = deque()
    for t, value in enumerate(values):
        while window and ((values[window[-1]] <= value) if highest else (values[window[-1]] >= value)):
            window.pop()
        window.append(t)
        if window[0] <= t - n:
            window.popleft()
        if t >= n - 1:
            out[t] = values[window[0]]
    return out


def donchian_positions(closes: Sequence[float], n: int) -> list[bool]:
    """True at index t when the lookback-``n`` system is long after the close of day t."""
    highs = rolling_extreme(closes, n, highest=True)
    lows = rolling_extreme(closes, n, highest=False)
    pos = [False] * len(closes)
    long, stop = False, 0.0
    for t, close in enumerate(closes):
        hi, lo = highs[t], lows[t]
        if hi is None or lo is None:
            continue
        mid = (hi + lo) / 2.0
        if long:
            stop = max(stop, mid)
            if close < stop:
                long = False
        elif close >= hi:
            long, stop = True, mid
        pos[t] = long
    return pos


def rolling_vol(closes: Sequence[float], n: int = VOL_DAYS) -> list[float | None]:
    """Annualised std of the last ``n`` simple daily returns ending at t."""
    out: list[float | None] = [None] * len(closes)
    rets = [0.0] + [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
    s = s2 = 0.0
    for t in range(1, len(closes)):
        s += rets[t]
        s2 += rets[t] * rets[t]
        if t > n:
            s -= rets[t - n]
            s2 -= rets[t - n] * rets[t - n]
        if t >= n:
            var = max(0.0, (s2 - s * s / n) / (n - 1))
            out[t] = math.sqrt(var) * math.sqrt(365.0)
    return out


def rolling_median_value(series: Series, n: int = LIQUIDITY_DAYS) -> list[float | None]:
    values = [close * volume for _, close, volume in series]
    return [statistics.median(values[t - n + 1:t + 1]) if t >= n - 1 else None
            for t in range(len(values))]


# --------------------------------------------------------------------------- portfolio

def symbol_targets(series: Series, *, lookbacks: Sequence[int] = LOOKBACKS_DAYS,
                   target_vol: float = DEFAULT_TARGET_VOL,
                   min_value_jpy: float = DEFAULT_MIN_VALUE_JPY) -> dict[int, float]:
    """ts_ms -> desired weight of this symbol after that close (eligible days only)."""
    closes = [c for _, c, _ in series]
    positions = [donchian_positions(closes, n) for n in lookbacks]
    vols = rolling_vol(closes)
    liquidity = rolling_median_value(series)
    targets: dict[int, float] = {}
    for t, (ts, _, _) in enumerate(series):
        if t < MIN_HISTORY_DAYS or vols[t] is None or liquidity[t] is None:
            continue
        if liquidity[t] < min_value_jpy:
            targets[ts] = 0.0
            continue
        share = sum(1 for p in positions if p[t]) / len(lookbacks)
        vol = vols[t] or 0.0
        targets[ts] = 0.0 if vol <= 0 else share * min(1.0, target_vol / vol)
    return targets


def simulate(data: Mapping[str, Series], symbols: Sequence[str], *,
             target_vol: float = DEFAULT_TARGET_VOL,
             min_value_jpy: float = DEFAULT_MIN_VALUE_JPY,
             lookbacks: Sequence[int] = LOOKBACKS_DAYS) -> dict:
    """Daily rebalance.  Returns per-period dates, gross returns, turnover, buys, sells."""
    universe = [s for s in symbols if s in data and data[s]]
    closes = {s: {ts: c for ts, c, _ in data[s]} for s in universe}
    targets = {s: symbol_targets(data[s], lookbacks=lookbacks, target_vol=target_vol,
                                 min_value_jpy=min_value_jpy) for s in universe}
    dates = sorted({ts for s in universe for ts, _, _ in data[s]})
    held: dict[str, float] = {}
    out = {"dates": [], "gross": [], "turnover": [], "buys": [], "sells": [], "exposure": []}
    for i in range(len(dates) - 1):
        today, nxt = dates[i], dates[i + 1]
        wanted = {s: targets[s][today] for s in universe if today in targets[s]}
        # a symbol with no eligible value today keeps nothing (sold if held)
        total = sum(wanted.values())
        if total > 1.0:
            wanted = {s: w / total for s, w in wanted.items()}
        buys = sells = 0.0
        for s in set(held) | set(wanted):
            dw = wanted.get(s, 0.0) - held.get(s, 0.0)
            if dw > 0:
                buys += dw
            else:
                sells -= dw
        rets = {}
        for s, w in wanted.items():
            a, b = closes[s].get(today), closes[s].get(nxt)
            rets[s] = (b / a - 1.0) if a and b else 0.0
        gross = sum(w * rets[s] for s, w in wanted.items())
        held = {s: w * (1.0 + rets[s]) / (1.0 + gross) for s, w in wanted.items() if w > 0}
        out["dates"].append(today)
        out["gross"].append(gross)
        out["turnover"].append(buys + sells)
        out["buys"].append(buys)
        out["sells"].append(sells)
        out["exposure"].append(sum(wanted.values()))
    return out


def net_returns(sim: Mapping, buy_bps: float, sell_bps: float) -> list[float]:
    return [g - (b * buy_bps + s * sell_bps) / 10_000.0
            for g, b, s in zip(sim["gross"], sim["buys"], sim["sells"])]


def buy_and_hold(series: Series) -> dict:
    out = {"dates": [], "gross": [], "turnover": [], "exposure": []}
    for (ts, c0, _), (_, c1, _) in zip(series, series[1:]):
        out["dates"].append(ts)
        out["gross"].append(c1 / c0 - 1.0)
        out["turnover"].append(0.0)
        out["exposure"].append(1.0)
    return out


def metrics(returns: Sequence[float], turnover: Sequence[float] = (),
            exposure: Sequence[float] = ()) -> dict:
    n = len(returns)
    if n < 2:
        return {"days": n}
    equity, peak, max_dd = 1.0, 1.0, 0.0
    for r in returns:
        equity *= 1.0 + r
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1.0)
    mean = statistics.fmean(returns)
    std = statistics.stdev(returns)
    return {
        "days": n,
        "cagr": equity ** (365.0 / n) - 1.0 if equity > 0 else -1.0,
        "vol": std * math.sqrt(365.0),
        "sharpe": mean / std * math.sqrt(365.0) if std > 0 else None,
        "max_dd": max_dd,
        "turnover_per_year": sum(turnover) * 365.0 / n if turnover else 0.0,
        "mean_exposure": statistics.fmean(exposure) if exposure else None,
    }


def _segments(dates: Sequence[int], split_ms: int, start_ms: int) -> dict[str, list[int]]:
    idx = [i for i, ts in enumerate(dates) if ts >= start_ms]
    return {"in_sample": [i for i in idx if dates[i] < split_ms],
            "out_of_sample": [i for i in idx if dates[i] >= split_ms],
            "full": idx}


def run_study(data: Mapping[str, Series], *, split: str = DEFAULT_SPLIT,
              start: str | None = None, target_vol: float = DEFAULT_TARGET_VOL,
              min_value_jpy: float = DEFAULT_MIN_VALUE_JPY) -> dict:
    split_ms = _date_ms(split)
    start_ms = _date_ms(start) if start else 0
    universes = {"btc_eth": [s for s in CORE_UNIVERSE if s in data],
                 "all": sorted(data)}
    report: dict = {"split": split, "start": start, "target_vol": target_vol,
                    "min_value_jpy": min_value_jpy, "lookbacks": list(LOOKBACKS_DAYS),
                    "cost_models": {k: list(v) for k, v in COST_MODELS.items()},
                    "symbols": sorted(data), "universes": {}, "benchmark": None}
    for name, symbols in universes.items():
        if not symbols:
            continue
        sim = simulate(data, symbols, target_vol=target_vol, min_value_jpy=min_value_jpy)
        segs = _segments(sim["dates"], split_ms, start_ms)
        block: dict = {"symbols": symbols}
        for seg, idx in segs.items():
            # skip the warm-up when nothing was ever eligible yet
            first = next((i for i in idx if sim["exposure"][i] > 0 or sim["turnover"][i] > 0), None)
            idx = [i for i in idx if first is not None and i >= first]
            block[seg] = {}
            for cost, (buy, sell) in COST_MODELS.items():
                net = net_returns(sim, buy, sell)
                block[seg][cost] = metrics([net[i] for i in idx], [sim["turnover"][i] for i in idx],
                                           [sim["exposure"][i] for i in idx])
            if idx:
                block[seg]["from"] = _ms_date(sim["dates"][idx[0]])
                block[seg]["to"] = _ms_date(sim["dates"][idx[-1]])
        report["universes"][name] = block
    if BENCHMARK in data:
        bh = buy_and_hold(data[BENCHMARK])
        ref = report["universes"].get("all", {}).get("full", {})
        bench_start = _date_ms(ref["from"]) if ref.get("from") else start_ms
        segs = _segments(bh["dates"], split_ms, bench_start)
        report["benchmark"] = {seg: metrics([bh["gross"][i] for i in idx], (),
                                            [1.0 for _ in idx]) for seg, idx in segs.items()}
    return report


# --------------------------------------------------------------------------- output

def _pct(value) -> str:
    return "   n/a" if value is None else f"{value * 100:6.1f}%"


def _num(value) -> str:
    return "  n/a" if value is None else f"{value:5.2f}"


def render(report: Mapping) -> str:
    lines = [f"Donchian trend ensemble (long-only, daily)  split={report['split']}  "
             f"target_vol={report['target_vol']:.0%}  symbols={len(report['symbols'])}",
             "costs per side bps: " + ", ".join(f"{k}={v[0]:g}/{v[1]:g}"
                                                for k, v in report["cost_models"].items()),
             ""]
    header = f"{'universe':8} {'segment':13} {'cost':9} {'CAGR':>7} {'vol':>7} {'Sharpe':>6} " \
             f"{'maxDD':>7} {'turn/yr':>7} {'expo':>7}"
    lines.append(header)
    for name, block in report["universes"].items():
        for seg in ("in_sample", "out_of_sample", "full"):
            rows = block.get(seg) or {}
            for cost in COST_MODELS:
                m = rows.get(cost) or {}
                if "cagr" not in m:
                    continue
                lines.append(f"{name:8} {seg:13} {cost:9} {_pct(m['cagr'])} {_pct(m['vol'])} "
                             f"{_num(m['sharpe']):>6} {_pct(m['max_dd'])} "
                             f"{m['turnover_per_year']:7.1f} {_pct(m['mean_exposure'])}")
            if rows.get("from"):
                lines.append(f"{'':8} {seg:13} {rows['from']} .. {rows['to']}")
    bench = report.get("benchmark") or {}
    for seg in ("in_sample", "out_of_sample", "full"):
        m = bench.get(seg) or {}
        if "cagr" in m:
            lines.append(f"{'BTC hold':8} {seg:13} {'-':9} {_pct(m['cagr'])} {_pct(m['vol'])} "
                         f"{_num(m['sharpe']):>6} {_pct(m['max_dd'])} {0.0:7.1f} {_pct(1.0)}")
    lines += ["", "Lookbacks are fixed; nothing was tuned on this data.  A paper's numbers are "
                  "not a promise: judge by the out_of_sample rows after taker costs."]
    return "\n".join(lines)


def _date_ms(text: str) -> int:
    return int(datetime.strptime(str(text), "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def _ms_date(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def main(argv: list[str] | None = None, *, fetch_year=None, symbol_source=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docich.trading.donchian_trend_backtest",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--symbols", nargs="*", help="symbols like BTC/JPY (default: every JPY spot pair)")
    parser.add_argument("--split", default=DEFAULT_SPLIT, help="in-/out-of-sample split date (YYYY-MM-DD)")
    parser.add_argument("--start", default=None, help="first date to score (YYYY-MM-DD)")
    parser.add_argument("--history-from", type=int, default=DEFAULT_HISTORY_FROM, help="first year to fetch")
    parser.add_argument("--target-vol", type=float, default=DEFAULT_TARGET_VOL)
    parser.add_argument("--min-value-jpy", type=float, default=DEFAULT_MIN_VALUE_JPY)
    parser.add_argument("--cache", help="JSON file: read it if present, else fetch and write it")
    parser.add_argument("--sleep-s", type=float, default=0.2)
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    args = parser.parse_args(argv)
    try:
        _date_ms(args.split)
        if args.start:
            _date_ms(args.start)
    except ValueError:
        print("donchian_trend_backtest: dates must be YYYY-MM-DD", file=sys.stderr)
        return 2
    cache = Path(args.cache).expanduser() if args.cache else None
    errors: list[dict] = []
    if cache is not None and cache.is_file():
        data = load_cache(cache)
        if args.symbols:
            data = {s: v for s, v in data.items() if s in set(args.symbols)}
    else:
        symbols = args.symbols or (symbol_source or discover_jpy_symbols)()
        years = range(args.history_from, datetime.now(timezone.utc).year + 1)
        data, errors = fetch_daily(symbols, years=years, fetch_year=fetch_year or http_fetch_year,
                                   sleep_s=args.sleep_s)
        if cache is not None and data:
            save_cache(cache, data)
    if not data:
        print("donchian_trend_backtest: no daily candles fetched", file=sys.stderr)
        for err in errors[:5]:
            print(f"  {err}", file=sys.stderr)
        return 2
    report = run_study(data, split=args.split, start=args.start, target_vol=args.target_vol,
                       min_value_jpy=args.min_value_jpy)
    report["fetch_errors"] = errors
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    if errors and not args.json:
        print(f"\n{len(errors)} fetch error(s); first: {errors[0]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
