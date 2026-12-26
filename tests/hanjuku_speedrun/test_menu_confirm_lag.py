"""The A follows the cursor in one look: X menu, castle list, card list (owner 2026-12-26, v2378)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus, map as M
from docich.hanjuku_speedrun.hanjuku.os_layer import commands
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from .test_boss_box_one_look import _policy
from .test_hanjuku_season_king_panel import FIXTURES


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _screen(name):
    return parse(read_png(FIXTURES / f'g1874-{name}.png').resized())


def _presses(actions):
    return [a['buttons'][0] for a in actions if a['type'] == 'pad']


def _jump(phase, source='ビクトリア'):
    order = {'step': 'J1', 'source': source, 'target': '四季王城(北西)', 'cards': [], 'note': '', 'after': ()}
    return {'chapter': 4, 'active': 'J1', 'tick': 10, '_records': [], 'orders': {'J1': 'pending'},
            'chart_plan': {'orders': [order]}, 'cursor': [400, 400],
            'castle_jump': {'step': 'J1', 'source': source, 'phase': phase, 'age': 0, 'total': 0, 'tick': 0,
                            'menu_presses': 1}}


def test_the_first_press_of_a_fresh_x_menu_is_a_harmless_one():
    screen, mem = _screen('x-menu-greeting'), _jump('menu')
    actions = commands.main_menu_wake(screen, M.castle_jump_step(screen, mem, None))
    assert _presses(actions) == ['left', 'down', 'down', 'a']
    assert mem['castle_jump']['phase'] == 'list'
    state = {'step': 5, 'screen_kind': 'main_menu',
             'menu_navigation_reading': {**commands.menu_navigation_reading(screen), 'step': 5}}
    assert commands.menu_navigation_feedback(state, actions) is True      # still the short interval
    assert _presses(commands.main_menu_wake(screen, [commands.pad('b')])) == ['left', 'b']


def test_an_awake_x_menu_needs_no_extra_press():
    screen, mem = _screen('x-menu-awake'), _jump('menu')
    assert _presses(commands.main_menu_wake(screen, M.castle_jump_step(screen, mem, None))) == ['down', 'a']
    assert commands.main_menu_wake(_screen('x-menu-greeting'), []) == []


def test_a_menu_still_open_is_read_again_before_the_second_a():
    mem = _jump('list')
    mem['castle_jump']['age'] = 2
    assert _presses(M.castle_jump_step(_screen('x-menu-awake'), mem, None)) == ['down', 'a']
    assert mem['castle_jump']['age'] == 0 and mem['castle_jump']['menu_presses'] == 2


@pytest.mark.parametrize('source, downs', [('アルマムーン', 0), ('マラコビア', 1), ('ビクトリア', 4), ('アルカ', 6)])
def test_the_castle_is_selected_in_the_look_that_walks_to_it(source, downs):
    mem = _jump('list', source)
    assert _presses(M.castle_jump_step(_screen('castle-list-ch4'), mem, None)) == ['down'] * downs + ['select']
    assert mem['castle_jump']['phase'] == 'confirm' and mem['castle_jump']['select_word'] == source


def _reopened(before, spent='フットバース'):
    policy = _policy('ラズベリー', cards_selected=[spent], planned_cards=list(before))
    policy['battle']['card_flow'] = {'card': spent, 'stage': 'list', 'announce_retried': True,
                                     'announce_retry_card': spent, 'summon_reconcile': True,
                                     'names_at_select': list(before), 'enemy_hp_at_open': 125}
    policy['_records'] = []
    return policy


def test_a_whole_list_less_the_spent_card_is_believed_at_once():
    mem = _reopened(['フットバース', 'クースカン', 'グリンボー'])
    assert battle_menus.card_list_step(_screen('card-list-one-spent'), mem)
    assert mem['battle']['cards_used'] == ['フットバース']


def test_a_list_that_misses_another_row_waits_for_a_second_look():
    mem = _reopened(['フットバース', 'クースカン', 'グリンボー', 'イッテツーン'])
    assert battle_menus.card_list_step(_screen('card-list-one-spent'), mem) == []
    assert mem['battle']['cards_used'] == []


@pytest.mark.parametrize('before, spent', [
    (['クースカン', 'グリンボー', 'フットバース'], 'フットバース'),       # only the last row is gone
    (['クースカン', 'グリンボー', 'グリンボー'], 'グリンボー')])
def test_a_last_row_that_may_be_unread_waits_for_a_second_look(before, spent):
    mem = _reopened(before, spent)
    assert battle_menus.card_list_step(_screen('card-list-one-spent'), mem) == []
    assert mem['battle']['cards_used'] == []


def test_the_normal_game_keeps_its_presses(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    screen = _screen('x-menu-greeting')
    assert _presses(commands.main_menu_wake(screen, M.castle_jump_step(screen, _jump('menu'), None))) == ['down', 'down']
