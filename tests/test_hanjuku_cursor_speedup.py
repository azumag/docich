"""高速化回帰: メニューバッチfeedback・斜め同時押し・Yジャンプ減速帯。"""
import pytest

from docich.hanjuku.os_layer.commands import (
    MENU_NAV_BATCH_MAX, MENU_NAV_RELEASE_MS, menu_navigation_feedback, pad)
from docich.hanjuku.os_layer.navigation import (
    _diag_actions, _jump_hold_frames, _short_roof_actions, map_cursor_feedback,
    nav_hold_feedback)

WAIT = {'type': 'wait', 'ms': MENU_NAV_RELEASE_MS}


def menu_state(kind, menu=None):
    reading = {'kind': kind, 'menu': menu, 'step': 8,
               'cursor': [64, 47], 'directions': ['up', 'down']}
    return {'step': 8, 'screen_kind': kind, 'menu_navigation_reading': reading}


def batch(taps, direction='down'):
    actions = [pad(direction)]
    for _ in range(taps - 1):
        actions.extend([dict(WAIT), pad(direction)])
    return actions


@pytest.mark.parametrize('kind', ['month_menu', 'castle_menu', 'main_menu', 'battle_menu'])
@pytest.mark.parametrize('taps', [2, 3, 6])
def test_menu_nav_batch_gets_fast_feedback(kind, taps):
    actions = batch(taps)
    assert len(actions) == taps * 2 - 1
    assert menu_navigation_feedback(menu_state(kind), actions) is True


@pytest.mark.parametrize('kind', ['month_menu', 'castle_menu'])
def test_menu_nav_batch_rejects_wrong_shape(kind):
    # 7 taps exceeds MENU_NAV_BATCH_MAX.
    assert menu_navigation_feedback(menu_state(kind), batch(MENU_NAV_BATCH_MAX + 1)) is False
    # Visible-list release timing is not the menu-nav batch contract.
    wrong = batch(2)
    wrong[1] = {'type': 'wait', 'ms': 50}
    assert menu_navigation_feedback(menu_state(kind), wrong) is False
    # Mixed directions are not a single-column batch.
    mixed = [pad('down'), dict(WAIT), pad('up')]
    assert menu_navigation_feedback(menu_state(kind), mixed) is False
    # A confirm may ride only the reviewed month/yes-no batch path.
    confirm = [pad('down'), dict(WAIT), pad('a')]
    assert menu_navigation_feedback(menu_state('castle_menu'), confirm) is False
    assert menu_navigation_feedback(menu_state('month_menu'), confirm) is True
    assert menu_navigation_feedback(menu_state('yes_no'), confirm) is True


def test_single_press_feedback_still_works():
    assert menu_navigation_feedback(menu_state('month_menu'), [pad('down')]) is True


def test_diag_actions_combines_shared_frames_and_residual():
    actions = _diag_actions('right', 10, 'down', 6)
    assert actions[0]['type'] == 'pad'
    assert sorted(actions[0]['buttons']) == ['down', 'right']
    assert len(actions) == 2
    assert actions[1]['buttons'] == ['right']
    # Single-axis moves stay exactly one plain pad.
    one = _diag_actions('right', 10, None, 0)
    assert one == [pad('right', 10)]
    assert _diag_actions(None, 0, 'down', 4) == [pad('down', 4)]


def test_short_roof_actions_emits_diagonal_and_feedback_accepts():
    cursor, roof = [100, 100], [110, 115]
    actions = _short_roof_actions(cursor, roof)
    assert actions is not None
    assert sorted(actions[0]['buttons']) == ['down', 'right']
    state = {'step': 3, 'screen_kind': 'map',
             'map_cursor_feedback': {'step': 3, 'kind': 'map',
                                     'cursor': cursor, 'roof': roof}}
    assert map_cursor_feedback(state, actions) is True


@pytest.mark.parametrize('buttons,ok', [
    (['right'], True), (['up'], True),
    (['right', 'down'], True), (['up', 'left'], True),
    (['left', 'right'], False), (['up', 'down'], False),
    (['right', 'down', 'up'], False), (['a'], False), (['right', 'a'], False),
])
def test_nav_hold_feedback_button_contract(buttons, ok):
    actions = [{'type': 'pad', 'buttons': buttons, 'hold_ms': 100}]
    state = {'step': 3, 'screen_kind': 'world_map',
             'nav_hold_feedback': {'step': 3, 'kind': 'world_map', 'actions': actions}}
    assert nav_hold_feedback(state, actions) is ok


def test_jump_hold_frames_mid_range_is_faster_close_range_unchanged():
    # Close range runs 1.4x so the last pixels land in about two ticks
    # instead of halving (12 -> 6 -> 3); overshoot is damped by the axis
    # gain halving in _y_jump_step (test_hanjuku_yjump_damping).
    assert _jump_hold_frames(10) == 14
    assert _jump_hold_frames(12) == 17
    # Mid range now approaches faster than the old min(20, size) clamp.
    assert _jump_hold_frames(20) == 32
    assert _jump_hold_frames(24) == 38
    assert _jump_hold_frames(32) == 48
    # Far range unchanged.
    assert _jump_hold_frames(40) == 56
    assert _jump_hold_frames(-20) == 32
