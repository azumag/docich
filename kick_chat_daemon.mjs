#!/usr/bin/env node
// kick_chat_daemon.mjs - Kick チャット常駐プロセス (kick_chat.sh から起動される)
//
// Kick は Twitch の IRC に相当する公開エンドポイントを持たない。web クライアントが
// 使う realtime チャンネル (chatrooms.<chatroom_id>.v2) は匿名で購読できる。ここでは
// negotiation で Centrifugo を優先し、動的に得た Pusher 情報へ fallback しながら、
// 読み取り専用で受信したコメントを raw.log へ 1 行ずつ追記する。
// message/user ID と本文は同じ物理行に保存し、表示名だけで本人判定しない。
//
// 使い方: node kick_chat_daemon.mjs <slug>
// 環境変数: KICK_CHATROOM_ID / KICK_CHAT_DIR / KICK_IGNORE_AUTHORS ほか
// スパム検知は KICK_SPAM_* (SPAM_CONFIG を参照)。値の変更には再起動が要るが、
// 運用フレーズのファイル (KICK_SPAM_PHRASES_FILE) は稼働中に読み直す。

import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import tls from 'node:tls';
import crypto from 'node:crypto';
import { fileURLToPath, pathToFileURL } from 'node:url';

// テストが直接 import して検証する。import しただけでは接続も signal 登録もしない。
export { createSpamDetector, createSpamLogGate, normalizeForSpam, foldConfusables, spamKey, parseBadges, isExemptAuthor };

const SLUG = (process.argv[2] || process.env.KICK_CHANNEL || 'dociai').trim();
const CHAT_DIR = process.env.KICK_CHAT_DIR || 'tmp/.kick_chat';
const RAW_LOG = path.join(CHAT_DIR, 'raw.log');
const RECENT_IDS_FILE = path.join(CHAT_DIR, 'recent_msg_ids.log');
const DAEMON_LOG = path.join(CHAT_DIR, 'daemon.log');
const RECONNECT_LOG = path.join(CHAT_DIR, 'daemon_reconnect.log');
const STATE_FILE = path.join(CHAT_DIR, 'daemon_state.json');

// テストは KICK_PUSHER_URL_OVERRIDE でローカルの偽サーバへ向ける。明示時は
// negotiation を行わず、従来の Pusher 直結挙動を優先する。
const PUSHER_URL_OVERRIDE = process.env.KICK_PUSHER_URL_OVERRIDE || '';
const CHANNEL_API_BASE = (process.env.KICK_CHANNEL_API_BASE_OVERRIDE || 'https://kick.com/api/v2/channels').replace(/\/+$/, '');
const WEB_API_BASE = (process.env.KICK_WEB_API_BASE_OVERRIDE || 'https://web.kick.com/api/v1').replace(/\/+$/, '');
const PUSHER_WS_URL_TEMPLATE =
  process.env.KICK_PUSHER_WS_URL_TEMPLATE ||
  'wss://ws-{cluster}.pusher.com/app/{app_key}?protocol=7&client=js&version=8.4.0&flash=false';
const KICK_BROWSER_ORIGIN = 'https://kick.com';
const BROWSER_UA =
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';

const RECENT_ID_TTL_SEC = intEnv('KICK_RECENT_DEDUP_TTL_SEC', 900);
const RECENT_ID_MAX = intEnv('KICK_RECENT_DEDUP_MAX', 4000);
const MAX_MESSAGE_CHARS = intEnv('KICK_CHAT_MAX_MESSAGE_CHARS', 400);
// fetch が来ないまま raw.log が無限に伸びるのを防ぐ上限 (fetch 側でも切り詰める)。
const RAW_LOG_MAX_LINES = intEnv('KICK_RAW_LOG_MAX_LINES', 2000);
const OVERLAY_NOTIFY = (process.env.CHAT_INGEST_OVERLAY_NOTIFY ?? '1') === '1';
// 既定は空。Twitch/YouTube と違い Kick へは何も送信していないので、自チャンネル
// (dociai) の投稿もエコーではなく配信者本人のコメントである。Kick 送信を実装したら
// そのアカウント名をここに入れないと自分の返答を読み返す。
const IGNORE_AUTHORS = (process.env.KICK_IGNORE_AUTHORS ?? '')
  .split(/\s+/)
  .filter(Boolean)
  .map((s) => s.toLowerCase());
const SPAM_DEFAULTS = {
  enabled: true,
  contentEnabled: true,
  gfxRuleEnabled: false,
  repeatEnabled: true,
  repeatWindowSec: 60,
  repeatMax: 3,
  burstEnabled: true,
  burstWindowSec: 10,
  burstMax: 8,
  floodEnabled: true,
  floodWindowSec: 30,
  floodMinAuthors: 5,
  floodMinDistinctChars: 8,
  floodMinLen: 12,
  phrasesFile: '',
  phrasesReloadSec: 10,
  maxAuthors: 5000,
  maxKeys: 5000,
};
const SPAM_FILTER_ENABLED = envFlag('KICK_SPAM_FILTER_ENABLED', SPAM_DEFAULTS.enabled);
// FILTER_ENABLED は全層のマスタースイッチ。CONTENT_ENABLED は層1の新ルールと層5だけを
// 止める (既存の known-ad-template はマスターにだけ従う)。
const SPAM_CONFIG = {
  enabled: SPAM_FILTER_ENABLED,
  contentEnabled: envFlag('KICK_SPAM_CONTENT_ENABLED', SPAM_DEFAULTS.contentEnabled),
  gfxRuleEnabled: envFlag('KICK_SPAM_GFX_RULE_ENABLED', SPAM_DEFAULTS.gfxRuleEnabled),
  repeatEnabled: envFlag('KICK_SPAM_REPEAT_ENABLED', SPAM_DEFAULTS.repeatEnabled),
  repeatWindowSec: floatEnv('KICK_SPAM_REPEAT_WINDOW_SEC', SPAM_DEFAULTS.repeatWindowSec),
  repeatMax: intEnv('KICK_SPAM_REPEAT_MAX', SPAM_DEFAULTS.repeatMax),
  burstEnabled: envFlag('KICK_SPAM_BURST_ENABLED', SPAM_DEFAULTS.burstEnabled),
  burstWindowSec: floatEnv('KICK_SPAM_BURST_WINDOW_SEC', SPAM_DEFAULTS.burstWindowSec),
  burstMax: intEnv('KICK_SPAM_BURST_MAX', SPAM_DEFAULTS.burstMax),
  floodEnabled: envFlag('KICK_SPAM_FLOOD_ENABLED', SPAM_DEFAULTS.floodEnabled),
  floodWindowSec: floatEnv('KICK_SPAM_FLOOD_WINDOW_SEC', SPAM_DEFAULTS.floodWindowSec),
  floodMinAuthors: intEnv('KICK_SPAM_FLOOD_MIN_AUTHORS', SPAM_DEFAULTS.floodMinAuthors),
  floodMinDistinctChars: intEnv('KICK_SPAM_FLOOD_MIN_DISTINCT_CHARS', SPAM_DEFAULTS.floodMinDistinctChars),
  floodMinLen: intEnv('KICK_SPAM_FLOOD_MIN_LEN', SPAM_DEFAULTS.floodMinLen),
  phrasesFile: process.env.KICK_SPAM_PHRASES_FILE || path.join(CHAT_DIR, 'spam_phrases.txt'),
  phrasesReloadSec: floatEnv('KICK_SPAM_PHRASES_RELOAD_SEC', SPAM_DEFAULTS.phrasesReloadSec),
  maxAuthors: intEnv('KICK_SPAM_STATE_MAX_AUTHORS', SPAM_DEFAULTS.maxAuthors),
  maxKeys: intEnv('KICK_SPAM_STATE_MAX_KEYS', SPAM_DEFAULTS.maxKeys),
};
const SPAM_EXEMPTIONS = {
  slug: SLUG,
  exemptAuthors: (process.env.KICK_SPAM_EXEMPT_AUTHORS ?? '')
    .split(/\s+/)
    .filter(Boolean)
    .map((s) => s.toLowerCase()),
  // vip / subscriber などは既定で免除しない (買われた・乗っ取られたアカウントがありうる)。
  exemptBadges: (process.env.KICK_SPAM_EXEMPT_BADGES ?? 'broadcaster moderator')
    .split(/\s+/)
    .filter(Boolean)
    .map((s) => s.toLowerCase()),
};
const SPAM_STATS_WRITE_SEC = floatEnv('KICK_SPAM_STATS_WRITE_SEC', 5);
const RECONNECT_INITIAL_SEC = floatEnv('KICK_RECONNECT_INITIAL_SEC', 2);
const RECONNECT_MAX_SEC = floatEnv('KICK_RECONNECT_MAX_SEC', 60);
const CENTRIFUGO_REFRESH_MARGIN_SEC = intEnv('KICK_CENTRIFUGO_REFRESH_MARGIN_SEC', 120);
const CENTRIFUGO_REFRESH_RETRY_SEC = intEnv('KICK_CENTRIFUGO_REFRESH_RETRY_SEC', 60);
const TERMINAL_RECONNECT_SEC = floatEnv('KICK_TERMINAL_RECONNECT_SEC', 300);
const HTTP_TIMEOUT_MS = intEnv('KICK_HTTP_TIMEOUT_MS', 15000);
// Patterns match the SANITIZED form (see sanitizeMessage: `$`, backticks, etc.
// are stripped, whitespace collapsed). isSpam() must therefore receive the
// sanitized message, not the raw payload. Raw `di$c0rd` arrives here as
// `dic0rd`, so the Discord lure allows the `$`-less form and `0` for `o`.
const SPAM_PATTERNS = [
  /^kick\s+view\s*bot,?\s*follower\s*bot\s+chat\s*bot\s+and\s+more\b/i,
  /^ad\s*d\s+me\s+on\s+d[i1!]\s*[s5]?\s*c[o0]rd[.!\s]*$/i,
];

function intEnv(name, fallback) {
  const raw = process.env[name];
  if (!raw || !/^\d+$/.test(raw)) return fallback;
  return Number(raw);
}

function floatEnv(name, fallback) {
  const raw = process.env[name];
  if (!raw || !/^\d+(?:\.\d+)?$/.test(raw)) return fallback;
  return Number(raw);
}

function envFlag(name, fallback) {
  const raw = process.env[name];
  return raw === undefined ? fallback : raw === '1';
}

function nowIso() {
  return new Date().toISOString();
}

function log(msg) {
  const line = `[kick_chat_daemon ${nowIso()}] ${msg}\n`;
  try {
    fs.appendFileSync(DAEMON_LOG, line);
  } catch {
    /* daemon log is best effort */
  }
  process.stderr.write(line);
}

function noteReconnect(msg) {
  try {
    fs.appendFileSync(RECONNECT_LOG, `[${nowIso()}] ${msg}\n`);
  } catch {
    /* best effort */
  }
}

const daemonState = {
  slug: SLUG,
  pid: process.pid,
  state: 'starting',
  state_since: nowIso(),
  provider: null,
  chatroom_id: null,
  channel_id: null,
  last_connected_at: null,
  last_subscribed_at: null,
  last_message_at: null,
  consecutive_connect_failures: 0,
  last_error_code: null,
};

function writeState(patch = {}) {
  const next = { ...patch };
  if (next.state && next.state !== daemonState.state) next.state_since = nowIso();
  Object.assign(daemonState, next, { slug: SLUG, pid: process.pid, updated_at: nowIso() });
  try {
    const tmpFile = `${STATE_FILE}.tmp`;
    fs.writeFileSync(tmpFile, JSON.stringify(daemonState, null, 1) + '\n');
    fs.renameSync(tmpFile, STATE_FILE);
  } catch {
    /* best effort */
  }
}

function stateErrorCode(err) {
  if (!err) return null;
  if (err.errorCode !== undefined && err.errorCode !== null) return err.errorCode;
  if (err.status !== undefined && err.status !== null) return err.status;
  return null;
}

function noteConnectFailure(provider, err, reason) {
  daemonState.consecutive_connect_failures += 1;
  writeState({
    provider: provider || daemonState.provider,
    state: 'reconnecting',
    consecutive_connect_failures: daemonState.consecutive_connect_failures,
    last_error_code: stateErrorCode(err),
    last_disconnect_reason: reason || String(err?.message || err || 'connect failed'),
  });
}

function noteConnected(provider, extra = {}) {
  writeState({
    provider,
    state: 'connected',
    last_connected_at: nowIso(),
    consecutive_connect_failures: 0,
    last_error_code: null,
    ...extra,
  });
}

// --- 直近 msg-id の TTL つき重複排除 (twitch_chat_daemon.sh と同じ `ts|key` 形式) ---
function compactRecentIds() {
  let text = '';
  try {
    text = fs.readFileSync(RECENT_IDS_FILE, 'utf8');
  } catch {
    return;
  }
  const now = Math.floor(Date.now() / 1000);
  const seen = new Set();
  const kept = [];
  for (const line of text.split('\n')) {
    const [ts, key] = line.split('|');
    if (!key || !/^\d+$/.test(ts)) continue;
    if (now - Number(ts) > RECENT_ID_TTL_SEC) continue;
    if (seen.has(key)) continue;
    seen.add(key);
    kept.push(`${ts}|${key}`);
  }
  try {
    fs.writeFileSync(RECENT_IDS_FILE, kept.slice(-RECENT_ID_MAX).join('\n') + (kept.length ? '\n' : ''));
  } catch {
    /* best effort */
  }
}

function recentIdSeen(id) {
  if (!id) return false;
  let text = '';
  try {
    text = fs.readFileSync(RECENT_IDS_FILE, 'utf8');
  } catch {
    return false;
  }
  const now = Math.floor(Date.now() / 1000);
  for (const line of text.split('\n')) {
    const [ts, key] = line.split('|');
    if (key === id && /^\d+$/.test(ts) && now - Number(ts) <= RECENT_ID_TTL_SEC) return true;
  }
  return false;
}

function markRecentId(id) {
  if (!id) return;
  try {
    fs.appendFileSync(RECENT_IDS_FILE, `${Math.floor(Date.now() / 1000)}|${id}\n`);
  } catch {
    /* best effort */
  }
}

// Kick のエモートは `[emote:37226:KEKW]` で届く。Twitch は素の名前で届くので、
// 名前だけ残して同じ見え方に揃える。
function sanitizeMessage(text) {
  let out = String(text ?? '');
  out = out.replace(/\[emote:\d+:([^\]]*)\]/g, ' $1 ');
  out = out.replace(/[`$\\{}|;<>&]/g, '');
  out = out.replace(/[\r\n\t]+/g, ' ');
  out = out.replace(/\s+/g, ' ').trim();
  if (out.length > MAX_MESSAGE_CHARS) out = out.slice(0, MAX_MESSAGE_CHARS);
  return out;
}

function sanitizeUser(name) {
  return String(name ?? '')
    .replace(/[`$\\{}|;<>&:]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function sanitizeMetadataToken(value, max = 160) {
  return String(value ?? '')
    .replace(/[^0-9A-Za-z_.:@-]/g, '')
    .slice(0, max);
}

function isIgnoredAuthor(username, slug) {
  const candidates = [username, slug].filter(Boolean).map((s) => String(s).toLowerCase());
  return candidates.some((c) => IGNORE_AUTHORS.includes(c));
}

// --- スパム検知 ---------------------------------------------------------------
// 層1: 広告テンプレ / 層2: 同一投稿者の連投 / 層3: 複数アカウントの同文 /
// 層5: 運用で足すフレーズ。文字の繰り返し (草・w・8) は配信の普通の反応なので
// 構造だけでは落とさない (層4は作らない)。単語1つや語の単純な OR でも落とさない。
const SPAM_REASON_LAYERS = {
  'known-ad-template': 1,
  'viewbot-sales': 1,
  'dm-lure': 1,
  'gfx-sales': 1,
  'author-repeat': 2,
  'author-burst': 2,
  'cross-account-flood': 3,
  'operator-phrase': 5,
};

// 誤設定 (0 など) で全コメントが落ちないようにする下限。
const SPAM_MINIMUMS = {
  repeatMax: 1,
  burstMax: 1,
  floodMinAuthors: 2,
  floodMinDistinctChars: 1,
  floodMinLen: 1,
  maxAuthors: 1,
  maxKeys: 1,
};

const SPAM_KEYS_PER_AUTHOR = 16;
const SPAM_PRUNE_INTERVAL_MS = 30000;
const PHRASES_MAX_BYTES = 256 * 1024;
const PHRASES_MAX_LINES = 200;
const PHRASE_MAX_CHARS = 200;
const PHRASE_MIN_CHARS = 5;

// viewbot-sales は foldWords() の形 (単語の区切りを残す) に当て、商取引語が bot 名や
// viewers/followers の近くにあるときだけ数える。`%` の後ろには単語境界が無いので
// save N% の枝だけ末尾の \b を付けない。
// `chat` や `free`/`best`/`instant`/`panel` は AI 配信の通常会話を誤検知するため含めない。
const VIEWBOT_SALES_RE =
  /\b(?:buy|cheap|discount|promo|smm)\b.{0,24}\b(?:view|viewer|follow(?:er)?)\s*bots?\b|\b(?:view|viewer|follow(?:er)?)\s*bots?\b.{0,24}\b(?:save\s*\d+\s*%|(?:pricing|smm\s*panel|promo\s*code|discount|for\s*sale)\b)/;
const AUDIENCE_SALES_RE =
  /\b(?:buy|cheap)\s+(?:kick\s+)?(?:real\s+|active\s+|live\s+|cheap\s+)?(?:viewers|followers)\b|\b(?:viewers|followers)\b.{0,12}\b(?:save\s*\d+\s*%|smm\s*panel\b)|\bsmm\s*panel\b.{0,24}\b(?:viewers|followers)\b/;
// 購入を止める注意喚起 ("Please don't buy viewbots" など) は販売判定から除く。
const NEGATED_SALES_RE =
  /\b(?:don\s*t|do\s+not|never|not\s+to|stop|avoid)\s+(?:buy|buying)\s+(?:(?:kick|real|active|live|cheap|fake|any)\s+)*(?:(?:view|viewer|follow(?:er)?)\s*bots?|viewers|followers)\b/g;
// dm-lure も foldWords() に対して単語境界付きで照合する (`Insta360` などの前方一致誤爆を防ぐ)。
// `d\s*i\s*s?\s*c\s*o\s*r\s*d`: sanitizeMessage が `$` を落とすので `di$cord` は `dicord` で届く。
const DM_LURE_RE =
  /^(?:add|ad\s+d|dm|message|contact|hit)\s+me\s+(?:on|at|via)\s+(?:d\s*i\s*s?\s*c\s*o\s*r\s*d|t\s*e\s*l\s*e\s*g\s*r\s*a\s*m|t\s*g|insta(?:gram)?|w\s*h\s*a\s*t\s*s\s*a\s*p\s*p|snap(?:chat)?)\b/;
const QUOTE_PREFIX_RE = /^[「『"'“‘>]/;
// 以下は foldConfusables() の圧縮形 (空白なし) に当てる。
const GFX_ITEM_RE = /(logo|overlay|emote|banner|panel|gfx)/;
const GFX_WORK_RE = /(design|make|create)/;
const GFX_OFFER_RE = /(cheap|price|pricing|dmme|order|commission|portfolio)/;

const CONFUSABLES = { 0: 'o', 1: 'i', 3: 'e', 4: 'a', 5: 's', 7: 't', '@': 'a', $: 's', '!': 'i', '|': 'l' };

function normalizeForSpam(text) {
  return String(text ?? '')
    .normalize('NFKC')
    .replace(/[\u200B-\u200D\u2060\uFEFF]/g, '')
    .replace(/\p{M}/gu, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function foldConfusables(text) {
  return String(text ?? '')
    .toLowerCase()
    .replace(/[013457@$!|]/g, (c) => CONFUSABLES[c])
    .replace(/[\s._-]+/g, '');
}

// foldConfusables() と違い、区切りを空白1つにして単語を残す。
// `%` の直前の数字は 9 に寄せる (畳み込みで `50%` が `so%` になるのを防ぐ)。
// 語末の `!` `|` は区切り扱いにする (`Buy viewers!` が `viewersi` になると単語境界から漏れる)。
function foldWords(text) {
  return normalizeForSpam(text)
    .replace(/\d+(?=\s*%)/g, '9')
    .toLowerCase()
    .replace(/(?<![!|])[!|]+(?![a-z0-9!|])/g, ' ')
    .replace(/[013457@$!|]/g, (c) => CONFUSABLES[c])
    .replace(/[^\p{L}\p{N}%]+/gu, ' ')
    .trim();
}

// 連投・フラッド判定用の文面。sanitize 前の本文を使い、エモートは名前に展開せず消す
// (展開するとエモートの連呼が同文フラッドに見える)。
function spamText(content) {
  const text = String(content ?? '')
    .replace(/\[emote:\d+:[^\]]*\]/g, '')
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, '');
  return Array.from(text).slice(0, 200).join('');
}

// メモリとログには本文ではなくこのハッシュだけを残す。エモート・記号だけなら ''。
function spamKey(content) {
  const text = spamText(content);
  return text ? crypto.createHash('sha1').update(text).digest('hex').slice(0, 16) : '';
}

// 既存の2種は入力形 (この正規化) も含めて変えない。
function matchesKnownAdTemplate(message) {
  const normalized = String(message ?? '').normalize('NFKC').replace(/[\u200B-\u200D\uFEFF]/g, '').trim();
  return SPAM_PATTERNS.some((re) => re.test(normalized));
}

// 層5の運用フレーズ比較用。sanitizeMessage + NFKC 後の `$` (全角 `＄` 由来を含む) を
// フレーズ側・受信側とも同じように除いてから畳み込む。
function foldPhrase(text) {
  return foldConfusables(normalizeForSpam(sanitizeMessage(text)).replace(/\$/g, ''));
}

function matchContentRule(message, gfxRuleEnabled) {
  const short = message.length <= 200;
  let words = null;
  if (short) {
    words = foldWords(message);
    // 否定句を空白1つに縮めると前後の語が 24 文字以内に近づいて誤爆するため、
    // 元の長さ (最低25文字) の空白で置き換えて距離を保つ。
    const wordsForSales = words.replace(NEGATED_SALES_RE, (m) => ' '.repeat(Math.max(m.length, 25)));
    if (VIEWBOT_SALES_RE.test(wordsForSales) || AUDIENCE_SALES_RE.test(wordsForSales)) return 'viewbot-sales';
  }
  if (message.length <= 60 && !QUOTE_PREFIX_RE.test(normalizeForSpam(message))) {
    words ??= foldWords(message);
    if (DM_LURE_RE.test(words)) return 'dm-lure';
  }
  if (gfxRuleEnabled && short) {
    const compact = foldConfusables(normalizeForSpam(message));
    if (GFX_ITEM_RE.test(compact) && GFX_WORK_RE.test(compact) && GFX_OFFER_RE.test(compact)) return 'gfx-sales';
  }
  return null;
}

// badges の実構造は未確認なので、文字列配列とオブジェクト配列の両方を受ける。
// 読めなければ空集合 (= 免除しない)。
function parseBadges(badges) {
  const out = new Set();
  if (!Array.isArray(badges)) return out;
  for (const badge of badges) {
    const name = typeof badge === 'string' ? badge : (badge?.type ?? badge?.name ?? badge?.text);
    if (typeof name === 'string' && name) out.add(name.toLowerCase());
  }
  return out;
}

function isExemptAuthor(payload, username, senderSlug, { slug = '', exemptAuthors = [], exemptBadges = [] } = {}) {
  const names = [username, senderSlug].filter(Boolean).map((s) => String(s).toLowerCase());
  const owner = String(slug).toLowerCase();
  if (owner && names.includes(owner)) return true;
  if (names.some((name) => exemptAuthors.includes(name))) return true;
  const badges = parseBadges(payload?.sender?.identity?.badges);
  return exemptBadges.some((badge) => badges.has(badge));
}

function capMap(map, max) {
  while (map.size > max) map.delete(map.keys().next().value);
}

// 触った要素を末尾へ移して、上限超過時に古いものから捨てる。
function touchEntry(map, key, create, max) {
  const value = map.get(key) ?? create();
  map.delete(key);
  map.set(key, value);
  capMap(map, max);
  return value;
}

function pushWindow(times, t, windowMs, maxLength) {
  const kept = (times || []).filter((ts) => t - ts <= windowMs);
  kept.push(t);
  return kept.slice(-maxLength);
}

function createSpamDetector(
  config = {},
  {
    // now は窓・掃除・再読込の間隔を測る単調時計、wallNow は時刻の表示だけに使う。
    now = () => performance.now(),
    wallNow = () => Date.now(),
    readFile = fs.readFileSync,
    statFile = fs.statSync,
    log: logFn = () => {},
  } = {},
) {
  const cfg = { ...SPAM_DEFAULTS, ...config };
  for (const [name, min] of Object.entries(SPAM_MINIMUMS)) {
    const value = Number(cfg[name]);
    cfg[name] = Number.isFinite(value) ? Math.max(min, value) : SPAM_DEFAULTS[name];
  }
  const authors = new Map();
  const floods = new Map();
  const droppedByReason = Object.fromEntries(Object.keys(SPAM_REASON_LAYERS).map((reason) => [reason, 0]));
  let droppedTotal = 0;
  let lastDroppedAt = null;
  let lastDroppedReason = null;
  const since = new Date(wallNow()).toISOString();
  let lastPruneMs = now();
  let phrases = [];
  let phrasesSignature = null;
  let phrasesCheckedMs = null;

  function drop(reason) {
    droppedTotal += 1;
    droppedByReason[reason] += 1;
    lastDroppedAt = new Date(wallNow()).toISOString();
    lastDroppedReason = reason;
    return { reason, layer: SPAM_REASON_LAYERS[reason] };
  }

  // ファイルが無い・読めないときは空リスト。正規表現は受け付けず部分一致だけ。
  function reloadPhrases() {
    if (!cfg.phrasesFile) return;
    const t = now();
    if (phrasesCheckedMs !== null && t - phrasesCheckedMs < cfg.phrasesReloadSec * 1000) return;
    phrasesCheckedMs = t;
    let stat = null;
    try {
      stat = statFile(cfg.phrasesFile);
    } catch {
      /* missing */
    }
    const signature = stat ? `${stat.mtimeMs}:${stat.ctimeMs}:${stat.size}` : 'missing';
    if (signature === phrasesSignature) return;
    const hadPhrases = phrases.length > 0;
    phrasesSignature = signature;
    phrases = [];
    if (!stat) {
      if (hadPhrases) logFn('spam phrases reloaded (n=0)');
      return;
    }
    if (stat.size > PHRASES_MAX_BYTES || stat.isFile?.() === false) {
      logFn(`spam phrases ignored: too large or not a regular file (size=${stat.size})`);
      return;
    }
    let text;
    try {
      text = String(readFile(cfg.phrasesFile, 'utf8'));
    } catch (err) {
      logFn(`spam phrases unreadable (${err?.code || 'error'})`);
      return;
    }
    let count = 0;
    let tooShort = 0;
    for (const rawLine of text.split('\n')) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      if (count >= PHRASES_MAX_LINES) break;
      count += 1;
      const phrase = foldPhrase(line.slice(0, PHRASE_MAX_CHARS));
      if (phrase.length < PHRASE_MIN_CHARS) tooShort += 1;
      else phrases.push(phrase);
    }
    logFn(`spam phrases reloaded (n=${phrases.length}${tooShort ? `, ignored_short=${tooShort}` : ''})`);
  }

  // 無状態の判定 (層1・層5)。message は sanitize 後の本文。
  function classifyContent({ message }) {
    if (!cfg.enabled) return null;
    if (matchesKnownAdTemplate(message)) return drop('known-ad-template');
    if (!cfg.contentEnabled) return null;
    const rule = matchContentRule(message, cfg.gfxRuleEnabled);
    if (rule) return drop(rule);
    reloadPhrases();
    if (phrases.length) {
      const compact = foldPhrase(message);
      if (phrases.some((phrase) => compact.includes(phrase))) return drop('operator-phrase');
    }
    return null;
  }

  function prune(t) {
    if (t - lastPruneMs < SPAM_PRUNE_INTERVAL_MS) return;
    lastPruneMs = t;
    const cutoff = t - Math.max(cfg.repeatWindowSec, cfg.burstWindowSec, cfg.floodWindowSec) * 1000;
    for (const map of [authors, floods]) {
      for (const [key, entry] of map) {
        if (entry.last < cutoff) map.delete(key);
      }
    }
  }

  // 状態を持つ判定 (層2・層3)。落とすメッセージも記録し、続く間は落とし続ける。
  // content は sanitize 前の本文。
  function classifyBehavior({ authorKey, content }) {
    if (!cfg.enabled) return null;
    const t = now();
    prune(t);
    const text = spamText(content);
    const textKey = spamKey(content);
    let reason = null;

    if (cfg.repeatEnabled || cfg.burstEnabled) {
      const author = touchEntry(authors, authorKey, () => ({ ts: [], keys: new Map(), last: t }), cfg.maxAuthors);
      author.last = t;
      if (cfg.repeatEnabled && textKey) {
        const next = pushWindow(author.keys.get(textKey), t, cfg.repeatWindowSec * 1000, cfg.repeatMax + 1);
        author.keys.delete(textKey);
        author.keys.set(textKey, next);
        capMap(author.keys, SPAM_KEYS_PER_AUTHOR);
        if (next.length > cfg.repeatMax) reason = 'author-repeat';
      }
      // burst は文面を問わないので、エモートや記号だけの投稿も数える。
      if (cfg.burstEnabled) {
        author.ts = pushWindow(author.ts, t, cfg.burstWindowSec * 1000, cfg.burstMax + 1);
        if (author.ts.length > cfg.burstMax) reason ??= 'author-burst';
      }
    }

    // 短い相槌や同じ文字の連打は、文字の種類数と長さで層3の対象から外す。
    if (cfg.floodEnabled && textKey) {
      const chars = Array.from(text);
      if (chars.length >= cfg.floodMinLen && new Set(chars).size >= cfg.floodMinDistinctChars) {
        const flood = touchEntry(floods, textKey, () => ({ authors: new Map(), last: t }), cfg.maxKeys);
        flood.last = t;
        for (const [key, lastTs] of flood.authors) {
          if (t - lastTs > cfg.floodWindowSec * 1000) flood.authors.delete(key);
        }
        flood.authors.delete(authorKey);
        flood.authors.set(authorKey, t);
        capMap(flood.authors, cfg.floodMinAuthors * 4);
        if (flood.authors.size >= cfg.floodMinAuthors) reason ??= 'cross-account-flood';
      }
    }

    return reason ? drop(reason) : null;
  }

  return {
    classifyContent,
    classifyBehavior,
    stats: () => ({
      enabled: cfg.enabled,
      dropped_total: droppedTotal,
      dropped_by_reason: { ...droppedByReason },
      last_dropped_at: lastDroppedAt,
      last_dropped_reason: lastDroppedReason,
      since,
      tracked_authors: authors.size,
      tracked_keys: floods.size,
      phrases_loaded: phrases.length,
    }),
    size: () => ({ authors: authors.size, floods: floods.size }),
  };
}

// 同じ reason+hash のログは intervalMs に1行まで。check() は出力してよいときに
// それまで抑えた件数を、抑えるときに null を返す。
function createSpamLogGate({ now = () => performance.now(), intervalMs = 60000, ttlMs = 600000, maxEntries = 1000 } = {}) {
  const entries = new Map();
  let lastPruneMs = now();
  return {
    check(key) {
      const t = now();
      if (t - lastPruneMs >= intervalMs) {
        lastPruneMs = t;
        for (const [name, entry] of entries) {
          if (t - entry.loggedAt >= ttlMs) entries.delete(name);
        }
      }
      const entry = entries.get(key);
      if (entry && t - entry.loggedAt < intervalMs) {
        entry.suppressed += 1;
        return null;
      }
      entries.delete(key);
      entries.set(key, { loggedAt: t, suppressed: 0 });
      capMap(entries, maxEntries);
      return entry?.suppressed ?? 0;
    },
    size: () => entries.size,
  };
}

const spamDetector = createSpamDetector(SPAM_CONFIG, { log });
const spamLogGate = createSpamLogGate();
let lastSpamStatsWriteMs = -Infinity;

function writeStateWithSpam(patch = {}) {
  lastSpamStatsWriteMs = performance.now();
  writeState({ ...patch, spam: spamDetector.stats() });
}

// 本文はログに出さない (ハッシュのみ)。raw.log にも overlay にも流さない。
function dropSpam(verdict, { msgId, author, authorKey, content }) {
  markRecentId(msgId);
  const hash = spamKey(content).slice(0, 8) || '-';
  // 投稿者単位の理由は、別の投稿者どうしでログを抑え合わないようキーに含める。
  const gateKey = verdict.reason.startsWith('author-')
    ? `${verdict.reason}:${authorKey}:${hash}`
    : `${verdict.reason}:${hash}`;
  const suppressed = spamLogGate.check(gateKey);
  if (suppressed !== null) {
    log(
      `spam dropped (author=${sanitizeMetadataToken(author, 80)}, reason=${verdict.reason}) layer=${verdict.layer} h=${hash}${suppressed ? ` suppressed=${suppressed}` : ''}`,
    );
  }
  // フラッド中の同期書き込みを間引く。
  if (performance.now() - lastSpamStatsWriteMs >= SPAM_STATS_WRITE_SEC * 1000) writeStateWithSpam();
}

function trimRawLog() {
  let text = '';
  try {
    text = fs.readFileSync(RAW_LOG, 'utf8');
  } catch {
    return;
  }
  const lines = text.split('\n').filter((l) => l.length > 0);
  if (lines.length <= RAW_LOG_MAX_LINES) return;
  const kept = lines.slice(-RAW_LOG_MAX_LINES);
  try {
    fs.writeFileSync(RAW_LOG, kept.join('\n') + '\n');
    log(`raw.log を ${lines.length} 行から ${kept.length} 行へ切り詰め (fetch 滞留)`);
  } catch {
    /* best effort */
  }
}

function appendComment(msgId, stableId, login, displayName, line) {
  fs.appendFileSync(
    RAW_LOG,
    `id=${sanitizeMetadataToken(msgId)}\tuser-id=${sanitizeMetadataToken(stableId)}\tlogin=${sanitizeMetadataToken(login, 80)}\tdisplay=${String(displayName ?? '').replace(/[\t\r\n]/g, ' ').trim()}\tflags=\t${line}\n`,
  );
  trimRawLog();
}

async function notifyOverlay(line) {
  if (!OVERLAY_NOTIFY) return;
  try {
    const { execFile } = await import('node:child_process');
    execFile('./overlay_notify.sh', ['chat', 'Kick コメント受信', line, 'info'], { timeout: 5000 }, () => {});
  } catch {
    /* overlay notification is best effort */
  }
}

function handleKickEvent(eventName, rawData) {
  if (!String(eventName || '').includes('ChatMessage')) return;
  let payload;
  try {
    payload = typeof rawData === 'string' ? JSON.parse(rawData) : rawData;
  } catch {
    return;
  }
  const msgId = String(payload?.id ?? '').replace(/[^A-Za-z0-9-]/g, '');
  const username = sanitizeUser(payload?.sender?.username);
  const senderSlug = String(payload?.sender?.slug ?? '');
  const stableUserId = payload?.sender?.id ?? payload?.sender?.user_id ?? '';
  const message = sanitizeMessage(payload?.content);
  if (!message || !username) return;
  if (isIgnoredAuthor(payload?.sender?.username, senderSlug)) return;
  // 再配信を連投と数えないよう、スパム判定より先に msg-id で重複を除く。
  compactRecentIds();
  if (msgId && recentIdSeen(msgId)) return;

  if (SPAM_CONFIG.enabled && !isExemptAuthor(payload, username, senderSlug, SPAM_EXEMPTIONS)) {
    const authorKey =
      stableUserId !== ''
        ? `uid:${stableUserId}`
        : senderSlug
          ? `slug:${senderSlug.toLowerCase()}`
          : `name:${username.toLowerCase()}`;
    // Spam patterns are written for the sanitized form (sanitizeMessage strips
    // `$` and metacharacters); the repeat/flood keys use the raw content.
    const verdict =
      spamDetector.classifyContent({ message }) ??
      spamDetector.classifyBehavior({ authorKey, content: payload?.content });
    if (verdict) {
      dropSpam(verdict, { msgId, author: senderSlug || username, authorKey, content: payload?.content });
      return;
    }
  }

  const line = `${username}: ${message}`;
  try {
    appendComment(msgId || `nid-${Date.now()}`, stableUserId, senderSlug, username, line);
  } catch (err) {
    log(`raw.log 追記に失敗: ${err?.message || err}`);
    return;
  }
  if (msgId) markRecentId(msgId);
  writeStateWithSpam({ last_message_at: nowIso() });
  notifyOverlay(line);
}

// Node 標準の WebSocket では Origin を指定できないため、Kick realtime 用に必要な
// handshake header を制御できる最小実装を使う。permessage-deflate は negotiate しない。
class KickWebSocket {
  constructor(url, options = {}) {
    this.url = new URL(url);
    this.headers = options.headers || {};
    this.buffer = Buffer.alloc(0);
    this.handshakeDone = false;
    this.closed = false;
    this.closeSent = false;
    this.closeCode = null;
    this.closeReason = '';
    this.fragments = [];
    this.fragmentOpcode = 0;
    this.socket = null;
    this.handshakeTimer = null;
    this.connect();
  }

  fire(type, event = {}) {
    const handler = this[`on${type}`];
    if (typeof handler === 'function') {
      try {
        handler(event);
      } catch (err) {
        log(`websocket handler error (${type}): ${err?.message || err}`);
      }
    }
  }

  connect() {
    const secure = this.url.protocol === 'wss:';
    if (!secure && this.url.protocol !== 'ws:') {
      queueMicrotask(() => this.fire('error', { message: `unsupported websocket scheme: ${this.url.protocol}` }));
      return;
    }
    const host = this.url.hostname.replace(/^\[|\]$/g, '');
    const port = Number(this.url.port || (secure ? 443 : 80));
    const connectOptions = secure ? { host, port, servername: host } : { host, port };
    this.socket = secure ? tls.connect(connectOptions) : net.connect(connectOptions);
    this.socket.setNoDelay(true);

    const beginHandshake = () => {
      const key = crypto.randomBytes(16).toString('base64');
      this.expectedAccept = crypto
        .createHash('sha1')
        .update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11')
        .digest('base64');
      const pathPart = `${this.url.pathname || '/'}${this.url.search || ''}`;
      const hostHeader = this.url.host;
      const lines = [
        `GET ${pathPart} HTTP/1.1`,
        `Host: ${hostHeader}`,
        'Upgrade: websocket',
        'Connection: Upgrade',
        `Sec-WebSocket-Key: ${key}`,
        'Sec-WebSocket-Version: 13',
      ];
      for (const [name, value] of Object.entries(this.headers)) lines.push(`${name}: ${value}`);
      this.socket.write(lines.join('\r\n') + '\r\n\r\n');
    };

    if (secure) this.socket.once('secureConnect', beginHandshake);
    else this.socket.once('connect', beginHandshake);

    this.handshakeTimer = setTimeout(() => {
      if (!this.handshakeDone) {
        this.fire('error', { message: 'websocket handshake timeout' });
        this.close();
      }
    }, HTTP_TIMEOUT_MS);

    this.socket.on('data', (chunk) => this.onSocketData(chunk));
    this.socket.on('error', (err) => this.fire('error', { message: err?.message || 'socket error' }));
    this.socket.on('close', () => {
      if (this.closed) return;
      this.closed = true;
      clearTimeout(this.handshakeTimer);
      this.fire('close', { code: this.closeCode ?? 1006, reason: this.closeReason || '' });
    });
  }

  onSocketData(chunk) {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    if (!this.handshakeDone) {
      const end = this.buffer.indexOf('\r\n\r\n');
      if (end === -1) {
        if (this.buffer.length > 16384) {
          this.fire('error', { message: 'websocket handshake response too large' });
          this.close();
        }
        return;
      }
      const head = this.buffer.subarray(0, end).toString('latin1');
      const rest = this.buffer.subarray(end + 4);
      if (!/^HTTP\/1\.1 101(?:\s|$)/.test(head)) {
        const status = head.split('\r\n', 1)[0] || 'empty handshake response';
        this.fire('error', { message: `websocket handshake failed: ${status}` });
        this.close();
        return;
      }
      const headers = new Map();
      for (const line of head.split('\r\n').slice(1)) {
        const idx = line.indexOf(':');
        if (idx > 0) headers.set(line.slice(0, idx).trim().toLowerCase(), line.slice(idx + 1).trim());
      }
      if ((headers.get('sec-websocket-accept') || '') !== this.expectedAccept) {
        this.fire('error', { message: 'websocket handshake accept mismatch' });
        this.close();
        return;
      }
      this.handshakeDone = true;
      clearTimeout(this.handshakeTimer);
      this.buffer = rest;
      this.fire('open');
    }
    this.parseFrames();
  }

  parseFrames() {
    for (;;) {
      if (this.buffer.length < 2) return;
      const b0 = this.buffer[0];
      const b1 = this.buffer[1];
      const fin = (b0 & 0x80) !== 0;
      const opcode = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let length = b1 & 0x7f;
      let offset = 2;
      if (length === 126) {
        if (this.buffer.length < offset + 2) return;
        length = this.buffer.readUInt16BE(offset);
        offset += 2;
      } else if (length === 127) {
        if (this.buffer.length < offset + 8) return;
        const bigLength = this.buffer.readBigUInt64BE(offset);
        if (bigLength > BigInt(16 * 1024 * 1024)) {
          this.fire('error', { message: 'websocket frame too large' });
          this.close();
          return;
        }
        length = Number(bigLength);
        offset += 8;
      }
      const maskLength = masked ? 4 : 0;
      if (this.buffer.length < offset + maskLength + length) return;
      let payload = this.buffer.subarray(offset + maskLength, offset + maskLength + length);
      if (masked) {
        const mask = this.buffer.subarray(offset, offset + 4);
        const unmasked = Buffer.alloc(length);
        for (let i = 0; i < length; i += 1) unmasked[i] = payload[i] ^ mask[i % 4];
        payload = unmasked;
      }
      this.buffer = this.buffer.subarray(offset + maskLength + length);

      if (opcode === 8) {
        this.closeCode = payload.length >= 2 ? payload.readUInt16BE(0) : 1000;
        this.closeReason = payload.subarray(2).toString('utf8');
        if (!this.closeSent) {
          this.closeSent = true;
          this.sendFrame(8, payload);
        }
        try {
          const socket = this.socket;
          socket?.end();
          if (socket) {
            setTimeout(() => {
              try {
                socket.destroy();
              } catch {
                /* already closed */
              }
            }, 1000).unref();
          }
        } catch {
          /* already closing */
        }
        continue;
      }
      if (opcode === 9) {
        this.sendFrame(10, payload);
        continue;
      }
      if (opcode === 10) continue;
      if (opcode === 1 || opcode === 2) {
        if (fin) this.deliverMessage(opcode, payload);
        else {
          this.fragmentOpcode = opcode;
          this.fragments = [payload];
        }
        continue;
      }
      if (opcode === 0) {
        this.fragments.push(payload);
        if (fin) {
          this.deliverMessage(this.fragmentOpcode, Buffer.concat(this.fragments));
          this.fragments = [];
          this.fragmentOpcode = 0;
        }
      }
    }
  }

  deliverMessage(opcode, payload) {
    if (opcode === 1) this.fire('message', { data: payload.toString('utf8') });
  }

  sendFrame(opcode, payload = Buffer.alloc(0)) {
    if (this.closed || !this.socket || this.socket.destroyed) return false;
    const body = Buffer.isBuffer(payload) ? payload : Buffer.from(payload);
    const mask = crypto.randomBytes(4);
    let header;
    if (body.length < 126) {
      header = Buffer.alloc(2);
      header[1] = 0x80 | body.length;
    } else if (body.length < 65536) {
      header = Buffer.alloc(4);
      header[1] = 0x80 | 126;
      header.writeUInt16BE(body.length, 2);
    } else {
      header = Buffer.alloc(10);
      header[1] = 0x80 | 127;
      header.writeBigUInt64BE(BigInt(body.length), 2);
    }
    header[0] = 0x80 | opcode;
    const masked = Buffer.alloc(body.length);
    for (let i = 0; i < body.length; i += 1) masked[i] = body[i] ^ mask[i % 4];
    try {
      this.socket.write(Buffer.concat([header, mask, masked]));
      return true;
    } catch {
      return false;
    }
  }

  sendText(text) {
    return this.sendFrame(1, Buffer.from(String(text), 'utf8'));
  }

  close() {
    if (this.closed) return;
    if (this.handshakeDone && !this.closeSent) {
      this.closeSent = true;
      this.sendFrame(8, Buffer.alloc(0));
    }
    try {
      const socket = this.socket;
      socket?.end();
      if (socket) {
        setTimeout(() => {
          try {
            socket.destroy();
          } catch {
            /* already closed */
          }
        }, 1000).unref();
      }
    } catch {
      /* already closing */
    }
  }
}

function makeHttpError(prefix, res) {
  const err = new Error(`${prefix}: HTTP ${res.status}`);
  err.status = res.status;
  err.errorCode = res.status;
  return err;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: {
      Accept: 'application/json',
      'User-Agent': BROWSER_UA,
      ...(options.headers || {}),
    },
    signal: AbortSignal.timeout(HTTP_TIMEOUT_MS),
  });
  if (!res.ok) throw makeHttpError(options.errorPrefix || 'request failed', res);
  return res.json();
}

async function postJson(url, body, errorPrefix) {
  return fetchJson(url, {
    method: 'POST',
    errorPrefix,
    headers: {
      'Content-Type': 'application/json',
      Origin: KICK_BROWSER_ORIGIN,
      Referer: `${KICK_BROWSER_ORIGIN}/`,
    },
    body: JSON.stringify(body),
  });
}

async function resolveChannelInfo({ requireChannelId = true } = {}) {
  const configuredChatroom = process.env.KICK_CHATROOM_ID;
  const configuredChannel = process.env.KICK_CHANNEL_ID;
  let chatroomId = configuredChatroom && /^\d+$/.test(configuredChatroom) ? Number(configuredChatroom) : null;
  let channelId = configuredChannel && /^\d+$/.test(configuredChannel) ? Number(configuredChannel) : null;
  if (chatroomId !== null && channelId !== null) return { chatroomId, channelId };

  const body = await fetchJson(`${CHANNEL_API_BASE}/${encodeURIComponent(SLUG)}`, {
    errorPrefix: 'channel lookup failed',
  });
  if (chatroomId === null) {
    const id = body?.chatroom?.id;
    if (!id) throw new Error('channel lookup returned no chatroom id');
    chatroomId = Number(id);
  }
  if (channelId === null) {
    const id = body?.chatroom?.chatable_id ?? body?.chatroom?.channel_id ?? body?.id;
    if (!id && requireChannelId) throw new Error('channel lookup returned no channel id');
    if (id) channelId = Number(id);
  }
  return { chatroomId, channelId };
}

function providerConnection(negotiation, provider) {
  const connections = negotiation?.data?.connections;
  if (!Array.isArray(connections)) return null;
  return connections.find((item) => item?.provider === provider) || null;
}

async function negotiateProvider(channelId, clientId, provider) {
  const body = {
    client: { id: clientId, type: 'web' },
    capabilities: { accepted_providers: [{ provider }] },
  };
  const negotiation = await postJson(
    `${WEB_API_BASE}/realtime/channels/${encodeURIComponent(String(channelId))}/chat/connection`,
    body,
    `${provider} negotiation failed`,
  );
  const connection = providerConnection(negotiation, provider);
  if (!connection?.credentials) throw new Error(`${provider} negotiation returned no credentials`);
  return connection;
}

async function fetchCentrifugoToken(clientId) {
  const body = await postJson(`${WEB_API_BASE}/realtime/auth/connection`, { client_id: clientId }, 'centrifugo auth failed');
  const token = body?.data?.token;
  if (!token || typeof token !== 'string') throw new Error('centrifugo auth returned no token');
  return token;
}

function buildPusherUrl(credentials) {
  const appKey = String(credentials?.app_key || '');
  const cluster = String(credentials?.cluster || '');
  if (!appKey || !cluster) throw new Error('pusher negotiation returned no app_key/cluster');
  return PUSHER_WS_URL_TEMPLATE.replaceAll('{app_key}', encodeURIComponent(appKey)).replaceAll(
    '{cluster}',
    encodeURIComponent(cluster),
  );
}

function closeCategory(code) {
  const n = Number(code);
  if (n === 4001) return 'upstream/auth';
  if (n === 401 || n === 403) return 'upstream/auth';
  if (n === 103 || n === 109) return 'upstream/auth';
  if ((n >= 3500 && n <= 3999) || (n >= 4500 && n <= 4999)) return 'terminal-upstream';
  if ((n >= 3000 && n <= 3499) || (n >= 4000 && n <= 4499)) return 'upstream-transient';
  return 'transport';
}

function logErrorClassification(provider, code, detail) {
  const category = closeCategory(code);
  if (category === 'upstream/auth') {
    log(`upstream/auth error (provider=${provider}, code=${code}): ${detail || 'rejected by upstream'}`);
  } else {
    log(`${category} error (provider=${provider}, code=${code ?? 'n/a'}): ${detail || 'connection failed'}`);
  }
}

function connectPusher({ url, chatroomId, providerSource }) {
  return new Promise((resolve) => {
    const ws = new KickWebSocket(url, { headers: { 'User-Agent': BROWSER_UA } });
    let settled = false;
    let established = false;
    let activityTimeoutMs = 120000;
    let pingTimer = null;
    let idleTimer = null;
    let errorCode = null;

    const finish = (reason, extra = {}) => {
      if (settled) return;
      settled = true;
      clearInterval(pingTimer);
      clearTimeout(idleTimer);
      try {
        ws.close();
      } catch {
        /* already closing */
      }
      resolve({ provider: 'pusher', providerSource, reason, established, errorCode, ...extra });
    };

    // 無通信が activity_timeout を大きく超えたら、TCP が生きていても接続を捨てる。
    const armIdleTimer = () => {
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => finish('idle-timeout'), activityTimeoutMs + 30000);
    };

    ws.onopen = () => armIdleTimer();
    ws.onerror = (e) => finish(`ws-error: ${e?.message || 'unknown'}`);
    ws.onclose = (e) => {
      if (!errorCode && e?.code) errorCode = e.code;
      finish(`ws-close: ${e?.code ?? ''} ${e?.reason ?? ''}`.trim());
    };

    ws.onmessage = (raw) => {
      armIdleTimer();
      let frame;
      try {
        frame = JSON.parse(raw.data);
      } catch {
        return;
      }

      if (frame.event === 'pusher:connection_established') {
        let info = {};
        try {
          info = JSON.parse(frame.data);
        } catch {
          /* keep defaults */
        }
        established = true;
        if (Number(info.activity_timeout) > 0) activityTimeoutMs = Number(info.activity_timeout) * 1000;
        armIdleTimer();
        ws.sendText(JSON.stringify({ event: 'pusher:subscribe', data: { auth: '', channel: `chatrooms.${chatroomId}.v2` } }));
        clearInterval(pingTimer);
        pingTimer = setInterval(() => {
          try {
            ws.sendText(JSON.stringify({ event: 'pusher:ping', data: {} }));
          } catch {
            finish('ping-send-failed');
          }
        }, Math.max(30000, Math.floor(activityTimeoutMs / 2)));
        log(`connected (provider=pusher, source=${providerSource}, chatroom=${chatroomId}, socket=${info.socket_id ?? '?'})`);
        noteConnected('pusher', {
          chatroom_id: chatroomId,
          socket_id: info.socket_id ?? null,
          last_subscribed_at: nowIso(),
        });
        return;
      }
      if (frame.event === 'pusher:ping') {
        try {
          ws.sendText(JSON.stringify({ event: 'pusher:pong', data: {} }));
        } catch {
          finish('pong-send-failed');
        }
        return;
      }
      if (frame.event === 'pusher:error') {
        let data = frame.data;
        if (typeof data === 'string') {
          try {
            data = JSON.parse(data);
          } catch {
            /* keep text */
          }
        }
        errorCode = data?.code ?? null;
        const detail = data?.message || (typeof frame.data === 'string' ? frame.data : JSON.stringify(frame.data));
        logErrorClassification('pusher', errorCode, detail);
        if (errorCode) established = false;
        finish(`pusher-error:${errorCode ?? 'unknown'}`);
        return;
      }
      handleKickEvent(frame.event, frame.data);
    };
  });
}

function centrifugoRetryableError(code, temporary) {
  const n = Number(code);
  return n < 100 || temporary === true || n === 109;
}

function centrifugoDisconnectTerminal(disconnect) {
  const code = Number(disconnect?.code);
  if ((code >= 3500 && code <= 3999) || (code >= 4500 && code <= 4999)) return true;
  if (code >= 3000 && code <= 4999) return false;
  return disconnect?.reconnect === false;
}

function connectCentrifugo({ url, token, clientId, chatroomId, channelId }) {
  return new Promise((resolve) => {
    const ws = new KickWebSocket(url, {
      headers: {
        Origin: KICK_BROWSER_ORIGIN,
        'User-Agent': BROWSER_UA,
      },
    });
    let settled = false;
    let established = false;
    let subscribed = false;
    let resubscribeAttempted = false;
    let nextId = 1;
    let connectCommandId = null;
    let subscribeCommandId = null;
    let errorCode = null;
    let idleTimer = null;
    let connectTimer = null;
    let subscribeTimer = null;
    let refreshTimer = null;
    let refreshing = false;
    let pingSec = 0;

    const finish = (reason, extra = {}) => {
      if (settled) return;
      settled = true;
      clearTimeout(idleTimer);
      clearTimeout(connectTimer);
      clearTimeout(subscribeTimer);
      clearTimeout(refreshTimer);
      try {
        ws.close();
      } catch {
        /* already closing */
      }
      resolve({ provider: 'centrifugo', providerSource: 'negotiated', reason, established, subscribed, errorCode, ...extra });
    };

    const sendCommand = (command) => {
      if (!ws.sendText(JSON.stringify(command))) {
        finish('command-send-failed');
        return false;
      }
      return true;
    };

    const armIdleTimer = () => {
      if (!pingSec) return;
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => finish('idle-timeout'), Math.max(10000, pingSec * 1000 + 20000));
    };

    const sendSubscribe = () => {
      subscribeCommandId = nextId++;
      if (!sendCommand({ id: subscribeCommandId, subscribe: { channel: `chatrooms.${chatroomId}.v2` } })) return;
      clearTimeout(subscribeTimer);
      subscribeTimer = setTimeout(() => finish('subscribe-timeout'), 15000);
    };

    const scheduleTokenRefresh = (reply) => {
      clearTimeout(refreshTimer);
      if (reply?.expires === false) return;
      let ttlSec = Number(reply?.ttl);
      if (!Number.isFinite(ttlSec) || ttlSec <= 0) return;
      ttlSec = Math.min(Math.max(1, ttlSec), 86400);
      const refreshAfterSec =
        ttlSec > CENTRIFUGO_REFRESH_MARGIN_SEC
          ? ttlSec - CENTRIFUGO_REFRESH_MARGIN_SEC
          : Math.max(1, Math.floor(ttlSec * 0.7));
      refreshTimer = setTimeout(refreshConnectionToken, refreshAfterSec * 1000);
    };

    const scheduleTokenRefreshRetry = () => {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(refreshConnectionToken, CENTRIFUGO_REFRESH_RETRY_SEC * 1000);
    };

    const refreshConnectionToken = async () => {
      if (settled || refreshing) return;
      refreshing = true;
      let nextToken;
      try {
        nextToken = await fetchCentrifugoToken(clientId);
      } catch (err) {
        refreshing = false;
        if (settled) return;
        log(`token refresh auth failed (code=${stateErrorCode(err) ?? 'n/a'}): ${err?.message || err}; retry in ${CENTRIFUGO_REFRESH_RETRY_SEC}s`);
        scheduleTokenRefreshRetry();
        return;
      }
      if (settled) return;
      sendCommand({ id: nextId++, refresh: { token: nextToken } });
    };

    const handleCommandReply = (frame) => {
      if (frame.error) {
        errorCode = frame.error.code ?? null;
        const retryable = centrifugoRetryableError(errorCode, frame.error.temporary);
        logErrorClassification('centrifugo', errorCode, frame.error.message);
        finish(`centrifugo-error:${errorCode ?? 'unknown'}`, { terminal: !retryable });
        return;
      }
      if (frame.connect) {
        established = true;
        clearTimeout(connectTimer);
        const reportedPingSec = Number(frame.connect.ping) || 0;
        pingSec = reportedPingSec > 0 ? Math.min(Math.max(1, reportedPingSec), 600) : 0;
        armIdleTimer();
        sendSubscribe();
        log(`connected (provider=centrifugo, chatroom=${chatroomId}, channel=${channelId})`);
        noteConnected('centrifugo', { chatroom_id: chatroomId, channel_id: channelId });
        scheduleTokenRefresh(frame.connect);
        return;
      }
      if (frame.subscribe && frame.id === subscribeCommandId) {
        subscribed = true;
        clearTimeout(subscribeTimer);
        writeState({ last_subscribed_at: nowIso() });
        log(`subscribed (provider=centrifugo, channel=chatrooms.${chatroomId}.v2)`);
        return;
      }
      if (frame.refresh) {
        refreshing = false;
        scheduleTokenRefresh(frame.refresh);
      }
    };

    const handleFrame = (frame) => {
      armIdleTimer();
      if (Object.keys(frame).length === 0) {
        ws.sendText('{}');
        return;
      }
      if (frame.id) {
        handleCommandReply(frame);
        return;
      }
      const push = frame.push;
      if (!push) return;
      if (push.disconnect) {
        errorCode = push.disconnect.code ?? errorCode;
        logErrorClassification('centrifugo', errorCode, push.disconnect.reason);
        finish(`centrifugo-disconnect:${errorCode ?? 'unknown'}`, { terminal: centrifugoDisconnectTerminal(push.disconnect) });
        return;
      }
      const unsub = push.unsub || push.unsubscribe;
      if (unsub) {
        errorCode = unsub.code ?? errorCode;
        const unsubCode = Number(errorCode);
        if (unsubCode >= 2500 && unsubCode < 3000 && !resubscribeAttempted && established) {
          resubscribeAttempted = true;
          log(`resubscribe requested by server (code=${errorCode ?? 'unknown'})`);
          sendSubscribe();
          return;
        }
        finish(`centrifugo-unsubscribe:${errorCode ?? 'unknown'}`);
        return;
      }
      const data = push.pub?.data;
      if (!data) return;
      resubscribeAttempted = false;
      handleKickEvent(data.event || push.pub?.tags?.event, data.data);
    };

    ws.onopen = () => {
      connectCommandId = nextId++;
      if (!sendCommand({ id: connectCommandId, connect: { token, name: 'js' } })) return;
      connectTimer = setTimeout(() => finish('connect-timeout'), 15000);
    };
    ws.onerror = (e) => finish(`ws-error: ${e?.message || 'unknown'}`);
    ws.onclose = (e) => {
      if (!errorCode && e?.code) errorCode = e.code;
      finish(`ws-close: ${e?.code ?? ''} ${e?.reason ?? ''}`.trim(), { terminal: closeCategory(e?.code) === 'terminal-upstream' });
    };
    ws.onmessage = (raw) => {
      for (const line of String(raw.data).split('\n')) {
        if (!line.trim()) continue;
        let frame;
        try {
          frame = JSON.parse(line);
        } catch {
          continue;
        }
        handleFrame(frame);
      }
    };
  });
}

async function runConnectionRound(channelInfo) {
  if (PUSHER_URL_OVERRIDE) {
    return connectPusher({ url: PUSHER_URL_OVERRIDE, chatroomId: channelInfo.chatroomId, providerSource: 'override' });
  }

  const clientId = crypto.randomUUID();
  const centrifugoFailures = [];
  let centrifugoTerminal = false;
  try {
    const connection = await negotiateProvider(channelInfo.channelId, clientId, 'centrifugo');
    const url = connection?.credentials?.url;
    if (!url) throw new Error('centrifugo negotiation returned no websocket url');
    const token = await fetchCentrifugoToken(clientId);
    const result = await connectCentrifugo({
      url,
      token,
      clientId,
      chatroomId: channelInfo.chatroomId,
      channelId: channelInfo.channelId,
    });
    if (result.established && result.subscribed) return result;
    centrifugoTerminal = result.terminal === true || closeCategory(result.errorCode) === 'terminal-upstream';
    centrifugoFailures.push(result.reason);
  } catch (err) {
    centrifugoFailures.push(String(err?.message || err));
  }

  const centrifugoSummary = centrifugoFailures.filter(Boolean).join('; ') || 'not offered';
  log(`Centrifugo 接続に失敗 (${centrifugoSummary}) → Pusher dynamic fallback`);
  try {
    const connection = await negotiateProvider(channelInfo.channelId, clientId, 'pusher');
    const url = buildPusherUrl(connection.credentials);
    return await connectPusher({ url, chatroomId: channelInfo.chatroomId, providerSource: 'dynamic' });
  } catch (err) {
    const wrapped = new Error(`centrifugo failed (${centrifugoSummary}); pusher fallback failed (${err?.message || err})`);
    wrapped.errorCode = stateErrorCode(err);
    wrapped.terminal = centrifugoTerminal;
    throw wrapped;
  }
}

let stopping = false;

function backoffMs(backoffSec) {
  const jitterSec = backoffSec * Math.random() * 0.25;
  return Math.round((backoffSec + jitterSec) * 1000);
}

let terminalCloses = 0;
function terminalBackoffMs() {
  const factor = Math.min(2 ** Math.min(terminalCloses, 3), 6);
  terminalCloses += 1;
  return backoffMs(TERMINAL_RECONNECT_SEC * factor);
}

async function main() {
  fs.mkdirSync(CHAT_DIR, { recursive: true });
  if (!fs.existsSync(RAW_LOG)) fs.writeFileSync(RAW_LOG, '');

  let channelInfo = null;
  let backoffSec = RECONNECT_INITIAL_SEC;
  log(`起動 (slug=${SLUG}, pid=${process.pid}, chat_dir=${CHAT_DIR})`);
  writeStateWithSpam({ state: 'starting' });

  while (!stopping) {
    if (channelInfo === null) {
      try {
        const configuredChatroom = process.env.KICK_CHATROOM_ID;
        if (PUSHER_URL_OVERRIDE && configuredChatroom && /^\d+$/.test(configuredChatroom)) {
          channelInfo = { chatroomId: Number(configuredChatroom), channelId: null };
        } else {
          channelInfo = await resolveChannelInfo({ requireChannelId: !PUSHER_URL_OVERRIDE });
        }
        log(`chatroom_id=${channelInfo.chatroomId}, channel_id=${channelInfo.channelId} を解決`);
        writeState({ chatroom_id: channelInfo.chatroomId, channel_id: channelInfo.channelId });
      } catch (err) {
        log(`chatroom/channel 解決に失敗: ${err?.message || err} → ${backoffSec}s 後に再試行`);
        daemonState.consecutive_connect_failures += 1;
        writeState({
          state: 'reconnecting',
          consecutive_connect_failures: daemonState.consecutive_connect_failures,
          last_error_code: stateErrorCode(err),
          last_disconnect_reason: String(err?.message || err),
        });
        await new Promise((r) => setTimeout(r, backoffMs(backoffSec)));
        backoffSec = Math.min(backoffSec * 2, RECONNECT_MAX_SEC);
        continue;
      }
    }

    let result;
    try {
      result = await runConnectionRound(channelInfo);
    } catch (err) {
      result = {
        provider: null,
        reason: String(err?.message || err),
        established: false,
        errorCode: stateErrorCode(err),
        terminal: err?.terminal === true,
      };
    }
    if (stopping) break;

    const reachedChatSubscription = result.established && result.subscribed !== false;
    if (!reachedChatSubscription) {
      noteConnectFailure(result.provider, { errorCode: result.errorCode }, result.reason);
    } else {
      writeState({
        state: 'reconnecting',
        last_disconnect_reason: result.reason,
        last_error_code: result.errorCode ?? null,
      });
    }
    // 一度でも購読できた接続の切断は単発の事故として扱い、待ち時間を短く戻す。
    if (reachedChatSubscription) {
      backoffSec = RECONNECT_INITIAL_SEC;
      terminalCloses = 0;
    }
    const terminalFailure = result.terminal === true || closeCategory(result.errorCode) === 'terminal-upstream';
    const waitMs = terminalFailure ? terminalBackoffMs() : backoffMs(backoffSec);
    noteReconnect(
      `disconnected (provider=${result.provider || 'none'}, category=${closeCategory(result.errorCode)}, terminal=${terminalFailure}, reason=${result.reason}) → ${(waitMs / 1000).toFixed(1)}s 後に再接続`,
    );
    await new Promise((r) => setTimeout(r, waitMs));
    if (!terminalFailure) backoffSec = Math.min(backoffSec * 2, RECONNECT_MAX_SEC);
    // 解決済み id は使い回すが、連続失敗時は取り直して chatroom/channel 変更に追従する。
    if (backoffSec >= RECONNECT_MAX_SEC) channelInfo = null;
  }
}

// import.meta.url は realpath 済みなので argv[1] 側も揃える (相対パスや symlink 経由の
// 起動でも一致させる)。ここを誤ると daemon は何も出さずに終了する。
function isDirectRun() {
  try {
    return import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1] || '')).href;
  } catch {
    return false;
  }
}

// A repository-local delegation shim cannot exec(2) from Node without adding a
// second long-lived process.  It therefore imports this module in the same
// process after proving the canonical target path, and passes that exact
// realpath here.  A generic environment flag is not enough: accidental imports
// in tests or tools must stay inert.  The shim scans this exact contract before
// import so a stale canonical checkout fails closed instead of importing inertly.
export const DELEGATION_CONTRACT = 'same-process-realpath-v1';
function isDelegatedRun() {
  try {
    const selfPath = fs.realpathSync(fileURLToPath(import.meta.url));
    return process.env.KICK_CHAT_DAEMON_DELEGATED === selfPath;
  } catch {
    return false;
  }
}

if (isDirectRun() || isDelegatedRun()) {
  for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP']) {
    process.on(sig, () => {
      stopping = true;
      log(`${sig} 受信 → 終了`);
      process.exit(0);
    });
  }
  main().catch((err) => {
    log(`fatal: ${err?.stack || err}`);
    process.exit(1);
  });
}
