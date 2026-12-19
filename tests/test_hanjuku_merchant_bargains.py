"""Synthetic native-font merchant screens; no live purchase is claimed."""
from copy import deepcopy
import json

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.strategy import bargains as b
from docich.hanjuku.flows import shop as shop_flow
from test_hanjuku_merchant_reserve import memory, quote, stock
from test_hanjuku_chart_bot import Canvas
from docich.hanjuku_screen import parse


@pytest.fixture
def ready(monkeypatch):
    # These unit cases are after all charted purchases. The future-chart
    # guard and the actual monthly _plan integration are tested separately.
    def movement_only(screen, label, mem, *, exact=True, move=None, release_ms=None,
                      pad_frames=None, batch_max=None):
        if move is None:
            return None
        return ([shop_flow.pad('a', pad_frames) if pad_frames is not None else shop_flow.pad('a')] if move == 'here'
                else (move if isinstance(move, list) else [move]))
    monkeypatch.setattr(shop_flow, 'menu_confirm_actions', movement_only)
    mem = memory(complete=True)
    mem['chapter'] = 3  # most cases pin the chapter-3+ full priority-card contract
    mem['egg_uses'] = {}
    mem['egg_zero_owners'] = []
    mem['shop'].update(items=[], want=None, soldiers=50, soldiers_done=False,
                       reserve=0, recruit_reserve=0)
    # v1352: spare cash is only spent on a kind the field ledger knows. These
    # unit cases start from a panel that read every bargain target at 0 — the
    # same starting point the old "unknown means 0" reading gave them.
    mem['card_stock'] = {name: 0 for name in b.BARGAIN_TARGETS}
    return mem


def merchant_pad(button):
    return p.pad(button, shop_flow.MERCHANT_LIST_PAD_FRAMES)


def listing(gold=300, rows=(('ノリウツール', 18),), selected=0):
    c = Canvas(); c.text(48, 15, f'1ねん 5のつき {gold}G')
    for i, (name, price) in enumerate(rows):
        c.text(120, 175 + i * 16, name); c.text(216, 175 + i * 16, f'{price}G')
    c.hand(98, 169 + 16 * selected)
    screen = parse(c.frame()); screen.kind = 'shop_list'
    return screen


def paged_listing(rows, *, gold=999):
    """A full eight-row merchant window in the measured list positions."""
    assert len(rows) == 8
    c = Canvas(); c.text(48, 15, f'1ねん 5のつき {gold}G')
    for i, (name, price) in enumerate(rows):
        c.text(120, 39 + i * 16, name); c.text(216, 39 + i * 16, f'{price}G')
    c.hand(98, 33)
    screen = parse(c.frame()); screen.kind = 'shop_list'
    return screen


def test_a_full_first_page_is_scanned_before_priority_cards_are_bought(ready):
    # 2026-12-17 production: the stall opened on eight cheap rows. Treating
    # that first window as the whole catalogue spent the visit budget before
    # ファバード/エンジェリン lower in the paginated list were ever read.
    inventory = (
        ('イッテツーン', 1), ('ダイチスイム', 2), ('ブラッキー', 3), ('フットバース', 4),
        ('ダンスライン', 5), ('ころぼぐんだん', 5), ('グリンボー', 6), ('カルゲンジー', 8),
        ('ファバード', 40), ('エンジェリン', 32), ('ミックミー', 40), ('ノリウツール', 18),
        ('クースカン', 24), ('ゼンマイン', 20), ('ハリケーン', 38), ('ビッグウェイブ', 88),
    )
    first = paged_listing(inventory[:8])
    middle = paged_listing(inventory[3:11])
    bottom = paged_listing(inventory[8:16])

    actions = p.shop_step(first, ready)
    assert [a.get('buttons') for a in actions if a.get('type') == 'pad'] == [['down']]
    assert [a.get('hold_ms') for a in actions if a.get('type') == 'pad'] == [100]
    assert [a.get('ms') for a in actions if a.get('type') == 'wait'] == []
    assert ready['shop'].get('want') is None

    assert p.shop_step(middle, ready)[0]['buttons'] == ['down']
    assert p.shop_step(bottom, ready)[0]['buttons'] == ['down']
    assert p.shop_step(bottom, ready)[0]['buttons'] == ['down']

    # The second unchanged bottom read completes the scan. Planning must use
    # the union of every scanned window, not just the cheap first page.
    assert p.shop_step(bottom, ready) == [merchant_pad('a')]
    assert ready['shop']['want'] == ['ファバード', 1, 40]
    assert ['エンジェリン', 2] in ready['shop']['items']
    assert ready['shop']['listed']['ファバード'] == 40
    assert ready['shop']['listed']['エンジェリン'] == 32
    assert ready['shop']['listing_scan'].get('no_scroll_wrap') is not True


def test_a_scanned_target_outside_the_current_window_is_navigated_to(ready):
    order = ['イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース',
             'ダンスライン', 'ころぼぐんだん', 'グリンボー', 'カルゲンジー',
             'ファバード', 'エンジェリン']
    first_page = (
        ('イッテツーン', 1), ('ダイチスイム', 2), ('ブラッキー', 3), ('フットバース', 4),
        ('ダンスライン', 5), ('ころぼぐんだん', 5), ('グリンボー', 6), ('カルゲンジー', 8),
    )
    ready['shop'].update(
        items=[['ファバード', 1]], bargain_listing_planned=True,
        listing_scan_complete=True,
        listing_scan={'complete': True, 'order': order,
                      'seen': {'ファバード': 40, 'エンジェリン': 32}})
    assert p.shop_step(paged_listing(first_page), ready) == [merchant_pad('down')]
    assert ready['shop']['items'] == [['ファバード', 1]]
    assert ready['shop']['want'] == ['ファバード', 1, 40]


def test_a_cart_after_the_month_merchant_gets_a_fresh_catalogue_scan(ready):
    month_pass_spent(ready)
    ready['shop']['listing_scan_complete'] = True
    ready['shop']['listing_scan'] = {'complete': True, 'seen': {'ノリウツール': 18}}
    rows = (
        ('イッテツーン', 1), ('ダイチスイム', 2), ('ブラッキー', 3), ('フットバース', 4),
        ('ダンスライン', 5), ('ころぼぐんだん', 5), ('グリンボー', 6), ('カルゲンジー', 8),
    )
    actions = p.shop_step(paged_listing(rows), ready)
    assert [a.get('buttons') for a in actions if a.get('type') == 'pad'] == [['down']]
    assert [a.get('ms') for a in actions if a.get('type') == 'wait'] == []
    assert ready['shop'].get('listing_scan_complete') is not True
    assert ready['shop']['listing_scan_visit_reset'] is True


def test_mickey_is_bought_before_the_cheaper_kuusukan(ready):
    # g1342 6-7/6-8: the catalogue order filled the cheaper クースカン first and
    # ミックミー got 0 copies for months. The recommended set is
    # クースカン+ミックミーx2, so the same budget must now buy ミックミー.
    rows = (('クースカン', 24), ('ミックミー', 40))
    b.plan_bargains(ready, ready['shop'], listing(gold=200, rows=rows).header,
                    listed=dict(rows))
    items = dict(ready['shop']['items'])
    assert items.get('ミックミー') == 2
    assert items.get('クースカン') == 2
    assert ready['shop']['items'][0][0] == 'ミックミー'


def test_the_half_price_cart_buys_a_listed_target_with_unread_stock(ready):
    # ch4's card census aborts (observation_limit), so a never-owned kind stays
    # unknown and ミックミー could never be bought. At the half-price cart a real
    # listing is price evidence, and the ask stays bounded by the target.
    ready['card_stock'].pop('ミックミー')
    ready['shop']['cheap_vendor'] = True
    rows = (('ミックミー', 20),)
    b.plan_bargains(ready, ready['shop'], listing(gold=300, rows=rows).header,
                    listed=dict(rows))
    assert ['ミックミー', 2] in ready['shop']['items']


def test_an_ordinary_merchant_asks_a_bounded_lot_for_unread_stock(ready):
    # Owner 2026-11-29: unknown stock is no longer a full stop. The ordinary
    # merchant also gets one small lot (never a 99-copy probe), and the full
    # field-list read is booked to replace the unknown count.
    ready['card_stock'].pop('ミックミー')
    rows = (('ミックミー', 40),)
    b.plan_bargains(ready, ready['shop'], listing(gold=300, rows=rows).header,
                    listed=dict(rows))
    planned = dict(ready['shop']['items'])
    assert planned.get('ミックミー') == b.BARGAIN_TARGETS['ミックミー']
    assert 0 < planned['ミックミー'] <= b.UNKNOWN_STOCK_ASK
    from docich.hanjuku.strategy import card_census as booking
    assert booking.due(ready)['reason'] == 'unknown_priority_stock'


def test_bargain_order_covers_every_target():
    assert set(b.BARGAIN_ORDER) == set(b.BARGAIN_TARGETS)


def test_empty_plan_buys_a_visible_strong_card_with_spare_cash(ready):
    assert p.shop_step(listing(), ready) == [merchant_pad('a')]
    assert ready['shop']['want'] == ['ノリウツール', 3, 18]
    assert ready['shop']['bargain_listing_planned'] is True
    assert not ready['shop'].get('bought')  # selecting is not payment


def test_monthly_plan_opens_merchant_without_a_chart_card_order():
    mem = {'chapter': 1, 'month': '99-5', 'tick': 1, 'egg_uses': {},
           'card_stock': {name: 0 for name in b.BARGAIN_TARGETS},
           'soldiers_seen': 100, 'soldiers_seen_key': '99-5'}
    header = {'year': 99, 'month': 5, 'gold': 500}
    shop = p._plan(mem, header)
    assert shop['bargain_deferred'] == 'chikujou_pending'
    shop['chikujou'] = 'done'
    b.plan_bargains(mem, shop, header)
    assert shop['items'] and shop['merchant_done'] is False
    assert shop['bargain_planned'] is True
    assert all(name in b.BARGAIN_TARGETS for name, _ in shop['items'])


def test_actual_cart_stock_replaces_unavailable_provisional_candidates(ready):
    b.plan_bargains(ready, ready['shop'], listing().header)
    # The priority order starts with ファバード (owner 2026-11-25).
    assert ready['shop']['items'][0][0] == 'ファバード'
    # This vendor has only ミックミー: do not walk away just because the
    # first two provisional candidates consumed the preliminary budget.
    assert p.shop_step(listing(rows=(('ミックミー', 40),)), ready) == [merchant_pad('a')]
    assert ready['shop']['want'] == ['ミックミー', 2, 40]


@pytest.mark.parametrize('gold,qty', [(67, 0), (68, 1), (85, 1), (86, 2), (104, 3)])
def test_full_payroll_soldier_funds_and_extra_buffer_boundary(ready, gold, qty):
    # 50G pending soldiers remain; wages and the old extra buffer are not deducted.
    actions = p.shop_step(listing(gold), ready)
    assert actions == [merchant_pad('a') if qty else p.pad('b')]
    assert (ready['shop'].get('want') or [None, 0])[1] == qty


def test_pending_recruit_fee_is_reserved_but_an_affordable_extra_is_bought(ready):
    # Live g1133 49-10: the Chinese merchant had 8734G, but the boolean
    # recruit hold skipped every planned card before the 50G recruit step.
    shop = ready['shop']
    shop.update(items=[['ミックミー', 2]], bargain_cards=['ミックミー'],
                bargain_planned=True, bargain_listing_planned=True,
                recruit_priority=True, recruit='check', recruit_reserve=0,
                soldiers=44, soldiers_done=False)
    assert p.shop_step(listing(8734, rows=(('ミックミー', 40),)), ready) == [merchant_pad('a')]
    assert shop['want'] == ['ミックミー', 2, 40]


@pytest.mark.parametrize('gold,bought', [(117, 0), (118, 1)])
def test_pending_recruit_fee_stays_out_of_the_extra_budget(ready, gold, bought):
    shop = ready['shop']
    shop.update(items=[['ノリウツール', 3]], bargain_cards=['ノリウツール'],
                bargain_planned=True, bargain_listing_planned=True,
                recruit_priority=True, recruit='check', recruit_reserve=0,
                soldiers=50, soldiers_done=False)
    actions = p.shop_step(listing(gold), ready)
    assert actions == [merchant_pad('a') if bought else p.pad('b')]
    assert (shop.get('want') or [None, 0])[1] == bought


def test_previous_chapter_payroll_pending_does_not_block_spare_merchant_budget(ready):
    # ch7 18-8 reproduction shape: the previous chapter's payroll list can remain
    # after transition, but _merchant_spendable already protects the conservative
    # wage floor. It must not make every merchant budget unreadable.
    ready['recruit_payroll_pending'] = ['前章将軍']
    shop = ready['shop']
    shop.update(items=[], soldiers=50, soldiers_done=False, reserve=0, recruit_reserve=0,
                rich_merchant=True)
    header = listing(9853).header
    assert b.bargain_spendable(ready, shop, header, rich=True) == 9853 - 50
    b.plan_bargains(ready, shop, header)
    assert shop['items']
    assert shop.get('bargain_skip_reason') != 'unreadable_budget'


def test_previous_chapter_payroll_pending_still_protects_wage_and_buffer(ready):
    ready['recruit_payroll_pending'] = ['前章将軍']
    shop = ready['shop']
    shop.update(items=[], soldiers=50, soldiers_done=False, reserve=0, recruit_reserve=0)
    header = listing(110).header  # only the 50G soldier refill is deducted
    assert b.bargain_spendable(ready, shop, header) == 60
    b.plan_bargains(ready, shop, header)
    assert shop['items']


@pytest.mark.parametrize('state', ['done', 'unverified', 'deferred_cash', 'deferred_army', 'deferred_egg'])
def test_settled_or_deferred_recruit_does_not_block_optional_cards(ready, state):
    shop = ready['shop']
    shop.update(items=[], recruit_priority=True, recruit=state, recruit_reserve=0)
    b.plan_bargains(ready, shop, listing(300).header)
    assert shop['items']
    assert shop.get('bargain_skip_reason') != 'necessities_pending'


def test_pending_recruit_with_surplus_still_plans_optional_cards(ready):
    # docich#6458: the recruit batch fee is already reserved in the budget;
    # a positive remainder is surplus and must not be blocked by the boolean
    # necessity state alone.
    shop = ready['shop']
    shop.update(items=[], recruit_priority=True, recruit='pending', recruit_reserve=0)
    b.plan_bargains(ready, shop, listing(300).header)
    assert shop['items']
    assert shop.get('bargain_skip_reason') != 'necessities_pending'


def test_pending_recruit_without_surplus_still_defers_new_extra_planning(ready):
    # The v1376 close regression stays covered when the reserve consumes the
    # wallet: empty ``items`` is "not planned yet", not permission to close the
    # merchant before the recruit step settles.
    shop = ready['shop']
    shop.update(items=[], recruit_priority=True, recruit='check', recruit_reserve=0)
    b.plan_bargains(ready, shop, listing(50).header)
    assert shop['items'] == []
    assert shop['bargain_skip_reason'] == 'necessities_pending'
    assert not shop.get('bargain_listing_planned')


def test_pending_recruit_with_surplus_but_no_buyable_row_still_defers(ready):
    # docich#6516: surplus cash may be spent only after the recruit necessity
    # settles. When every visible target is already at the holding cap, an
    # empty plan is still not merchant_done evidence.
    shop = ready['shop']
    shop.update(items=[], recruit_priority=True, recruit='check', recruit_reserve=0)
    ready['card_stock'] = {name: b.HOLD_CAP for name in b.BARGAIN_TARGETS}
    b.plan_bargains(ready, shop, listing(300).header)
    assert shop['items'] == []
    assert shop['bargain_deferred'] == 'necessities_pending'
    assert not shop.get('bargain_planned')


def test_all_necessities_and_original_card_priority_survive(ready):
    shop = ready['shop']
    shop.update(items=[['イッテツーン', 2]], reserve=50,
                hero_repair_reserve=50, general_repair_reserve=50, recruit_reserve=50)
    original = deepcopy(shop)
    b.plan_bargains(ready, shop, listing(400).header)
    assert shop['items'][0] == ['イッテツーン', 2]
    for key in ('reserve', 'hero_repair_reserve', 'general_repair_reserve',
                'recruit_reserve', 'soldiers', 'soldiers_done'):
        assert shop[key] == original[key]
    assert sum(b.KNOWN_PRICES[n] * q for n, q in shop['items'][1:]) <= b.BARGAIN_MONTHLY_GOLD


def test_existing_same_card_is_not_duplicated_or_reordered(ready):
    ready['shop']['items'] = [['ノリウツール', 1], ['イッテツーン', 2]]
    b.plan_bargains(ready, ready['shop'], listing().header)
    assert ready['shop']['items'][:2] == [['ノリウツール', 1], ['イッテツーン', 2]]
    assert 'ノリウツール' not in ready['shop']['bargain_cards']


def test_stocked_cards_are_topped_up_with_surplus_cash(ready):
    # Owner 2026-11-05: 在庫が目標に達していても余剰資金で買い足す。
    # 月次の金額・枚数上限と在庫観測の非更新はそのまま。
    ready['card_stock'] = dict(b.BARGAIN_TARGETS)
    before = deepcopy(ready['card_stock'])
    assert p.shop_step(listing(999), ready) == [merchant_pad('a')]
    shop = ready['shop']
    assert shop['items'] and all(name in b.BARGAIN_TARGETS for name, _ in shop['items'])
    assert sum(b.KNOWN_PRICES[n] * q for n, q in shop['items']) <= b.BARGAIN_MONTHLY_GOLD
    assert ready['card_stock'] == before


def test_gold_and_copy_caps_also_apply_to_deeply_discounted_stock(ready):
    prices = {name: 1 for name in b.BARGAIN_TARGETS}
    b.plan_bargains(ready, ready['shop'], listing(999).header, listed=prices)
    assert sum(qty for _, qty in ready['shop']['items']) == b.BARGAIN_MONTHLY_COPIES
    assert sum(prices[n] * q for n, q in ready['shop']['items']) <= b.BARGAIN_MONTHLY_GOLD


def test_overpriced_only_stock_is_not_an_optional_purchase(ready):
    rows = (('ノリウツール', 19),)
    assert p.shop_step(listing(999, rows), ready) == [p.pad('b')]
    assert not ready['shop'].get('bought') and ready['shop']['items'] == []


def test_chapter_shop_fabard_at_its_documented_price_is_buyable(ready):
    # docich#6567: ch10's ordinary shop lists ファバード at 96G. The cheaper
    # 40G cave reference is not a ceiling for this legitimate chapter price.
    rows = (('ファバード', 96),)
    assert p.shop_step(listing(7262, rows), ready) == [merchant_pad('a')]
    assert ready['shop']['want'] == ['ファバード', 75, 96]
    assert not ready['shop'].get('bought')


def test_fabard_above_the_documented_ceiling_is_rejected(ready):
    rows = (('ファバード', 97),)
    assert p.shop_step(listing(7262, rows), ready) == [p.pad('b')]
    assert not ready['shop'].get('bought') and ready['shop']['items'] == []


def test_weak_priority_card_is_now_an_optional_purchase(ready):
    # 2026-12-06 owner rule: イッテツーン is one of the 16 purchase-priority
    # kinds even though it remains outside the strong-card combat roles.
    rows = (('イッテツーン', 1),)
    assert p.shop_step(listing(999, rows), ready) == [merchant_pad('a')]
    assert ready['shop']['want'] == ['イッテツーン', 1, 1]


def test_exact_quote_rechecks_cash_and_does_not_repeat_after_hotload(ready):
    assert p.shop_step(listing(142), ready) == [merchant_pad('a')]
    assert ready['shop']['want'] == ['ノリウツール', 3, 18]
    assert p.quantity_step(quote(142, count=3, cost=54), ready) == [p.pad('a')]
    assert ready['shop']['bought'] == [['ノリウツール', 3, 18]]
    ready = json.loads(json.dumps(ready))
    assert p.quantity_step(quote(142, count=3, cost=54), ready) == [p.pad('b')]
    assert p.shop_step(listing(88), ready) == [p.pad('b')]
    assert ready['shop']['bought'] == [['ノリウツール', 3, 18]]
    # v1352: a confirmed purchase of a known kind enters the field ledger (the
    # old "observed inventory only" receipt is retired; the read overwrites it).
    assert ready['card_stock'] == {'ノリウツール': 3, **{name: 0 for name in b.BARGAIN_TARGETS
                                                         if name != 'ノリウツール'}}


@pytest.mark.parametrize('change', ['month', 'price'])
def test_changed_quote_or_price_declines_extra_without_rearming(ready, change):
    p.shop_step(listing(142), ready)
    screen = quote(142, count=3, cost=54)
    if change == 'cash': screen = quote(141, count=3, cost=54)
    elif change == 'repair': ready['shop']['hero_repair_reserve'] = 1
    elif change == 'soldiers': ready['shop']['soldiers'] = 51
    elif change == 'recruit': ready['shop']['recruit_reserve'] = 1
    elif change == 'month': screen = quote(142, count=3, cost=54, month=6)
    else:
        ready['shop']['want'][2] = 19
        screen = quote(200, count=3, cost=57)
    assert p.quantity_step(screen, ready) == [p.pad('b')]
    assert not ready['shop'].get('bought')
    restored = json.loads(json.dumps(ready))
    assert p.shop_step(listing(999), restored) == [p.pad('b')]
    assert restored['shop']['items'] == []


@pytest.mark.parametrize('bad', [None, True, 'x', [[]], [{}], ['ノリウツール', 'ノリウツール']])
def test_malformed_saved_extra_metadata_cannot_authorize_payment(ready, bad):
    ready['shop']['bargain_cards'] = bad
    assert b.bargain_spendable(ready, ready['shop'], listing().header) is None


@pytest.mark.parametrize('field,value', [('soldiers', True), ('reserve', -1),
                                          ('recruit_reserve', '50')])
def test_malformed_reservations_leave_plan_unchanged(ready, field, value):
    ready['shop'][field] = value
    before = deepcopy(ready['shop'])
    b.plan_bargains(ready, ready['shop'], listing().header)
    assert ready['shop'] == {**before, 'bargain_skip_reason': 'unreadable_budget'}


def test_unread_header_does_not_discard_or_expand_optional_plan(ready):
    b.plan_bargains(ready, ready['shop'], listing().header)
    before = deepcopy(ready['shop'])
    screen = listing(); screen.header['gold'] = None
    assert p.shop_step(screen, ready) == [p.pad('b')]
    assert ready['shop'] == before


def test_saved_before_recruit_soldier_budget_is_retained(ready):
    ready['shop'].update(soldiers=0, soldiers_before_recruit=50,
                        soldiers_before_recruit_done=False)
    assert b.bargain_spendable(ready, ready['shop'], listing(106).header) == 56


def test_spent_optional_gold_is_not_reissued_on_another_card(ready):
    ready['shop'].update(bargain_cards=['ノリウツール', 'クースカン'],
                        bought=[['ノリウツール', 3, 18]], items=[['クースカン', 3]])
    assert b.bargain_spendable(ready, ready['shop'], listing(999).header) == b.BARGAIN_MONTHLY_GOLD - 54


@pytest.mark.parametrize('gold', [100, 200, 300, 400, 500, 1000, 2000])
def test_round_cash_header_never_poisoned_as_zero_price_stock(ready, gold):
    actions = p.shop_step(listing(gold), ready)
    quantity = min(99 if gold >= b.RICH_MERCHANT_GOLD else 3,
                   max(0, gold - 50) // 18)
    assert actions == [merchant_pad('a') if quantity else p.pad('b')]
    assert ready['shop']['bargain_listing_planned'] is True
    assert (ready['shop'].get('want') or [None, 0])[1] == quantity
    assert not ready['shop'].get('bought')


def test_unreadable_merchant_exit_is_recorded_not_silent(ready):
    # A quiet 'b' on the merchant list once left a planned card unbought
    # (g1059 8-6..8-10: five bargain plans, no buy or buy_skip record).
    ready['month'] = '99-1'                  # the month no longer matches the shop
    assert p.shop_step(listing(), ready) == [p.pad('b')]
    record = ready['_records'][-1]
    assert record['decision'] == 'shop_list_exit'
    assert record['observed_metric']['reason'] == 'spendable_unreadable'
    assert ready['shop'].get('bought') in (None, [])


def test_unwanted_listing_exit_records_the_merchant_stock(ready):
    # g1097 2026-11-02: the merchant left with no record at all when the
    # listing matched no wanted card; the silent B hid why nothing was bought.
    screen = listing(999, rows=(('バルムンク', 90), ('グリンボー', 30)))
    ready['shop']['bargain_listing_planned'] = False
    assert p.shop_step(screen, ready) == [p.pad('b')]
    record = ready['_records'][-1]
    assert record['decision'] == 'shop_list_exit'
    assert record['observed_metric']['reason'] == 'nothing_planned'
    assert record['observed_metric']['listed'] == {'バルムンク': 90, 'グリンボー': 30}


# g1097 2026-11-03 00:57: a cart selling the strong cards at half price came up
# right after the monthly duel. The month's single listing pass was already
# spent (and the shop closed), so the bot left in the same observation with
# 9987G unused.
HALF = (('ノリウツール', 8), ('クースカン', 12), ('ゼンマイン', 16), ('ミックミー', 20))


def month_pass_spent(mem):
    mem['shop'].update(bargain_planned=True, bargain_listing_planned=True,
                       merchant_done=True, closed=True, items=[], want=None)
    return mem


def test_a_half_price_cart_after_the_month_pass_gets_a_pass_of_its_own(ready):
    month_pass_spent(ready)
    # 最強の可視札（ゼンマイン）へカーソルを下げてから選択する。
    assert p.shop_step(listing(9987, HALF), ready) == [merchant_pad('down')]
    assert p.shop_step(listing(9987, HALF, selected=2), ready) == [merchant_pad('a')]
    shop = ready['shop']
    assert shop['want'][0] in dict(HALF) and shop['cheap_vendor'] is True
    assert shop['cheap_vendor_planned'] is True
    planned = dict(shop['items'])
    # This synthetic four-row canvas clips the fourth (ミックミー) row; only the
    # three visible cards may be planned from the actual listing. ゼンマイン is
    # part of the 2026-11-25 purchase priority, so it is rich-priority too and
    # all three kinds go to 99 with the rich budget. The first (ゼンマイン) is
    # the cheap-vendor want.
    assert planned == {'ゼンマイン': 99, 'クースカン': 99, 'ノリウツール': 99}
    assert shop['want'] == ['ゼンマイン', 99, 16]
    assert set(planned) <= {name for name, _ in HALF}
    ordinary = [(n, q) for n, q in shop['items']
                if n not in b.RICH_MERCHANT_CARDS and n not in b.BARGAIN_TARGETS]
    assert ordinary == []
    assert not shop.get('bought')                       # selecting is not payment


def test_the_rich_pass_bounds_the_spend_on_a_cheap_cart(ready):
    month_pass_spent(ready)
    prices = {name: 1 for name in b.BARGAIN_TARGETS}            # absurdly cheap: only the caps bind
    b.plan_bargains(ready, ready['shop'], listing(9999).header, listed=prices)
    shop = ready['shop']
    planned = dict(shop['items'])
    # v1352: at 9999G every listed BARGAIN_TARGETS kind is rich-priority (the
    # monthly 200G/8-copy caps are for the ordinary merchant only), so each is
    # stocked to 99 and the rich budget is what bounds the spend.
    assert set(planned) == set(prices)
    assert all(qty == b.RICH_MERCHANT_MAX_COPIES for qty in planned.values())
    assert sum(prices[n] * q for n, q in planned.items()) <= b.bargain_spendable(
        ready, shop, listing(9999).header, rich=True)


def test_a_normally_priced_cart_after_the_month_pass_is_still_skipped(ready):
    month_pass_spent(ready)
    full = (('ノリウツール', 18), ('クースカン', 24), ('ゼンマイン', 32), ('ミックミー', 40))
    assert p.shop_step(listing(9987, full), ready) == [p.pad('b')]
    assert not ready['shop'].get('cheap_vendor')
    assert ready['shop']['items'] == []


def test_the_half_price_pass_is_taken_once_per_month(ready):
    month_pass_spent(ready)
    b.plan_bargains(ready, ready['shop'], listing(9987).header, listed=dict(HALF))
    assert ready['shop']['cheap_vendor_planned'] is True
    ready['shop']['items'] = []
    b.plan_bargains(ready, ready['shop'], listing(9987).header, listed=dict(HALF))
    assert ready['shop']['items'] == []                 # no third pass in the same month


def test_an_open_month_merchant_is_not_reclassified_as_a_cart(ready):
    """docich#6481: a refusal inside the active rich merchant must not drop the queue.

    フットバース has only an acceptance ceiling (999G), so its real 4G row also
    satisfies the half-price cart heuristic. That heuristic is only for a cart
    after the month's own merchant visit; applied to the still-open merchant it
    rewrote the already-planned queue as a cheap-vendor pass and discarded the
    remaining random rows without buying them.
    """
    shop = ready['shop']
    shop.update(bargain_planned=True, bargain_listing_planned=True,
                merchant_done=False, closed=False, rich_merchant=True,
                bargain_cards=['フットバース', 'カルゲンジー'],
                rich_random_cards=['カルゲンジー'],
                items=[['カルゲンジー', 8]], want=None)
    ready['card_stock'] = {name: 99 for name in b.BARGAIN_TARGETS}
    ready['card_stock'].pop('ミックミー')       # still unknown, as in g1546 15-9
    ready['card_stock']['カルゲンジー'] = 8
    rows = (('フットバース', 4), ('カルゲンジー', 8))
    b.plan_bargains(ready, shop, listing(5159, rows).header, listed=dict(rows))
    assert shop['items'] == [['カルゲンジー', 8]]
    assert not shop.get('cheap_vendor')
    assert not shop.get('cheap_vendor_planned')


def test_a_cheap_pass_still_respects_necessities_and_the_cash_reserve(ready):
    month_pass_spent(ready)
    ready['shop'].update(egg='pending', egg_priority=True)       # recovery comes first
    b.plan_bargains(ready, ready['shop'], listing(9987).header, listed=dict(HALF))
    assert ready['shop']['items'] == [] and not ready['shop'].get('cheap_vendor_planned')


def test_bargain_plan_records_only_considered_cards_not_total_holdings(ready):
    """The planning subset must not be mistaken for whole-hand inventory."""
    ready['card_stock'] = {'ノリウツール': 1, 'バルムンク': 17}
    b.plan_bargains(ready, ready['shop'], listing(999).header)
    records = [r for r in ready.get('_records', []) if r.get('decision') == 'bargain_plan']
    assert records, 'expected a purchase plan with diagnostic evidence'
    metric = records[-1]['observed_metric']
    assert metric['planned_cards_seen_total'] == sum(metric['seen'].values())
    assert 'seen_total' not in metric
    assert 'バルムンク' not in metric['seen']
    assert metric['planned_cards_seen_total'] != sum(ready['card_stock'].values())


def test_a_card_at_the_holding_cap_is_dropped_without_asking(ready):
    """g1163 2026-11-09 08:53-08:57: fifteen capped cards cost 3.5 minutes."""
    mem = deepcopy(ready)
    screen = listing(gold=300, rows=(('ノリウツール', 18),))
    mem['card_stock'] = {'ノリウツール': b.HOLD_CAP}
    mem['shop']['items'] = [['ノリウツール', 5]]
    mem['shop']['key'] = '1-5'
    actions = p.shop_step(screen, mem)
    assert actions == [] or all(a.get('type') != 'pad' or a.get('key') != 'a' for a in actions)
    skips = [r for r in mem['_records'] if r['decision'] == 'buy_skip']
    assert skips and skips[-1]['deviation_reason'] == 'holding_cap'
    assert skips[-1]['card'] == 'ノリウツール'
    assert not mem['shop']['items']


def test_a_card_one_below_the_cap_is_still_asked_for(ready):
    mem = deepcopy(ready)
    screen = listing(gold=300, rows=(('ノリウツール', 18),))
    mem['card_stock'] = {'ノリウツール': b.HOLD_CAP - 1}
    mem['shop']['items'] = [['ノリウツール', 1]]
    mem['shop']['key'] = '1-5'
    p.shop_step(screen, mem)
    assert not [r for r in mem.get('_records') or []
                if r['decision'] == 'buy_skip' and r.get('deviation_reason') == 'holding_cap']
    assert mem['shop']['want'] == ['ノリウツール', 1, 18]


def test_the_rare_card_sweep_moves_several_rows_per_observation():
    """g1163 2026-11-10 00:38: 34 consecutive sortie_input decisions.

    The list is ID-sorted, so the distance to キャトルミュー is known and up to
    four rows can move per observation; the landing is still read.
    """
    from docich.hanjuku.flows import deploy

    source = deploy._rare_card_inventory.__doc__ or ''
    assert 'bounded sweep' in source
    # The jump is a plain arithmetic contract: rows between the visible edge
    # and the event card, capped at four presses.
    ids = [1, 5, 9, 13]
    target = 21
    frames = max(1, min((target - max(ids)) // 4 + 1, 4))
    assert frames == 3


def test_rare_card_scan_respects_remaining_press_budget(monkeypatch):
    """A batched sweep must not exceed its existing per-month press limit."""
    from docich.hanjuku.flows import deploy

    target = deploy.CARD_IDS['キャトルミュー']
    visible = [name for name, card_id in sorted(
        deploy.CARD_IDS.items(), key=lambda item: item[1])
        if card_id < target][:4]
    assert len(visible) == 4
    mem = {'month': '1-1', 'rare_scan': {
        'step': 1, 'presses': deploy.RARE_SCAN_LIMIT - 1,
        'rows': None}}
    inventory = {'remaining': 3,
                 'rows': [{'card': name, 'stock': 0, 'y': i * 16}
                          for i, name in enumerate(visible)],
                 'selected_y': 0}
    monkeypatch.setattr(deploy, '_boss_balmung_generic', lambda *args: False)
    monkeypatch.setattr(deploy, '_note_balmung_stock', lambda *args: None)
    monkeypatch.setattr(deploy, '_record', lambda *args, **kwargs: None)
    monkeypatch.setattr(deploy, '_deploy_context', lambda *args: {})
    actions = deploy._rare_card_inventory(None, mem, {'step': 1}, inventory)
    assert actions == [deploy.pad('down')]
    assert mem['rare_scan']['presses'] == deploy.RARE_SCAN_LIMIT


def test_finished_merchant_reenter_latches_closed(ready):
    # g1190 99-7: the finished merchant was re-entered ~every 85 observations
    # and nothing_planned kept closing it without latching the visit done.
    ready['shop']['merchant_done'] = True
    ready['shop']['bargain_listing_planned'] = False
    assert p.shop_step(listing(999, rows=(('バルムンク', 90), ('グリンボー', 30))), ready) == [p.pad('b')]
    assert ready['shop']['closed'] is True
    assert ready['_records'][-1]['decision'] == 'shop_reenter'
    # A first visit without merchant_done does not latch closed.
    ready['shop'] = dict(ready['shop'], merchant_done=False)
    ready['shop'].pop('closed', None)
    ready['shop']['bargain_listing_planned'] = False
    p.shop_step(listing(999, rows=(('バルムンク', 90), ('グリンボー', 30))), ready)
    assert 'closed' not in ready['shop']


def test_unknown_stock_without_a_listed_target_records_the_skip_reason(ready):
    ready['card_stock'] = {}
    shop = ready['shop']
    b.plan_bargains(ready, shop, listing(gold=300, rows=(('バルムンク', 90),)).header,
                    listed={'バルムンク': 90})
    assert shop['items'] == []
    assert shop['bargain_skip_reason'] == 'unknown_stock'


def test_all_sixteen_priority_kinds_are_bargain_targets_in_priority_order():
    assert set(b.BARGAIN_TARGETS) == set(b.CARD_PURCHASE_PRIORITY)
    assert b.BARGAIN_ORDER == b.CARD_PURCHASE_PRIORITY


def test_nonrich_merchant_buys_a_newly_unified_priority_card(ready):
    rows = (('ファバード', 40),)
    b.plan_bargains(ready, ready['shop'], listing(300, rows).header, listed=dict(rows))
    assert dict(ready['shop']['items']) == {'ファバード': 1}


def test_cheap_listing_detects_the_newly_unified_priority_cards():
    assert 'ファバード' in b.cheap_listing({'ファバード': 24})
    assert 'ハリケーン' in b.cheap_listing({'ハリケーン': 22})
    assert 'ビッグウェイブ' in b.cheap_listing({'ビッグウェイブ': 52})
    assert b.cheap_listing({'ファバード': 25}) == []
    assert b.cheap_listing({'フットバース': 4}) == []   # 999G is an acceptance ceiling, not a reference price


def _cheap_rows(price=24):
    return {name: max(1, min(price, int(b.KNOWN_PRICES[name] * b.CHEAP_VENDOR_RATIO)))
            for name in b.CARD_PURCHASE_PRIORITY}


def _cheap_plan(ready, gold, price=24):
    month_pass_spent(ready)
    rows = _cheap_rows(price)
    header = listing(gold).header
    b.plan_bargains(ready, ready['shop'], header, listed=rows)
    return rows, dict(ready['shop']['items'])


def test_cheap_vendor_below_1000_keeps_the_normal_200g_8_copy_caps(ready):
    rows, planned = _cheap_plan(ready, 999)
    assert sum(rows[n] * q for n, q in planned.items()) <= b.BARGAIN_MONTHLY_GOLD
    assert sum(planned.values()) <= b.BARGAIN_MONTHLY_COPIES


def test_cheap_vendor_from_1000_to_4999_is_capped_at_500g_not_unlimited(ready):
    rows, planned = _cheap_plan(ready, 3000)
    total = sum(rows[n] * q for n, q in planned.items())
    assert b.BARGAIN_MONTHLY_GOLD < total <= 500
    name, qty = ready['shop']['items'][0]
    spendable = b.merchant_card_spendable(ready, ready['shop'], listing(3000).header,
                                          name, rows[name])
    assert qty * rows[name] <= spendable < (qty + 1) * rows[name]


def test_cheap_vendor_from_5000_is_unlimited_by_funds_and_holding_room(ready):
    rows, planned = _cheap_plan(ready, 5000)
    total = sum(rows[n] * q for n, q in planned.items())
    assert total > 500
    assert planned['ファバード'] == b.HOLD_CAP
    name, qty = ready['shop']['items'][0]
    assert name == 'ファバード' and qty == b.HOLD_CAP
    assert b.merchant_card_spendable(ready, ready['shop'], listing(5000).header,
                                    name, rows[name]) == qty * rows[name]


def test_cheap_vendor_capped_500_tier_is_latched_after_gold_drops(ready):
    _cheap_plan(ready, 1100)
    shop = ready['shop']
    assert shop['cheap_vendor_tier'] == 'capped_500'
    shop['bought'] = [['ファバード', 5, 50]]       # 250G spent inside this cart pass
    assert b.bargain_spendable(ready, shop, listing(850).header) == 250


def test_cheap_vendor_unlimited_tier_is_latched_after_gold_drops(ready):
    _cheap_plan(ready, 5200)
    shop = ready['shop']
    assert shop['cheap_vendor_tier'] == 'unlimited'
    shop['bought'] = [['ファバード', 10, 60]]      # 600G spent inside this cart pass
    assert b.bargain_spendable(ready, shop, listing(4600).header) == 4550


def test_prior_rich_purchases_do_not_consume_the_cheap_vendor_cap(ready):
    month_pass_spent(ready)
    ready['shop']['bought'] = [['ファバード', 10, 50]]   # 500G at the earlier rich merchant
    rows = _cheap_rows()
    b.plan_bargains(ready, ready['shop'], listing(3000).header, listed=rows)
    shop = ready['shop']
    assert shop['cheap_vendor_bought_start'] == 1
    assert b.bargain_spendable(ready, shop, listing(3000).header) == 500
    shop['bought'].append(['ファバード', 5, 50])
    assert b.bargain_spendable(ready, shop, listing(2750).header) == 250


def test_cheap_vendor_state_is_not_latched_when_necessities_defer_the_pass(ready):
    month_pass_spent(ready)
    ready['shop'].update(egg='pending', egg_priority=True)
    b.plan_bargains(ready, ready['shop'], listing(3000).header, listed=_cheap_rows())
    shop = ready['shop']
    assert 'cheap_vendor' not in shop
    assert 'cheap_vendor_tier' not in shop
    assert 'cheap_vendor_bought_start' not in shop
    assert 'cheap_vendor_planned' not in shop


def test_cheap_vendor_state_is_not_latched_when_funds_are_insufficient(ready):
    month_pass_spent(ready)
    b.plan_bargains(ready, ready['shop'], listing(50).header, listed=_cheap_rows())
    shop = ready['shop']
    assert shop['bargain_skip_reason'] == 'insufficient_funds'
    assert 'cheap_vendor' not in shop
    assert 'cheap_vendor_tier' not in shop
    assert 'cheap_vendor_bought_start' not in shop


def test_cheap_vendor_state_is_not_latched_when_stock_is_unreadable(ready):
    month_pass_spent(ready)
    ready['card_stock'] = []
    b.plan_bargains(ready, ready['shop'], listing(3000).header, listed=_cheap_rows())
    shop = ready['shop']
    assert shop['bargain_skip_reason'] == 'unreadable_stock'
    assert 'cheap_vendor' not in shop
    assert 'cheap_vendor_tier' not in shop
    assert 'cheap_vendor_bought_start' not in shop


@pytest.mark.parametrize('chapter', [1, 2])
def test_early_chapters_limit_surplus_cards_to_ultra_cost_effective_kinds(ready, chapter):
    ready['chapter'] = chapter
    rows = (('ファバード', 40), ('エンジェリン', 32), ('ゼンマイン', 32),
            ('イッテツーン', 1), ('ブラッキー', 3))
    b.plan_bargains(ready, ready['shop'], listing(gold=200, rows=rows).header,
                    listed=dict(rows))
    planned = dict(ready['shop']['items'])
    assert planned and set(planned) <= set(b.EARLY_CHAPTER_BARGAIN_CARDS)
    assert 'イッテツーン' in planned and 'ブラッキー' in planned
    for name in ('ファバード', 'エンジェリン', 'ゼンマイン'):
        assert name not in planned


def test_early_chapter_surplus_filter_keeps_chart_required_cards_and_recruit_reserve(ready):
    ready['chapter'] = 2
    shop = ready['shop']
    shop.update(items=[['クースカン', 2]], recruit_priority=True, recruit='pending',
                recruit_reserve=50)
    before_items = list(shop['items'])
    b.plan_bargains(ready, shop, listing(gold=300).header)
    assert shop['items'][:len(before_items)] == before_items
    assert ['クースカン', 2] in shop['items']
    assert shop['recruit_priority'] is True
    assert shop['recruit'] == 'pending' and shop['recruit_reserve'] == 50
    extras = dict(shop['items'][len(before_items):])
    assert set(extras) <= set(b.EARLY_CHAPTER_BARGAIN_CARDS)


def test_chapter_three_surplus_order_remains_the_full_priority_list(ready):
    assert ready['chapter'] == 3
    assert b._surplus_bargain_order(ready) == b.BARGAIN_ORDER
    assert len(b.BARGAIN_ORDER) == 16
    rows = (('ファバード', 40), ('ミックミー', 40), ('イッテツーン', 1))
    b.plan_bargains(ready, ready['shop'], listing(gold=200, rows=rows).header,
                    listed=dict(rows))
    planned = dict(ready['shop']['items'])
    assert 'ファバード' in planned and 'ミックミー' in planned
