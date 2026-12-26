"""The queen's second card is opened as soon as the first effect ends (2026-12-26, v2340)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import rta_battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
CHAIN = ['ブラッキー', 'クースカン', 'ゼンマイン']


@pytest.fixture(autouse=True)
def carried(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_battle, '_confirmed_carried_kit', lambda mem, cur: list(CHAIN))


def look(name, selected=('ブラッキー',), ticks=1, **over):
    cur = {'ally': 'ゼウス', 'enemy': 'クイーン', 'castle': 'けっかい', 'side': 'attack',
           'ally_hp': 85, 'enemy_hp': 70, 'start_ally_hp': 85, 'start_enemy_hp': 70,
           'rta_chain': list(CHAIN), 'rta_tries': {card: 1 for card in selected},
           'cards_selected': list(selected),
           'card_flow': {'card': selected[-1], 'stage': 'announce', 'selection_planned': True,
                         'announce_ticks': ticks, 'names_at_select': list(CHAIN), 'note': '',
                         'tactic_id': f'rta:クイーン:{selected[-1]}'}, **over}
    frame = read_png(FRAMES / f'g1874-queen-chain-{name}.png').resized()
    actions, state = decide(frame, {'policy': {'chapter': 1, 'battle': cur}})
    return [(a['buttons'], a['hold_ms']) for a in actions if a['type'] == 'pad'], state['policy']['battle']


def test_b_is_down_when_the_effect_ends():
    assert look('effect')[0] == [(['a'], 333), (['b'], 1000)]


def test_the_first_look_and_the_last_card_keep_the_plain_hurry():
    assert look('effect', ticks=0)[0] == [(['a'], 1000)]
    assert look('effect', selected=CHAIN)[0] == [(['a'], 1000)]


def test_a_soldier_over_the_panel_does_not_cost_a_look():
    assert look('covered-panel')[0] == [(['b'], 1000)]


def test_the_box_the_held_b_opened_goes_to_the_next_card():
    sent, cur = look('command-box')
    assert sent[0][0] == ['down']
    assert cur['card_flow']['card'] == 'クースカン' and cur['card_flow']['stage'] != 'announce'
    assert 'ブラッキー' in cur['cards_used']


def test_a_fight_the_chart_does_not_play_is_unchanged():
    assert not rta_battle.chain_goes_on({'chapter': 1}, None)
    assert look('effect', enemy='セルリアク')[0] == [(['a'], 1000)]
