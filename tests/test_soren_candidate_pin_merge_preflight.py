from __future__ import annotations

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import soren_candidate_pin_merge_preflight as preflight  # noqa: E402


HEAD_SHA = "2" * 40
OLD = "a" * 40
NEW = "b" * 40
UPSTREAM = "c" * 40


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.data).encode()


def pin_patch(old=OLD, new=NEW):
    return f"@@ -1 +1 @@\n-Subproject commit {old}\n+Subproject commit {new}"


def base_pr(**overrides):
    pr = {
        "number": 123,
        "title": preflight.TITLE,
        "draft": False,
        "user": {"login": preflight.AUTHOR},
        "state": "open",
        "merged": False,
        "mergeable": True,
        "base": {"ref": "main"},
        "head": {"ref": preflight.BRANCH, "sha": HEAD_SHA, "repo": {"full_name": preflight.DOCICH_REPO}},
    }
    pr.update(overrides)
    return pr


class FakeOpener:
    def __init__(self, *, open_prs=None, pr=None, files=None, checks=None, compare_files=None,
                 compare_status="ahead", pin=OLD, upstream=UPSTREAM):
        self.open_prs = open_prs or []
        self.pr = pr or base_pr()
        self.files = files if files is not None else [
            {"filename": "games/soviet_now", "status": "modified", "patch": pin_patch()}
        ]
        self.checks = checks if checks is not None else [
            {"status": "completed", "conclusion": "success"},
            {"status": "completed", "conclusion": "skipped"},
        ]
        self.compare_files = compare_files if compare_files is not None else [
            {"filename": "candidates/x.py", "status": "added"}
        ]
        self.compare_status = compare_status
        self.pin = pin
        self.upstream = upstream

    def open(self, req, timeout=0):
        url = req.full_url
        if "/repos/azumag/soviet_now/branches/main" in url:
            return FakeResponse({"commit": {"sha": self.upstream}})
        if "/contents/games/soviet_now" in url:
            return FakeResponse({"sha": self.pin, "type": "submodule"})
        if "/compare/" in url:
            return FakeResponse({"status": self.compare_status, "files": self.compare_files})
        if "/pulls?" in url:
            return FakeResponse(self.open_prs)
        if "/pulls/123/files" in url:
            return FakeResponse(self.files)
        if "/pulls/123" in url:
            return FakeResponse(self.pr)
        if "/check-runs" in url:
            return FakeResponse({"check_runs": self.checks})
        raise AssertionError(url)


def test_candidate_only_upstream_diff_emits_create():
    got = preflight.evaluate(FakeOpener())
    assert got["items"][0]["operation"] == "create", got
    assert got["items"][0]["old_pin"] == OLD
    assert got["items"][0]["new_pin"] == UPSTREAM


def test_runtime_upstream_diff_does_not_emit_create():
    got = preflight.evaluate(FakeOpener(compare_files=[{"filename": "tools/x.py", "status": "modified"}]))
    assert got == {"run": False, "reason": "upstream_diff_not_candidate_only"}


def test_up_to_date_does_not_emit_create():
    got = preflight.evaluate(FakeOpener(pin=UPSTREAM))
    assert got == {"run": False, "reason": "up_to_date"}


def test_ready_open_pr_emits_merge():
    open_pr = {"number": 123, "head": {"ref": preflight.BRANCH}}
    files = [{"filename": "games/soviet_now", "status": "modified", "patch": pin_patch(new=UPSTREAM)}]
    got = preflight.evaluate(FakeOpener(open_prs=[open_pr], files=files))
    assert got["items"][0]["operation"] == "merge", got
    assert got["items"][0]["head_sha"] == HEAD_SHA


def test_incomplete_check_does_not_emit_merge():
    open_pr = {"number": 123, "head": {"ref": preflight.BRANCH}}
    files = [{"filename": "games/soviet_now", "status": "modified", "patch": pin_patch(new=UPSTREAM)}]
    got = preflight.evaluate(FakeOpener(
        open_prs=[open_pr], files=files,
        checks=[{"status": "in_progress", "conclusion": None}],
    ))
    assert got == {"run": False, "reason": "checks_incomplete"}


def test_stale_or_conflicting_open_pr_emits_update():
    open_pr = {"number": 123, "head": {"ref": preflight.BRANCH}}
    got = preflight.evaluate(FakeOpener(open_prs=[open_pr]))
    assert got["items"][0]["operation"] == "update", got
    assert got["items"][0]["id"].endswith(f"-to-{UPSTREAM}"), got


def test_wrong_actor_does_not_emit():
    open_pr = {"number": 123, "head": {"ref": preflight.BRANCH}}
    got = preflight.evaluate(FakeOpener(open_prs=[open_pr], pr=base_pr(user={"login": "octocat"})))
    assert got == {"run": False, "reason": "unexpected_author"}
