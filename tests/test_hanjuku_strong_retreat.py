"""Owner policy: the hero and strong egg-bearing generals may retreat."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.judgment import retreat as retreat_rules
from docich.hanjuku.judgment.retreat import (retreat_allowed_general,
                                             strong_egg_repair_allowed_general)
from test_hanjuku_survival import memory, menu


@pytest.mark.parametrize('name', ['どうし', 'しゅじんこう', 'しじんこう'])
def test_hero_aliases_may_retreat(name):
    assert retreat_allowed_general(name) is True


@pytest.mark.parametrize('name', ['アポロン', 'カイン', 'フリオニール'])
def test_strong_egg_bearing_generals_may_retreat(name):
    stats = retreat_rules.reference.general_strength(name)
    assert stats[0] >= retreat_rules.RETREAT_STRONG_MIN_MAX_HP
    assert stats[1] >= retreat_rules.RETREAT_STRONG_MIN_COMBAT
    assert stats[3] != '－'
    assert retreat_allowed_general(name) is True


@pytest.mark.parametrize(('name', 'max_hp', 'combat'), [
    ('ゼウス', 85, 13),
    ('ヴィーナス', 82, 12),
])
def test_high_hp_egg_bearing_generals_may_retreat(name, max_hp, combat):
    stats = retreat_rules.reference.general_strength(name)
    assert (stats[0], stats[1]) == (max_hp, combat)
    assert stats[0] >= retreat_rules.RETREAT_HIGH_HP_MIN_MAX_HP
    assert stats[1] >= retreat_rules.RETREAT_HIGH_HP_MIN_COMBAT
    assert stats[1] < retreat_rules.RETREAT_STRONG_MIN_COMBAT
    assert stats[3] != '－'
    assert retreat_allowed_general(name) is True


@pytest.mark.parametrize('name', ['アクアビット', 'ラ ターシュ'])
def test_owner_excluded_generals_may_not_retreat_or_use_house_repair(name):
    """Owner 2026-12-22 excluded these two from the protection set."""
    stats = retreat_rules.reference.general_strength(name)
    assert stats[0] >= retreat_rules.RETREAT_STRONG_MIN_MAX_HP
    assert stats[1] >= retreat_rules.RETREAT_STRONG_MIN_COMBAT
    assert stats[3] != '－'
    assert retreat_allowed_general(name) is False
    assert strong_egg_repair_allowed_general(name) is False


@pytest.mark.parametrize('name', [
    'ポセイドン',   # meets both numeric bands, but is statically eggless
    'アテナ',       # egg-bearing, but in neither numeric band
    'シフォン',     # egg-bearing and close to both bands, but in neither
    'シェーブル',   # egg-bearing, but weak
])
def test_generals_missing_the_egg_or_numeric_conditions_may_not_retreat(name):
    assert retreat_allowed_general(name) is False


@pytest.mark.parametrize('name', [None, '', '未知の将軍', []])
def test_unread_or_unknown_generals_fail_closed(name):
    assert retreat_allowed_general(name) is False


@pytest.mark.parametrize('name', ['アポロン', 'カイン', 'フリオニール', 'ゼウス', 'ヴィーナス'])
def test_strong_egg_bearing_generals_may_use_house_repair(name):
    assert strong_egg_repair_allowed_general(name) is True


@pytest.mark.parametrize('name', [
    'どうし', 'しゅじんこう', 'しじんこう',  # the owner excluded the hero
    'ポセイドン',                         # strong but statically eggless
    'アテナ', 'シフォン', 'シェーブル',      # egg-bearing but below the strong bands
])
def test_hero_and_other_generals_may_not_use_house_repair(name):
    assert strong_egg_repair_allowed_general(name) is False


def test_malformed_strength_rows_fail_closed(monkeypatch):
    monkeypatch.setattr(retreat_rules.reference, 'general_strength', lambda name: (74, 14))
    assert retreat_allowed_general('短い表') is False
    monkeypatch.setattr(retreat_rules.reference, 'general_strength', lambda name: ('74', 14, '0', 'スーパー', 1))
    assert retreat_allowed_general('不正なHP') is False
    monkeypatch.setattr(retreat_rules.reference, 'general_strength', lambda name: (74, '14', '0', 'スーパー', 1))
    assert retreat_allowed_general('不正な戦闘') is False


def dangerous_attack_memory(ally, max_hp, *, side='attack'):
    mem = memory(12, 50)
    mem['battle'].update(ally=ally, enemy='タピオカ', start_ally_hp=max_hp,
                         side=side, survival={'exhausted': True})
    return mem


@pytest.mark.parametrize(('ally', 'max_hp'), [
    ('アポロン', 74), ('カイン', 74), ('ゼウス', 85), ('ヴィーナス', 82),
])
def test_a_strong_general_opens_and_selects_retreat_in_a_dangerous_attack(ally, max_hp):
    mem = dangerous_attack_memory(ally, max_hp)
    assert p._hero_retreat_needed(mem['battle']) is True

    assert p._hero_retreat_open(mem, mem['battle']) == [p.pad('b')]
    assert mem['battle']['hero_retreat']['opens'] == 1
    assert any(r['decision'] == 'battle_hero_retreat_open' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_retreat_banned' for r in mem['_records'])

    assert p._hero_retreat_menu(menu(selected=0), mem, mem['battle']) == [p.pad('down')]
    assert p._hero_retreat_menu(menu(selected=1), mem, mem['battle']) == [p.pad('down')]
    assert p._hero_retreat_menu(menu(selected=2), mem, mem['battle']) == [p.pad('a')]
    selected = [r for r in mem['_records'] if r['decision'] == 'battle_hero_retreat_select']
    assert selected and selected[-1]['choice'] == 'たいきゃく'
    assert not any(r['decision'] == 'battle_retreat_banned' for r in mem['_records'])


@pytest.mark.parametrize(('ally', 'max_hp'), [
    ('アクアビット', 69),  # owner-excluded from protection despite the strong row
    ('ラ ターシュ', 69),   # owner-excluded from protection despite the strong row
    ('ポセイドン', 85),   # HP/combat are enough, but statically eggless
    ('アテナ', 66),       # egg-bearing, but in neither numeric band
    ('シフォン', 62),     # egg-bearing and close to both bands, but in neither
    ('シェーブル', 27),   # egg-bearing, but weak
])
def test_a_general_missing_a_condition_never_opens_or_selects_retreat(ally, max_hp):
    mem = dangerous_attack_memory(ally, max_hp)
    assert p._hero_retreat_needed(mem['battle']) is True

    assert p._hero_retreat_open(mem, mem['battle']) is None
    assert 'hero_retreat' not in mem['battle']
    assert p._hero_retreat_menu(menu(selected=2), mem, mem['battle']) is None
    banned = [r for r in mem['_records'] if r['decision'] == 'battle_retreat_banned']
    assert len(banned) == 1
    assert '主人公と強い将軍以外は退却しないため' in banned[0]['reason']
    assert not any(r['decision'] == 'battle_hero_retreat_select' for r in mem['_records'])


def test_a_strong_general_does_not_retreat_in_defense():
    mem = dangerous_attack_memory('ヴィーナス', 82, side='defense')
    assert p._hero_retreat_needed(mem['battle']) is True

    assert p._hero_retreat_open(mem, mem['battle']) is None
    assert 'hero_retreat' not in mem['battle']
    assert p._hero_retreat_menu(menu(selected=2), mem, mem['battle']) is None
    assert not any(r['decision'] in {'battle_hero_retreat_open', 'battle_hero_retreat_select'}
                   for r in mem.get('_records', []))


def test_predecessor_egg_evidence_is_carried_into_the_retreat_metric():
    mem = dangerous_attack_memory('アポロン', 74)
    mem['egg_uses'] = {'アポロン': 4}
    mem['battle']['predecessor_egg_evidence'] = {
        'egg_selected': 1, 'egg_summon_seen': True, 'egg_battle': True,
        'egg_menu_unavailable_seen': True,
    }
    assert p._hero_retreat_open(mem, mem['battle']) == [p.pad('b')]
    assert p._hero_retreat_menu(menu(selected=2), mem, mem['battle']) == [p.pad('a')]
    rows = [r for r in mem['_records'] if r['decision'] == 'battle_hero_retreat_select']
    metric = rows[-1]['observed_metric']
    assert metric['egg_selected'] == 1
    assert metric['egg_summon_seen'] is True
    assert metric['egg_battle'] is True
    assert metric['egg_menu_unavailable_seen'] is True
    assert metric['egg_available_unused'] is False
