"""Red-status summon box that leaves only the white こうげき selectable (#6652).

g1613 (2026-12-11 00:49, ch12 アテナ vs ムンクゴースト): the summon-battle
command box showed a red ビビッてる!! row, a white y192 こうげき and a grey
y208 たいきゃく.  Only めをまわしてる was promoted to a settled box, so this
one read as a sliding partial menu.  The pending kind wiped the knight cursor,
the accepted-pending path found an unread cursor, six ups followed and the
bot then held input until the corner stopped with input_stalled.
"""
from pathlib import Path

from docich.hanjuku import orchestrator
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.os_layer.screen import (
    EggRow, Screen, _partial_egg_battle_menu, _status_attack_only_egg_battle_menu_rows,
    classify_text, parse)
from docich.hanjuku_pixels import read_png

FIXTURES = Path(__file__).parent / 'fixtures' / 'hanjuku'
A = battle_menus.pad('a')
UP = battle_menus.pad('up')


def line(y, x, text):
    return TextLine(y, tuple((x + i * 8, ch) for i, ch in enumerate(text)))


def _live_scared_frame():
    return read_png(FIXTURES / 'g1613-scared-red-status.png').resized()


def _white_retreat_frame():
    """The same live box with たいきゃく recoloured from disabled grey to white."""
    frame = _live_scared_frame()
    rgb = bytearray(frame.rgb)
    for y in range(200, 216):
        for x in range(176, 256):
            i = (y * frame.width + x) * 3
            if tuple(rgb[i:i + 3]) == (106, 105, 106):
                rgb[i:i + 3] = bytes((248, 252, 248))
    return Frame(frame.width, frame.height, bytes(rgb))


def _parse(frame):
    return parse(frame, phase=orchestrator.classify(frame))


def status_screen(cursor=192, status='ビビッてる!!', grey_retreat=True, white_retreat=False):
    attack = line(192, 176, 'こうげき')
    retreat = line(208, 176, 'たいきゃく')
    rows = [EggRow('アテナ', 66, 'ally', 176), EggRow('ムンクゴースト', 1, 'enemy', 200)]
    menu_rows = [attack, retreat] if white_retreat else [attack]
    # Like parse(): screen.lines carries the white rows only; a grey row is
    # measured separately into grey_menu_rows.
    screen = Screen(
        lines=list(menu_rows), hand=None,
        text=status + 'こうげき' + ('たいきゃく' if white_retreat else ''),
        menu_rows=menu_rows, menu_cursor=cursor, egg_rows=rows,
        grey_menu_rows=[retreat] if grey_retreat else [],
        red_status_message=status)
    screen.kind = classify_text(screen)
    return screen


def test_live_scared_status_box_is_a_settled_egg_battle_menu():
    screen = _parse(_live_scared_frame())
    assert screen.red_status_message == 'ビビッてる!!'
    assert screen.text.startswith('ビビッてる!!')
    assert [(r.y, r.spans()) for r in screen.menu_rows] == [(192, [(176, 'こうげき')])]
    assert [(r.y, r.spans()) for r in screen.grey_menu_rows if r.spans()] == [
        (208, [(176, 'たいきゃく')])]
    assert screen.egg_battle_menu_drawing is False
    assert screen.kind == 'egg_battle_menu'
    # The knight cursor survives because the kind is a knight-menu kind.
    assert screen.menu_cursor == 192


def test_live_scared_status_box_attacks():
    screen = _parse(_live_scared_frame())
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    record = mem['_records'][-1]
    assert record['decision'] == 'egg_battle_status_attack'
    assert record['observed_metric']['status'] == 'ビビッてる!!'


def test_live_scared_status_frame_routes_through_the_orchestrator():
    out, _ = orchestrator.decide(_live_scared_frame(), {'policy': {}})
    assert out[:1] == [A]


def test_live_scared_status_frame_releases_the_production_unread_cursor_hold():
    # The g1613 memory at the stall: the bounded ups were spent and the
    # accepted-pending latch was set.  The settled box must still attack.
    policy = {
        'chapter': 12,
        'egg_battle': True,
        'battle': {'ally': 'アテナ', 'enemy': 'ムンクゴースト', 'ally_hp': 66,
                   'egg_battle': True, 'egg_attack_label': 'こうげき',
                   'egg_attack_unread_ups': battle_menus.EGG_ATTACK_UNREAD_UP_LIMIT,
                   'cards_used': [], 'castle': 'アファニア'},
    }
    out, _ = orchestrator.decide(_live_scared_frame(), {'policy': policy})
    assert out[:1] == [A]


def test_white_retreat_with_red_label_is_not_the_status_box():
    # A white こうげき/たいきゃく box with a red label stays the plain combat
    # menu owned by battle_menu_plain_command (g1190 ネバネバ white shape).
    screen = _parse(_white_retreat_frame())
    assert {word for r in screen.menu_rows for _, word in r.spans()} >= {'こうげき', 'たいきゃく'}
    assert screen.red_status_message == ''
    assert 'ビビッてる' not in screen.text
    assert not _status_attack_only_egg_battle_menu_rows(screen, screen.egg_rows)
    assert screen.kind != 'egg_battle_menu'


def test_status_attack_shape_requires_grey_retreat_and_red_status():
    assert _status_attack_only_egg_battle_menu_rows(status_screen(), status_screen().egg_rows)
    no_grey = status_screen(grey_retreat=False)
    assert not _status_attack_only_egg_battle_menu_rows(no_grey, no_grey.egg_rows)
    no_status = status_screen(status='')
    assert not _status_attack_only_egg_battle_menu_rows(no_status, no_status.egg_rows)
    white = status_screen(white_retreat=True)
    assert not _status_attack_only_egg_battle_menu_rows(white, white.egg_rows)
    unread = status_screen(cursor=None)
    assert not _status_attack_only_egg_battle_menu_rows(unread, unread.egg_rows)


def test_status_attack_shape_is_not_a_sliding_partial_box():
    screen = status_screen()
    assert screen.kind == 'egg_battle_menu'
    assert _partial_egg_battle_menu(None, screen) is False
    # Without the red status the lone late こうげき keeps the draw wait.
    plain = status_screen(status='')
    assert _partial_egg_battle_menu(None, plain) is True


def test_cursor_on_grey_retreat_steps_up_a_bounded_number_of_times():
    mem = {}
    for _ in range(battle_menus.EGG_STATUS_ATTACK_UP_LIMIT):
        assert battle_menus.egg_battle_step(status_screen(cursor=208), mem) == [UP]
    assert battle_menus.egg_battle_step(status_screen(cursor=208), mem) == [A]
    assert 'egg_status_attack_ups' not in mem
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_attack'


def test_confusion_keeps_its_own_owner():
    screen = status_screen(status='めをまわしてる!')
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    assert mem['_records'][-1]['decision'] == 'egg_battle_confused_attack'
