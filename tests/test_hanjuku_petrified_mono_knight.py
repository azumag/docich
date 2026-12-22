"""Monochrome knight cursor of the petrified (せきかしてる!!) summon box.

せきか redraws the knight cursor in grey, so KNIGHT_COLORS never match, the
cursor stays unread and the box does not settle.

All frames here are synthetic edits of the live g1613 ビビッてる!! box, not
live captures of a petrified screen: the knight's non-board pixels are turned
into their luminance and the blackboard stays green.
"""
from pathlib import Path

from docich.hanjuku import orchestrator
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.os_layer import screen as screen_module
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.os_layer.screen import parse
from docich.hanjuku_pixels import read_png

FIXTURES = Path(__file__).parent / 'fixtures' / 'hanjuku'
A = battle_menus.pad('a')
UP = battle_menus.pad('up')
BG = (16, 72, 57)
GREY = (106, 105, 106)
KNIGHT_XS = range(151, 175)


def _live_frame():
    return read_png(FIXTURES / 'g1613-scared-red-status.png').resized()


def _edit(frame, xs, ys, recolour):
    rgb = bytearray(frame.rgb)
    for y in ys:
        for x in xs:
            i = (y * frame.width + x) * 3
            new = recolour(tuple(rgb[i:i + 3]))
            if new:
                rgb[i:i + 3] = bytes(new)
    return Frame(frame.width, frame.height, bytes(rgb))


def _is_board(pixel):
    return all(abs(a - b) <= 25 for a, b in zip(pixel, BG))


def _luminance(pixel):
    if _is_board(pixel):
        return None
    level = round(0.299 * pixel[0] + 0.587 * pixel[1] + 0.114 * pixel[2])
    return (level, level, level)


def _mono_frame():
    """The live box with its knight (y192) drawn in grey."""
    return _edit(_live_frame(), KNIGHT_XS, range(184, 201), _luminance)


def _copy_knight_down(frame, *, erase_source):
    """Draw the y192 knight again 16px lower, beside the y208 row."""
    rgb = bytearray(frame.rgb)
    for y in range(184, 200):
        for x in KNIGHT_XS:
            source = (y * frame.width + x) * 3
            target = ((y + 16) * frame.width + x) * 3
            rgb[target:target + 3] = frame.rgb[source:source + 3]
    out = Frame(frame.width, frame.height, bytes(rgb))
    if erase_source:
        out = _edit(out, KNIGHT_XS, range(184, 200), lambda p: BG)
    return out


def _grey_attack(frame):
    """Grey the white こうげき so both commands are disabled."""
    return _edit(frame, range(176, 240), range(184, 200),
                 lambda p: GREY if min(p) > 180 else None)


def _parse(frame):
    return parse(frame, phase=orchestrator.classify(frame))


def _row(y, x=176):
    return TextLine(y, ((x, 'こ'),))


def test_mono_count_sees_the_sprite_and_not_the_blackboard():
    frame = _mono_frame()
    count = screen_module._mono_knight_count(frame, _row(192))
    window = len(range(151, 175)) * len(range(184, 201))
    assert 32 <= count < window
    assert screen_module._mono_knight_count(frame, _row(208)) == 0
    # Only the right command column is read.
    assert screen_module._mono_knight_count(frame, _row(192, x=40)) == 0


def test_mono_knight_on_attack_row_is_read_and_attacks():
    frame = _mono_frame()
    screen = _parse(frame)
    assert screen.red_status_message == 'ビビッてる!!'
    assert screen.kind == 'egg_battle_menu'
    assert screen.menu_cursor == 192
    assert screen.menu_cursor_mono is True
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_attack'
    out, _ = orchestrator.decide(frame, {'policy': {}})
    assert out[:1] == [A]


def test_mono_knight_on_grey_retreat_steps_up():
    frame = _copy_knight_down(_mono_frame(), erase_source=True)
    screen = _parse(frame)
    assert screen.kind == 'egg_battle_menu'
    assert screen.menu_cursor == 208
    assert screen.menu_cursor_mono is True
    out, _ = orchestrator.decide(frame, {'policy': {}})
    assert out == [UP]


def test_mono_knight_on_retreat_row_of_a_fully_locked_box():
    # With both rows grey the existing status-locked owner confirms with A
    # wherever the cursor is; the grey rows cannot be executed.
    frame = _grey_attack(_copy_knight_down(_mono_frame(), erase_source=True))
    screen = _parse(frame)
    assert screen.menu_rows == []
    assert [(r.y, r.spans()) for r in screen.grey_menu_rows if r.spans()] == [
        (192, [(176, 'こうげき')]), (208, [(176, 'たいきゃく')])]
    assert screen.red_status_message == 'ビビッてる!!'
    assert screen.kind == 'egg_battle_menu'
    assert screen.menu_cursor == 208
    assert screen.menu_cursor_mono is True
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_locked_attack'


def test_erased_knight_leaves_the_box_pending_without_a_cursor():
    frame = _edit(_live_frame(), KNIGHT_XS, range(184, 201), lambda p: BG)
    screen = _parse(frame)
    assert screen.kind == 'egg_battle_menu_pending'
    assert screen.menu_cursor is None
    assert screen.menu_cursor_mono is False


def test_mono_knight_is_not_read_without_the_red_status_row():
    # Recolour by colour, not by rectangle: the red read area overlaps the
    # right edge of the cursor scan.
    frame = _edit(_mono_frame(), range(168, 256), range(168, 192),
                  lambda p: BG if p[0] >= 200 and p[1] <= 120 and p[2] <= 120 else None)
    screen = _parse(frame)
    assert screen.red_status_message == ''
    assert screen.menu_cursor is None
    assert screen.menu_cursor_mono is False


def test_two_equal_mono_knights_are_ambiguous():
    frame = _copy_knight_down(_mono_frame(), erase_source=False)
    assert screen_module._mono_knight_count(frame, _row(192)) >= 32
    assert screen_module._mono_knight_count(frame, _row(208)) >= 32
    screen = _parse(frame)
    assert screen.red_status_message == 'ビビッてる!!'
    assert screen.menu_cursor is None
    assert screen.menu_cursor_mono is False


def test_colour_knight_keeps_the_existing_reader():
    screen = _parse(_live_frame())
    assert screen.kind == 'egg_battle_menu'
    assert screen.menu_cursor == 192
    assert screen.menu_cursor_mono is False
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_attack'
