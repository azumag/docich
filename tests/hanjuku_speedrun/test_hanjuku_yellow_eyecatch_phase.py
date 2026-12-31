"""The opening's yellow egg eyecatch is a cutscene, not a battle prompt.

g2025 2026-12-31 18:01:26-18:01:35 JST: the pure yellow backdrop counted as
chapter-9 sand and its bright edges as an encounter frame, so the bot recorded
``situation_held`` in ``battle_intro`` and sent no input through the cutscene.
"""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.os_layer.phase import classify
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'


@pytest.mark.parametrize('name', [
    'g2025-opening-eyecatch-yellow-small.png',
    'g2025-opening-eyecatch-yellow-large.png',
    'g2025-opening-eyecatch-red.png',
])
def test_opening_eyecatch_reads_as_an_event(name):
    assert classify(read_png(FIXTURES / name)) == 'event'


def test_desert_field_still_reads_as_the_map():
    assert classify(read_png(FIXTURES / 'g1190-ch9-desert-field.png')) == 'field'
