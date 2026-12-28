import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

// Canonical behavior contracts shared with the legacy Soviet builder. Standalone
// Soviet template/view probes stay outside this file until the direct-overlay
// template boundary is redesigned.
const isolatedDocichRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'docich-broadcast-state-root-'));
process.env.DOCICH_ROOT = isolatedDocichRoot;
process.on('exit', () => fs.rmSync(isolatedDocichRoot, { recursive: true, force: true }));
const {
  buildDirectBroadcastOverlayState,
  extractLegacyOverlayLineSegments,
  extractLegacyOverlayText,
  parseLegacyEventOverlayDocument,
} = await import('../overlays/direct_broadcast_overlay_state.mjs');

test('legacy status HTML is consumed as read-only plain text without presentation markup', () => {
  const html = '<meta http-equiv="refresh" content="2"><pre>'
    + '<span style="color:#22c55e">● RUNNING</span> &lt;safe&gt; &amp; ready\n次の行'
    + '</pre>';
  assert.equal(extractLegacyOverlayText(html), '● RUNNING <safe> & ready\n次の行');
  assert.equal(extractLegacyOverlayText('<main>no pre</main>'), '');
});


test('legacy overlay color spans become allowlisted text segments without markup', () => {
  const html = '<pre>'
    + '<span style="color:#94a3b8"> 3801</span>│<span style="color:#facc15">\\</span>\n'
    + '<span style="color:#22d3ee">│</span><span style="font-weight:700"> SOREN/FFMPEG </span>'
    + '<span style="opacity:.68">dim note</span>\n'
    + '<span style="color:red;behavior:url(x.htc)">evil</span><script>alert(1)</script>\n'
    + 'plain &lt;tag&gt; line\n'
    + '</pre>';
  assert.deepEqual(extractLegacyOverlayLineSegments(html), [
    [
      { t: ' 3801', c: '#94a3b8' },
      { t: '│' },
      { t: '\\', c: '#facc15' },
    ],
    [
      { t: '│', c: '#22d3ee' },
      { t: ' SOREN/FFMPEG ', b: 1 },
      { t: 'dim note', o: '.68' },
    ],
    [{ t: 'evil' }, { t: 'alert(1)' }],
    [{ t: 'plain <tag> line' }],
  ]);
  assert.deepEqual(extractLegacyOverlayLineSegments('<main>no pre</main>'), []);
});


test('event adapter retains toast, work, generator, and visibility features', () => {
  const html = `
const EVENTS = [{"ts":1780000000,"category":"chat","title":"viewer","body":"semi;colon"}];
const WORK = {"active":true,"title":"Codex","body":"testing","ts":1779999990};
const GEN = [{"key":"radio","icon":"📻","label":"ラジオ生成中","ts":1779999995}];
const VISIBLE_SEC = 24;
`;
  assert.deepEqual(parseLegacyEventOverlayDocument(html), {
    events: [{ ts: 1780000000, category: 'chat', title: 'viewer', body: 'semi;colon' }],
    work: { active: true, title: 'Codex', body: 'testing', ts: 1779999990 },
    generators: [{ key: 'radio', icon: '📻', label: 'ラジオ生成中', ts: 1779999995 }],
    visibleSec: 24,
  });
});


test('broadcast state carries every legacy line and no source paths', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'soren-broadcast-overlay-'));
  const stats = path.join(temp, 'stats.html');
  const ops = path.join(temp, 'ops.html');
  const event = path.join(temp, 'event.html');
  fs.writeFileSync(stats, '<pre>STAT 1\nSTAT 2\nSTAT 3</pre>');
  fs.writeFileSync(ops, '<pre><span style="color:#22c55e">OPS 1</span>\nOPS 2</pre>');
  fs.writeFileSync(event, `
const EVENTS = [];
const WORK = {};
const GEN = [];
const VISIBLE_SEC = 18;
`);
  const state = buildDirectBroadcastOverlayState({
    sources: { statsHtmlFile: stats, opsHtmlFile: ops, eventHtmlFile: event },
  }, 1780000000123);
  assert.equal(state.version, 1);
  assert.equal(state.updatedAt, 1780000000);
  assert.equal(state.feeds.showStatusG.text, 'STAT 1\nSTAT 2\nSTAT 3');
  assert.deepEqual(state.feeds.showStatusG.segments, [[{ t: 'STAT 1' }], [{ t: 'STAT 2' }], [{ t: 'STAT 3' }]]);
  assert.equal(state.feeds.showStatusG.lineCount, 3);
  assert.equal(state.feeds.showStatus.text, 'OPS 1\nOPS 2');
  assert.equal(state.feeds.showStatus.segments, undefined, 'ops feed stays plain text to keep the state payload lean');
  assert.equal(state.feeds.showStatus.lineCount, 2);
  assert.equal(state.notifications.visibleSec, 18);
  assert.doesNotMatch(JSON.stringify(state), new RegExp(temp.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  fs.rmSync(temp, { recursive: true, force: true });
});


test('nethack feed streams the corner action log only while nethack is the current game', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'docich-broadcast-nethack-'));
  const nhLog = path.join(temp, 'nethack_action_log.txt');
  const curGame = path.join(temp, 'current_game');
  fs.writeFileSync(nhLog, '12:00:01 key:h\n12:00:02 key:j\n--- 2 件のアクションを実行 ---\n');
  fs.writeFileSync(curGame, 'nethack\n');
  const sources = { nethackLogFile: nhLog, currentGameFile: curGame };
  const active = buildDirectBroadcastOverlayState({ sources });
  assert.equal(active.feeds.nethack.active, true);
  assert.equal(active.feeds.nethack.lineCount, 3);
  assert.match(active.feeds.nethack.logLines.join('\n'), /key:h/);
  assert.equal(active.feeds.nethack.available, true);
  fs.writeFileSync(curGame, 'sorengame\n');
  const inactive = buildDirectBroadcastOverlayState({ sources });
  assert.equal(inactive.feeds.nethack.active, false);
  assert.equal(inactive.feeds.nethack.lineCount, 0);
  assert.equal(inactive.feeds.nethack.available, false);
  fs.rmSync(temp, { recursive: true, force: true });
});


test('broadcast state publishes only bounded finite direct-stream system metrics', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'soren-broadcast-system-metrics-'));
  const status = path.join(temp, 'status.json');
  fs.writeFileSync(status, JSON.stringify({ system_metrics: {
    sampled_at: 1780000000,
    cpu_percent: 44.4,
    memory_percent: 65,
    memory_used_bytes: 6500,
    memory_total_bytes: 10000,
    disk_percent: 78.5,
    disk_used_bytes: 3400000000,
    disk_total_bytes: 4400000000,
    disk_free_bytes: 1000000000,
    history: Array.from({ length: 50 }, (_, index) => ({
      ts: 1780000000 - index,
      cpu_percent: index === 49 ? Number.NaN : index,
      memory_percent: index === 48 ? 120 : 60,
      disk_percent: index === 47 ? 101 : 78.5,
    })),
    private_path: temp,
  } }));
  const state = buildDirectBroadcastOverlayState({
    sources: { directStreamStatusFile: status },
  }, 1780000000123);
  assert.deepEqual(state.feeds.systemMetrics, {
    sampledAt: 1780000000,
    cpuPercent: 44.4,
    memoryPercent: 65,
    memoryUsedBytes: 6500,
    memoryTotalBytes: 10000,
    diskPercent: 78.5,
    diskUsedBytes: 3400000000,
    diskTotalBytes: 4400000000,
    diskFreeBytes: 1000000000,
    history: Array.from({ length: 36 }, (_, index) => ({
      ts: 1780000000 - (index + 14),
      cpuPercent: index === 35 ? null : index + 14,
      memoryPercent: index === 34 ? null : 60,
      diskPercent: index === 33 ? null : 78.5,
    })),
  });
  assert.doesNotMatch(JSON.stringify(state.feeds.systemMetrics), new RegExp(temp.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  fs.rmSync(temp, { recursive: true, force: true });
});


test('broadcast state exposes an improve feed gated by wildcard activity', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'soren-broadcast-improve-'));
  const stats = path.join(temp, 'stats.html');
  const ops = path.join(temp, 'ops.html');
  const event = path.join(temp, 'event.html');
  const improveState = path.join(temp, 'improve_state.json');
  const improveLog = path.join(temp, 'improve_ai.log');
  const wildcardState = path.join(temp, 'wildcard.json');
  fs.writeFileSync(stats, '<pre>S</pre>');
  fs.writeFileSync(ops, '<pre>O</pre>');
  fs.writeFileSync(event, 'const EVENTS = [];\nconst WORK = {};\nconst GEN = [];\nconst VISIBLE_SEC = 18;\n');
  fs.writeFileSync(improveState, JSON.stringify({
    status: 'running',
    phase: 'phase_c',
    detail: 'バッチサマリ生成中',
    progress: 40,
    pid: 123,
    started_at: 1780000000,
    updated_at: 1780000010,
  }));
  const logLines = Array.from({ length: 30 }, (_, n) => `[02:44:0${n % 10}] [IMPROVE] line ${n}`);
  logLines.push('\x1b[31m[WARN]\x1b[0m colored');
  fs.writeFileSync(improveLog, logLines.join('\n') + '\n');
  fs.writeFileSync(wildcardState, JSON.stringify({ phase: 'idle' }));
  const sources = {
    statsHtmlFile: stats,
    opsHtmlFile: ops,
    eventHtmlFile: event,
    improveStateFile: improveState,
    improveLogFile: improveLog,
    wildcardStateFile: wildcardState,
  };

  const running = buildDirectBroadcastOverlayState({ sources }, 1780000020000).feeds.improve;
  assert.equal(running.active, true);
  assert.equal(running.status, 'running');
  assert.equal(running.phase, 'phase_c');
  assert.equal(running.detail, 'バッチサマリ生成中');
  assert.equal(running.progress, 40);
  assert.equal(running.pid, 123);
  assert.equal(running.startedAt, 1780000000);
  assert.equal(running.updatedAt, 1780000010);
  assert.ok(running.logUpdatedAt > 0, 'log mtime must drive the improve age display');
  assert.equal(running.lineCount, 24);
  assert.equal(running.logLines[0], '[02:44:07] [IMPROVE] line 7');
  assert.ok(running.logLines.some((line) => line.includes('[WARN] colored') && !line.includes('\x1b')));

  fs.writeFileSync(wildcardState, JSON.stringify({ phase: 'running' }));
  const gated = buildDirectBroadcastOverlayState({ sources }, 1780000020000).feeds.improve;
  assert.equal(gated.active, false, 'wildcard evaluation must suppress the improve feed');

  fs.writeFileSync(improveState, JSON.stringify({ status: 'idle' }));
  fs.writeFileSync(wildcardState, JSON.stringify({ phase: 'idle' }));
  const idle = buildDirectBroadcastOverlayState({ sources }, 1780000020000).feeds.improve;
  assert.equal(idle.active, false);
  assert.equal(idle.status, 'idle');
  fs.rmSync(temp, { recursive: true, force: true });
});


function write(file, text) {
  fs.writeFileSync(file, text, 'utf8');
  return file;
}


test('A/B overlay shows the live arm and compares both arms from the experiment ledger', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'soren-ab-overlay-'));
  try {
    const A = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
    const B = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
    const stats = path.join(temp, 'stats.html');
    const ops = path.join(temp, 'ops.html');
    const event = path.join(temp, 'event.html');
    const abState = path.join(temp, 'ab_state.json');
    const abGames = path.join(temp, 'ab_games.jsonl');
    const rolling = path.join(temp, 'rolling_scores.json');

    write(stats, `<pre>┌──────────────────────────────────────────────┐
│ SOREN/FFMPEG #500 games Best:9000 Avg:2000
│ Recent30:2100 Trend:+5%
│ Strategy: bbbbbbbb [B] v99 1000L
│ A/B: A aaaaaaaa vs B bbbbbbbb n=220(A110/B110) d=+1
│      k13/19 adopt-look in 24g max 96g eval
│ Live: MOVE score=1200 pieces=20
└──────────────────────────────────────────────┘

Strategy Comparison (eval, mature n>=12, rollback=*)
 rk hash      n/t  │bar                    comp p50  p25
  1 deadbeef 20/20 │████                  900  900  900

Score Distribution (n=100)</pre>`);
    write(ops, '<pre>● Backend FFMPEG LIVE</pre>');
    write(event, 'const EVENTS = [];\nconst WORK = {};\nconst GEN = [];\nconst VISIBLE_SEC = 18;\n');
    write(abState, JSON.stringify({ a_hash: A, b_hash: B, pattern: 'ABBA', primary: 'eval' }));

    const rows = [];
    for (let i = 0; i < 220; i += 1) {
      const arm = i % 2 === 0 ? 'A' : 'B';
      // B is intentionally only one point better: both should rank together,
      // and the display must use the last 100 samples per arm rather than a
      // one-game current-run window.
      rows.push(JSON.stringify({ idx: i, arm, eval: arm === 'A' ? 1000 : 1001, score: 100, tainted: false }));
    }
    write(abGames, rows.join('\n') + '\n');
    write(rolling, '{}');

    const state = buildDirectBroadcastOverlayState({
      sources: {
        statsHtmlFile: stats,
        opsHtmlFile: ops,
        eventHtmlFile: event,
        abStateFile: abState,
        abGamesFile: abGames,
        rollingScoresFile: rolling,
      },
    }, 1780000000000);

    const text = state.feeds.showStatusG.text;
    assert.match(text, /A\/B: A rk2 aaaaaaaa n=100\/110 c1000 m1000 q1000/);
    assert.match(text, /A\/B: B rk1 bbbbbbbb n=100\/110 c1001 m1001 q1001/);
    assert.doesNotMatch(text, /A\/B: [AB].*n=1\//, 'arm switching must not reset the viewer comparison to one game');

    assert.equal(state.topOverride?.enabled, true);
    assert.ok(state.topOverride.lines.some((line) => /A\/B 残り: あと24〜96試合 現在B k13\/19/.test(line)));
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
});


test('non-A/B overlays are unchanged and do not synthesize a top override', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'soren-no-ab-overlay-'));
  try {
    const stats = write(path.join(temp, 'stats.html'), '<pre>SOREN/FFMPEG #1 games\nRecent30:100\nStrategy: deadbeef\nLive: MOVE</pre>');
    const ops = write(path.join(temp, 'ops.html'), '<pre>● Backend FFMPEG LIVE</pre>');
    const event = write(path.join(temp, 'event.html'), 'const EVENTS = [];\nconst WORK = {};\nconst GEN = [];\nconst VISIBLE_SEC = 18;\n');
    const state = buildDirectBroadcastOverlayState({ sources: { statsHtmlFile: stats, opsHtmlFile: ops, eventHtmlFile: event } });
    assert.equal(state.feeds.showStatusG.text, 'SOREN/FFMPEG #1 games\nRecent30:100\nStrategy: deadbeef\nLive: MOVE');
    assert.equal(state.topOverride, null);
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
});


function fixture() {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'paper-improve-overlay-'));
  const file = (name, content = '') => {
    const target = path.join(temp, name);
    fs.writeFileSync(target, content);
    return target;
  };
  return {
    temp,
    sources: {
      eventHtmlFile: file('event.html', '<pre></pre>'),
      statsHtmlFile: file('stats.html', '<pre>GAME</pre>'),
      opsHtmlFile: file('ops.html', '<pre>OPS</pre>'),
      improveStateFile: file('improve_state.json', JSON.stringify({ status: 'idle' })),
      improveLogFile: file('improve_ai.log', ''),
      wildcardStateFile: file('wildcard.json', JSON.stringify({ phase: 'idle' })),
      paperImproveStateFile: file('paper_improve_status.json', '{}'),
      topOverrideFile: file('top.json', ''),
    },
  };
}


test('PAPER improvement uses the existing right sidebar improve feed', () => {
  const { temp, sources } = fixture();
  try {
    const nowSec = 1_800_000_000;
    fs.writeFileSync(sources.paperImproveStateFile, JSON.stringify({
      schema_version: 1,
      source: 'paper',
      status: 'running',
      phase: 'generate',
      progress: 35,
      detail: 'AIに改善候補を依頼中',
      started_at: nowSec - 10,
      updated_at: nowSec,
    }));
    const feed = buildDirectBroadcastOverlayState({ sources }, nowSec * 1000).feeds.improve;
    assert.equal(feed.active, true);
    assert.equal(feed.source, 'paper');
    assert.equal(feed.status, 'paper:running');
    assert.equal(feed.phase, 'generate');
    assert.equal(feed.progress, 35);
    assert.match(feed.logLines.join('\n'), /PAPER IMPROVE 35%/);
    assert.match(feed.logLines.join('\n'), /AIに改善候補を依頼中/);
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
});


test('recent PAPER completion remains visible briefly then yields to normal status', () => {
  const { temp, sources } = fixture();
  try {
    const nowSec = 1_800_000_000;
    fs.writeFileSync(sources.paperImproveStateFile, JSON.stringify({
      status: 'improved', phase: 'done', progress: 100,
      detail: '戦略パラメータを更新', started_at: nowSec - 60, updated_at: nowSec - 30,
    }));
    const recent = buildDirectBroadcastOverlayState({ sources }, nowSec * 1000).feeds.improve;
    assert.equal(recent.active, true);
    assert.equal(recent.source, 'paper');
    assert.match(recent.logLines[0], /✓ PAPER IMPROVE 100%/);

    const expired = buildDirectBroadcastOverlayState({ sources }, (nowSec + 121) * 1000).feeds.improve;
    assert.equal(expired.active, false);
    assert.equal(expired.source, 'soren');
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
});


test('Soren improvement wins when both improvement jobs are running', () => {
  const { temp, sources } = fixture();
  try {
    const nowSec = 1_800_000_000;
    fs.writeFileSync(sources.improveStateFile, JSON.stringify({
      status: 'running', phase: 'review', progress: 80, updated_at: nowSec,
    }));
    fs.writeFileSync(sources.improveLogFile, '[12:00:00] [IMPROVE] reviewing\n');
    fs.writeFileSync(sources.paperImproveStateFile, JSON.stringify({
      status: 'running', phase: 'generate', progress: 35, updated_at: nowSec,
    }));
    const feed = buildDirectBroadcastOverlayState({ sources }, nowSec * 1000).feeds.improve;
    assert.equal(feed.active, true);
    assert.equal(feed.source, 'soren');
    assert.equal(feed.status, 'running');
    assert.equal(feed.phase, 'review');
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
});
