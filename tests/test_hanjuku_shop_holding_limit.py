"""Synthetic merchant screen: the shopkeeper refuses a card the hand cannot hold.

No live purchase is claimed. The refusal message sits over the still-visible
price list, so it classifies as shop_list while the hand cursor is hidden.

Owner 2026-11-22: a refusal is proof that the kind's field ledger was too low,
so the kind becomes unknown and this visit stops asking for it. The v1329
bisection (learn a holding floor, halve the ask, retry) is gone; the retired
``card_held_floor`` / ``card_bought_since_read`` ledgers are never written.
"""
import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku.strategy import bargains as b
from test_hanjuku_merchant_reserve import memory
from test_hanjuku_chart_bot import Canvas
from docich.hanjuku_screen import parse

MESSAGE = 'う〜んそれいじょうもてないようですな!'


@pytest.fixture
def ready(monkeypatch):
    mem = memory(complete=True)
    mem['egg_uses'] = {}
    mem['egg_zero_owners'] = []
    mem['shop'].update(items=[], want=None, soldiers=50, soldiers_done=False,
                       reserve=0, recruit_reserve=0)
    return mem


def refused_list(gold=300, rows=(('ノリウツール', 18), ('ミックミー', 40), ('クースカン', 25)),
                 message=MESSAGE):
    c = Canvas(); c.text(48, 15, f'1ねん 5のつき {gold}G')
    for i, (name, price) in enumerate(rows):
        c.text(120, 111 + i * 16, name); c.text(216, 111 + i * 16, f'{price}G')
    c.text(16, 191, message)          # message window hides the hand cursor
    screen = parse(c.frame())
    return screen


def _refused_after(ready, name, qty, stock=None, gold_before=300, rest=()):
    """A refused buy whose quote was confirmed (`bought`) but never paid for."""
    shop = ready['shop']
    if stock is not None:
        ready['card_stock'] = stock
    shop.update(items=[[name, qty], *[list(r) for r in rest]], want=None,
                bought=[[name, qty, 18]],
                bargain_listing_planned=True, bargain_planned=True,
                last_buy={'row': [name, qty, 18], 'gold': gold_before})
    screen = refused_list(gold=gold_before)   # gold unchanged: nothing was paid
    screen.kind = 'shop_list'
    return p.shop_step(screen, ready), screen


def test_refusal_message_is_read_over_the_price_list(ready):
    screen = refused_list()
    assert 'もてない' in screen.text
    assert screen.hand is None


def test_refusal_closes_the_message_instead_of_holding(ready):
    shop = ready['shop']
    shop.update(items=[['ノリウツール', 3], ['ミックミー', 2]], want=None,
                bargain_listing_planned=True, bargain_planned=True)
    screen = refused_list()
    screen.kind = 'shop_list'
    actions = p.shop_step(screen, ready)
    assert actions == [p.pad('a')]
    # No further card is attempted this visit, and the refusal is on record.
    assert shop['items'] == []
    assert shop['want'] is None
    assert shop['hold_limit'] == 1
    assert any(r.get('deviation_reason') == 'holding_limit'
               for r in ready.get('_records', []))


def test_refused_purchase_is_not_counted_as_bought(ready):
    shop = ready['shop']
    shop.update(items=[['ミックミー', 2]], want=None, bought=[['ノリウツール', 3, 18]],
                bargain_listing_planned=True, bargain_planned=True,
                last_buy={'row': ['ノリウツール', 3, 18], 'gold': 300})
    screen = refused_list(gold=300)           # gold unchanged: nothing was paid
    screen.kind = 'shop_list'
    p.shop_step(screen, ready)
    assert shop['bought'] == []


def test_earlier_real_purchase_keeps_counting(ready):
    shop = ready['shop']
    shop.update(items=[['ミックミー', 2]], want=None, bought=[['ノリウツール', 3, 18]],
                bargain_listing_planned=True, bargain_planned=True,
                last_buy={'row': ['ノリウツール', 3, 18], 'gold': 354})
    screen = refused_list(gold=300)           # 54G left the hand: it was bought
    screen.kind = 'shop_list'
    p.shop_step(screen, ready)
    assert shop['bought'] == [['ノリウツール', 3, 18]]


def test_text_kind_message_is_also_closed(ready):
    ready['shop'].update(items=[['ミックミー', 2]], want=None,
                         bargain_listing_planned=True, bargain_planned=True)
    c = Canvas(); c.text(48, 15, '1ねん 5のつき 300G'); c.text(16, 191, MESSAGE)
    screen = parse(c.frame()); screen.kind = 'text'
    assert p.shop_step(screen, ready) == [p.pad('a')]
    assert ready['shop']['items'] == []


def test_message_press_is_bounded(ready):
    shop = ready['shop']
    shop.update(items=[['ミックミー', 2]], want=None,
                bargain_listing_planned=True, bargain_planned=True)
    screen = refused_list()
    screen.kind = 'shop_list'
    outs = [p.shop_step(screen, ready) for _ in range(12)]
    assert outs[0] == [p.pad('a')]
    assert outs.count([p.pad('a')]) <= 8
    assert outs[-1] == [p.pad('b')]   # give up on the message and leave the shop


def test_refusal_marks_the_kind_full_and_drops_it_for_this_visit(ready):
    actions, _ = _refused_after(ready, 'ノリウツール', 39, stock={'ノリウツール': 60},
                                rest=[['ミックミー', 2]])
    assert actions == [p.pad('a')]     # the message is closed; no second quote
    shop = ready['shop']
    assert shop['bought'] == []                      # refused copies were not paid
    # Owner 2026-11-29: the refusal proves 60 + 39 > 99, so the kind is full
    # until a field-list read says otherwise. It is not asked again this visit
    # (an unknown would let the next small-lot pass repeat the refusal).
    assert ready['card_stock']['ノリウツール'] == b.HOLD_CAP
    assert b.hold_room(ready, 'ノリウツール') == 0
    assert shop['items'] == [['ミックミー', 2]]       # another kind is unaffected
    # The retired refusal/bisection state is not written any more.
    assert 'card_held_floor' not in ready
    assert 'card_bought_since_read' not in ready
    assert 'hold_limit_retry' not in shop
    record = next(r for r in reversed(ready['_records'])
                  if r.get('deviation_reason') == 'holding_limit')
    assert record['observed_metric']['ledger_after'] == b.HOLD_CAP


def test_a_second_refusal_in_the_same_visit_is_handled_again(ready):
    ready['card_stock'] = {'ノリウツール': 60, 'ミックミー': 5}
    _refused_after(ready, 'ノリウツール', 39, rest=[['ミックミー', 2]])
    shop = ready['shop']
    clean = parse(Canvas().frame()); clean.kind = 'shop_list'
    p.shop_step(clean, ready)          # close this refusal episode
    assert shop['hold_limit_open'] is False
    shop.update(bought=[['ミックミー', 2, 40]],
                last_buy={'row': ['ミックミー', 2, 40], 'gold': 300})
    screen = refused_list(); screen.kind = 'shop_list'
    assert p.shop_step(screen, ready) == [p.pad('a')]
    assert ready['card_stock']['ミックミー'] == b.HOLD_CAP
    assert shop['items'] == []


def test_full_kind_refusal_drops_only_that_card(ready):
    _refused_after(ready, 'ノリウツール', 1, stock={'ノリウツール': 99},
                   rest=[['ミックミー', 3]])
    record = next(r for r in reversed(ready['_records'])
                  if r.get('deviation_reason') == 'holding_limit')
    assert record['observed_metric']['held_before'] == 99
    assert ready['shop']['items'] == [['ミックミー', 3]]   # another kind is unaffected


def test_refusal_records_the_queue_and_the_pre_refusal_ledger(ready):
    """Evidence includes the complete queue and the pre-refusal count."""
    ready['card_stock'] = {'ノリウツール': 3, 'ミックミー': 8}
    rest = [['ミックミー', 2], ['クースカン', 3]]
    actions, _ = _refused_after(ready, 'ノリウツール', 60, rest=rest)
    assert actions == [p.pad('a')]
    record = next(r for r in reversed(ready['_records'])
                  if r.get('deviation_reason') == 'holding_limit')
    metric = record['observed_metric']
    assert metric['held_before'] == 3
    assert metric['ledger_after'] == b.HOLD_CAP
    assert metric['card_stock'] == {'ノリウツール': b.HOLD_CAP, 'ミックミー': 8}
    assert metric['card_stock_total'] == b.HOLD_CAP + 8
    assert metric['items'] == [['ミックミー', 2], ['クースカン', 3]]
    for retired in ('retry', 'held_floor', 'held_estimate', 'card_bought_since_read'):
        assert retired not in metric
    assert metric['shop_state']['hold_limit'] == 1
    assert metric['shop_state']['hold_limit_open'] is True
    assert metric['shop_state']['want'] is None
    assert metric['shop_state']['last_buy'] == {'row': ['ノリウツール', 60, 18], 'gold': 300}
    assert metric['shop_state']['gold'] == 300
    # Snapshots must not change when the live queue changes.
    ready['shop']['items'][0][1] = 1
    assert metric['items'][0][1] == 2


def test_refusal_shop_snapshot_detaches_nested_purchase_row(ready):
    shop = ready['shop']
    original_row = ['ノリウツール', 60, 18]
    shop.update(items=[['ミックミー', 2]], want=['ノリウツール', 60, 18],
                bought=[list(original_row)],
                last_buy={'row': original_row, 'gold': 300})
    screen = refused_list(gold=300)
    screen.kind = 'shop_list'
    assert p.shop_step(screen, ready) == [p.pad('a')]
    metric = next(r['observed_metric'] for r in reversed(ready['_records'])
                  if r.get('deviation_reason') == 'holding_limit')
    assert metric['shop_state']['want'] == ['ノリウツール', 60, 18]
    assert metric['shop_state']['last_buy'] == {'row': ['ノリウツール', 60, 18], 'gold': 300}
    original_row[1] = 1
    assert metric['shop_state']['last_buy']['row'][1] == 60
    assert metric['shop_state']['want'][1] == 60


def test_a_known_kind_purchase_moves_the_ledger_to_the_cap(ready):
    from test_hanjuku_merchant_reserve import quote
    ready['card_stock'] = {'ノリウツール': 90}
    ready['shop'].update(egg='done', items=[['ノリウツール', 9]],
                         want=['ノリウツール', 9, 18])
    assert p.quantity_step(quote(999, count=9, cost=162), ready) == [p.pad('a')]
    assert ready['card_stock']['ノリウツール'] == 99
    assert 'card_bought_since_read' not in ready


def test_a_purchase_of_an_unknown_kind_is_not_credited_to_the_ledger(ready):
    ready['card_stock'] = {}
    b.note_card_bought(ready, 'ノリウツール', 3)
    assert b.held(ready, 'ノリウツール') is None
    assert b.hold_room(ready, 'ノリウツール') is None


def test_a_known_kind_purchase_never_goes_past_99(ready):
    ready['card_stock'] = {'ノリウツール': 95}
    b.note_card_bought(ready, 'ノリウツール', 12)
    assert ready['card_stock']['ノリウツール'] == 99


def test_an_unknown_small_lot_refusal_is_not_retried_or_halved(ready):
    """An unknown kind's 1-3 copy ask can be refused once, never bisected."""
    from copy import deepcopy
    mem = deepcopy(ready)
    shop = mem['shop']
    qty = b.unknown_stock_ask('ミックミー')
    mem['card_stock'] = {}                       # the kind was never observed
    shop.update(items=[['ミックミー', qty]], want=None,
                bought=[['ミックミー', qty, 40]],
                last_buy={'row': ['ミックミー', qty, 40], 'gold': 300},
                bargain_cards=['ミックミー'],
                bargain_listing_planned=True, bargain_planned=True)
    screen = refused_list(gold=300)              # gold unchanged: nothing paid
    screen.kind = 'shop_list'
    assert p.shop_step(screen, mem) == [p.pad('a')]
    assert shop['bought'] == []
    assert shop['items'] == []
    assert mem['card_stock']['ミックミー'] == b.HOLD_CAP
    assert b.hold_room(mem, 'ミックミー') == 0
    assert 'hold_limit_retry' not in shop
    # The same visit cannot re-write a smaller ask: the kind is known full.
    assert b.merchant_card_spendable(mem, shop, {'year': 1, 'month': 5, 'gold': 300},
                                     'ミックミー', 40) == 0


def _paid_then_wanted(mem):
    """ファバード was bought and paid; エンジェリン is the pending, unconfirmed ask."""
    mem['card_stock'] = {'ファバード': 40, 'エンジェリン': 90}
    shop = mem['shop']
    shop.update(items=[['エンジェリン', 20], ['ビッグウェイブ', 3]],
                want=['エンジェリン', 20, 30], bought=[['ファバード', 10, 18]],
                bargain_listing_planned=True, bargain_planned=True,
                last_buy={'row': ['ファバード', 10, 18], 'gold': 7777})
    return shop


def _holding_limit_record(mem):
    return next(r for r in reversed(mem['_records'])
                if r.get('deviation_reason') == 'holding_limit')


def test_refusal_after_a_paid_buy_belongs_to_the_wanted_card(ready):
    shop = _paid_then_wanted(ready)
    screen = refused_list(gold=7777 - 10 * 18)   # ファバード was paid for
    screen.kind = 'shop_list'
    assert p.shop_step(screen, ready) == [p.pad('a')]
    assert ready['card_stock']['エンジェリン'] == b.HOLD_CAP
    assert ready['card_stock']['ファバード'] == 40
    assert shop['items'] == [['ビッグウェイブ', 3]]
    assert shop['bought'] == [['ファバード', 10, 18]]
    assert _flow(ready)['card_census_due']['reason'] == 'holding_limit_refusal'
    record = _holding_limit_record(ready)
    assert record['decision'] == 'buy_skip'
    assert record['card'] == 'エンジェリン'
    assert record['observed_metric']['attribution'] == 'want'


def test_refusal_with_unreadable_gold_is_not_attributed(ready):
    shop = _paid_then_wanted(ready)
    screen = refused_list()
    screen.header = {k: v for k, v in (screen.header or {}).items() if k != 'gold'}
    screen.kind = 'shop_list'
    assert p.shop_step(screen, ready) == [p.pad('a')]
    assert shop['items'] == []
    assert ready['card_stock'] == {'ファバード': 40, 'エンジェリン': 90}
    assert shop['bought'] == [['ファバード', 10, 18]]
    assert _holding_limit_record(ready)['observed_metric']['attribution'] is None


def test_refused_last_buy_wins_over_a_leftover_want(ready):
    shop = _paid_then_wanted(ready)
    screen = refused_list(gold=7777)             # gold unchanged: nothing was paid
    screen.kind = 'shop_list'
    assert p.shop_step(screen, ready) == [p.pad('a')]
    assert ready['card_stock']['ファバード'] == b.HOLD_CAP
    assert ready['card_stock']['エンジェリン'] == 90
    assert shop['bought'] == []
    assert shop['items'] == [['エンジェリン', 20], ['ビッグウェイブ', 3]]
    assert _holding_limit_record(ready)['observed_metric']['attribution'] == 'last_buy'
