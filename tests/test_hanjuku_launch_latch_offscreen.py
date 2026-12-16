"""docich#6053: the launch latch cannot park the run on screens it cannot advance.

g1373 sat on an ownerless month_menu for the whole 300 s stall terminal:
the v1696 policy kept ``sortie_launch_pending`` for a chart order while house
returned ``deferred_sortie`` on every observation, so no month/house owner
ever took the frame. Two bounded releases now apply:

* ``active_sortie_launch_priority`` hands the latch back after
  ``LAUNCH_LATCH_FOREIGN_LIMIT`` consecutive observations on screens no
  launch step can advance (the g1270 general_jump fix, applied to the latch).
* An ownerless month_menu gets its own B at ``MONTH_MENU_UNOWNED_STALL``
  instead of waiting for the 100-observation generic fallback.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docich.hanjuku.os_layer.commands import pad


def _single_button(actions, button):
    return (len(actions) == 1 and actions[0].get('type') == 'pad'
            and actions[0].get('buttons') == [button])
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy.orders import (
    LAUNCH_LATCH_FOREIGN_LIMIT,
    active_sortie_launch_priority,
    arm_sortie_launch_priority,
    note_sortie_launch_screen,
)

STEP = 'A:3:M1'
ORDER = {'step': STEP, 'purpose': 'retake', 'source': 'ヘリオポリス',
         'target': 'ラグナグ', 'general': 'デュオニソス', 'cards': [], 'note': '奪還'}


def memory():
    mem = {'chapter': 1, 'month': '1-8'}
    _plan_region(mem)['chart_plan'] = {'orders': [ORDER]}
    _plan_region(mem)['orders'] = {STEP: 'pending'}
    _plan_region(mem)['active'] = STEP
    arm_sortie_launch_priority(mem, ORDER)
    return mem


def test_foreign_screens_release_the_launch_latch_at_the_bound():
    mem = memory()
    assert active_sortie_launch_priority(mem) == STEP
    for _ in range(LAUNCH_LATCH_FOREIGN_LIMIT - 1):
        note_sortie_launch_screen(mem, 'month_menu')
        assert active_sortie_launch_priority(mem) == STEP
    note_sortie_launch_screen(mem, 'month_menu')
    assert active_sortie_launch_priority(mem) is None
    assert 'sortie_launch_pending' not in mem
    assert 'sortie_launch_screen' not in mem
    assert any(r.get('decision') == 'sortie_launch_offscreen_release'
               for r in mem.get('_records') or ())


def test_a_launch_capable_screen_resets_the_offscreen_count():
    mem = memory()
    for _ in range(LAUNCH_LATCH_FOREIGN_LIMIT - 1):
        note_sortie_launch_screen(mem, 'month_menu')
    note_sortie_launch_screen(mem, 'map')
    for _ in range(LAUNCH_LATCH_FOREIGN_LIMIT - 1):
        note_sortie_launch_screen(mem, 'month_menu')
    assert active_sortie_launch_priority(mem) == STEP
    assert mem.get('sortie_launch_pending') == STEP


def test_the_offscreen_watch_only_counts_while_a_latch_is_held():
    mem = {'chapter': 1, 'month': '1-8'}
    for _ in range(LAUNCH_LATCH_FOREIGN_LIMIT + 5):
        note_sortie_launch_screen(mem, 'month_menu')
    assert 'sortie_launch_screen' not in mem
    # A released latch cannot leak a stale count into a later launch.
    mem = memory()
    arm_sortie_launch_priority(mem, ORDER)
    note_sortie_launch_screen(mem, 'month_menu')
    assert mem['sortie_launch_screen']['same'] == 1


def _month_menu_frame(month=8, gold=72):
    """The month menu with no readable cursor: every owner returns []."""
    from test_hanjuku_chart_bot import Canvas, MONTH_GRID
    c = Canvas()
    c.text(48, 15, f'1ねん {month}のつき {gold}G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    return c.frame()


def _exit_confirm_frame(month=8, gold=72):
    """A fresh month-menu frame with the hand on the measured exit row."""
    from test_hanjuku_chart_bot import Canvas, MONTH_GRID
    c = Canvas()
    c.text(48, 15, f'1ねん {month}のつき {gold}G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    x, y = MONTH_GRID['も〜おしまい!']
    c.hand(x - 22, y - 6)
    return c.frame()


def _blinking_month_menu_frame(mark=False):
    """The same month menu plus a tiny bottom-edge marker: a two-digest blink.

    docich#6163 (g1494): the live screen flipped between two frame digests on
    a 37 px bottom-edge element while every readable line stayed identical.
    """
    from test_hanjuku_chart_bot import Canvas, MONTH_GRID
    c = Canvas()
    c.text(48, 15, '1ねん 8のつき 72G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    if mark:
        for i in range(8):
            c.put(124 + i, 214, (255, 255, 255))
            c.put(124 + i, 215, (255, 255, 255))
    return c.frame()


def _incident_memory():
    """The g1373 shape: latch held on an active chart order, month settled."""
    mem = memory()
    mem['shop'] = {'key': '1-8', 'items': [], 'merchant_done': True,
                   'gold_start': 72, 'soldiers': 0, 'soldiers_done': True,
                   'soldiers_from_gold': True, 'egg': 'done', 'reserve': 0,
                   'recruit': 'done', 'recruit_priority': False,
                   'chikujou': 'skipped', 'month_done_recorded': True,
                   'closed': True}
    return mem


def test_ownerless_month_menu_releases_the_latch_and_escapes_before_stall():
    """Same signature as g1373: latch + month_menu + no input must not reach
    the 300 s screen_stalled terminal."""
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    escapes = []
    releases = []
    deferred = 0
    max_streak = 0
    for _ in range(120):
        actions, state = decide(frame, state)
        max_streak = max(max_streak, int(state.get('no_input_streak') or 0))
        for record in state.get('_records') or ():
            decision = record.get('decision')
            if decision == 'month_menu_unowned_escape':
                escapes.append((actions, record))
            elif decision == 'sortie_launch_offscreen_release':
                releases.append(record)
            elif decision == 'house_deferred_sortie':
                deferred += 1
        if escapes:
            break
    assert deferred > 0, 'house never deferred to the held launch latch'
    assert releases, 'the launch latch never released on month_menu'
    assert escapes, 'the ownerless month menu never escaped with B'
    actions, _record = escapes[0]
    assert actions == [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 100}]
    assert max_streak < 100, f'no-input streak reached {max_streak}: stall path still reachable'
    assert (state.get('policy') or {}).get('sortie_launch_pending') is None


def test_unowned_month_menu_escape_persists_b_then_drives_measured_exit():
    """docich#6100 (g1433): one B per ~40 observations never freed the frame
    before screen_stalled. After the first escape the same unchanged screen
    gets B every observation, then the measured も〜おしまい! exit takes over."""
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    escape_seen = False
    b_run = 0
    max_b_run = 0
    saw_exit_drive = False
    for _ in range(160):
        actions, state = decide(frame, state)
        policy = state.get('policy') or {}
        if not escape_seen and any(
                r.get('decision') == 'month_menu_unowned_escape'
                for r in state.get('_records') or ()):
            escape_seen = True
        if isinstance(policy.get('month_menu_unowned_escape'), dict):
            if _single_button(actions, 'b'):
                b_run += 1
            else:
                b_run = 0
            max_b_run = max(max_b_run, b_run)
            if actions and not _single_button(actions, 'b'):
                saw_exit_drive = True
                break
    assert escape_seen, 'the ownerless month menu never escaped'
    assert max_b_run >= 3, \
        f'escape did not keep pressing B every observation (max run {max_b_run})'
    assert saw_exit_drive, 'the measured も〜おしまい! exit never took over'


def test_the_escape_survives_the_cursor_move_and_finishes_the_exit():
    """docich#6126: the measured exit moves the cursor, which changes the
    screen digest. Before the fix that change dropped the escape and the
    frame fell back to the 40-observation stall; the episode must survive it."""
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    for _ in range(120):
        actions, state = decide(frame, state)
        if (state.get('policy') or {}).get('month_menu_unowned_escape'):
            break
    escape = (state.get('policy') or {}).get('month_menu_unowned_escape')
    assert isinstance(escape, dict), 'the ownerless month menu never escaped'
    presses = int(escape.get('presses') or 0)
    assert presses >= 1
    # Spend the B budget so the episode is driving the measured exit.
    while int((state.get('policy') or {}).get('month_menu_unowned_escape', {}).get('presses') or 0) < 24:
        decide(frame, state)
    # A cursor move changes the frame digest; the episode must be kept.
    moved = _month_menu_frame(gold=71)
    actions, state = decide(moved, state)
    kept = (state.get('policy') or {}).get('month_menu_unowned_escape')
    assert isinstance(kept, dict), 'the escape was dropped on the cursor-move frame'
    assert int(kept.get('presses') or 0) > 24, 'the exit steps are not counted'


def test_the_unowned_exit_confirms_a_and_marks_month_exit():
    """docich#6153: the full PR #6150 chain - ownerless B budget, cursor move
    on a new digest, then a fresh frame with the hand on も〜おしまい! must
    return A and set month_exit, not just keep pressing."""
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    # The bounded monthly status scan (house.step month_open) owns any
    # hand-readable month menu until its two attempts are spent; by exit
    # time it has normally already run, so seed the exhausted budget and
    # let the measured exit row reach month_step.
    mem['recruit_month_scan_attempts'] = {'scope': [1, '1-8'], 'count': 2}
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    for _ in range(160):
        actions, state = decide(frame, state)
        if (state.get('policy') or {}).get('month_menu_unowned_escape'):
            break
    escape = (state.get('policy') or {}).get('month_menu_unowned_escape')
    assert isinstance(escape, dict), 'the ownerless month menu never escaped'
    # Spend the whole B budget so the measured exit owns the frame.
    while int((state.get('policy') or {}).get('month_menu_unowned_escape', {}).get('presses') or 0) < 24:
        actions, state = decide(frame, state)
    # A cursor move changes the digest; the episode must survive it and the
    # bounded exit steps must keep counting.
    moved = _month_menu_frame(gold=71)
    actions, state = decide(moved, state)
    kept = (state.get('policy') or {}).get('month_menu_unowned_escape')
    assert isinstance(kept, dict), 'the escape was dropped on the cursor-move frame'
    assert int(kept.get('presses') or 0) > 24, 'the exit steps are not counted'
    # The blind walk positions only; a fresh frame must show the exact target
    # row under the hand before the confirm A is allowed (month.py:347-355).
    actions, state = decide(_exit_confirm_frame(), state)
    assert actions == [pad('a')], f'expected the exit confirm A, got {actions}'
    policy = state.get('policy') or {}
    assert policy.get('month_exit') is True, 'month_exit was not set'
    assert any(r.get('decision') == 'month_blind_nav_confirmed'
               for r in state.get('_records') or ())


def test_the_unowned_exit_outranks_the_monthly_status_scan():
    """docich#6159: with the house scan budget unspent, the hand-readable
    confirm frame used to be taken by house.step's month_open first
    (menu_to('メインメニュー') -> pad('left')), the created house owner made
    the menu bounded_wait, and the escape episode was dropped before
    month_exit was set. The escape's exit drive must outrank the scan."""
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    # Deliberately no recruit_month_scan_attempts seed: the monthly status
    # scan still has budget, so only the orchestrator ordering keeps it off
    # the exit frames.
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    for _ in range(160):
        actions, state = decide(frame, state)
        if (state.get('policy') or {}).get('month_menu_unowned_escape'):
            break
    escape = (state.get('policy') or {}).get('month_menu_unowned_escape')
    assert isinstance(escape, dict), 'the ownerless month menu never escaped'
    # Spend the whole B budget so the measured exit owns the frame.
    while int((state.get('policy') or {}).get('month_menu_unowned_escape', {}).get('presses') or 0) < 24:
        actions, state = decide(frame, state)
    # A cursor move changes the digest; the episode must survive it.
    moved = _month_menu_frame(gold=71)
    actions, state = decide(moved, state)
    kept = (state.get('policy') or {}).get('month_menu_unowned_escape')
    assert isinstance(kept, dict), 'the escape was dropped on the cursor-move frame'
    # The hand-readable confirm frame must reach the measured exit, not the
    # monthly status scan's menu_to('メインメニュー').
    actions, state = decide(_exit_confirm_frame(), state)
    assert actions == [pad('a')], f'expected the exit confirm A, got {actions}'
    policy = state.get('policy') or {}
    assert policy.get('month_exit') is True, 'month_exit was not set'


def test_the_escape_survives_a_two_digest_blink_and_reaches_the_budget():
    """docich#6163 (g1494): the screen flipped between two frame digests every
    observation, so the exact-digest guard discarded the episode each flip
    and presses never reached 24 (screen_stalled at 300 s). The blink pair
    must count as one screen so the B budget fills."""
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    # The bounded monthly status scan owns a hand-readable menu until its
    # attempts are spent; seed the exhausted budget like the exit tests.
    mem['recruit_month_scan_attempts'] = {'scope': [1, '1-8'], 'count': 2}
    frame_a = _blinking_month_menu_frame(mark=False)
    frame_b = _blinking_month_menu_frame(mark=True)
    assert frame_a.digest() != frame_b.digest()
    state = {'policy': mem, 'phase': 'month_menu'}
    armed = False
    presses = 0
    for i in range(160):
        actions, state = decide(frame_b if i % 2 else frame_a, state)
        escape = (state.get('policy') or {}).get('month_menu_unowned_escape')
        if isinstance(escape, dict):
            armed = True
            presses = max(presses, int(escape.get('presses') or 0))
        if presses >= 24:
            break
    assert armed, 'the ownerless month menu never escaped'
    assert presses >= 24, \
        f'the blink pair never let the B budget fill (presses={presses})'


def test_the_escape_is_dropped_when_the_new_digest_never_returns():
    """docich#6163: the blink tolerance must not keep the episode on a real
    screen change. A foreign digest admitted provisionally joins the pair
    only when a known member returns; a stable different screen ends the
    episode within MONTH_MENU_UNOWNED_BLINK_LIMIT observations."""
    from docich.hanjuku_bot import decide
    from docich.hanjuku.orchestrator import MONTH_MENU_UNOWNED_BLINK_LIMIT
    mem = _incident_memory()
    mem['recruit_month_scan_attempts'] = {'scope': [1, '1-8'], 'count': 2}
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    for _ in range(160):
        actions, state = decide(frame, state)
        if (state.get('policy') or {}).get('month_menu_unowned_escape'):
            break
    assert isinstance((state.get('policy') or {}).get('month_menu_unowned_escape'), dict), \
        'the ownerless month menu never escaped'
    # A persistent different screen (new digest, never alternating back).
    other = _month_menu_frame(gold=71)
    assert other.digest() != frame.digest()
    dropped_after = None
    for i in range(MONTH_MENU_UNOWNED_BLINK_LIMIT + 4):
        actions, state = decide(other, state)
        if not isinstance((state.get('policy') or {}).get('month_menu_unowned_escape'), dict):
            dropped_after = i + 1
            break
    assert dropped_after is not None and dropped_after <= MONTH_MENU_UNOWNED_BLINK_LIMIT + 1, \
        f'a persistent different digest kept the escape for {dropped_after} observations'


def test_a_pending_soldier_receipt_settles_on_a_never_ready_menu():
    """docich#6053: the menu-wait bound only counts ready frames; a parked
    payment confirmation kept 'pending' forever. The absolute bound settles
    it as 'unverified' instead of holding month_step at []."""
    from docich.hanjuku.flows.shop import _observe_soldier_receipt
    from docich.hanjuku.os_layer.screen import parse
    from docich.hanjuku.strategy.economy import SOLDIER_RECEIPT_PENDING_LIMIT
    mem = {'chapter': 1, 'month': '1-8',
           'shop': {'key': '1-8',
                    'soldier_receipt': {'status': 'pending', 'key': '1-8',
                                        'qty': 10, 'gold_before': 72,
                                        'pending_observations':
                                            SOLDIER_RECEIPT_PENDING_LIMIT - 1}}}
    screen = parse(_month_menu_frame())
    _observe_soldier_receipt(screen, mem)
    receipt = mem['shop']['soldier_receipt']
    assert receipt['status'] == 'unverified'
    assert receipt['pending_observations'] == SOLDIER_RECEIPT_PENDING_LIMIT
