"""Jev stream-bug classifications become bounded, deduplicated Issues.

Offline only: ``gh`` is a fake runner, no network, no credentials.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

import pytest

from docich.comment_classifier import incident_issue as ii


def row(text, category="stream_bug_report", user="viewer_secret", index=1):
    return {"index": index, "user": user, "comment": text,
            "category": category, "is_english": False}


class FakeGh:
    def __init__(self, issues=(), fail=None):
        self.issues = list(issues)
        self.fail = fail
        self.calls = []
        self.created = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ["issue", "list"]:
            if self.fail == "list":
                raise ii.GhError("boom")
            return json.dumps(self.issues)
        if args[:2] == ["issue", "create"]:
            if self.fail == "create":
                raise ii.GhError("boom")
            body = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            self.created.append({"args": list(args), "body": body})
            return f"https://github.com/azumag/docich/issues/{100 + len(self.created)}\n"
        raise AssertionError(args)


def file_rows(rows, gh, tmp_path, now=1_800_000_000, **kwargs):
    return ii.file_issues(rows, source="twitch", state_dir=tmp_path / "state",
                          runner=gh, now=now, **kwargs)


# ---------------------------------------------------------------- reports


def test_only_stream_bug_rows_are_considered():
    rows = [row("音が聞こえない"), row("こんにちは", category="chitchat"),
            row("画面が固まった"), {"index": 3}, row("")]
    built = ii.reports(rows, source="twitch", now=1_800_000_000)
    assert [item.symptom for item in built] == ["audio", "video"]


def test_fingerprint_is_stable_across_spacing_and_width():
    assert ii.fingerprint("音が　聞こえない") == ii.fingerprint("音が 聞こえない")
    assert ii.fingerprint("ＡＢＣ") == ii.fingerprint("ABC")
    assert ii.fingerprint("a") != ii.fingerprint("b")


def test_duplicate_rows_in_one_batch_are_collapsed():
    built = ii.reports([row("音が聞こえない"), row("音が聞こえない"), row("画面が固まった")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 2
    assert built[0].fingerprint != built[1].fingerprint


def test_event_ids_follow_the_qualifying_rows():
    ids = ["a" * 32, "b" * 32]
    built = ii.reports([row("音が聞こえない"), row("画面が固まった")],
                       source="twitch", event_ids=ids, now=1_800_000_000)
    assert "a" * 32 in built[0].body and "b" * 32 in built[1].body


def test_partial_event_id_list_is_not_misattributed():
    built = ii.reports([row("音が聞こえない"), row("画面が固まった")],
                       source="twitch", event_ids=["a" * 32], now=1_800_000_000)
    assert all("a" * 32 not in item.body for item in built)


def test_body_never_contains_the_viewer_handle_or_comment_by_default():
    built = ii.reports([row("画面が固まって返信も出ない")], source="twitch", now=1_800_000_000)
    body = built[0].body
    assert "viewer_secret" not in body
    assert "画面が固まって" not in body
    assert f"fingerprint={built[0].fingerprint}" in body
    assert "audio" not in built[0].symptom


def test_redacted_text_mode_is_opt_in_and_masks_secrets():
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    plain = ii.reports([row(f"画面が固まった token={secret}")],
                       source="twitch", now=1_800_000_000)[0].body
    assert secret not in plain
    assert "token=<redacted>" not in plain
    shown = ii.reports([row(f"画面が固まった token={secret}")], source="twitch",
                       now=1_800_000_000, text_mode="redacted")[0].body
    assert secret not in shown
    assert "<redacted>" in shown
    assert "viewer_secret" not in shown
    assert "未信頼データ" in shown


def test_text_is_withheld_when_the_pre_post_scan_is_not_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(ii, "_scan_clean", lambda _path: False)
    gh = FakeGh()
    file_rows([row("画面が固まった")], gh, tmp_path, text_mode="redacted")
    assert "画面が固まった" not in gh.created[0]["body"]
    assert "未信頼データ" not in gh.created[0]["body"]
    assert f"fingerprint={ii.fingerprint('画面が固まった')}" in gh.created[0]["body"]


def test_pre_post_scanner_rejects_a_real_looking_secret(tmp_path):
    path = tmp_path / "body.md"
    path.write_text("token ghp_" + "A" * 36, encoding="utf-8")
    assert ii._scan_clean(str(path)) is False
    path.write_text("配信の音が聞こえない", encoding="utf-8")
    assert ii._scan_clean(str(path)) is True


def test_redacted_text_is_bounded_and_cannot_close_the_fence():
    text = "```" + "あ" * (ii.MAX_COMMENT_CHARS * 2)
    body = ii.reports([row(text)], source="twitch", now=1_800_000_000,
                      text_mode="redacted")[0].body
    assert "'''" in body
    assert body.count("```") == 2
    assert "あ" * (ii.MAX_COMMENT_CHARS + 1) not in body


def test_metadata_fields_are_allowlisted():
    built = ii.reports([row("音が聞こえない")], source="twitch\n## injected",
                       batch_hash="../../etc", event_ids=["not-an-id"],
                       now=1_800_000_000)
    body = built[0].body
    assert "injected" not in body
    assert "../../etc" not in body
    assert "not-an-id" not in body


def test_invalid_text_mode_is_rejected():
    with pytest.raises(ValueError):
        ii.reports([row("音")], source="twitch", text_mode="raw")


# ---------------------------------------------------------------- filing


def test_creates_one_issue_with_marker_and_labels(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert result["status"] == "ok" and len(result["filed"]) == 1
    assert result["filed"][0]["issue"] == 101
    create = gh.created[0]["args"]
    assert create[:3] == ["issue", "create", "--repo"]
    assert "--label" in create and "auto-generated" in create
    assert f"fingerprint={ii.fingerprint('音が聞こえない')}" in gh.created[0]["body"]


def test_existing_issue_with_the_marker_is_not_duplicated(tmp_path):
    key = ii.fingerprint("音が聞こえない")
    gh = FakeGh(issues=[{"number": 7, "url": "u", "state": "open",
                         "body": f"<!-- jev-comment-bug fingerprint={key} -->"}])
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert result["duplicate"] == 1 and not gh.created
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["fingerprints"][key]["issue"] == 7


def test_state_prevents_a_second_issue_for_the_same_report(tmp_path):
    gh = FakeGh()
    first = file_rows([row("音が聞こえない")], gh, tmp_path)
    second = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert len(first["filed"]) == 1
    assert second["filed"] == [] and second["duplicate"] == 1
    assert len(gh.created) == 1


def test_state_file_is_private(tmp_path):
    file_rows([row("音が聞こえない")], FakeGh(), tmp_path)
    assert (tmp_path / "state" / "state.json").stat().st_mode & 0o777 == 0o600


def test_rate_limit_caps_new_issues(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない"), row("画面が固まった")], gh, tmp_path,
                       limits=ii.Limits(per_hour=1, per_day=5))
    assert len(result["filed"]) == 1
    assert result["limited"] == 1


def test_daily_limit_caps_new_issues(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path,
                       now=1_800_000_000, limits=ii.Limits(per_hour=4, per_day=1))
    assert len(result["filed"]) == 1
    later = file_rows([row("画面が固まった")], gh, tmp_path,
                      now=1_800_000_000 + 3600, limits=ii.Limits(per_hour=4, per_day=1))
    assert later["limited"] == 1 and len(gh.created) == 1


def test_gh_failure_is_a_status_with_a_retry_window(tmp_path):
    failing = FakeGh(fail="create")
    result = file_rows([row("音が聞こえない")], failing, tmp_path)
    assert result["status"] == "error" and result["error"] == 1
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["retry_after"] > 1_800_000_000
    working = FakeGh()
    retried = file_rows([row("音が聞こえない")], working, tmp_path)
    assert retried["retry"] == 1 and not working.created


def test_failed_duplicate_check_does_not_create(tmp_path):
    gh = FakeGh(fail="list")
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert result["status"] == "error" and not gh.created


def test_busy_lock_skips_without_waiting(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    fd = os.open(state / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        gh = FakeGh()
        result = file_rows([row("音が聞こえない")], gh, tmp_path)
        assert result["status"] == "busy" and not gh.created
    finally:
        os.close(fd)


def test_dry_run_creates_nothing_and_returns_no_text(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path, dry_run=True,
                       text_mode="redacted")
    assert result["status"] == "dry_run" and not gh.created
    payload = json.dumps(result, ensure_ascii=False)
    assert "音が聞こえない" not in payload
    assert "viewer_secret" not in payload


def test_no_reports_means_no_gh_call(tmp_path):
    gh = FakeGh()
    result = file_rows([row("こんにちは", category="chitchat")], gh, tmp_path)
    assert result["status"] == "no_reports" and not gh.calls


def test_corrupt_state_is_treated_as_empty(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "state.json").write_text("{not json", encoding="utf-8")
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert len(result["filed"]) == 1


# ---------------------------------------------------------------- wiring


def test_comment_path_files_after_diag_ingestion_and_is_enabled_by_default():
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "comment" / "comment.sh").read_text(encoding="utf-8")
    ingest = text.index('_ingest_stream_bug_reports_redacted "$classification_json"')
    call = text.index('_file_stream_bug_issues_from_classification "$classification_json"')
    assert ingest < call
    assert "COMMENT_BUG_ISSUE_ENABLED:-1" in text
    assert 'COMMENT_CLASSIFIER_BACKEND:-}" = "jev"' in text
    assert "COMMENT_BUG_ISSUE_TEXT_MODE:-none" in text
