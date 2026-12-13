"""owner 2026-11-29 (#5872 指摘2): dispatch 枯渇の記録に合法出撃源の有無を併記する。"""
from docich.hanjuku.strategy import orders as orders_mod


def _mem(garrison, tick=100):
    return {'chapter': 9, 'tick': tick, 'month': '2-10', '_records': [],
            'captured': ['アルマムーン'], 'lost': [],
            'world': {'garrison': dict(garrison), 'sorties': {}},
            'plan': {'orders': {'I:1': 'pending'}}}


def test_staffed_sources_counts_castles_with_two_generals():
    mem = _mem({'アルマムーン': ['アテナ', 'ゼウス'], 'タオ': ['ヘラ']})
    assert orders_mod._staffed_sortie_sources(mem) == 1


def test_staffed_sources_is_zero_when_every_castle_keeps_one():
    mem = _mem({'アルマムーン': ['アテナ'], 'タオ': ['ヘラ']})
    assert orders_mod._staffed_sortie_sources(mem) == 0
