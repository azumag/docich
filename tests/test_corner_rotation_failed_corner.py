"""One failed corner must not stop the other corners (#2187).

The scheduler releases a failed automatic reservation as soon as the *shared*
program slot provably holds nothing from that request, records a fixed anomaly
row and keeps rotating. Only an unprovable shared slot keeps the fail-closed
latch, and even then the timer retries the release every tick.
"""
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docich.config import load_global
from docich.corner_catalog import Corner
from docich.corner_ownership import PrestartCancelled
from docich.corner_rotation import (
    CornerRotationManager,
    FAILED_CORNER_LIMIT,
    RELEASED_REASON,
    RotationError,
)

CLEAN_CANONICAL = {
    "phase": "ready",
    "operation": None,
    "request_id": None,
    "deadline_at": None,
    "candidate": None,
    "previous": None,
    "retiring": [],
    "active": {"game": "sorengame", "runtime_id": "g1-abcdef", "generation": 1,
               "lease_id": "lease"},
}
TERMINAL_RECEIPT = {"status": "rolled_back", "result": {"status": "rolled_back"}}
IDLE_CANONICAL = {**CLEAN_CANONICAL, "phase": "idle", "active": None}


def owned_canonical(game):
    """A plane that still owns the corner's own game is never reusable."""
    return {**CLEAN_CANONICAL, "active": {**CLEAN_CANONICAL["active"], "game": game}}


class _Canonical:
    def __init__(self, data, missing=False):
        self.data, self.missing = data, missing

    def load(self):
        return (self.data, self.missing)


class _Receipts:
    def __init__(self, rows=None, queued=None, default=None):
        self.rows = dict(rows or {})
        self.queue = list(queued or [])
        self.default = default

    def load(self, request_id):
        return self.rows.get(request_id, self.default)

    def queued(self):
        return list(self.queue)


class Store:
    def __init__(self, canonical=None, *, missing=False, queued=None, default_receipt=None,
                 rows=None):
        self.canonical = _Canonical(CLEAN_CANONICAL if canonical is None else canonical, missing)
        self.receipts = _Receipts(rows=rows, queued=queued, default=default_receipt)

    def lock(self, exclusive=False):
        return nullcontext()


class Adapter:
    def __init__(self, g, corner, *, store=None, states=None, released=True, available=True,
                 state_path=None):
        self.corner = corner
        self.manager = SimpleNamespace(store=store) if store is not None else None
        self.states = list(states or [])
        self.released = released
        self.available = available
        self.state_path = state_path

    def eligible(self):
        return self.available

    def observations(self):
        return list(self.states)

    def resources_released(self):
        return self.released


class RestoreAdapter(Adapter):
    """Adapter that exposes the reviewed timer restore replay (#2187)."""

    def __init__(self, *args, restore_recovery=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._restore_recovery = restore_recovery

    def recover_failed_restore(self):
        if self._restore_recovery is None:
            return None
        return self._restore_recovery(self)


class Executor:
    def __init__(self, result="completed"):
        self.calls = []
        self.result = result

    def execute(self, adapter, request):
        self.calls.append(dict(request))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def build(tmp_path, *, storages, states=None, released=True, executor=None,
          restore_recovery=None, soren_root=None):
    """Build a two-corner queue rotation with per-corner fake stores."""

    path = tmp_path / "config.toml"
    path.write_text(
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n[paths]\nstate_dir="run"\n'
        + (f'[webui]\nsoren_root="{soren_root}"\n' if soren_root else '')
    )
    g = load_global(tmp_path, path)
    clock = [1000000.0]
    catalog = [Corner("a", "game", "gamea"), Corner("b", "game", "gameb")]
    restore_recovery = restore_recovery or {}
    adapters = {}
    for corner in catalog:
        common = dict(store=storages.get(corner.id),
                      states=(states or {}).get(corner.id, []),
                      released=released)
        if corner.id in restore_recovery:
            adapters[corner.id] = RestoreAdapter(
                g, corner, restore_recovery=restore_recovery[corner.id], **common)
        else:
            adapters[corner.id] = Adapter(g, corner, **common)
    executor = executor or Executor()
    manager = CornerRotationManager(
        g, clock=lambda: clock[0], seed="seed", catalog=catalog,
        adapter_factory=lambda g, corner: adapters[corner.id], executor=executor,
    )
    return manager, clock, executor, adapters


def ledger(manager):
    return json.loads(manager.path.read_text())


def last_failure(state):
    rows = state["failed_corners"]
    assert rows
    return rows[-1]


def test_prestart_cancellation_keeps_the_same_reservation_for_retry(tmp_path):
    """A recovery-cancelled pre-owner execution is retried, not failed away."""
    executor = Executor(result=PrestartCancelled())
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=executor,
    )

    first = manager.tick()

    assert first == {"status": "waiting", "reason": "execution-pending"}
    state = ledger(manager)
    pending = state["pending"]
    assert pending is not None
    assert pending["phase"] == "dispatched"
    assert state.get("failed_corners", []) == []

    executor.result = "completed"
    second = manager.tick()

    assert second["status"] == "ready"
    assert second["corner"] == pending["corner"]
    assert ledger(manager)["pending"] is None


def test_failed_corner_is_released_and_the_next_corner_runs(tmp_path):
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )

    outcome = manager.tick()

    # The failure settles the reservation without latching the rotation.
    assert outcome == {"status": "waiting", "corner": outcome["corner"],
                       "reason": RELEASED_REASON, "result": "unverified"}
    state = ledger(manager)
    failed = last_failure(state)
    assert failed["resolution"] == "released-unverified"
    assert failed["error_kind"] == "execution-unverified"
    assert failed["corner"] == outcome["corner"]
    assert state["status"] == "waiting"
    assert state["pending"] is None
    assert state["next_due_at"] == 1000000.0
    # The failed use still counts toward the rolling cooldown.
    assert any(row["corner"] == failed["corner"] and row["source"] == "failure"
               for row in state["history"])

    # The very next tick runs a different corner instead of stopping.
    executor.result = "completed"
    result = manager.tick()

    assert result["corner"] != failed["corner"]
    assert result["status"] == "ready"
    assert ledger(manager)["status"] == "ready"


def test_failed_corner_keeps_the_latch_while_the_slot_is_not_proven(tmp_path):
    manager, _clock, _executor, _adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )

    with pytest.raises(RotationError):
        manager.tick()

    state = ledger(manager)
    assert state["status"] == "recovery_required"
    assert state["pending"] is not None
    failed = last_failure(state)
    assert failed["resolution"] == "recovery-required"
    assert failed["corner"] == state["pending"]["corner"]


def test_failed_corner_stays_latched_for_an_unreadable_plane(tmp_path):
    manager, _clock, _executor, _adapters = build(
        tmp_path,
        storages={"a": Store(missing=True, default_receipt=TERMINAL_RECEIPT),
                  "b": Store(missing=True, default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )

    with pytest.raises(RotationError):
        manager.tick()

    assert ledger(manager)["status"] == "recovery_required"


def test_released_failure_does_not_block_the_other_corner(tmp_path):
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    released_corner = last_failure(ledger(manager))["corner"]
    request_id = last_failure(ledger(manager))["request_id"]
    assert ledger(manager)["released_requests"][released_corner]["request_id"] == request_id

    # The released corner keeps a stale BUSY record on disk …
    failed_adapter = manager.adapters[released_corner]
    failed_adapter.states = [{"status": "failed", "rotation_request_id": request_id}]
    settled = []
    failed_adapter.settle_released_failure = lambda owner: settled.append(owner) or True
    executor.result = "completed"

    # … and the other corner still runs.
    result = manager.tick()
    assert result["corner"] != released_corner
    assert settled == [request_id]

    # A later owner of that corner's game stops the skip (fail closed again).
    manager.adapters[released_corner].manager.store.canonical = _Canonical(
        owned_canonical(failed_adapter.corner.game)
    )
    waited = manager.tick()
    assert waited["status"] == "waiting"
    assert waited["reason"] == "other-corner-needs-finish-or-recovery"
    assert settled == [request_id]


def test_older_released_owner_is_settled_after_a_later_failed_request(tmp_path):
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner = old["corner"]
    old_request = old["request_id"]
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    settled = []
    adapter.settle_released_failure = lambda owner: settled.append(owner) or True

    # A later attempt can fail before the adapter writes its own new state.
    # The per-corner release pointer now names that new request, while the
    # adapter still owns the older failure recorded in the bounded audit.
    state["released_requests"][corner]["request_id"] = str(uuid.uuid4())
    manager.save(state)
    executor.result = "completed"
    result = manager.tick()

    assert result["corner"] != corner
    assert settled == [old_request]


def test_a_deferred_release_settlement_keeps_the_family_out_of_selection(tmp_path):
    """#2354 review: keep the shared state file out of selection while the
    released owner cannot be retired.

    Dispatching another corner on the same state file only fails again and
    pushes the original request's release evidence out of the bounded audit, so
    the retirement would become impossible once its cause is fixed.
    """

    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner = old["corner"]
    old_request = old["request_id"]
    other = "b" if corner == "a" else "a"
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    adapter.state_path = tmp_path / "shared_corner.json"
    manager.adapters[other].state_path = tmp_path / "other_corner.json"
    calls = []
    adapter.settle_released_failure = lambda owner: calls.append(owner) or None
    executor.result = "completed"

    result = manager.tick()

    assert calls == [old_request]
    # The unrelated corner still runs; only the shared game state file waits.
    assert result["corner"] == other
    assert result["status"] == "ready"
    state = ledger(manager)
    assert state["excluded"][corner] == "released-owner-unretired"
    # No new failed request was written, so the original release evidence stays.
    assert len(state["failed_corners"]) == 1


def test_the_family_returns_to_selection_once_the_owner_is_retired(tmp_path):
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner = old["corner"]
    old_request = old["request_id"]
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    adapter.state_path = tmp_path / "shared_corner.json"
    outcomes = [None, True]
    adapter.settle_released_failure = lambda owner: outcomes.pop(0)

    manager.tick()
    assert ledger(manager)["excluded"][corner] == "released-owner-unretired"

    manager.tick()

    assert ledger(manager)["excluded"].get(corner) != "released-owner-unretired"


def test_the_pinned_release_record_survives_the_bounded_audit(tmp_path):
    """#2354 review: a deferred request keeps its release proof through the pin.

    The per-corner pointer has moved to a newer request and the original
    request's audit row was evicted, so only ``released_settle_pending`` in the
    corner state still proves that this exact owner was released. The settle
    must still be reached instead of the whole rotation losing the evidence.
    """

    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner = old["corner"]
    old_request = old["request_id"]
    adapter = manager.adapters[corner]
    adapter.state_path = tmp_path / "shared_corner.json"
    state["released_requests"][corner]["request_id"] = str(uuid.uuid4())
    state["failed_corners"] = [
        row for row in state["failed_corners"]
        if not (row["corner"] == corner and row["request_id"] == old_request)
    ]
    manager.save(state)
    adapter.states = [{
        "status": "failed",
        "rotation_request_id": old_request,
        "released_settle_pending": {"request_id": old_request, "corner_id": corner},
    }]
    settled = []
    adapter.settle_released_failure = lambda owner: settled.append(owner) or True
    executor.result = "completed"

    result = manager.tick()

    assert settled == [old_request]
    assert result["status"] == "ready"


def test_a_newer_release_record_never_settles_the_older_failed_owner(tmp_path):
    """#2352 review: only the original request's own release record counts.

    The per-corner pointer names the NEW request, and the bounded audit row for
    the OLDER request is gone. Nothing then proves that the owner still in the
    corner state was released, so it must stay busy and keep blocking the
    rotation instead of being retired by the newer request's record.
    """

    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner = old["corner"]
    old_request = old["request_id"]
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    settled = []
    adapter.settle_released_failure = lambda owner: settled.append(owner) or True
    state["released_requests"][corner]["request_id"] = str(uuid.uuid4())
    state["failed_corners"] = [
        row for row in state["failed_corners"]
        if not (row["corner"] == corner and row["request_id"] == old_request)
    ]
    manager.save(state)
    executor.result = "completed"
    dispatched = list(executor.calls)

    result = manager.tick()

    assert settled == []
    assert result["status"] == "waiting"
    assert result["reason"] == "other-corner-needs-finish-or-recovery"
    # The unproven owner keeps blocking: no new corner is dispatched.
    assert executor.calls == dispatched
    assert ledger(manager)["pending"] is None


def test_released_failure_skip_survives_audit_list_rollover(tmp_path):
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    released_corner = last_failure(state)["corner"]
    request_id = state["released_requests"][released_corner]["request_id"]

    # The bounded audit list rolls over, but the per-corner row keeps the
    # released observation from stalling the rotation.
    rotated = state
    rotated["failed_corners"] = [
        {"corner": "x%d" % n, "request_id": str(n), "at": n,
         "resolution": "released-unverified", "error_kind": "execution-unverified"}
        for n in range(FAILED_CORNER_LIMIT + 4)
    ]
    manager.save(rotated)
    manager.adapters[released_corner].states = [
        {"status": "failed", "rotation_request_id": request_id}
    ]
    executor.result = "completed"

    result = manager.tick()

    assert result["corner"] != released_corner


def test_latch_auto_releases_when_the_slot_becomes_provable(tmp_path):
    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()
    latched = ledger(manager)
    assert latched["status"] == "recovery_required"
    blocked_corner = latched["pending"]["corner"]

    # The plane recovers (the rollback finishes) and the timer retries: no
    # operator is needed to clear the latch.
    adapters[blocked_corner].manager.store.canonical = _Canonical(CLEAN_CANONICAL)
    executor.result = "completed"

    result = manager.tick()

    assert result["corner"] != blocked_corner
    after = ledger(manager)
    assert after["status"] == "ready"
    assert last_failure(after)["resolution"] == "released-unverified"


def test_latched_failure_stays_recorded_without_duplicating(tmp_path):
    manager, _clock, _executor, _adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()
    assert len(ledger(manager)["failed_corners"]) == 1

    # Every later tick re-evaluates the latch and must not append a new row
    # per minute, but the failure must remain visible.
    for _ in range(3):
        outcome = manager.tick()
        assert outcome["status"] == "recovery_required"

    rows = ledger(manager)["failed_corners"]
    assert len(rows) == 1
    assert rows[0]["resolution"] == "recovery-required"


def test_latched_end_failure_is_replayed_by_the_timer(tmp_path):
    """A corner end that left its own game on screen is restored by the timer."""

    def replay(adapter):
        adapter.manager.store.canonical = _Canonical(CLEAN_CANONICAL)
        adapter.states = []
        return SimpleNamespace(status="succeeded")

    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
        restore_recovery={"a": replay, "b": replay},
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    blocked = pending["corner"]
    # The corner ran and ended; its own game still holds the plane.
    adapters[blocked].states = [{"status": "failed", "started_at": 1.0,
                                 "rotation_request_id": pending["request_id"]}]
    executor.result = "completed"

    result = manager.tick()

    assert result["corner"] != blocked
    after = ledger(manager)
    assert after["auto_restore"]["attempts"] == 1
    assert after["auto_restore"]["last_status"] == "succeeded"
    assert after["status"] == "ready"
    assert last_failure(after)["resolution"] == "released-unverified"


def test_auto_restore_respects_backoff_and_then_records_exhaustion(tmp_path):
    calls = []

    def replay(_adapter):
        calls.append(1)
        return SimpleNamespace(status="failed")

    manager, clock, _executor, adapters = build(
        tmp_path,
        # The request's receipt is not terminal yet, so the finished leftover
        # cannot be reclaimed: the replay retries with backoff and then gives up.
        storages={"a": Store(canonical=owned_canonical("gamea"),
                             default_receipt={"status": "queued"}),
                  "b": Store(canonical=owned_canonical("gameb"),
                             default_receipt={"status": "queued"})},
        executor=Executor(result="failed"),
        restore_recovery={"a": replay, "b": replay},
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    adapters[pending["corner"]].states = [
        {"status": "failed", "started_at": 1.0, "rotation_request_id": pending["request_id"]}
    ]

    # First attempt runs immediately.
    assert manager.tick()["status"] == "recovery_required"
    state = ledger(manager)
    assert state["auto_restore"]["attempts"] == 1
    assert state["auto_restore"]["next_attempt_at"] == clock[0] + 300

    # A tick inside the backoff window must not replay again.
    assert manager.tick()["status"] == "recovery_required"
    assert ledger(manager)["auto_restore"]["attempts"] == 1

    clock[0] += 301
    assert manager.tick()["status"] == "recovery_required"
    assert ledger(manager)["auto_restore"]["attempts"] == 2

    clock[0] += 901
    assert manager.tick()["status"] == "recovery_required"
    assert ledger(manager)["auto_restore"]["attempts"] == 3

    # The cap is reached: automation gives up exactly once and the latch stays.
    clock[0] += 2701
    assert manager.tick()["status"] == "recovery_required"
    after = ledger(manager)
    assert after["auto_restore"]["attempts"] == 3
    exhausted = [row for row in after["failed_corners"]
                 if row.get("reason_code") == "restore-recovery-exhausted"]
    assert len(exhausted) == 1
    assert exhausted[0]["resolution"] == "recovery-required"

    clock[0] += 2701
    assert manager.tick()["status"] == "recovery_required"
    assert len([row for row in ledger(manager)["failed_corners"]
                if row.get("reason_code") == "restore-recovery-exhausted"]) == 1
    assert len(calls) == 3


def test_auto_restore_is_skipped_without_the_adapter_entry(tmp_path):
    manager, _clock, _executor, _adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()

    assert manager.tick()["status"] == "recovery_required"

    assert "auto_restore" not in ledger(manager)


def test_parked_plane_never_burns_the_restore_replay_budget(tmp_path):
    """#2479 P2: a terminal-parked plane makes every replay a deterministic
    noop, so attempts are only spent once the replay can actually land.

    Production 2026-11-19: the refused restore never wrote a receipt, so
    ``recover_failed_restore`` answered ``restore-failure-unproven`` three
    times and the durable record misreported ``restore-recovery-exhausted``.
    """

    calls = []

    def replay(_adapter):
        calls.append(1)
        return SimpleNamespace(status="noop", detail="restore-failure-unproven")

    parked_a = {**owned_canonical("gamea"), "phase": "failed"}
    parked_b = {**owned_canonical("gameb"), "phase": "failed"}
    manager, clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=parked_a),
                  "b": Store(canonical=parked_b)},
        executor=Executor(result="failed"),
        restore_recovery={"a": replay, "b": replay},
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    blocked = pending["corner"]
    adapters[blocked].states = [{"status": "failed", "started_at": 1.0,
                                 "rotation_request_id": pending["request_id"]}]

    assert manager.tick()["status"] == "recovery_required"
    state = ledger(manager)
    # The replay is skipped entirely while the plane is parked: no attempt
    # is spent and no misleading record is left behind.
    assert calls == []
    assert "auto_restore" not in state

    # Once the plane settles again the same bounded replay resumes. The tick
    # still raises: after the latch releases the failed corner it dispatches
    # the next one, the fake executor fails it again, and the slot cannot be
    # proven reusable while the finished game is still the canonical active
    # (the same designed raise as the first tick) -- the replay running
    # before that raise is the resumed budget.
    game = "gamea" if blocked == "a" else "gameb"
    adapters[blocked].manager.store.canonical = _Canonical(owned_canonical(game))
    clock[0] += 301
    with pytest.raises(RotationError):
        manager.tick()
    assert calls == [1]
    record = ledger(manager).get("auto_restore")
    if record is not None:
        assert record["attempts"] == 1


def test_auto_restore_records_the_fixed_replay_detail(tmp_path):
    """#2479 P3: the replay's fixed detail code stays durable (#2479)."""

    def replay(_adapter):
        return SimpleNamespace(status="noop", detail="restore-failure-unproven")

    manager, _clock, _executor, adapters = build(
        tmp_path,
        # A non-terminal request receipt keeps the slot unreusable, so the
        # latch (and the durable record) survives across ticks.
        storages={"a": Store(canonical=owned_canonical("gamea"),
                             default_receipt={"status": "queued"}),
                  "b": Store(canonical=owned_canonical("gameb"),
                             default_receipt={"status": "queued"})},
        executor=Executor(result="failed"),
        restore_recovery={"a": replay, "b": replay},
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    adapters[pending["corner"]].states = [
        {"status": "failed", "started_at": 1.0,
         "rotation_request_id": pending["request_id"]}
    ]

    assert manager.tick()["status"] == "recovery_required"
    record = ledger(manager)["auto_restore"]
    assert record["last_status"] == "noop"
    assert record["last_detail"] == "restore-failure-unproven"


def test_auto_restore_hides_a_freetext_replay_detail(tmp_path):
    """Only the fixed detail vocabulary is recorded; free text is bounded."""

    def replay(_adapter):
        return SimpleNamespace(status="failed", detail="some free text detail")

    manager, _clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea"),
                             default_receipt={"status": "queued"}),
                  "b": Store(canonical=owned_canonical("gameb"),
                             default_receipt={"status": "queued"})},
        executor=Executor(result="failed"),
        restore_recovery={"a": replay, "b": replay},
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    adapters[pending["corner"]].states = [
        {"status": "failed", "started_at": 1.0,
         "rotation_request_id": pending["request_id"]}
    ]

    assert manager.tick()["status"] == "recovery_required"
    record = ledger(manager)["auto_restore"]
    assert record["last_detail"] == "unknown"
    assert "some free text" not in str(record)


def test_the_released_settle_outcome_is_recorded_per_corner(tmp_path):
    """#2479 P3: deferred vs unretirable is visible in the ledger itself."""

    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner, old_request = old["corner"], old["request_id"]
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    outcomes = [None, False, True]
    adapter.settle_released_failure = lambda owner: outcomes.pop(0)
    executor.result = "completed"

    manager.tick()
    row = ledger(manager)["released_settle_outcomes"][corner]
    assert row["outcome"] == "deferred"
    assert row["request_id"] == old_request

    manager.tick()
    assert ledger(manager)["released_settle_outcomes"][corner]["outcome"] == "unretirable"

    manager.tick()
    assert ledger(manager)["released_settle_outcomes"][corner]["outcome"] == "retired"


def test_finished_corner_leftover_is_reclaimed_and_the_next_corner_runs(tmp_path):
    """A finished corner's leftover game must not stop the rotation (#2187)."""

    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    blocked = pending["corner"]
    # The corner ran and ended, but its own game still holds the plane.
    adapters[blocked].states = [{"status": "failed", "started_at": 1.0,
                                 "rotation_request_id": pending["request_id"]}]
    executor.result = "completed"

    result = manager.tick()

    assert result["corner"] != blocked
    after = ledger(manager)
    assert after["status"] == "ready"
    released = last_failure(after)
    assert released["corner"] == blocked
    assert released["resolution"] == "released-unverified"
    assert released["reason_code"] == "base-game-unrestored"


def test_failed_corner_is_released_when_the_shared_slot_is_idle(tmp_path):
    """An empty idle slot proves the failed request left no runtime behind."""

    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    blocked = pending["corner"]
    abandoned = {
        "game": f"game{blocked}", "runtime_id": "g650-abcdef",
        "generation": 650, "lease_id": "lease-650",
    }
    proven_idle = {
        **IDLE_CANONICAL,
        "last_result": {
            "operation": "recover", "status": "succeeded",
            "abandonment_reason": "stalled",
            "abandonment_request_id": pending["request_id"],
            "abandoned_runtime": abandoned,
        },
    }
    adapters[blocked].manager.store.canonical = _Canonical(proven_idle)
    executor.result = "completed"

    result = manager.tick()

    assert result["corner"] != blocked
    after = ledger(manager)
    assert after["status"] == "ready"
    assert last_failure(after)["resolution"] == "released-unverified"


def test_unproven_idle_slot_still_keeps_the_latch(tmp_path):
    """Idle without this request's zero-process abandonment audit is ambiguous."""

    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()
    blocked = ledger(manager)["pending"]["corner"]
    adapters[blocked].manager.store.canonical = _Canonical(IDLE_CANONICAL)
    executor.result = "completed"

    assert manager.tick()["status"] == "recovery_required"
    assert ledger(manager)["status"] == "recovery_required"


def test_unstarted_owner_still_keeps_the_latch(tmp_path):
    """The same plane shape with a corner that never started must stay latched."""

    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(canonical=owned_canonical("gamea")),
                  "b": Store(canonical=owned_canonical("gameb"))},
        executor=Executor(result="failed"),
    )
    with pytest.raises(RotationError):
        manager.tick()
    pending = ledger(manager)["pending"]
    blocked = pending["corner"]
    adapters[blocked].states = [{"status": "failed",
                                 "rotation_request_id": pending["request_id"]}]
    executor.result = "completed"

    assert manager.tick()["status"] == "recovery_required"
    assert ledger(manager)["status"] == "recovery_required"
    assert last_failure(ledger(manager))["resolution"] == "recovery-required"


def test_ledger_error_kinds_still_latch(tmp_path):
    manager, _clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        states={"a": [{"status": "not-a-status"}]},
    )

    with pytest.raises(RotationError):
        manager.tick()

    state = ledger(manager)
    assert state["status"] == "recovery_required"
    assert state["error_kind"] == "adapter-state"


def test_released_failure_rows_stay_bounded(tmp_path):
    manager, _clock, _executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
    )
    state = {"failed_corners": [{"corner": "a", "request_id": str(n), "at": n,
                                 "resolution": "released-unverified",
                                 "reason_code": RELEASED_REASON,
                                 "error_kind": "execution-unverified"}
                                for n in range(FAILED_CORNER_LIMIT + 4)]}

    manager._record_failed_corner(state, {"corner": "b", "request_id": "x"},
                                  resolution="released-unverified",
                                  error_kind="execution-unverified", now=1.0)

    assert len(state["failed_corners"]) == FAILED_CORNER_LIMIT
    assert state["failed_corners"][-1]["corner"] == "b"


def test_released_failure_drops_the_stale_program_registry_row(tmp_path):
    # #2282: the shared program registry kept naming the released corner's own
    # state file, so ``_owner_free`` observed its untouched ``failed`` record as
    # BUSY forever and livelocked every later corner in the shared slot. The
    # release path must retire that row, because #2187 never rewrites the failed
    # corner's own state.
    registry_dir = tmp_path / "soren" / "tmp" / "state"
    registry_dir.mkdir(parents=True)
    registry = registry_dir / "docich_program_active.json"
    # The pending corner for this fixture is deterministic (fixed seed, catalog
    # and clock); the adapter's state file is the one the release must release.
    state_file = tmp_path / "run" / "a_corner.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({"owner_state": str(state_file)}))

    manager, _clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
        soren_root=tmp_path / "soren",
    )
    adapters["a"].state_path = state_file
    adapters["b"].state_path = tmp_path / "run" / "b_corner.json"

    outcome = manager.tick()

    assert outcome["reason"] == RELEASED_REASON
    assert outcome["corner"] == "a"
    assert not registry.exists()


def test_released_failure_keeps_another_corners_registry_row(tmp_path):
    # The release is scoped to the released corner's own state file: a row
    # naming a different corner stays, so a corner that legitimately holds the
    # program slot is never released out from under itself (#2282).
    registry_dir = tmp_path / "soren" / "tmp" / "state"
    registry_dir.mkdir(parents=True)
    registry = registry_dir / "docich_program_active.json"
    state_file = tmp_path / "run" / "a_corner.json"
    other_file = tmp_path / "run" / "b_corner.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({"owner_state": str(other_file)}))

    manager, _clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
        soren_root=tmp_path / "soren",
    )
    adapters["a"].state_path = state_file
    adapters["b"].state_path = other_file

    outcome = manager.tick()

    assert outcome["reason"] == RELEASED_REASON
    assert json.loads(registry.read_text())["owner_state"] == str(other_file)


def test_next_tick_clears_registry_from_an_already_released_failure(tmp_path):
    """A row left by an older release must not block a later program slot."""
    registry_dir = tmp_path / "soren" / "tmp" / "state"
    registry_dir.mkdir(parents=True)
    registry = registry_dir / "docich_program_active.json"
    manager, _clock, executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
        soren_root=tmp_path / "soren",
    )
    for corner_id, adapter in adapters.items():
        adapter.state_path = tmp_path / "run" / f"{corner_id}_corner.json"

    first = manager.tick()
    assert first["reason"] == RELEASED_REASON
    released_corner = first["corner"]
    request_id = ledger(manager)["released_requests"][released_corner]["request_id"]
    released_state = adapters[released_corner].state_path
    adapters[released_corner].states = [{
        "status": "failed", "rotation_request_id": request_id,
    }]
    settled = []
    adapters[released_corner].settle_released_failure = lambda owner: settled.append(owner) or True
    registry.write_text(json.dumps({"owner_state": str(released_state)}))

    executor.result = "completed"
    second = manager.tick()

    assert second["corner"] != released_corner
    assert second["status"] == "ready"
    assert not registry.exists()
    assert settled == [request_id]


def test_unowned_terminal_active_row_records_anomaly_once(tmp_path):
    """#3599: a latched terminal with a dead corner process is diagnosable.

    The corner manager rewrites its state file every observation tick; when
    the process dies after a Hanjuku terminal latched, the file goes stale
    while the durable row stays 'active'. The tick must surface that as one
    bounded anomaly instead of waiting forever.
    """
    manager, clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
    )
    state_file = tmp_path / "retro_corner.json"
    state_file.write_text("{}")
    stale = clock[0] - 3600
    import os
    os.utime(state_file, (stale, stale))
    adapters["a"].state_path = state_file
    manager.tick()      # first tick only creates the rotation ledger
    adapters["a"].states = [{
        "status": "active", "game": "hanjuku-hero",
        "rotation_request_id": "req-terminal",
        "end_reason": "input_stalled",
        "bot_runtime_id": "g3599-deadbeef",
    }]

    outcome = manager.tick()

    assert outcome["status"] == "waiting"
    failed = last_failure(ledger(manager))
    assert failed["resolution"] == "recovery-required"
    assert failed["reason_code"] == "terminal-owner-absent"
    assert failed["corner"] == "a"

    # The same owner is not recorded twice on later ticks.
    manager.tick()
    rows = [r for r in ledger(manager)["failed_corners"]
            if r["reason_code"] == "terminal-owner-absent"]
    assert len(rows) == 1


def test_fresh_state_file_never_flags_a_live_owner(tmp_path):
    manager, clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
    )
    state_file = tmp_path / "retro_corner.json"
    state_file.write_text("{}")
    adapters["a"].state_path = state_file     # just rewritten: owner alive
    manager.tick()      # first tick only creates the rotation ledger
    adapters["a"].states = [{
        "status": "active", "game": "hanjuku-hero",
        "rotation_request_id": "req-live",
        "end_reason": "input_stalled",
        "bot_runtime_id": "g3599-deadbeef",
    }]

    manager.tick()

    assert not [r for r in (ledger(manager).get("failed_corners") or [])
                if r.get("reason_code") == "terminal-owner-absent"]


def test_an_unretirable_released_owner_keeps_its_state_file_out_of_selection(tmp_path):
    """#3682: a released owner no hook can retire must not be re-dispatched.

    Before this change a ``False`` settle (no hook, or a hook that can never
    retire) still allowed the same state file back into selection, so every
    later dispatch failed again and evicted the release evidence (#3682).
    """
    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner, old_request = old["corner"], old["request_id"]
    other = "b" if corner == "a" else "a"
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    adapter.state_path = tmp_path / "shared_corner.json"
    manager.adapters[other].state_path = tmp_path / "other_corner.json"
    # No settle hook at all: the owner can never be retired by the adapter.
    executor.result = "completed"
    dispatched = list(executor.calls)

    result = manager.tick()

    # The unrelated corner still runs; the unretirable file stays excluded
    # so no new failure can evict the release evidence.
    assert result["corner"] == other
    assert result["status"] == "ready"
    state = ledger(manager)
    assert state["excluded"][corner] == "released-owner-unretired"
    assert executor.calls != dispatched
    assert len(state["failed_corners"]) == 1


def test_the_stale_owner_release_recreates_evidence_and_unblocks(tmp_path):
    """#3682: the fixed op re-writes the release record and retires the owner."""
    from docich.stale_failed_owner_release import fingerprint, release

    manager, _clock, executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    old = last_failure(state)
    corner, old_request = old["corner"], old["request_id"]
    adapter = manager.adapters[corner]
    adapter.states = [{"status": "failed", "rotation_request_id": old_request}]
    # Evict every durable release record exactly like production #3682.
    state["released_requests"][corner]["request_id"] = str(uuid.uuid4())
    state["failed_corners"] = [
        row for row in state["failed_corners"] if row.get("request_id") != old_request
    ]
    manager.save(state)
    settled = []
    adapter.settle_released_failure = lambda owner: settled.append(owner) or True
    expected = fingerprint(corner, old_request)

    check = release(manager.g, expected=expected, apply=False, manager=manager)
    assert check["status"] == "admin-eligible"

    outcome = release(manager.g, expected=expected, apply=True, manager=manager)
    assert outcome["status"] == "admin-released"
    state = ledger(manager)
    assert state["released_requests"][corner]["request_id"] == old_request
    assert last_failure(state)["reason_code"] == "stale-owner-admin-released"
    assert settled == [old_request]

    # The stale owner was retired, so the next tick rotates again.
    executor.result = "completed"
    adapter.states = []
    result = manager.tick()
    assert result["status"] == "ready"


def test_the_stale_owner_release_refuses_unproven_or_released_owners(tmp_path):
    from docich.stale_failed_owner_release import fingerprint, release
    from docich.hanjuku_manual_cancel import CancelRefused

    manager, _clock, _executor, _adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
        executor=Executor(result="failed"),
    )
    manager.tick()
    state = ledger(manager)
    corner = last_failure(state)["corner"]
    old_request = last_failure(state)["request_id"]
    manager.adapters[corner].states = [
        {"status": "failed", "rotation_request_id": old_request}]

    # The owner still HAS evidence (the normal path owns it): refuse.
    with pytest.raises(CancelRefused):
        release(manager.g, expected=fingerprint(corner, old_request), manager=manager)
    # A wrong fingerprint is never permission.
    with pytest.raises(CancelRefused):
        release(manager.g, expected="0" * 64, manager=manager)


def _stale_corner_file(tmp_path, clock, adapters, corner='a'):
    state_file = tmp_path / "retro_corner.json"
    state_file.write_text("{}")
    stale = clock[0] - 3600
    import os
    os.utime(state_file, (stale, stale))
    adapters[corner].state_path = state_file
    return state_file


def _terminal_runtime(tmp_path, runtime_id, *, record_runtime_id=None, terminal='input_stalled'):
    directory = tmp_path / "run" / "runtimes" / runtime_id
    directory.mkdir(parents=True)
    (directory / "hanjuku_run.json").write_text(json.dumps({
        "game": "hanjuku-hero", "runtime_id": record_runtime_id or runtime_id,
        "generation": 3599, "lease_id": "lease", "terminal_reason": terminal,
    }), encoding="utf-8")


def test_unowned_terminal_fallback_requires_the_same_runtime_id(tmp_path):
    manager, clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
    )
    _stale_corner_file(tmp_path, clock, adapters)
    _terminal_runtime(tmp_path, "g3599-deadbeef")
    manager.tick()
    adapters["a"].states = [{
        "status": "active", "game": "hanjuku-hero",
        "rotation_request_id": "req-terminal",
        "bot_runtime_id": "g3599-deadbeef",
    }]

    manager.tick()

    assert last_failure(ledger(manager))["reason_code"] == "terminal-owner-absent"


def test_unowned_terminal_fallback_rejects_a_mismatched_runtime_record(tmp_path):
    manager, clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
    )
    _stale_corner_file(tmp_path, clock, adapters)
    _terminal_runtime(tmp_path, "g3599-deadbeef", record_runtime_id="g3598-other")
    manager.tick()
    adapters["a"].states = [{
        "status": "active", "game": "hanjuku-hero",
        "rotation_request_id": "req-terminal",
        "bot_runtime_id": "g3599-deadbeef",
    }]

    manager.tick()

    assert not [r for r in (ledger(manager).get("failed_corners") or [])
                if r.get("reason_code") == "terminal-owner-absent"]


def test_unowned_terminal_check_exception_is_logged(tmp_path, monkeypatch, capsys):
    manager, _clock, _executor, adapters = build(
        tmp_path,
        storages={"a": Store(default_receipt=TERMINAL_RECEIPT),
                  "b": Store(default_receipt=TERMINAL_RECEIPT)},
    )
    manager.tick()
    adapters["a"].states = [{
        "status": "active", "game": "hanjuku-hero",
        "rotation_request_id": "req-terminal",
        "bot_runtime_id": "g3599-deadbeef",
    }]

    def boom(*args):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(manager, "_notice_unowned_terminal", boom)
    manager.tick()

    assert "terminal owner check failed: RuntimeError" in capsys.readouterr().err
