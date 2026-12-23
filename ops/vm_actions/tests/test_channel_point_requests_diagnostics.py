"""Read-only, secret-free projection of channel-point request poller status."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest import mock

from temp_roots import real_tempdir

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "channel_point_diagnostics", ROOT / "ops/vm_actions/collect_diagnostics.py")
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)
NOW = 1792562400


class ChannelPointRequestsDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = real_tempdir()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dir = self.root / "channel_point_requests"
        self.dir.mkdir(mode=0o700)
        self.path = self.dir / "status.json"
        patch = mock.patch.object(collector, "_program_state_dir", return_value=self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, **changes):
        data = {"status": "ok", "checked_at": "2026-10-21T05:59:00+00:00",
                "created_issues": 1, "fulfilled": 1, "rate_limited": 0,
                "pending_fulfillment": 0, "errors": [],
                "reward_kinds": ["corner", "feature", "game"]}
        data.update(changes)
        self.path.write_text(json.dumps(data), encoding="utf-8")
        self.path.chmod(0o600)

    def collect(self):
        return collector._collect_channel_point_requests(NOW)

    def test_normal_record_projects_only_fixed_health_fields(self):
        self.write(issue_url="https://PRIVATE", reward_id="PRIVATE", viewer="PRIVATE")
        value = self.collect()
        self.assertEqual(value["status"], "ok")
        self.assertEqual(value["age_sec"], 60)
        self.assertEqual(value["created_issues"], 1)
        self.assertEqual(value["reward_kinds"], ["corner", "feature", "game"])
        self.assertNotIn("PRIVATE", json.dumps(value))
        self.assertNotIn("issue_url", value)
        self.assertNotIn("reward_id", value)
        self.assertNotIn("viewer", value)

    def test_unknown_or_unbounded_values_do_not_escape(self):
        self.write(status="PRIVATE", checked_at="PRIVATE", created_issues=-1,
                   fulfilled=True, rate_limited=100001, pending_fulfillment="1",
                   errors=["twitch_api_error", "PRIVATE"], reward_kinds=["game", "PRIVATE"])
        value = self.collect()
        self.assertEqual(value["status"], "unknown")
        self.assertIsNone(value["checked_at"])
        self.assertIsNone(value["created_issues"])
        self.assertIsNone(value["fulfilled"])
        self.assertIsNone(value["rate_limited"])
        self.assertIsNone(value["pending_fulfillment"])
        self.assertEqual(value["errors"], ["twitch_api_error"])
        self.assertEqual(value["reward_kinds"], ["game"])
        self.assertNotIn("PRIVATE", json.dumps(value))

    def test_missing_or_invalid_record_is_not_health_evidence(self):
        self.assertFalse(self.collect()["present"])
        self.path.write_text("{not json", encoding="utf-8")
        value = self.collect()
        self.assertTrue(value["present"])
        self.assertFalse(value["readable"])
        self.assertEqual(value["status"], "unknown")

    def test_main_wires_fixed_projection(self):
        import ast
        tree = ast.parse((ROOT / "ops/vm_actions/collect_diagnostics.py").read_text())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == "_collect_channel_point_requests"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(ast.unparse(calls[0]), "_collect_channel_point_requests(now)")


if __name__ == "__main__":
    unittest.main()
