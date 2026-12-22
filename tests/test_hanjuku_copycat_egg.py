"""まねっこエッグ: never give the holder a summon to copy (owner 2026-12-22)."""
import pytest

from docich import hanjuku_policy as p
from docich import hanjuku_reference as reference
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku.os_layer.screen import Battle, Screen
from test_hanjuku_combat_strength import duel, menu

EGG_MENU = ('たまごをつかう', 'たいきゃく')


def fight(side='defense', **over):
    cur = duel(**{'ally': 'チコリ', 'enemy': 'シフォン', 'hp': 18, 'enemy_hp': 62, **over})
    cur['side'] = side
    return cur, {'chapter': 12, 'battle': cur, '_records': []}


@pytest.mark.parametrize('side', ['attack', 'defense'])
def test_the_egg_is_held_while_there_is_nothing_to_copy(side):
    # Live 20:36: this summon was copied at HP1143 and the fight was lost.
    cur, mem = fight(side)
    assert rules._dying_with_egg(mem, {**cur, 'egg_white_seen': True}) is False
    assert p.battle_menu_step(menu(EGG_MENU), mem) == [p.pad('b')]
    assert cur['survival']['egg_attempted'] is False
    assert mem['_records'][-1]['observed_metric']['conservation']['rule'] == 'enemy_copycat_egg'


def test_a_critical_general_still_uses_the_egg():
    cur, mem = fight(hp=rules.GENERAL_CRITICAL_RETREAT_HP)
    assert p.battle_menu_step(menu(EGG_MENU), mem) == [p.pad('a')]


@pytest.mark.parametrize('seen', [{'enemy_transform_observed': True}, {'enemy_summon_observed': True},
                                  {'card_summon_observed': True}, {'enemy': 'ブラマンジェ'}])
def test_the_hold_ends_once_the_copy_is_spent_or_for_another_egg(seen):
    cur, mem = fight()
    cur.update(seen)
    assert rules._copycat_egg_hold(mem, cur) is None


def test_every_copycat_general_is_covered():
    holders = [name for name, row in reference.GENERAL_STATS.items() if row[3] == 'まねっこ']
    assert len(holders) == 5
    for name in holders:
        cur, mem = fight(enemy=name)
        assert rules._copycat_egg_hold(mem, cur)['enemy'] == name


@pytest.mark.parametrize('side,enemy,opens', [
    ('defense', 'シフォン', False), ('defense', 'ブラマンジェ', True), ('attack', 'シフォン', True)])
def test_a_defence_does_not_open_a_menu_it_would_only_close(side, enemy, opens):
    cur, mem = fight(side, enemy=enemy)
    cur['resource_menu_observed'] = True      # the opening look is over
    panel = Screen([], None, '', kind='battle',
                   battle=Battle(enemy, 62, 'チコリ', 18), field_soldiers=(3, 6))
    p.battle_step(panel, mem)
    asked = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_requested']
    assert bool(asked) is opens


def test_a_kit_with_no_usable_card_does_not_fall_through_to_the_egg(monkeypatch):
    # The kit is judged empty only after the conserving check has passed.
    from docich.hanjuku.flows import battle_menus
    monkeypatch.setattr(battle_menus, '_confirmed_carried_kit', lambda mem, cur: [])
    cur, mem = fight('attack')
    assert p.battle_menu_step(menu(('たまごをつかう', 'きりふだ', 'たいきゃく')), mem) == [p.pad('b')]
    assert cur['survival']['cards_exhausted'] is True
    assert cur['survival']['egg_attempted'] is False


def test_an_ordinary_enemy_still_meets_the_egg_after_an_empty_kit(monkeypatch):
    from docich.hanjuku.flows import battle_menus
    monkeypatch.setattr(battle_menus, '_confirmed_carried_kit', lambda mem, cur: [])
    cur, mem = fight('attack', enemy='サフラン')
    assert p.battle_menu_step(menu(('たまごをつかう', 'きりふだ', 'たいきゃく')), mem) == [p.pad('a')]


@pytest.mark.parametrize('exhausted', [True, False])
def test_an_attacker_with_a_spent_kit_does_not_reopen_the_menu(exhausted):
    cur, mem = fight('attack')
    cur.update(resource_menu_observed=True, survival={
        'cards_exhausted': exhausted, 'cards_checked': 0, 'opens': 1, 'pending_opens': 0,
        'menu_ticks': 0, 'exhausted': False, 'egg_attempted': False})
    panel = Screen([], None, '', kind='battle',
                   battle=Battle('シフォン', 62, 'チコリ', 18), field_soldiers=(None, None))
    p.battle_step(panel, mem)
    asked = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_requested']
    assert bool(asked) is not exhausted
