"""第12話: 集結が済んだら、残りの集結よりボス出撃を先に出す（g1841 2026-12-25 22:03-22:09）。"""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders

MOVE = {'step': 'm', 'purpose': 'move', 'source': 'アルマムーン', 'target': 'ヘリオポリス'}
BOSS = {'step': 'b', 'purpose': 'attack', 'source': 'ヘリオポリス', 'target': 'ボス'}


@pytest.mark.parametrize('rta, phase, first', [
    ('1', 'ready', 'b'), ('1', 'gathering', 'm'), ('0', 'ready', 'm')])
def test_ready_boss_sorties_come_first(monkeypatch, rta, phase, first):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', rta)
    mem = {'chapter': 12, 'boss_staging': {'chapter': 12, 'phase': phase}}
    assert orders._boss_before_gathering(mem, (MOVE, BOSS))[0]['step'] == first
