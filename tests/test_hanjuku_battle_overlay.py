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


def _state(lines):
    now = time.time()
    return {
        "gameGapEnabled": False, "version": 1, "updatedAt": now, "nextCorner": None,
        "speedrunTimer": None,
        "feeds": {
            "showStatusG": {"text": "\n".join(lines), "segments": [],
                            "lineCount": len(lines), "updatedAt": now},
            "showStatus": {"text": "ops ok\n" + "\n".join(f"health{i}" for i in range(30)),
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


def test_compact_battle_egg_table_summon_cards_and_sidebar_fit(overlay_url, browser_factory):
    async def check(browser):
        context, page, errors = await _open_overlay(browser, overlay_url, _state(battle_lines()))
        try:
            await page.wait_for_selector(".hanjuku-battle-panel")
            assert errors == []
            assert await page.locator(".hanjuku-battle-panel").count() == 1
            compare = await page.locator(".hanjuku-compare").inner_text()
            assert "ギガメデス" in compare and "しゅじんこう" in compare
            assert "最大HP" in compare and "卵補正" in compare and "得意" in compare
            eggdrop = await page.locator(".hanjuku-eggdrop").inner_text()
            assert "HP226+114=340" in eggdrop
            assert "余り5" in eggdrop and "卵落>5" in eggdrop
            assert "成立" in eggdrop
            assert await page.locator(".hanjuku-card-row").count() == 2
            card_table_text = await page.locator(".hanjuku-card-table").inner_text()
            assert "ファバード" in card_table_text
            assert "レクイエム" not in card_table_text
            assert await page.locator(".hanjuku-card-table .hbadge.is-good").count() >= 2
            assert await page.locator(".hanjuku-card-table .hbadge.is-bad").count() == 0
            assert await page.locator(".hanjuku-egg-panel").count() == 2
            assert await page.locator(".hanjuku-use-compare td.current").count() == 2
            rows = await page.locator(".hanjuku-use-compare tbody tr").all_inner_texts()
            assert len(rows) == 6
            assert rows[2].split()[0] == "3"  # enemy remaining use is highlighted
            assert rows[3].split()[0] == "2"  # ally remaining use is highlighted
            assert await page.locator(".hanjuku-monster-card").count() == 2
            monster_text = await page.locator(".hanjuku-monster-grid").inner_text()
            assert "HP 73/100" in monster_text and "HP 41/100" in monster_text
            assert "全体" in monster_text and "将11" in monster_text and "モ22" in monster_text
            widths = await page.evaluate(
                """() => {
                  const panel = document.querySelector('.hanjuku-battle-panel');
                  const rows = [...panel.querySelectorAll('tr,.hanjuku-card-row,.hanjuku-egg-panel,.hanjuku-monster-card')];
                  return {
                    panel: [panel.scrollWidth, panel.clientWidth],
                    rows: rows.map((row) => [row.scrollWidth, row.clientWidth]),
                    battleBottom: panel.getBoundingClientRect().bottom,
                    gameBottom: document.querySelector('.panel-g').getBoundingClientRect().bottom,
                    battleMode: document.documentElement.dataset.hanjukuBattle,
                    fonts: {
                      card: getComputedStyle(panel.querySelector('.hanjuku-card-row:not(.head)')).fontSize,
                      eggdrop: getComputedStyle(panel.querySelector('.hanjuku-eggdrop-formula')).fontSize,
                      badge: getComputedStyle(panel.querySelector('.hanjuku-eggdrop-badge')).fontSize,
                      useTable: getComputedStyle(panel.querySelector('.hanjuku-use-compare tbody td')).fontSize,
                    },
                    eggPanelWidth: panel.querySelector('.hanjuku-egg-panel').getBoundingClientRect().width,
                    panelWidth: panel.getBoundingClientRect().width,
                  };
                }"""
            )
            assert widths["battleMode"] == "1"
            assert all(float(widths["fonts"][key].removesuffix('px')) >= 11 for key in ("card", "eggdrop", "badge", "useTable"))
            assert widths["eggPanelWidth"] >= widths["panelWidth"] * 0.9
            assert widths["panel"][0] <= widths["panel"][1] + 1
            assert all(scroll <= client + 1 for scroll, client in widths["rows"])
            assert widths["battleBottom"] <= widths["gameBottom"] + 1
        finally:
            await context.close()
    browser_factory(check)


def test_no_egg_drop_state_is_a_neutral_badge_without_fake_prediction(overlay_url, browser_factory):
    async def check(browser):
        lines = [line for line in battle_lines(egg_state="none", machine=False)
                 if "ファバード / ID 1" not in line]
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
