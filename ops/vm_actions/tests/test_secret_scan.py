"""Unit tests for ops/vm_actions/secret_scan.py."""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
_SPEC = importlib.util.spec_from_file_location(
    "docich_secret_scan", ROOT / "ops" / "vm_actions" / "secret_scan.py"
)
assert _SPEC and _SPEC.loader
secret_scan = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = secret_scan
_SPEC.loader.exec_module(secret_scan)


def test_clean_text_returns_zero() -> None:
    assert secret_scan.scan_text("Normal PR summary without credentials.\n") == []


def test_detects_synthetic_secrets_and_never_outputs_raw_values() -> None:
    samples = [
        ("github-token", "ghp_" + ("a1B2c3D4e5F6" * 3)),
        ("github-fine-grained-pat", "github_pat_" + ("1234567890abcdefABCDEF" * 2)),
        ("slack-token", "xoxb-" + "1234567890-1234567890-abcdefghijkl"),
        ("aws-access-key", "AKIA" + "9876543210ABCDEF"),
        ("google-api-key", "AIza" + ("0123456789abcdefABCDEF_-0123456789a")),
        ("stripe-live-key", "sk_live_" + "1234567890abcdef"),
        ("openai-or-anthropic-key", "sk-" + "1234567890abcdefghijklmno"),
        ("private-key-block", "-----BEGIN " + "RSA PRIVATE KEY-----"),
        ("jwt", "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6y"),
        ("bearer-header", "Authorization: Bearer " + "AbCdEfGhIjKlMnOpQrStUvWx"),
        ("url-credentials", "https://alice:" + "SuperRealP4ss99@prod.internal/api"),
        ("key-value-pair", "SLACK_BOT_TOKEN=" + "AbCdEfGhIjKlMnOpQrStUvWx1234"),
    ]
    for expected_rule, raw_secret in samples:
        findings = secret_scan.scan_text(f"value: {raw_secret}\n")
        assert any(f.rule == expected_rule for f in findings), f"missed {expected_rule}"
        for f in findings:
            assert raw_secret not in f.masked


def test_ignores_allowlisted_samples_placeholders_and_inline_allow() -> None:
    text = "\n".join(
        [
            "AWS doc example: AKIAIOSFODNN7EXAMPLE",
            "Placeholder token: ghp_<REDACTED>_placeholder",
            "Doc URL: https://user:pass@example.com/resource",
            f"Allowed synthetic line: {'ghp_' + 'Z' * 36}  # secret-scan:allow",
        ]
    )
    assert secret_scan.scan_text(text) == []


def test_strict_scan_ignores_inline_allow_marker() -> None:
    raw_secret = "ghp_" + "Z" * 36
    text = f"viewer supplied: {raw_secret}  # secret-scan:allow\n"
    assert secret_scan.scan_text(text) == []
    assert any(f.rule == "github-token" for f in secret_scan.scan_text(text, strict=True))


def test_cli_json_and_redact_and_missing_file() -> None:
    raw_secret = "ghp_" + ("X9y8Z7w6V5u4" * 3)
    with tempfile.TemporaryDirectory() as td:
        sample = Path(td) / "draft.md"
        sample.write_text(f"value: {raw_secret}\n", encoding="utf-8")

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = secret_scan.main(["--json", str(sample)])
        assert rc == 1
        data = json.loads(out.getvalue())
        assert data["clean"] is False
        assert data["findings"][0]["rule"] == "github-token"
        assert raw_secret not in out.getvalue()
        assert raw_secret not in err.getvalue()

        out_r, err_r = io.StringIO(), io.StringIO()
        with redirect_stdout(out_r), redirect_stderr(err_r):
            rc_r = secret_scan.main(["--redact", str(sample)])
        assert rc_r == 1
        assert "[REDACTED:github-token]" in out_r.getvalue()
        assert raw_secret not in out_r.getvalue()

        err_missing = io.StringIO()
        with redirect_stderr(err_missing):
            rc_missing = secret_scan.main([str(Path(td) / "missing.md")])
        assert rc_missing == 2
