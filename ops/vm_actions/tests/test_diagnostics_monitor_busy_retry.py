"""Passive diagnostics monitors must survive deploy-time gateway contention."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[3]
CORNER = ROOT / ".github/workflows/vm-corner-monitor.yml"
STORAGE = ROOT / ".github/workflows/vm-storage-monitor.yml"
HEADROOM = ROOT / ".github/workflows/vm-diagnostics-headroom-monitor.yml"


class DiagnosticsMonitorBusyRetryContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corner = CORNER.read_text(encoding="utf-8")
        cls.storage = STORAGE.read_text(encoding="utf-8")
        cls.headroom = HEADROOM.read_text(encoding="utf-8")

    def test_all_passive_diagnostics_probes_retry_only_gateway_busy(self):
        for text in (self.corner, self.storage, self.headroom):
            self.assertIn("for attempt in 1 2 3 4; do", text)
            self.assertIn("grep -Fxq 'VM operation rejected: gateway_busy'", text)
            self.assertIn("sleep $(( attempt * 5 ))", text)
            self.assertIn("if ! grep -Fxq 'VM operation rejected: gateway_busy'", text)

    def test_failure_annotation_uses_only_a_fixed_snake_case_reason(self):
        fixed_regex = "VM operation rejected: [a-z][a-z0-9_]{0,63}"
        for text in (self.corner, self.storage, self.headroom):
            self.assertIn(fixed_regex, text)
            self.assertIn("reason='unknown'", text)
            self.assertIn("reason=${reason}", text)
            self.assertNotIn('cat "$err"', text)
            self.assertNotIn('cat "$error_file"', text)

    def test_post_deploy_monitors_probe_the_exact_deployed_sha(self):
        expr = "${{ github.event_name == 'workflow_run' && github.event.workflow_run.head_sha || 'main' }}"
        for text in (self.corner, self.storage, self.headroom):
            self.assertIn(f"ref: {expr}", text)
            self.assertIn('github.event.workflow_run.conclusion == \'success\'', text)

    def test_corner_push_probe_falls_back_only_to_protected_before_sha(self):
        text = self.corner

        self.assertIn("PUSH_BEFORE_SHA: ${{ github.event_name == 'push' && github.event.before || '' }}", text)
        self.assertIn('probe_shas=("$requested_sha")', text)
        self.assertIn("[[ \"$EVENT_NAME\" == 'push' && \"$PUSH_BEFORE_SHA\" =~ ^[0-9a-f]{40}$", text)
        self.assertIn('probe_shas+=("$PUSH_BEFORE_SHA")', text)
        self.assertIn('diagnostics docich production $probe_sha', text)
        self.assertIn("grep -Fxq 'VM operation rejected: checkout_source_unavailable'", text)
        self.assertIn("echo 'sha_mode=requested'", text)
        self.assertIn("echo 'sha_mode=push_before'", text)
        # The fallback is only the protected push event's parent-shaped commit
        # id, never a branch/tag/operator-supplied symbolic ref.
        commands = re.findall(r"diagnostics docich production ([^\s\"]+)", text)
        self.assertEqual(set(commands), {"$probe_sha"})

    def test_deploy_race_storage_probe_leaves_runtime_alert_state_unchanged(self):
        self.assertIn("diagnostics_reason=$reason", self.storage)
        self.assertIn("\"$reason\" == 'checkout_source_unavailable'", self.storage)
        self.assertIn("deploy_race=$deploy_race", self.storage)
        self.assertIn('if [[ "$DEPLOY_RACE" == \'1\' ]]; then', self.storage)
        self.assertIn("existing runtime alerts are left unchanged", self.storage)
        self.assertLess(
            self.storage.index("existing runtime alerts are left unchanged"),
            self.storage.index("prefix='[VM runtime]'"),
        )

    def test_deploy_race_headroom_probe_leaves_diagnostics_alert_state_unchanged(self):
        self.assertIn("diagnostics_reason=$reason", self.headroom)
        self.assertIn("\"$reason\" == 'checkout_source_unavailable'", self.headroom)
        self.assertIn("deploy_race=$deploy_race", self.headroom)
        self.assertIn('if [[ "$DEPLOY_RACE" == \'1\' ]]; then', self.headroom)
        self.assertIn("existing diagnostics alerts are left unchanged", self.headroom)
        self.assertLess(
            self.headroom.index("existing diagnostics alerts are left unchanged"),
            self.headroom.index("title='[VM diagnostics] availability/headroom alert'"),
        )

    def test_non_busy_unavailable_probe_still_alerts_with_fixed_reason(self):
        self.assertIn("- Diagnostics reason: ${DIAGNOSTICS_REASON:-unknown}", self.storage)
        self.assertIn("- diagnostics_reason: ${DIAGNOSTICS_REASON:-unknown}", self.headroom)
        self.assertIn("echo 'alert=1'", self.headroom)
        self.assertIn("echo 'severity=warn'", self.storage)

    def test_storage_monitor_uploads_the_same_bounded_runtime_summary(self):
        self.assertIn('tee "$RUNNER_TEMP/runtime-health-summary.txt" >> "$GITHUB_OUTPUT"', self.storage)
        self.assertIn('tee -a "$RUNNER_TEMP/runtime-health-summary.txt" >> "$GITHUB_OUTPUT"', self.storage)
        self.assertIn('name: vm-runtime-health-summary', self.storage)
        self.assertIn('path: ${{ runner.temp }}/runtime-health-summary.txt', self.storage)
        self.assertIn('retention-days: 1', self.storage)
        self.assertIn('continue-on-error: true', self.storage)
        self.assertIn('if-no-files-found: error', self.storage)
        self.assertLess(
            self.storage.index('name: Upload bounded runtime summary'),
            self.storage.index('name: Print bounded retro evidence projection'),
        )


if __name__ == "__main__":
    unittest.main()
