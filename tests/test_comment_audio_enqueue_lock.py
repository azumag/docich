import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
OUTBOUND = ROOT / "lib" / "outbound_queue.sh"


class CommentAudioEnqueueLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.queue = self.work / "comment queue"
        self.env = os.environ.copy()
        for name in list(self.env):
            if name.startswith("COMMENT_"):
                self.env.pop(name)
        self.env.update(
            COMMENT_QUEUE_DIR=str(self.queue),
        )

    def shell(self, command):
        return subprocess.run(
            ["bash", "-c", f"source {str(OUTBOUND)!r}; " + command],
            cwd=self.work,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def test_release_after_token_loss_does_not_remove_recreated_lock(self):
        result = self.shell(
            '_comment_audio_lock_acquire || exit 1; '
            'lock="$_COMMENT_AUDIO_LOCK_DIR"; token="$_COMMENT_AUDIO_LOCK_TOKEN"; '
            'rm -f "$lock/$token"; rmdir "$lock"; mkdir "$lock"; '
            '_comment_audio_lock_release; '
            '[ -d "$lock" ] || exit 42; rmdir "$lock"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_stale_tokenized_lock_is_recovered(self):
        lock = self.queue / ".enqueue.lock"
        self.queue.mkdir(parents=True)
        lock.mkdir()
        token = lock / ".owner.stale"
        token.write_text("stale\n", encoding="utf-8")
        old = time.time() - 60
        os.utime(token, (old, old))
        os.utime(lock, (old, old))
        result = self.shell(
            '_comment_audio_lock_acquire || exit 1; '
            'lock="$_COMMENT_AUDIO_LOCK_DIR"; token="$_COMMENT_AUDIO_LOCK_TOKEN"; '
            '[ "$token" != .owner.stale ] || exit 42; '
            '_comment_audio_lock_release; [ ! -e "$lock" ]'
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_critical_sections_do_not_overlap_after_stale_recovery(self):
        lock = self.queue / ".enqueue.lock"
        self.queue.mkdir(parents=True)
        lock.mkdir()
        old = time.time() - 60
        os.utime(lock, (old, old))
        script = (
            'source "$1"; '
            'for round in 1 2; do '
            'if _comment_audio_lock_acquire; then '
            'printf "%s start\\n" "$(date +%s%N)" >> "$LOCK_LOG"; '
            'sleep 0.03; '
            'printf "%s end\\n" "$(date +%s%N)" >> "$LOCK_LOG"; '
            '_comment_audio_lock_release; '
            'else printf "lock_failed\\n" >> "$LOCK_LOG"; fi; '
            'done'
        )
        children = []
        logs = []
        for index in range(8):
            log = self.work / f"worker-{index}.log"
            logs.append(log)
            env = self.env.copy()
            env["LOCK_LOG"] = str(log)
            children.append(subprocess.Popen(
                ["bash", "-c", script, "test", str(OUTBOUND)],
                cwd=self.work,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ))
        for child in children:
            _stdout, stderr = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0, stderr)

        events = []
        acquired = 0
        for log in logs:
            for line in log.read_text(encoding="utf-8").splitlines():
                self.assertNotEqual(line, "lock_failed")
                stamp, kind = line.split()
                events.append((int(stamp), kind))
                acquired += kind == "start"
        self.assertEqual(acquired, 16)
        active = 0
        for _stamp, kind in sorted(events):
            active += 1 if kind == "start" else -1
            self.assertLessEqual(active, 1)


if __name__ == "__main__":
    unittest.main()
