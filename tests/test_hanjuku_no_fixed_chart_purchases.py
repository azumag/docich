"""Regression: month plans no longer depend on fixed chart purchase months."""

from docich.hanjuku.strategy import economy as policy
from docich.hanjuku.strategy.bargains import BARGAIN_TARGETS


def _mem(chapter):
    return {'chapter': chapter, 'egg_uses': {}, 'egg_zero_owners': [],
            'card_stock': {name: 99 for name in BARGAIN_TARGETS},
            'orders': {'1-B1': 'launched', '2-B1': 'launched', '3-B1': 'launched',
                       '5-B1': 'launched', '6-B1': 'launched'}}


def test_former_fixed_purchase_months_use_the_common_soldier_refill_plan():
    for chapter, year, month in [(1, 1, 5), (2, 1, 6), (3, 1, 7),
                                 (5, 1, 1), (6, 2, 3)]:
        mem = _mem(chapter)
        shop = policy._plan(mem, {'year': year, 'month': month, 'gold': 500})
        assert shop['variant'] == 'soldier_refill_only'
        assert shop['soldiers'] > 0
        assert all(name in BARGAIN_TARGETS for name, _qty in shop['items'])
        rec = next(row for row in reversed(mem['_records'])
                   if row['decision'] == 'month_plan')
        assert rec['strategy_variant'] == 'soldier_refill_only'


def test_dynamic_chart_purchase_month_is_not_a_special_month_plan():
    mem = _mem(1)
    mem['plan'] = {'chart_plan': {'purchases': {
        'month': [1, 5], 'cards': [['クースカン', 2]], 'soldiers': 10}}}
    shop = policy._plan(mem, {'year': 1, 'month': 5, 'gold': 500})
    assert shop['variant'] == 'soldier_refill_only'
    assert ['クースカン', 2] not in shop['items']
