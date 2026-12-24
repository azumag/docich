"""A half-price cart met after the month is bought from (owner 2026-12-25)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import bargains

LISTED = {'ころぼぐんだん': 4, 'クースカン': 12, 'デッドガン': 8, 'ノリウツール': 10,
          'ハリケーン': 64, 'ビッグウェイブ': 48, 'ブラックホール': 14, 'リューキーシ': 40}
HEADER = {'year': 8, 'month': 6, 'gold': 812}


def cart(monkeypatch, flag='1', **shop):
    """g1841 03:55:58: the month's merchant was done, ブリオッシュ's egg was not."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    monkeypatch.setattr(bargains, '_egg_recovery_targets', lambda mem: ['ブリオッシュ'])
    stock = {name: 20 for name in bargains.CARD_PURCHASE_PRIORITY}
    stock.update({'ハリケーン': 15, 'ビッグウェイブ': 7, 'リューキーシ': 10})
    row = {'key': '8-6', 'items': [], 'bargain_cards': [], 'bargain_planned': True,
           'bargain_listing_planned': True, 'merchant_done': True, 'closed': True,
           'month_done_recorded': True, 'soldiers': 0, 'soldiers_done': True, 'reserve': 0,
           'recruit': 'not_needed', 'egg': None, 'egg_cost': 0, **shop}
    mem = {'chapter': 8, 'card_stock': stock, 'shop': row, '_records': [], 'gold': 812}
    bargains.plan_bargains(mem, row, HEADER, listed=dict(LISTED))
    return mem, row


def test_the_chart_goal_then_the_strong_cheap_cards_are_bought(monkeypatch):
    mem, shop = cart(monkeypatch)
    items = dict(map(tuple, shop['items']))
    assert items['ハリケーン'] == 3 and items['ビッグウェイブ'] >= 3 and items['リューキーシ'] >= 3
    spent = sum(LISTED[name] * qty for name, qty in items.items())
    assert 400 <= spent <= 812 - 300                    # half of the rest stays for the next month
    for name, qty in items.items():
        assert bargains.merchant_card_spendable(mem, shop, HEADER, name, LISTED[name]) >= LISTED[name] * qty


@pytest.mark.parametrize('extra', [{'month_done_recorded': False}, {'flag': '0'}])
def test_an_egg_the_open_month_still_recovers_keeps_the_cash(monkeypatch, extra):
    _, shop = cart(monkeypatch, **extra)
    assert shop['items'] == [] and shop['bargain_deferred'] == 'necessities_pending'
