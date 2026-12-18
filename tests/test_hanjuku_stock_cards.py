"""docich#4685: a sortie must carry cards the country holds.

ch2 2026-11-19: two waves at アウスパジア opened at ally 37/38 against enemy 85
and retreated, while ノリウツール 21 and バグストーム 25 sat in stock and the
planned イッテツーン was at 0 (dropped at the card list, empty kit).
"""
from docich.hanjuku.strategy import replan
from docich.hanjuku.strategy.kit import _deploy_cards


def test_wanted_cards_that_are_in_stock_are_kept():
    mem = {'card_stock': {'イッテツーン': 2, 'ノリウツール': 1}}
    assert replan._stock_cards(mem, ['イッテツーン', 'イッテツーン']) == ['イッテツーン', 'イッテツーン']


def test_an_empty_wanted_kit_falls_back_to_the_best_stocked_usable_cards():
    mem = {'card_stock': {'イッテツーン': 0, 'ノリウツール': 21, 'クースカン': 20,
                          'バグストーム': 25}}
    assert replan._stock_cards(mem, ['イッテツーン', 'イッテツーン']) == ['ノリウツール', 'クースカン']


def test_the_stock_fallback_never_plans_boss_only_balmung():
    mem = {'card_stock': {'イッテツーン': 0, 'バルムンク': 99, 'ノリウツール': 1}}
    assert replan._stock_cards(mem, ['イッテツーン']) == ['ノリウツール']
    assert replan._stock_cards({'card_stock': {'バルムンク': 99}}, None) == []


def test_an_unread_stock_keeps_the_plan():
    assert replan._stock_cards({}, ['イッテツーン']) == ['イッテツーン']
    assert replan._stock_cards({'card_stock': {}}, ['イッテツーン']) == ['イッテツーン']


def test_a_fully_empty_stock_carries_nothing():
    assert replan._stock_cards({'card_stock': {'イッテツーン': 0}}, ['イッテツーン']) == []


def test_the_generic_opener_upgrades_to_the_carry_priority_kit_when_abundant():
    # owner 2026-12-16: ミックミーも携行優先札。ID合計43 < 48 の3枚へ組み替える。
    mem = {'card_stock': {'クースカン': 4, 'ミックミー': 5, 'イッテツーン': 9}}
    assert replan._stock_cards(mem, None) == ['ミックミー', 'クースカン', 'クースカン']


def test_the_upgrade_never_plans_a_card_the_stock_does_not_hold():
    # #4685 の退行防止: 在庫にないイッテツーンを混ぜてカード一覧で落とさない。
    mem = {'card_stock': {'ミックミー': 5}}
    assert replan._stock_cards(mem, None) == ['ミックミー', 'ミックミー']


def test_the_generic_opener_keeps_the_weak_kit_when_strong_stock_is_thin():
    # Every weak copy must be replaceable: a lone strong card still joins at the
    # card list via strong_card_kit, so the opener stays until 2+ spares exist.
    mem = {'card_stock': {'クースカン': 1, 'イッテツーン': 9}}
    assert replan._stock_cards(mem, None) == ['イッテツーン', 'イッテツーン']


def test_a_pinned_ittetsuun_kit_is_not_upgraded():
    # A chart order whose pinned cards happen to equal the interim opener
    # (2-S1 / 2-V2 in hanjuku_chart) keeps exactly those cards.
    mem = {'card_stock': {'クースカン': 9, 'ミックミー': 9, 'イッテツーン': 9}}
    assert replan._stock_cards(mem, ['イッテツーン', 'イッテツーン']) == ['イッテツーン', 'イッテツーン']


def test_an_unread_stock_keeps_the_generic_opener():
    assert replan._stock_cards({}, None) == list(replan.INTERIM_CARDS)
    assert replan._stock_cards({'card_stock': {}}, None) == list(replan.INTERIM_CARDS)


def test_pinned_copies_do_not_exceed_the_measured_stock():
    # Planning イッテツーンx2 on a stock of 1 stalls the list on the second copy.
    mem = {'card_stock': {'イッテツーン': 1, 'ノリウツール': 1}}
    assert replan._stock_cards(mem, ['イッテツーン', 'イッテツーン']) == ['イッテツーン']


def test_the_upgrade_leaves_the_pending_boss_kit_its_copies(monkeypatch):
    # g825: the strict boss kit's strong copies stay reserved for the boss order.
    from collections import Counter
    from docich.hanjuku.strategy import boss_cards
    monkeypatch.setattr(boss_cards, 'boss_kit',
                        lambda mem: ('x-B1', Counter({'クースカン': 1})))
    mem = {'card_stock': {'クースカン': 2, 'ミックミー': 5}}
    assert replan._stock_cards(mem, None) == ['ミックミー', 'クースカン', 'ミックミー']
    mem = {'card_stock': {'クースカン': 1, 'ミックミー': 5}}
    assert replan._stock_cards(mem, None) == ['ミックミー', 'ミックミー']
    mem = {'card_stock': {'クースカン': 3, 'ミックミー': 5}}
    assert replan._stock_cards(mem, None) == ['ミックミー', 'クースカン', 'クースカン']


def test_generic_fallback_does_not_spend_boss_reserved_stock(monkeypatch):
    from collections import Counter
    from docich.hanjuku.strategy import boss_cards
    monkeypatch.setattr(boss_cards, 'boss_kit',
                        lambda mem: ('x-B1', Counter({'クースカン': 2})))
    mem = {'card_stock': {'イッテツーン': 0, 'クースカン': 2,
                          'ノリウツール': 1}}
    assert replan._stock_cards(mem, None) == ['ノリウツール']
    # Pinned chart orders retain the pre-existing fallback semantics.
    assert replan._stock_cards(mem, ['イッテツーン']) == ['クースカン', 'ノリウツール']


def _adopt_adjusted_order(mem, cards, *, target='ウラノポリス', purpose='attack',
                          source_probe=False):
    """Adopt one validated adjusted order and return its stored form."""
    rid = 'abcd1234abcd1234'
    raw = {'step': 'M1', 'general': 'しょうぐん' if source_probe else 'チコリ',
           'source': replan.chart.home_castle(mem['chapter']),
           'target': target, 'cards': cards, 'after': None}
    if purpose is not None:
        raw['purpose'] = purpose
    if source_probe:
        raw['source_probe'] = True
    doc = replan.chart_adjust.validate({
        'schema': replan.chart_adjust.SCHEMA, 'chapter': mem['chapter'],
        'request_id': rid, 'orders': [raw],
    })
    replan._adopt_plan(mem, doc, rid)
    return replan._plan_region(mem)['chart_plan']['orders'][0]


def test_an_adopted_adjusted_attack_falls_back_to_usable_cards_in_stock():
    planned = ['ミックミー', 'ノリウツール', 'ノリウツール']
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'ミックミー': 0, 'ノリウツール': 0, 'クースカン': 3,
                          'バグストーム': 9}}
    order = _adopt_adjusted_order(mem, planned)
    assert order['cards'] == ['クースカン']
    assert planned == ['ミックミー', 'ノリウツール', 'ノリウツール']


def test_a_chapter2_adjusted_attack_never_falls_back_to_unusable_or_boss_only_cards():
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'ミックミー': 0, 'バルムンク': 9, 'バグストーム': 2,
                          'ノリウツール': 1}}
    order = _adopt_adjusted_order(mem, ['ミックミー'])
    assert order['cards'] == ['ノリウツール']

    only_balmung = {'chapter': 2, 'tick': 100, '_records': [],
                    'card_stock': {'ミックミー': 0, 'バルムンク': 9}}
    order = _adopt_adjusted_order(only_balmung, ['ミックミー'])
    assert order['cards'] == []


def test_an_adopted_adjusted_order_keeps_its_cards_when_stock_is_unread():
    planned = ['ミックミー', 'ノリウツール']
    mem = {'chapter': 2, 'tick': 100, '_records': []}
    order = _adopt_adjusted_order(mem, planned)
    assert order['cards'] == planned


def test_an_explicitly_cardless_adjusted_order_stays_cardless():
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'バグストーム': 3}}
    order = _adopt_adjusted_order(mem, [])
    assert order['cards'] == []


def test_adjusted_moves_and_boss_orders_keep_their_existing_card_policy():
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'バグストーム': 3}}
    move = _adopt_adjusted_order(mem, ['ミックミー'], purpose='move')
    assert move['cards'] == ['ミックミー']

    boss_target = replan.chart.boss_castle(2)
    assert boss_target
    boss_mem = {'chapter': 2, 'tick': 100, '_records': [],
                'card_stock': {'バグストーム': 3}}
    boss = _adopt_adjusted_order(boss_mem, ['ミックミー'], target=boss_target)
    assert boss['cards'] == ['ミックミー']

    probe_mem = {'chapter': 2, 'tick': 100, '_records': [],
                 'card_stock': {'バグストーム': 3}}
    probe = _adopt_adjusted_order(probe_mem, ['ミックミー'],
                                  purpose=None, source_probe=True)
    assert probe['cards'] == ['ミックミー']


def test_an_adopted_adjusted_order_without_purpose_uses_usable_stock_fallback():
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'ミックミー': 0, 'バグストーム': 2, 'ノリウツール': 1}}
    order = _adopt_adjusted_order(mem, ['ミックミー'], purpose=None)
    assert order['cards'] == ['ノリウツール']


def test_an_empty_adjusted_kit_is_refreshed_when_stock_arrives_before_launch():
    planned = ['ミックミー', 'ノリウツール']
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'ミックミー': 0, 'ノリウツール': 0}}
    order = _adopt_adjusted_order(mem, planned)

    assert order['cards'] == []
    assert order['stock_wanted_cards'] == planned

    mem['card_stock'] = {'ミックミー': 1, 'ノリウツール': 0}
    assert _deploy_cards(order, mem) == ['ミックミー']
    assert any(r.get('decision') == 'cards_restocked' for r in mem['_records'])


def test_restocked_empty_kit_logs_only_when_the_refreshed_cards_change():
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'ミックミー': 0, 'ノリウツール': 0}}
    order = _adopt_adjusted_order(mem, ['ミックミー', 'ノリウツール'])

    mem['card_stock'] = {'ミックミー': 1, 'ノリウツール': 0}
    assert _deploy_cards(order, mem) == ['ミックミー']
    assert _deploy_cards(order, mem) == ['ミックミー']
    rows = [r for r in mem['_records'] if r.get('decision') == 'cards_restocked']
    assert len(rows) == 1

    mem['card_stock'] = {'ミックミー': 1, 'ノリウツール': 1}
    assert _deploy_cards(order, mem) == ['ミックミー', 'ノリウツール']
    rows = [r for r in mem['_records'] if r.get('decision') == 'cards_restocked']
    assert len(rows) == 2


def test_a_restocked_empty_kit_never_rewrites_a_launched_order():
    mem = {'chapter': 2, 'tick': 100, '_records': [],
           'card_stock': {'ミックミー': 0}}
    order = _adopt_adjusted_order(mem, ['ミックミー'])
    replan._plan_region(mem)['orders'][order['step']] = 'launched'

    mem['card_stock'] = {'ミックミー': 1}
    assert _deploy_cards(order, mem) == []
    assert not any(r.get('decision') == 'cards_restocked' for r in mem['_records'])
