import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

const require = createRequire(import.meta.url);
const {
  broadcastYieldStateFile,
  broadcastYieldAuditFile,
  readBroadcastYieldState,
  broadcastYieldActive,
  broadcastYieldAudit,
} = require('../lib/broadcast_yield.cjs');

function tmpdir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'docich-broadcast-yield-'));
}

function writeState(dir, state) {
  const file = path.join(dir, 'broadcast_yield.json');
  fs.writeFileSync(file, typeof state === 'string' ? state : JSON.stringify(state));
  return file;
}

test('default file names come from env with bounded fallbacks', () => {
  assert.equal(broadcastYieldStateFile({}), 'tmp/state/broadcast_yield.json');
  assert.equal(broadcastYieldAuditFile({}), 'tmp/state/broadcast_yield_audit.jsonl');
  assert.equal(broadcastYieldStateFile({ BROADCAST_YIELD_STATE_FILE: 'x/state.json' }), 'x/state.json');
  assert.equal(broadcastYieldAuditFile({ BROADCAST_YIELD_AUDIT_FILE: 'x/audit.jsonl' }), 'x/audit.jsonl');
});

test('missing broken inactive invalid and expired states are inactive', () => {
  const dir = tmpdir();
  assert.equal(broadcastYieldActive(path.join(dir, 'missing.json')), false);
  for (const state of [
    'not json',
    { active: false, expires_at: Math.floor(Date.now() / 1000) + 60 },
    { active: true },
    { active: true, expires_at: 'soon' },
    { active: true, expires_at: null },
    { active: true, expires_at: 0 },
    { active: true, expires_at: -1 },
    { active: true, expires_at: 1 },
  ]) {
    const file = writeState(dir, state);
    assert.equal(broadcastYieldActive(file), false, JSON.stringify(state));
    assert.equal(readBroadcastYieldState(file), null, JSON.stringify(state));
  }
});

test('active unexpired state is returned without mutation', () => {
  const dir = tmpdir();
  const state = {
    active: true,
    corner: 'weather',
    since: 1,
    expires_at: Math.floor(Date.now() / 1000) + 3600,
  };
  const file = writeState(dir, state);
  assert.equal(broadcastYieldActive(file), true);
  assert.deepEqual(readBroadcastYieldState(file), state);
  assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), state);
});

test('audit appends fixed jsonl and throttles same component action', () => {
  const dir = tmpdir();
  const audit = path.join(dir, 'nested', 'audit.jsonl');
  broadcastYieldAudit('component', 'action', 'detail', audit);
  broadcastYieldAudit('component', 'action', 'detail', audit);
  broadcastYieldAudit('component', 'other', 'detail', audit);
  const rows = fs.readFileSync(audit, 'utf8').trim().split('\n').map((line) => JSON.parse(line));
  assert.equal(rows.length, 2);
  assert.deepEqual(rows.map((row) => row.action), ['action', 'other']);
  for (const row of rows) {
    assert.deepEqual(Object.keys(row).sort(), ['action', 'component', 'detail', 'ts']);
    assert.equal(row.component, 'component');
    assert.equal(row.detail, 'detail');
    assert.match(row.ts, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
  }
});
