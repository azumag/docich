"""A busy gateway must not be reported as a stale one, and must be retried.

g1163 2026-11-14 13:56 JST: a queued owner operation held the gateway lock,
``diagnostics`` was rejected with the fixed ``VM operation rejected:
gateway_busy`` reason, and the workflow reported "Installed VM gateway does
not accept diagnostics" -- the wrong cause. The bundle-retention workflow
already retries this exact fixed reason; the diagnostics and live-status
queries must do the same, bounded, so a deploy in flight does not lose them.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
OPS_WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"
LIVE_STATUS_WORKFLOW = ROOT / ".github" / "workflows" / "hanjuku-live-status.yml"


class DiagnosticsGatewayBusyRetryTests(unittest.TestCase):
    def test_owner_diagnostics_step_retries_only_the_busy_rejection(self):
        text = OPS_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("for attempt in 1 2 3 4; do", text)
        self.assertIn("grep -Fxq 'VM operation rejected: gateway_busy'", text)
        self.assertIn("VM gateway stayed busy for all retries", text)
        # A fixed reason code is reported as it is; the stale-gateway message
        # stays only for a rejection that carries no code.
        self.assertIn("VM operation rejected: [a-z][a-z0-9_]{0,63}", text)
        self.assertLess(text.index("VM gateway rejected diagnostics: "),
                        text.index("does not accept diagnostics"))
        self.assertIn("does not accept diagnostics", text)
        # A busy gateway is retried; a too-large payload is never retried.
        self.assertIn("diagnostics_output_too_large", text)

    def _reported(self, stderr: str) -> str:
        """Run the workflow's own failure branch against one gateway stderr."""
        text = OPS_WORKFLOW.read_text(encoding="utf-8")
        block = text.split("          if (( diagnostics_ok != 1 )); then\n", 1)[1]
        block = block.split("            exit 1\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            error_file = Path(tmp) / "err"
            error_file.write_text(stderr, encoding="utf-8")
            result = subprocess.run(
                ["bash", "-c", "set -euo pipefail\nerror_file=$1\n" + block, "bash", str(error_file)],
                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stderr

    def test_the_reported_cause_is_the_gateway_reason_code(self):
        self.assertIn("rejected diagnostics: tracked_vm_drift.",
                      self._reported("VM operation rejected: tracked_vm_drift\n"))
        self.assertIn("rejected diagnostics: operation_rejected.",
                      self._reported("VM operation rejected: operation_rejected\n"))
        self.assertIn("stayed busy", self._reported("VM operation rejected: gateway_busy\n"))
        # A gateway that predates the operation answers without a code.
        self.assertIn("does not accept diagnostics", self._reported("VM operation rejected\n"))
        # An incompatible contract really is an outdated gateway.
        self.assertIn("does not accept diagnostics", self._reported(
            "VM operation rejected: gateway_contract_incompatible installed_version=1 "
            "required_version=2; reinstall\n"))

    def test_live_status_query_retries_the_busy_rejection(self):
        text = LIVE_STATUS_WORKFLOW.read_text(encoding="utf-8")
        # Both the production-parity status query and the diagnostics query
        # must survive a deploy that holds the gateway lock.
        self.assertGreaterEqual(text.count("for attempt in 1 2 3 4; do"), 2)
        self.assertIn("VM operation rejected: gateway_busy", text)
        self.assertIn("VM gateway stayed busy for all retries", text)
        self.assertIn('"status docich production $SHA"', text)
        self.assertNotIn("exec docich", text)


if __name__ == "__main__":
    unittest.main()
