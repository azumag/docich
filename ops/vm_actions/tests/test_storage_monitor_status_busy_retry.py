"""The storage monitor's status read must survive deploy-time lock contention."""
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/vm-storage-monitor.yml"
BUSY = "VM operation rejected: gateway_busy"

# Fails with $FAKE_ERROR for the first $FAKE_FAILURES calls, then answers.
FAKE_SSH = """#!/bin/bash
echo call >> "$FAKE_DIR/calls"
if (( $(wc -l < "$FAKE_DIR/calls") <= FAKE_FAILURES )); then
  echo "$FAKE_ERROR" >&2
  exit 1
fi
echo '{"storage":{"used_percent":42,"available_bytes":58,"total_bytes":100}}'
"""
FAKE_SLEEP = """#!/bin/bash
echo "$1" >> "$FAKE_DIR/sleeps"
"""


def status_step_script():
    text = WORKFLOW.read_text(encoding="utf-8")
    step = text.split("- name: Read production storage status\n", 1)[1]
    step = step.split("\n      - name: ", 1)[0]
    return textwrap.dedent(step.split("        run: |\n", 1)[1])


class StorageStatusBusyRetryTest(unittest.TestCase):
    def run_step(self, failures, error=BUSY):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            fake_bin = tmp / "bin"
            fake_bin.mkdir()
            for name, body in (("ssh", FAKE_SSH), ("sleep", FAKE_SLEEP)):
                path = fake_bin / name
                path.write_text(body, encoding="utf-8")
                path.chmod(0o755)
            output = tmp / "output"
            output.touch()
            env = {
                **os.environ,
                "PATH": f"{fake_bin}:{os.environ['PATH']}",
                "FAKE_DIR": raw, "FAKE_FAILURES": str(failures), "FAKE_ERROR": error,
                "RUNNER_TEMP": raw, "GITHUB_OUTPUT": str(output),
                "VM_SSH_HOST": "vm.invalid", "VM_SSH_USER": "ops", "port": "22",
                "WARN_PERCENT": "80", "CRITICAL_PERCENT": "90",
            }
            done = subprocess.run(
                ["bash", "-e", "-c", status_step_script()], cwd=ROOT, env=env,
                capture_output=True, text=True, timeout=30)
            calls = len((tmp / "calls").read_text().splitlines())
            sleeps_file = tmp / "sleeps"
            sleeps = [int(x) for x in sleeps_file.read_text().split()] if sleeps_file.exists() else []
            return done, calls, sleeps, output.read_text()

    def test_busy_gateway_is_retried_until_storage_is_measured(self):
        done, calls, sleeps, output = self.run_step(failures=3)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(calls, 4)
        self.assertEqual(sleeps, [5, 10, 15])
        self.assertIn("used_percent=42\n", output)
        self.assertIn("severity=ok\n", output)

    def test_persistently_busy_gateway_fails_after_a_bounded_wait(self):
        done, calls, sleeps, output = self.run_step(failures=99)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, 12)
        self.assertEqual(sum(sleeps), 255)
        self.assertIn("reason=gateway_busy, attempts=12", done.stdout)
        self.assertEqual(output, "")

    def test_other_rejections_fail_at_once_with_the_fixed_reason(self):
        done, calls, sleeps, _ = self.run_step(
            failures=99, error="VM operation rejected: untrusted_installation")
        self.assertEqual(done.returncode, 1)
        self.assertEqual((calls, sleeps), (1, []))
        self.assertIn("reason=untrusted_installation", done.stdout)

    def test_unrecognized_ssh_errors_are_not_published(self):
        done, calls, _, _ = self.run_step(failures=99, error="ssh: private-host refused")
        self.assertEqual((done.returncode, calls), (1, 1))
        self.assertIn("reason=unknown", done.stdout)
        self.assertNotIn("private-host", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
