"""Overdue marches must not invent a source-castle return.

Expiry drops an unbindable record but makes the general's location dirty;
the next monthly named-status scan rechecks their actual whereabouts.
"""
from docich.hanjuku.strategy import orders as O
from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.state.regions import world as _world, plan as _plan_region, sorties as _sorties, flow as _flow


def memory(age, status='overdue', garrison=None):
    return {'chapter': 6, 'tick': 50000, '_records': [], 'orders': {},
            'world': {'garrison': {'アルマムーン': [], 'アブダレ': []} if garrison is None else garrison,
                      'sorties': {'A:x:M1': {'general': 'ヘルメス', 'source': 'アルマムーン',
                                   'target': 'ボス', 'status': status,
                                   'tick': 50000 - age}}},
            'launched_orders': {}}


def test_a_spent_record_requires_monthly_location_verification():
    mem = memory(age=O.SPENT_SORTIE_TICKS + 1)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _world(mem)['garrison']['アルマムーン'] == []
    assert 'ヘルメス' in _world(mem)['general_location_unknown']
    assert [r for r in mem['_records'] if r['decision'] == 'sortie_record_expired']


def test_a_recent_overdue_record_is_kept():
    mem = memory(age=O.SPENT_SORTIE_TICKS - 1)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']
    assert _world(mem)['garrison']['アルマムーン'] == []


def test_a_general_already_placed_elsewhere_is_not_duplicated():
    mem = memory(age=O.SPENT_SORTIE_TICKS + 1)
    _world(mem)['garrison']['アブダレ'] = ['ヘルメス']
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _world(mem)['garrison']['アルマムーン'] == []
    assert _world(mem)['garrison']['アブダレ'] == []
    assert _world(mem)['general_location_unknown'] == ['ヘルメス']


def test_an_unread_source_does_not_invent_a_return():
    mem = memory(age=O.SPENT_SORTIE_TICKS + 1, garrison={'アルマムーン': None, 'アブダレ': []})
    O._expire_spent_sorties(mem)
    assert _world(mem)['garrison']['アルマムーン'] is None
    assert _world(mem)['general_location_unknown'] == ['ヘルメス']


def test_a_zombie_march_is_expired_with_the_overdue_ones():
    # Expiry releases the record, but not the unverified general.
    mem = memory(age=O.SPENT_SORTIE_TICKS + 1, status='en_route')
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _world(mem)['garrison']['アルマムーン'] == []
    assert _world(mem)['general_location_unknown'] == ['ヘルメス']


def test_a_recent_march_is_kept():
    mem = memory(age=O.SPENT_SORTIE_TICKS - 1, status='en_route')
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']


def test_a_planned_zombie_expires_past_twice_the_window():
    # g1133 2026-11-05: グレナデン stayed launched_unconfirmed for 9689
    # observations while every plan kept the step.
    mem = memory(age=2 * O.SPENT_SORTIE_TICKS + 1, status='launched_unconfirmed')
    _plan_region(mem)['chart_plan'] = {'orders': [{'step': 'A:x:M1', 'general': 'ヘルメス',
                                     'source': 'アルマムーン', 'target': 'ボス'}]}
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']


def test_a_planned_record_inside_twice_the_window_is_kept():
    mem = memory(age=O.SPENT_SORTIE_TICKS + 1, status='launched_unconfirmed')
    _plan_region(mem)['chart_plan'] = {'orders': [{'step': 'A:x:M1', 'general': 'ヘルメス',
                                     'source': 'アルマムーン', 'target': 'ボス'}]}
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']


def observed(age, location, delta, *, observed=True):
    mem = memory(age=age, status='en_route')
    mem['general_statuses'] = {'statuses': {'ヘルメス': {
        'location': location, 'location_observed': observed,
        'tick': _world(mem)['sorties']['A:x:M1']['tick'] + delta}}}
    return mem


def test_a_camp_read_after_departure_ends_the_march_early():
    # g1133 2026-11-06: デュオニソス camped after a retreat while his boss
    # sortie stayed en_route until the 3200-tick window.
    mem = observed(age=200, location='camp', delta=50)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert 'ヘルメス' in _world(mem)['garrison']['アルマムーン']
    assert any(r['decision'] == 'sortie_record_observed_ended' for r in mem['_records'])


def test_a_castle_read_after_departure_ends_the_march_early():
    mem = observed(age=200, location='castle', delta=50)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert 'ヘルメス' in _world(mem)['garrison']['アルマムーン']


def test_a_status_read_before_departure_does_not_end_the_march():
    mem = observed(age=200, location='camp', delta=-50)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']
    assert _world(mem)['garrison']['アルマムーン'] == []


def test_a_march_reading_does_not_end_the_march():
    mem = observed(age=200, location='march', delta=50)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']


def test_an_unobserved_location_does_not_end_the_march():
    mem = observed(age=200, location='camp', delta=50, observed=False)
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']


def test_a_march_read_after_departure_restarts_the_window():
    # g1133 2026-11-06: boss marchers read しんぐんちゅうです at 111501-111545
    # near the 2400-tick relaunch window, still walking.
    mem = observed(age=O.SPENT_SORTIE_TICKS + 1, location='march', delta=200)
    sortie = _world(mem)['sorties']['A:x:M1']
    refreshed_tick = sortie['tick'] + 200
    O._refresh_live_marches(mem)
    assert _world(mem)['sorties']['A:x:M1']['tick'] == refreshed_tick
    assert any(r['decision'] == 'sortie_march_refreshed' for r in mem['_records'])
    # The expiry window now counts from the measured reading, not the launch.
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' in _world(mem)['sorties']


def test_a_march_read_before_departure_does_not_restart_the_window():
    mem = observed(age=200, location='march', delta=-50)
    original = _world(mem)['sorties']['A:x:M1']['tick']
    O._refresh_live_marches(mem)
    assert _world(mem)['sorties']['A:x:M1']['tick'] == original
    assert not any(r['decision'] == 'sortie_march_refreshed' for r in mem['_records'])


def test_a_camp_read_does_not_restart_the_window():
    mem = observed(age=200, location='camp', delta=50)
    original = _world(mem)['sorties']['A:x:M1']['tick']
    O._refresh_live_marches(mem)
    assert _world(mem)['sorties']['A:x:M1']['tick'] == original
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']


def test_the_march_refresh_is_recorded_once():
    mem = observed(age=O.SPENT_SORTIE_TICKS + 1, location='march', delta=200)
    O._refresh_live_marches(mem)
    O._refresh_live_marches(mem)
    records = [r for r in mem['_records'] if r['decision'] == 'sortie_march_refreshed']
    assert len(records) == 1


def test_overdue_transition_marks_only_the_actor_dirty_for_next_month():
    mem = memory(age=300, status='en_route')
    mem['month'] = '3-6'
    mem['general_statuses'] = {
        'scope': [6, '3-5'], 'identity': None, 'complete': True,
        'statuses': {
            'ヘルメス': {'location': 'castle', 'castle': 'アルマムーン'},
            'ゼウス': {'location': 'castle', 'castle': 'アルマムーン'},
        },
        'dirty': {},
    }
    _world(mem)['garrison']['アルマムーン'] = ['ヘルメス', 'ゼウス']
    sortie = _world(mem)['sorties']['A:x:M1']
    sortie['status'] = 'overdue'
    O._queue_overdue_location_recheck(mem, sortie)
    O._queue_overdue_location_recheck(mem, sortie)
    assert mem['general_statuses']['dirty'] == {'ヘルメス': ['location']}
    assert _world(mem)['garrison']['アルマムーン'] == ['ゼウス']
    assert _world(mem)['general_location_unknown'] == ['ヘルメス']
    assert len([r for r in mem['_records']
                if r['decision'] == 'sortie_location_recheck_queued']) == 1
    post.arm(mem)
    assert _flow(mem)['post_month_status']['dirty'] == ['ヘルメス']
    assert 'ゼウス' not in _flow(mem)['post_month_status']['dirty']


def test_expiry_cannot_erase_the_next_month_recheck():
    mem = memory(age=O.SPENT_SORTIE_TICKS + 1)
    mem['month'] = '3-6'
    mem['general_statuses'] = {
        'scope': [6, '3-5'], 'identity': None, 'complete': True,
        'statuses': {'ヘルメス': {'location': 'castle', 'castle': 'アルマムーン'}},
        'dirty': {},
    }
    O._expire_spent_sorties(mem)
    assert _world(mem)['sorties'] == {}
    assert mem['general_statuses']['dirty'] == {'ヘルメス': ['location']}
    post.arm(mem)
    assert _flow(mem)['post_month_status']['dirty'] == ['ヘルメス']


def test_a_kept_boss_camp_reopens_the_order_same_month():
    # docich#3515 (g1133 2026-11-06): アルテミス stayed en_route after kept
    # while camped at home. The observed camp must not strand the order
    # launched with no sortie; it reopens it at once.
    mem = observed(age=200, location='camp', delta=50)
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched'}
    _world(mem)['sorties']['A:x:M1']['launch_kept'] = True
    from docich.hanjuku.state.regions import flow as _flow
    _flow(mem)['launch_probe'] = {'A:x:M1': {'general': 'ヘルメス', 'source': 'アルマムーン',
                   'target': 'ボス', 'reads': 3, 'blind': True, 'kept': True, 'tick': 49900}}
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert 'ヘルメス' in _world(mem)['garrison']['アルマムーン']
    assert any(r['decision'] == 'sortie_launch_unverified' for r in mem['_records'])


def test_a_confirmed_boss_camp_does_not_reopen():
    # #3500 retreat: a confirmed launch that camped after an encounter
    # discards only; reopening it would double-send the wave.
    mem = observed(age=200, location='camp', delta=50)
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched'}
    _world(mem)['sorties']['A:x:M1']['launch_confirmed'] = True
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _plan_region(mem)['orders']['A:x:M1'] == 'launched'
    assert not any(r['decision'] == 'sortie_launch_unverified' for r in mem['_records'])


def test_an_unconfirmed_normal_castle_order_reopens_on_a_measured_camp():
    # docich#5626 (live g1342 ch8 14-5): ポワソン's attack on the ordinary
    # castle いちじょうだに stayed 'launched_unconfirmed' after his camp at
    # the target measured-ended the record — neither the kept-launch reopen
    # nor the chapter-4/boss re-arms applied, so the step could never retry
    # or settle. An unconfirmed order status is itself an unverified launch.
    mem = observed(age=200, location='camp', delta=50)
    _world(mem)['sorties']['A:x:M1'].update(status='launched_unconfirmed', target='アブダレ')
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched_unconfirmed'}
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert any(r['decision'] == 'sortie_launch_unverified' for r in mem['_records'])


def test_an_unsent_picker_cancellation_does_not_spend_the_launch_miss_budget():
    # docich#6559: launched_unconfirmed means the destination picker closed
    # before a send was journaled. The measured return home is therefore the
    # cancellation itself, not a confirmed launch whose unit failed to appear.
    mem = observed(age=200, location='camp', delta=50)
    _world(mem)['sorties']['A:x:M1'].update(status='launched_unconfirmed', target=None,
                                             planned_target='アブダレ')
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched_unconfirmed'}
    from docich.hanjuku.state.regions import flow as _flow
    _flow(mem)['launch_miss'] = {'A:x:M1': 1}
    O._expire_spent_sorties(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert _flow(mem)['launch_miss']['A:x:M1'] == 1
    assert any(r['decision'] == 'sortie_launch_unverified' for r in mem['_records'])
    assert not any(r['decision'] == 'sortie_launch_failed' for r in mem['_records'])


def test_a_sent_unconfirmed_reopen_is_bounded_by_the_miss_limit():
    # A kept/blind launch probe means a send was being verified; repeated
    # campsite evidence still fails that genuine unconfirmed launch instead of
    # cycling forever.
    mem = observed(age=200, location='camp', delta=50)
    _world(mem)['sorties']['A:x:M1'].update(status='launched_unconfirmed', target='アブダレ',
                                             launch_kept=True)
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched_unconfirmed'}
    from docich.hanjuku.state.regions import flow as _flow
    _flow(mem)['launch_miss'] = {'A:x:M1': 1}
    O._expire_spent_sorties(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'failed'
    assert _flow(mem)['launch_miss']['A:x:M1'] == 2
    assert any(r['decision'] == 'sortie_launch_failed' for r in mem['_records'])


def test_a_dead_plan_step_keeps_its_retry_copy_when_reopened():
    # The step is not in the current chart_plan, so next_order can only
    # re-dispatch it through world.launched_orders — the reopen must keep it.
    mem = observed(age=200, location='camp', delta=50)
    _world(mem)['sorties']['A:x:M1'].update(status='launched_unconfirmed', target='アブダレ')
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched_unconfirmed'}
    mem['launched_orders'] = {'A:x:M1': {'step': 'A:x:M1', 'general': 'ヘルメス',
                                       'source': 'アルマムーン', 'target': 'アブダレ',
                                       'purpose': 'attack'}}
    O._expire_spent_sorties(mem)
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert 'A:x:M1' in (_world(mem).get('launched_orders') or {})


def test_a_pending_order_state_is_not_reopened_by_a_measured_camp():
    # A step no longer counted launched keeps its own status; only the
    # launched/launched_unconfirmed steps are settled here.
    mem = observed(age=200, location='camp', delta=50)
    _world(mem)['sorties']['A:x:M1'].update(status='en_route', target='アブダレ')
    _plan_region(mem)['orders'] = {'A:x:M1': 'pending'}
    O._expire_spent_sorties(mem)
    assert 'A:x:M1' not in _world(mem)['sorties']
    assert _plan_region(mem)['orders']['A:x:M1'] == 'pending'
    assert not any(r['decision'] == 'sortie_launch_unverified' for r in mem['_records'])


def test_a_move_status_at_the_owned_target_is_arrival_not_a_failed_launch():
    # docich#5737: a move into our own castle draws no unit marker and no
    # entry message. The monthly status naming that destination is the
    # successful arrival; treating it as "the general never left" reopens and
    # eventually fails a completed transfer.
    mem = observed(age=200, location='castle', delta=50)
    mem['captured'] = ['キカンドン']
    mem['general_statuses']['statuses']['ヘルメス']['castle'] = 'キカンドン'
    _world(mem)['sorties']['A:x:M1'].update(
        status='en_route', target='キカンドン', purpose='move')
    _plan_region(mem)['orders'] = {'A:x:M1': 'launched'}
    from docich.hanjuku.state.regions import flow as _flow
    _flow(mem)['launch_probe'] = {'A:x:M1': {'general': 'ヘルメス', 'source': 'アルマムーン',
                   'target': 'キカンドン', 'reads': 1, 'blind': True, 'tick': 49900}}
    _flow(mem)['launch_miss'] = {'A:x:M1': 1}
    O._expire_spent_sorties(mem)
    sortie = _world(mem)['sorties']['A:x:M1']
    assert sortie['status'] == 'arrived'
    assert sortie['launch_confirmed'] is True
    assert _plan_region(mem)['orders']['A:x:M1'] == 'failed'
    assert 'A:x:M1' not in (_flow(mem).get('launch_probe') or {})
    assert 'A:x:M1' not in (_flow(mem).get('launch_miss') or {})
    assert 'ヘルメス' not in _world(mem)['garrison']['アルマムーン']
    assert any(r['decision'] == 'sortie_move_arrival_observed' for r in mem['_records'])
    assert not any(r['decision'] == 'sortie_record_observed_ended' for r in mem['_records'])
    assert not any(r['decision'] == 'sortie_launch_unverified' for r in mem['_records'])
    assert not any(r['decision'] == 'sortie_launch_failed' for r in mem['_records'])
