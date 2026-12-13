import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from temp_roots import real_tempdir

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "ops" / "vm_actions" / "restart_deadline_monitor.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations-ci.yml"


@unittest.skipUnless(
    sys.platform.startswith("linux"),
    "restart helper identifies workers through the Linux /proc filesystem",
)
class RestartDeadlineMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = real_tempdir()
        self.root = Path(self.tempdir.name)
        (self.root / "tmp" / "state").mkdir(parents=True)
        self.worker_script = self.root / "deadline_misplacement_monitor.py"
        self.worker_script.write_text(
            "import signal, sys, time\n"
            "def stop(signum, frame): sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "while True: time.sleep(0.1)\n",
            encoding="utf-8",
        )
        self.pid_file = self.root / "tmp" / "state" / "deadline_monitor.pid"
        self.children = []

    def tearDown(self):
        for child in self.children:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=2)
        self.tempdir.cleanup()

    def start_worker(self):
        child = subprocess.Popen(
            [sys.executable, str(self.worker_script)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.children.append(child)
        return child

    def run_helper(self, timeout=10):
        return subprocess.run(
            ["bash", str(HELPER), "--root", str(self.root)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )

    def test_replaces_only_live_deadline_monitor_and_waits_for_new_pid(self):
        old = self.start_worker()
        self.pid_file.write_text(f"{old.pid}\n", encoding="utf-8")
        replacement = {}

        def supervise():
            old.wait(timeout=5)
            new = self.start_worker()
            replacement["pid"] = new.pid
            self.pid_file.write_text(f"{new.pid}\n", encoding="utf-8")

        thread = threading.Thread(target=supervise, daemon=True)
        thread.start()
        result = self.run_helper()
        thread.join(timeout=5)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pid", replacement)
        self.assertNotEqual(old.pid, replacement["pid"])
        os.kill(replacement["pid"], 0)

    def test_refuses_pid_that_is_not_deadline_monitor(self):
        sleeper = subprocess.Popen(["sleep", "10"])
        self.children.append(sleeper)
        self.pid_file.write_text(f"{sleeper.pid}\n", encoding="utf-8")

        result = self.run_helper(timeout=5)

        self.assertEqual(result.returncode, 10)
        self.assertIsNone(sleeper.poll(), "helper must not signal unrelated process")

    def test_missing_or_dead_recorded_pid_is_a_rollout_skip(self):
        result = self.run_helper(timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skip", result.stderr)

    def test_intentionally_paused_worker_is_not_signalled(self):
        worker = self.start_worker()
        self.pid_file.write_text(f"{worker.pid}\n", encoding="utf-8")
        (self.root / "tmp" / "state" / "deadline_monitor.paused").write_text("paused\n", encoding="utf-8")

        result = self.run_helper(timeout=5)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("paused", result.stderr)
        self.assertIsNone(worker.poll(), "paused worker must remain running")


class RestartDeadlineMonitorWiringTests(unittest.TestCase):
    def test_helper_payload_fits_gateway_stdin_cap(self):
        self.assertLessEqual(len(HELPER.read_bytes()), 16384)

    def test_deploy_workflow_restarts_only_after_reviewed_epoch_change(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Restart resident deadline monitor after reviewed runtime epoch", text)
        self.assertIn("ops/vm_actions/deadline_monitor_restart_epoch", text)
        self.assertIn("control/ops/vm_actions/restart_deadline_monitor.sh", text)
        self.assertIn("github.event_name == 'push'", text)

    def test_ci_shell_syntax_list_covers_control_plane_helpers(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("ops/vm_actions/restart_deadline_monitor.sh", text)
        self.assertIn("ops/vm_actions/strategy_archive_compress.sh", text)


if __name__ == "__main__":
    unittest.main()
