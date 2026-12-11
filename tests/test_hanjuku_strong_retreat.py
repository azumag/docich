"""Owner policy: the hero and strong egg-bearing generals may retreat."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.judgment import retreat as retreat_rules
from docich.hanjuku.judgment.retreat import retreat_allowed_general
from test_hanjuku_survival import memory, menu


@pytest.mark.parametrize('name', ['どうし', 'しゅじんこう', 'しじんこう'])
def test_hero_aliases_may_retreat(name):
    assert retreat_allowed_general(name) is True


@pytest.mark.parametrize('name', ['アポロン', 'カイン', 'フリオニール', 'アクアビット'])
def test_strong_egg_bearing_generals_may_retreat(name):
    stats = retreat_rules.reference.general_strength(name)
    assert stats[0] >= retreat_rules.RETREAT_STRONG_MIN_MAX_HP
    assert stats[1] >= retreat_rules.RETREAT_STRONG_MIN_COMBAT
    assert stats[3] != '－'
    assert retreat_allowed_general(name) is True


@pytest.mark.parametrize(('name', 'missing'), [
    ('ポセイドン', 'egg'),
    ('ゼウス', 'combat'),
    ('ヴィーナス', 'combat'),
    ('シェーブル', 'hp_and_combat'),
])
def test_generals_missing_any_strong_retreat_condition_may_not_retreat(name, missing):
    assert retreat_allowed_general(name) is False


@pytest.mark.parametrize('name', [None, '', '未知の将軍'])
def test_unread_or_unknown_generals_fail_closed(name):
    assert retreat_allowed_general(name) is False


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


@pytest.mark.parametrize(('ally', 'max_hp'), [('アポロン', 74), ('カイン', 74)])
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
    ('ポセイドン', 85),   # HP/combat are enough, but statically eggless
    ('ゼウス', 85),       # egg-bearing and high HP, but combat is below 14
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
    assert '最大HP60以上・卵持ち・戦闘14以上' in banned[0]['reason']
    assert not any(r['decision'] == 'battle_hero_retreat_select' for r in mem['_records'])


def test_a_strong_general_does_not_retreat_in_defense():
    mem = dangerous_attack_memory('アポロン', 74, side='defense')
    assert p._hero_retreat_needed(mem['battle']) is True

    assert p._hero_retreat_open(mem, mem['battle']) is None
    assert 'hero_retreat' not in mem['battle']
    assert p._hero_retreat_menu(menu(selected=2), mem, mem['battle']) is None
    assert not any(r['decision'] in {'battle_hero_retreat_open', 'battle_hero_retreat_select'}
                   for r in mem.get('_records', []))
