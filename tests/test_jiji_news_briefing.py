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
