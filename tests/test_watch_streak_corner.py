"""Offline lifecycle checks for the 連続視聴ランキング corner."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.config import load_global
from docich.corner_adapters import CornerExecutionError, WatchStreakCornerAdapter
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog
from docich.corner_rotation import STOP_REQUEST_DIR, CornerRotationManager
from docich.game_switch import GameSwitchCoordinator, GameSwitchStore, ReadinessTimeoutError, StepTimeouts
from docich.watch_streak_corner import (
    DEFAULT_DURATION_MINUTES,
    MAX_DURATION_MINUTES,
    WatchStreakCornerError,
    WatchStreakCornerManager,
)
from docich.watch_streak_view import VIEW_NAME


class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec, *, boundary=False):
        self.spec = spec
        self.name = "program" if spec.game == VIEW_NAME else "cli"
        self.requires_round_boundary = boundary
        self.round_boundary_timeout_s = None
        self.live = False
        self.events = []
        if not boundary:
            self.request_round_boundary = None

    def preflight(self, deadline, cancel):
        self.events.append("preflight")

    def materialize_runtime(self, deadline, cancel):
        self.live = True
        self.events.append("materialize")

    def readiness(self, deadline, cancel):
        self.events.append("readiness")

    def alive(self, deadline, cancel):
        return self.live

    def cleanup_runtime(self, deadline, cancel):
        self.events.append("cleanup")
        self.live = False

    def start_agent(self, deadline, cancel):
        return None

    def stop_agent(self, deadline, cancel):
        self.events.append("stop_agent")

    def request_round_boundary(self, request_id, deadline, cancel):
        self.events.append("boundary_wait")

    def cancel_round_boundary(self, request_id, deadline, cancel):
        return True


class FakeFactory:
    def __init__(self):
        self.adapters = {}

    def __call__(self, spec):
        if spec.runtime_id not in self.adapters:
            self.adapters[spec.runtime_id] = FakeRuntimeAdapter(spec)
        return self.adapters[spec.runtime_id]


def _setup(tmp_path, *, clock=None, enabled=True, manual_only=False, duration=5):
    state = tmp_path / "run"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\nstate_dir="{state}"\n'
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n'
        f'corners=[{{id="watch-streak",adapter="watch_streak",game="watch-streak-view",'
        f'enabled={str(enabled).lower()},manual_only={str(manual_only).lower()},'
        f'duration_minutes={duration}}}]\n'
    )
    g = load_global(tmp_path, config)
    now = [time.time() if clock is None else clock]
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
            preflight_s=1.0,
            round_boundary_s=3.0,
            stop_agent_s=1.0,
            start_s=1.0,
            agent_start_s=1.0,
            cleanup_s=1.0,
            probe_s=0.3,
        ),
    )
    assert switch.start("robots").status == "succeeded"
    return g, now, factory, store, switch


def _corner(duration=5, **overrides):
    return Corner("watch-streak", "watch_streak", VIEW_NAME,
                  duration_minutes=duration, **overrides)


def _adapter(g, corner, switch, now, sleep):
    adapter = WatchStreakCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = sleep
    adapter.manager.poll_s = 1.0
    return adapter


def test_production_catalog_enables_watch_streak_for_the_automatic_rotation():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    catalog = load_catalog(g)
    row = next(c for c in catalog if c.id == "watch-streak")
    assert (row.adapter, row.game) == ("watch_streak", VIEW_NAME)
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 5
    assert row.duration_class == "very_short"
    assert row.audio_enabled is True
    assert row.fetch_on_start is False and row.target_matches is None


def test_watch_streak_catalog_row_requires_the_reviewed_identity_and_bounds(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n")
        return load_catalog(load_global(tmp_path, config))

    row = load('{id="watch-streak",adapter="watch_streak",game="watch-streak-view",enabled=false,manual_only=true}')
    assert len(row) == 1 and row[0].manual_only is True and row[0].duration_minutes is None
    assert row[0].audio_enabled is False
    assert load('{id="watch-streak",adapter="watch_streak",game="watch-streak-view",duration_minutes=5}')[0].duration_minutes == 5
    assert load('{id="watch-streak",adapter="watch_streak",game="watch-streak-view",audio_enabled=true}')[0].audio_enabled is True

    for bad in (
        '{id="watch",adapter="watch_streak",game="watch-streak-view"}',
        '{id="watch-streak",adapter="watch_streak",game="watch-view"}',
    ):
        with pytest.raises(CornerCatalogError, match="watch-streak"):
            load(bad)
    with pytest.raises(CornerCatalogError, match="fetch_on_start"):
        load('{id="watch-streak",adapter="watch_streak",game="watch-streak-view",fetch_on_start=true}')
    with pytest.raises(CornerCatalogError, match="audio_enabled"):
        load('{id="watch-streak",adapter="watch_streak",game="watch-streak-view",audio_enabled="yes"}')
    for duration in ("0", "15", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-14"):
            load(f'{{id="watch-streak",adapter="watch_streak",game="watch-streak-view",duration_minutes={duration}}}')


def test_watch_streak_adapter_rejects_an_unreviewed_identity_and_uses_the_catalog_duration(tmp_path):
    g, _now, _factory, _store, switch = _setup(tmp_path, duration=5)
    adapter = WatchStreakCornerAdapter(g, _corner(duration=5))
    assert adapter.manager.duration_minutes == 5
    assert adapter.manager.eligible() is True
    assert adapter.manager.resources_released() is True
    assert adapter.state_path.name == "watch_streak_corner.json"

    default = WatchStreakCornerAdapter(g, _corner(duration=None))
    assert default.manager.duration_minutes == DEFAULT_DURATION_MINUTES

    with pytest.raises(CornerExecutionError, match="identity"):
        WatchStreakCornerAdapter(g, Corner("watch-streak", "watch_streak", "other-view"))
    with pytest.raises(CornerExecutionError, match="identity"):
        WatchStreakCornerAdapter(g, _corner(live_eligible=True))
    with pytest.raises(WatchStreakCornerError, match="duration"):
        WatchStreakCornerManager(g, duration_minutes=MAX_DURATION_MINUTES + 1, coordinator=switch)


def test_watch_streak_adapter_carries_the_catalog_audio_opt_in(tmp_path):
    g, _now, _factory, _store, _switch = _setup(tmp_path, duration=5)
    assert WatchStreakCornerAdapter(g, _corner(duration=5)).manager.audio_enabled is False
    assert WatchStreakCornerAdapter(g, _corner(duration=5, audio_enabled=True)).manager.audio_enabled is True


def test_watch_streak_corner_runs_a_bounded_slot_then_restores_the_previous_game(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    manager = CornerRotationManager(
        g,
        clock=lambda: now[0],
        sleep=sleep,
        seed="watch-streak-test",
        adapter_factory=lambda gg, corner: _adapter(gg, corner, switch, now, sleep),
    )

    result = manager.tick()

    assert result["status"] == "ready"
    state = json.loads((Path(g.state_dir) / "watch_streak_corner.json").read_text())
    assert state["status"] == "completed" and state["end_reason"] == "duration"
    assert state["previous_runtime_identity"]["game"] == "robots"
    assert state["watch_streak_runtime_identity"]["game"] == VIEW_NAME
    assert state["ends_at"] - state["started_at"] == 300
    assert state["restored_runtime_identity"]["game"] == "robots"
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"
    assert canonical["active"]["runtime_id"] == state["restored_runtime_identity"]["runtime_id"]


def test_watch_streak_corner_manual_stop_restores_before_the_duration_bound(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)
    calls = {"sleep": 0}

    def sleep(seconds):
        now[0] += seconds
        calls["sleep"] += 1
        if calls["sleep"] == 5:
            path = Path(g.state_dir) / STOP_REQUEST_DIR / "watch_streak_corner.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "state_file": "watch_streak_corner.json", "requested_at": now[0],
            }))

    adapter = _adapter(g, _corner(), switch, now, sleep)
    request_id = str(uuid.uuid4())
    assert adapter.manager.run_rotation(request_id) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "manual"
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    assert not (Path(g.state_dir) / STOP_REQUEST_DIR / "watch_streak_corner.json").exists()


def test_watch_streak_corner_never_restores_over_an_operator_moved_runtime(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep)
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state(request_id)
    adapter.manager._save(state)
    assert adapter.manager._dispatch_start(state) is None
    view_identity = state["watch_streak_runtime_identity"]
    moved = switch.switch("nsnake", payload={"expected_source": view_identity})
    assert moved.status == "succeeded"

    assert adapter.manager.run_rotation(request_id) == "completed"
    saved = json.loads(adapter.state_path.read_text())
    assert saved["status"] == "interrupted"
    assert saved["end_reason"] == "operator-moved-during-watch-streak"
    final, _ = store.canonical.load()
    assert final["active"]["game"] == "nsnake"


def test_watch_streak_corner_stop_before_start_needs_no_game_switch(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep)
    path = Path(g.state_dir) / STOP_REQUEST_DIR / "watch_streak_corner.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state_file": "watch_streak_corner.json", "requested_at": now[0]}))

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "operator-stopped-before-start"
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"


def test_watch_streak_corner_announces_once_and_keeps_full_duration(tmp_path):
    g, now, _factory, _store, switch = _setup(tmp_path)
    calls = []

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=5, audio_enabled=True), switch, now, sleep)
    adapter.manager.announce = lambda g, *, request_id, audio_enabled: calls.append(
        (request_id, audio_enabled)
    ) or {"overlay": "skipped", "speech": "sent"}
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state(request_id)
    adapter.manager._save(state)

    assert adapter.manager._dispatch_start(state) is None
    assert calls == [(request_id, True)]
    assert state["announce_request_id"] == request_id
    assert state["overlay_announcements"] == {"sent": 0, "failed": 0, "skipped": 1}
    assert state["narration"] == {"enqueued": 1, "delivery_failed": 0, "skipped": 0}

    # A resumed owner never publishes the same ranking twice.
    adapter.manager._announce_once(state)
    assert calls == [(request_id, True)]


def test_a_failing_announcer_never_fails_the_corner(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    def boom(*_args, **_kwargs):
        raise RuntimeError("SECRET-ANNOUNCER-BODY")

    manager = CornerRotationManager(
        g,
        clock=lambda: now[0],
        sleep=sleep,
        seed="watch-streak-announce",
        adapter_factory=lambda gg, corner: _adapter(
            gg, _corner(audio_enabled=True), switch, now, sleep),
    )
    for adapter in manager.adapters.values():
        adapter.manager.announce = boom

    assert manager.tick()["status"] == "ready"
    state = json.loads((Path(g.state_dir) / "watch_streak_corner.json").read_text())
    assert state["status"] == "completed" and state["end_reason"] == "duration"
    assert state["narration"] == {"enqueued": 0, "delivery_failed": 1, "skipped": 0}
    assert "SECRET-ANNOUNCER-BODY" not in json.dumps(state)
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
