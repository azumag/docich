"""Chart data for the deterministic Hanjuku bot.

Source: azumag/hanjuku-sfc-speedrun ``charts/1.md``–``12.md`` and
``overview.md``, plus gamecentergx castle/boss tables (gcgx). Castle
coordinates are map-cursor cells measured in an isolated emulator from each
castle's roof anchor; they are chart facts, not live RAM reads. The hero is
the name the bot enters (``HERO``).

Chapter 1 and 2 coordinates are measured. Chapters 3–12 ship with empty
static ``CASTLES`` plus a source-derived ``CASTLES_APPROX`` seed table. A
scoped policy call may expose that table only while ``approx_map`` is enabled;
the values are approximate (public 130x130 flag bboxes, not native cursor
cells) and are always overridden by measured entries. A scoped policy call may
also add named native observations from that run's ``map_registration``;
public source pixels remain search hints. Orders activate only when both
endpoints have coordinates. See ``docs/hanjuku_map_registration.md`` for the
evidence and remaining gates.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import os
import re

from . import hanjuku_map_sources as map_sources
from .hanjuku.identity import run_identity

MAP_SCHEMA = 1
_MAP_DIGEST = re.compile(r'[0-9a-f]{64}\Z')

_MAP_MEMORY = ContextVar('hanjuku_map_memory', default=None)
_MAP_APPROX = ContextVar('hanjuku_map_approx', default=False)


@contextmanager
def map_context(memory, *, approx=False):
    """Expose one run's map, and optionally the source seed, per call/thread."""
    token = _MAP_MEMORY.set(memory)
    approx_token = _MAP_APPROX.set(bool(approx))
    try:
        yield
    finally:
        _MAP_MEMORY.reset(token)
        _MAP_APPROX.reset(approx_token)


def approximate_map() -> bool:
    """Whether the current policy call may use the source seed table."""
    return bool(_MAP_APPROX.get())


def approx_chapter(chapter) -> bool:
    """Whether ``chapter`` navigates on the source seed table.

    A measured chapter leaves ``CASTLES_APPROX`` (chapter 3 since
    2026-10-28), so ``approx_map`` alone does not say which table a chapter
    runs on. The seed-localization fallback in ``flows.map`` is only for
    chapters that are still on the seed.
    """
    return chapter in CASTLES_APPROX

HERO = 'どうし'

# Optional chapter-specific role overrides; no fixed total headcount.
RECRUITMENT_BY_CHAPTER: dict[int, dict[str, int]] = {}

# Map-cursor cells that select each castle (top-left of the 16x16 cursor).
# Filled per chapter by measurement; empty dict means the chapter is gated.
# Keys are the game's own on-screen castle names, every chapter including 1.
CASTLES: dict[int, dict[str, tuple[int, int]]] = {
    1: {
        'アルマムーン': (731, 805),
        'キカンドン': (567, 725),
        'ナキューメラ': (711, 645),
        'ジョンリギ': (551, 574),
        'ゴーメン': (295, 606),
        'スペンソニア': (391, 382),
        'カストーラ': (599, 382),
        'けっかい': (265, 270),
    },
    # Measured 2026-09-28 in the isolated emulator from a g421 chapter 2
    # savestate: Y jump to each flag, cursor walked onto the roof, A showed
    # the castle's name (castle_info). Cells use the same Y frame as chapter 1
    # (Y cursor = cell/8 + (63, 47.5)). The boss cell was measured separately
    # 2026-10-12 from g700 after all ordinary castles had been captured: Y
    # ring (128, 72.5) lands on the tower; A repeatedly opens its unique
    # water-receded castle description, while an off-tower control does not.
    2: {
        'アルマムーン': (522, 847),
        'アウスパジア': (298, 291),
        'スペランザ': (646, 355),
        'ウラノポリス': (274, 488),
        'ドミノーラ': (486, 495),
        'グロン': (762, 479),
        'フーリック': (358, 712),
        'ハドリバーグ': (742, 732),
        'ボス': (520, 200),
    },
    # Measured 2026-10-28 in the isolated libretro probe from the g1067
    # chapter 3 savestate (9ねん1のつき): Y jump to each flag (Y cursor =
    # cell/8 + (63, 47.5), always landing at screen (130, 125)), cursor walked
    # onto the nearest roof, A showed the castle's own name in its status or
    # castle menu for all nine. The boss castle is the tall building under
    # the skull the live g1075 Y view draws in the island's north-west once
    # every ordinary castle is captured (grey skull view 101-107 x 64-69; the
    # wiki castle diagram puts ❾完熟プリンス城 in that top row). A Y jump
    # aimed at the skull centre (104, 66.5) (v293, 14:56:18 JST, G read at
    # (104.5, 66.5)) left the field marker 6 px right of the building (cursor
    # centre (138, 123), building 98-125 x 82-142), and アポロン camped there
    # instead of entering. The cell moves by the measured gap to the building
    # centre (111.5, 112): -26.5, -11 px, so the Y aim is (101.25, 65.125).
    # The first cell, (596, 640), was the cave inside the cliff ring (GCGX:
    # the black ring around the cave is cliff). Production is read-only, so
    # no A press confirmed the name.
    3: {
        'アルマムーン': (710, 144),
        'グリン': (852, 320),
        'コラダイン': (661, 409),
        'イーピヨル': (773, 649),
        'ドンダム': (568, 832),
        'メガパタ': (456, 656),
        'パタゴーヌ': (341, 425),
        'アバロン': (229, 729),
        'リグア': (133, 281),
        'ボス': (306, 141),
    },
    # 4–12: from the source flag table below (``SOURCE_CHAPTERS``).
}

# Public-source seed for chapters 3–12. The 8x + (1,3) model is approximate:
# measured chapters 1/2 show residuals up to 6 px in x and 8 px in y. These
# cells are never treated as measured and never include a boss: the source
# catalog has boss names but no boss coordinates, and chapters 4/9 need
# special handling. ``approx_map`` exposes them for navigation; a measured
# CASTLES entry always wins, and map registration remains the authority for
# exact cells.
SOURCE_APPROX_CHAPTERS = frozenset(range(4, 13))   # 3 is measured
CASTLES_APPROX: dict[int, dict[str, tuple[int, int]]] = {
    chapter: {name: (8 * (left + 1), 8 * (top + 3))
              for name, (left, top) in map_sources.SOURCE_CASTLES[chapter].items()}
    for chapter in SOURCE_APPROX_CHAPTERS
}

# Chapters 4–12 come from the GCGX flag table. Its flag top-left is the
# game's own castle tile + (2, 1): the WRAM castle records at 0x1700
# ([id, x, y, ...], 16 bytes, x/y in 8 px tiles; isolated probe savestates
# 2026-10-28) match all 24 ordinary castles of chapters 1–3 exactly. The
# CASTLES_APPROX cell 8*(flag + (1, 3)) is within 8 px of every probe-measured
# ordinary cell except chapter 3's large home castle (16 px); a Y jump lands
# on the cell and the last pixels are walked onto the roof. Single-site boss
# flags use the same anchor as approximate cells below; measured boss cells
# still win, chapter 4 has four sites and chapter 9's boss moves.
SOURCE_CHAPTERS = frozenset(range(4, 13))
for _chapter in sorted(SOURCE_CHAPTERS):
    CASTLES[_chapter] = dict(CASTLES_APPROX[_chapter])
del _chapter

# Chapter 4's 四季王 sites, read 2026-10-30 07:44:16 JST from the live g1075 Y
# view with every ordinary castle ours (owner: register them). The four
# corner skulls are chapter 3's boss skull sprite pixel for pixel, at
# (-20, -2), (+72, -2), (-22, +94) and (+74, +96) view px from it. Chapter
# 3's cell (306, 141) put the marker on the building under its skull (v295),
# so each site takes that cell plus 8x its skull's offset. Production is
# read-only: no march has entered a site through these cells yet.
SEASON_SITE_CELLS = {
    '四季王城(北西)': (146, 125),
    '四季王城(北東)': (882, 125),
    '四季王城(南西)': (130, 893),
    '四季王城(南東)': (898, 909),
}
CASTLES[4].update(SEASON_SITE_CELLS)

# Chapter 5's 完熟大魔城 (the castle spawns only after every ordinary castle
# is ours; GCGX: 全ての城を制圧すると完熟大魔城が出現する). The 2026-11-02
# value (758, 300) took the Y-view skull centre (159, 82.5) for the castle
# and used the flag offset (64.3, 45.0). On 2026-11-04 the live g1133 run
# marched generals at that cell and they camped just south-east of the
# building (owner report 16:2x JST: the marker lands slightly bottom-right of
# the boss castle and never enters). The chapter 5 WRAM castle records
# (0x1700, 16-byte [id, x, y, ...], 8 px tiles; read 2026-11-04 from the g1133
# chapter 5 savestate) list the eleven ordinary castles as ids 31-41 and the
# boss as id 231 at tile (90, 32). Ordinary field cells sit at the record tile
# + (3, 4) - the flag/skull anchor measured for chapters 1-3 - so the boss
# cell is 8 * ((90, 32) + (3, 4)) = (744, 288). The skull sprite itself is
# drawn about (4.5, 5.5) view px below-right of its record, which is why the
# skull centre overshoots; the older (746, 271) sat above the building and
# camped north-west.
# owner 2026-11-29: the minimap shows the chapter 5 boss cell about one tile
# (8 units) below the march dot, while the ordinary castles sit on their dots,
# so Y moves 288 -> 280. X stays 744: (746, 271) camped north-west before.
DEMON_CASTLE_CELLS = {5: {'ボス': (744, 280)}}
for _chapter, _cells in DEMON_CASTLE_CELLS.items():
    CASTLES[_chapter].update(_cells)
del _chapter, _cells

# Chapter 6's 完熟秘密基地 also spawns only after every ordinary castle is
# ours (GCGX 06: 全ての城を制圧すると完熟秘密基地が出現する; a fan board puts
# it at the centre of the upper-right forest). Without a cell the mechanical
# planner has no boss target at chapter end and next_order() returns None
# forever (g1133 simulation 2026-11-05: all twelve castles ours -> {}).
# The 22:23 g1133 Y view measures that forest centre at (166.5, 68.0) with the
# chapter offset (64.3, 45.0), which is the chart cell (818, 184). The cell is
# not the forest centre any more: the only march measured to enter (v449,
# 2026-11-05, ブリオッシュ) aimed one tile east of it, at the (+64, 0)
# candidate (882, 184). That march reached the base by crossing it, which
# only a western approach does; from the eastern or southern castles the
# same aim camps beside the base without entering (owner 2026-12-17:
# 「アルマムーンからだと入場できるが、ほかの城からだとよこぎらないから入場できなさそう」).
# The aim therefore sits on the building anchor itself. By the conversion
# that reproduces every WRAM tile read so far (chapters 1-3 ordinary
# castles and the chapter 5/12 bosses, 48 records) the GCGX boss flag
# (102, 19) is the game tile (100, 18), whose anchor 8 * (tile + (3, 4))
# gives X=824 (anchor Y=176; see below). Y stays 184, the Y-view forest
# centre and the measured-entry Y: the one-step-up corrections to 176
# (2026-11-29, 2026-12-17 in #7205) came from minimap eyeballing, and the
# owner watched live アルマムーン sorties pass north of the base at Y=176
# (2026-12-17: 「アルマムーンからの出撃の座標は上すぎる」). Chapter 5
# likewise keeps its WRAM X with the owner's Y step ((744, 288) -> (744,
# 280)). A chapter-6 WRAM read or offline entry sweep remains the way to
# replace this further.
# The cell therefore takes neither probes nor a skull override (below).
# A boss cell that never accepts an army is probed one tile at a time (v403).
# 1 tile = 8 px = 64 chart units. The first candidate is the chart cell itself.
# Chapters 7, 8 and 11 use the source map's boss flag (the same
# approximation class as their ordinary castles), so a miss there would
# otherwise re-send the same cell until the chapter can never end. Chapter
# 10's cell is a Y-map measurement that keeps its probes. Chapters 5 and 12
# have WRAM-measured cells and chapter 6's cell is the v449 measured entry
# aim (chapter 12's entry also measured offline, see CH12_TEMPLE_CELLS);
# chapter 9's boss moves,
# so none of them carries probes: a probe ring rotates boss waves onto cells
# beside a known entry, and a wave that crosses the building on its way
# there pins that off-entry cell for the whole chapter (chapter 12,
# 2026-12-15: every wave aimed at the pinned [482, 253] and camped).
BOSS_PROBE_CHAPTERS = (7, 8, 10, 11)
# A source-map estimate can be off by one or two castle tiles, so the first
# ring is fine (2 tiles) and the coarse 8-tile ring follows. The old order
# jumped straight to 8 tiles, which never lands on a neighbouring tile: a
# two-tile error would have missed every candidate.
BOSS_CELL_PROBES = {chapter: ((0, 0),
                              (16, 0), (-16, 0), (0, 16), (0, -16),
                              (16, 16), (-16, 16), (16, -16), (-16, -16),
                              (64, 0), (-64, 0), (0, 64), (0, -64))
                    for chapter in BOSS_PROBE_CHAPTERS}


def boss_probe_cell(chapter, name, index=0):
    """The cell to aim at for ``name``: the chart cell or its probe candidate."""
    cell = castles(chapter).get(name)
    probes = BOSS_CELL_PROBES.get(chapter)
    if cell is None or not probes or not is_boss_castle(name):
        return cell
    dx, dy = probes[min(max(int(index or 0), 0), len(probes) - 1)]
    return (cell[0] + dx, cell[1] + dy)


def _probe_chapter(mem):
    """Whether ``mem``'s chapter still probes its boss cell.

    A pin stored while the chapter probed (a hot-loaded run keeps its policy
    across versions) must not outlive the probe list: chapter 12's stale
    ``boss_probe_confirmed_cell`` [482, 253] would otherwise keep every boss
    wave on the camp west of the temple after its measured cell shipped.
    """
    chapter = mem.get('chapter')
    return type(chapter) is int and bool(BOSS_CELL_PROBES.get(chapter))


def confirmed_boss_probe(mem):
    """The probe index a measured boss entry fixed for this chapter, or None.

    Index 0 is a valid confirmation, so callers must compare with ``None``.
    A chapter without a probe list never has a confirmed candidate.
    """
    if not _probe_chapter(mem):
        return None
    value = mem.get('boss_probe_confirmed')
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def confirmed_boss_probe_cell(mem):
    """The absolute entry cell fixed with ``boss_probe_confirmed``, or None.

    The boss's Y-view base cell can be measured again after a sortie starts.
    The confirmed entry therefore carries its own absolute cell instead of
    reinterpreting the probe index against whichever base is current later.
    A chapter without a probe list never has a confirmed cell.
    """
    if not _probe_chapter(mem):
        return None
    value = mem.get('boss_probe_confirmed_cell')
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(item) is int for item in value)):
        return (value[0], value[1])
    return None


SECRET_BASE_CELLS = {6: {'ボス': (824, 184)}}
for _chapter, _cells in SECRET_BASE_CELLS.items():
    CASTLES[_chapter].update(_cells)
del _chapter, _cells

# Chapter 12's 完熟神殿, measured 2026-12-15 on the production g1639 save:
# - WRAM 0x1700 lists the eleven ordinary castles as ids 106-116 and the boss
#   as id 238 at tile (60, 30). 8 * (tile + (3, 4)) reproduces all eleven
#   ordinary chart cells exactly, and gives (504, 272) for the temple.
# - Offline sorties from the camp just west of the temple (~(484, 256)),
#   picked on the Y view: (492..508, 256..288) all entered within 4 s
#   (「カシューしょうぐんがボスじょうにせめこんだ!!」), (484, 256) and (500, 296)
#   did not. (504, 272) sits inside that entering block; the Y jump lands on
#   (500, 272) or (508, 272), both measured entries.
# Production had been aiming elsewhere: the Y-view skull reading [498, 253]
# replaced the chart cell (the chapter-3 skull anchor is (-6, -19) off here),
# and a probe entry by a wave crossing the building pinned [482, 253], the
# camp itself, for every wave (owner 2026-12-15: boss marches from every
# castle camp beside the temple). v2000's (512, 272) never reached a march.
# The measured cell therefore takes neither the skull override nor probes.
CH12_TEMPLE_CELLS = {12: {'ボス': (504, 272)}}
for _chapter, _cells in CH12_TEMPLE_CELLS.items():
    CASTLES[_chapter].update(_cells)
del _chapter, _cells

# Chapter 10's White House: (482, 365) is the roof centre measured on the Y map
# (#4922). Entry has only been confirmed as an いどう from the south gate
# apron (492, 436). Whether a direct sortie from アルマムーン (owner
# 2026-12-14: the only chapter-10 boss source) enters at this cell is still
# to be measured in production after deploy.
WHITE_HOUSE_CELLS = {10: {'ボス': (482, 365)}}
for _chapter, _cells in WHITE_HOUSE_CELLS.items():
    CASTLES[_chapter].update(_cells)
del _chapter, _cells

# Independent native-view calibrations. Castle cells are field-cursor top-left
# coordinates; flags and the Y selection cursor use different pixel anchors.
# Keep these values separate when registering a chapter from a source map.
WORLD_MAP_OFFSET = {1: (64.5, 44.4), 2: (64.2, 45.0), 3: (64.3, 45.5)}  # ch3: 8 enemy flags, 64.0-64.5 / 45.0-45.9
Y_JUMP_OFFSET = {1: (63.0, 47.5), 2: (63.0, 47.5), 3: (63.0, 47.5)}
# The Y view is the same 1/8 island frame in chapters 1–3 (Y cursor offsets
# identical, flag offsets within 0.6 px); source chapters use their mean.
for _chapter in sorted(SOURCE_CHAPTERS):
    WORLD_MAP_OFFSET[_chapter] = (64.3, 45.0)
    Y_JUMP_OFFSET[_chapter] = (63.0, 47.5)
del _chapter
# Heart centres on the native Y view. HOUSE_TARGET separately selects the
# integer cell; a roster read from the monthly menu needs neither coordinate.
# Chapter 4's heart was measured on the live g1075 map (2026-10-30 savestate
# probe): the red heart sprite centres at (134.0, 87.5) on the native Y view.
# Chapters 3 and 5-12 come from the house heart on GCGX's 130x130 source
# maps (same catalog as SOURCE_CASTLES): heart top-left + (66.5, 48.5) =
# the native Y-view heart centre, exact on the measured chapters 1/2 and
# within 1 px on measured chapter 4. Chapter 9 draws a second heart at
# source (16, 20) -> view (82.5, 68.5); the registered one is the central
# heart, re-measure before swapping if dispatches starve on it.
# The waypoint heart is also the boss-phase waypoint: only its area lets an
# army around the cliffs to the moving boss (owner 2026-11-16). Chapter 9
# draws TWO hearts on the Y view — at view (82.5, 68.5) and (117.7, 74.9) —
# and the boss approach uses the RIGHT one: the Y jump landing is the grass
# strip immediately RIGHT of the right heart (owner 2026-11-16: 右ハートの右).
# Its west edge is a black cliff line; the x=122 column south of the heart is
# pinched by the dark forest band (x~125-137, y~76-84), so aim the open grass
# row north-east of it instead. View (134.0, 74.0) -> cell.
# Owner 2026-11-24 (chapter 9): the サヌト→オシロガ sortie cell sits against
# the cliff; aiming at the bare castle cell camps there.  Aim one measured
# step north (up) of the cell for that corridor only.
CH9_SANUTO_OSHIROGA_AIM_OFFSET = (0, -8)
MARCH_AIM_OFFSETS = {(9, 'サヌト', 'オシロガ'): CH9_SANUTO_OSHIROGA_AIM_OFFSET}


def aim_cell(chapter, source, target, cell=None):
    """The sortie cell for one route, with its measured per-route offset."""
    if cell is None:
        cell = (castles(chapter) or {}).get(target)
    if not cell:
        return cell
    dx, dy = MARCH_AIM_OFFSETS.get((chapter, source, target), (0, 0))
    return (cell[0] + dx, cell[1] + dy) if (dx or dy) else cell


CH9_BOSS_WAYPOINT = (568, 212)
# Issue #4861 / #4937: a black impassable cliff line splits chapter 9's イデ！
# pocket (x < 640, y > 260) and north corridor (x < 640, y <= 260) from the
# east boss-orbit area (x >= 640); the corridor mouth is the only join.
# Measured on live g1190 frame-006.png (2026-11-26): south of wy >= 476 the
# cliff wall curves west to world_x <= 612, so a unit at [620, 484] already
# stands east of the cliff.
CH9_CLIFF_EAST_X = 640
CH9_CLIFF_SOUTH_Y = 476
CH9_CLIFF_SOUTH_EAST_X = 612
CH9_CLIFF_POCKET_Y = 260
CH9_EAST_MOUTH = (674, 212)
# Owner 2026-12-09: the Y view rounds a target within 1 view px (8 world px),
# so +16 world px could land only +8 px right when approached from the west.
# +24 is +3 view px and leaves at least +16 world px of effective right shift.
CH9_AMBUSH_X_OFFSET = 24


def ch9_boss_x_shifted(chapter, cell):
    """Boss cell with chapter 9's right-side ambush correction applied."""
    if chapter != 9 or not (isinstance(cell, (list, tuple)) and len(cell) == 2):
        return cell
    return (cell[0] + CH9_AMBUSH_X_OFFSET, cell[1])


def ch9_boss_track_cells(mem):
    """The distinct measured chapter-9 boss cells of the track."""
    track = mem.get('boss_cell_track') if isinstance(mem, dict) else None
    if not isinstance(track, list):
        return []
    return sorted({tuple(e['cell']) for e in track
                   if isinstance(e, dict) and isinstance(e.get('cell'), (list, tuple))
                   and len(e['cell']) == 2
                   and all(type(v) is int for v in e['cell'])})


def ch9_orbit_aims(mem):
    """The tracked boss cells as aims (the ambush x shift applied)."""
    return [ch9_boss_x_shifted(mem.get('chapter') or 0, c)
            for c in ch9_boss_track_cells(mem)]


def ch9_nearest_orbit_cell(mem, world):
    """The aim on the orbit nearest to ``world``; None while the track is thin."""
    aims = ch9_orbit_aims(mem)
    if len(aims) < 3 or not (isinstance(world, (list, tuple)) and len(world) == 2):
        return None
    return min(aims, key=lambda c: (ch9_wall_crossed(world, c),
                                    abs(c[0] - world[0]) + abs(c[1] - world[1]),
                                    tuple(c)))


# Measured on g1190-ch9-y-view-flags.png: an unbroken black cliff wall
# separates the west/central intermediate corridor castles (オシロガ/
# ドンドン/タオ/オオキク/...) from the イデ！ pocket + north corridor.
# South of y >= 560 (west of the east cliff wall), イソ/カラ sit south of
# イデ！ and cannot bypass イデ！ directly to the moving boss.
CH9_CLIFF_SOUTH_POCKET_Y = 560
CH9_CLIFF_WEST_BANDS = (
    (200, 400),  # north edge..wy=199: wall <= 384 (east of オシロガ/オレガノ)
    (370, 448),  # wy=200..369: wall <= 432 (east of アルファルファ)
    (560, 504),  # wy=370..559: wall <= 496 (east of ドンドン/アテナ/タオ, west of イデ！ 536)
)


def ch9_boss_approachable(unit_world) -> bool:
    """True when a ch9 unit stands in the east boss area, north corridor, or イデ！ pocket."""
    if not (isinstance(unit_world, (list, tuple)) and len(unit_world) == 2):
        return True
    ux, uy = unit_world
    east_x = CH9_CLIFF_SOUTH_EAST_X if uy >= CH9_CLIFF_SOUTH_Y else CH9_CLIFF_EAST_X
    if ux >= east_x:
        return True
    if uy >= CH9_CLIFF_SOUTH_POCKET_Y:
        return False
    for max_y, min_x in CH9_CLIFF_WEST_BANDS:
        if uy < max_y:
            return ux >= min_x
    return False


def ch9_unreachable_recall_castle(unit_world, owned, leg=None):
    """Nearest owned non-イデ！ corridor castle for a cliff-isolated ch9 unit.

    ``leg`` is the unit's last recorded march (source, target): a camp forms on
    that road leg, so an owned end of it is preferred over a castle that only
    looks near across the cliff band.
    """
    if not (isinstance(unit_world, (list, tuple)) and len(unit_world) == 2):
        return None
    road = corridor(9) or ()
    cells = castles(9) or {}
    last = road[-1] if road else None
    pool = [c for c in owned if c in cells and c != last and not is_boss_castle(c)]
    if not pool:
        pool = [c for c in owned if c in cells and not is_boss_castle(c)]
    if not pool:
        return None
    pool = [c for c in pool if c in (leg or ())] or pool
    ux, uy = unit_world
    return min(pool, key=lambda c: ((cells[c][0] - ux) ** 2 + (cells[c][1] - uy) ** 2, c))


# The two legs a ch9 detour may name; neither is shifted nor landed one-sided.
CH9_DETOUR_POINTS = (CH9_BOSS_WAYPOINT, CH9_EAST_MOUTH)
CH9_NEAR_PX = 8                  # one Y-view pixel per axis: "standing on it"
CH9_SIDE_EAST_MARGIN = 16        # this far past the wall is measured east
CH9_SIDE_WEST_MARGIN = 24        # this far short of it (twice) is west again


def _ch9_pair(value) -> bool:
    return isinstance(value, (list, tuple)) and len(value) == 2


def ch9_wall_x(world_y):
    """The cliff wall's x at ``world_y``; a cell on the wall counts as east."""
    return CH9_CLIFF_SOUTH_EAST_X if world_y >= CH9_CLIFF_SOUTH_Y else CH9_CLIFF_EAST_X


def ch9_wall_crossed(a, b) -> bool:
    """True when the straight march a -> b cuts the cliff wall polyline.

    The wall is x=640 from the north corridor's edge down to y=476, the step
    at y=476 (x 612..640) and x=612 south of it. North of it is open.
    """
    if not (_ch9_pair(a) and _ch9_pair(b)):
        return False
    (ax, ay), (bx, by) = a, b
    for x, top, bottom in ((CH9_CLIFF_EAST_X, CH9_CLIFF_POCKET_Y, CH9_CLIFF_SOUTH_Y),
                           (CH9_CLIFF_SOUTH_EAST_X, CH9_CLIFF_SOUTH_Y, float('inf'))):
        if (ax < x) != (bx < x):
            y = ay + (x - ax) * (by - ay) / (bx - ax)
            if top <= y <= bottom:
                return True
    if (ay < CH9_CLIFF_SOUTH_Y) != (by < CH9_CLIFF_SOUTH_Y):
        x = ax + (CH9_CLIFF_SOUTH_Y - ay) * (bx - ax) / (by - ay)
        if CH9_CLIFF_SOUTH_EAST_X <= x < CH9_CLIFF_EAST_X:
            return True
    return False


def ch9_near(a, b, px=CH9_NEAR_PX) -> bool:
    """Same place: within ``px`` on each axis and no wall in between."""
    return (_ch9_pair(a) and _ch9_pair(b) and abs(a[0] - b[0]) <= px
            and abs(a[1] - b[1]) <= px and not ch9_wall_crossed(a, b))


def ch9_note_cliff_side(entry, unit_world) -> None:
    """Remember which side of the wall a general stands on, with hysteresis.

    A reading near the wall can be off by a tile, and one such reading must not
    march an east general back to the waypoint: east is left only after two
    consecutive readings clearly west of it.
    """
    if not (isinstance(entry, dict) and _ch9_pair(unit_world)):
        return
    ux, uy = unit_world
    wall = ch9_wall_x(uy)
    if ux >= wall + CH9_SIDE_EAST_MARGIN:
        entry['cliff_side'] = 'east'
        entry.pop('cliff_west_reads', None)
    elif ux < wall - CH9_SIDE_WEST_MARGIN:
        if entry.get('cliff_side') == 'east':
            reads = int(entry.get('cliff_west_reads') or 0) + 1
            if reads < 2:
                entry['cliff_west_reads'] = reads
                return
        entry['cliff_side'] = 'west'
        entry.pop('cliff_west_reads', None)
    else:
        entry.pop('cliff_west_reads', None)


def ch9_latched_position(entry, unit_world):
    """``unit_world``, held on the east side while the entry is latched east."""
    if (_ch9_pair(unit_world) and isinstance(entry, dict)
            and entry.get('cliff_side') == 'east'):
        wall = ch9_wall_x(unit_world[1])
        if unit_world[0] < wall:
            return (wall, unit_world[1])
    return unit_world


def ch9_cliff_detour(unit_world, aim):
    """The first leg of a march that would cut the cliff wall, or None.

    From the west: the pocket climbs out through the north waypoint and the
    corridor steps east to the mouth. From the east towards the west: the
    mouth, then the waypoint. Between two east cells only the y=476 step can be
    in the way, and it is rounded by walking due east of it first.
    """
    if not (_ch9_pair(unit_world) and _ch9_pair(aim)):
        return None
    if not ch9_boss_approachable(unit_world):
        return None
    if not ch9_wall_crossed(unit_world, aim):
        return None
    ux, uy = unit_world
    if ux < ch9_wall_x(uy):
        return CH9_BOSS_WAYPOINT if uy > CH9_CLIFF_POCKET_Y else CH9_EAST_MOUTH
    step = (CH9_CLIFF_EAST_X + CH9_SIDE_EAST_MARGIN,
            max(uy, aim[1], CH9_CLIFF_SOUTH_Y + CH9_SIDE_EAST_MARGIN))
    if aim[0] >= ch9_wall_x(aim[1]) or ch9_wall_crossed(unit_world, CH9_EAST_MOUTH):
        return step
    if ch9_near(unit_world, CH9_EAST_MOUTH, CH9_SIDE_EAST_MARGIN):
        return CH9_BOSS_WAYPOINT
    return CH9_EAST_MOUTH


def ch9_aim_failed(entry, cell) -> bool:
    """True when ``cell`` sits within 16 px of an aim that produced no move."""
    if not (isinstance(entry, dict) and _ch9_pair(cell)):
        return False
    for failed in entry.get('failed_aims') or ():
        if (_ch9_pair(failed)
                and abs(failed[0] - cell[0]) + abs(failed[1] - cell[1]) <= 16):
            return True
    return False


def ch9_route_leg(entry, unit_world, aim):
    """(leg, exhausted) for marching a ch9 unit to ``aim``.

    ``leg`` is None when the unit may march straight. ``exhausted`` means a
    west unit needs a detour but every leg of it was rejected; an east unit in
    that case just marches (walking it home would cross the same wall).
    """
    spot = ch9_latched_position(entry, unit_world)
    leg = ch9_cliff_detour(spot, aim)
    if leg is None or not ch9_aim_failed(entry, leg):
        return leg, False
    if leg == CH9_BOSS_WAYPOINT and spot[0] < ch9_wall_x(spot[1]) \
            and not ch9_aim_failed(entry, CH9_EAST_MOUTH):
        return CH9_EAST_MOUTH, False
    return None, spot[0] < ch9_wall_x(spot[1])


# Chapter 10's White House ring still blocks ordinary cross-ring recall
# routes. Boss sorties themselves aim directly at the boss cell: owner rule
# 2026-12-10 permits direct entry only from アルマムーン/トルストリア, and
# owner 2026-12-14 narrows it to アルマムーン only.
# The measured wall corners below exist for those non-boss recall detours.
CH10_BOSS_WAYPOINT = (492, 436)    # 南門前のx軸（通常帰還の壁回避判定に使用）
CH10_WALL_SW = (386, 452)          # west outer road meets the south road below bastion (measured)
CH10_WALL_SE = (598, 452)          # mirrored about the gate axis x=492
CH10_WALL_NW = (386, 294)          # mirrored about the roof centre y=365
CH10_WALL_NE = (598, 294)
CH10_GATE_STRIP_PX = 24            # on the carpet/gate axis: enter straight
# Outer rectangle around the White House ring (v1946 relay): a camp whose
# roster marker falls inside it, unbound to any castle above/below, is a
# wall-surrounds camp the monthly boss_move relay walks out of.
CH10_WH_AREA = (280, 220, 680, 520)
# Only the measured south-gate point (492, 436) may enter the boss cell
# directly; the wider ±24 gate strip is where a bounced direct march camps
# (v1945-predecessor aim (488, 384) lines land at [472, 424] / [496, 440]).
CH10_GATE_ENTER_PX = 12


def in_ch10_wh_area(cell):
    """True when ``cell`` is a numeric pair inside ``CH10_WH_AREA``."""
    if (not isinstance(cell, (list, tuple)) or len(cell) != 2
            or any(type(axis) not in (int, float) for axis in cell)):
        return False
    left, top, right, bottom = CH10_WH_AREA
    return left <= cell[0] <= right and top <= cell[1] <= bottom


def ch10_whitehouse_boss_leg(origin, boss_cell):
    """Next hop a chapter-10 camp march can reach toward the boss cell.

    Based on the #4922 ``ch10_whitehouse_leg`` relay geometry, with rule 1
    narrowed to the proven south-gate point: only a unit already within
    ±12px of (492, 436) goes straight to the boss cell. Every other camp
    walks one leg that strictly lowers its relay rank (north corners ->
    side/alcove aprons -> south road / carpet edge -> gate point -> boss),
    so repeated monthly legs converge in at most four hops from anywhere
    inside ``CH10_WH_AREA``. Returns ``None`` for an invalid origin/cell.
    """
    if (not isinstance(origin, (list, tuple)) or len(origin) != 2
            or not isinstance(boss_cell, (list, tuple)) or len(boss_cell) != 2):
        return None
    try:
        ox, oy = int(origin[0]), int(origin[1])
        bx, by = int(boss_cell[0]), int(boss_cell[1])
    except (TypeError, ValueError):
        return None
    gate_x, gate_y = CH10_BOSS_WAYPOINT
    if (abs(ox - gate_x) <= CH10_GATE_ENTER_PX
            and abs(oy - gate_y) <= CH10_GATE_ENTER_PX):
        return (bx, by)                    # at the south gate: enter straight
    if abs(ox - gate_x) <= CH10_GATE_STRIP_PX and by < oy <= 468:
        return CH10_BOSS_WAYPOINT          # carpet strip edge: to the gate point
    if oy >= 444:
        return CH10_BOSS_WAYPOINT          # south road: open to the gate
    if oy < 278:
        return CH10_WALL_NW if ox < gate_x else CH10_WALL_NE
    if ox <= 420:
        return CH10_WALL_SW
    if ox >= 564:
        return CH10_WALL_SE
    if oy >= by:
        return (ox, CH10_WALL_SW[1])       # SW/SE alcove: straight south out
    return CH10_WALL_NW if ox < gate_x else CH10_WALL_NE


def ch10_whitehouse_recall_leg(origin, goal_cell):
    """Detour around chapter 10 White House walls for non-boss recalls.

    A camper behind or flanking the White House (e.g. north wall -> アルマムーン)
    walks into the impassable ring when aiming directly at a castle on the
    opposite side. Returns the next outer corner/apron waypoint, or ``None``
    when the direct line does not cross the walled block.
    """
    if (not isinstance(origin, (list, tuple)) or len(origin) != 2
            or not isinstance(goal_cell, (list, tuple)) or len(goal_cell) != 2):
        return None
    ox, oy = int(origin[0]), int(origin[1])
    gx, gy = int(goal_cell[0]), int(goal_cell[1])
    if 360 <= ox <= 624 and oy <= 316 and gy >= 436:
        if ox < CH10_BOSS_WAYPOINT[0]:
            return CH10_WALL_SW if ox <= 400 else CH10_WALL_NW
        return CH10_WALL_SE if ox >= 584 else CH10_WALL_NE
    if 360 <= ox <= 624 and oy >= 420 and gy <= 294:
        if ox < CH10_BOSS_WAYPOINT[0]:
            return CH10_WALL_NW if ox <= 400 else CH10_WALL_SW
        return CH10_WALL_NE if ox >= 584 else CH10_WALL_SE
    if (360 <= ox <= 624 and 316 < oy < 444 and gy >= 436
            and abs(ox - CH10_BOSS_WAYPOINT[0]) > CH10_GATE_STRIP_PX):
        if ox <= 420:
            return CH10_WALL_SW
        if ox >= 564:
            return CH10_WALL_SE
        return (ox, CH10_WALL_SW[1])
    return None


HOUSE_VIEW = {1: (118.5, 126.5), 2: (128.5, 94.5), 3: (116.5, 108.5),
              4: (134.0, 87.5), 5: (124.5, 80.5), 6: (110.5, 138.5),
              7: (144.5, 98.5), 8: (146.5, 104.5), 9: (118.5, 76.5),
              10: (130.5, 116.5), 11: (144.5, 88.5), 12: (128.5, 96.5)}

# Expected on-screen castle labels per chapter (gcgx + charts). Navigation
# still requires CASTLES; this list documents names for measurement and
# order encoding. Chapter 1's home castle is アルマムーン on screen too
# (gcgx 第1話 城情報; g550 frame-034 「アルマムーン2キカンドン1…などのしろをぞうちくなさいますか?」).
CASTLE_NAMES: dict[int, tuple[str, ...]] = {
    1: ('アルマムーン', 'キカンドン', 'ナキューメラ', 'ジョンリギ',
        'ゴーメン', 'スペンソニア', 'カストーラ', 'けっかい'),
    2: ('アルマムーン', 'ハドリバーグ', 'フーリック', 'グロン',
        'ドミノーラ', 'ウラノポリス', 'スペランザ', 'アウスパジア', 'ボス'),
    3: ('アルマムーン', 'グリン', 'コラダイン', 'イーピヨル', 'ドンダム',
        'メガパタ', 'パタゴーヌ', 'アバロン', 'リグア', 'ボス'),
    4: ('アルマムーン', 'マラコビア', 'フヌイヌム', 'ネクスドリア',
        'ビクトリア', 'ミヒラギアン', 'アルカ', 'ボス'),
    5: ('アルマムーン', 'オトラント', 'クロチェット', 'カルーン', 'ジュメルズ',
        'テラビル', 'ヒュペルボレア', 'ボッサール', 'アイアイエー',
        'バスカビル', 'プトレマイス', 'ボス'),
    6: ('アルマムーン', 'アルブラーカ', 'イカリア', 'カバルッサ', 'オケアナ',
        'バビラリー', 'ダーラント', 'セレーネ', 'グルーポフ', 'ユージア',
        'アブダレ', 'トウトウ', 'ボス'),
    7: ('アルマムーン', 'ベンゴディ', 'レオナール', 'ロキュータ',
        'リデンブロック', 'マンシー', 'プルートー', 'ハシオクラム',
        'フィロメラ', 'ボス'),
    8: ('あるまむーん', 'おかざき', 'しらかわ', 'えど', 'おだわら',
        'ながはま', 'いちじょうだに', 'しまばら', 'まつやま', 'ひめじ', 'ボス'),
    9: ('アルマムーン', 'ハヤク', 'タオ', 'サヌト', 'オシロガ', 'ドンドン',
        'オオキク', 'ナッテ', 'シマウ', 'カラ', 'イソ', 'イデ！', 'ボス'),
    10: ('アルマムーン', 'マカリア', 'ピランドリア', 'トルストリア', 'ファルゲ',
         'コッカーニュ', 'カルカル', 'カロナック', 'ケントルム', 'ジュアム', 'ボス'),
    11: ('アルマムーン', 'チリベット', 'タプロベイン', 'ジャンセニア', 'ゴンダル',
         'マランマ', 'タタール', 'クラボニア', 'トリフェ', 'アエンタール',
         'ネペンテ', 'ボス'),
    12: ('アルマムーン', 'ワフェルダ', 'ブラックランド', 'バラタリア', 'ラグナグ',
         'ユーフォニア', 'アトランテ', 'アファニア', 'ヘリオポリス', 'ファンゴル',
         'ディランダ', 'ボス'),
}

HOME_CASTLES: dict[int, str] = {
    1: 'アルマムーン',
    2: 'アルマムーン', 3: 'アルマムーン', 4: 'アルマムーン',
    5: 'アルマムーン', 6: 'アルマムーン', 7: 'アルマムーン',
    8: 'あるまむーん',
    9: 'アルマムーン', 10: 'アルマムーン', 11: 'アルマムーン',
    12: 'アルマムーン',
}

# Navigation key for the boss castle. On-screen boss entry text is always
# 「ボスじょう」 (special-cased in message_step); the map cell label used by
# CASTLES/orders is per-chapter. Chapter 1's measured cell is けっかい.
BOSS_CASTLES: dict[int, str] = {
    1: 'けっかい',
    2: 'ボス', 3: 'ボス', 4: 'ボス', 5: 'ボス', 6: 'ボス',
    7: 'ボス', 8: 'ボス', 9: 'ボス', 10: 'ボス', 11: 'ボス', 12: 'ボス',
}

# Chapters 7-12 each have one public boss flag. The same flag->cell anchor as
# ordinary castles gives an approximate boss cell so the planner has a target
# at all_captured instead of stopping with next_order() == None. Chapters 5/6/10
# already carry measured cells above and win here; chapter 4's four sites and
# chapter 9's moving boss stay special.
APPROX_BOSS_CELLS: dict[int, tuple[int, int]] = {}
for _chapter in sorted(SOURCE_CHAPTERS):
    if _chapter in (4, 9):
        continue
    _flags = map_sources.SOURCE_BOSS_FLAGS.get(_chapter, ())
    _name = BOSS_CASTLES.get(_chapter)
    if len(_flags) != 1 or _name in CASTLES.get(_chapter, {}):
        continue
    _left, _top = _flags[0]
    APPROX_BOSS_CELLS[_chapter] = (8 * (_left + 1), 8 * (_top + 3))
    CASTLES[_chapter][_name] = APPROX_BOSS_CELLS[_chapter]
del _chapter, _flags, _name, _left, _top

# Castle labels this chart used before they matched the game's own text.
# Chapter 1's home castle was labelled ほんじょう here while the game always
# writes アルマムーン: gcgx 第1話 城情報 lists アルマムーン as the castle holding
# 主人公・ゼウス・ヴィーナス・ココット (ほんじょう/本城: 0 hits in the whole page),
# g436 21:19 read 「アルマムーンじょうステータス」, and g550 frame-034 reads
# 「アルマムーン2キカンドン1…などのしろをぞうちくなさいますか?」. The mismatch reached the
# narration (「どうし将軍をほんじょうから…」) and the chapter detector.
# Runtime state written before the rename still carries the old label.
LEGACY_CASTLE_LABELS: dict[str, str] = {'ほんじょう': 'アルマムーン'}


def _relabel(text: str) -> str:
    for old, new in LEGACY_CASTLE_LABELS.items():
        text = text.replace(old, new)
    return text


def _mentions_legacy(value) -> bool:
    """Pre-check so an already-migrated document never gets rebuilt."""
    if isinstance(value, str):
        return any(old in value for old in LEGACY_CASTLE_LABELS)
    if isinstance(value, (list, tuple)):
        return any(_mentions_legacy(item) for item in value)
    if isinstance(value, dict):
        return any(_mentions_legacy(k) or _mentions_legacy(v) for k, v in value.items())
    return False


def migrate_legacy_orders(orders):
    """Rename legacy castle labels in order dicts' castle fields only.

    Used for a document that still has to pass ``hanjuku_chart_adjust``'s
    validation: ``reason``/``note`` are capped at a fixed length and the
    rename only ever makes text longer (g550's adopted reason sat exactly on
    the 200 char cap and named ほんじょう, so migrating it rejected an otherwise
    valid plan). The prose has no cap in policy memory, which ``decide``
    migrates in full, and that is where it reaches a decision record.
    """
    if not isinstance(orders, list):
        return orders
    for order in orders:
        if not isinstance(order, dict):
            continue
        for key in ('source', 'target'):
            value = order.get(key)
            if isinstance(value, str):
                order[key] = _relabel(value)
        after = order.get('after')
        if isinstance(after, list) and len(after) == 2 and isinstance(after[1], str):
            after[1] = _relabel(after[1])
    return orders


def migrate_legacy_labels(value):
    """Rename legacy castle labels inside a persisted document.

    Dict keys, list items and strings are rewritten in place (a tuple, which
    cannot be, is rebuilt) so policy memory, an adopted adjusted chart and
    their free-text order notes keep working after the rename. Returns
    ``value`` so callers can chain it. A key that already exists under its new
    name has its list value merged instead of dropped.
    """
    if isinstance(value, str):
        return _relabel(value)
    if isinstance(value, tuple):
        return tuple(migrate_legacy_labels(item) for item in value)
    if isinstance(value, list):
        for i, item in enumerate(value):
            value[i] = migrate_legacy_labels(item)
        return value
    if not isinstance(value, dict):
        return value
    if not _mentions_legacy(value):
        return value
    migrated: dict = {}
    for key, item in value.items():
        new = _relabel(key) if isinstance(key, str) else key
        item = migrate_legacy_labels(item)
        if new in migrated and isinstance(migrated[new], list) and isinstance(item, list):
            migrated[new] = migrated[new] + [x for x in item if x not in migrated[new]]
        else:
            migrated[new] = item
    value.clear()
    value.update(migrated)
    return value


# Orders. ``after`` is the event that unlocks an order: None at chapter start,
# ('captured', castle) after a verified win at that castle, or
# ('all_captured',) once every non-boss castle has been won.
# Source/target names must match CASTLES keys (on-screen labels) for navigation.
CHAPTER_1_ORDERS = (
    {'step': '1-A1', 'general': HERO, 'source': 'アルマムーン', 'cards': (),
     'target': 'キカンドン', 'after': None,
     'note': '主人公切り札なし 左:キカンドン VSミント 白兵'},
    {'step': '1-V1', 'general': 'ヴィーナス', 'source': 'アルマムーン', 'cards': (),
     'target': 'ナキューメラ', 'after': None,
     'note': 'ヴィーナス切り札なし 右上:ナキューメラ コリアンダー 白兵'},
    {'step': '1-C1', 'general': 'ココット', 'source': 'アルマムーン', 'cards': (),
     'target': 'ジョンリギ', 'after': None,
     'note': 'ココット切り札なし 左上:ジョリンギ 白兵'},
    {'step': '1-A2', 'general': HERO, 'source': 'キカンドン', 'cards': ('フットバース',),
     'target': 'ゴーメン', 'after': ('captured', 'キカンドン'),
     'note': 'フットバースを持ち左ゴーメンへ 放置で白兵'},
    {'step': '1-V2', 'general': 'ヴィーナス', 'source': 'ナキューメラ', 'cards': ('フットバース',),
     'target': 'カストーラ', 'after': ('captured', 'ナキューメラ'),
     'note': 'フットバースを持って上カストーラへ 放置で白兵'},
    {'step': '1-C2', 'general': 'ココット', 'source': 'ジョンリギ',
     'cards': ('ダイチスイム', 'ダイチスイム', 'ブラッキー'),
     'target': 'スペンソニア', 'after': ('captured', 'ジョンリギ'),
     'note': 'ダイチスイムx2 ブラッキー 左上のスペンソニアへ'},
    {'step': '1-A3', 'general': HERO, 'source': 'ゴーメン', 'cards': (),
     'target': 'スペンソニア', 'after': ('captured', 'ゴーメン'),
     'note': 'スペンソニアに向かう(セーブはbot対象外)'},
    {'step': '1-B1', 'general': HERO, 'source': 'スペンソニア', 'cards': ('クースカン', 'ノリウツール'),
     'target': 'けっかい', 'after': ('all_captured',),
     'note': 'クースカン ノリウツールを持ちボス城へ 途中敵は無視'},
)

_H2 = HOME_CASTLES[2]
CHAPTER_2_ORDERS = (
    {'step': '2-Z1', 'general': 'ゼウス', 'source': _H2, 'cards': (),
     'target': 'フーリック', 'after': None,
     'note': 'ゼウス切り札なし フーリックへ 対ミュスカデ白兵'},
    {'step': '2-C1', 'general': 'ココット', 'source': _H2,
     'cards': ('フットバース', 'イッテツーン', 'イッテツーン'),
     'target': 'ドミノーラ', 'after': None,
     'note': 'ココット フットバースとイッテツーンx2でドミノーラへ 対エピィ'},
    {'step': '2-V1', 'general': 'ヴィーナス', 'source': _H2, 'cards': (),
     'target': 'ハドリバーグ', 'after': None,
     'note': 'ヴィーナス切り札なし ハドリバーグへ 対ポワソン白兵'},
    {'step': '2-S1', 'general': HERO, 'source': _H2,
     'cards': ('イッテツーン', 'イッテツーン'),
     'target': 'スペランザ', 'after': None,
     'note': '主人公 イッテツーンx2でスペランザへ 対デーメーテール白兵'},
    {'step': '2-Z2', 'general': 'ゼウス', 'source': 'フーリック',
     'cards': ('イッテツーン', 'イッテツーン', 'ブラッキー'),
     'target': 'ウラノポリス', 'after': ('captured', 'フーリック'),
     'note': 'ゼウス イッテツーンx2 ブラッキーでウラノポリスへ'},
    {'step': '2-V2', 'general': 'ヴィーナス', 'source': 'ハドリバーグ',
     'cards': ('イッテツーン', 'イッテツーン'),
     'target': 'グロン', 'after': ('captured', 'ハドリバーグ'),
     'note': 'ヴィーナス イッテツーンx2でグロン城へ 対セミヨン'},
    {'step': '2-Z3', 'general': 'ゼウス', 'source': 'ウラノポリス', 'cards': (),
     'target': 'アウスパジア', 'after': ('captured', 'ウラノポリス'),
     'note': 'ゼウス アウスパジアへ道なりに 対ユイートル白兵'},
    {'step': '2-B1', 'general': HERO, 'source': 'スペランザ',
     'cards': ('クースカン', 'イッテツーン', 'ノリウツール'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': '主人公 クースカン イッテツーン ノリウツールでボス城へ にせヒーロー'},
)

_H3 = HOME_CASTLES[3]
CHAPTER_3_ORDERS = (
    {'step': '3-Z1', 'general': 'ゼウス', 'source': _H3, 'cards': (),
     'target': 'グリン', 'after': None,
     'note': 'ゼウス切り札なし グリン城へ 対ポセイドン白兵'},
    {'step': '3-C1', 'general': 'ココット', 'source': _H3,
     'cards': ('グリンボー', 'グリンボー', 'ミックミー'),
     'target': 'メガパタ', 'after': None,
     'note': 'ココット メガパタ城へ 対ヘスティア・キール'},
    {'step': '3-V1', 'general': 'ヴィーナス', 'source': _H3,
     'cards': ('イッテツーン', 'グリンボー', 'グリンボー'),
     'target': 'コラダイン', 'after': None,
     'note': 'ヴィーナス コラダイン城へ 対ペコリーノ白兵→HP68でグリンボーx2'},
    {'step': '3-A1', 'general': HERO, 'source': _H3,
     'cards': ('イッテツーン', 'グリンボー', 'グリンボー'),
     'target': 'パタゴーヌ', 'after': ('captured', 'コラダイン'),
     'note': '主人公 コラダインからパタゴーヌ城へ 対ジェラート'},
    {'step': '3-V2', 'general': 'ヴィーナス', 'source': 'コラダイン',
     'cards': ('イッテツーン', 'グリンボー', 'ミックミー'),
     'target': 'イーピヨル', 'after': ('captured', 'コラダイン'),
     'note': 'ヴィーナス イーピヨル城へ'},
    {'step': '3-C2', 'general': 'ココット', 'source': 'メガパタ',
     'cards': ('イッテツーン', 'グリンボー', 'グリンボー'),
     'target': 'アバロン', 'after': ('captured', 'メガパタ'),
     'note': 'ココット アバロン城へ 対レモン'},
    {'step': '3-V3', 'general': 'ヴィーナス', 'source': 'イーピヨル',
     'cards': ('イッテツーン', 'グリンボー', 'ミックミー'),
     'target': 'ドンダム', 'after': ('captured', 'イーピヨル'),
     'note': 'ヴィーナス ドンダム城へ'},
    {'step': '3-Z2', 'general': 'ゼウス', 'source': 'グリン',
     'cards': ('イッテツーン', 'グリンボー', 'グリンボー'),
     'target': 'リグア', 'after': ('captured', 'グリン'),
     'note': 'ゼウス リグア城2マス右上でキャンプ 対ライム白兵'},
    {'step': '3-B1', 'general': HERO, 'source': 'パタゴーヌ',
     'cards': ('クースカン', 'クースカン', 'ゼンマイン'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': '主人公 クースカンx2 ゼンマインでボス城へ プリンス'},
)

_H4 = HOME_CASTLES[4]
CHAPTER_4_ORDERS = (
    # owner 2026-12-16: 第4話はアルマムーンからボス城へ直接行けないため、
    # ハブ候補のビクトリア/マラコビアを最優先で取り、ビクトリアが自城に
    # なったら主人公をすぐ移して、そこを拠点にボス城と各城へ攻め込む。
    {'step': '4-V1', 'general': 'ヴィーナス', 'source': _H4,
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': 'ビクトリア', 'after': None,
     'note': 'ビクトリア城を優先攻略（ハブ）'},
    {'step': '4-A2', 'general': HERO, 'source': _H4,
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': 'マラコビア', 'after': ('captured', 'ビクトリア'),
     'note': 'マラコビア城を優先攻略（第2ハブ候補）'},
    {'step': '4-H1', 'general': HERO, 'source': _H4,
     'cards': (), 'target': 'ビクトリア', 'after': ('captured', 'ビクトリア'),
     'purpose': 'move',
     'note': '主人公をハブのビクトリアへ移して将軍募集の拠点にする'},
    {'step': '4-A1', 'general': HERO, 'source': _H4,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ミヒラギアン', 'after': None,
     'note': 'ミヒラギアン城へ'},
    {'step': '4-C1', 'general': 'ココット', 'source': _H4,
     'cards': ('グリンボー', 'グリンボー', 'ファバード'),
     'target': 'アルカ', 'after': None,
     'note': 'ココット アルカ城へ 対ラビオリ ファバード迎撃'},
    {'step': '4-Z1', 'general': 'ゼウス', 'source': _H4,
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': 'ネクスドリア', 'after': None,
     'note': 'ゼウス 卵あり 右上方面へ'},
    {'step': '4-C2', 'general': 'ココット', 'source': 'アルカ',
     'cards': ('ファバード', 'マグネガキン', 'マグネガキン'),
     'target': 'フヌイヌム', 'after': ('captured', 'アルカ'),
     'note': 'ココット 左上ボス城方面へ'},
    # 四季王 (owner 2026-10-30): the four sites once every ordinary castle is
    # ours, never the hero (the boss companion rule picks the strongest fit
    # general) and never while a castle is lost. Nearest march first: each
    # site from its closest castle, 323/343/365/377 cells (Manhattan).
    {'step': '4-B1', 'general': HERO, 'source': 'ミヒラギアン',
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': '四季王城(南西)', 'after': ('all_captured',),
     'note': '四季王（南西）へ 乗り込み前にセーブ前提はbot対象外'},
    {'step': '4-B2', 'general': HERO, 'source': 'ネクスドリア',
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': '四季王城(南東)', 'after': ('all_captured',),
     'note': '四季王（南東）へ'},
    {'step': '4-B3', 'general': HERO, 'source': 'フヌイヌム',
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': '四季王城(北東)', 'after': ('all_captured',),
     'note': '四季王（北東）へ'},
    {'step': '4-B4', 'general': HERO, 'source': 'アルカ',
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': '四季王城(北西)', 'after': ('all_captured',),
     'note': '四季王（北西）へ'},
)

_H5 = HOME_CASTLES[5]
CHAPTER_5_ORDERS = (
    {'step': '5-C1', 'general': 'ココット', 'source': _H5,
     'cards': ('グリンボー', 'グリンボー', 'ファバード'),
     'target': 'テラビル', 'after': None,
     'note': 'ココット テラビル城へ 対マスカット'},
    {'step': '5-K1', 'general': '騎馬A', 'source': _H5,
     'cards': ('グリンボー', 'グリンボー', 'ファバード'),
     'target': 'ヒュペルボレア', 'after': None,
     'note': '騎馬A ヒュペルボレア城へ 対マンゴスチン ファバード'},
    {'step': '5-Z1', 'general': 'ゼウス', 'source': _H5, 'cards': ('ファバード',),
     'target': 'オトラント', 'after': None,
     'note': 'ゼウス オトラント城へ 対グレナデン ファバード'},
    {'step': '5-A1', 'general': HERO, 'source': _H5,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'カルーン', 'after': None,
     'note': '主人公 カルーン城へ'},
    {'step': '5-K2', 'general': '騎馬A', 'source': 'ヒュペルボレア',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ボッサール', 'after': ('captured', 'ヒュペルボレア'),
     'note': '騎馬A ボッサール城へ'},
    {'step': '5-Z2', 'general': 'ゼウス', 'source': 'オトラント',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'クロチェット', 'after': ('captured', 'オトラント'),
     'note': 'ゼウス クロチェット城へ 対ランプータン'},
    {'step': '5-C2', 'general': 'ココット', 'source': 'テラビル',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'アイアイエー', 'after': ('captured', 'テラビル'),
     'note': 'ココット アイアイエー城へ'},
    {'step': '5-A2', 'general': HERO, 'source': 'カルーン',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ジュメルズ', 'after': ('captured', 'カルーン'),
     'note': '主人公 ジュメルズ城へ 対ドリアン'},
    {'step': '5-C3', 'general': 'ココット', 'source': 'アイアイエー',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'バスカビル', 'after': ('captured', 'アイアイエー'),
     'note': 'ココット バスカビル城へ 対カシス'},
    {'step': '5-C4', 'general': 'ココット', 'source': 'バスカビル',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'プトレマイス', 'after': ('captured', 'バスカビル'),
     'note': 'ココット プトレマイス城へ 対チキータ'},
    {'step': '5-B1', 'general': 'ココット', 'source': 'プトレマイス',
     'cards': ('マグネガキン', 'マグネガキン', 'ファバード'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'ココット 完熟大魔王へ 開幕マグネガキン'},
)

_H6 = HOME_CASTLES[6]
CHAPTER_6_ORDERS = (
    {'step': '6-Z1', 'general': 'ゼウス', 'source': _H6, 'cards': ('ファバード',),
     'target': 'アルブラーカ', 'after': None,
     'note': 'ゼウス アルブラーカ城へ 対バタール ファバード'},
    {'step': '6-K1', 'general': '騎馬A', 'source': _H6,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ダーラント', 'after': None,
     'note': '騎馬A ダーラント城へ 対ブリオッシュ'},
    {'step': '6-C1', 'general': 'ココット', 'source': _H6,
     'cards': ('グリンボー', 'グリンボー', 'ファバード'),
     'target': 'バビラリー', 'after': None,
     'note': 'ココット バビラリー速攻 開幕グリンボー2発でマフィン'},
    {'step': '6-A1', 'general': HERO, 'source': _H6,
     'cards': ('グリンボー', 'グリンボー', 'ファバード'),
     'target': 'カバルッサ', 'after': None,
     'note': '主人公 カバルッサ城へ'},
    {'step': '6-A2', 'general': HERO, 'source': 'カバルッサ', 'cards': (),
     'target': 'オケアナ', 'after': ('captured', 'カバルッサ'),
     'note': '主人公 オケアナ城へ'},
    {'step': '6-K2', 'general': '騎馬A', 'source': 'ダーラント', 'cards': (),
     'target': 'セレーネ', 'after': ('captured', 'ダーラント'),
     'note': '騎馬A セレーネ城経由'},
    {'step': '6-Z2', 'general': 'ゼウス', 'source': 'アルブラーカ', 'cards': (),
     'target': 'イカリア', 'after': ('captured', 'アルブラーカ'),
     'note': 'ゼウス イカリア城へ 対バゲット'},
    {'step': '6-C2', 'general': 'ココット', 'source': 'バビラリー',
     'cards': ('グリンボー', 'グリンボー', 'ファバード'),
     'target': 'グルーポフ', 'after': ('captured', 'バビラリー'),
     'note': 'ココット グルーポフ城へ'},
    {'step': '6-K3', 'general': '騎馬A', 'source': 'セレーネ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ユージア', 'after': ('captured', 'セレーネ'),
     'note': '騎馬A ユージア城へ'},
    {'step': '6-A3', 'general': HERO, 'source': 'オケアナ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'アブダレ', 'after': ('captured', 'オケアナ'),
     'note': '主人公 アブダレ城へ'},
    {'step': '6-B1', 'general': 'ヴィーナス', 'source': 'グルーポフ',
     'cards': ('エンジェリン', 'マグネガキン', 'マグネガキン'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'ハードマン→ハードロボ エンジェリンとマグネガキン'},
)

_H7 = HOME_CASTLES[7]
CHAPTER_7_ORDERS = (
    {'step': '7-K1', 'general': '騎馬A', 'source': _H7,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ベンゴディ', 'after': None,
     'note': '騎馬A ベンゴディ城へ 対ショコラ'},
    {'step': '7-C1', 'general': 'ココット', 'source': _H7,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'レオナール', 'after': None,
     'note': 'ココット レオナール城へ 対ブラマンジェ'},
    {'step': '7-A1', 'general': HERO, 'source': _H7, 'cards': ('グリンボー', 'グリンボー', 'グリンボー'),
     'target': 'ベンゴディ', 'after': None,
     'note': '主人公 ベンゴディ城で防衛 グリンボーx3'},
    {'step': '7-K2', 'general': '騎馬A', 'source': 'ベンゴディ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'フィロメラ', 'after': ('captured', 'ベンゴディ'),
     'note': '騎馬A フィロメラ城へ 対プラリネ'},
    {'step': '7-C2', 'general': 'ココット', 'source': 'レオナール',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ロキュータ', 'after': ('captured', 'レオナール'),
     'note': 'ココット ロキュータ城へ 対シフォン'},
    {'step': '7-C3', 'general': 'ココット', 'source': 'ロキュータ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'リデンブロック', 'after': ('captured', 'ロキュータ'),
     'note': 'ココット リデンブロック城へ 対ブラウニー'},
    {'step': '7-K3', 'general': '騎馬A', 'source': 'フィロメラ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'マンシー', 'after': ('captured', 'フィロメラ'),
     'note': '騎馬A マンシー城へ'},
    {'step': '7-C4', 'general': 'ココット', 'source': 'リデンブロック',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'プルートー', 'after': ('captured', 'リデンブロック'),
     'note': 'ココット プルートー城へ 対ミモザ ファバード'},
    {'step': '7-C5', 'general': 'ココット', 'source': 'プルートー',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ハシオクラム', 'after': ('captured', 'プルートー'),
     'note': 'ココット ハシオクラム城へ'},
    {'step': '7-B1', 'general': '騎馬A', 'source': 'マンシー',
     'cards': ('マグネガキン', 'マグネガキン', 'ファバード'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'ランパイア 特攻用将軍 マグネガキンx2 ファバード'},
)

_H8 = HOME_CASTLES[8]
CHAPTER_8_ORDERS = (
    {'step': '8-K1', 'general': '騎馬A', 'source': _H8,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ながはま', 'after': None,
     'note': '騎馬A ながはま城へ'},
    {'step': '8-K2', 'general': '騎馬B', 'source': _H8,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'しらかわ', 'after': None,
     'note': '騎馬B しらかわ城へ 対グリッシーニ'},
    {'step': '8-A1', 'general': HERO, 'source': _H8,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'おかざき', 'after': None,
     'note': '主人公 おかざき城で防衛 対シュガー'},
    {'step': '8-K3', 'general': '騎馬C', 'source': _H8,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'いちじょうだに', 'after': None,
     'note': '騎馬C いちじょうだに城へ 対コンポート'},
    {'step': '8-K4', 'general': '騎馬B', 'source': 'しらかわ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'えど', 'after': ('captured', 'しらかわ'),
     'note': '騎馬B えど城へ'},
    {'step': '8-K5', 'general': '騎馬A', 'source': 'ながはま',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'おだわら', 'after': ('captured', 'ながはま'),
     'note': '騎馬A おだわら城へ'},
    {'step': '8-K6', 'general': '騎馬C', 'source': 'いちじょうだに',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'しまばら', 'after': ('captured', 'いちじょうだに'),
     'note': '騎馬C しまばら城へ'},
    {'step': '8-K7', 'general': '騎馬B', 'source': 'えど',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'まつやま', 'after': ('captured', 'えど'),
     'note': '騎馬B まつやま城へ'},
    {'step': '8-K8', 'general': '騎馬A', 'source': 'おだわら',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ひめじ', 'after': ('captured', 'おだわら'),
     'note': '騎馬A ひめじ城へ'},
    {'step': '8-B1', 'general': HERO, 'source': 'おかざき',
     'cards': ('ハリケーン', 'ハリケーン', 'ハリケーン'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'ノブナーガ ハリケーンx3（月イチ購入前提）'},
)

_H9 = HOME_CASTLES[9]
CHAPTER_9_ORDERS = (
    {'step': '9-K1', 'general': '騎馬A', 'source': _H9,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ハヤク', 'after': None,
     'note': '騎馬A ハヤク城へ 対エストラゴン'},
    {'step': '9-K2', 'general': '騎馬B', 'source': _H9,
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ハヤク', 'after': None,
     'note': '騎馬B ハヤク城へ 2人攻め'},
    {'step': '9-A1', 'general': HERO, 'source': _H9, 'cards': (),
     'target': _H9, 'after': None,
     'note': '主人公 アルマムーン城で待機'},
    {'step': '9-K3', 'general': '騎馬A', 'source': 'ハヤク',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'タオ', 'after': ('captured', 'ハヤク'),
     'note': '騎馬A タオ城へ 対マーマレード'},
    {'step': '9-K4', 'general': '騎馬B', 'source': 'ハヤク',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'タオ', 'after': ('captured', 'ハヤク'),
     'note': '騎馬B タオ城へ'},
    {'step': '9-K5', 'general': '騎馬A', 'source': 'タオ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'サヌト', 'after': ('captured', 'タオ'),
     'note': '騎馬A サヌト城へ'},
    {'step': '9-K6', 'general': '騎馬B', 'source': 'タオ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'サヌト', 'after': ('captured', 'タオ'),
     'note': '騎馬B サヌト城へ'},
    {'step': '9-K7', 'general': '騎馬A', 'source': 'サヌト',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'オシロガ', 'after': ('captured', 'サヌト'),
     'note': '騎馬A オシロガ城へ'},
    {'step': '9-K8', 'general': '騎馬B', 'source': 'オシロガ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ドンドン', 'after': ('captured', 'オシロガ'),
     'note': '騎馬B ドンドン城へ（一本道: オシロガの次）'},
    {'step': '9-K9', 'general': '騎馬A', 'source': 'ドンドン',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'オオキク', 'after': ('captured', 'ドンドン'),
     'note': '騎馬A オオキク城へ'},
    {'step': '9-K10', 'general': '騎馬B', 'source': 'オオキク',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'ナッテ', 'after': ('captured', 'オオキク'),
     'note': '騎馬B ナッテ城へ'},
    {'step': '9-K11', 'general': '騎馬A', 'source': 'ナッテ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'シマウ', 'after': ('captured', 'ナッテ'),
     'note': '騎馬A シマウ城へ'},
    {'step': '9-K12', 'general': '騎馬B', 'source': 'シマウ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'カラ', 'after': ('captured', 'シマウ'),
     'note': '騎馬B カラ城へ'},
    {'step': '9-K13', 'general': '騎馬A', 'source': 'カラ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'イソ', 'after': ('captured', 'カラ'),
     'note': '騎馬A イソ城へ'},
    {'step': '9-K14', 'general': '騎馬B', 'source': 'イソ',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'イデ！', 'after': ('captured', 'イソ'),
     'note': '騎馬B イデ！城へ'},
    {'step': '9-B1', 'general': '騎馬A', 'source': 'イデ！',
     'cards': ('マグネガキン', 'マグネガキン', 'ファバード'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'ハデス（エグモン） 騎馬のどちらかが攻略'},
)

_H10 = HOME_CASTLES[10]
CHAPTER_10_ORDERS = (
    {'step': '10-K1', 'general': '騎馬A', 'source': _H10, 'cards': (),
     'target': 'マカリア', 'after': None,
     'note': '騎馬A マカリア城へ 対リディア'},
    {'step': '10-K2', 'general': '騎馬B', 'source': _H10, 'cards': (),
     'target': 'ピランドリア', 'after': None,
     'note': '騎馬B ピランドリア城へ'},
    {'step': '10-C1', 'general': 'ココット', 'source': _H10, 'cards': (),
     'target': 'トルストリア', 'after': None,
     'note': 'ココット トルストリア城へ'},
    {'step': '10-A1', 'general': HERO, 'source': _H10,
     'cards': ('クースカン', 'ブラッキー', 'ファバード'),
     'target': 'ファルゲ', 'after': None,
     'note': '主人公 ファルゲ城攻略 対エッジ白兵'},
    {'step': '10-K3', 'general': '騎馬A', 'source': 'マカリア', 'cards': (),
     'target': 'コッカーニュ', 'after': ('captured', 'マカリア'),
     'note': '騎馬A コッカーニュ城へ'},
    {'step': '10-K4', 'general': '騎馬B', 'source': 'ピランドリア', 'cards': (),
     'target': 'カルカル', 'after': ('captured', 'ピランドリア'),
     'note': '騎馬B カルカル城へ'},
    {'step': '10-C2', 'general': 'ココット', 'source': 'トルストリア',
     'cards': ('グリンボー', 'クースカン', 'エンジェリン'),
     'target': 'カロナック', 'after': ('captured', 'トルストリア'),
     'note': 'ココット カロナック方面 対敵将軍迎撃'},
    {'step': '10-A2', 'general': HERO, 'source': 'ファルゲ',
     'cards': ('グリンボー', 'クースカン', 'エンジェリン'),
     'target': 'ケントルム', 'after': ('captured', 'ファルゲ'),
     'note': '主人公 右上方面へ 対敵将軍迎撃'},
    # Owner 2026-11-25: ジュアム is reachable only from ケントルム or カロナック
    # (the north-west cliffs stop every other march). The chart had no order
    # for it, so the mechanical planner invented アルマムーン→ジュアム and
    # walked into the obstacles every month.
    {'step': '10-A3', 'general': HERO, 'source': 'ケントルム',
     'cards': (),
     'target': 'ジュアム', 'after': ('captured', 'ケントルム'),
     'note': '主人公 ジュアム城へ（ケントルムからのみ到達可能）'},
    # owner 2026-12-10: ボスへ直接出撃できるのは
    # アルマムーン・トルストリアの2城だけ。基本チャートは
    # トルストリアを出撃元にし、他城の将軍はこの2城へ中継して集めてから送る。
    # owner 2026-12-14: トルストリアも除外しアルマムーンのみを出撃元にする。
    # 他城の将軍は集結経路でアルマムーンへ中継して集めてから送る。
    {'step': '10-B1', 'general': HERO, 'source': 'アルマムーン',
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'だいとうりょう 将軍全員で攻略'},
)

_H11 = HOME_CASTLES[11]
CHAPTER_11_ORDERS = (
    {'step': '11-K1', 'general': '騎馬A', 'source': _H11, 'cards': (),
     'target': 'チリベット', 'after': None,
     'note': '騎馬A チリベット城へ'},
    {'step': '11-K2', 'general': '騎馬B', 'source': _H11, 'cards': (),
     'target': 'ゴンダル', 'after': None,
     'note': '騎馬B ゴンダル城へ 対ブリー'},
    {'step': '11-A1', 'general': HERO, 'source': _H11, 'cards': (),
     'target': 'タプロベイン', 'after': None,
     'note': '主人公 タプロベイン城へ'},
    {'step': '11-A2', 'general': HERO, 'source': 'タプロベイン',
     'cards': ('ブラッキー', 'クースカン', 'ファバード'),
     'target': 'タタール', 'after': ('captured', 'タプロベイン'),
     'note': '主人公 タタール城へ 対ハバティー ブラッキー'},
    {'step': '11-K3', 'general': '騎馬A', 'source': 'チリベット', 'cards': (),
     'target': 'マランマ', 'after': ('captured', 'チリベット'),
     'note': '騎馬A マランマ城へ 対サムソー'},
    {'step': '11-K4', 'general': '騎馬B', 'source': 'ゴンダル', 'cards': (),
     'target': 'ジャンセニア', 'after': ('captured', 'ゴンダル'),
     'note': '騎馬B ジャンセニア城へ'},
    {'step': '11-K5', 'general': '騎馬B', 'source': 'ジャンセニア', 'cards': (),
     'target': 'トリフェ', 'after': ('captured', 'ジャンセニア'),
     'note': '騎馬B トリフェ城へ 対マリボー'},
    {'step': '11-A3', 'general': HERO, 'source': 'タタール', 'cards': (),
     'target': 'クラボニア', 'after': ('captured', 'タタール'),
     'note': '主人公 クラボニア城へ 対リゴット'},
    {'step': '11-K6', 'general': '騎馬A', 'source': 'マランマ', 'cards': (),
     'target': 'アエンタール', 'after': ('captured', 'マランマ'),
     'note': '騎馬A アエンタール城へ'},
    {'step': '11-K7', 'general': '騎馬B', 'source': 'トリフェ', 'cards': (),
     'target': 'ネペンテ', 'after': ('captured', 'トリフェ'),
     'note': '騎馬B ネペンテ城へ'},
    {'step': '11-B1', 'general': 'ヴィーナス', 'source': 'ネペンテ',
     'cards': ('エンジェリン', 'マグネガキン', 'ファバード'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'エッグママ ヴィーナス・主人公・ココットで攻略'},
)

_H12 = HOME_CASTLES[12]
CHAPTER_12_ORDERS = (
    {'step': '12-C1', 'general': 'ココット', 'source': _H12, 'cards': (),
     'target': 'ワフェルダ', 'after': None,
     'note': 'ココット ワフェルダ城へ 対マルガリータ'},
    {'step': '12-K1', 'general': '騎馬A', 'source': _H12, 'cards': (),
     'target': 'ワフェルダ', 'after': None,
     'note': '騎馬A ワフェルダ城へ'},
    {'step': '12-K2', 'general': '騎馬B', 'source': _H12, 'cards': (),
     'target': 'ブラックランド', 'after': None,
     'note': '騎馬B ブラックランド城へ 対ジン'},
    {'step': '12-A1', 'general': HERO, 'source': _H12, 'cards': (),
     'target': 'ブラックランド', 'after': None,
     'note': '主人公 ブラックランド城へ'},
    {'step': '12-C2', 'general': 'ココット', 'source': 'ワフェルダ', 'cards': (),
     'target': 'バラタリア', 'after': ('captured', 'ワフェルダ'),
     'note': 'ココット バラタリア城へ 対カミュ'},
    {'step': '12-K3', 'general': '騎馬A', 'source': 'ワフェルダ', 'cards': (),
     'target': 'アファニア', 'after': ('captured', 'ワフェルダ'),
     'note': '騎馬A アファニア城へ 対マラスキーノ'},
    {'step': '12-K4', 'general': '騎馬B', 'source': 'ブラックランド', 'cards': (),
     'target': 'ラグナグ', 'after': ('captured', 'ブラックランド'),
     'note': '騎馬B ラグナグ城へ'},
    {'step': '12-A2', 'general': HERO, 'source': 'ブラックランド', 'cards': (),
     'target': 'ヘリオポリス', 'after': ('captured', 'ブラックランド'),
     'note': '主人公 ヘリオポリス城へ'},
    {'step': '12-K5', 'general': '騎馬A', 'source': 'アファニア', 'cards': (),
     'target': 'ユーフォニア', 'after': ('captured', 'アファニア'),
     'note': '騎馬A ユーフォニア城へ'},
    {'step': '12-A3', 'general': HERO, 'source': 'ヘリオポリス', 'cards': (),
     'target': 'ディランダ', 'after': ('captured', 'ヘリオポリス'),
     'note': '主人公 ディランダ城を拠点に'},
    # owner 2026-12-11: 全城獲得後のボス出撃の拠点は ディランダ ではなく
    # ヘリオポリス にする (原典チャートは ディランダ)。12-A3 は ディランダ への
    # 唯一の中継 leg (legs(12)) なので残す。
    {'step': '12-B1', 'general': '騎馬A', 'source': 'ヘリオポリス',
     'cards': ('マグネガキン', 'ハリケーン', 'ファバード'),
     'target': 'ボス', 'after': ('all_captured',),
     'note': 'クーモン→スーモン→ボイルド ボス城攻略'},
)

# Battle tactics keyed by (chart step, enemy name). ``when_hp_at_most`` is
# the enemy HP read from the battle panel; ``open`` fires once at the start.
CHAPTER_1_TACTICS = (
    {'step': '1-V2', 'enemy': 'ガルバンゾー', 'card': 'フットバース', 'open': True,
     'note': 'ヴィーナス: ガルバンゾー出現時は開幕フットバース→白兵'},
    {'step': '1-C2', 'enemy': 'ガルバンゾー', 'card': 'ダイチスイム', 'when_hp_at_most': 13,
     'note': 'ココット: ガルバンゾーを白兵→敵HP13以下でダイチスイム'},
    {'step': '1-A2', 'enemy': 'ガルバンゾー', 'card': 'フットバース', 'when_hp_at_most': 24,
     'note': 'VSガルバンゾー 白兵→敵ＨＰ２４でフットバース'},
    {'step': '1-C2', 'enemy': 'タピオカ', 'card': 'ダイチスイム', 'open': True,
     'note': '開幕ダイチスイムとブラッキー使用→白兵'},
    {'step': '1-C2', 'enemy': 'タピオカ', 'card': 'ブラッキー', 'open': True,
     'note': '開幕ダイチスイムとブラッキー使用→白兵'},
    {'step': '1-B1', 'enemy': 'クイーン', 'card': 'クースカン', 'after_clash': True,
     'note': '白兵で一回ぶつかり合う→すぐにクースカン'},
    {'step': '1-B1', 'enemy': 'クイーン', 'card': 'ノリウツール', 'after_card': 'クースカン',
     'note': '続けてノリウツールを使用して撃破'},
)

CHAPTER_2_TACTICS = (
    {'step': '2-C1', 'enemy': 'エピィ', 'card': 'フットバース', 'open': True,
     'note': '開幕フットバースで卵を落とし白兵'},
    {'step': '2-B1', 'enemy': 'にせヒーロー', 'card': 'クースカン', 'open': True,
     'note': '①開幕クースカン'},
    {'step': '2-B1', 'enemy': 'にせヒーロー', 'card': 'イッテツーン', 'after_card': 'クースカン',
     'note': '②続けてイッテツーン'},
    {'step': '2-B1', 'enemy': 'にせヒーロー', 'card': 'ノリウツール', 'after_card': 'イッテツーン',
     'note': '③続けてノリウツールで撃破'},
)

CHAPTER_3_TACTICS = (
    {'step': '3-V1', 'enemy': 'ペコリーノ', 'card': 'グリンボー', 'when_hp_at_most': 68,
     'note': '白兵→HP68でグリンボーx2'},
    {'step': '3-A1', 'enemy': 'ジェラート', 'card': 'グリンボー', 'when_hp_at_most': 39,
     'note': '白兵→HP39でグリンボー'},
    {'step': '3-B1', 'enemy': 'プリンス', 'card': 'クースカン', 'open': True,
     'note': '①開幕クースカン'},
    {'step': '3-B1', 'enemy': 'プリンス', 'card': 'クースカン', 'after_card': 'クースカン',
     'note': '②続けてクースカン'},
    {'step': '3-B1', 'enemy': 'プリンス', 'card': 'ゼンマイン', 'when_hp_at_most': 25,
     'note': '④敵兵士1人でゼンマイン'},
)

CHAPTER_5_TACTICS = (
    {'step': '5-B1', 'enemy': 'だいまおう', 'card': 'マグネガキン', 'open': True,
     'note': '開幕マグネガキン'},
    {'step': '5-B1', 'enemy': 'だいまおう', 'card': 'ファバード', 'when_hp_at_most': 83,
     'note': 'HP83以下でファバード（食いしばり対策）'},
)

CHAPTER_6_TACTICS = (
    {'step': '6-C1', 'enemy': 'マフィン', 'card': 'グリンボー', 'open': True,
     'note': '開幕グリンボー2発で速攻'},
    {'step': '6-C1', 'enemy': 'マフィン', 'card': 'グリンボー', 'open': True,
     'note': '開幕グリンボー2発で速攻（2発目）'},
)

BOSSES = {
    1: 'クイーン', 2: 'にせヒーロー', 3: 'プリンス', 4: '四季王',
    5: 'だいまおう', 6: 'ハードマン', 7: 'ランパイア', 8: 'ノブナーガ',
    9: 'ハデス', 10: 'だいとうりょう', 11: 'エッグママ', 12: 'クーモン',
}

_ORDERS = {
    1: CHAPTER_1_ORDERS, 2: CHAPTER_2_ORDERS, 3: CHAPTER_3_ORDERS,
    4: CHAPTER_4_ORDERS, 5: CHAPTER_5_ORDERS, 6: CHAPTER_6_ORDERS,
    7: CHAPTER_7_ORDERS, 8: CHAPTER_8_ORDERS, 9: CHAPTER_9_ORDERS,
    10: CHAPTER_10_ORDERS, 11: CHAPTER_11_ORDERS, 12: CHAPTER_12_ORDERS,
}

_TACTICS = {
    1: CHAPTER_1_TACTICS, 2: CHAPTER_2_TACTICS, 3: CHAPTER_3_TACTICS,
    5: CHAPTER_5_TACTICS, 6: CHAPTER_6_TACTICS,
}



def home_castle(chapter: int) -> str:
    """The player's home castle label for ``chapter`` (on-screen name)."""
    return HOME_CASTLES.get(chapter, HOME_CASTLES[1])


def boss_castle(chapter: int) -> str:
    """Navigation label of the boss castle for ``chapter``.

    The on-screen boss entry text is always 「ボスじょう」; this name is the
    CASTLES/order target used for map navigation and order matching.
    """
    return BOSS_CASTLES.get(chapter, BOSS_CASTLES[1])


# Chapter 9 is a single winding road: the black terrain on the stage map is
# impassable (GCGX 第9話「黒いところは進入不可なので、くねくねしながら１本道を
# 進軍することになる」), so a march can only go castle to adjacent castle.
# The order is the castle-name sentence the guide prints (「早く倒さぬとお城が
# ドンドン大きくなってしまうから急いで！」 = the table order of the castles).
# Source: public guide text; the first seven castles agree with a flood fill of
# the 130 px stage map, the tail does not (thin walls vanish at that scale).
# NOT measured in the game: re-check against the first live run.
CORRIDORS: dict[int, tuple[str, ...]] = {
    9: ('アルマムーン', 'ハヤク', 'タオ', 'サヌト', 'オシロガ', 'ドンドン',
        'オオキク', 'ナッテ', 'シマウ', 'カラ', 'イソ', 'イデ！'),
}
CORRIDOR_STEP = 1000     # distance units per road hop (``_distance`` on a road chapter)


def corridor(chapter) -> tuple[str, ...]:
    """The castles of a single-road chapter in march order, else ``()``."""
    return CORRIDORS.get(chapter, ())


def corridor_gap(chapter, a, b):
    """Road hops between two castles of the corridor, or None when off it."""
    road = corridor(chapter)
    if a in road and b in road:
        return abs(road.index(a) - road.index(b))
    return None


def corridor_neighbours(chapter, name) -> tuple[str, ...]:
    road = corridor(chapter)
    if name not in road:
        return ()
    i = road.index(name)
    return tuple(road[j] for j in (i - 1, i + 1) if 0 <= j < len(road))


def corridor_next(chapter, owned):
    """The first road castle (march order) that is not ours, or None.

    A lost castle in the middle of the road is the next target again: nothing
    beyond it can be reached while it is held by the enemy.
    """
    return next((c for c in corridor(chapter) if c not in owned), None)


# Chapter 11 (owner 2026-11-17): the back half of the map cannot be reached
# from the front castles. Every back-half castle is entered through the
# central hub タタール, so attacking one while the hub is the enemy's marches an
# army into terrain it cannot cross (g1190 2026-11-17: ゴンダル/マランマ/
# アルマムーンから トリフェ/ネペンテ へ出撃を繰り返し、いずれも戻っていた).
GATEWAYS = {
    11: {
        'hub': 'タタール',
        'front': ('アルマムーン', 'チリベット', 'タプロベイン',
                  'ジャンセニア', 'ゴンダル', 'マランマ'),
        'back': ('クラボニア', 'トリフェ', 'アエンタール', 'ネペンテ'),
    },
}


def gateway(chapter):
    """The chapter's central hub and the castle halves it separates, else None."""
    return GATEWAYS.get(chapter)


# Castles the hero moves to once they are ours: recruits join the hero's
# castle, so these chapter-specific recruiting bases must not be encoded in
# GATEWAYS (which carries chapter 11's front/back movement restrictions).
HERO_HUB_CASTLES = {
    1: 'ジョンリギ',
    2: 'ドミノーラ',
    4: 'ビクトリア',
    5: 'カルーン',
    8: 'おかざき',
    # 第12話（owner 指示）: ボス集結の拠点ヘリオポリスはハブ移動の宛先でもある。
    # ボス開放（ステージング開始）を待たず、ヘリオポリスが自城になった時点で
    # 主人公（と先行将軍）が移る。ステージングの主人公移動とは同一注文に統合される。
    12: 'ヘリオポリス',
}

# 第4話はアルマムーンからボス城へ直接行けないので、ボス攻略の経路になる
# ビクトリア/マラコビアの2城をハブ候補として先に確保する。hero_hub は
# ビクトリアを主ハブにし、マラコビアも第2候補として優先攻略する。
HERO_HUB_CANDIDATES = {
    4: ('ビクトリア', 'マラコビア'),
}


def hero_hub(chapter):
    """The castle the hero uses as this chapter's recruiting hub, else None."""
    hub = HERO_HUB_CASTLES.get(chapter)
    if hub is not None:
        return hub
    return (GATEWAYS.get(chapter) or {}).get('hub')


def hero_hub_candidates(chapter) -> tuple[str, ...]:
    """Hub castles that count as priority targets for ``chapter``."""
    listed = HERO_HUB_CANDIDATES.get(chapter)
    if listed:
        return tuple(listed)
    hub = hero_hub(chapter)
    return (hub,) if hub is not None else ()


# Chapter 12 (owner 2026-11-24): a boss march straight from the home castle is
# absorbed or camped by the terrain between, so the boss assault is staged at
# the chart's own boss source (12-B1). Owner 2026-12-11 moved that source from
# ディランダ (the original chart's 12-A3 target) to ヘリオポリス, so the staging
# and the mechanical boss plan, which both read 12-B1, stay on one castle.
# The speedrun chart is abolished (``orders`` is empty), so the interim planner
# never ran either; ``boss_staging`` reads the encoded orders.
# owner 2026-12-11: 主人公は本城から直行。拠点までの経路は アルマムーン →
# ヘリオポリス の1区間で、ブラックランドを経由しない。原典チャートの主人公の
# 中継 (12-A1, 12-A2) とは一致しないため、経路は注文から逆算せずここで決める。
STAGING_PATHS = {12: ('アルマムーン', 'ヘリオポリス')}
STAGING_CHAPTERS = frozenset(STAGING_PATHS)


def boss_staging(chapter):
    """``{'castle', 'path'}`` of a chapter's boss staging castle, else None.

    ``castle`` is the source of the boss order (12-B1); ``path`` is the
    chapter's ``STAGING_PATHS`` entry, the hero's march from home to it. A
    chapter without a boss order, or whose path does not run from its home
    castle to that source, has no staging.
    """
    path = STAGING_PATHS.get(chapter)
    if path is None:
        return None
    boss = next((o for o in measured_orders(chapter) if is_boss_castle(o['target'])), None)
    if boss is None:
        return None
    stage = boss['source']
    if len(path) < 2 or path[0] != home_castle(chapter) or path[-1] != stage:
        return None
    return {'castle': stage, 'path': tuple(path)}


GUARD_FREE_CHAPTERS = frozenset({1, 2, 3, 9})


def sender_min(chapter=None) -> int:
    """Generals a castle must hold before it may send one (2, or 1 when guard-free)."""
    return 1 if guard_free(chapter) else 2


def guard_free(chapter=None) -> bool:
    """Whether a castle may send its last general (owner 2026-11-09).

    Chapters 1-3 start too short-handed for the keep-one-defender rule,
    and chapter 9's road puts every rear castle behind the front. The owner
    stated the one-general limit is not a game rule. This predicate is only
    about the defender floor; chapter-9 cursor-order shortcuts are separate.
    """
    if chapter is None:
        memory = _MAP_MEMORY.get()
        chapter = memory.get('chapter') if isinstance(memory, dict) else None
    return chapter in GUARD_FREE_CHAPTERS


def corridor_march(chapter=None) -> bool:
    """Whether the chapter-9 mechanical road march owns movement."""
    if chapter is None:
        memory = _MAP_MEMORY.get()
        chapter = memory.get('chapter') if isinstance(memory, dict) else None
    return bool(guard_free(chapter) and corridor(chapter))


def cursor_order_sortie(chapter=None) -> bool:
    """Whether sorties may use the chapter-9 top-down cursor shortcut."""
    return corridor_march(chapter)


# Owner 2026-11-02: the speedrun chart's order list was misleading progress
# (orders waiting on conditions while castles stayed uncaptured), so castles
# are taken mechanically, nearest first (``replan.interim_candidates``).
# Chapter 4 (four boss sites) has no generic boss castle, so its boss assault
# still comes from the chart. Chapter 5's situation rules were verified
# on the chart-driven path, so its measured orders drive the run too.
# Chapter 9 (a moving boss, a single road) runs mechanically along
# ``CORRIDORS``; its boss cell is the Y-view skull.
# DOCICH_HANJUKU_SPEEDRUN_CHART=1 restores the chart everywhere.
SPEEDRUN_CHART_ENV = 'DOCICH_HANJUKU_SPEEDRUN_CHART'
CHART_ONLY_CHAPTERS = frozenset({4, 5})


def speedrun_enabled(chapter=None) -> bool:
    """Whether the speedrun chart's orders drive ``chapter`` (default: no)."""
    return os.environ.get(SPEEDRUN_CHART_ENV) == '1' or chapter in CHART_ONLY_CHAPTERS


def measured_orders(chapter: int):
    """The chart's measured orders, whether or not they drive the run.

    Returns an empty tuple for an unmeasured chapter. In a partially measured
    chapter, filters out each order whose source or target is absent, so no
    navigation can use unmeasured coordinates. Fully measured chapters
    return all their chart orders. Chapter 3's road table is read from here.
    """
    cells = castles(chapter)
    if not cells:
        return ()
    return tuple(o for o in _ORDERS.get(chapter, ())
                 if o['source'] in cells and o['target'] in cells)


def orders(chapter: int):
    """The speedrun chart orders in force for ``chapter`` (none once abolished)."""
    return measured_orders(chapter) if speedrun_enabled(chapter) else ()


def boss_sites(chapter: int) -> tuple[str, ...]:
    """Location identities, independently of chapter 4's random occupants."""
    if chapter == 4:
        from .hanjuku_map_sources import SOURCE_BOSS_SITES
        return SOURCE_BOSS_SITES[4]
    return (boss_castle(chapter),)


def is_boss_castle(name) -> bool:
    return name in BOSS_CASTLES.values() or name in boss_sites(4)


def boss_bridge_sources(chapter: int) -> tuple[str, ...]:
    """Castles that can march straight to a boss (measured boss legs' sources).

    owner 2026-11-28: 第4話は最初からボス城が出現しており、アルマムーンからは
    直接行けない。ボスへ行くための経由城（アルカ/ネクスドリア/フヌイヌム/
    ミヒラギアン）を確保すればよく、他の敵城を攻める必要はない。
    """
    return tuple(dict.fromkeys(
        order['source'] for order in measured_orders(chapter)
        if is_boss_castle(order.get('target'))))


def all_orders(chapter: int):
    """Encoded orders without the measurement gate (tests, docs, review)."""
    return _ORDERS.get(chapter, ())


def tactics(chapter: int):
    return _TACTICS.get(chapter, ())


def _map_point(value):
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(v) is int and abs(v) <= 4096 for v in value))


def verified_castles(mem, chapter):
    """Read a bounded run-scoped receipt; never import an observer or flow."""
    identity = run_identity(mem.get('_run_identity'))
    data = mem.get('map_registration') or {}
    if (identity is None or not isinstance(data, dict) or data.get('schema') != MAP_SCHEMA
            or data.get('identity') != identity or data.get('chapter') != chapter
            or chapter != mem.get('chapter') or not _MAP_DIGEST.fullmatch(str(data.get('origin_frame', '')))):
        return {}
    records = data.get('castles')
    if not isinstance(records, dict) or len(records) > 32:
        return {}
    out = {}
    for name, proof in records.items():
        if (name not in map_sources.SOURCE_CASTLES.get(chapter, {}) or not isinstance(proof, dict)
                or proof.get('name') != name or proof.get('evidence') != 'native_castle_status'
                or not _map_point(proof.get('position')) or proof.get('readings') != 2
                or not all(_MAP_DIGEST.fullmatch(str(proof.get(k, '')))
                           for k in ('field_frame', 'status_frame'))):
            return {}
        position = tuple(proof['position'])
        if any(sum(abs(a-b) for a,b in zip(position, old)) < 24 for old in out.values()):
            return {}
        out[name] = position
    return out


# Chapter 9's boss moves, so it has no reusable static coordinate. The Y view
# draws it with the same skull sprite as chapter 3's boss; the map flow
# measures that position each month (two equal readings) and registers it
# here. The value expires when the reading ages out (the orchestrator clears
# it) or the chapter changes, so a stale cell can never authorize an attack.
MOVING_BOSS_CHAPTER = 9
# Chapters whose boss cell is an estimate may take a Y-view measured cell.
# Chapter 6's secret-base cell is the v449 measured entry aim and chapter
# 12's temple cell is WRAM- and entry-measured (CH12_TEMPLE_CELLS); their
# skull readings sit off the entry tile.
MOVEABLE_BOSS_CELL_CHAPTERS = frozenset({7, 8, 9, 10, 11})
# A moving boss's measurement stays usable for about half a month of
# observations; the map flow refreshes it on every Y view, so a moved boss
# ages out quickly. Static bosses keep their measured cell for the chapter.
MOVING_BOSS_TICKS = 1200
DYNAMIC_BOSS_CELLS: dict[int, tuple[int, int]] = {}


def set_boss_cell(chapter, cell):
    """Record (or clear with None) a Y-view measured boss cell for ``chapter``.

    Only a chapter whose chart cell is an estimate accepts one: the probe
    chapters (7, 8, 10, 11) and the moving boss (9). Chapters 1-6 and 12
    have measured cells already, and a skull-derived cell can sit ~2 tiles off
    the castle tile (chapter 4's sites, chapter 12's temple), so a measurement
    must never replace them.
    """
    if type(chapter) is not int or chapter not in CASTLE_NAMES:
        return None
    if chapter not in MOVEABLE_BOSS_CELL_CHAPTERS:
        # A process that stored the chapter's reading under older code must
        # not keep serving it.
        DYNAMIC_BOSS_CELLS.pop(chapter, None)
        return None
    if cell is None:
        DYNAMIC_BOSS_CELLS.pop(chapter, None)
        return None
    try:
        x, y = int(cell[0]), int(cell[1])
    except (TypeError, ValueError, IndexError):
        DYNAMIC_BOSS_CELLS.pop(chapter, None)
        return None
    if not (0 <= x <= 2047 and 0 <= y <= 2047):
        DYNAMIC_BOSS_CELLS.pop(chapter, None)
        return None
    DYNAMIC_BOSS_CELLS[chapter] = (x, y)
    return (x, y)


def moving_boss_cell(chapter):
    """The Y-view measured boss cell for ``chapter``, or None."""
    return DYNAMIC_BOSS_CELLS.get(chapter) if type(chapter) is int else None


# Backwards-compatible name used by the chapter-9 moving-boss flow.
set_moving_boss_cell = set_boss_cell


def castles(chapter: int) -> dict:
    static = CASTLES.get(chapter, {})
    memory = _MAP_MEMORY.get()
    if _MAP_APPROX.get() and not (isinstance(memory, dict) and memory.get('approx_fallback')):
        static = {**CASTLES_APPROX.get(chapter, {}), **static}
    if chapter in (4, 9):
        # A generic chapter-4 point cannot identify four separate sites.
        # Chapter 9's moving boss has no reusable static coordinate; only the
        # measured dynamic cell below may stand in for it.
        static = {n: p for n, p in static.items() if n != boss_castle(chapter)}
    if chapter in DYNAMIC_BOSS_CELLS:
        # A Y-view measured boss cell (the skull sprite) is exact evidence for
        # any chapter and replaces an approximate chart cell.
        static = {**static, boss_castle(chapter): DYNAMIC_BOSS_CELLS[chapter]}
    memory = _MAP_MEMORY.get()
    if memory is None:
        return static
    measured = verified_castles(memory, chapter)
    return {**measured, **static} if measured else static


MARCH_BLOCK_RADIUS = 48    # px: an own castle this near the straight march stops it


def march_blocker(chapter, source, target, owned):
    """The own castle nearest ``target`` lying on the source→target march.

    g1097 2026-11-02 (owner: オトラントから出ないとかいけつにならない):
    every アルマムーン→クロチェット march was absorbed at オトラント — the
    own castle sitting on the path — while the only measured arrival was the
    オトラント-launched 5-Z2; アルマムーン→プトレマイス stalled at バスカビル
    the same way. Blocking is checked geometrically from measured coords.
    """
    castles_ = castles(chapter)
    try:
        sx, sy = castles_[source]
        tx, ty = castles_[target]
    except (KeyError, TypeError):
        return None
    dx, dy = tx - sx, ty - sy
    seg2 = dx * dx + dy * dy
    if not seg2:
        return None
    best = None
    for c in owned - {source, target}:
        pos = castles_.get(c)
        if not pos:
            continue
        cx, cy = pos
        t = ((cx - sx) * dx + (cy - sy) * dy) / seg2
        if not 0.05 < t < 0.95:
            continue
        if abs((cx - sx) * dy - (cy - sy) * dx) / seg2 ** 0.5 < MARCH_BLOCK_RADIUS:
            if best is None or t > best[0]:
                best = (t, c)
    return best[1] if best else None


def march_blocked(chapter, source, target, owned):
    return march_blocker(chapter, source, target, owned) is not None
