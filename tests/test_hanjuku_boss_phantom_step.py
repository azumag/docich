"""A boss order launched without a march record can never finish on its own.

g1163 chapter 6 2026-11-09 12:47: A:bf8c3dee:M256898 stayed 'launched' with no
sortie while every other boss wave waited behind the reserved target. The
overdue relaunch and the expiry both work on a sortie, so nothing could ever
re-open the step.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import orders as O
from docich.hanjuku.state.regions import plan as _plan_region

BOSS = chart.boss_castle(6)


def memory(tick=20000, started=10000, status='launched', sorties=None, plan=None):
    order = {'step': 'A:x:M1', 'general': 'エピィ', 'source': 'オケアナ', 'target': BOSS}
    mem = {'chapter': 6, 'tick': tick, '_records': [],
           'orders': {'A:x:M1': status},
           'order_start_tick': {'A:x:M1': started},
           'sorties': sorties if sorties is not None else {},
           'chart_plan': {'orders': plan if plan is not None else [order]}}
    return mem


def decisions(mem, name):
    return [r for r in mem.get('_records', []) if r['decision'] == name]


def test_a_launch_without_a_march_record_reopens():
    mem = memory()
    O._rearm_phantom_boss_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert decisions(mem, 'boss_step_rearmed')
    assert mem['boss_step_rearm']['A:x:M1'] == 20000


def test_a_live_march_or_fresh_step_is_left_alone():
    live = memory(sorties={'A:x:M1': {'general': 'エピィ', 'target': BOSS,
                                      'status': 'en_route', 'tick': 19900}})
    O._rearm_phantom_boss_steps(live)
    assert _plan_region(live)['orders']['A:x:M1'] == 'launched'
    fresh = memory(started=19999)
    O._rearm_phantom_boss_steps(fresh)
    assert _plan_region(fresh)['orders']['A:x:M1'] == 'launched'


def test_the_rearm_is_rate_limited_per_step():
    mem = memory()
    O._rearm_phantom_boss_steps(mem)
    _plan_region(mem)['orders']['A:x:M1'] = 'launched'          # a stale plan re-marked it
    O._rearm_phantom_boss_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'launched'  # inside the cooldown
    mem['tick'] += O.BOSS_STEP_REARM_COOLDOWN + 1
    O._rearm_phantom_boss_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'


def test_a_normal_castle_step_is_not_touched():
    mem = memory(plan=[{'step': 'A:x:M1', 'general': 'エピィ', 'source': 'オケアナ',
                        'target': 'セレーネ'}])
    O._rearm_phantom_boss_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'launched'

def campaign_memory(tick=20000, started=10000, status='launched'):
    order = {'step': 'A:x:M2', 'general': 'ラビオリ', 'source': 'アルマムーン',
             'target': 'バスカビル', 'purpose': 'attack'}
    return {'chapter': 5, 'tick': tick, '_records': [],
            'orders': {'A:x:M2': status},
            'order_start_tick': {'A:x:M2': started},
            'sorties': {}, 'launched_orders': {'A:x:M2': dict(order)},
            'chart_plan': {'orders': [order]}}


def test_a_phantom_campaign_sortie_reopens_after_the_route_margin():
    mem = campaign_memory()
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'pending'
    assert not O._world(mem).get('launched_orders')
    assert decisions(mem, 'campaign_step_rearmed')


def test_a_rearmed_campaign_step_drops_spent_launch_bookkeeping():
    mem = campaign_memory()
    step = 'A:x:M2'
    mem['rare_card_kit'] = {step: {'クースカン': 1}}
    mem['strong_card_kit'] = {step: {'ミックミー': 1}}
    mem['dropper_card_kit'] = {step: {'ノリウツール': 1}}
    mem['sortie_actor_miss'] = {step: 1}
    mem['general_override'] = {step: 'ラビオリ'}
    mem['source_override'] = {step: 'アルマムーン'}
    mem['card_override'] = {step: ['クースカン']}
    mem['order_context'] = {step: {'actual_general': 'ラビオリ'}}
    mem['sortie_general'] = {step: 'ラビオリ'}
    mem['launched'] = {'バスカビル': {'general': 'ラビオリ', 'step': step}}
    O._rearm_phantom_campaign_steps(mem)
    for key in ('rare_card_kit', 'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss',
                'general_override', 'source_override', 'card_override', 'order_context', 'sortie_general'):
        assert step not in (mem.get(key) or {})
    assert not O._world(mem).get('launched')


def test_a_fresh_or_recorded_campaign_sortie_is_left_alone():
    fresh = campaign_memory(started=19999)
    O._rearm_phantom_campaign_steps(fresh)
    assert _plan_region(fresh)['orders']['A:x:M2'] == 'launched'
    live = campaign_memory()
    live['sorties']['A:x:M2'] = {'status': 'en_route', 'tick': 19990}
    O._rearm_phantom_campaign_steps(live)
    assert _plan_region(live)['orders']['A:x:M2'] == 'launched'

def test_an_exhausted_campaign_relaunch_budget_is_not_bypassed():
    mem = campaign_memory()
    mem['sortie_relaunch'] = {'A:x:M2': O.MARCH_RELAUNCH_LIMIT}
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'launched'


def test_a_full_start_history_marks_a_missing_tick_as_evicted():
    mem = campaign_memory()
    mem['order_start_tick'] = {f'x{i}': 10000 + i for i in range(40)}
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'pending'
    record = decisions(mem, 'campaign_step_rearmed')[0]
    assert record['observed_metric']['start_tick_present'] is False


def test_a_sparse_missing_start_tick_is_not_proof_of_age():
    mem = campaign_memory()
    mem['order_start_tick'] = {}
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'launched'


def test_a_sparse_missing_start_tick_ages_only_while_observed():
    mem = campaign_memory()
    mem['order_start_tick'] = {}
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'launched'
    assert mem['campaign_step_phantom_seen']['A:x:M2'] == 20000
    mem['tick'] += 10000
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'pending'
    record = decisions(mem, 'campaign_step_rearmed')[0]
    assert record['observed_metric']['start_tick_present'] is False
    assert 'A:x:M2' not in mem['campaign_step_phantom_seen']


def test_a_confirmed_launch_snapshot_ages_an_unstarted_phantom():
    mem = campaign_memory()
    mem['order_start_tick'] = {}
    mem['launched_orders']['A:x:M2']['departure_binding'] = {'confirm_tick': 10000}
    O._rearm_phantom_campaign_steps(mem)
    assert _plan_region(mem)['orders']['A:x:M2'] == 'pending'


def test_order_start_eviction_keeps_launched_steps():
    from docich.hanjuku.flows import map as map_flow
    mem = campaign_memory()
    for i in range(45):
        mem['tick'] = 10000 + i
        map_flow._mark_order_started(mem, 'A:x:M2' if i == 0 else f'x{i}')
    assert mem['order_start_tick']['A:x:M2'] == 10000
    assert 'x1' not in mem['order_start_tick']
