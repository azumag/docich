"""The boss door trip ends when its picker closes (g2059 2027-01-02 chapter 6, v2596)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.flows import recall as recall_flow
from docich.hanjuku_speedrun.hanjuku_screen import Screen


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def march(general, tick, status='en_route'):
    return {'general': general, 'source': 'アブダレ', 'target': 'ボス', 'purpose': 'attack',
            'status': status, 'tick': tick}


def screen(kind, marker=None):
    shown = Screen([], None, '', kind=kind)
    shown.cursor = shown.marker = marker
    return shown


def sent_on(tick=1000, **fields):
    """ブカティーニ was sent in from the tent while ヴィーナス's sortie was the latest."""
    return {'chapter': 6, 'tick': tick, '_records': [], 'plan': {},
            'world': {'sorties': {'a': march('ブカティーニ', 200), 'b': march('ココット', 300)}},
            'flow': {'sortie_attempt': {'step': 'v', 'confirmation_tick': tick - 20, 'target_seen': True},
                     'recall': {'stage': 'await_dispatch', 'steps': 0, 'goal': 'ボス', 'boss': True,
                                'boss_move': True, 'boss_door': True, 'task_recall': True,
                                'camp_kind': 'dome', 'general': 'ブカティーニ', 'fort_actor': 'ブカティーニ',
                                'target': [143, 126], 'target_cell': [143, 118], 'a_inputs': 1,
                                'requested_tick': tick - 1, 'tent_seen': True, **fields}},
            'boss_door_tries': {'ブカティーニ': tick - 100}}


def decisions(mem):
    return [row['decision'] for row in mem['_records']]


def test_the_next_stopped_march_is_looked_up_on_the_look_after_the_a():
    mem = sent_on()
    assert recall_flow.dispatch_owner_signals(mem) == ['sortie_attempt']
    assert recall_flow.camp_recall_step(screen('map', (140, 120)), mem, None) is None
    assert not recall_flow.recall_state(mem)
    assert decisions(mem) == ['boss_door_sent']
    assert map_flow.boss_door_candidate(mem) == ('b', 'ココット')


@pytest.mark.parametrize('kind, fields', [('map_target', {}), ('map', {'boss_door': False})])
def test_an_open_picker_and_the_other_recalls_still_wait(kind, fields):
    mem = sent_on(**fields)
    assert recall_flow.camp_recall_step(screen(kind, (143, 118)), mem, None) is None
    assert recall_flow.recall_state(mem) and decisions(mem) == []


def test_the_overdue_wait_never_takes_back_another_sortie():
    """13:01:51: アルテミス's picker stood on the same boss and got the B."""
    mem = sent_on(boss_door=False, dispatch_owner_blocked_since=1000, input_sent=True)
    mem['tick'] = 1000 + recall_flow.RECALL_HOLD_TICK_LIMIT
    mem['flow']['sortie_attempt'] = {'step': 'x', 'confirmation_tick': mem['tick'] - 2}
    assert recall_flow.camp_recall_step(screen('map_target', (143, 118)), mem, None) == []
    assert 'camp_recall_preempted' in decisions(mem)


@pytest.mark.parametrize('chapter, opens', [(6, False), (4, True)])
def test_the_older_trip_is_left_to_chapters_without_a_door(monkeypatch, chapter, opens):
    monkeypatch.setattr(map_flow, 'general_jump_candidate', lambda mem: ('v', 'ヴィーナス'))
    mem = {'chapter': chapter, 'tick': 1000, '_records': [], 'plan': {'active': 'x'},
           'world': {'sorties': {'v': march('ヴィーナス', 300, 'overdue')}}}
    map_flow.general_jump_step(screen('map', (140, 120)), mem, None)
    assert ('general_jump' in mem) is opens
