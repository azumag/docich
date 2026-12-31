"""An active order no plan owns is released (v414).

g1133 2026-11-05: the bot kept opening the Y view for `A:bf8c3dee:M97e81e` - 588
records, always attempt 1 - long after the plan had replaced that step. An
abandoned step that is neither in the plan nor in the launched-order records
and never got a status keeps the map loop busy while nothing can start it.
"""
from copy import deepcopy

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import map as M
from docich.hanjuku.os_layer.world import _owned
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import corridor, routes

ROAD = chart.corridor(9)
A, B, C, D = ROAD[0], ROAD[1], ROAD[2], ROAD[3]


def memory(active, plan_steps=('A:x:M1',), launched=None, status=None):
    return {'chapter': 6, 'tick': 100, '_records': [], 'active': active, 'picked': [],
            'chart_plan': {'orders': [{'step': s} for s in plan_steps]},
            'world': {'launched_orders': dict(launched or {})},
            'orders': dict(status or {})}


def corridor_memory(active, residents=('ローズマリー', 'ベーグル'), tick=5000):
    """Chapter 9 with A,B,C held and a repelled attack on D under the pair wait.

    The front C holds ``residents``; with two the pair wait holds the attack,
    so the corridor mints only the refill moves ``B>C`` and ``A>B`` (#4498).
    """
    return {'chapter': 9, 'tick': tick, 'month': '36-6', '_records': [],
            'captured': [B, C], 'lost': [], 'orders': {}, 'active': active, 'picked': [],
            'world': {'garrison': {A: ['リーキ'], B: ['ベーグル'], C: list(residents)},
                      'sorties': {}, 'launched_orders': {}},
            'sortie_history': [{'target': D, 'outcome': 'lost', 'enemy_hp': 39,
                                'tick': tick - 100}]}


def records(mem):
    return [r['decision'] for r in mem['_records']]


def corridor_evidence(mem):
    """Fixed-shape state for xdist-only corridor-contract failures.

    The release itself mutates ``mem`` when the contract is broken, and the
    normal pytest representation truncates the record before the useful
    observed metric. Probe a deep copy first so a failure carries the planned
    steps, ownership, target, route and front reading that produced it.
    """
    probe = deepcopy(mem)
    with chart.map_context(probe):
        owned = _owned(probe)
        target = chart.corridor_next(probe.get('chapter'), owned)
        routes_by = {source: routes.path(probe, source, target, owned)
                     for source in sorted(owned)} if target else {}
        front = next((source for source, route in routes_by.items()
                      if route and len(route) == 2), None)
        names, exact = corridor._front_reading(probe, front) if front else (None, False)
        planned = corridor.orders(probe)
        probe_records = deepcopy(probe.get('_records') or [])
    return {'owned': sorted(owned), 'target': target, 'front': front,
            'routes': {source: list(route or ()) for source, route in routes_by.items()},
            'front_names': names, 'front_exact': exact, 'hero': corridor.NAME,
            'planned': [order.get('step') for order in planned],
            'probe_records': probe_records}


def assert_corridor_active_is_live(mem, active):
    evidence = corridor_evidence(mem)
    evidence['active'] = active
    with chart.map_context(mem):
        released = M._release_stale_active(mem)
    evidence['actual_records'] = deepcopy(mem.get('_records') or [])
    assert released is False, repr(evidence)


def test_an_abandoned_active_order_is_released():
    mem = memory('A:x:OLD')
    assert M._release_stale_active(mem) is True
    assert _plan_region(mem)['active'] is None
    assert records(mem) == ['stale_active_released']


def test_an_order_in_the_plan_is_kept():
    mem = memory('A:x:M1')
    assert M._release_stale_active(mem) is False
    assert _plan_region(mem)['active'] == 'A:x:M1'


def test_a_launched_retry_is_kept():
    mem = memory('A:x:OLD', launched={'A:x:OLD': {'step': 'A:x:OLD'}})
    assert M._release_stale_active(mem) is False


def test_an_order_with_a_status_is_kept():
    mem = memory('A:x:OLD', status={'A:x:OLD': 'launched'})
    assert M._release_stale_active(mem) is False


def test_no_plan_never_releases_anything():
    mem = memory('A:x:OLD', plan_steps=())
    assert M._release_stale_active(mem) is False


def test_a_live_corridor_move_is_not_released():
    """g1270 (#4498): the release+backoff cycle on live march orders stalled ch9.

    The corridor rebuilds its order list every call, so an adopted chart_plan
    never owns its steps. Releasing a move the march still mints, then paying
    the order-start backoff to pick it again, was the measured 150-261 obs
    gap between sorties.
    """
    active = f'I:c9:{B}>{C}:0'
    mem = corridor_memory(active)
    assert_corridor_active_is_live(mem, active)
    assert _plan_region(mem)['active'] == active


def test_a_live_corridor_attack_is_not_released():
    active = f'I:c9:{C}>{D}:0'
    mem = corridor_memory(active,
                          residents=('ローズマリー', 'ベーグル', 'キャロット'))
    assert_corridor_active_is_live(mem, active)
    assert _plan_region(mem)['active'] == active


def test_a_corridor_step_the_march_dropped_is_released():
    """A pair from an older plan the corridor no longer mints is released.

    (An attack the pair wait retracts is settled by ``front_mass_retracted``
    itself, which marks it 'pending'; release covers the rest.)
    """
    mem = corridor_memory(f'I:c9:{ROAD[4]}>{ROAD[5]}:3')
    with chart.map_context(mem):
        assert M._release_stale_active(mem) is True
    assert _plan_region(mem)['active'] is None
    assert 'stale_active_released' in records(mem)


def test_a_non_corridor_step_still_uses_the_chart_plan():
    mem = corridor_memory('A:x:OLD')
    mem['chart_plan'] = {'orders': [{'step': 'A:x:M1'}]}
    with chart.map_context(mem):
        assert M._release_stale_active(mem) is True
    assert records(mem) == ['stale_active_released']
