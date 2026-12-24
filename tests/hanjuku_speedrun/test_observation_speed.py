"""The speedrun's fast pixel paths return exactly what the plain loops returned."""
import json
import random
from pathlib import Path

import pytest

from docich.game_switch import atomic_write_json
from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.os_layer import font, pixels
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import _bits, _free_cursor

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'
PALETTE = [(0, 0, 0), (24, 24, 24), (25, 0, 0), (255, 255, 255), (90, 60, 30),
           (60, 90, 30), (30, 60, 90), (181, 181, 181)]


def noise(width, height, seed):
    rng = random.Random(seed)
    out = bytearray()
    while len(out) < width * height * 3:
        out += bytes(rng.choice(PALETTE)) * rng.randint(1, 5)
    return Frame(width, height, bytes(out[:width * height * 3]))


def generic_resize(frame, width=256):
    """The general rule of ``Frame.resized`` for an unchanged height."""
    out = bytearray()
    for y in range(frame.height):
        for spans in pixels._resize_axis(frame.width, width):
            weights = [weight for _, weight in spans]
            source = [frame.pixel(x, y) for x, _ in spans]
            total = sum(weights)
            mean = sum(sum(p) * w for p, w in zip(source, weights))
            high = [sum(p) * total >= mean for p in source]
            heavy = sum(w for w, up in zip(weights, high) if up)
            side = heavy >= total - heavy
            kept = [(p, w) for p, w, up in zip(source, weights, high) if up == side]
            total = sum(w for _, w in kept)
            out += bytes((sum(p[c] * w for p, w in kept) + total // 2) // total for c in range(3))
    return bytes(out)


@pytest.mark.parametrize('seed', range(4))
def test_native_resize_matches_the_general_rule(seed):
    pixels._ROW_MEMO.clear()
    pixels._BLEND_MEMO.clear()
    frame = noise(299, 24, seed)
    expected = generic_resize(frame)
    assert frame.resized(256, 24).rgb == expected
    assert frame.resized(256, 24).rgb == expected       # from the row memo


def test_row_memo_stays_bounded(monkeypatch):
    monkeypatch.setattr(pixels, '_ROW_MEMO_MAX', 30)
    pixels._ROW_MEMO.clear()
    for seed in range(4):
        frame = noise(299, 24, seed)
        assert frame.resized(256, 24).rgb == generic_resize(frame)
        assert len(pixels._ROW_MEMO[(299, 256)]) <= 30


@pytest.mark.parametrize('size', [(256, 224), (299, 224), (64, 31)])
def test_fractions_match_a_pixel_loop(size):
    frame = noise(*size, 7)
    dark = lambda r, g, b: max(r, g, b) < 25
    for rect in ((0, 0, 256, 224), (3, 5, 4, 6), (-4, -4, 9, 30), (50, 9, 41, 12)):
        x0, y0 = max(0, rect[0]), max(0, rect[1])
        x1, y1 = min(frame.width, rect[2]), min(frame.height, rect[3])
        samples = [dark(*frame.pixel(x, y)) for y in range(y0, y1, 2) for x in range(x0, x1, 2)]
        assert frame.fraction(rect, dark) == sum(samples) / max(1, len(samples))
    assert frame.dark_fraction(25) == frame.fraction((0, 0, 256, 224), dark)


def slow_lines(masks, width, height):
    best = (-1, [])
    for dy in range(8):
        lines, score = [], 0
        for y in range(dy, height - 7, 8):
            cells = [(x, ch) for x in range(0, width - 7, 8)
                     if (ch := font._char(masks, width, x, y)) is not None]
            score += sum(ch != font.UNKNOWN for _, ch in cells)
            if cells:
                lines.append((y, tuple(cells)))
        if score > best[0]:
            best = (score, lines)
    return best[1]


def slow_cursor(masks, frame):
    width, found = frame.width, []
    for y in range(1, frame.height - 14):
        row, bottom = masks[y], masks[y + 13]
        for x in range(0, width - 16):
            if (all(_bits(line, width, x + k, 3) for line in (row, bottom) for k in (2, 11))
                    and all(_bits(masks[y + d], width, x + 1, 1) for d in (1, 2, 3))
                    and not any(_bits(line, width, x + k, 1)
                                for line in (row, bottom) for k in (1, 5, 10, 14))):
                found.append((x, y - 1))
    return found[0] if len(found) == 1 else None


def test_text_and_cursor_match_the_plain_loops_on_saved_screens():
    cursors = 0
    paths = sorted(FIXTURES.glob('*.png'))[::25]
    cursor_path = FIXTURES / 'snow-field-unknown-114efaac.png'
    if cursor_path.exists() and cursor_path not in paths:
        paths.append(cursor_path)
    for path in paths:
        frame = pixels.read_png(path).resized()
        masks = font.row_masks(frame, font.light)
        lines = font.read_lines(frame, masks=masks)
        assert [(line.y, line.cells) for line in lines] == slow_lines(masks, 256, 224), path.name
        cursor = _free_cursor(masks, frame)
        assert cursor == slow_cursor(masks, frame), path.name
        cursors += cursor is not None
    assert cursors                      # the sample does hold a readable cursor


def test_legacy_label_scan_reads_keys_values_and_unserialisable_memory():
    old = next(iter(chart.LEGACY_CASTLE_LABELS))
    assert chart._mentions_legacy({'a': [{'b': f'x{old}'}]})
    assert chart._mentions_legacy({'a': {old: 1}})
    assert chart._mentions_legacy({'a': {1, 2}, 'b': (old,)})
    assert not chart._mentions_legacy({'a': [1, None, 'x'], 2: {'b': 'y'}})


def test_atomic_write_json_keeps_its_bytes(tmp_path):
    payload = {'b': [1, 1.5, None, True], 'a': {'城': '\n"', '2': '\u2028'}}
    atomic_write_json(tmp_path / 'x.json', payload)
    assert (tmp_path / 'x.json').read_text(encoding='utf-8') == json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n'
