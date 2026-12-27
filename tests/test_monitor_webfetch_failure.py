import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "monitor_webfetch_failure.sh"


class MonitorWebfetchFailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.runtime = self.base / "runtime"
        self.runtime.mkdir()
        for rel in ("tmp/debug", "tmp/.radio_deferred_queue", "tmp/.say_queue", "tmp/state"):
            (self.runtime / rel).mkdir(parents=True, exist_ok=True)

    def env(self, **extra):
        env = os.environ.copy()
        env["SOREN_ROOT"] = str(self.runtime)
        env["WEBFETCH_MONITOR_START_EPOCH"] = "0"
        env.update({key: str(value) for key, value in extra.items()})
        return env

    def run_monitor(self, **env):
        return subprocess.run(
            ["bash", str(SCRIPT)],
            cwd=self.base,
            env=self.env(**env),
            capture_output=True,
            text=True,
            timeout=10,
        )

    def state_path(self, name="webfetch_monitor_status.json"):
        return self.runtime / "tmp" / "state" / name

    def read_status(self):
        return json.loads(self.state_path().read_text(encoding="utf-8"))

    def test_clean_runtime_writes_ok_status_and_cursor(self):
        result = self.run_monitor()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK no WebFetch failure leakage", result.stdout)
        status = self.read_status()
        self.assertTrue(status["ok"])
        self.assertGreater(status["since"], 0)
        self.assertEqual(status["hits"], [])
        cursor = (self.runtime / "tmp" / "state" / "webfetch_monitor_last_checked_epoch").read_text(encoding="utf-8").strip()
        self.assertTrue(cursor.isdigit())
        self.assertFalse((ROOT / "tmp" / "state").exists())

    def test_debug_file_hit_fails_and_appends_fixed_json_log_event(self):
        hit = self.runtime / "tmp" / "debug" / "generation.log"
        hit.write_text("noise\nWebFetch failed while checking source\n", encoding="utf-8")

        result = self.run_monitor()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("WebFetch failed", result.stdout)
        status = self.read_status()
        self.assertFalse(status["ok"])
        self.assertTrue(any("WebFetch failed" in line for line in status["hits"]))
        log_lines = (self.runtime / "tmp" / "state" / "webfetch_failure_monitor_log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log_lines), 1)
        event = json.loads(log_lines[0])
        self.assertEqual(event["event"], "webfetch_failure_detected")
        self.assertFalse(event["ok"])

    def test_prompt_and_storage_paths_are_not_scanned(self):
        prompt = self.runtime / "tmp" / "debug" / "generation_prompt.txt"
        prompt.write_text("WebFetch failed\n", encoding="utf-8")
        storage = self.runtime / "tmp" / "debug" / "storage" / "session_diff" / "x.log"
        storage.parent.mkdir(parents=True)
        storage.write_text("WebFetch failed\n", encoding="utf-8")

        result = self.run_monitor()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.read_status()["ok"])

    def test_overlay_failure_event_is_detected_and_system_category_is_ignored(self):
        overlay = self.runtime / "tmp" / "state" / "overlay_events.jsonl"
        rows = [
            {"ts": 10, "category": "system", "title": "WebFetch failed", "body": "ignored"},
            {"ts": 20, "category": "radio", "title": "WebFetchの権限確認", "body": "detected"},
        ]
        overlay.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")

        result = self.run_monitor(WEBFETCH_MONITOR_START_EPOCH="15")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        status = self.read_status()
        self.assertEqual(status["since"], 15)
        self.assertEqual(len(status["hits"]), 1)
        self.assertIn("WebFetchの権限確認", status["hits"][0])
        self.assertNotIn("ignored", status["hits"][0])

    def test_overlay_event_before_cursor_is_not_scanned_again(self):
        overlay = self.runtime / "tmp" / "state" / "overlay_events.jsonl"
        overlay.write_text(json.dumps({"ts": 20, "category": "radio", "title": "WebFetch failed", "body": "old"}) + "\n", encoding="utf-8")
        (self.runtime / "tmp" / "state" / "webfetch_monitor_last_checked_epoch").write_text("30\n", encoding="utf-8")

        result = self.run_monitor()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.read_status()["ok"])

    def test_old_regular_file_is_not_scanned_when_mtime_is_before_since(self):
        hit = self.runtime / "tmp" / ".say_queue" / "old.log"
        hit.write_text("WebFetch failed\n", encoding="utf-8")
        old_epoch = int(time.time()) - 100
        os.utime(hit, (old_epoch, old_epoch))

        result = self.run_monitor(WEBFETCH_MONITOR_START_EPOCH=str(old_epoch + 50))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.read_status()["ok"])

    def test_malformed_overlay_timestamp_is_skipped_without_losing_later_rows(self):
        overlay = self.runtime / "tmp" / "state" / "overlay_events.jsonl"
        rows = [
            {"ts": "not-an-epoch", "category": "radio", "title": "WebFetch failed", "body": "malformed"},
            {"ts": 20, "category": "radio", "title": "WebFetch failed", "body": "valid"},
        ]
        overlay.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

        result = self.run_monitor(WEBFETCH_MONITOR_START_EPOCH="15")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        status = self.read_status()
        self.assertNotIn("scan_error", status)
        self.assertTrue(any("valid" in line for line in status["hits"]))
        self.assertFalse(any("malformed" in line for line in status["hits"]))

    def test_overlay_scan_error_fails_closed_without_advancing_cursor(self):
        overlay = self.runtime / "tmp" / "state" / "overlay_events.jsonl"
        overlay.write_text("{}\n", encoding="utf-8")
        overlay.chmod(0)
        cursor = self.runtime / "tmp" / "state" / "webfetch_monitor_last_checked_epoch"
        cursor.write_text("30\n", encoding="utf-8")

        result = self.run_monitor()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        status = self.read_status()
        self.assertFalse(status["ok"])
        self.assertNotIn("scan_error", status)
        self.assertEqual(status["hits"], [])
        self.assertEqual(cursor.read_text(encoding="utf-8").strip(), "30")

    def test_custom_state_paths_are_honored_inside_runtime(self):
        result = self.run_monitor(
            WEBFETCH_MONITOR_STATUS_FILE="tmp/state/custom_status.json",
            WEBFETCH_MONITOR_CURSOR_FILE="tmp/state/custom_cursor",
            WEBFETCH_MONITOR_LOG_FILE="tmp/state/custom_log.jsonl",
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.runtime / "tmp" / "state" / "custom_status.json").exists())
        self.assertTrue((self.runtime / "tmp" / "state" / "custom_cursor").exists())
        self.assertFalse(self.state_path().exists())

    def test_invalid_lookback_falls_back_to_bounded_default(self):
        result = self.run_monitor(WEBFETCH_MONITOR_START_EPOCH="", WEBFETCH_MONITOR_LOOKBACK_SEC="bad")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        status = self.read_status()
        now = int(time.time())
        self.assertLessEqual(now - status["since"], 21610)
        self.assertGreaterEqual(status["since"], 0)

    def test_missing_runtime_root_fails_closed(self):
        result = self.run_monitor(SOREN_ROOT=str(self.base / "missing"))

        self.assertEqual(result.returncode, 78)
        self.assertIn("SOREN_ROOT unavailable", result.stderr)


if __name__ == "__main__":
    unittest.main()
