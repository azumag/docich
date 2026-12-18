"""第11・12話の主人公本城防衛とハブ移動シーケンスの正本ヘルパー。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import routes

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
