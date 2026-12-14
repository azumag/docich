"""月次メニューは築城を確定させてから商人の余剰購入へ進む。"""
from docich import hanjuku_policy as p
from docich.hanjuku.flows import month as month_flow
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku.strategy import bargains as b
from docich.hanjuku_bot import decide
from test_hanjuku_chart_bot import month_canvas


def memory(gold=999, stock=None):
    return {'chapter': 9, 'month': '1-7', 'tick': 1, 'egg_uses': {},
            'card_stock': dict(stock if stock is not None else {'ノリウツール': 0}),
            'soldiers_seen': 100, 'soldiers_seen_key': '1-7',
            'orders': {}, 'picked': [],
            'hanjuku_level_seen': {'scope': [9, '1-7']},
            'recruit_month_scan_attempts': {'scope': [9, '1-7'], 'count': 2}}


def settle_chikujou(state, status='done'):
    state['policy']['shop']['chikujou'] = status
    _flow(state['policy']).pop('month_sub', None)


def decisions(state):
    return [row.get('decision') for row in state.get('_records') or ()]


def test_under_1000g_chikujou_is_selected_before_the_merchant():
    actions, state = decide(month_canvas(999, on='しょうにん', month=7),
                            {'policy': memory(999)})
    shop = state['policy']['shop']
    assert shop['chikujou'] == 'check'
    assert shop['chikujou_last_eval']['affordable'] is True
    assert shop['bargain_deferred'] == 'chikujou_pending'
    assert shop['items'] == [] and not state['policy'].get('month_merchant_confirm')
    assert actions and actions[0]['buttons'] == ['down']  # しょうにんからちくじょうへ向かう

    actions, state = decide(month_canvas(999, on='ちくじょう', month=7), state)
    assert actions == [p.pad('a')]
    assert state['policy']['shop']['chikujou'] == 'opened'
    assert _flow(state['policy'])['month_sub']['kind'] == 'chikujou'
    assert not state['policy'].get('month_merchant_confirm')

    # 築城が完了した後の残金だけで、通常商人の購入計画と突入を行う。
    settle_chikujou(state)
    actions, state = decide(month_canvas(700, on='しょうにん', month=7), state)
    shop = state['policy']['shop']
    assert actions == [p.pad('a')]
    assert state['policy'].get('month_merchant_confirm') is True
    assert shop['merchant_gold_start'] == 700
    assert shop['merchant_spendable_start'] == 700
    assert shop['items'] and shop.get('rich_merchant') is not True


def test_under_1000g_empty_post_chikujou_balance_skips_the_merchant():
    actions, state = decide(month_canvas(999, on='しょうにん', month=7),
                            {'policy': memory(999)})
    assert state['policy']['shop']['bargain_deferred'] == 'chikujou_pending'

    # 築城で残金0Gになった月は商人へ入らず、不足確定として月を閉じる。
    settle_chikujou(state)
    actions, state = decide(month_canvas(0, on='しょうにん', month=7), state)
    shop = state['policy']['shop']
    assert shop['items'] == [] and shop['merchant_done'] is True
    assert shop['merchant_gold_start'] == 0
    assert not state['policy'].get('month_merchant_confirm')
    skipped = next(row for row in state['_records']
                   if row['decision'] == 'month_merchant_skipped')
    assert skipped['deviation_reason'] == 'insufficient_funds'
    assert skipped['observed_metric']['merchant_gold_start'] == 0
    assert actions != [p.pad('a')]


def test_rich_merchant_latches_only_from_the_post_chikujou_balance():
    stock = {'ノリウツール': 0, 'ミックミー': 0}
    actions, state = decide(month_canvas(1200, on='しょうにん', month=7),
                            {'policy': memory(1200, stock)})
    shop = state['policy']['shop']
    assert shop['items'] == [] and shop.get('rich_merchant') is not True
    assert shop['bargain_deferred'] == 'chikujou_pending'

    # 築城後も1000G以上残った月はリッチ商人のまま計画する。
    settle_chikujou(state)
    actions, state = decide(month_canvas(1005, on='しょうにん', month=7), state)
    shop = state['policy']['shop']
    assert actions == [p.pad('a')]
    assert shop['rich_merchant'] is True
    assert shop['merchant_gold_start'] == 1005
    assert shop['items']

    # 開始時1000G以上でも、築城後に1000G未満へ落ちた月は通常商人として計画する。
    actions, state = decide(month_canvas(1200, on='しょうにん', month=7),
                            {'policy': memory(1200, stock)})
    settle_chikujou(state)
    actions, state = decide(month_canvas(900, on='しょうにん', month=7), state)
    shop = state['policy']['shop']
    assert actions == [p.pad('a')]
    assert shop.get('rich_merchant') is not True
    assert shop['merchant_gold_start'] == 900
    assert shop['items']


def test_unaffordable_chikujou_does_not_block_the_merchant_forever():
    # 20G は築城の必要予約(30G)を残すと足りないが、商人の最安札には足りる。
    actions, state = decide(month_canvas(20, on='しょうにん', month=7),
                            {'policy': memory(20, {'イッテツーン': 0})})
    shop = state['policy']['shop']
    assert shop['chikujou'] == 'check'  # 資金不足確定でも当月内の再評価用に行は残る
    assert shop['chikujou_last_eval']['affordable'] is False
    assert shop.get('bargain_deferred') != 'chikujou_pending'
    assert actions == [p.pad('a')]
    assert state['policy'].get('month_merchant_confirm') is True
    assert shop['items']


def test_cards_unbought_alarm_uses_the_post_chikujou_balance():
    mem = memory(1200)
    shop = {'key': '1-7', 'items': [], 'want': None, 'bought': [],
            'gold_start': 1200, 'merchant_done': True,
            'soldiers': 0, 'soldiers_done': True, 'chikujou': 'check',
            'reserve': 0, 'hero_repair_reserve': 0}
    mem['shop'] = shop
    month_flow._capture_merchant_spendable(mem, shop, {'year': 1, 'month': 7, 'gold': 1200})
    assert 'merchant_spendable_start' not in shop

    # 築城完了後の残金は900G。開始時の1200Gを根拠にアラームへ進めない。
    shop['chikujou'] = 'done'
    month_flow._capture_merchant_spendable(mem, shop, {'year': 1, 'month': 7, 'gold': 900})
    assert shop['merchant_gold_start'] == 900
    assert shop['merchant_spendable_start'] == 900
    month_flow._note_merchant_cards_unbought(mem, shop, {'year': 1, 'month': 7, 'gold': 900})
    assert not [row for row in mem.get('_records', ())
                if row.get('decision') == 'merchant_cards_unbought']


def test_plan_bargains_defers_and_a_field_event_merchant_is_exempt():
    mem = memory(1200)
    header = {'year': 1, 'month': 7, 'gold': 1200}
    shop = {'key': '1-7', 'items': [], 'merchant_done': False,
            'chikujou': 'check', 'gold_start': 1200,
            'soldiers': 0, 'soldiers_done': True, 'reserve': 0,
            'hero_repair_reserve': 0}
    b.plan_bargains(mem, shop, header)
    assert shop['bargain_deferred'] == 'chikujou_pending'
    assert shop.get('rich_merchant') is not True

    event_shop = dict(shop, event_merchant=True)
    event_shop.pop('bargain_deferred', None)
    b.plan_bargains(mem, event_shop, header)
    assert event_shop.get('bargain_deferred') != 'chikujou_pending'
