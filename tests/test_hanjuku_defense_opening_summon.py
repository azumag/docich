"""守備戦の開幕で敵が召喚すると、戦闘パネルは1枚しか見えない。

g1742 2026-12-21 23:28-23:47 (第12話) は、2枚一致待ちのまま戦闘記録が
開かず、守備側だと分からないので毎ターン「こうげき」だけで4城を失った。
"""
import pytest

from docich.hanjuku.flows import battle_menus
from docich.hanjuku.flows.battle import adopt_opening_panel, battle_end, battle_step
from docich.hanjuku.flows.battle_menus import egg_battle_step
from docich.hanjuku.flows.prompts import observe_events
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import Battle, EggRow, Screen


def memory():
    return {'chapter': 12, 'tick': 100, '_records': [], 'egg_uses': {'ロックフォール': 0},
            'captured': ['バラタリア'],
            'plan': {'attack': {'general': None, 'castle': 'バラタリア',
                                'side': 'defense', 'step': None}}}


def panel(ally_hp=32, enemy_hp=27, ally='ロックフォール'):
    return Screen([], None, '', kind='battle',
                  battle=Battle('リゾット', enemy_hp, ally, ally_hp))


def summon_menu(ally='ロックフォール', ally_hp=32, labels=('こうげき', 'もうこうげき')):
    rows = [TextLine(176 + 16 * i, tuple((176 + 8 * j, ch) for j, ch in enumerate(word)))
            for i, word in enumerate(labels)]
    screen = Screen(rows, None, ''.join(labels), kind='egg_battle_menu')
    screen.menu_rows = rows
    screen.menu_cursor = 176
    screen.egg_rows = [EggRow(ally, ally_hp, 'ally', 176),
                       EggRow('テュポーン', 500, 'enemy', 200)]
    return screen


def decisions(mem):
    return [r.get('decision') for r in mem['_records']]


def opened():
    mem = memory()
    assert battle_step(panel(), mem) == []
    assert not mem.get('battle')
    mem['tick'] += 13
    return mem


def test_summon_menu_opens_the_record_from_the_single_panel():
    mem = opened()
    actions = egg_battle_step(summon_menu(), mem)
    cur = mem['battle']
    assert (cur['ally'], cur['enemy']) == ('ロックフォール', 'リゾット')
    assert (cur['side'], cur['castle']) == ('defense', 'バラタリア')
    assert cur['ally_hp'] == 32 and cur['ally_hp_positive_seen'] is True
    assert 'battle_opening_panel_adopted' in decisions(mem)
    assert 'battle_opening_panel' not in mem
    # 卵なしの守備将軍は「こうげき」を確定せず、おくのての行を探す。
    assert 'battle_egg_general_attack' not in decisions(mem)
    assert actions and all(a.get('buttons') != ['a'] for a in actions)


def test_a_lost_defense_is_booked_when_the_battle_ends():
    mem = opened()
    egg_battle_step(summon_menu(), mem)
    mem['battle']['ally_hp'] = 0
    battle_end(mem, 'map')          # 1枚目は暗転かもしれないため確定しない
    battle_end(mem, 'map')
    assert 'バラタリア' in mem['lost']
    assert 'バラタリア' not in mem['captured']


def test_a_zero_enemy_hp_reading_is_not_adopted():
    mem = memory()
    battle_step(panel(enemy_hp=0), mem)
    mem['tick'] += 13
    assert adopt_opening_panel(summon_menu(), mem) is None
    assert not mem.get('battle')


def test_an_unread_summon_panel_waits_for_the_next_frame():
    mem = opened()
    blank = summon_menu()
    blank.egg_rows = []
    assert adopt_opening_panel(blank, mem) is None
    assert 'battle_opening_panel' in mem
    assert adopt_opening_panel(summon_menu(), mem) is not None


def test_another_general_on_the_summon_panel_refuses_the_old_reading():
    mem = opened()
    assert adopt_opening_panel(summon_menu(ally='ドリアン'), mem) is None
    assert not mem.get('battle')


def test_an_old_panel_is_not_adopted():
    mem = opened()
    mem['tick'] += 100
    assert adopt_opening_panel(summon_menu(), mem) is None
    assert not mem.get('battle')


def test_returning_to_the_map_drops_the_panel():
    mem = opened()
    observe_events(Screen([], None, '', kind='map'), mem)
    assert 'battle_opening_panel' not in mem


def test_two_matching_panels_still_open_the_ordinary_record():
    mem = opened()
    battle_step(panel(), mem)
    assert mem['battle']['ally'] == 'ロックフォール'
    assert 'opening_panel_adopted' not in mem['battle']
    assert 'battle_opening_panel' not in mem


def chant():
    from pathlib import Path
    from docich.hanjuku.os_layer.phase import classify
    from docich.hanjuku.os_layer.pixels import read_png
    from docich.hanjuku.os_layer.screen import parse
    source = read_png(Path(__file__).resolve().parent / 'fixtures' / 'hanjuku'
                      / 'g1754-battle-chant.png').resized()
    return parse(source, phase=classify(source))


def pace(screen, mem):
    return battle_menus.summon_dialogue_pace(
        screen, mem, 'dialogue', screen.kind, [pad('a')], screen.text)


def test_a_chant_right_after_the_only_panel_starts_a_summon_scene():
    # g1754 2026-12-22 21:12:40-21:13:41: ラクレット died with his egg unused
    # because each page's A also confirmed his command box.
    mem = memory()
    battle_step(panel(), mem)
    mem['tick'] += 5
    pace(chant(), mem)
    assert mem['summon_scene'] is True
    page = Screen([], None, 'ロックフォールは ダメージを うけた', kind='text')
    for _ in range(battle_menus.SUMMON_DIALOGUE_LOOKS - 1):
        mem['tick'] += 1
        assert pace(page, mem) == []
    # The panel's age counts from the chant, so his own box can still adopt it.
    mem['tick'] += 36       # 44 after the panel, 39 after the chant
    egg_battle_step(summon_menu(), mem)
    assert mem['battle']['ally'] == 'ロックフォール'


def test_the_monster_line_counts_but_cannot_extend_the_panel_forever():
    mem = memory()
    battle_step(panel(), mem)
    line = Screen([], None, 'エッグモンスターが あらわれた', kind='text')
    first = mem['tick']
    while mem['tick'] - first < battle_menus.RECORDLESS_CHANT_TOTAL_TICKS + 20:
        mem['tick'] += 5
        pace(line, mem)
    assert mem['summon_scene'] is True
    assert (mem['battle_opening_panel']['tick'] - first
            <= battle_menus.RECORDLESS_CHANT_TOTAL_TICKS)


@pytest.mark.parametrize('age', [None, battle_menus.RECORDLESS_CHANT_TICKS + 1])
def test_a_chant_without_a_fresh_panel_is_not_a_fight(age):
    mem = memory()          # the monthly ritual plays the same chant
    if age is not None:
        battle_step(panel(), mem)
        mem['tick'] += age
    pace(chant(), mem)
    assert 'summon_scene' not in mem
