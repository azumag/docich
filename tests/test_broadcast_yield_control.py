#!/usr/bin/env python3
"""Executable-runtime contract for canonical broadcast_yield_control.sh."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BroadcastYieldControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.canonical = self.base / "canonical"
        self.runtime = self.base / "runtime"
        self.canonical.mkdir()
        (self.runtime / "lib").mkdir(parents=True)
        (self.runtime / "tools").mkdir(parents=True)
        (self.runtime / "bin").mkdir()
        shutil.copy2(ROOT / "broadcast_yield_control.sh", self.canonical / "broadcast_yield_control.sh")
        shutil.copy2(ROOT / "lib/broadcast_yield.sh", self.runtime / "lib/broadcast_yield.sh")
        (self.runtime / "tools/pip_control.mjs").write_text("// runtime adapter test double\n")
        self.executable(
            "runtime/bin/node",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> node_calls.txt\n[ ! -f node_fail ] || exit 1\n",
        )
        self.executable(
            "runtime/twitch_predictions.sh",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> prediction_calls.txt\n[ ! -f prediction_fail ] || exit 1\n",
        )
        self.env = os.environ.copy()
        self.env.pop("BROADCAST_YIELD_STATE_FILE", None)
        self.env.pop("BROADCAST_YIELD_AUDIT_FILE", None)
        self.env.pop("PYTEST_CURRENT_TEST", None)
        self.env["SOREN_ROOT"] = str(self.runtime)
        self.env["PATH"] = str(self.runtime / "bin") + os.pathsep + self.env.get("PATH", "")

    def executable(self, rel, text):
        path = self.base / rel
        path.write_text(text)
        path.chmod(0o755)

    def run_control(self, *args, env_extra=None):
        env = self.env.copy()
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            ["bash", str(self.canonical / "broadcast_yield_control.sh"), *args],
            cwd=self.base,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def state_path(self):
        return self.runtime / "tmp/state/broadcast_yield.json"

    def read_state(self):
        return json.loads(self.state_path().read_text())

    def write_prediction(self):
        path = self.runtime / "tmp/state/current_prediction.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"status": "active"}))
        return path

    def test_activate_and_deactivate_keep_state_in_runtime_and_drive_side_effects(self):
        prediction = self.write_prediction()
        result = self.run_control("activate", "weather", "3600", "show", "256x144@992,560")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.read_state()
        self.assertTrue(state["active"])
        self.assertEqual(state["corner"], "weather")
        self.assertEqual(state["pip_mode"], "show")
        self.assertEqual(state["pip_rect"], "256x144@992,560")
        self.assertGreater(state["expires_at"], int(time.time()))
        self.assertTrue(json.loads(prediction.read_text())["broadcast_suppressed"])
        self.assertEqual((self.runtime / "prediction_calls.txt").read_text(), "cancel\n")
        self.assertEqual((self.runtime / "node_calls.txt").read_text(), "tools/pip_control.mjs ensure\n")
        self.assertFalse((self.canonical / "tmp").exists())

        result = self.run_control("deactivate")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_path().exists())
        self.assertNotIn("broadcast_suppressed", json.loads(prediction.read_text()))
        self.assertEqual((self.runtime / "node_calls.txt").read_text(),
                         "tools/pip_control.mjs ensure\ntools/pip_control.mjs ensure\n")

    def test_activate_records_game_key_when_sixth_arg_given(self):
        # corner id と切替 target（game 名）がずれるコーナー（meriken -> soren91）
        # では、game_switch の drain/stop スキップ照合用に game キーを状態へ載せる。
        result = self.run_control(
            "activate", "meriken", "3600", "show", "256x144@(992,560)", "soren91")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.read_state()
        self.assertTrue(state["active"])
        self.assertEqual(state["corner"], "meriken")
        self.assertEqual(state["game"], "soren91")
        self.assertEqual(state["pip_mode"], "show")
        self.assertEqual(state["pip_rect"], "256x144@(992,560)")

    def test_activate_without_game_arg_leaves_no_game_key(self):
        result = self.run_control("activate", "weather", "60")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("game", self.read_state())

    def test_adapter_failures_do_not_turn_activate_or_deactivate_into_failures(self):
        self.write_prediction()
        (self.runtime / "prediction_fail").touch()
        (self.runtime / "node_fail").touch()
        self.assertEqual(self.run_control("activate", "weather", "60").returncode, 0)
        self.assertEqual(self.run_control("deactivate").returncode, 0)
        self.assertFalse(self.state_path().exists())

    def test_renew_preserves_game_key(self):
        # renew は state 全体を保持して expires_at だけ更新するため、
        # activate で記録した game キーが落ちないこと（drain スキップ照合用）。
        result = self.run_control(
            "activate", "meriken", "60", "show", "256x144@(992,560)", "soren91")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_control("renew", "meriken", "3600")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.read_state()
        self.assertEqual(state["game"], "soren91")
        self.assertEqual(state["pip_rect"], "256x144@(992,560)")

    def test_renew_extends_only_matching_unexpired_state(self):
        result = self.run_control("activate", "weather", "60")
        self.assertEqual(result.returncode, 0, result.stderr)
        before = self.read_state()["expires_at"]
        time.sleep(1)
        result = self.run_control("renew", "weather", "3600")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(self.read_state()["expires_at"], before)
        self.assertEqual((self.runtime / "node_calls.txt").read_text().splitlines(),
                         ["tools/pip_control.mjs ensure"])

    def test_renew_refuses_mismatched_or_expired_state(self):
        self.assertEqual(self.run_control("activate", "weather", "60").returncode, 0)
        mismatched = self.run_control("renew", "other", "3600")
        self.assertEqual(mismatched.returncode, 1)
        self.assertIn("renew refused", mismatched.stderr)
        state = self.read_state()
        state["expires_at"] = int(time.time()) - 1
        self.state_path().write_text(json.dumps(state))
        expired = self.run_control("renew", "weather", "3600")
        self.assertEqual(expired.returncode, 1)
        self.assertIn("renew refused", expired.stderr)

    def test_malformed_prediction_file_is_not_replaced_by_suppression_marker(self):
        prediction = self.runtime / "tmp/state/current_prediction.json"
        prediction.parent.mkdir(parents=True, exist_ok=True)
        prediction.write_text('{"status": "active", broken', encoding="utf-8")
        before = prediction.read_bytes()
        result = self.run_control("activate", "weather", "60")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(prediction.read_bytes(), before)
        audit = self.runtime / "tmp/state/broadcast_yield_audit.jsonl"
        audit_text = audit.read_text(encoding="utf-8") if audit.exists() else ""
        self.assertNotIn("projection_suppressed", audit_text)

    def test_activate_cleans_temporary_state_file_when_replace_fails(self):
        self.state_path().mkdir(parents=True)
        result = self.run_control("activate", "weather", "60")
        self.assertNotEqual(result.returncode, 0)
        names = sorted(p.name for p in self.state_path().parent.iterdir())
        self.assertEqual(names, ["broadcast_yield.json", "broadcast_yield.json.lock"])

    def test_pytest_cannot_change_production_yield_when_runtime_is_production(self):
        self.assertEqual(self.run_control("activate", "weather", "3600").returncode, 0)
        result = self.run_control(
            "deactivate",
            env_extra={
                "PYTEST_CURRENT_TEST": "example (call)",
                "SOREN_PROD_ROOT": str(self.runtime),
            },
        )
        self.assertEqual(result.returncode, 3)
        self.assertTrue(self.state_path().exists())

    def test_missing_runtime_helper_fails_closed(self):
        (self.runtime / "lib/broadcast_yield.sh").unlink()
        result = self.run_control("status")
        self.assertEqual(result.returncode, 78)
        self.assertIn("broadcast yield helper unavailable", result.stderr)

    def test_standalone_copy_without_soren_root_uses_script_directory(self):
        standalone = self.base / "standalone"
        shutil.copytree(self.canonical, standalone)
        (standalone / "lib").mkdir()
        shutil.copy2(ROOT / "lib/broadcast_yield.sh", standalone / "lib/broadcast_yield.sh")
        env = self.env.copy()
        env.pop("SOREN_ROOT", None)
        result = subprocess.run(
            ["bash", str(standalone / "broadcast_yield_control.sh"), "activate", "weather", "60"],
            cwd=self.base,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((standalone / "tmp/state/broadcast_yield.json").exists())

    def test_shell_syntax(self):
        result = subprocess.run(
            ["bash", "-n", str(ROOT / "broadcast_yield_control.sh")],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
