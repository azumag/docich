"""Chapter 10 White House boss access rules.

Owner rule 2026-12-09: the boss castle is entered directly — there is no
south-gate two-hop. Owner report 2026-12-10: only アルマムーン/トルストリア
may launch that direct boss sortie (ファルゲ cannot). Owner 2026-12-14:
トルストリア is excluded as well, so only アルマムーン may launch it.
Generals left in the other nine castles walk there one gather leg at a
time through owned castles (トルストリア via ピランドリア to
アルマムーン). The measured White House wall geometry remains only for
ordinary non-boss recalls that cross the ring.

v1946 relay: castle sorties keep the direct boss cell, but a camp marching
on the boss from inside the ring (a monthly ``boss_move`` whose roster
marker binds to no castle) walks around the wall one leg at a time.
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.os_layer import navigation as nav
from docich.hanjuku.os_layer import world as world_layer
from docich.hanjuku.os_layer.screen import Frame, Screen
from docich.hanjuku.state.regions import flow as _flow_region
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders, replan, routes


BOSS = chart.boss_castle(10)
BOSS_CELL = tuple(chart.castles(10)[BOSS])
ALLOWED = ('アルマムーン',)
BLOCKED = ('マカリア', 'ピランドリア', 'コッカーニュ', 'カルカル',
           'カロナック', 'ケントルム', 'ジュアム', 'ファルゲ', 'トルストリア')
NORMAL = sorted(set(chart.CASTLE_NAMES[10])
                - {chart.home_castle(10), BOSS})
OWNED = set(chart.castles(10)) - {BOSS}
# donor -> next hop while every normal castle is ours.
NEXT_HOP = {
    'ジュアム': 'ケントルム',
    'ケントルム': 'ファルゲ',
    'コッカーニュ': 'マカリア',
    'カロナック': 'トルストリア',
    'カルカル': 'トルストリア',
    'ピランドリア': 'アルマムーン',
    'マカリア': 'アルマムーン',
    'ファルゲ': 'アルマムーン',
    'トルストリア': 'ピランドリア',
}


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


def boss_order(source='アルマムーン', step='10-B1-test'):
    return {'step': step, 'general': chart.HERO, 'source': source,
            'target': BOSS, 'purpose': 'attack', 'cards': [], 'after': None}


def test_10b1_starts_from_an_allowed_castle():
    b1 = next(o for o in chart.all_orders(10) if o['step'] == '10-B1')
    assert b1['source'] == 'アルマムーン'
    assert b1['source'] in ALLOWED
    assert replan.CH10_APPROACH['ボス'] == ('アルマムーン',)
    assert routes.CHAPTER10_BOSS_SOURCES == ALLOWED
    assert routes.CHAPTER10_BOSS_BLOCKED_SOURCES == frozenset(BLOCKED)
    assert 'トルストリア' in routes.CHAPTER10_BOSS_BLOCKED_SOURCES


@pytest.mark.parametrize('step', ('10-B1', 'RECALL', 'PURSUIT'))
def test_boss_probe_cell_aims_directly_at_the_boss_cell(step):
    assert nav.boss_probe_cell(mem(), BOSS, step) == BOSS_CELL


@pytest.mark.parametrize('source', ('ファルゲ', 'トルストリア'))
def test_juam_rejects_wall_crossing_attack_and_transfer_sources(source):
    """Owner 2026-12-20: ファルゲ/トルストリア→ジュアム is blocked by terrain."""
    m = mem(captured=[source])
    assert routes.legs_constrained(10) is True  # orders._ready consults order_allowed
    assert not routes.allowed(m, source, 'ジュアム')
    assert not routes.transfer_allowed(m, source, 'ジュアム')
    assert not routes.order_allowed(
        m, {'target': 'ジュアム', 'purpose': 'attack'}, source)
    assert not routes.order_allowed(
        m, {'target': 'ジュアム', 'purpose': 'move'}, source)


@pytest.mark.parametrize('source', ('ケントルム', 'カロナック'))
def test_juam_accepts_only_the_measured_direct_approaches(source):
    m = mem(captured=[source])
    assert routes.allowed(m, source, 'ジュアム') is True
    assert routes.transfer_allowed(m, source, 'ジュアム') is True
    assert routes.order_allowed(
        m, {'target': 'ジュアム', 'purpose': 'attack'}, source) is True


@pytest.mark.parametrize('target,valid,invalid', [
    ('ケントルム', 'ファルゲ', 'カロナック'),
    ('ケントルム', 'コッカーニュ', 'アルマムーン'),
    ('カロナック', 'カルカル', 'ケントルム'),
    ('カロナック', 'トルストリア', 'ファルゲ'),
])
def test_chapter10_measured_attack_approaches_apply_at_the_central_gate(target, valid, invalid):
    m = mem(captured=[valid, invalid])
    assert routes.allowed(m, valid, target) is True
    assert not routes.allowed(m, invalid, target)
    assert not routes.order_allowed(
        m, {'target': target, 'purpose': 'attack'}, invalid)


def test_the_juam_wall_gate_is_symmetric_but_keeps_the_valid_transfer_leg():
    m = mem()
    assert not routes.allowed(m, 'ジュアム', 'ファルゲ')
    assert not routes.transfer_allowed(m, 'ジュアム', 'トルストリア')
    # ケントルム攻撃の出撃元表は従来どおり方向付きだが、所有城への集結移動
    # としての ジュアム→ケントルム/カロナック は従来どおり有効である。
    assert not routes.allowed(m, 'ジュアム', 'ケントルム')
    assert routes.transfer_allowed(m, 'ジュアム', 'ケントルム') is True
    assert routes.transfer_allowed(m, 'ジュアム', 'カロナック') is True
    gather = {'target': 'ケントルム', 'purpose': 'move', 'boss_gather': True}
    assert routes.order_allowed(mem(captured=['ジュアム']), gather, 'ジュアム') is True


@pytest.mark.parametrize('source,relay,owned', [
    ('ファルゲ', 'ケントルム', {'ファルゲ', 'ケントルム', 'ジュアム'}),
    ('トルストリア', 'カロナック', {'トルストリア', 'カロナック', 'ジュアム'}),
])
def test_wall_blocked_juam_transfer_relays_through_the_measured_approach(source, relay, owned):
    assert routes.transfer_hop(mem(), source, 'ジュアム', owned) == relay


def test_boss_probe_cell_keeps_nonboss_cells_unchanged():
    m = mem()
    assert nav.boss_probe_cell(m, 'トルストリア', '10-A1') == chart.castles(10)['トルストリア']


@pytest.mark.parametrize('step', ('10-B1', 'PURSUIT'))
@pytest.mark.parametrize('origin', [(392, 656), (300, 400), (400, 250),
                                    (536, 384), (472, 424)])
def test_order_jump_freezes_the_boss_cell(monkeypatch, step, origin):
    # A castle sortie (10-B1, boss wave, PURSUIT) keeps the direct boss
    # cell from any standing cell: the v1946 relay only applies to a camp
    # boss_move (RECALL), never to a sortie out of a castle.
    m = _jump_mem(step)
    _patch_view(monkeypatch, origin)
    nav._y_jump_step(m, _Frame())
    assert m['y_jump']['goal_cell'] == list(BOSS_CELL)
    assert not m['y_jump'].get('ch10_leg')


@pytest.mark.parametrize('origin, expected', [
    (chart.CH10_BOSS_WAYPOINT, BOSS_CELL),
    ((496, 440), BOSS_CELL),
    ((472, 424), chart.CH10_BOSS_WAYPOINT),
    ((300, 400), chart.CH10_WALL_SW),
    ((400, 250), chart.CH10_WALL_NW),
    ((536, 384), (536, 452)),
    ((584, 440), chart.CH10_WALL_SE),
])
def test_recall_boss_jump_relays_around_the_whitehouse_wall(monkeypatch, origin, expected):
    m = _jump_mem('RECALL')
    _patch_view(monkeypatch, origin)
    nav._y_jump_step(m, _Frame())
    assert m['y_jump']['goal_cell'] == list(expected)
    if tuple(expected) != BOSS_CELL:
        assert m['y_jump']['ch10_leg'] is True
    else:
        assert not m['y_jump'].get('ch10_leg')


@pytest.mark.parametrize('camp_world, cursor, expected', [
    ((584, 440), (590, 446), chart.CH10_WALL_SE),
    # Exactly 4px of drift: the stale cursor (584, 444) already sits on the
    # south road (oy >= 444), so any threshold that trusts the cursor here
    # sends the leg straight through the wall to the south gate point.
    ((584, 440), (584, 444), chart.CH10_WALL_SE),
    ((300, 400), (380, 445), chart.CH10_WALL_SW),
])
def test_second_relay_jump_uses_camp_world_not_the_stale_cursor(
        monkeypatch, camp_world, cursor, expected):
    # The first Y jump closed on a residual, so the second view opens at
    # the previous stop (``cursor``), not on the camp. The leg must be
    # measured from ``camp_world``: from the stale cursor both cases fall
    # on the south road (oy >= 444) and would head straight for the south
    # gate point, through the wall, instead of the camp's own corner.
    assert chart.ch10_whitehouse_boss_leg(cursor, BOSS_CELL) == chart.CH10_BOSS_WAYPOINT
    assert chart.ch10_whitehouse_boss_leg(camp_world, BOSS_CELL) == expected
    m = _jump_mem('RECALL')
    jump = m['y_jump']
    _flow_region(m)['recall'] = {'camp_world': list(camp_world)}
    _patch_view(monkeypatch, cursor)
    nav._y_jump_step(m, _Frame())
    # Both stale cursors sit within Y_JUMP_TOL of the camp's corner, so the
    # jump may confirm and pop ``y_jump`` from mem on this very step; the
    # frozen goal_cell lives on the jump dict either way.
    assert jump['goal_cell'] == list(expected)
    assert jump['goal_cell'] != list(chart.CH10_BOSS_WAYPOINT)
    assert jump['goal_cell'] != list(BOSS_CELL)
    assert jump['ch10_leg'] is True


def test_first_relay_jump_saves_its_origin_as_camp_world_for_the_second(monkeypatch):
    # No camp_world yet (roofless terrain): the first Y view opens on the
    # camp itself, so that opening cursor must be kept as camp_world.
    # The second jump then opens at the first jump's stale stop (590, 446)
    # -- on the south road -- but must still relay from the camp at
    # (584, 440), i.e. to CH10_WALL_SE, not straight to the south gate.
    assert chart.ch10_whitehouse_boss_leg((590, 446), BOSS_CELL) == chart.CH10_BOSS_WAYPOINT
    m = _jump_mem('RECALL')
    _flow_region(m)['recall'] = {}
    _patch_view(monkeypatch, (584, 440))
    nav._y_jump_step(m, _Frame())
    assert _flow_region(m)['recall']['camp_world'] == [584, 440]
    assert m['y_jump']['goal_cell'] == list(chart.CH10_WALL_SE)

    m['y_jump'] = {'goal': BOSS, 'mode': 'target', 'step': 'RECALL',
                   'moves': 0, 'wait': 0, 'tick': 100}
    jump = m['y_jump']
    _patch_view(monkeypatch, (590, 446))
    nav._y_jump_step(m, _Frame())
    assert jump['goal_cell'] == list(chart.CH10_WALL_SE)
    assert _flow_region(m)['recall']['camp_world'] == [584, 440]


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


def test_companion_source_never_falls_back_to_the_blocked_castles():
    garrison = {c: ['守り' + c, '予備' + c] for c in BLOCKED}
    garrison.update({c: [] for c in ALLOWED})
    m = mem(garrison=garrison)
    assert orders._boss_companion_source(boss_order(), m) is None

    # トルストリア (owner 2026-12-14) is blocked too: its spare pair never
    # becomes the companion source.
    garrison['トルストリア'] = ['ゼウス', 'ポセイドン']
    assert orders._boss_companion_source(boss_order(), m) is None

    garrison['アルマムーン'] = ['ゼウス', 'ポセイドン']
    assert orders._boss_companion_source(boss_order(), m) == 'アルマムーン'


def test_boss_waves_use_only_the_allowed_source():
    garrison = {c: ['守り' + c, '予備' + c, '余剰' + c] for c in BLOCKED}
    garrison.update({'アルマムーン': ['シフォン', 'エピィ', 'リースリング']})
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


def test_falge_garrison_makes_no_boss_wave_or_probe_and_walks_home():
    garrison = {c: [] for c in OWNED}
    garrison['ファルゲ'] = ['ゼウス', 'ポセイドン', 'アテナ']
    cands = list(replan.interim_candidates(mem(garrison=garrison)).values())
    assert not [c for c in cands if c.get('target') == BOSS]
    assert any(o.get('boss_gather') is True and o.get('source') == 'ファルゲ'
               and o.get('target') == 'アルマムーン' for o in cands)


def test_boss_phase_gathers_surplus_generals_one_hop_toward_a_source():
    garrison = {c: [] for c in ALLOWED}
    garrison.update({c: [c + '守り', c + '余剰'] for c in NEXT_HOP})
    m = mem(garrison=garrison)
    moves = replan._ch10_boss_gather_moves(m, OWNED, m['garrison'], set())
    assert {o['source']: o['target'] for o in moves} == NEXT_HOP
    assert all(o['purpose'] == 'move' and o['boss_gather'] is True for o in moves)

    cands = list(replan.interim_candidates(m).values())
    assert any(o.get('boss_gather') is True and o.get('source') == 'ジュアム'
               and o.get('target') == 'ケントルム' for o in cands)


@pytest.mark.parametrize('lost, donor, hop', [
    ((), 'ジュアム', 'ケントルム'),
    (('カロナック',), 'ジュアム', 'ケントルム'),
    (('ファルゲ',), 'ケントルム', 'コッカーニュ'),
    (('カロナック', 'ケントルム'), 'ジュアム', None),
    (('マカリア',), 'コッカーニュ', 'ケントルム'),
    (ALLOWED, 'ジュアム', None),
    ((), 'アルマムーン', None),
    # owner 2026-12-14: トルストリア gathers via ピランドリア to
    # アルマムーン (CH10_GATHER_LEGS), detouring via カロナック when
    # ピランドリア is lost.
    ((), 'トルストリア', 'ピランドリア'),
    (('ピランドリア',), 'トルストリア', 'カロナック'),
])
def test_boss_gather_detours_around_lost_relays_or_stays_put(lost, donor, hop):
    owned = OWNED - set(lost)
    assert replan._ch10_boss_gather_target(mem(), donor, owned) == hop

    garrison = {c: [] for c in owned}
    if donor in owned:
        garrison[donor] = ['守り', '余剰']
    moves = replan._ch10_boss_gather_moves(mem(garrison=garrison), owned,
                                           garrison, set())
    assert [(o['source'], o['target']) for o in moves] == (
        [(donor, hop)] if hop else [])


def _crosses_wall(a, b):
    """Liang-Barsky: does the segment a-b enter the White House wall box?"""
    left, top = chart.CH10_WALL_NW
    right, bottom = chart.CH10_WALL_SE
    (x0, y0), (x1, y1) = a, b
    dx, dy = x1 - x0, y1 - y0
    enter, leave = 0.0, 1.0
    for p, q in ((-dx, x0 - left), (dx, right - x0),
                 (-dy, y0 - top), (dy, bottom - y0)):
        if p == 0:
            if q < 0:
                return False
        elif p < 0:
            enter = max(enter, q / p)
        else:
            leave = min(leave, q / p)
    return enter <= leave


def test_every_gather_leg_stays_clear_of_the_wall_and_of_other_castles():
    cells = chart.castles(10)
    # The helper does detect a crossing.
    assert _crosses_wall(cells['ジュアム'], cells['トルストリア'])
    for a, b in replan.CH10_GATHER_LEGS:
        for source, target in ((a, b), (b, a)):
            assert not _crosses_wall(cells[source], cells[target]), (source, target)
            assert chart.march_blocker(10, source, target, OWNED) is None, (source, target)


def test_every_gather_donor_has_a_route_to_a_boss_source():
    assert set(NEXT_HOP) == set(BLOCKED)
    for donor, hop in NEXT_HOP.items():
        assert replan._ch10_boss_gather_target(mem(), donor, OWNED) == hop


def test_boss_phase_moves_the_hero_out_of_a_blocked_castle_without_emptying_it():
    garrison = {c: [] for c in ALLOWED}
    garrison['ジュアム'] = [chart.HERO, 'ジュアム守り']
    m = mem(garrison=garrison)
    moves = replan._ch10_boss_gather_moves(m, OWNED, m['garrison'], set())
    hero_moves = [o for o in moves if o.get('general') == chart.HERO]
    assert len(hero_moves) == 1
    assert (hero_moves[0]['source'], hero_moves[0]['target']) == ('ジュアム', 'ケントルム')

    garrison['ジュアム'] = [chart.HERO]
    assert replan._ch10_boss_gather_moves(m, OWNED, garrison, set()) == []


def test_mechanical_boss_plan_queues_the_ch10_gather_moves():
    garrison = {c: [] for c in ALLOWED}
    garrison['ジュアム'] = [chart.HERO, 'ジュアム守り']
    garrison['マカリア'] = ['マカリア守り', 'マカリア余剰']
    m = mem(garrison=garrison)
    assert replan._mechanical_boss_plan(m, 'testrid') is True
    planned = _plan_region(m)['chart_plan']['orders']
    gathers = [o for o in planned if o.get('boss_gather') is True]
    assert (gathers[0]['general'], gathers[0]['source'], gathers[0]['target']) == (
        'マカリア余剰', 'マカリア', 'アルマムーン')
    assert (gathers[1]['general'], gathers[1]['source'], gathers[1]['target']) == (
        chart.HERO, 'ジュアム', 'ケントルム')
    assert not [o for o in planned if o.get('purpose') == 'move'
                and o.get('boss_gather') is not True]


def test_sole_starved_consolidation_never_marches_straight_from_a_far_castle():
    garrison = {c: [] for c in OWNED}
    garrison['ジュアム'] = ['ゼウス']
    m = mem(garrison=garrison, tick=1000,
            boss_sole_starved={'chapter': 10,
                               'since': 1000 - replan.BOSS_SOLE_STARVED_TICKS})
    assert replan._boss_source_consolidation(m, 'rid', 10, OWNED, [boss_order()]) is None

    garrison['ピランドリア'] = ['ココット']
    order = replan._boss_source_consolidation(m, 'rid', 10, OWNED, [boss_order()])
    assert (order['general'], order['source'], order['target']) == (
        'ココット', 'ピランドリア', 'アルマムーン')
    assert order['boss_sole_consolidation'] is True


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
    # docich#6698: a measured chapter-11/12 skull is the same spawn proof as
    # chapter 10's measured White House cell, so it restores the latch even
    # when a hot-loaded state no longer remembers the completed ownership.
    assert post._boss_unlocked(other)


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


# ------------------------------------------------------------------ v1946 relay

RELAY_STARTS = [(496, 440), (472, 424), (536, 384), (432, 440), (584, 440),
                chart.CH10_BOSS_WAYPOINT, (450, 250), (550, 250), (300, 400),
                (700, 350)]


def _relay_rank(cell):
    """north(4) -> side/alcove(3) -> south road/carpet edge(2) -> gate(1) -> boss(0)."""
    x, y = cell
    if tuple(cell) == BOSS_CELL:
        return 0
    gate_x, gate_y = chart.CH10_BOSS_WAYPOINT
    if abs(x - gate_x) <= 12 and abs(y - gate_y) <= 12:
        return 1
    if y >= 444 or (abs(x - gate_x) <= 24 and BOSS_CELL[1] < y <= 468):
        return 2
    if y < 278:
        return 4
    return 3


def _relay_path(start):
    path = [tuple(start)]
    while path[-1] != BOSS_CELL and len(path) <= 6:
        leg = chart.ch10_whitehouse_boss_leg(path[-1], BOSS_CELL)
        assert leg is not None
        path.append(tuple(leg))
    return path


def test_boss_leg_converges_within_four_legs_from_every_measured_camp():
    for start in RELAY_STARTS:
        path = _relay_path(start)
        assert path[-1] == BOSS_CELL, path
        assert len(path) - 1 <= 4, path
        ranks = [_relay_rank(cell) for cell in path]
        assert all(hi > lo for hi, lo in zip(ranks, ranks[1:])), path
        for cell in path[1:-1]:            # relay waypoints stay inside the ring area
            assert chart.in_ch10_wh_area(cell), path


def test_boss_leg_next_hop_is_stable_under_8px_landing_noise():
    for start in RELAY_STARTS:
        for cell in _relay_path(start)[1:-1]:
            expected = chart.ch10_whitehouse_boss_leg(cell, BOSS_CELL)
            for dx in (-8, 0, 8):
                for dy in (-8, 0, 8):
                    shifted = (cell[0] + dx, cell[1] + dy)
                    assert chart.ch10_whitehouse_boss_leg(shifted, BOSS_CELL) == expected, shifted


def test_boss_leg_rejects_invalid_input():
    assert chart.ch10_whitehouse_boss_leg(None, BOSS_CELL) is None
    assert chart.ch10_whitehouse_boss_leg((492, 436), None) is None
    assert chart.ch10_whitehouse_boss_leg((492,), BOSS_CELL) is None


def test_in_ch10_wh_area_bounds_and_invalid_cells():
    assert chart.in_ch10_wh_area(chart.CH10_WALL_SE)
    assert chart.in_ch10_wh_area([280, 220])          # corners inclusive
    assert chart.in_ch10_wh_area((680, 520))
    assert not chart.in_ch10_wh_area((279, 220))
    assert not chart.in_ch10_wh_area((680, 521))
    assert not chart.in_ch10_wh_area(None)
    assert not chart.in_ch10_wh_area((492,))
    assert not chart.in_ch10_wh_area(('492', 436))


def _relay_camp_row(field, **fields):
    row = {'location': 'camp', 'hp': 49, 'max_hp': 49, 'broken': False,
           'marker': {'marker_field': list(field)}}
    row.update(fields)
    return row


def _tasks_for(row, months=None, boss_unlocked=True, chapter=10):
    return post._tasks({'将軍': row}, ['将軍'], months or {},
                       boss_unlocked=boss_unlocked, chapter=chapter, mem=mem())


@pytest.mark.parametrize('cell', [chart.CH10_BOSS_WAYPOINT, chart.CH10_WALL_SW,
                                  chart.CH10_WALL_SE, chart.CH10_WALL_NW,
                                  chart.CH10_WALL_NE, (536, 452), (432, 452)])
def test_next_month_relay_camp_inside_the_area_gets_a_boss_move(cell):
    assert _tasks_for(_relay_camp_row(cell)) == [
        {'kind': 'boss_move', 'name': '将軍', 'goal': 'ボス'}]


@pytest.mark.parametrize('row, kwargs', [
    (_relay_camp_row((900, 900)), {}),                                   # outside the area
    (_relay_camp_row(chart.CH10_WALL_SE, broken=True), {}),              # broken egg
    (_relay_camp_row(chart.CH10_WALL_SE, hp=10), {}),                    # HP at/below half
    (_relay_camp_row(chart.CH10_WALL_SE, hp=None, max_hp=None), {}),     # HP unmeasured
    (_relay_camp_row(chart.CH10_WALL_SE,
                     marker={'marker_field': list(chart.CH10_WALL_SE),
                             'castle_candidate': 'ジュアム'}), {}),        # bound to a normal castle
    (_relay_camp_row(chart.CH10_WALL_SE), {'boss_unlocked': False}),     # White House closed
    (_relay_camp_row(chart.CH10_WALL_SE), {'chapter': 9}),               # another chapter
])
def test_non_relay_camps_still_get_an_ordinary_recall(row, kwargs):
    assert _tasks_for(row, **kwargs) == [{'kind': 'recall', 'name': '将軍'}]


def test_relay_exemption_limit_is_five_months_in_chapter_10():
    row = _relay_camp_row(chart.CH10_WALL_SE)
    assert _tasks_for(row, {'将軍': 5})[0]['kind'] == 'boss_move'
    assert _tasks_for(row, {'将軍': 6}) == [{'kind': 'recall', 'name': '将軍'}]
    # A boss-bound chapter-10 camp gets the same relay budget.
    boss_bound = _relay_camp_row(chart.CH10_BOSS_WAYPOINT,
                                 marker={'castle_candidate': 'ボス'})
    assert _tasks_for(boss_bound, {'将軍': 5})[0]['kind'] == 'boss_move'
    assert _tasks_for(boss_bound, {'将軍': 6}) == [{'kind': 'recall', 'name': '将軍'}]


def test_injured_boss_bound_camp_keeps_the_three_month_limit_in_chapter_10():
    # The relay extension (3 -> 5 months) is only for a general who will
    # actually march (``_boss_move_ready``). An injured or unmeasured
    # boss-bound camper never leaves the camp, so extending his exemption
    # would only pin him there longer: he keeps the plain three months.
    boss_marker = {'castle_candidate': 'ボス'}
    injured = _relay_camp_row(chart.CH10_BOSS_WAYPOINT, hp=10,
                              marker=boss_marker)
    unmeasured = _relay_camp_row(chart.CH10_BOSS_WAYPOINT, hp=None,
                                 max_hp=None, marker=boss_marker)
    for row in (injured, unmeasured):
        assert _tasks_for(row, {'将軍': 3}) == []
        assert _tasks_for(row, {'将軍': 4}) == [{'kind': 'recall', 'name': '将軍'}]
        assert _tasks_for(row, {'将軍': 5}) == [{'kind': 'recall', 'name': '将軍'}]


def test_other_chapters_keep_the_three_month_exemption():
    # Chapter 2: a plain boss-bound camp on a chapter whose boss castle has
    # a measured cell (chapter 9's moving boss has none to aim at).
    row = _relay_camp_row((482, 365), marker={'castle_candidate': 'ボス'})
    assert _tasks_for(row, {'将軍': 3}, chapter=2)[0]['kind'] == 'boss_move'
    assert _tasks_for(row, {'将軍': 4}, chapter=2) == [
        {'kind': 'recall', 'name': '将軍'}]


def test_boss_camp_count_includes_relay_camps():
    m = mem()
    statuses = {'将軍': _relay_camp_row(chart.CH10_WALL_SE)}
    post._count_boss_camps(m, statuses, [10, '42-6'], True, fresh=True)
    assert m['boss_camp_exempt'] == {'将軍': 1}
    post._count_boss_camps(m, statuses, [10, '42-7'], True, fresh=True)
    assert m['boss_camp_exempt'] == {'将軍': 2}


def _residual_jump(monkeypatch, origin, goal_cell, ch10_leg):
    jump = {'goal': BOSS, 'mode': 'target', 'step': 'RECALL',
            'moves': nav.BOSS_JUMP_MOVES, 'wait': 0, 'tick': 100,
            'goal_cell': list(goal_cell)}
    if ch10_leg:
        jump['ch10_leg'] = True
    m = mem(y_jump=jump)
    _patch_view(monkeypatch, origin)
    nav._y_jump_step(m, _Frame())
    return m


def test_relay_leg_residual_failure_does_not_pollute_the_boss_goal(monkeypatch):
    m = _residual_jump(monkeypatch, (300, 400), chart.CH10_WALL_SW, ch10_leg=True)
    assert 'ボス' not in (m.get('y_jump_unreachable') or {})

    m2 = _residual_jump(monkeypatch, (300, 400), BOSS_CELL, ch10_leg=False)
    assert m2['y_jump_unreachable']['ボス']['count'] == 1


def test_south_gate_relay_only_confirms_inside_the_gate_entry_tolerance(monkeypatch):
    # (472, 424) stops 2.5 view px short of the gate point (492, 436):
    # inside the ordinary Y_JUMP_FINAL_TOL (3.0) it used to confirm, and
    # the next month's relay sent the camp to the same gate point again.
    # A ch10_leg onto the gate point now only confirms within
    # CH10_GATE_ENTER_PX / 8 = 1.5 view px, so this closes as a residual
    # failure without marking the boss goal unreachable.
    m = _residual_jump(monkeypatch, (472, 424), chart.CH10_BOSS_WAYPOINT,
                       ch10_leg=True)
    assert 'y_jump_failed' in _decisions(m)
    assert 'y_jump_confirm' not in _decisions(m)
    assert 'ボス' not in (m.get('y_jump_unreachable') or {})

    # Exactly on the +/-1.5 view px boundary (dx=1.5, dy=1.5) it confirms.
    m2 = _residual_jump(monkeypatch, (480, 424), chart.CH10_BOSS_WAYPOINT,
                        ch10_leg=True)
    assert 'y_jump_confirm' in _decisions(m2)
    assert 'y_jump_failed' not in _decisions(m2)

    # The tighter tolerance must not spill onto a direct boss sortie: the
    # same 2.5px residual still confirms against the boss cell itself.
    direct_origin = (BOSS_CELL[0] - 20, BOSS_CELL[1] - 12)
    m3 = _residual_jump(monkeypatch, direct_origin, BOSS_CELL, ch10_leg=False)
    assert 'y_jump_confirm' in _decisions(m3)
    assert 'y_jump_failed' not in _decisions(m3)


def test_confirmed_ch10_leg_is_recorded_as_a_relay_leg(monkeypatch):
    m = mem()

    def confirm_leg(cell):
        m['y_jump'] = {'goal': BOSS, 'mode': 'target', 'step': 'RECALL',
                       'moves': 0, 'wait': 0, 'tick': 100,
                       'goal_cell': list(cell), 'ch10_leg': True}
        _patch_view(monkeypatch, cell)
        nav._y_jump_step(m, _Frame())

    confirm_leg(chart.CH10_WALL_SE)
    assert _flow_region(m)['ch10_relay_legs'] == [list(chart.CH10_WALL_SE)]
    # Confirming the same destination again does not duplicate the leg.
    confirm_leg(chart.CH10_WALL_SE)
    assert _flow_region(m)['ch10_relay_legs'] == [list(chart.CH10_WALL_SE)]
    # The ledger is capped: a ninth distinct leg drops the oldest entry.
    _flow_region(m)['ch10_relay_legs'] = [[x, 452] for x in range(8)]
    confirm_leg(chart.CH10_BOSS_WAYPOINT)
    legs = _flow_region(m)['ch10_relay_legs']
    assert len(legs) == 8
    assert legs[0] == [1, 452]
    assert legs[-1] == list(chart.CH10_BOSS_WAYPOINT)


_VISIBLE_FRAME = Frame(256, 224, b'\x00' * (256 * 224 * 3))


def _visible_camp(mem_, monkeypatch, spot):
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda _f: [])
    monkeypatch.setattr(world_layer, 'observed_cursor_cell',
                        lambda _s, _m, _f: tuple(spot))
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    return recall_flow._camp_recall_step(screen, mem_, _VISIBLE_FRAME,
                                         observed_camps=[{'target': [60, 60]}])


def _decisions(mem_):
    return [r['decision'] for r in mem_['_records']]


def test_visible_relay_camp_is_kept_for_the_monthly_boss_move(monkeypatch):
    m = mem(boss_cell={'chapter': 10, 'cell': [482, 365], 'tick': 90})
    assert _visible_camp(m, monkeypatch, chart.CH10_WALL_SE) is None
    assert 'recall' not in _flow_region(m)
    assert _flow_region(m).get('recall_skip')
    assert 'camp_whitehouse_kept' in _decisions(m)
    assert 'camp_found' not in _decisions(m)


@pytest.mark.parametrize('spot, extra', [
    (chart.CH10_WALL_SE, {'captured': ['マカリア']}),   # White House not open yet
    ((900, 900), {'boss_cell': {'chapter': 10, 'cell': [482, 365], 'tick': 90}}),
])
def test_visible_camp_outside_the_relay_conditions_still_recalls(monkeypatch, spot, extra):
    m = mem(**extra)
    _visible_camp(m, monkeypatch, spot)
    assert 'recall' in _flow_region(m)
    assert 'camp_found' in _decisions(m)
    assert 'camp_whitehouse_kept' not in _decisions(m)


def _visible_camp_roofless(mem_, monkeypatch):
    # Fewer than two roofs in frame: observed_cursor_cell cannot bind the
    # tent, so camp_world resolves to None.
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda _f: [])
    monkeypatch.setattr(world_layer, 'observed_cursor_cell',
                        lambda _s, _m, _f: None)
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    return recall_flow._camp_recall_step(screen, mem_, _VISIBLE_FRAME,
                                         observed_camps=[{'target': [60, 60]}])


def _roofless_relay_mem(legs, cursor=(536, 452), uncertain=False):
    m = mem(boss_cell={'chapter': 10, 'cell': [482, 365], 'tick': 90},
            cursor=list(cursor), uncertain=uncertain)
    _flow_region(m)['ch10_relay_legs'] = [list(leg) for leg in legs]
    return m


def test_roofless_relay_camp_on_a_recorded_leg_is_kept(monkeypatch):
    # The south road relay point (536, 452) shows fewer than two castle
    # roofs, so camp_world is None. The confirmed cursor cell plus the
    # screen offset to the tent estimates the tent at (536, 452) itself,
    # which matches the recorded relay leg: keep it for the monthly task.
    m = _roofless_relay_mem([(536, 452)])
    assert _visible_camp_roofless(m, monkeypatch) is None
    assert 'recall' not in _flow_region(m)
    assert _flow_region(m).get('recall_skip')
    assert 'camp_whitehouse_kept' in _decisions(m)
    assert 'camp_found' not in _decisions(m)


@pytest.mark.parametrize('legs, cursor, uncertain', [
    ([], (536, 452), False),                 # no relay leg was ever recorded
    ([(386, 452)], (536, 452), False),       # an unrelated leg, 150px away
    ([(536, 452)], (536, 452), True),        # cursor position is uncertain
])
def test_roofless_camp_without_a_matching_relay_leg_still_recalls(
        monkeypatch, legs, cursor, uncertain):
    m = _roofless_relay_mem(legs, cursor=cursor, uncertain=uncertain)
    _visible_camp_roofless(m, monkeypatch)
    assert 'recall' in _flow_region(m)
    assert 'camp_found' in _decisions(m)
    assert 'camp_whitehouse_kept' not in _decisions(m)
