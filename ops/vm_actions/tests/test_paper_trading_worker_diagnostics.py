import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics_paper_trading", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PaperTradingWorkerDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="paper-trading-diag-")
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.state.mkdir(parents=True)
        self.now = int(time.time())
        self.module = load_collector()
        self.tmux_window_count = 1

    def write_status(self, payload):
        path = self.state / "trading" / "status.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def collect(self):
        return self.module._collect_paper_trading_worker(
            self.state, self.now, tmux_window_count=self.tmux_window_count,
        )

    def test_fresh_worker_projects_only_fixed_survival_fields(self):
        self.write_status({
            "schema_version": 1,
            "worker_state": "paper_worker_idle",
            "heartbeat_at": self.now - 10,
            "eligible_symbols": ["SECRET_SYMBOL"],
            "open_positions": {"SECRET_SYMBOL": "1"},
        })
        result = self.collect()
        self.assertTrue(result["status_present"])
        self.assertTrue(result["status_readable"])
        self.assertEqual(result["heartbeat_age_sec"], 10)
        self.assertEqual(result["worker_state"], "paper_worker_idle")
        self.assertTrue(result["worker_fresh"])
        self.assertEqual(result["window_count"], 1)
        encoded = json.dumps(result, sort_keys=True)
        self.assertNotIn("SECRET_SYMBOL", encoded)
        self.assertNotIn("open_positions", encoded)
        self.assertNotIn("eligible_symbols", encoded)

    def test_stale_or_unknown_worker_state_fails_closed(self):
        self.write_status({
            "worker_state": "worker_is_definitely_fine",
            "heartbeat_at": self.now - 500,
        })
        result = self.collect()
        self.assertIsNone(result["worker_state"])
        self.assertFalse(result["worker_fresh"])
        self.assertEqual(result["heartbeat_age_sec"], 500)

    def test_missing_or_corrupt_status_never_raises(self):
        result = self.collect()
        self.assertFalse(result["status_present"])
        self.assertFalse(result["status_readable"])
        self.assertEqual(result["heartbeat_age_sec"], -1)
        self.assertFalse(result["worker_fresh"])

        path = self.write_status({})
        path.write_text("{not json", encoding="utf-8")
        result = self.collect()
        self.assertTrue(result["status_present"])
        self.assertFalse(result["status_readable"])
        self.assertEqual(result["heartbeat_age_sec"], -1)

    def test_hard_ceiling_keeps_worker_liveness_section(self):
        self.assertIn("paper_trading_worker", self.module._HARD_KEEP)

    def test_market_paper_hard_ceiling_skeleton_keeps_only_survival_fields(self):
        full = {
            "prod_root": "/home/SECRET/market",
            "unit_dir": "/home/SECRET/systemd",
            "unit_dir_entries": ["SECRET_UNIT"],
            "stocks": {
                "enabled": True,
                "unit_active": True,
                "unit_enabled": True,
                "health_present": True,
                "health_readable": True,
                "worker_stale": False,
                "feed_unavailable": False,
                "health_age_sec": 8,
                "positions_count": 3,
                "market_as_of_raw": 12345,
                "rejected_quotes": ["SECRET_SYMBOL"],
            },
            "fx": {
                "unit_active": False,
                "unit_enabled": None,
                "health_present": True,
                "health_readable": False,
                "worker_stale": True,
                "feed_unavailable": True,
                "health_age_sec": 400,
            },
        }
        stub = self.module._section_omission_stub("market_paper", full)
        self.assertEqual(stub["status"], "output_omitted")
        self.assertEqual(stub["stocks"]["enabled"], True)
        self.assertEqual(stub["stocks"]["unit_active"], True)
        self.assertEqual(stub["stocks"]["health_age_sec"], 8)
        self.assertEqual(stub["fx"]["unit_enabled"], None)
        self.assertEqual(stub["fx"]["worker_stale"], True)
        encoded = json.dumps(stub, sort_keys=True)
        self.assertNotIn("SECRET", encoded)
        self.assertNotIn("prod_root", encoded)
        self.assertNotIn("unit_dir_entries", encoded)
        self.assertNotIn("positions_count", encoded)
        self.assertLess(len(encoded.encode("utf-8")), 700)

    def test_market_paper_hard_ceiling_skeleton_fails_closed_on_malformed_rows(self):
        stub = self.module._section_omission_stub("market_paper", {
            "stocks": {
                "enabled": 1,
                "unit_active": 1,
                "worker_stale": "no",
                "health_age_sec": "fresh",
            },
            "fx": "broken",
        })
        self.assertEqual(stub["stocks"]["enabled"], None)
        self.assertEqual(stub["stocks"]["unit_active"], None)
        self.assertEqual(stub["stocks"]["worker_stale"], None)
        self.assertEqual(stub["stocks"]["health_age_sec"], -1)
        self.assertNotIn("fx", stub)

    def test_tmux_count_includes_exact_duplicate_windows_only(self):
        def runner(cmd, **kwargs):
            if cmd[3] == "list-windows":
                return SimpleNamespace(
                    returncode=0,
                    stdout="@1\ttrading\n@2\ttrading\n@3\tother\n",
                )
            return SimpleNamespace(returncode=1, stdout="")

        result = self.module._paper_trading_tmux_window_count(runner=runner)
        self.assertEqual(result, 2)

    def test_tmux_malformed_output_and_failure_fail_closed(self):
        def malformed(cmd, **kwargs):
            return SimpleNamespace(returncode=0, stdout="not-a-window-row\n")

        result = self.module._paper_trading_tmux_window_count(runner=malformed)
        self.assertIsNone(result)

        def failing(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout="")

        result = self.module._paper_trading_tmux_window_count(runner=failing)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
