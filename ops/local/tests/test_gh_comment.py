#!/usr/bin/env python3
"""Unit tests for ops/local/gh_comment.py (issue #3337 repo-controlled fallback)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops" / "local"))

import gh_comment  # noqa: E402


def _make_fake_gh(directory: Path, *, exit_code: int = 0, stderr_msg: str = "") -> tuple[Path, Path]:
    """Create a fake `gh` executable that logs args + stdin to a JSON file."""
    log_path = directory / "gh_invocations.json"
    gh_path = directory / "fake_gh.py"
    script = f"""#!{sys.executable}
import json, sys
from pathlib import Path
body = sys.stdin.read()
Path({str(log_path)!r}).write_text(
    json.dumps({{"argv": sys.argv[1:], "stdin": body}}),
    encoding="utf-8",
)
if {stderr_msg!r}:
    sys.stderr.write({stderr_msg!r} + "\\n")
sys.exit({exit_code})
"""
    gh_path.write_text(script, encoding="utf-8")
    gh_path.chmod(gh_path.stat().st_mode | stat.S_IXUSR)
    return gh_path, log_path


def _make_graphql_failure_rest_success_gh(directory: Path) -> tuple[Path, Path]:
    """Create a fake gh whose comment mutations fail and whose REST api succeeds."""
    log_path = directory / "gh_invocations.jsonl"
    gh_path = directory / "fake_gh_sequence.py"
    script = f"""#!{sys.executable}
import json, sys
from pathlib import Path
body = sys.stdin.read()
log = Path({str(log_path)!r})
with log.open('a', encoding='utf-8') as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "stdin": body}}) + "\\n")
if sys.argv[1] == 'api':
    print('https://github.com/azumag/docich/issues/3337#issuecomment-rest')
    sys.exit(0)
sys.stderr.write('GraphQL: Something went wrong while executing your query\\n')
sys.exit(1)
"""
    gh_path.write_text(script, encoding="utf-8")
    gh_path.chmod(gh_path.stat().st_mode | stat.S_IXUSR)
    return gh_path, log_path


def _write_dummy_scanner(path: Path, *, exit_code: int = 0, stderr_msg: str = "secret_scan: clean") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"import sys\n_ = sys.stdin.read()\nsys.stderr.write({stderr_msg!r} + '\\n')\nsys.exit({exit_code})\n",
        encoding="utf-8",
    )


class TestResolveScanner(unittest.TestCase):
    def test_prefers_agent_guards_env_over_workspace_and_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            env_dir = base / "custom-guards"
            ws_dir = base / "agent-guards"
            repo = base / "docich"
            _write_dummy_scanner(env_dir / "secret_scan.py")
            _write_dummy_scanner(ws_dir / "secret_scan.py")
            _write_dummy_scanner(repo / "ops" / "vm_actions" / "secret_scan.py")

            resolved = gh_comment.resolve_scanner(
                repo_root=repo,
                cwd=repo,
                env={"AGENT_GUARDS": str(env_dir)},
            )
            self.assertEqual(resolved, (env_dir / "secret_scan.py", "agent-guards-env"))

    def test_prefers_workspace_agent_guards_over_repo_vendored(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws_dir = base / "agent-guards"
            repo = base / "docich"
            _write_dummy_scanner(ws_dir / "secret_scan.py")
            _write_dummy_scanner(repo / "ops" / "vm_actions" / "secret_scan.py")

            resolved = gh_comment.resolve_scanner(repo_root=repo, cwd=repo, env={})
            self.assertEqual(resolved, (ws_dir.resolve() / "secret_scan.py", "agent-guards-workspace"))

    def test_falls_back_to_repo_vendored_when_agent_guards_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "docich"
            vendored = repo / "ops" / "vm_actions" / "secret_scan.py"
            _write_dummy_scanner(vendored)

            resolved = gh_comment.resolve_scanner(repo_root=repo, cwd=repo, env={})
            self.assertEqual(resolved, (vendored, "repo-vendored"))

    def test_returns_none_when_no_scanner_exists(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "docich"
            repo.mkdir()
            resolved = gh_comment.resolve_scanner(repo_root=repo, cwd=repo, env={})
            self.assertIsNone(resolved)


class TestGhCommentFailClosed(unittest.TestCase):
    def test_blocks_posting_when_secret_detected_and_never_leaks_value(self) -> None:
        synthetic_token = "ghp_" + ("A1b2C3d4E5f6" * 3)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gh_bin, log_path = _make_fake_gh(tmp)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    ["issue", "3337", "--body", f"leaked: {synthetic_token}"],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_DETECTED)
            self.assertFalse(log_path.exists(), "gh must not be invoked when secret is detected")
            self.assertNotIn(synthetic_token, out.getvalue())
            self.assertNotIn(synthetic_token, err.getvalue())
            self.assertIn("github-token", err.getvalue())

    def test_fail_closed_exit_3_when_scanner_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            empty_repo = tmp / "empty_repo"
            empty_repo.mkdir()
            gh_bin, log_path = _make_fake_gh(tmp)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    ["issue", "3337", "--body", "clean comment"],
                    repo_root=empty_repo,
                    cwd=empty_repo,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_SCANNER_ERROR)
            self.assertFalse(log_path.exists())
            self.assertIn("fail-closed", err.getvalue())

    def test_fail_closed_exit_3_when_scanner_crashes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repo = tmp / "repo"
            _write_dummy_scanner(
                repo / "ops" / "vm_actions" / "secret_scan.py",
                exit_code=2,
                stderr_msg="secret_scan: simulated crash",
            )
            gh_bin, log_path = _make_fake_gh(tmp)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    ["pr", "9999", "--body", "clean comment"],
                    repo_root=repo,
                    cwd=repo,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_SCANNER_ERROR)
            self.assertFalse(log_path.exists())
            self.assertIn("unexpectedly", err.getvalue())

    def test_usage_error_exit_2_on_missing_body_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gh_bin, log_path = _make_fake_gh(tmp)
            err = io.StringIO()
            with redirect_stderr(err):
                rc = gh_comment.main(
                    ["issue", "3337", "--body-file", str(tmp / "nonexistent.md")],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_USAGE)
            self.assertFalse(log_path.exists())


class TestGhCommentPostingAndScanOnly(unittest.TestCase):
    def test_clean_issue_comment_invokes_gh_with_exact_scanned_body(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            body_file = tmp / "comment.md"
            body_text = "Verified clean status report for issue #3337.\n"
            body_file.write_text(body_text, encoding="utf-8")
            gh_bin, log_path = _make_fake_gh(tmp)

            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    [
                        "issue",
                        "3337",
                        "--repo",
                        "azumag/docich",
                        "--body-file",
                        str(body_file),
                    ],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_OK, err.getvalue())
            self.assertTrue(log_path.exists())
            recorded = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertEqual(
                recorded["argv"],
                ["issue", "comment", "3337", "--body-file", "-", "--repo", "azumag/docich"],
            )
            self.assertEqual(recorded["stdin"], body_text)

    def test_scan_only_json_outputs_evidence_without_invoking_gh(self) -> None:
        body_text = "Clean report without secrets.\n"
        expected_sha = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gh_bin, log_path = _make_fake_gh(tmp)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    [
                        "issue",
                        "3337",
                        "--body",
                        body_text,
                        "--scan-only",
                        "--json",
                        "--env-label",
                        "devin-vm",
                    ],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_OK, err.getvalue())
            self.assertFalse(log_path.exists())
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "clean")
            self.assertEqual(payload["body_sha256"], expected_sha)
            self.assertEqual(payload["target"], "issue#3337")
            self.assertEqual(payload["env"], "devin-vm")
            self.assertEqual(payload["scanner_source"], "repo-vendored")
            self.assertIn("[process-deviation] devin-vm", payload["deviation_template"])

    def test_gh_failure_prints_fallback_guidance_with_clean_sha(self) -> None:
        body_text = "Clean body hitting TLS failure in gh.\n"
        expected_sha = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gh_bin, _ = _make_fake_gh(
                tmp,
                exit_code=1,
                stderr_msg="Post https://api.github.com/graphql: tls: failed to verify certificate",
            )
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    ["issue", "3337", "--body", body_text],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, 1)
            self.assertIn(expected_sha, err.getvalue())
            self.assertIn("[process-deviation]", err.getvalue())

    def test_graphql_failure_retries_once_then_posts_exact_body_through_rest(self) -> None:
        body_text = "Clean evidence body with unicode 証跡.\n"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gh_bin, log_path = _make_graphql_failure_rest_success_gh(tmp)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    ["issue", "3337", "--repo", "azumag/docich", "--body", body_text],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, gh_comment.EXIT_OK, err.getvalue())
            invocations = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(invocations), 3)
            self.assertEqual(invocations[0]["argv"][:3], ["issue", "comment", "3337"])
            self.assertEqual(invocations[1]["argv"][:3], ["issue", "comment", "3337"])
            self.assertEqual(invocations[0]["stdin"], body_text)
            self.assertEqual(invocations[1]["stdin"], body_text)
            self.assertEqual(
                invocations[2]["argv"],
                [
                    "api",
                    "repos/azumag/docich/issues/3337/comments",
                    "-X",
                    "POST",
                    "--input",
                    "-",
                    "--jq",
                    ".html_url",
                ],
            )
            self.assertEqual(json.loads(invocations[2]["stdin"]), {"body": body_text})
            self.assertIn("https://github.com/azumag/docich/issues/3337#issuecomment-rest", out.getvalue())
            self.assertIn("REST issue-comment endpoint", err.getvalue())

    def test_edit_last_does_not_use_the_rest_post_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gh_bin, log_path = _make_graphql_failure_rest_success_gh(tmp)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = gh_comment.main(
                    [
                        "issue",
                        "3337",
                        "--repo",
                        "azumag/docich",
                        "--edit-last",
                        "--body",
                        "clean edit body",
                    ],
                    repo_root=ROOT,
                    cwd=tmp,
                    env={},
                    gh_bin=str(gh_bin),
                )
            self.assertEqual(rc, 1)
            invocations = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(invocations), 2)
            self.assertNotIn("api", [row["argv"][0] for row in invocations])

    def test_scan_subcommand_blocks_secrets(self) -> None:
        synthetic_aws = "AKIA" + "1234567890ABCDEF"
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = gh_comment.main(
                ["scan", "--body", f"key={synthetic_aws}"],
                repo_root=ROOT,
                cwd=ROOT,
                env={},
            )
        self.assertEqual(rc, gh_comment.EXIT_DETECTED)
        self.assertNotIn(synthetic_aws, out.getvalue())
        self.assertNotIn(synthetic_aws, err.getvalue())


if __name__ == "__main__":
    unittest.main()
