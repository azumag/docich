"""A landing is aligned from scratch, and a filled ledger needs no read (g2059 2027-01-02, v2587)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import card_census as census
from docich.hanjuku_speedrun.hanjuku.flows import house
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation
from docich.hanjuku_speedrun.hanjuku.state.regions import flow
from docich.hanjuku_speedrun.hanjuku.strategy import card_census as booking
from docich.hanjuku_speedrun.hanjuku.strategy.kit import CARD_IDS
from docich.hanjuku_speedrun.hanjuku_screen import Screen
from .test_hanjuku_align_observation import FRAME, picker, roof, see

STEP = 'A:1:M1'
KEY = f'{STEP}:target'
CUT = {'month': '3-3', 'chapter': 3, 'reason': 'interrupted'}


def _land(monkeypatch, mem):
    """The world map's cursor is on イーピヨル already; the jump is confirmed."""
    goal, (ox, oy) = (773, 649), navigation.Y_JUMP_OFFSET[3]
    monkeypatch.setattr(navigation, '_jump_goal_cell', lambda *_a: goal)
    monkeypatch.setattr(navigation, 'world_cursor', lambda *_a: (goal[0] / 8 + ox + 0.9, goal[1] / 8 + oy))
    monkeypatch.setattr(navigation, 'world_flags', lambda *_a, **_k: {})
    mem['y_jump'] = {'goal': 'イーピヨル', 'mode': 'target', 'step': STEP, 'wait': 0, 'moves': 0}
    navigation._y_jump_step(mem, FRAME)
    assert mem['near_goal']['goal'] == 'イーピヨル'


def _walk(mem):
    return navigation._align_on_roof(picker(128, 116), mem, FRAME, ('enemy',), KEY)     # 06:32:50


def test_a_third_landing_on_the_same_pixel_still_walks(monkeypatch):
    see(monkeypatch, roof(target=(125, 125)))
    mem = {'chapter': 3, 'tick': 1, '_records': []}
    for _ in range(3):                                  # a battle cut in after each first step
        _land(monkeypatch, mem)
        assert _walk(mem) and mem['_align_observation']['outcome'] == 'servo'


def test_one_landing_that_gets_no_closer_still_ends(monkeypatch):
    see(monkeypatch, roof(target=(125, 125)))
    mem = {}
    assert [_walk(mem) for _ in range(3)][-1] is None
    assert mem['_align_observation']['outcome'] == 'stall_none'


def test_a_house_visit_starts_its_alignment_afresh():
    mem = {name: {'HOUSE:source': 2, KEY: 1} for name in ('align_steps', 'align_offset', 'align_stall')}
    house._fresh_align_budget(mem, 'HOUSE:source')
    assert all(mem[name] == {KEY: 1} for name in mem)


def _due(reason, *, stock=None, month='3-4'):
    mem = {'chapter': 3, 'month': month, 'tick': 100, '_records': [], 'shop': {'key': month, 'closed': True},
           'card_stock': {card: 0 for card in CARD_IDS} if stock is None else stock}
    booking.book(mem, reason, month='3-2')
    flow(mem)['card_census_abort'] = {**CUT, 'month': month}
    return mem


@pytest.mark.parametrize('reason', ['unknown_priority_stock', 'forget_picked'])
def test_a_filled_ledger_withdraws_the_read_in_the_month_it_was_cut(reason):
    mem = _due(reason)
    booking.due(mem)['overdue'] = True
    assert census.overdue_waiting(mem) is False
    assert census.start_step(Screen([], (1, 1), '', kind='map'), mem) is None
    assert booking.due(mem) is None
    assert [r['decision'] for r in mem['_records']] == ['card_census_skipped']


@pytest.mark.parametrize('reason, stock', [
    ('ledger_drift', None),                             # the ledger itself is in doubt
    ('unknown_priority_stock', {'ミックミー': 16}),       # kinds are still unknown
])
def test_otherwise_the_read_stays_booked_and_overdue(reason, stock):
    mem = _due(reason, stock=stock)
    census.start_step(Screen([], (1, 1), '', kind='map'), mem)
    assert booking.due(mem)['overdue'] is True


@pytest.mark.parametrize('first, kept', [('ledger_drift', True), ('unreadable_card_loop', True),
                                         ('chapter_start', False)])
def test_an_earlier_doubt_under_a_cancelled_sortie_still_gets_its_read(first, kept):
    mem = _due(first)
    booking.book(mem, 'forget_picked')                  # the latest reason wins the label
    census.start_step(Screen([], (1, 1), '', kind='map'), mem)
    assert (booking.due(mem) is not None) is kept
