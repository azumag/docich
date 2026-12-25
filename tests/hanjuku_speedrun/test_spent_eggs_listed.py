"""The castle's panel, not the table, says whether its defender can still use an egg."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import camp_recheck, house
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster, kit

FIXTURES = Path(__file__).parents[1] / 'fixtures' / 'hanjuku'
ORDER = {'step': 'A:1', 'target': 'ユーフォニア', 'purpose': 'attack'}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def test_a_spent_egg_needs_no_dropper():
    mem = {'chapter': 12, 'tick': 1}
    assert kit._defender_has_egg(mem, ORDER, 'グリッシーニ')          # the table, while unread
    castle_roster.store(mem, 'ユーフォニア', ['グリッシーニ', 'コンポート'], ['コンポート'], complete=True)
    assert not kit._defender_has_egg(mem, ORDER, 'グリッシーニ')
    assert kit._defender_has_egg(mem, ORDER, 'コンポート')


def test_ra_tarche_can_be_followed_in_a_camp():
    assert camp_recheck._clean_name('ラ ターシュ')
    assert not camp_recheck._clean_name('ラ ター')
    assert not camp_recheck._clean_name('グレ イ')


def test_the_way_back_from_the_house_does_not_read_the_lake_as_the_cursor(monkeypatch):
    frame = read_png(FIXTURES / 'g1841-ch12-world-ring-lake-1.png').resized()
    asked = []
    from docich.hanjuku_speedrun.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'world_cursor', lambda _f, chapter=None: asked.append(chapter))
    assert house._return_step(SimpleNamespace(kind='world_map'), {'chapter': 12}, frame) == []
    assert asked == [12]
