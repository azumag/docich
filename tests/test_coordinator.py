"""P1 coordinator tests: state machine, idempotency, failure/rollback and
crash boundaries over the P0 store with fake replace-mode adapters."""

import json
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import game_switch  # noqa: E402
from docich import config  # noqa: E402
from docich.adapters import AdapterError  # noqa: E402
from docich.naming import runtime_names  # noqa: E402
from docich.nethack_corner import NethackCornerManager  # noqa: E402
from docich.nethack_run import NethackRunError, NethackRunStore  # noqa: E402
from docich.nethack_source import verify_restoration  # noqa: E402


class InjectedCrash(RuntimeError):
    pass


class FailN:
    """Raises ``exc`` for the first ``n`` calls, then succeeds."""

    def __init__(self, exc, n=1):
        self.exc = exc
        self.n = n

    def __call__(self):
        if self.n > 0:
            self.n -= 1
            raise self.exc


class FailAfter:
    """Succeeds for the first ``after`` calls, then raises ``exc``."""

    def __init__(self, exc, after=1):
        self.exc = exc
        self.after = after
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.calls > self.after:
            raise self.exc


class FailOn:
    """Raises ``exc`` exactly on the ``n``-th call, succeeds otherwise."""

    def __init__(self, exc, n):
        self.exc = exc
        self.n = n
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.calls == self.n:
            raise self.exc


class FakeRuntime:
    def __init__(self, spec):
        self.spec = spec
        self.materialized = False
        self.alive = False
        self.cleaned = False
        self.agent_started = False
        self.agent_stopped = False
        self.agent_lease = None
        self.events = []


class FakeAdapter:
    def __init__(self, spec, behavior, runtime):
        self.spec = spec
        self.behavior = behavior
        self.runtime = runtime
        self.name = behavior.get("name", "cli")
        self.agent_enabled = bool(behavior.get("agent_enabled", True))

    def _maybe_fail(self, key):
        value = self.behavior.get(key)
        if value is None:
            return
        if callable(value):
            value()
        else:
            raise value

    def _maybe_hang(self, key, cancel):
        value = self.behavior.get(key)
        if value is None:
            return
        # Cooperative adapter: stop without side effects once cancel is set.
        while not value.is_set() and not cancel.is_set():
            value.wait(0.05)
        if cancel.is_set():
            raise game_switch.ReadinessTimeoutError("cancelled")

    def preflight(self, deadline, cancel):
        self._maybe_hang("hang_preflight", cancel)
        self._maybe_fail("preflight_error")

    def materialize_runtime(self, deadline, cancel):
        self._maybe_hang("hang_materialize", cancel)
        self._maybe_fail("materialize_error")
        if not self.runtime.materialized and not self.runtime.cleaned:
            self.runtime.materialized = True
            self.runtime.alive = True
            self.runtime.events.append("materialize")

    def readiness(self, deadline, cancel):
        self._maybe_fail("readiness_error")
        if time.monotonic() >= deadline:
            raise game_switch.ReadinessTimeoutError("fake deadline exceeded")
        if self.runtime.materialized and not self.runtime.alive:
            raise game_switch.ReadinessTimeoutError("runtime dead before ready")
        self.runtime.events.append("readiness")

    def alive(self, deadline, cancel):
        self._maybe_hang("hang_alive", cancel)
        self._maybe_fail("alive_error")
        return self.runtime.materialized and self.runtime.alive and not self.runtime.cleaned

    def cleanup_runtime(self, deadline, cancel):
        self._maybe_hang("hang_cleanup", cancel)
        self._maybe_fail("cleanup_error")
        if self.behavior.get("immortal"):
            return
        if self.runtime.alive:
            self.runtime.alive = False
            self.runtime.cleaned = True
            self.runtime.events.append("cleanup")

    def start_agent(self, deadline, cancel):
        self._maybe_hang("hang_agent_start", cancel)
        self._maybe_fail("agent_start_error")
        self.runtime.agent_started = True
        self.runtime.agent_stopped = False
        self.runtime.agent_lease = self.spec.lease_id
        self.runtime.events.append("agent_start")

    def stop_agent(self, deadline, cancel):
        self._maybe_fail("agent_stop_error")
        self.runtime.agent_stopped = True
        self.runtime.events.append("agent_stop")

    def agent_alive(self, deadline, cancel):
        self._maybe_fail("agent_alive_error")
        return self.runtime.agent_started and not self.runtime.agent_stopped


class FakeAdapterFactory:
    """Resolves ``(game, generation)`` to one persistent adapter instance.

    Re-calling with the same identity refreshes the bound spec (the real
    factory would construct an adapter for that spec), so a re-issued lease
    is observable through the adapter.
    """

    def __init__(self, behaviors):
        self.behaviors = behaviors
        self.adapters = {}

    def __call__(self, spec):
        if spec.game not in self.behaviors:
            raise AdapterError(f"ゲーム定義が見つかりません: {spec.game}")
        key = (spec.game, spec.generation)
        if key not in self.adapters:
            self.adapters[key] = FakeAdapter(spec, self.behaviors[spec.game], FakeRuntime(spec))
        else:
            self.adapters[key].spec = spec
        return self.adapters[key]

    def adapter(self, game, generation):
        return self.adapters.get((game, generation))


def _runtime_dict(generation, game):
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
        "started_at": "2026-09-03T00:00:00Z",
    }


class CoordinatorTestBase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tempdir.name) / "run"
        self.store = game_switch.GameSwitchStore(self.state_dir)
        self.behaviors = {
            "nethack": {},
            "robots": {},
            "hanjuku": {},
        }
        self.factory = FakeAdapterFactory(self.behaviors)
        self.coordinator = game_switch.GameSwitchCoordinator(
            self.store,
            self.factory,
            quiesce_verify_timeout_s=0.3,
            poll_interval_s=0.01,
            default_timeout_s=60,
            step_timeouts=game_switch.StepTimeouts(
                preflight_s=2.0,
                stop_agent_s=2.0,
                start_s=2.0,
                agent_start_s=2.0,
                cleanup_s=2.0,
                probe_s=0.5,
            ),
        )

    def tearDown(self):
        self.tempdir.cleanup()

    def mirror_text(self):
        path = self.state_dir / "current_game"
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8").strip()

    def canonical(self):
        state, _ = self.store.canonical.load()
        return state

    def _crash_on_replace(self, n):
        count = {"n": 0}

        def hook(stage, _path):
            if stage == "after_replace":
                count["n"] += 1
                if count["n"] == n:
                    raise InjectedCrash(f"replace#{n}")

        return hook

    def _crash_on_fsync(self, n):
        count = {"n": 0}

        def hook(stage, _path):
            if stage == "after_file_fsync":
                count["n"] += 1
                if count["n"] == n:
                    raise InjectedCrash(f"fsync#{n}")

        return hook


class TestStart(CoordinatorTestBase):
    def test_start_success(self):
        result = self.coordinator.start("nethack")
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.to_game, "nethack")
        self.assertEqual(result.generation, 1)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 1)
        self.assertEqual(state["active"]["lease_id"], self.factory.adapter("nethack", 1).spec.lease_id)
        self.assertEqual(self.mirror_text(), "nethack")
        adapter = self.factory.adapter("nethack", 1)
        self.assertEqual(adapter.runtime.events, ["materialize", "readiness", "agent_start"])
        receipt = self.store.receipts.load(result.request_id)
        self.assertEqual(receipt["status"], "succeeded")

    def test_start_unknown_game_fails_closed(self):
        result = self.coordinator.start("nosuchgame")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_INVALID_GAME)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertIsNone(state["candidate"])
        self.assertEqual(self.mirror_text(), None)

    def test_start_factory_deadline_is_timeout(self):
        def deadline_factory(_spec):
            raise game_switch.DeadlineExceededError("factory deadline")

        self.coordinator.adapter_factory = deadline_factory
        result = self.coordinator.start("nethack")

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_TIMEOUT)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertIsNone(state["candidate"])
        self.assertEqual(self.mirror_text(), None)

    def test_start_when_other_game_active_requests_switch(self):
        self.coordinator.start("nethack")
        result = self.coordinator.start("robots")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_ALREADY_ACTIVE)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")

    def test_start_same_game_is_noop_without_generation_consumption(self):
        first = self.coordinator.start("nethack")
        self.assertEqual(first.generation, 1)
        second = self.coordinator.start("nethack")
        self.assertEqual(second.status, "succeeded")
        self.assertEqual(second.detail, "既に起動中です")
        state = self.canonical()
        self.assertEqual(state["next_generation"], 2)
        self.assertEqual(len(self.store.receipts.receipts()), 1)


class TestSwitch(CoordinatorTestBase):
    def test_switch_success_stops_old_then_starts_candidate(self):
        self.coordinator.start("nethack")
        source = self.canonical()["active"]
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.from_game, "nethack")
        self.assertEqual(result.to_game, "robots")
        self.assertEqual(result.generation, 2)
        self.assertEqual(
            {key: result.receipt["result"]["source_runtime"][key]
             for key in ("game", "generation", "runtime_id")},
            {key: source[key] for key in ("game", "generation", "runtime_id")},
        )
        summary = verify_restoration(
            request_id=result.request_id,
            source_runtime=source,
            before=source,
            receipt=result.receipt,
            canonical=self.canonical(),
            previous_game="robots",
        )
        self.assertEqual(summary["source_runtime"]["runtime_id"], source["runtime_id"])
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "robots")
        self.assertEqual(state["active"]["generation"], 2)
        self.assertEqual(state["retiring"], [])
        self.assertIsNone(state["previous"])
        self.assertEqual(self.mirror_text(), "robots")
        old = self.factory.adapter("nethack", 1)
        new = self.factory.adapter("robots", 2)
        self.assertEqual(
            old.runtime.events,
            ["materialize", "readiness", "agent_start", "agent_stop", "cleanup", "agent_stop"],
        )
        self.assertEqual(new.runtime.events, ["materialize", "readiness", "agent_start"])
        self.assertEqual(old.runtime.events.index("agent_stop") < old.runtime.events.index("cleanup"), True)

    def test_switch_same_game_is_restart_with_new_generation(self):
        self.coordinator.start("nethack")
        result = self.coordinator.switch("nethack")
        self.assertEqual(result.status, "succeeded")
        state = self.canonical()
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 2)
        self.assertEqual(state["retiring"], [])

    def test_switch_from_idle_is_start(self):
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "succeeded")
        state = self.canonical()
        self.assertEqual(state["active"]["game"], "robots")
        self.assertEqual(state["active"]["generation"], 1)
        self.assertIsNone(state["previous"])

    def test_switch_disables_agent_when_target_has_none(self):
        self.behaviors["robots"]["agent_enabled"] = False
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "succeeded")
        new = self.factory.adapter("robots", 2)
        self.assertNotIn("agent_start", new.runtime.events)
        self.assertEqual(self.canonical()["active"]["game"], "robots")


class TestRestart(CoordinatorTestBase):
    def test_restart_uses_new_generation(self):
        self.coordinator.start("nethack")
        result = self.coordinator.restart()
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.to_game, "nethack")
        state = self.canonical()
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 2)

    def test_restart_without_active(self):
        result = self.coordinator.restart()
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_NO_ACTIVE_GAME)
        self.assertEqual(self.canonical()["phase"], "idle")


class TestStop(CoordinatorTestBase):
    def test_stop_stops_agent_before_game(self):
        self.coordinator.start("nethack")
        source = self.canonical()["active"]
        result = self.coordinator.stop()
        self.assertEqual(result.status, "succeeded")
        summary = verify_restoration(
            request_id=result.request_id, source_runtime=source, before=source,
            receipt=result.receipt, canonical=self.canonical(), previous_game=None,
        )
        self.assertIsNone(summary["restored_runtime"])
        state = self.canonical()
        self.assertEqual(state["phase"], "idle")
        self.assertIsNone(state["active"])
        self.assertEqual(self.mirror_text(), None)
        adapter = self.factory.adapter("nethack", 1)
        self.assertEqual(adapter.runtime.events[-2:], ["agent_stop", "cleanup"])

    def test_stop_when_idle_is_noop(self):
        result = self.coordinator.stop()
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.detail, "実行中のゲームはありません")
        self.assertEqual(self.canonical()["phase"], "idle")
        self.assertEqual(self.store.receipts.receipts(), [])


class TestRotate(CoordinatorTestBase):
    def test_rotate_wraps_through_rotation_list(self):
        self.coordinator.start("nethack")
        first = self.coordinator.rotate(["nethack", "robots"])
        self.assertEqual(first.status, "succeeded")
        self.assertEqual(first.to_game, "robots")
        second = self.coordinator.rotate(["nethack", "robots"])
        self.assertEqual(second.status, "succeeded")
        self.assertEqual(second.to_game, "nethack")

    def test_rotate_without_active_starts_first(self):
        result = self.coordinator.rotate(["robots", "nethack"])
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(self.canonical()["active"]["game"], "robots")

    def test_rotate_rejects_invalid_games(self):
        result = self.coordinator.rotate([])
        self.assertEqual(result.error_code, game_switch.ERROR_INVALID_ROTATION)
        result = self.coordinator.rotate(["Bad!Name"])
        self.assertEqual(result.error_code, game_switch.ERROR_INVALID_ROTATION)
        self.assertEqual(self.canonical()["phase"], "idle")


class TestRequestIdempotency(CoordinatorTestBase):
    def test_terminal_resend_returns_same_result_without_new_generation(self):
        request_id = str(uuid.uuid4())
        payload = {"timeout": 30}
        first = self.coordinator.switch("robots", request_id=request_id, payload=payload)
        self.assertEqual(first.status, "succeeded")
        next_generation = self.canonical()["next_generation"]
        second = self.coordinator.switch("robots", request_id=request_id, payload=payload)
        self.assertEqual(second.status, "succeeded")
        self.assertEqual(second.generation, first.generation)
        self.assertEqual(second.request_id, request_id)
        self.assertEqual(self.canonical()["next_generation"], next_generation)

    def test_resend_with_different_payload_is_conflict(self):
        request_id = str(uuid.uuid4())
        self.coordinator.switch("robots", request_id=request_id, payload={"a": 1})
        result = self.coordinator.switch("robots", request_id=request_id, payload={"a": 2})
        self.assertEqual(result.status, "request_conflict")
        self.assertEqual(result.error_code, game_switch.ERROR_REQUEST_CONFLICT)

    def test_other_request_is_queued_while_canonical_in_progress(self):
        first_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(1)
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=first_id)
        self.coordinator.crash_hook = None
        self.assertEqual(self.canonical()["phase"], "preparing")

        result = self.coordinator.switch("robots", request_id=str(uuid.uuid4()))
        self.assertEqual(result.status, "queued")
        self.assertEqual(result.error_code, game_switch.ERROR_QUEUED)
        self.assertEqual(self.store.receipts.load(result.request_id)["status"], "queued")

    def test_queued_request_to_current_game_is_terminalized(self):
        self.coordinator.start("nethack")
        request_id = str(uuid.uuid4())
        queued = self.store.enqueue_request(request_id, "switch", "nethack")

        result = self.coordinator.switch("nethack", request_id=request_id)

        self.assertEqual(queued.status, "queued")
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(self.store.receipts.load(request_id)["status"], "succeeded")
        self.assertEqual(self.store.receipts.queued(), [])

    def test_lock_contention_returns_busy_or_in_progress(self):
        held = game_switch.GameSwitchLock(self.state_dir).acquire(exclusive=True)
        try:
            result = self.coordinator.start("nethack")
            self.assertEqual(result.status, "busy")
            self.assertEqual(result.error_code, game_switch.ERROR_BUSY)
        finally:
            held.release()


class TestFailureRollback(CoordinatorTestBase):
    def test_preflight_failure_keeps_previous_alive_with_new_lease(self):
        self.behaviors["robots"]["preflight_error"] = AdapterError("preflight boom")
        self.coordinator.start("nethack")
        original_lease = self.canonical()["active"]["lease_id"]
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 1)
        self.assertEqual(state["candidate"], None)
        receipt = self.store.receipts.load(result.request_id)
        self.assertEqual(receipt["status"], "rolled_back")
        old = self.factory.adapter("nethack", 1)
        self.assertEqual(old.runtime.events.count("agent_start"), 2)
        # The canonical lease and the agent's bound lease must agree, and
        # both must differ from the pre-rollback lease.
        self.assertNotEqual(state["active"]["lease_id"], original_lease)
        self.assertEqual(state["active"]["lease_id"], old.spec.lease_id)
        self.assertEqual(old.runtime.agent_lease, state["active"]["lease_id"])
        self.assertEqual(self.mirror_text(), "nethack")

    def test_rollback_receipt_keeps_triggering_error(self):
        # 2026-09-08 の retro corner 失敗 ("unknown"): rollback receipt が
        # error_code/detail を捨てていたため原因がコーナーへ届かなかった。
        self.behaviors["robots"]["preflight_error"] = AdapterError("preflight boom")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "rolled_back")
        self.assertIsNotNone(result.error_code)
        self.assertIsNotNone(result.detail)
        receipt = self.store.receipts.load(result.request_id)
        self.assertEqual(receipt["status"], "rolled_back")
        self.assertIsNotNone(receipt["result"]["error_code"])
        self.assertIsNotNone(receipt["result"]["detail"])
        state = self.canonical()
        self.assertIsNotNone((state.get("last_error") or {}).get("error_code"))

    def test_materialize_failure_restarts_previous_with_new_generation(self):
        self.behaviors["robots"]["materialize_error"] = AdapterError("start boom")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 3)
        self.assertEqual(result.generation, 2)
        self.assertEqual(self.mirror_text(), "nethack")
        retired = self.factory.adapter("nethack", 1)
        self.assertTrue(retired.runtime.cleaned)
        self.assertIsNone(self.canonical()["candidate"])

    def test_readiness_timeout_restarts_previous(self):
        self.behaviors["robots"]["readiness_error"] = game_switch.ReadinessTimeoutError("slow")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 3)
        restored = self.factory.adapter("nethack", 3)
        # The canonical lease must be the one the restored agent was bound to.
        self.assertEqual(state["active"]["lease_id"], restored.spec.lease_id)
        self.assertEqual(restored.runtime.agent_lease, state["active"]["lease_id"])
        self.assertEqual(restored.runtime.events, ["materialize", "readiness", "agent_start"])

    def test_agent_start_failure_restarts_previous(self):
        self.behaviors["robots"]["agent_start_error"] = AdapterError("agent boom")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["active"]["game"], "nethack")

    def test_start_failure_without_previous_leaves_failed(self):
        self.behaviors["robots"]["materialize_error"] = AdapterError("start boom")
        result = self.coordinator.start("robots")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_START_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertEqual(self.mirror_text(), None)
        receipt = self.store.receipts.load(result.request_id)
        self.assertEqual(receipt["status"], "failed")

    def test_quiesce_failure_keeps_previous_with_new_lease(self):
        self.behaviors["nethack"]["immortal"] = True
        self.coordinator.start("nethack")
        old_lease = self.canonical()["active"]["lease_id"]
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 1)
        self.assertNotEqual(state["active"]["lease_id"], old_lease)
        old = self.factory.adapter("nethack", 1)
        self.assertEqual(old.runtime.events.count("agent_start"), 2)

    def test_candidate_stop_unconfirmed_is_pending(self):
        """A cleanup that returns without raising is not enough: if the
        candidate is still alive it must stay tracked (retiring)."""
        self.behaviors["robots"]["readiness_error"] = game_switch.ReadinessTimeoutError("slow")
        self.behaviors["robots"]["immortal"] = True
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.cleanup_pending)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertEqual(state["previous"]["game"], "nethack")
        self.assertIsNone(self.factory.adapter("nethack", 3))
        self.assertIsNone(state["candidate"])
        pending = [r["game"] for r in state["retiring"]]
        self.assertIn("robots", pending)
        candidate = self.factory.adapter("robots", 2)
        self.assertTrue(candidate.runtime.alive)

    def test_retiring_unconfirmed_cleanup_stays_tracked(self):
        state, _ = self.store.canonical.load()
        active = _runtime_dict(2, "robots")
        state.update(
            {
                "phase": "ready",
                "active": active,
                "retiring": [_runtime_dict(1, "nethack")],
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "succeeded",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                },
            }
        )
        self.store.canonical.save(state)
        active_adapter = self.factory(game_switch.RuntimeSpec.from_runtime(self.state_dir, active))
        active_adapter.runtime.materialized = True
        active_adapter.runtime.alive = True
        # cleanup returns successfully but the runtime never dies: make the
        # retiring runtime look alive to the factory first.
        retiring = self.factory(
            game_switch.RuntimeSpec.from_runtime(self.state_dir, state["retiring"][0])
        )
        retiring.runtime.materialized = True
        retiring.runtime.alive = True
        self.behaviors["nethack"]["immortal"] = True
        self.behaviors["nethack"]["agent_enabled"] = False

        result = self.coordinator.recover()
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(result.cleanup_pending)
        state = self.canonical()
        self.assertEqual(state["retiring"][0]["game"], "nethack")

    def test_rollback_republished_previous_requires_readiness(self):
        """A living previous runtime is not necessarily ready: the rollback
        must require readiness before re-publishing it as active, and a
        readiness failure must not leave a fresh-lease agent behind."""
        self.behaviors["robots"]["preflight_error"] = AdapterError("preflight boom")
        self.behaviors["nethack"]["readiness_error"] = FailOn(
            game_switch.ReadinessTimeoutError("not ready yet"), 2
        )
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_ROLLBACK_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertEqual(state["previous"]["game"], "nethack")
        self.assertIsNone(state["active"])
        old = self.factory.adapter("nethack", 1)
        self.assertEqual(old.runtime.events.count("readiness"), 1)
        # The failed readiness happened BEFORE the agent restart: no agent
        # was left running on a fresh lease.
        self.assertEqual(old.runtime.events.count("agent_start"), 1)
        self.assertEqual(old.runtime.events.count("agent_stop"), 1)

        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(old.runtime.events.count("readiness"), 2)
        self.assertEqual(old.runtime.events.count("agent_start"), 2)

    def test_rollback_agent_restart_failure_fails_closed(self):
        self.behaviors["robots"]["preflight_error"] = AdapterError("preflight boom")
        self.behaviors["nethack"]["agent_start_error"] = FailOn(AdapterError("agent boom"), 2)
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_ROLLBACK_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertEqual(state["previous"]["game"], "nethack")
        self.assertIsNone(state["active"])
        # recover() retries the restore; the agent restart now succeeds.
        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        old = self.factory.adapter("nethack", 1)
        self.assertEqual(old.runtime.events.count("agent_start"), 2)
        # recovery 経路でも起因エラーが receipt/last_error に残る (unknown 対策)。
        self.assertIsNotNone(recovered.error_code)
        self.assertIsNotNone(recovered.detail)
        self.assertIsNotNone((state.get("last_error") or {}).get("error_code"))

    def test_rollback_failure_leaves_failed_then_recover_restores(self):
        self.behaviors["nethack"]["materialize_error"] = FailOn(AdapterError("rollback boom"), 2)
        self.behaviors["robots"]["readiness_error"] = game_switch.ReadinessTimeoutError("slow")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_ROLLBACK_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertEqual(state["previous"]["generation"], 1)
        self.assertIsNone(state["candidate"])

        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 4)
        self.assertEqual(self.mirror_text(), "nethack")

    def test_rollback_failure_receipt_keeps_source_from_game(self):
        # Rollback clears ``active`` before the restore attempt, so a naive
        # ``state.active`` lookup writes ``from_game=None`` into the terminal
        # receipt.  Rotation evidence and owner recovery both reject that
        # identity-less receipt as unproven (#6112).
        self.behaviors["nethack"]["materialize_error"] = FailOn(AdapterError("rollback boom"), 2)
        self.behaviors["robots"]["readiness_error"] = game_switch.ReadinessTimeoutError("slow")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_ROLLBACK_FAILED)
        self.assertEqual(result.from_game, "nethack")

        receipt = self.store.receipts.load(result.request_id)
        self.assertEqual(receipt["result"]["from_game"], "nethack")
        self.assertEqual(receipt["result"]["to_game"], "robots")
        self.assertEqual(receipt["result"]["status"], "failed")

    def test_program_view_probe_failure_is_replaced_not_failed(self):
        # The synthetic PAPER dashboard has no game state: a stranded or
        # ownership-mismatched session must be torn down and restored as a
        # fresh generation, not fail closed the way a real game runtime does.
        state, _ = self.store.canonical.load()
        previous = _runtime_dict(1, "nethack")
        previous["adapter"] = "program"
        state.update(
            {
                "phase": "failed",
                "previous": previous,
                "candidate": None,
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "failed",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                    "error_code": "rollback_failed",
                },
                "last_error": {"error_code": "rollback_failed", "detail": "prev"},
            }
        )
        self.store.canonical.save(state)
        self.behaviors["nethack"]["name"] = "program"
        self.behaviors["nethack"]["agent_enabled"] = False
        self.behaviors["nethack"]["alive_error"] = AdapterError("probe boom")

        result = self.coordinator.recover()

        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")

    def test_recover_abandons_failed_program_view_transition(self):
        # When the program view cannot be restored, the bounded abandon path
        # clears the failed transition so the recorded game can start fresh.
        state, _ = self.store.canonical.load()
        previous = _runtime_dict(1, "nethack")
        previous["adapter"] = "program"
        state.update(
            {
                "phase": "failed",
                "previous": previous,
                "candidate": None,
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "failed",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                    "error_code": "rollback_failed",
                },
                "last_error": {"error_code": "rollback_failed", "detail": "prev"},
            }
        )
        self.store.canonical.save(state)
        self.behaviors["nethack"]["name"] = "program"

        result = self.coordinator.recover(abandon_program_view=True)

        self.assertEqual(result.status, "succeeded")
        state = self.canonical()
        self.assertEqual(state["phase"], "idle")
        self.assertIsNone(state["active"])
        self.assertIsNone(state["previous"])
        self.coordinator.start("robots")
        self.assertEqual(self.canonical()["active"]["game"], "robots")

    def test_failed_phase_blocks_new_requests_until_recover(self):
        self.behaviors["robots"]["materialize_error"] = AdapterError("start boom")
        self.coordinator.start("robots")
        blocked = self.coordinator.start("nethack")
        self.assertEqual(blocked.status, "failed")
        self.assertEqual(blocked.error_code, game_switch.ERROR_RECOVERY_REQUIRED)
        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "succeeded")
        self.assertEqual(self.canonical()["phase"], "idle")
        self.coordinator.start("nethack")
        self.assertEqual(self.canonical()["active"]["game"], "nethack")


class TestCleanupPending(CoordinatorTestBase):
    def test_retiring_cleanup_failure_is_recorded_as_pending(self):
        self.behaviors["nethack"]["cleanup_error"] = FailAfter(AdapterError("cleanup boom"))
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(result.cleanup_pending)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "robots")
        self.assertEqual(len(state["retiring"]), 1)
        self.assertEqual(state["retiring"][0]["game"], "nethack")

    def test_candidate_cleanup_failure_on_rollback_is_recorded(self):
        self.behaviors["robots"]["readiness_error"] = game_switch.ReadinessTimeoutError("slow")
        self.behaviors["robots"]["cleanup_error"] = AdapterError("candidate cleanup boom")
        self.coordinator.start("nethack")
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertEqual(state["previous"]["game"], "nethack")
        self.assertIsNone(self.factory.adapter("nethack", 3))
        self.assertTrue(result.cleanup_pending)
        self.assertIsNone(state["candidate"])
        pending = [r["game"] for r in state["retiring"]]
        self.assertIn("robots", pending)

    def test_rollback_propagates_existing_retiring_cleanup_pending(self):
        """Unconfirmed retiring runtimes block rollback, even if they predate
        the current request; recovery must finish their cleanup first."""
        self.behaviors["nethack"]["cleanup_error"] = FailAfter(AdapterError("cleanup boom"))
        self.behaviors["nethack"]["readiness_error"] = FailOn(
            game_switch.ReadinessTimeoutError("slow"), 2
        )
        self.coordinator.start("nethack")
        first = self.coordinator.switch("robots")
        self.assertEqual(first.status, "succeeded")
        self.assertTrue(first.cleanup_pending)
        state = self.canonical()
        self.assertEqual(len(state["retiring"]), 1)

        second = self.coordinator.switch("nethack")
        self.assertEqual(second.status, "failed")
        self.assertTrue(second.cleanup_pending)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertEqual(state["previous"]["game"], "robots")
        self.assertEqual(state["next_generation"], 4)
        self.assertIsNone(self.factory.adapter("robots", 4))

    def test_recover_cleans_pending_retiring(self):
        state, _ = self.store.canonical.load()
        active = _runtime_dict(2, "robots")
        state.update(
            {
                "phase": "ready",
                "active": active,
                "retiring": [_runtime_dict(1, "nethack")],
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "succeeded",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                },
            }
        )
        self.store.canonical.save(state)
        # The crafted active runtime must look alive to the adapter factory.
        adapter = self.factory(game_switch.RuntimeSpec.from_runtime(self.state_dir, active))
        adapter.runtime.materialized = True
        adapter.runtime.alive = True
        result = self.coordinator.recover()
        self.assertEqual(result.status, "succeeded")
        state = self.canonical()
        self.assertEqual(state["retiring"], [])
        self.assertEqual(self.mirror_text(), "robots")


class TestRuntimeTracking(CoordinatorTestBase):
    def test_agent_watchdog_restarts_dead_agent_without_replacing_runtime(self):
        self.coordinator.start("nethack")
        state_before = self.canonical()
        active = state_before["active"]
        adapter = self.factory.adapter("nethack", active["generation"])
        adapter.runtime.agent_started = False
        adapter.runtime.agent_stopped = False

        repaired = self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0)

        self.assertTrue(repaired)
        state_after = self.canonical()
        self.assertEqual(state_after["phase"], "ready")
        self.assertEqual(state_after["active"], active)
        self.assertEqual(adapter.runtime.events[-2:], ["agent_stop", "agent_start"])

    def test_agent_watchdog_does_not_touch_a_different_active_game(self):
        self.coordinator.start("nethack")
        adapter = self.factory.adapter("nethack", self.canonical()["active"]["generation"])
        events_before = list(adapter.runtime.events)

        result = self.coordinator.repair_active_agent(game="robots", timeout_s=1.0)

        self.assertIsNone(result)
        self.assertEqual(adapter.runtime.events, events_before)

    def _watchdog_events(self):
        return [
            event
            for event in game_switch.EventLog(self.state_dir).read_all()
            if event.get("event") == "agent_watchdog"
        ]

    def test_agent_watchdog_dedupes_identical_probe_outcomes(self):
        """The 30s probe must not append the same outcome every tick (#2937)."""
        self.coordinator.start("nethack")
        adapter = self.factory.adapter("nethack", self.canonical()["active"]["generation"])
        adapter.agent_alive = None

        for _ in range(3):
            self.assertIsNone(self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0))

        events = self._watchdog_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["result"], "unknown")
        self.assertEqual(events[0]["error_code"], "probe_failed")

    def test_agent_watchdog_logs_outcome_changes_and_window_repeats(self):
        self.coordinator.start("nethack")
        adapter = self.factory.adapter("nethack", self.canonical()["active"]["generation"])
        adapter.agent_alive = None
        self.assertIsNone(self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0))

        adapter.agent_alive = lambda deadline, cancel: True
        self.assertTrue(self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0))
        self.assertTrue(self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0))

        events = self._watchdog_events()
        self.assertEqual(
            [(e["result"], e["error_code"]) for e in events],
            [("unknown", "probe_failed"), ("alive", None)],
        )

        with patch.object(game_switch, "WATCHDOG_PROBE_REPEAT_S", 0.01):
            time.sleep(0.02)
            self.assertTrue(self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0))

        events = self._watchdog_events()
        self.assertEqual(len(events), 3)
        self.assertEqual(events[-1]["result"], "alive")
        self.assertIn("間引き", events[-1]["detail"])

    def test_agent_watchdog_suppression_state_is_bounded(self):
        self.coordinator.start("nethack")
        adapter = self.factory.adapter("nethack", self.canonical()["active"]["generation"])
        adapter.agent_alive = None
        self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0)
        self.coordinator.repair_active_agent(game="nethack", timeout_s=2.0)

        state_path = self.state_dir / game_switch.WATCHDOG_PROBE_STATE_FILE
        record = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(record["suppressed"], 1)

    def test_candidate_agent_is_never_orphaned_on_rollback(self):
        """Crash after the candidate agent started: the retry's rollback must
        stop the candidate agent as well as the game."""
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        # Switch: preparing#1, quiescing#2, starting#3, probing#4, commit#5.
        # Crash inside the commit write (before replace) leaves the candidate
        # materialized with its agent running in the probing phase.
        self.coordinator.crash_hook = self._crash_on_fsync(5)
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id)
        candidate = self.factory.adapter("robots", 2)
        self.assertEqual(self.canonical()["phase"], "probing")
        self.assertEqual(candidate.runtime.events, ["materialize", "readiness", "agent_start"])
        self.assertTrue(candidate.runtime.alive)

        self.coordinator.crash_hook = None
        retried = self.coordinator.switch("robots", request_id=request_id)
        self.assertEqual(retried.status, "rolled_back")
        self.assertEqual(self.canonical()["active"]["game"], "nethack")
        self.assertFalse(candidate.runtime.alive)
        self.assertEqual(candidate.runtime.events[-2:], ["agent_stop", "cleanup"])

    def test_dead_active_is_torn_down_before_forgetting(self):
        state, _ = self.store.canonical.load()
        active = _runtime_dict(2, "robots")
        state.update(
            {
                "phase": "ready",
                "active": active,
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "succeeded",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                },
            }
        )
        self.store.canonical.save(state)
        adapter = self.factory(game_switch.RuntimeSpec.from_runtime(self.state_dir, active))
        adapter.runtime.materialized = True
        adapter.runtime.alive = False  # game is dead, agent may linger

        result = self.coordinator.recover()
        self.assertEqual(result.status, "failed")
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertFalse(result.cleanup_pending)
        # The agent was torn down and the identity is gone from retiring
        # only after stop confirmation succeeded (cleanup of an already-dead
        # runtime is a no-op).
        self.assertEqual(adapter.runtime.events, ["agent_stop"])
        self.assertEqual(state["retiring"], [])

    def test_dead_active_with_surviving_agent_keeps_identity(self):
        state, _ = self.store.canonical.load()
        active = _runtime_dict(2, "robots")
        state.update(
            {
                "phase": "ready",
                "active": active,
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "succeeded",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                },
            }
        )
        self.store.canonical.save(state)
        adapter = self.factory(game_switch.RuntimeSpec.from_runtime(self.state_dir, active))
        adapter.runtime.materialized = True
        adapter.runtime.alive = False
        adapter.runtime.agent_started = True
        self.behaviors["robots"]["agent_stop_error"] = AdapterError("agent stop boom")

        result = self.coordinator.recover()
        self.assertEqual(result.status, "failed")
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertTrue(result.cleanup_pending)
        # The unconfirmed runtime identity stays tracked in retiring.
        pending = [r["game"] for r in state["retiring"]]
        self.assertIn("robots", pending)

    def test_alive_probe_exception_keeps_active_and_fails_closed(self):
        state, _ = self.store.canonical.load()
        active = _runtime_dict(2, "robots")
        state.update(
            {
                "phase": "ready",
                "active": active,
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "succeeded",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                },
            }
        )
        self.store.canonical.save(state)
        adapter = self.factory(game_switch.RuntimeSpec.from_runtime(self.state_dir, active))
        adapter.runtime.materialized = True
        adapter.runtime.alive = True
        self.behaviors["robots"]["alive_error"] = AdapterError("probe boom")

        result = self.coordinator.recover()
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_PROBE_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "robots")
        self.assertIsNotNone(state["active"])

    def test_recover_keeps_tracking_uncleanable_candidate(self):
        state, _ = self.store.canonical.load()
        state.update(
            {
                "phase": "failed",
                "previous": _runtime_dict(1, "nethack"),
                "candidate": _runtime_dict(2, "robots"),
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "failed",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                    "error_code": "start_failed",
                },
                "last_error": {"error_code": "start_failed", "detail": "boom"},
            }
        )
        self.store.canonical.save(state)
        self.behaviors["robots"]["cleanup_error"] = AdapterError("cleanup boom")

        result = self.coordinator.recover()
        self.assertEqual(result.status, "failed")
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertIsNone(state["active"])
        self.assertEqual(state["previous"]["game"], "nethack")
        self.assertIsNone(self.factory.adapter("nethack", 3))
        # The un-cleanable candidate must stay tracked while the
        # restore is refused until cleanup is verified.
        self.assertIsNone(state["candidate"])
        pending = [r["game"] for r in state["retiring"]]
        self.assertIn("robots", pending)
        self.assertEqual(state["retiring"][0]["generation"], 2)

    def test_adapter_name_mismatch_fails_closed(self):
        state, _ = self.store.canonical.load()
        active = _runtime_dict(2, "robots")
        state.update(
            {
                "phase": "ready",
                "active": active,
                "next_generation": 3,
                "last_result": {
                    "request_id": str(uuid.uuid4()),
                    "operation": "switch",
                    "status": "succeeded",
                    "from_game": "nethack",
                    "to_game": "robots",
                    "generation": 2,
                },
            }
        )
        self.store.canonical.save(state)
        # canonical records adapter="cli" but the factory now resolves "browser":
        # the coordinator must refuse to touch that runtime (no mis-cleanup).
        self.behaviors["robots"]["name"] = "browser"
        adapter = self.factory(game_switch.RuntimeSpec.from_runtime(self.state_dir, active))
        adapter.runtime.materialized = True
        adapter.runtime.alive = True

        result = self.coordinator.recover()
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_PROBE_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "robots")
        self.assertFalse(adapter.runtime.cleaned)

    def test_stop_immortal_fails_closed_without_losing_runtime(self):
        self.behaviors["nethack"]["immortal"] = True
        self.coordinator.start("nethack")
        result = self.coordinator.stop()
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_QUIESCE_FAILED)
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(self.mirror_text(), "nethack")

    def test_stop_recovery_requires_stop_confirmation(self):
        request_id = str(uuid.uuid4())
        self.behaviors["nethack"]["immortal"] = True
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(1)
        with self.assertRaises(InjectedCrash):
            self.coordinator.stop(request_id=request_id)
        self.coordinator.crash_hook = None
        self.assertEqual(self.canonical()["phase"], "quiescing")

        retried = self.coordinator.stop(request_id=request_id)
        self.assertEqual(retried.status, "failed")
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertEqual(state["active"]["game"], "nethack")

        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "failed")
        state = self.canonical()
        self.assertEqual(state["phase"], "failed")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertIsNotNone(state["active"])


class TestRequestContract(CoordinatorTestBase):
    def test_restart_same_request_resend_returns_terminal(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        first = self.coordinator.restart(request_id=request_id)
        self.assertEqual(first.status, "succeeded")
        next_generation = self.canonical()["next_generation"]
        second = self.coordinator.restart(request_id=request_id)
        self.assertEqual(second.status, "succeeded")
        self.assertEqual(second.request_id, request_id)
        self.assertEqual(second.generation, first.generation)
        self.assertEqual(second.to_game, "nethack")
        self.assertEqual(self.canonical()["next_generation"], next_generation)
        self.assertEqual(len(self.store.receipts.receipts()), 2)

    def test_restart_crash_resend_converges_to_terminal(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(2)
        with self.assertRaises(InjectedCrash):
            self.coordinator.restart(request_id=request_id)
        self.coordinator.crash_hook = None

        retried = self.coordinator.restart(request_id=request_id)
        self.assertIn(retried.status, {"rolled_back", "succeeded"})
        self.assertEqual(self.canonical()["phase"], "ready")
        receipt = self.store.receipts.load(request_id)
        self.assertIn(receipt["status"], game_switch.TERMINAL_RECEIPT_STATUSES)

    def test_rotate_same_request_with_different_games_is_conflict(self):
        request_id = str(uuid.uuid4())
        first = self.coordinator.rotate(["nethack", "robots"], request_id=request_id)
        self.assertEqual(first.status, "succeeded")
        conflict = self.coordinator.rotate(["nethack", "hanjuku"], request_id=request_id)
        self.assertEqual(conflict.status, "request_conflict")
        self.assertEqual(conflict.error_code, game_switch.ERROR_REQUEST_CONFLICT)
        resend = self.coordinator.rotate(["nethack", "robots"], request_id=request_id)
        self.assertEqual(resend.status, "succeeded")
        self.assertEqual(resend.to_game, first.to_game)
        self.assertEqual(self.canonical()["next_generation"], resend.generation + 1)

    def test_restart_resend_while_lock_held_returns_terminal(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        first = self.coordinator.restart(request_id=request_id)
        self.assertEqual(first.status, "succeeded")
        held = game_switch.GameSwitchLock(self.state_dir).acquire(exclusive=True)
        try:
            retried = self.coordinator.restart(request_id=request_id)
        finally:
            held.release()
        self.assertEqual(retried.status, "succeeded")
        self.assertEqual(retried.generation, first.generation)
        self.assertEqual(retried.to_game, "nethack")

    def test_restart_while_lock_held_returns_busy_not_validation_error(self):
        self.coordinator.start("nethack")
        held = game_switch.GameSwitchLock(self.state_dir).acquire(exclusive=True)
        try:
            result = self.coordinator.restart()
        finally:
            held.release()
        self.assertEqual(result.status, "busy")
        self.assertEqual(result.error_code, game_switch.ERROR_BUSY)

    def test_same_request_different_operation_is_conflict(self):
        request_id = str(uuid.uuid4())
        first = self.coordinator.start("nethack", request_id=request_id)
        self.assertEqual(first.status, "succeeded")
        second = self.coordinator.switch("nethack", request_id=request_id)
        self.assertEqual(second.status, "request_conflict")
        self.assertEqual(second.error_code, game_switch.ERROR_REQUEST_CONFLICT)
        # The conflict must not mutate canonical or consume a generation.
        self.assertEqual(self.canonical()["phase"], "ready")
        self.assertEqual(self.canonical()["active"]["game"], "nethack")


class TestAdapterTimeouts(CoordinatorTestBase):
    def _hanging_coordinator(self, *, start_s=0.2):
        return game_switch.GameSwitchCoordinator(
            self.store,
            self.factory,
            quiesce_verify_timeout_s=0.3,
            poll_interval_s=0.01,
            default_timeout_s=60,
            step_timeouts=game_switch.StepTimeouts(
                preflight_s=2.0,
                stop_agent_s=2.0,
                start_s=start_s,
                agent_start_s=2.0,
                cleanup_s=2.0,
                probe_s=0.5,
            ),
        )

    def test_adapter_call_timeout_rolls_back_and_releases_lock(self):
        self.behaviors["nethack"]["hang_materialize"] = threading.Event()
        coordinator = self._hanging_coordinator()
        started = time.monotonic()
        result = coordinator.start("nethack")
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0, "adapter hang must not hold the lock")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_TIMEOUT)
        self.assertEqual(self.canonical()["phase"], "failed")

        # The exclusive lock was released: recovery and a fresh start work.
        self.behaviors["nethack"].pop("hang_materialize")
        recovered = coordinator.recover()
        self.assertEqual(recovered.status, "succeeded")
        self.coordinator.start("robots")
        self.assertEqual(self.canonical()["active"]["game"], "robots")

    def test_hung_readiness_obeys_request_deadline(self):
        self.behaviors["robots"]["hang_preflight"] = threading.Event()
        coordinator = self._hanging_coordinator()
        started = time.monotonic()
        result = coordinator.start("robots", timeout_s=0.2)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_TIMEOUT)

    def test_late_completion_after_timeout_is_prevented(self):
        hang = threading.Event()
        self.behaviors["nethack"]["hang_materialize"] = hang
        coordinator = self._hanging_coordinator()
        result = coordinator.start("nethack")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, game_switch.ERROR_TIMEOUT)
        # The timed-out worker was cancelled: releasing the hang event later
        # must not materialize a runtime that canonical no longer tracks.
        hang.set()
        time.sleep(0.2)
        adapter = self.factory.adapter("nethack", 1)
        self.assertFalse(adapter.runtime.materialized)
        self.assertFalse(adapter.runtime.alive)
        self.assertEqual(self.canonical()["candidate"], None)

    def test_rollback_gets_fresh_budget_after_request_timeout(self):
        hang = threading.Event()
        self.behaviors["robots"]["hang_materialize"] = hang
        # Issue #253: with the request deadline equal to the materialize cap
        # (both 0.2s), a loaded runner could spend the request during
        # quiesce/stop, so rollback found the previous runtime alive and
        # kept generation 1.  Uncap materialize so the request deadline is
        # the only binding timeout, and give quiesce/stop (milliseconds) a
        # wide margin before it expires inside the hanging materialize.
        coordinator = self._hanging_coordinator(start_s=30.0)
        self.coordinator.start("nethack")
        request_timeout_s = 1.5
        started = time.monotonic()
        result = coordinator.switch("robots", timeout_s=request_timeout_s)
        elapsed = time.monotonic() - started
        self.assertEqual(result.status, "rolled_back")
        # The request deadline really expired, and the previous game was
        # stopped before it: the precondition for a fresh-generation restore.
        self.assertGreaterEqual(elapsed, request_timeout_s)
        self.assertLess(elapsed, 10.0)
        self.assertIn("cleanup", self.factory.adapter("nethack", 1).runtime.events)
        # The rollback still restored the previous game on its own budget.
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 3)

    def test_rollback_restores_living_previous_without_new_generation(self):
        # Complement to the fresh-budget test: when the previous runtime is
        # still alive at rollback, restoring it keeps its generation.  Both
        # outcomes of the #253 race are valid rollbacks; pin each explicitly.
        hang = threading.Event()
        self.behaviors["robots"]["hang_materialize"] = hang
        self.behaviors["nethack"]["immortal"] = True
        coordinator = self._hanging_coordinator()
        self.coordinator.start("nethack")
        result = coordinator.switch("robots", timeout_s=30.0)
        self.assertEqual(result.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 1)


class TestMirror(CoordinatorTestBase):
    def test_mirror_failure_is_warning_not_rollback(self):
        def failing_mirror(_path, _game):
            raise OSError("mirror boom")

        self.coordinator.mirror_writer = failing_mirror
        result = self.coordinator.start("nethack")
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(any("mirror" in warning for warning in result.warnings))
        self.assertEqual(self.canonical()["phase"], "ready")

    def test_default_mirror_is_atomic_text(self):
        self.coordinator.start("nethack")
        self.assertEqual(self.mirror_text(), "nethack")
        self.coordinator.stop()
        self.assertEqual(self.mirror_text(), None)


class TestCrashBoundaries(CoordinatorTestBase):
    def _crash_on_replace(self, n):
        count = {"n": 0}

        def hook(stage, _path):
            if stage == "after_replace":
                count["n"] += 1
                if count["n"] == n:
                    raise InjectedCrash(f"replace#{n}")

        return hook

    def _crash_on_phase(self, phase):
        def hook(stage, path):
            if stage != "after_replace" or path != self.store.canonical.path:
                return
            state = json.loads(path.read_text(encoding="utf-8"))
            if state.get("phase") == phase:
                raise InjectedCrash(phase)

        return hook

    def _expire_capped_request(self, request_id):
        receipt = self.store.receipts.load(request_id)
        receipt["hard_deadline_at"] = "2000-01-01T00:00:00Z"
        self.store.receipts.save(receipt)
        state, _ = self.store.canonical.load()
        state["deadline_at"] = "2000-01-01T00:00:00Z"
        self.store.canonical.save(state)

    def test_expired_capped_accepted_replay_from_preparing_uses_recovery(self):
        self.coordinator.start("nethack")
        request_id = str(uuid.uuid4())
        self.store.enqueue_request(
            request_id,
            "switch",
            "robots",
            allow_boundary_timeout_extension=False,
            hard_deadline_at="2099-01-01T00:00:00Z",
        )
        self.coordinator.crash_hook = self._crash_on_phase("preparing")
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch(
                "robots",
                request_id=request_id,
                allow_boundary_timeout_extension=False,
            )
        self.assertEqual(self.canonical()["phase"], "preparing")
        self._expire_capped_request(request_id)

        self.coordinator.crash_hook = None
        retried = self.coordinator.switch(
            "robots",
            request_id=request_id,
            allow_boundary_timeout_extension=False,
        )

        self.assertEqual(retried.status, "rolled_back")
        self.assertEqual(retried.request_id, request_id)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertIsNone(state["candidate"])
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["request_id"], request_id)
        self.assertEqual(receipt["status"], "rolled_back")

    def test_expired_capped_accepted_replay_from_probing_cleans_candidate(self):
        self.coordinator.start("nethack")
        request_id = str(uuid.uuid4())
        self.store.enqueue_request(
            request_id,
            "switch",
            "robots",
            allow_boundary_timeout_extension=False,
            hard_deadline_at="2099-01-01T00:00:00Z",
        )
        self.coordinator.crash_hook = self._crash_on_phase("probing")
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch(
                "robots",
                request_id=request_id,
                allow_boundary_timeout_extension=False,
            )
        self.assertEqual(self.canonical()["phase"], "probing")
        candidate = self.factory.adapter("robots", 2)
        self.assertTrue(candidate.runtime.alive)
        self._expire_capped_request(request_id)

        self.coordinator.crash_hook = None
        retried = self.coordinator.switch(
            "robots",
            request_id=request_id,
            allow_boundary_timeout_extension=False,
        )

        self.assertEqual(retried.status, "rolled_back")
        self.assertEqual(retried.request_id, request_id)
        self.assertFalse(candidate.runtime.alive)
        self.assertIn("cleanup", candidate.runtime.events)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertIsNone(state["candidate"])
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["request_id"], request_id)
        self.assertEqual(receipt["status"], "rolled_back")

    def test_rollback_persists_new_lease_before_agent_restart(self):
        request_id = str(uuid.uuid4())
        self.behaviors["robots"]["preflight_error"] = AdapterError("preflight boom")
        self.coordinator.start("nethack")
        old_lease = self.canonical()["active"]["lease_id"]
        # rolling_back#1, active->previous move#2, persist new lease#3... verify: commit#5
        self.coordinator.crash_hook = self._crash_on_replace(4)
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id)
        self.coordinator.crash_hook = None
        state = self.canonical()
        self.assertEqual(state["phase"], "rolling_back")
        self.assertIsNone(state["active"])
        # The new lease is already persisted in previous: the new worker can
        # await a canonical identity and the old lease is fenced out.
        self.assertNotEqual(state["previous"]["lease_id"], old_lease)
        persisted_lease = state["previous"]["lease_id"]

        retried = self.coordinator.switch("robots", request_id=request_id)
        self.assertEqual(retried.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        # The retry re-leases again: the crashed attempt's persisted lease is
        # fenced out and each restore attempt mints its own lease.
        self.assertNotEqual(state["active"]["lease_id"], old_lease)
        self.assertNotEqual(state["active"]["lease_id"], persisted_lease)

    def test_crash_during_accept_retry_converges_via_recovery(self):
        request_id = str(uuid.uuid4())
        payload = {"p": 1}

        def crash_receipt(stage, _path):
            if stage == "receipt_after_replace":
                raise InjectedCrash(stage)

        self.coordinator.start("nethack")
        self.coordinator.crash_hook = crash_receipt
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id, payload=payload)
        self.coordinator.crash_hook = None
        retried = self.coordinator.switch("robots", request_id=request_id, payload=payload)
        self.assertEqual(retried.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 1)
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "rolled_back")

    def test_crash_mid_switch_retry_rolls_back(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(3)  # starting transition
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id)
        state = self.canonical()
        self.assertEqual(state["phase"], "starting")
        self.assertEqual(state["candidate"]["game"], "robots")

        self.coordinator.crash_hook = None
        retried = self.coordinator.switch("robots", request_id=request_id)
        self.assertEqual(retried.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 3)
        candidate = self.factory.adapter("robots", 2)
        self.assertFalse(candidate.runtime.alive)
        self.assertIsNone(state["candidate"])

    def test_crash_after_commit_retry_returns_terminal_result(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(5)  # commit transition
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id)
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "robots")
        self.assertEqual(state["operation"], None)

        self.coordinator.crash_hook = None
        retried = self.coordinator.switch("robots", request_id=request_id)
        self.assertEqual(retried.status, "succeeded")
        self.assertEqual(retried.to_game, "robots")
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(self.canonical()["phase"], "ready")

    def test_crash_during_stop_retry_completes_stop(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(1)  # quiescing transition
        with self.assertRaises(InjectedCrash):
            self.coordinator.stop(request_id=request_id)
        self.assertEqual(self.canonical()["phase"], "quiescing")

        self.coordinator.crash_hook = None
        retried = self.coordinator.stop(request_id=request_id)
        self.assertEqual(retried.status, "succeeded")
        state = self.canonical()
        self.assertEqual(state["phase"], "idle")
        self.assertIsNone(state["active"])
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "succeeded")

    def test_crash_before_receipt_finish_recover_reconciles(self):
        request_id = str(uuid.uuid4())
        self.coordinator.start("nethack")
        self.coordinator.crash_hook = self._crash_on_replace(5)
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id)
        self.assertEqual(self.store.receipts.load(request_id)["status"], "accepted")

        result = self.coordinator.recover()
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(self.store.receipts.load(request_id)["status"], "succeeded")
        self.assertEqual(self.canonical()["phase"], "ready")

    def test_crash_at_start_retry_fails_then_recover_resets(self):
        request_id = str(uuid.uuid4())
        self.coordinator.crash_hook = self._crash_on_replace(1)  # preparing transition
        with self.assertRaises(InjectedCrash):
            self.coordinator.start("robots", request_id=request_id)
        self.assertEqual(self.canonical()["phase"], "preparing")

        self.coordinator.crash_hook = None
        retried = self.coordinator.start("robots", request_id=request_id)
        self.assertEqual(retried.status, "failed")
        self.assertEqual(self.canonical()["phase"], "failed")

        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "succeeded")
        self.assertEqual(self.canonical()["phase"], "idle")
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "failed")


class TestStateConsistency(CoordinatorTestBase):
    def test_corrupt_canonical_fails_closed(self):
        self.store.initialize()
        state, _ = self.store.canonical.load()
        state["phase"] = "bogus"
        game_switch.atomic_write_json(self.state_dir / "game_switch.json", state)
        with self.assertRaises(game_switch.StateCorruptError):
            self.coordinator.start("nethack")

    def test_dangling_in_progress_canonical_queues_new_request(self):
        request_id = str(uuid.uuid4())
        self.store.initialize()
        self.store.canonical.transition(
            {"idle"}, "starting",
            updates={
                "operation": "switch",
                "request_id": request_id,
                "candidate": _runtime_dict(1, "robots"),
                "next_generation": 2,
            },
        )
        result = self.coordinator.start("nethack")
        self.assertEqual(result.status, "queued")
        self.assertEqual(result.error_code, game_switch.ERROR_QUEUED)
        self.assertEqual(self.store.receipts.load(result.request_id)["status"], "queued")

    def test_crash_mid_rollback_retry_converges(self):
        request_id = str(uuid.uuid4())
        self.behaviors["robots"]["readiness_error"] = game_switch.ReadinessTimeoutError("slow")
        self.coordinator.start("nethack")
        # Switch transitions: preparing#1, quiescing#2, starting#3, probing#4,
        # then rollback: rolling_back#5, candidate-clear#6, and the rollback
        # generation allocation is #7.
        self.coordinator.crash_hook = self._crash_on_replace(7)
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("robots", request_id=request_id)
        state = self.canonical()
        self.assertEqual(state["phase"], "rolling_back")
        self.assertEqual(state["candidate"]["game"], "nethack")
        self.assertEqual(state["candidate"]["generation"], 3)
        self.assertEqual(state["next_generation"], 4)
        self.assertEqual(state["previous"]["generation"], 1)

        self.coordinator.crash_hook = None
        retried = self.coordinator.switch("robots", request_id=request_id)
        self.assertEqual(retried.status, "rolled_back")
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "nethack")
        self.assertEqual(state["active"]["generation"], 4)
        receipt = self.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "rolled_back")


class TestGenerationContract(CoordinatorTestBase):
    def test_generations_are_never_reused(self):
        self.coordinator.start("nethack")
        self.coordinator.switch("robots")
        self.behaviors["nethack"]["materialize_error"] = AdapterError("boom")
        self.coordinator.switch("nethack")
        self.coordinator.recover()
        used = []
        state, _ = self.store.canonical.load()
        for key in ("active", "candidate", "previous"):
            if state.get(key):
                used.append(state[key]["generation"])
        used.extend(r["generation"] for r in state["retiring"])
        used.extend(int(r["generation"]) for r in self.store.receipts.receipts())
        self.assertEqual(len(used), len(set(used)), used)
        self.assertGreater(state["next_generation"], max(used))

    def test_request_failure_does_not_reuse_generation(self):
        first = self.coordinator.start("robots")
        self.assertEqual(first.generation, 1)
        self.coordinator.stop()
        second = self.coordinator.start("nethack")
        self.assertEqual(second.generation, 3)
        self.assertNotEqual(
            self.store.receipts.load(first.request_id)["runtime_id"],
            self.store.receipts.load(second.request_id)["runtime_id"],
        )


class TestPostCommitHook(CoordinatorTestBase):
    """The committed game is announced from the commit, on every switch path."""

    def _coordinator_with(self, hook):
        return game_switch.GameSwitchCoordinator(
            self.store,
            self.factory,
            quiesce_verify_timeout_s=0.3,
            poll_interval_s=0.01,
            default_timeout_s=60,
            step_timeouts=game_switch.StepTimeouts(
                preflight_s=2.0,
                stop_agent_s=2.0,
                start_s=2.0,
                agent_start_s=2.0,
                cleanup_s=2.0,
                probe_s=0.5,
            ),
            post_commit=hook,
        )

    def test_hook_receives_the_committed_game_on_start_and_switch(self):
        seen = []
        coordinator = self._coordinator_with(seen.append)
        self.assertEqual(coordinator.start("nethack").status, "succeeded")
        self.assertEqual(coordinator.switch("robots").status, "succeeded")
        self.assertEqual(seen, ["nethack", "robots"])

    def test_stop_does_not_announce_a_game(self):
        seen = []
        coordinator = self._coordinator_with(seen.append)
        self.assertEqual(coordinator.start("nethack").status, "succeeded")
        seen.clear()
        self.assertEqual(coordinator.stop().status, "succeeded")
        self.assertEqual(seen, [])

    def test_a_raising_hook_never_fails_the_committed_switch(self):
        def boom(_game: str) -> None:
            raise RuntimeError("twitch unreachable")

        coordinator = self._coordinator_with(boom)
        result = coordinator.start("nethack")
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(self.canonical()["active"]["game"], "nethack")


class TestNethackPostRestoreIntegration(CoordinatorTestBase):
    """Follow the real corner, coordinator receipts, and durable run record."""

    def test_suspended_run_records_bound_source_after_restoring_previous_game(self):
        root = Path(self.tempdir.name)
        save_dir = root / "playground" / "save"
        save_dir.mkdir(parents=True)
        (root / "config" / "games").mkdir(parents=True)
        (root / "config" / "docich.toml").write_text(
            '[paths]\nstate_dir = "run"\ngames_dir = "config/games"\n'
            '[nethack_corner]\nenabled = true\nrun_boundary = false\n'
            'duration_minutes = 1\n', encoding="utf-8",
        )
        (root / "config" / "games" / "nethack.toml").write_text(
            '[game]\nname = "nethack"\ntitle = "NetHack"\nadapter = "cli"\n'
            '[cli]\ncommand = "nethack"\n'
            '[agent]\nenabled = false\nbrain = "random"\n'
            f'[nethack]\npersistent_run = true\nsave_dir = "{save_dir}"\n',
            encoding="utf-8",
        )
        g = config.load_global(root)
        self.assertEqual(Path(g.state_dir), self.state_dir)
        self.assertEqual(self.coordinator.start("robots").status, "succeeded")
        started_at = datetime.now(timezone.utc)

        def current_game():
            active = self.canonical().get("active")
            return active.get("game") if isinstance(active, dict) else None

        def finish_sleep(_seconds):
            (save_dir / "1000docich").write_bytes(b"save")

        manager = NethackCornerManager(
            g, coordinator=self.coordinator, now=lambda: started_at,
            sleep=finish_sleep, active_game_reader=current_game,
            ensure_runtime=lambda: None, chat=lambda _text: None,
            voice=lambda _text: None, stream_game=lambda _game: None,
        )
        self.assertEqual(manager.start().status, "completed")
        run = NethackRunStore.from_global(g).current()
        self.assertEqual(run["status"], "suspended")
        session = run["sessions"][-1]
        source = session["post_restore_source"]
        self.assertEqual(source["eligibility"], "expedition_not_terminal")
        self.assertEqual(source["authorized_mode"], "off")
        self.assertEqual(source["restoration"]["source_runtime"], session["runtime"])
        self.assertEqual(source["restoration"]["restored_runtime"]["game"], "robots")
        self.assertEqual(manager.status()["source_evidence_status"], "recorded")
        self.assertEqual(current_game(), "robots")

        # A later persistence failure must not undo a completed coordinator
        # restoration or misattribute the previous session's source to it.
        with patch.object(manager._run_store, "record_finished",
                          side_effect=NethackRunError("history write failed")):
            self.assertEqual(manager.start().status, "completed")
        self.assertEqual(current_game(), "robots")
        self.assertIn("history write failed", manager.status()["run_history_error"])
        latest = NethackRunStore.from_global(g).current()["sessions"][-1]
        self.assertNotIn("post_restore_source", latest)

    def test_queued_start_recovers_rollback_and_fences_next_run_competition(self):
        root = Path(self.tempdir.name)
        save_dir = root / "playground" / "save"
        save_dir.mkdir(parents=True)
        (root / "config" / "games").mkdir(parents=True)
        (root / "config" / "docich.toml").write_text(
            '[paths]\nstate_dir = "run"\ngames_dir = "config/games"\n'
            '[nethack_corner]\nenabled = true\nrun_boundary = false\n'
            'duration_minutes = 1\n', encoding="utf-8",
        )
        (root / "config" / "games" / "nethack.toml").write_text(
            '[game]\nname = "nethack"\ntitle = "NetHack"\nadapter = "cli"\n'
            '[cli]\ncommand = "nethack"\n'
            '[agent]\nenabled = false\nbrain = "random"\n'
            f'[nethack]\npersistent_run = true\nsave_dir = "{save_dir}"\n',
            encoding="utf-8",
        )
        g = config.load_global(root)
        self.assertEqual(Path(g.state_dir), self.state_dir)
        self.assertEqual(self.coordinator.start("robots").status, "succeeded")

        # Leave a real coordinator switch durably after candidate materialize.
        # The first recovery rollback cannot rematerialize the previous
        # runtime; a second recovery must restore it before the queued
        # NetHack corner request can proceed.
        interrupted_request = str(uuid.uuid4())
        self.behaviors["robots"]["materialize_error"] = FailOn(
            AdapterError("rollback unavailable"), 1
        )
        self.coordinator.crash_hook = self._crash_on_replace(4)
        with self.assertRaises(InjectedCrash):
            self.coordinator.switch("hanjuku", request_id=interrupted_request)
        self.coordinator.crash_hook = None
        canonical = self.canonical()
        self.assertEqual(canonical["phase"], "probing")
        self.assertIsNone(canonical["active"])
        self.assertEqual(canonical["previous"]["game"], "robots")
        self.assertTrue(self.factory.adapter("hanjuku", 2).runtime.alive)

        def finish_sleep(_seconds):
            (save_dir / "1000docich").write_bytes(b"save")

        manager = NethackCornerManager(
            g, coordinator=self.coordinator, sleep=finish_sleep,
            ensure_runtime=lambda: None, chat=lambda _text: None,
            voice=lambda _text: None, stream_game=lambda _game: None,
        )
        self.assertEqual(manager.start().status, "queued")
        queued_state = manager.status()
        self.assertEqual(queued_state["status"], "starting")
        self.assertEqual(queued_state["previous_game"], "robots")
        queued_request = queued_state["switch_request_id"]
        queued_receipt = self.store.receipts.load(queued_request)
        self.assertEqual(queued_receipt["status"], "queued")
        self.assertEqual(queued_receipt["operation"], "switch")

        failed_recovery = self.coordinator.recover()
        self.assertEqual(failed_recovery.status, "failed")
        self.assertEqual(self.canonical()["phase"], "failed")
        recovered = self.coordinator.recover()
        self.assertEqual(recovered.status, "rolled_back")
        self.assertEqual(self.canonical()["active"]["game"], "robots")
        self.assertEqual(self.canonical()["phase"], "ready")

        original_record = manager._record_post_restore_source

        def compete_with_next_run(state, snapshot):
            # Model a separate next run winning the coordinator immediately
            # after restore commits but before the prior run binds its source.
            self.assertEqual(self.canonical()["phase"], "ready")
            self.assertEqual(self.canonical()["active"]["game"], "robots")
            self.assertEqual(self.coordinator.switch("hanjuku").status, "succeeded")
            return original_record(state, snapshot)

        with patch.object(manager, "_record_post_restore_source", side_effect=compete_with_next_run):
            self.assertEqual(manager.tick().status, "completed")

        self.assertEqual(self.canonical()["active"]["game"], "hanjuku")
        run = NethackRunStore.from_global(g).current()
        self.assertEqual(run["status"], "suspended")
        session = run["sessions"][-1]
        self.assertNotIn("post_restore_source", session)
        # On main the competing switch leaves the restored runtime in
        # ``retiring`` (asynchronous retirement), so the first fail-closed
        # check is cleanup; either way the prior run's source is not sealed.
        self.assertEqual(
            manager.status()["source_evidence_status"], "cleanup_unverified"
        )


class TestStaleActiveReclaim(CoordinatorTestBase):
    """Issue #3521: a canonical ``active`` whose runtime already exited must be
    reclaimed instead of re-failing the boundary/quiesce path on a stale entry."""

    def _kill_active(self, game="nethack", generation=1):
        adapter = self.factory.adapter(game, generation)
        adapter.runtime.alive = False
        return adapter

    def test_switch_skips_round_boundary_when_active_already_dead(self):
        from unittest.mock import Mock

        self.coordinator.start("nethack")
        adapter = self._kill_active()
        # The dead runtime must never see a boundary request; without the
        # reclaim this raise would surface as quiesce_failed and leave the
        # stale active behind.
        adapter.request_round_boundary = Mock(
            side_effect=AdapterError("Hanjuku exited before terminal evidence")
        )
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.to_game, "robots")
        adapter.request_round_boundary.assert_not_called()
        state = self.canonical()
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["active"]["game"], "robots")

    def test_stop_skips_boundary_when_active_already_dead(self):
        from unittest.mock import Mock

        self.coordinator.start("nethack")
        adapter = self._kill_active()
        adapter.requires_stop_boundary = True
        adapter.request_round_boundary = Mock(
            side_effect=AdapterError("Hanjuku exited before terminal evidence")
        )
        result = self.coordinator.stop()
        self.assertEqual(result.status, "succeeded")
        adapter.request_round_boundary.assert_not_called()
        self.assertIsNone(self.canonical()["active"])

    def test_alive_probe_error_keeps_normal_quiesce_path(self):
        from unittest.mock import Mock

        # An inconclusive probe (adapter error) is not proof of death: the
        # boundary path must still run so no live runtime is silently retired.
        self.coordinator.start("nethack")
        adapter = self.factory.adapter("nethack", 1)
        adapter.behavior["alive_error"] = AdapterError("probe inconclusive")
        adapter.request_round_boundary = Mock(
            side_effect=AdapterError("Hanjuku exited before terminal evidence")
        )
        # The exact failure code depends on whether the boundary cancel also
        # fails (quiesce_failed) or succeeds (recovery_required); what the
        # invariant requires is that the boundary path ran and the stale
        # active was not silently reclaimed.
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertIn(
            result.error_code,
            (game_switch.ERROR_QUIESCE_FAILED, game_switch.ERROR_RECOVERY_REQUIRED),
        )
        adapter.request_round_boundary.assert_called_once()
        self.assertEqual(self.canonical()["active"]["game"], "nethack")

    def test_alive_probe_stall_keeps_conservative_boundary_path(self):
        from unittest.mock import Mock

        # docich#3529: pin the conservative path for a probe that never
        # answers inside its budget.  A stalled alive() must not be read as
        # "confirmed dead" -- the boundary path still runs and the stale
        # active is not silently reclaimed.
        self.coordinator.start("nethack")
        adapter = self.factory.adapter("nethack", 1)
        adapter.behavior["hang_alive"] = threading.Event()
        adapter.request_round_boundary = Mock(
            side_effect=AdapterError("Hanjuku exited before terminal evidence")
        )
        result = self.coordinator.switch("robots")
        self.assertEqual(result.status, "failed")
        self.assertIn(
            result.error_code,
            (game_switch.ERROR_QUIESCE_FAILED, game_switch.ERROR_RECOVERY_REQUIRED),
        )
        adapter.request_round_boundary.assert_called_once()
        self.assertEqual(self.canonical()["active"]["game"], "nethack")


if __name__ == "__main__":
    unittest.main()
