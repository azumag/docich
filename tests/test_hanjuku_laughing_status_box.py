"""わらいころげてる fills the status row, so the game draws it without !!.

g1742 (Oregano against とうめいにんげん) kept this box as a sliding panel and
sent no key until the corner ended on input_stalled.  The frame is that save.
"""
from pathlib import Path

import pytest

from docich.hanjuku.flows import battle_menus
from docich.hanjuku.os_layer.screen import _is_status_label, classify_text, parse
from docich.hanjuku_pixels import read_png

FRAME = Path(__file__).parent / 'fixtures' / 'hanjuku' / 'g1742-laughing-status-box.png'


def _screen():
    return parse(read_png(FRAME).resized(), phase='event')


def test_laughing_box_is_our_settled_command_menu():
    screen = _screen()
    assert screen.red_status_message == 'わらいころげてる'
    assert screen.menu_cursor == 192
    assert not screen.egg_battle_menu_drawing
    assert classify_text(screen) == 'egg_battle_menu'


def test_laughing_box_confirms_the_attack_row():
    screen = _screen()
    screen.kind = 'egg_battle_menu'
    assert battle_menus.egg_battle_step(screen, {'chapter': 12}) == [battle_menus.pad('a')]


@pytest.mark.parametrize('word,expected', [
    ('わらいころげてる', True), ('ビビッてる!!', True), ('ビビッてる', False), ('', False)])
def test_only_a_full_row_may_drop_its_marks(word, expected):
    assert _is_status_label(word) is expected
