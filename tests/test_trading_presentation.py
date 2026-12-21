from __future__ import annotations

import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.trading.presentation import (  # noqa: E402
    PresentationError,
    read_presentation,
    render_notification,
    write_presentation,
)


def fill_event() -> dict:
    return {
        "schema_version": 1,
        "event_id": "fill:paper:opp-1",
        "event_type": "paper_fill",
        "occurred_at": 1_800_000_000.0,
        "symbol": "BTC/JPY",
        "strategy_id": "momentum-v1",
        "side": "buy",
        "amount": "0.00025",
        "price": "12000000",
        "reference_notional": "3000",
        "reason_code": "momentum_breakout",
    }


def settlement_event(*, complete: bool = True) -> dict:
    return {
        "schema_version": 1,
        "event_id": "settlement:multileg-v1:abc",
        "event_type": "multileg_settlement",
        "occurred_at": 1_800_000_001.0,
        "route_id": "JPY>BTC@BTC/JPY|BTC>ETH@ETH/BTC|ETH>JPY@ETH/JPY",
        "start_asset": "JPY",
        "start_amount": "1000",
        "complete": complete,
        "final_amount": "1005" if complete else None,
        "net_edge_bps": "50" if complete else None,
        "failed_leg_symbol": None if complete else "ETH/BTC",
        "failure_reason": None if complete else "insufficient_depth",
    }


def safe_status() -> dict:
    return {
        "schema_version": 1,
        "mode": "paper",
        "capital_reference": "10000",
        "deployed_reference": "3000",
    }


class TestNotificationConfig(unittest.TestCase):
    def test_defaults_are_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = config.load_global(Path(tmp))
            self.assertFalse(g.trading.notifications_enabled)
            self.assertFalse(g.trading.notification_speech_enabled)

    def test_notification_flags_are_strict_booleans(self):
        for key in ("notifications_enabled", "notification_speech_enabled"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg = root / "docich.toml"
                cfg.write_text(f"[trading]\n{key} = 1\n", encoding="utf-8")
                with self.assertRaises(config.ConfigError):
                    config.load_global(root, config_path=cfg)


class TestPresentationState(unittest.TestCase):
    def test_missing_state_defaults_compact(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = read_presentation(Path(tmp) / "presentation.json")
            self.assertEqual(state.mode, "compact")
            self.assertIsNone(state.updated_at)

    def test_write_is_private_and_persistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run" / "trading" / "presentation.json"
            write_presentation(path, "detailed", now=123.5)
            self.assertEqual(read_presentation(path).mode, "detailed")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_corrupt_or_invalid_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "presentation.json"
            path.write_text("not-json", encoding="utf-8")
            with self.assertRaises(PresentationError):
                read_presentation(path)
            path.write_text(json.dumps({"schema_version": 1, "mode": "live"}), encoding="utf-8")
            with self.assertRaises(PresentationError):
                read_presentation(path)


class TestNotificationRendering(unittest.TestCase):

    def test_overlay_carries_stable_source_event_id(self):
        rendered = render_notification(fill_event(), mode="compact", status=safe_status(), display_at=1_800_000_010.0)
        self.assertEqual(rendered.overlay_event["source_id"], "fill:paper:opp-1")
        self.assertEqual(rendered.overlay_event["ts"], 1_800_000_010)

    def test_compact_buy_uses_reason_pair_side_format(self):
        rendered = render_notification(fill_event(), mode="compact", status=safe_status())
        self.assertTrue(rendered.overlay_event["title"].startswith("買｜"))
        self.assertEqual(
            rendered.speech_text,
            "短期の勢いに乗るエントリーです。上がったから無条件に追うのではなく、勢いが続くか、平均へ戻るかを次に確認します。"
            "短期モメンタムの上振れを検出：BTC/JPYを買い。現在の含み損益と評価込み累計損益は評価待ちです。",
        )
        self.assertNotIn("ペーパートレード速報", rendered.speech_text)
        self.assertNotIn("模擬投入額", rendered.speech_text)

    def test_sell_without_pnl_uses_same_brief_and_visible_failure(self):
        event = fill_event()
        event["side"] = "sell"
        event["reason_code"] = "take_profit"
        rendered = render_notification(event, mode="compact", status=safe_status())
        self.assertEqual(
            rendered.speech_text,
            "利益を確保する狙いでポジションを軽くする利確です。売った後にさらに伸びても、取り逃しより、決めたルールを守れたかを重視します。"
            "利確条件を検出：BTC/JPYを売り。損益は確認できませんでした。現在の含み損益と評価込み累計損益は評価待ちです。",
        )
        self.assertIn("今回 取得失敗", rendered.overlay_event["title"])
        self.assertNotIn("取得失敗", rendered.overlay_event["body"])

    def test_compact_and_detailed_buy_use_identical_short_format(self):
        compact = render_notification(fill_event(), mode="compact", status=safe_status())
        detailed = render_notification(fill_event(), mode="detailed", status=safe_status())
        self.assertEqual(detailed.speech_text, compact.speech_text)
        self.assertNotIn("判断理由は", detailed.speech_text)
        self.assertNotIn("ペーパー投入額", detailed.speech_text)

    def test_detailed_sell_explains_decision_before_short_pnl(self):
        event = fill_event()
        event["side"] = "sell"
        event["reason_code"] = "take_profit"
        event["realized_pnl_reference"] = "125"
        rendered = render_notification(event, mode="detailed", status=safe_status())
        self.assertEqual(
            rendered.speech_text,
            "利益を確保する狙いでポジションを軽くする利確です。売った後にさらに伸びても、取り逃しより、決めたルールを守れたかを重視します。"
            "利確条件を検出：BTC/JPYを売り。損益はプラス125円です。現在の含み損益と評価込み累計損益は評価待ちです。",
        )
        self.assertNotIn("この売却で確定した", rendered.speech_text)
        self.assertNotIn("判断理由は", rendered.speech_text)

    def test_sell_negative_and_zero_pnl_are_short(self):
        event = fill_event()
        event["side"] = "sell"
        event["reason_code"] = "stop_loss"
        event["realized_pnl_reference"] = "-80"
        loss = render_notification(event, mode="compact", status=safe_status())
        self.assertEqual(
            loss.speech_text,
            "想定が外れたため損失を限定する撤退です。取り返そうとすぐ入り直さず、弱さが収まるかを次に見ます。"
            "損切り条件を検出：BTC/JPYを売り。損益はマイナス80円です。現在の含み損益と評価込み累計損益は評価待ちです。",
        )
        event["realized_pnl_reference"] = "0"
        zero = render_notification(event, mode="compact", status=safe_status())
        self.assertEqual(
            zero.speech_text,
            "想定が外れたため損失を限定する撤退です。取り返そうとすぐ入り直さず、弱さが収まるかを次に見ます。"
            "損切り条件を検出：BTC/JPYを売り。損益はプラスマイナスゼロです。現在の含み損益と評価込み累計損益は評価待ちです。",
        )


    def test_buy_brief_shows_both_portfolio_pnls_but_no_trade_pnl(self):
        status = {**safe_status(), "performance_summary": {
            "complete": True, "unrealized_pnl_jpy": "1250.5",
            "cumulative_pnl_jpy": "-70.25",
        }}
        rendered = render_notification(fill_event(), mode="compact", status=status)
        self.assertIn("含み +1,251円", rendered.overlay_event["title"])
        self.assertIn("累計 -70円", rendered.overlay_event["title"])
        self.assertEqual(rendered.overlay_event["title"], "買｜累計 -70円｜含み +1,251円")
        self.assertIn("BTC/JPYを買い", rendered.overlay_event["body"])
        self.assertNotIn("PAPER", rendered.overlay_event["title"])
        self.assertNotIn("今回", rendered.overlay_event["title"])
        self.assertNotIn("損益", rendered.overlay_event["body"])
        self.assertIn("含み損益はプラス1,250.5円", rendered.speech_text)
        self.assertIn("累計損益はマイナス70.25円", rendered.speech_text)

    def test_sell_brief_separates_fill_and_portfolio_pnls(self):
        event = fill_event()
        event.update(side="sell", reason_code="take_profit", realized_pnl_reference="-18.25")
        status = {**safe_status(), "performance_summary": {
            "complete": True, "unrealized_pnl_jpy": "-5",
            "cumulative_pnl_jpy": "200",
        }}
        rendered = render_notification(event, mode="compact", status=status)
        self.assertIn("今回 -18円", rendered.overlay_event["title"])
        self.assertIn("含み -5円", rendered.overlay_event["title"])
        self.assertIn("累計 +200円", rendered.overlay_event["title"])
        self.assertEqual(rendered.overlay_event["title"], "売｜今回 -18円｜累計 +200円｜含み -5円")
        self.assertIn("BTC/JPYを売り", rendered.overlay_event["body"])
        self.assertNotIn("PAPER", rendered.overlay_event["title"])
        self.assertNotIn("実現損益", rendered.overlay_event["body"])
        self.assertNotIn("含み損益", rendered.overlay_event["body"])
        self.assertNotIn("累計損益", rendered.overlay_event["body"])
        self.assertIn("損益はマイナス18.25円", rendered.speech_text)
        self.assertIn("含み損益はマイナス5円", rendered.speech_text)
        self.assertIn("累計損益はプラス200円", rendered.speech_text)

    def test_title_rounds_fractional_yen_without_changing_spoken_amounts(self):
        event = fill_event()
        event.update(side="sell", reason_code="take_profit",
                     realized_pnl_reference="-0.50")
        status = {**safe_status(), "performance_summary": {
            "complete": True,
            "unrealized_pnl_jpy": "-0.49",
            "cumulative_pnl_jpy": "0.50",
        }}
        rendered = render_notification(event, mode="compact", status=status)
        self.assertEqual(rendered.overlay_event["title"],
                         "売｜今回 -1円｜累計 +1円｜含み 0円")
        self.assertNotIn(".", rendered.overlay_event["title"])
        self.assertIn("マイナス0.5円", rendered.speech_text)
        self.assertIn("マイナス0.49円", rendered.speech_text)
        self.assertIn("プラス0.5円", rendered.speech_text)

    def test_zero_and_incomplete_portfolio_marks(self):
        status = {**safe_status(), "performance_summary": {
            "complete": True, "unrealized_pnl_jpy": "0", "cumulative_pnl_jpy": "0",
        }}
        rendered = render_notification(fill_event(), mode="compact", status=status)
        self.assertIn("累計 0円｜含み 0円", rendered.overlay_event["title"])
        self.assertNotIn("含み損益", rendered.overlay_event["body"])
        self.assertIn("含み損益は0円、評価込み累計損益は0円", rendered.speech_text)
        for perf in (
            {"complete": False, "unrealized_pnl_jpy": "500", "cumulative_pnl_jpy": "900"},
            {"complete": True, "unrealized_pnl_jpy": None, "cumulative_pnl_jpy": "300"},
            {"complete": True, "unrealized_pnl_jpy": "NaN", "cumulative_pnl_jpy": "300"},
        ):
            with self.subTest(perf=perf):
                status["performance_summary"] = perf
                result = render_notification(fill_event(), mode="compact", status=status)
                self.assertIn("累計 評価待ち｜含み 評価待ち", result.overlay_event["title"])
                self.assertNotIn("評価待ち", result.overlay_event["body"])
                self.assertNotIn("500円", result.speech_text)
                self.assertNotIn("900円", result.speech_text)

    def test_settlement_brief_shows_portfolio_without_fabricating_trade_pnl(self):
        status = {**safe_status(), "performance_summary": {
            "complete": True, "unrealized_pnl_jpy": "20", "cumulative_pnl_jpy": "40",
        }}
        rendered = render_notification(settlement_event(), mode="compact", status=status)
        self.assertTrue(rendered.overlay_event["title"].startswith("裁定｜累計 +40円｜含み +20円"))
        self.assertNotIn("PAPER", rendered.overlay_event["title"])
        self.assertNotIn("含み損益", rendered.overlay_event["body"])
        self.assertNotIn("累計損益", rendered.overlay_event["body"])
        self.assertIn("評価込み累計損益はプラス40円", rendered.speech_text)
        self.assertNotIn("今回の実現損益", rendered.overlay_event["body"])

    def test_large_pnl_does_not_break_overlay_title_limit_or_truncate_amount(self):
        status = {**safe_status(), "performance_summary": {
            "complete": True, "unrealized_pnl_jpy": "9" * 120,
            "cumulative_pnl_jpy": "8" * 120,
        }}
        rendered = render_notification(fill_event(), mode="compact", status=status)
        self.assertLessEqual(len(rendered.overlay_event["title"]), 120)
        self.assertIn("損益 桁数超過", rendered.overlay_event["title"])
        self.assertNotIn("999999999", rendered.overlay_event["title"])
        self.assertNotIn("含み損益", rendered.overlay_event["body"])

    def test_settlement_success_never_calls_edge_guaranteed_profit(self):
        rendered = render_notification(settlement_event(), mode="detailed", status=safe_status())
        self.assertTrue(rendered.overlay_event["title"].startswith("裁定｜"))
        self.assertIn("50", rendered.overlay_event["body"])
        self.assertIn("模擬", rendered.speech_text)
        self.assertNotIn("確実", rendered.speech_text)
        self.assertEqual(rendered.overlay_event["level"], "info")

    def test_failed_settlement_is_warning(self):
        rendered = render_notification(settlement_event(complete=False), mode="detailed", status=safe_status())
        self.assertEqual(rendered.overlay_event["level"], "warn")
        self.assertIn("板不足", rendered.speech_text)

    def test_between_threshold_is_rendered_as_an_inclusive_range(self):
        from docich.trading.presentation import _threshold_phrase
        self.assertEqual(
            _threshold_phrase({
                "feature": "volatility_bps", "op": "between",
                "threshold": "20", "threshold_upper": "100",
            }),
            "0.2%〜1%の範囲",
        )
        self.assertEqual(
            _threshold_phrase({
                "feature": "rsi", "op": "between",
                "threshold": "20", "threshold_upper": "35",
            }),
            "RSI20〜35の範囲",
        )

    def test_between_hold_range_fill_keeps_both_bounds_in_output(self):
        event = fill_event()
        event.update(side="sell", reason_code="paper_lab_exit", realized_pnl_reference="10")
        event["reason_context"] = {
            "combine": "all",
            "conditions": [{
                "feature": "hold_minutes", "op": "between", "observed": "75",
                "threshold": "60", "threshold_upper": "90",
            }],
        }
        rendered = render_notification(event, mode="compact", status=safe_status())
        expected = "保有1時間15分、基準1時間〜1時間30分の範囲"
        self.assertIn(expected, rendered.overlay_event["body"])
        self.assertIn(expected, rendered.speech_text)
        self.assertNotIn("最大保有1時間を超過", rendered.overlay_event["body"])
        self.assertNotIn("最大保有1時間を超過", rendered.speech_text)

    def test_between_stop_loss_fill_uses_loss_magnitude_range(self):
        event = fill_event()
        event.update(side="sell", reason_code="stop_loss", realized_pnl_reference="-10")
        event["reason_context"] = {
            "combine": "all",
            "conditions": [{
                "feature": "pnl_bps", "op": "between", "observed": "-120",
                "threshold": "-150", "threshold_upper": "-100",
            }],
        }
        rendered = render_notification(event, mode="compact", status=safe_status())
        expected = "平均取得価格から1.2%下落、損切り基準1%〜1.5%の範囲"
        self.assertIn(expected, rendered.overlay_event["body"])
        self.assertIn(expected, rendered.speech_text)
        self.assertNotIn("損切り基準1.5%以上", rendered.overlay_event["body"])


if __name__ == "__main__":
    unittest.main()
