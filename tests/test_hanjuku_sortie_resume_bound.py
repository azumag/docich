"""docich#5965: a picker the game re-opens every interruption must not hold the month."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku.strategy import orders
from docich.hanjuku.state.regions import flow as _flow, plan as _plan_region

STEP = 'A:abf3ebdb:M3d1d9a'


def _mem(month='18-8'):
    mem = {'chapter': 7, 'month': month, 'tick': 100,
           'orders': {STEP: 'pending'}}
    _plan_region(mem)['active'] = STEP
    # A battle interrupted the picker once: the row is armed for this month.
    orders._sortie_resume_arm(mem, STEP)
    return mem


def _game_reopens(mem):
    """The game restored its marker after another battle (no driven budget)."""
    orders._sortie_resume_arm(mem, STEP)
    orders._sortie_resume_resumed(mem, STEP, driven=False)
    row = orders._sortie_resume_row(mem, STEP)
    assert row is not None and row.get('picker_active') is True


def test_the_game_restoring_the_marker_cannot_close_the_picker_forever():
    mem = _mem()
    outcomes = []
    for _ in range(orders.SORTIE_RESUME_CLOSE_LIMIT):
        _game_reopens(mem)
        outcomes.append(orders._sortie_resume_target_unverified(mem, STEP)['outcome'])
    assert outcomes[:-1] == ['retry'] * (orders.SORTIE_RESUME_CLOSE_LIMIT - 1)
    assert outcomes[-1] == 'exhausted'


def test_an_exhausted_step_is_not_rearmed_in_the_same_month():
    mem = _mem()
    for _ in range(orders.SORTIE_RESUME_CLOSE_LIMIT):
        _game_reopens(mem)
        orders._sortie_resume_target_unverified(mem, STEP)
    armed, _ = orders._sortie_resume_arm(mem, STEP)
    assert armed is False
    assert orders._sortie_resume_row(mem, STEP) is None
    assert orders._sortie_resume_due(mem, STEP) is False


def test_a_new_month_allows_the_step_again():
    mem = _mem()
    for _ in range(orders.SORTIE_RESUME_CLOSE_LIMIT):
        _game_reopens(mem)
        orders._sortie_resume_target_unverified(mem, STEP)
    mem['month'] = '18-9'
    armed, _ = orders._sortie_resume_arm(mem, STEP)
    assert armed is True


def test_a_driven_retry_budget_still_exhausts_first():
    mem = _mem()
    outcomes = []
    for _ in range(orders.SORTIE_PICKER_RESUME_LIMIT):
        orders._sortie_resume_owe(mem, STEP)
        orders._sortie_resume_resumed(mem, STEP, driven=True)
        outcomes.append(orders._sortie_resume_target_unverified(mem, STEP)['outcome'])
    assert outcomes[-1] == 'exhausted'


def test_the_close_bound_is_separate_from_the_driven_budget():
    assert orders.SORTIE_RESUME_CLOSE_LIMIT > orders.SORTIE_PICKER_RESUME_LIMIT
