import importlib.util
import json
import subprocess
import sys
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "lib" / "kick_daemon_state.py"

spec = importlib.util.spec_from_file_location("kick_daemon_state", HELPER)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class KickDaemonStateTests(unittest.TestCase):
    def test_reconnecting_state_becomes_degraded_after_threshold(self):
        state = {
            "state": "reconnecting",
            "state_since": 999.0,
            "provider": "kick",
            "last_error_code": "connect-failed",
            "consecutive_connect_failures": 3,
            "pid": 1234,
        }

        row = module.summarize(Path("/missing-state-file"), 180, now=1200.0)
        self.assertTrue(row.startswith("missing|0|"))

        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "daemon_state.json"
            path.write_text(json.dumps(state), encoding="utf-8")
            row = module.summarize(path, 180, now=1200.0)

        fields = row.split("|")
        self.assertEqual(fields[:5], ["reconnecting", "201", "kick", "connect-failed", "DEGRADED"])
        self.assertEqual(fields[-2:], ["3", "1234"])

    def test_connected_state_is_healthy_and_control_text_is_cleaned(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "daemon_state.json"
            path.write_text(json.dumps({
                "state": "connected",
                "updated_at": "2026-01-01T00:00:00Z",
                "provider": "ki|ck\nname",
                "last_connected_at": "2026-01-01T00:00:00Z",
                "last_message_at": "2026-01-01T00:00:10Z",
            }), encoding="utf-8")
            row = module.summarize(path, 180, now=1767225605.0)

        fields = row.split("|")
        self.assertEqual(fields[0], "connected")
        self.assertEqual(fields[2], "ki ck name")
        self.assertEqual(fields[4], "CONNECTED")
        self.assertNotIn("\n", row)
        self.assertNotIn("\r", row)

    def test_unreadable_state_is_fail_closed_unknown_health(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "daemon_state.json"
            path.write_text("not json", encoding="utf-8")
            row = module.summarize(path, 180, now=1000.0)

        self.assertEqual(row.split("|")[0], "unreadable")
        self.assertEqual(row.split("|")[4], "UNKNOWN")

    def test_cli_prints_summary(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "daemon_state.json"
            path.write_text(json.dumps({"state": "starting"}), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(HELPER), "--file", str(path)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("starting|"), result.stdout)


if __name__ == "__main__":
    unittest.main()
