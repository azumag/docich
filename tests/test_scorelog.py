import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.resolver import scorelog  # noqa: E402


class StrategyKeyTest(unittest.TestCase):
    def test_key_is_stable_across_mapping_order(self):
        left = {"food_urgency": 400.0, "move_budget": 12.0}
        right = {"move_budget": 12.0, "food_urgency": 400.0}
        self.assertEqual(scorelog.strategy_key(left), scorelog.strategy_key(right))

    def test_key_changes_with_strategy_content(self):
        base = {"food_urgency": 400.0, "move_budget": 12.0}
        changed = {"food_urgency": 250.0, "move_budget": 12.0}
        self.assertNotEqual(scorelog.strategy_key(base), scorelog.strategy_key(changed))


class TimestampTest(unittest.TestCase):
    def test_accepts_numeric_and_iso_timestamps(self):
        self.assertEqual(scorelog.parse_timestamp(100), 100.0)
        self.assertEqual(scorelog.parse_timestamp("200"), 200.0)
        self.assertEqual(
            scorelog.parse_timestamp("2026-09-10T19:00:00+09:00"),
            1789034400.0,
        )
        self.assertEqual(
            scorelog.parse_timestamp("2026-09-10T10:00:00Z"),
            1789034400.0,
        )

    def test_now_iso_preserves_subsecond_precision(self):
        moment = dt.datetime(2026, 9, 10, 10, 0, 0, 123456, tzinfo=dt.timezone.utc)
        stamp = scorelog._now_iso(moment)
        self.assertEqual(stamp, "2026-09-10T10:00:00.123456+00:00")
        self.assertEqual(scorelog.parse_timestamp(stamp), moment.timestamp())

    def test_rejects_invalid_and_non_finite_timestamps(self):
        for bad in (None, True, "", "nan", "inf", "not-a-date", [], {}):
            self.assertIsNone(scorelog.parse_timestamp(bad), bad)


if __name__ == "__main__":
    unittest.main()
