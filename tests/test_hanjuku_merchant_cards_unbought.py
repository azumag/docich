"""Owner 2026-11-30: ample cash + unproven-full card lineup files an issue."""
from docich import hanjuku_policy as p
from docich.hanjuku.flows import month as month_flow
from docich.hanjuku.strategy import bargains as b
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import Canvas
from test_hanjuku_merchant_reserve import memory


def shop(gold=1200, **extra):
    row = {'key': '1-5', 'items': [], 'want': None, 'bought': [],
           'gold_start': gold, 'merchant_spendable_start': gold,
           'merchant_done': True, 'soldiers': 0, 'soldiers_done': True}
    row.update(extra)
    return row


def mem(shop_row, stock=None):
    return {'chapter': 1, 'month': '1-5', 'card_stock': dict(stock or {}),
            'shop': shop_row, 'egg_uses': {}, 'egg_zero_owners': []}


def records(memory, kind='merchant_cards_unbought'):
    return [row for row in memory.get('_records', ()) if row['decision'] == kind]


def listing(gold=1200, rows=(('ノリウツール', 18),)):
    c = Canvas(); c.text(48, 15, f'1ねん 5のつき {gold}G')
    for i, (name, price) in enumerate(rows):
        c.text(120, 175 + i * 16, name); c.text(216, 175 + i * 16, f'{price}G')
    c.hand(98, 169)
    screen = parse(c.frame()); screen.kind = 'shop_list'
    return screen


def test_unknown_lineup_does_not_block_the_no_purchase_alarm():
    row = shop()
    memory = mem(row, stock={'ノリウツール': 0})
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    hit = records(memory)[0]
    assert hit['observed_metric']['lineup_state'] == 'unknown'
    assert hit['observed_metric']['gold'] == 1200


def test_unknown_card_stock_counts_as_not_full_not_as_a_blocker():
    row = shop(listed={'ノリウツール': 18})
    memory = mem(row, stock={})
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    hit = records(memory)[0]
    metric = hit['observed_metric']
    assert metric['lineup_state'] == 'not_full'
    assert metric['open_rows'][0]['held'] is None


def test_a_proven_full_lineup_suppresses_the_alarm():
    row = shop(listed={'ノリウツール': 18, 'クースカン': 24})
    memory = mem(row, stock={'ノリウツール': b.HOLD_CAP, 'クースカン': b.HOLD_CAP})
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    assert records(memory) == []


def test_low_cash_zero_spendable_and_unaffordable_rows_suppress_the_alarm():
    for row, stock in (
            (shop(gold=999), {}),
            (shop(merchant_spendable_start=0), {}),
            (shop(merchant_spendable_start=10, listed={'ノリウツール': 18}), {'ノリウツール': 0})):
        memory = mem(row, stock=stock)
        month_flow._note_merchant_cards_unbought(memory, row, {'gold': row['gold_start']})
        assert records(memory) == []


def test_any_confirmed_card_purchase_suppresses_the_alarm():
    row = shop(bought=[['ノリウツール', 1, 18]])
    memory = mem(row)
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    assert records(memory) == []


def test_the_merchant_listing_is_retained_for_the_month_end_check():
    memory = mem(shop())
    memory['shop'].update(merchant_done=False, bargain_listing_planned=True,
                          card_stock=None)
    memory['card_stock'] = {name: b.HOLD_CAP for name in b.BARGAIN_TARGETS}
    assert p.shop_step(listing(rows=(('ノリウツール', 18), ('クースカン', 24))), memory)
    assert memory['shop']['listed'] == {'ノリウツール': 18, 'クースカン': 24}


def test_the_month_plan_captures_the_initial_merchant_budget():
    memory = {'chapter': 1, 'month': '99-5', 'tick': 1, 'egg_uses': {},
              'card_stock': {name: 0 for name in b.BARGAIN_TARGETS},
              'soldiers_seen': 100, 'soldiers_seen_key': '99-5'}
    row = p._plan(memory, {'year': 99, 'month': 5, 'gold': 1200})
    assert row['merchant_spendable_start'] == 1170  # unknown payroll keeps the 30G floor


def test_a_refusal_inferred_cap_is_not_proof_of_a_full_lineup():
    row = shop(listed={'ノリウツール': 18})
    memory = mem(row, stock={'ノリウツール': b.HOLD_CAP})
    memory['card_stock_inferred_full'] = {'ノリウツール': True}
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    hit = records(memory)[0]
    assert hit['observed_metric']['lineup_state'] == 'not_full'
    assert hit['observed_metric']['open_rows'][0]['inferred_full'] is True


def test_a_complete_inventory_read_clears_the_refusal_inferred_cap():
    from docich.hanjuku.strategy.kit import observe_full_card_inventory
    memory = {'card_stock': {'ノリウツール': b.HOLD_CAP},
              'card_stock_inferred_full': {'ノリウツール': True}}
    observe_full_card_inventory(memory, [])
    assert memory['card_stock_inferred_full'] == {}
    assert memory['card_stock']['ノリウツール'] == 0


def test_future_chart_reserve_is_not_counted_as_merchant_cash(monkeypatch):
    from docich.hanjuku.strategy import economy
    monkeypatch.setattr(economy, '_charted_purchase_reserve', lambda mem, header: 900)
    memory = {'chapter': 1, 'month': '99-5', 'tick': 1, 'egg_uses': {},
              'card_stock': {name: 0 for name in b.BARGAIN_TARGETS},
              'soldiers_seen': 100, 'soldiers_seen_key': '99-5'}
    row = p._plan(memory, {'year': 99, 'month': 5, 'gold': 1200})
    assert row['merchant_spendable_start'] == 270  # 1170 after payroll floor, less 900 reserved


def test_a_merchant_local_close_still_leaves_the_month_end_record_pending():
    row = shop(closed=True, merchant_closed=True)
    assert month_flow._month_close_pending(row) is True
    row['month_done_recorded'] = True
    assert month_flow._month_close_pending(row) is False
    assert month_flow._month_close_pending(shop(closed=True)) is False


def test_current_chart_cards_use_the_payment_time_raw_balance(monkeypatch):
    from docich.hanjuku.strategy import economy
    monkeypatch.setattr(economy, '_charted_purchase_reserve', lambda mem, header: 900)
    spec = {'chart_gold': 100, 'cards': [('ノリウツール', 1)],
            'priority': [('ノリウツール', 1)], 'soldiers': 0, 'note': 'test'}
    monkeypatch.setattr(economy.chart, 'purchase_for', lambda chapter, year, month: spec)
    memory = {'chapter': 1, 'month': '99-5', 'tick': 1, 'egg_uses': {},
              'card_stock': {name: 0 for name in b.BARGAIN_TARGETS},
              'soldiers_seen': 100, 'soldiers_seen_key': '99-5'}
    row = p._plan(memory, {'year': 99, 'month': 5, 'gold': 1200})
    assert row['variant'] == 'chart'
    assert row['merchant_spendable_start'] == 270
    assert row['merchant_chart_spendable_start'] == 1170
    row['listed'] = {'ノリウツール': 400}
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    hit = records(memory)[0]
    assert hit['observed_metric']['spendable_used'] == 1170


def test_finish_pending_is_an_intentional_skip_not_an_unbought_defect():
    row = shop(bargain_skip_reason='finish_pending')
    memory = mem(row, stock={'ノリウツール': 0})
    month_flow._note_merchant_cards_unbought(memory, row, {'gold': 1200})
    assert records(memory) == []
