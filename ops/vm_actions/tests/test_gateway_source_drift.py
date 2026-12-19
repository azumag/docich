from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import gateway


def source(installed_version=1, required_version=1, extra=b""):
    return (f"GATEWAY_CONTRACT_VERSION = {installed_version}\n"
            f"MIN_GATEWAY_CONTRACT_VERSION = {required_version}\n").encode() + extra


class GatewayContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sha = "a" * 40
        self.cfg = {
            "state": str(self.root / "state"),
            "repos": {"docich": {"production": str(self.root / "production"), "mode": "git"}},
        }

    def contract(self, installed_version=1, required_version=1, differs=True):
        installed = source(installed_version, 1, b"installed")
        checkout = source(1, required_version, b"checkout") if differs else installed
        return gateway.source_contract_metadata(installed, checkout)

    def run_main(self, operation, contract):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(sys, "argv", ["gateway.py", "/etc/azumag-vm-ops.json"]), \
                patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": f"{operation} docich production {self.sha}"}), \
                patch.object(gateway, "load_config", return_value=self.cfg), \
                patch.object(gateway, "parse_command", return_value=(operation, "docich", "production", self.sha)), \
                patch.object(gateway, "installed_contract_status", return_value=contract), \
                patch.object(gateway, "status_result", return_value={"status": "configured", "sha": self.sha}) as status, \
                patch.object(gateway, "deploy_prod", return_value={"status": "ok", "exit_code": 0}) as deploy, \
                patch.object(gateway, "upload", return_value={"status": "uploaded", "sha": self.sha}), \
                patch.object(gateway, "_clear_deploy_reject"), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                rc = gateway.main()
            except SystemExit as exc:
                rc = exc
        return rc, stdout.getvalue(), stderr.getvalue(), status, deploy

    def test_equal_contract_allows_sha_difference_for_read_and_write_actions(self):
        contract = self.contract(installed_version=1, required_version=1, differs=True)
        self.assertTrue(contract["gateway_contract_compatible"])
        self.assertTrue(contract["gateway_sha_differs"])
        rc, stdout, stderr, status, deploy = self.run_main("status", contract)
        self.assertIsNone(rc)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertTrue(payload["gateway_sha_differs"])
        self.assertEqual(payload["gateway_contract_version"], 1)
        self.assertEqual(payload["required_gateway_contract_version"], 1)
        self.assertNotIn("drift_recovery", payload)
        status.assert_called_once()
        rc, _stdout, stderr, _status, deploy = self.run_main("deploy", contract)
        self.assertIsNone(rc)
        self.assertEqual(stderr, "")
        deploy.assert_called_once()

    def test_newer_installed_contract_is_backward_compatible(self):
        contract = self.contract(installed_version=2, required_version=1, differs=True)
        self.assertTrue(contract["gateway_contract_compatible"])
        rc, _stdout, stderr, status, _deploy = self.run_main("status", contract)
        self.assertIsNone(rc)
        self.assertEqual(stderr, "")
        status.assert_called_once()

    def test_older_installed_contract_fails_closed_with_versions_and_recovery(self):
        contract = self.contract(installed_version=1, required_version=2, differs=True)
        self.assertFalse(contract["gateway_contract_compatible"])
        for operation in ("status", "deploy", "new_unclassified_operation"):
            rc, stdout, stderr, status, deploy = self.run_main(operation, contract)
            self.assertIsInstance(rc, SystemExit)
            self.assertEqual(rc.code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("gateway_contract_incompatible", stderr)
            self.assertIn("installed_version=1", stderr)
            self.assertIn("required_version=2", stderr)
            self.assertIn("install_vm_gateway.sh", stderr)
            status.assert_not_called()
            deploy.assert_not_called()

    def test_bootstrap_primitives_defer_only_missing_checkout_objects(self):
        missing = ValueError("checkout_source_unavailable")
        with patch.object(gateway, "installed_contract_status", side_effect=missing):
            for operation in ("status", "upload", "deploy", "rebaseline"):
                self.assertIsNone(
                    gateway.contract_status_for_operation(self.cfg, "docich", self.sha, operation))
            with self.assertRaisesRegex(ValueError, "checkout_source_unavailable"):
                gateway.contract_status_for_operation(self.cfg, "docich", self.sha, "diagnostics")
        with patch.object(gateway, "installed_contract_status",
                          side_effect=ValueError("gateway_contract_version_invalid")):
            with self.assertRaisesRegex(ValueError, "gateway_contract_version_invalid"):
                gateway.contract_status_for_operation(self.cfg, "docich", self.sha, "upload")

    def test_deploy_rechecks_staged_contract_before_live_mutation(self):
        source = (HERE / "gateway.py").read_text(encoding="utf-8")
        deploy_hook = source.index("bundle_mode=_stage_bundle_objects(cfg,root,bundle,sha,head)")
        mutation = source.index("write_json(state_path,{**state,'deployment_intent':intent})", deploy_hook)
        self.assertLess(deploy_hook, source.index("require_gateway_contract(cfg,repo,sha)", deploy_hook))
        self.assertLess(source.index("require_gateway_contract(cfg,repo,sha)", deploy_hook), mutation)

    def test_invalid_or_missing_contract_versions_fail_closed(self):
        invalid_cases = [
            (b"MIN_GATEWAY_CONTRACT_VERSION = 1\n", b"GATEWAY_CONTRACT_VERSION"),
            (b"GATEWAY_CONTRACT_VERSION = 0\nMIN_GATEWAY_CONTRACT_VERSION = 1\n", b"GATEWAY_CONTRACT_VERSION"),
            (b"GATEWAY_CONTRACT_VERSION = 1\nGATEWAY_CONTRACT_VERSION = 1\nMIN_GATEWAY_CONTRACT_VERSION = 1\n", b"GATEWAY_CONTRACT_VERSION"),
            (b"GATEWAY_CONTRACT_VERSION = 1\n", b"MIN_GATEWAY_CONTRACT_VERSION"),
        ]
        for raw, key in invalid_cases:
            with self.subTest(raw=raw, key=key), self.assertRaisesRegex(ValueError, "gateway_contract_version_invalid"):
                gateway._source_version(raw, key)

        with patch.object(gateway, "installed_contract_status",
                          side_effect=ValueError("gateway_contract_version_invalid")):
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch.object(sys, "argv", ["gateway.py", "/etc/azumag-vm-ops.json"]), \
                    patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": f"status docich production {self.sha}"}), \
                    patch.object(gateway, "load_config", return_value=self.cfg), \
                    patch.object(gateway, "parse_command", return_value=("status", "docich", "production", self.sha)), \
                    redirect_stdout(stdout), redirect_stderr(stderr):
                with self.assertRaises(SystemExit):
                    gateway.main()
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("gateway_contract_version_invalid", stderr.getvalue())

    def test_matching_bytes_have_no_public_sha_notice(self):
        contract = self.contract(installed_version=1, required_version=1, differs=False)
        self.assertFalse(contract["gateway_sha_differs"])
        self.assertIsNone(gateway.public_contract_metadata(contract))

    def test_public_notice_contains_hashes_without_reinstall_demand(self):
        contract = self.contract(installed_version=1, required_version=1, differs=True)
        notice = gateway.public_contract_metadata(contract)
        self.assertTrue(notice["gateway_sha_differs"])
        self.assertRegex(notice["installed_sha"], r"^[0-9a-f]{64}$")
        self.assertRegex(notice["checkout_sha"], r"^[0-9a-f]{64}$")
        self.assertNotIn("drift_recovery", notice)

    def test_trusted_source_read_accepts_only_bounded_regular_unwritable_files(self):
        install = self.root / "install"
        install.mkdir()
        source_path = install / "gateway.py"
        source_path.write_bytes(b"trusted")
        self.assertEqual(
            gateway._trusted_source_read(source_path, trusted_uid=os.getuid()), b"trusted")
        source_path.chmod(0o666)
        with self.assertRaisesRegex(ValueError, "untrusted_installation"):
            gateway._trusted_source_read(source_path, trusted_uid=os.getuid())
        source_path.chmod(0o644)
        source_path.unlink()
        target = self.root / "target.py"
        target.write_bytes(b"target")
        source_path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "untrusted_installation"):
            gateway._trusted_source_read(source_path, trusted_uid=os.getuid())

    def test_action_classification_defaults_unknown_actions_to_write(self):
        for action in ("status", "diagnostics", "github_auth_diagnostics",
                       "hanjuku_evidence", "hanjuku_evidence_query"):
            self.assertTrue(gateway.drift_action_is_read_only(action))
        for action in ("deploy", "exec", "reconcile", "new_unclassified_operation"):
            self.assertFalse(gateway.drift_action_is_read_only(action))


if __name__ == "__main__":
    unittest.main()
