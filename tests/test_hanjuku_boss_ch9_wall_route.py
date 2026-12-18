"""Chapter 9 boss approach: the cliff wall, landing side and leftover generals.

Owner 2026-12-13: generals sent at the boss stopped left of the aim, walked
into the cliff on the 240-tick re-aim, and stayed behind in mid-road castles.
"""
from types import SimpleNamespace

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import boss_pursuit as bp
from docich.hanjuku.flows import deploy
from docich.hanjuku.os_layer import navigation as nav
from docich.hanjuku.os_layer import world
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.state.regions import flow as _flow, world as _world
from docich.hanjuku.strategy import replan, routes

WAYPOINT, MOUTH = chart.CH9_BOSS_WAYPOINT, chart.CH9_EAST_MOUTH
SHIFT = chart.CH9_AMBUSH_X_OFFSET
BOSS = chart.boss_castle(9)
OX, OY = nav.Y_JUMP_OFFSET[9]
BOSS_CELL = (800, 500)
AIM = (BOSS_CELL[0] + SHIFT, BOSS_CELL[1])
TRACK = ((700, 300), BOSS_CELL, (900, 700), (750, 850))


def aim(cell):
    return [cell[0] + SHIFT, cell[1]]


@pytest.fixture(autouse=True)
def boss_cell():
    chart.set_boss_cell(9, BOSS_CELL)
    yield
    chart.set_boss_cell(9, None)


def memory(**extra):
    mem = {'chapter': 9, 'month': '9-8', 'tick': 10000, '_records': [],
           'world': {'sorties': {}, 'garrison': {}},
           'boss_cell': {'chapter': 9, 'cell': list(BOSS_CELL), 'tick': 9990},
           'boss_cell_track': [{'cell': list(c)} for c in TRACK], 'plan': {'active': None}}
    mem.update(extra)
    return mem


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


# ------------------------------------------------------------------ wall and legs

@pytest.mark.parametrize('a,b,crossed', [
    ((560, 500), (620, 600), True),     # H1: pocket into the south step
    ((620, 500), (700, 300), True),     # H2: out of the step to the north
    ((700, 400), (568, 212), True),     # H3: east unit walking west
    ((600, 300), (700, 700), True),     # H4: the step is on the way, not at the start
    ((568, 212), (700, 220), False),    # through the open north corridor
    ((674, 212), (900, 700), False),    # east to east
    ((640, 300), (700, 300), False),    # on the wall counts as east
    ((400, 500), (600, 300), False),    # west to west
])
def test_wall_crossing_table(a, b, crossed):
    assert chart.ch9_wall_crossed(a, b) is crossed
    assert chart.ch9_wall_crossed(b, a) is crossed


def test_an_east_unit_goes_back_through_the_mouth_then_the_waypoint():
    assert chart.ch9_cliff_detour((700, 400), (560, 400)) == MOUTH
    assert chart.ch9_cliff_detour(MOUTH, (560, 400)) == WAYPOINT


def test_a_step_unit_walks_east_before_turning_north():
    leg = chart.ch9_cliff_detour((620, 500), (700, 300))
    assert leg == (656, 500)
    assert not chart.ch9_wall_crossed((620, 500), leg)
    assert not chart.ch9_wall_crossed(leg, (700, 300))


def test_one_reading_near_the_wall_does_not_move_a_general_back_west():
    entry = {}
    chart.ch9_note_cliff_side(entry, (700, 300))
    assert entry['cliff_side'] == 'east'
    chart.ch9_note_cliff_side(entry, (636, 300))        # inside the margin
    chart.ch9_note_cliff_side(entry, (600, 300))        # first clear west reading
    assert entry['cliff_side'] == 'east'
    assert chart.ch9_route_leg(entry, (636, 300), (900, 700)) == (None, False)
    chart.ch9_note_cliff_side(entry, (600, 300))
    assert entry['cliff_side'] == 'west'
    assert chart.ch9_route_leg(entry, (600, 300), (900, 700)) == (WAYPOINT, False)


def test_a_mouth_march_that_stops_short_counts_as_across():
    entry = {'ambush_cell': list(MOUTH), 'move_from': [636, 212]}
    mem = memory(**{bp.LIST_KEY: {'ミント': entry}})
    metric = {'unit_world': [636, 212]}
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert entry['cliff_side'] == 'east' and 'failed_aims' not in entry
    assert chart.ch9_route_leg(entry, (636, 212), (660, 600)) == (None, False)


# ------------------------------------------------------------------ one-sided landing

def _jump(mem, monkeypatch, cursor_world, **jump):
    cursor = (cursor_world[0] / 8 + OX, cursor_world[1] / 8 + OY)
    monkeypatch.setattr(nav, 'world_cursor', lambda f, ch=None: cursor)
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})
    if 'y_jump' not in mem:
        mem['y_jump'] = {'goal': BOSS, 'mode': 'target', 'step': bp.PURSUIT_STEP,
                         'moves': 0, 'wait': 0, **jump}
    return nav._y_jump_step(mem, object())


def _aimed(**extra):
    return memory(pursuit_aim=list(AIM), **extra)


def test_a_landing_just_left_of_the_aim_taps_right_instead_of_confirming(monkeypatch):
    mem = _aimed()
    actions = _jump(mem, monkeypatch, (AIM[0] - 7, AIM[1]))
    assert [a['buttons'] for a in actions] == [['right']]
    assert 'y_jump' in mem and 'y_jumped' not in mem


def test_a_landing_on_or_right_of_the_aim_confirms(monkeypatch):
    mem = _aimed()
    assert _jump(mem, monkeypatch, (AIM[0] + 4, AIM[1])) == [pad('a')]
    assert mem['y_jumped_res'][bp.PURSUIT_STEP] == [-0.5, 0.0]


def test_the_settled_tolerance_does_not_accept_the_left_side(monkeypatch):
    mem = _aimed()
    actions = _jump(mem, monkeypatch, (AIM[0] - 16, AIM[1]),
                    min_step_settled=[True, True], goal_cell=list(AIM))
    assert [a['buttons'] for a in actions] == [['right']] and 'y_jump' in mem


def test_the_move_limit_never_confirms_left_of_the_aim(monkeypatch):
    mem = _aimed()
    assert _jump(mem, monkeypatch, (AIM[0] - 16, AIM[1]), moves=nav.BOSS_JUMP_MOVES,
                 goal_cell=list(AIM)) != [pad('a')]
    assert 'y_jumped' not in mem and 'y_jump_failed' in decisions(mem)


def test_stopping_just_left_of_the_aim_never_marks_the_boss_unreachable(monkeypatch):
    mem = _aimed()
    for _ in range(2):
        _jump(mem, monkeypatch, (AIM[0] - 4, AIM[1]), moves=nav.BOSS_JUMP_MOVES,
              goal_cell=list(AIM))
    assert decisions(mem).count('y_jump_failed') == 2
    assert not nav.y_jump_unreachable(mem, BOSS)


def test_a_right_tap_that_overshoots_settles_instead_of_oscillating(monkeypatch):
    mem = _aimed()
    _jump(mem, monkeypatch, (AIM[0] - 7, AIM[1]))
    assert _jump(mem, monkeypatch, (AIM[0] + 12, AIM[1])) == [pad('a')]


def test_a_detour_leg_keeps_the_two_sided_tolerance(monkeypatch):
    mem = _aimed(**{bp.LIST_KEY: {'ミント': {'step': 'A'}}})
    _flow(mem)['boss_pursuit'] = {'general': 'ミント', 'unit_world': [564, 368]}
    _jump(mem, monkeypatch, (564, 368))
    assert mem['pursuit_aim'] == list(WAYPOINT)
    assert _jump(mem, monkeypatch, (WAYPOINT[0] - 7, WAYPOINT[1])) == [pad('a')]


def _confirm(mem, monkeypatch, residual):
    monkeypatch.setattr(bp.chart, 'moving_boss_cell', lambda ch: BOSS_CELL)
    import docich.hanjuku.flows.map as m
    monkeypatch.setattr(m, '_target_roof_under_marker', lambda *a, **k: True)
    mem['y_jumped_res'] = {bp.PURSUIT_STEP: residual}
    _flow(mem)['boss_pursuit'] = {
        'general': 'ミント', 'step': 'A', 'phase': 'dest', 'reads': 1, 'seeks': 0,
        'x_retries': 0, 'unit_world': [700, 300], 'pre_detour_aim': list(AIM),
        'aim_source': 'orbit'}
    picker = SimpleNamespace(kind='map_target', marker=(132, 113), cursor=None,
                             text='', hand=None, selected=None)
    assert bp.step(picker, mem, object()) == [pad('a')]


def test_the_confirmed_order_remembers_where_it_really_landed(monkeypatch):
    mem = _aimed(**{bp.LIST_KEY: {'ミント': {'step': 'A', 'launched': 9500}}})
    _confirm(mem, monkeypatch, [-0.5, 1.0])     # residual is goal - cursor
    assert mem[bp.LIST_KEY]['ミント']['placed_cell'] == [AIM[0] + 4, AIM[1] - 8]


# ------------------------------------------------------------------ same place

def _field_open(entry):
    mem = memory(**{bp.LIST_KEY: {'ミント': entry}})
    _flow(mem)['boss_pursuit'] = {'general': 'ミント', 'step': 'A', 'phase': 'field_open',
                                  'reads': 1, 'seeks': 0, 'x_retries': 0}
    return mem


def _map_step(mem, cursor):
    mem['cursor'] = list(cursor)
    screen = SimpleNamespace(kind='map', marker=None, cursor=None, text='', hand=None,
                             selected=None)
    return bp.step(screen, mem, object())


def test_a_general_standing_on_its_aim_gets_no_new_order():
    entry = {'step': 'A', 'launched': 9500, 'orbit_cell': list(AIM),
             'ambush_cell': list(AIM), 'placed_cell': [AIM[0] + 20, AIM[1]]}
    for spot in (AIM, (AIM[0] + 20, AIM[1])):
        mem = _field_open(dict(entry))
        assert _map_step(mem, spot) == []
        assert mem[bp.LIST_KEY]['ミント']['pursuit_tick'] == 10000
        assert _flow(mem)['boss_pursuit']['outcome'] == 'on_station'
        assert 'y_jump' not in mem and 'boss_pursuit_station_held' in decisions(mem)


def test_a_changed_aim_is_issued_again():
    entry = {'step': 'A', 'launched': 9500, 'ambush_cell': [724, 300],
             'placed_cell': [724, 300], 'orbit_cell': list(AIM)}
    mem = _field_open(entry)
    assert _map_step(mem, (724, 300)) == [pad('a')]
    assert _flow(mem)['boss_pursuit']['phase'] == 'unit_move'


def test_generals_take_the_nearest_free_orbit_cell():
    wave = {'ミント': {'step': 'A', 'unit_world': [880, 690]},
            'ギー': {'step': 'B', 'unit_world': [690, 310]}}
    mem = memory(**{bp.LIST_KEY: wave})
    assert bp._ambush(mem, 'ミント') == (900 + SHIFT, 700)
    assert bp._ambush(mem, 'ギー') == (700 + SHIFT, 300)
    wave['ギー']['orbit_cell'] = [900 + SHIFT, 700]
    assert bp._ambush(mem, 'ミント') == (800 + SHIFT, 500)


def _dest_probe(**extra):
    probe = {'general': 'ミント', 'step': 'A', 'phase': 'dest', 'reads': 5,
             'seeks': 0, 'x_retries': 0,
             'boss_cell0': {'cell': list(BOSS_CELL), 'tick': 9990}}
    probe.update(extra)
    return probe


def test_an_on_station_general_reserves_its_orbit_cell():
    entry = {'step': 'A', 'launched': 9500}
    mem = _field_open(entry)
    spot = aim(TRACK[0])
    assert _map_step(mem, tuple(spot)) == []
    entry = mem[bp.LIST_KEY]['ミント']
    assert entry['orbit_cell'] == list(spot)
    mem[bp.LIST_KEY]['ギー'] = {'step': 'B', 'launched': 9500}
    assert bp._ambush(mem, 'ギー', tuple(spot)) != tuple(spot)


def test_an_east_latched_unit_is_not_recalled_by_one_edge_reading(monkeypatch):
    jumps = []
    entry = {'step': 'A', 'launched': 9500, 'cliff_side': 'east',
             'unit_world': [608, 600]}
    mem = memory(**{bp.LIST_KEY: {'ミント': entry},
                    'boss_pursuit': _dest_probe(unit_world=[608, 600])})
    monkeypatch.setattr(bp.chart, 'moving_boss_cell', lambda ch: BOSS_CELL)
    import docich.hanjuku.flows.map as m
    monkeypatch.setattr(m, '_target_roof_under_marker', lambda *a, **k: False)
    monkeypatch.setattr(nav, '_start_y_jump',
                        lambda m_, o, g, mode: (jumps.append(g)) or ['jump'])
    picker = SimpleNamespace(kind='map_target', marker=(132, 113), cursor=None,
                             text='', hand=None, selected=None)
    assert bp.step(picker, mem, object()) == ['jump']
    assert jumps == [BOSS]
    assert 'recall_castle' not in _flow(mem)['boss_pursuit']


def test_a_fresh_edge_reading_uses_the_latch_before_recalling(monkeypatch):
    from docich.hanjuku.os_layer import readers
    ox, oy = nav.Y_JUMP_OFFSET[9]
    entry = {'step': 'A', 'launched': 9500, 'cliff_side': 'east'}
    spot = (580, 600)                       # clearly west, but only one reading
    mem = memory(**{bp.LIST_KEY: {'ミント': entry},
                    'boss_pursuit': _dest_probe(pre_detour_aim=list(AIM)),
                    'pursuit_aim': list(AIM),
                    'y_jump': {'goal': BOSS, 'mode': 'target', 'step': bp.PURSUIT_STEP,
                               'moves': 0, 'wait': 0}})
    monkeypatch.setattr(world, '_apply_skull_boss', lambda m, f: None)
    monkeypatch.setattr(readers, 'world_cursor',
                        lambda f, ch=None: (spot[0] / 8 + ox, spot[1] / 8 + oy))
    monkeypatch.setattr(nav, '_y_jump_step', lambda m, f: ['y_step'])
    screen = SimpleNamespace(kind='world_map', marker=None, cursor=None,
                             text='', hand=None, selected=None)
    assert bp.step(screen, mem, SimpleNamespace(pixel=lambda x, y: (0, 0, 0))) == ['y_step']
    probe = _flow(mem)['boss_pursuit']
    assert 'recall_castle' not in probe
    assert entry['cliff_side'] == 'east'
    assert entry['cliff_west_reads'] == 1


def test_a_latched_edge_reading_is_not_an_orbit_arrival(monkeypatch):
    entry = {'step': 'A', 'launched': 9500, 'cliff_side': 'east'}
    mem = memory(**{bp.LIST_KEY: {'ミント': entry}})
    probe = {'general': 'ミント'}
    orbit = (644, 480)
    monkeypatch.setattr(bp, '_ambush', lambda m, g, u=None: orbit)
    assert bp._same_place(mem, probe, (620, 472)) is None
    assert bp._same_place(mem, probe, orbit) == orbit


# ------------------------------------------------------------------ leftover generals

def _road():
    road = chart.corridor(9)
    owned = list(road)
    front = road[-1]
    donor = next(c for c in owned
                 if len(routes.path({'chapter': 9}, c, front, owned) or ()) > 2)
    return owned, donor, front


def _probes(mem, owned, donor, front):
    lead, rest, _ = replan._corridor_forward_moves(
        mem, owned, _world(mem)['garrison'], set(), front, nearest_first=True)
    return [o for o in (*lead, *rest) if o['source'] == donor]


def _empty_donor():
    owned, donor, front = _road()
    mem = {'chapter': 9, 'month': '9-8', 'tick': 10000, '_records': [],
           'captured': owned, 'world': {'garrison': {donor: []}, 'sorties': {},
                                        'garrison_tick': {donor: 9000}}}
    return mem, owned, donor, front


def test_an_empty_rear_list_alone_is_not_probed():
    mem, owned, donor, front = _empty_donor()
    assert _probes(mem, owned, donor, front) == []


def test_an_empty_castle_with_an_unread_dispatch_is_probed():
    mem, owned, donor, front = _empty_donor()
    _world(mem)['sorties'] = {'m': {'general': 'ミント', 'source': front, 'target': donor,
                                    'purpose': 'move', 'status': 'en_route', 'tick': 9500}}
    probe, = _probes(mem, owned, donor, front)
    assert probe['source_probe'] is True and probe['roster_probe'] is True


@pytest.mark.parametrize('evidence', ['recall', 'status'])
def test_an_empty_castle_somebody_returned_to_is_probed(evidence):
    mem, owned, donor, front = _empty_donor()
    if evidence == 'recall':
        mem['roster_read_due'] = {donor: 9900}
    else:
        mem['general_statuses'] = {'statuses': {'ミント': {
            'location': 'castle', 'castle': donor, 'location_observed': True,
            'tick': 9500}}}
    probe, = _probes(mem, owned, donor, front)
    assert probe['source_probe'] is True and probe['roster_probe'] is True


def _leg_kept(mem):
    return replan._filter_failed_move_legs(mem, [{'source': 'タオ', 'target': 'サヌト'}])


def test_a_later_non_empty_read_reopens_a_failed_leg():
    mem = memory(move_leg_failed={'タオ>サヌト': {'month': '9-8', 'tick': 9000}})
    _world(mem).update(garrison={'タオ': ['ミント']}, garrison_tick={'タオ': 9000})
    assert _leg_kept(mem) == []
    _world(mem)['garrison_tick'] = {'タオ': 9001}
    assert len(_leg_kept(mem)) == 1
    _world(mem)['garrison'] = {'タオ': []}
    assert _leg_kept(mem) == []
    mem['roster_read_due'] = {'タオ': 9500}
    assert len(_leg_kept(mem)) == 1


def test_a_later_dispatch_reopens_it_and_other_chapters_keep_the_month_latch():
    mem = memory(move_leg_failed={'タオ>サヌト': {'month': '9-8', 'tick': 9000}})
    _world(mem)['sorties'] = {'m': {'general': 'ミント', 'source': 'サヌト', 'target': 'タオ',
                                    'purpose': 'move', 'status': 'en_route', 'tick': 9500}}
    assert len(_leg_kept(mem)) == 1
    assert _leg_kept(dict(mem, chapter=11)) == []


def test_old_month_only_records_still_apply():
    assert _leg_kept(memory(move_leg_failed={'タオ>サヌト': '9-8'})) == []
    assert len(_leg_kept(memory(move_leg_failed={'タオ>サヌト': '9-7'}))) == 1


def _pick(mem, monkeypatch, present, chapter=9):
    mem['chapter'] = chapter
    monkeypatch.setattr(deploy, '_listed_generals', lambda *a: list(present))
    monkeypatch.setattr(deploy, '_source', lambda o, m: 'タオ')
    finished = []
    monkeypatch.setattr(deploy, '_finish_order', lambda m, s, **k: finished.append(s))
    order = {'step': 'P:1', 'target': 'サヌト', 'general': 'ミント', 'purpose': 'move'}
    return deploy._move_general_pick(SimpleNamespace(), mem, order), finished


def test_an_empty_chapter9_donor_latches_no_leg(monkeypatch):
    mem = memory()
    actions, finished = _pick(mem, monkeypatch, [])
    assert actions == [pad('b'), pad('b')] and finished == ['failed']
    assert not mem.get('move_leg_failed')


def test_another_chapter_records_month_and_tick(monkeypatch):
    mem = memory()
    _pick(mem, monkeypatch, ['ミント'], chapter=11)
    assert mem['move_leg_failed'] == {'タオ>サヌト': {'month': '9-8', 'tick': 10000,
                                                    'count': 1}}


def test_a_listed_general_has_arrived_even_inside_the_busy_window(monkeypatch):
    mem = memory()
    road = list(chart.corridor(9))
    behind = next(c for c in road if c != 'タオ' and routes.move_leg(mem, c, 'タオ'))
    _world(mem)['sorties'] = {'m': {'general': 'ミント', 'source': behind, 'target': 'タオ',
                                    'purpose': 'move', 'status': 'en_route', 'tick': 9800}}
    monkeypatch.setattr(deploy, '_list_menu_to', lambda *a: 'here')
    actions, finished = _pick(mem, monkeypatch, ['ミント'])
    assert finished == []
    assert _world(mem)['sorties']['m']['status'] == 'arrived'
