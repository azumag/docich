"""A slot egg's reel is stopped while it scrolls, not only at a resting height."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Frame, egg_choice_names, egg_reel_moving
from docich.hanjuku_speedrun.hanjuku_bot import decide
from docich.hanjuku_speedrun.hanjuku_screen import parse

REEL = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/sim-ch10-slot-reel-moving.png'


def reel(shift=0):
    """The real frame, its candidate column scrolled down by ``shift`` pixels."""
    frame = read_png(REEL).resized()
    top, bottom, rgb = 166, 218, bytearray(frame.rgb)
    for y in range(top, bottom):
        source = top + (y - top - shift) % (bottom - top)
        rgb[(y * 256 + 172) * 3:(y * 256 + 250) * 3] = (
            frame.rgb[(source * 256 + 172) * 3:(source * 256 + 250) * 3])
    return Frame(256, 224, bytes(rgb))


@pytest.mark.parametrize('shift', range(16))
def test_the_candidate_box_is_read_at_every_height(shift):
    screen = parse(reel(shift))
    assert screen.kind == 'egg_choice_menu'
    assert egg_reel_moving(screen) or egg_choice_names(screen)


def test_a_known_slot_general_stops_it_at_once_and_keeps_pressing():
    mem = {'battle': {'ally': 'エピィ'}}
    sent = [policy.egg_choice_step(parse(reel(i % 8)), mem) for i in range(9)]
    pressed = [i for i, actions in enumerate(sent) if actions]
    assert pressed == [0, 4, 8]
    assert all(sent[i] == [policy.pad('a')] for i in pressed)


def test_an_unknown_egg_waits_out_a_rising_box_first():
    mem = {'battle': {'ally': 'どうし'}}
    sent = [policy.egg_choice_step(parse(reel()), mem) for _ in range(7)]
    assert sent[:6] == [[]] * 6
    assert sent[6] == [policy.pad('a')]


def test_the_bot_presses_a_on_the_real_frame():
    actions, state = decide(reel(), {'policy': {'chapter': 10, 'battle': {
        'ally': 'エピィ', 'enemy': 'ガスパチョ', 'summon_scene': True}}})
    assert state['screen_kind'] == 'egg_choice_menu'
    assert actions == [policy.pad('a')]
