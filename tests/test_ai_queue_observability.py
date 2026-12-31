#!/usr/bin/env python3
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "ai_queue_observability.sh"


class AiQueueObservabilityTests(unittest.TestCase):
    def run_bash(self, body, timeout=10):
        with tempfile.TemporaryDirectory() as tmp:
            script = textwrap.dedent(body).format(helper=HELPER, tmp=tmp)
            return subprocess.run(
                ["bash", "-c", script],
                text=True,
                capture_output=True,
                timeout=timeout,
                check=False,
            )

    def test_categories_and_wait_cap_are_fixed_shape(self):
        result = self.run_bash(
            """
            set -u
            _ai_generation_queue_enter() {{ return 0; }}
            source '{helper}'
            printf '%s\n' \
              "$(_ai_queue_observability_holder_category 'RADIO:x:prepass:remote:vercel:m')" \
              "$(_ai_queue_observability_holder_category 'RADIO:main:remote:vercel:m')" \
              "$(_ai_queue_observability_holder_category 'NEWS:spam_check:remote:vercel:m')" \
              "$(_ai_queue_observability_holder_category 'JIJI:research:remote:vercel:m')" \
              "$(_ai_queue_observability_holder_category 'CELEBRATION:x:remote:vercel:m')" \
              "$(_ai_queue_observability_holder_category 'COMMENT:x')" \
              "$(_ai_queue_observability_holder_category '')" \
              "$(_ai_queue_observability_wait_sec 0 9000)" \
              "$(_ai_queue_observability_wait_sec bad bad)"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["radio_prepass", "radio_main", "news", "jiji", "celebration", "other", "unknown", "3600", "0"],
        )

    def test_giveup_records_bounded_category_without_raw_owner_label(self):
        result = self.run_bash(
            """
            set -u
            events='{tmp}/events'
            lock='{tmp}/lock'
            mkdir -p "$lock"
            printf 'pid=999999999\nlabel=RADIO:main:remote:vercel:TOP-SECRET-SENTINEL\n' >"$lock/owner"
            _ai_generation_queue_lock_dir() {{ printf '%s\n' "$lock"; }}
            _ai_stats_record() {{ printf '%s|%s|%s|%s\n' "$1" "$2" "$4" "$6" >>"$events"; }}
            _ai_generation_queue_enter() {{ return 92; }}
            source '{helper}'
            _ai_generation_queue_enter 'RADIO:request:remote:codex:model' >/dev/null 2>&1
            rc=$?
            printf 'rc=%s\n' "$rc"
            cat "$events"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "rc=92")
        self.assertEqual(len(lines), 2, lines)
        self.assertRegex(lines[1], r"^queue_giveup_detail\|QUEUE_GIVEUP\|92\|wait=\d+;holder=radio_main$")
        self.assertNotIn("TOP-SECRET-SENTINEL", result.stdout)
        self.assertNotIn("vercel", lines[1])
        self.assertNotIn("codex", lines[1])

    def test_non_giveup_and_success_do_not_emit_detail(self):
        result = self.run_bash(
            """
            set -u
            events='{tmp}/events'
            _ai_stats_record() {{ printf '%s\n' "$1" >>"$events"; }}
            _ai_generation_queue_enter() {{ return "${{TEST_RC:-0}}"; }}
            source '{helper}'
            TEST_RC=79 _ai_generation_queue_enter 'RADIO:x' >/dev/null 2>&1
            rc79=$?
            TEST_RC=0 _ai_generation_queue_enter 'RADIO:x' >/dev/null 2>&1
            rc0=$?
            printf 'rc79=%s rc0=%s events=%s\n' "$rc79" "$rc0" "$(cat "$events" 2>/dev/null)"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "rc79=79 rc0=0 events=")

    def test_missing_owner_and_preset_category_are_normalized(self):
        result = self.run_bash(
            """
            set -u
            events='{tmp}/events'
            lock='{tmp}/lock'
            mkdir -p "$lock"
            # The production wrapper measures with wall-clock seconds; pin them so
            # this zero-wait assertion cannot cross a one-second boundary.
            date() {{ printf '%s\n' 1700000000; }}
            _ai_generation_queue_lock_dir() {{ printf '%s\n' "$lock"; }}
            _ai_stats_record() {{ printf '%s\n' "$6" >>"$events"; }}
            _ai_generation_queue_enter() {{
              AI_GENERATION_QUEUE_LAST_GIVEUP_HOLDER_CATEGORY="${{PRESET_CATEGORY:-}}"
              return 92
            }}
            source '{helper}'
            _ai_generation_queue_enter 'RADIO:x' >/dev/null 2>&1
            PRESET_CATEGORY=radio _ai_generation_queue_enter 'RADIO:x' >/dev/null 2>&1
            PRESET_CATEGORY=comment _ai_generation_queue_enter 'RADIO:x' >/dev/null 2>&1
            cat "$events"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["wait=0;holder=unknown", "wait=0;holder=radio_main", "wait=0;holder=other"],
        )

    def test_reload_refreshes_base_and_repeated_source_does_not_wrap_recursively(self):
        result = self.run_bash(
            """
            set -u
            marker='{tmp}/marker'
            _ai_generation_queue_enter() {{ printf 'v1\n' >"$marker"; return 0; }}
            source '{helper}'
            _ai_generation_queue_enter() {{ printf 'v2\n' >"$marker"; return 0; }}
            source '{helper}'
            _ai_generation_queue_enter 'RADIO:reload' >/dev/null 2>&1
            first="$(cat "$marker")"
            source '{helper}'
            _ai_generation_queue_enter 'RADIO:reload-again' >/dev/null 2>&1
            second="$(cat "$marker")"
            printf '%s,%s\n' "$first" "$second"
            """
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "v2,v2")

    def test_missing_base_function_fails_closed(self):
        result = self.run_bash(
            """
            set -u
            source '{helper}'
            """
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
