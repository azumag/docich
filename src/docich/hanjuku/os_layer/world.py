"""OS層: the observed world model kept in policy memory.

Map localisation (camera/cursor anchoring on castle roofs), castle ownership
from roofs and world-map flags, and the facts derived from them (owned
castles, marching generals, the hero's castle). These are observations, not
plans: the strategy layer reads them to choose orders.
"""
from __future__ import annotations
from ..state.regions import world as _world, sorties as _sorties, plan as _plan_region

from .screen import Screen, castle_roofs
from .pixels import Frame
from ... import hanjuku_chart as chart
from ..decision_log import _record, _tally
from .readers import SEASON_CAMP_MIN, STATUS_NAMES, _cursor


NAME = chart.HERO
VENUS_NAME = 'ヴィーナス'
EDGE_X = (8, 232)             # cursor cell clamps; the camera scrolls beyond
EDGE_Y = (8, 200)
ANCHOR_PX = 24                # roof-to-castle association radius (castles >=100 px apart)


def _at_edge(value, bounds):
    return value <= bounds[0] + 1 or value >= bounds[1] - 1


def _localize(roofs, castles, predicted_cam):
    """Camera offset from visible roofs by constellation voting.

    Each (roof, castle) pairing implies a camera offset; the offset that
    places the most roofs on known castles wins, ties broken by closeness to
    the prediction. Returns (camera, castle name of the anchor roof) or None.
    """
    best = None
    for roof in roofs:
        for name, (cx, cy) in castles.items():
            cam = (cx - roof['target'][0], cy - roof['target'][1])
            support = 0
            for other in roofs:
                wx, wy = other['target'][0] + cam[0], other['target'][1] + cam[1]
                if any(abs(wx - x) + abs(wy - y) <= 12 for x, y in castles.values()):
                    support += 1
            drift = (abs(cam[0] - predicted_cam[0]) + abs(cam[1] - predicted_cam[1])
                     if predicted_cam else 0)
            key = (support, -drift)
            if best is None or key > best[0]:
                best = (key, cam, name)
    if best is None:
        return None
    (support, neg_drift), cam, name = best
    # A single roof far from the prediction is ambiguous: do not trust it.
    if support < 2 and predicted_cam and -neg_drift > 80:
        return None
    return cam, name


def observed_cursor_cell(screen, mem, frame, *, max_error=12, ambiguity=24):
    """A current two-roof constellation, without cached motion or Y intent."""
    if screen.kind not in ('map', 'map_target') or not isinstance(frame, Frame):
        return None
    cursor = _cursor(screen)
    if cursor is None:
        return None
    cells = chart.castles(mem.get('chapter') or 0)
    roofs = [r for r in castle_roofs(frame) if not r.get('clipped')]
    candidates = {}
    for roof in roofs:
        for x, y in cells.values():
            cam = (x - roof['target'][0], y - roof['target'][1])
            support = sum(any(abs(r['target'][0] + cam[0] - cx)
                              + abs(r['target'][1] + cam[1] - cy) <= max_error
                              for cx, cy in cells.values()) for r in roofs)
            candidates[cam] = support
    if not candidates or max(candidates.values()) < 2:
        return None
    best = [cam for cam, support in candidates.items() if support == max(candidates.values())]
    if any(abs(cam[0] - best[0][0]) + abs(cam[1] - best[0][1]) > ambiguity for cam in best):
        return None
    return [cursor[0] + best[0][0], cursor[1] + best[0][1]]


def roof_camera_support(mem, frame, *, max_error=12):
    """The best roof-constellation support and the camera it implies.

    ``observed_cursor_cell`` needs two roofs to agree; when it returns None the
    caller cannot tell whether there were too few roofs or the constellation
    disagreed. This exposes the same measurement without the two-roof gate
    (g1163 2026-11-14 07:32: two roofs, no origin).
    """
    if not isinstance(frame, Frame):
        return None
    cells = chart.castles(mem.get('chapter') or 0)
    roofs = [r for r in castle_roofs(frame) if not r.get('clipped')]
    best = None
    for roof in roofs:
        for x, y in cells.values():
            cam = (x - roof['target'][0], y - roof['target'][1])
            support = sum(any(abs(r['target'][0] + cam[0] - cx)
                              + abs(r['target'][1] + cam[1] - cy) <= max_error
                              for cx, cy in cells.values()) for r in roofs)
            if best is None or support > best[0]:
                best = (support, cam)
    return best


NAV_CONTINUITY_TICKS = 30      # ticks between map frames that still integrate


def update_world(screen: Screen, mem, frame, goal_name=None):
    """Track the cursor's map cell from measured screen motion and roof anchors.

    Leaving the map (battles, events, month menus) can move the cursor, so the
    estimate becomes uncertain until roofs re-anchor it; ``nav_step`` never
    confirms a cell while uncertain.
    """
    s = _cursor(screen)
    if not s:
        return None
    castles = chart.castles(mem.get('chapter') or 1)
    world = mem.get('cursor')
    last = mem.get('nav_last')
    # Screen displacement is measured, so a continuous run of map frames
    # integrates even while unanchored; the estimate only freezes when a
    # non-measured move (SELECT/Y) or an off-map screen breaks the run. g1075
    # 05:52: an unanchored walk to リグア kept the estimate at [571,282] while
    # the real cursor reached the west edge, so pressing left never ended.
    tick = mem.get('tick')
    last_tick = last.get('tick') if isinstance(last, dict) else None
    if not isinstance(last, dict):
        trusted = False
    elif last_tick is None or type(tick) is not int:
        # Legacy/hot-loaded memory without continuity fields: keep the old
        # rule (trust only anchored frames or the inland search).
        trusted = not mem.get('uncertain') or last.get('search')
    else:
        # Map frames are sparse while the chapter throws battles (g1133
        # 2026-11-05: two map frames in 8.4 minutes), so requiring the very
        # next tick froze the estimate for hours. A short gap still integrates;
        # a long one does not.
        gap = tick - last_tick if type(last_tick) is int and type(tick) is int else None
        trusted = (gap is not None and 0 <= gap <= NAV_CONTINUITY_TICKS
                   and last.get('kind') == screen.kind)
    if world and last and last.get('screen') and trusted:
        moved = []
        for axis, bounds in ((0, EDGE_X), (1, EDGE_Y)):
            if _at_edge(s[axis], bounds) or _at_edge(last['screen'][axis], bounds):
                moved.append(last['expected'][axis])      # camera scrolled: unmeasured
            else:
                moved.append(s[axis] - last['screen'][axis])
        world = [world[0] + moved[0], world[1] + moved[1]]
    # Seed the continuity record from this frame when there is none: `nav_step`
    # only writes it after it computes a direction, so one early return left it
    # None for good and no later frame could integrate (g1133 2026-11-05 froze
    # at [392,144] for hours: every order was stuck at its source).
    if not isinstance(mem.get('nav_last'), dict):
        mem['nav_last'] = {'screen': list(s), 'expected': [0, 0],
                           'tick': int(tick) if type(tick) is int else None,
                           'kind': screen.kind, 'search': bool(mem.get('nav_search'))}
    box = (s[0] - 2, s[1] - 2, s[0] + 18, s[1] + 18)
    roofs = [r for r in castle_roofs(frame, exclude=box) if not r['clipped']]
    predicted = (world[0] - s[0], world[1] - s[1]) if world else None
    mem['roofs_seen'] = len(roofs)
    # While searching after a wrong cell, a lone roof is exactly what was
    # mis-voted before (g401 21:31): anchor only on a constellation.
    found = (None if mem.get('nav_search') and len(roofs) < 2
             else _localize(roofs, castles, predicted))
    anchored = None
    # Once the goal's own roof located a nearby free cursor, do not alternate
    # that correction with another castle's vote as the cursor covers the
    # roof (g403: x=216 -> 205 -> right 10 -> left 10). Away from screen
    # edges, screen displacement is measured; at an edge the camera scrolls
    # and dead reckoning alone is insufficient, so re-localize normally.
    locked = (mem.get('goal_anchor_lock') == goal_name and goal_name and world and last
              and last.get('screen') and not mem.get('uncertain') and not screen.marker
              and goal_name in castles
              and all(not _at_edge(s[a], bounds) and not _at_edge(last['screen'][a], bounds)
                      for a, bounds in ((0, EDGE_X), (1, EDGE_Y)))
              and sum(abs(world[a] - castles[goal_name][a]) for a in (0, 1)) <= 48)
    if locked:
        mem['cursor'] = world
        mem['anchor'] = goal_name
        return world
    mem.pop('goal_anchor_lock', None)
    if found:
        cam, anchored = found
        cam, anchored = _goal_anchor(roofs, castles, cam, anchored, goal_name)
        new = [cam[0] + s[0], cam[1] + s[1]]
        if mem.get('uncertain') or not world or abs(new[0] - world[0]) + abs(new[1] - world[1]) <= 48:
            world = new
            if (goal_name and anchored == goal_name and not screen.marker
                    and sum(abs(new[a] - castles[goal_name][a]) for a in (0, 1)) <= 48):
                mem['goal_anchor_lock'] = goal_name
            mem['uncertain'] = False
            mem.pop('nav_search', None)
            mem.pop('nav_search_leg', None)
            mem.pop('select_used', None)
            if not screen.marker:
                observe_owners(mem, roofs, cam)
        else:
            anchored = None
    mem['cursor'] = world
    mem['anchor'] = anchored
    return world


GOAL_ANCHOR_PX = 16           # voted camera error seen between castles (g401: 11 px)


def _goal_anchor(roofs, castles, cam, anchored, goal_name):
    """Re-anchor the camera on the goal castle's own roof when it is visible.

    The measured castle cells disagree with each other by several pixels, so
    a camera voted from another roof can put the cursor one cell off the
    goal while the estimate says it arrived (g401 2026-09-27: the cursor sat
    11 px below キカンドン and A opened nothing 900 times). The goal roof
    itself is the ground truth for the cell that opens its menu.
    """
    if not goal_name or goal_name not in castles:
        return cam, anchored
    gx, gy = castles[goal_name]
    near = [(abs(r['target'][0] + cam[0] - gx) + abs(r['target'][1] + cam[1] - gy), r)
            for r in roofs]
    near = [(d, r) for d, r in near if d <= GOAL_ANCHOR_PX]
    if len(near) != 1:
        return cam, anchored
    roof = near[0][1]
    return (gx - roof['target'][0], gy - roof['target'][1]), goal_name


OWNER_CONFIRM = 2             # consecutive anchored map readings before a change
CAPTURE_READ_DELAY = 30       # ticks after a capture before its roster is read
ATTACK_SUCCESSOR_CAPTURE_WATCH_TICKS = 240   # bounded aftermath window; evidence only, never control input


def observe_owners(mem, roofs, cam):
    """Track castle ownership from roof colours on anchored map frames.

    A castle taken while nobody defends it shows only 「せめこまれました」 and no
    battle, so ``battle_end`` never revokes it (g401: ジョンリギ turned blue at
    20:12 but stayed "captured", and its chart order kept waiting on it).
    Two consecutive readings are needed; home and boss castles are ignored.
    """
    chapter = mem.get('chapter') or 0
    castles = chart.castles(chapter)
    fixed = {chart.home_castle(chapter), chart.boss_castle(chapter), *chart.boss_sites(chapter)}
    if len(roofs) < 2:
        return                      # one lone roof: camera association not trusted
    seen = {}
    for roof in roofs:
        wx, wy = roof['target'][0] + cam[0], roof['target'][1] + cam[1]
        hits = [name for name, (x, y) in castles.items() if abs(wx - x) + abs(wy - y) <= 12]
        if len(hits) == 1 and roof.get('kind') in ('own', 'enemy'):
            seen[hits[0]] = roof['kind']
    streak = mem.setdefault('owner_streak', {})
    for castle, kind in seen.items():
        prev = streak.get(castle) or {}
        count = prev.get('count', 0) + 1 if prev.get('kind') == kind else 1
        streak[castle] = {'kind': kind, 'count': count,
                          **({'world_flag_vetoed': True} if prev.get('world_flag_vetoed')
                             and prev.get('kind') == kind else {})}
        if count < OWNER_CONFIRM or castle in fixed:
            continue
        from .roster import owner
        captured = mem.setdefault('captured', [])
        if kind == 'enemy':
            # The enemy roof is ownership evidence on its own.
            owner(mem, STATUS_NAMES.get(castle, castle), 'enemy')
            if castle in captured:
                (mem.get('castle_income') or {}).pop(STATUS_NAMES.get(castle, castle), None)
                mem['captured'] = [c for c in captured if c != castle]
                lost = mem.setdefault('lost', [])
                if castle not in lost:
                    lost.append(castle)
                garrison_lost(mem, castle)
                # Ownership changed hands: the remembered defender is stale.
                (mem.get('castle_defenders') or {}).pop(castle, None)
                _record(mem, 'castle_lost_observed', castle=castle,
                        observed_metric={'roof': kind, 'readings': count},
                        resulting_event=f'lost:{castle}',
                        reason='占領していた城の屋根が敵の色になったため失陥として奪還対象にする')
                _tally(mem, 'castle_losses')
        elif kind == 'own' and castle in captured:
            # Already ours: keep the ownership record from drifting.
            owner(mem, STATUS_NAMES.get(castle, castle), 'own')
        elif kind == 'own':
            flag = (mem.get('world_flags') or {}).get(castle) or {}
            if (flag.get('kind') == 'enemy' and flag.get('chapter') == chapter
                    and 0 <= int(mem.get('tick') or 0) - int(flag.get('tick') or 0) <= WORLD_FLAG_TRUST):
                # g684 2-8 15:12:45: four roof reads called スペンソニア ours
                # while every world map flew its enemy flag; the false capture
                # met all_captured and sent the hero to the boss castle.
                # Record the veto BEFORE the ownership update: g1163
                # 2026-11-13 14:05 vetoed オオキク's own roof while the world
                # flag was enemy, yet castle_ownership already said own, so
                # the presentation thought it ours while the corridor kept
                # targeting it as a retake.
                if not streak[castle].get('world_flag_vetoed'):
                    streak[castle]['world_flag_vetoed'] = True
                    _record(mem, 'castle_owned_vetoed', castle=castle,
                            observed_metric={'roof': kind, 'readings': count,
                                             'world_flag_tick': flag.get('tick')},
                            reason='屋根は自軍色だが直近の全体マップの旗が敵のため占領と扱わない')
                continue
            owner(mem, STATUS_NAMES.get(castle, castle), 'own')
            (mem.get('castle_income') or {}).pop(STATUS_NAMES.get(castle, castle), None)
            captured.append(castle)
            if castle in (mem.get('lost') or []):
                mem['lost'] = [c for c in mem['lost'] if c != castle]
            _note_attack_successor_capture(mem, castle, source='roof', reading=kind)
            _record(mem, 'castle_owned_observed', castle=castle,
                    observed_metric={'roof': kind, 'readings': count},
                    resulting_event=f'captured:{castle}',
                    reason='城の屋根が自軍の色のため占領として扱う')


def _note_attack_successor_capture(mem, castle, *, source, reading=None):
    """Correlate an unbooked capture with a just-accepted defender succession.

    This is evidence only: the ownership update itself stays owned by the
    caller, and the record says the earlier successor inference may have hid a
    capture rather than proving that it did.
    """
    watch = mem.get('attack_successor_capture_watch')
    if not isinstance(watch, dict):
        return False
    if watch.get('castle') != castle or watch.get('chapter') != (mem.get('chapter') or 0):
        return False
    start, now = watch.get('tick'), mem.get('tick')
    if type(start) is not int or type(now) is not int:
        return False
    elapsed = now - start
    if elapsed < 0 or elapsed > ATTACK_SUCCESSOR_CAPTURE_WATCH_TICKS:
        mem.pop('attack_successor_capture_watch', None)
        return False
    mem.pop('attack_successor_capture_watch', None)
    labels = {key: watch[key] for key in ('ally', 'enemy', 'previous_enemy')
              if isinstance(watch.get(key), str) and watch.get(key)}
    metric = {'elapsed_ticks': elapsed, 'capture_source': source,
              'successor_tick': start}
    if reading in ('own', 'enemy'):
        metric['capture_reading'] = reading
    _record(mem, 'attack_successor_capture_evidence', castle=castle, **labels,
            observed_metric=metric,
            resulting_event=f'captured:{castle}',
            reason='攻撃側連戦と判断した直後に、戦闘結果で記録されていない自軍所有証拠が出たため、占領が連戦判定へ隠れた可能性を示す')
    return True


SORTIE_BUSY_TICKS = 400       # legacy observation window (~10 min), NOT proof of arrival
BOSS_ARRIVAL_LIMIT = 2 * SORTIE_BUSY_TICKS
# g1133 chapter 6: 603 chart cells took 23-32 min and 740 cells took 34 min.
# The rate must cover the slow end (32 min / 603 cells = 3.18 ticks/cell): at
# 2.4 the limit was 1447 and a march measured at 1701 ticks was declared
# overdue while it could still arrive, re-sending the same order.
# Measured on chapter 6 (g1163 2026-11-05): a march takes ~3.2 observations per
# chart cell. The rate is the game's walking speed, not a chapter property, so
# it applies to every chapter that has no measured override. Chapters without an
# entry used the fixed 800-observation default and declared long marches overdue
# while they were still walking (g1163 chapter 8 2026-11-09 23:22: three
# あるまむーん marches to おだわら/まつやま were abandoned at 1675-1813).
MARCH_TICKS_PER_CELL = {6: 3.2}
DEFAULT_MARCH_TICKS_PER_CELL = 3.2
# Chapters whose short-map marches keep the fixed window: chapter 3's sites and
# chapter 4's four kings are reached across a road map whose walking time was
# never measured in cells, and their relaunch budgets are calibrated to the
# 800-observation bound (tests/test_hanjuku_boss_sortie_overdue.py).
FIXED_LIMIT_CHAPTERS = frozenset({3, 4})
LONG_MARCH_TICKS = 6 * SORTIE_BUSY_TICKS   # window for late arrival binding
MARCH_ARRIVAL_CAP = LONG_MARCH_TICKS

# A general whose march outlived its window is not proven anywhere, so he is
# marked location-unknown and kept out of new sorties until his castle is read.
# Nothing walks the road castles to clear that mark in chapter 9's mechanical
# mode, and the marks only accumulate: g1163 2026-11-11 23:0x had 29 of the 32
# living generals unknown, which left about three usable and starved the front
# while captured castles flipped back and forth. The mark therefore expires;
# the next sortie's live list read settles where he actually stands.
LOCATION_UNKNOWN_TTL = 2 * SORTIE_BUSY_TICKS


def mark_location_unknown(mem, name, tick=None):
    """Keep a general out of new sorties until his location is measured."""
    if not isinstance(name, str) or not name:
        return
    unknown = _world(mem).setdefault('general_location_unknown', [])
    if name not in unknown:
        unknown.append(name)
    since = _world(mem).setdefault('general_location_unknown_at', {})
    if name not in since:
        since[name] = int((mem.get('tick') or 0) if tick is None else tick)


def garrison_lost(mem, castle):
    """Drop a lost castle's remembered residents as location-unknown.

    Every loss path pops ``world.garrison[castle]`` so the fallen castle no
    longer claims residents. Until docich#3963 the members were discarded
    with the row: the country's general count then exceeded
    ``in garrison + location unknown`` and nobody was scheduled to be
    re-read (g1163 2026-11-12 01:2x: 32 generals, 0 in garrison, only 5
    unknown after the two castles fell). Marking each member unknown
    keeps the deficit visible to the plan; the mark expires or is
    corrected by the next live list read, exactly like an unconfirmed
    march's mark.
    Returns the dropped member list.
    """
    garrison = _world(mem).get('garrison')
    members = list((garrison or {}).pop(castle, None) or ())
    # The page was a snapshot of the castle while it was ours. Left behind it
    # would outlive the ownership and mislead the first read after a retake
    # (g1163 2026-11-13 22:3x: garrison_partial['ドンドン'] still listed
    # キャロット while the castle flew the enemy flag).
    partial = _world(mem).get('garrison_partial')
    if isinstance(partial, dict):
        partial.pop(castle, None)
    partial_tick = _world(mem).get('garrison_partial_tick')
    if isinstance(partial_tick, dict):
        partial_tick.pop(castle, None)
    for name in members:
        mark_location_unknown(mem, name)
    return members


def repair_false_boss_capture(mem):
    """Remove ownership artifacts a boss castle cannot legitimately have.

    Boss castles/sites are special assault targets, not ownable towns: roof
    ownership already ignores them, but older battle-end bookkeeping added the
    castle to ``captured`` after a defender defeat.  That one row then made the
    boss castle look like a usable roster/source and hid it from boss-target
    planning.  Drop the ownership row and the derived roster/read markers;
    residents falsely placed there become location-unknown rather than being
    erased.
    """
    chapter = mem.get('chapter') or 0
    if type(chapter) is not int or chapter <= 0:
        return []
    sites = set(chart.boss_sites(chapter) or ()) | {chart.boss_castle(chapter)}
    if not sites:
        return []
    captured = mem.get('captured')
    captured_hits = [c for c in captured if c in sites] if isinstance(captured, list) else []
    lost = mem.get('lost')
    lost_hits = [c for c in lost if c in sites] if isinstance(lost, list) else []
    world = _world(mem)
    dropped = {}
    derived = set()
    for castle in sorted(sites):
        garrison = world.get('garrison') or {}
        partial = world.get('garrison_partial') or {}
        if castle in garrison or castle in partial:
            members = garrison_lost(mem, castle)
            dropped[castle] = members[:8]
            derived.add('garrison')
        for key in ('roster_read_due', 'castle_income', 'castle_ownership', 'castle_defenders'):
            for mapping in (mem.get(key), world.get(key)):
                if not isinstance(mapping, dict):
                    continue
                names = {castle, STATUS_NAMES.get(castle, castle)}
                if any(name in mapping for name in names):
                    for name in names:
                        mapping.pop(name, None)
                    derived.add(key)
    if not (captured_hits or lost_hits or dropped or derived):
        return []
    if isinstance(captured, list):
        mem['captured'] = [c for c in captured if c not in sites]
    if isinstance(lost, list):
        mem['lost'] = [c for c in lost if c not in sites]
    _record(mem, 'false_boss_capture_removed',
            observed_metric={'captured': captured_hits, 'lost': lost_hits,
                             'dropped_garrison': dropped,
                             'derived': sorted(derived)},
            reason='ボス城は所有城ではないため、誤って保存された占領・在城・名簿確認状態を除去する')
    return sorted(set(captured_hits) | set(lost_hits) | set(dropped))


def expire_unknown_locations(mem, now=None, ttl=None):
    """Let a stale location mark go so the army is not permanently crippled."""
    world = _world(mem)
    unknown = world.get('general_location_unknown')
    if not isinstance(unknown, list) or not unknown:
        return []
    now = int(mem.get('tick') or 0) if now is None else int(now)
    ttl = LOCATION_UNKNOWN_TTL if ttl is None else int(ttl)
    since = world.get('general_location_unknown_at')
    if not isinstance(since, dict):
        since = world['general_location_unknown_at'] = {}
    released, kept = [], []
    for name in unknown:
        at = since.get(name)
        if type(at) is not int:
            since[name] = now                 # start the clock, never expire blind
            kept.append(name)
        elif now - at >= ttl:
            released.append(name)
            since.pop(name, None)
        else:
            kept.append(name)
    if released:
        world['general_location_unknown'] = kept
    return released


def march_arrival_limit(mem, sortie):
    """Bound an unconfirmed march by the chapter's measured chart distance.

    Keep this pure estimate in the observed-world layer so both strategy and
    busy-general bookkeeping use the same bound without an upwards import.
    An exceeded bound is not evidence that a general has arrived.
    """
    chapter_now = mem.get('chapter') or 0
    rate = MARCH_TICKS_PER_CELL.get(chapter_now)
    if rate is None:
        if chapter_now in FIXED_LIMIT_CHAPTERS:
            return BOSS_ARRIVAL_LIMIT
        rate = DEFAULT_MARCH_TICKS_PER_CELL
    cells = chart.castles(mem.get('chapter'))
    source = cells.get(sortie.get('source'))
    target_name = sortie.get('target') or sortie.get('planned_target')
    target = cells.get(target_name)
    if not source or not target:
        return BOSS_ARRIVAL_LIMIT
    distance = ((source[0] - target[0]) ** 2 + (source[1] - target[1]) ** 2) ** 0.5
    limit = max(BOSS_ARRIVAL_LIMIT, min(MARCH_ARRIVAL_CAP, round(distance * rate)))
    # Boss paths can detour through forest; the Euclidean distance underestimates.
    if chart.is_boss_castle(target_name):
        limit = MARCH_ARRIVAL_CAP
    hops = chart.corridor_gap(chapter_now, sortie.get('source'), target_name)
    if hops:
        # docich#3952: chapter 9 transfers may ride several owned road castles
        # in one march. A road leg costs roughly a short march each, while the
        # Euclidean distance above ignores the winding road entirely; bound
        # the window by the hop count so a long direct transfer is not
        # declared overdue mid-march.
        limit = max(limit, min(MARCH_ARRIVAL_CAP, hops * SORTIE_BUSY_TICKS))
    return limit


def _en_route(mem):
    """(generals, targets) of launches without an observed end.

    The 400-observation display window is shorter than measured 20-40 minute
    marches. Keep generals and their targets busy until the strategy's
    distance-aware arrival limit; then overdue reconciliation determines
    whether to retry. An overdue/arrived receipt is never treated as moving.
    Missing or future ticks are not evidence of a fresh march.
    """
    now = int(mem.get('tick') or 0)
    sorties = [
        s for s in _sorties(mem).values()
        if isinstance(s, dict)
        and s.get('status') in ('en_route', 'launched_unconfirmed')
        and type(s.get('tick')) is int
        and 0 <= now - s['tick'] < max(SORTIE_BUSY_TICKS, march_arrival_limit(mem, s))
    ]
    return ({s.get('general') for s in sorties if s.get('general')},
            {s['target'] for s in sorties if s.get('target')})


WORLD_FLAG_TRUST = 200   # observations a world-map (Y) flag outranks a roof reading


def _confirmed_flags(mem, flags):
    """Keep only flag values that were read twice in a row.

    g1163 2026-11-12 09:54-11:19: ドンドン and サヌト changed hands at the same
    minute they were captured (two ownership records each), and オシロガ did it
    twice. A roof that is hidden, clipped or the wrong colour reads as the other
    owner, and the plan then chased a castle that had never changed hands. A
    disagreeing value has to survive two consecutive reads before it counts;
    the agreeing ones pass straight through.
    """
    known = mem.get('world_map_flags')
    if not isinstance(known, dict):
        known = {}
    pending = mem.get('world_map_pending')
    if not isinstance(pending, dict):
        pending = {}
    chapter = mem.get('chapter') or 0
    home = chart.home_castle(chapter)
    confirmed, still_pending = {}, {}
    for castle, owner in pending.items():
        if castle not in flags:
            # A roof hidden under the Y cursor was never read on this pass.
            # That is absence of evidence, not a contradicting read: keep the
            # first disagreement pending so the next unobscured read can
            # confirm it.
            still_pending[castle] = owner
    for castle, owner in flags.items():
        previous = known.get(castle)
        # The home castle has its own loss/recovery rules below; it is never
        # held back here.
        if castle == home or chart.is_boss_castle(castle):
            confirmed[castle] = owner
            continue
        if previous is None or previous == owner:
            confirmed[castle] = owner
            continue
        if pending.get(castle) == owner:
            confirmed[castle] = owner            # the same disagreement again
        else:
            still_pending[castle] = owner
    mem['world_map_pending'] = still_pending
    return confirmed


def _apply_world_flags(mem, flags):
    chapter = mem.get('chapter') or 0
    from .roster import owner
    seen = mem.setdefault('world_flags', {})
    home = chart.home_castle(chapter)
    for name, kind in flags.items():
        if name in chart.castles(chapter):
            # Home and boss keep their immediate record (home has its own
            # loss/recovery rules, the boss is never a normal ownership cell).
            # Every other castle's ownership is written with the confirmed
            # captured/lost update below: g1163 2026-11-13 16:0x had
            # castle_ownership['ドンドン']=enemy while captured still held it
            # and lost did not list it, because the flag read was recorded
            # before _confirmed_flags and the captured/lost update was
            # skipped as unconfirmed.
            if name == home or chart.is_boss_castle(name):
                owner(mem, STATUS_NAMES.get(name, name), kind)
            seen[name] = {'kind': kind, 'tick': int(mem.get('tick') or 0), 'chapter': chapter}
    home = chart.home_castle(chapter)
    cur = mem.get('battle') or {}
    castle = cur.get('castle')
    if (cur.get('side') == 'defense' and castle in chart.castles(chapter)
            and type(cur.get('ally_hp')) is int and cur['ally_hp'] == 0
            and type(cur.get('enemy_hp')) is int and cur['enemy_hp'] > 0
            and flags.get(castle) in ('own', 'enemy')):
        # This flag was read after this defender's zero HP, not before entry
        # or in an earlier battle/month. Keep it only inside this battle.
        cur['defeat_owner'] = {'castle': castle, 'chapter': chapter, 'owner': flags[castle]}
    captured = mem.setdefault('captured', [])
    changed = []
    home_owner = flags.get(home)
    if home_owner == 'enemy':
        # g407 03:53: the home castle flew an enemy flag while every sortie
        # still treated it as ours and fell back to it.
        # A successful retake can also put home in captured. Remove that old
        # receipt even when a hotloaded state already has home_lost=True.
        if home in captured or home not in (mem.get('lost') or []):
            # A completed defense loss already recorded the current capturer.
            # Only a new ownership loss invalidates that defender evidence.
            (mem.get('castle_defenders') or {}).pop(home, None)
        mem['captured'] = captured = [c for c in captured if c != home]
        if not mem.get('home_lost'):
            changed.append(('lost', home))
        mem['home_lost'] = True
        lost = mem.setdefault('lost', [])
        if home not in lost:
            lost.insert(0, home)
        garrison_lost(mem, home)
    elif home_owner == 'own' and (mem.get('home_lost') or home in (mem.get('lost') or [])):
        # A defense loss lists home in lost without home_lost; the own flag
        # clears that too (g1075 14:24: アルマムーン own, still lost).
        mem['home_lost'] = False
        mem['lost'] = [c for c in mem.get('lost') or [] if c != home]
        changed.append(('captured', home))
    flags = _confirmed_flags(mem, flags)
    for castle, owner_kind in flags.items():
        if castle == home or chart.is_boss_castle(castle):
            continue
        # The ownership record moves with the confirmed captured/lost update,
        # so a single misread flag cannot leave castle_ownership alone.
        owner(mem, STATUS_NAMES.get(castle, castle), owner_kind)
        if owner_kind == 'enemy' and castle in captured:
            mem['captured'] = captured = [c for c in captured if c != castle]
            lost = mem.setdefault('lost', [])
            if castle not in lost:
                lost.append(castle)
            garrison_lost(mem, castle)
            # Ownership changed hands: the remembered defender is stale.
            (mem.get('castle_defenders') or {}).pop(castle, None)
            changed.append(('lost', castle))
        elif owner_kind == 'own' and castle not in captured:
            captured.append(castle)
            mem['lost'] = [c for c in mem.get('lost') or [] if c != castle]
            # The castle's own list is the receipt for who stands there now:
            # the winner occupied it, and residents that retreated come back.
            # Without this read they stay in general_location_unknown
            # (g1163 2026-11-13 17:3x: オオキク was retaken and バゲット /
            # ジェラート / チコリ / ビーツ stayed unknown).
            mem.setdefault('roster_read_due', {})[castle] = (
                int(mem.get('tick') or 0) + CAPTURE_READ_DELAY)
            changed.append(('captured', castle))
    # The Y view is read once per picker step and once per survey; recording
    # the same flag set again (g1133 2026-11-05: 204 owners records an hour,
    # most of them identical picker steps) hid real changes in the log.
    # The signature has to survive the policy's JSON round trip: a tuple is
    # reloaded as a list, so a tuple never compares equal again and the same
    # flag set was recorded on every observation anyway (measured 2026-11-05:
    # 147 owners records an hour over nine distinct flag sets).
    # A partial read is not a change. The view drops a flag whenever a roof is
    # hidden or misread, so the same map arrived as 10, 11 or 12 entries and
    # every set counted as news (g1163 2026-11-12 08:5x: 56 owners records an
    # hour, none of them an actual ownership change). Only a value that
    # disagrees with what we already knew is recorded.
    known = mem.get('world_map_flags')
    if not isinstance(known, dict):
        known = {}
    differences = {castle: owner for castle, owner in flags.items()
                   if known.get(castle) != owner}
    if differences:
        mem['world_map_flags'] = {**known, **flags}
        mem['world_map_signature'] = [[k, v] for k, v in sorted(mem['world_map_flags'].items())]
        _record(mem, 'world_map_owners', observed_metric=flags,
                resulting_event=[f'{k}:{c}' for k, c in changed] or None,
                reason='全体マップの旗の色で全城の所有を確認')
    for kind, castle in changed:
        if kind == 'captured':
            _note_attack_successor_capture(mem, castle, source='world_map', reading=flags[castle])
        _record(mem, 'castle_lost_observed' if kind == 'lost' else 'castle_owned_observed',
                castle=castle, observed_metric={'world_map': flags[castle]},
                resulting_event=f'{kind}:{castle}',
                reason=('全体マップで城の旗が敵の色になったため失陥として奪還対象にする'
                        if kind == 'lost' else '全体マップで城の旗が自軍の色のため占領として扱う'))
        if kind == 'lost':
            _tally(mem, 'castle_losses')


SEASON_SITE_CONFIRM = 2        # consecutive Y-view readings before a site state changes
SEASON_SITE_HIDDEN_CONFIRM = 3 # a no-skull/covered site needs one more reading


def _season_site_readings(sites):
    """Normalise a legacy ``{site: state}`` or a ``season_site_readings`` payload."""
    if isinstance(sites, dict) and isinstance(sites.get('readings'), dict):
        return sites['readings'], bool(sites.get('healthy'))
    out = {}
    for name, kind in (sites or {}).items():
        out[name] = {'kind': 'skull' if kind == 'open' else 'closed'}
    return out, True


def _apply_season_sites(mem, sites):
    """Keep chapter 4's cleared 四季王 sites closed from the Y view's markers.

    g1163 2026-11-09: 北西/北東/南西 had been cleared (owner report; the live
    Y view drew their pennants) but the bot kept sortieing to them, because a
    king fight that ends on the closing dialogue leaves no measured 0 HP and
    so never reached ``boss_victories``. The marker is direct evidence, so it
    also stops the next sortie there. Two consecutive readings are required,
    an unreadable marker keeps the previous state, and the impossible
    "all four closed while the chapter is not over" reading is refused so a
    misread can never park the whole chapter.

    g1342 2026-11-24: a defeated king stops drawing its skull while our camp
    stays on the site, which is the owner's only in-game defeat evidence. A
    site whose skull is absent but whose box is not clean terrain is therefore
    ``hidden``, not unreadable: three consecutive healthy readings close it.
    The frame must still read at least two other sites definitively, so a
    dimmed/transitional frame never closes anything. A skull reading reopens a
    site, which keeps a wrong closure bounded and reversible.
    """
    chapter = mem.get('chapter') or 0
    if chapter != 4 or not sites:
        return
    readings, healthy = _season_site_readings(sites)
    if not readings:
        return
    sites_all = set(chart.boss_sites(4))
    closed_now = {name for name, row in readings.items()
                  if isinstance(row, dict) and row.get('kind') == 'closed'}
    if (closed_now >= sites_all and (mem.get('boss_defeated') or 0) != 4):
        # The chapter cannot still be running with every site cleared: this is
        # a misread (gold frame/cursor pixels), never a reason to park the
        # whole chapter. One record per reading signature.
        digest = [list(item) for item in sorted((name, 'closed') for name in closed_now)]
        if mem.get('season_sites_refused') != digest:
            mem['season_sites_refused'] = digest
            _record(mem, 'season_sites_all_closed_refused',
                    observed_metric={'sites': sorted(closed_now), 'marker': 'closed'},
                    reason='全4地点が撃破済みの印でも章が終わっていないため、読み違いとして記録しない')
        return
    seen = mem.setdefault('season_sites', {})
    streak = mem.setdefault('season_site_streak', {})
    tick = int(mem.get('tick') or 0)
    for name, reading in sorted(readings.items()):
        if not isinstance(reading, dict):
            continue
        kind = reading.get('kind')
        if kind not in ('skull', 'closed', 'hidden', 'ambiguous', 'cursor'):
            kind = 'unreadable'
        if kind == 'cursor':
            # The Y view's own cursor sits on this box: nothing can be read, so
            # neither the state, the marker nor the streaks change (g1342
            # 2026-11-25 00:24: its outline once read as a live skull).
            held = seen.get(name)
            if isinstance(held, dict):
                held['cursor_tick'] = tick
                held['cursor_streak'] = int(held.get('cursor_streak') or 0) + 1
            continue
        if kind == 'hidden' and not healthy:
            # A dimmed/transitional frame has no reliable skull read anywhere;
            # it is not evidence that this particular king disappeared.
            kind = 'unreadable'
        streak_kind = 'open' if kind == 'skull' else kind
        previous = streak.get(name) or {}
        count = previous.get('count', 0) + 1 if previous.get('kind') == streak_kind else 1
        streak[name] = {'kind': streak_kind, 'count': count,
                        'chapter': chapter, 'tick': tick}
        row = seen.get(name)
        if not isinstance(row, dict):
            row = seen[name] = {'state': None, 'chapter': chapter, 'tick': tick,
                                'readings': 0}
        was = row.get('marker')
        row.update({'marker': kind, 'marker_tick': tick, 'last_read_tick': tick,
                    'light': reading.get('light'), 'terrain': reading.get('terrain'),
                    'camp': reading.get('camp'), 'cursor_streak': 0,
                    'shape': reading.get('shape'),
                    # Why the skull is missing: our own flag sits on the box. An
                    # abandoned camp hides a live king's skull too, so this is
                    # recorded evidence only and never changes the rule.
                    'hidden_with_camp': (kind == 'hidden'
                                         and (reading.get('camp') or 0) >= SEASON_CAMP_MIN),
                    'hidden_streak': count if kind == 'hidden' else 0,
                    'ambiguous_streak': count if kind == 'ambiguous' else 0,
                    'unreadable_streak': count if kind == 'unreadable' else 0,
                    'frame_healthy': healthy, 'chapter': chapter})
        if was != kind:
            # Keep the transition (hidden/ambiguous/unreadable included) in the
            # decision log; the site's counters above are the cadence evidence.
            _record(mem, 'season_site_marker', castle=name,
                    observed_metric={'marker': kind, 'previous': was,
                                     'camp': reading.get('camp'),
                                     'hidden_with_camp': row['hidden_with_camp'],
                                     'light': reading.get('light'),
                                     'terrain': reading.get('terrain'),
                                     'healthy': healthy, 'streak': count},
                    reason='全体マップの四季王マスを再読し、ドクロ可視/曖昧/隠れ/読めないの別を記録する')
        if kind in ('ambiguous', 'unreadable'):
            # A partial skull, or a skull-less box in a frame that is not
            # trustworthy, is neither a live-king confirmation nor a defeat;
            # leave the state alone and let the order priority use the marker.
            continue
        target_state = 'open' if kind == 'skull' else 'closed'
        need = SEASON_SITE_HIDDEN_CONFIRM if kind == 'hidden' else SEASON_SITE_CONFIRM
        if count < need:
            continue
        if row.get('state') == target_state and row.get('chapter') == chapter:
            continue
        if target_state == 'closed' and (mem.get('boss_defeated') or 0) != 4:
            closed = {other for other, value in seen.items()
                      if isinstance(value, dict) and value.get('state') == 'closed'
                      and value.get('chapter') == chapter}
            closed.add(name)
            if len(closed) >= len(chart.boss_sites(4)):
                _record(mem, 'season_sites_all_closed_refused', castle=name,
                        observed_metric={'closed': sorted(closed),
                                         'readings': count, 'marker': kind,
                                         'healthy': healthy},
                        reason='全4地点が撃破済みの印でも章が終わっていないため、読み違いとして記録しない')
                continue
        was_closed = row.get('state') == 'closed'
        row.update({'state': target_state, 'chapter': chapter, 'tick': tick,
                    'readings': count, 'marker': kind})
        if target_state == 'open' and was_closed:
            _restore_site_step(mem, name)
        _record(mem, 'season_site_closed' if target_state == 'closed' else 'season_site_open',
                castle=name,
                observed_metric={'site': name, 'marker': kind, 'readings': count,
                                 'camp': reading.get('camp'),
                                 'hidden_with_camp': row['hidden_with_camp'],
                                 'light': reading.get('light'),
                                 'terrain': reading.get('terrain'),
                                 'healthy': healthy},
                resulting_event=f'{target_state}:{name}',
                reason=('全体マップの四季王のドクロが連続して消えていたため、この地点は撃破済みとして出撃しない'
                        if target_state == 'closed' and kind == 'hidden' else
                        '全体マップの四季王の印が旗に変わったため、この地点は撃破済みとして出撃しない'
                        if target_state == 'closed' else
                        '全体マップの四季王の印がドクロのため、撃破済みの記録を取り消して出撃対象へ戻す'))


def _restore_site_step(mem, site):
    """A reopened site returns to an adopted mechanical boss plan.

    The mechanical plan is rebuilt without closed sites, so a wrongly closed
    site would otherwise wait until that plan is exhausted. Only the plan's
    order list and a never-run step's status are touched; the closure itself
    stored nothing else (no done/dropped step, no victory, no boss_defeated).
    """
    region = _plan_region(mem)
    stored = region.get('chart_plan')
    orders = stored.get('orders') if isinstance(stored, dict) else None
    if not isinstance(orders, list) or stored.get('source') != 'mechanical':
        return
    base = next((o for o in chart.orders(4) if o.get('target') == site), None)
    if base is None or any(isinstance(o, dict) and o.get('step') == base['step'] for o in orders):
        return
    orders.append({**base, 'cards': list(base.get('cards') or ()), 'after': base.get('after')})
    status = region.setdefault('orders', {})
    if status.get(base['step']) in (None, 'failed'):
        status[base['step']] = 'pending'
    _record(mem, 'season_site_step_restored', chart_step=base['step'],
            observed_metric={'site': site},
            reason='ドクロが再び読めて地点が open に戻ったため、機械ボス計画へその地点のstepを戻す')


BOSS_SKULL_READINGS = 2      # equal Y-view skull readings before the cell is used


def _apply_skull_boss(mem, frame):
    """Locate a boss from the Y view's boss skull.

    Chapter 3's boss skull is the same sprite for chapter 4's sites and for a
    moving boss, so a single skull on the whole-island view is the boss's
    current cell. Two equal readings are required, an unreadable view keeps
    the previous value, and the orchestrator decides how long it stays valid
    (a moving boss ages out, a static one keeps its measured cell).
    Chapter 4's four sites are read by ``_apply_season_sites`` instead.
    """
    chapter = mem.get('chapter') or 0
    if chapter in (0, 4) or frame is None:
        return
    from .readers import skull_cell_at, y_view_skulls
    skulls = y_view_skulls(frame)
    if len(skulls) != 1:
        mem.pop('boss_cell_streak', None)
        # #4447: a moving-boss chapter that never measures a cell is invisible
        # until the boss order is expected. Surface how many skull sprites the
        # view actually drew (0 = none on screen, 2+ = castle sites share the
        # sprite) so the next whole-island read can be diagnosed. Record only
        # on a count change to keep the frequent survey quiet.
        if mem.get('boss_skull_unmeasured') != len(skulls):
            mem['boss_skull_unmeasured'] = len(skulls)
            _record(mem, 'boss_skull_unmeasured',
                    observed_metric={'skulls': len(skulls), 'chapter': chapter},
                    reason='ボスドクロが1つに検出されないためセル未測定。検出数で原因を切り分ける')
        return
    mem.pop('boss_skull_unmeasured', None)
    cell = skull_cell_at(skulls[0], chapter)
    if cell is None:
        return
    streak = mem.get('boss_cell_streak') or {}
    count = (streak.get('count', 0) + 1) if streak.get('cell') == list(cell) else 1
    mem['boss_cell_streak'] = {'cell': list(cell), 'count': count}
    if count < BOSS_SKULL_READINGS:
        return
    previous = mem.get('boss_cell') or {}
    mem['boss_cell'] = {'chapter': chapter, 'cell': list(cell),
                        'tick': int(mem.get('tick') or 0), 'readings': count}
    # Owner 2026-11-20: the moving boss looks random but runs a fixed orbit,
    # so keep the measured track and let the pursuit place a general on it
    # instead of chasing the current cell. One entry per distinct cell keeps
    # the ring compact (16 is more than a full orbit of the observed sweep).
    track = mem.get('boss_cell_track')
    track = list(track) if isinstance(track, list) else []
    last = track[-1] if track else None
    if not (isinstance(last, dict) and isinstance(last.get('cell'), (list, tuple))
            and abs(last['cell'][0] - cell[0]) + abs(last['cell'][1] - cell[1]) < 16):
        track.append({'cell': list(cell), 'tick': int(mem.get('tick') or 0)})
        mem['boss_cell_track'] = track[-16:]
    if previous.get('chapter') != chapter or previous.get('cell') != list(cell):
        _record(mem, 'boss_cell_measured',
                observed_metric={'chapter': chapter, 'cell': list(cell), 'readings': count},
                resulting_event=f'boss_cell:{cell[0]},{cell[1]}',
                reason='全体マップのボスのドクロ位置からボスセルを実測した')


# Backwards-compatible name used by the chapter-9 moving-boss call sites.
_apply_moving_boss = _apply_skull_boss


def sortie_leg(mem, step=None, general=None):
    """(source, target) of a recorded march, by step or a general's latest one."""
    rows = _sorties(mem)
    row = rows.get(step) if step else None
    if not isinstance(row, dict):
        mine = [r for r in rows.values()
                if isinstance(r, dict) and general and r.get('general') == general]
        row = max(mine, key=lambda r: r['tick'] if type(r.get('tick')) is int else -1,
                  default=None)
    if row is None:
        return None
    leg = (row.get('source'), row.get('target') or row.get('planned_target'))
    return leg if all(isinstance(end, str) and end for end in leg) else None


def _owned(mem):
    """Captured ordinary castles plus home; boss sites are assault targets, never owned."""
    chapter = mem.get('chapter') or 0
    home = set() if mem.get('home_lost') else {chart.home_castle(chapter)}
    bosses = (set(chart.boss_sites(chapter) or ()) | {chart.boss_castle(chapter)}
              if type(chapter) is int and chapter > 0 else set())
    return (set(mem.get('captured') or []) | home) - bosses


def _hero_castle(mem):
    """The owned castle the hero is last known to stand in, or None.

    Known from a read general list, or the castle the hero last took. A
    recent sortie of the hero means he is out in the field.
    """
    if NAME in _en_route(mem)[0]:
        return None
    owned = _owned(mem)
    castles = chart.castles(mem.get('chapter') or 0)
    for castle, present in (_world(mem).get('garrison') or {}).items():
        if castle in owned and castle in castles and NAME in (present or ()):
            return castle
    return None


# ---------------------------------------------------------------- house (あたしの家)
# Measured field view position of the house per chapter (moved from the
# house flow so the economy strategy can read it without importing a flow).
HOUSE_VIEW = chart.HOUSE_VIEW


def _repair_hp_ready(info):
    hp, maximum = info.get('hp'), info.get('max_hp')
    return type(hp) is int and type(maximum) is int and maximum > 0 and hp == maximum


def _castle_status_after_sortie(info, sortie, mem):
    """A fresh named status permits rechecking a castle, not assuming arrival.

    A missing arrival toast must not make an old en_route hint permanent.
    The later castle picker still requires the actual named resident and a
    remaining defender before it permits any dispatch.
    """
    now, observed, launched = mem.get('tick'), info.get('observed_tick'), sortie.get('tick')
    return (info.get('location') == 'castle'
            and info.get('general') == sortie.get('general')
            and type(mem.get('chapter')) is int and mem['chapter'] > 0
            and type(info.get('observed_chapter')) is int
            and info['observed_chapter'] == mem.get('chapter')
            and isinstance(mem.get('month'), str) and bool(mem['month'])
            and info.get('month') == mem.get('month')
            and all(type(value) is int for value in (now, observed, launched))
            and 0 <= launched < observed <= now and now - observed <= 400)
