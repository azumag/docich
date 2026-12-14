"""The roster jump (X -> しょうぐん) has a cross-general total budget.

The old skip was per general (200 ticks, or 3600 after an absent target), so
two or three overdue boss marches re-armed each other forever. A global start
gap, a per-sortie trip limit and the recall arm sharing map's candidate rule
bound it. A failed walk on the all-generals roster also used to return no
input and hold the field for ~150 s; it now closes that roster with B.
"""
import pytest

from docich.hanjuku.flows import map as M
from docich.hanjuku.flows import recall as R
from docich.hanjuku.flows import deploy
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.os_layer.screen import Screen
from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import flow as _flow, plan as _plan_region
from test_hanjuku_general_list_recovery import general_list


def _retire_pending_orders(mem):
    """No dispatchable orders: these tests isolate jump budgeting.

    Under the legacy test chart the base chart orders would otherwise be
    pending and arm ``order_dispatch_starved`` once their wait matures,
    suppressing every candidate through the dispatch gate in
    ``general_jump_candidate``.  (Production runs mechanical orders; the
    starved-yield arming itself is pinned in
    tests/test_hanjuku_boss_dispatch_starved.py.)
    """
    status = _plan_region(mem).setdefault('orders', {})
    for order in chart.orders(mem.get('chapter') or 6):
        status.setdefault(order['step'], 'done')
    return mem


def jump_memory(count=3):
    sorties = {}
    for index in range(count):
        sorties[f'S{index + 1}'] = {
            'general': ('ピスタチオ', 'ゼウス', 'ココット')[index % 3],
            'target': 'ボス', 'status': 'overdue', 'tick': 100 + index,
        }
    mem = {'chapter': 6, 'tick': 1000, '_records': [],
           'world': {'sorties': sorties}}
    return _retire_pending_orders(mem)


def start_and_fail(mem, tick, screen):
    """Start the candidate jump at ``tick`` and fail at its menu open."""
    mem['tick'] = tick
    candidate = M.general_jump_candidate(mem)
    if candidate is None:
        return None
    step, general = candidate
    mem['general_jump'] = {'general': general, 'phase': 'menu', 'age': 0,
                           'total': 0, 'scrolls': 0, 'menu_presses': 0,
                           'step': step}
    mem['tick'] = tick + 12
    M._end_general_jump(screen, mem, 'menu_not_open')
    return step


def test_a_second_jump_does_not_start_within_the_global_gap():
    mem = jump_memory(3)
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')
    mem['tick'] = 1000 + M.GENERAL_JUMP_GLOBAL_GAP - 1
    assert M.general_jump_candidate(mem) is None
    mem['tick'] = 1000 + M.GENERAL_JUMP_GLOBAL_GAP
    assert M.general_jump_candidate(mem) is not None


def test_one_sortie_stops_after_three_trips_until_its_tick_changes():
    mem = jump_memory(1)
    starts = []
    for tick in (1000, 1700, 2400):
        mem['tick'] = tick
        starts.append(M.general_jump_candidate(mem))
    assert all(start == ('S1', 'ピスタチオ') for start in starts)
    mem['tick'] = 3100
    assert M.general_jump_candidate(mem) is None
    assert [r for r in mem['_records']
            if r['decision'] == 'general_jump_budget_spent']
    # The next march observation is a new trip window.
    mem['world']['sorties']['S1']['tick'] = 9999
    mem['tick'] = 3800
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')


def test_a_failed_global_roster_walk_closes_the_roster(monkeypatch):
    rows = [(168, 39, 'ピスタチオ'), (168, 55, 'ゼウス'), (168, 71, 'ココット')]
    monkeypatch.setattr(M, '_options', lambda screen: rows)
    mem = jump_memory(1)
    mem['general_jump'] = {'general': 'ピスタチオ', 'phase': 'list', 'age': 5,
                           'total': 10, 'scrolls': 40, 'seen': ['ゼウス']}
    screen = Screen([], None, '', kind='text')
    assert M._end_general_jump(screen, mem, 'general_missing') == [M.pad('b')]
    assert mem['general_jump_last'] == {'why': 'general_missing',
                                        'tick': mem['tick']}


def test_a_non_roster_text_screen_is_not_backed_out_of(monkeypatch):
    monkeypatch.setattr(M, '_options', lambda screen: [])
    mem = jump_memory(1)
    mem['general_jump'] = {'general': 'ピスタチオ', 'phase': 'list', 'age': 5,
                           'total': 10, 'scrolls': 40, 'seen': []}
    screen = Screen([], None, '', kind='text')
    assert M._end_general_jump(screen, mem, 'limit') == []


def test_the_recall_arm_shares_the_same_budget_and_dispatch_gate(monkeypatch):
    mem = jump_memory(1)
    frame = Frame(1, 1, b'\x00\x00\x00')
    screen = Screen([], None, '', kind='map')
    monkeypatch.setattr(R, 'own_camps', lambda frame: [{'target': (1, 2)}])
    monkeypatch.setattr(R, '_filter_recall_skip', lambda mem, camps: camps)
    monkeypatch.setattr(R, 'camp_stays', lambda mem: True)
    monkeypatch.setattr(R, 'castle_roofs', lambda frame: [{'box': (0, 0, 1, 1)}])
    monkeypatch.setattr(R, '_camp_inside_roof', lambda camp, roofs: False)
    monkeypatch.setattr(R, '_month_end_soon', lambda mem: False)

    assert R._camp_recall_step(screen, mem, frame) == []
    assert mem['general_jump']['general'] == 'ピスタチオ'
    assert [r for r in mem['_records'] if r['decision'] == 'camp_revisit']

    started = mem['general_jump_budget']['last_start']
    mem.pop('general_jump')
    mem['tick'] = started + 100
    R._camp_recall_step(screen, mem, frame)
    assert 'general_jump' not in mem
    assert mem['general_jump_budget']['last_start'] == started
    _flow(mem).pop('recall', None)       # the fallback recall owns that frame

    mem['tick'] = started + M.GENERAL_JUMP_GLOBAL_GAP
    R._camp_recall_step(screen, mem, frame)
    assert mem['general_jump']['general'] == 'ピスタチオ'

    mem.pop('general_jump')
    _flow(mem).pop('recall', None)
    mem['tick'] = started + 2 * M.GENERAL_JUMP_GLOBAL_GAP
    monkeypatch.setattr(M, 'order_dispatch_starved', lambda mem: True)
    R._camp_recall_step(screen, mem, frame)
    assert 'general_jump' not in mem


def test_a_march_whose_marker_never_changes_rearms_after_the_ttl():
    """Optional 2: a frozen march must not stay capped until the chapter ends."""
    mem = jump_memory(1)
    for tick in (1000, 1700, 2400):
        mem['tick'] = tick
        assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')
    mem['tick'] = 3100
    assert M.general_jump_candidate(mem) is None

    mem['tick'] = 1000 + M.GENERAL_JUMP_BUDGET_TTL
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')
    assert mem['general_jump_budget']['sorties']['S1']['count'] == 1


def test_a_new_month_rearms_the_per_sortie_trips():
    mem = jump_memory(1)
    mem['month'] = 1
    for tick in (1000, 1700, 2400):
        mem['tick'] = tick
        assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')
    mem['tick'] = 3100
    assert M.general_jump_candidate(mem) is None

    mem['month'] = 2
    mem['tick'] = 3200
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')
    assert mem['general_jump_budget']['month'] == 2


def test_a_month_change_inside_the_global_gap_keeps_the_start_closed():
    """N1: a real month (~320 ticks) is shorter than the 600-tick gap."""
    mem = jump_memory(1)
    mem['month'] = '6-4'
    mem['tick'] = 1000
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')

    mem['month'] = '6-5'
    for tick in range(1001, 1000 + M.GENERAL_JUMP_GLOBAL_GAP):
        mem['tick'] = tick
        assert M.general_jump_candidate(mem) is None
    mem['tick'] = 1000 + M.GENERAL_JUMP_GLOBAL_GAP
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')


def test_an_alternating_month_header_still_starts_at_most_once_per_gap():
    """N1: the A/B header flicker must not become a per-tick budget reset."""
    mem = jump_memory(1)
    starts = []
    for tick in range(1000, 4001):
        mem['tick'] = tick
        mem['month'] = '6-5' if (tick // 50) % 2 else '6-4'
        if M.general_jump_candidate(mem) is not None:
            starts.append(tick)
    assert starts[0] == 1000
    assert all(after - before >= M.GENERAL_JUMP_GLOBAL_GAP
               for before, after in zip(starts, starts[1:])), starts


def test_spent_march_rows_are_bounded_and_dropped_with_their_sortie():
    mem = jump_memory(12)
    budget = mem.setdefault('general_jump_budget', {'month': None})
    rows = budget['sorties'] = {
        f'S{index + 1}': {'tick0': index, 'status': 'overdue', 'count': 3,
                          'reported': True, 'tick': 1000 + index}
        for index in range(12)}
    M._general_jump_budget(mem)
    assert len(rows) == M.GENERAL_JUMP_BUDGET_STEPS

    # A sortie that is no longer live takes its spent counter with it.
    mem['world']['sorties'].pop(next(iter(rows)))
    M._general_jump_budget(mem)
    assert len(rows) == M.GENERAL_JUMP_BUDGET_STEPS - 1


def test_every_starved_march_gets_a_turn_when_the_menu_keeps_failing():
    """The first overdue march must not take every 600-tick slot.

    A failed roster walk is skipped for 200 ticks, but the next start is a
    global 600 ticks away. The static roster order put the first march back at
    the front after its skip expired, so the second and third never started.
    """
    mem = jump_memory(3)
    mem['month'] = 1
    screen = Screen([], None, '', kind='map')
    slots = [start_and_fail(mem, tick, screen)
             for tick in range(1000, 1000 + 6 * M.GENERAL_JUMP_GLOBAL_GAP,
                               M.GENERAL_JUMP_GLOBAL_GAP)]
    assert slots == ['S1', 'S2', 'S3', 'S1', 'S2', 'S3']


def test_the_turn_order_survives_a_month_change_every_320_ticks():
    """The per-sortie trip rows reset monthly; the start order must not."""
    mem = jump_memory(3)
    screen = Screen([], None, '', kind='map')
    slots = []
    for offset in range(0, 6 * M.GENERAL_JUMP_GLOBAL_GAP,
                        M.GENERAL_JUMP_GLOBAL_GAP):
        mem['month'] = 1 + offset // 320
        slots.append(start_and_fail(mem, 1000 + offset, screen))
    assert slots == ['S1', 'S2', 'S3', 'S1', 'S2', 'S3']


def test_an_untried_march_is_chosen_before_a_tried_one():
    mem = jump_memory(2)
    mem['tick'] = 1000
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')
    mem['tick'] = 1000 + M.GENERAL_JUMP_GLOBAL_GAP
    assert M.general_jump_candidate(mem) == ('S2', 'ゼウス')


def test_twenty_four_overdue_marches_all_get_a_turn():
    """F1: the old 16-entry cap made dropped live steps look untried.

    With 18+ live overdue boss marches, the capped start-order table evicted
    the oldest live steps; each evicted step sorted as "untried" and jumped
    back to the front, so 17 marches oscillated and S18+ never started.
    """
    mem = jump_memory(24)
    mem['month'] = 1
    screen = Screen([], None, '', kind='map')
    slots = [start_and_fail(mem, 1000 + index * M.GENERAL_JUMP_GLOBAL_GAP,
                            screen)
             for index in range(24)]
    assert slots == [f'S{index + 1}' for index in range(24)]
    assert len(mem['general_jump_last_starts']) == 24
    # Every start is recorded, so a second round repeats the same fair order
    # instead of cycling through the evicted tail.
    second = [start_and_fail(mem, 1000 + (24 + index) * M.GENERAL_JUMP_GLOBAL_GAP,
                             screen)
              for index in range(24)]
    assert second == [f'S{index + 1}' for index in range(24)]


def test_jump_occupancy_stays_within_the_start_gap():
    """Keeping the order fair must not start jumps closer than the gap.

    A roster jump lives at most GENERAL_JUMP_LIMIT observations; the 600-tick
    global gap therefore caps the in-flight share at about 16%.
    """
    mem = jump_memory(3)
    screen = Screen([], None, '', kind='map')
    span = 6000
    starts = []
    active = 0
    jump = None
    for tick in range(1000, 1000 + span):
        mem['tick'] = tick
        mem['month'] = 1 + (tick - 1000) // 320
        if isinstance(jump, dict):
            active += 1
            jump['age'] = int(jump.get('age') or 0) + 1
            if jump['age'] >= M.GENERAL_JUMP_LIMIT:
                M._end_general_jump(screen, mem, 'limit')
                jump = None
            continue
        candidate = M.general_jump_candidate(mem)
        if candidate is None:
            continue
        step, general = candidate
        starts.append(general)
        mem['general_jump'] = jump = {
            'general': general, 'phase': 'menu', 'age': 0, 'total': 0,
            'scrolls': 0, 'menu_presses': 0, 'step': step}
    assert len(starts) <= span // M.GENERAL_JUMP_GLOBAL_GAP + 1
    assert active / span <= 0.17
    assert len(set(starts)) == 3


def start_and_miss_absent(mem, tick, seen=('ゼウス',), scrolls=None,
                          candidate=None):
    """Start the candidate jump at ``tick`` and fail after the scroll limit."""
    mem['tick'] = tick
    if candidate is None:
        candidate = M.general_jump_candidate(mem)
    if candidate is None:
        return None
    step, general = candidate
    mem['general_jump'] = {
        'general': general, 'phase': 'list', 'age': 5, 'total': 10,
        'scrolls': (M.GENERAL_JUMP_SCROLL_LIMIT if scrolls is None
                    else scrolls),
        'seen': list(seen), 'step': step}
    mem['tick'] = tick + 12
    M._end_general_jump(Screen([], None, '', kind='text'), mem,
                        'general_missing')
    return step


def test_absent_skip_backoff_is_bounded_and_never_excludes_the_general():
    """Each consecutive absence doubles the window, then stops at 14400."""
    assert M.GENERAL_JUMP_ABSENT_SKIP == 3600
    assert M.GENERAL_JUMP_ABSENT_SKIP_MAX == 14400
    windows = [M._absent_skip_window(n)
               for n in (None, 0, -1, 1, 2, 3, 4, 9)]
    assert windows == [3600, 3600, 3600, 3600, 7200, 14400, 14400, 14400]

    mem = jump_memory(1)
    start = 1000
    candidate = None
    for expected_strikes, window in ((1, 3600), (2, 7200),
                                     (3, 14400), (4, 14400), (5, 14400)):
        assert start_and_miss_absent(mem, start, candidate=candidate) == 'S1'
        row = mem['general_jump_skip']['ピスタチオ']
        assert row['absent'] is True
        assert row['strikes'] == expected_strikes
        assert M._absent_skip_window(row['strikes']) == window
        boundary = row['tick'] + window
        mem['tick'] = boundary - 1
        assert M._general_jump_skip_active(mem, 'ピスタチオ',
                                           boundary - 1) is True
        assert M.general_jump_candidate(mem) is None
        mem['tick'] = boundary
        assert M._general_jump_skip_active(mem, 'ピスタチオ',
                                           boundary) is False
        candidate = M.general_jump_candidate(mem)
        assert candidate == ('S1', 'ピスタチオ')
        start = boundary
    assert M._absent_skip_window(9) == M.GENERAL_JUMP_ABSENT_SKIP_MAX


def test_legacy_absent_rows_use_their_own_window():
    """v1628 rows with strikes 2 wait 7200; rows without strikes wait 3600."""
    for row, window in (({'absent': True, 'strikes': 2}, 7200),
                        ({'absent': True}, 3600)):
        mem = jump_memory(1)
        mem['tick'] = 1000
        mem['general_jump_skip'] = {
            'ピスタチオ': dict(row, tick=1000)}
        assert M._general_jump_skip_active(mem, 'ピスタチオ',
                                           1000 + window - 1) is True
        mem['tick'] = 1000 + window - 1
        assert M.general_jump_candidate(mem) is None
        mem['tick'] = 1000 + window
        assert M._general_jump_skip_active(mem, 'ピスタチオ',
                                           1000 + window) is False
        assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')


def test_a_same_page_stuck_at_the_scroll_limit_raises_the_strikes(monkeypatch):
    """A page whose down input never moved still counts as an absence.

    The observed evidence is weak, but the bounded backoff only delays the
    next try: it must never become a permanent exclusion.
    """
    rows = [(168, 39, 'ゼウス'), (168, 55, 'ヴィーナス'), (168, 71, 'ココット')]
    monkeypatch.setattr(M, '_options', lambda screen: list(rows))
    mem = jump_memory(1)
    screen = Screen([], (146, 33, 163, 45), '', kind='text', selected='ゼウス')
    row_ticks = []
    for walk, expected_strikes in enumerate((1, 2)):
        mem['tick'] = (1000 if walk == 0
                       else row_ticks[-1] + M.GENERAL_JUMP_ABSENT_SKIP)
        mem['general_jump'] = {'general': 'ピスタチオ', 'phase': 'list',
                               'age': 0, 'total': 0, 'scrolls': 0,
                               'menu_presses': 0, 'step': 'S1', 'seen': []}
        for _ in range(M.GENERAL_JUMP_SCROLL_LIMIT + 2):
            if 'general_jump' not in mem:
                break
            mem['tick'] += 1
            M.general_jump_step(screen, mem, None)
        entry = mem['general_jump_skip']['ピスタチオ']
        assert entry['absent'] is True
        assert entry['strikes'] == expected_strikes
        row_ticks.append(entry['tick'])
        assert not [r for r in mem['_records']
                    if r['decision'] == 'general_jump_absent_locked']

    # The second walk used the 7200-tick window, so the candidate returns
    # exactly when that window ends.
    mem['tick'] = row_ticks[-1] + 7200 - 1
    assert M.general_jump_candidate(mem) is None
    mem['tick'] = row_ticks[-1] + 7200
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')


def test_an_early_failure_keeps_the_strikes_but_uses_the_short_window():
    """menu_not_open is not an absence, yet it must not erase the streak."""
    mem = jump_memory(1)
    screen = Screen([], None, '', kind='map')
    assert start_and_miss_absent(mem, 1000) == 'S1'
    first = mem['general_jump_skip']['ピスタチオ']
    assert first['strikes'] == 1 and first['absent'] is True

    start = first['tick'] + M.GENERAL_JUMP_ABSENT_SKIP
    assert start_and_fail(mem, start, screen) == 'S1'
    row = mem['general_jump_skip']['ピスタチオ']
    assert row == {'tick': start + 12, 'absent': False, 'strikes': 1}
    assert M._general_jump_skip_active(mem, 'ピスタチオ',
                                       start + 12 + 199) is True
    assert M._general_jump_skip_active(mem, 'ピスタチオ',
                                       start + 12 + 200) is False

    # The next absence continues from the kept strike count.
    next_start = start + M.GENERAL_JUMP_GLOBAL_GAP
    assert start_and_miss_absent(mem, next_start) == 'S1'
    row = mem['general_jump_skip']['ピスタチオ']
    assert row['absent'] is True and row['strikes'] == 2
    assert M._absent_skip_window(row['strikes']) == 7200


def test_a_seen_target_resets_the_strikes_and_confirm_keeps_the_short_row():
    mem = jump_memory(1)
    mem['tick'] = 1000
    mem['general_jump_skip'] = {
        'ピスタチオ': {'tick': 900, 'absent': True, 'strikes': 3}}
    mem['general_jump'] = {
        'general': 'ピスタチオ', 'phase': 'list', 'age': 5, 'total': 10,
        'scrolls': M.GENERAL_JUMP_SCROLL_LIMIT,
        'seen': ['ピスタチオ'], 'step': 'S1'}
    M._end_general_jump(Screen([], None, '', kind='text'), mem,
                        'general_missing')
    assert mem['general_jump_skip']['ピスタチオ'] == {
        'tick': 1000, 'absent': False, 'strikes': 0}

    # A successful confirm writes the same short row as before (no strikes
    # key), which the pursuit isolation test checks by exact equality.
    mem['tick'] = 770294
    mem['general_jump'] = {'general': 'フェットチーネ', 'phase': 'confirm',
                           'age': 0, 'total': 1, 'scrolls': 0, 'step': 'S1'}
    assert M.general_jump_step(Screen([], None, '', kind='map'),
                               mem, None) is None
    assert mem['general_jump_skip']['フェットチーネ'] == {
        'tick': 770294, 'absent': False}


@pytest.mark.parametrize('complete', [True, False])
def test_a_castle_observation_clears_any_strike_row(complete):
    """A seen general clears both absent rows and non-absent strike rows."""
    mem = jump_memory(1)
    mem['tick'] = 1000
    mem['general_jump_skip'] = {
        'ピスタチオ': {'tick': 900, 'absent': True, 'strikes': 2},
        'ゼウス': {'tick': 900, 'absent': False, 'strikes': 1},
        'タルタル': {'tick': 900, 'absent': False, 'strikes': 0},
    }
    mem['world']['garrison'] = {'王城': ['タルタル']}
    order = {'step': 'S1', 'source': '王城', 'target': 'ボス',
             'general': 'ピスタチオ'}
    screen = general_list(['ゼウス', 'ピスタチオ'])

    deploy._observe_garrison(screen, mem, order, complete=complete)

    assert 'ピスタチオ' not in mem['general_jump_skip']
    assert 'ゼウス' not in mem['general_jump_skip']
    # A plain cooldown row (no strikes) stays; it is not strike evidence.
    assert 'タルタル' in mem['general_jump_skip']
    if complete:
        assert mem['world']['garrison']['王城'] == ['ゼウス', 'ピスタチオ']
    else:
        assert mem['world']['garrison']['王城'] == ['タルタル']
        assert mem['world']['garrison_partial']['王城'] == ['ゼウス', 'ピスタチオ']

    mem['tick'] = 900 + M.GENERAL_JUMP_GLOBAL_GAP
    assert M.general_jump_candidate(mem) == ('S1', 'ピスタチオ')


def test_a_chapter_change_clears_the_jump_skip_rows():
    from docich.hanjuku.strategy import campaign

    mem = jump_memory(1)
    mem['general_jump_skip'] = {
        'ピスタチオ': {'tick': 900, 'absent': True, 'strikes': 3}}
    campaign._enter_chapter(mem, 7, reason='test')
    assert 'general_jump_skip' not in mem


def test_a_full_roster_walk_does_not_end_early_and_keeps_no_walk_keys(monkeypatch):
    """The walk is bounded by the scroll budget, not by an inferred wrap."""
    names = ['どうし', 'ゼウス', 'ヴィーナス', 'ココット']
    rows = [(168, 39 + 16 * i, name) for i, name in enumerate(names)]
    monkeypatch.setattr(M, '_options', lambda screen: list(rows))
    screen = Screen([], (146, 33, 163, 45), '', kind='text', selected=names[0])
    mem = jump_memory(1)
    mem['tick'] = 1000
    mem['general_jump'] = {'general': 'ピスタチオ', 'phase': 'list',
                           'age': 0, 'total': 0, 'scrolls': 0,
                           'menu_presses': 0, 'step': 'S1', 'seen': []}
    observations = 0
    while 'general_jump' in mem and observations < 60:
        observations += 1
        mem['tick'] += 1
        M.general_jump_step(screen, mem, None)
        jump = mem.get('general_jump')
        if isinstance(jump, dict):
            assert 'walk_complete' not in jump
            assert 'first_page' not in jump
            assert 'page_changes' not in jump
            index = names.index(screen.selected)
            screen.selected = names[(index + 1) % len(names)]

    assert observations == M.GENERAL_JUMP_SCROLL_LIMIT + 1
    assert mem['general_jump_last']['why'] == 'general_missing'
    assert mem['general_jump_skip']['ピスタチオ']['strikes'] == 1
    assert not [r for r in mem['_records']
                if r['decision'] == 'general_jump_absent_locked']


def test_the_failed_metric_reports_strikes_and_window_without_a_lock_decision():
    mem = jump_memory(1)
    assert start_and_miss_absent(mem, 1000) == 'S1'
    failed = [r for r in mem['_records']
              if r['decision'] == 'general_jump_failed'][-1]
    assert failed['observed_metric']['strikes'] == 1
    assert failed['observed_metric']['skip_window'] == 3600

    first = mem['general_jump_skip']['ピスタチオ']
    assert start_and_miss_absent(
        mem, first['tick'] + M.GENERAL_JUMP_ABSENT_SKIP) == 'S1'
    failed = [r for r in mem['_records']
              if r['decision'] == 'general_jump_failed'][-1]
    assert failed['observed_metric']['strikes'] == 2
    assert failed['observed_metric']['skip_window'] == 7200
    assert not [r for r in mem['_records']
                if r['decision'] == 'general_jump_absent_locked']
