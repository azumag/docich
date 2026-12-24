"""Nobody falls with an unused egg or card he could have used (owner 2026-12-25)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.judgment import battle as rules
from docich.hanjuku_speedrun.hanjuku_screen import Battle, Screen
from .test_hanjuku_attack_defender_successor import CASTLE, decisions, memory
from .test_hanjuku_combat_strength import duel, menu


def worn(monkeypatch, hp, side='attack', flag='1'):
    """g1841 02:02:57: エシャロット 46 stormed ながはま against ミモザ 66."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    cur = duel(ally='エシャロット', enemy='ミモザ', hp=hp, enemy_hp=66)
    cur.update(side=side, start_ally_hp=46, start_enemy_hp=66)
    return cur, {'chapter': 8, 'battle': cur, '_records': []}


@pytest.mark.parametrize('hp,held', [(46, True), (31, True), (30, False)])
def test_the_egg_is_released_one_clash_before_the_end(monkeypatch, hp, held):
    cur, mem = worn(monkeypatch, hp)
    assert (rules._thought_zero_egg_conservation(mem, cur) is not None) is held
    if not held:
        assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem) == [p.pad('a')]


@pytest.mark.parametrize('extra', [{'side': 'defense'}, {'flag': '0'}])
def test_the_hold_stays_elsewhere(monkeypatch, extra):
    cur, mem = worn(monkeypatch, 30, **extra)
    assert rules._thought_zero_egg_conservation(mem, cur) is not None


@pytest.mark.parametrize('hp,flag,opened', [(89, '1', True), (80, '1', False), (89, '0', False)])
def test_the_next_defender_at_full_hp_is_met_at_once(monkeypatch, hp, flag, opened):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    mem = memory()
    p.battle_step(Screen([], None, '', kind='battle', battle=Battle('バーミセリ', hp, 'ココット', 9),
                         field_soldiers=(None, None)), mem)
    assert bool(decisions(mem, 'attack_defender_successor')) is opened
    assert (mem['battle']['enemy'] == 'バーミセリ') is opened and mem['battle']['castle'] == CASTLE
