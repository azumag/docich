from __future__ import annotations

import subprocess
import tempfile
import textwrap
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "ai_generate.sh"


class AiGenerateShellTests(unittest.TestCase):
    def run_bash(self, body: str, timeout: int = 10) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            script = textwrap.dedent(body).format(helper=HELPER, tmp=tmp, root=ROOT)
            return subprocess.run(
                ["bash", "-c", script], text=True, capture_output=True, timeout=timeout, check=False
            )

    def test_return_codes_and_explicit_rate_limit_detection_are_fixed(self):
        result = self.run_bash(
            """
            set -u
            log() {{ :; }}
            source '{helper}'
            printf 'rc=%s,%s,%s\n' "$AI_RATE_LIMIT_RC" "$AI_GATE_GIVEUP_RC" "$AI_QUEUE_GIVEUP_RC"
            _ai_rate_limit_text_detected '429 Too Many Requests'; printf 'r429=%s\n' "$?"
            _ai_rate_limit_text_detected 'ordinary provider failure'; printf 'rnormal=%s\n' "$?"
            _contains_provider_error_text 'UnknownError unexpected server error'; printf 'perr=%s\n' "$?"
            _contains_provider_error_text 'ordinary output'; printf 'pnormal=%s\n' "$?"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["rc=79,91,92", "r429=0", "rnormal=1", "perr=0", "pnormal=1"])

    def test_lane_scopes_and_queue_wait_caps_are_fixed(self):
        result = self.run_bash(
            """
            set -u
            log() {{ :; }}
            source '{helper}'
            printf '%s\n' \
              "$(_ai_queue_lock_scope 'RADIO:weather:prepass:remote:vercel:m')" \
              "$(_ai_queue_lock_scope 'JIJI:research')" \
              "$(_ai_queue_lock_scope 'COMMENT:chat')" \
              "$(_ai_queue_lock_scope 'IMPROVE:strategy')" \
              "$(_ai_generation_queue_max_wait_sec 'RADIO:weather')" \
              "$(_ai_generation_queue_max_wait_sec 'IMPROVE:strategy')" \
              "$(_ai_generation_queue_max_wait_sec 'COMMENT:chat')"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["radio", "radio", "comment", "improve", "300", "300", "0"],
        )

    def test_agent_spec_validation_and_model_resolution_are_fixed(self):
        result = self.run_bash(
            """
            set -u
            log() {{ :; }}
            export VERCEL_FREE_AGENTS='vercel:zai/glm-5.3-flash'
            source '{helper}'
            for agent in codex codex:model opencode:model opencode-go:model openrouter:model vercel:zai/glm-5.3-flash amd:model local local:model minimax unknown; do
              _ai_agent_spec_valid "$agent"; printf '%s=%s\n' "$agent" "$?"
            done
            printf 'resolved=%s,%s,%s\n' \
              "$(_ai_resolved_model_from_agent 'opencode:muse')" \
              "$(_ai_resolved_model_from_agent 'amd:deepseek')" \
              "$(_ai_resolved_model_from_agent 'local')"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "codex=0",
                "codex:model=0",
                "opencode:model=0",
                "opencode-go:model=0",
                "openrouter:model=0",
                "vercel:zai/glm-5.3-flash=0",
                "amd:model=0",
                "local=0",
                "local:model=0",
                "minimax=1",
                "unknown=1",
                "resolved=opencode/muse,amd-token-factory/deepseek,gemma4:12b",
            ],
        )



    def test_output_guard_falls_back_to_canonical_python_implementation(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            source '{helper}'
            output="$(printf '<think>hidden</think>本文です。\n' | DOCICH_BIN=/nonexistent _ai_guard_model_output)"
            printf 'guard=%s\n' "$output"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "guard=本文です。")

    def test_shell_helper_composes_with_policy_budget_and_queue_shims(self):
        result = self.run_bash(
            """
            set -u
            log() {{ :; }}
            source '{helper}'
            source '{root}/lib/ai_generate_policy.sh'
            source '{root}/lib/ai_prepass_budget.sh'
            source '{root}/lib/ai_queue_observability.sh'
            declare -F ai_generate_list >/dev/null
            declare -F _ai_dispatch >/dev/null
            declare -F _ai_generation_queue_enter >/dev/null
            printf 'compose=ok\n'
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "compose=ok")

    def test_opencode_timeout_with_rate_limit_text_is_not_explicit_rate_limit(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            mkdir -p '{tmp}/bin' '{tmp}/stats' '{tmp}/backoff' '{tmp}/streak'
            cat >'{tmp}/bin/opencode' <<'EOF'
            #!/usr/bin/env bash
            printf 'Error: OpenCode upstream rate limit (429); stopped internal retry\n' >&2
            sleep 30
            EOF
            chmod +x '{tmp}/bin/opencode'
            printf 'prompt\n' >'{tmp}/prompt'
            export OPENCODE_BIN='{tmp}/bin/opencode' AI_GENERATION_QUEUE_ENABLED=0 OPENCODE_ABORT_RETRY_WAIT_SEC=0
            export AI_STATS_DIR='{tmp}/stats' AI_BACKOFF_DIR='{tmp}/backoff' AI_FAIL_STREAK_DIR='{tmp}/streak' ELOOP_LIB_DIR='{tmp}'
            source '{helper}'
            _ai_call_opencode_unqueued 'TEST:timeout429' 'opencode:x-timeout-f-free' '{tmp}/prompt' 1 >/dev/null 2>/dev/null
            rc=$?
            printf 'rc=%s\n' "$rc"
            """,
            timeout=8,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "rc=1")

    def test_opencode_explicit_rate_limit_returns_dedicated_rc(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            mkdir -p '{tmp}/bin' '{tmp}/stats' '{tmp}/backoff' '{tmp}/streak'
            cat >'{tmp}/bin/opencode' <<'EOF'
            #!/usr/bin/env bash
            printf 'Error: {{"name":"ProviderError","message":"429 Too Many Requests"}}\n' >&2
            exit 1
            EOF
            chmod +x '{tmp}/bin/opencode'
            printf 'prompt\n' >'{tmp}/prompt'
            export OPENCODE_BIN='{tmp}/bin/opencode' AI_GENERATION_QUEUE_ENABLED=0 OPENCODE_ABORT_RETRY_WAIT_SEC=0
            export AI_STATS_DIR='{tmp}/stats' AI_BACKOFF_DIR='{tmp}/backoff' AI_FAIL_STREAK_DIR='{tmp}/streak' ELOOP_LIB_DIR='{tmp}'
            source '{helper}'
            _ai_call_opencode_unqueued 'TEST:real429' 'opencode:x-real429-f' '{tmp}/prompt' 30 >/dev/null 2>/dev/null
            rc=$?
            printf 'rc=%s\n' "$rc"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "rc=79")



    def test_stats_record_serializes_control_and_quote_characters_as_json(self):
        result = self.run_bash(
            r"""
            set -u
            mkdir -p '{tmp}/stats'
            export AI_STATS_DIR='{tmp}/stats'
            source '{helper}'
            _ai_stats_record fail $'BAD"LABEL\nnext' 'agent"x' 1 'model\\z' $'err"line\nnext'
            files=("$AI_STATS_DIR"/*.jsonl)
            python3 -c 'import json,sys; row=json.loads(open(sys.argv[1], encoding="utf-8").read()); assert row["label"] == sys.argv[2]; assert row["agent"] == "agent\"x"; assert row["resolved_model"] == "model\\z"; assert row["error"] == sys.argv[3]' \
              "${{files[0]}}" $'BAD"LABEL\nnext' $'err"line\nnext'
            printf 'json-ok\n'
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "json-ok")

    def test_ai_generate_does_not_leak_rc_into_the_calling_shell(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            source '{helper}'
            printf 'prompt\n' >'{tmp}/prompt'
            _ai_dispatch() {{ printf 'x'; return 1; }}
            rc=sentinel
            ai_generate TEST '{tmp}/prompt' codex >/dev/null 2>&1 || true
            printf 'rcvar=%s\n' "$rc"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "rcvar=sentinel")

    def test_local_llm_http_429_is_rate_limited_instead_of_empty_output(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            mkdir -p '{tmp}/bin'
            cat >'{tmp}/bin/curl' <<'EOF'
            #!/usr/bin/env bash
            case " $* " in
            *" -f "*)
              printf 'curl: (22) The requested URL returned error: 429 Too Many Requests\n' >&2
              exit 22
              ;;
            esac
            printf '{{"error":"rate limit"}}'
            exit 0
            EOF
            chmod +x '{tmp}/bin/curl'
            printf 'prompt\n' >'{tmp}/prompt'
            source '{helper}'
            PATH='{tmp}/bin':"$PATH" _ai_call_local_llm_unqueued TEST '{tmp}/prompt' test-model 5 >/dev/null 2>/dev/null
            printf 'rc=%s\n' "$?"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "rc=79")


    def test_generate_list_preserves_detailed_validator_rejection_bucket(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            source '{helper}'
            printf 'prompt\n' >'{tmp}/prompt'
            validator_detailed() {{ return 14; }}
            _radio_is_valid_generation_candidate() {{ return 22; }}
            plain_validator() {{ return 14; }}
            _ai_call_codex() {{ printf 'bad'; return 0; }}
            export AI_GENERATION_QUEUE_ENABLED=0 AI_STATS_DIR='{tmp}/stats' AI_BACKOFF_DIR='{tmp}/backoff'
            export AI_FAIL_STREAK_DIR='{tmp}/streak' AI_FAILURE_BACKOFF_DIR='{tmp}/failure'
            export AI_FAMILY_BACKOFF_DIR='{tmp}/family' ELOOP_LIB_DIR='{tmp}'
            mkdir -p "$AI_STATS_DIR" "$AI_BACKOFF_DIR" "$AI_FAIL_STREAK_DIR" "$AI_FAILURE_BACKOFF_DIR" "$AI_FAMILY_BACKOFF_DIR"
            run_case() {{
              rm -f "$AI_STATS_DIR"/*.jsonl
              ai_generate_list TEST '{tmp}/prompt' 'codex:bad' '' "$1" >/dev/null 2>/dev/null || true
              if grep -q '"error":"validator_invalid_comment_talk"' "$AI_STATS_DIR"/*.jsonl; then
                printf '%s=mapped\n' "$1"
              elif grep -q '"error":"invalid output rejected by validator"' "$AI_STATS_DIR"/*.jsonl; then
                printf '%s=generic\n' "$1"
              else
                printf '%s=missing\n' "$1"
              fi
            }}
            run_case validator_detailed
            rm -f "$AI_STATS_DIR"/*.jsonl
            ai_generate_list TEST '{tmp}/prompt' 'codex:bad' '' _radio_is_valid_generation_candidate >/dev/null 2>/dev/null || true
            if grep -q '"error":"validator_radio_parse_failed"' "$AI_STATS_DIR"/*.jsonl; then
              printf 'radio=mapped\n'
            else
              printf 'radio=missing\n'
            fi
            run_case plain_validator
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["validator_detailed=mapped", "radio=mapped", "plain_validator=generic"])

    def test_generate_list_validator_runs_once_in_base_and_policy_implementations(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            source '{helper}'
            printf 'prompt\n' >'{tmp}/prompt'
            validator() {{ printf 'x\n' >>'{tmp}/count'; [ "$1" = good ]; }}
            _ai_call_codex() {{ if [ "$2" = codex:bad ]; then printf 'bad'; else printf 'good'; fi; }}
            export AI_GENERATION_QUEUE_ENABLED=0 AI_STATS_DIR='{tmp}/stats' AI_BACKOFF_DIR='{tmp}/backoff'
            export AI_FAIL_STREAK_DIR='{tmp}/streak' AI_FAILURE_BACKOFF_DIR='{tmp}/failure'
            export AI_FAMILY_BACKOFF_DIR='{tmp}/family' ELOOP_LIB_DIR='{tmp}'
            mkdir -p "$AI_STATS_DIR" "$AI_BACKOFF_DIR" "$AI_FAIL_STREAK_DIR" "$AI_FAILURE_BACKOFF_DIR" "$AI_FAMILY_BACKOFF_DIR"
            run_case() {{
              : >'{tmp}/count'
              out=$(ai_generate_list TEST '{tmp}/prompt' 'codex:bad,codex:good' '' validator)
              printf '%s=%s:%s\n' "$1" "$out" "$(wc -l <'{tmp}/count')"
            }}
            run_case base
            source '{root}/lib/ai_generate_policy.sh'
            run_case policy
            source '{root}/lib/ai_prepass_budget.sh'
            run_case budget
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["base=good:2", "policy=good:2", "budget=good:2"])

    def test_generate_list_mktemp_fallback_does_not_validate_failed_dispatch(self):
        result = self.run_bash(
            r"""
            set -u
            log() {{ :; }}
            source '{helper}'
            mkdir -p '{tmp}/bin'
            cat >'{tmp}/bin/mktemp' <<'EOF'
            #!/bin/sh
            case "$1" in /tmp/ai_dispatch_validation*) exit 1 ;; esac
            exec /usr/bin/mktemp "$@"
            EOF
            chmod +x '{tmp}/bin/mktemp'
            printf 'prompt\n' >'{tmp}/prompt'
            validator() {{ printf 'x\n' >>'{tmp}/count'; [ "$1" = good ]; }}
            _ai_call_codex() {{ printf 'bad'; return 1; }}
            export PATH='{tmp}/bin':"$PATH"
            export AI_GENERATION_QUEUE_ENABLED=0 AI_STATS_DIR='{tmp}/stats' AI_BACKOFF_DIR='{tmp}/backoff'
            export AI_FAIL_STREAK_DIR='{tmp}/streak' AI_FAILURE_BACKOFF_DIR='{tmp}/failure'
            export AI_FAMILY_BACKOFF_DIR='{tmp}/family' ELOOP_LIB_DIR='{tmp}'
            mkdir -p "$AI_STATS_DIR" "$AI_BACKOFF_DIR" "$AI_FAIL_STREAK_DIR" "$AI_FAILURE_BACKOFF_DIR" "$AI_FAMILY_BACKOFF_DIR"
            : >'{tmp}/count'
            out=$(ai_generate_list TEST '{tmp}/prompt' 'codex:bad' '' validator)
            rc=$?
            printf 'rc=%s:count=%s:out=%s\n' "$rc" "$(wc -l <'{tmp}/count')" "$out"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "rc=1:count=0:out=")


if __name__ == "__main__":
    unittest.main()
