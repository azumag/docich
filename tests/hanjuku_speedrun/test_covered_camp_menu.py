from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.os_layer.commands import menu_to
from docich.hanjuku_speedrun.hanjuku.os_layer.font import TextLine
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.readers import is_camp_menu
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import _uncovered_camp_menu, parse

FIXTURES = Path(__file__).parents[1] / 'fixtures' / 'hanjuku'
MENU = ('いどう', 'ステータス', 'キャンプ', 'きかん')


def lines(*words, x=72, top=31):
    return [TextLine(top + 16 * i, tuple((x + 8 * k, ch) for k, ch in enumerate(word)))
            for i, word in enumerate(words)]


def test_an_army_standing_on_the_first_row_does_not_hide_the_menu():
    frame = read_png(FIXTURES / 'g1841-ch12-camp-menu-army-over-first-row.png').resized()
    screen = parse(frame)
    assert is_camp_menu(screen)
    assert screen.kind == 'text'
    assert menu_to(screen, 'いどう') == 'here'
    assert menu_to(screen, 'ステータス') not in (None, 'here')


@pytest.mark.parametrize('row', range(4))
def test_any_one_covered_row_is_written_back(row):
    words = list(MENU)
    words[row] = words[row][0] + '\ufffd' * (len(words[row]) - 1)
    fixed = _uncovered_camp_menu(lines(*words))
    assert [line.text for line in fixed] == list(MENU)


def test_two_unread_rows_and_other_menus_are_left_alone():
    two = lines('いど', 'ステ', 'キャンプ', 'きかん')
    assert _uncovered_camp_menu(two) == two
    castle = lines('しゅつげき', 'ステータス', 'ちくじょう', 'ぼしゅう')
    assert _uncovered_camp_menu(castle) == castle
    whole = lines(*MENU)
    assert _uncovered_camp_menu(whole) == whole
