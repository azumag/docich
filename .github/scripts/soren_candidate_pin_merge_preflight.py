#!/usr/bin/env python3
"""Preflight poll for the narrowly scoped Soren pin merge automation.

Runs in Devin Automation's isolated preflight VM. It emits one item only when
the fixed machine-generated pin PR exists, has the expected shape, and every
check on its exact head is complete and successful. It never uses credentials;
azumag/docich is public and this script performs read-only API requests.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


REPO = "azumag/docich"
BRANCH = "automation/soren-candidate-pin"
TITLE = "chore(soren): pin candidate experiments"
API = "https://api.github.com"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
PIN_PATCH_RE = re.compile(
    r"^-Subproject commit (?P<old>[0-9a-f]{40})\n\+Subproject commit (?P<new>[0-9a-f]{40})$",
    re.MULTILINE,
)


def write_output(obj: dict) -> None:
    with open(os.environ["OUTPUT_FILE"], "w") as fh:
        json.dump(obj, fh, sort_keys=True)


def skip(reason: str) -> int:
    write_output({"run": False, "reason": reason})
    return 0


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


def evaluate(opener=urllib.request.build_opener()) -> dict:
    head = urllib.parse.quote(f"azumag:{BRANCH}", safe="")
    rows = paginated(f"/repos/{REPO}/pulls?state=open&head={head}", opener=opener)
    exact = [pr for pr in rows if pr.get("head", {}).get("ref") == BRANCH]
    if len(exact) != 1:
        return {"run": False, "reason": "pin_pr_not_unique"}
    number = exact[0]["number"]
    pr = request_json(f"/repos/{REPO}/pulls/{number}", opener)

    head = pr.get("head") or {}
    base = pr.get("base") or {}
    sha = head.get("sha", "")
    if pr.get("title") != TITLE:
        return {"run": False, "reason": "unexpected_title"}
    if pr.get("draft") is not False:
        return {"run": False, "reason": "draft"}
    if (pr.get("user") or {}).get("login") != "github-actions[bot]":
        return {"run": False, "reason": "unexpected_author"}
    if base.get("ref") != "main" or head.get("ref") != BRANCH:
        return {"run": False, "reason": "unexpected_refs"}
    if (head.get("repo") or {}).get("full_name") != REPO:
        return {"run": False, "reason": "fork_or_cross_repo_head"}
    if not SHA_RE.fullmatch(sha):
        return {"run": False, "reason": "invalid_head_sha"}
    if pr.get("merged") or pr.get("state") != "open":
        return {"run": False, "reason": "not_open"}
    if pr.get("mergeable") is False:
        return {"run": False, "reason": "merge_conflict"}
    if pr.get("mergeable") is not True:
        return {"run": False, "reason": "mergeability_unknown"}

    files = paginated(f"/repos/{REPO}/pulls/{number}/files", opener=opener)
    if len(files) != 1 or files[0].get("filename") != "games/soviet_now" or files[0].get("status") != "modified":
        return {"run": False, "reason": "diff_not_single_gitlink"}
    match = PIN_PATCH_RE.search(files[0].get("patch") or "")
    if not match:
        return {"run": False, "reason": "gitlink_patch_missing"}
    old_pin, new_pin = match.group("old"), match.group("new")

    check_rows = paginated(f"/repos/{REPO}/commits/{sha}/check-runs", key="check_runs", opener=opener)
    if not check_rows:
        return {"run": False, "reason": "no_checks"}
    for check in check_rows:
        if check.get("status") != "completed":
            return {"run": False, "reason": "checks_incomplete"}
        if check.get("conclusion") not in {"success", "neutral", "skipped"}:
            return {"run": False, "reason": "checks_not_green"}

    return {
        "items": [{
            "id": f"soren-pin-{number}-{sha}",
            "version": 1,
            "pr_number": number,
            "head_sha": sha,
            "old_pin": old_pin,
            "new_pin": new_pin,
        }]
    }


def main() -> int:
    try:
        result = evaluate()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, RuntimeError, KeyError):
        return skip("preflight_read_failed")
    if result.get("items"):
        try:
            with open(os.environ["STATE_FILE"]) as fh:
                state = json.load(fh)
            if not isinstance(state, dict):
                state = {}
        except Exception:
            state = {}
        item = result["items"][0]
        key = str(item["id"])
        attempt = int(state.get("attempts", {}).get(key, 0)) + 1
        if attempt > 3:
            return skip("merge_attempts_exhausted")
        state.setdefault("attempts", {})[key] = attempt
        item["version"] = attempt
        with open(os.environ["STATE_FILE"], "w") as fh:
            json.dump(state, fh, sort_keys=True)
    write_output(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
