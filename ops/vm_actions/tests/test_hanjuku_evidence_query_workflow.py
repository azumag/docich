"""Hanjuku Actions evidence query contracts; synthetic, no production access."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import hanjuku_evidence_gateway as gateway
import gateway_entry as entry
from test_hanjuku_evidence import EvidenceFixture, RID, canonical, run_state
from temp_roots import real_tempdir

AUTH_PATH = HERE / "authorize_hanjuku_evidence_query.py"
WORKFLOW = ROOT / ".github" / "workflows" / "hanjuku-evidence-query.yml"


def list_validator_source():
    """The exact python block the workflow runs on the candidate list."""
    workflow = WORKFLOW.read_text(encoding="utf-8")
    section = workflow.split("- name: List completed Hanjuku runtimes", 1)[1]
    heredoc = section.split("<<'PY'\n", 1)[1]
    return textwrap.dedent(heredoc.split("\n          PY\n", 1)[0])


def run_list_validator(payload):
    with real_tempdir() as directory:
        path = Path(directory) / "candidates.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-", str(path)], input=list_validator_source(),
            text=True, capture_output=True)


def native_terminal_reasons():
    """Terminal reasons the producer (src/docich/hanjuku_run.py) can emit."""
    source = (ROOT / "src/docich/hanjuku_run.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assignment = next(n for n in tree.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "TERMINAL_REASONS"
                              for t in n.targets))
    return set(ast.literal_eval(assignment.value.args[0]))


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.auth = load(AUTH_PATH, "hanjuku_evidence_query_auth_test")

    def env(self, body="/hanjuku-evidence list"):
        return {
            "GITHUB_REPOSITORY": "azumag/docich",
            "GITHUB_REPOSITORY_ID": "1327276249",
            "GITHUB_REPOSITORY_OWNER": "azumag",
            "GITHUB_REPOSITORY_OWNER_ID": "9018513",
            "GITHUB_ACTOR": "azumag",
            "GITHUB_ACTOR_ID": "9018513",
            "GITHUB_TRIGGERING_ACTOR": "azumag",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_PROTECTED": "true",
            "GITHUB_DEFAULT_BRANCH": "main",
            "GITHUB_WORKFLOW_REF": self.auth.WORKFLOW,
            "GITHUB_EVENT_NAME": "issue_comment",
            "GITHUB_EVENT_ACTION": "created",
            "GITHUB_SHA": "a" * 40,
            "ISSUE_NUMBER": "1339",
            "COMMENT_BODY": body,
            "COMMENT_AUTHOR": "azumag",
            "COMMENT_AUTHOR_ID": "9018513",
        }

    def test_exact_list_and_export_commands(self):
        self.assertEqual(self.auth.authorize(self.env()), ("list", ""))
        self.assertEqual(
            self.auth.authorize(self.env("/hanjuku-evidence export g12-12345678")),
            ("export", "g12-12345678"),
        )

    def test_github_final_newline_is_command_transport_framing(self):
        self.assertEqual(self.auth.authorize(self.env("/hanjuku-evidence list\n")), ("list", ""))
        self.assertEqual(
            self.auth.authorize(self.env("/hanjuku-evidence export g12-12345678\r\n")),
            ("export", "g12-12345678"),
        )

    def test_wrong_owner_issue_event_or_ref_is_rejected(self):
        cases = {
            "GITHUB_ACTOR_ID": "1",
            "GITHUB_TRIGGERING_ACTOR": "someone",
            "GITHUB_REF": "refs/heads/other",
            "GITHUB_REF_PROTECTED": "false",
            "GITHUB_WORKFLOW_REF": "other",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_EVENT_ACTION": "edited",
            "ISSUE_NUMBER": "1338",
            "COMMENT_AUTHOR": "someone",
            "COMMENT_AUTHOR_ID": "1",
        }
        for key, value in cases.items():
            env = self.env()
            env[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.auth.authorize(env)

    def test_selector_is_explicit_and_has_no_shell_surface(self):
        for body in (
            "/hanjuku-evidence export latest",
            "/hanjuku-evidence export active",
            "/hanjuku-evidence export g01-12345678",
            "/hanjuku-evidence export ../g12-12345678",
            "/hanjuku-evidence export g12-12345678 extra",
            "/hanjuku-evidence export g12-12345678;id",
            "/hanjuku-evidence",
            " /hanjuku-evidence list",
            "/hanjuku-evidence list ",
            "/hanjuku-evidence export g12-12345678\t",
            "/hanjuku-evidence list\n\n",
            "/hanjuku-evidence list\n/hanjuku-evidence list",
            "",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.auth.authorize(self.env(body))


class QueryGatewayTests(EvidenceFixture, unittest.TestCase):
    def test_query_parser_accepts_only_list_or_explicit_runtime(self):
        sha = "a" * 40
        self.assertEqual(
            gateway.parse_query_command(
                f"hanjuku_evidence_query docich production {sha} list"
            ),
            (sha, "list", None),
        )
        self.assertEqual(
            gateway.parse_query_command(
                f"hanjuku_evidence_query docich production {sha} export {RID}"
            ),
            (sha, "export", RID),
        )
        for command in (
            f"hanjuku_evidence_query docich production {sha} export latest",
            f"hanjuku_evidence_query docich production {sha} export {RID};id",
            f"hanjuku_evidence_query docich preview {sha} list",
            f"hanjuku_evidence_query docich production main list",
            f"hanjuku_evidence_query docich production {sha} list extra",
            f" hanjuku_evidence_query docich production {sha} list",
        ):
            with self.subTest(command=command), self.assertRaises(Exception):
                gateway.parse_query_command(command)

    def test_completed_candidate_list_is_ids_and_fixed_counters_only(self):
        payload = json.loads(gateway._completed_candidates(self.state))
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["status"], "ok")
        self.assertFalse(payload["truncated"])
        self.assertEqual(len(payload["runtimes"]), 1)
        item = payload["runtimes"][0]
        self.assertEqual(item["runtime_id"], RID)
        self.assertEqual(
            set(item),
            {"runtime_id", "generation", "terminal_reason", "observations", "actions_sent"},
        )

    def test_active_runtime_is_not_offered(self):
        (self.state / "game_switch.json").write_text(json.dumps(
            canonical(phase="ready", active={"runtime_id": RID, "generation": 7})
        ))
        payload = json.loads(gateway._completed_candidates(self.state))
        self.assertEqual(payload["runtimes"], [])

    def test_retiring_runtime_is_not_offered(self):
        (self.state / "game_switch.json").write_text(json.dumps(
            canonical(retiring=[{"runtime_id": RID, "generation": 7}])
        ))
        self.assertEqual(json.loads(gateway._completed_candidates(self.state))["runtimes"], [])

    def test_candidate_mutation_is_not_offered(self):
        original = gateway.evidence._read
        reads = 0

        def changing(parent, name, limit, **kw):
            nonlocal reads
            value = original(parent, name, limit, **kw)
            if name == "hanjuku_run.json":
                reads += 1
                if reads == 2:
                    return value + b" "
            return value

        with patch.object(gateway.evidence, "_read", side_effect=changing):
            self.assertEqual(json.loads(gateway._completed_candidates(self.state))["runtimes"], [])

    def test_candidate_query_time_budget(self):
        with patch.object(gateway.time, "monotonic", side_effect=[0, 4]):
            with self.assertRaisesRegex(gateway.evidence.EvidenceError, "query_budget_exceeded"):
                gateway._completed_candidates(self.state)

    def test_nonterminal_runtime_is_not_offered(self):
        (self.run / "hanjuku_run.json").write_text(
            json.dumps(run_state(terminal_reason=None))
        )
        payload = json.loads(gateway._completed_candidates(self.state))
        self.assertEqual(payload["runtimes"], [])

    def test_every_native_terminal_candidate_passes_the_workflow_validator(self):
        # #2290: the run at dad97e6e failed with the generic "invalid Hanjuku
        # candidate" and no artifact because the validator's accepted
        # terminal_reason set lagged the producer (input_stalled was missing).
        # Bind the gateway's own candidate payload to the workflow validator
        # for every native terminal reason so the schemas cannot drift again.
        for reason in sorted(native_terminal_reasons()):
            with self.subTest(reason=reason):
                fields = {}
                if reason == "screen_stalled":
                    fields["unchanged_seconds"] = 300
                elif reason == "input_stalled":
                    fields.update(observed_monotonic=612, last_input_monotonic=10,
                                  observations=130, last_input_observations=5)
                (self.run / "hanjuku_run.json").write_bytes(
                    gateway.evidence._dump(run_state(terminal_reason=reason, **fields)))
                payload = json.loads(gateway._completed_candidates(self.state))
                self.assertEqual(
                    [item["terminal_reason"] for item in payload["runtimes"]], [reason])
                result = run_list_validator(payload)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_runtime_scan_has_independent_bound(self):
        with patch.object(gateway, "MAX_RUNTIME_ENTRIES", 0), self.assertRaisesRegex(
            Exception, "runtime_scan_limit"
        ):
            gateway._completed_candidates(self.state)

    def test_query_export_returns_verified_plain_zip_without_encryption(self):
        sha = "a" * 40
        command = f"hanjuku_evidence_query docich production {sha} export {RID}"
        archive = b"PK\x03\x04synthetic-private-zip"
        with patch.object(gateway, "load_config", return_value={}), \
                patch.object(gateway, "operations_lock") as lock, \
                patch.object(gateway, "_ready"), \
                patch.object(gateway, "verify_gateway_contract", return_value=None), \
                patch.object(gateway, "activate_checkout_evidence", return_value=gateway.evidence), \
                patch.object(gateway.evidence, "snapshot", return_value=({"runtime_id": RID}, {}, [])), \
                patch.object(gateway.evidence, "build_archive", return_value=archive):
            lock.return_value.__enter__ = Mock(return_value=None)
            lock.return_value.__exit__ = Mock(return_value=False)
            self.assertEqual(gateway.query(None, "/ignored", command), archive)

    def test_dispatcher_routes_query_to_fixed_gateway(self):
        core, fixed = Mock(), Mock()
        fixed.main.return_value = 0
        command = "hanjuku_evidence_query docich production " + "a" * 40 + " list"
        with patch.dict(sys.modules, {"gateway": core, "hanjuku_evidence_gateway": fixed}), \
                patch.object(sys, "argv", ["entry", "/etc/azumag-vm-ops.json"]), \
                patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": command}):
            self.assertEqual(entry.main(), 0)
            fixed.main.assert_called_once_with(core, "/etc/azumag-vm-ops.json")
            core.main.assert_not_called()


class WorkflowContractTests(unittest.TestCase):
    def setUp(self):
        self.workflow = WORKFLOW.read_text()

    def test_fixed_owner_issue_and_plaintext_artifact(self):
        for required in (
            "issue_comment:",
            "github.event.issue.number == 1339",
            "github.actor_id == 9018513",
            "github.event.comment.user.id == 9018513",
            "startsWith(github.event.comment.body, '/hanjuku-evidence ')",
            "environment: vm-operations",
            "contents: read",
            "persist-credentials: false",
            "hanjuku_evidence_query docich production $SHA list",
            "hanjuku_evidence_query docich production $SHA export $RUNTIME_ID",
            "output/candidates.json",
            "output/evidence.zip",
            "retention-days: 1",
            "StrictHostKeyChecking=yes",
        ):
            self.assertIn(required, self.workflow)
        for forbidden in (
            "pull_request_target:",
            "schedule:",
            "contents: write",
            "exec docich",
            "diagnostics docich",
            "evidence.cms",
            "openssl req",
            "private.pem",
        ):
            self.assertNotIn(forbidden, self.workflow)

    def test_artifact_upload_is_only_the_query_output_directory(self):
        upload = self.workflow.split("- name: Upload short-lived plaintext query result", 1)[1]
        self.assertIn("path: $" + "{{ runner.temp }}/hanjuku-query/output", upload)
        self.assertNotIn("/ssh", upload)

    # --- #2290: the list validator must name the failing field so a rejected
    # run is diagnosable, without echoing any candidate value. The accepted
    # terminal-reason set is covered by
    # ops/vm_actions/tests/test_hanjuku_evidence_candidate_terminals.py.

    def list_validator_source(self):
        return list_validator_source()

    def run_list_validator(self, payload):
        return run_list_validator(payload)

    @staticmethod
    def candidate(**kw):
        return {"runtime_id": RID, "generation": 7, "terminal_reason": "game_over",
                "observations": 10, "actions_sent": 200, **kw}

    @staticmethod
    def candidate_list(*items):
        return {"schema": 1, "status": "ok", "runtimes": list(items), "truncated": False}

    def test_list_validator_accepts_a_well_formed_candidate(self):
        result = self.run_list_validator(self.candidate_list(self.candidate()))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_list_validator_rejects_with_finite_field_classification(self):
        cases = {
            "field=terminal_reason": self.candidate(terminal_reason="manual_stop"),
            "field=runtimes.keys": self.candidate(unexpected="x"),
            "field=runtimes.item": "not-a-dict",
            "field=runtime_id": self.candidate(runtime_id="h7-1234abcd"),
            "field=generation": self.candidate(generation=8),
            "field=observations": self.candidate(observations=-1),
            "field=actions_sent": self.candidate(actions_sent=True),
        }
        for expected, item in cases.items():
            with self.subTest(item=item):
                result = self.run_list_validator(self.candidate_list(item))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
                # Only the fixed field name is published, never a dump.
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("manual_stop", result.stderr)

    def test_list_validator_accepts_fixed_drift_warning_metadata(self):
        payload = self.candidate_list(self.candidate())
        payload.update(
            gateway_drift=True,
            drift_source="gateway.py",
            drift_sources=["gateway.py"],
            installed_sha="a" * 64,
            checkout_sha="b" * 64,
            drift_recovery="rerun ops/vm_actions/install_vm_gateway.sh through the administrator path",
        )
        result = self.run_list_validator(payload)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_list_validator_accepts_fixed_contract_notice_metadata(self):
        payload = self.candidate_list(self.candidate())
        payload.update(
            gateway_sha_differs=True,
            contract_source="gateway.py",
            gateway_contract_version=1,
            required_gateway_contract_version=1,
            installed_sha="a" * 64,
            checkout_sha="b" * 64,
        )
        result = self.run_list_validator(payload)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_list_validator_rejects_malformed_contract_notice_metadata(self):
        for key, value in (
            ("gateway_sha_differs", False),
            ("contract_source", "hanjuku_evidence.py"),
            ("gateway_contract_version", 0),
            ("required_gateway_contract_version", "1"),
            ("installed_sha", "not-a-sha"),
        ):
            with self.subTest(key=key):
                payload = self.candidate_list(self.candidate())
                payload.update(
                    gateway_sha_differs=True,
                    contract_source="gateway.py",
                    gateway_contract_version=1,
                    required_gateway_contract_version=1,
                    installed_sha="a" * 64,
                    checkout_sha="b" * 64,
                )
                payload[key] = value
                result = self.run_list_validator(payload)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid Hanjuku candidate gateway notice", result.stderr)

    def test_list_validator_rejects_mixed_legacy_and_contract_notice_metadata(self):
        payload = self.candidate_list(self.candidate())
        payload.update(
            gateway_sha_differs=True,
            contract_source="gateway.py",
            gateway_contract_version=1,
            required_gateway_contract_version=1,
            installed_sha="a" * 64,
            checkout_sha="b" * 64,
            gateway_drift=True,
        )
        result = self.run_list_validator(payload)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid Hanjuku candidate gateway notice", result.stderr)

    def test_list_validator_rejects_malformed_drift_warning_metadata(self):
        for key, value in (
            ("gateway_drift", False),
            ("installed_sha", "not-a-sha"),
            ("drift_sources", []),
            ("drift_recovery", "automatically update the gateway"),
            ("drift_source", "arbitrary attacker-controlled text"),
        ):
            with self.subTest(key=key):
                payload = self.candidate_list(self.candidate())
                payload.update(
                    gateway_drift=True,
                    drift_source="gateway.py",
                    drift_sources=["gateway.py"],
                    installed_sha="a" * 64,
                    checkout_sha="b" * 64,
                    drift_recovery="rerun ops/vm_actions/install_vm_gateway.sh through the administrator path",
                )
                payload[key] = value
                result = self.run_list_validator(payload)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid Hanjuku candidate drift warning", result.stderr)

    def test_list_validator_still_rejects_broken_envelope(self):
        for payload in (
            {"schema": 2, "status": "ok", "runtimes": [], "truncated": False},
            {"schema": 1, "status": "error", "runtimes": [], "truncated": False},
            {"schema": 1, "status": "ok", "runtimes": [self.candidate()] * 21,
             "truncated": False},
        ):
            with self.subTest(payload=payload):
                result = self.run_list_validator(payload)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid Hanjuku candidate list", result.stderr)

    def test_shell_blocks_parse(self):
        blocks = re.findall(r"        run: \|\n((?:          [^\n]*\n|\n)+)", self.workflow)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            subprocess.run(["bash", "-n"], input=textwrap.dedent(block), text=True, check=True)

    def test_current_main_checks_fail_closed_before_transport_and_upload(self):
        # Execute the actual workflow check with a fake git remote; a queued
        # comment must not publish an old deployed SHA after main advances.
        check = 'current="$(git -C control ls-remote --exit-code origin refs/heads/main | cut -f1)"'
        self.assertEqual(self.workflow.count(check), 3)
        auth = self.workflow.index(check)
        transport = self.workflow.index(check, auth + 1)
        publish = self.workflow.index(check, transport + 1)
        self.assertLess(auth, self.workflow.index('- name: Configure pinned SSH transport'))
        self.assertLess(transport, self.workflow.index('status_json='))
        self.assertGreater(publish, self.workflow.index('from receive_hanjuku_evidence import verify_archive'))
        self.assertLess(publish, self.workflow.index('uses: actions/upload-artifact@'))
        with real_tempdir() as directory:
            fake = Path(directory) / 'git'
            fake.write_text('#!/bin/bash\nprintf "%s\\trefs/heads/main\\n" "$REMOTE_SHA"\nexit "${REMOTE_RC:-0}"\n')
            fake.chmod(0o700)
            for remote, rc, expected in [('a' * 40, '0', 0), ('b' * 40, '0', 1), ('a' * 40, '1', 1)]:
                env = dict(os.environ, PATH=directory + os.pathsep + os.environ['PATH'],
                           SHA='a' * 40, REMOTE_SHA=remote, REMOTE_RC=rc)
                result = subprocess.run(['bash', '-c', 'set -euo pipefail\n' + check + '\n[[ "$current" == "$SHA" ]]'], env=env)
                self.assertEqual(result.returncode == 0, expected == 0)

    def test_exact_production_wait_is_bounded_and_inside_the_current_main_gate(self):
        # Owner comments can race the normal push deploy. The workflow may wait
        # for production to converge to the immutable event SHA, but only inside
        # the existing exact-current-main/exact-production fail-closed contract.
        gate = self.workflow.index('- name: Require production to equal event SHA')
        query = self.workflow.index('- name: List completed Hanjuku runtimes')
        section = self.workflow[gate:query]
        self.assertIn('deadline=$((SECONDS + 120))', section)
        self.assertIn('while :; do', section)
        self.assertIn('sleep 5', section)
        self.assertIn('production is not exactly the event SHA', section)
        self.assertLess(section.index('deadline='), section.index('while :; do'))
        self.assertLess(section.index('while :; do'), section.index('sleep 5'))
        self.assertNotIn('check_operator_parity.py', self.workflow)
        self.assertNotIn('steps.parity.outputs.deployed_sha', self.workflow)

    def test_exact_production_wait_retries_until_the_event_sha_is_deployed(self):
        # Execute the workflow's actual shell block with fake git/ssh/sleep.
        # The first production status is the previous SHA and the second is the
        # immutable event SHA; the gate must retry once instead of failing the
        # normal push-deploy race, while keeping the exact-equality contract.
        block = next(
            textwrap.dedent(candidate)
            for candidate in re.findall(r"        run: \|\n((?:          [^\n]*\n|\n)+)", self.workflow)
            if 'deadline=$((SECONDS + 120))' in candidate
        )
        old_sha = 'b' * 40
        event_sha = 'a' * 40
        with real_tempdir() as directory:
            root = Path(directory)
            for name in ('bin', 'runner/hanjuku-query/ssh', 'work'):
                (root / name).mkdir(parents=True, exist_ok=True)
            (root / 'runner/hanjuku-query/ssh/key').write_text('key', encoding='utf-8')
            (root / 'runner/hanjuku-query/ssh/known_hosts').write_text('hosts', encoding='utf-8')
            (root / 'bin/git').write_text(
                '#!/bin/bash\nprintf "%s\\trefs/heads/main\\n" "$REMOTE_SHA"\n',
                encoding='utf-8')
            (root / 'bin/ssh').write_text(
                '#!/bin/bash\n'
                'n=$(cat "$COUNT_FILE" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$COUNT_FILE"\n'
                'if [ "$n" -lt 2 ]; then\n'
                f'  printf \'%s\\n\' \'{{"status":"configured","sha":"{old_sha}"}}\'\n'
                'else\n'
                f'  printf \'%s\\n\' \'{{"status":"configured","sha":"{event_sha}"}}\'\n'
                'fi\n',
                encoding='utf-8')
            (root / 'bin/sleep').write_text('#!/bin/bash\nexit 0\n', encoding='utf-8')
            for name in ('git', 'ssh', 'sleep'):
                (root / 'bin' / name).chmod(0o700)
            env = dict(os.environ,
                       PATH=str(root / 'bin') + os.pathsep + os.environ['PATH'],
                       RUNNER_TEMP=str(root / 'runner'), SHA=event_sha,
                       REMOTE_SHA=event_sha, VM_SSH_USER='u', VM_SSH_HOST='h',
                       HANJUKU_SSH_PORT='22', COUNT_FILE=str(root / 'count'))
            result = subprocess.run(['bash', '-c', block], cwd=root / 'work', env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / 'count').read_text(encoding='utf-8'), '2\n')

    def test_actions_are_commit_pinned(self):
        pins = re.findall(r"uses: [^@\n]+@([^\n]+)", self.workflow)
        self.assertTrue(pins)
        for pin in pins:
            self.assertRegex(pin, r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()


class HanjukuEvidenceConcurrencyGroupTests(unittest.TestCase):
    EXPORT_WORKFLOW = ROOT / ".github" / "workflows" / "hanjuku-evidence-export.yml"
    MONITOR_WORKFLOW = ROOT / ".github" / "workflows" / "vm-storage-monitor.yml"

    def test_query_and_export_own_concurrency_groups(self):
        query = WORKFLOW.read_text(encoding="utf-8")
        export = self.EXPORT_WORKFLOW.read_text(encoding="utf-8")
        monitor = self.MONITOR_WORKFLOW.read_text(encoding="utf-8")

        self.assertIn("group: hanjuku-evidence-query-${{ github.repository }}", query)
        self.assertNotIn("group: vm-storage-monitor-v2-${{ github.repository }}", query)
        self.assertIn("group: hanjuku-evidence-export-${{ github.repository }}", export)
        self.assertNotIn("group: vm-storage-monitor-v2-${{ github.repository }}", export)
        self.assertIn("group: vm-storage-monitor-v2-${{ github.repository }}", monitor)
        self.assertIn("cancel-in-progress: false", query)
        self.assertIn("cancel-in-progress: false", export)
        self.assertIn("cancel-in-progress: false", monitor)
