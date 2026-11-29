from docich.hanjuku.state.regions import flow as _state_flow
from docich.hanjuku.flows import house
from docich.hanjuku.flows.house_phases import (HousePhase, MONTH_SCAN_RESUME_PHASES,
                                               house_state, is_menu_owner,
                                               is_roster_scan, is_status_phase)
from docich.hanjuku.state.regions import KEY_OWNERSHIP, flow, migrate_legacy_state


def test_house_phase_enum_covers_the_current_flow_vocabulary():
    values = {phase.value for phase in HousePhase}
    expected = {
        'month_open', 'open_roster', 'roster', 'status', 'roster_next',
        'roster_advance', 'leave_roster', 'level_status', 'leave_status',
        'income_next', 'income_view', 'income_open', 'income_verify', 'income_close',
        'castle_check_next', 'castle_check_open', 'castle_check_pick',
        'castle_check_focus', 'castle_check_menu', 'castle_check_read',
        'castle_check_close',
        'find_castle', 'castle_view', 'castle_open', 'castle_verify',
        'castle_sortie', 'castle_pick', 'castle_kit', 'castle_confirm',
        'repair_recheck',
        'out_target', 'house_view', 'house_confirm', 'travel', 'buy', 'receipt',
        'decline', 'decline_done', 'verify_open', 'verify_pick', 'verify_status',
        'find_field', 'field_roster_open', 'field_pick', 'field_open',
        'field_status', 'field_read', 'unit_move',
        'return_close', 'return_done', 'return_view', 'return_confirm', 'close',
    }
    assert values == expected
    assert len(values) == 53  # 現行 main の実フェーズ数（共有資料の51は2件不足）


def test_phase_transition_rejects_an_unknown_phase():
    state = {'phase': HousePhase.ROSTER}
    try:
        house._phase(state, 'roster typo')
    except ValueError as exc:
        assert 'unknown house phase' in str(exc)
    else:
        raise AssertionError('unknown house phase was accepted')
    assert state['phase'] == HousePhase.ROSTER


def test_phase_transition_stores_json_compatible_enum_strings():
    state = {}
    house._phase(state, 'roster')
    assert state['phase'] is HousePhase.ROSTER
    assert state['phase'] == 'roster'
    assert isinstance(state['phase'], str)


def test_house_is_a_migrated_flow_key_and_legacy_flat_state_is_relocated():
    assert _state_flow(KEY_OWNERSHIP)['house']['migrated'] is True
    mem = {'house': {'phase': 'roster', 'chapter': 1}}
    migrate_legacy_state(mem)
    assert 'house' not in mem
    assert flow(mem)['house']['phase'] == 'roster'


def test_house_phase_predicates_use_the_enum_vocabulary():
    mem = {'flow': {'house': {'phase': 'open_roster'}}}
    assert house_state(mem)['phase'] == 'open_roster'
    assert is_menu_owner(mem) is True
    assert is_roster_scan(mem) is False
    assert is_status_phase(mem) is False
    _state_flow(mem['flow'])['house']['phase'] = HousePhase.STATUS
    assert is_roster_scan(mem) is True
    assert is_status_phase(mem) is True
    assert HousePhase.OPEN_ROSTER in MONTH_SCAN_RESUME_PHASES
