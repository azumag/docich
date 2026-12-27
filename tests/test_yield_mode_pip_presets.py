"""PiP サイズオプション（default/small/320p/live_status/top_right）の単体テスト。

- 既定 256x144@(992,560) は不変。
- small=192x108@(1072,596) は右レール右端寄せ（右・下16px余白）で、
  16:9 かつスロット下限（w>=160, h>=100）を満たす最小寸法。
- 320p=320x180@(960,540) は #1095 前の既定（幅320px の16:9）。
- top_right=256x144@(992,16) は jiji-news/mystery 右上端の PiP 予約枠（#8521）。
- プリセット名・明示矩形ともカタログのスロット外・非対応幾何は受理せず、
  show は hidden に倒す（fail-closed）。
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from docich.broadcast_pip_catalog import (  # noqa: E402
    load_catalog,
    pip_rect_slot_kind,
)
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


class TestBroadcastPipCatalog(unittest.TestCase):
    def test_catalog_slots_and_presets_are_the_reviewed_contract(self):
        catalog = load_catalog()
        self.assertEqual(catalog["schema"], 1)
        self.assertEqual(catalog["screen"], {"width": 1280, "height": 720})
        self.assertEqual(catalog["slots"]["sidebar"], {
            "kind": "sidebar", "x": 960, "minW": 160, "maxW": 320,
            "minH": 100, "maxH": 400, "bandMargin": 64,
        })
        self.assertEqual(catalog["slots"]["bottom-rail"], {
            "kind": "bottom-rail", "x": 640, "maxX": 960, "y": 630,
            "maxY": 720, "minW": 120, "maxW": 300, "minH": 60,
            "maxH": 90, "gap": 9, "columns": 3,
        })
        self.assertEqual(catalog["presets"], {
            "default": {"rect": "256x144@(992,560)", "slot": "sidebar"},
            "top_right": {"rect": "256x144@(992,16)", "slot": "sidebar"},
            "small": {"rect": "192x108@(1072,596)", "slot": "sidebar"},
            "320p": {"rect": "320x180@(960,540)", "slot": "sidebar"},
            "live_status": {"rect": "144x81@(808,635)", "slot": "bottom-rail"},
        })

    def test_broken_or_inconsistent_catalog_failcloses(self):
        valid = load_catalog()
        self.assertTrue(valid)
        cases = []
        missing_required = json.loads(json.dumps(valid))
        del missing_required["presets"]["live_status"]
        cases.append(missing_required)
        mismatched = json.loads(json.dumps(valid))
        mismatched["presets"]["live_status"]["slot"] = "sidebar"
        cases.append(mismatched)
        cases.append({"schema": 1})
        for raw in cases:
            with self.subTest(raw=raw):
                with tempfile.TemporaryDirectory() as tmp:
                    catalog_file = Path(tmp) / "catalog.json"
                    catalog_file.write_text(json.dumps(raw), encoding="utf-8")
                    self.assertEqual(load_catalog(catalog_file), {})

    def test_slot_kind_classifies_sidebar_bottom_rail_and_rejects_other_geometry(self):
        cases = {
            "256x144@(992,560)": "sidebar",
            "256x144@(992,16)": "sidebar",
            "320x180@(960,540)": "sidebar",
            "144x81@(808,635)": "bottom-rail",
            "120x60@(640,630)": "bottom-rail",
            "300x90@(660,630)": "bottom-rail",
            "256x144@(992,300)": None,
            "144x81@(639,635)": None,
            "144x81@(817,635)": None,  # x+w=961 は bottom-rail をはみ出す
            "144x81@(808,629)": None,
            "144x81@(808,640)": None,  # y+h=721 は bottom-rail をはみ出す
            "119x81@(808,635)": None,
            "301x81@(650,635)": None,
            "144x59@(808,635)": None,
            "144x91@(808,629)": None,
        }
        from docich.yield_mode import parse_pip_rect
        for rect_text, expected in cases.items():
            with self.subTest(rect=rect_text):
                self.assertEqual(pip_rect_slot_kind(parse_pip_rect(rect_text)), expected)


class TestPipSizePresets(unittest.TestCase):
    def test_default_is_unchanged(self):
        self.assertEqual(DEFAULT_PIP_RECT, "256x144@(992,560)")
        self.assertEqual(PIP_SIZE_PRESETS["default"], DEFAULT_PIP_RECT)
        self.assertEqual(normalize_pip_rect(DEFAULT_PIP_RECT), DEFAULT_PIP_RECT)

    def test_presets_resolve_to_expected_rects(self):
        self.assertEqual(PIP_SIZE_PRESETS["small"], "192x108@(1072,596)")
        self.assertEqual(PIP_SIZE_PRESETS["320p"], "320x180@(960,540)")
        self.assertEqual(PIP_SIZE_PRESETS["live_status"], "144x81@(808,635)")
        self.assertEqual(PIP_SIZE_PRESETS["top_right"], "256x144@(992,16)")
        for name, expected in (
            ("default", "256x144@(992,560)"),
            ("small", "192x108@(1072,596)"),
            ("320p", "320x180@(960,540)"),
            ("live_status", "144x81@(808,635)"),
            ("top_right", "256x144@(992,16)"),
            (" SMALL ", "192x108@(1072,596)"),
            ("320P", "320x180@(960,540)"),
            (" LIVE_STATUS ", "144x81@(808,635)"),
            (" TOP_RIGHT ", "256x144@(992,16)"),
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
                    "320x180@(959,540)", "320x401@(960,0)",
                    "144x81@(639,635)", "144x81@(817,635)",
                    "144x81@(808,629)", "144x81@(808,640)"):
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
            ("live_status", "144x81@(808,635)"),
            ("top_right", "256x144@(992,16)"),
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
            "nethack": {"pip_mode": "show", "pip_rect": "live_status"},
            "jiji-news": {"pip_mode": "show", "pip_rect": "top_right"},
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
