"""Boss waves test different entry tiles in parallel (v404).

g1133 2026-11-05: the chapter-6 boss cell of that time, the building centre
measured from the Y view (v402), was never reached: armies that verifiably left their castle
never entered it (v402 record: marching 1634, source_still_has_general false).
Waiting one tile at a time costs a full march window per candidate, so each new
boss order now takes the next candidate in rotation and the waves sweep the
list in parallel. Chapter 6 has since been fixed at its measured entry cell
(v2066) and no longer probes; these rotation tests now run on chapter 7.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.os_layer import navigation as N
from docich.hanjuku.strategy import orders as O
from docich.hanjuku.strategy import replan
from docich.hanjuku.state.regions import plan as _plan_region


BOSS7 = chart.castles(7)['ボス']


def plan(*steps):
    return {'source': 'mechanical',
            'orders': [{'step': s, 'general': 'ヘルメス', 'source': 'アルマムーン',
                        'target': 'ボス', 'cards': [], 'after': None} for s in steps]}


def test_the_first_boss_cell_is_the_measured_chart_cell():
    assert N.boss_probe_cell({'chapter': 7}, 'ボス', 'A:x:M1') == BOSS7


def test_each_new_boss_order_takes_the_next_candidate():
    mem = {'chapter': 7, 'tick': 1, '_records': []}
    replan._adopt_plan(mem, plan('M1', 'M2', 'M3'), 'abcd1234')
    assigned = mem['boss_step_probe']
    assert len(assigned) == 3
    assert sorted(assigned.values()) == [0, 1, 2]


def test_the_rotation_survives_a_json_round_trip():
    # g1133 2026-11-05: the policy reloads between observations, so the stored
    # {"7": n} key comes back as a string while chapter is still int 7. Every
    # boss step then re-read index 0 and all waves aimed at the same cell.
    mem = {'chapter': 7, 'tick': 1, '_records': [],
           'boss_probe_rotation': {'7': 1}}
    replan._adopt_plan(mem, plan('M9'), 'abcd1234')
    assert mem['boss_step_probe']['A:abcd1234:M9'] == 1
    assert mem['boss_probe_rotation']['7'] == 2


def test_a_step_keeps_its_candidate_when_the_plan_is_rebuilt():
    mem = {'chapter': 7, 'tick': 1, '_records': []}
    replan._adopt_plan(mem, plan('M1'), 'abcd1234')
    first = dict(mem['boss_step_probe'])
    replan._adopt_plan(mem, plan('M1'), 'abcd1234')
    assert mem['boss_step_probe'] == first


def test_the_aim_follows_the_order_not_the_chapter():
    mem = {'chapter': 7, 'boss_step_probe': {'A:x:M1': 1, 'A:x:M2': 2}}
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == (BOSS7[0] + 16, BOSS7[1])
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M2') == (BOSS7[0] - 16, BOSS7[1])
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M9') == BOSS7


def test_a_normal_castle_is_never_probed():
    mem = {'chapter': 7, 'boss_step_probe': {'A:x:M1': 2}}
    assert N.boss_probe_cell(mem, 'ベンゴディ', 'A:x:M1') == (776, 400)


def test_the_assignment_stays_bounded():
    mem = {'chapter': 7, 'tick': 1, '_records': []}
    for i in range(50):   # over the 40-entry bound
        replan._adopt_plan(mem, plan(f'M{i}'), f'rid{i}')
    assert len(mem['boss_step_probe']) <= 40


def overdue_boss(index=0, tick=100000):
    return {'chapter': 7, 'tick': tick, '_records': [],
            'orders': {'A:x:M1': 'launched'},
            'world': {'sorties': {'A:x:M1': {'general': 'ヘルメス', 'source': 'アルマムーン',
                                   'target': 'ボス', 'status': 'en_route',
                                   'tick': tick - O.MARCH_ARRIVAL_CAP - 1}}},
            'launched_orders': {},
            'boss_step_probe': {'A:x:M1': index}}


def test_an_unentered_boss_relaunch_advances_the_step_candidate():
    # g1133 2026-11-05: the step kept re-sending the same cell for 2500
    # observations while the wave that entered used candidate 2.
    mem = overdue_boss(index=0)
    O._relaunch_overdue_boss(mem)
    assert mem['boss_step_probe']['A:x:M1'] == 1
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == (BOSS7[0] + 16, BOSS7[1])
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert mem['boss_relaunch']['A:x:M1'] == 1
    assert [r for r in mem['_records'] if r['decision'] == 'boss_cell_probe_shift']


def test_the_last_candidate_is_not_shifted_past_the_list():
    mem = overdue_boss(index=len(chart.BOSS_CELL_PROBES[7]) - 1)
    O._relaunch_overdue_boss(mem)
    assert mem['boss_step_probe']['A:x:M1'] == len(chart.BOSS_CELL_PROBES[7]) - 1
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'      # normal relaunch still runs
    assert not [r for r in mem['_records'] if r['decision'] == 'boss_cell_probe_shift']


def test_an_arrived_boss_relaunch_keeps_the_same_candidate():
    # A completed entry must not be treated as evidence that the tile is wrong.
    mem = overdue_boss(index=1)
    mem['world']['sorties']['A:x:M1']['status'] = 'arrived'
    O._relaunch_overdue_boss(mem)
    assert mem['boss_step_probe']['A:x:M1'] == 1
    assert not [r for r in mem['_records'] if r['decision'] == 'boss_cell_probe_shift']


# Chapters 5, 6 and 12 have measured entry cells and chapter 9's boss moves, so
# none may probe. Chapters 7, 8 and 11 carry a source-map estimate
# and a miss there would re-send the same tile until the chapter can never end.
# Chapter 10 left this list with #4922: its White House admits a march only
# through the south gate, so the first hop is the fixed waypoint below and
# the roof-cell probe candidates around it would camp against the ring wall.
import pytest


@pytest.mark.parametrize('chapter', [7, 8, 11])
def test_every_estimated_boss_cell_can_be_probed(chapter):
    cell = chart.castles(chapter)['ボス']
    assert N.boss_probe_cell({'chapter': chapter, 'boss_step_probe': {}}, 'ボス', 'A:x:M1') == cell
    assert N.boss_probe_cell({'chapter': chapter, 'boss_step_probe': {'A:x:M1': 1}},
                             'ボス', 'A:x:M1') == (cell[0] + 16, cell[1])


@pytest.mark.parametrize('chapter', [5, 6, 9, 12])
def test_a_measured_or_moving_boss_never_probes(chapter):
    assert chapter not in chart.BOSS_CELL_PROBES


@pytest.mark.parametrize('chapter', [7])
def test_an_unentered_endgame_boss_relaunch_advances_its_candidate(chapter):
    cell = chart.castles(chapter)['ボス']
    mem = {'chapter': chapter, 'tick': 100000, '_records': [],
           'orders': {'A:x:M1': 'launched'},
           'sorties': {'A:x:M1': {'general': 'ヘルメス', 'source': 'アルマムーン',
                                  'target': 'ボス', 'status': 'en_route',
                                  'tick': 100000 - O.MARCH_ARRIVAL_CAP - 1}},
           'launched_orders': {}, 'boss_step_probe': {'A:x:M1': 0}}
    O._relaunch_overdue_boss(mem)
    assert mem['boss_step_probe']['A:x:M1'] == 1
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == (cell[0] + 16, cell[1])
    assert [r for r in mem['_records'] if r['decision'] == 'boss_cell_probe_shift']


def test_the_first_ring_covers_a_two_tile_estimate_error():
    """All eight neighbouring tiles must be reachable before the 8-tile ring."""
    probes = chart.BOSS_CELL_PROBES[7]
    assert probes[0] == (0, 0)
    axis = {(16, 0), (-16, 0), (0, 16), (0, -16)}
    diagonal = {(16, 16), (-16, 16), (16, -16), (-16, -16)}
    assert axis | diagonal == set(probes[1:9])
    assert {(64, 0), (-64, 0), (0, 64), (0, -64)} == set(probes[9:])


def test_the_corridor_boss_first_leg_steps_to_the_ide_north_house():
    # Owner 2026-11-16: from イデ！ the direct march to the moving boss is
    # blocked by the cliffs. The egg-repair house north of イデ！ (the heart on
    # the map; chapter 9 has two and only the northern one reaches the boss)
    # is the first leg; the re-armed second leg goes around the cliff.
    mem = {'chapter': 9}
    waypoint = chart.CH9_BOSS_WAYPOINT
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == waypoint
    # The order's relaunch counter no longer short-cuts the first leg: the
    # second leg belongs to the pursuit (ch9 2026-11-17, generals that took the
    # direct leg sat in the pocket beside イデ！).
    mem['boss_relaunch'] = {'A:x:M1': 1}
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == waypoint


def test_the_whitehouse_boss_orders_aim_directly_at_the_boss_cell():
    # Owner 2026-12-09: chapter 10's White House has no south-gate two-hop.
    # Direct entry works from the three legal source castles, so the castle
    # order keeps the ordinary probe rotation (center first) and the RECALL /
    # PURSUIT redirects use the same direct boss aim.
    mem = {'chapter': 10}
    boss = tuple(chart.castles(10)['ボス'])
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == boss
    mem['boss_step_probe'] = {'A:x:M1': 1}
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == (boss[0] + 16, boss[1])
    assert N.boss_probe_cell(mem, 'ボス', 'RECALL') == boss
    assert N.boss_probe_cell(mem, 'ボス', 'PURSUIT') == boss
    assert chart.CH10_BOSS_WAYPOINT not in {
        N.boss_probe_cell(mem, 'ボス', 'A:x:M1'),
        N.boss_probe_cell(mem, 'ボス', 'RECALL'),
        N.boss_probe_cell(mem, 'ボス', 'PURSUIT'),
    }


def test_pursuit_pseudo_step_aims_the_boss_like_a_camp_redirect():
    # ch9 2026-11-17: the pursuit re-aims a camped boss-bound general, a second
    # leg. Its pseudo-step PURSUIT fell through to the first-leg waypoint, so
    # the Y jump closed y_jump_failed (residual [13, 14]) three times.
    mem = {'chapter': 9}
    waypoint = chart.CH9_BOSS_WAYPOINT
    assert N.boss_probe_cell(mem, 'ボス', 'PURSUIT') != waypoint
    assert N.boss_probe_cell(mem, 'ボス', 'PURSUIT') == N.boss_probe_cell(mem, 'ボス', 'RECALL')
    assert N.boss_probe_cell(mem, 'ボス', 'A:x:M1') == waypoint
