"""Chapter 3 goes on without one of its three generals (g1874 2026-12-26 15:07, v2357)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import replan, rta_chart
from .test_rta_chart import memory

HOME = 'アルマムーン'


@pytest.fixture(autouse=True)
def production_plan(monkeypatch):
    # The runtime leaves the old chart off; the test environment turns it on.
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)


def _last_castle(**garrison):
    """アバロン alone is left; ココット, whom the chart names for it, fell in chapter 2."""
    mem = memory(chapter=3, tick=8467, gold=11, generals_lost=['ココット'],
                 captured=['ドンダム', 'イーピヨル', 'グリン', 'コラダイン', 'リグア', 'パタゴーヌ', 'メガパタ'],
                 card_stock={'ミックミー': 1, 'ブラッキー': 1, 'クースカン': 1},
                 world={'sorties': {}, 'garrison': {
                     HOME: ['どうし', 'ポワソン'], 'イーピヨル': [], 'グリン': [],
                     'コラダイン': ['ポセイドン', 'ライム', 'ピオーネ'], 'ドンダム': ['ヴィーナス'],
                     'パタゴーヌ': ['ミュスカデ'], 'メガパタ': ['ゼウス'], 'リグア': ['アルテミス'], **garrison}})
    return mem


def _plan(mem):
    with chart.map_context(mem):
        return {(o['general'], o['source'], o['target']): o for o in replan.interim_candidates(mem).values()}


def test_whoever_stands_there_attacks_for_the_one_who_is_gone():
    plan = _plan(_last_castle())
    attack = plan['ゼウス', 'メガパタ', 'アバロン']
    assert attack['purpose'] == 'attack' and sorted(attack['cards']) == ['ブラッキー', 'ミックミー']   # not the boss's クースカン
    assert ('ポワソン', HOME, 'メガパタ') in plan              # to the front, not a guard for グリン
    assert ('ポセイドン', 'コラダイン', HOME) in plan          # the crowd moves up as well


def test_with_all_three_the_chart_waits_for_the_one_it_names():
    mem = _last_castle(**{'メガパタ': ['ゼウス'], HOME: ['どうし', 'ポワソン', 'ココット']})
    mem['generals_lost'] = []
    assert not rta_chart.short_handed(mem)
    assert not any(target == 'アバロン' for _, _, target in _plan(mem))


@pytest.mark.parametrize('chapter', [1, 2, 4])
def test_only_chapter_three_is_short_handed(chapter):
    mem = _last_castle()
    mem['chapter'] = chapter
    assert not rta_chart.short_handed(mem)
