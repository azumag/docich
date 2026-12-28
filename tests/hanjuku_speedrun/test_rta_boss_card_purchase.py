"""Mechanical-chart boss card purchases stay in the stock ledger."""

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import boss_cards


def test_an_unread_mechanical_boss_card_purchase_is_counted(monkeypatch):
    # a0004 chapter 1 bought クースカン x3 and ゼンマイン x2, but the static
    # chart orders are off in production, so boss_cards saw no boss kit and the
    # unseen purchases never reached the boss-army planner.
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = {'chapter': 1, 'card_stock': {}, '_records': []}

    boss_cards.note_card_purchase(mem, 'クースカン', 3)

    assert mem['card_bought_unseen'] == {'クースカン': 3}
    assert mem['_records'][-1]['decision'] == 'boss_card_bought'
    assert mem['_records'][-1]['chart_step'] == 'rta-1-boss'


def test_an_alternative_mechanical_boss_card_purchase_is_counted(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = {'chapter': 1, 'card_stock': {}, '_records': []}

    boss_cards.note_card_purchase(mem, 'イッテツーン', 2)

    assert mem['card_bought_unseen'] == {'イッテツーン': 2}


def test_a_non_boss_card_purchase_is_not_marked_unseen(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = {'chapter': 1, 'card_stock': {}, '_records': []}

    boss_cards.note_card_purchase(mem, 'ミックミー', 2)

    assert not mem.get('card_bought_unseen')
    assert not mem['_records']
