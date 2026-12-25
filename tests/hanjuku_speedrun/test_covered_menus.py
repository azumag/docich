from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.os_layer.commands import menu_to
from docich.hanjuku_speedrun.hanjuku.os_layer.font import TextLine
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.readers import is_camp_menu
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import _FIELD_MENUS, _uncovered_menus, parse

FIXTURES = Path(__file__).parents[1] / 'fixtures' / 'hanjuku'


def lines(*words, x=72, top=31):
    return [TextLine(top + 16 * i, tuple((x + 8 * k, ch) for k, ch in enumerate(word)))
            for i, word in enumerate(words)]


def covered(word):
    return word[0] + '\ufffd' * (len(word) - 1)


def test_an_army_standing_on_the_first_row_does_not_hide_the_camp_menu():
    screen = parse(read_png(FIXTURES / 'g1841-ch12-camp-menu-army-over-first-row.png').resized())
    assert is_camp_menu(screen)
    assert screen.kind == 'text'
    assert menu_to(screen, 'いどう') == 'here'
    assert menu_to(screen, 'ステータス') not in (None, 'here')


def test_a_fort_standing_on_the_castle_menu_does_not_hide_the_general_list():
    screen = parse(read_png(FIXTURES / 'g1841-ch12-general-list-fort-over-first-row.png').resized())
    assert screen.kind == 'general_list'
    assert menu_to(screen, 'グレイ') == 'here'


@pytest.mark.parametrize('menu, row', [(m, i) for m in _FIELD_MENUS for i in range(len(m))])
def test_any_one_covered_row_is_written_back(menu, row):
    words = list(menu)
    words[row] = covered(words[row])
    assert [line.text for line in _uncovered_menus(lines(*words))] == list(menu)


def test_two_covered_rows_and_a_covered_mark_are_written_back():
    camp, castle = _FIELD_MENUS[0], _FIELD_MENUS[1]
    shown = _uncovered_menus(lines(covered(camp[0]), covered(camp[1]), *camp[2:]))
    assert [line.text for line in shown] == list(camp)
    assert [line.text for line in _uncovered_menus(lines('しゅつけ', 'ステータス'))] == list(castle)


def test_other_words_are_left_alone():
    for words in (('しゅつじん', 'ステータス'), ('\ufffd\ufffd', 'ステータス'), ('しゅつげき', '\ufffd\ufffd'),
                  ('いど', 'ステ', 'キャ', 'きかん'), *_FIELD_MENUS):
        given = lines(*words)
        assert _uncovered_menus(given) == given
