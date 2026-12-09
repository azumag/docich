"""docich#5112: user units and deploy hook for the shared overlay memory guard."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SYSTEMD_DIR = ROOT / "scripts" / "systemd"
HOOK = ROOT / "ops" / "vm_actions" / "ensure_shared_overlay_memory_guard_timer.sh"
GUARD = ROOT / "ops" / "vm_actions" / "shared_overlay_memory_guard.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations-ci.yml"

SERVICE = "docich-shared-overlay-memory-guard.service"
TIMER = "docich-shared-overlay-memory-guard.timer"
PREVIOUS_STEP = "- name: Ensure Kick OAuth refresh timer"
STEP = "- name: Ensure shared overlay memory guard timer"
NEXT_STEP = "- name: Detect one-time critical storage reclaim epoch"


def unit_lines(name):
    text = (SYSTEMD_DIR / name).read_text(encoding="utf-8")
    return [line for line in text.splitlines()
            if line and not line.startswith(("#", ";"))]


class UnitTests(unittest.TestCase):

    def test_service_is_a_bounded_user_oneshot(self):
        lines = unit_lines(SERVICE)
        for required in (
            "Type=oneshot",
            "ExecStart=__DOCICH_ROOT__/ops/vm_actions/shared_overlay_memory_guard.sh",
            "WorkingDirectory=__DOCICH_ROOT__",
            "Nice=10",
            "MemoryMax=64M",
            "TimeoutStartSec=180",
        ):
            self.assertIn(required, lines)
        # A user unit can neither switch users nor order against system units.
        for forbidden in ("User=", "Group=", "After="):
            self.assertFalse([line for line in lines if line.startswith(forbidden)],
                             forbidden)
        self.assertNotIn("[Install]", lines)
        self.assertTrue(os.access(GUARD, os.X_OK))

    def test_timer_counts_from_activation_not_boot(self):
        lines = unit_lines(TIMER)
        for required in ("OnActiveSec=15min", "OnUnitActiveSec=10min",
                         "Unit=%s" % SERVICE, "WantedBy=timers.target"):
            self.assertIn(required, lines)
        self.assertFalse([line for line in lines if line.startswith("OnBootSec=")])

    def test_legacy_system_units_are_removed(self):
        for suffix in ("service", "timer"):
            self.assertFalse(
                (ROOT / "ops" / "vm_actions" / "systemd"
                 / ("soren-shared-overlay-memory-guard.%s" % suffix)).exists())

    def test_readme_documents_both_units(self):
        readme = (SYSTEMD_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("`%s`" % SERVICE, readme)
        self.assertIn("`%s`" % TIMER, readme)


@unittest.skipUnless(shutil.which("bash"), "bash is not available")
class DeployHookTests(unittest.TestCase):
    """Run the real hook against stub `getent` / `systemctl` binaries."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="overlay-guard-hook-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home = base / "home"
        self.prod = base / "docich"
        self.log = base / "systemctl.log"
        bin_dir = base / "bin"
        for directory in (self.home, bin_dir, self.prod / "scripts" / "systemd"):
            directory.mkdir(parents=True)
        for name in (SERVICE, TIMER):
            shutil.copy(SYSTEMD_DIR / name, self.prod / "scripts" / "systemd" / name)
        stubs = {
            "getent": '#!/bin/sh\necho "u:x:$2:$2::%s:/bin/sh"\n' % self.home,
            "systemctl": '#!/bin/sh\necho "$*" >> "%s"\n' % self.log,
        }
        for name, body in stubs.items():
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        self.env = dict(
            os.environ,
            PATH="%s%s%s" % (bin_dir, os.pathsep, os.environ["PATH"]),
            DOCICH_PROD_ROOT=str(self.prod),
            DOCICH_PROD_HOME=str(self.home),
            XDG_RUNTIME_DIR=str(base),
        )
        self.env.pop("XDG_CONFIG_HOME", None)
        self.unit_dir = self.home / ".config" / "systemd" / "user"

    def run_hook(self):
        # Fed on stdin, exactly as the workflow hands it to the gateway.
        return subprocess.run(
            ["bash"], input=HOOK.read_text(encoding="utf-8"), env=self.env,
            capture_output=True, text=True, timeout=30, check=False)

    def systemctl_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_installs_templated_units_and_enables_only_the_timer(self):
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in (SERVICE, TIMER):
            installed = (self.unit_dir / name).read_text(encoding="utf-8")
            self.assertNotIn("__DOCICH_ROOT__", installed)
        self.assertIn(
            "ExecStart=%s/ops/vm_actions/shared_overlay_memory_guard.sh" % self.prod,
            (self.unit_dir / SERVICE).read_text(encoding="utf-8"))
        # The exact call list: in particular the service is never started, so a
        # deploy cannot reload the overlay by itself.
        self.assertEqual(self.systemctl_calls(), [
            "--user daemon-reload",
            "--user enable --now %s" % TIMER,
            "--user is-enabled --quiet %s" % TIMER,
            "--user is-active --quiet %s" % TIMER,
        ])

    def test_rejects_a_symlinked_target(self):
        self.unit_dir.mkdir(parents=True)
        elsewhere = self.home / "elsewhere"
        elsewhere.write_text("keep")
        (self.unit_dir / SERVICE).symlink_to(elsewhere)
        self.assertEqual(self.run_hook().returncode, 2)
        self.assertEqual(elsewhere.read_text(), "keep")
        self.assertEqual(self.systemctl_calls(), [])

    def test_rejects_a_symlinked_source(self):
        source = self.prod / "scripts" / "systemd" / SERVICE
        source.unlink()
        source.symlink_to(SYSTEMD_DIR / SERVICE)
        self.assertEqual(self.run_hook().returncode, 2)
        self.assertEqual(self.systemctl_calls(), [])

    def test_hook_is_executable(self):
        self.assertTrue(os.access(HOOK, os.X_OK))


class WorkflowTests(unittest.TestCase):

    def setUp(self):
        self.workflow = WORKFLOW.read_text(encoding="utf-8")

    def block(self, start, end):
        self.assertIn(start, self.workflow)
        return self.workflow.split(start, 1)[1].split(end, 1)[0]

    def test_step_directly_follows_kick_refresh_in_the_same_form(self):
        previous = self.block(PREVIOUS_STEP, STEP)
        step = self.block(STEP, NEXT_STEP)
        self.assertNotIn("- name:", previous)
        self.assertNotIn("- name:", step)
        self.assertEqual(
            step.strip(),
            previous.strip().replace("ensure_kick_oauth_refresh_timer.sh", HOOK.name),
        )

    def test_ci_parses_the_hook(self):
        self.assertIn("ops/vm_actions/%s" % HOOK.name,
                      CI_WORKFLOW.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
