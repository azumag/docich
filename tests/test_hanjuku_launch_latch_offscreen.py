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


def _month_menu_frame(month=8, gold=72, on=None):
    """The month menu; ``on`` puts the measured hand cursor on a menu row."""
    from test_hanjuku_chart_bot import Canvas, MONTH_GRID
    c = Canvas()
    c.text(48, 15, f'1ねん {month}のつき {gold}G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    if on is not None:
        x, y = MONTH_GRID[on]
        c.hand(x - 22, y - 6)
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
    assert actions == [pad('b')]
    assert max_streak < 100, f'no-input streak reached {max_streak}: stall path still reachable'
    assert (state.get('policy') or {}).get('sortie_launch_pending') is None


def test_unowned_month_menu_escape_persists_b_then_drives_measured_exit():
    """docich#6100 (g1433): one B per ~40 observations never freed the frame
    before screen_stalled. After the first escape the same unchanged screen
    gets B every observation, then the measured も〜おしまい! exit takes over.
    docich#6126: the exit drive must survive the digest change its own cursor
    moves cause, and the fresh confirm frame must still reach A."""
    from docich.hanjuku.orchestrator import MONTH_MENU_UNOWNED_BUDGET
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    escape_seen = False
    b_run = 0
    max_b_run = 0
    saw_exit_drive = False
    survived_digest_change = False
    exited = False
    for _ in range(140):
        actions, state = decide(frame, state)
        policy = state.get('policy') or {}
        escape = policy.get('month_menu_unowned_escape')
        if not escape_seen and any(
                r.get('decision') == 'month_menu_unowned_escape'
                for r in state.get('_records') or ()):
            escape_seen = True
        if isinstance(escape, dict):
            if actions == [pad('b')]:
                b_run += 1
            else:
                b_run = 0
            max_b_run = max(max_b_run, b_run)
            if (actions and actions != [pad('b')] and not saw_exit_drive
                    and int(escape.get('presses') or 0) >= MONTH_MENU_UNOWNED_BUDGET):
                saw_exit_drive = True
                # The drive's own cursor move changes the digest; the episode
                # must persist on the next fresh unowned frame.
                frame = _month_menu_frame(gold=80)
                for _ in range(8):
                    actions, state = decide(frame, state)
                    if isinstance((state.get('policy') or {}).get(
                            'month_menu_unowned_escape'), dict):
                        survived_digest_change = True
                    else:
                        break
                # The cursor lands on も〜おしまい! on a fresh frame: the
                # measured exit confirms with A and marks month_exit.
                frame = _month_menu_frame(on='も〜おしまい!')
                for _ in range(4):
                    actions, state = decide(frame, state)
                    if actions == [pad('a')]:
                        exited = True
                        break
                break
    assert escape_seen, 'the ownerless month menu never escaped'
    assert max_b_run >= 3, \
        f'escape did not keep pressing B every observation (max run {max_b_run})'
    assert saw_exit_drive, 'the measured も〜おしまい! exit never took over'
    assert survived_digest_change, \
        'the escape episode was dropped on the cursor-move digest change'
    assert exited, 'the confirm frame never produced the measured exit A'
    assert (state.get('policy') or {}).get('month_exit') is True


def test_unowned_month_menu_escape_hard_limit_releases_the_episode():
    """docich#6126: every exit-drive step spends one press, so
    MONTH_MENU_UNOWNED_HARD_LIMIT bounds the episode even when the measured
    exit never confirms (the old code froze ``presses`` below the limit)."""
    from docich.hanjuku.orchestrator import MONTH_MENU_UNOWNED_HARD_LIMIT
    from docich.hanjuku_bot import decide
    mem = _incident_memory()
    frame = _month_menu_frame()
    state = {'policy': mem, 'phase': 'month_menu'}
    was_present = False
    released = False
    max_presses = 0
    for _ in range(220):
        _, state = decide(frame, state)
        policy = state.get('policy') or {}
        escape = policy.get('month_menu_unowned_escape')
        if isinstance(escape, dict):
            was_present = True
            max_presses = max(max_presses, int(escape.get('presses') or 0))
        elif was_present:
            released = True
            break
    assert was_present, 'the ownerless month menu never escaped'
    assert released, 'the escape episode never hit its hard limit'
    assert max_presses <= MONTH_MENU_UNOWNED_HARD_LIMIT + 1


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
