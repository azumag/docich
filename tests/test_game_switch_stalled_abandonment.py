"""Fenced unsaved abandonment of a proven stalled active runtime."""

import copy
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import game_switch
from docich.naming import runtime_names


def runtime(generation=1, game="nethack"):
    names = runtime_names(generation)
    return {
        "game": game,
        "adapter": "cli",
        "generation": generation,
        "runtime_id": f"g{generation}-abcdef",
        "lease_id": str(uuid.uuid4()),
        "game_window": names.game_window,
        "agent_window": names.agent_window,
        "adapter_session": names.adapter_session,
        "started_at": "2026-09-02T10:00:00Z",
    }


class FakeAdapter:
    name = "cli"
    agent_enabled = False

    def __init__(self, spec, *, supported=True, gone=True):
        self.spec = spec
        self.name = spec.adapter
        self.live = True
        self.calls = []
        self.gone = gone
        if supported:
            self.supports_stalled_abandonment = True

    def preflight(self, deadline, cancel):
        pass

    def materialize_runtime(self, deadline, cancel):
        pass

    def readiness(self, deadline, cancel):
        pass

    def start_agent(self, deadline, cancel):
        pass

    def stop_agent(self, deadline, cancel):
        self.calls.append("stop_agent")

    def cleanup_runtime(self, deadline, cancel):
        self.calls.append("cleanup_runtime")
        self.live = False

    def alive(self, deadline, cancel):
        return self.live

    def runtime_processes_gone(self, deadline, cancel):
        self.calls.append("runtime_processes_gone")
        return self.gone


def make_coordinator(tmp_path, *, supported=True, gone=True):
    store = game_switch.GameSwitchStore(tmp_path / "run")
    store.initialize()
    active = runtime()
    state, _ = store.canonical.load()
    state.update(phase="ready", active=active, next_generation=2)
    store.canonical.save(state)
    adapters = {}

    def factory(spec):
        adapter = FakeAdapter(spec, supported=supported, gone=gone)
        adapters[spec.runtime_id] = adapter
        return adapter

    coordinator = game_switch.GameSwitchCoordinator(
        store, factory, default_timeout_s=3.0, quiesce_verify_timeout_s=0.05,
        poll_interval_s=0.005,
    )
    snapshot, missing = store.canonical.load()
    assert not missing
    return coordinator, store, active, copy.deepcopy(snapshot), adapters


def source(active, **changes):
    out = {key: active[key] for key in ("game", "runtime_id", "generation", "lease_id")}
    out.update(changes)
    return out


def test_stalled_abandonment_teardown_requires_process_proof_then_commits_idle(tmp_path):
    coordinator, store, active, snapshot, adapters = make_coordinator(tmp_path)

    result = coordinator.abandon_stalled_active(
        expected_snapshot=snapshot, expected_source=source(active),
            abandonment_request_id="rotation-123", timeout_s=2.0,
    )

    assert result.status == "succeeded"
    adapter = adapters[active["runtime_id"]]
    assert adapter.calls[:2] == ["stop_agent", "cleanup_runtime"]
    assert "runtime_processes_gone" in adapter.calls
    final, _ = store.canonical.load()
    assert final["phase"] == "idle"
    assert final["active"] is None
    assert final["last_result"]["abandonment_reason"] == "stalled"
    assert final["last_result"]["abandonment_request_id"] == "rotation-123"
    assert final["last_result"]["abandoned_runtime"] == source(active)



def test_abandonment_audit_survives_retiring_cleanup(tmp_path):
    coordinator, store, active, snapshot, adapters = make_coordinator(tmp_path)
    retiring = runtime(2, "sorengame")
    retiring["adapter"] = "soren"
    state, _ = store.canonical.load()
    state["retiring"] = [retiring]
    state["next_generation"] = 3
    store.canonical.save(state)
    snapshot, missing = store.canonical.load()
    assert not missing

    result = coordinator.abandon_stalled_active(
        expected_snapshot=snapshot, expected_source=source(active),
        abandonment_request_id="rotation-123", timeout_s=2.0,
    )

    assert result.status == "succeeded"
    final, _ = store.canonical.load()
    assert final["retiring"] == []
    assert final["last_result"]["abandonment_request_id"] == "rotation-123"
    assert final["last_result"]["abandoned_runtime"] == source(active)
    assert retiring["runtime_id"] in adapters

def test_unproven_process_scan_never_changes_canonical(tmp_path):
    for gone in (False, None):
        with make_coordinator_subtest(tmp_path, gone) as (coordinator, store, active, snapshot, adapters):
            result = coordinator.abandon_stalled_active(
                expected_snapshot=snapshot, expected_source=source(active),
            abandonment_request_id="rotation-123", timeout_s=2.0,
            )
            assert result.status == "failed"
            assert result.error_code == game_switch.ERROR_QUIESCE_FAILED
            final, _ = store.canonical.load()
            assert final == snapshot
            adapter = adapters[active["runtime_id"]]
            assert adapter.calls[:2] == ["stop_agent", "cleanup_runtime"]


def make_coordinator_subtest(tmp_path, gone):
    # Keep each subcase in an isolated store under the pytest tmp_path.
    import contextlib

    @contextlib.contextmanager
    def cm():
        case = tmp_path / f"case-{gone}"
        case.mkdir()
        yield make_coordinator(case, gone=gone)
    return cm()



def test_non_nethack_active_is_rejected_even_with_adapter_opt_in(tmp_path):
    coordinator, store, active, snapshot, adapters = make_coordinator(tmp_path)
    active["game"] = "robots"
    state, _ = store.canonical.load()
    state["active"] = dict(active)
    store.canonical.save(state)
    snapshot, missing = store.canonical.load()
    assert not missing

    result = coordinator.abandon_stalled_active(
        expected_snapshot=snapshot,
        expected_source=source(active),
        abandonment_request_id="rotation-123", timeout_s=2.0,
    )

    assert result.status == "failed"
    assert result.error_code == game_switch.ERROR_SOURCE_FENCE_LOST
    final, _ = store.canonical.load()
    assert final == snapshot
    assert adapters == {}

def test_adapter_without_stalled_abandonment_opt_in_is_rejected(tmp_path):
    coordinator, store, active, snapshot, adapters = make_coordinator(tmp_path, supported=False)

    result = coordinator.abandon_stalled_active(
        expected_snapshot=snapshot, expected_source=source(active),
            abandonment_request_id="rotation-123", timeout_s=2.0,
    )

    assert result.status == "failed"
    assert result.detail == "adapter does not permit stalled abandonment"
    final, _ = store.canonical.load()
    assert final == snapshot
    adapter = adapters[active["runtime_id"]]
    assert adapter.calls == []


def test_stale_generation_or_changed_snapshot_is_rejected_before_teardown(tmp_path):
    coordinator, store, active, snapshot, adapters = make_coordinator(tmp_path)

    stale = coordinator.abandon_stalled_active(
        expected_snapshot=snapshot,
        expected_source=source(active, generation=active["generation"] + 1),
        abandonment_request_id="rotation-123", timeout_s=2.0,
    )
    assert stale.status == "failed"
    assert stale.error_code == game_switch.ERROR_SOURCE_FENCE_LOST

    changed_snapshot = copy.deepcopy(snapshot)
    changed_snapshot["revision"] += 1
    changed = coordinator.abandon_stalled_active(
        expected_snapshot=changed_snapshot,
        expected_source=source(active),
        abandonment_request_id="rotation-123", timeout_s=2.0,
    )
    assert changed.status == "failed"
    assert changed.error_code == game_switch.ERROR_SOURCE_FENCE_LOST
    final, _ = store.canonical.load()
    assert final == snapshot
    assert adapters == {}
