"""A boss candidate that admitted an army is kept for the rest of the chapter.

Without it every new wave and every relaunch moved to another candidate, and the
armies that missed camped around the boss castle.
"""
import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import map as map_flow
from docich.hanjuku.os_layer import navigation as N
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.state.regions import plan as _plan_region, world as _world, flow as _flow
from docich.hanjuku.strategy import orders as O
from docich.hanjuku.strategy import replan

GENERAL = 'ブリオッシュ'
STEP = 'A:x:M1'
MESSAGE = f'{GENERAL}しょうぐんがボスじょうにせめこんだ!!'
BOSS7 = chart.castles(7)['ボス']


def order(step=STEP):
    return {'step': step, 'general': GENERAL, 'source': 'アルマムーン',
            'target': 'ボス', 'cards': [], 'after': None}


def sortie(probe=2, general=GENERAL, tick=4800):
    cell = chart.boss_probe_cell(7, 'ボス', probe)
    return {'general': general, 'source': 'アルマムーン', 'target': 'ボス',
            'status': 'en_route', 'tick': tick, 'aimed_probe': probe,
            'aimed_probe_cell': list(cell)}


def memory(*, sorties=None, **extra):
    return {'chapter': 7, 'tick': 5000, '_records': [],
            'chart_plan': {'orders': [order()]},
            'sorties': {STEP: sortie()} if sorties is None else sorties,
            **extra}


def enter(mem):
    screen = Screen(lines=[], hand=None, text=MESSAGE, kind='boss_attack_started')
    return policy.message_step(screen, mem)


def records(mem, decision):
    return [r for r in mem['_records'] if r['decision'] == decision]


@pytest.mark.parametrize('probe', [0, 2])
def test_a_matched_entry_fixes_the_candidate_of_that_sortie(probe):
    mem = memory(sorties={STEP: sortie(probe)})
    assert enter(mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert mem['boss_probe_confirmed'] == probe
    [row] = records(mem, 'boss_probe_confirmed')
    cell = list(chart.boss_probe_cell(7, 'ボス', probe))
    assert row['observed_metric'] == {'probe_index': probe, 'cell': cell}


def test_a_new_fix_starts_with_no_confirmed_probe_misses():
    mem = memory(sorties={STEP: sortie(2)}, boss_probe_confirmed_misses=1)
    enter(mem)
    assert mem['boss_probe_confirmed'] == 2
    assert 'boss_probe_confirmed_misses' not in mem


def test_the_retired_attempt_that_enters_supplies_its_own_candidate():
    other = sortie(5, general='ヘルメス', tick=4900)
    mem = memory(sorties={STEP: other},
                 retired_sorties={STEP: [{**sortie(2), 'status': 'overdue'}]})
    enter(mem)
    assert (_world(mem).get('sorties') or {})[STEP]['general'] == GENERAL
    assert mem['boss_probe_confirmed'] == 2


def test_new_orders_keep_the_fixed_candidate_until_it_misses_twice():
    fixed = chart.boss_probe_cell(7, 'ボス', 2)
    mem = {'chapter': 7, 'tick': 1, '_records': [], 'boss_probe_confirmed': 2,
           'boss_probe_rotation': {'7': 5}}
    replan._adopt_plan(mem, {'source': 'mechanical', 'orders': [order('M9')]}, 'abcd1234')
    assert mem['boss_step_probe'] == {'A:abcd1234:M9': 2}
    assert mem['boss_probe_rotation'] == {'7': 5}
    for step in ('A:abcd1234:M9', STEP, 'RECALL', 'PURSUIT'):
        assert N.boss_probe_cell(mem, 'ボス', step) == fixed

    tick = 100000
    mem = {'chapter': 7, 'tick': tick, '_records': [], 'boss_probe_confirmed': 2,
           'orders': {STEP: 'launched'},
           'sorties': {STEP: sortie(2, tick=tick - O.MARCH_ARRIVAL_CAP - 1)},
           'launched_orders': {}, 'boss_step_probe': {STEP: 2},
           'boss_relaunch': {STEP: O.BOSS_RELAUNCH_LIMIT - 1}}
    O._relaunch_overdue_boss(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert mem['boss_step_probe'][STEP] == 2
    assert mem['boss_relaunch'][STEP] == O.BOSS_RELAUNCH_LIMIT   # not reset
    assert mem['boss_probe_confirmed_misses'] == 1
    assert not records(mem, 'boss_cell_probe_shift')

    # A second miss is evidence that the entry pinned a cell the march only
    # crossed on the way there (#7005). The pin is dropped before shifting, so
    # this step resumes the candidate rotation instead of camping forever.
    _plan_region(mem)['orders'][STEP] = 'launched'
    _world(mem)['sorties'] = {STEP: sortie(2, tick=tick - O.MARCH_ARRIVAL_CAP - 1)}
    O._relaunch_overdue_boss(mem)
    assert 'boss_probe_confirmed' not in mem
    assert 'boss_probe_confirmed_cell' not in mem
    assert 'boss_probe_confirmed_misses' not in mem
    [unfixed] = records(mem, 'boss_probe_confirmed_unfixed')
    assert unfixed['observed_metric']['probe_index'] == 2
    assert unfixed['observed_metric']['overdues'] == 2
    assert mem['boss_step_probe'][STEP] == 3
    assert mem['boss_relaunch'][STEP] == 1
    assert records(mem, 'boss_cell_probe_shift')
    assert not records(mem, 'boss_relaunch_exhausted')
    assert _plan_region(mem)['orders'][STEP] == 'pending'


def test_a_parallel_miss_on_another_candidate_does_not_unpin_the_fixed_cell():
    fixed = chart.boss_probe_cell(7, 'ボス', 2)
    tick = 100000
    mem = {'chapter': 7, 'tick': tick, '_records': [], 'boss_probe_confirmed': 2,
           'boss_probe_confirmed_cell': list(fixed),
           'orders': {STEP: 'launched'},
           'sorties': {STEP: sortie(5, tick=tick - O.MARCH_ARRIVAL_CAP - 1)},
           'launched_orders': {}, 'boss_step_probe': {STEP: 5},
           'boss_relaunch': {}}
    O._relaunch_overdue_boss(mem)
    assert mem['boss_probe_confirmed'] == 2
    assert mem['boss_probe_confirmed_cell'] == list(fixed)
    assert 'boss_probe_confirmed_misses' not in mem
    assert not records(mem, 'boss_probe_confirmed_unfixed')
    assert not records(mem, 'boss_cell_probe_shift')


def test_the_fixed_boss_cell_does_not_redirect_a_camp_recall_home():
    fixed = chart.boss_probe_cell(7, 'ボス', 2)
    home = chart.castles(7)['アルマムーン']
    mem = {'chapter': 7, 'tick': 1, '_records': [], 'boss_probe_confirmed': 2,
           'boss_probe_confirmed_cell': list(fixed)}
    assert fixed != home
    assert N.boss_probe_cell(mem, 'ボス', 'RECALL') == fixed
    assert N.boss_probe_cell(mem, 'アルマムーン', 'RECALL') == home


def test_an_ambiguous_entry_fixes_nothing():
    second = 'A:x:M2'
    mem = memory(sorties={STEP: sortie(2), second: sortie(3)})
    assert enter(mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert records(mem, 'attack_observed')
    assert 'boss_probe_confirmed' not in mem


def test_a_released_entry_hold_fixes_nothing():
    mem = memory(sorties={},
                 boss_entry_hold={'text': MESSAGE, 'n': battle_flow.BOSS_ENTRY_HOLD_LIMIT - 1})
    assert enter(mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    [row] = records(mem, 'attack_observed')
    assert row['deviation_reason'] == 'boss_entry_hold_released'
    assert 'boss_probe_confirmed' not in mem


def test_an_unfixed_chapter_keeps_rotating():
    mem = {'chapter': 10, 'tick': 1, '_records': []}
    replan._adopt_plan(mem, {'source': 'mechanical',
                             'orders': [order('M1'), order('M2'), order('M3')]}, 'abcd1234')
    assert sorted(mem['boss_step_probe'].values()) == [0, 1, 2]



def test_the_fixed_cell_is_absolute_when_the_boss_measurement_moves():
    probe = 2
    aimed = chart.boss_probe_cell(7, 'ボス', probe)
    mem = memory(sorties={STEP: sortie(probe)})
    enter(mem)
    assert mem['boss_probe_confirmed_cell'] == list(aimed)

    moved = (aimed[0] + 128, aimed[1] + 64)
    chart.set_boss_cell(7, moved)
    try:
        assert chart.castles(7)['ボス'] == moved
        assert N.boss_probe_cell(mem, 'ボス', STEP) == aimed
    finally:
        chart.set_boss_cell(7, None)


def test_a_later_parallel_entry_does_not_replace_the_first_fix():
    fixed = chart.boss_probe_cell(7, 'ボス', 2)
    mem = memory(sorties={STEP: sortie(5)},
                 boss_probe_confirmed=2,
                 boss_probe_confirmed_cell=list(fixed))
    enter(mem)
    assert mem['boss_probe_confirmed'] == 2
    assert mem['boss_probe_confirmed_cell'] == list(fixed)


def test_the_newest_retired_attempt_of_the_same_general_supplies_its_candidate():
    older = {**sortie(2, tick=4800), 'status': 'overdue'}
    newer = {**sortie(5, tick=4900), 'status': 'overdue'}
    other = sortie(7, general='ヘルメス', tick=4950)
    mem = memory(sorties={STEP: other},
                 retired_sorties={STEP: [older, newer]})
    enter(mem)
    current = (_world(mem).get('sorties') or {})[STEP]
    assert current is newer
    assert current['aimed_probe'] == 5
    assert mem['boss_probe_confirmed'] == 5
    assert mem['boss_probe_confirmed_cell'] == list(chart.boss_probe_cell(7, 'ボス', 5))


def test_the_departure_record_keeps_the_exact_picker_cell():
    exact = (BOSS7[0] + 24, BOSS7[1] - 8)
    fields = map_flow._aimed_probe({'chapter': 7, 'boss_step_probe': {STEP: 2}},
                                   'ボス', STEP, exact)
    assert fields == {'aimed_probe': 2, 'aimed_probe_cell': list(exact)}


def test_an_interrupted_departure_keeps_the_request_exact_cell():
    exact = (BOSS7[0] + 24, BOSS7[1] - 8)
    mem = memory(sorties={},
                 active=STEP,
                 orders={STEP: 'pending'},
                 order_context={STEP: {'actual_general': GENERAL}},
                 sortie_attempt={'step': STEP, 'target_seen': True})
    snapshot = {'step': STEP, 'general': GENERAL, 'source': 'アルマムーン',
                'target': 'ボス', 'cards': [], 'after': None,
                'aimed_probe_cell': list(exact)}
    _flow(mem)['departure_request'] = {
        'step': STEP, 'target': 'ボス', 'general': GENERAL, 'source': 'アルマムーン',
        'context': {'actual_general': GENERAL}, 'snapshot': snapshot,
        'requested_tick': 4999, 'status': 'requested', 'resends': 0}
    screen = Screen(lines=[], hand=None, text='', kind='battle')
    policy.observe_sortie_transition(screen, mem, 'map_target')
    assert _world(mem)['sorties'][STEP]['aimed_probe_cell'] == list(exact)


# Production g1639 2026-12-15 (v2007): a chapter-12 pin stored while the
# chapter still probed kept every boss wave on the camp west of the temple.
CH12_STALE_PIN = {'boss_probe_confirmed': 2, 'boss_probe_confirmed_cell': [482, 253],
                  'boss_step_probe': {STEP: 2}, 'boss_probe_rotation': {'12': 12}}


def test_a_stale_chapter_12_pin_no_longer_steers_boss_waves():
    mem = {'chapter': 12, 'tick': 1, '_records': [], **CH12_STALE_PIN}
    assert chart.confirmed_boss_probe(mem) is None
    assert chart.confirmed_boss_probe_cell(mem) is None
    assert N.boss_probe_cell(mem, 'ボス', STEP) == (504, 272)
    assert map_flow._aimed_probe(mem, 'ボス', STEP) == {}
    # The same stored pin still governs a chapter that probes.
    assert chart.confirmed_boss_probe_cell({**mem, 'chapter': 7}) == (482, 253)


def test_a_chapter_12_entry_by_an_old_probed_wave_pins_nothing():
    old = {'general': GENERAL, 'source': 'ヘリオポリス', 'target': 'ボス',
           'status': 'en_route', 'tick': 4800, 'aimed_probe': 2,
           'aimed_probe_cell': [482, 253]}
    mem = {**memory(sorties={STEP: old}), 'chapter': 12}
    enter(mem)
    assert 'boss_probe_confirmed' not in mem
    assert not records(mem, 'boss_probe_confirmed')


# Chapter 6 fixed its cell at the building anchor (824, 184) in v2066/v2067;
# a pin stored while the chapter still probed must not outlive the list.
CH6_STALE_PIN = {'boss_probe_confirmed': 2, 'boss_probe_confirmed_cell': [482, 253],
                 'boss_step_probe': {STEP: 2}, 'boss_probe_rotation': {'6': 12}}


def test_a_stale_chapter_6_pin_no_longer_steers_boss_waves():
    mem = {'chapter': 6, 'tick': 1, '_records': [], **CH6_STALE_PIN}
    assert chart.confirmed_boss_probe(mem) is None
    assert chart.confirmed_boss_probe_cell(mem) is None
    # Departures and the boss_move recall resolve through the same aim
    # helpers, so both land on the fixed measured-entry cell.
    assert N.boss_probe_cell(mem, 'ボス', STEP) == (824, 184)
    assert map_flow._aimed_probe(mem, 'ボス', STEP) == {}
    # The same stored pin still governs a chapter that probes.
    assert chart.confirmed_boss_probe_cell({**mem, 'chapter': 7}) == (482, 253)


def test_a_chapter_6_entry_by_an_old_probed_wave_pins_nothing():
    old = {'general': GENERAL, 'source': 'アルマムーン', 'target': 'ボス',
           'status': 'en_route', 'tick': 4800, 'aimed_probe': 2,
           'aimed_probe_cell': [482, 253]}
    mem = {**memory(sorties={STEP: old}), 'chapter': 6}
    enter(mem)
    assert 'boss_probe_confirmed' not in mem
    assert not records(mem, 'boss_probe_confirmed')
