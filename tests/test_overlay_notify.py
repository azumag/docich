from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "lib" / "overlay_notify.sh"
OVERLAY_QUEUE = ROOT / "src" / "docich" / "overlay_queue.py"


def write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def prepare_runtime(root: Path, *, legacy_renderer: str | None = None) -> None:
    (root / "core").mkdir(parents=True)
    (root / "tmp/state").mkdir(parents=True)
    (root / "core/config.sh").write_text(
        "TMP_STATE_DIR=tmp/state\n"
        "EVENT_OVERLAY_EVENTS_FILE=\"${EVENT_OVERLAY_EVENTS_FILE:-$ELOOP_LIB_DIR/$TMP_STATE_DIR/overlay_events.jsonl}\"\n"
        "EVENT_OVERLAY_HTML_FILE=\"${EVENT_OVERLAY_HTML_FILE:-$ELOOP_LIB_DIR/$TMP_STATE_DIR/event_overlay.html}\"\n"
        "EVENT_OVERLAY_KEEP_EVENTS=\"${EVENT_OVERLAY_KEEP_EVENTS:-180}\"\n"
        "EVENT_OVERLAY_VISIBLE_SEC=\"${EVENT_OVERLAY_VISIBLE_SEC:-18}\"\n"
        "COMMENT_GEN_STATE_FILE=\"$ELOOP_LIB_DIR/$TMP_STATE_DIR/.comment_gen_state\"\n"
        "RADIO_STATE_FILE=\"$ELOOP_LIB_DIR/$TMP_STATE_DIR/.radio_state\"\n"
        "CODEX_WORK_OVERLAY_STATE_FILE=\"$ELOOP_LIB_DIR/$TMP_STATE_DIR/codex_work_indicator.json\"\n",
        encoding="utf-8",
    )
    if legacy_renderer is None:
        legacy_renderer = (
            "import sys\n"
            "from pathlib import Path\n"
            "events=Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "Path(sys.argv[2]).write_text('LEGACY\\n'+events, encoding='utf-8')\n"
        )
    (root / "generate_event_overlay.py").write_text(legacy_renderer, encoding="utf-8")


def prepare_docich(root: Path, renderer_body: str) -> Path:
    docich = root / "docich"
    package = docich / "src" / "docich"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    shutil.copy2(OVERLAY_QUEUE, package / "overlay_queue.py")
    (package / "broadcast_event_overlay.py").write_text(renderer_body, encoding="utf-8")
    return docich


def command(script: Path, category="worker", title="native") -> list[str]:
    return ["bash", str(script), category, title, "通知本文", "info"]


def env_for(root: Path, docich: Path) -> dict[str, str]:
    return dict(
        os.environ,
        EXPLORE_MODE="0",
        SOREN_ROOT=str(root),
        DOCICH_ROOT=str(docich),
        EVENT_OVERLAY_KEEP_EVENTS="500",
    )


class OverlayNotifyTests(unittest.TestCase):
    def test_appends_once_and_prefers_docich_renderer(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            prepare_runtime(runtime)
            docich = prepare_docich(
                base,
                "import sys\n"
                "from pathlib import Path\n"
                "Path(sys.argv[2]).write_text('DOCICH-RENDERED', encoding='utf-8')\n",
            )
            result = subprocess.run(
                command(SCRIPT, title="owned"), env=env_for(runtime, docich), capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            html = runtime / "tmp/state/event_overlay.html"
            self.assertEqual(html.read_text(encoding="utf-8"), "DOCICH-RENDERED")
            rows = (runtime / "tmp/state/overlay_events.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)
            self.assertEqual(json.loads(rows[0])["title"], "owned")

    def test_broken_docich_renderer_fails_closed_without_duplicate_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            prepare_runtime(runtime)
            docich = prepare_docich(base, "import sys; sys.exit(17)\n")
            result = subprocess.run(
                command(SCRIPT, title="fallback"), env=env_for(runtime, docich), capture_output=True, timeout=10
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"falling back to legacy", result.stderr)
            html_path = runtime / "tmp/state/event_overlay.html"
            if html_path.exists():
                self.assertNotIn("LEGACY", html_path.read_text(encoding="utf-8"))
            rows = (runtime / "tmp/state/overlay_events.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)

    def test_missing_docich_renderer_fails_closed_without_legacy_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            prepare_runtime(runtime)
            docich = prepare_docich(base, "import sys\n")
            (docich / "src/docich/broadcast_event_overlay.py").unlink()
            result = subprocess.run(
                command(SCRIPT), env=env_for(runtime, docich), capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 78)
            self.assertIn(b"docich renderer unavailable", result.stderr)
            html_path = runtime / "tmp/state/event_overlay.html"
            if html_path.exists():
                self.assertNotIn("LEGACY", html_path.read_text(encoding="utf-8"))

    def test_unknown_category_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            prepare_runtime(runtime)
            docich = prepare_docich(base, "import sys\n")
            result = subprocess.run(
                command(SCRIPT, category="improve"), env=env_for(runtime, docich), capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(b"unknown category", result.stderr)
            self.assertFalse((runtime / "tmp/state/overlay_events.jsonl").exists())

    def test_lock_timeout_does_not_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            prepare_runtime(runtime)
            docich = prepare_docich(base, "import sys\n")
            events = runtime / "tmp/state/overlay_events.jsonl"
            lock_path = events.with_name(events.name + ".lock")
            with lock_path.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                result = subprocess.run(
                    command(SCRIPT), env=env_for(runtime, docich), capture_output=True, timeout=10
                )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"another overlay edit in progress", result.stderr)
            self.assertFalse(events.exists())

    def test_active_broadcast_yield_suppresses_before_queue_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            prepare_runtime(runtime)
            (runtime / "lib").mkdir()
            shutil.copy2(ROOT / "lib" / "broadcast_yield.sh", runtime / "lib" / "broadcast_yield.sh")
            (runtime / "tmp/state/broadcast_yield.json").write_text(
                json.dumps({"active": True, "expires_at": 4102444800}), encoding="utf-8"
            )
            docich = prepare_docich(base, "import sys\n")
            result = subprocess.run(
                command(SCRIPT), env=env_for(runtime, docich), capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertFalse((runtime / "tmp/state/overlay_events.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
