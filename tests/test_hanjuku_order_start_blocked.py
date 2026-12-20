"""docich#6038: pending orders must record which startability gate holds them.

#6034's audit showed a month with only four launches while dozens of orders
stayed pending, yet nothing recorded which ``order_start_blocker`` gate
stopped them — the boss-only ``_record_boss_order_no_start`` covers only
boss-castle targets. ``next_order`` now reports the first refusing gate for
every other pending order through ``order_start_blocked``, bounded and
signature-deduped like the boss record, and month_audit tallies the gates.
"""
import unittest

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku import month_audit
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders

CH = 1
CASTLES = chart.castles(CH)
HOME = chart.home_castle(CH)
NON_BOSS = [c for c in CASTLES if not chart.is_boss_castle(c)]
TARGET = next(c for c in NON_BOSS if c != HOME)
STARVE = orders.ORDER_DISPATCH_STARVE_TICKS


@pytest.fixture(autouse=True)
def ordinary_defender_rule(monkeypatch):
    """Pin these legacy chapter-1/2 fixtures to the non-free defender rule.

    Chapters 1/2 are guard-free in production; the same defender-floor logic
    remains live in chapters 4-8 and 10-12, so these historical regression
    fixtures pin the non-free policy while test_hanjuku_early_guard_free covers
    the production early-chapter floor.
    """
    monkeypatch.setattr(chart, 'GUARD_FREE_CHAPTERS', frozenset({9}))


def held_order(step, **overrides):
    order = {'step': step, 'general': 'ゼウス', 'source': HOME,
             'target': TARGET, 'cards': [], 'after': None,
             'purpose': 'move', 'note': 't'}
    order.update(overrides)
    return order


def held_mem(garrison=None, **overrides):
    """Enough ordinary castles held to keep the chart out of its boss endgame,
    while the adopted plan still holds pending orders — a normal-phase
    dispatch stall. The boss castle itself is never a held ordinary castle
    (docich#7026); with every ordinary castle held the chart is in its boss
    endgame, so the fixture marks that boss step done instead of using the
    boss row as a held castle."""
    mem = {'chapter': CH, 'tick': 10_000,
           'orders': {'1-B1': 'done'}, '_records': [],
           'captured': [c for c in CASTLES if not chart.is_boss_castle(c)],
           'lost': [],
           'chart_plan': {'request_id': 'p', 'orders': [
               # 'retake' at an owned target stops at target_already_owned.
               held_order('A:p:M1', purpose='retake', target=HOME),
               # A 'move' passes that gate; a singleton source roster then
               # stops it at source_spare_missing.
               held_order('A:p:M2')]},
           'garrison': garrison if garrison is not None
           else {HOME: ['どうし', 'ゼウス', 'ココット']},
           'world': {'sorties': {}}}
    mem.update(overrides)
    return mem


def blocked_records(mem):
    return [r for r in mem['_records'] if r['decision'] == 'order_start_blocked']


class OrderStartBlockedTest(unittest.TestCase):

    def test_next_order_records_each_pending_orders_first_gate(self):
        mem = held_mem(garrison={HOME: ['ゼウス']})
        self.assertIsNone(orders.next_order(mem))
        records = blocked_records(mem)
        self.assertEqual(len(records), 1)
        observed = records[0]['observed_metric']
        self.assertEqual(observed['blocked_count'], 2)
        self.assertEqual(
            {row['step']: row['blocker'] for row in observed['blocked']},
            {'A:p:M1': 'target_already_owned', 'A:p:M2': 'source_spare_missing'})
        self.assertTrue(all(row['status'] == 'pending'
                            for row in observed['blocked']))

    def test_the_record_is_deduped_within_the_starve_window(self):
        mem = held_mem(garrison={HOME: ['ゼウス']})
        orders.next_order(mem)
        orders.next_order(mem)
        self.assertEqual(len(blocked_records(mem)), 1)
        mem['tick'] = 10_000 + STARVE
        orders.next_order(mem)
        self.assertEqual(len(blocked_records(mem)), 2)

    def test_a_changed_signature_records_inside_the_window(self):
        mem = held_mem(garrison={HOME: ['ゼウス']})
        orders.next_order(mem)
        # Settling one order changes the blocked signature, so the new
        # picture is recorded even though the window has not expired.
        _plan_region(mem)['orders'].update({'A:p:M2': 'done'})
        orders.next_order(mem)
        records = blocked_records(mem)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[-1]['observed_metric']['blocked_count'], 1)
        self.assertEqual(records[-1]['observed_metric']['blocked'][0]['step'],
                         'A:p:M1')

    def test_a_startable_order_records_nothing(self):
        mem = held_mem(chart_plan={'request_id': 'p', 'orders': [
            held_order('A:p:M1')]})
        self.assertIsNotNone(orders.next_order(mem))
        self.assertEqual(blocked_records(mem), [])

    def test_a_measured_unlisted_source_is_a_named_start_gate(self):
        mem = held_mem(castle_unlisted_sources={HOME: 900})
        order = held_order('A:p:M9')
        self.assertEqual(orders.order_start_blocker(order, mem), 'source_unlisted')

    def test_next_order_drops_a_plan_that_reuses_an_unlisted_source(self):
        mem = held_mem(castle_unlisted_sources={HOME: 900})
        mem['chart_plan_tick'] = 900
        orders.next_order(mem)
        self.assertIsNone((mem.get('plan') or {}).get('chart_plan'))
        self.assertNotIn('chart_plan_tick', mem)
        decisions = [r['decision'] for r in mem['_records']]
        self.assertIn('chart_plan_dropped_unlisted_source', decisions)

    def test_the_recorder_is_bounded_and_skips_empty_input(self):
        mem = held_mem()
        orders._record_order_start_blocked(mem, {}, {})
        self.assertEqual(blocked_records(mem), [])
        self.assertNotIn('order_start_blocked_seen', mem)
        many = {f'A:p:M{i}': 'not_ready' for i in range(10)}
        orders._record_order_start_blocked(mem, many, {})
        observed = blocked_records(mem)[0]['observed_metric']
        self.assertEqual(len(observed['blocked']), 8)
        self.assertEqual(observed['blocked_count'], 10)

    def test_boss_phase_coverage_is_not_double_counted(self):
        # In the boss-only phase the boss recorder owns boss-castle steps;
        # the generic record keeps only the other pending orders.
        mem = held_mem(captured=list(NON_BOSS))
        self.assertTrue(orders.boss_only_phase(mem))
        orders._record_order_start_blocked(
            mem, {'B:site': 'general_en_route', 'A:p:M1': 'not_ready'},
            {'B:site'})
        observed = blocked_records(mem)[0]['observed_metric']
        self.assertEqual([row['step'] for row in observed['blocked']],
                         ['A:p:M1'])


class MonthAuditBlockedAggregationTest(unittest.TestCase):

    def _rows(self):
        return [
            {'decision': 'order_start_blocked',
             'observed_metric': {'blocked_count': 2, 'blocked': [
                 {'step': 'A:p:M1', 'blocker': 'target_already_owned',
                  'status': 'pending'},
                 {'step': 'A:p:M2', 'blocker': 'source_not_owned',
                  'status': 'pending'}]}},
            {'decision': 'order_start_blocked',
             'observed_metric': {'blocked_count': 1, 'blocked': [
                 {'step': 'A:p:M1', 'blocker': 'target_already_owned',
                  'status': 'pending'}]}},
        ]

    def test_counts_tally_each_gate(self):
        counts = month_audit._decision_counts(self._rows())
        self.assertEqual(counts['order_start_blocked'], 2)
        self.assertEqual(counts['order_start_blocked:target_already_owned'], 2)
        self.assertEqual(counts['order_start_blocked:source_not_owned'], 1)

    def test_decision_rows_keep_the_blocked_detail(self):
        rows = month_audit._decision_rows(self._rows(), 30)
        kept = [row for row in rows if row['decision'] == 'order_start_blocked']
        self.assertEqual(len(kept), 2)
        self.assertEqual(kept[0]['blocked'][1]['blocker'], 'source_not_owned')
        self.assertEqual(kept[0]['blocked'][1]['step'], 'A:p:M2')


if __name__ == '__main__':
    unittest.main()
