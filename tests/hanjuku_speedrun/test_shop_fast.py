"""Speedrun merchant: fewer kinds, bigger lots, no idle looks (v2244)."""
from types import SimpleNamespace
import pytest
from docich.hanjuku_speedrun.hanjuku.flows import shop as s
from .test_hanjuku_merchant_bargains import ready, listing, b  # noqa: F401


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


ROWS = (('リューキーシ', 68), ('ミックミー', 40), ('ノリウツール', 18), ('ころぼぐんだん', 5))


def test_the_month_buys_lots_of_the_short_kinds_only(ready):  # noqa: F811
    # g1841 5-12: one copy each of all four took 17 seconds.
    ready['chapter'] = 5
    ready['card_stock'].update({'リューキーシ': 18, 'ミックミー': 77, 'ノリウツール': 6, 'ころぼぐんだん': 42})
    ready['shop'].update(soldiers=0)
    header = listing(617, ROWS).header
    b.plan_bargains(ready, ready['shop'], header, listed=dict(ROWS))
    items = ready['shop']['items']
    # The chapter-five boss goal is already met; the short cheap one is filled up to its goal.
    assert items == [['ノリウツール', 14]]
    for name, qty in items:
        assert b.merchant_card_spendable(ready, ready['shop'], header, name, dict(ROWS)[name]) >= qty * dict(ROWS)[name]


def editor(text):
    return SimpleNamespace(text=text, hand=(202, 197, 222, 210), header={'gold': 617})


def test_the_live_quote_is_paid_and_booked_once(monkeypatch):
    monkeypatch.setattr(s, 'merchant_card_spendable', lambda *a: 617)
    mem = {'shop': {'want': ['ノリウツール', 3, 18], 'items': [['ノリウツール', 3]]}, 'card_stock': {'ノリウツール': 6}}
    actions = s.quantity_step(editor('3こで54Gになりまんな!'), mem)
    assert [a['buttons'] for a in actions if a['type'] == 'pad'] == [['a'], ['a']]
    assert mem['shop']['bought'] == [['ノリウツール', 3, 18]] and mem['shop']['want'] is None
    assert mem['card_stock']['ノリウツール'] == 9


def test_another_rows_price_leaves_without_paying():
    mem = {'shop': {'want': ['ノリウツール', 3, 18], 'items': [['ノリウツール', 3]]}}
    assert [a['buttons'] for a in s.quantity_step(editor('1こで40Gになりまんな!'), mem)] == [['b']]
    assert mem['shop']['items'] == [['ノリウツール', 3]] and not mem['shop'].get('bought')
