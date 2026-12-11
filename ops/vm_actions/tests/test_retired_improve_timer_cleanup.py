"""Contract tests for retiring the PAPER and NetHack improvement timers."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"

CASES = (
    {
        "hook": ROOT / "ops" / "vm_actions" / "disable_paper_improve_timer.sh",
        "service": "docich-paper-improve.service",
        "timer": "docich-paper-improve.timer",
        "marker": "- name: Remove retired PAPER improvement timer",
        "workflow_script": "control/ops/vm_actions/disable_paper_improve_timer.sh",
    },
    {
        "hook": ROOT / "ops" / "vm_actions" / "disable_nethack_daily_improve_timer.sh",
        "service": "docich-nethack-daily-improve.service",
        "timer": "docich-nethack-daily-improve.timer",
        "marker": "- name: Remove retired NetHack daily improvement timer",
        "workflow_script": "control/ops/vm_actions/disable_nethack_daily_improve_timer.sh",
    },
)


class CleanupTests(unittest.TestCase):
    def test_hooks_disable_remove_and_reset_only_their_retired_units(self):
        for case in CASES:
            with self.subTest(hook=case["hook"].name):
                text = case["hook"].read_text(encoding="utf-8")
                for expected in (
                    f'service="{case["service"]}"',
                    f'timer="{case["timer"]}"',
                    'systemctl --user disable --now "$timer" >/dev/null 2>&1 || true',
                    'systemctl --user stop "$service" >/dev/null 2>&1 || true',
                    'rm -f "$unit_dir/$service" "$unit_dir/$timer"',
                    'systemctl --user reset-failed "$service" "$timer" >/dev/null 2>&1 || true',
                    "systemctl --user daemon-reload",
                    'command -v getent',
                    '[[ "$home" == "${DOCICH_PROD_HOME:-/home/ubuntu}" ]] || exit 2',
                    '[[ "$unit_dir" == "$home"/* ]] || exit 2',
                ):
                    self.assertIn(expected, text)
                for forbidden in ("sudo", "systemctl --user start", "systemctl --user enable", "rm -rf"):
                    self.assertNotIn(forbidden, text)

    def test_hooks_have_valid_bash_syntax(self):
        for case in CASES:
            with self.subTest(hook=case["hook"].name):
                result = subprocess.run(
                    ["bash", "-n", str(case["hook"])],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_workflow_runs_the_cleanup_on_production_deploy(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        for case in CASES:
            with self.subTest(step=case["marker"]):
                self.assertIn(case["marker"], text)
                block = text.split(case["marker"], 1)[1].split("- name:", 1)[0]
                self.assertIn("steps.auth.outputs.target == 'production'", block)
                self.assertIn("steps.deploy_initial.outcome == 'success'", block)
                self.assertIn("steps.deploy_retry.outcome == 'success'", block)
                self.assertIn(f"bash -n {case['workflow_script']}", block)
                self.assertIn(f"cat {case['workflow_script']} |", block)
                self.assertIn('"exec docich production $SHA"', block)
        self.assertNotIn("ensure_paper_improve_timer.sh", text)
        self.assertNotIn("ensure_nethack_daily_improve_timer.sh", text)


@unittest.skipUnless(shutil.which("bash"), "bash is not available")
class DeployHookBehaviourTests(unittest.TestCase):
    """Run the real hooks against stub ``getent`` / ``systemctl`` binaries."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="retired-improve-cleanup-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home = base / "home"
        self.log = base / "systemctl.log"
        bin_dir = base / "bin"
        self.home.mkdir(parents=True)
        bin_dir.mkdir()
        stubs = {
            "getent": "#!/bin/sh\necho \"u:x:$2:$2::%s:/bin/sh\"\n" % self.home,
            "systemctl": (
                "#!/bin/sh\n"
                "echo \"$*\" >> \"%s\"\n"
                "if [ \"$*\" = \"--user daemon-reload\" ]; then exit 0; fi\n"
                "exit 1\n"
            ) % self.log,
        }
        for name, body in stubs.items():
            (bin_dir / name).write_text(body, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.env = dict(
            os.environ,
            PATH="%s%s%s" % (bin_dir, os.pathsep, os.environ["PATH"]),
            DOCICH_PROD_HOME=str(self.home),
            XDG_RUNTIME_DIR=str(base),
        )
        self.env.pop("XDG_CONFIG_HOME", None)
        self.unit_dir = self.home / ".config" / "systemd" / "user"
        self.unit_dir.mkdir(parents=True)

    def run_hook(self, hook):
        # Fed on stdin, exactly as the workflow hands it to the gateway.
        return subprocess.run(
            ["bash"],
            input=hook.read_text(encoding="utf-8"),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def systemctl_calls(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def test_hooks_are_idempotent_when_units_are_already_missing_or_failed(self):
        for case in CASES:
            with self.subTest(hook=case["hook"].name):
                self.log.unlink(missing_ok=True)
                service_path = self.unit_dir / case["service"]
                timer_path = self.unit_dir / case["timer"]
                service_path.write_text("retired service\n", encoding="utf-8")
                timer_path.write_text("retired timer\n", encoding="utf-8")

                first = self.run_hook(case["hook"])
                second = self.run_hook(case["hook"])

                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertFalse(service_path.exists())
                self.assertFalse(timer_path.exists())
                expected = [
                    "--user disable --now %s" % case["timer"],
                    "--user stop %s" % case["service"],
                    "--user reset-failed %s %s" % (case["service"], case["timer"]),
                    "--user daemon-reload",
                ]
                self.assertEqual(self.systemctl_calls(), expected + expected)

    def test_hooks_refuse_a_nonproduction_home_before_touching_systemd(self):
        self.env["DOCICH_PROD_HOME"] = str(self.home / "other")
        for case in CASES:
            with self.subTest(hook=case["hook"].name):
                self.log.unlink(missing_ok=True)
                result = self.run_hook(case["hook"])
                self.assertEqual(result.returncode, 2)
                self.assertEqual(self.systemctl_calls(), [])

    def test_hooks_are_executable(self):
        for case in CASES:
            with self.subTest(hook=case["hook"].name):
                self.assertTrue(os.access(case["hook"], os.X_OK))


if __name__ == "__main__":
    unittest.main()
