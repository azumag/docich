"""Lifecycle enum, transition table, and execution-contract mapping."""

import pytest

from docich.hanjuku.state.lifecycle import (ALLOWED_SORTIE_TRANSITIONS,
                                            LIVE_ORDER_STATES, MARCHING_STATUSES,
                                            RETIRED_ORDER_STATES, OrderState,
                                            SortieStatus, coerce_order_state,
                                            coerce_sortie_status,
                                            transition_sortie_status)
from docich.hanjuku.state.regions import KEY_OWNERSHIP
from docich.hanjuku_execution import Phase, execution_phase_for


def test_order_and_sortie_vocabularies_cover_the_legacy_strings():
    assert {state.value for state in OrderState} == {
        'pending', 'launched', 'launched_unconfirmed', 'done', 'failed', 'closed'}
    assert {status.value for status in SortieStatus} == {
        'launched_unconfirmed', 'en_route', 'arrived', 'overdue', 'cancelled',
        'closed', 'arrived_house', 'redirected_house', 'recalled'}
    assert OrderState.PENDING == 'pending'
    assert SortieStatus.EN_ROUTE == 'en_route'
    assert coerce_order_state('launched') is OrderState.LAUNCHED
    assert coerce_sortie_status('overdue') is SortieStatus.OVERDUE


def test_lifecycle_sets_are_enum_based():
    assert LIVE_ORDER_STATES == (OrderState.PENDING, OrderState.LAUNCHED,
                                 OrderState.LAUNCHED_UNCONFIRMED)
    assert RETIRED_ORDER_STATES == (OrderState.FAILED, OrderState.DONE)
    assert MARCHING_STATUSES == (SortieStatus.EN_ROUTE, SortieStatus.LAUNCHED_UNCONFIRMED,
                                 OrderState.LAUNCHED, OrderState.PENDING)


def test_allowed_sortie_transitions_are_applied_and_strictly_checked():
    sortie = {'status': 'launched_unconfirmed'}
    assert transition_sortie_status(sortie, SortieStatus.EN_ROUTE, strict=True) is True
    assert sortie['status'] is SortieStatus.EN_ROUTE
    assert transition_sortie_status(sortie, SortieStatus.OVERDUE, strict=True) is True
    assert transition_sortie_status(sortie, SortieStatus.ARRIVED, strict=True) is True
    assert sortie['status'] is SortieStatus.ARRIVED
    with pytest.raises(ValueError):
        transition_sortie_status(sortie, SortieStatus.CANCELLED,
                                 reason='test invalid terminal rollback', strict=True)
    assert sortie['status'] is SortieStatus.ARRIVED


def test_invalid_transition_is_non_destructive_without_strict_mode():
    sortie = {'status': 'closed'}
    assert transition_sortie_status(sortie, 'en_route', reason='corrupt retry') is False
    assert sortie['status'] == 'closed'
    assert sortie['invalid_status_transition']['to'] == 'en_route'


def test_every_declared_transition_target_is_a_sortie_status():
    assert set(ALLOWED_SORTIE_TRANSITIONS) == set(SortieStatus)
    for source, targets in ALLOWED_SORTIE_TRANSITIONS.items():
        assert isinstance(source, SortieStatus)
        assert all(isinstance(target, SortieStatus) for target in targets)


def test_execution_phase_contract_mapping():
    assert execution_phase_for(OrderState.PENDING) is Phase.READY
    assert execution_phase_for(OrderState.LAUNCHED_UNCONFIRMED,
                               SortieStatus.LAUNCHED_UNCONFIRMED) is Phase.UNCERTAIN
    assert execution_phase_for(OrderState.LAUNCHED, SortieStatus.EN_ROUTE) is Phase.DEPARTED
    assert execution_phase_for(OrderState.DONE) is Phase.DEPARTED
    assert execution_phase_for(OrderState.FAILED, SortieStatus.CANCELLED) is Phase.CANCELLED
    assert execution_phase_for(OrderState.CLOSED, SortieStatus.CLOSED) is Phase.CANCELLED


def test_orders_and_sorties_remain_distinct_owned_regions():
    assert KEY_OWNERSHIP['orders']['region'] != KEY_OWNERSHIP['sorties']['region']
    assert KEY_OWNERSHIP['orders']['lifetime'] == 'chapter'
    assert KEY_OWNERSHIP['sorties']['lifetime'] == 'chapter'
