from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "emergency-storage-reclaim.yml"


class StagedWorkflowTests(unittest.TestCase):
    def test_old_general_step_unchanged_and_new_step_exists(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Run general bounded storage maintenance", text)
        self.assertIn("Run staged general storage maintenance diagnostics", text)
        self.assertIn("storage_reclaim_staged.sh", text)

    def test_enum_projection_is_fail_closed(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('output_enums', text)
        self.assertIn('stage_re.fullmatch', text)
        self.assertIn('lines[:32]', text)
        self.assertIn('GITHUB_STEP_SUMMARY', text)
        self.assertIn('reason=(?:none|sudo_denied|command_failed|not_present|skipped)', text)

    def test_diagnostics_readback_does_not_require_installed_gateway_update(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('STORAGE_RECLAIM_RECORD=1', text)
        self.assertIn('STORAGE_RECLAIM_RUN=%s', text)
        self.assertIn('report.get("run") == sys.argv[3]', text)
        self.assertIn('diagnostics docich production', text)
        self.assertIn('storage_reclaim_staged', text)
        self.assertIn('0 <= age <= 960', text)
        self.assertIn('staged_evidence_lines=', text)


VM_OPERATIONS = ROOT / ".github" / "workflows" / "vm-operations.yml"


class StagedVmOperationsReclaimTests(unittest.TestCase):
    def test_reclaim_runs_staged_helper_before_legacy_step(self):
        text = VM_OPERATIONS.read_text(encoding="utf-8")
        staged = text.index("Run staged general storage maintenance (reclaim, per-stage enum)")
        legacy = text.index("Run reviewed storage reclaim")
        self.assertLess(staged, legacy)
        self.assertIn("control/ops/vm_actions/storage_reclaim_staged.sh", text)
        self.assertIn("control/ops/vm_actions/storage_reclaim.sh", text)
        self.assertIn("STORAGE_RECLAIM_RECORD=1", text)
        self.assertIn("STORAGE_RECLAIM_RUN=%s", text)
        self.assertIn("diagnostics docich production", text)
        self.assertIn("storage_reclaim_staged", text)

    def test_reclaim_outcomes_are_recorded_and_do_not_block_legacy_reclaim(self):
        text = VM_OPERATIONS.read_text(encoding="utf-8")
        agent = text.index("Run reviewed agent state reclaim")
        legacy = text.index("Run reviewed storage reclaim")
        agent_block = text[agent:legacy]
        self.assertLess(agent, legacy)
        self.assertIn("id: agent_state_reclaim", agent_block)
        self.assertIn("continue-on-error: true", agent_block)
        self.assertIn("id: legacy_reclaim", text)
        self.assertIn("steps.agent_state_reclaim.outcome", text)
        self.assertIn("steps.legacy_reclaim.outcome", text)
        self.assertIn("Record reclaim outcomes", text)
        self.assertIn("GITHUB_STEP_SUMMARY", text)


if __name__ == "__main__":
    unittest.main()
