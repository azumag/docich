"""Round-boundary drain tests for the game-switch coordinator."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import game_switch  # noqa: E402
from docich.naming import runtime_names  # noqa: E402


class BoundaryRuntime:
    def __init__(self, spec):
        self.spec = spec
        self.alive = False
        self.events: list[str] = []


class BoundaryAdapter:
    name = "cli"
    agent_enabled = False

    def __init__(self, spec, *, required=True, method=True, boundary_timeout_s=None):
        self.spec = spec
        self.runtime = BoundaryRuntime(spec)
        self.requires_round_boundary = required
        self.round_boundary_timeout_s = boundary_timeout_s
        self.method_enabled = method
        self.boundary_request_ids: list[str] = []
        self.cancel_request_ids: list[str] = []
        self.boundary_entered = threading.Event()
        self.boundary_release = threading.Event()

    def preflight(self, deadline, cancel):
        return None

    def materialize_runtime(self, deadline, cancel):
        self.runtime.alive = True
        self.runtime.events.append("materialize")

    def readiness(self, deadline, cancel):
        self.runtime.events.append("readiness")

    def alive(self, deadline, cancel):
        return self.runtime.alive

    def cleanup_runtime(self, deadline, cancel):
        self.runtime.events.append("cleanup")
        self.runtime.alive = False

    def start_agent(self, deadline, cancel):
        return None

    def stop_agent(self, deadline, cancel):
        self.runtime.events.append("stop_agent")

    def request_round_boundary(self, request_id, deadline, cancel):
        if not self.method_enabled:
            raise AssertionError("unsupported adapter must not call this method")
        self.boundary_request_ids.append(request_id)
        self.boundary_entered.set()
        while not self.boundary_release.wait(0.01):
            if cancel.is_set() or time.monotonic() >= deadline:
                raise game_switch.ReadinessTimeoutError("boundary wait cancelled")
        self.runtime.events.append("boundary")

    def cancel_round_boundary(self, request_id, deadline, cancel):
        self.cancel_request_ids.append(request_id)
        self.runtime.events.append("cancel_boundary")
        self.boundary_release.set()
        return True


class BoundaryFactory:
    def __init__(self, *, required=True, method=True, boundary_timeout_s=None):
        self.required = required
        self.method = method
        self.boundary_timeout_s = boundary_timeout_s
        self.adapters: dict[tuple[str, int], BoundaryAdapter] = {}

    def __call__(self, spec):
        key = (spec.game, spec.generation)
        if key not in self.adapters:
            self.adapters[key] = BoundaryAdapter(
                spec,
                required=self.required,
                method=self.method,
                boundary_timeout_s=self.boundary_timeout_s,
            )
        return self.adapters[key]


def _coordinator(factory, state_dir, *, round_boundary_s=0.2):
    store = game_switch.GameSwitchStore(state_dir)
    coordinator = game_switch.GameSwitchCoordinator(
        store,
        factory,
        default_timeout_s=2.0,
        poll_interval_s=0.01,
        quiesce_verify_timeout_s=0.2,
        round_reacquire_timeout_s=0.5,
        step_timeouts=game_switch.StepTimeouts(
            preflight_s=0.5,
            round_boundary_s=round_boundary_s,
            stop_agent_s=0.5,
            start_s=0.5,
            agent_start_s=0.5,
            cleanup_s=0.5,
            probe_s=0.2,
        ),
    )
    return store, coordinator


def _wait_for_phase(store, phase):
    limit = time.monotonic() + 1.0
    while time.monotonic() < limit:
        state, _ = store.canonical.load()
        if state["phase"] == phase:
            return state
        time.sleep(0.01)
    raise AssertionError(f"phase {phase!r} was not reached")


def _assert_started(coordinator, game="nethack"):
    """Start a game; the fixture adapters finish every step instantly.

    A failed setup start is therefore scheduling pressure on a loaded
    runner, never the behavior under test.  Setup gets a generous
    request deadline (per-step budgets exercised by each test are
    unchanged).  Failures report error_code/detail/canonical phase so a
    recurrence is actionable instead of a bare status mismatch.
    """
    result = coordinator.start(game, timeout_s=30.0)
    if result.status != "succeeded":
        try:
            phase = coordinator.store.canonical.load()[0].get("phase")
        except Exception:
            phase = "<unreadable>"
        raise AssertionError(
            f"start({game!r}) failed: status={result.status} "
            f"error_code={result.error_code} detail={result.detail!r} "
            f"phase={phase!r}"
        )
    return result


def test_boundary_wait_releases_writer_and_orders_stop_after_ack():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        # This test holds the one-game boundary on purpose while it asserts the
        # lock/queue ordering. Keep the 0.2 s boundary step timeout out of that
        # race so a loaded CI runner cannot time out the step first (the same
        # reason the FIFO maintenance tests raise it).
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=5.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        request_id = str(uuid.uuid4())
        result_box = []

        worker = threading.Thread(
            target=lambda: result_box.append(
                # The boundary is held on purpose so the lock/queue ordering can
                # be asserted; keep the request-wide budget out of that race
                # (a loaded CI runner otherwise expires the 2 s default).
                coordinator.switch("robots", request_id=request_id, timeout_s=60.0)
            )
        )
        worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)

        # Input/observation's shared lock is obtainable while the writer is
        # waiting for the one-game boundary.
        with store.lock(exclusive=False, blocking=False):
            state, _ = store.canonical.load()
            assert state["active"]["game"] == "nethack"
            assert state["phase"] == "draining"

        same = coordinator.switch("robots", request_id=request_id)
        assert same.status == "in_progress"
        assert coordinator.restart(request_id=request_id).status == "request_conflict"
        other = coordinator.switch("hanjuku", request_id=str(uuid.uuid4()))
        assert other.status == "queued"
        assert store.receipts.load(other.request_id)["status"] == "queued"

        old.boundary_release.set()
        worker.join(2.0)
        assert not worker.is_alive()
        assert result_box[0].status == "succeeded"
        assert old.boundary_request_ids == [request_id]
        assert old.runtime.events.index("boundary") < old.runtime.events.index("stop_agent")
        assert old.runtime.events.index("stop_agent") < old.runtime.events.index("cleanup")

        queued_box = []
        queued_worker = threading.Thread(
            target=lambda: queued_box.append(
                # Same held-boundary pattern for the replay of the FIFO head.
                coordinator.switch("hanjuku", request_id=other.request_id, timeout_s=60.0)
            )
        )
        queued_worker.start()
        robots = factory.adapters[("robots", 2)]
        assert robots.boundary_entered.wait(1.0)
        robots.boundary_release.set()
        queued_worker.join(2.0)
        assert not queued_worker.is_alive()
        assert queued_box[0].status == "succeeded"


def test_boundary_timeout_override_extends_request_deadline():
    """A game-declared boundary_timeout_s outlasts the request deadline.

    Timeout contract: the request-wide deadline bounds every step by
    default, so a 2h boundary wait could never take effect.  With the
    override, only the boundary wait is extended (canonical deadline_at
    included); a boundary ack arriving after the request deadline still
    commits the switch.

    docich#4485: the previous 0.6s request / 3s override / ``sleep(0.8)``
    version measured the deadline from *before* the worker thread started
    and gave the post-ack steps only the sub-second budget left when the
    wait began.  On a loaded runner the thread-per-adapter-call fixture
    consumed that budget before ``readiness`` and the switch returned
    ``rolled_back`` (receipt error_code ``timeout`` / ``quiesce_failed``).
    The production deadline restore is intentional; this test just needs
    a request budget that survives scheduling jitter and an ack gate tied
    to the *actual* request deadline instead of a fixed wall-clock sleep.
    """
    import datetime as _dt

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        request_timeout_s = 2.0
        boundary_override_s = 5.0
        factory = BoundaryFactory(boundary_timeout_s=boundary_override_s)
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        request_id = str(uuid.uuid4())
        result_box = []
        switch_started: list[float] = []

        def run_switch() -> None:
            # ``_execute`` derives its monotonic deadline when the switch is
            # actually entered, so record that instant here.  The ack gate
            # below is then relative to the real request deadline, not to
            # worker-thread startup scheduling.
            switch_started.append(time.monotonic())
            result_box.append(
                coordinator.switch(
                    "robots", request_id=request_id, timeout_s=request_timeout_s
                )
            )

        worker = threading.Thread(target=run_switch)
        worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(2.0)
        assert switch_started, "switch worker did not enter"

        # The canonical deadline was extended beyond the request deadline:
        # the waiter would otherwise already have been cancelled.
        state, _ = store.canonical.load()
        extended = _dt.datetime.fromisoformat(
            state["deadline_at"].replace("Z", "+00:00")
        )
        request_deadline = _dt.datetime.fromtimestamp(
            switch_started[0] + request_timeout_s, tz=_dt.timezone.utc
        )
        assert extended > request_deadline + _dt.timedelta(seconds=0.5), (
            state["deadline_at"],
            request_deadline.isoformat(),
        )

        # Synchronization condition this contract needs: release the ack
        # only after the *actual* request deadline has elapsed.  Without
        # the override the boundary wait would already have timed out; with
        # it the late ack must still commit.  A deadline-derived wait (with
        # a small margin) replaces the old fixed sleep so a slow runner
        # cannot move the ack to the wrong side of the deadline.
        ack_wait_s = (
            switch_started[0] + request_timeout_s + 0.1 - time.monotonic()
        )
        assert ack_wait_s < boundary_override_s, (
            "scheduler stall pushed the ack past the override window",
            ack_wait_s,
        )
        time.sleep(max(ack_wait_s, 0.0))
        old.boundary_release.set()
        worker.join(5.0)
        assert not worker.is_alive()
        assert result_box[0].status == "succeeded", (
            result_box[0].error_code,
            result_box[0].detail,
            store.receipts.load(request_id),
        )
        assert time.monotonic() - switch_started[0] > request_timeout_s


def test_boundary_timeout_override_respects_explicit_hard_cap():
    """Retro startup can forbid a game override from extending its slot."""

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory(boundary_timeout_s=3.0)
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        request_id = str(uuid.uuid4())
        result_box = []

        started = time.monotonic()
        worker = threading.Thread(
            target=lambda: result_box.append(
                coordinator.switch(
                    "robots",
                    request_id=request_id,
                    timeout_s=0.4,
                    allow_boundary_timeout_extension=False,
                )
            )
        )
        worker.start()
        state = _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)

        import datetime as _dt

        canonical_deadline = _dt.datetime.fromisoformat(
            state["deadline_at"].replace("Z", "+00:00")
        )
        observed_at = _dt.datetime.now(_dt.timezone.utc)
        # The old game's 3s override must not replace the explicit 0.4s cap.
        assert canonical_deadline <= observed_at + _dt.timedelta(seconds=0.6)

        worker.join(2.0)
        assert not worker.is_alive()
        assert result_box[0].status == "failed"
        assert result_box[0].error_code == game_switch.ERROR_TIMEOUT
        assert time.monotonic() - started < 2.0
        receipt = store.receipts.load(request_id)
        assert receipt["status"] == "failed"
        final, _ = store.canonical.load()
        assert final["phase"] == "ready"
        assert final["active"]["game"] == "nethack"
        assert old.runtime.alive



class HangingReadinessAdapter(BoundaryAdapter):
    """Target runtime that never becomes ready (e.g. a hung emulator)."""

    def __init__(self, spec, **kwargs):
        super().__init__(spec, **kwargs)
        self.readiness_deadline_left = None

    def readiness(self, deadline, cancel):
        self.readiness_deadline_left = deadline - time.monotonic()
        while not cancel.wait(0.01):
            if time.monotonic() >= deadline:
                raise game_switch.ReadinessTimeoutError("runtime never became ready")
        raise game_switch.ReadinessTimeoutError("readiness cancelled")


class HangingTargetFactory(BoundaryFactory):
    def __init__(self, hang_game, **kwargs):
        super().__init__(**kwargs)
        self.hang_game = hang_game

    def __call__(self, spec):
        key = (spec.game, spec.generation)
        if key not in self.adapters and spec.game == self.hang_game:
            self.adapters[key] = HangingReadinessAdapter(
                spec, required=self.required, method=self.method,
                boundary_timeout_s=self.boundary_timeout_s,
            )
        return super().__call__(spec)


def test_boundary_override_does_not_extend_post_boundary_steps():
    """Only the boundary wait is extended; start/readiness keep the budget.

    Production 2026-09-23 (gen317): a 7200s boundary override leaked into
    readiness, so a target that never became ready held the exclusive
    writer in ``probing`` for 42 minutes instead of rolling back.
    """
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = HangingTargetFactory("robots", boundary_timeout_s=30.0)
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        old.boundary_release.set()          # the match ends immediately
        # Keep scheduler jitter before target construction outside the
        # assertion we care about. The restored post-boundary budget must
        # still be the ordinary request budget, never the 30s override.
        # Synchronously pre-construct the target adapter (same generation
        # allocation as the switch path) so factory-construction jitter can
        # no longer consume the request budget before the target even
        # exists: previously this surfaced as KeyError on ("robots", 2)
        # instead of the readiness assertion (#1118).
        request_timeout_s = 2.0
        pre_state, _ = store.canonical.load()
        target_generation = max(
            int(str(pre_state["next_generation"])),
            store.receipts.max_generation() + 1,
        )
        factory(replace(old.spec, game="robots", generation=target_generation))
        started = time.monotonic()
        result = coordinator.switch("robots", timeout_s=request_timeout_s)
        elapsed = time.monotonic() - started
        assert result.status in {"failed", "rolled_back"}
        assert elapsed < 5.0, elapsed
        target = factory.adapters[("robots", target_generation)]
        assert target.readiness_deadline_left is not None, (
            result.status,
            elapsed,
        )
        assert target.readiness_deadline_left <= request_timeout_s
        assert target.readiness_deadline_left < factory.boundary_timeout_s
        state, _ = store.canonical.load()
        assert state["phase"] == "ready"
        assert state["active"]["game"] == "nethack"


def test_boundary_override_post_boundary_deadline_is_durable():
    """Canonical deadline_at shrinks back once the boundary is reached, so a
    crash during start/probing is recoverable without waiting for the
    extended boundary window."""
    import datetime as _dt

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        request_timeout_s = 30.0
        factory = HangingTargetFactory("robots", boundary_timeout_s=120.0)
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        old.boundary_release.set()
        request_id = str(uuid.uuid4())
        seen = []

        def observe_readiness(deadline, cancel):
            # The coordinator durably saves probing before invoking readiness.
            # Read that file in the adapter call itself, so an observer thread
            # cannot miss the phase on a loaded runner (#2052).
            state, _ = store.canonical.load()
            seen.append((state, _dt.datetime.now(_dt.timezone.utc)))
            # Exercise the real failure/rollback path without waiting out the
            # generous request budget used to reach the observation point.
            raise game_switch.ReadinessTimeoutError("fixture target never became ready")

        with patch.object(HangingReadinessAdapter, "readiness", side_effect=observe_readiness):
            result = coordinator.switch(
                "robots", request_id=request_id, timeout_s=request_timeout_s,
            )
        final, _ = store.canonical.load()
        assert len(seen) == 1, (
            result.status, result.error_code, result.detail, final["phase"],
        )
        state, observed_at = seen[0]
        assert state["phase"] == "probing"
        assert state["request_id"] == request_id
        assert state["candidate"]["game"] == "robots"
        deadline_at = _dt.datetime.fromisoformat(state["deadline_at"].replace("Z", "+00:00"))
        assert deadline_at < observed_at + _dt.timedelta(seconds=request_timeout_s + 1.0)
        assert result.status == "rolled_back"
        assert result.error_code == game_switch.ERROR_READINESS_TIMEOUT
        assert store.receipts.load(request_id)["status"] == "rolled_back"
        assert final["phase"] == "ready"
        assert final["active"]["game"] == "nethack"
        restored = factory.adapters[("nethack", final["active"]["generation"])]
        assert restored.runtime.alive


def test_boundary_without_override_times_out_at_request_deadline():
    """Without the override the request deadline still caps the wait."""
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=5.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        started = time.monotonic()
        result = coordinator.switch("robots", timeout_s=0.6)
        elapsed = time.monotonic() - started
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_TIMEOUT
        # The 5s step timeout did not rule: the 0.6s request deadline did.
        assert elapsed < 3.0
        state, _ = store.canonical.load()
        assert state["phase"] == "ready"
        assert state["active"]["game"] == "nethack"
        assert old.runtime.alive


def test_new_request_recovers_expired_drain_and_consumes_queue_head():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        first_result = []
        first_id = str(uuid.uuid4())
        first_worker = threading.Thread(
            target=lambda: first_result.append(
                coordinator.switch("robots", request_id=first_id, timeout_s=60.0)
            )
        )
        first_worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)
        with store.lock(exclusive=True, blocking=False):
            state, _ = store.canonical.load()
            state["deadline_at"] = "2000-01-01T00:00:00Z"
            store.canonical.save(state)

        queued = coordinator.switch("hanjuku")
        assert queued.status == "succeeded"
        assert queued.to_game == "hanjuku"
        assert store.canonical.load()[0]["active"]["game"] == "hanjuku"

        first_worker.join(2.0)
        assert not first_worker.is_alive()
        assert first_result[0].status == "failed"
        assert store.canonical.load()[0]["active"]["game"] == "hanjuku"
        assert old.cancel_request_ids == [first_id]


def test_pre_fifo_accepted_request_is_migrated_before_expired_drain_recovery():
    """A request accepted by the pre-queue code must not strand the drain."""

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        first_result = []
        first_id = str(uuid.uuid4())
        first_worker = threading.Thread(
            target=lambda: first_result.append(
                coordinator.switch("robots", request_id=first_id, timeout_s=60.0)
            )
        )
        first_worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)

        legacy = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku")
        with store.lock(exclusive=True, blocking=False):
            receipt = store.receipts.load(legacy.request_id)
            assert receipt is not None
            receipt["status"] = "accepted"
            store.receipts.save(receipt)
            state, _ = store.canonical.load()
            state["deadline_at"] = "2000-01-01T00:00:00Z"
            store.canonical.save(state)

        try:
            resumed = coordinator.switch("hanjuku", request_id=legacy.request_id)
            assert resumed.status == "succeeded"
            assert resumed.to_game == "hanjuku"
            assert store.receipts.load(legacy.request_id)["status"] == "succeeded"
            assert store.canonical.load()[0]["active"]["game"] == "hanjuku"

            first_worker.join(2.0)
            assert not first_worker.is_alive()
            assert first_result[0].status == "failed"
            assert old.cancel_request_ids == [first_id]
        finally:
            # The TemporaryDirectory below is destroyed when this block
            # exits.  A background driver still running at that point
            # writes canonical state into a deleted directory
            # (FileNotFoundError) and leaks the worker (#1159): always
            # release and rejoin before teardown, even on assertion
            # failure, so teardown never races a live driver.
            old.boundary_release.set()
            first_worker.join(5.0)


def test_pre_fifo_migrated_switch_survives_transient_writer_contention():
    """Deterministic repro for #1159: writer contention at recovery entry.

    CI runs 36258612023 and 36351667697 showed the migrated switch in
    ``test_pre_fifo_accepted_request_is_migrated_before_expired_drain_recovery``
    spuriously returning ``in_progress`` (and leaking the stale driver):
    the stale boundary driver can hold the exclusive writer for a few
    milliseconds exactly when the recovery request enters, and a single
    non-blocking acquisition degrades to busy/in_progress instead of
    recovering the expired drain.

    This test forces that interleaving deterministically by holding the
    writer while the migrated switch enters.  The entry retry must ride
    it out and still recover to ``succeeded``; both drivers must be
    joined before the TemporaryDirectory is destroyed.
    """
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        first_result = []
        first_id = str(uuid.uuid4())
        first_worker = threading.Thread(
            target=lambda: first_result.append(
                coordinator.switch("robots", request_id=first_id, timeout_s=60.0)
            )
        )
        resumed_box: list = []
        resumed_worker: threading.Thread | None = None
        try:
            first_worker.start()
            _wait_for_phase(store, "draining")
            assert old.boundary_entered.wait(1.0)

            legacy = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku")
            with store.lock(exclusive=True, blocking=False):
                receipt = store.receipts.load(legacy.request_id)
                assert receipt is not None
                receipt["status"] = "accepted"
                store.receipts.save(receipt)
                state, _ = store.canonical.load()
                state["deadline_at"] = "2000-01-01T00:00:00Z"
                store.canonical.save(state)

            # Hold the writer across the migrated switch's entry: longer
            # than a single non-blocking acquisition, well within the
            # entry retry window.
            def _resumed() -> None:
                resumed_box.append(
                    coordinator.switch(
                        "hanjuku", request_id=legacy.request_id, timeout_s=60.0
                    )
                )

            with store.lock(exclusive=True, blocking=True):
                resumed_worker = threading.Thread(target=_resumed)
                resumed_worker.start()
                time.sleep(0.3)
            resumed_worker.join(30.0)
            assert not resumed_worker.is_alive()
            assert len(resumed_box) == 1
            assert resumed_box[0].status == "succeeded"
            assert resumed_box[0].to_game == "hanjuku"
            assert store.receipts.load(legacy.request_id)["status"] == "succeeded"
            assert store.canonical.load()[0]["active"]["game"] == "hanjuku"

            first_worker.join(5.0)
            assert not first_worker.is_alive()
            assert first_result[0].status == "failed"
            # Recovery and the stale driver's own step-timeout path can
            # cancel the same boundary concurrently; the adapter cancel
            # is idempotent, so require exact identity, not exact count.
            assert old.cancel_request_ids
            assert set(old.cancel_request_ids) == {first_id}
        finally:
            old.boundary_release.set()
            if resumed_worker is not None:
                resumed_worker.join(5.0)
            first_worker.join(5.0)


def test_queued_request_retries_expired_drain_recovery_after_a_refusal():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        # Expire the durable deadline explicitly below. Give the blocked
        # boundary call enough time that CI scheduling cannot time it out
        # before the refusal and retry paths have run.
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=5.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        first_result = []
        first_id = str(uuid.uuid4())
        first_worker = threading.Thread(
            target=lambda: first_result.append(
                coordinator.switch("robots", request_id=first_id, timeout_s=60.0)
            )
        )
        first_worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)
        with store.lock(exclusive=True, blocking=False):
            state, _ = store.canonical.load()
            state["deadline_at"] = "2000-01-01T00:00:00Z"
            store.canonical.save(state)

        original_cancel = old.cancel_round_boundary
        old.cancel_round_boundary = lambda *_args: False
        queued = coordinator.switch("hanjuku")
        assert queued.status == "queued"
        assert store.canonical.load()[0]["phase"] == "draining"

        old.cancel_round_boundary = original_cancel
        retried = coordinator.switch("hanjuku", request_id=queued.request_id)
        assert retried.status == "succeeded"
        first_worker.join(2.0)
        assert not first_worker.is_alive()
        assert first_result[0].status == "failed"


def test_boundary_timeout_retains_old_active_without_cleanup():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        # Keep the request deadline comfortably above scheduler jitter while
        # still well below the 5s boundary-step cap. The 0.2s request used by
        # #1017 remained flaky under CI even after the equal-deadline race was
        # removed; the adjacent request-deadline contract already uses 0.6s.
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=5.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        result = coordinator.switch("robots", timeout_s=0.6)
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_TIMEOUT
        state, _ = store.canonical.load()
        assert state["phase"] == "ready"
        assert state["active"]["game"] == "nethack"
        assert old.runtime.alive
        assert "stop_agent" not in old.runtime.events
        assert "cleanup" not in old.runtime.events
        assert "cancel_boundary" in old.runtime.events
        assert old.cancel_request_ids == [result.request_id]


@pytest.mark.parametrize("cancel_mode", ["false", "error", "missing"])
def test_boundary_failure_keeps_draining_until_cancel_ack(cancel_mode):
    class FailingCancelAdapter(BoundaryAdapter):
        def cancel_round_boundary(self, request_id, deadline, cancel):
            self.runtime.events.append("cancel_boundary")
            # Do not acknowledge the original boundary while testing a
            # cancel failure.  Releasing it here makes the fixture introduce
            # a second state transition whose completion can race the
            # coordinator's failure path.  The timeout worker has already
            # observed its cancellation event; the late-acknowledgement race
            # is covered separately by
            # test_expired_draining_recovery_cancels_stale_driver_without_stop.
            if cancel_mode == "false":
                return False
            if cancel_mode == "error":
                raise RuntimeError("cancel broker unavailable")
            return True

    if cancel_mode == "missing":
        FailingCancelAdapter.cancel_round_boundary = None

    class FailingCancelFactory(BoundaryFactory):
        def __call__(self, spec):
            key = (spec.game, spec.generation)
            if key not in self.adapters:
                self.adapters[key] = FailingCancelAdapter(
                    spec, required=True, method=True
                )
            return self.adapters[key]

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = FailingCancelFactory()
        # Trigger the boundary-step timeout well before the request-wide
        # deadline so this test always reaches the cancellation path it owns.
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=0.1)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        result = coordinator.switch("robots", timeout_s=1.0)
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_RECOVERY_REQUIRED
        state, _ = store.canonical.load()
        assert state["phase"] == "draining"
        assert state["active"]["game"] == "nethack"
        receipt = store.receipts.load(result.request_id)
        assert receipt is not None
        assert receipt["status"] == "accepted"
        assert "stop_agent" not in old.runtime.events
        assert "cleanup" not in old.runtime.events


def test_required_boundary_without_capability_fails_closed():
    class UnsupportedAdapter(BoundaryAdapter):
        request_round_boundary = None

    class UnsupportedFactory(BoundaryFactory):
        def __call__(self, spec):
            key = (spec.game, spec.generation)
            if key not in self.adapters:
                self.adapters[key] = UnsupportedAdapter(
                    spec, required=True, method=False
                )
            return self.adapters[key]

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = UnsupportedFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        result = coordinator.switch("robots")
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_ROUND_BOUNDARY_UNSUPPORTED
        state, _ = store.canonical.load()
        assert state["phase"] == "ready"
        assert state["active"]["game"] == "nethack"
        assert old.runtime.alive
        assert "stop_agent" not in old.runtime.events


@pytest.mark.parametrize("legacy_cancel", [False, True])
def test_expired_draining_recovery_cancels_stale_driver_without_stop(legacy_cancel):
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        # Keep the fake driver alive until this test explicitly expires its
        # durable deadline; its default 0.2s step budget races a loaded runner.
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=30.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        request_id = str(uuid.uuid4())
        if legacy_cancel:
            original_cancel = old.cancel_round_boundary
            old.cancel_round_boundary = lambda deadline, cancel: original_cancel(request_id, deadline, cancel)
        result_box = []
        worker = threading.Thread(
            target=lambda: result_box.append(
                coordinator.switch("robots", request_id=request_id, timeout_s=60.0)
            )
        )
        worker.start()
        try:
            _wait_for_phase(store, "draining")
            assert old.boundary_entered.wait(1.0)
            # Simulate a controller crash whose durable deadline has elapsed;
            # the adapter worker itself is still waiting and will acknowledge
            # late, after recovery has cancelled the request.
            with store.lock(exclusive=True, blocking=False):
                state, _ = store.canonical.load()
                state["deadline_at"] = "2000-01-01T00:00:00Z"
                store.canonical.save(state)

            recovered = coordinator.recover()
            assert recovered.status == "failed"
            assert recovered.error_code == game_switch.ERROR_TIMEOUT
            state, _ = store.canonical.load()
            assert state["phase"] == "ready"
            assert state["active"]["game"] == "nethack"
            assert old.runtime.alive

        finally:
            # A late acknowledgement is stale and must not stop the game.
            # Join before TemporaryDirectory removes the request receipts,
            # including when an assertion fails. Keep the original 2s bound.
            old.boundary_release.set()
            worker.join(2.0)
            assert not worker.is_alive(), "stale boundary driver did not finish during fixture cleanup"
        assert "stop_agent" not in old.runtime.events
        assert "cleanup" not in old.runtime.events
        assert result_box[0].status == "failed"
        assert old.cancel_request_ids == [request_id]


def test_stale_driver_timeout_after_recovery_returns_failed_result():
    """Deterministic repro for #523: stale driver enters the failure path late.

    Recovery terminally cancels an expired drain while the old switch driver
    is still parked in its boundary wait.  When that stale driver then
    observes its own boundary timeout, it must report a failed/stale
    ``SwitchResult`` instead of leaking ``RoundBoundaryStateChangedError``,
    and it must never stop the retained runtime.
    """
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        # Keep the boundary step timeout long so the gated adapter below,
        # not a racy step timer, decides when the stale driver times out.
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=5.0)
        assert coordinator.start("nethack").status == "succeeded"
        old = factory.adapters[("nethack", 1)]
        request_id = str(uuid.uuid4())
        recovered_evt = threading.Event()

        def gated_request(request_id, deadline, cancel):
            old.boundary_entered.set()
            assert recovered_evt.wait(5.0), "recovery did not complete first"
            raise game_switch.ReadinessTimeoutError(
                "late boundary timeout after recovery"
            )

        old.request_round_boundary = gated_request
        result_box = []
        errors = []

        def run_switch():
            try:
                result_box.append(
                    coordinator.switch("robots", request_id=request_id, timeout_s=60.0)
                )
            except BaseException as exc:  # noqa: BLE001 - must surface leaks
                errors.append(exc)

        worker = threading.Thread(target=run_switch)
        worker.start()
        assert old.boundary_entered.wait(2.0)
        _wait_for_phase(store, "draining")
        # Simulate a controller crash whose durable deadline has elapsed.
        with store.lock(exclusive=True, blocking=False):
            state, _ = store.canonical.load()
            state["deadline_at"] = "2000-01-01T00:00:00Z"
            store.canonical.save(state)

        recovered = coordinator.recover()
        assert recovered.status == "failed"
        assert recovered.error_code == game_switch.ERROR_TIMEOUT
        recovered_evt.set()

        worker.join(5.0)
        assert not worker.is_alive()
        assert errors == []
        assert len(result_box) == 1
        assert result_box[0].status == "failed"
        assert result_box[0].request_id == request_id
        assert "stop_agent" not in old.runtime.events
        assert "cleanup" not in old.runtime.events
        assert old.runtime.alive
        state, _ = store.canonical.load()
        assert state["phase"] == "ready"
        assert state["active"]["game"] == "nethack"
        receipt = store.receipts.load(request_id)
        assert receipt is not None
        assert receipt["status"] == "failed"


def test_fifo_maintenance_does_not_cancel_a_live_drain():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        result_box = []
        worker = threading.Thread(
            target=lambda: result_box.append(
                coordinator.switch("robots", timeout_s=60.0)
            )
        )
        worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)

        maintained = coordinator.maintain_fifo(timeout_s=0.2)
        assert maintained.status == "busy"
        assert maintained.error_code == game_switch.ERROR_BUSY
        assert old.cancel_request_ids == []
        assert store.canonical.load()[0]["phase"] == "draining"

        old.boundary_release.set()
        worker.join(2.0)
        assert not worker.is_alive()
        assert result_box[0].status == "succeeded"


def test_fifo_replay_keeps_head_queued_when_writer_wins_claim(monkeypatch, tmp_path):
    store, coordinator = _coordinator(BoundaryFactory(), tmp_path / "run")
    _assert_started(coordinator)
    head = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku")
    following = store.enqueue_request(str(uuid.uuid4()), "switch", "robots")
    original_switch = coordinator.switch

    def claim_with_busy_writer(target, **kwargs):
        # resume_queued has already released its snapshot transaction. A stale
        # driver may acquire the writer before the separate head claim.
        with store.lock(exclusive=True, blocking=False):
            return original_switch(target, **kwargs)

    monkeypatch.setattr(coordinator, "switch", claim_with_busy_writer)
    resumed = coordinator.resume_queued(timeout_s=1.0)
    assert resumed.status == "queued" and resumed.request_id == head.request_id
    assert [item["request_id"] for item in store.receipts.queued()] == [head.request_id, following.request_id]
    assert store.canonical.load()[0]["active"]["game"] == "nethack"


def test_resume_queued_requeues_orphaned_accepted_receipt():
    # Production wedge (#4168 diag): a request died after accept, leaving an
    # "accepted" receipt while canonical went back to stable with no owner.
    # That non-terminal receipt blocks every later claim through the
    # nonterminal-receipts gate and nobody ever requeues it, so the whole
    # FIFO deadlocks. resume_queued must migrate it into the queue first.
    with tempfile.TemporaryDirectory() as tmp:
        store, coordinator = _coordinator(
            BoundaryFactory(), Path(tmp) / "run"
        )
        _assert_started(coordinator)
        orphan_id = str(uuid.uuid4())
        orphan = store.accept_request(orphan_id, "switch", "robots")
        assert orphan.status == "accepted"
        # The driver died after accept; a later stable write left canonical
        # ownerless while the receipt stayed "accepted" forever.
        state, _ = store.canonical.load()
        cleared = dict(state)
        cleared["phase"] = "ready"
        cleared["request_id"] = None
        cleared["operation"] = None
        store.canonical.save(cleared)

        queued_id = str(uuid.uuid4())
        store.enqueue_request(queued_id, "switch", "hanjuku")
        # The orphan blocks the queued head too — the same gate applies.
        blocked = store.accept_request(queued_id, "switch", "hanjuku")
        assert blocked.status == "queued"

        resumed = coordinator.resume_queued(timeout_s=1.0)
        assert resumed.request_id == orphan_id
        assert resumed.status in {"succeeded", "failed"}
        # Once the orphan drains, the queued follower can be claimed again.
        remaining = [item["request_id"] for item in store.receipts.queued()]
        assert orphan_id not in remaining


def test_queued_hanjuku_replay_terminalizes_when_decision_lost(monkeypatch, tmp_path):
    # docich#4356 (g1211/g1215): a queued hanjuku-hero switch replays below
    # the corner's prepare_start(); once the durable boundary decision is
    # gone, claim() can only fail inside materialize_runtime and every
    # replay leaves a doomed candidate plus a retiring runtime.  The
    # coordinator must terminalize the replay before staging anything.
    store, coordinator = _coordinator(BoundaryFactory(), tmp_path / "run")
    _assert_started(coordinator)
    monkeypatch.setattr(
        "docich.hanjuku_resume.start_claimable",
        lambda adapter, request_id: False,
    )
    head = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku-hero")
    following = store.enqueue_request(str(uuid.uuid4()), "switch", "robots")
    resumed = coordinator.resume_queued(timeout_s=1.0)
    assert resumed.request_id == head.request_id
    assert resumed.status == "failed"
    assert resumed.error_code == game_switch.ERROR_TIMEOUT
    receipt = store.receipts.load(head.request_id)
    assert receipt["status"] == "failed"
    state, _ = store.canonical.load()
    assert state["phase"] == "ready"
    assert state["active"]["game"] == "nethack"
    assert state.get("candidate") is None
    assert state.get("retiring") in (None, [])
    # The doomed head must not wedge the FIFO: the follower stays claimable.
    assert [item["request_id"] for item in store.receipts.queued()] == [
        following.request_id
    ]


@pytest.mark.parametrize("probe_error", [
    PermissionError("boundary record unreadable"),
    ValueError("boundary record malformed"),
    OSError("boundary record inaccessible"),
])
def test_queued_hanjuku_replay_probe_error_fails_closed(
    monkeypatch, tmp_path, probe_error
):
    # docich#4361: a probe exception is not evidence that claim() can
    # succeed.  Do not stage a doomed candidate or retire the active game.
    factory = BoundaryFactory()
    store, coordinator = _coordinator(factory, tmp_path / "run")
    _assert_started(coordinator)

    def broken_probe(adapter, request_id):
        raise probe_error

    monkeypatch.setattr("docich.hanjuku_resume.start_claimable", broken_probe)
    head = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku-hero")
    following = store.enqueue_request(str(uuid.uuid4()), "switch", "robots")
    result = coordinator.resume_queued(timeout_s=1.0)

    assert result.request_id == head.request_id
    assert result.status == "failed"
    assert result.error_code == game_switch.ERROR_TIMEOUT
    receipt = store.receipts.load(head.request_id)
    assert receipt["status"] == "failed"
    state, _ = store.canonical.load()
    assert state["phase"] == "ready"
    assert state["active"]["game"] == "nethack"
    assert state.get("candidate") is None
    assert state.get("retiring") in (None, [])
    assert [item["request_id"] for item in store.receipts.queued()] == [
        following.request_id
    ]
    # No exception details (including paths) should reach durable receipts.
    assert str(probe_error) not in str(receipt)


def test_queued_hanjuku_replay_runs_when_decision_claimable(monkeypatch, tmp_path):
    # The gate must not block a replay whose decision is still claimable:
    # the switch runs to completion.  The drain waits on the old game's
    # round boundary, so drive resume_queued in a worker and release the
    # boundary like the fifo maintenance tests do (round_boundary_s=5.0
    # keeps the step timeout out of the race).
    factory = BoundaryFactory()
    store, coordinator = _coordinator(factory, tmp_path / "run", round_boundary_s=5.0)
    _assert_started(coordinator)
    monkeypatch.setattr(
        "docich.hanjuku_resume.start_claimable",
        lambda adapter, request_id: True,
    )
    head = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku-hero")
    old = factory.adapters[("nethack", 1)]
    resumed_box = []
    worker = threading.Thread(
        target=lambda: resumed_box.append(coordinator.resume_queued(timeout_s=30.0))
    )
    worker.start()
    assert old.boundary_entered.wait(5.0)
    old.boundary_release.set()
    worker.join(5.0)
    assert not worker.is_alive()
    resumed = resumed_box[0]
    assert resumed.request_id == head.request_id
    assert resumed.status == "succeeded"
    state, _ = store.canonical.load()
    assert state["active"]["game"] == "hanjuku-hero"


def test_resume_queued_terminalizes_expired_orphaned_accepted_receipt(tmp_path):
    # docich#4356 follow-up: a capped request died after claim and its
    # accepted receipt outlived its hard deadline.  The orphan sweep must
    # not replay a request whose absolute cap already passed; requeueing it
    # into the durable FIFO lets the exact-head deadline check terminalize
    # it before any adapter is constructed.
    factory = BoundaryFactory()
    store, coordinator = _coordinator(factory, tmp_path / "run")
    _assert_started(coordinator)
    orphan_id = str(uuid.uuid4())
    store.enqueue_request(
        orphan_id,
        "switch",
        "robots",
        allow_boundary_timeout_extension=False,
        hard_deadline_at="2999-01-01T00:00:00Z",
    )
    orphan = dict(store.receipts.load(orphan_id))
    orphan["status"] = "accepted"
    orphan["hard_deadline_at"] = "2000-01-01T00:00:00Z"
    store.receipts.save(orphan)
    following = store.enqueue_request(str(uuid.uuid4()), "switch", "robots")

    resumed = coordinator.resume_queued(timeout_s=1.0)
    assert resumed.request_id == orphan_id
    assert resumed.status == "failed"
    assert resumed.error_code == game_switch.ERROR_TIMEOUT
    receipt = store.receipts.load(orphan_id)
    assert receipt["status"] == "failed"
    state, _ = store.canonical.load()
    assert state["phase"] == "ready"
    assert state["active"]["game"] == "nethack"
    assert state.get("candidate") is None
    # The expired head never staged a candidate; the follower drains next.
    assert not any(
        adapter.spec.game == "robots"
        for adapter in factory.adapters.values()
    )
    assert [item["request_id"] for item in store.receipts.queued()] == [
        following.request_id
    ]


def test_fifo_maintenance_recovers_expired_drain_and_starts_only_queue_head(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        # This test expires deadline_at explicitly below. Keep the boundary
        # step timeout out of the race so CI load cannot trigger recovery first.
        store, coordinator = _coordinator(factory, state_dir, round_boundary_s=5.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        first_result = []
        first_id = str(uuid.uuid4())
        first_worker = threading.Thread(
            target=lambda: first_result.append(
                coordinator.switch("robots", request_id=first_id, timeout_s=60.0)
            )
        )
        first_worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)

        queued = coordinator.switch("hanjuku")
        assert queued.status == "queued"
        queued_second = coordinator.switch("robots")
        assert queued_second.status == "queued"
        with store.lock(exclusive=True, blocking=False):
            state, _ = store.canonical.load()
            state["deadline_at"] = "2000-01-01T00:00:00Z"
            store.canonical.save(state)

        maintenance_result = []
        resume_queued = coordinator.resume_queued

        def resume_after_stale_driver(*, timeout_s=None):
            # Cancellation wakes the old driver. Let its final writer hold
            # finish before claiming the FIFO head; otherwise a valid queued
            # result depends on thread scheduling, not this recovery contract.
            first_worker.join(3.0)
            assert not first_worker.is_alive()
            return resume_queued(timeout_s=timeout_s)

        monkeypatch.setattr(coordinator, "resume_queued", resume_after_stale_driver)
        maintenance_worker = threading.Thread(
            target=lambda: maintenance_result.append(
                coordinator.maintain_fifo(timeout_s=1.0)
            )
        )
        maintenance_worker.start()
        maintenance_worker.join(3.0)
        first_worker.join(3.0)
        assert not maintenance_worker.is_alive()
        assert not first_worker.is_alive()
        assert maintenance_result[0].status == "succeeded"
        assert first_result[0].status == "failed"
        assert old.cancel_request_ids == [first_id]
        state, _ = store.canonical.load()
        assert state["phase"] == "ready"
        assert state["active"]["game"] == "hanjuku"
        assert store.receipts.load(queued.request_id)["status"] == "succeeded"
        assert store.receipts.load(queued_second.request_id)["status"] == "queued"


def test_fifo_maintenance_preserves_queued_boundary_hard_cap():
    """The independent FIFO driver must replay a capped request exactly."""

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory(boundary_timeout_s=3.0)
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]

        owner_result = []
        owner_worker = threading.Thread(
            target=lambda: owner_result.append(
                coordinator.switch("robots", timeout_s=2.0)
            )
        )
        owner_worker.start()
        _wait_for_phase(store, "draining")
        assert old.boundary_entered.wait(1.0)

        capped_id = str(uuid.uuid4())
        capped = coordinator.switch(
            "hanjuku",
            request_id=capped_id,
            timeout_s=1.0,
            allow_boundary_timeout_extension=False,
        )
        following = coordinator.switch("nethack", request_id=str(uuid.uuid4()))
        assert capped.status == following.status == "queued"
        capped_receipt = store.receipts.load(capped_id)
        assert capped_receipt["allow_boundary_timeout_extension"] is False
        assert isinstance(capped_receipt["hard_deadline_at"], str)

        old.boundary_release.set()
        owner_worker.join(3.0)
        assert not owner_worker.is_alive()
        assert owner_result[0].status == "succeeded"
        assert store.canonical.load()[0]["active"]["game"] == "robots"

        started = time.monotonic()
        maintained = coordinator.maintain_fifo()
        elapsed = time.monotonic() - started
        assert maintained.request_id == capped_id
        assert maintained.status == "failed"
        assert maintained.error_code == game_switch.ERROR_TIMEOUT
        assert elapsed < 2.0
        assert store.receipts.load(capped_id)["status"] == "failed"
        assert [item["request_id"] for item in store.receipts.queued()] == [
            following.request_id
        ]

        # Timeout cancellation releases the robots boundary. The following
        # uncapped request can therefore advance on the next FIFO tick. If
        # the hard deadline elapsed before claim, release that test boundary
        # explicitly; no capped adapter call is expected in that case.
        factory.adapters[("robots", owner_result[0].generation)].boundary_release.set()
        resumed = coordinator.maintain_fifo(timeout_s=1.0)
        assert resumed.request_id == following.request_id
        assert resumed.status == "succeeded"
        assert store.receipts.load(following.request_id)["status"] == "succeeded"
        assert store.receipts.queued() == []
        assert store.canonical.load()[0]["active"]["game"] == "nethack"


def test_expired_capped_fifo_head_is_terminal_without_adapter_call():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        started = _assert_started(coordinator, "robots")

        expired_id = str(uuid.uuid4())
        store.enqueue_request(
            expired_id,
            "switch",
            "hanjuku",
            allow_boundary_timeout_extension=False,
            hard_deadline_at="2000-01-01T00:00:00Z",
        )
        following = store.enqueue_request(
            str(uuid.uuid4()), "switch", "nethack"
        )
        adapters_before = set(factory.adapters)

        result = coordinator.maintain_fifo()

        assert result.request_id == expired_id
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_TIMEOUT
        assert set(factory.adapters) == adapters_before
        assert store.receipts.load(expired_id)["status"] == "failed"
        assert [item["request_id"] for item in store.receipts.queued()] == [
            following.request_id
        ]

        factory.adapters[("robots", started.generation)].boundary_release.set()
        resumed = coordinator.maintain_fifo(timeout_s=1.0)
        assert resumed.request_id == following.request_id
        assert resumed.status == "succeeded"
        assert store.receipts.queued() == []


def test_capped_fifo_deadline_expiring_between_snapshot_and_claim_is_terminal():
    """The claim transaction must recheck the durable absolute deadline."""

    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        started = _assert_started(coordinator, "robots")

        import datetime as _dt

        request_id = str(uuid.uuid4())
        hard_deadline_at = (
            _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=0.1)
        ).isoformat().replace("+00:00", "Z")
        store.enqueue_request(
            request_id,
            "switch",
            "hanjuku",
            allow_boundary_timeout_extension=False,
            hard_deadline_at=hard_deadline_at,
        )
        following = store.enqueue_request(
            str(uuid.uuid4()), "switch", "nethack"
        )
        adapters_before = set(factory.adapters)
        original_remaining = game_switch._wall_deadline_remaining_s
        resume_checks = 0

        def cross_after_snapshot(value):
            nonlocal resume_checks
            callers = {
                frame.function for frame in __import__("inspect").stack()[1:8]
            }
            if "resume_queued" in callers:
                resume_checks += 1
                if resume_checks == 1:
                    # The protected snapshot still observes a live budget.
                    return 0.1
            return original_remaining(value)

        # The stored deadline is already expired by the time the unprotected
        # relative budget is recomputed.  The replay must still enter the
        # exact-head claim path rather than raising on a negative timeout.
        receipt = store.receipts.load(request_id)
        receipt["hard_deadline_at"] = "2000-01-01T00:00:00Z"
        store.receipts.save(receipt)
        with patch.object(
            game_switch,
            "_wall_deadline_remaining_s",
            side_effect=cross_after_snapshot,
        ):
            result = coordinator.maintain_fifo()

        assert result.request_id == request_id
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_TIMEOUT
        assert set(factory.adapters) == adapters_before
        assert store.receipts.load(request_id)["status"] == "failed"
        assert [item["request_id"] for item in store.receipts.queued()] == [
            following.request_id
        ]
        assert resume_checks >= 2


def test_direct_replay_cannot_replace_expired_capped_fifo_deadline():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator, "robots")

        request_id = str(uuid.uuid4())
        store.enqueue_request(
            request_id,
            "switch",
            "hanjuku",
            allow_boundary_timeout_extension=False,
            hard_deadline_at="2000-01-01T00:00:00Z",
        )
        adapters_before = set(factory.adapters)

        result = coordinator.switch(
            "hanjuku",
            request_id=request_id,
            timeout_s=10.0,
            allow_boundary_timeout_extension=False,
        )

        assert result.request_id == request_id
        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_TIMEOUT
        assert set(factory.adapters) == adapters_before
        receipt = store.receipts.load(request_id)
        assert receipt["status"] == "failed"
        assert receipt["hard_deadline_at"] == "2000-01-01T00:00:00Z"


def test_capped_fifo_claim_keeps_canonical_deadline_at_or_before_saved_cap():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        started = _assert_started(coordinator, "robots")

        import datetime as _dt

        request_id = str(uuid.uuid4())
        hard_deadline_at = (
            _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=3.0)
        ).isoformat().replace("+00:00", "Z")
        store.enqueue_request(
            request_id,
            "switch",
            "hanjuku",
            allow_boundary_timeout_extension=False,
            hard_deadline_at=hard_deadline_at,
        )
        result_box = []
        worker = threading.Thread(
            target=lambda: result_box.append(
                coordinator.switch(
                    "hanjuku",
                    request_id=request_id,
                    timeout_s=10.0,
                    allow_boundary_timeout_extension=False,
                )
            )
        )
        worker.start()
        old = factory.adapters[("robots", started.generation)]
        assert old.boundary_entered.wait(1.0)
        state, _migrated = store.canonical.load()
        saved_deadline = _dt.datetime.fromisoformat(
            hard_deadline_at.replace("Z", "+00:00")
        )
        canonical_deadline = _dt.datetime.fromisoformat(
            str(state["deadline_at"]).replace("Z", "+00:00")
        )
        assert canonical_deadline <= saved_deadline

        old.boundary_release.set()
        worker.join(4.0)
        assert not worker.is_alive()
        assert result_box[0].status == "succeeded"


def test_old_non_head_capped_replay_keeps_legacy_identity_and_fifo_order():
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        started = _assert_started(coordinator, "robots")

        first = store.enqueue_request(str(uuid.uuid4()), "switch", "nethack")
        second = store.enqueue_request(str(uuid.uuid4()), "switch", "hanjuku")
        for queued in (first, second):
            receipt = store.receipts.load(queued.request_id)
            receipt.pop("allow_boundary_timeout_extension", None)
            receipt.pop("hard_deadline_at", None)
            store.receipts.save(receipt)

        replay = coordinator.switch(
            "hanjuku",
            request_id=second.request_id,
            timeout_s=1.0,
            allow_boundary_timeout_extension=False,
        )
        assert replay.status == "queued"
        assert [item["request_id"] for item in store.receipts.queued()] == [
            first.request_id,
            second.request_id,
        ]

        factory.adapters[("robots", started.generation)].boundary_release.set()
        first_result = coordinator.maintain_fifo(timeout_s=1.0)
        assert first_result.request_id == first.request_id
        assert first_result.status == "succeeded"
        factory.adapters[("nethack", first_result.generation)].boundary_release.set()
        second_result = coordinator.maintain_fifo(timeout_s=1.0)
        assert second_result.request_id == second.request_id
        assert second_result.status == "succeeded"
        assert store.receipts.queued() == []


def test_boundary_wait_longer_than_reacquire_grace_succeeds():
    with tempfile.TemporaryDirectory() as tmp:
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, Path(tmp) / "run")
        coordinator.round_reacquire_timeout_s = 0.1
        coordinator.step_timeouts = replace(coordinator.step_timeouts, round_boundary_s=1.0)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        results = []
        worker = threading.Thread(target=lambda: results.append(coordinator.switch("robots")))
        worker.start()
        try:
            assert old.boundary_entered.wait(1.0)
            time.sleep(0.25)
            old.boundary_release.set()
            worker.join(2.0)
            assert not worker.is_alive()
            assert results[0].status == "succeeded"
        finally:
            old.boundary_release.set()
            worker.join(2.0)


def test_soren_recovery_progress_wait_does_not_block_existing_draining_driver(tmp_path):
    from docich.soren_round_recovery import OwnedRoundRecovery

    factory = BoundaryFactory()
    def adapter_factory(spec):
        adapter = factory(spec)
        if spec.game == "sorengame":
            adapter.name = "soren"
        return adapter
    store, coordinator = _coordinator(adapter_factory, tmp_path / "run", round_boundary_s=2.0)
    coordinator.round_reacquire_timeout_s = 0.1
    _assert_started(coordinator, "sorengame")
    assert store.canonical.load()[0]["active"]["adapter"] == "soren"
    old = factory.adapters[("sorengame", 1)]
    results, errors = [], []

    def switch():
        try:
            results.append(coordinator.switch("robots"))
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=switch)
    worker.start()
    calls = []

    class Effects:
        def locked_effect(self, name):
            calls.append(name)
            with pytest.raises(game_switch.GameSwitchBusyError):
                with store.lock(exclusive=True):
                    pass

        def preflight(self):
            self.locked_effect("preflight")
            return {}

        def archive(self, recovery): self.locked_effect("archive")
        def stop(self, recovery): self.locked_effect("stop")

        def verify_new(self, recovery):
            calls.append("verify_new")
            # While a recovery could poll for 120 seconds, the old driver must
            # finish within its much shorter reacquisition budget after ACK.
            old.boundary_release.set()
            worker.join(1.0)
            assert not worker.is_alive() and not errors
            assert results[0].status == "succeeded"

        def common_changed(self, recovery): return []

    try:
        assert old.boundary_entered.wait(1.0)
        assert OwnedRoundRecovery(store.state_dir, tmp_path / "soren", Effects()).run()["status"] == "incomplete"
        assert calls == ["preflight", "archive", "stop", "verify_new"]
        assert store.canonical.load()[0]["active"]["game"] == "robots"
    finally:
        old.boundary_release.set()
        worker.join(2.0)


def test_hung_boundary_cancel_is_short_and_keeps_input_unlocked():
    with tempfile.TemporaryDirectory() as tmp:
        factory = BoundaryFactory()
        # Keep the boundary-step deadline comfortably ahead of the request-wide
        # deadline so this test deterministically exercises hung cancellation.
        store, coordinator = _coordinator(
            factory, Path(tmp) / "run", round_boundary_s=0.1
        )
        coordinator.step_timeouts = replace(coordinator.step_timeouts, round_cancel_s=0.15)
        coordinator.cancel_grace_s = 0.05
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()

        def hung_cancel(request_id, deadline, cancel):
            try:
                entered.set()
                release.wait(3.0)
                return False
            finally:
                finished.set()

        old.cancel_round_boundary = hung_cancel
        results = []
        started = time.monotonic()
        worker = threading.Thread(
            target=lambda: results.append(
                coordinator.switch("robots", timeout_s=1.0)
            )
        )
        worker.start()
        try:
            # Sync-only margin: the cancel path reaches hung_cancel after
            # the 0.1s boundary-step timeout plus grace (~0.3s by design).
            # A loaded runner may schedule slower; promptness itself is
            # asserted below (< 1.2s end-to-end), so this wait only needs
            # to be generous, never tight.
            assert entered.wait(10.0)
            with store.lock(exclusive=False, blocking=False):
                state, _ = store.canonical.load()
                assert state["phase"] == "draining"
                assert state["active"]["game"] == "nethack"
            worker.join(1.0)
            assert not worker.is_alive()
            assert time.monotonic() - started < 1.2
            assert results[0].error_code == game_switch.ERROR_RECOVERY_REQUIRED
            assert store.canonical.load()[0]["phase"] == "draining"
            assert "stop_agent" not in old.runtime.events
        finally:
            release.set()
            old.boundary_release.set()
            if entered.is_set():
                assert finished.wait(2.0)
            worker.join(2.0)


def test_boundary_cancel_claim_invokes_the_adapter_once_for_concurrent_callers():
    """#2145: two paths can observe the same expired drain.

    The stale driver's failure path and a recovering switch both pass the
    draining identity check, so the adapter's ``cancel_round_boundary`` must be
    claimed by exactly one caller: a concurrent caller reuses that claim instead
    of cancelling the same boundary a second time.
    """
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = BoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        request_id = str(uuid.uuid4())
        state, _ = store.canonical.load()
        state.update(phase="draining", operation="switch", request_id=request_id,
                     deadline_at="2000-01-01T00:00:00Z")
        store.canonical.save(state)
        adapter = factory.adapters[("nethack", 1)]
        calls = []
        entered = threading.Event()
        release = threading.Event()

        def blocking_cancel(rid, deadline, cancel):
            calls.append(rid)
            entered.set()
            release.wait(3.0)
            return True

        adapter.cancel_round_boundary = blocking_cancel
        from types import SimpleNamespace as _SimpleNamespace
        tx = _SimpleNamespace(release_for_wait=lambda: None,
                              reacquire_for_wait=lambda **_: None)
        results = []

        def cancel():
            results.append(coordinator._cancel_round_boundary_locked(tx, adapter, request_id))

        first = threading.Thread(target=cancel)
        first.start()
        assert entered.wait(1.0)
        # The first caller is inside the adapter with the claim held; a second
        # caller for the same request must not reach the adapter.
        second = threading.Thread(target=cancel)
        second.start()
        time.sleep(0.05)
        release.set()
        first.join(3.0)
        second.join(3.0)
        assert not first.is_alive() and not second.is_alive()
        assert calls == [request_id]
        assert results == [(True, None), (True, None)]


class ExitedBoundaryAdapter(BoundaryAdapter):
    """Old runtime dies mid-drain before terminal evidence (docich#3521).

    The boundary request is recorded so the failure path cancels it exactly
    like a live drain, then the runtime is reported dead and the boundary
    wait raises the same AdapterError the RetroArch adapter raises for
    "exited before terminal evidence".
    """

    def request_round_boundary(self, request_id, deadline, cancel):
        self.boundary_request_ids.append(request_id)
        self.runtime.alive = False
        raise game_switch.AdapterError("exited before terminal evidence")


class ExitedBoundaryFactory(BoundaryFactory):
    def __call__(self, spec):
        key = (spec.game, spec.generation)
        if key not in self.adapters:
            self.adapters[key] = ExitedBoundaryAdapter(spec)
        return self.adapters[key]


def test_dead_active_is_retired_after_boundary_failure():
    """docich#3521: quiesce_failed on a dead runtime must not retain it as
    ``active`` -- the corpse is collected and the request still fails."""
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = ExitedBoundaryFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)
        old = factory.adapters[("nethack", 1)]

        result = coordinator.switch("robots", timeout_s=30.0)

        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_QUIESCE_FAILED
        assert result.cleanup_pending is False
        final, _ = store.canonical.load()
        assert final["phase"] == "idle"
        assert final["active"] is None
        assert final["retiring"] == []
        receipt = store.receipts.load(result.request_id)
        assert receipt["status"] == "failed"
        assert receipt["result"]["failure_phase"] == "round_boundary"
        assert receipt["result"]["active_retired"] is True
        assert receipt["result"]["retained_active"] is None
        # The dead runtime was actually collected, not just untracked.
        assert "stop_agent" in old.runtime.events
        assert "cleanup" in old.runtime.events


class UndeadCorpseAdapter(ExitedBoundaryAdapter):
    """Dead runtime whose agent refuses to die (teardown unconfirmed)."""

    def stop_agent(self, deadline, cancel):
        raise game_switch.AdapterError("agent window kill failed")


class UndeadCorpseFactory(BoundaryFactory):
    def __call__(self, spec):
        key = (spec.game, spec.generation)
        if key not in self.adapters:
            self.adapters[key] = UndeadCorpseAdapter(spec)
        return self.adapters[key]


def test_dead_active_stays_tracked_in_retiring_when_teardown_unconfirmed():
    """docich#3521: an unconfirmed teardown keeps the runtime in ``retiring``
    for recovery instead of re-publishing the corpse as active."""
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "run"
        factory = UndeadCorpseFactory()
        store, coordinator = _coordinator(factory, state_dir)
        _assert_started(coordinator)

        result = coordinator.switch("robots", timeout_s=30.0)

        assert result.status == "failed"
        assert result.error_code == game_switch.ERROR_QUIESCE_FAILED
        assert result.cleanup_pending is True
        final, _ = store.canonical.load()
        assert final["phase"] == "idle"
        assert final["active"] is None
        assert len(final["retiring"]) == 1
        assert final["retiring"][0]["runtime_id"] == "g1-00000000" or \
            final["retiring"][0]["cleanup_role"] == "failed_boundary_active"
        receipt = store.receipts.load(result.request_id)
        assert receipt["result"]["active_retired"] is True
        assert receipt["result"]["cleanup_pending"] is True
