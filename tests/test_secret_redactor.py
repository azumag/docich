#!/usr/bin/env python3
import importlib.util
import os
import pathlib
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = pathlib.Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "secret_redactor.py"
SPEC = importlib.util.spec_from_file_location("secret_redactor", HELPER)
secret_redactor = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(secret_redactor)


class SecretRedactorTest(unittest.TestCase):
    def test_redacts_credential_named_values(self):
        with patch.dict(
            os.environ,
            {"TEST_TOKEN": "synthetic-token-value", "PUBLIC_NAME": "synthetic-public-value"},
            clear=True,
        ):
            result = secret_redactor.redact(
                "token synthetic-token-value public synthetic-public-value"
            )
        self.assertEqual(
            result,
            "token [REDACTED:TEST_TOKEN] public synthetic-public-value",
        )

    def test_explicit_empty_secret_does_not_destroy_text(self):
        result = secret_redactor.redact("abc", secrets={"EMPTY_TOKEN": ""})
        self.assertEqual(result, "abc")

    def test_longer_secret_wins_when_values_overlap(self):
        result = secret_redactor.redact(
            "value=abcdefghi",
            secrets={"SHORT_TOKEN": "abcde", "LONG_TOKEN": "abcdefghi"},
        )
        self.assertEqual(result, "value=[REDACTED:LONG_TOKEN]")

    def test_short_values_are_not_candidates(self):
        with patch.dict(os.environ, {"TEST_SECRET": "short"}, clear=True):
            self.assertEqual(secret_redactor._candidate_secrets(), {})

    def test_extra_names_are_included(self):
        with patch.dict(
            os.environ,
            {
                "UNSCORED": "synthetic-extra-value",
                "SECRET_REDACTOR_EXTRA_NAMES": "UNSCORED",
            },
            clear=True,
        ):
            self.assertEqual(
                secret_redactor._candidate_secrets(),
                {"UNSCORED": "synthetic-extra-value"},
            )

    def test_cli_redacts_stdin_without_exposing_value_in_stderr(self):
        with patch.dict(os.environ, {"TEST_API_KEY": "synthetic-cli-secret"}, clear=True):
            result = subprocess.run(
                [sys.executable, str(HELPER)],
                input="before synthetic-cli-secret after",
                text=True,
                capture_output=True,
                timeout=10,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "before [REDACTED:TEST_API_KEY] after")
        self.assertNotIn("synthetic-cli-secret", result.stderr)


if __name__ == "__main__":
    unittest.main()
