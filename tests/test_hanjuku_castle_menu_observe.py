"""Castle menu / status screens and map single-A taps poll at 250 ms.

Opening しゅつげき / ステータス used to stall 1500 ms per observation when
no plan was active, producing a 2-3 s input lag before the first input.
"""
import importlib.util
from pathlib import Path

from docich.hanjuku.os_layer.commands import pad

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('castle_lag_entry',
                                              ROOT / 'brains/hanjuku/bot.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def _state(screen_kind, policy=None):
    return {'step': 8, 'screen_kind': screen_kind,
            'policy': policy if policy is not None else {}}


def test_castle_menu_polls_fast_without_active_plan():
    assert entry.observation_interval_ms(
        _state('castle_menu'), []) == 250


def test_castle_info_polls_fast_without_active_plan():
    assert entry.observation_interval_ms(
        _state('castle_info'), []) == 250


def test_castle_menu_polls_fast_with_navigation_actions():
    assert entry.observation_interval_ms(
        _state('castle_menu'), [pad('down')]) == 250


def test_map_single_a_polls_fast_without_active_plan():
    assert entry.observation_interval_ms(
        _state('map'), [pad('a')]) == 250


def test_map_idle_without_plan_still_slow():
    assert entry.observation_interval_ms(
        _state('map'), []) == 1500


def test_expect_menu_unknown_frame_polls_fast():
    state = _state('unknown', {'expect_menu': True})
    assert entry.observation_interval_ms(state, []) == 250


def test_expect_menu_text_frame_polls_fast():
    state = _state('text', {'expect_menu': True})
    assert entry.observation_interval_ms(state, []) == 250


def test_expect_menu_false_keeps_slow_cadence():
    state = _state('unknown', {'expect_menu': False})
    assert entry.observation_interval_ms(state, []) == 1500
