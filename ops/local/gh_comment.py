#!/usr/bin/env python3
"""gh_comment.py — Repo-controlled pre-post secret-scan & GitHub comment wrapper.

Provides a fail-closed fallback when workspace-level ``agent-guards/gh-comment``
is not deployed (issue #3337, AGENTS.md §3.1).

Scanner resolution order:
1. ``$AGENT_GUARDS/secret_scan.py`` (when ``AGENT_GUARDS`` is set)
2. Workspace ``agent-guards/secret_scan.py`` (adjacent parent dirs / cwd)
3. Repo-vendored ``ops/vm_actions/secret_scan.py``

Exit codes (matching agent-guards/gh-comment):
  0 = scan clean (and gh post succeeded, or scan-only succeeded)
  1 = secret detected (posting blocked) or gh post failed
  2 = usage / IO error
  3 = scanner unavailable or scanner error (fail-closed)
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Mapping, Sequence

EXIT_OK = 0
EXIT_DETECTED = 1
EXIT_USAGE = 2
EXIT_SCANNER_ERROR = 3

REPO_ROOT = Path(__file__).resolve().parents[2]


def resolve_scanner(
    *,
    repo_root: Path | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, str] | None:
    """Locate secret_scan.py in priority order and return ``(path, source_kind)``."""
    env_map = os.environ if env is None else env
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    cur = Path.cwd() if cwd is None else Path(cwd)

    candidates: list[tuple[Path, str]] = []
    env_val = env_map.get("AGENT_GUARDS", "").strip()
    if env_val:
        env_path = Path(env_val)
        if env_path.name == "secret_scan.py":
            candidates.append((env_path, "agent-guards-env"))
        else:
            candidates.append((env_path / "secret_scan.py", "agent-guards-env"))

    workspace_dirs: list[Path] = []
    try:
        resolved_root = root.resolve()
        workspace_dirs.extend(
            [
                resolved_root.parent / "agent-guards",
                resolved_root.parent.parent / "agent-guards",
                resolved_root.parent.parent.parent / "agent-guards",
            ]
        )
    except OSError:
        pass
    workspace_dirs.extend(
        [
            cur.parent / "agent-guards",
            cur / "agent-guards",
        ]
    )
    for directory in workspace_dirs:
        candidates.append((directory / "secret_scan.py", "agent-guards-workspace"))

    candidates.append((root / "ops" / "vm_actions" / "secret_scan.py", "repo-vendored"))

    seen: set[Path] = set()
    for path, source_kind in candidates:
        if path in seen:
            continue
        seen.add(path)
        if path.is_file():
            return path, source_kind
    return None


def scan_body(
    body: str,
    scanner_path: Path,
    *,
    python_exe: str | None = None,
    timeout: float = 30.0,
) -> tuple[int, str]:
    """Run ``secret_scan.py`` against ``body`` over stdin (fail-closed)."""
    exe = sys.executable if python_exe is None else python_exe
    try:
        proc = subprocess.run(
            [exe, str(scanner_path), "-"],
            input=body,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return EXIT_SCANNER_ERROR, f"gh_comment: scanner execution failed: {exc}\n"

    if proc.returncode == 0:
        return EXIT_OK, proc.stderr
    if proc.returncode == 1:
        return EXIT_DETECTED, proc.stderr or proc.stdout
    detail = (proc.stderr or proc.stdout).strip()
    msg = f"gh_comment: scanner exited unexpectedly ({proc.returncode})"
    if detail:
        msg += f": {detail}"
    return EXIT_SCANNER_ERROR, msg + "\n"


def _read_body(body: str | None, body_file: str | None) -> tuple[str | None, str | None]:
    if body is not None and body_file is not None:
        return None, "gh_comment: specify either --body or --body-file, not both"
    if body is None and body_file is None:
        return None, "gh_comment: --body or --body-file is required"
    if body is not None:
        text = body
    elif body_file == "-":
        text = sys.stdin.read()
    else:
        try:
            text = Path(body_file).read_text(encoding="utf-8")
        except OSError as exc:
            return None, f"gh_comment: cannot read body file: {exc}"
    if not text.strip():
        return None, "gh_comment: body is empty"
    return text, None


def _evidence_payload(
    *,
    body: str,
    scanner_path: Path,
    scanner_source: str,
    env_label: str,
    target: str | None,
) -> dict[str, object]:
    body_sha256 = hashlib.sha256(body.encode("utf-8")).hexdigest()
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    deviation_reason = (
        "agent-guards 未配置 (repo fallback)"
        if scanner_source == "repo-vendored"
        else "gh 代替経路"
    )
    return {
        "status": "clean",
        "timestamp_utc": timestamp,
        "env": env_label,
        "target": target,
        "scanner": str(scanner_path),
        "scanner_source": scanner_source,
        "body_sha256": body_sha256,
        "deviation_template": (
            f"[process-deviation] {env_label} / secret_scan: clean ({scanner_source}) "
            f"/ <posting-route> / {deviation_reason}"
        ),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gh_comment.py",
        description="投稿前秘密情報スキャン付き GitHub コメントラッパー（fail-closed）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for kind in ("issue", "pr"):
        sp = sub.add_parser(kind, help=f"GitHub {kind} にコメントを投稿する")
        sp.add_argument("number", help=f"{kind} 番号または URL")
        sp.add_argument("--body", default=None, help="投稿本文（文字列）")
        sp.add_argument("--body-file", default=None, help="投稿本文ファイル（- で stdin）")
        sp.add_argument("-R", "--repo", default=None, help="対象リポジトリ（OWNER/REPO）")
        sp.add_argument("--edit-last", action="store_true", help="直前コメントを編集する")
        sp.add_argument(
            "--scan-only",
            action="store_true",
            help="投稿せずスキャンと clean 証跡のみ出力する（gh 障害時のフォールバック用）",
        )
        sp.add_argument("--json", action="store_true", help="--scan-only 時に JSON で証跡を出力")
        sp.add_argument("--env-label", default="local", help="証跡・逸脱記録用の環境ラベル")

    scan_sp = sub.add_parser("scan", help="本文を走査し clean 証跡のみ出力する（投稿しない）")
    scan_sp.add_argument("--body", default=None, help="走査本文（文字列）")
    scan_sp.add_argument("--body-file", default=None, help="走査本文ファイル（- で stdin）")
    scan_sp.add_argument("--json", action="store_true", help="JSON で証跡を出力")
    scan_sp.add_argument("--env-label", default="local", help="証跡・逸脱記録用の環境ラベル")

    return parser


_REPO_REF = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


def _graphql_failure(proc: subprocess.CompletedProcess) -> bool:
    """Whether gh failed in its GraphQL transport/query layer."""
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
    return "graphql" in text or "something went wrong while executing your query" in text


def _invoke_gh(cmd: list[str], *, input_text: str, env: Mapping[str, str] | None):
    try:
        return subprocess.run(
            cmd,
            input=input_text,
            text=True,
            capture_output=True,
            env=dict(env) if env is not None else None,
        )
    except OSError:
        return None


def _rest_comment_proc(
    *,
    gh_bin: str,
    repo: str | None,
    number: str,
    body: str,
    env: Mapping[str, str] | None,
):
    """Post the exact scanned body through the REST issue-comment endpoint.

    Pull-request conversation comments are issue comments in the REST API.
    The fallback is deliberately narrow: it needs an explicit owner/repo and a
    numeric issue/PR id, and it cannot emulate ``--edit-last``.
    """
    if not repo or not _REPO_REF.fullmatch(repo) or not str(number).isdigit():
        return None
    payload = json.dumps({"body": body}, ensure_ascii=False, allow_nan=False)
    return _invoke_gh(
        [
            gh_bin,
            "api",
            f"repos/{repo}/issues/{number}/comments",
            "-X",
            "POST",
            "--input",
            "-",
            "--jq",
            ".html_url",
        ],
        input_text=payload,
        env=env,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    repo_root: Path | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    gh_bin: str = "gh",
    python_exe: str | None = None,
) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE

    body_text, body_err = _read_body(args.body, args.body_file)
    if body_err is not None or body_text is None:
        print(body_err, file=sys.stderr)
        return EXIT_USAGE

    resolved = resolve_scanner(repo_root=repo_root, cwd=cwd, env=env)
    if resolved is None:
        print(
            "gh_comment: secret_scan.py not found in AGENT_GUARDS, workspace agent-guards/, "
            "or ops/vm_actions/ (fail-closed; posting refused).",
            file=sys.stderr,
        )
        return EXIT_SCANNER_ERROR

    scanner_path, scanner_source = resolved
    scan_rc, scan_msg = scan_body(body_text, scanner_path, python_exe=python_exe)
    if scan_rc != EXIT_OK:
        if scan_msg:
            sys.stderr.write(scan_msg)
        return scan_rc

    target = None if args.command == "scan" else f"{args.command}#{args.number}"
    evidence = _evidence_payload(
        body=body_text,
        scanner_path=scanner_path,
        scanner_source=scanner_source,
        env_label=args.env_label,
        target=target,
    )

    scan_only = args.command == "scan" or bool(getattr(args, "scan_only", False))
    if scan_only:
        if args.json:
            print(json.dumps(evidence, ensure_ascii=False, indent=2))
        else:
            print(
                f"secret_scan: clean ({scanner_source}) "
                f"sha256={evidence['body_sha256']} at={evidence['timestamp_utc']}",
                file=sys.stderr,
            )
            print(evidence["deviation_template"])
        return EXIT_OK

    gh_cmd = [gh_bin, args.command, "comment", str(args.number), "--body-file", "-"]
    if args.repo:
        gh_cmd.extend(["--repo", args.repo])
    if args.edit_last:
        gh_cmd.append("--edit-last")

    try:
        proc = subprocess.run(
            gh_cmd,
            input=body_text,
            text=True,
            capture_output=True,
            env=dict(env) if env is not None else None,
        )
    except OSError as exc:
        print(
            f"gh_comment: failed to invoke {gh_bin}: {exc}\n"
            f"gh_comment: scan was clean ({scanner_source}, sha256={evidence['body_sha256']}). "
            "Use --scan-only and post via proxy/MCP/curl with [process-deviation] (AGENTS.md §3.1).",
            file=sys.stderr,
        )
        return EXIT_DETECTED

    used_rest_fallback = False
    if proc.returncode != 0 and _graphql_failure(proc):
        # GitHub's GraphQL endpoint occasionally returns a transient internal
        # error after the body was scanned but before the comment mutation is
        # accepted. Retry the same mutation once; if it still fails, the REST
        # issue-comment endpoint accepts exactly the same scanned body without
        # weakening the pre-post scan gate.
        retry = _invoke_gh(gh_cmd, input_text=body_text, env=env)
        if retry is not None and retry.returncode == 0:
            proc = retry
        else:
            rest = None
            if not args.edit_last:
                rest = _rest_comment_proc(
                    gh_bin=gh_bin,
                    repo=args.repo,
                    number=str(args.number),
                    body=body_text,
                    env=env,
                )
            if rest is not None and rest.returncode == 0:
                proc = rest
                used_rest_fallback = True
            elif retry is not None:
                proc = retry

    if proc.stdout:
        sys.stdout.write(proc.stdout)
    if proc.stderr:
        sys.stderr.write(proc.stderr)

    if proc.returncode != 0:
        print(
            f"gh_comment: {gh_bin} exited with {proc.returncode} after clean scan "
            f"({scanner_source}, sha256={evidence['body_sha256']}). "
            "For TLS/gh outages, use --scan-only and post via proxy/MCP/curl "
            "with [process-deviation] (AGENTS.md §3.1).",
            file=sys.stderr,
        )
        return proc.returncode

    if used_rest_fallback:
        print(
            "gh_comment: posted through the REST issue-comment endpoint after a GraphQL failure; "
            "the body is byte-identical to the scanned body.",
            file=sys.stderr,
        )
    if scanner_source == "repo-vendored":
        print(
            f"gh_comment: posted via repo-vendored scanner (sha256={evidence['body_sha256']}).",
            file=sys.stderr,
        )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
