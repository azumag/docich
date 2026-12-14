"""3D figurines for the NetHack board (viewer only).

Each model is a short list of solid primitives (spheres, ellipsoids, tapered
capsules, boxes, rings) that a tiny ray marcher bakes into a lit sprite once
per model and facing.  No WebGL, library or external asset: the artwork is made
for Docich and nothing is copied from NetHack tiles or other projects.

The look aims at a dark 1990s western dungeon crawler: grown-up body
proportions, muted earthy colours (``tone`` pulls every colour towards an aged,
warm cast), a warm torch key light over a dim ambient, hardly any gloss, and
small sunken or faintly glowing eyes instead of big cartoon eyes.

A TTY letter identifies a monster *class* (``d`` canine, ``D`` dragon), never
a species, so there is one model per class and the board keeps the letter
visible next to it.  This is presentation only, not AI semantic observation.
"""
from __future__ import annotations

FIGURES3D_JS = r"""(() => {
  'use strict';
  const W = 104, H = 132, UNIT = 62, OX = 52, OY = 112;
  const TILT = 28 * Math.PI / 180;
  const CT = Math.cos(TILT), ST = Math.sin(TILT);
  const YAW = 30 * Math.PI / 180;
  // Long bodies are turned further sideways so that their silhouette reads.
  const SIDE_YAW = 52 * Math.PI / 180;
  const SIDEWAYS = 'cdfqruRCS:asxDJ';

  // Primitives. A colour ending in '!' glows, one ending in '*' is metal.
  // k > 0 melts the part smoothly into the ones before it.
  const S = (c, x, y, z, r, k = 0) => ({t: 0, c, p: [x, y, z, r], k});
  const E = (c, x, y, z, rx, ry, rz, k = 0) => ({t: 1, c, p: [x, y, z, rx, ry, rz], k});
  const C = (c, ax, ay, az, bx, by, bz, r1, r2 = r1, k = 0) => ({t: 2, c, p: [ax, ay, az, bx, by, bz, r1, r2], k});
  const B = (c, x, y, z, hx, hy, hz, round = 0.02, k = 0) => ({t: 3, c, p: [x, y, z, hx, hy, hz, round], k});
  const T = (c, x, y, z, R, r, axis = 'y') => ({t: 4, c, p: [x, y, z, R, r, axis === 'y' ? 1 : 0], k: 0});
  const G = (c, x, y, z, s) => ({t: 5, c, p: [x, y, z, s], k: 0});
  const pair = (make) => [-1, 1].flatMap((side) => [].concat(make(side)));
  const BONE = '#b9ab8c', IRON = '#5d5a55*', WOOD = '#4e3622', LEATHER = '#4a3424', GOLD = '#9a7a3a*';

  // Sunken eye sockets; monsters get a faint glint of colour in them.
  const sockets = (x, y, z, r, color = '#1a120c') => pair((s) => S(color, s * x, y, z, r));
  const glowEyes = (x, y, z, r, color) => pair((s) => S(color + '!', s * x, y, z, r));

  function weapon(kind, x, y) {
    if (kind === 'sword' || kind === 'dagger' || kind === 'katana') {
      const len = kind === 'dagger' ? 0.3 : 0.7;
      const lean = kind === 'katana' ? 0.2 : 0.08;
      return [C('#8d8a83*', x, y + 0.06, 0.1, x + lean, y + len, 0.1, 0.034, 0.01),
        C(IRON, x - 0.08, y + 0.08, 0.1, x + 0.1, y + 0.05, 0.1, 0.024),
        C(LEATHER, x, y + 0.02, 0.1, x - 0.01, y - 0.08, 0.1, 0.028)];
    }
    if (kind === 'club') return [C(WOOD, x, y - 0.04, 0.1, x + 0.16, y + 0.52, 0.1, 0.04, 0.11)];
    if (kind === 'mace') return [C(WOOD, x, y - 0.06, 0.1, x + 0.07, y + 0.4, 0.1, 0.03), S(IRON, x + 0.08, y + 0.46, 0.1, 0.08),
      ...[-1, 1].map((s) => C(IRON, x + 0.08 + s * 0.1, y + 0.46, 0.1, x + 0.08 + s * 0.14, y + 0.46, 0.1, 0.03, 0.006))];
    if (kind === 'axe') return [C(WOOD, x, y - 0.2, 0.1, x + 0.09, y + 0.56, 0.1, 0.03), E(IRON, x + 0.19, y + 0.46, 0.1, 0.13, 0.15, 0.03)];
    if (kind === 'pick') return [C(WOOD, x, y - 0.14, 0.1, x + 0.09, y + 0.5, 0.1, 0.03),
      C(IRON, x - 0.12, y + 0.38, 0.1, x + 0.09, y + 0.52, 0.1, 0.012, 0.04), C(IRON, x + 0.09, y + 0.52, 0.1, x + 0.3, y + 0.38, 0.1, 0.04, 0.012)];
    if (kind === 'spear') return [C(WOOD, x, 0.02, 0.1, x + 0.04, 1.5, 0.1, 0.022), C(IRON, x + 0.04, 1.5, 0.1, x + 0.05, 1.72, 0.1, 0.05, 0.004)];
    if (kind === 'trident') return [C(IRON, x, 0.02, 0.1, x, 1.45, 0.1, 0.024),
      C(IRON, x - 0.12, 1.42, 0.1, x + 0.12, 1.42, 0.1, 0.024),
      ...[-0.12, 0, 0.12].map((dx) => C(IRON, x + dx, 1.42, 0.1, x + dx, 1.66, 0.1, 0.024, 0.004))];
    if (kind === 'staff') return [C(WOOD, x + 0.02, 0.02, 0.1, x + 0.03, 1.5, 0.1, 0.026), C(WOOD, x + 0.03, 1.5, 0.1, x - 0.04, 1.58, 0.1, 0.03, 0.02), S('#6f9fb0!', x - 0.01, 1.6, 0.1, 0.055)];
    if (kind === 'baton') return [C('#1c1a18', x, y - 0.02, 0.1, x + 0.12, y + 0.3, 0.1, 0.03, 0.038)];
    if (kind === 'bow') return [C(WOOD, x, y - 0.34, 0.08, x + 0.16, y, 0.08, 0.018, 0.03), C(WOOD, x + 0.16, y, 0.08, x, y + 0.44, 0.08, 0.03, 0.018),
      C('#8a8070', x, y - 0.34, 0.08, x, y + 0.44, 0.08, 0.006)];
    return [];
  }

  function headgear(o, hy, r) {
    const c = o.hatColor || '#4a4640';
    switch (o.hat) {
      case 'cone': return [C(c, 0, hy + 0.55 * r, -0.1 * r, -0.2 * r, hy + 3.1 * r, -0.7 * r, r * 0.95, 0.008), T(c, 0, hy + 0.55 * r, -0.08 * r, r * 1.35, 0.03)];
      case 'helm': return [E(c + '*', 0, hy + 0.42 * r, -0.08 * r, r * 1.12, r * 0.82, r * 1.12), C(c + '*', 0, hy + 0.55 * r, r * 1.0, 0, hy - 0.35 * r, r * 1.08, 0.018)];
      case 'winged': return [...headgear({hat: 'helm', hatColor: c}, hy, r),
        ...pair((s) => [C(BONE, s * r, hy + 0.5 * r, 0, s * (r + 0.12), hy + 1.9 * r, -0.05, 0.04, 0.006), C(BONE, s * r, hy + 0.3 * r, 0, s * (r + 0.15), hy + 1.0 * r, -0.05, 0.035, 0.006)])];
      case 'kabuto': return [E(c + '*', 0, hy + 0.45 * r, -0.08 * r, r * 1.15, r * 0.82, r * 1.15), E(c, 0, hy - 0.05 * r, -0.5 * r, r * 1.5, 0.045, r * 1.25),
        ...pair((s) => C(GOLD, s * 0.03, hy + 0.9 * r, r * 0.85, s * 0.14, hy + 2.2 * r, r * 0.6, 0.022, 0.005))];
      case 'plume': return [...headgear({hat: 'helm', hatColor: c}, hy, r), C('#5c1c16', 0, hy + 1.2 * r, -0.1 * r, 0, hy + 2.2 * r, -1.1 * r, 0.035, 0.06, 0.02)];
      case 'cap': return [E(c, 0, hy + 0.72 * r, -0.05 * r, r * 1.08, 0.07, r * 1.08), B('#141210', 0, hy + 0.5 * r, r * 1.0, 0.08, 0.012, 0.045)];
      case 'tall': return [C(c, 0, hy + 0.7 * r, -0.1 * r, 0, hy + 2.3 * r, -0.2 * r, r * 0.78), T(c, 0, hy + 0.7 * r, -0.1 * r, r * 1.3, 0.025), T('#2a201a', 0, hy + 0.95 * r, -0.1 * r, r * 0.8, 0.02)];
      case 'hood': return [E(c, 0, hy + 0.2 * r, -0.3 * r, r * 1.28, r * 1.32, r * 1.18), C(c, 0, hy + 0.8 * r, -0.5 * r, 0, hy + 0.9 * r, -1.9 * r, 0.08, 0.01, 0.05), C(c, 0, hy - 0.7 * r, -0.2 * r, 0, hy - 1.6 * r, 0, 0.13, 0.15, 0.06)];
      case 'straw': return [E(c, 0, hy + 0.65 * r, 0, r * 2.3, 0.022, r * 2.2), E(c, 0, hy + 0.9 * r, -0.05 * r, r * 0.9, 0.08, r * 0.9), T('#3a2418', 0, hy + 0.78 * r, -0.05 * r, r * 0.9, 0.018)];
      case 'mitre': return [C(c, 0, hy + 0.6 * r, -0.1 * r, 0, hy + 2.5 * r, -0.2 * r, r * 0.82, 0.04), C(GOLD, 0, hy + 0.7 * r, r * 0.78, 0, hy + 2.1 * r, r * 0.4, 0.018)];
      case 'crown': return [T(GOLD, 0, hy + 0.85 * r, 0, r * 0.78, 0.024), ...[[-0.08, 0.05], [0, 0.1], [0.08, 0.05]].map((q) => C(GOLD, q[0], hy + 0.9 * r, q[1], q[0] * 1.1, hy + 1.8 * r, q[1], 0.024, 0.005))];
      case 'phrygian': return [E(c, 0, hy + 0.55 * r, -0.1 * r, r * 1.08, r * 0.8, r * 1.08), C(c, 0, hy + 1.1 * r, -0.2 * r, 0.1, hy + 1.6 * r, -0.5 * r, 0.075, 0.03, 0.04)];
      case 'bandage': return [T('#6f6650', 0, hy + 0.45 * r, 0, r * 0.98, 0.018), T('#6f6650', 0, hy - 0.45 * r, 0.01, r * 0.95, 0.017)];
      default: return [];
    }
  }

  // A standing figure of about five heads, hands hanging by the thighs.
  function humanoid(o) {
    const p = [];
    const skin = o.skin, shirt = o.shirt || skin, pants = o.pants || shirt, boots = o.boots || '#2a1e16';
    const b = o.bulk || 1, r = o.head || 0.14, hip = 0.66, hy = 1.25 + (o.stoop ? -0.1 : 0), front = r * 0.9;
    const hz = o.stoop ? 0.08 : 0;
    if (o.robe) {
      p.push(C(o.robe, 0, 0.05, 0, 0, 0.98, 0, 0.29 * b, 0.15 * b));
      if (o.trim) p.push(T(o.trim, 0, 0.06, 0, 0.285 * b, 0.022), C(o.trim, 0, 0.08, 0.26 * b, 0, 0.98, 0.14 * b, 0.02));
    } else {
      p.push(...pair((s) => [C(pants, s * 0.09 * b, hip, 0, s * 0.11 * b, 0.1, 0.02, 0.085 * b, 0.06), E(boots, s * 0.115 * b, 0.06, 0.05, 0.075, 0.07, 0.12)]));
    }
    p.push(E(shirt, 0, 0.86, hz * 0.4, 0.19 * b, 0.27, 0.13 * b, 0.05), E(shirt, 0, 1.04, hz * 0.7, 0.24 * b, 0.08, 0.13 * b, 0.05));
    if (o.belly) p.push(S(o.belly, 0, 0.8, 0.06, 0.16 * b, 0.05));
    if (!o.robe && !o.nobelt) p.push(T('#24180f', 0, hip + 0.03, 0, 0.165 * b, 0.026), S(GOLD, 0, hip + 0.03, 0.16 * b, 0.024));
    if (o.cape) p.push(E(o.cape, 0, 0.66, -0.15 * b, 0.27 * b, 0.6, 0.05));
    if (o.wings) {
      p.push(...pair((s) => [C(o.wingBone || o.wings, s * 0.14, 1.0, -0.14, s * 0.62, 1.5, -0.24, 0.035, 0.01),
        E(o.wings, s * 0.4, 1.08, -0.2, 0.22, 0.3, 0.025), E(o.wings, s * 0.56, 1.22, -0.22, 0.15, 0.22, 0.02)]));
    }
    if (o.tail) p.push(C(o.tail, 0, 0.62, -0.12, 0.22, 0.3, -0.34, 0.045, 0.025), C(o.tail, 0.22, 0.3, -0.34, 0.4, 0.5, -0.28, 0.025, 0.01), G(o.tail, 0.4, 0.52, -0.28, 0.06));
    const hands = pair((s) => (o.reach
      ? {s, x: s * 0.15, y: 0.98, z: 0.42}
      : {s, x: s * (0.25 * b + 0.05), y: 0.62 - (o.longArms ? 0.2 : 0), z: 0.06}));
    for (const hand of hands) {
      p.push(C(o.sleeve || shirt, hand.s * 0.2 * b, 1.03, hz * 0.6, hand.x, hand.y, hand.z, 0.062 * b, 0.048), S(o.gloves || skin, hand.x, hand.y, hand.z, 0.055 * b));
    }
    p.push(C(skin, 0, 1.06, hz * 0.7, 0, hy - r * 0.5, hz, 0.055 * b), E(skin, 0, hy, hz + 0.01, r * 0.9, r * 1.08, r, 0.02));
    const f = hz + front;
    if (o.skull) {
      p.push(...sockets(0.048, hy + 0.01, f - 0.025, 0.036), ...glowEyes(0.048, hy + 0.01, f + 0.003, 0.018, o.glow || '#c0503a'));
      p.push(B('#1a120c', 0, hy - 0.075, f - 0.02, 0.05, 0.01, 0.014, 0.004));
    } else if (o.glow) {
      p.push(...sockets(0.046, hy + 0.01, f - 0.02, 0.03), ...glowEyes(0.046, hy + 0.01, f - 0.005, 0.02, o.glow));
    } else {
      p.push(...sockets(0.046, hy + 0.005, f - 0.018, 0.026));
    }
    if (o.snout) p.push(E(o.snoutColor || skin, 0, hy - 0.045, f, 0.07, 0.055, 0.09, 0.03), S('#140e0a', 0, hy - 0.03, f + 0.09, 0.024));
    else if (!o.skull) p.push(S(o.noseColor || skin, 0, hy - 0.035, f + 0.005, o.nose || 0.026, 0.015));
    if (o.ears === 'point') p.push(...pair((s) => C(skin, s * r * 0.8, hy, hz, s * (r + 0.13), hy + 0.09, hz - 0.03, 0.04, 0.006)));
    if (o.ears === 'big') p.push(...pair((s) => E(skin, s * (r + 0.06), hy + 0.03, hz - 0.02, 0.1, 0.09, 0.022)));
    if (o.ears === 'dog') p.push(...pair((s) => C(skin, s * r * 0.7, hy + 0.08, hz, s * (r + 0.05), hy + 0.25, hz - 0.03, 0.05, 0.008)));
    if (o.tusks) p.push(...pair((s) => C(BONE, s * 0.045, hy - 0.085, f - 0.01, s * 0.065, hy - 0.005, f + 0.03, 0.018, 0.004)));
    if (o.fangs) p.push(...pair((s) => C(BONE, s * 0.028, hy - 0.07, f, s * 0.028, hy - 0.13, f + 0.01, 0.013, 0.003)));
    if (o.glasses) p.push(...pair((s) => T('#141210', s * 0.05, hy + 0.01, f + 0.025, 0.038, 0.008, 'z')));
    if (o.hair) {
      p.push(E(o.hair, 0, hy + 0.05, hz - 0.035, r * 1.06, r * 0.95, r * 1.02));
      if (o.longHair) p.push(...pair((s) => C(o.hair, s * r * 0.8, hy + 0.03, hz - 0.05, s * r * 1.05, hy - 0.36, -0.04, 0.055, 0.035, 0.03)));
    }
    if (o.wild) p.push(...[[-0.12, 0.1], [-0.05, 0.16], [0.05, 0.16], [0.12, 0.1]].map((q) => S(o.wild, q[0], hy + q[1], hz - 0.04, 0.065, 0.03)));
    if (o.beard) p.push(E(o.beard, 0, hy - 0.13, f - 0.04, 0.1 * b, 0.14, 0.07), C(o.beard, -0.055, hy - 0.05, f, 0.055, hy - 0.05, f, 0.02, 0.02, 0.02));
    if (o.horns) p.push(...pair((s) => C(o.horns, s * 0.08, hy + 0.1, hz, s * 0.18, hy + 0.3, hz - 0.06, 0.034, 0.004)));
    p.push(...headgear(o, hy, r).map((part) => (hz ? Object.assign({}, part, {p: shiftZ(part, hz)}) : part)));
    if (o.halo) p.push(T('#a8904a!', 0, hy + 0.3, -0.01, 0.1, 0.014));
    const right = hands[1];
    if (o.weapon) p.push(...weapon(o.weapon, right.x, right.y));
    if (o.shield) {
      const left = hands[0];
      p.push(E(o.shield, left.x - 0.03, left.y + 0.1, left.z + 0.1, 0.16, 0.2, 0.04), T(IRON, left.x - 0.03, left.y + 0.1, left.z + 0.13, 0.15, 0.016, 'z'), S(IRON, left.x - 0.03, left.y + 0.1, left.z + 0.15, 0.04));
    }
    return p;
  }

  function shiftZ(part, dz) {
    const p = part.p.slice();
    p[2] += dz;
    if (part.t === 2) p[5] += dz;
    return p;
  }

  function quadruped(o) {
    const fur = o.fur, belly = o.belly || fur, b = o.bulk || 1, by = o.by || 0.44;
    const hy = by + (o.neck === undefined ? 0.22 : o.neck), hz = 0.38, hr = o.head || 0.15;
    const p = [E(fur, 0, by, -0.08, 0.19 * b, 0.19 * b, 0.36), S(fur, 0, by + 0.03, 0.16, 0.19 * b, 0.1), E(belly, 0, by - 0.08, 0, 0.13 * b, 0.12 * b, 0.27, 0.06)];
    p.push(...pair((s) => [-1, 1].flatMap((z) => [
      C(fur, s * 0.12 * b, by - 0.04, z * 0.22 - 0.06, s * 0.14 * b, 0.07, z * 0.24 - 0.04, 0.075 * b, 0.042, 0.04),
      E(o.paw || '#2a2018', s * 0.14 * b, 0.04, z * 0.24, 0.055, 0.04, 0.075)])));
    p.push(C(fur, 0, by + 0.04, 0.18, 0, hy - 0.04, hz - 0.04, 0.12 * b, 0.1, 0.08), E(fur, 0, hy, hz, hr * 0.95, hr, hr * 1.05, 0.06));
    const snout = o.snout === undefined ? 0.17 : o.snout, ms = o.muzzleSize || 1;
    p.push(C(o.muzzle || fur, 0, hy - 0.03, hz + 0.08, 0, hy - 0.07, hz + 0.08 + snout, 0.085 * ms, 0.05 * ms, 0.04));
    p.push(S(o.noseColor || '#140e0a', 0, hy - 0.05, hz + 0.12 + snout, 0.03));
    p.push(...sockets(0.07, hy + 0.03, hz + hr * 0.78, 0.034), ...glowEyes(0.07, hy + 0.03, hz + hr * 0.86, 0.018, o.glow || '#b08a30'));
    if (o.ears === 'point') p.push(...pair((s) => C(fur, s * 0.08, hy + 0.1, hz - 0.04, s * 0.13, hy + 0.27, hz - 0.08, 0.06, 0.006)));
    if (o.ears === 'round') p.push(...pair((s) => E(fur, s * 0.11, hy + 0.13, hz - 0.04, 0.07, 0.07, 0.03)));
    if (o.ears === 'floppy') p.push(...pair((s) => E(o.earColor || fur, s * 0.15, hy - 0.01, hz - 0.03, 0.045, 0.12, 0.07)));
    if (o.tail === 'bushy') p.push(C(fur, 0, by + 0.04, -0.42, 0.04, by - 0.12, -0.66, 0.06, 0.1, 0.04));
    if (o.tail === 'long') p.push(C(fur, 0, by + 0.04, -0.4, 0.04, by + 0.02, -0.66, 0.045, 0.036, 0.04), C(fur, 0.04, by + 0.02, -0.66, 0.16, by + 0.3, -0.62, 0.036, 0.026, 0.02));
    if (o.tail === 'thin') p.push(C('#6a5048', 0, by - 0.04, -0.4, 0.22, 0.06, -0.62, 0.03, 0.018), C('#6a5048', 0.22, 0.06, -0.62, 0.48, 0.04, -0.4, 0.018, 0.008));
    if (o.mane) p.push(...[0, 1, 2, 3].map((i) => S(o.mane, 0, by + 0.16 + i * (hy - by) * 0.3, 0.1 + i * 0.07, 0.085, 0.03)));
    if (o.horn) p.push(C(o.horn, 0, hy + 0.1, hz + 0.06, 0, hy + 0.5, hz + 0.22, 0.04, 0.004));
    if (o.tusks) p.push(...pair((s) => C(BONE, s * 0.07, hy - 0.09, hz + 0.16, s * 0.16, hy + 0.04, hz + 0.3, 0.03, 0.005)));
    if (o.antennae) p.push(...pair((s) => [C(o.antennae, s * 0.06, hy + 0.12, hz, s * 0.26, hy + 0.42, hz + 0.16, 0.02, 0.014), S(o.antennae, s * 0.26, hy + 0.42, hz + 0.16, 0.04)]));
    if (o.fin) p.push(E(o.fin, 0, by + 0.14, -0.55, 0.03, 0.2, 0.16));
    if (o.spine) p.push(...[0, 1, 2, 3, 4].map((i) => C(o.spine, 0, by + 0.15, 0.12 - i * 0.12, 0, by + 0.27, 0.08 - i * 0.12, 0.035, 0.004)));
    return p;
  }

  function serpent(o) {
    const c = o.body, under = o.under;
    const p = [T(c, 0, 0.09, -0.04, 0.29, 0.09), T(c, 0, 0.23, -0.05, 0.21, 0.085), T(c, 0, 0.35, -0.06, 0.12, 0.08),
      C(c, -0.04, 0.38, -0.1, 0.02, 0.66, 0.02, 0.09, 0.08, 0.05), C(c, 0.02, 0.66, 0.02, 0, 0.84, 0.14, 0.08, 0.07, 0.04),
      C(under, 0.02, 0.45, 0.02, 0, 0.78, 0.2, 0.045, 0.04, 0.03),
      C(c, 0.29, 0.09, -0.04, 0.46, 0.07, 0.18, 0.07, 0.01, 0.03)];
    if (o.torso) {
      return p.concat([E(o.torso, 0, 0.98, 0.04, 0.15, 0.22, 0.11, 0.05), E(o.torso, 0, 1.34, 0.05, 0.12, 0.14, 0.12), ...sockets(0.044, 1.35, 0.15, 0.024), ...glowEyes(0.044, 1.35, 0.165, 0.014, o.eye),
        E(o.hair, 0, 1.39, 0.01, 0.135, 0.13, 0.13), ...pair((s) => [C(o.hair, s * 0.1, 1.4, 0, s * 0.15, 1.02, -0.02, 0.05, 0.025), C(o.torso, s * 0.15, 1.12, 0.03, s * 0.3, 0.82, 0.14, 0.045, 0.036)])]);
    }
    return p.concat([E(c, 0, 0.88, 0.22, 0.12, 0.09, 0.17, 0.05), ...glowEyes(0.07, 0.92, 0.3, 0.02, o.eye),
      C('#5c1c16', 0, 0.84, 0.38, 0, 0.78, 0.5, 0.012), ...pair((s) => C('#5c1c16', 0, 0.78, 0.5, s * 0.04, 0.77, 0.56, 0.01, 0.003))]);
  }

  function dragon(o) {
    const c = o.body, belly = o.belly, wing = o.wing, horn = BONE;
    return [E(c, 0, 0.5, -0.1, 0.25, 0.27, 0.36), E(belly, 0, 0.44, 0.1, 0.16, 0.2, 0.18, 0.04),
      ...pair((s) => [C(c, s * 0.18, 0.42, 0.06, s * 0.24, 0.07, 0.16, 0.1, 0.06, 0.05), E(c, s * 0.24, 0.05, 0.22, 0.08, 0.05, 0.12),
        C(c, s * 0.19, 0.45, -0.26, s * 0.26, 0.07, -0.3, 0.12, 0.06, 0.05), E(c, s * 0.26, 0.05, -0.25, 0.08, 0.05, 0.13),
        C(c, s * 0.14, 0.7, -0.18, s * 0.52, 1.32, -0.34, 0.045, 0.025), C(c, s * 0.52, 1.32, -0.34, s * 0.84, 1.12, -0.3, 0.025, 0.01),
        E(wing, s * 0.34, 0.92, -0.3, 0.2, 0.27, 0.022), E(wing, s * 0.56, 1.0, -0.32, 0.18, 0.26, 0.02), E(wing, s * 0.73, 0.98, -0.3, 0.11, 0.2, 0.018)]),
      C(c, 0, 0.66, 0.1, 0, 1.0, 0.26, 0.13, 0.085, 0.08), E(c, 0, 1.08, 0.3, 0.12, 0.11, 0.15, 0.05),
      C(c, 0, 1.07, 0.36, 0, 0.99, 0.6, 0.09, 0.06, 0.04), C(belly, 0, 0.97, 0.36, 0, 0.94, 0.56, 0.05, 0.035, 0.03),
      ...pair((s) => [S('#140808', s * 0.04, 1.02, 0.66, 0.018), C(horn, s * 0.08, 1.16, 0.24, s * 0.2, 1.4, 0.02, 0.04, 0.005)]),
      ...sockets(0.08, 1.12, 0.4, 0.032), ...glowEyes(0.08, 1.12, 0.42, 0.02, o.eye || '#d08a20'),
      ...[0, 1, 2, 3, 4].map((i) => C(horn, 0, 0.74 - i * 0.03, -0.04 - i * 0.12, 0, 0.86 - i * 0.03, -0.08 - i * 0.12, 0.03, 0.004)),
      C(c, 0, 0.4, -0.4, 0.18, 0.16, -0.62, 0.1, 0.06, 0.05), C(c, 0.18, 0.16, -0.62, 0.5, 0.2, -0.42, 0.06, 0.02, 0.03)];
  }

  function insect(o) {
    const c = o.body, leg = o.leg || c;
    const p = [E(c, 0, 0.32, -0.3, (o.abdomen || 0.2) * 0.9, o.abdomen || 0.2, (o.abdomen || 0.2) * 1.2), S(c, 0, 0.3, 0, 0.12, 0.03), E(c, 0, 0.36, 0.22, 0.13, 0.11, 0.14, 0.02)];
    const count = o.legs || 3;
    p.push(...pair((s) => Array.from({length: count}, (_, i) => {
      const z = 0.14 - i * (0.34 / (count - 1));
      const kz = z * 2.2 + 0.05;
      return [C(leg, s * 0.08, 0.3, z, s * 0.34, 0.48, kz, 0.03, 0.024), C(leg, s * 0.34, 0.48, kz, s * 0.48, 0.03, kz * 1.15, 0.024, 0.012)];
    }).flat()));
    p.push(...glowEyes(0.07, 0.42, 0.32, 0.026, o.glow || '#7a2a1c'));
    if (o.antennae) p.push(...pair((s) => [C(leg, s * 0.05, 0.44, 0.3, s * 0.2, 0.74, 0.44, 0.014), S(o.tip || leg, s * 0.2, 0.74, 0.44, 0.026)]));
    if (o.jaws) p.push(...pair((s) => C(BONE, s * 0.07, 0.32, 0.32, s * 0.025, 0.27, 0.46, 0.024, 0.005)));
    if (o.mark) p.push(E(o.mark, 0, 0.5, -0.3, 0.06, 0.025, 0.09));
    return p;
  }

  function bird(o) {
    return [E(o.body, 0, 0.52, -0.04, 0.2, 0.22, 0.27), E(o.body, 0, 0.84, 0.14, 0.11, 0.13, 0.13, 0.08),
      C(o.beak, 0, 0.84, 0.24, 0, 0.78, 0.42, 0.05, 0.006), ...glowEyes(0.06, 0.88, 0.22, 0.02, o.eye),
      ...pair((s) => [E(o.wing, s * 0.21, 0.54, -0.08, 0.05, 0.17, 0.25), C(o.leg, s * 0.08, 0.34, 0, s * 0.1, 0.05, 0.04, 0.026),
        C(o.leg, s * 0.1, 0.05, 0.04, s * 0.1, 0.03, 0.18, 0.02, 0.01)]),
      ...[-0.1, 0, 0.1].map((dx) => C(o.tail, dx * 0.4, 0.5, -0.26, dx * 2, 0.86, -0.56, 0.05, 0.02)),
      ...[0, 1, 2].map((i) => S(o.comb, 0, 0.98 - i * 0.015, 0.18 - i * 0.07, 0.04, 0.02))];
  }

  function beastTorso(o) {
    const horse = quadruped({fur: o.fur, belly: o.fur, ears: 'none', tail: 'long', by: 0.48, neck: 0.05, head: 0.05, snout: 0}).filter((part) => part.p[2] < 0.3 && part.t !== 0 || part.p[1] < 0.6);
    return horse.concat([E(o.skin, 0, 0.88, 0.22, 0.15, 0.24, 0.11, 0.05), E(o.skin, 0, 1.06, 0.22, 0.2, 0.07, 0.11, 0.04), C(o.skin, 0, 1.1, 0.22, 0, 1.18, 0.23, 0.05),
      E(o.skin, 0, 1.26, 0.24, 0.12, 0.15, 0.13), E(o.hair, 0, 1.31, 0.21, 0.135, 0.12, 0.13), ...sockets(0.045, 1.27, 0.35, 0.024),
      C(o.hair, 0, 1.18, 0.3, 0, 1.12, 0.33, 0.06, 0.05, 0.02),
      ...pair((s) => C(o.skin, s * 0.18, 1.04, 0.2, s * 0.3, 0.74, 0.3, 0.05, 0.04)), ...weapon('bow', 0.3, 0.76)]);
  }

  // Formless things: lumps that melt into each other, no face.
  function ooze(c, lumps, sheen) {
    return lumps.map((q, i) => S(i % 3 === 2 && sheen ? sheen : c, q[0], q[1], q[2], q[3], i ? 0.09 : 0));
  }

  // One entry per monster class: size on the board, accent colour and parts.
  const skin = '#a58a72', pale = '#9c9488';
  const CLASSES = {
    a: ['昆虫', 1.0, '#8a5a3a', () => insect({body: '#3a2418*', leg: '#24160e', antennae: true, jaws: true, glow: '#8a2a18'})],
    b: ['ブロブ', 1.0, '#8a9a4a', () => [...ooze('#6d7434', [[0, 0.22, 0, 0.27], [-0.2, 0.14, 0.1, 0.16], [0.22, 0.13, 0.02, 0.15], [0.05, 0.42, -0.03, 0.15], [0.14, 0.3, 0.16, 0.1]], '#8a8a40'),
      ...[[-0.1, 0.36, 0.17], [0.12, 0.24, 0.24], [0.02, 0.5, 0.08]].map((q) => S('#3e4418', q[0], q[1], q[2], 0.035))], 0.9],
    c: ['コカトリス', 1.05, '#9a8a4a', () => [...bird({body: '#6a6236', wing: '#3e4228', beak: '#7a6a3a', tail: '#2e3420', comb: '#5c1c16', eye: '#c04a20', leg: '#6a5a3a'}),
      C('#4a4a2a', 0, 0.42, -0.26, 0.2, 0.2, -0.5, 0.05, 0.02)]],
    d: ['犬', 1.05, '#9a7a5a', () => quadruped({fur: '#5e4c3a', belly: '#7a6a56', ears: 'point', tail: 'bushy', snout: 0.2, head: 0.14, muzzleSize: 0.9, glow: '#b09030'})],
    e: ['目玉', 1.0, '#7a9aa8', () => [S('#a89e88', 0, 0.62, 0, 0.3), S('#40525a', 0, 0.62, 0.22, 0.13), S('#080606', 0, 0.62, 0.3, 0.07),
      ...[[0.6, 0.2], [2.2, -0.3], [3.6, 0.5], [5.0, -0.1]].map((q) => C('#6a2a22', 0.3 * Math.cos(q[0]) * 0.5, 0.62 + 0.3 * Math.sin(q[0]) * 0.5, 0.24, 0.29 * Math.cos(q[0] + q[1]), 0.62 + 0.29 * Math.sin(q[0] + q[1]), 0.06, 0.012)),
      C('#4a2e26', 0, 0.36, -0.1, 0.04, 0.02, -0.2, 0.06, 0.012, 0.04)]],
    f: ['猫', 1.0, '#9a7a4a', () => quadruped({fur: '#5c4a36', belly: '#7a6650', ears: 'point', tail: 'long', snout: 0.05, muzzleSize: 0.85, head: 0.16, glow: '#9ab040'})],
    g: ['グレムリン', 0.92, '#7a8a5a', () => humanoid({skin: '#4a5038', ears: 'big', fangs: true, glow: '#c0a030', longArms: true, nobelt: true, stoop: true, boots: '#2e3220', wings: '#34382a', head: 0.15, horns: '#2a2418'})],
    h: ['ドワーフ類', 0.9, '#9a7a5a', () => humanoid({skin, shirt: '#4a3626', pants: '#3a342e', beard: '#4a2e1c', hat: 'helm', hatColor: '#55524c', bulk: 1.25, weapon: 'pick', nose: 0.036})],
    i: ['インプ', 0.85, '#9a4a3a', () => humanoid({skin: '#5c2018', horns: '#1e1410', wings: '#341410', tail: '#4a1a14', glow: '#d09030', fangs: true, nobelt: true, boots: '#3a1410', stoop: true})],
    j: ['ゼリー', 0.95, '#5a6a9a', () => [B('#34405c', 0, 0.24, 0, 0.36, 0.24, 0.32, 0.16), B('#2a3450', 0, 0.2, 0, 0.26, 0.15, 0.22, 0.1),
      ...[[-0.14, 0.42, 0.18], [0.16, 0.36, 0.26], [0.04, 0.47, -0.08]].map((q) => S('#4a5878', q[0], q[1], q[2], 0.05)), S('#1a1e2a', 0.02, 0.22, 0.12, 0.09)], 0.85],
    k: ['コボルド', 0.9, '#8a6a3a', () => humanoid({skin: '#5a4428', shirt: '#3a3026', pants: '#2e2820', ears: 'dog', snout: true, snoutColor: '#5a4428', horns: '#8a7a60', tail: '#5a4428', weapon: 'spear', glow: '#b03a20', stoop: true})],
    l: ['レプラコーン', 0.86, '#5a8a4a', () => humanoid({skin, shirt: '#2a3e24', pants: '#263222', beard: '#6a3a1e', hat: 'tall', hatColor: '#24301e', ears: 'point', nose: 0.034, bulk: 0.95})],
    m: ['ミミック', 1.0, '#8a6a3a', () => [B(WOOD, 0, 0.24, 0, 0.36, 0.22, 0.24, 0.03), B('#5a3e26', 0, 0.72, -0.14, 0.37, 0.09, 0.22, 0.05), B('#140808', 0, 0.48, 0.02, 0.31, 0.05, 0.2),
      ...pair((s) => B(IRON, s * 0.24, 0.3, 0, 0.03, 0.23, 0.25, 0.01)), B(IRON, 0, 0.3, 0.25, 0.05, 0.07, 0.02),
      ...[-0.24, -0.08, 0.08, 0.24].flatMap((x) => [C(BONE, x, 0.45, 0.23, x, 0.59, 0.24, 0.034, 0.004), C(BONE, x, 0.66, 0.09, x, 0.53, 0.12, 0.03, 0.004)]),
      E('#5c1c16', 0.02, 0.45, 0.24, 0.09, 0.03, 0.18), ...glowEyes(0.14, 0.78, 0.1, 0.03, '#c05020')]],
    n: ['ニンフ', 1.0, '#7a9a8a', () => humanoid({skin: '#b29a84', robe: '#3e4c42', shirt: '#46564a', trim: '#6a6040', hair: '#4a2618', longHair: true, bulk: 0.85})],
    o: ['オーク', 1.0, '#7a8a4a', () => humanoid({skin: '#4a5430', shirt: '#3a3430', pants: '#2c2a26', ears: 'point', tusks: true, hair: '#141210', glow: '#b03a20', bulk: 1.1, weapon: 'axe', stoop: true, shield: '#3a2a1e'})],
    p: ['ピアサー', 1.0, '#8a8478', () => [C('#4e4a44', 0, 0.06, 0, 0, 0.92, 0, 0.27, 0.008), ...[[-0.24, 0.1], [0.24, -0.06], [0.1, 0.24]].map((q) => C('#44403a', q[0], 0.02, q[1], q[0] * 0.9, 0.34, q[1], 0.1, 0.008, 0.05)), ...glowEyes(0.07, 0.34, 0.2, 0.024, '#b04030')]],
    q: ['四足獣', 1.2, '#8a7a6a', () => quadruped({fur: '#3e3228', belly: '#54463a', ears: 'round', tail: 'long', bulk: 1.35, snout: 0.16, muzzleSize: 1.3, tusks: true, neck: 0.14, head: 0.17, spine: '#2a221c'})],
    r: ['ネズミ', 0.82, '#8a7a6a', () => quadruped({fur: '#4a4038', belly: '#625648', ears: 'round', tail: 'thin', snout: 0.19, muzzleSize: 0.75, by: 0.28, neck: 0.12, head: 0.14, glow: '#b03020'})],
    s: ['クモ', 1.05, '#9a4a3a', () => insect({body: '#1c1816*', leg: '#2a2420', legs: 4, abdomen: 0.25, glow: '#c03020', jaws: true, mark: '#5c1c16'})],
    t: ['トラッパー', 1.0, '#7a6a8a', () => [E('#3a323a', 0, 0.12, 0, 0.46, 0.11, 0.4), E('#423a42', 0, 0.22, -0.02, 0.27, 0.19, 0.23, 0.12), ...[0, 1, 2, 3, 4, 5].map((i) => S('#3a323a', 0.42 * Math.cos(i * 1.05), 0.07, 0.36 * Math.sin(i * 1.05), 0.1, 0.08)), ...glowEyes(0.1, 0.34, 0.19, 0.026, '#c0a030')]],
    u: ['馬', 1.15, '#a8a090', () => quadruped({fur: '#4a4036', belly: '#5a4e42', ears: 'point', tail: 'bushy', mane: '#1a1612', horn: BONE, by: 0.6, neck: 0.42, snout: 0.2, head: 0.13, muzzleSize: 1.05})],
    v: ['渦', 1.05, '#8a9aa0', () => [T('#6a6a62', 0.03, 0.14, 0, 0.1, 0.045), T('#5a5c58', -0.03, 0.34, 0, 0.18, 0.05), T('#6e6c64', 0.04, 0.56, 0, 0.26, 0.055), T('#5a5c58', -0.02, 0.8, 0, 0.35, 0.06),
      C('#4e4e4a', 0, 0.06, 0, 0.02, 0.84, 0, 0.04, 0.16, 0.06)], 0.8],
    w: ['ワーム', 1.05, '#9a7a6a', () => [...[[-0.34, 0.12, -0.3, 0.12], [-0.2, 0.14, -0.14, 0.14], [-0.02, 0.18, -0.06, 0.16], [0.1, 0.34, 0, 0.17], [0.08, 0.56, 0.08, 0.18], [0.02, 0.74, 0.18, 0.19]].map((q) => S('#6e5450', q[0], q[1], q[2], q[3], 0.05)),
      ...[0.2, 0.42, 0.62].map((y, i) => T('#4e3a36', 0.06 - i * 0.02, y, 0.04 * i, 0.16, 0.014)),
      S('#1a0a08', 0.02, 0.74, 0.32, 0.11), ...[0, 1, 2, 3, 4, 5].map((i) => G(BONE, 0.02 + 0.1 * Math.cos(i * 1.05), 0.74 + 0.1 * Math.sin(i * 1.05), 0.37, 0.04))]],
    x: ['虫', 0.9, '#5a8a9a', () => insect({body: '#2a3640*', leg: '#3e5a66', antennae: true, tip: '#6aa0b0!', glow: '#80b0c0', abdomen: 0.19, mark: '#3e7a8a!'})],
    y: ['光', 1.0, '#c0a050', () => [S('#d8b860!', 0, 0.72, 0, 0.17), S('#a88a40!', 0, 0.72, 0, 0.23, 0), ...[[1, 0], [-1, 0], [0, 1], [0, -1], [0.7, 0.7], [-0.7, 0.7], [0.7, -0.7], [-0.7, -0.7]].map((q) => C('#8a7038!', q[0] * 0.24, 0.72 + q[1] * 0.24, 0, q[0] * 0.38, 0.72 + q[1] * 0.38, 0, 0.026, 0.004))], 0.92],
    z: ['ズルーティ', 1.1, '#9a8a7a', () => humanoid({skin: '#5a4836', shirt: '#4a3a2c', pants: '#4a3a2c', boots: '#3a2c20', bulk: 1.35, longArms: true, wild: '#3a2c20', ears: 'point', fangs: true, nobelt: true, glow: '#b03a20', stoop: true, head: 0.16})],
    A: ['天使', 1.15, '#b8a880', () => humanoid({skin: '#a89480', robe: '#8e8676', shirt: '#8e8676', trim: '#7a6a40', hair: '#7a6a4a', longHair: true, halo: true, wings: '#7a766c', wingBone: '#5a564e', weapon: 'sword'})],
    B: ['コウモリ', 1.0, '#7a6a7a', () => [E('#2e2622', 0, 0.68, 0, 0.15, 0.18, 0.14), S('#2e2622', 0, 0.9, 0.05, 0.12, 0.05), ...pair((s) => [C('#2e2622', s * 0.07, 0.98, 0.02, s * 0.14, 1.18, 0, 0.05, 0.005), C('#2e2622', s * 0.12, 0.76, -0.04, s * 0.48, 1.02, -0.08, 0.032, 0.02), C('#2e2622', s * 0.48, 1.02, -0.08, s * 0.76, 0.8, -0.08, 0.02, 0.006), E('#3a302c', s * 0.33, 0.76, -0.08, 0.17, 0.17, 0.018), E('#3a302c', s * 0.55, 0.8, -0.09, 0.15, 0.15, 0.016), E('#3a302c', s * 0.69, 0.76, -0.09, 0.08, 0.1, 0.014)]), ...glowEyes(0.05, 0.93, 0.15, 0.022, '#c03020'), ...pair((s) => C(BONE, s * 0.03, 0.86, 0.15, s * 0.03, 0.8, 0.16, 0.012, 0.003))]],
    C: ['ケンタウロス', 1.2, '#9a7a5a', () => beastTorso({fur: '#4a3220', skin, hair: '#1e1610'})],
    D: ['ドラゴン', 1.45, '#9a4a3a', () => dragon({body: '#4e1a14', belly: '#6a5434', wing: '#3a1410'})],
    E: ['エレメンタル', 1.15, '#b0703a', () => [E('#8a3a12!', 0, 0.42, 0, 0.24, 0.34, 0.2), C('#a04a14!', 0, 0.55, 0, 0.06, 1.2, 0, 0.18, 0.008, 0.08), ...pair((s) => [C('#a04a14!', s * 0.14, 0.5, 0, s * 0.42, 0.92, 0, 0.1, 0.008, 0.08), C('#c07a20!', s * 0.08, 0.3, 0.12, s * 0.22, 0.72, 0.14, 0.08, 0.006)]), S('#d0a040!', 0, 0.42, 0.13, 0.12), ...pair((s) => S('#1a0806', s * 0.07, 0.62, 0.2, 0.03))]],
    F: ['キノコ', 1.0, '#8a9a6a', () => [...[[0, 0, 0.6, 0.19, 0.12], [-0.26, 0.12, 0.36, 0.13, 0.08], [0.24, -0.08, 0.42, 0.14, 0.09], [0.12, 0.24, 0.24, 0.1, 0.06]].flatMap((q) => [
      C('#8a8068', q[0], 0.02, q[1], q[0] * 1.05, q[2], q[1], q[4] * 0.55, q[4] * 0.45, 0.04), E(q[0] ? '#5a5234' : '#6a5a3a', q[0] * 1.05, q[2], q[1], q[3], q[3] * 0.42, q[3], 0.03)]),
      ...[[-0.06, 0.66, 0.12], [0.08, 0.64, -0.08], [-0.3, 0.4, 0.18], [0.3, 0.46, 0.02]].map((q) => S('#7a7a4a', q[0], q[1], q[2], 0.03)), E('#3e4a2a', 0, 0.02, 0, 0.42, 0.03, 0.38)]],
    G: ['ノーム', 0.82, '#9a6a4a', () => humanoid({skin, shirt: '#3a4434', pants: '#3a342e', beard: '#8a8274', hat: 'phrygian', hatColor: '#5a3a26', bulk: 1.1, nose: 0.04, head: 0.16})],
    H: ['巨人', 1.4, '#a88a5a', () => humanoid({skin: '#8a6a50', shirt: '#4a3a2a', pants: '#3a3028', beard: '#2e2014', hair: '#2e2014', bulk: 1.35, weapon: 'club', head: 0.15, glow: '#a07a40'})],
    J: ['ジャバウォック', 1.45, '#7a5a8a', () => dragon({body: '#2c2230', belly: '#4a4434', wing: '#221a26', eye: '#b0c040'})],
    K: ['警官', 1.0, '#6a7a9a', () => humanoid({skin, shirt: '#262c3a', pants: '#20242e', boots: '#121212', hat: 'cap', hatColor: '#20242e', beard: '#2e2014', weapon: 'baton'})],
    L: ['リッチ', 1.15, '#8a7a9a', () => humanoid({skin: '#8e8672', robe: '#241a28', shirt: '#2c2030', trim: '#5a4a2a', skull: true, glow: '#80c050', hat: 'crown', weapon: 'staff', gloves: '#8e8672', bulk: 0.9})],
    M: ['ミイラ', 1.05, '#a89a80', () => [...humanoid({skin: '#7a705a', shirt: '#776c56', pants: '#6e644e', boots: '#625a46', reach: true, glow: '#b09a40', hat: 'bandage', nobelt: true}), ...[0.7, 0.86, 1.0].map((y) => T('#4e4636', 0, y, 0, 0.19, 0.016))]],
    N: ['ナーガ', 1.2, '#5a8a7a', () => serpent({body: '#26382e', under: '#6a6040', torso: '#9a8670', hair: '#141210', eye: '#c0a030'})],
    O: ['オーガ', 1.3, '#8a8a5a', () => humanoid({skin: '#5a5634', shirt: '#3e3020', pants: '#33291a', belly: '#625e3a', bulk: 1.45, tusks: true, weapon: 'club', head: 0.16, glow: '#a03a20', stoop: true})],
    P: ['プリン', 1.1, '#6a5a4a', () => [...ooze('#18130f', [[0, 0.18, 0, 0.3], [-0.24, 0.12, 0.08, 0.19], [0.26, 0.11, 0.04, 0.18], [0.04, 0.38, -0.04, 0.18], [0.3, 0.08, 0.22, 0.1], [-0.08, 0.3, 0.2, 0.12]], '#2a2018'),
      ...[[-0.08, 0.5, 0.06], [0.14, 0.34, 0.24], [-0.24, 0.24, 0.2]].map((q) => S('#4a3a2a*', q[0], q[1], q[2], 0.03))]],
    Q: ['量子力学者', 1.05, '#9a9a9a', () => humanoid({skin, shirt: '#3a3a3e', pants: '#26262a', sleeve: '#3a3a3e', wild: '#8a8680', glasses: true, beard: '#8a8680', cape: '#3a3a3e'})],
    R: ['サビの怪物', 1.1, '#a86a3a', () => quadruped({fur: '#6a3a1a', belly: '#7a4a24', ears: 'none', tail: 'thin', fin: '#4a2812', antennae: '#8a5a2a', bulk: 1.15, snout: 0.08, neck: 0.14, spine: '#4a2812'})],
    S: ['ヘビ', 1.05, '#6a8a4a', () => serpent({body: '#34401e', under: '#6a6a40', eye: '#c08a20'})],
    T: ['トロル', 1.3, '#5a8a5a', () => humanoid({skin: '#344432', shirt: '#2a3426', pants: '#2c2c22', longArms: true, ears: 'point', fangs: true, wild: '#1a2418', glow: '#b04020', nose: 0.05, bulk: 1.15, nobelt: true, stoop: true, head: 0.15})],
    U: ['アンバーハルク', 1.3, '#9a6a3a', () => [...humanoid({skin: '#3e2a1a', shirt: '#34241a', pants: '#2c1e14', boots: '#1e140c', bulk: 1.45, longArms: true, glow: '#c09030', nobelt: true, head: 0.17, stoop: true}), ...pair((s) => [C(BONE, s * 0.09, 1.08, 0.2, s * 0.15, 0.98, 0.32, 0.034, 0.016), C(BONE, s * 0.15, 0.98, 0.32, s * 0.04, 0.94, 0.38, 0.016, 0.005)])]],
    V: ['吸血鬼', 1.1, '#9a4a4a', () => humanoid({skin: '#a49c96', shirt: '#1c1a1a', pants: '#141212', cape: '#3e0e0c', hair: '#0e0c0c', glow: '#c02a1a', fangs: true, ears: 'point'})],
    W: ['レイス', 1.1, '#7a8a9a', () => [C('#1e2024', 0, 0.16, -0.1, 0, 0.9, 0, 0.09, 0.22), C('#1e2024', 0, 0.16, -0.1, -0.2, 0.02, -0.26, 0.08, 0.008, 0.06), E('#22252a', 0, 1.18, -0.04, 0.19, 0.22, 0.19, 0.08), E('#020203', 0, 1.15, 0.08, 0.12, 0.15, 0.1), ...glowEyes(0.05, 1.17, 0.17, 0.024, '#8ab0c0'), ...pair((s) => [C('#1e2024', s * 0.16, 0.9, 0, s * 0.34, 0.66, 0.24, 0.09, 0.05), C('#6a665e', s * 0.36, 0.64, 0.28, s * 0.4, 0.56, 0.32, 0.02, 0.008)])], 0.88],
    X: ['ゾーン', 1.15, '#8a847a', () => [C('#4a443c', 0, 0.2, 0, 0, 0.72, 0, 0.3, 0.2), ...[-0.55, 0, 0.55].flatMap((a) => [S('#140e0a', Math.sin(a) * 0.23, 0.74, Math.cos(a) * 0.23, 0.05), S('#b08a30!', Math.sin(a) * 0.26, 0.74, Math.cos(a) * 0.26, 0.022)]), ...pair((s) => [C('#56504a', s * 0.24, 0.55, 0, s * 0.52, 0.3, 0.12, 0.08, 0.04), C('#56504a', s * 0.18, 0.2, 0, s * 0.3, 0.03, 0.12, 0.09, 0.05)]), B('#140e0a', 0, 0.98, 0.02, 0.12, 0.03, 0.1, 0.02), ...pair((s) => C(BONE, s * 0.1, 0.96, 0.08, s * 0.05, 1.1, 0.08, 0.03, 0.004))]],
    Y: ['イエティ', 1.3, '#a8a8a0', () => humanoid({skin: '#4e4a48', shirt: '#8a8478', pants: '#8a8478', sleeve: '#8a8478', boots: '#6a665e', bulk: 1.4, longArms: true, wild: '#8a8478', hair: '#8a8478', fangs: true, nobelt: true, stoop: true, glow: '#a03020'})],
    Z: ['ゾンビ', 1.0, '#7a8a6a', () => humanoid({skin: '#4e5640', shirt: '#36383a', pants: '#2e2a24', reach: true, hair: '#24221a', glow: '#a8a040', stoop: true})],
    '&': ['大悪魔', 1.45, '#a04a3a', () => humanoid({skin: '#4a1410', shirt: '#3a100c', pants: '#24080a', horns: '#141010', wings: '#200a08', wingBone: '#140808', tail: '#3a100c', glow: '#d09030', fangs: true, bulk: 1.25, weapon: 'trident'})],
    "'": ['ゴーレム', 1.25, '#8a8070', () => [B('#4e463e', 0, 0.62, 0, 0.25, 0.22, 0.17, 0.04), B('#56504a', 0, 1.02, 0.03, 0.16, 0.14, 0.15, 0.03), ...pair((s) => [B('#463e36', s * 0.14, 0.2, 0, 0.1, 0.19, 0.11, 0.03), B('#4e463e', s * 0.39, 0.6, 0.02, 0.09, 0.2, 0.1, 0.03), B('#56504a', s * 0.42, 0.34, 0.06, 0.11, 0.1, 0.11, 0.03), S('#c08a30!', s * 0.065, 1.04, 0.18, 0.026)]), ...[[-0.1, 0.7], [0.12, 0.52], [0.02, 0.86]].map((q) => B('#2a241e', q[0], q[1], 0.17, 0.06, 0.008, 0.006, 0.002))]],
    ':': ['トカゲ', 1.05, '#6a8a4a', () => [E('#3a4422', 0, 0.2, -0.05, 0.15, 0.12, 0.34), E('#3a4422', 0, 0.27, 0.36, 0.11, 0.09, 0.18, 0.08), E('#5a5a36', 0, 0.13, 0, 0.11, 0.07, 0.28, 0.04), ...glowEyes(0.07, 0.33, 0.44, 0.018, '#b07a20'), ...pair((s) => [-1, 1].flatMap((z) => [C('#3a4422', s * 0.11, 0.18, z * 0.2 - 0.05, s * 0.34, 0.14, z * 0.24, 0.05, 0.038), E('#2e361a', s * 0.38, 0.04, z * 0.27 + 0.04, 0.06, 0.035, 0.08)])), C('#3a4422', 0, 0.2, -0.34, 0.2, 0.12, -0.6, 0.08, 0.045, 0.05), C('#3a4422', 0.2, 0.12, -0.6, 0.5, 0.07, -0.42, 0.045, 0.008, 0.02), ...[0, 1, 2, 3].map((i) => G('#26301a', 0, 0.33, 0.16 - i * 0.14, 0.05))]],
    ';': ['海の怪物', 1.15, '#5a8a9a', () => [T('#2a3a40', 0, 0.03, 0, 0.36, 0.04), T('#34464c', 0, 0.02, 0, 0.48, 0.02), C('#24363a', -0.16, 0.0, -0.12, -0.08, 0.5, -0.1, 0.15, 0.12, 0.05), C('#24363a', -0.08, 0.5, -0.1, 0.04, 0.86, 0.1, 0.12, 0.1, 0.05), E('#24363a', 0.05, 0.9, 0.2, 0.14, 0.12, 0.2, 0.05), ...glowEyes(0.08, 0.96, 0.3, 0.022, '#c04a20'), ...[0, 1, 2].map((i) => G('#5a3420', -0.06 - i * 0.04, 1.0 - i * 0.26, 0 - i * 0.1, 0.08)), ...pair((s) => C('#5a3420', s * 0.1, 0.92, 0.14, s * 0.3, 1.0, 0.02, 0.04, 0.005)), E('#24363a', 0.3, 0.1, -0.22, 0.1, 0.16, 0.05)]],
    '@': ['人間・エルフ', 1.0, '#8a9aa8', () => humanoid({skin, shirt: '#3a3a2c', pants: '#2e2a24', hair: '#3a2618', cape: '#2a2e26', hat: 'hood', hatColor: '#2a2e26', weapon: 'dagger'})],
    I: ['見えない何か', 1.0, '#8a8a8a', () => [E('#4a4a4e', 0, 0.62, 0, 0.24, 0.3, 0.22), ...glowEyes(0.06, 0.7, 0.2, 0.022, '#90a0a8')], 0.45],
  };

  // Player outfits, chosen from the rank title in the status line.
  const ROLES = {
    Arc: ['考古学者', {shirt: '#5a4028', pants: '#5c5446', hat: 'straw', hatColor: '#4a3622', weapon: 'pick', hair: '#2e2014', sleeve: '#5a4028'}],
    Bar: ['蛮族', {shirt: skin, pants: '#3e2c1e', hair: '#141210', longHair: true, weapon: 'axe', bulk: 1.2, belly: skin, cape: '#4a3a2a'}],
    Cav: ['原始人', {shirt: '#5a4428', pants: '#4a3420', wild: '#241810', hair: '#241810', beard: '#241810', weapon: 'club', bulk: 1.15, nobelt: true}],
    Hea: ['治療師', {shirt: '#8a8474', robe: '#8a8474', trim: '#3a4a30', hat: 'hood', hatColor: '#6e6a5e', weapon: 'staff'}],
    Kni: ['騎士', {shirt: '#6a6a6a*', pants: '#5a5a5a*', boots: '#3e3e3e*', gloves: '#5a5a5a*', sleeve: '#626262*', hat: 'plume', hatColor: '#6a6a6a', weapon: 'sword', shield: '#2a3048', cape: '#4a1410', bulk: 1.1}],
    Mon: ['僧兵', {shirt: '#6a4220', robe: '#6a4220', trim: '#3a2210', hat: 'hood', hatColor: '#5e3a1c'}],
    Pri: ['僧侶', {shirt: '#7a7466', robe: '#7a7466', trim: '#6a5430', hat: 'mitre', hatColor: '#7a7466', weapon: 'mace', cape: '#2e2236'}],
    Ran: ['野伏', {shirt: '#2e3a26', pants: '#2e2a24', hat: 'hood', hatColor: '#26301e', weapon: 'bow', cape: '#26301e', ears: 'point'}],
    Rog: ['盗賊', {shirt: '#222020', pants: '#181616', hat: 'hood', hatColor: '#262424', weapon: 'dagger', cape: '#1e1c1c', gloves: '#141212'}],
    Sam: ['侍', {shirt: '#5c1a14', pants: '#1e1e24', boots: '#121212', hat: 'kabuto', hatColor: '#3a1410', weapon: 'katana', sleeve: '#4a1610'}],
    Tou: ['観光客', {shirt: '#7a3a34', pants: '#2c3a4a', boots: '#4a3622', hat: 'straw', hatColor: '#8a7a50', hair: '#3a2416', belly: '#7a3a34', glasses: true}],
    Val: ['ヴァルキリー', {shirt: '#5e5e5e*', sleeve: '#5e5e5e*', pants: '#2e3240', hat: 'winged', hatColor: '#5a5a5a', hair: '#8a7444', longHair: true, weapon: 'sword', shield: '#4a2a1a', cape: '#4a1410'}],
    Wiz: ['魔法使い', {shirt: '#262a40', robe: '#262a40', trim: '#6a5430', hat: 'cone', hatColor: '#262a40', beard: '#8a8478', weapon: 'staff'}],
    '': ['冒険者', {shirt: '#5a5a5a*', pants: '#2e2a24', hat: 'helm', hatColor: '#5a5a5a', weapon: 'sword', shield: '#3a2a1e', cape: '#3e2a1c'}],
  };
  const TITLES = {
    Arc: 'Digger,Field Worker,Investigator,Exhumer,Excavator,Spelunker,Speleologist,Collector,Curator',
    Bar: 'Plunderer,Plunderess,Pillager,Bandit,Brigand,Raider,Reaver,Slayer,Chieftain,Chieftainess,Conqueror,Conqueress',
    Cav: 'Troglodyte,Aborigine,Wanderer,Vagrant,Wayfarer,Roamer,Nomad,Rover,Pioneer',
    Hea: 'Rhizotomist,Empiric,Embalmer,Dresser,Medicus ossium,Medica ossium,Herbalist,Magister,Magistra,Physician,Chirurgeon',
    Kni: 'Gallant,Esquire,Bachelor,Sergeant,Knight,Banneret,Chevalier,Chevaliere,Seignieur,Dame,Paladin',
    Mon: 'Candidate,Novice,Initiate,Student of Stones,Student of Waters,Student of Metals,Student of Winds,Student of Fire,Master',
    Pri: 'Aspirant,Acolyte,Adept,Priest,Priestess,Curate,Canon,Canoness,Lama,Patriarch,Matriarch,High Priest,High Priestess',
    Ran: 'Tenderfoot,Lookout,Trailblazer,Reconnoiterer,Reconnoiteress,Scout,Arbalester,Archer,Sharpshooter,Marksman,Markswoman',
    Rog: 'Footpad,Cutpurse,Rogue,Pilferer,Robber,Burglar,Filcher,Magsman,Magswoman,Thief',
    Sam: 'Hatamoto,Ronin,Ninja,Kunoichi,Joshu,Ryoshu,Kokushu,Daimyo,Kuge,Shogun',
    Tou: 'Rambler,Sightseer,Excursionist,Peregrinator,Peregrinatrix,Traveler,Journeyer,Voyager,Explorer,Adventurer',
    Val: 'Stripling,Skirmisher,Fighter,Man-at-arms,Woman-at-arms,Warrior,Swashbuckler,Hero,Heroine,Champion,Lord,Lady',
    Wiz: 'Evoker,Conjurer,Thaumaturge,Magician,Enchanter,Enchantress,Sorcerer,Sorceress,Necromancer,Wizard,Mage',
  };

  // Items are a little brighter than the monsters so that loot still reads in
  // the dark; gold and gems keep their glint.
  const ITEMS = {
    '!': () => [S('#5a2440*', 0, 0.22, 0, 0.2), C('#4a3a40*', 0, 0.38, 0, 0, 0.56, 0, 0.065, 0.06, 0.03), C('#4a3020', 0, 0.58, 0, 0, 0.64, 0, 0.07), S('#a04a70!', 0, 0.2, 0.1, 0.07)],
    '?': () => [C('#a89a78', -0.24, 0.16, 0.06, 0.24, 0.16, 0.06, 0.11), ...pair((s) => [C('#8a7a58', s * 0.24, 0.16, 0.06, s * 0.3, 0.16, 0.06, 0.13), S('#4a3020', s * 0.33, 0.16, 0.06, 0.045)]), T('#5c1c16', 0, 0.16, 0.06, 0.115, 0.02, 'z')],
    '+': () => [B('#3e2014', 0, 0.14, 0, 0.26, 0.1, 0.2, 0.02), B('#9a8a68', 0.02, 0.14, 0.015, 0.25, 0.065, 0.2, 0.01), B('#4a2416', 0, 0.25, 0, 0.27, 0.025, 0.21, 0.01), S(GOLD, 0, 0.28, 0, 0.05)],
    ')': () => [C('#8d8a83*', -0.02, 0.2, 0, 0.18, 0.86, 0, 0.05, 0.01), C(IRON, -0.17, 0.3, 0, 0.14, 0.2, 0, 0.036), C(LEATHER, -0.03, 0.22, 0, -0.1, 0.04, 0, 0.042)],
    '[': () => [E('#5e5c58*', 0, 0.36, 0, 0.23, 0.3, 0.14), ...pair((s) => S('#6a6864*', s * 0.23, 0.54, 0, 0.1, 0.03)), T(LEATHER, 0, 0.16, 0, 0.17, 0.026), C('#4e4c48*', 0, 0.26, 0.14, 0, 0.56, 0.12, 0.02)],
    '%': () => [E('#6a3a2a', 0, 0.16, 0, 0.26, 0.13, 0.18), E('#8a6a4a', 0.04, 0.24, 0.02, 0.16, 0.06, 0.12, 0.04), C(BONE, 0.2, 0.18, 0, 0.36, 0.22, 0, 0.035), S(BONE, 0.37, 0.22, 0, 0.05)],
    '=': () => [T(GOLD, 0, 0.22, 0, 0.18, 0.045, 'z'), G('#4a8a8a*', 0, 0.44, 0, 0.11), S('#70b0b0!', 0, 0.44, 0.06, 0.03)],
    '"': () => [T(GOLD, 0, 0.42, 0, 0.2, 0.024, 'z'), G('#7a2a2a*', 0, 0.17, 0, 0.17), S('#c05040!', 0, 0.18, 0.08, 0.035)],
    '/': () => [C('#3e2c1e', -0.2, 0.08, 0, 0.14, 0.56, 0, 0.045, 0.03), S('#8aa0c0!', 0.17, 0.62, 0, 0.06)],
    '*': () => [G('#4a7a8a*', -0.02, 0.26, 0, 0.28), G('#5a6a7a*', 0.2, 0.13, 0.12, 0.14), G('#4a6a6a*', -0.22, 0.11, 0.1, 0.12), S('#8ac0c8!', 0.02, 0.3, 0.16, 0.04)],
    '$': () => [...[[-0.17, 0.05, 0.08], [0.18, 0.05, 0.02], [0, 0.05, -0.14], [0.02, 0.05, 0.18], [-0.05, 0.14, 0], [0.11, 0.14, 0.09], [0.01, 0.23, 0.04]].map((q) => E('#b08a30*', q[0], q[1], q[2], 0.13, 0.045, 0.13))],
    '(': () => [B(WOOD, 0, 0.18, 0, 0.26, 0.15, 0.18, 0.02), B('#5a3e26', 0, 0.37, 0, 0.27, 0.06, 0.19, 0.04), ...pair((s) => B(IRON, s * 0.16, 0.24, 0, 0.024, 0.2, 0.2, 0.008)), S(IRON, 0, 0.3, 0.2, 0.04)],
    boulder: () => [S('#5a5248', 0, 0.42, 0, 0.4), S('#5a5248', -0.18, 0.3, 0.14, 0.24, 0.08), S('#625a50', 0.14, 0.56, 0.08, 0.24, 0.06), S('#4e463e', 0.22, 0.26, -0.08, 0.24, 0.08)],
  };

  // Every colour is pulled towards an aged, warm, earthy cast; glowing parts
  // keep most of their colour so that eyes and fire still read in the dark.
  function tone(hex, glow) {
    const n = parseInt(hex.slice(1, 7), 16);
    const c = [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
    const l = 0.3 * c[0] + 0.56 * c[1] + 0.14 * c[2], keep = glow ? 0.9 : 0.72;
    return c.map((v, i) => Math.max(0, l + (v - l) * keep) * [1.05, 0.98, 0.86][i]);
  }

  function compile(parts) {
    return parts.map((part) => {
      const flag = part.c.slice(-1);
      return {t: part.t, p: part.p, k: part.k, glow: flag === '!', gloss: flag === '*' ? 1 : 0, rgb: tone(part.c, flag === '!')};
    });
  }

  function distance(part, x, y, z) {
    const p = part.p;
    switch (part.t) {
      case 0: return Math.hypot(x - p[0], y - p[1], z - p[2]) - p[3];
      case 1: {
        const qx = (x - p[0]) / p[3], qy = (y - p[1]) / p[4], qz = (z - p[2]) / p[5];
        const k0 = Math.hypot(qx, qy, qz);
        const k1 = Math.hypot(qx / p[3], qy / p[4], qz / p[5]);
        return k1 > 0 ? k0 * (k0 - 1) / k1 : -Math.min(p[3], p[4], p[5]);
      }
      case 2: {
        const px = x - p[0], py = y - p[1], pz = z - p[2], bx = p[3] - p[0], by = p[4] - p[1], bz = p[5] - p[2];
        const h = Math.max(0, Math.min(1, (px * bx + py * by + pz * bz) / (bx * bx + by * by + bz * bz || 1)));
        return Math.hypot(px - bx * h, py - by * h, pz - bz * h) - (p[6] + (p[7] - p[6]) * h);
      }
      case 3: {
        const r = p[6];
        const qx = Math.abs(x - p[0]) - p[3] + r, qy = Math.abs(y - p[1]) - p[4] + r, qz = Math.abs(z - p[2]) - p[5] + r;
        return Math.hypot(Math.max(qx, 0), Math.max(qy, 0), Math.max(qz, 0)) + Math.min(Math.max(qx, qy, qz), 0) - r;
      }
      case 4: {
        const dx = x - p[0], dy = y - p[1], dz = z - p[2];
        return p[5] ? Math.hypot(Math.hypot(dx, dz) - p[3], dy) - p[4] : Math.hypot(Math.hypot(dx, dy) - p[3], dz) - p[4];
      }
      default: return (Math.abs(x - p[0]) + Math.abs(y - p[1]) + Math.abs(z - p[2]) - p[3]) * 0.577;
    }
  }

  function scene(parts, x, y, z) {
    let d = 1e9;
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i], di = distance(part, x, y, z);
      if (part.k > 0 && d < 1e8) {
        const h = Math.max(0, Math.min(1, 0.5 + 0.5 * (d - di) / part.k));
        d = d + (di - d) * h - part.k * h * (1 - h);
      } else if (di < d) {
        d = di;
      }
    }
    return d;
  }

  function material(parts, x, y, z) {
    let d = 1e9, rgb = [1, 1, 1], gloss = 0, glow = false;
    for (const part of parts) {
      const di = distance(part, x, y, z);
      if (part.k > 0 && d < 1e8) {
        const h = Math.max(0, Math.min(1, 0.5 + 0.5 * (d - di) / part.k));
        d = d + (di - d) * h - part.k * h * (1 - h);
        rgb = rgb.map((v, i) => v + (part.rgb[i] - v) * h);
        if (h > 0.5) { gloss = part.gloss; glow = part.glow; }
      } else if (di < d) {
        d = di;
        rgb = part.rgb;
        gloss = part.gloss;
        glow = part.glow;
      }
    }
    return {rgb, gloss, glow};
  }

  function reach(part) {
    const p = part.p;
    if (part.t === 0) return [p[0], p[1], p[2], p[3]];
    if (part.t === 1) return [p[0], p[1], p[2], Math.max(p[3], p[4], p[5])];
    if (part.t === 2) return [(p[0] + p[3]) / 2, (p[1] + p[4]) / 2, (p[2] + p[5]) / 2, Math.hypot(p[3] - p[0], p[4] - p[1], p[5] - p[2]) / 2 + Math.max(p[6], p[7])];
    if (part.t === 3) return [p[0], p[1], p[2], Math.hypot(p[3], p[4], p[5])];
    if (part.t === 4) return [p[0], p[1], p[2], p[3] + p[4]];
    return [p[0], p[1], p[2], p[3]];
  }

  const norm = (v) => {
    const n = Math.hypot(v[0], v[1], v[2]);
    return [v[0] / n, v[1] / n, v[2] / n];
  };
  // A warm torch key from the upper front left, a faint cold bounce from the
  // right and a dim ambient: hard, contrasty light without a rim.
  const KEY = norm([-0.6, 0.62, 0.5]), FILL = norm([0.85, -0.1, 0.3]);
  const KEY_RGB = [1.12, 0.9, 0.66], FILL_RGB = [0.1, 0.12, 0.16], AMBIENT = [0.15, 0.14, 0.15];
  // Figures are lifted a step above the board so that they stand out on the
  // stream: below 1 this raises the dark tones most and keeps the highlights.
  const LIFT = 0.76;
  const VIEW = [0, ST, CT];
  const HALF = norm([KEY[0] + VIEW[0], KEY[1] + VIEW[1], KEY[2] + VIEW[2]]);

  function trace(parts, yaw, image) {
    const cos = Math.cos(yaw), sin = Math.sin(yaw);
    // Bounding sphere so that empty pixels cost almost nothing.
    const spheres = parts.map(reach);
    const center = [0, 0, 0];
    for (const s of spheres) for (let i = 0; i < 3; i += 1) center[i] += s[i] / spheres.length;
    let radius = 0;
    for (const s of spheres) radius = Math.max(radius, Math.hypot(s[0] - center[0], s[1] - center[1], s[2] - center[2]) + s[3]);
    radius += 0.05;
    // Rays are parallel, so a part can only be hit where its bounding circle
    // covers the pixel. Every other part is left out of that pixel's march.
    const circles = spheres.map((s, i) => {
      const r = s[3] + parts[i].k + 0.09;
      return [s[0] * cos + s[2] * sin, s[1] * CT - (-s[0] * sin + s[2] * cos) * ST, r * r];
    });
    const active = [];
    const dx = 0 * cos - (-CT) * sin, dy = -ST, dz = 0 * sin + (-CT) * cos;
    const data = image.data;
    for (let py = 0; py < H; py += 1) {
      const v = (OY - py - 0.5) / UNIT;
      for (let px = 0; px < W; px += 1) {
        const u = (px + 0.5 - OX) / UNIT;
        active.length = 0;
        for (let i = 0; i < parts.length; i += 1) {
          const du = u - circles[i][0], dv = v - circles[i][1];
          if (du * du + dv * dv <= circles[i][2]) active.push(parts[i]);
        }
        if (!active.length) continue;
        const wx = u, wy = v * CT + 6 * ST, wz = -v * ST + 6 * CT;
        const ox = wx * cos - wz * sin, oy = wy, oz = wx * sin + wz * cos;
        const lx = ox - center[0], ly = oy - center[1], lz = oz - center[2];
        const b = lx * dx + ly * dy + lz * dz, c = lx * lx + ly * ly + lz * lz - radius * radius;
        const disc = b * b - c;
        if (disc <= 0) continue;
        const root = Math.sqrt(disc);
        let t = -b - root, hit = false;
        const end = -b + root;
        for (let step = 0; step < 56 && t < end; step += 1) {
          const d = scene(active, ox + dx * t, oy + dy * t, oz + dz * t);
          if (d < 0.006) { hit = true; break; }
          t += d * 0.9;
        }
        if (!hit) continue;
        const x = ox + dx * t, y = oy + dy * t, z = oz + dz * t, e = 0.008;
        const a = scene(active, x + e, y - e, z - e), bb = scene(active, x - e, y - e, z + e);
        const cc = scene(active, x - e, y + e, z - e), dd = scene(active, x + e, y + e, z + e);
        let nx = a - bb - cc + dd, ny = -a - bb + cc + dd, nz = -a + bb - cc + dd;
        const nl = Math.hypot(nx, ny, nz) || 1;
        nx /= nl; ny /= nl; nz /= nl;
        const m = material(active, x, y, z);
        // Lights live in view space, so turn the normal back.
        const vx = nx * cos + nz * sin, vz = -nx * sin + nz * cos;
        const diff = Math.max(0, vx * KEY[0] + ny * KEY[1] + vz * KEY[2]);
        const fill = Math.max(0, vx * FILL[0] + ny * FILL[1] + vz * FILL[2]);
        const facing = Math.max(0, vx * VIEW[0] + ny * VIEW[1] + vz * VIEW[2]);
        const spec = Math.pow(Math.max(0, vx * HALF[0] + ny * HALF[1] + vz * HALF[2]), 14) * (m.gloss * 0.55 + 0.04);
        const near = scene(active, x + nx * 0.07, y + ny * 0.07, z + nz * 0.07);
        // Crevices and the feet sink into shadow.
        const ao = Math.max(0.35, Math.min(1, 1 - (0.07 - near) * 8)) * Math.min(1, 0.55 + y * 0.75);
        const i = (py * W + px) * 4;
        for (let k = 0; k < 3; k += 1) {
          let col;
          if (m.glow) col = m.rgb[k] * (1.05 + facing * 0.25);
          else col = m.rgb[k] * ((AMBIENT[k] + KEY_RGB[k] * diff) * ao + FILL_RGB[k] * fill) + spec * KEY_RGB[k];
          data[i + k] = Math.pow(Math.max(0, Math.min(1, col)), LIFT) * 255;
        }
        data[i + 3] = 255;
      }
    }
  }

  function bake(parts, yaw) {
    const make = () => {
      const canvas = document.createElement('canvas');
      canvas.width = W;
      canvas.height = H;
      return canvas;
    };
    const raw = make(), rawCtx = raw.getContext('2d');
    const image = rawCtx.createImageData(W, H);
    trace(compile(parts), yaw, image);
    rawCtx.putImageData(image, 0, 0);
    // A near-black outline keeps the figure readable on any floor.
    const out = make(), ctx = out.getContext('2d');
    for (const [ox, oy] of [[-2, 0], [2, 0], [0, -2], [0, 2], [-1.5, -1.5], [1.5, -1.5], [-1.5, 1.5], [1.5, 1.5]]) ctx.drawImage(raw, ox, oy);
    ctx.globalCompositeOperation = 'source-in';
    ctx.fillStyle = '#060403';
    ctx.fillRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'source-over';
    ctx.drawImage(raw, 0, 0);
    return out;
  }

  function describe(key) {
    const kind = key.slice(0, 2), name = key.slice(2);
    if (kind === 'm:') {
      const found = CLASSES[name];
      return found ? {label: found[0], scale: found[1], color: found[2], parts: found[3], alpha: found[4] || 1} : null;
    }
    if (kind === 'h:') {
      const found = ROLES[name] || ROLES[''];
      return {label: found[0], scale: 1.08, color: '#c8a868', parts: () => humanoid(Object.assign({skin}, found[1])), alpha: 1};
    }
    const found = ITEMS[name];
    return found ? {label: name, scale: name === 'boulder' ? 1.05 : 0.95, color: '#c8a868', parts: found, alpha: 1} : null;
  }

  const cache = new Map();
  const listeners = new Set();
  const queue = [];
  let timer = null;

  // facing: 1 looks to the right of the screen, -1 to the left.
  function sprite(key, facing) {
    const side = facing < 0 ? -1 : 1, id = key + (side < 0 ? '<' : '>');
    if (!cache.has(id)) {
      const model = describe(key);
      if (!model) return null;
      const yaw = key.slice(0, 2) === 'm:' && SIDEWAYS.indexOf(key.slice(2)) >= 0 ? SIDE_YAW : YAW;
      cache.set(id, bake(model.parts(), yaw * side));
    }
    return cache.get(id);
  }

  function work() {
    timer = null;
    const next = queue.shift();
    try {
      if (next) sprite(next[0], next[1]);
    } catch (error) {
      // One model that fails to bake must not stop the rest of the queue.
      console.error('NetHack figurine failed: ' + next[0]);
    }
    if (queue.length) timer = window.setTimeout(work, 0);
    else listeners.forEach((done) => done());
  }

  // Cached sprite or null; a missing one is baked between frames.
  function peek(key, facing) {
    const side = facing < 0 ? -1 : 1;
    const found = cache.get(key + (side < 0 ? '<' : '>'));
    if (found) return found;
    if (describe(key) && !queue.some((q) => q[0] === key && q[1] === side)) {
      queue.push([key, side]);
      if (timer === null) timer = window.setTimeout(work, 0);
    }
    return null;
  }

  function roleOf(statusLines) {
    const match = /\bthe ([A-Z][A-Za-z -]*?)\s+St:/.exec((statusLines || []).join('\n'));
    if (!match) return '';
    return Object.keys(TITLES).find((role) => TITLES[role].split(',').includes(match[1])) || '';
  }

  window.DocichFigures = {
    width: W, height: H, unit: UNIT, originX: OX, originY: OY,
    classes: Object.keys(CLASSES), roles: Object.keys(ROLES), items: Object.keys(ITEMS),
    describe, sprite, peek, roleOf,
    onReady(done) { listeners.add(done); },
  };
})();"""
