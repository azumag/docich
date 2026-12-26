"""A summon that keeps wearing the enemy down is not sent back (g1874 2026-12-26 15:51, v2359)."""
from types import SimpleNamespace

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus


def _screen(name, hp, ally_hp):
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + i * 16)
                   for i, s in enumerate(['ふくらむ', 'シャウト', 'たまごに もどれ'])],
        egg_rows=[SimpleNamespace(name='バルーンフィンチ', hp=ally_hp, side='ally'),
                  SimpleNamespace(name=name, hp=hp, side='enemy')], menu_cursor=160)


def _fight(turns, mem):
    """The turn at which the summon is sent back, or None."""
    for turn, (name, hp) in enumerate(turns):
        mem['tick'] = turn
        menus.monster_menu_step(_screen(name, hp, 1000 + turn), mem)
        mem['battle']['monster_menu_choices'] = mem['battle'].get('monster_menu_choices', 0) + 1
        if mem['battle'].get('monster_menu_total_cap_logged'):
            return turn
    return None


def _memory():
    return {'chapter': 3, '_records': [], 'battle': {'ally': 'ポセイドン', 'enemy': 'プリンス'}}


def test_a_winning_summon_is_not_counted_out():
    turns = ([('ハーフドラゴン', 135)] * 12 + [('ベビーモス', hp) for hp in (136, 136, 68, 34, 17)]
             + [('エルフドラゴン', hp) for hp in (147, 147, 73)] * 1
             + [('プリンス', hp) for hp in (100, 87, 76, 66, 57, 49, 42) for _ in range(5)])
    assert len(turns) > menus.MONSTER_MENU_TOTAL_CHOICES
    assert _fight(turns, _memory()) is None


def test_a_summon_that_gets_nowhere_still_goes_back():
    assert _fight([('プリンス', 100)] * 60, _memory()) is not None


def test_two_names_read_in_turn_do_not_keep_it_out():
    assert _fight([('プリンス', 100), ('プリソス', 100)] * 60, _memory()) is not None


def test_healing_and_losing_the_same_hp_is_no_progress():
    assert _fight([('プリンス', 100), ('プリンス', 80)] * 60, _memory()) is not None
