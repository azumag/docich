"""流れ層: 四季王の城のそばに残った野営を迎えに行く (スピードラン版 第4話だけ)。

The speedrun chart skips the monthly status walk, and a camp is recalled only
when its tent happens to be on screen. Nothing ever moved the camera to the
corner of a finished king, so two armies stayed there for hours (owner
2026-12-24). The whole map already tells which site has a tent: walk the field
cursor there and let the ordinary camp recall take over. Moving the tents also
uncovers the marker, so a king they were hiding is attacked again.
"""
from __future__ import annotations

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.decision_log import _record
from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME, SEASON_CAMP_MIN, _owned
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan_region, world as _world
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

KEY = 'site_camp_visit'
READ_LIMIT = 80          # field observations one trip may take
RETRY_TICKS = 200        # after a trip that recalled nobody
SPARE_WAIT_TICKS = 150   # a trip lets generals who can march leave first, this long at most

_BUSY = ('battle', 'castle_jump', 'general_jump', 'y_jump', 'expect_menu', 'picked',
         'world_map_pending', 'egg_battle')
_BUSY_FLOWS = ('house', 'month_sub', 'post_month_status', 'sortie_attempt',
               'boss_pursuit')


def on_trip(mem):
    """The cursor is on its way to a camp (or stands at it) right now."""
    state = mem.get(KEY)
    return (isinstance(state, dict) and state.get('chapter') == mem.get('chapter')
            and isinstance(state.get('trip'), dict))


def note_recall(mem):
    """A tent in view was taken over by a recall while the trip was under way."""
    if on_trip(mem):
        mem[KEY]['trip']['recall'] = True


def dispatch_waits(mem):
    """A starved dispatch that could start an order.

    In the boss phase ``order_dispatch_starved`` stays True while every pending
    order is blocked. Yielding to it then starts nothing, and it kept the
    winners of two kings camped for 24 more minutes (a0007, 2026-12-31).
    """
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    if not orders.order_dispatch_starved(mem):
        return False
    owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    return any(orders.order_start_blocker(order, mem, owned=owned) is None
               for order in orders._pending_dispatch_orders(mem))


def _recruits_unplaced(mem):
    """This month's recruits have neither been seen in a castle nor marched out.

    ``recruit_verification`` itself is only closed by a roster that shows the
    introduced candidates; with none remembered it stayed open after both
    recruits had fought a king (g2059 2027-01-02 09:34).
    """
    joined = mem.get('recruit_verification')
    if not isinstance(joined, dict) or joined.get('placement') != 'unclassified':
        return False
    counted = mem.get('country_general_count')
    names = counted.get('joined') if isinstance(counted, dict) else None
    if not names or list(counted.get('scope') or ()) != [mem.get('chapter'), mem.get('month')]:
        return True
    listed = {name for row in (_world(mem).get('garrison') or {}).values()
              if isinstance(row, (list, tuple)) for name in row}
    since, stations = mem.get('general_rejoined_at') or {}, mem.get('general_station') or {}

    def marched(name):
        left = (stations.get(name) or {}).get('tick')
        return type(left) is int and type(since.get(name)) is int and left >= since[name]
    return any(name not in listed and not marched(name) for name in names)


def _spare_general(mem):
    """A castle can send somebody, or this month's recruits are still unplaced."""
    if _recruits_unplaced(mem):
        return True
    return any(isinstance(names, (list, tuple)) and len(set(names) - {NAME}) >= 2
               for names in (_world(mem).get('garrison') or {}).values())


def _free(mem):
    """Nothing else needs the map.

    The estimated month end is not asked: a month counted 344 to 832
    observations in this chapter because battles count too, so half of every
    month was "close to its end" and the winner of a king stood camped while
    nobody was left to send (g2059 2027-01-02 09:33). A month scene that does
    cut a recall costs its few inputs; the recall's own step and hold limits
    bound what follows.
    """
    from docich.hanjuku_speedrun.hanjuku.flows import recall
    return not (any(mem.get(key) for key in _BUSY)
                or recall.recall_state(mem)
                or any(_flow(mem).get(key) for key in _BUSY_FLOWS)
                or _plan_region(mem).get('attack')
                or recall._dispatch_owner_foreign(mem)
                or dispatch_waits(mem))


def _beaten_tick(mem, site):
    """The tick this site's king was measured beaten, or None."""
    return max((row['tick'] for row in (mem.get('boss_victories') or {}).values()
                if isinstance(row, dict) and row.get('site') == site
                and row.get('chapter') == 4 and type(row.get('tick')) is int), default=None)


def _finished(mem, site, row):
    """The king is gone: closed on the whole map, or beaten before this reading.

    The closed state needs three readings of a covered site. The battle's own
    「しきおう…をたおした」 already proves it, so the first reading that shows
    the winner's tent is enough (g2059 2027-01-02: eight minutes earlier).
    """
    if row.get('state') == 'closed':
        return True
    beaten = _beaten_tick(mem, site)
    return beaten is not None and int(row.get('last_read_tick') or 0) >= beaten


def _due_site(mem, done):
    """A finished king's site whose newest whole-map reading shows our tent."""
    tick = int(mem.get('tick') or 0)
    for site, row in sorted((mem.get('season_sites') or {}).items()):
        if (not isinstance(row, dict) or row.get('chapter') != mem.get('chapter')
                or not _finished(mem, site, row)
                or (row.get('camp') or 0) < SEASON_CAMP_MIN
                or site not in chart.castles(4)):
            continue
        last = done.get(site)
        # After a trip only a newer whole-map reading can show another tent:
        # the recalled general has left, and his jump moved the cursor away.
        if (last is None or (int(row.get('last_read_tick') or 0) > last['tick']
                             and (last['recalled'] or tick - last['tick'] >= RETRY_TICKS))):
            return site
    return None


def _finish(mem, state, recalled, why):
    trip = state.pop('trip')
    state['done'][trip['site']] = {'tick': int(mem.get('tick') or 0), 'recalled': recalled}
    _record(mem, 'site_camp_visit_done', castle=trip['site'],
            observed_metric={'recalled': recalled, 'why': why, 'reads': trip['reads']},
            reason='四季王の城のそばの野営を迎えに行く移動を終える')


def step(screen, mem, frame):
    """Drive the field cursor to a left-behind camp, or None when not needed."""
    if (mem.get('chapter') != 4 or not rta_chart.enabled()
            or screen.kind != 'map' or frame is None or not _free(mem)):
        return None
    state = mem.get(KEY)
    if not isinstance(state, dict) or state.get('chapter') != 4:
        state = mem[KEY] = {'chapter': 4, 'done': {}}
    trip = state.get('trip')
    if (trip is not None and not trip.get('recall') and not trip.get('waited')
            and _spare_general(mem)):
        # Recruits joined or a march came home after the trip began: they leave
        # first (g2059 08:48:43, the month's first 40 free seconds went to the
        # old trip and two defenses followed before anybody could march).
        state.pop('trip')
        trip = None
    if trip is None:
        site = _due_site(mem, state['done'])
        if site is None:
            state.pop('due_since', None)
            return None
        tick = int(mem.get('tick') or 0)
        spare = _spare_general(mem)
        if spare and tick - state.setdefault('due_since', tick) < SPARE_WAIT_TICKS:
            return None
        state.pop('due_since', None)
        trip = state['trip'] = {'site': site, 'reads': 0, **({'waited': True} if spare else {})}
        _record(mem, 'site_camp_visit', castle=site,
                observed_metric={'camp': mem['season_sites'][site].get('camp'),
                                 'cursor': mem.get('cursor')},
                reason='四季王の城のそばに自軍の野営が残っているため、カーソルを寄せて城へ帰す')
    if trip.get('recall'):
        _finish(mem, state, True, 'recall_started')      # another flow saw the tent first
        return None
    trip['reads'] += 1
    from docich.hanjuku_speedrun.hanjuku.flows import recall
    from docich.hanjuku_speedrun.hanjuku.os_layer.navigation import nav_step
    from docich.hanjuku_speedrun.hanjuku.os_layer.readers import own_camps
    if own_camps(frame):
        actions = recall.camp_recall_step(screen, mem, frame)
        if recall.recall_state(mem) or actions:
            _finish(mem, state, True, 'recall_started')
            return actions or []
    if trip['reads'] > READ_LIMIT:
        _finish(mem, state, False, 'read_limit')
        return None
    move = nav_step(screen, mem, frame, list(chart.castles(4)[trip['site']]))
    if move in ('arrived', 'infeasible'):
        _finish(mem, state, False, move)
        return None
    # None: the cursor's place is unknown (a battle clears it). Holding the map
    # for it cost g2059 about 70 idle observations 08:51-09:00 while five
    # recruits waited; the ordinary map step finds the place and sends them.
    return move
