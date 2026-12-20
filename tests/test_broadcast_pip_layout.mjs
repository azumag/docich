// ADR 0009 段階 3: 右レール PiP スロットのブラウザレイアウト回帰テスト。
//
// - 既定 OFF（yieldPip なし）ではスロットが display:none で、既存要素の
//   幾何が 1px も変わらないことを固定する。
// - pip 表示中は矩形の帯位置（最上段 or 最下段）にスロットが現れ、#feed
//   は帯の外へ押し出され、要素はかき消されず圧縮される。既定は右下帯。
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
  const nowSec = Math.floor(Date.now() / 1000);
  const stateBody = (yieldPip) => JSON.stringify({
    version: 1, updatedAt: nowSec, yieldPip,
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
    assert.ok(Math.abs(pipBottomAgain.feed.y + pipBottomAgain.feed.h - 540) <= 1);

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
