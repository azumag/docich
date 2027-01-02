"""Chapter 9 speedrun: boss sorties stand where the boss walks by, and are left there.

The 57 minutes between the last castle and the first boss battle (a0007
2027-01-01) held about seven minutes of moving map; the rest was launches and
three or four re-aims per general.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import boss_pursuit as bp
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.os_layer.navigation import boss_probe_cell
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

BOSS = chart.boss_castle(9)
FRONT = chart.corridor(9)[-1]
S1, S2, S3 = chart.CH9_BOSS_STATIONS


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


def test_sorties_march_straight_to_separate_stations():
    mem = memory()
    assert [launch(mem, g, s) for g, s in (('トレビス', 'M1'), ('ヘラ', 'M2'), ('キッシュ', 'M3'))] \
        == [S1, S2, S3]
    # The aim of an order does not move once it is read.
    assert boss_probe_cell(mem, BOSS, 'M1') == S1
    assert entry(mem, 'ヘラ')['orbit_cell'] == list(S2)


def test_the_march_clears_the_cliff_and_meets_the_round():
    # Cliff top in the Y view: y 348 between x 608 and 648; boss column x 674 + 24.
    for x, y in chart.CH9_BOSS_STATIONS:
        at_cliff = 340 + (y - 340) * (608 - 540) / (x - 540)
        assert at_cliff < 348 - 24
        assert abs(x - (674 + chart.CH9_AMBUSH_X_OFFSET)) <= 8 and 213 <= y <= 365


def test_only_the_first_march_is_looked_at_before_a_round_has_passed():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    launch(mem, 'ヘラ', 'M2')
    mem['tick'] += 600          # menus: many observations, no moving map
    assert bp._candidate(mem) is None and not bp.waits_at_corner(mem)
    for _ in range(bp.STATION_MARCH):
        rta_chart.tick(mem)
    assert bp._candidate(mem)[0] == 'トレビス'


def hold(mem, general, unit):
    mem['boss_pursuit'] = {'general': general, 'step': 'M1', 'phase': 'field_open'}
    probe = {'general': general, 'step': 'M1', 'phase': 'field_open'}
    aim = bp._same_place(mem, probe, unit)
    assert aim is not None
    bp._hold_station(mem, probe, unit, aim)


def test_a_reached_station_is_left_alone_for_a_round():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    hold(mem, 'トレビス', (692, 256))
    assert mem['boss_station_direct'] == 'open' and 'boss_station_reached' in decisions(mem)
    mem['tick'] += 5000
    assert bp._candidate(mem) is None
    for _ in range(bp.STATION_PASS):
        rta_chart.tick(mem)
    assert bp._candidate(mem)[0] == 'トレビス'


def test_a_blocked_march_brings_the_old_route_back_for_everybody():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    launch(mem, 'ヘラ', 'M2')
    bp._note_station(mem, 'トレビス', entry(mem, 'トレビス'), (604, 332), False)
    assert mem['boss_station_direct'] == 'blocked'
    assert launch(mem, 'キッシュ', 'M3') == chart.CH9_BOSS_WAYPOINT
    assert boss_probe_cell(mem, BOSS, 'M1') == chart.CH9_BOSS_WAYPOINT      # a retry as well
    mem['tick'] += 600
    assert bp._candidate(mem)[0] == 'ヘラ'        # not left standing for a round


def test_a_blocked_unit_sent_home_also_closes_the_direct_way(monkeypatch):
    # The pursuit that ends in a recall drops the general from the wave.
    from types import SimpleNamespace
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    mem['boss_pursuit'] = {'general': 'トレビス', 'step': 'M1', 'phase': 'dest', 'reads': 1,
                           'seeks': 0, 'x_retries': 0, 'unit_world': [604, 332],
                           'recall_castle': FRONT, 'detour_exhausted': True}
    mem['y_jumped'] = {bp.PURSUIT_STEP: FRONT}
    picker = SimpleNamespace(kind='map_target', marker=(132, 113), cursor=None, text='',
                             hand=None, selected=None)
    assert bp.step(picker, mem, object())
    assert mem['boss_station_direct'] == 'blocked' and 'トレビス' not in mem[bp.LIST_KEY]


def test_a_unit_past_the_cliff_proves_the_way_open():
    mem = memory()
    launch(mem, 'トレビス', 'M1')
    bp._note_station(mem, 'トレビス', entry(mem, 'トレビス'), (652, 284), False)
    assert mem['boss_station_direct'] == 'open'


def test_a_general_from_the_waypoint_goes_on_to_a_station():
    mem = memory(boss_station_direct='blocked')
    launch(mem, 'キッシュ', 'M3')
    assert bp._ambush(mem, 'キッシュ', (564, 208)) == S1
    assert chart.ch9_route_leg(entry(mem, 'キッシュ'), (564, 208), S1) == (None, False)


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
    mem = memory(boss_station_aims={'M1': list(S1)})         # left by the speedrun chart
    assert launch(mem, 'トレビス', 'M1') == chart.CH9_BOSS_WAYPOINT
    assert 'orbit_cell' not in entry(mem, 'トレビス')
