"""Chapters 10-12 enemy castles: gold colour fallback when the sprite abstains.

Synthetic frames built from the reference sprites. No chapter 10-12 native
holdout frame is part of this check.
"""
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from docich.hanjuku.os_layer import castles
from docich.hanjuku.os_layer.pixels import Frame, read_png
from docich.hanjuku.os_layer.screen import (GOLD_HI, GOLD_LIT, GOLD_OUTLINE, _colour_roofs,
                                            castle_roofs)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'evals/hanjuku/castles'
FIXTURES = ROOT / 'tests/fixtures/hanjuku'
GRASS = (8, 112, 16)
LEVELS = (1, 2, 3, 4, 5)
ORIGIN = (80, 64)


def target_of(origin):
    """Cursor top-left that selects a sprite pasted at ``origin``."""
    return origin[0] + 24, origin[1] + 40


def field(level, *, origin=ORIGIN, owner='enemy', hidden=None, shift=None):
    with Image.open(CORPUS / f'ch10-12-{owner}-lv{level}.png') as source:
        sprite = source.convert('RGBA')
    if shift:
        pixels = sprite.load()
        for y in range(sprite.height):
            for x in range(sprite.width):
                r, g, b, a = pixels[x, y]
                if any(all(abs(p - t) <= 8 for p, t in zip((r, g, b), tone))
                       for tone in (GOLD_LIT, GOLD_HI)):
                    pixels[x, y] = (*(max(0, min(255, c + d))
                                      for c, d in zip((r, g, b), shift)), a)
    image = Image.new('RGB', (256, 224), GRASS)
    image.paste(sprite, origin, sprite)
    if hidden:
        ImageDraw.Draw(image).rectangle(hidden, fill=GRASS)
    return image


def frame(image):
    return Frame(*image.size, image.tobytes())


def gold(shot):
    return [r for r in _colour_roofs(shot) if r.get('palette') == 'gold']


@pytest.mark.parametrize('level', LEVELS)
def test_unobstructed_castle_is_one_record_from_the_sprite(level):
    shot = frame(field(level))
    roofs = castle_roofs(shot)
    assert len(roofs) == 1
    assert (roofs[0]['kind'], roofs[0]['level'], roofs[0]['source']) == ('enemy', level, 'sprite')
    assert roofs[0]['target'] == target_of(ORIGIN)
    assert 'palette' not in roofs[0]
    # The colour reading agrees with the sprite anchor on its own.
    assert [(r['kind'], r['target'], r['clipped']) for r in gold(shot)] == [
        ('enemy', target_of(ORIGIN), False)]


@pytest.mark.parametrize('level', LEVELS)
@pytest.mark.parametrize('dx', [0, -16], ids=['selected-cell', 'left-neighbour'])
def test_a_hidden_cell_leaves_the_gold_reading_on_the_exact_cell(level, dx):
    x, y = target_of(ORIGIN)
    shot = frame(field(level, hidden=(x + dx, y, x + dx + 15, y + 15)))
    assert castles.match_castles(shot) == []
    roofs = castle_roofs(shot)
    assert [(r['kind'], r.get('palette'), r['target']) for r in roofs] == [
        ('enemy', 'gold', (x, y))]


@pytest.mark.parametrize('level', LEVELS)
def test_castle_clipped_by_eight_pixels_on_the_left(level):
    origin = (-8, 64)
    shot = frame(field(level, origin=origin))
    assert castles.match_castles(shot) == []
    roofs = castle_roofs(shot)
    assert len(roofs) == 1 and roofs[0]['palette'] == 'gold' and roofs[0]['clipped'] is True
    x, y = target_of(origin)
    assert abs(roofs[0]['target'][0] - x) <= 1 and roofs[0]['target'][1] == y


@pytest.mark.parametrize('level', LEVELS)
@pytest.mark.parametrize('origin', [(216, 64), (80, 176)], ids=['right', 'bottom'])
def test_castle_past_the_right_or_bottom_edge_is_marked_clipped(level, origin):
    shot = frame(field(level, origin=origin))
    roofs = castle_roofs(shot)
    assert len(roofs) == 1
    assert roofs[0]['palette'] == 'gold' and roofs[0]['clipped'] is True


@pytest.mark.parametrize('level', LEVELS)
@pytest.mark.parametrize('shift', [(6, 2, 3), (-6, -6, -6)], ids=['brighter', 'darker'])
def test_slightly_shifted_gold_is_still_read(level, shift):
    assert [r['target'] for r in gold(frame(field(level, shift=shift)))] == [target_of(ORIGIN)]


def striped(*, tones=(GOLD_HI, GOLD_LIT), outline=True, width=30, height=30):
    """A block of 2 px gold columns, split by 1 px outline columns."""
    image = Image.new('RGB', (256, 224), GRASS)
    draw = ImageDraw.Draw(image)
    for i in range(width):
        for j in range(height):
            colour = tones[0] if j < height // 2 else tones[-1]
            if outline and i % 3 == 0:
                colour = GOLD_OUTLINE
            image.putpixel((60 + i, 60 + j), colour)
    if outline:
        draw.line((60 + width, 60, 60 + width, 60 + height - 1), fill=GOLD_OUTLINE)
    return frame(image)


def test_two_toned_outlined_block_of_castle_size_is_the_positive_control():
    assert len(gold(striped())) == 1


@pytest.mark.parametrize('shot', [
    striped(tones=(GOLD_LIT,)),
    striped(tones=(GOLD_HI,)),
    striped(outline=False),
    striped(width=60),
], ids=['lit-only', 'highlight-only', 'no-outline', 'too-wide'])
def test_gold_that_is_not_a_castle_is_ignored(shot):
    assert gold(shot) == []


@pytest.mark.parametrize('level', LEVELS)
@pytest.mark.parametrize('origin', [ORIGIN, (-8, 64), (216, 64), (80, 176)])
def test_our_theme_three_castle_never_reads_as_gold(level, origin):
    assert gold(frame(field(level, owner='own', origin=origin))) == []


FIELD_FIXTURES = sorted(
    {*FIXTURES.glob('*field*.png'), FIXTURES / 'g1133-ch6-oceana-target-marker.png',
     *(CORPUS / 'verification').glob('*.png')})


@pytest.mark.parametrize('path', FIELD_FIXTURES, ids=lambda p: p.name)
def test_existing_field_frames_gain_no_gold_castle(path):
    assert gold(read_png(path)) == []
