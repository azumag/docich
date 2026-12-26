"""An unhurt attacker spends his cards on the enemy's monster before his egg (owner 2026-12-25, v2291)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from docich.hanjuku_speedrun.hanjuku_screen import EggRow, parse

FRAME = Path(__file__).parent.parent / 'fixtures/hanjuku/g1841-lydia-sasurai-manbo.png'


def play(monkeypatch, *, flag='1', hp=72, monster=None, kit=('ファバード',), **extra):
    """g1841 14:04:41: リディア 72/72 against さすらいマンボー 555, hand on こうげき."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    screen = parse(read_png(FRAME))
    assert screen.kind == 'egg_battle_menu'
    assert [(r.name, r.hp, r.side) for r in screen.egg_rows] == [
        ('リディア', 72, 'ally'), ('さすらいマンボー', 555, 'enemy')]
    screen.egg_rows[0].hp = hp
    if monster:
        screen.egg_rows[1] = EggRow(monster, 240, 'enemy', screen.egg_rows[1].y)
    mem = {'chapter': 11, 'egg_uses': {'リディア': 4}, 'battle': {
        'ally': 'リディア', 'enemy': 'ココット', 'ally_hp': 72, 'enemy_hp': 24,
        'start_ally_hp': 72, 'start_enemy_hp': 24, 'side': 'attack', 'castle': 'マランマ',
        'planned_cards': list(kit), 'cards_used': [], 'card_evidence_version': 1,
        'card_flow': {'card': 'ファバード', 'stage': 'menu'}, **extra}}
    actions = p.egg_battle_step(screen, mem)
    return actions, mem, [r['decision'] for r in mem['_records']]


def test_the_card_row_is_looked_for_before_the_egg(monkeypatch):
    actions, mem, seen = play(monkeypatch)
    assert actions == [p.pad('down')]
    assert 'battle_summon_card_before_egg' in seen and 'battle_summon_card_scroll' in seen
    assert mem['battle']['summon_card_resume']['card'] == 'ファバード'
    assert mem['egg_action'] == 'use_egg'       # the egg is next once the cards are spent


@pytest.mark.parametrize('case', [
    {'hp': 36}, {'monster': 'ダークエルフ'}, {'kit': ('エンジェリン',), 'card_flow': None}, {'flag': '0'},
    {'side': 'defense'}, {'summon_card_reveal_failed': True},
    {'cards_selected': ['ファバード'], 'card_flow': None}])
def test_the_egg_comes_first_otherwise(monkeypatch, case):
    _, mem, seen = play(monkeypatch, **case)
    assert 'battle_summon_card_before_egg' not in seen and 'battle_summon_card_scroll' not in seen
    assert mem['egg_action'] == 'use_egg'


def test_a_lost_ally_egg_in_an_ordinary_attack_retreats_instead_of_summoning_again(monkeypatch):
    # Owner 2026-12-27: ordinary castle attacks retreat as soon as the allied
    # egg falls. The general panel with ally_egg_summoned still set is that
    # first post-egg frame.
    _, mem, seen = play(monkeypatch, ally_egg_summoned=True)
    assert 'battle_summon_card_before_egg' not in seen
    assert mem['battle'].get('ally_egg_lost') is True
    assert mem['battle'].get('egg_lost_retreat') is not None
