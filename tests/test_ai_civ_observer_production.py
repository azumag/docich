import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402

from docich.adapters import make_coordinator_adapter  # noqa: E402
from docich.adapters.ai_civ_observer_program import (  # noqa: E402
    AiCivObserverProgramViewAdapter,
    VIEW_NAME,
    finalize_pending,
    pending_path,
    write_pending,
)
from docich.ai_civ_observer_narration import NarrationResult  # noqa: E402
from docich.ai_civ_observer_client import (  # noqa: E402
    AiCivObserverFetchError,
    FetchResponse,
    fetch_observation as client_fetch_observation,
    validate_base_url,
)
from docich.config import load_global  # noqa: E402
from docich.corner_adapters import AiCivObserverCornerAdapter, CornerExecutionError  # noqa: E402
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog  # noqa: E402
from docich.game_switch import RuntimeSpec  # noqa: E402
from docich.naming import runtime_names  # noqa: E402
from docich.new_corner_manager import NewCornerManager  # noqa: E402
from docich.new_corner_view import PORTS, load_payload, port_for  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CORNER_ID = "ai-civilization-observer"
BASE_URL = "https://moyo.bluemoon.works"


def _config_text(*, enabled=True, narration=True):
    return (
        "[ai_civ_observer_corner]\n"
        f"enabled={'true' if enabled else 'false'}\n"
        f"base_url=\"{BASE_URL}\"\n"
        "region_id=\"garden-1\"\n"
        + ("narration_agents=\"amd-api:DeepSeek-V4-Flash\"\n" if narration else "")
        + "[paths]\nstate_dir=\"run\"\n"
    )


def _global(tmp_path, *, enabled=True, narration=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    config = tmp_path / "docich.toml"
    config.write_text(_config_text(enabled=enabled, narration=narration), encoding="utf-8")
    return load_global(tmp_path, config)


@pytest.fixture(autouse=True)
def _no_real_narration(monkeypatch):
    import docich.adapters.ai_civ_observer_program as program

    monkeypatch.setattr(
        program,
        "generate_narration",
        lambda *args, **kwargs: NarrationResult("generation_failed"),
    )


def _spec(tmp_path, game=VIEW_NAME, *, generation=4, runtime_id="g4-a1b2c3d4"):
    names = runtime_names(generation)
    return RuntimeSpec(
        game=game,
        adapter="program",
        generation=generation,
        runtime_id=runtime_id,
        lease_id=str(uuid.uuid4()),
        runtime_dir=tmp_path / "run" / "runtimes" / runtime_id,
        game_window=names.game_window,
        agent_window=names.agent_window,
        adapter_session=names.adapter_session,
    )


def _source_observation():
    path = ROOT / "tests/fixtures/ai_civilization_observer/observation_v1.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _snapshot():
    return _source_observation()["snapshot"]


def _health():
    health = dict(_source_observation()["health"])
    health["regionId"] = "garden-1"
    return health


def _transport(calls, *, snapshot=None, health=None):
    snapshot = _snapshot() if snapshot is None else snapshot
    health = _health() if health is None else health

    def transport(url, *, timeout_s, headers):
        calls.append({"url": url, "headers": dict(headers or {}), "timeout_s": timeout_s})
        if url.startswith(f"{BASE_URL}/api/meta"):
            body = {"service": "moyo-garden", "version": "0.2.0", "defaultRegion": "garden-1"}
        elif url.startswith(f"{BASE_URL}/api/health"):
            body = health
        elif url.startswith(f"{BASE_URL}/api/world/snapshot"):
            body = snapshot
        elif url.startswith(f"{BASE_URL}/api/events"):
            raise AssertionError("/api/events must not be called")
        else:
            raise AssertionError(f"unexpected URL {url}")
        return FetchResponse(url=url, status=200, text=json.dumps(body, ensure_ascii=False))

    return transport


def test_production_catalog_registers_ai_civ_observer_manual_only():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == CORNER_ID)
    from docich.ai_civ_observer_config import load_ai_civ_observer_config
    from docich.llm.policy import direct_chain

    observer_config = load_ai_civ_observer_config(g)
    assert direct_chain(observer_config["narration_agents"], {}, max_agents=8) == "amd-api:DeepSeek-V4-Flash"
    assert (row.adapter, row.game) == ("ai_civ_observer", VIEW_NAME)
    assert row.enabled is True and row.manual_only is True
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 5 and row.audio_enabled is False
    assert row.fetch_on_start is False and row.target_matches is None


def test_ai_civ_catalog_row_is_fail_closed(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n", encoding="utf-8")
        return load_catalog(load_global(tmp_path, config))

    rows = load('{id="ai-civilization-observer",adapter="ai_civ_observer",game="ai-civilization-observer-view",manual_only=true,duration_minutes=5,audio_enabled=false}')
    assert len(rows) == 1
    for bad in (
        '{id="ai-civilization-observer",adapter="ai_civ_observer",game="other-view",manual_only=true,duration_minutes=5}',
        '{id="ai-civilization-observer",adapter="ai_civ_observer",game="ai-civilization-observer-view",manual_only=true,duration_minutes=5,fetch_on_start=true}',
        '{id="ai-civilization-observer",adapter="ai_civ_observer",game="ai-civilization-observer-view",manual_only=true,duration_minutes=5,audio_enabled="yes"}',
        '{id="ai-civilization-observer",adapter="ai_civ_observer",game="ai-civilization-observer-view",duration_minutes=5,audio_enabled=false}',
        '{id="ai-civilization-observer",adapter="ai_civ_observer",game="ai-civilization-observer-view",manual_only=true,audio_enabled=false}',
    ):
        with pytest.raises(CornerCatalogError, match="ai_civ_observer"):
            load(bad)


def test_adapter_uses_shared_newcorner_lifecycle_and_config_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCICH_NEW_CORNER_ENABLED", "1")
    g = _global(tmp_path)
    corner = Corner(
        CORNER_ID,
        "ai_civ_observer",
        VIEW_NAME,
        duration_minutes=5,
        audio_enabled=False,
    )
    adapter = AiCivObserverCornerAdapter(g, corner)
    assert isinstance(adapter.manager, NewCornerManager)
    assert adapter.manager.corner_id == CORNER_ID
    assert adapter.manager.view_name == VIEW_NAME
    assert adapter.manager.duration_minutes == 5
    assert adapter.state_path.name == "new_corner.json"
    assert adapter.eligible() is True

    disabled = _global(tmp_path / "disabled", enabled=False)
    assert AiCivObserverCornerAdapter(disabled, corner).eligible() is False
    monkeypatch.delenv("DOCICH_NEW_CORNER_ENABLED", raising=False)
    assert adapter.eligible() is False


def test_missing_narration_chain_is_valid_deterministic_opt_out(tmp_path):
    from docich.ai_civ_observer_config import ai_civ_observer_enabled, load_ai_civ_observer_config

    g = _global(tmp_path, narration=False)
    assert ai_civ_observer_enabled(g) is True
    assert load_ai_civ_observer_config(g).get("narration_agents", "") == ""


def test_coordinator_routes_ai_civ_view_to_custom_adapter_before_generic(tmp_path):
    g = _global(tmp_path)
    adapter = make_coordinator_adapter(g, _spec(tmp_path))
    assert isinstance(adapter, AiCivObserverProgramViewAdapter)
    assert adapter.corner_id == CORNER_ID
    assert adapter.dashboard_port == 8823
    assert port_for(CORNER_ID) == 8823
    assert len(set(PORTS.values())) == len(PORTS)


def test_base_url_allowlist_is_fail_closed():
    assert validate_base_url(BASE_URL) == BASE_URL
    for bad in (
        "http://moyo.bluemoon.works",
        "https://example.org",
        "https://user:pass@moyo.bluemoon.works",
        "https://moyo.bluemoon.works:444",
        "https://moyo.bluemoon.works:abc",
        "https://moyo.bluemoon.works/api",
    ):
        with pytest.raises(AiCivObserverFetchError):
            validate_base_url(bad)


def test_preflight_uses_passive_snapshot_and_writes_contract_payload(tmp_path, monkeypatch):
    import docich.adapters.ai_civ_observer_program as program

    calls = []
    monkeypatch.setattr(program, "fetch_observation", None)  # prove the client seam is not bypassed below

    def fake_fetch(base_url, *, region_id, previous):
        assert base_url == BASE_URL
        assert region_id == "garden-1"
        assert previous is None
        fetched = client_fetch_observation(
            base_url,
            region_id=region_id,
            previous=previous,
            transport=_transport(calls),
        )
        assert fetched.observation["events"] == []
        return fetched

    monkeypatch.setattr(program, "fetch_observation", fake_fetch)

    def fake_narration(draft, *, agents, env, timeout_sec):
        assert agents == "amd-api:DeepSeek-V4-Flash"
        assert env["DOCICH_AI_CIV_NARRATION_ENABLED"] == "1"
        assert draft["health"]["tickMode"]
        return NarrationResult("ok", {
            "summary": "LLM生成の観測概要です。",
            "whatChanged": ["人口増加を短く説明しました。"],
            "whyItMatters": "増加の定着を追う必要があります。",
            "nextFocus": ["新規個体が残るか"],
        })

    monkeypatch.setattr(program, "generate_narration", fake_narration)
    g = _global(tmp_path)
    spec = _spec(tmp_path, generation=7, runtime_id="g7-b2c3d4e5")
    adapter = AiCivObserverProgramViewAdapter(g, spec)
    payload = adapter.write_session_payload()

    assert [call["url"].split("?")[0] for call in calls] == [
        f"{BASE_URL}/api/meta",
        f"{BASE_URL}/api/health",
        f"{BASE_URL}/api/world/snapshot",
    ]
    assert calls[2]["headers"] == {"X-Moyo-Prefetch": "1"}
    assert not any("/api/events" in call["url"] for call in calls)
    assert payload["corner"] == CORNER_ID
    record = payload["record"]
    assert record["corner"] == CORNER_ID
    assert record["isSyntheticFixture"] is False
    assert record["production"]["passiveEventsFilter"] is True
    assert record["production"]["narrationStatus"] == "llm"
    assert record["observation"]["materialContract"]["eventsEndpointUsed"] is False
    assert record["observation"]["summary"] == "LLM生成の観測概要です。"
    assert record["observation"]["whatChanged"] == ["人口増加を短く説明しました。"]
    assert record["observation"]["whyItMatters"] == "増加の定着を追う必要があります。"
    assert record["observation"]["nextFocus"] == ["新規個体が残るか"]
    assert record["observation"]["citationKeepUrl"] is True
    assert any("/api/world/snapshot" in url for url in record["observation"]["primarySources"])

    loaded = load_payload(adapter.payload_path)
    assert loaded["ok"] is True and loaded["corner"] == CORNER_ID
    assert loaded["view"] == VIEW_NAME
    assert loaded["isSynthetic"] is False
    assert loaded["citationUrls"]
    assert loaded["statusEntry"]["totalFrames"] == len(loaded["frames"])
    assert pending_path(g.state_dir).is_file()
    identity = {
        "game": spec.game,
        "runtime_id": spec.runtime_id,
        "generation": spec.generation,
        "lease_id": spec.lease_id,
    }
    pending = json.loads(pending_path(g.state_dir).read_text(encoding="utf-8"))
    assert pending["schemaVersion"] == 2
    assert pending["runtime_identity"] == identity
    wrong_identity = dict(identity, lease_id=str(uuid.uuid4()))
    assert finalize_pending(g.state_dir, expected_identity=wrong_identity) is False
    assert pending_path(g.state_dir).is_file()

    assert finalize_pending(g.state_dir, expected_identity=identity) is True
    stored = json.loads((Path(g.state_dir) / "ai_civ_observer_last.json").read_text(encoding="utf-8"))
    assert stored["regionId"] == "garden-1"
    assert stored["tick"] == _snapshot()["tick"]
    assert stored["livingAgentIds"]
    assert not pending_path(g.state_dir).exists()


def test_previous_record_filters_events_and_marks_introduced_events_pending(tmp_path, monkeypatch):
    import docich.adapters.ai_civ_observer_program as program

    calls = []
    monkeypatch.setattr(
        program,
        "fetch_observation",
        lambda base_url, *, region_id, previous: client_fetch_observation(
            base_url,
            region_id=region_id,
            previous=previous,
            transport=_transport(calls),
        ),
    )
    g = _global(tmp_path)
    previous = dict(_source_observation()["previous"])
    previous["schemaVersion"] = 1
    previous["observedAt"] = "2026-12-14T00:00:00+09:00"
    previous["sourceBaseUrl"] = BASE_URL
    previous["regionId"] = "garden-1"
    previous["livingAgentIds"] = ["agent-1", "agent-3", "agent-4"]
    previous["metrics"] = {
        "populationLiving": 3,
        "regionPopulation": {"garden-1": 3},
    }
    previous["topicSeeds"] = []
    previous["seenEventIds"] = []
    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    (Path(g.state_dir) / "ai_civ_observer_last.json").write_text(json.dumps(previous), encoding="utf-8")

    adapter = AiCivObserverProgramViewAdapter(g, _spec(tmp_path))
    payload = adapter.write_session_payload()
    assert payload["record"]["production"]["narrationStatus"] == "deterministic-generation_failed"
    topics = payload["record"]["observation"]["topics"]
    assert any("食料不足" in topic for topic in topics)
    assert any("3世代目" in topic for topic in topics)
    pending = json.loads(pending_path(g.state_dir).read_text(encoding="utf-8"))
    assert pending["persist"] is True
    assert set(pending["record"]["seenEventIds"]) == {"evt-1", "evt-2"}


def test_fetch_error_or_disabled_config_fails_closed_without_payload(tmp_path, monkeypatch):
    import docich.adapters.ai_civ_observer_program as program

    def unavailable(*_args, **_kwargs):
        raise AiCivObserverFetchError("unavailable")

    monkeypatch.setattr(program, "fetch_observation", unavailable)
    g = _global(tmp_path)
    adapter = AiCivObserverProgramViewAdapter(g, _spec(tmp_path))
    with pytest.raises(Exception, match="passive observation unavailable"):
        adapter.build_session_payload()
    assert not adapter.payload_path.exists()
    assert not pending_path(g.state_dir).exists()

    disabled = _global(tmp_path / "disabled", enabled=False)
    disabled_adapter = AiCivObserverProgramViewAdapter(disabled, _spec(tmp_path / "disabled"))
    with pytest.raises(Exception, match="disabled"):
        disabled_adapter.build_session_payload()
    assert not disabled_adapter.payload_path.exists()


def _observer_corner_adapter(g):
    return AiCivObserverCornerAdapter(
        g,
        Corner(CORNER_ID, "ai_civ_observer", VIEW_NAME, duration_minutes=5, audio_enabled=False),
    )


def _runtime_identity(*, generation=8, runtime_id="g8-c1d2e3f4"):
    return {
        "game": VIEW_NAME,
        "runtime_id": runtime_id,
        "generation": generation,
        "lease_id": str(uuid.uuid4()),
    }


def _write_rotation_state(adapter, state):
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": 1,
        "game": VIEW_NAME,
        "corner": CORNER_ID,
        **state,
    }
    adapter.state_path.write_text(json.dumps(body), encoding="utf-8")


def test_completed_broadcast_finalizes_only_the_matching_pending_identity(tmp_path, monkeypatch):
    g = _global(tmp_path)
    adapter = _observer_corner_adapter(g)
    request_id = str(uuid.uuid4())
    identity = _runtime_identity()
    write_pending(g.state_dir, {"sentinel": True}, persist=True, runtime_identity=identity)

    def completed_rotation(_request_id):
        _write_rotation_state(adapter, {
            "status": "completed",
            "rotation_request_id": request_id,
            "new_corner_runtime_identity": identity,
        })
        return "completed"

    monkeypatch.setattr(adapter.manager, "run_rotation", completed_rotation)
    assert adapter.run({"request_id": request_id}) == "completed"
    assert json.loads((Path(g.state_dir) / "ai_civ_observer_last.json").read_text(encoding="utf-8")) == {"sentinel": True}
    assert not pending_path(g.state_dir).exists()


def test_interrupted_rotation_discards_pending_without_promoting_it(tmp_path, monkeypatch):
    g = _global(tmp_path)
    adapter = _observer_corner_adapter(g)
    request_id = str(uuid.uuid4())
    write_pending(g.state_dir, {"sentinel": True}, persist=True, runtime_identity=_runtime_identity())

    def interrupted_rotation(_request_id):
        _write_rotation_state(adapter, {
            "status": "interrupted",
            "rotation_request_id": request_id,
            "end_reason": "operator-stopped-before-start",
        })
        return "completed"

    monkeypatch.setattr(adapter.manager, "run_rotation", interrupted_rotation)
    assert adapter.run({"request_id": request_id}) == "completed"
    assert not (Path(g.state_dir) / "ai_civ_observer_last.json").exists()
    assert not pending_path(g.state_dir).exists()


def test_mismatched_completed_identity_is_not_promoted_or_swallowed(tmp_path, monkeypatch):
    g = _global(tmp_path)
    adapter = _observer_corner_adapter(g)
    request_id = str(uuid.uuid4())
    write_pending(g.state_dir, {"sentinel": True}, persist=True, runtime_identity=_runtime_identity())

    def completed_other_runtime(_request_id):
        _write_rotation_state(adapter, {
            "status": "completed",
            "rotation_request_id": request_id,
            "new_corner_runtime_identity": _runtime_identity(runtime_id="g8-d4e5f6a7"),
        })
        return "completed"

    monkeypatch.setattr(adapter.manager, "run_rotation", completed_other_runtime)
    with pytest.raises(CornerExecutionError, match="not finalized"):
        adapter.run({"request_id": request_id})
    assert not (Path(g.state_dir) / "ai_civ_observer_last.json").exists()
    assert pending_path(g.state_dir).exists()


def test_failed_start_reconciliation_and_release_discard_pending(tmp_path, monkeypatch):
    g = _global(tmp_path)
    adapter = _observer_corner_adapter(g)
    request_id = str(uuid.uuid4())
    monkeypatch.setattr(adapter.manager, "reconcile_failed_start", lambda _request_id: True)
    monkeypatch.setattr(adapter.manager, "settle_released_failure", lambda _request_id: True)

    write_pending(g.state_dir, {"sentinel": True}, persist=True, runtime_identity=_runtime_identity())
    assert adapter.reconcile_failed_start(request_id) is True
    assert not pending_path(g.state_dir).exists()
    assert not (Path(g.state_dir) / "ai_civ_observer_last.json").exists()

    write_pending(g.state_dir, {"sentinel": True}, persist=True, runtime_identity=_runtime_identity())
    assert adapter.settle_released_failure(request_id) is True
    assert not pending_path(g.state_dir).exists()
    assert not (Path(g.state_dir) / "ai_civ_observer_last.json").exists()
