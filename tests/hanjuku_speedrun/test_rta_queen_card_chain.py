"""The queen's second card is opened as soon as the first effect ends (2026-12-26, v2340)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import rta_battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku_bot import decide

from .test_hanjuku_card_damage_gate import cards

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
           'cards_selected': list(selected), 'card_evidence_version': 1,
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


def test_a_panel_that_stays_covered_is_left_to_the_usual_flow():
    cur = look('covered-panel')[1]
    assert cur['card_flow']['covered_looks'] == 1
    mem = {'chapter': 1, 'battle': cur}
    assert rta_battle.covered_panel(mem, cur) and rta_battle.covered_panel(mem, cur) is None


def listed(names, selected=('ブラッキー',)):
    """The list after the box: its rows decide whether the last card fired."""
    sent, cur = look('command-box', selected=selected)
    assert sent[0][0] == ['down']
    assert cur['card_flow']['card'] == selected[-1] and not cur.get('cards_used')
    mem = {'chapter': 1, 'battle': cur, '_records': []}
    actions = policy.card_list_step(cards(names), mem)
    return actions, cur


def test_a_spent_card_is_booked_and_the_next_one_selected():
    actions, cur = listed(CHAIN[1:])
    assert cur['cards_used'] == ['ブラッキー'] and cur['card_flow']['card'] == 'クースカン'
    assert cur['card_flow']['stage'] == 'announce' and actions[0]['buttons'] == ['a']


def test_a_card_that_never_fired_is_selected_again():
    actions, cur = listed(CHAIN)
    assert not cur.get('cards_used') and cur['card_flow']['card'] == 'ブラッキー'
    assert cur['card_flow']['stage'] == 'announce' and actions[0]['buttons'] == ['a']
    assert not rta_battle.chain_goes_on({'chapter': 1}, cur)      # one retry, then the plain wait


@pytest.mark.parametrize('mem,over', [
    ({'egg_battle': True}, {}), ({}, {'side': 'defense'}), ({}, {'rta_chain': None}),
    ({}, {'card_flow': {'card': 'ブラッキー', 'stage': 'announce', 'selection_planned': True}})])
def test_only_the_charts_own_card_in_the_melee(mem, over):
    cur = look('effect')[1]
    assert rta_battle.chain_goes_on({'chapter': 1}, cur)
    assert not rta_battle.chain_goes_on({'chapter': 1, **mem}, {**cur, **over})


def test_a_fight_the_chart_does_not_play_is_unchanged():
    assert not rta_battle.chain_goes_on({'chapter': 1}, None)
    assert look('effect', enemy='セルリアク')[0] == [(['a'], 1000)]
