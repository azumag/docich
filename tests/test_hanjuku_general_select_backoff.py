"""S1/S2: a full selection budget must not revive forever in one chapter.

The observation/confirm budget, the general-list hold budget and the sortie
hold budget are all finite per attempt, but a rebuilt plan re-issued the same
logical sortie with fresh counters. One logical sortie now keeps a strike
count: a second strike arms a bounded backoff before ``_ready`` may run that
selection again, and a proven selection (cards/confirm), a confirmed launch or
the chapter change clears the count. S2 keeps the A receipt across a later
hold so an A that never moved the list is still counted as an unconfirmed
visit.
"""
from docich import hanjuku_policy as policy
from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy
from docich.hanjuku.flows import sortie_retry_guard
from docich.hanjuku_screen import Screen
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import orders as orders_module
from docich.hanjuku.strategy.campaign import _reset_chapter_scope

from test_hanjuku_general_list_recovery import general_list
from test_hanjuku_general_select_budget import (_off_chart_memory, backout,
                                                chapter1_memory)
from test_hanjuku_hero_guard import boss_memory
from test_hanjuku_sortie_evidence import measured_card_select, selected_list

KEY = '6|オケアナ|セレーネ|attack'
LIST = ['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー']


def _rearm(mem, step):
    _plan_region(mem)['active'] = step
    _plan_region(mem)['orders'][step] = 'pending'


def _exhaust(screen, mem, limit=80):
    """Drive deploy_step until the selection budget backs out."""
    for _ in range(limit):
        mem['tick'] += 1
        if backout(policy.deploy_step(screen, mem)):
            return True
    return False


def _backoff_records(mem):
    return [r for r in mem.get('_records') or ()
            if r['decision'] == 'sortie_select_backoff']


def test_a_released_sortie_still_waits_for_the_backoff_before_reopening():
    mem, order = _off_chart_memory('A:x:Mabc')
    screen = general_list(LIST, row=1)
    assert _exhaust(screen, mem)
    assert mem['general_select_strikes'][KEY]['count'] == 1
    # One strike alone tries at once; the guard, not the backoff, is what
    # currently suppresses the unchanged fingerprint.
    assert deploy._general_select_backoff_ticks(1) == 0
    assert deploy._general_select_backoff_active(order, mem) is False

    # A changed garrison releases the equivalent-sortie guard. The next time
    # the same logical selection spends its budget it earns a second strike.
    _world(mem)['garrison'] = {'オケアナ': ['ピスタチオ', 'ゼウス']}
    second = {**order, 'step': 'A:y:Mabc', 'after': None}
    _plan_region(mem)['chart_plan']['orders'].append(second)
    assert sortie_retry_guard._equivalent_cancel_suppressed(second, mem) is False
    _rearm(mem, 'A:y:Mabc')
    assert _exhaust(screen, mem)
    entry = mem['general_select_strikes'][KEY]
    assert entry['count'] == 2
    records = _backoff_records(mem)
    assert len(records) == 1
    assert records[0]['observed_metric'] == {'key': KEY, 'strikes': 2,
                                             'wait_ticks': 600}

    # A second world change releases the guard again, but the backoff is an
    # AND with it: ready stays False for 599 ticks and opens on the 600th.
    _world(mem)['garrison'] = {'オケアナ': ['ラズベリー']}
    third = {**order, 'step': 'A:z:Mabc', 'after': None}
    _plan_region(mem)['chart_plan']['orders'].append(third)
    _rearm(mem, 'A:z:Mabc')
    mem['tick'] = entry['tick'] + 599
    assert orders_module._ready(third, mem) is False
    mem['tick'] = entry['tick'] + 600
    assert orders_module._ready(third, mem) is True
    # No second arming record for the same (key, count).
    assert len(_backoff_records(mem)) == 1


def test_the_backoff_grows_to_a_cap_and_never_stops_the_sortie_forever():
    mem, order = _off_chart_memory('A:x:Mabc')
    screen = general_list(LIST, row=1)
    for _ in range(6):
        assert _exhaust(screen, mem)
        _rearm(mem, order['step'])
    entry = mem['general_select_strikes'][KEY]
    assert entry['count'] == 6
    waits = [deploy._general_select_backoff_ticks(n) for n in range(1, 9)]
    assert waits == [0, 600, 1200, 2400, 2400, 2400, 2400, 2400]
    assert max(waits) == 2400
    # Five wait armings, one per (key, count 2..6); all bounded.
    records = _backoff_records(mem)
    assert [r['observed_metric']['strikes'] for r in records] == [2, 3, 4, 5, 6]
    assert max(r['observed_metric']['wait_ticks'] for r in records) == 2400

    _world(mem)['garrison'] = {'オケアナ': ['ピスタチオ']}
    ready_order = {**order, 'after': None}
    mem['tick'] = entry['tick'] + 2399
    assert orders_module._ready(ready_order, mem) is False
    mem['tick'] = entry['tick'] + 2400
    assert orders_module._ready(ready_order, mem) is True


def test_reaching_the_cards_clears_the_strike_after_the_first_gate_opens():
    mem, order = _off_chart_memory('A:x:Mabc')
    screen = general_list(LIST, row=1)
    assert _exhaust(screen, mem)
    assert mem['general_select_strikes'][KEY]['count'] == 1
    # The single strike waits zero ticks: the backoff gate is open.
    assert deploy._general_select_backoff_active(order, mem) is False

    order['cards'] = ()
    _rearm(mem, 'A:x:Mabc')
    mem['tick'] += 1
    policy.deploy_step(measured_card_select(), mem)
    assert KEY not in (mem.get('general_select_strikes') or {})


def test_a_confirmed_launch_clears_the_strikes():
    mem, order = _off_chart_memory('A:x:Mabc')
    screen = general_list(LIST, row=1)
    for _ in range(2):
        assert _exhaust(screen, mem)
        _rearm(mem, order['step'])
    assert mem['general_select_strikes'][KEY]['count'] == 2

    step = order['step']
    _plan_region(mem)['orders'][step] = 'launched_unconfirmed'
    _plan_region(mem)['active'] = step
    _world(mem).setdefault('sorties', {})[step] = {
        'step': step, 'general': 'ピスタチオ',
        'source': 'オケアナ', 'target': 'セレーネ',
        'status': 'launched_unconfirmed'}
    # Past the bounded "open the list" presses, the readable source list
    # proves the general left: the launch is confirmed and the episode ends.
    mem['sortie_verify_open'] = {step: deploy.VERIFY_LIST_OPEN_LIMIT}
    # Only the explicit empty-list message proves the departure; a
    # nonempty panel missing the name is a partial read.
    departure = general_list(['おりません'])
    assert policy.deploy_step(departure, mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders'][step] == 'launched'
    assert KEY not in (mem.get('general_select_strikes') or {})


def test_an_on_chart_step_cannot_reopen_during_the_backoff():
    mem = chapter1_memory()
    screen = general_list(['アルファルファ', 'ココット', 'ゼウス', 'ラズベリー'], row=1)
    assert _exhaust(screen, mem)
    assert mem['general_select_strikes']['1-C1']['count'] == 1

    # The failed/re-armed step's next observation proves the list came back
    # and fails it once (no new budget is spent).
    _rearm(mem, '1-C1')
    assert backout(policy.deploy_step(screen, mem))

    # A fresh budget spends again and earns the second strike: the wait arms.
    _rearm(mem, '1-C1')
    assert _exhaust(screen, mem)
    entry = mem['general_select_strikes']['1-C1']
    assert entry['count'] == 2
    _rearm(mem, '1-C1')
    mem['tick'] = entry['tick'] + 1
    order = orders_module._order(mem)
    assert order is not None and order['step'] == '1-C1'
    assert orders_module._ready(order, mem) is False


def test_a_hold_after_an_a_still_counts_as_an_unconfirmed_visit():
    mem, order = _off_chart_memory('A:x:Mabc')
    order['cards'] = ()
    selected = general_list(LIST, row=1)
    unreadable = general_list(LIST, row=1)
    unreadable.hand = None

    actions = None
    for _ in range(6):
        actions = policy.deploy_step(selected, mem)
        if backout(actions):
            break
        assert actions == [policy.pad('a')]
        mem['tick'] += 1
        assert policy.deploy_step(unreadable, mem) == []
        mem['tick'] += 3

    watch = mem['general_select_watch'][KEY]
    assert backout(actions)
    assert watch['state'] == 'exhausted'
    assert watch['unconfirmed_visits'] == deploy.GENERAL_SELECT_UNCONFIRMED_VISIT_LIMIT
    assert [r for r in mem['_records']
            if r['decision'] == 'general_select_exhausted'][-1]['reason'] == \
        'Aを送った来訪が一覧の遷移に至らないまま繰り返されている'


def test_a_companion_hold_that_sent_no_a_is_not_an_unconfirmed_visit():
    order, mem = boss_memory()
    step = order['step']
    for _ in range(6):
        _rearm(mem, step)
        assert policy.deploy_step(selected_list([deploy.NAME]), mem) == \
            [policy.pad('b'), policy.pad('b')]
        mem['tick'] += 3

    watch = mem['general_select_watch'][step]
    assert watch['unconfirmed_visits'] == 0
    assert watch['visit_sent_a'] is False
    assert 'general_select_exhausted' not in [r['decision'] for r in mem['_records']]


def test_the_strike_table_is_capped_and_chapter_scoped():
    mem = {'chapter': 1, 'tick': 100}
    for index in range(18):
        mem['tick'] += 1
        deploy._note_general_select_strike(
            mem, {'step': f'S{index}', 'source': 'ホーム', 'target': 'ボス'})
    strikes = mem['general_select_strikes']
    assert len(strikes) == deploy.GENERAL_SELECT_STRIKE_LIMIT == 16
    assert 'S0' not in strikes and 'S1' not in strikes
    assert 'S17' in strikes

    _reset_chapter_scope(mem)
    assert 'general_select_strikes' not in mem


def _unclassified_confirm_memory():
    """A boss order whose card/confirm screen is held as unclassified.

    No cached ``sortie_general`` means the boss confirm has no actor proof and
    ``_hold_deploy`` keeps holding the same screen, so the deploy hold budget
    is the only bound that fires.
    """
    mem, order = _off_chart_memory('A:x:Mabc')
    order.update(target='ボス', general='ゼウス', cards=[], after=None)
    mem['captured'] = [c for c in chart.castles(6) if c != 'ボス']
    _rearm(mem, order['step'])
    return mem, order


def _abandon_unclassified_confirm(mem, order):
    """Observe the same unreadable confirm until ``sortie_hold_abandoned``."""
    screen = Screen(lines=[], text='', kind='sortie_confirm', hand=None)
    for _ in range(deploy.DEPLOY_HOLD_LIMIT + 1):
        mem['tick'] += 1
        policy.deploy_step(screen, mem)


def test_an_abandoned_confirm_hold_keeps_escalating_its_strike():
    mem, order = _unclassified_confirm_memory()
    # The list visit creates the selection watch; the first confirm screen is
    # the proven list -> cards crossing and sets ``cards_seen``.
    mem['tick'] += 1
    policy.deploy_step(general_list(LIST, row=1), mem)
    mem['tick'] += 1
    policy.deploy_step(Screen(lines=[], text='', kind='sortie_confirm', hand=None), mem)
    key = deploy._general_select_key(order, mem)
    assert mem['general_select_watch'][key]['cards_seen'] is True

    _abandon_unclassified_confirm(mem, order)
    assert mem['general_select_strikes'][key]['count'] == 1
    assert [r['decision'] for r in mem['_records']].count('sortie_hold_abandoned') == 1

    # Re-issued with the same logical identity while the confirm screen stays
    # on screen: the next abandon must not reset the count to one again.
    _rearm(mem, order['step'])
    _abandon_unclassified_confirm(mem, order)
    entry = mem['general_select_strikes'][key]
    assert entry['count'] == 2
    assert [r['decision'] for r in mem['_records']].count('sortie_hold_abandoned') == 2

    # Two strikes arm the 600-tick wait: the next re-issue stays gated until
    # the schedule ends.
    _rearm(mem, order['step'])
    mem['tick'] = entry['tick'] + 599
    assert orders_module._ready(order, mem) is False
    mem['tick'] = entry['tick'] + 600
    assert orders_module._ready(order, mem) is True


def test_a_regressed_clock_cannot_extend_the_backoff():
    mem, order = _off_chart_memory('A:x:Mabc')
    key = deploy._general_select_key(order, mem)
    # A restored/regressed clock leaves the strike row in the future; the wait
    # must read as over instead of restarting the full capped schedule.
    mem['general_select_strikes'] = {key: {'count': 4, 'tick': 10000,
                                           'chapter': 6}}
    mem['tick'] = 0
    assert deploy._general_select_backoff(order, mem) == (4, 2400, 0)
    assert deploy._general_select_backoff_active(order, mem) is False
    # A missing tick is the same "no forward clock" case.
    mem.pop('tick')
    assert deploy._general_select_backoff(order, mem) == (4, 2400, 0)
    # The remaining wait never exceeds the cap.
    mem['tick'] = 10000 + (deploy.GENERAL_SELECT_BACKOFF_MAX_TICKS - 1)
    assert deploy._general_select_backoff(order, mem) == (4, 2400, 1)
