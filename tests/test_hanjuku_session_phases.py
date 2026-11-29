import pytest
from docich.hanjuku.state.session_phases import (
    ArrivalProbePhase, ArmyCheckStage, BossPursuitPhase, CardCensusAwait,
    CardCensusMode, CardCensusStage, MonthSubStage, PostMonthStage,
    coerce_army_check_stage, coerce_arrival_probe_phase,
    coerce_boss_pursuit_phase, coerce_card_census_await,
    coerce_card_census_mode, coerce_card_census_stage,
    coerce_month_sub_stage, coerce_post_month_stage)
from docich.hanjuku.state.regions import clear_procedure_session, flow


def test_session_phase_enums_are_json_compatible_and_cover_expected_vocabularies():
    assert len(PostMonthStage) == 19
    assert len(BossPursuitPhase) == 7
    assert len(ArrivalProbePhase) == 5
    assert {x.value for x in ArmyCheckStage} == {'opening','requested','quantity_requested','closing','measured','unverified'}
    assert {x.value for x in MonthSubStage} == {'choosing','recovering'}
    assert isinstance(PostMonthStage.MANIFEST, str)


def test_session_phase_coercers_accept_strings_and_reject_unknown_values():
    assert coerce_post_month_stage('blocked') is PostMonthStage.BLOCKED
    assert coerce_card_census_stage('menu') is CardCensusStage.MENU
    assert coerce_card_census_mode('recover') is CardCensusMode.RECOVER
    assert coerce_card_census_await('scroll') is CardCensusAwait.SCROLL
    assert coerce_card_census_mode(None) is None
    assert coerce_army_check_stage(ArmyCheckStage.MEASURED) is ArmyCheckStage.MEASURED
    assert coerce_month_sub_stage(None) is None
    assert coerce_boss_pursuit_phase('close') is BossPursuitPhase.CLOSE
    assert coerce_arrival_probe_phase('backout') is ArrivalProbePhase.BACKOUT
    for coerce in (coerce_post_month_stage, coerce_card_census_stage,
                   coerce_army_check_stage, coerce_boss_pursuit_phase,
                   coerce_arrival_probe_phase):
        with pytest.raises(ValueError):
            coerce('not-a-stage')


def test_clear_procedure_session_removes_only_matching_flow_owner_keys():
    mem = {'flow': {'card_census': {'stage': 'menu'}, 'card_census_due': {'x': 1},
                    'post_month_status': {'stage': 'roster'}}}
    removed = clear_procedure_session(mem, 'card_census')
    assert set(removed) == {'card_census'}
    assert 'card_census' not in _flow(flow)(mem)
    assert 'post_month_status' in _flow(flow)(mem)
    with pytest.raises(ValueError):
        clear_procedure_session(mem, '')

from docich.hanjuku.state.regions import flow as _flow
