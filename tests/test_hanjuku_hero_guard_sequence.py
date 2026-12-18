"""第11・12話の主人公本城防衛とハブ移動シーケンスの正本ヘルパー。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import orders, replan, routes

HERO = chart.HERO
HOME = chart.home_castle(11)
HUB = chart.hero_hub(11)


def mem11(home_names, hub_names, *, captured=None):
    mem = {'chapter': 11, 'month': '62-9', 'tick': 1000, '_records': [],
           'captured': list(captured if captured is not None else [HOME, HUB]),
           'lost': [], 'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {HOME: list(home_names), HUB: list(hub_names)}
    return mem


def escort_row(general, step):
    return {'general': general, 'source': HOME, 'target': HUB, 'purpose': 'move',
            'hero_escort_move': True, 'step': step, 'cards': [], 'after': None}


def test_dynamic_source_keep_follows_the_confirmed_hero_location():
    mem = mem11([HERO, 'g1'], ['h1'])
    assert routes.hero_confirmed_castle(mem) == HOME
    assert routes.hero_station(mem) == HOME
    assert routes.source_keep(mem, HOME) == 3
    assert routes.source_keep(mem, HUB) == 1

    mem = mem11(['g1'], [HERO, 'h1'])
    assert routes.hero_confirmed_castle(mem) == HUB
    assert routes.source_keep(mem, HOME) == 1
    assert routes.source_keep(mem, HUB) == 3

    mem = mem11(['g1'], ['h1'])
    assert routes.hero_confirmed_castle(mem) is None
    assert routes.hero_station(mem) == HOME      # 互換 fallback だけは本城
    assert routes.source_keep(mem, HOME) == 3    # 不明は安全側


def test_hero_home_guard_wait_is_narrow():
    assert routes.hero_home_guard_wait(mem11([HERO, 'g1'], ['h1'])) is True
    assert routes.hero_home_guard_wait(mem11([HERO, 'g1', 'g2', 'g3'], ['h1'])) is False
    assert routes.hero_home_guard_wait(mem11(['g1'], [HERO, 'h1'])) is False
    mem = mem11(['g1'], ['h1'])
    assert routes.hero_confirmed_castle(mem) is None
    assert routes.hero_home_guard_wait(mem) is False
    mem['chapter'] = 10
    assert routes.hero_home_guard_wait(mem) is False


def test_sequence_bookkeeping_tracks_confirmed_pending_and_failed_escorts():
    mem = mem11([HERO, 'stay'], ['h1'])
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'launched', 'E2': 'pending'}
    state = routes.hero_hub_sequence(mem)
    assert state['active'] is True
    assert state['confirmed'] == ['g1']
    assert state['pending'] == ['g2']
    assert state['confirmed_count'] == 1
    assert state['in_progress'] is True
    assert routes.source_keep(mem, HUB) == 3

    _plan_region(mem)['orders']['E2'] = 'failed'
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1']
    assert state['pending'] == []
    assert state['failed'] == ['g2']


def test_sequence_bookkeeping_is_invalidated_when_the_hero_reaches_the_hub():
    mem = mem11([HERO, 'stay'], ['h1'])
    _plan_region(mem)['chart_plan'] = {'orders': [escort_row('g1', 'E1')]}
    _plan_region(mem)['orders'] = {'E1': 'launched'}
    assert routes.hero_hub_sequence(mem)['active'] is True

    _world(mem)['garrison'][HOME] = ['stay']
    _world(mem)['garrison'][HUB] = [HERO, 'h1']
    _world(mem)['garrison_tick'] = {HOME: 999, HUB: 1001}
    state = routes.hero_hub_sequence(mem)
    assert state['active'] is False
    assert 'hero_hub_sequence' not in mem


def test_arrived_escorts_win_over_move_completion_failures_and_release_the_hero():
    mem = mem11([HERO, 'stay'], ['h1', 'g1'])
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'failed', 'E2': 'failed'}
    _world(mem)['sorties'] = {
        'E2': {'general': 'g2', 'source': HOME, 'target': HUB, 'purpose': 'move',
               'status': 'arrived', 'tick': 990},
    }
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1', 'g2']
    assert state['failed'] == []
    assert state['confirmed_count'] == 2

    hero = {'general': HERO, 'source': HOME, 'target': HUB, 'purpose': 'move',
            'hero_hub_move': True, 'step': 'H1', 'cards': [], 'after': None}
    assert orders._hero_hub_sequence_gate(hero, mem) is False


def test_unconfirmed_escort_launches_stay_pending_and_hold_the_hero():
    mem = mem11([HERO, 'g1', 'g2', 'stay'], ['h1'])
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'launched_unconfirmed',
                                   'E2': 'launched_unconfirmed'}
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == []
    assert state['pending'] == ['g1', 'g2']
    assert state['unconfirmed'] == ['g1', 'g2']

    hero = {'general': HERO, 'source': HOME, 'target': HUB, 'purpose': 'move',
            'hero_hub_move': True, 'step': 'H1', 'cards': [], 'after': None}
    assert orders._hero_hub_sequence_gate(hero, mem) is True


def test_failed_escort_is_reusable_after_the_month_changes():
    garrison = {HOME: [HERO, 'g1', 'g2', 'stay'], HUB: ['h1']}
    mem = mem11(garrison[HOME], garrison[HUB])
    mem['egg_types'] = {'g2': 'まねっこ'}
    mem['egg_uses'] = {'g2': 4}
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'launched', 'E2': 'failed'}
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1']
    assert state['failed'] == ['g2']
    assert state['failed_blocked'] == []       # 当月1回目は再試行できる
    need, pool = replan._sequence_escort_supply(
        mem, [HERO, 'g1', 'g2', 'stay'], state)
    assert 'g2' in pool

    _plan_region(mem)['orders']['E2'] = 'pending'
    assert routes.hero_hub_sequence(mem)['pending'] == ['g2']
    _plan_region(mem)['orders']['E2'] = 'failed'
    state = routes.hero_hub_sequence(mem)
    assert state['failed'] == ['g2']
    assert state['failed_blocked'] == ['g2']   # 当月2回目以降は再利用しない
    need, pool = replan._sequence_escort_supply(
        mem, [HERO, 'g1', 'g2', 'stay'], state)
    assert 'g2' not in pool

    mem['month'] = '62-10'
    state = routes.hero_hub_sequence(mem)
    assert state['failed'] == []
    need, pool = replan._sequence_escort_supply(
        mem, [HERO, 'g1', 'g2', 'stay'], state)
    assert need == 1
    assert 'g2' in pool

    hero = {'general': HERO, 'source': HOME, 'target': HUB, 'cards': [],
            'after': None, 'purpose': 'move', 'hero_hub_move': True, 'note': 'x'}
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB}, garrison, set(), hero, [])
    assert any(o.get('hero_escort_move') is True and o.get('general') == 'g2'
               for o in result)


def test_ch11_partial_rosters_match_planning_and_drive_sequence_evidence():
    mem = mem11([HERO, 'stay'], ['h1'])
    world = _world(mem)
    world['garrison_tick'] = {HOME: 900, HUB: 900}
    world['garrison_partial'] = {HOME: [HERO, 'stay'], HUB: ['h1', 'g1']}
    world['garrison_partial_tick'] = {HOME: 950, HUB: 950}
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'failed', 'E2': 'launched'}

    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1', 'g2']
    assert (replan._sender_residents(mem, world['garrison'], HOME)
            == routes.sender_roster(mem, HOME, world['garrison']))

    mem['tick'] = 1002
    world['garrison_partial'][HOME] = [HERO, 'stay', 'g2']
    world['garrison_partial_tick'][HOME] = 1001
    _plan_region(mem)['orders']['E2'] = 'failed'
    home_roster = routes.sender_roster(mem, HOME, world['garrison'])
    assert set(home_roster) == {HERO, 'stay', 'g2'}
    assert replan._sender_residents(mem, world['garrison'], HOME) == home_roster

    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1']
    assert state['failed'] == ['g2']

    hero = {'general': HERO, 'source': HOME, 'target': HUB, 'purpose': 'move',
            'hero_hub_move': True, 'step': 'H1', 'cards': [], 'after': None}
    assert orders._hero_hub_sequence_gate(hero, mem) is True


def test_partial_home_read_without_escort_does_not_mark_confirmed_escort_returned():
    mem = mem11([HERO, 'g1', 'g2', 'stay'], ['h1'])
    world = _world(mem)
    world['garrison_tick'] = {HOME: 900, HUB: 900}
    world['garrison_partial'] = {HUB: ['h1', 'g1', 'g2']}
    world['garrison_partial_tick'] = {HUB: 950}
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'launched', 'E2': 'launched'}

    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1', 'g2']
    assert state['failed'] == []

    # 本城の新しい1ページ読みに g1/g2 が載っていなくても、古い完全読みの g1/g2 へ
    # 新しい部分読み tick を誤適用して帰還（failed）扱いにしてはいけない。
    mem['tick'] = 1002
    world['garrison_partial'][HOME] = [HERO, 'stay']
    world['garrison_partial_tick'][HOME] = 1001
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1', 'g2']
    assert state['failed'] == []

    hero = {'general': HERO, 'source': HOME, 'target': HUB, 'purpose': 'move',
            'hero_hub_move': True, 'step': 'H1', 'cards': [], 'after': None}
    assert orders._hero_hub_sequence_gate(hero, mem) is False


def test_returned_escort_retry_restarts_the_confirmation_clock():
    mem = mem11([HERO, 'stay'], ['h1'])
    rows = [escort_row('g1', 'E1')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'launched'}
    assert routes.hero_hub_sequence(mem)['confirmed'] == ['g1']

    world = _world(mem)
    world['garrison'][HOME] = [HERO, 'stay', 'g1']
    world['garrison_tick'] = {HOME: 1001, HUB: 900}
    mem['tick'] = 1010
    state = routes.hero_hub_sequence(mem)
    assert state['failed'] == ['g1']

    world['garrison'][HOME] = [HERO, 'stay']
    _plan_region(mem)['orders']['E1'] = 'launched'
    mem['tick'] = 1020
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1']
    assert state['failed'] == []


def test_confirmed_escorts_still_on_an_unread_home_roster_do_not_release_the_hero():
    mem = mem11([HERO, 'g1', 'g2'], ['h1'])
    rows = [escort_row('g1', 'E1'), escort_row('g2', 'E2')]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'launched', 'E2': 'launched'}
    state = routes.hero_hub_sequence(mem)
    assert state['confirmed'] == ['g1', 'g2']

    hero = {'general': HERO, 'source': HOME, 'target': HUB, 'purpose': 'move',
            'hero_hub_move': True, 'step': 'H1', 'cards': [], 'after': None}
    assert orders._hero_hub_sequence_gate(hero, mem) is True
