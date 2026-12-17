"""Browser contract for the compact Hanjuku battle overlay.

Chromium is optional in the full suite. Locally this renders the real overlay
with the exact machine JSON rows emitted by soren_corner_text and checks the
compact comparison, egg-use table, summon cards, and 320px sidebar overflow.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright.async_api")
from playwright.async_api import async_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "overlays" / "direct_broadcast_overlay.html"
STATE_ROUTE = "**/__soren_overlay/broadcast/state"


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def overlay_url():
    handler = partial(_QuietHandler, directory=str(OVERLAY.parent))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/{OVERLAY.name}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _egg(side, egg_type="カラフルエッグ", monster="ワラワラ", remaining=3):
    names = {5: "ドラゴン", 4: "ランプキン", 3: "ワラワラ", 2: "ピスク", 1: "コモド", 0: "エッグマン"}
    return {
        "side": side, "egg_type": egg_type, "egg_type_key": egg_type.replace("エッグ", ""),
        "egg_kind": "level_table", "egg_bonus": "春+1", "base_level": 2,
        "month": 3, "season": "春", "correction": 1, "season_active": True,
        "effective_level": 3, "remaining_uses": remaining, "initial_uses": 4,
        "max_uses": 4, "expected_monster": monster, "expected_candidates": [],
        "unknown_reason": None,
        "expected_stats": {"name": monster, "hp": 100, "attack": 22, "defense": 4,
                           "accuracy": 10, "speed": 5, "hp_scaled": False, "skills": []},
        "table": [{"remaining_uses": uses, "monster": names[uses], "candidates": [],
                   "possible": uses > 0, "current": uses == remaining, "note": None}
                  for uses in [5, 4, 3, 2, 1, 0]],
    }


def _monster(side, name="ワラワラ", hp=73):
    return {
        "side": side, "name": name, "hp": hp,
        "stats": {"name": name, "hp": 100, "attack": 22, "defense": 4,
                  "accuracy": 10, "speed": 5, "hp_scaled": False,
                  "skills": [
                      {"slot": 1, "name": "たたかう", "vs_monster": 22, "vs_general": 11,
                       "hits": 1, "all": False, "self_damage": False},
                      {"slot": 2, "name": "ほのお", "vs_monster": 30, "vs_general": 8,
                       "hits": 2, "all": True, "self_damage": False},
                  ]},
    }


def _json_line(prefix, value):
    return "  " + prefix + json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def battle_lines(*, egg_state="available", machine=True):
    egg_line = (
        "  卵落: 敵最大HP 226 + 味方最大HP 114 = 340 / 余り 5 / 条件 卵落>5"
        " / 予測 成立（ファバード 卵落6） / 敵卵 保有（静的能力） / 実際の落下 未確認"
        if egg_state == "available" else "  卵落: 対象外（敵に卵なし）"
    )
    lines = [
        "SOREN/CORNER: RETRO / hanjuku-hero / ACTIVE",
        "半熟英雄 / 最終観測・記録",
        "  第3話 / 所持金 500G",
        "  ゲーム内: 46年5月（最終観測）",
        "  兵力: 120名 / 停滞 3秒",
        "  将軍数: 10人（完全名簿）",
        "  半熟レベル: 2 / 半熟値: 4",
        "  現在収入: 30G",
        "  総賃金: 10G",
        "  占領記録 5城（現在の城数ではない）",
        "  保有: 本城",
        "  画面: battle / battle_menu",
        "  実入力: 30回 / 観測 2秒前（30回）",
        "  戦闘結果: 1勝 / 0敗",
        "  戦闘: 開始 1 / 終了 0 / 切り札確定 1",
        "  交戦HP: 敵 226（ギガメデス） / 我 114（しゅじんこう）",
        "  出撃: 成立 1 / 失敗 0",
        "  敵将軍: ギガメデス / 最大HP 226 / 戦闘 63 / 対抗 32%（召喚時）"
        " / 思考パターン 1 / エッグ カラフルエッグ / 卵補正 春+1 / 得意 卵"
        " / 初登場 5話 / 性格 不明 / 趣味 不明",
        "  味方将軍: しゅじんこう / 最大HP 114 / 戦闘 22 / 対抗 18%（召喚時）"
        " / 思考パターン 2 / エッグ ワンダーエッグ / 卵補正 0 / 得意 白兵"
        " / 初登場 1話 / 性格 不明 / 趣味 不明",
        egg_line,
        "  切り札: ファバード / ID 1 / 卵落 6 / 在庫 3 / 携行 1 / 使用可 / 予測 成立（6>5）",
        "  切り札: レクイエム / ID 8 / 卵落 3 / 在庫 1 / 携行 0 / 使用不可（未携行） / 予測 不成立（3>5）",
    ]
    if machine:
        lines += [
            _json_line("HANJUKU_EGG_JSON: ", _egg("enemy")),
            _json_line("HANJUKU_EGG_JSON: ", _egg("ally", "ワンダーエッグ", "ピスク", 2)),
            _json_line("HANJUKU_MONSTER_JSON: ", _monster("enemy")),
            _json_line("HANJUKU_MONSTER_JSON: ", _monster("ally", "ピスク", 41)),
        ]
    return lines


def _state(lines, *, prediction=False):
    now = time.time()
    ops_text = "ops ok\n" + "\n".join(f"health{i}" for i in range(30))
    if prediction:
        ops_text = "予想対象：テスト\n" + ops_text
    return {
        "gameGapEnabled": False, "version": 1, "updatedAt": now, "nextCorner": None,
        "speedrunTimer": None,
        "feeds": {
            "showStatusG": {"text": "\n".join(lines), "segments": [],
                            "lineCount": len(lines), "updatedAt": now},
            "showStatus": {"text": ops_text,
                           "segments": [], "lineCount": 31, "updatedAt": now},
            "improve": {"active": False, "logLines": [], "lineCount": 0,
                        "updatedAt": now, "logUpdatedAt": now},
        },
        "notifications": {"events": [], "generators": [], "work": {"active": False}},
        "topOverride": None,
    }


async def _open_overlay(browser, url, state):
    context = await browser.new_context(viewport={"width": 1280, "height": 720})
    page = await context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    async def fulfill(route):
        await route.fulfill(status=200, content_type="application/json",
                            body=json.dumps(state, ensure_ascii=False))

    await context.route(STATE_ROUTE, fulfill)
    await page.goto(url, wait_until="domcontentloaded")
    await page.wait_for_function("() => Boolean(window.__sorenBroadcastOverlayHealth)")
    return context, page, errors


@pytest.fixture(scope="module")
def browser_factory():
    async def run_test(callback):
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(
                    headless=True,
                    executable_path=os.environ.get("SOREN_CHROME_EXECUTABLE_PATH") or None,
                )
            except Exception as error:  # noqa: BLE001 - browser absence is environmental
                pytest.skip(f"Chromium unavailable: {error}")
            try:
                await callback(browser)
            finally:
                await browser.close()
    def runner(callback):
        asyncio.run(run_test(callback))
    return runner


async def _feed_fit(page, bottom_selector):
    return await page.evaluate(
        """(bottomSelector) => {
          const feedBottom = document.querySelector('#feed').getBoundingClientRect().bottom;
          const panel = document.querySelector('.hanjuku-battle-panel');
          const bottom = document.querySelector(bottomSelector);
          return {
            feedBottom,
            panelBottom: panel.getBoundingClientRect().bottom,
            bottom: bottom ? bottom.getBoundingClientRect().bottom : null,
          };
        }""", bottom_selector)


def _melee_lines():
    return [line for line in battle_lines()
            if not line.lstrip().startswith('HANJUKU_MONSTER_JSON:')]


def test_melee_battle_drop_cards_egg_table_and_feed_fit(overlay_url, browser_factory):
    async def check(browser):
        lines = _melee_lines()
        for prediction in (False, True):
            context, page, errors = await _open_overlay(
                browser, overlay_url, _state(lines, prediction=prediction))
            try:
                await page.wait_for_selector(".hanjuku-battle-panel")
                assert errors == []
                assert await page.locator(".hanjuku-battle-panel").count() == 1
                compare = await page.locator(".hanjuku-compare").inner_text()
                assert "ギガメデス" in compare and "しゅじんこう" in compare
                assert "最大HP" in compare and "卵補正" in compare and "得意" in compare
                assert "接: X≦44" in compare
                assert "壁: HPが4の倍数（現在114）" in compare
                eggdrop = await page.locator(".hanjuku-eggdrop").inner_text()
                assert "HP226+114=340" in eggdrop
                assert "余り5" in eggdrop and "卵落>5" in eggdrop
                assert "成立" in eggdrop
                assert await page.locator(".hanjuku-card-row").count() == 2
                card_table_text = await page.locator(".hanjuku-card-table").inner_text()
                assert "ファバード" in card_table_text
                assert "レクイエム" not in card_table_text
                assert "可否" not in card_table_text
                assert "判定" not in card_table_text
                assert await page.locator(".hanjuku-card-table .hbadge").count() == 0
                assert await page.locator(".hanjuku-egg-panel").count() == 2
                egg_panel_text = await page.locator(".hanjuku-egg-panel").all_inner_texts()
                assert all("カラフルエッグ" not in text and "ワンダーエッグ" not in text
                           for text in egg_panel_text)
                assert await page.locator(".hanjuku-use-compare td.current").count() == 2
                use_rows = await page.locator(".hanjuku-use-compare tbody tr th").all_inner_texts()
                assert use_rows == ["5", "4", "3", "2", "1", "0"]
                assert await page.locator(".hanjuku-monster-card").count() == 0
                widths = await page.evaluate(
                    """() => {
                      const panel = document.querySelector('.hanjuku-battle-panel');
                      const rows = [...panel.querySelectorAll('tr,.hanjuku-card-row,.hanjuku-egg-panel')];
                      return {
                        panel: [panel.scrollWidth, panel.clientWidth],
                        rows: rows.map((row) => [row.scrollWidth, row.clientWidth]),
                        battleMode: document.documentElement.dataset.hanjukuBattle,
                        summonMode: document.documentElement.dataset.hanjukuSummon,
                        fonts: {
                          card: getComputedStyle(panel.querySelector('.hanjuku-card-row:not(.head)')).fontSize,
                          eggdrop: getComputedStyle(panel.querySelector('.hanjuku-eggdrop-formula')).fontSize,
                          badge: getComputedStyle(panel.querySelector('.hanjuku-eggdrop-badge')).fontSize,
                          useTable: getComputedStyle(panel.querySelector('.hanjuku-use-compare tbody td')).fontSize,
                        },
                        eggdropLayout: (() => {
                          const badge = panel.querySelector('.hanjuku-eggdrop-badge').getBoundingClientRect();
                          const formula = panel.querySelector('.hanjuku-eggdrop-formula').getBoundingClientRect();
                          return {formulaTop: formula.top, badgeBottom: badge.bottom, formulaLeft: formula.left, badgeLeft: badge.left};
                        })(),
                      };
                    }"""
                )
                assert widths["battleMode"] == "1"
                assert widths["summonMode"] in ("", None)
                assert float(widths["fonts"]["card"].removesuffix('px')) >= 15
                assert float(widths["fonts"]["eggdrop"].removesuffix('px')) >= 13
                assert float(widths["fonts"]["badge"].removesuffix('px')) >= 14
                assert float(widths["fonts"]["useTable"].removesuffix('px')) >= 12
                assert widths["panel"][0] <= widths["panel"][1] + 1
                assert widths["eggdropLayout"]["formulaTop"] >= widths["eggdropLayout"]["badgeBottom"] - 1
                assert abs(widths["eggdropLayout"]["formulaLeft"] - widths["eggdropLayout"]["badgeLeft"]) <= 1
                assert all(scroll <= client + 1 for scroll, client in widths["rows"])
                fit = await _feed_fit(page, ".hanjuku-use-compare tbody tr:last-child")
                assert fit["panelBottom"] <= fit["feedBottom"] + 1
                assert fit["bottom"] <= fit["feedBottom"] + 1
            finally:
                await context.close()
    browser_factory(check)


def test_player_castle_defense_thought_override_is_marked(overlay_url, browser_factory):
    async def check(browser):
        lines = _melee_lines()
        enemy_at = next(i for i, line in enumerate(lines) if line.startswith('  敵将軍:'))
        ally_at = next(i for i, line in enumerate(lines) if line.startswith('  味方将軍:'))
        lines[enemy_at] += ' / 自城防衛'
        lines[ally_at] = lines[ally_at].replace('思考パターン 2', '思考パターン 3')
        context, page, errors = await _open_overlay(browser, overlay_url, _state(lines))
        try:
            await page.wait_for_selector(".hanjuku-thought-overridden")
            assert errors == []
            compare = await page.locator(".hanjuku-compare").inner_text()
            assert "接: X≦44" in compare
            assert "OW: 1" in compare
            assert "接壁: X≦44" in compare
            assert "または HPが4の倍数（現在114）" in compare
            assert await page.locator("td.hanjuku-thought-overridden").count() == 1
            ow_color = await page.locator(".hanjuku-thought-ow").evaluate(
                "el => getComputedStyle(el).color")
            assert ow_color != "rgb(227, 241, 248)"
        finally:
            await context.close()
    browser_factory(check)


def test_summon_details_survive_without_a_fresh_hp_panel_line(overlay_url, browser_factory):
    async def check(browser):
        lines = [line for line in battle_lines() if not line.startswith('  交戦HP:')]
        context, page, errors = await _open_overlay(browser, overlay_url, _state(lines))
        try:
            await page.wait_for_selector(".hanjuku-monster-card")
            assert errors == []
            assert await page.locator(".hanjuku-monster-card").count() == 2
            assert not await page.locator(".hanjuku-compare").is_visible()
            monster_text = await page.locator(".hanjuku-monster-grid").inner_text()
            assert "ワラワラ" in monster_text and "ピスク" in monster_text
            assert "攻22" in monster_text and "ほのお" in monster_text
            modes = await page.evaluate(
                """() => ({
                  battle: document.documentElement.dataset.hanjukuBattle,
                  summon: document.documentElement.dataset.hanjukuSummon,
                })"""
            )
            assert modes == {"battle": "1", "summon": "1"}
            fit = await _feed_fit(page, ".hanjuku-monster-card:last-child")
            assert fit["panelBottom"] <= fit["feedBottom"] + 1
            assert fit["bottom"] <= fit["feedBottom"] + 1
        finally:
            await context.close()
    browser_factory(check)


def _many_drop_card_lines():
    lines = _melee_lines()
    extras = [
        f"  切り札: 成立札{i} / ID {20 + i} / 卵落 9 / 在庫 1 / 携行 1 / 使用可 / 予測 成立（9>5）"
        for i in range(6)
    ]
    machine_at = next((i for i, line in enumerate(lines) if line.lstrip().startswith('HANJUKU_EGG_JSON:')), len(lines))
    return lines[:machine_at] + extras + lines[machine_at:]


def test_many_drop_cards_do_not_push_the_summon_table_outside_feed(overlay_url, browser_factory):
    async def check(browser):
        context, page, errors = await _open_overlay(
            browser, overlay_url, _state(_many_drop_card_lines(), prediction=True))
        try:
            await page.wait_for_selector(".hanjuku-use-compare")
            assert errors == []
            visible_rows = await page.evaluate(
                """() => [...document.querySelectorAll('.hanjuku-card-row')]
                  .filter(row => row.offsetParent !== null).length"""
            )
            assert visible_rows == 5  # header + four highest-priority droppers
            fit = await _feed_fit(page, ".hanjuku-use-compare tbody tr:last-child")
            assert fit["panelBottom"] <= fit["feedBottom"] + 1
            assert fit["bottom"] <= fit["feedBottom"] + 1
        finally:
            await context.close()
    browser_factory(check)


def test_single_general_side_stays_visible_in_a_summon_battle(overlay_url, browser_factory):
    async def check(browser):
        def without_monster_side(lines, side):
            return [line for line in lines
                    if not (line.lstrip().startswith('HANJUKU_MONSTER_JSON:')
                            and f'"side":"{side}"' in line)]

        cases = (
            # Ally is the summon, so the enemy general is the only general combatant.
            ('enemy', '敵', 'ギガメデス', 'しゅじんこう', 'ピスク'),
            # Enemy is the summon, so the ally general is the only general combatant.
            ('ally', '味方', 'しゅじんこう', 'ギガメデス', 'ワラワラ'),
        )
        for missing_side, label, general, hidden_general, monster in cases:
            lines = without_monster_side(battle_lines(), missing_side)
            context, page, errors = await _open_overlay(browser, overlay_url, _state(lines))
            try:
                await page.wait_for_selector(".hanjuku-monster-card")
                assert errors == []
                assert await page.locator(".hanjuku-monster-card").count() == 1
                monster_text = await page.locator(".hanjuku-monster-grid").inner_text()
                assert monster in monster_text
                assert await page.locator(".hanjuku-compare").is_visible()
                headers = await page.locator(".hanjuku-compare thead th").all_inner_texts()
                assert headers == ['項目', label]
                compare = await page.locator(".hanjuku-compare").inner_text()
                assert general in compare
                assert hidden_general not in compare
                assert "最大HP" in compare and "戦闘" in compare and "思考" in compare
                fit = await _feed_fit(page, ".hanjuku-compare tbody tr:last-child")
                assert fit["panelBottom"] <= fit["feedBottom"] + 1
                assert fit["bottom"] <= fit["feedBottom"] + 1
            finally:
                await context.close()
    browser_factory(check)


def test_summon_battle_prioritizes_monster_cards_inside_feed(overlay_url, browser_factory):
    async def check(browser):
        lines = battle_lines()
        for prediction in (False, True):
            context, page, errors = await _open_overlay(
                browser, overlay_url, _state(lines, prediction=prediction))
            try:
                await page.wait_for_selector(".hanjuku-monster-card")
                assert errors == []
                assert await page.locator(".hanjuku-monster-card").count() == 2
                assert await page.evaluate("document.documentElement.dataset.hanjukuSummon") == "1"
                panel_children = await page.locator(".hanjuku-battle-panel > *").evaluate_all(
                    "els => els.slice(0, 3).map(el => el.className)")
                assert any("hanjuku-monster-grid" in cls for cls in panel_children[:2])
                monster_text = await page.locator(".hanjuku-monster-grid").inner_text()
                assert "HP 73/100" in monster_text and "HP 41/100" in monster_text
                assert "攻22" in monster_text and "防4" in monster_text
                assert "命10" in monster_text and "速5" in monster_text
                assert "全体" in monster_text and "将11" in monster_text and "モ22" in monster_text
                hidden = await page.evaluate(
                    """() => Object.fromEntries(['.hanjuku-compare', '.hanjuku-eggdrop', '.hanjuku-card-table', '.hanjuku-egg-grid', '.hanjuku-use-compare']
                      .map(sel => {
                        const el = document.querySelector(sel);
                        return [sel, el ? getComputedStyle(el).display : 'absent'];
                      }))"""
                )
                assert hidden['.hanjuku-compare'] == 'absent'
                assert all(hidden[sel] == 'none' for sel in
                           ('.hanjuku-eggdrop', '.hanjuku-card-table', '.hanjuku-egg-grid', '.hanjuku-use-compare'))
                fit = await _feed_fit(page, ".hanjuku-monster-grid .hanjuku-monster-card:last-child")
                assert fit["panelBottom"] <= fit["feedBottom"] + 1
                assert fit["bottom"] <= fit["feedBottom"] + 1
            finally:
                await context.close()
    browser_factory(check)

def test_failed_overall_drop_prediction_hides_inventory_only_drop_cards(overlay_url, browser_factory):
    async def check(browser):
        lines = _melee_lines()
        egg_at = next(i for i, line in enumerate(lines) if line.startswith('  卵落:'))
        lines[egg_at] = (
            "  卵落: 敵最大HP 226 + 味方最大HP 114 = 340 / 余り 5 / 条件 卵落>5"
            " / 予測 不成立（携行札に卵落札なし） / 敵卵 保有（静的能力） / 実際の落下 未確認"
        )
        context, page, errors = await _open_overlay(browser, overlay_url, _state(lines))
        try:
            await page.wait_for_selector(".hanjuku-battle-panel")
            assert errors == []
            text = await page.locator(".hanjuku-eggdrop").inner_text()
            assert "不成立" in text
            assert await page.locator(".hanjuku-card-table").count() == 0
        finally:
            await context.close()
    browser_factory(check)


def test_no_egg_drop_state_is_a_neutral_badge_without_fake_prediction(overlay_url, browser_factory):
    async def check(browser):
        lines = battle_lines(egg_state="none", machine=False)
        context, page, errors = await _open_overlay(browser, overlay_url, _state(lines))
        try:
            await page.wait_for_selector(".hanjuku-battle-panel")
            assert errors == []
            assert await page.locator(".hanjuku-eggdrop.is-neutral").count() == 1
            text = await page.locator(".hanjuku-eggdrop").inner_text()
            assert "対象外" in text
            assert "成立（" not in text
            assert await page.locator(".hanjuku-card-table").count() == 0
            assert await page.locator(".hanjuku-use-compare").count() == 0
            assert await page.locator(".hanjuku-monster-card").count() == 0
        finally:
            await context.close()
    browser_factory(check)


def test_non_battle_hanjuku_keeps_ops_health_visible(overlay_url, browser_factory):
    async def check(browser):
        lines = [line for line in battle_lines(machine=False)
                 if not line.lstrip().startswith(("敵将軍:", "味方将軍:", "卵落:", "切り札:", "交戦HP:"))]
        context, page, errors = await _open_overlay(browser, overlay_url, _state(lines))
        try:
            await page.wait_for_selector(".hanjuku-card")
            assert errors == []
            assert await page.locator(".hanjuku-battle-panel").count() == 0
            mode = await page.evaluate("document.documentElement.dataset.hanjukuBattle")
            assert mode in ("", None)
            heights = await page.evaluate(
                """() => [
                  document.querySelector('.panel-g').getBoundingClientRect().height,
                  document.querySelector('.panel-s').getBoundingClientRect().height,
                ]"""
            )
            assert heights[1] > 100
        finally:
            await context.close()
    browser_factory(check)
