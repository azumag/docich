"""A boss candidate that admitted an army is kept for the rest of the chapter.

Without it every new wave and every relaunch moved to another candidate, and the
armies that missed camped around the boss castle.
"""
import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.os_layer import navigation as N
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import orders as O
from docich.hanjuku.strategy import replan

GENERAL = 'ブリオッシュ'
STEP = 'A:x:M1'
MESSAGE = f'{GENERAL}しょうぐんがボスじょうにせめこんだ!!'
BOSS6 = chart.castles(6)['ボス']


def order(step=STEP):
    return {'step': step, 'general': GENERAL, 'source': 'アルマムーン',
            'target': 'ボス', 'cards': [], 'after': None}


def sortie(probe=2, general=GENERAL, tick=4800):
    return {'general': general, 'source': 'アルマムーン', 'target': 'ボス',
            'status': 'en_route', 'tick': tick, 'aimed_probe': probe}


def memory(*, sorties=None, **extra):
    return {'chapter': 6, 'tick': 5000, '_records': [],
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
    assert enter(mem) == [policy.pad('a')]
    assert mem['boss_probe_confirmed'] == probe
    [row] = records(mem, 'boss_probe_confirmed')
    cell = list(chart.boss_probe_cell(6, 'ボス', probe))
    assert row['observed_metric'] == {'probe_index': probe, 'cell': cell}


def test_the_retired_attempt_that_enters_supplies_its_own_candidate():
    other = sortie(5, general='ヘルメス', tick=4900)
    mem = memory(sorties={STEP: other},
                 retired_sorties={STEP: [{**sortie(2), 'status': 'overdue'}]})
    enter(mem)
    assert (_world(mem).get('sorties') or {})[STEP]['general'] == GENERAL
    assert mem['boss_probe_confirmed'] == 2


def test_new_orders_and_relaunches_keep_the_fixed_candidate():
    fixed = chart.boss_probe_cell(6, 'ボス', 2)
    mem = {'chapter': 6, 'tick': 1, '_records': [], 'boss_probe_confirmed': 2,
           'boss_probe_rotation': {'6': 5}}
    replan._adopt_plan(mem, {'source': 'mechanical', 'orders': [order('M9')]}, 'abcd1234')
    assert mem['boss_step_probe'] == {'A:abcd1234:M9': 2}
    assert mem['boss_probe_rotation'] == {'6': 5}
    for step in ('A:abcd1234:M9', STEP, 'RECALL', 'PURSUIT'):
        assert N.boss_probe_cell(mem, 'ボス', step) == fixed

    tick = 100000
    mem = {'chapter': 6, 'tick': tick, '_records': [], 'boss_probe_confirmed': 2,
           'orders': {STEP: 'launched'},
           'sorties': {STEP: sortie(2, tick=tick - O.MARCH_ARRIVAL_CAP - 1)},
           'launched_orders': {}, 'boss_step_probe': {STEP: 2},
           'boss_relaunch': {STEP: O.BOSS_RELAUNCH_LIMIT - 1}}
    O._relaunch_overdue_boss(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert mem['boss_step_probe'][STEP] == 2
    assert mem['boss_relaunch'][STEP] == O.BOSS_RELAUNCH_LIMIT   # not reset
    assert not records(mem, 'boss_cell_probe_shift')

    # The next miss runs into the ordinary limit instead of shifting again.
    _plan_region(mem)['orders'][STEP] = 'launched'
    _world(mem)['sorties'] = {STEP: sortie(2, tick=tick - O.MARCH_ARRIVAL_CAP - 1)}
    O._relaunch_overdue_boss(mem)
    assert records(mem, 'boss_relaunch_exhausted')
    assert _plan_region(mem)['orders'][STEP] == 'launched'


def test_an_ambiguous_entry_fixes_nothing():
    second = 'A:x:M2'
    mem = memory(sorties={STEP: sortie(2), second: sortie(3)})
    assert enter(mem) == [policy.pad('a')]
    assert records(mem, 'attack_observed')
    assert 'boss_probe_confirmed' not in mem


def test_a_released_entry_hold_fixes_nothing():
    mem = memory(sorties={},
                 boss_entry_hold={'text': MESSAGE, 'n': battle_flow.BOSS_ENTRY_HOLD_LIMIT - 1})
    assert enter(mem) == [policy.pad('a')]
    [row] = records(mem, 'attack_observed')
    assert row['deviation_reason'] == 'boss_entry_hold_released'
    assert 'boss_probe_confirmed' not in mem


def test_an_unfixed_chapter_keeps_rotating():
    mem = {'chapter': 10, 'tick': 1, '_records': []}
    replan._adopt_plan(mem, {'source': 'mechanical',
                             'orders': [order('M1'), order('M2'), order('M3')]}, 'abcd1234')
    assert sorted(mem['boss_step_probe'].values()) == [0, 1, 2]
