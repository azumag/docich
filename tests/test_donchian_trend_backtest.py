"""Read-only daily Donchian trend study (``docich.trading.donchian_trend_backtest``)."""
from __future__ import annotations

import json
import math
import random

from docich.trading import donchian_trend_backtest as study

DAY = study.DAY_MS
T0 = 1_483_228_800_000          # 2017-01-01T00:00:00Z


def _series(closes, *, volume=1_000_000.0, t0=T0):
    return [(t0 + i * DAY, float(c), volume) for i, c in enumerate(closes)]


def _walk(n, *, drift=0.0, vol=0.03, seed=1, start=100.0):
    rng = random.Random(seed)
    price, out = start, []
    for _ in range(n):
        price *= math.exp(rng.gauss(drift, vol))
        out.append(price)
    return out


def test_rolling_extreme_matches_slices():
    values = _walk(200, seed=3)
    for n in (1, 5, 30):
        hi = study.rolling_extreme(values, n, highest=True)
        lo = study.rolling_extreme(values, n, highest=False)
        for t in range(len(values)):
            if t < n - 1:
                assert hi[t] is None and lo[t] is None
            else:
                assert hi[t] == max(values[t - n + 1:t + 1])
                assert lo[t] == min(values[t - n + 1:t + 1])


def test_donchian_enters_on_new_high_and_exits_below_trailing_mid():
    closes = [10, 10, 10, 10, 10, 11, 12, 13, 14, 15, 12.4, 12.0, 11.0]
    pos = study.donchian_positions(closes, 5)
    assert pos[:4] == [False] * 4
    assert pos[4] is True            # flat window: close equals the highest close
    assert all(pos[5:10])
    # at t=9 the 5-day window is 11..15, mid 13 -> stop 13; 12.4 closes below it
    assert pos[10] is False
    assert pos[11] is False and pos[12] is False


def _reference_positions(closes, n):
    pos, long, stop = [], False, 0.0
    for t, close in enumerate(closes):
        if t < n - 1:
            pos.append(False)
            continue
        window = closes[t - n + 1:t + 1]
        mid = (max(window) + min(window)) / 2
        if long:
            stop = max(stop, mid)
            long = close >= stop
        elif close >= max(window):
            long, stop = True, mid
        pos.append(long)
    return pos


def test_positions_match_a_brute_force_reference():
    for seed in range(5):
        closes = _walk(600, drift=0.001, seed=seed)
        for n in (5, 20, 90):
            assert study.donchian_positions(closes, n) == _reference_positions(closes, n)


def test_rolling_vol_annualises_std():
    closes = [100.0]
    for i in range(120):
        closes.append(closes[-1] * (1.01 if i % 2 else 0.99))
    vol = study.rolling_vol(closes, 90)
    assert vol[89] is None and vol[90] is not None
    assert abs(vol[-1] - 0.01 * math.sqrt(365) * math.sqrt(90 / 89)) < 1e-3


def test_targets_need_a_year_of_history_and_liquidity():
    closes = _walk(500, drift=0.002, seed=5)
    series = _series(closes)
    targets = study.symbol_targets(series)
    assert min(targets) == series[study.MIN_HISTORY_DAYS][0]
    assert all(0.0 <= w <= 1.0 for w in targets.values())
    thin = _series(closes, volume=0.001)
    assert all(w == 0.0 for w in study.symbol_targets(thin).values())


def test_weights_earn_only_the_next_day_return():
    # flat for a year, then a strong uptrend: no position before the first new high
    closes = [100.0] * 400 + [100.0 * 1.01 ** k for k in range(1, 200)]
    sim = study.simulate({"BTC/JPY": _series(closes)}, ["BTC/JPY"])
    first_up = 400
    # the first up day's return (399 -> 400) is not earned: the weight set at close 399 is
    # from the flat window (fully long only because the close equals the flat high)
    assert all(e <= 1.0 + 1e-12 for e in sim["exposure"])
    assert sim["gross"][first_up - 1] <= 0.01 * max(sim["exposure"][first_up - 1], 0) + 1e-12
    assert sum(sim["gross"][first_up:]) > 0


def test_total_exposure_is_capped_at_one():
    data = {f"C{i}/JPY": _series([100.0 * 1.003 ** k for k in range(700)], volume=1e6)
            for i in range(6)}
    sim = study.simulate(data, sorted(data), target_vol=5.0)
    assert max(sim["exposure"]) <= 1.0 + 1e-9
    assert max(sim["exposure"]) > 0.99


def test_costs_lower_returns_in_order():
    data = {"BTC/JPY": _series(_walk(900, drift=0.001, seed=11)),
            "ETH/JPY": _series(_walk(900, drift=0.0005, seed=12))}
    sim = study.simulate(data, sorted(data))
    gross = sum(sim["gross"])
    taker = sum(study.net_returns(sim, 12, 12))
    maker = sum(study.net_returns(sim, -2, 12))
    assert sum(sim["turnover"]) > 0
    assert taker < maker < gross


def test_metrics_drawdown_and_cagr():
    m = study.metrics([0.1, -0.5, 0.2], [1, 0, 1], [1, 1, 1])
    assert abs(m["max_dd"] - (-0.5)) < 1e-12
    assert abs(m["cagr"] - (1.1 * 0.5 * 1.2) ** (365 / 3) + 1) < 1e-9
    assert abs(m["turnover_per_year"] - 2 * 365 / 3) < 1e-9


def test_run_study_reports_segments_and_benchmark():
    data = {"BTC/JPY": _series(_walk(2400, drift=0.001, seed=21)),
            "ETH/JPY": _series(_walk(2400, drift=0.0008, seed=22)),
            "XRP/JPY": _series(_walk(1800, drift=0.0, seed=23), t0=T0 + 600 * DAY)}
    report = study.run_study(data, split="2021-06-01")
    assert set(report["universes"]) == {"btc_eth", "all"}
    assert report["universes"]["btc_eth"]["symbols"] == ["BTC/JPY", "ETH/JPY"]
    for block in report["universes"].values():
        for seg in ("in_sample", "out_of_sample", "full"):
            assert set(study.COST_MODELS) <= set(block[seg])
        assert block["in_sample"]["to"] < "2021-06-01" <= block["out_of_sample"]["from"]
        # the warm-up year is not scored
        assert block["full"]["from"] >= "2018-01-01"
    assert "cagr" in report["benchmark"]["out_of_sample"]
    text = study.render(report)
    assert "BTC hold" in text and "out_of_sample" in text


def test_parse_candles_reads_bitbank_shape():
    payload = {"success": 1, "data": {"candlestick": [{"type": "1day", "ohlcv": [
        ["100", "110", "90", "105", "2.5", T0], ["105", "106", "100", "bad", "1", T0 + DAY]]}]}}
    assert study.parse_candles(payload) == [(T0, 105.0, 2.5)]
    assert study.parse_candles({"success": 0, "data": {"code": 10000}}) == []
    assert study.pair_id("BTC/JPY") == "btc_jpy"


def test_main_uses_injected_fetcher_and_cache(tmp_path, capsys):
    closes = {"BTC/JPY": _walk(1200, drift=0.001, seed=31), "ETH/JPY": _walk(1200, seed=32)}
    calls = []

    def fake_fetch(symbol, year):
        calls.append((symbol, year))
        rows = [[str(c), str(c), str(c), str(c), "1000000", T0 + i * DAY]
                for i, c in enumerate(closes[symbol])
                if study._ms_date(T0 + i * DAY).startswith(str(year))]
        return {"success": 1, "data": {"candlestick": [{"type": "1day", "ohlcv": rows}]}}

    cache = tmp_path / "daily.json"
    argv = ["--symbols", "BTC/JPY", "ETH/JPY", "--history-from", "2017", "--split", "2019-06-01",
            "--cache", str(cache), "--sleep-s", "0", "--json"]
    assert study.main(argv, fetch_year=fake_fetch) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["symbols"] == ["BTC/JPY", "ETH/JPY"]
    assert cache.is_file() and calls
    calls.clear()
    assert study.main(argv, fetch_year=fake_fetch) == 0
    assert calls == []                              # second run reads the cache
    capsys.readouterr()


def test_main_without_data_exits_2(capsys):
    def empty(symbol, year):
        return {"success": 0, "data": {"code": 10000}}

    assert study.main(["--symbols", "BTC/JPY", "--history-from", "2026", "--sleep-s", "0"],
                      fetch_year=empty) == 2
    assert "no daily candles" in capsys.readouterr().err
