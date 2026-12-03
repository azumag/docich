"""PAPER maker entries (design docs/plans/2026-12-03-crypto-edge-and-maker.md, M1).

New buys rest as maker limits at the best bid and fill only when the market trades
strictly through the limit.  Synthetic frames and books only; no network.
"""
from __future__ import annotations

import json
from decimal import Decimal as D
from pathlib import Path
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading import paper as paper_module  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.market_data import MarketFrame  # noqa: E402
from docich.trading.models import AllocationDecision  # noqa: E402
from docich.trading.paper import PaperBroker  # noqa: E402
from docich.trading.worker import run_worker_cycle  # noqa: E402

from test_trading_worker import NOW, OneSymbolGateway, _global, _top  # noqa: E402

BID, ASK = "103.9", "104.1"   # 19 bps around the 104 momentum close: passes the gate


@pytest.fixture(autouse=True)
def _maker(monkeypatch):
    monkeypatch.setattr(paper_module, "PAPER_ENTRY_EXECUTION", "maker")


@pytest.fixture
def g():
    with tempfile.TemporaryDirectory() as tmp:
        yield _global(Path(tmp))


def _frame(last_close: str, *, last_at: float = NOW, base: str = "100") -> MarketFrame:
    """24 bars ending at ``last_at``; with ``base`` 100 the last close is a momentum signal.

    Later-cycle frames use ``base="104"`` so the bar that started when the order was
    placed (``NOW``) did not trade below the limit; only the newest bar is under test.
    """
    stamps = tuple(last_at - (23 - i) * 300 for i in range(24))
    closes = [D(base)] * 23 + [D(last_close)]
    return MarketFrame("BTC/JPY", 300, stamps, tuple(closes), tuple(D("1") for _ in range(24)))


def _cycle(g, *, now, frame=None, bid=BID, ask=ASK, index=1):
    gateway = OneSymbolGateway(book=_top(bid=bid, ask=ask), frame=frame or _frame("104"))
    return run_worker_cycle(g, gateway=gateway, cycle_index=index, now=now,
                            observation_now_fn=lambda: now)


def _ledger(g) -> PaperLedger:
    return PaperLedger(g.state_dir / "trading" / "paper.sqlite3")


def _summary(g) -> dict:
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    return status["worker_summary"]


def _rows(g):
    ledger = _ledger(g)
    try:
        return ledger._conn.execute(
            "SELECT symbol, limit_price, status, close_reason FROM paper_resting_orders "
            "ORDER BY created_at").fetchall()
    finally:
        ledger.close()


def test_a_buy_rests_at_the_best_bid_and_reserves_its_notional(g):
    result = _cycle(g, now=NOW)
    assert result.new_fill_count == 0
    ledger = _ledger(g)
    try:
        assert ledger.recent_fills(limit=5) == []
        [order] = ledger.open_resting_orders()
        assert order.decision.price == D(BID)
        assert order.expires_at == NOW + paper_module.MAKER_TTL_S
        assert ledger.resting_buy_reserved() == order.decision.reference_notional > 0
    finally:
        ledger.close()
    summary = _summary(g)
    assert summary["resting_order_count"] == 1 and summary["maker_placed"] == 1


def test_one_resting_order_per_symbol(g):
    _cycle(g, now=NOW)
    _cycle(g, now=NOW + 60, index=2)
    assert [row[2] for row in _rows(g)] == ["open"]
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    assert "resting_order_exists" in status["skipped_reason_codes"]


def test_a_later_close_strictly_below_the_limit_fills_at_the_limit_with_the_maker_fee(g):
    _cycle(g, now=NOW)
    result = _cycle(g, now=NOW + 360, frame=_frame("103.8", last_at=NOW + 300, base="104"), index=2)
    assert result.new_fill_count >= 1
    ledger = _ledger(g)
    try:
        buy = next(fill for fill in ledger.recent_fills(limit=10) if fill.side == "buy")
        assert buy.price == D(BID) * (D("1") + paper_module.MAKER_FEE_RATE)
        assert buy.cost_context["model"] == "paper-cost-v4"
        assert buy.cost_context["fill_trigger"] == "close_through"
        assert buy.cost_context["limit"] == BID
    finally:
        ledger.close()
    assert _rows(g)[0][2:] == ("filled", "close_through")
    assert _summary(g)["maker_filled"] == 1


def test_an_equal_price_never_fills(g):
    _cycle(g, now=NOW)
    _cycle(g, now=NOW + 360, frame=_frame(BID, last_at=NOW + 300, base="104"), ask=BID + "1", index=2)
    assert _rows(g)[0][2] == "open"


def test_a_best_ask_below_the_limit_fills(g):
    _cycle(g, now=NOW)
    _cycle(g, now=NOW + 60, bid="103.7", ask="103.8", index=2)
    assert _rows(g)[0][2:] == ("filled", "ask_through")


def test_an_unfilled_order_expires_after_the_ttl(g):
    _cycle(g, now=NOW)
    _cycle(g, now=NOW + paper_module.MAKER_TTL_S + 1, index=2)
    rows = _rows(g)
    assert rows[0][2:] == ("expired", "ttl")
    assert _summary(g)["maker_expired"] == 1


def test_an_order_of_another_experiment_is_cancelled(g):
    trading = g.state_dir / "trading"
    trading.mkdir(parents=True, exist_ok=True)
    ledger = PaperLedger(trading / "paper.sqlite3")
    try:
        ledger.place_resting_order(
            AllocationDecision("old-1", "momentum-v1", "BTC/JPY", "buy", "JPY", D("1"),
                               D("103"), D("103"), D("103"), "momentum_breakout"),
            experiment_key="an-older-experiment", signal_context=None, now=NOW - 10,
            expires_at=NOW + 500)
    finally:
        ledger.close()
    _cycle(g, now=NOW)
    first = _rows(g)[0]
    assert first[2:] == ("cancelled", "experiment_changed")


def test_an_exit_withdraws_the_waiting_buy_of_the_symbol(g):
    trading = g.state_dir / "trading"
    trading.mkdir(parents=True, exist_ok=True)
    ledger = PaperLedger(trading / "paper.sqlite3")
    try:
        seeded = AllocationDecision("seed-buy", "momentum-v1", "BTC/JPY", "buy", "JPY", D("1"),
                                    D("100"), D("100"), D("100"), "momentum_breakout")
        PaperBroker(ledger, books={"BTC/JPY": _top(bid="100", ask="100")},
                    taker_fee_rate="0").fill(seeded, timestamp=NOW - 1000)
        ledger.place_resting_order(
            AllocationDecision("rest-1", "momentum-v1", "BTC/JPY", "buy", "JPY", D("1"),
                               D("99"), D("99"), D("99"), "momentum_breakout"),
            experiment_key="legacy", signal_context=None, now=NOW - 10, expires_at=NOW + 500)
    finally:
        ledger.close()
    # +100% on the held unit: the built-in exit fires.
    _cycle(g, now=NOW, frame=_frame("200"), bid="199", ask="201")
    # The order belongs to the current (legacy, no experiment) entries, so only the
    # exit can withdraw it.
    assert ("cancelled", "exit_decided") in {row[2:] for row in _rows(g)}
    ledger = PaperLedger(trading / "paper.sqlite3")
    try:
        assert "BTC/JPY" not in ledger.positions()
    finally:
        ledger.close()


def test_taker_mode_restores_the_immediate_v3_fill(g, monkeypatch):
    monkeypatch.setattr(paper_module, "PAPER_ENTRY_EXECUTION", "taker")
    result = _cycle(g, now=NOW)
    assert result.new_fill_count == 1
    assert _rows(g) == []
