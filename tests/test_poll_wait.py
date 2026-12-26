import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
POLL_WAIT = ROOT / "lib" / "poll_wait.sh"


def run_bash(script: str, timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", script],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


class PollWaitTest(unittest.TestCase):
    def test_implementation_does_not_use_read_timeout(self) -> None:
        source = POLL_WAIT.read_text(encoding="utf-8")
        self.assertNotIn("read -r -t", source)
        self.assertIn("eval 'coproc _DOCICH_POLL_TICKER", source)

    @unittest.skipUnless(shutil.which("dash"), "dash parser probe is unavailable")
    def test_file_remains_parseable_without_coproc_syntax_support(self) -> None:
        result = subprocess.run(
            ["dash", "-n", str(POLL_WAIT)],
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=4.0,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_sleep_waits_without_per_tick_sleep_children(self) -> None:
        start = time.monotonic()
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_sleep 2; "
            "echo completed"
        )
        elapsed = time.monotonic() - start
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("completed", result.stdout)
        self.assertGreaterEqual(elapsed, 1.7)
        self.assertLess(elapsed, 5.0)

    def test_trapped_signal_does_not_abort_or_spin_the_wait(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            probe = Path(temp_dir) / "trap"
            script = (
                "source ./lib/poll_wait.sh; "
                "me=$BASHPID; "
                f"trap 'echo trapped >>{shlex.quote(str(probe))}' USR1; "
                "(sleep 0.5; kill -USR1 \"$me\") & "
                "docich_poll_sleep 2; "
                "echo completed"
            )
            start = time.monotonic()
            result = run_bash(script)
            elapsed = time.monotonic() - start
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("completed", result.stdout)
            self.assertNotIn("longjmp", result.stderr)
            self.assertNotIn("uninitialized stack", result.stderr)
            self.assertLess(elapsed, 6.0)
            self.assertEqual(probe.read_text(encoding="utf-8").strip(), "trapped")

    def test_subshell_after_parent_gets_independent_ticker(self) -> None:
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_sleep 1; "
            "echo parentdone; "
            "(docich_poll_sleep 1; echo childdone); "
            "echo alldone"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Bad file descriptor", result.stderr)
        self.assertEqual(
            [line for line in result.stdout.splitlines() if line.endswith("done")],
            ["parentdone", "childdone", "alldone"],
        )

    def test_stale_answer_does_not_shorten_the_next_wait(self) -> None:
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_wait_open; "
            "printf '0\\n' >&\"${_DOCICH_POLL_TICKER_WRITE_FD}\"; "
            "sleep 1.2; "
            "echo start:$EPOCHREALTIME; "
            "docich_poll_sleep 1; "
            "echo end:$EPOCHREALTIME"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        values = dict(line.split(":", 1) for line in result.stdout.splitlines())
        elapsed = float(values["end"]) - float(values["start"])
        self.assertGreaterEqual(elapsed, 0.85)
        self.assertLess(elapsed, 2.5)

    @unittest.skipUnless(os.path.isdir("/proc"), "procfs is required for process-exit inspection")
    def test_ticker_is_execed_without_a_shell_wrapper(self) -> None:
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_wait_open; "
            "sleep 0.2; "
            "IFS= read -r comm <\"/proc/$_DOCICH_POLL_TICKER_PID/comm\"; "
            "printf '%s\\n' \"$comm\"",
            timeout=4.0,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(result.stdout.strip(), {"perl", "python3"})

    @unittest.skipUnless(os.path.isdir("/proc"), "procfs is required for process-exit inspection")
    def test_python_ticker_fallback_when_perl_is_unavailable(self) -> None:
        sleep_path = shutil.which("sleep")
        if not sleep_path:
            self.skipTest("sleep command is unavailable")
        with tempfile.TemporaryDirectory() as temp_dir:
            bin_dir = Path(temp_dir) / "bin"
            bin_dir.mkdir()
            os.symlink(sys.executable, bin_dir / "python3")
            os.symlink(sleep_path, bin_dir / "sleep")
            script = (
                f"PATH={shlex.quote(str(bin_dir))}; "
                "source ./lib/poll_wait.sh; "
                "docich_poll_wait_open; "
                "sleep 0.2; "
                "IFS= read -r comm <\"/proc/$_DOCICH_POLL_TICKER_PID/comm\"; "
                "printf '%s\\n' \"$comm\""
            )
            result = run_bash(script, timeout=4.0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "python3")

    def test_killed_ticker_is_rebuilt_before_the_next_wait(self) -> None:
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_wait_open; "
            "first=$_DOCICH_POLL_TICKER_PID; "
            "kill \"$first\"; "
            "docich_poll_sleep 1; "
            "echo first:$first second:${_DOCICH_POLL_TICKER_PID:-none} "
            "ready:${_DOCICH_POLL_WAIT_READY:-empty}",
            timeout=6.0,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Bad file descriptor", result.stderr)
        fields = dict(item.split(":", 1) for item in result.stdout.strip().split())
        self.assertEqual(fields["ready"], "1")
        self.assertNotEqual(fields["second"], "none")
        self.assertNotEqual(fields["second"], fields["first"])

    @unittest.skipUnless(os.path.isdir("/proc"), "procfs is required for process-exit inspection")
    def test_ticker_exits_even_if_a_subshell_holds_pipe_descriptors(self) -> None:
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_wait_open; "
            "(sleep 4) >/dev/null 2>&1 & "
            "printf '%s\\n' \"$_DOCICH_POLL_TICKER_PID\"",
            timeout=4.0,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        ticker_pid = result.stdout.strip()
        self.assertTrue(ticker_pid.isdigit(), ticker_pid)
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and os.path.exists(f"/proc/{ticker_pid}"):
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{ticker_pid}"), "ticker outlived its owning shell")

    @unittest.skipUnless(os.path.isdir("/proc"), "procfs is required for process-exit inspection")
    def test_ticker_exits_when_the_shell_exits(self) -> None:
        result = run_bash(
            "source ./lib/poll_wait.sh; "
            "docich_poll_wait_open; "
            "printf '%s\\n' \"$_DOCICH_POLL_TICKER_PID\"",
            timeout=4.0,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        ticker_pid = result.stdout.strip()
        self.assertTrue(ticker_pid.isdigit(), ticker_pid)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and os.path.exists(f"/proc/{ticker_pid}"):
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{ticker_pid}"), "ticker outlived its shell")


if __name__ == "__main__":
    unittest.main()
