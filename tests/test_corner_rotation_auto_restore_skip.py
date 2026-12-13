"""docich#6029: a parked plane must leave a durable reason, not silent noops."""
from contextlib import nullcontext
from types import SimpleNamespace

from docich.corner_rotation import CornerRotationManager


class _Store:
    def __init__(self, canonical):
        self._canonical = canonical

    def lock(self, exclusive=False):
        return nullcontext()

    @property
    def canonical(self):
        return self._canonical


class _Canonical:
    def __init__(self, data):
        self._data = data

    def load(self):
        return dict(self._data), False


def _manager():
    return CornerRotationManager.__new__(CornerRotationManager)


def _adapter(phase):
    return SimpleNamespace(
        manager=SimpleNamespace(store=_Store(_Canonical({"phase": phase}))),
        recover_failed_restore=lambda: SimpleNamespace(status="noop"),
    )


def test_a_parked_plane_records_its_skip_reason():
    manager = _manager()
    state = {}
    pending = {"request_id": "r1", "corner": "a"}
    assert manager._run_auto_restore_recovery(state, pending, _adapter("failed"), 100.0) is None
    skip = state["auto_restore_skip"]
    assert skip["reason"] == "plane_phase_parked"
    assert skip["plane_phase"] == "failed"
    assert skip["request_id"] == "r1"
    assert skip["corner"] == "a"
    assert skip["at"] == 100.0
    # The replay budget itself stays untouched (#2479).
    assert "auto_restore" not in state


def test_a_ready_plane_does_not_record_a_skip():
    manager = _manager()
    state = {}
    pending = {"request_id": "r1", "corner": "a"}
    adapter = _adapter("ready")
    manager._run_auto_restore_recovery(state, pending, adapter, 10.0)
    assert "auto_restore_skip" not in state
