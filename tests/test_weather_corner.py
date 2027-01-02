"""Offline lifecycle checks for the opt-in weather corner."""
from __future__ import annotations

import json
import os
import sys
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.config import load_global
from docich.game_switch import GameSwitchCoordinator, GameSwitchStore, ReadinessTimeoutError, StepTimeouts
from docich.corner_adapters import WeatherCornerAdapter
from docich.corner_catalog import CornerCatalogError, load_catalog
from docich.corner_rotation import CornerRotationManager
from docich.weather_corner import WeatherCornerError, WeatherCornerManager


class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec, *, boundary=False, fail_readiness=False):
        self.spec = spec
        self.name = "program" if spec.game == "weather-view" else "cli"
        self.requires_round_boundary = boundary
        self.round_boundary_timeout_s = None
        self.fail_readiness = fail_readiness
        self.live = False
        self.events = []
        self.boundary_entered = threading.Event()
        self.boundary_release = threading.Event()
        if not boundary:
            # GameSwitch's optional boundary contract uses method absence to
            # mean no drain request is needed for this runtime.
            self.request_round_boundary = None

    def preflight(self, deadline, cancel):
        self.events.append("preflight")

    def materialize_runtime(self, deadline, cancel):
        self.live = True
        self.events.append("materialize")

    def readiness(self, deadline, cancel):
        self.events.append("readiness")
        if self.fail_readiness:
            self.fail_readiness = False
            raise ReadinessTimeoutError("synthetic readiness failure")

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
        self.boundary_entered.set()
        while not self.boundary_release.wait(0.01):
            if cancel.is_set() or time.monotonic() >= deadline:
                raise ReadinessTimeoutError("synthetic boundary timeout")
        self.events.append("boundary_ack")

    def cancel_round_boundary(self, request_id, deadline, cancel):
        self.boundary_release.set()
        return True


class FakeFactory:
    def __init__(self, *, boundary_generation=None, fail_weather=False):
        self.boundary_generation = boundary_generation
        self.fail_weather = fail_weather
        self.adapters = {}

    def __call__(self, spec):
        key = spec.runtime_id
        if key not in self.adapters:
            adapter = FakeRuntimeAdapter(
                spec,
                boundary=(spec.game == "robots" and spec.generation == self.boundary_generation),
                fail_readiness=(self.fail_weather and spec.game == "weather-view"),
            )
            self.adapters[key] = adapter
        return self.adapters[key]


def _wait_for_boundary(adapter, *, timeout=30.0):
    """adapter が境界待ちへ到達するまで明示的に同期する。

    ``boundary_entered.wait(2.0)`` のような固定タイムアウトは、CI の高負荷で
    worker が境界へ到達する前に落ちてフレークする（#2264）。小ステップで
    ポーリングし、未到達のままタイムアウトしたら worker がどこまで進んだか
    （``adapter.events``）を添えて失敗させる。
    """
    deadline = time.monotonic() + timeout
    while not adapter.boundary_entered.is_set():
        if time.monotonic() >= deadline:
            raise AssertionError(
                "round boundary not entered within %.1fs (worker events so far: %r)"
                % (timeout, adapter.events)
            )
        adapter.boundary_entered.wait(0.05)
    return True


def _setup(tmp_path, *, fail_weather=False, duration=1, clock=None, boundary_generation=1):
    state = tmp_path / "run"
    soren = tmp_path / "soren"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\nstate_dir="{state}"\n'
        f'[webui]\nsoren_root="{soren}"\n'
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n'
        f'corners=[{{id="weather",adapter="weather",game="weather-view",enabled=true,duration_minutes={duration}}}]\n'
    )
    g = load_global(tmp_path, config)
    now = [time.time() if clock is None else clock]
    factory = FakeFactory(boundary_generation=boundary_generation, fail_weather=fail_weather)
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


def _weather_adapter(g, corner, switch, now, sleep):
    adapter = WeatherCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = sleep
    adapter.manager.poll_s = 1.0
    return adapter


def _weather_audio_view(now):
    from datetime import datetime, timedelta, time as daytime
    from docich import weather

    target_date = datetime.fromtimestamp(now, weather.JST).date()
    local_end = datetime.combine(target_date + timedelta(days=1), daytime(), weather.JST).timestamp()
    if local_end < now + 300:
        # The audio contract rejects a report whose expiry crosses the end of
        # its target day.  Near JST midnight a same-day fixture therefore
        # becomes invalid even though the 300s value itself is inside the
        # cache TTL.  A next-day report is a valid freshly issued forecast and
        # keeps this lifecycle test independent of the wall-clock date.
        target_date += timedelta(days=1)
    target = target_date.isoformat()
    issued = datetime.fromtimestamp(now - 60, weather.JST).isoformat()
    return {
        "schema_version": 1,
        "date": target,
        "generated_at": now - 1,
        "expires_at": now + 300,
        "server_now": now - 1,
        "attribution": weather.ATTRIBUTION,
        "source_url": weather.SOURCE,
        "terms_url": weather.TERMS,
        "cities": [
            {
                "city": city.name,
                "area_code": city.area,
                "station": city.station,
                "office": city.office,
                "date": target,
                "issued_at": issued,
                "weather": "晴れ",
                "high_c": 22,
                "low_c": 15,
                "pops": [
                    {"start": start, "end": start + 6, "percent": None}
                    for start in (0, 6, 12, 18)
                ],
                "source_url": f"{weather.SOURCE}#area_type=offices&area_code={city.office}",
            }
            for city in weather.CITIES
        ],
    }


class FakeWeatherAudioPort:
    def __init__(self, clock, *, auto_play=False):
        from docich.weather_audio import build_weather_audio_receipt

        self.clock = clock
        self.auto_play = auto_play
        self.receipts = {}
        self.enqueued = []
        self.interrupted = []
        self._build_receipt = build_weather_audio_receipt

    def _receipt(self, request, status, reason=None):
        return self._build_receipt(
            request, status=status, recorded_at=self.clock(), reason=reason,
        )

    def enqueue_weather_audio(self, request):
        self.enqueued.append(dict(request))
        status = "played" if self.auto_play else "queued"
        receipt = self._receipt(request, status)
        self.receipts[request["item_key"]] = receipt
        return receipt

    def get_weather_audio_receipt(self, item_key):
        return self.receipts.get(item_key)

    def interrupt_weather_audio(self, item_key):
        self.interrupted.append(item_key)
        request = next(item for item in self.enqueued if item["item_key"] == item_key)
        receipt = self._receipt(request, "rejected", "player_rejected")
        self.receipts[item_key] = receipt
        return receipt

    def finish(self, item_key, status="played"):
        request = next(item for item in self.enqueued if item["item_key"] == item_key)
        reason = None
        if status == "rejected":
            reason = "player_rejected"
        elif status == "interrupted":
            reason = "playback_interrupted"
        receipt = self._receipt(request, status, reason)
        self.receipts[item_key] = receipt


def _gated_real_consumer_wrapper(tmp_path):
    wrapper = tmp_path / "soren-wrapper" / "lib" / "weather_audio_consumer.py"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text(
        "import importlib.util, os, sys, time\n"
        "from pathlib import Path\n"
        "spec = importlib.util.spec_from_file_location('weather_audio_consumer', os.environ['WEATHER_HELPER_PATH'])\n"
        "consumer = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(consumer)\n"
        "class TestOnlyProcessGroupPermissionDenied(PermissionError): pass\n"
        "real_killpg = consumer.os.killpg\n"
        "def marked_killpg(pid, sig):\n"
        "    try:\n"
        "        return real_killpg(pid, sig)\n"
        "    except PermissionError as exc:\n"
        "        Path(os.environ['WEATHER_TEST_PERMISSION_MARKER']).write_text(\n"
        "            'TestOnlyProcessGroupPermissionDenied', encoding='utf-8')\n"
        "        raise TestOnlyProcessGroupPermissionDenied(\n"
        "            'test observed process-group stop denial') from exc\n"
        "consumer.os.killpg = marked_killpg\n"
        "monitor = consumer._monitor_runtime_matches\n"
        "def gated_monitor(canonical, request):\n"
        "    ready = Path(os.environ['WEATHER_MONITOR_READY'])\n"
        "    if not ready.exists():\n"
        "        ready.write_text('ready')\n"
        "        release = Path(os.environ['WEATHER_MONITOR_RELEASE'])\n"
        "        deadline = time.monotonic() + 10\n"
        "        while not release.exists() and time.monotonic() < deadline:\n"
        "            time.sleep(0.005)\n"
        "    return monitor(canonical, request)\n"
        "consumer._monitor_runtime_matches = gated_monitor\n"
        "raise SystemExit(consumer.main(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    return wrapper


def test_weather_catalog_is_disabled_by_default_and_requires_bounded_duration(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[corner_rotation]\ncorners=[{id="weather",adapter="weather",game="weather-view"}]\n')
    catalog = load_catalog(load_global(tmp_path, config))
    assert len(catalog) == 1
    assert catalog[0].enabled is False
    assert catalog[0].duration_minutes is None
    assert catalog[0].audio_enabled is False

    config.write_text(
        '[corner_rotation]\ncorners=[{id="weather",adapter="weather",game="weather-view",'
        'audio_enabled=true}]\n'
    )
    assert load_catalog(load_global(tmp_path, config))[0].audio_enabled is True

    config.write_text('[corner_rotation]\ncorners=[{id="weather",adapter="weather",game="weather-view",enabled=true}]\n')
    with pytest.raises(CornerCatalogError, match="duration_minutes"):
        load_catalog(load_global(tmp_path, config))

    for duration in (0, 15, True, 1.5):
        literal = str(duration).lower() if isinstance(duration, bool) else str(duration)
        config.write_text(
            '[corner_rotation]\ncorners=[{id="weather",adapter="weather",game="weather-view",'
            f'enabled=true,duration_minutes={literal}}}]\n'
        )
        with pytest.raises(CornerCatalogError, match="weather"):
            load_catalog(load_global(tmp_path, config))

    config.write_text(
        '[corner_rotation]\ncorners=[{id="weather",adapter="weather",game="weather-view",'
        'audio_enabled="yes"}]\n'
    )
    with pytest.raises(CornerCatalogError):
        load_catalog(load_global(tmp_path, config))

    config.write_text(
        '[corner_rotation]\ncorners=[{id="normal",adapter="game",game="robots",'
        'audio_enabled=true}]\n'
    )
    with pytest.raises(CornerCatalogError, match="weather adapter"):
        load_catalog(load_global(tmp_path, config))


def test_weather_audio_sends_one_item_at_a_time_and_reuses_receipt_after_restart(tmp_path, monkeypatch):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, store, switch = _setup(tmp_path, clock=fixed, boundary_generation=None)
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0])
    manager = WeatherCornerManager(
        g, duration_minutes=1, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0],
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None

    manager._advance_audio_delivery(state)
    first = port.enqueued[0]
    assert first["item_index"] == 0
    assert len(port.enqueued) == 1

    # A restarted owner first reads the durable receipt and does not enqueue
    # the same item a second time.
    resumed = WeatherCornerManager(
        g, duration_minutes=1, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0],
    )
    resumed_state = resumed._read_state()
    resumed._advance_audio_delivery(resumed_state)
    assert len(port.enqueued) == 1

    port.finish(first["item_key"])
    resumed._advance_audio_delivery(resumed_state)
    assert resumed_state["audio_delivery"]["next_index"] == 1
    resumed._advance_audio_delivery(resumed_state)
    assert [item["item_index"] for item in port.enqueued] == [0, 1]

    # Manual restore interrupts just the current weather item before asking
    # GameSwitch to restore the previous runtime.
    assert resumed._restore(resumed_state, end_reason="manual") == "completed"
    final_state = resumed._read_state()
    assert final_state["audio_delivery"]["status"] == "stopped"
    assert port.interrupted == [port.enqueued[1]["item_key"]]
    final, _ = store.canonical.load()
    assert final["phase"] == "ready" and final["active"]["game"] == "robots"


def test_weather_audio_marks_complete_only_after_all_thirteen_played_receipts(tmp_path, monkeypatch):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, _switch = _setup(tmp_path, clock=fixed, boundary_generation=None)
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0], auto_play=True)
    manager = WeatherCornerManager(
        g, duration_minutes=1, audio_enabled=True, audio_port=port,
        clock=lambda: now[0],
    )
    state = {
        "rotation_request_id": str(uuid.uuid4()),
        "weather_runtime_identity": {
            "game": "weather-view", "runtime_id": "g2-a1b2c3d4",
            "generation": 2, "lease_id": str(uuid.uuid4()),
        },
    }
    for _ in range(13):
        manager._advance_audio_delivery(state)
    assert [item["item_index"] for item in port.enqueued] == list(range(13))
    assert state["audio_delivery"]["status"] == "completed"
    assert state["audio_delivery"]["next_index"] == 13


def test_weather_corner_focus_sequence_finishes_as_soon_as_all_audio_is_played(
    tmp_path, monkeypatch,
):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, switch = _setup(
        tmp_path, duration=4, clock=fixed, boundary_generation=None,
    )
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0], auto_play=True)

    def sleep(seconds):
        now[0] += seconds

    manager = WeatherCornerManager(
        g, duration_minutes=4, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0], sleep=sleep, poll_s=0.25,
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    started = now[0]

    assert manager._wait_and_restore(state) == "completed"

    final = manager._read_state()
    assert [item["item_index"] for item in port.enqueued] == list(range(13))
    assert final["audio_delivery"]["status"] == "completed"
    assert final["audio_delivery"]["next_index"] == 13
    assert final["end_reason"] == "audio-completed"
    assert now[0] - started < 4 * 60


def test_weather_corner_extends_past_duration_while_audio_is_still_playing(
    tmp_path, monkeypatch,
):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, switch = _setup(
        tmp_path, duration=4, clock=fixed, boundary_generation=None,
    )
    forecast = _weather_audio_view(now[0])
    forecast["expires_at"] = now[0] + 899
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)

    class SlowWeatherAudioPort(FakeWeatherAudioPort):
        def __init__(self, clock, seconds=30.0):
            super().__init__(clock)
            self.seconds = seconds
            self.played_at = {}

        def enqueue_weather_audio(self, request):
            self.enqueued.append(dict(request))
            receipt = self._receipt(request, "queued")
            self.receipts[request["item_key"]] = receipt
            self.played_at[request["item_key"]] = self.clock() + self.seconds
            return receipt

        def get_weather_audio_receipt(self, item_key):
            receipt = self.receipts.get(item_key)
            if (receipt is not None and receipt["status"] == "queued"
                    and self.clock() >= self.played_at[item_key]):
                request = next(
                    item for item in self.enqueued if item["item_key"] == item_key
                )
                receipt = self._receipt(request, "played")
                self.receipts[item_key] = receipt
            return receipt

    port = SlowWeatherAudioPort(lambda: now[0])
    manager = WeatherCornerManager(
        g, duration_minutes=4, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds), poll_s=0.25,
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    state.update(
        started_at=now[0], ends_at=now[0] + 4 * 60,
        hard_ends_at=now[0] + 14 * 60,
        forecast_expires_at=forecast["expires_at"],
    )
    manager._save(state)
    started = now[0]

    assert manager._wait_and_restore(state) == "completed"

    final = manager._read_state()
    assert [item["item_index"] for item in port.enqueued] == list(range(13))
    assert final["audio_delivery"]["status"] == "completed"
    assert final["end_reason"] == "audio-completed"
    assert now[0] - started > 4 * 60
    assert now[0] - started < 14 * 60


def test_weather_corner_hard_stops_at_max_duration_when_audio_never_advances(
    tmp_path, monkeypatch,
):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, switch = _setup(
        tmp_path, duration=4, clock=fixed, boundary_generation=None,
    )
    forecast = _weather_audio_view(now[0])
    forecast["expires_at"] = now[0] + 899
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0])
    manager = WeatherCornerManager(
        g, duration_minutes=4, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds), poll_s=0.25,
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    state.update(
        started_at=now[0], ends_at=now[0] + 4 * 60,
        hard_ends_at=now[0] + 14 * 60,
        forecast_expires_at=forecast["expires_at"],
    )
    manager._save(state)
    started = now[0]

    assert manager._wait_and_restore(state) == "completed"

    final = manager._read_state()
    assert final["audio_delivery"]["status"] == "stopped"
    assert final["end_reason"] == "max-duration"
    assert now[0] - started >= 14 * 60 - 1
    assert now[0] - started <= 14 * 60 + 1
    assert len(port.enqueued) == 1


def test_weather_corner_restores_after_terminal_audio_failure_without_deadlock(
    tmp_path, monkeypatch,
):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, switch = _setup(
        tmp_path, duration=4, clock=fixed, boundary_generation=None,
    )
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0])
    manager = WeatherCornerManager(
        g, duration_minutes=4, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        poll_s=0.25,
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    # GameSwitch receipts use the wall clock; align the owner projection with
    # the test clock so this test exercises the fallback instead of ending by duration.
    state.update(started_at=now[0], ends_at=now[0] + 4 * 60,
                 forecast_expires_at=now[0] + 300)
    manager._save(state)
    started = now[0]

    delivery = manager._prepare_audio_delivery(state)
    queued = port.enqueue_weather_audio(delivery["requests"][0])
    assert queued["status"] == "queued"
    port.finish(delivery["requests"][0]["item_key"], "rejected")

    assert manager._wait_and_restore(state) == "completed"
    final = manager._read_state()
    assert final["audio_delivery"]["status"] == "stopped"
    assert final["end_reason"] == "audio-unavailable"
    assert weather_corner.FALLBACK_SILENT_DURATION_S - 0.5 <= now[0] - started
    assert now[0] - started <= weather_corner.FALLBACK_SILENT_DURATION_S + 0.5
    assert len(port.enqueued) == 1


def _active_weather_audio_state(tmp_path, monkeypatch, *, duration=4):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, switch = _setup(
        tmp_path, duration=duration, clock=fixed, boundary_generation=None,
    )
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0])
    manager = WeatherCornerManager(
        g, duration_minutes=duration, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds), poll_s=0.25,
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    state.update(started_at=now[0], ends_at=now[0] + duration * 60,
                 forecast_expires_at=now[0] + 300)
    manager._save(state)
    return weather_corner, manager, state, port, now


def test_weather_corner_failed_audio_delivery_uses_the_silent_fallback_window(
    tmp_path, monkeypatch,
):
    weather_corner, manager, state, port, now = _active_weather_audio_state(
        tmp_path, monkeypatch,
    )
    delivery = manager._prepare_audio_delivery(state)
    state["audio_delivery"] = {
        "status": "failed", "execution_id": delivery["execution_id"],
        "requests": [], "next_index": 0, "reason": "request-invalid",
    }
    manager._save(state)
    started = now[0]

    assert manager._wait_and_restore(state) == "completed"

    final = manager._read_state()
    assert final["audio_delivery"]["status"] == "failed"
    assert final["audio_delivery"]["reason"] == "request-invalid"
    assert final["end_reason"] == "audio-unavailable"
    assert weather_corner.FALLBACK_SILENT_DURATION_S - 0.5 <= now[0] - started
    assert now[0] - started <= weather_corner.FALLBACK_SILENT_DURATION_S + 0.5
    assert port.enqueued == []


def test_weather_silent_fallback_manual_stop_takes_priority(tmp_path, monkeypatch):
    weather_corner, manager, state, _port, now = _active_weather_audio_state(
        tmp_path, monkeypatch,
    )
    delivery = manager._prepare_audio_delivery(state)
    port_request = delivery["requests"][0]
    assert manager.audio_port.enqueue_weather_audio(port_request)["status"] == "queued"
    manager.audio_port.finish(port_request["item_key"], "rejected")
    assert manager.stop() == "queued"
    started = now[0]

    assert manager._wait_and_restore(state) == "completed"

    final = manager._read_state()
    assert final["end_reason"] == "manual"
    assert now[0] - started < weather_corner.FALLBACK_SILENT_DURATION_S


def test_weather_silent_fallback_forecast_expiry_takes_priority(tmp_path, monkeypatch):
    weather_corner, manager, state, _port, now = _active_weather_audio_state(
        tmp_path, monkeypatch,
    )
    delivery = manager._prepare_audio_delivery(state)
    port_request = delivery["requests"][0]
    assert manager.audio_port.enqueue_weather_audio(port_request)["status"] == "queued"
    manager.audio_port.finish(port_request["item_key"], "rejected")

    def expired_view(_path, clock=None):
        raise weather_corner.WeatherError("synthetic expiry")

    monkeypatch.setattr(weather_corner, "read_view", expired_view)
    started = now[0]

    assert manager._wait_and_restore(state) == "completed"

    final = manager._read_state()
    assert final["end_reason"] == "forecast-expired"
    assert now[0] == started


@pytest.mark.parametrize(
    ("status", "reason"),
    [("rejected", "player_rejected"), ("interrupted", "playback_interrupted")],
)
def test_weather_audio_stops_after_any_non_played_terminal_receipt(
    tmp_path, monkeypatch, status, reason,
):
    import datetime as dt
    import docich.weather_corner as weather_corner

    fixed = dt.datetime(2026, 10, 2, 12, tzinfo=dt.timezone.utc).timestamp()
    g, now, _factory, _store, _switch = _setup(tmp_path, clock=fixed, boundary_generation=None)
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    port = FakeWeatherAudioPort(lambda: now[0])
    manager = WeatherCornerManager(
        g, duration_minutes=1, audio_enabled=True, audio_port=port,
        clock=lambda: now[0],
    )
    state = {
        "rotation_request_id": str(uuid.uuid4()),
        "weather_runtime_identity": {
            "game": "weather-view", "runtime_id": "g2-a1b2c3d4",
            "generation": 2, "lease_id": str(uuid.uuid4()),
        },
    }
    manager._advance_audio_delivery(state)
    port.finish(port.enqueued[0]["item_key"], status)
    manager._advance_audio_delivery(state)
    assert state["audio_delivery"]["status"] == "stopped"
    assert state["audio_delivery"]["reason"] == f"{status}:{reason}"
    assert len(port.enqueued) == 1


def test_restore_waits_for_pinned_consumer_stop_ack_after_lost_response_and_resume(
    tmp_path, monkeypatch,
):
    import datetime as dt
    import docich.weather_corner as weather_corner
    from docich.soren_weather_audio import SharedWeatherAudioError, SorenWeatherAudioPort

    soren_root = ROOT
    helper = ROOT / "src" / "docich" / "weather_audio_consumer.py"
    monkeypatch.setenv("DOCICH_ROOT", str(ROOT))
    wrapper = _gated_real_consumer_wrapper(tmp_path)
    queue = tmp_path / "shared-queue"
    queue.mkdir()
    fixed = dt.datetime.fromtimestamp(time.time(), dt.timezone.utc).timestamp()
    g, now, _factory, store, switch = _setup(
        tmp_path, clock=fixed, boundary_generation=None,
    )
    forecast = _weather_audio_view(now[0])
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: forecast)
    ready = tmp_path / "consumer-monitor-ready"
    release = tmp_path / "consumer-monitor-release"
    monkeypatch.setenv("WEATHER_HELPER_PATH", str(helper))
    monkeypatch.setenv("WEATHER_MONITOR_READY", str(ready))
    monkeypatch.setenv("WEATHER_MONITOR_RELEASE", str(release))
    permission_marker = tmp_path / "consumer-stop-permission.marker"
    monkeypatch.setenv("WEATHER_TEST_PERMISSION_MARKER", str(permission_marker))
    port = SorenWeatherAudioPort(
        soren_root, g.state_dir, queue_dir=queue,
        timeout_s=2, interrupt_wait_s=0.12,
        clock=lambda: now[0], helper_path=wrapper,
    )
    manager = WeatherCornerManager(
        g, duration_minutes=1, coordinator=switch, audio_enabled=True,
        audio_port=port, clock=lambda: now[0],
    )
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    delivery = manager._prepare_audio_delivery(state)
    request = delivery["requests"][0]
    queued = port.enqueue_weather_audio(request)
    assert queued["status"] == "queued"
    item_path = next(queue.glob("*_00_weather_audio_item.txt"))
    playing_path = item_path.with_suffix(".playing")
    item_path.rename(playing_path)

    context_path = Path(g.state_dir) / "game_switch.json"
    helper_env = {
        **os.environ,
        "SOREN_ACTIVE_GAME_CONTEXT_FILE": str(context_path),
        "COMMENT_QUEUE_DIR": str(queue),
        "ELOOP_LIB_DIR": str(soren_root),
    }
    plan = subprocess.run(
        [sys.executable, str(helper), "plan", "--queue-dir", str(queue),
         str(playing_path), "1"],
        cwd=tmp_path, env=helper_env, capture_output=True, text=True,
    )
    assert plan.returncode == 0, plan.stderr
    dummy = tmp_path / "long_lived_dummy.py"
    dummy.write_text(
        "import pathlib, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text('started')\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )
    sentinel = tmp_path / "dummy-player-started"
    player = subprocess.Popen(
        [sys.executable, str(wrapper), "play", "--queue-dir", str(queue),
         str(playing_path), "--", sys.executable, str(dummy), str(sentinel)],
        cwd=tmp_path, env=helper_env | {
            "WEATHER_HELPER_PATH": str(helper),
            "WEATHER_MONITOR_READY": str(ready),
            "WEATHER_MONITOR_RELEASE": str(release),
        }, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    deadline = time.monotonic() + 3
    try:
        while (not sentinel.exists() or not ready.exists()) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sentinel.exists() and ready.exists(), "pinned helper did not reach the gated player monitor"

        real_run = port._run_json
        lost_response = [False]

        def lose_first_interrupt_response(operation, *args):
            result = real_run(operation, *args)
            if operation == "interrupt" and not lost_response[0]:
                lost_response[0] = True
                raise SharedWeatherAudioError("simulated lost interrupt response")
            return result

        port._run_json = lose_first_interrupt_response
        with pytest.raises(WeatherCornerError, match="termination is unconfirmed"):
            manager._restore(state, end_reason="manual")
        assert lost_response[0]
        persisted = manager._read_state()
        assert persisted["audio_delivery"]["status"] == "stopping"
        receipt = port.get_weather_audio_receipt(request["item_key"])
        assert receipt["status"] == "interrupted"
        assert port._get_quiescence(request["item_key"])["quiescent"] is False
        assert player.poll() is None and not Path(str(sentinel) + ".completed").exists()
        canonical, _missing = store.canonical.load()
        assert canonical["active"]["game"] == "weather-view"
        assert canonical["active"]["runtime_id"] == state["weather_runtime_identity"]["runtime_id"]

        release.write_text("release", encoding="utf-8")
        stdout, stderr = player.communicate(timeout=5)
        if (player.returncode == 1 and permission_marker.is_file()
                and permission_marker.read_text(encoding="utf-8") == "TestOnlyProcessGroupPermissionDenied"):
            state = port._get_quiescence(request["item_key"])
            assert state["quiescent"] is False
            canonical, _missing = store.canonical.load()
            assert canonical["active"]["game"] == "weather-view"
            if os.environ.get("WEATHER_TEST_REQUIRE_PROCESS_GROUP_STOP") == "1":
                pytest.fail("CI forbids skipping after an observed process-group stop PermissionError")
            pytest.skip("sandbox denied process-group stop; GameSwitch restore stayed blocked")
        assert player.returncode == 74, stderr or stdout
        assert port._get_quiescence(request["item_key"])["quiescent"] is True

        resumed = WeatherCornerManager(
            g, duration_minutes=1, coordinator=switch, audio_enabled=True,
            audio_port=port, clock=lambda: now[0],
        )
        resumed_state = resumed._read_state()
        assert resumed_state["audio_delivery"]["status"] == "stopping"
        assert resumed._restore(resumed_state, end_reason="manual") == "completed"
        final = resumed._read_state()
        assert final["audio_delivery"]["status"] == "stopped"
        canonical, _missing = store.canonical.load()
        assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"
    finally:
        release.write_text("release", encoding="utf-8")
        if player.poll() is None:
            player.terminate()
            player.communicate(timeout=5)


def test_weather_runtime_announces_its_own_view_and_the_restored_game(tmp_path, monkeypatch):
    import docich.stream_category as stream_category

    calls = []
    monkeypatch.setattr(stream_category, "commit_hook", lambda _g: calls.append)
    manager = WeatherCornerManager(SimpleNamespace(state_dir=tmp_path), duration_minutes=1)
    manager.coordinator.post_commit("weather-view")
    manager.coordinator.post_commit("robots")
    assert calls == ["weather-view", "robots"]


def test_weather_corner_waits_for_game_boundary_then_restores_under_program_slot(tmp_path, monkeypatch):
    from docich import hanjuku_predictions
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path)
    monkeypatch.setattr(hanjuku_predictions, "tick", lambda _g: None)
    monkeypatch.setattr(
        weather_corner,
        "read_view",
        lambda _path, clock=None: {"expires_at": now[0] + 900},
    )
    def sleep(seconds):
        now[0] += seconds

    manager = CornerRotationManager(
        g,
        clock=lambda: now[0],
        sleep=sleep,
        seed="weather-test",
        adapter_factory=lambda _g, corner: _weather_adapter(g, corner, switch, now, sleep),
    )
    result_box = []
    errors = []

    def run():
        try:
            result_box.append(manager.tick())
        except Exception as exc:  # surfaced in the main test thread
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    old = factory.adapters[next(key for key in factory.adapters if "g1-" in key)]
    try:
        assert _wait_for_boundary(old)
        canonical, _ = store.canonical.load()
        assert canonical["phase"] == "draining"
        assert old.live is True
        assert "cleanup" not in old.events
        assert not any(a.spec.game == "weather-view" and a.live for a in factory.adapters.values())

        registry = Path(g.webui.soren_root) / "tmp/state/docich_program_active.json"
        assert json.loads(registry.read_text())["owner_state"].endswith("weather_corner.json")
        old.boundary_release.set()
        worker.join(30.0)
    finally:
        # アサーション失敗時も worker を解放して join する（スレッドをリークさせない）
        old.boundary_release.set()
        worker.join(30.0)
    assert not worker.is_alive()
    assert errors == [], (
        errors,
        json.loads((Path(g.state_dir) / "weather_corner.json").read_text()),
        store.canonical.load()[0],
    )
    assert result_box[0]["status"] == "ready"
    state = json.loads((Path(g.state_dir) / "weather_corner.json").read_text())
    assert state["status"] == "completed"
    assert state["end_reason"] == "duration"
    assert state["previous_runtime_identity"]["lease_id"] is not None
    assert state["weather_runtime_identity"]["runtime_id"] != state["previous_runtime_identity"]["runtime_id"]
    assert state["restored_runtime_identity"]["game"] == "robots"
    assert state["restored_runtime_identity"]["generation"] > state["previous_runtime_identity"]["generation"]
    assert state["restored_runtime_identity"]["lease_id"]
    final, _ = store.canonical.load()
    assert final["phase"] == "ready"
    assert final["active"]["game"] == "robots"
    assert final["active"]["runtime_id"] == state["restored_runtime_identity"]["runtime_id"]
    assert final["active"]["lease_id"] == state["restored_runtime_identity"]["lease_id"]
    assert old.events.index("boundary_ack") < old.events.index("stop_agent")
    assert old.events.index("stop_agent") < old.events.index("cleanup")


def test_failed_weather_readiness_reconciles_only_the_exact_game_switch_rollback(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path, fail_weather=True, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: {"expires_at": now[0] + 900})
    adapter = WeatherCornerAdapter(g, SimpleNamespace(duration_minutes=1))
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    request_id = str(uuid.uuid4())
    with pytest.raises(WeatherCornerError, match="did not succeed"):
        adapter.run({"request_id": request_id})
    assert adapter.reconcile_failed_start(request_id) is True
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "switch-terminal-before-corner-active"
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready"
    assert canonical["active"]["game"] == "robots"
    assert canonical["active"]["runtime_id"] != state["previous_runtime_identity"]["runtime_id"]
    assert canonical["active"]["generation"] > state["previous_runtime_identity"]["generation"]
    assert not any(a.spec.game == "weather-view" and a.live for a in factory.adapters.values())


def _failing_rollback_factory(monkeypatch, factory):
    """Make a *replace-mode* rollback of the previous game fail on demand.

    The fake rollback restores the previous game as a fresh generation, so the
    failure has to be injected on the newly created adapter rather than on the
    original one.  ``robots_restore_fails[0]`` toggles it.
    """
    robots_restore_fails = [True]
    original_call = type(factory).__call__

    def failing_call(self, spec):
        adapter = original_call(self, spec)
        if (robots_restore_fails[0] and spec.game == "robots"
                and spec.generation > 1):
            adapter.fail_readiness = True
        return adapter

    monkeypatch.setattr(type(factory), "__call__", failing_call)
    return robots_restore_fails


def test_rollback_failed_start_terminalizes_only_after_the_previous_game_is_restored(tmp_path, monkeypatch):
    """A start whose own rollback failed must still be recoverable.

    Reproduces the prod latch: the corner start fails and its own rollback
    fails too (``rollback_failed``), so game-switch is left ``failed`` with
    the previous runtime retained.  A later reviewed recovery restores the
    previous game; only then may the corner slot be terminalized.  While the
    plane still needs recovery the slot stays latched.
    """
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path, fail_weather=True, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: {"expires_at": now[0] + 900})
    adapter = WeatherCornerAdapter(g, SimpleNamespace(duration_minutes=1))
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    robots_restore_fails = _failing_rollback_factory(monkeypatch, factory)

    request_id = str(uuid.uuid4())
    with pytest.raises(WeatherCornerError):
        adapter.run({"request_id": request_id})
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "failed"
    assert state["last_error_code"] == "rollback_failed"
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "failed"
    assert canonical["previous"]["game"] == "robots"
    receipt = store.receipts.load(request_id)
    assert receipt["status"] == "failed"
    assert receipt["result"]["error_code"] == "rollback_failed"

    # A canonical that still needs recovery is not proof of anything.
    assert adapter.reconcile_failed_start(request_id) is False
    assert json.loads(adapter.state_path.read_text())["status"] == "failed"

    # A later reviewed recovery restores the previous game.
    robots_restore_fails[0] = False
    assert switch.recover().status in {"succeeded", "rolled_back"}
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready"
    assert canonical["active"]["game"] == "robots"
    assert canonical["candidate"] is None
    assert canonical["previous"] is None
    assert not canonical.get("retiring")

    assert adapter.reconcile_failed_start(request_id) is True
    final = json.loads(adapter.state_path.read_text())
    assert final["status"] == "interrupted"
    assert final["end_reason"] == "switch-terminal-before-corner-active"
    assert final["completed_at"] == state["completed_at"]
    # The terminal failed receipt is the evidence and is never rewritten.
    assert store.receipts.load(request_id)["status"] == "failed"
    # A repeat is a harmless no-op: the slot is already terminal and the
    # recorded completion is never rewritten.
    assert adapter.reconcile_failed_start(request_id) is False
    assert json.loads(adapter.state_path.read_text())["completed_at"] == state["completed_at"]
    assert json.loads(adapter.state_path.read_text())["end_reason"] == "switch-terminal-before-corner-active"


def test_rollback_failed_start_stays_latched_until_the_previous_game_owns_the_canonical(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path, fail_weather=True, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: {"expires_at": now[0] + 900})
    adapter = WeatherCornerAdapter(g, SimpleNamespace(duration_minutes=1))
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    robots_restore_fails = _failing_rollback_factory(monkeypatch, factory)

    request_id = str(uuid.uuid4())
    with pytest.raises(WeatherCornerError):
        adapter.run({"request_id": request_id})
    assert json.loads(adapter.state_path.read_text())["status"] == "failed"

    # Whatever the plane ends up owning, it must be the previous game.
    robots_restore_fails[0] = False
    assert switch.recover().status in {"succeeded", "rolled_back"}
    assert switch.switch("nethack").status == "succeeded"
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "nethack"
    assert adapter.reconcile_failed_start(request_id) is False
    assert json.loads(adapter.state_path.read_text())["status"] == "failed"


def test_rollback_failed_start_stays_latched_with_a_lingering_previous_runtime(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path, fail_weather=True, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: {"expires_at": now[0] + 900})
    adapter = WeatherCornerAdapter(g, SimpleNamespace(duration_minutes=1))
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    robots_restore_fails = _failing_rollback_factory(monkeypatch, factory)

    request_id = str(uuid.uuid4())
    with pytest.raises(WeatherCornerError):
        adapter.run({"request_id": request_id})
    robots_restore_fails[0] = False
    assert switch.recover().status in {"succeeded", "rolled_back"}
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    # Something from the failed switch is still in flight: a retained previous
    # runtime must keep the slot latched even though a stable ready owner is
    # present (the on-disk validator forbids this shape, so inject it).
    from unittest.mock import patch

    lingering = dict(canonical)
    lingering["previous"] = dict(canonical["active"])
    with patch.object(adapter.manager.store.canonical, "load", return_value=(lingering, False)):
        assert adapter.reconcile_failed_start(request_id) is False
    assert json.loads(adapter.state_path.read_text())["status"] == "failed"


def _weather_rolled_back_setup(tmp_path, code=None):
    """Craft the #2187 shape for the weather view corner.

    The start switch exceeded its request-wide deadline, so game-switch ran the
    switch's own rollback and finished the receipt as ``rolled_back`` with
    ``error_code="timeout"``. The weather view never became active and only the
    previous game (``robots``) owns the canonical.
    """
    from docich.game_switch import ERROR_TIMEOUT
    from docich.weather_corner import WEATHER_VIEW_NAME

    if code is None:
        code = ERROR_TIMEOUT
    g, _now, _factory, store, switch = _setup(tmp_path)
    manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch)
    canonical, _ = store.canonical.load()
    previous_identity = {
        key: canonical["active"][key]
        for key in ("game", "runtime_id", "generation", "lease_id")
    }
    request_id = str(uuid.uuid4())
    manager._save({
        "schema_version": 1,
        "game": WEATHER_VIEW_NAME,
        "status": "failed",
        "rotation_request_id": request_id,
        "start_request_id": request_id,
        "switch_request_id": request_id,
        "previous_game": previous_identity["game"],
        "previous_runtime_identity": previous_identity,
        "requested_at": 1000.0,
        "completed_at": 1001.0,
        "last_error_code": code,
    })
    accepted = store.accept_request(request_id, "switch", WEATHER_VIEW_NAME)
    result = {
        "request_id": request_id,
        "operation": "switch",
        "status": "rolled_back",
        "from_game": previous_identity["game"],
        "to_game": WEATHER_VIEW_NAME,
        "generation": accepted.generation,
        "restored_generation": previous_identity["generation"],
        "error_code": code,
        "detail": "request-wide deadline exceeded; rollback restored the previous game",
        "cleanup_pending": False,
    }
    canonical, _ = store.canonical.load()
    canonical.update(phase="ready", operation=None, request_id=None, deadline_at=None,
                     candidate=None, previous=None, retiring=[],
                     next_generation=accepted.generation + 1,
                     last_result=result)
    store.canonical.save(canonical)
    store.finish_request(request_id, "rolled_back", result)
    return manager, request_id, switch, store


def test_rolled_back_start_timeout_terminalizes_the_previous_game(tmp_path):
    """#2187: a deadline timeout that rolled back must clear the slot."""
    manager, request_id, _switch, store = _weather_rolled_back_setup(tmp_path)

    assert manager.reconcile_failed_start(request_id) is True

    state = json.loads(manager.state_path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "switch-terminal-before-corner-active"
    assert state["completed_at"] == 1001.0
    assert state["rotation_request_id"] == request_id
    assert store.receipts.load(request_id)["status"] == "rolled_back"


def test_rolled_back_start_stays_latched_for_an_unreviewed_error_code(tmp_path):
    """Widening must stay bounded: only reviewed switch-start codes qualify."""
    manager, request_id, _switch, _store = _weather_rolled_back_setup(
        tmp_path, code="an_unreviewed_error_code"
    )

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.state_path.read_text())["status"] == "failed"


def test_rolled_back_start_timeout_stays_latched_when_another_game_owns_the_canonical(tmp_path):
    from docich.game_switch import runtime_names

    manager, request_id, _switch, store = _weather_rolled_back_setup(tmp_path)

    # Whatever the plane ends up owning, it must be the previous game.
    names = runtime_names(2)
    canonical, _ = store.canonical.load()
    canonical["active"] = {
        "game": "nethack", "runtime_id": "g2-abcdef", "generation": 2,
        "lease_id": str(uuid.uuid4()), "adapter": "cli",
        "game_window": names.game_window, "agent_window": names.agent_window,
        "adapter_session": names.adapter_session,
        "started_at": "2026-10-07T05:20:00Z",
    }
    canonical["next_generation"] = 3
    store.canonical.save(canonical)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.state_path.read_text())["status"] == "failed"


def test_rolled_back_start_timeout_stays_latched_while_cleanup_is_pending(tmp_path):
    manager, request_id, _switch, store = _weather_rolled_back_setup(tmp_path)
    receipt = store.receipts.load(request_id)
    receipt["result"]["cleanup_pending"] = True
    store.receipts.save(receipt)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.state_path.read_text())["status"] == "failed"


def test_weather_never_restores_over_an_operator_moved_runtime(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path, boundary_generation=None)
    expired = [False]
    def read_view(_path, clock=None):
        if expired[0]:
            raise weather_corner.WeatherError("synthetic expiry")
        return {"expires_at": now[0] + 900}
    monkeypatch.setattr(weather_corner, "read_view", read_view)
    manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch, clock=lambda: now[0])
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    weather_identity = state["weather_runtime_identity"]
    assert weather_identity["lease_id"]

    moved = switch.switch("nethack").status
    assert moved == "succeeded"
    operator_owner, _ = store.canonical.load()
    assert operator_owner["active"]["game"] == "nethack"
    operator_identity = dict(operator_owner["active"])
    expired[0] = True
    now[0] += 5
    assert manager.run_rotation(request_id) == "completed"
    final, _ = store.canonical.load()
    assert final["active"] == operator_identity
    state = json.loads(manager.state_path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "operator-moved-before-restore"


def test_forecast_expiry_restores_only_while_weather_identity_is_still_active(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, _factory, store, switch = _setup(tmp_path, boundary_generation=None)
    expired = [False]
    def read_view(_path, clock=None):
        if expired[0]:
            raise weather_corner.WeatherError("synthetic expiry")
        return {"expires_at": now[0] + 900}
    monkeypatch.setattr(weather_corner, "read_view", read_view)
    manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch, clock=lambda: now[0])
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    expired[0] = True

    assert manager.run_rotation(request_id) == "completed"
    final, _ = store.canonical.load()
    state = json.loads(manager.state_path.read_text())
    assert final["phase"] == "ready"
    assert final["active"]["game"] == "robots"
    assert state["status"] == "completed"
    assert state["end_reason"] == "forecast-expired"


def test_same_weather_game_with_new_generation_and_lease_is_not_this_owner(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, _factory, store, switch = _setup(tmp_path, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: {"expires_at": now[0] + 900})
    manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch, clock=lambda: now[0])
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    assert manager._dispatch_start(state) is None
    owner_identity = dict(state["weather_runtime_identity"])

    assert switch.switch("nethack").status == "succeeded"
    assert switch.switch("weather-view").status == "succeeded"
    replacement, _ = store.canonical.load()
    replacement_identity = {key: replacement["active"][key] for key in owner_identity}
    assert replacement_identity["game"] == owner_identity["game"]
    assert replacement_identity["generation"] != owner_identity["generation"]
    assert replacement_identity["runtime_id"] != owner_identity["runtime_id"]
    assert replacement_identity["lease_id"] != owner_identity["lease_id"]

    assert manager.run_rotation(request_id) == "completed"
    final, _ = store.canonical.load()
    state = json.loads(manager.state_path.read_text())
    assert final["active"] == replacement["active"]
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "operator-moved-during-weather"


def test_start_source_fence_leaves_an_operator_replacement_untouched(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, _factory, store, switch = _setup(tmp_path, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view", lambda _path, clock=None: {"expires_at": now[0] + 900})
    manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch, clock=lambda: now[0])
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    expected_source = dict(state["previous_runtime_identity"])
    assert switch.switch("nethack").status == "succeeded"
    replacement, _ = store.canonical.load()

    with pytest.raises(WeatherCornerError, match="did not succeed"):
        manager._dispatch_start(state)
    assert manager.reconcile_failed_start(request_id) is True
    final, _ = store.canonical.load()
    state = json.loads(manager.state_path.read_text())
    assert final["active"] == replacement["active"]
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "switch-terminal-before-corner-active"
    assert expected_source["lease_id"] != replacement["active"]["lease_id"]


def test_stop_recovers_a_weather_start_committed_before_corner_owner_write(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, _factory, store, switch = _setup(tmp_path, boundary_generation=None)
    monkeypatch.setattr(weather_corner, "read_view",
                        lambda _path, clock=None: {"expires_at": now[0] + 900})
    manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch,
                                   clock=lambda: now[0])
    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
    manager._save(state)
    expected_source = dict(state["previous_runtime_identity"])

    # Simulate a crash after GameSwitch durably commits but before the local
    # corner owner can record weather_runtime_identity.
    started = switch.switch(
        "weather-view", request_id=request_id,
        payload={"expected_source": expected_source},
    )
    assert started.status == "succeeded"
    receipt = store.receipts.load(request_id)
    committed_identity = receipt["result"]["active_runtime"]
    assert json.loads(manager.state_path.read_text())["status"] == "starting"

    assert manager.stop() == "queued"
    assert manager.run_rotation(request_id) == "completed"

    final, _ = store.canonical.load()
    state = json.loads(manager.state_path.read_text())
    assert state["status"] == "completed"
    assert state["end_reason"] == "manual"
    assert state["weather_runtime_identity"] == committed_identity
    assert final["phase"] == "ready"
    assert final["active"]["game"] == "robots"
    assert final["active"]["runtime_id"] == state["restored_runtime_identity"]["runtime_id"]
    assert state["restored_runtime_identity"]["runtime_id"] != committed_identity["runtime_id"]


def test_stop_keeps_queued_start_owner_until_game_switch_terminally_fences_it(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, factory, store, switch = _setup(tmp_path, boundary_generation=1)
    monkeypatch.setattr(weather_corner, "read_view",
                        lambda _path, clock=None: {"expires_at": now[0] + 900})
    operator_results = []
    operator_errors = []

    def move_operator_runtime():
        try:
            operator_results.append(switch.switch("nethack"))
        except Exception as exc:
            operator_errors.append(exc)

    operator = threading.Thread(target=move_operator_runtime, daemon=True)
    operator.start()
    old = factory.adapters[next(key for key in factory.adapters if "g1-" in key)]
    try:
        assert _wait_for_boundary(old)

        manager = WeatherCornerManager(g, duration_minutes=1, coordinator=switch,
                                       clock=lambda: now[0])
        request_id = str(uuid.uuid4())
        state = manager._new_state({"request_id": request_id, "selected_at": now[0]})
        manager._save(state)
        assert manager._dispatch_start(state) == "queued"
        assert store.receipts.load(request_id)["status"] == "queued"

        assert manager.stop() == "queued"
        stop_path = Path(g.state_dir) / "corner-stop-requests" / manager.path.name
        assert stop_path.exists()
        assert manager.run_rotation(request_id) == "queued"
        state = json.loads(manager.state_path.read_text())
        assert state["status"] == "starting"
        assert state["switch_request_id"] == request_id
        assert store.receipts.load(request_id)["status"] == "queued"
        assert stop_path.exists()

        old.boundary_release.set()
        operator.join(30.0)
    finally:
        # アサーション失敗時も worker を解放して join する（スレッドをリークさせない）
        old.boundary_release.set()
        operator.join(30.0)
    assert not operator.is_alive()
    assert operator_errors == []
    assert operator_results[0].status == "succeeded"
    expected_source = state["previous_runtime_identity"]
    fenced = switch.switch(
        "weather-view", request_id=request_id,
        payload={"expected_source": expected_source},
    )
    assert fenced.status == "failed"
    assert manager.reconcile_failed_start(request_id) is True

    final, _ = store.canonical.load()
    state = json.loads(manager.state_path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "switch-terminal-before-corner-active"
    assert final["phase"] == "ready"
    assert final["active"]["game"] == "nethack"
    assert not stop_path.exists()


@pytest.mark.parametrize("failure", [False, True])
def test_selected_weather_fetches_once_before_switch_and_replay_never_fetches(tmp_path, monkeypatch, failure):
    import docich.weather_corner as module
    from docich.weather import WeatherError
    g, now, factory, store, switch = _setup(tmp_path, boundary_generation=None)
    original = store.canonical.load()[0]["active"]
    calls = []
    def refresh(path, *, min_remaining_s=0):
        assert store.canonical.load()[0]["active"] == original
        assert min_remaining_s == 90
        calls.append(path)
        if failure:
            raise WeatherError("fetch-failed")
    monkeypatch.setattr("docich.weather_view.refresh_snapshot", refresh)
    monkeypatch.setattr(module, "read_view", lambda *_args, **_kw: {"expires_at": now[0] + 900})
    adapter = _weather_adapter(g, SimpleNamespace(duration_minutes=1, fetch_on_start=True),
                               switch, now, lambda seconds: now.__setitem__(0, now[0] + seconds))
    assert adapter.eligible() is True
    assert calls == []  # Eligibility/status must never contact JMA.
    request = {"request_id": str(uuid.uuid4())}
    assert adapter.run(request) == "completed"
    assert len(calls) == 1
    assert adapter.run(request) == "completed"
    assert len(calls) == 1
    owner = json.loads(adapter.state_path.read_text())
    if failure:
        assert owner["end_reason"] == "forecast-fetch-failed-before-start"
        assert store.canonical.load()[0]["active"] == original
        assert not any(a.spec.game == "weather-view" for a in factory.adapters.values())
    else:
        assert owner["end_reason"] == "duration"
        assert store.canonical.load()[0]["active"]["game"] == "robots"


def test_weather_refuses_to_switch_when_snapshot_cannot_cover_full_slot(tmp_path, monkeypatch):
    import docich.weather_corner as weather_corner

    g, now, _factory, store, switch = _setup(
        tmp_path, duration=4, boundary_generation=None,
    )
    original = store.canonical.load()[0]["active"]
    manager = WeatherCornerManager(
        g, duration_minutes=4, coordinator=switch, clock=lambda: now[0],
    )
    monkeypatch.setattr(
        weather_corner, "read_view",
        lambda _path, clock=None: {"expires_at": now[0] + 4 * 60 + 29},
    )

    request_id = str(uuid.uuid4())
    state = manager._new_state({"request_id": request_id, "selected_at": now[0]})

    assert state["status"] == "interrupted"
    assert state["end_reason"] == "forecast-expires-before-start"
    assert store.canonical.load()[0]["active"] == original


@pytest.mark.parametrize("adapter,game", [("weather", "weather-view"), ("game", "robots")])
def test_fetch_on_start_requires_weather_and_boolean(tmp_path, adapter, game):
    config = tmp_path / "config.toml"
    config.write_text('[corner_rotation]\ncorners=[{id="weather",adapter="%s",game="%s",fetch_on_start="true"}]\n' % (adapter, game))
    with pytest.raises(CornerCatalogError):
        load_catalog(load_global(tmp_path, config))


def test_weather_timer_safe_restore_replay_restores_the_previous_game(tmp_path, monkeypatch):
    # #2199: the common scheduler may replay a recorded, failed end switch for a
    # finished view. The replay must use the recorded request and previous game,
    # stay bounded and never extend a boundary.
    import docich.weather_corner as weather_corner
    from docich.corner_catalog import Corner

    g, now, _factory, store, switch = _setup(tmp_path, boundary_generation=None)
    monkeypatch.setattr(
        weather_corner, "read_view",
        lambda _path, clock=None: {"expires_at": now[0] + 900},
    )

    def sleep(seconds):
        now[0] += seconds

    adapter = _weather_adapter(g, Corner("weather", "weather", "weather-view",
                                        duration_minutes=1), switch, now, sleep)
    calls = []
    original_switch = switch.switch

    def recording_switch(target, **kwargs):
        calls.append((target, kwargs))
        return original_switch(target, **kwargs)

    switch.switch = recording_switch
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state({"request_id": request_id, "selected_at": now[0]})
    adapter.manager._save(state)
    assert adapter.manager._dispatch_start(state) is None
    restore_request_id = str(uuid.uuid4())
    state.update(status="restoring", restore_request_id=restore_request_id,
                 switch_request_id=restore_request_id, end_reason="duration")
    adapter.manager._save(state)
    calls.clear()

    assert adapter.manager.recover_failed_restore() == "completed"

    target, kwargs = calls[0]
    assert target == "robots"
    # The original request is terminal-failed, so one fresh bounded replay
    # request is recorded for the scheduler's auto-restore budget.
    assert kwargs["request_id"] != restore_request_id
    assert kwargs["timeout_s"] == weather_corner.RESTORE_RECOVERY_TIMEOUT_S == 420.0
    assert kwargs["allow_boundary_timeout_extension"] is False
    assert len(calls) == 1
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    saved = json.loads((Path(g.state_dir) / "weather_corner.json").read_text())
    assert saved["status"] == "completed"
    assert saved["restore_recovery"]["request_id"] == kwargs["request_id"]
    assert saved["restore_recovery"]["original_request_id"] == restore_request_id


def test_weather_restore_replay_is_a_noop_without_a_recorded_restore(tmp_path):
    from docich.corner_catalog import Corner

    g, now, _factory, _store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _weather_adapter(g, Corner("weather", "weather", "weather-view",
                                        duration_minutes=1), switch, now, sleep)

    assert adapter.manager.recover_failed_restore() == "noop"
