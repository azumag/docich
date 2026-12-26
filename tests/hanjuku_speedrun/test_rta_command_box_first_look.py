"""The hold ends at the first look that shows the summon turn's command box (v2342)."""

from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from docich.hold_until import (LOOK_AFTER_S, LOOK_EVERY_S, MENU_INSIDE, _command_box_open, command_box_ready,
                                hold_until_command)

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'


def _look(name):
    frame = read_png(FIXTURES / f'{name}.png').resized()
    return frame.rgb, frame.width


@pytest.mark.parametrize('name,ready', [
    ('g1874-summon-turn-box-sword', True), ('g1874-summon-turn-box-helmet', True),     # both blink phases
    ('g1874-zeus-egg-lost-1', True), ('g1590-confused-red-message', True),     # against the enemy's monster
    ('g1874-zeus-egg-lost-3', True),        # the palest cursor on file
    ('g1841-boiled-menu-blink-a', True), ('g1163-okunote-only-box', True),
    ('g1874-summon-turn-before-box', False), ('g1874-summon-turn-attack', False),
    ('g700-fake-hero-defeated-cue', False),     # a narration box over the same four points
])
def test_one_look_tells_an_open_box(name, ready):
    assert command_box_ready(*_look(name)) is ready


def test_a_box_without_its_cursor_is_not_ready():
    """The box's brown frame alone must not pass for the cursor."""
    rgb, width = _look('g1874-summon-turn-box-sword')
    bare = bytearray(rgb)
    for y in range(165, 211):
        bare[(y * width + 151) * 3:(y * width + 176) * 3] = bytes(MENU_INSIDE) * 25
    assert _command_box_open(bytes(bare), width) and not command_box_ready(bytes(bare), width)


def test_the_hold_ends_with_the_first_look_at_the_box():
    now, log = [0.0], []

    class Keys:
        def keydown(self, keys):
            log.append('down')

        def keyup(self, keys):
            log.append('up')

    def sleep(seconds):
        now[0] += seconds

    attack, box = _look('g1874-summon-turn-attack'), _look('g1874-summon-turn-box-sword')

    def look():
        now[0] += .3
        return attack if now[0] < 6.0 else box

    held = hold_until_command(Keys(), ['x'], look, 5000, clock=lambda: now[0], sleep=sleep) / 1000
    assert log == ['down', 'up'] and held > LOOK_AFTER_S
    assert 6.0 <= held <= 6.0 + .3 + LOOK_EVERY_S      # it waited about a second for the blink before
