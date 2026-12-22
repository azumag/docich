from docich.hanjuku.state.regions import flow as _state_flow
"""Post-month roster-first policy: sequence ordering and conservative evidence."""
import json
from unittest.mock import patch

import pytest

from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.os_layer import roster as receipts
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.screen import Screen, parse

from test_hanjuku_house import Canvas, roster, status
from test_hanjuku_visible_castle_batch import taps
from docich.hanjuku.state.regions import (flow as _flow, world as _world,
                                          plan as _plan_region, journal as _journal)


@pytest.fixture(autouse=True)
def _enable_repair_for_existing_tests(monkeypatch):
    # The production flag is temporarily True; these legacy cases test the
    # repair ordering itself, so keep them on the enabled path.
    monkeypatch.setattr(post, 'EGG_REPAIR_DISABLED', False)


def memory(**fields):
    # The monthly scan yields the field while the month has no confirmed
    # sortie and a startable order exists (docich#4642). These tests are about
    # the scan itself, so the month starts with one launch behind it; the
    # deferral has its own test below.
    return {'chapter': 1, 'month': '2-6', 'tick': 100, 'gold': 250,
            '_records': [],
            'month_sorties': {'scope': [1, '2-6'], 'launches': 1},
            **fields}


def test_month_exit_arms_one_scoped_roster_first_owner():
    mem = memory()
    post.arm(mem)
    assert _flow(mem)['post_month_status']['stage'] == 'await_map'
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert _flow(mem)['post_month_status']['stage'] == 'open_menu'
    previous = _flow(mem)['post_month_status']
    post.arm(mem)
    assert _flow(mem)['post_month_status'] is previous


def test_map_yields_to_a_startable_order_until_the_month_has_a_launch():
    """docich#4642: a month with no sortie hands the field to the sortie plan."""
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert state['stage'] == 'await_map'
    assert state['floor_yields'] == 1
    assert any(r['decision'] == 'post_month_sortie_floor' for r in mem['_records'])
    # The deferral is bounded: once the cap is spent the scan takes the map.
    state['floor_yields'] = post.SORTIE_FLOOR_YIELDS
    assert post.step(field, mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'


def test_broken_camp_recall_precedes_a_dirty_scan_and_keeps_the_floor(monkeypatch):
    from docich.hanjuku.strategy import orders as _orders
    mem = _persistent_memory('ヘパイストス', 'ゼウス',
                             month_sorties={'scope': [1, '1-7'], 'launches': 0})
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=True, hp=12, max_hp=49)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    monkeypatch.setattr(_orders, 'next_order', lambda _mem: {'step': 'A:test'})

    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'process'
    assert state['tasks'] == [
        {'kind': 'recall', 'name': 'ヘパイストス', 'pre_scan': True}]
    assert state['scan_after_tasks'] is True

    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert state['stage'] == 'task_menu'
    assert state['job']['name'] == 'ヘパイストス'
    assert 'floor_yields' not in state
    assert post.step(Screen([], (120, 112), 'しゅつげき ステータス', kind='castle_menu'),
                     mem, None) == [pad('b')]
    assert state['stage'] == 'task_menu'


def test_pre_scan_recall_completion_resumes_the_deferred_scan():
    mem = _persistent_memory('ヘパイストス', 'ゼウス',
                             month_sorties={'scope': [1, '1-7'], 'launches': 1})
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=True, hp=12, max_hp=49)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['tasks'] = []

    receipts.dirty_status(mem, ['ヘパイストス'], fields=('hp', 'location'))
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['stage'] == 'await_map'
    assert 'scan_after_tasks' not in state
    assert state['dirty'] == ['ゼウス', 'ヘパイストス']
    assert any(r['decision'] == 'post_month_scan_resumed_after_recall'
               for r in mem['_records'])
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'


def test_pre_scan_recall_completion_leaves_a_startable_order_its_floor(monkeypatch):
    from docich.hanjuku.strategy import orders as _orders
    mem = _persistent_memory('ヘパイストス', 'ゼウス',
                             month_sorties={'scope': [1, '1-7'], 'launches': 0})
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=True, hp=12, max_hp=49)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    monkeypatch.setattr(_orders, 'next_order', lambda _mem: {'step': 'A:test'})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['tasks'] = []

    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['stage'] == 'await_map'
    assert post.step(Screen([], None, '', kind='map'), mem, None) is None
    assert state['floor_yields'] == 1


def test_dirty_marked_during_post_recall_floor_is_merged_when_roster_opens():
    mem = _persistent_memory('ヘパイストス', 'ゼウス',
                             month_sorties={'scope': [1, '1-7'], 'launches': 1})
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=True, hp=12, max_hp=49)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['tasks'] = []
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    receipts.dirty_status(mem, ['ヘパイストス'], fields=('hp', 'location'))
    first = parse(roster(names=('ヘパイストス', 'ゼウス'), selected=0))
    post.step(first, mem, first)
    assert 'ヘパイストス' in state['dirty']


def test_intact_camp_waits_for_the_scan_instead_of_pre_scan_recall():
    mem = _persistent_memory('ヘパイストス', 'ゼウス')
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=False, hp=49, max_hp=49,
        observed_tick=100)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'await_map'
    assert state['tasks'] == []
    assert state['scan_after_tasks'] is False


def test_a_stale_intact_camp_recall_precedes_the_scan():
    mem = _persistent_memory('ヘパイストス', 'ゼウス', tick=1000)
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=False, hp=49, max_hp=49,
        observed_tick=100)
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'process'
    assert state['tasks'] == [
        {'kind': 'recall', 'name': 'ヘパイストス', 'pre_scan': True}]
    assert state['scan_after_tasks'] is True
    assert 'ヘパイストス' in state['dirty']


def test_ch9_boss_phase_nonwave_camp_precedes_the_scan_even_when_fresh():
    """#7281-7286: the full ch9 roster scan can consume the whole month.

    A non-wave camper cannot wait for that scan's post-pass task processing;
    the cached camp row is fresh enough for the SELECT-anchored recall, so it
    runs before the rescan even when it is not yet CAMP_ROW_STALE_TICKS old.
    """
    from docich import hanjuku_chart as chart
    mem = _persistent_memory('ヘパイストス', 'ゼウス', month='12-7',
                             chapter=9, captured=list(chart.corridor(9)[1:]))
    mem['general_statuses']['scope'] = [9, '12-6']
    mem['general_statuses']['statuses']['ヘパイストス'].update(
        location='camp', castle=None, broken=False, hp=49, max_hp=49,
        observed_tick=100)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'process'
    assert state['tasks'] == [
        {'kind': 'recall', 'name': 'ヘパイストス', 'pre_scan': True}]
    assert state['scan_after_tasks'] is True


def test_ch10_boss_phase_intact_camp_precedes_the_scan_even_when_fresh():
    """docich#7493: ch10 プラリネ waited behind the full boss-phase scan.

    The cached row was fresh and intact, so it was neither broken nor stale;
    the recall still had to precede the scan because boss-only months can be
    consumed by battles before the post-scan recall task starts.
    """
    from docich import hanjuku_chart as chart
    castles = chart.castles(10)
    normal = [name for name in castles if name not in chart.boss_sites(10)]
    mem = _persistent_memory('プラリネ', 'ゼウス', month='10-6',
                             chapter=10, captured=normal)
    mem['general_statuses']['scope'] = [10, '10-5']
    mem['general_statuses']['statuses']['プラリネ'].update(
        location='camp', castle=None, broken=False, hp=87, max_hp=87,
        observed_tick=100)
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'process'
    assert state['tasks'] == [
        {'kind': 'recall', 'name': 'プラリネ', 'pre_scan': True}]
    assert state['scan_after_tasks'] is True


def test_floor_yield_arms_only_the_current_dispatch_frame():
    """docich#5812: the yielded frame carries a scoped dispatch latch."""
    from docich.hanjuku.strategy.orders import (active_sortie_floor_dispatch,
                                                clear_sortie_floor_dispatch)
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert active_sortie_floor_dispatch(mem) is True
    # The orchestrator clears the latch before the next observation; a stale
    # persisted value cannot make housekeeping defer forever.
    clear_sortie_floor_dispatch(mem)
    assert active_sortie_floor_dispatch(mem) is False
    mem['sortie_floor_dispatch'] = {'chapter': 1, 'month': '2-6'}
    mem['month'] = '2-7'
    assert active_sortie_floor_dispatch(mem) is False
    assert 'sortie_floor_dispatch' not in mem


def test_floor_yielded_map_frame_reaches_dispatch_before_housekeeping(monkeypatch):
    """docich#5812: house_scan must not consume the frame the floor yielded."""
    from docich import hanjuku_chart as chart
    from docich.hanjuku import orchestrator as orchestrator_module
    import docich.hanjuku.os_layer.screen as screen_module
    from docich.hanjuku.os_layer.pixels import Frame

    chapter = 1
    castles = chart.castles(chapter)
    home = chart.home_castle(chapter)
    normal = [c for c in castles if not chart.is_boss_castle(c)]
    target = normal[-1]
    step = 'A:5812:M1'
    order = {'step': step, 'general': 'ゼウス', 'source': home, 'target': target,
             'cards': [], 'after': None, 'purpose': 'attack', 'note': 'regression'}
    mem = {'chapter': chapter, 'month': '19-7', 'tick': 10_000,
           '_records': [], 'captured': [c for c in normal if c != target],
           'lost': [target],
           'chart_plan': {'request_id': '5812', 'orders': [order]},
           'garrison': {home: ['どうし', 'ゼウス', 'ココット']},
           'world': {'sorties': {}},
           'month_sorties': {'scope': [chapter, '19-7'], 'launches': 0}}
    post.arm(mem)
    field = Screen([], None, '', kind='map', cursor=(80, 90),
                   header={'chapter': chapter, 'year': 19, 'month': 7, 'gold': 100})
    monkeypatch.setattr(orchestrator_module, 'classify', lambda _frame: 'field')
    monkeypatch.setattr(screen_module, 'parse', lambda _frame, phase=None: field)

    frame = Frame(256, 224, bytes(256 * 224 * 3))
    actions, updated = orchestrator_module.decide(frame, {'policy': mem})
    decisions = [r['decision'] for r in updated['_records']]

    assert 'post_month_sortie_floor' in decisions
    assert 'order_start' in decisions
    assert decisions.index('post_month_sortie_floor') < decisions.index('order_start')
    assert 'house_scan_started' not in decisions
    assert 'world_map_open' not in decisions
    assert 'select_focus' not in decisions
    assert _state_flow(updated['policy']).get('house') is None
    assert updated['policy']['sortie_launch_pending'] == step
    assert actions == [pad('select')]

    # The dispatch that starts on the yielded frame still completes a launch.
    # Skip the bounded castle-menu walk synthetically, then use the same roof
    # confirmation and receipt-backed return the production target flow uses.
    from docich import hanjuku_policy as policy
    launched_mem = updated['policy']
    launched_mem.pop('castle_jump', None)
    monkeypatch.setattr(policy, 'nav_step', lambda *_a, **_k: 'arrived')
    monkeypatch.setattr(policy, 'Y_JUMP_OFFSET', {})
    monkeypatch.setattr(policy, 'castle_roofs',
                        lambda *_a, **_k: [{'kind': 'enemy', 'target': (10, 57),
                                            'clipped': False}])
    marker = Screen([], None, '', kind='map_target', marker=(8, 55))
    assert policy.target_step(marker, launched_mem, frame) == [policy.pad('a')]
    assert any(r['decision'] == 'sortie_departure_requested' for r in launched_mem['_records'])
    trace = {'decision_id': '5812-test', 'frame_sha256': 'e' * 64, 'planned_at': 1.0}
    _flow(launched_mem)['departure_request']['request_trace'] = trace
    _journal(launched_mem)['_departure_input'] = {'request_trace': trace, 'a_inputs': 1}
    policy.observe_sortie_transition(Screen([], None, '', kind='map'), launched_mem,
                                     'map_target')
    assert any(r['decision'] == 'order_launched' for r in launched_mem['_records'])


def test_idle_floor_yields_stop_so_the_scan_can_recall_the_camped_source():
    """docich#5000: a startable order the garrison cannot crew must not own the month.

    g1288 ch10 93-2 sealed zero_sortie and 93-1..93-4 filed camp_abandoned
    while the scan sat in await_map: every yield handed the map back to an
    order whose source general was camped, so the roster walk (and with it the
    recall task) never ran.
    """
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    for i in range(post.SORTIE_FLOOR_IDLE_YIELDS):
        assert post.step(field, mem, None) is None, i
        assert state['floor_idle_yields'] == i + 1, i
    # No attempt in flight: the next map observation belongs to the scan, not
    # to the order that cannot start.
    assert post.step(field, mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'
    assert any(r['decision'] == 'post_month_sortie_floor_reclaimed' for r in mem['_records'])


def test_an_in_flight_sortie_attempt_keeps_the_floor_yield_open():
    """docich#5000: a real attempt still gets the map past the idle cap."""
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    # First observation: the planner gets the map, one idle yield counted.
    assert post.step(field, mem, None) is None
    assert state['floor_idle_yields'] == 1
    # From here the order is actually being attempted; the idle counter must
    # freeze (not reclaim the map) even past the idle cap.
    _flow(mem)['sortie_attempt'] = {'step': 'A'}
    for i in range(post.SORTIE_FLOOR_IDLE_YIELDS + 3):
        assert post.step(field, mem, None) is None, i
    assert state['floor_yields'] == post.SORTIE_FLOOR_IDLE_YIELDS + 4
    assert state['floor_idle_yields'] == 1
    assert state['stage'] == 'await_map'


def test_an_active_sortie_walk_keeps_the_floor_yield_open():
    """docich#6034: moving toward the castle is in-flight, not idle.

    g1373-b4c4126f ch8 21-12..24-5: the scan reclaimed the map after three
    yields while the sortie plan was still walking the cursor to the
    castle, so ``order_launched`` stayed 0 for 12.5h. ``plan.active`` plus
    live movement evidence must freeze the idle counter exactly like a
    committed ``sortie_attempt`` does.
    """
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    # The scan hands the map to the sortie plan; the walk to the castle
    # begins under the plan's active step with a fresh nav observation.
    assert post.step(field, mem, None) is None
    assert state['floor_idle_yields'] == 1
    from docich.hanjuku.strategy import orders as _orders
    _plan_region(mem)['active'] = _orders.next_order(mem)['step']
    mem['nav_last'] = {'kind': 'map', 'tick': mem['tick']}
    for i in range(post.SORTIE_FLOOR_IDLE_YIELDS + 3):
        assert post.step(field, mem, None) is None, i
        assert state['floor_idle_yields'] == 1, i
    assert state['floor_yields'] == post.SORTIE_FLOOR_IDLE_YIELDS + 4
    assert state['stage'] == 'await_map'


def test_a_stale_active_step_still_reclaims_the_map():
    """docich#6034: plan.active alone is not proof of motion.

    A step whose cursor stopped moving produces no launches; once the nav
    step goes stale the idle cap must still hand the map back to the scan
    so recall/repair tasks can unblock the source (#5000 guard retained).
    """
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    from docich.hanjuku.strategy import orders as _orders
    _plan_region(mem)['active'] = _orders.next_order(mem)['step']
    mem['nav_last'] = {'kind': 'map', 'tick': mem['tick'] - 60}
    for i in range(post.SORTIE_FLOOR_IDLE_YIELDS):
        assert post.step(field, mem, None) is None, i
    assert post.step(field, mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'
    assert any(r['decision'] == 'post_month_sortie_floor_reclaimed'
               for r in mem['_records'])


def test_task_stages_yield_the_map_to_a_startable_order():
    """docich#4888: the per-general task loop defers between tasks too.

    Once the roster walk ends the scan owns the field through 'process',
    'manifest' and 'locate_reset', which were outside the #4642 deferral, so
    a month spent cycling recalls/locates/repairs never yielded the map.
    Each of those stages only opens the menu or pops the next queued task on
    the field, so pausing there strands no transaction in flight.
    """
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    for stage in ('process', 'manifest', 'locate_reset'):
        state['stage'] = stage
        state['tasks'] = [{'kind': 'recall', 'name': 'ヴィーナス'}]
        state['floor_yields'] = 0
        assert post.step(field, mem, None) is None, stage
        assert state['floor_yields'] == 1, stage
    # The deferral stays bounded inside the task loop as well: a spent cap
    # lets 'process' pick up the next queued task exactly as before.
    state['stage'] = 'process'
    state['floor_yields'] = post.SORTIE_FLOOR_YIELDS
    assert post.step(field, mem, None) == [pad('x')]
    assert state['stage'] == 'task_menu'


def test_process_with_no_tasks_finishes_instead_of_deferring():
    """docich#4888: an empty queue releases the owner, not the sortie window."""
    mem = memory(month_sorties={'scope': [1, '2-6'], 'launches': 0})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'process'
    state['tasks'] = []
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert 'post_month_status' not in _flow(mem)


def test_an_armed_scan_yields_after_the_boss_wave_cap():
    from docich import hanjuku_chart as chart
    mem = memory(chapter=9, captured=list(chart.corridor(9)),
                 month_sorties={'scope': [9, '2-6'], 'launches': 1})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    mem['boss_wave_generals'] = {'カシス': {'step': 'A', 'launched': 1}}
    mem.setdefault('world', {})['garrison'] = {'イデ！': ['どうし', 'ゼウス']}
    mem['boss_cell'] = {'chapter': 9, 'cell': [770, 629], 'tick': 100}
    state['steps'] = post.BOSS_WAVE_SCAN_STEPS
    assert post.step(Screen([], None, '', kind='text'), mem, None) is None
    assert 'post_month_status' not in _flow(mem)
    assert any(r['decision'] == 'post_month_boss_scan_abandoned' for r in mem['_records'])


def test_arm_defers_the_whole_scan_while_boss_waves_are_in_flight():
    from docich import hanjuku_chart as chart
    mem = memory(chapter=9, captured=list(chart.corridor(9)),
                 month_sorties={'scope': [9, '2-6'], 'launches': 1},
                 boss_wave_generals={'カシス': {'step': 'A', 'launched': 1}},
                 world={'garrison': {'イデ！': ['どうし', 'ゼウス']}},
                 boss_cell={'chapter': 9, 'cell': [770, 629], 'tick': 100})
    post.arm(mem)
    assert 'post_month_status' not in _flow(mem)
    mem['boss_wave_generals'] = {}
    post.arm(mem)
    assert _flow(mem)['post_month_status']['stage'] == 'await_map'


def test_active_wave_scan_skip_arms_for_an_unfit_wave_camper():
    from docich import hanjuku_chart as chart
    mem = _persistent_memory('カシス', 'ゼウス', chapter=9,
                             captured=list(chart.corridor(9)),
                             month_sorties={'scope': [9, '2-6'], 'launches': 1},
                             boss_wave_generals={'カシス': {'step': 'A', 'launched': 1}},
                             world={'garrison': {'イデ！': ['どうし', 'ゼウス']}},
                             boss_cell={'chapter': 9, 'cell': [770, 629], 'tick': 100})
    mem['general_statuses']['statuses']['カシス'].update(
        location='camp', castle=None, broken=True, hp=1, max_hp=74)
    post.arm(mem)
    assert 'post_month_status' in _flow(mem)


def test_active_wave_scan_skip_arms_for_an_unlisted_camper():
    from docich import hanjuku_chart as chart
    mem = _persistent_memory('ヘラ', 'ゼウス', chapter=9,
                             captured=list(chart.corridor(9)),
                             month_sorties={'scope': [9, '2-6'], 'launches': 1},
                             boss_wave_generals={'カシス': {'step': 'A', 'launched': 1}},
                             world={'garrison': {'イデ！': ['どうし', 'ゼウス']}},
                             boss_cell={'chapter': 9, 'cell': [770, 629], 'tick': 100})
    mem['general_statuses']['statuses']['ヘラ'].update(
        location='camp', castle=None, broken=False, hp=40, max_hp=40)
    post.arm(mem)
    assert 'post_month_status' in _flow(mem)


def test_map_yields_to_boss_waves_in_flight():
    # A scan that armed before the waves appeared still yields the map: the
    # arm gate below covers the next month, this covers the current one.
    from docich import hanjuku_chart as chart
    mem = memory(chapter=9, captured=list(chart.corridor(9)),
                 month_sorties={'scope': [9, '2-6'], 'launches': 1})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    mem['boss_wave_generals'] = {'カシス': {'step': 'A', 'launched': 1}}
    mem.setdefault('world', {})['garrison'] = {'イデ！': ['どうし', 'ゼウス']}
    mem['boss_cell'] = {'chapter': 9, 'cell': [770, 629], 'tick': 100}
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert state['stage'] == 'await_map'
    assert state['boss_floor_yields'] == 1
    assert any(r['decision'] == 'post_month_boss_floor' for r in mem['_records'])
    state['boss_floor_yields'] = post.SORTIE_FLOOR_YIELDS
    assert post.step(field, mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'


def test_arm_restarts_the_scan_when_the_boss_wave_is_stale():
    """A stale wave's remaining entries must not suppress the rescue scan."""
    from docich import hanjuku_chart as chart
    mem = memory(chapter=9, captured=list(chart.corridor(9)), tick=30000,
                 month_sorties={'scope': [9, '2-6'], 'launches': 1},
                 boss_wave_generals={'カシス': {'step': 'A', 'launched': 1}},
                 world={'garrison': {'イデ！': ['どうし', 'ゼウス']}},
                 boss_cell={'chapter': 9, 'cell': [770, 629], 'tick': 100})
    post.arm(mem)
    assert _flow(mem)['post_month_status']['stage'] == 'await_map'


def test_map_does_not_yield_to_a_stale_boss_wave():
    from docich import hanjuku_chart as chart
    mem = memory(chapter=9, captured=list(chart.corridor(9)), tick=30000,
                 month_sorties={'scope': [9, '2-6'], 'launches': 1},
                 boss_wave_generals={'カシス': {'step': 'A', 'launched': 1}},
                 world={'garrison': {'イデ！': ['どうし', 'ゼウス']}},
                 boss_cell={'chapter': 9, 'cell': [770, 629], 'tick': 100})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == [pad('x')]
    assert 'boss_floor_yields' not in state
    assert state['stage'] == 'open_menu'


def test_individual_statuses_are_read_before_any_repair_or_recall():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    second = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(first, mem, None) == []  # settle highlighted sprite
    assert post.step(first, mem, None) == [pad('a')]
    assert post.step(parse(status('どうし', egg='エラベルエッグ4')), mem, None) == [pad('b')]
    assert post.step(first, mem, None) == [pad('down')]
    assert post.step(second, mem, None) == []
    assert post.step(second, mem, None) == [pad('a')]
    assert post.step(parse(status('ゼウス', egg='こわれている')), mem, None) == [pad('b')]
    assert post.step(second, mem, None) == [pad('down')]
    # Short final roster page is a visible last-page proof.
    assert post.step(second, mem, None) == [pad('b')]
    assert mem['general_statuses']['complete'] is True
    assert list(mem['general_statuses']['statuses']) == ['どうし', 'ゼウス']
    assert state['tasks'] == [{'kind': 'locate', 'name': 'どうし'},
                              {'kind': 'locate', 'name': 'ゼウス'},
                              {'kind': 'repair', 'name': 'ゼウス'}]
    assert state['stage'] == 'process'


def _status_with_location(text):
    c = Canvas()
    c.text(24, 151, text)
    return parse(c.frame())


def test_exact_native_location_lines_remain_distinct():
    for text, expected in [
        ('キャンプしています', 'camp'),
        ('しろのなかにいます', 'castle'),
        ('いまこちらにむかっています', 'march'),
        ('しんぐんちゅうです', 'march'),
    ]:
        assert post._location(_status_with_location(text)) == expected
    assert post._location(_status_with_location('????')) == 'unknown'


def test_roster_triangle_needs_a_unique_fresh_castle_position():
    from docich import hanjuku_chart as chart
    castle, cell = next(iter(chart.castles(1).items()))
    mem = memory(cursor=list(cell), uncertain=False,
                 nav_last={'kind': 'map', 'screen': [63, 53], 'tick': 99})
    with patch.object(post, 'world_markers', return_value=[(60, 50, 66, 56)]):
        result = post._marker(mem, object())
        assert result['castle_candidate'] == castle
        mem['uncertain'] = True
        assert 'castle_candidate' not in post._marker(mem, object())


def test_roster_triangle_uses_sequence_anchor_when_nav_last_is_stale():
    """g1253: a roster walk outlasts the 30-tick nav_last freshness, so the
    army-marker fallback kept losing the castle. The sequence start snapshot
    keeps the same camera valid for the whole pass."""
    from docich import hanjuku_chart as chart
    castle, cell = next(iter(chart.castles(1).items()))
    anchor = {'cell': list(cell), 'screen': [63, 53], 'tick': 60}
    mem = memory(uncertain=False,
                 nav_last={'kind': 'map', 'screen': [63, 53], 'tick': 60},
                 post_month_status={'map_anchor': anchor})
    with patch.object(post, 'world_markers', return_value=[(60, 50, 66, 56)]):
        # nav_last is 40 ticks stale: the snapshot still maps the castle.
        assert post._marker(mem, object())['castle_candidate'] == castle
        # Without the snapshot the same stale read gives no candidate.
        del _flow(mem)['post_month_status']['map_anchor']
        assert 'castle_candidate' not in post._marker(mem, object())


def test_known_garrison_does_not_need_redundant_select():
    mem = memory(garrison={'アルマムーン': ['ゼウス']})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='status', selected='ゼウス')
    assert post.step(parse(status('ゼウス', egg='こわれている')), mem, None) == [pad('b')]
    assert state['statuses']['ゼウス']['castle'] == 'アルマムーン'
    assert state['statuses']['ゼウス']['castle_evidence'] == 'previous_named_roster'


def test_castle_location_is_confirmed_by_native_status_name():
    mem = memory(garrison={'グリン': ['ゼウス']})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}})
    with patch.object(post.map_registration, '_label', return_value='アルマムーン'):
        assert post.step(Screen([], None, '', kind='castle_info'), mem, None) == [pad('b')]
    assert _world(mem)['garrison']['アルマムーン'] == ['ゼウス']
    assert 'ゼウス' not in _world(mem)['garrison']['グリン']


def test_repair_opens_castle_status_even_when_cursor_hides_roof():
    # g1153 2026-11-07 00:29 and g1163 2026-11-09 13:58: after the roster
    # SELECT centred the cursor on the broken general, _roof_under_cursor was
    # False (the cursor brackets covered the roof) and the task finished with
    # repair_source_unconfirmed without ever opening the castle status.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump', job={'kind': 'repair', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle', 'broken': True,
                                     'castle': 'アルマムーン'}})
    # No roof gate: the cursor can hide the roof, and the house FSM verifies
    # the castle by opening ステータス itself.
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('a')]
    assert state['stage'] == 'wait_repair'
    assert _state_flow(mem)['house']['phase'] == 'castle_verify'
    assert _state_flow(mem)['house']['general'] == 'ゼウス'
    assert _state_flow(mem)['house']['source'] == 'アルマムーン'


def test_repair_with_unknown_source_does_not_open_a_castle():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump', job={'kind': 'repair', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle', 'broken': True}})
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['stage'] == 'process'
    assert 'house' not in mem


def test_repair_select_lost_in_roster_resends_select_before_opening():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump', job={'kind': 'repair', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle', 'broken': True,
                                     'castle': 'アルマムーン'}},
                 phase_reads=3)
    still_roster = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(still_roster, mem, None) == [pad('select')]
    assert state['stage'] == 'task_jump'
    assert 'house' not in mem


def test_unknown_status_never_allows_planning_and_releases_the_field():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='status', selected='ゼウス', phase_reads=post.STATUS_RETRIES)
    assert post.step(Screen([], None, '', kind='unknown'), mem, None) == [pad('b')]
    assert state['stage'] == 'blocked'
    # The failed read must not hold the map: record it and hand control back.
    assert post.step(Screen([], None, '', kind='map'), mem, None) is None
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['failed'] == 'status_unreadable'
    assert _flow(mem)['post_month_status_last']['complete'] is False
    assert 'general_statuses' not in mem


def test_scripted_dialogue_releases_the_monthly_owner():
    # g1133 2026-11-06 02:56: the new-partner ceremony arrived while a locate
    # task was navigating. Holding [] at task_menu starved the ordinary A
    # handler and every later observation still read 'task_menu'.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'}, tasks=[])
    dialogue = Screen([], None, 'それでは あたらしい あいぼう を よんでみましょう。',
                      kind='text')
    assert post.step(dialogue, mem, None) is None
    # A menu stage still owns its own map/menu frames.
    assert post.step(Screen([], None, '', kind='main_menu'), mem, None) == []


def test_select_locate_opens_castle_even_when_roof_is_hidden_by_cursor():
    """SELECT's named position is evidence; roof recognition can be occluded."""
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}})
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('a')]
    assert state['stage'] == 'locate_open'
    assert not _world(mem).get('general_location_unknown')
    assert post.step(Screen([], None, '', kind='castle_menu'), mem, None) == []
    assert state['stage'] == 'locate_info'
    menu = Screen([], (40, 184), 'ステータス', kind='castle_menu')
    with patch.object(post, 'menu_to', return_value='here'):
        assert post.step(menu, mem, None) == [pad('a')]
    with patch.object(post.map_registration, '_label', return_value='アルマムーン'):
        assert post.step(Screen([], None, '', kind='castle_menu'), mem, None) == [pad('b')]
    assert state['stage'] == 'process'
    assert _world(mem)['garrison']['アルマムーン'] == ['ゼウス']
    assert state['statuses']['ゼウス']['castle_evidence'] == 'native_castle_name'


def native_castle_panel(name='アルマムーン', residents=('ゼウス',), total=None):
    """The native 城ステータス panel keeps the しゅつげき/ステータス menu drawn."""
    c = Canvas()
    c.text(24, 31, 'しゅつげき')
    c.text(24, 47, 'ステータス')
    c.text(120, 31, name)
    c.text(120 + 8 * len(name), 31, 'じょう')
    c.text(120, 47, 'しゅうにゅう')
    c.text(176, 47, '22')
    c.text(200, 47, 'G')
    c.text(120, 63, 'レベル')
    c.text(176, 63, '1')
    c.text(120, 79, 'しょうぐん')
    c.text(176, 79, str(total if total is not None else len(residents)))
    c.text(200, 79, 'めい')
    for i, resident in enumerate(residents[:4]):
        c.text(144, 95 + i * 16, resident)
    return parse(c.frame())


def locate_batch_state(mem, names, tasks):
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': names[0]},
                 statuses={name: {'location': 'castle'} for name in names},
                 names=list(names), tasks=[{'kind': 'locate', 'name': name} for name in tasks])
    return state


def test_native_status_panel_classified_as_menu_still_confirms_location():
    # g1133 2026-11-06: the panel is classified castle_menu because the menu
    # stays behind it, so a castle_info-only gate never read the castle name
    # and every locate task failed until the retry budget ran out.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}})
    panel = native_castle_panel()
    assert panel.kind == 'castle_menu'
    assert post.step(panel, mem, None) == [pad('b')]
    assert state['stage'] == 'process'
    assert _world(mem)['garrison']['アルマムーン'] == ['ゼウス']
    assert state['statuses']['ゼウス']['castle_evidence'] == 'native_castle_name'
    assert not _world(mem).get('general_location_unknown')


def test_visible_co_residents_are_assigned_and_their_locate_tasks_close():
    names = ['ゼウス', 'ヴィーナス', 'アポロン']
    mem = memory()
    state = locate_batch_state(mem, names, ['ヴィーナス', 'アポロン'])
    assert post.step(native_castle_panel(residents=names), mem, None) == [pad('b')]
    assert _world(mem)['garrison']['アルマムーン'] == names
    assert state['tasks'] == []
    assert state['statuses']['ヴィーナス']['castle'] == 'アルマムーン'
    assert state['statuses']['ヴィーナス']['castle_evidence'] == 'native_castle_status_co_resident'
    assert state['statuses']['アポロン']['castle_evidence'] == 'native_castle_status_co_resident'
    assert any(r['decision'] == 'post_month_co_residents_confirmed'
               and r['observed_metric']['tasks_consumed'] == ['ヴィーナス', 'アポロン']
               for r in mem['_records'])


def test_only_the_visible_page_is_confirmed_when_a_castle_has_five_residents():
    names = ['ゼウス', 'ヴィーナス', 'アポロン', 'ヘラ', 'ミルフィーユ']
    visible = names[:4]
    mem = memory()
    state = locate_batch_state(mem, names, names[1:])
    panel = native_castle_panel(residents=visible, total=5)
    assert post.step(panel, mem, None) == [pad('b')]
    assert _world(mem)['garrison']['アルマムーン'] == visible
    assert state['tasks'] == [{'kind': 'locate', 'name': 'ミルフィーユ'}]
    assert 'castle' not in state['statuses']['ミルフィーユ']


def test_an_unknown_resident_row_is_not_confirmed_or_consumed():
    from docich.hanjuku_font import TextLine, UNKNOWN
    names = ['ゼウス', 'ヴィーナス']
    mem = memory()
    state = locate_batch_state(mem, names, ['ヴィーナス'])
    panel = native_castle_panel(residents=names)
    index = next(i for i, row in enumerate(panel.lines)
                 if row.y == 111 and dict(row.spans()).get(144) == 'ヴィーナス')
    row = panel.lines[index]
    panel.lines[index] = TextLine(row.y, tuple(
        (x, UNKNOWN if x == 144 else ch) for x, ch in row.cells))
    assert post.step(panel, mem, None) == [pad('b')]
    assert _world(mem)['garrison']['アルマムーン'] == ['ゼウス']
    assert state['tasks'] == [{'kind': 'locate', 'name': 'ヴィーナス'}]
    assert 'castle' not in state['statuses']['ヴィーナス']


def test_named_castle_whose_ownership_is_stale_is_remembered_once():
    # g1139 2026-11-07 00:03-00:08: ポワソン took ジュメルズ, the monthly roster
    # read him as しろのなかにいます with the triangle on that castle, but the
    # Y map still listed ジュメルズ as enemy. _assign rejected the measured
    # name, the locate task read the same name from the castle status panel,
    # and still waited out STATUS_RETRIES three times, logging
    # castle_status_not_read (the name had in fact been read each time).
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}})
    panel = native_castle_panel('スペンソニア')
    assert panel.kind == 'castle_menu'
    assert post.step(panel, mem, None) == [pad('b')]
    assert state['stage'] == 'process'
    assert _world(mem)['castle_location_pending']['ゼウス']['castle'] == 'スペンソニア'
    assert state['statuses']['ゼウス']['castle'] == 'スペンソニア'
    assert state['statuses']['ゼウス']['castle_pending'] is True
    # The planner still must not use a castle we do not own yet.
    assert 'スペンソニア' not in _world(mem).get('garrison', {})
    assert _world(mem)['general_location_unknown'] == ['ゼウス']
    assert any(r['decision'] == 'post_month_castle_pending_ownership'
               for r in mem['_records'])
    assert any(r.get('resulting_event') == 'castle_named_unowned'
               for r in mem['_records'])


def test_pending_castle_does_not_queue_another_select_locate():
    pending = {'ゼウス': {'location': 'castle', 'castle': 'スペンソニア',
                          'castle_pending': True}}
    assert post._tasks(pending, ['ゼウス']) == []
    assert post._tasks({'ゼウス': {'location': 'castle'}}, ['ゼウス']) == [
        {'kind': 'locate', 'name': 'ゼウス'}]


def test_pending_castle_is_promoted_once_the_world_map_shows_it_ours():
    mem = memory(captured=['スペンソニア'])
    _world(mem)['castle_location_pending'] = {
        'ゼウス': {'castle': 'スペンソニア', 'chapter': 1, 'tick': 90,
                   'evidence': 'native_castle_name'}}
    _world(mem)['general_location_unknown'] = ['ゼウス']
    post.arm(mem)
    assert _world(mem)['garrison']['スペンソニア'] == ['ゼウス']
    assert _world(mem)['general_location_unknown'] == []
    assert 'ゼウス' not in _world(mem).get('castle_location_pending', {})


def test_roster_triangle_for_a_just_captured_castle_waits_for_ownership():
    mem = memory()
    post.arm(mem)
    _world(mem)['garrison'] = {'アルマムーン': ['どうし']}
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', top_confirmed=True)
    first = parse(roster(names=('どうし',), selected=0))
    mapped = {'source': 'selection_marker', 'castle_candidate': 'スペンソニア',
              'box': [98, 110, 104, 116]}
    with patch.object(post, '_marker', return_value=mapped):
        assert post.step(first, mem, first) == []      # settle the highlight
        assert post.step(first, mem, first) == [pad('a')]
    assert post.step(parse(status('どうし')), mem, None) == [pad('b')]
    row = state['statuses']['どうし']
    assert row['castle'] == 'スペンソニア' and row['castle_pending'] is True
    assert 'スペンソニア' not in _world(mem).get('garrison', {})
    # An older garrison entry is not his observed station any more.
    assert 'どうし' not in _world(mem)['garrison']['アルマムーン']
    assert any(r['decision'] == 'post_month_castle_pending_ownership'
               for r in mem['_records'])


def test_unread_castle_panel_records_the_screen_for_the_next_diagnosis():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}},
                 phase_reads=post.STATUS_RETRIES - 1)
    assert post.step(Screen([], None, 'よめないがめん', kind='castle_menu'),
                     mem, None) == [pad('b')]
    record = next(r for r in mem['_records']
                  if r['decision'] == 'post_month_castle_location_unverified')
    assert record['observed_metric']['text'] == 'よめないがめん'
    assert record['observed_metric']['screen'] == 'castle_menu'


def test_castle_menu_header_cannot_be_mistaken_for_verified_status():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}})
    header = Screen([], None, 'しゅつげきステータス', kind='castle_menu')
    assert post.step(header, mem, None) == []
    assert state['stage'] == 'locate_info'
    assert 'アルマムーン' not in _world(mem).get('garrison', {})


def test_missing_castle_status_retries_same_general_before_advancing():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='locate_info', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}},
                 phase_reads=post.STATUS_RETRIES - 1, locate_retries=0)
    assert post.step(Screen([], None, '', kind='castle_menu'), mem, None) == [pad('b')]
    assert state['stage'] == 'locate_reset'
    assert state['job']['name'] == 'ゼウス'
    assert state['locate_retries'] == 1
    assert not _world(mem).get('general_location_unknown')
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert state['stage'] == 'task_menu'
    assert state['job']['name'] == 'ゼウス'
    # Only after the bounded retry budget is exhausted can an unknown
    # general be excluded from planning; it is never attributed to a castle.
    state.update(stage='locate_info', phase_reads=post.STATUS_RETRIES - 1,
                 locate_retries=post.LOCATE_RETRIES)
    assert post.step(Screen([], None, '', kind='castle_menu'), mem, None) == [pad('b')]
    assert state['stage'] == 'process'
    assert _world(mem)['general_location_unknown'] == ['ゼウス']
    assert 'castle' not in state['statuses']['ゼウス']


def test_select_lost_in_roster_resends_select_before_location_failure():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump', job={'kind': 'locate', 'name': 'ゼウス'},
                 statuses={'ゼウス': {'location': 'castle'}}, phase_reads=3)
    still_roster = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(still_roster, mem, None) == [pad('select')]
    assert state['stage'] == 'task_jump'


def _triangle(c, x, y):
    white, gray, black = (255, 254, 255), (90, 88, 90), (32, 32, 32)
    rows = ((0, (white,) * 7),
            (0, (gray,) + (white,) * 5 + (gray,)),
            (0, (gray,) * 2 + (white,) * 3 + (gray,) * 2),
            (0, (black,) + (gray,) * 2 + (white,) + (gray,) * 2 + (black,)),
            (1, (black,) + (gray,) * 3 + (black,)),
            (2, (black,) + (gray,) + (black,)),
            (3, (black,)))
    for row, (offset, colours) in enumerate(rows):
        for col, colour in enumerate(colours):
            c.put(x + offset + col, y + row, colour)


def _roster_map(target="キカンドン", *, flags=True):
    from docich import hanjuku_chart as chart
    c = Canvas()
    if flags:
        for x, y in chart.castles(1).values():
            fx, fy = round(x / 8 + 17), round(y / 8 + 30)
            for dy in range(4):
                for dx in range(6):
                    c.put(fx + dx, fy + dy, (230, 56, 90))
    x, y = chart.castles(1)[target]
    cx, cy = round(x / 8 + 17) + 2, round(y / 8 + 30) + 1
    box = (cx - 3, cy - 6, cx + 3, cy)
    _triangle(c, box[0], box[1])
    # A red Y-view army marker elsewhere must never become the selection.
    for dy in range(6):
        for dx in range(7):
            c.put(30 + dx, 30 + dy, (255, 24, 0))
    return c.frame(), box



def test_roster_waits_for_transient_marker_then_records_castle_without_select():
    mem = memory(captured=['キカンドン'])
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし',), selected=0))
    frame, _ = _roster_map()
    mapped = {'source': 'selection_marker', 'castle_candidate': 'キカンドン',
              'box': [98, 110, 104, 116]}
    with patch.object(post, '_marker', side_effect=[None, mapped]):
        assert post.step(first, mem, frame) == []  # settle highlight
        assert post.step(first, mem, frame) == []  # triangle temporarily missing
        assert post.step(first, mem, frame) == [pad('a')]  # candidate recovered
    assert state['stage'] == 'status'
    assert post.step(parse(status('どうし')), mem, None) == [pad('b')]
    assert state['statuses']['どうし']['castle'] == 'キカンドン'
    assert state['statuses']['どうし']['castle_evidence'] == 'roster_triangle'
    assert _world(mem)['garrison']['キカンドン'] == ['どうし']
    assert state['tasks'] == []


def test_roster_triangle_assignment_continues_a_move_stopped_in_transit():
    mem = memory(captured=['アルマムーン', 'ナキューメラ', 'カストーラ'], tick=5000)
    step = 'A:move:M1'
    _world(mem)['sorties'] = {step: {'general': 'マカデミア', 'target': 'カストーラ',
                                     'status': 'en_route', 'source': 'アルマムーン',
                                     'tick': 4900, 'purpose': 'move'}}
    _plan_region(mem)['orders'] = {step: 'launched'}

    assert post._assign(mem, 'マカデミア', 'ナキューメラ', evidence='roster_triangle') is True

    sortie = _world(mem)['sorties'][step]
    assert sortie['status'] == 'arrived'
    assert sortie['target'] == 'ナキューメラ'
    assert sortie['transit_to'] == 'カストーラ'
    assert _plan_region(mem)['source_override'][step] == 'ナキューメラ'
    assert _plan_region(mem)['orders'][step] == 'pending'
    assert any(r['decision'] == 'sortie_transit_continue' for r in mem['_records'])


def test_roster_marker_missing_is_bounded_and_never_guesses_a_castle():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし',), selected=0))
    frame, _ = _roster_map(flags=False)
    with patch.object(post, '_marker', return_value=None) as marker:
        assert post.step(first, mem, frame) == []  # highlight
        for _ in range(post.MARKER_RETRIES - 1):
            assert post.step(first, mem, frame) == []
        assert post.step(first, mem, frame) == [pad('a')]
        assert marker.call_count == post.MARKER_RETRIES
    assert state['markers']['どうし'] is None
    assert post.step(parse(status('どうし')), mem, None) == [pad('b')]
    assert 'castle' not in state['statuses']['どうし']


def test_roster_marker_without_flag_gets_another_observation():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし',), selected=0))
    frame, _ = _roster_map(flags=False)
    with patch.object(post, '_marker', return_value={'source': 'selection_marker',
                                                     'box': [20, 20, 26, 26]}):
        assert post.step(first, mem, frame) == []
        assert post.step(first, mem, frame) == []  # marker seen, castle not mapped
    assert state['stage'] == 'roster'


def test_measured_selection_triangle_overrides_the_red_army_marker():
    frame, box = _roster_map()
    result = post._marker(memory(chapter=1), frame)
    assert result["source"] == "selection_marker"
    assert tuple(result["box"]) == box
    assert result["castle_candidate"] == "キカンドン"



def test_selection_triangle_accepts_neutral_palette_brightness_drift_only():
    from docich.hanjuku.os_layer import readers
    palette = {
        readers.GENERAL_MARKER_WHITE: (236, 235, 236),
        readers.GENERAL_MARKER_GRAY: (106, 105, 107),
        readers.GENERAL_MARKER_BLACK: (48, 47, 49),
    }
    c = Canvas()
    for dx, dy, colour in readers._GENERAL_MARKER_PATTERN:
        c.put(55 + dx, 62 + dy, palette[colour])
    assert readers.selection_marker(c.frame())['box'] == (55, 62, 61, 68)

    # A tinted/coloured shape is not the white-grey selected-general marker.
    coloured = Canvas()
    for dx, dy, colour in readers._GENERAL_MARKER_PATTERN:
        r, g, b = palette[colour]
        coloured.put(55 + dx, 62 + dy, (min(r + 50, 255), g, b))
    assert readers.selection_marker(coloured.frame()) is None


def test_selection_triangle_without_castle_flags_has_no_candidate():
    frame, box = _roster_map(flags=False)
    result = post._marker(memory(chapter=1), frame)
    assert result["source"] == "selection_marker"
    assert tuple(result["box"]) == box
    assert "castle_candidate" not in result
    assert result["icons_seen"] == 0



def _known_status(name):
    return {'general': name, 'location': 'castle', 'castle': 'アルマムーン',
            'broken': False, 'hp': 50, 'max_hp': 50, 'egg': 'エラベルエッグ',
            'uses': 4}


def _persistent_memory(*names, month='1-7', **changes):
    cache = {'scope': [1, '1-6'], 'identity': None, 'complete': True,
             'statuses': {name: _known_status(name) for name in names},
             'dirty': {}, 'pending_joins': []}
    return memory(month=month, general_statuses=cache,
                  garrison={'アルマムーン': list(names)}, **changes)


def test_unchanged_general_status_survives_many_months_without_opening_menu():
    mem = _persistent_memory('どうし', 'ゼウス', month='7-9')
    mem['general_statuses']['tick'] = 1
    mem['country_general_count'] = {'scope': [1, '7-9'], 'identity': None,
                                    'count': 2}
    post.arm(mem)
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['result'] == 'unchanged_cached'
    assert _flow(mem)['post_month_status_last']['scope'] == [1, '7-9']
    assert mem['general_statuses']['statuses']['ゼウス']['castle'] == 'アルマムーン'


def test_only_event_dirty_general_opens_status_on_roster():
    mem = _persistent_memory('どうし', 'ゼウス')
    receipts.dirty_status(mem, ['ゼウス'], fields=('location',))
    assert mem['general_statuses']['dirty'] == {'ゼウス': ['location']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    second = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(first, mem, None) == [pad('down')]
    assert state['names'] == ['どうし']
    assert post.step(second, mem, None) == []
    assert post.step(second, mem, None) == [pad('a')]
    assert post.step(parse(status('ゼウス')), mem, None) == [pad('b')]
    assert state['dirty'] == []
    assert post.step(second, mem, None) == [pad('down')]
    assert post.step(second, mem, None) == [pad('b')]
    assert list(mem['general_statuses']['statuses']) == ['どうし', 'ゼウス']
    assert mem['general_statuses']['dirty'] == {}
    assert mem['general_statuses']['statuses']['どうし']['hp'] == 50


def test_joined_general_gets_only_new_individual_status_read():
    mem = _persistent_memory('どうし')
    assert receipts.record_join(mem, 'ゼウス') is False  # no historical roster receipt
    assert mem['general_statuses']['pending_joins'] == ['ゼウス']
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    second = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(first, mem, None) == [pad('down')]
    assert post.step(second, mem, None) == []
    assert post.step(second, mem, None) == [pad('a')]


def event_dialogue_frame():
    """The measured 59年1月 あけまつ greeting: a green bottom panel, no cursor.

    g1133 2026-11-06 02:57: 「おめでとうございます! あたらしい ぼん くれ
    しょうがつ」. It classifies as phase 'dialogue' and parses as kind 'text',
    exactly like the live frame the monthly state check held for 21 minutes.
    """
    from test_hanjuku_chart_bot import Canvas, GREEN
    canvas = Canvas((0, 0, 0))
    canvas.rgb[144 * 256 * 3:] = bytes(GREEN) * (256 * 80)
    canvas.text(48, 15, '59ねん 1のつき 99936')
    canvas.text(24, 151, 'おめでとうございます!')
    canvas.text(24, 167, 'あたらしい ぼん くれ しょうがつ')
    return canvas.frame()


def test_task_menu_releases_month_event_dialogue_instead_of_holding_input():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'},
                 steps=0)
    screen = parse(event_dialogue_frame())
    assert screen.kind == 'text'
    assert post.step(screen, mem, None) is None
    # A scene this owner never claimed must not consume its observation budget.
    assert state['steps'] == 0
    assert _flow(mem)['post_month_status'] is state
    # The same flow resumes the task menu on the map after the scene ends.
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == []
    assert post.step(field, mem, None) == []
    assert post.step(field, mem, None) == [pad('x')]


def test_task_menu_still_owns_the_roster_text_panel():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'})
    roster_screen = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    assert roster_screen.kind == 'text'
    assert post.step(roster_screen, mem, None) == [pad('down')]
    assert state['stage'] == 'task_select'


def test_task_menu_open_failure_releases_the_field():
    # docich#6340: the task menu used the same bounded X retries as open_menu,
    # but had no terminal branch after they were spent. A map whose menu never
    # opened therefore held the month with [] forever.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'},
                 tasks=[], steps=0, open_tries=post.OPEN_MENU_TRIES,
                 phase_reads=post.OPEN_MENU_GIVEUP_READS)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['failed'] == 'menu_never_opened'
    assert mem['post_month_open_failures'] == 1
    giveups = [r for r in mem['_records'] if r['decision'] == 'post_month_open_giveup']
    assert len(giveups) == 1
    assert giveups[0]['observed_metric']['stage'] == 'task_menu'


def test_blocked_status_releases_the_field_instead_of_holding_it():
    scene = parse(event_dialogue_frame())
    field = Screen([], None, '', kind='map')
    for frame in (scene, field):
        mem = memory()
        post.arm(mem)
        _flow(mem)['post_month_status'].update(stage='blocked', failure='observation_budget')
        assert post.step(frame, mem, None) is None
        assert 'post_month_status' not in _flow(mem)
        last = _flow(mem)['post_month_status_last']
        assert last['failed'] == 'observation_budget'
        assert last['complete'] is False


def test_observation_budget_failure_releases_the_map_on_the_next_observation():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='process', steps=post.MAX_STEPS + 1, tasks=[])
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == []
    assert state['stage'] == 'blocked'
    assert state['failure'] == 'observation_budget'
    assert post.step(field, mem, None) is None
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['failed'] == 'observation_budget'


def test_month_event_dialogue_is_advanced_while_post_month_tasks_wait():
    from docich.hanjuku_bot import classify, decide
    frame = event_dialogue_frame()
    assert classify(frame) == 'dialogue'
    mem = memory()
    post.arm(mem)
    _flow(mem)['post_month_status'].update(stage='task_menu',
                                    job={'kind': 'locate', 'name': 'ゼウス'},
                                    steps=0)
    actions, updated = decide(frame, {'policy': mem})
    assert actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}]
    assert _flow(updated['policy'])['post_month_status']['stage'] == 'task_menu'


def test_defeated_missing_general_pruned_only_after_full_roster_walk():
    mem = _persistent_memory('どうし', 'ゼウス')
    receipts.defeated(mem, 'ゼウス')
    assert 'ゼウス' in mem['general_statuses']['statuses']
    assert mem['general_statuses']['suspected_departures'] == ['ゼウス']
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    only = parse(roster(names=('どうし',), selected=0))
    assert post.step(only, mem, None) == [pad('down')]
    assert 'ゼウス' in _world(mem)['garrison']['アルマムーン']
    assert post.step(only, mem, None) == [pad('b')]
    assert 'ゼウス' not in mem['general_statuses']['statuses']
    assert 'ゼウス' not in _world(mem)['garrison']['アルマムーン']


def test_old_run_identity_never_reuses_cached_status():
    mem = _persistent_memory('どうし')
    mem['_run_identity'] = {'game': 'hanjuku-hero', 'runtime_id': 'new-run',
                            'generation': 2, 'lease_id': 'new-lease'}
    post.arm(mem)
    assert _flow(mem)['post_month_status']['statuses'] == {}
    assert _flow(mem)['post_month_status']['stage'] == 'await_map'


def test_scrolled_roster_cannot_discard_unseen_cached_general():
    mem = _persistent_memory('どうし', 'ゼウス')
    receipts.defeated(mem, 'どうし')
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    # The selector starts on the list's tail, so failure to see どうし
    # has not established departure. Rewind before comparing membership.
    tail = parse(roster(names=('ゼウス',), selected=0))
    assert post.step(tail, mem, None) == [pad('up')]
    assert 'どうし' in mem['general_statuses']['statuses']
    assert 'どうし' in _world(mem)['garrison']['アルマムーン']
    assert not state.get('top_confirmed')


def test_existing_defeat_verification_also_purges_persistent_status_and_garrison():
    from test_hanjuku_survey_cache import completed, IDENTITY
    mem = completed()
    mem['general_statuses'] = {
        'scope': [1, '1-6'], 'identity': dict(IDENTITY), 'complete': True,
        'statuses': {name: _known_status(name) for name in ('どうし', 'ゼウス')},
        'dirty': {}}
    receipts.defeated(mem, 'ゼウス')
    assert 'ゼウス' in mem['general_statuses']['statuses']
    assert receipts.forget_defeated(mem, 'ゼウス')
    assert 'ゼウス' not in mem['general_statuses']['statuses']
    assert 'ゼウス' not in _world(mem)['garrison']['アルマムーン']
    assert 'ゼウス' not in mem['house_eggs']


def test_independent_repair_status_updates_only_persistent_egg_and_hp_fields():
    mem = _persistent_memory('ゼウス')
    mem['general_statuses']['statuses']['ゼウス']['broken'] = True
    receipts.dirty_status(mem, ['ゼウス'], fields=('egg', 'hp', 'location'))
    info = {'general': 'ゼウス', 'broken': False, 'egg': 'エラベルエッグ',
            'uses': 4, 'hp': 38, 'max_hp': 50, 'location': 'field',
            'location_observed': True}
    receipts.status_observed(mem, info)
    cache = mem['general_statuses']
    assert cache['statuses']['ゼウス']['broken'] is False
    assert cache['statuses']['ゼウス']['hp'] == 38
    assert cache['dirty'] == {'ゼウス': ['location']}
    assert cache['statuses']['ゼウス']['location'] == 'unknown'
    assert 'castle' not in cache['statuses']['ゼウス']
    assert 'ゼウス' not in _world(mem)['garrison']['アルマムーン']


def test_boss_adjacent_camp_is_not_a_monthly_recall_task():
    # #3505 / g1133: ボス城直前で野営した将軍が月次帰還で戻され、ボス戦が
    # 成立しなかった。marker_castle が MAP_CASTLE_TOLERANCE 内でボス城に
    # 対応づけた castle_candidate を持つ野営は帰還タスクから除外する。
    statuses = {
        'バーミセリ': {'location': 'camp',
                     'marker': {'castle_candidate': 'ボス'}},
        'ヘーゼル': {'location': 'camp',
                   'marker': {'castle_candidate': 'けっかい'}},   # 1面ボス城名
        'ナストリーニ': {'location': 'camp',
                      'marker': {'castle_candidate': 'ダーラント'}},
        'デーメーテール': {'location': 'camp'},                  # marker 無し
        'カバルッサ': {'location': 'camp', 'marker': {}},         # candidate 無し
    }
    assert post._tasks(statuses, list(statuses)) == [
        {'kind': 'recall', 'name': 'ナストリーニ'},
        {'kind': 'recall', 'name': 'デーメーテール'},
        {'kind': 'recall', 'name': 'カバルッサ'}]


def test_broken_boss_adjacent_camp_is_recalled_for_repair():
    # 実測 g1153 2026-11-07: ヴィーナス HP3/82・卵こわれ・けっかい野営。
    # 卵こわれは修理タスクの合図だが、修理は在城確認後のタスクでしか始まらない。
    # ボス至近というだけで月次帰還から除外すると野営に固定される。
    statuses = {
        'ヴィーナス': {
            'location': 'camp', 'broken': True, 'hp': 3, 'max_hp': 82,
            'marker': {'castle_candidate': 'けっかい'}},
        'デーメーテール': {
            'location': 'camp', 'broken': False, 'hp': 49, 'max_hp': 49,
            'marker': {'castle_candidate': 'ボス'}},
    }
    # 無傷のデーメーテールは除外で座り続けるのではなく、いどうでボスへ
    # 再移動するタスクになる（docich#3505 の boss_move）。
    assert post._tasks(statuses, list(statuses)) == [
        {'kind': 'recall', 'name': 'ヴィーナス'},
        {'kind': 'boss_move', 'name': 'デーメーテール'}]


def test_arm_recalls_a_broken_boss_camp_without_exempting_it():
    # 月次 arm はキャッシュ済みでも、こわれたボス至近野営を帰還タスクへ戻し、
    # その将軍を除外月数へ数えない（翌月以降も帰還対象のまま）。
    mem = memory(month='2-12')
    mem['general_statuses'] = {
        'scope': [1, '2-12'], 'complete': True, 'dirty': {},
        'identity': receipts.run_identity(mem.get('_run_identity')),
        'statuses': {'ヴィーナス': {
            'location': 'camp', 'broken': True, 'hp': 3, 'max_hp': 82,
            'marker': {'castle_candidate': 'けっかい'}}}}
    post.arm(mem)
    assert _flow(mem)['post_month_status']['tasks'] == [
        {'kind': 'recall', 'name': 'ヴィーナス'}]
    assert 'boss_camp_exempt' not in mem


def test_recall_task_starts_the_named_return_on_the_selected_camp(monkeypatch):
    # 月次の queue から実際の帰還シーケンス（recall state と wait_recall）へ入る。
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump',
                 job={'kind': 'recall', 'name': 'ヴィーナス'},
                 statuses={'ヴィーナス': {'location': 'camp', 'broken': True}})
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(150, 100))
    monkeypatch.setattr(post, 'own_camps',
                        lambda _frame: [{'target': [150, 100], 'kind': 'tent'}])
    monkeypatch.setattr(post.recall_flow, 'camp_recall_step',
                        lambda _screen, _mem, _frame: [pad('a')])
    assert post.step(screen, mem, object()) == [pad('a')]
    assert _flow(mem)['recall']['general'] == 'ヴィーナス'
    assert _flow(mem)['recall']['fort_actor'] == 'ヴィーナス'
    assert _flow(mem)['recall']['tent_seen'] is True
    assert _flow(mem)['recall']['stage'] == 'to_camp'
    assert state['stage'] == 'wait_recall'


def test_recall_task_seeds_the_tent_body_cell_for_the_flag_retry(monkeypatch):
    # docich#4901: a task recall without camp_body can never arm the
    # flag->body retry, so a tent whose flag cell does not open the menu
    # loops camp_menu_not_opened until it aborts (ch10 v1317).
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump',
                 job={'kind': 'recall', 'name': 'ヴィーナス'},
                 statuses={'ヴィーナス': {'location': 'camp', 'broken': True}})
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(150, 100))
    monkeypatch.setattr(post, 'own_camps',
                        lambda _frame: [{'target': [150, 100], 'kind': 'tent'}])
    monkeypatch.setattr(post, 'camp_body_target',
                        lambda _frame, _t: [160, 110])
    monkeypatch.setattr(post.recall_flow, 'camp_recall_step',
                        lambda _screen, _mem, _frame: [pad('a')])
    assert post.step(screen, mem, object()) == [pad('a')]
    assert _flow(mem)['recall']['camp_body'] == [160, 110]


def test_wait_recall_releases_a_scene_covered_yes_no():
    """docich#6643: 帰還待ちが月イチ確認画面を無入力で占有しない。

    ch11 23-4 のボスフェーズでは、送信済み帰還を月初場面が覆った後の
    yes_no を WAIT_RECALL が [] で握り続け、no_input_fallback まで約2.5分
    止まった。recall 側は場面を「normal owner」へ返すため None を返す。
    月次側もその None を透過し、prompts.yes_no_step へ渡す。
    """
    mem = memory(month='2-12')
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='wait_recall',
                 job={'kind': 'recall', 'name': 'シェーブル'})
    _flow(mem)['recall'] = {'stage': 'await_dispatch', 'scene_covered': True,
                            'general': 'シェーブル', 'steps': 0}
    prompt = Screen([], None, 'うむッ! いかんッ!', kind='yes_no')
    assert post.step(prompt, mem, object()) is None


def test_boss_adjacent_camp_exemption_expires_into_a_recall():
    # docich#3659: ボス城至近の野営除外に期限を設ける。除外が
    # BOSS_CAMP_EXEMPT_MONTHS か月連続した野営は、翌月の月次処理で
    # 帰還タスクへ戻され、将軍が野営に固定されないことを保証する。
    statuses = {'ゼウス': {'location': 'camp',
                        'marker': {'castle_candidate': 'けっかい'}}}
    mem = memory()
    mem['general_statuses'] = {
        'scope': [1, '1-6'], 'complete': True, 'dirty': {},
        'identity': receipts.run_identity(mem.get('_run_identity')),
        'statuses': {name: dict(row) for name, row in statuses.items()}}
    # 除外上限までの各月では帰還タスクを積まず、除外月数だけを進める。
    for month in range(2, post.BOSS_CAMP_EXEMPT_MONTHS + 2):
        mem['month'] = f'{month}-1'
        _flow(mem).pop('post_month_status', None)
        post.arm(mem)
        # タスク無しの月は cached の早期復帰で owner が残らない。
        assert 'post_month_status' not in _flow(mem), _flow(mem)['post_month_status']
        assert mem['boss_camp_exempt'] == {'ゼウス': month - 1}
    # 上限を超えた月では帰還タスクへ戻る（複数月を跨ぐ到達性）。
    mem['month'] = f'{post.BOSS_CAMP_EXEMPT_MONTHS + 2}-1'
    _flow(mem).pop('post_month_status', None)
    post.arm(mem)
    assert _flow(mem)['post_month_status']['tasks'] == [
        {'kind': 'recall', 'name': 'ゼウス'}]
    assert mem['boss_camp_exempt'] == {
        'ゼウス': post.BOSS_CAMP_EXEMPT_MONTHS + 1}


def test_boss_adjacent_camp_exemption_resets_when_the_camp_resolves():
    # 野営が解消（在城・行軍・帰還済み）した将軍の除外月数は次の月替わりで
    # 破棄され、再びボス城至近で野営しても月数は 1 から数え直す。
    mem = memory()
    mem['general_statuses'] = {
        'scope': [1, '1-6'], 'complete': True, 'dirty': {},
        'identity': receipts.run_identity(mem.get('_run_identity')),
        'statuses': {'ゼウス': {'location': 'camp',
                             'marker': {'castle_candidate': 'けっかい'}}}}
    mem['month'] = '2-1'
    post.arm(mem)
    assert mem['boss_camp_exempt'] == {'ゼウス': 1}
    _flow(mem).pop('post_month_status', None)
    mem['general_statuses']['statuses'] = {
        'ゼウス': {'location': 'castle', 'castle': 'アルマムーン'}}
    mem['month'] = '3-1'
    post.arm(mem)
    assert 'boss_camp_exempt' not in mem
    _flow(mem).pop('post_month_status', None)
    mem['general_statuses']['statuses'] = {
        'ゼウス': {'location': 'camp',
                  'marker': {'castle_candidate': 'けっかい'}}}
    mem['month'] = '4-1'
    post.arm(mem)
    assert mem['boss_camp_exempt'] == {'ゼウス': 1}


def _castle_menu_with_hand():
    # Live 2026-11-06 g1139 48-10: the しゅつげき/ステータス box stayed open on
    # the map with the hand on しゅつげき while the overlay read
    # 「月越し後の確認: task_menu」 and no input was sent.
    return Screen([], (120, 112), 'しゅつげき ステータス', kind='castle_menu')


def test_task_menu_backs_out_of_a_stray_castle_menu():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'}, steps=0)
    assert post.step(_castle_menu_with_hand(), mem, None) == [pad('b')]
    # The owner keeps the stage: the map after the B resumes the X menu.
    assert state['stage'] == 'task_menu'


def test_open_menu_backs_out_of_a_stray_castle_menu():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', steps=0)
    assert post.step(_castle_menu_with_hand(), mem, None) == [pad('b')]


def test_blocked_status_closes_a_stray_castle_menu_before_releasing():
    mem = memory()
    post.arm(mem)
    _flow(mem)['post_month_status'].update(stage='blocked', failure='roster_end_unconfirmed')
    assert post.step(_castle_menu_with_hand(), mem, None) == [pad('b')]
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['failed'] == 'roster_end_unconfirmed'
    # The next field observation belongs to the ordinary planner.
    assert post.step(Screen([], None, '', kind='map'), mem, None) is None


def test_stray_menu_backout_yields_to_an_active_sortie_order():
    # docich#6386: order_start後、target pickerで sortie_attempt が立つ前の
    # castle/list menu を月次処理がBで閉じると出撃が中断する。
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'}, steps=0)
    _plan_region(mem)['active'] = '4-B1'
    assert post.step(_castle_menu_with_hand(), mem, None) is None
    assert state['stage'] == 'task_menu'


def test_empty_process_finishes_before_a_boss_dispatch_yield():
    # Live g1659 2026-12-16 17:34 JST: the scan completed with no tasks, but
    # the boss-dispatch yield consumed every following map frame.  The owner
    # therefore never reached this release and stayed alive to close the
    # sortie castle menu.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='process', tasks=[], complete=True)
    assert post.step(Screen([], None, '', kind='map'), mem, None,
                     boss_dispatch=True) == []
    assert 'post_month_status' not in _flow(mem)
    assert any(r['decision'] == 'post_month_sequence_finished' for r in mem['_records'])


def test_process_does_not_close_an_active_sortie_castle_menu():
    # The same g1659 loop: process had no work left, yet every deploy-owned
    # グリン castle_menu was backed out before the map release could run.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='process', tasks=[], steps=0)
    _plan_region(mem)['active'] = 'A:add9c9b9:Mce15c8'
    assert post.step(_castle_menu_with_hand(), mem, None) is None
    assert state['stage'] == 'process'
    _plan_region(mem).pop('active', None)
    assert post.step(_castle_menu_with_hand(), mem, None) == [pad('b')]


def test_stray_menu_back_out_is_bounded():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'}, steps=0)
    outs = [post.step(_castle_menu_with_hand(), mem, None) for _ in range(post.STRAY_MENU_BACKOUTS + 4)]
    assert outs[0] == [pad('b')]
    assert outs.count([pad('b')]) == post.STRAY_MENU_BACKOUTS
    assert outs[-1] == []    # past the bound the generic no-input fallback owns it


def _battle_result_interrupt(mem, ally='ゼウス', *, away=1):
    from docich.hanjuku.flows import battle as battle_flow
    mem['battle'] = {
        'ally': ally, 'enemy': 'ミント', 'ally_hp': 40, 'enemy_hp': 0,
        'away': away, 'cards_used': [], 'card_consumption_complete': True,
        'step': None, 'castle': None, 'side': None,
    }
    battle_flow.battle_end(mem, 'map')


def test_battle_result_reopens_interrupted_monthly_roster_instead_of_planning():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='status', selected='ゼウス', names=['どうし'],
                 top_confirmed=True, list_moves=2, phase_reads=5,
                 statuses={'ゼウス': _known_status('ゼウス')},
                 markers={'ゼウス': {'castle_candidate': 'アルマムーン'}})
    _battle_result_interrupt(mem)
    assert 'battle' not in mem
    assert state['stage'] == 'await_map'
    assert state['names'] == [] and not state.get('top_confirmed')
    assert 'ゼウス' in state['dirty']
    assert state['statuses']['ゼウス']['castle'] == 'アルマムーン'
    assert not state.get('markers')
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'
    assert 'post_month_status' in _flow(mem)
    assert not _plan_region(mem).get('chart_plan')
    assert any(r['decision'] == 'post_month_battle_resume'
               and r['observed_metric']['previous_stage'] == 'status'
               for r in mem['_records'])


def test_battle_result_reopens_same_monthly_named_task_without_losing_queue():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    job = {'kind': 'locate', 'name': 'ゼウス'}
    remaining = [{'kind': 'repair', 'name': 'どうし'}]
    state.update(stage='task_jump', job=job, tasks=remaining, steps=19,
                 phase_reads=8)
    _battle_result_interrupt(mem, ally='アテナ')
    assert state['stage'] == 'task_menu'
    assert state['job'] == job
    assert state['tasks'] == remaining
    assert state['steps'] == 0
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert 'post_month_status' in _flow(mem)


def test_battle_result_retries_a_blocked_monthly_status_read_instead_of_idle_hold():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='blocked', failure='status_unreadable', steps=post.MAX_STEPS + 1,
                 names=['どうし'], top_confirmed=True)
    _battle_result_interrupt(mem)
    assert state['stage'] == 'await_map'
    assert state['steps'] == 0
    assert 'failure' not in state
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]


def test_unfinished_battle_does_not_rewind_monthly_status():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=['どうし'], top_confirmed=True)
    _battle_result_interrupt(mem, away=0)
    assert 'battle' in mem
    assert state['stage'] == 'roster'
    assert state['names'] == ['どうし']
    assert not any(r['decision'] == 'post_month_battle_resume'
                   for r in mem['_records'])


def test_replacement_battle_panel_does_not_rewind_monthly_status():
    from docich.hanjuku.flows import battle as battle_flow
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=['どうし'], top_confirmed=True)
    mem['battle'] = {
        'ally': 'ゼウス', 'enemy': 'ミント', 'ally_hp': 40, 'enemy_hp': 0,
        'away': 1, 'cards_used': [], 'card_consumption_complete': True,
        'step': None, 'castle': None, 'side': None,
    }
    battle_flow.battle_end(mem, 'battle', panel_changed=True)
    assert 'battle' not in mem
    assert state['stage'] == 'roster'
    assert state['names'] == ['どうし']
    assert not any(r['decision'] == 'post_month_battle_resume'
                   for r in mem['_records'])


def test_battle_result_preserves_live_monthly_repair_owner():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='wait_repair', job={'kind': 'repair', 'name': 'ゼウス'},
                 tasks=[{'kind': 'locate', 'name': 'どうし'}])
    _battle_result_interrupt(mem, ally='アテナ')
    assert state['stage'] == 'wait_repair'
    assert state['job']['name'] == 'ゼウス'
    assert len(state['tasks']) == 1


def test_battle_resume_is_scoped_to_active_month_and_chapter():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'status'
    mem['month'] = '2-7'
    post.resume_after_battle(mem, {'ally': 'ゼウス'})
    assert state['stage'] == 'status'
    assert not any(r['decision'] == 'post_month_battle_resume'
                   for r in mem['_records'])


def test_battle_result_closes_old_roster_before_reopening_monthly_scan():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=['どうし'], top_confirmed=True)
    _battle_result_interrupt(mem, ally='ゼウス')
    assert state['stage'] == 'await_map'
    old_roster = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    assert post.step(old_roster, mem, None) == [pad('b')]
    assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
    assert state['stage'] == 'open_menu'


EIGHT_GENERALS = ('どうし', 'ゼウス', 'ヴィーナス', 'ココット', 'アマンディーヌ',
                  'リースリング', 'ビシソワーズ', 'マカデミア')


def _full_walk_state(mem, visited):
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=list(visited),
                 statuses={name: _known_status(name) for name in EIGHT_GENERALS},
                 dirty=[], markers={}, top_confirmed=True,
                 list_moves=len(visited))
    return state


def test_full_page_roster_without_wrap_completes_via_end_stall():
    # g1147 2026-11-07 1-8: an 8-name roster fills the visible page, so the
    # short-page end proof never applies. Live 299x224 frames never satisfy
    # the 256x224 scroll-end pixels, and down on the last row does not wrap.
    # The walk had read all 8 yet failed roster_end_unconfirmed after 13
    # identical downs. A short stall on the visible last row of a full walk
    # is now an end proof when the membership proof passes.
    mem = memory()
    post.arm(mem)
    state = _full_walk_state(mem, EIGHT_GENERALS[:7])
    last = parse(roster(names=EIGHT_GENERALS, selected=7))
    assert last.kind == 'text'
    assert post.step(last, mem, None) == [pad('down')]  # cached 8th joins
    assert state['names'] == list(EIGHT_GENERALS)
    assert post.step(last, mem, None) == [pad('down')]
    assert state['end_stall'] == 1
    assert post.step(last, mem, None) == [pad('down')]
    assert state['end_stall'] == 2
    assert post.step(last, mem, None) == [pad('b')]
    assert 'end_stall' not in state
    assert mem['general_statuses']['complete'] is True
    assert list(mem['general_statuses']['statuses']) == list(EIGHT_GENERALS)
    assert state['stage'] == 'process'
    assert not any(r['decision'] == 'post_month_status_unverified'
                   for r in mem['_records'])


def test_end_stall_resets_when_selection_moves():
    mem = memory()
    post.arm(mem)
    state = _full_walk_state(mem, EIGHT_GENERALS)
    last = parse(roster(names=EIGHT_GENERALS, selected=7))
    mid = parse(roster(names=EIGHT_GENERALS, selected=5))
    assert post.step(last, mem, None) == [pad('down')]
    assert state['end_stall'] == 1
    assert post.step(last, mem, None) == [pad('down')]
    assert state['end_stall'] == 2
    # Moving off the last row drops the stall count instead of completing.
    assert post.step(mid, mem, None) == [pad('down')]
    assert 'end_stall' not in state
    assert post.step(last, mem, None) == [pad('down')]
    assert state['end_stall'] == 1
    assert post.step(last, mem, None) == [pad('down')]
    assert state['end_stall'] == 2
    assert post.step(last, mem, None) == [pad('b')]
    assert mem['general_statuses']['complete'] is True


def test_end_stall_never_completes_a_partial_walk():
    mem = memory()
    post.arm(mem)
    state = _full_walk_state(mem, EIGHT_GENERALS[:3])
    last = parse(roster(names=EIGHT_GENERALS, selected=7))
    outs = [post.step(last, mem, None) for _ in range(post.STATUS_RETRIES + 2)]
    assert state['failure'] == 'roster_end_unconfirmed'
    assert [pad('b')] in outs
    # The blocked owner then releases the field (v505): the failure is kept
    # in post_month_status_last without writing anything verified.
    assert post.step(last, mem, None) is None
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['failed'] == 'roster_end_unconfirmed'
    assert 'general_statuses' not in mem
    assert not any(r['decision'] == 'post_month_general_departed'
                   for r in mem['_records'])
    unverified = [r for r in mem['_records']
                  if r['decision'] == 'post_month_status_unverified']
    assert len(unverified) == 1
    assert unverified[0]['observed_metric']['selected'] == 'マカデミア'


def test_lost_march_general_is_rechecked_by_the_next_status_pass():
    # 2026-11-07: a march record expired while a monthly pass was running. The
    # pass committed its snapshot and dropped the queued location dirty flag,
    # so the general stayed in ``general_location_unknown`` and every later
    # month reused the cache: his status was never opened again. The unknown
    # entry itself must request the next individual status confirmation.
    mem = _persistent_memory('どうし', 'ゼウス')
    _world(mem)['garrison']['アルマムーン'] = ['どうし']
    _world(mem)['general_location_unknown'] = ['ゼウス']
    assert mem['general_statuses']['dirty'] == {}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'await_map'
    assert state['dirty'] == ['ゼウス']
    assert _flow(mem)['post_month_status'] is state
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    second = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(first, mem, None) == [pad('down')]
    assert post.step(second, mem, None) == []
    assert post.step(second, mem, None) == [pad('a')]
    assert post.step(parse(status('ゼウス', egg='エラベルエッグ4')), mem, None) == [pad('b')]
    assert post.step(second, mem, None) == [pad('down')]
    assert post.step(second, mem, None) == [pad('b')]
    # The status only says しろのなかにいます; the castle name comes from the
    # SELECT locate task, never from the stale pre-march row.
    assert state['tasks'] == [{'kind': 'locate', 'name': 'ゼウス'}]
    assert _world(mem)['general_location_unknown'] == ['ゼウス']


def test_unknown_location_outside_the_verified_roster_is_pruned():
    # g1139 2026-11-07 23:40: a departed general's leftover sortie expired and
    # queued a location recheck. He is not on the verified roster, so no status
    # pass could ever read him; the entry stayed and kept him unavailable.
    mem = _persistent_memory('どうし')
    _world(mem)['general_location_unknown'] = ['セルリアク']
    post.arm(mem)
    assert _world(mem)['general_location_unknown'] == []
    assert 'post_month_status' not in _flow(mem)
    pruned = [r for r in mem['_records']
              if r['decision'] == 'post_month_unknown_location_pruned']
    assert len(pruned) == 1
    assert pruned[0]['observed_metric']['generals'] == ['セルリアク']


def test_unknown_joined_general_is_kept_until_the_roster_reads_him():
    mem = _persistent_memory('どうし')
    mem['general_statuses']['pending_joins'] = ['ゼウス']
    _world(mem)['general_location_unknown'] = ['ゼウス']
    post.arm(mem)
    assert _world(mem)['general_location_unknown'] == ['ゼウス']
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'await_map'  # the pending join forces the walk
    assert 'ゼウス' not in state['dirty']  # read as a new name, not as cached


def test_completed_walk_prunes_unknown_names_the_roster_does_not_hold():
    mem = memory()
    post.arm(mem)
    state = _full_walk_state(mem, EIGHT_GENERALS)
    _world(mem)['general_location_unknown'] = ['セルリアク', EIGHT_GENERALS[0]]
    last = parse(roster(names=EIGHT_GENERALS, selected=7))
    assert post.step(last, mem, None) == [pad('down')]
    assert post.step(last, mem, None) == [pad('down')]
    assert post.step(last, mem, None) == [pad('b')]
    assert mem['general_statuses']['complete'] is True
    assert _world(mem)['general_location_unknown'] == [EIGHT_GENERALS[0]]


def test_departed_general_leaves_the_unknown_location_queue():
    # The purge read the flat key after the world region had migrated it, so a
    # general proven absent from the roster stayed queued for a recheck.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=[EIGHT_GENERALS[0]], dirty=[],
                 markers={}, top_confirmed=True, list_moves=1,
                 statuses={EIGHT_GENERALS[0]: _known_status(EIGHT_GENERALS[0]),
                           'セルリアク': _known_status('セルリアク')})
    _world(mem)['general_location_unknown'] = ['セルリアク']
    short = parse(roster(names=(EIGHT_GENERALS[0],), selected=0))
    assert post.step(short, mem, None) == [pad('b')]
    assert _world(mem)['general_location_unknown'] == []
    departed = [r for r in mem['_records']
                if r['decision'] == 'post_month_general_departed']
    assert [r['general'] for r in departed] == ['セルリアク']


def test_a_recheck_queued_during_the_pass_still_reaches_the_next_month():
    # A march can expire while the monthly walk is running. The pass commits
    # its snapshot with an empty dirty set, so the flag queued by the expiry
    # disappears; the unknown entry must still schedule the next read.
    from docich.hanjuku.strategy import orders
    mem = _persistent_memory('どうし', 'ゼウス')
    # Force the walk without a dirty flag: only the headcount looks wrong.
    mem['country_general_count'] = {'scope': [1, '1-7'], 'identity': None,
                                    'count': 3}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['dirty'] == []
    mem.pop('country_general_count')  # only needed to open the walk
    state.update(stage='roster', names=['どうし', 'ゼウス'], top_confirmed=True,
                 list_moves=2, markers={})
    orders._queue_overdue_location_recheck(
        mem, {'general': 'ゼウス', 'source': 'アルマムーン',
              'target': 'ジョンリギ', 'tick': 1})
    assert mem['general_statuses']['dirty'] == {'ゼウス': ['location']}
    assert _world(mem)['general_location_unknown'] == ['ゼウス']
    short = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(short, mem, None) == [pad('b')]
    assert mem['general_statuses']['dirty'] == {}  # the pass overwrote it
    assert _world(mem)['general_location_unknown'] == ['ゼウス']
    mem['month'] = '1-8'
    post.arm(mem)
    assert _flow(mem)['post_month_status']['dirty'] == ['ゼウス']



def test_visible_roster_hop_uses_first_frame_for_highlight_gate():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'open_menu'
    first = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    assert post.step(first, mem, None) == []  # first distinct highlight reading
    assert state['stage'] == 'roster'
    assert state['steps'] == 1
    assert post.step(first, mem, None) == [pad('a')]
    assert state['steps'] == 2
    # A waits for a genuinely new status frame; no second input is appended.
    assert post.step(first, mem, None) == []
    assert not state['statuses']


def test_visible_roster_hop_moves_cached_member_without_idle_observation():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', statuses={'どうし': {'location': 'castle'}})
    first = parse(roster(names=('どうし', 'ゼウス'), selected=0))
    assert post.step(first, mem, None) == [pad('down')]
    assert state['steps'] == 1
    assert state['names'] == ['どうし']


def test_task_menu_hop_selects_visible_named_actor_once():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_menu', job={'kind': 'locate', 'name': 'ゼウス'})
    frame = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    assert post.step(frame, mem, None) == [pad('select')]
    assert state['stage'] == 'task_jump'
    assert state['steps'] == 1


def _carry_status(name='ゼウス'):
    c = Canvas()
    c.text(24, 39, name)
    c.text(88, 39, 'しょうぐん')
    c.text(24, 55, 'HP')
    c.text(64, 55, '50/ 50 P')
    c.text(24, 119, 'たまご')
    c.text(56, 119, 'エラベルエッグ4')
    c.text(24, 151, 'いまこちらにむかっております')
    return parse(c.frame())


def _general_list(names, selected=0):
    c = Canvas()
    for index, name in enumerate(names):
        c.text(144, 39 + index * 16, name)
    c.hand(120, 33 + selected * 16)
    screen = parse(c.frame())
    screen.kind = 'general_list'
    return screen


def _initial_seed_memory(chapter=2, **changes):
    return {'chapter': chapter, 'month': '1-1', 'tick': 100, '_records': [],
            'month_sorties': {'scope': [chapter, '1-1'], 'launches': 0},
            **changes}


def _seeded_initial_state(mem, residents=('ゼウス', 'ヴィーナス')):
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    post._apply_manifest(mem, state, list(residents), complete=True, evidence='wrapped')
    state.update(stage='roster', top_confirmed=True, names=[], statuses={},
                 dirty=[], markers={}, list_moves=0, walked=[])
    return state


def test_chapter_start_cold_scan_arms_the_home_manifest_before_the_roster():
    mem = _initial_seed_memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'manifest'
    assert state['manifest']['initial_seed'] is True
    assert state['manifest']['castle'] == 'アルマムーン'
    assert state['manifest']['then_scan'] is True


@pytest.mark.parametrize('change', ['chapter1', 'two_castles', 'sortie', 'active_sortie',
                                    'sortie_history', 'move_record', 'battle', 'battle_seen'])
def test_initial_carry_seed_falls_back_when_the_chapter_start_is_not_clean(change):
    mem = _initial_seed_memory(chapter=1 if change == 'chapter1' else 2)
    if change == 'two_castles':
        mem['captured'] = ['アウスパジア']
    elif change == 'sortie':
        mem['month_sorties']['launches'] = 1
    elif change == 'active_sortie':
        _world(mem).setdefault('sorties', {})['ゼウス'] = {'target': 'アウスパジア'}
    elif change == 'sortie_history':
        mem['sortie_history'] = [{'target': 'アウスパジア'}]
    elif change == 'move_record':
        mem['_records'] = [{'decision': 'sortie_move_arrival_observed', 'chapter': 2}]
    elif change == 'battle':
        mem['_records'] = [{'decision': 'battle_start', 'chapter': 2}]
    elif change == 'battle_seen':
        mem['battle_seen'] = True
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'await_map'
    assert state.get('manifest') is None


def test_initial_carry_seed_marks_nonresidents_and_residents_still_open_status():
    mem = _initial_seed_memory()
    state = _seeded_initial_state(mem, residents=('ゼウス', 'ヴィーナス'))
    assert state['initial_home_residents'] == ['ゼウス', 'ヴィーナス', 'どうし']
    assert 'general_statuses' not in mem  # the cold full walk is still owed

    names = ('どうし', 'ゼウス', 'ココット', 'アマンディーヌ')
    hero = parse(roster(names=names, selected=0))
    assert post.step(hero, mem, None) == []       # stable highlight
    assert post.step(hero, mem, None) == [pad('a')]
    assert state['stage'] == 'status'

    state = _seeded_initial_state(mem, residents=('ゼウス', 'ヴィーナス'))
    for name in ('どうし', 'ゼウス'):
        state['names'].append(name)
        state['statuses'][name] = _known_status(name)
    state['highlight'] = 'ココット'
    waiting = parse(roster(names=names, selected=2))
    no_marker = {'box': None, 'source': 'none', 'marker_reason': 'no_selection_marker'}
    with patch.object(post, '_marker', return_value=no_marker):
        assert post.step(waiting, mem, None) == [pad('down')]
    row = state['statuses']['ココット']
    assert row['location'] == 'carry'
    assert row['carry_waiting'] is True and row['castle'] is None
    assert row['location_source'] == 'initial_home_manifest_absence'
    assert 'ココット' in state['names'] and 'ココット' in state['carry_seen']


def test_initial_carry_seed_fail_closed_when_the_marker_maps_to_a_castle():
    mem = _initial_seed_memory()
    state = _seeded_initial_state(mem, residents=('ゼウス',))
    state['highlight'] = 'ココット'
    screen = parse(roster(names=('どうし', 'ゼウス', 'ココット'), selected=2))
    mapped = {'source': 'selection_marker', 'castle_candidate': 'アルマムーン'}
    with patch.object(post, '_marker', return_value=mapped):
        assert post.step(screen, mem, None) == [pad('a')]
    assert state['stage'] == 'status'
    assert 'ココット' not in state['statuses']


def test_incomplete_or_unclean_initial_manifest_does_not_seed_carry():
    mem = _initial_seed_memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    post._apply_manifest(mem, state, ['ゼウス'], complete=False, evidence='limit')
    assert 'initial_home_residents' not in state

    mem = _initial_seed_memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    post._apply_manifest(mem, state, ['ゼウス', 'しょうぐん'], complete=True, evidence='wrapped')
    assert 'initial_home_residents' not in state
    assert any(r['decision'] == 'initial_carry_seed_unverified' for r in mem['_records'])


def test_cached_rows_batch_visible_down_inputs_within_the_page_guard():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', top_confirmed=True, names=[], walked=[],
                 statuses={name: _known_status(name) for name in EIGHT_GENERALS},
                 dirty=[], list_moves=0)
    screen = parse(roster(names=EIGHT_GENERALS, selected=0))
    assert post.step(screen, mem, None) == taps('down', 6)
    assert state['names'] == list(EIGHT_GENERALS[:7])
    assert state['list_moves'] == 6
    assert post.step(parse(roster(names=EIGHT_GENERALS, selected=7)), mem, None) == [pad('down')]


def test_initial_carry_rows_batch_visible_down_inputs_without_losing_the_end():
    mem = _initial_seed_memory()
    state = _seeded_initial_state(mem, residents=('ゼウス',))
    for name in ('どうし', 'ゼウス'):
        state['names'].append(name)
        state['statuses'][name] = _known_status(name)
    state['highlight'] = 'ヴィーナス'
    screen = parse(roster(names=EIGHT_GENERALS, selected=2))
    no_marker = {'box': None, 'source': 'none', 'marker_reason': 'no_selection_marker'}
    with patch.object(post, '_marker', return_value=no_marker):
        assert post.step(screen, mem, None) == taps('down', 4)
    assert state['names'] == ['どうし', 'ゼウス', 'ヴィーナス', 'ココット', 'アマンディーヌ',
                              'リースリング', 'ビシソワーズ']
    assert all(state['statuses'][name]['location'] == 'carry'
               for name in state['names'][2:])
    assert state['list_moves'] == 4

    last = parse(roster(names=EIGHT_GENERALS, selected=7))
    with patch.object(post, '_marker', return_value=no_marker):
        assert post.step(last, mem, None) == []          # stable highlight
        assert post.step(last, mem, None) == [pad('down')]
        assert post.step(last, mem, None) == [pad('down')]
        assert post.step(last, mem, None) == [pad('down')]
        assert post.step(last, mem, None) == [pad('b')]
    assert mem['general_statuses']['complete'] is True
    assert len(mem['general_statuses']['statuses']) == len(EIGHT_GENERALS)
    assert mem['carry_tracking']['initial'] == 6
    assert mem['carry_tracking']['remaining'] == 6


def test_no_selection_marker_retries_are_shorter_and_carry_seen_shortens_further():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし',), selected=0))
    frame, _ = _roster_map(flags=False)
    no_marker = {'box': None, 'source': 'none', 'marker_reason': 'no_selection_marker'}
    with patch.object(post, '_marker', return_value=no_marker) as marker:
        assert post.step(first, mem, frame) == []  # highlight
        assert post.step(first, mem, frame) == []  # one retry
        assert post.step(first, mem, frame) == [pad('a')]
        assert marker.call_count == post.NO_MARKER_RETRIES

    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', carry_seen=['ゼウス'])
    with patch.object(post, '_marker', return_value=no_marker) as marker:
        assert post.step(first, mem, frame) == []  # highlight
        assert post.step(first, mem, frame) == [pad('a')]
        assert marker.call_count == 1


def test_scroll_arrow_marker_retries_keep_the_full_bounded_wait():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    first = parse(roster(names=('どうし',), selected=0))
    frame, _ = _roster_map(flags=False)
    arrow = {'box': None, 'source': 'none', 'marker_reason': 'scroll_arrow'}
    with patch.object(post, '_marker', return_value=arrow) as marker:
        assert post.step(first, mem, frame) == []
        for _ in range(post.MARKER_RETRIES - 1):
            assert post.step(first, mem, frame) == []
        assert post.step(first, mem, frame) == [pad('a')]
        assert marker.call_count == post.MARKER_RETRIES


def test_chapter_carry_status_is_a_known_waiting_queue():
    screen = _carry_status()
    assert post._location(screen) == 'carry'
    info = post.house.general_status(screen)
    assert info['carry_waiting'] is True
    assert info['location'] == 'field'
    assert info['location_observed'] is True


def test_carry_queue_arms_the_hero_castle_manifest_without_a_status_walk():
    mem = _persistent_memory('どうし', 'ゼウス', 'ヴィーナス')
    for name in ('ゼウス', 'ヴィーナス'):
        mem['general_statuses']['statuses'][name].update(location='carry', castle=None)
    mem['garrison'] = {'アルマムーン': ['どうし']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert state['stage'] == 'manifest'
    assert state['dirty'] == []
    assert state['manifest']['castle'] == 'アルマムーン'
    assert state['manifest']['waiting'] == ['ゼウス', 'ヴィーナス']
    assert not any(r['decision'] == 'post_month_status_reused' for r in mem['_records'])


def test_carry_queue_without_a_hero_castle_reuses_the_cache_without_input():
    mem = _persistent_memory('ゼウス')
    mem['general_statuses']['statuses']['ゼウス'].update(location='carry', castle=None)
    mem['garrison'] = {}
    post.arm(mem)
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['result'] == 'unchanged_cached'
    assert _flow(mem)['post_month_status_last']['carry'] == ['ゼウス']


def test_complete_scan_accepts_carry_and_starts_queue_tracking():
    mem = memory()
    post.arm(mem)
    state = _full_walk_state(mem, EIGHT_GENERALS[:7])
    state['statuses']['ゼウス'] = {**_known_status('ゼウス'),
                                  'location': 'carry', 'castle': None}
    last = parse(roster(names=EIGHT_GENERALS, selected=7))
    assert post.step(last, mem, None) == [pad('down')]
    assert post.step(last, mem, None) == [pad('down')]
    assert post.step(last, mem, None) == [pad('down')]
    assert post.step(last, mem, None) == [pad('b')]
    assert mem['general_statuses']['complete'] is True
    assert mem['general_statuses']['statuses']['ゼウス']['location'] == 'carry'
    assert mem['carry_tracking']['initial'] == 1
    assert mem['carry_tracking']['remaining'] == 1


def test_manifest_binds_residents_and_leaves_unlisted_carry_waiters():
    mem = _persistent_memory('どうし', 'ゼウス', 'ヴィーナス')
    for name in ('ゼウス', 'ヴィーナス'):
        mem['general_statuses']['statuses'][name].update(location='carry', castle=None)
    mem['garrison'] = {'アルマムーン': ['どうし']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    post._apply_manifest(mem, state, ['どうし', 'ゼウス'],
                         complete=True, evidence='wrapped')
    assert state['statuses']['ゼウス']['location'] == 'castle'
    assert state['statuses']['ゼウス']['castle'] == 'アルマムーン'
    assert state['statuses']['ゼウス']['castle_evidence'] == 'hero_castle_manifest'
    assert state['statuses']['ヴィーナス']['location'] == 'carry'
    assert state['dirty'] == []
    assert _world(mem)['garrison']['アルマムーン'] == ['どうし', 'ゼウス']
    assert mem['general_statuses']['statuses']['ゼウス']['location'] == 'castle'
    assert mem['carry_manifest_scope'] == [1, '1-7']
    assert _flow(mem)['post_month_status_last'] if 'post_month_status_last' in _flow(mem) else True


def test_manifest_navigation_reaches_the_hero_castle_and_finishes():
    mem = _persistent_memory('どうし', 'ゼウス')
    mem['general_statuses']['statuses']['ゼウス'].update(location='carry', castle=None)
    mem['garrison'] = {'アルマムーン': ['どうし']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    with patch.object(post, 'menu_to', return_value='here'), \
         patch.object(post, 'menu_move', return_value='here'), \
         patch.object(post.map_registration, '_label', return_value='アルマムーン'):
        assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('x')]
        assert state['stage'] == 'task_menu'
        main = Screen([], (40, 40), '', kind='main_menu')
        assert post.step(main, mem, None) == [pad('a')]
        assert state['stage'] == 'task_select'
        hero = parse(roster(names=('どうし', 'ゼウス'), selected=0))
        assert post.step(hero, mem, None) == [pad('select')]
        assert post.step(Screen([], None, '', kind='map'), mem, None) == [pad('a')]
        castle = Screen([], (40, 184), 'しゅつげき', kind='castle_menu')
        assert post.step(castle, mem, None) == []
        assert post.step(castle, mem, None) == [pad('a')]
        assert state['stage'] == 'manifest_list'
        for index in (0, 1, 0):
            assert post.step(_general_list(('どうし', 'ゼウス'), index),
                             mem, None) is not None
    assert state['statuses']['ゼウス']['location'] == 'castle'
    assert state['stage'] == 'manifest_close'
    assert post.step(Screen([], (40, 184), '', kind='castle_menu'), mem, None) == [pad('b')]
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['manifest_done'] is True


def test_manifest_castle_menu_opens_on_the_first_readable_frame():
    mem = {'_records': []}
    state = {'stage': 'manifest_list'}
    castle = Screen([], (40, 184), 'しゅつげき', kind='castle_menu')
    with patch.object(post, 'menu_to', return_value='here'):
        state['phase_reads'] = 1
        assert post._manifest_list_step(castle, mem, state) == [pad('a')]
        state['phase_reads'] = 2
        assert post._manifest_list_step(castle, mem, state) == []
        state['phase_reads'] = 3
        assert post._manifest_list_step(castle, mem, state) == [pad('a')]


def test_manifest_castle_menu_stays_idle_until_readable():
    mem = {'_records': []}
    state = {'stage': 'manifest_list', 'phase_reads': 1}
    castle = Screen([], None, '', kind='castle_menu')
    with patch.object(post, 'menu_to', return_value=None):
        assert post._manifest_list_step(castle, mem, state) == []


def test_manifest_walks_the_sortie_list_and_finishes_without_individual_status():
    mem = _persistent_memory('どうし', 'ゼウス', 'ヴィーナス')
    for name in ('ゼウス', 'ヴィーナス'):
        mem['general_statuses']['statuses'][name].update(location='carry', castle=None)
    mem['garrison'] = {'アルマムーン': ['どうし']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'manifest_list'
    for index in (0, 1, 2, 0):
        assert post.step(_general_list(('どうし', 'ゼウス', 'ヴィーナス'), index),
                         mem, None) is not None
    assert state['manifest']['done'] is True
    assert state['statuses']['ゼウス']['location'] == 'castle'
    assert state['statuses']['ヴィーナス']['location'] == 'castle'
    assert state['stage'] == 'manifest_close'
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['manifest_done'] is True
    assert not any(r['decision'] == 'post_month_status_complete'
                   for r in mem['_records'])


def test_manifest_satisfied_resident_with_hp_dirty_skips_the_triangle():
    mem = _persistent_memory('どうし', 'ゼウス')
    mem['general_statuses']['statuses']['ゼウス'].update(location='carry', castle=None)
    mem['garrison'] = {'アルマムーン': ['どうし']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    post._apply_manifest(mem, state, ['どうし', 'ゼウス'],
                         complete=True, evidence='wrapped')
    state.update(stage='roster', names=[], dirty=['ゼウス'],
                 top_confirmed=True, list_moves=1)
    frame = parse(roster(names=('どうし', 'ゼウス'), selected=1))
    with patch.object(post, '_marker', side_effect=AssertionError('marker must not be read')):
        assert post.step(frame, mem, None) == []
        assert post.step(frame, mem, None) == [pad('a')]
    assert post.step(parse(status('ゼウス', egg='エラベルエッグ4')), mem, None) == [pad('b')]
    assert state['statuses']['ゼウス']['location'] == 'castle'
    assert 'ゼウス' not in state['dirty']


def test_manifest_state_survives_the_bot_json_write():
    # g1153 11-08 19:26: the manifest stored `manifest_satisfied` as a set in
    # the policy memory. `brains/hanjuku/bot.py` writes that memory as JSON,
    # so every observation raised TypeError, the decided input was dropped and
    # the corner ended as input_stalled. The memory must stay JSON-encodable.
    mem = _persistent_memory('どうし', 'ゼウス')
    mem['general_statuses']['statuses']['ゼウス'].update(location='carry', castle=None)
    mem['garrison'] = {'アルマムーン': ['どうし']}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    post._apply_manifest(mem, state, ['どうし', 'ゼウス'],
                         complete=True, evidence='wrapped')
    assert isinstance(state['manifest_satisfied'], list)
    assert set(state['manifest_satisfied']) == {'どうし', 'ゼウス'}
    json.dumps(mem, ensure_ascii=False, sort_keys=True)


def test_waiting_carry_row_can_cross_the_month_boundary():
    row = {'location': 'field', 'carry_waiting': True,
           'location_observed': True, 'broken': False,
           'hp': 50, 'max_hp': 50}
    assert receipts._carry_eligible(row, ()) is True
    assert receipts._carry_eligible(row, ('location',)) is False


def _wait_recall_state(mem, name='ヴィーナス', kind='recall'):
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='wait_recall', started_tick=100,
                 job={'kind': kind, 'name': name}, tasks=[])
    return state


def test_interrupted_recall_task_is_requeued_in_the_same_month():
    # 実測 g1153 2026-11-08 17:00/17:05: 目的地ピッカー中に防衛・攻撃イベントが
    # 割り込み、帰還Aを送らないまま recall state が消えた。タスクを完了扱いに
    # すると翌月まで再試行されず、野営の将軍が残る。
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    _flow(mem).pop('recall', None)
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [{'kind': 'recall', 'name': 'ヴィーナス'}]
    assert state['recall_task_retries'] == {'ヴィーナス': 1}
    assert state['stage'] == 'process'
    assert any(r['decision'] == 'post_month_recall_requeued'
               for r in mem['_records'])


def test_dispatched_recall_task_is_not_requeued():
    # 帰還Aの送信記録がある場合は再送しない（同じ帰還の二重指示を避ける）。
    # 証跡不足で camp_recheck が roster read を開始できない map は、
    # 到着確認待ちが占有せず通常の所有者へ返す（docich#6391）。
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    _flow(mem)['recall_verification'] = {
        'general': 'ヴィーナス', 'input_sent': True,
        'status': 'arrival_unconfirmed', 'requested_tick': 120}
    assert post.step(Screen([], None, '', kind='map'), mem, None) is None
    assert state['tasks'] == []
    assert not any(r['decision'] == 'post_month_recall_requeued'
                   for r in mem['_records'])


_ARRIVAL_IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'rt-6022',
                     'generation': 3, 'lease_id': 'lease-6022'}


def _arrival_verification(name='ヴィーナス', status='arrival_unconfirmed',
                          requested_tick=120):
    return {'general': name, 'input_sent': True, 'status': status,
            'requested_tick': requested_tick,
            'identity': dict(_ARRIVAL_IDENTITY), 'chapter': 1,
            'request_trace': {**_ARRIVAL_IDENTITY,
                              'decision_id': 'rt-6022:3:77',
                              'frame_sha256': 'a' * 64}}


def test_dispatched_unconfirmed_recall_waits_for_the_roster_read():
    # docich#6022: dispatch accepted but arrival never proven used to close
    # the task silently while the general stayed camped for months. The task
    # now stays in wait_recall and a retreat_rechecks row lets camp_recheck's
    # bounded arrival_check_only roster read own the confirmation.
    from docich.hanjuku.flows import camp_recheck as camp_recheck_flow
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12', _run_identity=dict(_ARRIVAL_IDENTITY), tick=200)
    state = _wait_recall_state(mem)
    _flow(mem)['recall_verification'] = _arrival_verification()
    post.step(Screen([], None, '', kind='map'), mem, None)
    assert state['stage'] == 'wait_recall'
    assert state['job'] == {'kind': 'recall', 'name': 'ヴィーナス'}
    assert state['tasks'] == []
    row = _flow(mem)['retreat_rechecks']['ヴィーナス']
    assert row['status'] == 'arrival_unconfirmed'
    assert row['trigger'] == 'task_recall_arrival'
    # The row's borrowed proof is complete enough to arm the read itself.
    assert camp_recheck_flow._arrival_request(mem, 'ヴィーナス', row) is not None
    assert not any(r['decision'] == 'post_month_task_result'
                   for r in mem['_records'])


def test_arrival_wait_releases_an_active_sortie_menu():
    # docich#6382: a dispatched recall's arrival proof is bookkeeping. While
    # that proof is still pending, the castle menu opened by the active sortie
    # belongs to deploy_step; holding it in wait_recall left
    # しゅつげき/ステータス untouched until the semantic-stall cap.
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12', _run_identity=dict(_ARRIVAL_IDENTITY), tick=200)
    state = _wait_recall_state(mem)
    _flow(mem)['recall_verification'] = _arrival_verification()
    _plan_region(mem)['active'] = '4-B1'
    screen = Screen([], None, 'しゅつげきステータス', kind='castle_menu')
    assert post.step(screen, mem, None) is None
    assert state['stage'] == 'wait_recall'
    assert state['job'] == {'kind': 'recall', 'name': 'ヴィーナス'}


def test_arrival_wait_releases_an_unowned_menu_frame():
    # docich#6391: once the return A has been dispatched, the wait is only
    # bookkeeping. camp_recheck returns None when it has no active roster-read
    # opinion on a leftover main_menu; swallowing that frame here kept the
    # shop-phase menu frozen until no_input_fallback.
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12', _run_identity=dict(_ARRIVAL_IDENTITY), tick=200)
    state = _wait_recall_state(mem)
    _flow(mem)['recall_verification'] = _arrival_verification()
    screen = Screen([], None, '', kind='main_menu')
    assert post.step(screen, mem, None) is None
    assert state['stage'] == 'wait_recall'
    assert state['job'] == {'kind': 'recall', 'name': 'ヴィーナス'}


def test_arrival_wait_expires_into_a_named_unconfirmed_result():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12', _run_identity=dict(_ARRIVAL_IDENTITY))
    state = _wait_recall_state(mem)
    state['recall_arrival_since'] = {'general': 'ヴィーナス', 'tick': 100}
    mem['tick'] = 100 + post.RECALL_ARRIVAL_WAIT_TICKS + 1
    _flow(mem)['recall_verification'] = _arrival_verification()
    post.step(Screen([], None, '', kind='map'), mem, None)
    assert state['stage'] == 'process'
    assert 'recall_arrival_since' not in state
    assert any(r['decision'] == 'post_month_task_result'
               and r.get('resulting_event') == 'recall_arrival_unconfirmed'
               for r in mem['_records'])
    assert any(r['decision'] == 'post_month_recall_arrival_unconfirmed'
               for r in mem['_records'])


def test_observed_castle_arrival_completes_the_recall_task():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12', _run_identity=dict(_ARRIVAL_IDENTITY))
    state = _wait_recall_state(mem)
    _flow(mem)['recall_verification'] = _arrival_verification(
        status='in_castle_observed')
    post.step(Screen([], None, '', kind='map'), mem, None)
    assert state['stage'] == 'process'
    assert any(r['decision'] == 'post_month_task_result'
               and r.get('resulting_event') == 'recall_arrival_observed'
               for r in mem['_records'])


def test_move_mode_lost_marks_a_free_monthly_retry():
    # docich#6022: いどうモード喪失は帰還A未送信の中断なので、月次タスクの
    # 再試行予算を消費しない (recall.py が recall_interrupted を刻む)。
    from docich.hanjuku.flows import recall as recall_flow
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    recall_state = {'stage': 'dest', 'target': [10, 20], 'goal': 'オケアナ'}
    _flow(mem)['recall'] = recall_state
    recall_flow._recall_move_mode_lost(
        mem, recall_state, Screen([], None, '', kind='map'))
    assert 'recall' not in _flow(mem)
    assert _flow(mem)['recall_interrupted'] == mem['tick']

    state = _wait_recall_state(mem)
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [{'kind': 'recall', 'name': 'ヴィーナス'}]
    assert state['recall_task_retries'] == {'ヴィーナス': post.RECALL_TASK_RETRIES}
    record = [r for r in mem['_records']
              if r['decision'] == 'post_month_recall_requeued'][-1]
    assert record['observed_metric']['battle_interrupt'] is True


def test_stale_dispatch_receipt_does_not_suppress_the_retry():
    # 前月の同名将軍の送信記録を今月の帰還と取り違えない。
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    _flow(mem)['recall_verification'] = {
        'general': 'ヴィーナス', 'input_sent': True,
        'status': 'arrival_unconfirmed', 'requested_tick': 50}
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [{'kind': 'recall', 'name': 'ヴィーナス'}]


def test_recall_task_retry_is_bounded():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    _flow(mem).pop('recall', None)
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == []
    assert state['stage'] == 'process'


def test_boss_move_task_is_requeued_within_the_bounded_budget():
    # docich#5789: a ch10 White House camper is intentionally not sent home;
    # boss_move is the only monthly resolution path, so losing its recall flow
    # must requeue the same boss_move job instead of ending the month.
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem, kind='boss_move')
    state['job']['goal'] = 'ボス'
    _flow(mem).pop('recall', None)
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [
        {'kind': 'boss_move', 'name': 'ヴィーナス', 'goal': 'ボス'}]
    assert state['recall_task_retries'] == {'ヴィーナス': 1}
    assert state['stage'] == 'process'


def test_boss_move_task_retry_is_bounded():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem, kind='boss_move')
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    _flow(mem).pop('recall', None)
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == []
    assert state['stage'] == 'process'


def test_month_end_fort_deferral_is_not_requeued():
    # docich#5846: the deliberate month-end fort deferral pops the recall flow
    # before dispatch, but it is not an interrupted send to retry in the same
    # month — even when the monthly job is boss_move.
    from docich.hanjuku.flows import recall as recall_flow
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem, kind='boss_move')
    state['job']['goal'] = 'ボス'
    recall_state = {'target': [139, 119], 'stage': 'fort_menu',
                    'fort_actor': 'ヴィーナス'}
    recall_flow._leave_fort(mem, recall_state,
                            '月末場面までの猶予が短いため、砦しゅつげきを次月へ延期',
                            [], month_end_deferred=True)
    assert _flow(mem)['recall_deferral']['general'] == 'ヴィーナス'

    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == []
    assert 'recall_task_retries' not in state
    assert 'recall_deferral' not in _flow(mem)
    assert not any(r['decision'] == 'post_month_recall_requeued'
                   for r in mem['_records'])
    assert any(r['decision'] == 'post_month_task_result'
               and r.get('resulting_event') == 'recall_deferred_month_end'
               for r in mem['_records'])


def test_a_prior_month_fort_deferral_does_not_suppress_the_retry():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem, kind='boss_move')
    _flow(mem)['recall_deferral'] = {
        'kind': 'month_end_fort_sortie', 'general': 'ヴィーナス',
        'chapter': 1, 'month': '2-11', 'camp': [139, 119],
    }
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [{'kind': 'boss_move', 'name': 'ヴィーナス'}]
    assert 'recall_deferral' not in _flow(mem)


def test_interrupted_boss_move_retry_does_not_spend_the_bounded_budget():
    # A battle/scene interruption is not the boss_move flow's own failed
    # attempt: even at the ordinary retry cap it receives the same free retry
    # as an interrupted home recall, bounded by RECALL_INTERRUPT_GRACE.
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem, kind='boss_move')
    state['job']['goal'] = 'ボス'
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    _flow(mem).pop('recall', None)
    _flow(mem)['recall_interrupted'] = mem['tick']
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [
        {'kind': 'boss_move', 'name': 'ヴィーナス', 'goal': 'ボス'}]
    assert state['recall_task_retries'] == {'ヴィーナス': post.RECALL_TASK_RETRIES}
    record = [r for r in mem['_records']
              if r['decision'] == 'post_month_recall_requeued'][-1]
    assert record['observed_metric']['battle_interrupt'] is True


def test_expired_boss_move_interruption_does_not_bypass_the_retry_budget():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem, kind='boss_move')
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    mem['tick'] = 100 + post.RECALL_INTERRUPT_GRACE + 1
    _flow(mem).pop('recall', None)
    _flow(mem)['recall_interrupted'] = 100
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == []
    assert state['stage'] == 'process'


def test_a_battle_interruption_does_not_spend_the_recall_retry_budget():
    """g1190 2026-11-17: two battle interruptions dropped a full-HP camper.

    The recall A was never sent (`recall_interrupted` is set by recall.py when a
    battle takes the foreground), yet `post_month_recall_requeued` consumed the
    month's two retries and the general stayed out for ~5200 ticks.
    """
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    _flow(mem).pop('recall', None)
    _flow(mem)['recall_interrupted'] = mem['tick']
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [{'kind': 'recall', 'name': 'ヴィーナス'}]
    assert state['recall_task_retries'] == {'ヴィーナス': post.RECALL_TASK_RETRIES}
    record = [r for r in mem['_records']
              if r['decision'] == 'post_month_recall_requeued'][-1]
    assert record['observed_metric']['battle_interrupt'] is True
    # Without an interruption marker the budget is still enforced.
    _flow(mem).pop('recall_interrupted', None)
    state['tasks'] = []
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == []
    assert state['stage'] == 'process'


def test_dispatch_terminal_preserves_interrupt_for_monthly_retry_budget():
    # #5135: recall finalization consumes recall_interrupted before wait_recall
    # runs. The scoped verification must preserve that proof without spending
    # the monthly retry budget.
    from docich.hanjuku.flows import recall as recall_flow
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    state['started_tick'] = 100
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    mem['tick'] = 160
    dispatch = {'stage': 'await_dispatch', 'steps': 6, 'goal': 'オケアナ',
                'requested_tick': 120, 'target': [139, 113], 'general': 'ヴィーナス',
                'input_sent': False}
    _flow(mem)['recall'] = dispatch
    _flow(mem)['recall_interrupted'] = 150

    recall_flow._recall_dispatch_step(Screen([], None, '', kind='map'), mem, dispatch)
    # docich#5665: the six-observation window demotes to a stale wait instead
    # of terminating; drive through its 12-step bound to reach the terminal.
    for _ in range(12):
        recall_flow._recall_dispatch_step(Screen([], None, '', kind='map'), mem, dispatch)

    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'dispatch_unconfirmed'
    assert verification['input_sent'] is False
    assert verification['interrupted'] is True
    assert verification['interrupted_tick'] == 150
    assert 'recall_interrupted' not in _flow(mem)

    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == [{'kind': 'recall', 'name': 'ヴィーナス'}]
    assert state['recall_task_retries'] == {'ヴィーナス': post.RECALL_TASK_RETRIES}
    record = [r for r in mem['_records']
              if r['decision'] == 'post_month_recall_requeued'][-1]
    assert record['observed_metric']['battle_interrupt'] is True


def test_consumed_interruption_proof_for_another_general_does_not_requeue():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory(month='2-12')
    state = _wait_recall_state(mem)
    state['started_tick'] = 100
    state['recall_task_retries'] = {'ヴィーナス': post.RECALL_TASK_RETRIES}
    mem['tick'] = 160
    _flow(mem)['recall_verification'] = {
        'status': 'dispatch_unconfirmed', 'input_sent': False,
        'interrupted': True, 'general': 'エピィ',
        'requested_tick': 120, 'interrupted_tick': 150,
    }
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['tasks'] == []
    assert state['stage'] == 'process'


def test_a_static_unresolvable_marker_is_not_re_read_for_every_general():
    """g1163 2026-11-09: box [59,120,64,125] repeated for twenty generals."""
    state = {}
    first = {'box': [59, 120, 64, 125], 'source': 'roster_triangle_candidate'}
    assert post._static_marker(state, first) is False      # first sighting: retry once
    assert state['static_marker'] == [59, 120, 64, 125]
    second = {'box': [59, 120, 64, 125], 'source': 'roster_triangle_candidate'}
    assert post._static_marker(state, second) is True      # known static: no retries
    moved = {'box': [70, 120, 75, 125], 'source': 'roster_triangle_candidate'}
    assert post._static_marker(state, moved) is False      # a new box may resolve
    resolved = {'box': [70, 120, 75, 125], 'castle_candidate': 'アルマムーン'}
    assert post._static_marker(state, resolved) is False
    assert post._static_marker(state, {}) is False


def test_scroll_arrow_fallback_never_triggers_static_marker_skip():
    """#4910: the list scroll arrow appears whenever the in-map triangle blinks off."""
    state = {}
    scroll_arrow = {'box': [192, 161, 198, 167], 'source': 'selection_marker',
                    'marker_reason': 'scroll_arrow'}
    assert post._static_marker(state, scroll_arrow) is False
    assert 'static_marker' not in state
    assert post._static_marker(state, scroll_arrow) is False
    outside = {'box': [192, 161, 198, 167], 'source': 'selection_marker'}
    assert post._static_marker(state, outside) is False
    assert 'static_marker' not in state


def test_boss_move_and_exemption_are_suppressed_until_boss_is_unlocked():
    """#4912: ch10 central boss enclosure is empty until all normal castles are captured."""
    statuses = {
        'マンゴスチン': {'location': 'camp', 'marker': {'castle_candidate': 'ボス'},
                     'hp': 85, 'max_hp': 85, 'broken': False},
        'ローズマリー': {'location': 'camp', 'marker': {'castle_candidate': 'ボス'},
                     'hp': 2, 'max_hp': 98, 'broken': False},
    }
    locked_tasks = post._tasks(statuses, list(statuses), boss_unlocked=False)
    assert locked_tasks == [
        {'kind': 'recall', 'name': 'ローズマリー'},
        {'kind': 'recall', 'name': 'マンゴスチン'},
    ]
    unlocked_tasks = post._tasks(statuses, list(statuses), boss_unlocked=True)
    assert unlocked_tasks == [{'kind': 'boss_move', 'name': 'マンゴスチン'}]

    mem = {'chapter': 10, 'captured': ['マカリア', 'コッカーニュ', 'ファルゲ']}
    assert post._boss_unlocked(mem) is False
    from docich import hanjuku_chart as chart
    all_normal = sorted(set(chart.CASTLE_NAMES[10]) - {chart.home_castle(10), chart.boss_castle(10)})
    assert post._boss_unlocked({'chapter': 10, 'captured': all_normal}) is True


def test_a_same_month_house_read_skips_the_individual_reopen():
    """g1163 2026-11-09: the house pass read at 09:55, this walk at 09:58."""
    mem = memory(tick=1000, month='2-6')
    mem['house_eggs'] = {'どうし': {'location': 'castle', 'location_observed': True,
                                   'castle': 'アルマムーン', 'month': '2-6',
                                   'observed_tick': 900},
                         'ゼウス': {'location': 'march', 'month': '2-6',
                                   'observed_tick': 100}}
    assert post._house_freshly_read(mem) == {'どうし'}
    mem['month'] = '2-7'                                   # another month says nothing
    assert post._house_freshly_read(mem) == set()
    mem['month'] = '2-6'
    mem['house_eggs']['アテナ'] = {'location': 'castle', 'location_observed': False,
                                  'month': '2-6', 'observed_tick': 990}
    assert 'アテナ' not in post._house_freshly_read(mem)   # the location was not observed
    mem['house_eggs']['エピィ'] = {'location': 'castle', 'month': '2-6', 'observed_tick': 'x'}
    assert 'エピィ' not in post._house_freshly_read(mem)   # an unreadable tick is no evidence


def test_a_long_unread_camp_row_is_measured_again():
    """g1190 2026-11-17: マフィン stayed 'camp' in the cache for ~29,500 ticks.

    The monthly walk re-read marching/unknown rows and castles it no longer
    owns, but never a camp, so a general who walked home kept being recalled.
    """
    mem = memory(month='2-12')
    mem['tick'] = 5000
    mem['captured'] = ['アルマムーン']
    mem['general_statuses'] = {
        'scope': [1, '2-12'], 'complete': True, 'dirty': {}, 'tick': 4000,
        'identity': receipts.run_identity(mem.get('_run_identity')),
        'statuses': {
            'マフィン': {'general': 'マフィン', 'location': 'camp', 'tick': 100,
                         'location_observed': True, 'hp': 30, 'max_hp': 30},
            'ブリー': {'general': 'ブリー', 'location': 'camp', 'tick': 4900,
                      'location_observed': True, 'hp': 30, 'max_hp': 30},
        }}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    assert 'マフィン' in state['dirty']
    assert 'ブリー' not in state['dirty']


def test_open_menu_retries_x_past_the_old_read_gate():
    # docich#4653: reads 3/6 are not the only chance to open the menu.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    # step() advances phase_reads before the stage code reads it.
    state.update(stage='open_menu', phase_reads=8)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == [pad('x')]
    assert state['open_tries'] == 1
    assert any(r['decision'] == 'post_month_open_retry' for r in mem['_records'])


def test_open_menu_retries_are_bounded_per_stage():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=0)
    field = Screen([], None, '', kind='map')
    pressed = 0
    for _ in range(40):
        if post.step(field, mem, None) == [pad('x')]:
            pressed += 1
    assert pressed == post.OPEN_MENU_TRIES


def test_a_new_stage_restores_the_open_budget():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=3, open_tries=post.OPEN_MENU_TRIES)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == []
    post._stage(state, 'open_menu')
    got = []
    for _ in range(3):
        got.append(post.step(field, mem, None))
    assert got[-1] == [pad('x')]


def test_a_handless_main_menu_walks_to_shougun_deterministically():
    # docich#4655: a missed hand on the menu must not leave the scan idle.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu')
    menu = Screen([], None, 'ステータス', kind='main_menu')
    got = [post.step(menu, mem, None) for _ in range(post.MAIN_MENU_BLIND_UPS + 2)]
    assert got[:post.MAIN_MENU_BLIND_UPS] == [[pad('up')]] * post.MAIN_MENU_BLIND_UPS
    assert got[post.MAIN_MENU_BLIND_UPS] == [pad('down')]
    assert got[post.MAIN_MENU_BLIND_UPS + 1] == [pad('a')]
    assert state['stage'] == 'roster'


def test_a_main_menu_roster_fade_gets_a_short_grace():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster')
    menu = Screen([], None, 'ステータス', kind='main_menu')
    assert post.step(menu, mem, None) == []
    assert state['stage'] == 'roster'
    assert 'roster_reopens' not in state


def test_an_overclosed_roster_reopens_from_the_main_menu():
    # docich#6570: closing one general's status could close the roster as well,
    # leaving stage='roster' on the parent main_menu. The old branch required a
    # visible roster row and returned [] until no_input_fallback. Re-enter the
    # bounded menu walk instead; already collected statuses survive the rewind.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=['どうし'], top_confirmed=True,
                 statuses={'どうし': {'location': 'castle'}},
                 phase_reads=post.ROSTER_OPEN_GRACE + 1)
    menu = Screen([], None, 'ステータス', kind='main_menu')
    assert post.step(menu, mem, None) == [pad('up')]
    assert state['stage'] == 'open_menu'
    assert state['statuses'] == {'どうし': {'location': 'castle'}}
    assert state['roster_reopens'] == 1
    assert any(r['decision'] == 'post_month_roster_reopen' for r in mem['_records'])


def test_an_overclosed_roster_next_reopens_from_the_main_menu():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster_next', names=['どうし'],
                 statuses={'どうし': {'location': 'castle'}},
                 phase_reads=post.ROSTER_OPEN_GRACE + 1)
    menu = Screen([], None, 'ステータス', kind='main_menu')
    assert post.step(menu, mem, None) == [pad('up')]
    assert state['stage'] == 'open_menu'
    assert state['roster_reopens'] == 1


def test_roster_next_releases_a_leftover_castle_menu():
    # docich#6641: a swallowed second B left the sortie source castle menu
    # open while the monthly scan was in roster_next. The scan cannot read
    # that menu; claiming it with [] reached no_input_fallback after 101
    # observations. Release it so the ordinary orderless castle-menu owner
    # closes it on the same observation.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster_next', names=['どうし'],
                 statuses={'どうし': {'location': 'castle'}})
    assert post.step(_castle_menu_with_hand(), mem, None) is None
    assert state['stage'] == 'roster_next'


def test_roster_next_leftover_castle_menu_is_closed_before_the_fallback(monkeypatch):
    from docich.hanjuku import orchestrator as orchestrator_module
    import docich.hanjuku.os_layer.screen as screen_module
    from docich.hanjuku.os_layer.pixels import Frame

    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster_next', names=['どうし'],
                 statuses={'どうし': {'location': 'castle'}})
    menu = Screen([], (120, 112, 136, 128), 'しゅつげき ステータス', kind='castle_menu')
    monkeypatch.setattr(orchestrator_module, 'classify', lambda _frame: 'field_menu')
    monkeypatch.setattr(screen_module, 'parse', lambda _frame, phase=None: menu)
    frame = Frame(256, 224, bytes(256 * 224 * 3))

    actions, updated = orchestrator_module.decide(frame, {'policy': mem})

    assert actions == [pad('b')]
    assert not any(row['decision'] == 'no_input_fallback' for row in updated['_records'])


def test_an_overclosed_roster_recovers_from_the_field_map():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', names=['どうし'],
                 statuses={'どうし': {'location': 'castle'}})
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == []
    assert state['stage'] == 'open_menu'
    assert state['roster_reopens'] == 1
    assert post.step(field, mem, None) == []
    assert post.step(field, mem, None) == []
    assert post.step(field, mem, None) == [pad('x')]


def test_an_overclosed_roster_reopen_is_bounded():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', roster_reopens=post.MENU_RETRIES,
                 phase_reads=post.ROSTER_OPEN_GRACE + 1)
    menu = Screen([], None, 'ステータス', kind='main_menu')
    assert post.step(menu, mem, None) == [pad('b')]
    assert state['stage'] == 'blocked'
    assert state['failure'] == 'roster_reopen_failed'
    assert any(r['decision'] == 'post_month_status_unverified' for r in mem['_records'])


def test_the_scan_stands_down_while_a_castle_jump_runs():
    # docich#4658: the sortie trip owns the field and its menus.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=2)
    mem['castle_jump'] = {
        'mode': 'menu', 'phase': 'menu',
        'return_to': {'owner': 'sortie_plan'}}
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert state['phase_reads'] == 2


def test_the_scan_keeps_its_own_reanchor_jump():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=2)
    mem['castle_jump'] = {
        'mode':'reanchor', 'phase': 'menu',
        'return_to': {'owner': 'post_month_status'}}
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is not None


def test_a_menu_without_a_locatable_row_walks_instead_of_idling():
    # docich#4658: an unreadable label row used to return [] and freeze the
    # scan on the menu; it must walk to しょうぐん deterministically.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu')
    menu = Screen([], (146, 33, 166, 46), 'メニュー', kind='main_menu')
    assert post.step(menu, mem, None) == [pad('up')]
    assert state['menu_blind'] == 1


def test_the_scan_owns_menu_frames_while_walking_them():
    # docich#4658: the monthly shop flow used to take the menu frames the
    # scan had just opened, so the scan never reached roster.
    from docich.hanjuku import orchestrator as O
    assert O._post_month_menu_owns({'post_month_status': {'stage': 'open_menu'}})
    assert not O._post_month_menu_owns({'post_month_status': {'stage': 'roster'}})
    assert not O._post_month_menu_owns({'post_month_status': {'stage': 'await_map'}})
    assert not O._post_month_menu_owns({})


def test_battle_pending_menus_are_yielded_without_a_battle_record():
    # docich#7587: a defense started from an unreadable panel has no
    # ``battle`` record, and egg_battle_menu_pending stayed held here as []
    # forever, starving the pending-menu owner until input_stalled.
    mem = memory(chapter=12, month='15-1', tick=100,
                 month_sorties={'scope': [12, '15-1'], 'launches': 1})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu')
    assert 'battle' not in mem
    for kind in ('battle_menu_pending', 'egg_battle_menu_pending',
                 'monster_menu_pending', 'okunote_menu'):
        steps_before = state.get('steps', 0)
        reads_before = state.get('phase_reads', 0)
        assert post.step(Screen([], None, '', kind=kind), mem, None) is None
        assert state.get('steps', 0) == steps_before
        assert state.get('phase_reads', 0) == reads_before


def test_egg_battle_pending_menu_is_promoted_while_monthly_scan_is_open():
    # docich#7587 g1742 ch12: the monthly scan stayed in open_menu while the
    # summon battle's command box was a static partial frame. The scan must
    # release the pending kind so the draw cap can settle and act on it.
    from pathlib import Path
    from docich import hanjuku_bot
    from docich.hanjuku.flows import battle_menus
    from docich.hanjuku.os_layer.pixels import read_png

    fixture = (Path(__file__).resolve().parents[1] / 'tests' / 'fixtures'
               / 'hanjuku' / 'g1075-dionysus-command-pan.png')
    frame = read_png(fixture).resized()
    mem = memory(chapter=12, month='15-1', tick=100, gold=738,
                 month_sorties={'scope': [12, '15-1'], 'launches': 1})
    post.arm(mem)
    _flow(mem)['post_month_status'].update(stage='open_menu')
    state = {'policy': mem}
    actions = []
    decisions = []
    for _ in range(battle_menus.EGG_BATTLE_MENU_PENDING_MAX + 2):
        actions, state = hanjuku_bot.decide(frame, state)
        decisions += [row['decision'] for row in state.get('_records', [])]
    assert 'egg_battle_menu_drawing' in decisions
    assert 'egg_battle_menu_incomplete' in decisions
    assert actions


def test_the_menu_stage_keeps_its_frame_while_month_sub_is_active():
    # docich#4658: month_sub used to take the menu the scan had opened, so
    # open_menu never reached roster in the live runs.
    mem = memory()
    post.arm(mem)
    _flow(mem)['month_sub'] = {'key': '1-2'}
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu')
    menu = Screen([], (146, 33, 166, 46), 'ステータス しょうぐん しろ', kind='main_menu')
    # No row lines in this synthetic frame: the deterministic walk (up first)
    # still owns the frame instead of the shop flow taking it.
    assert post.step(menu, mem, None) == [pad('up')]
    # A real battle screen still wins over the menu stage.
    battle = Screen([], None, '', kind='battle')
    assert post.step(battle, mem, None) is None


def test_a_new_visit_restores_the_open_retry_budget():
    # docich#4658: eight attempts inside one busy stretch used to exhaust
    # the scan for the rest of the month.
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=2, open_tries=post.OPEN_MENU_TRIES)
    assert post._open_retry_due(state, 'map') is False
    assert post._open_retry_due(state, 'main_menu') is False
    assert state['open_tries'] == 0
    state['phase_reads'] = 3
    assert post._open_retry_due(state, 'main_menu') is True
    assert state['open_tries'] == 1


def test_the_visit_resets_are_bounded():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=3)
    for _ in range(post.OPEN_MENU_RESETS + 3):
        post._open_retry_due(state, 'map')
        post._open_retry_due(state, 'main_menu')
    assert state['open_resets'] == post.OPEN_MENU_RESETS


def test_the_scan_releases_the_field_when_the_menu_never_opens():
    # docich#4658: it used to hold the map until MAX_STEPS (phase_reads 102
    # with no input, 10-12 s idles per observation).
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=post.OPEN_MENU_GIVEUP_READS + 1,
                 open_tries=post.OPEN_MENU_TRIES)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert 'post_month_status' not in _flow(mem)
    assert _flow(mem)['post_month_status_last']['failed'] == 'menu_never_opened'


def test_the_scan_keeps_trying_before_the_giveup_bound():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=post.OPEN_MENU_GIVEUP_READS - 2,
                 open_tries=post.OPEN_MENU_TRIES)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) == []
    assert 'post_month_status' in _flow(mem)


def test_three_open_failures_skip_the_next_arm():
    # docich#4677: the scan failed every month; stop spending map
    # ownership on the same failure without a bound.
    mem = memory()
    mem['post_month_open_failures'] = post.POST_MONTH_FAILURE_SKIP_AFTER - 1
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='open_menu', phase_reads=post.OPEN_MENU_GIVEUP_READS + 1,
                 open_tries=post.OPEN_MENU_TRIES)
    field = Screen([], None, '', kind='map')
    assert post.step(field, mem, None) is None
    assert mem['post_month_skip_arms'] == post.POST_MONTH_SKIP_ARMS
    assert mem['post_month_open_failures'] == 0
    # The next arms are skipped, then the scan is allowed again.
    for index in range(post.POST_MONTH_SKIP_ARMS):
        mem['month'] = f'1-{3 + index}'
        post.arm(mem)
        assert 'post_month_status' not in _flow(mem)
    assert mem['post_month_skip_arms'] == 0
    mem['month'] = '1-9'
    post.arm(mem)
    assert 'post_month_status' in _flow(mem)

def test_repair_tasks_are_skipped_while_temporarily_disabled(monkeypatch):
    monkeypatch.setattr(post, 'EGG_REPAIR_DISABLED', True)
    statuses = {'ゼウス': {'location': 'castle', 'broken': True, 'castle': 'アルマムーン'}}
    assert post._tasks(statuses, ['ゼウス']) == []
    assert post._tasks(statuses, ['ゼウス'], road=True) == []


def test_repair_tasks_are_limited_to_strong_nonhero_egg_bearing_generals():
    names = ['ゼウス', 'どうし', 'シフォン', 'ポセイドン']
    statuses = {name: {'location': 'castle', 'broken': True, 'castle': 'アルマムーン'}
                for name in names}
    assert post._tasks(statuses, names) == [{'kind': 'repair', 'name': 'ゼウス'}]
    assert post._tasks(statuses, names, road=True) == []


def test_chapter9_repair_tasks_are_not_queued():
    statuses = {'ゼウス': {'location': 'castle', 'broken': True, 'castle': 'アルマムーン'}}
    assert post._tasks(statuses, ['ゼウス'], chapter=9) == []
    assert post._tasks(statuses, ['ゼウス'], road=True, chapter=9) == []


def test_chapter9_live_repair_task_closes_as_disabled():
    mem = memory(chapter=9)
    state = {'scope': [9, '2-6'], 'identity': receipts.run_identity(mem.get('_run_identity')),
             'stage': 'task_jump', 'job': {'kind': 'repair', 'name': 'ゼウス'},
             'phase_reads': 0, 'tasks': [], 'steps': 0,
             'statuses': {'ゼウス': {'location': 'castle', 'broken': True, 'castle': 'アルマムーン'}}}
    _flow(mem)['post_month_status'] = state
    assert post.step(Screen([], None, '', kind='map'), mem, None) == []
    assert state['stage'] == post.PostMonthStage.PROCESS
    assert state.get('job') is None
    assert mem['_records'][-1]['resulting_event'] == 'repair_disabled'


def test_month_end_defers_a_named_recall_task_until_the_next_roster_scan(monkeypatch):
    mem = memory(month_start_tick=0, month_durations=[300], tick=150)
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='task_jump', job={'kind': 'recall', 'name': 'ヴィーナス'},
                 tasks=[])
    _flow(mem)['retreat_rechecks'] = {'ヴィーナス': {'status': 'needs_observation'}}
    monkeypatch.setattr(post, 'own_camps', lambda _frame: [
        {'target': (131, 110), 'clipped': False, 'kind': 'dome'}])
    screen = Screen([], None, '', kind='map', cursor=(131, 110))

    assert post.step(screen, mem, object()) == []
    assert state['stage'] == 'process'
    assert state.get('job') is None
    assert 'recall' not in _flow(mem)
    assert 'retreat_rechecks' not in _flow(mem)
    assert any(row.get('resulting_event') == 'recall_deferred_month_end'
               for row in mem['_records'])


# ---------------------------------------------------------------------------
# docich#7448: boss-phase sortie starvation outranks monthly bookkeeping scans
# ---------------------------------------------------------------------------

def _boss_starved_mem(**overrides):
    """Chapter 1 boss-only phase: every normal castle held, the boss site enemy,
    one pending order whose dispatch wait is past the starvation bound."""
    from docich import hanjuku_chart as chart
    from docich.hanjuku.strategy import orders as _orders_mod
    non_boss = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
    home = chart.home_castle(1)
    starve = _orders_mod.ORDER_DISPATCH_STARVE_TICKS
    base = memory(chapter=1, tick=10_000,
                  captured=list(non_boss), lost=[],
                  chart_plan={'request_id': 'p', 'orders': [
                      {'step': 'A:p:M1', 'general': 'ゼウス', 'source': home,
                       'target': chart.boss_castle(1), 'cards': [], 'after': None,
                       'purpose': 'attack', 'note': 't'}]},
                  garrison={home: ['どうし', 'ゼウス', 'ココット']},
                  world={'sorties': {}},
                  order_dispatch_since=10_000 - starve - 1)
    base.update(overrides)
    return base


def test_starved_boss_phase_abandons_a_bookkeeping_scan():
    mem = _boss_starved_mem()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    assert post.step(Screen([], None, '', kind='map'), mem, None, boss_dispatch=True) is None
    assert 'post_month_status' not in _flow(mem)
    rec = [r for r in mem['_records'] if r['decision'] == 'post_month_boss_scan_abandoned']
    assert rec and rec[0].get('observed_metric', {}).get('starved') is True


def test_unstarved_boss_phase_keeps_the_scan():
    mem = _boss_starved_mem()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    # boss_dispatch=False: the ordinary ownership rules decide, the scan stays.
    assert post.step(Screen([], None, '', kind='map'), mem, None, boss_dispatch=False) is not None or \
        'post_month_status' in _flow(mem)
    assert 'post_month_status' in _flow(mem)


def test_starved_boss_phase_keeps_maintenance_tasks():
    mem = _boss_starved_mem()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'wait_repair'
    assert post.step(Screen([], None, '', kind='map'), mem, None, boss_dispatch=True) is not None or \
        'post_month_status' in _flow(mem)
    assert 'post_month_status' in _flow(mem)
    assert not [r for r in mem['_records']
                if r['decision'] == 'post_month_boss_scan_abandoned'
                and r.get('observed_metric', {}).get('starved') is True]


def test_starved_scan_survives_outside_the_boss_phase():
    mem = _boss_starved_mem(captured=[])
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    post.step(Screen([], None, '', kind='map'), mem, None, boss_dispatch=True)
    assert 'post_month_status' in _flow(mem)


def test_battle_resume_drops_a_scan_when_the_dispatch_is_starved():
    mem = _boss_starved_mem()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    post.resume_after_battle(mem, {'ally': 'ゼウス'})
    assert 'post_month_status' not in _flow(mem)
    assert any(r['decision'] == 'post_month_boss_scan_resume_dropped' for r in mem['_records'])


def test_battle_resume_keeps_a_scan_when_not_starved():
    mem = _boss_starved_mem(order_dispatch_since=10_000)
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'roster'
    state['names'] = ['ゼウス']
    post.resume_after_battle(mem, {'ally': 'ゼウス'})
    assert 'post_month_status' in _flow(mem)


def test_battle_resume_keeps_task_work_even_when_starved():
    mem = _boss_starved_mem()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'task_menu'
    state['job'] = {'kind': 'repair', 'general': 'ゼウス'}
    post.resume_after_battle(mem, {'ally': 'ゼウス'})
    assert 'post_month_status' in _flow(mem)
    assert not [r for r in mem['_records'] if r['decision'] == 'post_month_boss_scan_resume_dropped']


def test_post_month_releases_a_foreign_yes_no_prompt():
    """docich#7661: the Sugiyama concert invite sat 101 zero-input observations
    in wait_repair because every stage only answers its owned kinds and the
    prompt never reached yes_no_step."""
    invite = 'すずやまこうじろう たたかいのあいま おんがくで ひとを いやしてみませんか?うむッ!いかんッ!'
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'wait_repair'
    _flow(mem)['house'] = {'phase': 'castle_verify', 'chapter': 1, 'general': 'ゼウス',
                           'source': 'アルマムーン', 'age': 0, 'total': 0,
                           'seen': [], 'pending': [], 'castles': []}
    screen = Screen([], None, invite, kind='yes_no')
    assert post.step(screen, mem, None) is None
    # The stage survives; the scan resumes once the event is dismissed.
    assert state['stage'] == 'wait_repair'
    assert any(r['decision'] == 'post_month_yes_no_ceded' for r in mem['_records'])

    # Holding the same prompt is not re-recorded on every observation.
    before = len(mem['_records'])
    assert post.step(screen, mem, None) is None
    assert sum(1 for r in mem['_records'][before:] if r['decision'] == 'post_month_yes_no_ceded') == 0


def test_post_month_yes_no_release_clears_when_the_event_ends():
    mem = memory()
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state['stage'] = 'await_map'
    screen = Screen([], None, 'なにかのえらぶできごとうむッ!いかんッ!', kind='yes_no')
    assert post.step(screen, mem, None) is None
    assert state.get('yes_no_ceded')
    # The next non-yes/no frame clears the dedupe key so a repeated identical
    # prompt later in the same month is still recorded once more.
    post.step(Screen([], None, '', kind='map'), mem, None)
    assert 'yes_no_ceded' not in state


def _recall_on_castle(mem, *, tent_seen=False):
    state = _wait_recall_state(mem, name='ゼウス')
    state['statuses'] = {'ゼウス': {'location': 'camp'}, 'ヴィーナス': {'location': 'castle'}}
    state['dirty'] = ['ゼウス']
    _flow(mem)['recall'] = {
        'stage': 'menu', 'target': [140, 120], 'last_seen': [140, 120], 'steps': 1,
        'general': 'ゼウス', 'fort_actor': 'ゼウス', 'task_recall': True,
        'tent_seen': tent_seen}
    return state


def _castle_menu():
    return Screen([], (40, 184), 'しゅつげきステータス', kind='castle_menu')


def test_recall_that_opens_a_castle_reads_its_name_instead_of_retrying():
    # g1754 2026-12-22 18:30/18:35/18:38 チコリ: the camp recall's A opened a
    # castle menu, B closed it, and the task was queued again.
    mem = memory(month='2-12')
    state = _recall_on_castle(mem)
    assert post.step(_castle_menu(), mem, None) == []
    assert 'recall' not in _flow(mem)
    assert state['stage'] == 'locate_info'
    assert not mem.get('uncertain')
    assert not any(r['decision'] == 'retreat_recheck_unconfirmed' for r in mem['_records'])
    with patch.object(post, 'menu_to', return_value='here'):
        assert post.step(_castle_menu(), mem, None) == [pad('a')]
    assert post.step(native_castle_panel(residents=('ゼウス',)), mem, None) == [pad('b')]
    assert state['stage'] == 'process' and state['tasks'] == []
    assert 'ゼウス' in _world(mem)['garrison']['アルマムーン']
    assert state['statuses']['ゼウス']['location'] == 'castle'
    assert state['statuses']['ゼウス']['castle'] == 'アルマムーン'
    assert 'ゼウス' not in state['dirty']
    assert not any(r['decision'] in ('camp_recall_wrong_menu', 'post_month_recall_requeued')
                   for r in mem['_records'])


def test_recall_next_to_a_castle_does_not_place_the_camper_in_it():
    mem = memory(month='2-12')
    state = _recall_on_castle(mem, tent_seen=True)
    assert post.step(_castle_menu(), mem, None) == [pad('b')]   # the tent gets its retry
    assert _flow(mem)['recall']['stage'] == 'to_camp'
    _flow(mem)['recall']['stage'] = 'menu'
    assert post.step(_castle_menu(), mem, None) == []
    assert post.step(native_castle_panel(residents=('ヴィーナス',)), mem, None) == [pad('b')]
    assert state['stage'] == 'process' and state['tasks'] == []
    assert state['statuses']['ゼウス']['location'] == 'camp'
    assert 'ゼウス' not in _world(mem).get('garrison', {}).get('アルマムーン', [])


def test_a_fully_read_castle_without_him_never_houses_the_camper():
    # The cursor can hide his tent, so "no tent in view" alone is not proof.
    mem = memory(month='2-12')
    state = _recall_on_castle(mem)
    assert post.step(_castle_menu(), mem, None) == []
    assert post.step(native_castle_panel(residents=('ヴィーナス',)), mem, None) == [pad('b')]
    assert state['statuses']['ゼウス']['location'] == 'camp'
    # one resident is still unread here: the named SELECT stands
    mem = memory(month='2-12')
    state = _recall_on_castle(mem)
    assert post.step(_castle_menu(), mem, None) == []
    assert post.step(native_castle_panel(residents=('ヴィーナス',), total=2), mem, None) == [pad('b')]
    assert state['statuses']['ゼウス']['location'] == 'castle'
