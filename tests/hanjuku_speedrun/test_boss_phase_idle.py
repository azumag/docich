"""Four ways the second chapter's boss phase stood idle (g1874 2026-12-26 13:25-13:31, v2344)."""

from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import house, map as M
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region, sorties as _sorties
from docich.hanjuku_speedrun.hanjuku.strategy import orders
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from docich.hanjuku_speedrun.hanjuku_screen import Screen, parse

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'
STEP = 'A:80e80dea:Mca9153'


def _decisions(mem):
    return [r['decision'] for r in mem.get('_records', ())]


def _retake(order_state='launched_unconfirmed'):
    """カシュー's launch to フーリック, cut by a battle; ミント took the castle back."""
    order = {'step': STEP, 'general': 'カシュー', 'source': 'グロン', 'target': 'フーリック',
             'purpose': 'retake', 'cards': [], 'after': None}
    return {'chapter': 2, 'tick': 3268, '_records': [], 'captured': ['グロン', 'フーリック'],
            'active': STEP, 'orders': {STEP: order_state},
            'sorties': {STEP: {'general': 'カシュー', 'source': 'グロン', 'target': None,
                               'planned_target': 'フーリック', 'purpose': 'retake',
                               'status': 'launched_unconfirmed', 'tick': 3207}},
            'world': {'launched_orders': {STEP: order}}}


def test_a_withdrawn_order_does_not_stay_active_or_start_again():
    mem = _retake()
    assert M._unverified_launches(mem) == [STEP]
    orders._relaunch_overdue_march(mem)
    assert 'sortie_target_owned_settled' in _decisions(mem)
    assert _plan_region(mem)['orders'][STEP] == 'failed' and _plan_region(mem)['active'] is None
    assert _sorties(mem)[STEP]['status'] == 'launched_unconfirmed'      # he is still out there
    assert M._unverified_launches(mem) == []


def test_another_active_order_survives_the_withdrawal():
    mem = _retake()
    _plan_region(mem)['active'] = 'other'
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['active'] == 'other'


@pytest.mark.parametrize('phase', ['menu', 'list', 'confirm'])
def test_a_battle_cuts_a_castle_jump_without_counting_a_failure(phase):
    mem = _retake('pending')
    mem['castle_jump'] = {'step': STEP, 'source': 'グロン', 'phase': phase, 'age': 0, 'total': 0, 'tick': 3268}
    screen = Screen([], None, 'ココットしょうぐんがボスじょうにせめこんだ!!', kind='boss_attack_started')
    assert M.castle_jump_step(screen, mem, None) is None        # the entry message has its own owner
    assert _decisions(mem) == ['castle_jump_interrupted']
    assert not {'castle_jump', 'castle_jump_skip', 'castle_jump_menu_failures'} & set(mem)


def _expired_at(mem, walking, limit=2000):
    """The first tick the wait is over; ``walking(tick)`` says whether somebody walks to フーリック."""
    for tick in range(0, limit, 5):
        mem['tick'] = tick
        mem['rta_marches'] = {'ヴィーナス': {'target': 'フーリック', 'due': 57}} if walking(tick) else {}
        if orders._boss_companion_source_wait_expired(mem, {'step': '2-B1', 'target': 'ボス'}):
            return tick


def _boss_wait():
    return {'chapter': 2, '_records': [], 'captured': ['フーリック']}


def test_the_companion_wait_pauses_while_a_general_walks_to_our_castle():
    bound = orders.BOSS_COMPANION_SOURCE_WAIT_TICKS
    assert _expired_at(_boss_wait(), lambda tick: False) == bound
    # Paused, not started over: the 150 ticks before the march still count.
    assert _expired_at(_boss_wait(), lambda tick: 150 < tick <= 250) == bound + 100


def test_a_march_that_never_ends_does_not_hold_the_boss_order_forever():
    assert _expired_at(_boss_wait(), lambda tick: True) == (
        orders.BOSS_COMPANION_SOURCE_WAIT_TICKS + orders.BOSS_COMPANION_SOURCE_PAUSE_LIMIT)


def test_a_march_at_the_boss_does_not_pause_the_wait():
    mem = _boss_wait()
    order = {'step': '2-B1', 'target': 'ボス'}
    mem.update(tick=0, rta_marches={'ミント': {'target': 'ボス', 'due': 137}})
    assert not orders._boss_companion_source_wait_expired(mem, order)
    mem['tick'] = orders.BOSS_COMPANION_SOURCE_WAIT_TICKS
    assert orders._boss_companion_source_wait_expired(mem, order)


def test_a_jump_cut_again_and_again_ends_as_a_failure():
    mem = _retake('pending')
    screen = Screen([], None, '', kind='attack_started')
    for _ in range(M.CASTLE_JUMP_INTERRUPT_LIMIT + 1):
        mem['castle_jump'] = {'step': STEP, 'source': 'グロン', 'phase': 'menu', 'age': 0, 'total': 0, 'tick': 3268}
        M.castle_jump_step(screen, mem, None)
    assert _decisions(mem) == ['castle_jump_interrupted'] * M.CASTLE_JUMP_INTERRUPT_LIMIT + ['castle_jump_failed']
    assert mem['castle_jump_skip']['step'] == STEP


def _open_menu():
    screen = parse(read_png(FIXTURES / 'g1874-main-menu-status-hand.png').resized())
    assert screen.kind == 'main_menu' and screen.hand
    return screen


def test_a_roster_that_did_not_open_is_chosen_again():
    """The down + A sent while the menu was opening never reached the game."""
    screen = _open_menu()
    mem = {'chapter': 2, '_records': [], 'tick': 3701}
    state = M._flow(mem).setdefault('house', {})
    state.update(phase='roster', age=0, total=2, roster_opened=True, chapter=2,
                 seen=[], pending=[], status_targets=[], from_survey=False)
    sent = [house.step(screen, mem, None) for _ in range(house.ROSTER_REOPEN_AGE)]
    assert sent[:-1] == [[]] * (house.ROSTER_REOPEN_AGE - 1)
    assert sent[-1] and sent[-1][0] == house.pad('down') and sent[-1][-1] == house.pad('a')
    assert _decisions(mem).count('house_roster_open_resent') == 1
    for _ in range(house.STEP_LIMIT):
        house.step(screen, mem, None)
    assert _decisions(mem).count('house_roster_open_resent') <= house.ROSTER_REOPEN_LIMIT
