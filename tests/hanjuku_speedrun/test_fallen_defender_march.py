"""A general who falls defending the castle he walked to is not marching (v2560).

g2025 2027-01-01, chapter 9: バタール left ナッテ for シマウ at 07:04:32, fell in
its defence at 07:10:54 and the castle was lost. His march stayed open until
``sortie_move_overdue_settled`` at 07:25:55.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as _policy  # noqa: F401  (installs the guards)
from docich.hanjuku_speedrun.hanjuku.flows import battle as B
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

STEP, OTHER = 'I:c9:ナッテ>シマウ:2', 'I:c9:ナッテ>シマウ:3'


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _march(general):
    return {'general': general, 'source': 'ナッテ', 'target': 'シマウ', 'purpose': 'move',
            'status': 'en_route', 'tick': 40010, 'launch_confirmed': True}


def _mem(ally_hp=0, enemy_hp=40):
    return {'chapter': 9, 'tick': 40400, 'month': '6-5', '_records': [],
            'captured': ['ハヤク', 'タオ', 'サヌト', 'オシロガ', 'ドンドン', 'オオキク', 'ナッテ', 'シマウ'],
            'world': {'garrison': {'シマウ': ['バタール']},
                      'garrison_inbound': {'シマウ': {'バタール': [40300, 41000], 'ココット': [40300, 41000]}},
                      'sorties': {STEP: _march('バタール'), OTHER: _march('ココット')},
                      'launched_orders': {STEP: {'step': STEP}, OTHER: {'step': OTHER}}},
            'plan': {'orders': {STEP: 'launched', OTHER: 'launched'}},
            'rta_marches': {'バタール': {'target': 'シマウ', 'due': 40300},
                            'ココット': {'target': 'シマウ', 'due': 40300}},
            'battle': {'ally': 'バタール', 'enemy': 'エシャロット', 'castle': 'シマウ', 'side': 'defense',
                       'step': None, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp, 'away': 1}}


def _end(mem, **how):
    B.battle_end(mem, 'map', **how)
    rta_chart.observe(mem, list(mem['_records']))
    return [r for r in mem['_records'] if r['decision'] == 'sortie_defender_settled']


@pytest.mark.parametrize('how', [{}, {'defense_continues': True}])
def test_the_fallen_defender_stops_marching(how):
    mem = _mem()
    rows = _end(mem, **how)
    assert [r['observed_metric']['fell'] for r in rows] == [True]
    assert ('シマウ' in mem['captured']) is bool(how)
    assert list(mem['world']['sorties']) == [OTHER]
    assert list(mem['world']['launched_orders']) == [OTHER]
    assert list(mem['plan']['orders']) == [OTHER]
    assert list(mem['rta_marches']) == ['ココット']
    assert 'バタール' not in (mem['world']['garrison_inbound'].get('シマウ') or {})


def test_an_unconfirmed_departure_leaves_no_launch_latch():
    mem = _mem()
    mem['world']['sorties'][STEP].update(status='launched_unconfirmed', departure_input_sent=True)
    mem['plan'].update(active=STEP)
    mem['sortie_launch_pending'] = STEP
    mem['flow'] = {'launch_probe': {STEP: {'tick': 40390}, OTHER: {'tick': 40390}}}
    assert len(_end(mem)) == 1
    assert mem['plan']['active'] is None
    assert 'sortie_launch_pending' not in mem
    assert list(mem['flow']['launch_probe']) == [OTHER]


def test_a_defence_whose_end_was_not_read_keeps_the_march():
    mem = _mem(ally_hp=12)
    assert not _end(mem)
    assert STEP in mem['world']['sorties']


def test_the_winner_is_settled_as_before():
    mem = _mem(ally_hp=12, enemy_hp=0)
    rows = _end(mem)
    assert len(rows) == 1 and 'fell' not in rows[0]['observed_metric']
    assert STEP not in mem['world']['sorties']


def _road(purpose='move', **battle):
    """パプリカ, sent to our own メガパタ, meets ヘラ with no message on screen (g2059, v2587)."""
    mem = _mem()
    mem['world']['garrison'] = {'ナッテ': ['バタール', 'どうし']}              # the launch was not confirmed yet
    mem['plan']['general_override'] = {STEP: 'バタール'}
    mem['world']['sorties'][STEP]['purpose'] = purpose
    mem['battle'].update({'castle': None, 'side': None, 'context': 'unclassified', **battle})
    B.battle_end(mem, 'map')
    return mem, [r['decision'] for r in mem['_records']]


def test_a_mover_who_falls_where_nobody_named_a_castle_stops_marching():
    mem, decisions = _road()
    assert decisions.count('sortie_fallen_settled') == 1
    assert list(mem['world']['sorties']) == [OTHER]
    assert list(mem['world']['launched_orders']) == [OTHER]
    assert mem['plan']['orders'] == {STEP: 'failed', OTHER: 'launched'}     # reopened, it would name him again
    assert STEP not in (mem['plan'].get('general_override') or {})
    assert 'バタール' not in mem['world']['garrison']['ナッテ'] and 'バタール' in mem['world']['general_location_unknown']
    assert list(mem['rta_marches']) == ['ココット']
    assert 'シマウ' in mem['captured']


@pytest.mark.parametrize('battle', [{'ally_hp': 12, 'enemy_hp': 0}, {'ally_hp': 12}, {'event_duel': True},
                                    {'enemy': 'だいじん'}, {'purpose': 'attack'}])
def test_any_other_end_leaves_the_march_to_its_own_rules(battle):
    mem, decisions = _road(**battle)
    assert 'sortie_fallen_settled' not in decisions
    assert STEP in mem['world']['sorties']


def test_the_road_battle_of_an_own_castle_move_is_not_bound():
    """The gap this closes: with a bound step ``sortie_road_defeat`` ends the march."""
    from docich.hanjuku_speedrun.hanjuku.judgment.battle import _battle_context
    mem = _mem()
    assert _battle_context({**mem, 'battle': None}, 'バタール')['step'] is None
