"""ミックミー does 32 to a boss, so a boss fight spends every copy (g2025 2026-12-31 21:18:51)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as B
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAME = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g2025-season-king-command-box.png'


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _play(cards, chapter=4, **over):
    battle = {'ally': 'カシュー', 'enemy': 'ウイナッツォ', 'castle': '四季王城(南西)', 'side': 'attack',
              'step': '4-B1', 'ally_hp': 39, 'enemy_hp': 153, 'summon_scene': True, 'ally_egg_lost': True,
              'planned_cards': cards, **over}
    _, state = decide(read_png(FRAME).resized(), {'policy': {'chapter': chapter, 'battle': battle}})
    return [r['decision'] for r in state['_records']]


def test_the_last_copy_is_opened_against_the_boss_itself():
    decisions = _play(['ミックミー'])
    assert 'battle_summon_card_open' in decisions
    assert 'battle_egg_general_attack' not in decisions


def test_a_castle_defenders_summon_still_leaves_it_closed():
    assert 'battle_summon_card_open' not in _play(['ミックミー'], castle='ビクトリア', enemy='リーキ')


@pytest.mark.parametrize(('chapter', 'enemy', 'castle', 'shown'), [
    (4, 'ウイナッツォ', '四季王城(南西)', True),
    (3, 'プリンス', 'ボス', False),          # his monster came out of an egg
    (9, None, 'ボス', False),                # ハデス, before his panel was read
    (9, 'ハデス', 'ボス', False),
    (None, 'ウイナッツォ', '四季王城(南西)', False),
    (4, 'リーキ', 'ビクトリア', False),
])
def test_the_boss_itself_is_told_from_a_summon(chapter, enemy, castle, shown):
    assert B._boss_itself_shown({'chapter': chapter}, {'enemy': enemy, 'castle': castle}) is shown


def test_only_cards_that_hurt_a_boss_are_kept():
    assert B._summon_void_card('ミックミー', True) is False
    assert B._summon_void_card('ころぼぐんだん', True) is True
    assert B._summon_void_card('ミックミー') is True
