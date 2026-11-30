from __future__ import annotations

import sys
import unittest
from unittest import mock
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.market_data import MarketFrame  # noqa: E402
from docich.trading.models import Opportunity  # noqa: E402
import docich.trading.strategies as strategies_module  # noqa: E402
from docich.trading.strategies import (  # noqa: E402
    StrategyPolicy,
    scan_exit_opportunities,
    scan_opportunities,
    select_diversified_opportunities,
)


D = Decimal
NOW = 1_800_000_000.0


def frame(symbol: str, closes) -> MarketFrame:
    values = tuple(D(str(value)) for value in closes)
    count = len(values)
    return MarketFrame(
        symbol=symbol,
        timeframe_seconds=300,
        timestamps=tuple(NOW - (count - i) * 300 for i in range(count)),
        closes=values,
        volumes=tuple(D("10") for _ in values),
    )


def frame_from_returns(symbol: str, returns) -> MarketFrame:
    price = D("100")
    closes = [price]
    for item in returns:
        price *= D("1") + D(str(item))
        closes.append(price)
    return frame(symbol, closes)


def opportunity(oid: str, symbol: str, score: str) -> Opportunity:
    return Opportunity(
        opportunity_id=oid,
        strategy_id="fixture-v1",
        symbol=symbol,
        side="buy",
        score=D(score),
        expected_edge_bps=D("100"),
        max_notional_fraction=D("0.15"),
        expires_at=NOW + 600,
        reason_code="fixture_signal",
    )


class TestStrategyScan(unittest.TestCase):
    def test_momentum_generates_buy_for_strong_recent_return(self):
        frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 101, 102, 103, 104, 105])}
        result = scan_opportunities(frames, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("300")))
        momentum = [item for item in result if item.strategy_id == "momentum-v1"]
        self.assertEqual(len(momentum), 1)
        self.assertEqual(momentum[0].symbol, "BTC/JPY")
        self.assertEqual(momentum[0].reason_code, "momentum_breakout")
        self.assertLessEqual(momentum[0].max_notional_fraction, D("0.15"))

    def test_low_volatility_btc_can_trigger_below_legacy_300bps_gate(self):
        frames = {"BTC/JPY": frame_from_returns("BTC/JPY", ["0.002"] * 6)}
        result = scan_opportunities(frames, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("300")))
        momentum = [item for item in result if item.strategy_id == "momentum-v1"]
        self.assertEqual(len(momentum), 1)
        self.assertEqual(momentum[0].symbol, "BTC/JPY")
        self.assertGreater(momentum[0].score, D("0.5"))

    def test_high_volatility_market_keeps_strict_momentum_gate(self):
        returns = ["0.020", "-0.019", "0.018", "-0.017", "0.016", "-0.005"]
        frames = {"ALT/JPY": frame_from_returns("ALT/JPY", returns)}
        result = scan_opportunities(frames, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("300")))
        momentum = [item for item in result if item.strategy_id == "momentum-v1"]
        self.assertEqual(momentum, [])

    def test_persisted_lower_threshold_is_not_raised_by_adaptive_floor(self):
        frames = {"BTC/JPY": frame_from_returns("BTC/JPY", ["0.001"] * 6)}
        result = scan_opportunities(frames, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("50")))
        momentum = [item for item in result if item.strategy_id == "momentum-v1"]
        self.assertEqual(len(momentum), 1)

    def test_mean_reversion_generates_buy_for_statistical_discount(self):
        frames = {"ETH/JPY": frame("ETH/JPY", [100, 101, 99, 100, 101, 100, 99, 100, 101, 90])}
        result = scan_opportunities(frames, now=NOW)
        reversion = [item for item in result if item.strategy_id == "mean-reversion-v1"]
        self.assertEqual(len(reversion), 1)
        self.assertEqual(reversion[0].reason_code, "mean_reversion_discount")
        self.assertGreater(reversion[0].expected_edge_bps, 0)

    def test_momentum_volume_surge_boosts_score(self):
        from docich.trading.strategies import _momentum_volume_factor
        from decimal import Decimal as D
        uniform_volumes = (D("10"),) * 7
        surge_volumes = (D("10"), D("10"), D("10"), D("10"), D("20"), D("20"), D("20"))
        self.assertEqual(_momentum_volume_factor(uniform_volumes, 6), D("1"))
        self.assertGreater(_momentum_volume_factor(surge_volumes, 6), D("1"))
        # Integration: surge must not reduce the score vs uniform volume.
        closes = [100, 100, 101, 102, 103, 104, 105]
        uniform = MarketFrame(
            symbol="BTC/JPY",
            timeframe_seconds=300,
            timestamps=tuple(NOW - (len(closes) - i) * 300 for i in range(len(closes))),
            closes=tuple(D(str(v)) for v in closes),
            volumes=tuple(D("10") for _ in closes),
        )
        surge = MarketFrame(
            symbol="BTC/JPY",
            timeframe_seconds=300,
            timestamps=tuple(NOW - (len(closes) - i) * 300 for i in range(len(closes))),
            closes=tuple(D(str(v)) for v in closes),
            volumes=surge_volumes,
        )
        r_uniform = scan_opportunities({"BTC/JPY": uniform}, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("300")))
        r_surge = scan_opportunities({"BTC/JPY": surge}, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("300")))
        m_uniform = [x for x in r_uniform if x.strategy_id == "momentum-v1"][0]
        m_surge = [x for x in r_surge if x.strategy_id == "momentum-v1"][0]
        self.assertGreaterEqual(m_surge.score, m_uniform.score)

    def test_opportunity_ids_are_deterministic_and_strategy_scoped(self):
        frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 101, 102, 103, 104, 105, 90])}
        first = scan_opportunities(frames, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("1"), mean_reversion_z=D("-1")))
        second = scan_opportunities(frames, now=NOW, policy=StrategyPolicy(momentum_threshold_bps=D("1"), mean_reversion_z=D("-1")))
        self.assertEqual([x.opportunity_id for x in first], [x.opportunity_id for x in second])
        self.assertEqual(len({x.opportunity_id for x in first}), len(first))


class TestDiversification(unittest.TestCase):
    def test_rejects_lower_scored_highly_correlated_symbol(self):
        frames = {
            "A/JPY": frame("A/JPY", [100, 101, 102, 103, 104, 105, 106, 107]),
            "B/JPY": frame("B/JPY", [200, 202, 204, 206, 208, 210, 212, 214]),
            "C/JPY": frame("C/JPY", [100, 99, 101, 100, 102, 101, 103, 102]),
        }
        result = select_diversified_opportunities(
            [opportunity("a", "A/JPY", "0.9"), opportunity("b", "B/JPY", "0.8"), opportunity("c", "C/JPY", "0.7")],
            frames,
            max_pair_correlation=D("0.85"),
        )
        self.assertEqual([x.opportunity_id for x in result.selected], ["a", "c"])
        self.assertEqual(result.rejected[0].opportunity_id, "b")
        self.assertEqual(result.rejected[0].reason_code, "correlated_exposure")


    def test_correlation_returns_are_computed_once_per_symbol(self):
        frames = {
            "A/JPY": frame("A/JPY", [100, 101, 102, 103, 104, 105, 106, 107]),
            "B/JPY": frame("B/JPY", [200, 202, 204, 206, 208, 210, 212, 214]),
            "C/JPY": frame("C/JPY", [100, 99, 101, 100, 102, 101, 103, 102]),
        }
        original = strategies_module._returns
        counts = {}

        def counted(frame):
            counts[frame.symbol] = counts.get(frame.symbol, 0) + 1
            return original(frame)

        with mock.patch.object(strategies_module, "_returns", side_effect=counted):
            result = select_diversified_opportunities(
                [opportunity("a", "A/JPY", "0.9"), opportunity("b", "B/JPY", "0.8"), opportunity("c", "C/JPY", "0.7")],
                frames,
                max_pair_correlation=D("0.85"),
            )
        self.assertEqual([x.opportunity_id for x in result.selected], ["a", "c"])
        self.assertEqual(result.rejected[0].reason_code, "correlated_exposure")
        self.assertEqual(counts, {"A/JPY": 1, "B/JPY": 1, "C/JPY": 1})

    def test_keeps_only_highest_score_for_same_symbol(self):
        frames = {"BTC/JPY": frame("BTC/JPY", [100, 101, 100, 102, 101, 103, 102, 104])}
        result = select_diversified_opportunities(
            [opportunity("low", "BTC/JPY", "0.4"), opportunity("high", "BTC/JPY", "0.9")],
            frames,
        )
        self.assertEqual([x.opportunity_id for x in result.selected], ["high"])
        self.assertEqual(result.rejected[0].reason_code, "duplicate_symbol")

    def test_keeps_strongly_negatively_correlated_symbol(self):
        returns = ["0.01", "0.02", "-0.01", "0.03", "-0.02", "0.01", "0.02"]
        inverse = [str(-D(value)) for value in returns]
        frames = {
            "A/JPY": frame_from_returns("A/JPY", returns),
            "B/JPY": frame_from_returns("B/JPY", inverse),
        }
        result = select_diversified_opportunities(
            [opportunity("a", "A/JPY", "0.9"), opportunity("b", "B/JPY", "0.8")],
            frames,
            max_pair_correlation=D("0.85"),
        )
        self.assertEqual([x.opportunity_id for x in result.selected], ["a", "b"])
        self.assertFalse(result.rejected)


class TestExitScan(unittest.TestCase):
    def test_take_profit_and_stop_loss_release_inventory(self):
        frames = {
            "WIN/JPY": frame("WIN/JPY", [100, 101, 102, 103, 104, 105, 106, 107, 108, 110]),
            "LOSE/JPY": frame("LOSE/JPY", [100, 99, 98, 97, 96, 95, 94, 93, 92, 90]),
        }
        cost_basis = {
            "WIN/JPY": (D("1"), D("100"), NOW - 60),
            "LOSE/JPY": (D("1"), D("100"), NOW - 60),
        }
        exits = {item.symbol: item for item in scan_exit_opportunities(frames, cost_basis, now=NOW)}
        self.assertEqual(exits["WIN/JPY"].side, "sell")
        self.assertEqual(exits["WIN/JPY"].reason_code, "take_profit")
        self.assertEqual(exits["LOSE/JPY"].reason_code, "stop_loss")

    def test_flat_position_within_thresholds_is_held(self):
        frames = {"FLAT/JPY": frame("FLAT/JPY", [100] * 10)}
        cost_basis = {"FLAT/JPY": (D("1"), D("100"), NOW - 60)}
        self.assertEqual(scan_exit_opportunities(frames, cost_basis, now=NOW), ())

    def test_max_hold_forces_release_of_a_flat_position(self):
        frames = {"OLD/JPY": frame("OLD/JPY", [100] * 10)}
        cost_basis = {"OLD/JPY": (D("1"), D("100"), NOW - 7 * 3600)}
        exits = scan_exit_opportunities(frames, cost_basis, now=NOW)
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0].reason_code, "max_hold")

    def test_missing_frame_is_skipped(self):
        cost_basis = {"GONE/JPY": (D("1"), D("100"), NOW - 7 * 3600)}
        self.assertEqual(scan_exit_opportunities({}, cost_basis, now=NOW), ())


if __name__ == "__main__":
    unittest.main()
