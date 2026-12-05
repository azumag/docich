"""A stale-roster attack re-judges the pair wait on the fresh list (#4498).

g1270 ch9 corridor: ``front_roster_stale`` fired 290 times. The bypass
exists to *read* the front's resident list again, yet the cursor pick sent
the lone resident anyway — the front emptied and the supply moves
serialised behind dead sorties (``order_start`` gaps of 150/178/261
observations). A ``front_roster_recheck`` order that still finds fewer than
``_keep + 2`` residents closes without sending; the bounds the planner
already owns (nearly dead defender, expired wait) still march.
"""
from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy

from test_hanjuku_off_chart import _move_list
from test_hanjuku_general_list_scan import RosterWalk
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import corridor

ROAD = chart.corridor(9)
A, B, C, D = ROAD[0], ROAD[1], ROAD[2], ROAD[3]


def _memory(residents=('ローズマリー', 'ベーグル'), tick=5000):
    """A repelled front C whose last roster read is stale.

    The corridor mints the attack with ``front_roster_recheck`` so the sortie
    re-judges the pair wait on the live list instead of always sending.
    """
    mem = {'chapter': 9, 'tick': tick, 'month': '36-6',
           'captured': [B, C], 'lost': [], 'orders': {}, 'picked': [],
           'world': {'garrison': {A: ['リーキ'], B: ['ベーグル'], C: list(residents)},
                     'garrison_tick': {C: tick - corridor.FRONT_ROSTER_STALE_TICKS - 1},
                     'sorties': {}, 'launched_orders': {}},
           'sortie_history': [{'target': D, 'outcome': 'lost', 'enemy_hp': 39,
                               'tick': tick - 100}],
           '_records': []}
    with chart.map_context(mem):
        order = next(o for o in corridor.orders(mem)
                     if o.get('purpose') == 'attack' and o.get('front_roster_recheck'))
    _plan_region(mem)['active'] = order['step']
    return mem


def _step(mem, names):
    with chart.map_context(mem):
        return policy.deploy_step(_move_list(names), mem)


def decided(mem, name):
    return [r for r in mem['_records'] if r.get('decision') == name]


def test_a_thin_front_closes_the_sortie_and_waits_for_the_pair():
    mem = _memory()
    step = _plan_region(mem)['active']
    actions = _step(mem, ['ローズマリー', 'ベーグル'])
    assert actions == [policy.pad('b'), policy.pad('b')]
    assert decided(mem, 'front_mass_confirmed')
    assert _plan_region(mem)['orders'][step] == 'done'
    # the fresh read is recorded, so the next plan holds the attack and
    # runs the refill moves instead of feeding the defender again
    assert _world(mem)['garrison'][C] == ['ローズマリー', 'ベーグル']
    with chart.map_context(mem):
        assert not [o for o in corridor.orders(mem)
                    if o.get('purpose') == 'attack' and o.get('source') == C]
    assert decided(mem, 'front_wait_mass')


def test_a_pair_ready_front_still_sends():
    mem = _memory()
    assert _step(mem, ['ローズマリー', 'ベーグル', 'キャロット']) == [policy.pad('a')]


def test_an_expired_pair_wait_still_sends():
    """The recheck keeps the bound the planner owns."""
    mem = _memory()
    mem['front_mass_hold'] = {C: mem['tick'] - corridor.FRONT_MASS_WAIT - 1}
    mem['front_mass_count'] = {C: 2}
    assert _step(mem, ['ローズマリー', 'ベーグル']) == [policy.pad('a')]
    assert decided(mem, 'front_mass_timeout')


def test_a_nearly_dead_defender_is_still_finished():
    mem = _memory()
    mem['castle_defenders'] = {D: {'hp': 5, 'general': 'マサラ'}}
    assert _step(mem, ['ローズマリー', 'ベーグル']) == [policy.pad('a')]


def test_the_recheck_walk_does_not_stop_at_the_planned_general():
    """The named row is visible on page one, but the hidden rows decide the pair."""
    mem = _memory()
    mem['defense_seen'] = {C: mem['tick'] - 10}       # need four non-hero residents
    roster = [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット', 'ゼウス', 'ミュスカデ']
    rw = RosterWalk(roster)
    for _ in range(40):
        mem['tick'] += 1
        with chart.map_context(mem):
            actions = policy.deploy_step(rw.screen(), mem)
        downs = sum(1 for a in actions
                    if isinstance(a, dict) and a.get('buttons') == ['down'])
        rw.press(downs)
        if (mem.get('general_list_scan') or {}).get('end'):
            break
    scan = mem.get('general_list_scan') or {}
    assert scan.get('end') in ('wrapped', 'stalled')
    assert scan.get('end') != 'named'
    assert scan.get('names') == roster


def test_a_full_page_is_walked_before_the_pair_wait_is_judged():
    """The first page alone cannot prove a hero-plus-three front is thin."""
    mem = _memory()
    mem['defense_seen'] = {C: mem['tick'] - 10}       # need four non-hero residents
    actions = _step(mem, [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット'])
    pads = [a for a in actions if isinstance(a, dict) and a.get('type') == 'pad']
    assert pads and all(p['buttons'] == ['down'] for p in pads)
    assert not any(p['buttons'] in (['a'], ['b']) for p in pads)
    assert (mem.get('general_list_scan') or {}).get('end') is None
    assert not decided(mem, 'front_mass_confirmed')


def test_the_recheck_counts_attackers_not_the_hero_row():
    """A walked roster of hero+3 is thin when the front must keep two home."""
    mem = _memory()
    mem['defense_seen'] = {C: mem['tick'] - 10}       # need four non-hero residents
    step = _plan_region(mem)['active']
    roster = [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット']
    mem['general_list_scan'] = {'step': step, 'castle': C, 'end': 'wrapped',
                                'names': list(roster), 'tick': mem['tick']}
    actions = _step(mem, roster)
    assert actions == [policy.pad('b'), policy.pad('b')]
    assert decided(mem, 'front_mass_confirmed')
    assert _plan_region(mem)['orders'][step] == 'done'


def test_a_walked_hidden_fourth_attacker_still_sends():
    """Rows below the first page can make the pair possible."""
    mem = _memory()
    mem['defense_seen'] = {C: mem['tick'] - 10}       # need four non-hero residents
    step = _plan_region(mem)['active']
    roster = [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット', 'ゼウス']
    mem['general_list_scan'] = {'step': step, 'castle': C, 'end': 'wrapped',
                                'names': list(roster), 'tick': mem['tick']}
    actions = _step(mem, roster[:4])
    assert actions != [policy.pad('b'), policy.pad('b')]
    assert not decided(mem, 'front_mass_confirmed')
    assert _plan_region(mem)['orders'].get(step) != 'done'


def test_a_started_walk_finishes_and_restores_the_prescan_cursor():
    """A non-wrapping list must not confirm the deep row the scan stopped on."""
    mem = _memory()
    mem['defense_seen'] = {C: mem['tick'] - 10}       # need four non-hero residents
    roster = [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット', 'ゼウス', 'ミュスカデ']
    rw = RosterWalk(roster, wrap=False)
    selected = None
    saw_restore = False
    for _ in range(60):
        before = rw.names[rw.i]
        mem['tick'] += 1
        with chart.map_context(mem):
            actions = policy.deploy_step(rw.screen(), mem)
        buttons = [a.get('buttons', [None])[0] for a in actions
                   if isinstance(a, dict) and a.get('type') == 'pad']
        saw_restore = saw_restore or 'up' in buttons
        downs = buttons.count('down')
        ups = buttons.count('up')
        rw.press(downs - ups)
        if 'a' in buttons:
            selected = before
            break
    scan = mem.get('general_list_scan') or {}
    assert scan.get('end') == 'stalled'
    assert scan.get('names') == roster
    assert _world(mem)['garrison'][C] == roster
    assert saw_restore
    assert selected == 'ローズマリー'


def test_an_expired_wait_survives_cursor_restore_until_selection():
    """The timeout permit is pinned across the frames spent returning the cursor."""
    mem = _memory()
    mem['defense_seen'] = {C: mem['tick'] - 10}       # need four non-hero residents
    step = _plan_region(mem)['active']
    roster = [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット']
    mem['front_mass_hold'] = {C: mem['tick'] - corridor.FRONT_MASS_WAIT}
    mem['front_mass_count'] = {C: 3}
    rw = RosterWalk(roster, wrap=False)
    selected = None
    for _ in range(60):
        before = rw.names[rw.i]
        mem['tick'] += 1
        with chart.map_context(mem):
            actions = policy.deploy_step(rw.screen(), mem)
        buttons = [a.get('buttons', [None])[0] for a in actions
                   if isinstance(a, dict) and a.get('type') == 'pad']
        rw.press(buttons.count('down') - buttons.count('up'))
        if 'a' in buttons:
            selected = before
            break
    assert (mem.get('general_list_scan') or {}).get('end') == 'stalled'
    assert (mem.get('front_mass_release') or {}).get(C, {}).get('step') == step
    assert not decided(mem, 'front_mass_confirmed')
    assert selected == 'ローズマリー'
