"""#490: the released automatic NetHack slot can retire its own failed owner.

Production 2026-10-16 (slot 263): the sorengame->nethack start switch died
on the Soren round-boundary deadline, the common rotation released the slot
as ``released-unverified`` after proving the shared program slot free, and
nothing ever retired ``nethack_corner.json``. ``run_rotation`` then refused
every later NetHack dispatch with "rotation execution owner mismatch" while
``nethack-corner recover-failed-rotation`` only accepts the
``recovery_required`` latch, so the corner left the rotation permanently.

These cases pin the manager side of the #2352 settle widening: the released
NetHack owner is terminalized only on the exact released request with a
terminal prelaunch receipt, a stable canonical that never switched to
NetHack, and the durable rotation release record for this corner.
"""

import json
import sys
import tempfile
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.nethack_corner import (  # noqa: E402
    NethackCornerManager,
    load_nethack_corner_config,
)
from docich.retro_corner import RetroCornerError  # noqa: E402
from docich.naming import runtime_names  # noqa: E402


def _succeeded():
    return SimpleNamespace(status="succeeded", error_code=None, detail=None)


class FakeCoordinator:
    def __init__(self, current):
        self.current = current
        self.calls = []

    def start(self, game):
        self.calls.append(("start", game))
        self.current[0] = game
        return _succeeded()

    def switch(self, game):
        self.calls.append(("switch", game))
        self.current[0] = game
        return _succeeded()

    def stop(self):
        self.calls.append(("stop", None))
        self.current[0] = None
        return _succeeded()


class SentinelSwitchCoordinator(FakeCoordinator):
    """Raises after the dispatch passed the owner gate, ending the begin."""

    def switch(self, game):
        self.calls.append(("switch", game))
        raise RuntimeError("sentinel-begin-reached")


class NethackReleasedSettleTestBase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        (self.root / "config" / "games").mkdir(parents=True)
        (self.root / "config" / "docich.toml").write_text(
            """
[paths]
state_dir = "run"
games_dir = "config/games"

[nethack_corner]
enabled = true
start_hour = 22
duration_minutes = 30
run_boundary = false
timezone = "Asia/Tokyo"
""",
            encoding="utf-8",
        )
        (self.root / "config" / "games" / "nethack.toml").write_text(
            """
[game]
name = "nethack"
title = "NetHack"
adapter = "cli"

[cli]
command = "nethack"

[agent]
enabled = false
brain = "random"
interval_ms = 1500
""",
            encoding="utf-8",
        )
        self.g = config.load_global(self.root)
        self.cfg = load_nethack_corner_config(self.g)
        self.now_value = datetime(2026, 10, 16, 23, 55, tzinfo=ZoneInfo("Asia/Tokyo"))

    def tearDown(self):
        self.tempdir.cleanup()

    def manager(self, current, **kwargs):
        coordinator = kwargs.pop("coordinator", FakeCoordinator(current))
        defaults = {
            "config": self.cfg,
            "coordinator": coordinator,
            "now": lambda: self.now_value,
            "sleep": lambda seconds: None,
            "active_game_reader": lambda: current[0],
            "ensure_runtime": lambda: None,
        }
        defaults.update(kwargs)
        return NethackCornerManager(self.g, **defaults), coordinator

    @staticmethod
    def _runtime(game, generation):
        names = runtime_names(generation)
        return {
            "game": game, "adapter": "cli", "generation": generation,
            "runtime_id": f"g{generation}-abcdef", "lease_id": str(uuid.uuid4()),
            "game_window": names.game_window, "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-10-16T12:00:00Z",
        }

    def _setup_released_failed_start(self, *, state_error_code=None,
                                     receipt_error="timeout"):
        """Model the production slot: deadline on the Soren boundary wait.

        The switch never made NetHack active, so the outgoing Soren runtime
        stayed alive and the request finished its own receipt as terminal
        ``failed``. The corner wrapped the raw deadline exception, which can
        lose ``last_error_code`` — both that shape and the explicit ``timeout``
        code must settle.
        """
        import shutil
        shutil.rmtree(self.g.state_dir, ignore_errors=True)
        mgr, coordinator = self.manager(["sorengame"])
        request_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(
            status="failed",
            game="nethack",
            previous_game="sorengame",
            rotation_request_id=request_id,
            switch_request_id=request_id,
            started_at=self.now_value.isoformat(),
            completed_at=self.now_value.isoformat(),
            last_error=("sorengame->nethack switch に失敗しました: "
                        "Soren lifecycle call のdeadlineを超過しました"),
            last_error_code=state_error_code,
        )
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=2, operation=None,
                         request_id=None, deadline_at=None,
                         active=self._runtime("sorengame", 1))
        mgr.store.canonical.save(canonical)
        accepted = mgr.store.accept_request(request_id, "switch", "nethack")
        result = {
            "request_id": request_id, "operation": "switch", "status": "failed",
            "from_game": "sorengame", "to_game": "nethack",
            "generation": accepted.generation, "error_code": receipt_error,
            "detail": "Soren lifecycle call のdeadlineを超過しました",
        }
        mgr.store.finish_request(request_id, "failed", result)
        canonical, _ = mgr.store.canonical.load()
        canonical.update(
            phase="ready", next_generation=max(accepted.generation + 1, 8),
            operation=None, request_id=None, deadline_at=None,
            active=self._runtime("sorengame", 1), candidate=None,
            previous=None, retiring=[], last_result=result,
        )
        mgr.store.canonical.save(canonical)
        return mgr, coordinator, request_id

    def _released_ledger(self, mgr, request_id, *, corner="nethack",
                         adapter="nethack", game="nethack",
                         pointer_request=None, audit_resolution="released-unverified",
                         known=True, released=True, audit=True):
        """Write the durable rotation ledger the settle must re-read (#2352)."""
        ledger = {
            "schema": 1,
            "status": "waiting",
            "known_corners": (
                {corner: {"id": corner, "adapter": adapter, "game": game}}
                if known else {}
            ),
            "released_requests": (
                {corner: {"request_id": pointer_request or request_id, "at": 1.0}}
                if released else {}
            ),
            "failed_corners": (
                [{"corner": corner, "request_id": request_id, "at": 1.0,
                  "resolution": audit_resolution,
                  "reason_code": "failed-corner-slot-released",
                  "error_kind": "execution-error"}]
                if audit else []
            ),
        }
        (Path(mgr.g.state_dir) / "corner_rotation.json").write_text(
            json.dumps(ledger), encoding="utf-8")
        return ledger


class TestNethackReleasedSettle(NethackReleasedSettleTestBase):
    def test_settle_terminalizes_the_exact_released_nethack_request(self):
        # The production shape: the deadline lost the corner's error code and
        # only the receipt names the failure.
        mgr, coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)

        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "switch-terminal-before-corner-active")
        self.assertIsNone(state["last_error"])
        self.assertIsNone(state["last_error_code"])
        self.assertNotIn("switch_status", state)
        self.assertEqual(coordinator.calls, [])

    def test_settle_accepts_the_explicit_timeout_code_shape(self):
        mgr, _coordinator, request_id = self._setup_released_failed_start(
            state_error_code="timeout")
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)
        self.assertEqual(mgr._read_state()["status"], "interrupted")

    def test_settle_uses_the_audit_row_when_the_pointer_moved_on(self):
        # The per-corner pointer already names the NEXT request; only the
        # bounded audit row still proves the original request's release.
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id, pointer_request=str(uuid.uuid4()))

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)
        self.assertEqual(mgr._read_state()["status"], "interrupted")

    def test_settle_rejects_a_newer_requests_release_record(self):
        # A release record naming the NEW request never retires the OLDER
        # NetHack owner that still holds the state file.
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        newer = str(uuid.uuid4())
        self._released_ledger(mgr, request_id, pointer_request=newer, audit=False)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(newer, corner_id="nethack"), False)
        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)

        self.assertEqual(mgr._read_state(), before)

    def test_settle_refuses_without_a_release_record(self):
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id, released=False, audit=False)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)

        self.assertEqual(mgr._read_state(), before)

    def test_settle_refuses_a_foreign_adapter_release_record(self):
        # A ``game`` record never becomes permission for the NetHack owner:
        # each manager family settles only the adapters it owns.
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id, adapter="game")
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)

        self.assertEqual(mgr._read_state(), before)

    def test_settle_refuses_another_released_request(self):
        mgr, _coordinator, _request_id = self._setup_released_failed_start()
        before = mgr._read_state()

        self.assertIs(
            mgr.settle_released_failure(str(uuid.uuid4()), corner_id="nethack"), False)

        self.assertEqual(mgr._read_state(), before)

    def test_settle_never_touches_a_live_owner(self):
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id)
        state = mgr._read_state()
        state["status"] = "starting"
        mgr._write_state(state)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)

        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_settled_owner_accepts_the_next_rotation_dispatch(self):
        # Before the settle this raised "rotation execution owner mismatch"
        # forever; after it, the next dispatch passes the owner gate and only
        # the (injected) begin failure stops it.
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id)
        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)

        current = ["sorengame"]
        sentinel = SentinelSwitchCoordinator(current)
        mgr2, _coordinator2 = self.manager(
            current, coordinator=sentinel, active_game_reader=lambda: current[0])
        next_request = str(uuid.uuid4())

        with self.assertRaises(RetroCornerError) as caught:
            mgr2.run_rotation(next_request)

        self.assertNotIn("owner mismatch", str(caught.exception))
        self.assertIn("sentinel-begin-reached", str(caught.exception))
        self.assertEqual(sentinel.calls, [("switch", "nethack")])
        state = mgr2._read_state()
        self.assertEqual(state["rotation_request_id"], next_request)
        self.assertIn("sentinel-begin-reached", state["last_error"])

    def test_unreleased_owner_still_refuses_the_next_dispatch(self):
        # The widening must not weaken the owner inspection itself: without a
        # proven release the failed owner keeps refusing new dispatches.
        mgr, _coordinator, request_id = self._setup_released_failed_start()
        self._released_ledger(mgr, request_id, released=False, audit=False)

        current = ["sorengame"]
        sentinel = SentinelSwitchCoordinator(current)
        mgr2, _coordinator2 = self.manager(
            current, coordinator=sentinel, active_game_reader=lambda: current[0])

        with self.assertRaises(RetroCornerError) as caught:
            mgr2.run_rotation(str(uuid.uuid4()))

        self.assertIn("owner mismatch", str(caught.exception))
        self.assertEqual(sentinel.calls, [])


class TestNethackReleasedFinishSettle(NethackReleasedSettleTestBase):
    """#2479: the released post-finish owner can retire through its own engine.

    Production 2026-11-19: the NetHack run reached its terminal screen, then
    the nethack->sorengame restore switch was refused at admission while the
    canonical plane was parked (``recovery_required``). The recorded
    ``switch_request_id`` is the restore request -- different from the
    rotation request -- and no restore receipt was ever written, so the
    prelaunch engine can never apply and the owner stayed ``failed`` forever.
    """

    def _setup_released_finished_corner(self, *, state_error_code="recovery_required",
                                        active_game="nethack", canonical_phase="ready",
                                        canonical_extra=None, restore_receipt=None,
                                        restore_receipt_result=None):
        """Model the 2026-11-19 slot: finished run, refused restore switch."""
        import shutil
        shutil.rmtree(self.g.state_dir, ignore_errors=True)
        mgr, coordinator = self.manager(["sorengame"])
        rotation_request = str(uuid.uuid4())
        restore_request = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(
            status="failed",
            game="nethack",
            previous_game="sorengame",
            rotation_request_id=rotation_request,
            switch_request_id=restore_request,
            started_at=self.now_value.isoformat(),
            completed_at=self.now_value.isoformat(),
            finish_reason="terminal",
            last_error=("nethack->sorengame switch に失敗しました: "
                        "canonical stateの復旧が必要です"),
            last_error_code=state_error_code,
        )
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase=canonical_phase, next_generation=2,
                         operation=None, request_id=None, deadline_at=None,
                         active=self._runtime(active_game, 1),
                         candidate=None, previous=None, retiring=[],
                         last_result=None)
        if canonical_extra:
            canonical.update(canonical_extra)
        mgr.store.canonical.save(canonical)
        if restore_receipt is not None:
            accepted = mgr.store.accept_request(
                restore_request, "switch", "sorengame")
            if restore_receipt in {"accepted"}:
                pass  # accept_request already leaves a non-terminal receipt
            else:
                result = restore_receipt_result or {
                    "request_id": restore_request, "operation": "switch",
                    "status": restore_receipt,
                    "from_game": "nethack", "to_game": "sorengame",
                    "generation": accepted.generation,
                    "error_code": state_error_code,
                }
                mgr.store.finish_request(restore_request, restore_receipt, result)
                # A terminal restore receipt means the coordinator already
                # settled the plane: accept_request left the canonical
                # mid-switch, so restore the clean shape the settle engine
                # requires (a live receipt keeps the mid-switch plane, and the
                # engine defers on the non-terminal receipt first anyway).
                canonical, _missing = mgr.store.canonical.load()
                canonical.update(phase=canonical_phase, next_generation=2,
                                 operation=None, request_id=None,
                                 deadline_at=None,
                                 active=self._runtime(active_game, 1),
                                 candidate=None, previous=None, retiring=[],
                                 last_result=None)
                if canonical_extra:
                    canonical.update(canonical_extra)
                mgr.store.canonical.save(canonical)
        return mgr, coordinator, rotation_request, restore_request

    def test_settle_terminalizes_the_released_finished_owner(self):
        # The production shape: refused restore wrote no receipt at all and
        # the finished nethack runtime is still the canonical leftover.
        mgr, coordinator, request_id, _restore = self._setup_released_finished_corner()
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)

        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "released-failure-after-corner-finished")
        self.assertEqual(state["finish_reason"], "terminal")
        self.assertEqual(state["completed_at"], self.now_value.isoformat())
        self.assertIsNone(state["last_error"])
        self.assertIsNone(state["last_error_code"])
        self.assertNotIn("switch_status", state)
        self.assertNotIn("released_settle_pending", state)
        # The recorded request ids stay as evidence of which requests ended.
        self.assertEqual(state["rotation_request_id"], request_id)
        self.assertNotEqual(state["switch_request_id"], request_id)
        self.assertEqual(coordinator.calls, [])

    def test_settle_accepts_a_restored_canonical_owner(self):
        # The restore target may already hold the plane (operator or replay
        # restored sorengame first): the same retirement still applies.
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner(
            active_game="sorengame")
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)
        self.assertEqual(mgr._read_state()["status"], "interrupted")

    def test_settle_accepts_a_terminal_restore_receipt(self):
        # A restore that reached a terminal receipt instead of a refusal is
        # the same post-finish shape; the corner still retires.
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner(
            restore_receipt="rolled_back", state_error_code="rollback_failed")
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)
        self.assertEqual(mgr._read_state()["status"], "interrupted")

    def test_settle_defers_while_the_plane_is_parked(self):
        # The transient that caused the 2026-11-19 failure must not turn into
        # a permanent refusal: defer, pin the release record, retry next tick.
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner(
            canonical_phase="recovery_required")
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), None)

        state = mgr._read_state()
        self.assertEqual(state["status"], "failed")
        pin = state.get("released_settle_pending")
        self.assertIsInstance(pin, dict)
        self.assertEqual(pin["request_id"], request_id)
        self.assertEqual(pin["corner_id"], "nethack")

    def test_settle_defers_while_canonical_is_in_flight(self):
        # A deadline on an otherwise settled plane is the in-flight element
        # the canonical validation still permits on a ready phase
        # (operation/request_id/candidate may only live on a mid-switch
        # phase, which the engine already defers on before this check).
        from datetime import timedelta

        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner(
            canonical_extra={"deadline_at": (self.now_value + timedelta(hours=1)).isoformat()})
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), None)
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_settle_defers_on_a_live_restore_receipt(self):
        # A non-terminal restore receipt means the recorded restore can still
        # land; the owner must not be retired underneath it.
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner(
            restore_receipt="accepted")
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), None)
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_settle_defers_on_a_corrupt_restore_receipt(self):
        # A corrupt receipt is not proof that the restore is absent or terminal.
        # Keep the released owner pinned until the receipt can be read safely.
        mgr, _coordinator, request_id, restore_request = self._setup_released_finished_corner()
        self._released_ledger(mgr, request_id)
        receipt_path = mgr.store.receipts._path(restore_request)
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text("{not-json", encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), None)
        state = mgr._read_state()
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["switch_request_id"], restore_request)
        self.assertEqual(state["completed_at"], self.now_value.isoformat())
        self.assertNotIn("end_reason", state)
        self.assertEqual(state["released_settle_pending"]["request_id"], request_id)
        self.assertEqual(state["released_settle_pending"]["corner_id"], "nethack")

    def test_settle_refuses_the_start_failure_shape(self):
        # switch_request_id == rotation_request_id is a start failure: it
        # must stay with the prelaunch engine, which fails closed without
        # its own terminal receipt -- never through the post-finish path.
        mgr, _coordinator, request_id, restore = self._setup_released_finished_corner()
        state = mgr._read_state()
        state["switch_request_id"] = request_id
        mgr._write_state(state)
        self._released_ledger(mgr, request_id)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)
        self.assertEqual(mgr._read_state(), before)

    def test_settle_refuses_an_owner_that_never_finished(self):
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner()
        state = mgr._read_state()
        state["completed_at"] = None
        mgr._write_state(state)
        self._released_ledger(mgr, request_id)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)
        self.assertEqual(mgr._read_state(), before)

    def test_settle_refuses_another_released_request(self):
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner()
        self._released_ledger(mgr, request_id)
        before = mgr._read_state()

        self.assertIs(
            mgr.settle_released_failure(str(uuid.uuid4()), corner_id="nethack"), False)
        self.assertEqual(mgr._read_state(), before)

    def test_settle_refuses_without_a_release_record(self):
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner()
        self._released_ledger(mgr, request_id, released=False, audit=False)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), False)
        self.assertEqual(mgr._read_state(), before)

    def test_settled_finished_owner_accepts_the_next_dispatch(self):
        # After the retirement the next rotation dispatch passes the owner
        # gate again; only the injected begin failure stops it.
        mgr, _coordinator, request_id, _restore = self._setup_released_finished_corner()
        self._released_ledger(mgr, request_id)
        self.assertIs(mgr.settle_released_failure(request_id, corner_id="nethack"), True)

        current = ["sorengame"]
        sentinel = SentinelSwitchCoordinator(current)
        mgr2, _coordinator2 = self.manager(
            current, coordinator=sentinel, active_game_reader=lambda: current[0])

        with self.assertRaises(RetroCornerError) as caught:
            mgr2.run_rotation(str(uuid.uuid4()))

        self.assertNotIn("owner mismatch", str(caught.exception))
        self.assertIn("sentinel-begin-reached", str(caught.exception))


# The durable ``nethack_corner.json`` shape observed in production on
# 2026-11-26 (issue #6029), captured while the owner was still ``failed``:
# the run had reached its terminal screen, the nethack->sorengame restore
# switch (``switch_request_id``) never reached a terminal receipt, the
# bounded auto-restore replay answered ``noop``/``restore-failure-unproven``
# three times and the rotation released the slot ``released-unverified``.
# ``status``/``end_reason``/``last_error*`` are the pre-retirement values;
# every other field is the production record verbatim.
NETHACK_1126_DURABLE_STATE = {
    "announced": True,
    "completed_at": "2026-11-26T23:38:56.780090+09:00",
    "corner_context": {
        "authorized_mode": "off",
        "corner_id": "e55d9bb4-4e33-4bb0-90a8-5a28a53b578f",
        "origin": "rotation",
        "schema_version": 1,
        "session_id": "3370db4f-b3a6-446e-ae69-71ba2b883f41",
        "start_request_id": "e9b66900-e163-502f-8098-9bc57c394961",
    },
    "date": "2026-11-26",
    "ends_at": "2026-11-26T23:47:23.296977+09:00",
    "expedition": 17,
    "finish_reason": "terminal",
    "game": "nethack",
    "last_error": ("nethack->sorengame switch に失敗しました: "
                   "canonical stateの復旧が必要です"),
    "last_error_code": "recovery_required",
    "previous_game": "sorengame",
    "rotation_origin": "rotation",
    "rotation_request_id": "e9b66900-e163-502f-8098-9bc57c394961",
    "rotation_runtime_id": "g1352-6c4c362f",
    "run_death_reason": "killed by a little dog called Slinky",
    "run_dump_file": "nethack.docich.20261123104622.log",
    "run_id": "37f08c14-e047-48d3-9e23-d85ca78bf428",
    "run_max_depth": 1,
    "run_score": 16,
    "run_status": "dead",
    "run_turns": 1505,
    "schema_version": 1,
    "screen_readable": True,
    "screen_unchanged_seconds": 0.0,
    "started_at": "2026-11-26T23:27:23.296977+09:00",
    "status": "failed",
    "switch_request_id": "fa6c9026-582a-4c75-936c-949502a703d8",
    "target_matches": 3,
    "terminal_observed_at": "2026-11-26T23:38:56.780090+09:00",
}


class RestoreResumeCoordinator(FakeCoordinator):
    """Request-aware double that converges the recorded restore request.

    Mirrors what the real coordinator does on an exact-request resend: the
    orphaned non-terminal receipt is finished terminally and the plane is
    left clean, so the next settle tick can retire the owner. The receipt
    alone is not enough: the real coordinator's state machine also drives
    the canonical plane back to a stable phase (the settle gate requires
    phase in {"idle", "ready"} with no in-flight switch elements), so the
    double completes that transition too. Without it the settle would keep
    deferring on the orphaned "validating" plane the accepted request left
    behind -- a double gap, not a production-code gap: in production the
    resend runs through the real coordinator, which owns the plane.
    """

    def __init__(self, current, mgr):
        super().__init__(current)
        self.mgr = mgr

    def switch(self, game, *, request_id=None, timeout_s=None,
               allow_boundary_timeout_extension=True, payload=None):
        self.calls.append(("switch", game, request_id))
        if request_id is not None:
            receipt = self.mgr.store.receipts.load(request_id)
            if (isinstance(receipt, dict)
                    and receipt.get("status") not in {"succeeded", "failed",
                                                      "rolled_back"}):
                result = {
                    "request_id": request_id, "operation": "switch",
                    "status": "failed", "from_game": "nethack",
                    "to_game": "sorengame",
                    "generation": receipt.get("generation"),
                    "error_code": "rollback_failed",
                }
                self.mgr.store.finish_request(request_id, "failed", result)
                # Complete the canonical transition the real coordinator
                # performs on the replayed request: stable phase, no
                # in-flight switch elements left.
                canonical, _missing = self.mgr.store.canonical.load()
                canonical.update(phase="ready", operation=None,
                                 request_id=None, deadline_at=None,
                                 candidate=None, previous=None, retiring=[])
                self.mgr.store.canonical.save(canonical)
        self.current[0] = game
        return _succeeded()


class TestNethackReleasedFinishResume6029(NethackReleasedSettleTestBase):
    """#6029: the released post-finish owner gets a driver for its recorded
    restore request instead of deferring until an unrelated event lands."""

    def _setup_1126_shape(self):
        """Load the 2026-11-26 durable shape with an orphaned restore request.

        The restore switch ``fa6c9026`` was accepted but its driver exited
        with the failed finish, so the receipt stayed non-terminal while the
        canonical plane is already clean -- exactly the state that deferred
        ``_terminalize_released_finish_failure`` on production.
        """
        import shutil
        shutil.rmtree(self.g.state_dir, ignore_errors=True)
        mgr, coordinator = self.manager(["nethack"])
        state = dict(NETHACK_1126_DURABLE_STATE)
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=1353,
                         operation=None, request_id=None, deadline_at=None,
                         active=self._runtime("nethack", 1352),
                         candidate=None, previous=None, retiring=[],
                         last_result=None)
        mgr.store.canonical.save(canonical)
        # The recorded restore request: admitted, never terminalized.
        accepted = mgr.store.accept_request(
            state["switch_request_id"], "switch", "sorengame")
        self.assertNotIn(accepted.status, {"succeeded", "failed", "rolled_back"})
        self._released_ledger(mgr, state["rotation_request_id"])
        return mgr, coordinator, state

    def test_deferred_settle_then_resume_retires_the_1126_owner(self):
        mgr, coordinator, state = self._setup_1126_shape()
        request_id = state["rotation_request_id"]
        restore_request = state["switch_request_id"]

        # The post-finish engine accepts the durable shape but correctly
        # defers while the recorded restore request is still non-terminal.
        self.assertIs(
            mgr.settle_released_failure(request_id, corner_id="nethack"), None)
        pinned = mgr._read_state()
        self.assertEqual(pinned["status"], "failed")
        self.assertEqual(
            pinned["released_settle_pending"]["request_id"], request_id)

        # The missing driver resends the exact recorded request; the
        # coordinator contract converges it to a terminal receipt.
        resume = RestoreResumeCoordinator(["nethack"], mgr)
        mgr.coordinator = resume
        driven = mgr.resume_released_restore_request()
        self.assertIsNotNone(driven)
        self.assertEqual(
            resume.calls, [("switch", "sorengame", restore_request)])

        record = mgr._read_state()["released_restore_resume"]
        self.assertEqual(record["request_id"], restore_request)
        self.assertEqual(record["attempts"], 1)
        self.assertEqual(record["last_status"], "succeeded")

        # With the request terminal, the same settle now retires the owner.
        self.assertIs(
            mgr.settle_released_failure(request_id, corner_id="nethack"), True)
        retired = mgr._read_state()
        self.assertEqual(retired["status"], "interrupted")
        self.assertEqual(
            retired["end_reason"], "released-failure-after-corner-finished")
        self.assertEqual(retired["finish_reason"], "terminal")
        self.assertEqual(retired["run_status"], "dead")
        self.assertEqual(retired["completed_at"],
                         "2026-11-26T23:38:56.780090+09:00")
        self.assertNotIn("released_settle_pending", retired)

    def test_resume_skips_a_terminal_restore_request(self):
        mgr, _coordinator, state = self._setup_1126_shape()
        restore_request = state["switch_request_id"]
        receipt = mgr.store.receipts.load(restore_request)
        result = {
            "request_id": restore_request, "operation": "switch",
            "status": "failed", "from_game": "nethack", "to_game": "sorengame",
            "generation": receipt.get("generation"),
            "error_code": "rollback_failed",
        }
        mgr.store.finish_request(restore_request, "failed", result)
        resume = RestoreResumeCoordinator(["nethack"], mgr)
        mgr.coordinator = resume

        self.assertIsNone(mgr.resume_released_restore_request())
        self.assertEqual(resume.calls, [])
        self.assertNotIn("released_restore_resume", mgr._read_state())

    def test_resume_refuses_the_prelaunch_shape(self):
        # switch_request_id == rotation_request_id is a start failure: the
        # resume driver must never touch it (#2352 boundary).
        mgr, coordinator, state = self._setup_1126_shape()
        current = mgr._read_state()
        current["switch_request_id"] = current["rotation_request_id"]
        mgr._write_state(current)
        resume = RestoreResumeCoordinator(["nethack"], mgr)
        mgr.coordinator = resume

        self.assertIsNone(mgr.resume_released_restore_request())
        self.assertEqual(resume.calls, [])
        self.assertNotIn("released_restore_resume", mgr._read_state())

    def test_resume_budget_is_durable_and_bounded(self):
        mgr, coordinator, state = self._setup_1126_shape()
        restore_request = state["switch_request_id"]
        resume = RestoreResumeCoordinator(["nethack"], mgr)
        mgr.coordinator = resume

        mgr.resume_released_restore_request()
        # The backoff window is durable: an immediate second call does not
        # spend another attempt.
        self.assertIsNone(mgr.resume_released_restore_request())
        self.assertEqual(len(resume.calls), 1)

        # Force the budget to the cap; the driver stops for good.
        current = mgr._read_state()
        current["released_restore_resume"]["attempts"] = 3
        current["released_restore_resume"]["next_attempt_at"] = 0.0
        mgr._write_state(current)
        self.assertIsNone(mgr.resume_released_restore_request())
        self.assertEqual(len(resume.calls), 1)

    def test_resume_counts_the_attempt_before_the_coordinator_call(self):
        # #6074: the budget must be durable while the coordinator call is
        # still in flight. A crash (or a failed post-call save) mid-drive
        # cannot re-arm an uncounted attempt.
        mgr, _coordinator, state = self._setup_1126_shape()
        restore_request = state["switch_request_id"]
        mid_call = {}

        class InspectingCoordinator(RestoreResumeCoordinator):
            def switch(self, game, **kwargs):
                mid_call["record"] = dict(
                    mgr._read_state()["released_restore_resume"])
                return super().switch(game, **kwargs)

        resume = InspectingCoordinator(["nethack"], mgr)
        mgr.coordinator = resume

        self.assertIsNotNone(mgr.resume_released_restore_request())

        record = mid_call["record"]
        self.assertEqual(record["request_id"], restore_request)
        self.assertEqual(record["attempts"], 1)
        self.assertEqual(record["last_status"], "in_progress")
        self.assertGreater(record["next_attempt_at"],
                           self.now_value.timestamp())

        # The post-call write records the outcome without counting twice.
        final = mgr._read_state()["released_restore_resume"]
        self.assertEqual(final["attempts"], 1)
        self.assertEqual(final["last_status"], "succeeded")

    def test_resume_keeps_the_counted_attempt_when_the_post_call_save_fails(self):
        # #6074: if the post-call persist fails, the attempt counted before
        # the coordinator call must survive and still suppress the next
        # tick through the armed backoff deadline.
        mgr, _coordinator, state = self._setup_1126_shape()
        restore_request = state["switch_request_id"]
        resume = RestoreResumeCoordinator(["nethack"], mgr)
        mgr.coordinator = resume
        armed = {"fail": False}
        original_write = mgr._write_state

        def flaky_write(state_):
            if armed["fail"]:
                armed["fail"] = False
                raise OSError("simulated post-call persist failure")
            return original_write(state_)

        mgr._write_state = flaky_write
        original_switch = resume.switch

        def switch_then_arm(game, **kwargs):
            result = original_switch(game, **kwargs)
            armed["fail"] = True
            return result

        resume.switch = switch_then_arm

        self.assertIsNotNone(mgr.resume_released_restore_request())
        self.assertEqual(len(resume.calls), 1)

        record = mgr._read_state()["released_restore_resume"]
        self.assertEqual(record["request_id"], restore_request)
        self.assertEqual(record["attempts"], 1)
        self.assertEqual(record["last_status"], "in_progress")
        self.assertGreater(record["next_attempt_at"],
                           self.now_value.timestamp())

        # The armed deadline suppresses an immediate retry without
        # spending another attempt.
        self.assertIsNone(mgr.resume_released_restore_request())
        self.assertEqual(len(resume.calls), 1)

    def test_resume_backoff_follows_the_injected_clock(self):
        # #6074: the backoff check and the recorded deadline must share the
        # injectable clock so suppression/expiry are deterministic.
        from datetime import timedelta

        mgr, coordinator, state = self._setup_1126_shape()
        clock = {"now": self.now_value}
        mgr._now = lambda: clock["now"]

        # The setup coordinator leaves the restore receipt non-terminal, so
        # every retry actually reaches the coordinator call.
        mgr.resume_released_restore_request()
        self.assertEqual(len(coordinator.calls), 1)

        # Inside the backoff window on the injected clock: suppressed.
        clock["now"] = self.now_value + timedelta(seconds=299)
        self.assertIsNone(mgr.resume_released_restore_request())
        self.assertEqual(len(coordinator.calls), 1)

        # Past the deadline the same injected clock retries.
        clock["now"] = self.now_value + timedelta(seconds=301)
        self.assertIsNotNone(mgr.resume_released_restore_request())
        self.assertEqual(len(coordinator.calls), 2)
        record = mgr._read_state()["released_restore_resume"]
        self.assertEqual(record["attempts"], 2)


if __name__ == "__main__":
    unittest.main()
