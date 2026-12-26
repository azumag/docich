"""Side sorties of a ``bare`` chapter take the cards the boss does not need (v2347)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory, request

HOME = 'アルマムーン'
GARRISON = {HOME: ['しゅじんこう', 'ヴィーナス', 'アルテミス', 'アテナ']}
# g1874 2026-12-26 13:46:09, read from the card list as ヴィーナス left.
STOCK = {'イッテツーン': 16, 'ダイチスイム': 2, 'フットバース': 1, 'クースカン': 1}


def _side(general, target, **extra):
    return {'general': general, 'source': HOME, 'target': target, 'purpose': 'attack',
            'cards': [], 'note': f'暫定: {general}で{target}を攻撃', **extra}


@pytest.fixture
def arranged(monkeypatch):
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)

    def run(stock, *orders):
        mem = memory(chapter=3, card_stock=stock)
        out = rta_chart.arrange(mem, {str(n): o for n, o in enumerate(orders)}, request(GARRISON))
        return mem, {o['general']: o for o in out.values()}
    return run


def test_the_opening_of_chapter_three_marches_with_spare_cards(arranged):
    mem, out = arranged(STOCK, _side('アテナ', 'コラダイン'), _side('アルテミス', 'グリン'))
    for name in ('アテナ', 'アルテミス'):
        assert out[name]['cards'] == ['イッテツーン'] * 3
        assert rta_chart.fixed_kit(mem, out[name])


def test_the_boss_cards_stay_and_moves_and_probes_carry_nothing(arranged):
    _, out = arranged({'クースカン': 1, 'ゼンマイン': 1}, _side('アテナ', 'グリン'))
    assert out['アテナ']['cards'] == []
    _, out = arranged(STOCK, _side('アテナ', 'グリン', source_probe=True), _side('アルテミス', HOME, purpose='move'))
    assert out['アテナ']['cards'] == [] and out['アルテミス']['cards'] == []
