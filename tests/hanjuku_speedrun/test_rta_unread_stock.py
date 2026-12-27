"""A chapter's first order does not leave with nothing because its stock was unread (g1874 2026-12-26 15:57, v2360)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards
from .test_hanjuku_sortie_evidence import measured_card_select

RULE = ('エンジェリン', 'マグネガキン', 'ファバード')
NAMES, STOCKS = ('ミックミー', 'グリンボー', 'ダイチスイム'), (5, 9, 2)


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _order(target='ビクトリア', note='チャート4-open: ゼウスでビクトリアへ', cards=RULE):
    return {'step': 'A:1:M1', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': target,
            'cards': cards, 'after': None, 'purpose': 'attack', 'note': note}


def _sortie(monkeypatch, order, looks=2, **panel):
    monkeypatch.setattr(deploy, '_order', lambda mem: order)
    mem = {'chapter': 4, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
           'orders': {order['step']: 'pending'}, 'active': order['step'],
           'sortie_general': {order['step']: 'ゼウス'}}
    arrows = {'more_above': False, 'more_below': False, **panel}
    actions = None
    for _ in range(looks):
        actions = policy.deploy_step(measured_card_select(NAMES, stocks=STOCKS, **arrows), mem)
    return mem, actions, [r['decision'] for r in mem['_records']]


def test_the_kit_is_written_from_the_list_on_screen(monkeypatch):
    order = _order()
    mem, _, seen = _sortie(monkeypatch, order)
    assert 'card_kit_rewritten' in seen and 'card_dropped' not in seen
    # The same two the plan writes when the stock is known.
    known = rta_chart.kit_from(mem, order, 'ゼウス', dict(zip(NAMES, STOCKS)))
    assert _deploy_cards(order, mem) == known == ['グリンボー', 'ミックミー']
    screen = measured_card_select(NAMES, stocks=STOCKS, selected=1, more_above=False, more_below=False)
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['picked'] == ['グリンボー']


def test_a_long_scrolled_list_rewrites_the_empty_fixed_kit(monkeypatch):
    """g1906 2026-12-28 02:12: a long list cannot satisfy v2360's no-arrow test."""
    order = _order()
    monkeypatch.setattr(deploy, '_order', lambda mem: order)
    stock = {'イッテツーン': 8, 'ダイチスイム': 1, 'ブラッキー': 20, 'グリンボー': 21,
             'ノリウツール': 1, 'クースカン': 4, 'ミックミー': 19,
             'ころぼぐんだん': 2, 'バグストーム': 4}
    mem = {'chapter': 4, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
           'orders': {order['step']: 'pending'}, 'active': order['step'],
           'sortie_general': {order['step']: 'ゼウス'}, 'picked': [],
           'card_drop': {order['step']: list(RULE)}, 'card_stock': dict(stock)}
    rows = ('クースカン', 'ミックミー', 'ころぼぐんだん', 'バグストーム')
    screen = measured_card_select(rows, stocks=(4, 19, 2, 4), more_above=True, more_below=False)

    # Before the fix the empty fixed kit went straight to B and was confirmed cardless.
    assert policy.deploy_step(screen, mem) == []
    assert 'card_kit_rewritten' in [r['decision'] for r in mem['_records']]
    assert _deploy_cards(order, mem) == ['クースカン', 'ミックミー', 'ミックミー']
    assert policy.deploy_step(measured_card_select(rows, stocks=(4, 19, 2, 4),
                                                   more_above=True, more_below=False), mem) == [policy.pad('a')]
    assert mem['picked'] == ['クースカン']


def test_a_rewrite_does_not_reuse_cards_already_spent_in_this_sortie(monkeypatch):
    order = _order()
    mem = {'chapter': 4, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
           'orders': {order['step']: 'pending'}, 'active': order['step'],
           'sortie_general': {order['step']: 'ゼウス'}, 'picked': [],
           'card_drop': {order['step']: list(RULE)},
           'kit_spent': {order['step']: ['クースカン', 'ミックミー', 'ミックミー']},
           'card_stock': {'クースカン': 4, 'ミックミー': 19}}
    assert not deploy._rewrite_exhausted_fixed_kit(mem, order)
    assert not (_plan_region(mem).get('card_override') or {})


def test_the_same_rewrite_is_not_written_again(monkeypatch):
    order = _order()
    mem = {'chapter': 4, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
           'orders': {order['step']: 'pending'}, 'active': order['step'],
           'sortie_general': {order['step']: 'ゼウス'}, 'picked': [],
           'card_drop': {order['step']: list(RULE)},
           'card_stock': {'クースカン': 4, 'ミックミー': 19}}
    assert deploy._rewrite_exhausted_fixed_kit(mem, order)
    writes = [r for r in mem['_records'] if r['decision'] == 'card_kit_rewritten']
    assert not deploy._rewrite_exhausted_fixed_kit(mem, order)
    assert [r for r in mem['_records'] if r['decision'] == 'card_kit_rewritten'] == writes


@pytest.mark.parametrize('order, looks, panel', [
    (_order(), 1, {}),                                    # one reading is not enough
    (_order(), 4, {'more_below': True}),                  # rows are hidden
    (_order(cards=('グリンボー', 'エンジェリン')), 2, {}),    # part of it is there
    (_order(target='ボス'), 4, {}),
    (_order(note='暫定: ゼウスでビクトリアを攻撃'), 4, {}),   # a side order leaves the good cards
])
def test_otherwise_it_stays_as_written(monkeypatch, order, looks, panel):
    mem, _, seen = _sortie(monkeypatch, order, looks, **panel)
    assert 'card_kit_rewritten' not in seen
    assert not (_plan_region(mem).get('card_override') or {})
