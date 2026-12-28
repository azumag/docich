import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const server = await import(pathToFileURLLocal('shared_overlay_server.mjs'));
const entry = await import(pathToFileURLLocal('shared_overlay.mjs'));
const direct = await import(pathToFileURLLocal('direct_overlay.mjs'));
const twicaProxy = await import(pathToFileURLLocal('twica_overlay_proxy.mjs'));
const twicaOwner = await import(pathToFileURLLocal('twica_legacy_owner.mjs'));
const canonicalState = await import(pathToFileURLLocal('direct_broadcast_overlay_state.mjs'));

function pathToFileURLLocal(name) {
  return new URL(`../overlays/${name}`, import.meta.url).href;
}

const tempDirs = [];
after(() => {
  for (const dir of tempDirs.splice(0)) {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

function tmpEnv(extra = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'docich-shared-overlay-'));
  tempDirs.push(dir);
  return {
    dir,
    env: {
      SOREN_STREAM_BACKEND: 'ffmpeg',
      SOREN_DIRECT_OVERLAY_ENABLED: '1',
      SOREN_ACTIVE_GAME_CONTEXT_FILE: path.join(dir, 'missing-game-switch.json'),
      ...extra,
    },
  };
}

test('modules load without any soviet_now dependency', () => {
  for (const mod of [server, entry, direct, twicaProxy, twicaOwner]) {
    assert.ok(mod && typeof mod === 'object');
  }
  assert.equal(typeof server.loadSharedOverlayConfig, 'function');
  assert.equal(typeof server.createSharedOverlayServer, 'function');
  assert.equal(typeof entry.runSharedOverlay, 'function');
  assert.equal(typeof entry.loadPlaywrightChromium, 'function');
  assert.equal(typeof direct.loadDirectOverlayConfig, 'function');
  assert.equal(direct.DIRECT_OVERLAY_IMPLEMENTATION_CONTRACT_VERSION, 1);
  assert.equal(typeof twicaProxy.rewriteTwicaOverlayUrl, 'function');
  assert.equal(typeof twicaOwner.installTwicaLegacyOwner, 'function');
});

test('direct overlay backend follows the ffmpeg-only streaming default', () => {
  const config = direct.loadDirectOverlayConfig({}, 'linux');
  assert.equal(config.backend, 'ffmpeg');
  assert.equal(config.enabled, true);
  assert.equal(config.stage.mode, 'dashboard');
});

test('an explicit env object isolates runtime root resolution from process env', () => {
  const original = process.env.SOREN_RUNTIME_REPO;
  process.env.SOREN_RUNTIME_REPO = '/tmp/host-runtime-must-not-leak';
  try {
    const config = direct.loadDirectOverlayConfig({}, 'linux');
    assert.equal(
      config.broadcast.sources.eventHtmlFile,
      '/home/ubuntu/soren/tmp/state/event_overlay.html',
    );
  } finally {
    if (original === undefined) {
      delete process.env.SOREN_RUNTIME_REPO;
    } else {
      process.env.SOREN_RUNTIME_REPO = original;
    }
  }
});

test('loadSharedOverlayConfig keeps the production defaults and contract', () => {
  const { env } = tmpEnv();
  const config = server.loadSharedOverlayConfig(env, 'linux');
  assert.equal(config.kind, 'shared-overlay');
  assert.equal(config.host, '127.0.0.1');
  assert.equal(config.port, 8092);
  assert.equal(config.layout.width, 1280);
  assert.equal(config.layout.height, 720);
  assert.equal(config.direct.backend, 'ffmpeg');
  assert.equal(config.direct.stage.mode, 'dashboard');
  const keys = config.direct.surfaces.map((item) => item.key);
  for (const required of ['broadcastSidebar', 'broadcastTop', 'broadcastBottom', 'broadcastGameGap']) {
    assert.ok(keys.includes(required), `missing surface ${required}`);
  }
});

test('broadcast template resolves to the docich canonical html', () => {
  const { env } = tmpEnv();
  const config = direct.loadDirectOverlayConfig(env, 'linux');
  const sidebar = config.surfaces.find((item) => item.key === 'broadcastSidebar');
  assert.ok(sidebar.htmlFile.endsWith(path.join('overlays', 'direct_broadcast_overlay.html')));
  assert.ok(fs.existsSync(sidebar.htmlFile), sidebar.htmlFile);
});

test('legacy runtime broadcast template override resolves to the canonical html', () => {
  const fixture = tmpEnv();
  const baseline = direct.loadDirectOverlayConfig(fixture.env, 'linux');
  const canonical = baseline.surfaces.find((item) => item.key === 'broadcastSidebar').htmlFile;
  const runtimeEnv = { ...fixture.env, SOREN_RUNTIME_REPO: fixture.dir };
  for (const legacyOverride of [
    'overlays/direct_broadcast_overlay.html',
    path.join(fixture.dir, 'overlays', 'direct_broadcast_overlay.html'),
    `${fixture.dir}//overlays/direct_broadcast_overlay.html`,
  ]) {
    const config = direct.loadDirectOverlayConfig({
      ...runtimeEnv,
      SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE: legacyOverride,
    }, 'linux');
    assert.equal(
      config.surfaces.find((item) => item.key === 'broadcastSidebar').htmlFile,
      canonical,
    );
    assert.equal(
      config.broadcast.sources.eventHtmlFile,
      path.join(fixture.dir, 'tmp/state/event_overlay.html'),
    );
  }
  const custom = path.join(fixture.dir, 'custom-broadcast.html');
  fs.writeFileSync(custom, '<html></html>');
  const customConfig = direct.loadDirectOverlayConfig({
    ...runtimeEnv,
    SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE: custom,
  }, 'linux');
  assert.equal(
    customConfig.surfaces.find((item) => item.key === 'broadcastSidebar').htmlFile,
    custom,
  );
});
test('nethack broadcast sources default to the live docich state root', () => {
  const fixture = tmpEnv();
  fixture.env.DOCICH_ROOT = fixture.dir;
  const config = direct.loadDirectOverlayConfig(fixture.env, 'linux');
  assert.equal(
    config.broadcast.sources.nethackLogFile,
    path.join(fixture.dir, 'run-soren-live', 'nethack', 'action_log.txt'),
  );
  assert.equal(
    config.broadcast.sources.currentGameFile,
    path.join(fixture.dir, 'run-soren-live', 'current_game'),
  );
});

test('canonical broadcast state exposes the docich-only state shape', () => {
  const state = canonicalState.buildDirectBroadcastOverlayState({ sources: {} }, 0);
  assert.equal(state.version, canonicalState.DIRECT_BROADCAST_VERSION);
  assert.equal(Object.hasOwn(state, 'nextCorner'), true);
  assert.equal(Object.hasOwn(state, 'speedrunTimer'), true);
  assert.equal(Object.hasOwn(state, 'yieldPip'), true);
});

test('HTTP surface serves healthz, state and blank root on loopback', async () => {
  const { env, dir } = tmpEnv();
  const config = server.loadSharedOverlayConfig(env, 'linux');
  const httpServer = await server.startSharedOverlayServer(config, { port: 0 });
  try {
    const port = httpServer.address().port;
    const base = `http://127.0.0.1:${port}`;
    const health = await fetch(`${base}/healthz`);
    assert.equal(health.status, 200);
    const healthBody = await health.json();
    assert.equal(healthBody.ok, true);
    assert.equal(healthBody.service, 'shared-overlay');
    assert.equal(healthBody.ready, false);
    for (const flag of ['browserReady', 'windowReady', 'layoutReady', 'overlayReady']) {
      assert.equal(healthBody[flag], false);
    }
    assert.equal(healthBody.layout.width, 1280);
    const state = await fetch(`${base}/__soren_overlay/broadcast/state`);
    assert.equal(state.status, 200);
    const stateBody = await state.json();
    assert.equal(stateBody.version, 1);
    assert.equal(Object.hasOwn(stateBody, 'nextCorner'), true);
    assert.equal(Object.hasOwn(stateBody, 'speedrunTimer'), true);
    assert.ok(stateBody.feeds && stateBody.notifications);
    const root = await fetch(`${base}/`);
    assert.equal(root.status, 200);
    assert.match(await root.text(), /<html/);
    const missing = await fetch(`${base}/definitely-not-a-route`);
    assert.equal(missing.status, 404);
    const method = await fetch(`${base}/healthz`, { method: 'POST' });
    assert.equal(method.status, 405);
  } finally {
    await server.closeSharedOverlayServer(httpServer);
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('readiness flags stay separate until browser reports', async () => {
  const { env } = tmpEnv();
  const config = server.loadSharedOverlayConfig(env, 'linux');
  const httpServer = server.createSharedOverlayServer(config, { port: 0 });
  try {
    server.setSharedOverlayBrowserReady(httpServer, false);
    assert.equal(httpServer.sharedOverlayRuntime.browserReady, false);
    server.setSharedOverlayFramesReady(httpServer, true);
    assert.equal(httpServer.sharedOverlayRuntime.overlayReady, true);
    // A failed browser readiness update clears every derived flag.
    server.setSharedOverlayFramesReady(httpServer, true);
    server.setSharedOverlayBrowserReady(httpServer, true, {
      innerWidth: 1280, innerHeight: 720, outerWidth: 1280, outerHeight: 720,
      screenX: 0, screenY: 0, screenWidth: 1280, screenHeight: 720,
      stage: { left: 0, top: 0, width: 1280, height: 720 },
    });
    assert.equal(httpServer.sharedOverlayRuntime.windowReady, true);
    assert.equal(httpServer.sharedOverlayRuntime.overlayReady, true);
    server.setSharedOverlayBrowserReady(httpServer, false);
    assert.equal(httpServer.sharedOverlayRuntime.windowReady, false);
    assert.equal(httpServer.sharedOverlayRuntime.overlayReady, false);
  } finally {
    await server.closeSharedOverlayServer(httpServer);
  }
});

test('twica url rewrite keeps loopback proxy contract', () => {
  assert.equal(
    twicaProxy.rewriteTwicaOverlayUrl('https://twica.example/path?q=1', 18081),
    'http://127.0.0.1:18081/path?q=1',
  );
  assert.equal(twicaProxy.rewriteTwicaOverlayUrl('', 18081), '');
});

test('playwright resolver is exported and fails closed without installs', async () => {
  assert.equal(typeof entry.loadPlaywrightChromium, 'function');
  // In a checkout without node_modules this rejects; on the VM it resolves
  // the runtime repo's playwright. Either way it must not throw synchronously.
  try {
    const chromium = await entry.loadPlaywrightChromium({
      SOREN_RUNTIME_REPO: '/nonexistent-runtime-repo',
      DOCICH_ROOT: '/nonexistent-docich-root',
    });
    assert.ok(chromium, 'expected a chromium launcher or a rejection');
  } catch (error) {
    assert.match(String(error?.message || error), /playwright|Cannot find module/i);
  }
});
