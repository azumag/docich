"""A march between two castles is over long before the old clock said (g2059 chapter 7, 2027-01-02, v2597)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _marching():
    """ジェラート left ベンゴディ for フィロメラ at 13:47:41, and ヘスティア took it at 13:50:23."""
    mem = memory(chapter=7, tick=36520, captured=['ベンゴディ', 'フィロメラ'], world={
        'garrison': {'アルマムーン': ['どうし', 'エピィ'], 'フィロメラ': [], 'ベンゴディ': []}, 'sorties': {
            'j': {'general': 'ジェラート', 'source': 'ベンゴディ', 'target': 'フィロメラ', 'purpose': 'attack',
                  'status': 'en_route', 'settled_target_owned': True, 'tick': 36520}}})
    rta_chart.note_departure(mem, 'ジェラート', 'ベンゴディ', 'フィロメラ')
    return mem


def _probe(mem):
    return rta_chart._arrival_probe(mem, {chart.home_castle(7), 'ベンゴディ', 'フィロメラ'})


def _observe(mem, count):
    for _ in range(count):
        rta_chart.tick(mem)
        mem['tick'] += 1


def test_the_castle_is_read_when_the_measured_walk_is_over():
    mem = _marching()
    _observe(mem, 42)                       # where the walk itself ended in production
    assert 'ジェラート' in rta_chart.marches(mem) and _probe(mem) is None
    _observe(mem, 48)                       # the old clock ran for 129 observations
    assert not rta_chart.marches(mem)
    probe = _probe(mem)
    assert (probe['source'], probe['roster_probe']) == ('フィロメラ', True)


def _due(chapter, source, target):
    mem = memory(chapter=chapter)
    rta_chart.note_departure(mem, 'ゼウス', source, target)
    return rta_chart.marches(mem)['ゼウス']['due']


def test_a_boss_march_and_the_first_chapters_keep_the_longer_clock():
    def long(chapter, source, target):
        return round(rta_chart._cells(chapter, source, target) * rta_chart.OBSERVATIONS_PER_CELL) + rta_chart.MARCH_MARGIN
    boss = chart.boss_castle(7)
    assert _due(7, 'ベンゴディ', boss) == long(7, 'ベンゴディ', boss)
    assert _due(3, 'イーピヨル', 'ドンダム') == long(3, 'イーピヨル', 'ドンダム')
    assert _due(7, 'ベンゴディ', 'フィロメラ') < long(7, 'ベンゴディ', 'フィロメラ')
