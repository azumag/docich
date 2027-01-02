"""A defender killed behind a card's show still hands over (g2059 2027-01-02 15:02:08-15:02:40, v2602)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle, Screen, parse

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
CASTLE = 'おかざき'


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**extra):
    """ジェラート has just played the third card, believing アルファルファ still stands at 38."""
    return {'chapter': 8, 'tick': 100, 'captured': [], 'battle': {
        'enemy': 'アルファルファ', 'ally': 'ジェラート', 'start_enemy_hp': 38, 'start_ally_hp': 49,
        'enemy_hp': 38, 'ally_hp': 49, 'side': 'attack', 'castle': CASTLE, 'step': None,
        'planned_cards': ['ミックミー', 'ミックミー', 'グリンボー'],
        'cards_used': ['ミックミー', 'ミックミー'], 'cards_selected': ['ミックミー', 'ミックミー', 'グリンボー'],
        'card_flow': {'card': 'グリンボー', 'stage': 'announce'}, 'card_evidence_version': 1, **extra}}


def _real(name):
    return parse(read_png(FIXTURES / f'g2059-unseen-successor-{name}.png').resized())


def _rows(mem, decision):
    return [r for r in mem.get('_records', []) if r['decision'] == decision]


def test_the_next_defender_at_full_hp_is_met_on_the_first_panel():
    screen, mem = _real('full'), _fight()
    assert (screen.battle.enemy, screen.battle.enemy_hp, screen.battle.ally_hp) == ('シュガー', 49, 49)
    battle.battle_frame(screen, mem)
    [row] = _rows(mem, 'attack_defender_successor')
    assert (row['previous_enemy'], row['observed_metric']['previous_enemy_last_read_hp']) == ('アルファルファ', 38)
    cur = mem['battle']
    assert (cur['enemy'], cur['start_enemy_hp'], cur['side'], cur['castle']) == ('シュガー', 49, 'attack', CASTLE)
    assert [r['resulting_event'] for r in _rows(mem, 'battle_result')] == [f'attack_continues:{CASTLE}']
    assert CASTLE not in mem['captured']


def test_a_worn_next_defender_needs_a_second_panel():
    screen, mem = _real('worn'), _fight()
    assert (screen.battle.enemy, screen.battle.enemy_hp, screen.battle.ally_hp) == ('シュガー', 28, 39)
    battle.battle_frame(screen, mem)
    assert mem['battle']['enemy'] == 'アルファルファ'
    mem['tick'] += 1
    battle.battle_frame(screen, mem)
    assert mem['battle']['enemy'] == 'シュガー' and mem['battle']['ally_hp'] == 39


@pytest.mark.parametrize('extra,panel', [
    ({'cards_selected': []}, ('シュガー', 49)),        # nothing of ours could have killed him unseen
    ({}, ('シュカー', 49)),                             # a garbled name is no other general
    ({'enemy': 'アルファ'}, ('シュガー', 49)),          # nor is a garbled one on record
    ({'castle': 'ボス'}, ('シュガー', 49)),
    ({'side': 'defense'}, ('シュガー', 49)),
])
def test_other_changed_names_still_prove_nothing(extra, panel):
    mem = _fight(**extra)
    before = mem['battle']['enemy']
    for _ in range(3):
        battle.battle_step(Screen([], None, '', kind='battle', battle=Battle(*panel, 'ジェラート', 49)), mem)
        mem['tick'] += 1
    assert mem['battle']['enemy'] == before and not _rows(mem, 'attack_defender_successor')
