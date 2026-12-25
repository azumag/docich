"""Aを次のコマンドが出るまで押し続ける (owner 2026-12-22)。"""
import pytest

from docich.actions import ActionError, parse_actions
from pathlib import Path

from docich.hanjuku_pixels import read_png
from docich.hold_until import (INPUT_WAIT_S, LOOK_AFTER_S, LOOK_TIMEOUT_S, MAX_HOLD_S, command_marks_blink,
                                cursor_blinks, hold_until_command)

W, H = 256, 224


def picture(cursor=False, mark=0, left=152):
    rgb = bytearray(W * H * 3)
    if cursor:
        for y in range(168, 184):
            rgb[(y * W + left) * 3:(y * W + left + 23) * 3] = b'\xff' * 69
    for x in range(mark):       # an animation spreading over the screen
        rgb[(x * W + x) * 3] = 255
    return bytes(rgb)


BOX, LIT = picture(), picture(True)


@pytest.mark.parametrize('frames,blinks', [
    ([BOX, LIT, BOX, LIT], True), ([BOX, BOX, BOX, LIT], True),
    ([BOX, BOX, BOX, BOX], False),                       # a pause of the animation
    ([BOX, LIT, BOX], False),
    ([BOX, LIT, picture(True, left=40), LIT], False),     # something moving, not blinking
    ([picture(mark=n) for n in (0, 60, 120, 180)], False),
    ([BOX, LIT, BOX, picture(mark=100)], False)])
def test_only_a_toggling_cursor_is_a_waiting_command(frames, blinks):
    assert cursor_blinks(frames, W) is blinks


# ラクレット対ボイルドの同じコマンド欄。カーソルと「続きあり」の▼が別々に点滅する。
FIXTURES = Path(__file__).parent / 'fixtures/hanjuku'
MENU = [read_png(FIXTURES / f'g1841-boiled-menu-blink-{name}.png').rgb for name in 'abc']


def test_a_menu_whose_scroll_arrow_blinks_too_is_a_waiting_command():
    assert not cursor_blinks([MENU[0], MENU[1], MENU[2], MENU[1]], W)
    assert command_marks_blink(MENU, W)
    assert command_marks_blink([MENU[1], MENU[1], MENU[2]], W)
    assert not command_marks_blink([MENU[1]] * 3, W)        # nothing has blinked yet
    assert not command_marks_blink(MENU[:2], W)


def test_a_change_outside_the_marks_is_still_the_animation():
    moved = bytearray(MENU[2])
    moved[(100 * W + 80) * 3:(100 * W + 90) * 3] = b'\xff' * 30
    assert not command_marks_blink([MENU[0], MENU[1], moved], W)
    text = [bytearray(frame) for frame in MENU]
    for frame in text:      # no HP panel beside it: a text window, not a command box
        frame[(170 * W + 60) * 3:(170 * W + 61) * 3] = bytes((16, 72, 57))
    assert not command_marks_blink(text, W)


class Keys:
    def __init__(self):
        self.now, self.log = 0.0, []

    def keydown(self, keys):
        self.log.append(('down', self.now))

    def keyup(self, keys):
        self.log.append(('up', self.now))

    def sleep(self, seconds):
        self.now += seconds


def run(look, fallback=5000):
    keys = Keys()

    def timed():
        keys.now += .3
        return look(keys.now), W

    held = hold_until_command(keys, ['x'], timed, fallback, clock=lambda: keys.now, sleep=keys.sleep)
    assert [name for name, _ in keys.log] == ['down', 'up']
    return held / 1000


def test_the_button_is_released_soon_after_the_command_opens():
    opened = 6.0
    held = run(lambda now: picture(mark=int(now * 20)) if now < opened
               else (LIT if int(now * 2) % 2 else BOX))
    assert opened < held < opened + 2.2


def test_the_button_is_released_soon_after_a_scrolling_menu_opens():
    opened = 5.0
    held = run(lambda now: picture(mark=int(now * 20)) if now < opened
               else bytes(MENU[int(now * 2) % 3]))
    assert opened < held < opened + 2


def test_a_long_animation_keeps_the_button_down_to_the_bound():
    assert MAX_HOLD_S <= run(lambda now: picture(mark=int(now * 20))) < MAX_HOLD_S + 1


def test_a_failed_look_leaves_the_fixed_hold():
    def broken(now):
        raise OSError
    assert run(broken) == pytest.approx(5.0)
    assert run(broken, fallback=100) == pytest.approx(LOOK_AFTER_S + .3)


def test_other_input_waits_out_the_longest_hold():
    assert INPUT_WAIT_S > MAX_HOLD_S + LOOK_TIMEOUT_S + 1


def test_the_button_is_released_when_pressing_or_waiting_fails():
    class Broken(Keys):
        def keydown(self, keys):
            super().keydown(keys)
            raise OSError
    keys = Broken()
    with pytest.raises(OSError):
        hold_until_command(keys, ['x'], None, 5000, clock=lambda: keys.now, sleep=keys.sleep)
    assert [name for name, _ in keys.log] == ['down', 'up']


def test_the_action_carries_the_condition():
    action, = parse_actions('[{"type":"pad","buttons":["a"],"hold_ms":5000,"until":"command"}]')
    assert (action.hold_ms, action.until) == (5000, 'command')
    with pytest.raises(ActionError):
        parse_actions('[{"type":"pad","buttons":["a"],"until":"forever"}]')
