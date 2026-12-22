"""v2145: the scenes that lost their A hold on 2026-12-22 (g1754).

g1754-ritual-dance / -chant: the paid full recovery at 15:50:52-15:51:05, five
priests, tapped A 67 ms throughout. g1754-battle-chant: 15:54:07, held by the
command opener. g1754-summon-attack-line / -damage-line: 15:59:13 / 15:59:41.
"""
from pathlib import Path

import pytest

from docich.hanjuku.flows import battle_menus, egg_recovery, month
from docich.hanjuku.os_layer.commands import (BATTLE_TEXT_HOLD_A_FRAMES,
                                              FAST_FORWARD_HOLD_A_FRAMES,
                                              SUMMON_TURN_HOLD_A_FRAMES,
                                              SUMMON_TURN_HOLD_DELAY_MS,
                                              SUMMON_TURN_HOLD_TICKS, hold_a, pad)
from docich.hanjuku.os_layer.phase import classify
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import Screen, egg_chant_line, parse
from docich.hanjuku.state.session_phases import MonthSubStage
from docich.hanjuku_bot import decide
from docich.hanjuku_font import TextLine

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'hanjuku'
SCENE, BATTLE = hold_a(FAST_FORWARD_HOLD_A_FRAMES), hold_a(BATTLE_TEXT_HOLD_A_FRAMES)


def frame(name):
    return read_png(FIXTURES / f'g1754-{name}.png').resized()


def native(name):
    source = frame(name)
    return parse(source, phase=classify(source))


@pytest.mark.parametrize('name', ['ritual-dance', 'ritual-chant'])
def test_a_paid_ritual_with_five_priests_is_fast_forwarded(name):
    screen = native(name)
    assert screen.kind == 'text' and screen.red_curtain_scene
    assert not screen.priest_ritual_scene   # the single-priest probe misses it
    sub = {'kind': 'egg', 'stage': MonthSubStage.RECOVERING, 'gold_before': 4516}
    assert egg_recovery._egg_recovery_step(screen, {}, sub) == [SCENE]


def test_an_unpaid_ritual_scene_keeps_the_short_confirm():
    sub = {'kind': 'egg', 'stage': MonthSubStage.CHOOSING}
    assert egg_recovery._egg_recovery_step(native('ritual-dance'), {}, sub) == [pad('a')]


@pytest.mark.parametrize('pending', [
    {'command_open_pending': {'owner': 'egg', 'waits': 0}},
    {'card_flow': {'stage': 'menu', 'card': 'ゼンマイン'}},
    {},
], ids=['command-opening', 'card-opening', 'no-owner'])
def test_the_battle_chant_is_fast_forwarded_without_spending_the_openers(pending):
    source = frame('battle-chant')
    assert egg_chant_line(parse(source, phase=classify(source)))
    battle = {'ally': 'カイン', 'enemy': 'ビシソワーズ', 'ally_hp': 40, 'enemy_hp': 40,
              'start_ally_hp': 40, 'start_enemy_hp': 40, 'side': 'defense',
              'cards_used': [], 'cards_selected': [], 'cards_missing': [], **pending}
    actions, _ = decide(source, {'chapter': 12, 'policy': {'chapter': 12, 'battle': battle}})
    assert actions == [SCENE]


def test_a_summon_attack_line_is_fast_forwarded_but_its_damage_page_is_paced():
    def pace(name):
        screen = native(name)
        mem = {'battle': {'summon_scene': True}}
        return battle_menus.summon_dialogue_pace(screen, mem, 'dialogue', screen.kind, [], name)
    assert pace('summon-attack-line') == [BATTLE]
    assert pace('summon-damage-line') == []


@pytest.mark.parametrize('name', ['summon-attack-line', 'summon-damage-line', 'ritual-dance'])
def test_other_lines_are_not_the_chant(name):
    assert not egg_chant_line(native(name))


@pytest.mark.parametrize('box', battle_menus.SUMMON_BOX_KINDS)
def test_a_summon_fight_without_a_battle_record_stays_a_summon_scene(box):
    # g1754 2026-12-22 16:14:53-16:16:44: the defence's opening panel was never
    # read, so there was no battle record and every page was tapped for 100 ms.
    mem = {}
    battle_menus._summon_scene(mem)
    menu = Screen([], None, 'かぼちゃ', kind=box)
    choice = [pad('a')]
    assert battle_menus.summon_dialogue_pace(menu, mem, 'battle', box, choice, 'box') is choice
    line = native('summon-attack-line')
    assert battle_menus.summon_dialogue_pace(
        line, mem, 'dialogue', line.kind, [pad('a')], 'line') == [BATTLE]
    # The scene ends with the first screen outside it.
    field = Screen([], None, '', kind='map')
    battle_menus.summon_dialogue_pace(field, mem, 'field', 'map', [], 'map')
    assert 'summon_scene' not in mem


def test_the_human_panel_after_a_recordless_summon_fight_is_not_a_summon_scene():
    mem = {}
    battle_menus._summon_scene(mem)
    mem['battle'] = {'ally': 'ショコラ', 'enemy': 'サムソー'}     # opened by this panel
    battle_menus.summon_dialogue_pace(
        Screen([], None, '', kind='battle'), mem, 'battle', 'battle', [], 'panel')
    assert 'summon_scene' not in mem
    assert not mem['battle'].get('summon_scene')


@pytest.mark.parametrize('text,worded', [
    ('8ねん 5のつき 182G', False), ('8ねん 5のつき', False), ('', False),
    ('8ねん 5のつき 182G「わたしのなは', True), ('それではこうこくを', True),
])
def test_only_a_page_with_words_is_turned_instead_of_held(text, worded):
    assert month._worded_page(Screen([], None, text, kind='text')) is worded


def attack_box(row, kind='egg_battle_menu'):
    lines = [TextLine(24 + 16 * i, tuple((168 + 8 * j, c) for j, c in enumerate(word)))
             for i, word in enumerate(('こうげき', 'もうこうげき', 'たまごをつかう'))]
    screen = Screen(lines, None, 'こうげきもうこうげきたまごをつかう', kind=kind)
    screen.menu_cursor = 24 + 16 * row
    return screen


def held(actions):
    return [*actions, {'type': 'wait', 'ms': SUMMON_TURN_HOLD_DELAY_MS},
            {**hold_a(SUMMON_TURN_HOLD_A_FRAMES), 'until': 'command'}]


@pytest.mark.parametrize('row,follows', [(0, True), (1, True), (2, False)])
def test_only_an_attack_row_of_the_egg_battle_box_is_followed_by_a_turn_hold(row, follows):
    choice = [pad('a')]
    got = battle_menus.summon_turn_hold(attack_box(row), {}, 'egg_battle_menu', choice)
    assert got == (held(choice) if follows else choice)


def test_the_hold_counts_its_own_time_and_forgets_the_predicted_row():
    mem = {'tick': 10, '_summon_turn_hold': True, 'monster_menu_cursor': 40}
    menu, choice = Screen([], None, '', kind='monster_menu'), [pad('a')]
    assert battle_menus.summon_turn_hold(menu, mem, 'monster_menu', choice) == held(choice)
    # MONSTER_STALL_SAME_TURN_TICKS / LAMPKIN_SEND_WINDOW: the next box, seen on
    # the second observation after this one, is not this box drawn again.
    assert mem.pop('summon_turn_held') is True
    assert mem == {'tick': 10 + SUMMON_TURN_HOLD_TICKS}
    # The mark belongs to one observation only.
    assert battle_menus.summon_turn_hold(menu, mem, 'monster_menu', choice) is choice


@pytest.mark.parametrize('key', [
    'enemy_general_menu', 'enemy_general_menu_pending', 'enemy_status_menu'])
def test_the_enemys_own_box_gets_no_turn_hold(key):
    choice = [pad('a')]
    assert battle_menus.summon_turn_hold(
        attack_box(0), {key: {'waits': 9}}, 'egg_battle_menu', choice) is choice


@pytest.mark.parametrize('kind,actions', [
    ('egg_battle_menu', []), ('egg_battle_menu', [pad('down')]), ('egg_battle_menu', [pad('b')]),
    ('egg_battle_menu_pending', [pad('a')]), ('battle_menu', [pad('a')]), ('text', [pad('a')])])
def test_other_inputs_and_screens_get_no_turn_hold(kind, actions):
    assert battle_menus.summon_turn_hold(
        attack_box(0, kind), {'_summon_turn_hold': True}, kind, actions) is actions
