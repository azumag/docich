from __future__ import annotations

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import soren_candidate_pin_merge_preflight as preflight  # noqa: E402


OLD = "a" * 40
NEW = "b" * 40
BRANCH_SHA = "c" * 40


class FakeGit:
    def __init__(self, *, pin=OLD, upstream=NEW, branch="", diff="A\tcandidates/x.py\n"):
        self.pin = pin
        self.upstream = upstream
        self.branch = branch
        self.diff = diff
        self.commands = []

    def __call__(self, args, cwd=None, timeout=0):
        self.commands.append((args, cwd, timeout))
        if args[:1] == ["ls-remote"]:
            url, ref = args[1], args[2]
            if url.endswith("soviet_now.git"):
                return f"{self.upstream}\t{ref}\n" if self.upstream else ""
            return f"{self.branch}\t{ref}\n" if self.branch else ""
        if args[0] in {"init", "remote", "fetch"}:
            return ""
        if args[:1] == ["ls-tree"]:
            return f"160000 commit {self.pin}\tgames/soviet_now\n"
        if args[:1] == ["diff"]:
            return self.diff
        raise AssertionError(args)


def test_candidate_only_upstream_diff_emits_create():
    got = preflight.evaluate(FakeGit())
    assert got["items"][0]["operation"] == "create", got
    assert got["items"][0]["old_pin"] == OLD
    assert got["items"][0]["new_pin"] == NEW


def test_runtime_upstream_diff_does_not_emit_create():
    got = preflight.evaluate(FakeGit(diff="M\ttools/x.py\n"))
    assert got == {"run": False, "reason": "upstream_diff_not_candidate_only"}


def test_rename_or_ambiguous_diff_does_not_emit_create():
    got = preflight.evaluate(FakeGit(diff="R100\tcandidates/a.py\tcandidates/b.py\n"))
    assert got == {"run": False, "reason": "upstream_diff_not_candidate_only"}


def test_up_to_date_does_not_emit_even_if_branch_exists():
    got = preflight.evaluate(FakeGit(pin=NEW, branch=BRANCH_SHA))
    assert got == {"run": False, "reason": "up_to_date"}


def test_existing_branch_emits_inspect_without_diff_fetch():
    fake = FakeGit(branch=BRANCH_SHA, diff="M\ttools/x.py\n")
    got = preflight.evaluate(fake)
    assert got["items"][0]["operation"] == "inspect", got
    assert got["items"][0]["branch_sha"] == BRANCH_SHA
    assert not any(call[0][:1] == ["diff"] for call in fake.commands)


def test_target_specific_item_id_retries_after_upstream_change():
    first = preflight.evaluate(FakeGit())["items"][0]["id"]
    second = preflight.evaluate(FakeGit(upstream="d" * 40))["items"][0]["id"]
    assert first != second


def test_missing_pin_fails_closed():
    fake = FakeGit()
    fake.pin = "not-a-sha"
    got = preflight.evaluate(fake)
    assert got == {"run": False, "reason": "docich_pin_missing"}
