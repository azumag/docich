"""Ownership and rendering contracts for the legacy ops status overlay worker."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "generate_show_status_overlay.sh"


def make_runtime(root: Path) -> None:
    (root / "lib").mkdir(parents=True)
    (root / "eloop_lib.sh").write_text(
        "EVENT_OVERLAY_EVENTS_FILE=\"$ELOOP_LIB_DIR/tmp/state/overlay_events.jsonl\"\n"
        "EVENT_OVERLAY_HTML_FILE=\"$ELOOP_LIB_DIR/tmp/state/event_overlay.html\"\n"
        "EVENT_OVERLAY_KEEP_EVENTS=180\n"
        "EVENT_OVERLAY_VISIBLE_SEC=18\n"
        "CODEX_WORK_OVERLAY_STATE_FILE=\"$ELOOP_LIB_DIR/tmp/state/codex_work_indicator.json\"\n",
        encoding="utf-8",
    )
    (root / "show_status.sh").write_text(
        "#!/usr/bin/env bash\n"
        "printf 'OPS LINE\\n'\n",
        encoding="utf-8",
    )
    (root / "show_status.sh").chmod(0o755)
    (root / "generate_event_overlay.py").write_text(
        "import json, os, sys\n"
        "capture = os.environ.get('EVENT_OVERLAY_CAPTURE')\n"
        "if capture:\n"
        "    with open(capture, 'a', encoding='utf-8') as fh:\n"
        "        fh.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'base': os.environ.get('EVENT_OVERLAY_STATE_BASE')}) + '\\n')\n",
        encoding="utf-8",
    )
    shutil.copyfile(ROOT / "lib" / "overlay_text.py", root / "lib" / "overlay_text.py")
    canonical_cards = ROOT / "src" / "docich" / "broadcast_dashboard_cards.py"
    (root / "lib" / "overlay_dashboard_cards.py").write_text(
        "import importlib.util\n"
        f"_spec = importlib.util.spec_from_file_location('_canonical_cards', {str(canonical_cards)!r})\n"
        "_module = importlib.util.module_from_spec(_spec)\n"
        "_spec.loader.exec_module(_module)\n"
        "dashboard_css = _module.dashboard_css\n"
        "render_ops_dashboard = _module.render_ops_dashboard\n",
        encoding="utf-8",
    )


class GenerateShowStatusOverlayOwnershipTests(unittest.TestCase):
    def test_script_separates_canonical_home_from_runtime_root(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('RUNTIME_ROOT_RAW="${SOREN_ROOT:-${ELOOP_LIB_DIR:-$SCRIPT_DIR}}"', text)
        self.assertIn('cd "$RUNTIME_ROOT"', text)
        self.assertIn('export ELOOP_LIB_DIR SOREN_ROOT', text)
        self.assertLess(text.index('cd "$RUNTIME_ROOT"'), text.index('source ./eloop_lib.sh'))
        self.assertNotIn('cd "$(dirname "$0")"', text)

    def test_renderer_supervision_and_event_indicator_contracts_remain_in_canonical(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("SHOW_STATUS_NO_FLICKER=1 ./show_status.sh --once", text)
        self.assertIn("SHOW_STATUS_OVERLAY_RAW", text)
        self.assertIn("ansi_to_html", text)
        self.assertIn("show_status_overlay_watch.pid", text)
        self.assertIn("show_status_overlay.log", text)
        self.assertIn("soren_show_status_overlay", text)
        self.assertIn("tmux new-session", text)
        self.assertIn('tmux_script="$(printf \'%q\' "$SCRIPT_DIR/generate_show_status_overlay.sh")"', text)
        self.assertIn('tmux_cwd="$(printf \'%q\' "$RUNTIME_ROOT")"', text)
        self.assertIn("exec $tmux_script watch $interval", text)
        self.assertNotIn("cd '$PWD'", text)
        self.assertIn("tmux-start-failed:fallback-nohup", text)
        self.assertIn("tmux kill-session", text)
        self.assertIn("nohup", text)
        self.assertIn("render_event_overlay_indicators", text)
        self.assertIn('python3 "$ELOOP_LIB_DIR/generate_event_overlay.py"', text)
        self.assertIn('"$CODEX_WORK_OVERLAY_STATE_FILE"', text)

    def test_once_renders_runtime_show_status_and_event_indicator(self):
        with tempfile.TemporaryDirectory(prefix="docich-show-status-overlay-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            output = runtime / "tmp" / "state" / "show_status_overlay.html"
            capture = tmp / "event-capture.jsonl"
            env = dict(os.environ)
            env.update({
                "SOREN_ROOT": str(runtime),
                "SHOW_STATUS_OVERLAY_HTML_FILE": str(output),
                "EVENT_OVERLAY_CAPTURE": str(capture),
            })
            result = subprocess.run(
                ["bash", str(SCRIPT), "once"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"generated:{output}", result.stdout)
            html = output.read_text(encoding="utf-8")
            self.assertIn("OPS HEALTH", html)
            self.assertIn("OPS LINE", html)
            events = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["cwd"], str(runtime.resolve()))
            self.assertEqual(events[0]["base"], str(runtime.resolve()))
            self.assertFalse((ROOT / "tmp" / "state" / "show_status_overlay.html").exists())

    def test_rendered_html_escapes_ansi_and_keeps_source_pre_hidden(self):
        with tempfile.TemporaryDirectory(prefix="docich-show-status-render-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            python = SCRIPT.read_text(encoding="utf-8").split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
            output = tmp / "overlay.html"
            env = dict(os.environ, SHOW_STATUS_OVERLAY_RAW="\x1b[31mRED\x1b[0m <tag>")
            subprocess.run(
                [sys.executable, "-", str(output), "520", "980"],
                input=python,
                text=True,
                cwd=runtime,
                env=env,
                check=True,
            )
            html = output.read_text(encoding="utf-8")
            self.assertIn('color:#ef4444', html)
            self.assertIn("RED", html)
            self.assertIn("&lt;tag&gt;", html)
            self.assertIn('class="source-pre"', html)

    def test_refresh_seconds_invalid_values_fall_back_and_positive_values_clamp(self):
        with tempfile.TemporaryDirectory(prefix="docich-show-status-refresh-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            python = SCRIPT.read_text(encoding="utf-8").split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
            output = tmp / "overlay.html"
            for raw, expected in (("", "2"), ("abc", "2"), ("nan", "2"), ("0", "1"), ("7", "7")):
                env = dict(
                    os.environ,
                    SHOW_STATUS_OVERLAY_RAW="OPS LINE",
                    SHOW_STATUS_OVERLAY_REFRESH_SEC=raw,
                )
                subprocess.run(
                    [sys.executable, "-", str(output), "520", "980"],
                    input=python,
                    text=True,
                    cwd=runtime,
                    env=env,
                    check=True,
                )
                html = output.read_text(encoding="utf-8")
                self.assertIn(f'<meta http-equiv="refresh" content="{expected}">', html)


if __name__ == "__main__":
    unittest.main()
