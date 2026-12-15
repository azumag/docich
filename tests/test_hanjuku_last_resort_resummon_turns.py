"""g1639 2026-12-15 22:44 第12話 ミモザ: the last-resort resummon got no turns.

The one last-resort resummon fired because the 40-choice total cap had
blocked the egg, and the same cap (41 > 40) made the resummoned monster's
very first menu return it (HP 100 vs 47), so the general fell at HP 8.
"""
from docich.hanjuku.flows import battle_menus as menus
from test_hanjuku_boss_egg_use import _boss_mem, _egg_menu
from test_hanjuku_egg_resummon_block import monster_screen


def test_last_resort_resummon_gets_its_own_monster_turns(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = _boss_mem(ally_hp=10, enemy_hp=66, uses=4)
    mem['battle'].update(egg_resummon_blocked='total_cap', egg_selected=1,
                         egg_summon_seen=True,
                         monster_menu_choices=menus.MONSTER_MENU_TOTAL_CHOICES + 1)
    assert menus.egg_battle_step(_egg_menu(cursor=176, ally_hp=10, enemy_hp=170), mem) == [menus.pad('down')]
    assert menus.egg_battle_step(_egg_menu(cursor=208, ally_hp=10, enemy_hp=170), mem) == [menus.pad('a')]
    assert mem['battle']['egg_resummon_last_resort_used'] is True

    menus.monster_menu_step(monster_screen(), mem)
    assert mem['monster_menu_choice'] != 'retreat'
    assert mem['battle']['monster_menu_choices'] <= menus.MONSTER_MENU_TOTAL_CHOICES
    # Still exactly one resummon per battle.
    assert mem['battle']['egg_resummon_blocked'] == 'total_cap'
