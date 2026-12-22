"""A last resort that does not hurt the summon is not repeated.

g1163 2026-11-13 19:28-19:41: five ``battle_okunote_last_resort`` records in
one defence with the enemy summon stuck at 27 HP while the ally went 32 -> 0.
"""
import pytest

from docich.hanjuku.flows import battle_menus


def test_a_stalled_last_resort_is_not_repeated():
    cur = {'enemy_hp': 27}
    assert battle_menus._okunote_last_resort_gate(cur, True, 100) is True
    assert cur['okunote_last_resort_enemy_hp'] == 27
    assert battle_menus._okunote_last_resort_gate(
        cur, True, 100 + battle_menus.LAST_RESORT_STALL_TICKS) is False
    assert cur['okunote_last_resort_failed'] is True


def test_a_same_turn_reuse_is_allowed():
    """The owner's reuse rule: the menu just reopened, the effect is pending."""
    cur = {'enemy_hp': 27}
    assert battle_menus._okunote_last_resort_gate(cur, True, 100) is True
    assert battle_menus._okunote_last_resort_gate(cur, True, 110) is True


def test_a_last_resort_after_damage_is_allowed():
    cur = {'enemy_hp': 20, 'okunote_last_resort_enemy_hp': 27}
    assert battle_menus._okunote_last_resort_gate(cur, True, 500) is True
    assert cur['okunote_last_resort_enemy_hp'] == 20


def test_no_last_resort_passes_through():
    assert battle_menus._okunote_last_resort_gate({}, False) is False


def test_a_protected_general_keeps_the_last_resort_longer():
    """Owner 2026-12-22: 退却が許されている将軍は奥の手で最後まで抵抗する。"""
    cur = {'enemy_hp': 27, 'ally': 'ゼウス'}
    limit = battle_menus.LAST_RESORT_STALL_TICKS
    assert battle_menus._okunote_last_resort_gate(cur, True, 100) is True
    draws = battle_menus.OKUNOTE_LAST_STAND_DRAWS
    got = [battle_menus._okunote_last_resort_gate(cur, True, 100 + limit * n)
           for n in range(1, draws + 1)]
    assert got == [True] * (draws - 1) + [False]


@pytest.mark.parametrize('name', ['アクアビット', 'ラ ターシュ'])
def test_owner_excluded_generals_use_the_normal_last_resort_stop(name):
    cur = {'enemy_hp': 27, 'ally': name}
    limit = battle_menus.LAST_RESORT_STALL_TICKS
    assert battle_menus._okunote_last_resort_gate(cur, True, 100) is True
    assert battle_menus._okunote_last_resort_gate(cur, True, 100 + limit) is False
    assert cur['okunote_last_resort_failed'] is True
