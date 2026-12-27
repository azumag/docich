"""yield_mode / yield_driver のユニットテスト (ADR 0009 段階 4)。

必須不変条件:
1. 既定 OFF で既存挙動が一切変わらない（全コーナー legacy）
2. soren91/meriken も yield 対象（2026-12-27 owner 指示で ADR 0009 除外解除）
3. allowlist 外・壊れた設定は fail-closed で legacy
4. yield 決定時は skip_drain=True・must_not_steal_focus=True
5. yield 状態は再起動を跨いで継承される（ファイル駆動）
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import textwrap
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from docich.yield_mode import (  # noqa: E402
    DEFAULT_CORNER_ALLOWLIST,
    DEFAULT_PIP_MODE,
    FULLSCREEN_PIP_ADAPTERS,
    HARD_EXCLUDED_CORNERS,
    OVERLAY_VISIBLE_ADAPTERS,
    YieldConfig,
    decide_corner_yield,
    parse_allowlist_entry,
    validate_allowlist,
)
from docich import yield_driver  # noqa: E402


class TestDefaultOffRegression(unittest.TestCase):
    """既定 OFF 時に従来挙動（legacy = 停止パス）が一切変わらないこと。"""

    def test_default_config_is_disabled(self):
        config = YieldConfig()
        self.assertFalse(config.enabled)
        for corner in ("weather", "jiji-news", "hanjuku", "nethack"):
            decision = decide_corner_yield(corner, config)
            self.assertEqual(decision.mode, "legacy", corner)
            self.assertFalse(decision.skip_drain)
            self.assertFalse(decision.yields)

    def test_env_unset_means_disabled(self):
        config = YieldConfig.from_env({})
        self.assertFalse(config.enabled)
        decision = decide_corner_yield("weather", config)
        self.assertEqual(decision.mode, "legacy")

    def test_env_enabled_without_allowlist_yields_nothing_for_fullscreen(self):
        # フルスクリーン系は既定 allowlist 外なので、env 未指定でも legacy。
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        self.assertEqual(decide_corner_yield("weather", config).mode, "legacy")


class TestDefaultOverlayAllowlist(unittest.TestCase):
    """PiP 対象コーナーのコード管理既定 allowlist（owner 指示 2026-12-20）。

    共通オーバーレイ可視系（adapter が game/text_game/nethack/meriken）と、
    view 側に PiP 予約枠を持つ FULLSCREEN_PIP_ADAPTERS のコーナーだけを
    show 対象にし、それ以外のフルスクリーン系は既定 allowlist に入れない。
    soren91/meriken は 2026-12-27 owner 指示で ADR 0009 の明示除外を解除し、
    PiP 144 でソ連ゲームを並行稼働する対象に加えた。
    jiji-news も同日 owner 指示で右上端 top_right プリセットの PiP 対象に
    なった（jiji_news_view に予約枠あり）。
    """

    @classmethod
    def setUpClass(cls):
        import tomllib
        root = Path(__file__).resolve().parent.parent
        raw = tomllib.loads(
            (root / "config" / "docich.soren-live.toml").read_text(encoding="utf-8"))
        cls.rows = raw["corner_rotation"]["corners"]

    def test_default_allowlist_matches_catalog_overlay_visible_corners(self):
        overlay = {
            row["id"] for row in self.rows
            if row["adapter"] in OVERLAY_VISIBLE_ADAPTERS
        }
        self.assertEqual(overlay, {"text-game", "toire-go", "nethack", "hanjuku-hero",
                                   "hanjuku-speedrun", "meriken"})
        reserved = {
            row["id"] for row in self.rows
            if row["adapter"] in FULLSCREEN_PIP_ADAPTERS
        }
        self.assertEqual(reserved, {"jiji-news", "mystery"})
        # "soren91" はカタログにコーナー id として存在しないが、旧来の
        # fixed identity でも同じ挙動にするため既定 allowlist に併記する。
        self.assertEqual(set(DEFAULT_CORNER_ALLOWLIST),
                         overlay | {"soren91"} | reserved)

    def test_fullscreen_and_excluded_corners_not_in_default_allowlist(self):
        for row in self.rows:
            if row["adapter"] in OVERLAY_VISIBLE_ADAPTERS | FULLSCREEN_PIP_ADAPTERS:
                continue
            with self.subTest(corner=row["id"]):
                self.assertNotIn(row["id"], DEFAULT_CORNER_ALLOWLIST)
        # sorengame 自身への yield は意味を持たないため既定 allowlist に入れない。
        self.assertNotIn("sorengame", DEFAULT_CORNER_ALLOWLIST)

    def test_default_allowlist_entries_are_valid(self):
        self.assertEqual(validate_allowlist(DEFAULT_CORNER_ALLOWLIST), [])
        for corner, value in DEFAULT_CORNER_ALLOWLIST.items():
            with self.subTest(corner=corner):
                mode, _ = parse_allowlist_entry(value)
                self.assertEqual(mode, "show")

    def test_hanjuku_hero_keeps_existing_256x144_padded_rect(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                "hanjuku-hero": {"pip_mode": "show",
                                 "pip_rect": "256x144@(992,560)"},
            }),
        })
        decision = decide_corner_yield("hanjuku-hero", config, adapter="game")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,560)")

    def test_env_enabled_without_allowlist_shows_all_overlay_visible_corners(self):
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        for row in self.rows:
            corner, adapter = row["id"], row["adapter"]
            with self.subTest(corner=corner):
                decision = decide_corner_yield(corner, config, adapter=adapter)
                if adapter in OVERLAY_VISIBLE_ADAPTERS:
                    expected_rect = ("144x81@(808,635)" if corner == "nethack"
                                     else "256x144@(992,560)")
                    self.assertEqual(decision.mode, "yield")
                    self.assertEqual(decision.pip_mode, "show")
                    self.assertEqual(decision.pip_rect, expected_rect)
                elif adapter in FULLSCREEN_PIP_ADAPTERS:
                    # jiji-news / mystery: view の右上予約枠に合わせた
                    # top_right プリセット。
                    self.assertEqual(decision.mode, "yield")
                    self.assertEqual(decision.pip_mode, "show")
                    self.assertEqual(decision.pip_rect, "256x144@(992,16)")
                else:
                    self.assertEqual(decision.mode, "legacy")

    def test_nethack_default_pip_uses_live_status_bottom_rail(self):
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        decision = decide_corner_yield("nethack", config, adapter="nethack")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "144x81@(808,635)")

    def test_existing_hanjuku_only_env_keeps_other_overlay_corners_show(self):
        # 本番 .env は hanjuku-hero のみ明示している。既定 allowlist が
        # マージされるため、他コーナーもコード既定で show になる。
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                "hanjuku-hero": {"pip_mode": "show",
                                 "pip_rect": "256x144@(992,560)"},
            }),
        })
        for corner, adapter in (
            ("hanjuku-hero", "game"),
            ("text-game", "text_game"),
            ("nethack", "nethack"),
            ("hanjuku-speedrun", "game"),
            ("meriken", "meriken"),
            ("soren91", "meriken"),
        ):
            with self.subTest(corner=corner):
                expected_rect = ("144x81@(808,635)" if corner == "nethack"
                                 else "256x144@(992,560)")
                decision = decide_corner_yield(corner, config, adapter=adapter)
                self.assertEqual(decision.mode, "yield")
                self.assertEqual(decision.pip_mode, "show")
                self.assertEqual(decision.pip_rect, expected_rect)
        # jiji-news / mystery は view 予約枠つきで top_right プリセットの
        # PiP が出る。
        for corner, adapter in (("jiji-news", "jiji_news"),
                                ("mystery", "mystery")):
            with self.subTest(corner=corner):
                decision = decide_corner_yield(corner, config, adapter=adapter)
                self.assertEqual(decision.mode, "yield")
                self.assertEqual(decision.pip_mode, "show")
                self.assertEqual(decision.pip_rect, "256x144@(992,16)")
        for corner, adapter in (
            ("weather", "weather"),
        ):
            with self.subTest(corner=corner):
                self.assertEqual(
                    decide_corner_yield(corner, config, adapter=adapter).mode,
                    "legacy")

    def test_env_override_can_hide_a_default_corner(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({"text-game": "hidden"}),
        })
        decision = decide_corner_yield("text-game", config, adapter="text_game")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)


class TestSoren91Yield(unittest.TestCase):
    """soren91/meriken は 2026-12-27 owner 指示で ADR 0009 明示除外を解除し、
    PiP 144 でソ連ゲームを並行稼働する yield 対象になった。"""

    def config_with(self, corner, pip_mode="hidden"):
        return YieldConfig(enabled=True, allowlist={corner: pip_mode})

    def test_soren91_yields_with_pip_when_allowlisted(self):
        config = self.config_with("soren91", "show")
        decision = decide_corner_yield("soren91", config, adapter="meriken")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,560)")

    def test_soren91_show_degrades_to_hidden_without_adapter(self):
        config = self.config_with("soren91", "show")
        decision = decide_corner_yield("soren91", config)
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)

    def test_soren91_yields_via_default_allowlist(self):
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        decision = decide_corner_yield("soren91", config, adapter="meriken")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,560)")

    def test_validate_allowlist_accepts_soren91(self):
        problems = validate_allowlist({"soren91": "hidden", "weather": "hidden"})
        self.assertFalse(any("soren91" in p for p in problems))
        self.assertFalse(any("weather" in p for p in problems))

    def test_meriken_yields_with_pip_when_allowlisted(self):
        # corner id "meriken" は game=soren91 のコーナー。
        config = YieldConfig(enabled=True, allowlist={"meriken": "show"})
        decision = decide_corner_yield("meriken", config, adapter="meriken")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,560)")

    def test_meriken_yields_via_env_allowlist(self):
        for value in ("show", {"pip_mode": "show",
                               "pip_rect": "256x144@(992,560)"}):
            with self.subTest(value=value):
                config = YieldConfig.from_env({
                    "SOREN_YIELD_MODE_ENABLED": "1",
                    "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({"meriken": value}),
                })
                decision = decide_corner_yield("meriken", config, adapter="meriken")
                self.assertEqual(decision.mode, "yield")
                self.assertEqual(decision.pip_mode, "show")
                self.assertEqual(decision.pip_rect, "256x144@(992,560)")

    def test_validate_allowlist_accepts_meriken(self):
        problems = validate_allowlist({"meriken": "hidden", "weather": "hidden"})
        self.assertFalse(any("meriken" in p for p in problems))
        self.assertFalse(any("weather" in p for p in problems))

    def test_every_catalog_soren91_corner_is_in_default_allowlist(self):
        # カタログ上 game=soren91 のコーナーはすべて既定 allowlist に入り、
        # PiP 付き yield 対象であること（soren91 並行稼働の取りこぼし防止）。
        import tomllib
        root = Path(__file__).resolve().parent.parent
        raw = tomllib.loads(
            (root / "config" / "docich.soren-live.toml").read_text(encoding="utf-8"))
        soren91 = [row["id"] for row in raw["corner_rotation"]["corners"]
                   if row.get("game") == "soren91"]
        self.assertTrue(soren91)
        for corner in soren91:
            with self.subTest(corner=corner):
                self.assertIn(corner, DEFAULT_CORNER_ALLOWLIST)

    def test_soren91_family_not_hard_excluded(self):
        # 2026-12-27 owner 指示で soren91/meriken の hard 除外は解除済み。
        self.assertNotIn("soren91", HARD_EXCLUDED_CORNERS)
        self.assertNotIn("meriken", HARD_EXCLUDED_CORNERS)

    def test_sorengame_itself_never_yielded(self):
        config = self.config_with("sorengame")
        self.assertEqual(decide_corner_yield("sorengame", config).mode, "legacy")


class TestFailClosed(unittest.TestCase):
    def test_unlisted_corner_is_legacy(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "hidden"})
        self.assertEqual(decide_corner_yield("jiji-news", config).mode, "legacy")

    def test_broken_allowlist_json_disables_everything(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": "{broken json",
        })
        self.assertFalse(config.enabled)
        self.assertEqual(decide_corner_yield("weather", config).mode, "legacy")

    def test_unknown_pip_mode_falls_back_to_hidden(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "bogus"})
        decision = decide_corner_yield("weather", config)
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, DEFAULT_PIP_MODE)

    def test_empty_corner_is_legacy(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "hidden"})
        self.assertEqual(decide_corner_yield("", config).mode, "legacy")
        self.assertEqual(decide_corner_yield(None, config).mode, "legacy")


class TestYieldDecisionContract(unittest.TestCase):
    def test_allowlisted_corner_yields_with_contract_flags(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "hidden"})
        decision = decide_corner_yield("weather", config)
        self.assertTrue(decision.yields)
        self.assertEqual(decision.pip_mode, "hidden")
        # drain（試合終了待ち）を待たず即座に明け渡す契約
        self.assertTrue(decision.skip_drain)
        # yield 中の再起動で配信面・X11 フォーカスを奪わない契約の目印
        self.assertTrue(decision.must_not_steal_focus)

    def test_env_allowlist_list_form_defaults_hidden(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps(["weather", "jiji-news"]),
        })
        self.assertEqual(decide_corner_yield("weather", config).pip_mode, "hidden")
        self.assertEqual(decide_corner_yield("jiji-news", config).mode, "yield")

    def test_pip_mode_show_only_when_explicit(self):
        # show は共通オーバーレイ可視系 adapter のコーナーでのみ成立する。
        config = YieldConfig(enabled=True, allowlist={"hanjuku-hero": "show"})
        decision = decide_corner_yield("hanjuku-hero", config, adapter="game")
        self.assertEqual(decision.pip_mode, "show")
        # 矩形未指定なら既定 256x144@(992,560)（余白付き）が載る
        self.assertEqual(decision.pip_rect, "256x144@(992,560)")


class TestPipModeValidation(unittest.TestCase):
    """ADR 0009 §5.4 / 段階 3: pip_mode の 2 系統バリデーション。

    (a) 共通オーバーレイ可視系（game/text_game/nethack）でのみ show + pip_rect
    を許可し、(b) フルスクリーン系（weather・tsuitate 等の view 系）は
    hidden へ縮退する。adapter 不明でも show は成立させない（fail-closed）。
    例外は FULLSCREEN_PIP_ADAPTERS（view 側に PiP 予約枠を持つ adapter。
    2026-12-27 時点では jiji_news のみ）で、予約枠に一致する明示 pip_rect
    のあるときだけ show が成立する。
    """

    def test_show_degrades_to_hidden_for_fullscreen_weather(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "show"})
        decision = decide_corner_yield("weather", config, adapter="weather")
        self.assertEqual(decision.mode, "yield")  # 裏進行自体は行う
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)
        self.assertIn("hidden", decision.reason)

    def test_jiji_news_show_degrades_to_hidden_without_explicit_rect(self):
        # フルスクリーン系は予約枠に一致する明示 pip_rect が必須。
        # rect 未指定の "show" だけでは既定矩形へフォールバックせず hidden。
        config = YieldConfig(enabled=True, allowlist={"jiji-news": "show"})
        decision = decide_corner_yield("jiji-news", config, adapter="jiji_news")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)

    def test_jiji_news_show_with_top_right_rect(self):
        config = YieldConfig(enabled=True, allowlist={
            "jiji-news": {"pip_mode": "show", "pip_rect": "top_right"},
        })
        decision = decide_corner_yield("jiji-news", config, adapter="jiji_news")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,16)")

    def test_jiji_news_explicit_non_reserved_rect_degrades_to_hidden(self):
        # default（右下 256x144@(992,560)）等の予約枠外の明示矩形は、
        # 予約していない本文領域を隠すため受理せず hidden へ縮退する。
        config = YieldConfig(enabled=True, allowlist={
            "jiji-news": {"pip_mode": "show", "pip_rect": "default"},
        })
        decision = decide_corner_yield("jiji-news", config, adapter="jiji_news")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)

    def test_jiji_news_explicit_reserved_rect_is_accepted(self):
        # 予約枠と一致する矩形ならプリセット名でなくても受理する。
        config = YieldConfig(enabled=True, allowlist={
            "jiji-news": {"pip_mode": "show", "pip_rect": "256x144@(992,16)"},
        })
        decision = decide_corner_yield("jiji-news", config, adapter="jiji_news")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,16)")

    def test_mystery_show_with_top_right_rect(self):
        # AI探偵ミステリーも 2026-12-27 owner 指示で右上端の PiP 予約枠を持つ。
        config = YieldConfig(enabled=True, allowlist={
            "mystery": {"pip_mode": "show", "pip_rect": "top_right"},
        })
        decision = decide_corner_yield("mystery", config, adapter="mystery")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,16)")

    def test_mystery_non_reserved_rect_degrades_to_hidden(self):
        config = YieldConfig(enabled=True, allowlist={
            "mystery": {"pip_mode": "show", "pip_rect": "default"},
        })
        decision = decide_corner_yield("mystery", config, adapter="mystery")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)

    def test_mystery_yields_via_default_allowlist(self):
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        decision = decide_corner_yield("mystery", config, adapter="mystery")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,16)")

    def test_jiji_news_yields_via_default_allowlist(self):
        # 既定 allowlist は top_right プリセット（右上端 256x144@(992,16)）。
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        decision = decide_corner_yield("jiji-news", config, adapter="jiji_news")
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "256x144@(992,16)")

    def test_show_degrades_to_hidden_when_adapter_unknown(self):
        config = YieldConfig(enabled=True, allowlist={"hanjuku-hero": "show"})
        decision = decide_corner_yield("hanjuku-hero", config)
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, "hidden")

    def test_overlay_visible_adapters_all_accept_show(self):
        config = YieldConfig(enabled=True, allowlist={"x": "show"})
        for adapter in ("game", "text_game", "nethack", "meriken", "soren91"):
            with self.subTest(adapter=adapter):
                decision = decide_corner_yield("x", config, adapter=adapter)
                self.assertEqual(decision.pip_mode, "show")
                self.assertEqual(decision.pip_rect, "256x144@(992,560)")

    def test_view_adapters_all_degrade(self):
        config = YieldConfig(enabled=True, allowlist={"x": "show"})
        for adapter in ("weather", "jiji_news", "tsuitate", "yoso", "doushi",
                        "trpg", "mystery", "lawsim", "kenbun", "newcorner",
                        "research_paper", "ai_civ_observer", "paper"):
            with self.subTest(adapter=adapter):
                decision = decide_corner_yield("x", config, adapter=adapter)
                self.assertEqual(decision.pip_mode, "hidden")
                self.assertIsNone(decision.pip_rect)

    def test_explicit_valid_pip_rect_is_normalized(self):
        config = YieldConfig(enabled=True, allowlist={
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "320x200 @ (960, 520)"},
        })
        decision = decide_corner_yield("hanjuku-hero", config, adapter="game")
        self.assertEqual(decision.pip_mode, "show")
        self.assertEqual(decision.pip_rect, "320x200@(960,520)")

    def test_slot_incompatible_rect_degrades_to_hidden(self):
        # x/y/w がスロット幾何（960,0,320）とずれた矩形はレール要素を
        # かき消し得るため受理しない（かき消し禁止の fail-closed）。
        for rect in ("159x180@(960,0)", "321x180@(960,0)", "320x180@(1000,0)",
                     "320x99@(960,0)", "320x401@(960,0)", "320x180@(0,0)",
                     "320x180@(960,270)", "400x180@(880,540)", "256x144@(1030,560)"):
            with self.subTest(rect=rect):
                config = YieldConfig(enabled=True, allowlist={
                    "hanjuku-hero": {"pip_mode": "show", "pip_rect": rect},
                })
                decision = decide_corner_yield("hanjuku-hero", config, adapter="game")
                self.assertEqual(decision.pip_mode, "hidden")
                self.assertIsNone(decision.pip_rect)

    def test_malformed_rect_degrades_to_hidden(self):
        config = YieldConfig(enabled=True, allowlist={
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "not-a-rect"},
        })
        decision = decide_corner_yield("hanjuku-hero", config, adapter="game")
        self.assertEqual(decision.pip_mode, "hidden")

    def test_hidden_never_carries_rect(self):
        config = YieldConfig(enabled=True, allowlist={
            "weather": {"pip_mode": "hidden", "pip_rect": "320x180@(960,540)"},
        })
        decision = decide_corner_yield("weather", config, adapter="weather")
        self.assertEqual(decision.pip_mode, "hidden")
        self.assertIsNone(decision.pip_rect)

    def test_legacy_decisions_never_carry_rect(self):
        # allowlist 外コーナーの legacy 判定には pip_rect を載せない。
        # soren91 のコーナー id は meriken（game 名 soren91 ではない）。
        config = YieldConfig(enabled=True, allowlist={
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "320x180@(960,540)"},
        })
        self.assertIsNone(decide_corner_yield("other", config, adapter="game").pip_rect)
        self.assertIsNone(decide_corner_yield("meriken", config, adapter="meriken").pip_rect)

    def test_env_object_form_roundtrips(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                "hanjuku-hero": {"pip_mode": "show", "pip_rect": "320x180@(960,540)"},
                "weather": "hidden",
            }),
        })
        show = decide_corner_yield("hanjuku-hero", config, adapter="game")
        self.assertEqual((show.pip_mode, show.pip_rect), ("show", "320x180@(960,540)"))
        hidden = decide_corner_yield("weather", config, adapter="weather")
        self.assertEqual(hidden.pip_mode, "hidden")

    def test_validate_allowlist_flags_bad_rect(self):
        problems = validate_allowlist({
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "999x999@(0,0)"},
        })
        self.assertTrue(any("pip_rect" in p for p in problems))

    def test_validate_allowlist_accepts_object_form(self):
        problems = validate_allowlist({
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "320x180@(960,540)"},
        })
        self.assertEqual(problems, [])


class TestYieldDriver(unittest.TestCase):
    """ドライバの activate/deactivate と再起動継承の契約。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "broadcast_yield.json")
        self.audit_file = os.path.join(self.tmp.name, "audit.jsonl")
        # 本物の broadcast_yield_control.sh は soviet_now にあるが、docich 側
        # テストでは最小の互換実装を使う（契約: activate は状態ファイルを書き、
        # deactivate は消す）。
        self.script = os.path.join(self.tmp.name, "control.sh")
        Path(self.script).write_text(textwrap.dedent(f"""\
            #!/bin/bash
            case "$1" in
            activate)
              printf '%s' '{{"active": true, "corner": "'"$2"'", "since": 1, "expires_at": 9999999999}}' > '{self.state_file}'
              echo activated ;;
            deactivate)
              rm -f '{self.state_file}'
              echo deactivated ;;
            status) exit 0 ;;
            *) exit 2 ;;
            esac
        """), encoding="utf-8")
        self.script_permissions()

    def script_permissions(self):
        os.chmod(self.script, os.stat(self.script).st_mode | stat.S_IEXEC)

    def test_activate_writes_state_and_deactivate_clears(self):
        result = yield_driver.activate_yield("weather", script=self.script)
        self.assertTrue(result.ok, result.detail)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        result = yield_driver.deactivate_yield(script=self.script)
        self.assertTrue(result.ok, result.detail)
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_state_survives_restart_inheritance_contract(self):
        """yield 中に sorengame が再起動しても状態は継承される。

        状態はファイル駆動でプロセスに紐付かないため、「再起動」（ここでは
        別プロセスからの再読み）後も活性のままであることを固定する。
        """
        yield_driver.activate_yield("weather", script=self.script)
        # 別プロセスから読んでも活性 = 再起動継承
        proc = subprocess.run(
            [sys.executable, "-c",
             f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parent.parent / 'src')!r});"
             f"from docich import yield_driver; print(yield_driver.yield_active(state_file={self.state_file!r}))"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertIn("True", proc.stdout, proc.stderr)

    def test_expired_state_is_inactive(self):
        Path(self.state_file).write_text(json.dumps({"active": True, "expires_at": 1}), encoding="utf-8")
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_missing_state_is_inactive(self):
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_missing_control_script_returns_error_not_exception(self):
        result = yield_driver.activate_yield("weather", script="/nonexistent/control.sh")
        self.assertFalse(result.ok)

    def test_empty_corner_rejected(self):
        result = yield_driver.activate_yield("", script=self.script)
        self.assertFalse(result.ok)


class TestYieldDriverPipArgs(unittest.TestCase):
    """pip_mode/pip_rect の control script 引数組み立て（soviet_now#1081 契約）。"""

    def _script_recording_args(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args_file = os.path.join(tmp.name, "args.txt")
        script = os.path.join(tmp.name, "control.sh")
        Path(script).write_text(
            "#!/bin/bash\n"
            f"printf '%s\\n' \"$@\" > '{args_file}'\n"
            "exit 0\n", encoding="utf-8")
        os.chmod(script, 0o755)
        return script, args_file

    def test_show_with_rect_passes_args_4_and_5(self):
        script, args_file = self._script_recording_args()
        result = yield_driver.activate_yield(
            "hanjuku-hero", pip_mode="show", pip_rect="320x180@(960,540)", script=script)
        self.assertTrue(result.ok, result.detail)
        args = Path(args_file).read_text(encoding="utf-8").splitlines()
        self.assertEqual(args[0], "activate")
        self.assertEqual(args[3], "show")
        self.assertEqual(args[4], "320x180@(960,540)")
        self.assertEqual(len(args), 5, "generic-v2 の第6引数は付けない")

    def test_hidden_or_no_rect_passes_no_pip_args(self):
        script, args_file = self._script_recording_args()
        for kwargs in ({}, {"pip_mode": "hidden"}, {"pip_mode": "show"},
                       {"pip_mode": "hidden", "pip_rect": "320x180@(960,540)"}):
            with self.subTest(kwargs=kwargs):
                result = yield_driver.activate_yield("weather", script=script, **kwargs)
                self.assertTrue(result.ok, result.detail)
                args = Path(args_file).read_text(encoding="utf-8").splitlines()
                # 引数は activate/corner/ttl の3つのみ。hidden では状態ファイルに
                # pip キーが載らないよう引数自体を付けない（fail-closed）。
                self.assertEqual(len(args), 3, args)


if __name__ == "__main__":
    unittest.main()


class TestReadYieldStateFailClosed(unittest.TestCase):
    """#7525: expires_at の欠損・非数値・NaN/Infinity は fail-closed で非活性。

    破損した状態ファイルが期限判定をすり抜けて恒久的に活性扱いされる
    ことを防ぐ。bool は int のサブクラスなので厳密型比較で除外する。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "by.json")

    def _write_raw(self, text):
        Path(self.state_file).write_text(text, encoding="utf-8")

    def _active_with(self, expires_repr):
        return '{"active": true, "corner": "weather", "expires_at": %s}' % expires_repr

    def test_valid_state_is_returned(self):
        self._write_raw(self._active_with(str(time.time() + 300)))
        state = yield_driver.read_yield_state(state_file=self.state_file)
        self.assertEqual(state.get("corner"), "weather")

    def test_missing_expires_is_inactive(self):
        self._write_raw('{"active": true, "corner": "weather"}')
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_null_expires_is_inactive(self):
        self._write_raw(self._active_with("null"))
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_string_expires_is_inactive(self):
        self._write_raw(self._active_with('"9999999999"'))
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_nan_expires_is_inactive(self):
        # Python の json.loads は非標準の NaN/Infinity を受け入れるため、
        # 実際に float('nan') が state へ入りうる。
        self._write_raw(self._active_with("NaN"))
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_infinity_expires_is_inactive(self):
        self._write_raw(self._active_with("Infinity"))
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_bool_expires_is_inactive(self):
        self._write_raw(self._active_with("true"))
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_zero_and_negative_expires_are_inactive(self):
        for value in ("0", "-100"):
            with self.subTest(value=value):
                self._write_raw(self._active_with(value))
                self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})

    def test_expired_valid_state_is_inactive(self):
        self._write_raw(self._active_with(str(time.time() - 10)))
        self.assertEqual(yield_driver.read_yield_state(state_file=self.state_file), {})


class TestRotationReconcileWiring(unittest.TestCase):
    """corner_rotation._reconcile_broadcast_yield の配線テスト。

    既定 OFF ではドライバを一切呼ばないこと（回帰）、ON では allowlist
    対象コーナー占有中だけ activate / 終了で deactivate されることを固定する。
    """

    def _reconcile(self, state, env):
        from docich.corner_rotation import CornerRotationManager
        from docich import yield_mode
        # YieldConfig.from_env をテスト用環境に差し替える
        original = yield_mode.YieldConfig.from_env
        yield_mode.YieldConfig.from_env = classmethod(
            lambda cls, env_override=None: original(env)
        )
        try:
            # インスタンス不要: メソッドは self を参照しない（ドライバのみ）
            CornerRotationManager._reconcile_broadcast_yield(None, state)
        finally:
            yield_mode.YieldConfig.from_env = original

    def _enabled_env(self, allowlist):
        return {
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps(allowlist),
        }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "by.json")
        self._env_patchers = []
        # ドライバが参照する状態ファイルを隔離し、実 control script は使わず
        # 状態ファイルだけを操作する最小 control stub を張る
        self.script = os.path.join(self.tmp.name, "control.sh")
        Path(self.script).write_text(
            "#!/bin/bash\n"
            "case \"$1\" in\n"
            # soviet_now#1081 契約: pip_mode=show + pip_rect ありのときだけ
            # 状態へ pip キーを載せる
            "activate) if [ \"$4\" = show ] && [ -n \"$5\" ]; then\n"
            f"  printf '%s' '{{\"active\": true, \"corner\": \"'$2'\", \"pip_mode\": \"show\", \"pip_rect\": \"'$5'\", \"expires_at\": 9999999999}}' > '{self.state_file}';\n"
            "else\n"
            f"  printf '%s' '{{\"active\": true, \"corner\": \"'$2'\", \"expires_at\": 9999999999}}' > '{self.state_file}';\n"
            "fi\n"
            "if [ -n \"${6:-}\" ]; then\n"
            f"  python3 -c 'import json,sys,os,tempfile; p=sys.argv[1]; s=json.load(open(p)); s[\"game\"]=sys.argv[2]; fd,n=tempfile.mkstemp(dir=os.path.dirname(p)); json.dump(s, os.fdopen(fd,\"w\")); os.replace(n,p)' '{self.state_file}' \"$6\";\n"
            "fi; echo ok ;;\n"
            f"deactivate) rm -f '{self.state_file}'; echo ok ;;\n"
            "esac\n", encoding="utf-8")
        os.chmod(self.script, 0o755)
        self._old_script = yield_driver.DEFAULT_CONTROL_SCRIPT
        self._old_state_env = os.environ.get("BROADCAST_YIELD_STATE_FILE")
        yield_driver.DEFAULT_CONTROL_SCRIPT = self.script
        os.environ["BROADCAST_YIELD_STATE_FILE"] = self.state_file
        self.addCleanup(self._restore)

    def _restore(self):
        yield_driver.DEFAULT_CONTROL_SCRIPT = self._old_script
        if self._old_state_env is None:
            os.environ.pop("BROADCAST_YIELD_STATE_FILE", None)
        else:
            os.environ["BROADCAST_YIELD_STATE_FILE"] = self._old_state_env

    def test_default_off_never_touches_driver(self):
        self._reconcile({"pending": {"corner": "weather"}}, {})
        self.assertFalse(os.path.exists(self.state_file))

    def test_disabled_env_deactivates_lingering_yield_state(self):
        """#7525: SOREN_YIELD_MODE_ENABLED 無効化時に活性中の状態を解除する。

        緊急ロールバックでフラグを戻しても broadcast_yield.json が最大 TTL
        残り、game_switch のスキップが効き続けていた。無効化後の reconcile
        は活性な状態を deactivate してから抜ける（ファイル不在では従来どおり
        ドライバを呼ばない）。
        """
        # enabled な環境で一度 activate してから、無効化後の reconcile を走らせる
        env = self._enabled_env({"weather": "hidden"})
        self._reconcile({"pending": {"corner": "weather"}}, env)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        self._reconcile({"pending": {"corner": "weather"}}, {})
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_allowlisted_corner_activates_and_end_deactivates(self):
        env = self._enabled_env({"weather": "hidden"})
        self._reconcile({"pending": {"corner": "weather"}}, env)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        # コーナー終了（pending 解消）で deactivate
        self._reconcile({"pending": None}, env)
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_unlisted_corner_deactivates_even_if_state_exists(self):
        env = self._enabled_env({"weather": "hidden"})
        # 先に yield 状態がある状況で allowlist 外コーナーが占めると解除される
        # （jiji-news は 2026-12-27 から既定 allowlist 入りしたため、掲載外の
        # yosou-oh を fixture に使う）
        yield_driver.activate_yield("weather", script=self.script)
        os.environ["BROADCAST_YIELD_STATE_FILE"] = self.state_file
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        self._reconcile({"pending": {"corner": "yosou-oh"}}, env)
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_soren91_reservation_activates_yield(self):
        # soren91 は 2026-12-27 から yield 対象。hidden 指定でも yield は活性化
        # され、sorengame の drain/stop がスキップされる。
        env = self._enabled_env({"soren91": "hidden", "weather": "hidden"})
        self._reconcile({"pending": {"corner": "soren91"}}, env)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))

    def test_manual_pending_also_drives(self):
        env = self._enabled_env({"weather": "hidden"})
        self._reconcile({"manual_pending": {"corner": "weather"}}, env)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))


class TestRotationReconcilePip(unittest.TestCase):
    """pip_mode の reconcile 配線: catalog adapter 参照と pip 差分での張り直し。"""

    def _reconcile(self, state, env, catalog=()):
        from types import SimpleNamespace
        from docich.corner_rotation import CornerRotationManager
        from docich import yield_mode
        original = yield_mode.YieldConfig.from_env
        yield_mode.YieldConfig.from_env = classmethod(
            lambda cls, env_override=None: original(env)
        )
        try:
            fake_self = SimpleNamespace(catalog=catalog)
            CornerRotationManager._reconcile_broadcast_yield(fake_self, state)
        finally:
            yield_mode.YieldConfig.from_env = original

    def _enabled_env(self, allowlist):
        return {
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps(allowlist),
        }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "by.json")
        self.script = os.path.join(self.tmp.name, "control.sh")
        Path(self.script).write_text(
            "#!/bin/bash\n"
            "case \"$1\" in\n"
            "activate) if [ \"$4\" = show ] && [ -n \"$5\" ]; then\n"
            f"  printf '%s' '{{\"active\": true, \"corner\": \"'$2'\", \"pip_mode\": \"show\", \"pip_rect\": \"'$5'\", \"expires_at\": 9999999999}}' > '{self.state_file}';\n"
            "else\n"
            f"  printf '%s' '{{\"active\": true, \"corner\": \"'$2'\", \"expires_at\": 9999999999}}' > '{self.state_file}';\n"
            "fi\n"
            "if [ -n \"${6:-}\" ]; then\n"
            f"  python3 -c 'import json,sys,os,tempfile; p=sys.argv[1]; s=json.load(open(p)); s[\"game\"]=sys.argv[2]; fd,n=tempfile.mkstemp(dir=os.path.dirname(p)); json.dump(s, os.fdopen(fd,\"w\")); os.replace(n,p)' '{self.state_file}' \"$6\";\n"
            "fi; echo ok ;;\n"
            f"deactivate) rm -f '{self.state_file}'; echo ok ;;\n"
            "esac\n", encoding="utf-8")
        os.chmod(self.script, 0o755)
        self._old_script = yield_driver.DEFAULT_CONTROL_SCRIPT
        self._old_state_env = os.environ.get("BROADCAST_YIELD_STATE_FILE")
        yield_driver.DEFAULT_CONTROL_SCRIPT = self.script
        os.environ["BROADCAST_YIELD_STATE_FILE"] = self.state_file
        self.addCleanup(self._restore)

    def _restore(self):
        yield_driver.DEFAULT_CONTROL_SCRIPT = self._old_script
        if self._old_state_env is None:
            os.environ.pop("BROADCAST_YIELD_STATE_FILE", None)
        else:
            os.environ["BROADCAST_YIELD_STATE_FILE"] = self._old_state_env

    def _state(self):
        try:
            return json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _catalog(self):
        from types import SimpleNamespace
        return [
            SimpleNamespace(id="hanjuku-hero", adapter="game"),
            SimpleNamespace(id="weather", adapter="weather"),
        ]

    def test_overlay_visible_corner_activates_with_pip_in_state(self):
        env = self._enabled_env({"hanjuku-hero": "show"})
        self._reconcile({"pending": {"corner": "hanjuku-hero"}}, env, catalog=self._catalog())
        state = self._state()
        self.assertEqual(state.get("pip_mode"), "show")
        self.assertEqual(state.get("pip_rect"), "256x144@(992,560)")

    def test_meriken_corner_activates_with_default_pip_in_state(self):
        # soren91 コーナー（id=meriken）は既定 allowlist で PiP 144（default
        # プリセット）の show yield。adapter=meriken は共通オーバーレイ可視系。
        # game キーは corner id と切替 target がずれるコーナーの drain スキップ
        # 照合用（meriken -> soren91）。
        from types import SimpleNamespace
        catalog = [SimpleNamespace(id="meriken", adapter="meriken", game="soren91")]
        env = self._enabled_env({})
        self._reconcile({"pending": {"corner": "meriken"}}, env, catalog=catalog)
        state = self._state()
        self.assertEqual(state.get("corner"), "meriken")
        self.assertEqual(state.get("game"), "soren91")
        self.assertEqual(state.get("pip_mode"), "show")
        self.assertEqual(state.get("pip_rect"), "256x144@(992,560)")

    def test_missing_game_key_is_patched_without_activate(self):
        # 旧 control script が残した game 無し state（ローリングデプロイ混在）
        # でも毎 tick activate せず、game キーだけを状態へ補正する。
        # sentinel が残れば activate（state 全書き換え）ではなく補正経路と分かる。
        from types import SimpleNamespace
        catalog = [SimpleNamespace(id="meriken", adapter="meriken", game="soren91")]
        env = self._enabled_env({})
        Path(self.state_file).write_text(json.dumps({
            "active": True, "corner": "meriken", "pip_mode": "show",
            "pip_rect": "256x144@(992,560)", "expires_at": 9999999999,
            "sentinel": "keep-me",
        }), encoding="utf-8")
        self._reconcile({"pending": {"corner": "meriken"}}, env, catalog=catalog)
        state = self._state()
        self.assertEqual(state.get("game"), "soren91")
        self.assertEqual(state.get("sentinel"), "keep-me")

    def test_stale_game_key_is_patched_without_activate(self):
        # 記録済みの game がずれている場合も activate せず補正する。
        from types import SimpleNamespace
        catalog = [SimpleNamespace(id="meriken", adapter="meriken", game="soren91")]
        env = self._enabled_env({})
        Path(self.state_file).write_text(json.dumps({
            "active": True, "corner": "meriken", "pip_mode": "show",
            "pip_rect": "256x144@(992,560)", "expires_at": 9999999999,
            "game": "jiji-news-view", "sentinel": "keep-me",
        }), encoding="utf-8")
        self._reconcile({"pending": {"corner": "meriken"}}, env, catalog=catalog)
        state = self._state()
        self.assertEqual(state.get("game"), "soren91")
        self.assertEqual(state.get("sentinel"), "keep-me")

    def test_fullscreen_corner_show_degrades_and_state_has_no_pip(self):
        env = self._enabled_env({"weather": "show"})
        self._reconcile({"pending": {"corner": "weather"}}, env, catalog=self._catalog())
        state = self._state()
        self.assertTrue(state.get("active"))
        self.assertNotIn("pip_mode", state)

    def test_live_status_preset_activates_with_bottom_rail_rect_in_state(self):
        env = self._enabled_env({
            "hanjuku-hero": {"pip_mode": "show", "pip_rect": "live_status"},
        })
        self._reconcile({"pending": {"corner": "hanjuku-hero"}}, env, catalog=self._catalog())
        state = self._state()
        self.assertEqual(state.get("pip_mode"), "show")
        self.assertEqual(state.get("pip_rect"), "144x81@(808,635)")

    def test_pip_state_rewritten_when_corner_changes_hidden_to_show(self):
        # hidden の yield が張られたあと show コーナーへ切り替わったら、
        # pip 指定の差分で張り直される（hidden のまま残らない）。
        env = self._enabled_env({"weather": "hidden", "hanjuku-hero": "show"})
        self._reconcile({"pending": {"corner": "weather"}}, env, catalog=self._catalog())
        self.assertNotIn("pip_mode", self._state())
        self._reconcile({"pending": {"corner": "hanjuku-hero"}}, env, catalog=self._catalog())
        state = self._state()
        self.assertEqual(state.get("corner"), "hanjuku-hero")
        self.assertEqual(state.get("pip_mode"), "show")

    def test_stable_state_is_not_rewritten(self):
        # 同一コーナー・同一 pip 指定では張り直さない（不要な制御発火を防ぐ）。
        env = self._enabled_env({"hanjuku-hero": "show"})
        self._reconcile({"pending": {"corner": "hanjuku-hero"}}, env, catalog=self._catalog())
        before = Path(self.state_file).read_text(encoding="utf-8")
        # 状態を外部から少し書き換えても、pip 指定が同じなら張り直されない
        # ことを見るため、mtime ではなく control 呼出し有無を corner 一致で確認する:
        # 同一状態で reconcile しても activate は冪等上書きされず内容が不変。
        self._reconcile({"pending": {"corner": "hanjuku-hero"}}, env, catalog=self._catalog())
        self.assertEqual(Path(self.state_file).read_text(encoding="utf-8"), before)

    def test_driver_failure_does_not_raise(self):
        yield_driver.DEFAULT_CONTROL_SCRIPT = "/nonexistent.sh"
        env = self._enabled_env({"weather": "hidden"})
        # 例外なく黙って返ること（tick を止めない）
        self._reconcile({"pending": {"corner": "weather"}}, env)


class TestYieldRenewalDue(unittest.TestCase):
    def test_default_lead_boundary(self):
        now = 1_000_000.0
        self.assertFalse(yield_driver.yield_renewal_due(
            {"expires_at": now + yield_driver.RENEW_LEAD_S + 1}, now=now))
        self.assertTrue(yield_driver.yield_renewal_due(
            {"expires_at": now + yield_driver.RENEW_LEAD_S}, now=now))
        self.assertTrue(yield_driver.yield_renewal_due(
            {"expires_at": now + yield_driver.RENEW_LEAD_S - 1}, now=now))

    def test_short_ttl_uses_half_ttl_lead(self):
        now = 1_000_000.0
        self.assertFalse(yield_driver.yield_renewal_due(
            {"expires_at": now + 901}, ttl_s=1800, now=now))
        self.assertTrue(yield_driver.yield_renewal_due(
            {"expires_at": now + 900}, ttl_s=1800, now=now))

    def test_invalid_expires_at_is_not_due(self):
        now = 1_000_000.0
        for expires in (None, "999999", True, False, float("nan"),
                        float("inf"), 0, -1):
            with self.subTest(expires=expires):
                self.assertFalse(yield_driver.yield_renewal_due(
                    {"expires_at": expires}, now=now))
        self.assertFalse(yield_driver.yield_renewal_due(None, now=now))
        self.assertFalse(yield_driver.yield_renewal_due({}, now=now))


class TestRenewYieldDriver(unittest.TestCase):
    def _script_recording_args(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args_file = os.path.join(tmp.name, "args.txt")
        script = os.path.join(tmp.name, "control.sh")
        Path(script).write_text(
            "#!/bin/bash\n"
            f"printf '%s\\n' \"$@\" > '{args_file}'\n"
            "exit 0\n", encoding="utf-8")
        os.chmod(script, 0o755)
        return script, args_file

    def test_renew_invokes_control_contract(self):
        script, args_file = self._script_recording_args()
        result = yield_driver.renew_yield("hanjuku-hero", ttl_s=21600, script=script)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(
            Path(args_file).read_text(encoding="utf-8").splitlines(),
            ["renew", "hanjuku-hero", "21600"],
        )

    def test_renew_rejects_empty_corner_and_invalid_ttl_without_invoking(self):
        script, args_file = self._script_recording_args()
        for kwargs in ({"corner": ""}, {"corner": "weather", "ttl_s": 0}):
            with self.subTest(kwargs=kwargs):
                result = yield_driver.renew_yield(script=script, **kwargs)
                self.assertFalse(result.ok)
                self.assertEqual(result.action, "renew")
        self.assertFalse(os.path.exists(args_file))

    def test_renew_extends_state_when_control_script_lacks_renew(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state_file = Path(tmp.name) / "broadcast_yield.json"
        state_file.write_text(json.dumps({
            "active": True,
            "corner": "hanjuku-hero",
            "since": 100,
            "expires_at": int(time.time()) + 1800,
            "pip_mode": "show",
            "pip_rect": "144x81@(808,635)",
        }), encoding="utf-8")
        script = Path(tmp.name) / "control.sh"
        script.write_text(
            "#!/bin/bash\n"
            "echo 'Usage: broadcast_yield_control.sh activate ...' >&2\n"
            "exit 2\n", encoding="utf-8")
        os.chmod(script, 0o755)
        before = int(time.time())
        with unittest.mock.patch.dict(
                os.environ, {"BROADCAST_YIELD_STATE_FILE": str(state_file)}):
            result = yield_driver.renew_yield(
                "hanjuku-hero", ttl_s=600, script=str(script))
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.detail, "ttl extended")
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertGreaterEqual(state["expires_at"], before + 600)
        self.assertEqual(state["corner"], "hanjuku-hero")
        self.assertEqual(state["pip_mode"], "show")
        self.assertEqual(state["pip_rect"], "144x81@(808,635)")
        self.assertEqual(state["since"], 100)

    def test_renew_does_not_create_or_extend_mismatched_state(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state_file = Path(tmp.name) / "broadcast_yield.json"
        state_file.write_text(json.dumps({
            "active": True, "corner": "weather", "expires_at": 123,
        }), encoding="utf-8")
        script = Path(tmp.name) / "control.sh"
        script.write_text(
            "#!/bin/bash\necho 'Usage: unknown' >&2\nexit 2\n", encoding="utf-8")
        os.chmod(script, 0o755)
        with unittest.mock.patch.dict(
                os.environ, {"BROADCAST_YIELD_STATE_FILE": str(state_file)}):
            result = yield_driver.renew_yield(
                "hanjuku-hero", ttl_s=600, script=str(script))
        self.assertFalse(result.ok)
        self.assertEqual(json.loads(state_file.read_text(encoding="utf-8")),
                         {"active": True, "corner": "weather", "expires_at": 123})


class TestRotationReconcileCanonicalGameSwitch(unittest.TestCase):
    """予約が無い tick では canonical game_switch から現行コーナーを引く。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_dir = Path(self.tmp.name) / "docich-state"
        self.state_dir.mkdir()
        self.config = YieldConfig(enabled=True, allowlist={
            "hanjuku-hero": "show",
            "weather": "hidden",
        })

    def _runtime(self, game):
        from docich.naming import runtime_names
        names = runtime_names(1)
        return {
            "game": game,
            "adapter": "game",
            "generation": 1,
            "runtime_id": "g1-abcdef",
            "lease_id": None,
            "game_window": names.game_window,
            "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-12-21T00:00:00Z",
        }

    def _write_canonical(self, phase="ready", game="hanjuku-hero"):
        import uuid
        from docich.game_switch import GameSwitchStore
        store = GameSwitchStore(self.state_dir)
        state = store.initialize()
        if phase != "idle":
            state["phase"] = phase
            state["active"] = self._runtime(game)
            state["next_generation"] = 2
            if phase not in {"ready", "failed", "recovery_required"}:
                state["operation"] = "stop"
                state["request_id"] = str(uuid.uuid4())
            store.canonical.save(state, increment_revision=False)
        return store

    def _catalog(self):
        from types import SimpleNamespace
        return [
            SimpleNamespace(id="hanjuku-hero", adapter="game",
                            game="hanjuku-hero", games=()),
            SimpleNamespace(id="weather", adapter="weather",
                            game="weather-game", games=()),
        ]

    def _fake_manager(self, catalog=None):
        from types import SimpleNamespace
        return SimpleNamespace(
            g=SimpleNamespace(state_dir=str(self.state_dir)),
            catalog=self._catalog() if catalog is None else catalog,
        )

    def _reconcile(self, *, current, catalog=None, state=None):
        from docich.corner_rotation import CornerRotationManager
        with unittest.mock.patch.object(YieldConfig, "from_env", return_value=self.config), \
                unittest.mock.patch.object(yield_driver, "read_yield_state", return_value=current), \
                unittest.mock.patch.object(yield_driver, "activate_yield") as activate, \
                unittest.mock.patch.object(yield_driver, "renew_yield") as renew, \
                unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
            CornerRotationManager._reconcile_broadcast_yield(
                self._fake_manager(catalog=catalog), state or {})
        return activate, renew, deactivate

    def _current_hanjuku(self, *, expires_at):
        return {
            "active": True,
            "corner": "hanjuku-hero",
            "game": "hanjuku-hero",
            "pip_mode": "show",
            "pip_rect": "256x144@(992,560)",
            "expires_at": expires_at,
        }

    def test_ready_hanjuku_without_reservation_activates_yield(self):
        self._write_canonical(game="hanjuku-hero")
        activate, renew, deactivate = self._reconcile(current={})
        activate.assert_called_once_with(
            "hanjuku-hero", pip_mode="show", pip_rect="256x144@(992,560)",
            game="hanjuku-hero")
        renew.assert_not_called()
        deactivate.assert_not_called()

    def test_ready_hanjuku_with_ttl_margin_does_not_activate_or_renew(self):
        self._write_canonical(game="hanjuku-hero")
        activate, renew, deactivate = self._reconcile(
            current=self._current_hanjuku(expires_at=time.time() + 7200))
        activate.assert_not_called()
        renew.assert_not_called()
        deactivate.assert_not_called()

    def test_ready_hanjuku_inside_renewal_window_renews_without_activate(self):
        self._write_canonical(game="hanjuku-hero")
        with unittest.mock.patch.object(
                yield_driver, "renew_yield",
                return_value=yield_driver.YieldDriveResult(ok=True, action="renew")) as renew:
            with unittest.mock.patch.object(YieldConfig, "from_env", return_value=self.config), \
                    unittest.mock.patch.object(
                        yield_driver, "read_yield_state",
                        return_value=self._current_hanjuku(expires_at=time.time() + 1800)), \
                    unittest.mock.patch.object(yield_driver, "activate_yield") as activate, \
                    unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
                from docich.corner_rotation import CornerRotationManager
                CornerRotationManager._reconcile_broadcast_yield(self._fake_manager(), {})
        renew.assert_called_once_with("hanjuku-hero")
        activate.assert_not_called()
        deactivate.assert_not_called()

    def test_ready_hanjuku_failed_renewal_falls_back_to_activate(self):
        self._write_canonical(game="hanjuku-hero")
        with unittest.mock.patch.object(
                yield_driver, "renew_yield",
                return_value=yield_driver.YieldDriveResult(
                    ok=False, action="renew", detail="failed")) as renew:
            with unittest.mock.patch.object(YieldConfig, "from_env", return_value=self.config), \
                    unittest.mock.patch.object(
                        yield_driver, "read_yield_state",
                        return_value=self._current_hanjuku(expires_at=time.time() + 1800)), \
                    unittest.mock.patch.object(yield_driver, "activate_yield") as activate, \
                    unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
                from docich.corner_rotation import CornerRotationManager
                CornerRotationManager._reconcile_broadcast_yield(self._fake_manager(), {})
        renew.assert_called_once_with("hanjuku-hero")
        activate.assert_called_once_with(
            "hanjuku-hero", pip_mode="show", pip_rect="256x144@(992,560)",
            game="hanjuku-hero")
        deactivate.assert_not_called()

    def test_readonly_reconcile_never_activates_or_deactivates(self):
        # docich#7599: ロック未取得の already-running 経路（state={}）では
        # pending が見えないため corner=None に倒れ、activate/deactivate が
        # ロック保持中の切替と競合していた。mutations_allowed=False では
        # deactivate/activate を一切呼ばない。
        from docich.corner_rotation import CornerRotationManager
        self._write_canonical(game="sorengame")
        with unittest.mock.patch.object(YieldConfig, "from_env", return_value=self.config),                 unittest.mock.patch.object(
                    yield_driver, "read_yield_state",
                    return_value=self._current_hanjuku(expires_at=time.time() + 7200)),                 unittest.mock.patch.object(yield_driver, "activate_yield") as activate,                 unittest.mock.patch.object(yield_driver, "renew_yield") as renew,                 unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
            CornerRotationManager._reconcile_broadcast_yield(
                self._fake_manager(), {}, mutations_allowed=False)
        activate.assert_not_called()
        renew.assert_not_called()
        deactivate.assert_not_called()

    def test_readonly_reconcile_still_renews_but_never_falls_back_to_activate(self):
        from docich.corner_rotation import CornerRotationManager
        self._write_canonical(game="hanjuku-hero")
        with unittest.mock.patch.object(
                yield_driver, "renew_yield",
                return_value=yield_driver.YieldDriveResult(
                    ok=False, action="renew", detail="failed")) as renew:
            with unittest.mock.patch.object(YieldConfig, "from_env", return_value=self.config),                     unittest.mock.patch.object(
                        yield_driver, "read_yield_state",
                        return_value=self._current_hanjuku(expires_at=time.time() + 1800)),                     unittest.mock.patch.object(yield_driver, "activate_yield") as activate,                     unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
                CornerRotationManager._reconcile_broadcast_yield(
                    self._fake_manager(), {}, mutations_allowed=False)
        renew.assert_called_once_with("hanjuku-hero")
        activate.assert_not_called()
        deactivate.assert_not_called()

    def test_readonly_reconcile_does_not_activate_a_fresh_yield(self):
        from docich.corner_rotation import CornerRotationManager
        self._write_canonical(game="hanjuku-hero")
        activate, renew, deactivate = self._reconcile(current={})
        # 通常経路では activate される（対照）
        activate.assert_called_once()
        with unittest.mock.patch.object(YieldConfig, "from_env", return_value=self.config),                 unittest.mock.patch.object(yield_driver, "read_yield_state", return_value={}),                 unittest.mock.patch.object(yield_driver, "activate_yield") as act2,                 unittest.mock.patch.object(yield_driver, "deactivate_yield") as deact2:
            CornerRotationManager._reconcile_broadcast_yield(
                self._fake_manager(), {}, mutations_allowed=False)
        act2.assert_not_called()
        deact2.assert_not_called()

    def test_readonly_disabled_config_does_not_deactivate_lingering_yield(self):
        from docich.corner_rotation import CornerRotationManager
        disabled = YieldConfig(enabled=False, allowlist={})
        with unittest.mock.patch.object(YieldConfig, "from_env", return_value=disabled), \
                unittest.mock.patch.object(yield_driver, "yield_active", return_value=True), \
                unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
            CornerRotationManager._reconcile_broadcast_yield(
                self._fake_manager(), {}, mutations_allowed=False)
        deactivate.assert_not_called()

        with unittest.mock.patch.object(YieldConfig, "from_env", return_value=disabled), \
                unittest.mock.patch.object(yield_driver, "yield_active", return_value=True), \
                unittest.mock.patch.object(yield_driver, "deactivate_yield") as deactivate:
            CornerRotationManager._reconcile_broadcast_yield(
                self._fake_manager(), {}, mutations_allowed=True)
        deactivate.assert_called_once_with()

    def test_transition_phase_keeps_current_state_unchanged(self):
        self._write_canonical(phase="draining", game="hanjuku-hero")
        activate, renew, deactivate = self._reconcile(
            current=self._current_hanjuku(expires_at=time.time() + 100))
        activate.assert_not_called()
        renew.assert_not_called()
        deactivate.assert_not_called()

    def test_busy_game_switch_lock_keeps_current_state_unchanged(self):
        store = self._write_canonical(game="hanjuku-hero")
        with store.lock(exclusive=True):
            activate, renew, deactivate = self._reconcile(
                current=self._current_hanjuku(expires_at=time.time() + 100))
        activate.assert_not_called()
        renew.assert_not_called()
        deactivate.assert_not_called()

    def test_ambiguous_catalog_match_keeps_current_state_unchanged(self):
        from types import SimpleNamespace
        self._write_canonical(game="hanjuku-hero")
        catalog = [
            SimpleNamespace(id="hanjuku-hero", adapter="game",
                            game="hanjuku-hero", games=()),
            SimpleNamespace(id="duplicate", adapter="game",
                            game="hanjuku-hero", games=()),
        ]
        activate, renew, deactivate = self._reconcile(
            current=self._current_hanjuku(expires_at=time.time() + 100),
            catalog=catalog,
        )
        activate.assert_not_called()
        renew.assert_not_called()
        deactivate.assert_not_called()

    def test_ready_sorengame_deactivates_lingering_yield(self):
        self._write_canonical(game="sorengame")
        activate, renew, deactivate = self._reconcile(
            current=self._current_hanjuku(expires_at=time.time() + 7200))
        activate.assert_not_called()
        renew.assert_not_called()
        deactivate.assert_called_once_with()

    def test_reservation_wins_over_canonical_active_game(self):
        self._write_canonical(game="hanjuku-hero")
        activate, renew, deactivate = self._reconcile(
            current={}, state={"pending": {"corner": "weather"}})
        activate.assert_called_once_with(
            "weather", pip_mode="hidden", pip_rect=None, game="weather-game")
        renew.assert_not_called()
        deactivate.assert_not_called()


class TestYieldDriverDisplayEnv(unittest.TestCase):
    def test_run_control_defaults_display_to_99_when_unset(self):
        from docich import yield_driver
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "ctl.sh"
            script.write_text("#!/usr/bin/env bash\necho \"$DISPLAY\"\n", encoding="utf-8")
            with unittest.mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DISPLAY", None)
                os.environ.pop("DOCICH_DISPLAY", None)
                res = yield_driver.activate_yield("hanjuku-hero", script=str(script))
            self.assertTrue(res.ok)
            self.assertEqual(res.detail, ":99")

    def test_run_control_preserves_existing_display(self):
        from docich import yield_driver
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "ctl.sh"
            script.write_text("#!/usr/bin/env bash\necho \"$DISPLAY\"\n", encoding="utf-8")
            with unittest.mock.patch.dict(os.environ, {"DISPLAY": ":42"}, clear=False):
                res = yield_driver.activate_yield("hanjuku-hero", script=str(script))
            self.assertTrue(res.ok)
            self.assertEqual(res.detail, ":42")
