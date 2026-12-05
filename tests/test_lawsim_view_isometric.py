"""Regression tests for the #6216 isometric-city renderer fixes.

The shipped inline script runs in ``node`` with DOM/canvas doubles (same
harness style as ``test_yoso_view.py``). ``drawCity()`` is driven directly
with a synthetic 0-100 metric payload — the same scale ``met()`` returns —
while the canvas context records every polygon vertex. This pins three
review findings on PR #6154:

1. ``drawIndustry`` / ``drawHousing`` / ``drawAdmin`` must normalize the
   0-100 metric via ``clamp01(v / 100)`` like ``drawMonument`` / ``drawPort``
   do, so buildings stay inside the 610x442 canvas instead of stacking
   hundreds of units tall at 10fps.
2. ``drawPort`` must actually be invoked for ``port`` tiles so reserves are
   drawn (it was dead code before the fix).
3. ``drawIndustry`` buildings must be anchored to the tile centre
   ``(x + 0.5, y + 0.5)`` so they cannot spill into neighbouring tiles.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.lawsim_view import HTML  # noqa: E402

NODE = shutil.which("node")
VIEW_SCRIPT = HTML.split("<script>", 1)[1].split("</script>", 1)[0]

# Canvas/DOM doubles. ``moveTo``/``lineTo`` record every polygon vertex so the
# driver can measure the drawn bounds and polygon count; every other 2D call
# is a no-op. ``fetch`` always fails so ``load()`` leaves ``city`` null and the
# driver sets it explicitly — no payload fixture needed.
SCENE_HARNESS = r"""
const rec = {pts: [], moves: 0};
const gradient = {addColorStop() {}};
function makeCtx() {
  return {
    fillStyle: '', strokeStyle: '', lineWidth: 1, globalAlpha: 1,
    font: '', textAlign: '', shadowColor: '', shadowBlur: 0,
    clearRect() {}, fillRect() {}, strokeRect() {}, fillText() {},
    beginPath() {}, closePath() {}, fill() {}, stroke() {},
    arc() {}, save() {}, restore() {}, translate() {}, rotate() {},
    roundRect() {},
    moveTo(x, y) { rec.moves++; rec.pts.push([x, y]); },
    lineTo(x, y) { rec.pts.push([x, y]); },
    createLinearGradient() { return gradient; },
    createRadialGradient() { return gradient; },
  };
}
function makeEl(id) {
  const el = {
    id, textContent: '', hidden: false, style: {}, className: '',
    classList: {add() {}, remove() {}, toggle() {}},
    replaceChildren() {}, append() {}, appendChild() {},
  };
  if (id === 'scene') {
    el.width = 610; el.height = 442;
    el.getContext = () => makeCtx();
  }
  return el;
}
const elements = new Map();
globalThis.document = {
  hidden: false,
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  },
  createElement() { return makeEl(''); },
  addEventListener() {},
};
globalThis.addEventListener = () => {};
globalThis.innerWidth = 960;
globalThis.innerHeight = 540;
globalThis.AbortSignal = {timeout: () => null};
globalThis.fetch = async () => { throw new Error('offline test'); };
globalThis.setInterval = () => 1;
globalThis.clearInterval = () => {};
"""

SCENE_DRIVER = r"""
(async () => {
  await new Promise((resolve) => setTimeout(resolve, 10));
  const metrics = {production: 50, support: 50, discipline: 50,
                   reserves: 80, blackMarket: 10, planProgress: 50};
  city = {kind: 'turn', metrics: metrics,
          prev: Object.assign({}, metrics), deltas: {}, events: [],
          finalStatus: 'plan_incomplete', finalStatusText: 'テスト',
          t0: performance.now()};
  const originalPort = drawPort;
  let portCalls = 0;
  drawPort = function (x, y, r, f) {
    portCalls++;
    return originalPort(x, y, r, f);
  };
  sceneFrame = 7;
  drawCity();
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const p of rec.pts) {
    if (p[0] < minX) minX = p[0];
    if (p[0] > maxX) maxX = p[0];
    if (p[1] < minY) minY = p[1];
    if (p[1] > maxY) maxY = p[1];
  }
  process.stdout.write(JSON.stringify(
    {moves: rec.moves, minX, maxX, minY, maxY, portCalls}));
})();
"""


@pytest.mark.skipif(NODE is None, reason="node is required to execute the shipped view script")
def test_isometric_city_normalizes_metrics_and_stays_on_canvas():
    """#6216: 0-100 metrics must not produce off-canvas geometry or polygon storms."""
    completed = subprocess.run(
        [NODE, "-"],
        input=SCENE_HARNESS + VIEW_SCRIPT + SCENE_DRIVER,
        capture_output=True, text=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)

    # Every metric is a normal 0-100 value here. Before the fix a single
    # industry tile alone emitted ~900 polygons at height ~2718px.
    assert out["moves"] < 8000
    assert out["minY"] > -30
    assert out["maxY"] < 462
    assert out["minX"] > -30
    assert out["maxX"] < 640


@pytest.mark.skipif(NODE is None, reason="node is required to execute the shipped view script")
def test_isometric_city_draws_the_port_for_reserves():
    """#6216: the port zone must invoke drawPort (cranes/containers), not just the ground tile."""
    completed = subprocess.run(
        [NODE, "-"],
        input=SCENE_HARNESS + VIEW_SCRIPT + SCENE_DRIVER,
        capture_output=True, text=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)

    # zoneAt marks (x, 6) with x > 1 as 'port': five tiles per frame.
    assert out["portCalls"] == 5


def test_view_scene_source_keeps_the_reviewed_normalization_contract():
    """Cheap source-level pins so the fix cannot silently regress without node."""
    assert "const m=clamp01(v/100);" in HTML
    assert "drawPort(x,y,res,f)" in HTML
    # drawIndustry buildings anchor to the tile centre, not the tile corner.
    assert "x+0.5+((i%2)?0.2:-0.2)" in HTML
    assert "y+0.5+(((i*7)%3)-1)*0.15" in HTML
