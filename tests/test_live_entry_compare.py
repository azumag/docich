"""Maker vs taker replay of the active LIVE policies (``docich.trading.live_entry_compare``)."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from docich.trading import live_entry_compare as compare
from docich.trading.backtest import maker_fill_price

from test_backtest import experiment, rows
from test_trading_live_support import Harness, Workspace, block_network


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    block_network(monkeypatch)


def test_both_replays_run_the_same_policy_and_report_per_symbol_and_in_total():
    spec = experiment(exit_threshold="50")
    # Entry on bar 25; the maker limit 99.90 fills on the 99.89 close; then a rally exits both.
    closes = [100] * 25 + [99.89, 100, 101, 101.5, 101.5]
    report = compare.compare_entries({"BTC/JPY": spec}, {"BTC/JPY": rows(closes)},
                                     {"BTC/JPY": D("20")})
    item = report["symbols"]["BTC/JPY"]
    assert item["bars"] == len(closes) and item["spread_bps"] == 20.0
    maker, taker = item["maker"], item["taker"]
    assert maker["trades"] >= 1 and taker["trades"] >= 1
    assert maker["low_touch"] >= 1
    # The maker entry is cheaper: its first trade entered at the rebated limit.
    assert maker["cost_mean_bps"] < taker["cost_mean_bps"]
    assert report["total"]["maker"]["trades"] == maker["trades"]
    assert maker_fill_price(D("99.900")) < D("99.9")
    assert compare._text(report).splitlines()[-1].startswith("TOTAL")


def test_a_symbol_without_bars_reports_zero_trades():
    report = compare.compare_entries({"OAS/JPY": experiment()}, {}, {})
    assert report["symbols"]["OAS/JPY"]["maker"]["trades"] == 0
    assert report["total"]["taker"]["net_mean_bps"] is None


def test_the_active_live_policies_are_read_without_writing():
    ws = Workspace()
    h = Harness(ws)
    try:
        path = ws.layout.ledger_path
        assert compare.active_live_experiments(path) == {}
        h.ledger.record_owner_activation(h.lease, h.ps, operator="test", note="activate",
                                         now=h.clock.seconds())
        got = compare.active_live_experiments(path)
        assert set(got) == set(h.ps.policies)
        assert got["OAS/JPY"].experiment_id == h.ps.policies["OAS/JPY"].experiment.experiment_id
        assert got["OAS/JPY"].exit_rules == h.ps.policies["OAS/JPY"].experiment.exit_rules
    finally:
        h.close()
        ws.cleanup()


def test_main_refuses_a_missing_state(tmp_path, capsys):
    assert compare.main(["--state-dir", str(tmp_path)]) == 2
