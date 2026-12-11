"""Issues #5275 / #5276: every boss-companion wait must be bounded.

PR #5279 bounded only the map_target, hero-as-actor gate. The holds actually
observed were earlier (general_list / card_select / sortie_confirm) and the
strategy readiness gate plus the castle-jump stall fallback had no bound at
all. These tests keep all of them finite.
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy as D, map as M
from docich.hanjuku.strategy import orders
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku_screen import Screen
from test_hanjuku_hero_guard import boss_memory
from test_hanjuku_sortie_evidence import (actor_panel, measured_card_select,
                                          measured_loaded_sortie, selected_list)


def test_map_and_deploy_share_one_wait_helper():
    # Symmetric application: one timer per step, no stage-specific copy that
    # could drift back to an unbounded hold.
    assert M._boss_companion_wait_expired is D._boss_companion_wait_expired is orders._boss_companion_wait_expired
    assert M.BOSS_COMPANION_WAIT_TICKS == orders.BOSS_COMPANION_WAIT_TICKS


def _reactivate(mem, order):
    # A hold clears active/context; the orchestrator re-activates the pending
    # step on a later observation before deploy_step runs again.
    D._plan_region(mem)['active'] = order['step']
    D._plan_region(mem)['orders'][order['step']] = 'pending'


def test_general_list_companion_hold_expires():
    order, mem = boss_memory()
    screen = selected_list([D.NAME])

    _reactivate(mem, order)
    assert D.deploy_step(screen, mem) == [D.pad('b'), D.pad('b')]
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'

    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS - 1
    _reactivate(mem, order)
    assert D.deploy_step(screen, mem) == [D.pad('b'), D.pad('b')]
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'

    mem['tick'] += 1
    _reactivate(mem, order)
    # Owner 2026-12-12: the wait still records its timeout, but the hero is
    # never sent alone; the order keeps waiting for a companion.
    assert D.deploy_step(screen, mem) == [D.pad('b'), D.pad('b')]
    decisions = [r['decision'] for r in mem['_records']]
    assert 'boss_companion_timeout' in decisions
    assert decisions[-1] == 'boss_companion_required'
    assert mem['_records'][-1]['observed_metric']['wait_expired'] is True
    assert not D._plan_region(mem).get('sortie_general')


@pytest.mark.parametrize('kind', ['card_select', 'sortie_confirm'])
def test_card_stage_hero_hold_expires(kind):
    order, mem = boss_memory()
    screen = measured_card_select() if kind == 'card_select' else measured_loaded_sortie()
    screen = actor_panel(screen, D.NAME)

    _reactivate(mem, order)
    D._plan_region(mem)['sortie_general'] = {order['step']: D.NAME}
    assert D.deploy_step(screen, mem) == [D.pad('b'), D.pad('b')]
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'

    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS
    _reactivate(mem, order)
    D._plan_region(mem)['sortie_general'] = {order['step']: D.NAME}
    # Even after the wait expires, a hero-led boss selection backs out.
    assert D.deploy_step(screen, mem) == [D.pad('b'), D.pad('b')]
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'



def test_general_list_timeout_receipt_survives_card_select_stage():
    order, mem = boss_memory()
    step = order['step']
    _reactivate(mem, order)
    assert D.deploy_step(selected_list([D.NAME]), mem) == [D.pad('b'), D.pad('b')]

    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS
    _reactivate(mem, order)
    assert D.deploy_step(selected_list([D.NAME]), mem) == [D.pad('b'), D.pad('b')]
    flow_state = orders._flow(mem)
    assert flow_state['boss_companion_wait_expired'][step] is True
    assert step not in flow_state.get('boss_companion_wait', {})
    # The hero is never chosen, even once the wait has expired.
    assert not _plan_region(mem).get('sortie_general')
    assert [r['decision'] for r in mem['_records']].count('boss_companion_timeout') == 1

    # A hero-led card selection still backs out, without starting another
    # 200-tick window or a second timeout receipt.
    _reactivate(mem, order)
    D._plan_region(mem).setdefault('sortie_general', {})[step] = D.NAME
    assert D.deploy_step(actor_panel(measured_card_select(), D.NAME), mem) == [D.pad('b'), D.pad('b')]
    assert flow_state['boss_companion_wait_expired'][step] is True
    assert step not in flow_state.get('boss_companion_wait', {})
    assert [r['decision'] for r in mem['_records']].count('boss_companion_timeout') == 1
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'

def test_strategy_companion_source_gate_expires():
    # Chapter 9 has no static chart.orders() because its boss moves; use a
    # non-moving boss chapter to exercise the same readiness gate deterministically.
    chapter = 10
    home = chart.home_castle(chapter)
    boss = chart.boss_castle(chapter)
    order = next(o for o in chart.orders(chapter) if o['target'] == boss)
    # The source roster is known but contains no eligible companion. Chapter-4
    # seasonal sites intentionally retain their separate measured egg-holder gate.
    garrison = {castle: [] for castle in chart.CASTLE_NAMES[chapter]}
    garrison[home] = [chart.HERO]
    mem = {'chapter': chapter, 'tick': 100, 'captured':
           [c for c in chart.CASTLE_NAMES[chapter] if c not in (home, boss)],
           'lost': [], 'orders': {}, 'garrison': garrison,
           'egg_types': {}, 'egg_uses': {}, 'general_location_unknown': [], '_records': []}
    assert orders._boss_companion_source(order, mem) is None

    assert not orders._ready(order, mem)
    mem['tick'] += orders.BOSS_COMPANION_SOURCE_WAIT_TICKS - 1
    assert not orders._ready(order, mem)
    mem['tick'] += 1
    assert orders._ready(order, mem)

    timed_out = [r for r in mem['_records']
                 if r['decision'] == 'boss_companion_source_timeout']
    assert len(timed_out) == 1
    assert timed_out[0]['observed_metric']['waited_ticks'] == orders.BOSS_COMPANION_SOURCE_WAIT_TICKS
    # Repeated readiness checks reuse the same expiry receipt and do not
    # emit a second timeout or begin another source-wait window.
    assert orders._ready(order, mem) is True
    assert len([r for r in mem['_records']
                if r['decision'] == 'boss_companion_source_timeout']) == 1
    _plan_region(mem)['active'] = order['step']
    orders._finish_order(mem, 'failed', deviation_reason='test cleanup', reason='test cleanup')
    assert order['step'] not in mem.get('boss_companion_source_wait_expired', {})


def test_stalled_castle_jump_fallback_is_bounded_and_retires_the_step():
    mem = {'tick': 100,
           'plan': {'active': 'J1', 'orders': {'J1': 'pending'}},
           '_records': []}
    jump = {'step': 'J1', 'source': 'カラ', 'mode': 'source',
            'scrolls': 8, 'scroll_stall': M.CASTLE_JUMP_SCROLL_STALL}
    rows = [(0, 'カラ')]
    screen = Screen([], None, '', kind='map')

    # Below the bound the resume marker survives (the original #4338 fix).
    for _ in range(M.CASTLE_JUMP_ABANDON - 1):
        assert M._castle_jump_y_fallback(screen, mem, jump, rows) == [M.pad('b')]
        assert mem['castle_jump_y']['source'] == 'カラ'
        assert mem['plan']['orders']['J1'] == 'pending'

    assert M._castle_jump_y_fallback(screen, mem, jump, rows) == [M.pad('b')]
    assert mem['plan']['orders']['J1'] == 'failed'
    assert mem['plan']['active'] is None
    assert 'castle_jump_y' not in mem
    decisions = [r['decision'] for r in mem['_records']]
    assert decisions.count('castle_jump_abandoned') == 1
    assert 'castle_jump_y_fallback' in decisions


def test_repeated_companion_holds_do_not_exhaust_the_selection_budget():
    """M3: observations from separate visits must not add up to the list budget.

    The watch outlives a cancelled sortie window, so the 200-tick companion
    wait used to accumulate ~40 observations on the 41st visit (160 ticks) and
    the selection budget fired before the wait could time out.
    """
    order, mem = boss_memory()
    step = order['step']
    for _ in range(orders.BOSS_COMPANION_WAIT_TICKS // 4 + 2):
        _reactivate(mem, order)
        D.deploy_step(selected_list([D.NAME]), mem)
        if any(r['decision'] == 'boss_companion_timeout' for r in mem['_records']):
            break
        mem['tick'] += 4

    decisions = [r['decision'] for r in mem['_records']]
    first = next(d for d in decisions
                 if d in ('boss_companion_timeout', 'general_select_exhausted'))
    assert first == 'boss_companion_timeout'
    assert 'general_select_exhausted' not in decisions
    assert mem['general_select_watch'][step]['obs'] <= 1


def test_a_two_tick_reentry_after_our_backout_is_a_new_visit():
    """O2: our own B,B closes the stay, even when re-entering two ticks later.

    A lost B lets the castle menu re-open the list immediately; the tick-gap
    test alone (gap > 2) then kept one continuous visit and the 41 visits
    exhausted the selection budget before the 200-tick companion wait.
    """
    order, mem = boss_memory()
    step = order['step']
    for _ in range(orders.BOSS_COMPANION_WAIT_TICKS // 2 + 2):
        _reactivate(mem, order)
        actions = D.deploy_step(selected_list([D.NAME]), mem)
        if any(r['decision'] == 'boss_companion_timeout' for r in mem['_records']):
            break
        assert actions == [D.pad('b'), D.pad('b')]
        watch = mem['general_select_watch'][step]
        assert watch['visit_closed'] is True
        assert watch['obs'] <= 1
        mem['tick'] += 2

    decisions = [r['decision'] for r in mem['_records']]
    first = next(d for d in decisions
                 if d in ('boss_companion_timeout', 'general_select_exhausted'))
    assert first == 'boss_companion_timeout'
    assert 'general_select_exhausted' not in decisions
    assert mem['general_select_watch'][step]['obs'] <= 1
