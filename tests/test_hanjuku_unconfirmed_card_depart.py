"""docich#6789: 計画札があるのに空の携行確認しか読めない出撃は取消す。

docich#5914 は未確定キットの出撃続行を許したが、切り札在庫があるランで
札なし出撃を再現したため設計を変更する。カード選択が読めた上で在庫ゼロを
確定した場合だけ札なし出撃を許し、計画札を期待する空キットは読み直しと
再計画へ戻す。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_policy as policy
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import kit
from docich.hanjuku.strategy.kit import CARRY_SLOTS, SORTIE_CONFIRM_LIMIT
from test_hanjuku_sortie_evidence import (actor_panel, measured_empty_sortie,
                                          memory)


def _order_memory():
    # 1-C2 is an ordinary (non-boss) order wanting ダイチスイム x2 + ブラッキー.
    return {'chapter': 1, 'active': '1-C2', 'variant': 'chart', 'captured': ['ジョンリギ'],
            'orders': {'1-C2': 'pending'}, 'picked': [], '_records': []}


def _empty_plan_order(step='s1', **extra):
    order = {'step': step, 'general': 'ゼウス', 'source': 'ながはま',
             'target': 'しまばら', 'purpose': 'attack', 'cards': [], 'after': None}
    order.update(extra)
    return order


def _confirm_until_decision(mem, screen=None):
    screen = screen or measured_empty_sortie()
    for _ in range(SORTIE_CONFIRM_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    return policy.deploy_step(screen, mem)


def test_an_unconfirmed_plan_kit_cancels_instead_of_departing():
    mem = _order_memory()
    assert _confirm_until_decision(mem) == [pad('b'), pad('b')]

    assert _plan_region(mem)['orders']['1-C2'] == 'failed'
    decisions = [record['decision'] for record in mem['_records']]
    assert 'sortie_kit_empty_cancel' in decisions
    assert 'sortie_kit_empty_depart' not in decisions
    assert 'unreadable_card_loop_blocked' not in decisions
    assert 'order_failed' in decisions


def test_the_cancel_leaves_no_empty_kit_as_departure_evidence():
    mem = _order_memory()
    _confirm_until_decision(mem)
    assert not any(r['decision'] == 'sortie_confirm' for r in mem['_records'])
    assert '1-C2' not in (_plan_region(mem).get('order_context') or {})


def test_an_unreadable_list_cancellation_rearms_the_card_census_and_blocks():
    """A cancellation reached through the unreadable-list escape means the
    planned kit was never plannable and the ledger may be stale. Book the
    bounded full inventory read and suppress the same source for this window."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = _order_memory()
    mem['card_skip_departure'] = {'1-C2': 1}
    assert _confirm_until_decision(mem) == [pad('b'), pad('b')]
    assert any(r.get('decision') == 'sortie_kit_empty_cancel' for r in mem['_records'])
    assert not any(r.get('decision') == 'sortie_kit_empty_depart' for r in mem['_records'])
    due = _flow(mem).get('card_census_due')
    assert due is not None and due['reason'] == 'unreadable_card_loop'
    assert mem.get('unreadable_card_block')
    assert any(r.get('decision') == 'unreadable_card_loop_blocked' for r in mem['_records'])


def test_a_readable_empty_cancellation_does_not_book_the_census():
    """The census re-arm is specific to the unreadable-list escape: an
    ordinary contradiction is only a cancelled attempt."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = _order_memory()
    assert _confirm_until_decision(mem) == [pad('b'), pad('b')]
    assert any(r.get('decision') == 'sortie_kit_empty_cancel' for r in mem['_records'])
    assert not any(r.get('decision') == 'sortie_kit_empty_depart' for r in mem['_records'])
    assert _flow(mem).get('card_census_due') is None


def test_held_safe_cards_fill_up_to_three_carry_slots():
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'card_stock': {'クースカン': 5, 'ノリウツール': 2, 'エンジェリン': 1,
                          'バグストーム': 1, 'デッドガン': 4, 'ブラッキー': 9}}
    got = kit._deploy_cards(_empty_plan_order(), mem)
    # sorted(stock) order filtered to usable egg_drop == 0 cards, capped at CARRY_SLOTS.
    assert got == ['エンジェリン', 'クースカン', 'ノリウツール']
    assert len(got) == CARRY_SLOTS
    assert 'ブラッキー' not in got            # egg_drop 3: never auto-carried
    assert 'デッドガン' not in got and 'バグストーム' not in got  # ゼウスは卵持ち
    assert any(r.get('decision') == 'cards_autocarried' for r in mem['_records'])


def test_fewer_than_three_safe_cards_are_carried_as_held():
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'card_stock': {'クースカン': 2, 'ノリウツール': 1, 'ブラッキー': 9}}
    assert kit._deploy_cards(_empty_plan_order(), mem) == ['クースカン', 'ノリウツール']


def test_no_held_cards_leaves_the_planned_kit_empty():
    # Only egg-unsafe stock, or no stock at all: the planner cannot construct
    # a fallback kit. Whether that empty kit may depart is decided later from
    # explicit inventory evidence, not by this helper.
    # v2111: 在庫正で自動携行が空を返す時は除外理由つきの診断を1 step 1 回
    # 記録する（docich#7351）。egg-unsafe だけの在庫では記録が出るが、
    # 在庫なしでは空が当然なので記録しない。
    mem = {'chapter': 3, 'tick': 100, '_records': [], 'card_stock': {'ブラッキー': 3}}
    assert kit._deploy_cards(_empty_plan_order(), mem) == []
    records = [r for r in mem['_records'] if r['decision'] == 'cards_autocarry_empty']
    assert len(records) == 1
    assert records[0]['observed_metric']['skip_reasons'] == {'ブラッキー': 'egg_drop'}
    for stock in ({}, None):
        mem = {'chapter': 3, 'tick': 100, '_records': []}
        if stock is not None:
            mem['card_stock'] = stock
        assert kit._deploy_cards(_empty_plan_order(), mem) == []
        assert not mem['_records']


def test_spent_and_dropped_safe_cards_are_not_auto_carried():
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'card_stock': {'クースカン': 2, 'ノリウツール': 1},
           'kit_spent': {'s1': ['クースカン']},
           'card_drop': {'s1': ['ノリウツール']}}
    assert kit._deploy_cards(_empty_plan_order(), mem) == []


def test_a_strict_boss_kit_still_cancels_an_empty_carried_kit():
    # The base-chart boss order keeps the bounded cancel: its kit is bought
    # back by the month plan, so departing cardless would waste the assault.
    # The actor panel names ゼウス so the selected-actor guard passes and the
    # confirmation reaches the kit comparison (memory() caches that actor).
    mem = memory()                        # active 1-B1, the base boss order
    screen = actor_panel(measured_empty_sortie(), 'ゼウス')
    assert _confirm_until_decision(mem, screen) == [pad('b'), pad('b')]
    assert _plan_region(mem)['orders']['1-B1'] == 'failed'
    assert any(r.get('decision') == 'sortie_kit_empty_cancel' for r in mem['_records'])
