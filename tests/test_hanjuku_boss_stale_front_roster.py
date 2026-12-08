"""A long-stale front roster is reread before the boss waves give up.

g1546 chapter 9 18-x (2026-12-09): with the whole road taken, boss waves
leave only from イデ！, whose recorded list was ['どうし'] from about 14000
ticks earlier while the generals had walked there. No probe fired for a
known-but-stale list, so no boss wave was ever minted.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan

CH9 = list(chart.corridor(9))
FRONT = CH9[-1]


def _mem(front_read_tick, tick=40000):
    garrison = {c: [] for c in CH9}
    garrison[FRONT] = ['どうし']
    garrison['サヌト'] = ['ギー', 'シャルドネ']
    ticks = {c: tick - 50 for c in CH9}
    ticks[FRONT] = front_read_tick
    return {
        'chapter': 9,
        'tick': tick,
        'captured': list(CH9),
        'lost': [],
        'world': {'garrison': garrison, 'garrison_tick': ticks, 'sorties': {}},
        'plan': {'orders': {}},
        'arrival_probe_tick': {},
    }


def _boss_orders(mem):
    cands = replan.interim_candidates(mem, allow_sole=False)
    return [o for o in cands.values() if chart.is_boss_castle(o.get('target'))]


def test_stale_front_roster_is_reread_for_the_boss_wave():
    chart.set_boss_cell(9, (914, 437))
    try:
        boss = _boss_orders(_mem(front_read_tick=25938))
        assert boss, 'expected a roster probe of the stale front castle'
        assert boss[0]['source'] == FRONT
        assert boss[0]['general'] == replan.MOVE_ANY_GENERAL
        assert boss[0].get('source_probe') is True
        # Read-only: the deploy flow reads the list and backs out, so a general
        # the planner has not yet filtered (eggless, low HP) is never sent.
        assert boss[0].get('roster_probe') is True
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_recently_read_front_roster_is_not_reread():
    chart.set_boss_cell(9, (914, 437))
    try:
        boss = _boss_orders(_mem(front_read_tick=40000 - 10))
        assert not [o for o in boss if o.get('source') == FRONT]
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_probe_cooldown_holds_the_reread():
    chart.set_boss_cell(9, (914, 437))
    try:
        mem = _mem(front_read_tick=25938)
        mem['arrival_probe_tick'] = {FRONT: 40000 - 20}
        boss = _boss_orders(mem)
        assert not [o for o in boss if o.get('source') == FRONT]
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_recent_partial_read_holds_the_reread():
    chart.set_boss_cell(9, (914, 437))
    try:
        mem = _mem(front_read_tick=25938)
        mem['world']['garrison_partial_tick'] = {FRONT: 40000 - 30}
        boss = _boss_orders(mem)
        assert not [o for o in boss if o.get('source') == FRONT]
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_only_one_reread_probe_per_plan():
    chart.set_boss_cell(9, (914, 437))
    try:
        boss = _boss_orders(_mem(front_read_tick=25938))
        assert len([o for o in boss if o.get('general') == replan.MOVE_ANY_GENERAL]) == 1
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def _follow(order):
    from docich.hanjuku.strategy import orders
    mem = _mem(front_read_tick=25938, tick=41000)
    orders._follow_general(mem, order, mem['world']['garrison'], orders._owned(mem))
    return orders._source(order, mem)


def test_read_only_reread_is_not_redirected_to_a_companion_castle():
    # g1546 ch9 18-9: the stale イデ！ reread was redirected to サヌト (two
    # recorded generals), read サヌト's list, and イデ！ stayed unread.
    chart.set_boss_cell(9, (914, 437))
    try:
        order = {'step': 'A:x:M1', 'general': replan.MOVE_ANY_GENERAL, 'source': FRONT,
                 'target': 'ボス', 'purpose': 'attack', 'cards': [], 'after': None,
                 'source_probe': True, 'roster_probe': True}
        assert _follow(order) == FRONT
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_a_corridor_end_boss_order_is_never_re_pointed_to_a_companion():
    # Owner 2026-11-15: with the whole road taken only the last corridor
    # castle reaches the boss. g1546 ch9 19-3: an unread-イデ！ sending probe was
    # re-pointed to オオキク (companion) and イデ！ was never opened.
    from docich.hanjuku.strategy import orders
    chart.set_boss_cell(9, (914, 437))
    try:
        mem = _mem(front_read_tick=25938, tick=41000)
        mem['plan']['source_override'] = {'A:x:M1': 'サヌト'}
        order = {'step': 'A:x:M1', 'general': replan.MOVE_ANY_GENERAL, 'source': FRONT,
                 'target': 'ボス', 'purpose': 'attack', 'cards': [], 'after': None,
                 'source_probe': True}
        orders._follow_general(mem, order, mem['world']['garrison'], orders._owned(mem))
        assert orders._source(order, mem) == FRONT
        assert 'A:x:M1' not in mem['plan']['source_override']
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_a_leftover_companion_override_is_dropped_for_the_reread():
    # The hot-loaded production state already carried v1826's サヌト override.
    from docich.hanjuku.strategy import orders
    chart.set_boss_cell(9, (914, 437))
    try:
        mem = _mem(front_read_tick=25938, tick=41000)
        mem['plan']['source_override'] = {'A:x:M1': 'サヌト'}
        order = {'step': 'A:x:M1', 'general': replan.MOVE_ANY_GENERAL, 'source': FRONT,
                 'target': 'ボス', 'purpose': 'attack', 'cards': [], 'after': None,
                 'source_probe': True, 'roster_probe': True}
        orders._follow_general(mem, order, mem['world']['garrison'], orders._owned(mem))
        assert orders._source(order, mem) == FRONT
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_blocked_source_redirect_skips_read_only_probes(monkeypatch):
    """A read-only probe never marches, so a castle on its way never re-points it."""
    from docich.hanjuku.strategy import orders
    from docich.hanjuku.state.regions import plan as plan_region
    calls = []
    monkeypatch.setattr(chart, 'march_blocker', lambda *a, **k: calls.append(a) or 'X')
    for read_only in (True, False):
        mem = {'chapter': 6, 'tick': 1000, 'captured': [], 'lost': [],
               'world': {'garrison': {}, 'sorties': {}}, 'plan': {'orders': {}}}
        order = {'step': 'A:y:M1', 'general': replan.MOVE_ANY_GENERAL, 'source': 'S',
                 'target': 'T', 'purpose': 'attack', 'source_probe': True,
                 **({'roster_probe': True} if read_only else {})}
        monkeypatch.setattr(orders, '_orders', lambda m, o=order: [o])
        plan_region(mem)['orders'] = {'A:y:M1': 'pending'}
        calls.clear()
        orders._redirect_blocked_sources(mem)
        assert bool(calls) is (not read_only)
        overrides = plan_region(mem).get('source_override') or {}
        assert ('A:y:M1' in overrides) is (not read_only)
