"""3D figurines for the NetHack board (viewer only).

Each model is a short list of solid primitives (spheres, ellipsoids, tapered
capsules, boxes, rings) that a tiny ray marcher bakes into a lit sprite once
per model and facing.  No WebGL, library or external asset: the artwork is made
for Docich and nothing is copied from NetHack tiles or other projects.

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

  // Primitives. A colour ending in '!' glows, one ending in '*' is glossy.
  // k > 0 melts the part smoothly into the ones before it.
  const S = (c, x, y, z, r, k = 0) => ({t: 0, c, p: [x, y, z, r], k});
  const E = (c, x, y, z, rx, ry, rz, k = 0) => ({t: 1, c, p: [x, y, z, rx, ry, rz], k});
  const C = (c, ax, ay, az, bx, by, bz, r1, r2 = r1, k = 0) => ({t: 2, c, p: [ax, ay, az, bx, by, bz, r1, r2], k});
  const B = (c, x, y, z, hx, hy, hz, round = 0.02, k = 0) => ({t: 3, c, p: [x, y, z, hx, hy, hz, round], k});
  const T = (c, x, y, z, R, r, axis = 'y') => ({t: 4, c, p: [x, y, z, R, r, axis === 'y' ? 1 : 0], k: 0});
  const G = (c, x, y, z, s) => ({t: 5, c, p: [x, y, z, s], k: 0});
  const pair = (make) => [-1, 1].flatMap((side) => [].concat(make(side)));

  function eyes(x, y, z, r, iris = '#171717') {
    return pair((s) => [S('#f8fafc*', s * x, y, z, r), S(iris, s * x, y, z + r * 0.75, r * 0.55)]);
  }
  const glowEyes = (x, y, z, r, color) => pair((s) => S(color + '!', s * x, y, z, r));

  function weapon(kind, x, y) {
    const wood = '#8b5a2b';
    if (kind === 'sword' || kind === 'dagger' || kind === 'katana') {
      const len = kind === 'dagger' ? 0.32 : 0.66;
      const lean = kind === 'katana' ? 0.2 : 0.1;
      return [C('#e5e7eb*', x, y + 0.06, 0.12, x + lean, y + len, 0.12, 0.04, 0.012),
        C('#b7891f*', x - 0.09, y + 0.09, 0.12, x + 0.12, y + 0.05, 0.12, 0.032),
        C('#5b3416', x, y + 0.02, 0.12, x - 0.01, y - 0.08, 0.12, 0.035)];
    }
    if (kind === 'club') return [C(wood, x, y - 0.04, 0.12, x + 0.18, y + 0.5, 0.12, 0.045, 0.13)];
    if (kind === 'mace') return [C(wood, x, y - 0.06, 0.12, x + 0.08, y + 0.38, 0.12, 0.035), S('#9ca3af*', x + 0.1, y + 0.46, 0.12, 0.1)];
    if (kind === 'axe') return [C(wood, x, y - 0.2, 0.12, x + 0.1, y + 0.55, 0.12, 0.035), E('#cbd5e1*', x + 0.2, y + 0.45, 0.12, 0.15, 0.17, 0.035)];
    if (kind === 'pick') return [C(wood, x, y - 0.14, 0.12, x + 0.1, y + 0.48, 0.12, 0.035),
      C('#9ca3af*', x - 0.12, y + 0.36, 0.12, x + 0.1, y + 0.5, 0.12, 0.014, 0.045), C('#9ca3af*', x + 0.1, y + 0.5, 0.12, x + 0.32, y + 0.36, 0.12, 0.045, 0.014)];
    if (kind === 'spear') return [C(wood, x, 0.02, 0.12, x + 0.04, 1.3, 0.12, 0.026), C('#e5e7eb*', x + 0.04, 1.3, 0.12, x + 0.05, 1.52, 0.12, 0.06, 0.004)];
    if (kind === 'trident') return [C('#a16207', x, 0.02, 0.12, x, 1.25, 0.12, 0.028),
      C('#fbbf24*', x - 0.13, 1.22, 0.12, x + 0.13, 1.22, 0.12, 0.028),
      ...[-0.13, 0, 0.13].map((dx) => C('#fbbf24*', x + dx, 1.22, 0.12, x + dx, 1.45, 0.12, 0.028, 0.004))];
    if (kind === 'staff') return [C(wood, x + 0.02, 0.02, 0.12, x + 0.02, 1.3, 0.12, 0.03), S('#7dd3fc!', x + 0.02, 1.38, 0.12, 0.09)];
    if (kind === 'baton') return [C('#1f2937*', x, y - 0.02, 0.12, x + 0.14, y + 0.3, 0.12, 0.035, 0.045)];
    if (kind === 'bow') return [C(wood, x, y - 0.32, 0.1, x + 0.18, y, 0.1, 0.022, 0.034), C(wood, x + 0.18, y, 0.1, x, y + 0.42, 0.1, 0.034, 0.022),
      C('#e5e7eb', x, y - 0.32, 0.1, x, y + 0.42, 0.1, 0.008)];
    return [];
  }

  function headgear(o, hy, hr) {
    const c = o.hatColor || '#64748b';
    switch (o.hat) {
      case 'cone': return [C(c, 0, hy + 0.14, -0.02, -0.04, hy + 0.66, -0.12, hr * 0.86, 0.012), T(c, 0, hy + 0.15, -0.02, hr * 0.9, 0.045)];
      case 'helm': return [E(c + '*', 0, hy + 0.12, -0.03, hr * 1.12, hr * 0.78, hr * 1.1), C(c + '*', 0, hy + 0.16, hr * 0.9, 0, hy - 0.02, hr * 1.04, 0.028)];
      case 'winged': return [E(c + '*', 0, hy + 0.12, -0.03, hr * 1.12, hr * 0.78, hr * 1.1),
        ...pair((s) => [C('#f8fafc', s * hr, hy + 0.14, 0, s * (hr + 0.2), hy + 0.42, -0.06, 0.06, 0.008), C('#f8fafc', s * hr, hy + 0.1, 0, s * (hr + 0.24), hy + 0.22, -0.06, 0.05, 0.008)])];
      case 'kabuto': return [E(c + '*', 0, hy + 0.13, -0.03, hr * 1.14, hr * 0.8, hr * 1.12), E(c, 0, hy + 0.01, -0.12, hr * 1.35, 0.07, hr * 1.15),
        ...pair((s) => C('#fbbf24*', s * 0.04, hy + 0.22, hr * 0.9, s * 0.22, hy + 0.48, hr * 0.7, 0.03, 0.006))];
      case 'plume': return [...headgear({hat: 'helm', hatColor: c}, hy, hr), C('#dc2626', 0, hy + 0.3, -0.02, 0, hy + 0.5, -0.2, 0.06, 0.1, 0.03)];
      case 'cap': return [E(c, 0, hy + 0.18, -0.01, hr * 1.06, 0.11, hr * 1.06), B('#111827*', 0, hy + 0.13, hr * 0.95, 0.12, 0.018, 0.07), S('#fbbf24*', 0, hy + 0.2, hr * 0.98, 0.035)];
      case 'tall': return [C(c, 0, hy + 0.17, -0.02, 0, hy + 0.46, -0.04, hr * 0.74), T(c, 0, hy + 0.17, -0.02, hr * 0.9, 0.035)];
      case 'hood': return [E(c, 0, hy + 0.04, -0.09, hr * 1.2, hr * 1.22, hr * 1.1), C(c, 0, hy + 0.2, -0.1, 0, hy + 0.42, -0.24, 0.12, 0.01, 0.08)];
      case 'straw': return [E(c, 0, hy + 0.16, 0, 0.36, 0.035, 0.34), E(c, 0, hy + 0.2, 0, hr * 0.85, 0.12, hr * 0.85), T('#b91c1c', 0, hy + 0.2, 0, hr * 0.84, 0.022)];
      case 'mitre': return [C(c, 0, hy + 0.14, -0.02, 0, hy + 0.54, -0.04, hr * 0.8, 0.05), C('#fbbf24*', 0, hy + 0.16, hr * 0.75, 0, hy + 0.44, hr * 0.32, 0.025)];
      case 'crown': return [T('#fbbf24*', 0, hy + 0.2, 0, hr * 0.72, 0.04), ...[[-0.13, 0.04], [0, 0.16], [0.13, 0.04]].map((q) => C('#fbbf24*', q[0], hy + 0.21, q[1], q[0] * 1.1, hy + 0.36, q[1], 0.035, 0.006))];
      case 'phrygian': return [E(c, 0, hy + 0.14, -0.03, hr * 1.04, hr * 0.7, hr * 1.04), C(c, 0, hy + 0.26, -0.04, 0.22, hy + 0.3, -0.08, 0.11, 0.05, 0.06)];
      case 'bandage': return [T('#a8a29e', 0, hy + 0.1, 0, hr * 0.96, 0.028), T('#a8a29e', 0, hy - 0.08, 0.02, hr * 0.94, 0.026)];
      default: return [];
    }
  }

  function humanoid(o) {
    const p = [];
    const skin = o.skin, shirt = o.shirt || skin, pants = o.pants || shirt, boots = o.boots || '#3b2a1e';
    const b = o.bulk || 1, hr = o.head || 0.235, hy = 1.02, front = 0.02 + hr * 0.9;
    if (o.robe) {
      p.push(C(o.robe, 0, 0.1, 0, 0, 0.66, 0, 0.3 * b, 0.15));
      if (o.trim) p.push(T(o.trim, 0, 0.09, 0, 0.29 * b, 0.028), C(o.trim, 0, 0.1, 0.27, 0, 0.72, 0.15, 0.028));
    } else {
      p.push(...pair((s) => [C(pants, s * 0.1, 0.42, 0, s * 0.135, 0.1, 0.01, 0.095 * b, 0.075), E(boots, s * 0.145, 0.065, 0.05, 0.1, 0.075, 0.15)]));
    }
    p.push(E(shirt, 0, 0.62, 0, 0.23 * b, 0.24, 0.17 * b, 0.06));
    if (o.belly) p.push(S(o.belly, 0, 0.55, 0.08, 0.2 * b, 0.05));
    if (!o.robe && !o.nobelt) p.push(T('#4a3020', 0, 0.46, 0, 0.18 * b, 0.035), S('#fbbf24*', 0, 0.46, 0.2 * b, 0.035));
    if (o.cape) p.push(E(o.cape, 0, 0.5, -0.2, 0.31 * b, 0.45, 0.075));
    if (o.wings) {
      p.push(...pair((s) => [C(o.wingBone || o.wings, s * 0.16, 0.76, -0.16, s * 0.7, 1.24, -0.26, 0.045, 0.012),
        E(o.wings, s * 0.45, 0.86, -0.22, 0.26, 0.29, 0.03), E(o.wings, s * 0.62, 1.04, -0.24, 0.17, 0.19, 0.025)]));
    }
    if (o.tail) p.push(C(o.tail, 0, 0.42, -0.14, 0.26, 0.2, -0.36, 0.055, 0.03), C(o.tail, 0.26, 0.2, -0.36, 0.46, 0.46, -0.3, 0.03, 0.012), G(o.tail, 0.46, 0.48, -0.3, 0.08));
    const hands = pair((s) => (o.reach
      ? {s, x: s * 0.2, y: 0.7, z: 0.46}
      : {s, x: s * (0.29 * b + 0.07), y: 0.46 - (o.longArms ? 0.2 : 0), z: 0.09}));
    for (const hand of hands) {
      p.push(C(o.sleeve || shirt, hand.s * 0.19 * b, 0.75, 0, hand.x, hand.y, hand.z, 0.082 * b, 0.062), S(o.gloves || skin, hand.x, hand.y, hand.z, 0.075 * b));
    }
    p.push(S(skin, 0, hy, 0.02, hr, 0.02));
    if (o.skull) {
      p.push(...pair((s) => [S('#1c1917', s * 0.085, hy + 0.01, front - 0.025, 0.062), S((o.glow || '#f87171') + '!', s * 0.085, hy + 0.01, front + 0.025, 0.028)]));
      p.push(B('#1c1917', 0, hy - 0.11, front - 0.03, 0.08, 0.012, 0.02, 0.004));
    } else if (o.glow) {
      p.push(...glowEyes(0.085, hy + 0.01, front - 0.005, 0.045, o.glow));
    } else {
      p.push(...eyes(0.088, hy + 0.01, front - 0.015, 0.05, o.iris));
    }
    if (o.snout) p.push(E(o.snoutColor || skin, 0, hy - 0.07, front, 0.11, 0.08, 0.13, 0.05), S('#1f1410', 0, hy - 0.05, front + 0.13, 0.035));
    else if (!o.skull) p.push(S(o.noseColor || skin, 0, hy - 0.055, front + 0.01, o.nose || 0.04, 0.02));
    if (o.ears === 'point') p.push(...pair((s) => C(skin, s * hr * 0.85, hy, 0, s * (hr + 0.21), hy + 0.13, -0.03, 0.065, 0.008)));
    if (o.ears === 'big') p.push(...pair((s) => [E(skin, s * (hr + 0.09), hy + 0.05, -0.03, 0.14, 0.16, 0.04), E('#f472b6', s * (hr + 0.09), hy + 0.05, 0.01, 0.08, 0.1, 0.02)]));
    if (o.ears === 'dog') p.push(...pair((s) => C(skin, s * hr * 0.8, hy + 0.12, 0, s * (hr + 0.1), hy + 0.36, -0.04, 0.075, 0.01)));
    if (o.tusks) p.push(...pair((s) => C('#fefce8*', s * 0.07, hy - 0.13, front - 0.01, s * 0.1, hy - 0.02, front + 0.04, 0.028, 0.006)));
    if (o.fangs) p.push(...pair((s) => C('#fefce8*', s * 0.045, hy - 0.11, front, s * 0.045, hy - 0.2, front + 0.01, 0.022, 0.004)));
    if (o.glasses) p.push(...pair((s) => T('#111827*', s * 0.09, hy + 0.01, front + 0.05, 0.07, 0.014, 'z')), C('#111827', -0.03, hy + 0.01, front + 0.06, 0.03, hy + 0.01, front + 0.06, 0.012));
    if (o.hair) {
      p.push(E(o.hair, 0, hy + 0.09, -0.06, hr * 1.08, hr * 0.92, hr * 1.02));
      if (o.longHair) p.push(...pair((s) => C(o.hair, s * hr * 0.85, hy + 0.06, -0.06, s * hr * 1.1, hy - 0.42, -0.02, 0.085, 0.045, 0.04)));
    }
    if (o.wild) p.push(...[[-0.2, 0.2], [-0.08, 0.3], [0.08, 0.3], [0.2, 0.2]].map((q) => S(o.wild, q[0], hy + q[1] - 0.05, -0.06, 0.09, 0.04)));
    if (o.beard) p.push(E(o.beard, 0, hy - 0.19, hr * 0.66, 0.17 * b, 0.19, 0.11), C(o.beard, -0.1, hy - 0.09, front, 0.1, hy - 0.09, front, 0.035, 0.035, 0.03));
    if (o.horns) p.push(...pair((s) => C(o.horns, s * 0.13, hy + 0.17, 0.02, s * 0.26, hy + 0.44, -0.06, 0.055, 0.006)));
    p.push(...headgear(o, hy, hr));
    if (o.halo) p.push(T('#fde047!', 0, hy + 0.44, -0.02, 0.16, 0.026));
    const right = hands[1];
    if (o.weapon) p.push(...weapon(o.weapon, right.x, right.y));
    if (o.shield) {
      const left = hands[0];
      p.push(E(o.shield + '*', left.x - 0.02, left.y + 0.08, left.z + 0.12, 0.2, 0.22, 0.055), T('#fbbf24*', left.x - 0.02, left.y + 0.08, left.z + 0.16, 0.15, 0.022, 'z'), S('#fbbf24*', left.x - 0.02, left.y + 0.08, left.z + 0.18, 0.055));
    }
    return p;
  }

  function quadruped(o) {
    const fur = o.fur, belly = o.belly || fur, b = o.bulk || 1, by = o.by || 0.46;
    const hy = by + (o.neck === undefined ? 0.28 : o.neck), hz = 0.36, hr = o.head || 0.19;
    const p = [E(fur, 0, by, -0.08, 0.21 * b, 0.21 * b, 0.35), S(fur, 0, by + 0.02, 0.14, 0.21 * b, 0.1), E(belly, 0, by - 0.09, 0, 0.15 * b, 0.13 * b, 0.27, 0.06)];
    p.push(...pair((s) => [-1, 1].flatMap((z) => [
      C(fur, s * 0.13 * b, by - 0.04, z * 0.22 - 0.06, s * 0.16 * b, 0.07, z * 0.24 - 0.04, 0.085 * b, 0.052, 0.04),
      E(o.paw || belly, s * 0.16 * b, 0.05, z * 0.24, 0.072, 0.052, 0.095)])));
    p.push(C(fur, 0, by + 0.04, 0.18, 0, hy - 0.04, hz - 0.04, 0.14 * b, 0.12, 0.08), S(fur, 0, hy, hz, hr, 0.06));
    const snout = o.snout === undefined ? 0.15 : o.snout;
    p.push(C(o.muzzle || belly, 0, hy - 0.05, hz + 0.1, 0, hy - 0.08, hz + 0.1 + snout, 0.1 * (o.muzzleSize || 1), 0.062 * (o.muzzleSize || 1), 0.04));
    p.push(S(o.noseColor || '#1f1410*', 0, hy - 0.055, hz + 0.15 + snout, 0.038));
    p.push(...(o.glow ? glowEyes(0.085, hy + 0.035, hz + hr * 0.86, 0.04, o.glow) : eyes(0.085, hy + 0.035, hz + hr * 0.82, 0.045, o.iris)));
    if (o.ears === 'point') p.push(...pair((s) => C(fur, s * 0.1, hy + 0.12, hz - 0.03, s * 0.17, hy + 0.34, hz - 0.06, 0.075, 0.008)));
    if (o.ears === 'round') p.push(...pair((s) => [S(fur, s * 0.14, hy + 0.17, hz - 0.03, 0.095), S('#f9a8d4', s * 0.14, hy + 0.17, hz + 0.045, 0.05)]));
    if (o.ears === 'floppy') p.push(...pair((s) => E(o.earColor || fur, s * 0.19, hy - 0.01, hz - 0.02, 0.055, 0.15, 0.085)));
    if (o.tail === 'bushy') p.push(C(fur, 0, by + 0.08, -0.4, 0, by + 0.34, -0.6, 0.065, 0.13, 0.04), S(belly, 0, by + 0.37, -0.62, 0.09, 0.05));
    if (o.tail === 'long') p.push(C(fur, 0, by + 0.06, -0.4, 0.04, by + 0.1, -0.66, 0.055, 0.045, 0.04), C(fur, 0.04, by + 0.1, -0.66, 0.2, by + 0.48, -0.58, 0.045, 0.038, 0.02));
    if (o.tail === 'thin') p.push(C('#f9a8a8', 0, by - 0.04, -0.4, 0.22, 0.08, -0.62, 0.036, 0.022), C('#f9a8a8', 0.22, 0.08, -0.62, 0.48, 0.05, -0.4, 0.022, 0.01));
    if (o.mane) p.push(...[0, 1, 2, 3].map((i) => S(o.mane, 0, by + 0.16 + i * (hy - by) * 0.3, 0.12 + i * 0.06, 0.1, 0.03)));
    if (o.horn) p.push(C(o.horn + '*', 0, hy + 0.13, hz + 0.08, 0, hy + 0.55, hz + 0.24, 0.048, 0.004));
    if (o.tusks) p.push(...pair((s) => C('#fefce8*', s * 0.08, hy - 0.1, hz + 0.16, s * 0.18, hy + 0.04, hz + 0.3, 0.035, 0.006)));
    if (o.antennae) p.push(...pair((s) => [C(o.antennae, s * 0.07, hy + 0.14, hz, s * 0.3, hy + 0.46, hz + 0.16, 0.024, 0.018), S(o.antennae, s * 0.3, hy + 0.46, hz + 0.16, 0.05)]));
    if (o.fin) p.push(E(o.fin, 0, by + 0.14, -0.55, 0.03, 0.2, 0.16));
    return p;
  }

  function serpent(o) {
    const c = o.body, under = o.under;
    const p = [T(c, 0, 0.1, -0.04, 0.29, 0.1), T(c, 0, 0.25, -0.05, 0.21, 0.095), T(c, 0, 0.38, -0.06, 0.12, 0.09),
      C(c, -0.04, 0.4, -0.1, 0.02, 0.66, 0.02, 0.1, 0.09, 0.05), C(c, 0.02, 0.66, 0.02, 0, 0.82, 0.16, 0.09, 0.08, 0.04),
      C(under, 0.02, 0.45, 0.02, 0, 0.78, 0.22, 0.05, 0.045, 0.03),
      C(c, 0.29, 0.1, -0.04, 0.46, 0.08, 0.18, 0.08, 0.012, 0.03)];
    if (o.torso) {
      return p.concat([E(o.torso, 0, 0.9, 0.04, 0.17, 0.2, 0.13, 0.05), S(o.torso, 0, 1.22, 0.05, 0.19), ...eyes(0.07, 1.23, 0.21, 0.042, o.eye),
        E(o.hair, 0, 1.3, 0, 0.21, 0.18, 0.2), ...pair((s) => [C(o.hair, s * 0.15, 1.3, 0, s * 0.22, 0.92, 0, 0.07, 0.03), C(o.torso, s * 0.15, 1.0, 0.03, s * 0.33, 0.76, 0.14, 0.055, 0.045)])]);
    }
    return p.concat([E(c, 0, 0.87, 0.24, 0.15, 0.12, 0.18, 0.05), ...eyes(0.085, 0.93, 0.33, 0.045, o.eye),
      C('#ef4444', 0, 0.82, 0.42, 0, 0.74, 0.56, 0.018), ...pair((s) => C('#ef4444', 0, 0.74, 0.56, s * 0.06, 0.73, 0.64, 0.014, 0.004))]);
  }

  function dragon(o) {
    const c = o.body, belly = o.belly, wing = o.wing, horn = '#fef3c7*';
    return [E(c, 0, 0.5, -0.1, 0.26, 0.28, 0.34), E(belly, 0, 0.45, 0.1, 0.17, 0.21, 0.18, 0.04),
      ...pair((s) => [C(c, s * 0.18, 0.42, 0.06, s * 0.24, 0.07, 0.16, 0.11, 0.07, 0.05), E(c, s * 0.24, 0.05, 0.22, 0.09, 0.06, 0.12),
        C(c, s * 0.19, 0.45, -0.26, s * 0.26, 0.07, -0.3, 0.13, 0.07, 0.05), E(c, s * 0.26, 0.05, -0.25, 0.09, 0.06, 0.13),
        C(c, s * 0.14, 0.7, -0.18, s * 0.5, 1.28, -0.34, 0.05, 0.03), C(c, s * 0.5, 1.28, -0.34, s * 0.8, 1.14, -0.3, 0.03, 0.012),
        E(wing, s * 0.34, 0.9, -0.3, 0.2, 0.26, 0.028), E(wing, s * 0.55, 0.98, -0.32, 0.18, 0.25, 0.025), E(wing, s * 0.71, 0.98, -0.3, 0.11, 0.19, 0.022)]),
      C(c, 0, 0.66, 0.1, 0, 0.98, 0.24, 0.14, 0.1, 0.08), S(c, 0, 1.08, 0.28, 0.17, 0.05),
      C(c, 0, 1.07, 0.34, 0, 1.0, 0.56, 0.11, 0.075, 0.04), C(belly, 0, 0.97, 0.34, 0, 0.93, 0.52, 0.06, 0.045, 0.03),
      ...pair((s) => [S('#1f0a0a', s * 0.045, 1.03, 0.63, 0.022), C(horn, s * 0.1, 1.2, 0.22, s * 0.22, 1.46, 0.04, 0.052, 0.006)]),
      ...glowEyes(0.1, 1.14, 0.41, 0.038, '#fde047'),
      ...[0, 1, 2, 3].map((i) => G(wing, 0, 0.82 - i * 0.04, -0.1 - i * 0.12, 0.09)),
      C(c, 0, 0.4, -0.4, 0.18, 0.16, -0.62, 0.11, 0.07, 0.05), C(c, 0.18, 0.16, -0.62, 0.5, 0.2, -0.42, 0.07, 0.03, 0.03), G(wing, 0.54, 0.24, -0.4, 0.1)];
  }

  function insect(o) {
    const c = o.body, leg = o.leg || c;
    const p = [S(c, 0, 0.34, -0.28, o.abdomen || 0.2), S(c, 0, 0.32, 0, 0.14, 0.03), S(c, 0, 0.42, 0.24, 0.17, 0.02)];
    const count = o.legs || 3;
    p.push(...pair((s) => Array.from({length: count}, (_, i) => {
      const z = 0.14 - i * (0.34 / (count - 1));
      const kz = z * 2.2 + 0.05;
      return [C(leg, s * 0.08, 0.3, z, s * 0.34, 0.5, kz, 0.036, 0.03), C(leg, s * 0.34, 0.5, kz, s * 0.48, 0.03, kz * 1.15, 0.03, 0.016)];
    }).flat()));
    p.push(...(o.glow ? glowEyes(0.08, 0.48, 0.38, 0.055, o.glow) : eyes(0.08, 0.48, 0.37, 0.055, '#111111')));
    if (o.antennae) p.push(...pair((s) => [C(leg, s * 0.06, 0.55, 0.3, s * 0.2, 0.82, 0.42, 0.018), S(o.tip || leg, s * 0.2, 0.82, 0.42, 0.035)]));
    if (o.jaws) p.push(...pair((s) => C('#fefce8', s * 0.08, 0.36, 0.38, s * 0.03, 0.3, 0.52, 0.028, 0.006)));
    if (o.mark) p.push(E(o.mark, 0, 0.52, -0.3, 0.07, 0.03, 0.1));
    return p;
  }

  function bird(o) {
    return [E(o.body, 0, 0.55, -0.04, 0.22, 0.24, 0.26), S(o.body, 0, 0.86, 0.14, 0.16, 0.08),
      C(o.beak, 0, 0.86, 0.27, 0, 0.8, 0.46, 0.065, 0.008), ...eyes(0.07, 0.91, 0.25, 0.04, o.eye),
      ...pair((s) => [E(o.wing, s * 0.23, 0.56, -0.08, 0.06, 0.18, 0.24), C('#f59e0b', s * 0.09, 0.36, 0, s * 0.11, 0.05, 0.04, 0.032),
        C('#f59e0b', s * 0.11, 0.05, 0.04, s * 0.11, 0.03, 0.18, 0.026, 0.014)]),
      ...[-0.1, 0, 0.1].map((dx) => C(o.tail, dx * 0.4, 0.52, -0.26, dx * 2, 0.9, -0.52, 0.06, 0.03)),
      ...[0, 1, 2].map((i) => S(o.comb, 0, 1.03 - i * 0.015, 0.2 - i * 0.08, 0.055, 0.02))];
  }

  function beastTorso(o) {
    const horse = quadruped({fur: o.fur, belly: o.fur, ears: 'none', tail: 'long', by: 0.46, neck: 0.05, head: 0.05, snout: 0}).filter((part) => part.p[2] < 0.3);
    return horse.concat([E(o.skin, 0, 0.82, 0.2, 0.16, 0.2, 0.12, 0.05), S(o.skin, 0, 1.14, 0.22, 0.17), E(o.hair, 0, 1.22, 0.18, 0.19, 0.14, 0.18),
      ...eyes(0.065, 1.14, 0.36, 0.038), ...pair((s) => C(o.skin, s * 0.14, 0.92, 0.2, s * 0.3, 0.68, 0.3, 0.05, 0.04)), ...weapon('bow', 0.32, 0.7)]);
  }

  // One entry per monster class: size on the board, accent colour and parts.
  const skinPink = '#e8b48c';
  const CLASSES = {
    a: ['昆虫', 1.0, '#b45309', () => insect({body: '#7c2d12*', leg: '#451a03', antennae: true, jaws: true})],
    b: ['ブロブ', 1.0, '#22c55e', () => [S('#4ade80*', 0, 0.3, 0, 0.32), S('#4ade80*', -0.22, 0.17, 0.08, 0.18, 0.14), S('#4ade80*', 0.24, 0.15, 0.02, 0.17, 0.14), S('#4ade80*', 0.05, 0.56, -0.02, 0.19, 0.16), ...eyes(0.1, 0.44, 0.27, 0.07)], 0.88],
    c: ['コカトリス', 1.05, '#eab308', () => bird({body: '#ca8a04', wing: '#4d7c0f', beak: '#f97316*', tail: '#166534', comb: '#dc2626', eye: '#b91c1c'})],
    d: ['犬', 1.05, '#f59e0b', () => quadruped({fur: '#b7793f', belly: '#f1d7ad', ears: 'floppy', earColor: '#7c4a21', tail: 'bushy', snout: 0.15})],
    e: ['目玉', 1.0, '#38bdf8', () => [S('#f1f5f9*', 0, 0.66, 0, 0.34), S('#0ea5e9*', 0, 0.66, 0.24, 0.16), S('#050505*', 0, 0.66, 0.36, 0.075), ...[[-0.3, 0.98], [0, 1.1], [0.3, 0.98]].map((q) => C('#64748b', q[0] * 0.6, 0.9, -0.08, q[0], q[1], -0.1, 0.035, 0.02)), ...[[-0.3, 1.0], [0, 1.13], [0.3, 1.0]].map((q) => S('#fbbf24!', q[0], q[1], -0.1, 0.05))]],
    f: ['猫', 1.0, '#fb923c', () => quadruped({fur: '#ea8a2f', belly: '#fdf0dc', ears: 'point', tail: 'long', snout: 0.03, muzzleSize: 0.9, head: 0.21, noseColor: '#f472b6', iris: '#166534'})],
    g: ['グレムリン', 0.92, '#a3e635', () => humanoid({skin: '#65a30d', ears: 'big', fangs: true, glow: '#fde047', longArms: true, nobelt: true, boots: '#3f6212'})],
    h: ['ドワーフ類', 0.92, '#f97316', () => humanoid({skin: skinPink, shirt: '#92400e', pants: '#57534e', beard: '#c2410c', hat: 'helm', hatColor: '#9ca3af', bulk: 1.2, weapon: 'pick', nose: 0.06})],
    i: ['インプ', 0.85, '#f43f5e', () => humanoid({skin: '#dc2626', horns: '#451a03', wings: '#7f1d1d', tail: '#991b1b', glow: '#fde047', fangs: true, nobelt: true, boots: '#991b1b'})],
    j: ['ゼリー', 0.95, '#c084fc', () => [E('#a855f7*', 0, 0.22, 0, 0.42, 0.24, 0.36), E('#c084fc*', 0, 0.42, 0, 0.26, 0.22, 0.24, 0.14), ...eyes(0.09, 0.46, 0.23, 0.06), S('#f3e8ff*', -0.17, 0.3, 0.3, 0.035)], 0.85],
    k: ['コボルド', 0.92, '#d97706', () => humanoid({skin: '#a16207', shirt: '#57534e', pants: '#44403c', ears: 'dog', snout: true, snoutColor: '#ca8a04', horns: '#e7e5e4', tail: '#a16207', weapon: 'spear'})],
    l: ['レプラコーン', 0.92, '#4ade80', () => humanoid({skin: skinPink, shirt: '#15803d', pants: '#166534', beard: '#ea580c', hat: 'tall', hatColor: '#15803d', ears: 'point', nose: 0.055})],
    m: ['ミミック', 1.0, '#a16207', () => [B('#8b5a2b', 0, 0.24, 0, 0.36, 0.22, 0.24, 0.04), B('#a16207', 0, 0.72, -0.14, 0.37, 0.09, 0.22, 0.07), B('#2a0f0f', 0, 0.48, 0.02, 0.31, 0.05, 0.2), B('#fbbf24*', 0, 0.3, 0.25, 0.06, 0.08, 0.02), ...[-0.24, -0.08, 0.08, 0.24].flatMap((x) => [C('#fefce8*', x, 0.45, 0.23, x, 0.59, 0.24, 0.04, 0.004), C('#fefce8*', x, 0.66, 0.09, x, 0.53, 0.12, 0.035, 0.004)]), E('#ef4444*', 0.02, 0.45, 0.24, 0.1, 0.035, 0.18), ...eyes(0.15, 0.78, 0.08, 0.07)]],
    n: ['ニンフ', 1.0, '#f9a8d4', () => humanoid({skin: '#f7d3b4', robe: '#34d399', shirt: '#6ee7b7', trim: '#fef08a', hair: '#facc15', longHair: true, iris: '#1d4ed8', bulk: 0.85})],
    o: ['オーク', 1.0, '#84cc16', () => humanoid({skin: '#6b8f3a', shirt: '#57534e', pants: '#3f3f46', ears: 'point', tusks: true, hair: '#1c1917', iris: '#b91c1c', bulk: 1.1, weapon: 'axe'})],
    p: ['ピアサー', 1.0, '#a8a29e', () => [C('#8a827a', 0, 0.06, 0, 0, 0.92, 0, 0.28, 0.008), ...[[-0.24, 0.1], [0.24, -0.06], [0.1, 0.24]].map((q) => C('#78716c', q[0], 0.02, q[1], q[0] * 0.9, 0.34, q[1], 0.11, 0.008, 0.05)), ...glowEyes(0.075, 0.34, 0.2, 0.04, '#f87171')]],
    q: ['四足獣', 1.2, '#94a3b8', () => quadruped({fur: '#78716c', belly: '#a8a29e', ears: 'round', tail: 'long', bulk: 1.35, snout: 0.16, muzzleSize: 1.35, tusks: true, neck: 0.16})],
    r: ['ネズミ', 0.82, '#a8a29e', () => quadruped({fur: '#9a9089', belly: '#e7ddd3', ears: 'round', tail: 'thin', snout: 0.17, muzzleSize: 0.8, by: 0.3, neck: 0.14, head: 0.17, noseColor: '#f472b6', paw: '#f9a8a8'})],
    s: ['クモ', 1.05, '#ef4444', () => insect({body: '#27272a*', leg: '#3f3f46', legs: 4, abdomen: 0.25, glow: '#ef4444', jaws: true, mark: '#dc2626'})],
    t: ['トラッパー', 1.0, '#a78bfa', () => [E('#6d5b7b', 0, 0.12, 0, 0.46, 0.11, 0.4), E('#7c6a8a', 0, 0.22, -0.02, 0.27, 0.19, 0.23, 0.12), ...[0, 1, 2, 3, 4, 5].map((i) => S('#6d5b7b', 0.42 * Math.cos(i * 1.05), 0.07, 0.36 * Math.sin(i * 1.05), 0.1, 0.08)), ...glowEyes(0.1, 0.34, 0.19, 0.05, '#fde047')]],
    u: ['馬', 1.15, '#f8fafc', () => quadruped({fur: '#e7e5e4', belly: '#f5f5f4', ears: 'point', tail: 'bushy', mane: '#c084fc', horn: '#fde68a', by: 0.58, neck: 0.46, snout: 0.17, paw: '#57534e', head: 0.16})],
    v: ['渦', 1.05, '#67e8f9', () => [T('#a5f3fc*', 0.03, 0.14, 0, 0.1, 0.05), T('#67e8f9*', -0.03, 0.34, 0, 0.18, 0.055), T('#a5f3fc*', 0.04, 0.56, 0, 0.26, 0.06), T('#67e8f9*', -0.02, 0.8, 0, 0.35, 0.065), ...glowEyes(0.1, 0.62, 0.22, 0.05, '#ffffff')], 0.82],
    w: ['ワーム', 1.05, '#fb7185', () => [...[[-0.34, 0.14, -0.3, 0.13], [-0.2, 0.16, -0.14, 0.15], [-0.02, 0.2, -0.06, 0.17], [0.1, 0.36, 0, 0.18], [0.08, 0.58, 0.08, 0.19], [0.02, 0.76, 0.18, 0.2]].map((q) => S('#d97786', q[0], q[1], q[2], q[3], 0.05)), S('#450a0a', 0.02, 0.76, 0.32, 0.12), ...[0, 1, 2, 3, 4, 5].map((i) => G('#fefce8*', 0.02 + 0.11 * Math.cos(i * 1.05), 0.76 + 0.11 * Math.sin(i * 1.05), 0.39, 0.05))]],
    x: ['虫', 0.9, '#22d3ee', () => insect({body: '#155e75*', leg: '#67e8f9!', antennae: true, tip: '#fde047!', glow: '#fde047', abdomen: 0.19, mark: '#22d3ee!'})],
    y: ['光', 1.0, '#fde047', () => [S('#fde047!', 0, 0.72, 0, 0.2), ...[[1, 0], [-1, 0], [0, 1], [0, -1], [0.7, 0.7], [-0.7, 0.7], [0.7, -0.7], [-0.7, -0.7]].map((q) => C('#fef9c3!', q[0] * 0.26, 0.72 + q[1] * 0.26, 0, q[0] * 0.44, 0.72 + q[1] * 0.44, 0, 0.035, 0.004)), ...eyes(0.07, 0.74, 0.18, 0.045)]],
    z: ['ズルーティ', 1.1, '#d6d3d1', () => humanoid({skin: '#a8896c', shirt: '#8b6f55', pants: '#8b6f55', boots: '#6f573f', bulk: 1.35, longArms: true, wild: '#6f573f', ears: 'point', fangs: true, nobelt: true, iris: '#b91c1c'})],
    A: ['天使', 1.2, '#fef08a', () => humanoid({skin: '#f7d3b4', robe: '#f8fafc', shirt: '#f8fafc', trim: '#fbbf24', hair: '#fde047', longHair: true, halo: true, wings: '#f8fafc', wingBone: '#e2e8f0', weapon: 'sword'})],
    B: ['コウモリ', 1.0, '#a78bfa', () => [E('#4c3a66', 0, 0.68, 0, 0.18, 0.2, 0.16), S('#4c3a66', 0, 0.93, 0.05, 0.15, 0.05), ...pair((s) => [C('#4c3a66', s * 0.09, 1.02, 0.02, s * 0.18, 1.26, 0, 0.065, 0.006), C('#4c3a66', s * 0.14, 0.76, -0.04, s * 0.48, 1.02, -0.08, 0.04, 0.025), C('#4c3a66', s * 0.48, 1.02, -0.08, s * 0.76, 0.82, -0.08, 0.025, 0.008), E('#6d548f', s * 0.33, 0.76, -0.08, 0.17, 0.17, 0.022), E('#6d548f', s * 0.55, 0.8, -0.09, 0.15, 0.15, 0.02), E('#6d548f', s * 0.69, 0.76, -0.09, 0.08, 0.1, 0.018)]), ...glowEyes(0.06, 0.96, 0.18, 0.033, '#f87171'), ...pair((s) => C('#fefce8', s * 0.035, 0.88, 0.18, s * 0.035, 0.8, 0.19, 0.018, 0.003))]],
    C: ['ケンタウロス', 1.2, '#f59e0b', () => beastTorso({fur: '#92501f', skin: skinPink, hair: '#451a03'})],
    D: ['ドラゴン', 1.45, '#ef4444', () => dragon({body: '#b91c1c*', belly: '#fbbf24', wing: '#f87171'})],
    E: ['エレメンタル', 1.15, '#fb923c', () => [E('#ea580c!', 0, 0.42, 0, 0.26, 0.34, 0.22), C('#f97316!', 0, 0.55, 0, 0.06, 1.2, 0, 0.2, 0.008, 0.08), ...pair((s) => [C('#f97316!', s * 0.14, 0.5, 0, s * 0.42, 0.92, 0, 0.11, 0.008, 0.08), C('#fbbf24!', s * 0.08, 0.3, 0.12, s * 0.22, 0.72, 0.14, 0.09, 0.006)]), S('#fde047!', 0, 0.42, 0.14, 0.15), ...pair((s) => S('#450a0a', s * 0.085, 0.6, 0.23, 0.042))]],
    F: ['キノコ', 1.0, '#4ade80', () => [C('#e7ddc7', 0, 0.06, 0, 0, 0.55, 0, 0.17, 0.12), E('#dc2626*', 0, 0.66, 0, 0.42, 0.24, 0.4), ...[[-0.2, 0.82, 0.16], [0.14, 0.88, 0.08], [0.02, 0.76, 0.34], [0.3, 0.73, 0.18], [-0.34, 0.7, 0.1]].map((q) => S('#fef9c3', q[0], q[1], q[2], 0.062)), ...eyes(0.07, 0.36, 0.14, 0.045), C('#e7ddc7', 0.24, 0.04, 0.16, 0.25, 0.2, 0.16, 0.06, 0.05), E('#f97316*', 0.25, 0.23, 0.16, 0.13, 0.08, 0.13)]],
    G: ['ノーム', 0.86, '#f87171', () => humanoid({skin: skinPink, shirt: '#2563eb', pants: '#57534e', beard: '#e5e7eb', hat: 'cone', hatColor: '#dc2626', bulk: 1.05, nose: 0.07, noseColor: '#f08a7a'})],
    H: ['巨人', 1.4, '#fbbf24', () => humanoid({skin: '#d39a6a', shirt: '#7c6a55', pants: '#57534e', beard: '#57351c', hair: '#57351c', bulk: 1.35, weapon: 'club', head: 0.21})],
    J: ['ジャバウォック', 1.45, '#a855f7', () => dragon({body: '#7e22ce*', belly: '#86efac', wing: '#c084fc'})],
    K: ['警官', 1.0, '#60a5fa', () => humanoid({skin: skinPink, shirt: '#1e40af', pants: '#1e3a8a', boots: '#111827', hat: 'cap', hatColor: '#1e3a8a', beard: '#57351c', weapon: 'baton'})],
    L: ['リッチ', 1.15, '#c084fc', () => humanoid({skin: '#e7e0c9', robe: '#4c1d95', shirt: '#5b21b6', trim: '#fbbf24', skull: true, glow: '#4ade80', hat: 'crown', weapon: 'staff', gloves: '#e7e0c9'})],
    M: ['ミイラ', 1.05, '#e7e5e4', () => [...humanoid({skin: '#d6ccb0', shirt: '#cdc1a2', pants: '#c4b896', boots: '#b5a886', reach: true, glow: '#fde047', hat: 'bandage', nobelt: true}), ...[0.52, 0.66, 0.78].map((y) => T('#8f846a', 0, y, 0, 0.2, 0.022))]],
    N: ['ナーガ', 1.2, '#2dd4bf', () => serpent({body: '#0f766e*', under: '#fde68a', torso: '#f7d3b4', hair: '#1c1917', eye: '#b45309'})],
    O: ['オーガ', 1.3, '#a3a380', () => humanoid({skin: '#a8a068', shirt: '#6b4f33', pants: '#57431f', belly: '#b3ab74', bulk: 1.4, tusks: true, weapon: 'club', head: 0.2, iris: '#7f1d1d', nose: 0.065})],
    P: ['プリン', 1.1, '#a16207', () => [E('#713f12*', 0, 0.2, 0, 0.46, 0.24, 0.4), S('#854d0e*', -0.14, 0.38, 0, 0.22, 0.14), S('#854d0e*', 0.18, 0.34, 0.06, 0.19, 0.14), S('#a16207*', 0.03, 0.52, -0.04, 0.17, 0.14), S('#a16207*', 0.36, 0.14, 0.18, 0.1, 0.1), ...glowEyes(0.11, 0.42, 0.26, 0.05, '#fef08a')]],
    Q: ['量子力学者', 1.05, '#e2e8f0', () => humanoid({skin: skinPink, shirt: '#f1f5f9', pants: '#334155', sleeve: '#f1f5f9', wild: '#d4d4d8', glasses: true, beard: '#d4d4d8', trim: '#94a3b8'})],
    R: ['サビの怪物', 1.1, '#d97706', () => quadruped({fur: '#b45309*', belly: '#d97706', ears: 'none', tail: 'thin', fin: '#92400e', antennae: '#fbbf24*', bulk: 1.15, snout: 0.08, neck: 0.14})],
    S: ['ヘビ', 1.05, '#4ade80', () => serpent({body: '#3f7d20*', under: '#d9f99d', eye: '#b91c1c'})],
    T: ['トロル', 1.3, '#22c55e', () => humanoid({skin: '#3f8f5b', shirt: '#365f46', pants: '#3f3f2e', longArms: true, ears: 'point', fangs: true, wild: '#1c3d28', iris: '#b91c1c', nose: 0.09, bulk: 1.1, nobelt: true})],
    U: ['アンバーハルク', 1.3, '#d97706', () => [...humanoid({skin: '#8a5a2b*', shirt: '#6b4423*', pants: '#57351c*', boots: '#3b2412', bulk: 1.4, longArms: true, glow: '#fbbf24', nobelt: true, head: 0.22}), ...pair((s) => [C('#fde68a*', s * 0.12, 0.92, 0.2, s * 0.2, 0.8, 0.38, 0.045, 0.02), C('#fde68a*', s * 0.2, 0.8, 0.38, s * 0.05, 0.76, 0.46, 0.02, 0.006)])]],
    V: ['吸血鬼', 1.1, '#dc2626', () => humanoid({skin: '#e5e0ea', shirt: '#27272a', pants: '#18181b', cape: '#991b1b', hair: '#18181b', glow: '#ef4444', fangs: true, ears: 'point'})],
    W: ['レイス', 1.1, '#94a3b8', () => [C('#334155', 0, 0.16, -0.1, 0, 0.74, 0, 0.1, 0.24), C('#334155', 0, 0.16, -0.1, -0.2, 0.02, -0.26, 0.09, 0.008, 0.06), E('#334155', 0, 1.0, -0.04, 0.27, 0.28, 0.25, 0.08), E('#05070b', 0, 0.98, 0.11, 0.18, 0.2, 0.14), ...glowEyes(0.075, 1.01, 0.25, 0.042, '#7dd3fc'), ...pair((s) => [C('#334155', s * 0.18, 0.7, 0, s * 0.38, 0.54, 0.24, 0.1, 0.055), S('#cbd5e1', s * 0.4, 0.52, 0.28, 0.05)])], 0.85],
    X: ['ゾーン', 1.15, '#a1a1aa', () => [C('#78716c', 0, 0.2, 0, 0, 0.72, 0, 0.3, 0.2), ...[-0.55, 0, 0.55].flatMap((a) => [S('#f8fafc*', Math.sin(a) * 0.22, 0.74, Math.cos(a) * 0.22, 0.065), S('#111111', Math.sin(a) * 0.27, 0.74, Math.cos(a) * 0.27, 0.036)]), ...pair((s) => [C('#a8a29e', s * 0.24, 0.55, 0, s * 0.52, 0.3, 0.12, 0.08, 0.04), C('#a8a29e', s * 0.18, 0.2, 0, s * 0.3, 0.03, 0.12, 0.09, 0.05)]), B('#1c1917', 0, 0.98, 0.02, 0.12, 0.03, 0.1, 0.02), ...pair((s) => C('#e7e5e4*', s * 0.1, 0.96, 0.08, s * 0.05, 1.1, 0.08, 0.035, 0.004))]],
    Y: ['イエティ', 1.3, '#e2e8f0', () => humanoid({skin: '#94a3b8', shirt: '#f1f5f9', pants: '#f1f5f9', sleeve: '#f1f5f9', boots: '#cbd5e1', bulk: 1.35, longArms: true, wild: '#f1f5f9', hair: '#f1f5f9', fangs: true, nobelt: true})],
    Z: ['ゾンビ', 1.0, '#86efac', () => humanoid({skin: '#7c9a6a', shirt: '#57606f', pants: '#4b3f36', reach: true, hair: '#3f3f2e', glow: '#fef08a', belly: '#7c9a6a'})],
    '&': ['大悪魔', 1.45, '#ef4444', () => humanoid({skin: '#991b1b', shirt: '#7f1d1d', pants: '#450a0a', horns: '#1c1917', wings: '#3b0a0a', tail: '#7f1d1d', glow: '#fde047', fangs: true, bulk: 1.25, weapon: 'trident'})],
    "'": ['ゴーレム', 1.25, '#a8a29e', () => [B('#8a827a', 0, 0.62, 0, 0.25, 0.22, 0.17, 0.05), B('#9a928a', 0, 1.02, 0.03, 0.17, 0.14, 0.15, 0.04), ...pair((s) => [B('#78716c', s * 0.14, 0.2, 0, 0.1, 0.19, 0.11, 0.03), B('#8a827a', s * 0.39, 0.6, 0.02, 0.09, 0.2, 0.1, 0.04), B('#9a928a', s * 0.42, 0.34, 0.06, 0.11, 0.1, 0.11, 0.04), S('#fbbf24!', s * 0.07, 1.04, 0.19, 0.038)]), B('#67e8f9!', 0, 0.66, 0.18, 0.05, 0.07, 0.008, 0.008)]],
    ':': ['トカゲ', 1.05, '#4ade80', () => [E('#4d9a2a*', 0, 0.22, -0.05, 0.17, 0.14, 0.34), E('#4d9a2a*', 0, 0.3, 0.38, 0.14, 0.11, 0.18, 0.08), E('#d9f99d', 0, 0.15, 0, 0.12, 0.08, 0.28, 0.04), ...eyes(0.09, 0.39, 0.45, 0.045, '#b45309'), ...pair((s) => [-1, 1].flatMap((z) => [C('#4d9a2a', s * 0.12, 0.2, z * 0.2 - 0.05, s * 0.38, 0.16, z * 0.24, 0.058, 0.045), E('#3f7d20', s * 0.42, 0.04, z * 0.27 + 0.04, 0.07, 0.04, 0.09)])), C('#4d9a2a*', 0, 0.22, -0.34, 0.2, 0.14, -0.6, 0.09, 0.05, 0.05), C('#4d9a2a*', 0.2, 0.14, -0.6, 0.52, 0.08, -0.42, 0.05, 0.008, 0.02), ...[0, 1, 2, 3].map((i) => G('#166534', 0, 0.38, 0.16 - i * 0.14, 0.07))]],
    ';': ['海の怪物', 1.15, '#38bdf8', () => [T('#7dd3fc*', 0, 0.04, 0, 0.36, 0.045), T('#bae6fd*', 0, 0.03, 0, 0.48, 0.022), C('#0e7490*', -0.16, 0.0, -0.12, -0.08, 0.5, -0.1, 0.17, 0.13, 0.05), C('#0e7490*', -0.08, 0.5, -0.1, 0.04, 0.86, 0.1, 0.13, 0.12, 0.05), E('#0e7490*', 0.05, 0.9, 0.2, 0.17, 0.14, 0.22, 0.05), ...eyes(0.1, 0.97, 0.3, 0.05, '#b91c1c'), ...[0, 1, 2].map((i) => G('#f97316', -0.06 - i * 0.04, 1.02 - i * 0.26, 0 - i * 0.1, 0.1)), ...pair((s) => C('#f97316', s * 0.12, 0.92, 0.14, s * 0.34, 1.02, 0.02, 0.05, 0.006)), E('#0e7490*', 0.3, 0.1, -0.22, 0.1, 0.16, 0.05)]],
    '@': ['人間・エルフ', 1.0, '#93c5fd', () => humanoid({skin: skinPink, shirt: '#0f766e', pants: '#44403c', hair: '#7c4a21', ears: 'point'})],
    I: ['見えない何か', 1.0, '#94a3b8', () => [S('#94a3b8', 0, 0.62, 0, 0.26), ...pair((s) => S('#e2e8f0!', s * 0.08, 0.68, 0.23, 0.035))], 0.4],
  };

  // Player outfits, chosen from the rank title in the status line.
  const ROLES = {
    Arc: ['考古学者', {shirt: '#92400e', pants: '#a8a29e', hat: 'straw', hatColor: '#a16207', weapon: 'pick', hair: '#57351c'}],
    Bar: ['蛮族', {shirt: skinPink, pants: '#57351c', hair: '#1c1917', longHair: true, weapon: 'axe', bulk: 1.2, nobelt: false}],
    Cav: ['原始人', {shirt: '#a16207', pants: '#92400e', wild: '#451a03', hair: '#451a03', beard: '#451a03', weapon: 'club', bulk: 1.15}],
    Hea: ['治療師', {shirt: '#f8fafc', robe: '#f8fafc', trim: '#16a34a', hat: 'cap', hatColor: '#f8fafc', weapon: 'staff', hair: '#78716c'}],
    Kni: ['騎士', {shirt: '#cbd5e1*', pants: '#94a3b8*', boots: '#64748b*', gloves: '#94a3b8*', hat: 'plume', hatColor: '#cbd5e1', weapon: 'sword', shield: '#1d4ed8', cape: '#dc2626', bulk: 1.1}],
    Mon: ['僧兵', {shirt: '#ea580c', robe: '#ea580c', trim: '#7c2d12'}],
    Pri: ['僧侶', {shirt: '#f8fafc', robe: '#e2e8f0', trim: '#fbbf24', hat: 'mitre', hatColor: '#f8fafc', weapon: 'mace', cape: '#7c3aed'}],
    Ran: ['野伏', {shirt: '#166534', pants: '#57534e', hat: 'hood', hatColor: '#14532d', weapon: 'bow', cape: '#14532d', ears: 'point'}],
    Rog: ['盗賊', {shirt: '#27272a', pants: '#18181b', hat: 'hood', hatColor: '#3f3f46', weapon: 'dagger', cape: '#27272a'}],
    Sam: ['侍', {shirt: '#b91c1c*', pants: '#1e293b', boots: '#111827', hat: 'kabuto', hatColor: '#991b1b', weapon: 'katana', hair: '#111827'}],
    Tou: ['観光客', {shirt: '#f43f5e', pants: '#0369a1', boots: '#a16207', hat: 'straw', hatColor: '#fde68a', hair: '#78350f', belly: '#f43f5e', glasses: true}],
    Val: ['ヴァルキリー', {shirt: '#2563eb', pants: '#1e3a8a', hat: 'winged', hatColor: '#cbd5e1', hair: '#facc15', longHair: true, weapon: 'sword', shield: '#b91c1c', cape: '#dc2626', iris: '#1d4ed8'}],
    Wiz: ['魔法使い', {shirt: '#4338ca', robe: '#3730a3', trim: '#fbbf24', hat: 'cone', hatColor: '#3730a3', beard: '#e5e7eb', weapon: 'staff'}],
    '': ['冒険者', {shirt: '#2563eb', pants: '#1e3a8a', hat: 'helm', hatColor: '#cbd5e1', weapon: 'sword', shield: '#1d4ed8', cape: '#dc2626'}],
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

  const ITEMS = {
    '!': () => [S('#d946ef*', 0, 0.24, 0, 0.21), C('#f5d0fe*', 0, 0.4, 0, 0, 0.58, 0, 0.07, 0.065, 0.03), C('#92400e', 0, 0.6, 0, 0, 0.66, 0, 0.078)],
    '?': () => [C('#fef3c7', -0.24, 0.18, 0.06, 0.24, 0.18, 0.06, 0.12), ...pair((s) => [C('#d6b87a', s * 0.24, 0.18, 0.06, s * 0.3, 0.18, 0.06, 0.14), S('#92400e', s * 0.33, 0.18, 0.06, 0.05)]), T('#dc2626', 0, 0.18, 0.06, 0.125, 0.022, 'z')],
    '+': () => [B('#7c2d12', 0, 0.14, 0, 0.26, 0.1, 0.2, 0.02), B('#fef3c7', 0.02, 0.14, 0.015, 0.25, 0.065, 0.2, 0.01), B('#9a3412', 0, 0.25, 0, 0.27, 0.025, 0.21, 0.01), S('#fbbf24*', 0, 0.28, 0, 0.055)],
    ')': () => [C('#e5e7eb*', -0.02, 0.2, 0, 0.18, 0.86, 0, 0.055, 0.012), C('#b7891f*', -0.17, 0.3, 0, 0.14, 0.2, 0, 0.042), C('#5b3416', -0.03, 0.22, 0, -0.1, 0.04, 0, 0.048)],
    '[': () => [E('#94a3b8*', 0, 0.36, 0, 0.23, 0.3, 0.14), ...pair((s) => S('#cbd5e1*', s * 0.23, 0.54, 0, 0.11, 0.03)), T('#fbbf24*', 0, 0.16, 0, 0.17, 0.028), C('#e2e8f0*', 0, 0.26, 0.14, 0, 0.56, 0.12, 0.024)],
    '%': () => [S('#dc2626*', -0.07, 0.24, 0, 0.18), S('#dc2626*', 0.07, 0.24, 0, 0.18, 0.08), C('#78350f', 0, 0.38, 0, 0.04, 0.54, 0, 0.026), E('#4ade80', 0.14, 0.5, 0, 0.11, 0.04, 0.06)],
    '=': () => [T('#fbbf24*', 0, 0.24, 0, 0.19, 0.05, 'z'), G('#22d3ee*', 0, 0.48, 0, 0.13)],
    '"': () => [T('#fbbf24*', 0, 0.42, 0, 0.21, 0.028, 'z'), G('#fb7185*', 0, 0.17, 0, 0.19)],
    '/': () => [C('#a16207', -0.2, 0.08, 0, 0.14, 0.56, 0, 0.055, 0.035), S('#c4b5fd!', 0.17, 0.62, 0, 0.075), ...[[0, 0.16], [0.16, 0], [-0.13, 0.08]].map((q) => S('#ede9fe!', 0.17 + q[0], 0.62 + q[1], 0, 0.028))],
    '*': () => [G('#22d3ee*', -0.02, 0.28, 0, 0.3), G('#a5f3fc*', 0.2, 0.14, 0.12, 0.15), G('#67e8f9*', -0.22, 0.12, 0.1, 0.13)],
    '$': () => [...[[-0.17, 0.05, 0.08], [0.18, 0.05, 0.02], [0, 0.05, -0.14], [0.02, 0.05, 0.18], [-0.05, 0.14, 0], [0.11, 0.14, 0.09], [0.01, 0.23, 0.04]].map((q) => E('#facc15*', q[0], q[1], q[2], 0.14, 0.05, 0.14))],
    '(': () => [B('#8b5a2b', 0, 0.18, 0, 0.26, 0.15, 0.18, 0.03), B('#a16207', 0, 0.37, 0, 0.27, 0.06, 0.19, 0.05), ...pair((s) => B('#9ca3af*', s * 0.16, 0.24, 0, 0.026, 0.2, 0.2, 0.008)), S('#fbbf24*', 0, 0.3, 0.2, 0.045)],
    boulder: () => [S('#a8a29e', 0, 0.42, 0, 0.4), S('#a8a29e', -0.18, 0.3, 0.14, 0.24, 0.08), S('#bdb7b2', 0.14, 0.56, 0.08, 0.24, 0.06), S('#8a827a', 0.22, 0.26, -0.08, 0.24, 0.08)],
  };

  function compile(parts) {
    return parts.map((part) => {
      const flag = part.c.slice(-1);
      const n = parseInt(part.c.slice(1, 7), 16);
      return {t: part.t, p: part.p, k: part.k, glow: flag === '!', gloss: flag === '*' ? 1 : 0.12,
        rgb: [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255]};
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
    let d = 1e9, rgb = [1, 1, 1], gloss = 0.1, glow = false;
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
  const KEY = norm([-0.55, 0.72, 0.45]), FILL = norm([0.85, 0.1, 0.35]), RIM = norm([0.55, 0.45, -0.7]);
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
        const diff = Math.max(0, (vx * KEY[0] + ny * KEY[1] + vz * KEY[2] + 0.22) / 1.22);
        const fill = Math.max(0, vx * FILL[0] + ny * FILL[1] + vz * FILL[2]);
        const facing = Math.max(0, vx * VIEW[0] + ny * VIEW[1] + vz * VIEW[2]);
        const rim = Math.max(0, vx * RIM[0] + ny * RIM[1] + vz * RIM[2]) * Math.pow(1 - facing, 1.4) * 1.5;
        const spec = Math.pow(Math.max(0, vx * HALF[0] + ny * HALF[1] + vz * HALF[2]), 28) * m.gloss * 0.75;
        const near = scene(active, x + nx * 0.07, y + ny * 0.07, z + nz * 0.07);
        const ao = Math.max(0.5, Math.min(1, 1 - (0.07 - near) * 6)) * Math.min(1, 0.72 + y * 0.6);
        const i = (py * W + px) * 4;
        for (let k = 0; k < 3; k += 1) {
          let col;
          if (m.glow) col = m.rgb[k] * (0.92 + facing * 0.22) + facing * facing * 0.12;
          else col = m.rgb[k] * ((0.34 + 0.8 * diff) * ao + 0.16 * fill) + spec + rim * [0.32, 0.4, 0.55][k];
          data[i + k] = Math.max(0, Math.min(255, col * 255));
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
    // A dark outline keeps the figure readable on any floor.
    const out = make(), ctx = out.getContext('2d');
    for (const [ox, oy] of [[-2, 0], [2, 0], [0, -2], [0, 2], [-1.5, -1.5], [1.5, -1.5], [-1.5, 1.5], [1.5, 1.5]]) ctx.drawImage(raw, ox, oy);
    ctx.globalCompositeOperation = 'source-in';
    ctx.fillStyle = '#0a0b10';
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
      return {label: found[0], scale: 1.12, color: '#facc15', parts: () => humanoid(Object.assign({skin: skinPink}, found[1])), alpha: 1};
    }
    const found = ITEMS[name];
    return found ? {label: name, scale: name === 'boulder' ? 1.05 : 0.95, color: '#facc15', parts: found, alpha: 1} : null;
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
    if (next) sprite(next[0], next[1]);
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
