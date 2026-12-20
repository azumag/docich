from __future__ import annotations

import json
from pathlib import Path
import pytest

from docich import jiji_news_briefing as briefing


def _record(idx, *, ts="2026-12-10T03:00:00Z", headline=None, summary=None, mode="headline"):
    return {
        "id": f"id{idx}",
        "ts": ts,
        "headline": headline or f"政府が重要政策{idx}を発表",
        "summary": summary if summary is not None else f"政策{idx}の要点。影響範囲は確認中。",
        "grounding_excerpt": f"第一報の事実{idx}。制度背景{idx}。今後の発表が焦点。",
        "urls": [f"https://example.com/news/{idx}", "https://example.com/news/shared"] if idx == 1 else [f"https://example.com/news/{idx}"],
        "source_mode": mode,
    }


def _write_archive(root: Path, records):
    path = root / briefing.ARCHIVE_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    return path


def test_read_archive_skips_broken_lines_and_old_records(tmp_path):
    now = 1796875200.0
    rows = [_record(1), {"broken": True}, _record(2, ts="2026-12-08T03:00:00Z")]
    path = _write_archive(tmp_path, rows)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("not-json\n")

    records = briefing.read_breaking_archive(path, now=now)

    assert [row["id"] for row in records] == ["id1"]


def test_generate_briefing_excludes_covered_ids_and_marks_new_ids(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    records = [_record(1), _record(2), _record(3, mode="self_search")]
    _write_archive(root, records)
    briefing.save_covered_ids(state, ["id1"])

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
    )

    assert payload["ok"] is True
    assert payload["generation_source"] == "fallback"
    assert payload["archive_ids"] == ["id3", "id2"]
    assert 5 <= len(payload["slides"]) <= 7
    assert payload["slides"][0]["kind"] == "digest"
    assert payload["slides"][-1]["kind"] == "closing"
    assert {slide["kind"] for slide in payload["slides"]} == {"digest", "deep_dive", "closing"}
    assert all(3 <= len(slide["bullets"]) <= 4 for slide in payload["slides"])
    assert all(slide["speech_text"] for slide in payload["slides"])
    assert briefing.load_covered_ids(state) == {"id1", "id2", "id3"}


def test_generate_briefing_fails_closed_when_only_covered_or_empty(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])
    briefing.save_covered_ids(state, ["id1"])

    covered = briefing.generate_briefing(soren_root=root, state_dir=state, clock=lambda: 1796875200.0)
    missing = briefing.generate_briefing(soren_root=tmp_path / "empty", state_dir=state, clock=lambda: 1796875200.0)

    assert covered == {"ok": False, "reason": "no-uncovered-breaking-news", "archive_path": str(root / briefing.ARCHIVE_RELATIVE_PATH)}
    assert missing["ok"] is False
    assert missing["reason"] == "no-uncovered-breaking-news"


def test_window_seconds_can_be_adjusted_by_environment(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    records = [
        _record(1, ts="2026-12-10T03:30:00Z"),
        _record(2, ts="2026-12-10T02:00:00Z"),
    ]
    _write_archive(root, records)

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        env={"DOCICH_JIJI_NEWS_WINDOW_SECONDS": "3600"}, mark_covered=False,
    )

    assert payload["window_seconds"] == 3600
    assert payload["archive_ids"] == ["id1"]


def test_llm_invalid_output_falls_back_and_valid_output_is_used(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1), _record(2)])

    invalid = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda prompt, agents, env: "not json",
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )
    assert invalid["generation_source"] == "fallback"
    assert invalid["slides"][0]["title"] == "時事ニュースまとめ"

    fallback_slides = briefing.build_fallback_slides([_record(1)])
    valid_output = json.dumps({"slides": fallback_slides}, ensure_ascii=False)
    valid = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda prompt, agents, env: valid_output,
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )
    assert valid["generation_source"] == "ai"
    assert len(valid["slides"]) == len(fallback_slides)


def test_llm_runner_is_not_called_without_real_ai_gate(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])
    calls = []

    def runner(prompt, agents, env):
        calls.append((prompt, agents, env))
        return "{}"

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=runner, env={}, mark_covered=False,
    )

    assert calls == []
    assert payload["generation_source"] == "fallback"


def test_validate_payload_rejects_bad_shape():
    with pytest.raises(briefing.JijiNewsBriefingError):
        briefing.validate_briefing_payload({"ok": True, "slides": []})
    with pytest.raises(briefing.JijiNewsBriefingError):
        briefing.build_fallback_slides([])


def test_only_displayed_digest_ids_are_marked_covered(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    records = [_record(i, ts=f"2026-12-10T03:{i:02d}:00Z") for i in range(1, 8)]
    _write_archive(root, records)

    payload = briefing.generate_briefing(soren_root=root, state_dir=state, clock=lambda: 1796875200.0)

    assert len(payload["archive_ids"]) == briefing.MAX_DIGEST_ITEMS
    assert briefing.load_covered_ids(state) == set(payload["archive_ids"])
    assert "id1" not in briefing.load_covered_ids(state)
    assert "id2" not in briefing.load_covered_ids(state)


def test_dispatch_result_like_runner_output_is_accepted(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])
    slides = briefing.build_fallback_slides([_record(1)])
    result = type("Result", (), {"output": json.dumps({"slides": slides}, ensure_ascii=False)})()

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: result,
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )

    assert payload["generation_source"] == "ai"


def test_material_hook_failure_does_not_break_fallback(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])

    def broken(*_args, **_kwargs):
        raise RuntimeError("network unavailable")

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: "not json",
        env={"DOCICH_ALLOW_REAL_AI": "1"}, material_collector=broken,
        mark_covered=False,
    )

    assert payload["ok"] is True
    assert payload["generation_source"] == "fallback"


def test_material_hook_is_not_called_without_real_ai_gate(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])
    calls = []

    def collector(*_args, **_kwargs):
        calls.append(True)
        return None

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: "not json",
        env={}, material_collector=collector, mark_covered=False,
    )

    assert calls == []
    assert payload["generation_source"] == "fallback"


def _generate_with_output(tmp_path, output):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    _write_archive(root, [_record(1), _record(2)])
    return briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: output,
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )


def test_llm_output_with_prose_logs_or_errors_is_not_adopted(tmp_path):
    valid_output = json.dumps({"slides": briefing.build_fallback_slides([_record(1)])}, ensure_ascii=False)
    contaminated = [
        "了解しました。以下がJSONです。\n```json\n" + valid_output + "\n```",
        "Thinking: inspect the archive first\n" + valid_output,
        valid_output + "\nTraceback (most recent call last): boom",
        "```json\n" + valid_output + "\n```\nadditional notes",
        "```json\n{broken:",
    ]
    for output in contaminated:
        payload = _generate_with_output(tmp_path, output)
        assert payload["generation_source"] == "fallback"
        assert all("了解しました" not in slide["speech_text"] for slide in payload["slides"])
        assert all("Thinking" not in slide["speech_text"] for slide in payload["slides"])
        assert all("Traceback" not in slide["speech_text"] for slide in payload["slides"])


def test_exact_fenced_llm_json_is_still_accepted(tmp_path):
    valid_output = "```json\n" + json.dumps(
        {"slides": briefing.build_fallback_slides([_record(1)])}, ensure_ascii=False,
    ) + "\n```"

    payload = _generate_with_output(tmp_path, valid_output)

    assert payload["generation_source"] == "ai"


def test_sanitize_speech_text_removes_urls_markdown_references_and_labels():
    dirty = "RADIO: **太字** [表示名](https://example.com/a) https://example.com/b [1] 政府が重要政策を発表しました。"

    clean = briefing.sanitize_speech_text(dirty)

    assert clean == "太字 表示名 政府が重要政策を発表しました。"


def test_validate_slides_discards_json_or_meta_speech_for_safe_slide_fallback():
    slides = json.loads(json.dumps(briefing.build_fallback_slides([_record(1)]), ensure_ascii=False))
    slides[0]["speech_text"] = '{"key": "val"}'
    slides[1]["speech_text"] = "了解しました。以下がJSONです。"

    validated = briefing.validate_slides(slides)

    assert "key" not in validated[0]["speech_text"]
    assert "val" not in validated[0]["speech_text"]
    assert "了解しました" not in validated[1]["speech_text"]
    assert validated[0]["speech_text"].startswith("時事ニュースまとめ")
    assert "事実の整理" in validated[1]["speech_text"]


def test_validate_slides_sanitizes_markup_and_urls_before_speech():
    slides = json.loads(json.dumps(briefing.build_fallback_slides([_record(1)]), ensure_ascii=False))
    slides[0]["speech_text"] = (
        "RADIO: **速報** [詳細](https://example.com/detail) https://example.com/source [1] "
        "政府が重要政策を発表しました。"
    )

    validated = briefing.validate_slides(slides)
    speech = validated[0]["speech_text"]

    assert "http" not in speech
    assert "**" not in speech
    assert "[1]" not in speech
    assert "RADIO:" not in speech
    assert "政府が重要政策" in speech or "時事ニュースまとめ" in speech


def test_archive_excerpt_urls_and_markup_do_not_reach_fallback_speech():
    record = _record(1)
    record["grounding_excerpt"] = "第一報 https://example.com/raw **強調** [1]。制度背景。今後の発表が焦点。"

    slides = briefing.build_fallback_slides([record])

    assert all("http" not in slide["speech_text"] for slide in slides)
    assert all("**" not in slide["speech_text"] for slide in slides)
    assert all("[1]" not in slide["speech_text"] for slide in slides)


def test_multi_query_multi_domain_research_is_integrated_into_llm_context(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    records = [_record(1), _record(2)]
    _write_archive(root, records)
    calls = []
    prompts = []

    def collector(queries, **_kwargs):
        calls.append(list(queries))
        index = len(calls)
        return {
            "status": "ok",
            "queries_used": list(queries),
            "items": [
                {"url": f"https://a{index}.example.com/1", "excerpt": "事実経緯と公式発表の数値。"},
                {"url": f"https://news.a{index}.example.com/2", "excerpt": "同一ドメインの重複補足。"},
                {"url": f"https://b{index}.example.org/1", "excerpt": "背景構造と関係者の論点。"},
                {"url": f"https://c{index}.example.net/1", "excerpt": "今後のスケジュールと影響。"},
            ],
        }

    def runner(prompt, *_args):
        prompts.append(prompt)
        return json.dumps({"slides": briefing.build_fallback_slides(records)}, ensure_ascii=False)

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=runner, material_collector=collector,
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )

    assert len(calls) == 2
    assert all(len(queries) == 3 for queries in calls)
    assert all("事実 経緯 公式発表 数値" in queries[0] for queries in calls)
    assert all("背景 原因 構造 論点" in queries[1] for queries in calls)
    assert all("影響 今後 スケジュール" in queries[2] for queries in calls)
    assert payload["research"]["status"] == "ok"
    assert payload["research"]["source_count"] == 6
    assert payload["research"]["domain_count"] == 3
    assert payload["research"]["query_count"] == 6
    assert all(row["source_count"] == 3 and row["domain_count"] == 3 for row in payload["research"]["topics"])
    assert "複数ソース統合リサーチJSON" in prompts[0]
    assert "事実経緯と公式発表の数値" in prompts[0]
    assert "背景構造と関係者の論点" in prompts[0]
    research_json = prompts[0].split("複数ソース統合リサーチJSON: ", 1)[1]
    assert "https://" not in research_json
    assert "example.com" not in research_json


def test_media_names_urls_and_attribution_are_removed_from_all_slide_text(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    records = [_record(1), _record(2)]
    _write_archive(root, records)
    slides = json.loads(json.dumps(briefing.build_fallback_slides(records), ensure_ascii=False))
    slides[0]["title"] = "読売新聞によると重要政策"
    slides[0]["bullets"] = [
        "NHKが報じました。政府が重要政策を発表",
        "【共同通信】制度背景を整理",
        "Yahoo!ニュース https://example.com/raw example.com",
    ]
    slides[0]["highlight"] = "（朝日新聞）今後のスケジュールが焦点"
    slides[0]["speech_text"] = "読売新聞によると、政府が重要政策を発表しました。https://example.com/source"
    output = json.dumps({"slides": slides}, ensure_ascii=False)

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: output,
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )

    forbidden = (
        "読売新聞", "朝日新聞", "毎日新聞", "日本経済新聞", "日経", "産経新聞", "NHK",
        "共同通信", "時事通信", "Yahoo!ニュース", "https://", "example.com", "によると", "報じました",
    )
    for slide in payload["slides"]:
        visible = "\n".join([slide["title"], slide["highlight"], slide["speech_text"], *slide["bullets"]])
        assert all(term not in visible for term in forbidden)
    assert payload["slides"][0]["title"] == "重要政策"
    assert "政府が重要政策を発表" in payload["slides"][0]["bullets"][0]


def test_research_failure_is_structured_and_archive_fallback_stays_safe(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1), _record(2)])

    def broken(*_args, **_kwargs):
        raise RuntimeError("network unavailable")

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: "not json",
        env={"DOCICH_ALLOW_REAL_AI": "1"}, material_collector=broken,
        mark_covered=False,
    )

    assert payload["generation_source"] == "fallback"
    assert payload["research"]["status"] == "unavailable"
    assert payload["research"]["source_count"] == 0
    assert payload["research"]["fallback_reason"] == "collector_error"


def test_llm_output_valid_accepts_only_a_whole_valid_slide_json():
    good = json.dumps({"slides": briefing.build_fallback_slides([_record(1), _record(2)])}, ensure_ascii=False)
    short = json.dumps({"slides": json.loads(good)["slides"][:4]}, ensure_ascii=False)
    assert briefing.llm_output_valid(good) is True
    assert briefing.llm_output_valid(f"```json\n{good}\n```") is True
    assert briefing.llm_output_valid(short) is False  # 4 slides: the next stage must be tried
    assert briefing.llm_output_valid("了解しました。" + good) is False
    assert briefing.llm_output_valid("") is False


def test_prompt_states_the_slide_count_explicitly():
    assert "slidesは必ず5〜7枚（4枚以下は不可）" in briefing.build_llm_prompt([_record(1)])


def test_production_dispatch_passes_the_validator_and_long_budgets(tmp_path, monkeypatch):
    from docich import ai_generate
    from docich.llm.contracts import DispatchResult

    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1), _record(2)])
    good = json.dumps({"slides": briefing.build_fallback_slides([_record(1)])}, ensure_ascii=False)
    seen = {}

    def fake_run_prompt(g, **kwargs):
        seen.update(kwargs)
        return DispatchResult(0, output=good, last_agent="amd-api:DeepSeek-V4.1-Flash")

    monkeypatch.setattr(ai_generate, "run_prompt", fake_run_prompt)
    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="amd-api:DeepSeek-V4.1-Flash", env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )
    assert payload["generation_source"] == "ai"
    assert payload["generation_model"] == "amd-api:DeepSeek-V4.1-Flash"
    assert seen["label"] == "CORNER:jiji-news-briefing"
    assert (seen["timeout"], seen["timeout_sec"]) == (briefing.LLM_STAGE_TIMEOUT_S, briefing.LLM_TOTAL_TIMEOUT_S)
    assert seen["direct_chain_budget_sec"] == briefing.LLM_TOTAL_TIMEOUT_S
    assert seen["validator"] is briefing.llm_output_valid
    # One stage may use the generation ceiling; the chain fits three of them at most.
    assert briefing.LLM_STAGE_TIMEOUT_S <= 120 and briefing.LLM_TOTAL_TIMEOUT_S <= 360


def test_invalid_ai_output_does_not_attribute_fallback_slides_to_the_model(tmp_path, monkeypatch):
    from docich.llm.contracts import DispatchResult

    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])

    monkeypatch.setattr(
        "docich.ai_generate.run_prompt",
        lambda *_args, **_kwargs: DispatchResult(
            0, output="not json", last_agent="amd-api:DeepSeek-V4.1-Flash"),
    )
    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="amd-api:DeepSeek-V4.1-Flash", env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
    )

    assert payload["generation_source"] == "fallback"
    assert "generation_model" not in payload


def test_llm_chain_is_skipped_when_cancelled_or_deadline_expired(tmp_path):
    import threading
    import time as time_module

    for use_cancel in (True, False):
        root = tmp_path / ("soren-cancel" if use_cancel else "soren-expired")
        state = tmp_path / ("state-cancel" if use_cancel else "state-expired")
        state.mkdir()
        _write_archive(root, [_record(1)])
        calls = []

        def runner(prompt, agents, env):
            calls.append(1)
            return "{}"

        cancel = threading.Event()
        if use_cancel:
            cancel.set()
        deadline = time_module.monotonic() + 60 if use_cancel else time_module.monotonic() - 1
        payload = briefing.generate_briefing(
            soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
            script_agents="fixture", llm_runner=runner,
            env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
            deadline=deadline, cancel=cancel,
        )
        # The payload itself is still produced (fallback): the caller's own
        # post-generation cancel check decides whether it is written.  What
        # must not happen is spending the paid chain on a doomed payload.
        assert payload["ok"] is True
        assert payload["generation_source"] == "fallback"
        assert calls == []


def test_llm_chain_still_runs_with_live_deadline_and_unset_cancel(tmp_path):
    import threading
    import time as time_module

    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])
    calls = []
    fallback_slides = briefing.build_fallback_slides([_record(1)])
    valid_output = json.dumps({"slides": fallback_slides}, ensure_ascii=False)

    def runner(prompt, agents, env):
        calls.append(1)
        return valid_output

    payload = briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=runner,
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
        deadline=time_module.monotonic() + 60, cancel=threading.Event(),
    )
    assert payload["generation_source"] == "ai"
    assert len(calls) == 1


def test_run_prompt_receives_shrunken_budget_and_cancel_predicate(tmp_path, monkeypatch):
    import threading
    import time as time_module

    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_record(1)])
    captured = {}

    class _Result:
        returncode = 1
        output = ""

    def fake_run_prompt(_g, **kwargs):
        captured.update(kwargs)
        return _Result()

    monkeypatch.setattr("docich.ai_generate.run_prompt", fake_run_prompt)
    cancel = threading.Event()
    deadline = time_module.monotonic() + 30

    briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture",
        env={"DOCICH_ALLOW_REAL_AI": "1"}, mark_covered=False,
        deadline=deadline, cancel=cancel,
    )

    # The chain budget must be clamped to the coordinator's remaining window
    # instead of the full 300 s lane budget (#7293).
    assert 0 < captured["timeout_sec"] <= 30
    assert captured["direct_chain_budget_sec"] == captured["timeout_sec"]
    assert callable(captured["cancelled"])
    assert captured["cancelled"]() is False
    cancel.set()
    assert captured["cancelled"]() is True
