"""Ownership and runtime-root contracts for the unified overlay worker."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "generate_soren_overlay.sh"
ENTRY = ROOT / "lib" / "overlay_soren_render_entry.py"


class SorenOverlayWorkerOwnershipTest(unittest.TestCase):
    def test_shell_separates_canonical_home_from_runtime_root(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('RUNTIME_ROOT_RAW="${SOREN_ROOT:-${ELOOP_LIB_DIR:-$SCRIPT_DIR}}"', text)
        self.assertIn('cd "$RUNTIME_ROOT"', text)
        self.assertIn('export ELOOP_LIB_DIR SOREN_ROOT', text)
        self.assertIn('OVERLAY_RENDER_ENTRY="$SCRIPT_DIR/lib/overlay_soren_render_entry.py"', text)
        self.assertIn('python3 "$OVERLAY_RENDER_ENTRY" once "${_OVERLAY_ARGS[@]}"', text)
        self.assertIn('python3 "$OVERLAY_RENDER_ENTRY" serve "$interval" "${_OVERLAY_ARGS[@]}"', text)
        self.assertNotIn('python3 lib/overlay_soren_render_entry.py', text)
        self.assertIn('tmux_script="$(printf \'%q\' "$SCRIPT_DIR/generate_soren_overlay.sh")"', text)
        self.assertIn('tmux_cwd="$(printf \'%q\' "$RUNTIME_ROOT")"', text)
        self.assertIn("exec $tmux_script watch $interval", text)
        self.assertNotIn("cd '$PWD'", text)


    def test_ops_refresh_and_yield_gate_contracts_stay_with_canonical_worker(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('SOREN_OPS_REFRESH_SEC="${SOREN_OPS_REFRESH_SEC:-10}"', text)
        self.assertIn("export SOREN_OPS_REFRESH_SEC", text)
        render_pos = text.index("render_once() {")
        gate_pos = text.index("broadcast_yield_active", render_pos)
        self.assertLess(render_pos, gate_pos)
        self.assertIn('broadcast_yield_audit "generate_soren_overlay" "render_suppressed"', text)
        self.assertIn("return 0", text[gate_pos:text.index("_ensure_overlay_dirs", gate_pos)])

    def test_watch_loop_removes_per_tick_interpreter_and_sleep(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("<<'PY'", text)
        self.assertNotIn('sleep "$interval"', text)
        watch = text.split("watch)", 1)[1].split("start)", 1)[0]
        self.assertIn('python3 "$OVERLAY_RENDER_ENTRY" serve "$interval"', watch)
        self.assertIn("_overlay_render_pid=$!", watch)
        self.assertIn("trap '_overlay_stop_renderer' TERM INT EXIT", watch)
        self.assertIn('wait "$_overlay_render_pid"', watch)
        self.assertIn('SOREN_OVERLAY_PARENT_PID="$$"', watch)

    def test_parent_directories_are_created_once_before_render_loop(self):
        text = SCRIPT.read_text(encoding="utf-8")
        setup_pos = text.index("_ensure_overlay_dirs() {")
        render_pos = text.index("render_once() {")
        self.assertLess(setup_pos, render_pos)
        setup = text[setup_pos:render_pos]
        self.assertIn('mkdir -p "${_overlay_dirs[@]}"', setup)
        self.assertIn("_OVERLAY_DIRS_READY=1", setup)
        self.assertIn("_ensure_overlay_dirs", text[render_pos:])
        render = text.split("render_once() {", 1)[1]
        self.assertNotIn('dirname "$out_file"', render)
        self.assertNotIn("chmod 644 ", render)

    def test_entrypoint_promotes_runtime_root_before_runtime_imports(self):
        text = ENTRY.read_text(encoding="utf-8")
        self.assertIn('RUNTIME_ROOT = _runtime_root()', text)
        self.assertIn('_append_import_root(CHECKOUT_ROOT)', text)
        self.assertIn('_promote_import_root(RUNTIME_ROOT)', text)
        self.assertLess(text.index('_promote_import_root(RUNTIME_ROOT)'), text.index('import status_dashboard'))
        self.assertLess(text.index('install_machine_row_preservation(status_dashboard)'), text.index('return soren_overlay_render.main'))

    def test_once_reaches_the_canonical_entrypoint_from_the_runtime_cwd(self):
        with tempfile.TemporaryDirectory(prefix="docich-soren-overlay-worker-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            fakebin = tmp / "bin"
            capture = tmp / "capture"
            runtime.mkdir()
            fakebin.mkdir()
            (runtime / "eloop_lib.sh").write_text('ELOOP_LIB_DIR="$PWD"\n', encoding="utf-8")
            (runtime / "lib").mkdir()
            (runtime / "lib" / "background_priority.sh").write_text(
                'soren_background_priority() { :; }\n', encoding="utf-8"
            )
            fake_python = fakebin / "python3"
            fake_python.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$PWD\" >\"$PYTHON_CAPTURE\"\n"
                "printf '%s\\n' \"$@\" >>\"$PYTHON_CAPTURE\"\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            env = dict(os.environ)
            env.update({
                "SOREN_ROOT": str(runtime),
                "PATH": f"{fakebin}:{env.get('PATH', os.defpath)}",
                "PYTHON_CAPTURE": str(capture),
                "SOREN_OVERLAY_HTML_FILE": str(runtime / "tmp" / "state" / "soren_overlay.html"),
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
            lines = capture.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], str(runtime.resolve()))
            args = lines[1:]
            self.assertEqual(args[0], str(ENTRY))
            self.assertEqual(args[1], "once")


if __name__ == "__main__":
    unittest.main()
