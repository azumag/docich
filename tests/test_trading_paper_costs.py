from __future__ import annotations

import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.depth import DepthBook, DepthLevel  # noqa: E402
from docich.trading.arbitrage import TopOfBook  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.models import AllocationDecision, MarketInfo  # noqa: E402
from docich.trading.paper import (  # noqa: E402
    DEFAULT_SLIPPAGE_BPS,
    DEFAULT_TAKER_FEE_RATE,
    PaperBroker,
    PaperFillSkipped,
    paper_book_execution_price,
    paper_maker_round_trip_cost_bps,
    paper_execution_price,
    resolve_fee_rate,
    resolve_slippage_bps,
)
from docich.trading.strategy_lab import exit_sell_execution_price  # noqa: E402
from docich.trading.performance import realized_pnl_for_fill  # noqa: E402
from docich.trading.risk import CapitalPolicy  # noqa: E402
from docich.trading.status import build_public_status  # noqa: E402


D = Decimal


def market(
    symbol: str = "BTC/JPY",
    *,
    base_fee: str | None = "0.0005",
    quote_fee: str | None = "0.001",
) -> MarketInfo:
    return MarketInfo(
        symbol=symbol, base="BTC", quote="JPY", spot=True, active=True,
        taker_fee_rate_base=None if base_fee is None else D(base_fee),
        taker_fee_rate_quote=None if quote_fee is None else D(quote_fee),
    )


def decision(
    oid: str = "opp-1", *, side: str = "buy", price: str = "1000000",
    amount: str = "0.01",
) -> AllocationDecision:
    qty = D(amount)
    notional = qty * D(price)
    return AllocationDecision(
        opportunity_id=oid, strategy_id="momentum-v1", symbol="BTC/JPY",
        side=side, quote="JPY", amount=qty, price=D(price),
        quote_notional=notional, reference_notional=notional,
        reason_code="momentum_breakout",
    )


def deep_book() -> DepthBook:
    return DepthBook(
        "BTC/JPY",
        bids=(DepthLevel(D("1000000"), D("10")), DepthLevel(D("999000"), D("10"))),
        asks=(DepthLevel(D("1000000"), D("10")), DepthLevel(D("1001000"), D("10"))),
        as_of=1000.0,
    )


class TestPerMarketFees(unittest.TestCase):
    def test_buy_uses_higher_of_quote_and_base_fee(self):
        rate, source = resolve_fee_rate(market(), "buy")
        self.assertEqual((rate, source), (D("0.001"), "market"))
        rate, source = resolve_fee_rate(market(base_fee="0.002", quote_fee="0.001"), "buy")
        self.assertEqual((rate, source), (D("0.002"), "market"))

    def test_buy_is_not_free_when_published_base_fee_is_zero(self):
        # bitbank JPY pairs publish base=0 and quote=0.001..0.0012 (2026-11).
        rate, source = resolve_fee_rate(market(base_fee="0", quote_fee="0.0012"), "buy")
        self.assertEqual((rate, source), (D("0.0012"), "market"))

    def test_buy_falls_back_through_single_known_sides(self):
        self.assertEqual(resolve_fee_rate(market(base_fee="0.0007", quote_fee=None), "buy"),
                         (D("0.0007"), "market"))
        self.assertEqual(resolve_fee_rate(market(base_fee=None, quote_fee="0.0009"), "buy"),
                         (D("0.0009"), "market"))
        legacy = MarketInfo(symbol="BTC/JPY", base="BTC", quote="JPY", spot=True, active=True,
                            taker_fee_rate=D("0.0011"))
        self.assertEqual(resolve_fee_rate(legacy, "buy"), (D("0.0011"), "market"))

    def test_sell_uses_quote_fee(self):
        rate, source = resolve_fee_rate(market(), "sell")
        self.assertEqual((rate, source), (D("0.001"), "market"))

    def test_missing_market_falls_back(self):
        rate, source = resolve_fee_rate(None, "buy")
        self.assertEqual((rate, source), (DEFAULT_TAKER_FEE_RATE, "fallback"))

    def test_missing_fee_metadata_falls_back(self):
        bare = MarketInfo(symbol="BTC/JPY", base="BTC", quote="JPY", spot=True, active=True)
        rate, source = resolve_fee_rate(bare, "sell")
        self.assertEqual((rate, source), (DEFAULT_TAKER_FEE_RATE, "fallback"))

    def test_broker_applies_market_fee_to_price(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = PaperLedger(Path(tmp) / "paper.sqlite3")
            try:
                broker = PaperBroker(ledger, markets={"BTC/JPY": market()}, books={"BTC/JPY": deep_book()})
                fill = broker.fill(decision(), timestamp=1000.0)
                # Deep book: the ask VWAP is the top ask; only the (higher) quote
                # taker fee widens the buy.
                self.assertEqual(fill.price, D("1000000") * D("1.001"))
                assert fill.cost_context is not None
                self.assertEqual(fill.cost_context["model"], "paper-cost-v3")
                self.assertEqual(fill.cost_context["price_source"], "book_vwap")
                self.assertEqual(fill.cost_context["reference_close"], "1000000")
                self.assertEqual(fill.cost_context["top_bid"], "1000000")
                self.assertEqual(fill.cost_context["top_ask"], "1000000")
                self.assertEqual(fill.cost_context["spread_bps"], "0")
                self.assertEqual(fill.cost_context["fee_source"], "market")
                self.assertNotIn("slippage_bps", fill.cost_context)
                self.assertNotIn("slippage_source", fill.cost_context)
            finally:
                ledger.close()


class TestBookVwapExecution(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = PaperLedger(Path(self.tmp.name) / "paper.sqlite3")

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def _book(self, *, bids, asks):
        return DepthBook(
            "BTC/JPY",
            bids=tuple(DepthLevel(D(price), D(amount)) for price, amount in bids),
            asks=tuple(DepthLevel(D(price), D(amount)) for price, amount in asks),
            as_of=1000.0,
        )

    def test_buy_is_asks_vwap_plus_fee_without_slippage(self):
        book = self._book(bids=(("99", "10"),), asks=(("100", "1"), ("102", "1")))
        broker = PaperBroker(
            self.ledger, markets={"BTC/JPY": market()}, books={"BTC/JPY": book},
        )
        fill = broker.fill(decision(amount="2"), timestamp=1000.0)
        # VWAP = (100 * 1 + 102 * 1) / 2 = 101; fee = max(0.0005, 0.001).
        self.assertEqual(fill.price, D("101") * D("1.001"))
        assert fill.cost_context is not None
        self.assertEqual(fill.cost_context["top_bid"], "99")
        self.assertEqual(fill.cost_context["top_ask"], "100")
        self.assertEqual(fill.cost_context["reference_close"], "1000000")

    def test_sell_is_bids_vwap_minus_fee_without_slippage(self):
        book = self._book(bids=(("99", "1"), ("98", "1")), asks=(("100", "10"),))
        broker = PaperBroker(
            self.ledger, markets={"BTC/JPY": market()}, books={"BTC/JPY": book},
        )
        fill = broker.fill(decision("sell-vwap", side="sell", amount="2"), timestamp=1000.0)
        self.assertEqual(fill.price, D("98.5") * D("0.999"))
        assert fill.cost_context is not None
        self.assertEqual(fill.cost_context["top_bid"], "99")
        self.assertEqual(fill.cost_context["top_ask"], "100")

    def test_missing_book_does_not_fill(self):
        broker = PaperBroker(self.ledger)
        with self.assertRaises(PaperFillSkipped) as caught:
            broker.fill(decision(), timestamp=1000.0)
        self.assertEqual(caught.exception.reason_code, "book_unavailable")
        self.assertEqual(self.ledger.recent_fills(limit=10), [])

    def test_too_shallow_book_does_not_fill(self):
        book = self._book(bids=(("99", "10"),), asks=(("100", "0.5"),))
        broker = PaperBroker(self.ledger, books={"BTC/JPY": book})
        with self.assertRaises(PaperFillSkipped) as caught:
            broker.fill(decision(amount="1"), timestamp=1000.0)
        self.assertEqual(caught.exception.reason_code, "depth_insufficient")
        self.assertEqual(self.ledger.recent_fills(limit=10), [])

    def test_malformed_book_does_not_fill(self):
        class Broken:
            bids = [("not-a-price", "1")]
            asks = [("100", "1")]

        broker = PaperBroker(self.ledger, books={"BTC/JPY": Broken()})
        with self.assertRaises(PaperFillSkipped) as caught:
            broker.fill(decision(amount="1"), timestamp=1000.0)
        self.assertEqual(caught.exception.reason_code, "book_unavailable")
        self.assertEqual(self.ledger.recent_fills(limit=10), [])

    def test_cost_context_numbers_are_strings(self):
        broker = PaperBroker(self.ledger, books={"BTC/JPY": deep_book()})
        fill = broker.fill(decision(amount="0.01"), timestamp=1000.0)
        assert fill.cost_context is not None
        for key in ("reference_close", "top_bid", "top_ask", "spread_bps", "fee_rate"):
            self.assertIsInstance(fill.cost_context[key], str, key)
        self.assertEqual(fill.cost_context["model"], "paper-cost-v3")

    def test_book_execution_price_walks_full_depth(self):
        book = self._book(bids=(("99", "1"), ("98", "1")), asks=(("100", "10"),))
        price = paper_book_execution_price(D("2"), "sell", book=book, market=market())
        # Bid VWAP = (99 + 98) / 2 = 98.5; sell applies the quote taker fee.
        self.assertEqual(price, D("98.5") * D("0.999"))

    def test_book_execution_price_rejects_shallow_depth_for_both_sides(self):
        book = self._book(bids=(("99", "1"), ("98", "1")), asks=(("100", "1"),))
        # 3 units against 2 visible units: must not fall back to the best quote
        # (99 for sells / 100 for buys), which would be optimistic.
        self.assertIsNone(paper_book_execution_price(D("3"), "sell", book=book, market=market()))
        self.assertIsNone(paper_book_execution_price(D("3"), "buy", book=book, market=market()))

    def test_shallow_book_exit_uses_conservative_fallback_price(self):
        book = self._book(bids=(("99", "1"),), asks=(("100", "10"),))
        price = exit_sell_execution_price(
            "BTC/JPY", D("5"), D("100"),
            books={"BTC/JPY": book}, markets={"BTC/JPY": market()},
        )
        self.assertEqual(price, paper_execution_price(D("100"), "sell"))



class TestMakerRoundTripCost(unittest.TestCase):
    def test_deep_book_cost_is_maker_rebate_net_of_taker_fee(self):
        cost = paper_maker_round_trip_cost_bps(D("0.01"), book=deep_book(), taker_fee_rate=D("0.0012"))
        assert cost is not None
        # A 12 bps taker sell partly offset by the 2 bps maker rebate.
        self.assertLess(cost, D("11"))
        self.assertGreater(cost, D("9"))

    def test_thin_bid_depth_walks_the_liquidation_price(self):
        book = DepthBook(
            "BTC/JPY",
            bids=(DepthLevel(D("100"), D("1")), DepthLevel(D("90"), D("1"))),
            asks=(DepthLevel(D("101"), D("10")),),
            as_of=1000.0,
        )
        cost = paper_maker_round_trip_cost_bps(D("2"), book=book, taker_fee_rate=D("0.0012"))
        assert cost is not None
        # VWAP 95 against a maker entry at 100 is roughly a 5% immediate loss.
        self.assertGreater(cost, D("500"))

    def test_visible_depth_that_cannot_absorb_the_exit_is_maximally_expensive(self):
        book = DepthBook(
            "BTC/JPY",
            bids=(DepthLevel(D("100"), D("1")),),
            asks=(DepthLevel(D("101"), D("10")),),
            as_of=1000.0,
        )
        self.assertEqual(paper_maker_round_trip_cost_bps(D("2"), book=book), D("10000"))

    def test_top_only_book_is_not_misread_as_full_depth(self):
        top = TopOfBook("BTC/JPY", D("100"), D("101"), 1000.0,
                        bid_amount=D("1"), ask_amount=D("1"))
        self.assertIsNone(paper_maker_round_trip_cost_bps(D("2"), book=top))


class TestDepthSlippage(unittest.TestCase):
    def test_deep_book_has_no_slippage(self):
        bps, source = resolve_slippage_bps(amount=D("0.01"), side="buy", book=deep_book())
        self.assertEqual(source, "depth")
        self.assertEqual(bps, D("0"))

    def test_thin_book_widens_with_size(self):
        book = DepthBook(
            "BTC/JPY",
            bids=(DepthLevel(D("100"), D("10")),),
            asks=(DepthLevel(D("100"), D("1")), DepthLevel(D("102"), D("10"))),
            as_of=1000.0,
        )
        bps, source = resolve_slippage_bps(amount=D("2"), side="buy", book=book)
        self.assertEqual(source, "depth")
        # VWAP = (100*1 + 102*1)/2 = 101 -> 100 bps vs top 100.
        self.assertEqual(bps, D("100"))

    def test_insufficient_depth_falls_back(self):
        bps, source = resolve_slippage_bps(amount=D("100"), side="buy", book=deep_book())
        self.assertEqual((bps, source), (DEFAULT_SLIPPAGE_BPS, "fallback"))

    def test_missing_book_falls_back(self):
        bps, source = resolve_slippage_bps(amount=D("1"), side="sell", book=None)
        self.assertEqual((bps, source), (DEFAULT_SLIPPAGE_BPS, "fallback"))

    def test_top_of_book_quote_supported(self):
        top = TopOfBook("BTC/JPY", D("999"), D("1000"), 1000.0, bid_amount=D("5"), ask_amount=D("5"))
        bps, source = resolve_slippage_bps(amount=D("1"), side="sell", book=top)
        self.assertEqual((bps, source), (D("0"), "depth"))
        bps, source = resolve_slippage_bps(amount=D("50"), side="sell", book=top)
        self.assertEqual((bps, source), (DEFAULT_SLIPPAGE_BPS, "fallback"))

    def test_unsorted_book_levels_are_ordered_before_vwap(self):
        class Unsorted:
            bids = [(D("98"), D("1")), (D("100"), D("1")), (D("99"), D("1"))]
            asks = [(D("104"), D("1")), (D("100"), D("1")), (D("102"), D("1"))]

        buy_bps, buy_source = resolve_slippage_bps(amount=D("2"), side="buy", book=Unsorted())
        sell_bps, sell_source = resolve_slippage_bps(amount=D("2"), side="sell", book=Unsorted())
        self.assertEqual((buy_bps, buy_source), (D("100"), "depth"))
        self.assertEqual((sell_bps, sell_source), (D("50"), "depth"))

    def test_resolution_is_deterministic(self):
        first = resolve_slippage_bps(amount=D("2"), side="buy", book=deep_book())
        second = resolve_slippage_bps(amount=D("2"), side="buy", book=deep_book())
        self.assertEqual(first, second)


class TestCostAccounting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "paper.sqlite3"
        self.ledger = PaperLedger(self.db)
        self.broker = PaperBroker(
            self.ledger, markets={"BTC/JPY": market()}, books={"BTC/JPY": deep_book()},
        )

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def test_cost_breakdown_is_private_but_auditable(self):
        fill = self.broker.fill(decision(), timestamp=1000.0)
        stored = self.ledger.get_fill_for_opportunity("opp-1")
        assert stored is not None and stored.cost_context is not None
        self.assertEqual(stored.cost_context["fee_rate"], "0.001")
        payload = build_public_status(
            worker_state="idle", last_cycle_at=1000.0, eligible_symbols=["BTC/JPY"],
            capital_reference=D("100000"), deployed_reference=D("10000"),
            open_positions={"BTC/JPY": D("0.01")}, recent_fills=[fill],
            skipped_reason_codes=[],
        )
        blob = json.dumps(payload, sort_keys=True)
        self.assertNotIn("cost_context", blob)
        self.assertNotIn("fee_rate", blob)
        self.assertNotIn("slippage", blob)

    def test_pnl_notification_dashboard_share_net_cost(self):
        buy = self.broker.fill(decision("buy-1"), timestamp=1000.0)
        sell_decision = decision("sell-1", side="sell")
        sell = self.broker.fill(
            sell_decision, timestamp=1001.0,
        )
        # Sell uses the quote fee on the bid side: 1000000 * (1 - 0.001).
        self.assertEqual(sell.price, D("1000000") * D("0.999"))
        pnl = realized_pnl_for_fill(self.db, sell.fill_id)
        self.assertIsNotNone(pnl)
        # Same net-cost inputs the dashboard/performance path reads.
        self.assertEqual(pnl, sell.amount * (sell.price - buy.price))
        assert pnl is not None and pnl < D("0")  # round trip cannot profit after costs

    def test_reference_notional_stays_gross(self):
        fill = self.broker.fill(decision(), timestamp=1000.0)
        self.assertEqual(fill.reference_notional, D("0.01") * D("1000000"))

    def test_capital_ceiling_unchanged(self):
        policy = CapitalPolicy()
        self.assertEqual(policy.max_opportunity_fraction, D("0.30"))
        self.assertEqual(policy.max_total_deployed_fraction, D("1"))

    def test_execution_uses_public_data_only(self):
        source = Path(__file__).resolve().parents[1] / "src" / "docich" / "trading" / "paper.py"
        text = source.read_text(encoding="utf-8").lower()
        for banned in ("ccxt", "private_get", "private_post", "api_key", "api secret"):
            self.assertNotIn(banned, text)


if __name__ == "__main__":
    unittest.main()
