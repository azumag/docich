"""A command row is confirmed in the observation that reaches it (owner 2026-12-25)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_bot
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png

BOTTOM = (Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'
          / 'g1190-battle-menu-scrolled-bottom.png')
GAP = {'type': 'wait', 'ms': menus.MENU_MOVE_RELEASE_MS}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def box(cursor=160, hand=None):
    line = lambda known, y: type('Line', (), {'known': known, 'y': y})()
    row = lambda name, hp, side: type('Row', (), {'name': name, 'hp': hp, 'side': side})()
    return type('Screen', (), {
        'menu_rows': [line(s, 160 + 16 * i) for i, s in enumerate(('ゾンビパンチ', 'ケアル', 'たまごに もどれ'))],
        'egg_rows': [row('ゾンビ', 300, 'ally'), row('ヒュドラ', 500, 'enemy')],
        'menu_cursor': cursor, 'hand': hand})()


def memory():
    return {'chapter': 7, 'tick': 5, '_records': [], 'battle': {
        'enemy': 'ボス', 'ally': 'ビシソワーズ', 'enemy_hp': 500, 'ally_hp': 80, 'start_enemy_hp': 500,
        'start_ally_hp': 80, 'side': 'attack', 'step': 'S1', 'castle': 'ボス', 'planned_cards': []}}


def test_a_summons_skill_is_chosen_without_a_second_look():
    mem, screen = memory(), box(cursor=192)
    first = menus.monster_menu_step(screen, mem)
    assert {a['buttons'][0] for a in first if a['type'] == 'pad'} == {'up'}
    moves, confirm = menus.chain_confirm(menus.monster_menu_step, screen, mem, first)
    assert moves == [*first, GAP] and confirm == [pad('a')]
    assert mem['_summon_turn_hold'] is True                       # the long A hold still follows
    assert screen.menu_cursor == 192


def test_the_command_box_goes_out_as_one_run():
    cur = {'ally': 'ココット', 'enemy': 'リースリング', 'ally_hp': 5, 'enemy_hp': 4, 'start_ally_hp': 24,
           'start_enemy_hp': 37, 'side': 'attack', 'planned_cards': ['ハリケーン'], 'cards_used': [],
           'cards_selected': [], 'cards_missing': [], 'card_evidence_version': 1}
    actions, _ = hanjuku_bot.decide(read_png(BOTTOM), {
        'chapter': 4, 'screen_kind': 'text',
        'policy': {'chapter': 4, 'battle': cur, 'egg_uses': {'ココット': 3}}})
    assert actions == [pad('up'), GAP, pad('a')]


@pytest.mark.parametrize('second', [[], [pad('down')], [pad('b')]])
def test_anything_but_a_keeps_the_plain_move_and_the_memory(second):
    def step(screen, mem):
        mem['n'], mem['row']['x'] = 9, 9
        return second
    mem = {'n': 1, 'row': {'x': 1}}
    assert menus.chain_confirm(step, box(), mem, [pad('down')]) == ([], [pad('down')])
    assert mem == {'n': 1, 'row': {'x': 1}, 'command_box_tick': 0}


@pytest.mark.parametrize('screen,moves,flag', [
    (box(None), [pad('down')], '1'), (box(192), [pad('down')], '1'), (box(), [pad('a')], '1'),
    (box(hand=(1, 2, 3, 4)), [pad('down')], '1'), (box(), [], '1'), (box(), [pad('down')], '0')])
def test_an_unknown_landing_row_is_looked_at_first(monkeypatch, screen, moves, flag):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    assert menus.chain_confirm(lambda *_: [pad('a')], screen, {}, moves) == ([], moves)


def test_a_box_that_did_not_answer_is_looked_at_before_the_a():
    """g1841 15:46:31 2026-12-25: the second blind run hatched グレイ's egg instead of playing his card."""
    mem, step = {'tick': 5}, lambda *_: [pad('a')]
    assert menus.chain_confirm(step, box(), mem, [pad('down')])[1] == [pad('a')]
    mem['tick'] = 6
    assert menus.chain_confirm(step, box(), mem, [pad('down')]) == ([], [pad('down')])
    mem['tick'] = 20
    assert menus.chain_confirm(step, box(), mem, [pad('down')])[1] == [pad('a')]


def test_the_box_that_opened_with_the_fight_is_looked_at_once():
    mem = {'tick': 5, 'battle': {'opening_box_fresh': True}}
    step = lambda *_: [pad('a')]
    assert menus.chain_confirm(step, box(), mem, [pad('down')]) == ([], [pad('down')])
    mem['tick'] = 20
    assert menus.chain_confirm(step, box(), mem, [pad('down')])[1] == [pad('a')]
