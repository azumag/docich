"""PiP サイズオプション（default/small/320p）の単体テスト。

- 既定 256x144@(992,560) は不変。
- small=192x108@(1072,596) は右レール右端寄せ（右・下16px余白）で、
  16:9 かつスロット下限（w>=160, h>=100）を満たす最小寸法。
- 320p=320x180@(960,540) は #1095 前の既定（幅320px の16:9）。
- プリセット名・明示矩形とも右レール外・スロット非対応は受理せず、
  show は hidden に倒す（fail-closed）。
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from docich.yield_mode import (  # noqa: E402
    DEFAULT_PIP_RECT,
    PIP_SIZE_PRESETS,
    YieldConfig,
    decide_corner_yield,
    normalize_pip_rect,
    parse_allowlist_entry,
    pip_rect_slot_compatible,
    validate_allowlist,
)


class TestPipSizePresets(unittest.TestCase):
    def test_default_is_unchanged(self):
        self.assertEqual(DEFAULT_PIP_RECT, "256x144@(992,560)")
        self.assertEqual(PIP_SIZE_PRESETS["default"], DEFAULT_PIP_RECT)
        self.assertEqual(normalize_pip_rect(DEFAULT_PIP_RECT), DEFAULT_PIP_RECT)

    def test_presets_resolve_to_expected_rects(self):
        self.assertEqual(PIP_SIZE_PRESETS["small"], "192x108@(1072,596)")
        self.assertEqual(PIP_SIZE_PRESETS["320p"], "320x180@(960,540)")
        for name, expected in (
            ("default", "256x144@(992,560)"),
            ("small", "192x108@(1072,596)"),
            ("320p", "320x180@(960,540)"),
            (" SMALL ", "192x108@(1072,596)"),
            ("320P", "320x180@(960,540)"),
        ):
            with self.subTest(name=name):
                self.assertEqual(normalize_pip_rect(name), expected)

    def test_all_presets_satisfy_slot_bounds(self):
        from docich.yield_mode import parse_pip_rect
        for name, rect_text in PIP_SIZE_PRESETS.items():
            with self.subTest(name=name):
                rect = parse_pip_rect(rect_text)
                self.assertIsNotNone(rect)
                self.assertTrue(pip_rect_slot_compatible(rect), rect_text)

    def test_height_320_16x9_is_rejected_by_right_rail_bounds(self):
        # 568x320 は右レール幅320pxを超え、x+w<=1280 と w<=320 の両方で拒否。
        self.assertIsNone(normalize_pip_rect("568x320@(960,400)"))
        self.assertIsNone(normalize_pip_rect("568x320@(712,400)"))

    def test_unknown_or_invalid_presets_are_rejected_fail_closed(self):
        for bad in ("tiny", "568p", "small@(1,1)", "", "   ",
                    "999x999@(0,0)", "256x144@(1030,560)",
                    "256x144@(992,300)", "256x99@(992,560)",
                    "320x180@(959,540)", "320x401@(960,0)"):
            with self.subTest(bad=bad):
                self.assertIsNone(normalize_pip_rect(bad))


class TestPipSizeOptionInYieldDecision(unittest.TestCase):
    def _decide(self, pip_rect, corner="hanjuku-hero", adapter="game"):
        value = {"pip_mode": "show"}
        if pip_rect is not None:
            value["pip_rect"] = pip_rect
        config = YieldConfig(enabled=True, allowlist={corner: value})
        return decide_corner_yield(corner, config, adapter=adapter)

    def test_preset_names_select_sizes(self):
        for name, expected in (
            ("default", "256x144@(992,560)"),
            ("small", "192x108@(1072,596)"),
            ("320p", "320x180@(960,540)"),
        ):
            with self.subTest(name=name):
                decision = self._decide(name)
                self.assertEqual(decision.pip_mode, "show")
                self.assertEqual(decision.pip_rect, expected)

    def test_omitted_pip_rect_keeps_default(self):
        decision = self._decide(None)
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, DEFAULT_PIP_RECT)

    def test_invalid_preset_degrades_to_hidden(self):
        decision = self._decide("tiny")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)

    def test_validate_allowlist_accepts_presets_and_flags_unknown(self):
        self.assertEqual(validate_allowlist({
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "small"},
            "text-game": {"pip_mode": "show", "pip_rect": "320p"},
        }), [])
        problems = validate_allowlist({
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "tiny"},
        })
        self.assertTrue(any("pip_rect" in p for p in problems))

    def test_parse_allowlist_entry_resolves_preset(self):
        mode, rect = parse_allowlist_entry(
            {"pip_mode": "show", "pip_rect": "small"})
        self.assertEqual((mode, rect), ("show", "192x108@(1072,596)"))

    def test_env_allowlist_accepts_preset_name(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                "hanjuku-hero": {"pip_mode": "show", "pip_rect": "small"},
            }),
        })
        decision = decide_corner_yield("hanjuku-hero", config, adapter="game")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "192x108@(1072,596)")


if __name__ == "__main__":
    unittest.main()
