#!/usr/bin/env python3
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MODULE_PATH = ROOT / "ops" / "vm_actions" / "configure_soren_improve_model_chain.py"
SPEC = importlib.util.spec_from_file_location("configure_soren_improve_model_chain", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
COLLECTOR_PATH = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"
COLLECTOR_SPEC = importlib.util.spec_from_file_location("soren_improve_chain_collector", COLLECTOR_PATH)
COLLECTOR = importlib.util.module_from_spec(COLLECTOR_SPEC)
COLLECTOR_SPEC.loader.exec_module(COLLECTOR)


class ConfigureImproveChainTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="soren-improve-chain-")
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name) / "soren"
        self.root.mkdir()
        self.env_path = self.root / ".env"
        self.report_path = Path(self.tempdir.name) / "report.json"
        self._old_root = MODULE.ROOT
        self._old_env = MODULE.ENV_PATH
        self._old_report = MODULE.REPORT
        self._old_effective = MODULE._effective_chains
        self._old_probe = MODULE._probe_deepseek
        MODULE.ROOT = self.root
        MODULE.ENV_PATH = self.env_path
        MODULE.REPORT = self.report_path
        MODULE._effective_chains = lambda: (
            MODULE.PEAK_CHAIN, MODULE.OFFPEAK_CHAIN, True,
            "1100", "rebase", "1", "1", "1", "30",
        )
        MODULE._probe_deepseek = lambda env: {
            "models_probe_status": "ok",
            "deepseek_model_present": True,
            "deepseek_1214_observed": True,
            "deepseek_model_count": 2,
            "deepseek_model_ids": ["deepseek-v4.1-flash", "deepseek-v4.1-flash-1214"],
        }
        self.addCleanup(self._restore)

    def _restore(self):
        MODULE.ROOT = self._old_root
        MODULE.ENV_PATH = self._old_env
        MODULE.REPORT = self._old_report
        MODULE._effective_chains = self._old_effective
        MODULE._probe_deepseek = self._old_probe

    def test_updates_only_chain_keys_and_is_idempotent(self):
        self.env_path.write_text(
            "OPENCODE_GO_API_KEY=SYNTHETIC_KEY\n"
            "MODEL_IMPROVE_LIST=old-list\n"
            "MODEL_IMPROVE_PEAK_LIST=old-peak\n"
            "IMPROVE_PEAK_CHAIN_ENABLED=0\n"
            "IMPROVE_ANALYZE_CMD_TIMEOUT_SEC=420\n"
            "AB_ON_ROOT_DRIFT=retire\n"
            "ARCHIVE_RESTART_ENABLED=0\n"
            "WILDCARD_AI_ESCALATE_ENABLED=0\n"
            "WILDCARD_ESCAPE_AI_SEED_ENABLED=0\n"
            "MIN_GAMES_FOR_BEST_ROLLBACK=100\n"
            "OTHER_KEY=keep-me\n",
            encoding="utf-8",
        )
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertLessEqual(self.report_path.stat().st_size, 4096)
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["changed_keys"], 9)
        self.assertTrue(report["backup_created"])
        self.assertTrue(report["offpeak_matches"])
        self.assertTrue(report["peak_matches"])
        self.assertTrue(report["peak_enabled"])
        self.assertTrue(report["effective_peak_matches"])
        self.assertTrue(report["effective_offpeak_matches"])
        self.assertTrue(report["analyze_timeout_matches"])
        self.assertTrue(report["ab_drift_rebase_matches"])
        self.assertTrue(report["archive_restart_matches"])
        self.assertTrue(report["escape_toggles_match"])
        self.assertTrue(report["rollback_min_games_matches"])
        self.assertTrue(report["stagnation_settings_match"])
        self.assertTrue(report["effective_analyze_timeout_matches"])
        self.assertTrue(report["effective_ab_drift_rebase_matches"])
        self.assertTrue(report["effective_archive_restart_matches"])
        self.assertTrue(report["effective_escape_toggles_match"])
        self.assertTrue(report["effective_rollback_min_games_matches"])
        self.assertTrue(report["effective_stagnation_settings_match"])
        self.assertTrue(report["deepseek_1214_observed"])
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn(f"MODEL_IMPROVE_LIST={MODULE.OFFPEAK_CHAIN}\n", text)
        self.assertIn(f"MODEL_IMPROVE_PEAK_LIST={MODULE.PEAK_CHAIN}\n", text)
        self.assertIn("IMPROVE_PEAK_CHAIN_ENABLED=1\n", text)
        self.assertIn("IMPROVE_ANALYZE_CMD_TIMEOUT_SEC=1100\n", text)
        self.assertIn("AB_ON_ROOT_DRIFT=rebase\n", text)
        self.assertIn("ARCHIVE_RESTART_ENABLED=1\n", text)
        self.assertIn("WILDCARD_AI_ESCALATE_ENABLED=1\n", text)
        self.assertIn("WILDCARD_ESCAPE_AI_SEED_ENABLED=1\n", text)
        self.assertIn("MIN_GAMES_FOR_BEST_ROLLBACK=30\n", text)
        self.assertIn("OTHER_KEY=keep-me\n", text)
        self.assertIn("OPENCODE_GO_API_KEY=SYNTHETIC_KEY\n", text)
        backups = list((self.root / "tmp" / "state" / "repair_backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertIn("old-list", backups[0].read_text(encoding="utf-8"))
        backup_text = backups[0].read_text(encoding="utf-8")
        self.assertIn("IMPROVE_ANALYZE_CMD_TIMEOUT_SEC=420\n", backup_text)
        self.assertIn("AB_ON_ROOT_DRIFT=retire\n", backup_text)
        self.assertIn("ARCHIVE_RESTART_ENABLED=0\n", backup_text)
        self.assertIn("WILDCARD_AI_ESCALATE_ENABLED=0\n", backup_text)
        self.assertIn("WILDCARD_ESCAPE_AI_SEED_ENABLED=0\n", backup_text)
        self.assertIn("MIN_GAMES_FOR_BEST_ROLLBACK=100\n", backup_text)

        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "already_configured")
        self.assertEqual(report["changed_keys"], 0)
        self.assertFalse(report["backup_created"])

    def test_effective_mismatch_is_refused(self):
        self.env_path.write_text("OPENCODE_GO_API_KEY=SYNTHETIC_KEY\n", encoding="utf-8")
        MODULE._effective_chains = lambda: (
            "wrong", MODULE.OFFPEAK_CHAIN, True,
            "1100", "rebase", "1", "1", "1", "30",
        )
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "refused")
        self.assertEqual(report["reason"], "effective_mismatch")
        self.assertFalse(report["effective_peak_matches"])

    def test_effective_stagnation_mismatch_is_refused(self):
        good = (
            MODULE.PEAK_CHAIN, MODULE.OFFPEAK_CHAIN, True,
            "1100", "rebase", "1", "1", "1", "30",
        )
        cases = (
            (3, "420", "effective_analyze_timeout_matches"),
            (4, "retire", "effective_ab_drift_rebase_matches"),
            (5, "0", "effective_archive_restart_matches"),
            (6, "0", "effective_escape_toggles_match"),
            (7, "0", "effective_escape_toggles_match"),
            (8, "100", "effective_rollback_min_games_matches"),
        )
        for index, bad, flag in cases:
            self.env_path.write_text("OPENCODE_GO_API_KEY=SYNTHETIC_KEY\n", encoding="utf-8")
            values = list(good)
            values[index] = bad
            MODULE._effective_chains = lambda values=tuple(values): values
            self.assertEqual(MODULE.main([]), 0)
            report = json.loads(self.report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "refused", flag)
            self.assertEqual(report["reason"], "effective_mismatch", flag)
            self.assertFalse(report[flag], flag)
            self.assertFalse(report["effective_stagnation_settings_match"], flag)

    def test_collector_projects_fixed_fields(self):
        with tempfile.TemporaryDirectory(prefix="soren-improve-chain-report-") as td:
            path = Path(td) / "report.json"
            payload = {
                "schema": 1,
                "operation": "soren_improve_chain",
                "apply": False,
                "completed_at": 1700000000,
                "status": "applied",
                "reason": "applied",
                "models_probe_status": "ok",
                "changed_keys": 3,
                "backup_created": True,
                "offpeak_matches": True,
                "peak_matches": True,
                "peak_enabled": True,
                "effective_peak_matches": True,
                "effective_offpeak_matches": True,
                "stagnation_settings_match": True,
                "effective_stagnation_settings_match": True,
                "analyze_timeout_matches": True,
                "ab_drift_rebase_matches": True,
                "archive_restart_matches": True,
                "escape_toggles_match": True,
                "rollback_min_games_matches": True,
                "effective_analyze_timeout_matches": True,
                "effective_ab_drift_rebase_matches": True,
                "effective_archive_restart_matches": True,
                "effective_escape_toggles_match": True,
                "effective_rollback_min_games_matches": True,
                "deepseek_model_present": True,
                "deepseek_1214_observed": True,
                "deepseek_model_count": 1,
                "deepseek_model_ids": ["deepseek-v4.1-flash-1214"],
                "unexpected": "drop-me",
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            got = COLLECTOR._collect_soren_improve_chain(1700000010, path=path)
            self.assertEqual(got["status"], "applied")
            self.assertTrue(got["deepseek_1214_observed"])
            self.assertEqual(got["deepseek_model_ids"], ["deepseek-v4.1-flash-1214"])
            self.assertTrue(got["stagnation_settings_match"])
            self.assertTrue(got["effective_stagnation_settings_match"])
            self.assertTrue(got["analyze_timeout_matches"])
            self.assertTrue(got["ab_drift_rebase_matches"])
            self.assertTrue(got["archive_restart_matches"])
            self.assertTrue(got["escape_toggles_match"])
            self.assertTrue(got["rollback_min_games_matches"])
            self.assertTrue(got["effective_analyze_timeout_matches"])
            self.assertTrue(got["effective_ab_drift_rebase_matches"])
            self.assertTrue(got["effective_archive_restart_matches"])
            self.assertTrue(got["effective_escape_toggles_match"])
            self.assertTrue(got["effective_rollback_min_games_matches"])
            self.assertNotIn("unexpected", got)

    def test_collector_accepts_legacy_report_without_stagnation_fields(self):
        with tempfile.TemporaryDirectory(prefix="soren-improve-chain-legacy-") as td:
            path = Path(td) / "report.json"
            payload = {
                "schema": 1,
                "operation": "soren_improve_chain",
                "apply": False,
                "completed_at": 1700000000,
                "status": "already_configured",
                "reason": "already_configured",
                "models_probe_status": "ok",
                "changed_keys": 0,
                "backup_created": False,
                "offpeak_matches": True,
                "peak_matches": True,
                "peak_enabled": True,
                "effective_peak_matches": True,
                "effective_offpeak_matches": True,
                "deepseek_model_present": True,
                "deepseek_1214_observed": False,
                "deepseek_model_count": 1,
                "deepseek_model_ids": ["deepseek-v4.1-flash"],
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            got = COLLECTOR._collect_soren_improve_chain(1700000010, path=path)
            self.assertEqual(got["status"], "already_configured")
            self.assertFalse(got["stagnation_settings_match"])
            self.assertFalse(got["effective_stagnation_settings_match"])
            self.assertFalse(got["effective_escape_toggles_match"])


if __name__ == "__main__":
    unittest.main()
