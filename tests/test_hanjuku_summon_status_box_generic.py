"""Generic handling of the red-status summon command box (#6656).

Five consecutive input_stalled corners (g1532 うごけない, g1546 ネバネバ,
g1568 めをまわしてる, g1590 ネバネバ/めをまわしてる, g1613 ビビッてる) ended
on the same summon command box: a red status row with only こうげき usable.
The status word was matched one at a time, and every unmatched word read as a
sliding box whose pending kind wiped the knight cursor, so the static-box
accept path (#6575) spent its bounded ups and held input forever.

These tests pin the generic layers rather than another status word:

1. ``egg_battle_menu_pending`` keeps the measured knight cursor, so the accept
   path can use the normal summon owner with a known cursor.
2. The shape decides, not the word: a grey *or measured blank* たいきゃく row
   (castle defence has none) under a lone white or grey こうげき.
3. A measured cursor on たいきゃく is never confirmed (Owner 2026-11-23).
4. With an unread cursor and only こうげき selectable, a bounded number of As
   replaces the indefinite hold.

Frames marked "synthetic" are edits of the live g1613 frame, not live captures.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku import orchestrator
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.os_layer import screen as screen_module
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.os_layer.screen import EggRow, Screen, parse
from docich.hanjuku_pixels import read_png

FIXTURES = Path(__file__).parent / 'fixtures' / 'hanjuku'
A = battle_menus.pad('a')
UP = battle_menus.pad('up')
BG = (16, 72, 57)
GREY = (106, 105, 106)


def line(y, x, text):
    return TextLine(y, tuple((x + i * 8, ch) for i, ch in enumerate(text)))


def _live_frame():
    return read_png(FIXTURES / 'g1613-scared-red-status.png').resized()


def _paint(frame, rect, recolour):
    rgb = bytearray(frame.rgb)
    x0, y0, x1, y1 = rect
    for y in range(y0, y1):
        for x in range(x0, x1):
            i = (y * frame.width + x) * 3
            new = recolour(tuple(rgb[i:i + 3]))
            if new:
                rgb[i:i + 3] = bytes(new)
    return Frame(frame.width, frame.height, bytes(rgb))


def _defence_frame():
    """Synthetic: the live box without its grey たいきゃく glyphs (no retreat row)."""
    return _paint(_live_frame(), (176, 200, 240, 216), lambda p: BG if p == GREY else None)


def _defence_locked_frame():
    """Synthetic: the defence box with こうげき greyed as well."""
    return _paint(_defence_frame(), (176, 184, 240, 200),
                  lambda p: GREY if min(p) > 180 else None)


def _unexplained_y208_frame():
    """Synthetic: the defence box with a few unread white pixels on y208."""
    return _paint(_defence_frame(), (180, 206, 184, 210), lambda p: (248, 252, 248))


def _parse(frame):
    return parse(frame, phase=orchestrator.classify(frame))


def _buttons(out):
    return ''.join(action['buttons'][0] for action in out) or '-'


@pytest.fixture
def shape_predicates_off(monkeypatch):
    """Disable every status-shape recogniser, as for a not-yet-seen variant."""
    def no(*_args, **_kwargs):
        return False
    for module in (screen_module, battle_menus):
        for name in ('_confused_egg_battle_menu_rows', '_status_locked_egg_battle_menu_rows',
                     '_status_attack_only_egg_battle_menu_rows'):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, no)
    monkeypatch.setattr(screen_module, '_confused_egg_battle_menu', no)


# -- Layer 1: the pending kind keeps its measured cursor ----------------------

def test_pending_summon_box_keeps_the_measured_cursor(shape_predicates_off):
    screen = _parse(_live_frame())
    assert screen.kind == 'egg_battle_menu_pending'
    assert screen.egg_battle_menu_drawing is True
    assert screen.menu_cursor == 192


@pytest.mark.parametrize('policy', [
    {},
    {'chapter': 12, 'egg_battle': True,
     'battle': {'ally': 'アテナ', 'enemy': 'ムンクゴースト', 'ally_hp': 66,
                'egg_battle': True, 'cards_used': [], 'castle': 'アファニア'}},
])
def test_unrecognised_status_box_attacks_after_the_draw_wait(shape_predicates_off, policy):
    # The g1613 loop without any shape recogniser: the bounded draw wait,
    # then the normal owner reads こうげき under the kept cursor and attacks.
    frame = _live_frame()
    state = {'policy': policy}
    outs = []
    for _ in range(battle_menus.EGG_BATTLE_MENU_PENDING_MAX + 4):
        out, state = orchestrator.decide(frame, state)
        outs.append(_buttons(out))
    wait = battle_menus.EGG_BATTLE_MENU_PENDING_MAX
    assert outs[:wait] == ['-'] * wait
    assert outs[wait:] == ['a'] * 4


# -- Layer 2: the shape, including the castle defence box ---------------------

def test_defence_status_box_without_retreat_row_attacks():
    screen = _parse(_defence_frame())
    assert screen.retreat_row_blank is True
    assert screen.red_status_message == 'ビビッてる!!'
    assert screen.kind == 'egg_battle_menu'
    assert screen.menu_cursor == 192
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_attack'
    assert mem['_records'][-1]['observed_metric']['grey_retreat'] is False


def test_defence_status_box_with_grey_attack_attacks():
    screen = _parse(_defence_locked_frame())
    assert screen.menu_rows == []
    assert [(r.y, r.spans()) for r in screen.grey_menu_rows if r.spans()] == [
        (192, [(176, 'こうげき')])]
    assert screen.kind == 'egg_battle_menu'
    assert screen.menu_cursor == 192
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [A]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_locked_attack'


def test_unexplained_white_pixels_on_the_retreat_row_are_not_blank():
    # Absent must be measured: anything bright on y208 keeps the shape out
    # and leaves the box to the pending wait with its measured cursor.
    screen = _parse(_unexplained_y208_frame())
    assert screen.retreat_row_blank is False
    assert screen.red_status_message == ''
    assert screen.kind == 'egg_battle_menu_pending'
    assert screen.menu_cursor == 192


def test_unmeasured_absent_retreat_row_is_not_the_status_box():
    attack = line(192, 176, 'こうげき')
    rows = [EggRow('アテナ', 66, 'ally', 176), EggRow('ムンクゴースト', 1, 'enemy', 200)]
    screen = Screen(lines=[attack], hand=None, text='ビビッてる!!こうげき',
                    menu_rows=[attack], menu_cursor=192, egg_rows=rows,
                    red_status_message='ビビッてる!!')
    assert screen.retreat_row_blank is None
    assert not screen_module._status_attack_only_egg_battle_menu_rows(screen, rows)
    screen.retreat_row_blank = True
    assert screen_module._status_attack_only_egg_battle_menu_rows(screen, rows)


# -- Layer 3: a measured cursor on たいきゃく is never confirmed ------------------

def _retreat_cursor_screen(kind):
    retreat = line(208, 176, 'たいきゃく')
    rows = [EggRow('アテナ', 66, 'ally', 176), EggRow('ムンクゴースト', 1, 'enemy', 200)]
    screen = Screen(lines=[retreat], hand=None, text='たいきゃく', menu_rows=[retreat],
                    menu_cursor=208, egg_rows=rows)
    screen.kind = kind
    screen.egg_battle_menu_drawing = kind == 'egg_battle_menu_pending'
    return screen


def test_cursor_on_white_retreat_steps_up_then_holds():
    mem = {}
    outs = [_buttons(battle_menus.egg_battle_step(_retreat_cursor_screen('egg_battle_menu'), mem))
            for _ in range(5)]
    assert 'a' not in outs
    limit = battle_menus.EGG_ATTACK_RETREAT_ROW_UP_LIMIT
    assert outs == ['up'] * limit + ['-'] * (5 - limit)
    decisions = [r['decision'] for r in mem['_records']]
    assert decisions.count('battle_egg_attack_retreat_row_avoided') == limit


def test_pending_accept_path_never_confirms_the_retreat_row():
    mem = {}
    outs = [_buttons(battle_menus.egg_battle_menu_pending_step(
        _retreat_cursor_screen('egg_battle_menu_pending'), mem)) for _ in range(14)]
    assert 'a' not in outs
    assert 'battle_egg_attack_retreat_row_avoided' in [r['decision'] for r in mem['_records']]


# -- Layer 4: bounded As replace the indefinite unread-cursor hold ------------

def _unread_cursor_screen(white_retreat=False, grey_retreat=True, blank=None):
    attack = line(192, 176, 'こうげき')
    retreat = line(208, 176, 'たいきゃく')
    rows = [EggRow('アテナ', 66, 'ally', 176), EggRow('ムンクゴースト', 1, 'enemy', 200)]
    lines = [attack, retreat] if white_retreat else [attack]
    screen = Screen(lines=lines, hand=None, text=''.join(w for l in lines for _, w in l.spans()),
                    menu_rows=list(lines), menu_cursor=None, egg_rows=rows,
                    grey_menu_rows=[retreat] if grey_retreat and not white_retreat else [],
                    retreat_row_blank=blank)
    screen.kind = 'egg_battle_menu'
    return screen


def _spent_ups_mem():
    return {'egg_battle': True,
            'battle': {'ally': 'アテナ', 'enemy': 'ムンクゴースト', 'egg_battle': True,
                       'egg_attack_label': 'こうげき', 'cards_used': [],
                       'egg_attack_unread_ups': battle_menus.EGG_ATTACK_UNREAD_UP_LIMIT}}


def test_unread_cursor_with_lone_attack_sends_bounded_spaced_as():
    mem = _spent_ups_mem()
    outs = [_buttons(battle_menus.egg_battle_step(_unread_cursor_screen(), mem))
            for _ in range(40)]
    limit = battle_menus.EGG_ATTACK_LONE_ROW_A_LIMIT
    ups = battle_menus.EGG_ATTACK_UNREAD_UP_LIMIT
    # A, then the bounded re-observation ups before each further A.
    expected = (['a'] + ['up'] * ups) * limit
    assert outs[:len(expected)] == expected
    assert set(outs[len(expected):]) == {'-'}
    assert outs.count('a') == limit
    decisions = [r['decision'] for r in mem['_records']]
    assert decisions.count('battle_egg_attack_lone_row_backstop') == limit
    assert mem['battle']['egg_attack_lone_row_a'] == limit


def test_measured_blank_defence_row_allows_the_backstop():
    mem = _spent_ups_mem()
    screen = _unread_cursor_screen(grey_retreat=False, blank=True)
    assert battle_menus.egg_battle_step(screen, mem) == [A]


@pytest.mark.parametrize('kwargs', [
    {'white_retreat': True},                  # たいきゃく is selectable
    {'grey_retreat': False},                  # y208 unmeasured: could be unread white
    {'grey_retreat': False, 'blank': False},  # y208 has unexplained pixels
])
def test_backstop_never_fires_unless_retreat_is_unselectable(kwargs):
    mem = _spent_ups_mem()
    outs = [_buttons(battle_menus.egg_battle_step(_unread_cursor_screen(**kwargs), mem))
            for _ in range(5)]
    assert outs == ['-'] * 5
    assert 'egg_attack_lone_row_a' not in mem['battle']
    assert mem['_records'][-1]['decision'] == 'battle_egg_attack_unread_cursor_held'


# -- Bounds are per command-box episode, not per battle -----------------------

def _attack_cursor_screen():
    attack = line(192, 176, 'こうげき')
    retreat = line(208, 176, 'たいきゃく')
    rows = [EggRow('アテナ', 66, 'ally', 176), EggRow('ムンクゴースト', 1, 'enemy', 200)]
    screen = Screen(lines=[attack, retreat], hand=None, text='こうげきたいきゃく',
                    menu_rows=[attack, retreat], menu_cursor=192, egg_rows=rows)
    screen.kind = 'egg_battle_menu'
    return screen


def test_retreat_row_bound_restarts_after_a_read_cursor_off_retreat():
    mem = {}
    seq = [_retreat_cursor_screen] * 3 + [_attack_cursor_screen] + [_retreat_cursor_screen] * 3
    outs = [_buttons(battle_menus.egg_battle_step(make('egg_battle_menu')
                                                  if make is _retreat_cursor_screen else make(), mem))
            for make in seq]
    assert outs == ['up', 'up', '-', 'a', 'up', 'up', '-']


def test_turn_reset_restores_the_retreat_row_bound():
    mem = {}
    outs = [_buttons(battle_menus.egg_battle_step(_retreat_cursor_screen('egg_battle_menu'), mem))
            for _ in range(3)]
    battle_menus.reset_egg_attack_turn_counters(mem)
    outs += [_buttons(battle_menus.egg_battle_step(_retreat_cursor_screen('egg_battle_menu'), mem))
             for _ in range(3)]
    assert outs == ['up', 'up', '-', 'up', 'up', '-']


def test_backstop_bound_restarts_on_the_next_turn(shape_predicates_off, monkeypatch):
    # Without Layer 1 the accepted box has an unread cursor; the backstop
    # must give every summon turn its own bounded As, not three per battle.
    monkeypatch.setattr(screen_module, '_KNIGHT_MENU_KINDS',
                        screen_module._KNIGHT_MENU_KINDS - {'egg_battle_menu_pending'})
    box = _live_frame()
    other = read_png(FIXTURES / 'g1075-barmiseri-attack-dialogue.png').resized()
    assert _parse(other).kind == 'text'
    state = {'policy': {'chapter': 12, 'egg_battle': True,
                        'battle': {'ally': 'アテナ', 'enemy': 'ムンクゴースト', 'ally_hp': 66,
                                   'egg_battle': True, 'cards_used': [], 'castle': 'アファニア'}}}
    limit = battle_menus.EGG_ATTACK_LONE_ROW_A_LIMIT
    for _turn in range(2):
        outs = []
        for _ in range(40):
            out, state = orchestrator.decide(box, state)
            outs.append(_buttons(out))
        assert outs.count('a') == limit
        assert outs[-1] == '-'
        out, state = orchestrator.decide(other, state)   # the turn plays out
        assert 'egg_attack_lone_row_a' not in state['policy']['battle']


def _pending_screen():
    return SimpleNamespace(menu_rows=(), lines=(), menu_cursor=None,
                           egg_rows=(), kind='egg_battle_menu_pending', text='')


def test_orphaned_pending_box_is_recorded_sparsely():
    # docich#7587: 戦闘記録のない pending 箱はどの owner にもならない。
    # 観測のみで挙動は変えない。記録は 1,2,4,8... フレーム目に限る。
    mem = {}
    screen = _pending_screen()
    battle_menus.egg_battle_menu_pending_step(screen, mem)
    records = [r['decision'] for r in mem.get('_records', [])]
    assert 'egg_battle_menu_orphaned_pending' in records
    first = [r for r in mem['_records'] if r['decision'] == 'egg_battle_menu_orphaned_pending'][0]
    assert first['observed_metric']['frames'] == 1
    mem['_records'] = []
    battle_menus.egg_battle_menu_pending_step(screen, mem)
    assert any(r['observed_metric'].get('frames') == 2
               for r in mem.get('_records', []) if r['decision'] == 'egg_battle_menu_orphaned_pending')
    mem['_records'] = []
    battle_menus.egg_battle_menu_pending_step(screen, mem)
    assert not [r for r in mem.get('_records', []) if r['decision'] == 'egg_battle_menu_orphaned_pending']


def test_pending_box_with_a_live_battle_is_not_orphaned():
    mem = {'battle': {'ally': 'デュオニソス', 'enemy': 'キャンディー', 'step': 'x'}}
    battle_menus.egg_battle_menu_pending_step(_pending_screen(), mem)
    assert not [r for r in mem.get('_records', [])
                if r['decision'] == 'egg_battle_menu_orphaned_pending']
    assert 'egg_battle_orphan_pending_frames' not in mem
