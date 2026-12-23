"""Offline lifecycle checks for the 時事ニュースコーナー program view."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.config import load_global
from docich.corner_adapters import CornerExecutionError, JijiNewsCornerAdapter
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog
from docich.corner_rotation import STOP_REQUEST_DIR
from docich.game_switch import GameSwitchCoordinator, GameSwitchStore, ReadinessTimeoutError, StepTimeouts, atomic_write_json
from docich import jiji_news_briefing as briefing
from docich.jiji_news_corner import DEFAULT_DURATION_MINUTES, MAX_DURATION_MINUTES, JijiNewsCornerError, JijiNewsCornerManager
from docich.jiji_news_view import VIEW_NAME

NOW0 = 1796875200.0


class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec):
        self.spec = spec
        self.name = "program" if spec.game == VIEW_NAME else "cli"
        self.requires_round_boundary = False
        self.round_boundary_timeout_s = None
        self.live = False

    def preflight(self, deadline, cancel): pass
    def materialize_runtime(self, deadline, cancel): self.live = True
    def readiness(self, deadline, cancel): pass
    def alive(self, deadline, cancel): return self.live
    def cleanup_runtime(self, deadline, cancel): self.live = False
    def start_agent(self, deadline, cancel): return None
    def stop_agent(self, deadline, cancel): pass


class FakeFactory:
    def __init__(self):
        self.adapters = {}

    def __call__(self, spec):
        if spec.runtime_id not in self.adapters:
            self.adapters[spec.runtime_id] = FakeRuntimeAdapter(spec)
        return self.adapters[spec.runtime_id]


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


def _record(idx):
    return {
        "id": f"id{idx}",
        "ts": "2026-12-10T04:00:00Z",
        "headline": f"重要政策{idx}を発表",
        "summary": f"政策{idx}の要点。影響範囲は確認中。",
        "grounding_excerpt": f"第一報の事実{idx}。制度背景{idx}。今後の発表が焦点。",
        "urls": [f"https://example.com/news/{idx}"],
        "source_mode": "headline",
        "body": _BODY,
    }


def _write_archive(root: Path, records=(_record(1), _record(2))):
    path = root / briefing.ARCHIVE_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    return path


def _write_payload(g, soren_root):
    payload = briefing.generate_briefing(
        soren_root=soren_root,
        state_dir=Path(g.state_dir),
        clock=lambda: NOW0,
        mark_covered=False,
    )
    path = Path(g.state_dir) / "jiji-news" / "jiji_news_payload.json"
    atomic_write_json(path, payload)
    return payload


def _setup(tmp_path, *, duration=1):
    state = tmp_path / "run"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\nstate_dir="{state}"\n'
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n'
        f'corners=[{{id="jiji-news",adapter="jiji_news",game="jiji-news-view",'
        f'enabled=true,duration_minutes={duration},audio_enabled=true}}]\n'
    )
    g = load_global(tmp_path, config)
    now = [NOW0]
    factory = FakeFactory()
    store = GameSwitchStore(g.state_dir)
    switch = GameSwitchCoordinator(
        store,
        factory,
        default_timeout_s=4.0,
        quiesce_verify_timeout_s=0.3,
        poll_interval_s=0.01,
        round_reacquire_timeout_s=0.3,
        step_timeouts=StepTimeouts(
            preflight_s=1.0, round_boundary_s=3.0, stop_agent_s=1.0,
            start_s=1.0, agent_start_s=1.0, cleanup_s=1.0, probe_s=0.3,
        ),
    )
    assert switch.start("robots").status == "succeeded"
    soren_root = tmp_path / "soren"
    _write_archive(soren_root)
    payload = _write_payload(g, soren_root)
    return g, now, factory, store, switch, soren_root, payload


def _corner(duration=1, **overrides):
    return Corner("jiji-news", "jiji_news", VIEW_NAME, duration_minutes=duration, audio_enabled=True, **overrides)


def _jiji_adapter(g, corner, switch, now, sleep, soren_root):
    adapter = JijiNewsCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = sleep
    adapter.manager.poll_s = 1.0
    adapter.manager.soren_root = soren_root
    return adapter


def _queueing_speech(soren_root, spoken):
    queue = soren_root / "tmp" / ".comment_queue"
    queue.mkdir(parents=True, exist_ok=True)

    def speak(_g, text, **kwargs):
        spoken.append(kwargs.get("request_id"))
        (queue / f"comment_{len(spoken):04d}_jiji-news.txt").write_text(text, encoding="utf-8")
        return "sent"

    return speak


def _playback_sleep(soren_root, now, *, min_seconds=0.0):
    seen = {}

    def sleep(seconds):
        now[0] += seconds
        queue = soren_root / "tmp" / ".comment_queue"
        say_queue = soren_root / "tmp" / ".say_queue"
        say_queue.mkdir(parents=True, exist_ok=True)
        for txt in list(queue.glob("*_jiji-news.txt")):
            seen.setdefault(txt.name, now[0])
            if now[0] - seen[txt.name] < min_seconds:
                continue
            playing = txt.with_suffix(".playing")
            txt.rename(playing)
            with (say_queue / "played.log").open("a", encoding="utf-8") as fh:
                fh.write(f"[00:00:00] played [jiji-news] tmp/.comment_queue/{playing.name}\n")
            playing.unlink()
            seen.pop(txt.name, None)

    return sleep



def test_production_catalog_enables_jiji_news_with_the_reviewed_row():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "jiji-news")
    assert (row.adapter, row.game) == ("jiji_news", VIEW_NAME)
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 9 and row.audio_enabled is True
    assert row.fetch_on_start is False

def test_jiji_news_catalog_row_requires_identity_and_bounds(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n")
        return load_catalog(load_global(tmp_path, config))

    row = load('{id="jiji-news",adapter="jiji_news",game="jiji-news-view",duration_minutes=6,audio_enabled=true}')
    assert row[0].duration_minutes == 6 and row[0].audio_enabled is True
    assert load('{id="jiji-news",adapter="jiji_news",game="jiji-news-view",duration_minutes=14}')[0].duration_minutes == 14

    for bad in (
        '{id="jiji",adapter="jiji_news",game="jiji-news-view"}',
        '{id="jiji-news",adapter="jiji_news",game="jiji-news"}',
    ):
        with pytest.raises(CornerCatalogError, match="jiji-news"):
            load(bad)
    with pytest.raises(CornerCatalogError, match="fetch_on_start"):
        load('{id="jiji-news",adapter="jiji_news",game="jiji-news-view",fetch_on_start=true}')
    with pytest.raises(CornerCatalogError, match="boolean"):
        load('{id="jiji-news",adapter="jiji_news",game="jiji-news-view",audio_enabled="yes"}')
    for duration in ("0", "15", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-14"):
            load(f'{{id="jiji-news",adapter="jiji_news",game="jiji-news-view",duration_minutes={duration}}}')


def test_jiji_news_eligible_only_with_uncovered_recent_breaking_news(tmp_path):
    g, now, _factory, _store, switch, soren_root, _payload = _setup(tmp_path)
    adapter = _jiji_adapter(g, _corner(), switch, now, lambda seconds: None, soren_root)

    assert adapter.eligible() is True
    briefing.save_covered_ids(Path(g.state_dir), ["id1", "id2"])
    assert adapter.eligible() is False
    (soren_root / briefing.ARCHIVE_RELATIVE_PATH).unlink()
    briefing.save_covered_ids(Path(g.state_dir), [])
    assert adapter.eligible() is False


def test_jiji_news_adapter_rejects_unreviewed_identity_and_uses_default_duration(tmp_path):
    g, now, _factory, _store, switch, soren_root, _payload = _setup(tmp_path, duration=5)

    adapter = JijiNewsCornerAdapter(g, _corner(duration=5))
    assert adapter.manager.duration_minutes == 5
    assert adapter.state_path.name == "jiji_news_corner.json"
    assert adapter.manager.resources_released() is True
    assert JijiNewsCornerAdapter(g, _corner(duration=None)).manager.duration_minutes == DEFAULT_DURATION_MINUTES

    with pytest.raises(CornerExecutionError, match="identity"):
        JijiNewsCornerAdapter(g, Corner("jiji-news", "jiji_news", "other-view", audio_enabled=True))
    with pytest.raises(CornerExecutionError, match="identity"):
        JijiNewsCornerAdapter(g, _corner(live_eligible=True))
    with pytest.raises(JijiNewsCornerError, match="duration"):
        JijiNewsCornerManager(g, duration_minutes=MAX_DURATION_MINUTES + 1, coordinator=switch)


def test_jiji_news_corner_finishes_early_after_slide_narration_and_marks_covered(tmp_path, monkeypatch):
    g, now, _factory, store, switch, soren_root, payload = _setup(tmp_path)
    spoken = []
    monkeypatch.setattr("docich.jiji_news_narration.speech", _queueing_speech(soren_root, spoken))
    monkeypatch.setattr("docich.jiji_news_narration.estimated_speech_seconds", lambda _text: 1.0)

    adapter = _jiji_adapter(g, _corner(), switch, now, _playback_sleep(soren_root, now), soren_root)
    request_id = str(uuid.uuid4())

    assert adapter.manager.run_rotation(request_id) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "audio-completed"
    assert state["narration_slides_completed"] == len(payload["slides"])
    assert len(spoken) == len(payload["slides"])
    assert state["restored_runtime_identity"]["game"] == "robots"
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"
    assert briefing.load_covered_ids(Path(g.state_dir)) == set(payload["archive_ids"])
    progress = json.loads((Path(g.state_dir) / "jiji-news" / "jiji_news_progress.json").read_text())
    assert progress["active_slide_index"] == len(payload["slides"]) - 1
    assert progress["speaking"] is False


def test_jiji_news_corner_manual_stop_interrupts_without_covering_minority(tmp_path):
    g, now, _factory, store, switch, soren_root, payload = _setup(tmp_path, duration=6)

    def sleep(seconds):
        now[0] += seconds
        if now[0] >= NOW0 + 2:
            path = Path(g.state_dir) / STOP_REQUEST_DIR / "jiji_news_corner.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"state_file": "jiji_news_corner.json", "requested_at": now[0]}))

    adapter = _jiji_adapter(g, _corner(duration=6), switch, now, sleep, soren_root)

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "manual"
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    assert not (Path(g.state_dir) / STOP_REQUEST_DIR / "jiji_news_corner.json").exists()
    # 2秒では7枚中過半数へ到達しないため、既解説台帳は更新しない。
    assert briefing.load_covered_ids(Path(g.state_dir)) == set()


def test_jiji_news_corner_retries_exact_item_dropped_without_played_event(tmp_path, monkeypatch):
    g, now, _factory, store, switch, soren_root, payload = _setup(tmp_path)
    queue = soren_root / "tmp" / ".comment_queue"
    queue.mkdir(parents=True, exist_ok=True)
    say_queue = soren_root / "tmp" / ".say_queue"
    say_queue.mkdir(parents=True, exist_ok=True)
    played_log = say_queue / "played.log"
    spoken = []
    captured_without_receipt = []
    logged = set()
    first_capture = [True]
    monkeypatch.setattr("docich.jiji_news_narration.estimated_speech_seconds", lambda _text: 100.0)

    def speak(_g, text, **_kwargs):
        spoken.append(text)
        (queue / f"comment_{len(spoken):04d}_jiji-news.txt").write_text(text, encoding="utf-8")
        return "sent"

    monkeypatch.setattr("docich.jiji_news_narration.speech", speak)

    orphaned_first = []

    def write_played(playing_name):
        with played_log.open("a", encoding="utf-8") as fh:
            fh.write(f"[00:00:00] played [jiji-news] tmp/.comment_queue/{playing_name}\n")
        logged.add(playing_name)

    def sleep(seconds):
        now[0] += seconds
        # First slide: the worker claims and then drops the queue marker without
        # a playback event. The next manager tick must still not advance.
        if first_capture[0]:
            first_capture[0] = False
            txt = next(iter(list(queue.glob("*_jiji-news.txt"))), None)
            if txt is not None:
                playing = txt.with_suffix(".playing")
                txt.rename(playing)
                playing.unlink()
                orphaned_first.append(playing.name)
            return
        if orphaned_first and orphaned_first[0] not in logged:
            captured_without_receipt.append(len(spoken))
            write_played(orphaned_first[0])
        for txt in list(queue.glob("*_jiji-news.txt")):
            playing = txt.with_suffix(".playing")
            txt.rename(playing)
            if playing.name not in logged:
                write_played(playing.name)

    adapter = _jiji_adapter(g, _corner(), switch, now, sleep, soren_root)

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    assert captured_without_receipt == [1]
    assert len(spoken) == len(payload["slides"]) + 1
    state = json.loads(adapter.state_path.read_text())
    assert state["end_reason"] == "audio-completed"
    assert state["narration_slides_completed"] == len(payload["slides"])
    assert state["narration"]["playback_retried"] == 1
    assert state["actual_elapsed_seconds"] >= 0


def test_jiji_news_corner_extends_past_duration_until_slides_finish(tmp_path, monkeypatch):
    g, now, _factory, _store, switch, soren_root, payload = _setup(tmp_path, duration=1)
    spoken = []
    monkeypatch.setattr("docich.jiji_news_narration.speech", _queueing_speech(soren_root, spoken))
    monkeypatch.setattr("docich.jiji_news_narration.estimated_speech_seconds", lambda _text: 10.0)

    now[0] = time.time()

    adapter = _jiji_adapter(g, _corner(duration=1), switch, now,
                            _playback_sleep(soren_root, now, min_seconds=10.0), soren_root)

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["end_reason"] == "audio-completed"
    assert state["narration_slides_completed"] == len(payload["slides"])
    assert state["actual_elapsed_seconds"] > 60.0
    assert state["actual_elapsed_seconds"] < 14 * 60


def test_jiji_news_corner_hard_stops_at_max_duration_and_records_partial_progress(tmp_path, monkeypatch):
    g, now, _factory, _store, switch, soren_root, payload = _setup(tmp_path, duration=1)
    attempts = []

    def unacknowledged_speech(*_args, **kwargs):
        attempts.append(kwargs.get("request_id"))
        return "sent"

    monkeypatch.setattr("docich.jiji_news_narration.speech", unacknowledged_speech)
    monkeypatch.setattr("docich.jiji_news_narration.estimated_speech_seconds", lambda _text: 1000.0)
    monkeypatch.setattr("docich.jiji_news_narration.playback_timeout_seconds", lambda _text: 5000.0)

    now[0] = time.time()

    def sleep(seconds):
        now[0] += seconds

    adapter = _jiji_adapter(g, _corner(duration=1), switch, now, sleep, soren_root)

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["end_reason"] == "max-duration"
    assert state["narration_slide_count"] == len(payload["slides"])
    assert state["narration_slides_completed"] == 0
    assert len(attempts) > 1
    assert len(set(attempts)) == len(attempts)
    assert state["narration"]["enqueue_unconfirmed"] == len(attempts)
    progress = json.loads((Path(g.state_dir) / "jiji-news" / "jiji_news_progress.json").read_text())
    assert progress["active_slide_index"] == 0
    assert state["actual_elapsed_seconds"] >= 14 * 60 - 1


def test_jiji_news_corner_manual_stop_cancels_unplayed_queue_item(tmp_path, monkeypatch):
    g, now, _factory, store, switch, soren_root, _payload = _setup(tmp_path, duration=6)
    queue = soren_root / "tmp" / ".comment_queue"
    queue.mkdir(parents=True, exist_ok=True)

    def speak(_g, text, **_kwargs):
        (queue / "comment_manual_jiji-news.txt").write_text(text, encoding="utf-8")
        return "sent"

    monkeypatch.setattr("docich.jiji_news_narration.speech", speak)
    monkeypatch.setattr("docich.jiji_news_narration.estimated_speech_seconds", lambda _text: 100.0)

    def sleep(seconds):
        now[0] += seconds
        path = Path(g.state_dir) / STOP_REQUEST_DIR / "jiji_news_corner.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"state_file": "jiji_news_corner.json", "requested_at": now[0]}))

    adapter = _jiji_adapter(g, _corner(duration=6), switch, now, sleep, soren_root)

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["end_reason"] == "manual"
    assert state["narration_slides_completed"] == 0
    assert not (queue / "comment_manual_jiji-news.txt").exists()


def test_jiji_news_corner_never_restores_over_an_operator_moved_runtime(tmp_path):
    g, now, _factory, store, switch, soren_root, _payload = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _jiji_adapter(g, _corner(), switch, now, sleep, soren_root)
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state(request_id)
    adapter.manager._save(state)
    assert adapter.manager._dispatch_start(state) is None
    view_identity = state["jiji_news_runtime_identity"]

    moved = switch.switch("nsnake", payload={"expected_source": view_identity})
    assert moved.status == "succeeded"

    assert adapter.manager.run_rotation(request_id) == "completed"

    saved = json.loads(adapter.state_path.read_text())
    assert saved["status"] == "interrupted"
    assert saved["end_reason"] == "operator-moved-during-jiji_news"
    final, _ = store.canonical.load()
    assert final["active"]["game"] == "nsnake"
