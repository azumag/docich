"""Tilted top-down 3D board for the NetHack spectator (viewer only).

The board is drawn on a Canvas2D surface with a tiny built-in perspective
projection: no WebGL, no external library and no external asset, because the
broadcast browser runs with ``--disable-gpu`` and a ``default-src 'none'``
CSP next to the stream encoder.  It redraws only when the frame content (or
the window size) changes; there is no continuous animation loop.

All artwork is made of simple primitives drawn for Docich; no NetHack tile art
is copied.  The glyph interpretation below is presentation-only and must never
be reused as AI semantic observation.
"""
from __future__ import annotations

BOARD3D_CSS = (
    ".board3d { position:absolute; inset:0; width:100%; height:100%; display:block; }"
)

BOARD3D_JS = r"""(() => {
  'use strict';
  const PITCH = 56 * Math.PI / 180;
  const COS = Math.cos(PITCH), SIN = Math.sin(PITCH);
  const WALL_H = 0.6;
  const MIN_W = 22, MAX_W = 32, MIN_H = 9, MAX_H = 16;
  const ITEMS = ')[(="/%!?$*';
  const MONSTER = /^[A-Za-z&;:']$/;

  function rgb(hex, light) {
    const n = parseInt(hex.slice(1), 16);
    const c = (shift) => Math.round(Math.min(255, ((n >> shift) & 255) * light));
    return 'rgb(' + c(16) + ',' + c(8) + ',' + c(0) + ')';
  }

  function buildGrid(payload) {
    const cols = Math.max(1, Math.min(Number(payload.cols) || 80, 200));
    const rows = Math.max(1, Math.min(Number(payload.rows) || 21, 100));
    const chars = new Array(cols * rows).fill(' ');
    let player = null;
    let minX = cols, minY = rows, maxX = -1, maxY = -1;
    for (const cell of payload.cells) {
      const x = Number(cell.x), y = Number(cell.y);
      if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 || x >= cols || y >= rows) continue;
      const ch = typeof cell.glyph === 'string' && cell.glyph.length === 1 ? cell.glyph : ' ';
      chars[y * cols + x] = ch;
      if (ch === ' ') continue;
      if (ch === '@') player = {x, y};
      minX = Math.min(minX, x); maxX = Math.max(maxX, x);
      minY = Math.min(minY, y); maxY = Math.max(maxY, y);
    }
    if (maxX < 0) return null;
    const at = (x, y) => (x < 0 || y < 0 || x >= cols || y >= rows) ? ' ' : chars[y * cols + x];
    const isWall = (ch) => ch === '-' || ch === '|';

    // TTY characters are context sensitive: an open door is drawn with the
    // wall character of the other direction, and '+' is a closed door only
    // inside a wall (elsewhere it is a spellbook).
    function typeOf(x, y) {
      const ch = at(x, y);
      if (ch === ' ') return 'void';
      if (ch === '|' && at(x - 1, y) === '-' && at(x + 1, y) === '-') return 'opendoor-x';
      if (ch === '-' && at(x, y - 1) === '|' && at(x, y + 1) === '|') return 'opendoor-y';
      if (isWall(ch)) return 'wall';
      if (ch === '+') {
        if (isWall(at(x - 1, y)) && isWall(at(x + 1, y))) return 'door-x';
        if (isWall(at(x, y - 1)) && isWall(at(x, y + 1))) return 'door-y';
        return 'item';
      }
      if (ch === '.') return 'floor';
      if (ch === '#') return 'corridor';
      if (ch === '@') return 'player';
      if (ch === '<') return 'up';
      if (ch === '>') return 'down';
      if (ch === '^') return 'trap';
      if (ch === '{') return 'fountain';
      if (ch === '}') return 'pool';
      if (ch === '_') return 'altar';
      if (ch === '\\') return 'throne';
      if (ch === '`' || ch === '0') return 'boulder';
      if (ITEMS.indexOf(ch) >= 0) return 'item';
      if (MONSTER.test(ch)) return 'monster';
      return 'other';
    }

    const types = new Array(cols * rows);
    for (let y = 0; y < rows; y += 1) {
      for (let x = 0; x < cols; x += 1) types[y * cols + x] = typeOf(x, y);
    }
    // Ground under an object is a corridor when corridors surround it.
    function ground(x, y) {
      const t = types[y * cols + x];
      if (t === 'corridor' || t === 'floor') return t;
      let corridor = 0, floor = 0;
      for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
        const c = at(x + dx, y + dy);
        if (c === '#') corridor += 1;
        if (c === '.') floor += 1;
      }
      return corridor > floor ? 'corridor' : 'floor';
    }
    return {cols, rows, at, types, ground, player, box: {minX, minY, maxX: maxX + 1, maxY: maxY + 1}};
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  // Frame the explored area; once it no longer fits, follow the player with a
  // dead zone so the camera does not move on every step.
  function axisCenter(previous, low, high, span, player, margin) {
    if (high - low + 2 <= span) return (low + high) / 2;
    const min = low - 1 + span / 2, max = high + 1 - span / 2;
    if (player === null) return clamp(previous === null ? (low + high) / 2 : previous, min, max);
    if (previous !== null && Math.abs(player - previous) <= span / 2 - margin) {
      return clamp(previous, min, max);
    }
    return clamp(player, min, max);
  }

  window.DocichBoard3D = function (canvas, options) {
    const overview = Boolean(options && options.overview);
    const ctx = canvas.getContext('2d');
    let grid = null, view = null, timer = null;

    function targetView(previous) {
      const box = grid.box;
      let w = clamp(box.maxX - box.minX + 2, MIN_W, overview ? grid.cols + 2 : MAX_W);
      let h = clamp(box.maxY - box.minY + 2, MIN_H, overview ? grid.rows + 2 : MAX_H);
      const p = grid.player;
      return {
        w, h,
        x: axisCenter(previous ? previous.x : null, box.minX, box.maxX, w, p ? p.x + 0.5 : null, 6),
        y: axisCenter(previous ? previous.y : null, box.minY, box.maxY, h, p ? p.y + 0.5 : null, 3),
      };
    }

    function render(v) {
      const width = canvas.clientWidth, height = canvas.clientHeight;
      if (!grid || width < 10 || height < 10) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#05070b';
      ctx.fillRect(0, 0, width, height);

      const distance = v.w * 1.15 + 8;
      const cam = {x: v.x, y: v.y + distance * COS, z: distance * SIN};
      let focal = 1, ox = 0, oy = 0;
      const depthOf = (y, z) => -(y - cam.y) * COS - (z - cam.z) * SIN;
      function p(x, y, z) {
        const s = focal / depthOf(y, z);
        const up = -(y - cam.y) * SIN + (z - cam.z) * COS;
        return [ox + (x - cam.x) * s, oy - up * s];
      }
      const area = {left: width * 0.01, right: width * 0.99, top: height * 0.11, bottom: height * 0.9};
      const corners = [];
      for (const x of [v.x - v.w / 2, v.x + v.w / 2]) {
        for (const y of [v.y - v.h / 2, v.y + v.h / 2]) {
          for (const z of [0, WALL_H]) corners.push(p(x, y, z));
        }
      }
      const xs = corners.map((c) => c[0]), ys = corners.map((c) => c[1]);
      const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
      focal = Math.min((area.right - area.left) / (maxX - minX), (area.bottom - area.top) / (maxY - minY));
      ox = (area.left + area.right) / 2 - focal * (minX + maxX) / 2;
      oy = (area.top + area.bottom) / 2 - focal * (minY + maxY) / 2;

      const player = grid.player;
      // Torch light: cells fade with the distance from the player.
      const light = (x, y) => {
        if (!player) return 0.9;
        const d = Math.hypot(x - player.x, (y - player.y) * 1.4);
        return clamp(1.14 - Math.max(0, d - 3) * 0.028, 0.55, 1.14);
      };

      function poly(points, fill, stroke) {
        ctx.beginPath();
        ctx.moveTo(points[0][0], points[0][1]);
        for (let i = 1; i < points.length; i += 1) ctx.lineTo(points[i][0], points[i][1]);
        ctx.closePath();
        ctx.fillStyle = fill;
        ctx.fill();
        if (stroke) {
          ctx.strokeStyle = stroke;
          ctx.lineWidth = 1;
          ctx.stroke();
        }
      }
      function quad(x0, y0, x1, y1, z, fill, stroke) {
        poly([p(x0, y0, z), p(x1, y0, z), p(x1, y1, z), p(x0, y1, z)], fill, stroke);
      }
      function block(x0, y0, x1, y1, z0, z1, color, l, bricks) {
        if (cam.x < x0) {
          poly([p(x0, y0, z1), p(x0, y1, z1), p(x0, y1, z0), p(x0, y0, z0)], rgb(color, l * 0.5));
        }
        if (cam.x > x1) {
          poly([p(x1, y0, z1), p(x1, y1, z1), p(x1, y1, z0), p(x1, y0, z0)], rgb(color, l * 0.5));
        }
        poly([p(x0, y1, z1), p(x1, y1, z1), p(x1, y1, z0), p(x0, y1, z0)], rgb(color, l * 0.68));
        if (bricks) {
          const mid = (z0 + z1) / 2;
          ctx.strokeStyle = rgb(color, l * 0.42);
          ctx.lineWidth = 1;
          ctx.beginPath();
          for (const [ax, az, bx, bz] of [[x0, mid, x1, mid], [(x0 + x1) / 2, mid, (x0 + x1) / 2, z1],
            [x0 + 0.2, z0, x0 + 0.2, mid], [x0 + 0.75, z0, x0 + 0.75, mid]]) {
            const a = p(ax, y1, az), b = p(bx, y1, bz);
            ctx.moveTo(a[0], a[1]);
            ctx.lineTo(b[0], b[1]);
          }
          ctx.stroke();
        }
        quad(x0, y0, x1, y1, z1, rgb(color, l), rgb(color, l * 1.14));
      }

      const types = grid.types, cols = grid.cols;
      const x0 = Math.max(0, Math.floor(v.x - v.w / 2) - 4), x1 = Math.min(cols, Math.ceil(v.x + v.w / 2) + 4);
      const y0 = Math.max(0, Math.floor(v.y - v.h / 2) - 3), y1 = Math.min(grid.rows, Math.ceil(v.y + v.h / 2) + 3);

      // Pass 1: the ground. Flat quads never hide anything.
      for (let y = y0; y < y1; y += 1) {
        for (let x = x0; x < x1; x += 1) {
          const t = types[y * cols + x];
          if (t === 'void' || t === 'wall') continue;
          const l = light(x, y);
          if (t.startsWith('door') || t.startsWith('opendoor')) {
            quad(x, y, x + 1, y + 1, 0, rgb('#4a3a2c', l));
          } else if (grid.ground(x, y) === 'corridor') {
            quad(x, y, x + 1, y + 1, 0, rgb('#4b443d', l), rgb('#2a2622', l));
            quad(x + 0.25, y + 0.3, x + 0.5, y + 0.5, 0, rgb('#5c544b', l));
            quad(x + 0.6, y + 0.62, x + 0.75, y + 0.76, 0, rgb('#5c544b', l));
          } else {
            quad(x, y, x + 1, y + 1, 0, rgb((x + y) % 2 ? '#8a7458' : '#80694f', l), rgb('#5b4a37', l));
          }
        }
      }

      function ellipse(cx, cy, rx, ry, fill, stroke, lineWidth) {
        ctx.beginPath();
        ctx.ellipse(cx, cy, Math.max(rx, 0.1), Math.max(ry, 0.1), 0, 0, Math.PI * 2);
        if (fill) {
          ctx.fillStyle = fill;
          ctx.fill();
        }
        if (stroke) {
          ctx.strokeStyle = stroke;
          ctx.lineWidth = lineWidth || 1;
          ctx.stroke();
        }
      }
      // Standing figures face the camera; u is the on-screen size of one tile.
      function standing(x, y) {
        const base = p(x + 0.5, y + 0.64, 0);
        return {bx: base[0], by: base[1], u: focal / depthOf(y + 0.64, 0)};
      }
      function shadow(s, r) {
        ellipse(s.bx, s.by, s.u * r, s.u * r * 0.42, 'rgba(0,0,0,.45)');
      }
      function letter(ch, cx, cy, size) {
        ctx.font = '900 ' + size.toFixed(1) + 'px ui-monospace,Menlo,Consolas,monospace';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.lineJoin = 'round';
        ctx.lineWidth = Math.max(2, size * 0.18);
        ctx.strokeStyle = 'rgba(0,0,0,.82)';
        ctx.strokeText(ch, cx, cy);
        ctx.fillStyle = '#fff';
        ctx.fillText(ch, cx, cy);
      }

      function monster(x, y, ch) {
        const s = standing(x, y);
        const big = ch >= 'A' && ch <= 'Z' || ch === '&';
        const r = s.u * (big ? 0.54 : 0.45);
        const hue = (ch.charCodeAt(0) * 47) % 360;
        const cy = s.by - r - s.u * 0.12;
        shadow(s, big ? 0.48 : 0.38);
        ellipse(s.bx, s.by - s.u * 0.08, r * 0.7, r * 0.28, 'hsl(' + hue + ',45%,24%)');
        ellipse(s.bx, cy, r, r, 'hsl(' + hue + ',62%,42%)', 'hsl(' + hue + ',85%,74%)', Math.max(1.5, s.u * 0.08));
        letter(ch, s.bx, cy + r * 0.05, r * 1.6);
      }

      function hero(x, y) {
        const s = standing(x, y), u = s.u, cx = s.bx, by = s.by;
        ellipse(cx, by, u * 0.8, u * 0.36, 'rgba(250,204,21,.22)', '#facc15', Math.max(1.5, u * 0.08));
        shadow(s, 0.4);
        poly([[cx - u * 0.42, by - u * 0.05], [cx - u * 0.2, by - u * 0.85], [cx + u * 0.2, by - u * 0.85],
          [cx + u * 0.42, by - u * 0.05]], '#2563eb', '#bfdbfe');
        ellipse(cx, by - u * 1.08, u * 0.27, u * 0.27, '#f1c7a3', '#5b3a22');
        poly([[cx - u * 0.3, by - u * 1.12], [cx - u * 0.22, by - u * 1.38], [cx, by - u * 1.46],
          [cx + u * 0.22, by - u * 1.38], [cx + u * 0.3, by - u * 1.12]], '#cbd5e1', '#475569');
        ctx.strokeStyle = '#f8fafc';
        ctx.lineWidth = Math.max(2, u * 0.11);
        ctx.beginPath();
        ctx.moveTo(cx + u * 0.4, by - u * 0.45);
        ctx.lineTo(cx + u * 0.66, by - u * 1.25);
        ctx.stroke();
        letter('@', cx, by - u * 0.45, u * 0.6);
      }

      function item(x, y, ch) {
        const s = standing(x, y), u = s.u * 1.25, cx = s.bx, by = s.by;
        shadow(s, 0.3);
        ctx.lineCap = 'round';
        const line = (points, color, w) => {
          ctx.strokeStyle = color;
          ctx.lineWidth = Math.max(1.5, u * w);
          ctx.beginPath();
          ctx.moveTo(cx + points[0][0] * u, by + points[0][1] * u);
          for (let i = 1; i < points.length; i += 1) ctx.lineTo(cx + points[i][0] * u, by + points[i][1] * u);
          ctx.stroke();
        };
        const shape = (points, fill, stroke) => poly(points.map((q) => [cx + q[0] * u, by + q[1] * u]), fill, stroke);
        if (ch === '$') {
          for (const [dx, dy] of [[-0.18, -0.08], [0.18, -0.1], [0, -0.2], [0.02, -0.34]]) {
            ellipse(cx + dx * u, by + dy * u, u * 0.17, u * 0.12, '#facc15', '#854d0e');
          }
        } else if (ch === '!') {
          ellipse(cx, by - u * 0.24, u * 0.23, u * 0.23, '#c026d3', '#f5d0fe');
          shape([[-0.08, -0.4], [-0.08, -0.62], [0.08, -0.62], [0.08, -0.4]], '#e9d5ff');
          shape([[-0.11, -0.62], [-0.11, -0.72], [0.11, -0.72], [0.11, -0.62]], '#92400e');
        } else if (ch === '?' || ch === '+') {
          const paper = ch === '?';
          shape([[-0.24, -0.08], [-0.2, -0.62], [0.24, -0.62], [0.2, -0.08]],
            paper ? '#fef3c7' : '#7c2d12', paper ? '#b45309' : '#fdba74');
          for (const dy of [-0.48, -0.36, -0.24]) line([[-0.12, dy], [0.12, dy]], paper ? '#92400e' : '#fdba74', 0.04);
        } else if (ch === ')') {
          line([[-0.2, -0.05], [0.24, -0.8]], '#e2e8f0', 0.11);
          line([[-0.22, -0.34], [0.08, -0.16]], '#a16207', 0.09);
        } else if (ch === '[') {
          shape([[-0.27, -0.66], [0.27, -0.66], [0.24, -0.3], [0, -0.05], [-0.24, -0.3]], '#64748b', '#e2e8f0');
          line([[0, -0.58], [0, -0.16]], '#e2e8f0', 0.05);
        } else if (ch === '%') {
          ellipse(cx, by - u * 0.26, u * 0.26, u * 0.24, '#dc2626', '#fca5a5');
          line([[0, -0.48], [0.14, -0.68]], '#4ade80', 0.07);
        } else if (ch === '=') {
          ellipse(cx, by - u * 0.26, u * 0.2, u * 0.22, null, '#fbbf24', Math.max(2, u * 0.09));
          ellipse(cx, by - u * 0.52, u * 0.09, u * 0.09, '#22d3ee', '#cffafe');
        } else if (ch === '"') {
          line([[-0.22, -0.7], [0, -0.3], [0.22, -0.7]], '#fbbf24', 0.06);
          shape([[0, -0.38], [0.15, -0.22], [0, -0.04], [-0.15, -0.22]], '#fb7185', '#fecdd3');
        } else if (ch === '/') {
          line([[-0.2, -0.06], [0.16, -0.62]], '#d97706', 0.1);
          line([[0.18, -0.84], [0.18, -0.6]], '#c4b5fd', 0.05);
          line([[0.06, -0.72], [0.3, -0.72]], '#c4b5fd', 0.05);
        } else if (ch === '*') {
          shape([[-0.26, -0.36], [-0.12, -0.56], [0.12, -0.56], [0.26, -0.36], [0, -0.04]], '#22d3ee', '#cffafe');
        } else {
          shape([[-0.27, -0.06], [-0.27, -0.44], [0.27, -0.44], [0.27, -0.06]], '#a8a29e', '#f5f5f4');
          line([[-0.27, -0.28], [0.27, -0.28]], '#57534e', 0.06);
          line([[-0.1, -0.44], [-0.1, -0.56], [0.1, -0.56], [0.1, -0.44]], '#d6d3d1', 0.06);
        }
      }

      function feature(t, x, y, ch) {
        const l = light(x, y);
        if (t === 'wall') {
          block(x, y, x + 1, y + 1, 0, WALL_H, '#8d94ab', l, true);
        } else if (t === 'door-x') {
          block(x, y + 0.34, x + 1, y + 0.66, 0, WALL_H * 0.95, '#b7793f', l, false);
          const knob = p(x + 0.74, y + 0.66, WALL_H * 0.45);
          ellipse(knob[0], knob[1], 2, 2, '#fde68a');
        } else if (t === 'door-y') {
          block(x + 0.34, y, x + 0.66, y + 1, 0, WALL_H * 0.95, '#b7793f', l, false);
        } else if (t === 'opendoor-x') {
          block(x, y + 0.36, x + 0.16, y + 0.64, 0, WALL_H, '#b7793f', l, false);
          block(x + 0.84, y + 0.36, x + 1, y + 0.64, 0, WALL_H, '#b7793f', l, false);
        } else if (t === 'opendoor-y') {
          block(x + 0.36, y, x + 0.64, y + 0.16, 0, WALL_H, '#b7793f', l, false);
          block(x + 0.36, y + 0.84, x + 0.64, y + 1, 0, WALL_H, '#b7793f', l, false);
        } else if (t === 'up') {
          for (let i = 0; i < 4; i += 1) {
            block(x + 0.08, y + 0.7 - i * 0.2, x + 0.92, y + 0.9 - i * 0.2, 0, 0.14 * (i + 1), '#93c5fd', l, false);
          }
          const at = p(x + 0.5, y + 0.4, 1.1);
          letter('<', at[0], at[1], focal / depthOf(y, 0) * 0.8);
        } else if (t === 'down') {
          quad(x + 0.06, y + 0.06, x + 0.94, y + 0.94, 0, '#000', '#67e8f9');
          for (let i = 0; i < 4; i += 1) {
            quad(x + 0.14, y + 0.74 - i * 0.18, x + 0.86, y + 0.88 - i * 0.18, 0, rgb('#67e8f9', 0.85 - i * 0.2));
          }
          const at = p(x + 0.5, y + 0.4, 0.9);
          letter('>', at[0], at[1], focal / depthOf(y, 0) * 0.8);
        } else if (t === 'trap') {
          for (const dx of [0.2, 0.5, 0.8]) {
            poly([p(x + dx - 0.13, y + 0.62, 0), p(x + dx, y + 0.5, 0.45), p(x + dx + 0.13, y + 0.62, 0)],
              '#c084fc', '#f3e8ff');
          }
        } else if (t === 'altar') {
          block(x + 0.14, y + 0.24, x + 0.86, y + 0.76, 0, 0.4, '#d4d4d8', l, false);
        } else if (t === 'throne') {
          block(x + 0.2, y + 0.1, x + 0.8, y + 0.3, 0, 0.9, '#eab308', l, false);
          block(x + 0.2, y + 0.3, x + 0.8, y + 0.75, 0, 0.35, '#eab308', l, false);
        } else if (t === 'fountain' || t === 'pool') {
          const s = standing(x, y);
          if (t === 'pool') {
            quad(x, y, x + 1, y + 1, 0, rgb('#1d4ed8', l), rgb('#60a5fa', l));
            return;
          }
          ellipse(s.bx, s.by - s.u * 0.16, s.u * 0.46, s.u * 0.26, '#94a3b8', '#e2e8f0');
          ellipse(s.bx, s.by - s.u * 0.2, s.u * 0.33, s.u * 0.17, '#2563eb', '#93c5fd');
          ctx.strokeStyle = '#bae6fd';
          ctx.lineWidth = Math.max(1.5, s.u * 0.08);
          ctx.beginPath();
          ctx.moveTo(s.bx, s.by - s.u * 0.2);
          ctx.lineTo(s.bx, s.by - s.u * 0.72);
          ctx.moveTo(s.bx, s.by - s.u * 0.72);
          ctx.quadraticCurveTo(s.bx + s.u * 0.28, s.by - s.u * 0.7, s.bx + s.u * 0.26, s.by - s.u * 0.34);
          ctx.moveTo(s.bx, s.by - s.u * 0.72);
          ctx.quadraticCurveTo(s.bx - s.u * 0.28, s.by - s.u * 0.7, s.bx - s.u * 0.26, s.by - s.u * 0.34);
          ctx.stroke();
        } else if (t === 'boulder') {
          const s = standing(x, y), r = s.u * 0.48;
          shadow(s, 0.52);
          const g = ctx.createRadialGradient(s.bx - r * 0.35, s.by - r * 1.3, r * 0.1, s.bx, s.by - r * 0.85, r);
          g.addColorStop(0, rgb('#d6d3d1', l));
          g.addColorStop(1, rgb('#57534e', l));
          ellipse(s.bx, s.by - r * 0.85, r, r * 0.92, g, '#292524');
        } else if (t === 'monster') {
          monster(x, y, ch);
        } else if (t === 'player') {
          hero(x, y);
        } else if (t === 'item') {
          item(x, y, ch);
        } else if (t === 'other') {
          const s = standing(x, y);
          letter(ch, s.bx, s.by - s.u * 0.4, s.u * 0.8);
        }
      }

      // Pass 2: everything with height, far rows first. Inside a row the
      // blocks farthest from the camera axis go first, then the figures.
      const order = [];
      for (let x = x0; x < x1; x += 1) order.push(x);
      order.sort((a, b) => Math.abs(b + 0.5 - cam.x) - Math.abs(a + 0.5 - cam.x));
      const figures = new Set(['monster', 'player', 'item', 'boulder', 'other']);
      for (let y = y0; y < y1; y += 1) {
        for (const pass of [false, true]) {
          for (const x of order) {
            const t = types[y * cols + x];
            if (t === 'void' || t === 'floor' || t === 'corridor' || figures.has(t) !== pass) continue;
            feature(t, x, y, grid.at(x, y));
          }
        }
      }

      // The marker is drawn last so a crowd can never hide the player.
      let playerAt = null;
      if (player) {
        const s = standing(player.x, player.y), tip = s.by - s.u * 1.75, half = s.u * 0.28;
        poly([[s.bx - half, tip - half * 1.3], [s.bx + half, tip - half * 1.3], [s.bx, tip]], '#facc15', '#422006');
        playerAt = s.bx;
      }

      const box = grid.box;
      const clipped = box.minX < v.x - v.w / 2 || box.maxX > v.x + v.w / 2 ||
        box.minY < v.y - v.h / 2 || box.maxY > v.y + v.h / 2;
      if (clipped) minimap(width, height, v, playerAt !== null && playerAt > width / 2);
    }

    function minimap(width, height, v, onLeft) {
      const cell = Math.max(1.5, Math.min(width * 0.22 / grid.cols, 4));
      const w = cell * grid.cols, h = cell * 1.6 * grid.rows;
      const left = onLeft ? width * 0.015 : width - w - width * 0.015, top = height * 0.12;
      ctx.fillStyle = 'rgba(8,12,18,.82)';
      ctx.fillRect(left - 5, top - 5, w + 10, h + 10);
      const colors = {wall: '#aab2c5', floor: '#6b5a46', corridor: '#5a524a', monster: '#fb7185', item: '#facc15',
        up: '#67e8f9', down: '#67e8f9', player: '#fff'};
      for (let y = 0; y < grid.rows; y += 1) {
        for (let x = 0; x < grid.cols; x += 1) {
          const t = grid.types[y * grid.cols + x];
          if (t === 'void') continue;
          ctx.fillStyle = colors[t] || '#b7793f';
          ctx.fillRect(left + x * cell, top + y * cell * 1.6, cell, cell * 1.6);
        }
      }
      if (grid.player) {
        ctx.strokeStyle = '#fff';
        ctx.lineWidth = 1.5;
        ctx.strokeRect(left + grid.player.x * cell - 3, top + grid.player.y * cell * 1.6 - 3, cell + 6, cell * 1.6 + 6);
      }
      const x0 = clamp(v.x - v.w / 2, 0, grid.cols), x1 = clamp(v.x + v.w / 2, 0, grid.cols);
      const y0 = clamp(v.y - v.h / 2, 0, grid.rows), y1 = clamp(v.y + v.h / 2, 0, grid.rows);
      ctx.strokeStyle = 'rgba(250,204,21,.8)';
      ctx.lineWidth = 1;
      ctx.strokeRect(left + x0 * cell, top + y0 * cell * 1.6, (x1 - x0) * cell, (y1 - y0) * cell * 1.6);
    }

    // A short glide when the camera moves; idle frames cost nothing.
    function glide(from, to) {
      window.clearTimeout(timer);
      const far = !from || Math.abs(from.x - to.x) + Math.abs(from.y - to.y) > 30;
      const moved = !far && (Math.abs(from.x - to.x) + Math.abs(from.y - to.y) + Math.abs(from.w - to.w)) > 0.01;
      if (!moved) {
        view = to;
        render(view);
        return;
      }
      let step = 0;
      const tick = () => {
        step += 1;
        const k = step / 6, e = k * (2 - k);
        view = {};
        for (const key of ['x', 'y', 'w', 'h']) view[key] = from[key] + (to[key] - from[key]) * e;
        render(view);
        if (step < 6) timer = window.setTimeout(tick, 40);
      };
      tick();
    }

    window.addEventListener('resize', () => {
      if (view) render(view);
    });

    return {
      draw(payload) {
        grid = buildGrid(payload);
        if (!grid) {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          return;
        }
        glide(view, targetView(view));
      },
    };
  };
})();"""
