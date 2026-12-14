"""The month must not close the merchant before eggs/recruits run (v1376).

Production g1314 v1376: months 93-12 and 94-1 wrote month_merchant_skipped
19 s / 28 s after month_seen because the first plan_bargains returned early on
``_necessities_pending`` and left ``items`` empty; flows/month.py read that as
"nothing to buy" and set merchant_done before the egg/recruit sub ever ran.

The merchant's own purchase confirmation is also covered here: the generic
quantity-confirm A used to spend the money without recording buy/last_buy/
card_stock, so the next list asked for the same card again and the
holding-limit refusal was learned against the wrong state (prod v1374 93-9:
494G, buy 0, refusal 3).
"""
from pathlib import Path
import sys
from docich.hanjuku.state.regions import flow as _flow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku_bot import decide
from docich.hanjuku_screen import parse
from docich.hanjuku.strategy import bargains
from test_hanjuku_chart_bot import Canvas, MONTH_GRID, month_canvas
from test_hanjuku_merchant_reserve import memory


IDENTITY = {'game': 'hanjuku-hero', 'generation': 7,
            'runtime_id': 'g7-synthetic', 'lease_id': 'synthetic-lease'}


def month_memory(*, egg='pending', recruit=False, gold=9999, stock_count=0):
    mem = {
        'chapter': 1, 'month': '1-7', 'tick': 100,
        '_run_identity': dict(IDENTITY),
        'survey_run_identity': dict(IDENTITY),
        'soldiers_seen': 60, 'soldiers_seen_key': '1-7',
        'soldiers_seen_scope': [dict(IDENTITY), 1, '1-7'],
        'hanjuku_level_seen': {'scope': [1, '1-7']},
        # The free monthly country scan already spent its budget: otherwise
        # hanjuku_house.step owns the menu before month_step (it records
        # scan_started and presses メインメニュー), and no purchase plan runs.
        'recruit_month_scan_attempts': {'scope': [1, '1-7'], 'count': 2},
        'egg_uses': {'ココット': 0},
        'card_stock': {name: stock_count for name in bargains.KNOWN_PRICES},
        'shop': {'key': '1-7', 'items': [], 'want': None, 'soldiers': 0,
                 'soldiers_done': True, 'merchant_done': False,
                 'gold_start': gold, 'variant': 'soldier_refill_only',
                 'egg': egg, 'egg_priority': egg == 'pending',
                 'reserve': 50 if egg == 'pending' else 0},
    }
    if recruit:
        # A measured roster keeps the recruit step executable in this
        # synthetic month: without it the flow can only defer the fee and the
        # month would close before the assertion. One general in the home
        # castle is a real shortage against the 32-general target.
        mem['recruit_roster'] = {
            'identity': dict(IDENTITY), 'chapter': 1, 'month': '1-7',
            'tick': 90, 'complete': True, 'names': ['ココット'],
            'wages': {'ココット': 1}}
        # The monthly country totals are already measured, so the recruit
        # count is not 'unverified' and the house scan is released to the
        # month flow. One general is a real shortage against the 32 target.
        mem['country_general_count'] = {
            'identity': dict(IDENTITY), 'count': 1, 'scope': [1, '1-7'],
            'tick': 100}
        mem['country_soldier_count'] = {
            'identity': dict(IDENTITY), 'count': 60, 'scope': [1, '1-7'],
            'tick': 100}
        mem['shop'].update(recruit='check', recruit_priority=True,
                           recruit_reserve=100)
    return mem


def decisions(state):
    return [row.get('decision') for row in state.get('_records') or ()]


def finish_egg(shop):
    shop.update(egg='done', egg_priority=False, reserve=0)


def test_a_pending_egg_does_not_close_the_merchant():
    frame = month_canvas(9999, on='しょうにん', month=7)
    mem = month_memory(egg='pending')
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    assert 'month_merchant_skipped' not in decisions(state)
    # The merchant is not even planned while egg recovery still owns the
    # menu; after #6945 its budget is the post-necessity/post-ちくじょう balance.
    assert 'bargain_planned' not in state['policy']['shop']
    assert 'bargain_deferred' not in state['policy']['shop']

    # The recovery is settled: the same month menu must now plan the known
    # shortage and opens the merchant.
    _flow(state['policy']).pop('month_sub', None)
    finish_egg(state['policy']['shop'])
    actions, state = decide(frame, state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['items'], 'the settled month must plan the known shortage'
    assert not shop.get('bargain_deferred')
    assert 'month_merchant_skipped' not in decisions(state)
    assert actions == [policy.pad('a')]
    assert state['policy'].get('month_merchant_confirm') is True


def test_a_transient_unread_recovery_row_keeps_the_month_available_for_retry():
    c = Canvas()
    c.text(48, 15, '1ねん 7のつき 9999G')
    for label, (x, y) in MONTH_GRID.items():
        if label != 'たまごのかいふく':
            c.text(x, y, label)
    x, y = MONTH_GRID['たまごのかいふく']
    c.hand(x - 22, y - 6)
    missing = c.frame()
    mem = month_memory(egg='pending')
    actions, state = decide(missing, {'policy': mem}, run_identity=dict(IDENTITY))
    assert actions == []
    assert state['policy']['shop']['egg'] == 'pending'
    assert 'egg_recover_menu_wait' in decisions(state)

    actions, state = decide(month_canvas(9999, on='たまごのかいふく', month=7), state,
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert (_flow(state['policy']).get('month_sub') or {}).get('kind') == 'egg'
    assert state['policy']['shop']['egg'] == 'opened'


def test_a_pending_recruit_with_surplus_still_plans_the_merchant():
    frame = month_canvas(9999, on='しょうにん', month=7)
    mem = month_memory(egg='done', recruit=True)
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    assert 'month_merchant_skipped' not in decisions(state)
    assert 'bargain_deferred' not in state['policy']['shop']
    # Recruitment is a necessity, so the merchant plan does not exist yet.
    assert 'bargain_planned' not in state['policy']['shop']
    assert not state['policy']['shop']['items']

    _flow(state['policy']).pop('month_sub', None)
    shop = state['policy']['shop']
    shop.update(recruit='done', recruit_priority=False, recruit_reserve=0)
    actions, state = decide(frame, state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['items']
    assert not shop.get('bargain_deferred')
    assert 'month_merchant_skipped' not in decisions(state)
    assert actions == [policy.pad('a')]


def test_a_fully_stocked_month_still_closes_the_merchant_once():
    # Every target is at the per-kind cap: after the egg is settled there is
    # genuinely nothing to buy. The old single month_merchant_skipped close
    # must still happen, and the month must reach month_done (not loop).
    frame = month_canvas(9999, on='しょうにん', month=7)
    mem = month_memory(egg='pending', stock_count=bargains.HOLD_CAP)
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    assert 'month_merchant_skipped' not in decisions(state)

    _flow(state['policy']).pop('month_sub', None)
    finish_egg(state['policy']['shop'])
    actions, state = decide(frame, state, run_identity=dict(IDENTITY))
    names = decisions(state)
    assert names.count('month_merchant_skipped') == 1
    assert state['policy']['shop']['merchant_done'] is True
    assert names.count('month_done') == 1
    assert state['policy']['shop']['closed'] is True
    # しょうにん -> も〜おしまい!: navigation, never an endless empty hold.
    assert actions


def shop_listing(gold=9999):
    c = Canvas()
    c.text(48, 15, f'1ねん 5のつき {gold}G')
    for y, name, price in ((175, 'ノリウツール', 18), (191, 'イッテツーン', 1),
                           (143, 'クースカン', 24)):
        c.text(120, y, name); c.text(216, y, f'{price}G')
    c.hand(98, 169)
    return c.frame()


def random_shop_listing(gold=1036, month=7):
    """The ch9 merchant's non-priority rows from docich#6798."""
    c = Canvas()
    c.text(48, 15, f'1ねん {month}のつき {gold}G')
    for y, name, price in ((143, 'ダンスライン', 5), (175, 'カルゲンジー', 8),
                           (191, 'ダイチスイム', 2)):
        c.text(120, y, name); c.text(216, y, f'{price}G')
    c.hand(98, 169)
    return c.frame()


def test_a_deferred_listing_pass_is_replanned_after_the_necessity_settles():
    """docich#6798: a rich month must return to the merchant after egg recovery.

    Production 9-5 planned the rich merchant pass, entered the shop while egg
    recovery still owned the menu, and dropped every provisional row as
    not-listed.  The game then reported egg recovery unnecessary, but the
    listing pass stayed deferred behind ``bargain_planned`` and the month closed
    with 1019G and no purchase.  A deferred transient plan is not final: once
    the necessity settles, the month menu must re-evaluate it and reopen the
    merchant.
    """
    frame = month_canvas(1036, on='しょうにん', month=7)
    mem = month_memory(egg='done', gold=1036)
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert actions == [policy.pad('a')]
    assert shop['items'] and shop['bargain_planned'] is True

    # The actual listing is observed while egg recovery is pending.  None of
    # the provisional priority rows is sold here, so the first visit exits
    # empty; the deferred listing pass must remain re-plannable.
    shop.update(egg='pending', egg_priority=True, reserve=50)
    actions, state = decide(random_shop_listing(), state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert actions == [policy.pad('b')]
    assert shop['items'] == []
    assert shop['bargain_deferred'] == 'necessities_pending'
    assert shop['bargain_planned'] is True

    finish_egg(shop)
    actions, state = decide(frame, state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['items'], 'the settled month must replan the deferred merchant pass'
    assert not shop.get('bargain_deferred')
    assert actions == [policy.pad('a')]
    assert state['policy'].get('month_merchant_confirm') is True

    # Re-entering the same observed listing replaces the provisional priority
    # rows with the rows the rich merchant actually sells, so the month can buy
    # instead of closing with cash in hand.
    actions, state = decide(random_shop_listing(), state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['items'] == [['ダンスライン', 8], ['カルゲンジー', 8], ['ダイチスイム', 8]]
    assert shop['want'] == ['ダンスライン', 8, 5]
    assert not shop.get('bargain_deferred')


def merchant_confirm(gold=9999, qty=99, price=18):
    """The measured merchant quote: NこでNGになりまんな! + よろしいでっか?"""
    c = Canvas()
    c.text(48, 15, f'1ねん 5のつき {gold}G')
    # The quote wording sits one line above the buttons (the measured live
    # frame shares y=183, but a single synthetic line corrupts the うむッ!
    # cell; classify_text and the quote regex read the whole screen).
    c.text(24, 167, f'{qty}こで{qty * price}Gになりまんな!')
    c.text(24, 183, 'よろしいでっか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    return c.frame()


def buy_memory(gold=9999, qty=99, price=18):
    mem = memory(complete=True)
    # Same run as the observation: a different survey identity makes decide()
    # forget the ledger before the buy (and the test would count nothing).
    mem['_run_identity'] = dict(IDENTITY)
    mem['survey_run_identity'] = dict(IDENTITY)
    mem['month'] = '1-5'
    mem['shop'].update(key='1-5', items=[['ノリウツール', qty]],
                       want=['ノリウツール', qty, price],
                       rich_merchant=True, merchant_done=False,
                       bargain_cards=[], bargain_planned=True,
                       bargain_listing_planned=True)
    mem['card_stock'] = {name: bargains.HOLD_CAP for name in bargains.KNOWN_PRICES}
    mem['card_stock']['ノリウツール'] = 0
    return mem


def assert_buy_recorded(state, qty=99):
    names = decisions(state)
    assert 'quantity_confirm_accept' not in names
    assert 'buy' in names
    buy = next(row for row in state['_records'] if row['decision'] == 'buy')
    assert buy['card'] == 'ノリウツール' and buy['qty'] == qty and buy['price'] == 18
    shop = state['policy']['shop']
    assert shop['want'] is None
    assert shop['items'] == []
    assert shop['bought'] == [['ノリウツール', qty, 18]]
    assert shop['last_buy']['row'] == ['ノリウツール', qty, 18]
    assert state['policy']['card_stock']['ノリウツール'] == qty


def test_the_merchant_quote_is_recorded_by_the_shop_flow():
    actions, state = decide(merchant_confirm(), {'policy': buy_memory()},
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert_buy_recorded(state)


@pytest.mark.parametrize('unreadable', ['selected', 'hand'])
def test_an_unreadable_quote_still_records_the_buy(monkeypatch, unreadable):
    real_parse = parse

    def unread(frame, phase=None):
        screen = real_parse(frame, phase=phase)
        if unreadable == 'selected':
            screen.selected = None
        else:
            screen.hand = None
        return screen

    # _decide_impl imports parse at call time; patching the module attribute
    # makes every parse in this observation return the unreadable reading.
    monkeypatch.setattr('docich.hanjuku.os_layer.screen.parse', unread)
    actions, state = decide(merchant_confirm(), {'policy': buy_memory()},
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert_buy_recorded(state)


def test_the_next_list_does_not_ask_for_the_same_card_again():
    actions, state = decide(merchant_confirm(), {'policy': buy_memory()},
                            run_identity=dict(IDENTITY))
    assert_buy_recorded(state)

    # The metre is now 99: a listing that still shows the card must not plan
    # or ask for it again (that re-ask is what produced buy_skip
    # holding_limit after a purchase the old path failed to record).
    actions, state = decide(shop_listing(9999), state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop.get('want') is None
    assert shop['items'] == []
    assert 'buy' not in decisions(state)
    assert 'buy_skip' not in decisions(state)
    assert actions == [policy.pad('b')]


def test_the_generic_accept_still_fires_when_no_flow_owns_the_quote():
    # g1190 2026-11-18 63-5 was the priest's 「1こで50Gになりまんな!」 quote;
    # since #5046 a tracked egg sub owns it, and this fix only excludes the
    # merchant (mem['shop']['want']). With neither owner the generic fallback
    # must still press A, or an untracked quote would hold forever.
    mem = {'chapter': 1, 'month': '1-5', '_run_identity': dict(IDENTITY),
           'survey_run_identity': dict(IDENTITY),
           'shop': {'key': '1-5', 'want': None}}
    frame = Canvas()
    frame.text(48, 15, '1ねん 5のつき 300G')
    frame.text(24, 167, '1こで50Gになりまんな!')
    frame.text(24, 183, 'よろしいでっか?')
    frame.text(184, 183, 'うむッ!')
    frame.text(184, 199, 'いかんッ!')
    frame.hand(162, 177)
    actions, state = decide(frame.frame(), {'policy': mem},
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert 'quantity_confirm_accept' in decisions(state)


def test_a_stale_want_does_not_block_the_generic_accept_on_shop_quantity():
    # merchant_done=True with a want left by an older observation (the state
    # the exit confirmation used to leave behind). The visit is over, so this
    # quote is not the merchant's: A and its record must still happen.
    mem = buy_memory()
    mem['shop']['merchant_done'] = True
    actions, state = decide(merchant_confirm(qty=1, price=50),
                            {'policy': mem}, run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert 'quantity_confirm_accept' in decisions(state)


def test_a_stale_want_does_not_block_the_generic_accept_on_month_menu(monkeypatch):
    # classify_text sends any legible quote to shop_quantity, so force the
    # month_menu kind the generic rule also lists; month_flow never handles a
    # purchase confirmation, and the generic A must stay the owner.
    real_parse = parse

    def as_month_menu(frame, phase=None):
        screen = real_parse(frame, phase=phase)
        screen.kind = 'month_menu'
        return screen

    monkeypatch.setattr('docich.hanjuku.os_layer.screen.parse', as_month_menu)
    mem = buy_memory()
    mem['shop']['merchant_done'] = True
    actions, state = decide(merchant_confirm(qty=1, price=50),
                            {'policy': mem}, run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert 'quantity_confirm_accept' in decisions(state)


def test_a_replanned_empty_list_clears_the_stale_want():
    # The list was entered with a want from the previous observation, then no
    # row can be asked for (the ledger says the kind is at its cap). The final
    # B abandons that selection and must not leave the want behind.
    mem = buy_memory()
    shop = mem['shop']
    shop['items'] = [['ノリウツール', 5]]
    shop['want'] = ['ノリウツール', 5, 18]
    mem['card_stock']['ノリウツール'] = bargains.HOLD_CAP
    actions, state = decide(shop_listing(9999), {'policy': mem},
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('b')]
    assert state['policy']['shop']['want'] is None

    # The same observation after the B: another owner's quote (the 63-5
    # wording) must now reach the generic A, not the merchant's flow.
    actions, state = decide(merchant_confirm(qty=1, price=50), state,
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert 'quantity_confirm_accept' in decisions(state)


def test_the_shop_exit_confirmation_clears_the_stale_want():
    c = Canvas()
    c.text(48, 15, '1ねん 5のつき 9999G')
    c.text(24, 135, 'みせじまい して よろしいでっか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    mem = buy_memory()
    mem['shop']['want'] = ['ノリウツール', 5, 18]
    actions, state = decide(c.frame(), {'policy': mem},
                            run_identity=dict(IDENTITY))
    assert state['policy']['shop']['want'] is None
    assert state['policy']['shop']['merchant_done'] is True


def prompt_confirm(gold=9999, qty=99, price=18):
    """The same quote with the underlying 「おいくつ」 prompt still legible."""
    c = Canvas()
    c.text(48, 15, f'1ねん 5のつき {gold}G')
    c.text(24, 151, 'おいくつ おかいになりますか?')
    c.text(24, 167, f'{qty}こで{qty * price}Gになりまんな!')
    c.text(24, 183, 'よろしいでっか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    return c.frame()


def test_a_quote_classified_as_the_quantity_prompt_is_recorded_by_the_shop_flow():
    frame = prompt_confirm()
    assert parse(frame).kind == 'shop_quantity_prompt'
    actions, state = decide(frame, {'policy': buy_memory()},
                            run_identity=dict(IDENTITY))
    assert actions == [policy.pad('a')]
    assert_buy_recorded(state)


def test_month_sub_completion_replans_before_closing_the_merchant():
    frame = month_canvas(9999, on='しょうにん', month=7)
    mem = month_memory(egg='done')
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 10049, 'presses': 0,
                        'key': '1-7', 'left_menu': True}
    mem['shop']['recruit'] = 'opened'
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert 'month_sub' not in _flow(state['policy'])
    assert shop['items'], 'the same frame must run plan_bargains after the sub closes'
    assert shop['merchant_done'] is False
    assert 'month_merchant_skipped' not in decisions(state)
    assert actions == [policy.pad('a')]


@pytest.mark.parametrize('terminal', ['paid', 'unverified', 'unconfirmed', 'attempt_limit'])
def test_settled_soldier_receipt_allows_the_merchant_plan(terminal):
    frame = month_canvas(9999, on='しょうにん', month=7)
    mem = month_memory(egg='done')
    mem['shop']['soldier_receipt'] = {
        'status': terminal, 'key': '1-7', 'qty': 5, 'gold_before': 9999}
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['items']
    assert shop['merchant_done'] is False
    assert not shop.get('bargain_deferred')
    assert 'month_merchant_skipped' not in decisions(state)


def test_pending_soldier_receipt_defers_without_closing_the_merchant():
    frame = month_canvas(9999, on='しょうにん', month=7)
    mem = month_memory(egg='done')
    mem['shop']['soldier_receipt'] = {
        'status': 'pending', 'key': '1-7', 'qty': 5, 'gold_before': 9999}
    actions, state = decide(frame, {'policy': mem}, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['merchant_done'] is False
    # A pending receipt is before the merchant phase entirely; no provisional
    # merchant plan or close decision is made from the pre-payment balance.
    assert 'bargain_planned' not in shop
    assert 'bargain_deferred' not in shop
    assert 'month_merchant_skipped' not in decisions(state)
    assert actions == []

    shop['soldier_receipt']['status'] = 'paid'
    actions, state = decide(frame, state, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert shop['items']
    assert shop['merchant_done'] is False
    assert not shop.get('bargain_deferred')
    assert 'month_merchant_skipped' not in decisions(state)
