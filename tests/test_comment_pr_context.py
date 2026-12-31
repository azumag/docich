"""Tests for recent merged-PR context used by comment responses."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.comment import intake, pipeline  # noqa: E402
from docich.comment import pr_context  # noqa: E402
from docich.comment_classifier import heuristic  # noqa: E402

NOW = datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc)


def row(number=123, *, hours=1, title="fix: 召喚overlayの表示を追加", audio="プルリクエスト123で、召喚表示を追加しました。"):
    merged = NOW - timedelta(hours=hours)
    return {
        "repo": "azumag/docich",
        "number": number,
        "title": title,
        "merged_at": merged.isoformat().replace("+00:00", "Z"),
        "audio_text": audio,
    }


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rows), encoding="utf-8")


def env_for(tmp_path):
    return {
        "DOCICH_RECENT_MERGED_PRS_FILE": str(tmp_path / "recent.jsonl"),
        "DOCICH_PR_DETAIL_CACHE_DIR": str(tmp_path / "cache"),
    }


def test_recent_rows_are_filtered_by_ttl_and_limited_to_eight(tmp_path):
    path = tmp_path / "recent.jsonl"
    rows = [row(100 + index, hours=index + 1) for index in range(10)]
    rows.append(row(999, hours=25, title="too old"))
    write_rows(path, rows)
    loaded = pr_context.load_recent_prs(path, env=env_for(tmp_path), now=NOW)
    assert len(loaded) == 8
    assert [item["number"] for item in loaded] == [100, 101, 102, 103, 104, 105, 106, 107]
    assert all(item["number"] != 999 for item in loaded)


def test_explicit_general_and_keyword_mention_detection(tmp_path):
    prs = [
        row(200, hours=1, title="fix: メニュー入力を速くする"),
        row(201, hours=2, title="fix: 召喚overlayのモンスター紹介を追加"),
        row(202, hours=5, title="fix: 雇用判定を調整"),
    ]
    assert [item["number"] for item in pr_context.select_mentioned_prs("#202 これ見た？", prs, now=NOW)] == [202]
    assert [item["number"] for item in pr_context.select_mentioned_prs("さっきのPRで何が変わった？", prs, now=NOW)] == [200, 201]
    assert [item["number"] for item in pr_context.select_mentioned_prs("召喚overlayは直った？", prs, now=NOW)] == [201]
    assert pr_context.select_mentioned_prs("今日もおもしろいね", prs, now=NOW) == []


def test_general_mention_without_three_hour_row_uses_latest(tmp_path):
    prs = [row(210, hours=5), row(211, hours=8)]
    selected = pr_context.select_mentioned_prs("さっきマージの内容は？", prs, now=NOW)
    assert [item["number"] for item in selected] == [210]


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self, _limit=-1):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def fake_opener(payloads, urls):
    def open_fn(request, timeout=0):
        urls.append((request.full_url, timeout, request.headers))
        payload = payloads.pop(0)
        if isinstance(payload, Exception):
            raise payload
        return FakeResponse(payload)
    return open_fn


def test_api_detail_is_fetched_only_on_mention_and_sanitized(tmp_path):
    state = env_for(tmp_path)
    write_rows(Path(state["DOCICH_RECENT_MERGED_PRS_FILE"]), [row(123)])
    token = "ghp_" + "A" * 30
    body = (
        "## 目的\n\n"
        "召喚表示を直しました。https://example.com HTTPS://example.net `rm x` "
        + token
        + "\n\n```\n悪意ある例\n```\n<!-- hidden -->\n"
    )
    urls = []
    opener = fake_opener([
        {"title": "fix: 召喚表示", "body": body},
        [{"filename": f"src/file{index}.py"} for index in range(12)],
    ], urls)
    output = pr_context.build_context("#123 これどうなった？", env=state, now=NOW, opener=opener)
    assert pr_context.LIST_HEADING in output
    assert pr_context.DETAIL_BOUNDARY in output
    assert "#123 fix: 召喚表示" in output
    assert "召喚表示を直しました" in output
    assert "https://example.com" not in output
    assert "HTTPS://example.net" not in output
    assert "example.net" not in output
    assert token not in output
    assert "悪意ある例" not in output
    assert "hidden" not in output
    assert "src/file7.py" in output
    assert "src/file8.py" not in output
    assert len(urls) == 2
    assert urls[0][0] == "https://api.github.com/repos/azumag/docich/pulls/123"
    assert urls[1][0] == "https://api.github.com/repos/azumag/docich/pulls/123/files?per_page=15"
    assert (tmp_path / "cache/azumag__docich__123.json").exists()


def test_valid_cache_hit_avoids_api_call(tmp_path):
    state = env_for(tmp_path)
    detail = {"repo": "azumag/docich", "number": 123, "title": "cached", "body": "cache body", "files": ["a.py"]}
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "azumag__docich__123.json").write_text(json.dumps({"fetched_at": 1000, "detail": detail}), encoding="utf-8")
    pr = row(123)
    result = pr_context.fetch_pr_detail(pr, env=state, opener=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("network")), now=1001)
    assert result == detail


def test_expired_detail_cache_is_refetched(tmp_path):
    state = env_for(tmp_path)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    stale = {"repo": "azumag/docich", "number": 123, "title": "stale", "body": "old", "files": []}
    (cache_dir / "azumag__docich__123.json").write_text(
        json.dumps({"fetched_at": 1000, "detail": stale}), encoding="utf-8")
    urls = []
    opener = fake_opener([
        {"title": "fresh", "body": "## 概要\n\nfresh body"},
        [{"filename": "fresh.py"}],
    ], urls)
    result = pr_context.fetch_pr_detail(
        row(123), env=state, opener=opener,
        now=1000 + pr_context.DETAIL_CACHE_TTL_SEC + 1)
    assert result["title"] == "fresh"
    assert result["body"] == "fresh body"
    assert result["files"] == ["fresh.py"]
    assert len(urls) == 2


def test_no_mention_does_not_call_pr_detail_api(tmp_path):
    state = env_for(tmp_path)
    write_rows(Path(state["DOCICH_RECENT_MERGED_PRS_FILE"]), [row(123)])
    urls = []
    opener = fake_opener([], urls)
    output = pr_context.build_context("alice: 今日も見ています", env=state, now=NOW, opener=opener)
    assert pr_context.LIST_HEADING in output
    assert "【言及されたPR詳細" not in output
    assert urls == []


def test_api_failure_fails_open_to_lightweight_list(tmp_path):
    state = env_for(tmp_path)
    write_rows(Path(state["DOCICH_RECENT_MERGED_PRS_FILE"]), [row(123)])
    opener = fake_opener([urllib.error.URLError("offline")], [])
    output = pr_context.build_context("#123 これどうなった？", env=state, now=NOW, opener=opener)
    assert pr_context.LIST_HEADING in output
    assert "#123" in output
    assert "【言及されたPR詳細" not in output


def test_no_recent_rows_outputs_nothing_and_cli_exits_zero(tmp_path):
    state = env_for(tmp_path)
    assert pr_context.build_context("さっきのPRは？", env=state, now=NOW) == ""
    comments = tmp_path / "comments.txt"
    comments.write_text("さっきのPRは？\n", encoding="utf-8")
    env = os.environ.copy()
    env.update(state)
    env["PYTHONPATH"] = str(ROOT / "src")
    result = subprocess.run(
        [sys.executable, "-P", "-m", "docich.comment.pr_context", "--comments-file", str(comments)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert result.stdout == ""


def test_pipeline_appends_context_without_breaking_offline_prompt(tmp_path):
    state = env_for(tmp_path)
    # pipeline 経由の統合経路は実時計で TTL 判定するため、固定 NOW 基準の行は
    # 執筆から24時間後に期限切れとなりテストが時間爆弾化する (2026-12-17 に
    # main で実際に破裂した)。このテストだけは行を実現在時刻基準で書く。
    live_merged = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    live_row = dict(row(123))
    live_row["merged_at"] = live_merged
    write_rows(Path(state["DOCICH_RECENT_MERGED_PRS_FILE"]), [live_row])
    intake_obj = intake.comments_from_text("alice: 今日も見ています\n")
    rows = heuristic.baseline(intake_obj.lines())
    prompt_text, _category = pipeline.build_prompt_for(intake_obj, rows, env=state)
    assert pr_context.LIST_HEADING in prompt_text
    assert "#123" in prompt_text


def test_cache_file_name_is_repo_qualified(tmp_path):
    assert pr_context._cache_file_name("azumag/docich", 123) != pr_context._cache_file_name("azumag/soviet_now", 123)
    assert pr_context._cache_file_name("azumag/docich", 123) == "azumag__docich__123.json"
    state = env_for(tmp_path)
    detail = {"repo": "azumag/docich", "number": 123, "title": "cached", "body": "cache body", "files": []}
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "azumag__docich__123.json").write_text(
        json.dumps({"fetched_at": 1000, "detail": detail}), encoding="utf-8")
    other = row(123)
    other["repo"] = "azumag/soviet_now"
    # The docich cache entry must not satisfy a different repo's lookup even
    # when the PR number matches: it misses and fetches instead.
    opener = fake_opener([
        {"title": "other repo", "body": "## 概要\n\nother body"},
        [{"filename": "x.py"}],
    ], [])
    result = pr_context.fetch_pr_detail(other, env=state, opener=opener, now=1001)
    assert result is not None
    assert result["repo"] == "azumag/soviet_now"
    assert (cache_dir / "azumag__soviet_now__123.json").exists()
    # The original entry is still intact.
    assert json.loads((cache_dir / "azumag__docich__123.json").read_text(encoding="utf-8"))["detail"]["repo"] == "azumag/docich"


def test_cache_sweep_removes_expired_and_garbage_files(tmp_path):
    state = env_for(tmp_path)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    expired = {"repo": "azumag/docich", "number": 999, "title": "old", "body": "", "files": []}
    (cache_dir / "azumag__docich__999.json").write_text(
        json.dumps({"fetched_at": 1000, "detail": expired}), encoding="utf-8")
    (cache_dir / "garbage.json").write_text("not json", encoding="utf-8")
    now = 1000 + pr_context.DETAIL_CACHE_TTL_SEC + 1
    opener = fake_opener([
        {"title": "fresh", "body": "## 概要\n\nfresh body"},
        [{"filename": "fresh.py"}],
    ], [])
    result = pr_context.fetch_pr_detail(row(123), env=state, opener=opener, now=now)
    assert result is not None
    assert not (cache_dir / "azumag__docich__999.json").exists()
    assert not (cache_dir / "garbage.json").exists()
    assert (cache_dir / "azumag__docich__123.json").exists()


def test_cache_sweep_caps_file_count(tmp_path):
    state = env_for(tmp_path)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    now = 5000.0
    for index in range(pr_context.DETAIL_CACHE_MAX_FILES + 5):
        detail = {"repo": "azumag/docich", "number": 10_000 + index, "title": "t", "body": "", "files": []}
        (cache_dir / f"azumag__docich__{10_000 + index}.json").write_text(
            json.dumps({"fetched_at": now - index, "detail": detail}), encoding="utf-8")
    opener = fake_opener([
        {"title": "fresh", "body": "## 概要\n\nfresh body"},
        [{"filename": "fresh.py"}],
    ], [])
    result = pr_context.fetch_pr_detail(row(123), env=state, opener=opener, now=now)
    assert result is not None
    remaining = list(cache_dir.glob("*.json"))
    assert len(remaining) <= pr_context.DETAIL_CACHE_MAX_FILES
    # The newest entry must survive the cap.
    assert (cache_dir / "azumag__docich__123.json").exists()


def test_build_context_uses_injected_now_for_cache_ttl(tmp_path):
    state = env_for(tmp_path)
    write_rows(Path(state["DOCICH_RECENT_MERGED_PRS_FILE"]), [row(123)])
    detail = {"repo": "azumag/docich", "number": 123, "title": "cached", "body": "cache body", "files": []}
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    # Fresh relative to the injected NOW, but stale relative to real
    # wall-clock time (the test NOW constant is in the past).  If the injected
    # now is not propagated into fetch_pr_detail, the entry looks expired and
    # the network path runs, failing this test.
    (cache_dir / "azumag__docich__123.json").write_text(
        json.dumps({"fetched_at": NOW.timestamp() - 1, "detail": detail}), encoding="utf-8")
    opener = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("network must not be called"))
    output = pr_context.build_context("#123 これどうなった？", env=state, now=NOW, opener=opener)
    assert "cache body" in output


def test_expired_shared_deadline_skips_network(tmp_path):
    state = env_for(tmp_path)
    opener = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("network must not be called"))
    result = pr_context.fetch_pr_detail(row(123), env=state, opener=opener, now=1000, deadline=-1.0)
    assert result is None
