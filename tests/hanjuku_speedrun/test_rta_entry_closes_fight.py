"""The announcement of a new fight ends the one on record (v2600).

g2059 2027-01-02 14:27:45-14:28:12: アルテミス fell in the defence of
リデンブロック and two frames later カシュー entered ハシオクラム. Her record stayed
open, all 13 panels of the next fight mismatched it, and not one input was sent.
"""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle, Screen, parse
from .test_rta_chart import memory

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _mem(**fight):
    return memory(chapter=7, tick=500, captured=['リデンブロック', 'ベンゴディ'], battle={
        'ally': 'アルテミス', 'enemy': 'エシャロット', 'side': 'defense', 'castle': 'リデンブロック', 'step': None,
        'start_ally_hp': 49, 'start_enemy_hp': 46, 'ally_hp': 0, 'enemy_hp': 46, 'ally_hp_positive_seen': True,
        'cards_selected': [], 'cards_used': [], 'card_evidence_version': 1, **fight})


def _say(mem, text, kind):
    mem['tick'] += 1
    return battle.message_step(Screen([], None, text, kind=kind), mem)


def _panel(mem, enemy, enemy_hp, ally, ally_hp):
    mem['tick'] += 1
    shown = Battle(enemy, enemy_hp, ally, ally_hp, enemy_egg=False, ally_egg=False)
    return battle.battle_frame(Screen([], None, '', kind='battle', battle=shown), mem)


ENTRY = 'カシューしょうぐんがハシオクラムじょうにのりこんだ!!'


def test_the_next_fight_is_fought_after_a_lost_defence():
    mem = _mem()
    assert _say(mem, ENTRY, 'attack_started')
    assert mem.get('battle') is None and 'リデンブロック' in mem['lost']
    sent = [_panel(mem, 'ベーグル', 91, 'カシュー', 40) for _ in range(3)]
    assert (mem['battle']['ally'], mem['battle']['castle'], mem['battle']['side']) == (
        'カシュー', 'ハシオクラム', 'attack')
    assert any(sent)


def test_a_won_attack_still_takes_its_castle():
    mem = _mem(ally='バーミセリ', enemy='ミント', side='attack', castle='マンシー', ally_hp=89, enemy_hp=0)
    assert _say(mem, ENTRY, 'attack_started')
    assert 'マンシー' in mem['captured'] and mem['plan']['attack']['castle'] == 'ハシオクラム'


def test_a_fight_left_unread_at_its_end_is_over_as_well():
    mem = _mem(ally_hp=20)
    assert _say(mem, ENTRY, 'attack_started')
    assert mem.get('battle') is None and 'リデンブロック' not in (mem.get('lost') or [])


def test_an_encounter_on_the_road_ends_it_too():
    mem = _mem()
    encounter = parse(read_png(FRAMES / 'g2025-encounter-mangosteen.png').resized())
    assert encounter.kind == 'field_encounter_started' and battle.message_step(encounter, mem)
    assert mem.get('battle') is None


def test_the_castles_next_defender_keeps_the_record():
    mem = _mem()
    assert _say(mem, 'リデンブロックじょうがてきにせめこまれました!!', 'defense_started')
    assert mem['battle']['ally'] == 'アルテミス' and 'リデンブロック' not in (mem.get('lost') or [])
    assert _say(mem, 'ベンゴディじょうがてきにせめこまれました!!', 'defense_started')
    assert mem.get('battle') is None and mem['plan']['attack']['castle'] == 'ベンゴディ'


def test_the_generals_own_entry_does_not_end_the_running_fight():
    mem = _mem(ally='カシュー', enemy='ベーグル', side='attack', castle='ハシオクラム', ally_hp=40, enemy_hp=91)
    assert _say(mem, ENTRY, 'attack_started')
    assert mem['battle']['ally'] == 'カシュー'


@pytest.mark.parametrize('fight', [
    {'event_duel': True},
    {'ally_hp_unread': True, 'ally_hp_positive_seen': False}])     # a 0 nobody has measured
def test_a_duel_or_an_unmeasured_zero_is_not_closed_by_a_defence(fight):
    mem = _mem(**fight)
    assert _say(mem, 'ベンゴディじょうがてきにせめこまれました!!', 'defense_started')
    assert mem['battle']['ally'] == 'アルテミス'


def test_an_unknown_name_closes_nothing_and_neither_does_the_switched_off_chart(monkeypatch):
    mem = _mem(ally_hp=20)
    assert _say(mem, 'カシュしょうぐんがハシオクラムじょうにのりこんだ!!', 'attack_started') and mem['battle']
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert _say(mem, ENTRY, 'attack_started') and mem['battle']
