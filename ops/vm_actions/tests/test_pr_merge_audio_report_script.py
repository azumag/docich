import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "ops/vm_actions/report_pr_merge_audio.sh"
QUEUE_LIB = ROOT / "games/soviet_now/lib/outbound_queue.sh"

STUB_QUEUE_LIB = """
enqueue_audio_text() {
	local text="${1:-}" source="${2:-unknown}"
	local queue_dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}"
	[ -n "$text" ] || return 1
	mkdir -p "$queue_dir"
	local f="${queue_dir}/comment_announce_$(date +%s%N)_${source}.txt"
	printf '%s\\n' "$text" > "${f}.tmp" && mv "${f}.tmp" "${f}"
}
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "needs /proc and GNU userland")
class ReportScriptRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.soren = self.tmp / "soren"
        (self.soren / "lib").mkdir(parents=True)
        (self.soren / "workers").mkdir()
        (self.soren / "tmp/state").mkdir(parents=True)
        if QUEUE_LIB.exists():  # real function when the submodule is checked out
            shutil.copy(QUEUE_LIB, self.soren / "lib/outbound_queue.sh")
        else:  # CI checks out without submodules: same file contract, no dedup
            (self.soren / "lib/outbound_queue.sh").write_text(STUB_QUEUE_LIB)
        (self.soren / "workers/audio_worker.sh").write_text("#!/bin/bash\nsleep 120\n")
        self.script = self.tmp / "report.sh"
        self.script.write_text(
            SCRIPT.read_text(encoding="utf-8").replace(
                "soren_root=/home/ubuntu/soren", f"soren_root={self.soren}", 1
            )
        )
        self.worker = None

    def tearDown(self):
        if self.worker:
            self.worker.kill()
            self.worker.wait()

    def start_worker(self):
        self.worker = subprocess.Popen(["bash", str(self.soren / "workers/audio_worker.sh")])
        (self.soren / "tmp/state/audio_worker.pid").write_text(f"{self.worker.pid}\n")

    def run_script(self, b64, timeout=20, meta_b64=None):
        assignments = f"TEXT_B64={b64}\n"
        if meta_b64 is not None:
            assignments += f"PR_META_B64={meta_b64}\n"
        payload = assignments + self.script.read_text()
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-euo", "pipefail", "-s"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=timeout,
        )

    @staticmethod
    def b64(text):
        return base64.b64encode(text.encode()).decode()

    def queue_files(self):
        queue = self.soren / "tmp/.comment_queue"
        return sorted(queue.glob("comment_announce_*.txt")) if queue.exists() else []

    def test_queues_exact_text_without_waiting_for_playback(self):
        self.start_worker()
        text = "$(touch /tmp/pwned) `x` ; あいう"
        result = self.run_script(self.b64(text))
        self.assertEqual(result.returncode, 0, result.stderr)
        files = self.queue_files()
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r"_pr_merge_report\.[0-9a-f]{16}\.txt$")
        self.assertEqual(files[0].read_text(), text + "\n")
        self.assertFalse(Path("/tmp/pwned").exists())
        self.assertIn("queued", result.stdout)

    def test_refuses_when_audio_worker_is_not_running(self):
        result = self.run_script(self.b64("こんにちは"))
        self.assertEqual(result.returncode, 66, result.stderr)
        self.assertEqual(self.queue_files(), [])

    def test_enqueue_failure_is_reported(self):
        self.start_worker()
        (self.soren / "lib/outbound_queue.sh").write_text("enqueue_audio_text() { return 1; }\n")
        result = self.run_script(self.b64("積めない文"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("nothing was queued", result.stderr)

    def test_vm_revalidation_rejects_bad_payloads(self):
        self.start_worker()
        for bad in (
            "!!!",
            self.b64(""),
            self.b64("a\x07b"),
            self.b64("あ" * 241),
            "A" * 5000,
            base64.b64encode(b"\xff\xfe").decode(),
        ):
            with self.subTest(bad=bad[:20]):
                self.assertEqual(self.run_script(bad).returncode, 64)

    @staticmethod
    def meta_b64(number=123, audio="プルリクエスト123で、表示を直しました。"):
        meta = {
            "repo": "azumag/docich",
            "number": number,
            "title": f"fix: 表示{number}",
            "merged_at": "2026-12-16T20:00:00Z",
            "audio_text": audio,
        }
        return base64.b64encode(json.dumps(meta, ensure_ascii=False).encode()).decode()

    def recent_file(self):
        return self.soren / "tmp/state/recent_merged_prs.jsonl"

    def recent_rows(self):
        path = self.recent_file()
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_valid_pr_meta_is_recorded_without_blocking_audio_queue(self):
        self.start_worker()
        result = self.run_script(self.b64("読み上げ文"), meta_b64=self.meta_b64())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.queue_files()), 1)
        rows = self.recent_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["repo"], "azumag/docich")
        self.assertEqual(rows[0]["number"], 123)
        self.assertEqual(rows[0]["audio_text"], "プルリクエスト123で、表示を直しました。")

    def test_pr_meta_deduplicates_and_rotates_to_fifty_rows(self):
        self.start_worker()
        rows = []
        for number in range(1, 56):
            rows.append({
                "repo": "azumag/docich",
                "number": number,
                "title": f"old {number}",
                "merged_at": "2026-12-16T19:00:00Z",
                "audio_text": f"old audio {number}",
            })
        self.recent_file().write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        result = self.run_script(self.b64("新しい文"), meta_b64=self.meta_b64(number=55, audio="new audio"))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.recent_rows()
        self.assertEqual(len(rows), 50)
        self.assertNotIn(1, [row["number"] for row in rows])
        self.assertEqual(rows[-1]["number"], 55)
        self.assertEqual(rows[-1]["audio_text"], "new audio")
        self.assertEqual([row["number"] for row in rows].count(55), 1)

    def test_invalid_pr_meta_is_ignored_but_audio_still_queues(self):
        self.start_worker()
        bad = base64.b64encode(json.dumps({
            "repo": "azumag/docich",
            "number": 123,
            "title": "bad\x07title",
            "merged_at": "2026-12-16T20:00:00Z",
            "audio_text": "audio",
        }).encode()).decode()
        result = self.run_script(self.b64("読み上げ文"), meta_b64=bad)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.queue_files()), 1)
        self.assertFalse(self.recent_file().exists())
        self.assertIn("pr metadata was not recorded", result.stderr)

    def test_missing_pr_meta_keeps_backward_compatible_audio_queue(self):
        self.start_worker()
        result = self.run_script(self.b64("従来の文"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.queue_files()), 1)
        self.assertFalse(self.recent_file().exists())


class ReportScriptPolicyTests(unittest.TestCase):
    def test_script_is_fixed_and_treats_text_as_data(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for required in (
            "TEXT_B64",
            "PR_META_B64",
            "DOCICH_RECENT_MERGED_PRS_FILE",
            "rows = rows[-50:]",
            "base64.b64decode(sys.stdin.read(), validate=True)",
            "audio_worker is not running",
            "COMMENT_AUDIO_DEDUP_TTL_SEC=0 enqueue_audio_text",
            "pr_merge_report.$nonce",
            "/dev/urandom",
            "/home/ubuntu/soren",
        ):
            self.assertIn(required, text)
        for forbidden in ("eval ", "sudo", "rm -", "$@", "bash -c", "sh -c"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
