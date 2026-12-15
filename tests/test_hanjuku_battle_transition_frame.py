"""#6972: visual evidence for unknown/dark frames inside a battle."""

from docich.hanjuku.orchestrator import decide, _note_battle_transition_frame
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_screen import Screen


def solid(rgb=(0, 0, 0)):
    return Frame(256, 224, bytes(rgb) * (256 * 224))


def battle_memory():
    return {'chapter': 4, 'tick': 100, 'captured': [], '_records': [],
            'battle': {'enemy': 'バーミセリ', 'ally': 'ココット', 'enemy_hp': 89,
                       'ally_hp': 24, 'start_enemy_hp': 89, 'start_ally_hp': 24,
                       'castle': 'フヌイヌム', 'side': 'attack', 'step': None,
                       'cards_used': [], 'planned_cards': [],
                       'successor_seen': ['バーミセリ', 'ココット'],
                       'command_open_pending': {'owner': 'retreat'},
                       'card_flow': {'stage': 'menu'}}}


def records(mem, name):
    return [r for r in mem.get('_records', []) if r['decision'] == name]


def test_transition_frame_record_has_visual_and_pending_evidence():
    mem = battle_memory()
    screen = Screen([], None, '', kind='unknown')
    _note_battle_transition_frame(mem, screen, solid(), 'transition')
    [record] = records(mem, 'battle_transition_frame')
    assert (record['ally'], record['enemy'], record['castle'], record['side']) == (
        'ココット', 'バーミセリ', 'フヌイヌム', 'attack')
    metric = record['observed_metric']
    assert metric['dark25'] == 1.0
    assert metric['battle_edge_dark70'] == 1.0
    assert metric['battle_paper_left'] == 0.0
    assert metric['battle_paper_right'] == 0.0
    assert len(metric['frame_sha256_12']) == 12
    assert metric['pending'] == ['successor_seen', 'command_open_pending', 'card_flow:menu']
    assert metric['battle_panel_present'] is False
    assert metric['hand_present'] is False


def test_the_same_transition_episode_is_recorded_once_and_rearms_after_a_clear_frame():
    mem = battle_memory()
    unknown = Screen([], None, '', kind='unknown')
    frame = solid()
    for _ in range(2):
        _note_battle_transition_frame(mem, unknown, frame, 'transition')
    assert len(records(mem, 'battle_transition_frame')) == 1
    _note_battle_transition_frame(mem, Screen([], None, '', kind='battle'), frame, 'battle')
    _note_battle_transition_frame(mem, unknown, frame, 'transition')
    assert len(records(mem, 'battle_transition_frame')) == 2


def test_decide_records_a_black_transition_frame_once_without_taking_input():
    mem = battle_memory()
    mem.pop('_records')
    mem['battle'].pop('command_open_pending')
    mem['battle'].pop('card_flow')
    black = solid()
    actions, state = decide(black, {'policy': mem})
    assert all(action['type'] == 'wait' for action in actions)
    [record] = [r for r in state['_records'] if r['decision'] == 'battle_transition_frame']
    assert record['screen'] == 'unknown' and record['phase'] == 'transition'
    assert record['observed_metric']['dark25'] == 1.0
    assert record['observed_metric']['pending'] == ['successor_seen']
    assert 'successor_seen' not in state['policy']['battle']
    actions2, state2 = decide(black, state)
    assert all(action['type'] == 'wait' for action in actions2)
    assert not [r for r in state2['_records'] if r['decision'] == 'battle_transition_frame']
