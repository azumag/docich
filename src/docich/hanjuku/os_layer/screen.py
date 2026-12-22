"""Structured, deterministic features of one Hanjuku frame (stdlib only).

The parser reports what is visible: text read from exact 8x8 glyph tiles, the
menu hand cursor, the map cursor, castle roofs and the battle panel. It never
infers a value that is not on screen; missing features are ``None``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import collections
import re

from .font import UNKNOWN, TextLine, attached_mark_cells, dark, joined, light, read_lines, row_masks, white
from .pixels import Frame, band_bits, bit_points, near_bits, union_bits
from ... import hanjuku_reference as _reference
from ...hanjuku_egg_reference import GENERAL_HP

HEADER = re.compile(r'(?:(\d+)わ)?(\d+)ねん(\d+)のつき(\d+)G')
PRICE = re.compile(r'^(\S+?)(\d+)G$')
HAND_COLORS = ((255, 174, 82), (205, 105, 24), (205, 149, 32))


def resume_bijin_gift_panel(screen) -> bool:
    """Recognize the complete native gift menu without guessing a chapter."""
    header = screen.header or {}
    if (screen.kind != 'gift_request' or header.get('chapter') is not None
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or not 1 <= header['month'] <= 12):
        return False
    rows = [''.join(word for x, word in line.spans() if x >= 144)
            for line in screen.lines]
    items = [row for row in rows if PRICE.fullmatch(row) and row != f"{header['gold']}G"]
    return len(items) == 3 and set(items) == {'こうすい100G', 'くるま200G', 'いえ500G'}
# Summoned-monster turn menu: a knight sprite sits left of the selected option
# row, and the stacked HP panel carries an ally (red) / enemy (blue) drop mark.
# Both measurements come from live frames (decision-003/024/029).
KNIGHT_COLORS = ((230, 105, 74), (230, 149, 74), (148, 80, 230), (123, 56, 222),
                 (255, 165, 139), (255, 189, 180), (172, 113, 230), (230, 198, 74),
                 (160, 132, 88), (160, 80, 64), (176, 104, 112))
# せきか (petrified) redraws the same knight cursor in monochrome, so none of
# KNIGHT_COLORS match. It is read only inside the red-status summon box, where
# the area left of the options is the plain blackboard.
BLACKBOARD = (16, 72, 57)
MONO_KNIGHT_BOARD_TOLERANCE = 25
MONO_KNIGHT_ROW_X = 176            # right command column only
MONO_KNIGHT_ROWS = (192, 208)
# x151-174: keeps the board frame and its checkered surround out of the scan.
MONO_KNIGHT_SCAN_LEFT = 25
MONO_KNIGHT_SCAN_RIGHT = 1
MONO_KNIGHT_MAX_CHROMA = 16
MONO_KNIGHT_LIGHT_MIN = 150
MONO_KNIGHT_LIGHT_PIXELS = 12
MONO_KNIGHT_SPRITE_PIXELS = 32
MONO_KNIGHT_LEAD_RATIO = 3
ALLY_MARK = (222, 72, 65)
ENEMY_MARK = (57, 121, 189)
MENU_ROW_Y = 148          # option rows live in the bottom command box band
# Increasing effect order; choose the strongest of the three offered moves.
OKUNOTE_SELF_DAMAGE_CHOICES = frozenset({'ヤケクソ', 'しんだフリ'})
OKUNOTE_CHOICES = ('ヤケクソ', 'おどす', 'よたる', 'あやまる', 'うそなき',
                   'しんだフリ', 'てぶくろ', 'ハダカでぶつかる', 'せっとく',
                   'くすぐってみる', 'せいしゅん', 'いあつする', 'ブンシーンもどき',
                   'リューキシもどき', 'ウェイブもどき', 'ファバードもどき', 'だいじんアタック')


def _near(pixel, color, tolerance=10):
    return (abs(pixel[0] - color[0]) <= tolerance
            and abs(pixel[1] - color[1]) <= tolerance
            and abs(pixel[2] - color[2]) <= tolerance)


def find_hand(frame: Frame, *, option_positions=None):
    """Unique orange hand, optionally aligned with known menu option positions.

    Filter whole components rather than cropping: cutting a large orange sprite
    at a menu boundary must not make it look like a hand.
    """
    def at_option(box):
        return option_positions is None or any(
            0 <= x - box[2] <= 48 and abs(y - (box[1] + 6)) <= 2
            for x, y in option_positions)

    points = set(bit_points(frame, union_bits(*(
        band_bits(frame, (max(195, r - 10), r + 10), (g - 10, g + 10), (b - 10, b + 10))
        for r, g, b in HAND_COLORS))))
    if len(points) < 40:
        return None
    xs, ys = zip(*points)
    # The hand is 18-20 px wide; a wider spread means two orange objects.
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if x1 - x0 <= 26 and y1 - y0 <= 18:
        box = x0, y0, x1, y1
        return box if at_option(box) else None
    # g478: the merchant's orange sprite shares the cursor palette. A
    # global box merges both objects and loses the hand. Keep only a unique
    # connected component of the measured hand size; ambiguity still holds.
    candidates = []
    while points:
        seed = points.pop()
        component, pending = [seed], [seed]
        while pending:
            x, y = pending.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = (x + dx, y + dy)
                    if neighbor in points:
                        points.remove(neighbor)
                        component.append(neighbor)
                        pending.append(neighbor)
        if len(component) < 40:
            continue
        xs, ys = zip(*component)
        box = min(xs), min(ys), max(xs), max(ys)
        if (12 <= box[2] - box[0] <= 26 and 8 <= box[3] - box[1] <= 18
                and at_option(box)):
            candidates.append(box)
    return candidates[0] if len(candidates) == 1 else None


def _target_marker(frame: Frame):
    """The deployment target marker: a 12x12 blue square with a white G."""
    bits = near_bits(frame, (0, 64, 189), 14)
    if not 60 <= bits.count(0x31) <= 140:
        return None
    pts = bit_points(frame, bits)
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    x1, y1 = max(p[0] for p in pts), max(p[1] for p in pts)
    if x1 - x0 > 13 or y1 - y0 > 13:
        return None
    # Box begins two pixels inside the 16x16 cursor cell.
    return x0 - 2, y0 - 2


def _bits(row: int, width: int, x: int, n: int) -> bool:
    """True when pixels x..x+n-1 of a row mask are all lit."""
    return (row >> (width - x - n)) & ((1 << n) - 1) == (1 << n) - 1


def _free_cursor(masks_white, frame: Frame):
    """Top-left of the white bracket map cursor (16x16 cell), or None."""
    width = frame.width
    found = []
    # Row y is the cell's second row: white bars at x+2..4 and x+11..13,
    # repeated on row y+13, with the left vertical bar at x+1 below it.
    for y in range(1, frame.height - 14):
        row = masks_white[y]
        if not row:
            continue
        for x in range(0, width - 16):
            if not (_bits(row, width, x + 2, 3) and _bits(row, width, x + 11, 3)):
                continue
            bottom = masks_white[y + 13]
            if not (_bits(bottom, width, x + 2, 3) and _bits(bottom, width, x + 11, 3)):
                continue
            if not all(_bits(masks_white[y + d], width, x + 1, 1) for d in (1, 2, 3)):
                continue
            # Each corner bar is exactly 3 px with a dark pixel on both sides.
            # Snow (winter maps) is solid white and matched everywhere, so the
            # single real cursor was never unique (g419 09:26: 220 unread frames).
            if any(_bits(line, width, x + k, 1) for line in (row, bottom) for k in (1, 5, 10, 14)):
                continue
            found.append((x, y - 1))
    return found[0] if len(found) == 1 else None


# Chapter 6 draws the enemy castle with a slate roof: (74,88,139) lit, (49,64,90)
# shaded (g1133 2026-11-04 23:40 オケアナ and 23:20 カバルッサ: roofs=0 at the
# target, the cursor wandered and the sortie was cancelled). Neither is the blue
# of chapters 1-5, so a component counts only when it holds both tones.
SLATE_LIT = (74, 88, 139)
SLATE_SHADE = (49, 64, 90)
SLATE_TOLERANCE = 3
SLATE_SHADE_MIN = 8


def _slate_near(p, target, tol):
    return all(abs(a - b) <= tol for a, b in zip(p, target))


# Chapters 10-12 (theme 3) draw the enemy castle in gold with a near-black
# outline. The sprite matcher abstains once a cursor, an army or the screen
# edge hides part of it, so the two gold tones are read as a colour fallback.
# Gold ground and effects exist too: a candidate needs both tones, an outline
# around most of its gold pixels and a castle-sized box.
GOLD_LIT = (248, 180, 56)
GOLD_HI = (248, 236, 80)
GOLD_TOLERANCE = 8
GOLD_OUTLINE = (16, 16, 24)
GOLD_MERGE_GAP = 8         # one castle's towers and walls are separate gold pieces
GOLD_MIN_LIT = 40
GOLD_MIN_HI = 10
GOLD_OUTLINE_SHARE = 50    # percent of gold pixels touching the outline colour
GOLD_BASE_BELOW = 14       # selecting cell's top above the gold's bottom edge, px


def _roof_kind(r, g, b):
    if r <= 50 and 80 <= g <= 120 and 120 <= b <= 160:
        return 'enemy'
    if (_slate_near((r, g, b), SLATE_LIT, SLATE_TOLERANCE)
            or _slate_near((r, g, b), SLATE_SHADE, SLATE_TOLERANCE)):
        return 'enemy_slate'
    if r >= 190 and g <= 70 and 30 <= b <= 85:
        return 'own'
    if (_slate_near((r, g, b), GOLD_LIT, GOLD_TOLERANCE)
            or _slate_near((r, g, b), GOLD_HI, GOLD_TOLERANCE)):
        return 'enemy_gold'
    return None


def castle_roofs(frame: Frame, exclude=None) -> list[dict]:
    """Sprite-verified castles, with colour-roof fallback for unreadable shapes."""
    from .castles import match_castles, merge_roofs

    occlusions = [tuple(exclude)] if exclude else []
    for cursor in (_target_marker(frame), _free_cursor(row_masks(frame, white), frame)):
        if cursor:
            occlusions.append((cursor[0], cursor[1], cursor[0] + 15, cursor[1] + 15))
    return merge_roofs(_colour_roofs(frame, exclude), match_castles(frame, occlusions))


def _colour_roofs(frame: Frame, exclude=None) -> list[dict]:
    """Castle roof components with a bottom-centre anchor, in screen pixels."""
    labels = {}
    for y in range(0, frame.height, 1):
        for x in range(0, frame.width, 1):
            kind = _roof_kind(*frame.pixel(x, y))
            if kind and not (exclude and exclude[0] <= x <= exclude[2] and exclude[1] <= y <= exclude[3]):
                labels[(x, y)] = kind
    seen, out, slate, gold = set(), [], [], []
    for start, kind in labels.items():
        if start in seen:
            continue
        stack, pts = [start], []
        seen.add(start)
        while stack:
            q = stack.pop()
            pts.append(q)
            for dx in range(-3, 4):
                for dy in range(-3, 4):
                    n = (q[0] + dx, q[1] + dy)
                    if labels.get(n) == kind and n not in seen:
                        seen.add(n)
                        stack.append(n)
        if kind == 'enemy_gold':
            gold.append(_gold_piece(frame, pts))
            continue                # judged only after the pieces are joined
        if len(pts) < 25:
            continue
        slate_roof = kind == 'enemy_slate'
        if slate_roof:
            shade = sum(1 for q in pts if _slate_near(frame.pixel(*q), SLATE_SHADE, SLATE_TOLERANCE))
            if shade < SLATE_SHADE_MIN or shade == len(pts):
                continue            # one tone alone is rock or shadow, not a roof
            kind = 'enemy'
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
        if x1 - x0 > 40 or y1 - y0 > 30:
            continue
        if slate_roof:
            slate.append((x0, y0, x1, y1))
            continue
        clipped = x0 <= 1 or y0 <= 1 or x1 >= frame.width - 2 or y1 >= frame.height - 2
        out.append({'kind': kind, 'box': (x0, y0, x1, y1), 'clipped': clipped,
                    # Cursor top-left that selects this castle.
                    'target': ((x0 + x1) // 2, y1 - 8)})
    for x0, y0, x1, y1 in _merge_boxes(slate, SLATE_MERGE_GAP):
        clipped = x0 <= 1 or y0 <= 1 or x1 >= frame.width - 2 or y1 >= frame.height - 2
        # The slate roof is only the top of the sprite: the castle body hangs
        # SLATE_BODY_BELOW px under it, so the selecting cell is that far lower
        # than for a roof that covers the whole castle (live: cursor y = roof
        # bottom + 1 on オケアナ 2026-11-04 23:40).
        out.append({'kind': 'enemy', 'box': (x0, y0, x1, y1), 'clipped': clipped,
                    'target': ((x0 + x1) // 2, y1 + SLATE_BODY_BELOW - 8)})
    for (x0, y0, x1, y1), lit, hi, outline, total in _merge_gold(gold, GOLD_MERGE_GAP):
        width, height = x1 - x0 + 1, y1 - y0 + 1
        if not (lit >= GOLD_MIN_LIT and hi >= GOLD_MIN_HI
                and outline * 100 >= total * GOLD_OUTLINE_SHARE
                and 20 <= width <= 48 and 20 <= height <= 56):
            continue
        clipped = x0 <= 1 or y0 <= 1 or x1 >= frame.width - 2 or y1 >= frame.height - 2
        # The wide (Lv5) castle's gold starts 8 px further left than the others.
        out.append({'kind': 'enemy', 'box': (x0, y0, x1, y1), 'clipped': clipped,
                    'palette': 'gold',
                    'target': (x0 + (23 if width >= 43 else 15), y1 - GOLD_BASE_BELOW)})
    return out


def _gold_piece(frame: Frame, pts):
    """(box, lit, hi, outline, total) of one connected gold component."""
    lit = hi = outline = 0
    for x, y in pts:
        pixel = frame.pixel(x, y)
        lit += _slate_near(pixel, GOLD_LIT, GOLD_TOLERANCE)
        hi += _slate_near(pixel, GOLD_HI, GOLD_TOLERANCE)
        outline += any(
            0 <= nx < frame.width and 0 <= ny < frame.height
            and _slate_near(frame.pixel(nx, ny), GOLD_OUTLINE, GOLD_TOLERANCE)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys)), lit, hi, outline, len(pts)


def _merge_gold(pieces, gap):
    """Join gold pieces within ``gap`` px, adding up their pixel counts."""
    pieces = list(pieces)
    merged = True
    while merged:
        merged = False
        for i in range(len(pieces)):
            for j in range(i + 1, len(pieces)):
                a, b = pieces[i][0], pieces[j][0]
                if (a[0] - gap <= b[2] and b[0] - gap <= a[2]
                        and a[1] - gap <= b[3] and b[1] - gap <= a[3]):
                    box = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    pieces[i] = (box, *(m + n for m, n in zip(pieces[i][1:], pieces[j][1:])))
                    del pieces[j]
                    merged = True
                    break
            if merged:
                break
    return pieces


SLATE_MERGE_GAP = 6        # the tower and the body of one castle are separate roof pieces
SLATE_BODY_BELOW = 9       # castle body below the slate roof's bottom edge, px


# あたしの家: a hut flying an own-coloured roof/heart mark. castle_roofs keeps
# a 25 px component floor and the deployment marker's 16x16 box is drawn over
# the blob's lower-right corner exactly where the entry cell sits (the house
# roof delta in flows/house.py), so the surviving blob often lands under the
# floor just when it matters (docich#4737). The house scan keeps a lower
# floor and the heart's brighter red, but requires the hut's dark outline
# under the blob, so a bare flag fragment or banner row is never a house.
HOUSE_RED_MIN = 8          # own-red pixels surviving the marker's overlap
HOUSE_BLOB_BOX = (40, 30)  # same generous bounds as a castle roof piece
HOUSE_BODY_DEPTH = 18    # px under the blob where the hut walls/door sit
HOUSE_BODY_HALF = 16     # the hut is about this wide either side of the blob
HOUSE_BODY_MIN = 8       # dark hut outline/door pixels required
HOUSE_BODY_FLOOR = 8     # a visible wall's lowest channel; below it is the void


def _house_red(pixel) -> bool:
    # The own-roof red plus the heart mark's brighter banner red.
    return _roof_kind(*pixel) == 'own' or _camp_flagish(pixel)


def _house_body(p) -> bool:
    # The hut's outline is a rendered dark tone, while pure black is the
    # unlit background past the map's edge. Counting the void as a wall
    # would make any dark ground under a bare flag read as a hut
    # (docich#4737), so body pixels must be visibly dark, not just unlit.
    # Require a near-neutral outline rather than chromatic terrain (e.g.
    # grass RGB 16,72,57). This is a conservative candidate filter, not
    # a sprite identity proof.
    return (dark(*p) and max(p) >= HOUSE_BODY_FLOOR
            and max(p) - min(p) <= 12)


def house_roofs(frame: Frame, roofs=None) -> list[dict]:
    """あたしの家 anchors under the castle scan's component floor.

    Same record shape as a colour roof (bottom-centre anchor), with kind
    'house', so the caller merges it with the castle_roofs candidates.
    ``roofs`` is the caller's castle_roofs result; a blob inside a
    sprite-verified castle box belongs to that castle's flags, not a hut.
    """
    if roofs is None:
        roofs = castle_roofs(frame)
    castle_boxes = [r['sprite_box'] for r in roofs if r.get('sprite_box')]
    red = set()
    for y in range(frame.height):
        for x in range(frame.width):
            if _house_red(frame.pixel(x, y)):
                red.add((x, y))
    seen, out = set(), []
    for start in red:
        if start in seen:
            continue
        stack, pts = [start], []
        seen.add(start)
        while stack:
            q = stack.pop()
            pts.append(q)
            for dx in range(-3, 4):
                for dy in range(-3, 4):
                    n = (q[0] + dx, q[1] + dy)
                    if n in red and n not in seen:
                        seen.add(n)
                        stack.append(n)
        if len(pts) < HOUSE_RED_MIN:
            continue
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
        if x1 - x0 > HOUSE_BLOB_BOX[0] or y1 - y0 > HOUSE_BLOB_BOX[1]:
            continue
        if any(not (x1 < b[0] or x0 > b[2] or y1 < b[1] or y0 > b[3])
               for b in castle_boxes):
            continue            # a castle's flag fragment, not a house
        cx = (x0 + x1) // 2
        body = sum(1 for y in range(y1 + 1, min(frame.height, y1 + HOUSE_BODY_DEPTH + 1))
                   for x in range(max(0, cx - HOUSE_BODY_HALF),
                                  min(frame.width, cx + HOUSE_BODY_HALF + 1))
                   if _house_body(frame.pixel(x, y)))
        if body < HOUSE_BODY_MIN:
            continue            # a bare flag or banner with no hut under it
        clipped = x0 <= 1 or y0 <= 1 or x1 >= frame.width - 2 or y1 >= frame.height - 2
        out.append({'kind': 'house', 'box': (x0, y0, x1, y1), 'clipped': clipped,
                    'source': 'house',
                    # Same convention as a colour roof: cursor top-left that
                    # selects the building's entry cell.
                    'target': (cx, y1 - 8)})
    return out


def _merge_boxes(boxes, gap):
    boxes = list(boxes)
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if (a[0] - gap <= b[2] and b[0] - gap <= a[2]
                        and a[1] - gap <= b[3] and b[1] - gap <= a[3]):
                    boxes[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return boxes


# Our camping tent (野営): a yellow/orange body with a light-blue base band
# and a pure-red flag above it (isolated probe 2026-09-28, confirmed on a
# live frame). The flag can be clipped by the top edge in live frames
# (g421 17:06: body at y0-8, no red anywhere in the frame), so the band
# carries the body signature when the flag is out of view.
# いどう/ステータス/キャンプ/きかん opens on A; enemy camps fly another flag.
CAMP_FLAG = (255, 0, 0)
CAMP_YELLOW = (238, 198, 65)
CAMP_ORANGE = (238, 113, 57)
CAMP_BAND = (131, 198, 222)


def _camp_flagish(p) -> bool:
    return p[0] >= 190 and p[1] <= 110 and p[2] <= 110


# The camp body's palette entries shift by up to 6 per channel when a core's
# 16-bit RGB565 pixels are expanded to 8 bits (the measured (238,198,65)
# becomes (232,196,64)). An exact compare missed a tent that was on screen,
# so no recall ever started and the camp sat unattended (local g1190
# 2026-11-15, production state via the 1.61 core). The production 8-bit
# capture matches exactly, so this only widens the accepted pixels.
CAMP_COLOUR_TOLERANCE = 6


def _near_camp(pixel, colour) -> bool:
    return all(abs(int(a) - int(b)) <= CAMP_COLOUR_TOLERANCE
               for a, b in zip(pixel, colour))


def own_camps(frame: Frame) -> list[dict]:
    """Our camping tents (野営) with the cursor cell that selects them.

    A fully visible tent must show its red flag above the body. A tent
    clipped by the top edge has no flag in frame: the body (yellow+orange
    with the light-blue band) still counts, and the target may sit above
    the screen so the servo scrolls the camera until the flag appears.
    """
    body = set(bit_points(frame, union_bits(*(
        near_bits(frame, colour, CAMP_COLOUR_TOLERANCE)
        for colour in (CAMP_YELLOW, CAMP_ORANGE, CAMP_BAND)))))
    found, seen, bodies = [], set(), {}
    for start in sorted(body):
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            x, y = stack.pop()
            comp.append((x, y))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    n = (x + dx, y + dy)
                    if n in body and n not in seen:
                        seen.add(n)
                        stack.append(n)
        if not 12 <= len(comp) <= 200:
            continue
        xs = [c[0] for c in comp]
        ys = [c[1] for c in comp]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if x1 - x0 > 16 or y1 - y0 > 16:
            continue
        yellow = sum(1 for c in comp if _near_camp(frame.pixel(*c), CAMP_YELLOW))
        orange = sum(1 for c in comp if _near_camp(frame.pixel(*c), CAMP_ORANGE))
        band = sum(1 for c in comp if _near_camp(frame.pixel(*c), CAMP_BAND))
        if yellow < 6 or orange < 6 or band < 3:
            continue
        # The flag flutters: a thin phase paints one red pixel per row
        # (live g1075 2026-10-30 16:20, chapter-4 camp; the recall never
        # fired while the tent stayed on screen). Two adjacent flagish
        # pixels anywhere in the window still mean the flag is up.
        hits = {(xx, yy) for yy in range(max(0, y0 - 4), y0)
                for xx in range(max(0, x0 - 6), min(frame.width, x1 + 7))
                if _camp_flagish(frame.pixel(xx, yy))}
        anchored = [h for h in hits if any(
            (h[0] + dx, h[1] + dy) in hits
            for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy)]
        flag = min(anchored, key=lambda h: (h[1], h[0]), default=None)
        clipped = y0 - 6 < 0
        if flag is None and not clipped:
            continue
        target = (flag[0] - 8, flag[1] - 2) if flag else (x0 - 6, y0 - 6)
        if any(abs(t['target'][0] - target[0]) <= 8 and abs(t['target'][1] - target[1]) <= 8
               for t in found):
            continue
        found.append({'target': target, 'clipped': flag is None})
        bodies[target] = ((x0 + x1) // 2, (y0 + y1) // 2)
    for dome in _dome_camps(frame):
        if not any(abs(t['target'][0] - dome['target'][0]) <= 8
                   and abs(t['target'][1] - dome['target'][1]) <= 8 for t in found):
            found.append(dome)
    _CAMP_BODIES[frame.digest()] = bodies
    return found


_CAMP_BODIES = {}


def camp_body_target(frame: Frame, target):
    """The tent body centre whose flag cell is ``target`` (fallback select).

    A on the flag cell can leave the bare map (the hero's larger tent,
    g1190 2026-11-15). The body centre is the other selectable cell. Kept
    separate from ``own_camps`` so its documented dict shape stays stable.
    """
    if not isinstance(frame, Frame) or not isinstance(target, (list, tuple)) or len(target) != 2:
        return None
    bodies = _CAMP_BODIES.get(frame.digest())
    if bodies is None:
        own_camps(frame)
        bodies = _CAMP_BODIES.get(frame.digest()) or {}
    for cell, body in bodies.items():
        if abs(cell[0] - target[0]) <= 12 and abs(cell[1] - target[1]) <= 12:
            return list(body)
    return None


# Our camp drawn as a dome with a brown door under the same red/orange flag
# (g1075 2026-10-29 13:34 and 14:25, chapter 3 beside the cave, where ゼウス
# and others camped and never came back). The owner reads it as the tent of
# two or more generals; every saved frame of it is winter, so it may also be
# the winter tent. Colours measured on that sprite (frame 13:34 x174-187,
# y42-57); a full flag is required, a clipped dome waits for the camera.
DOME_DOOR = (123, 88, 0)
DOME_DOOR_TOLERANCE = 1   # the same tile is (123, 89, 0) through a libretro 565 readback
# The local libretro core expands RGB565 by a plain shift: the door reads
# (120, 88, 0), the body (128, 196, 216)/(112, 148, 192)/(200, 204, 240) and
# the flag (248, 0, 0)/(232, 112, 56) - 3 to 7 per channel off - so the 砦 of
# two generals beside タオ was never seen (g1190 2026-11-16, owner: 砦になった
# キャンプで帰還シーケンスが働かない). Production's 8-bit capture is exact.
DOME_565_TOLERANCE = 8
DOME_BODY = ((131, 198, 222), (115, 149, 197), (205, 206, 246))
DOME_OUTLINE = (32, 32, 32)


def _dome_camps(frame: Frame) -> list[dict]:
    door = set(bit_points(frame, near_bits(frame, DOME_DOOR, DOME_565_TOLERANCE)))
    near = lambda p, c: all(abs(int(a) - int(b)) <= DOME_565_TOLERANCE for a, b in zip(p, c))
    found, seen = [], set()
    for start in sorted(door):
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            x, y = stack.pop()
            comp.append((x, y))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    n = (x + dx, y + dy)
                    if n in door and n not in seen:
                        seen.add(n)
                        stack.append(n)
        xs = [c[0] for c in comp]
        ys = [c[1] for c in comp]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if not 6 <= len(comp) <= 24 or x1 - x0 > 5 or y1 - y0 > 4 or y0 < 14:
            continue
        window = [(x, y) for y in range(y0 - 14, min(frame.height, y1 + 2))
                  for x in range(max(0, x0 - 8), min(frame.width, x1 + 9))]
        body = [c for c in window if any(near(frame.pixel(*c), b) for b in DOME_BODY)]
        outline = [c for c in window if frame.pixel(*c) == DOME_OUTLINE]
        flag = [c for c in window if c[1] < y0 - 6]
        red = [c for c in flag if near(frame.pixel(*c), CAMP_FLAG)]
        orange = [c for c in flag if near(frame.pixel(*c), CAMP_ORANGE)]
        # A dome pushed against the top edge loses its flag: the body and
        # outline still identify the fort, and the recall must scroll the
        # camera up to reveal the flag instead of ignoring it (owner
        # 2026-11-15: 砦になったキャンプはまだ無視されている).
        clipped = y0 < 24 and (len(red) < 2 or len(orange) < 2)
        if len(body) < 20 or len(outline) < 25:
            continue
        if not clipped and (len(red) < 2 or len(orange) < 2):
            continue
        shape = body + outline
        if clipped:
            target = (min(c[0] for c in shape) - 8, y0 - 6)
            found.append({'target': target, 'clipped': True, 'kind': 'dome'})
            continue
        # Same cell as the small tent: one left of the body, bottom-aligned 16 px.
        target = (min(c[0] for c in shape) - 1, max(c[1] for c in shape) - 15)
        found.append({'target': target, 'clipped': False, 'kind': 'dome'})
    return found


# Name fields of the side-by-side battle panel: the enemy name starts at x=24
# and the ally name at x=152, eight cells each up to the HP fields (88-111 /
# 216-239). Measured on the g1639 2026-12-15 11:40-11:43 decision frames.
PANEL_NAME_FIELDS = {'enemy': (24, 88), 'ally': (152, 216)}


@dataclass
class Battle:
    enemy: str | None
    enemy_hp: int | None
    ally: str | None
    ally_hp: int | None
    enemy_egg: bool = False
    ally_egg: bool = False
    # (x, glyph) cells of each name field. UNKNOWN marks a tile that did not
    # read: a soldier sprite flying over the panel turned 'ラ ターシュ' into
    # 'ターシ'/'ラ'/'ターシュ' and 'レモン' into 'モン' (g1639 2026-12-15).
    # Empty for a Battle built without pixels. Evidence for reading a covered
    # name only: a panel still equals (and prints as) the names and HP it shows.
    enemy_field: tuple = field(default=(), compare=False, repr=False)
    ally_field: tuple = field(default=(), compare=False, repr=False)

    @property
    def enemy_occluded(self) -> bool:
        return any(ch == UNKNOWN for _, ch in self.enemy_field)

    @property
    def ally_occluded(self) -> bool:
        return any(ch == UNKNOWN for _, ch in self.ally_field)


# A fade can leave the base kana while the voicing mark is too dim to read.
# The mark cannot appear from nothing, so only expected voiced -> observed
# unvoiced is compatible; the reverse remains a different readable glyph.
VOICED_TO_UNVOICED = dict(zip(
    'がぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽガギグゲゴザジズゼゾダヂヅデドバビブベボパピプペポヴ',
    'かきくけこさしすせそたちつてとはひふへほはひふへほカキクケコサシスセソタチツテトハヒフヘホハヒフヘホウ'))


def panel_name_reads_as(field, name, side: str) -> bool:
    """An occluded or faded name field is still ``name``, matched glyph by glyph.

    Every readable glyph sits on that name's own cell, every glyph of the
    name is readable there, hidden (UNKNOWN), or the unvoiced base left by a
    faded voicing mark; it is never blank, no readable glyph stands where the
    name has none, at least two glyphs agree, and at least two agree exactly.
    Callers pass only names the panel already showed whole or the battle
    context supplies; a field cannot name a general it never showed whole.
    """
    if not field or not isinstance(name, str) or side not in PANEL_NAME_FIELDS:
        return False
    x0, x1 = PANEL_NAME_FIELDS[side]
    expected = {x0 + 8 * i: ch for i, ch in enumerate(name) if ch != ' '}
    blanks = {x0 + 8 * i for i, ch in enumerate(name) if ch == ' '}
    if not expected or max(expected) >= x1:
        return False
    cells = dict(field)
    agreed = 0
    exact = 0
    for x, ch in expected.items():
        got = cells.get(x)
        if got is None:
            return False
        if got == ch:
            agreed += 1
            exact += 1
        elif got == UNKNOWN or VOICED_TO_UNVOICED.get(ch) == got:
            if got != UNKNOWN:
                agreed += 1
        else:
            return False
    # A readable glyph outside the name cannot fit. An UNKNOWN in one of the
    # name's own blank cells cannot prove that blank either; UNKNOWN padding
    # after the name may still be only a sprite over empty tiles.
    if any(x not in expected and (got != UNKNOWN or x in blanks)
           for x, got in cells.items()):
        return False
    return agreed >= 2 and exact >= 2


# ぶつかり合いの連打ゲージ (青ゲージ)。gcgx battle.html: ぶつかった際にバーが
# 青くなるので、その間にA連打で踏ん張って前進しやすくなる。実測 (g809
# decision-001/026/029/031、g684 frame-089/094 の白兵パネル): 各HP表示の下
# y=195..203、敵側 x=24..86 / 味方側 x=152..214 の63px幅。赤系はゲージ残存
# (g809 戦闘開始直後の両側)、緑系は消耗しきり (デュオニソス戦で敵側が数秒で
# 緑へ遷移し戦闘を通して戻らない — gcgx/triplequotation の敵側決定的消費と
# 一致)。接触時の「青」状態は保存実機フレーム480枚のどこにもなく、
# CLASH_GAUGE_BLUE は空で始まる。実機の青フレームで校正するまで state
# 'blue' は絶対に報告しない (Phase 1 契約: 未校正のpixel閾値を作らない)。
CLASH_GAUGE_ROWS = range(195, 204)
CLASH_GAUGE_BOX = {'enemy': (24, 86), 'ally': (152, 214)}
CLASH_GAUGE_RED = ((205, 40, 16), (222, 80, 16))
CLASH_GAUGE_GREEN = ((189, 206, 156), (148, 133, 139))
CLASH_GAUGE_DARK_RED = ((164, 32, 16),)
# Owner 2026-11-22: the blue contact window exists only in the chapter-1
# tutorial. Later fights are normally red and the window instead dims
# slightly. This tone (a lighter red measured in the local decision log) is
# that dim window; it is a cue, not a calibrated blue palette.
CLASH_GAUGE_DIM = ((216, 80, 16),)
CLASH_GAUGE_BLUE: tuple = ()      # UNCALIBRATED: live blue frames only
# 判定に必要な彩色の下限。メニューや会話で枠が隠れた観測を状態扱いしない。
CLASH_GAUGE_MIN_FILL = 0.5


@dataclass
class ClashGauge:
    """One side's measured 連打ゲージ bar; every field is a screen fact.

    ``state`` maps the dominant tone through the measured palette tables.
    ``'blue'`` (the contact window) can only appear once CLASH_GAUGE_BLUE
    holds a live-calibrated palette, so an uncalibrated bot never reports
    it. ``tones`` keeps the raw dominant colors for later calibration.
    """

    side: str                       # 'enemy' | 'ally'
    box: tuple[int, int, int, int]
    filled: float | None            # colored extent / measured bar width
    tones: tuple
    state: str | None               # 'red' | 'green' | 'dark_red' | 'blue' | 'dim' | None


def _clash_gauge(frame: Frame, side: str) -> ClashGauge | None:
    """One side's 連打ゲージ below the HP field, or None when it is absent."""
    x0, x1 = CLASH_GAUGE_BOX[side]
    y0, y1 = min(CLASH_GAUGE_ROWS), max(CLASH_GAUGE_ROWS)
    tones: collections.Counter = collections.Counter()
    colored = 0
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            pixel = frame.pixel(x, y)
            if pixel in ((238, 238, 238), (213, 214, 197), (197, 198, 205),
                         (189, 149, 131), (32, 32, 32)):
                continue            # panel background and ink, not gauge fill
            tones[pixel] += 1
            colored += 1
    width = (x1 - x0 + 1) * (y1 - y0 + 1)
    filled = colored / width
    if filled < CLASH_GAUGE_MIN_FILL:
        return None                 # hidden or absent: no gauge fact
    dominant = tuple(tone for tone, _ in tones.most_common(2))
    state = next((name for name, table in (('blue', CLASH_GAUGE_BLUE),
                                            ('dim', CLASH_GAUGE_DIM),
                                            ('red', CLASH_GAUGE_RED),
                                            ('green', CLASH_GAUGE_GREEN),
                                            ('dark_red', CLASH_GAUGE_DARK_RED))
                  if tones and tones.most_common(1)[0][0] in table), None)
    return ClashGauge(side, (x0, y0, x1, y1), filled, dominant, state)


@dataclass
class EggRow:
    name: str
    hp: int
    side: str | None
    y: int


@dataclass
class Screen:
    lines: list[TextLine]
    hand: tuple | None
    text: str
    header: dict | None = None
    selected: str | None = None
    battle: Battle | None = None
    marker: tuple | None = None
    cursor: tuple | None = None
    kind: str = 'unknown'
    options: list = field(default_factory=list)
    menu_rows: list[TextLine] = field(default_factory=list)
    menu_cursor: int | None = None
    # True when menu_cursor came from the monochrome (petrified) knight.
    menu_cursor_mono: bool = False
    # Chapter-clear password screen: the scrollable right-hand word list as
    # (y, word) rows (grey text the light mask does not read).
    password_list: list = field(default_factory=list)
    egg_rows: list[EggRow] = field(default_factory=list)
    # (味方, 敵) の兵士数。読めない側は None、フィールド計測なしは全体で None。
    field_soldiers: tuple[int | None, int | None] | None = None
    enemy_skull_army: bool = False      # field_soldiers[1] counts skulls only, no general
    # ぶつかり合いの連打ゲージ実測 (敵側・味方側)。パネルが無い時は空。
    clash_gauges: list[ClashGauge] = field(default_factory=list)
    hidden_battle_commands: bool = False
    # The two-row item box with every row disabled (measured g534 07:51).
    disabled_item_box: bool = False
    # きりふだ/たいきゃく が灰色で おくのて だけが選べる召喚中の戦闘メニュー。
    # この箱は B で閉じない (g1097)。g1163 2026-11-13 は同じ画面のまま B を
    # 5時間送り続けて戦闘が進まなかったため、専用の有界操作対象として持つ。
    okunote_only_box: bool = False
    mixed_item_box: bool = False
    monster_menu_drawing: bool = False
    egg_battle_menu_drawing: bool = False
    priest_ritual_scene: bool = False
    priest_ritual_dialogue: bool = False
    # Positive red-curtain/dance-hall pixel evidence. Merchants share parts of
    # this backdrop, so callers must still exclude shop/menu/confirmation kinds.
    red_curtain_scene: bool = False
    # Positive pixel evidence only; raw lines retain all unknown message cells.
    prose_attached_marks: frozenset[tuple[int, int]] = frozenset()
    # Normalised RGB digest of the frame this screen came from. A flow may
    # compare it with the previous observation to tell "the same picture came
    # back" from a real redraw; Screen objects built by hand leave it None.
    frame_sha256: str | None = None
    # きりふだ panel scroll arrows (▲/▼) when a caller builds a Screen without
    # pixels. Production measures them in _measured_card_select; None means no
    # arrow evidence and is never treated as "nothing is scrolled off".
    card_more_above: bool | None = None
    card_more_below: bool | None = None
    # Disabled grey command rows measured separately from the selectable
    # light rows.  They are evidence for a locked menu, never options.
    grey_menu_rows: list[TextLine] = field(default_factory=list)
    # Red status text read from the top row of a measured command box.
    red_status_message: str = ''
    # Pixel evidence that the right-column y208 row holds no text at all (no
    # white or grey glyph): a castle defence box has no たいきゃく row.  None
    # means unmeasured and never counts as blank (#6656).
    retreat_row_blank: bool | None = None

    def has(self, needle: str) -> bool:
        return needle.replace(' ', '') in self.text


# フィールドで X →「きりふだ」を選ぶと出る全所持一覧 (v1352/S3 で実測)。
# 左の枠に 8 行 (y=39,55,...,151)、各行は「カタカナの札名 (x=40) + 枚数
# (x=104/112 の右詰め)」。右の枠に X メニューの語 (x=168)、下の窓に
# 「コマンドせんたくに もどりますぞ!」を描く。カーソルの手は無い。
FIELD_CARD_LIST_ROWS = (39, 55, 71, 87, 103, 119, 135, 151)
FIELD_CARD_LIST_MENU = ('ステータス', 'しょうぐん', 'しろ', 'きりふだ', 'システム',
                        'けんのけいこ', 'セーブ')
FIELD_CARD_LIST_FOOTER = ('コマンドせんたくに', 'もどりますぞ')


def field_card_list_row(screen: Screen, y: int):
    """(card, stock) for one measured list row, or None when anything is unread.

    The name occupies the eight-pixel tiles from x=40; the stock is right
    aligned at x=112 with its tens digit at x=104 (live 19/17-kind pages,
    probe 2026-11-22). The longest catalogue name is ファイアーボイス (8
    tiles, x=40..96), so the name window ends before the tens tile. Any other
    readable tile in the left panel row makes the row unreadable: it could be
    a second word, a clipped glyph or a layout this reader was not measured on.
    """
    line = next((line for line in screen.lines if line.y == y), None)
    if line is None or not line.cells:
        return None
    cells = dict(line.cells)
    ones = cells.get(112)
    if ones not in tuple('0123456789'):
        return None
    tens = cells.get(104)
    if tens in tuple('123456789'):
        stock = int(tens + ones)
        stock_xs = (104, 112)
    else:
        stock = int(ones)
        stock_xs = (112,)
    name_cells = [(x, ch) for x, ch in line.cells if 40 <= x < 104]
    if not name_cells or name_cells[0][0] != 40:
        return None
    if [x for x, _ in name_cells] != list(range(40, 40 + 8 * len(name_cells), 8)):
        return None
    if any(ch == UNKNOWN for _, ch in name_cells):
        return None
    name = ''.join(ch for _, ch in name_cells)
    if name not in _reference.ALL_CARD_IDS:
        return None
    allowed = set(range(40, 104, 8)) | set(stock_xs)
    if any(x < 160 and x not in allowed for x in cells):
        return None
    return name, stock


def field_card_list_rows(screen: Screen, *, min_rows: int = 1):
    """Every readable row of one page in card-ID order, or None if any is bad.

    The list is top-packed: a blank line is only the trailing padding of a
    short last page, never a hole between rows. A row that is present but
    partially readable rejects the whole page, and the caller treats it as an
    unreadable observation instead of inventing a missing card.
    """
    rows, blank = [], False
    for y in FIELD_CARD_LIST_ROWS:
        row = field_card_list_row(screen, y)
        if row is None:
            line = next((line for line in screen.lines if line.y == y), None)
            if line is not None and any(x < 160 for x, _ in line.cells):
                return None
            blank = True
            continue
        if blank:
            return None
        rows.append(row)
    if len(rows) < min_rows:
        return None
    ids = [_reference.ALL_CARD_IDS[card] for card, _ in rows]
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        return None
    return rows


def _field_card_list_panel(screen: Screen) -> bool:
    """The field きりふだ list, never the X menu that opened it.

    The hand cursor is the menu's; the list has none. The unique footer text
    is the strongest cue, but a dropped glyph must not turn the list into
    ``main_menu`` (the generic close rule would then press B and lose the
    census), so the right menu labels plus six readable rows are accepted as
    the second, independent form.
    """
    if screen.hand is not None:
        return False
    labels = {word for line in screen.lines for x, word in line.spans()
              if x == 168 and word in FIELD_CARD_LIST_MENU}
    if len(labels) < 4:
        return False
    readable = sum(1 for y in FIELD_CARD_LIST_ROWS if field_card_list_row(screen, y))
    if not readable:
        return False
    flat = (screen.text or '').replace(' ', '')
    if any(needle in flat for needle in FIELD_CARD_LIST_FOOTER):
        return True
    return readable >= 6


def fake_hero_announcement_chapter(screen: Screen) -> int | None:
    """The measured chapter-2 castle reveal, never arbitrary map dialogue.

    g700 draws this two-row message over an animated map without a chapter
    header or hand. Require both complete native glyph rows before confirming
    it or using it as a paused-checkpoint chapter cue.
    """
    if screen.kind != 'text' or screen.hand is not None or screen.header is not None:
        return None
    # Border/map tiles also produce UNKNOWN glyphs. Read only the measured
    # message interior, retaining unknown glyphs on either actual text row.
    rows = [(line.y, line.span(72, 232).replace(' ', '')) for line in screen.lines
            if line.y in (167, 183)]
    if any(any(ch != '\ufffd' for x, ch in line.cells if 72 <= x < 232)
           for line in screen.lines if 160 <= line.y <= 208 and line.y not in (167, 183)):
        return None
    if rows == [(167, 'にせヒーローはそのしろまで'),
                (183, 'わがくにのにせものだった!')]:
        return 2
    return None


def _selected(lines: list[TextLine], hand) -> str | None:
    if not hand:
        return None
    x0, y0, x1, y1 = hand
    for line in lines:
        if y0 - 2 <= line.y <= y1:
            words = line.words(x1 - 4, 256)
            if words:
                # ラ ターシュ is one name: 'ラ' alone matches no general, so the
                # monthly roster walk left the list on her row every time
                # (g1754 2026-12-22, all ten walks ended there).
                return next((word for x, word in _general_name_spans(line)
                             if x1 - 4 <= x < 256 and word in _SPACED_GENERALS
                             and word.startswith(words[0] + ' ')), words[0])
    return None


HP_PANEL_TINT = 8      # max channel spread of the panel paper/HP ink
HP_PANEL_BLANK_INK_MARGIN = 32  # ink in a blank cell sits well below the field paper


def _hp_field_paper(frame: Frame, x0: int) -> int:
    """Estimate the panel paper brightness inside the three-cell HP field.

    Captured frames are not uniformly exposed: the same paper reads anywhere
    from 189 to 255 across real captures, so an absolute brightness floor
    misjudges every genuinely blank cell in a darker frame (#7491).  The
    field is mostly paper even when all three digits are present, so a high
    percentile of the field brightness tracks the paper of *this* frame.
    """
    brightness = sorted(
        max(frame.pixel(px, y))
        for y in range(176, 184)
        for px in range(x0, x0 + 24)
    )
    return brightness[int(len(brightness) * 0.9)]


def _hp_blank_cell_has_ink(frame: Frame, x: int, paper: int) -> bool:
    """A leading blank must be empty paper, not a partially read digit.

    A covered or fragmented glyph can fail OCR while its ink remains in the
    cell.  Those leftovers are achromatic like ordinary HP ink, so the panel
    tint check above does not reject them.  Once the cell contains ink sitting
    well below the field paper, the blank is unproven: the reader must not
    silently right-shift the remaining digits into a lower HP.
    """
    floor = paper - HP_PANEL_BLANK_INK_MARGIN
    for y in range(176, 184):
        for px in range(x, x + 8):
            if max(frame.pixel(px, y)) < floor:
                return True
    return False


def _human_hp(frame: Frame, line: TextLine, x0: int) -> int | None:
    """Read the entire right-aligned three-cell field, including blank cells.

    Measured 256x224 human panels use x=88..111 / 216..239, y=176.
    A flying soldier can cover the tens digit of 32 while leaving a valid 2.
    words() intentionally skips unknown glyphs, so it is unsafe for this field.
    Both the normal background and HP ink are achromatic; sprite colours or
    unknown cells invalidate the observation instead of inventing lower HP.
    Leading blanks are accepted only when their cells contain no residual ink:
    otherwise a damaged ``104`` could be misread as the lethal-looking ``4``.
    """
    if line.y != 176:
        return None
    for y in range(176, 184):
        for x in range(x0, x0 + 24):
            r, g, b = frame.pixel(x, y)
            # The panel's paper reads (232,236,232) through the core's
            # readback, not a pure gray: a strict r==g==b rejected every real
            # battle panel (g1190 2026-11-15: attacks reached the fight and
            # battle_entry_expired, so no card/egg was ever chosen).
            if max(r, g, b) - min(r, g, b) > HP_PANEL_TINT:
                return None
    cells = dict(line.cells)
    text = ''.join(cells.get(x, ' ') for x in range(x0, x0 + 24, 8))
    if not re.fullmatch(r' *[0-9]{1,3}', text):
        return None
    leading_blanks = len(text) - len(text.lstrip(' '))
    paper = _hp_field_paper(frame, x0)
    if any(_hp_blank_cell_has_ink(frame, x0 + index * 8, paper)
           for index in range(leading_blanks)):
        return None
    return int(text)


# 通常戦闘パネル下端の卵アイコン。使用可能な卵は種別ごとの色付きで、
# 使用済み・破損の卵は灰色のシルエットになる。灰色シルエットを使用可能と
# 誤認しないよう、紙色との差ではなく彩度のある内部画素だけを数える。
# 外側の茶色い枠線を除く x 範囲に限る。
PANEL_EGG_X = {'enemy': (98, 111), 'ally': (228, 241)}
PANEL_EGG_MIN_PIXELS = 40
PANEL_EGG_MIN_SATURATION = 20


def _panel_egg(frame: Frame, side: str) -> bool:
    x0, x1 = PANEL_EGG_X[side]
    colored = 0
    for y in range(192, 207):
        for x in range(x0, x1):
            pixel = frame.pixel(x, y)
            if max(pixel) - min(pixel) >= PANEL_EGG_MIN_SATURATION:
                colored += 1
    return colored >= PANEL_EGG_MIN_PIXELS


# docich#6715: ラ ターシュ (#117) is the only roster name the game draws with a
# blank cell. Runs of known glyphs split at that blank, so a reader taking the
# first word saw 'ラ' and one joining the words saw 'ラターシュ'; neither is a
# roster key. Two runs merge only across exactly one blank cell and only into
# a roster spelling. A glyph hidden by a sprite reads as an unknown cell and
# leaves a wider gap, so a covered name is never merged into a guess.
_SPACED_GENERALS = tuple(sorted((name for name in GENERAL_HP if ' ' in name),
                                key=len, reverse=True))


def _general_name_spans(line):
    spans = line.spans()
    if not _SPACED_GENERALS or len(spans) < 2:
        return spans
    out, i = [], 0
    while i < len(spans):
        x, word = spans[i]
        merged, end = word, i
        while end + 1 < len(spans):
            nx, next_word = spans[end + 1]
            if nx != x + 8 * (len(merged) + 1):
                break
            trial = f'{merged} {next_word}'
            if not any(name.startswith(trial) for name in _SPACED_GENERALS):
                break
            merged, end = trial, end + 1
        if merged in _SPACED_GENERALS:
            out.append((x, merged))
            i = end + 1
        else:
            out.append((x, word))
            i += 1
    return out


def _panel_general(line: TextLine, x0: int, x1: int, first_word: str) -> str:
    """The battle panel half's general: a spaced roster name, else the first word.

    g1639 2026-12-15 11:40: キッシュ beat ファンゴル's ハバティー and
    the second defender ラ ターシュ came out. The panel read 'ラ', so the
    next-defender handoff (which needs a roster name) never ran, the castle
    was booked as captured, and the new fight opened only when キッシュ was
    already at HP 0 with his egg and both cards unused.
    """
    for x, word in _general_name_spans(line):
        if x0 <= x < x1:
            return word if word in _SPACED_GENERALS else first_word
    return first_word


def _battle(frame: Frame) -> Battle | None:
    lines = read_lines(frame, predicate=dark, rect=(0, 160, 256, 200))
    for line in lines:
        left, right = line.words(0, 128), line.words(128, 256)
        if len(left) >= 2 and len(right) >= 2 and left[-1].isdigit() and right[-1].isdigit():
            enemy_hp, ally_hp = _human_hp(frame, line, 88), _human_hp(frame, line, 216)
            if (enemy_hp is not None and ally_hp is not None
                    and str(enemy_hp) == left[-1] and str(ally_hp) == right[-1]):
                fields = {side: tuple((x, ch) for x, ch in line.cells if x0 <= x < x1)
                          for side, (x0, x1) in PANEL_NAME_FIELDS.items()}
                return Battle(_panel_general(line, 0, 128, left[0]), enemy_hp,
                              _panel_general(line, 128, 256, right[0]), ally_hp,
                              enemy_egg=_panel_egg(frame, 'enemy'),
                              ally_egg=_panel_egg(frame, 'ally'),
                              enemy_field=fields['enemy'], ally_field=fields['ally'])
    return None


# 戦闘中の兵士を数える帯域。HPパネル (rect (0,160,256,200)) より上の
# フィールドだけで、下端はボックス上辺 (y152〜) に切りられる兵士も数える。
SOLDIER_BAND = (0, 40, 256, 150)
# 1体ぶんの連結成分。gcgx battle.html「兵士は1人ずつHP10を持っている」に
# 対応する実測サイズ (面積55..260、bbox 26x26以内)。
SOLDIER_AREA = (55, 260)
SOLDIER_BOX = (26, 26)
# 2体以上が重なったとみなす成分。片側でも1つあればその側は計測をやめる。
SOLDIER_MERGED_AREA = (261, 900)
SOLDIER_MERGED_BOX = (60, 60)
# g713 UID24397/24403: yellow/red allies and green/purple enemies keep their
# palette while walking across x128. Screen halves do not identify the army.
SOLDIER_TEAM_COLORS = (
    ((255, 189, 65), (205, 133, 57), (205, 40, 0), (230, 80, 98)),
    ((57, 165, 123), (98, 206, 164), (123, 56, 222), (148, 80, 230)),
)
# Chapter 12 enemy armies are skulls, not the green/purple soldiers
# (g1754 2026-12-22, native frames: 63 pixels, 8x15 each). Without their inks
# the summon menu saw only the enemy general and reported "no soldiers" while
# six skulls stood on the field, so サマカンテ and ウイナッツォ picked a
# single-target skill turn after turn and killed one skull per turn.
SKULL_SOLDIER_COLORS = ((180, 173, 106), (197, 189, 123), (222, 214, 148), (238, 230, 164))
# One skull shows 40-55 of these ink pixels; two joined ones about 100.
SKULL_MIN_INK, SKULL_MAX_INK = 30, 70
SKULL_MAX_AREA = 110
SKULL_MAX_BOX = (16, 26)


def _field_soldiers(frame: Frame) -> tuple[int | None, int | None] | None:
    """Strict both-army soldier count used by normal battle frames."""
    return _field_soldier_scan(frame)


def _enemy_field_soldiers(frame: Frame, skulls_seen: list | None = None) -> int | None:
    """Enemy-only soldier count for summon menus.

    Unknown independent sprites (notably our summon) are ignored, while
    clipped, fragmented, mixed or overlapping enemy-palette components still
    fail closed as ``None``. ``skulls_seen`` receives one entry when the army
    is the skull army: that count is the soldiers alone, while the coloured
    army's count includes a lone general.
    """
    return _field_soldier_scan(frame, enemy_only=True, skulls_seen=skulls_seen)


def _field_soldier_scan(frame: Frame, *, enemy_only=False, skulls_seen=None):
    """フィールドに並ぶ兵士スプライトを数える。返り値は (味方, 敵)。

    黄・赤の味方と緑・紫の敵を実測パレットで割り当てる。実測:
    g713 ココット24 vs ガスパチョ37 と g692 ヴィーナス82 vs アルテミス49。
    進軍で中央を越えても、画面左右を軍の識別に使わない。
    背景色 (上位4色) を完全一致で除いた連結成分のうち1体ぶんの寸法・面積に
    収まるものだけを兵士と数え、側ごとに2体以上の重なりを見つけたらその側は
    None (読めない=推測しない) にする。両軍の色が混ざった成分や未知の色は
    数えず、未知の色では両軍を読取不能にする。フィールド計測が要る戦闘フレームでの
    み呼ばれる。
    """
    if frame.width < SOLDIER_BAND[2] or frame.height < SOLDIER_BAND[3]:
        return None
    x0, y0, x1, y1 = SOLDIER_BAND
    rgb, stride = frame.rgb, frame.width * 3
    span = (x1 - x0) * 3
    tones = collections.Counter()
    for y in range(y0, y1):
        row = rgb[y * stride + x0 * 3: y * stride + x0 * 3 + span]
        for i in range(0, span, 3):
            tones[row[i:i + 3]] += 1
    background = {tone for tone, _ in tones.most_common(4)}
    # Black outlines can fall out of the four most common colours as troops
    # move. Leaving them in joins a soldier to the background's black border.
    background.add(bytes((32, 32, 32)))
    palettes = [{bytes(tone) for tone in colors} for colors in SOLDIER_TEAM_COLORS]
    mask = set()
    for y in range(y0, y1):
        row = rgb[y * stride + x0 * 3: y * stride + x0 * 3 + span]
        for i in range(0, span, 3):
            if row[i:i + 3] not in background:
                mask.add((x0 + i // 3, y))
    skull_inks = {bytes(tone) for tone in SKULL_SOLDIER_COLORS}
    skulls, skulls_joined, skull_scenery = 0, False, False
    seen: set[tuple[int, int]] = set()
    sides, merged, fragments = [0, 0], [0, 0], [0, 0]
    for seed in mask:
        if seed in seen:
            continue
        stack, cells = [seed], []
        seen.add(seed)
        while stack:
            cx, cy = stack.pop()
            cells.append((cx, cy))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nxt = (cx + dx, cy + dy)
                    if nxt in mask and nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
        xs = [c[0] for c in cells]
        ys = [c[1] for c in cells]
        colors = {rgb[y * stride + x * 3:y * stride + x * 3 + 3] for x, y in cells}
        teams = [side for side, palette in enumerate(palettes)
                 if len(colors & palette) >= 2]
        skull_pixels = (sum(rgb[y * stride + x * 3:y * stride + x * 3 + 3] in skull_inks
                            for x, y in cells) if colors & skull_inks else 0)
        if skull_pixels >= SKULL_MIN_INK:
            # Every soldier of a skull army is a skull, so the skulls alone
            # are the enemy count. A shadow or grass tuft may lengthen a body.
            width, height = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            if (not teams and skull_pixels <= SKULL_MAX_INK and len(cells) <= SKULL_MAX_AREA
                    and width <= SKULL_MAX_BOX[0] and height <= SKULL_MAX_BOX[1]
                    and min(ys) > y0 and max(ys) < y1 - 1
                    and min(xs) > x0 + 4 and max(xs) < x1 - 5):
                skulls += 1
                continue
            # A clipped or overlapping skull, or one joined to the scenery,
            # must not undercount the skull army. It still runs the ordinary
            # checks below: walls and mixed sprites share these inks.
            if len(cells) <= 6 * SKULL_MAX_AREA:
                skulls_joined = True
            else:
                skull_scenery = True
        if enemy_only and not colors & palettes[1]:
            continue  # an independent unknown/ally sprite must not poison the enemy count
        width, height = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        if len(cells) < SOLDIER_AREA[0]:
            # g747/2751: walking enemy bodies split from their feet into
            # 54-pixel, 11x9 components. Dropping these as background turns
            # the visible army into a false count of two. A body-sized known
            # army fragment is unread, rather than a confirmed extra body.
            if len(teams) == 1 and width >= 8 and height >= 8:
                fragments[teams[0]] += 1
            if (width <= SOLDIER_BOX[0] and height <= SOLDIER_BOX[1]
                    and (min(xs) <= x0 + 4 or max(xs) >= x1 - 5 or min(ys) <= y0)):
                # Even one known army ink can be the last visible column of
                # a clipped body. It cannot prove a body count, or zero.
                for side, palette in enumerate(palettes):
                    if not colors & palette or (enemy_only and side != 1):
                        continue
                    merged[side] += 1
            continue
        # Large edge-connected structures are walls. A clipped soldier-sized
        # coloured body is not proof that its army has no unit there.
        if min(ys) <= y0 or min(xs) <= x0 + 4 or max(xs) >= x1 - 5:
            edge_colors = colors
            if width > SOLDIER_BOX[0] or height > SOLDIER_BOX[1]:
                # Castle decoration uses army inks too. In a large connected
                # wall, only ink at the clipping boundary can establish a
                # partial sprite; interior decoration cannot identify a unit.
                edge_colors = {rgb[y * stride + x * 3:y * stride + x * 3 + 3]
                               for x, y in cells
                               if y == y0 or x <= x0 + 4 or x >= x1 - 5}
            clipped_teams = [side for side, palette in enumerate(palettes)
                             if edge_colors & palette]
            if clipped_teams:
                # A thin sprite may join a large edge-connected background.
                # Army ink in that component still prevents a zero reading.
                for side in clipped_teams:
                    if not enemy_only or side == 1:
                        merged[side] += 1
            elif width <= SOLDIER_BOX[0] and height <= SOLDIER_BOX[1]:
                if enemy_only:
                    merged[1] += 1
                else:
                    for side in (0, 1):
                        merged[side] += 1
            continue
        if len(teams) != 1:
            # A mixed collision cannot establish either army's count. Unknown
            # silhouettes cannot identify either army.
            uncertain = teams or (0, 1)
            for side in uncertain:
                if not enemy_only or side == 1:
                    merged[side] += 1
            continue
        side = teams[0]
        if (len(cells) > SOLDIER_AREA[1] or width > SOLDIER_BOX[0]
                or height > SOLDIER_BOX[1]):
            if (len(cells) <= SOLDIER_MERGED_AREA[1]
                    and width <= SOLDIER_MERGED_BOX[0] and height <= SOLDIER_MERGED_BOX[1]
                    and max(ys) < y1 - 1):
                merged[side] += 1
            continue
        sides[side] += 1
    if (skulls or skulls_joined) and sides[1] <= 1:
        # At most the general wears army colours here: this is the skull army.
        if skulls_seen is not None:
            skulls_seen.append(True)
        enemy = None if skulls_joined or skull_scenery or skulls > 6 else skulls
        return enemy if enemy_only else (None if merged[0] or sides[0] > 6 or fragments[0]
                                         else sides[0], enemy)
    if skulls and not enemy_only:
        return None, None       # an unknown body beside a coloured army
    # Six complete bodies already reach the game's per-army limit. Extra
    # small animation/general fragments cannot change that total; below the
    # limit they prevent certifying that the observed army is complete.
    if enemy_only:
        # The coloured army's scan includes the general: six soldiers make 7.
        return (None if (merged[1] or sides[1] > 7 or (fragments[1] and sides[1] < 7))
                else sides[1])
    return tuple(None if (merged[side] or sides[side] > 6
                          or (fragments[side] and sides[side] < 6))
                 else sides[side] for side in (0, 1))


def _menu_rows(lines: list[TextLine]) -> list[TextLine]:
    """Light option rows of the bottom command box (first word x=40 or x=176)."""
    rows = []
    for line in lines:
        if line.y < MENU_ROW_Y:
            continue
        spans = line.spans()
        if spans and (32 <= spans[0][0] <= 56 or 168 <= spans[0][0] <= 192):
            rows.append(line)
    return rows


def _knight_count(frame: Frame, line: TextLine) -> int:
    spans = line.spans()
    if not spans:
        return 0
    x = spans[0][0]
    n = 0
    for y in range(max(0, line.y - 8), min(frame.height, line.y + 9)):
        for px in range(max(0, x - 34), max(0, x - 1)):
            pixel = frame.pixel(px, y)
            if any(_near(pixel, c, 25) for c in KNIGHT_COLORS):
                n += 1
    return n


def _menu_cursor(frame: Frame, rows: list[TextLine]) -> int | None:
    """Row y whose knight sprite sits just left of that row's first word."""
    best_y, best_n, tied = None, 0, False
    for line in rows:
        n = _knight_count(frame, line)
        if n > best_n:
            best_y, best_n, tied = line.y, n, False
        elif n == best_n and n >= 8 and line.y != best_y:
            tied = True
    return best_y if best_n >= 8 and not tied else None


def _mono_knight_count(frame: Frame, line: TextLine) -> int:
    """Achromatic sprite pixels left of a right-column row (petrified knight).

    Returns 0 unless enough of them are light: a dark smudge or an outline
    alone is not the sprite.
    """
    spans = line.spans()
    if not spans or spans[0][0] != MONO_KNIGHT_ROW_X:
        return 0
    x = spans[0][0]
    sprite = light_pixels = 0
    for y in range(max(0, line.y - 8), min(frame.height, line.y + 9)):
        for px in range(max(0, x - MONO_KNIGHT_SCAN_LEFT), max(0, x - MONO_KNIGHT_SCAN_RIGHT)):
            pixel = frame.pixel(px, y)
            if (_near(pixel, BLACKBOARD, MONO_KNIGHT_BOARD_TOLERANCE)
                    or max(pixel) - min(pixel) > MONO_KNIGHT_MAX_CHROMA):
                continue
            sprite += 1
            if min(pixel) >= MONO_KNIGHT_LIGHT_MIN:
                light_pixels += 1
    return sprite if light_pixels >= MONO_KNIGHT_LIGHT_PIXELS else 0


def _egg_rows(frame: Frame) -> list[EggRow]:
    """Stacked ally/enemy HP rows of the summoned-monster turn menu.

    The panel is always on the opposite side of the command box, so the mark
    window follows the row's first word: x>=128 means the panel sits right,
    otherwise it sits left.
    """
    rows = []
    # g508: the lower HP row starts at y212; its glyphs need the
    # final eight-pixel band too (216 cropped the enemy monster away).
    for line in read_lines(frame, predicate=dark, rect=(0, 140, 256, 224)):
        left, right = line.words(0, 128), line.words(128, 256)
        if len(left) >= 2 and len(right) >= 2:
            continue          # the standard side-by-side battle panel
        # The joined row name must be the roster spelling: 'ラターシュ' (both
        # runs glued) matched no general, so the summon fight lost the enemy
        # general's max HP and strength (g1639 2026-12-15 11:41, vs レモン).
        spans = _general_name_spans(line)
        if len(spans) < 2 or not spans[-1][1].isdigit() or spans[0][1].isdigit():
            continue
        window = range(120, 248) if spans[0][0] >= 128 else range(0, 120)
        red = blue = 0
        for y in range(max(0, line.y - 8), min(frame.height, line.y + 9)):
            for x in window:
                pixel = frame.pixel(x, y)
                if _near(pixel, ALLY_MARK, 25):
                    red += 1
                elif _near(pixel, ENEMY_MARK, 25):
                    blue += 1
        side = 'ally' if red >= 12 and red > blue else ('enemy' if blue >= 12 else None)
        rows.append(EggRow(''.join(w for _, w in spans[:-1]), int(spans[-1][1]), side, line.y))
    return rows


# Measured human battle command box. Disabled rows are dark and absent from
# OCR; in castle defense with no cards, only the first row may remain readable.
_BATTLE_COMMANDS = ((176, 'たまごをつかう'), (192, 'きりふだ'), (208, 'たいきゃく'))


def _box_rows(rows):
    # Measured two-row box without たいきゃく: g508 y192/208, g510 Zeus
    # y196/212, and the g534 07:51 castle-defense frame y192/208 with both
    # rows disabled grey. Require both exact labels: a lone egg row is also
    # an egg-opponent command.
    by_y = {line.y: line.spans() for line in rows}
    for y in (192, 196):
        if (by_y.get(y) == [(176, 'たまごをつかう')]
                and by_y.get(y + 16) == [(176, 'きりふだ')]):
            return [line for line in rows if line.y in (y, y + 16)]
    return []


def _boss_command_rows(screen):
    return _box_rows(screen.menu_rows)


def _okunote_only_box(frame, screen):
    """きりふだ/たいきゃく が灰色で おくのて だけが生きた召喚中の箱か。

    g1163 2026-11-13 09:1x: 城防衛の召喚戦で きりふだ y176 / たいきゃく y192 が
    灰色、おくのて y208 だけが白で、カーソルは灰色の きりふだ 行にあった。
    光る行が おくのて だけなので ``hidden_battle_commands`` (3行すべて灰色) にも
    ``disabled_item_box`` (たまご+きりふだ の2行) にも当たらず、通常の戦闘メニュー
    として B を送り続けた。B はこの箱を閉じない (g1097) ため、同じ画面のまま
    5時間 戦闘が進まなかった。実測の灰色2行 + 白い おくのて 1行だけを根拠にする。
    """
    if screen.kind != 'battle_menu':
        return False
    lit = [(line.y, label) for line in screen.menu_rows
           for x, label in line.spans() if x >= 176]
    if lit != [(208, 'おくのて')]:
        return False
    grey = read_lines(frame, predicate=lambda r, g, b: 95 <= min(r, g, b)
                      and max(r, g, b) <= 120 and max(r, g, b) - min(r, g, b) <= 5,
                      rect=(176, 176, 256, 216))
    grey_rows = {(line.y, label) for line in grey
                 for x, label in line.spans() if x >= 176}
    # たまごをつかう が見える3行箱は既存の hidden_battle_commands が持つ。
    return (grey_rows == {(176, 'きりふだ'), (192, 'たいきゃく')}
            and screen.menu_cursor in (176, 192, 208))


def _human_commands(screen):
    return bool(_boss_command_rows(screen)) or any((line.y == y and line.spans() == [(176, label)])
               or (line.y in (176, 192, 208) and line.spans() == [(176, 'おくのて')])
               for line in screen.menu_rows for y, label in _BATTLE_COMMANDS)


def _partial_human_commands(screen):
    # The opening box is clipped at the bottom before the other rows arrive.
    # It must wait, never fall through to legacy A on the egg command.
    return (screen.battle is None and not screen.egg_rows
            and len(screen.menu_rows) == 1
            and screen.menu_rows[0].y in (192, 196, 208, 212, 216)
            and screen.menu_rows[0].spans() == [(176, 'たまごをつかう')])


# The summoned monster's skill box never appears in one frame. It slides up
# with the HP panel from below (g1075 2026-10-29 18:05-18:12: ミカンをおす at
# y188-208, the panel's ally row on the same y, the last row cut off) or pans
# in from the right as the enemy general's box leaves (only ミカ/あた/たま at
# x240). Both read 'text', and the generic A confirmed the top skill: of 9
# おめでとり turns, 7 were taken that way. Those turns never reached the
# skill-stall count (it saw 2), so ミカンをおす ran 9 times before あたためる.
# Our general's own box against an enemy summon pans in the same way
# (19:16:33 こ/も/た at x248, 19:16:47 こうげき/もうこうげ/たまごをつ at x216):
# both A's confirmed こうげき, and デュオニソス (54, egg in hand) fell to
# マシンナイト (479) without the egg battle ever seeing its menu.
EGG_BATTLE_COMMANDS = ('こうげき', 'もうこうげき', 'たまごをつかう')


def _stacked_hp_rows(frame, screen):
    return screen.egg_rows or _egg_rows(frame)


def _confused_egg_battle_menu_rows(screen, hp_rows):
    """The settled confusion command box in a summon battle.

    During めをまわしてる the game leaves only the right-column self command
    こうげき selectable (たいきゃく is grey and no egg/fierce-attack rows are
    offered). That complete y192 row otherwise matches the sliding-box shape:
    it starts below y176 and sits beside the stacked HP rows.
    """
    if screen.battle is not None or not hp_rows:
        return False
    if 'めをまわしてる' not in (screen.text or ''):
        return False
    attack = any(line.y == 192 and line.spans() == [(176, 'こうげき')]
                 for line in screen.menu_rows)
    if not attack:
        return False
    labels = {word for line in screen.menu_rows for _, word in line.spans()}
    return not labels.intersection({'もうこうげき', 'たまごをつかう'})


def _disabled_grey_rows(frame):
    """Measured disabled-grey (106,105,106) rows of the right command column."""
    return read_lines(frame, predicate=lambda r, g, b: 95 <= min(r, g, b)
                      and max(r, g, b) <= 120 and max(r, g, b) - min(r, g, b) <= 5,
                      rect=(176, 176, 256, 216))


def _right_row_blank(frame, y0=200, y1=216):
    """No text pixel in the right command column text area (x176-239).

    The summon box background is dark (16,72,57); white (248,252,248) and
    disabled grey (106,105,106) glyphs both reach 95 on their brightest
    channel.  x>=240 is the box's patterned border, not text.
    """
    if frame is None:
        return None
    for y in range(y0, y1):
        for x in range(176, 240):
            if max(frame.pixel(x, y)) >= 95:
                return False
    return True


def _lone_white_attack_row(screen):
    """The right-column y192 こうげき is the only white command row."""
    attack = any(line.y == 192 and line.spans() == [(176, 'こうげき')]
                 for line in screen.menu_rows)
    if not attack:
        return False
    labels = {word for line in screen.menu_rows for _, word in line.spans()}
    return not labels.intersection({'もうこうげき', 'たまごをつかう', 'たいきゃく'})


def _grey_retreat_row(screen):
    return any(line.y == 208 and line.spans() == [(176, 'たいきゃく')]
               for line in screen.grey_menu_rows)


def _retreat_row_grey_or_absent(screen):
    """y208 holds the disabled たいきゃく or nothing (a castle defence box).

    A castle defence has no たいきゃく row at all, so the same status box is
    one row shorter there.  Any other row at y208 (white or grey) is a
    different box and keeps its own owner.  Grey text never reaches
    ``screen.lines``, so a right-column y208 word there is not disabled.
    "Nothing" needs the pixel measurement ``retreat_row_blank``.
    """
    if any(line.y == 208 and line.spans() for line in screen.menu_rows):
        return False
    if any(line.y == 208 and any(x >= 168 for x, _ in line.spans())
           for line in screen.lines or ()):
        return False
    grey = [line.spans() for line in screen.grey_menu_rows
            if line.y == 208 and line.spans()]
    if grey == [[(176, 'たいきゃく')]]:
        return True
    # Absent must be measured blank: an unread white たいきゃく would
    # otherwise look the same as a defence box (A there is a retreat).
    return not grey and screen.retreat_row_blank is True


def _status_attack_only_egg_battle_menu_rows(screen, hp_rows):
    """A red-status summon box that leaves only the white こうげき selectable.

    g1613 (2026-12-11 00:49) ビビッてる!! has the confusion shape: a complete
    red y176 status row, white y192 こうげき, measured-grey y208 たいきゃく and
    no egg/fierce rows.  Only めをまわしてる was promoted, so this box read as
    a sliding partial menu; the pending kind wiped the knight cursor (192)
    and six ups ended in an indefinite hold.  The shape, not the status
    string, decides (the same ネバネバ drew white/white in g1190 and
    grey/grey in g1546/g1590): a white たいきゃく is the plain combat menu
    (battle_menu_plain_command); a grey or absent (castle defence) たいきゃく
    under the lone white こうげき is this box.  The exact x176 red row and
    こうげき are the settled-box evidence: a sliding box sits further right.
    """
    if screen.battle is not None or not hp_rows:
        return False
    status = screen.red_status_message or ''
    if not _is_status_label(status):
        return False
    if screen.menu_cursor not in (192, 208):
        return False
    return _lone_white_attack_row(screen) and _retreat_row_grey_or_absent(screen)


def _status_locked_grey_command_rows(screen):
    """The grey こうげき/たいきゃく rows of a status-locked right-column box.

    A castle defence box has no たいきゃく row, so a lone grey y192 こうげき
    with nothing at y208 is the same lock one row shorter.
    """
    attack = next((line for line in screen.grey_menu_rows
                   if line.y == 192 and line.spans() == [(176, 'こうげき')]), None)
    if attack is None:
        return []
    retreat = next((line for line in screen.grey_menu_rows
                    if line.y == 208 and line.spans() == [(176, 'たいきゃく')]), None)
    if retreat is not None:
        return [attack, retreat]
    return [attack] if _retreat_row_grey_or_absent(screen) else []


STATUS_ROW_FULL_WIDTH = 8


def _is_status_label(word):
    """A complete status label: it ends in !!, or fills the box without room for it.

    わらいころげてる (g1742) spans all eight glyphs, so the game drops its !!.
    """
    return word.endswith(('!', '！')) or len(word) >= STATUS_ROW_FULL_WIDTH


def _red_status_row(red):
    """The complete red y176 status row, without border/colour noise."""
    for line in red:
        for x, word in line.spans():
            if line.y == 176 and x == 176 and len(word) >= 2 and _is_status_label(word):
                return word
    return ''


def _red_status_message(frame, screen):
    """Read the red status row of a measured right-column command box.

    Two settled shapes share the same red top row: confusion leaves こうげき
    white, while sticky/crying-style status effects leave both こうげき and
    たいきゃく grey.  Reading any complete red y176 row keeps the second
    family general without whitelisting every status string.  The x/geometry
    checks below, not the red text alone, decide whether it is our menu.
    """
    if frame is None or screen.battle is not None:
        return ''
    white_confusion_attack = any(line.y == 192 and line.spans() == [(176, 'こうげき')]
                                 for line in screen.menu_rows)
    grey_locked = bool(_status_locked_grey_command_rows(screen))
    if not (white_confusion_attack or grey_locked):
        return ''
    red = read_lines(frame, predicate=lambda r, g, b: r >= 200 and g <= 120 and b <= 120,
                     rect=(168, 168, 256, 192))
    text = _red_status_row(red)
    if white_confusion_attack:
        # A white こうげき/たいきゃく box with another red label is the plain
        # combat menu already owned by battle_menu_plain_command.  Only the
        # confusion message, or a grey/absent たいきゃく under a lone white
        # こうげき (g1613 ビビッてる!!, castle defence), changes that ownership.
        if 'めをまわしてる' in text:
            return text
        return (text if _lone_white_attack_row(screen) and _retreat_row_grey_or_absent(screen)
                else '')
    return text


def _confusion_red_message(frame, screen):
    text = _red_status_message(frame, screen)
    return text if 'めをまわしてる' in text else ''


def _red_status_menu_evidence(screen, status):
    """Positive evidence that the red row belongs to our right-column menu."""
    if screen.menu_cursor not in (192, 208) or not screen.egg_rows:
        return False
    if 'めをまわしてる' in status:
        return any(line.y == 192 and line.spans() == [(176, 'こうげき')]
                   for line in screen.menu_rows)
    if _lone_white_attack_row(screen) and _retreat_row_grey_or_absent(screen):
        return True
    return bool(_status_locked_grey_command_rows(screen))


def _mono_knight_cursor(frame: Frame, screen: Screen) -> int | None:
    """Row y of the monochrome knight in a red-status summon box, else None.

    せきかしてる!! turns the knight cursor grey, so the colour reader finds
    nothing and the box never settles. Only that box shape is searched, and
    one row must clearly win.
    """
    if screen.menu_cursor is not None or screen.battle is not None or not screen.egg_rows:
        return None
    status = screen.red_status_message or ''
    if not _is_status_label(status):
        return None
    if not ((_lone_white_attack_row(screen) and _retreat_row_grey_or_absent(screen))
            or _status_locked_grey_command_rows(screen)):
        return None
    scores: dict[int, int] = {}
    for line in (*screen.menu_rows, *screen.grey_menu_rows):
        if line.y in MONO_KNIGHT_ROWS:
            scores[line.y] = max(scores.get(line.y, 0), _mono_knight_count(frame, line))
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    if not ranked:
        return None
    best_y, best = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    if best >= MONO_KNIGHT_SPRITE_PIXELS and best >= second * MONO_KNIGHT_LEAD_RATIO:
        return best_y
    return None


def _status_locked_egg_battle_menu_rows(screen, hp_rows):
    """The greyed-out self command box locked by a red status effect.

    Unlike めをまわしてる (whose こうげき stays white), ネバネバ and the
    same-shape status rows disable both command rows.  The rows remain
    non-selectable evidence in ``grey_menu_rows``; the right-column knight
    and the stacked summon HP panel keep enemy boxes and ordinary battle
    panels out of this classification.
    """
    if screen.battle is not None or not hp_rows:
        return False
    status_text = screen.red_status_message or (screen.text or '')
    if ('!' not in status_text and '！' not in status_text
            and not _is_status_label(screen.red_status_message or '')):
        return False
    if screen.menu_cursor not in (192, 208):
        return False
    return bool(_status_locked_grey_command_rows(screen))


def _confused_egg_battle_menu(frame, screen):
    if screen.battle is not None or 'めをまわしてる' not in (screen.text or ''):
        return False
    return _confused_egg_battle_menu_rows(screen, _stacked_hp_rows(frame, screen))


def _partial_egg_battle_menu(frame, screen):
    """A sliding human command box beside the stacked HP column.

    Both shape families are required: the vertical summon-battle HP rows and
    at least one command fragment.  HP rows alone are dialogue/panel evidence,
    and command fragments alone can be the ordinary side-by-side battle box.
    """
    if screen.battle is not None or _confused_egg_battle_menu(frame, screen):
        return False
    rows = screen.menu_rows
    hp_rows = _stacked_hp_rows(frame, screen)
    if _status_attack_only_egg_battle_menu_rows(screen, hp_rows):
        return False
    first = rows[0].spans() if rows else []
    if (rows and rows[0].y > 176 and len(first) == 1 and first[0][0] == 176
            and any(label.startswith(first[0][1]) or first[0][1].startswith(label)
                    for label in EGG_BATTLE_COMMANDS)):
        return bool(hp_rows)
    fragments = [word for line in screen.lines if line.y in (176, 192, 208)
                 for x, word in line.spans() if x > 176 and (len(word) >= 2 or x >= 240)]
    matches = sum(any(label.startswith(word) for label in EGG_BATTLE_COMMANDS)
                  for word in fragments)
    return matches >= 2 and bool(hp_rows)


def _partial_monster_menu(frame, screen):
    if screen.battle is not None:
        return False
    from ...hanjuku_reference import MONSTER_SKILLS
    from .readers import _fold_skill
    # The screen reads もっとはやく!! where the reference has もっとはやく！！
    # (g1075 20:15:33): compare folded, as the settled box does.
    boxes = [[_fold_skill(label) for label in (*skills, 'たまごに')]
             for skills in MONSTER_SKILLS.values()]
    rows = screen.menu_rows
    first = rows[0].spans() if rows else []
    if (rows and rows[0].y > 176 and len(first) == 1 and first[0][0] == 176
            and any(_fold_skill(first[0][1]) in labels[:-1] for labels in boxes)):
        return any(row.y == rows[0].y for row in screen.egg_rows or _egg_rows(frame))
    # Only a box's first letter shows at the right edge when it starts to pan.
    fragments = [_fold_skill(word) for line in screen.lines if line.y in (176, 192, 208)
                 for x, word in line.spans() if x > 176 and (len(word) >= 2 or x >= 240)]
    return any(sum(any(label.startswith(word) for label in labels) for word in fragments) >= 2
               for labels in boxes) and bool(screen.egg_rows or _egg_rows(frame))


def _egg_choice_row(line):
    """The candidate drawn alone at x=176 on this row, or None."""
    from ...hanjuku_reference import egg_monster_key
    spans = line.spans()
    if not spans or spans[0][0] != 176:
        return None
    # あ た し ♥ is drawn with gaps, so its row reads as several words.
    word = spans[0][1] if len(spans) == 1 else ''.join(w for _, w in spans)
    if word.replace(' ', '').rstrip('♥☆') == 'あたし':
        return 'あ た し ♥'
    if len(spans) != 1 or (word != 'ハズレ' and egg_monster_key(word) is None):
        return None
    return word


def egg_choice_rising(screen):
    """The candidate box still sliding up from the bottom edge.

    g1754 2026-12-22 18:30:39: アレス at y=200 and シカルドラゴン at 216, the third
    row below the picture. It read as plain text, whose A took the top row.
    """
    rows = [line for line in screen.menu_rows if line.spans()]
    ys = [line.y for line in rows]
    return (0 < len(rows) <= 3 and ys[0] > 176
            and ys == [ys[0] + 16 * i for i in range(len(ys))]
            and (len(rows) == 3 or ys[-1] + 16 > 216)
            and all(_egg_choice_row(line) for line in rows))


def egg_choice_names(screen):
    """Complete Elabel candidates or slot reels, not skills or HP panels.

    A slot reel can show ハズレ. A single frame does not establish that these
    three rows are selectable; the flow uses the actor's egg type or this
    slot-only label to distinguish stopping a reel from choosing a summon.
    Labels match MONSTER_SKILLS with digits folded (v99) or one of the
    on-screen spellings in EGG_MONSTER_SCREEN_ALIASES (フリージボーイ,
    タマゴキャリー); before that, one such row hid the whole picker.

    Battle/egg HP panels can remain drawn behind the picker while the game
    waits at this menu. The exact x176/y176/192/208 triple is still required;
    background panels do not make those rows a skill menu.
    """
    rows = {line.y: line for line in screen.menu_rows}
    choices = [_egg_choice_row(rows[y]) if y in rows else None for y in (176, 192, 208)]
    return choices if all(choices) else []


def month_confirmation_positions(screen):
    """Both explicit choices in the foreground of a monthly menu.

    The upper menu can retain its hand while the confirmation draws another
    one below it. Do not let the background hand choose the foreground answer.
    """
    choices = [(x, line.y, word) for line in screen.lines if line.y >= 120
               for x, word in line.spans() if word in ('うむッ!', 'いかんッ!')]
    if {word for _, _, word in choices} != {'うむッ!', 'いかんッ!'}:
        return []
    return [(x, y) for x, y, _ in choices]


_HUD_HEADER = re.compile(r'(?:(\d+)わ *)?(\d+)ねん *(\d+)のつき *[+＋]?(\d+)G')
# egg_battle_menu_pending keeps its measured knight cursor like the other
# pending kinds: the static-box accept path (#6575) hands the screen to the
# normal summon owner, which needs that cursor (#6656: without it every
# unknown static box ended in battle_egg_attack_unread_cursor_held).
# docich#7603: canonical battle-foreground kind set shared by the flows.
# #7587/#7591 showed that pending/draw kinds belong to the battle menu owners
# even when no readable `battle` record exists; each flow used to carry its own
# incomplete copy and leaked pending frames into unrelated handlers. Flows with
# intentional extras (month_menu, shop kinds, ...) compose this set with their
# own additions instead of duplicating the battle core.
BATTLE_FOREGROUND_KINDS = frozenset({
    'battle', 'battle_menu', 'battle_menu_pending', 'egg_battle_menu',
    'egg_battle_menu_pending', 'egg_choice_menu', 'monster_menu',
    'monster_menu_pending', 'okunote_menu', 'attack_started',
    'defense_started', 'boss_attack_started', 'field_encounter_started'})

_KNIGHT_MENU_KINDS = frozenset({'battle_menu', 'battle_menu_pending', 'monster_menu', 'monster_menu_pending',
                              'egg_battle_menu_pending',
                              'egg_battle_menu', 'okunote_menu', 'egg_choice_menu', 'card_select'})


def _card_picker_rows(screen):
    # The human in-battle card picker can classify as text (g684/g692).
    # Its exact card labels are real options even without a picker title.
    from ...hanjuku_reference import ALL_CARD_IDS
    return any(x == 176 and line.y in (176, 192, 208) and word in ALL_CARD_IDS
               for line in screen.menu_rows for x, word in line.spans())


def _header(lines):
    """Read one complete HUD row without joining across unknown/blank digits."""
    matches = []
    for line in lines:
        if line.y >= 32:
            continue
        text = line.text
        for match in _HUD_HEADER.finditer(text):
            # A torn leading year/chapter digit cannot become a smaller number.
            if match.start() and text[match.start() - 1] in UNKNOWN + '0123456789':
                continue
            matches.append(match.groups())
    if len(matches) != 1:
        return None
    chapter, year, month, gold = matches[0]
    return {'chapter': int(chapter) if chapter else None,
            'year': int(year), 'month': int(month), 'gold': int(gold)}


def red_curtain_scene(frame: Frame) -> bool:
    """Measured red/pink-lit curtain event/dance-hall backdrop, independent of text."""
    curtain = lambda r, g, b: r > 140 and (
        (r > g * 3 and r > b * 1.5)
        # Music/dance lighting turns the same curtain pink: g749's deep red
        # strips become the measured (248,96,96) stage-light palette.
        or (r >= 224 and 72 <= g <= 128 and 72 <= b <= 128
            and abs(g - b) <= 16 and r >= g * 2))
    dialogue_green = lambda r, g, b: 8 <= r <= 40 and 48 <= g <= 100 and 40 <= b <= 95 and g > r * 1.5
    stage_floor = lambda r, g, b: (
        (r > 120 and 70 <= g <= 160 and b < 90 and r > g > b)
        # The same floor is lit to (248,224,160), with (224,168,104) shadows,
        # while the recruitment dance music plays.
        or (r >= 216 and 152 <= g <= 232 and 88 <= b <= 176 and r > g > b))
    curtains = (frame.fraction((0, 0, 32, 112), curtain) > .25
                and frame.fraction((224, 0, 256, 112), curtain) > .25)
    # owner 2026-12-16: the recruit dance has no lower green dialogue box;
    # its wide brown stage floor is the positive signal. Dark/fade/merchant/
    # month-menu frames have neither the curtains nor this floor.
    return curtains and (
        frame.fraction((18, 150, 236, 207), dialogue_green) > .5
        or frame.fraction((32, 80, 224, 150), stage_floor) > .4)


def parse(frame: Frame, *, phase: str | None = None) -> Screen:
    masks = row_masks(frame, light)
    lines = read_lines(frame, masks=masks)
    text = joined(lines)
    hand = find_hand(frame)
    screen = Screen(lines=lines, hand=hand, text=text)
    screen.frame_sha256 = frame.digest()
    screen.red_curtain_scene = red_curtain_scene(frame)
    screen.header = _header(lines)
    screen.selected = _selected(lines, hand)
    screen.battle = _battle(frame)
    if screen.battle is not None:
        # 召喚メニューのフレームでは _battle() は None (敵側は兵士ではなく
        # 召喚獣なので上書きしない)。読み取りは直近の通常戦闘フレームのもの。
        screen.field_soldiers = _field_soldiers(frame)
        screen.clash_gauges = [g for g in (_clash_gauge(frame, side)
                                           for side in ('enemy', 'ally')) if g]
    screen.menu_rows = _menu_rows(lines)
    box_rows = _box_rows(screen.menu_rows)
    # A defense item box can overlay the summon menu with its egg enabled
    # and its card row disabled. The old background fierce-attack label is
    # still visible above it, so use both foreground rows and their knight,
    # but never add the disabled card to the selectable menu rows.
    if not box_rows and any(r.y in (192, 196) and r.spans() == [(176, 'たまごをつかう')]
                            for r in screen.menu_rows):
        grey = read_lines(frame, predicate=lambda r,g,b: 95 <= min(r,g,b)
                          and max(r,g,b) <= 120 and max(r,g,b)-min(r,g,b) <= 5,
                          rect=(176,176,256,216))
        for y in (192, 196):
            egg = next((r for r in screen.menu_rows if r.y == y
                        and r.spans() == [(176, 'たまごをつかう')]), None)
            card = next((r for r in grey if r.y == y + 16
                         and r.spans() == [(176, 'きりふだ')]), None)
            if egg and card and _menu_cursor(frame, [egg, card]) in (egg.y, card.y):
                box_rows = [egg, card]
                screen.mixed_item_box = True
                break
    if not screen.menu_rows:
        # Measured disabled text is (106,105,106), not white. Keep it out
        # of selectable labels: only use all three exact rows to detect the
        # scrollable human menu, then require its knight cursor as well.
        grey = read_lines(frame, predicate=lambda r,g,b: 95 <= min(r,g,b)
                          and max(r,g,b) <= 120 and max(r,g,b)-min(r,g,b) <= 5,
                          rect=(176,176,256,216))
        screen.grey_menu_rows = grey
        if any(line.y == 192 and line.spans() == [(176, 'こうげき')] for line in grey):
            screen.retreat_row_blank = _right_row_blank(frame)
        screen.hidden_battle_commands = all(
            any(line.y == y and line.spans() == [(176,label)] for line in grey)
            for y,label in _BATTLE_COMMANDS)
        # A castle defense has no たいきゃく row, so its item box is the
        # two-row box one row lower than the three-row human command box
        # (g534 07:51 death frame: y192 たまごをつかう / y208 きりふだ, both
        # disabled grey, knight cursor on y192). The three-row rule above
        # cannot see it and no light row survives, so an open rescue menu
        # read 'unknown' and the bot answered it with a blind A instead of
        # closing it: that menu episode ran 3.8 s while どうし fell
        # 40 -> 22 and the enemy only 57 -> 49.
        box_rows = _box_rows(grey)
        screen.disabled_item_box = bool(box_rows)
    status_rows = _status_locked_grey_command_rows(screen)
    if screen.menu_rows or screen.hidden_battle_commands or screen.disabled_item_box or status_rows:
        cursor_rows = (box_rows or status_rows or
                       ([TextLine(y, ((176, label),)) for y, label in _BATTLE_COMMANDS]
                        if _human_commands(screen) or screen.hidden_battle_commands else screen.menu_rows))
        screen.menu_cursor = _menu_cursor(frame, cursor_rows)
        screen.hidden_battle_commands &= screen.menu_cursor is not None
        screen.disabled_item_box &= screen.menu_cursor is not None
        screen.egg_rows = _egg_rows(frame)
    if not screen.grey_menu_rows and _lone_white_attack_row(screen):
        # A status-limited summon box (めをまわしてる/ビビッてる) keeps こうげき
        # white and greys たいきゃく; that grey row is the only evidence that
        # separates it from the plain white combat menu (g1613).
        screen.grey_menu_rows = _disabled_grey_rows(frame)
        screen.retreat_row_blank = _right_row_blank(frame)
    red_status = _red_status_message(frame, screen)
    if red_status:
        screen.red_status_message = red_status
        if screen.menu_cursor is None:
            mono = _mono_knight_cursor(frame, screen)
            if mono is not None:
                screen.menu_cursor = mono
                screen.menu_cursor_mono = True
        if _red_status_menu_evidence(screen, red_status):
            screen.text = red_status + (screen.text or '')
    screen.egg_battle_menu_drawing = _partial_egg_battle_menu(frame, screen)
    if screen.egg_battle_menu_drawing and not screen.egg_rows:
        screen.egg_rows = _egg_rows(frame)   # the panel names whose box is moving
    screen.monster_menu_drawing = _partial_monster_menu(frame, screen)
    if screen.monster_menu_drawing and not screen.egg_rows:
        screen.egg_rows = _egg_rows(frame)   # the panel names whose box is moving
    command_menu = classify_text(screen) in (_KNIGHT_MENU_KINDS - {'card_select'})
    if phase in (None, 'field', 'field_menu', 'battle_intro', 'event') and not command_menu:
        # Command menus have no map-selection cursor. Their coarse phase can
        # still be 'event'; do not scan the entire battle art for a map G.
        # Sortie/card/castle panels retain their actual background map reads.
        screen.marker = _target_marker(frame)
        screen.cursor = _free_cursor(row_masks(frame, white), frame)
    screen.kind = classify_text(screen)
    if screen.kind == 'password_entry':
        # The right-hand list sits on the green panel: available words are
        # white (248,252,248) and already-used ones grey (120,120,120); the
        # normal light mask misses the grey rows entirely. Read both so the
        # entry order comes from the actual collected order (#5325).
        rows = {}
        grey = set()
        for predicate, is_grey in (
                (lambda r, g, b: min(r, g, b) >= 170, False),
                (lambda r, g, b: 95 <= min(r, g, b) <= 165
                 and max(r, g, b) - min(r, g, b) <= 12, True)):
            for ln in read_lines(frame, predicate=predicate, rect=(160, 15, 252, 145)):
                text = ''.join(w for _, w in ln.spans())
                if text:
                    rows.setdefault(ln.y, text)
                    if is_grey:
                        grey.add(ln.y)
        screen.password_list = sorted(rows.items())
        screen.password_list_grey = grey
    screen.okunote_only_box = _okunote_only_box(frame, screen)
    if screen.kind == 'text':
        screen.prose_attached_marks = attached_mark_cells(
            frame, screen.lines, rect=(24, 135, 232, 176), masks=masks)
    if screen.kind not in _KNIGHT_MENU_KINDS and not _card_picker_rows(screen):
        # Palette pixels beside dialogue words are not a command cursor
        # (g745: the God's dialogue contributed nine knight-colour pixels).
        screen.menu_cursor = None
        screen.menu_cursor_mono = False
    if phase in (None, 'concert') and _priest_sprite(frame):
        from .font import without_attached_marks
        screen.priest_ritual_scene = True
        screen.lines = without_attached_marks(frame, screen.lines, rect=(16, 135, 240, 215))
        if _priest_continue_marker(frame):
            # The measured g1147 dialogue-advance ornament occupies exactly
            # these two bottom tiles. Never discard other unread message ink.
            screen.lines = [TextLine(line.y, tuple(
                (x, ch) for x, ch in line.cells
                if not (line.y == 207 and x in (120, 128) and ch == UNKNOWN)))
                for line in screen.lines]
        # The same sprite remains through the chant and the result dialogue.
        # It is not a menu cursor. Ambiguous/other hands and incomplete text
        # cannot become permission to acknowledge an unread option.
        screen.priest_ritual_dialogue = (
            screen.hand == (116, 82, 137, 96) and _priest_dialogue_body(screen))
        if screen.priest_ritual_dialogue:
            screen.hand = None
            screen.selected = None
    if screen.kind == 'month_menu':
        positions = month_confirmation_positions(screen)
        if positions:
            # Re-evaluate even when the global reader found the upper hand:
            # it is not evidence that a lower confirmation has been selected.
            screen.hand = find_hand(frame, option_positions=positions)
            screen.selected = _selected(lines, screen.hand)
    if screen.kind == 'yes_no' and screen.hand is None:
        # 月イチイベントの中央スプライトは手と同じ橙色系で、全体探索では
        # 手サイズの候補が2つになってしまう。読めた うむッ!/いかんッ! の
        # 位置に揃う唯一の手だけを再探索する（month_menu/summer_bonusと同じ）。
        positions = month_confirmation_positions(screen)
        if positions:
            screen.hand = find_hand(frame, option_positions=positions)
            screen.selected = _selected(lines, screen.hand)
    if screen.kind == 'summer_bonus' and screen.hand is None:
        # An orange event sprite can make the global hand ambiguous. Only a
        # unique whole hand aligned with an actual choice may recover it.
        positions = [(x, line.y) for line in lines for x, word in line.spans()
                     if any(word.startswith(v) for variants in SUMMER_BONUS_CHOICES.values()
                            for v in variants)]
        screen.hand = find_hand(frame, option_positions=positions)
        screen.selected = _selected(lines, screen.hand)
    if screen.kind in ('unknown', 'map_target') and is_world_map(frame):
        # The sortie G on the Y view is the target marker's blue square. With
        # no enemy flag left it is the only blue there once it covers the
        # chapter 3 cave's blue gate, so the open view read as the field
        # target screen and the next Y closed it (g1075 2026-10-29 14:28:16).
        screen.kind = 'world_map'
        screen.marker = None
    if screen.field_soldiers is None and screen.kind == 'battle_menu':
        # 通常戦闘のコマンドメニューでは HP パネルが隠れて _battle() が None
        # になるが、兵士スプライトはフィールドに残る (g713-24401/24407 の
        # たまごをつかうメニューで (6,5)/(6,4)、g749-30774 で (1,4) を実測)。
        # メニュー中の卵・退却判断が最新の兵士数を見られるよう、通常戦闘
        # メニューのフレームでも計測する。卵戦・召喚獣メニューは兵士不在の
        # ため対象外 (egg_battle_menu では _field_soldiers が (None,None) を
        # 返すのも実測で確認済み)。メニュー箱に半分隠れた兵士は fragment/
        # edge 規則でその側が None になり、誤読は採用しない契約を維持する。
        screen.field_soldiers = _field_soldiers(frame)
    if screen.field_soldiers is None and screen.kind == 'monster_menu':
        # 召喚獣メニューでは味方スプライトが兵士パレット外の未知色になりうる。
        # 厳格な両軍計測は通常戦闘専用のままにし、敵将軍側の兵士だけを
        # 独立した未知色で潰れない敵パレット計測から読む。
        skulls_seen: list = []
        screen.field_soldiers = (None, _enemy_field_soldiers(frame, skulls_seen))
        screen.enemy_skull_army = bool(skulls_seen)
    if screen.kind == 'unknown' and screen.battle is None and not screen.text:
        # Defence in depth against a phase misread (the snow field
        # unknown-114efaac read 'battle', so the phase-gated cursor scan
        # above never ran and the field held 'unknown'). Only a screen
        # that reached the end with no battle panel and no text may fall
        # back to the map cursor: a real battle always has _battle(), so
        # it keeps its 'battle' kind and never becomes 'map' here. The
        # world-map check above runs first, so a Y view still wins.
        cursor = _free_cursor(row_masks(frame, white), frame)
        if cursor is not None:
            screen.cursor = cursor
            screen.kind = 'map'
    return screen


WORLD_SEA = (106, 165, 205)
WORLD_BORDER = (57, 40, 16)
WORLD_BACKDROP = (0, 40, 0)
WORLD_SEA_MIN = 1500           # chapter 1/2 views: 2106-2470 sampled sea pixels
# Chapter 3's island fills more of the view: 1519-1526 with the cursor on land
# and 1479 with the gold G over the sea (g1075 2026-10-29 12:11:41). That view
# read 'unknown', the scene-confirm A fired and the target jump landed on the
# sea (5 of 26 jumps in 2 h closed before confirming). Below WORLD_SEA_MIN the
# view still counts when the dark green backdrop beside the gold frame is
# intact: 1008/1008 samples on every Y view of chapters 1-3, at most 10 on any
# other saved frame.
WORLD_SEA_FRAMED_MIN = 1000
WORLD_BACKDROP_MIN = 900       # of 1008 samples
WORLD_BACKDROP_FRAME_ONLY_MIN = 1000   # frame + backdrop alone, no sea colour needed


def _world_backdrop(frame: Frame) -> int:
    return sum(1 for y in range(0, 224, 4) for x in (*range(0, 40, 4), *range(216, 248, 4))
               if frame.pixel(x, y) == WORLD_BACKDROP)


def _near_color(pixel, color, tolerance=2) -> bool:
    """A measured colour, allowing the 16-bit RGB565 capture quantisation.

    The gold frame's measured (57,40,16) becomes (56,40,16) when the core's
    RGB565 pixels are expanded to 8 bits; an exact compare rejected the real
    Y view and every target jump closed after the unknown-frame holds (local
    g1190 2026-11-15, production state resumed with the 1.61 core).
    """
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(pixel, color))


def is_world_map(frame: Frame) -> bool:
    """The Y whole-island view: open sea inside the gold frame (measured 2026-09-28)."""
    if not _near_color(frame.pixel(128, 10), WORLD_BORDER):
        return False
    sea = sum(1 for x in range(60, 200, 2) for y in range(60, 180, 2) if frame.pixel(x, y) == WORLD_SEA)
    if sea >= WORLD_SEA_MIN:
        return True
    backdrop = _world_backdrop(frame)
    if sea >= WORLD_SEA_FRAMED_MIN and backdrop >= WORLD_BACKDROP_MIN:
        return True
    # Chapter 6 paints the sea grey-green, so no pixel is WORLD_SEA at all
    # (g1133 2026-11-04 22:23: 0 sampled; every jump closed as 'unknown' and
    # the owners were never read). The gold frame plus the intact dark green
    # backdrop identify the view on their own: 1008/1008 on every saved Y view
    # and under 10 on every other saved frame.
    return backdrop >= WORLD_BACKDROP_FRAME_ONLY_MIN


# 月イチイベント「8月バカンス」(odoru7094 のイベントデータと gcgx event.html
# が一致)。バカンス→兵士が半減、ボーナス→お金が半減、まとめて解雇→何も
# ならないか兵士が全員いなくなる。画面実測は保存されていないので、正典の
# 表記とそのひらがな読みを候補にし、2つとも読めた時だけこの画面と断定する。
SUMMER_BONUS_CHOICES = {
    'vacation': ('バカンス', 'ばかんす'),
    'bonus': ('ボーナス', 'ぼーなす', 'ぼなす', 'ぼーナス'),
    'discharge': ('まとめて解雇', 'まとめてかいこ', 'まとめてかいほう'),
}


def summer_bonus_seen(text: str) -> bool:
    """The 8月バカンス prompt: both outcome options legible, no more."""
    flat = text.replace(' ', '')
    return any(v in flat for v in SUMMER_BONUS_CHOICES['vacation']) and \
        any(v in flat for v in SUMMER_BONUS_CHOICES['bonus'])


def resume_battle_menu_panel(s: Screen) -> bool:
    """A chapterless disabled human parent menu, never an Okunote list."""
    return (s.kind == 'battle_menu' and s.header is None and s.battle is None
            and type(s.menu_cursor) is int and s.menu_cursor in (176, 192, 208, 196, 212)
            and (s.hidden_battle_commands or s.disabled_item_box))


def card_select_header(lines) -> bool:
    """Structured きりふだセレクト header, tolerating unknown static glyphs.

    The header is a fixed label at y=31/x=136. Live OCR can lose the middle
    glyphs (measured 2026-12-11: セレクト read as セ��ト ); those are unknown
    tiles in a static label, not evidence that the panel is something else.
    Positions, the surrounding glyphs and the remaining-pick digit stay exact.
    """
    cells = tuple(sorted((x, ch) for line in lines if line.y == 31
                         for x, ch in line.cells if 136 <= x < 256))
    if not cells:
        return False
    expected = tuple((136 + 8*i, ch) for i, ch in enumerate('きりふだセレクト'))
    static = tuple(c for c in cells if c[0] < 208)
    if len(static) != len(expected) or any(
            x != expected_x or (ch != expected_ch and ch != UNKNOWN)
            for (x, ch), (expected_x, expected_ch) in zip(static, expected)):
        return False
    suffix = tuple(c for c in cells if c[0] >= 208)
    return (len(suffix) == 4 and suffix[0] == (208, 'あ') and suffix[1] == (216, 'と')
            and suffix[2][0] == 224 and suffix[2][1] in '0123'
            and suffix[3] == (232, 'こ'))


def resume_sortie_panel(s: Screen) -> bool:
    """A measured HUD-less sortie menu can be cancelled without knowing chapter."""
    rows = {line.y: line for line in s.lines}
    if 31 not in rows or rows[31].span(80, 128) != 'しょうぐん':
        return False
    if s.kind == 'card_select':
        return re.fullmatch(r'きりふだセレクト あと[0-3]こ', rows[31].span(136, 240)) is not None
    return (s.kind in {'sortie_confirm', 'yes_no', 'text', 'unknown'}
            and 47 in rows and rows[47].span(136, 176) == 'きりふだ'
            and 111 in rows and rows[111].span(160, 200) == 'うむッ!'
            and 127 in rows and rows[127].span(160, 208) == 'いかんッ!')


def _active_castle_menu_rows(s: Screen) -> bool:
    """The two-row castle menu with its hand, tolerant of one unread glyph.

    The menu's rows have fixed positions (x=64, y=31/47). A castle-status
    panel can keep those rows visible behind it, but then the menu has no
    hand; a fort menu has the same first row and a different second row. This
    helper therefore requires both the active hand and both fixed row
    fragments, while allowing the final き (or other isolated tiles) to be
    the unreadable glyph measured in production.
    """
    if not s.hand:
        return False
    x0, y0, _x1, _y1 = s.hand
    row = y0 + 6
    if not (39 <= x0 <= 46 and row in (31, 47)):
        return False
    rows = {line.y: line for line in s.lines}
    first = rows.get(31).span(64, 112).replace(UNKNOWN, '').replace(' ', '') if rows.get(31) else ''
    second = rows.get(47).span(64, 120).replace(UNKNOWN, '').replace(' ', '') if rows.get(47) else ''
    return first.startswith('しゅつ') and second.startswith('ステータ')


def classify_text(s: Screen) -> str:
    t = s.text
    from .starter_view import kind as starter_kind
    starter = starter_kind(s)
    if starter:
        return starter
    if t in ('いばらのとうをとりまいていたすべてのいばらがしょうめつしました!',
             'いばらとともにけっかいもしょうめつしたようです!'):
        return 'barrier_removed'
    if 'なまえのかきとり' in t:
        return 'name_entry'
    if 'パスワードヲ' in t.replace(' ', '') and 'ジュンバンニ' in t:
        # #4564: オヴァリウム入城パスワード入力。リスト+3x3グリッド画面で
        # shop 系に誤分類されると B 連打で 300 秒停止する。
        return 'password_entry'
    if 'パスワードヲ' in t and 'イレテクダサイ' in t:
        # Chapter clear: the word list on the right is entered in the story's
        # order (g1190 2026-11-18 62-2: the bot pressed B there for 20 minutes).
        return 'password_entry'
    if 'きりふだセレクト' in t or card_select_header(s.lines):
        return 'card_select'
    if 'しょうぐん' in t and 'かいこに' in t:
        # Debt forces「どのしょうぐんをかいこに?」on a green list panel
        # that classify() calls shop; B there is ignored (g358: 2700 B).
        return 'discharge_menu'
    if 'しゅつげきしますか' in t:
        return 'sortie_confirm'
    if 'みせじまい' in t:
        return 'shop_exit_confirm'
    if 'おいくつ' in t:
        return 'shop_quantity_prompt'
    if 'よろしいでっか' in t or 'なりまんな' in t:
        return 'shop_quantity'
    if 'かいあたえ' in t or 'ほしいな' in t or 'だからなんかかって' in t:
        return 'gift_request'
    # A partly unread request must not turn the unique bijin item menu into
    # the merchant's three-price shop list. Require the entire fixed set.
    gift_rows = [''.join(word for x, word in line.spans() if x >= 144)
                 for line in s.lines]
    gifts = [word for word in gift_rows if PRICE.fullmatch(word)]
    if len(gifts) == 3 and set(gifts) == {'こうすい100G', 'くるま200G', 'いえ500G'}:
        return 'gift_request'
    if summer_bonus_seen(t):
        # 8月の月イチイベント (odoru7094 / gcgx event.html)。3択だが片方が
        # 常に非選択なので yes_no とは別。free map cursor より先に見る。
        return 'summer_bonus'
    if sum(1 for line in s.lines if PRICE.match(''.join(line.words(120, 256)))) >= 3:
        return 'shop_list'
    if 'しょうにん' in t and 'おしまい' in t:
        # The information menu can cover only part of the monthly menu. Its
        # own distinctive labels prove the foreground; background monthly
        # labels must not keep the roster route waiting for it to open.
        if 'ステータス' in t and 'システム' in t:
            return 'main_menu'
        return 'month_menu'
    # おどす is also a summoned monster's skill: a たまごに もどれ row makes it
    # our monster's turn (g401 21:58: read as okunote, held 300 s, stalled).
    if s.menu_cursor is not None and any(
            word in OKUNOTE_CHOICES for line in s.menu_rows for _,word in line.spans()) and not any(
            'もどれ' in r.known.replace(' ', '') for r in s.menu_rows):
        return 'okunote_menu'
    if egg_choice_names(s) or egg_choice_rising(s):
        return 'egg_choice_menu'
    if (s.egg_rows and any(r.spans() == [(176, 'もうこうげき')] for r in s.menu_rows)
            and any(r.spans() == [(176, 'おくのて')] for r in s.menu_rows)):
        # 卵戦コマンド箱を1行下へスクロールした表示: 灰色のたまごをつかうの下に
        # おくのてが見える。おくのてだけの救済メニューや敵将軍の左箱 (x40) と
        # 誤認しないよう、両行が自軍の箱位置 x176 のときだけ認める (v362)。
        return 'egg_battle_menu'
    if s.mixed_item_box and s.egg_rows:
        # g1190 2026-11-18 04:55-07:25: a castle-defence summon battle shows the
        # egg-battle box (もうこうげき / たまごをつかう / grey きりふだ) over the
        # live monster panel. The pixel read sets mixed_item_box, which used to
        # fall through to battle_menu here -- before the egg rules below could
        # run -- so a generic A hit the grey row for 2.5 h. The stacked ally and
        # enemy HP rows (egg_rows) prove a summon turn, not a kit-read box with
        # no monster (the #4456 defense box keeps its battle_menu owner). Route
        # it to the egg battle owner, which already nudges an unread cursor up.
        return 'egg_battle_menu'
    if _confused_egg_battle_menu_rows(s, s.egg_rows):
        return 'egg_battle_menu'
    if _status_attack_only_egg_battle_menu_rows(s, s.egg_rows):
        return 'egg_battle_menu'
    if _status_locked_egg_battle_menu_rows(s, s.egg_rows):
        return 'egg_battle_menu'
    if _human_commands(s) or s.hidden_battle_commands or s.disabled_item_box or s.mixed_item_box:
        return 'battle_menu'
    if _partial_human_commands(s):
        return 'battle_menu_pending'
    if 'たまごをつかう' in t and 'たいきゃく' in t:
        return 'battle_menu'
    if 'きりふだ' in t and 'たいきゃく' in t and any('たいきゃく' in r.known.replace(' ', '') for r in s.menu_rows):
        # A general whose egg is spent draws たまごをつかう greyed out, so it
        # is not read; the cursor still starts on it. As text, legacy A hit
        # the dead row forever (g389 16:48, フットバース due at ガルバンゾー 18).
        return 'battle_menu'
    if 'こうげき' in t and 'もうこうげき' in t and 'たまごをつかう' in t:
        return 'egg_battle_menu'
    if 'こうげき' in t and 'もうこうげき' in t and any(
            'もうこうげき' in r.known.replace(' ', '') for r in s.menu_rows):
        # The same spent-egg greying as the きりふだ/たいきゃく fallback above:
        # たまごをつかう drops out of OCR and this panel otherwise falls to
        # kind 'text' with no cursor, holding the bot forever (viewer report
        # 2026-09-28: 持ってないタマゴを使おうとして止まっている).
        return 'egg_battle_menu'
    if 'たまごに' in t and 'もどれ' in t and any('もどれ' in r.known.replace(' ', '') for r in s.menu_rows):
        # Our summoned monster's own turn: the option box with たまごに もどれ.
        return 'monster_menu'
    if s.egg_battle_menu_drawing:
        return 'egg_battle_menu_pending'
    if s.monster_menu_drawing:
        return 'monster_menu_pending'
    if _active_castle_menu_rows(s):
        return 'castle_menu'
    if 'しゅつげき' in t and 'ステータス' in t:
        # The general list opens beside the castle menu; its hand is right of it.
        if s.hand and s.hand[0] > 100:
            return 'general_list'
        # An empty list draws「しょうぐんはおりません……」and no hand cursor.
        # Without this the screen is misread as castle_menu and menu_to() never
        # moves (no hand), so the bot plans zero actions forever (g340 stall).
        if 'おりません' in t:
            return 'general_list'
        return 'castle_menu'
    if re.fullmatch(r'[^\ufffd\s]+しょうぐんがボスじょうにせめこんだ!!', t):
        return 'boss_attack_started'
    if re.fullmatch(r'[^\ufffd\s]+しょうぐんがてきとそうぐうしました!!', t):
        return 'field_encounter_started'
    if 'のりこんだ' in t:
        return 'attack_started'
    if 'せめこまれ' in t:
        return 'defense_started'
    if 'けっかいで' in t:
        return 'sealed_castle'
    if 'じょう' in t and 'しゅうにゅう' in t and 'しょうぐん' in t:
        return 'castle_info'
    if _field_card_list_panel(s):
        # The list keeps the X menu's own labels on the right, so the main
        # menu rule below would claim it and the generic panel close would
        # press B. The hand-less left rows plus the footer prove the list.
        return 'field_card_list'
    if 'ステータス' in t and 'システム' in t:
        return 'main_menu'
    if s.battle:
        return 'battle'
    # These panels can leave the map's white bracket visible behind them.
    # They still own the foreground: calling the named status a map discards
    # its recall owner before it can read the person and close with B.
    # A partial sortie question can retain this same status panel. Its two
    # readable answers must keep the existing confirmation/backout dispatch.
    if not ('うむッ' in t and 'いかんッ' in t):
        if all(word in t for word in ('いどう', 'ステータス', 'キャンプ', 'きかん')):
            return 'text'
        for x, y in ((24, 39), (16, 31)):
            title = next((row for row in s.lines if row.y == y), None)
            hp = next((row for row in s.lines if row.y == y + 16), None)
            if (title and title.span(x + 64, x + 112) == 'しょうぐん'
                    and hp and hp.span(x, x + 16) == 'HP'):
                return 'text'
    if s.marker:
        return 'map_target'
    if s.cursor:
        return 'map'
    if 'うむッ' in t and 'いかんッ' in t:
        return 'yes_no'
    if t:
        return 'text'
    return 'unknown'


def egg_chant_line(screen: Screen) -> bool:
    """「ほんだららった へんだららった どんがらがった ふん♪ ふん♪」, alone in its box.

    The same chant plays when either side summons an egg monster and in the
    monthly egg ritual. It is long, it loops, and it offers no choice.
    """
    if screen.kind != 'text' or not screen.text:
        return False
    body = ''.join(line.span(16, 240).replace(' ', '') for line in screen.lines
                   if 135 <= line.y <= 215)
    return (any(word in body for word in ('ほんだらら', 'へんだらら', 'どんがらがった'))
            and not any(word in body for word in ('うむッ', 'いかんッ', '?', '？')))


def egg_ritual_recitation_panel(screen: Screen) -> bool:
    """The measured g731 Namaste recital, including its false hand sprite."""
    header = screen.header or {}
    if (screen.kind != 'text' or screen.battle is not None or screen.egg_rows
            or screen.hand not in (None, (116, 82, 137, 96))
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or header['year'] < 1 or not 1 <= header['month'] <= 12 or header['gold'] < 0):
        return False
    rows = [(line.y, line.spans()) for line in screen.lines if line.y >= 31 and line.spans()]
    body = ''.join(line.span(24, 232).replace(' ', '') for line in screen.lines
                   if 135 <= line.y <= 215)
    return rows == [(151, [(24, '「ナマステ!')])] and body == '「ナマステ!'


def _priest_sprite(frame: Frame) -> bool:
    """Measured g731/g739/g1147 priest art, tolerant of capture colour drift."""
    if (frame.width, frame.height) != (256, 224):
        return False
    palette = {
        'tan': (189, 133, 65), 'dark': (32, 32, 32),
        'orange': (205, 105, 24), 'brown': (139, 56, 0),
        'light': (189, 189, 189), 'mid': (106, 105, 106),
    }
    counts = dict.fromkeys(palette, 0)
    for y in range(80, 104):
        for x in range(108, 148):
            pixel = tuple(frame.pixel(x, y))
            for name, expected in palette.items():
                if sum((pixel[i] - expected[i]) ** 2 for i in range(3)) <= 27:
                    counts[name] += 1
                    break
    # Exact sprite hashes covered two captures, but the live feed drifts by
    # one RGB step even when the art is unchanged. These counts keep the
    # priest's rare dark/orange/brown shape while excluding merchants and
    # other red-curtain event sprites.
    return (450 <= counts['tan'] <= 570 and counts['dark'] >= 180
            and counts['orange'] >= 45 and counts['brown'] >= 35
            and counts['light'] >= 20 and counts['mid'] >= 12)


def _priest_continue_marker(frame: Frame) -> bool:
    """The bottom-centre triangular continue ornament, tolerant of colour drift."""
    if (frame.width, frame.height) != (256, 224):
        return False
    core = set()
    for y, x0, x1 in ((211, 124, 131), (212, 125, 130), (213, 126, 129), (214, 127, 128)):
        core.update((x, y) for x in range(x0, x1))
    def marker_white(x, y):
        r, g, b = frame.pixel(x, y)
        return min(r, g, b) >= 220 and max(r, g, b) - min(r, g, b) <= 24
    hits = sum(1 for x, y in core if marker_white(x, y))
    extra = sum(1 for y in range(207, 215) for x in range(120, 136)
                if (x, y) not in core and marker_white(x, y))
    return hits >= 12 and extra <= 4


def _priest_dialogue_body(screen: Screen) -> bool:
    header = screen.header or {}
    if (screen.kind != 'text' or screen.battle is not None or screen.egg_rows
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or header['year'] < 1 or not 1 <= header['month'] <= 12 or header['gold'] < 0):
        return False
    body = ''.join(line.span(16, 240).replace(' ', '') for line in screen.lines
                   if 135 <= line.y <= 215)
    return (bool(body) and UNKNOWN not in body and '?' not in body and '？' not in body
            and not any(word in body for word in ('うむッ', 'いかんッ', 'よろしい', 'かかります'))
            and re.search(r'[0-9]+[GＧg]', body) is None
            and not any(line.spans() for line in screen.lines if 31 <= line.y < 127))


def resume_egg_ritual_panel(screen: Screen) -> bool:
    """Measured g725 priest preparation; never infer chapter or payment."""
    header = screen.header or {}
    if (screen.kind != 'text' or screen.hand is not None
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or header['year'] < 1 or not 1 <= header['month'] <= 12 or header['gold'] < 0):
        return False
    if screen.priest_ritual_scene:
        return screen.priest_ritual_dialogue and _priest_dialogue_body(screen)
    if egg_ritual_recitation_panel(screen):
        return True  # bounded foreground only; no chapter/payment/quantity
    rows = [(x, line.y, word) for line in screen.lines for x, word in line.spans()]
    body = ''.join(line.known.replace(' ', '') for line in screen.lines if line.y >= 175)
    return (rows.count((32, 47, 'ぜんかいふく')) == 1
            and (136, 79, 'たまごのかいふく') in rows
            and body == 'それではぎしきのじゅんびをいたしましょう!')

