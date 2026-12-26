"""With every castle held, chapter 4's idle generals walk on to where the kings are (g1874 2026-12-26 16:29, v2364)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders, rta_chart
from .test_rta_chart import _chapter_four

GARRISON = {'アルマムーン': ['コリアンダー', 'ライム'], 'アルカ': ['アルテミス'], 'フヌイヌム': ['ジェラート']}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_chart, 'marches', lambda mem: {'ピオーネ': {'due': 69, 'target': 'フヌイヌム'}})


def _order(source, target, purpose='move'):
    return {'step': 'A:1:M1', 'general': 'ライム', 'source': source, 'target': target, 'purpose': purpose,
            'cards': [], 'after': None, 'note': '暫定: ライムを移動'}


def test_he_leaves_home_without_waiting_for_the_marches():
    mem = _chapter_four(GARRISON, 12)
    assert not rta_chart.hands_off(mem, _order('アルマムーン', 'ミヒラギアン'))
    assert rta_chart.hands_off(mem, _order('アルカ', 'ミヒラギアン'))          # already beside a king
    mem['captured'] = [c for c in mem['captured'] if c != 'フヌイヌム']
    assert rta_chart.hands_off(mem, _order('アルマムーン', 'ミヒラギアン'))      # a castle is still the enemy's


def test_a_king_order_nobody_can_serve_starts_no_wait_that_runs_out():
    mem = _chapter_four({**GARRISON, 'アルマムーン': ['ライム']}, 12)
    for tick in (5000, 9000):
        mem['tick'] = tick
        assert not orders._ready({**_order('アルカ', '四季王城(北西)', 'attack'), 'general': 'アルテミス'}, mem)
    assert not mem.get('boss_companion_source_wait') and not mem.get('boss_companion_source_wait_expired')
