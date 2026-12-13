"""docich#5770: unreadable card list + empty-kit guard must not form a loop."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart_adjust as chart_adjust
from docich import hanjuku_policy as policy
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import card_census as card_census_flow
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import (card_census as card_census_booking,
                                     orders as order_strategy, replan,
                                     unreadable_card_block)
from docich.hanjuku.strategy.kit import SORTIE_CONFIRM_LIMIT
from test_hanjuku_plan_failed_step_rearm import memory as failed_route_memory
from test_hanjuku_sortie_evidence import measured_card_select, measured_empty_sortie


def _ch8_mechanical_memory(*, unreadable_depart=True):
    step = 'A:rid12345:Mabcdef'
    order = {'step': step, 'general': 'ゼウス', 'source': 'ながはま',
             'target': 'しまばら', 'purpose': 'attack',
             'cards': ['イッテツーン', 'イッテツーン'], 'after': None,
             'note': '暫定: ゼウスでしまばらを攻撃'}
    mem = {'chapter': 8, 'month': '8-3', 'tick': 100, 'active': step,
           'variant': 'chart', '_records': [],
           'chart_plan': {'request_id': 'rid12345', 'source': 'mechanical',
                          'orders': [order]},
           'orders': {step: 'pending'}, 'picked': [],
           'captured': ['ながはま', 'しらかわ', 'まつやま'],
           'garrison': {'ながはま': ['どうし', 'ゼウス', 'キール']},
           'sorties': {}, 'launched_orders': {}}
    if unreadable_depart:
        mem['card_skip_departure'] = {step: 1}
    return mem, step, order


def _repeat_empty_confirmation(mem):
    screen = measured_empty_sortie()
    for _ in range(SORTIE_CONFIRM_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    return policy.deploy_step(screen, mem)


def test_unreadable_list_empty_kit_cancels_and_blocks_the_source():
    # docich#6789: an ordinary sortie whose planned cards were never confirmed
    # must not depart with the measured empty kit. Cancel the attempt, block
    # this source for the window and rebuild the inventory by census.
    mem, step, order = _ch8_mechanical_memory()
    mem['card_stock'] = {'イッテツーン': 5, 'クースカン': 3}  # issue #6789: inventory is positive at launch
    assert _repeat_empty_confirmation(mem) == [policy.pad('b'), policy.pad('b')]

    assert _plan_region(mem)['orders'][step] == 'failed'
    assert unreadable_card_block.entry(mem, order['purpose'], order['source'], order['target']) is not None
    due = card_census_booking.due(mem)
    assert due is not None and due['reason'] == 'unreadable_card_loop'
    decisions = [record['decision'] for record in mem['_records']]
    assert 'sortie_kit_empty_cancel' in decisions
    assert 'sortie_kit_empty_depart' not in decisions
    assert 'unreadable_card_loop_blocked' in decisions
    assert 'order_failed' in decisions


def test_readable_empty_kit_cancels_without_a_block_or_census():
    mem, step, order = _ch8_mechanical_memory(unreadable_depart=False)
    assert _repeat_empty_confirmation(mem) == [policy.pad('b'), policy.pad('b')]

    assert _plan_region(mem)['orders'][step] == 'failed'
    assert unreadable_card_block.entry(mem, order['purpose'], order['source'], order['target']) is None
    assert not mem.get('unreadable_card_block')
    assert card_census_booking.due(mem) is None
    decisions = [record['decision'] for record in mem['_records']]
    assert 'sortie_kit_empty_cancel' in decisions
    assert 'sortie_kit_empty_depart' not in decisions
    assert 'unreadable_card_loop_blocked' not in decisions


def test_route_block_covers_wave_siblings_but_not_other_routes():
    mem = failed_route_memory()
    _world(mem)['garrison']['イーピヨル'] = ['ココット', 'ピオーネ', 'ゼウス']
    first = {'step': 'A:rid12345:Mone', 'general': 'ココット', 'source': 'イーピヨル',
             'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    sibling = {'step': 'A:rid12345:Mtwo', 'general': 'ピオーネ', 'source': 'イーピヨル',
               'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    other_target = {'step': 'A:rid12345:Mtarget', 'general': 'ゼウス', 'source': 'イーピヨル',
                    'target': 'メガパタ', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    other = {'step': 'A:rid12345:Mthree', 'general': 'ココット', 'source': 'パタゴーヌ',
             'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    assert order_strategy._ready(first, mem)
    assert order_strategy._ready(sibling, mem)

    unreadable_card_block.mark(mem, first, source=first['source'], cards=first['cards'], step=first['step'])
    assert unreadable_card_block.order_blocked(mem, first)
    assert unreadable_card_block.order_blocked(mem, sibling)
    assert unreadable_card_block.order_blocked(mem, other_target)
    assert not unreadable_card_block.order_blocked(mem, other)
    assert not order_strategy._ready(first, mem)
    assert not order_strategy._ready(sibling, mem)
    assert not order_strategy._ready(other_target, mem)
    mem['month'] = '7-12'
    assert not unreadable_card_block.order_blocked(mem, first)
    unreadable_card_block.mark(mem, first, source=first['source'], cards=first['cards'],
                               step=first['step'])
    assert unreadable_card_block.order_blocked(mem, first)
    assert not unreadable_card_block.order_blocked(mem, other)


def test_month_boundary_releases_a_blocked_source_and_a_new_failure_reblocks():
    mem = {'chapter': 5, 'month': '10-2', 'tick': 100, '_records': []}
    order = {'step': 'A:rid12345:Mblocked', 'general': 'タルタル', 'source': 'アルマムーン',
             'target': 'オトラント', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'],
                               step=order['step'])
    assert unreadable_card_block.order_blocked(mem, order)

    mem['month'] = '10-3'
    assert not unreadable_card_block.order_blocked(mem, order)
    released = unreadable_card_block.expire(mem)
    assert [row['source'] for row in released] == ['アルマムーン']
    assert not mem.get('unreadable_card_block')

    # The retry failed on the unreadable list again: the new month is blocked.
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'],
                               step=order['step'])
    row = unreadable_card_block.entry(mem, order['purpose'], order['source'], order['target'])
    assert row is not None and row['month'] == '10-3'
    assert unreadable_card_block.order_blocked(mem, order)


def test_tick_window_releases_the_block_without_a_month_change():
    mem = {'chapter': 5, 'month': '10-3', 'tick': 1000, '_records': []}
    order = {'step': 'A:rid12345:Mblocked', 'general': 'タルタル', 'source': 'アルマムーン',
             'target': 'オトラント', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'],
                               step=order['step'])

    mem['tick'] = 1000 + unreadable_card_block.BLOCK_TICKS - 1
    assert unreadable_card_block.order_blocked(mem, order)
    assert unreadable_card_block.expire(mem) == []

    mem['tick'] = 1000 + unreadable_card_block.BLOCK_TICKS
    assert not unreadable_card_block.order_blocked(mem, order)
    assert len(unreadable_card_block.expire(mem)) == 1


def test_chapter_transition_prunes_the_book_without_reporting_a_release():
    mem = {'chapter': 5, 'month': '10-3', 'tick': 1000, '_records': []}
    order = {'step': 'A:rid12345:Mblocked', 'general': 'タルタル', 'source': 'アルマムーン',
             'target': 'オトラント', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'],
                               step=order['step'])

    mem['chapter'] = 6
    assert not unreadable_card_block.order_blocked(mem, order)
    assert unreadable_card_block.expire(mem) == []
    assert not mem.get('unreadable_card_block')


def test_a_marked_route_is_not_replanned_as_a_fresh_interim_order():
    """A fresh interim step must not bypass the monthly unreadable-list block
    just because the cancelled chart step received a new execution id."""
    mem = failed_route_memory()
    _world(mem)['garrison']['イーピヨル'] = ['ココット', 'ピオーネ', 'ゼウス']
    before = list(replan.interim_candidates(mem).values())
    route = next(order for order in before
                 if order.get('purpose') == 'retake' and order.get('source') == 'イーピヨル'
                 and order.get('target') == 'ドンダム')
    # main 側で暫定出撃の携行札が増えたため、枚数ではなく「実在する札が入っている」ことだけ固定する。
    assert route['cards'] and all(isinstance(c, str) and c for c in route['cards'])

    unreadable_card_block.mark(mem, route, source=route['source'], cards=route['cards'],
                               step='A:rid12345:Mold')
    after = list(replan.interim_candidates(mem).values())
    assert not [order for order in after
                if order.get('purpose') == route['purpose']
                and order.get('source') == route['source']
                and order.get('target') == route['target']]


def test_a_marked_failed_step_does_not_rearm_inside_the_block_window():
    """A stale failure would otherwise re-arm the identical cancelled attempt
    within the same month and recreate the unreadable-list loop."""
    mem = failed_route_memory()
    rid = chart_adjust.request_id(mem)
    local = 'Mblocked'
    step = chart_adjust.execution_step(rid, local)
    order = {'step': local, 'general': 'ココット', 'source': 'イーピヨル',
             'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    _plan_region(mem)['orders'][step] = 'failed'
    mem['failed_local_step'] = {local: mem['tick'] - replan.PLAN_STALE_TICKS - 1}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'], step=step)

    replan._release_stale_failures(mem, [order], rid)
    assert _plan_region(mem)['orders'][step] == 'failed'
    assert not any(record['decision'] == 'plan_step_rearmed' for record in mem['_records'])


def test_a_card_list_read_releases_only_the_source_it_measured():
    """A structured read is direct readability evidence for the source whose
    inventory panel was open, but proves nothing about another castle."""
    mem = {'chapter': 1, 'month': '1-2', 'active': '1-A2', 'variant': 'chart',
           'orders': {'1-A2': 'pending'}, 'picked': [], '_records': []}
    order = {'step': 'A:rid12345:Mblocked', 'general': 'ゼウス', 'source': 'キカンドン',
             'target': 'ゴーメン', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    other = {'step': 'A:rid12345:Mother', 'general': 'ゼウス', 'source': 'アルマムーン',
             'target': 'ゴーメン', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'], step=order['step'])
    unreadable_card_block.mark(mem, other, source=other['source'], cards=other['cards'], step=other['step'])

    actions = policy.deploy_step(measured_card_select(), mem)
    assert isinstance(actions, list)
    assert unreadable_card_block.entry(mem, order['purpose'], order['source'], order['target']) is None
    assert unreadable_card_block.entry(mem, other['purpose'], other['source'], other['target']) is not None


def test_completed_empty_census_enables_cardless_replan_without_faking_readability():
    mem = {'chapter': 3, 'month': '7-11', 'tick': 10, '_records': []}
    order = {'step': 'A:rid12345:Mblocked', 'general': 'ココット', 'source': 'イーピヨル',
             'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'], step=order['step'])
    card_census_booking.book(mem, 'unreadable_card_loop')
    state = {'rows': [], 'observations': 1, 'started_at': time.time(), 'pages': []}

    assert card_census_flow._complete(mem, state) == [pad('b')]
    assert card_census_booking.due(mem) is None
    assert mem['card_stock']['イッテツーン'] == 0
    assert unreadable_card_block.order_blocked(mem, order)
    cardless = {**order, 'cards': []}
    assert not unreadable_card_block.order_blocked(mem, cardless)
    assert not any(record['decision'] == 'unreadable_card_block_cleared' for record in mem['_records'])


def test_safe_autocarry_makes_raw_cardless_order_part_of_the_blocked_loop():
    mem = {'chapter': 3, 'month': '7-11', '_records': []}
    source_order = {'step': 'A:rid12345:Mblocked', 'general': 'ココット', 'source': 'イーピヨル',
                    'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, source_order, source=source_order['source'],
                               cards=source_order['cards'], step=source_order['step'])
    safe = next(name for name, card in sorted(reference.CARDS.items()) if card.get('egg_drop') == 0)
    mem['card_stock'] = {safe: 1}
    raw_cardless = {'step': 'A:rid12345:Mcardless', 'general': 'ココット', 'source': 'イーピヨル',
                    'target': 'ドンダム', 'purpose': 'retake', 'cards': [], 'after': None}

    assert unreadable_card_block.order_blocked(mem, raw_cardless)
    mem['card_stock'][safe] = 0
    assert not unreadable_card_block.order_blocked(mem, raw_cardless)


def test_off_chart_expires_the_block_once_at_the_window_boundary(monkeypatch):
    """The no-ready-order path owns window expiry, records the release once,
    and then rebuilds the plan without repeating the event every tick."""
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)
    mem = failed_route_memory()
    _world(mem)['garrison']['イーピヨル'] = ['ココット', 'ピオーネ', 'ゼウス']
    order = {'step': 'A:rid12345:Mblocked', 'general': 'ココット', 'source': 'イーピヨル',
             'target': 'ドンダム', 'purpose': 'retake', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'],
                               step=order['step'])
    mem['month'] = '7-12'

    replan._off_chart(mem)
    replan._off_chart(mem)
    releases = [record for record in mem['_records']
                if record['decision'] == 'unreadable_card_block_expired']
    assert len(releases) == 1
    assert not mem.get('unreadable_card_block')


def test_clear_after_the_window_still_uses_the_read_as_evidence():
    mem = {'chapter': 5, 'month': '10-3', 'tick': 1000, '_records': []}
    order = {'step': 'A:rid12345:Mblocked', 'general': 'タルタル', 'source': 'アルマムーン',
             'target': 'オトラント', 'purpose': 'attack', 'cards': ['イッテツーン'], 'after': None}
    unreadable_card_block.mark(mem, order, source=order['source'], cards=order['cards'],
                               step=order['step'])
    mem['tick'] = 1000 + unreadable_card_block.BLOCK_TICKS
    assert not unreadable_card_block.order_blocked(mem, order)

    rows = unreadable_card_block.clear(mem, source=order['source'])
    assert [row['source'] for row in rows] == ['アルマムーン']
    assert unreadable_card_block.expire(mem) == []
    assert not mem.get('unreadable_card_block')
