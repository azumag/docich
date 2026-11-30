"""Short 250 ms cadence for castle-jump, X-menu and sortie transitions."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('hanjuku_sortie_cadence_entry', ROOT / 'brains/hanjuku/bot.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def _pad(button):
    return {'type': 'pad', 'buttons': [button], 'hold_ms': 100}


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


def test_inactive_or_held_sortie_states_keep_normal_fifteen_hundred_ms_interval():
    assert entry.observation_interval_ms({'screen_kind': 'castle_menu', 'policy': {}}, []) == 1500
    assert entry.observation_interval_ms({
        'screen_kind': 'map_target',
        'policy': {
            'plan': {'active': 'I:c9:タオ>サヌト:1'},
            'flow': {'departure_request': {'step': 'I:c9:タオ>サヌト:1', 'status': 'requested'}},
        },
    }, []) == 1500
    for hold_key in ('boss_card_hold', 'boss_stock_cancelled'):
        assert entry.observation_interval_ms({
            'screen_kind': 'card_select',
            'policy': {
                'plan': {'active': '9-B1'},
                hold_key: {'9-B1': 1},
            },
        }, []) == 1500


def test_card_census_and_field_card_list_use_two_fifty_ms_interval():
    # 全所持読みは40観測上限なので、戦闘割り込み (card_census_abort) を避けるため
    # 進行中は常に 250ms。フィールドのきりふだ一覧も同じ所有者の画面。
    assert entry.observation_interval_ms({
        'screen_kind': 'map',
        'policy': {'flow': {'card_census': {'stage': 'menu', 'observations': 3}}},
    }, []) == 250
    assert entry.observation_interval_ms({
        'screen_kind': 'field_card_list', 'policy': {},
    }, [_pad('down')]) == 250


@pytest.mark.parametrize('kind', ['shop_list', 'shop_quantity', 'shop_quantity_prompt'])
@pytest.mark.parametrize('actions', [
    [_pad('down')], [_pad('a')], [_pad('b')],
    [_pad('down'), {'type': 'wait', 'ms': 50}, _pad('down')],
])
def test_merchant_screens_use_two_fifty_ms_interval(kind, actions):
    # 商品選択 A・数量確定 A・見積確認 A・終了 B を含め、商人画面は全操作 250ms。
    assert entry.observation_interval_ms({'screen_kind': kind, 'policy': {}},
                                         actions) == 250
