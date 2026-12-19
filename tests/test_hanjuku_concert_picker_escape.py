"""Regression contracts for the 2026-10-10 concert B loop (#1996).

The concert's optional music picker is closed with B. A stale gold-cursor
match on a screen B cannot change kept the picker test true and sent B 128
times until ``screen_stalled`` ended the corner. The policy must notice the
unchanged repeats and press A itself instead of waiting for the watchdog.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich.hanjuku_bot import classify, decide
from docich.hanjuku_pixels import Frame


def concert_picker_frame(*, gold_row: int = 184) -> Frame:
    rgb = bytearray(Frame(256, 224, bytes((160, 110, 60)) * (256 * 224)).rgb)
    for y in range(150, 208):
        for x in range(18, 236):
            i = (y * 256 + x) * 3
            rgb[i:i + 3] = bytes((16, 72, 57))
    for y in range(128):
        for x in (*range(32), *range(224, 256)):
            i = (y * 256 + x) * 3
            rgb[i:i + 3] = bytes((200, 0, 0))
    for x in range(200, 240):
        i = (gold_row * 256 + x) * 3
        rgb[i:i + 3] = bytes((197, 141, 74))
    return Frame(256, 224, bytes(rgb))


def buttons(actions):
    return [button for action in actions for button in action['buttons']]


def test_unchanged_picker_screen_escapes_b_loop_with_a():
    frame = concert_picker_frame()
    assert classify(frame) == 'concert'
    state = {}
    pressed = []
    for _ in range(7):
        actions, state = decide(frame, state)
        pressed.append(buttons(actions))
    # A real picker closes on the first B; this frame never changes.
    assert pressed == [['b']] * 7
    assert state['policy']['concert_picker_watch']['b_count'] == 7
    actions, state = decide(frame, state)
    assert buttons(actions) == ['a']
    # Once exhausted, A remains selected throughout this concert phase.
    assert state['policy']['concert_picker_watch']['exhausted'] is True
    actions, state = decide(frame, state)
    assert buttons(actions) == ['a']


def test_picker_screen_that_changes_still_has_a_phase_b_budget():
    state = {}
    for i, row in enumerate(range(178, 178 + 10)):
        actions, state = decide(concert_picker_frame(gold_row=row), state)
        assert buttons(actions) == (['b'] if i < 7 else ['a'])
    assert state['policy']['concert_picker_watch']['b_count'] == 8
    assert state['policy']['concert_picker_watch']['exhausted'] is True


def test_concert_without_picker_still_advances_with_a():
    frame = concert_picker_frame(gold_row=184)
    rgb = bytearray(frame.rgb)
    for x in range(200, 240):
        i = (184 * 256 + x) * 3
        rgb[i:i + 3] = bytes((16, 72, 57))
    actions, _ = decide(Frame(256, 224, bytes(rgb)), {})
    assert buttons(actions) == ['a']


def test_a_text_screen_with_a_blinking_pixel_still_escapes_b(tmp_path):
    # g1190 99-7: the chapter-9 shop is classified 'concert' (red curtains +

    # bottom green) and its blinking hand changed the frame digest every

    # observation, so the digest repeat never fired and B looped ~1300 times.

    # A readable text screen must keep a content identity across the blink.
    from docich.hanjuku_screen import parse
    from docich.hanjuku_pixels import read_png
    base = read_png(Path(__file__).resolve().parent / 'fixtures/hanjuku/g1190-shop-bottom-price-panel.png').resized()
    assert classify(base) == 'concert' and parse(base).text
    state = {}
    for i in range(7):
        rgb = bytearray(base.rgb)
        x, y = 60 + i, 150
        idx = (y * 256 + x) * 3
        rgb[idx:idx + 3] = bytes((200, 0, 0) if i % 2 else (16, 72, 57))
        frame = Frame(256, 224, bytes(rgb))
        assert parse(frame).text == parse(base).text
        actions, state = decide(frame, state)
        assert buttons(actions) == ['b']
    rgb = bytearray(base.rgb)
    rgb[150 * 256 * 3 + 60 * 3:150 * 256 * 3 + 60 * 3 + 3] = bytes((200, 0, 0))
    actions, state = decide(Frame(256, 224, bytes(rgb)), state)
    assert buttons(actions) == ['a']


def test_alternating_picker_detection_does_not_reset_b_budget():
    picker = concert_picker_frame()
    rgb = bytearray(picker.rgb)
    for x in range(200, 240):
        i = (184 * 256 + x) * 3
        rgb[i:i + 3] = bytes((16, 72, 57))
    no_picker = Frame(256, 224, bytes(rgb))
    assert classify(picker) == classify(no_picker) == 'concert'
    state = {}
    pressed = []
    for i in range(20):
        actions, state = decide(picker if i % 2 == 0 else no_picker, state)
        pressed.append(buttons(actions))
    assert pressed[:14:2] == [['b']] * 7
    assert pressed[14:] == [['a']] * 6
    assert state['policy']['concert_picker_watch']['exhausted'] is True
    assert state['policy']['concert_picker_watch']['b_count'] == 8


def test_qualitative_screen_change_rearms_b_budget_within_total_cap():
    # docich#7370: 退出にBが要る画面へ後から進んだ時、exhausted のままでは
    # 構造的に永久停滞する。kind/text が質的に変わったなら小幅に再武装する。
    frame = concert_picker_frame()
    state = {}
    for _ in range(9):
        actions, state = decide(frame, state)
    assert state['policy']['concert_picker_watch']['exhausted'] is True
    # 画面内容の質的変化を模す（実際には別画面へ進行した時に kind/text が変わる）。
    state['policy']['concert_picker_watch']['qualitative_key'] = ['text', '別の画面文面']
    actions, state = decide(frame, state)
    assert buttons(actions) == ['b']
    assert state['policy']['concert_picker_watch']['exhausted'] is False
    assert state['policy']['concert_picker_watch']['b_count'] == 1


def test_rearm_stops_after_total_b_cap():
    frame = concert_picker_frame()
    state = {}
    # 再武装と枯渇を繰り返して通算Bを上限まで使い切る。
    for _ in range(30):
        watch = (state.get('policy') or {}).get('concert_picker_watch') or {}
        if watch.get('exhausted'):
            state['policy']['concert_picker_watch']['qualitative_key'] = ['text', 'x']
        actions, state = decide(frame, state)
    watch = state['policy']['concert_picker_watch']
    assert watch['total_b'] >= 24
    # 通算上限を超えた後は質的変化でも再武装せず A のまま。
    state['policy']['concert_picker_watch']['qualitative_key'] = ['text', 'y']
    actions, state = decide(frame, state)
    assert buttons(actions) == ['a']


def test_digest_only_change_does_not_rearm():
    # カーソル移動など digest だけの変化では再武装しない（従来契約の維持）。
    state = {}
    for i, row in enumerate(range(178, 178 + 10)):
        actions, state = decide(concert_picker_frame(gold_row=row), state)
    assert state['policy']['concert_picker_watch']['exhausted'] is True
    actions, state = decide(concert_picker_frame(gold_row=190), state)
    assert buttons(actions) == ['a']
