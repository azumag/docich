// ADR 0009 段階 3: PiP スロット（sidebar / bottom-rail）のブラウザレイアウト回帰テスト。
//
// - 既定 OFF（yieldPip なし）ではスロットが display:none で、既存要素の
//   幾何が 1px も変わらないことを固定する。
// - pip 表示中は矩形の帯位置（最上段 or 最下段）にスロットが現れ、#feed
//   は帯の外へ押し出され、要素はかき消されず圧縮される。既定は右下帯。
// - bottom-rail PiP は右レールを圧縮せず、下レール右側に 9px の隙間を残す。
// - pip 解除後は既定レイアウトへ完全一致で戻る（残留ゼロ）。
//
// playwright は docich 本体の依存ではないため、解決できない環境では
// スキップする（静的契約は tests/test_broadcast_yield_pip.py が常時担保）。
import assert from 'node:assert/strict';
import test from 'node:test';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const TEMPLATE = path.join(ROOT, 'overlays', 'direct_broadcast_overlay.html');

async function loadChromium() {
  // ESM import は NODE_PATH を見ないため、CJS 解決（NODE_PATH 対応）も試す。
  // 実行環境に playwright があればブラウザ実測、無ければスキップ。
  const { createRequire } = await import('node:module');
  const require = createRequire(import.meta.url);
  for (const specifier of [process.env.DOCICH_NODE_PLAYWRIGHT, 'playwright'].filter(Boolean)) {
    try {
      const mod = require(specifier);
      if (mod?.chromium) return mod.chromium;
    } catch { /* try next */ }
    try {
      const mod = await import(specifier);
      if (mod?.chromium) return mod.chromium;
    } catch { /* try next */ }
  }
  return null;
}

const chromium = await loadChromium();

test('broadcast pip slot layout contract', { skip: !chromium }, async () => {
  const html = fs.readFileSync(TEMPLATE, 'utf8');
  const stateBody = (yieldPip) => JSON.stringify({
    version: 1, updatedAt: Math.floor(Date.now() / 1000), yieldPip,
    feeds: { showStatus: { text: '' } }, notifications: {},
  });
  const server = http.createServer((req, res) => {
    if (req.url.startsWith('/__soren_overlay/broadcast/state')) {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(stateBody(null));
      return;
    }
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end(html);
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
    const measure = () => page.evaluate(() => {
      const box = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { x: r.x, y: r.y, w: r.width, h: r.height };
      };
      return {
        sidebar: box(document.getElementById('broadcast-sidebar')),
        feed: box(document.getElementById('feed')),
        slotDisplay: getComputedStyle(document.getElementById('soren-pip-slot')).display,
        pipAttr: document.documentElement.dataset.sorenPip || null,
        pipPosAttr: document.documentElement.dataset.sorenPipPos || null,
        pipSlotAttr: document.documentElement.dataset.sorenPipSlot || null,
      };
    });

    // 状態注入はフラグ制御にする（fetch の差し替え・復元に依存しない）。
    await page.addInitScript(() => {
      const origFetch = window.fetch.bind(window);
      window.fetch = async (url, opts) => {
        const res = await origFetch(url, opts);
        if (window.__testPip && String(url).includes('/__soren_overlay/broadcast/state')) {
          const body = await res.json();
          body.yieldPip = { rect: window.__testPipRect || { w: 256, h: 144, x: 992, y: 560 } };
          return new Response(JSON.stringify(body), {
            status: 200, headers: { 'content-type': 'application/json' },
          });
        }
        return res;
      };
    });
    await page.goto(`http://127.0.0.1:${port}/overlay.html`);
    await page.waitForTimeout(1400);
    const before = await measure();

    // 既定 OFF: スロットはボックスを生成せず、レール幾何は現行値のまま。
    assert.equal(before.slotDisplay, 'none');
    assert.equal(before.pipAttr, null);
    assert.equal(before.pipPosAttr, null);
    assert.equal(before.pipSlotAttr, null);
    assert.deepEqual(before.sidebar, { x: 960, y: 0, w: 320, h: 720 });
    // 現行レイアウトの実測値（改修前と同一であることを固定する）。
    assert.deepEqual(before.feed, { x: 970, y: 8, w: 303, h: 680 });

    // pip 活性を注入して1サイクル待つ。
    await page.evaluate(() => { window.__testPip = true; });
    await page.waitForTimeout(1500);
    const pipOn = await measure();

    // 既定の右下帯: スロットはレール最下段に現れ、feed の下端は PiP 上端
    // y=560 から余白 16px を引いた y=544 に押し上げられる。
    assert.equal(pipOn.slotDisplay, 'block');
    assert.equal(pipOn.pipAttr, '1');
    assert.equal(pipOn.pipSlotAttr, 'sidebar');
    assert.ok(Math.abs(pipOn.feed.y + pipOn.feed.h - 544) <= 1, `feed 下端は 544 ±1px: ${pipOn.feed.y + pipOn.feed.h}`);
    assert.ok(pipOn.feed.h < before.feed.h, 'feed は縮む（消えない）');
    assert.ok(pipOn.feed.h > 0, 'feed は残る');
    assert.deepEqual(pipOn.sidebar, before.sidebar, 'レール自体は不変');

    // 上段帯（y=0 の矩形）でも帯の外へ押し出されることを確認する。
    await page.evaluate(() => { window.__testPipRect = { w: 320, h: 180, x: 960, y: 0 }; });
    await page.waitForTimeout(1500);
    const pipTop = await measure();
    assert.ok(Math.abs(pipTop.feed.y - 196) <= 1, `top band feed y=196 ±1px: ${pipTop.feed.y}`);
    assert.ok(pipTop.feed.h > 0, '上段帯でも feed は残る');
    await page.evaluate(() => { window.__testPipRect = { w: 320, h: 180, x: 960, y: 540 }; });
    await page.waitForTimeout(1500);
    const pipBottomAgain = await measure();
    assert.ok(Math.abs(pipBottomAgain.feed.y + pipBottomAgain.feed.h - 524) <= 1);

    // pip 解除で完全復元（残留ゼロ）。
    await page.evaluate(() => { window.__testPip = false; });
    await page.waitForTimeout(1500);
    const after = await measure();
    assert.deepEqual(after, before, 'pip 解除後は既定レイアウトと完全一致');
  } finally {
    await browser.close();
    server.close();
  }
});

test('broadcast pip slot compacts the right rail without clipping alerts', { skip: !chromium }, async () => {
  const html = fs.readFileSync(TEMPLATE, 'utf8');
  const nowSec = Math.floor(Date.now() / 1000);
  const hanjukuText = [
    'SOREN/CORNER: RETRO / hanjuku-hero / 進行中',
    '半熟英雄 / 最終観測・記録',
    '第10話 / 所持金 483G',
    'ゲーム内: 10年1月（最終観測）',
    '兵力: 100名 / 停滞 0秒',
    '将軍数: 32人（前月の完全名簿）',
    '半熟レベル: 14 / 半熟値: 3097',
    '現在収入: 795G',
    '総賃金: 113G',
    '占領記録 6城（累計）',
    `投影余白: side=left x=0 w=239 until=${nowSec + 20}`,
    '卵: どうし4回 / アテナ4回 / エストラゴン4回',
  ].join('\n');
  const opsText = [
    '━━━ SOREN OPS ━━━',
    '  HEALTH',
    '    ● Loop        STOPPED',
    '    ● Workers     6/8 DEGRADED  [█████████···]',
    '    ● Backend     FFMPEG LIVE  fps=20.0 speed=1.0 drop=2',
    '  AUDIO',
    '    ♪ Say         PLAYING',
    '  TWITCH',
    '    ● Chat        CONNECTED',
  ].join('\n');
  const stateBody = (pipOn) => JSON.stringify({
    version: 1,
    updatedAt: Math.floor(Date.now() / 1000),
    yieldPip: pipOn ? { rect: { w: 256, h: 144, x: 992, y: 560 } } : null,
    gameGapEnabled: true,
    feeds: {
      showStatusG: { text: hanjukuText, updatedAt: nowSec, lineCount: 10 },
      showStatus: { text: opsText, updatedAt: nowSec, lineCount: 8 },
      systemMetrics: {},
    },
    notifications: {},
  });
  const server = http.createServer((req, res) => {
    if (req.url.startsWith('/__soren_overlay/broadcast/state')) {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(stateBody(true));
      return;
    }
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end(html);
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
    await page.goto(`http://127.0.0.1:${port}/overlay.html`);
    await page.waitForTimeout(1600);
    const measure = () => page.evaluate(() => {
      const rect = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { y: r.y, h: r.height, bottom: r.bottom };
      };
      return {
        pip: document.documentElement.dataset.sorenPip || null,
        feed: rect('#feed'),
        panelG: rect('.panel-g'),
        panelS: rect('.panel-s'),
        hanjukuCard: rect('.hanjuku-card'),
        opsDash: rect('#feed-s .ops-dashboard'),
        opsDashClass: document.querySelector('#feed-s .ops-dashboard')?.className || '',
        opsAlertsHead: rect('#feed-s .ops-alerts-head'),
        alerts: [...document.querySelectorAll('#feed-s .ops-alert')].map((el) => {
          const r = el.getBoundingClientRect();
          return { y: r.y, h: r.height, bottom: r.bottom, text: el.textContent };
        }),
      };
    });
    const on = await measure();
    assert.equal(on.pip, '1');
    assert.ok(on.hanjukuCard && on.hanjukuCard.h > 0, 'hanjuku card is rendered');
    assert.ok(on.opsDash && on.alerts.length >= 2, 'ops alerts are rendered');
    // コンパクト化後も全要素が #feed 内に収まり、ATTENTION の各 alert が
    // PiP 帯や #feed 下端で見切れない（かき消し・はみ出しゼロ）。
    assert.ok(on.feed.bottom <= 544 + 1, `feed bottom stays above the PiP band: ${on.feed.bottom}`);
    assert.ok(on.hanjukuCard.bottom <= on.panelG.bottom + 1, 'hanjuku card fits its panel');
    assert.ok(on.panelS.bottom <= on.feed.bottom + 1, 'ops panel fits feed');
    assert.ok(on.opsDash.bottom <= on.panelS.bottom + 1, 'ops dashboard fits its panel');
    assert.ok(on.opsAlertsHead && on.opsAlertsHead.bottom <= on.opsDash.bottom + 1, 'alerts head visible');
    for (const alert of on.alerts) {
      assert.ok(alert.bottom <= on.opsDash.bottom + 1, `alert fits dashboard: ${alert.text}`);
      assert.ok(alert.bottom <= on.feed.bottom + 1, `alert not clipped by PiP band: ${alert.text}`);
    }
    // PiP でも余裕がある間はディスク使用率の sub 行を消さない。
    const diskSub = await page.evaluate(() => {
      const dash = document.querySelector('#feed-s .ops-dashboard');
      const sub = document.querySelector('#feed-s .dash-kpi-sub');
      return {
        dashClass: dash?.className || '',
        display: sub ? getComputedStyle(sub).display : null,
      };
    });
    if (!/\b(?:compact|micro)\b/.test(diskSub.dashClass)) {
      assert.notEqual(diskSub.display, 'none', 'disk sub remains visible when dashboard fits');
    }
    // 白兵戦・召喚戦の既存コンパクト規則を PiP 規則が大きく戻さない
    // （同じ内容の戦闘カードが PiP 表示で高くならない）。
    const battleCard = await page.evaluate(() => {
      const root = document.documentElement;
      const previousBattle = root.dataset.hanjukuBattle;
      const previousActive = root.dataset.hanjukuActive;
      root.dataset.hanjukuBattle = '1';
      root.dataset.hanjukuActive = '1';
      const wrap = document.createElement('div');
      wrap.style.cssText = 'position:fixed;left:0;top:0;width:303px;visibility:hidden;';
      wrap.innerHTML = '<div class="hanjuku-card">'
        + '<div class="hanjuku-head">半熟英雄</div>'
        + '<div class="hanjuku-period"><div class="hanjuku-chapter">第10話</div>'
        + '<div class="hanjuku-month">10年1月</div></div>'
        + '<div class="hanjuku-status">将軍を選択</div>'
        + '<div class="hanjuku-kpis"><div class="hanjuku-kpi">'
        + '<div class="hanjuku-label">兵力</div>'
        + '<div class="hanjuku-value hanjuku-troops">100名</div></div></div>'
        + '<div class="hanjuku-details"><div class="hanjuku-group">'
        + '<div class="hanjuku-group-title">戦況</div>'
        + '<div class="hanjuku-detail-row"><div class="hanjuku-detail-label">駐留</div>'
        + '<div class="hanjuku-castles">城</div></div></div>'
        + '<div class="hanjuku-records"><div class="hanjuku-castles">占領記録 6城</div>'
        + '<div class="hanjuku-orders">出撃 成立 1 / 失敗 0</div></div></div>'
        + '<div class="hanjuku-note">メモ</div></div>';
      document.body.appendChild(wrap);
      const card = wrap.firstElementChild;
      const pip = root.dataset.sorenPip;
      delete root.dataset.sorenPip;
      const withoutPip = card.getBoundingClientRect().height;
      root.dataset.sorenPip = pip || '1';
      const withPip = card.getBoundingClientRect().height;
      wrap.remove();
      if (previousBattle === undefined) delete root.dataset.hanjukuBattle;
      else root.dataset.hanjukuBattle = previousBattle;
      if (previousActive === undefined) delete root.dataset.hanjukuActive;
      else root.dataset.hanjukuActive = previousActive;
      root.dataset.sorenPip = pip || '1';
      return { withoutPip, withPip };
    });
    assert.ok(battleCard.withPip <= battleCard.withoutPip + 0.5,
      `PiP must not make a battle card taller: ${battleCard.withPip} > ${battleCard.withoutPip}`);
    // PiP 解除後は既定レイアウトへ戻る（コンパクト規則は data-soren-pip のみ）。
    await page.route('**/__soren_overlay/broadcast/state', (route) => {
      route.fulfill({ status: 200, contentType: 'application/json', body: stateBody(false) });
    });
    await page.reload();
    await page.waitForTimeout(1600);
    const off = await measure();
    assert.equal(off.pip, null);
    assert.ok(off.hanjukuCard.bottom <= off.panelG.bottom + 1, 'default hanjuku card layout intact');
  } finally {
    await browser.close();
    server.close();
  }
});

test('broadcast bottom-rail pip reserves live-status width without compressing the sidebar', { skip: !chromium }, async () => {
  const html = fs.readFileSync(TEMPLATE, 'utf8');
  const nowSec = Math.floor(Date.now() / 1000);
  let pipOn = false;
  const liveStatusText = [
    'Backend FFMPEG LIVE fps=20.0',
    'Game RUNNING',
    'LastDrop 0s',
  ].join('\n');
  const stateBody = () => JSON.stringify({
    version: 1,
    updatedAt: Math.floor(Date.now() / 1000),
    yieldPip: pipOn ? {
      rect: { w: 144, h: 81, x: 808, y: 635 },
      slot: 'bottom-rail',
    } : null,
    feeds: {
      showStatus: { text: liveStatusText, updatedAt: nowSec, lineCount: 3 },
      systemMetrics: {},
    },
    notifications: {},
  });
  const server = http.createServer((req, res) => {
    if (req.url.startsWith('/__soren_overlay/broadcast/state')) {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(stateBody());
      return;
    }
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end(html);
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
    const measure = () => page.evaluate(() => {
      const rectOf = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { x: r.x, y: r.y, w: r.width, h: r.height, right: r.right };
      };
      const rail = document.getElementById('bottom-rail');
      return {
        pip: document.documentElement.dataset.sorenPip || null,
        pipPos: document.documentElement.dataset.sorenPipPos || null,
        pipSlot: document.documentElement.dataset.sorenPipSlot || null,
        spacer: document.documentElement.style.getPropertyValue('--soren-pip-spacer') || null,
        railRightVar: document.documentElement.style.getPropertyValue('--soren-pip-rail-right') || null,
        paddingRight: getComputedStyle(rail).paddingRight,
        rail: rectOf(rail),
        grid: rectOf(document.getElementById('toast-grid')),
        toasts: [...document.querySelectorAll('#toast-grid .toast')].map(rectOf),
        feed: rectOf(document.getElementById('feed')),
      };
    });
    await page.goto(`http://127.0.0.1:${port}/overlay.html`);
    await page.waitForTimeout(1400);
    const before = await measure();
    assert.equal(before.pipSlot, null);
    assert.equal(before.paddingRight, '8px');
    assert.ok(Math.abs(before.grid.w - 944) <= 1, `default toast grid width: ${before.grid.w}`);
    assert.equal(before.toasts.length, 3);

    pipOn = true;
    await page.waitForTimeout(1500);
    const on = await measure();
    assert.equal(on.pip, null, 'bottom-rail PiP must not compress the sidebar');
    assert.equal(on.pipPos, null);
    assert.equal(on.spacer, null);
    assert.equal(on.pipSlot, 'bottom-rail');
    assert.equal(on.railRightVar, '161px');
    assert.equal(on.paddingRight, '161px');
    assert.ok(Math.abs(on.grid.w - 791) <= 1, `bottom-rail toast grid width: ${on.grid.w}`);
    assert.equal(on.toasts.length, 3);
    const expectedColumns = [8, 274, 540];
    on.toasts.forEach((toast, index) => {
      assert.ok(Math.abs(toast.x - expectedColumns[index]) <= 1,
        `toast ${index} x: ${toast.x}`);
      assert.ok(Math.abs(toast.w - 259) <= 1,
        `toast ${index} width: ${toast.w}`);
    });
    assert.ok(Math.abs((808 - on.toasts[2].right) - 9) <= 1,
      `third live-status card keeps a 9px gap before the PiP: ${808 - on.toasts[2].right}`);
    assert.deepEqual({ x: on.feed.x, y: on.feed.y, w: on.feed.w, h: on.feed.h },
      { x: before.feed.x, y: before.feed.y, w: before.feed.w, h: before.feed.h },
      'sidebar feed geometry is unchanged');

    // The same rule applies when only the bottom surface iframe is rendered.
    await page.evaluate(() => { document.documentElement.dataset.sorenRegion = 'bottom'; });
    const regionBottom = await measure();
    assert.equal(regionBottom.pipSlot, 'bottom-rail');
    assert.equal(regionBottom.paddingRight, '161px');
    assert.ok(Math.abs(regionBottom.grid.w - 791) <= 1,
      `region=bottom toast grid width: ${regionBottom.grid.w}`);

    await page.evaluate(() => { document.documentElement.dataset.sorenRegion = 'full'; });
    pipOn = false;
    await page.waitForTimeout(1500);
    const after = await measure();
    assert.equal(after.pipSlot, null);
    assert.equal(after.railRightVar, null);
    assert.equal(after.paddingRight, '8px');
    assert.ok(Math.abs(after.grid.w - 944) <= 1, `restored toast grid width: ${after.grid.w}`);
    assert.deepEqual({ x: after.feed.x, y: after.feed.y, w: after.feed.w, h: after.feed.h },
      { x: before.feed.x, y: before.feed.y, w: before.feed.w, h: before.feed.h });
  } finally {
    await browser.close();
    server.close();
  }
});
