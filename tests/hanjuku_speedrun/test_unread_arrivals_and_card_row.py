"""g2025 chapter 5, 2027-01-01 00:14-00:30: arrivals nobody read, and a row the road never has."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
OWNED = [c for c in chart.castles(5) if not chart.is_boss_castle(c) and c != chart.home_castle(5)]


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _sent(general, target, tick):
    return {'general': general, 'source': 'テラビル', 'target': target, 'purpose': 'attack',
            'departure_binding': {'confirm_tick': tick}}


def _mem(**world):
    """The records of these marches aged out; only the departures are remembered."""
    return memory(chapter=5, tick=2000, captured=OWNED, world={
        'sorties': {}, 'general_location_unknown': ['ヘパイストス', 'アルファルファ', 'エシャロット'],
        'garrison': {'バスカビル': ['ココット'], 'ボッサール': ['セミヨン']},
        'launched_orders': {'a': _sent('ヘパイストス', 'バスカビル', 900), 'b': _sent('アルファルファ', 'バスカビル', 950),
                            'c': _sent('エシャロット', 'ボッサール', 700)}, **world})


def _probe(mem):
    return rta_chart._arrival_probe(mem, {chart.home_castle(5), *OWNED})


def test_the_castle_with_the_most_unread_arrivals_is_read_first():
    probe = _probe(_mem())
    assert (probe['source'], probe['roster_probe']) == ('バスカビル', True)
    assert not rta_chart.hands_off(_mem(), probe)
    assert _probe(_mem(garrison_tick={'バスカビル': 1500}))['source'] == 'ボッサール'


def test_lists_read_since_the_departure_or_just_asked_for_are_left_alone():
    assert _probe(_mem(garrison_tick={'バスカビル': 1500, 'ボッサール': 1500})) is None
    asked = {**_mem(), 'arrival_probe_tick': {'バスカビル': 1990, 'ボッサール': 1990}}
    assert _probe(asked) is None


def test_an_army_still_due_on_the_road_is_not_asked_for():
    walking = {n: {'target': 'バスカビル', 'due': 30} for n in ('ヘパイストス', 'アルファルファ', 'エシャロット')}
    assert _probe({**_mem(), 'rta_marches': walking}) is None


def _screen(name):
    return parse(read_png(FRAMES / f'g2025-road-fight-{name}.png').resized())


def _fight(**over):
    return {'chapter': 5, 'tick': 9, '_records': [], 'egg_battle': True, 'battle': {
        'ally': 'ガスパチョ', 'enemy': 'フェットチーネ', 'side': None, 'castle': None, 'context': 'unclassified',
        'ally_hp': 37, 'enemy_hp': 67, 'start_ally_hp': 37, 'start_enemy_hp': 67, 'egg_battle': True,
        'enemy_summon_observed': True, 'summon_egg_unavailable': True, 'summon_enemy_hp': 348, **over}}


def _decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_the_real_menu_with_a_card_row_rules_the_defence_out():
    mem = _fight()
    assert battle_menus._defender_summon_preempt(mem, mem['battle'])
    battle_menus._survival_menu(_screen('card-row-menu'), mem, mem['battle'])
    assert mem['battle']['card_row_offered'] is True
    assert battle_menus._defender_summon_preempt(mem, mem['battle']) is None


def test_the_summon_box_attacks_at_once_after_that():
    mem = _fight(card_row_offered=True)
    [action] = battle_menus.egg_battle_step(_screen('summon-box-1'), mem)
    assert action['buttons'] == ['a']
    assert 'battle_okunote_summon_scroll' not in _decisions(mem)


def test_a_card_row_inside_the_summon_box_ends_the_search():
    mem = _fight(okunote_summon_preempt={'opens': 0, 'downs': 4})
    battle_menus.egg_battle_step(_screen('summon-box-2'), mem)
    assert mem['battle']['card_row_offered'] is True
    assert 'battle_okunote_summon_open_failed' not in _decisions(mem)


def test_a_known_defence_keeps_its_last_resort():
    mem = _fight(side='defense', castle='ジュメルズ', card_row_offered=True)
    assert battle_menus._defender_summon_preempt(mem, mem['battle'])
