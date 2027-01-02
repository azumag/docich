"""A grey command box still sliding up is waited for, not closed (g2059 2027-01-02 15:48:39-15:48:46, v2603)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
MELEE = FIXTURES / 'g2059-rising-grey-box-melee.png'


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _frame(name):
    return read_png(FIXTURES / f'g2059-{name}-grey-box.png').resized()


def _fight():
    return {'chapter': 8, 'tick': 100, 'battle': {
        'enemy': 'バゲット', 'ally': 'ミルフィーユ', 'start_enemy_hp': 37, 'start_ally_hp': 39,
        'enemy_hp': 37, 'ally_hp': 39, 'side': 'defense', 'castle': 'しらかわ', 'step': None,
        'planned_cards': [], 'cards_used': [], 'card_evidence_version': 1, 'away': 0,
        'survival': {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0, 'cards_checked': 0}}}


def _decide(state, name):
    actions, state = orchestrator.decide(_frame(name), state)
    return [a['buttons'] for a in actions if a.get('type') == 'pad'], state


def test_the_rising_box_is_not_closed_and_the_risen_one_is_worked():
    rising, risen = parse(_frame('rising')), parse(_frame('risen'))
    assert rising.kind == 'battle_menu' and rising.disabled_item_box
    assert risen.hidden_battle_commands and not risen.disabled_item_box
    sent, state = _decide({'policy': _fight()}, 'rising')
    assert sent == []
    assert not any(r['decision'] == 'battle_survival_unavailable' for r in state['_records'])
    sent, state = _decide(state, 'risen')
    assert sent[0] == ['down']                       # towards おくのて below the grey rows


def test_a_box_that_stays_is_handled_as_before():
    state, sent = {'policy': _fight()}, []
    for _ in range(battle_menus.RISING_BOX_LOOKS + 1):
        pads, state = _decide(state, 'rising')
        sent.append(bool(pads))
    assert sent == [False] * battle_menus.RISING_BOX_LOOKS + [True]


def test_an_unread_look_between_does_not_refill_the_wait():
    screen, mem = parse(_frame('rising')), _fight()
    waited = []
    for _ in range(6):
        waited.append(battle_menus.grey_box_rising(screen, mem))
        mem['tick'] += 2
    assert waited == [True] * battle_menus.RISING_BOX_LOOKS + [False] * (6 - battle_menus.RISING_BOX_LOOKS)
    mem['tick'] += battle_menus.RISING_BOX_GAP_TICKS + 1
    assert battle_menus.grey_box_rising(screen, mem)            # the next opening


def test_the_next_opening_is_waited_for_from_the_start():
    for between in ('risen', 'battle'):
        state = {'policy': _fight()}
        for _ in range(battle_menus.RISING_BOX_LOOKS):
            sent, state = _decide(state, 'rising')
            assert sent == []
        if between == 'risen':
            _, state = _decide(state, 'risen')
        else:
            _, state = orchestrator.decide(read_png(MELEE).resized(), state)
            assert state['screen_kind'] == 'battle'
        assert 'rising_box' not in state['policy']['battle']


@pytest.mark.parametrize('looks', [1, battle_menus.RISING_BOX_LOOKS])
def test_the_box_opened_for_okunote_is_waited_for_too(looks):
    fight = _fight()
    fight['battle']['okunote_egg_preempt'] = {'stage': 'opening'}
    state = {'policy': fight}
    for _ in range(looks):
        sent, state = _decide(state, 'rising')
    assert sent == [] and not any(r['decision'] == 'battle_survival_unavailable' for r in state['_records'])
    sent, _ = _decide(state, 'risen')
    assert sent[0] == ['down']


def test_a_summon_fight_keeps_its_own_box_rules():
    screen, mem = parse(_frame('rising')), _fight()
    mem['battle']['egg_battle'] = True
    assert not battle_menus.grey_box_rising(screen, mem)
    assert not battle_menus.grey_box_rising(screen, {**_fight(), 'egg_battle': True})
    assert not battle_menus.grey_box_rising(screen, {'tick': 1})
