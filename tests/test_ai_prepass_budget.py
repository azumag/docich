from __future__ import annotations

import subprocess
import tempfile
import textwrap
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "ai_prepass_budget.sh"


class AiPrepassBudgetTests(unittest.TestCase):
    def run_bash(self, body: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            script = textwrap.dedent(body).format(helper=HELPER, tmp=tmp)
            return subprocess.run(
                ["bash", "-c", script], text=True, capture_output=True, timeout=10, check=False
            )

    def test_budget_values_are_bounded(self):
        result = self.run_bash(
            """
            set -u
            source {helper}
            RADIO_PREPASS_TOTAL_BUDGET_SEC=0 _ai_prepass_total_budget_sec
            RADIO_PREPASS_TOTAL_BUDGET_SEC=999 _ai_prepass_total_budget_sec
            RADIO_MAIN_TOTAL_BUDGET_SEC=999 _ai_radio_main_total_budget_sec
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["60", "120", "240"])

    def test_expired_prepass_budget_skips_without_provider_failure_output(self):
        result = self.run_bash(
            """
            set -u
            log() {{ :; }}
            ai_generate_list() {{ :; }}
            _ai_dispatch() {{ printf 'provider-ran\n'; }}
            source {helper}
            marker={tmp}/exhausted
            detail={tmp}/detail
            AI_RADIO_BUDGET_EXHAUSTED_MARKER="$marker" \
            AI_RADIO_BUDGET_DETAIL_MARKER="$detail" \
            AI_PREPASS_CHAIN_DEADLINE_EPOCH=1 \
            out=$(_ai_dispatch 'RADIO:weather:prepass' agent {tmp}/prompt 30)
            rc=$?
            printf 'rc=%s out=%s marker=%s detail=%s\n' "$rc" "$out" \
              "$(cat "$marker" 2>/dev/null)" "$(cat "$detail" 2>/dev/null)"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("rc=0 out= marker=1 detail=skipped|", result.stdout)

    def test_prepass_candidate_timeout_is_capped_without_changing_chain_deadline(self):
        result = self.run_bash(
            """
            set -u
            log() {{ :; }}
            ai_generate_list() {{ :; }}
            _ai_dispatch() {{ printf 'timeout=%s\n' "${{4:-}}"; }}
            source {helper}
            detail={tmp}/detail
            now=$(date +%s)
            AI_RADIO_BUDGET_DETAIL_MARKER="$detail" \
            AI_PREPASS_CHAIN_DEADLINE_EPOCH=$((now + 60)) \
            AI_PREPASS_CHAIN_PER_CANDIDATE_CAP_SEC=10 \
            out=$(_ai_dispatch 'RADIO:weather:prepass' agent {tmp}/prompt '')
            rc=$?
            printf 'rc=%s %s detail=%s\n' "$rc" "$out" "$(cat "$detail" 2>/dev/null)"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("rc=0 timeout=10", result.stdout)
        self.assertIn("detail=executed|", result.stdout)

    def test_resourcing_shim_does_not_snapshot_its_own_dispatch_wrapper(self):
        result = self.run_bash(
            """
            set -u
            ai_generate_list() {{ printf 'generation-base\n'; }}
            _ai_dispatch() {{ printf 'dispatch-base\n'; }}
            source {helper}
            source {helper}
            out=$(_ai_dispatch COMMENT agent {tmp}/prompt '')
            printf 'out=%s\n' "$out"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("out=dispatch-base", result.stdout)

    def test_resourcing_after_base_reload_refreshes_the_snapshot(self):
        result = self.run_bash(
            """
            set -u
            ai_generate_list() {{ printf 'old-generation-base\n'; }}
            _ai_dispatch() {{ printf 'old-dispatch-base\n'; }}
            source {helper}
            ai_generate_list() {{ printf 'new-generation-base\n'; }}
            _ai_dispatch() {{ printf 'new-dispatch-base\n'; }}
            source {helper}
            out=$(_ai_dispatch COMMENT agent {tmp}/prompt '')
            printf 'out=%s\n' "$out"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("out=new-dispatch-base", result.stdout)


if __name__ == "__main__":
    unittest.main()
