"""B never closes a summon command box: climb back from its bottom page."""
from pathlib import Path

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide
from docich.hanjuku_speedrun.hanjuku_policy import pad
from docich.hanjuku_speedrun.hanjuku_screen import parse

BOX = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/sim-ch11-summon-box-bottom.png'
UP = [pad('up')] * 4


def box():
    return parse(read_png(BOX).resized())


def fight(**survival):
    return {'battle': {'ally': 'キャロット', 'enemy': 'ハバティー', 'summon_scene': True,
                       'survival': survival}}


def test_a_closing_b_becomes_a_climb_and_okunote_stays_open():
    # On a castle defence おくのて sits below たいきゃく: this page proves nothing.
    screen, mem = box(), fight()
    mem['battle']['okunote_summon_preempt'] = {'opens': 0, 'downs': 4}
    assert screen.kind == 'battle_menu'
    assert battle_menus.summon_box_return(screen, mem, screen.kind, [pad('b')]) == UP
    assert mem['battle']['okunote_summon_preempt'] == {'opens': 0, 'downs': 4}


def test_a_dialogue_hold_never_confirms_the_retreat_row():
    screen, mem = box(), fight(exhausted=True)
    hold = [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]
    assert battle_menus.summon_box_return(screen, mem, screen.kind, hold) == UP


def test_a_spent_rescue_that_waits_climbs_too_but_only_so_often():
    screen, mem = box(), fight(exhausted=True)
    sent = [battle_menus.summon_box_return(screen, mem, screen.kind, []) for _ in range(8)]
    assert sent == [UP] * 6 + [[], []]
    battle_menus.summon_box_return(screen, mem, 'egg_battle_menu', [])
    assert battle_menus.summon_box_return(screen, mem, screen.kind, []) == UP


def test_a_choice_on_the_box_is_kept():
    screen, mem = box(), fight()
    choice = [pad('up'), {'type': 'wait', 'ms': 60}, pad('a')]
    assert battle_menus.summon_box_return(screen, mem, screen.kind, choice) == choice


def test_the_bot_climbs_on_the_real_frame():
    mem = fight(exhausted=True, exhausted_closed=True, exhausted_recloses=6, menu_ticks=13)
    actions, _ = decide(read_png(BOX).resized(), {'policy': {'chapter': 11, **mem}})
    assert actions == UP


def test_the_chapter_12_climb_keeps_its_own_box():
    screen, mem = box(), fight(exhausted=True)
    mem['battle']['human_command_scroll'] = {'active': True, 'ups': 2}
    assert battle_menus.summon_box_return(screen, mem, screen.kind, []) == []
