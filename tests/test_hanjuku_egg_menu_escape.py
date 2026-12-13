"""Bounded escape for an egg battle menu whose rows read as unreadable.

Measured chapter 4 (4-B4, カシュー HP1 vs フォーリシア HP237): the box showed
もうこうげき/きりふだ with no readable row names; the bot returned no input and
the run ended input_stalled four times.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich.hanjuku.flows import battle_menus as B
from docich.hanjuku_screen import Screen


def _screen():
    return Screen(kind='egg_battle_menu', text='もうこうげききりふだ', hand=None, lines=[])


def _mem(sent=0, n=7):
    ident = repr(('カシュー', 'フォーリシア'))
    return {'battle': {'ally': 'カシュー', 'enemy': 'フォーリシア'},
            'egg_action': 'attack',
            'egg_menu_escape': {'ident': ident, 'n': n, 'sent': sent},
            '_records': []}


def test_unreadable_rows_get_bounded_up_nudges_then_a():
    s = _screen()
    mem = _mem()
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]
    assert B.egg_menu_escape(s, mem) == [B.pad('a')]
    assert any(r['decision'] == 'egg_menu_cursor_nudge' for r in mem['_records'])


def test_send_budget_is_bounded_per_battle():
    s = _screen()
    mem = _mem(sent=B.EGG_MENU_ESCAPE_SENDS)
    # Nudges may still run, but no further A is sent once the budget is spent.
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]
    assert B.egg_menu_escape(s, mem) is None


def test_a_non_egg_menu_is_left_alone():
    s = Screen(kind='battle_menu', text='こうげき', hand=None, lines=[])
    mem = _mem()
    assert B.egg_menu_escape(s, mem) is None


def test_carried_card_rearm_wait_is_not_forced_into_attack():
    s = _screen()
    mem = _mem()
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_scroll=3,
                         summon_card_recenter=1, summon_card_rearms=1,
                         summon_card_exhausted_tick=0)
    assert B.egg_menu_escape(s, mem) is None


def test_spent_card_reveal_failure_allows_the_bounded_escape():
    s = _screen()
    mem = _mem()
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_reveal_failed=True)
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]


def test_carried_card_without_an_owned_card_wait_allows_the_escape():
    s = _screen()
    mem = _mem()
    mem['battle'].update(planned_cards=['エンジェリン'])
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]


def test_open_limit_is_not_an_owned_card_wait():
    s = _screen()
    mem = _mem()
    mem['battle'].update(planned_cards=['エンジェリン'],
                         summon_card_open_counts={'エンジェリン': B.SUMMON_CARD_OPEN_LIMIT},
                         summon_card_scroll=B.SUMMON_CARD_SCROLL_LIMIT,
                         summon_card_rearms=0,
                         summon_card_exhausted_tick=0)
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]


def test_defense_side_carried_card_is_not_an_owned_card_wait():
    s = _screen()
    mem = _mem()
    mem['battle'].update(planned_cards=['エンジェリン'], side='defense',
                         summon_card_scroll=B.SUMMON_CARD_SCROLL_LIMIT,
                         summon_card_rearms=0,
                         summon_card_exhausted_tick=0)
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]


def test_use_egg_action_is_not_an_owned_card_wait_even_with_rearm_state():
    s = Screen(kind='egg_battle_menu', text='もうこうげきたまごをつかう', hand=None, lines=[])
    mem = _mem()
    mem['egg_action'] = 'use_egg'
    mem['battle'].update(planned_cards=['エンジェリン'], summon_card_recenter=2)
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]


def test_rearm_grace_without_a_visible_card_row_is_still_owned():
    s = Screen(kind='egg_battle_menu', text='もうこうげきたまごをつかう', hand=None, lines=[])
    mem = _mem()
    mem['tick'] = 0
    mem['battle'].update(planned_cards=['エンジェリン'],
                         summon_card_scroll=B.SUMMON_CARD_SCROLL_LIMIT,
                         summon_card_rearms=1,
                         summon_card_exhausted_tick=0)
    assert B.egg_menu_escape(s, mem) is None


def test_row_unread_stall_is_still_owned():
    s = _screen()
    mem = _mem()
    mem['battle'].update(planned_cards=['エンジェリン'],
                         summon_card_row_unread_stall={'scope': ['エンジェリン'], 'observations': 1})
    assert B.egg_menu_escape(s, mem) is None


def test_rearm_state_without_a_bounded_tick_is_not_owned():
    s = Screen(kind='egg_battle_menu', text='もうこうげきたまごをつかう', hand=None, lines=[])
    mem = _mem()
    mem['tick'] = 0
    mem['battle'].update(planned_cards=['エンジェリン'],
                         summon_card_scroll=B.SUMMON_CARD_SCROLL_LIMIT,
                         summon_card_rearms=1)
    assert B.egg_menu_escape(s, mem) == [B.pad('up')]
