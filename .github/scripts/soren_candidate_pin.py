#!/usr/bin/env python3
"""Validate a forward-only Soren gitlink update for candidate experiments.

The workflow around this script intentionally does not deploy anything. It only
validates that an upstream azumag/soviet_now main advancement is limited to the
reviewed experiment-registration surface (candidates/*.py and
experiments/*.json), then prepares a narrow gitlink PR. Runtime code changes
remain outside this automation lane and require a normal reviewed pin PR.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


SHA_RE = re.compile(r"^[0-9a-f]{40}$")
CANDIDATE_RE = re.compile(r"^candidates/[A-Za-z0-9][A-Za-z0-9._-]*\.py$")
EXPERIMENT_RE = re.compile(r"^experiments/[A-Za-z0-9][A-Za-z0-9._-]*\.json$")
DEFAULT_UPSTREAM = "https://github.com/azumag/soviet_now.git"


class PinError(RuntimeError):
    pass


def run(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True, stderr=subprocess.DEVNULL).strip()


def run_rc(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=False)


def current_gitlink(docich_root: Path) -> str:
    line = run("git", "ls-tree", "HEAD", "--", "games/soviet_now", cwd=docich_root)
    fields = line.split()
    if len(fields) < 3 or fields[0] != "160000" or fields[1] != "commit" or not SHA_RE.fullmatch(fields[2]):
        raise PinError("invalid_current_gitlink")
    return fields[2]


def remote_main_sha(upstream_url: str) -> str:
    out = run("git", "ls-remote", upstream_url, "refs/heads/main")
    fields = out.split()
    if len(fields) != 2 or not SHA_RE.fullmatch(fields[0]):
        raise PinError("invalid_upstream_main")
    return fields[0]


def init_fetch_repo(root: Path, upstream_url: str) -> None:
    root.mkdir(parents=True)
    run("git", "init", "-q", cwd=root)
    run("git", "remote", "add", "origin", upstream_url, cwd=root)


def fetch_forward_history(repo: Path, old: str, new: str) -> None:
    """Fetch enough shallow partial history to prove old is an ancestor of new."""
    first = True
    for deepen in (64, 192, 768, 3072):
        args = ["git", "fetch", "-q", "--filter=blob:none", "--no-tags"]
        args.append("--depth=64" if first else f"--deepen={deepen}")
        args += ["origin", new]
        cp = run_rc(*args, cwd=repo)
        if cp.returncode != 0:
            raise PinError("upstream_fetch_failed")
        first = False
        mb = run_rc("git", "merge-base", "--is-ancestor", old, new, cwd=repo)
        if mb.returncode == 0:
            return
        # shallow clone では境界より外のオブジェクトが偶発的に存在していても
        # 祖先関係を計算できない。object 存在ではなく、履歴が完全になったかで
        # 非fast-forwardと浅さ不足を分ける。
        if not (repo / ".git" / "shallow").exists() and run_rc(
                "git", "cat-file", "-e", f"{old}^{{commit}}", cwd=repo).returncode == 0:
            raise PinError("non_forward_upstream_main")
    raise PinError("forward_history_too_deep")


def diff_entries(repo: Path, old: str, new: str) -> list[tuple[str, str]]:
    out = run("git", "diff", "--name-status", old, new, cwd=repo)
    entries: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 2 or parts[0] not in {"A", "M", "D"}:
            raise PinError(f"unsupported_diff_entry:{parts[0] if parts else 'unknown'}")
        entries.append((parts[0], parts[1]))
    return entries


def mode_at(repo: Path, commit: str, path: str) -> str | None:
    cp = run_rc("git", "ls-tree", commit, "--", path, cwd=repo)
    if cp.returncode != 0 or not cp.stdout.strip():
        return None
    return cp.stdout.split()[0]


def validate_diff(entries: list[tuple[str, str]], repo: Path, old: str, new: str) -> list[str]:
    errors: list[str] = []
    if not entries:
        errors.append("empty_upstream_diff")
    for status, path in entries:
        if CANDIDATE_RE.fullmatch(path):
            allowed = {"100644", "100755"}
        elif EXPERIMENT_RE.fullmatch(path):
            allowed = {"100644"}
        else:
            errors.append(f"non_allowlisted_path:{path}")
            continue
        commits = []
        if status in {"M", "D"}:
            commits.append(old)
        if status in {"A", "M"}:
            commits.append(new)
        for commit in commits:
            mode = mode_at(repo, commit, path)
            if mode is not None and mode not in allowed:
                errors.append(f"unsafe_mode:{path}:{mode}")
    return errors


def load_scanner(checkout: Path):
    scanner_path = checkout / "tools" / "ab_repo_queue.py"
    if not scanner_path.is_file():
        raise PinError("repo_queue_scanner_missing")
    spec = importlib.util.spec_from_file_location("ab_repo_queue_pin_validation", scanner_path)
    if spec is None or spec.loader is None:
        raise PinError("repo_queue_scanner_unloadable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def smoke_validate_manifests(repo: Path, new: str, checkout: Path) -> list[str]:
    """Checkout the exact head and validate all automation manifests fail-closed."""
    init_fetch_repo(checkout, run("git", "remote", "get-url", "origin", cwd=repo))
    cp = run_rc("git", "fetch", "-q", "--no-tags", "--depth=1", "origin", new, cwd=checkout)
    if cp.returncode != 0:
        raise PinError("head_checkout_fetch_failed")
    cp = run_rc("git", "checkout", "-q", "--detach", new, cwd=checkout)
    if cp.returncode != 0:
        raise PinError("head_checkout_failed")

    scanner = load_scanner(checkout)
    hasher = scanner.load_decide_hasher(checkout)
    try:
        manifests, deferred = scanner.scan_manifests(checkout, checkout / "experiments", hasher)
    except scanner.QueueError as exc:
        raise PinError(f"manifest_scan_error:{exc}") from exc
    if deferred:
        raise PinError("invalid_automation_manifest:" + ",".join(sorted({str(x.get('error')) for x in deferred})))
    for info in manifests.values():
        try:
            scanner.lint_candidate(checkout, checkout / "strategy.py", info["candidate_path"])
        except scanner.QueueError as exc:
            raise PinError(f"candidate_lint_failed:{info['experiment']}:{exc}") from exc
    return sorted(info["experiment"] for info in manifests.values())


def inspect_update(docich_root: Path, upstream_url: str, workdir: Path) -> dict[str, object]:
    old = current_gitlink(docich_root)
    new = remote_main_sha(upstream_url)
    base: dict[str, object] = {"old": old, "new": new}
    if old == new:
        return {**base, "action": "none", "reason": "up_to_date"}

    history = workdir / "history"
    checkout = workdir / "head"
    shutil.rmtree(workdir, ignore_errors=True)
    try:
        init_fetch_repo(history, upstream_url)
        fetch_forward_history(history, old, new)
        entries = diff_entries(history, old, new)
        errors = validate_diff(entries, history, old, new)
        if errors:
            return {**base, "action": "blocked", "reason": errors[0], "errors": errors}
        experiments = smoke_validate_manifests(history, new, checkout)
    except PinError as exc:
        return {**base, "action": "blocked", "reason": str(exc), "errors": [str(exc)]}
    return {
        **base,
        "action": "update",
        "reason": "validated",
        "files": [path for _, path in entries],
        "experiments": experiments,
    }


def write_body(result: dict[str, object], path: Path) -> None:
    files = result.get("files") or []
    experiments = result.get("experiments") or []
    lines = [
        "## Soren candidate experiment pin",
        "",
        "このPRは protected main の `azumag/soviet_now` にある reviewed 実験登録だけを docich の gitlink pin へ反映します。",
        "GitHub Actions は VM に接続せず、main へ直接 push せず、このPRを自動マージもしません。",
        "",
        "### 固定した upstream",
        f"- old: `{result['old']}`",
        f"- new: `{result['new']}`",
        "- ancestry: forward-only (`old` is an ancestor of `new`)",
        "- upstream allowlist: `candidates/*.py` and `experiments/*.json` only",
        "- automation manifests: validated with upstream `tools/ab_repo_queue.py` fail-closed scanner/lint",
        "",
        "### experiments",
    ]
    lines += [f"- `{x}`" for x in experiments] or ["- none currently eligible in a fresh validation state"]
    lines += ["", "### upstream files", *[f"- `{x}`" for x in files], "",
              "マージ後は通常の protected-main VM operations がこの gitlink を配備します。"]
    path.write_text("\n".join(lines) + "\n")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--docich-root", type=Path, default=Path.cwd())
    p.add_argument("--upstream-url", default=os.environ.get("SOREN_CANDIDATE_PIN_UPSTREAM", DEFAULT_UPSTREAM))
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--body-file", type=Path)
    args = p.parse_args()
    try:
        result = inspect_update(args.docich_root.resolve(), args.upstream_url, args.workdir.resolve())
    except PinError as exc:
        result = {"action": "blocked", "reason": str(exc), "errors": [str(exc)]}
    if args.body_file and result.get("action") == "update":
        write_body(result, args.body_file)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
