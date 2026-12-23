"""Bounded 連続視聴ランキング announcement contracts.

No Twitch, audio worker or production write: the sink is injected and the
board is a synthetic projection.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from docich import watch_streak_leaderboard as lb
from docich import watch_streak_narration as wn
from docich.overlay_queue import OVERLAY_BODY_LIMIT


def board(rows=3, *, viewers=12):
    ranking = [
        {"rank": index + 1, "user_name": f"同志名{index}", "streak": 120 - index * 10}
        for index in range(rows)
    ]
    return {"ok": True, "viewers": viewers, "limit": 10, "ranking": ranking}


def test_narration_text_names_the_top_three_with_the_reviewed_appellation():
    text = wn.narration_text(board(5))

    assert text.startswith("連続視聴ランキングの発表です。")
    assert "第1位、同志同志名0、120連続視聴。" in text
    assert "第3位、同志同志名2、100連続視聴。" in text
    assert "第4位" not in text
    assert text.endswith(wn.FOOTER_TEXT)
    assert len(text) <= wn.MAX_SPEECH


def test_narration_text_is_bounded_for_long_names_and_many_rows():
    rows = [{"rank": index + 1, "user_name": "x" * 24, "streak": 999999}
            for index in range(10)]
    text = wn.narration_text({"ranking": rows})
    assert len(text) <= wn.MAX_SPEECH
    assert "第4位" not in text
    assert text.endswith(wn.FOOTER_TEXT)


def test_narration_text_handles_an_empty_ranking():
    assert wn.narration_text({"ranking": []}) == wn.EMPTY_TEXT
    assert wn.narration_text({}) == wn.EMPTY_TEXT
    assert wn.narration_text(None) == wn.EMPTY_TEXT


def test_overlay_body_is_bounded_and_reports_empty_board():
    body = wn.overlay_body(board(8))
    assert body.splitlines()[0] == "記録済み 12 名"
    assert body.splitlines()[1] == "1位 同志同志名0 120連続視聴"
    assert len(body.splitlines()) == 6
    assert len(body) <= OVERLAY_BODY_LIMIT
    assert "記録された視聴者がまだいません" in wn.overlay_body({"ranking": []})


def test_announce_reads_speech_only_when_audio_is_enabled(tmp_path):
    soren = tmp_path / "soren"
    soren.mkdir()
    g = SimpleNamespace(state_dir=tmp_path / "run", webui=SimpleNamespace(soren_root=str(soren)))
    events, speeches = [], []

    result = wn.announce(
        g, board(3), request_id="11111111-1111-4111-8111-111111111111",
        audio_enabled=True,
        overlay=lambda root, event: events.append((root, event)),
        speech=lambda g, text, **kwargs: speeches.append((text, kwargs)),
        now=lambda: 1000.0)

    assert wn.SPEECH_ENABLED is True and wn.OVERLAY_ENABLED is False
    assert result == {"overlay": "skipped", "speech": "sent"}
    assert events == []
    (text, kwargs), = speeches
    assert text == wn.narration_text(board(3))
    assert kwargs == {"context": "watch-streak:ranking", "speaker": ""}

    quiet = wn.announce(
        g, board(3), request_id="r-quiet", audio_enabled=False,
        overlay=lambda root, event: events.append((root, event)),
        speech=lambda g, text, **kwargs: speeches.append((text, kwargs)),
        now=lambda: 1000.0)
    assert quiet == {"overlay": "skipped", "speech": "skipped"}
    assert len(speeches) == 1


def test_announce_never_raises_on_a_sink_failure(tmp_path, monkeypatch):
    soren = tmp_path / "soren"
    soren.mkdir()
    g = SimpleNamespace(state_dir=tmp_path / "run", webui=SimpleNamespace(soren_root=str(soren)))
    monkeypatch.setattr(wn, "OVERLAY_ENABLED", True)

    def boom(*_args, **_kwargs):
        raise RuntimeError("SECRET-SINK-BODY")

    failed = wn.announce(g, board(3), request_id="r1", audio_enabled=True,
                         overlay=boom, speech=boom, now=lambda: 5.0)
    assert failed == {"overlay": "failed", "speech": "failed"}


def test_announcement_reads_the_state_dir_ledger(tmp_path, monkeypatch):
    state = tmp_path / "run"
    state.mkdir()
    lb.record_lines(state, ["[視聴記録] alice: 120連続視聴を達成しました"], now=1)
    g = SimpleNamespace(state_dir=state, webui=SimpleNamespace(soren_root=str(tmp_path)))
    seen = []

    def fake_speech(g, text, **kwargs):
        seen.append((text, kwargs))

    monkeypatch.setattr(wn, "enqueue_audio_text", fake_speech)
    result = wn.announcement(g, request_id="r2", audio_enabled=True, now=lambda: 7.0)
    assert result == {"overlay": "skipped", "speech": "sent"}
    (text, kwargs), = seen
    assert "第1位、同志alice、120連続視聴。" in text
    assert "第2位、同志nimdavirus、50連続視聴。" in text
    assert kwargs == {"context": "watch-streak:ranking", "speaker": ""}
    assert wn.enqueue_audio_text is fake_speech
