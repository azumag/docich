#!/usr/bin/env python3
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MODULE_PATH = ROOT / "ops" / "vm_actions" / "configure_soren_wildcard_parallel.py"
SPEC = importlib.util.spec_from_file_location("configure_soren_wildcard_parallel", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
COLLECTOR_PATH = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"
COLLECTOR_SPEC = importlib.util.spec_from_file_location("soren_wildcard_collector", COLLECTOR_PATH)
COLLECTOR = importlib.util.module_from_spec(COLLECTOR_SPEC)
COLLECTOR_SPEC.loader.exec_module(COLLECTOR)


class ConfigureWildcardParallelTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="soren-wildcard-parallel-")
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name) / "soren"
        self.root.mkdir()
        self.env_path = self.root / ".env"
        self.report_path = Path(self.tempdir.name) / "report.json"
        self._old_root = MODULE.ROOT
        self._old_env = MODULE.ENV_PATH
        self._old_report = MODULE.REPORT
        self._old_effective = MODULE._effective_values
        MODULE.ROOT = self.root
        MODULE.ENV_PATH = self.env_path
        MODULE.REPORT = self.report_path
        MODULE._effective_values = lambda: ("2", "6", False, "0", "15")
        self.addCleanup(self._restore)

    def _restore(self):
        MODULE.ROOT = self._old_root
        MODULE.ENV_PATH = self._old_env
        MODULE.REPORT = self._old_report
        MODULE._effective_values = self._old_effective

    def test_updates_only_fixed_keys_and_is_idempotent(self):
        self.env_path.write_text(
            "WILDCARD_ENABLED=1\n"
            "WILDCARD_PARALLEL_ENABLED=1\n"
            "WILDCARD_PARALLEL_MAX_WORKERS=1\n"
            "IMPROVE_KEEP_MAIN_GAME_RUNNING=1\n"
            "OTHER_KEY=keep-me\n",
            encoding="utf-8",
        )
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["changed_keys"], 5)
        self.assertTrue(report["backup_created"])
        self.assertTrue(report["max_workers_matches"])
        self.assertTrue(report["jobs_matches"])
        self.assertTrue(report["keep_main_matches"])
        self.assertTrue(report["headless_matches"])
        self.assertTrue(report["render_fps_matches"])
        self.assertTrue(report["effective_max_workers_matches"])
        self.assertTrue(report["effective_jobs_matches"])
        self.assertTrue(report["effective_keep_main_matches"])
        self.assertTrue(report["effective_headless_matches"])
        self.assertTrue(report["effective_render_fps_matches"])
        self.assertTrue(report["wildcard_enabled"])
        self.assertTrue(report["wildcard_parallel_enabled"])
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("WILDCARD_PARALLEL_MAX_WORKERS=2\n", text)
        self.assertIn("WILDCARD_PARALLEL_JOBS=6\n", text)
        self.assertIn("WILDCARD_PARALLEL_HEADLESS=0\n", text)
        self.assertIn("WILDCARD_PARALLEL_RENDER_FPS=15\n", text)
        self.assertIn("IMPROVE_KEEP_MAIN_GAME_RUNNING=0\n", text)
        self.assertIn("OTHER_KEY=keep-me\n", text)
        self.assertIn("WILDCARD_ENABLED=1\n", text)
        backups = list((self.root / "tmp" / "state" / "repair_backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertIn("WILDCARD_PARALLEL_MAX_WORKERS=1", backups[0].read_text(encoding="utf-8"))

        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "already_configured")
        self.assertEqual(report["changed_keys"], 0)
        self.assertFalse(report["backup_created"])

    def test_effective_mismatch_is_refused(self):
        self.env_path.write_text("WILDCARD_ENABLED=1\n", encoding="utf-8")
        MODULE._effective_values = lambda: ("1", "6", False, "0", "15")
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "refused")
        self.assertEqual(report["reason"], "effective_mismatch")
        self.assertFalse(report["effective_max_workers_matches"])

    def test_enables_wildcard_flag_when_absent(self):
        self.env_path.write_text("WILDCARD_PARALLEL_ENABLED=1\n", encoding="utf-8")
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["changed_keys"], 6)
        self.assertTrue(report["wildcard_enabled"])
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("WILDCARD_ENABLED=1\n", text)

    def test_collector_projects_fixed_fields(self):
        with tempfile.TemporaryDirectory(prefix="soren-wildcard-report-") as td:
            path = Path(td) / "report.json"
            payload = {
                "schema": 1,
                "operation": "soren_wildcard_parallel",
                "apply": False,
                "completed_at": 1700000000,
                "status": "applied",
                "reason": "applied",
                "changed_keys": 3,
                "backup_created": True,
                "max_workers_matches": True,
                "jobs_matches": True,
                "keep_main_matches": True,
                "headless_matches": True,
                "render_fps_matches": True,
                "effective_max_workers_matches": True,
                "effective_jobs_matches": True,
                "effective_keep_main_matches": True,
                "effective_headless_matches": True,
                "effective_render_fps_matches": True,
                "wildcard_enabled": True,
                "wildcard_parallel_enabled": True,
                "unexpected": "drop-me",
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            got = COLLECTOR._collect_soren_wildcard_parallel(1700000010, path=path)
            self.assertEqual(got["status"], "applied")
            self.assertTrue(got["max_workers_matches"])
            self.assertTrue(got["effective_keep_main_matches"])
            self.assertNotIn("unexpected", got)


if __name__ == "__main__":
    unittest.main()
