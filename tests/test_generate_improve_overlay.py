from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GenerateImproveOverlayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.canonical = base / "canonical"
        self.runtime = base / "runtime"
        self.canonical.mkdir()
        self.runtime.mkdir()
        shutil.copy2(ROOT / "generate_improve_overlay.sh", self.canonical / "generate_improve_overlay.sh")
        (self.runtime / "core").mkdir()
        (self.runtime / "lib").mkdir()
        (self.runtime / "core" / "config.sh").write_text(
            "TMP_STATE_DIR=tmp/state\n"
            "TMP_DEBUG_DIR=tmp/debug\n"
            "IMPROVE_STATE_FILE=\"$ELOOP_LIB_DIR/$TMP_STATE_DIR/improve_state.json\"\n"
            "IMPROVE_AI_LOG_FILE=\"$ELOOP_LIB_DIR/$TMP_DEBUG_DIR/improve_ai.log\"\n"
            "IMPROVE_OVERLAY_HTML_FILE=\"$ELOOP_LIB_DIR/$TMP_STATE_DIR/improve_overlay.html\"\n"
            "IMPROVE_OVERLAY_LOG_FILE=\"$ELOOP_LIB_DIR/$TMP_DEBUG_DIR/improve_overlay.log\"\n"
            "IMPROVE_OVERLAY_REFRESH_SEC=2\n",
            encoding="utf-8",
        )

    def run_overlay(self, *args, env=None):
        merged = os.environ.copy()
        merged["SOREN_ROOT"] = str(self.runtime)
        if env:
            merged.update(env)
        return subprocess.run(
            ["bash", str(self.canonical / "generate_improve_overlay.sh"), *args],
            cwd=self.canonical,
            env=merged,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )

    def write_inputs(self):
        state_path = self.runtime / "tmp" / "state" / "improve_state.json"
        log_path = self.runtime / "tmp" / "debug" / "improve_ai.log"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({
            "status": "running",
            "phase": "analysis",
            "detail": "checking <bounded> evidence",
            "pid": 123,
            "progress": 42,
            "updated_at": 1,
            "started_at": 1,
        }), encoding="utf-8")
        log_path.write_text("first line\nsecond <line>\n", encoding="utf-8")
        return state_path.parent / "improve_overlay.html"

    def test_once_writes_html_only_under_runtime_root(self):
        out_path = self.write_inputs()
        result = self.run_overlay("once")

        self.assertEqual(result.returncode, 0, result.stderr)
        html = out_path.read_text(encoding="utf-8")
        self.assertIn("IMPROVEMENT DAEMON", html)
        self.assertIn("running", html)
        self.assertIn("analysis", html)
        self.assertIn("checking &lt;bounded&gt; evidence", html)
        self.assertIn("second &lt;line&gt;", html)
        self.assertIn('http-equiv="refresh" content="2"', html)
        self.assertFalse((self.canonical / "tmp").exists())

    def test_explore_mode_suppresses_generation(self):
        out_path = self.write_inputs()
        result = self.run_overlay("once", env={"EXPLORE_MODE": "1"})

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(out_path.exists())

    def test_broadcast_yield_gate_is_preserved(self):
        out_path = self.write_inputs()
        (self.runtime / "lib" / "broadcast_yield.sh").write_text(
            "broadcast_yield_suppress_or_exit() { exit 0; }\n",
            encoding="utf-8",
        )
        result = self.run_overlay("once")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(out_path.exists())

    def test_missing_runtime_config_fails_closed(self):
        (self.runtime / "core" / "config.sh").unlink()
        result = self.run_overlay("once")

        self.assertEqual(result.returncode, 78)
        self.assertIn("runtime config unavailable", result.stderr)
        self.assertFalse((self.canonical / "tmp").exists())

    def test_unknown_mode_is_usage_error(self):
        result = self.run_overlay("bad-mode")

        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
