import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

import { normalizeActiveGameContext } from './active_game_context.mjs';


export const DIRECT_BROADCAST_STATE_ROUTE = '/__soren_overlay/broadcast/state';
export const DIRECT_BROADCAST_VERSION = 1;
const DEFAULT_PAPER_IMPROVE_STATE_FILE = '/home/ubuntu/docich/run-soren-live/trading/paper_improve_status.json';
const PAPER_IMPROVE_TERMINAL_VISIBLE_SEC = 120;
const DEFAULT_DOCICH_ROOT = String(process.env.DOCICH_ROOT || '/home/ubuntu/docich');
// docich's corner rotation decides the next corner before it is due and
// publishes one bounded record next to its ledger (seed/slot/UUIDs stay out).
const DEFAULT_NEXT_CORNER_FILE = `${DEFAULT_DOCICH_ROOT}/run-soren-live/next_corner.json`;
const NEXT_CORNER_SCHEMA = 1;
const NEXT_CORNER_MAX_AGE_SEC = 600;
const NEXT_CORNER_DUE_GRACE_SEC = 900;
// ADR 0009 段階 3: broadcast yield の PiP スロット。soviet_now#1078/#1081 の
// 状態ファイルを読み、pip_mode=show かつカタログのスロット対応矩形のときだけ
// payload に載せる。カタログが欠損・破損していてもこのモジュール自体は
// 読み込めるようにし、yieldPip だけを null に倒す（fail-closed。legacy
// fallback へ誤って落とさない）。
const DEFAULT_BROADCAST_YIELD_FILE = '/home/ubuntu/soren/tmp/state/broadcast_yield.json';
const PIP_RECT_RE = /^\s*(\d+)\s*x\s*(\d+)\s*@\s*\(?\s*(-?\d+)\s*,\s*(-?\d+)\s*\)?\s*$/;
const OVERLAY_DIR = path.dirname(fileURLToPath(import.meta.url));
const PIP_CATALOG_FILE = path.resolve(OVERLAY_DIR, 'broadcast_pip_presets.json');
const PIP_CATALOG = loadPipCatalog();
// The speedrun timer is written by docich's rta hook while the corner runs.
// Its path mirrors next_corner.json so Soren needs no server change.
export const DEFAULT_GAME_SWITCH_FILE = `${DEFAULT_DOCICH_ROOT}/run-soren-live/game_switch.json`;
const DEFAULT_CURRENT_GAME_FILE = `${DEFAULT_DOCICH_ROOT}/run-soren-live/current_game`;
const DEFAULT_NETHACK_ACTION_LOG_FILE = `${DEFAULT_DOCICH_ROOT}/run-soren-live/nethack/action_log.txt`;
export const DEFAULT_SPEEDRUN_TIMER_FILE = `${DEFAULT_DOCICH_ROOT}/run-soren-live/speedrun/hanjuku-speedrun/timer.json`;
export const SPEEDRUN_TIMER_SCHEMA = 1;
export const SPEEDRUN_TIMER_GAME = 'hanjuku-speedrun';
export const SPEEDRUN_TIMER_STATUSES = Object.freeze(['pending', 'running', 'finished', 'dnf']);
export const SPEEDRUN_TIMER_MAX_SPLITS = 12;
// A live timer that has not observed the game for 30s is frozen on screen;
// a finished one returns the rail to the 4-line summary after 10 minutes.
export const SPEEDRUN_TIMER_STALE_MS = 30 * 1000;
export const SPEEDRUN_TIMER_TTL_MS = 10 * 60 * 1000;
const SPEEDRUN_VERDICTS = new Set(['gold', 'blue', 'red', 'white']);
// finish() records the total verdict itself (gold = new PB, red = slower).
const SPEEDRUN_TOTAL_VERDICTS = new Set(['gold', 'red', 'white']);
const DEFAULT_AB_STATE_FILE = 'tmp/state/ab_state.json';
const DEFAULT_AB_GAMES_FILE = 'tmp/state/ab_games.jsonl';
const DEFAULT_ROLLING_SCORES_FILE = 'tmp/state/rolling_scores.json';
const AB_COMPARISON_KEEP = 100;
const MIN_MATURE_GAMES = 12;
const RANK_LCB_Z = 1.28;
const RANK_WEIGHT_P50 = 0.55;
const RANK_WEIGHT_P25 = 0.30;
const RANK_WEIGHT_LCB = 0.15;


function readUtf8(file) {
  try {
    return fs.readFileSync(file, 'utf8');
  } catch {
    return '';
  }
}


function noticeText(value, limit) {
  return String(value ?? '')
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, limit);
}


// Advance notice for the next rolling-rotation corner. The card stays visible
// while Soren runs a 48-game prediction: the corner is still the next one, but
// the corner boundary waits for the prediction, so the planned clock is only
// provisional (the page marks it "予想中" and shows the remaining games). A
// short post-corner "prediction-pending" hold lets the next prediction start
// before another clock is promised; it displays 予想開始待ち. A stale record,
// an unknown hold, or a passed time without a hold is still dropped.
function nextCornerNotice(file, nowSec) {
  const state = readJson(file);
  if (!state || state.schema !== NEXT_CORNER_SCHEMA) return null;
  const hold = state.hold === null || state.hold === undefined || state.hold === ''
    ? null
    : state.hold;
  if (hold !== null && hold !== 'prediction' && hold !== 'prediction-pending') return null;
  const corner = noticeText(state.corner, 64);
  const label = noticeText(state.label, 40);
  const when = noticeText(state.when, 14);
  if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(corner) || !label || !when) return null;
  const dueAt = Number(state.due_at);
  const updatedAt = Number(state.updated_at);
  if (!Number.isFinite(dueAt) || !Number.isFinite(updatedAt)) return null;
  const remainingValue = state.remaining_games;
  const remainingRaw = remainingValue === null || remainingValue === undefined || remainingValue === ''
    ? Number.NaN
    : Number(remainingValue);
  const remainingGames = Number.isSafeInteger(remainingRaw) && remainingRaw >= 0 && remainingRaw <= 100
    ? remainingRaw
    : null;
  if (nowSec - updatedAt < 0 || nowSec - updatedAt > NEXT_CORNER_MAX_AGE_SEC) return null;
  if (hold === null && nowSec > dueAt + NEXT_CORNER_DUE_GRACE_SEC) return null;
  return { corner, label, when, dueAt, updatedAt, hold, remainingGames };
}


function readJson(file) {
  try {
    const value = JSON.parse(readUtf8(file));
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}


function finiteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}


function pipSidebarCompatible(rect, catalog) {
  const slot = catalog.slots.sidebar;
  const screen = catalog.screen;
  const { w, h, x, y } = rect;
  if (w < slot.minW || w > slot.maxW || h < slot.minH || h > slot.maxH) return false;
  if (x < slot.x || x + w > screen.width) return false;
  if (y < 0 || y + h > screen.height) return false;
  const topBand = y <= slot.bandMargin;
  const bottomBand = y + h >= screen.height - slot.bandMargin;
  return topBand || bottomBand;
}


function pipBottomRailCompatible(rect, catalog) {
  const slot = catalog.slots['bottom-rail'];
  const { w, h, x, y } = rect;
  if (w < slot.minW || w > slot.maxW || h < slot.minH || h > slot.maxH) return false;
  return x >= slot.x && x + w <= slot.maxX && y >= slot.y && y + h <= slot.maxY;
}


function pipRectSlotKind(rect, catalog = PIP_CATALOG) {
  if (!catalog) return null;
  if (pipSidebarCompatible(rect, catalog)) return 'sidebar';
  if (pipBottomRailCompatible(rect, catalog)) return 'bottom-rail';
  return null;
}


function validPipCatalog(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw) || raw.schema !== 1) return null;
  const screen = raw.screen;
  const slots = raw.slots;
  const presets = raw.presets;
  if (!screen || !slots || !presets
      || !finiteNumber(screen.width) || !finiteNumber(screen.height)
      || screen.width <= 0 || screen.height <= 0) return null;
  const sidebar = slots.sidebar;
  const bottomRail = slots['bottom-rail'];
  if (!sidebar || sidebar.kind !== 'sidebar'
      || !finiteNumber(sidebar.x) || !finiteNumber(sidebar.minW) || !finiteNumber(sidebar.maxW)
      || !finiteNumber(sidebar.minH) || !finiteNumber(sidebar.maxH) || !finiteNumber(sidebar.bandMargin)
      || sidebar.x < 0 || sidebar.x >= screen.width
      || sidebar.minW <= 0 || sidebar.minW > sidebar.maxW
      || sidebar.minH <= 0 || sidebar.minH > sidebar.maxH
      || sidebar.bandMargin < 0) return null;
  if (!bottomRail || bottomRail.kind !== 'bottom-rail'
      || !finiteNumber(bottomRail.x) || !finiteNumber(bottomRail.maxX)
      || !finiteNumber(bottomRail.y) || !finiteNumber(bottomRail.maxY)
      || !finiteNumber(bottomRail.minW) || !finiteNumber(bottomRail.maxW)
      || !finiteNumber(bottomRail.minH) || !finiteNumber(bottomRail.maxH)
      || !finiteNumber(bottomRail.gap) || !finiteNumber(bottomRail.columns)
      || bottomRail.x < 0 || bottomRail.x >= bottomRail.maxX
      || bottomRail.y < 0 || bottomRail.y >= bottomRail.maxY
      || bottomRail.minW <= 0 || bottomRail.minW > bottomRail.maxW
      || bottomRail.minH <= 0 || bottomRail.minH > bottomRail.maxH
      || bottomRail.gap < 0 || bottomRail.columns < 1) return null;
  const catalog = { schema: 1, screen, slots, presets };
  for (const required of ['default', 'small', '320p', 'live_status']) {
    if (!Object.prototype.hasOwnProperty.call(presets, required)) return null;
  }
  for (const [name, preset] of Object.entries(presets)) {
    if (!name || !preset || typeof preset !== 'object' || Array.isArray(preset)) return null;
    if (!Object.prototype.hasOwnProperty.call(slots, preset.slot)) return null;
    const match = typeof preset.rect === 'string' ? PIP_RECT_RE.exec(preset.rect) : null;
    if (!match) return null;
    const rect = { w: Number(match[1]), h: Number(match[2]), x: Number(match[3]), y: Number(match[4]) };
    if (rect.w < 16 || rect.h < 16 || rect.x < 0 || rect.y < 0) return null;
    if (pipRectSlotKind(rect, catalog) !== preset.slot) return null;
  }
  return catalog;
}


function loadPipCatalog() {
  try {
    return validPipCatalog(JSON.parse(fs.readFileSync(PIP_CATALOG_FILE, 'utf8')));
  } catch {
    return null;
  }
}


function yieldPipState(file, nowSec) {
  // fail-closed: 非活性・期限切れ・壊れたファイル・hidden・矩形不正・
  // カタログ欠損はすべて null。
  if (!PIP_CATALOG) return null;
  const state = readJson(file);
  if (state.active !== true) return null;
  // #7525: 欠損・非数値・NaN/Infinity は fail-closed で非活性に倒す。
  // Number() へ通すと欠損（undefined→NaN）や文字列が判定をすり抜け、
  // 破損した状態ファイルが恒久的に活性扱いされ得た。
  if (typeof state.expires_at !== 'number' || !Number.isFinite(state.expires_at) || state.expires_at <= 0) return null;
  if (nowSec > state.expires_at) return null;
  if (state.pip_mode !== 'show') return null;
  const match = typeof state.pip_rect === 'string' ? PIP_RECT_RE.exec(state.pip_rect) : null;
  if (!match) return null;
  const w = Number(match[1]);
  const h = Number(match[2]);
  const x = Number(match[3]);
  const y = Number(match[4]);
  if (w < 16 || h < 16 || x < 0 || y < 0) return null;
  const slot = pipRectSlotKind({ w, h, x, y });
  if (!slot) return null;
  return { rect: { w, h, x, y }, slot };
}


function nonNegativeInteger(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}


function boundedInteger(value, minimum, maximum) {
  const number = nonNegativeInteger(value);
  return number !== null && number >= minimum && number <= maximum ? number : null;
}


function signedInteger(value) {
  return Number.isSafeInteger(value) ? value : null;
}


function timerTimeArray(value) {
  if (!Array.isArray(value)) return [];
  return value
    .slice(0, SPEEDRUN_TIMER_MAX_SPLITS)
    .map((item) => (item === null || item === undefined ? null : nonNegativeInteger(item)));
}


function timerComparison(value) {
  const comparison = value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  return {
    pb_total_ms: nonNegativeInteger(comparison.pb_total_ms),
    pb_segments_ms: timerTimeArray(comparison.pb_segments_ms),
    pb_cumulative_ms: timerTimeArray(comparison.pb_cumulative_ms),
    gold_segments_ms: timerTimeArray(comparison.gold_segments_ms),
    sum_of_best_ms: nonNegativeInteger(comparison.sum_of_best_ms),
  };
}


function timerSplits(value) {
  if (!Array.isArray(value)) return [];
  const splits = [];
  for (const item of value) {
    if (splits.length >= SPEEDRUN_TIMER_MAX_SPLITS) break;
    if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
    const index = boundedInteger(item.index, 0, SPEEDRUN_TIMER_MAX_SPLITS - 1);
    const endIndex = item.end_index === undefined
      ? index
      : boundedInteger(item.end_index, 0, SPEEDRUN_TIMER_MAX_SPLITS - 1);
    const segmentMs = nonNegativeInteger(item.segment_ms);
    const cumulativeMs = nonNegativeInteger(item.cumulative_ms);
    if (index === null || endIndex === null || endIndex < index
        || segmentMs === null || cumulativeMs === null) continue;
    splits.push({
      index,
      end_index: endIndex,
      segment_ms: segmentMs,
      cumulative_ms: cumulativeMs,
      verdict: SPEEDRUN_VERDICTS.has(item.verdict) ? item.verdict : 'white',
      delta_ms: signedInteger(item.delta_ms),
    });
  }
  return splits.sort((left, right) => left.index - right.index);
}


/** Whether the speedrun is on air, with or without a readable timer yet. */
export function speedrunCornerActive(gameSwitchFile) {
  const active = normalizeActiveGameContext(readJson(gameSwitchFile));
  return Boolean(active.active) && active.game === SPEEDRUN_TIMER_GAME;
}

/**
 * A bounded view of docich's speedrun ``timer.json``.
 *
 * It is shown only while ``game_switch.json`` says the active game is
 * ``hanjuku-speedrun``.  The timer's runtime id is compared when the switch
 * file carries one, so a stopped attempt cannot leak onto the next game.
 * Anything malformed, another game, an unknown schema/status, or a finished
 * attempt past its TTL returns ``null`` and the normal 4-line summary returns.
 */
export function speedrunTimerState(timerFile, gameSwitchFile, nowMs = Date.now()) {
  const now = nonNegativeInteger(nowMs) ?? 0;
  // One read gives both the active game and its runtime id, so a rewrite
  // between two reads cannot mix two documents.
  const switchDocument = readJson(gameSwitchFile);
  const active = normalizeActiveGameContext(switchDocument);
  if (!active.active || active.game !== SPEEDRUN_TIMER_GAME) return null;
  // The timer shows only while its runtime id matches the active one; a
  // legacy plain-string active game (or an object without an id) cannot be
  // matched, so it shows nothing (the design: "only when the ids match").
  const activeRuntime = switchDocument.active
    && typeof switchDocument.active === 'object'
    && !Array.isArray(switchDocument.active)
    && typeof switchDocument.active.runtime_id === 'string'
    && switchDocument.active.runtime_id
    ? switchDocument.active.runtime_id
    : null;
  const raw = readJson(timerFile);
  if (raw.schema !== SPEEDRUN_TIMER_SCHEMA || raw.game !== SPEEDRUN_TIMER_GAME) return null;
  if (!SPEEDRUN_TIMER_STATUSES.includes(raw.status)) return null;
  if (activeRuntime === null
      || typeof raw.runtime_id !== 'string' || raw.runtime_id !== activeRuntime) {
    return null;
  }

  const status = raw.status;
  const startedAt = nonNegativeInteger(raw.started_at_ms);
  const endedAt = nonNegativeInteger(raw.ended_at_ms);
  if (status !== 'pending' && startedAt === null) return null;
  if ((status === 'finished' || status === 'dnf')) {
    if (endedAt === null) return null;
    if (now > endedAt && now - endedAt > SPEEDRUN_TIMER_TTL_MS) return null;
  }
  const currentIndex = raw.current_index === undefined
    ? 0
    : boundedInteger(raw.current_index, 0, SPEEDRUN_TIMER_MAX_SPLITS);
  if (currentIndex === null) return null;
  if ((status === 'pending' || status === 'running')
      && currentIndex >= SPEEDRUN_TIMER_MAX_SPLITS) {
    return null;
  }

  const heartbeatAt = nonNegativeInteger(raw.heartbeat_at_ms);
  const stale = status === 'running'
    && (heartbeatAt === null || now - heartbeatAt > SPEEDRUN_TIMER_STALE_MS);
  return {
    attempt_no: boundedInteger(raw.attempt_no, 1, Number.MAX_SAFE_INTEGER),
    status,
    started_at_ms: status === 'pending' ? null : startedAt,
    ended_at_ms: (status === 'finished' || status === 'dnf') ? endedAt : null,
    current_index: currentIndex,
    splits: timerSplits(raw.splits),
    comparison: timerComparison(raw.comparison),
    heartbeat_at_ms: heartbeatAt,
    pb_eligible: typeof raw.pb_eligible === 'boolean' ? raw.pb_eligible : null,
    total_verdict: SPEEDRUN_TOTAL_VERDICTS.has(raw.total_verdict) ? raw.total_verdict : null,
    total_ms: nonNegativeInteger(raw.total_ms),
    stale,
    nowMs: now,
  };
}


function directStreamSystemMetrics(file) {
  const metrics = readJson(file).system_metrics;
  if (!metrics || typeof metrics !== 'object' || Array.isArray(metrics)) return null;
  const percentage = (value) => Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
  const integer = (value) => Number.isSafeInteger(value) && value >= 0 ? value : null;
  const history = Array.isArray(metrics.history) ? metrics.history.slice(-36).map((point) => ({
    ts: integer(point?.ts),
    cpuPercent: percentage(point?.cpu_percent),
    memoryPercent: percentage(point?.memory_percent),
    diskPercent: percentage(point?.disk_percent),
  })) : [];
  return {
    sampledAt: integer(metrics.sampled_at),
    cpuPercent: percentage(metrics.cpu_percent),
    memoryPercent: percentage(metrics.memory_percent),
    memoryUsedBytes: integer(metrics.memory_used_bytes),
    memoryTotalBytes: integer(metrics.memory_total_bytes),
    diskPercent: percentage(metrics.disk_percent),
    diskUsedBytes: integer(metrics.disk_used_bytes),
    diskTotalBytes: integer(metrics.disk_total_bytes),
    diskFreeBytes: integer(metrics.disk_free_bytes),
    history,
  };
}


function sourceUpdatedAt(file) {
  try {
    return Math.floor(fs.statSync(file).mtimeMs / 1000);
  } catch {
    return 0;
  }
}


function decodeHtmlEntities(value) {
  return String(value ?? '')
    .replace(/&#x([0-9a-f]+);/gi, (_, raw) => String.fromCodePoint(Number.parseInt(raw, 16)))
    .replace(/&#([0-9]+);/g, (_, raw) => String.fromCodePoint(Number.parseInt(raw, 10)))
    .replace(/&quot;/g, '"')
    .replace(/&#x27;|&#39;|&apos;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}


export function extractLegacyOverlayText(documentHtml) {
  const match = String(documentHtml ?? '').match(/<pre\b[^>]*>([\s\S]*?)<\/pre>/i);
  if (!match) return '';
  return decodeHtmlEntities(
    match[1]
      .replace(/<br\s*\/?\s*>/gi, '\n')
      .replace(/<[^>]*>/g, ''),
  ).replace(/\r\n?/g, '\n').trimEnd();
}


function parseLegacySpanStyle(style) {
  let color = '';
  let bold = false;
  let opacity = '';
  for (const part of String(style ?? '').split(';')) {
    const decl = part.trim();
    if (!decl) continue;
    let match = /^color:\s*(#[0-9a-fA-F]{3,8})$/.exec(decl);
    if (match) {
      color = match[1].toLowerCase();
      continue;
    }
    match = /^font-weight:\s*700$/i.exec(decl);
    if (match) {
      bold = true;
      continue;
    }
    match = /^opacity:\s*((?:0|1)(?:\.[0-9]+)?|\.[0-9]+)$/.exec(decl);
    if (match) {
      opacity = match[1];
      continue;
    }
    return null;
  }
  return { c: color, b: bold, o: opacity };
}


// show_status_g 系オーバーレイの <pre> 内色付けを、許可リスト付きの
// テキストセグメント配列へ変換する。未知タグ・未知スタイルは装飾なし
// 平文として残し、マークアップは一切クライアントへ渡さない。
export function extractLegacyOverlayLineSegments(documentHtml) {
  const match = String(documentHtml ?? '').match(/<pre\b[^>]*>([\s\S]*?)<\/pre>/i);
  if (!match) return [];
  return match[1]
    .replace(/<br\s*\/?\s*>/gi, '\n')
    .replace(/\r\n?/g, '\n')
    .trimEnd()
    .split('\n')
    .map((rawLine) => {
      const segments = [];
      let current = null;
      let style = null;
      let last = 0;
      const tagRe = /<[^>]*>/g;
      let tag;
      const pushText = (piece) => {
        const text = decodeHtmlEntities(piece);
        if (!text) return;
        if (!current || current.c !== (style?.c || '') || current.b !== Boolean(style?.b) || current.o !== (style?.o || '')) {
          current = {
            t: text,
            ...(style?.c ? { c: style.c } : {}),
            ...(style?.b ? { b: 1 } : {}),
            ...(style?.o ? { o: style.o } : {}),
          };
          segments.push(current);
        } else {
          current.t += text;
        }
      };
      while ((tag = tagRe.exec(rawLine)) !== null) {
        pushText(rawLine.slice(last, tag.index));
        last = tag.index + tag[0].length;
        const closeMatch = /^<\/span\s*>$/i.exec(tag[0]);
        if (closeMatch) {
          style = null;
          current = null;
          continue;
        }
        const openMatch = /^<span\s+style="([^"]*)"\s*>$/i.exec(tag[0]);
        if (openMatch) {
          const parsed = parseLegacySpanStyle(openMatch[1]);
          style = parsed && (parsed.c || parsed.b || parsed.o) ? parsed : null;
          current = null;
          continue;
        }
        style = null;
        current = null;
      }
      pushText(rawLine.slice(last));
      return segments;
    });
}


function parseJsonConstant(documentHtml, name, fallback) {
  const document = String(documentHtml ?? '');
  const marker = new RegExp(`(?:^|\\n)\\s*const\\s+${name}\\s*=\\s*`, 'm').exec(document);
  if (!marker) return fallback;
  const start = marker.index + marker[0].length;
  let inString = false;
  let escaped = false;
  let depth = 0;
  let end = -1;
  for (let index = start; index < document.length; index += 1) {
    const char = document[index];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === '\\') escaped = true;
      else if (char === '"') inString = false;
      continue;
    }
    if (char === '"') inString = true;
    else if (char === '{' || char === '[') depth += 1;
    else if (char === '}' || char === ']') depth = Math.max(0, depth - 1);
    else if (char === ';' && depth === 0) {
      end = index;
      break;
    }
  }
  if (end < start) return fallback;
  try {
    return JSON.parse(document.slice(start, end));
  } catch {
    return fallback;
  }
}


function parseVisibleSeconds(documentHtml) {
  const match = String(documentHtml ?? '').match(/^\s*const\s+VISIBLE_SEC\s*=\s*(\d+)\s*;\s*$/m);
  if (!match) return 18;
  const value = Number(match[1]);
  return Number.isSafeInteger(value) && value >= 1 && value <= 3600 ? value : 18;
}


export function parseLegacyEventOverlayDocument(documentHtml) {
  const eventsRaw = parseJsonConstant(documentHtml, 'EVENTS', []);
  const workRaw = parseJsonConstant(documentHtml, 'WORK', {});
  const generatorsRaw = parseJsonConstant(documentHtml, 'GEN', []);
  return {
    events: Array.isArray(eventsRaw)
      ? eventsRaw.filter((item) => item && typeof item === 'object' && !Array.isArray(item)).slice(-18)
      : [],
    work: workRaw && typeof workRaw === 'object' && !Array.isArray(workRaw) ? workRaw : {},
    generators: Array.isArray(generatorsRaw)
      ? generatorsRaw.filter((item) => item && typeof item === 'object' && !Array.isArray(item)).slice(-4)
      : [],
    visibleSec: parseVisibleSeconds(documentHtml),
  };
}


function feed(label, file, { withSegments = false } = {}) {
  const documentHtml = readUtf8(file);
  const text = extractLegacyOverlayText(documentHtml);
  return {
    label,
    text,
    ...(withSegments ? { segments: extractLegacyOverlayLineSegments(documentHtml) } : {}),
    available: text.length > 0,
    updatedAt: sourceUpdatedAt(file),
    lineCount: text ? text.split('\n').length : 0,
  };
}


function quantile(values, p) {
  const xs = [...values].map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  if (!xs.length) return 0;
  if (xs.length === 1) return xs[0];
  const pos = (xs.length - 1) * p;
  const lo = Math.floor(pos);
  const hi = Math.min(lo + 1, xs.length - 1);
  const frac = pos - lo;
  return xs[lo] * (1 - frac) + xs[hi] * frac;
}


function strategyMetrics(values) {
  const xs = values.map(Number).filter(Number.isFinite);
  if (!xs.length) return null;
  const n = xs.length;
  const mean = xs.reduce((a, b) => a + b, 0) / n;
  const p25 = quantile(xs, 0.25);
  const p50 = quantile(xs, 0.5);
  const variance = n > 1 ? xs.reduce((acc, x) => acc + ((x - mean) ** 2), 0) / n : 0;
  const std = Math.sqrt(variance);
  const lcb = mean - RANK_LCB_Z * (std / Math.sqrt(n));
  const comp = RANK_WEIGHT_P50 * p50 + RANK_WEIGHT_P25 * p25 + RANK_WEIGHT_LCB * lcb;
  return { n, comp, p50, p25, lcb };
}


function loadAbExperiment(stateFile, gamesFile) {
  const state = readJson(stateFile);
  const aHash = String(state.a_hash || '');
  const bHash = String(state.b_hash || '');
  if (!aHash || !bHash) return null;
  const primary = String(state.primary || 'score').toLowerCase() === 'eval' ? 'eval' : 'score';
  const rows = [];
  const seen = new Set();
  for (const raw of readUtf8(gamesFile).split('\n')) {
    if (!raw.trim()) continue;
    let row;
    try { row = JSON.parse(raw); } catch { continue; }
    if (!row || typeof row !== 'object' || row.tainted) continue;
    const idx = Number(row.idx);
    if (!Number.isInteger(idx) || seen.has(idx)) continue;
    seen.add(idx);
    const arm = String(row.arm || '');
    if (arm !== 'A' && arm !== 'B') continue;
    const value = Number(row[primary]);
    if (!Number.isFinite(value)) continue;
    rows.push({ idx, arm, value });
  }
  const values = { A: [], B: [] };
  for (const row of rows) values[row.arm].push(row.value);
  const total = { A: values.A.length, B: values.B.length };
  const window = {
    A: values.A.slice(-AB_COMPARISON_KEEP),
    B: values.B.slice(-AB_COMPARISON_KEEP),
  };
  return {
    aHash,
    bHash,
    primary,
    total,
    window,
    metrics: { A: strategyMetrics(window.A), B: strategyMetrics(window.B) },
  };
}


function restorableStrategy(hash) {
  if (!hash) return false;
  return fs.existsSync(`strategy_versions/by_hash/${hash}.py`)
    || fs.existsSync(`strategy_versions_archive/by_hash/${hash}.py`);
}


function abRanks(experiment, rollingFile) {
  const entries = [];
  const skip = new Set([experiment.aHash, experiment.bHash]);
  const rolling = readJson(rollingFile);
  for (const [hash, data] of Object.entries(rolling)) {
    if (skip.has(hash) || !data || typeof data !== 'object') continue;
    const metrics = strategyMetrics(Array.isArray(data.scores) ? data.scores : []);
    if (!metrics || metrics.n < MIN_MATURE_GAMES || !restorableStrategy(hash)) continue;
    entries.push({ hash, ...metrics });
  }
  for (const arm of ['A', 'B']) {
    const metrics = experiment.metrics[arm];
    const hash = arm === 'A' ? experiment.aHash : experiment.bHash;
    if (metrics) entries.push({ hash, arm, ...metrics });
  }
  entries.sort((a, b) => (b.comp - a.comp) || (b.p50 - a.p50) || (b.p25 - a.p25) || (b.n - a.n));
  const out = {};
  entries.forEach((entry, index) => {
    if (entry.arm) out[entry.arm] = index + 1;
  });
  return out;
}


function augmentAbStrategyComparison(statusFeed, experiment, rollingFile) {
  if (!experiment || !statusFeed?.text) return statusFeed;
  const lines = String(statusFeed.text).split('\n');
  const segments = Array.isArray(statusFeed.segments) ? statusFeed.segments : [];
  const start = lines.findIndex((line) => line.trim().startsWith('Strategy Comparison'));
  if (start < 0) return statusFeed;
  let end = start + 1;
  while (end < lines.length && lines[end].trim()) end += 1;

  const a8 = experiment.aHash.slice(0, 8);
  const b8 = experiment.bHash.slice(0, 8);
  const keptLines = [];
  const keptSegments = [];
  for (let i = start; i < end; i += 1) {
    const line = lines[i];
    // Existing rolling/current rows for the two experimental hashes are based
    // on a different (normally 20-game) window.  Suppress those duplicates so
    // the viewer sees one authoritative A/B row per arm from ab_games.jsonl.
    if ((line.includes(a8) || line.includes(b8)) && /\b\d+\/\d+\b/.test(line)) continue;
    keptLines.push(line);
    if (segments.length) keptSegments.push(segments[i] || [{ t: line }]);
  }

  const ranks = abRanks(experiment, rollingFile);
  const armLines = [];
  for (const arm of ['A', 'B']) {
    const metrics = experiment.metrics[arm];
    if (!metrics) continue;
    const hash = (arm === 'A' ? experiment.aHash : experiment.bHash).slice(0, 8);
    const rank = ranks[arm] || 0;
    const total = experiment.total[arm];
    const maturity = metrics.n < MIN_MATURE_GAMES ? '*' : '';
    armLines.push(
      ` A/B: ${arm} rk${rank || '?'}${maturity} ${hash} n=${metrics.n}/${total}`
      + ` c${Math.round(metrics.comp)} m${Math.round(metrics.p50)} q${Math.round(metrics.p25)}`,
    );
  }
  const insertAt = Math.min(2, keptLines.length);
  keptLines.splice(insertAt, 0, ...armLines);
  if (segments.length) {
    keptSegments.splice(insertAt, 0, ...armLines.map((line) => [{ t: line }]));
  }

  const newLines = [...lines.slice(0, start), ...keptLines, ...lines.slice(end)];
  let newSegments;
  if (segments.length) {
    newSegments = [
      ...segments.slice(0, start),
      ...keptSegments,
      ...segments.slice(end),
    ];
  }
  return {
    ...statusFeed,
    text: newLines.join('\n'),
    ...(newSegments ? { segments: newSegments } : {}),
    lineCount: newLines.length,
  };
}


function cleanStatusLine(line) {
  return String(line || '').replace(/[│┌┐└┘─━]/g, '').trim();
}


function deriveAbTopOverride(statsText) {
  const stats = String(statsText || '').split('\n');
  const pick = (pattern) => stats.find((line) => pattern.test(String(line)));
  const head = pick(/SOREN\//);
  const recent = pick(/Recent30:/);
  const strategy = pick(/Strategy:/);
  const abLine = pick(/^.*A\/B: A [0-9a-f?]+ vs B /i);
  const remaining = pick(/(?:adopt-look in \d+g|no adopt-look left)/);
  if (!head || !recent || !abLine || !remaining) return null;

  const clean = cleanStatusLine(remaining);
  const look = clean.match(/\bk(\d+)\/(\d+)\b/);
  const adopt = clean.match(/adopt-look in (\d+)g/);
  const max = clean.match(/max (\d+)g/);
  const arm = cleanStatusLine(strategy).match(/\[([AB])\]/);
  let left = 'A/B 残り:';
  if (adopt && max) left += ` あと${adopt[1]}〜${max[1]}試合`;
  else if (adopt) left += ` あと${adopt[1]}試合`;
  else if (max) left += ` 最長${max[1]}試合`;
  else return null;
  if (arm) left += ` 現在${arm[1]}`;
  if (look) left += ` k${look[1]}/${look[2]}`;
  return {
    enabled: true,
    lines: [head, abLine, left, recent].map(cleanStatusLine).filter(Boolean).slice(0, 4),
    updatedAt: 0,
    derived: 'ab-status',
  };
}


const ANSI_RE = /\x1b\[[0-9;?]*[A-Za-z]/g;


function readLogTail(file, limit = 24) {
  const lines = readUtf8(file)
    .split('\n')
    .map((line) => line.replace(ANSI_RE, '').replace(/\r$/, ''))
    .filter((line) => line.length > 0)
    .slice(-limit);
  return lines;
}


function wildcardPhaseActive(state) {
  const phase = String(state?.phase || '').toLowerCase();
  return ['generating', 'running'].includes(phase);
}


function topOverrideState(file) {
  try {
    const raw = readUtf8(file);
    if (!raw.trim()) return null;
    const data = JSON.parse(raw);
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    const updatedAt = Number(data.updatedAt ?? data.updated_at) || 0;
    if (data.enabled === false) return { enabled: false, lines: [], updatedAt };
    if (data.enabled === true && Array.isArray(data.lines)) {
      const lines = data.lines.map((s) => String(s).trim()).filter(Boolean).slice(0, 4);
      if (!lines.length) return null;
      return { enabled: true, lines, updatedAt };
    }
    return null;
  } catch {
    return null;
  }
}


function paperImproveFeed(file, nowSec) {
  const state = readJson(file);
  const status = String(state.status || '').toLowerCase();
  const updatedAt = Number(state.updated_at) || sourceUpdatedAt(file);
  const running = status === 'running' || status === 'queued';
  const terminal = ['improved', 'failed', 'skipped', 'dry-run'].includes(status);
  const recentTerminal = terminal && updatedAt > 0 && Math.max(0, nowSec - updatedAt) <= PAPER_IMPROVE_TERMINAL_VISIBLE_SEC;
  if (!running && !recentTerminal) return null;
  const progress = Math.max(0, Math.min(100, Number(state.progress) || 0));
  const phase = String(state.phase || '');
  const detail = String(state.detail || '');
  const lines = [];
  if (status === 'failed') lines.push(`FAILED PAPER IMPROVE ${progress}%`);
  else if (terminal) lines.push(`✓ PAPER IMPROVE ${progress}%`);
  else lines.push(`● PAPER IMPROVE ${progress}%`);
  if (phase) lines.push(`phase: ${phase}`);
  if (detail) lines.push(`detail: ${detail}`);
  return {
    active: true,
    status: `paper:${status || 'running'}`,
    phase,
    detail,
    progress,
    pid: 0,
    startedAt: Number(state.started_at) || 0,
    updatedAt,
    logUpdatedAt: updatedAt,
    logLines: lines,
    lineCount: lines.length,
    available: true,
    sourceUpdatedAt: sourceUpdatedAt(file),
    source: 'paper',
  };
}


function improveFeed(stateFile, logFile, wildcardStateFile, paperStateFile, nowSec) {
  const state = readJson(stateFile);
  const wildcard = readJson(wildcardStateFile);
  const status = String(state.status || 'idle').toLowerCase();
  const sorenActive = status === 'running' && !wildcardPhaseActive(wildcard);
  const logLines = readLogTail(logFile, 24);
  if (!sorenActive && !wildcardPhaseActive(wildcard)) {
    const paper = paperImproveFeed(paperStateFile, nowSec);
    if (paper) return paper;
  }
  return {
    active: sorenActive,
    status,
    phase: String(state.phase || ''),
    detail: String(state.detail || ''),
    progress: Number(state.progress) || 0,
    pid: Number(state.pid) || 0,
    startedAt: Number(state.started_at) || 0,
    updatedAt: Number(state.updated_at) || 0,
    logUpdatedAt: sourceUpdatedAt(logFile),
    logLines,
    lineCount: logLines.length,
    available: sorenActive || logLines.length > 0,
    sourceUpdatedAt: sourceUpdatedAt(stateFile),
    source: 'soren',
  };
}


function nethackFeed(logFile, currentGameFile) {
  const currentGame = readUtf8(currentGameFile).trim().toLowerCase();
  const active = currentGame === 'nethack';
  const logLines = active ? readLogTail(logFile, 24) : [];
  return {
    active,
    logLines,
    lineCount: logLines.length,
    logUpdatedAt: sourceUpdatedAt(logFile),
    available: active && logLines.length > 0,
  };
}


export function buildDirectBroadcastOverlayState(config, nowMs = Date.now()) {
  const sources = config?.sources || {};
  const eventDocument = readUtf8(sources.eventHtmlFile);
  const notifications = parseLegacyEventOverlayDocument(eventDocument);
  const nowSec = Math.floor(Number(nowMs) / 1000);
  const paperImproveStateFile = String(
    sources.paperImproveStateFile
      || process.env.PAPER_IMPROVE_STATE_FILE
      || DEFAULT_PAPER_IMPROVE_STATE_FILE,
  );
  const abStateFile = String(sources.abStateFile || process.env.AB_STATE_FILE || DEFAULT_AB_STATE_FILE);
  const abGamesFile = String(sources.abGamesFile || process.env.AB_GAMES_FILE || DEFAULT_AB_GAMES_FILE);
  const rollingScoresFile = String(
    sources.rollingScoresFile || process.env.ROLLING_SCORES_FILE || DEFAULT_ROLLING_SCORES_FILE,
  );
  const experiment = loadAbExperiment(abStateFile, abGamesFile);
  const rawStatusG = feed('SHOW-STATUS-G', sources.statsHtmlFile, { withSegments: true });
  const showStatusG = augmentAbStrategyComparison(rawStatusG, experiment, rollingScoresFile);
  const explicitTopOverride = topOverrideState(sources.topOverrideFile);
  const derivedTopOverride = explicitTopOverride === null ? deriveAbTopOverride(showStatusG.text) : null;
  const topOverride = explicitTopOverride || derivedTopOverride;
  const nextCornerFile = String(
    sources.nextCornerFile
      || process.env.DOCICH_NEXT_CORNER_FILE
      || DEFAULT_NEXT_CORNER_FILE,
  );
  const speedrunTimerFile = String(
    sources.speedrunTimerFile
      || process.env.DOCICH_SPEEDRUN_TIMER_FILE
      || DEFAULT_SPEEDRUN_TIMER_FILE,
  );
  const gameSwitchFile = String(
    sources.gameSwitchFile
      || process.env.DOCICH_GAME_SWITCH_FILE
      || DEFAULT_GAME_SWITCH_FILE,
  );
  const broadcastYieldFile = String(
    sources.broadcastYieldFile
      || process.env.BROADCAST_YIELD_STATE_FILE
      || DEFAULT_BROADCAST_YIELD_FILE,
  );
  return {
    gameGapEnabled: config?.gameGapEnabled === true,
    version: DIRECT_BROADCAST_VERSION,
    updatedAt: nowSec,
    nextCorner: nextCornerNotice(nextCornerFile, nowSec),
    yieldPip: yieldPipState(broadcastYieldFile, nowSec),
    speedrunTimer: speedrunTimerState(speedrunTimerFile, gameSwitchFile, nowMs),
    speedrunActive: speedrunCornerActive(gameSwitchFile),
    feeds: {
      showStatusG,
      showStatus: feed('SHOW-STATUS', sources.opsHtmlFile),
      systemMetrics: directStreamSystemMetrics(sources.directStreamStatusFile),
      improve: improveFeed(
        sources.improveStateFile,
        sources.improveLogFile,
        sources.wildcardStateFile,
        paperImproveStateFile,
        nowSec,
      ),
      nethack: nethackFeed(
        sources.nethackLogFile || process.env.SOREN_NETHACK_ACTION_LOG_FILE || DEFAULT_NETHACK_ACTION_LOG_FILE,
        sources.currentGameFile || process.env.SOREN_CURRENT_GAME_FILE || DEFAULT_CURRENT_GAME_FILE,
      ),
    },
    notifications: {
      ...notifications,
      sourceUpdatedAt: sourceUpdatedAt(sources.eventHtmlFile),
    },
    topOverride: topOverride ? {
      ...topOverride,
      sourceUpdatedAt: explicitTopOverride ? sourceUpdatedAt(sources.topOverrideFile) : sourceUpdatedAt(sources.statsHtmlFile),
    } : null,
  };
}
