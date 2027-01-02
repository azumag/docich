"""Chapter 9 speedrun: boss sorties stand where the boss walks by, and are left there.

The 57 minutes between the last castle and the first boss battle (a0007
2027-01-01) held about seven minutes of moving map; the rest was launches and
three or four re-aims per general.
"""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import boss_pursuit as bp
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.os_layer.navigation import boss_probe_cell
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

BOSS = chart.boss_castle(9)
FRONT = chart.corridor(9)[-1]
S1 = chart.CH9_BOSS_STATIONS[0]


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_RTA_CHART', raising=False)
    chart.set_boss_cell(9, (898, 421))
    yield
    chart.set_boss_cell(9, None)


def memory(**extra):
    return {'chapter': 9, 'tick': 1000, '_records': [], 'plan': {'active': None},
            'world': {'sorties': {}, 'garrison': {}},
            'captured': list(chart.corridor(9)[1:]), **extra}


def launch(mem, general, step):
    """One boss sortie: the aim is read for the Y jump, then the march is tracked."""
    bp.track(mem)
    cell = boss_probe_cell(mem, BOSS, step)
    mem['world']['sorties'][step] = {'general': general, 'target': BOSS, 'source': FRONT,
                                     'tick': mem['tick'], 'status': 'en_route'}
    bp.track(mem)
    return cell


def entry(mem, general):
    return mem[bp.LIST_KEY][general]


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


def walk(mem, observations):
    for _ in range(observations):
        rta_chart.tick(mem)


def hold(mem, general, unit):
    probe = {'general': general, 'step': 'M1', 'phase': 'field_open'}
    aim = bp._same_place(mem, probe, unit)
    assert aim is not None
    bp._hold_station(mem, probe, unit, aim)


def test_a_sortie_leaves_for_the_waypoint():
    # The straight march ended at the cliff corner (564, 376) for seven units of
    # a0008 (2027-01-02 20:26-20:31); the waypoint was reached every time.
    mem = memory()
    assert launch(mem, 'トレビス', 'M1') == chart.CH9_BOSS_WAYPOINT
    assert 'orbit_cell' not in entry(mem, 'トレビス')


def test_the_re_aim_follows_as_soon_as_the_waypoint_is_reached():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    assert bp._candidate(mem) is None and not bp.waits_at_corner(mem)
    walk(mem, bp.WAYPOINT_LEG - 1)
    mem['tick'] += 600          # menus: many observations, no moving map
    assert bp._candidate(mem) is None
    mem['tick'] -= 600
    walk(mem, 1)
    assert bp._candidate(mem)[0] == 'トレビス'      # no longer 150 observations


@pytest.mark.parametrize('unit', [(564, 208), (572, 208), (572, 220), (564, 248)])
def test_one_leg_leads_from_the_waypoint_to_every_station(unit):
    for station in chart.CH9_BOSS_STATIONS:
        assert chart.ch9_route_leg({}, unit, station) == (None, False)


def test_the_blocked_corner_goes_back_to_the_waypoint_first():
    assert chart.ch9_route_leg({}, (564, 376), S1) == (chart.CH9_BOSS_WAYPOINT, False)


def test_stations_lie_on_the_column_of_the_round():
    assert len(set(chart.CH9_BOSS_STATIONS)) == 4
    for x, y in chart.CH9_BOSS_STATIONS:
        assert abs(x - (674 + chart.CH9_AMBUSH_X_OFFSET)) <= 8 and 213 <= y <= 365


def test_each_general_gets_his_own_station():
    mem = memory()
    got = []
    for index in range(4):
        general = f'G{index}'
        launch(mem, general, f'M{index}')
        got.append(bp._ambush(mem, general, (564, 208)))
        entry(mem, general)['orbit_cell'] = list(got[-1])
    assert got == list(chart.CH9_BOSS_STATIONS)


def test_a_reached_station_is_left_alone_for_a_round():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    walk(mem, bp.WAYPOINT_LEG)
    hold(mem, 'トレビス', (692, 256))
    hold(mem, 'トレビス', (692, 256))
    assert decisions(mem).count('boss_station_reached') == 1
    mem['tick'] += 5000
    assert bp._candidate(mem) is None
    walk(mem, bp.STATION_PASS)
    assert bp._candidate(mem)[0] == 'トレビス'


@pytest.mark.parametrize('shared', [False, True])
def test_a_failed_station_is_not_chosen_again(shared):
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    if shared:
        mem[chart.CH9_SHARED_FAILED_ORBIT_AIMS] = {'chapter': 9, 'cells': [list(S1)]}
    else:
        entry(mem, 'トレビス')['failed_aims'] = [list(S1)]
    assert bp._ambush(mem, 'トレビス', (564, 208)) == chart.CH9_BOSS_STATIONS[1]


def test_a_failed_station_does_not_condemn_its_neighbour():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    marched = entry(mem, 'トレビス')
    marched.update(ambush_cell=list(S1), orbit_cell=list(chart.CH9_BOSS_STATIONS[1]),
                   move_from=[564, 208])
    bp._note_redirect_move(mem, marched, {'general': 'トレビス', 'step': 'M1'},
                           {'unit_world': [564, 208]})
    assert marched['failed_aims'] == [list(S1)]
    assert marched['orbit_cell'] == list(chart.CH9_BOSS_STATIONS[1])
    assert bp._ambush(mem, 'トレビス', (564, 208)) == chart.CH9_BOSS_STATIONS[1]


def test_every_failed_station_leaves_no_station():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    marched = entry(mem, 'トレビス')
    marched['failed_aims'] = [list(station) for station in chart.CH9_BOSS_STATIONS]
    assert bp._free_station(mem, mem[bp.LIST_KEY], marched) is None


def confirm_station_redirect(mem, monkeypatch, general, station, unit=(564, 208)):
    """Confirm the Y jump whose aim is one station leg."""
    monkeypatch.setattr(bp.chart, 'moving_boss_cell', lambda ch: (898, 421))
    monkeypatch.setattr(map_flow, '_target_roof_under_marker', lambda *a, **k: True)
    mem['pursuit_aim'] = list(station)
    mem['y_jumped_res'] = {bp.PURSUIT_STEP: [0.0, 0.0]}
    bp._flow(mem)['boss_pursuit'] = {
        'general': general, 'step': 'M1', 'phase': 'dest', 'reads': 1, 'seeks': 0,
        'x_retries': 0, 'unit_world': list(unit), 'pre_detour_aim': list(station),
        'aim_source': 'orbit'}
    picker = SimpleNamespace(kind='map_target', marker=(132, 113), cursor=None,
                             text='', hand=None, selected=None)
    assert bp.step(picker, mem, object()) == [bp.pad('a')]


def test_a_station_march_is_checked_after_one_leg(monkeypatch):
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    confirm_station_redirect(mem, monkeypatch, 'トレビス', S1)
    marched = entry(mem, 'トレビス')
    assert marched['orbit_cell'] == list(S1)
    assert marched['field_need'] == bp.STATION_LEG
    assert marched['field_need'] < bp.STATION_PASS
    marched['pursuit_tick'] = mem['tick']          # the redirect has just happened
    walk(mem, bp.STATION_LEG)
    assert bp._candidate(mem)[0] == 'トレビス'      # the wall-clock cooldown does not hide it


def test_a_hotloaded_station_wait_is_only_one_leg():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    marched = entry(mem, 'トレビス')
    marched.update(orbit_cell=list(S1), ambush_cell=list(S1), field_need=bp.STATION_PASS)
    bp.track(mem)
    assert marched['field_need'] == bp.STATION_LEG

    del marched['field_need']                    # entries before the field clock existed
    bp.track(mem)
    assert marched['field_need'] == bp.STATION_LEG


def test_a_hotloaded_waypoint_leg_is_short_and_a_confirmed_wait_stays_long():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    marched = entry(mem, 'トレビス')
    marched.update(orbit_cell=list(S1), ambush_cell=list(chart.CH9_BOSS_WAYPOINT),
                   field_need=bp.STATION_PASS)
    bp.track(mem)
    assert marched['field_need'] == bp.WAYPOINT_LEG

    marched.update(ambush_cell=list(S1), station_looks=1, field_need=bp.STATION_PASS)
    bp.track(mem)
    assert marched['field_need'] == bp.STATION_PASS


def roster_probe(mem, names, selected, monkeypatch):
    mem.update(boss_wave_generals={'トレビス': {'step': 'M1', 'launched': 1}})
    bp._flow(mem)['boss_pursuit'] = {'general': 'トレビス', 'step': 'M1', 'phase': 'pick', 'reads': 1,
                                     'seeks': 0, 'x_retries': 0, 'roster_top': True}
    monkeypatch.setattr(bp.house, 'roster', lambda _screen: names)
    screen = SimpleNamespace(kind='text', text='', hand=None, selected=selected, marker=None, cursor=None)
    return bp.step(screen, mem, None)


def downs(actions):
    return [a for a in actions if a.get('buttons') == ['down']]


def test_the_country_roster_is_scrolled_in_runs(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.os_layer import roster
    names = ['どうし'] + [f'G{i}' for i in range(roster.VISIBLE_NAME_ROWS - 1)]
    actions = roster_probe(memory(), names, 'どうし', monkeypatch)
    assert len(downs(actions)) == bp.ROSTER_SEEK_RUN < roster.VISIBLE_NAME_ROWS
    assert all(a['type'] == 'wait' for a in actions[1::2])      # released between two presses


def test_the_old_chart_scrolls_one_row_at_a_time(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert len(roster_probe(memory(), ['どうし', 'G1'], 'どうし', monkeypatch)) == 1


def test_a_station_without_a_battle_is_given_up_in_the_end():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    for _ in range(bp.STATION_LOOKS + 1):
        hold(mem, 'トレビス', S1)
    mem.update(boss_cell={'chapter': 9, 'cell': [898, 421], 'tick': mem['tick']},
               boss_cell_track=[{'cell': c} for c in ([674, 261], [674, 253], [674, 325], [898, 421], [738, 629])])
    probe = {'general': 'トレビス', 'step': 'M1', 'phase': 'field_open'}
    assert bp._ambush(mem, 'トレビス', S1) == (698, 325)
    assert bp._same_place(mem, probe, S1) is None        # really marched, not held again


def test_the_boss_is_looked_for_as_soon_as_the_road_is_ours():
    mem = memory()
    chart.set_boss_cell(9, None)
    assert map_flow._world_map_wanted(mem)
    mem['boss_skull_look_tick'] = mem['tick']
    assert not map_flow._moving_boss_unseen(mem)
    mem['tick'] += map_flow.BOSS_SKULL_LOOK_TICKS
    assert map_flow._moving_boss_unseen(mem)
    mem['captured'].remove(FRONT)
    assert not map_flow._moving_boss_unseen(mem)


def test_the_old_chart_keeps_the_waypoint(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    mem = memory()
    assert launch(mem, 'トレビス', 'M1') == chart.CH9_BOSS_WAYPOINT
    assert set(entry(mem, 'トレビス')) == {'step', 'launched'}
