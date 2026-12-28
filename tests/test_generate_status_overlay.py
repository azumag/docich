"""Ownership and rendering contracts for the legacy status overlay worker."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "generate_status_overlay.sh"
sys.path.insert(0, str(ROOT / "src"))
from docich.soren_corner_text import render_docich_corner_stats  # noqa: E402


def make_runtime(root: Path) -> None:
    (root / "lib").mkdir(parents=True)
    (root / "eloop_lib.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    (root / "status_dashboard.py").write_text(
        "def render_dashboard_text():\n"
        "    return open(os.environ.get('STATUS_DASHBOARD_FIXTURE', '/dev/null'), encoding='utf-8').read()\n"
        "import os\n",
        encoding="utf-8",
    )
    (root / "lib" / "overlay_machine_rows.py").write_text(
        "def install_machine_row_preservation(module):\n    return module\n",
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
        "render_game_dashboard = _module.render_game_dashboard\n",
        encoding="utf-8",
    )


def render_python() -> str:
    return SCRIPT.read_text(encoding="utf-8").split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]


def render_html(runtime: Path, output: Path, raw: str, extra_env: dict | None = None) -> str:
    env = dict(os.environ, STATUS_OVERLAY_RAW=raw)
    if extra_env:
        env.update(extra_env)
    subprocess.run(
        [sys.executable, "-", str(output), "560", "820"],
        input=render_python(),
        text=True,
        cwd=runtime,
        env=env,
        check=True,
    )
    return output.read_text(encoding="utf-8")


class GenerateStatusOverlayOwnershipTests(unittest.TestCase):
    def test_script_separates_canonical_home_from_runtime_root(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('RUNTIME_ROOT_RAW="${SOREN_ROOT:-${ELOOP_LIB_DIR:-$SCRIPT_DIR}}"', text)
        self.assertIn('cd "$RUNTIME_ROOT"', text)
        self.assertIn('export ELOOP_LIB_DIR SOREN_ROOT', text)
        self.assertLess(text.index('cd "$RUNTIME_ROOT"'), text.index('[ -f .env ]'))
        self.assertNotIn('cd "$(dirname "$0")"', text)

    def test_renderer_supervision_and_dashboard_contracts_remain_in_canonical(self):
        text = SCRIPT.read_text(encoding="utf-8")
        gate_pos = text.index("broadcast_yield_active")
        render_pos = text.index("render_once()")
        self.assertGreater(gate_pos, render_pos)
        self.assertIn("render_suppressed", text)
        self.assertIn("from lib.overlay_machine_rows import install_machine_row_preservation", text)
        self.assertIn("install_machine_row_preservation(status_dashboard)", text)
        self.assertIn("print(status_dashboard.render_dashboard_text())", text)
        self.assertIn("ansi_to_html", text)
        self.assertIn("STATUS_OVERLAY_RAW", text)
        self.assertIn("status_overlay_watch.pid", text)
        self.assertIn("status_overlay.log", text)
        self.assertIn("soren_status_overlay", text)
        self.assertIn("tmux new-session", text)
        self.assertIn('tmux_script="$(printf \'%q\' "$SCRIPT_DIR/generate_status_overlay.sh")"', text)
        self.assertIn('tmux_cwd="$(printf \'%q\' "$RUNTIME_ROOT")"', text)
        self.assertIn("exec $tmux_script watch $interval", text)
        self.assertNotIn("cd '$PWD'", text)
        self.assertIn("tmux-start-failed:fallback-nohup", text)
        self.assertIn("nohup", text)
        self.assertNotIn("STATUS_DASHBOARD_TOP_PANEL=ai_backoff", text)

    def test_start_quotes_runtime_and_canonical_script_for_tmux(self):
        with tempfile.TemporaryDirectory(prefix="docich-status-overlay-start-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime o'clock"
            runtime.mkdir()
            make_runtime(runtime)
            fakebin = tmp / "bin"
            fakebin.mkdir()
            capture = tmp / "tmux-command"
            started = tmp / "tmux-started"
            fake_tmux = fakebin / "tmux"
            fake_tmux.write_text(
                "\n".join([
                    "#!/bin/sh",
                    'if [ "$1" = has-session ]; then',
                    '  [ -f "$TMUX_STARTED" ]',
                    '  exit $?',
                    'fi',
                    'if [ "$1" = new-session ]; then',
                    '  for arg; do last=$arg; done',
                    '  printf \'%s\\n\' "$last" >"$TMUX_CAPTURE"',
                    '  : >"$TMUX_STARTED"',
                    '  exit 0',
                    'fi',
                    'if [ "$1" = display-message ]; then',
                    '  printf \'4242\\n\'',
                    '  exit 0',
                    'fi',
                    'exit 0',
                ]) + "\n",
                encoding="utf-8",
            )
            fake_tmux.chmod(0o755)
            env = dict(os.environ)
            env.update({
                "SOREN_ROOT": str(runtime),
                "PATH": f"{fakebin}:{env.get('PATH', os.defpath)}",
                "TMUX_CAPTURE": str(capture),
                "TMUX_STARTED": str(started),
            })
            result = subprocess.run(
                ["bash", str(SCRIPT), "start"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("started:4242", result.stdout)
            command = capture.read_text(encoding="utf-8").strip()
            escaped_runtime = str(runtime.resolve()).replace(" ", "\\ ").replace("'", "\\'")
            escaped_script = str(SCRIPT).replace(" ", "\\ ").replace("'", "\\'")
            self.assertIn(f"cd {escaped_runtime} ", command)
            self.assertIn(f"exec {escaped_script} watch 2 >> tmp/debug/status_overlay.log 2>&1", command)
            self.assertNotIn("./generate_status_overlay.sh", command)
            syntax = subprocess.run(
                ["bash", "-n", "-c", command], capture_output=True, text=True, check=False
            )
            self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_once_renders_runtime_dashboard_into_runtime_html(self):
        with tempfile.TemporaryDirectory(prefix="docich-status-overlay-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            raw = "┌───────────────┐\n│ SOREN/OBS    │\n└───────────────┘\nScore Timeline"
            fixture = tmp / "dashboard.txt"
            fixture.write_text(raw, encoding="utf-8")
            output = runtime / "tmp" / "state" / "status_overlay.html"
            env = dict(os.environ)
            env.update({
                "SOREN_ROOT": str(runtime),
                "STATUS_DASHBOARD_FIXTURE": str(fixture),
                "STATUS_OVERLAY_HTML_FILE": str(output),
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
            self.assertIn("GAME PERFORMANCE", html)
            self.assertIn('<span class="rail-only">', html)
            self.assertIn("Score Timeline", html)
            self.assertFalse((ROOT / "tmp" / "state" / "status_overlay.html").exists())

    def test_corner_graph_is_not_hidden_after_closed_backoff_box(self):
        with tempfile.TemporaryDirectory(prefix="docich-status-render-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            backoff = ["┌── AI BACKOFF ──┐", "│ no backoff    │", "└───────────────┘", ""]
            corner = {
                "kind": "retro",
                "label": "RETRO",
                "status": "active",
                "game": "robots",
                "scores": [{"score": score} for score in [2, 10, 5, 30]],
                "session_matches": 4,
                "target_matches": 4,
            }
            raw = "\n".join(backoff + render_docich_corner_stats(corner))
            html = render_html(runtime, tmp / "overlay.html", raw)
            self.assertNotIn('<span class="rail-only">', html)
            self.assertIn("Score Timeline", html)
            self.assertIn("Stats: 4 results", html)

    def test_regular_soren_header_box_is_hidden_but_kept_as_text(self):
        with tempfile.TemporaryDirectory(prefix="docich-status-render-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            html = render_html(
                runtime,
                tmp / "overlay.html",
                "┌───────────────┐\n│ SOREN/OBS    │\n└───────────────┘\nScore Timeline",
            )
            self.assertIn('<span class="rail-only">', html)
            self.assertIn('</span>\nScore Timeline', html)

    def test_refresh_seconds_invalid_values_fall_back_and_positive_values_clamp(self):
        with tempfile.TemporaryDirectory(prefix="docich-status-refresh-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            runtime.mkdir()
            make_runtime(runtime)
            for raw, expected in (("", "2"), ("abc", "2"), ("nan", "2"), ("0", "1"), ("7", "7")):
                html = render_html(
                    runtime,
                    tmp / "overlay.html",
                    "Score Timeline",
                    {"STATUS_OVERLAY_REFRESH_SEC": raw},
                )
                self.assertIn(f'<meta http-equiv="refresh" content="{expected}">', html)


if __name__ == "__main__":
    unittest.main()
