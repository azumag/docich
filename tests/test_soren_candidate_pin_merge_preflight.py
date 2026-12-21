from __future__ import annotations

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import soren_candidate_pin_merge_preflight as preflight  # noqa: E402


SHA1 = "1" * 40
SHA2 = "2" * 40
OLD = "a" * 40
NEW = "b" * 40


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.data).encode()


class FakeOpener:
    def __init__(self, checks=None, files=None, pr_override=None):
        pr = {
            "number": 123,
            "title": preflight.TITLE,
            "draft": False,
            "user": {"login": "github-actions[bot]"},
            "state": "open",
            "merged": False,
            "mergeable": True,
            "base": {"ref": "main"},
            "head": {"ref": preflight.BRANCH, "sha": SHA2, "repo": {"full_name": preflight.REPO}},
        }
        if pr_override:
            pr.update(pr_override)
        self.pr = pr
        self.files = files if files is not None else [{
            "filename": "games/soviet_now",
            "status": "modified",
            "patch": f"@@ -1 +1 @@\n-Subproject commit {OLD}\n+Subproject commit {NEW}",
        }]
        self.checks = checks if checks is not None else [
            {"status": "completed", "conclusion": "success"},
            {"status": "completed", "conclusion": "skipped"},
        ]
        self.urls = []

    def open(self, req, timeout=0):
        url = req.full_url
        self.urls.append(url)
        if "/pulls?" in url:
            return FakeResponse([{"number": 123, "head": {"ref": preflight.BRANCH}}])
        if "/pulls/123/files" in url:
            return FakeResponse(self.files)
        if "/pulls/123" in url:
            return FakeResponse(self.pr)
        if "/check-runs" in url:
            return FakeResponse({"check_runs": self.checks})
        raise AssertionError(url)


def test_ready_pr_emits_exact_pin_item():
    got = preflight.evaluate(FakeOpener())
    assert "items" in got, got
    item = got["items"][0]
    assert item["pr_number"] == 123
    assert item["head_sha"] == SHA2
    assert item["old_pin"] == OLD and item["new_pin"] == NEW


def test_incomplete_check_does_not_emit():
    got = preflight.evaluate(FakeOpener(checks=[{"status": "in_progress", "conclusion": None}]))
    assert got == {"run": False, "reason": "checks_incomplete"}


def test_non_gitlink_file_does_not_emit():
    files = [
        {"filename": "games/soviet_now", "status": "modified",
         "patch": f"@@\n-Subproject commit {OLD}\n+Subproject commit {NEW}"},
        {"filename": "tools/x.py", "status": "modified", "patch": "x"},
    ]
    got = preflight.evaluate(FakeOpener(files=files))
    assert got == {"run": False, "reason": "diff_not_single_gitlink"}


def test_wrong_actor_does_not_emit():
    got = preflight.evaluate(FakeOpener(pr_override={"user": {"login": "octocat"}}))
    assert got == {"run": False, "reason": "unexpected_author"}
