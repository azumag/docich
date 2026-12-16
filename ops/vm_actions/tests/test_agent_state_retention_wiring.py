from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"
SERVICE = ROOT / "scripts" / "systemd" / "docich-agent-state-retention.service"
TIMER = ROOT / "scripts" / "systemd" / "docich-agent-state-retention.timer"
WRAPPER = ROOT / "ops" / "vm_actions" / "agent_state_reclaim_now.sh"
HELPER = ROOT / "ops" / "vm_actions" / "agent_state_reclaim.py"


class AgentStateRetentionWiringTests(unittest.TestCase):
    def test_helper_and_wrapper_are_fixed_and_safe_by_default(self):
        wrapper = WRAPPER.read_text(encoding="utf-8")
        helper = HELPER.read_text(encoding="utf-8")
        self.assertIn("agent_state_reclaim.py", wrapper)
        self.assertIn("sys_tmp_artifact_reclaim.py", wrapper)
        self.assertIn("--scheduled) apply=1", wrapper)
        self.assertIn('apply="${APPLY:-0}"', wrapper)
        self.assertIn("--apply", wrapper)
        self.assertIn("|| rc=1", wrapper)
        self.assertIn("DEFAULT_CUTOFF_HOURS = 48.0", helper)
        self.assertIn("statev2.sqlite", helper)
        self.assertIn("sessions.db", helper)
        self.assertIn("DEFAULT_ROOT_DEBUG = \"/root/.debug\"", helper)
        self.assertNotIn("shutil.rmtree", helper)

    def test_unit_and_timer_contract(self):
        service = SERVICE.read_text(encoding="utf-8")
        timer = TIMER.read_text(encoding="utf-8")
        self.assertIn("__DOCICH_ROOT__/ops/vm_actions/agent_state_reclaim_now.sh --scheduled", service)
        self.assertIn("TimeoutStartSec=600", service)
        self.assertIn("/tmp artifact retention", service)
        self.assertIn("IOSchedulingClass=idle", service)
        self.assertIn("OnUnitInactiveSec=1h", timer)
        self.assertIn("docich-agent-state-retention.service", timer)

    def test_timer_install_enables_only_timer_and_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td); config = base / "config"; bindir = base / "bin"; bindir.mkdir()
            calls = base / "calls"
            stub = bindir / "systemctl"
            stub.write_text("#!/bin/sh\nprintf \"%s\\n\" \"$*\" >> \"$CALLS\"\n")
            stub.chmod(0o755)
            env = {**os.environ, "PATH": str(bindir) + ":" + os.environ["PATH"],
                   "DOCICH_PROD_ROOT": str(ROOT), "XDG_CONFIG_HOME": str(config),
                   "CALLS": str(calls)}
            script = ROOT / "ops" / "vm_actions" / "ensure_agent_state_retention_timer.sh"
            proc = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            service = (config / "systemd/user/docich-agent-state-retention.service").read_text()
            self.assertIn(str(ROOT) + "/ops/vm_actions/agent_state_reclaim_now.sh --scheduled", service)
            self.assertNotIn("__DOCICH_ROOT__", service)
            log = calls.read_text()
            self.assertIn("enable --now docich-agent-state-retention.timer", log)
            self.assertNotIn("restart", log)
            dest = config / "systemd/user/docich-agent-state-retention.service"
            dest.unlink()
            victim = base / "victim"; victim.write_text("preserved")
            dest.symlink_to(victim)
            proc = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(victim.read_text(), "preserved")

    def test_workflow_installs_timer_and_runs_on_reclaim(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Ensure agent state retention timer", workflow)
        self.assertIn("ensure_agent_state_retention_timer.sh", workflow)
        self.assertIn("Run reviewed agent state reclaim", workflow)
        self.assertIn("agent_state_reclaim_now.sh", workflow)
        self.assertLess(
            workflow.index("Ensure OpenCode retention timer"),
            workflow.index("Ensure agent state retention timer"),
        )
        self.assertLess(
            workflow.index("Run staged general storage maintenance (reclaim, per-stage enum)"),
            workflow.index("Run reviewed agent state reclaim"),
        )

    def test_agent_state_reclaim_failure_does_not_abort_storage_reclaim(self):
        # docich#7198: a partial failure inside the agent state helper used to
        # exit the step non-zero and abort every later reclaim step. The step
        # must continue-on-error with its outcome recorded, and the storage
        # reclaim must still run after it.
        workflow = WORKFLOW.read_text(encoding="utf-8")
        step_start = workflow.index("Run reviewed agent state reclaim")
        step_end = workflow.index("Run reviewed storage reclaim")
        step = workflow[step_start:step_end]
        self.assertIn("continue-on-error: true", step)
        self.assertIn("id: agent_state_reclaim", step)
        self.assertIn("Record agent state reclaim outcome", step)
        self.assertIn("agent_state_reclaim outcome=", step)


if __name__ == "__main__":
    unittest.main()
