"""docich#5914 (owner 2026-12-01): 計画の札が確定しない出撃は取り消さない。

出撃時点で所持している札があれば適当に最大3枚を携行し、無ければ札なしで
出撃する。従来の空携行取消 (sortie_kit_empty_cancel) は基礎チャートのボス
注文だけに残る。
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


def test_an_unconfirmed_plan_kit_departs_instead_of_cancelling():
    mem = _order_memory()
    assert _confirm_until_decision(mem) == [pad('a')]

    assert _plan_region(mem)['orders']['1-C2'] != 'failed'
    decisions = [record['decision'] for record in mem['_records']]
    assert 'sortie_kit_empty_depart' in decisions
    assert 'sortie_kit_empty_cancel' not in decisions
    assert 'unreadable_card_loop_blocked' not in decisions
    assert 'order_failed' not in decisions


def test_the_departure_keeps_the_measured_empty_kit():
    mem = _order_memory()
    _confirm_until_decision(mem)
    record = next(r for r in mem['_records'] if r['decision'] == 'sortie_confirm')
    assert record['cards'] == []
    assert _plan_region(mem)['order_context']['1-C2']['observed_metric']['cards'] == []


def test_an_unreadable_list_departure_rearms_the_card_census():
    """docich#6072: a sortie_kit_empty_depart reached through the
    unreadable-list escape (``card_skip_departure``) means the planned kit
    was never plannable and the ledger may be stale — the bounded full
    inventory read must be booked again (book + demand)."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = _order_memory()
    mem['card_skip_departure'] = {'1-C2': 1}
    assert _confirm_until_decision(mem) == [pad('a')]
    assert any(r.get('decision') == 'sortie_kit_empty_depart' for r in mem['_records'])
    due = _flow(mem).get('card_census_due')
    assert due is not None and due['reason'] == 'unreadable_card_loop'


def test_a_readable_empty_departure_does_not_book_the_census():
    """The census re-arm is specific to the unreadable-list escape: an
    ordinary empty-kit departure leaves no reservation behind."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = _order_memory()
    assert _confirm_until_decision(mem) == [pad('a')]
    assert any(r.get('decision') == 'sortie_kit_empty_depart' for r in mem['_records'])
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
    assert 'デッドガン' not in got and 'バグストーム' not in got  # unusable in normal battles
    assert any(r.get('decision') == 'cards_autocarried' for r in mem['_records'])


def test_fewer_than_three_safe_cards_are_carried_as_held():
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'card_stock': {'クースカン': 2, 'ノリウツール': 1, 'ブラッキー': 9}}
    assert kit._deploy_cards(_empty_plan_order(), mem) == ['クースカン', 'ノリウツール']


def test_no_held_cards_departs_cardless():
    # Only egg-unsafe stock, or no stock at all: the sortie still deploys with
    # an empty kit rather than being cancelled for the unconfirmed plan.
    for stock in ({'ブラッキー': 3}, {}):
        mem = {'chapter': 3, 'tick': 100, '_records': [], 'card_stock': stock}
        assert kit._deploy_cards(_empty_plan_order(), mem) == []
        assert not mem['_records']
    mem = {'chapter': 3, 'tick': 100}
    assert kit._deploy_cards(_empty_plan_order(), mem) == []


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
