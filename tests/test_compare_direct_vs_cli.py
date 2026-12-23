"""scripts/compare_direct_vs_cli.py: no network, no external CLI (run_prompt is mocked)."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import compare_direct_vs_cli as cmp  # noqa: E402
from docich import jiji_news_briefing as jiji  # noqa: E402
from docich.llm.contracts import DispatchResult  # noqa: E402

ISOLATION_KEYS = ("DOCICH_LLM_STATE_DIR", "AI_BACKOFF_DIR", "AI_FAIL_STREAK_DIR", "DOCICH_LLM_STATS_DIR")


# 放送で読み上げた本文（アーカイブの body）。スライドの中身はこれから組まれる。
_BODY = (
    "時事ニュースです。政府は重要政策を新たに発表しました。"
    "対象は全国の事業者で、来年度から段階的に始まります。"
    "予算規模は数千億円とされ、申請は春から受け付けが始まります。"
    "背景には、物価高で家計や事業者の負担が増えていることがあります。"
    "一方で、支援が一部の地域や業種に偏るという指摘も出ています。"
    "専門家は、制度の効果は手続きがどれだけ簡単になるかで変わると見ています。"
    "また、自治体ごとの上乗せ支援との重なりをどう整理するかも課題です。"
    "今後は、対象の範囲と申請の締め切りが正式に示される見通しです。"
    "国会の予算審議で、規模が維持されるかどうかも注目点になります。"
    "以上、時事ニュースでした。"
)


def _record(idx, minutes_ago):
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": f"id{idx}", "ts": ts, "headline": f"政府が重要政策{idx}を発表",
        "summary": f"政策{idx}の要点。", "grounding_excerpt": f"第一報の事実{idx}。制度背景{idx}。",
        "urls": [f"https://example.com/news/{idx}"], "source_mode": "headline", "body": _BODY,
    }


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "soren" / jiji.ARCHIVE_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    rows = [_record(idx, minutes_ago=idx * 10) for idx in range(1, 11)]
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return path


@pytest.fixture
def state_dir(tmp_path):
    """Stand-in for the production state_dir; the tool must never touch it."""
    path = tmp_path / "run-soren-live"
    path.mkdir()
    (path / jiji.COVERED_FILENAME).write_text(json.dumps({"covered_ids": ["id1"]}), encoding="utf-8")
    return path


def _args(archive, *extra):
    return cmp.build_parser().parse_args(["--archive-path", str(archive), *extra])


def _valid_output(records):
    return json.dumps({"slides": jiji.build_fallback_slides(records)}, ensure_ascii=False)


def test_dry_run_never_calls_run_prompt(archive, monkeypatch, capsys):
    def boom(*_a, **_k):
        raise AssertionError("run_prompt must not be called without --execute")

    monkeypatch.setattr(cmp, "run_prompt", boom)
    report = cmp.compare(corner="jiji_news", agents=list(cmp.DEFAULT_AGENTS), args=_args(archive), execute=False)
    assert report["dry_run"] is True
    assert report["results"] == []
    assert report["agents"] == list(cmp.DEFAULT_AGENTS)
    assert report["prompt"]["records"] == cmp.DEFAULT_MAX_RECORDS
    assert report["prompt"]["record_ids"][0] == "id1"  # newest first, like production
    assert report["prompt"]["chars"] > 0 and report["prompt"]["bytes"] >= report["prompt"]["chars"]

    assert cmp.main(["--archive-path", str(archive)]) == 0
    out = capsys.readouterr().out
    assert "dry-run" in out and "amd-api:DeepSeek-V4.1-Flash" in out


def test_execute_aggregates_each_agent_and_stays_isolated(archive, state_dir, monkeypatch):
    covered_before = (state_dir / jiji.COVERED_FILENAME).read_bytes()
    records = jiji.read_breaking_archive(archive)
    good = _valid_output(sorted(records, key=lambda r: r["ts_epoch"], reverse=True)[:5])
    bad_count = json.dumps({"slides": json.loads(good)["slides"][:2]}, ensure_ascii=False)
    replies = {
        cmp.DEFAULT_AGENTS[0]: DispatchResult(returncode=0, output=good, last_agent=cmp.DEFAULT_AGENTS[0]),
        cmp.DEFAULT_AGENTS[1]: DispatchResult(returncode=0, output=f"```json\n{bad_count}\n```"),
        # A one-stage chain always reports the chain-level "failed"; the stage's own
        # reason only reaches the (isolated) telemetry.
        cmp.DEFAULT_AGENTS[2]: DispatchResult(returncode=1, output=good[:200], failure_kind="failed"),
        cmp.DEFAULT_AGENTS[3]: DispatchResult(returncode=0, output="了解しました。" + good),
        cmp.DEFAULT_AGENTS[4]: DispatchResult(returncode=0, output=good, last_agent=cmp.DEFAULT_AGENTS[4]),
    }
    calls = []

    def fake_run_prompt(g, *, label, agents, prompt_text, timeout, timeout_sec, env):
        calls.append({"g": g, "label": label, "agents": agents, "timeout": timeout,
                      "timeout_sec": timeout_sec, "env": dict(env), "prompt": prompt_text})
        # A stray write into the isolated state dir must be cleaned up afterwards.
        Path(env["DOCICH_LLM_STATE_DIR"]).mkdir(parents=True, exist_ok=True)
        (Path(env["DOCICH_LLM_STATE_DIR"]) / "touched").write_text("x")
        if agents == cmp.DEFAULT_AGENTS[2]:
            stats = Path(env["DOCICH_LLM_STATS_DIR"])
            stats.mkdir(parents=True, exist_ok=True)
            rows = [{"event": "failure", "label": label, "agent": agents, "failure_kind": "truncated"},
                    {"event": "failure", "label": label, "agent": "", "failure_kind": "failed"}]
            (stats / "20261217.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return replies[agents]

    monkeypatch.setattr(cmp, "run_prompt", fake_run_prompt)
    report = cmp.compare(corner="jiji_news", agents=list(cmp.DEFAULT_AGENTS), args=_args(archive),
                         execute=True, base_env={"HOME": str(state_dir.parent)})

    assert [call["agents"] for call in calls] == list(cmp.DEFAULT_AGENTS)  # one at a time, in order
    for call in calls:
        assert call["label"] == "CORNER:jiji-news-briefing"
        assert (call["timeout"], call["timeout_sec"]) == (jiji.LLM_STAGE_TIMEOUT_S, jiji.LLM_TOTAL_TIMEOUT_S)
        assert call["env"]["DOCICH_ALLOW_REAL_AI"] == "1"
        assert call["env"]["AI_GENERATION_QUEUE_ENABLED"] == "0"
        roots = {Path(call["env"][key]).parent.parent for key in ISOLATION_KEYS}
        assert len(roots) == 1
        root = roots.pop()
        assert root.name.startswith("docich-compare-")
        assert state_dir not in (root, *root.parents)
        assert not root.exists()  # removed at the end
    assert calls[0]["prompt"] == jiji.build_llm_prompt(
        sorted(records, key=lambda r: (r["ts_epoch"], r["id"]), reverse=True)[:cmp.DEFAULT_MAX_RECORDS])

    rows = {row["agent"]: row for row in report["results"]}
    ok, invalid, truncated, prose, ember_ok = (rows[agent] for agent in cmp.DEFAULT_AGENTS)
    expected_count = len(json.loads(good)["slides"])
    assert 5 <= expected_count <= jiji.MAX_SLIDES
    assert (ok["json_ok"], ok["slides_valid"], ok["slide_count"], ok["failure_kind"]) == (True, True, expected_count, "")
    assert ok["total_speech_chars"] == sum(len(s["speech_text"]) for s in json.loads(good)["slides"])
    assert (invalid["json_ok"], invalid["slides_valid"], invalid["slide_count"]) == (True, False, 2)
    assert invalid["slides_error"] == "invalid slide count"
    assert ok["slides_error"] == "" and prose["slides_error"] == "" and truncated["slides_error"] == ""
    assert (truncated["returncode"], truncated["failure_kind"]) == (1, "truncated")
    assert (truncated["json_ok"], truncated["slides_valid"], truncated["slide_count"]) == (False, False, 0)
    assert truncated["output_chars"] == 200
    assert (prose["json_ok"], prose["slides_valid"], prose["slide_count"]) == (False, False, 0)
    assert (ember_ok["json_ok"], ember_ok["slides_valid"], ember_ok["slide_count"]) == (
        True, True, expected_count)

    # Production state is untouched: covered_ids unchanged, nothing new in state_dir.
    assert (state_dir / jiji.COVERED_FILENAME).read_bytes() == covered_before
    assert sorted(p.name for p in state_dir.iterdir()) == [jiji.COVERED_FILENAME]

    md = cmp.render_markdown(report, show_preview=True)
    assert "truncated" in md and json.loads(good)["slides"][0]["title"] in md


def test_execute_reports_dispatch_errors_without_their_message(archive, monkeypatch):
    def fake_run_prompt(*_a, **_k):
        raise RuntimeError("secret-ish detail must not leak")

    monkeypatch.setattr(cmp, "run_prompt", fake_run_prompt)
    report = cmp.compare(corner="jiji_news", agents=["amd-api:DeepSeek-V4.1-Flash"], args=_args(archive),
                         execute=True, base_env={})
    row = report["results"][0]
    assert row["failure_kind"] == "error:RuntimeError"
    assert "secret-ish" not in json.dumps(report, ensure_ascii=False)


def test_missing_records_is_an_error(tmp_path, capsys):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert cmp.main(["--archive-path", str(empty)]) == 2
    assert "速報レコードがありません" in capsys.readouterr().err


def test_isolated_env_does_not_mutate_process_environment(tmp_path):
    before = dict(os.environ)
    env = cmp.isolated_env({"KEEP": "1"}, tmp_path)
    assert env["KEEP"] == "1"
    assert all(env[key].startswith(str(tmp_path)) for key in ISOLATION_KEYS)
    assert dict(os.environ) == before


def test_each_agent_gets_its_own_isolated_dir_and_timeout_override(archive, monkeypatch):
    seen = []

    def fake_run_prompt(g, *, label, agents, prompt_text, timeout, timeout_sec, env):
        seen.append((agents, timeout, timeout_sec, env["DOCICH_LLM_STATS_DIR"]))
        return DispatchResult(returncode=1, failure_kind="failed")

    monkeypatch.setattr(cmp, "run_prompt", fake_run_prompt)
    args = _args(archive, "--timeout", "90")
    report = cmp.compare(corner="jiji_news", agents=["a1:m", "a2:m"], args=args, execute=True, base_env={})
    total = max(jiji.LLM_TOTAL_TIMEOUT_S, 100.0)
    assert [(a, t, ts) for a, t, ts, _ in seen] == [("a1:m", 90, total), ("a2:m", 90, total)]
    assert seen[0][3] != seen[1][3]
    assert (report["timeout"], report["timeout_sec"]) == (90, total)
    # No stage telemetry: fall back to the dispatch-level kind.
    assert [row["failure_kind"] for row in report["results"]] == ["failed", "failed"]


def test_timeout_flags_are_bounded(archive, capsys):
    assert cmp.main(["--archive-path", str(archive), "--timeout", "0"]) == 2
    assert cmp.main(["--archive-path", str(archive), "--timeout-sec", "999"]) == 2


def test_slides_error_names_the_broken_slide_field_without_its_text(archive):
    records = sorted(jiji.read_breaking_archive(archive), key=lambda r: r["ts_epoch"], reverse=True)[:5]
    slides = jiji.build_fallback_slides(records)
    secret_text = "x" * 91
    slides[2]["bullets"][0] = secret_text
    row = cmp._jiji_evaluate(json.dumps({"slides": slides}, ensure_ascii=False))
    assert (row["json_ok"], row["slides_valid"]) == (True, False)
    assert row["slides_error"] == "invalid slide fields (slide[2]: bullets item (empty or >90 chars))"
    assert secret_text not in row["slides_error"]

    slides = jiji.build_fallback_slides(records)
    slides[1]["speech_text"] = "y" * 801
    row = cmp._jiji_evaluate(json.dumps({"slides": slides}, ensure_ascii=False))
    assert row["slides_error"] == "invalid slide fields (slide[1]: speech_text (empty or >800 chars))"

    slides = jiji.build_fallback_slides(records)
    slides[0]["kind"] = "deep_dive"
    row = cmp._jiji_evaluate(json.dumps({"slides": slides}, ensure_ascii=False))
    assert row["slides_error"] == "invalid slide structure"
