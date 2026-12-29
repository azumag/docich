"""The queen's second card is opened as soon as the first effect ends (2026-12-26, v2340).

owner 2026-12-30の切り札順により、実際の使用順はチャート記載の
ブラッキー→クースカン→ゼンマインではなく、非致死ダメージ順の
ゼンマイン→クースカン→ブラッキーになる。
"""
from pathlib import Path

import pytest

from docich.actions import parse_actions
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


def look(name, selected=('ゼンマイン',), ticks=1, **over):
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


@pytest.mark.parametrize('ticks', [0, 1])
def test_a_and_b_stay_down_from_the_first_look_until_the_box_opens(ticks):
    assert look('effect', ticks=ticks)[0] == [(['a', 'b'], 5000)]
    [action] = parse_actions(rta_battle.effect_hold())
    assert action.until == 'command'


def test_the_last_card_keeps_the_plain_hurry():
    assert look('effect', selected=CHAIN)[0] == [(['a'], 1000)]


def test_a_soldier_over_the_panel_does_not_cost_a_look():
    assert look('covered-panel', ticks=2)[0] == [(['b'], 1000)]


def test_a_panel_that_stays_covered_is_left_to_the_usual_flow():
    cur = look('covered-panel', ticks=2)[1]
    assert cur['card_flow']['covered_looks'] == 1
    mem = {'chapter': 1, 'battle': cur}
    assert rta_battle.covered_panel(mem, cur) and rta_battle.covered_panel(mem, cur) is None


def listed(names, selected=('ゼンマイン',), before=CHAIN, looks=1):
    """The list after the box: its rows decide whether the last card fired."""
    sent, cur = look('command-box', selected=selected)
    assert sent[0][0] == ['down']
    assert cur['card_flow']['card'] == selected[-1] and not cur.get('cards_used')
    mem = {'chapter': 1, 'battle': cur, '_records': []}
    cur['card_flow']['names_at_select'] = list(before)
    for _ in range(looks):
        actions = policy.card_list_step(cards(names), mem)
    return actions, cur


def test_a_spent_card_is_booked_and_the_next_one_selected():
    actions, cur = listed(['クースカン', 'ブラッキー'])
    assert cur['cards_used'] == ['ゼンマイン'] and cur['card_flow']['card'] == 'クースカン'
    assert cur['card_flow']['stage'] == 'announce' and actions[0]['buttons'] == ['a']


def test_one_of_two_copies_gone_is_a_spent_card():
    cur = listed(CHAIN, before=['ゼンマイン', *CHAIN])[1]
    assert cur['cards_used'] == ['ゼンマイン'] and cur['card_flow']['card'] == 'クースカン'


def test_the_third_card_follows_the_second():
    cur = listed(['ブラッキー'], selected=('ゼンマイン', 'クースカン'),
                 before=['ブラッキー', 'クースカン'])[1]
    assert cur['cards_used'] == ['クースカン'] and cur['card_flow']['card'] == 'ブラッキー'


def test_a_half_read_list_is_never_booked_as_a_missing_card():
    actions, cur = listed(['クースカン'], looks=2)
    assert actions == [] and cur['card_flow']['card'] == 'ゼンマイン'
    actions, cur = listed(['クースカン'], looks=3)
    assert actions[0]['buttons'] == ['b'] and not cur.get('card_flow')
    assert 'ゼンマイン' in cur['cards_unclassified'] and not cur.get('cards_missing')


@pytest.mark.parametrize('before', [[], ['クースカン', 'ゼンマイン']])
def test_a_card_not_in_the_list_it_was_picked_from_is_not_booked(before):
    cur = listed(['クースカン', 'ゼンマイン'][:len(before)] or ['クースカン'], before=before)[1]
    assert not cur.get('cards_used') and cur['card_flow']['card'] == 'ゼンマイン'


@pytest.mark.parametrize('names,before,empty,spent', [
    ([], [], False, False), ([], [], True, False), ([], CHAIN[1:2], True, False),
    ([], ['ゼンマイン'], True, True), (['クースカン'], CHAIN, True, False),
])
def test_the_empty_notice_counts_only_without_rows(names, before, empty, spent):
    cur = look('command-box')[1]
    mem = {'chapter': 1, 'battle': cur, '_records': []}
    cur['card_flow']['names_at_select'] = list(before)
    rta_battle.prove_last_card(mem, cur, names, empty)
    assert (cur.get('cards_used') == ['ゼンマイン']) is spent


def test_a_card_that_never_fired_is_selected_again():
    rows = ['ゼンマイン', 'ブラッキー', 'クースカン']
    actions, cur = listed(rows, before=rows)
    assert not cur.get('cards_used') and cur['card_flow']['card'] == 'ゼンマイン'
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
    assert look('effect', side='defense')[0] == [(['a'], 1000)]
