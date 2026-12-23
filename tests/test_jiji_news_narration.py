from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import threading

from docich import jiji_news_briefing as briefing
from docich import jiji_news_narration as narration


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


def _payload():
    records = [
        {
            "id": "id1", "ts": "2026-12-10T03:00:00Z", "ts_epoch": 1796871600.0,
            "headline": "政府が重要政策を発表", "summary": "政策の要点。影響は確認中。",
            "grounding_excerpt": "第一報の事実。制度背景。今後の発表が焦点。",
            "urls": ["https://example.com/news/1"], "source_mode": "headline", "body": _BODY,
        }
    ]
    slides = briefing.build_fallback_slides(records)
    return {
        "ok": True, "schema": briefing.SCHEMA, "corner": briefing.CORNER_ID,
        "generated_at": "2026-12-10T04:00:00Z", "slides": slides,
        "slide_count": len(slides),
    }


def _g(tmp_path):
    root = tmp_path / "soren"
    queue = root / "tmp" / ".comment_queue"
    queue.mkdir(parents=True)
    return SimpleNamespace(
        webui=SimpleNamespace(soren_root=str(root)),
        repo_root=tmp_path,
        state_dir=tmp_path / "state",
    ), queue


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += float(seconds)


def test_slide_narration_waits_then_advances_and_finishes(tmp_path):
    g, queue = _g(tmp_path)
    clock = FakeClock()
    progress = tmp_path / narration.PROGRESS_FILENAME if hasattr(narration, "PROGRESS_FILENAME") else tmp_path / "jiji_news_progress.json"
    spoken = []

    def speak(_g, text, **_kwargs):
        spoken.append(text)
        (queue / f"comment_{len(spoken):04d}_jiji-news.txt").write_text(text, encoding="utf-8")
        return "sent"

    original_sleep = clock.sleep

    def sleep(seconds):
        original_sleep(seconds)
        say_queue = Path(g.webui.soren_root) / "tmp" / ".say_queue"
        say_queue.mkdir(parents=True, exist_ok=True)
        for path in queue.glob("*_jiji-news.txt"):
            playing = path.with_suffix(".playing")
            path.rename(playing)
            with (say_queue / "played.log").open("a", encoding="utf-8") as fh:
                fh.write(f"[00:00:00] played [jiji-news] tmp/.comment_queue/{playing.name}\n")
            playing.unlink()

    result = narration.run_slide_narration(
        g, _payload(), progress, audio_enabled=True, speech_fn=speak,
        clock=clock, sleep=sleep,
    )

    payload = _payload()
    assert result["status"] == "completed"
    assert result["slides_completed"] == len(payload["slides"])
    assert len(spoken) == len(payload["slides"])
    final = json.loads(progress.read_text(encoding="utf-8"))
    assert final["active_slide_index"] == len(payload["slides"]) - 1
    assert final["speaking"] is False


def test_interruption_cancels_only_unplayed_jiji_news_markers(tmp_path):
    g, queue = _g(tmp_path)
    clock = FakeClock()
    progress = tmp_path / "jiji_news_progress.json"
    stop = threading.Event()

    def speak(_g, text, **_kwargs):
        (queue / "comment_queued_jiji-news.txt").write_text(text, encoding="utf-8")
        (queue / "comment_playing_jiji-news.playing").write_text(text, encoding="utf-8")
        return "sent"

    def sleep(seconds):
        clock.sleep(seconds)
        stop.set()

    result = narration.run_slide_narration(
        g, _payload(), progress, audio_enabled=True, speech_fn=speak,
        clock=clock, sleep=sleep, stop_event=stop,
    )

    assert result["status"] == "interrupted"
    assert result["slides_completed"] == 0
    assert result["cancelled"] == 1
    assert not (queue / "comment_queued_jiji-news.txt").exists()
    assert (queue / "comment_playing_jiji-news.playing").exists()


def test_cancel_pending_ignores_other_contexts_and_missing_queue(tmp_path):
    g, queue = _g(tmp_path)
    queued = queue / "comment_1_jiji-news.txt"
    queued.write_text("x", encoding="utf-8")
    for name in (
        "comment_1_jiji-news.meta.json",
        "comment_1_jiji-news.runtime_fence.json",
        "comment_1_jiji-news.dedup_key",
        "comment_1_jiji-news.mode",
        "comment_1_jiji-news.speaker",
        "comment_1_jiji-news.txt.speaker",
    ):
        (queue / name).write_text("x", encoding="utf-8")
    playing = queue / "comment_3_jiji-news.playing"
    (queue / "comment_2_other.txt").write_text("x", encoding="utf-8")
    playing.write_text("x", encoding="utf-8")
    (queue / "comment_3_jiji-news.meta.json").write_text("x", encoding="utf-8")

    assert narration.cancel_pending(g) == 1
    assert (queue / "comment_2_other.txt").exists()
    assert playing.exists()
    assert (queue / "comment_3_jiji-news.meta.json").exists()
    assert not list(queue.glob("comment_1_jiji-news*"))
    assert narration.cancel_pending(g, queue_dir=tmp_path / "missing") == 0


def test_invalid_payload_fails_closed_and_muted_mode_still_completes(tmp_path):
    g, _queue = _g(tmp_path)
    clock = FakeClock()
    progress = tmp_path / "jiji_news_progress.json"

    invalid = narration.run_slide_narration(
        g, {"ok": True, "slides": []}, progress, clock=clock, sleep=clock.sleep,
    )
    assert invalid["status"] == "failed"
    assert invalid["reason"] == "invalid-payload"

    muted = narration.run_slide_narration(
        g, _payload(), progress, audio_enabled=False,
        clock=clock, sleep=clock.sleep,
    )
    assert muted["status"] == "completed"
    assert muted["slides_completed"] == len(_payload()["slides"])


def test_queue_capture_alone_does_not_finish_slide_and_played_event_does(tmp_path):
    g, queue = _g(tmp_path)
    clock = FakeClock()
    item = queue / "comment_exact_jiji-news.txt"
    item.write_text("政府が重要政策を発表しました。", encoding="utf-8")
    pending = {
        "wait": "playback",
        "queue_name": "comment_exact_jiji-news",
        "played_log_offset": 0,
        "fallback_until": 20.0,
        "timeout_at": 180.0,
    }

    assert not narration.playback_wait_finished(g, pending, clock=clock)

    # The worker claiming/renaming the item is not playback completion.
    item.rename(queue / "comment_exact_jiji-news.playing")
    clock.now = 1.0
    assert not narration.playback_wait_finished(g, pending, clock=clock)

    # Timeout is only a liveness escape after ownership evidence disappears;
    # it must never prove that a still-playing item finished.
    clock.now = 180.0
    assert not narration.playback_wait_finished(g, pending, clock=clock)

    # Disappearance without a terminal event is not playback either: the item
    # may have been dropped before speech, so the exact-receipt contract treats
    # it as failed/unspoken even after the conservative speech-length floor.
    clock.now = 1.0
    (queue / "comment_exact_jiji-news.playing").unlink()
    assert narration.playback_wait_status(g, pending, clock=clock) == "failed"
    assert not narration.playback_wait_finished(g, pending, clock=clock)
    clock.now = 20.0
    assert narration.playback_wait_status(g, pending, clock=clock) == "failed"
    assert not narration.playback_wait_finished(g, pending, clock=clock)

    # A real terminal player event is authoritative and can finish before the
    # conservative text-length fallback.
    clock.now = 2.0
    say_queue = g.webui.soren_root and Path(g.webui.soren_root) / "tmp" / ".say_queue"
    say_queue.mkdir(parents=True, exist_ok=True)
    (say_queue / "played.log").write_text(
        "[00:00:02] played [jiji-news] tmp/.comment_queue/comment_exact_jiji-news.playing\n",
        encoding="utf-8",
    )
    assert narration.playback_event_status(g, "comment_exact_jiji-news", offset=0) == "played"
    assert narration.playback_wait_finished(g, pending, clock=clock)


def test_scoped_dedup_sidecar_identifies_preexisting_queue_item(tmp_path):
    g, queue = _g(tmp_path)
    text = "政府が重要政策を発表しました。"
    scope = narration.speech_dedup_scope("rotation-1:0")
    item = queue / "comment_preexisting_jiji-news.txt"
    item.write_text(text + "\n", encoding="utf-8")
    item.with_suffix(".dedup_key").write_text(
        narration.scoped_voice_dedup_key(scope, text), encoding="utf-8")

    assert narration.find_voice_item_by_dedup_scope(g, scope, text) == "comment_preexisting_jiji-news"
    legacy_key = hashlib.md5(f"{scope}\\n{text}".encode("utf-8")).hexdigest()
    item.with_suffix(".dedup_key").write_text(legacy_key, encoding="utf-8")
    assert narration.find_voice_item_by_dedup_scope(g, scope, text) == "comment_preexisting_jiji-news"
    assert narration.find_voice_item_by_dedup_scope(g, narration.speech_dedup_scope("rotation-1:1"), text) is None

    item.rename(queue / "comment_preexisting_jiji-news.playing")
    assert narration.find_voice_item_by_dedup_scope(g, scope, text) == "comment_preexisting_jiji-news"


def test_direct_speech_send_is_sanitized_immediately_before_queueing(tmp_path, monkeypatch):
    g, _queue = _g(tmp_path)
    sent = []
    monkeypatch.setattr(narration, "enqueue_audio_text",
                        lambda _g, text, **_kwargs: sent.append(text))

    status = narration.speech(
        g,
        "RADIO: **速報** [詳細](https://example.com/detail) https://example.com/source [1] 政府が重要政策を発表しました。",
        audio_enabled=True,
    )

    assert status == "sent"
    assert sent == ["速報 詳細 政府が重要政策を発表しました。"]


def test_direct_speech_generation_model_is_forwarded_to_queue(tmp_path, monkeypatch):
    g, _queue = _g(tmp_path)
    calls = []

    def capture(_g, text, **kwargs):
        calls.append((text, kwargs))

    monkeypatch.setattr(narration, "enqueue_audio_text", capture)
    status = narration.speech(
        g, "政府が重要政策を発表しました。", audio_enabled=True,
        generation_model="amd-api:DeepSeek-V4.1-Flash",
    )

    assert status == "sent"
    assert calls[0][1]["generation_model"] == "amd-api:DeepSeek-V4.1-Flash"
    assert calls[0][1]["context"] == narration.CONTEXT


def test_direct_speech_send_skips_agent_meta_or_json_fragments(tmp_path, monkeypatch):
    g, _queue = _g(tmp_path)
    sent = []
    monkeypatch.setattr(narration, "enqueue_audio_text",
                        lambda _g, text, **_kwargs: sent.append(text))

    for dirty in ('{"key": "val"}', "了解しました。以下がJSONです。", "Thinking: use json"):
        assert narration.speech(g, dirty, audio_enabled=True) == "skipped"
    assert sent == []


def test_direct_speech_send_removes_media_attribution_before_queueing(tmp_path, monkeypatch):
    g, _queue = _g(tmp_path)
    sent = []
    monkeypatch.setattr(narration, "enqueue_audio_text",
                        lambda _g, text, **_kwargs: sent.append(text))

    status = narration.speech(
        g,
        "読売新聞によると、政府が重要政策を発表しました。【共同通信】 https://example.com/source",
        audio_enabled=True,
    )

    assert status == "sent"
    assert sent == ["政府が重要政策を発表しました。"]
