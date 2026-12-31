"""Downs spent in one command box do not count in the next (g2025 2026-12-31 18:53:12)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as B
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _frame(name):
    return read_png(FRAMES / f'g2025-summon-{name}.png').resized()


def _battle(**over):
    return {'ally': 'ココット', 'enemy': 'にせヒーロー', 'castle': 'ボス', 'side': 'attack', 'step': 'x',
            'ally_hp': 24, 'enemy_hp': 90, 'summon_scene': True, 'ally_egg_lost': True,
            'planned_cards': ['ゼンマイン', 'クースカン', 'イッテツーン'],
            'summon_card_scroll': 3, **over}


def _play(battle, *names):
    """Real frames in order; returns the last decisions, input and battle record."""
    state, actions = {'policy': {'chapter': 2, 'battle': battle}}, None
    for name in names:
        actions, state = decide(_frame(name), state)
    return [r['decision'] for r in state['_records']], actions, state['policy']['battle']


def test_the_real_dialogue_frees_the_next_box():
    turn = ('turn-dialogue', 'turn-dialogue', 'next-turn-box')
    # Without the dialogue the box is the same one, and its downs are spent.
    decisions, actions, _ = _play(_battle(), 'next-turn-box')
    assert 'battle_summon_card_exhausted' in decisions and actions == []
    decisions, actions, battle = _play(_battle(), *turn)
    assert 'battle_summon_card_exhausted' not in decisions
    assert {'battle_summon_card_run', 'battle_summon_card_scroll'} & set(decisions)
    assert actions[0]['buttons'] == ['down']
    assert not battle.get('summon_card_rearms')       # the row had been found: no re-arm is spent


def test_a_box_that_ran_out_still_reaches_the_battle_wide_bound():
    mem = {'battle': _battle()}
    for rearms in (1, 2, 2):
        mem['battle'].update(summon_card_scroll=3, summon_card_scroll_out=True, summon_card_exhausted_tick=5)
        for _ in range(2):
            B.note_summon_turn_dialogue(Screen([], None, 'しろまどうしは あやまった', kind='text'), mem)
        assert mem['battle']['summon_card_rearms'] == rearms
        for key in ('summon_card_scroll', 'summon_card_scroll_out', 'summon_card_exhausted_tick'):
            assert key not in mem['battle']


def test_a_missing_row_is_given_up_and_never_scrolled_again():
    """The bound is reached on a real box, and later dialogue does not reopen it."""
    spent = _battle(summon_card_rearms=2, summon_card_exhausted_tick=0)
    decisions, _, battle = _play(spent, 'next-turn-box')
    assert 'battle_summon_card_reveal_failed' in decisions
    assert battle['summon_card_reveal_failed'] is True
    decisions, _, battle = _play(battle, 'turn-dialogue', 'turn-dialogue', 'next-turn-box')
    assert battle['summon_card_reveal_failed'] is True and battle['summon_card_scroll'] == 3
    assert not {'battle_summon_card_run', 'battle_summon_card_scroll', 'battle_summon_card_open',
                'battle_summon_card_exhausted'} & set(decisions)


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
