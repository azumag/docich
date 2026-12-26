"""The opening duel with だいじん ends when its story goes on (2026-12-26 12:18:45)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


def _duel(**over):
    return {'ally': 'どうし', 'enemy': 'だいじん', 'ally_hp': 0, 'enemy_hp': 11,
            'start_ally_hp': 90, 'start_enemy_hp': 90, 'ally_hp_positive_seen': True, **over}


def _play(cur):
    """The real frames after the last blow: the praise, the fade and the play."""
    state, actions = {'policy': {'chapter': 1, 'battle': cur}}, None
    for number in (1, 2, 3, 4):
        frame = read_png(FRAMES / f'g1874-practice-duel-end-{number}.png').resized()
        actions, state = decide(frame, state)
    return actions, state['policy']


def test_the_real_frames_close_the_record_and_tap_the_story_on():
    actions, mem = _play(_duel())
    assert 'battle' not in mem
    assert not (mem.get('world') or {}).get('defeated')
    assert actions[0]['buttons'] == ['a'] and actions[0]['hold_ms'] < 1000


def test_an_unfinished_duel_stays_open_on_the_same_frames():
    assert 'battle' in _play(_duel(ally_hp=20))[1]


@pytest.mark.parametrize('over,kind,panel,seen', [
    ({'enemy': 'ヘーゼル'}, 'text', False, 3),   # a real fight keeps its own end
    ({'ally': 'ゼウス'}, 'text', False, 3),
    ({}, 'battle', False, 3),
    ({}, 'text', True, 3),
    ({}, 'text', False, 2),
])
def test_other_records_are_left_alone(over, kind, panel, seen):
    mem = {'battle': _duel(text_stale_n=seen, **over)}
    assert battle.close_practice_duel(mem, kind, panel) is False
    assert 'battle' in mem


def test_the_close_is_told_apart_from_the_80_frame_limit():
    mem = {'battle': _duel(text_stale_n=3)}
    assert battle.close_practice_duel(mem, 'unknown', False) is True
    assert mem['_records'][-1]['decision'] == 'practice_duel_closed'
