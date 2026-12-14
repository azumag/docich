"""Tilted top-down 3D board for the NetHack spectator (viewer only).

The board is drawn on a Canvas2D surface with a tiny built-in perspective
projection: no WebGL, no external library and no external asset, because the
broadcast browser runs with ``--disable-gpu`` and a ``default-src 'none'``
CSP next to the stream encoder.  It redraws only when the frame content (or
the window size) changes; there is no continuous animation loop.

Monsters, the player and items are the figurines of ``nethack_figures3d``.
All artwork is made of simple primitives drawn for Docich; no NetHack tile art
is copied.  The glyph interpretation below is presentation-only and must never
be reused as AI semantic observation.

The look aims at a dark 1990s western dungeon crawler, made from scratch:
worn flagstones, earthen corridors and coursed stone walls, a warm torch light
around the player that falls off into deep shade, and iron and bronze panels.
The player is marked by its pool of light and a gilded ``@`` plate instead of
a bright ring.  By default the scene is drawn at half resolution with an
ordered dither and enlarged without smoothing (``{pixel: false}`` turns this
off; the whole-level overview is always smooth); class letters and the
minimap are drawn afterwards at full resolution so that they stay readable.
"""
from __future__ import annotations

from .nethack_figures3d import FIGURES3D_JS

# The 3D page dresses the shared message/status/menu boxes as dark iron and
# bronze panels.  These rules come after the base CSS, so they win only on the
# 3D page; the 2D page never includes them.
BOARD3D_CSS = (
    ".board3d { position:absolute; inset:0; width:100%; height:100%; display:block; background:#050403; }"
    ".shell { background:#050403; }"
    ".message,.status,.notice { color:#e3d4b0; background:linear-gradient(180deg,#1b150f 0%,#0e0b08 100%);"
    " border:1px solid #5c4630; border-radius:2px;"
    " box-shadow:inset 0 0 0 1px #000,inset 0 1px 0 rgba(214,170,110,.16),0 3px 10px rgba(0,0,0,.8); }"
    ".status { color:#d2c099; }"
    ".tty,.menu { color:#e3d4b0; background:linear-gradient(180deg,#17120d 0%,#0b0907 100%);"
    " border:1px solid #5c4630; border-radius:3px; box-shadow:inset 0 0 0 1px #000,0 4px 14px rgba(0,0,0,.8); }"
    ".menu-title { color:#ead9b2; border-bottom-color:#3d3022; }"
    ".menu-row.header { color:#c9a25e; }"
    ".menu-row.item { color:#e3d4b0; }"
    ".menu-row.text { color:#bfae8a; }"
    ".menu-letter { background:#2a2016; color:#f2c96a; }"
)

_BOARD_JS = r"""(() => {
  'use strict';
  const PITCH = 56 * Math.PI / 180;
  const COS = Math.cos(PITCH), SIN = Math.sin(PITCH);
  const WALL_H = 0.5;
  // Board tiles per model unit of a figurine.
  const FIG = 1.18;
  const MIN_W = 18, MAX_W = 26, MIN_H = 8, MAX_H = 13;
  const ITEMS = ')[(="/%!?$*';
  const MONSTER = /^[A-Za-z&;:']$/;

  // Colour lit by the torch: bright light also turns warmer (less blue).
  function rgb(hex, light) {
    const n = parseInt(hex.slice(1), 16), warm = clamp((light - 0.6) * 0.5, 0, 0.22);
    const c = (shift, k) => Math.round(Math.min(255, ((n >> shift) & 255) * light * k));
    return 'rgb(' + c(16, 1) + ',' + c(8, 1 - warm * 0.4) + ',' + c(0, 1 - warm) + ')';
  }

  // Stable per-tile variation (never random: the board redraws while gliding).
  function hash(x, y) {
    let h = Math.imul(x + 101, 73856093) ^ Math.imul(y + 37, 19349663);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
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

  // Ordered dither: a 4x4 Bayer matrix centred on zero, in colour steps.
  const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map((v) => (v + 0.5) / 16 - 0.5);
  const STEP = 24;

  function dither(target, w, h) {
    const image = target.getImageData(0, 0, w, h), d = image.data;
    for (let y = 0; y < h; y += 1) {
      const row = (y & 3) * 4;
      for (let x = 0, i = y * w * 4; x < w; x += 1, i += 4) {
        // Near black stays flat, so the void does not turn into a grey grid.
        if (d[i] + d[i + 1] + d[i + 2] < 40) continue;
        const t = BAYER[row + (x & 3)] * STEP;
        d[i] = Math.round((d[i] + t) / STEP) * STEP;
        d[i + 1] = Math.round((d[i + 1] + t) / STEP) * STEP;
        d[i + 2] = Math.round((d[i + 2] + t) / STEP) * STEP;
      }
    }
    target.putImageData(image, 0, 0);
  }

  window.DocichBoard3D = function (canvas, options) {
    const overview = Boolean(options && options.overview);
    // Dot look: the scene is drawn at half resolution with an ordered dither
    // and enlarged without smoothing; letters and the map stay sharp. The
    // whole-level overview is too small for it and stays smooth.
    const pixel = !overview && !(options && options.pixel === false);
    const screen = canvas.getContext('2d');
    const low = pixel ? document.createElement('canvas') : null;
    let ctx = screen;
    const figures = window.DocichFigures;
    let grid = null, view = null, timer = null;
    let role = '', heroFacing = 1, lastPlayerX = null;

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
      screen.setTransform(dpr, 0, 0, dpr, 0, 0);
      const lw = Math.ceil(width / 2), lh = Math.ceil(height / 2);
      if (pixel) {
        if (low.width !== lw || low.height !== lh) {
          low.width = lw;
          low.height = lh;
        }
        ctx = low.getContext('2d', {willReadFrequently: true});
        ctx.setTransform(0.5, 0, 0, 0.5, 0, 0);
      } else {
        ctx = screen;
      }
      ctx.fillStyle = '#050403';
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
      // Torch light: bright and warm next to the player, deep shade further
      // away, but never black so that remembered rooms stay readable.
      const light = (x, y) => {
        if (!player) return 0.8;
        const d = Math.hypot(x - player.x, (y - player.y) * 1.2);
        return overview ? clamp(1.15 - d * 0.03, 0.5, 1.15) : clamp(1.3 - d * 0.075, 0.34, 1.3);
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
      function lines(segments, color, width) {
        ctx.strokeStyle = color;
        ctx.lineWidth = width || 1;
        ctx.beginPath();
        for (const [a, b] of segments) {
          ctx.moveTo(a[0], a[1]);
          ctx.lineTo(b[0], b[1]);
        }
        ctx.stroke();
      }
      // A stone block: dark sides, coursed masonry on the face towards the
      // camera and a lighter worn top edge so walls stand out from the floor.
      function block(x0, y0, x1, y1, z0, z1, color, l, bricks) {
        if (cam.x < x0) {
          poly([p(x0, y0, z1), p(x0, y1, z1), p(x0, y1, z0), p(x0, y0, z0)], rgb(color, l * 0.42));
        }
        if (cam.x > x1) {
          poly([p(x1, y0, z1), p(x1, y1, z1), p(x1, y1, z0), p(x1, y0, z0)], rgb(color, l * 0.42));
        }
        poly([p(x0, y1, z1), p(x1, y1, z1), p(x1, y1, z0), p(x0, y1, z0)], rgb(color, l * 0.6));
        if (bricks) {
          const a = z0 + (z1 - z0) / 3, b = z0 + (z1 - z0) * 2 / 3, shift = hash(x0, y0) * 0.3;
          const seg = (ax, az, bx, bz) => [p(ax, y1, az), p(bx, y1, bz)];
          lines([seg(x0, a, x1, a), seg(x0, b, x1, b),
            seg(x0 + 0.2 + shift, z0, x0 + 0.2 + shift, a), seg(x0 + 0.7 + shift, z0, x0 + 0.7 + shift, a),
            seg(x0 + 0.45 + shift, a, x0 + 0.45 + shift, b), seg(x0 + 0.1 + shift, b, x0 + 0.1 + shift, z1),
            seg(x0 + 0.6 + shift, b, x0 + 0.6 + shift, z1)], rgb('#120d09', l), 1);
        }
        const r = hash(x0, y0);
        quad(x0, y0, x1, y1, z1, rgb(color, l * (0.84 + r * 0.22)), rgb('#16110c', l));
        if (bricks) {
          const k = 0.3 + r * 0.4;
          lines([[p(x0 + k, y0, z1), p(x0 + k, y1, z1)]], rgb('#2a2219', l), 1);
        }
        lines([[p(x0, y1, z1), p(x1, y1, z1)]], rgb(color, l * 1.5), 1);
      }

      const types = grid.types, cols = grid.cols;
      const x0 = Math.max(0, Math.floor(v.x - v.w / 2) - 4), x1 = Math.min(cols, Math.ceil(v.x + v.w / 2) + 4);
      const y0 = Math.max(0, Math.floor(v.y - v.h / 2) - 3), y1 = Math.min(grid.rows, Math.ceil(v.y + v.h / 2) + 3);

      // Standing figures face the camera; u is the on-screen size of one tile.
      function standing(x, y) {
        const base = p(x + 0.5, y + 0.56, 0);
        return {bx: base[0], by: base[1], u: focal / depthOf(y + 0.56, 0)};
      }

      // Pass 1: the ground. Flat quads never hide anything.
      for (let y = y0; y < y1; y += 1) {
        for (let x = x0; x < x1; x += 1) {
          const t = types[y * cols + x];
          if (t === 'void' || t === 'wall') continue;
          const l = light(x, y), r = hash(x, y);
          if (t.startsWith('door') || t.startsWith('opendoor')) {
            quad(x, y, x + 1, y + 1, 0, rgb('#2b2119', l));
          } else if (grid.ground(x, y) === 'corridor') {
            // Packed earth and rubble.
            quad(x, y, x + 1, y + 1, 0, rgb('#2c2620', l * (0.9 + r * 0.2)));
            const q = hash(y, x);
            quad(x + 0.1 + r * 0.5, y + 0.1 + q * 0.4, x + 0.3 + r * 0.5, y + 0.26 + q * 0.4, 0, rgb('#463d33', l));
            quad(x + 0.7 - q * 0.6, y + 0.82 - r * 0.5, x + 0.82 - q * 0.6, y + 0.94 - r * 0.5, 0, rgb('#151210', l));
          } else {
            // Worn flagstones: uneven shades, dark mortar, a crack now and then.
            quad(x, y, x + 1, y + 1, 0, rgb('#4f4336', l * (0.86 + r * 0.24)), rgb('#1a1510', l));
            const j = (y & 1) ? 0.5 : 0.3 + r * 0.2;
            lines([[p(x + j, y, 0), p(x + j, y + 1, 0)]], rgb('#211b15', l), 1);
            if (r > 0.72) lines([[p(x + 0.15, y + 0.3 + r * 0.3, 0), p(x + 0.45, y + 0.55, 0)]], rgb('#2a221a', l), 1);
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

      // Deep shade on the ground towards the screen edges. Walls are shaded by
      // light() alone and figures not at all, so distant monsters stay clear.
      const hero0 = player ? standing(player.x, player.y) : null;
      const cx = hero0 ? hero0.bx : width / 2, cy = hero0 ? hero0.by : height / 2;
      const shade = ctx.createRadialGradient(cx, cy, Math.min(width, height) * 0.2, cx, cy, Math.hypot(width, height) * 0.6);
      shade.addColorStop(0, 'rgba(3,2,1,0)');
      shade.addColorStop(1, overview ? 'rgba(3,2,1,.3)' : 'rgba(3,2,1,.55)');
      ctx.fillStyle = shade;
      ctx.fillRect(0, 0, width, height);

      // The torch the player carries: a warm pool of light on the ground. It
      // is the brightest spot of the board, so it also marks the player.
      if (hero0) {
        const r = hero0.u * (overview ? 2.2 : 3.2);
        const glow = ctx.createRadialGradient(hero0.bx, hero0.by, 0, hero0.bx, hero0.by, r);
        glow.addColorStop(0, 'rgba(255,200,140,.75)');
        glow.addColorStop(0.45, 'rgba(255,170,100,.3)');
        glow.addColorStop(1, 'rgba(255,120,40,0)');
        ctx.save();
        // Overlay brightens the lit ground but leaves the black void black.
        ctx.globalCompositeOperation = 'overlay';
        ctx.translate(hero0.bx, hero0.by);
        ctx.scale(1, 0.62);
        ctx.translate(-hero0.bx, -hero0.by);
        ctx.fillStyle = glow;
        ctx.fillRect(hero0.bx - r, hero0.by - r, r * 2, r * 2);
        ctx.restore();
      }

      function letter(ch, cx, cy, size, color) {
        ctx.font = '900 ' + size.toFixed(1) + 'px ui-monospace,Menlo,Consolas,monospace';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.lineJoin = 'round';
        ctx.lineWidth = Math.max(2, size * 0.2);
        ctx.strokeStyle = 'rgba(0,0,0,.88)';
        ctx.strokeText(ch, cx, cy);
        ctx.fillStyle = color || '#eadfc4';
        ctx.fillText(ch, cx, cy);
      }

      // Letters are kept for the sharp pass after the (possibly pixelated) scene.
      const labels = [], signs = [];
      // A figurine with a soft contact shadow; the sprite is baked once per model.
      function figure(key, x, y, facing) {
        const s = standing(x, y), info = figures.describe(key);
        if (!info) return false;
        const r = s.u * 0.38 * info.scale;
        ellipse(s.bx, s.by, r, r * 0.42, 'rgba(0,0,0,.55)');
        const image = figures.peek(key, facing);
        if (image) {
          const k = s.u * FIG * info.scale / figures.unit;
          ctx.globalAlpha = info.alpha;
          ctx.imageSmoothingQuality = 'high';
          ctx.drawImage(image, s.bx - figures.originX * k, s.by - figures.originY * k, figures.width * k, figures.height * k);
          ctx.globalAlpha = 1;
        }
        return true;
      }
      function monster(x, y, ch) {
        const facing = player && x > player.x ? -1 : 1;
        if (!figure('m:' + ch, x, y, facing)) {
          const s = standing(x, y);
          letter(ch, s.bx, s.by - s.u * 0.4, s.u * 0.8);
        }
        labels.push([x, y, ch]);
      }
      function hero(x, y) {
        figure('h:' + role, x, y, heroFacing);
      }
      function item(x, y, ch) {
        const key = 'i:' + (figures.items.indexOf(ch) >= 0 ? ch : '(');
        figure(key, x, y, 1);
      }

      function feature(t, x, y, ch) {
        const l = light(x, y);
        if (t === 'wall') {
          block(x, y, x + 1, y + 1, 0, WALL_H, '#655849', l, true);
        } else if (t === 'door-x' || t === 'door-y') {
          // Planked oak with iron bands.
          const along = t === 'door-x';
          const bx0 = along ? x : x + 0.34, by0 = along ? y + 0.34 : y, bx1 = along ? x + 1 : x + 0.66, by1 = along ? y + 0.66 : y + 1;
          block(bx0, by0, bx1, by1, 0, WALL_H * 0.95, '#4a3221', l, false);
          if (along) {
            const band = (z) => [p(x, by1, z), p(x + 1, by1, z)];
            lines([band(WALL_H * 0.25), band(WALL_H * 0.7)], rgb('#15110e', l), Math.max(1, focal / depthOf(y, 0) * 0.05));
            const knob = p(x + 0.74, by1, WALL_H * 0.45);
            ellipse(knob[0], knob[1], 1.6, 1.6, rgb('#8c8068', l));
          }
        } else if (t === 'opendoor-x') {
          block(x, y + 0.36, x + 0.16, y + 0.64, 0, WALL_H, '#4a3221', l, false);
          block(x + 0.84, y + 0.36, x + 1, y + 0.64, 0, WALL_H, '#4a3221', l, false);
        } else if (t === 'opendoor-y') {
          block(x + 0.36, y, x + 0.64, y + 0.16, 0, WALL_H, '#4a3221', l, false);
          block(x + 0.36, y + 0.84, x + 0.64, y + 1, 0, WALL_H, '#4a3221', l, false);
        } else if (t === 'up') {
          for (let i = 0; i < 4; i += 1) {
            block(x + 0.08, y + 0.7 - i * 0.2, x + 0.92, y + 0.9 - i * 0.2, 0, 0.14 * (i + 1), '#7a6c58', l, false);
          }
          signs.push(['<', p(x + 0.5, y + 0.4, 1.1), focal / depthOf(y, 0) * 0.8]);
        } else if (t === 'down') {
          // Steps sinking into the dark.
          quad(x + 0.06, y + 0.06, x + 0.94, y + 0.94, 0, '#000', rgb('#8a7a62', l));
          for (let i = 0; i < 4; i += 1) {
            quad(x + 0.14, y + 0.74 - i * 0.18, x + 0.86, y + 0.88 - i * 0.18, 0, rgb('#6e6150', l * (0.95 - i * 0.22)));
          }
          signs.push(['>', p(x + 0.5, y + 0.4, 0.9), focal / depthOf(y, 0) * 0.8]);
        } else if (t === 'trap') {
          for (const dx of [0.2, 0.5, 0.8]) {
            poly([p(x + dx - 0.13, y + 0.62, 0), p(x + dx, y + 0.5, 0.45), p(x + dx + 0.13, y + 0.62, 0)],
              rgb('#7a4a2c', l), rgb('#b08a62', l));
          }
        } else if (t === 'altar') {
          block(x + 0.14, y + 0.24, x + 0.86, y + 0.76, 0, 0.4, '#77706a', l, false);
        } else if (t === 'throne') {
          block(x + 0.2, y + 0.1, x + 0.8, y + 0.3, 0, 0.9, '#7a5c24', l, false);
          block(x + 0.2, y + 0.3, x + 0.8, y + 0.75, 0, 0.35, '#5a2a22', l, false);
        } else if (t === 'fountain' || t === 'pool') {
          const s = standing(x, y);
          if (t === 'pool') {
            quad(x, y, x + 1, y + 1, 0, rgb('#0f2430', l), rgb('#2e5262', l));
            return;
          }
          ellipse(s.bx, s.by - s.u * 0.16, s.u * 0.46, s.u * 0.26, rgb('#5f574b', l), rgb('#9a8e78', l));
          ellipse(s.bx, s.by - s.u * 0.2, s.u * 0.33, s.u * 0.17, rgb('#16303c', l), rgb('#4e7282', l));
          ctx.strokeStyle = rgb('#8fb0b8', l);
          ctx.lineWidth = Math.max(1.2, s.u * 0.06);
          ctx.beginPath();
          ctx.moveTo(s.bx, s.by - s.u * 0.2);
          ctx.lineTo(s.bx, s.by - s.u * 0.7);
          ctx.moveTo(s.bx, s.by - s.u * 0.7);
          ctx.quadraticCurveTo(s.bx + s.u * 0.28, s.by - s.u * 0.68, s.bx + s.u * 0.26, s.by - s.u * 0.34);
          ctx.moveTo(s.bx, s.by - s.u * 0.7);
          ctx.quadraticCurveTo(s.bx - s.u * 0.28, s.by - s.u * 0.68, s.bx - s.u * 0.26, s.by - s.u * 0.34);
          ctx.stroke();
        } else if (t === 'boulder') {
          figure('i:boulder', x, y, 1);
        } else if (t === 'monster') {
          monster(x, y, ch);
        } else if (t === 'player') {
          hero(x, y);
        } else if (t === 'item') {
          item(x, y, ch);
        } else if (t === 'other') {
          const s = standing(x, y);
          signs.push([ch, [s.bx, s.by - s.u * 0.4], s.u * 0.8]);
        }
      }

      // Pass 2: everything with height, far rows first. Inside a row the
      // blocks farthest from the camera axis go first, then the figures.
      const order = [];
      for (let x = x0; x < x1; x += 1) order.push(x);
      order.sort((a, b) => Math.abs(b + 0.5 - cam.x) - Math.abs(a + 0.5 - cam.x));
      const upright = new Set(['monster', 'player', 'item', 'boulder', 'other']);
      for (let y = y0; y < y1; y += 1) {
        for (const pass of [false, true]) {
          for (const x of order) {
            const t = types[y * cols + x];
            if (t === 'void' || t === 'floor' || t === 'corridor' || upright.has(t) !== pass) continue;
            feature(t, x, y, grid.at(x, y));
          }
        }
      }

      if (pixel) {
        dither(ctx, lw, lh);
        screen.imageSmoothingEnabled = false;
        screen.drawImage(low, 0, 0, width, height);
        screen.imageSmoothingEnabled = true;
        ctx = screen;
      }

      // Letters are drawn sharp on top: every monster keeps its class letter
      // on a small iron plate, and the player gets a gilded '@'.
      function badge(x, y, ch, color) {
        const s = standing(x, y), size = Math.max(10, s.u * 0.42);
        const bx = s.bx + s.u * 0.36, by = s.by + s.u * 0.02;
        ctx.fillStyle = 'rgba(10,7,5,.86)';
        ctx.fillRect(bx - size * 0.45, by - size * 0.55, size * 0.9, size * 1.1);
        ctx.strokeStyle = 'rgba(120,92,56,.9)';
        ctx.lineWidth = 1;
        ctx.strokeRect(bx - size * 0.45 + 0.5, by - size * 0.55 + 0.5, size * 0.9 - 1, size * 1.1 - 1);
        letter(ch, bx, by, size, color);
      }
      for (const [ch, at, size] of signs) letter(ch, at[0], at[1], size);
      for (const [x, y, ch] of labels) badge(x, y, ch);
      if (player) badge(player.x, player.y, '@', '#f2c96a');

      const box = grid.box;
      const clipped = box.minX < v.x - v.w / 2 || box.maxX > v.x + v.w / 2 ||
        box.minY < v.y - v.h / 2 || box.maxY > v.y + v.h / 2;
      if (clipped) minimap(width, height, v, hero0 !== null && hero0.bx > width / 2);
    }

    // A small parchment-dark map of the whole level in a bronze frame.
    function minimap(width, height, v, onLeft) {
      const cell = Math.max(1.5, Math.min(width * 0.22 / grid.cols, 4));
      const w = cell * grid.cols, h = cell * 1.6 * grid.rows;
      const left = onLeft ? width * 0.015 : width - w - width * 0.015, top = height * 0.12;
      ctx.fillStyle = 'rgba(12,9,6,.88)';
      ctx.fillRect(left - 5, top - 5, w + 10, h + 10);
      ctx.strokeStyle = '#5c4630';
      ctx.lineWidth = 1;
      ctx.strokeRect(left - 4.5, top - 4.5, w + 9, h + 9);
      const colors = {wall: '#8a7a62', floor: '#4a3d2f', corridor: '#3a3229', monster: '#c0503a', item: '#b8954a',
        up: '#d8c7a0', down: '#d8c7a0', player: '#ffe2a0'};
      for (let y = 0; y < grid.rows; y += 1) {
        for (let x = 0; x < grid.cols; x += 1) {
          const t = grid.types[y * grid.cols + x];
          if (t === 'void') continue;
          ctx.fillStyle = colors[t] || '#6e4a2e';
          ctx.fillRect(left + x * cell, top + y * cell * 1.6, cell, cell * 1.6);
        }
      }
      if (grid.player) {
        ctx.strokeStyle = '#ffe2a0';
        ctx.lineWidth = 1.5;
        ctx.strokeRect(left + grid.player.x * cell - 3, top + grid.player.y * cell * 1.6 - 3, cell + 6, cell * 1.6 + 6);
      }
      const x0 = clamp(v.x - v.w / 2, 0, grid.cols), x1 = clamp(v.x + v.w / 2, 0, grid.cols);
      const y0 = clamp(v.y - v.h / 2, 0, grid.rows), y1 = clamp(v.y + v.h / 2, 0, grid.rows);
      ctx.strokeStyle = 'rgba(200,160,96,.7)';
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

    figures.onReady(() => {
      if (view) render(view);
    });
    window.addEventListener('resize', () => {
      if (view) render(view);
    });

    return {
      draw(payload) {
        grid = buildGrid(payload);
        if (!grid) {
          screen.clearRect(0, 0, canvas.width, canvas.height);
          return;
        }
        role = figures.roleOf(payload.status_lines) || role;
        if (grid.player) {
          if (lastPlayerX !== null && grid.player.x !== lastPlayerX) heroFacing = grid.player.x > lastPlayerX ? 1 : -1;
          lastPlayerX = grid.player.x;
        }
        glide(view, targetView(view));
      },
    };
  };
})();"""

BOARD3D_JS = FIGURES3D_JS + "\n" + _BOARD_JS
