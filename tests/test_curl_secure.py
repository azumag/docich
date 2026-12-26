#!/usr/bin/env python3
"""Contract tests for the canonical credential-safe curl helper."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "curl_secure.sh"


class CurlSecureTests(unittest.TestCase):
    def run_bash(self, script: str, *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        return subprocess.run(
            ["bash", "-c", f'. "{HELPER}"\n{script}'],
            text=True,
            capture_output=True,
            timeout=10,
            env=merged_env,
            check=False,
        )

    def test_config_lines_escape_quotes_and_backslashes(self) -> None:
        result = self.run_bash('_curl_cfg_line header \'X: a"b\\\\c\'')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'header = "X: a\\"b\\\\\\\\c"\n')

    def test_config_build_preserves_multiple_directive_lines(self) -> None:
        result = self.run_bash(
            '_curl_cfg_build header "Authorization: Bearer token" header "Client-Id: client" user "u:p"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            'header = "Authorization: Bearer token"\n'
            'header = "Client-Id: client"\n'
            'user = "u:p"\n',
        )

    def test_secure_exec_strips_secret_environment_and_keeps_allowlisted_runtime_values(self) -> None:
        script = (
            '_curl_secure_exec python3 -c '
            "'import json,os; print(json.dumps({k:os.environ.get(k) for k in [\"SECRET_TOKEN\",\"PATH\",\"HOME\",\"CURL_CA_BUNDLE\",\"https_proxy\"]}))'"
        )
        result = self.run_bash(
            script,
            env={
                "SECRET_TOKEN": "synthetic-secret",
                "HOME": "/tmp/synthetic-home",
                "CURL_CA_BUNDLE": "/tmp/synthetic-ca.pem",
                "https_proxy": "http://127.0.0.1:9",
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(result.stdout)
        self.assertIsNone(observed["SECRET_TOKEN"])
        self.assertEqual(observed["HOME"], "/tmp/synthetic-home")
        self.assertEqual(observed["CURL_CA_BUNDLE"], "/tmp/synthetic-ca.pem")
        self.assertEqual(observed["https_proxy"], "http://127.0.0.1:9")
        self.assertTrue(observed["PATH"])

    def test_secure_run_invokes_curl_without_secret_in_child_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            fake_curl = bin_dir / "curl"
            fake_curl.write_text(
                "#!/bin/sh\n"
                f"cat > {tmp / 'stdin.txt'}\n"
                f"printf '%s\\n' \"$@\" > {tmp / 'args.txt'}\n"
                f"if [ -n \"${{SECRET_TOKEN+x}}\" ]; then echo present > {tmp / 'secret.txt'}; else echo absent > {tmp / 'secret.txt'}; fi\n",
                encoding="utf-8",
            )
            fake_curl.chmod(0o755)
            script = (
                'cfg=$(_curl_cfg_build header "Authorization: Bearer synthetic")\n'
                'printf \'%s\' "$cfg" | _curl_secure_run -sS -K - https://example.invalid'
            )
            result = self.run_bash(
                script,
                env={"PATH": str(bin_dir) + ":" + os.environ.get("PATH", ""), "SECRET_TOKEN": "synthetic-secret"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (tmp / "args.txt").read_text(encoding="utf-8").splitlines(),
                ["-sS", "-K", "-", "https://example.invalid"],
            )
            self.assertEqual((tmp / "secret.txt").read_text(encoding="utf-8").strip(), "absent")
            self.assertEqual(
                (tmp / "stdin.txt").read_text(encoding="utf-8"),
                'header = "Authorization: Bearer synthetic"',
            )

    def test_implementation_has_no_placeholder_or_delegation_shim(self) -> None:
        text = HELPER.read_text(encoding="utf-8")
        self.assertIn("_curl_cfg_build()", text)
        self.assertIn("_curl_secure_exec()", text)
        self.assertNotIn("docich delegation target unavailable", text)


if __name__ == "__main__":
    unittest.main()
