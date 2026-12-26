"""Consumer-side tests for published market-bridge envelopes."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "infra" / "market-bridge"))
sys.path.insert(0, str(ROOT / "src"))

from mbridge.common.contract import Envelope, Quote as WireQuote, Snapshot  # noqa: E402
from mbridge.common.publish import publish_atomic  # noqa: E402
from mbridge.common.subscriptions import validate_desired_subscriptions  # noqa: E402
from mbridge.linux.provider import MarketBridgeProvider  # noqa: E402

from docich.trading.markets.__main__ import Runtime  # noqa: E402
from docich.trading.markets.feeds import FeedUnavailable, read_quotes  # noqa: E402
from docich.trading.markets.lab import write_json  # noqa: E402
from docich.trading.markets.market_bridge import (  # noqa: E402
    PublishedEnvelopeReader,
    reader_for_runtime,
    subscriptions_path,
    wire_to_worker_symbol,
    worker_to_wire_symbol,
    write_desired_subscriptions,
)

JST = ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 9, 16, 9, 30, tzinfo=JST).timestamp()


def stock_quote(symbol="JP.7203", *, bid_size=10.0, ask_size=10.0, ts=NOW - 1):
    return WireQuote(symbol=symbol, bid=100.0, ask=100.1, bid_size=bid_size,
                     ask_size=ask_size, source_ts=ts, received_ts=NOW, sequence=1)


def publish_envelope(root: Path, market="stocks", *, status="ready", reason="ok",
                     quotes=(), host_epoch="host-1", source_epoch="kabu-win-01"):
    source_ts = NOW - 1 if status == "ready" else 0.0
    snap = Snapshot(
        market=market,
        source="kabu-station" if market == "stocks" else "oanda-mt5-demo",
        source_epoch=source_epoch,
        generation=1,
        sequence=1,
        upstream_sequence=1,
        status=status,
        reason=reason,
        market_state="open" if status == "ready" else "preopen",
        source_ts=source_ts,
        received_ts=NOW,
        quotes=tuple(quotes),
        candidates=(),
    )
    envelope = Envelope(schema_version=1, snapshot=snap, published_at=NOW,
                        lease_deadline=NOW + 5, host_epoch=host_epoch,
                        publisher=f"{market}-test", generation=1)
    name = f"market-{market}-envelope.json"
    publish_atomic(root, name, envelope)
    return root / name


def write_calendar(root: Path):
    write_json(root / "jpx-calendar.json", {
        "valid_from": "2026-09-01", "valid_through": "2026-09-30",
        "sessions": ["2026-09-16"],
    })


class PublishedEnvelopeReaderTests(unittest.TestCase):
    def test_ready_envelope_readiness_and_stock_symbol_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = publish_envelope(root, quotes=(stock_quote(),))
            reader = PublishedEnvelopeReader("stocks", path, clock=lambda: NOW, host_epoch="host-1")
            self.assertEqual(reader.readiness(), (True, "ok"))
            quotes, reason = reader.paper_quotes()
            self.assertEqual(reason, "ok")
            self.assertEqual([q.symbol for q in quotes], ["7203"])
            self.assertTrue(quotes[0].tradeable)
            self.assertEqual(quotes[0].source, "market-bridge")

    def test_warming_up_is_not_ready_but_keeps_distinct_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = publish_envelope(root, status="warming_up", reason="preopen_empty_ranking")
            reader = PublishedEnvelopeReader("stocks", path, clock=lambda: NOW, host_epoch="host-1")
            self.assertEqual(reader.readiness(), (False, "preopen_empty_ranking"))

    def test_host_epoch_mismatch_is_not_trusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = publish_envelope(root, quotes=(stock_quote(),), host_epoch="old-host")
            reader = PublishedEnvelopeReader("stocks", path, clock=lambda: NOW, host_epoch="host-1")
            self.assertEqual(reader.readiness(), (False, "stale_host_epoch"))

    def test_symbol_conversion_is_explicit_and_jpy_only_for_fx(self):
        self.assertEqual(wire_to_worker_symbol("JP.7203", "stocks"), "7203")
        self.assertEqual(worker_to_wire_symbol("7203", "stocks"), "JP.7203")
        self.assertEqual(wire_to_worker_symbol("USDJPY", "fx"), "USD_JPY")
        self.assertEqual(worker_to_wire_symbol("USD_JPY", "fx"), "USDJPY")
        self.assertIsNone(wire_to_worker_symbol("EURUSD", "fx"))
        self.assertIsNone(worker_to_wire_symbol("EUR_USD", "fx"))

    def test_market_bridge_quote_feed_converts_only_configured_symbols(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_calendar(root)
            publish_envelope(root, quotes=(stock_quote("JP.7203"), stock_quote("JP.9984")))
            config = {"feed": "market-bridge", "symbols": ["7203"], "calendar_file": "jpx-calendar.json"}
            with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                quotes = read_quotes(config, "stocks", root, NOW)
            self.assertEqual([q.symbol for q in quotes], ["7203"])
            self.assertEqual(quotes[0].bid, "100.0")

    def test_market_bridge_quote_feed_keeps_valid_quotes_when_a_symbol_is_missing(self):
        # docich#7602: 1銘柄の欠損で tick 全体を破棄すると健全な保有銘柄の exit が
        # 阻害される。有効 quote は返し、欠損銘柄は process 側で quote 不在の
        # fail-closed 据え置きにする。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_calendar(root)
            publish_envelope(root, quotes=(stock_quote("JP.7203"),))
            config = {"feed": "market-bridge", "symbols": ["7203", "9984"],
                      "calendar_file": "jpx-calendar.json"}
            with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                quotes = read_quotes(config, "stocks", root, NOW)
            self.assertEqual([q.symbol for q in quotes], ["7203"])

    def test_market_bridge_quote_feed_returns_empty_when_all_symbols_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_calendar(root)
            publish_envelope(root, quotes=(stock_quote("JP.7203"),))
            config = {"feed": "market-bridge", "symbols": ["9984"],
                      "calendar_file": "jpx-calendar.json"}
            with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                quotes = read_quotes(config, "stocks", root, NOW)
            self.assertEqual(quotes, [])

    def test_market_bridge_quote_feed_fails_closed_when_unready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_calendar(root)
            publish_envelope(root, status="warming_up", reason="preopen_empty_ranking")
            config = {"feed": "market-bridge", "symbols": ["7203"], "calendar_file": "jpx-calendar.json"}
            with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                with self.assertRaises(FeedUnavailable):
                    read_quotes(config, "stocks", root, NOW)

    def test_fx_non_jpy_cross_is_dropped_not_converted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            usd = WireQuote("USDJPY", 150.0, 150.01, 1, 1, NOW - 1, NOW, 1)
            eur_usd = WireQuote("EURUSD", 1.1, 1.1001, 1, 1, NOW - 1, NOW, 1)
            path = publish_envelope(root, "fx", quotes=(usd, eur_usd), source_epoch="mt5-win-01")
            reader = PublishedEnvelopeReader("fx", path, clock=lambda: NOW, host_epoch="host-1")
            quotes, reason = reader.paper_quotes()
            self.assertEqual(reason, "ok")
            self.assertEqual([q.symbol for q in quotes], ["USD_JPY"])

    def test_fx_sizeless_mt5_quote_uses_nominal_paper_liquidity(self):
        # MT5 ticks carry no top-of-book depth, so the wire honestly reports
        # zero sizes.  At the paper boundary, FX quotes receive the documented
        # fill-model liquidity instead of becoming permanently untradeable.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sizeless = WireQuote("USDJPY", 150.0, 150.01, 0.0, 0.0, NOW - 1, NOW, 1)
            path = publish_envelope(root, "fx", quotes=(sizeless,), source_epoch="mt5-win-01")
            reader = PublishedEnvelopeReader("fx", path, clock=lambda: NOW, host_epoch="host-1")
            quotes, reason = reader.paper_quotes()
            self.assertEqual(reason, "ok")
            self.assertTrue(quotes[0].tradeable)
            self.assertEqual(float(quotes[0].bid_size), 1_000_000.0)
            self.assertEqual(float(quotes[0].ask_size), 1_000_000.0)

    def test_fx_reported_sizes_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sized = WireQuote("USDJPY", 150.0, 150.01, 500.0, 700.0, NOW - 1, NOW, 1)
            path = publish_envelope(root, "fx", quotes=(sized,), source_epoch="mt5-win-01")
            reader = PublishedEnvelopeReader("fx", path, clock=lambda: NOW, host_epoch="host-1")
            quotes, reason = reader.paper_quotes()
            self.assertEqual(reason, "ok")
            self.assertEqual((float(quotes[0].bid_size), float(quotes[0].ask_size)), (500.0, 700.0))

    def test_empty_board_size_does_not_become_tradeable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = publish_envelope(root, quotes=(stock_quote(bid_size=0.0),))
            reader = PublishedEnvelopeReader("stocks", path, clock=lambda: NOW, host_epoch="host-1")
            quotes, reason = reader.paper_quotes()
            self.assertEqual(reason, "ok")
            self.assertFalse(quotes[0].tradeable)


    def test_duplicate_envelope_symbols_are_rejected_before_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = publish_envelope(root, quotes=(stock_quote("JP.7203"), stock_quote("JP.7203")))
            reader = PublishedEnvelopeReader("stocks", path, clock=lambda: NOW, host_epoch="host-1")
            self.assertEqual(reader.readiness(), (False, "invalid_quote"))


class SubscriptionContractTests(unittest.TestCase):
    def test_desired_subscription_file_uses_wire_symbols_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "market-stocks-subscriptions.json"
            body = write_desired_subscriptions(path, "stocks", ["7203", "9984", "7203"], updated_at=NOW)
            self.assertEqual(body["symbols"], ["JP.7203", "JP.9984"])
            symbols, reason = validate_desired_subscriptions(
                json.loads(path.read_text()), expected_market="stocks", now=NOW)
            self.assertEqual((symbols, reason), (("JP.7203", "JP.9984"), "ok"))

    def test_invalid_worker_symbol_fails_closed_before_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "subscriptions.json"
            with self.assertRaises(ValueError):
                write_desired_subscriptions(path, "stocks", ["BAD!"], updated_at=NOW)
            self.assertFalse(path.exists())

    def test_provider_syncs_valid_desired_state_once(self):
        class Client:
            def __init__(self):
                self.puts = []

            def put(self, path, body):
                self.puts.append((path, body))
                return {"status": "ok"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "market-stocks-subscriptions.json"
            write_json(path, {"schema_version": 1, "market": "stocks", "updated_at": NOW,
                              "lease_deadline": NOW + 15, "symbols": ["JP.7203"]})
            client = Client()
            provider = MarketBridgeProvider(
                market="stocks", client=client, source_epoch="kabu-win-01", state_dir=root,
                publisher="stocks-test", host_epoch="host-1", subscriptions_path=path,
                clock=lambda: NOW, monotonic=lambda: 100.0)
            self.assertEqual(provider.sync_subscriptions(), (True, "ok"))
            self.assertEqual(provider.sync_subscriptions(), (True, "ok"))
            self.assertEqual(client.puts, [("/v1/subscriptions", {"symbols": ["JP.7203"]})])
            self.assertEqual(provider.diagnostics()["subscriptions"],
                             {"status": "ok", "symbol_count": 1, "max_symbols": 50,
                              "additive_only": True, "process_local": True,
                              "unique_transmitted_count": 1, "budget_saturated": False})

    def test_provider_does_not_transmit_empty_additive_only_plan(self):
        class Client:
            def __init__(self):
                self.puts = []

            def put(self, path, body):
                self.puts.append((path, body))
                return {"status": "ok"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "market-stocks-subscriptions.json"
            write_json(path, {"schema_version": 1, "market": "stocks", "updated_at": NOW,
                              "lease_deadline": NOW + 15, "symbols": []})
            client = Client()
            provider = MarketBridgeProvider(
                market="stocks", client=client, source_epoch="kabu-win-01", state_dir=root,
                publisher="stocks-test", host_epoch="host-1", subscriptions_path=path,
                clock=lambda: NOW, monotonic=lambda: 100.0)
            self.assertEqual(provider.sync_subscriptions(), (True, "ok"))
            self.assertEqual(client.puts, [])

    def test_provider_never_forwards_invalid_or_stale_desired_state(self):
        class Client:
            def __init__(self):
                self.puts = []

            def put(self, path, body):
                self.puts.append((path, body))
                return {"status": "ok"}

        cases = [
            ({"schema_version": 1, "market": "stocks", "updated_at": NOW - 30,
              "lease_deadline": NOW - 15, "symbols": ["JP.7203"]}, "lease_expired"),
            ({"schema_version": 1, "market": "stocks", "updated_at": NOW,
              "lease_deadline": NOW + 15, "symbols": ["BAD"]}, "wrong_symbol"),
        ]
        for payload, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / "market-stocks-subscriptions.json"
                write_json(path, payload)
                client = Client()
                provider = MarketBridgeProvider(
                    market="stocks", client=client, source_epoch="kabu-win-01", state_dir=root,
                    publisher="stocks-test", host_epoch="host-1", subscriptions_path=path,
                    clock=lambda: NOW, monotonic=lambda: 100.0)
                self.assertEqual(provider.sync_subscriptions(), (False, expected))
                self.assertEqual(client.puts, [])


class RuntimeConsumerWiringTests(unittest.TestCase):
    def test_runtime_writes_desired_subscriptions_before_reading_bridge_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ROOT / "config" / "market-paper.toml"
            text = source.read_text()
            text = text.replace("[stocks]\nenabled = false", "[stocks]\nenabled = true", 1)
            text = text.replace('feed = "file"', 'feed = "market-bridge"', 1)
            text = text.replace("symbols = []", 'symbols = ["7203"]', 1)
            settings = root / "market.toml"
            settings.write_text(text)
            profile = root / "docich.toml"
            profile.write_text("[paper_corner]\nimprove_agents = ''\n")
            g = SimpleNamespace(state_dir=root / "run", config_path=profile)
            runtime = Runtime(g, "stocks", settings)
            self.addCleanup(runtime.book.close)
            data_root = g.state_dir / "market-data"
            data_root.mkdir(parents=True, exist_ok=True)
            write_calendar(data_root)

            result = runtime.tick(clock=lambda: NOW)
            self.assertEqual(result["status"], "price_feed_unavailable")
            written = json.loads(subscriptions_path(data_root, "stocks").read_text())
            symbols, reason = validate_desired_subscriptions(
                written, expected_market="stocks", now=NOW)
            self.assertEqual((symbols, reason), (("JP.7203",), "ok"))

    def test_corner_reader_is_only_built_for_market_bridge_feed(self):
        runtime = SimpleNamespace(market="stocks", data_root=Path("/tmp"),
                                  config={"feed": "market-bridge"})
        self.assertIsInstance(reader_for_runtime(runtime), PublishedEnvelopeReader)
        runtime.config["feed"] = "file"
        self.assertIsNone(reader_for_runtime(runtime))


if __name__ == "__main__":
    unittest.main()
