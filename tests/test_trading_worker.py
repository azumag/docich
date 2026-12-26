from __future__ import annotations

import json
import sys
import threading
import time
from dataclasses import replace
import tempfile
import unittest
from unittest import mock
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.trading.arbitrage import TopOfBook  # noqa: E402
from docich.trading.depth import DepthBook, DepthLevel  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.market_data import MarketFrame  # noqa: E402
from docich.trading.notifications import _render_event_with_local_facts, _safe_status  # noqa: E402
from docich.trading.models import AllocationDecision, MarketInfo  # noqa: E402
from docich.trading.paper import PaperBroker  # noqa: E402
from docich.trading.settlement import CircuitBreakStatus  # noqa: E402
from docich.trading.strategies import StrategyPolicy  # noqa: E402
from docich.trading.strategy_store import save_strategy_policy  # noqa: E402
from docich.trading.worker import run_paper_worker, run_worker_cycle  # noqa: E402


# These tests pin immediate (v3 taker) buy fills; maker entries are covered in
# tests/test_trading_paper_maker.py (design 2026-12-03 M1).
from docich.trading import paper as _paper_module  # noqa: E402
_SAVED_ENTRY_EXECUTION = _paper_module.PAPER_ENTRY_EXECUTION


def setUpModule():
    _paper_module.PAPER_ENTRY_EXECUTION = "taker"


def tearDownModule():
    _paper_module.PAPER_ENTRY_EXECUTION = _SAVED_ENTRY_EXECUTION

D = Decimal
NOW = 1_800_000_000.0


def _frame(symbol: str, *, momentum: bool = False, volume: str = "1") -> MarketFrame:
    timestamps = tuple(NOW - (23 - i) * 300 for i in range(24))
    closes = [D("100") for _ in range(24)]
    if momentum:
        closes[-1] = D("104")
    return MarketFrame(
        symbol=symbol,
        timeframe_seconds=300,
        timestamps=timestamps,
        closes=tuple(closes),
        volumes=tuple(D(volume) for _ in range(24)),
    )


def _market(symbol: str) -> MarketInfo:
    base, quote = symbol.split("/")
    return MarketInfo(
        symbol=symbol,
        base=base,
        quote=quote,
        spot=True,
        active=True,
        amount_step=D("1"),
        min_amount=D("1"),
        min_cost=D("1"),
        market_order_enabled=True,
    )


class FakeStrategyGateway:
    def __init__(self, *, one_bad_symbol: bool = False):
        self.markets = {
            "BTC/JPY": _market("BTC/JPY"),
            "ETH/JPY": _market("ETH/JPY"),
            "SOL/JPY": _market("SOL/JPY"),
        }
        if one_bad_symbol:
            self.markets["BAD/JPY"] = _market("BAD/JPY")
        self.frames = {
            "BTC/JPY": _frame("BTC/JPY", momentum=True),
            "ETH/JPY": _frame("ETH/JPY"),
            "SOL/JPY": _frame("SOL/JPY"),
        }
        self.one_bad_symbol = one_bad_symbol

    def discover_markets(self):
        return dict(self.markets)

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        self.last_frame_args = (timeframe, limit, now)
        symbol = list(symbols)[0]
        if self.one_bad_symbol and symbol == "BAD/JPY":
            raise RuntimeError("public history unavailable")
        return {symbol: self.frames[symbol]}

    def fetch_top_books(self, symbols, *, now, limit=20):
        self.last_book_args = (tuple(symbols), now, limit)
        books = {}
        for symbol in symbols:
            frame = self.frames.get(symbol)
            if frame is None:
                continue
            price = frame.last_price
            books[symbol] = TopOfBook(
                symbol, price * D("0.999"), price * D("1.001"), now,
                bid_amount=D("1000000"), ask_amount=D("1000000"),
            )
        return books

    def fetch_depth_books(self, symbols, *, now, limit=20):
        self.last_book_args = (tuple(symbols), now, limit)
        books = {}
        for symbol in symbols:
            frame = self.frames.get(symbol)
            if frame is None:
                continue
            price = frame.last_price
            books[symbol] = DepthBook(
                symbol,
                (_level(price * D("0.999"), 1000000),),
                (_level(price * D("1.001"), 1000000),),
                now,
            )
        return books


def _global(root: Path, *, capital: int = 10000):
    cfg = root / "docich.toml"
    cfg.write_text(
        "[paths]\nstate_dir = \"run\"\n"
        "[trading]\npaper_worker_enabled = true\ninterval_s = 60\n"
        f"paper_capital_jpy = {capital}\n",
        encoding="utf-8",
    )
    return config.load_global(root, config_path=cfg)


def _level(price, amount):
    return DepthLevel(D(str(price)), D(str(amount)))


class FakeTriangleGateway:
    def __init__(self, *, fail_depth: bool = False):
        self.fail_depth = fail_depth
        self.markets = {
            "BTC/JPY": MarketInfo("BTC/JPY", "BTC", "JPY", True, True, amount_step=D("0.0001"), min_amount=D("0.0001"), taker_fee_rate=D("0.001")),
            "ETH/BTC": MarketInfo("ETH/BTC", "ETH", "BTC", True, True, amount_step=D("0.0001"), min_amount=D("0.0001"), taker_fee_rate=D("0.001")),
            "ETH/JPY": MarketInfo("ETH/JPY", "ETH", "JPY", True, True, amount_step=D("0.0001"), min_amount=D("0.0001"), taker_fee_rate=D("0.001")),
        }

    def discover_markets(self):
        return dict(self.markets)

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        symbol = list(symbols)[0]
        return {symbol: _frame(symbol)}

    def fetch_circuit_break_statuses(self, symbols):
        return {symbol: CircuitBreakStatus(symbol, "NONE", "NORMAL", NOW, fetched_at=NOW) for symbol in symbols}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        if self.fail_depth:
            raise RuntimeError("depth unavailable")
        all_books = {
            "BTC/JPY": DepthBook("BTC/JPY", (_level(99, 1000),), (_level(100, 1000),), NOW),
            "ETH/BTC": DepthBook("ETH/BTC", (_level("0.049", 10000),), (_level("0.05", 10000),), NOW),
            "ETH/JPY": DepthBook("ETH/JPY", (_level("5.2", 10000),), (_level("5.3", 10000),), NOW),
        }
        return {symbol: all_books[symbol] for symbol in symbols}


class FlakyStrategyGateway(FakeStrategyGateway):
    """Fails the first fetch for BAD/JPY, then succeeds (transient hiccup)."""

    def __init__(self):
        super().__init__(one_bad_symbol=False)
        self.markets["BAD/JPY"] = _market("BAD/JPY")
        self.frames["BAD/JPY"] = _frame("BAD/JPY")
        self.fail_once = {"BAD/JPY"}
        self.fetch_counts: dict[str, int] = {}

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        symbol = list(symbols)[0]
        self.fetch_counts[symbol] = self.fetch_counts.get(symbol, 0) + 1
        if symbol in self.fail_once:
            self.fail_once.discard(symbol)
            raise RuntimeError("transient public history failure")
        return {symbol: self.frames.get(symbol, _frame(symbol))}


class OneSymbolGateway(FakeStrategyGateway):
    """One BTC/JPY symbol with a chosen frame and book (None = no book)."""

    def __init__(self, *, book, frame: MarketFrame | None = None):
        super().__init__()
        self.markets = {"BTC/JPY": _market("BTC/JPY")}
        self.frames = {"BTC/JPY": frame or _frame("BTC/JPY", momentum=True)}
        self.book = book

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        self.last_frame_args = (timeframe, limit, now)
        return {symbol: self.frames[symbol] for symbol in symbols if symbol in self.frames}

    def fetch_top_books(self, symbols, *, now, limit=20):
        self.last_book_args = (tuple(symbols), now, limit)
        if self.book is None:
            return {}
        return {symbol: self.book for symbol in symbols if symbol in self.frames}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        self.last_book_args = (tuple(symbols), now, limit)
        if self.book is None:
            return {}
        return {symbol: self.book for symbol in symbols if symbol in self.frames}


class DepthGateway(FakeStrategyGateway):
    """Two symbols; each depth value is a book or an exception to raise."""

    def __init__(self, books, frames):
        super().__init__()
        self.markets = {symbol: _market(symbol) for symbol in books}
        self.frames = dict(frames)
        self.books = dict(books)
        self.depth_calls: list[tuple[str, int]] = []

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        self.last_frame_args = (timeframe, limit, now)
        return {symbol: self.frames[symbol] for symbol in symbols if symbol in self.frames}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        self.last_book_args = (tuple(symbols), now, limit)
        symbol = list(symbols)[0]
        self.depth_calls.append((symbol, limit))
        value = self.books.get(symbol)
        if isinstance(value, Exception):
            raise value
        if value is None:
            return {}
        return {symbol: value}


def _top(symbol: str = "BTC/JPY", *, bid: str, ask: str) -> TopOfBook:
    return TopOfBook(symbol, D(bid), D(ask), NOW, bid_amount=D("1000000"),
                     ask_amount=D("1000000"))


class TestPaperWorkerFills(unittest.TestCase):
    def _skip_codes(self, g) -> list[str]:
        status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
        return list(status["skipped_reason_codes"])


    def test_worker_cycle_rederives_backtest_warning_into_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            trading_dir = g.state_dir / "trading"
            trading_dir.mkdir(parents=True, exist_ok=True)
            rows = [
                {"scope": "common", "decision": "timeout", "executed_at": NOW},
                {"scope": "common", "decision": "unavailable", "executed_at": NOW - 86400},
            ]
            (trading_dir / "paper_backtest_results.json").write_text(
                json.dumps({"schema_version": 1, "entries": rows}), encoding="utf-8"
            )
            run_worker_cycle(
                g, gateway=FakeStrategyGateway(), cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            status = json.loads((trading_dir / "status.json").read_text(encoding="utf-8"))
            warning = status["worker_summary"].get("backtest_warning")
            self.assertIsNotNone(warning)
            self.assertEqual(
                warning["unavailable_or_timeout"]["kind"],
                "backtest_unavailable_or_timeout",
            )

    def test_book_fetch_uses_twenty_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            gateway = FakeStrategyGateway()
            run_worker_cycle(g, gateway=gateway, cycle_index=1, now=NOW,
                             observation_now_fn=lambda: NOW)
            self.assertEqual(gateway.last_book_args[2], 20)

    def test_depth_beyond_the_top_level_fills_at_the_multi_level_vwap(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            book = DepthBook(
                "BTC/JPY",
                bids=(_level("102.9", 100),),
                asks=(_level("103", 1), _level("103.5", 100)),
                as_of=NOW,
            )
            gateway = DepthGateway(
                {"BTC/JPY": book},
                {"BTC/JPY": _frame("BTC/JPY", momentum=True)},
            )
            result = run_worker_cycle(
                g, gateway=gateway, cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 1)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                [fill] = ledger.recent_fills(limit=10)
                expected_vwap = (D("103") * 1 + D("103.5") * 13) / D("14")
                self.assertEqual(fill.amount, D("14"))
                self.assertEqual(fill.price, expected_vwap * D("1.0012"))
                assert fill.cost_context is not None
                self.assertEqual(fill.cost_context["top_ask"], "103")
                self.assertEqual(fill.cost_context["reference_close"], "104")
            finally:
                ledger.close()
            # The real gateway raises for the whole batch on one bad book; the
            # worker must call it per symbol so this limit applies to one book.
            self.assertEqual(gateway.depth_calls, [("BTC/JPY", 20)])

    def test_one_failed_depth_book_does_not_erase_another_symbols_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            trading_dir = g.state_dir / "trading"
            trading_dir.mkdir(parents=True, exist_ok=True)
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                seeded = AllocationDecision(
                    opportunity_id="seed-eth", strategy_id="momentum-v1",
                    symbol="ETH/JPY", side="buy", quote="JPY", amount=D("1"),
                    price=D("100"), quote_notional=D("100"),
                    reference_notional=D("100"), reason_code="momentum_breakout",
                )
                PaperBroker(
                    ledger,
                    books={"ETH/JPY": TopOfBook(
                        "ETH/JPY", D("100"), D("100"), NOW - 1000,
                        bid_amount=D("1"), ask_amount=D("1"))},
                    taker_fee_rate="0",
                ).fill(seeded, timestamp=NOW - 1000)
            finally:
                ledger.close()
            timestamps = tuple(NOW - (23 - i) * 300 for i in range(24))
            eth_frame = MarketFrame(
                "ETH/JPY", 300, timestamps,
                tuple([D("100")] * 23 + [D("200")]),
                tuple(D("1") for _ in range(24)),
            )
            gateway = DepthGateway(
                {
                    "BTC/JPY": RuntimeError("bad depth for one symbol"),
                    "ETH/JPY": DepthBook(
                        "ETH/JPY",
                        bids=(_level("199", 1000),),
                        asks=(_level("200", 1000),),
                        as_of=NOW,
                    ),
                },
                {
                    "BTC/JPY": _frame("BTC/JPY", momentum=True),
                    "ETH/JPY": eth_frame,
                },
            )
            gateway.max_workers = 4
            result = run_worker_cycle(
                g, gateway=gateway, cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 1)
            self.assertIn("book_unavailable", self._skip_codes(g))
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                fills = [fill for fill in ledger.recent_fills(limit=10)
                         if fill.filled_at >= NOW]
                self.assertEqual([(fill.side, fill.symbol) for fill in fills],
                                 [("sell", "ETH/JPY")])
            finally:
                ledger.close()
            self.assertEqual(sorted(symbol for symbol, _ in gateway.depth_calls),
                             ["BTC/JPY", "ETH/JPY"])

    def test_illiquid_buy_is_dropped_before_allocation_so_a_liquid_one_can_buy(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)
            trading_dir = g.state_dir / "trading"
            trading_dir.mkdir(parents=True, exist_ok=True)
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                seeded = AllocationDecision(
                    opportunity_id="seed-hold", strategy_id="momentum-v1",
                    symbol="HOLD/JPY", side="buy", quote="JPY", amount=D("98.9"),
                    price=D("100"), quote_notional=D("9890"),
                    reference_notional=D("9890"), reason_code="momentum_breakout",
                )
                PaperBroker(
                    ledger,
                    books={"HOLD/JPY": TopOfBook(
                        "HOLD/JPY", D("100"), D("100"), NOW - 300,
                        bid_amount=D("98.9"), ask_amount=D("98.9"))},
                    taker_fee_rate="0",
                ).fill(seeded, timestamp=NOW - 300)
            finally:
                ledger.close()

            # Only 110 JPY of the 10,000 capital is still deployable.  The
            # illiquid candidate scores/sorts above LIQ/JPY and would consume it.
            books = {
                symbol: DepthBook(
                    symbol,
                    (_level("103.8", 1000),),
                    (_level("104", 1000),),
                    NOW,
                )
                for symbol in ("ILLIQ/JPY", "LIQ/JPY")
            }
            # HOLD's flat close is 100; keep its book consistent so the new
            # book-aware exit scan does not invent a profitable exit from the
            # entry fixture's 104-JPY book.
            books["HOLD/JPY"] = DepthBook(
                "HOLD/JPY", (_level("99.8", 1000),), (_level("100", 1000),), NOW,
            )
            gateway = DepthGateway(
                books,
                {
                    "HOLD/JPY": _frame("HOLD/JPY"),
                    "ILLIQ/JPY": _frame("ILLIQ/JPY", momentum=True, volume="0"),
                    "LIQ/JPY": _frame("LIQ/JPY", momentum=True),
                },
            )
            result = run_worker_cycle(
                g, gateway=gateway, cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 1)
            self.assertIn("illiquid", self._skip_codes(g))
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                fills = [fill for fill in ledger.recent_fills(limit=10)
                         if fill.filled_at >= NOW]
                self.assertEqual([(fill.side, fill.symbol) for fill in fills],
                                 [("buy", "LIQ/JPY")])
            finally:
                ledger.close()
            self.assertNotIn("ILLIQ/JPY", [symbol for symbol, _ in gateway.depth_calls])
            self.assertIn("LIQ/JPY", [symbol for symbol, _ in gateway.depth_calls])

    def test_missing_book_skips_the_buy_instead_of_falling_back_to_the_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            result = run_worker_cycle(
                g, gateway=OneSymbolGateway(book=None), cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 0)
            self.assertIn("book_unavailable", self._skip_codes(g))

    def test_wide_spread_blocks_the_buy(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            result = run_worker_cycle(
                g, gateway=OneSymbolGateway(book=_top(bid="100", ask="100.5")),
                cycle_index=1, now=NOW, observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 0)
            self.assertIn("spread_too_wide", self._skip_codes(g))

    def test_illiquid_frame_blocks_the_buy(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            frame = _frame("BTC/JPY", momentum=True, volume="0")
            result = run_worker_cycle(
                g, gateway=OneSymbolGateway(book=_top(bid="104", ask="104.2"), frame=frame),
                cycle_index=1, now=NOW, observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 0)
            self.assertIn("illiquid", self._skip_codes(g))

    def test_sells_are_not_gated_by_spread_or_activity(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            trading_dir = g.state_dir / "trading"
            trading_dir.mkdir(parents=True, exist_ok=True)
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                seeded = AllocationDecision(
                    opportunity_id="seed-buy", strategy_id="momentum-v1",
                    symbol="BTC/JPY", side="buy", quote="JPY", amount=D("1"),
                    price=D("100"), quote_notional=D("100"),
                    reference_notional=D("100"), reason_code="momentum_breakout",
                )
                PaperBroker(
                    ledger, books={"BTC/JPY": _top(bid="100", ask="100")},
                    taker_fee_rate="0",
                ).fill(seeded, timestamp=NOW - 1000)
            finally:
                ledger.close()
            timestamps = tuple(NOW - (23 - i) * 300 for i in range(24))
            exit_frame = MarketFrame(
                "BTC/JPY", 300, timestamps,
                tuple([D("100")] * 23 + [D("200")]),
                tuple(D("0") for _ in range(24)),
            )
            # 50% spread and zero-volume bars would block any new buy.
            result = run_worker_cycle(
                g,
                gateway=OneSymbolGateway(
                    book=_top(bid="150", ask="250"), frame=exit_frame),
                cycle_index=1, now=NOW, observation_now_fn=lambda: NOW,
            )
            self.assertGreaterEqual(result.new_fill_count, 1)
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                self.assertNotIn("BTC/JPY", ledger.positions())
                sell = next(fill for fill in ledger.recent_fills(limit=10)
                            if fill.side == "sell")
                self.assertLess(sell.price, D("150"))
            finally:
                ledger.close()
            self.assertNotIn("spread_too_wide", self._skip_codes(g))

    def test_a_recovered_sell_book_closes_the_position_in_the_same_cycle(self):
        class FlakyBookGateway(OneSymbolGateway):
            def __init__(self, *, book, frame):
                super().__init__(book=book, frame=frame)
                self.depth_attempts = 0

            def fetch_depth_books(self, symbols, *, now, limit=20):
                self.depth_attempts += 1
                if self.depth_attempts == 1:
                    raise RuntimeError("transient depth failure")
                return super().fetch_depth_books(symbols, now=now, limit=limit)

        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            trading_dir = g.state_dir / "trading"
            trading_dir.mkdir(parents=True, exist_ok=True)
            ledger = PaperLedger(trading_dir / "paper.sqlite3")
            try:
                seeded = AllocationDecision(
                    opportunity_id="seed-buy", strategy_id="momentum-v1",
                    symbol="BTC/JPY", side="buy", quote="JPY", amount=D("1"),
                    price=D("100"), quote_notional=D("100"),
                    reference_notional=D("100"), reason_code="momentum_breakout",
                )
                PaperBroker(
                    ledger, books={"BTC/JPY": _top(bid="100", ask="100.1")},
                    taker_fee_rate="0",
                ).fill(seeded, timestamp=NOW - 1000)
            finally:
                ledger.close()
            timestamps = tuple(NOW - (23 - i) * 300 for i in range(24))
            exit_frame = MarketFrame(
                "BTC/JPY", 300, timestamps,
                tuple([D("100")] * 23 + [D("200")]),
                tuple(D("1") for _ in range(24)),
            )
            gateway = FlakyBookGateway(
                book=_top(bid="199.5", ask="200"), frame=exit_frame)
            result = run_worker_cycle(
                g, gateway=gateway, cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertGreaterEqual(result.new_fill_count, 1)
            self.assertEqual(gateway.depth_attempts, 2)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                self.assertNotIn("BTC/JPY", ledger.positions())
            finally:
                ledger.close()

    def test_book_price_over_the_cap_reduces_the_amount(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)
            result = run_worker_cycle(
                g, gateway=OneSymbolGateway(book=_top(bid="200", ask="200")),
                cycle_index=1, now=NOW, observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 1)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                [fill] = ledger.recent_fills(limit=10)
                # 15% of 10000 = 1500; 1500 // 200 = 7 (amount_step 1).
                self.assertEqual(fill.amount, D("7"))
                self.assertLessEqual(fill.reference_notional, D("1500"))
            finally:
                ledger.close()

    def test_book_price_below_the_market_minimum_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=1000)
            result = run_worker_cycle(
                g, gateway=OneSymbolGateway(book=_top(bid="400", ask="400")),
                cycle_index=1, now=NOW, observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 0)
            self.assertIn("below_min_amount", self._skip_codes(g))

    def test_depth_insufficient_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            shallow = TopOfBook(
                "BTC/JPY", D("104"), D("104.2"), NOW,
                bid_amount=D("1"), ask_amount=D("0.1"),
            )
            result = run_worker_cycle(
                g, gateway=OneSymbolGateway(book=shallow), cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.new_fill_count, 0)
            self.assertIn("depth_insufficient", self._skip_codes(g))


class TestPaperWorkerCycle(unittest.TestCase):
    def test_cycle_retries_a_transient_fetch_failure_and_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)
            gateway = FlakyStrategyGateway()
            result = run_worker_cycle(
                g,
                gateway=gateway,
                cycle_index=1,
                now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.frame_error_count, 0)
            self.assertNotIn("frame_fetch_error", result.error_codes)
            self.assertEqual(gateway.fetch_counts.get("BAD/JPY"), 2)
            status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["market_freshness"]["BAD/JPY"]["quality"], "fresh")

    def test_cycle_counts_a_symbol_that_keeps_failing_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)
            result = run_worker_cycle(
                g,
                gateway=FakeStrategyGateway(one_bad_symbol=True),
                cycle_index=1,
                now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.frame_error_count, 1)
            self.assertIn("frame_fetch_error", result.error_codes)

    def test_cycle_counts_unretried_failure_when_budget_exhausted(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)
            gateway = FlakyStrategyGateway()
            calls = {"n": 0}

            def monotonic_fn():
                calls["n"] += 1
                # First call sets the deadline; subsequent main-loop calls stay
                # under budget; the retry-phase call exhausts it.
                if calls["n"] <= 5:
                    return 0.0
                return 10_000.0

            result = run_worker_cycle(
                g,
                gateway=gateway,
                cycle_index=1,
                now=NOW,
                observation_now_fn=lambda: NOW,
                monotonic_fn=monotonic_fn,
            )
            self.assertEqual(result.frame_error_count, 1)
            self.assertIn("frame_fetch_error", result.error_codes)
            status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["market_freshness"]["BAD/JPY"]["reason_code"], "fetch_error")

    def test_parallel_frame_fetch_isolates_bad_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)

            class ParallelGateway(FakeStrategyGateway):
                max_workers = 4

                def __init__(self):
                    super().__init__(one_bad_symbol=True)
                    self.lock = threading.Lock()
                    self.active = 0
                    self.max_active = 0

                def fetch_market_frames(self, symbols, *, timeframe, limit, now):
                    with self.lock:
                        self.active += 1
                        self.max_active = max(self.max_active, self.active)
                    try:
                        time.sleep(0.01)
                        return super().fetch_market_frames(
                            symbols, timeframe=timeframe, limit=limit, now=now)
                    finally:
                        with self.lock:
                            self.active -= 1

            gateway = ParallelGateway()
            result = run_worker_cycle(
                g,
                gateway=gateway,
                cycle_index=1,
                now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertGreater(gateway.max_active, 1)
            self.assertEqual(result.frame_error_count, 1)
            self.assertIn("frame_fetch_error", result.error_codes)
            self.assertIn("BTC/JPY", json.loads(
                (g.state_dir / "trading" / "status.json").read_text(encoding="utf-8")
            )["market_freshness"])

    def test_cycle_isolates_bad_frame_and_reuses_thirty_percent_allocator(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp), capital=10000)
            result = run_worker_cycle(
                g,
                gateway=FakeStrategyGateway(one_bad_symbol=True),
                cycle_index=1,
                now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertEqual(result.frame_error_count, 1)
            self.assertGreaterEqual(result.new_fill_count, 1)
            self.assertIn("frame_fetch_error", result.error_codes)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                self.assertLessEqual(ledger.deployed_reference(), D("3000"))
                self.assertGreater(ledger.deployed_reference(), D("0"))
            finally:
                ledger.close()
            status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["worker_state"], "paper_worker_degraded")
            self.assertEqual(status["worker_summary"]["frame_error_count"], 1)
            self.assertEqual(status["signal_summary"]["candidate_symbols"], ["BTC/JPY"])
            self.assertEqual(status["signal_summary"]["selected_symbols"], ["BTC/JPY"])
            self.assertNotIn("ETH/JPY", status["signal_summary"]["candidate_symbols"])
            self.assertNotIn("SOL/JPY", status["signal_summary"]["candidate_symbols"])
            performance = status["performance_summary"]
            self.assertEqual(performance["as_of"], NOW)
            self.assertTrue(performance["complete"])
            self.assertGreaterEqual(performance["position_count"], 1)
            self.assertEqual(performance["position_count"], performance["valued_positions"])
            self.assertIsNotNone(performance["equity_jpy"])
            self.assertIsNotNone(performance["cumulative_pnl_jpy"])
            self.assertNotIn("theoretical_benchmark", performance)
            self.assertNotIn("positions", performance)
            self.assertNotIn("public history unavailable", json.dumps(status))

    def test_new_fill_pnl_mark_is_not_older_than_fill_for_notification(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            trading_dir = g.state_dir / "trading"
            result = run_worker_cycle(
                g, gateway=FakeStrategyGateway(), cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW + 2,
            )
            self.assertGreaterEqual(result.new_fill_count, 1)
            events = [
                json.loads(line)
                for line in (trading_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            fill = next(row for row in events if row["event_type"] == "paper_fill")
            status = json.loads((trading_dir / "status.json").read_text(encoding="utf-8"))
            self.assertTrue(status["performance_summary"]["complete"])
            self.assertGreaterEqual(status["performance_summary"]["as_of"], fill["occurred_at"])
            safe_status = _safe_status(g, now=NOW + 3)
            rendered = _render_event_with_local_facts(
                fill, mode="compact", status=safe_status,
                display_at=NOW + 3, trading_dir=trading_dir,
            )
            self.assertIn("含み ", rendered.overlay_event["title"])
            self.assertIn("累計 ", rendered.overlay_event["title"])
            self.assertNotIn("評価待ち", rendered.overlay_event["title"])
            self.assertNotIn("含み損益", rendered.overlay_event["body"])

    def test_replaying_same_frames_does_not_duplicate_fill_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            gateway = FakeStrategyGateway()
            first = run_worker_cycle(
                g, gateway=gateway, cycle_index=1, now=NOW, observation_now_fn=lambda: NOW
            )
            second = run_worker_cycle(
                g, gateway=gateway, cycle_index=2, now=NOW, observation_now_fn=lambda: NOW
            )
            self.assertGreaterEqual(first.new_fill_count, 1)
            self.assertEqual(second.new_fill_count, 0)
            rows = [
                json.loads(line)
                for line in (g.state_dir / "trading" / "events.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            fills = [row for row in rows if row["event_type"] == "paper_fill"]
            self.assertEqual(len(fills), 1)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                self.assertEqual(len(ledger.recent_fills(limit=20)), 1)
            finally:
                ledger.close()

    def test_cycle_uses_fixed_public_history_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            gateway = FakeStrategyGateway()
            run_worker_cycle(g, gateway=gateway, cycle_index=1, now=NOW, observation_now_fn=lambda: NOW)
            self.assertEqual(gateway.last_frame_args, ("5m", 25, NOW))
            cache = json.loads((g.state_dir / "trading" / "market_cache.json").read_text(encoding="utf-8"))
            history = cache["symbols"]["BTC/JPY"]["history"]
            self.assertEqual(len(history), 24)
            self.assertEqual(history[-1]["close"], "104")

    def test_cycle_uses_persisted_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            trading_dir = g.state_dir / "trading"
            gateway = FakeStrategyGateway()
            # Default policy: 100 -> 104 (400bps) exceeds the 300bps momentum gate.
            run_worker_cycle(g, gateway=gateway, cycle_index=1, now=NOW, observation_now_fn=lambda: NOW)
            default_status = json.loads((trading_dir / "status.json").read_text(encoding="utf-8"))
            self.assertIn(
                "momentum_breakout",
                default_status["signal_summary"]["candidate_reason_codes"],
            )

            # A persisted high threshold suppresses the same signal.
            save_strategy_policy(
                trading_dir, StrategyPolicy(momentum_threshold_bps=D("1000000"))
            )
            run_worker_cycle(g, gateway=gateway, cycle_index=2, now=NOW, observation_now_fn=lambda: NOW)
            tuned_status = json.loads((trading_dir / "status.json").read_text(encoding="utf-8"))
            self.assertNotIn(
                "momentum_breakout",
                tuned_status["signal_summary"]["candidate_reason_codes"],
            )


class TestPaperWorkerArbitrageAndLoop(unittest.TestCase):
    def test_triangle_cycle_records_settlements_and_events_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            gateway = FakeTriangleGateway()
            first = run_worker_cycle(
                g, gateway=gateway, cycle_index=1, now=NOW, observation_now_fn=lambda: NOW
            )
            second = run_worker_cycle(
                g, gateway=gateway, cycle_index=2, now=NOW, observation_now_fn=lambda: NOW
            )
            self.assertGreaterEqual(first.arbitrage_candidate_count, 1)
            self.assertGreaterEqual(first.new_settlement_count, 1)
            self.assertEqual(second.new_settlement_count, 0)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                saved = ledger.recent_multileg_settlements(limit=20)
                self.assertGreaterEqual(len(saved), 1)
            finally:
                ledger.close()
            events = [json.loads(line) for line in (g.state_dir / "trading" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len([e for e in events if e["event_type"] == "multileg_settlement"]), first.new_settlement_count)

    def test_arbitrage_freshness_uses_time_after_depth_fetch(self):
        class DelayedDepthGateway(FakeTriangleGateway):
            def fetch_depth_books(self, symbols, *, now, limit=20):
                books = super().fetch_depth_books(symbols, now=now, limit=limit)
                return {symbol: replace(book, as_of=NOW + 1.5) for symbol, book in books.items()}

        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            result = run_worker_cycle(
                g, gateway=DelayedDepthGateway(), cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW + 2,
            )
            self.assertGreaterEqual(result.arbitrage_candidate_count, 1)
            self.assertNotIn("arbitrage_data_error", result.error_codes)

    def test_arbitrage_fetch_failure_is_degraded_without_partial_settlement(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            result = run_worker_cycle(
                g, gateway=FakeTriangleGateway(fail_depth=True), cycle_index=1, now=NOW,
                observation_now_fn=lambda: NOW,
            )
            self.assertIn("arbitrage_data_error", result.error_codes)
            self.assertEqual(result.new_settlement_count, 0)
            ledger = PaperLedger(g.state_dir / "trading" / "paper.sqlite3")
            try:
                self.assertEqual(ledger.recent_multileg_settlements(limit=20), [])
            finally:
                ledger.close()

    def test_loop_catches_cycle_error_and_sleeps_without_exiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            sleep_calls = []
            class BrokenGateway:
                def discover_markets(self):
                    raise RuntimeError("boom-public")
            times = iter([NOW, NOW + 1, NOW + 60, NOW + 61])
            run_paper_worker(
                g, gateway_factory=BrokenGateway, sleep_fn=lambda seconds: sleep_calls.append(seconds),
                now_fn=lambda: next(times), max_cycles=2,
            )
            self.assertEqual(sleep_calls, [D("59")])
            status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["worker_state"], "paper_worker_degraded")
            self.assertIn("market_discovery_error", status["worker_summary"]["error_codes"])
            self.assertNotIn("boom-public", json.dumps(status))



    def test_notification_timestamp_is_sampled_after_market_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            g.trading.notifications_enabled = True
            observed = []
            result = type("Cycle", (), {"last_success_at": NOW})()
            times = iter([NOW, NOW + 30])
            with mock.patch("docich.trading.worker.run_worker_cycle", return_value=result), \
                 mock.patch("docich.trading.worker.deliver_pending_notifications", side_effect=lambda *a, **k: observed.append(k["now"])):
                run_paper_worker(
                    g, gateway_factory=lambda: object(), sleep_fn=lambda _seconds: None,
                    now_fn=lambda: next(times), max_cycles=1,
                )
            self.assertEqual(observed, [NOW + 30])

    def test_notification_failure_does_not_stop_market_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _global(Path(tmp))
            g.trading.notifications_enabled = True
            cycle_calls = []
            notification_calls = []
            result = type("Cycle", (), {"last_success_at": NOW})()
            times = iter([NOW, NOW + 1, NOW + 2, NOW + 60, NOW + 61])
            with mock.patch("docich.trading.worker.run_worker_cycle", side_effect=lambda *a, **k: cycle_calls.append(k["cycle_index"]) or result),                  mock.patch("docich.trading.worker.deliver_pending_notifications", side_effect=lambda *a, **k: notification_calls.append(1) or (_ for _ in ()).throw(RuntimeError("sink"))):
                run_paper_worker(
                    g, gateway_factory=lambda: object(), sleep_fn=lambda _seconds: None,
                    now_fn=lambda: next(times), max_cycles=2,
                )
            self.assertEqual(cycle_calls, [1, 2])
            self.assertEqual(len(notification_calls), 2)

if __name__ == "__main__":
    unittest.main()
