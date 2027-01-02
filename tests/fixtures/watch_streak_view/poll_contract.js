// DOM-free poll contract for the served watch-streak ranking page.
// Rendering details are mocked; this verifies only transient failure state ownership.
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
        if (id === 'unavailable' || id === 'empty') node.hidden = true;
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
    fetch: (...args) => fetchImpl(...args),
    AbortSignal: { timeout: () => ({}) },
  });
  const run = (source) => vm.runInContext(source, context);
  vm.runInContext(input.script, context);
  await Promise.resolve();
  await Promise.resolve();

  const good = {
    ok: true,
    viewers: 2,
    ranking: [
      { rank: 1, user_name: 'alice', streak: 120 },
      { rank: 2, user_name: 'nimdavirus', streak: 55 },
    ],
  };
  fetchImpl = async () => ({ ok: true, json: async () => good });
  await run('poll()');
  assert.equal(nodes.get('state').textContent, '記録済みの連続視聴ランキング');
  assert.equal(nodes.get('totals').textContent, '記録 2 名');
  assert.equal(nodes.get('rows').children.length, 2);
  assert.equal(nodes.get('unavailable').hidden, true);

  fetchImpl = async () => ({ ok: true, json: async () => ({ ok: false }) });
  await run('poll()');
  assert.equal(nodes.get('state').textContent, '記録を再確認中');
  assert.equal(nodes.get('rows').children.length, 2);
  assert.equal(nodes.get('unavailable').hidden, true);

  fetchImpl = () => Promise.reject(new Error('synthetic loopback outage'));
  await run('poll()');
  assert.equal(nodes.get('state').textContent, '記録を再確認中');
  assert.equal(nodes.get('rows').children.length, 2);
  assert.equal(nodes.get('unavailable').hidden, true);

  now = 6101;
  await run('poll()');
  assert.equal(nodes.get('state').textContent, '記録を再確認中');
  assert.equal(nodes.get('unavailable').hidden, false);

  console.log('watch-streak poll contract: passed (mocked DOM, no browser)');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
