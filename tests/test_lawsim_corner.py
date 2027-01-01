"""Offline wiring contracts for the #697 law-simulator corner (production slice).

Covers: the authored session bank (engine-validated), the catalog/adapter
identity contracts, the GameSwitch-integrated bounded lifecycle, and the
loopback view (payload re-derivation, fail-closed validation, identity).
No network, no LLM, no Twitch.
"""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys
import threading
import time
import uuid

import pytest
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.communist_law_simulator import (  # noqa: E402
    CORNER_ID,
    MAX_SESSION_LAWS,
    LawSimError,
    parse_session,
    session_trace,
)
from docich.config import load_global  # noqa: E402
from docich.corner_adapters import CornerExecutionError, LawSimCornerAdapter  # noqa: E402
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog  # noqa: E402
from docich.corner_rotation import STOP_REQUEST_DIR, CornerRotationManager  # noqa: E402
from docich.game_switch import (  # noqa: E402
    GameSwitchCoordinator,
    GameSwitchStore,
    ReadinessTimeoutError,
    RuntimeSpec,
    StepTimeouts,
)
from docich.lawsim_corner import (  # noqa: E402
    DEFAULT_DURATION_MINUTES,
    MAX_DURATION_MINUTES,
    LawSimCornerError,
    LawSimCornerManager,
    _noop_status_overlay_control,
)
from docich.lawsim_sessions import (  # noqa: E402
    SESSION_BANK,
    select_index,
    session_count,
    session_for_index,
)
from docich.lawsim_view import (  # noqa: E402
    DEFAULT_PORT,
    HTML,
    VIEW_NAME,
    LawSimViewError,
    handler_for,
    load_payload,
)
from docich.adapters.lawsim_program import (  # noqa: E402
    AdapterError,
    LawSimProgramViewAdapter,
    lawsim_view_game_config,
)
from docich.naming import runtime_names  # noqa: E402


# --- session bank -----------------------------------------------------------


def test_session_bank_entries_are_engine_valid_and_bounded():
    assert 1 <= session_count() <= 8
    seen_laws = set()
    for index, data in enumerate(SESSION_BANK):
        spec = parse_session(data)
        trace = session_trace(data)
        assert spec.title.strip() and spec.republic.strip()
        assert 1 <= len(spec.laws) <= MAX_SESSION_LAWS
        assert len(set(spec.laws)) == len(spec.laws)
        seen_laws.update(spec.laws)
        assert trace["corner"] == CORNER_ID
        assert trace["finalStatus"] in {
            "plan_achieved", "plan_incomplete", "collapse_public_unrest",
        }
    assert seen_laws  # every session uses reviewed law ids


def test_session_bank_covers_achievement_collapse_and_incomplete():
    statuses = [session_trace(data)["finalStatus"] for data in SESSION_BANK]
    assert "plan_achieved" in statuses
    assert "collapse_public_unrest" in statuses
    assert "plan_incomplete" in statuses


def test_session_selection_rotates_deterministically_by_generation():
    assert [select_index(gen) for gen in (1, 2, 3, 4, 5)] == [0, 1, 2, 0, 1]
    for bad in (0, -1, 1.5, True, "3"):
        with pytest.raises(ValueError):
            select_index(bad)  # type: ignore[arg-type]
    with pytest.raises(IndexError):
        session_for_index(session_count())


# --- catalog and adapter identity contracts ---------------------------------


def test_production_catalog_enables_lawsim_auto_rotation():
    # 2026-10-24 オーナー指示 (#2694): overlay 目視受入の区切りとして manual_only を
    # 解除し、rolling rotation の自動抽選対象へ戻す。WebUI 手動予約も引き続き可能。
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    catalog = load_catalog(g)
    row = next(c for c in catalog if c.id == "communist-law-simulator")
    assert (row.adapter, row.game) == ("lawsim", VIEW_NAME)
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    # duration_minutes 未指定 = lawsim_corner.DEFAULT_DURATION_MINUTES(3分) を使う。
    assert row.duration_minutes is None and row.audio_enabled is True
    assert row.fetch_on_start is False and row.target_matches is None


def test_lawsim_catalog_row_requires_the_reviewed_identity_and_bounds(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n")
        return load_catalog(load_global(tmp_path, config))

    row = load('{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",enabled=false,manual_only=true}')
    assert len(row) == 1 and row[0].manual_only is True and row[0].duration_minutes is None
    assert load('{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",duration_minutes=8}')[0].duration_minutes == 8

    for bad in (
        '{id="lawsim",adapter="lawsim",game="lawsim-view"}',
        '{id="communist-law-simulator",adapter="lawsim",game="lawsim-corner"}',
    ):
        with pytest.raises(CornerCatalogError, match="communist-law-simulator"):
            load(bad)
    with pytest.raises(CornerCatalogError, match="fetch_on_start"):
        load('{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",fetch_on_start=true}')
    # audio_enabled is now a boolean opt-in (lawsim_narration, #2812): a reviewed
    # True value is accepted, only non-boolean values are rejected.
    assert load('{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",audio_enabled=true}')[0].audio_enabled is True
    with pytest.raises(CornerCatalogError, match="audio_enabled"):
        load('{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",audio_enabled="yes"}')
    for duration in ("0", "15", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-14"):
            load(f'{{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",duration_minutes={duration}}}')


def _corner(duration=None, **overrides):
    kwargs = {"duration_minutes": duration}
    kwargs.update(overrides)
    return Corner("communist-law-simulator", "lawsim", VIEW_NAME, **kwargs)


def test_lawsim_adapter_rejects_an_unreviewed_identity_and_uses_the_catalog_duration(tmp_path):
    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    from types import SimpleNamespace
    g = SimpleNamespace(state_dir=tmp_path / "run")

    adapter = LawSimCornerAdapter(g, _corner(duration=5))
    assert adapter.manager.duration_minutes == 5
    assert adapter.manager.eligible() is True
    assert adapter.manager.resources_released() is True
    assert adapter.state_path.name == "lawsim_corner.json"

    default = LawSimCornerAdapter(g, _corner())
    assert default.manager.duration_minutes == DEFAULT_DURATION_MINUTES

    with pytest.raises(CornerExecutionError, match="identity"):
        LawSimCornerAdapter(g, Corner("communist-law-simulator", "lawsim", "other-view"))
    with pytest.raises(CornerExecutionError, match="identity"):
        LawSimCornerAdapter(g, _corner(live_eligible=True))
    # audio_enabled is now a boolean opt-in (lawsim_narration, #2812): True is
    # accepted and stored; only non-boolean values are rejected.
    assert LawSimCornerAdapter(g, _corner(audio_enabled=True)).audio_enabled is True
    with pytest.raises(CornerExecutionError, match="audio"):
        LawSimCornerAdapter(g, _corner(audio_enabled=1))
    with pytest.raises(LawSimCornerError, match="duration"):
        LawSimCornerManager(g, duration_minutes=MAX_DURATION_MINUTES + 1)


# --- GameSwitch-integrated bounded lifecycle (doushi contract) ---------------


class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec):
        self.spec = spec
        self.name = "program" if spec.game == VIEW_NAME else "cli"
        self.requires_round_boundary = False
        self.request_round_boundary = None
        self.live = False

    def preflight(self, deadline, cancel):
        pass

    def materialize_runtime(self, deadline, cancel):
        self.live = True

    def readiness(self, deadline, cancel):
        pass

    def alive(self, deadline, cancel):
        return self.live

    def cleanup_runtime(self, deadline, cancel):
        self.live = False

    def start_agent(self, deadline, cancel):
        return None

    def stop_agent(self, deadline, cancel):
        pass


class FakeFactory:
    def __init__(self):
        self.adapters = {}

    def __call__(self, spec):
        if spec.runtime_id not in self.adapters:
            self.adapters[spec.runtime_id] = FakeRuntimeAdapter(spec)
        return self.adapters[spec.runtime_id]


def _setup(tmp_path, *, duration=1):
    state = tmp_path / "run"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\nstate_dir="{state}"\n'
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n'
        f'corners=[{{id="communist-law-simulator",adapter="lawsim",game="lawsim-view",'
        f'enabled=true,duration_minutes={duration}}}]\n'
    )
    g = load_global(tmp_path, config)
    now = [time.time()]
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


def _lawsim_adapter(g, corner, switch, now, sleep):
    adapter = LawSimCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = sleep
    adapter.manager.poll_s = 1.0
    return adapter


def test_lawsim_corner_runs_a_bounded_slot_then_restores_the_previous_game(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    manager = CornerRotationManager(
        g,
        clock=lambda: now[0],
        sleep=sleep,
        seed="lawsim-test",
        adapter_factory=lambda gg, corner: _lawsim_adapter(gg, corner, switch, now, sleep),
    )

    result = manager.tick()

    assert result["status"] == "ready"
    state = json.loads((Path(g.state_dir) / "lawsim_corner.json").read_text())
    assert state["status"] == "completed" and state["end_reason"] == "duration"
    assert state["previous_runtime_identity"]["game"] == "robots"
    assert state["lawsim_runtime_identity"]["game"] == VIEW_NAME
    assert state["ends_at"] - state["started_at"] == 60
    assert state["restored_runtime_identity"]["game"] == "robots"
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"
    assert canonical["active"]["runtime_id"] == state["restored_runtime_identity"]["runtime_id"]


def test_lawsim_corner_manual_stop_restores_before_the_duration_bound(tmp_path):
    g, now, _factory, store, switch = _setup(tmp_path)
    calls = {"sleep": 0}

    def sleep(seconds):
        now[0] += seconds
        calls["sleep"] += 1
        if calls["sleep"] == 5:
            path = Path(g.state_dir) / STOP_REQUEST_DIR / "lawsim_corner.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"state_file": "lawsim_corner.json", "requested_at": now[0]}))

    adapter = _lawsim_adapter(g, _corner(), switch, now, sleep)
    request_id = str(uuid.uuid4())

    assert adapter.manager.run_rotation(request_id) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "manual"
    assert state["lawsim_runtime_identity"]["game"] == VIEW_NAME
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    assert not (Path(g.state_dir) / STOP_REQUEST_DIR / "lawsim_corner.json").exists()


# --- view: payload re-derivation, fail-closed validation, identity -----------


def _stored_body(index=0):
    data = {"corner": CORNER_ID, "session_index": index,
            "session": session_for_index(index)["session"]}
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def test_view_payload_rederives_the_trace_from_the_session(tmp_path):
    path = tmp_path / "lawsim_session.json"
    path.write_bytes(_stored_body(0))
    payload = load_payload(path)
    assert payload["ok"] is True and payload["corner"] == CORNER_ID
    assert payload["sessionIndex"] == 0
    assert payload["finalStatus"] == "plan_achieved"
    assert len(payload["frames"]) == 13 and len(payload["turns"]) == 11
    assert payload["frames"][0]["kind"] == "start" and payload["frames"][-1]["kind"] == "end"
    assert payload["statusEntry"]["totalFrames"] == 13
    assert payload["caveatFooter"].strip()
    assert payload["pageSeconds"] == 16


def test_view_payload_fails_closed_on_missing_unreadable_or_tampered_files(tmp_path):
    with pytest.raises(LawSimError, match="missing"):
        load_payload(tmp_path / "absent.json")
    path = tmp_path / "broken.json"
    path.write_bytes(b"{ not json")
    with pytest.raises(LawSimError, match="unreadable"):
        load_payload(path)
    tampered = json.loads(_stored_body(0))
    tampered["session"]["laws"][2] = "not-a-law"
    path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(LawSimError, match="not-a-law"):
        load_payload(path)
    path.write_text(json.dumps({"corner": "other", "session": {}}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(LawSimError):
        load_payload(path)


@pytest.fixture
def served(tmp_path):
    """One loopback view server bound to an ephemeral port."""
    path = tmp_path / "lawsim_session.json"
    path.write_bytes(_stored_body(0))
    payload = load_payload(path)
    lease = str(uuid.uuid4())
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        handler_for(payload, "g4-view", generation=4, lease_id=lease),
    )
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        yield payload, server.server_port, lease
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5.0)


def _get(port, path, host=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Host": host} if host else {}
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        return response.status, response.read().decode("utf-8")
    finally:
        connection.close()


def test_view_serves_the_board_with_runtime_identity(served):
    payload, port, lease = served
    status, body = _get(port, "/api/lawsim")
    assert status == 200
    data = json.loads(body)
    assert data["ok"] is True and data["finalStatus"] == "plan_achieved"
    assert data["runtime_id"] == "g4-view" and data["generation"] == 4
    assert data["lease_id"] == lease
    assert len(data["frames"]) == 13
    status, body = _get(port, "/broadcast")
    assert status == 200 and "共産主義法律シミュレーター" in body


def test_view_rejects_unknown_paths_and_non_loopback_hosts(served):
    _, port, _ = served
    assert _get(port, "/api/other")[0] == 404
    assert _get(port, "/api/lawsim", host="evil.example:1")[0] == 403


def test_view_handler_rejects_invalid_runtime_identity():
    with pytest.raises(LawSimViewError, match="runtime id"):
        handler_for({}, "../etc/passwd")
    with pytest.raises(LawSimViewError, match="generation"):
        handler_for({}, "g4-view", generation=0)
    with pytest.raises(LawSimViewError, match="lease"):
        handler_for({}, "g4-view", generation=4, lease_id="not-a-uuid")


# --- program adapter: deterministic session build and payload handoff --------


def _spec(tmp_path, *, generation=4, runtime_id="g4-a1b2c3d4"):
    names = runtime_names(generation)
    return RuntimeSpec(
        game=VIEW_NAME, adapter="program", generation=generation,
        runtime_id=runtime_id, lease_id=str(uuid.uuid4()),
        runtime_dir=tmp_path / "run" / "runtimes" / runtime_id,
        game_window=names.game_window, agent_window=names.agent_window,
        adapter_session=names.adapter_session,
    )


def _program_adapter(tmp_path, *, generation=4):
    from types import SimpleNamespace

    g = SimpleNamespace(
        state_dir=tmp_path / "run",
        config_path=tmp_path / "docich.toml",
        repo_root=ROOT,
        display=SimpleNamespace(
            name=":98", width=1280, height=720,
            viewport_x=0, viewport_y=90,
            viewport_width=0, viewport_height=0,
        ),
    )
    return LawSimProgramViewAdapter(g, _spec(tmp_path, generation=generation))


def test_program_adapter_rotates_sessions_by_generation(tmp_path):
    for generation, index in ((1, 0), (2, 1), (3, 2), (4, 0)):
        adapter = _program_adapter(tmp_path, generation=generation)
        payload = adapter.build_session_payload()
        assert payload["session_index"] == index
        assert payload["corner"] == CORNER_ID
        # The stored session must survive the engine's own validation.
        assert parse_session(payload).laws
    config = lawsim_view_game_config()
    assert config.name == VIEW_NAME and config.adapter == "program"
    assert config.agent.enabled is False


def test_program_adapter_writes_a_payload_the_view_can_reload(tmp_path):
    adapter = _program_adapter(tmp_path, generation=1)
    adapter.write_session_payload()
    payload = load_payload(adapter.payload_path)
    assert payload["ok"] is True and payload["sessionIndex"] == 0
    assert payload["finalStatus"] == "plan_achieved"


def _arg(command, flag):
    return command[command.index(flag) + 1]


def test_program_view_owns_the_full_broadcast_frame(tmp_path, monkeypatch):
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    adapter = _program_adapter(tmp_path, generation=1)
    adapter.g.display.viewport_width = 960
    adapter.g.display.viewport_height = 540

    viewer = adapter._viewer_command()

    assert (_arg(viewer, "--x"), _arg(viewer, "--y")) == ("0", "0")
    assert (_arg(viewer, "--width"), _arg(viewer, "--height")) == ("1280", "720")
    assert "--window-size=1280,720" in viewer


def test_program_view_falls_back_to_the_game_viewport_without_a_display_size(tmp_path, monkeypatch):
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    adapter = _program_adapter(tmp_path, generation=1)
    adapter.g.display.width = 0
    adapter.g.display.height = 0
    adapter.g.display.viewport_width = 960
    adapter.g.display.viewport_height = 540

    viewer = adapter._viewer_command()

    assert (_arg(viewer, "--x"), _arg(viewer, "--y")) == ("0", "90")
    assert (_arg(viewer, "--width"), _arg(viewer, "--height")) == ("960", "540")
    assert "--window-size=960,540" in viewer


def test_program_adapter_rejects_a_generation_outside_the_engine(tmp_path, monkeypatch):
    adapter = _program_adapter(tmp_path, generation=1)
    monkeypatch.setattr(
        "docich.adapters.lawsim_program.select_index", lambda _generation: session_count()
    )
    with pytest.raises(AdapterError, match="不正"):
        adapter.build_session_payload()



# --- #2812 revamp: display + audio contract tests ---------------------------


def test_lawsim_view_uses_fullscreen_cover_fit():
    assert "Math.max(innerWidth/960,innerHeight/540)" in HTML


def test_lawsim_view_has_throttled_canvas_scene():
    import re

    assert '<canvas id="scene">' in HTML
    assert "visibilitychange" in HTML
    assert "setInterval(sceneTick,100)" in HTML
    # the isometric city canvas is the main left pane; the side panel is a
    # separate flex sibling and is never covered by the canvas
    assert "#city{" in HTML and "#board{" in HTML
    assert re.search(r"canvas#scene\{[^}]*inset:0", HTML)


def test_lawsim_narration_is_bounded_and_covers_session():
    from docich.lawsim_narration import narration_text, MAX_SPEECH

    text = narration_text({
        "title": "t", "republic": "r", "finalStatusText": "done",
        "frames": [{"text": "open"}],
        "turns": [{"lawName": "L", "deltas": {"production": 5},
                   "events": [{"text": "warn"}]}],
    })
    assert 0 < len(text) <= MAX_SPEECH
    assert "L" in text


def test_lawsim_voice_items_in_flight_counts_only_lawsim_markers(tmp_path):
    from types import SimpleNamespace
    from docich.lawsim_narration import CONTEXT, voice_items_in_flight

    soren = tmp_path / "soren"
    queue = soren / "tmp" / ".comment_queue"
    queue.mkdir(parents=True)
    g = SimpleNamespace(repo_root=tmp_path,
                        webui=SimpleNamespace(soren_root=str(soren)))
    (queue / f"comment_1_{CONTEXT}.txt").write_text("x", encoding="utf-8")
    (queue / f"comment_2_{CONTEXT}.playing").write_text("x", encoding="utf-8")
    (queue / "comment_3_mystery:intro.txt").write_text("x", encoding="utf-8")
    (queue / "comment_4_viewer.txt").write_text("x", encoding="utf-8")

    assert voice_items_in_flight(g) == 2


def test_lawsim_speech_matches_real_enqueue_signature(monkeypatch):
    # Pins the call shape: a stub with a drifted signature must fail here,
    # not be swallowed by speech()'s broad except (which would return "failed").
    import inspect
    from types import SimpleNamespace
    from docich import lawsim_narration
    from docich.trading import soren_output

    real_sig = inspect.signature(soren_output.enqueue_audio_text)
    calls = []

    def stub(*args, **kwargs):
        real_sig.bind(*args, **kwargs)
        calls.append(kwargs)

    monkeypatch.setattr(lawsim_narration, "enqueue_audio_text", stub)
    g = SimpleNamespace(state_dir=None)
    assert lawsim_narration.speech(g, "text") == "sent"
    assert calls == [{"context": lawsim_narration.CONTEXT, "speaker": "",
                      "dedup_scope": lawsim_narration.CONTEXT}]


def test_lawsim_narration_end_to_end_enqueues_audio(tmp_path, monkeypatch):
    # Regression: the real announcement() path (lawsim_corner.json +
    # runtimes/<id>/lawsim_session.json -> _narrate_due -> announce ->
    # enqueue_audio_text) must not die on a duplicate request_id kwarg and
    # must scope dedup to the rotation request.
    import inspect
    from types import SimpleNamespace
    from docich import lawsim_narration
    from docich.trading import soren_output

    run_dir = tmp_path / "run"
    runtime_id = "g7-abc123def"
    rt_dir = run_dir / "runtimes" / runtime_id
    rt_dir.mkdir(parents=True)
    (rt_dir / "lawsim_session.json").write_bytes(_stored_body(0))
    (run_dir / "lawsim_corner.json").write_text(json.dumps({
        "rotation_request_id": "req-abc",
        "lawsim_runtime_identity": {
            "game": "lawsim", "runtime_id": runtime_id,
            "generation": 7, "lease_id": "lease-1",
        },
    }), encoding="utf-8")

    g = SimpleNamespace(state_dir=run_dir)
    real_sig = inspect.signature(soren_output.enqueue_audio_text)
    calls = []

    def stub(*args, **kwargs):
        real_sig.bind(*args, **kwargs)
        calls.append(kwargs)

    monkeypatch.setattr(lawsim_narration, "enqueue_audio_text", stub)
    manager = LawSimCornerManager(g, audio_enabled=True, clock=lambda: 1000.0)
    state = {"started_at": 1000.0, "narration_next_at": 1000.0,
             "narration_next_frame": 0, "narration_frame_count": 0,
             "rotation_request_id": "req-abc",
             "lawsim_runtime_identity": {
                 "game": "lawsim-view", "runtime_id": runtime_id,
                 "generation": 7, "lease_id": "lease-1",
             }}

    manager._narrate_due(state)

    assert state["narration"]["enqueued"] > 0
    assert calls, "enqueue_audio_text was never reached"
    assert all("lawsim:req-abc" == c["dedup_scope"] for c in calls)
    assert all("runtime_fence" not in c for c in calls)
    progress = json.loads((rt_dir / "lawsim_progress.json").read_text(encoding="utf-8"))
    assert progress == {"frame_index": 0, "speaking": True, "updated_at": 1000.0}
    assert state["narration_pending"]["speech_text"]


def test_lawsim_narration_frame_timing_contract(tmp_path, monkeypatch):
    # speech-estimate completion gates the next frame; at most one bounded frame per due tick;
    # stop at narration_frame_count; nothing enqueued past the end.
    from types import SimpleNamespace

    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    g = SimpleNamespace(state_dir=tmp_path / "run")
    now = [1000.0]
    manager = LawSimCornerManager(g, audio_enabled=True, clock=lambda: now[0])

    frames = []

    def fake_announcement(g, *, audio_enabled=False, frame_index=None, **kwargs):
        frames.append(frame_index)
        return {"overlay": "skipped", "speech": "sent",
                "frame_index": frame_index, "frame_count": 2,
                "speech_text": "あ" * 12}

    monkeypatch.setattr("docich.lawsim_narration.announcement", fake_announcement)
    state = {"started_at": 1000.0, "narration_next_at": 1000.0,
             "narration_next_frame": 0, "narration_frame_count": 0}

    manager._narrate_due(state)          # t=1000: frame 0
    assert frames == [0]
    assert state["narration_next_at"] == 1000.0
    assert state["narration_pending"]["wait"] == "estimate"

    now[0] = 1011.0                      # speech estimate not finished: no enqueue
    manager._narrate_due(state)
    assert frames == [0]

    now[0] = 1012.0                      # 12 chars / 6 chars/s + 10s margin completes frame 0
    manager._narrate_due(state)
    assert frames == [0, 1]
    assert state["narration_next_at"] == 1012.0

    now[0] = 1024.0                      # frame_count reached after frame 1 drains: no more enqueues
    manager._narrate_due(state)
    assert frames == [0, 1]
    assert state["narration_next_frame"] == 2
    assert state["narration"]["enqueued"] == 2


def test_lawsim_corner_hides_and_restores_status_overlays(tmp_path, monkeypatch):
    monkeypatch.setenv("STATUS_OVERLAY_SOURCE", "statsOverlay")
    monkeypatch.setenv("SHOW_STATUS_OVERLAY_SOURCE", "opsOverlay")
    g, now, _factory, _store, switch = _setup(tmp_path)
    calls = []

    def control(action, source):
        calls.append((action, source))
        return True

    def sleep(seconds):
        now[0] += seconds

    adapter = _lawsim_adapter(g, _corner(duration=1), switch, now, sleep)
    adapter.manager.status_overlay_control = control

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    assert calls == [
        ("hide", "statsOverlay"), ("hide", "opsOverlay"),
        ("show", "statsOverlay"), ("show", "opsOverlay"),
    ]
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state


def test_lawsim_status_overlay_hide_and_restore_are_per_source(tmp_path, monkeypatch):
    monkeypatch.setenv("STATUS_OVERLAY_SOURCE", "statsOverlay")
    monkeypatch.setenv("SHOW_STATUS_OVERLAY_SOURCE", "opsOverlay")
    from types import SimpleNamespace

    g = SimpleNamespace(state_dir=tmp_path / "run")
    failures = {("hide", "opsOverlay"), ("show", "statsOverlay")}

    def control(action, source):
        return (action, source) not in failures

    manager = LawSimCornerManager(g, status_overlay_control=control)
    state = {}
    manager._hide_status_overlays(state)
    assert state["status_overlay_hidden_sources"] == ["statsOverlay"]

    state["status_overlay_hidden_sources"] = ["statsOverlay", "opsOverlay"]
    manager._release_status_overlays(state)
    assert state["status_overlay_hidden_sources"] == ["statsOverlay"]
    failures.remove(("show", "statsOverlay"))
    manager._release_status_overlays(state)
    assert "status_overlay_hidden_sources" not in state


def test_lawsim_corner_carries_the_pending_restore_across_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("STATUS_OVERLAY_SOURCE", "statsOverlay")
    monkeypatch.setenv("SHOW_STATUS_OVERLAY_SOURCE", "opsOverlay")
    g, now, _factory, _store, switch = _setup(tmp_path)
    calls = []
    failures = {("show", "statsOverlay"), ("show", "opsOverlay")}

    def control(action, source):
        calls.append((action, source))
        return (action, source) not in failures

    def sleep(seconds):
        now[0] += seconds

    adapter = _lawsim_adapter(g, _corner(duration=1), switch, now, sleep)
    adapter.manager.status_overlay_control = control
    first = str(uuid.uuid4())
    assert adapter.manager.run_rotation(first) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["status_overlay_hidden_sources"] == ["statsOverlay", "opsOverlay"]

    second = str(uuid.uuid4())
    assert adapter.manager.run_rotation(second) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["rotation_request_id"] == second
    assert state["status_overlay_hidden_sources"] == ["statsOverlay", "opsOverlay"]
    hides = [call for call in calls if call[0] == "hide"]
    assert hides == [("hide", "statsOverlay"), ("hide", "opsOverlay")]
    shows = [call for call in calls if call[0] == "show"]
    assert len(shows) == 4

    failures.clear()
    assert adapter.manager.run_rotation(second) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state
    shows = [call for call in calls if call[0] == "show"]
    assert len(shows) == 6


def test_lawsim_corner_carries_only_the_owed_rail_and_hides_the_other(tmp_path, monkeypatch):
    monkeypatch.setenv("STATUS_OVERLAY_SOURCE", "statsOverlay")
    monkeypatch.setenv("SHOW_STATUS_OVERLAY_SOURCE", "opsOverlay")
    g, now, _factory, _store, switch = _setup(tmp_path)
    calls = []
    failures = {("hide", "opsOverlay"), ("show", "statsOverlay")}

    def control(action, source):
        calls.append((action, source))
        return (action, source) not in failures

    def sleep(seconds):
        now[0] += seconds

    adapter = _lawsim_adapter(g, _corner(duration=1), switch, now, sleep)
    adapter.manager.status_overlay_control = control
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["status_overlay_hidden_sources"] == ["statsOverlay"]

    failures.remove(("hide", "opsOverlay"))
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"
    hides = [call for call in calls if call[0] == "hide"]
    assert hides == [("hide", "statsOverlay"), ("hide", "opsOverlay"), ("hide", "opsOverlay")]
    state = json.loads(adapter.state_path.read_text())
    assert state["status_overlay_hidden_sources"] == ["statsOverlay"]

    failures.clear()
    request_id = state["rotation_request_id"]
    assert adapter.manager.run_rotation(request_id) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state


def test_lawsim_adapter_wires_the_real_status_rail_control(tmp_path):
    g, _now, _factory, _store, _switch = _setup(tmp_path)
    adapter = LawSimCornerAdapter(g, _corner(duration=1))
    assert adapter.manager.status_overlay_control is not _noop_status_overlay_control


def test_lawsim_corner_audio_enabled_stored(tmp_path):
    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    from types import SimpleNamespace

    g = SimpleNamespace(state_dir=tmp_path / "run")
    adapter = LawSimCornerAdapter(g, _corner(audio_enabled=True))
    assert adapter.audio_enabled is True
    assert adapter.manager.audio_enabled is True


# --- #5065: readability / entertainment revamp contract tests ----------------


def test_view_payload_carries_law_cards_rules_and_warning_meta(tmp_path):
    path = tmp_path / "lawsim_session.json"
    path.write_bytes(_stored_body(0))
    payload = load_payload(path)
    assert "計画" in payload["rules"]["goal"]
    assert payload["rules"]["collapse"]
    assert payload["rules"]["premise"]
    assert payload["categoryLabels"]["economy"] == "経済"
    assert set(payload["warningMeta"]) == {
        "production", "support", "discipline", "reserves", "blackMarket"}
    assert payload["warningMeta"]["support"]["threshold"] == 25
    first = payload["turns"][0]
    assert first["lawId"] == "grain-procurement-tightening"
    assert first["summary"].strip() and first["risks"]
    assert first["categoryLabel"] == "経済"
    assert first["reaction"].strip()
    assert 51 <= first["votesFor"] <= 99


def test_view_payload_votes_are_deterministic_and_bounded(tmp_path):
    path = tmp_path / "lawsim_session.json"
    path.write_bytes(_stored_body(0))
    first = load_payload(path)
    second = load_payload(path)
    votes = [turn["votesFor"] for turn in first["turns"]]
    assert votes == [turn["votesFor"] for turn in second["turns"]]
    assert all(type(value) is int and 51 <= value <= 99 for value in votes)


def test_view_html_hides_final_status_until_the_end_frame():
    # 進行中フレームで最終結果を先出ししない（#5065）。
    assert "isEnd?data.finalStatusText" in HTML
    assert "審議中・残り" in HTML
    # republic 行は会期名のみ。終了ステータスコードを常時表示しない。
    assert "data.republic ／" not in HTML


def test_view_turn_status_and_metric_badges_follow_actual_state():
    # Turn frames show post-law metrics; badge deltas must use actual clamped
    # before/after values rather than the unapplied nominal law effects.
    assert "turn.metricsAfter[key]-before[key]" in HTML
    assert "frame.index===1?data.initialMetrics:data.turns[frame.index-2]?.metricsAfter" in HTML
    assert "frame.index<totalTurns?'状態: 審議続行中':''" in HTML
    assert "frame.index<totalTurns?`審議中・残り" in HTML
    assert "totalTurns-frame.index+1" not in HTML


def test_view_html_shows_rules_goal_law_card_and_next_agenda():
    assert "この会期のルール" in HTML
    assert "data.rules.goal" in HTML
    assert "法律内容:" in HTML
    assert "場内採決" in HTML
    assert "次の議題" in HTML


def test_narration_uses_japanese_story_line():
    from docich.lawsim_narration import narration_text

    text = narration_text(
        {
            "title": "t",
            "republic": "r",
            "finalStatusText": "done",
            "frames": [
                {"index": 0, "kind": "start", "text": "open"},
                {"index": 1, "kind": "turn", "text": "x"},
            ],
            "initialMetrics": {"production": 40, "planProgress": 0},
            "turns": [{
                "turn": 1,
                "lawName": "L",
                "summary": "テスト法律の内容",
                "deltas": {"production": 5},
                "planGain": 4,
                "events": [],
                "metricsAfter": {"production": 45, "planProgress": 4},
            }],
        },
        frame_index=1,
    )
    assert "L" in text
    assert "テスト法律の内容" in text
    assert "生産" in text
    assert "計画は" in text and "パーセント" in text
    assert "production" not in text


def test_opening_narration_explains_the_corner_and_rules():
    from docich.lawsim_story import MAX_LINE, frame_story

    text = frame_story(
        {
            "title": "第1期最高会議 — 第一次五カ年計画",
            "republic": "シンセティカ社会主義共和国（架空）",
            "rules": {
                "goal": "計画ゲージが100に到達 → 五カ年計画達成",
                "collapse": "支持・党規律・外貨のいずれかが0、または闇市場が100 → 政権崩壊",
            },
            "frames": [{"index": 0, "kind": "start"}],
            "turns": [{"turn": n} for n in range(1, 12)],
        },
        0,
    )

    assert len(text) <= MAX_LINE
    assert "合成シミュレーション" in text
    assert "法案が国家指標と都市へどう効くか" in text
    assert "計画100" in text
    assert "崩壊" in text



def test_lawsim_frame_advance_waits_for_lawsim_audio_queue(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from docich import lawsim_narration

    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    g = SimpleNamespace(state_dir=tmp_path / "run")
    now = [1000.0]
    manager = LawSimCornerManager(g, audio_enabled=True, clock=lambda: now[0])
    monkeypatch.setattr(manager, "_voice_queue_observable", lambda: True)
    in_flight = [1]
    monkeypatch.setattr(lawsim_narration, "voice_items_in_flight",
                        lambda _g: in_flight[0])

    frames = []

    def fake_announcement(g, *, audio_enabled=False, frame_index=None, **kwargs):
        frames.append(frame_index)
        return {"overlay": "skipped", "speech": "sent", "frame_index": frame_index,
                "frame_count": 2, "speech_text": "読み上げ本文"}

    monkeypatch.setattr("docich.lawsim_narration.announcement", fake_announcement)
    runtime_id = "g7-abc123def"
    state = {"started_at": 1000.0, "narration_next_at": 1000.0,
             "narration_next_frame": 0, "narration_frame_count": 0,
             "lawsim_runtime_identity": {
                 "game": VIEW_NAME, "runtime_id": runtime_id,
                 "generation": 7, "lease_id": "lease-1",
             }}

    manager._narrate_due(state)
    assert frames == [0]
    assert state["narration_pending"]["wait"] == "queue"

    now[0] = 1001.0
    manager._narrate_due(state)
    assert frames == [0]  # still playing after 1s; no fixed 16s timer is involved

    in_flight[0] = 0
    now[0] = 1002.0
    manager._narrate_due(state)
    assert frames == [0, 1]
    progress = json.loads((g.state_dir / "runtimes" / runtime_id /
                           "lawsim_progress.json").read_text(encoding="utf-8"))
    assert progress["frame_index"] == 1 and progress["speaking"] is True


def test_lawsim_muted_frames_are_manager_paced_and_bounded(tmp_path, monkeypatch):
    from types import SimpleNamespace

    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    g = SimpleNamespace(state_dir=tmp_path / "run")
    now = [1000.0]
    manager = LawSimCornerManager(g, audio_enabled=False, clock=lambda: now[0])
    frames = []
    overlays = []

    def fake_announcement(g, *, audio_enabled=False, frame_index=None, **kwargs):
        frames.append(frame_index)
        overlays.append(kwargs.get("overlay", "missing"))
        return {"overlay": "skipped", "speech": "skipped", "frame_index": frame_index,
                "frame_count": 2, "speech_text": "読み上げ本文"}

    monkeypatch.setattr("docich.lawsim_narration.announcement", fake_announcement)
    runtime_id = "g7-abc123def"
    state = {"started_at": 1000.0, "narration_next_at": 1000.0,
             "narration_next_frame": 0, "narration_frame_count": 0,
             "lawsim_runtime_identity": {
                 "game": VIEW_NAME, "runtime_id": runtime_id,
                 "generation": 7, "lease_id": "lease-1",
             }}

    manager._narrate_due(state)
    assert frames == [0] and state["narration_next_frame"] == 1
    now[0] = 1005.0
    manager._narrate_due(state)
    assert frames == [0]
    now[0] = 1016.0
    manager._narrate_due(state)
    assert frames == [0, 1] and state["narration_next_frame"] == 2
    now[0] = 1032.0
    manager._narrate_due(state)
    assert frames == [0, 1]
    assert overlays == [None, None]


def test_view_api_exposes_current_progress_and_reloads_it(tmp_path):
    path = tmp_path / "lawsim_session.json"
    path.write_bytes(_stored_body(0))
    payload = load_payload(path)
    progress_path = tmp_path / "lawsim_progress.json"
    progress_path.write_text(json.dumps({
        "frame_index": 0, "speaking": True, "updated_at": 1000.0,
    }), encoding="utf-8")
    lease = str(uuid.uuid4())
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        handler_for(payload, "g4-view", generation=4, lease_id=lease,
                    progress_file=progress_path),
    )
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        status, body = _get(server.server_port, "/api/lawsim")
        assert status == 200
        assert json.loads(body)["progress"] == {
            "frame_index": 0, "speaking": True, "updated_at": 1000.0,
        }
        progress_path.write_text(json.dumps({
            "frame_index": 3, "speaking": False, "updated_at": 1016.0,
        }), encoding="utf-8")
        status, body = _get(server.server_port, "/api/lawsim")
        assert status == 200
        assert json.loads(body)["progress"]["frame_index"] == 3
        progress_path.write_text("not json", encoding="utf-8")
        status, body = _get(server.server_port, "/api/lawsim")
        assert status == 200 and "progress" not in json.loads(body)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5.0)


def test_lawsim_view_polls_progress_without_a_fixed_page_timer():
    assert "page=(page+1)%data.frames.length" not in HTML
    assert "__PAGE_SECONDS__" not in HTML
    assert "progress.frame_index" in HTML
    assert "setInterval(poll,1000)" in HTML
    # The city canvas animation remains independent and keeps running while the
    # frame pointer waits for narration completion.
    assert "setInterval(sceneTick,100)" in HTML


def test_lawsim_view_keeps_verified_frame_during_transient_sync_failure():
    assert "let syncError=false" in HTML
    assert "const recovered=syncError;\n  syncError=false;" in HTML
    assert "}else if(recovered){\n   render(data,page);" in HTML
    assert "syncError=data!==null;\n  showUnavailable(!syncError);" in HTML
