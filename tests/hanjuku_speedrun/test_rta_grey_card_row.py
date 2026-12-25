"""v2295: a disabled きりふだ row ends the wait (g1841 15:48 2026-12-25)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as flow, battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.judgment import battle as judgment
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse

from .test_hanjuku_survival import menu

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def read(name):
    return parse(read_png(FIXTURES / f'g1841-field-defence-{name}.png'))


def memory():
    return {'chapter': 11, 'tick': 100, '_records': [], 'battle': {
        'enemy': 'ミュスカデ', 'ally': 'グレイ', 'side': None, 'step': None, 'enemy_hp': 57, 'ally_hp': 73,
        'start_enemy_hp': 57, 'start_ally_hp': 73, 'enemy_soldiers': 6, 'cards_used': [], 'cards_selected': [],
        'cards_unclassified': [], 'card_evidence_version': 1, 'planned_cards': ['グリンボー', 'グリンボー'],
        'confirmed_cards': ['グリンボー', 'グリンボー'], 'tactics_done': ['auto:グリンボー'],
        'card_flow': {'card': 'グリンボー', 'stage': 'menu', 'tactic_id': 'auto:グリンボー'}}}


def test_the_grey_row_closes_the_box_on_the_second_look_and_no_card_opens_again():
    mem, box = memory(), read('card-row-grey')
    assert box.kind == 'battle_menu' and 'きりふだ' not in box.text
    assert menus.battle_menu_step(box, mem) != [pad('b')]
    assert menus.battle_menu_step(box, mem) == [pad('b')]
    cur = mem['battle']
    assert cur['card_flow'] is None and not judgment._card_usable_here(cur)
    assert not cur.get('card_open_retry_pending')
    for tick in range(101, 107):
        mem['tick'] = tick
        flow.battle_step(read('open'), mem)
        assert not mem['battle'].get('card_flow')


def test_a_white_row_is_opened_as_before():
    mem = memory()
    assert menus.battle_menu_step(menu(selected=1), mem) == [pad('a')]
    assert not mem['battle'].get('card_row_grey')


def test_a_defence_never_opens_the_box_to_read_cards(monkeypatch):
    cur = {'side': 'defense', 'step': None, 'egg_plan': {
        'has_egg': True, 'egg_state': 'available', 'max_hp_sum': 64, 'kit_source': 'unknown'}}
    assert judgment._defense_kit_read_window({}, cur) is None
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert judgment._defense_kit_read_window({}, cur)
