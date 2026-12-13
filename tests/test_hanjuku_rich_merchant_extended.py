"""Rich merchant owner policy: every priority card, then optional random stock.

All stock and quotes in these tests are synthetic, not observed live prices.
"""
from copy import deepcopy

from docich.hanjuku.strategy import bargains as b
from test_hanjuku_merchant_bargains import ready, listing


RICH_ROWS = {
    'ファバード': 40,
    'エンジェリン': 32,
    'ハリケーン': 38,
    'ビッグウェイブ': 88,
    'マグネガキン': 34,
    'ドデカヘー': 72,
    'リューキーシ': 68,
    'ミックミー': 40,
    'ゼンマイン': 32,
    'クースカン': 24,
    'ノリウツール': 18,
    'イッテツーン': 1,
    'グリンボー': 6,
    'フットバース': 15,  # No reference gold price; only an observed quote may authorize it.
    'ころぼぐんだん': 5,
    'ブラッキー': 3,
}


def test_all_priority_cards_are_considered_before_random(ready):
    ready['card_stock'] = {name: 0 for name in RICH_ROWS}   # a panel read them at 0
    shop = ready['shop']
    header = listing(9000).header
    b.plan_bargains(ready, shop, header, listed=RICH_ROWS)
    chosen = dict(shop['items'])
    assert b.RICH_MERCHANT_CARDS == b.CARD_PURCHASE_PRIORITY
    assert set(b.RICH_MERCHANT_CARDS) == set(RICH_ROWS)
    assert all(chosen.get(name, 0) > 0 for name in RICH_ROWS)
    assert all(qty <= 99 for qty in chosen.values())
    assert sum(RICH_ROWS[name] * qty for name, qty in chosen.items()) <= 9000 - 50
    # The plan follows the owner's priority, not the listing's price order.
    assert [name for name, _ in shop['items']] == list(b.CARD_PURCHASE_PRIORITY)
    assert not shop.get('rich_random_cards')


def test_unknown_reference_price_is_not_assumed_without_a_listing(ready):
    ready['card_stock'] = {'フットバース': 0, 'ピッグローラー': 0}
    shop = ready['shop']
    header = listing(1000).header
    b.plan_bargains(ready, shop, header)  # only preliminary, no invented stock
    assert all(name not in dict(shop['items']) for name in ('フットバース', 'ピッグローラー'))
    b.plan_bargains(ready, shop, header, listed={'フットバース': 15, 'ピッグローラー': 12})
    chosen = dict(shop['items'])
    assert chosen.get('フットバース', 0) > 0
    # ピッグローラー dropped out of the 2026-11-25 purchase priority: it may
    # only come from the leftover-cash random pass, never be stocked to 99.
    assert chosen.get('ピッグローラー', 0) <= b.RICH_RANDOM_MAX_COPIES


def test_requested_special_cards_are_priority_even_below_rich_threshold(ready):
    shop = ready['shop']
    b.plan_bargains(ready, shop, listing(999).header, listed={'フットバース': 15})
    assert dict(shop['items']) == {'フットバース': 1}


def test_spare_cash_may_buy_random_observed_cards_reproducibly(ready):
    header = listing(1000).header
    rows = {'ダンスライン': 5, 'カルゲンジー': 8, 'ラピニアール': 12, 'ブラックホール': 52}
    ready['card_stock'] = {name: 0 for name in rows}       # a panel read them at 0
    initial = deepcopy(ready)
    b.plan_bargains(ready, ready['shop'], header, listed=rows)
    b.plan_bargains(initial, initial['shop'], header, listed=rows)
    chosen = dict(ready['shop']['items'])
    assert chosen == dict(initial['shop']['items'])
    selected = ready['shop']['rich_random_cards']
    assert selected and len(selected) <= b.RICH_RANDOM_MAX_KINDS
    assert set(chosen) == set(selected)
    assert all(0 < chosen[name] <= b.RICH_RANDOM_MAX_COPIES for name in selected)
    assert all(name not in b.RICH_MERCHANT_CARDS for name in selected)
    assert sum(rows[name] * qty for name, qty in chosen.items()) <= 1000 - 50
    for name in selected:
        assert b.merchant_card_spendable(ready, ready['shop'], header, name, rows[name]) >= rows[name]


def test_daichi_swim_reference_price_allows_random_purchase(ready):
    # #6204: ダイチスイム is a normal 2G card (2,7-10話). Without the reference
    # price it never entered RICH_RANDOM_CARDS and even a 2G listing was skipped.
    ready['card_stock'] = {name: 99 for name in b.RICH_MERCHANT_CARDS}
    ready['card_stock']['ダイチスイム'] = 0
    rows = {'ダイチスイム': 2}
    b.plan_bargains(ready, ready['shop'], listing(1000).header, listed=rows)
    assert dict(ready['shop']['items']) == {'ダイチスイム': b.RICH_RANDOM_MAX_COPIES}
    assert ready['shop']['rich_random_cards'] == ['ダイチスイム']


def test_deadgun_and_firevoice_reference_prices_allow_random_purchase(ready):
    # docich#6683 (ch12 26-10): every priority card in the merchant lineup was
    # already at 99, while デッドガン (16G) and ファイアーボイス (44G) were
    # readable at 0. They are normal chapter-shop cards, so the rich merchant's
    # leftover-cash random pass may stock them like the other non-priority kinds.
    rows = {
        'ころぼぐんだん': 5,
        'クースカン': 24,
        'デッドガン': 16,
        'ドデカヘー': 72,
        'ノリウツール': 18,
        'ファイアーボイス': 44,
        'ファバード': 96,
        'ラピニアール': 12,
    }
    ready['card_stock'] = {name: 99 for name in b.RICH_MERCHANT_CARDS}
    ready['card_stock'].update({'デッドガン': 0, 'ファイアーボイス': 0,
                                'ラピニアール': 99})
    b.plan_bargains(ready, ready['shop'], listing(9999).header, listed=rows)
    assert dict(ready['shop']['items']) == {
        'デッドガン': b.RICH_RANDOM_MAX_COPIES,
        'ファイアーボイス': b.RICH_RANDOM_MAX_COPIES,
    }
    assert set(ready['shop']['rich_random_cards']) == {'デッドガン', 'ファイアーボイス'}
    assert ready['shop'].get('bargain_skip_reason') != 'no_target'


def test_random_names_are_never_selected_below_rich_threshold(ready):
    b.plan_bargains(ready, ready['shop'], listing(999).header,
                    listed={'ダンスライン': 5, 'ラピニアール': 12})
    assert ready['shop']['items'] == []


def test_holding_room_limits_newly_requested_cards(ready):
    ready['card_stock'] = {'グリンボー': 96, 'ハリケーン': 99}
    b.plan_bargains(ready, ready['shop'], listing(9000).header,
                    listed={'グリンボー': 6, 'ハリケーン': 38})
    assert dict(ready['shop']['items']) == {'グリンボー': 3}
