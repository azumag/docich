"""PAPER maker entries (design docs/plans/2026-12-03-crypto-edge-and-maker.md, M1).

New buys rest as maker limits at the best bid and fill only when the market trades
strictly through the limit.  Synthetic frames and books only; no network.
"""
from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading import paper as paper_module  # noqa: E402
from docich.trading.depth import DepthBook, DepthLevel  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.market_data import MarketFrame  # noqa: E402
from docich.trading.models import AllocationDecision, MarketInfo  # noqa: E402
from docich.trading.paper import PaperBroker  # noqa: E402
from docich.trading.worker import _maker_limit_decision, run_worker_cycle  # noqa: E402

from test_trading_worker import NOW, DepthGateway, OneSymbolGateway, _global, _top  # noqa: E402

BID, ASK = "103.9", "104.1"   # 19 bps around the 104 momentum close: passes the gate


def _path_frame(symbol: str, closes: list[str]) -> MarketFrame:
    stamps = tuple(NOW - (len(closes) - 1 - index) * 300 for index in range(len(closes)))
    return MarketFrame(
        symbol, 300, stamps, tuple(D(value) for value in closes),
        tuple(D("1") for _ in closes),
    )


def _depth_book(symbol: str, bids, ask: str = ASK) -> DepthBook:
    return DepthBook(
        symbol,
        bids=tuple(DepthLevel(D(price), D(amount)) for price, amount in bids),
        asks=(DepthLevel(D(ask), D("1000000")),),
        as_of=NOW,
    )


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


def test_a_deep_full_depth_book_still_places_the_maker_order(g):
    book = DepthBook(
        "BTC/JPY",
        bids=(DepthLevel(D(BID), D("1000000")),),
        asks=(DepthLevel(D(ASK), D("1000000")),),
        as_of=NOW,
    )
    result = run_worker_cycle(
        g, gateway=OneSymbolGateway(book=book, frame=_frame("104")), cycle_index=1,
        now=NOW, observation_now_fn=lambda: NOW,
    )
    assert result.new_fill_count == 0
    assert len(_rows(g)) == 1
    assert _summary(g)["maker_placed"] == 1


def test_thin_bid_depth_blocks_a_new_maker_entry(g):
    book = DepthBook(
        "BTC/JPY",
        bids=(DepthLevel(D(BID), D("1")), DepthLevel(D("80"), D("1000000"))),
        asks=(DepthLevel(D(ASK), D("1000000")),),
        as_of=NOW,
    )
    result = run_worker_cycle(
        g, gateway=OneSymbolGateway(book=book, frame=_frame("104")), cycle_index=1,
        now=NOW, observation_now_fn=lambda: NOW,
    )
    assert result.new_fill_count == 0
    assert _rows(g) == []
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    assert "depth_cost_too_high" in status["skipped_reason_codes"]
    assert _summary(g)["maker_placed"] == 0


def test_a_rejected_thin_book_does_not_starve_a_lower_liquid_entry(g):
    jump = ["100"] * 23 + ["104"]
    zig = [
        "100", "101", "99", "102", "98", "103", "97", "104",
        "96", "103", "97", "102", "98", "101", "99", "100",
        "100", "100", "100", "100", "100", "100", "100", "104",
    ]
    frames = {
        "AAA/JPY": _path_frame("AAA/JPY", jump),
        "BBB/JPY": _path_frame("BBB/JPY", zig),
        "CCC/JPY": _path_frame("CCC/JPY", ["100"] * 24),
    }

    books = {
        "AAA/JPY": _depth_book("AAA/JPY", (("103.9", "1"), ("80", "1000000"))),
        "BBB/JPY": _depth_book("BBB/JPY", (("103.9", "1000000"),)),
        "CCC/JPY": _depth_book("CCC/JPY", (("99.9", "1000000"),)),
    }
    trading = g.state_dir / "trading"
    trading.mkdir(parents=True, exist_ok=True)
    ledger = PaperLedger(trading / "paper.sqlite3")
    try:
        # 9,000 / 10,000 JPY is already deployed, so the first 936 JPY buy would
        # exhaust this cycle's remaining capacity before the reallocation fix.
        seeded = AllocationDecision(
            "seed-ccc", "momentum-v1", "CCC/JPY", "buy", "JPY", D("90"),
            D("100"), D("9000"), D("9000"), "momentum_breakout",
        )
        ledger.record_fill(seeded, timestamp=NOW - 1000)
    finally:
        ledger.close()

    result = run_worker_cycle(
        g, gateway=DepthGateway(books, frames), cycle_index=1, now=NOW,
        observation_now_fn=lambda: NOW,
    )
    assert result.new_fill_count == 0
    rows = _rows(g)
    assert [(row[0], row[2]) for row in rows] == [("BBB/JPY", "open")]
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    assert "depth_cost_too_high" in status["skipped_reason_codes"]
    assert _summary(g)["maker_placed"] == 1


def test_reallocation_rechecks_a_lower_entry_whose_first_size_was_below_minimum(g):
    jump = ["100"] * 23 + ["104"]
    zig = [
        "100", "101", "99", "102", "98", "103", "97", "104",
        "96", "103", "97", "102", "98", "101", "99", "100",
        "100", "100", "100", "100", "100", "100", "100", "104",
    ]
    frames = {
        "AAA/JPY": _path_frame("AAA/JPY", jump),
        "BBB/JPY": _path_frame("BBB/JPY", zig),
        "CCC/JPY": _path_frame("CCC/JPY", ["100"] * 24),
    }
    books = {
        "AAA/JPY": _depth_book("AAA/JPY", (("103.9", "1"), ("80", "1000000"))),
        "BBB/JPY": _depth_book("BBB/JPY", (("104.1", "1000000"),), ask="104.2"),
        "CCC/JPY": _depth_book("CCC/JPY", (("99.9", "1000000"),)),
    }
    gateway = DepthGateway(books, frames)
    gateway.markets = {
        symbol: replace(market, min_amount=D("6"), amount_step=D("1"))
        for symbol, market in gateway.markets.items()
    }
    trading = g.state_dir / "trading"
    trading.mkdir(parents=True, exist_ok=True)
    ledger = PaperLedger(trading / "paper.sqlite3")
    try:
        # Leaves 2,150 JPY. AAA first reserves 1,456 JPY, so BBB initially gets
        # only six units at the 104 close; at the 104.1 best bid those six units
        # exceed their exact 624 JPY allocation and round down below the six-unit
        # minimum unless AAA's released budget is reallocated first.
        seeded = AllocationDecision(
            "seed-ccc", "momentum-v1", "CCC/JPY", "buy", "JPY", D("78.5"),
            D("100"), D("7850"), D("7850"), "momentum_breakout",
        )
        ledger.record_fill(seeded, timestamp=NOW - 1000)
    finally:
        ledger.close()

    result = run_worker_cycle(
        g, gateway=gateway, cycle_index=1, now=NOW,
        observation_now_fn=lambda: NOW,
    )
    assert result.new_fill_count == 0
    rows = _rows(g)
    assert [(row[0], row[2]) for row in rows] == [("BBB/JPY", "open")]
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    assert "depth_cost_too_high" in status["skipped_reason_codes"]
    assert "below_min_amount" not in status["skipped_reason_codes"]
    assert _summary(g)["maker_placed"] == 1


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


def test_a_close_in_the_placement_bar_cannot_fill_the_order(g):
    """The bar observed at placement is not evidence of a through-trade."""
    _cycle(g, now=NOW)
    ledger = _ledger(g)
    try:
        [order] = ledger.open_resting_orders()
        assert order.placed_bar_start == NOW
    finally:
        ledger.close()
    # Same 5m bar (last bar still starts at NOW), now closing below the limit.
    result = _cycle(g, now=NOW + 60,
                    frame=_frame("103.8", last_at=NOW, base="104"), index=2)
    assert result.new_fill_count == 0
    assert _rows(g)[0][2] == "open"
    assert _summary(g)["maker_filled"] == 0


def test_a_recorded_opportunity_is_not_placed_twice_in_the_same_bar(g):
    _cycle(g, now=NOW)
    result = _cycle(g, now=NOW + 60, bid="103.7", ask="103.8", index=2)
    assert result.new_fill_count >= 1
    assert _rows(g)[0][2:] == ("filled", "ask_through")
    # The now-open position must not produce another placement.
    status = json.loads(
        (g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    assert "position_open" in status["skipped_reason_codes"]
    assert status["worker_summary"]["maker_placed"] == 0
    _cycle(g, now=NOW + 120, index=3)
    assert [row[2] for row in _rows(g)] == ["filled"]
    summary = _summary(g)
    assert summary["maker_placed"] == 0 and summary["maker_filled"] == 0


def _decision(opportunity_id: str, *, price: str = "100") -> AllocationDecision:
    return AllocationDecision(opportunity_id, "momentum-v1", "BTC/JPY", "buy", "JPY",
                              D("1"), D(price), D(price), D(price), "momentum_breakout")


def test_place_resting_order_rejects_an_already_recorded_opportunity(tmp_path):
    ledger = PaperLedger(tmp_path / "paper.sqlite3")
    try:
        decision = _decision("dup-1")
        first = ledger.place_resting_order(
            decision, experiment_key="exp", signal_context=None, now=NOW,
            expires_at=NOW + 600, placed_bar_start=NOW)
        assert first is not None and first.placed_bar_start == NOW
        assert ledger.place_resting_order(
            decision, experiment_key="exp", signal_context=None, now=NOW + 60,
            expires_at=NOW + 660) is None
        assert ledger.close_resting_order(first.order_id, status="cancelled",
                                          reason="test", now=NOW + 60)
        # A closed order still blocks re-placement of the same opportunity.
        assert ledger.place_resting_order(
            decision, experiment_key="exp", signal_context=None, now=NOW + 120,
            expires_at=NOW + 720) is None
        # A recorded fill blocks placement too.
        filled = _decision("dup-2")
        ledger.record_fill(filled, timestamp=NOW)
        assert ledger.place_resting_order(
            filled, experiment_key="exp", signal_context=None, now=NOW,
            expires_at=NOW + 600) is None
        assert ledger.open_resting_orders() == []
    finally:
        ledger.close()


def test_fill_resting_order_closes_and_fills_in_one_step(tmp_path):
    ledger = PaperLedger(tmp_path / "paper.sqlite3")
    try:
        decision = _decision("fill-1")
        order = ledger.place_resting_order(
            decision, experiment_key="exp", signal_context=None, now=NOW,
            expires_at=NOW + 600, placed_bar_start=NOW)
        assert order is not None
        fill = ledger.fill_resting_order(
            order.order_id, decision, timestamp=NOW + 300,
            close_reason="ask_through", cost_context={"model": "paper-cost-v4"})
        assert fill is not None and fill.opportunity_id == "fill-1"
        rows = ledger._conn.execute(
            "SELECT status, close_reason FROM paper_resting_orders").fetchall()
        assert rows == [("filled", "ask_through")]
        # Not open anymore: a second fill attempt is a no-op, not a duplicate.
        assert ledger.fill_resting_order(
            order.order_id, decision, timestamp=NOW + 600,
            close_reason="ask_through") is None
        assert len(ledger.recent_fills(limit=10)) == 1
    finally:
        ledger.close()


def test_maker_limit_decision_rejects_orders_below_exchange_minimums():
    # amount * limit (50) fits the reference notional, so _cap_reduced_buy
    # returns early — the limit-priced exchange minimums must still apply.
    decision = AllocationDecision("min-1", "momentum-v1", "BTC/JPY", "buy", "JPY",
                                  D("0.5"), D("104"), D("52"), D("52"),
                                  "momentum_breakout")
    market = MarketInfo("BTC/JPY", "BTC", "JPY", True, True, amount_step=D("0.1"),
                        min_amount=D("1"), min_cost=D("100"))
    placed, reason = _maker_limit_decision(decision, market, D("100"))
    assert placed is None and reason == "below_min_amount"
    market = MarketInfo("BTC/JPY", "BTC", "JPY", True, True, amount_step=D("0.1"),
                        min_amount=D("0.1"), min_cost=D("100"))
    placed, reason = _maker_limit_decision(decision, market, D("100"))
    assert placed is None and reason == "below_min_cost"
