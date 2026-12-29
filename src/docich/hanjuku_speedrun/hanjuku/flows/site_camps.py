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
from docich.hanjuku_speedrun.hanjuku.os_layer.world import SEASON_CAMP_MIN
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan_region
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

KEY = 'site_camp_visit'
READ_LIMIT = 80          # field observations one trip may take
RETRY_TICKS = 200        # after a trip that recalled nobody

_BUSY = ('battle', 'castle_jump', 'general_jump', 'y_jump', 'expect_menu', 'picked',
         'world_map_pending', 'egg_battle')
_BUSY_FLOWS = ('house', 'month_sub', 'post_month_status', 'sortie_attempt',
               'boss_pursuit')


def _free(mem):
    from docich.hanjuku_speedrun.hanjuku.flows import recall
    from docich.hanjuku_speedrun.hanjuku.strategy.orders import order_dispatch_starved
    return not (any(mem.get(key) for key in _BUSY)
                or recall.recall_state(mem)
                or any(_flow(mem).get(key) for key in _BUSY_FLOWS)
                or _plan_region(mem).get('attack')
                or recall._dispatch_owner_foreign(mem)
                or recall._month_end_soon(mem)
                or order_dispatch_starved(mem))


def _due_site(mem, done):
    """A finished king's site whose newest whole-map reading shows our tent."""
    tick = int(mem.get('tick') or 0)
    for site, row in sorted((mem.get('season_sites') or {}).items()):
        if (not isinstance(row, dict) or row.get('state') != 'closed'
                or row.get('chapter') != mem.get('chapter')
                or (row.get('camp') or 0) < SEASON_CAMP_MIN
                or site not in chart.castles(4)):
            continue
        last = done.get(site)
        if (last is None or last['recalled']
                or (tick - last['tick'] >= RETRY_TICKS
                    and int(row.get('last_read_tick') or 0) > last['tick'])):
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
    if trip is None:
        site = _due_site(mem, state['done'])
        if site is None:
            return None
        trip = state['trip'] = {'site': site, 'reads': 0}
        _record(mem, 'site_camp_visit', castle=site,
                observed_metric={'camp': mem['season_sites'][site].get('camp'),
                                 'cursor': mem.get('cursor')},
                reason='四季王の城のそばに自軍の野営が残っているため、カーソルを寄せて城へ帰す')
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
    return move or []
