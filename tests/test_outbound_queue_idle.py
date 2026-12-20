import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
OUTBOUND = ROOT / "lib" / "outbound_queue.sh"

QUEUE_DIRS = (
    "pending",
    "processing",
    "sent",
    "failed",
    "unknown",
    "dlq",
    "expired",
    "meta",
    "dedup",
)

REAL_PYTHON3 = os.path.abspath(sys.executable) if sys.executable else shutil.which("python3")
REAL_MKDIR = os.path.realpath(shutil.which("mkdir") or "/bin/mkdir")
DEFAULT_BASH = shutil.which("bash") or "/bin/bash"

_SHELL_PRELUDE = """
reset_logs() { : > "$SHIM_PYTHON3_LOG"; : > "$SHIM_MKDIR_LOG"; }
consume() {
\tif outbound_queue_consume_once; then
\t\trc=0
\telse
\t\trc=$?
\tfi
\tprintf 'CONSUME_RC=%s\\n' "$rc"
}
"""


def _write_shim(path, real_binary, log_env):
    path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> \"${log_env}\"\n"
        f"exec {shlex.quote(real_binary)} \"$@\"\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


class OutboundQueueIdleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.queue = self.work / "queue"

        self.shim_dir = self.work / "shim-bin"
        self.shim_dir.mkdir()
        self.py_log = self.work / "python3.log"
        self.mkdir_log = self.work / "mkdir.log"
        self.py_log.write_text("", encoding="utf-8")
        self.mkdir_log.write_text("", encoding="utf-8")
        _write_shim(self.shim_dir / "python3", REAL_PYTHON3, "SHIM_PYTHON3_LOG")
        _write_shim(self.shim_dir / "mkdir", REAL_MKDIR, "SHIM_MKDIR_LOG")

        self.env = os.environ.copy()
        for name in list(self.env):
            if name.startswith(("OUTBOUND_CHAT_", "YOUTUBE_", "TMP_DEBUG_", "COMMENT_")):
                self.env.pop(name)
        self.env.update(
            {
                "PATH": f"{self.shim_dir}{os.pathsep}{self.env.get('PATH', '')}",
                "OUTBOUND_CHAT_QUEUE_DIR": str(self.queue),
                "OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC": "30",
                "OUTBOUND_CHAT_YOUTUBE_MIRROR_ENABLED": "0",
                "YOUTUBE_CHAT_SEND_ENABLED": "0",
                "TMP_DEBUG_DIR": str(self.work / "debug"),
                "TWITCH_LOG": str(self.work / "twitch.log"),
                "SHIM_PYTHON3_LOG": str(self.py_log),
                "SHIM_MKDIR_LOG": str(self.mkdir_log),
            }
        )
        self.write_twitch_script()

    def write_twitch_script(self):
        script = self.work / "twitch_chat.sh"
        script.write_text(
            "#!/bin/bash\n"
            "set -eu\n"
            '[ "${1:-}" = send ] || exit 2\n'
            "printf '%s\\n' \"${2:-}\" >> \"$TWITCH_LOG\"\n",
            encoding="utf-8",
        )
        script.chmod(0o755)

    def make_queue_dirs(self, queue=None):
        target = queue or self.queue
        for name in QUEUE_DIRS:
            (target / name).mkdir(parents=True, exist_ok=True)
        return target

    def write_pending(self, name, content, queue=None):
        pending = (queue or self.queue) / "pending"
        pending.mkdir(parents=True, exist_ok=True)
        path = pending / name
        path.write_text(content, encoding="utf-8")
        return path

    def run_shell(self, body, *, shell=None, env_extra=None, set_eu=False, failglob=False):
        shell = shell or DEFAULT_BASH
        env = self.env.copy()
        if env_extra:
            env.update(env_extra)
        lines = [
            f"source {shlex.quote(str(OUTBOUND))}",
            _SHELL_PRELUDE,
        ]
        if set_eu:
            lines.append("set -eu")
        if failglob:
            lines.append("shopt -s failglob")
        lines.append(body)
        return subprocess.run(
            [shell, "-c", "\n".join(lines), "test"],
            cwd=self.work,
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=20,
        )

    @staticmethod
    def consume_rcs(result):
        return [int(match) for match in re.findall(r"^CONSUME_RC=(\d+)$", result.stdout, re.M)]

    @staticmethod
    def _log_lines(path):
        try:
            return [line for line in path.read_text(encoding="utf-8").splitlines() if line]
        except FileNotFoundError:
            return []

    def py_calls(self):
        return self._log_lines(self.py_log)

    def mkdir_calls(self):
        return self._log_lines(self.mkdir_log)

    def twitch_lines(self):
        log = self.work / "twitch.log"
        if not log.exists():
            return []
        return log.read_text(encoding="utf-8").splitlines()

    def assert_idle(self, result, *, py=0, mkdir=0):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [1], result.stdout + result.stderr)
        self.assertEqual(len(self.py_calls()), py, self.py_calls())
        self.assertEqual(len(self.mkdir_calls()), mkdir, self.mkdir_calls())

    def test_idle_skips_without_forks_and_recreates_missing_dir_once(self):
        self.make_queue_dirs()
        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

        result = self.run_shell(
            'rmdir "$OUTBOUND_CHAT_DEDUP_DIR"\nreset_logs\nconsume'
        )
        self.assert_idle(result, py=0, mkdir=1)
        self.assertTrue((self.queue / "dedup").is_dir())
        calls = self.mkdir_calls()
        self.assertTrue(calls[0].startswith("-p "), calls)
        for name in QUEUE_DIRS:
            self.assertIn(str(self.queue / name), calls[0])

        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

    def test_capacity_pressure_runs_reap_and_clears_then_returns_to_idle(self):
        self.make_queue_dirs()
        marker = self.queue / ".capacity_pressure"
        marker.write_text("123\n", encoding="utf-8")

        result = self.run_shell("reset_logs\nconsume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [1], result.stderr)
        calls = self.py_calls()
        self.assertTrue(any(" reap " in line for line in calls), calls)
        self.assertEqual(len(self.mkdir_calls()), 0, self.mkdir_calls())
        self.assertFalse(marker.exists())

        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

    def test_stale_processing_item_moves_to_unknown_and_non_stale_stays(self):
        self.make_queue_dirs()
        stale = self.queue / "processing" / "100_stale_5.msg"
        stale.write_text("stale\n", encoding="utf-8")
        old = time.time() - 300
        os.utime(stale, (old, old))

        result = self.run_shell("reset_logs\nconsume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [1], result.stderr)
        self.assertTrue(any(" reap " in line for line in self.py_calls()), self.py_calls())
        self.assertTrue((self.queue / "unknown" / stale.name).exists())
        self.assertFalse(stale.exists())

        fresh = self.queue / "processing" / "200_fresh_5.msg"
        fresh.write_text("fresh\n", encoding="utf-8")

        result = self.run_shell("reset_logs\nconsume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [1], result.stderr)
        self.assertTrue(any(" reap " in line for line in self.py_calls()), self.py_calls())
        self.assertTrue(fresh.exists())
        self.assertFalse((self.queue / "unknown" / fresh.name).exists())

    def test_pending_message_is_consumed_then_next_tick_is_idle(self):
        self.make_queue_dirs()

        result = self.run_shell(
            "enqueue_chat_message 'hello' 'src' 5 'key-1' >/dev/null\n"
            "reset_logs\n"
            "consume"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["hello"])
        self.assertFalse(list((self.queue / "pending").glob("*.msg")))
        self.assertEqual(len(list((self.queue / "sent").glob("*.msg"))), 1)

        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

    def test_pending_tmp_files_only_are_idle(self):
        self.make_queue_dirs()
        pending = self.queue / "pending"
        (pending / ".123_src_5.msg.tmp").write_text("tmp\n", encoding="utf-8")
        (pending / "other.tmp").write_text("tmp\n", encoding="utf-8")

        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

    def test_hidden_and_exact_dot_msg_files_are_consumed(self):
        self.make_queue_dirs()
        self.write_pending(".hidden.msg", "hidden\n")
        self.write_pending(".msg", "dot\n")

        result = self.run_shell("reset_logs\nconsume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)

        result = self.run_shell("reset_logs\nconsume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)

        self.assertEqual(sorted(self.twitch_lines()), ["dot", "hidden"])
        self.assertFalse(list((self.queue / "pending").glob("*.msg")))

        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

    def test_non_active_entries_are_idle(self):
        self.make_queue_dirs()
        pending = self.queue / "pending"
        (pending / "dir.msg").mkdir()
        os.symlink(str(self.work / "missing-target"), str(pending / "broken.msg"))
        (self.queue / "processing" / "item.lease").write_text("{}\n", encoding="utf-8")
        (self.queue / "sent" / "old.msg").write_text("old\n", encoding="utf-8")
        (self.queue / "meta" / "old.json").write_text("{}\n", encoding="utf-8")

        result = self.run_shell("reset_logs\nconsume")
        self.assert_idle(result, py=0, mkdir=0)

    def test_symlink_to_regular_file_is_consumed(self):
        self.make_queue_dirs()
        target = self.work / "payload.txt"
        target.write_text("via-link\n", encoding="utf-8")
        link = self.queue / "pending" / "link.msg"
        os.symlink(str(target), str(link))

        result = self.run_shell("reset_logs\nconsume")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["via-link"])
        self.assertTrue((self.queue / "sent" / "link.msg").exists())

    def test_use_state_zero_skips_empty_and_pressure_only_but_consumes_pending(self):
        env_extra = {"OUTBOUND_CHAT_QUEUE_STATE_PY": str(self.work / "missing_state.py")}
        self.make_queue_dirs()
        marker = self.queue / ".capacity_pressure"
        marker.write_text("123\n", encoding="utf-8")

        result = self.run_shell("reset_logs\nconsume", env_extra=env_extra)
        self.assert_idle(result, py=0, mkdir=0)
        self.assertTrue(marker.exists())

        self.write_pending("100_src_5.msg", "fallback\n")
        result = self.run_shell("reset_logs\nconsume", env_extra=env_extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["fallback"])
        calls = self.py_calls()
        self.assertTrue(any("outbound_queue_order.py" in line for line in calls), calls)
        self.assertTrue((self.queue / "sent" / "100_src_5.msg").exists())

        result = self.run_shell("reset_logs\nconsume", env_extra=env_extra)
        self.assert_idle(result, py=0, mkdir=0)

    def test_set_eu_idle_and_consume(self):
        self.make_queue_dirs()
        result = self.run_shell("reset_logs\nconsume", set_eu=True)
        self.assert_idle(result, py=0, mkdir=0)
        self.assertEqual(result.stderr, "")

        self.write_pending("100_src_5.msg", "strict\n")
        result = self.run_shell("reset_logs\nconsume", set_eu=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["strict"])
        self.assertEqual(result.stderr, "")

    def test_failglob_empty_and_pending_do_not_abort(self):
        self.make_queue_dirs()
        result = self.run_shell("reset_logs\nconsume", failglob=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [1], result.stderr)
        self.assertNotIn("no match", result.stderr)

        self.write_pending("a.msg", "aaa\n")
        result = self.run_shell("reset_logs\nconsume", failglob=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["aaa"])

        self.write_pending(".hidden.msg", "hidden\n")
        result = self.run_shell("reset_logs\nconsume", failglob=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["aaa", "hidden"])
        self.assertEqual(result.stderr, "")

    def test_queue_dir_with_spaces_and_brackets(self):
        queue = self.work / "queue [1] with space"
        env_extra = {"OUTBOUND_CHAT_QUEUE_DIR": str(queue)}
        self.make_queue_dirs(queue)

        result = self.run_shell("reset_logs\nconsume", env_extra=env_extra)
        self.assert_idle(result, py=0, mkdir=0)

        self.write_pending("100_src_5.msg", "bracket\n", queue=queue)
        result = self.run_shell("reset_logs\nconsume", env_extra=env_extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["bracket"])
        self.assertTrue((queue / "sent" / "100_src_5.msg").exists())

    def test_system_bash_3_2_major_cases(self):
        system_bash = "/bin/bash"
        if not Path(system_bash).exists():
            self.skipTest("/bin/bash not available")
        shell = system_bash

        self.make_queue_dirs()
        result = self.run_shell("reset_logs\nconsume", shell=shell)
        self.assert_idle(result, py=0, mkdir=0)

        self.write_pending("100_src_5.msg", "oldbash\n")
        result = self.run_shell("reset_logs\nconsume", shell=shell)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["oldbash"])

        result = self.run_shell("reset_logs\nconsume", shell=shell, set_eu=True)
        self.assert_idle(result, py=0, mkdir=0)

        self.write_pending("101_src_5.msg", "strict-old\n")
        result = self.run_shell("reset_logs\nconsume", shell=shell, set_eu=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["oldbash", "strict-old"])

        self.write_pending("102_src_5.msg", "failglob-old\n")
        result = self.run_shell("reset_logs\nconsume", shell=shell, failglob=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [0], result.stderr)
        self.assertEqual(self.twitch_lines(), ["oldbash", "strict-old", "failglob-old"])

        result = self.run_shell("reset_logs\nconsume", shell=shell, failglob=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.consume_rcs(result), [1], result.stderr)


if __name__ == "__main__":
    unittest.main()
