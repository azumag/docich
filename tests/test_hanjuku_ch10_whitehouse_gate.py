"""Chapter 10 White House boss access rules.

Owner rule 2026-12-09: the boss castle is entered directly — there is no
south-gate two-hop — but only アルマムーン/トルストリア/ファルゲ may launch
that direct boss sortie. Generals left in the other seven castles gather at
the nearest of those three castles first. The measured White House wall
geometry remains only for ordinary non-boss recalls that cross the ring.
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.os_layer import navigation as nav
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders, replan, routes


BOSS = chart.boss_castle(10)
BOSS_CELL = tuple(chart.castles(10)[BOSS])
ALLOWED = ('アルマムーン', 'トルストリア', 'ファルゲ')
BLOCKED = ('マカリア', 'ピランドリア', 'コッカーニュ', 'カルカル',
           'カロナック', 'ケントルム', 'ジュアム')
NORMAL = sorted(set(chart.CASTLE_NAMES[10])
                - {chart.home_castle(10), BOSS})


@pytest.fixture(autouse=True)
def _no_dynamic_boss_cell():
    chart.DYNAMIC_BOSS_CELLS.pop(10, None)
    yield
    chart.DYNAMIC_BOSS_CELLS.pop(10, None)


def mem(**fields):
    return {'chapter': 10, 'month': '42-6', 'tick': 100,
            'captured': list(NORMAL), 'lost': [], 'orders': {},
            'garrison': {}, 'sorties': {}, 'launched_orders': {},
            '_records': [], 'house_eggs': {}, 'general_location_unknown': [],
            **fields}


class _Frame:
    def digest(self):
        return 'f1'

    def png_bytes(self):
        return b''


def _jump_mem(step, goal=BOSS, **fields):
    return mem(y_jump={'goal': goal, 'mode': 'target', 'step': step,
                       'moves': 0, 'wait': 0, 'tick': 100}, **fields)


def _patch_view(monkeypatch, world_cell):
    ox, oy = nav.Y_JUMP_OFFSET[10]
    monkeypatch.setattr(nav, 'world_cursor',
                        lambda f, ch: (world_cell[0] / 8 + ox,
                                       world_cell[1] / 8 + oy))
    monkeypatch.setattr(nav, 'world_flags', lambda f, ch, c: {})


def boss_order(source='トルストリア', step='10-B1-test'):
    return {'step': step, 'general': chart.HERO, 'source': source,
            'target': BOSS, 'purpose': 'attack', 'cards': [], 'after': None}


def test_10b1_starts_from_an_allowed_castle():
    b1 = next(o for o in chart.all_orders(10) if o['step'] == '10-B1')
    assert b1['source'] == 'トルストリア'
    assert b1['source'] in ALLOWED
    assert replan.CH10_APPROACH['ボス'] == ('トルストリア', 'ファルゲ', 'アルマムーン')


@pytest.mark.parametrize('step', ('10-B1', 'RECALL', 'PURSUIT'))
def test_boss_probe_cell_aims_directly_at_the_boss_cell(step):
    assert nav.boss_probe_cell(mem(), BOSS, step) == BOSS_CELL


def test_boss_probe_cell_keeps_nonboss_cells_unchanged():
    m = mem()
    assert nav.boss_probe_cell(m, 'トルストリア', '10-A1') == chart.castles(10)['トルストリア']


def test_order_jump_freezes_the_boss_cell(monkeypatch):
    m = _jump_mem('10-B1')
    _patch_view(monkeypatch, (392, 656))          # standing at トルストリア
    nav._y_jump_step(m, _Frame())
    assert m['y_jump']['goal_cell'] == list(BOSS_CELL)


@pytest.mark.parametrize('origin', [chart.CH10_BOSS_WAYPOINT, (300, 400), (400, 250)])
def test_recall_boss_jump_does_not_relay_through_the_whitehouse_wall(monkeypatch, origin):
    m = _jump_mem('RECALL')
    _patch_view(monkeypatch, origin)
    nav._y_jump_step(m, _Frame())
    assert m['y_jump']['goal_cell'] == list(BOSS_CELL)


@pytest.mark.parametrize('source', BLOCKED)
def test_blocked_castles_cannot_launch_a_direct_boss_sortie(source):
    m = mem()
    attack = boss_order(source=source)
    assert routes.allowed(m, source, BOSS) is False
    assert routes.order_allowed(m, attack, source) is False
    assert orders._ready(attack, m) is False


@pytest.mark.parametrize('source', ALLOWED)
def test_allowed_castles_may_launch_a_direct_boss_sortie(source):
    m = mem()
    attack = boss_order(source=source)
    assert routes.allowed(m, source, BOSS) is True
    assert routes.order_allowed(m, attack, source) is True


def test_companion_source_never_falls_back_to_the_blocked_seven():
    garrison = {c: ['守り' + c, '予備' + c] for c in BLOCKED}
    garrison.update({c: [] for c in ALLOWED})
    m = mem(garrison=garrison)
    assert orders._boss_companion_source(boss_order(), m) is None

    garrison['ファルゲ'] = ['ゼウス', 'ポセイドン']
    assert orders._boss_companion_source(boss_order(), m) == 'ファルゲ'


def test_boss_waves_use_only_the_allowed_three_sources():
    garrison = {c: ['守り' + c, '予備' + c, '余剰' + c] for c in BLOCKED}
    garrison.update({'アルマムーン': [], 'ファルゲ': [],
                     'トルストリア': ['シフォン', 'エピィ', 'リースリング']})
    cands = list(replan.interim_candidates(mem(garrison=garrison)).values())
    waves = [c for c in cands if c.get('target') == BOSS and c.get('purpose') == 'attack']
    assert waves
    assert {c.get('source') for c in waves} <= set(ALLOWED)
    assert not {c.get('source') for c in waves} & set(BLOCKED)


def test_boss_wave_probes_are_not_minted_from_blocked_castles():
    garrison = {c: ['守り' + c, '予備' + c, '余剰' + c] for c in BLOCKED}
    garrison.update({c: [] for c in ALLOWED})
    cands = list(replan.interim_candidates(mem(garrison=garrison)).values())
    assert not [c for c in cands if c.get('target') == BOSS]


def test_boss_phase_gathers_surplus_generals_to_the_nearest_allowed_castle():
    garrison = {c: [] for c in ALLOWED}
    garrison.update({
        'マカリア': ['マカリア守り', 'マカリア余剰'],
        'カルカル': ['カルカル守り', 'カルカル余剰'],
        'ケントルム': ['ケントルム守り', 'ケントルム余剰'],
    })
    m = mem(garrison=garrison)
    moves = replan._ch10_boss_gather_moves(m, set(chart.castles(10)) - {BOSS},
                                           m['garrison'], set())
    by_source = {o['source']: o for o in moves}
    assert by_source['マカリア']['target'] == 'アルマムーン'
    assert by_source['カルカル']['target'] == 'トルストリア'
    assert by_source['ケントルム']['target'] == 'ファルゲ'
    assert all(o['purpose'] == 'move' and o['boss_gather'] is True for o in moves)

    cands = list(replan.interim_candidates(m).values())
    assert any(o.get('boss_gather') is True and o.get('source') == 'ケントルム'
               and o.get('target') == 'ファルゲ' for o in cands)


def test_boss_phase_moves_the_hero_out_of_a_blocked_castle_without_emptying_it():
    garrison = {c: [] for c in ALLOWED}
    garrison['ケントルム'] = [chart.HERO, 'ケントルム守り']
    m = mem(garrison=garrison)
    moves = replan._ch10_boss_gather_moves(m, set(chart.castles(10)) - {BOSS},
                                           m['garrison'], set())
    hero_moves = [o for o in moves if o.get('general') == chart.HERO]
    assert len(hero_moves) == 1
    assert (hero_moves[0]['source'], hero_moves[0]['target']) == ('ケントルム', 'ファルゲ')

    garrison['ケントルム'] = [chart.HERO]
    assert replan._ch10_boss_gather_moves(m, set(chart.castles(10)) - {BOSS},
                                          garrison, set()) == []


def test_mechanical_boss_plan_queues_the_ch10_gather_moves():
    garrison = {c: [] for c in ALLOWED}
    garrison['ケントルム'] = [chart.HERO, 'ケントルム守り']
    garrison['マカリア'] = ['マカリア守り', 'マカリア余剰']
    m = mem(garrison=garrison)
    assert replan._mechanical_boss_plan(m, 'testrid') is True
    planned = _plan_region(m)['chart_plan']['orders']
    gathers = [o for o in planned if o.get('boss_gather') is True]
    assert (gathers[0]['general'], gathers[0]['source'], gathers[0]['target']) == (
        'マカリア余剰', 'マカリア', 'アルマムーン')
    assert (gathers[1]['general'], gathers[1]['source'], gathers[1]['target']) == (
        chart.HERO, 'ケントルム', 'ファルゲ')
    assert not [o for o in planned if o.get('purpose') == 'move'
                and o.get('boss_gather') is not True]


def test_boss_gather_preserves_the_last_defender():
    garrison = {c: [] for c in ALLOWED}
    garrison['ジュアム'] = ['たった一人']
    m = mem(garrison=garrison)
    assert replan._ch10_boss_gather_moves(m, set(chart.castles(10)) - {BOSS},
                                          garrison, set()) == []


def test_whitehouse_stays_open_after_a_normal_castle_is_recaptured():
    b1 = next(o for o in chart.all_orders(10) if o['step'] == '10-B1')
    m = mem(boss_cell={'chapter': 10, 'cell': [482, 365], 'tick': 100})
    m['captured'].remove('ケントルム')
    m['lost'] = ['ケントルム']
    assert not orders._all_normal_captured(m)
    assert orders._whitehouse_open(m)
    assert orders._boss_path_captured(m)
    assert orders._boss_target_unlocked(b1, m)
    assert orders._ready(b1, m)
    assert post._boss_unlocked(m)


def test_whitehouse_without_a_measured_cell_keeps_the_lock():
    """#4912/#4915: before the castle has spawned, a partial capture locks."""
    b1 = next(o for o in chart.all_orders(10) if o['step'] == '10-B1')
    m = mem(captured=['マカリア', 'コッカーニュ', 'ファルゲ'])
    assert not orders._whitehouse_open(m)
    assert not orders._boss_path_captured(m)
    assert not orders._ready(b1, m)
    assert not post._boss_unlocked(m)
    stale = mem(captured=['マカリア'],
                boss_cell={'chapter': 9, 'cell': [770, 629], 'tick': 100})
    assert not orders._whitehouse_open(stale)
    assert not post._boss_unlocked(stale)
    other = dict(m, chapter=11,
                 boss_cell={'chapter': 11, 'cell': [100, 100], 'tick': 100})
    assert not post._boss_unlocked(other)


def test_ch10_boss_move_may_confirm_a_direct_boss_marker(monkeypatch):
    from docich.hanjuku.flows import map as _map
    monkeypatch.setattr(_map, '_target_roof_under_marker', lambda s, m, f, p: True)
    m = mem()
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(128, 112))
    state = {'boss_move': True, 'goal': BOSS, 'target': [128, 112]}
    actions = recall_flow._boss_move_dest_step(screen, m, _Frame(), state, (128, 112))
    assert actions and actions[0]['buttons'] == ['a']
    assert 'y_jump' not in m


def test_whitehouse_recall_leg_detours_only_nonboss_recalls():
    home = tuple(chart.castles(10)['アルマムーン'])
    nw, ne, sw, se = (chart.CH10_WALL_NW, chart.CH10_WALL_NE,
                      chart.CH10_WALL_SW, chart.CH10_WALL_SE)
    assert chart.ch10_whitehouse_recall_leg((520, 280), home) == ne
    assert chart.ch10_whitehouse_recall_leg((590, 294), home) == se
    assert chart.ch10_whitehouse_recall_leg(se, home) is None
    assert chart.ch10_whitehouse_recall_leg((440, 270), home) == nw
    assert chart.ch10_whitehouse_recall_leg((392, 294), home) == sw
    assert chart.ch10_whitehouse_recall_leg(sw, home) is None
    assert chart.ch10_whitehouse_recall_leg((492, 520), home) is None
    assert chart.ch10_whitehouse_recall_leg(chart.CH10_BOSS_WAYPOINT, home) is None


def test_recall_jump_for_north_camp_detours_via_whitehouse_corners(monkeypatch):
    home_name = chart.home_castle(10)
    m = _jump_mem('RECALL', goal=home_name)
    _patch_view(monkeypatch, (520, 280))
    nav._y_jump_step(m, _Frame())
    assert m['y_jump']['goal_cell'] == list(chart.CH10_WALL_NE)

    m2 = _jump_mem('RECALL', goal=home_name)
    _patch_view(monkeypatch, (492, 520))
    nav._y_jump_step(m2, _Frame())
    assert m2['y_jump']['goal_cell'] == list(chart.castles(10)[home_name])
