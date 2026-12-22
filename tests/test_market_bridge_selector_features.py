from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "infra" / "market-bridge"))
sys.path.insert(0, str(ROOT / "src"))

from mbridge.common.contract import (  # noqa: E402
    Candidate as WireCandidate,
    Envelope,
    Quote as WireQuote,
    Snapshot,
    decode_candidate,
    encode_candidate,
    validate_snapshot,
)
from mbridge.common.publish import publish_atomic  # noqa: E402
from mbridge.linux.provider import MarketBridgeProvider  # noqa: E402
from mbridge.windows.adapters import KabuAdapter  # noqa: E402

from docich.trading.markets.__main__ import Runtime  # noqa: E402
from docich.trading.markets.lab import write_json  # noqa: E402
from docich.trading.markets.selector import Candidate as SelectorCandidate  # noqa: E402
from docich.trading.markets.selector import SelectorPolicy, candidate_score  # noqa: E402
from docich.trading.markets.selector_features import (  # noqa: E402
    DIAGNOSTICS_NAME,
    STATE_NAME,
    MarketBridgeFeatureBuilder,
)

JST = ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 9, 16, 9, 30, tzinfo=JST).timestamp()
START = NOW - 60


def wire_candidate(ts, price=100.0, volume=100.0, turnover=10000.0, symbol="7203", rank=1):
    return WireCandidate(
        symbol=f"JP.{symbol}",
        rank=rank,
        score=1.0,
        source_ts=ts,
        price=price,
        cumulative_volume=volume,
        cumulative_turnover=turnover,
        received_ts=ts + 0.1,
    )


def wire_quote(ts, price=100.0, symbol="7203"):
    return WireQuote(
        symbol=f"JP.{symbol}",
        bid=price - 0.05,
        ask=price + 0.05,
        bid_size=10.0,
        ask_size=10.0,
        source_ts=ts,
        received_ts=ts + 0.1,
        sequence=1,
    )


def make_snapshot(sequence, ts, candidates, *, quotes=(), generation=1, source_epoch="epoch-1"):
    return Snapshot(
        market="stocks",
        source="kabu-station",
        source_epoch=source_epoch,
        generation=generation,
        sequence=sequence,
        upstream_sequence=sequence,
        status="ready",
        reason="ok",
        market_state="open",
        source_ts=ts,
        received_ts=ts + 0.1,
        quotes=tuple(quotes),
        candidates=tuple(candidates),
    )


def build_history(builder, policy, *, start=START, end=NOW, start_sequence=1,
                  skip=(), include_quote=False, tracked=False, generation=1,
                  turnover_multiplier=1.0, publisher=""):
    sequence = start_sequence - 1
    result = ([], {})
    volume = 0.0
    turnover = 0.0
    skip = set(skip)
    for integer_ts in range(int(start), int(end) + 1, 5):
        ts = float(integer_ts)
        step_volume = 100.0 if ts <= start + 30.0 else 300.0
        volume += step_volume
        turnover += step_volume * 100.0 * turnover_multiplier
        price = 100.0 + (ts - start) * 0.1
        rows = () if ts in skip else (wire_candidate(ts, price, volume, turnover),)
        quotes = (wire_quote(ts, price),) if include_quote and rows else ()
        sequence += 1
        snapshot = make_snapshot(sequence, ts, rows, quotes=quotes, generation=generation)
        result = builder.build(
            snapshot,
            ts + 1.0,
            policy,
            ("7203",) if tracked else (),
            publisher=publisher,
        )
    return result, sequence + 1


def selector_policy():
    return SelectorPolicy(
        momentum_window_s=60,
        volume_window_s=60,
        warmup_s=0,
        candidate_age_s=15,
    )


class SelectorTriStateTests(unittest.TestCase):
    def candidate(self, *, spread_bps=None, tradeable=None):
        return SelectorCandidate(
            symbol="7203",
            ts=NOW - 1,
            price="100",
            turnover_jpy="20000000",
            momentum_bps="100",
            volume_accel="1.2",
            volatility_bps="200",
            spread_bps=spread_bps,
            tradeable=tradeable,
        )

    def test_unknown_spread_and_tradeable_are_scored_without_fabrication(self):
        policy = selector_policy()
        candidate = self.candidate()
        candidate.validate_feed(NOW, policy.candidate_age_s)
        candidate.validate(NOW, policy)
        self.assertGreater(candidate_score(candidate, policy), 0)

    def test_known_untradeable_candidate_is_rejected(self):
        candidate = self.candidate(spread_bps="5", tradeable=False)
        with self.assertRaisesRegex(ValueError, "not tradeable"):
            candidate.validate_feed(NOW, selector_policy().candidate_age_s)

    def test_known_wide_spread_is_filtered_but_unknown_spread_is_not(self):
        policy = selector_policy()
        wide = self.candidate(spread_bps=str(float(policy.max_spread_bps_for_selection) + 1), tradeable=True)
        with self.assertRaisesRegex(ValueError, "spread too wide"):
            wide.validate(NOW, policy)
        self.candidate().validate(NOW, policy)


class WireRawCandidateTests(unittest.TestCase):
    def validation_kwargs(self):
        return dict(
            expected_market="stocks",
            expected_source="kabu-station",
            source_epoch="epoch-1",
            generation=1,
            now=NOW,
            max_source_age_s=15.0,
            clock_skew_s=2.0,
        )

    def test_raw_ranking_metrics_roundtrip_and_validate(self):
        candidate = wire_candidate(NOW - 1)
        self.assertEqual(decode_candidate(encode_candidate(candidate)), candidate)
        snapshot = make_snapshot(1, NOW - 1, (candidate,))
        self.assertEqual(validate_snapshot(snapshot, **self.validation_kwargs()), (True, "ok"))

    def test_invalid_or_stale_raw_candidate_is_rejected(self):
        candidate = wire_candidate(NOW - 1)
        invalid_price = replace(candidate, price=-1.0)
        snapshot = make_snapshot(1, NOW - 1, (invalid_price,))
        self.assertEqual(validate_snapshot(snapshot, **self.validation_kwargs()), (False, "invalid_quote"))
        stale = replace(candidate, source_ts=NOW - 30)
        snapshot = make_snapshot(1, NOW - 1, (stale,))
        self.assertEqual(validate_snapshot(snapshot, **self.validation_kwargs()), (True, "ok"))
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            candidates, diagnostics = builder.build(snapshot, NOW, selector_policy())
            self.assertEqual(candidates, [])
            self.assertEqual(diagnostics["reason"], "stale_data")

    def test_future_ranking_timestamp_is_per_candidate_not_wire_wide_fatal(self):
        candidate = wire_candidate(NOW - 1)
        future = replace(candidate, source_ts=NOW + 10, received_ts=NOW)
        snapshot = make_snapshot(1, NOW - 1, (future,))
        self.assertEqual(validate_snapshot(snapshot, **self.validation_kwargs()), (True, "ok"))
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            candidates, diagnostics = builder.build(snapshot, NOW, selector_policy())
            self.assertEqual(candidates, [])
            self.assertEqual(diagnostics["reason"], "future_timestamp")

    def test_kabu_adapter_carries_raw_ranking_observations(self):
        class Client:
            def token_valid(self, now):
                return True

            def ranking(self, now):
                return [{
                    "symbol": "JP.7203",
                    "rank": 1,
                    "score": 1.0,
                    "source_ts": NOW - 1,
                    "price": 100.0,
                    "volume": 1000.0,
                    "turnover": 100000.0,
                }, {
                    "symbol": "JP.9984",
                    "rank": 2,
                    "score": 0.9,
                    "source_ts": NOW - 1,
                    "CurrentPrice": 200.0,
                    "TradingVolume": 2000.0,
                    "TradingValue": 400000.0,
                }]

            def quote(self, symbol, now):
                return {"bid": 100.0, "ask": 100.1, "bid_size": 10.0,
                        "ask_size": 10.0, "source_ts": NOW - 1}

        adapter = KabuAdapter(Client(), held_symbols=("JP.7203",), clock=lambda: NOW)
        reading = adapter.read(NOW)
        self.assertEqual(reading.status, "ready")
        candidate = reading.candidates[0]
        self.assertEqual((candidate.price, candidate.cumulative_volume, candidate.cumulative_turnover),
                         (100.0, 1000.0, 100000.0))
        self.assertEqual(candidate.received_ts, NOW)
        aliased = reading.candidates[1]
        self.assertEqual((aliased.price, aliased.cumulative_volume, aliased.cumulative_turnover),
                         (200.0, 2000.0, 400000.0))

    def test_scanner_candidate_cap_is_independent_of_registration_budget(self):
        class Client:
            def token_valid(self, now):
                return True

            def ranking(self, now):
                return [
                    {"symbol": f"JP.{1000 + index}", "rank": index + 1, "score": 1.0,
                     "source_ts": NOW - 1, "price": 100.0, "cumulative_volume": 100.0,
                     "cumulative_turnover": 10000.0}
                    for index in range(60)
                ]

            def quote(self, symbol, now):
                return {"bid": 100.0, "ask": 100.1, "bid_size": 10.0,
                        "ask_size": 10.0, "source_ts": NOW - 1}

        adapter = KabuAdapter(Client(), held_symbols=("JP.1000",), clock=lambda: NOW)
        reading = adapter.read(NOW)
        self.assertEqual(len(reading.quotes), 50)
        self.assertEqual(len(reading.candidates), 60)


class FeatureBuilderTests(unittest.TestCase):
    def test_incomplete_raw_metrics_fail_closed_without_fabrication(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            raw = WireCandidate("JP.7203", 1, 1.0, NOW - 1)
            snapshot = make_snapshot(1, NOW - 1, (raw,))
            candidates, diagnostics = builder.build(snapshot, NOW, selector_policy())
            self.assertEqual(candidates, [])
            self.assertEqual(diagnostics["status"], "unavailable")
            self.assertEqual(diagnostics["reason"], "invalid_schema")
            candidates, diagnostics = builder.build(snapshot, NOW, selector_policy())
            self.assertEqual(candidates, [])
            self.assertEqual(diagnostics["status"], "unavailable")
            self.assertEqual(diagnostics["reason"], "invalid_schema")

    def test_continuous_history_builds_bounded_features_with_unknown_execution_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            (candidates, diagnostics), _next = build_history(builder, selector_policy())
            self.assertEqual(len(candidates), 1)
            candidate = candidates[0]
            self.assertEqual(candidate.symbol, "7203")
            self.assertAlmostEqual(float(candidate.momentum_bps), 600.0, delta=1.0)
            self.assertAlmostEqual(float(candidate.volume_accel), 3.0, delta=0.01)
            self.assertAlmostEqual(float(candidate.volatility_bps), 582.5, delta=1.0)
            self.assertIsNone(candidate.spread_bps)
            self.assertIsNone(candidate.tradeable)
            self.assertEqual(diagnostics["status"], "ok")
            self.assertEqual(diagnostics["unknown_spread_count"], 1)
            self.assertEqual(diagnostics["unknown_tradeable_count"], 1)

    def test_max_policy_window_fits_inside_bounded_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            policy = SelectorPolicy(momentum_window_s=300, volume_window_s=300,
                                    warmup_s=0, candidate_age_s=15)
            (candidates, diagnostics), _next = build_history(
                builder, policy, start=NOW - 300, end=NOW)
            self.assertEqual(len(candidates), 1)
            self.assertEqual(diagnostics["status"], "ok")

    def test_state_cap_prefers_current_ranking_symbols(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builder = MarketBridgeFeatureBuilder(root)
            initial_symbols = [f"{index:04d}" for index in range(100)]
            initial = tuple(
                replace(wire_candidate(START), symbol=f"JP.{symbol}")
                for symbol in initial_symbols
            )
            builder.build(make_snapshot(1, START, initial), START + 1.0, selector_policy())
            rotated_symbols = initial_symbols[:99] + ["0100"]
            rotated = tuple(
                replace(wire_candidate(START + 5.0), symbol=f"JP.{symbol}")
                for symbol in rotated_symbols
            )
            builder.build(make_snapshot(2, START + 5.0, rotated), START + 6.0, selector_policy())
            state = json.loads((root / STATE_NAME).read_text())
            self.assertEqual(len(state["samples"]), 100)
            self.assertIn("0100", state["samples"])
            self.assertNotIn("0099", state["samples"])

    def test_observation_gap_prevents_short_window_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            missing = {START + 30.0, START + 35.0}
            (candidates, diagnostics), _next = build_history(builder, selector_policy(), skip=missing)
            self.assertEqual(candidates, [])
            self.assertEqual(diagnostics["status"], "warming_up")
            self.assertIn("observation_gap", diagnostics["feature_rejections"])

    def test_cumulative_regression_resets_only_that_symbol_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builder = MarketBridgeFeatureBuilder(root)
            (candidates, _diagnostics), next_sequence = build_history(builder, selector_policy())
            self.assertEqual(len(candidates), 1)
            ts = NOW + 5.0
            regressed = wire_candidate(ts, 107.0, 1.0, 100.0)
            snapshot = make_snapshot(next_sequence, ts, (regressed,))
            candidates, diagnostics = builder.build(snapshot, ts + 1.0, selector_policy())
            self.assertEqual(candidates, [])
            self.assertIn("insufficient_history", diagnostics["feature_rejections"])
            state = json.loads((root / STATE_NAME).read_text())
            self.assertEqual(len(state["samples"]["7203"]), 1)

    def test_generation_change_resets_feature_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            (candidates, _diagnostics), next_sequence = build_history(builder, selector_policy())
            self.assertEqual(len(candidates), 1)
            ts = NOW + 5.0
            raw = wire_candidate(ts, 107.0, 3000.0, 300000.0)
            snapshot = make_snapshot(next_sequence, ts, (raw,), generation=2, source_epoch="epoch-2")
            candidates, diagnostics = builder.build(snapshot, ts + 1.0, selector_policy())
            self.assertEqual(candidates, [])
            self.assertTrue(diagnostics["continuity"]["generation_reset"])

    def test_host_change_resets_feature_sequence_cursor(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            with patch("docich.trading.markets.selector_features.linux_host_epoch", return_value="host-1"):
                (candidates, _diagnostics), _next = build_history(builder, selector_policy())
                self.assertEqual(len(candidates), 1)
            ts = NOW + 5.0
            raw = wire_candidate(ts, 107.0, 3000.0, 300000.0)
            with patch("docich.trading.markets.selector_features.linux_host_epoch", return_value="host-2"):
                candidates, diagnostics = builder.build(make_snapshot(1, ts, (raw,)), ts + 1.0, selector_policy())
            self.assertEqual(candidates, [])
            self.assertNotEqual(diagnostics["reason"], "sequence_regressed")
            self.assertTrue(diagnostics["continuity"]["state_reset"])

    def test_publisher_change_resets_sequence_without_lockout(self):
        # docich#7602: publisher 交替は writer の全交替を意味し sequence は 1 に
        # 戻りうる。publisher を追跡せず sequence だけ引き継ぐと sequence_regressed
        # でロックアウトするため、publisher 変化時はフルリセットする。
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            with patch("docich.trading.markets.selector_features.linux_host_epoch", return_value="host-1"):
                (candidates, _diagnostics), _next = build_history(
                    builder, selector_policy(), publisher="stocks-test-v1")
                self.assertEqual(len(candidates), 1)
                ts = NOW + 5.0
                raw = wire_candidate(ts, 107.0, 3000.0, 300000.0)
                # publisher 変更後に sequence=1（低位）へ戻っても lockout しない
                candidates, diagnostics = builder.build(
                    make_snapshot(1, ts, (raw,)), ts + 1.0, selector_policy(),
                    publisher="stocks-test-v2")
                self.assertNotEqual(diagnostics.get("reason"), "sequence_regressed")
                self.assertTrue(diagnostics["continuity"]["state_reset"])
                # 同一 publisher での低位 sequence は従来どおり fail-closed
                ts2 = ts + 10.0
                raw2 = wire_candidate(ts2, 108.0, 3100.0, 310000.0)
                builder.build(
                    make_snapshot(5, ts2, (raw2,)), ts2 + 1.0, selector_policy(),
                    publisher="stocks-test-v2")
                ts3 = ts2 + 10.0
                raw3 = wire_candidate(ts3, 109.0, 3200.0, 320000.0)
                candidates, diagnostics = builder.build(
                    make_snapshot(2, ts3, (raw3,)), ts3 + 1.0, selector_policy(),
                    publisher="stocks-test-v2")
                self.assertEqual(candidates, [])
                self.assertEqual(diagnostics["reason"], "sequence_regressed")

    def test_publisherless_migration_state_resets_instead_of_locking_out(self):
        # docich#7714: publisher 追跡前の state は publisher="" のまま sequence
        # だけを持つ。新 publisher が sequence=1 で再開したとき、空 publisher を
        # 「未設定」として扱うとリセットが走らず sequence_regressed で拒否され
        # 続ける。空 publisher でも追跡状態があれば publisher 変化として扱う。
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            with patch("docich.trading.markets.selector_features.linux_host_epoch", return_value="host-1"):
                (candidates, _diagnostics), _next = build_history(
                    builder, selector_policy(), publisher="")
                self.assertEqual(len(candidates), 1)
                ts = NOW + 5.0
                raw = wire_candidate(ts, 107.0, 3000.0, 300000.0)
                candidates, diagnostics = builder.build(
                    make_snapshot(1, ts, (raw,)), ts + 1.0, selector_policy(),
                    publisher="stocks-test-v1")
                self.assertNotEqual(diagnostics.get("reason"), "sequence_regressed")
                self.assertTrue(diagnostics["continuity"]["state_reset"])
                # 以後は新 publisher の sequence をそのまま受け入れる
                ts2 = ts + 10.0
                raw2 = wire_candidate(ts2, 108.0, 3100.0, 310000.0)
                candidates, diagnostics = builder.build(
                    make_snapshot(2, ts2, (raw2,)), ts2 + 1.0, selector_policy(),
                    publisher="stocks-test-v1")
                self.assertNotEqual(diagnostics.get("reason"), "sequence_regressed")

    def test_lower_published_sequence_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            (candidates, _diagnostics), _next = build_history(builder, selector_policy())
            self.assertEqual(len(candidates), 1)
            ts = NOW + 5.0
            raw = wire_candidate(ts, 107.0, 3000.0, 300000.0)
            candidates, diagnostics = builder.build(make_snapshot(1, ts, (raw,)), ts + 1.0, selector_policy())
            self.assertEqual(candidates, [])
            self.assertEqual(diagnostics["status"], "unavailable")
            self.assertEqual(diagnostics["reason"], "sequence_regressed")

    def test_same_envelope_quote_supplies_known_spread_and_tradeable_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            (candidates, diagnostics), _next = build_history(
                builder, selector_policy(), include_quote=True)
            self.assertEqual(len(candidates), 1)
            candidate = candidates[0]
            self.assertIsNotNone(candidate.spread_bps)
            self.assertAlmostEqual(float(candidate.spread_bps), 9.43, delta=0.2)
            self.assertTrue(candidate.tradeable)
            self.assertEqual(diagnostics["unknown_spread_count"], 0)
            self.assertEqual(diagnostics["unknown_tradeable_count"], 0)

    def test_missing_quote_cooldown_starts_only_after_symbol_is_tracked(self):
        with tempfile.TemporaryDirectory() as tmp:
            builder = MarketBridgeFeatureBuilder(Path(tmp))
            (candidates, diagnostics), next_sequence = build_history(builder, selector_policy())
            self.assertEqual(len(candidates), 1)
            self.assertEqual(diagnostics["cooldown_active_count"], 0)

            volume = 2500.0
            turnover = 250000.0
            seen = []
            for step in (1, 2, 3):
                ts = NOW + step * 5.0
                volume += 300.0
                turnover += 30000.0
                raw = wire_candidate(ts, 106.0 + step * 0.5, volume, turnover)
                snapshot = make_snapshot(next_sequence, ts, (raw,))
                next_sequence += 1
                candidates, diagnostics = builder.build(
                    snapshot, ts + 1.0, selector_policy(), ("7203",))
                seen.append(len(candidates))
            self.assertEqual(seen, [1, 1, 0])
            self.assertEqual(diagnostics["status"], "warming_up")
            self.assertEqual(diagnostics["reason"], "quote_cooldown")
            self.assertEqual(diagnostics["cooldown_active_count"], 1)


class RuntimeIntegrationTests(unittest.TestCase):
    def write_calendar(self, root: Path):
        write_json(root / "jpx-calendar.json", {
            "valid_from": "2026-09-01",
            "valid_through": "2026-09-30",
            "sessions": ["2026-09-16"],
        })

    def publish_envelope(self, root: Path, *, sequence=1, raw=None):
        raw = raw or wire_candidate(NOW - 1)
        snapshot = make_snapshot(sequence, raw.source_ts, (raw,))
        envelope = Envelope(
            schema_version=1,
            snapshot=snapshot,
            published_at=NOW,
            lease_deadline=NOW + 5,
            host_epoch="host-1",
            publisher="stocks-test",
            generation=1,
        )
        publish_atomic(root, "market-stocks-envelope.json", envelope)

    def test_runtime_reads_market_bridge_selector_feed_and_writes_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ROOT / "config" / "market-paper.toml"
            text = source.read_text()
            text = text.replace("[stocks]\nenabled = false", "[stocks]\nenabled = true", 1)
            text = text.replace('feed = "file" # focused quote provider',
                                'feed = "market-bridge" # focused quote provider', 1)
            text = text.replace("[stocks.selector]\n", "[stocks.selector]\nenabled = true\n", 1)
            text = text.replace(
                'feed = "file" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                'feed = "market-bridge" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                1,
            )
            settings = root / "market.toml"
            settings.write_text(text)
            profile = root / "docich.toml"
            profile.write_text("[paper_corner]\nimprove_agents = ''\n")
            g = SimpleNamespace(state_dir=root / "run", config_path=profile)
            runtime = Runtime(g, "stocks", settings)
            try:
                data_root = g.state_dir / "market-data"
                data_root.mkdir(parents=True, exist_ok=True)
                self.write_calendar(data_root)
                self.publish_envelope(data_root)
                with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                    result = runtime.tick(clock=lambda: NOW)
                self.assertEqual(result["status"], "no_candidates")
                diagnostics = json.loads((runtime.root / DIAGNOSTICS_NAME).read_text())
                self.assertEqual(diagnostics["raw_candidate_count"], 1)
                self.assertEqual(diagnostics["candidate_count"], 0)
                self.assertEqual(diagnostics["reason"], "insufficient_history")
            finally:
                runtime.book.close()

    def test_unknown_probe_is_subscribed_but_does_not_block_exit_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ROOT / "config" / "market-paper.toml"
            text = source.read_text()
            text = text.replace("[stocks]\nenabled = false", "[stocks]\nenabled = true", 1)
            text = text.replace('feed = "file" # focused quote provider',
                                'feed = "market-bridge" # focused quote provider', 1)
            text = text.replace("[stocks.selector]\n", "[stocks.selector]\nenabled = true\n", 1)
            text = text.replace(
                'feed = "file" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                'feed = "market-bridge" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                1,
            )
            settings = root / "market.toml"
            settings.write_text(text)
            profile = root / "docich.toml"
            profile.write_text("[paper_corner]\nimprove_agents = ''\n")
            g = SimpleNamespace(state_dir=root / "run", config_path=profile)
            runtime = Runtime(g, "stocks", settings)
            try:
                data_root = g.state_dir / "market-data"
                data_root.mkdir(parents=True, exist_ok=True)
                self.write_calendar(data_root)
                builder = MarketBridgeFeatureBuilder(runtime.root)
                (warmed, _diagnostics), next_sequence = build_history(
                    builder, selector_policy(), turnover_multiplier=100.0,
                    publisher="stocks-test")
                self.assertEqual(len(warmed), 1)
                raw = wire_candidate(NOW, 106.0, 2500.0, 25000000.0)
                self.publish_envelope(data_root, sequence=next_sequence, raw=raw)
                with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                    result = runtime.tick(clock=lambda: NOW)
                self.assertEqual(result["status"], "no_candidates")
                selection = json.loads((runtime.root / "selector-state.json").read_text())
                self.assertEqual(selection["symbols"], ["7203"])
                desired = json.loads((data_root / "market-stocks-subscriptions.json").read_text())
                self.assertEqual(desired["symbols"], ["JP.7203"])
            finally:
                runtime.book.close()

    def test_unknown_bridge_probe_does_not_block_independent_file_execution_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ROOT / "config" / "market-paper.toml"
            text = source.read_text()
            text = text.replace("[stocks]\nenabled = false", "[stocks]\nenabled = true", 1)
            text = text.replace("[stocks.selector]\n", "[stocks.selector]\nenabled = true\n", 1)
            text = text.replace(
                'feed = "file" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                'feed = "market-bridge" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                1,
            )
            settings = root / "market.toml"
            settings.write_text(text)
            profile = root / "docich.toml"
            profile.write_text("[paper_corner]\nimprove_agents = ''\n")
            g = SimpleNamespace(state_dir=root / "run", config_path=profile)
            runtime = Runtime(g, "stocks", settings)
            try:
                data_root = g.state_dir / "market-data"
                data_root.mkdir(parents=True, exist_ok=True)
                self.write_calendar(data_root)
                builder = MarketBridgeFeatureBuilder(runtime.root)
                (warmed, _diagnostics), next_sequence = build_history(
                    builder, selector_policy(), turnover_multiplier=100.0,
                    publisher="stocks-test")
                self.assertEqual(len(warmed), 1)
                raw = wire_candidate(NOW, 106.0, 2500.0, 25000000.0)
                self.publish_envelope(data_root, sequence=next_sequence, raw=raw)
                write_json(data_root / "market-stocks-quotes.json", {
                    "market": "stocks",
                    "realtime": True,
                    "as_of": NOW,
                    "quotes": [{
                        "symbol": "7203", "ts": NOW, "bid": "105.9", "ask": "106.1",
                        "bid_size": "100", "ask_size": "100", "tradeable": True,
                        "source": "file-test",
                    }],
                })
                with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"):
                    result = runtime.tick(clock=lambda: NOW)
                self.assertEqual(result["status"], "ok")
                selection = json.loads((runtime.root / "selector-state.json").read_text())
                self.assertEqual(selection["symbols"], ["7203"])
            finally:
                runtime.book.close()

    def test_challenger_forward_symbols_are_included_in_subscription_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ROOT / "config" / "market-paper.toml"
            text = source.read_text()
            text = text.replace("[stocks]\nenabled = false", "[stocks]\nenabled = true", 1)
            text = text.replace('feed = "file" # focused quote provider',
                                'feed = "market-bridge" # focused quote provider', 1)
            text = text.replace("[stocks.selector]\n", "[stocks.selector]\nenabled = true\n", 1)
            text = text.replace(
                'feed = "file" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                'feed = "market-bridge" # deterministic fixture first; Moomoo/IBKR adapters require entitlement proof',
                1,
            )
            settings = root / "market.toml"
            settings.write_text(text)
            profile = root / "docich.toml"
            profile.write_text("[paper_corner]\nimprove_agents = ''\n")
            g = SimpleNamespace(state_dir=root / "run", config_path=profile)
            runtime = Runtime(g, "stocks", settings)
            try:
                data_root = g.state_dir / "market-data"
                data_root.mkdir(parents=True, exist_ok=True)
                self.write_calendar(data_root)
                builder = MarketBridgeFeatureBuilder(runtime.root)
                (warmed, _diagnostics), next_sequence = build_history(
                    builder, selector_policy(), turnover_multiplier=100.0,
                    publisher="stocks-test")
                self.assertEqual(len(warmed), 1)
                raw = wire_candidate(NOW, 106.0, 2500.0, 25000000.0)
                self.publish_envelope(data_root, sequence=next_sequence, raw=raw)
                assessment = {"status": "collecting",
                              "forward_symbols": ["9984"] + [f"{9000 + index:04d}" for index in range(24)]}
                with patch("docich.trading.markets.market_bridge.linux_host_epoch", return_value="host-1"), \
                        patch("docich.trading.markets.__main__.advance_selector_challenger", return_value=assessment):
                    result = runtime.tick(clock=lambda: NOW)
                self.assertEqual(result["status"], "no_candidates")
                selection = json.loads((runtime.root / "selector-state.json").read_text())
                self.assertEqual(selection["symbols"], ["7203"])
                self.assertTrue(selection["ready"])
                desired = json.loads((data_root / "market-stocks-subscriptions.json").read_text())
                self.assertEqual(len(desired["symbols"]), 20)
                self.assertEqual(desired["symbols"][:2], ["JP.7203", "JP.9984"])
                experiment_status = json.loads((runtime.root / "selector-experiment-status.json").read_text())
                self.assertNotIn("forward_symbols", experiment_status)
            finally:
                runtime.book.close()

    def test_provider_reports_process_local_additive_subscription_budget(self):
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
            write_json(path, {"schema_version": 1, "market": "stocks", "updated_at": NOW,
                              "lease_deadline": NOW + 15, "symbols": ["JP.7203", "JP.9984"]})
            self.assertEqual(provider.sync_subscriptions(), (True, "ok"))
            diagnostics = provider.diagnostics()["subscriptions"]
            self.assertEqual(diagnostics["unique_transmitted_count"], 2)
            self.assertEqual(diagnostics["max_symbols"], 50)
            self.assertTrue(diagnostics["additive_only"])
            self.assertTrue(diagnostics["process_local"])
            self.assertFalse(diagnostics["budget_saturated"])


if __name__ == "__main__":
    unittest.main()
