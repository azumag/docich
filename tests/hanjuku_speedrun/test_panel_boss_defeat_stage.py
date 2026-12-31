"""A boss beaten on the panel ends with its defeat play (g2025 2026-12-31 18:17:00)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**over):
    return {'ally': 'ヴィーナス', 'enemy': 'クイーン', 'castle': 'けっかい', 'side': 'attack',
            'ally_hp': 82, 'enemy_hp': 0, 'start_ally_hp': 82, 'start_enemy_hp': 70,
            'ally_hp_positive_seen': True, 'summon_scene': True, **over}


def _play(cur):
    """The real frames after the last blow: black, fade-in, クイーン「…, the play."""
    state, actions = {'policy': {'chapter': 1, 'battle': cur}}, None
    for number in (1, 2, 3, 4):
        frame = read_png(FRAMES / f'g2025-queen-defeat-stage-{number}.png').resized()
        actions, state = decide(frame, state)
    return actions, state['policy']


def test_the_real_frames_settle_the_win_and_tap_the_story_on():
    actions, mem = _play(_fight())
    assert 'battle' not in mem
    assert mem['boss_defeated'] == 1
    assert actions and actions[0]['buttons'] == ['a'] and actions[0]['hold_ms'] < 1000


def test_an_unfinished_fight_stays_open_on_the_same_frames():
    assert 'battle' in _play(_fight(enemy_hp=20))[1]


def _close(cur, *, chapter=1, kind='text', text='クイーン「わたくしと', panel=None, phase='dialogue'):
    mem = {'chapter': chapter, 'tick': 9, '_records': [], 'battle': cur}
    screen = SimpleNamespace(kind=kind, text=text, battle=panel)
    return battle.close_defeated_panel_boss(mem, screen, phase), mem


def test_the_result_is_the_measured_win_not_the_80_frame_limit():
    closed, mem = _close(_fight(text_stale_n=3))
    assert closed is True
    decisions = [r['decision'] for r in mem['_records']]
    assert decisions.index('boss_defeat_stage_closed') < decisions.index('battle_result')
    assert 'battle_stale_text_finished' not in decisions
    result = next(r for r in mem['_records'] if r['decision'] == 'battle_result')
    assert result['outcome'] == 'win'


@pytest.mark.parametrize('over,view', [
    ({'text_stale_n': 2}, {}),
    ({'enemy_hp': 5}, {}),
    ({'ally_hp': 0}, {}),
    ({'ally_hp': None}, {}),
    ({'enemy': 'ヘーゼル'}, {}),
    ({'side': 'defense'}, {}),
    ({}, {'chapter': 4}),
    ({}, {'chapter': 6}),
    ({}, {'kind': 'unknown'}),
    ({}, {'panel': object()}),
    ({}, {'text': 'ヒュドラの こうげき'}),
])
def test_other_records_are_left_alone(over, view):
    closed, mem = _close(_fight(**{'text_stale_n': 3, **over}), **view)
    assert closed is False
    assert 'battle' in mem
