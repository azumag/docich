#!/usr/bin/env python3
"""Preflight poll for the narrowly scoped Soren pin automation.

Runs in Devin Automation's isolated preflight VM. It emits an item only when a
session has useful work: create/update the fixed machine pin PR, or merge that
PR after every check is green. The script is read-only and uses no credentials;
the Devin session must independently revalidate everything before writing.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


DOCICH_REPO = "azumag/docich"
SOREN_REPO = "azumag/soviet_now"
BRANCH = "automation/soren-candidate-pin"
TITLE = "chore(soren): pin candidate experiments"
AUTHOR = "devin-ai-integration[bot]"
API = "https://api.github.com"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
CANDIDATE_RE = re.compile(r"^candidates/[A-Za-z0-9][A-Za-z0-9._-]*\.py$")
EXPERIMENT_RE = re.compile(r"^experiments/[A-Za-z0-9][A-Za-z0-9._-]*\.json$")
PIN_PATCH_RE = re.compile(
    r"^-Subproject commit (?P<old>[0-9a-f]{40})\n\+Subproject commit (?P<new>[0-9a-f]{40})$",
    re.MULTILINE,
)


def write_output(obj: dict) -> None:
    with open(os.environ["OUTPUT_FILE"], "w") as fh:
        json.dump(obj, fh, sort_keys=True)


def skip(reason: str) -> dict:
    return {"run": False, "reason": reason}


def request_json(path: str, opener=urllib.request.build_opener()):
    req = urllib.request.Request(
        API + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "docich-soren-pin-preflight",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with opener.open(req, timeout=10) as res:
        return json.loads(res.read().decode())


def paginated(path: str, key: str | None = None, opener=urllib.request.build_opener()) -> list[dict]:
    out: list[dict] = []
    for page in (1, 2):
        sep = "&" if "?" in path else "?"
        data = request_json(f"{path}{sep}per_page=100&page={page}", opener)
        rows = data.get(key, []) if key else data
        if not isinstance(rows, list):
            raise RuntimeError("unexpected_github_response")
        out.extend(rows)
        if len(rows) < 100:
            return out
    raise RuntimeError("too_many_github_rows")


def sha(value) -> str:
    return value if isinstance(value, str) and SHA_RE.fullmatch(value) else ""


def upstream_main_sha(opener) -> str:
    data = request_json(f"/repos/{SOREN_REPO}/branches/main", opener)
    return sha((data.get("commit") or {}).get("sha"))


def docich_pin_sha(opener) -> str:
    data = request_json(f"/repos/{DOCICH_REPO}/contents/games/soviet_now?ref=main", opener)
    return sha(data.get("sha"))


def allowlisted_upstream_diff(old: str, new: str, opener) -> bool | None:
    """True for candidate-only ahead diff, False for ineligible, None on ambiguity."""
    path = f"/repos/{SOREN_REPO}/compare/{old}...{new}"
    data = request_json(path, opener)
    if data.get("status") != "ahead":
        return False
    files = data.get("files")
    if not isinstance(files, list) or not files or len(files) >= 300:
        return None
    for row in files:
        filename = row.get("filename") or ""
        if row.get("status") not in {"added", "modified", "removed"}:
            return False
        if not (CANDIDATE_RE.fullmatch(filename) or EXPERIMENT_RE.fullmatch(filename)):
            return False
    return True


def item(operation: str, number: int | None, head_sha: str, old_pin: str, new_pin: str) -> dict:
    if number is None:
        suffix = f"create-{new_pin}"
    elif operation == "update":
        suffix = f"{number}-{head_sha}-to-{new_pin}"
    else:
        suffix = f"{number}-{head_sha}"
    return {
        "items": [{
            "id": f"soren-pin-{suffix}",
            "version": 1,
            "operation": operation,
            "pr_number": number,
            "head_sha": head_sha,
            "old_pin": old_pin,
            "new_pin": new_pin,
        }]
    }


def validate_pr_shape(pr: dict) -> str | None:
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    if pr.get("title") != TITLE:
        return "unexpected_title"
    if pr.get("draft") is not False:
        return "draft"
    if (pr.get("user") or {}).get("login") != AUTHOR:
        return "unexpected_author"
    if base.get("ref") != "main" or head.get("ref") != BRANCH:
        return "unexpected_refs"
    if (head.get("repo") or {}).get("full_name") != DOCICH_REPO:
        return "fork_or_cross_repo_head"
    if not sha(head.get("sha")):
        return "invalid_head_sha"
    if pr.get("merged") or pr.get("state") != "open":
        return "not_open"
    return None


def evaluate_pr(pr0: dict, upstream_sha: str, opener) -> dict:
    number = pr0["number"]
    pr = request_json(f"/repos/{DOCICH_REPO}/pulls/{number}", opener)
    invalid = validate_pr_shape(pr)
    if invalid:
        return skip(invalid)
    files = paginated(f"/repos/{DOCICH_REPO}/pulls/{number}/files", opener=opener)
    if len(files) != 1 or files[0].get("filename") != "games/soviet_now" or files[0].get("status") != "modified":
        return skip("diff_not_single_gitlink")
    match = PIN_PATCH_RE.search(files[0].get("patch") or "")
    if not match:
        return skip("gitlink_patch_missing")
    old_pin, pr_target = match.group("old"), match.group("new")
    head_sha = pr["head"]["sha"]

    if pr_target != upstream_sha or pr.get("mergeable") is False:
        return item("update", number, head_sha, old_pin, upstream_sha)
    if pr.get("mergeable") is not True:
        return skip("mergeability_unknown")

    check_rows = paginated(f"/repos/{DOCICH_REPO}/commits/{head_sha}/check-runs", key="check_runs", opener=opener)
    if not check_rows:
        return skip("no_checks")
    for check in check_rows:
        if check.get("status") != "completed":
            return skip("checks_incomplete")
        if check.get("conclusion") not in {"success", "neutral", "skipped"}:
            return skip("checks_not_green")
    return item("merge", number, head_sha, old_pin, pr_target)


def evaluate_create_or_none(upstream_sha: str, opener) -> dict:
    old_pin = docich_pin_sha(opener)
    if not old_pin:
        return skip("docich_pin_missing")
    if old_pin == upstream_sha:
        return skip("up_to_date")
    allowed = allowlisted_upstream_diff(old_pin, upstream_sha, opener)
    if allowed is not True:
        return skip("upstream_diff_not_candidate_only" if allowed is False else "upstream_diff_ambiguous")
    return item("create", None, "", old_pin, upstream_sha)


def evaluate(opener=urllib.request.build_opener()) -> dict:
    upstream_sha = upstream_main_sha(opener)
    if not upstream_sha:
        return skip("upstream_main_missing")
    head = urllib.parse.quote(f"azumag:{BRANCH}", safe="")
    rows = paginated(f"/repos/{DOCICH_REPO}/pulls?state=open&head={head}", opener=opener)
    exact = [pr for pr in rows if pr.get("head", {}).get("ref") == BRANCH]
    if len(exact) > 1:
        return skip("pin_pr_not_unique")
    if exact:
        return evaluate_pr(exact[0], upstream_sha, opener)
    return evaluate_create_or_none(upstream_sha, opener)


def main() -> int:
    try:
        result = evaluate()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, RuntimeError, KeyError):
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
