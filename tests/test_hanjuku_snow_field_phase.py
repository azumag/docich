"""A snow field is not a battle: its paper-bright bottom has no panel edge.

g1075 2026-10-29 17:29-17:31: the chapter 4 map read phase 'battle', so no
map cursor was parsed and the field sat 'unknown' without a sortie.

unknown-114efaac: a later snow field kept the neighbouring x=6 column dark
(0.556) while the measured panel edge at x=8 stayed 0.0, so the old
any-of-x4..12 border scan read 'battle' again. Only x=8 is the panel edge.
"""
from pathlib import Path

from docich.hanjuku.os_layer.phase import classify
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import parse

FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'hanjuku'


def test_chapter_four_snow_field_reads_as_the_map_with_its_cursor():
    frame = read_png(FIXTURES / 'g1075-ch4-snow-field.png')
    phase = classify(frame)
    assert phase != 'battle'
    screen = parse(frame, phase=phase)
    assert screen.kind == 'map'
    assert screen.cursor == (140, 120)


def test_snow_field_dark_neighbour_column_is_not_a_battle_panel():
    frame = read_png(FIXTURES / 'snow-field-unknown-114efaac.png')
    phase = classify(frame)
    assert phase != 'battle'
    screen = parse(frame, phase=phase)
    assert screen.kind == 'map'
    assert screen.cursor == (30, 8)


def test_snow_field_recovers_the_map_cursor_even_when_phase_says_battle():
    # Defence in depth in parse(): phase 'battle' skips the gated cursor
    # scan, but with no battle panel and no text the screen must not be
    # left 'unknown' when the unique map cursor is right there.
    frame = read_png(FIXTURES / 'snow-field-unknown-114efaac.png')
    screen = parse(frame, phase='battle')
    assert screen.battle is None
    assert screen.kind == 'map'
    assert screen.cursor == (30, 8)


def test_battle_panel_keeps_the_battle_phase():
    frame = read_png(FIXTURES / 'g692-venus-artemis-unbalanced-panel.png')
    assert classify(frame) == 'battle'
    # The parse() fallback above must not demote a real battle panel
    # (battle is not None) to a map.
    screen = parse(frame, phase='battle')
    assert screen.battle is not None
    assert screen.kind == 'battle'


def test_chapter_three_winter_cave_ring_is_not_a_battle_either():
    assert classify(read_png(FIXTURES / 'g1075-ch3-dome-camp-cave-ring.png')) != 'battle'
