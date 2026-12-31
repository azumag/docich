from __future__ import annotations

import json
from pathlib import Path
import pytest

from docich import jiji_news_briefing as briefing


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


def _record(idx, *, ts="2026-12-10T03:00:00Z", headline=None, summary=None, mode="headline", body=_BODY):
    return {
        "id": f"id{idx}",
        "ts": ts,
        "headline": headline or f"政府が重要政策{idx}を発表",
        "summary": summary if summary is not None else f"政策{idx}の要点。影響範囲は確認中。",
        "grounding_excerpt": f"第一報の事実{idx}。制度背景{idx}。今後の発表が焦点。",
        "urls": [f"https://example.com/news/{idx}", "https://example.com/news/shared"] if idx == 1 else [f"https://example.com/news/{idx}"],
        "source_mode": mode,
        "body": body,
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
    assert "ニュースの要点" in validated[1]["speech_text"]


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
    # 読み上げ本文の無い古い記録は調査メモの文を使う。その経路でも装飾・URLは出さない。
    record = _record(1, body="")
    record["grounding_excerpt"] = "第一報 https://example.com/raw **強調** [1]。制度背景を整理します。今後の発表が焦点です。"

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
        "今後の見通しを整理",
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


# ---- 日本語表示・中身のあるフォールバック（時事ニュースコーナー改善） -------------------

_ENGLISH_WORD = __import__("re").compile(r"[A-Za-z]{4,}")
_FILLER = (
    "（検索結果なし）", "速報時点の公開情報を優先して整理します", "未確認の憶測は除外し",
    "速報値は暫定情報として扱い", "公開情報の確認できた範囲で整理します", "関係機関や当事者の次の発表",
    "Query:", "URL:",
)


def _visible(slide):
    return "\n".join([slide["badge"], slide["title"], slide["topic"], slide["highlight"],
                      slide["speech_text"], *slide["bullets"]])


def _english_record(idx, **kwargs):
    return _record(
        idx,
        headline="Regional factory index slips in December as export orders cool - Example Wire",
        summary="アメリカ,製造業景況指数,輸出受注,ロイター,景気 / 輸出の冷え込みで製造業の景況感が12月に悪化",
        **kwargs,
    )


def test_english_headline_is_replaced_by_the_japanese_gist_everywhere():
    slides = briefing.build_fallback_slides([_english_record(1), _english_record(2)])

    for slide in slides:
        assert not _ENGLISH_WORD.search(_visible(slide)), slide
        assert "Example Wire" not in _visible(slide)
    assert any("輸出の冷え込みで製造業の景況感が12月に悪化" in slide["title"] for slide in slides)
    assert slides[0]["bullets"][0].startswith("輸出の冷え込みで製造業の景況感が12月に悪化")


def test_japanese_title_drops_outlet_suffix_and_leftover_separators():
    record = _record(
        1, headline="新型探査機の回収に成功、宇宙開発が前進 - 日本経済新聞",
        summary="探査機,回収,日本経済新聞 / 探査機回収と宇宙開発の前進",
    )
    tv = _record(
        2, headline="市長 市民ホールの売却を表明（EXAMPLE NEWS Powered by EXMP） - Yahoo!ニュース",
        summary="市長,市民ホール / 市民ホール売却と手続きの透明性を論じました",
    )

    slides = briefing.build_fallback_slides([record, tv])
    visible = "\n".join(_visible(slide) for slide in slides)

    assert "新型探査機の回収に成功、宇宙開発が前進" in visible
    assert "市長 市民ホールの売却を表明" in visible
    for leftover in ("日本経済新聞", "Yahoo", "EXAMPLE", "EXMP", "前進 -", "前進 ー"):
        assert leftover not in visible
    assert briefing.sanitize_news_text("探査機の回収に成功 - 日本経済新聞") == "探査機の回収に成功"


def test_untranslatable_headline_without_gist_never_shows_the_english_text():
    record = _record(1, headline="Probe lands softly on far side of the moon - Example Times",
                     summary="探査機,月面,着陸", body="")

    slides = briefing.build_fallback_slides([record])

    assert any("探査機・月面・着陸をめぐる動き" in slide["title"] for slide in slides)
    assert not any(_ENGLISH_WORD.search(_visible(slide)) for slide in slides)


def test_fallback_uses_the_played_narration_not_filler():
    slides = briefing.build_fallback_slides([_record(1)])

    deep = [slide for slide in slides if slide["kind"] == "deep_dive"]
    assert [slide["badge"] for slide in deep] == ["ニュースの要点", "詳細と背景", "見方・論点"]
    assert "政府は重要政策を新たに発表しました" in deep[0]["bullets"][0]
    assert any("物価高で家計や事業者の負担が増えている" in bullet for bullet in deep[1]["bullets"])
    assert any("申請の締め切りが正式に示される見通し" in bullet for bullet in deep[2]["bullets"])
    # 読み上げは本文の文をそのまま使い、番組の定型の挨拶・締めは載せない。
    assert "予算規模は数千億円とされ" in deep[0]["speech_text"]
    assert all("時事ニュースです" not in slide["bullets"][0] for slide in deep)
    assert all("以上、時事ニュースでした" not in slide["speech_text"].replace("以上、時事ニュースコーナーでした", "")
               for slide in slides)
    for slide in slides:
        assert not any(term in _visible(slide) for term in _FILLER), slide


def test_thin_record_without_narration_is_honest_and_short_not_padded():
    record = _record(
        1, body="", summary="政府,重要政策,制度,事業者,補助金,自治体 / 重要政策の新制度が来年度に始まる",
    )
    record["grounding_excerpt"] = "（検索結果なし）"

    slides = briefing.build_fallback_slides([record])
    visible = "\n".join(_visible(slide) for slide in slides)

    assert 3 <= len(slides) <= 7
    assert not any(term in visible for term in _FILLER)
    assert "重要政策の新制度が来年度に始まる" in visible
    assert "関連する主な語：政府・重要政策・制度" in visible
    # 素材が薄いデッキは LLM 向けの 5〜7 枚契約を満たさないが、公開ペイロードとしては有効。
    with pytest.raises(briefing.JijiNewsBriefingError):
        briefing.validate_slides(slides)
    briefing.validate_slides(slides, min_slides=briefing.MIN_SLIDES_LOOSE, min_bullets=briefing.MIN_BULLETS_LOOSE)


def test_retrieval_dumps_and_english_research_are_not_used_as_slide_facts():
    record = _record(1, body="", summary="政府,制度 / 制度の見直しが始まる")
    record["grounding_excerpt"] = (
        "Query: 見出し\n\n[Wikipedia JA] 2026年\nURL: https://ja.wikipedia.org/wiki/2026\n"
        "Summary: 2026年は、西暦による、木曜日から始まる平年。"
    )
    material = {"topics": [{"topic_index": 0, "items": [
        {"source": "S1", "excerpt": "The government announced a new support program for households."},
        {"source": "S2", "excerpt": "対象は全国の世帯で、申請は来年の春から始まります。"},
    ]}]}

    slides = briefing.build_fallback_slides([record], material=material)
    visible = "\n".join(_visible(slide) for slide in slides)

    assert "2026年は" not in visible and "Wikipedia" not in visible
    assert "government announced" not in visible
    assert "対象は全国の世帯で、申請は来年の春から始まります" in visible


def test_old_archive_rows_without_body_stay_valid_and_bad_body_is_ignored():
    base = json.dumps({k: v for k, v in _record(1).items() if k != "body"}, ensure_ascii=False)
    assert briefing.parse_archive_line(base)["body"] == ""
    with_body = json.dumps(_record(1), ensure_ascii=False)
    assert briefing.parse_archive_line(with_body)["body"] == _BODY
    row = json.loads(with_body)
    row["body"] = ["not", "text"]
    assert briefing.parse_archive_line(json.dumps(row, ensure_ascii=False))["body"] == ""


def test_validate_slides_rejects_english_text_so_the_next_stage_is_tried():
    good = briefing.build_fallback_slides([_record(1)])
    for field, value in (
        ("title", "US consumer confidence falls in December"),
        ("topic", "Ukraine war briefing: Kyiv strikes Russia"),
        ("highlight", "Consumer confidence fell sharply in December"),
    ):
        slides = json.loads(json.dumps(good, ensure_ascii=False))
        slides[1][field] = value
        with pytest.raises(briefing.JijiNewsBriefingError):
            briefing.validate_slides(slides)
        assert briefing.llm_output_valid(json.dumps({"slides": slides}, ensure_ascii=False)) is False
    slides = json.loads(json.dumps(good, ensure_ascii=False))
    slides[1]["bullets"][0] = "Consumer confidence fell sharply in December"
    with pytest.raises(briefing.JijiNewsBriefingError):
        briefing.validate_slides(slides)
    # 英語だけの読み上げ文は VOICEVOX へ渡さず、検証済みの日本語の見出し・要点から作り直す。
    slides = json.loads(json.dumps(good, ensure_ascii=False))
    slides[1]["speech_text"] = "US consumer confidence falls in December as midterm elections euphoria fizzles today."
    speech = briefing.validate_slides(slides)[1]["speech_text"]
    assert not _ENGLISH_WORD.search(speech) and "ニュースの要点" in speech
    # 固有名詞・略称が混ざった日本語は通す。
    slides = json.loads(json.dumps(good, ensure_ascii=False))
    slides[1]["bullets"][0] = "NVIDIA の格下げで半導体株が下落"
    assert briefing.validate_slides(slides)[1]["bullets"][0].startswith("NVIDIA")


def test_junk_only_bullets_are_not_padded_with_filler():
    slides = json.loads(json.dumps(briefing.build_fallback_slides([_record(1)]), ensure_ascii=False))
    slides[1]["bullets"] = ["Yahoo!ニュース https://example.com/raw example.com", "対象は全国です", "申請は春からです"]

    with pytest.raises(briefing.JijiNewsBriefingError):
        briefing.validate_slides(slides)


def test_prompt_asks_for_japanese_translation_and_bounded_length_and_carries_the_narration():
    records = [_english_record(1), _record(2)]

    prompt = briefing.build_llm_prompt(records)

    assert "すべて自然な日本語" in prompt and "英語でも原文のまま写さず" in prompt
    assert "1点60字以内" in prompt and "250〜400字" in prompt
    payload = json.loads(prompt.split("速報メモJSON: ", 1)[1].split("\n複数ソース", 1)[0])
    items = {item["id"]: item for item in payload["items"]}
    assert items["id1"]["title"] == "輸出の冷え込みで製造業の景況感が12月に悪化"
    assert items["id1"]["original_headline"].startswith("Regional factory index")
    assert "Example Wire" not in items["id1"]["original_headline"]
    assert "政府は重要政策を新たに発表しました" in items["id1"]["narration"]
    assert "時事ニュースです" not in items["id1"]["narration"]
    assert set(payload["deep_topic_ids"]) == {"id1", "id2"}
    assert "計7枚" in prompt


def test_prompt_plans_five_slides_for_a_single_deep_topic():
    prompt = briefing.build_llm_prompt([_record(1)])

    assert "計5枚" in prompt
    assert "2番目のdeep_dive" not in prompt


def test_research_targets_the_newest_digest_records_not_older_uncovered_ones(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    records = [
        _record(i, ts=f"2026-12-10T03:{i:02d}:00Z", headline=f"古い話題{i}を政府が発表") for i in range(1, 5)
    ]
    # 古い（新しい順で6番目以降の）記録は影響語が多くても調査対象に選ばれない。
    old = _record(
        9, ts="2026-12-10T01:00:00Z", headline="首相が外交と安保と制裁で合意",
        summary="政府,首相,外交,安保 / 外交と安保で合意",
    )
    old["urls"] = [f"https://example.com/old/{n}" for n in range(4)]
    newer = [_record(i, ts=f"2026-12-10T03:{i:02d}:00Z") for i in range(10, 15)]
    _write_archive(root, [old, *records, *newer])
    seen = []

    def collector(queries, **_kwargs):
        seen.extend(queries)
        return {"status": "ok", "queries_used": list(queries), "items": []}

    briefing.generate_briefing(
        soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
        script_agents="fixture", llm_runner=lambda *_args: "not json",
        env={"DOCICH_ALLOW_REAL_AI": "1"}, material_collector=collector, mark_covered=False,
    )

    assert seen
    assert all("首相が外交と安保と制裁で合意" not in query for query in seen)
    assert all("古い話題" not in query for query in seen)


def test_research_queries_drop_the_outlet_suffix():
    queries = briefing.research_queries_for({"headline": "政府が重要政策を発表 - 日本経済新聞"})

    assert queries and all("日本経済新聞" not in query for query in queries)
    assert queries[0].startswith("政府が重要政策を発表 事実")


def test_generate_briefing_with_english_archive_publishes_only_japanese_text(tmp_path):
    root = tmp_path / "soren"
    state = tmp_path / "state"
    state.mkdir()
    _write_archive(root, [_english_record(1), _english_record(2, body="")])

    payload = briefing.generate_briefing(soren_root=root, state_dir=state, clock=lambda: 1796875200.0,
                                         mark_covered=False)

    assert payload["generation_source"] == "fallback"
    for slide in payload["slides"]:
        assert not _ENGLISH_WORD.search(_visible(slide)), slide
        assert not any(term in _visible(slide) for term in _FILLER)


_REAL_SHAPED_BODY = (
    "こんにちは、現在時刻は10時5分です。時事ニュースです。"
    "政府は新しい観光支援の制度を来年度から始めると発表しました。"
    "対象は地方の宿泊事業者で、補助率は2分の1です。"
    "日本経済新聞は、申請は春から始まると報じています。"
    "申請は春から始まり、予算は500億円とされています。"
    "背景には、地方の人口減少で観光収入が落ちていることがあります。"
    "私はこの制度に少し期待しています。"
    "今日は僕が落ち着いてお伝えします。"
    "ソ連の計画経済を思い出す話ですね。"
    "専門家は、制度の効果は手続きの簡単さで変わると見ています。"
    "今後は、対象の範囲が正式に示される見通しです。"
    "では、この辺で戻ります。"
)


def test_greetings_asides_first_person_and_publisher_sentences_are_dropped_as_whole_sentences():
    record = _record(1, body=_REAL_SHAPED_BODY)

    slides = briefing.build_fallback_slides([record])
    visible = "\n".join(_visible(slide) for slide in slides)

    for dropped in ("現在時刻", "報じ", "日本経済新聞", "私は", "僕", "ソ連", "この辺で戻ります", "時事ニュースです"):
        assert dropped not in visible, dropped
    # 媒体名だけを消した壊れた文（「は、申請は…」）も出さない。
    assert "は、申請は春から始まる" not in visible
    for kept in ("政府は新しい観光支援の制度を来年度から始めると発表しました", "補助率は2分の1です",
                 "地方の人口減少で観光収入が落ちている", "対象の範囲が正式に示される見通しです"):
        assert kept in visible, kept
    # 残った本文は6文なので、1枚3文で2枚。素材が足りない分の枚数は水増ししない。
    assert [slide["badge"] for slide in slides if slide["kind"] == "deep_dive"] == ["ニュースの要点", "詳細と背景"]


def test_persona_aside_is_kept_when_the_story_itself_is_about_it():
    record = _record(1, headline="旧ソ連の計画経済を振り返る展覧会が開幕", body=_REAL_SHAPED_BODY)

    visible = "\n".join(_visible(slide) for slide in briefing.build_fallback_slides([record]))

    assert "ソ連の計画経済を思い出す話ですね" in visible


def test_gist_meta_phrasing_is_not_shown_as_a_title():
    cases = {
        "自国製の装置と世界の債務膨張を解説": "自国製の装置と世界の債務膨張",
        "子どもの安全対策をめぐる訴訟の行方を展望しました": "子どもの安全対策をめぐる訴訟の行方",
        "赤十字本部の売却と手続きの透明性を論じました": "赤十字本部の売却と手続きの透明性",
        "対抗措置の思惑で株が動く話です": "対抗措置の思惑で株が動く",
        "財政の論点と今後の見通しを見ます": "財政の論点と今後の見通し",
        "選挙の熱が冷めた消費者心理が12月に低下": "選挙の熱が冷めた消費者心理が12月に低下",
    }
    for gist, title in cases.items():
        record = _record(1, headline="An English headline that is not Japanese at all - Example Wire",
                         summary=f"関連語,別の語 / {gist}", body="")
        assert briefing.build_fallback_slides([record])[0]["bullets"][0] == title, gist


def test_narration_housekeeping_sentences_are_not_slide_content():
    body = (
        "ゲームの合間ですので、簡潔に整理していきます。確認できる事実から並べます。"
        "ここからは数字を順番に見ていきます。政府は来年度の予算案を閣議で決定する見通しです。"
    )
    assert briefing._body_sentences(body) == ["政府は来年度の予算案を閣議で決定する見通しです"]


def test_japanese_title_drops_leading_section_tag():
    assert briefing._japanese_title("【社説】臨時国会が閉幕しました", "", []) == "臨時国会が閉幕しました"


def test_fallback_digest_lists_one_headline_per_line():
    records = [_record(index, headline=f"政府が新しい制度の第{index}案を公表しました") for index in range(1, 6)]
    digest = briefing.build_fallback_slides(records)[0]
    assert len(digest["bullets"]) == 4
    assert not any("／" in bullet for bullet in digest["bullets"])


def test_low_reasoning_options_only_cover_measured_thinking_models():
    from docich.llm import direct_http

    assert direct_http.low_reasoning_options("opencode-go", "muse-ember-1.1") == {"reasoning_effort": "low"}
    assert direct_http.low_reasoning_options("opencode-go", "deepseek-v4.1-flash") == {
        "thinking": {"type": "disabled"}}
    assert direct_http.low_reasoning_options("amd", "DeepSeek-V4.1-Flash") == {}
    assert direct_http.low_reasoning_options("cloudflare", "@cf/zai-org/glm-4.7-flash") == {
        "reasoning_effort": "low"}
    assert direct_http.low_reasoning_options("cloudflare", "@cf/meta/llama-3.1-8b-instruct-fp8-fast") == {}
    # beam-contributor は既定だと長い依頼で思考だけに上限を使い切る（2026-12-30 実測）。
    assert direct_http.low_reasoning_options("opencode-go", "beam-contributor") == {
        "reasoning_effort": "low"}
