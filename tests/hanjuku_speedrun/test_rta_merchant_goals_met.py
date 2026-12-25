"""Leaving the merchant with every chart goal met is not a missed purchase (#8029)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import month
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

# The cart of g1841 2026-12-25 05:09 (chapter 9, 1035G).
LISTED = {'ころぼぐんだん': 5, 'グリンボー': 6, 'フットバース': 4, 'ブラッキー': 3}


@pytest.fixture(autouse=True)
def goals(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_chart, 'card_goals', lambda mem: [('グリンボー', 20), ('フットバース', 20)])


def noted(stock, listed=LISTED, **extra):
    shop = {'key': '8-12', 'bought': [], 'gold_start': 1035, 'merchant_spendable_start': 1035,
            'listed': listed}
    mem = {'chapter': 9, 'month': '8-12', 'card_stock': stock, 'shop': shop, **extra}
    month._note_merchant_cards_unbought(mem, shop, {'gold': 1035})
    return [r for r in mem.get('_records', ()) if r['decision'] == 'merchant_cards_unbought']


def test_nothing_is_noted_with_every_goal_met():
    assert not noted({'グリンボー': 96, 'フットバース': 81, 'ブラッキー': 0})


@pytest.mark.parametrize('stock', [
    {'グリンボー': 96, 'フットバース': 3},   # short of the goal
    {'グリンボー': 96},                      # stock never read
])
def test_a_short_or_unread_card_is_still_noted(stock):
    assert noted(stock)


def test_a_card_the_merchant_refused_as_full_is_not_wanted():
    assert not noted({'グリンボー': 99, 'フットバース': 81},
                     card_stock_inferred_full={'グリンボー': True})


def test_a_guessed_full_stock_does_not_prove_an_unlimited_goal(monkeypatch):
    monkeypatch.setattr(rta_chart, 'card_goals', lambda mem: [('グリンボー', 99)])
    assert noted({'グリンボー': 99}, card_stock_inferred_full={'グリンボー': True})
    assert not noted({'グリンボー': 99})


def test_an_unread_list_is_still_noted():
    assert noted({'グリンボー': 96, 'フットバース': 81}, listed=None)
