"""高速化回帰: メニューバッチfeedback・斜め同時押し・Yジャンプ減速帯。"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.os_layer.commands import (
    MENU_NAV_BATCH_MAX, MENU_NAV_RELEASE_MS, menu_navigation_feedback, pad)
from docich.hanjuku.os_layer.navigation import (
    COARSE_HOLD_FRAMES, MAX_HOLD_FRAMES, SCREEN_HOLD_FRAMES, _diag_actions, _hold_motion_px,
    _screen_hold_frames, _screen_motion_px, screen_hold_plan,
    _jump_hold_frames, _short_roof_actions, map_cursor_feedback,
    nav_hold_feedback, nav_step)
from docich.hanjuku_pixels import Frame
from docich.hanjuku_screen import Screen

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
    # A confirm may ride a strictly reviewed fixed-menu batch path.
    confirm = [pad('down'), dict(WAIT), pad('a')]
    assert menu_navigation_feedback(menu_state('castle_menu'), confirm) is True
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


def _field_screen(x=120, y=120):
    return Screen(lines=[], hand=None, text='', kind='map', cursor=(x, y),
                  header={'chapter': 1, 'year': 1, 'month': 2, 'gold': 100})


def _nav_frame():
    return Frame(256, 224, bytes(256 * 224 * 3))


def test_far_navigation_uses_coarse_hold_and_near_navigation_stays_precise():
    mem = {'chapter': 1, 'cursor': [100, 100], 'uncertain': False, '_records': []}
    far = nav_step(_field_screen(), mem, _nav_frame(), [260, 100])
    assert far == [pad('right', COARSE_HOLD_FRAMES)]
    assert mem['nav_last']['expected'] == [_hold_motion_px(COARSE_HOLD_FRAMES), 0]
    assert _hold_motion_px(COARSE_HOLD_FRAMES) > COARSE_HOLD_FRAMES

    mem = {'chapter': 1, 'cursor': [100, 100], 'uncertain': False, '_records': []}
    near = nav_step(_field_screen(), mem, _nav_frame(), [120, 100])
    assert near == [pad('right', 20)]
    assert len(near[0]['buttons']) == 1
    assert round(near[0]['hold_ms'] * 60 / 1000) <= MAX_HOLD_FRAMES
    assert mem['nav_last']['expected'] == [20, 0]


def test_far_diagonal_navigation_is_one_simultaneous_press():
    mem = {'chapter': 1, 'cursor': [100, 100], 'uncertain': False, '_records': []}
    actions = nav_step(_field_screen(), mem, _nav_frame(), [260, 180])
    assert len(actions) == 1
    assert sorted(actions[0]['buttons']) == ['down', 'right']
    assert round(actions[0]['hold_ms'] * 60 / 1000) == COARSE_HOLD_FRAMES


def test_diagonal_residual_motion_is_estimated_as_separate_holds():
    mem = {'chapter': 1, 'cursor': [100, 100], 'uncertain': False, '_records': []}
    actions = nav_step(_field_screen(), mem, _nav_frame(), [260, 120])
    assert sorted(actions[0]['buttons']) == ['down', 'right']
    assert actions[1]['buttons'] == ['right']
    shared = round(actions[0]['hold_ms'] * 60 / 1000)
    residual = round(actions[1]['hold_ms'] * 60 / 1000)
    assert mem['nav_last']['expected'] == [
        _hold_motion_px(shared) + _hold_motion_px(residual), _hold_motion_px(shared)]


def test_lost_cursor_with_known_hero_castle_selects_before_spiral_search():
    home = 'アルマムーン'
    mem = {'chapter': 1, '_records': [], 'cursor': [500, 500], 'uncertain': True,
           'nav_search': True, 'tick': 10, 'select_tick': 9,
           'captured': [home], 'garrison': {home: ['どうし', 'リーキ']}}
    goal = chart.castles(1)['ゴーメン']
    assert nav_step(_field_screen(), mem, _nav_frame(), goal, step='X1') == [pad('select')]
    assert mem['cursor'] == list(chart.castles(1)[home])
    assert 'nav_search' not in mem


def test_jump_hold_frames_follow_the_measured_acceleration():
    # 0.5 view px a frame, 1 px a frame after the 32nd; both ranges stop just
    # short so the last pixels land on the next look.
    assert [_jump_hold_frames(d) for d in (10, 12, 20, 24, 32, 40, 60)] == [
        18, 22, 35, 39, 47, 55, 75]
    assert _jump_hold_frames(-20) == 35


# (frames, px) replayed from a g1754 save, right / down / both together.
MEASURED = [(4, 4), (10, 10), (20, 20), (28, 28), (32, 32), (40, 48), (50, 68),
            (56, 80), (60, 88), (70, 108), (80, 128)]


def test_screen_hold_matches_the_measured_cursor():
    for frames, px in MEASURED:
        assert _screen_motion_px(frames) == px
        assert _screen_hold_frames(px) == frames
    assert _screen_hold_frames(1000) == SCREEN_HOLD_FRAMES


def test_one_press_reaches_every_goal_on_the_screen():
    for dx in range(0, 161, 7):
        for dy in range(0, 161, 7):
            fx, fy = screen_hold_plan(dx, dy)
            shared, rest = min(fx, fy), abs(fx - fy)
            long = _screen_motion_px(shared) + _screen_motion_px(rest)
            if max(fx, fy) < SCREEN_HOLD_FRAMES:
                assert 0 <= max(dx, dy) - long <= 2
                assert 0 <= min(dx, dy) - _screen_motion_px(shared) <= 1


def test_goal_on_this_screen_is_one_press_and_its_motion_is_integrated():
    mem = {'chapter': 1, 'cursor': [100, 100], 'uncertain': False, '_records': []}
    assert nav_step(_field_screen(60, 60), mem, _nav_frame(), [228, 100]) == [pad('right', 80)]
    assert mem['nav_last']['expected'] == [128, 0]
