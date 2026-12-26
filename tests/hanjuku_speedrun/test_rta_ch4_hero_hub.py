"""Chapter 4's hero walks to ビクトリア while armies are on the road (g1874 2026-12-26 16:09, v2361)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_chart, 'marches', lambda mem: {'ライム': {'due': 93, 'target': 'フヌイヌム'}})


def _move(general='どうし', **extra):
    return {'step': 'A:1:M1', 'general': general, 'source': 'アルマムーン', 'target': 'ビクトリア',
            'purpose': 'move', 'cards': [], 'note': f'暫定: {general}をビクトリアへ移す', **extra}


def test_the_hero_goes_to_the_hub_and_other_moves_wait():
    mem = memory(chapter=4, captured=['ビクトリア'])
    assert rta_chart.param(mem, 'hold_moves', False) is True
    assert not rta_chart.hands_off(mem, _move(hero_hub_move=True, hub_first=True))
    assert rta_chart.hands_off(mem, _move('リースリング'))
