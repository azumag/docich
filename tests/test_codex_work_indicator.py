"""Ownership and runtime-state contracts for the work indicator helper."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "codex_work_indicator.sh"


def make_runtime(root: Path, capture: Path) -> None:
    (root / "core").mkdir(parents=True)
    (root / "core" / "config.sh").write_text(
        'CODEX_WORK_OVERLAY_STATE_FILE="$ELOOP_LIB_DIR/tmp/state/codex_work_indicator.json"\n'
        'EVENT_OVERLAY_HTML_FILE="$ELOOP_LIB_DIR/tmp/state/event_overlay.html"\n'
        'COMMENT_GEN_STATE_FILE="$ELOOP_LIB_DIR/tmp/state/.comment_gen_state"\n'
        'RADIO_STATE_FILE="$ELOOP_LIB_DIR/tmp/state/.radio_state"\n'
        'EVENT_OVERLAY_EVENTS_FILE="$ELOOP_LIB_DIR/tmp/state/overlay_events.jsonl"\n'
        'EVENT_OVERLAY_KEEP_EVENTS=180\n'
        'EVENT_OVERLAY_VISIBLE_SEC=18\n',
        encoding="utf-8",
    )
    (root / "generate_event_overlay.py").write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "capture = os.environ.get('EVENT_OVERLAY_CAPTURE')\n"
        "if capture:\n"
        "    with open(capture, 'a', encoding='utf-8') as fh:\n"
        "        fh.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'base': os.environ.get('EVENT_OVERLAY_STATE_BASE')}, ensure_ascii=False) + '\\n')\n"
        "out = Path(sys.argv[2])\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_text('<html>event</html>', encoding='utf-8')\n",
        encoding="utf-8",
    )


class CodexWorkIndicatorOwnershipTests(unittest.TestCase):
    def test_script_separates_canonical_home_from_runtime_root(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('RUNTIME_ROOT_RAW="${SOREN_ROOT:-${ELOOP_LIB_DIR:-$SCRIPT_DIR}}"', text)
        self.assertIn('cd "$RUNTIME_ROOT"', text)
        self.assertIn('export ELOOP_LIB_DIR SOREN_ROOT', text)
        self.assertIn('source "$ELOOP_LIB_DIR/core/config.sh"', text)
        self.assertNotIn('cd "$(dirname "$0")"', text)

    def test_audio_and_renderer_contracts_stay_with_canonical_implementation(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('WORK_AUDIO_MIN_INTERVAL_SEC:-900', text)
        self.assertIn('WORK_AUDIO_COMPLETION_MIN_SEC:-180', text)
        self.assertIn('_w_text="${_w_body:-$_w_title}"', text)
        self.assertIn('python3 "$ELOOP_LIB_DIR/generate_event_overlay.py"', text)
        self.assertIn('"$CODEX_WORK_OVERLAY_STATE_FILE"', text)
        self.assertNotIn('現在、%sの作業を進めています', text)

    def test_start_stop_and_status_use_runtime_state_and_event_renderer(self):
        with tempfile.TemporaryDirectory(prefix="docich-work-indicator-") as tmp_raw:
            tmp = Path(tmp_raw)
            runtime = tmp / "runtime"
            capture = tmp / "event-capture.jsonl"
            runtime.mkdir()
            make_runtime(runtime, capture)
            env = dict(os.environ)
            env.update({
                "SOREN_ROOT": str(runtime),
                "EVENT_OVERLAY_CAPTURE": str(capture),
                "HOME": str(tmp / "home"),
            })
            start = subprocess.run(
                ["bash", str(SCRIPT), "start", "作業題", "本文"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(start.returncode, 0, start.stdout + start.stderr)
            state_file = runtime / "tmp" / "state" / "codex_work_indicator.json"
            state = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertIs(state["active"], True)
            self.assertEqual(state["title"], "作業題")
            self.assertEqual(state["body"], "本文")
            events = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["cwd"], str(runtime.resolve()))
            self.assertEqual(events[0]["base"], str(runtime.resolve()))
            self.assertEqual(Path(events[0]["argv"][1]), runtime.resolve() / "tmp" / "state" / "event_overlay.html")

            stop = subprocess.run(
                ["bash", str(SCRIPT), "stop"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
            self.assertFalse(state_file.exists())
            events = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(events), 2)

            status = subprocess.run(
                ["bash", str(SCRIPT), "status"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
            self.assertEqual(json.loads(status.stdout), {"active": False})
            events = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(events), 2)


if __name__ == "__main__":
    unittest.main()
