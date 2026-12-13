"""Chapter 9: only the hero (どうし) may retreat (owner 2026-11-09)."""
from docich.hanjuku.flows import battle_menus as B
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.os_layer.world import NAME


def cur(ally='アルテミス', hp=10):
    return {'ally': ally, 'enemy': 'ダークエルフ', 'castle': 'ロキュータ', 'side': 'attack',
            'ally_hp': hp, 'enemy_hp': 80, 'step': 'A:x:M1'}


def test_a_non_hero_general_may_not_retreat_in_chapter_9():
    mem = {'chapter': 9, '_records': [], 'battle': cur()}
    state = cur()
    assert B._retreat_forbidden(mem, state) is True


def test_the_hero_may_still_retreat_in_chapter_9():
    mem = {'chapter': 9, '_records': [], 'battle': cur(ally=NAME)}
    assert B._retreat_forbidden(mem, cur(ally=NAME)) is False


def test_other_chapters_are_also_hero_only():
    mem = {'chapter': 8, '_records': [], 'battle': cur()}
    assert B._retreat_forbidden(mem, cur()) is True


def test_unreadable_or_missing_names_fail_closed():
    mem = {'chapter': 8, '_records': [], 'battle': cur()}
    assert B._retreat_forbidden(mem, cur(ally=None)) is True
    assert B._retreat_forbidden(mem, cur(ally='')) is True


