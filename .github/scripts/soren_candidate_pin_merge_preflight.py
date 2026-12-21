#!/usr/bin/env python3
"""Git-only preflight poll for the narrowly scoped Soren pin automation.

Runs in Devin Automation's isolated preflight VM. It deliberately uses the
public Git transport rather than the unauthenticated REST API: shared egress
IPs can be rate-limited even for a small hourly poll. This script is read-only
and does not decide mergeability. The Devin session must independently
revalidate the PR shape, checks, review state, upstream diff and pin before
writing or merging.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile


DOCICH_REPO = "azumag/docich"
SOREN_REPO = "azumag/soviet_now"
BRANCH = "automation/soren-candidate-pin"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
CANDIDATE_RE = re.compile(r"^candidates/[A-Za-z0-9][A-Za-z0-9._-]*\.py$")
EXPERIMENT_RE = re.compile(r"^experiments/[A-Za-z0-9][A-Za-z0-9._-]*\.json$")
PIN_TREE_RE = re.compile(r"^160000 commit ([0-9a-f]{40})\tgames/soviet_now$")


def git_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def write_output(obj: dict) -> None:
    with open(os.environ["OUTPUT_FILE"], "w") as fh:
        json.dump(obj, fh, sort_keys=True)


def skip(reason: str) -> dict:
    return {"run": False, "reason": reason}


def run_git(args: list[str], cwd: str | None = None, timeout: int = 20) -> str:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError("git_command_failed")
    return proc.stdout


def sha(value: object) -> str:
    return value if isinstance(value, str) and SHA_RE.fullmatch(value) else ""


def remote_sha(repo: str, ref: str, git=run_git) -> str:
    out = git(["ls-remote", git_url(repo), ref], timeout=15)
    if not out.strip():
        return ""
    first = out.splitlines()[0].split()
    return sha(first[0]) if first else ""


def init_repo(path: str, repo: str, git) -> None:
    git(["init", "-q"], cwd=path)
    git(["remote", "add", "origin", git_url(repo)], cwd=path)


def docich_pin_sha(git=run_git) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        init_repo(tmp, DOCICH_REPO, git)
        git([
            "fetch", "-q", "--filter=blob:none", "--no-tags", "--depth=1",
            "origin", "refs/heads/main",
        ], cwd=tmp, timeout=30)
        out = git(["ls-tree", "FETCH_HEAD", "games/soviet_now"], cwd=tmp)
    match = PIN_TREE_RE.fullmatch(out.strip())
    return match.group(1) if match else ""


def candidate_only_upstream_diff(old: str, new: str, git=run_git) -> bool | None:
    """Conservative path filter; exact file modes and contents are validated in-session."""
    with tempfile.TemporaryDirectory() as tmp:
        init_repo(tmp, SOREN_REPO, git)
        git([
            "fetch", "-q", "--filter=blob:none", "--no-tags", "--depth=1",
            "origin", old, new,
        ], cwd=tmp, timeout=30)
        out = git(["diff", "--name-status", old, new], cwd=tmp)
    lines = [line for line in out.splitlines() if line.strip()]
    if not lines or len(lines) >= 300:
        return None
    for line in lines:
        parts = line.split("\t")
        if len(parts) != 2 or parts[0] not in {"A", "M", "D"}:
            return False
        path = parts[1]
        if not (CANDIDATE_RE.fullmatch(path) or EXPERIMENT_RE.fullmatch(path)):
            return False
    return True


def item(operation: str, old_pin: str, new_pin: str, branch_sha: str) -> dict:
    return {
        "items": [{
            "id": f"soren-pin-{operation}-{old_pin}-{new_pin}-{branch_sha or 'none'}",
            "version": 1,
            "operation": operation,
            "old_pin": old_pin,
            "new_pin": new_pin,
            "branch_sha": branch_sha,
        }]
    }


def evaluate(git=run_git) -> dict:
    upstream_sha = remote_sha(SOREN_REPO, "refs/heads/main", git)
    if not upstream_sha:
        return skip("upstream_main_missing")
    old_pin = docich_pin_sha(git)
    if not old_pin:
        return skip("docich_pin_missing")
    if old_pin == upstream_sha:
        return skip("up_to_date")

    branch_sha = remote_sha(DOCICH_REPO, f"refs/heads/{BRANCH}", git)
    if branch_sha:
        # The branch may need a green merge, an update to the newer upstream
        # target, or cleanup. Only a full Devin session can distinguish those.
        return item("inspect", old_pin, upstream_sha, branch_sha)

    allowed = candidate_only_upstream_diff(old_pin, upstream_sha, git)
    if allowed is not True:
        return skip("upstream_diff_not_candidate_only" if allowed is False else "upstream_diff_ambiguous")
    return item("create", old_pin, upstream_sha, "")


def main() -> int:
    try:
        result = evaluate()
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
        result = skip("preflight_read_failed")
    if result.get("items"):
        try:
            with open(os.environ["STATE_FILE"]) as fh:
                state = json.load(fh)
            if not isinstance(state, dict):
                state = {}
        except Exception:
            state = {}
        item0 = result["items"][0]
        key = str(item0["id"])
        attempt = int(state.get("attempts", {}).get(key, 0)) + 1
        if attempt > 3:
            result = skip("automation_attempts_exhausted")
        else:
            state.setdefault("attempts", {})[key] = attempt
            item0["version"] = attempt
            with open(os.environ["STATE_FILE"], "w") as fh:
                json.dump(state, fh, sort_keys=True)
    write_output(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
