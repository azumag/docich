"""A general who falls defending the castle he was about to leave is not marching.

g2025 chapter 8 2027-01-01 05:20:11: コリアンダー's sortie from いちじょうだに was
approved, the castle was attacked while the destination was still open, and he
fell in its defence at 05:21:37. The picker closed a second later without a
sent departure, and he counted as marching until the march limit at 05:36:33.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import battle as B
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan, sorties as _sorties
from .test_hanjuku_departure_request import request, sent
from .test_hanjuku_execution_binding import confirm, memory

FIELD = Screen([], None, '', kind='map')
STEP = '1-A3'


@pytest.fixture(autouse=True)
def measured_chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_SPEEDRUN_CHART', '1')    # the binding helpers read its orders


def close_picker(mem, kind='map'):
    p.observe_sortie_transition(Screen([], None, '', kind=kind), mem, 'map_target')


def defence(mem, ally='ゼウス', castle='カストーラ', ally_hp=0, enemy_hp=39):
    mem.setdefault('captured', [castle])
    mem['battle'] = {'ally': ally, 'enemy': 'ブラマンジェ', 'castle': castle, 'side': 'defense',
                     'step': None, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp, 'away': 1}
    B.battle_end(mem, 'map')


def settled(mem):
    return [r for r in mem['_records'] if r['decision'] == 'sortie_fell_at_source']


def test_he_fell_before_the_picker_closed():
    mem = memory(); confirm(mem)
    defence(mem)
    close_picker(mem)
    assert len(settled(mem)) == 1
    assert STEP not in _sorties(mem)
    assert _plan(mem)['orders'][STEP] == 'failed'
    assert _plan(mem)['active'] is None
    assert 'sortie_attempt' not in _flow(mem)
    assert 'ゼウス' not in p._en_route(mem)[0]


def test_he_fell_after_the_picker_closed_into_the_battle():
    mem = memory(); confirm(mem)
    close_picker(mem, 'defense_started')
    assert _sorties(mem)[STEP]['status'] == 'launched_unconfirmed'
    defence(mem)
    assert len(settled(mem)) == 1
    assert STEP not in _sorties(mem)
    assert _plan(mem)['orders'][STEP] == 'failed'
    assert 'sortie_attempt' not in _flow(mem)
    assert 'ゼウス' not in p._en_route(mem)[0]


@pytest.mark.parametrize('first', ['defence', 'picker'])
def test_another_general_may_take_the_same_order_at_once(first):
    mem = memory(); confirm(mem)
    if first == 'defence':
        defence(mem)
        close_picker(mem)
    else:
        close_picker(mem, 'defense_started')
        defence(mem)
    assert len(settled(mem)) == 1
    assert not mem.get('failed_local_step')


@pytest.mark.parametrize('first', ['defence', 'picker'])
@pytest.mark.parametrize('fight', [
    {'ally': 'ヴィーナス'},                    # another resident fell
    {'castle': 'アルマムーン'},                # somewhere else
    {'ally_hp': 12, 'enemy_hp': 0},           # he won
])
def test_any_other_fight_keeps_the_unconfirmed_departure(fight, first):
    mem = memory(); confirm(mem)
    if first == 'defence':
        defence(mem, **fight)
        close_picker(mem)
    else:
        close_picker(mem, 'defense_started')
        defence(mem, **fight)
    assert not settled(mem)
    assert _sorties(mem)[STEP]['status'] == 'launched_unconfirmed'


def test_a_sent_departure_is_still_tracked():
    mem = memory(); confirm(mem)
    req = request(mem)
    req['request_trace'] = {'game': 'hanjuku-speedrun', 'runtime_id': 'test-runtime',
                            'generation': 741, 'lease_id': 'test-lease',
                            'decision_id': 'test-runtime:741:20',
                            'frame_sha256': 'f' * 64, 'planned_at': 1.0}
    sent(mem, 1)
    close_picker(mem, 'text')
    defence(mem)
    assert not settled(mem)
    assert _sorties(mem)[STEP]['status'] == 'launched_unconfirmed'


def test_an_old_defeat_does_not_cancel_a_later_sortie():
    mem = memory(); confirm(mem)
    defence(mem)
    mem['tick'] += 31
    close_picker(mem)
    assert not settled(mem)
    assert _sorties(mem)[STEP]['status'] == 'launched_unconfirmed'
