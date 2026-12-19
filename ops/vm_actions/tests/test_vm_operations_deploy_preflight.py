"""docich#6014: runner-side deploy preflight before bundle creation.

docich#6010 left the production checkout HEAD on a pre-squash commit that
squash merge made unreachable from main. #6009's full-bundle fallback then
carried the deploy to the gateway stage before it failed closed, so the
out-of-band commit surfaced late as a bad object / deploy reject. The
"Create deployment bundle" step must now refuse a status-reported base
that is not an ancestor of the requested SHA before any bundle exists,
and name the checkout ref in the abort message.
"""

import json
import re
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/vm-operations.yml"
GATEWAY = ROOT / "ops/vm_actions/gateway.py"


class DeployPreflightWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        start = self.text.index("- name: Create deployment bundle")
        end = self.text.index("- name: Upload candidate to VM staging", start)
        self.step = self.text[start:end]

    def test_status_is_fetched_once_and_parsed_for_base_and_ref(self):
        # One status call feeds both the thin-bundle base and the preflight
        # message; a second SSH round-trip would double the latency the
        # #3344 comment budgets.
        self.assertEqual(self.step.count("status docich production $SHA"), 1)
        self.assertIn('status_json="$(ssh', self.step)
        self.assertIn('.get("sha")', self.step)
        self.assertIn('.get("head_ref")', self.step)

    def test_preflight_refuses_non_ancestor_base_before_bundle_create(self):
        preflight = self.step.index("preflight_reason=")
        thin = self.step.index('bundle create "$RUNNER_TEMP/vm-payload" HEAD "^$base"')
        full = self.step.index('bundle create "$RUNNER_TEMP/vm-payload" HEAD\n')
        self.assertLess(preflight, thin)
        self.assertLess(preflight, full)
        self.assertIn('merge-base --is-ancestor "$base" "$SHA"', self.step)
        self.assertIn('cat-file -e "$base^{commit}"', self.step)
        self.assertIn("exit 1", self.step)

    def test_abort_names_the_out_of_band_commit_and_worktree_rule(self):
        self.assertIn("deploy preflight refused", self.step)
        self.assertIn("production HEAD: ${base} (ref: ${head_ref:-unknown})", self.step)
        self.assertIn("/home/ubuntu/worktrees/", self.step)

    def test_undecidable_bases_still_fall_back_to_full_bundle(self):
        # status failure / empty or invalid base / base == SHA carry no
        # judgment material; only a concrete non-ancestor base aborts.
        self.assertIn('[[ "$base" =~ ^[0-9a-f]{40}$ && "$base" != "$SHA" ]]', self.step)
        self.assertIn("bootstrap", self.step)

    def test_comment_matches_live_head_semantics(self):
        # The recorded-baseline wording was stale: status_result returns
        # rev-parse HEAD, not current/docich.json's sha.
        self.assertIn("live HEAD", self.step)
        self.assertNotIn("記録された sha", self.step)


class ProjectionResponseParseTests(unittest.TestCase):
    """Run the workflow's own deploy-response parser on gateway JSON."""

    def outputs(self, response):
        text = WORKFLOW.read_text(encoding="utf-8")
        blocks = [textwrap.dedent(block) for block in re.findall(
            r'python3 - "\$out" >> "\$GITHUB_OUTPUT" <<\'PY\'\n(.*?)\n\s*PY\n', text, re.S)]
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0], blocks[1])
        result = subprocess.run([sys.executable, "-c", blocks[0], json.dumps(response)],
                                capture_output=True, text=True, check=True, timeout=30)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def test_applied_projection_fields(self):
        # Owner decision 2026-12-20: deploys always apply the full projection;
        # the parser exposes only status/from and no deferral vocabulary.
        out = self.outputs({"projection": {"status": "applied", "from": "a" * 40, "to": "b" * 40}})
        self.assertEqual(out["projection_status"], "applied")
        self.assertEqual(out["projection_from"], "a" * 40)
        self.assertNotIn("projection_reason", out)
        self.assertNotIn("projection_advanced_status", out)

    def test_hostile_or_legacy_values_are_filtered(self):
        # The parser is a type-safety filter, not a status/from coupling:
        # status passes through only when exactly 'applied', and 'from' only
        # when it is a valid hex sha. Downstream consumers re-validate both
        # (restart scopes gate on status == 'applied' && hex from; the chat
        # worker step falls back to BEFORE_SHA on an invalid base), so each
        # field is filtered independently.
        cases = [
            # legacy 'deferred' must not propagate as a status the workflow
            # branches on; the valid sha still passes the hex filter.
            ({"status": "deferred", "reason": "active:active_ab", "from": "a" * 40},
             "", "a" * 40),
            # newline injection in status and a non-sha 'from' both drop.
            ({"status": "x\ny=1", "from": "not-a-sha"},
             "", ""),
            # 'applied' is a legitimate status; a non-hex 'from' still drops.
            ({"status": "applied", "from": "z" * 40},
             "applied", ""),
        ]
        for projection, want_status, want_from in cases:
            with self.subTest(projection=projection):
                out = self.outputs({"projection": projection})
                self.assertEqual(out["projection_status"], want_status)
                self.assertEqual(out["projection_from"], want_from)

    def test_no_deferral_handling_remains_in_the_workflow(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("Fail on refused partial Soren projection", text)
        self.assertNotIn("Fail on Soren projection deferral", text)
        self.assertNotIn("projection_advanced_files", text)
        self.assertNotIn("soren_radio_activation_scope.py deferred", text)
        self.assertNotIn("soren_chat_activation_scope.py deferred", text)


class StatusHeadRefTests(unittest.TestCase):
    def test_status_reports_the_checkout_ref_for_the_preflight_message(self):
        text = GATEWAY.read_text(encoding="utf-8")
        self.assertIn("'head_ref':head_ref", text)
        self.assertIn("rev-parse','--abbrev-ref','HEAD'", text)


if __name__ == "__main__":
    unittest.main()
