// DOM-free active-frame sync contract for the served new-corner page.
// Rendering is reduced to generic nodes; this verifies ownership/fallback state.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
(async () => {
  let now = 100;
  let fetchImpl = () => new Promise(() => {});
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
        toggle: (name, force) => {
          if (force) this.classes.add(name);
          else this.classes.delete(name);
        },
      };
    }
    setAttribute(name, value) { this.attrs[name] = String(value); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = [...children]; }
  }
  const nodes = new Map();
  const document = {
    hidden: false,
    body: new Node('body', 'body'),
    getElementById(id) {
      if (!nodes.has(id)) {
        const node = new Node('div', id);
        if (id === 'unavailable' || id === 'speech-state' || id === 'label-tag' || id === 'segment-tag') node.hidden = true;
        nodes.set(id, node);
      }
      return nodes.get(id);
    },
    createElement: (tag) => new Node(tag),
  };
  const context = vm.createContext({
    document,
    performance: { now: () => now },
    innerWidth: 960,
    innerHeight: 540,
    addEventListener: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: () => 1,
    clearTimeout: () => {},
    requestAnimationFrame: () => 1,
    fetch: (...args) => fetchImpl(...args),
    AbortSignal: { timeout: () => ({}) },
  });
  const run = (source) => vm.runInContext(source, context);
  vm.runInContext(input.script, context);

  const base = {
    ok: true,
    corner: 'geography-world',
    title: 'contract',
    question: '',
    citationUrls: [],
    frames: [
      { key: 'start', kind: 'start', heading: '開始', text: ['開始本文'] },
      { key: 'fact1', kind: 'fact', heading: '第一frame', text: ['第一本文'] },
      { key: 'end', kind: 'end', heading: '終了', text: ['終了本文'] },
    ],
  };
  run(`data=${JSON.stringify(base)};page=0;activeOwned=false;render(data,page);`);
  assert.equal(run('activeOwned'), false);
  assert.equal(run('page'), 0);

  const syncedPayload = (index, speaking) => ({
    ...base,
    activeFrame: { index, speaking, updatedAt: now / 1000 },
  });
  fetchImpl = async () => ({ ok: true, json: async () => syncedPayload(1, true) });
  await run('pollActive()');
  assert.equal(run('activeOwned'), true);
  assert.equal(run('page'), 1);
  assert.equal(nodes.get('speech-state').hidden, false);
  assert.equal(nodes.get('counter').textContent, '2 / 3');

  // A malformed success body is a sync failure and must not erase the last
  // good speech/frame state during the grace period.
  fetchImpl = async () => ({ ok: true, json: async () => ({ ok: true, activeFrame: { index: 1, speaking: true } }) });
  await run('pollActive()');
  assert.equal(run('activeOwned'), true);
  assert.equal(run('page'), 1);
  assert.equal(nodes.get('speech-state').hidden, false);

  fetchImpl = () => Promise.reject(new Error('synthetic loopback outage'));
  now = 5099;
  await run('pollActive()');
  assert.equal(run('activeOwned'), true);
  assert.equal(run('page'), 1);
  assert.equal(nodes.get('speech-state').hidden, false);

  // Once synchronization has been absent for more than five seconds, the
  // verified fixed frames resume local rotation instead of freezing forever.
  now = 5101;
  await run('pollActive()');
  assert.equal(run('activeOwned'), false);
  assert.equal(run('page'), 2);
  assert.equal(nodes.get('speech-state').hidden, true);
  assert.equal(nodes.get('counter').textContent, '3 / 3');
  assert.equal(nodes.get('unavailable').hidden, true);

  // Recovery re-acquires authoritative active-frame ownership.
  fetchImpl = async () => ({ ok: true, json: async () => syncedPayload(0, false) });
  await run('pollActive()');
  assert.equal(run('activeOwned'), true);
  assert.equal(run('page'), 0);
  assert.equal(nodes.get('speech-state').hidden, true);
  assert.equal(nodes.get('counter').textContent, '1 / 3');

  console.log('new-corner active sync contract: passed (mocked DOM, no browser)');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
