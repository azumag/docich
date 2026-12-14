"""#6945: the monthly merchant spends only what ちくじょう leaves."""
import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku.flows import month as month_flow
from docich.hanjuku_bot import decide
from test_hanjuku_chart_bot import month_canvas
from test_hanjuku_merchant_defer_and_buy_record import IDENTITY, decisions, month_memory
from test_hanjuku_multi_chikujou import HOME, OTHER, memory as build_memory, month, upgrade


def menu_memory(gold, *, chikujou='check', staffed=True):
    mem = month_memory(egg='done', gold=gold)
    mem['shop']['chikujou'] = chikujou
    if staffed:
        mem['captured'] = [OTHER]
        mem['garrison'] = {HOME: ['ゼウス'], OTHER: ['ココット']}
    else:
        mem['home_lost'] = True
    return mem


def test_an_affordable_or_unevaluated_build_keeps_the_merchant_out():
    for gold in (500, 1200):
        mem = menu_memory(gold)
        actions, state = decide(month_canvas(gold, on='しょうにん', month=7),
                                {'policy': mem}, run_identity=dict(IDENTITY))
        shop = state['policy']['shop']
        assert actions != [policy.pad('a')]
        assert not state['policy'].get('month_merchant_confirm')
        assert shop['chikujou'] == 'check'
        assert shop['chikujou_last_eval']['gold'] == gold
        assert shop['chikujou_last_eval']['affordable'] is True
        assert 'merchant_gold_start' not in shop
        assert 'bargain_planned' not in shop
        assert 'month_merchant_skipped' not in decisions(state)


def test_an_open_build_or_missing_evaluation_is_not_merchant_ready():
    mem = menu_memory(500)
    shop = mem['shop']
    header = {'year': 1, 'month': 7, 'gold': 500}
    shop['chikujou'] = 'opened'
    assert month_flow._chikujou_allows_merchant(mem, shop, header) is False
    shop['chikujou'] = 'check'
    assert month_flow._chikujou_allows_merchant(mem, shop, header) is False


def test_an_unaffordable_build_unblocks_the_merchant_for_that_exact_balance():
    mem = menu_memory(30)
    actions, state = decide(month_canvas(30, on='しょうにん', month=7),
                            {'policy': mem}, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert actions == [policy.pad('a')]
    assert shop['chikujou_last_eval'] == {'month': '1-7', 'gold': 30,
                                          'reserve': 30, 'affordable': False}
    assert shop['merchant_gold_start'] == 30
    names = decisions(state)
    assert names.index('month_chikujou_skipped') < names.index('bargain_plan')
    assert 'month_merchant_skipped' not in names


def test_a_month_with_no_build_candidate_reaches_the_merchant():
    mem = menu_memory(999, staffed=False)
    actions, state = decide(month_canvas(999, on='しょうにん', month=7),
                            {'policy': mem}, run_identity=dict(IDENTITY))
    shop = state['policy']['shop']
    assert actions == [policy.pad('a')]
    assert shop['chikujou'] == 'skipped'
    assert shop['merchant_gold_start'] == 999
    assert shop['bargain_planned'] is True
    assert shop.get('rich_merchant') is not True


def test_the_merchant_budget_and_rich_latch_use_the_post_build_balance():
    mem = build_memory(merchant_done=False, gold_start=1002)
    upgrade(mem, HOME, 1002, 1)
    upgrade(mem, OTHER, 1001, 1)
    assert mem['shop']['chikujou'] == 'done'
    assert 'merchant_gold_start' not in mem['shop']

    policy.month_step(month(1000), mem)
    assert mem['shop']['merchant_gold_start'] == 1000
    assert mem['shop']['merchant_spendable_start'] == 1000
    assert mem['shop']['rich_merchant'] is True


def test_build_spending_below_1000_prevents_a_stale_rich_merchant_latch():
    mem = build_memory(merchant_done=False, gold_start=1001)
    upgrade(mem, HOME, 1001, 1)
    upgrade(mem, OTHER, 1000, 1)
    assert mem['shop']['chikujou'] == 'done'

    # A stale pre-#6945 latch must not survive the post-build recheck.
    mem['shop']['rich_merchant'] = True
    mem['shop']['rich_random_cards'] = ['ダンスライン']
    policy.month_step(month(999), mem)
    assert mem['shop']['merchant_gold_start'] == 999
    assert mem['shop']['merchant_spendable_start'] == 999
    assert 'rich_merchant' not in mem['shop']
    assert 'rich_random_cards' not in mem['shop']
