"""ADR 0009 段階 3: PiP スロット（sidebar / bottom-rail）と pip_mode 連携の契約テスト。

1. state builder は yield 状態の pip_mode=show かつスロット対応矩形のみを
   payload に載せる（fail-closed。それ以外は null）。
2. overlay HTML は既定（PiP 属性なし）でスロットが display:none となり、
   既存レイアウトに一切影響しない（1px 回帰禁止）。
3. sidebar の pip 用 CSS ルールは html[data-soren-pip="1"] にゲートされ、
   かき消し禁止のためスロットは #feed の兄弟として縦に積まれる。
   bottom-rail は右レールを圧縮せず、専用属性で下レール右側だけを予約する。
"""
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "overlays" / "direct_broadcast_overlay_state.mjs"
TEMPLATE = ROOT / "overlays" / "direct_broadcast_overlay.html"


def build_state(sources: dict, now_ms: int, cwd: str, state_module: Path = STATE) -> dict:
    script = (
        "const m=await import(process.argv[1]);"
        "const s=m.buildDirectBroadcastOverlayState("
        "{sources:JSON.parse(process.argv[2])}, Number(process.argv[3]));"
        "console.log(JSON.stringify(s.yieldPip));"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script,
         state_module.as_uri(), json.dumps(sources), str(now_ms)],
        cwd=cwd, capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout or "null")


class YieldPipStateTest(unittest.TestCase):
    def setUp(self):
        if shutil.which("node") is None:
            self.skipTest("Node.js is not installed")
        self.tmp = tempfile.TemporaryDirectory(prefix="docich-yield-pip-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.yield_file = self.root / "broadcast_yield.json"

    def _write(self, payload):
        self.yield_file.write_text(json.dumps(payload), encoding="utf-8")

    def _yield_pip(self, now_ms):
        return build_state(
            {"broadcastYieldFile": str(self.yield_file)}, now_ms, self.tmp.name)

    def test_missing_file_is_null(self):
        self.assertIsNone(self._yield_pip(int(time.time() * 1000)))

    def test_valid_show_rect_is_carried(self):
        now = int(time.time())
        self._write({"active": True, "corner": "hanjuku-hero",
                     "pip_mode": "show", "pip_rect": "256x144@(992,560)",
                     "expires_at": now + 300})
        pip = self._yield_pip(now * 1000)
        self.assertEqual(pip, {
            "rect": {"w": 256, "h": 144, "x": 992, "y": 560},
            "slot": "sidebar",
        })

    def test_live_status_bottom_rail_rect_is_carried_with_slot(self):
        now = int(time.time())
        self._write({"active": True, "corner": "hanjuku-hero",
                     "pip_mode": "show", "pip_rect": "144x81@(808,635)",
                     "expires_at": now + 300})
        pip = self._yield_pip(now * 1000)
        self.assertEqual(pip, {
            "rect": {"w": 144, "h": 81, "x": 808, "y": 635},
            "slot": "bottom-rail",
        })

    def test_bottom_rail_boundary_rects_are_carried(self):
        now = int(time.time())
        for rect in ("120x60@(640,630)", "300x90@(660,630)"):
            with self.subTest(rect=rect):
                self._write({"active": True, "pip_mode": "show", "pip_rect": rect,
                             "expires_at": now + 300})
                self.assertEqual(self._yield_pip(now * 1000)["slot"], "bottom-rail")

    def test_bottom_rail_outside_bounds_is_null(self):
        now = int(time.time())
        for rect in ("144x81@(639,635)", "144x81@(817,635)",
                     "144x81@(808,629)", "144x81@(808,640)",
                     "119x81@(808,635)", "301x81@(650,635)",
                     "144x59@(808,635)", "144x91@(808,629)"):
            with self.subTest(rect=rect):
                self._write({"active": True, "pip_mode": "show", "pip_rect": rect,
                             "expires_at": now + 300})
                self.assertIsNone(self._yield_pip(now * 1000))

    def _copied_state_module(self, catalog_text):
        overlay_dir = Path(tempfile.mkdtemp(prefix="overlay-state-", dir=self.root))
        for name in ("direct_broadcast_overlay_state.mjs", "active_game_context.mjs"):
            shutil.copy2(ROOT / "overlays" / name, overlay_dir / name)
        if catalog_text is not None:
            (overlay_dir / "broadcast_pip_presets.json").write_text(
                catalog_text, encoding="utf-8")
        return overlay_dir / "direct_broadcast_overlay_state.mjs"

    def test_valid_catalog_next_to_copied_module_is_used(self):
        now = int(time.time())
        self._write({"active": True, "pip_mode": "show",
                     "pip_rect": "144x81@(808,635)", "expires_at": now + 300})
        module = self._copied_state_module(
            (ROOT / "overlays" / "broadcast_pip_presets.json").read_text(encoding="utf-8"))
        self.assertEqual(build_state(
            {"broadcastYieldFile": str(self.yield_file)}, now * 1000,
            self.tmp.name, module), {
                "rect": {"w": 144, "h": 81, "x": 808, "y": 635},
                "slot": "bottom-rail",
            })

    def test_missing_catalog_keeps_module_loadable_and_failcloses_yield_pip(self):
        now = int(time.time())
        self._write({"active": True, "pip_mode": "show",
                     "pip_rect": "144x81@(808,635)", "expires_at": now + 300})
        module = self._copied_state_module(None)
        self.assertIsNone(build_state(
            {"broadcastYieldFile": str(self.yield_file)}, now * 1000,
            self.tmp.name, module))

    def test_broken_catalog_keeps_module_loadable_and_failcloses_yield_pip(self):
        now = int(time.time())
        self._write({"active": True, "pip_mode": "show",
                     "pip_rect": "144x81@(808,635)", "expires_at": now + 300})
        missing_preset = json.loads(
            (ROOT / "overlays" / "broadcast_pip_presets.json").read_text(encoding="utf-8"))
        del missing_preset["presets"]["live_status"]
        cases = ("{broken", "{}", '{"schema":1}', json.dumps(missing_preset))
        for catalog_text in cases:
            with self.subTest(catalog_text=catalog_text):
                module = self._copied_state_module(catalog_text)
                self.assertIsNone(build_state(
                    {"broadcastYieldFile": str(self.yield_file)}, now * 1000,
                    self.tmp.name, module))

    def test_inactive_is_null(self):
        now = int(time.time())
        self._write({"active": False, "pip_mode": "show",
                     "pip_rect": "320x180@(960,540)", "expires_at": now + 300})
        self.assertIsNone(self._yield_pip(now * 1000))

    def test_expired_is_null(self):
        now = int(time.time())
        self._write({"active": True, "pip_mode": "show",
                     "pip_rect": "320x180@(960,540)", "expires_at": now - 1})
        self.assertIsNone(self._yield_pip(now * 1000))

    def test_hidden_is_null(self):
        now = int(time.time())
        self._write({"active": True, "pip_mode": "hidden",
                     "pip_rect": "320x180@(960,540)", "expires_at": now + 300})
        self.assertIsNone(self._yield_pip(now * 1000))

    def test_no_pip_keys_is_null(self):
        now = int(time.time())
        self._write({"active": True, "corner": "weather", "expires_at": now + 300})
        self.assertIsNone(self._yield_pip(now * 1000))

    def test_slot_incompatible_rects_are_null(self):
        # 要素をかき消し得る幾何は overlay 側でも拒否する（多重防御）。
        now = int(time.time())
        for rect in ("159x144@(992,560)", "321x144@(960,560)", "256x144@(959,560)",
                     "256x144@(1030,560)", "256x99@(992,560)", "256x401@(992,0)",
                     "256x144@(0,560)", "256x144@(992,300)", "256x144@(992,-1)",
                     "garbage", "256x144", "256x144@992"):
            with self.subTest(rect=rect):
                self._write({"active": True, "pip_mode": "show", "pip_rect": rect,
                             "expires_at": now + 300})
                self.assertIsNone(self._yield_pip(now * 1000))

    def test_broken_json_is_null(self):
        self.yield_file.write_text("{broken", encoding="utf-8")
        self.assertIsNone(self._yield_pip(int(time.time() * 1000)))

    def test_invalid_expires_is_null(self):
        # #7525: 欠損・非数値は fail-closed で非活性に倒す。破損した状態
        # ファイルが期限判定をすり抜けて恒久的に活性扱いされることを防ぐ。
        now = int(time.time())
        variants = [
            '{"active": true, "pip_mode": "show", "pip_rect": "320x180@(960,540)"}',
            '{"active": true, "pip_mode": "show", "pip_rect": "320x180@(960,540)", "expires_at": null}',
            '{"active": true, "pip_mode": "show", "pip_rect": "320x180@(960,540)", "expires_at": "9999999999"}',
            '{"active": true, "pip_mode": "show", "pip_rect": "320x180@(960,540)", "expires_at": 0}',
            '{"active": true, "pip_mode": "show", "pip_rect": "320x180@(960,540)", "expires_at": -100}',
        ]
        for text in variants:
            with self.subTest(text=text[:60]):
                self.yield_file.write_text(text, encoding="utf-8")
                self.assertIsNone(self._yield_pip(now * 1000))

    def test_height_variants_within_slot_bounds_pass(self):
        now = int(time.time())
        self._write({"active": True, "pip_mode": "show",
                     "pip_rect": "320x240@(960,480)", "expires_at": now + 300})
        pip = self._yield_pip(now * 1000)
        self.assertEqual(pip["rect"]["h"], 240)


class OverlayPipTemplateTest(unittest.TestCase):
    """HTML テンプレートの静的契約（既定 OFF 1px 回帰禁止とかき消し禁止）。"""

    def setUp(self):
        self.html = TEMPLATE.read_text(encoding="utf-8")

    def test_slot_is_first_child_of_sidebar(self):
        self.assertIn(
            '<aside id="broadcast-sidebar">\n'
            '    <div id="soren-pip-slot" aria-hidden="true"></div>\n'
            '    <div class="feed-head">',
            self.html,
        )

    def test_slot_is_display_none_by_default(self):
        # 既定ではボックスを生成しないためレイアウトは完全に不変。
        self.assertIn("#soren-pip-slot { display: none; }", self.html)

    def test_every_pip_geometry_rule_is_gated(self):
        # pip 用の表示ルールはすべて html[data-soren-pip="1"] にゲートされている。
        for line in self.html.splitlines():
            stripped = line.strip()
            if "#soren-pip-slot" in stripped and "display" in stripped and "{" in stripped:
                if stripped.startswith("#soren-pip-slot"):
                    continue  # 既定の display:none ルール
                self.assertTrue(
                    stripped.startswith('html[data-soren-pip="1"]'),
                    f"ungated pip rule: {stripped}",
                )

    def test_no_existing_rule_references_pip(self):
        # 既存の要素ルール（feed/sidebar/rail 等）が pip 属性を前提条件に
        # していないこと: pip は追加専用で、既定経路の宣言は無改変。
        import re
        for match in re.finditer(r"html\[data-soren-pip[^\]]*\][^{]*\{", self.html):
            selector = match.group(0)
            self.assertNotIn(".rail", selector)

    def test_render_pip_slot_wired_before_state_guard(self):
        # 状態が欠損しても pip を解除できるよう、render() の早い段階で呼ばれる。
        idx_render = self.html.index("function render() {")
        idx_call = self.html.index("renderPipSlot();", idx_render)
        idx_guard = self.html.index("if (!state) return;", idx_render)
        self.assertLess(idx_call, idx_guard)

    def test_render_pip_slot_clears_attribute_when_inactive(self):
        self.assertIn("delete root.dataset.sorenPip", self.html)
        self.assertIn("delete root.dataset.sorenPipPos", self.html)
        self.assertIn("delete root.dataset.sorenPipSlot", self.html)
        self.assertIn("removeProperty('--soren-pip-spacer')", self.html)
        self.assertIn("removeProperty('--soren-pip-rail-right')", self.html)

    def test_render_pip_slot_requires_freshness(self):
        # サーバ停止で状態が陳腐化したらスロットを畳む（fail-closed）。
        self.assertIn("state.updatedAt", self.html)
        self.assertIn("<= 10", self.html)

    def test_bottom_rail_css_reserves_right_padding_in_full_and_region_views(self):
        self.assertIn(
            'html[data-soren-pip-slot="bottom-rail"] #bottom-rail {\n'
            '  padding-right: var(--soren-pip-rail-right, 8px) !important;\n'
            '}',
            self.html,
        )

    def test_bottom_rail_branch_does_not_compress_sidebar(self):
        start = self.html.index("if (slot === 'bottom-rail') {")
        end = self.html.index("if (slot !== 'sidebar') return;", start)
        branch = self.html[start:end]
        self.assertIn("root.dataset.sorenPipSlot = 'bottom-rail'", branch)
        self.assertIn("--soren-pip-rail-right", branch)
        self.assertIn("960 - (rect.x - 9)", branch)
        self.assertNotIn("root.dataset.sorenPip =", branch)
        self.assertNotIn("root.dataset.sorenPipPos =", branch)
        self.assertNotIn("--soren-pip-spacer", branch)

    def test_sidebar_branch_marks_slot_and_legacy_payload_still_infers_sidebar(self):
        self.assertIn("root.dataset.sorenPipSlot = 'sidebar'", self.html)
        self.assertIn("rect.x >= 960 && rect.x + rect.w <= 1280", self.html)

    def test_slot_height_derives_from_rect(self):
        # スロット高は rect の帯から 16px 余白を足し、レール padding を引いた値。
        self.assertIn("rect.y + rect.h + PIP_SLOT_GAP - 8", self.html)
        self.assertIn("720 - 7 - (rect.y - PIP_SLOT_GAP)", self.html)

    def test_pip_compact_rules_are_present_and_gated(self):
        # PiP 表示中だけ右レールをコンパクト化する CSS/JS が data-soren-pip に
        # ゲートされている（既定 OFF のレイアウトは 1px も変えない）。
        self.assertIn('html[data-soren-pip="1"] .ops-dashboard,', self.html)
        self.assertIn('html[data-soren-pip="1"] .hanjuku-card', self.html)
        self.assertIn("document.documentElement.dataset.sorenPip === '1'", self.html)
        for marker in (
            'html[data-soren-pip="1"] #feed { gap: 4px; }',
            'html[data-soren-pip="1"] #next-corner {',
            'html[data-soren-pip="1"] #prediction-round {',
        ):
            self.assertIn(marker, self.html)
        # PiP でも空きがある間はディスク使用率 sub を消さない（compact/micro の
        # 既存規則にだけ委ねる）。
        self.assertNotIn('html[data-soren-pip="1"] .ops-dashboard .dash-kpi-sub', self.html)
        # 戦闘カードの既存コンパクト規則を PiP 規則が上書きしない。
        self.assertIn(
            'html[data-soren-pip="1"][data-hanjuku-battle="1"] .hanjuku-chapter',
            self.html,
        )


if __name__ == "__main__":
    unittest.main()
