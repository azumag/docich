import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "ops/vm_actions/restart_soren_bridge.sh"


class RestartSorenBridgeTests(unittest.TestCase):
    def test_rejects_arguments(self):
        proc = subprocess.run(["bash", str(HELPER), "--bad"], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)

    def test_refuses_missing_production_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                ["bash", str(HELPER), "--root", tmp],
                capture_output=True, text=True,
            )
        self.assertEqual(proc.returncode, 10, proc.stderr)
        self.assertIn("production Soren root unavailable", proc.stderr)

    def _preflight_root(self, tmp):
        root = Path(tmp) / "soren"
        state_dir = Path(tmp) / "docich-state"
        yield_dir = root / "tmp/state"
        yield_dir.mkdir(parents=True)
        state_dir.mkdir()
        (root / "soviet_local.mjs").write_text("// test fixture\n", encoding="utf-8")
        return root, state_dir, yield_dir / "broadcast_yield.json"

    def _write_game_switch(self, state_dir, game="hanjuku-hero", phase="ready"):
        (state_dir / "game_switch.json").write_text(
            json.dumps({"phase": phase, "active": {"game": game}}),
            encoding="utf-8",
        )

    def _write_yield(self, path, payload):
        path.write_text(json.dumps(payload), encoding="utf-8")

    def _run_preflight(self, root, state_dir):
        return subprocess.run(
            [
                "bash", str(HELPER),
                "--root", str(root),
                "--state-dir", str(state_dir),
                "--preflight-only",
            ],
            capture_output=True, text=True,
        )

    def test_preflight_rejects_missing_or_expired_yield_for_corner_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, state_dir, yield_file = self._preflight_root(tmp)
            self._write_game_switch(state_dir, game="hanjuku-hero")
            cases = [
                ("missing", None),
                ("expired", {"active": True, "corner": "hanjuku-hero",
                              "expires_at": time.time() - 1}),
                ("bool expires", {"active": True, "corner": "hanjuku-hero",
                                   "expires_at": True}),
                ("nan expires", {"active": True, "corner": "hanjuku-hero",
                                  "expires_at": float("nan")}),
                ("missing expires", {"active": True, "corner": "hanjuku-hero"}),
            ]
            for label, payload in cases:
                with self.subTest(label=label):
                    if payload is None:
                        yield_file.unlink(missing_ok=True)
                    else:
                        self._write_yield(yield_file, payload)
                    proc = self._run_preflight(root, state_dir)
                    self.assertEqual(proc.returncode, 19, proc.stderr)
                    self.assertIn("broadcast_yield missing or expired", proc.stderr)

    def test_preflight_accepts_valid_yield_for_corner_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, state_dir, yield_file = self._preflight_root(tmp)
            self._write_game_switch(state_dir, game="hanjuku-hero")
            self._write_yield(yield_file, {
                "active": True,
                "corner": "hanjuku-hero",
                "expires_at": time.time() + 300,
            })
            proc = self._run_preflight(root, state_dir)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_preflight_rejects_lingering_valid_yield_while_sorengame_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, state_dir, yield_file = self._preflight_root(tmp)
            self._write_game_switch(state_dir, game="sorengame")
            self._write_yield(yield_file, {
                "active": True,
                "corner": "hanjuku-hero",
                "expires_at": time.time() + 300,
            })
            proc = self._run_preflight(root, state_dir)
            self.assertEqual(proc.returncode, 19, proc.stderr)
            self.assertIn("stale active broadcast_yield", proc.stderr)

    def test_preflight_accepts_sorengame_without_active_yield(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, state_dir, yield_file = self._preflight_root(tmp)
            self._write_game_switch(state_dir, game="sorengame")
            for label, payload in (
                ("missing", None),
                ("expired", {"active": True, "corner": "hanjuku-hero",
                              "expires_at": time.time() - 1}),
            ):
                with self.subTest(label=label):
                    if payload is None:
                        yield_file.unlink(missing_ok=True)
                    else:
                        self._write_yield(yield_file, payload)
                    proc = self._run_preflight(root, state_dir)
                    self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_preflight_rejects_missing_or_not_ready_game_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, state_dir, _yield_file = self._preflight_root(tmp)
            proc = self._run_preflight(root, state_dir)
            self.assertEqual(proc.returncode, 20, proc.stderr)
            self._write_game_switch(state_dir, game="hanjuku-hero", phase="draining")
            proc = self._run_preflight(root, state_dir)
            self.assertEqual(proc.returncode, 20, proc.stderr)


if __name__ == "__main__":
    unittest.main()
