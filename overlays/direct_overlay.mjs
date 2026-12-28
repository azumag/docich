import fs from 'fs';
import path from 'path';
import { fileURLToPath, pathToFileURL } from 'url';
import { DIRECT_BROADCAST_STATE_ROUTE } from './direct_broadcast_overlay_state.mjs';
import { rewriteTwicaOverlayUrl } from './twica_overlay_proxy.mjs';
import { installTwicaLegacyOwner } from './twica_legacy_owner.mjs';


const OVERLAY_DIR = path.dirname(fileURLToPath(import.meta.url));
// Runtime-relative paths (tmp/state/*, strategy_versions/*) belong to the
// stream runtime repo, not to this docich checkout.  The wrapper exports
// SOREN_RUNTIME_REPO before node starts; callers may also inject it through
// the explicit env object.  The default matches the VM layout.
function runtimeRepoRoot(env = process.env) {
  const source = env && typeof env === 'object' ? env : process.env;
  // docich#8736 item7: source の既定が既に process.env なので、明示 env を
  // 渡されたときにホストの process.env へ再フォールバックしない。
  return path.resolve(String(
    source.SOREN_RUNTIME_REPO || source.DOCICH_RUNTIME_REPO
      || '/home/ubuntu/soren'
  ));
}
export const DIRECT_OVERLAY_IMPLEMENTATION_CONTRACT_VERSION = 1;
export const DIRECT_OVERLAY_ROUTE = '/__soren_overlay/event';
export const DIRECT_OVERLAY_ELEMENT_ID = 'soren-direct-stream-overlay-event';
export const DIRECT_STAGE_ELEMENT_ID = 'soren-direct-stream-stage';
const INLINE_BROADCAST_REFRESH_MS = 5000;
const inlineBroadcastRefreshTimers = new WeakMap();

function inlineBroadcastSignature(surfaces) {
  return surfaces.map((item) => {
    try {
      const stat = fs.statSync(item.htmlFile);
      return `${item.htmlFile}:${stat.mtimeMs}:${stat.size}`;
    } catch {
      return `${item.htmlFile}:missing`;
    }
  }).join('|');
}

function ensureInlineBroadcastTemplateRefresh(page, config, surfaces) {
  if (typeof page?.isClosed !== 'function' || typeof page?.once !== 'function') return;
  if (inlineBroadcastRefreshTimers.has(page)) return;
  let signature = inlineBroadcastSignature(surfaces);
  let refreshing = false;
  let timer = null;
  const stop = () => {
    if (timer) clearInterval(timer);
    inlineBroadcastRefreshTimers.delete(page);
  };
  timer = setInterval(async () => {
    if (page.isClosed()) {
      stop();
      return;
    }
    const nextSignature = inlineBroadcastSignature(surfaces);
    if (refreshing || nextSignature === signature) return;
    refreshing = true;
    try {
      const refreshed = await installInlineDirectBroadcastOverlay(page, config, { watch: false });
      if (refreshed) signature = nextSignature;
    } catch {
      // Fail-open: template refresh must never stop the active Soren91 game.
    } finally {
      refreshing = false;
    }
  }, INLINE_BROADCAST_REFRESH_MS);
  timer.unref?.();
  inlineBroadcastRefreshTimers.set(page, timer);
  page.once('close', stop);
}

export const DIRECT_OVERLAY_ROUTES = Object.freeze({
  broadcastSidebar: '/__soren_overlay/broadcast/sidebar',
  broadcastTop: '/__soren_overlay/broadcast/top',
  broadcastBottom: '/__soren_overlay/broadcast/bottom',
  broadcastGameGap: '/__soren_overlay/broadcast/game-gap',
  twica: '/__soren_overlay/twica',
  event: DIRECT_OVERLAY_ROUTE,
  stats: '/__soren_overlay/stats',
  ops: '/__soren_overlay/ops',
  improve: '/__soren_overlay/improve',
  wildcard: '/__soren_overlay/wildcard',
  avsync: '/__soren_overlay/av-sync',
});


export function directOverlayIdleHtml() {
  return '<!doctype html><meta charset="utf-8"><style>html,body{margin:0;background:transparent}</style>';
}


export function stripOverlaySelfRefresh(html) {
  return String(html ?? '')
    .replace(/<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*>/gi, '')
    .replace(/<script>\s*setTimeout\(\(\)\s*=>\s*location[.]reload\(\)\s*,\s*1000\s*\)\s*;?\s*<\/script>/gi, '');
}


function enabledValue(raw, fallback = '1') {
  return !['0', 'false', 'no', 'off'].includes(String(raw ?? fallback).trim().toLowerCase());
}


function parseStageSize(raw, fallback, label) {
  const value = String(raw || fallback).trim().toLowerCase();
  const match = value.match(/^(\d{2,5})x(\d{2,5})$/);
  if (!match) throw new Error(`${label} must use WIDTHxHEIGHT`);
  const width = Number(match[1]);
  const height = Number(match[2]);
  if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height)
      || width < 320 || height < 180 || width > 3840 || height > 2160
      || width % 2 || height % 2) {
    throw new Error(`${label} must use supported even dimensions`);
  }
  return { width, height };
}


function _legacyLoadDirectStageConfig(env = process.env, platform = process.platform) {
  const backend = String(env.SOREN_STREAM_BACKEND || 'ffmpeg').trim().toLowerCase();
  const eligible = platform === 'linux'
    && backend === 'ffmpeg'
    && enabledValue(env.SOREN_DIRECT_OVERLAY_ENABLED);
  if (!eligible) return { enabled: false, mode: 'fullscreen', elementId: DIRECT_STAGE_ELEMENT_ID };

  const mode = String(env.SOREN_DIRECT_STAGE_LAYOUT || 'dashboard').trim().toLowerCase();
  if (!['dashboard', 'fullscreen'].includes(mode)) {
    throw new Error('SOREN_DIRECT_STAGE_LAYOUT must be dashboard or fullscreen');
  }
  if (mode === 'fullscreen') return { enabled: false, mode, elementId: DIRECT_STAGE_ELEMENT_ID };

  const output = parseStageSize(
    env.SOREN_DIRECT_STREAM_SIZE,
    '1280x720',
    'SOREN_DIRECT_STREAM_SIZE',
  );
  const game = parseStageSize(
    env.SOREN_DIRECT_GAME_DISPLAY_SIZE,
    '960x540',
    'SOREN_DIRECT_GAME_DISPLAY_SIZE',
  );
  if (game.width * 9 !== game.height * 16) {
    throw new Error('SOREN_DIRECT_GAME_DISPLAY_SIZE must use a 16:9 aspect ratio');
  }
  if (game.width >= output.width || game.height > output.height) {
    throw new Error('SOREN_DIRECT_GAME_DISPLAY_SIZE must leave room inside the stream output');
  }
  const sidebarWidth = output.width - game.width;
  if (sidebarWidth < 256) {
    throw new Error('SOREN_DIRECT_GAME_DISPLAY_SIZE must leave at least 256px for dashboard data');
  }
  const gameTop = Math.floor((output.height - game.height) / 2);
  return {
    enabled: true,
    mode,
    elementId: DIRECT_STAGE_ELEMENT_ID,
    outputWidth: output.width,
    outputHeight: output.height,
    gameLeft: 0,
    gameTop,
    gameWidth: game.width,
    gameHeight: game.height,
    sidebarLeft: game.width,
    sidebarWidth,
    topRailHeight: gameTop,
    bottomRailTop: gameTop + game.height,
    bottomRailHeight: output.height - gameTop - game.height,
  };
}


// #3553: reuse the docich-owned multigame stage math when deployed. The
// existing game-local contract stays available while live VM acceptance is
// pending; never let a partial deployment break a running game or overlay.
let _docichStageConfig = null;
try {
  const docichStageFile = path.resolve(OVERLAY_DIR, 'direct_stage_config.mjs');
  const module = await import(pathToFileURL(docichStageFile).href);
  if (module.DIRECT_STAGE_CONTRACT_VERSION === 1
      && module.DIRECT_STAGE_ELEMENT_ID === DIRECT_STAGE_ELEMENT_ID
      && typeof module.loadDirectStageConfig === 'function') {
    _docichStageConfig = module.loadDirectStageConfig;
  }
} catch {
  // Fail open for standalone Soviet-game launch or damaged/incomplete deploy.
}

export function loadDirectStageConfig(env = process.env, platform = process.platform) {
  // Always enforce the proven local validation on explicit operator settings.
  const fallback = _legacyLoadDirectStageConfig(env, platform);
  if (_docichStageConfig) {
    try {
      const delegated = _docichStageConfig(env, platform);
      // Do not silently accept a changed game rectangle, rails, or opt-out.
      if (JSON.stringify(delegated) === JSON.stringify(fallback)) return delegated;
    } catch {
      // Rendering configuration is noncritical to the active game process.
    }
  }
  return fallback;
}


function sidebarSurfaceStyle(stage, naturalWidth, naturalHeight, placement, zIndex) {
  const gap = 8;
  const slotHeight = (stage.outputHeight - (gap * 3)) / 2;
  const scale = Math.min(
    (stage.sidebarWidth - (gap * 2)) / naturalWidth,
    slotHeight / naturalHeight,
  );
  const visualWidth = naturalWidth * scale;
  const visualHeight = naturalHeight * scale;
  const left = stage.sidebarLeft + ((stage.sidebarWidth - visualWidth) / 2);
  const top = placement === 'top' ? gap : stage.outputHeight - visualHeight - gap;
  return {
    left: `${Math.round(left)}px`,
    top: `${Math.round(top)}px`,
    width: `${naturalWidth}px`,
    height: `${naturalHeight}px`,
    transform: `scale(${scale.toFixed(4)})`,
    transformOrigin: 'top left',
    zIndex,
  };
}


function resolveRepoFile(raw, fallback, env = process.env) {
  const value = String(raw || fallback).trim();
  return path.isAbsolute(value) ? value : path.resolve(runtimeRepoRoot(env), value);
}


function surface(key, file, options = {}) {
  return {
    key,
    route: DIRECT_OVERLAY_ROUTES[key],
    elementId: `soren-direct-stream-overlay-${key}`,
    title: options.title || `Soren ${key} overlay`,
    htmlFile: file,
    srcUrl: options.srcUrl || '',
    upstreamUrl: options.upstreamUrl || '',
    visibility: options.visibility || 'always',
    visibilityStateFile: options.visibilityStateFile || '',
    suppressStateFile: options.suppressStateFile || '',
    pollMs: options.pollMs ?? 1000,
    region: options.region || '',
    style: options.style || {},
  };
}


function localSelectDirectOverlaySurfaces({stage,env,broadcastSurfaces,twicaSurface,definitions}) {
  const flagNames = {
    broadcastSidebar: 'SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED',
    broadcastTop: 'SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED',
    broadcastBottom: 'SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED',
    broadcastGameGap: 'SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED',
    event: 'SOREN_DIRECT_EVENT_OVERLAY_ENABLED',
    stats: 'SOREN_DIRECT_STATS_OVERLAY_ENABLED',
    ops: 'SOREN_DIRECT_OPS_OVERLAY_ENABLED',
    improve: 'SOREN_DIRECT_IMPROVE_OVERLAY_ENABLED',
    wildcard: 'SOREN_DIRECT_WILDCARD_OVERLAY_ENABLED',
    avsync: 'SOREN_DIRECT_AV_SYNC_OVERLAY_ENABLED',
    twica: 'SOREN_DIRECT_TWICA_OVERLAY_ENABLED',
  };
  // dashboard配信では既存のevent/stats/ops HTMLを直接縮小表示しない。
  // それらはread-only data sourceとしてbroadcast専用面へ取り込み、
  // fullscreen互換時だけ従来の個別surfaceをそのまま使う。
  // improve も同様に broadcast 側へ統合するため、dashboard では全画面
  // surface を張らない (改善中もゲーム画面を覆わない)。
  const useBroadcastSurface = stage.enabled
    && enabledValue(env.SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED)
    && broadcastSurfaces.length > 0;
  const candidates = useBroadcastSurface
    ? [...broadcastSurfaces, twicaSurface, ...definitions.filter((item) => ['wildcard', 'avsync'].includes(item.key))]
    : [...definitions, twicaSurface];
  const surfaces = candidates.filter((item) => enabledValue(env[flagNames[item.key]]));
  const broadcastEnabled = surfaces.some((item) => item.region === 'sidebar');
  return {surfaces,broadcastEnabled};
}

// #3553: the surface selection policy is owned by docich, while
// legacy SOREN_DIRECT_* env names and file/URL resolution stay compatible.
// Compare complete ordered descriptors before activating the shared result.
let docichSelectDirectOverlaySurfaces = null;
try {
  const moduleFile = path.resolve(OVERLAY_DIR, 'direct_overlay_surface_selection.mjs');
  const common = await import(pathToFileURL(moduleFile).href);
  if (common.DIRECT_OVERLAY_SURFACE_SELECTION_CONTRACT_VERSION === 1
      && typeof common.selectDirectOverlaySurfaces === 'function') {
    docichSelectDirectOverlaySurfaces = common.selectDirectOverlaySurfaces;
  }
} catch {
  // Standalone game or partially deployed docich must keep working.
}

function selectSorenOverlaySurfaces(input) {
  const local = localSelectDirectOverlaySurfaces(input);
  if (docichSelectDirectOverlaySurfaces) {
    try {
      const shared = docichSelectDirectOverlaySurfaces(input);
      if (shared && Array.isArray(shared.surfaces)
          && typeof shared.broadcastEnabled === 'boolean'
          && JSON.stringify(shared) === JSON.stringify(local)) {
        return shared;
      }
    } catch {
      // Invalid/missing shared policy must never stop a game or overlay.
    }
  }
  return local;
}



export function loadDirectOverlayConfig(env = process.env, platform = process.platform) {
  const resolveRuntimeFile = (raw, fallback) => resolveRepoFile(raw, fallback, env);
  const backend = String(env.SOREN_STREAM_BACKEND || 'ffmpeg').trim().toLowerCase();
  const wildcardStateFile = resolveRuntimeFile(
    env.WILDCARD_PARALLEL_STATUS_FILE,
    'tmp/state/wildcard_parallel_status.json',
  );
  const globalEnabled = platform === 'linux'
    && backend === 'ffmpeg'
    && enabledValue(env.SOREN_DIRECT_OVERLAY_ENABLED);
  let stage = loadDirectStageConfig(env, platform);
  const eventHtmlFile = resolveRuntimeFile(
    env.SOREN_DIRECT_OVERLAY_HTML_FILE || env.EVENT_OVERLAY_HTML_FILE,
    'tmp/state/event_overlay.html',
  );
  const statsHtmlFile = resolveRuntimeFile(
    env.SOREN_DIRECT_STATS_OVERLAY_HTML_FILE || env.STATUS_OVERLAY_HTML_FILE,
    'tmp/state/status_overlay.html',
  );
  const opsHtmlFile = resolveRuntimeFile(
    env.SOREN_DIRECT_OPS_OVERLAY_HTML_FILE || env.SHOW_STATUS_OVERLAY_HTML_FILE,
    'tmp/state/show_status_overlay.html',
  );
  const directStreamStatusFile = resolveRuntimeFile(
    env.SOREN_DIRECT_STREAM_STATUS_FILE,
    'tmp/state/direct_stream/status.json',
  );
  // Broadcast presentation is docich-owned; this checkout carries the
  // canonical template next to the runner modules.  Explicit operator
  // overrides always win, except that the historical runtime-repository
  // template path names a copy removed by the ownership migration.
  const overrideBroadcastTemplate = String(env.SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE || '').trim();
  const canonicalBroadcastTemplate = path.join(OVERLAY_DIR, 'direct_broadcast_overlay.html');
  const fileExists = (file) => {
    try {
      return fs.statSync(file).isFile();
    } catch {
      return false;
    }
  };
  const canonicalTemplateReady = fileExists(canonicalBroadcastTemplate);
  const overrideBroadcastFile = overrideBroadcastTemplate
    ? resolveRuntimeFile(overrideBroadcastTemplate, canonicalBroadcastTemplate)
    : '';
  const runtimeBroadcastTemplate = resolveRuntimeFile('', 'overlays/direct_broadcast_overlay.html');
  const legacyRuntimeOverride = path.normalize(overrideBroadcastFile) === path.normalize(runtimeBroadcastTemplate)
    && !fileExists(overrideBroadcastFile);
  let broadcastHtmlFile = '';
  if (overrideBroadcastTemplate) {
    if (legacyRuntimeOverride) {
      broadcastHtmlFile = canonicalTemplateReady ? canonicalBroadcastTemplate : '';
    } else {
      broadcastHtmlFile = overrideBroadcastFile;
    }
  } else if (canonicalTemplateReady) {
    broadcastHtmlFile = canonicalBroadcastTemplate;
  }
  if (!broadcastHtmlFile && stage.enabled) {
    // Shrinking the game without broadcast rails would leave empty space.
    // A damaged/partial installation keeps the fullscreen shape instead.
    stage = {...stage, enabled: false, mode: 'fullscreen'};
  }
  const improveStateFile = resolveRuntimeFile(
    env.IMPROVE_STATE_FILE,
    'tmp/state/improve_state.json',
  );
  const improveLogFile = resolveRuntimeFile(
    env.IMPROVE_AI_LOG_FILE,
    'tmp/debug/improve_ai.log',
  );
  const topOverrideFile = resolveRuntimeFile(
    env.BROADCAST_TOP_OVERRIDE_FILE,
    'tmp/state/broadcast_top_override.json',
  );
  const docichStateDir = path.join(
    path.resolve(String(env.DOCICH_ROOT || '/home/ubuntu/docich')),
    'run-soren-live',
  );
  const nethackLogFile = resolveRuntimeFile(
    env.SOREN_NETHACK_ACTION_LOG_FILE,
    path.join(docichStateDir, 'nethack', 'action_log.txt'),
  );
  const currentGameFile = resolveRuntimeFile(
    env.SOREN_CURRENT_GAME_FILE,
    path.join(docichStateDir, 'current_game'),
  );
  const twicaUpstreamUrl = env.SOREN_DIRECT_TWICA_OVERLAY_URL || '';
  const twicaProxyPort = parseInt(env.SOREN_DIRECT_TWICA_PROXY_PORT || '18080', 10);
  // TwiCa は X-Frame-Options: SAMEORIGIN を返すため、iframe 直埋めは Chromium に
  // 拒否される。同一オリジンのローカルプロキシ（XFO/CSP 除去・WebSocket 中継）経由で
  // 表示するため、srcUrl はプロキシ URL へ書き換え、元 URL は upstreamUrl に残す。
  const twicaOverlayUrl = twicaUpstreamUrl
    ? rewriteTwicaOverlayUrl(twicaUpstreamUrl, twicaProxyPort)
    : '';
  // Chromium/Xvfb can composite a transparent full-frame iframe as opaque black
  // above a WebGL canvas. Keep every broadcast surface outside the game rect.
  const broadcastSurfaces = broadcastHtmlFile ? [
    surface('broadcastSidebar', broadcastHtmlFile, {
      title: 'Soren direct broadcast sidebar',
      pollMs: 60000,
      region: 'sidebar',
      style: {
        left: `${stage.sidebarLeft || 960}px`, top: '0',
        width: `${stage.sidebarWidth || 320}px`,
        height: `${stage.outputHeight || 720}px`, zIndex: '2147483630',
      },
    }),
    surface('broadcastTop', broadcastHtmlFile, {
      title: 'Soren direct broadcast top rail',
      pollMs: 60000,
      region: 'top',
      style: {
        left: '0', top: '0', width: `${stage.gameWidth || 960}px`,
        height: `${stage.topRailHeight || 90}px`, zIndex: '2147483630',
      },
    }),
    surface('broadcastGameGap', broadcastHtmlFile, {
      title: 'Hanjuku observed details in measured padding',
      pollMs: 60000,
      region: 'game-gap',
      style: {left: '0', top: '90px', width: '960px', height: '540px', zIndex: '2147483630'},
    }),
    surface('broadcastBottom', broadcastHtmlFile, {
      title: 'Soren direct broadcast bottom rail',
      pollMs: 60000,
      region: 'bottom',
      style: {
        left: '0', top: `${stage.bottomRailTop || 630}px`,
        width: `${stage.gameWidth || 960}px`,
        height: `${stage.bottomRailHeight || 90}px`, zIndex: '2147483630',
      },
    }),
  ] : [];
  const twicaSurface = surface(
    'twica',
    '',
    {
      title: 'TwiCa overlay (external)',
      srcUrl: twicaOverlayUrl,
      upstreamUrl: twicaUpstreamUrl,
      // 透過背景の外部オーバーレイを最前面に配置する。
      // Xvfb の WebGL を黒く覆わないよう、ゲーム領域と独立した最前面 z-index を使う。
      style: {
        inset: '0', width: '100vw', height: '100vh', zIndex: '2147483645',
        // Keep TwiCa's viewport/scale and Y position; move its center from
        // 1/2 to 5/6 of the stream width (the center of the right-hand third).
        transform: 'translateX(calc(100vw / 3))',
      },
    },
  );
  const definitions = [
    surface(
      'event',
      eventHtmlFile,
      {
        title: 'Soren stream event overlay',
        style: stage.enabled ? {
          left: '0', top: '0', width: `${stage.gameWidth}px`,
          height: `${stage.outputHeight}px`, zIndex: '2147483647',
        } : {
          inset: '0', width: '100vw', height: '100vh', zIndex: '2147483647',
        },
      },
    ),
    surface(
      'stats',
      statsHtmlFile,
      {
        visibility: 'dashboard',
        suppressStateFile: wildcardStateFile,
        style: stage.enabled ? sidebarSurfaceStyle(
          stage, 560, 820, 'top', '2147483620',
        ) : {
          left: '8px', top: '150px', width: '560px', height: '820px',
          transform: 'scale(0.38)', transformOrigin: 'top left', zIndex: '2147483620',
        },
      },
    ),
    surface(
      'ops',
      opsHtmlFile,
      {
        visibility: 'dashboard',
        suppressStateFile: wildcardStateFile,
        style: stage.enabled ? sidebarSurfaceStyle(
          stage, 520, 980, 'bottom', '2147483621',
        ) : {
          right: '8px', top: '150px', width: '520px', height: '980px',
          transform: 'scale(0.34)', transformOrigin: 'top right', zIndex: '2147483621',
        },
      },
    ),
    surface(
      'improve',
      resolveRuntimeFile(
        env.SOREN_DIRECT_IMPROVE_OVERLAY_HTML_FILE || env.IMPROVE_OVERLAY_HTML_FILE,
        'tmp/state/improve_overlay.html',
      ),
      {
        visibility: 'improve',
        visibilityStateFile: resolveRuntimeFile(
          env.IMPROVE_STATE_FILE,
          'tmp/state/improve_state.json',
        ),
        suppressStateFile: wildcardStateFile,
        style: {
          inset: '0', width: '100vw', height: '100vh', zIndex: '2147483640',
        },
      },
    ),
    surface(
      'wildcard',
      resolveRuntimeFile(
        env.SOREN_DIRECT_WILDCARD_OVERLAY_HTML_FILE || env.WILDCARD_PARALLEL_HTML_FILE,
        'tmp/state/wildcard_parallel_overlay.html',
      ),
      {
        visibility: 'wildcard',
        visibilityStateFile: wildcardStateFile,
        style: {
          inset: '0', width: '100vw', height: '100vh', zIndex: '2147483642',
        },
      },
    ),
    surface(
      'avsync',
      resolveRuntimeFile(
        env.SOREN_DIRECT_AV_SYNC_OVERLAY_HTML_FILE,
        'tmp/state/direct_av_sync_probe.html',
      ),
      {
        title: 'Soren A/V sync acceptance probe',
        pollMs: 250,
        style: {
          left: '0', top: '0', width: '128px', height: '128px', zIndex: '2147483646',
        },
      },
    ),
  ];
  const {surfaces,broadcastEnabled} = selectSorenOverlaySurfaces({
    stage,env,broadcastSurfaces,twicaSurface,definitions,
  });
  const event = definitions[0];
  return {
    enabled: globalEnabled,
    backend,
    htmlFile: event.htmlFile,
    route: event.route,
    elementId: event.elementId,
    stage,
    surfaces,
    broadcast: broadcastEnabled ? {
      gameGapEnabled: surfaces.some(item=>item.key==='broadcastGameGap'),
      stateRoute: DIRECT_BROADCAST_STATE_ROUTE,
      sources: {
        eventHtmlFile,
        statsHtmlFile,
        opsHtmlFile,
        directStreamStatusFile,
        improveStateFile,
        improveLogFile,
        wildcardStateFile,
        topOverrideFile,
        nethackLogFile,
        currentGameFile,
      },
    } : null,
  };
}


// Place any browser game inside the same persistent broadcast game area used
// by sorengame. The surrounding status rails remain independent of the game,
// so future games only need to provide container/canvas selectors.
export async function installDirectGameStage(page, config, options = {}) {
  const stage = config?.stage || config;
  if (!stage?.enabled) return { stageMode: 'fullscreen' };
  const payload = {
    stage,
    containerSelector: options.containerSelector || '#unity-container',
    canvasSelector: options.canvasSelector || '#unity-canvas',
    drawBufferWidth: Number(options.drawBufferWidth || 0),
    drawBufferHeight: Number(options.drawBufferHeight || 0),
  };
  return page.evaluate(selectedGameStageDom, payload);
}

function applyDirectGameStageDom({ stage, containerSelector, canvasSelector, drawBufferWidth, drawBufferHeight }) {
    document.body.style.margin = '0';
    document.body.style.padding = '0';
    document.body.style.overflow = 'hidden';
    document.body.style.background = '#050914';
    document.documentElement.style.background = '#050914';
    for (const selector of ['#unity-footer', '#unity-loading-bar']) {
      const element = document.querySelector(selector);
      if (element) element.style.display = 'none';
    }

    document.getElementById(stage.elementId)?.remove();
    const stageElement = document.createElement('div');
    stageElement.id = stage.elementId;
    stageElement.setAttribute('aria-hidden', 'true');
    Object.assign(stageElement.style, {
      position: 'fixed', inset: '0', width: `${stage.outputWidth}px`,
      height: `${stage.outputHeight}px`, overflow: 'hidden', pointerEvents: 'none',
      zIndex: '2147483620', background: '#050914',
    });
    const panel = (style) => {
      const element = document.createElement('div');
      element.className = 'soren-stage-placeholder';
      Object.assign(element.style, { position: 'absolute', boxSizing: 'border-box', ...style, opacity: '0' });
      stageElement.appendChild(element);
    };
    panel({
      left: `${stage.sidebarLeft}px`, top: '0', width: `${stage.sidebarWidth}px`,
      height: `${stage.outputHeight}px`,
      background: 'linear-gradient(180deg, #07111f 0%, #030914 100%)',
      borderLeft: '1px solid rgba(56,189,248,.28)',
    });
    panel({
      left: '0', top: '0', width: `${stage.gameWidth}px`, height: `${stage.topRailHeight}px`,
      background: 'linear-gradient(180deg, #07111f 0%, #050b15 100%)',
      borderBottom: '1px solid rgba(56,189,248,.22)',
    });
    panel({
      left: '0', top: `${stage.bottomRailTop}px`, width: `${stage.gameWidth}px`,
      height: `${stage.bottomRailHeight}px`,
      background: 'linear-gradient(180deg, #050b15 0%, #07111f 100%)',
      borderTop: '1px solid rgba(56,189,248,.22)',
    });
    document.body.appendChild(stageElement);

    const container = document.querySelector(containerSelector);
    const canvas = document.querySelector(canvasSelector);
    if (!container || !canvas) throw new Error('game stage container/canvas not found');
    Object.assign(container.style, {
      position: 'fixed', left: `${stage.gameLeft}px`, top: `${stage.gameTop}px`,
      width: `${stage.gameWidth}px`, height: `${stage.gameHeight}px`,
      transform: 'none', overflow: 'hidden', zIndex: '2147483621',
      boxShadow: '0 0 0 1px rgba(148, 205, 255, .28)',
    });
    if (drawBufferWidth > 0 && drawBufferHeight > 0) {
      canvas.width = drawBufferWidth;
      canvas.height = drawBufferHeight;
    }
    Object.assign(canvas.style, {
      width: `${stage.gameWidth}px`, height: `${stage.gameHeight}px`,
      display: 'block', imageRendering: 'pixelated',
    });
    return {
      stageMode: stage.mode,
      gameLeft: stage.gameLeft,
      gameTop: stage.gameTop,
      gameWidth: stage.gameWidth,
      gameHeight: stage.gameHeight,
      canvasWidth: canvas.width,
      canvasHeight: canvas.height,
    };
}

// Playwright serializes this function into public game pages; closures would
// not survive page.evaluate. Use the docich-owned callback only when its
// full browser-serialized source matches this vetted local implementation.
let selectedGameStageDom = applyDirectGameStageDom;
let gameStageDomSource = 'soren-fallback';
try {
  const moduleFile = path.resolve(OVERLAY_DIR, 'direct_game_stage_dom.mjs');
  const common = await import(pathToFileURL(moduleFile).href);
  if (common.DIRECT_GAME_STAGE_DOM_CONTRACT_VERSION === 1
      && typeof common.applyDirectGameStageDom === 'function'
      && common.applyDirectGameStageDom.toString() === applyDirectGameStageDom.toString()) {
    selectedGameStageDom = common.applyDirectGameStageDom;
    gameStageDomSource = 'docich';
  }
} catch {
  // The Soviet game must still start on standalone and partial VM deploys.
}
export const DIRECT_GAME_STAGE_DOM_SOURCE = gameStageDomSource;



// Keep the blue stage backing hidden until the inline rails have rendered.
export async function revealStagePanels(page, config) {
  await page.evaluate(() => {
    for (const element of document.querySelectorAll('.soren-stage-placeholder')) {
      element.style.opacity = '1';
    }
  });
}


// Public game pages must not fetch VM-local overlay routes: Chromium will show
// a Local Network Access prompt on the live surface. Embed only the broadcast
// rails as srcdoc; their state is supplied through window.__sorenBroadcastState.
export async function installInlineDirectBroadcastOverlay(page, config, options = {}) {
  const surfaces = (config?.surfaces || []).filter((item) => item.region && item.htmlFile);
  if (!config?.enabled || !config?.broadcast || surfaces.length === 0) return false;
  const payload = surfaces.map((item) => ({
    key: item.key,
    elementId: item.elementId,
    title: item.title,
    region: item.region,
    style: item.style,
    html: fs.readFileSync(item.htmlFile, 'utf8'),
  }));
  await page.evaluate((items) => {
    for (const item of items) {
      document.getElementById(item.elementId)?.remove();
      const frame = document.createElement('iframe');
      frame.id = item.elementId;
      // yield PiP (PIP_HIDE_SELECTORS) が overlay 面を畳むための収束クラス。
      frame.className = 'soren-direct-overlay-surface';
      frame.title = item.title;
      frame.setAttribute('aria-hidden', 'true');
      frame.setAttribute('allowtransparency', 'true');
      frame.setAttribute('frameborder', '0');
      frame.dataset.sorenOverlayRegion = item.region;
      frame.dataset.sorenNeutralTheme = '1';
      Object.assign(frame.style, {
        position: 'fixed', border: '0', margin: '0', padding: '0',
        background: 'transparent', pointerEvents: 'none', ...item.style,
      });
      // The child shows only an observed padding card, never an empty game plane.
      if (item.region === 'game-gap') frame.style.display = 'none';
      frame.srcdoc = item.html;
      document.body.appendChild(frame);
    }
  }, payload);
  if (options.watch !== false) ensureInlineBroadcastTemplateRefresh(page, config, surfaces);
  return true;
}


function readState(file) {
  if (!file) return {};
  try {
    const value = JSON.parse(fs.readFileSync(file, 'utf8'));
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}


function wildcardActive(file) {
  const phase = String(readState(file).phase || '').toLowerCase();
  return ['generating', 'running'].includes(phase);
}


function localDirectOverlaySurfaceVisible(item) {
  if (!item || item.visibility === 'always') return true;
  if (item.visibility === 'dashboard') return !wildcardActive(item.suppressStateFile);
  if (item.visibility === 'wildcard') return wildcardActive(item.visibilityStateFile);
  if (item.visibility === 'improve') {
    if (wildcardActive(item.suppressStateFile)) return false;
    const state = readState(item.visibilityStateFile);
    return String(state.status || '').toLowerCase() === 'running';
  }
  return false;
}


// #3553: docich owns the shared read-only overlay visibility gate. Keep
// the local known-good decision as a fallback for standalone Soviet game
// launches and VM checkouts that have not deployed the docich module yet.
let docichDirectOverlaySurfaceVisible = null;
try {
  const moduleFile = path.resolve(OVERLAY_DIR, 'direct_overlay_visibility.mjs');
  const module = await import(pathToFileURL(moduleFile).href);
  if (module.DIRECT_OVERLAY_VISIBILITY_CONTRACT_VERSION === 1
      && typeof module.directOverlaySurfaceVisible === 'function') {
    docichDirectOverlaySurfaceVisible = module.directOverlaySurfaceVisible;
  }
} catch {
  // Never block the game or browser on missing/broken shared module.
}

export function directOverlaySurfaceVisible(item) {
  const localResult = localDirectOverlaySurfaceVisible(item);
  if (docichDirectOverlaySurfaceVisible) {
    try {
      const delegated = docichDirectOverlaySurfaceVisible(item);
      // Prevent bad/partially deployed logic from changing wildcard or
      // improvement presentation. A mismatching decision fails closed to
      // the established Soren result.
      if (typeof delegated === 'boolean' && delegated === localResult) {
        return delegated;
      }
    } catch {
      // A corrupt state file or module must not stop the live game.
    }
  }
  return localResult;
}


function overlayInstaller(surfaces) {
  if (window.top !== window) return;
  const idleHtml = '<!doctype html><meta charset="utf-8"><style>html,body{margin:0;background:transparent}</style>';
  const stripSelfRefresh = (html) => String(html ?? '')
    .replace(/<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*>/gi, '')
    .replace(/<script>\s*setTimeout\(\(\)\s*=>\s*location[.]reload\(\)\s*,\s*1000\s*\)\s*;?\s*<\/script>/gi, '');
  const install = () => {
    if (!document.body) return;
    for (const item of surfaces) {
      if (document.getElementById(item.elementId)) continue;
      const makeFrame = (index) => {
        const frame = document.createElement('iframe');
        frame.id = index === 0 ? item.elementId : `${item.elementId}-buffer`;
        // buffer 複製も同じ overlay 面なので、yield PiP の hide 対象クラスを揃える。
        frame.className = 'soren-direct-overlay-surface';
        frame.title = index === 0 ? item.title : `${item.title} buffer`;
        frame.setAttribute('aria-hidden', 'true');
        if (item.region) frame.dataset.sorenOverlayRegion = item.region;
        frame.setAttribute('allowtransparency', 'true');
        frame.setAttribute('frameborder', '0');
        Object.assign(frame.style, {
          position: 'fixed',
          border: '0',
          margin: '0',
          padding: '0',
          background: 'transparent',
          pointerEvents: 'none',
          opacity: index === 0 ? '1' : '0',
          visibility: index === 0 ? 'visible' : 'hidden',
          ...item.style,
        });
        if (item.region === 'game-gap') frame.style.display = 'none';
        document.body.appendChild(frame);
        return frame;
      };
      // 外部URL（TwiCa 等）は二重バッファにすると片方の CSS ロード失敗で
      // 素の HTML（スタイルなし・左上配置）が visible 側に表示され得るため、
      // バッファは作らず1フレームのみで直接 src を設定する。
      if (item.srcUrl) {
        const frame = makeFrame(0);
        frame.dataset.sorenExternalOverlay = '1';
        frame.src = item.srcUrl;
        continue;
      }
      const frames = [0, 1].map(makeFrame);
      let activeIndex = 0;
      let lastHtml = '';
      let pendingHtml = '';
      let generation = 0;
      const refresh = async () => {
        // 外部URLオーバーレイはポーリング不要（iframe 自身がロード済み）。
        if (item.srcUrl) return;
        try {
          const response = await fetch(item.route, { cache: 'no-store' });
          if (!response.ok) return;
          const html = stripSelfRefresh(await response.text());
          if (html === lastHtml || html === pendingHtml) return;
          pendingHtml = html;
          const requestGeneration = ++generation;
          const incomingIndex = 1 - activeIndex;
          const incoming = frames[incomingIndex];
          const outgoing = frames[activeIndex];
          incoming.addEventListener('load', () => {
            if (requestGeneration !== generation) return;
            incoming.style.visibility = 'visible';
            incoming.style.opacity = '1';
            outgoing.style.opacity = '0';
            outgoing.style.visibility = 'hidden';
            if (item.region === 'game-gap') outgoing.style.display = 'none';
            activeIndex = incomingIndex;
            lastHtml = html;
            pendingHtml = '';
            outgoing.srcdoc = idleHtml;
            console.warn(`[DIRECT-OVERLAY-POLL] ${item.key} ${html.includes('const events=') ? 'active' : 'idle'}`);
          }, { once: true });
          incoming.srcdoc = html;
        } catch {
          pendingHtml = '';
          // Retry on the next poll; overlay IO must never block game rendering.
        }
      };
      void refresh();
      setInterval(refresh, Math.max(100, Number(item.pollMs) || 1000));
    }
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', install, { once: true });
  } else {
    install();
  }
}


// #3553: the iframe frame/swap browser callback is docich-owned. Keep the
// last-known-good local source for standalone Soren startup and partial deploys.
// Playwright serializes callback source rather than closure variables, so the
// *exact function body* must match before using the docich copy.
let selectedBrowserOverlayInstaller = overlayInstaller;
let browserOverlayInstallerSource = 'soren-fallback';
try {
  const file = path.resolve(OVERLAY_DIR, 'browser_overlay_installer.mjs');
  const module = await import(pathToFileURL(file).href);
  if (module.BROWSER_OVERLAY_INSTALLER_CONTRACT_VERSION === 1
      && typeof module.overlayInstaller === 'function'
      && module.overlayInstaller.toString() === overlayInstaller.toString()) {
    selectedBrowserOverlayInstaller = module.overlayInstaller;
    browserOverlayInstallerSource = 'docich';
  }
} catch {
  // Do not block the live game/overlay when docich is missing or malformed.
}

// Read-only diagnostic for startup/contract tests; not a deployment assertion.
export const DIRECT_OVERLAY_BROWSER_INSTALLER_SOURCE = browserOverlayInstallerSource;


export async function installDirectOverlay(page, config) {
  if (!config.enabled) return false;
  // Real pages reconcile TwiCa from Node, not a captured addInitScript payload.
  // A navigation must not resurrect an old subscriber while common owns it.
  const managedPage = typeof page.once === 'function' && typeof page.isClosed === 'function';
  const twica = config.surfaces.find((item) => item.key === 'twica');
  const selected = managedPage ? config.surfaces.filter((item) => item.key !== 'twica') : config.surfaces;
  const payload = selected.map((item) => ({
    key: item.key,
    route: item.route,
    elementId: item.elementId,
    title: item.title,
    srcUrl: item.srcUrl || '',
    upstreamUrl: item.upstreamUrl || '',
    pollMs: item.pollMs,
    region: item.region,
    style: item.style,
  }));
  await page.addInitScript(selectedBrowserOverlayInstaller, payload);
  await page.evaluate(selectedBrowserOverlayInstaller, payload);
  if (managedPage) {
    const role = process.env.DOCICH_TWICA_LEGACY_ROLE
      || (process.env.SOREN_DIRECT_TWICA_PROXY_PORT === '18081' || (twica?.srcUrl && new URL(twica.srcUrl).port === '18081') ? 'shared' : 'game');
    await installTwicaLegacyOwner(page, twica, { role });
  }
  return true;
}
