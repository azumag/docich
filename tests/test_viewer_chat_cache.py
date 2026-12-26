import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "lib" / "viewer_chat_cache.py"

spec = importlib.util.spec_from_file_location("viewer_chat_cache", HELPER)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def snapshot(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


class ViewerChatCacheTests(unittest.TestCase):
    def test_source_snapshot_uses_input_identity_and_times(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            path = Path(tmp_raw) / "source.log"
            path.write_text("alice: hello\n", encoding="utf-8")

            self.assertEqual(module.source_snapshot(path.stat()), snapshot(path))

    def test_monitor_lookback_has_floor_and_invalid_fallback(self):
        self.assertEqual(module.monitor_lookback("3"), 20)
        self.assertEqual(module.monitor_lookback("31"), 31)
        self.assertEqual(module.monitor_lookback("invalid"), 200)
        self.assertEqual(module.monitor_lookback(None), 200)

    def test_valid_unchanged_cache_does_not_run_producer(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            source = tmp / "source.log"
            monitor = tmp / "monitor.json"
            source.write_text("alice: hello\n", encoding="utf-8")
            monitor.write_text(json.dumps({
                "source": os.fspath(source),
                "source_snapshot": snapshot(source),
                "lookback": 200,
                "epoch": 1,
                "latest": "alice: hello",
                "recent": ["alice: hello"],
                "count": 1,
            }), encoding="utf-8")

            with mock.patch.object(module.subprocess, "run") as run:
                refreshed = module.refresh_viewer_chat_monitor_if_changed(source, monitor)

            self.assertFalse(refreshed)
            run.assert_not_called()

    def test_changed_source_runs_shell_producer_with_fixed_environment(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            source = tmp / "source.log"
            monitor = tmp / "monitor.json"
            source.write_text("alice: hello\n", encoding="utf-8")

            with mock.patch.object(module.subprocess, "run") as run:
                run.return_value = SimpleNamespace(returncode=0)
                refreshed = module.refresh_viewer_chat_monitor_if_changed(source, monitor, lookback=55)

            self.assertTrue(refreshed)
            run.assert_called_once()
            args, kwargs = run.call_args
            self.assertEqual(args[0], ["./viewer_chat_monitor.sh", "json"])
            env = kwargs["env"]
            self.assertEqual(env["VIEWER_CHAT_MONITOR_SOURCE"], os.fspath(source))
            self.assertEqual(env["VIEWER_CHAT_MONITOR_FILE"], os.fspath(monitor))
            self.assertEqual(env["VIEWER_CHAT_MONITOR_LOOKBACK"], "55")
            self.assertEqual(kwargs["timeout"], 10)

    def test_failed_or_missing_producer_is_retryable_false(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            source = tmp / "source.log"
            monitor = tmp / "monitor.json"
            source.write_text("alice: hello\n", encoding="utf-8")

            with mock.patch.object(module.subprocess, "run") as run:
                run.return_value = SimpleNamespace(returncode=23)
                self.assertFalse(module.refresh_viewer_chat_monitor_if_changed(source, monitor))
            with mock.patch.object(module.subprocess, "run", side_effect=OSError("missing")):
                self.assertFalse(module.refresh_viewer_chat_monitor_if_changed(source, monitor))
            with mock.patch.object(
                module.subprocess,
                "run",
                side_effect=module.subprocess.TimeoutExpired(["viewer_chat_monitor.sh"], 10),
            ):
                self.assertFalse(module.refresh_viewer_chat_monitor_if_changed(source, monitor))

    def test_absent_source_and_absent_cache_needs_no_producer(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            with mock.patch.object(module.subprocess, "run") as run:
                refreshed = module.refresh_viewer_chat_monitor_if_changed(
                    tmp / "missing-source", tmp / "missing-monitor")

            self.assertFalse(refreshed)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
