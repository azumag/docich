import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.retro_corner import (  # noqa: E402
    RetroCornerConfig,
    RetroCornerError,
    RetroCornerManager,
    _end_result_chat_parts,
    describe_strategy_change,
    load_retro_corner_config,
    select_game,
)
from docich.game_switch import GameSwitchBusyError  # noqa: E402
from docich.naming import runtime_names  # noqa: E402


class FakeCoordinator:
    def __init__(self, current):
        self.current = current
        self.calls = []

    def start(self, game):
        self.calls.append(("start", game))
        self.current[0] = game
        return SimpleNamespace(status="succeeded", error_code=None, detail=None)

    def switch(self, game):
        self.calls.append(("switch", game))
        self.current[0] = game
        return SimpleNamespace(status="succeeded", error_code=None, detail=None)

    def stop(self):
        self.calls.append(("stop", None))
        self.current[0] = None
        return SimpleNamespace(status="succeeded", error_code=None, detail=None)


class RetroCornerTestBase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        (self.root / "config" / "games").mkdir(parents=True)
        (self.root / "config" / "docich.toml").write_text(
            """
[paths]
state_dir = "run"
games_dir = "config/games"

[retro_corner]
enabled = true
start_hour = 20
duration_minutes = 60
timezone = "Asia/Tokyo"
games = ["robots"]
""",
            encoding="utf-8",
        )
        (self.root / "config" / "games" / "robots.toml").write_text(
            """
[game]
name = "robots"
title = "Robots"
adapter = "cli"
[agent]
enabled = true
brain = "resolver"
""",
            encoding="utf-8",
        )
        for name in ("sorengame", "nethack"):
            (self.root / "config" / "games" / f"{name}.toml").write_text(
                f"[game]\nname = \"{name}\"\ntitle = \"{name}\"\nadapter = \"browser\"\n",
                encoding="utf-8",
            )
        self.g = config.load_global(self.root)
        self.cfg = load_retro_corner_config(self.g)
        self.now_value = datetime(2026, 9, 6, 20, 0, tzinfo=ZoneInfo("Asia/Tokyo"))

    def tearDown(self):
        self.tempdir.cleanup()

    def manager(self, current, sleep=None):
        coordinator = FakeCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=sleep or (lambda seconds: None),
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
        )
        return mgr, coordinator


class TestFailedRotationStartReconciliation(RetroCornerTestBase):
    def _setup_failed_start(self, *, terminal=True, terminal_status="rolled_back",
                            corner_status="starting", error_code="recovery"):
        mgr, coordinator = self.manager(["sorengame"])
        request_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(status=corner_status, game="robots", previous_game="sorengame",
                     rotation_request_id=request_id, switch_request_id=request_id,
                     started_at=self.now_value.isoformat())
        if corner_status == "failed":
            state.update(completed_at=self.now_value.isoformat(), last_error_code=error_code)
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        names = runtime_names(1)
        canonical.update(phase="ready", next_generation=2, active={
            "game": "sorengame", "adapter": "browser", "generation": 1,
            "runtime_id": "g1-abcdef", "lease_id": str(uuid.uuid4()),
            "game_window": names.game_window, "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-09-23T12:00:00Z",
        })
        mgr.store.canonical.save(canonical)
        accepted = mgr.store.accept_request(request_id, "switch", "robots")
        if terminal:
            result = {
                "request_id": request_id, "operation": "switch",
                "status": terminal_status,
                "from_game": "sorengame", "to_game": "robots",
                "generation": accepted.generation, "error_code": error_code,
            }
            if terminal_status == "rolled_back":
                result["restored_generation"] = accepted.generation + 1
            canonical, _ = mgr.store.canonical.load()
            if terminal_status == "rolled_back":
                restored = accepted.generation + 1
                names = runtime_names(restored)
                canonical["active"].update(
                    generation=restored, runtime_id=f"g{restored}-abcdef",
                    game_window=names.game_window, agent_window=names.agent_window,
                    adapter_session=names.adapter_session,
                )
                canonical["next_generation"] = restored + 1
            canonical.update(phase="ready", operation=None, request_id=None,
                             deadline_at=None, last_result=result)
            mgr.store.canonical.save(canonical)
            mgr.store.finish_request(request_id, terminal_status, result)
        return mgr, coordinator, request_id

    def test_exact_terminal_receipt_and_ready_previous_game_interrupt_start(self):
        mgr, coordinator, request_id = self._setup_failed_start()
        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
        result = mgr._read_state()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(result["rotation_request_id"], request_id)
        self.assertIsNotNone(result["completed_at"])
        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["completed_at"], result["completed_at"])
        self.assertEqual(coordinator.calls, [])

    def test_exact_start_failed_receipt_terminalizes_only_the_matching_failed_corner(self):
        mgr, coordinator, request_id = self._setup_failed_start(
            corner_status="failed", error_code="start_failed")
        original_completed_at = mgr._read_state()["completed_at"]

        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

        result = mgr._read_state()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(result["rotation_request_id"], request_id)
        self.assertEqual(result["completed_at"], original_completed_at)
        self.assertIsNone(result["last_error_code"])
        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["completed_at"], original_completed_at)
        self.assertEqual(coordinator.calls, [])

    def test_quiesce_failed_receipt_terminalizes_the_rolled_back_failed_corner(self):
        mgr, coordinator, request_id = self._setup_failed_start(
            corner_status="failed", error_code="quiesce_failed")

        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

        result = mgr._read_state()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(result["rotation_request_id"], request_id)
        self.assertIsNone(result["last_error"])
        self.assertIsNone(result["last_error_code"])
        self.assertEqual(coordinator.calls, [])

    def test_readiness_timeout_receipt_terminalizes_the_rolled_back_failed_corner(self):
        # A target that never became ready rolls back to the previous game
        # exactly like the other known start errors; without this case the
        # whole corner rotation latches forever and recover-failed refuses.
        mgr, coordinator, request_id = self._setup_failed_start(
            corner_status="failed", error_code="readiness_timeout")

        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

        result = mgr._read_state()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(result["rotation_request_id"], request_id)
        self.assertIsNone(result["last_error"])
        self.assertIsNone(result["last_error_code"])
        self.assertEqual(coordinator.calls, [])

    def test_start_failure_code_keeps_the_cause_after_the_live_error_is_cleared(self):
        # The rotation settles a rolled-back start within about a minute, so
        # the health monitor can only see the cause if it survives that.
        for corner_status, code in (("failed", "readiness_timeout"),
                                    ("starting", "start_failed")):
            with self.subTest(corner_status=corner_status):
                mgr, _, request_id = self._setup_failed_start(
                    corner_status=corner_status, error_code=code)

                self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

                result = mgr._read_state()
                self.assertEqual(result["status"], "interrupted")
                self.assertEqual(result["start_failure_code"], code)
                self.assertIsNone(result["last_error_code"])
                # Re-entry writes nothing, so the cause is not lost.
                self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
                self.assertEqual(mgr._read_state(), result)

    def test_start_failure_code_never_stores_an_unknown_receipt_string(self):
        mgr, _, request_id = self._setup_failed_start(error_code="token=DO-NOT-STORE")

        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

        self.assertIsNone(mgr._read_state()["start_failure_code"])

    def test_next_start_drops_the_previous_start_failure_code(self):
        mgr, _, request_id = self._setup_failed_start(
            corner_status="failed", error_code="readiness_timeout")
        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
        self.assertIn("start_failure_code", mgr._read_state())

        self.assertEqual(mgr.start().status, "completed")

        self.assertNotIn("start_failure_code", mgr._read_state())

    def test_switch_deadline_timeout_terminalizes_the_rolled_back_failed_corner(self):
        # #2187: the request-wide deadline expiring during the start switch
        # reports ERROR_TIMEOUT (`game_switch._failure_code`), and its own
        # rollback restores the previous game exactly like the other start
        # errors. Missing this code latched the rotation forever for retry
        # corners (game/nethack/meriken), because recover-failed refused.
        mgr, coordinator, request_id = self._setup_failed_start(
            corner_status="failed", error_code="timeout")

        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

        result = mgr._read_state()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(result["rotation_request_id"], request_id)
        self.assertIsNone(result["last_error"])
        self.assertIsNone(result["last_error_code"])
        self.assertEqual(coordinator.calls, [])

    def test_switch_deadline_timeout_keeps_its_evidence_gates(self):
        # Accepting the code must not weaken any existing proof: a mismatched
        # receipt code, cleanup pending, a non-ready canonical, or another
        # game owning the slot still refuses to terminalize.
        mgr, _, request_id = self._setup_failed_start(
            corner_status="failed", error_code="timeout")
        receipt = mgr.store.receipts.load(request_id)
        receipt["result"]["error_code"] = "start_failed"
        mgr.store.receipts.save(receipt)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "failed")

        mgr, _, request_id = self._setup_failed_start(
            corner_status="failed", error_code="timeout")
        receipt = mgr.store.receipts.load(request_id)
        receipt["result"]["cleanup_pending"] = True
        mgr.store.receipts.save(receipt)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_rollback_failed_start_terminalizes_after_recovery_restored_previous(self):
        # Production 2026-10-28 (hanjuku-hero): the start failed, its own
        # rollback failed too, and the reviewed game-switch recover re-leased
        # the previous Soren. The receipt stays ``failed`` with no restored
        # generation (and, as recorded there, no source game); only the
        # stable canonical proves the restore, as in tsuitate/weather (#1937).
        for from_game in ("sorengame", None):
            with self.subTest(from_game=from_game):
                mgr, coordinator, request_id = self._setup_failed_start(
                    terminal_status="failed", corner_status="failed",
                    error_code="rollback_failed")
                receipt = mgr.store.receipts.load(request_id)
                receipt["result"]["from_game"] = from_game
                mgr.store.receipts.save(receipt)

                self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))

                result = mgr._read_state()
                self.assertEqual(result["status"], "interrupted")
                self.assertEqual(result["end_reason"], "switch-terminal-before-corner-active")
                self.assertIsNone(result["last_error_code"])
                self.assertEqual(coordinator.calls, [])

    def _assert_rollback_failed_stays_latched(self, mutate):
        mgr, _, request_id = self._setup_failed_start(
            terminal_status="failed", corner_status="failed", error_code="rollback_failed")
        mutate(mgr)

        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "failed")

    def _mutate_canonical(self, mgr, change):
        canonical, _ = mgr.store.canonical.load()
        change(canonical)
        mgr.store.canonical.save(canonical)

    def test_rollback_failed_start_stays_latched_while_a_runtime_is_retiring(self):
        def retiring(canonical):
            names = runtime_names(3)
            canonical["retiring"] = [dict(
                canonical["active"], generation=3, runtime_id="g3-abcdef",
                lease_id=str(uuid.uuid4()), game_window=names.game_window,
                agent_window=names.agent_window, adapter_session=names.adapter_session,
                cleanup_role="failed_candidate")]
            canonical["next_generation"] = 4

        self._assert_rollback_failed_stays_latched(
            lambda mgr: self._mutate_canonical(mgr, retiring))

    def test_rollback_failed_start_stays_latched_until_recovery_left_failed(self):
        def failed(canonical):
            canonical.update(phase="failed", previous=canonical["active"], active=None)

        self._assert_rollback_failed_stays_latched(
            lambda mgr: self._mutate_canonical(mgr, failed))

    def test_rollback_failed_start_stays_latched_when_another_game_owns_the_slot(self):
        self._assert_rollback_failed_stays_latched(lambda mgr: self._mutate_canonical(
            mgr, lambda canonical: canonical["active"].update(game="robots")))

    def test_rollback_failed_start_needs_the_same_code_in_its_receipt(self):
        def mismatch(mgr):
            receipt = mgr.store.receipts.load(mgr._read_state()["rotation_request_id"])
            receipt["result"]["error_code"] = "start_failed"
            mgr.store.receipts.save(receipt)

        self._assert_rollback_failed_stays_latched(mismatch)

    def test_released_rollback_failed_start_is_retired_by_the_rotation_settle(self):
        # Production 2026-10-28: the rotation released the slot after the
        # reviewed recover, but the settle only knew the prelaunch shapes, so
        # retro_corner.json stayed failed and blocked every later game corner.
        mgr, coordinator, request_id = self._setup_failed_start(
            terminal_status="failed", corner_status="failed", error_code="rollback_failed")
        ledger = {
            "schema": 1, "status": "waiting",
            "known_corners": {"robots": {"id": "robots", "adapter": "game", "game": "robots"}},
            "released_requests": {"robots": {"request_id": request_id, "at": 1.0}},
            "failed_corners": [],
        }
        (Path(mgr.g.state_dir) / "corner_rotation.json").write_text(
            json.dumps(ledger), encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(coordinator.calls, [])

    def test_released_recovery_required_start_is_retired_by_the_rotation_settle(self):
        # Production 2026-10-31 (#3152): the sorengame->nsnake boundary request
        # never reached the broker, its drain cancel was refused forever, and
        # the corner latched failed with the canonical recovery_required code
        # while the request-wide receipt finished failed/timeout. The released
        # settle proof must still retire the owner -- the corner provably
        # never became active -- or every later retro dispatch deadlocks on
        # "rotation execution owner mismatch".
        mgr, coordinator, request_id = self._setup_failed_start(
            terminal_status="failed", corner_status="failed", error_code="timeout")
        state = mgr._read_state()
        state["last_error_code"] = "recovery_required"
        mgr._write_state(state)
        ledger = {
            "schema": 1, "status": "waiting",
            "known_corners": {"robots": {"id": "robots", "adapter": "game", "game": "robots"}},
            "released_requests": {"robots": {"request_id": request_id, "at": 1.0}},
            "failed_corners": [],
        }
        (Path(mgr.g.state_dir) / "corner_rotation.json").write_text(
            json.dumps(ledger), encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "switch-terminal-before-corner-active")
        self.assertIsNone(state["last_error_code"])
        self.assertEqual(coordinator.calls, [])

    def test_recovery_required_start_needs_terminal_receipt_before_settle(self):
        # The recovery_required preserved code alone is not permission: without
        # a terminal failed receipt for the exact request the owner must stay
        # latched for the ordinary retry path.
        mgr, coordinator, request_id = self._setup_failed_start(
            terminal_status="failed", corner_status="failed", error_code="timeout")
        state = mgr._read_state()
        state["last_error_code"] = "recovery_required"
        mgr._write_state(state)
        mgr.store.receipts._path(request_id).unlink()
        ledger = {
            "schema": 1, "status": "waiting",
            "known_corners": {"robots": {"id": "robots", "adapter": "game", "game": "robots"}},
            "released_requests": {"robots": {"request_id": request_id, "at": 1.0}},
            "failed_corners": [],
        }
        (Path(mgr.g.state_dir) / "corner_rotation.json").write_text(
            json.dumps(ledger), encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_recovery_required_start_needs_prelaunch_receipt_code(self):
        # A terminal failed receipt outside the reviewed prelaunch codes still
        # refuses, even with the recovery_required preserved code.
        mgr, coordinator, request_id = self._setup_failed_start(
            terminal_status="failed", corner_status="failed", error_code="agent_start_failed")
        state = mgr._read_state()
        state["last_error_code"] = "recovery_required"
        mgr._write_state(state)
        ledger = {
            "schema": 1, "status": "waiting",
            "known_corners": {"robots": {"id": "robots", "adapter": "game", "game": "robots"}},
            "released_requests": {"robots": {"request_id": request_id, "at": 1.0}},
            "failed_corners": [],
        }
        (Path(mgr.g.state_dir) / "corner_rotation.json").write_text(
            json.dumps(ledger), encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_released_rollback_failed_start_stays_failed_until_previous_is_owned(self):
        mgr, _, request_id = self._setup_failed_start(
            terminal_status="failed", corner_status="failed", error_code="rollback_failed")
        self._mutate_canonical(mgr, lambda canonical: canonical["active"].update(game="robots"))
        ledger = {
            "schema": 1, "status": "waiting",
            "known_corners": {"robots": {"id": "robots", "adapter": "game", "game": "robots"}},
            "released_requests": {"robots": {"request_id": request_id, "at": 1.0}},
            "failed_corners": [],
        }
        (Path(mgr.g.state_dir) / "corner_rotation.json").write_text(
            json.dumps(ledger), encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_failed_corner_requires_known_matching_start_error_in_terminal_receipt(self):
        for state_error, receipt_error in (
            ("start_failed", "agent_start_failed"),
            ("recovery", "recovery"),
            ("quiesce_failed", "start_failed"),
        ):
            with self.subTest(state_error=state_error, receipt_error=receipt_error):
                mgr, _, request_id = self._setup_failed_start(
                    corner_status="failed", error_code=state_error)
                receipt = mgr.store.receipts.load(request_id)
                receipt["result"]["error_code"] = receipt_error
                mgr.store.receipts.save(receipt)

                self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
                self.assertEqual(mgr._read_state()["status"], "failed")

    def test_failed_corner_stays_failed_when_target_runtime_cleanup_is_pending(self):
        mgr, _, request_id = self._setup_failed_start(
            corner_status="failed", error_code="agent_start_failed")
        receipt = mgr.store.receipts.load(request_id)
        receipt["result"]["cleanup_pending"] = True
        mgr.store.receipts.save(receipt)

        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_nonterminal_receipt_and_draining_canonical_keep_start(self):
        mgr, _, request_id = self._setup_failed_start(terminal=False)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")
        receipt = mgr.store.receipts.load(request_id)
        mgr.store.finish_request(request_id, "failed", {
            "request_id": request_id, "status": "failed",
            "from_game": "sorengame", "to_game": "robots",
            "generation": receipt["generation"], "error_code": "quiesce_failed",
        })
        canonical, _ = mgr.store.canonical.load()
        canonical.update(phase="draining", operation="restart", request_id=str(uuid.uuid4()),
                         deadline_at="2026-09-24T00:48:10Z")
        mgr.store.canonical.save(canonical)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_failed_receipt_lacks_restored_generation_and_stays_latched(self):
        mgr, _, request_id = self._setup_failed_start(terminal_status="failed")
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_newer_soren_restart_result_can_reconcile_old_request(self):
        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical["last_result"] = {
            "request_id": str(uuid.uuid4()), "operation": "restart",
            "status": "succeeded", "from_game": "sorengame",
            "to_game": "sorengame", "generation": 4,
        }
        canonical["active"]["generation"] = 4
        canonical["active"]["runtime_id"] = "g4-abcdef"
        names = runtime_names(4)
        canonical["active"].update(game_window=names.game_window,
                                    agent_window=names.agent_window,
                                    adapter_session=names.adapter_session)
        canonical["next_generation"] = 5
        mgr.store.canonical.save(canonical)
        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "interrupted")
        completed_at = mgr._read_state()["completed_at"]
        self.assertTrue(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["completed_at"], completed_at)

    def test_old_rolled_back_receipt_does_not_bypass_later_restart_drain(self):
        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical.update(phase="draining", operation="restart", request_id=str(uuid.uuid4()),
                         deadline_at="2026-09-24T00:48:10Z")
        mgr.store.canonical.save(canonical)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_newer_unfinished_cleanup_keeps_start(self):
        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical["last_result"] = {"status": "failed", "cleanup_pending": True}
        mgr.store.canonical.save(canonical)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_restored_generation_not_currently_owned_keeps_start(self):
        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical["active"]["generation"] = 1
        canonical["active"]["runtime_id"] = "g1-abcdef"
        names = runtime_names(1)
        canonical["active"].update(game_window=names.game_window,
                                    agent_window=names.agent_window,
                                    adapter_session=names.adapter_session)
        mgr.store.canonical.save(canonical)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_invalid_active_generation_fails_closed_without_corner_write(self):
        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical["active"]["generation"] = "3"
        with patch.object(mgr.store.canonical, "load", return_value=(canonical, False)):
            self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_canonical_validation_rejects_invalid_generation_on_disk(self):
        from docich.game_switch import StateCorruptError

        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical["active"]["generation"] = "3"
        mgr.store.canonical.path.write_text(json.dumps(canonical), encoding="utf-8")
        with self.assertRaises(StateCorruptError):
            mgr.reconcile_failed_rotation_start(request_id)
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_receipt_result_mismatch_keeps_start(self):
        mgr, _, request_id = self._setup_failed_start()
        receipt = mgr.store.receipts.load(request_id)
        receipt["result"]["from_game"] = "nethack"
        mgr.store.receipts.save(receipt)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_boolean_result_generation_cannot_match_integer_receipt_generation(self):
        mgr, _, request_id = self._setup_failed_start()
        receipt = mgr.store.receipts.load(request_id)
        receipt["result"]["generation"] = True
        mgr.store.receipts.save(receipt)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_cleanup_pending_accepts_only_none_or_false(self):
        for field in ("receipt", "last_result"):
            for value, allowed in ((None, True), (False, True), (True, False),
                                   (0, False), ("pending", False)):
                with self.subTest(field=field, value=value):
                    mgr, _, request_id = self._setup_failed_start()
                    if field == "receipt":
                        receipt = mgr.store.receipts.load(request_id)
                        receipt["result"]["cleanup_pending"] = value
                        mgr.store.receipts.save(receipt)
                    else:
                        canonical, _ = mgr.store.canonical.load()
                        canonical["last_result"]["cleanup_pending"] = value
                        mgr.store.canonical.save(canonical)
                    self.assertEqual(mgr.reconcile_failed_rotation_start(request_id), allowed)
                    self.assertEqual(mgr._read_state()["status"],
                                     "interrupted" if allowed else "starting")

    def test_malformed_last_result_keeps_start(self):
        mgr, _, request_id = self._setup_failed_start()
        canonical, _ = mgr.store.canonical.load()
        canonical["last_result"] = "unknown"
        mgr.store.canonical.save(canonical)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")

    def test_mismatch_or_unreleased_runtime_keeps_start(self):
        mgr, _, request_id = self._setup_failed_start()
        self.assertFalse(mgr.reconcile_failed_rotation_start(str(uuid.uuid4())))
        canonical, _ = mgr.store.canonical.load()
        canonical["retiring"] = [dict(canonical["active"])]
        canonical["retiring"][0]["generation"] = 4
        canonical["retiring"][0]["runtime_id"] = "g4-abcdef"
        names = runtime_names(4)
        canonical["retiring"][0].update(game_window=names.game_window,
                                         agent_window=names.agent_window,
                                         adapter_session=names.adapter_session)
        canonical["next_generation"] = 5
        mgr.store.canonical.save(canonical)
        self.assertFalse(mgr.reconcile_failed_rotation_start(request_id))
        self.assertEqual(mgr._read_state()["status"], "starting")


class TestRetroCornerConfig(RetroCornerTestBase):
    def test_loads_production_shape(self):
        self.assertEqual(
            self.cfg,
            RetroCornerConfig(
                enabled=True,
                start_hour=20,
                duration_minutes=60,
                timezone="Asia/Tokyo",
                games=["robots"],
            ),
        )

    def test_invalid_timezone_is_rejected(self):
        path = self.root / "config" / "docich.toml"
        path.write_text('[retro_corner]\ntimezone = "Mars/Olympus"\ngames = ["robots"]\n', encoding="utf-8")
        self.g = config.load_global(self.root)
        with self.assertRaises(RetroCornerError):
            load_retro_corner_config(self.g)

    def test_invalid_hour_duration_and_empty_games_are_rejected(self):
        bad_values = (
            "start_hour = 24\nduration_minutes = 60\ngames = [\"robots\"]\n",
            "start_hour = 20\nduration_minutes = 0\ngames = [\"robots\"]\n",
            "start_hour = 20\nduration_minutes = 60\ngames = []\n",
        )
        path = self.root / "config" / "docich.toml"
        for body in bad_values:
            with self.subTest(body=body):
                path.write_text("[retro_corner]\n" + body, encoding="utf-8")
                self.g = config.load_global(self.root)
                with self.assertRaises(RetroCornerError):
                    load_retro_corner_config(self.g)

    def test_target_must_be_cli_with_enabled_agent(self):
        path = self.root / "config" / "docich.toml"
        path.write_text('[retro_corner]\nenabled = true\ngames = ["nethack"]\n', encoding="utf-8")
        self.g = config.load_global(self.root)
        cfg = load_retro_corner_config(self.g)
        mgr = RetroCornerManager(
            self.g,
            config=cfg,
            coordinator=FakeCoordinator(["sorengame"]),
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: "sorengame",
            ensure_runtime=lambda: None,
        )
        with self.assertRaises(RetroCornerError):
            mgr.start()

    def test_rotation_rejects_duplicate_dedicated_nethack_slot(self):
        path = self.root / "config" / "docich.toml"
        path.write_text(
            '[retro_corner]\nmode = "rotation"\ngames = ["nethack"]\n'
            '[nethack_corner]\nenabled = true\n',
            encoding="utf-8",
        )
        self.g = config.load_global(self.root)
        with self.assertRaisesRegex(RetroCornerError, "専用の\\[nethack_corner\\]"):
            load_retro_corner_config(self.g)

    def test_self_play_game_without_agent_is_accepted(self):
        (self.root / "config" / "games" / "gnurobots.toml").write_text(
            """
[game]
name = "gnurobots"
title = "GNU Robots"
adapter = "cli"
[agent]
enabled = false
[corner]
self_play = true
""",
            encoding="utf-8",
        )
        path = self.root / "config" / "docich.toml"
        path.write_text('[retro_corner]\nenabled = true\ngames = ["gnurobots"]\n', encoding="utf-8")
        self.g = config.load_global(self.root)
        cfg = load_retro_corner_config(self.g)
        current = ["sorengame"]
        mgr = RetroCornerManager(
            self.g,
            config=cfg,
            coordinator=FakeCoordinator(current),
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
        )
        mgr._validate_games()

    def test_agent_disabled_without_self_play_is_rejected(self):
        (self.root / "config" / "games" / "gnurobots.toml").write_text(
            """
[game]
name = "gnurobots"
title = "GNU Robots"
adapter = "cli"
[agent]
enabled = false
""",
            encoding="utf-8",
        )
        path = self.root / "config" / "docich.toml"
        path.write_text('[retro_corner]\nenabled = true\ngames = ["gnurobots"]\n', encoding="utf-8")
        self.g = config.load_global(self.root)
        cfg = load_retro_corner_config(self.g)
        mgr = RetroCornerManager(
            self.g,
            config=cfg,
            coordinator=FakeCoordinator(["sorengame"]),
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: "sorengame",
            ensure_runtime=lambda: None,
        )
        with self.assertRaises(RetroCornerError):
            mgr._validate_games()


class TestProductionProfile(unittest.TestCase):
    def test_only_soren_live_profile_enables_rolling_corner(self):
        root = Path(__file__).resolve().parents[1]
        default_g = config.load_global(root, root / "config/docich.toml")
        live_g = config.load_global(root, root / "config/docich.soren-live.toml")
        default_cfg = load_retro_corner_config(default_g)
        live_cfg = load_retro_corner_config(live_g)
        self.assertFalse(default_cfg.enabled)
        self.assertTrue(live_cfg.enabled)
        self.assertEqual(live_g.display.number, 99)
        self.assertFalse(live_g.display.managed)
        self.assertEqual(
            (live_g.display.viewport_x, live_g.display.viewport_y,
             live_g.display.viewport_width, live_g.display.viewport_height),
            (0, 90, 960, 540),
        )
        # Rolling rotation: 24 hours divided by the registered game count.
        self.assertEqual(live_cfg.mode, "rotation")
        self.assertEqual(live_cfg.rotation_period_hours, 24.0)
        self.assertEqual(live_cfg.rotation_wait_minutes, 10)
        self.assertEqual(live_cfg.duration_minutes, 20)
        self.assertEqual(live_cfg.start_hour, 19)  # mode="daily" へ戻すとき用に残す
        self.assertEqual(
            live_cfg.games,
            [
                "ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console",
                "robots", "gnurobots",
                "twenty48", "minesweeper", "sokoban", "connect4", "astroterm", "chess-tui",
                "pokete", "wumpus", "awkaster", "astra", "hanjuku-speedrun", "toire-go",
            ],
        )
        self.assertTrue(live_cfg.daily_each_game)
        self.assertTrue(live_cfg.randomize_start)
        self.assertEqual(live_cfg.target_matches, 3)

    def test_browser_game_is_not_playable_when_browser_preflight_fails(self):
        root = Path(__file__).resolve().parents[1]
        live_g = config.load_global(root, root / "config/docich.soren-live.toml")
        cfg = load_retro_corner_config(live_g)
        cfg = replace(cfg, games=["toire-go"])
        manager = RetroCornerManager(live_g, config=cfg)
        with patch(
            "docich.adapters.browser.validate_browser_preflight",
            side_effect=RuntimeError("missing browser"),
        ):
            self.assertEqual(manager._playable_games(), [])

    def test_browser_game_requires_input_and_screenshot_binaries(self):
        root = Path(__file__).resolve().parents[1]
        live_g = config.load_global(root, root / "config/docich.soren-live.toml")
        cfg = load_retro_corner_config(live_g)
        cfg = replace(cfg, games=["toire-go"])
        manager = RetroCornerManager(live_g, config=cfg)
        with patch("docich.adapters.browser.validate_browser_preflight", lambda *_: None), \
                patch.object(
                    RetroCornerManager, "_executable_exists",
                    staticmethod(lambda path: path != "xdotool"),
                ):
            self.assertEqual(manager._playable_games(), [])


class TestRetroCornerSelection(unittest.TestCase):
    def test_selection_is_deterministic_per_local_date(self):
        games = ["robots", "ninvaders", "nsnake"]
        day = date(2026, 9, 6)
        expected = games[day.toordinal() % len(games)]
        self.assertEqual(select_game(games, day), expected)
        self.assertEqual(select_game(games, day), expected)


class TestTargetMatches(unittest.TestCase):
    def test_target_reached_accepts_iso_scorelog_timestamps(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            g = config.load_global(root)
            g = replace(g, state_dir=root / "run")
            (g.state_dir / "scores").mkdir(parents=True)
            (g.state_dir / "scores" / "robots.jsonl").write_text(
                "\n".join([
                    json.dumps({
                        "ts": "2026-09-10T19:00:10+09:00",
                        "game": "robots",
                        "score": 10,
                        "source": "agent",
                    }),
                    json.dumps({
                        "ts": "2026-09-10T19:01:10+09:00",
                        "game": "robots",
                        "score": 20,
                        "source": "agent",
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            mgr = RetroCornerManager(g, config=load_retro_corner_config(g))
            state = {
                "game": "robots",
                "started_at": "2026-09-10T19:00:00+09:00",
                "target_matches": 2,
            }
            self.assertTrue(mgr._target_reached(state))
            state["target_matches"] = 3
            self.assertFalse(mgr._target_reached(state))


class TestRetroCornerRotation(RetroCornerTestBase):
    def _rotation_manager(self):
        games = ["ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console"]
        self.cfg = replace(
            self.cfg,
            games=games,
            mode="rotation",
            duration_minutes=1,
            rotation_period_hours=24.0,
            rotation_wait_minutes=10,
        )
        current = ["sorengame"]
        coordinator = FakeCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
            chat=lambda text: None,
            stream_game=lambda game: None,
        )
        # The selection contract is under test here; game-file/executable
        # validation is covered by the existing production-profile tests.
        mgr._validate_games = lambda names=None: None
        mgr._playable_games = lambda: list(games)
        mgr._other_corner_busy = lambda: None
        mgr._target_reached = lambda state: True
        return mgr, coordinator, games

    def test_interval_is_24_hours_divided_by_registered_games(self):
        mgr, _coordinator, games = self._rotation_manager()
        self.assertEqual(mgr._rotation_interval_seconds(), 24 * 3600 / len(games))

    def test_first_five_slots_are_random_without_repeating_recent_games(self):
        mgr, _coordinator, games = self._rotation_manager()
        seen = []
        interval = timedelta(seconds=mgr._rotation_interval_seconds())
        for slot in range(6):
            self.now_value = datetime(2026, 9, 6, 20, 0, tzinfo=ZoneInfo("Asia/Tokyo")) + slot * interval
            result = mgr.tick()
            self.assertEqual(result.status, "completed")
            seen.append(mgr.status()["game"])

        self.assertEqual(len(set(seen[: len(games)])), len(games))
        # The first game is exactly 24 hours old at slot six and becomes
        # eligible again; games selected later are still cooling down.
        self.assertEqual(seen[-1], seen[0])

    def test_due_rotation_keeps_a_queued_switch_for_next_tick(self):
        mgr, _coordinator, games = self._rotation_manager()
        current = mgr.coordinator.current

        class QueuingCoordinator(FakeCoordinator):
            def __init__(self, current):
                super().__init__(current)
                self.queue_once = True

            def switch(self, game):
                self.calls.append(("switch", game))
                if self.queue_once:
                    self.queue_once = False
                    return SimpleNamespace(
                        status="queued",
                        request_id="queued-request",
                        error_code="queued",
                        detail="queued",
                    )
                self.current[0] = game
                return SimpleNamespace(
                    status="succeeded", request_id="queued-request", error_code=None, detail=None
                )

        coordinator = QueuingCoordinator(current)
        mgr.coordinator = coordinator

        first = mgr.tick()

        self.assertEqual(first.status, "queued")
        self.assertEqual(mgr.status()["status"], "starting")
        self.assertTrue(mgr.status()["switch_request_id"])

        second = mgr.tick()

        self.assertEqual(second.status, "completed")
        self.assertEqual(current[0], "sorengame")
        self.assertEqual(
            [call[0] for call in coordinator.calls],
            ["switch", "switch", "switch"],
        )
        self.assertIn(coordinator.calls[0][1], games)
        self.assertEqual(coordinator.calls[1][1], coordinator.calls[0][1])
        self.assertEqual(coordinator.calls[2][1], "sorengame")

    def test_active_rotation_tick_repairs_agent_without_switching_game(self):
        mgr, coordinator, _games = self._rotation_manager()
        calls = []
        mgr._agent_repair = lambda game: calls.append(game) or True
        mgr._write_state(
            {
                **mgr._default_state(),
                "status": "active",
                "game": "bastet",
                "started_at": self.now_value.isoformat(),
                "ends_at": (self.now_value + timedelta(minutes=1)).isoformat(),
            }
        )

        result = mgr.tick()

        self.assertEqual(result.status, "noop")
        self.assertEqual(result.detail, "already-active")
        self.assertEqual(calls, ["bastet"])
        self.assertEqual(coordinator.calls, [])

    def test_games_selected_within_24_hours_are_not_fallback_candidates(self):
        mgr, _coordinator, games = self._rotation_manager()
        now = self.now_value
        rotation = {
            "games": games,
            "interval_seconds": mgr._rotation_interval_seconds(),
            "anchor_at": now.isoformat(),
            "next_due_at": now.isoformat(),
            "selection_history": [
                {"game": game, "selected_at": now.isoformat()} for game in games
            ],
        }
        state = mgr._default_state()
        state["rotation"] = rotation
        mgr._write_state(state)

        result = mgr.tick()

        self.assertEqual(result.status, "noop")
        self.assertEqual(result.detail, "rotation-no-eligible-game")

    def _enable_fixed_corner(self, section: str, start_hour: int, duration_minutes: int = 30):
        self.g.config_path.write_text(
            self.g.config_path.read_text(encoding="utf-8")
            + f"\n[{section}]\nenabled = true\nstart_hour = {start_hour}\n"
            + f"duration_minutes = {duration_minutes}\ntimezone = \"Asia/Tokyo\"\n",
            encoding="utf-8",
        )

    def test_due_rotation_defers_before_imminent_fixed_slot(self):
        self._enable_fixed_corner("paper_corner", 22)
        mgr, coordinator, _games = self._rotation_manager()
        self.now_value = self.now_value.replace(hour=21, minute=50)

        result = mgr.tick()

        self.assertEqual(result.status, "noop")
        self.assertEqual(result.detail, "rotation-deferred:fixed-slot-imminent:paper_corner")
        self.assertEqual(coordinator.calls, [])

    def test_due_rotation_defers_while_fixed_slot_is_active(self):
        self._enable_fixed_corner("soren91_corner", 18)
        mgr, coordinator, _games = self._rotation_manager()
        self.now_value = self.now_value.replace(hour=18, minute=5)

        result = mgr.tick()

        self.assertEqual(result.status, "noop")
        self.assertEqual(result.detail, "rotation-deferred:fixed-slot-active:soren91_corner")
        self.assertEqual(coordinator.calls, [])

    def test_due_rotation_can_start_when_it_finishes_before_fixed_slot_buffer(self):
        self._enable_fixed_corner("paper_corner", 22)
        mgr, coordinator, _games = self._rotation_manager()
        self.now_value = self.now_value.replace(hour=21, minute=25)

        result = mgr.tick()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls[0][0], "switch")

    def test_duration_less_fixed_corner_is_not_statically_reserved(self):
        # The content-driven PAPER corner has no fixed duration, so no static
        # window can be reserved for it. The rotation starts and the runtime
        # program-slot exclusivity makes the duration-less corner wait instead.
        self.g.config_path.write_text(
            self.g.config_path.read_text(encoding="utf-8")
            + '\n[paper_corner]\nenabled = true\nstart_hour = 22\ntimezone = "Asia/Tokyo"\n',
            encoding="utf-8",
        )
        mgr, coordinator, _games = self._rotation_manager()
        self.now_value = self.now_value.replace(hour=21, minute=50)

        result = mgr.tick()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls[0][0], "switch")

    def test_recovery_required_retries_only_after_canonical_failed_recovery(self):
        from unittest.mock import patch

        class RecoveringCoordinator(FakeCoordinator):
            def __init__(self, current):
                super().__init__(current)
                self.fail_once = True
                self.recover_calls = 0

            def switch(self, game):
                self.calls.append(("switch", game))
                if self.fail_once:
                    self.fail_once = False
                    return SimpleNamespace(
                        status="failed",
                        error_code="recovery_required",
                        detail="canonical stateの復旧が必要です",
                    )
                self.current[0] = game
                return SimpleNamespace(status="succeeded", error_code=None, detail=None)

            def recover(self, **_kwargs):
                self.recover_calls += 1
                return SimpleNamespace(status="succeeded", error_code=None, detail="recovered")

        current = ["sorengame"]
        coordinator = RecoveringCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
        )
        with patch.object(
            mgr.store.canonical,
            "load",
            return_value=({"phase": "failed", "previous": None, "active": None}, False),
        ):
            result = mgr._transition_to("sorengame", "robots")

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(coordinator.recover_calls, 1)
        self.assertEqual(coordinator.calls, [("switch", "robots"), ("switch", "robots")])
        self.assertEqual(current[0], "robots")

    def test_recovery_required_does_not_touch_live_draining(self):
        from unittest.mock import patch

        class FailingCoordinator(FakeCoordinator):
            def __init__(self, current):
                super().__init__(current)
                self.recover_calls = 0

            def switch(self, game):
                self.calls.append(("switch", game))
                return SimpleNamespace(
                    status="failed", error_code="recovery_required", detail="canonical stateの復旧が必要です"
                )

            def recover(self, **_kwargs):
                self.recover_calls += 1
                return SimpleNamespace(status="succeeded")

        coordinator = FailingCoordinator(["sorengame"])
        mgr, _ = self.manager(["sorengame"])
        mgr.coordinator = coordinator
        with patch.object(mgr.store.canonical, "load", return_value=({"phase": "draining"}, False)):
            with self.assertRaises(RetroCornerError):
                mgr._transition_to("sorengame", "robots")
        self.assertEqual(coordinator.recover_calls, 0)
        self.assertEqual(coordinator.calls, [("switch", "robots")])


class TestRetroCornerFailedRecovery(RetroCornerTestBase):
    def test_recover_failed_preserves_rotation_history_and_retries_same_game(self):
        from unittest.mock import patch

        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        mgr._target_reached = lambda state: True
        rotation = {
            "selection_history": [{"game": "robots", "selected_at": self.now_value.isoformat()}],
            "next_due_at": (self.now_value + timedelta(hours=4)).isoformat(),
            "last_result": {"result": "fire", "game": "robots"},
        }
        state = mgr._default_state()
        state.update(
            status="failed",
            game="robots",
            previous_game="sorengame",
            last_error="retro start failed: canonical stateの復旧が必要です (`docich recover`)",
            last_error_code="recovery_required",
            rotation=rotation,
        )
        mgr._write_state(state)
        with patch.object(
            mgr.store.canonical,
            "load",
            return_value=({"phase": "ready"}, False),
        ):
            result = mgr.recover_failed()

        self.assertEqual(result.status, "completed")
        self.assertEqual(
            coordinator.calls,
            [("switch", "robots"), ("switch", "sorengame")],
        )
        finished = mgr.status()
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["rotation"]["selection_history"], rotation["selection_history"])
        self.assertEqual(finished["rotation"]["last_result"]["result"], "recovery-retry")

    def test_recover_failed_keeps_boundary_wait_untouched(self):
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        state = mgr._default_state()
        state.update(
            status="failed",
            game="robots",
            previous_game="sorengame",
            last_error="canonical stateの復旧が必要です",
            last_error_code="recovery_required",
        )
        mgr._write_state(state)
        mgr.store.canonical.load = lambda: ({"phase": "draining"}, False)

        result = mgr.recover_failed()

        self.assertEqual(result.status, "queued")
        self.assertIn("期限前のdrainingには触れません", result.detail)
        self.assertEqual(coordinator.calls, [])
        self.assertEqual(mgr.status()["status"], "failed")


class TestPrelaunchQuiesceFailureTerminalization(RetroCornerTestBase):
    """#1044: a manual start whose switch died in the boundary step.

    The switch kept the outgoing runtime and reported ``quiesce_failed``, so no
    canonical recovery is outstanding and no retry can succeed: replaying it
    would re-enter the same failed round boundary.  ``recover-failed`` therefore
    terminalizes the slot as ``interrupted`` — but only on the receipt's proof.
    """

    def _setup_quiesce_failed(self, *, error_code="quiesce_failed",
                              receipt_error="quiesce_failed",
                              canonical_patch=None, from_game="sorengame",
                              receipt_status="failed", keep_receipt=True):
        # Each sub-case starts from a clean state dir: a leaked canonical
        # phase or receipt would decide the outcome instead of the case.
        shutil.rmtree(self.g.state_dir, ignore_errors=True)
        mgr, coordinator = self.manager(["sorengame"])
        request_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(
            status="failed",
            game="robots",
            previous_game="sorengame",
            rotation_request_id=request_id,
            switch_request_id=request_id,
            started_at=self.now_value.isoformat(),
            completed_at=self.now_value.isoformat(),
            last_error="Soren lifecycleが停止しました: cancelled",
            last_error_code=error_code,
        )
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=2, operation=None,
                         request_id=None, deadline_at=None,
                         active=self._runtime("sorengame", 1))
        mgr.store.canonical.save(canonical)
        accepted = mgr.store.accept_request(request_id, "switch", "robots")
        result = {
            "request_id": request_id, "operation": "switch", "status": "failed",
            "from_game": from_game, "to_game": "robots",
            "generation": accepted.generation, "error_code": receipt_error,
            "detail": "Soren lifecycleが停止しました: cancelled",
        }
        mgr.store.finish_request(request_id, receipt_status, result)
        # The switch restored the outgoing runtime and left no candidate
        # behind, exactly like the real quiesce failure it reproduces.
        canonical, _ = mgr.store.canonical.load()
        canonical.update(
            phase="ready", next_generation=max(accepted.generation + 1, 8),
            operation=None, request_id=None, deadline_at=None,
            active=self._runtime("sorengame", 1), candidate=None,
            previous=None, retiring=[], last_result=result,
        )
        if canonical_patch is not None:
            canonical_patch(canonical)
        mgr.store.canonical.save(canonical)
        if not keep_receipt:
            mgr.store.receipts.load = lambda _rid: None
        return mgr, coordinator, request_id

    @staticmethod
    def _runtime(game, generation):
        names = runtime_names(generation)
        return {
            "game": game, "adapter": "browser", "generation": generation,
            "runtime_id": f"g{generation}-abcdef", "lease_id": str(uuid.uuid4()),
            "game_window": names.game_window, "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-09-23T12:00:00Z",
        }

    def test_quiesce_failed_receipt_is_terminalized_as_interrupted(self):
        mgr, coordinator, _request_id = self._setup_quiesce_failed()

        result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.game, "robots")
        self.assertEqual(result.previous_game, "sorengame")
        self.assertIn("interrupted", result.detail)
        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(state["start_failure_code"], "quiesce_failed")
        self.assertIsNone(state["last_error"])
        self.assertIsNone(state["last_error_code"])
        self.assertNotIn("switch_status", state)
        # the failed timestamp is the moment the slot really ended
        self.assertEqual(state["completed_at"], self.now_value.isoformat())
        # the switch is never replayed: that is the whole point of the path
        self.assertEqual(coordinator.calls, [])

    def test_timeout_receipt_with_missing_corner_code_is_terminalized(self):
        mgr, coordinator, _request_id = self._setup_quiesce_failed(
            error_code=None,
            receipt_error="timeout",
        )

        result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(
            state["end_reason"], "switch-terminal-before-corner-active"
        )
        self.assertEqual(state["start_failure_code"], "timeout")
        self.assertIsNone(state["last_error"])
        self.assertIsNone(state["last_error_code"])
        self.assertEqual(coordinator.calls, [])

    def test_busy_game_switch_writer_leaves_failed_slot_unchanged(self):
        mgr, coordinator, _request_id = self._setup_quiesce_failed()
        before = mgr._read_state()

        with mgr.store.lock(exclusive=True):
            result = mgr.recover_failed()

        self.assertEqual(result.status, "queued")
        self.assertIn("lock", result.detail)
        self.assertEqual(mgr._read_state(), before)
        self.assertEqual(coordinator.calls, [])

    def test_shared_store_lock_covers_canonical_check_through_corner_write(self):
        mgr, coordinator, _request_id = self._setup_quiesce_failed()
        original_write = mgr._write_state
        writer_blocked_at_commit = []

        def write_while_competing(state):
            with self.assertRaises(GameSwitchBusyError):
                with mgr.store.lock(exclusive=True):
                    pass
            writer_blocked_at_commit.append(True)
            original_write(state)

        with patch.object(mgr, "_write_state", side_effect=write_while_competing):
            result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(writer_blocked_at_commit, [True])
        self.assertEqual(mgr._read_state()["status"], "interrupted")
        self.assertEqual(coordinator.calls, [])

    def test_terminalized_slot_is_not_terminalized_twice(self):
        mgr, coordinator, _request_id = self._setup_quiesce_failed()
        mgr.recover_failed()
        completed_at = mgr._read_state()["completed_at"]

        result = mgr.recover_failed()

        self.assertEqual(result.status, "noop")
        self.assertEqual(result.detail, "failed-slot-not-recoverable")
        self.assertEqual(mgr._read_state()["completed_at"], completed_at)
        self.assertEqual(coordinator.calls, [])

    def test_live_draining_is_waited_out_instead_of_terminalized(self):
        def patch(canonical):
            canonical.update(phase="draining", operation="switch",
                             request_id=str(uuid.uuid4()),
                             deadline_at="2026-09-24T00:48:10Z")

        mgr, coordinator, _request_id = self._setup_quiesce_failed(
            canonical_patch=patch)

        result = mgr.recover_failed()

        self.assertEqual(result.status, "queued")
        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(coordinator.calls, [])

    def test_unfinished_switch_parts_keep_the_slot_failed(self):
        cases = {
            "candidate still in flight": (
                lambda c: c.update(phase="starting", operation="switch",
                                   request_id=str(uuid.uuid4()),
                                   candidate=self._runtime("robots", 2)),
                "queued"),
            "previous runtime retained": (
                lambda c: c.update(phase="rolling_back", operation="switch",
                                   request_id=str(uuid.uuid4()),
                                   previous=self._runtime("sorengame", 4)),
                "queued"),
            "retiring runtime pending": (
                lambda c: c.update(retiring=[self._runtime("nethack", 3)]),
                "failed"),
            "canonical recovery outstanding": (
                lambda c: c.update(phase="recovery_required"), "failed"),
        }
        for name, (patch, expected) in cases.items():
            with self.subTest(case=name):
                mgr, coordinator, _rid = self._setup_quiesce_failed(
                    canonical_patch=patch)
                result = mgr.recover_failed()
                self.assertEqual(result.status, expected)
                self.assertEqual(mgr._read_state()["status"], "failed")
                self.assertEqual(coordinator.calls, [])

    def test_canonical_owning_the_target_keeps_the_slot_failed(self):
        mgr, coordinator, _rid = self._setup_quiesce_failed()
        canonical, _missing = mgr.store.canonical.load()
        canonical["active"]["game"] = "robots"
        mgr.store.canonical.save(canonical)

        result = mgr.recover_failed()

        # The receipt says the switch failed, canonical says it owns the
        # target: that disagreement is never resolved by rewriting the corner.
        self.assertEqual(result.status, "failed")
        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(coordinator.calls, [])

    def test_only_the_exact_quiesce_failed_receipt_is_accepted(self):
        cases = {
            "receipt pruned": dict(keep_receipt=False),
            "receipt error code differs": dict(receipt_error="start_failed"),
            "missing corner code does not allow an arbitrary receipt": dict(
                error_code=None, receipt_error="start_failed"
            ),
            "preserved corner code must match timeout receipt": dict(
                error_code="quiesce_failed", receipt_error="timeout"
            ),
            "receipt from_game differs": dict(from_game="nethack"),
            "receipt is not terminal failed": dict(receipt_status="rolled_back"),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                mgr, coordinator, _rid = self._setup_quiesce_failed(**kwargs)
                result = mgr.recover_failed()
                self.assertEqual(result.status, "noop")
                self.assertEqual(mgr._read_state()["status"], "failed")
                self.assertEqual(coordinator.calls, [])


    def test_recover_failed_returns_noop_when_canonical_is_recovery_required(self):
        """#1983: recover_failed() must return 'noop' (not 'failed') when the
        canonical phase is 'recovery_required', so that the
        recover_corner_rotation.sh script proceeds to step 2 (corner-rotation
        recover) which allows rotation-side recovery assessment."""
        mgr, coordinator = self.manager(["sorengame"])
        request_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(
            status="failed",
            game="robots",
            previous_game="sorengame",
            rotation_request_id=request_id,
            switch_request_id=request_id,
            started_at=self.now_value.isoformat(),
            completed_at=self.now_value.isoformat(),
            last_error="canonical stateの復旧が必要です",
            last_error_code="recovery_required",
        )
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(
            phase="ready",
            next_generation=2,
            operation=None,
            request_id=None,
            deadline_at=None,
            active=self._runtime("sorengame", 1),
        )
        mgr.store.canonical.save(canonical)
        # Create a correlated receipt so _restore_failure_candidate returns False
        # and the test actually reaches the recovery_required branch
        accepted = mgr.store.accept_request(request_id, "switch", "robots")
        result = {
            "request_id": request_id, "operation": "switch", "status": "failed",
            "from_game": "sorengame", "to_game": "robots",
            "generation": accepted.generation, "error_code": "recovery_required",
            "detail": "canonical stateの復旧が必要です",
        }
        mgr.store.finish_request(request_id, "failed", result)
        # Now set canonical to recovery_required to test the target branch
        canonical, _ = mgr.store.canonical.load()
        canonical.update(
            phase="recovery_required",
            next_generation=2,
            operation=None,
            request_id=None,
            deadline_at=None,
            active=self._runtime("sorengame", 1),
        )
        mgr.store.canonical.save(canonical)

        result = mgr.recover_failed()

        # Must return "noop" so the script proceeds to step 2
        self.assertEqual(result.status, "noop")
        # Corner-side recovery must be skipped (no coordinator calls)
        self.assertEqual(coordinator.calls, [])
        # State must remain "failed" (latch is not cleared by corner-side)
        self.assertEqual(mgr._read_state()["status"], "failed")


    def test_other_failed_error_codes_keep_the_existing_recovery_path(self):
        mgr, coordinator, _rid = self._setup_quiesce_failed(
            error_code="recovery_required", receipt_error="recovery_required")
        mgr._target_reached = lambda state: True

        result = mgr.recover_failed()

        # recovery_required still replays the same game, exactly as before
        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls,
                         [("switch", "robots"), ("switch", "sorengame")])
        self.assertEqual(mgr.status()["status"], "completed")

    def test_missing_switch_request_id_keeps_the_slot_failed(self):
        mgr, coordinator, _rid = self._setup_quiesce_failed()
        state = mgr._read_state()
        state.pop("switch_request_id", None)
        mgr._write_state(state)

        result = mgr.recover_failed()

        self.assertEqual(result.status, "noop")
        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(coordinator.calls, [])

    def test_the_timer_never_replays_or_terminalizes_the_slot_on_its_own(self):
        # Only the owner-only operator step may settle this slot. An automatic
        # retry would re-enter the same failed round boundary, and an automatic
        # terminalization would clear a latch the operator still has to see.
        mgr, coordinator, _rid = self._setup_quiesce_failed()
        self.assertIsNone(mgr._retry_failed_tick(self.now_value))

        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(coordinator.calls, [])

    def _released_ledger(self, mgr, request_id, *, corner="robots", adapter="game",
                         game="robots", pointer_request=None, audit_resolution="released-unverified",
                         write=True, known=True, released=True, audit=True):
        """Write the durable rotation ledger the settle must re-read (#2352).

        ``pointer_request`` defaults to the request being retired; pass a newer
        one to model the per-corner pointer having moved on while only the
        bounded audit row still proves the original request's release (#2282).
        """
        if not write:
            return None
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

    def test_settle_released_failure_terminalizes_the_exact_released_request(self):
        # #2352: the common rotation released this reservation after proving the
        # shared program slot holds nothing from it. The adapter hook must
        # retire that same request, otherwise run_rotation refuses every later
        # `game` corner with "rotation execution owner mismatch".
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "switch-terminal-before-corner-active")
        self.assertIsNone(state["last_error"])
        self.assertIsNone(state["last_error_code"])
        self.assertNotIn("switch_status", state)
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_accepts_a_text_parent_for_its_concrete_subgame(self):
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        mgr.config = replace(mgr.config, games=["robots", "nsnake"])
        self._released_ledger(
            mgr, request_id, corner="text-game", adapter="text_game", game="text-game",
        )

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="text-game"), True)

        self.assertEqual(mgr._read_state()["status"], "interrupted")
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_refuses_a_text_parent_record_for_a_foreign_subgame(self):
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        before = mgr._read_state()
        mgr.config = replace(mgr.config, games=["nsnake"])
        self._released_ledger(
            mgr, request_id, corner="text-game", adapter="text_game", game="text-game",
        )

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="text-game"), False)

        self.assertEqual(mgr._read_state(), before)
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_accepts_the_timeout_shape_the_switch_reports(self):
        # A draining boundary that dies on the request deadline finishes with
        # error_code "timeout" and a terminal `failed` receipt (#1681).
        mgr, coordinator, request_id = self._setup_quiesce_failed(
            error_code="timeout", receipt_error="timeout")
        self._released_ledger(mgr, request_id)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)
        self.assertEqual(mgr._read_state()["status"], "interrupted")
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_uses_the_audit_row_when_the_pointer_moved_on(self):
        # The per-corner pointer already names the NEXT request; only the
        # bounded audit row still proves the original request's own release.
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id, pointer_request=str(uuid.uuid4()))

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        self.assertEqual(mgr._read_state()["status"], "interrupted")
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_rejects_a_newer_requests_release_record(self):
        # Independent review of #2352: a release record for the NEW Hanjuku
        # request must never clear the OLDER moon-buggy owner. The request that
        # owns the state is the only one that can be retired.
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        newer = str(uuid.uuid4())
        self._released_ledger(mgr, request_id, pointer_request=newer, audit=False)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(newer, corner_id="robots"), False)
        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)

        self.assertEqual(mgr._read_state(), before)
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_refuses_another_released_request(self):
        mgr, coordinator, _rid = self._setup_quiesce_failed()
        before = mgr._read_state()

        self.assertIs(
            mgr.settle_released_failure(str(uuid.uuid4()), corner_id="robots"), False)

        self.assertEqual(mgr._read_state(), before)
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_refuses_a_foreign_adapter_record(self):
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        before = mgr._read_state()
        # The widenings for NetHack (#490) and Meriken (#2480) must not leak
        # back: their release records never retire a retro ``game`` owner.
        for foreign_adapter in ("nethack", "meriken"):
            with self.subTest(adapter=foreign_adapter):
                self._released_ledger(mgr, request_id, adapter=foreign_adapter)

                self.assertIs(
                    mgr.settle_released_failure(request_id, corner_id="robots"), False)

                self.assertEqual(mgr._read_state(), before)
                self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_requires_the_rotation_owner_to_match(self):
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        state = mgr._read_state()
        state["rotation_request_id"] = str(uuid.uuid4())
        mgr._write_state(state)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)

        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_never_touches_a_live_owner(self):
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        state = mgr._read_state()
        # A live owner is never terminalized, whether or not it is active yet.
        state["status"] = "starting"
        mgr._write_state(state)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)

        self.assertEqual(mgr._read_state()["status"], "starting")
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_requires_a_durable_release_record(self):
        cases = {
            "no ledger": dict(write=False),
            "no release row for this request": dict(released=False, audit=False),
            "audit row is not a release": dict(
                released=False, audit_resolution="recovery-required"),
            "corner is not in known_corners": dict(known=False),
            "release row belongs to another game": dict(game="nsnake"),
            "corner is not the game adapter": dict(adapter="paper"),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                mgr, coordinator, request_id = self._setup_quiesce_failed()
                self._released_ledger(mgr, request_id, **kwargs)

                self.assertIs(
                    mgr.settle_released_failure(request_id, corner_id="robots"), False)

                self.assertEqual(mgr._read_state()["status"], "failed")
                self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_keeps_every_unproven_slot_failed(self):
        def in_flight(phase):
            return lambda canonical: canonical.update(
                phase=phase, operation="switch", request_id=str(uuid.uuid4()),
                deadline_at="2026-09-06T21:00:00+09:00")

        cases = {
            "receipt pruned": (dict(keep_receipt=False), False),
            "receipt error code differs": (dict(receipt_error="start_failed"), False),
            "receipt is not terminal failed": (dict(receipt_status="rolled_back"), False),
            "receipt from_game differs": (dict(from_game="nethack"), False),
            "start-side readiness code is not a prelaunch proof": (
                dict(error_code="readiness_timeout", receipt_error="readiness_timeout"),
                False),
            "canonical still owns the target": (
                dict(canonical_patch=lambda canonical: canonical.update(
                    active=self._runtime("robots", 1))), False),
            "canonical keeps a retiring runtime": (
                dict(canonical_patch=lambda canonical: canonical.update(
                    retiring=[self._runtime("robots", 2)])), False),
            # A live switch is waited out and retried instead of a permanent
            # refusal, so its family keeps waiting (#2354 review).
            "canonical is still draining": (
                dict(canonical_patch=in_flight("draining")), None),
            "canonical still has an in-flight switch": (
                dict(canonical_patch=in_flight("quiescing")), None),
        }
        for name, (kwargs, expected) in cases.items():
            with self.subTest(case=name):
                mgr, coordinator, request_id = self._setup_quiesce_failed(**kwargs)
                # The release record is present, so each refusal below is the
                # receipt/canonical/resource proof and not a missing ledger.
                self._released_ledger(mgr, request_id)

                self.assertIs(
                    mgr.settle_released_failure(request_id, corner_id="robots"), expected)

                self.assertEqual(mgr._read_state()["status"], "failed")
                self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_defers_on_a_busy_store_lock(self):
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)

        with mgr.store.lock(exclusive=True):
            settled = mgr.settle_released_failure(request_id, corner_id="robots")

        # A busy writer is transient: wait and retry instead of giving up.
        self.assertIsNone(settled)
        state = mgr._read_state()
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["released_settle_pending"]["request_id"], request_id)
        self.assertEqual(coordinator.calls, [])

    def _stop_request_path(self, mgr):
        return (Path(mgr.g.state_dir) / "corner-stop-requests"
                / Path(mgr.state_path).name)

    def _write_stop_request(self, mgr):
        """Model the durable marker ``stop_manual()`` writes for a starting owner."""

        path = self._stop_request_path(mgr)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(
            json.dumps({"state_file": Path(mgr.state_path).name, "requested_at": 1.0}),
            encoding="utf-8")
        return path

    def test_a_stale_stop_request_would_stop_the_next_owner_before_the_settle(self):
        # Control case for the hazard: while the old failed owner still holds
        # the durable stop request, the next owner's stop check reads it and
        # returns a stop result instead of running.
        from docich.corner_rotation import rotation_stop_requested

        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        self._write_stop_request(mgr)
        state = mgr._read_state()
        state["status"] = "starting"
        mgr._write_state(state)

        self.assertTrue(rotation_stop_requested(mgr.g, mgr.state_path))
        self.assertIsNotNone(mgr._rotation_stop_result())
        # Nothing is consumed while the owner is unproven: the marker stays.
        self.assertTrue(self._stop_request_path(mgr).exists())
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_clears_the_previous_owners_stop_request(self):
        # Sequence: the previous start left a durable stop request -> the
        # rotation released that request -> the settle retires the same request
        # -> the NEXT start must not read the old stop request.
        from docich.corner_rotation import rotation_stop_requested

        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        marker = self._write_stop_request(mgr)

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        self.assertFalse(marker.exists())
        self.assertFalse(rotation_stop_requested(mgr.g, mgr.state_path))
        state = mgr._read_state()
        state["status"] = "starting"
        mgr._write_state(state)
        self.assertIsNone(mgr._rotation_stop_result())
        self.assertEqual(coordinator.calls, [])

    def test_a_new_request_started_after_the_settle_is_not_immediately_stopped(self):
        from docich.corner_rotation import rotation_stop_requested

        mgr, coordinator, old_request = self._setup_quiesce_failed()
        self._released_ledger(mgr, old_request)
        self._write_stop_request(mgr)
        self.assertIs(
            mgr.settle_released_failure(old_request, corner_id="robots"), True)
        # The real switch establishes the new owner in the canonical ledger.
        canonical, _ = mgr.store.canonical.load()
        canonical.update(active=self._runtime("robots", 1))
        mgr.store.canonical.save(canonical)
        mgr._target_reached = lambda state: True

        new_request = str(uuid.uuid4())
        result = mgr.run_rotation(new_request, "robots")

        self.assertEqual(result.status, "completed")
        state = mgr._read_state()
        self.assertEqual(state.get("rotation_request_id"), new_request)
        self.assertNotEqual(state.get("status"), "interrupted")
        self.assertFalse(rotation_stop_requested(mgr.g, mgr.state_path))

    def test_settle_released_failure_keeps_the_stop_request_when_unproven(self):
        # Termination conditions not met: the durable stop request is kept and
        # the failed slot is untouched, so nothing is silently dropped.
        mgr, coordinator, request_id = self._setup_quiesce_failed(
            receipt_error="start_failed")
        self._released_ledger(mgr, request_id)
        marker = self._write_stop_request(mgr)
        before = mgr._read_state()

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), False)

        self.assertTrue(marker.exists())
        self.assertEqual(mgr._read_state(), before)
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_defers_when_the_stop_request_cannot_be_removed(self):
        # #2354 review: a failed removal must never be reported as a settled
        # owner. A real deletion failure (the marker path is a directory) keeps
        # the slot `failed` and answers "retry later" (``None``), so the next
        # game corner is still refused and the settle can be retried.
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        marker = self._stop_request_path(mgr)
        marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        marker.mkdir()

        self.assertIsNone(
            mgr.settle_released_failure(request_id, corner_id="robots"))

        self.assertTrue(marker.is_dir())
        state = mgr._read_state()
        self.assertEqual(state["status"], "failed")
        # The deferral pins the verified release record for the retry.
        self.assertEqual(state["released_settle_pending"]["request_id"], request_id)
        # The un-retired owner keeps refusing the next start.
        with self.assertRaises(RetroCornerError) as caught:
            mgr.run_rotation(str(uuid.uuid4()), "robots")
        self.assertIn("owner mismatch", str(caught.exception))
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_retries_after_a_failed_stop_request_removal(self):
        # First removal fails, the retry (what the next tick's released
        # observation does) must complete and only then retire the owner.
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        marker = self._write_stop_request(mgr)
        original = Path.unlink

        def fail_once(path, *args, **kwargs):
            if path == marker:
                raise OSError("stop request removal failed")
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail_once):
            self.assertIsNone(
                mgr.settle_released_failure(request_id, corner_id="robots"))

        self.assertTrue(marker.exists())
        self.assertEqual(mgr._read_state()["status"], "failed")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        self.assertFalse(marker.exists())
        self.assertEqual(mgr._read_state()["status"], "interrupted")
        self.assertEqual(coordinator.calls, [])

    def test_a_deferred_release_is_pinned_and_survives_audit_eviction(self):
        # #2354 review: the release record of a deferred request can be evicted
        # from the bounded audit while other corners keep failing. The pin in
        # the corner state keeps the retry provable until the owner is retired.
        from docich.corner_rotation import LEDGER_FILE

        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id)
        marker = self._write_stop_request(mgr)
        original = Path.unlink

        def fail_once(path, *args, **kwargs):
            if path == marker:
                raise OSError("stop request removal failed")
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail_once):
            self.assertIsNone(
                mgr.settle_released_failure(request_id, corner_id="robots"))

        pinned = mgr._read_state()["released_settle_pending"]
        self.assertEqual(pinned["request_id"], request_id)
        self.assertEqual(pinned["corner_id"], "robots")
        self.assertEqual(pinned["game"], "robots")

        # The bounded audit rolls over: the per-corner pointer names a newer
        # request and the original request's audit row is gone.
        (Path(mgr.g.state_dir) / LEDGER_FILE).write_text(json.dumps({
            "known_corners": {"robots": {"id": "robots", "adapter": "game",
                                         "game": "robots"}},
            "released_requests": {"robots": {"request_id": str(uuid.uuid4()),
                                             "at": 2.0}},
            "failed_corners": [],
        }), encoding="utf-8")

        self.assertIs(mgr.settle_released_failure(request_id, corner_id="robots"), True)

        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertNotIn("released_settle_pending", state)
        self.assertFalse(marker.exists())
        self.assertEqual(coordinator.calls, [])

    def test_settle_released_failure_ignores_a_pin_for_another_request(self):
        # A pin is evidence for exactly one request; a foreign one must not
        # grant the retirement on its own.
        mgr, coordinator, request_id = self._setup_quiesce_failed()
        self._released_ledger(mgr, request_id, write=False)
        state = mgr._read_state()
        state["released_settle_pending"] = {
            "request_id": str(uuid.uuid4()), "corner_id": "robots",
            "game": "robots", "at": "2026-09-06T20:00:00+09:00",
        }
        mgr._write_state(state)
        before = mgr._read_state()

        self.assertIs(
            mgr.settle_released_failure(request_id, corner_id="robots"), False)

        self.assertEqual(mgr._read_state(), before)
        self.assertEqual(coordinator.calls, [])


class _RestoreSettlingCoordinator(FakeCoordinator):
    """Replay double that commits the canonical + receipt shape of a real
    switch, so the manager's fresh-receipt proof can pass."""

    def __init__(self, current, store, *, fail_with=None):
        super().__init__(current)
        self.store = store
        self.fail_with = fail_with

    def switch(self, game, **_kwargs):
        request_id = _kwargs.get("request_id") or str(uuid.uuid4())
        self.calls.append(("switch", game))
        if self.fail_with is not None:
            return self.fail_with
        from_game = self.current[0]
        payload = dict(_kwargs.get("payload") or {})
        if _kwargs.get("allow_boundary_timeout_extension") is False:
            payload["_allow_boundary_timeout_extension"] = False
        with self.store.transaction() as tx:
            accepted = tx.accept_request(
                request_id, "switch", game, payload,
            )
        generation = accepted.generation
        allocated = self.store.receipts.load(request_id)
        names = runtime_names(generation)
        identity = {
            "game": game,
            "adapter": "browser",
            "generation": generation,
            "runtime_id": allocated["runtime_id"],
            "lease_id": str(uuid.uuid4()),
            "game_window": names.game_window,
            "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-09-23T12:00:00Z",
        }
        result = {
            "request_id": request_id,
            "operation": "switch",
            "status": "succeeded",
            "from_game": from_game,
            "to_game": game,
            "generation": generation,
            "active_runtime": {
                key: identity[key]
                for key in ("game", "runtime_id", "generation", "lease_id")
            },
        }
        canonical, _missing = self.store.canonical.load()
        canonical.update(
            phase="ready", operation=None, request_id=None, deadline_at=None,
            active=identity, candidate=None, previous=None,
            next_generation=generation + 1, last_result=result,
        )
        self.store.canonical.save(canonical)
        self.store.finish_request(request_id, "succeeded", result)
        self.current[0] = game
        return SimpleNamespace(status="succeeded", error_code=None, detail=None)


class TestRestoreFailedRecovery(RetroCornerTestBase):
    """#1868/#1870: a finished corner whose restore switch failed.

    ``recover-failed`` settles the slot from the durable restore receipt:
    Case A commits when canonical already owns the previous game, Case B
    replays the recorded restore exactly once when the rollback still owns the
    corner game.  Unproven evidence keeps the slot failed (fail closed).
    """

    @staticmethod
    def _runtime(game, generation):
        names = runtime_names(generation)
        return {
            "game": game, "adapter": "browser", "generation": generation,
            "runtime_id": f"g{generation}-abcdef", "lease_id": str(uuid.uuid4()),
            "game_window": names.game_window, "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-09-23T12:00:00Z",
        }

    def test_recover_failed_drives_stuck_restoring_to_completion(self):
        """A crash between the durable restoring write and the restore switch
        leaves a BUSY row no automatic path finishes. The fixed operator
        recovery replays the recorded finish instead."""
        mgr, coordinator = self.manager(["robots"])
        rotation_id = str(uuid.uuid4())
        restore_id = str(uuid.uuid4())
        runtime = self._runtime("robots", 1)
        state = mgr._default_state()
        state.update(
            status="restoring",
            game="robots",
            previous_game="sorengame",
            rotation_request_id=rotation_id,
            rotation_runtime_id=runtime["runtime_id"],
            switch_request_id=restore_id,
            started_at=self.now_value.isoformat(),
        )
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=2, operation=None,
                         request_id=None, deadline_at=None, active=runtime)
        mgr.store.canonical.save(canonical)

        result = mgr.recover_failed()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls, [("switch", "sorengame")])
        self.assertEqual(mgr._read_state()["status"], "completed")

    def test_recover_failed_drives_restoring_without_request_binding(self):
        """A restoring row written before request binding existed carries no
        rotation_request_id. Refusing would wedge it forever; the finish is
        replayed fenced by the coordinator's own expected_source check, and
        the row is marked so diagnostics can name the gap."""
        mgr, coordinator = self.manager(["robots"])
        runtime = self._runtime("robots", 1)
        state = mgr._default_state()
        state.update(status="restoring", game="robots", previous_game="sorengame",
                     switch_request_id=str(uuid.uuid4()),
                     started_at=self.now_value.isoformat())
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=2, operation=None,
                         request_id=None, deadline_at=None, active=runtime)
        mgr.store.canonical.save(canonical)

        result = mgr.recover_failed()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls, [("switch", "sorengame")])
        latest = mgr._read_state()
        self.assertEqual(latest["status"], "completed")

    def test_recover_failed_restore_drives_stuck_restoring(self):
        """The timer-safe restore hook settles the same parked restoring row
        the operator entry does, so the rotation observer can call it."""
        mgr, coordinator = self.manager(["robots"])
        rotation_id = str(uuid.uuid4())
        restore_id = str(uuid.uuid4())
        runtime = self._runtime("robots", 1)
        state = mgr._default_state()
        state.update(
            status="restoring",
            game="robots",
            previous_game="sorengame",
            rotation_request_id=rotation_id,
            rotation_runtime_id=runtime["runtime_id"],
            switch_request_id=restore_id,
            started_at=self.now_value.isoformat(),
        )
        mgr._write_state(state)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=2, operation=None,
                         request_id=None, deadline_at=None, active=runtime)
        mgr.store.canonical.save(canonical)

        result = mgr.recover_failed_restore()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls, [("switch", "sorengame")])
        self.assertEqual(mgr._read_state()["status"], "completed")

    def test_recover_failed_restore_marks_restoring_refusal(self):
        """A timer-side refusal must not propagate; it records a fixed
        last_error_code for diagnostics and leaves the row restoring."""
        mgr, coordinator = self.manager(["robots"])
        state = mgr._default_state()
        state.update(status="restoring", game="robots", previous_game="sorengame",
                     rotation_request_id=str(uuid.uuid4()),
                     started_at=self.now_value.isoformat())
        mgr._write_state(state)

        result = mgr.recover_failed_restore()

        self.assertEqual(result.status, "failed")
        self.assertEqual(coordinator.calls, [])
        latest = mgr._read_state()
        self.assertEqual(latest["status"], "restoring")
        self.assertEqual(latest["last_error_code"], "restoring-request-unverified")

    def _setup_restore_failed(
        self, *, receipt_status="rolled_back", result_patch=None,
        receipt_patch=None, canonical_patch=None, error_code="timeout",
    ):
        mgr, _coordinator = self.manager(["robots"])
        rotation_id = str(uuid.uuid4())
        restore_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(
            status="failed",
            game="robots",
            previous_game="sorengame",
            rotation_request_id=rotation_id,
            switch_request_id=restore_id,
            started_at=self.now_value.isoformat(),
            completed_at=self.now_value.isoformat(),
            last_error=(
                "robots->sorengame restore に失敗しました: "
                "Soren lifecycle call のdeadlineを超過しました"
            ),
            last_error_code=error_code,
            target_matches=3,
        )
        mgr._write_state(state)

        canonical = mgr.store.initialize()
        rollback_generation = 2
        active = self._runtime("robots", rollback_generation)
        canonical.update(
            phase="ready", next_generation=rollback_generation + 1,
            operation=None, request_id=None, deadline_at=None,
            active=active, candidate=None, previous=None, retiring=[],
        )
        mgr.store.canonical.save(canonical)
        accepted = mgr.store.accept_request(restore_id, "switch", "sorengame")
        result = {
            "request_id": restore_id, "operation": "switch",
            "status": receipt_status, "from_game": "robots",
            "to_game": "sorengame", "generation": accepted.generation,
            "error_code": error_code,
        }
        if receipt_status == "rolled_back":
            result["restored_generation"] = rollback_generation
        elif receipt_status == "failed":
            result.update(failure_phase="round_boundary", retained_active=dict(active),
                          boundary_cancelled=True)
        elif receipt_status == "succeeded":
            allocated = mgr.store.receipts.load(restore_id)
            identity = self._runtime("sorengame", accepted.generation)
            identity["runtime_id"] = allocated["runtime_id"]
            result.pop("error_code", None)
            result["active_runtime"] = {
                key: identity[key]
                for key in ("game", "runtime_id", "generation", "lease_id")
            }
            active = identity
        if result_patch is not None:
            result_patch(result)
        canonical, _ = mgr.store.canonical.load()
        canonical.update(
            phase="ready",
            next_generation=max(accepted.generation + 1, rollback_generation + 1),
            operation=None, request_id=None, deadline_at=None,
            active=active, candidate=None, previous=None, retiring=[],
            last_result=result,
        )
        if canonical_patch is not None:
            canonical_patch(canonical, result)
        mgr.store.canonical.save(canonical)
        mgr.store.finish_request(restore_id, receipt_status, result)
        if receipt_patch is not None:
            patched = mgr.store.receipts.load(restore_id)
            receipt_patch(patched)
            mgr.store.receipts.save(patched)
        return mgr, restore_id

    def test_case_a_commits_interrupted_from_the_rolled_back_receipt(self):
        mgr, restore_id = self._setup_restore_failed(
            canonical_patch=lambda canonical, _result: canonical.update(
                active=self._runtime("sorengame", 3), next_generation=4,
            )
        )
        before = mgr._read_state()

        result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.game, "robots")
        self.assertEqual(result.previous_game, "sorengame")
        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["completed_at"], before["completed_at"])
        self.assertEqual(state["last_error"], before["last_error"])
        self.assertEqual(state["last_error_code"], "timeout")
        self.assertEqual(state["switch_request_id"], restore_id)
        self.assertNotIn("end_reason", state)
        # A second run is a no-op: the slot is already terminal.
        again = mgr.recover_failed()
        self.assertEqual(again.status, "noop")

    def test_case_a_requires_the_restored_generation_proof(self):
        mgr, _restore_id = self._setup_restore_failed(
            canonical_patch=lambda canonical, _result: canonical.update(
                active=self._runtime("sorengame", 1),
            )
        )

        result = mgr.recover_failed()

        self.assertEqual(result.status, "noop")
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_case_b_replays_the_recorded_restore_once_and_commits(self):
        mgr, _restore_id = self._setup_restore_failed()
        before = mgr._read_state()
        settling = _RestoreSettlingCoordinator(["robots"], mgr.store)
        mgr.coordinator = settling

        result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(settling.calls, [("switch", "sorengame")])
        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["completed_at"], before["completed_at"])
        self.assertEqual(state["last_error"], before["last_error"])
        canonical, _ = mgr.store.canonical.load()
        self.assertEqual(canonical["active"]["game"], "sorengame")

    def _setup_adopted(self, *, adoption_patch=None, receipt_status="failed"):
        """Failed restore whose Soren candidate was later adopted as active."""
        def result_patch(result):
            result["error_code"] = "rollback_failed"
            result["cleanup_pending"] = True
            # Production's failed receipt never recorded its source game.
            result["from_game"] = None

        def canonical_patch(canonical, result):
            generation = result["generation"]
            names = runtime_names(generation)
            active = {
                "game": "sorengame", "adapter": "soren", "generation": generation,
                "runtime_id": f"g{generation}-abcdef", "lease_id": str(uuid.uuid4()),
                "game_window": names.game_window, "agent_window": names.agent_window,
                "adapter_session": names.adapter_session,
                "started_at": "2026-09-23T12:00:00Z",
            }
            adoption = {
                "request_id": "", "operation": "recover", "status": "succeeded",
                "from_game": "robots", "to_game": "sorengame", "generation": generation,
                "active_runtime": {k: active[k] for k in
                                   ("game", "runtime_id", "generation", "lease_id")},
                "error_code": None,
            }
            if adoption_patch is not None:
                adoption_patch(adoption, active, canonical)
            canonical.update(active=active, last_result=adoption,
                             next_generation=max(generation + 1, canonical["next_generation"]))

        mgr, restore_id = self._setup_restore_failed(
            receipt_status=receipt_status, error_code="rollback_failed",
            result_patch=result_patch, canonical_patch=canonical_patch)
        # The real failure kept a pending cleanup in the (now immutable) receipt.
        mgr.coordinator = _RestoreSettlingCoordinator(["robots"], mgr.store)
        return mgr, restore_id

    def test_adopted_candidate_settles_the_failed_restore_without_replay(self):
        mgr, _restore_id = self._setup_adopted()
        before = mgr._read_state()
        result = mgr.recover_failed()
        self.assertEqual(result.status, "succeeded", result)
        self.assertEqual(mgr.coordinator.calls, [])  # nothing is replayed or restarted
        state = mgr._read_state()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["completed_at"], before["completed_at"])
        canonical, _ = mgr.store.canonical.load()
        self.assertEqual(canonical["active"]["game"], "sorengame")

    def test_adoption_proof_must_match_this_restore_exactly(self):
        def other_generation(adoption, _active, _canonical):
            adoption["generation"] += 1

        def other_target(adoption, _active, _canonical):
            adoption["to_game"] = "another"

        def other_runtime(adoption, _active, _canonical):
            adoption["active_runtime"]["lease_id"] = str(uuid.uuid4())

        def ordinary_result(adoption, _active, _canonical):
            adoption["operation"] = "switch"

        def named_request(adoption, _active, _canonical):
            adoption["request_id"] = str(uuid.uuid4())

        def not_clean(_adoption, _active, canonical):
            canonical["retiring"] = [self._runtime("robots", 9)]
            canonical["next_generation"] = 99

        for patch in (other_generation, other_target, other_runtime,
                      ordinary_result, named_request, not_clean):
            with self.subTest(patch=patch.__name__):
                mgr, _restore_id = self._setup_adopted(adoption_patch=patch)
                self.assertIsNone(mgr._settle_adopted_restore(mgr._read_state()))
                self.assertEqual(mgr._read_state()["status"], "failed")

    def test_unrecorded_source_is_accepted_only_for_the_adoption_path(self):
        mgr, _restore_id = self._setup_adopted()
        state = mgr._read_state()
        self.assertIsNone(mgr._restore_failed_receipt(state, late_cleanup_proved=True))
        self.assertIsNotNone(mgr._restore_failed_receipt(
            state, late_cleanup_proved=True, allow_unrecorded_source=True))

    def test_only_a_failed_receipt_is_settled_by_adoption(self):
        mgr, _restore_id = self._setup_adopted(receipt_status="rolled_back")
        self.assertIsNone(mgr._settle_adopted_restore(mgr._read_state()))
        self.assertEqual(mgr._read_state()["status"], "failed")

    def test_failed_receipt_rollback_is_also_replayed_once(self):
        mgr, _restore_id = self._setup_restore_failed(receipt_status="failed")
        settling = _RestoreSettlingCoordinator(["robots"], mgr.store)
        mgr.coordinator = settling

        result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(settling.calls, [("switch", "sorengame")])
        self.assertEqual(mgr._read_state()["status"], "interrupted")

    def test_case_b_replay_failure_keeps_the_slot_failed(self):
        mgr, _restore_id = self._setup_restore_failed()
        before = mgr._read_state()
        settling = _RestoreSettlingCoordinator(
            ["robots"], mgr.store,
            fail_with=SimpleNamespace(
                status="failed", error_code="timeout", detail="boundary timeout"
            ),
        )
        mgr.coordinator = settling

        result = mgr.recover_failed()

        self.assertEqual(result.status, "failed")
        self.assertEqual(settling.calls, [("switch", "sorengame")])
        state = mgr._read_state()
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["completed_at"], before["completed_at"])
        self.assertEqual(state["last_error"], before["last_error"])

    def test_succeeded_restore_receipt_settles_the_crash_window(self):
        mgr, _restore_id = self._setup_restore_failed(receipt_status="succeeded")

        result = mgr.recover_failed()

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(mgr._read_state()["status"], "interrupted")

    def test_unproven_evidence_never_replays_the_restore(self):
        cases = {
            "cleanup pending": dict(
                result_patch=lambda r: r.update(cleanup_pending=True)
            ),
            "receipt error differs": dict(
                result_patch=lambda r: r.update(error_code="quiesce_failed")
            ),
            "receipt target differs": dict(
                receipt_patch=lambda r: r.update(target="robots")
            ),
            "receipt request differs": dict(
                result_patch=lambda r: r.update(request_id=str(uuid.uuid4()))
            ),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                mgr, _restore_id = self._setup_restore_failed(**kwargs)
                settling = _RestoreSettlingCoordinator(["robots"], mgr.store)
                mgr.coordinator = settling

                result = mgr.recover_failed()

                self.assertEqual(result.status, "noop")
                self.assertEqual(settling.calls, [])
                self.assertEqual(mgr._read_state()["status"], "failed")

    def test_draining_and_pending_cleanup_keep_the_slot_queued(self):
        cases = {
            "draining": dict(
                canonical_patch=lambda canonical, _result: canonical.update(
                    phase="draining", operation="switch",
                    request_id=str(uuid.uuid4()),
                    deadline_at="2026-09-24T00:48:10Z",
                )
            ),
            "cleanup pending": dict(
                canonical_patch=lambda canonical, result: canonical.update(
                    last_result={**result, "cleanup_pending": True}
                )
            ),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                mgr, _restore_id = self._setup_restore_failed(**kwargs)
                settling = _RestoreSettlingCoordinator(["robots"], mgr.store)
                mgr.coordinator = settling

                result = mgr.recover_failed()

                self.assertEqual(result.status, "queued")
                self.assertEqual(settling.calls, [])
                self.assertEqual(mgr._read_state()["status"], "failed")

    def test_the_timer_never_settles_or_replays_the_restore_failed_slot(self):
        mgr, _restore_id = self._setup_restore_failed()
        settling = _RestoreSettlingCoordinator(["robots"], mgr.store)
        mgr.coordinator = settling

        self.assertIsNone(mgr._retry_failed_tick(self.now_value))

        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(settling.calls, [])


class TestRestoreRecoveryBoundaries(RetroCornerTestBase):
    """Real coordinator/fake adapters exercise replay ownership and crashes."""

    _runtime = staticmethod(TestRestoreFailedRecovery._runtime)
    _setup_restore_failed = TestRestoreFailedRecovery._setup_restore_failed

    def _real(self, mgr):
        from docich import game_switch
        from test_coordinator import FakeAdapterFactory

        factory = FakeAdapterFactory({g: {"name": "browser"} for g in
                                     ("robots", "nethack", "sorengame", "hanjuku-hero")})
        real = game_switch.GameSwitchCoordinator(
            mgr.store, factory, quiesce_verify_timeout_s=0.3,
            poll_interval_s=0.01, default_timeout_s=5,
            step_timeouts=game_switch.StepTimeouts(
                preflight_s=1, stop_agent_s=1, start_s=1,
                agent_start_s=1, cleanup_s=1, probe_s=0.5),
        )
        active = mgr.store.canonical.load()[0]["active"]
        adapter = factory(game_switch.RuntimeSpec.from_runtime(mgr.g.state_dir, active))
        adapter.runtime.materialized = True
        adapter.runtime.alive = True
        adapter.runtime.agent_started = True
        adapter.runtime.agent_lease = active["lease_id"]
        return real, factory

    def test_non_hanjuku_source_fence_protects_a_rival_runtime(self):
        from docich.game_switch import ERROR_SOURCE_FENCE_LOST

        mgr, _original = self._setup_restore_failed()
        real, factory = self._real(mgr)
        replies = []

        original_replay = mgr._replay_restore_failed
        def replay_after_rival(state, **kwargs):
            self.assertEqual(real.switch("nethack").status, "succeeded")
            return original_replay(state, **kwargs)
        def capture_switch(target, **kwargs):
            result = real.switch(target, **kwargs)
            replies.append(result)
            return result
        mgr._replay_restore_failed = replay_after_rival
        mgr.coordinator = SimpleNamespace(switch=capture_switch)
        result = mgr.recover_failed()
        self.assertEqual(result.status, "failed")
        self.assertEqual(replies[0].error_code, ERROR_SOURCE_FENCE_LOST)
        self.assertEqual(mgr.store.canonical.load()[0]["active"]["game"], "nethack")
        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertFalse(any(a.runtime.cleaned for (g, _), a in factory.adapters.items()
                             if g == "nethack"))

    def test_fifo_retry_claims_the_same_persisted_replay_id(self):
        mgr, original = self._setup_restore_failed()
        real, _factory = self._real(mgr)
        mgr.coordinator = real
        blocker = str(uuid.uuid4())
        with mgr.store.transaction() as tx:
            tx.enqueue_request(blocker, "switch", "robots")
        self.assertEqual(mgr.recover_failed().status, "queued")
        state = mgr._read_state()
        replay_id = state["restore_recovery"]["request_id"]
        receipt = mgr.store.receipts.load(replay_id)
        self.assertNotEqual(replay_id, original)
        self.assertEqual([r["request_id"] for r in mgr.store.receipts.queued()],
                         [blocker, replay_id])
        self.assertEqual(mgr.recover_failed().status, "queued")
        self.assertEqual(mgr.store.receipts.load(replay_id)["hard_deadline_at"],
                         receipt["hard_deadline_at"])
        self.assertEqual(len(mgr.store.receipts.queued()), 2)
        self.assertEqual(real.switch("robots", request_id=blocker).status, "succeeded")
        self.assertEqual(mgr.recover_failed().status, "succeeded")
        self.assertEqual(mgr._read_state()["restore_recovery"]["request_id"], replay_id)
        self.assertEqual(mgr._read_state()["switch_request_id"], original)
        self.assertEqual(mgr.store.receipts.queued(), [])

    def test_crash_before_dispatch_reuses_id_payload_and_deadline(self):
        mgr, original = self._setup_restore_failed()
        real, _factory = self._real(mgr)
        seen = []

        def crash_before_dispatch(target, **kwargs):
            seen.append(kwargs)
            self.assertEqual(mgr._read_state()["restore_recovery"]["request_id"], kwargs["request_id"])
            self.assertEqual(mgr.store.receipts.load(kwargs["request_id"])["status"], "queued")
            raise RuntimeError("driver disappeared before dispatch")

        mgr.coordinator = SimpleNamespace(switch=crash_before_dispatch)
        self.assertEqual(mgr.recover_failed().status, "failed")
        replay_id = seen[0]["request_id"]
        deadline = mgr.store.receipts.load(replay_id)["hard_deadline_at"]
        restarted, _ = self.manager(["robots"])
        restarted.coordinator = real
        self.assertEqual(restarted.recover_failed().status, "succeeded")
        state = restarted._read_state()
        self.assertEqual(state["restore_recovery"]["request_id"], replay_id)
        self.assertEqual(state["switch_request_id"], original)
        self.assertEqual(mgr.store.receipts.load(replay_id)["hard_deadline_at"], deadline)

    def test_crash_after_commit_reconciles_without_another_switch(self):
        mgr, original = self._setup_restore_failed()
        real, _factory = self._real(mgr)
        calls = []

        def crash_after_commit(target, **kwargs):
            calls.append(kwargs)
            self.assertEqual(real.switch(target, **kwargs).status, "succeeded")
            raise RuntimeError("driver disappeared after commit")

        mgr.coordinator = SimpleNamespace(switch=crash_after_commit)
        self.assertEqual(mgr.recover_failed().status, "failed")
        self.assertEqual(mgr.recover_failed().status, "succeeded")
        self.assertEqual(len(calls), 1)
        self.assertEqual(mgr._read_state()["switch_request_id"], original)

    def test_hanjuku_real_rollback_uses_current_verified_lease(self):
        mgr, _original = self._setup_restore_failed()
        (self.root / "config/games/hanjuku-hero.toml").write_text(
            '[game]\nname="hanjuku-hero"\ntitle="Hanjuku"\nadapter="browser"\n[hanjuku]\nscript_bot=true\n'
        )
        canonical, _ = mgr.store.canonical.load()
        canonical["active"]["game"] = "hanjuku-hero"
        mgr.store.canonical.save(canonical)
        old = {k: canonical["active"][k] for k in ("game", "runtime_id", "generation", "lease_id")}
        real, factory = self._real(mgr)
        factory.behaviors["sorengame"]["preflight_error"] = RuntimeError("target not ready")
        failed_id = str(uuid.uuid4())
        failed = real.switch("sorengame", request_id=failed_id, payload={"expected_source": old})
        self.assertEqual(failed.status, "rolled_back")
        current = mgr.store.canonical.load()[0]["active"]
        self.assertNotEqual(current["lease_id"], old["lease_id"])
        state = mgr._read_state()
        state.update(game="hanjuku-hero", bot_identity=old, bot_runtime_id=old["runtime_id"],
                     switch_request_id=failed_id, last_error_code=failed.error_code)
        mgr._write_state(state)
        del factory.behaviors["sorengame"]["preflight_error"]
        mgr.coordinator = real
        self.assertEqual(mgr.recover_failed().status, "succeeded")
        record = mgr._read_state()["restore_recovery"]
        self.assertEqual(record["expected_source"]["lease_id"], current["lease_id"])
        self.assertNotEqual(record["expected_source"]["lease_id"], old["lease_id"])

    def test_fresh_replay_cleanup_pending_never_terminalizes(self):
        from test_coordinator import FailAfter

        mgr, _original = self._setup_restore_failed()
        real, factory = self._real(mgr)
        names = runtime_names(2)
        live_tmux = SimpleNamespace(
            window_target_exists=lambda target, strict=False: target in {
                names.game_window, names.agent_window},
            session_target_exists=lambda target, strict=False: target == names.adapter_session,
        )
        real._probe_tmux = lambda: live_tmux
        factory.behaviors["robots"]["cleanup_error"] = FailAfter(RuntimeError("cleanup pending"))
        replies = []

        def capture(target, **kwargs):
            result = real.switch(target, **kwargs)
            replies.append(result)
            return result

        mgr.coordinator = SimpleNamespace(switch=capture)
        self.assertEqual(mgr.recover_failed().status, "queued")
        self.assertTrue(replies[0].cleanup_pending)
        self.assertTrue(mgr.store.canonical.load()[0]["retiring"])
        self.assertEqual(mgr._read_state()["status"], "failed")
        self.assertEqual(mgr.recover_failed().status, "queued")
        self.assertEqual(len(replies), 1)
        del factory.behaviors["robots"]["cleanup_error"]
        self.assertEqual(real.recover().status, "succeeded")
        self.assertEqual(mgr.store.canonical.load()[0]["retiring"], [])
        self.assertEqual(mgr.recover_failed().status, "succeeded")
        self.assertEqual(len(replies), 1)

    def test_new_run_of_the_same_game_is_not_a_replay_source(self):
        mgr, _original = self._setup_restore_failed(
            canonical_patch=lambda c, r: c.update(active=self._runtime("robots", 5), next_generation=6)
        )
        real, _factory = self._real(mgr)
        mgr.coordinator = real
        self.assertEqual(mgr.recover_failed().status, "noop")
        self.assertNotIn("restore_recovery", mgr._read_state())
        self.assertEqual(mgr.store.canonical.load()[0]["active"]["generation"], 5)

    def test_case_a_rejects_retiring_and_malformed_terminal_proofs(self):
        cases = {
            "retiring": dict(canonical_patch=lambda c, r: c.update(retiring=[self._runtime("robots", 1)])),
            "zero rollback": dict(result_patch=lambda r: r.update(restored_generation=0)),
            "negative rollback": dict(result_patch=lambda r: r.update(restored_generation=-1)),
            "receipt cleanup zero": dict(result_patch=lambda r: r.update(cleanup_pending=0)),
            "canonical cleanup zero": dict(canonical_patch=lambda c, r: c.update(last_result={**r, "cleanup_pending": 0})),
            "canonical result list": dict(canonical_patch=lambda c, r: c.update(last_result=[])),
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                extra = kwargs.get("canonical_patch")
                def landed(c, r):
                    c.update(active=self._runtime("sorengame", 4), next_generation=5)
                    if extra is not None:
                        extra(c, r)
                mgr, _original = self._setup_restore_failed(
                    result_patch=kwargs.get("result_patch"), canonical_patch=landed
                )
                self.assertNotEqual(mgr.recover_failed().status, "succeeded")
                self.assertEqual(mgr._read_state()["status"], "failed")
                self.assertEqual(mgr.coordinator.calls, [])

    def test_timer_cannot_use_legacy_phrase_to_settle_or_replay_restore(self):
        for landed in (False, True):
            for code in ("timeout", "recovery_required", None):
                with self.subTest(landed=landed, code=code):
                    def patch_canonical(c, r):
                        if landed:
                            c.update(active=self._runtime("sorengame", 4), next_generation=5)
                    mgr, _original = self._setup_restore_failed(
                        error_code=code, canonical_patch=patch_canonical
                    )
                    state = mgr._read_state()
                    state["last_error"] = "restore失敗: canonical stateの復旧が必要です"
                    mgr._write_state(state)
                    self.assertIsNone(mgr._retry_failed_tick(self.now_value))
                    self.assertEqual(mgr._read_state()["status"], "failed")
                    self.assertEqual(mgr.coordinator.calls, [])

    def test_recovery_payload_tampering_does_not_dispatch(self):
        mgr, _original = self._setup_restore_failed()
        real, _factory = self._real(mgr)
        mgr.coordinator = SimpleNamespace(switch=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
        self.assertEqual(mgr.recover_failed().status, "failed")
        state = mgr._read_state()
        state["restore_recovery"]["expected_source"]["lease_id"] = str(uuid.uuid4())
        mgr._write_state(state)
        calls = []
        mgr.coordinator = SimpleNamespace(switch=lambda *a, **k: calls.append(k))
        self.assertNotEqual(mgr.recover_failed().status, "succeeded")
        self.assertEqual(calls, [])


    def test_accepted_driver_crashes_converge_then_restore(self):
        for phase in ("validating", "preparing", "quiescing", "starting", "probing", "ready"):
            with self.subTest(phase=phase):
                mgr, original = self._setup_restore_failed()
                real, _factory = self._real(mgr)
                mgr.coordinator = real
                def crash(stage, path):
                    if stage == "after_replace" and path == mgr.store.canonical.path:
                        if json.loads(path.read_text())["phase"] == phase:
                            raise RuntimeError("owned driver disappeared")
                real.crash_hook = crash
                if phase == "validating":
                    accept = mgr.store._accept_request_locked
                    def crash_after_accept(*args, **kwargs):
                        accepted = accept(*args, **kwargs)
                        if accepted.status == "accepted":
                            raise RuntimeError("accepted before first fence")
                        return accepted
                    with patch.object(mgr.store, "_accept_request_locked", side_effect=crash_after_accept):
                        self.assertEqual(mgr.recover_failed().status, "failed")
                else:
                    self.assertEqual(mgr.recover_failed().status, "failed")
                self.assertEqual(mgr.store.canonical.load()[0]["phase"], phase)
                replay_id = mgr._read_state()["restore_recovery"]["request_id"]
                real.crash_hook = None
                recovered = mgr.recover_failed()
                self.assertEqual(mgr.store.canonical.load()[0]["phase"], "ready")
                terminal = mgr.store.receipts.load(replay_id)
                self.assertIn(terminal["status"], ("succeeded", "rolled_back"))
                if recovered.status != "succeeded":
                    self.assertEqual(mgr.recover_failed().status, "succeeded")
                self.assertEqual(mgr._read_state()["status"], "interrupted")
                self.assertEqual(mgr._read_state()["switch_request_id"], original)
                self.assertEqual(mgr.store.receipts.queued(), [])

    def test_accept_before_first_fence_crash_never_recovers_a_rival(self):
        mgr, _original = self._setup_restore_failed()
        real, factory = self._real(mgr)
        mgr.coordinator = real
        original_replay = mgr._replay_restore_failed
        def after_rival(state, **kwargs):
            self.assertEqual(real.switch("nethack").status, "succeeded")
            accept = mgr.store._accept_request_locked
            def crash_after_accept(*args, **accept_kwargs):
                accepted = accept(*args, **accept_kwargs)
                if accepted.status == "accepted":
                    raise RuntimeError("accepted before first fence")
                return accepted
            with patch.object(mgr.store, "_accept_request_locked", side_effect=crash_after_accept):
                return original_replay(state, **kwargs)
        mgr._replay_restore_failed = after_rival
        self.assertEqual(mgr.recover_failed().status, "failed")
        self.assertEqual(mgr.store.canonical.load()[0]["phase"], "validating")
        active = mgr.store.canonical.load()[0]["active"]
        rival = factory.adapter("nethack", active["generation"])
        before = list(rival.runtime.events)
        lease = active["lease_id"]
        real.crash_hook = None
        mgr._replay_restore_failed = original_replay
        self.assertEqual(mgr.recover_failed().status, "failed")
        final = mgr.store.canonical.load()[0]
        self.assertEqual(final["phase"], "ready")
        self.assertEqual(final["active"]["lease_id"], lease)
        self.assertEqual(rival.runtime.events, before)
        self.assertEqual(final["last_result"]["error_code"], "source_fence_lost")

    def test_expired_fifo_attempt_allows_a_new_bounded_owned_attempt(self):
        from docich import game_switch

        mgr, _original = self._setup_restore_failed()
        real, _factory = self._real(mgr)
        mgr.coordinator = SimpleNamespace(switch=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
        self.assertEqual(mgr.recover_failed().status, "failed")
        old = mgr._read_state()["restore_recovery"]
        remaining = game_switch._wall_deadline_remaining_s
        mgr.coordinator = real
        with patch.object(game_switch, "_wall_deadline_remaining_s", side_effect=lambda v: -1 if v == old["hard_deadline_at"] else remaining(v)):
            self.assertEqual(mgr.recover_failed().status, "failed")
        self.assertEqual(mgr.store.receipts.load(old["request_id"])["result"]["error_code"], "timeout")
        self.assertEqual(mgr.recover_failed().status, "succeeded")
        new = mgr._read_state()["restore_recovery"]
        self.assertNotEqual(new["request_id"], old["request_id"])
        self.assertEqual(mgr.store.receipts.load(old["request_id"])["hard_deadline_at"], old["hard_deadline_at"])

    def test_missing_or_changed_absolute_cap_never_dispatches(self):
        for mutation in ("missing", "changed"):
            with self.subTest(mutation=mutation):
                mgr, _original = self._setup_restore_failed()
                mgr.coordinator = SimpleNamespace(switch=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
                self.assertEqual(mgr.recover_failed().status, "failed")
                record = mgr._read_state()["restore_recovery"]
                receipt = mgr.store.receipts.load(record["request_id"])
                if mutation == "missing":
                    receipt.pop("hard_deadline_at")
                else:
                    receipt["hard_deadline_at"] = "2099-01-01T00:00:00Z"
                mgr.store.receipts.save(receipt)
                calls = []
                mgr.coordinator = SimpleNamespace(switch=lambda *a, **k: calls.append(k))
                self.assertEqual(mgr.recover_failed().status, "queued")
                self.assertEqual(calls, [])
                self.assertEqual(mgr._read_state()["status"], "failed")

    def test_unproven_restore_cannot_alias_general_timer_or_operator_retry(self):
        for mutation in ("missing", "cleanup zero", "start target alias"):
            for code in ("recovery_required", None):
                with self.subTest(mutation=mutation, code=code):
                    mgr, original = self._setup_restore_failed(
                        error_code=code,
                        canonical_patch=lambda c, r: c.update(active=self._runtime("nethack", 5), next_generation=6),
                    )
                    state = mgr._read_state()
                    state["last_error"] = "restore失敗: canonical stateの復旧が必要です"
                    mgr._write_state(state)
                    if mutation == "missing":
                        mgr.store.receipts._path(original).unlink()
                    else:
                        receipt = mgr.store.receipts.load(original)
                        if mutation == "cleanup zero":
                            receipt["result"]["cleanup_pending"] = 0
                        else:
                            receipt["target"] = "robots"
                        mgr.store.receipts.save(receipt)
                    real, factory = self._real(mgr)
                    mgr.coordinator = real
                    before = mgr.store.canonical.load()[0]
                    self.assertIsNone(mgr._retry_failed_tick(self.now_value))
                    self.assertEqual(mgr.recover_failed().status, "noop")
                    self.assertEqual(mgr._read_state()["status"], "failed")
                    self.assertEqual(mgr.store.canonical.load()[0], before)
                    self.assertFalse(any(a.runtime.cleaned for a in factory.adapters.values()))



class TestTimerRestoreRecoveryEntry(RetroCornerTestBase):
    """The rotation timer may call only the reviewed restore-recovery subset."""

    def test_timer_entry_is_a_noop_for_a_prelaunch_failure(self):
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        request_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(status="failed", game="robots", previous_game="sorengame",
                     rotation_request_id=request_id, switch_request_id=request_id,
                     completed_at=self.now_value.isoformat(), last_error_code="timeout")
        mgr._write_state(state)

        result = mgr.recover_failed_restore()

        # A prelaunch failure is not a restore failure: never terminalize it,
        # never retry the general path and never select or start a game.
        self.assertEqual(result.status, "noop")
        self.assertEqual(coordinator.calls, [])
        self.assertEqual(mgr.status()["status"], "failed")

    def test_timer_entry_never_replays_without_proven_restore_evidence(self):
        current = ["robots"]
        mgr, coordinator = self.manager(current)
        request_id = str(uuid.uuid4())
        restore_id = str(uuid.uuid4())
        state = mgr._default_state()
        state.update(status="failed", game="robots", previous_game="sorengame",
                     rotation_request_id=request_id, switch_request_id=restore_id,
                     started_at=self.now_value.isoformat(),
                     completed_at=self.now_value.isoformat())
        mgr._write_state(state)
        names = runtime_names(1)
        canonical = mgr.store.initialize()
        canonical.update(phase="ready", next_generation=2, active={
            "game": "robots", "adapter": "cli", "generation": 1,
            "runtime_id": "g1-abcdef", "lease_id": str(uuid.uuid4()),
            "game_window": names.game_window, "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "started_at": "2026-09-23T12:00:00Z",
        })
        mgr.store.canonical.save(canonical)

        result = mgr.recover_failed_restore()

        self.assertEqual(result.status, "noop")
        self.assertEqual(coordinator.calls, [])
        self.assertEqual(mgr.status()["status"], "failed")


class TestRetroCornerLifecycle(RetroCornerTestBase):
    def test_start_bounds_game_switch_by_the_saved_slot_deadline(self):
        current = ["sorengame"]

        class TimeoutCoordinator(FakeCoordinator):
            def switch(
                self,
                game,
                *,
                request_id=None,
                timeout_s=None,
                allow_boundary_timeout_extension=True,
            ):
                self.calls.append(
                    (
                        "switch",
                        game,
                        request_id,
                        timeout_s,
                        allow_boundary_timeout_extension,
                    )
                )
                self.current[0] = game
                return SimpleNamespace(
                    status="succeeded",
                    request_id=request_id,
                    error_code=None,
                    detail=None,
                )

        coordinator = TimeoutCoordinator(current)
        mgr, _ = self.manager(current)
        mgr.coordinator = coordinator

        result = mgr.start()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls[0][0:2], ("switch", "robots"))
        self.assertAlmostEqual(coordinator.calls[0][3], 10 * 60)
        self.assertIs(coordinator.calls[0][4], False)
        # Restoring the previous game is a different operation and keeps its
        # existing coordinator timeout contract.
        self.assertEqual(coordinator.calls[1][0:2], ("switch", "sorengame"))
        self.assertIsNone(coordinator.calls[1][3])
        self.assertIs(coordinator.calls[1][4], True)

    def test_queued_start_replay_uses_only_the_remaining_slot_time(self):
        current = ["sorengame"]

        class QueuedTimeoutCoordinator(FakeCoordinator):
            def __init__(self, current):
                super().__init__(current)
                self.queue_once = True

            def switch(
                self,
                game,
                *,
                request_id=None,
                timeout_s=None,
                allow_boundary_timeout_extension=True,
            ):
                self.calls.append(
                    (
                        "switch",
                        game,
                        request_id,
                        timeout_s,
                        allow_boundary_timeout_extension,
                    )
                )
                if game == "robots" and self.queue_once:
                    self.queue_once = False
                    return SimpleNamespace(
                        status="queued",
                        request_id=request_id,
                        error_code="queued",
                        detail="queued",
                    )
                self.current[0] = game
                return SimpleNamespace(
                    status="succeeded",
                    request_id=request_id,
                    error_code=None,
                    detail=None,
                )

        coordinator = QueuedTimeoutCoordinator(current)
        mgr, _ = self.manager(current)
        mgr.coordinator = coordinator

        first = mgr.start()
        self.assertEqual(first.status, "queued")
        self.now_value += timedelta(minutes=55)
        second = mgr.tick()

        self.assertEqual(second.status, "completed")
        self.assertEqual(coordinator.calls[0][0:2], ("switch", "robots"))
        self.assertAlmostEqual(coordinator.calls[0][3], 10 * 60)
        self.assertEqual(coordinator.calls[1][0:2], ("switch", "robots"))
        self.assertAlmostEqual(coordinator.calls[1][3], 5 * 60)
        self.assertIs(coordinator.calls[0][4], False)
        self.assertIs(coordinator.calls[1][4], False)
        self.assertEqual(coordinator.calls[0][2], coordinator.calls[1][2])

    def test_expired_queued_start_is_cancelled_without_a_switch_call(self):
        current = ["sorengame"]

        class AlwaysQueuedCoordinator(FakeCoordinator):
            def switch(self, game, *, request_id=None, timeout_s=None):
                self.calls.append(("switch", game, request_id, timeout_s))
                return SimpleNamespace(
                    status="queued",
                    request_id=request_id,
                    error_code="queued",
                    detail="queued",
                )

        coordinator = AlwaysQueuedCoordinator(current)
        mgr, _ = self.manager(current)
        mgr.coordinator = coordinator

        first = mgr.start()
        self.assertEqual(first.status, "queued")
        state = mgr.status()
        request_id = state["switch_request_id"]
        mgr.store.initialize()
        mgr.store.enqueue_request(request_id, "switch", "robots")

        self.now_value += timedelta(minutes=61)
        second = mgr.tick()

        self.assertEqual(second.status, "interrupted")
        self.assertEqual(len(coordinator.calls), 1)
        self.assertEqual(mgr.status()["end_reason"], "start-deadline-expired")
        receipt = mgr.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["result"]["error_code"], "timeout")

    def _hanjuku_manager(self, current, *, duration_minutes=None):
        """Manager whose corner targets hanjuku-hero (the #3174 gated path)."""
        (self.root / "config/games/hanjuku-hero.toml").write_text(
            '[game]\nname="hanjuku-hero"\ntitle="Hanjuku"\nadapter="retroarch"\n'
            '[retroarch]\nrom="games/roms/hanjuku-hero.sfc"\n'
            '[lifecycle]\nrequire_round_boundary=true\n'
            '[agent]\nenabled=true\n',
            encoding="utf-8",
        )
        self.cfg = replace(
            self.cfg,
            games=["hanjuku-hero"],
            duration_minutes=duration_minutes or self.cfg.duration_minutes,
        )
        mgr, coordinator = self.manager(current)
        return mgr, coordinator

    @staticmethod
    def _hanjuku_success(request_id):
        identity = {
            "game": "hanjuku-hero",
            "runtime_id": "hanjuku-hero-g1-aaaa",
            "generation": 1,
            "lease_id": "lease-1",
        }
        receipt = {
            "request_id": request_id,
            "target": "hanjuku-hero",
            "status": "succeeded",
            "runtime_id": identity["runtime_id"],
            "generation": 1,
            "result": {"status": "succeeded", "active_runtime": identity},
        }
        return SimpleNamespace(
            status="succeeded",
            request_id=request_id,
            error_code=None,
            detail=None,
            receipt=receipt,
        )

    def test_under_budget_hanjuku_start_is_interrupted_before_any_switch_call(self):
        # #3174 plan A admission gate: a hanjuku slot that cannot cover the
        # measured drain+probe budget expires before any request is
        # submitted, so no receipt and no hanjuku-resume claim is left.
        current = ["sorengame"]
        mgr, coordinator = self._hanjuku_manager(current, duration_minutes=5)

        result = mgr.start()

        self.assertEqual(result.status, "interrupted")
        self.assertEqual(coordinator.calls, [])
        state = mgr.status()
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["end_reason"], "start-budget-insufficient")
        self.assertNotIn("switch_request_id", state)
        mgr.store.initialize()
        self.assertEqual(mgr.store.receipts.receipts(), [])

    def test_queued_hanjuku_start_under_budget_is_cancelled_without_a_switch_call(self):
        current = ["sorengame"]

        class AlwaysQueuedCoordinator(FakeCoordinator):
            def switch(self, game, *, request_id=None, timeout_s=None):
                self.calls.append(("switch", game, request_id, timeout_s))
                return SimpleNamespace(
                    status="queued",
                    request_id=request_id,
                    error_code="queued",
                    detail="queued",
                )

        mgr, _ = self._hanjuku_manager(current)
        coordinator = AlwaysQueuedCoordinator(current)
        mgr.coordinator = coordinator

        first = mgr.start()
        self.assertEqual(first.status, "queued")
        state = mgr.status()
        request_id = state["switch_request_id"]
        mgr.store.initialize()
        mgr.store.enqueue_request(request_id, "switch", "hanjuku-hero")

        # 54 minutes in leaves 360s of slot budget, below the 400s admission
        # gate; the still-unclaimed queued request is cancelled instead of
        # running a switch that is guaranteed to time out and roll back.
        self.now_value += timedelta(minutes=54)
        second = mgr.tick()

        self.assertEqual(second.status, "interrupted")
        self.assertEqual(len(coordinator.calls), 1)
        self.assertEqual(
            mgr.status()["end_reason"], "start-budget-insufficient"
        )
        receipt = mgr.store.receipts.load(request_id)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["result"]["error_code"], "timeout")

    def test_queued_hanjuku_start_at_budget_boundary_is_still_admitted(self):
        current = ["sorengame"]
        hanjuku_success = self._hanjuku_success

        class QueuedTimeoutCoordinator(FakeCoordinator):
            def __init__(self, current):
                super().__init__(current)
                self.queue_once = True

            def switch(
                self,
                game,
                *,
                request_id=None,
                timeout_s=None,
                allow_boundary_timeout_extension=True,
                payload=None,
            ):
                self.calls.append(
                    (
                        "switch",
                        game,
                        request_id,
                        timeout_s,
                        allow_boundary_timeout_extension,
                    )
                )
                if game == "hanjuku-hero" and self.queue_once:
                    self.queue_once = False
                    return SimpleNamespace(
                        status="queued",
                        request_id=request_id,
                        error_code="queued",
                        detail="queued",
                    )
                self.current[0] = game
                return hanjuku_success(request_id)

        mgr, _ = self._hanjuku_manager(current)
        coordinator = QueuedTimeoutCoordinator(current)
        mgr.coordinator = coordinator

        first = mgr.start()
        self.assertEqual(first.status, "queued")
        # Exactly 400s of budget remains: drain estimate 360s + probe floor
        # 40s is the inclusive admission threshold, so the replay proceeds.
        self.now_value += timedelta(minutes=53, seconds=20)
        second = mgr.tick()

        self.assertEqual(second.status, "completed")
        self.assertAlmostEqual(coordinator.calls[1][3], 400)

    def test_under_budget_non_hanjuku_start_is_not_gated(self):
        # The admission gate is hanjuku-only: other adapters were not
        # measured and must keep their existing behaviour even on short
        # slots.
        self.cfg = replace(self.cfg, duration_minutes=5)
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)

        result = mgr.start()

        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls[0][0], "switch")

    def test_expired_start_reconciles_exact_succeeded_receipt_without_replay(self):
        current = ["sorengame"]

        class AlwaysQueuedCoordinator(FakeCoordinator):
            def switch(self, game, *, request_id=None, timeout_s=None):
                self.calls.append(("switch", game, request_id, timeout_s))
                return SimpleNamespace(
                    status="queued",
                    request_id=request_id,
                    error_code="queued",
                    detail="queued",
                )

        coordinator = AlwaysQueuedCoordinator(current)
        mgr, _ = self.manager(current)
        mgr.coordinator = coordinator

        first = mgr.start()
        self.assertEqual(first.status, "queued")
        state = mgr.status()
        request_id = state["switch_request_id"]
        mgr.store.initialize()
        accepted = mgr.store.enqueue_request(request_id, "switch", "robots")
        identity = {
            "game": "robots",
            "runtime_id": accepted.receipt["runtime_id"],
            "generation": accepted.receipt["generation"],
            "lease_id": str(uuid.uuid4()),
        }
        result = {
            "request_id": request_id,
            "operation": "switch",
            "status": "succeeded",
            "from_game": "sorengame",
            "to_game": "robots",
            "generation": identity["generation"],
            "active_runtime": identity,
            "error_code": None,
            "detail": None,
        }
        canonical_active = {
            **identity,
            "adapter": "cli",
            "runtime_dir": accepted.receipt["runtime_dir"],
            "game_window": accepted.receipt["game_window"],
            "agent_window": accepted.receipt["agent_window"],
            "adapter_session": accepted.receipt["adapter_session"],
            "started_at": self.now_value.isoformat(),
        }
        with mgr.store.transaction() as _transaction:
            receipt = dict(mgr.store.receipts.load(request_id))
            receipt["status"] = "succeeded"
            receipt["result"] = result
            mgr.store.receipts.save(receipt)
            canonical = mgr.store.canonical.initialize()
            canonical.update(
                phase="ready",
                operation=None,
                request_id=None,
                active=canonical_active,
                candidate=None,
                previous=None,
                retiring=[],
            )
            mgr.store.canonical.save(canonical)
        terminal_receipt = mgr.store.receipts.load(request_id)

        self.now_value += timedelta(minutes=61)
        mgr._wait_and_finish = lambda active: mgr._state_result(active)
        second = mgr.tick()

        self.assertEqual(second.status, "active")
        self.assertEqual(len(coordinator.calls), 1)
        self.assertEqual(mgr.status()["status"], "active")
        self.assertEqual(mgr.store.receipts.load(request_id), terminal_receipt)
        active = mgr.store.canonical.load()[0]["active"]
        self.assertEqual(
            {key: active[key] for key in identity},
            identity,
        )

    def test_expired_start_reconciles_exact_unsuccessful_terminal_receipt(self):
        for terminal_status in ("failed", "rolled_back"):
            with self.subTest(terminal_status=terminal_status):
                current = ["sorengame"]

                class AlwaysQueuedCoordinator(FakeCoordinator):
                    def switch(self, game, *, request_id=None, timeout_s=None):
                        self.calls.append(("switch", game, request_id, timeout_s))
                        return SimpleNamespace(
                            status="queued",
                            request_id=request_id,
                            error_code="queued",
                            detail="queued",
                        )

                coordinator = AlwaysQueuedCoordinator(current)
                mgr, _ = self.manager(current)
                mgr.coordinator = coordinator
                self.assertEqual(mgr.start().status, "queued")
                state = mgr.status()
                request_id = state["switch_request_id"]

                canonical = mgr.store.initialize()
                names = runtime_names(1)
                canonical.update(
                    phase="ready",
                    next_generation=2,
                    operation=None,
                    request_id=None,
                    active={
                        "game": "sorengame",
                        "adapter": "browser",
                        "generation": 1,
                        "runtime_id": "g1-abcdef",
                        "lease_id": str(uuid.uuid4()),
                        "game_window": names.game_window,
                        "agent_window": names.agent_window,
                        "adapter_session": names.adapter_session,
                        "started_at": self.now_value.isoformat(),
                    },
                    candidate=None,
                    previous=None,
                    retiring=[],
                )
                mgr.store.canonical.save(canonical)
                queued = mgr.store.enqueue_request(
                    request_id,
                    "switch",
                    "robots",
                    allow_boundary_timeout_extension=False,
                    hard_deadline_at="2000-01-01T00:00:00Z",
                )
                result = {
                    "request_id": request_id,
                    "operation": "switch",
                    "status": terminal_status,
                    "from_game": "sorengame",
                    "to_game": "robots",
                    "generation": queued.generation,
                    "error_code": "timeout",
                    "detail": "terminal before corner active",
                }
                if terminal_status == "rolled_back":
                    result["restored_generation"] = 1
                mgr.store.finish_request(request_id, terminal_status, result)
                terminal_receipt = mgr.store.receipts.load(request_id)

                self.now_value += timedelta(minutes=61)
                tick = mgr.tick()

                self.assertEqual(tick.status, "interrupted")
                final = mgr.status()
                self.assertEqual(final["status"], "interrupted")
                self.assertEqual(
                    final["end_reason"],
                    "switch-terminal-before-corner-active",
                )
                self.assertEqual(mgr._read_state()["start_failure_code"], "timeout")
                self.assertEqual(
                    mgr.store.receipts.load(request_id), terminal_receipt
                )
                self.assertEqual(len(coordinator.calls), 1)

    def test_restores_previous_game_after_duration(self):
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        result = mgr.start()
        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls, [("switch", "robots"), ("switch", "sorengame")])
        self.assertEqual(current[0], "sorengame")

    def test_idle_before_corner_returns_to_idle(self):
        current = [None]
        mgr, coordinator = self.manager(current)
        result = mgr.start()
        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls, [("start", "robots"), ("stop", None)])
        self.assertIsNone(current[0])
    def test_manual_operator_switch_is_not_overwritten(self):
        current = ["sorengame"]

        def manual_switch(_seconds):
            current[0] = "nethack"

        mgr, coordinator = self.manager(current, sleep=manual_switch)
        result = mgr.start()
        self.assertEqual(result.status, "interrupted")
        self.assertEqual(coordinator.calls, [("switch", "robots")])
        self.assertEqual(current[0], "nethack")

    def test_manual_stop_can_end_corner_during_wait(self):
        current = ["sorengame"]
        holder = {}

        def early_stop(_seconds):
            holder["stop"] = mgr.stop()

        mgr, coordinator = self.manager(current, sleep=early_stop)
        result = mgr.start()
        self.assertEqual(holder["stop"].status, "completed")
        self.assertEqual(result.status, "completed")
        self.assertEqual(coordinator.calls, [("switch", "robots"), ("switch", "sorengame")])

    def test_restore_switch_is_kept_queued_until_a_later_tick(self):
        current = ["sorengame"]

        class QueueRestoreCoordinator(FakeCoordinator):
            def __init__(self, current):
                super().__init__(current)
                self.queue_restore_once = True

            def switch(self, game):
                self.calls.append(("switch", game))
                if game == "sorengame" and self.queue_restore_once:
                    self.queue_restore_once = False
                    return SimpleNamespace(
                        status="queued", error_code="queued", detail="queued"
                    )
                self.current[0] = game
                return SimpleNamespace(status="succeeded", error_code=None, detail=None)

        coordinator = QueueRestoreCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
        )

        first = mgr.start()

        self.assertEqual(first.status, "queued")
        self.assertEqual(mgr.status()["status"], "restoring")
        self.assertTrue(mgr.status()["switch_request_id"])

        second = mgr.tick()

        self.assertEqual(second.status, "completed")
        self.assertEqual(mgr.status()["status"], "completed")
        self.assertEqual(current[0], "sorengame")
        self.assertEqual(
            coordinator.calls,
            [("switch", "robots"), ("switch", "sorengame"), ("switch", "sorengame")],
        )

    def test_tick_outside_start_hour_is_noop(self):
        self.now_value = datetime(2026, 9, 6, 19, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        result = mgr.tick()
        self.assertEqual(result.status, "noop")
        self.assertEqual(coordinator.calls, [])

    def test_outside_window_does_not_prepare_runtime(self):
        self.now_value = datetime(2026, 9, 6, 19, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        current = ["sorengame"]
        prepared = []
        coordinator = FakeCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: prepared.append(True),
        )
        self.assertEqual(mgr.tick().status, "noop")
        self.assertEqual(prepared, [])

    def test_start_prepares_runtime_once(self):
        current = [None]
        prepared = []
        coordinator = FakeCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: prepared.append(True),
        )
        self.assertEqual(mgr.start().status, "completed")
        self.assertEqual(prepared, [True])

    def test_tick_runs_only_once_per_local_date(self):
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        first = mgr.tick()
        second = mgr.tick()
        self.assertEqual(first.status, "completed")
        self.assertEqual(second.status, "noop")
        self.assertEqual(
            coordinator.calls,
            [("switch", "robots"), ("switch", "sorengame")],
        )

    def test_expired_active_state_is_reconciled_on_next_tick(self):
        current = ["robots"]
        mgr, coordinator = self.manager(current)
        mgr._write_state(
            {
                "schema_version": 1,
                "status": "active",
                "date": "2026-09-05",
                "game": "robots",
                "previous_game": "sorengame",
                "started_at": "2026-09-05T20:00:00+09:00",
                "ends_at": "2026-09-05T21:00:00+09:00",
                "completed_at": None,
                "last_error": None,
            }
        )
        self.now_value = datetime(2026, 9, 6, 19, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        result = mgr.tick()
        self.assertEqual(result.status, "noop")
        self.assertEqual(current[0], "sorengame")
        self.assertEqual(coordinator.calls, [("switch", "sorengame")])
        self.assertEqual(mgr.status()["status"], "completed")

    def test_status_state_is_private_json(self):
        current = ["sorengame"]
        mgr, _ = self.manager(current)
        mgr.start()
        state_file = self.g.state_dir / "retro_corner.json"
        data = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["date"], "2026-09-06")
        self.assertEqual(state_file.stat().st_mode & 0o777, 0o600)


class TestUserFacingCommand(unittest.TestCase):
    def test_docich_routes_retro_corner_status(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = tmp_path / "docich.toml"
            cfg.write_text(
                f'[paths]\nstate_dir = "{tmp_path / "run"}"\n[retro_corner]\ngames = ["robots"]\n',
                encoding="utf-8",
            )
            result = subprocess.run(
                [str(repo / "bin/docich"), "--config", str(cfg), "retro-corner", "status", "--json"],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "idle")


class TestSystemdTemplates(unittest.TestCase):
    def test_service_and_timer_contract(self):
        root = Path(__file__).resolve().parents[1]
        service = (root / "scripts/systemd/docich-retro-corner.service").read_text(encoding="utf-8")
        timer = (root / "scripts/systemd/docich-retro-corner.timer").read_text(encoding="utf-8")
        self.assertNotIn("ExecStartPre=", service)
        self.assertIn(
            "ExecStart=__DOCICH_ROOT__/bin/docich --config __DOCICH_ROOT__/config/docich.soren-live.toml corner-rotation tick",
            service,
        )
        self.assertIn("TimeoutStartSec=infinity", service)
        self.assertIn("Environment=DOCICH_NEW_CORNER_ENABLED=1", service)
        self.assertIn(
            "Environment=DOCICH_REPLY_WEB_SEARCH_BACKENDS=primary,arxiv,wikipedia",
            service,
        )
        self.assertNotIn("Environment=DOCICH_ALLOW_REAL_AI=1", service)
        self.assertIn("OnActiveSec=30s", timer)
        self.assertIn("OnBootSec=30s", timer)
        self.assertIn("OnUnitActiveSec=60s", timer)
        self.assertIn("AccuracySec=5s", timer)
        self.assertNotIn("OnCalendar=", timer)
        self.assertIn("Persistent=false", timer)

    def test_canonical_service_and_timer_contract(self):
        root = Path(__file__).resolve().parents[1]
        service = (root / "scripts/systemd/docich-corner-rotation.service").read_text(encoding="utf-8")
        timer = (root / "scripts/systemd/docich-corner-rotation.timer").read_text(encoding="utf-8")
        self.assertIn(
            "ExecStart=__DOCICH_ROOT__/bin/docich --config __DOCICH_ROOT__/config/docich.soren-live.toml corner-rotation tick",
            service,
        )
        self.assertIn("TimeoutStartSec=infinity", service)
        self.assertIn("Environment=DOCICH_NEW_CORNER_ENABLED=1", service)
        self.assertIn(
            "Environment=DOCICH_REPLY_WEB_SEARCH_BACKENDS=primary,arxiv,wikipedia",
            service,
        )
        self.assertNotIn("Environment=DOCICH_ALLOW_REAL_AI=1", service)
        self.assertNotIn("[Install]", service)
        self.assertIn("OnActiveSec=30s", timer)
        self.assertIn("OnBootSec=30s", timer)
        self.assertIn("OnUnitActiveSec=60s", timer)
        self.assertIn("AccuracySec=5s", timer)
        self.assertIn("Persistent=false", timer)
        self.assertIn("Unit=docich-corner-rotation.service", timer)
        self.assertIn("WantedBy=timers.target", timer)
        self.assertNotIn("docich-retro-corner", timer)


if __name__ == "__main__":
    unittest.main()

class TestActualDuration(RetroCornerTestBase):
    def test_transition_delay_does_not_shorten_corner(self):
        from datetime import timedelta
        current = [None]
        sleeps = []
        mgr, coordinator = self.manager(current, sleep=sleeps.append)
        original = coordinator.start
        def delayed(game):
            self.now_value += timedelta(minutes=25)
            return original(game)
        coordinator.start = delayed
        mgr.tick()
        self.assertEqual(sleeps, [3600])

class TestProgramBoundary(RetroCornerTestBase):
    def test_waits_for_new_cycle_and_keeps_full_duration(self):
        from dataclasses import replace
        from datetime import timedelta
        from docich.trading.soren_output import resolve_soren_root
        self.cfg = replace(self.cfg, require_program_boundary=True)
        root=resolve_soren_root(self.g)/'tmp/state'
        root.mkdir(parents=True, exist_ok=True)
        # An in-flight prediction is what the boundary must confirm.
        (root/'prediction_worker.pid').write_text(str(os.getpid()))
        (root/'current_prediction.json').write_text(json.dumps({'prediction_id':'p1','outcome_ids':['o1','o2'],'created_at':1}))
        sleeps=[]
        def sleep(seconds):
            sleeps.append(seconds)
            self.now_value += timedelta(seconds=seconds)
            if seconds == 5:
                (root/'corner_boundary_prediction.json').write_text(json.dumps({'completed_at':self.now_value.timestamp()}))
        mgr,_=self.manager([None],sleep)
        mgr.tick()
        self.assertEqual(sleeps,[5,3600])
        self.assertEqual(mgr.status()['status'],'completed')

    def test_stale_waiting_request_from_previous_day_is_not_fired(self):
        from dataclasses import replace
        from datetime import timedelta
        self.cfg = replace(self.cfg, require_program_boundary=True)
        current = ["sorengame"]
        mgr, coordinator = self.manager(current)
        state = mgr._default_state()
        state.update(status="waiting", date="2026-09-05",
                     requested_at=(self.now_value - timedelta(days=1)).timestamp())
        mgr._write_state(state)
        result = mgr.tick()
        self.assertEqual(result.status, "expired")
        self.assertEqual(result.detail, "stale-request")
        self.assertEqual(coordinator.calls, [])
        self.assertEqual(mgr.status()["status"], "idle")

    def test_restart_during_transition_keeps_original_return_target(self):
        from dataclasses import replace
        self.cfg = replace(self.cfg, require_program_boundary=True)
        current=['robots']
        mgr, coordinator=self.manager(current)
        state=mgr._default_state()
        state.update(status='starting',date='2026-09-06',game='robots',previous_game=None)
        mgr._write_state(state)
        mgr.tick()
        self.assertIn(('stop',None),coordinator.calls)
        self.assertEqual(mgr.status()['status'],'completed')


class TestEndResultChatParts(unittest.TestCase):
    def assert_complete_parts(self, text):
        parts = _end_result_chat_parts(text)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part.encode("utf-8")), 430)
            self.assertFalse(part.startswith("["))
        self.assertEqual("".join(parts), text)
        return parts

    def test_short_and_exact_byte_limit_remain_one_unlabelled_post(self):
        for text in ("今回の挑戦はここまでです。", "a" * 430):
            with self.subTest(text=text):
                self.assertEqual(_end_result_chat_parts(text), [text])
        self.assertEqual(_end_result_chat_parts(""), [])

    def test_one_byte_over_limit_is_split_without_losing_multibyte_characters(self):
        for text in ("a" * 431, "あ" * 144, "🥚" * 108, "城🥚A" * 100):
            with self.subTest(text=text):
                self.assert_complete_parts(text)

    def test_sentence_boundaries_pack_multiple_sentences_before_cutting(self):
        sentence = "どうし将軍のジョンリギ城への出撃が確認されました。"
        parts = self.assert_complete_parts(sentence * 12)
        self.assertTrue(all(part.endswith("。") for part in parts[:-1]))
        self.assertTrue(all(len(part.encode("utf-8")) >= 215 for part in parts[:-1]))

    def test_clause_boundary_is_used_when_one_sentence_exceeds_the_budget(self):
        text = "あ" * 80 + "、" + "い" * 80 + "。"
        parts = self.assert_complete_parts(text)
        self.assertEqual(parts[0], "あ" * 80 + "、")

    def test_owner_style_story_is_not_fragmented_into_five_tiny_posts(self):
        text = (
            "今回の挑戦は、記録上は第1章・3年11月まで進みました。"
            "作戦ではどうし将軍をアルマムーン城へ向かわせる予定でしたが、"
            "実際にはアンディーブ将軍が同じアルマムーン城へ出撃しました。"
            "ジョンリギ城ではバジルとの戦闘に勝っています。"
            "その一方でナキューメラ城の失陥も確認されており、"
            "局地戦の勝利と拠点の失陥が両方記録されていることが今回の反省点です。"
            "ただし、ナキューメラ城の失陥が出撃判断の直接の結果だったかまでは"
            "記録から断定できません。次回は出撃の前後で守備配置と兵力を確認し、"
            "攻撃後も城を維持できる条件を優先します。"
        )
        parts = self.assert_complete_parts(text)
        self.assertGreaterEqual(len(parts), 2)
        self.assertLessEqual(len(parts), 4)
        self.assertNotIn("[1/", "".join(parts))


class TestRetroCornerAnnounce(RetroCornerTestBase):
    def _manager_with_chat(self, current, chat):
        coordinator = FakeCoordinator(current)
        mgr = RetroCornerManager(
            self.g,
            config=self.cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
            chat=chat,
        )
        return mgr, coordinator

    def test_start_posts_intro_then_end_result_summary(self):
        chats = []
        mgr, _ = self._manager_with_chat([None], chats.append)
        self.assertEqual(mgr.start().status, "completed")
        self.assertEqual(len(chats), 2)
        self.assertIn("テキストベースゲームコーナー", chats[0])
        self.assertIn("Robotsをお送りします", chats[0])
        self.assertIn("比較に使える同じゲームの過去戦略記録が見つからない", chats[0])
        self.assertTrue(mgr.status().get("announced"))
        # 終了時は結果まとめが続けて投稿される (ゲーム名＋終了理由＋時間)。
        self.assertIn("Robotsは", chats[1])
        self.assertIn("予定時間になりましたので終了しました", chats[1])
        self.assertIn("約1分間お楽しみいただきました", chats[1])
        self.assertTrue(mgr.status().get("end_announced"))

    def test_hanjuku_announcement_is_not_text_based_game_corner(self):
        chats = []
        mgr, _ = self._manager_with_chat([None], chats.append)
        with (
            patch.object(mgr, "_scripted_hanjuku", lambda _state: False),
            patch("docich.retro_corner.corner_intro", return_value="半熟英雄をお送りします。"),
            patch("docich.retro_corner.describe_strategy_change", return_value=""),
        ):
            mgr._announce_start_locked({"game": "hanjuku-hero"})
        self.assertTrue(chats[0].startswith("半熟英雄コーナーです。"), chats)
        self.assertNotIn("テキストベースゲームコーナー", chats[0])

    def test_browser_game_announcement_uses_browser_heading_and_public_url(self):
        (self.root / "config" / "games" / "toire-go.toml").write_text(
            """
[game]
name = "toire-go"
title = "トイレへGO"
adapter = "browser"
[browser]
url = "https://toire-7684c.web.app/1and2/main.html"
[corner]
intro = "トイレへGOをお送りします。"
""",
            encoding="utf-8",
        )
        chats = []
        mgr, _ = self._manager_with_chat([None], chats.append)
        mgr._announce_start_locked({"game": "toire-go"})
        self.assertTrue(chats[0].startswith("ブラウザゲームコーナーです。"), chats)
        self.assertNotIn("テキストベースゲームコーナー", chats[0])
        self.assertIn("トイレへGOをお送りします。", chats[0])
        self.assertIn("ゲームURL: https://toire-7684c.web.app/1and2/main.html", chats[0])

    def test_strategy_announcement_uses_game_scoped_history_and_all_value_types(self):
        from docich.resolver import strategy_history_dir, strategy_path
        from docich.resolver.robots import DEFAULT_STRATEGY

        previous = dict(DEFAULT_STRATEGY)
        previous["w_collision"] = 10.0
        previous["teleport_when_trapped"] = True
        current = dict(previous)
        current["w_collision"] = 20.0
        current["teleport_when_trapped"] = False

        current_path = strategy_path(self.g.state_dir, "robots")
        current_path.parent.mkdir(parents=True, exist_ok=True)
        current_path.write_text(json.dumps(current), encoding="utf-8")

        history_root = current_path.parent / "history"
        history_root.mkdir(parents=True, exist_ok=True)
        # Legacy unscoped and another game's newer entry must not be treated
        # as the previous Robots strategy.
        (history_root / "20990101.json").write_text(json.dumps(current), encoding="utf-8")
        other_game = strategy_history_dir(self.g.state_dir, "bastet")
        other_game.mkdir(parents=True, exist_ok=True)
        (other_game / "20990102.json").write_text(json.dumps(current), encoding="utf-8")
        own_history = strategy_history_dir(self.g.state_dir, "robots")
        own_history.mkdir(parents=True, exist_ok=True)
        (own_history / "20260101.json").write_text(json.dumps(previous), encoding="utf-8")

        message = describe_strategy_change(self.g.state_dir, "robots")
        self.assertIn("w_collision 10.0→20.0", message)
        self.assertIn("teleport_when_trapped 有効→無効", message)
        self.assertNotIn("前回と同じ戦略", message)

    def test_unscoped_legacy_history_never_claims_same_strategy(self):
        from docich.resolver import strategy_path
        from docich.resolver.robots import DEFAULT_STRATEGY

        current_path = strategy_path(self.g.state_dir, "robots")
        current_path.parent.mkdir(parents=True, exist_ok=True)
        current_path.write_text(json.dumps(DEFAULT_STRATEGY), encoding="utf-8")
        legacy_history = current_path.parent / "history"
        legacy_history.mkdir(parents=True, exist_ok=True)
        (legacy_history / "20990101.json").write_text(
            json.dumps(DEFAULT_STRATEGY), encoding="utf-8"
        )

        message = describe_strategy_change(self.g.state_dir, "robots")
        self.assertIn("比較に使える同じゲームの過去戦略記録が見つからない", message)
        self.assertNotIn("前回と同じ戦略", message)

    def test_same_strategy_message_requires_matching_game_history(self):
        from docich.resolver import strategy_history_dir, strategy_path
        from docich.resolver.robots import DEFAULT_STRATEGY

        current_path = strategy_path(self.g.state_dir, "robots")
        current_path.parent.mkdir(parents=True, exist_ok=True)
        current_path.write_text(json.dumps(DEFAULT_STRATEGY), encoding="utf-8")
        own_history = strategy_history_dir(self.g.state_dir, "robots")
        own_history.mkdir(parents=True, exist_ok=True)
        (own_history / "20260101.json").write_text(
            json.dumps(DEFAULT_STRATEGY), encoding="utf-8"
        )

        self.assertEqual(
            describe_strategy_change(self.g.state_dir, "robots"),
            "前回と同じ戦略でお送りします。",
        )

    def test_announce_failure_does_not_fail_corner(self):
        def boom(text):
            raise RuntimeError("sink down")

        mgr, _ = self._manager_with_chat([None], boom)
        self.assertEqual(mgr.start().status, "completed")
        state = mgr.status()
        self.assertNotIn("announced", state)
        self.assertIn("announce_error", state)

    def test_second_announce_is_skipped(self):
        chats = []
        mgr, _ = self._manager_with_chat([None], chats.append)
        mgr.start()
        self.assertEqual(len(chats), 2)
        mgr._locked_announce_again = None
        with mgr._locked():
            state = mgr._read_state()
            mgr._announce_start_locked(state)
            mgr._announce_end_result_locked(state, self.now_value)
        self.assertEqual(len(chats), 2)

    def test_end_announce_failure_does_not_fail_corner(self):
        chats = []

        def flaky(text):
            if chats:  # 2投稿目の結果まとめだけ失敗させる
                raise RuntimeError("chat down")
            chats.append(text)

        mgr, _ = self._manager_with_chat([None], flaky)
        self.assertEqual(mgr.start().status, "completed")
        state = mgr.status()
        self.assertEqual(state.get("status"), "completed")
        self.assertTrue(state.get("end_announced"))
        self.assertIn("end_announce_error", state)

    def test_split_end_announce_failure_keeps_corner_completed_and_stops_later_parts(self):
        attempts = []

        def flaky(text):
            attempts.append(text)
            # intro is attempt 1; fail the second result passage.
            if len(attempts) == 3:
                raise RuntimeError("chat down")

        mgr, _ = self._manager_with_chat([None], flaky)
        text = "城の獲得と出撃の結果を振り返ります。" * 40
        expected_parts = _end_result_chat_parts(text)
        self.assertGreater(len(expected_parts), 1)
        with patch.object(mgr, "_end_result_text", return_value=text):
            self.assertEqual(mgr.start().status, "completed")
        state = mgr.status()
        self.assertTrue(state.get("end_announced"))
        self.assertIn("end_announce_error", state)
        self.assertEqual(len(attempts), 3)  # intro, first part, failed second part
        self.assertEqual(attempts[1], expected_parts[0])
        self.assertEqual(attempts[2], expected_parts[1])
        self.assertFalse(attempts[1].startswith("["))

    def test_end_result_labels_cover_every_reason(self):
        mgr, _ = self._manager_with_chat([None], lambda text: None)
        cases = {
            None: "予定時間になりましたので終了しました",
            "game_over": "ゲームオーバーになりました",
            "screen_stalled": "画面停止で終了しました",
            "input_stalled": "入力停滞で終了しました",
            "battle_stalemate": "戦況が膠着したため打ち切りました",
            "manual_saved_stop": "セーブして終了しました",
            "manual_forced_stop": "セーブ失敗で強制終了しました",
            # 起動前の切替失敗は予定終了や game over と区別する (#1044)。
            "switch-terminal-before-corner-active": "開始前の切り替えが失敗したため開始できませんでした",
            # 未知コードは内部語彙を出さず既定文面に落とす。
            "invented-reason": "終了しました",
        }
        for reason, clause in cases.items():
            state: dict = {"game": "robots"}
            if reason is not None:
                state["end_reason"] = reason
            text = mgr._end_result_text(state, self.now_value)
            self.assertTrue(text.startswith("Robotsは"), reason)
            self.assertIn(clause, text, reason)

    def test_hanjuku_end_result_uses_grounded_story_and_actual_end_reason(self):
        from docich.naming import runtime_directory

        mgr, _ = self._manager_with_chat([None], lambda text: None)
        identity = {
            "game": "hanjuku-hero",
            "runtime_id": "g1-abcdef",
            "generation": 1,
            "lease_id": "lease-hanjuku-test",
        }
        runtime_dir = runtime_directory(self.g.state_dir, identity["runtime_id"])
        runtime_dir.mkdir(parents=True, exist_ok=True)
        rows = [
            {"event": "decision", "decision": "month_seen", "month": "2-7", "chapter": 3},
            {"event": "decision", "decision": "order_start",
             "general": "どうし", "target": "ジョンリギ", "chapter": 3},
            {"event": "decision", "decision": "order_launched",
             "general": "どうし", "target": "ジョンリギ", "chapter": 3},
            {"event": "decision", "decision": "battle_result",
             "enemy": "クイーン", "castle": "けっかい", "outcome": "win", "chapter": 3},
            {"event": "decision", "decision": "castle_owned_observed",
             "resulting_event": "captured:ジョンリギ", "chapter": 3},
        ]
        (runtime_dir / "hanjuku_decisions.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8",
        )
        (runtime_dir / "hanjuku_run.json").write_text(
            json.dumps({**identity, "schema": 1, "battles_finished": 7}),
            encoding="utf-8",
        )
        state: dict = {
            "game": "hanjuku-hero",
            "bot_identity": identity,
            "end_reason": "manual_forced_stop",
        }
        result = mgr._end_result_text(state, self.now_value)
        self.assertIn("今回は強制終了となり、記録上は第3章・2年7月まで進みました。", result)
        self.assertIn("ジョンリギ城への進出を狙い", result)
        self.assertIn("けっかい城ではクイーンとの戦闘に勝っています。", result)
        self.assertNotIn("戦闘7回", result)
        self.assertNotIn("1城の獲得記録", result)
        self.assertNotIn("将軍の解雇", result)
        self.assertTrue(result.endswith("セーブ失敗による強制終了で、今回の挑戦はここまでです。"))
        state["end_reason"] = "game_over"
        self.assertTrue(
            mgr._end_result_text(state, self.now_value).endswith(
                "タイトル画面への復帰を確認し、今回の挑戦はここまでです。"
            )
        )
        state["end_reason"] = "switch-terminal-before-corner-active"
        self.assertTrue(
            mgr._end_result_text(state, self.now_value).endswith(
                "開始前の切り替えが失敗したため、今日は挑戦できませんでした。"
            )
        )
        # 記録が読めない場合は generic 文面 (ゲーム名＋理由) へフォールバック。
        fallback = mgr._end_result_text(
            {"game": "hanjuku-hero", "end_reason": "game_over"}, self.now_value
        )
        self.assertIn("タイトル画面への復帰を確認しました", fallback)

    def test_hanjuku_story_posts_every_part_through_the_closing_once(self):
        from docich.hanjuku_commentary import summarize_recap
        from docich.naming import runtime_directory

        chats = []
        mgr, _ = self._manager_with_chat([None], chats.append)
        identity = {
            "game": "hanjuku-hero", "runtime_id": "g1-abcdef",
            "generation": 1, "lease_id": "lease-hanjuku-test",
        }
        runtime_dir = runtime_directory(self.g.state_dir, identity["runtime_id"])
        runtime_dir.mkdir(parents=True, exist_ok=True)
        rows = [
            {"decision": "order_start", "general": "どうし", "target": "ジョンリギ", "chapter": 2, "at": 100},
            {"decision": "order_launched", "general": "どうし", "target": "ジョンリギ", "chapter": 2, "at": 110},
            {"decision": "battle_result", "enemy": "クイーン", "castle": "けっかい", "outcome": "win", "chapter": 2, "at": 120},
            {"decision": "castle_lost_observed", "castle": "ココット", "chapter": 2, "at": 190},
            {"decision": "month_seen", "month": "2-7", "chapter": 2, "at": 195},
        ]
        (runtime_dir / "hanjuku_decisions.jsonl").write_text(
            "".join(json.dumps({"event": "decision", **row}, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        run = {
            **identity, "schema": 1, "battles_finished": 42,
            "terminal_reason": "game_over",
        }
        (runtime_dir / "hanjuku_run.json").write_text(json.dumps(run), encoding="utf-8")
        state = {"game": "hanjuku-hero", "bot_identity": identity, "end_reason": "game_over"}
        expected = summarize_recap(runtime_dir, run)[1]
        self.assertGreater(len(expected.encode("utf-8")), 430)

        mgr._announce_end_result_locked(state, self.now_value)
        self.assertGreater(len(chats), 1)
        self.assertLessEqual(len(chats), 4)
        self.assertTrue(all(len(part.encode("utf-8")) <= 430 for part in chats))
        self.assertTrue(all(not part.startswith("[") for part in chats))
        self.assertEqual("".join(chats), expected)
        self.assertNotIn("戦闘42回", "".join(chats))
        self.assertIn("終了直前にココット城を喪失したことが確認されており", "".join(chats))
        self.assertTrue(chats[-1].endswith("タイトル画面への復帰を確認し、今回の挑戦はここまでです。"))
        self.assertTrue(state.get("end_announced"))
        self.assertNotIn("end_announce_error", state)

        before = list(chats)
        mgr._announce_end_result_locked(state, self.now_value)
        self.assertEqual(chats, before)


class TestHanjukuTerminalDelivery(RetroCornerTestBase):
    def test_corner_finishes_after_retry_exhaustion_with_durable_pending_handoff(self):
        from contextlib import nullcontext
        import time
        from docich import hanjuku_narration
        from docich.naming import runtime_directory

        identity = {
            "game": "hanjuku-hero", "runtime_id": "g17-a1b2c3",
            "generation": 17, "lease_id": "lease-terminal-retry",
        }
        mgr, _ = self.manager(["hanjuku-hero"], sleep=lambda _seconds: None)
        mgr.store.canonical.load = lambda: ({"active": identity}, 0)
        mgr._rotation_stop_result = lambda: None
        mgr._locked = lambda: nullcontext()
        mgr._read_state = lambda: {"status": "active", "game": "hanjuku-hero"}
        mgr._write_state = lambda _state: None
        finished = []
        mgr._finish_locked = lambda state, completed_at: (
            finished.append(state) or SimpleNamespace(status="completed")
        )

        runtime_dir = runtime_directory(self.g.state_dir, identity["runtime_id"])
        runtime_dir.mkdir(parents=True, exist_ok=True)
        recap = {
            "schema": 1, "seq": 1, "at": time.time(), "key": "game_over_recap",
            "text": "タイトル画面への復帰までの記録です。", "terminal_recap": True,
            **identity,
        }
        (runtime_dir / "hanjuku_commentary.jsonl").write_text(
            json.dumps(recap, ensure_ascii=False) + "\n", encoding="utf-8"
        )

        delivered = []
        outcomes = iter(["delivery_failed", "delivery_failed", "delivery_failed"])

        def deliver(_g, _runtime_dir, item, _speaker, _enqueue, _max_age, *,
                    terminal=False, before_publish=None):
            self.assertTrue(terminal)
            self.assertIsNotNone(before_publish)
            before_publish()
            delivered.append((item["text"], hanjuku_narration._terminal_delivery_key(identity)))
            return next(outcomes)

        observed = []

        class Adapter:
            def observe(self):
                observed.append(True)
                return SimpleNamespace(meta={"hanjuku": {"terminal_reason": "game_over"}})

        game = SimpleNamespace(raw={"hanjuku": {"narration": {"enabled": True}}})
        with (
            patch("docich.adapters.make_adapter", return_value=Adapter()),
            patch("docich.agent.fence.shared_section", side_effect=lambda _path, operation: operation()),
            patch("docich.retro_corner.load_game", return_value=game),
            patch.object(hanjuku_narration, "_deliver", side_effect=deliver),
            patch.object(hanjuku_narration.time, "sleep", lambda _seconds: None),
            patch("docich.hanjuku_predictions.tick", return_value=None),
            patch("docich.hanjuku_run.event", return_value=None),
            patch("docich.hanjuku_run.runtime_identity", return_value=identity),
            patch("docich.hanjuku_run.terminal", return_value={
                "terminal_reason": "game_over", "terminal_evidence": "title-return",
                "generation": identity["generation"],
            }),
            patch("docich.hanjuku_chart_review.review", return_value={}),
        ):
            result = mgr._wait_hanjuku({"bot_identity": identity, "bot_runtime_id": identity["runtime_id"]})

        self.assertEqual(result.status, "completed")
        self.assertEqual(len(observed), 1)
        self.assertEqual(len(delivered), 3)
        self.assertEqual(len({key for _text, key in delivered}), 1)
        self.assertEqual(len(finished), 1)
        self.assertTrue(hanjuku_narration.terminal_delivery_pending(runtime_dir, identity))
        narration_state = json.loads((runtime_dir / "hanjuku_narration.json").read_text())
        delivery_key = hanjuku_narration._terminal_delivery_key(identity)
        self.assertEqual(narration_state[hanjuku_narration.TERMINAL_DELIVERIES_KEY][delivery_key], "pending")

    def test_disabled_narration_does_not_hold_confirmed_game_over(self):
        from contextlib import nullcontext
        import time
        from docich import hanjuku_narration
        from docich.naming import runtime_directory

        identity = {
            "game": "hanjuku-hero", "runtime_id": "g18-b4c5d6",
            "generation": 18, "lease_id": "lease-disabled-narration",
        }
        mgr, _ = self.manager(["hanjuku-hero"], sleep=lambda _seconds: None)
        mgr.store.canonical.load = lambda: ({"active": identity}, 0)
        mgr._rotation_stop_result = lambda: None
        mgr._locked = lambda: nullcontext()
        mgr._read_state = lambda: {"status": "active", "game": "hanjuku-hero"}
        mgr._write_state = lambda _state: None
        finished = []
        mgr._finish_locked = lambda state, completed_at: (
            finished.append(state) or SimpleNamespace(status="completed")
        )

        runtime_dir = runtime_directory(self.g.state_dir, identity["runtime_id"])
        runtime_dir.mkdir(parents=True, exist_ok=True)
        recap = {
            "schema": 1, "seq": 1, "at": time.time(), "key": "game_over_recap",
            "text": "タイトル画面への復帰までの記録です。", "terminal_recap": True,
            **identity,
        }
        (runtime_dir / "hanjuku_commentary.jsonl").write_text(
            json.dumps(recap, ensure_ascii=False) + "\n", encoding="utf-8"
        )

        observed = []

        class Adapter:
            def observe(self):
                observed.append(True)
                return SimpleNamespace(meta={"hanjuku": {"terminal_reason": "game_over"}})

        game = SimpleNamespace(raw={"hanjuku": {"narration": {"enabled": False}}})
        with (
            patch("docich.adapters.make_adapter", return_value=Adapter()),
            patch("docich.agent.fence.shared_section", side_effect=lambda _path, operation: operation()),
            patch("docich.retro_corner.load_game", return_value=game),
            patch("docich.hanjuku_predictions.tick", return_value=None),
            patch("docich.hanjuku_run.event", return_value=None),
            patch("docich.hanjuku_run.runtime_identity", return_value=identity),
            patch("docich.hanjuku_run.terminal", return_value={
                "terminal_reason": "game_over", "terminal_evidence": "title-return",
                "generation": identity["generation"],
            }),
            patch("docich.hanjuku_chart_review.review", return_value={}),
        ):
            result = mgr._wait_hanjuku({"bot_identity": identity, "bot_runtime_id": identity["runtime_id"]})

        self.assertEqual(result.status, "completed")
        self.assertEqual(len(observed), 1)
        self.assertEqual(len(finished), 1)
        narration_state = json.loads((runtime_dir / "hanjuku_narration.json").read_text())
        delivery_key = hanjuku_narration._terminal_delivery_key(identity)
        self.assertEqual(
            narration_state[hanjuku_narration.TERMINAL_DELIVERIES_KEY][delivery_key],
            "disabled",
        )
        queued = []
        with (
            patch("docich.trading.soren_output.resolve_soren_root", return_value=self.g.repo_root),
            patch("docich.webui._enqueue_audio_text", side_effect=lambda *a, **k: queued.append((a, k))),
        ):
            self.assertTrue(hanjuku_narration.retry_pending_terminal_deliveries(self.g))
        self.assertEqual(queued, [])


class TestRetroCornerTickGuard(RetroCornerTestBase):
    def test_duplicate_tick_is_noop(self):
        import fcntl

        mgr, coordinator = self.manager(["sorengame"])
        mgr.tick_guard_path.parent.mkdir(parents=True, exist_ok=True)
        held = mgr.tick_guard_path.open("a+")
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            result = mgr.tick()
        finally:
            fcntl.flock(held.fileno(), fcntl.LOCK_UN)
            held.close()
        self.assertEqual(result.status, "noop")
        self.assertEqual(result.detail, "already-running")
        self.assertEqual(coordinator.calls, [])

    def test_expired_when_program_busy_past_deadline(self):
        import fcntl
        from dataclasses import replace
        from docich.trading.soren_output import resolve_soren_root

        self.cfg = replace(self.cfg, require_program_boundary=True)
        root = resolve_soren_root(self.g) / 'tmp' / 'state'
        root.mkdir(parents=True, exist_ok=True)
        other = self.root / 'other_corner.json'
        other.write_text(json.dumps({'status': 'active'}), encoding='utf-8')
        (root / 'docich_program_active.json').write_text(
            json.dumps({'owner_state': str(other)}), encoding='utf-8')
        held = (root / 'docich_program.lock').open('a')
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            mgr, _ = self.manager(["sorengame"])
            result = mgr.tick()
        finally:
            fcntl.flock(held.fileno(), fcntl.LOCK_UN)
            held.close()
        #  fixture 時刻 (2026-09-06) の当日末は実時刻より過去のため即時 expired。
        self.assertEqual(result.status, "expired")


class TestRetroCornerImproveSpawn(RetroCornerTestBase):
    def _manager_with_improve_agents(self, current, agents):
        from dataclasses import replace
        cfg = replace(self.cfg, improve_agents=agents)
        coordinator = FakeCoordinator(current)
        return RetroCornerManager(
            self.g,
            config=cfg,
            coordinator=coordinator,
            now=lambda: self.now_value,
            sleep=lambda seconds: None,
            active_game_reader=lambda: current[0],
            ensure_runtime=lambda: None,
            chat=lambda text: None,
        )

    def test_finish_does_not_spawn_improve_or_record_improve_job(self):
        mgr = self._manager_with_improve_agents([None], 'agent-a,agent-b')
        self.assertEqual(mgr.start().status, 'completed')
        state = mgr.status()
        self.assertNotIn('improve_job', state)
        self.assertEqual(state.get('status'), 'completed')
