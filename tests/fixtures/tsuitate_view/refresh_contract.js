// DOM-free refresh contract for the served Tsuitate spectator page.
// Geometry and rendering are mocked; this verifies only fetch failure state ownership.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
(async () => {
  let now = 100;
  let fetchImpl = () => Promise.reject(new Error('synthetic initial outage'));
  class Node {
    constructor(tag, id = '') {
      this.tag = tag;
      this.id = id;
      this.children = [];
      this.style = {};
      this.dataset = {};
      this.attrs = {};
      this.hidden = false;
      this.textContent = '';
      this.innerHTML = '';
      this.className = '';
      this.classes = new Set();
      this.classList = {
        add: (...names) => names.forEach((name) => this.classes.add(name)),
        remove: (...names) => names.forEach((name) => this.classes.delete(name)),
      };
    }
    setAttribute(name, value) { this.attrs[name] = String(value); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = [...children]; }
    querySelector(tag) { return this.children.find((child) => child.tag === tag); }
  }
  const nodes = new Map();
  const document = {
    hidden: false,
    body: new Node('body', 'body'),
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, new Node('div', id));
      return nodes.get(id);
    },
    createElement: (tag) => new Node(tag),
    createElementNS: (_ns, tag) => new Node(tag),
  };
  const context = vm.createContext({
    document,
    performance: { now: () => now },
    innerWidth: 960,
    innerHeight: 540,
    addEventListener: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    fetch: (...args) => fetchImpl(...args),
    AbortSignal: { timeout: () => ({}) },
  });
  const run = (source) => vm.runInContext(source, context);
  vm.runInContext(input.script, context);
  await Promise.resolve();
  await Promise.resolve();

  const good = {
    ok: true,
    state: 'playing',
    brainVersion: 'contract-brain',
    completedGames: 0,
    reservedGames: 1,
    stopRequested: false,
    readyForNextRun: false,
    gameActive: true,
    spectatorView: {
      yourColor: 'sente',
      turn: 'sente',
      moveNumber: 12,
      clocks: { senteMs: 60000, goteMs: 50000 },
      status: {},
    },
    gameResult: null,
    review: null,
  };
  fetchImpl = async () => ({ ok: true, json: async () => good });
  await run('refresh()');
  assert.equal(nodes.get('state').textContent, '対局中');
  assert.equal(nodes.get('move').textContent, '12');

  fetchImpl = async () => ({ ok: true, json: async () => ({ ok: false, error: 'synthetic_control_down' }) });
  await run('refresh()');
  assert.equal(nodes.get('state').textContent, '対局中');
  assert.equal(nodes.get('move').textContent, '12');

  fetchImpl = () => Promise.reject(new Error('synthetic loopback outage'));
  await run('refresh()');
  assert.equal(nodes.get('state').textContent, '対局中');
  assert.equal(nodes.get('move').textContent, '12');

  now = 6101;
  await run('refresh()');
  assert.equal(nodes.get('state').textContent, '制御接続を確認できません');
  assert.equal(nodes.get('move').textContent, '-');

  console.log('tsuitate refresh contract: passed (mocked DOM, no browser)');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
