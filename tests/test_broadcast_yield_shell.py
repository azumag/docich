from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib" / "broadcast_yield.sh"


class BroadcastYieldShellTest(unittest.TestCase):
    def run_bash(self, body, state, audit):
        env = os.environ.copy()
        env["BROADCAST_YIELD_STATE_FILE"] = str(state)
        env["BROADCAST_YIELD_AUDIT_FILE"] = str(audit)
        return subprocess.run(
            ["bash", "-c", f"source {LIB} && {body}"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def test_missing_broken_and_invalid_expiry_are_inactive(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            state = root / "state.json"
            audit = root / "audit.jsonl"
            for payload in (
                None,
                "{broken",
                {"active": True},
                {"active": True, "expires_at": "soon"},
                {"active": True, "expires_at": 0},
                {"active": True, "expires_at": time.time() - 1},
                {"active": False, "expires_at": time.time() + 60},
            ):
                with self.subTest(payload=payload):
                    state.unlink(missing_ok=True)
                    if payload is not None:
                        state.write_text(
                            payload if isinstance(payload, str) else json.dumps(payload),
                            encoding="utf-8",
                        )
                    result = self.run_bash("broadcast_yield_active", state, audit)
                    self.assertNotEqual(result.returncode, 0)

    def test_valid_future_expiry_is_active(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            state = root / "state.json"
            audit = root / "audit.jsonl"
            state.write_text(json.dumps({"active": True, "expires_at": time.time() + 60}))
            result = self.run_bash("broadcast_yield_active", state, audit)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_audit_writes_bounded_jsonl_and_throttles_repeat(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            state = root / "state.json"
            audit = root / "audit.jsonl"
            body = (
                "broadcast_yield_audit comp act detail; "
                "broadcast_yield_audit comp act detail; "
                "broadcast_yield_audit comp other detail"
            )
            result = self.run_bash(body, state, audit)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = [json.loads(line) for line in audit.read_text().splitlines()]
            self.assertEqual([row["action"] for row in rows], ["act", "other"])
            for row in rows:
                self.assertEqual(set(row), {"ts", "component", "action", "detail"})
                self.assertEqual(row["component"], "comp")
                self.assertRegex(row["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_explicit_utc_audit_timestamp_throttles_in_non_utc_timezone(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            state = root / "state.json"
            audit = root / "audit.jsonl"
            recent_utc = datetime.now(timezone.utc) - timedelta(seconds=10)
            row = {
                "ts": recent_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "component": "comp",
                "action": "act",
                "detail": "detail",
            }
            audit.write_text(json.dumps(row) + "\n", encoding="utf-8")
            result = self.run_bash("TZ=Asia/Tokyo broadcast_yield_audit comp act detail", state, audit)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(audit.read_text(encoding="utf-8").splitlines()), 1)

    def test_suppress_or_exit_only_exits_while_active(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            state = root / "state.json"
            audit = root / "audit.jsonl"
            inactive = self.run_bash(
                'broadcast_yield_suppress_or_exit comp; echo continued', state, audit,
            )
            self.assertEqual(inactive.returncode, 0, inactive.stderr)
            self.assertIn("continued", inactive.stdout)

            state.write_text(json.dumps({"active": True, "expires_at": time.time() + 60}))
            active = self.run_bash(
                'broadcast_yield_suppress_or_exit comp; echo continued', state, audit,
            )
            self.assertEqual(active.returncode, 0, active.stderr)
            self.assertNotIn("continued", active.stdout)
            rows = [json.loads(line) for line in audit.read_text().splitlines()]
            self.assertEqual(rows[-1]["action"], "suppressed")


if __name__ == "__main__":
    unittest.main()
