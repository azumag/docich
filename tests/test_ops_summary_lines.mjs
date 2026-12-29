import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import {fileURLToPath} from 'node:url';

// CI does not need Chromium for this display rule. Extract the DOM-free helper
// from the overlay HTML and test the exact code the browser runs.
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HTML_FILE = path.join(ROOT, 'overlays', 'direct_broadcast_overlay.html');
const BEGIN = '/* ops-summary-pure:begin */';
const END = '/* ops-summary-pure:end */';

function loadPureBlock() {
  const html = fs.readFileSync(HTML_FILE, 'utf8');
  const begin = html.indexOf(BEGIN);
  const end = html.indexOf(END);
  assert.ok(begin >= 0, `missing ${BEGIN} in overlays/direct_broadcast_overlay.html`);
  assert.ok(end > begin, `missing ${END} after the begin marker`);
  const block = html.slice(begin + BEGIN.length, end).trim();
  const code = block.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  assert.doesNotMatch(code, /\bdocument\b|\bwindow\b/,
    'the ops summary pure block must stay DOM-free');
  const wrapper = [
    "'use strict';",
    '(() => {',
    block,
    'return {currentOpsSummaryLine, jstClock};',
    '})()',
  ].join('\n');
  return vm.runInContext(wrapper, vm.createContext({}));
}

const pure = loadPureBlock();

test('historical diagnostics are not live top-rail evidence', () => {
  const rows = [
    'Backend FFMPEG LIVE fps=20.0 speed=1.0 drop=2',
    '! AVSync HISTORICAL last=failed age=67d pairs=6',
  ];
  assert.equal(pure.currentOpsSummaryLine(rows, /AVSync/), undefined);
  assert.equal(pure.currentOpsSummaryLine(rows, /Backend/), rows[0]);
});

test('a current AVSync failure remains visible', () => {
  const rows = ['! AVSync FAILED drift=120ms max=180ms pairs=6'];
  assert.equal(pure.currentOpsSummaryLine(rows, /AVSync/), rows[0]);
});

test('missing and malformed rows are ignored without throwing', () => {
  assert.equal(pure.currentOpsSummaryLine(null, /AVSync/), undefined);
  assert.equal(pure.currentOpsSummaryLine([''], /AVSync/), undefined);
});

test('the SYSTEM HEALTH clock shows JST whatever the host timezone', () => {
  const {jstClock} = loadPureBlock();
  assert.equal(jstClock(Date.UTC(2026, 11, 22, 6, 7, 12)), '12-22 15:07:12 JST');
  assert.equal(jstClock(Date.UTC(2026, 11, 22, 15, 0, 5)), '12-23 00:00:05 JST');
  const html = fs.readFileSync(HTML_FILE, 'utf8');
  assert.match(html, /dashNode\('ops-clock', jstClock\(Date\.now\(\)\)\)/);
  assert.match(html, /opsClock\.textContent = jstClock\(Date\.now\(\)\)/);
});
