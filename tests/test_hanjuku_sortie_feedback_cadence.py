"""Short 250 ms cadence for castle-jump, X-menu and sortie transitions."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('hanjuku_sortie_cadence_entry', ROOT / 'brains/hanjuku/bot.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def test_castle_jump_uses_short_two_fifty_ms_interval():
    state = {
        'screen_kind': 'main_menu',
        'policy': {'castle_jump': {'step': 'I:c9:タオ>サヌト:1', 'phase': 'menu'}},
    }
    assert entry.observation_interval_ms(state, []) == 250


def test_general_jump_uses_short_two_fifty_ms_interval():
    state = {
        'screen_kind': 'main_menu',
        'policy': {'general_jump': {'step': 'I:c9:タオ>サヌト:1', 'phase': 'menu'}},
    }
    assert entry.observation_interval_ms(state, []) == 250


@pytest.mark.parametrize('kind', ['castle_menu', 'general_list', 'card_select', 'sortie_confirm', 'map_target'])
def test_active_sortie_menu_and_target_keep_two_fifty_ms_interval(kind):
    state = {
        'screen_kind': kind,
        'policy': {'plan': {'active': 'I:c9:タオ>サヌト:1'}},
    }
    assert entry.observation_interval_ms(state, []) == 250


def test_expect_menu_on_active_sortie_uses_two_fifty_ms_interval():
    state = {
        'screen_kind': 'map',
        'policy': {'plan': {'active': 'I:c9:タオ>サヌト:1'}, 'expect_menu': True},
    }
    assert entry.observation_interval_ms(state, []) == 250


def test_world_map_states_use_two_fifty_ms_interval():
    assert entry.observation_interval_ms({'screen_kind': 'world_map', 'policy': {}}, []) == 250
    assert entry.observation_interval_ms({
        'screen_kind': 'map',
        'policy': {'y_jump': {'step': 'I:c9:タオ>サヌト:1'}},
    }, []) == 250
    assert entry.observation_interval_ms({
        'screen_kind': 'map',
        'policy': {'world_map_wait': {'step': 'I:c9:タオ>サヌト:1'}},
    }, []) == 250


def test_main_menu_uses_two_fifty_ms_interval():
    assert entry.observation_interval_ms({'screen_kind': 'main_menu', 'policy': {}}, []) == 250


@pytest.mark.parametrize('button', ['y', 'x'])
def test_single_map_or_menu_pad_uses_two_fifty_ms_interval(button):
    actions = [{'type': 'pad', 'buttons': [button], 'hold_ms': 100}]
    assert entry.observation_interval_ms({'screen_kind': 'map', 'policy': {}}, actions) == 250


def test_held_sortie_states_still_use_active_screen_cadence():
    # castle_menu/castle_info already poll at 250 ms without an active plan.
    # Visible sortie transition screens keep the same active cadence even while
    # departure/boss-card holds stop inputs; the slow cycle is only for idle map.
    assert entry.observation_interval_ms({'screen_kind': 'castle_menu', 'policy': {}}, []) == 250
    assert entry.observation_interval_ms({
        'screen_kind': 'map_target',
        'policy': {
            'plan': {'active': 'I:c9:タオ>サヌト:1'},
            'flow': {'departure_request': {'step': 'I:c9:タオ>サヌト:1', 'status': 'requested'}},
        },
    }, []) == 250
    for hold_key in ('boss_card_hold', 'boss_stock_cancelled'):
        assert entry.observation_interval_ms({
            'screen_kind': 'card_select',
            'policy': {
                'plan': {'active': '9-B1'},
                hold_key: {'9-B1': 1},
            },
        }, []) == 250
    assert entry.observation_interval_ms({'screen_kind': 'map', 'policy': {}}, []) == 1500

@pytest.mark.parametrize('flow_state', [
    {'card_census': {'stage': 'menu', 'observations': 1}},
])
def test_card_census_in_flight_uses_two_fifty_ms_interval(flow_state):
    state = {'screen_kind': 'map', 'policy': {'flow': flow_state}}
    assert entry.observation_interval_ms(state, []) == 250


@pytest.mark.parametrize('kind', ['field_card_list', 'shop_list',
                                  'shop_quantity', 'shop_quantity_prompt'])
def test_card_list_and_merchant_screens_use_two_fifty_ms_interval(kind):
    state = {'screen_kind': kind, 'policy': {}}
    assert entry.observation_interval_ms(state, []) == 250


def test_card_census_menu_walk_actions_keep_two_fifty_ms_interval():
    actions = [
        {'type': 'pad', 'buttons': ['down'], 'hold_ms': 100},
        {'type': 'wait', 'ms': 60},
        {'type': 'pad', 'buttons': ['down'], 'hold_ms': 100},
    ]
    state = {'screen_kind': 'main_menu',
             'policy': {'flow': {'card_census': {'stage': 'menu'}}}}
    assert entry.observation_interval_ms(state, actions) == 250

