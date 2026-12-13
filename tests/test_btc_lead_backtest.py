"""Read-only BTC lead-lag study on stored 5-minute bars (``docich.trading.btc_lead_backtest``)."""
from __future__ import annotations

import hashlib
import json
import random

from docich.trading import btc_lead_backtest as study
from docich.trading.ohlcv_store import BAR_MS, OhlcvStore, trading_ohlcv_db_path

T0 = 1_796_515_200_000          # 2026-12-05T00:00:00Z


def _series(returns, start=100.0):
    price, out = start, []
    for r in returns:
        open_ = price
        price *= 1 + r
        out.append((open_, price))
    return out


def _bars(series, t0=T0):
    return {t0 + i * BAR_MS: oc for i, oc in enumerate(series)}


def market(n=3000, *, lag=3, beta=1.0, seed=7, noise=0.0005):
    rng = random.Random(seed)
    btc = [rng.gauss(0, 0.004) for _ in range(n)]
    led = [beta * (btc[i - lag] if i >= lag else 0.0) + rng.gauss(0, noise) for i in range(n)]
    free = [rng.gauss(0, 0.004) for _ in range(n)]
    return {"BTC/JPY": _bars(_series(btc)), "LED/JPY": _bars(_series(led)),
            "FREE/JPY": _bars(_series(free))}


def combo(report, look, hold, thr):
    (c,) = [c for c in report["combos"]
            if (c["lookback_min"], c["horizon_min"], c["threshold_bps"]) == (look, hold, thr)]
    return c


def test_an_alt_that_follows_btc_beats_the_cost_and_an_unrelated_one_does_not():
    report = study.run_study(market())
    c = combo(report, 15, 30, 20.0)
    assert c["per_alt"]["LED/JPY"]["net_bps"] > 20 and c["per_alt"]["LED/JPY"]["t"] > 4
    assert c["per_alt"]["FREE/JPY"]["net_bps"] < 0
    # pooled with the unrelated alt, only the strongest BTC moves clear the bar
    assert report["beats_cost"] == [{"lookback_min": 15, "horizon_min": 30, "threshold_bps": 50.0}]
    assert report["combos_tried"] == 12


def test_unrelated_alts_beat_nothing():
    data = market(seed=3)
    del data["LED/JPY"]
    report = study.run_study(data)
    assert report["beats_cost"] == []
    assert all(c["pooled"]["net_bps"] < 0 for c in report["combos"] if c["pooled"]["trades"])


def test_trades_enter_next_open_do_not_overlap_and_skip_gaps():
    btc = _bars(_series([0.01] * 40))                    # BTC rises every bar
    alt_series = _series([0.001] * 40)
    alt = _bars(alt_series)
    trades, base = study.alt_trades(btc, alt, lookback_bars=3, horizon_bars=6, threshold_bps=0)
    # signals from bar 3; each trade holds 6 bars; last full window ends at bar 39
    assert len(trades) == 6 and len(base) == 34
    assert abs(trades[0] - ((1.001 ** 6) - 1) * 10_000) < 1e-6    # open of t+1 .. close of t+6
    del alt[T0 + 10 * BAR_MS]
    gapped, _ = study.alt_trades(btc, alt, lookback_bars=3, horizon_bars=6, threshold_bps=0)
    assert len(gapped) < len(trades)


def test_spread_is_charged_and_a_missing_leader_is_reported():
    data = market(n=600)
    report = study.run_study(data, {"LED/JPY": 30.0, "FREE/JPY": 10.0})
    led = combo(report, 15, 30, 0.0)["per_alt"]["LED/JPY"]
    assert round(led["net_bps"] - led["net_spread_bps"], 2) == 30.0
    missing = study.run_study({"ETH/JPY": data["LED/JPY"]})
    assert missing["error"] == "leader_missing" and "no stored bars" in study.render(missing)


def _store(tmp_path, data, spreads=None):
    path = trading_ohlcv_db_path(tmp_path / "trading")
    path.parent.mkdir(parents=True)
    with OhlcvStore(path) as store:
        for symbol, bars in data.items():
            store.upsert_bars(symbol, [(ts, o, max(o, c), min(o, c), c, 1) for ts, (o, c) in bars.items()])
        for symbol, value in (spreads or {}).items():
            store.record_book_top(symbol, T0 + 60_000, value)
    return path


def test_cli_reads_the_store_without_changing_it(tmp_path, capsys):
    path = _store(tmp_path, market(n=900), {"LED/JPY": 12})
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    assert study.main(["--state-dir", str(tmp_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["alts"] == ["FREE/JPY", "LED/JPY"]
    assert combo(report, 15, 30, 0.0)["per_alt"]["LED/JPY"]["net_spread_bps"] is not None
    assert study.main(["--state-dir", str(tmp_path), "--symbols", "LED/JPY"]) == 0
    assert "beats cost:" in capsys.readouterr().out
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert study.main(["--state-dir", str(tmp_path), "--since", "2026-13-01"]) == 2
    assert study.main(["--state-dir", str(tmp_path / "none")]) == 2
    assert study.main(["--state-dir", str(tmp_path), "--since", "2027-01-01"]) == 1
