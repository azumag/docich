"""The next general of an attacked camp fights with his own cards (g1841 2026-12-25 23:11:00)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows.battle import follow_next_defender
from docich.hanjuku_speedrun.hanjuku.flows.battle_menus import egg_battle_step
from docich.hanjuku_speedrun.hanjuku.os_layer.phase import classify
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse

STEP = 'A:67e9c7bc:Mc746a9'
IDENTITY = {'game': 'hanjuku-speedrun', 'generation': 1841, 'lease_id': '00000000-0000-4000-8000-000000000001', 'runtime_id': 'g1841-00000001'}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def menu():
    source = read_png(Path(__file__).resolve().parent.parent / 'fixtures' / 'hanjuku'
                      / 'g1841-next-camp-defender-menu.png').resized()
    return parse(source, phase=classify(source))


def memory(**battle):
    cards = ['ファバード'] * 3
    binding = {'cards': cards, 'chapter': 12, 'confirm_tick': 50, 'general': 'ミュスカデ',
               'identity': IDENTITY, 'roles': {'override': [], 'rare': None, 'strong': None},
               'source': 'ヘリオポリス', 'step': STEP}
    launched = {'step': STEP, 'local_step': 'Mc746a9', 'purpose': 'attack', 'target': 'ボス',
                'source': 'ヘリオポリス', 'after': None, 'general': 'ミュスカデ', 'cards': cards,
                'departure_binding': binding}
    return {'chapter': 12, 'tick': 100, '_records': [], 'captured': ['ヘリオポリス'],
            'battle': {'enemy': 'フェットチーネ', 'ally': 'ヘルメス', 'start_enemy_hp': 67,
                       'start_ally_hp': 3, 'enemy_hp': 67, 'ally_hp': 0,
                       'ally_hp_positive_seen': True, 'castle': None, 'side': None,
                       'step': None, 'cards_used': [], 'cards_selected': [],
                       'cards_unclassified': [], 'card_evidence_version': 1,
                       'card_consumption_complete': True, **battle},
            '_run_identity': IDENTITY, 'plan': {'orders': {STEP: 'launched'}},
            'world': {'launched_orders': {STEP: launched},
                      'sorties': {STEP: {'general': 'ミュスカデ', 'status': 'en_route',
                                         'source': 'ヘリオポリス', 'target': 'ボス',
                                         'confirmation_tick': 50,
                                         'departure_binding': binding}}}}


def decisions(mem):
    return [r.get('decision') for r in mem['_records']]


def test_the_next_general_gets_his_own_record():
    mem = memory()
    actions = egg_battle_step(menu(), mem)
    cur = mem['battle']
    assert (cur['ally'], cur['enemy'], cur['ally_hp']) == ('ミュスカデ', 'フェットチーネ', 57)
    assert 'defender_successor' in decisions(mem)
    assert 'battle_menu_scroll_attack' not in decisions(mem)
    # His own three cards own the menu: the cursor leaves こうげき for きりふだ.
    assert 'battle_summon_card_scroll' in decisions(mem)
    assert [a.get('buttons') for a in actions] == [['down']]


def test_a_castle_defense_is_not_booked_as_lost():
    mem = memory(castle='ヘリオポリス', side='defense')
    assert follow_next_defender(menu(), mem) is True
    assert (mem['battle']['castle'], mem['battle']['side']) == ('ヘリオポリス', 'defense')
    assert 'ヘリオポリス' in mem['captured']


@pytest.mark.parametrize('battle', [
    {'ally_hp': 12},                                             # still standing
    {'enemy_hp': 0},                                             # the attacker fell too
    {'ally_hp_unread': True, 'ally_hp_positive_seen': False},    # a zero nobody measured
    {'ally': 'ミュスカデ'},                                      # the same fight
])
def test_the_record_stays_without_a_measured_defeat(battle):
    mem = memory(**battle)
    before = mem['battle']
    assert follow_next_defender(menu(), mem) is False
    assert mem['battle'] is before
