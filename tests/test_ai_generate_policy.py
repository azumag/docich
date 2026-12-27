from __future__ import annotations

import subprocess
import tempfile
import textwrap
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "lib" / "ai_generate.sh"
HELPER = ROOT / "lib" / "ai_generate_policy.sh"


class AiGeneratePolicyTests(unittest.TestCase):
    def run_bash(self, body: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            script = textwrap.dedent(body).format(base=BASE, helper=HELPER, tmp=tmp)
            return subprocess.run(
                ["bash", "-c", script], text=True, capture_output=True, timeout=10, check=False
            )

    def test_failure_scope_classification_is_fixed(self):
        result = self.run_bash(
            """
            set -u
            source {helper}
            _ai_failure_backoff_scope 'RADIO:weather:prepass'
            _ai_failure_backoff_scope 'RADIO:weather'
            _ai_failure_backoff_scope 'COMMENT:chat'
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["radio_prepass", "radio_main", "default"])

    def test_scoped_failure_backoff_does_not_cross_radio_prepass_boundary(self):
        result = self.run_bash(
            """
            set -u
            export AI_FAILURE_BACKOFF_DIR={tmp}/failure
            mkdir -p "$AI_FAILURE_BACKOFF_DIR"
            _ai_lock_sanitize_key() {{ printf '%s' "$1" | tr -c '[:alnum:]_.-' '_'; }}
            source {helper}
            _ai_failure_backoff_set 'RADIO:weather:prepass' 'opencode:test' 60
            prepass_rc=0 main_rc=0
            _ai_failure_backoff_check 'RADIO:weather:prepass' 'opencode:test' || prepass_rc=$?
            _ai_failure_backoff_check 'RADIO:weather' 'opencode:test' || main_rc=$?
            printf 'prepass=%s main=%s file=%s\n' "$prepass_rc" "$main_rc" \
              "$(test -f "$AI_FAILURE_BACKOFF_DIR/radio_prepass/opencode_test" && echo yes)"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("prepass=1 main=0 file=yes", result.stdout)

    def test_provider_failure_records_scoped_backoff_and_returns_failure(self):
        result = self.run_bash(
            """
            set -u
            export AI_BACKOFF_DIR={tmp}/rate
            export AI_FAILURE_BACKOFF_DIR={tmp}/failure
            export AI_FAMILY_BACKOFF_DIR={tmp}/family
            export AI_FAIL_STREAK_DIR={tmp}/streak
            export AI_BACKOFF_FAILURE_SEC=300
            export AI_FAILURE_STREAK_MAX_BACKOFF_SEC=3600
            export AI_RATE_LIMIT_RC=79 AI_GATE_GIVEUP_RC=91 AI_QUEUE_GIVEUP_RC=92
            mkdir -p "$AI_BACKOFF_DIR" "$AI_FAILURE_BACKOFF_DIR" "$AI_FAMILY_BACKOFF_DIR" "$AI_FAIL_STREAK_DIR"
            printf 'prompt\n' >{tmp}/prompt
            source {base}
            log() {{ :; }}
            _ai_lock_sanitize_key() {{ printf '%s' "$1" | tr -c '[:alnum:]_.-' '_'; }}
            _ai_backoff_dir() {{ printf '%s\n' "$AI_BACKOFF_DIR"; }}
            _ai_fail_streak_dir() {{ printf '%s\n' "$AI_FAIL_STREAK_DIR"; }}
            _ai_agent_spec_valid() {{ return 0; }}
            _ai_backoff_check() {{ return 0; }}
            _ai_backoff_remaining() {{ printf '0\n'; }}
            _ai_backoff_sec_for_agent() {{ printf '60\n'; }}
            _ai_backoff_set() {{ :; }}
            _ai_stats_record() {{ :; }}
            _ai_resolved_model_from_agent() {{ printf '%s\n' "$1"; }}
            _ai_dispatch() {{ return 1; }}
            source {helper}
            ai_generate_list 'RADIO:weather:prepass' {tmp}/prompt 'opencode:test' >/dev/null 2>&1
            rc=$?
            printf 'rc=%s backoff=%s streak=%s\n' "$rc" \
              "$(test -f "$AI_FAILURE_BACKOFF_DIR/radio_prepass/opencode_test" && echo yes)" \
              "$(cat "$AI_FAIL_STREAK_DIR/generic__radio_prepass__opencode_test" 2>/dev/null)"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("rc=1 backoff=yes streak=1", result.stdout)

    def test_vercel_family_breaker_and_chain_summary_use_the_hooked_loop(self):
        result = self.run_bash(
            """
            set -u
            export VERCEL_FREE_AGENTS=x
            export AI_BACKOFF_DIR={tmp}/rate
            export AI_FAILURE_BACKOFF_DIR={tmp}/failure
            export AI_FAMILY_BACKOFF_DIR={tmp}/family
            export AI_FAIL_STREAK_DIR={tmp}/streak
            export AI_STATS_DIR={tmp}/stats
            export AI_GENERATION_QUEUE_ENABLED=0 ELOOP_LIB_DIR={tmp}
            mkdir -p "$AI_BACKOFF_DIR" "$AI_FAILURE_BACKOFF_DIR" "$AI_FAMILY_BACKOFF_DIR" "$AI_FAIL_STREAK_DIR" "$AI_STATS_DIR"
            printf 'prompt\n' >{tmp}/prompt
            source {base}
            source {helper}
            log() {{ :; }}
            _ai_dispatch() {{ return 79; }}
            ai_generate_list TEST {tmp}/prompt 'vercel:a,vercel:b' >/dev/null 2>&1
            python3 - <<'PY2' "$AI_STATS_DIR" "$AI_FAMILY_BACKOFF_DIR"
import json, pathlib, sys
stats = pathlib.Path(sys.argv[1])
rows = [json.loads(line) for path in stats.glob('*.jsonl') for line in path.read_text().splitlines()]
chain = [row for row in rows if row.get('event') == 'chain_summary']
assert chain and 'vrl=2' in chain[-1].get('error', '') and 'vda=2' in chain[-1].get('error', ''), rows
assert (pathlib.Path(sys.argv[2]) / 'vercel').exists()
PY2
            printf 'family-chain-ok\n'
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "family-chain-ok")

    def test_scoped_failure_skip_does_not_record_a_duplicate_chain_failure(self):
        result = self.run_bash(
            """
            set -u
            export AI_BACKOFF_DIR={tmp}/rate
            export AI_FAILURE_BACKOFF_DIR={tmp}/failure
            export AI_FAMILY_BACKOFF_DIR={tmp}/family
            export AI_FAIL_STREAK_DIR={tmp}/streak
            export AI_STATS_DIR={tmp}/stats
            export AI_BACKOFF_FAILURE_SEC=300 AI_GENERATION_QUEUE_ENABLED=0 ELOOP_LIB_DIR={tmp}
            mkdir -p "$AI_BACKOFF_DIR" "$AI_FAILURE_BACKOFF_DIR" "$AI_FAMILY_BACKOFF_DIR" "$AI_FAIL_STREAK_DIR" "$AI_STATS_DIR"
            printf 'prompt\n' >{tmp}/prompt
            source {base}
            source {helper}
            log() {{ :; }}
            _ai_dispatch() {{ return 1; }}
            ai_generate_list 'RADIO:weather:prepass' {tmp}/prompt 'opencode:test' >/dev/null 2>&1
            ai_generate_list 'RADIO:weather:prepass' {tmp}/prompt 'opencode:test' >/dev/null 2>&1
            python3 - <<'PY2' "$AI_STATS_DIR"
import json, pathlib, sys
rows = [json.loads(line) for path in pathlib.Path(sys.argv[1]).glob('*.jsonl') for line in path.read_text().splitlines()]
assert sum(row.get('event') == 'all_failed' for row in rows) == 1, rows
assert sum(row.get('event') == 'chain_summary' for row in rows) == 1, rows
PY2
            printf 'failure-skip-ok\n'
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "failure-skip-ok")


if __name__ == "__main__":
    unittest.main()
