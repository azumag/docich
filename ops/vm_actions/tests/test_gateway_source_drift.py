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
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import gateway


class GatewaySourceDriftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sha = "a" * 40
        self.cfg = {
            "state": str(self.root / "state"),
            "repos": {"docich": {"production": str(self.root / "production"), "mode": "git"}},
        }
        self.drift = {
            "gateway_drift": True,
            "installed_sha": hashlib.sha256(b"installed").hexdigest(),
            "checkout_sha": hashlib.sha256(b"checkout").hexdigest(),
            "drift_recovery": gateway.DRIFT_RECOVERY,
        }

    def run_main(self, operation):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(sys, "argv", ["gateway.py", "/etc/azumag-vm-ops.json"]), \
                patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": f"{operation} docich production {self.sha}"}), \
                patch.object(gateway, "load_config", return_value=self.cfg), \
                patch.object(gateway, "parse_command", return_value=(operation, "docich", "production", self.sha)), \
                patch.object(gateway, "installed_source_drift", return_value=self.drift), \
                patch.object(gateway, "status_result", return_value={"status": "configured", "sha": self.sha}) as status, \
                patch.object(gateway, "deploy_prod") as deploy, \
                redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                rc = gateway.main()
            except SystemExit as exc:
                rc = exc
        return rc, stdout.getvalue(), stderr.getvalue(), status, deploy

    def test_drift_rejects_write_action_with_hashes_and_admin_recovery(self):
        rc, stdout, stderr, status, deploy = self.run_main("deploy")
        self.assertIsInstance(rc, SystemExit)
        self.assertEqual(rc.code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("installed_source_mismatch", stderr)
        self.assertIn(f"installed_sha={self.drift['installed_sha']}", stderr)
        self.assertIn(f"checkout_sha={self.drift['checkout_sha']}", stderr)
        self.assertIn("install_vm_gateway.sh", stderr)
        status.assert_not_called()
        deploy.assert_not_called()

    def test_drift_rejects_unclassified_action_fail_closed(self):
        rc, stdout, stderr, status, deploy = self.run_main("new_unclassified_operation")
        self.assertIsInstance(rc, SystemExit)
        self.assertEqual(rc.code, 1)
        self.assertIn("installed_source_mismatch", stderr)
        status.assert_not_called()
        deploy.assert_not_called()

    def test_drift_allows_read_only_status_and_adds_warning_metadata(self):
        rc, stdout, stderr, status, deploy = self.run_main("status")
        self.assertIsNone(rc)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertTrue(payload["gateway_drift"])
        self.assertEqual(payload["installed_sha"], self.drift["installed_sha"])
        self.assertEqual(payload["checkout_sha"], self.drift["checkout_sha"])
        self.assertIn("install_vm_gateway.sh", payload["drift_recovery"])
        status.assert_called_once()
        deploy.assert_not_called()

    def test_source_metadata_is_absent_when_bytes_match(self):
        self.assertIsNone(gateway.source_drift_metadata(b"same", b"same"))

    def test_installed_source_comparison_returns_metadata_only_for_mismatch(self):
        with patch.object(gateway, "_trusted_source_read", return_value=b"installed"), \
                patch.object(gateway, "_checkout_source", return_value=b"checkout"):
            drift = gateway.installed_source_drift(self.cfg, "docich", self.sha)
        self.assertTrue(drift["gateway_drift"])
        self.assertEqual(drift["installed_sha"], hashlib.sha256(b"installed").hexdigest())
        self.assertEqual(drift["checkout_sha"], hashlib.sha256(b"checkout").hexdigest())
        with patch.object(gateway, "_trusted_source_read", return_value=b"same"), \
                patch.object(gateway, "_checkout_source", return_value=b"same"):
            self.assertIsNone(gateway.installed_source_drift(self.cfg, "docich", self.sha))

    def test_trusted_source_read_accepts_only_bounded_regular_unwritable_files(self):
        install = self.root / "install"
        install.mkdir()
        source = install / "gateway.py"
        source.write_bytes(b"trusted")
        self.assertEqual(
            gateway._trusted_source_read(source, trusted_uid=os.getuid()), b"trusted")
        source.chmod(0o666)
        with self.assertRaisesRegex(ValueError, "untrusted_installation"):
            gateway._trusted_source_read(source, trusted_uid=os.getuid())
        source.chmod(0o644)
        source.unlink()
        target = self.root / "target.py"
        target.write_bytes(b"target")
        source.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "untrusted_installation"):
            gateway._trusted_source_read(source, trusted_uid=os.getuid())

    def test_action_classification_defaults_unknown_actions_to_write(self):
        for action in ("status", "diagnostics", "github_auth_diagnostics",
                       "hanjuku_evidence", "hanjuku_evidence_query"):
            self.assertTrue(gateway.drift_action_is_read_only(action))
        for action in ("deploy", "exec", "reconcile", "new_unclassified_operation"):
            self.assertFalse(gateway.drift_action_is_read_only(action))


if __name__ == "__main__":
    unittest.main()
