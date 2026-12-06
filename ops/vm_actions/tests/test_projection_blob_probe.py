from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "ops/vm_actions/probe_projection_blob_state.sh"
WORKFLOW = ROOT / ".github/workflows/vm-operations.yml"
AUTH = ROOT / "ops/vm_actions/authorize.py"
DOCS_SHA = "30eb7a35c86532d289473758f02fc33898e3f607087a882226d88eaa1b175765"
FAKE_SHA = "3c6264387cbd5e1befac44fd27557989b76a1745353bdb356cf66daaedcc4881"


def probe_source(docs_data: bytes, fake_data: bytes) -> str:
    source = SCRIPT.read_text(encoding="utf-8").split("python3 - <<'PY'\n", 1)[1].rsplit("\nPY\n", 1)[0]
    return source.replace(DOCS_SHA, hashlib.sha256(docs_data).hexdigest()).replace(
        FAKE_SHA, hashlib.sha256(fake_data).hexdigest()
    )


class ProjectionBlobProbeScriptTests(unittest.TestCase):
    def run_probe(self, root: Path, source: str) -> int:
        env = dict(os.environ, PROJECTION_PROBE_ROOT=str(root))
        return subprocess.run(
            [sys.executable, "-"],
            input=source,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            check=False,
        ).returncode

    def test_exit_code_is_docs_class_plus_fake_class_times_six(self):
        docs_data = b"docs fixture\n"
        fake_data = b"fake fixture\n"
        source = probe_source(docs_data, fake_data)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "tests").mkdir()
            docs = root / "docs/corner-statistics.md"
            fake = root / "tests/fake_obs_websocket.cjs"

            docs.write_bytes(docs_data)
            docs.chmod(0o644)
            fake.write_bytes(fake_data)
            fake.chmod(0o644)
            self.assertEqual(self.run_probe(root, source), 0)

            docs.chmod(0o755)
            self.assertEqual(self.run_probe(root, source), 1)

            docs.write_bytes(b"different docs\n")
            docs.chmod(0o644)
            self.assertEqual(self.run_probe(root, source), 2)

            docs.chmod(0o755)
            self.assertEqual(self.run_probe(root, source), 3)

            docs.unlink()
            self.assertEqual(self.run_probe(root, source), 4)

            docs.mkdir()
            self.assertEqual(self.run_probe(root, source), 5)
            docs.rmdir()

            docs.write_bytes(docs_data)
            docs.chmod(0o644)
            fake.write_bytes(b"different fake\n")
            fake.chmod(0o755)
            self.assertEqual(self.run_probe(root, source), 3 * 6)

            fake.unlink()
            self.assertEqual(self.run_probe(root, source), 4 * 6)

    def test_shell_runner_is_fixed_read_only_and_syntax_valid(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('PROJECTION_PROBE_ROOT="${PROJECTION_PROBE_ROOT:-/home/ubuntu/soren}"', source)
        self.assertIn("docs/corner-statistics.md", source)
        self.assertIn("tests/fake_obs_websocket.cjs", source)
        self.assertIn("hashlib.sha256", source)
        self.assertIn("sys.exit(docs + fake * 6)", source)
        for forbidden in ("write_bytes", "write_text", "chmod(", "os.replace", "unlink(", "rmdir(", "rm ", "curl ", "wget ", "sudo "):
            self.assertNotIn(forbidden, source)
        result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


class ProjectionBlobProbeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = WORKFLOW.read_text(encoding="utf-8")

    def workflow_block(self) -> str:
        marker = "      - name: Probe reviewed projection blob states"
        return self.workflow.split(marker, 1)[1].split("      - name: Execute owner command on VM", 1)[0]

    def test_operation_is_owner_workflow_choice_and_authorized(self):
        self.assertIn("diagnostics, probe_projection_blob_state, cpu_profile", self.workflow)
        auth = AUTH.read_text(encoding="utf-8")
        self.assertIn("'probe_projection_blob_state'", auth)
        self.assertIn("probe_projection_blob_state requires production/main", auth)

    def test_authorize_requires_production_main_and_confirmation(self):
        env = {
            "GITHUB_REPOSITORY": "azumag/docich",
            "GITHUB_REPOSITORY_ID": "1327276249",
            "GITHUB_REPOSITORY_OWNER": "azumag",
            "GITHUB_REPOSITORY_OWNER_ID": "9018513",
            "GITHUB_REPOSITORY_PRIVATE": "false",
            "GITHUB_ACTOR": "azumag",
            "GITHUB_ACTOR_ID": "9018513",
            "GITHUB_TRIGGERING_ACTOR": "azumag",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_WORKFLOW_REF": "azumag/docich/.github/workflows/vm-operations.yml@refs/heads/main",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_SHA": "a" * 40,
            "INPUT_OPERATION": "probe_projection_blob_state",
            "INPUT_TARGET": "production",
            "INPUT_REF": "main",
            "INPUT_CONFIRM": "production",
        }
        ok = subprocess.run([sys.executable, str(AUTH)], env=env, text=True, capture_output=True, check=False)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(json.loads(ok.stdout)["operation"], "probe_projection_blob_state")
        for key, value in (
            ("INPUT_TARGET", "preview"),
            ("INPUT_REF", "feature/test"),
            ("INPUT_CONFIRM", ""),
        ):
            denied_env = dict(env, **{key: value})
            denied = subprocess.run([sys.executable, str(AUTH)], env=denied_env, text=True, capture_output=True, check=False)
            self.assertNotEqual(denied.returncode, 0, (key, denied.stdout, denied.stderr))

    def test_workflow_uses_only_fixed_reviewed_script_and_decodes_bounded_classes(self):
        block = self.workflow_block()
        self.assertIn("steps.auth.outputs.operation == 'probe_projection_blob_state'", block)
        self.assertIn("bash -n control/ops/vm_actions/probe_projection_blob_state.sh", block)
        self.assertIn("cat control/ops/vm_actions/probe_projection_blob_state.sh", block)
        self.assertIn('"exec docich production $SHA"', block)
        self.assertNotIn("VM_COMMAND", block)
        self.assertNotIn("inputs.command", block)
        self.assertIn('data.get("status") != "executed"', block)
        self.assertIn('[[ "$probe_rc" == "$ssh_rc" ]]', block)
        self.assertIn("docs_class=$(( probe_rc % 6 ))", block)
        self.assertIn("fake_class=$(( probe_rc / 6 ))", block)
        for token in (
            "matches_reviewed_blob_mode_100644",
            "matches_reviewed_blob_mode_100755",
            "different_bytes_mode_100644",
            "different_bytes_mode_100755",
            "absent",
            "unsupported_or_unreadable",
        ):
            self.assertIn(token, block)

    def test_workflow_run_script_is_bash_syntax_valid(self):
        marker = "      - name: Probe reviewed projection blob states"
        block = self.workflow.split(marker, 1)[1].split("      - name: Execute owner command on VM", 1)[0]
        script = textwrap.dedent(block.split("        run: |\n", 1)[1])
        result = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
