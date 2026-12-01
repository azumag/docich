"""docich#6029: a settled release must not be recorded as unverified."""
from types import SimpleNamespace

from docich.corner_rotation import CornerRotationManager


def _manager(resolutions, settled):
    manager = CornerRotationManager.__new__(CornerRotationManager)
    manager._record_failed_corner = (
        lambda state, reservation, **kwargs: resolutions.append(kwargs["resolution"]))
    manager._mark_released_request = lambda *args, **kwargs: None
    manager._release_program_owner = lambda adapter: None
    manager._sweep_orphaned_auto_restore = lambda state: None
    manager.adapters = {"a": SimpleNamespace(
        settle_released_failure=lambda request_id: settled)}
    return manager


def _release(manager):
    state = {"history": [], "pending": {}}
    reservation = {"corner": "a", "request_id": "r1"}
    manager._release_failed_corner(
        state, reservation, manager.adapters["a"],
        error_kind="execution-unverified", now=100.0)
    return state


def test_a_retired_owner_is_recorded_as_released():
    resolutions = []
    state = _release(_manager(resolutions, True))
    assert resolutions == ["released"]
    assert state["pending"] is None


def test_a_deferred_settle_keeps_released_unverified():
    resolutions = []
    _release(_manager(resolutions, None))
    assert resolutions == ["released-unverified"]


def test_a_refused_settle_keeps_released_unverified():
    resolutions = []
    _release(_manager(resolutions, False))
    assert resolutions == ["released-unverified"]
