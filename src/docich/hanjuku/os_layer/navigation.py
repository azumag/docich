"""OS層: map cursor navigation toward a goal chosen by a higher layer.

Bounded cursor holds, stuck detection, ring search, the Y world-map jump and
roof alignment. Given a goal cell this module produces the next pad input; it
does not pick the goal.
"""
from __future__ import annotations

from .screen import Screen, castle_roofs
from ... import hanjuku_chart as chart
from ..decision_log import _record, _tally
from .commands import FPS, pad
from .readers import UNDER_CURSOR_PX, _cursor, world_cursor, world_flags
from .world import _apply_world_flags, _hero_castle, update_world
from ..state.regions import flow as _flow, plan as _plan_region


MAX_HOLD_FRAMES = 28          # 1 px/frame below 30 frames; beyond it accelerates
COARSE_HOLD_FRAMES = 56       # far moves may use the acceleration band
COARSE_DISTANCE_PX = 80       # fine control resumes inside this remaining distance
COARSE_ACCEL_NUM = 3          # conservative 1.5 px/frame estimate after the first
COARSE_ACCEL_DEN = 2          # unaccelerated band; the roof anchor corrects drift
ARRIVE_PX = 4                 # roofs are only a few px wide; Y landings align separately


# Replayed from a g1754 save (2026-12-22): on the screen the cursor moves 1 px a
# frame for 32 frames and 2 px a frame after that, on each axis and diagonally;
# the whole-map view moves half of it. A release starts again at 1 px.
SLOW_FRAMES = 32
SCREEN_HOLD_FRAMES = 96       # 1.6 s, 160 px: one look per press at the least
SCREEN_BOX = ((24, 232), (40, 200))   # beyond it the camera scrolls instead


def _screen_motion_px(frames):
    return frames if frames <= SLOW_FRAMES else 2 * frames - SLOW_FRAMES


def _screen_hold_frames(px):
    """The longest hold that does not pass ``px``."""
    px = int(px)
    return min(px if px <= SLOW_FRAMES else (px + SLOW_FRAMES) // 2, SCREEN_HOLD_FRAMES)


def screen_hold_plan(px_x, px_y):
    """Frames per axis that cover both distances with one diagonal and one rest.

    ``_diag_actions`` presses the shared frames together and then the rest, and
    the rest starts slow again.
    """
    short, far = sorted((int(px_x), int(px_y)))
    shared = _screen_hold_frames(short)
    total = min(shared + _screen_hold_frames(far - _screen_motion_px(shared)),
                max(shared, SCREEN_HOLD_FRAMES))
    return (total, shared) if px_x >= px_y else (shared, total)


def _planned_motion_px(frames, other_frames):
    shared = min(frames, other_frames)
    return _screen_motion_px(shared) + _screen_motion_px(frames - shared)


def _hold_motion_px(frames):
    """Conservative world px expected from one continuous directional hold."""
    if frames <= MAX_HOLD_FRAMES:
        return frames
    return MAX_HOLD_FRAMES + int((frames - MAX_HOLD_FRAMES) * COARSE_ACCEL_NUM / COARSE_ACCEL_DEN)


def _nav_hold_frames(distance):
    """Long holds only while far away, never estimating past the target cell."""
    cap = COARSE_HOLD_FRAMES if distance >= COARSE_DISTANCE_PX else MAX_HOLD_FRAMES
    frames = min(int(distance), cap)
    while frames > 1 and _hold_motion_px(frames) > distance:
        frames -= 1
    return frames


def _axis_motion_px(frames, other_frames):
    """Expected px for one axis of the emitted diagonal/residual action shape.

    The input adapter releases keys between actions, so acceleration does not
    carry from the shared diagonal press into a single-axis residual.  Estimate
    the two physical holds separately; a one-action move stays continuous.
    """
    if not frames:
        return 0
    if not other_frames:
        return _hold_motion_px(frames)
    shared = min(frames, other_frames)
    moved = _hold_motion_px(shared)
    if frames > shared:
        moved += _hold_motion_px(frames - shared)
    return moved


UNVERIFIED_LIMIT = 3                  # unanchored arrivals held before confirming anyway
NAV_STILL_LIMIT = 3                   # pressed frames with no motion before distrusting the cell
NAV_RECOVER_LIMIT = 4                 # SELECT recoveries per order step before abandoning it


def _nav_stuck(screen, mem, world, s):
    """Distrust a cell that pressing no longer changes.

    g401 21:31: one roof at the top-left (the home castle) was voted as ジョンリギ, so
    the cell said アルマムーン was below; the cursor sat pinned at the map's
    bottom-right corner on open sea and "down" was pressed for 16 minutes.
    When neither the screen cursor nor the cell moves across pressed frames,
    drop to the inland search, which only re-anchors on two or more roofs.
    """
    key = [list(s), list(world)]
    pressed = bool(mem.get('nav_pressed'))
    still = pressed and mem.get('nav_prev') == key
    mem['nav_prev'] = key
    mem['nav_still'] = int(mem.get('nav_still') or 0) + 1 if still else 0
    mem['nav_pressed'] = False
    if mem['nav_still'] < NAV_STILL_LIMIT:
        return False
    mem['nav_still'] = 0
    mem['uncertain'] = True
    mem.pop('castle_verified', None)   # a lost position voids the source check
    mem['nav_search'] = True
    mem.pop('nav_search_leg', None)
    mem.pop('anchor', None)
    _record(mem, 'nav_stuck', screen=screen.kind,
            observed_metric={'cursor': list(world), 'screen_cursor': list(s),
                             'roofs': mem.get('roofs_seen'), 'pressed_frames': NAV_STILL_LIMIT},
            reason='押してもカーソルも推定位置も動かないため位置推定を捨て、内陸を探索して複数の屋根で再特定する')
    return True


def _recoveries(mem, step) -> int:
    """SELECT recoveries already spent on ``step`` (0 without a step)."""
    if not step:
        return 0
    return int((mem.get('nav_recovers') or {}).get(step) or 0)


def _note_recovery(mem, step) -> None:
    if not step:
        return
    recovers = mem.setdefault('nav_recovers', {})
    recovers[step] = int(recovers.get(step) or 0) + 1


SEARCH_RING_PX = 120                  # spiral step around the castles' centroid
SEARCH_RINGS = 4


def _search_goal(mem):
    """Search waypoint: the castles' centroid (inland), then a widening
    square spiral around it. g389 16:41: reaching the centroid by dead
    reckoning alone still showed only water, and the old up/down nudge there
    never uncovered a roof."""
    cells = list(chart.castles(mem.get('chapter') or 1).values())
    cx, cy = sum(x for x, _ in cells) // len(cells), sum(y for _, y in cells) // len(cells)
    leg = int(mem.get('nav_search_leg') or 0)
    if leg <= 0:
        return (cx, cy)
    ring = (leg - 1) // 4 % SEARCH_RINGS + 1
    ux, uy = ((0, -1), (1, 0), (0, 1), (-1, 0))[(leg - 1) % 4]
    return (cx + ux * ring * SEARCH_RING_PX, cy + uy * ring * SEARCH_RING_PX)



def _diag_actions(x_btn, fx, y_btn, fy):
    """Pad actions for a two-axis move: one simultaneous diagonal press for the
    shared frames, then the residual single-axis press.

    A serial ``[pad(x), pad(y)]`` costs the sum of both holds; the RetroArch
    adapter accepts combined buttons, so the overlap is pressed once. The
    per-axis frame totals are identical either way.  ``nav_step`` still
    integrates the diagonal and residual holds separately because the input
    adapter releases keys between actions and acceleration does not carry over.
    """
    diag = min(fx, fy)
    actions = []
    if fx and fy:
        actions.append({'type': 'pad', 'buttons': [x_btn, y_btn],
                        'hold_ms': max(16, round(diag * 1000 / FPS))})
    if fx > diag:
        actions.append(pad(x_btn, fx - diag))
    if fy > diag:
        actions.append(pad(y_btn, fy - diag))
    return actions


def nav_step(screen: Screen, mem, frame, goal, goal_name=None, step=None):
    """Holds toward ``goal`` (map cell); 'arrived' within ARRIVE_PX.

    After a failed castle menu (``nav_search``) the estimate is known to be
    wrong, typically pushed past the coast where no roof is visible (g358:
    the camera froze on open water for 140 s). Until roofs re-anchor, steer
    toward the castles' centroid instead of the goal so land comes into view.

    ``step`` names the order being driven: SELECT recoveries are counted per
    step and 'infeasible' is returned once ``NAV_RECOVER_LIMIT`` of them were
    spent without an anchor, so the caller can abandon the step instead of
    repeating the same recovery.
    """
    world = update_world(screen, mem, frame, goal_name)
    s = _cursor(screen)
    if not world or not s:
        return None
    if _nav_stuck(screen, mem, world, s):
        return None
    if mem.get('uncertain') and not mem.get('anchor'):
        mem['unanchored'] = int(mem.get('unanchored') or 0) + 1
    else:
        mem.pop('unanchored', None)
    hero_at = _hero_castle(mem)
    tick = int(mem.get('tick') or 0)
    select_due = (tick - int(mem.get('select_tick') if mem.get('select_tick') is not None else -SELECT_EVERY)
                  >= SELECT_EVERY)
    if (hero_at and mem.get('uncertain')
            and (mem.get('nav_search')
                 or (int(mem.get('unanchored') or 0) >= SELECT_AFTER and select_due))
            and screen.cursor and not screen.marker):
        # Owner hint: SELECT to find the cursor again. SELECT centres the
        # camera on the hero; with the hero's castle known, the cursor is on
        # that castle's cell, so the lost cell is re-placed at once instead
        # of wandering (g421: 11 minutes of cursor walking in 2 hours).
        if _recoveries(mem, step) >= NAV_RECOVER_LIMIT:
            # g1075 2026-10-29 (chapter 3): the cursor sat on open sea at the
            # screen's west edge, SELECT re-placed the estimate on アルマムーン
            # and the same left hold walked back to the edge. 266 nav_stuck
            # bursts, one every ~6 s, and 95 minutes without a sortie.
            return 'infeasible'
        _note_recovery(mem, step)
        mem['select_used'] = True
        mem['select_tick'] = tick
        mem['nav_last'] = None
        mem.pop('castle_verified', None)   # SELECT moved the cursor to the hero
        mem['cursor'] = list(chart.castles(mem.get('chapter') or 0)[hero_at])
        mem.pop('nav_search', None)
        mem.pop('nav_search_leg', None)
        _record(mem, 'select_to_hero', screen=screen.kind, target=hero_at,
                observed_metric={'cursor_before': list(world), 'screen_cursor': list(s),
                                 'hero_castle': hero_at, 'roofs': mem.get('roofs_seen')},
                reason='位置を見失ったためSELECTで主人公の城へカーソルを戻し、その城の座標から再開する')
        return [pad('select')]
    if (mem.get('uncertain') and mem.get('nav_search') and not mem.get('select_used')
            and screen.cursor and not screen.marker):
        # SELECT centres the camera on the hero, who is usually at or near a
        # castle: roofs come into view far sooner than an inland spiral from
        # a wrong cell (owner hint 2026-09-28, measured in the isolated
        # emulator: the cursor lands at the screen centre). The jump is not
        # our measured motion, so nothing is integrated for it.
        if _recoveries(mem, step) >= NAV_RECOVER_LIMIT:
            return 'infeasible'
        _note_recovery(mem, step)
        mem['select_used'] = True
        mem['nav_last'] = None
        # SELECT moved the cursor to the hero's position, not the source: an
        # earlier しろ-list verification of the source no longer holds (g1546
        # 2026-12-09: イデ！ was taken for サヌト and its generals sent away).
        mem.pop('castle_verified', None)
        _record(mem, 'select_to_hero', screen=screen.kind,
                observed_metric={'cursor': list(world), 'screen_cursor': list(s),
                                 'roofs': mem.get('roofs_seen')},
                reason='位置を見失ったためSELECTで主人公の周辺を映し、屋根で再特定する')
        return [pad('select')]
    search = bool(mem.get('uncertain') and mem.get('nav_search'))
    if search:
        goal = _search_goal(mem)
    dx, dy = goal[0] - world[0], goal[1] - world[1]
    if search and abs(dx) <= ARRIVE_PX and abs(dy) <= ARRIVE_PX:
        # Waypoint reached with no anchor yet: go on to the next spiral leg.
        # The record keeps a snapshot of what the camera shows (evidence).
        mem['nav_search_leg'] = int(mem.get('nav_search_leg') or 0) + 1
        _record(mem, 'nav_search_leg', screen=screen.kind,
                observed_metric={'leg': mem['nav_search_leg'], 'cursor': list(world),
                                 'screen_cursor': list(s), 'roofs': mem.get('roofs_seen')},
                reason='屋根が見つからないため探索点を内陸の渦巻きの次の点へ進める')
        goal = _search_goal(mem)
        dx, dy = goal[0] - world[0], goal[1] - world[1]
    if abs(dx) <= ARRIVE_PX and abs(dy) <= ARRIVE_PX:
        held = int(mem.get('unverified') or 0)
        if mem.get('anchor') and not mem.get('uncertain'):
            mem.pop('unverified', None)
            return 'arrived'
        if held < UNVERIFIED_LIMIT and (mem.get('uncertain') or (mem.get('roofs_seen') or 0) >= 2):
            # Dead reckoning alone reached the cell. Camera scrolls at the
            # screen edge are only estimated, so the error builds up (g403
            # 23:04: ココット was sent ~60 px north of ジョンリギ) and a roof
            # anchor more than 48 px away is then refused. Distrust the cell
            # so the next roof reading re-anchors it before confirming.
            # Bounded: with no roof in view (a clipped goal at the screen
            # edge) nudging looped for 70 s (g403 23:24, v12).
            mem['uncertain'] = True
            mem['unverified'] = held + 1
            _record(mem, 'arrival_unverified', screen=screen.kind,
                    observed_metric={'cursor': list(world), 'screen_cursor': list(s),
                                     'roofs': mem.get('roofs_seen'), 'held': held + 1},
                    reason='屋根で位置を確認できないまま到着と推定したため、決定せず屋根で再特定する')
            mem['nav_last'] = {'screen': list(s), 'expected': [0, 0], 'search': search,
                               'tick': int(mem.get('tick') or 0), 'kind': screen.kind}
            return [pad('up', 12)] if s[1] > 100 else [pad('down', 12)]
        mem.pop('unverified', None)
        mem['uncertain'] = False
        return 'arrived'
    axis_moves = []
    signs = [0, 0]
    for axis, d, neg, pos in ((0, dx, 'left', 'right'), (1, dy, 'up', 'down')):
        if abs(d) > ARRIVE_PX:
            frames = _nav_hold_frames(abs(d))
            axis_moves.append((pos if d > 0 else neg, frames))
            signs[axis] = 1 if d > 0 else -1
        else:
            axis_moves.append((None, 0))
    (x_btn, fx), (y_btn, fy) = axis_moves
    motion = _axis_motion_px
    if screen.kind == 'map' and all(low <= at + d <= high for at, d, (low, high) in zip(s, (dx, dy), SCREEN_BOX)):
        # The goal is on this screen: no scroll to estimate, go in one press.
        # The sortie marker of ``map_target`` has another speed.
        fx, fy = screen_hold_plan(abs(dx) if fx else 0, abs(dy) if fy else 0)
        motion = _planned_motion_px
    expected = [signs[0] * motion(fx, fy), signs[1] * motion(fy, fx)]
    actions = _diag_actions(x_btn, fx, y_btn, fy)
    mem['nav_last'] = {'screen': list(s), 'expected': expected, 'search': search,
                       'tick': int(mem.get('tick') or 0), 'kind': screen.kind}
    mem['nav_pressed'] = bool(actions)
    # A measured directional hold: keep the short observation cycle so the
    # walk does not idle ~1 s between steps (recall camp walk, G cursor).
    if actions:
        mem['_nav_hold_feedback'] = {'kind': screen.kind, 'actions': actions}
    return actions


# Y jump (owner hint 2026-09-28: "select the castle on the Y map instead of
# moving the cursor"). Measured in the isolated emulator: the Y view shows a
# cursor - a white dashed ring on the map, gold-cornered G while choosing a
# sortie target - centred at cell/8 + offset; the D-pad moves it 0.5 px per
# frame and A returns with the map cursor (or target marker) on that cell.
# Jumps to キカンドン, ジョンリギ, スペンソニア and アルマムーン landed 4-9 px from
# each roof, and the target marker 5 px from キカンドン's roof. Roof-based
# cursor motion was the source of most mis-sorties (lone-roof mix-ups,
# edge-scroll drift of ~60 px), so far goals go through Y instead.
Y_JUMP_OFFSET = chart.Y_JUMP_OFFSET
Y_JUMP_FAR = 48                # world px from the goal before a jump is worth it
Y_JUMP_LIMIT = 6               # jumps per order and screen mode (reset when the order starts).
Y_JUMP_TOTAL_LIMIT = 18        # jumps per order and mode for the whole run (never reset).
                               # 2 ran out mid-order and left roof walking (g421 15:25: SELECT loops)
Y_JUMP_MOVES = 8               # D-pad steps inside one jump before confirming anyway
Y_JUMP_PROGRESS_GRACE = 4      # extra moves allowed while the residual keeps falling
# A moving-boss cell can sit farther from the jump origin than a castle, and
# an orbit ambush point can be on the far side of the island. The Y cursor
# moves about one view pixel per press, so a jump across the island needs tens
# of presses. Live g1288 2026-11-21 01:1x-01:3x: every waypoint jump stopped at
# moves=24 with residual 18-27 view px and the boss sortie was cancelled, so
# no new wave ever launched and the remembered wave went stale. 64 covers the
# whole map with a bounded budget (~64 observations worst case).
BOSS_JUMP_MOVES = 64
Y_JUMP_WAIT = 6                # frames without a readable cursor before closing Y
Y_JUMP_FINAL_TOL = 3.0         # view px: beyond this at the move limit the jump is abandoned
CH10_RELAY_LEGS_LIMIT = 8      # confirmed chapter-10 relay destinations kept for roofless-camp protection
Y_JUMP_OPEN_GRACE = 6          # observations the old screen may still show after Y
Y_JUMP_TOL = 1.0               # view px (8 world px); roofs close the rest. 0.5 oscillated
Y_JUMP_STILL_LIMIT = 3         # readable observations unchanged after directional inputs
Y_JUMP_INTERRUPTED_TICKS = 30  # an unseen jump this old was cut by other screens, not refused


def observe_jump_foreground(screen, mem):
    """A readable foreground event is evidence that Y was interrupted.

    Unknown/fade frames and the map itself do not release a failed jump.
    Keep the attempt budget, and never release a stationary/unreadable cursor.
    Also accept a fresh event after hot-loading an old zero-move view_closed
    receipt, so the live order can recover without rewriting runtime state.
    """
    if not screen.kind or screen.kind in ('map', 'map_target', 'world_map', 'unknown'):
        return
    active = _plan_region(mem).get('active')
    jump = mem.get('y_jump') or {}
    if active and jump.get('step') == active:
        jump['foreground_interrupted'] = True
    last = mem.get('y_jump_last') or {}
    if (active and last.get('step') == active and last.get('why') == 'view_closed'
            and not int(last.get('moves') or 0)):
        last['foreground_interrupted'] = True


def _note_failed_jump(mem, jump, why):
    """Remember the closed jump so a view that never moved is not reopened.

    Y is a toggle: reopening it after a close that moved nothing only toggles
    the view again (g1075 2026-10-28: 69 closes at 0 moves, ~1 minute of Y
    blinking per order while the ring cursor sat still on the sea).
    """
    last = {'step': jump.get('step'), 'mode': jump.get('mode'),
            'moves': int(jump.get('moves') or 0), 'why': why,
            'tick': int(mem.get('tick') or 0)}
    if jump.get('foreground_interrupted'):
        last['foreground_interrupted'] = True
    mem['y_jump_last'] = last


def _close_target_jump(mem, jump):
    """Mark a target jump closed by our own Y so its fade keeps the default A.

    Closing the view returns to the sortie target picker with the field marker
    wherever the world cursor stopped. g1163 2026-11-11 07:59:47: the generic A
    on that unreadable fade decided the target there, ビシソワーズ left for an
    unplanned spot and the launched_unconfirmed order held the chapter-9 plan
    (``chart_interim_hold``) with no input.
    """
    if jump.get('mode') == 'target':
        mem['y_jump_target_closed'] = {'step': jump.get('step'), 'tick': mem.get('tick')}
    return [pad('y')]



def forget_target_placement(mem, step=None):
    """Drop a target-marker placement that an interruption made stale.

    The map cursor and a Y-view confirmation are receipts for the screen that
    produced them. When a battle (or a month menu/event) takes the screen, the
    destination picker comes back with its marker wherever the game left it,
    while ``cursor``/``y_jumped`` still name the pre-interruption cell. The
    resumed picker then reads that old placement as "already arrived" and the
    sortie goes to a cell offset from the planned one (v664 g1163: a month
    menu, then a defense; the retained オシロガ cell sent シュゼット to a
    cliff). Forget both so the target is found again by a fresh Y jump.

    ``step`` bounds the per-order receipts; without it (a battle whose order
    ownership is already settled) every placement is stale and is dropped.
    The cursor is always dropped: it is a camera estimate for that screen.
    """
    mem.pop('cursor', None)
    near = mem.get('near_goal')
    if not isinstance(near, dict) or step is None or near.get('step') == step:
        mem.pop('near_goal', None)
    if step is None:
        mem.pop('y_jumped', None)
        mem.pop('y_jumped_res', None)
        mem.pop('y_jump_target_confirmed', None)
        mem.pop('y_jump_target_closed', None)
    else:
        for key in ('y_jumped', 'y_jumped_res'):
            bucket = mem.get(key)
            if isinstance(bucket, dict):
                bucket.pop(step, None)
        for key in ('y_jump_target_confirmed', 'y_jump_target_closed'):
            entry = mem.get(key)
            if isinstance(entry, dict) and entry.get('step') == step:
                mem.pop(key, None)
    if mem.get('y_jump_return') == 'target':
        mem.pop('y_jump_return', None)
    mem['uncertain'] = True


def _forget_failed_jump(mem, step, mode=None):
    """A new attempt of ``step`` may open the view again.

    The toggle guard in ``_want_y_jump`` belongs to one attempt, like the jump
    count. g1075 2026-10-29 13:31: the boss target view closed early, the
    immediate second Y showed nothing (0 moves), and that record outlived the
    cancel and the order restart: the 13:36 retry walked to ボス without a
    jump, and a boss target is only confirmed by a Y jump.
    """
    last = mem.get('y_jump_last') or {}
    if last.get('step') == step and (mode is None or last.get('mode') == mode):
        mem.pop('y_jump_last', None)


def _drop_stale_y_jump(screen, mem):
    """Back on a map screen with a jump still open: the Y view was closed by
    something else (g419 08:45: an event ended it at 8 moves and the stale
    jump blocked every later jump for 10 minutes)."""
    jump = mem.get('y_jump')
    if not jump:
        return False
    # Right after Y the old screen is still shown for a frame or two; only a
    # jump that already saw the view, or has waited long, was closed early
    # (g419 09:52: every target jump was dropped 3 s after opening, 0 moves).
    if not jump.get('seen') and int(mem.get('tick') or 0) - int(jump.get('tick') or 0) < Y_JUMP_OPEN_GRACE:
        return True                      # the view is still opening: press nothing
    mem.pop('y_jump', None)
    if (not jump.get('seen') and not jump.get('foreground_interrupted')
            and int(mem.get('tick') or 0) - int(jump.get('tick') or 0) >= Y_JUMP_INTERRUPTED_TICKS):
        # g1075 2026-10-30 08:51-08:55: the target Y at 08:51:09 was cut by the
        # month turnover and a defense. Back on the target map 4 minutes later
        # it was noted as a 0-move close, so the retake walked from a stale
        # estimate and was cancelled. Nothing refused Y here: let it open
        # again, and drop the estimate the other screens made stale.
        # A jump a readable foreground event explains instead keeps its
        # cursor estimate and falls through to the receipted view_closed
        # path, which permits one retry within the existing budget.
        mem.pop('cursor', None)
        mem['uncertain'] = True
        _record(mem, 'y_jump_interrupted', chart_step=jump.get('step'), target=jump.get('goal'),
                screen=screen.kind,
                observed_metric={'moves': jump.get('moves'),
                                 'waited': int(mem.get('tick') or 0) - int(jump.get('tick') or 0)},
                reason='全体マップが一度も出ないまま他の画面が続いたため、ジャンプを開き直す')
        return False
    if jump:
        _note_failed_jump(mem, jump, 'view_closed')
        _record(mem, 'y_jump_failed', chart_step=jump.get('step'), target=jump.get('goal'),
                screen=screen.kind, observed_metric={'moves': jump.get('moves')},
                resulting_event='view_closed',
                reason='全体マップが決定前に閉じたためジャンプを中断として扱う')
    return False


def boss_probe_cell(mem, name, step=None):
    """The cell to aim at for ``name``: the chart cell or its probe candidate.

    The candidate belongs to the order (``mem['boss_step_probe']``), not to the
    chapter: several boss waves march at once, so each one may test a different
    tile instead of the whole chapter waiting for one tile at a time (v404).
    Once a measured entry fixed a candidate (``boss_probe_confirmed``), every
    step of the chapter aims at it.
    """
    chapter = mem.get('chapter') or 0
    index = chart.confirmed_boss_probe(mem)
    if index is not None and chart.is_boss_castle(name):
        fixed = chart.confirmed_boss_probe_cell(mem)
        if fixed is not None:
            return fixed
    if index is None:
        index = (mem.get('boss_step_probe') or {}).get(step) or 0
    cell = chart.boss_probe_cell(chapter, name, index)
    # Owner 2026-11-16: from the last corridor castle (イデ！) the direct march
    # to the moving boss is blocked by the cliffs, so every boss order launched
    # from a castle takes the first leg to the hero's home area (the northern
    # egg-repair house, the heart on the map). The second leg is the pursuit's
    # (flows/boss_pursuit), which aims the camped general at the boss cell
    # through the PURSUIT/RECALL pseudo-steps. Chapter 9 only.
    #
    # Measured 2026-11-17: the order's own ``boss_relaunch`` counter used to
    # switch an order to the boss cell after one failed attempt, and the ids of
    # live steps carried a counter of 1, so new generals went straight at the
    # boss cell (Y confirm 170.5, 93.5) and sat in the pocket beside イデ！.
    # With the first leg forced, ブリオッシュ and ジェラート camped north.
    if (chapter == 9 and chart.corridor(chapter) and name
            and chart.is_boss_castle(name)):
        if step in ('RECALL', 'PURSUIT'):
            if step == 'PURSUIT':
                aim = mem.get('pursuit_aim')
                if (isinstance(aim, (list, tuple)) and len(aim) == 2
                        and all(type(v) is int for v in aim)):
                    return (aim[0], aim[1])
            if step == 'RECALL':
                # A camp sent at the boss goes to the orbit cell nearest to it,
                # not to wherever the boss is now (flows/recall).
                aim = mem.get('recall_orbit_aim')
                if (isinstance(aim, (list, tuple)) and len(aim) == 2
                        and all(type(v) is int for v in aim)):
                    return (aim[0], aim[1])
            lead = mem.get('pursuit_lead') if step == 'PURSUIT' else None
            if (isinstance(lead, (list, tuple)) and len(lead) == 2
                    and all(type(v) is int for v in lead) and cell):
                return chart.ch9_boss_x_shifted(
                    chapter, (cell[0] + lead[0], cell[1] + lead[1]))
            return chart.ch9_boss_x_shifted(chapter, cell)
        corridor = chart.corridor(chapter) or ()
        last = chart.castles(chapter).get(corridor[-1]) if corridor else None
        if last:
            return chart.CH9_BOSS_WAYPOINT
    return cell


Y_JUMP_BLOCK_TICKS = 200   # observations (~5 min at 1.5 s) before a closed jump may be retried


def _jump_block_expired(mem, last) -> bool:
    """A closed jump blocks Y for this order only for a while.

    g1133 2026-11-05: one ``cursor_stationary`` close (05:14) stayed in
    ``y_jump_last`` for hours. The order was never restarted, so the block never
    cleared; it walked instead, and the walk was frozen at its own start cell, so
    the boss order launched nothing for over five hours. The block now lapses
    after ``Y_JUMP_BLOCK_TICKS``; the per-order and per-run jump budgets still
    bound the retries. A record without a tick (older state) is stamped on first
    sight and lapses from there.
    """
    now = int(mem.get('tick') or 0)
    stamped = last.get('tick')
    if type(stamped) is not int:
        last['tick'] = now
        return False
    return now - stamped >= Y_JUMP_BLOCK_TICKS


def _want_y_jump(mem, order, name, mode) -> bool:
    chapter = mem.get('chapter') or 0
    if chapter not in Y_JUMP_OFFSET or mem.get('y_jump'):
        return False
    # Owner 2026-11-16: neighbouring corridor castles used to skip the jump
    # because the destination marker was expected to sit on the same screen —
    # but the estimate drifts to the screen edge, a clipped roof is no proof,
    # and the accepted A sent the general to open ground (g1190: サヌト→オシロガ
    # and アルマムーン→ハヤク marched ~900 ticks and camped). Even adjacent
    # targets now jump: the Y view puts the marker on the measured cell and
    # the roofs only fine-tune it.
    # (Removed 2026-11-16: the corridor-adjacent early return.)
    plan_steps = {o.get('step') for o in (_plan_region(mem).get('chart_plan') or {}).get('orders') or ()}
    active = _plan_region(mem).get('active')
    if active and order['step'] != active and order['step'] not in plan_steps:
        # An order no plan and no active selection owns keeps its jump state
        # forever: g1133 2026-11-05 opened the Y view for the abandoned step
        # A:bf8c3dee:M97e81e 72 times in 2.5 minutes (always attempt 1). The
        # plan is empty while it is being rebuilt, so the active step is the
        # only order allowed to jump then.
        return False
    last = mem.get('y_jump_last') or {}
    if (last.get('step') == order['step'] and last.get('mode') == mode
            and ((not int(last.get('moves') or 0)
                  and not (last.get('why') == 'view_closed' and last.get('foreground_interrupted')))
                 or last.get('why') == 'cursor_stationary')
            and not _jump_block_expired(mem, last)):
        # The last jump for this order closed without moving the cursor. The
        # view is not opening or readable here, so walk instead of toggling Y.
        # A fresh foreground event explains a view_closed receipt, permitting
        # another attempt within the existing budget; it proves no arrival.
        return False
    key = f"{order['step']}:{mode}"
    # A tally survives even when the per-order jump counters do not (g1133
    # 2026-11-05: the same order re-opened the Y view 22 times a minute because
    # y_jumps was reset on every plan rebuild, issue #3417).
    totals = mem.get('y_jumps_total') or {}
    if ((mem.get('tally') or {}).get(f'yjump:{key}', 0) >= Y_JUMP_TOTAL_LIMIT
            or int(totals.get(key) or 0) >= Y_JUMP_TOTAL_LIMIT):
        # Two stores: the tally survives in this run, the plain dict survives
        # a reload; either one reaching the cap stops the jumps.
        return False
    if ((mem.get('y_jumps') or {}).get(key, 0) >= Y_JUMP_LIMIT
            and last.get('step') == order['step'] and last.get('mode') == mode
            and last.get('why') == 'cursor_stationary'
            and _jump_block_expired(mem, last)):
        # v434 expiry alone could not help: the stationary close sets the
        # per-order counter to Y_JUMP_LIMIT, so the budget check below kept
        # blocking the retry the cooldown was meant to allow. g1133 boss map
        # jump sat at 6 of 6 for hours with the walk frozen, so allow exactly
        # one retry here; a fresh stationary close sets the counter back.
        mem['y_jumps'][key] = Y_JUMP_LIMIT - 1
        _record(mem, 'y_jump_block_retry', chart_step=order['step'], target=name,
                observed_metric={'mode': mode, 'budget': Y_JUMP_LIMIT - 1},
                reason='stale stationary budget retry')
    if (mem.get('y_jumps') or {}).get(key, 0) >= Y_JUMP_LIMIT:
        return False
    if (mode == 'target' and chart.is_boss_castle(name)
            and (mem.get('y_jumped') or {}).get(order['step']) != name):
        # A boss target is confirmed only by a jump (``_target_roof_under_marker``),
        # so an estimate that already reads "near" must not skip it (g1075
        # 2026-10-29 13:37: the retry walked onto its stale estimate and stopped).
        return True
    world, goal = mem.get('cursor'), boss_probe_cell(mem, name, order.get('step'))
    return not world or abs(world[0] - goal[0]) + abs(world[1] - goal[1]) > Y_JUMP_FAR


Y_JUMP_UNREACHABLE_TICKS = 1800   # a goal the view cannot align is skipped this long
Y_JUMP_UNREACHABLE_PX = 6         # landings within this per-axis distance are the same spot


def _note_recall_y_goal_failure(mem, goal, why):
    """Count an ordinary camp recall's pre-dispatch Y failure by (camp, castle).

    The destination-switch ledger otherwise sees only failures after the recall
    A was dispatched. A residual close happens before that A, but it is still
    measured evidence that this camp could not be sent to this castle by Y.
    """
    recall = _flow(mem).get('recall')
    if not isinstance(recall, dict):
        return None
    if (recall.get('hero') or recall.get('fort') or recall.get('boss')
            or recall.get('boss_move') or recall.get('gather') or recall.get('relay')
            or recall.get('move_visible')):
        return None
    camp = recall.get('target')
    if not (isinstance(camp, (list, tuple)) and len(camp) == 2):
        return None
    if not isinstance(goal, str) or not goal or chart.is_boss_castle(goal):
        return None
    failures = _flow(mem).setdefault('recall_goal_failures', {})
    key = f'{int(camp[0])},{int(camp[1])}'
    pair = failures.get(key) if isinstance(failures.get(key), dict) else {}
    pair[goal] = int(pair.get(goal) or 0) + 1
    failures[key] = pair
    _record(mem, 'camp_recall_goal_failed',
            observed_metric={'camp': list(camp), 'goal': goal, 'count': pair[goal],
                             'y_jump_failure': why},
            resulting_event='pre_dispatch_y_jump_failed',
            reason='帰還A送信前の全体マップYジャンプ失敗のため、同じ野営から同じ城への失敗として次回は別の城を試す')
    return pair[goal]


def _ensure_recall_y_goal_failure(mem, goal, why):
    """Add one ledger entry for failure evidence produced outside this run."""
    recall = _flow(mem).get('recall')
    camp = recall.get('target') if isinstance(recall, dict) else None
    if isinstance(camp, (list, tuple)) and len(camp) == 2 and isinstance(goal, str):
        pair = ((_flow(mem).get('recall_goal_failures') or {})
                .get(f'{int(camp[0])},{int(camp[1])}') or {})
        if int(pair.get(goal) or 0):
            return int(pair.get(goal) or 0)
    return _note_recall_y_goal_failure(mem, goal, why)


def _note_unreachable_goal(mem, goal, residual, step=None):
    """Remember a goal the Y view cannot put the cursor on.

    g1163 2026-11-12 08:29-08:31: every attempt for the same castle ended with
    the identical residual [0.0, -11.5] after eight moves, once a minute, each
    costing a Y open, eight moves and a close. A new order step resets the
    per-step budget, so only the goal itself can carry the memory.

    Two failures at (or near) the same residual is a property of the view, not
    bad luck: more moves cannot fix it, so the normal navigation gets the
    target back until the mark ages out.

    #4416 (g1190 第10話): the same signature at a LARGE residual — the read
    sat at [-40.5, +45.0] / [-43.5, +45.0] while all eight moves ran, so the
    earlier gate (drop when both axes exceed PX) discarded every reading, the
    mark never formed, and the order retried the identical failure until its
    budget ran out (~6.5 min). Any repeated residual — small or large — now
    counts, and the jitter between identical reads is absorbed by the PX
    window.
    """
    if residual is None:
        return
    dx, dy = residual
    seen = mem.setdefault('y_jump_unreachable', {})
    entry = seen.get(goal) if isinstance(seen.get(goal), dict) else {}
    same = (entry and abs(entry.get('residual', [999, 999])[0] - dx) <= Y_JUMP_UNREACHABLE_PX
            and abs(entry.get('residual', [999, 999])[1] - dy) <= Y_JUMP_UNREACHABLE_PX)
    count = (int(entry.get('count') or 0) + 1) if same else 1
    seen[goal] = {'count': count, 'residual': [round(dx, 1), round(dy, 1)],
                  'tick': int(mem.get('tick') or 0)}
    if count == 2:
        _record(mem, 'y_jump_unreachable', chart_step=step, target=goal,
                observed_metric={'residual': [round(dx, 1), round(dy, 1)]},
                reason='全体マップのジャンプが同じ残余で繰り返し閉じたため、この城へのY経路を休止して別経路へ切替える')


def y_jump_unreachable(mem, goal):
    """True while this goal is marked as unreachable by the Y view."""
    entry = (mem.get('y_jump_unreachable') or {}).get(goal)
    if not isinstance(entry, dict) or int(entry.get('count') or 0) < 2:
        return False
    now = int(mem.get('tick') or 0)
    tick = entry.get('tick')
    if chart.is_boss_castle(goal):
        # The mark was made against one cell of a moving boss; a fresh Y-view
        # measurement is a different cell and must get the full (larger) boss
        # move budget. Without this the first residual marked ボス for 1800
        # ticks and every new boss order was abandoned.
        reading = mem.get('boss_cell') or {}
        measured = reading.get('tick') if isinstance(reading, dict) else None
        if type(measured) is int and type(tick) is int and measured > tick:
            return False
    return type(tick) is not int or now - tick < Y_JUMP_UNREACHABLE_TICKS


def _start_y_jump(mem, order, name, mode, goal_cell=None, *, open_view=True):
    key = f"{order['step']}:{mode}"
    jumps = mem.setdefault('y_jumps', {})
    _tally(mem, f'yjump:{key}')
    totals = mem.setdefault('y_jumps_total', {})
    totals[key] = int(totals.get(key) or 0) + 1
    jumps[key] = jumps.get(key, 0) + 1
    mem['y_jump'] = {'goal': name, 'mode': mode, 'step': order['step'], 'moves': 0, 'wait': 0,
                     'tick': int(mem.get('tick') or 0)}
    if (isinstance(goal_cell, (list, tuple)) and len(goal_cell) == 2
            and all(type(value) is int for value in goal_cell)
            and not chart.is_boss_castle(name)):
        # The route's planned aim cell, not necessarily the castle's own cell.
        mem['y_jump']['goal_cell'] = list(goal_cell)
    _record(mem, 'y_jump_open', chart_step=order['step'], target=name,
            observed_metric={'cursor': mem.get('cursor'), 'mode': mode, 'attempt': jumps[key]},
            reason='全体マップ（Y）で目的の城を直接選ぶ')
    return [pad('y')] if open_view else []


def _cell_pair(value):
    """A (world x, world y) pair of ints, never a marker/None lookalike."""
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(item) is int for item in value))


def _jump_goal_cell(mem, jump, chapter):
    """The measured world cell this jump aims at, or None when unresolvable.

    ``chart.boss_castle`` names a boss that chapter 4 spreads over four sites;
    that label ('ボス') has no cell there. Callers must treat a missing cell as
    a closed jump, never unpack it.
    """
    if chapter not in Y_JUMP_OFFSET:
        return None
    try:
        cell = boss_probe_cell(mem, jump.get('goal'), jump.get('step'))
    except (KeyError, TypeError, ValueError):
        return None
    if _cell_pair(cell):
        return (cell[0], cell[1])
    return None


def _ch9_jump_leg(mem, jump, origin, goal):
    """The single place a chapter-9 boss jump is turned into a detour leg.

    ``origin`` is the Y view's opening cursor. Returns the cell to jump to.
    """
    step = jump.get('step')
    if step == 'RECALL':
        state = _flow(mem).get('recall')
        state = state if isinstance(state, dict) else {}
        name = state.get('general') or state.get('fort_actor')
        unit = origin
        camp = state.get('camp_world')
        # The view opens on the camp; a cursor that is elsewhere says nothing
        # about where the unit stands.
        if _cell_pair(camp) and not chart.ch9_near(origin, camp, CH9_CAMP_CURSOR_PX):
            unit = (camp[0], camp[1])
        elif not _cell_pair(camp):
            # Roofless terrain cannot bind the tent to two castle roofs on the
            # field map. The first Y view opens on the unit itself, so keep that
            # measured world cell before choosing where its boss redirect goes.
            state['camp_world'] = list(origin)
        holder = state
        if state.get('boss') and not mem.get('recall_orbit_aim'):
            orbit = chart.ch9_nearest_orbit_cell(mem, unit)
            if orbit is not None:
                mem['recall_orbit_aim'] = list(orbit)
                goal = (orbit[0], orbit[1])
    else:
        probe = _flow(mem).get('boss_pursuit')
        probe = probe if isinstance(probe, dict) else {}
        name = probe.get('general')
        unit = probe.get('unit_world')
        if not _cell_pair(unit) or probe.get('unit_world_from_cache'):
            unit = origin
        holder = probe
    entry = (mem.get('boss_wave_generals') or {}).get(name)
    entry = entry if isinstance(entry, dict) else {}
    if not holder.get('side_observed'):
        chart.ch9_note_cliff_side(entry, unit)
        holder['side_observed'] = True
    logic_unit = chart.ch9_latched_position(entry, unit)
    if step == 'RECALL' and not chart.ch9_boss_approachable(logic_unit):
        from .world import _owned, sortie_leg
        recall_castle = chart.ch9_unreachable_recall_castle(
            logic_unit, _owned(mem),
            leg=sortie_leg(mem, step=entry.get('step'), general=name))
        rc_cell = ((chart.castles(9) or {}).get(recall_castle)
                   if recall_castle else None)
        if recall_castle and rc_cell:
            jump['goal'] = recall_castle
            jump['detour'] = True
            if holder.get('boss'):
                holder.pop('boss', None)
                holder['goal'] = recall_castle
            _record(mem, 'camp_boss_redirect_recalled_home',
                    castle=recall_castle,
                    observed_metric={'origin': list(logic_unit), 'goal': recall_castle},
                    reason='イデ！より手前の崖の向こう側で野営しているためボス向かいをやめ、最寄りの自軍城へ帰還させる')
            return rc_cell
        return goal
    leg, _ = chart.ch9_route_leg(entry, unit, goal)
    if leg is None:
        return goal
    jump['detour'] = True
    if step == 'PURSUIT':
        # The marker check and the ambush record read the aim from here.
        mem['pursuit_aim'] = list(leg)
        holder['aim_cell'] = list(leg)
        mem.pop('pursuit_lead', None)
    return leg


def _y_jump_step(mem, frame):
    jump = mem['y_jump']
    jump['seen'] = True
    chapter = mem.get('chapter') or 0
    cursor = world_cursor(frame, chapter)
    flags = world_flags(frame, chapter, cursor) if cursor else {}
    if flags and not jump.get('owners'):
        jump['owners'] = True
        _apply_world_flags(mem, flags)          # the same view also shows every owner
        expected = {name for name in chart.castles(chapter)
                    if not chart.is_boss_castle(name)}
        if expected and expected <= flags.keys() and not mem.get('world_map_pending'):
            # A movement jump reads the same ownership flags as the periodic
            # whole-map survey.  Reuse that complete observation instead of
            # closing Y and immediately opening another survey-only view.
            mem['world_map_tick'] = int(mem.get('tick') or 0)
    if cursor is None:
        jump.pop('last_cursor', None)
        jump['still'] = 0
        jump['wait'] += 1
        if jump['wait'] < Y_JUMP_WAIT:
            return []
        try:
            from pathlib import Path as _P
            _P('/tmp/yjump_fail.png').write_bytes(frame.png_bytes())
        except Exception:
            pass
        mem.pop('y_jump', None)
        _note_failed_jump(mem, jump, 'cursor_unreadable')
        _record(mem, 'y_jump_failed', chart_step=jump['step'], target=jump['goal'],
                resulting_event='cursor_unreadable',
                reason='全体マップのカーソルを読めないため閉じて通常の移動に戻る')
        return _close_target_jump(mem, jump)
    # The world-map cursor starts on the field view's centre, i.e. the unit
    # the pursuit jumped to. Keep that first reading: it is the only way to
    # learn where the general actually stands before the jump moves the cursor
    # to the ambush cell (owner 2026-11-21: placement was never measured).
    if (not jump.get('moves') and jump.get('step') == 'PURSUIT'
            and 'origin_cursor' not in jump):
        jump['origin_cursor'] = [round(cursor[0], 1), round(cursor[1], 1)]
        probe = _flow(mem).get('boss_pursuit')
        if isinstance(probe, dict) and 'origin_cursor' not in probe:
            probe['origin_cursor'] = list(jump['origin_cursor'])
    goal_cell = _jump_goal_cell(mem, jump, chapter)
    if goal_cell is None:
        # docich#5421 (live g1342 2026-11-24 22:14): a chapter-4 boss_move
        # recall aimed the Y jump at chart.boss_castle(4) == 'ボス', a name
        # that chapter's CASTLES does not contain. boss_probe_cell returned
        # None and the unpack raised TypeError on every observation, so the
        # brain exited code 2 and sent no input: the whole-map G cursor looked
        # stopped while the run silently held for the whole transition.
        # An unresolved goal is never decided; close the view and report it.
        mem.pop('y_jump', None)
        _note_failed_jump(mem, jump, 'goal_unresolved')
        _record(mem, 'y_jump_failed', chart_step=jump['step'], target=jump['goal'],
                observed_metric={'chapter': chapter, 'goal': jump.get('goal')},
                resulting_event='goal_unresolved',
                reason='全体マップの目的セルを解決できないため決定せず閉じる')
        return _close_target_jump(mem, jump)
    gx, gy = goal_cell
    # A route can aim at a measured cell that is not the castle's own cell
    # (chapter 9's サヌト→オシロガ steps one tile north of the cliff). The
    # caller freezes that planned cell when it opens the jump, so the jump
    # lands on the same cell the walking path uses; otherwise a battle that
    # forces a fresh jump would quietly restore the bare castle cell and
    # shift the planned sortie.
    planned = jump.get('goal_cell')
    if not chart.is_boss_castle(jump.get('goal') or '') and _cell_pair(planned):
        gx, gy = planned
    ox, oy = Y_JUMP_OFFSET[chapter]
    # A moving-boss goal is re-measured while this jump is open (the pursuit
    # keeps calling _apply_skull_boss), so the live probe cell walks away from
    # the aim the jump started from and the landing residual can never
    # converge (issue #4796: 10 months of measure→jump→fail→re-measure with
    # the residual pinned at 5-7 view px). Freeze the first computed cell for
    # the jump's lifetime; the redirect order is issued at that cell and the
    # next pursuit cycle re-aims, which still beats never issuing the order.
    if chart.is_boss_castle(jump.get('goal') or ''):
        if not _cell_pair(jump.get('goal_cell')):
            jump.pop('detour', None)
            if (chapter == 9 and jump.get('step') in ('RECALL', 'PURSUIT')
                    and isinstance(gx, int) and isinstance(gy, int)):
                origin = (int(round((cursor[0] - ox) * 8)),
                          int(round((cursor[1] - oy) * 8)))
                gx, gy = _ch9_jump_leg(mem, jump, origin, (gx, gy))
            elif (chapter == 10 and jump.get('step') == 'RECALL'
                    and isinstance(gx, int) and isinstance(gy, int)):
                # v1946 relay: a camp marching on the boss through the
                # White House ring takes one wall-avoiding leg per month.
                # A castle sortie (step != 'RECALL': 10-B1, boss waves,
                # PURSUIT) keeps the direct boss cell (owner rule).
                origin = (int(round((cursor[0] - ox) * 8)),
                          int(round((cursor[1] - oy) * 8)))
                # Same shape as _ch9_jump_leg: the first view opens on the
                # camp itself, but a second view (the first jump closed on
                # a residual) opens where that jump stopped. Trust the
                # measured camp cell over the opening cursor whenever it
                # is known: the leg boundaries are sharp measured lines
                # (the south road starts at oy >= 444, between a camp at
                # 440 and a stale stop at 446), so even 4px of drift would
                # send the leg straight to the south gate through the wall.
                recall_state = _flow(mem).get('recall')
                recall_state = (recall_state if isinstance(recall_state, dict)
                                else {})
                camp = recall_state.get('camp_world')
                unit = origin
                if _cell_pair(camp):
                    unit = (camp[0], camp[1])
                elif isinstance(_flow(mem).get('recall'), dict):
                    # No measured camp cell (roofless terrain): keep this
                    # first opening cursor, which sits on the camp itself,
                    # so a later jump that opens at a stale stop still
                    # relays from the camp's own cell (chapter 9 shape).
                    _flow(mem)['recall']['camp_world'] = [origin[0], origin[1]]
                boss_cell = (gx, gy)
                leg = chart.ch10_whitehouse_boss_leg(unit, boss_cell)
                if leg is not None and tuple(leg) != boss_cell:
                    jump['ch10_leg'] = True
                    gx, gy = leg
                    _record(mem, 'ch10_whitehouse_boss_leg',
                            chart_step=jump.get('step'), target=jump.get('goal'),
                            observed_metric={'origin': list(origin),
                                             'unit': list(unit),
                                             'leg': list(leg),
                                             'boss_cell': list(boss_cell),
                                             **({'camp_world': list(camp)}
                                                if _cell_pair(camp) else {})},
                            reason='第10話の壁外キャンプからのボス宛いどうは壁を迂回する中継点へ向ける')
            jump['goal_cell'] = [gx, gy]
        gx, gy = jump['goal_cell']
    elif (chapter == 10 and jump.get('step') == 'RECALL'
            and isinstance(gx, int) and isinstance(gy, int)):
        if not _cell_pair(jump.get('goal_cell')):
            origin = (int(round((cursor[0] - ox) * 8)),
                      int(round((cursor[1] - oy) * 8)))
            leg = chart.ch10_whitehouse_recall_leg(origin, (gx, gy))
            if leg is not None:
                gx, gy = leg
            jump['goal_cell'] = [gx, gy]
        gx, gy = jump['goal_cell']
    dx, dy = gx / 8 + ox - cursor[0], gy / 8 + oy - cursor[1]
    # A roof misread as the G stays fixed even while the real cursor moves
    # (#2915). Count observations after issued inputs, not the initial read.
    # Never turn that stationary detection into an arrival or a new cell.
    previous = jump.get('last_cursor')
    # The Y view keeps animating (the cursor's walk cycle, the flag blinks)
    # while the cursor cell can stay for a few ticks: a repeated coordinate
    # on a NEW picture is not a frozen read. g1190 2026-11-16 measured the
    # cursor at (104.5,157.0) in two frames 0.35 s apart and every jump
    # aborted after three such reads (11 y_jump_failed in one window). The
    # move budget below still bounds a cursor that never reaches the goal.
    digest = frame.digest() if hasattr(frame, 'digest') else None
    # No readable picture identity (no frame) keeps the old rule: a repeated
    # cursor cell counts as still.
    same_picture = digest is None or digest == jump.get('last_digest')
    jump['still'] = (int(jump.get('still') or 0) + 1
                     if previous == list(cursor) and jump['moves'] and same_picture else 0)
    jump['last_cursor'] = list(cursor)
    jump['last_digest'] = digest
    if jump['still'] >= Y_JUMP_STILL_LIMIT:
        mem.pop('y_jump', None)
        _note_failed_jump(mem, jump, 'cursor_stationary')
        # Another mode can overwrite y_jump_last. Keep this order/mode's
        # budget exhausted until the normal order-start reset instead.
        mem.setdefault('y_jumps', {})[f"{jump['step']}:{jump['mode']}"] = Y_JUMP_LIMIT
        _record(mem, 'y_jump_failed', chart_step=jump['step'], target=jump['goal'],
                observed_metric={'moves': jump['moves'], 'stationary_reads': jump['still']},
                resulting_event='cursor_stationary',
                reason='移動入力後も検出カーソルが動かないため決定せず閉じて通常の移動に戻る')
        return _close_target_jump(mem, jump)
    # Chapter 9's boss aim is approached from the west, so a landing that stops
    # inside the tolerance always stops left of it: the x axis is done only on
    # or right of the aim.
    one_sided = bool(chapter == 9 and jump.get('step') in ('RECALL', 'PURSUIT')
                     and not jump.get('detour')
                     and chart.is_boss_castle(jump.get('goal') or '')
                     and (gx, gy) not in chart.CH9_DETOUR_POINTS)

    def x_within(tol):
        return -tol <= dx <= (0 if one_sided else tol)

    # A chapter-10 relay leg onto the measured south-gate point may only
    # confirm inside that gate's entry tolerance (+/-12 world px = 1.5 view
    # px): a landing anywhere in the wider Y_JUMP_FINAL_TOL band would be
    # re-sent to the same gate point next month forever. Direct boss
    # sorties and every other jump keep the ordinary final tolerance.
    final_tol = (chart.CH10_GATE_ENTER_PX / 8
                 if jump.get('ch10_leg') and (gx, gy) == chart.CH10_BOSS_WAYPOINT
                 else Y_JUMP_FINAL_TOL)
    scales = jump.get('axis_scale')
    if not (isinstance(scales, list) and len(scales) == 2):
        scales = [1.0, 1.0]
    settled = jump.get('min_step_settled')
    if not (isinstance(settled, list) and len(settled) == 2):
        settled = [False, False]
    prev_delta = jump.get('last_delta')
    prev_frames = jump.get('last_frames')
    if isinstance(prev_delta, list) and len(prev_delta) == 2 and jump['moves'] >= 1:
        for i, (prev_d, cur_d) in enumerate(((prev_delta[0], dx), (prev_delta[1], dy))):
            if abs(cur_d) > final_tol:
                settled[i] = False
            if abs(prev_d) > Y_JUMP_TOL and prev_d * cur_d < 0:
                # Overshot the target on this axis: halve the hold gain so a
                # fast world-map cursor converges instead of bouncing forever
                # (#4853: 64-move left+up <-> right+down limit cycle).
                scales[i] = max(0.01, scales[i] * 0.5)
                if (isinstance(prev_frames, list) and len(prev_frames) == 2
                        and prev_frames[i] <= 2 and abs(cur_d) <= final_tol):
                    # The shortest close tap already straddled the goal within
                    # the final tolerance: no finer step exists (#4859).  Close
                    # holds are two frames after the coarse/hold speedup, so a
                    # 1-2 frame tap is the minimum step here.
                    settled[i] = True
            if (one_sided and i == 0 and prev_d > 0
                    and -final_tol <= cur_d < -Y_JUMP_TOL
                    and isinstance(prev_frames, list) and len(prev_frames) == 2
                    and prev_frames[i] <= 2):
                # The right tap from just left of the aim cannot stop nearer.
                settled[i] = True
    jump['axis_scale'] = scales
    jump['min_step_settled'] = settled
    axis_done = [
        x_within(Y_JUMP_TOL) or (settled[0] and x_within(final_tol)),
        abs(dy) <= Y_JUMP_TOL or (settled[1] and abs(dy) <= final_tol),
    ]
    # A jump still closing in must not be cut off at the move limit and
    # reopened from scratch (each retry costs the open + re-approach ticks
    # and owns the foreground meanwhile).  While the residual has fallen
    # within the last Y_JUMP_PROGRESS_GRACE moves, extend the limit by that
    # grace; an oscillating cursor (#4853 limit cycle) stops improving the
    # best residual, the grace lapses, and the ordinary limit fails it.
    residual = abs(dx) + abs(dy)
    best_residual = jump.get('best_residual')
    best_known = type(best_residual) in (int, float)
    if not best_known or residual < best_residual:
        jump['best_residual'] = residual
        jump['moves_at_best'] = jump['moves']
    limit = BOSS_JUMP_MOVES if chart.is_boss_castle(jump.get('goal') or '') else Y_JUMP_MOVES
    moves_at_best = jump.get('moves_at_best')
    if (best_known and type(moves_at_best) in (int, float)
            and jump['moves'] - moves_at_best <= Y_JUMP_PROGRESS_GRACE):
        limit += Y_JUMP_PROGRESS_GRACE
    if jump['moves'] >= limit and not (x_within(final_tol) and abs(dy) <= final_tol):
        # Never confirm far from the goal (g419 10:49: 50 px off after a misread).
        mem.pop('y_jump', None)
        _note_failed_jump(mem, jump, 'residual')
        _record(mem, 'y_jump_failed', chart_step=jump['step'], target=jump['goal'],
                observed_metric={'world_cursor': list(cursor), 'residual': [round(dx, 1), round(dy, 1)],
                                 'moves': jump['moves']},
                resulting_event='residual',
                reason='全体マップのカーソルが目的の城に合わないため決定せず閉じる')
        if jump.get('step') == 'RECALL' and jump.get('mode') == 'target':
            _note_recall_y_goal_failure(mem, jump.get('goal'), 'residual')
        # Stopping just left of a one-sided aim says nothing about whether the
        # view can reach the goal: the goal-wide mark would take Y away from
        # ordinary boss sorties too. A chapter-10 relay leg (ch10_leg) aimed
        # at an intermediate waypoint, not the boss cell: its residual says
        # nothing about the boss goal either, so never record 'ボス' for it
        # (the mark is keyed by goal name and would suspend direct sorties).
        if (not jump.get('ch10_leg')
                and not (abs(dx) <= Y_JUMP_FINAL_TOL and abs(dy) <= Y_JUMP_FINAL_TOL)):
            _note_unreachable_goal(mem, jump['goal'], (dx, dy), step=jump.get('step'))
        return _close_target_jump(mem, jump)
    if all(axis_done) or jump['moves'] >= limit:
        mem.pop('y_jump', None)
        mem['y_jump_return'] = jump['mode']
        if jump['mode'] == 'target':
            mem.setdefault('y_jumped', {})[jump['step']] = jump['goal']
            # The landing residual decides how far the field marker can sit
            # from the measured cell: TOL landings are trusted outright.
            mem.setdefault('y_jumped_res', {})[jump['step']] = [round(dx, 1), round(dy, 1)]
            mem['y_jump_target_confirmed'] = {'step': jump['step'], 'tick': mem.get('tick')}
        mem['near_goal'] = {'step': jump['step'], 'goal': jump['goal'], 'mode': jump['mode']}
        (mem.get('align_steps') or {}).pop(f"{jump['step']}:{jump['mode']}", None)
        mem.pop('menu_miss', None)            # a fresh placement, not the missed cell
        mem.pop('menu_hold', None)
        mem['cursor'] = [gx, gy]
        mem['uncertain'] = False
        for key in ('anchor', 'nav_last', 'nav_search', 'nav_search_leg'):
            mem.pop(key, None)
        if jump.get('ch10_leg'):
            # Remember where this relay actually landed. A camp resting at
            # a relay point whose frame shows fewer than two castle roofs
            # cannot bind its world cell, so the recall flow later matches
            # its estimated tent position against these confirmed legs
            # instead of dragging the relay camp home.
            legs = _flow(mem).get('ch10_relay_legs')
            legs = ([list(leg) for leg in legs if _cell_pair(leg)]
                    if isinstance(legs, (list, tuple)) else [])
            if [gx, gy] not in legs:
                legs.append([gx, gy])
            _flow(mem)['ch10_relay_legs'] = legs[-CH10_RELAY_LEGS_LIMIT:]
        _record(mem, 'y_jump_confirm', chart_step=jump['step'], target=jump['goal'],
                observed_metric={'world_cursor': list(cursor), 'residual': [round(dx, 1), round(dy, 1)],
                                 'moves': jump['moves']},
                reason='全体マップのカーソルを目的の城に合わせて決定')
        return [pad('a')]
    jump['moves'] += 1
    jump['last_delta'] = [dx, dy]
    issued_frames = [0, 0]
    axis_moves = []
    # The gain shortens the distance, not the frames: cutting only the shared
    # diagonal would move slow frames of the other axis into its fast part.
    planned = screen_hold_plan(*(0 if done else max(1, round(_jump_px(d) * scale))
                                 for done, d, scale in zip(axis_done, (dx, dy), scales)))
    for i, (d, neg, pos) in enumerate(((dx, 'left', 'right'), (dy, 'up', 'down'))):
        if not axis_done[i]:
            frames = planned[i]
            issued_frames[i] = frames
            axis_moves.append((pos if d > 0 else neg, frames))
        else:
            axis_moves.append((None, 0))
    (x_btn, fx), (y_btn, fy) = axis_moves
    actions = _diag_actions(x_btn, fx, y_btn, fy)
    jump['last_frames'] = issued_frames
    if actions:
        mem['_nav_hold_feedback'] = {'kind': 'world_map', 'actions': actions}
    return actions


def _jump_hold_frames(delta):
    """Frames to hold toward the goal, finer near it.

    The old ``abs(delta) * 2`` assumed half a view pixel per frame. Near the
    castle that overshot: the cursor reached the goal, the held press carried
    it past, and the next read steered it the other way (owner 2026-11-18:
    「合うのに、そのあと明後日の方向に移動し、出撃が決定されないまま終わっている」).
    Both ranges stop just short of the goal so the next observation can settle
    on the castle; the axis-gain halving above converges a rare overshoot.
    """
    return max(1, _screen_hold_frames(_jump_px(delta)))


def _jump_px(delta):
    """The same distance in field px, a little short so the next look settles."""
    size = abs(delta)
    return round(size * 1.8) if size <= 12 else round((size - 1) * 2)


SELECT_AFTER = 2               # unanchored map frames before SELECT re-places the cursor
SELECT_EVERY = 40              # observations between hero-castle SELECTs


CH9_CAMP_CURSOR_PX = 24        # world px a Y view cursor may sit from the camp it opened on

ALIGN_RADIUS = 28              # screen px: a roof this close to the cursor after a Y jump
ALIGN_TOL = 3                  # cursor-to-roof-target distance that selects the castle
ALIGN_LIMIT = 3                # aligning steps before the jump is redone
ALIGN_STALL = 2                # same-place corrections before the servo gives up
ALIGN_OBSERVED_ROOFS = 8       # roofs kept in the alignment diagnosis, nearest first


def _short_roof_actions(cursor, roof, kind='map'):
    """Existing cursor/target-marker holds, bounded to 250 ms per axis."""
    if kind not in ('map', 'map_target'):
        return None
    pixels_per_frame = 1 if kind == 'map' else 2
    for point in (cursor, roof):
        if (not isinstance(point, (list, tuple)) or len(point) != 2
                or any(type(n) is not int or not 0 <= n < bound
                       for n, bound in zip(point, (256, 224)))):
            return None
    axis_moves = []
    for d, neg, pos in ((roof[0] - cursor[0], 'left', 'right'),
                        (roof[1] - cursor[1], 'up', 'down')):
        if abs(d) > ALIGN_RADIUS:
            return None
        if abs(d) > ALIGN_TOL:
            axis_moves.append((pos if d > 0 else neg,
                               (abs(d) + pixels_per_frame - 1) // pixels_per_frame))
        else:
            axis_moves.append((None, 0))
    (x_btn, fx), (y_btn, fy) = axis_moves
    # The 250 ms bound is per axis: the diagonal press covers the shared
    # frames once, so the axis with more frames still decides the budget.
    if max(fx, fy) * 1000 / FPS > 250:
        return None
    return _diag_actions(x_btn, fx, y_btn, fy) or None


def map_cursor_feedback(state, actions):
    """One fresh observation of a short, measured roof correction.

    The annotation is made only by _align_on_roof, reset each observation,
    and stamped by the orchestrator. It proves neither delivery nor arrival.
    """
    reading = state.get('map_cursor_feedback')
    if (not isinstance(reading, dict) or set(reading) != {'step', 'kind', 'cursor', 'roof'}
            or type(state.get('step')) is not int or type(reading.get('step')) is not int
            or reading['step'] != state['step']
            or reading.get('kind') not in ('map', 'map_target')
            or reading['kind'] != state.get('screen_kind') or not isinstance(actions, list)
            or any(not isinstance(action, dict) or type(action.get('hold_ms')) is not int
                   for action in actions)):
        return False
    expected = _short_roof_actions(reading.get('cursor'), reading.get('roof'), reading['kind'])
    return expected is not None and actions == expected


def nav_hold_feedback(state, actions):
    """One fresh observation of a measured directional nav hold.

    Stamped only by nav_step and the Y-jump move loop, reset each observation,
    and read back by the orchestrator. Lets the walk cadence stay short
    (~500 ms) instead of idling ~1 s between holds.
    """
    reading = state.get('nav_hold_feedback')
    if (not isinstance(reading, dict) or set(reading) != {'step', 'kind', 'actions'}
            or type(state.get('step')) is not int or type(reading.get('step')) is not int
            or reading['step'] != state['step']
            or reading.get('kind') not in ('map', 'map_target', 'world_map')
            or reading['kind'] != state.get('screen_kind')
            or reading.get('actions') != actions):
        return False
    def buttons_ok(buttons):
        if not isinstance(buttons, list):
            return False
        if buttons in (['left'], ['right'], ['up'], ['down']):
            return True
        # One simultaneous diagonal press: exactly one horizontal and one
        # vertical button, in either order.
        return (len(buttons) == 2 and len(set(buttons)) == 2
                and len([b for b in buttons if b in ('left', 'right')]) == 1
                and len([b for b in buttons if b in ('up', 'down')]) == 1)
    return all(isinstance(a, dict) and a.get('type') == 'pad'
               and buttons_ok(a.get('buttons'))
               and type(a.get('hold_ms')) is int
               for a in actions)


def _align_observation(cursor, kinds, outcome, roofs):
    """What one alignment saw, so a failed landing can be diagnosed from logs.

    Lists only (the policy memory round-trips through JSON).
    """
    seen, near_expected, near_any = [], 0, 0
    for roof in roofs:
        target = roof['target']
        dx, dy = target[0] - cursor[0], target[1] - cursor[1]
        if abs(dx) <= ALIGN_RADIUS and abs(dy) <= ALIGN_RADIUS:
            near_any += 1
            near_expected += roof['kind'] in kinds
        source = ('sprite' if roof.get('source') == 'sprite'
                  else 'gold' if roof.get('palette') == 'gold' else 'colour')
        seen.append({'kind': roof['kind'], 'target': list(target), 'dx': dx, 'dy': dy,
                     'clipped': roof.get('clipped'), 'source': source})
    seen.sort(key=lambda r: abs(r['dx']) + abs(r['dy']))
    return {'cursor': list(cursor) if cursor else None, 'kinds': sorted(kinds),
            'outcome': outcome, 'roof_count': len(roofs),
            'near_expected': near_expected, 'near_any': near_any,
            'roofs': seen[:ALIGN_OBSERVED_ROOFS]}


def _align_on_roof(screen, mem, frame, kinds, key):
    """Walk the cursor onto the nearest roof of the expected kind, on screen.

    After a Y jump the cursor lands 0-9 px from the castle. Trusting the
    world estimate there dropped into roof-voting and the inland search
    (g421 14:45: source_not_under_cursor -> SELECT -> 20+ minutes of
    wandering). The roof in view is the ground truth: steer by its offset.
    Returns 'on', a list of pad actions, or None (no such roof / too long).
    What it saw is left in ``mem['_align_observation']``.
    """
    mem.pop('_map_cursor_feedback', None)
    mem.pop('_align_observation', None)

    def _clear_align():
        for name in ('align_steps', 'align_offset', 'align_stall'):
            tracker = mem.get(name)
            if isinstance(tracker, dict):
                tracker.pop(key, None)

    s = _cursor(screen)
    roofs = []

    def _observe(outcome):
        mem['_align_observation'] = _align_observation(s, kinds, outcome, roofs)

    if not s or frame is None:
        _observe('no_cursor')
        return None
    roofs = castle_roofs(frame)
    if not roofs:
        # Winter repaints the map (g421 18:13: the G stood on フーリック's
        # castle, no roof was read, and the jump was reopened six times).
        # A confirmed jump lands on the castle; nothing on screen contradicts it.
        _clear_align()
        _observe('winter_on')
        return 'on'
    near = [(abs(r['target'][0] - s[0]) + abs(r['target'][1] - s[1]), r) for r in roofs
            if r['kind'] in kinds and abs(r['target'][0] - s[0]) <= ALIGN_RADIUS
            and abs(r['target'][1] - s[1]) <= ALIGN_RADIUS]
    if not near:
        _clear_align()
        _observe('no_near')
        return None
    roof = min(near, key=lambda item: item[0])[1]
    dx, dy = roof['target'][0] - s[0], roof['target'][1] - s[1]
    if abs(dx) <= ALIGN_TOL and abs(dy) <= ALIGN_TOL:
        _clear_align()
        _observe('on')
        return 'on'
    # Owner 2026-11-06: a servo that only paces around the same spot must not
    # keep sending half-offset corrections. A strictly shrinking distance is
    # progress; two corrections without progress mean the reading is noise.
    offsets = mem.setdefault('align_offset', {})
    previous = offsets.get(key)
    stalls = int((mem.get('align_stall') or {}).get(key) or 0)
    if (isinstance(previous, list) and len(previous) == 2
            and all(type(value) is int for value in previous)):
        stalls = (stalls + 1
                  if abs(dx) + abs(dy) >= abs(previous[0]) + abs(previous[1]) else 0)
    mem.setdefault('align_stall', {})[key] = stalls
    offsets[key] = [dx, dy]
    if stalls >= ALIGN_STALL:
        within = abs(dx) <= UNDER_CURSOR_PX and abs(dy) <= UNDER_CURSOR_PX
        _clear_align()
        _observe('stall_on' if within else 'stall_none')
        return 'on' if within else None
    steps = mem.setdefault('align_steps', {})
    steps[key] = steps.get(key, 0) + 1
    if steps[key] > ALIGN_LIMIT:
        # The confirm check accepts a roof within UNDER_CURSOR_PX of the
        # marker; never reopen the jump for a marker already that close.
        if abs(dx) <= UNDER_CURSOR_PX and abs(dy) <= UNDER_CURSOR_PX:
            _clear_align()
            _observe('limit_on')
            return 'on'
        _clear_align()
        _observe('limit_none')
        return None
    # The sortie target marker moved about 2 px
    # per held frame (g1075 2026-10-29 12:25: a 7-frame hold turned the
    # roof offset (-7, +7) into (+7, -7) and back, ten times per jump, and
    # the retake of リグア reopened Y three times). Keep its half-offset hold.
    # A normal map cursor uses nav_step's 1 px/frame model below 30 frames;
    # halving that hold needlessly splits one correction over two observations.
    pixels_per_frame = 1 if screen.kind == 'map' and screen.cursor and not screen.marker else 2
    axis_moves = []
    for d, neg, pos in ((dx, 'left', 'right'), (dy, 'up', 'down')):
        if abs(d) > ALIGN_TOL:
            frames = (abs(d) + pixels_per_frame - 1) // pixels_per_frame
            axis_moves.append((pos if d > 0 else neg, min(max(1, frames), MAX_HOLD_FRAMES)))
        else:
            axis_moves.append((None, 0))
    (x_btn, fx), (y_btn, fy) = axis_moves
    actions = _diag_actions(x_btn, fx, y_btn, fy)
    measured_cursor = ((screen.kind == 'map' and screen.cursor and not screen.marker)
                       or (screen.kind == 'map_target' and screen.marker and not screen.cursor))
    feedback_owner = (roof['kind'] == 'own'
                      or (screen.kind == 'map_target' and roof['kind'] == 'enemy'))
    if (measured_cursor and not screen.hand
            and not mem.get('nav_search') and len(near) == 1
            and feedback_owner and roof.get('clipped') is False
            and _short_roof_actions(s, roof['target'], screen.kind) == actions):
        mem['_map_cursor_feedback'] = {'kind': screen.kind, 'cursor': list(s),
                                       'roof': list(roof['target'])}
    _observe('servo')
    return actions
