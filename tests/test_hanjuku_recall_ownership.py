"""Ownership split and legacy migration for recall/camp-recheck sessions."""

import pytest

from docich.hanjuku.flows import camp_recheck
from docich.hanjuku.state.recall_phases import (CampRecheckStage, RecallStage,
                                                RecallVerificationStatus)
from docich.hanjuku.state.regions import KEY_OWNERSHIP, flow as _flow


def mem():
    return {'chapter': 1, 'tick': 10, '_records': [],
            '_run_identity': {'game': 'hanjuku-hero', 'runtime_id': 'rid', 'generation': 1}}


def test_recall_vocabularies_are_string_enums():
    assert RecallStage.AWAIT_DISPATCH == 'await_dispatch'
    assert CampRecheckStage.RECHECK_READ == 'recheck_read'
    assert RecallVerificationStatus.NEEDS_OBSERVATION == 'needs_observation'
    assert isinstance(RecallStage.MENU, str)


def test_camp_recheck_is_a_migrated_flow_region():
    assert KEY_OWNERSHIP['camp_recheck']['region'] == KEY_OWNERSHIP['recall']['region']
    assert KEY_OWNERSHIP['camp_recheck']['lifetime'] == 'procedure'
    assert KEY_OWNERSHIP['camp_recheck']['migrated'] is True


def test_legacy_mixed_recheck_state_migrates_to_camp_recheck_key():
    state = mem()
    legacy = {'stage': 'recheck_read', 'retreat_recheck': True, 'general': 'ゼウス'}
    _flow(state)['recall'] = legacy
    assert camp_recheck.camp_state(state) is legacy
    assert _flow(state).get('recall') is None
    assert _flow(state)['camp_recheck'] is legacy


def test_operational_stage_is_owned_by_recall_not_camp_recheck():
    state = mem()
    session = {'stage': 'menu', 'retreat_recheck': True, 'general': 'ゼウス'}
    _flow(state)['camp_recheck'] = session
    assert camp_recheck.camp_state(state) is None
    assert _flow(state)['recall'] is session
    assert 'camp_recheck' not in _flow(state)


def test_transition_helper_rejects_unknown_stage():
    session = {}
    with pytest.raises(ValueError):
        camp_recheck._advance(session, 'not_a_stage')


def test_menu_stage_recheck_accepts_the_wrong_castle_menu_as_owned_evidence():
    assert 'castle_menu' in camp_recheck._ALLOWED_KINDS[RecallStage.MENU]
