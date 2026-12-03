"""docich#6112: a failed switch whose `previous` cannot be restored must still
settle.

NetHack refuses to restore a stopped adventure on purpose (the launcher would
create a NEW hero). When a switch from NetHack fails and the rollback records it
as `previous`, `recover` used to retry the impossible restore forever, while
`switch` / `start` / `stop` all refuse a `failed` phase - the whole rotation
stayed down until an operator edited canonical state by hand (2026-12-03).
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.game_switch import GameSwitchCoordinator, GameSwitchStore  # noqa: E402

REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


class _UnrestorableAdapter:
    """A stopped runtime the adapter will never restore (NetHack shape)."""

    # CoordinatorAdapter surface, kept inert so the coordinator accepts it.
    name = "cli"
    agent_enabled = False

    def __init__(self, *, gone=True, restore_refused=True):
        self.gone = gone
        self.restore_refused = restore_refused

    def preflight(self, deadline, cancel):
        return None

    def materialize_runtime(self, deadline, cancel):
        return None

    def readiness(self, deadline, cancel):
        return None

    def alive(self, deadline, cancel):
        return not self.gone

    def cleanup_runtime(self, deadline, cancel):
        return None

    def start_agent(self, deadline, cancel):
        return None

    def stop_agent(self, deadline, cancel):
        return None

    def request_round_boundary(self, deadline, cancel):
        return None

    def cancel_round_boundary(self, deadline, cancel):
        return None

    def can_restore_stopped_runtime(self, deadline, cancel):
        return not self.restore_refused

    def runtime_processes_gone(self, deadline, cancel):
        return self.gone


class UnrestorablePreviousRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = GameSwitchStore(Path(self.temp.name))
        state = self.store.canonical.initialize()
        self.previous = {
            "game": "nethack", "adapter": "cli", "generation": 1449,
            "runtime_id": "g1449-a2894f1b",
            "lease_id": "df2bab67-3caf-42b2-b9d0-ba1c27391c07",
            "game_window": "game-g1449", "agent_window": "agent-g1449",
            "adapter_session": "docich-game-g1449",
            "started_at": "2026-12-03T06:14:14+00:00",
        }
        state.update(
            phase="failed", operation="switch", request_id=REQUEST_ID,
            active=None, candidate=None, previous=self.previous, retiring=[],
            next_generation=1451,
            last_result={"request_id": REQUEST_ID, "operation": "switch",
                         "status": "failed", "from_game": "nethack",
                         "to_game": "sorengame", "generation": 1450,
                         "error_code": "rollback_failed",
                         "detail": "previous runtimeの復旧に失敗しました"},
            last_error={"error_code": "rollback_failed",
                        "detail": "previous runtimeの復旧に失敗しました"},
        )
        self.store.canonical.save(state)

    def _coordinator(self, adapter):
        return GameSwitchCoordinator(self.store, lambda spec: adapter)

    def test_a_refused_restore_of_a_dead_runtime_returns_to_idle(self):
        adapter = _UnrestorableAdapter(gone=True, restore_refused=True)
        result = self._coordinator(adapter).recover(timeout_s=10)

        self.assertEqual(result.status, "succeeded")
        state, missing = self.store.canonical.load()
        self.assertFalse(missing)
        self.assertEqual(state["phase"], "idle")
        self.assertIsNone(state["previous"])
        self.assertEqual(state["next_generation"], 1451)
        released = (state.get("last_result") or {}).get("released_terminal")
        self.assertEqual(released, {
            "game": "nethack", "runtime_id": "g1449-a2894f1b",
            "generation": 1449,
            "lease_id": "df2bab67-3caf-42b2-b9d0-ba1c27391c07",
        })
        self.assertEqual(
            (state.get("last_result") or {}).get("released_reason"),
            "restore-refused-runtime-gone",
        )

    def test_a_refused_restore_keeps_the_previous_while_processes_survive(self):
        adapter = _UnrestorableAdapter(gone=False, restore_refused=True)
        result = self._coordinator(adapter).recover(timeout_s=10)

        # A survivor means the runtime is still live: the normal restore path
        # runs and this recovery must not claim the abandon proof.
        self.assertNotEqual(result.status, "failed")
        state, _missing = self.store.canonical.load()
        self.assertNotEqual((state.get("last_result") or {}).get("released_reason"),
                            "restore-refused-runtime-gone")

    def test_an_unknown_death_proof_keeps_the_previous(self):
        adapter = _UnrestorableAdapter(gone=None, restore_refused=True)
        result = self._coordinator(adapter).recover(timeout_s=10)

        # An inconclusive proof must never release the runtime.
        self.assertNotEqual(result.status, "failed")
        state, _missing = self.store.canonical.load()
        self.assertNotEqual((state.get("last_result") or {}).get("released_reason"),
                            "restore-refused-runtime-gone")

    def test_a_restorable_previous_is_not_abandoned(self):
        adapter = _UnrestorableAdapter(gone=True, restore_refused=False)
        result = self._coordinator(adapter).recover(timeout_s=10)

        # An adapter that CAN restore keeps the normal rollback path.
        self.assertNotEqual(result.status, "failed")
        state, _missing = self.store.canonical.load()
        self.assertNotEqual((state.get("last_result") or {}).get("released_reason"),
                            "restore-refused-runtime-gone")


if __name__ == "__main__":
    unittest.main()