'use strict';

// lib/broadcast_yield.cjs - node 側の yield 抑制ゲート（lib/broadcast_yield.sh と同一契約）。
//
// 状態ファイル（既定 tmp/state/broadcast_yield.json）が active=true で
// 期限切れでないときだけ活性。ファイルが無い・壊れている・期限切れなら非活性で、
// 非活性時は呼び出し側の挙動を一切変えない（既定 OFF・fail-closed）。
//
// CommonJS にしているのは、soviet_now 側の既存 ESM facade が createRequire 経由で
// 同期的に委譲するためである。動的 import へ変えると既存の同期 API 契約を壊す。

const fs = require('node:fs');
const path = require('node:path');

function broadcastYieldStateFile(env = process.env) {
  return env.BROADCAST_YIELD_STATE_FILE || 'tmp/state/broadcast_yield.json';
}

function broadcastYieldAuditFile(env = process.env) {
  return env.BROADCAST_YIELD_AUDIT_FILE || 'tmp/state/broadcast_yield_audit.jsonl';
}

function readBroadcastYieldState(stateFile = broadcastYieldStateFile(), nowFn = Date.now) {
  try {
    const state = JSON.parse(fs.readFileSync(stateFile, 'utf8'));
    if (!state || state.active !== true) return null;
    // docich#7599: docich yield_driver.read_yield_state() と同じ fail-closed 検証。
    // undefined/null/文字列/非有限数/非正/期限切れは非活性扱いにする。
    if (typeof state.expires_at !== 'number' || !Number.isFinite(state.expires_at)
        || state.expires_at <= 0 || nowFn() / 1000 > state.expires_at) return null;
    return state;
  } catch {
    return null;
  }
}

function broadcastYieldActive(stateFile = broadcastYieldStateFile(), nowFn = Date.now) {
  return readBroadcastYieldState(stateFile, nowFn) !== null;
}

// shell 版と同じく、同一 component+action は 300 秒スロットルする。
// 実況 SE や render ループのように高頻度で抑制が発火する経路でも
// 監査ファイルが際限なく育たないようにする防衛。
function broadcastYieldAudit(component, action, detail = '', auditFile = broadcastYieldAuditFile()) {
  try {
    if (fs.existsSync(auditFile)) {
      const lines = fs.readFileSync(auditFile, 'utf8').trim().split('\n').slice(-200);
      for (let i = lines.length - 1; i >= 0; i -= 1) {
        let row = null;
        try { row = JSON.parse(lines[i]); } catch { continue; }
        if (row.component === component && row.action === action) {
          const last = Date.parse(row.ts);
          if (Number.isFinite(last) && Date.now() - last < 300000) return;
          break;
        }
      }
    }
    fs.mkdirSync(path.dirname(auditFile), { recursive: true });
    fs.appendFileSync(auditFile, JSON.stringify({
      ts: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'),
      component,
      action,
      detail,
    }) + '\n');
  } catch {
    // 監査失敗で本体を止めない
  }
}

module.exports = {
  broadcastYieldStateFile,
  broadcastYieldAuditFile,
  readBroadcastYieldState,
  broadcastYieldActive,
  broadcastYieldAudit,
};
