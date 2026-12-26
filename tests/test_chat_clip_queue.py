from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib" / "chat_clip_queue.sh"


class ChatClipQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        for rel in (
            "tmp/clip_queue/done",
            "tmp/clip_queue/failed",
            "tmp/markers",
            "tmp/debug",
            "tmp/state",
            "tools",
        ):
            (self.work / rel).mkdir(parents=True, exist_ok=True)
        (self.work / "tools" / "record_clip_queue.py").write_text(
            "from pathlib import Path\n"
            "with Path('record_adapter_calls.txt').open('a') as fh:\n"
            "    fh.write('process\\n')\n",
            encoding="utf-8",
        )
        clip = self.work / "twitch_clip.sh"
        clip.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$2\" >> clip_calls.txt\n"
            "IFS=, read -r -a codes <<< \"${CLIP_TEST_RCS:-0}\"\n"
            "count=$(wc -l < clip_calls.txt)\n"
            "idx=$((count - 1))\n"
            "[ \"$idx\" -lt \"${#codes[@]}\" ] || idx=$((${#codes[@]} - 1))\n"
            "exit \"${codes[$idx]}\"\n",
            encoding="utf-8",
        )
        clip.chmod(0o755)

    def enqueue(self, name: str, kind: str = "soviet", **extras):
        event = {"event_msg": "celebration", "game_id": "42", "delay": 0, "event_kind": kind}
        event.update(extras)
        (self.work / "tmp/clip_queue" / f"{name}.json").write_text(json.dumps(event), encoding="utf-8")

    def run_queue(self, ticks: int = 1, env_extra: dict[str, str] | None = None):
        env = dict(os.environ)
        env.update(env_extra or {})
        command = (
            "CLIP_QUEUE_DIR=tmp/clip_queue\n"
            "CLIP_QUEUE_DONE_DIR=tmp/clip_queue/done\n"
            "TMP_MARKERS_DIR=tmp/markers\n"
            "TMP_DEBUG_DIR=tmp/debug\n"
            "_log() { :; }\n"
            f"source {str(LIB)!r}\n"
            + "_process_clip_queue\n" * ticks
        )
        return subprocess.run(
            ["bash", "-c", command], cwd=self.work, env=env, capture_output=True, text=True, timeout=20
        )

    def calls(self):
        path = self.work / "clip_calls.txt"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def assert_ok(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_general_clip_does_not_suppress_later_soviet(self):
        self.enqueue("001", "generic")
        self.enqueue("002", "soviet")
        self.enqueue("003", "soviet")
        self.assert_ok(self.run_queue())
        self.assertEqual(self.calls(), ["generic", "soviet"])
        self.assertEqual(len(list((self.work / "tmp/clip_queue/done").glob("*.json"))), 3)

    def test_soviet_clip_suppresses_later_high_score(self):
        self.enqueue("001", "soviet")
        self.enqueue("002", "generic")
        self.assert_ok(self.run_queue())
        self.assertEqual(self.calls(), ["soviet"])

    def test_retryable_failure_keeps_event_then_succeeds(self):
        self.enqueue("001")
        result = self.run_queue(env_extra={"CLIP_TEST_RCS": "75,0"})
        self.assert_ok(result)
        pending = self.work / "tmp/clip_queue/001.json"
        self.assertEqual(json.loads(pending.read_text(encoding="utf-8"))["attempts"], 1)
        self.assertFalse((self.work / "tmp/markers/.twitch_clip_game_42_soviet").exists())
        result = self.run_queue(env_extra={"CLIP_TEST_RCS": "75,0"})
        self.assert_ok(result)
        self.assertEqual(self.calls(), ["soviet", "soviet"])
        self.assertTrue((self.work / "tmp/clip_queue/done/001.json").exists())

    def test_invalid_json_cannot_reuse_preceding_event(self):
        self.enqueue("001")
        (self.work / "tmp/clip_queue/002.json").write_text("{", encoding="utf-8")
        self.assert_ok(self.run_queue())
        self.assertEqual(self.calls(), ["soviet"])
        self.assertTrue((self.work / "tmp/clip_queue/failed/002.json").exists())

    def test_active_yield_discards_game_events_but_keeps_record_events(self):
        expires = int(time.time()) + 600
        (self.work / "tmp/state/broadcast_yield.json").write_text(
            json.dumps({"active": True, "corner": "weather", "expires_at": expires}), encoding="utf-8"
        )
        self.enqueue("001", "generic")
        self.enqueue("record_abc", "record", game_id="")
        self.assert_ok(self.run_queue())
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.work / "tmp/clip_queue/001.json").exists())
        self.assertTrue((self.work / "tmp/clip_queue/record_abc.json").exists())
        self.assertEqual((self.work / "record_adapter_calls.txt").exists(), False)

    def test_record_adapter_is_invoked_before_game_queue_processing(self):
        self.enqueue("001", "generic")
        self.assert_ok(self.run_queue())
        self.assertEqual((self.work / "record_adapter_calls.txt").read_text(encoding="utf-8"), "process\n")


if __name__ == "__main__":
    unittest.main()
