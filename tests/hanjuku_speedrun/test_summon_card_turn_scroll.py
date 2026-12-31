"""Downs spent in one command box do not count in the next (g2025 2026-12-31 18:53:12)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as B
from docich.hanjuku_speedrun.hanjuku.os_layer.phase import classify
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen, parse
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _frame(name):
    return read_png(FRAMES / f'g2025-summon-{name}.png').resized()


def _battle(**over):
    return {'ally': 'ココット', 'enemy': 'にせヒーロー', 'castle': 'ボス', 'side': 'attack', 'step': 'x',
            'ally_hp': 24, 'enemy_hp': 90, 'summon_scene': True,
            'planned_cards': ['ゼンマイン', 'クースカン', 'イッテツーン'],
            'summon_card_scroll': 3, **over}


def _next_box(battle):
    frame = _frame('next-turn-box')
    mem = {'chapter': 2, 'tick': 100, '_records': [], 'egg_action': 'attack', 'battle': battle}
    B.egg_battle_step(parse(frame, phase=classify(frame)), mem)
    return [r['decision'] for r in mem['_records']]


def test_the_real_dialogue_frees_the_next_box():
    state = {'policy': {'chapter': 2, 'battle': _battle(
        summon_card_exhausted_tick=5, summon_card_scroll_out=True, summon_card_recenter=2, summon_card_rearms=1)}}
    for _ in range(2):
        _, state = decide(_frame('turn-dialogue'), state)
    battle = state['policy']['battle']
    for key in ('summon_card_scroll', 'summon_card_exhausted_tick', 'summon_card_scroll_out', 'summon_card_recenter'):
        assert key not in battle
    assert battle['summon_card_rearms'] == 1      # the battle-wide bound stays


def test_the_next_real_box_starts_moving_only_with_a_fresh_count():
    assert 'battle_summon_card_exhausted' in _next_box(_battle())
    fresh = _battle()
    fresh.pop('summon_card_scroll')
    decisions = _next_box(fresh)
    assert 'battle_summon_card_exhausted' not in decisions
    assert {'battle_summon_card_run', 'battle_summon_card_scroll'} & set(decisions)


@pytest.mark.parametrize('kind,text,over', [
    ('egg_battle_menu', 'こうげきもうこうげきたまごをつかう', {}),
    ('unknown', '', {}),
    ('text', '', {}),
    ('text', 'ココットの こうげき', {}),
    ('text', 'クースカン', {'card_flow': {'stage': 'list'}}),
])
def test_an_open_box_keeps_its_count(kind, text, over):
    mem = {'battle': _battle(**over)}
    for _ in range(3):
        B.note_summon_turn_dialogue(Screen([], None, text, kind=kind), mem)
    assert mem['battle']['summon_card_scroll'] == 3


def test_one_dialogue_frame_is_not_enough():
    mem = {'battle': _battle()}
    B.note_summon_turn_dialogue(Screen([], None, 'しろまどうしは あやまった', kind='text'), mem)
    assert mem['battle']['summon_card_scroll'] == 3
