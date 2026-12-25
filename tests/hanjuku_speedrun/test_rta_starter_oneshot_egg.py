"""Owner 2026-12-25: いっぱつエッグ holders rank one step lower in the advance party."""
from docich.hanjuku_speedrun.hanjuku.flows.starter import _sortie_key

NAMES = ['ガーラント', 'グリッシーニ', 'ピオーネ', 'チキータ', 'ヘスティア']


def order():
    return sorted(NAMES, key=lambda name: _sortie_key(name, NAMES.index(name)))


def test_one_shot_eggs_rank_between_lasting_eggs_and_none(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    assert order() == ['ヘスティア', 'ピオーネ', 'グリッシーニ', 'チキータ', 'ガーラント']


def test_without_the_speedrun_chart_the_order_is_unchanged(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert order()[:2] == ['グリッシーニ', 'チキータ']
