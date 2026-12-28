"""Contracts for the long-lived unified overlay renderer (azumag/docich#970).

`generate_soren_overlay.sh watch` used to spawn a fresh `python3 -` interpreter
(plus a `sleep` child) on every refresh tick. The rendering code moved verbatim
into `lib/soren_overlay_render.py`; these tests pin the parts that make the
long-lived loop safe:

* `show_status_once` keeps the reviewed producer invocation and env, and is
  fail-open like the old `2>/dev/null || true`,
* `serve` renders on a fixed-delay cadence and keeps running through errors,
* `render` still writes the unified + legacy OPS/STATS files with the same
  refresh meta tag and raw-`<pre>` data contract.
"""

import importlib
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SorenOverlayRenderTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module("lib.soren_overlay_render")

    def test_show_status_once_keeps_the_reviewed_producer_contract(self):
        calls = {}

        class Proc:
            stdout = b"OPS\n"

        def fake_run(args, **kwargs):
            calls["args"] = args
            calls["kwargs"] = kwargs
            return Proc()

        with mock.patch.object(self.module.subprocess, "run", side_effect=fake_run):
            out = self.module.show_status_once()
        self.assertEqual(out, "OPS\n")
        self.assertEqual(calls["args"], ["./show_status.sh", "--once"])
        self.assertEqual(calls["kwargs"]["env"]["SHOW_STATUS_SKIP_VIEWER_CHAT_REFRESH"], "1")
        self.assertEqual(calls["kwargs"]["env"]["SHOW_STATUS_NO_FLICKER"], "1")
        # Bytes mode: a strict text=True decode would break on invalid UTF-8.
        self.assertNotIn("text", calls["kwargs"])

    def test_show_status_once_survives_invalid_utf8_like_the_old_env_path(self):
        class Proc:
            stdout = b"OPS \xff\xfe bad tick\n"

        with mock.patch.object(self.module.subprocess, "run", return_value=Proc()):
            out = self.module.show_status_once()
        # surrogateescape matches how SOREN_OPS_RAW used to reach Python.
        self.assertIn("\udcff", out)
        self.assertIn("bad tick", out)

    def test_show_status_once_is_fail_open(self):
        with mock.patch.object(self.module.subprocess, "run", side_effect=OSError("boom")):
            self.assertEqual(self.module.show_status_once(), "")

    def test_serve_renders_every_tick_with_fixed_delay(self):
        ticks = []
        sleeps = []

        def fake_render(**kwargs):
            ticks.append(kwargs)
            if len(ticks) >= 3:
                raise KeyboardInterrupt

        with mock.patch.dict(self.module.os.environ, {"SOREN_OPS_REFRESH_SEC": "0"}), \
                mock.patch.object(self.module, "show_status_once", return_value="OPS"), \
                mock.patch.object(self.module, "render", side_effect=fake_render), \
                mock.patch.object(self.module.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            with self.assertRaises(KeyboardInterrupt):
                self.module.serve(
                    2, out_file="/tmp/x.html", width="1", height="1",
                    event_events_file="e", event_html_file="h",
                    event_keep="1", event_visible_sec="1", event_work_state_file="w",
                )
        self.assertEqual(len(ticks), 3)
        self.assertEqual(sleeps, [2, 2])

    def test_serve_skips_rendering_while_broadcast_yield_is_active(self):
        """docich#8736 item8: yield 中は描画せずループだけ維持し、解除で復帰する。"""
        import json
        import tempfile
        ticks = []
        state = {"active": True, "expires_at": self.module.time.time() + 3600}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(state, fh)
            state_file = fh.name

        def fake_render(**kwargs):
            ticks.append(kwargs)
            if len(ticks) >= 2:
                raise KeyboardInterrupt

        sleeps = []

        def fake_sleep(_seconds):
            sleeps.append(1)
            if len(sleeps) == 2:
                # 2 tick 目のあと yield を解除する → 3/4 tick 目は描画が走る。
                state["active"] = False
                with open(state_file, "w", encoding="utf-8") as fh:
                    json.dump(state, fh)

        with mock.patch.dict(self.module.os.environ,
                             {"SOREN_OPS_REFRESH_SEC": "0",
                              "BROADCAST_YIELD_STATE_FILE": state_file}), \
                mock.patch.object(self.module, "show_status_once", return_value="OPS"), \
                mock.patch.object(self.module, "render", side_effect=fake_render), \
                mock.patch.object(self.module.time, "sleep", side_effect=fake_sleep):
            with self.assertRaises(KeyboardInterrupt):
                self.module.serve(
                    2, out_file="/tmp/x.html", width="1", height="1",
                    event_events_file="e", event_html_file="h",
                    event_keep="1", event_visible_sec="1", event_work_state_file="w",
                )
        # 先の2 tick は yield で描画されず、解除後の2 tick で描画された。
        self.assertEqual(len(ticks), 2)
        self.assertGreaterEqual(len(sleeps), 3)

    def test_serve_survives_a_render_error(self):
        calls = []

        def boom(**kwargs):
            calls.append(1)
            if len(calls) >= 2:
                raise KeyboardInterrupt
            raise RuntimeError("render failed")

        with mock.patch.dict(self.module.os.environ, {"SOREN_OPS_REFRESH_SEC": "0"}), \
                mock.patch.object(self.module, "show_status_once", return_value="OPS"), \
                mock.patch.object(self.module, "render", side_effect=boom), \
                mock.patch.object(self.module.time, "sleep", side_effect=lambda s: None):
            with self.assertRaises(KeyboardInterrupt):
                self.module.serve(2, out_file="o", width="1", height="1",
                                  event_events_file="e", event_html_file="h",
                                  event_keep="1", event_visible_sec="1",
                                  event_work_state_file="w")
        self.assertEqual(len(calls), 2)

    def test_serve_exits_when_the_worker_is_gone(self):
        """#675 P1: a reparented renderer must not keep drawing/spawning."""
        renders = []
        ppids = iter([500, 500, 1])  # captured parent, still parent, reparented

        def fake_render(**kwargs):
            renders.append(kwargs)

        with mock.patch.dict(self.module.os.environ, {"SOREN_OPS_REFRESH_SEC": "0"}), \
                mock.patch.object(self.module, "show_status_once", return_value="OPS"), \
                mock.patch.object(self.module, "render", side_effect=fake_render), \
                mock.patch.object(self.module.time, "sleep", side_effect=lambda s: None), \
                mock.patch.object(self.module.os, "getppid", side_effect=lambda: next(ppids)):
            self.module.serve(2, out_file="o", width="1", height="1",
                              event_events_file="e", event_html_file="h",
                              event_keep="1", event_visible_sec="1",
                              event_work_state_file="w")
        # One render while the parent was alive, then the loop returns.
        self.assertEqual(len(renders), 1)

    def test_serve_exits_immediately_when_already_reparented(self):
        """#675 P2: a wrapper killed before the first tick must not orphan us.

        The expected parent pid comes from the wrapper, so a child that was
        reparented before ``serve`` even started still exits without rendering.
        """
        renders = []
        with mock.patch.dict(self.module.os.environ, {"SOREN_OVERLAY_PARENT_PID": "4242",
                                                     "SOREN_OPS_REFRESH_SEC": "0"}), \
                mock.patch.object(self.module.os, "getppid", return_value=1), \
                mock.patch.object(self.module, "show_status_once", return_value="OPS") as producer, \
                mock.patch.object(self.module, "render",
                                  side_effect=lambda **k: renders.append(k)), \
                mock.patch.object(self.module.time, "sleep", side_effect=lambda s: None):
            self.module.serve(2, out_file="o", width="1", height="1",
                              event_events_file="e", event_html_file="h",
                              event_keep="1", event_visible_sec="1",
                              event_work_state_file="w")
        self.assertEqual(renders, [])
        producer.assert_not_called()

    def test_expected_parent_pid_reads_the_wrapper_value(self):
        with mock.patch.dict(self.module.os.environ, {"SOREN_OVERLAY_PARENT_PID": "4242"}):
            self.assertEqual(self.module._expected_parent_pid(), 4242)
        for bad in ("", "abc", "0", "-3"):
            with mock.patch.dict(self.module.os.environ, {"SOREN_OVERLAY_PARENT_PID": bad}):
                self.assertIsNone(self.module._expected_parent_pid())

    def test_render_normalizes_invalid_utf8_instead_of_failing(self):
        fake_dashboard = types.ModuleType("status_dashboard")
        fake_dashboard.render_dashboard_text = lambda: "STATS"
        fake_event = types.ModuleType("generate_event_overlay")
        fake_event.render_event_overlay = lambda *a, **k: None
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            out = tmp / "unified.html"
            env = {
                "SHOW_STATUS_OVERLAY_HTML_FILE": str(tmp / "ops.html"),
                "STATUS_OVERLAY_HTML_FILE": str(tmp / "stats.html"),
            }
            with mock.patch.dict(sys.modules, {"status_dashboard": fake_dashboard,
                                               "generate_event_overlay": fake_event}), \
                    mock.patch.dict(self.module.os.environ, env, clear=False), \
                    mock.patch.object(self.module, "refresh_viewer_chat_monitor_if_changed",
                                      lambda *a, **k: None):
                self.module.render(
                    "OPS " + b"\xff\xfe".decode("utf-8", "surrogateescape") + " bad",
                    str(out), "1120", "980", str(tmp / "ev.jsonl"), str(tmp / "event.html"),
                    "180", "18", str(tmp / "work.json"),
                )
            html = out.read_text(encoding="utf-8")
            self.assertIn("SOREN CONTROL DECK", html)
            self.assertNotIn("\udcff", html)

    def test_render_writes_unified_and_legacy_files(self):
        fake_dashboard = types.ModuleType("status_dashboard")
        fake_dashboard.render_dashboard_text = lambda: "STATS"
        fake_event = types.ModuleType("generate_event_overlay")
        fake_event.render_event_overlay = lambda *a, **k: None
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            out = tmp / "unified.html"
            env = {
                "SHOW_STATUS_OVERLAY_HTML_FILE": str(tmp / "ops.html"),
                "STATUS_OVERLAY_HTML_FILE": str(tmp / "stats.html"),
            }
            with mock.patch.dict(sys.modules, {"status_dashboard": fake_dashboard,
                                               "generate_event_overlay": fake_event}), \
                    mock.patch.dict(self.module.os.environ, env, clear=False), \
                    mock.patch.object(self.module, "refresh_viewer_chat_monitor_if_changed",
                                      lambda *a, **k: None):
                self.module.render(
                    "\x1b[32mOK\x1b[0m", str(out), "1120", "980",
                    str(tmp / "ev.jsonl"), str(tmp / "event.html"), "180", "18",
                    str(tmp / "work.json"),
                )
            html = out.read_text(encoding="utf-8")
            self.assertIn('http-equiv="refresh" content="2"', html)
            self.assertIn("SOREN CONTROL DECK", html)
            self.assertIn("color:#22c55e", html)
            self.assertTrue((tmp / "ops.html").is_file())
            self.assertTrue((tmp / "stats.html").is_file())

    def test_direct_script_invocation_keeps_canonical_and_runtime_roots_importable(self):
        # The watcher may execute the canonical file directly.  It must add
        # docich's root/src for canonical helpers and promote the game runtime
        # root for status_dashboard/generate_event_overlay.
        text = (ROOT / "lib" / "soren_overlay_render.py").read_text(encoding="utf-8")
        self.assertIn("_CHECKOUT_ROOT", text)
        self.assertIn("_RUNTIME_ROOT", text)
        self.assertIn("_append_import_root(_CHECKOUT_ROOT / \"src\")", text)
        self.assertIn("_promote_import_root(_RUNTIME_ROOT)", text)

    def test_runtime_root_prefers_explicit_soren_root_with_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "status_dashboard.py").write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"SOREN_ROOT": str(root), "ELOOP_LIB_DIR": ""}):
                self.assertEqual(self.module._runtime_root(), root.resolve())

    def test_show_status_uses_absoluteProducer_when_cwd_is_not_runtime_root(self):
        calls = {}

        class Proc:
            stdout = b"OPS\n"

        def fake_run(args, **kwargs):
            calls["args"] = args
            return Proc()

        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp).resolve()
            with mock.patch.object(self.module, "_RUNTIME_ROOT", runtime), \
                    mock.patch.object(self.module.Path, "cwd", return_value=Path("/")), \
                    mock.patch.object(self.module.subprocess, "run", side_effect=fake_run):
                self.assertEqual(self.module.show_status_once(), "OPS\n")
        self.assertEqual(calls["args"], [str(runtime / "show_status.sh"), "--once"])

    def test_direct_canonical_execution_imports_runtime_producers(self):
        """End-to-end path separation: docich code, Soviet runtime producers."""
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            runtime.mkdir()
            (runtime / "status_dashboard.py").write_text(
                "def render_dashboard_text():\n    return 'STATS-RUNTIME'\n",
                encoding="utf-8",
            )
            (runtime / "generate_event_overlay.py").write_text(
                "def render_event_overlay(*args, **kwargs):\n    return None\n",
                encoding="utf-8",
            )
            show_status = runtime / "show_status.sh"
            show_status.write_text("#!/bin/sh\nprintf 'OPS-RUNTIME\\n'\n", encoding="utf-8")
            show_status.chmod(0o755)
            out = Path(tmp) / "unified.html"
            env = dict(os.environ)
            env["SOREN_ROOT"] = str(runtime)
            env["SHOW_STATUS_OVERLAY_HTML_FILE"] = str(Path(tmp) / "ops.html")
            env["STATUS_OVERLAY_HTML_FILE"] = str(Path(tmp) / "stats.html")
            env.pop("ELOOP_LIB_DIR", None)
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "lib" / "soren_overlay_render.py"),
                    "once",
                    str(out), "1120", "980",
                    str(Path(tmp) / "events.jsonl"), str(Path(tmp) / "event.html"),
                    "180", "18", str(Path(tmp) / "work.json"),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            html = out.read_text(encoding="utf-8")
            self.assertIn("OPS-RUNTIME", html)
            self.assertIn("STATS-RUNTIME", html)


if __name__ == "__main__":
    unittest.main()
