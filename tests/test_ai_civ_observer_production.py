import json
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402

from docich.adapters import make_coordinator_adapter  # noqa: E402
from docich.adapters.ai_civ_observer_program import (  # noqa: E402
    AiCivObserverProgramViewAdapter,
    VIEW_NAME,
    finalize_pending,
    pending_path,
    write_pending,
    observer_record_payload,
)
from docich.ai_civ_observer_narration import NarrationResult  # noqa: E402
from docich.ai_civ_viewer_focus import update_focus_from_chat  # noqa: E402
from docich.ai_civ_observer_client import (  # noqa: E402
    AiCivObserverFetchError,
    FetchResponse,
    fetch_observation as client_fetch_observation,
    validate_base_url,
)
from docich.config import load_global  # noqa: E402
from docich.corner_adapters import AiCivObserverCornerAdapter, CornerExecutionError  # noqa: E402
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog  # noqa: E402
from docich.game_switch import (  # noqa: E402
    GameSwitchCoordinator,
    GameSwitchStore,
    RuntimeSpec,
    StepTimeouts,
)
from docich.naming import runtime_names  # noqa: E402
from docich.new_corner_manager import NewCornerManager  # noqa: E402
from docich.new_corner_narration import frame_narration_text  # noqa: E402
from docich.new_corner_runtime import (  # noqa: E402
    OBSERVER_NARRATION_KEYS,
    progress_frames,
)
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
        + ("narration_agents=\"amd-api:DeepSeek-V4.1-Flash\"\n" if narration else "")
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


def test_production_catalog_registers_ai_civ_observer_for_auto_rotation():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == CORNER_ID)
    from docich.ai_civ_observer_config import load_ai_civ_observer_config
    from docich.llm.policy import direct_chain

    observer_config = load_ai_civ_observer_config(g)
    assert direct_chain(observer_config["narration_agents"], {}, max_agents=8) == (
        "amd-api:DeepSeek-V4.1-Flash,"
        "opencode-go-api:beam-contributor,"
        "opencode-go-api:muse-ember-1.1,"
        "cloudflare-api:meta/muse-ember-1.1,"
        "opencode-go-api:deepseek-v4.1-flash")
    assert (row.adapter, row.game) == ("ai_civ_observer", VIEW_NAME)
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 5 and row.audio_enabled is True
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
    # The row-specific config is the gate; the generic new-corner experiment
    # flag intentionally does not gate this independent observer pipeline.
    monkeypatch.delenv("DOCICH_NEW_CORNER_ENABLED", raising=False)
    assert adapter.eligible() is True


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


def test_ai_civ_viewer_owns_the_full_display_when_known(tmp_path, monkeypatch):
    """AI文明観察は全画面寸法が既知なら配信フレーム全体を占有する。

    2026-12-27 オーナー指示 — 見聞・天気等の配信ネイティブ情報画面と
    同じ扱いで、コーナー中だけステータス枠・通知枠を覆う。
    """
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    g = _global(tmp_path)
    g.display.width = 1280
    g.display.height = 720
    g.display.viewport_x = 0
    g.display.viewport_y = 90
    g.display.viewport_width = 960
    g.display.viewport_height = 540

    viewer = make_coordinator_adapter(g, _spec(tmp_path))._viewer_command()

    assert viewer[viewer.index("--x") + 1] == "0"
    assert viewer[viewer.index("--y") + 1] == "0"
    assert viewer[viewer.index("--width") + 1] == "1280"
    assert viewer[viewer.index("--height") + 1] == "720"
    assert "--window-size=1280,720" in viewer


def test_ai_civ_viewer_falls_back_to_the_game_viewport(tmp_path, monkeypatch):
    """display.width/height が無い環境では従来の viewport 提示を維持する。"""
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    g = _global(tmp_path)
    g.display.width = 0
    g.display.height = 0
    g.display.viewport_x = 0
    g.display.viewport_y = 90
    g.display.viewport_width = 960
    g.display.viewport_height = 540

    viewer = make_coordinator_adapter(g, _spec(tmp_path))._viewer_command()

    assert viewer[viewer.index("--x") + 1] == "0"
    assert viewer[viewer.index("--y") + 1] == "90"
    assert viewer[viewer.index("--width") + 1] == "960"
    assert viewer[viewer.index("--height") + 1] == "540"
    assert "--window-size=960,540" in viewer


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
        assert agents == "amd-api:DeepSeek-V4.1-Flash"
        assert env["DOCICH_AI_CIV_NARRATION_ENABLED"] == "1"
        assert env["DOCICH_ALLOW_REAL_AI"] == "1"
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

    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    entry = evidence["entries"]["ai-civilization-observer-view"]
    assert evidence["schema_version"] == 2
    assert entry["status"] == "ok"
    assert entry["stage"] == "production"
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
    assert any(
        item == "系譜: 記録0体 / 両親0体 / 最大世代深度0 / 父母ペア0組 / 妊娠0件 / 年齢 幼0・若0・成3・老0 / 最大兄弟グループ0体"
        for item in record["observation"]["currentMetrics"]
    )
    assert any(
        item == "勢力: A=3人/構1・建0"
        for item in record["observation"]["currentMetrics"]
    )
    assert record["observation"]["individualSpotlights"] == [
        "視聴者指定: !civ focus <個体/地域>（解除 !civ clear）",
        "★ 今日の主役: agent-1（1観測、faction-a）",
        "agent-4（1観測、faction-a）",
        "agent-3（1観測、faction-a）",
    ]
    assert any(
        "人口3→3" in item and "観測1件" in item
        for item in record["observation"]["longTermChronicle"]
    )
    assert record["observation"]["citationKeepUrl"] is True
    assert any("/api/world/snapshot" in url for url in record["observation"]["primarySources"])

    loaded = load_payload(adapter.payload_path)
    assert loaded["ok"] is True and loaded["corner"] == CORNER_ID
    assert loaded["view"] == VIEW_NAME
    assert loaded["isSynthetic"] is False
    assert loaded["citationUrls"]
    assert loaded["statusEntry"]["totalFrames"] == len(loaded["frames"])
    world_visual = record["observation"]["worldMapVisual"]
    assert world_visual["width"] == 4 and world_visual["height"] == 4
    assert world_visual["terrain"] == ["~~~~", "~..~", "~.T^", "~~~~"]
    assert world_visual["structures"] == [[2, 2, "C"]]
    assert world_visual["agents"] == [[1, 1, "A"], [2, 1, "A"], [1, 2, "A"]]
    assert record["observation"]["worldMapNarration"].startswith("中心地域の簡易地図です。")
    assert record["observation"]["haloWorldMapVisual"] is None
    assert "公開座標がない" in record["observation"]["haloWorldMapNarration"]
    assert loaded["observerMaps"]["world"] == world_visual
    assert loaded["observerMaps"]["halo"] is None
    world_frame = next(frame for frame in loaded["frames"] if frame["key"] == "worldMap")
    assert world_frame["narration"] == record["observation"]["worldMapNarration"]
    halo_frame = next(frame for frame in loaded["frames"] if frame["key"] == "haloWorldMap")
    assert halo_frame["narration"] == record["observation"]["haloWorldMapNarration"]
    assert pending_path(g.state_dir).is_file()
    pending = json.loads(pending_path(g.state_dir).read_text(encoding="utf-8"))
    assert pending["schemaVersion"] == 2
    assert pending["runtimeIdentity"] == {
        "game": VIEW_NAME,
        "runtime_id": spec.runtime_id,
        "generation": spec.generation,
        "lease_id": spec.lease_id,
    }

    mismatched = dict(pending["runtimeIdentity"])
    mismatched["lease_id"] = str(uuid.uuid4())
    assert finalize_pending(g.state_dir, runtime_identity=mismatched) is False
    assert pending_path(g.state_dir).is_file()
    assert not (Path(g.state_dir) / "ai_civ_observer_last.json").exists()

    assert finalize_pending(g.state_dir, runtime_identity=pending["runtimeIdentity"]) is True
    stored = json.loads((Path(g.state_dir) / "ai_civ_observer_last.json").read_text(encoding="utf-8"))
    assert stored["regionId"] == "garden-1"
    assert stored["tick"] == _snapshot()["tick"]
    assert stored["livingAgentIds"]
    assert [track["id"] for track in stored["focusAgentTracks"]] == ["agent-1", "agent-4", "agent-3"]
    assert not pending_path(g.state_dir).exists()


def test_viewer_focus_command_prioritizes_the_matched_agent_in_the_payload(tmp_path, monkeypatch):
    import docich.adapters.ai_civ_observer_program as program

    calls = []

    def fake_fetch(base_url, *, region_id, previous):
        return client_fetch_observation(
            base_url,
            region_id=region_id,
            previous=previous,
            transport=_transport(calls),
        )

    monkeypatch.setattr(program, "fetch_observation", fake_fetch)
    g = _global(tmp_path)
    update_focus_from_chat(
        g.state_dir,
        text="!civ focus agent-1",
        msg_id="focus-msg-1",
        now="2026-12-15T00:00:00+00:00",
    )

    adapter = AiCivObserverProgramViewAdapter(g, _spec(tmp_path))
    payload = adapter.write_session_payload()
    record = payload["record"]
    assert record["observation"]["individualSpotlights"][0].startswith("視聴者指定: !civ focus")
    assert record["observation"]["individualSpotlights"][1].startswith("視聴者注目個体: agent-1")
    assert record["observation"]["nextFocus"][0] == "視聴者指定の注目個体の存続・行動"

    pending = json.loads(pending_path(g.state_dir).read_text(encoding="utf-8"))
    assert pending["record"]["focusAgentTracks"][0]["id"] == "agent-1"


def test_invalid_narration_input_uses_the_deterministic_record(tmp_path, monkeypatch):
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
    monkeypatch.setattr(program, "generate_narration", lambda *args, **kwargs: NarrationResult("invalid_input"))

    payload = AiCivObserverProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path)
    ).write_session_payload()

    assert payload["record"]["production"]["narrationStatus"] == "deterministic-invalid_input"
    assert payload["record"]["observation"]["summary"]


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
    previous["observedAt"] = (
        datetime.now(timezone(timedelta(hours=9))) - timedelta(hours=1)
    ).isoformat(timespec="seconds")
    previous["sourceBaseUrl"] = BASE_URL
    previous["regionId"] = "garden-1"
    previous["livingAgentIds"] = ["agent-1", "agent-3", "agent-4"]
    previous["metrics"] = {
        "populationLiving": 3,
        "regionPopulation": {"garden-1": 3},
    }
    previous["topicSeeds"] = []
    previous["seenEventIds"] = []
    previous["predictionSeeds"] = [
        {"kind": "population", "tick": 30, "populationLiving": 3},
        {"kind": "event_followup", "tick": 30, "eventKind": "resource_gathered"},
    ]
    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    (Path(g.state_dir) / "ai_civ_observer_last.json").write_text(json.dumps(previous), encoding="utf-8")

    adapter = AiCivObserverProgramViewAdapter(g, _spec(tmp_path))
    payload = adapter.write_session_payload()
    assert payload["record"]["production"]["narrationStatus"] == "deterministic-generation_failed"
    metrics = payload["record"]["observation"]["currentMetrics"]
    assert any("人口推移:" in item for item in metrics)
    assert any(
        item.startswith("健康: HP平均")
        for item in payload["record"]["observation"]["resourceCensus"]
    )
    assert payload["record"]["observation"]["worldMap"].startswith("地図:")
    assert "\n~2A~" in payload["record"]["observation"]["worldMap"]
    assert "\n~AC1" in payload["record"]["observation"]["worldMap"]
    assert payload["record"]["observation"]["predictionReview"] == [
        "人口は前回注目時の3体から3体（+0）。",
        "resource_gathered の続報は観測イベント内で1件。",
    ]
    topics = payload["record"]["observation"]["topics"]
    assert any("食料不足" in topic for topic in topics)
    assert any("3世代目" in topic for topic in topics)
    pending = json.loads(pending_path(g.state_dir).read_text(encoding="utf-8"))
    assert payload["record"]["observation"]["weeklySummary"][0].startswith("直近7日の観測2件")
    assert pending["persist"] is True
    assert set(pending["record"]["seenEventIds"]) == {"evt-1", "evt-2"}
    assert [entry["tick"] for entry in pending["record"]["metricsHistory"]] == [30, 42]
    assert pending["record"]["episodeNumber"] == 2
    assert payload["record"]["observation"]["title"].startswith("AI文明観察日記 第2回『")
    assert {
        key: pending["record"]["metricsHistory"][-1][key]
        for key in ("agentConversationEvents", "tradeCompletedEvents", "tradeFailedEvents")
    } == {"agentConversationEvents": 1, "tradeCompletedEvents": 0, "tradeFailedEvents": 0}
    assert any("交流・交易: 会話1・交易成立0・失敗0（公開イベント窓）" in item for item in metrics)
    assert [entry["tick"] for entry in pending["record"]["journal"]] == [30, 42]


def test_population_trend_includes_classified_flow_sparklines():
    from docich.adapters.ai_civ_observer_program import _population_trend_text

    text = _population_trend_text([
        {
            "tick": 1,
            "populationLiving": 10,
            "births": 2,
            "deaths": 1,
            "newborns": 1,
            "arrivals": 1,
            "confirmedDeaths": 1,
            "unattributedDepartures": 0,
            "crossRegionArrivals": 1,
            "crossRegionDepartures": 1,
        },
        {
            "tick": 2,
            "populationLiving": 11,
            "births": 1,
            "deaths": 0,
            "newborns": 1,
            "arrivals": 0,
            "confirmedDeaths": 0,
            "unattributedDepartures": 0,
            "crossRegionArrivals": 0,
            "crossRegionDepartures": 0,
        },
    ])
    assert text is not None
    assert "人口推移:" in text
    assert "窓内訳・移住示唆(最大1) 出生" in text
    assert "流入" in text
    assert "跨地域流入" in text
    assert "跨地域流出" in text
    assert "死亡確認" in text

    legacy = _population_trend_text([
        {"tick": 1, "populationLiving": 10},
        {"tick": 2, "populationLiving": 11},
    ])
    assert legacy is not None
    assert "窓内訳" not in legacy


def test_record_payload_places_the_flow_trend_in_current_metrics():
    class Response:
        url = f"{BASE_URL}/api/world/snapshot?region=garden-1"
        text = "{}"

    history = [
        {
            "tick": 1,
            "observedAt": "2026-12-15T00:00:00+09:00",
            "populationLiving": 10,
            "births": 2,
            "deaths": 1,
            "newborns": 1,
            "arrivals": 1,
            "confirmedDeaths": 1,
            "unattributedDepartures": 0,
            "crossRegionArrivals": 1,
            "crossRegionDepartures": 1,
            "tileFood": 2,
            "tileFoodCapacity": 9,
            "tileWood": 6,
            "tileStone": 5,
            "tileWoodPositiveTiles": 1,
            "tileWoodDepletedTiles": 1,
            "tileStonePositiveTiles": 1,
            "tileStoneDepletedTiles": 0,
            "tileFoodPositiveTiles": 1,
            "tileFoodDepletedTiles": 0,
            "storedFood": 1,
            "storedWood": 8,
            "storedStone": 17,
            "carriedFood": 3,
            "carriedWood": 2,
            "carriedStone": 3,
            "noCarriedFoodAgents": 0,
            "energyZeroAgents": 0,
            "energyObservedAgents": 10,
            "energyTotal": 420,
            "energyExhaustedAgents": 0,
            "energyLowAgents": 2,
            "energyMidAgents": 7,
            "energyHighAgents": 1,
            "agentConversationEvents": 1,
            "tradeCompletedEvents": 0,
            "tradeFailedEvents": 0,
            "conversationTopicClassifiedEvents": 1,
            "conversationWarningEvents": 0,
            "conversationResourceReportEvents": 0,
            "conversationConstructionEvents": 0,
            "conversationLogisticsEvents": 0,
            "conversationTradeEvents": 0,
            "conversationSupplyShortageEvents": 1,
            "conversationGoalEvents": 0,
            "tradeResourceClassifiedEvents": 0,
            "tradeOfferWood": 0,
            "tradeOfferStone": 0,
            "tradeOfferFood": 0,
            "tradeRequestWood": 0,
            "tradeRequestStone": 0,
            "tradeRequestFood": 0,
            "resourceGatheredEvents": 1,
            "resourceGatheredClassifiedEvents": 1,
            "resourceGatheredWood": 1,
            "resourceGatheredStone": 0,
            "resourceGatheredFood": 0,
            "resourceDepletedEvents": 0,
            "resourceDepletedClassifiedEvents": 0,
            "resourceDepletedWood": 0,
            "resourceDepletedStone": 0,
            "resourceDepletedFood": 0,
            "resourcesDepositedEvents": 1,
            "resourcesDepositedClassifiedEvents": 1,
            "resourcesDepositedWood": 2,
            "resourcesDepositedStone": 0,
            "resourcesDepositedFood": 0,
            "constructionStartedEvents": 0,
            "constructionStartedClassifiedEvents": 0,
            "constructionStartedCampEvents": 0,
            "constructionStartedStorehouseEvents": 0,
            "constructionStartedMarketEvents": 0,
            "constructionStartedWorkshopEvents": 0,
            "constructionProgressEvents": 0,
            "constructionCompletedEvents": 0,
            "constructionCompletedClassifiedEvents": 0,
            "constructionCompletedCampEvents": 0,
            "constructionCompletedStorehouseEvents": 0,
            "constructionCompletedMarketEvents": 0,
            "constructionCompletedWorkshopEvents": 0,
            "agentDiedEvents": 0,
            "agentDiedCauseClassifiedEvents": 0,
            "agentDiedNaturalLifespanEvents": 0,
            "agentDiedBasalFoodDeficitEvents": 0,
            "agentDiedStarvationEvents": 0,
            "agentDiedLifeStageClassifiedEvents": 0,
            "agentDiedInfantEvents": 0,
            "agentDiedJuvenileEvents": 0,
            "agentDiedAdultEvents": 0,
            "agentDiedElderEvents": 0,
            "pregnancyLostEvents": 0,
            "pregnancyLostOutcomeClassifiedEvents": 0,
            "pregnancyLostGestationalParentDiedEvents": 0,
            "pregnancyLostDeathCauseClassifiedEvents": 0,
            "pregnancyLostNaturalLifespanEvents": 0,
            "pregnancyLostBasalFoodDeficitEvents": 0,
            "pregnancyLostStarvationEvents": 0,
            "socialObservedAgents": 8,
            "socialAgentsWithMemory": 4,
            "socialMemoryEntries": 6,
            "socialReciprocalPairs": 1,
            "socialMemoryFullAgents": 0,
            "socialRecencyMemoryEdges": 6,
            "socialRecencyActiveEdges": 5,
            "socialRecencyRecentEdges": 1,
            "socialRecencyDormantEdges": 0,
            "observedStructures": 3,
            "buildingStructures": 0,
            "structureStorageObservedStructures": 2,
            "structureStorageCapacityTotal": 620,
            "structureStorageStoredWood": 110,
            "structureStorageStoredStone": 50,
            "structureStorageStoredFood": 15,
            "structureStorageFullStructures": 0,
            "structureStorageFoodPositiveStructures": 1,
        },
        {
            "tick": 2,
            "observedAt": "2026-12-15T00:05:00+09:00",
            "populationLiving": 11,
            "births": 1,
            "deaths": 0,
            "newborns": 1,
            "arrivals": 0,
            "confirmedDeaths": 0,
            "unattributedDepartures": 0,
            "crossRegionArrivals": 0,
            "crossRegionDepartures": 0,
            "tileFood": 4,
            "tileFoodCapacity": 9,
            "tileWood": 8,
            "tileStone": 6,
            "tileWoodPositiveTiles": 2,
            "tileWoodDepletedTiles": 1,
            "tileStonePositiveTiles": 1,
            "tileStoneDepletedTiles": 1,
            "tileFoodPositiveTiles": 1,
            "tileFoodDepletedTiles": 0,
            "storedFood": 5,
            "storedWood": 10,
            "storedStone": 20,
            "carriedFood": 7,
            "carriedWood": 3,
            "carriedStone": 4,
            "noCarriedFoodAgents": 2,
            "energyZeroAgents": 1,
            "energyObservedAgents": 11,
            "energyTotal": 440,
            "energyExhaustedAgents": 1,
            "energyLowAgents": 2,
            "energyMidAgents": 6,
            "energyHighAgents": 2,
            "agentConversationEvents": 2,
            "tradeCompletedEvents": 1,
            "tradeFailedEvents": 1,
            "conversationTopicClassifiedEvents": 2,
            "conversationWarningEvents": 1,
            "conversationResourceReportEvents": 0,
            "conversationConstructionEvents": 0,
            "conversationLogisticsEvents": 0,
            "conversationTradeEvents": 0,
            "conversationSupplyShortageEvents": 1,
            "conversationGoalEvents": 0,
            "tradeResourceClassifiedEvents": 1,
            "tradeOfferWood": 0,
            "tradeOfferStone": 0,
            "tradeOfferFood": 2,
            "tradeRequestWood": 0,
            "tradeRequestStone": 1,
            "tradeRequestFood": 0,
            "resourceGatheredEvents": 2,
            "resourceGatheredClassifiedEvents": 1,
            "resourceGatheredWood": 3,
            "resourceGatheredStone": 0,
            "resourceGatheredFood": 1,
            "resourceDepletedEvents": 1,
            "resourceDepletedClassifiedEvents": 1,
            "resourceDepletedWood": 0,
            "resourceDepletedStone": 1,
            "resourceDepletedFood": 0,
            "resourcesDepositedEvents": 1,
            "resourcesDepositedClassifiedEvents": 1,
            "resourcesDepositedWood": 4,
            "resourcesDepositedStone": 0,
            "resourcesDepositedFood": 0,
            "constructionStartedEvents": 2,
            "constructionStartedClassifiedEvents": 1,
            "constructionStartedCampEvents": 1,
            "constructionStartedStorehouseEvents": 0,
            "constructionStartedMarketEvents": 0,
            "constructionStartedWorkshopEvents": 0,
            "constructionProgressEvents": 3,
            "constructionCompletedEvents": 1,
            "constructionCompletedClassifiedEvents": 1,
            "constructionCompletedCampEvents": 0,
            "constructionCompletedStorehouseEvents": 0,
            "constructionCompletedMarketEvents": 1,
            "constructionCompletedWorkshopEvents": 0,
            "agentDiedEvents": 2,
            "agentDiedCauseClassifiedEvents": 2,
            "agentDiedNaturalLifespanEvents": 1,
            "agentDiedBasalFoodDeficitEvents": 1,
            "agentDiedStarvationEvents": 0,
            "agentDiedLifeStageClassifiedEvents": 1,
            "agentDiedInfantEvents": 0,
            "agentDiedJuvenileEvents": 0,
            "agentDiedAdultEvents": 0,
            "agentDiedElderEvents": 1,
            "pregnancyLostEvents": 1,
            "pregnancyLostOutcomeClassifiedEvents": 1,
            "pregnancyLostGestationalParentDiedEvents": 1,
            "pregnancyLostDeathCauseClassifiedEvents": 1,
            "pregnancyLostNaturalLifespanEvents": 0,
            "pregnancyLostBasalFoodDeficitEvents": 0,
            "pregnancyLostStarvationEvents": 1,
            "socialObservedAgents": 9,
            "socialAgentsWithMemory": 5,
            "socialMemoryEntries": 8,
            "socialReciprocalPairs": 2,
            "socialMemoryFullAgents": 1,
            "socialRecencyMemoryEdges": 8,
            "socialRecencyActiveEdges": 6,
            "socialRecencyRecentEdges": 1,
            "socialRecencyDormantEdges": 1,
            "observedStructures": 4,
            "buildingStructures": 1,
            "structureStorageObservedStructures": 3,
            "structureStorageCapacityTotal": 740,
            "structureStorageStoredWood": 180,
            "structureStorageStoredStone": 80,
            "structureStorageStoredFood": 30,
            "structureStorageFullStructures": 1,
            "structureStorageFoodPositiveStructures": 2,
        },
    ]
    draft = {
        "regionId": "garden-1",
        "tick": 2,
        "previousTick": 1,
        "populationDelta": 1,
        "births": 1,
        "deaths": 0,
        "eventActivity": {
            "classificationPresent": True,
            "agentConversationEvents": 2,
            "tradeCompletedEvents": 1,
            "tradeFailedEvents": 1,
            "conversationTopicClassifiedEvents": 2,
            "conversationWarningEvents": 1,
            "conversationResourceReportEvents": 0,
            "conversationConstructionEvents": 0,
            "conversationLogisticsEvents": 0,
            "conversationTradeEvents": 0,
            "conversationSupplyShortageEvents": 1,
            "conversationGoalEvents": 0,
            "tradeResourceClassifiedEvents": 1,
            "tradeOfferWood": 0,
            "tradeOfferStone": 0,
            "tradeOfferFood": 2,
            "tradeRequestWood": 0,
            "tradeRequestStone": 1,
            "tradeRequestFood": 0,
            "resourceGatheredEvents": 2,
            "resourceGatheredClassifiedEvents": 1,
            "resourceGatheredWood": 3,
            "resourceGatheredStone": 0,
            "resourceGatheredFood": 1,
            "resourceDepletedEvents": 1,
            "resourceDepletedClassifiedEvents": 1,
            "resourceDepletedWood": 0,
            "resourceDepletedStone": 1,
            "resourceDepletedFood": 0,
            "resourcesDepositedEvents": 1,
            "resourcesDepositedClassifiedEvents": 1,
            "resourcesDepositedWood": 4,
            "resourcesDepositedStone": 0,
            "resourcesDepositedFood": 0,
            "constructionStartedEvents": 2,
            "constructionStartedClassifiedEvents": 1,
            "constructionStartedCampEvents": 1,
            "constructionStartedStorehouseEvents": 0,
            "constructionStartedMarketEvents": 0,
            "constructionStartedWorkshopEvents": 0,
            "constructionProgressEvents": 3,
            "constructionCompletedEvents": 1,
            "constructionCompletedClassifiedEvents": 1,
            "constructionCompletedCampEvents": 0,
            "constructionCompletedStorehouseEvents": 0,
            "constructionCompletedMarketEvents": 1,
            "constructionCompletedWorkshopEvents": 0,
            "agentDiedEvents": 2,
            "agentDiedCauseClassifiedEvents": 2,
            "agentDiedNaturalLifespanEvents": 1,
            "agentDiedBasalFoodDeficitEvents": 1,
            "agentDiedStarvationEvents": 0,
            "agentDiedLifeStageClassifiedEvents": 1,
            "agentDiedInfantEvents": 0,
            "agentDiedJuvenileEvents": 0,
            "agentDiedAdultEvents": 0,
            "agentDiedElderEvents": 1,
            "pregnancyLostEvents": 1,
            "pregnancyLostOutcomeClassifiedEvents": 1,
            "pregnancyLostGestationalParentDiedEvents": 1,
            "pregnancyLostDeathCauseClassifiedEvents": 1,
            "pregnancyLostNaturalLifespanEvents": 0,
            "pregnancyLostBasalFoodDeficitEvents": 0,
            "pregnancyLostStarvationEvents": 1,
        },
        "metrics": {
            "populationLiving": 11,
            "migration": {"pioneerAgents": 1, "familyFollowers": 2, "agentsInvolved": 2},
            "roles": {"rolesPresent": True, "observedAgents": 11, "counts": {"forager": 8, "builder": 3}},
            "agentActivity": {
                "activityPresent": True,
                "observedAgents": 11,
                "autonomyEnabled": 10,
                "autonomyDisabled": 1,
                "counts": {"hauling": 8, "construction": 2, "trading": 1},
            },
            "structures": {
                "observedStructures": 4,
                "active": 3,
                "building": 1,
                "counts": {
                    "camp": {"active": 2, "building": 0},
                    "storehouse": {"active": 1, "building": 0},
                    "workshop": {"active": 0, "building": 1},
                },
            },
            "inventoryCapacity": {
                "inventoryCapacityPresent": True,
                "observedAgents": 11,
                "totalCapacity": 300,
                "totalLoad": 280,
                "fullAgents": 5,
                "minCapacity": 24,
                "maxCapacity": 32,
            },
            "inventoryComposition": {
                "inventoryCompositionPresent": True,
                "observedAgents": 11,
                "emptyAgents": 1,
                "foodOnlyAgents": 6,
                "materialOnlyAgents": 2,
                "mixedAgents": 2,
            },
            "structureStorage": {
                "structureStoragePresent": True,
                "observedStructures": 3,
                "capacityTotal": 740,
                "storedWood": 180,
                "storedStone": 80,
                "storedFood": 30,
                "fullStructures": 1,
                "foodPositiveStructures": 2,
            },
            "energyVitals": {
                "energyVitalsPresent": True,
                "observedAgents": 11,
                "energyTotal": 440,
                "energyMin": 20,
                "energyMax": 80,
                "energyExhaustedAgents": 1,
                "energyLowAgents": 2,
                "energyMidAgents": 6,
                "energyHighAgents": 2,
            },
            "resources": {
                "agentFieldsPresent": True,
                "carried": {"wood": 3, "stone": 4, "food": 7},
                "noCarriedFoodAgents": 2,
                "energyZeroAgents": 1,
                "factionResourcesPresent": True,
                "stored": {"wood": 10, "stone": 20, "food": 5},
                "tile": {"wood": 8, "stone": 6, "food": 4},
                "tileCapacity": {"wood": 10, "stone": 8, "food": 9},
                "tilePositive": {"wood": 2, "stone": 1, "food": 1},
                "tileDepleted": {"wood": 1, "stone": 1, "food": 0},
            },
            "social": {
                "socialMemoryPresent": True,
                "socialObservedAgents": 9,
                "socialAgentsWithMemory": 5,
                "socialMemoryEntries": 8,
                "socialReciprocalPairs": 2,
                "socialMemoryFullAgents": 1,
            },
            "socialRecency": {
                "socialRecencyPresent": True,
                "socialRecencyMemoryEdges": 8,
                "socialRecencyActiveEdges": 6,
                "socialRecencyRecentEdges": 1,
                "socialRecencyDormantEdges": 1,
            },
        },
        "metricsHistory": history,
        "haloPopulationHistory": [
            {
                "regionId": "garden-2",
                "direction": "east",
                "points": [
                    {"tick": 70, "observedAt": "2026-12-15T00:00:00+09:00", "populationLiving": 65},
                    {"tick": 71, "observedAt": "2026-12-15T00:05:00+09:00", "populationLiving": 72},
                ],
            },
        ],
        "haloPopulationDeltas": [
            {
                "regionId": "garden-2",
                "direction": "east",
                "populationBefore": 65,
                "populationAfter": 72,
                "populationDelta": 7,
            },
        ],
        "focusAgentTracks": [
            {
                "id": "agent-1",
                "status": "living",
                "firstSeenTick": 1,
                "lastSeenTick": 2,
                "observations": 2,
                "displayName": "Azure 35",
                "factionId": "azure",
                "lifeStage": "juvenile",
                "generation": 2,
            },
            {
                "id": "agent-2",
                "status": "departed",
                "firstSeenTick": 1,
                "lastSeenTick": 1,
                "observations": 1,
                "departedTick": 2,
                "displayName": "Azure 9",
            },
        ],
        "focusFamilyTracks": [
            {
                "key": "a" * 16,
                "status": "active",
                "firstSeenTick": 1,
                "lastSeenTick": 2,
                "observations": 2,
                "childCount": 3,
                "maxGeneration": 2,
                "label": "Azure 35",
            },
            {
                "key": "b" * 16,
                "status": "unobserved",
                "firstSeenTick": 1,
                "lastSeenTick": 1,
                "observations": 1,
                "childCount": 2,
                "maxGeneration": 1,
                "label": "Azure 9",
                "unobservedTick": 2,
            },
        ],
        "worldMap": "地図:",
        "topics": [],
        "lines": [],
        "nextFocus": [],
        "health": {},
    }
    payload = observer_record_payload(draft, [Response()])
    assert any("窓内訳・移住示唆(最大1) 出生" in item for item in payload["observation"]["currentMetrics"])
    assert any("跨地域流入" in item for item in payload["observation"]["currentMetrics"])
    assert any("死亡推移(最大2): 計▁█ 寿命▁▅ 食不足▁▅ 飢餓▁▁" in item for item in payload["observation"]["currentMetrics"])
    assert any("死亡イベント2（寿命1・食料不足1 / 老1・段不明1）" in item for item in payload["observation"]["currentMetrics"])
    assert any("妊娠喪失推移▁█（0→1）" in item for item in payload["observation"]["currentMetrics"])
    assert any("妊娠喪失1（母体死1）" in item for item in payload["observation"]["currentMetrics"])
    assert any("会話話題推移(最大2): 資需▅█ 建搬▁▁ 交易▁▁ 目標▁▁" in item for item in payload["observation"]["currentMetrics"])
    assert any("交流・交易: 会話2・交易成立1・失敗1（公開イベント窓） / 話題: 警告1・不足1 / 交易資源: 供(食2)・求(石1)" in item for item in payload["observation"]["currentMetrics"])
    assert (
        "交流・交易推移(最大2): 会話▅█ 成立▁▅ 失敗▁▅ / "
        "会話話題推移(最大2): 資需▅█ 建搬▁▁ 交易▁▁ 目標▁▁ / "
        "関係推移(最大9): 対象▇█ 保持▄▅ 記憶▆▇ 往復▂▃ 上限▁▂ 96内▅▆ 97-960▂▂ 休眠▁▂ / "
        "現在: 記憶8件・往復2組・保持5/9体・上限8到達1 / 鮮度: 96内6・97-960:1・休眠1"
    ) in payload["observation"]["currentMetrics"]
    assert any(
        item == "人口: 11 体 / 移住関連2体（開拓1・家族移動2） / 役割 forager8・builder3 / 行動 搬送8・建設2・他1 / 自律10・外部1"
        for item in payload["observation"]["currentMetrics"]
    )
    assert "周辺人口変化: 東+7（65→72）" in payload["observation"]["currentMetrics"]
    assert "周辺人口推移: 東▁█（65→72）" in payload["observation"]["currentMetrics"]
    assert payload["observation"]["resourceCensus"] == [
        "食料: 携帯7・備蓄5・地表4/9",
        "木材: 携帯3・備蓄10・地表8/10 / 石材: 携帯4・備蓄20・地表6/8 / 地表タイル: 木2/3・石1/2・食1/1 / 窓内資源: 採取(木3・食1)・採取不明1・保管(木4)・枯渇(石1)",
        "個体状態: 携帯食0が2体 / エネルギー: 平均40.0・範囲20〜80・0が1体・1〜24が2体・75以上が2体",
        "携行容量: 280/300・満載5/11体（24〜32）",
        "携行構成: 空1・食のみ6・資材のみ2・混在2",
        "構造物保管: 食30・木180・石80 / 290/740・満杯1/3・食あり2",
        "構造物保管推移: 利用率28%→39%・食▅█（15→30）",
        "構造物: camp稼働2・storehouse稼働1 / workshop建設中1（計4） / 推移(最大4): 計▆█ 建設▁▃ / 建設イベント(最大3): 開始▁▆ 進行▁█ 完成▁▃",
        "食料推移(最大7): 携帯▄█ 備蓄▂▆ 地表▃▅ / 資材推移(最大30): 携帯▂▃ 備蓄▇█ 地表▄▄ / 交易量▁█（0→3） / 枯渇タイル▅█（1→2） / 採取量▁█（1→4） / 保管量▁█（2→4） / 枯渇発生▁█（0→1）",
        "個体状態推移(最大2): 食0▁█ エネ0▁▅ / エネ総量▁█（420→440）",
    ]
    assert payload["observation"]["individualSpotlights"] == [
        "視聴者指定: !civ focus <個体/地域>（解除 !civ clear）",
        "★ 今日の主役: Azure 35（2観測、若、世代2、azure）",
        "Azure 9（1観測、現在は観測外）",
        "Azure 35系（子3体、最大世代2、2観測）",
        "Azure 9系（最後は子2体、現在は観測内で子孫不明）",
    ]



def test_record_payload_integrates_trait_history_into_the_lineage_line():
    class Response:
        url = f"{BASE_URL}/api/world/snapshot?region=garden-1"
        text = "{}"

    history = [
        {
            "populationLiving": 3,
            "traitObservedAgents": 2,
            "traitVitalityAverageMilli": 1000,
            "traitCarryingCapacityAverageMilli": 1020,
            "reproductiveRoleObservedAgents": 1,
            "gestationalAgents": 1,
            "partnerAgents": 0,
            "birthExperiencedAgents": 0,
            "postpartumCooldownAgents": 0,
            "lineageRecords": 2,
            "lineageParentedAgents": 2,
            "lineageMaxGeneration": 1,
            "lineageFamilyGroups": 1,
            "lineageLargestSiblingGroup": 2,
            "lineagePregnancies": 0,
            "lineageInfantAgents": 0,
            "lineageJuvenileAgents": 1,
            "lineageAdultAgents": 2,
            "lineageElderAgents": 0,
        },
        {
            "populationLiving": 3,
            "traitObservedAgents": 2,
            "traitVitalityAverageMilli": 1020,
            "traitCarryingCapacityAverageMilli": 1000,
            "reproductiveRoleObservedAgents": 2,
            "gestationalAgents": 1,
            "partnerAgents": 1,
            "birthExperiencedAgents": 1,
            "postpartumCooldownAgents": 0,
            "lineageRecords": 2,
            "lineageParentedAgents": 2,
            "lineageMaxGeneration": 1,
            "lineageFamilyGroups": 1,
            "lineageLargestSiblingGroup": 2,
            "lineagePregnancies": 1,
            "lineageInfantAgents": 0,
            "lineageJuvenileAgents": 0,
            "lineageAdultAgents": 3,
            "lineageElderAgents": 0,
        },
    ]
    draft = {
        "regionId": "garden-1",
        "tick": 2,
        "previousTick": 1,
        "populationDelta": 0,
        "births": 0,
        "deaths": 0,
        "metrics": {
            "populationLiving": 3,
            "lineage": {
                "demographicsPresent": True,
                "lineageRecords": 2,
                "parented": 2,
                "maxGeneration": 1,
                "familyGroups": 1,
                "largestSiblingGroup": 2,
                "pregnancies": 0,
                "reproductiveRoleObservedAgents": 2,
                "gestationalAgents": 1,
                "partnerAgents": 1,
                "birthExperiencedAgents": 1,
                "postpartumCooldownAgents": 0,
                "lifeStages": {"infant": 0, "juvenile": 1, "adult": 2, "elder": 0},
            },
            "traits": {
                "traitsPresent": True,
                "observedAgents": 2,
                "vitalityAverageMilli": 1000,
                "vitalityMinMilli": 900,
                "vitalityMaxMilli": 1100,
                "carryingCapacityAverageMilli": 1010,
                "carryingCapacityMinMilli": 950,
                "carryingCapacityMaxMilli": 1050,
            },
        },
        "metricsHistory": history,
        "worldMap": "地図:",
        "topics": [],
        "lines": [],
        "nextFocus": [],
        "health": {},
    }

    payload = observer_record_payload(draft, [Response()])

    assert any(
        item.startswith("系譜: ")
        and "形質 観測2/3体・体力1.00(0.90〜1.10)・携行1.01(0.95〜1.05)" in item
        and "形質推移・体力▁█(1.00→1.02)・携行█▁(1.02→1.00)" in item
        for item in payload["observation"]["currentMetrics"]
    )
    assert "人口: 3 体 / 生殖2/3(妊娠側1・相手側1)・出産経験1・産後待機0 / 生殖推移(最大2) 観測▅█(1→2) 産経▁▅(0→1) 産後▁▁(0→0) / 系譜推移(最大3) 幼▁▁ 若▃▁ 成▆█ 老▁▁ 妊娠▁▃" in payload["observation"]["currentMetrics"]


def test_lineage_history_suffix_renders_only_bounded_consistent_trends():
    from docich.adapters.ai_civ_observer_program import _lineage_history_suffix

    base = {
        "populationLiving": 3,
        "lineageRecords": 2,
        "lineageParentedAgents": 2,
        "lineageMaxGeneration": 1,
        "lineageFamilyGroups": 1,
        "lineageLargestSiblingGroup": 2,
        "lineagePregnancies": 0,
        "lineageInfantAgents": 0,
        "lineageJuvenileAgents": 1,
        "lineageAdultAgents": 2,
        "lineageElderAgents": 0,
    }
    history = [dict(base), dict(base, lineagePregnancies=1)]
    assert _lineage_history_suffix(history) == " / 系譜推移(最大2) 幼▁▁ 若▅▅ 成██ 老▁▁ 妊娠▁▅"

    broken = [dict(base), dict(base, lineageAdultAgents=1)]
    assert _lineage_history_suffix(broken) == ""

    legacy = [{"populationLiving": 3}, dict(base)]
    assert _lineage_history_suffix(legacy) == ""


def test_trait_history_suffix_renders_only_bounded_average_trends():
    from docich.adapters.ai_civ_observer_program import _trait_history_suffix, _trait_metrics_suffix

    history = [
        {"traitObservedAgents": 0, "traitVitalityAverageMilli": 0, "traitCarryingCapacityAverageMilli": 0},
        {"traitObservedAgents": 2, "traitVitalityAverageMilli": 1000, "traitCarryingCapacityAverageMilli": 1020},
        {"traitObservedAgents": 2, "traitVitalityAverageMilli": 1020, "traitCarryingCapacityAverageMilli": 1000},
    ]
    assert _trait_history_suffix(history) == " / 形質推移・体力▁█(1.00→1.02)・携行█▁(1.02→1.00)"

    metrics = {
        "populationLiving": 3,
        "traits": {
            "traitsPresent": True,
            "observedAgents": 2,
            "vitalityAverageMilli": 1000,
            "vitalityMinMilli": 900,
            "vitalityMaxMilli": 1100,
            "carryingCapacityAverageMilli": 1000,
            "carryingCapacityMinMilli": 950,
            "carryingCapacityMaxMilli": 1050,
        },
    }
    suffix = _trait_metrics_suffix(metrics, history)
    assert " / 形質推移・体力▁█(1.00→1.02)・携行█▁(1.02→1.00)" in suffix
    assert "agent-" not in suffix

    incomplete = [dict(row) for row in history]
    del incomplete[-1]["traitVitalityAverageMilli"]
    assert _trait_history_suffix(incomplete) == ""


def test_trait_metrics_suffix_renders_only_aggregate_ratios():
    from docich.adapters.ai_civ_observer_program import _trait_metrics_suffix

    suffix = _trait_metrics_suffix({
        "populationLiving": 3,
        "traits": {
            "traitsPresent": True,
            "observedAgents": 2,
            "vitalityAverageMilli": 1000,
            "vitalityMinMilli": 900,
            "vitalityMaxMilli": 1100,
            "carryingCapacityAverageMilli": 1000,
            "carryingCapacityMinMilli": 950,
            "carryingCapacityMaxMilli": 1050,
        },
    })

    assert suffix == " / 形質 観測2/3体・体力1.00(0.90〜1.10)・携行1.00(0.95〜1.05)"
    assert "agent-" not in suffix
    assert _trait_metrics_suffix({"populationLiving": 3, "traits": {"traitsPresent": False}}) == ""


def test_reproductive_history_suffix_renders_only_bounded_count_trends():
    from docich.adapters.ai_civ_observer_program import _reproductive_history_suffix

    rows = [
        {
            "populationLiving": 31,
            "reproductiveRoleObservedAgents": 4,
            "gestationalAgents": 2,
            "partnerAgents": 2,
            "birthExperiencedAgents": 2,
            "postpartumCooldownAgents": 0,
        },
        {
            "populationLiving": 31,
            "reproductiveRoleObservedAgents": 4,
            "gestationalAgents": 2,
            "partnerAgents": 2,
            "birthExperiencedAgents": 2,
            "postpartumCooldownAgents": 0,
        },
    ]
    suffix = _reproductive_history_suffix(rows)

    assert suffix == " / 生殖推移(最大4) 観測██(4→4) 産経▅▅(2→2) 産後▁▁(0→0)"
    assert "agent-" not in suffix

    incomplete = [dict(row) for row in rows]
    del incomplete[-1]["gestationalAgents"]
    assert _reproductive_history_suffix(incomplete) == ""

    zero_rows = [dict(row, reproductiveRoleObservedAgents=0, gestationalAgents=0,
                      partnerAgents=0, birthExperiencedAgents=0,
                      postpartumCooldownAgents=0) for row in rows]
    assert _reproductive_history_suffix(zero_rows) == ""


def test_reproductive_metrics_suffix_renders_only_bounded_counts():
    from docich.adapters.ai_civ_observer_program import _reproductive_metrics_suffix

    metrics = {
        "populationLiving": 31,
        "lineage": {
            "reproductiveRoleObservedAgents": 4,
            "gestationalAgents": 2,
            "partnerAgents": 2,
            "birthExperiencedAgents": 2,
            "postpartumCooldownAgents": 0,
        },
    }
    suffix = _reproductive_metrics_suffix(metrics)

    assert suffix == " / 生殖4/31(妊娠側2・相手側2)・出産経験2・産後待機0"
    assert "agent-" not in suffix

    empty = dict(metrics)
    empty["lineage"] = {key: 0 for key in metrics["lineage"]}
    assert _reproductive_metrics_suffix(empty) == ""

    invalid = dict(metrics)
    invalid["lineage"] = dict(metrics["lineage"], gestationalAgents="2")
    assert _reproductive_metrics_suffix(invalid) == ""


def test_agent_activity_suffix_renders_fixed_gather_target_labels():
    from docich.adapters.ai_civ_observer_program import _agent_activity_suffix

    metrics = {
        "populationLiving": 6,
        "agentActivity": {
            "activityPresent": True,
            "observedAgents": 6,
            "autonomyEnabled": 5,
            "autonomyDisabled": 1,
            "counts": {"gathering_food": 4, "gathering_wood": 2},
        },
    }

    assert _agent_activity_suffix(metrics) == " / 行動 食採4・木採2 / 自律5・外部1"


def test_agent_task_assignment_suffix_renders_only_fixed_type_source_totals():
    from docich.adapters.ai_civ_observer_program import _agent_task_assignment_suffix

    metrics = {
        "populationLiving": 3,
        "agentTaskAssignments": {
            "observedAgents": 3,
            "counts": {"move_autonomy": 1, "gather_external": 1, "unassigned": 1},
        },
    }

    assert _agent_task_assignment_suffix(metrics) == " / 任務 未1・移動1・採取1・外部1"


def test_agent_task_assignment_trend_renders_changed_fixed_totals():
    from docich.adapters.ai_civ_observer_program import _agent_task_assignment_trend_text
    from docich.ai_civilization_observer_runtime import (
        OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORY_HISTORY_KEYS,
        OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS,
    )

    def row(move, gather_external, unassigned):
        values = {
            "populationLiving": 3,
            "agentTaskAssignmentObservedAgents": 3,
            **{key: 0 for key in OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORY_HISTORY_KEYS},
        }
        values["agentTaskAssignmentMoveAutonomyAgents"] = move
        values["agentTaskAssignmentGatherExternalAgents"] = gather_external
        values["agentTaskAssignmentUnassignedAgents"] = unassigned
        assert set(OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS) <= set(values)
        return values

    base = row(1, 1, 1)
    changed = row(0, 0, 3)

    assert _agent_task_assignment_trend_text([base, changed]) == "任務推移(最大3) 移動▃▁(1→0) 採取▃▁(1→0) 未▃█(1→3)"


def test_agent_task_age_suffix_renders_only_stale_count():
    from docich.adapters.ai_civ_observer_program import _agent_task_age_suffix

    metrics = {
        "populationLiving": 3,
        "agentTaskAge": {"observedAgents": 2, "counts": {"fresh": 1, "stale": 1}},
    }
    assert _agent_task_age_suffix(metrics) == " / 停滞任務1"

    fresh_only = {
        "populationLiving": 3,
        "agentTaskAge": {"observedAgents": 2, "counts": {"fresh": 2}},
    }
    assert _agent_task_age_suffix(fresh_only) == ""

    no_tasks = {"populationLiving": 3, "agentTaskAge": {"observedAgents": 0, "counts": {}}}
    assert _agent_task_age_suffix(no_tasks) == ""

    broken = {
        "populationLiving": 3,
        "agentTaskAge": {"observedAgents": 3, "counts": {"fresh": 1, "stale": 1}},
    }
    assert _agent_task_age_suffix(broken) == ""


def test_agent_task_age_trend_renders_only_changed_stale_series():
    from docich.adapters.ai_civ_observer_program import _agent_task_age_trend_text

    def row(fresh, ongoing, stale):
        return {
            "populationLiving": 3,
            "agentTaskAgeObservedAgents": fresh + ongoing + stale,
            "agentTaskAgeFreshTasks": fresh,
            "agentTaskAgeOngoingTasks": ongoing,
            "agentTaskAgeStaleTasks": stale,
        }

    base = row(2, 0, 0)
    changed = row(1, 0, 1)
    assert _agent_task_age_trend_text([base, changed]) == "停滞任務推移(最大1) ▁█(0→1)"

    flat = row(1, 1, 1)
    assert _agent_task_age_trend_text([flat, flat]) is None

    zero_stale = row(1, 1, 0)
    assert _agent_task_age_trend_text([zero_stale, row(2, 0, 0)]) is None

    broken = dict(changed)
    del broken["agentTaskAgeStaleTasks"]
    assert _agent_task_age_trend_text([base, broken]) is None


def test_agent_activity_trend_renders_only_changed_bounded_categories():
    from docich.adapters.ai_civ_observer_program import _agent_activity_trend_text

    base = {
        "agentActivityObservedAgents": 3,
        "agentActivityAutonomyEnabledAgents": 2,
        "agentActivityAutonomyDisabledAgents": 1,
        "agentActivityGatheringAgents": 0,
        "agentActivityGatheringWoodAgents": 0,
        "agentActivityGatheringStoneAgents": 0,
        "agentActivityGatheringFoodAgents": 1,
        "agentActivityHaulingAgents": 1,
        "agentActivityConstructionAgents": 0,
        "agentActivityTradingAgents": 0,
        "agentActivityMovingAgents": 0,
        "agentActivityRecoveryAgents": 0,
        "agentActivityWaitingAgents": 1,
        "agentActivityResourceShortageAgents": 0,
        "agentActivityOtherAgents": 0,
    }
    changed = dict(base, agentActivityGatheringFoodAgents=0, agentActivityHaulingAgents=2)

    assert _agent_activity_trend_text([base, changed]) == "行動推移(最大2) 食採▅▁(1→0) 搬送▅█(1→2)"
    assert _agent_activity_trend_text([base, base]) is None

    incomplete = [dict(base), dict(changed)]
    del incomplete[-1]["agentActivityMovingAgents"]
    assert _agent_activity_trend_text(incomplete) is None

    inconsistent = [dict(base), dict(changed, agentActivityAutonomyEnabledAgents=1)]
    assert _agent_activity_trend_text(inconsistent) is None


def test_migration_marker_trend_renders_only_changed_bounded_counts():
    from docich.adapters.ai_civ_observer_program import _migration_marker_trend_text

    base = {
        "migrationPioneerAgents": 1,
        "migrationFamilyFollowerAgents": 2,
        "migrationAgentsInvolved": 3,
    }
    changed = {
        "migrationPioneerAgents": 0,
        "migrationFamilyFollowerAgents": 2,
        "migrationAgentsInvolved": 2,
    }

    assert _migration_marker_trend_text([base, changed]) == "移住標識推移(最大3): 開拓▃▁ 対象█▆"
    assert _migration_marker_trend_text([base, base]) is None

    incomplete = [dict(base), dict(changed)]
    del incomplete[-1]["migrationFamilyFollowerAgents"]
    assert _migration_marker_trend_text(incomplete) is None

    inconsistent = [dict(base), dict(changed, migrationAgentsInvolved=3)]
    assert _migration_marker_trend_text(inconsistent) is None


def test_role_trend_renders_only_changed_bounded_counts():
    from docich.adapters.ai_civ_observer_program import _role_trend_text

    def row(population, builder, forager):
        return {
            "populationLiving": population,
            "roleObservedAgents": builder + forager,
            "roleBuilderAgents": builder,
            "roleWoodcutterAgents": 0,
            "roleMinerAgents": 0,
            "roleForagerAgents": forager,
            "roleScoutAgents": 0,
            "roleTraderAgents": 0,
        }

    base = row(3, 1, 2)
    changed = row(3, 2, 1)

    assert _role_trend_text([base, changed]) == "役割推移(最大2): builder▅█ forager█▅"
    assert _role_trend_text([base, base]) is None

    incomplete = [dict(base), dict(changed)]
    del incomplete[-1]["roleForagerAgents"]
    assert _role_trend_text(incomplete) is None

    inconsistent = [dict(base), dict(changed, roleObservedAgents=4)]
    assert _role_trend_text(inconsistent) is None


def test_intervention_aggregate_and_trend_render_only_bounded_counts():
    from docich.adapters.ai_civ_observer_program import (
        _intervention_current_text,
        _intervention_trend_text,
    )

    activity = {
        "classificationPresent": True,
        "autonomyChangedEvents": 3,
        "autonomyChangedClassifiedEvents": 2,
        "autonomyEnabledEvents": 1,
        "autonomyDisabledEvents": 1,
        "goalChangedEvents": 2,
    }
    assert _intervention_current_text(activity) == "外部指示: 自律変更3（有効1・無効1・不明1） / 目標変更2"
    assert _intervention_current_text(dict(activity, autonomyChangedEvents=0, autonomyChangedClassifiedEvents=0,
                                           autonomyEnabledEvents=0, autonomyDisabledEvents=0,
                                           goalChangedEvents=0)) is None
    assert _intervention_current_text(dict(activity, autonomyDisabledEvents=0)) is None

    history = [
        {"autonomyChangedEvents": 0, "goalChangedEvents": 0},
        {"autonomyChangedEvents": 1, "goalChangedEvents": 2},
    ]
    assert _intervention_trend_text(history) == "外部指示推移(最大2): 自律▁▅ 目標▁█"
    assert _intervention_trend_text([history[0], history[0]]) is None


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
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    entry = evidence["entries"]["ai-civilization-observer-view"]
    assert entry["status"] == "material_unavailable"
    assert entry["stage"] == "material"

    disabled = _global(tmp_path / "disabled", enabled=False)
    disabled_adapter = AiCivObserverProgramViewAdapter(disabled, _spec(tmp_path / "disabled"))
    with pytest.raises(Exception, match="disabled"):
        disabled_adapter.build_session_payload()
    assert not disabled_adapter.payload_path.exists()
    evidence = json.loads(disabled_adapter.prepare_state_path.read_text(encoding="utf-8"))
    entry = evidence["entries"]["ai-civilization-observer-view"]
    assert entry["status"] == "disabled"
    assert entry["stage"] == "config"

def _runtime_identity(*, generation=9, runtime_id="g9-a1b2c3d4", lease_id=None):
    return {
        "game": VIEW_NAME,
        "runtime_id": runtime_id,
        "generation": generation,
        "lease_id": lease_id or str(uuid.uuid4()),
    }


def _corner_adapter_for_pending_test(tmp_path, monkeypatch, state):
    g = _global(tmp_path)
    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    corner = Corner(
        CORNER_ID,
        "ai_civ_observer",
        VIEW_NAME,
        duration_minutes=5,
        audio_enabled=False,
    )
    adapter = AiCivObserverCornerAdapter(g, corner)
    adapter.manager.run_rotation = lambda request_id: "completed"
    adapter.state_path.write_text(json.dumps(state), encoding="utf-8")
    return adapter


def test_interrupted_rotation_completion_does_not_promote_pending_record(tmp_path, monkeypatch):
    request_id = str(uuid.uuid4())
    identity = _runtime_identity()
    adapter = _corner_adapter_for_pending_test(tmp_path, monkeypatch, {
        "schema_version": 1,
        "game": VIEW_NAME,
        "corner": CORNER_ID,
        "status": "interrupted",
        "rotation_request_id": request_id,
        "end_reason": "operator-stopped-before-start",
    })
    write_pending(
        adapter.g.state_dir,
        {"marker": "must-not-promote"},
        persist=True,
        runtime_identity=identity,
    )

    assert adapter.run({"request_id": request_id}) == "completed"
    assert pending_path(adapter.g.state_dir).is_file()
    assert not (Path(adapter.g.state_dir) / "ai_civ_observer_last.json").exists()


def test_completed_rotation_promotes_only_the_matching_pending_identity(tmp_path, monkeypatch):
    request_id = str(uuid.uuid4())
    identity = _runtime_identity()
    adapter = _corner_adapter_for_pending_test(tmp_path, monkeypatch, {
        "schema_version": 1,
        "game": VIEW_NAME,
        "corner": CORNER_ID,
        "status": "completed",
        "rotation_request_id": request_id,
        "end_reason": "manual",
        "new_corner_runtime_identity": identity,
    })
    write_pending(
        adapter.g.state_dir,
        {"marker": "broadcast-completed"},
        persist=True,
        runtime_identity=identity,
    )

    assert adapter.run({"request_id": request_id}) == "completed"
    assert not pending_path(adapter.g.state_dir).exists()
    stored = json.loads((Path(adapter.g.state_dir) / "ai_civ_observer_last.json").read_text(encoding="utf-8"))
    assert stored == {"marker": "broadcast-completed"}


def test_completed_rotation_rejects_a_stale_pending_identity_without_promoting(tmp_path, monkeypatch):
    request_id = str(uuid.uuid4())
    completed_identity = _runtime_identity()
    stale_identity = _runtime_identity(lease_id=str(uuid.uuid4()))
    adapter = _corner_adapter_for_pending_test(tmp_path, monkeypatch, {
        "schema_version": 1,
        "game": VIEW_NAME,
        "corner": CORNER_ID,
        "status": "completed",
        "rotation_request_id": request_id,
        "end_reason": "duration",
        "new_corner_runtime_identity": completed_identity,
    })
    write_pending(
        adapter.g.state_dir,
        {"marker": "stale"},
        persist=True,
        runtime_identity=stale_identity,
    )

    with pytest.raises(CornerExecutionError, match="pending record"):
        adapter.run({"request_id": request_id})
    assert pending_path(adapter.g.state_dir).is_file()
    assert not (Path(adapter.g.state_dir) / "ai_civ_observer_last.json").exists()


def test_discard_pending_for_attempt_requires_the_same_failed_runtime_attempt(tmp_path):
    from docich.adapters.ai_civ_observer_program import discard_pending_for_attempt

    g = _global(tmp_path)
    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    identity = _runtime_identity(generation=11, runtime_id="g11-a1b2c3d4")
    write_pending(g.state_dir, {"marker": "failed"}, persist=True, runtime_identity=identity)

    assert discard_pending_for_attempt(
        g.state_dir,
        game=VIEW_NAME,
        runtime_id=identity["runtime_id"],
        generation=12,
    ) is False
    assert pending_path(g.state_dir).is_file()
    assert discard_pending_for_attempt(
        g.state_dir,
        game=VIEW_NAME,
        runtime_id=identity["runtime_id"],
        generation=11,
    ) is True
    assert not pending_path(g.state_dir).exists()

def test_reconciled_failed_start_discards_only_that_attempts_pending_record(tmp_path, monkeypatch):
    request_id = str(uuid.uuid4())
    identity = _runtime_identity(generation=12, runtime_id="g12-a1b2c3d4")
    adapter = _corner_adapter_for_pending_test(tmp_path, monkeypatch, {
        "schema_version": 1,
        "game": VIEW_NAME,
        "corner": CORNER_ID,
        "status": "interrupted",
        "rotation_request_id": request_id,
        "end_reason": "switch-terminal-before-corner-active",
    })
    write_pending(adapter.g.state_dir, {"marker": "failed-start"}, persist=True, runtime_identity=identity)
    monkeypatch.setattr(adapter.manager, "reconcile_failed_start", lambda value: True)
    monkeypatch.setattr(
        adapter.manager.store.receipts,
        "load",
        lambda value: {
            "target": VIEW_NAME,
            "runtime_id": identity["runtime_id"],
            "generation": identity["generation"],
        },
    )

    assert adapter.reconcile_failed_start(request_id) is True
    assert not pending_path(adapter.g.state_dir).exists()

class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec):
        self.spec = spec
        self.name = "program" if spec.game == VIEW_NAME else "cli"
        self.requires_round_boundary = False
        self.live = False

    def preflight(self, deadline, cancel):
        if self.spec.game == VIEW_NAME:
            from docich.adapters.ai_civ_observer_program import runtime_identity_from_spec

            write_pending(
                Path(self.spec.runtime_dir).parents[1],
                {"marker": "integration-broadcast"},
                persist=True,
                runtime_identity=runtime_identity_from_spec(self.spec),
            )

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


def test_full_shared_lifecycle_promotes_pending_only_after_matching_broadcast(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCICH_NEW_CORNER_ENABLED", "1")
    g = _global(tmp_path, narration=False)
    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    now = [time.time()]
    adapters = {}

    def factory(spec):
        if spec.runtime_id not in adapters:
            adapters[spec.runtime_id] = FakeRuntimeAdapter(spec)
        return adapters[spec.runtime_id]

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

    def sleep(seconds):
        now[0] += seconds

    corner = Corner(
        CORNER_ID,
        "ai_civ_observer",
        VIEW_NAME,
        duration_minutes=1,
        audio_enabled=False,
    )
    adapter = AiCivObserverCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = sleep
    adapter.manager.poll_s = 1.0
    request_id = str(uuid.uuid4())

    assert adapter.run({"request_id": request_id}) == "completed"

    state = json.loads(adapter.state_path.read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert state["rotation_request_id"] == request_id
    assert state["new_corner_runtime_identity"]["game"] == VIEW_NAME
    assert not pending_path(g.state_dir).exists()
    stored = json.loads((Path(g.state_dir) / "ai_civ_observer_last.json").read_text(encoding="utf-8"))
    assert stored == {"marker": "integration-broadcast"}
    canonical, _missing = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"


def _halo_transport(calls):
    center = _snapshot()
    center["structures"][0]["position"] = {"x": 1, "y": 2}
    neighbor = json.loads(json.dumps(center))
    neighbor["regionId"] = "garden-2"
    neighbor["tick"] = center["tick"] + 1
    neighbor["agents"] = [
        {"id": "agent-halo-1", "hp": 10, "factionId": "faction-a", "position": {"x": 1, "y": 1}},
        {"id": "agent-halo-2", "hp": 10, "factionId": "faction-b", "position": {"x": 2, "y": 1}},
    ]
    neighbor["structures"] = [
        {"id": "halo-active", "type": "camp", "status": "active", "factionId": "faction-a", "position": {"x": 1, "y": 1}},
        {"id": "halo-building", "type": "storehouse", "status": "building", "factionId": "faction-a", "position": {"x": 2, "y": 1}},
    ]

    def transport(url, *, timeout_s, headers):
        calls.append({"url": url, "headers": dict(headers or {}), "timeout_s": timeout_s})
        if url.startswith(f"{BASE_URL}/api/meta"):
            body = {
                "service": "moyo-garden",
                "version": "0.2.0",
                "defaultRegion": "garden-1",
                "world": {
                    "regionTopology": {
                        "regions": [
                            {"id": "garden-1", "globalCellOrigin": {"x": 0, "y": 0}, "neighbors": {"east": "garden-2"}},
                            {"id": "garden-2", "globalCellOrigin": {"x": 3, "y": -1}, "neighbors": {"west": "garden-1"}},
                        ],
                    },
                },
            }
        elif url.startswith(f"{BASE_URL}/api/health"):
            body = _health()
        elif url.startswith(f"{BASE_URL}/api/world/snapshot"):
            body = neighbor if "region=garden-2" in url else center
        elif url.startswith(f"{BASE_URL}/api/events"):
            raise AssertionError("/api/events must not be called")
        elif url.startswith(f"{BASE_URL}/api/world/window"):
            raise AssertionError("the activity-marking window endpoint must not be called")
        else:
            raise AssertionError(f"unexpected URL {url}")
        return FetchResponse(url=url, status=200, text=json.dumps(body, ensure_ascii=False))

    return transport


def test_neighbor_halo_census_uses_only_passive_snapshots(tmp_path, monkeypatch):
    import docich.adapters.ai_civ_observer_program as program

    calls = []

    def fake_fetch(base_url, *, region_id, previous):
        return client_fetch_observation(
            base_url,
            region_id=region_id,
            previous=previous,
            transport=_halo_transport(calls),
        )

    monkeypatch.setattr(program, "fetch_observation", fake_fetch)
    g = _global(tmp_path)
    adapter = AiCivObserverProgramViewAdapter(g, _spec(tmp_path, generation=8, runtime_id="g8-h1a2l3o4"))
    payload = adapter.write_session_payload()

    assert [call["url"].split("?")[0] for call in calls] == [
        f"{BASE_URL}/api/meta",
        f"{BASE_URL}/api/health",
        f"{BASE_URL}/api/world/snapshot",
        f"{BASE_URL}/api/world/snapshot",
    ]
    assert "region=garden-1" in calls[2]["url"]
    assert "region=garden-2" in calls[3]["url"]
    assert calls[2]["headers"] == {"X-Moyo-Prefetch": "1"}
    assert calls[3]["headers"] == {"X-Moyo-Prefetch": "1"}
    assert not any("/api/events" in call["url"] or "/api/world/window" in call["url"] for call in calls)

    metrics = payload["record"]["observation"]["currentMetrics"]
    assert "周辺リージョン1地域: 人口2体（東2）/構造物1・建設1" in metrics
    halo_map = payload["record"]["observation"]["haloWorldMap"]
    assert halo_map.startswith("周辺合成地図(概略):")
    assert "公開座標がない" not in halo_map
    assert "A" in halo_map
    halo_visual = payload["record"]["observation"]["haloWorldMapVisual"]
    assert halo_visual is not None and halo_visual["schemaVersion"] == 1
    assert halo_visual["width"] >= 1 and halo_visual["height"] >= 1
    assert any(agent[2] == "A" for agent in halo_visual["agents"])
    assert any(agent[2] == "a" for agent in halo_visual["agents"])
    assert payload["record"]["observation"]["haloWorldMapNarration"].startswith(
        "周辺地域を含む合成地図です。"
    )
    loaded = load_payload(adapter.payload_path)
    assert loaded["observerMaps"]["halo"] == halo_visual
    assert any("region=garden-2" in url for url in payload["record"]["observation"]["primarySources"])
    assert "完全な集合一致がそろった場合だけ移住示唆" in payload["record"]["observation"]["limitations"]


def test_malformed_halo_topology_fails_closed(tmp_path):
    center = _snapshot()

    def transport(url, *, timeout_s, headers):
        if url.startswith(f"{BASE_URL}/api/meta"):
            body = {
                "service": "moyo-garden",
                "version": "0.2.0",
                "defaultRegion": "garden-1",
                "world": {"regionTopology": {"regions": [{"id": "garden-1", "neighbors": {"east": "garden-1"}}]}},
            }
        elif url.startswith(f"{BASE_URL}/api/world/snapshot"):
            body = center
        elif url.startswith(f"{BASE_URL}/api/health"):
            body = _health()
        else:
            raise AssertionError(f"unexpected URL {url}")
        return FetchResponse(url=url, status=200, text=json.dumps(body))

    with pytest.raises(AiCivObserverFetchError, match="halo regions"):
        client_fetch_observation(BASE_URL, region_id="garden-1", transport=transport)


def test_malformed_halo_layout_origin_fails_closed():
    center = _snapshot()
    neighbor = json.loads(json.dumps(center))
    neighbor["regionId"] = "garden-2"

    def transport(url, *, timeout_s, headers):
        if url.startswith(f"{BASE_URL}/api/meta"):
            body = {
                "service": "moyo-garden",
                "version": "0.2.0",
                "defaultRegion": "garden-1",
                "world": {"regionTopology": {"regions": [
                    {"id": "garden-1", "globalCellOrigin": {"x": 0, "y": 0}, "neighbors": {"east": "garden-2"}},
                    {"id": "garden-2", "globalCellOrigin": {"x": "3", "y": -1}, "neighbors": {"west": "garden-1"}},
                ]}},
            }
        elif url.startswith(f"{BASE_URL}/api/world/snapshot"):
            body = neighbor if "region=garden-2" in url else center
        elif url.startswith(f"{BASE_URL}/api/health"):
            body = _health()
        else:
            raise AssertionError(f"unexpected URL {url}")
        return FetchResponse(url=url, status=200, text=json.dumps(body))

    with pytest.raises(AiCivObserverFetchError, match="global cell origin"):
        client_fetch_observation(BASE_URL, region_id="garden-1", transport=transport)


def test_cross_region_movement_evidence_reaches_second_observation_topics(tmp_path, monkeypatch):
    import docich.adapters.ai_civ_observer_program as program
    from docich.adapters.ai_civ_observer_program import runtime_identity_from_spec

    center = _snapshot()
    neighbor = json.loads(json.dumps(center))
    neighbor["regionId"] = "garden-2"
    neighbor["tick"] = center["tick"] + 1
    neighbor["agents"] = [
        {"id": "agent-halo-1", "hp": 10, "factionId": "faction-a", "position": {"x": 1, "y": 1}},
        {"id": "agent-halo-2", "hp": 10, "factionId": "faction-b", "position": {"x": 2, "y": 1}},
    ]
    state = {"center": center, "neighbor": neighbor}

    def transport(url, *, timeout_s, headers):
        if url.startswith(f"{BASE_URL}/api/meta"):
            body = {
                "service": "moyo-garden",
                "version": "0.2.0",
                "defaultRegion": "garden-1",
                "world": {
                    "regionTopology": {
                        "regions": [
                            {"id": "garden-1", "neighbors": {"east": "garden-2"}},
                            {"id": "garden-2", "neighbors": {"west": "garden-1"}},
                        ],
                    },
                },
            }
        elif url.startswith(f"{BASE_URL}/api/health"):
            body = _health()
        elif url.startswith(f"{BASE_URL}/api/world/snapshot"):
            body = state["neighbor"] if "region=garden-2" in url else state["center"]
        else:
            raise AssertionError(f"unexpected URL {url}")
        return FetchResponse(url=url, status=200, text=json.dumps(body, ensure_ascii=False))

    monkeypatch.setattr(
        program,
        "fetch_observation",
        lambda base_url, *, region_id, previous: client_fetch_observation(
            base_url,
            region_id=region_id,
            previous=previous,
            transport=transport,
        ),
    )
    g = _global(tmp_path)
    spec = _spec(tmp_path, generation=9, runtime_id="g9-x1r2e3g4")
    first = AiCivObserverProgramViewAdapter(g, spec)
    first.write_session_payload()
    assert finalize_pending(g.state_dir, runtime_identity=runtime_identity_from_spec(spec)) is True

    center = state["center"]
    neighbor = state["neighbor"]
    center["tick"] += 1
    neighbor["tick"] += 1
    halo_agent = next(agent for agent in neighbor["agents"] if agent["id"] == "agent-halo-1")
    neighbor["agents"] = [agent for agent in neighbor["agents"] if agent["id"] != "agent-halo-1"]
    center["agents"].append(dict(halo_agent, position={"x": 1, "y": 1}))
    departed = next(agent for agent in center["agents"] if agent["id"] == "agent-1")
    center["agents"] = [agent for agent in center["agents"] if agent["id"] != "agent-1"]
    neighbor["agents"].append(dict(departed, position={"x": 1, "y": 1}))

    second = AiCivObserverProgramViewAdapter(g, spec)
    payload = second.write_session_payload()

    assert "◆移住 隣接地域との個体集合一致から、流入1・流出1の移住が示唆される" in payload["record"]["observation"]["topics"]
    stored_pending = json.loads(pending_path(g.state_dir).read_text(encoding="utf-8"))
    history = stored_pending["record"]["haloPopulationHistory"][0]["points"]
    assert [(point["tick"], point["populationLiving"]) for point in history] == [
        (center["tick"], 2),
        (center["tick"] + 1, 2),
    ]
    assert "周辺人口推移: 東▁▁（2→2）" in payload["record"]["observation"]["currentMetrics"]
    latest_metrics = stored_pending["record"]["metricsHistory"][-1]
    assert latest_metrics["crossRegionArrivals"] == 1
    assert latest_metrics["crossRegionDepartures"] == 1
    ids = stored_pending["record"]["haloAgentIds"][0]["agentIds"]
    assert "agent-halo-1" not in ids
    assert "agent-1" in ids
    assert all("agent-1" not in topic and "agent-halo-1" not in topic for topic in payload["record"]["observation"]["topics"])


def test_vitals_census_lines_render_current_and_bounded_trend_without_agent_values():
    from docich.adapters.ai_civ_observer_program import _resource_census_lines

    resources = {
        "agentFieldsPresent": True,
        "carried": {"wood": 0, "stone": 0, "food": 2},
        "noCarriedFoodAgents": 1,
        "energyZeroAgents": 0,
        "factionResourcesPresent": True,
        "stored": {"wood": 0, "stone": 0, "food": 3},
        "tile": {"wood": 0, "stone": 0, "food": 4},
        "tileCapacity": {"wood": 0, "stone": 0, "food": 9},
    }
    vitals = {
        "hpObservedAgents": 3,
        "hpTotal": 22,
        "hpMin": 5,
        "hpMax": 10,
        "hpUnder20Agents": 3,
        "hp20To69Agents": 0,
        "hp70To99Agents": 0,
        "hp100Agents": 0,
    }
    history = [
        {
            "hpTotal": 25,
            "hpUnder20Agents": 2,
            "noCarriedFoodAgents": 1,
            "energyZeroAgents": 0,
            "energyTotal": 100,
            "energyExhaustedAgents": 0,
        },
        {
            "hpTotal": 22,
            "hpUnder20Agents": 3,
            "noCarriedFoodAgents": 1,
            "energyZeroAgents": 1,
            "energyTotal": 110,
            "energyExhaustedAgents": 1,
        },
    ]

    energy_vitals = {
        "energyVitalsPresent": True,
        "observedAgents": 3,
        "energyTotal": 110,
        "energyMin": 0,
        "energyMax": 80,
        "energyExhaustedAgents": 1,
        "energyLowAgents": 0,
        "energyMidAgents": 1,
        "energyHighAgents": 1,
    }
    inventory_capacity = {
        "inventoryCapacityPresent": True,
        "observedAgents": 3,
        "totalCapacity": 30,
        "totalLoad": 28,
        "fullAgents": 2,
        "minCapacity": 8,
        "maxCapacity": 12,
    }
    inventory_composition = {
        "inventoryCompositionPresent": True,
        "observedAgents": 3,
        "emptyAgents": 0,
        "foodOnlyAgents": 1,
        "materialOnlyAgents": 0,
        "mixedAgents": 2,
    }
    lines = _resource_census_lines(resources, history, vitals, None, inventory_capacity, energy_vitals, inventory_composition)

    assert "健康: HP平均7.3・範囲5〜10・20未満3体・70以上0体" in lines
    assert any(
        line.startswith("個体状態: 携帯食0が")
        and "エネルギー: 平均36.7・範囲0〜80・0が1体・1〜24が0体・75以上が1体" in line
        for line in lines
    )
    assert any(line.startswith("個体状態推移") and "エネ総量" in line and "100→110" in line for line in lines)
    assert "携行容量: 28/30・満載2/3体（8〜12）" in lines
    assert "携行構成: 空0・食のみ1・資材のみ0・混在2" in lines
    assert any(line.startswith("HP推移: 総量") and "25→22" in line for line in lines)
    assert not any("agent-1" in line or "agent-3" in line for line in lines)


def test_resource_flow_lines_render_window_totals_and_bounded_trend_without_positions():
    from docich.adapters.ai_civ_observer_program import _resource_census_lines

    resources = {
        "agentFieldsPresent": False,
        "factionResourcesPresent": False,
        "tile": {"wood": 4, "stone": 2, "food": 3},
        "tileCapacity": {"wood": 8, "stone": 6, "food": 9},
    }
    activity = {
        "classificationPresent": True,
        "resourceGatheredEvents": 2,
        "resourceGatheredClassifiedEvents": 1,
        "resourceGatheredWood": 3,
        "resourceGatheredStone": 0,
        "resourceGatheredFood": 1,
        "resourceDepletedEvents": 1,
        "resourceDepletedClassifiedEvents": 1,
        "resourceDepletedWood": 0,
        "resourceDepletedStone": 1,
        "resourceDepletedFood": 0,
        "resourcesDepositedEvents": 1,
        "resourcesDepositedClassifiedEvents": 1,
        "resourcesDepositedWood": 2,
        "resourcesDepositedStone": 0,
        "resourcesDepositedFood": 0,
    }
    first = dict.fromkeys([
        "resourceGatheredWood", "resourceGatheredStone", "resourceGatheredFood",
        "resourceDepletedWood", "resourceDepletedStone", "resourceDepletedFood",
        "resourcesDepositedWood", "resourcesDepositedStone", "resourcesDepositedFood",
    ], 0)
    first.update({"resourceGatheredWood": 1, "resourcesDepositedWood": 2})
    second = dict(first)
    second.update({
        "resourceGatheredWood": 2,
        "resourceGatheredFood": 1,
        "resourceDepletedStone": 1,
        "resourcesDepositedWood": 4,
    })

    lines = _resource_census_lines(resources, [first, second], activity=activity)
    assert lines[1].endswith("窓内資源: 採取(木3・食1)・採取不明1・保管(木2)・枯渇(石1)")
    trend = next(line for line in lines if line.startswith("食料推移") or line.startswith("資材推移") or "採取量" in line)
    assert "採取量▁█（1→3）" in trend
    assert "保管量▁█（2→4）" in trend
    assert "枯渇発生▁█（0→1）" in trend
    assert not any("agent-" in line or "position" in line for line in lines)

    inconsistent = dict(activity, resourceGatheredWood=0, resourceGatheredFood=0)
    lines = _resource_census_lines(resources, [first, second], activity=inconsistent)
    assert "窓内資源:" not in lines[1]


def test_inventory_capacity_line_hides_invalid_or_unobserved_census():
    from docich.adapters.ai_civ_observer_program import _inventory_capacity_text

    assert _inventory_capacity_text(None) is None
    assert _inventory_capacity_text({"inventoryCapacityPresent": False}) is None
    invalid = {
        "inventoryCapacityPresent": True,
        "observedAgents": 2,
        "totalCapacity": 10,
        "totalLoad": 11,
        "fullAgents": 1,
        "minCapacity": 5,
        "maxCapacity": 5,
    }
    assert _inventory_capacity_text(invalid) is None


def test_inventory_composition_line_hides_invalid_or_unobserved_census():
    from docich.adapters.ai_civ_observer_program import _inventory_composition_text

    assert _inventory_composition_text(None) is None
    assert _inventory_composition_text({"inventoryCompositionPresent": False}) is None
    invalid = {
        "inventoryCompositionPresent": True,
        "observedAgents": 2,
        "emptyAgents": 1,
        "foodOnlyAgents": 1,
        "materialOnlyAgents": 1,
        "mixedAgents": 0,
    }
    assert _inventory_composition_text(invalid) is None


def test_inventory_composition_trend_renders_only_contiguous_valid_rows():
    from docich.adapters.ai_civ_observer_program import _inventory_composition_trend_text

    history = [
        {
            "inventoryCompositionObservedAgents": 3,
            "inventoryEmptyAgents": 1,
            "inventoryFoodOnlyAgents": 1,
            "inventoryMaterialOnlyAgents": 0,
            "inventoryMixedAgents": 1,
        },
        {
            "inventoryCompositionObservedAgents": 3,
            "inventoryEmptyAgents": 0,
            "inventoryFoodOnlyAgents": 1,
            "inventoryMaterialOnlyAgents": 0,
            "inventoryMixedAgents": 2,
        },
    ]
    assert _inventory_composition_trend_text(history) == "携行構成推移: 空█▁（1→0）・混在▅█（1→2）"
    assert _inventory_composition_trend_text(history[:1]) is None
    broken = [dict(history[0]), {"populationLiving": 3}]
    assert _inventory_composition_trend_text(broken) is None


def test_structure_storage_line_hides_invalid_or_unobserved_census():
    from docich.adapters.ai_civ_observer_program import _structure_storage_text

    assert _structure_storage_text(None) is None
    assert _structure_storage_text({"structureStoragePresent": False}) is None
    invalid = {
        "structureStoragePresent": True,
        "observedStructures": 2,
        "capacityTotal": 620,
        "storedWood": 500,
        "storedStone": 100,
        "storedFood": 30,
        "fullStructures": 3,
        "foodPositiveStructures": 2,
    }
    assert _structure_storage_text(invalid) is None


def test_structure_storage_trend_renders_only_contiguous_valid_rows():
    from docich.adapters.ai_civ_observer_program import _structure_storage_trend_text

    history = [
        {
            "structureStorageObservedStructures": 2,
            "structureStorageCapacityTotal": 620,
            "structureStorageStoredWood": 110,
            "structureStorageStoredStone": 50,
            "structureStorageStoredFood": 15,
            "structureStorageFullStructures": 0,
            "structureStorageFoodPositiveStructures": 1,
        },
        {
            "structureStorageObservedStructures": 3,
            "structureStorageCapacityTotal": 740,
            "structureStorageStoredWood": 180,
            "structureStorageStoredStone": 80,
            "structureStorageStoredFood": 30,
            "structureStorageFullStructures": 1,
            "structureStorageFoodPositiveStructures": 2,
        },
    ]
    assert _structure_storage_trend_text(history) == "構造物保管推移: 利用率28%→39%・食▅█（15→30）"
    assert _structure_storage_trend_text(history[:1]) is None
    broken = [dict(history[0]), {"populationLiving": 3}]
    assert _structure_storage_trend_text(broken) is None


def test_inventory_capacity_trend_renders_only_contiguous_valid_rows():
    from docich.adapters.ai_civ_observer_program import _inventory_capacity_trend_text

    history = [
        {
            "inventoryCapacityObservedAgents": 3,
            "inventoryCapacityTotal": 30,
            "inventoryLoadTotal": 24,
            "inventoryFullAgents": 1,
        },
        {
            "inventoryCapacityObservedAgents": 3,
            "inventoryCapacityTotal": 30,
            "inventoryLoadTotal": 28,
            "inventoryFullAgents": 2,
        },
    ]
    assert _inventory_capacity_trend_text(history) == "携行容量推移: 満載▅█（1→2）・利用率80%→93%"
    assert _inventory_capacity_trend_text(history[:1]) is None
    broken = [dict(history[0]), {"populationLiving": 3}]
    assert _inventory_capacity_trend_text(broken) is None


def test_activity_current_text_marks_unclassified_conversations_without_data():
    from docich.adapters.ai_civ_observer_program import _activity_current_text

    activity = {
        "classificationPresent": True,
        "agentConversationEvents": 2,
        "tradeCompletedEvents": 0,
        "tradeFailedEvents": 0,
        "conversationTopicClassifiedEvents": 1,
        "conversationWarningEvents": 0,
        "conversationResourceReportEvents": 0,
        "conversationConstructionEvents": 0,
        "conversationLogisticsEvents": 0,
        "conversationTradeEvents": 0,
        "conversationSupplyShortageEvents": 1,
        "conversationGoalEvents": 0,
        "tradeResourceClassifiedEvents": 0,
        "tradeOfferWood": 0,
        "tradeOfferStone": 0,
        "tradeOfferFood": 0,
        "tradeRequestWood": 0,
        "tradeRequestStone": 0,
        "tradeRequestFood": 0,
    }
    assert _activity_current_text(activity) == (
        "交流・交易: 会話2・交易成立0・失敗0（公開イベント窓） / 話題: 不足1・未分類1"
    )
    broken = dict(activity, conversationGoalEvents=1)
    assert _activity_current_text(broken) is None

    activity.update({
        "tradeCompletedEvents": 2,
        "tradeResourceClassifiedEvents": 1,
        "tradeOfferFood": 2,
        "tradeRequestStone": 1,
    })
    assert _activity_current_text(activity) == (
        "交流・交易: 会話2・交易成立2・失敗0（公開イベント窓） / 話題: 不足1・未分類1 / "
        "交易資源: 供(食2)・求(石1)・量不明1"
    )
    broken_trade = dict(activity, tradeResourceClassifiedEvents=3)
    assert _activity_current_text(broken_trade) is None


def test_pregnancy_loss_current_and_trend_render_fixed_aggregates_only():
    from docich.adapters.ai_civ_observer_program import _pregnancy_loss_current_text, _pregnancy_loss_trend_text

    activity = {
        "classificationPresent": True,
        "pregnancyLostEvents": 3,
        "pregnancyLostOutcomeClassifiedEvents": 2,
        "pregnancyLostGestationalParentDiedEvents": 2,
        "pregnancyLostDeathCauseClassifiedEvents": 1,
        "pregnancyLostNaturalLifespanEvents": 0,
        "pregnancyLostBasalFoodDeficitEvents": 0,
        "pregnancyLostStarvationEvents": 1,
    }
    assert _pregnancy_loss_current_text(activity) == "妊娠喪失3（母体死2・結果不明1）"
    assert "parent-secret" not in _pregnancy_loss_current_text(activity)
    assert "partner-secret" not in _pregnancy_loss_current_text(activity)

    broken = dict(activity, pregnancyLostGestationalParentDiedEvents=1)
    assert _pregnancy_loss_current_text(broken) is None

    history = [
        {"pregnancyLostEvents": 0},
        {"pregnancyLostEvents": 2},
    ]
    assert _pregnancy_loss_trend_text(history) == "妊娠喪失推移▁█（0→2）"


def test_mortality_current_and_trend_render_fixed_aggregates_only():
    from docich.adapters.ai_civ_observer_program import _mortality_current_text, _mortality_trend_text

    activity = {
        "classificationPresent": True,
        "agentDiedEvents": 3,
        "agentDiedCauseClassifiedEvents": 2,
        "agentDiedNaturalLifespanEvents": 1,
        "agentDiedBasalFoodDeficitEvents": 0,
        "agentDiedStarvationEvents": 1,
        "agentDiedLifeStageClassifiedEvents": 2,
        "agentDiedInfantEvents": 0,
        "agentDiedJuvenileEvents": 0,
        "agentDiedAdultEvents": 1,
        "agentDiedElderEvents": 1,
    }
    assert _mortality_current_text(activity) == "死亡イベント3（寿命1・飢餓1・死因不明1 / 成1・老1・段不明1）"
    assert "agent-secret" not in _mortality_current_text(activity)

    broken = dict(activity, agentDiedNaturalLifespanEvents=0)
    assert _mortality_current_text(broken) is None

    history = [
        {
            "agentDiedEvents": 0,
            "agentDiedNaturalLifespanEvents": 0,
            "agentDiedBasalFoodDeficitEvents": 0,
            "agentDiedStarvationEvents": 0,
        },
        {
            "agentDiedEvents": 2,
            "agentDiedNaturalLifespanEvents": 1,
            "agentDiedBasalFoodDeficitEvents": 1,
            "agentDiedStarvationEvents": 0,
        },
    ]
    assert _mortality_trend_text(history) == "死亡推移(最大2): 計▁█ 寿命▁▅ 食不足▁▅ 飢餓▁▁"


def test_activity_current_text_and_trend_render_fixed_construction_aggregates_only():
    from docich.adapters.ai_civ_observer_program import _activity_current_text, _activity_trend_text

    activity = {
        "classificationPresent": True,
        "agentConversationEvents": 0,
        "tradeCompletedEvents": 0,
        "tradeFailedEvents": 0,
        "conversationTopicClassifiedEvents": 0,
        "conversationWarningEvents": 0,
        "conversationResourceReportEvents": 0,
        "conversationConstructionEvents": 0,
        "conversationLogisticsEvents": 0,
        "conversationTradeEvents": 0,
        "conversationSupplyShortageEvents": 0,
        "conversationGoalEvents": 0,
        "tradeResourceClassifiedEvents": 0,
        "tradeOfferWood": 0,
        "tradeOfferStone": 0,
        "tradeOfferFood": 0,
        "tradeRequestWood": 0,
        "tradeRequestStone": 0,
        "tradeRequestFood": 0,
        "constructionStartedEvents": 2,
        "constructionStartedClassifiedEvents": 1,
        "constructionStartedCampEvents": 1,
        "constructionStartedStorehouseEvents": 0,
        "constructionStartedMarketEvents": 0,
        "constructionStartedWorkshopEvents": 0,
        "constructionProgressEvents": 3,
        "constructionCompletedEvents": 1,
        "constructionCompletedClassifiedEvents": 1,
        "constructionCompletedCampEvents": 0,
        "constructionCompletedStorehouseEvents": 0,
        "constructionCompletedMarketEvents": 1,
        "constructionCompletedWorkshopEvents": 0,
    }
    assert _activity_current_text(activity) == (
        "交流・交易: 会話0・交易成立0・失敗0（公開イベント窓） / "
        "建設: 開始2(camp1・種不明1)・進行3・完成1(market1)"
    )
    assert "structure-secret" not in _activity_current_text(activity)

    broken = dict(activity, constructionStartedCampEvents=0)
    assert _activity_current_text(broken) is None

    history = [
        {
            "agentConversationEvents": 0,
            "tradeCompletedEvents": 0,
            "tradeFailedEvents": 0,
            "constructionStartedEvents": 0,
            "constructionProgressEvents": 0,
            "constructionCompletedEvents": 0,
        },
        {
            "agentConversationEvents": 0,
            "tradeCompletedEvents": 0,
            "tradeFailedEvents": 0,
            "constructionStartedEvents": 2,
            "constructionProgressEvents": 3,
            "constructionCompletedEvents": 1,
        },
    ]
    assert _activity_trend_text(history) is not None

    from docich.adapters.ai_civ_observer_program import _structure_metrics_text
    structures = {
        "observedStructures": 1,
        "active": 1,
        "building": 0,
        "counts": {"camp": {"active": 1, "building": 0}},
    }
    structure_text = _structure_metrics_text(structures, history)
    assert "建設イベント(最大3): 開始▁▆ 進行▁█ 完成▁▃" in structure_text


def _observer_config_file(tmp_path, narration_agents, extra=""):
    path = tmp_path / "docich.toml"
    path.write_text(extra + "[ai_civ_observer_corner]\nenabled = true\n"
                    'base_url = "https://moyo.bluemoon.works"\nregion_id = "garden-1"\n'
                    f'narration_agents = "{narration_agents}"\n', encoding="utf-8")
    return SimpleNamespace(config_path=path)


def test_observer_config_resolves_chain_presets(tmp_path):
    from docich.ai_civ_observer_config import load_ai_civ_observer_config

    preset = '[llm.chains]\ndirect_default = "amd-api:DeepSeek-V4.1-Flash"\n'
    g = _observer_config_file(tmp_path, "@direct_default", preset)
    assert load_ai_civ_observer_config(g)["narration_agents"] == "amd-api:DeepSeek-V4.1-Flash"
    g = _observer_config_file(tmp_path, " opencode-go-api:deepseek-v4.1-flash ")
    assert load_ai_civ_observer_config(g)["narration_agents"] == "opencode-go-api:deepseek-v4.1-flash"


def test_observer_config_with_an_unknown_preset_fails_closed(tmp_path):
    from docich.ai_civ_observer_config import (AiCivObserverConfigError, ai_civ_observer_enabled,
                                               load_ai_civ_observer_config)

    g = _observer_config_file(tmp_path, "@missing")
    with pytest.raises(AiCivObserverConfigError):
        load_ai_civ_observer_config(g)
    assert ai_civ_observer_enabled(g) is False


def _speech_draft():
    return {
        "regionId": "garden-1",
        "tick": 42,
        "previousTick": 40,
        "episodeNumber": 30,
        "previousEpisode": [
            "前回の観測（tick 40）: 人口 10 体",
            "◆完成 新しい住居の建設が完了した",
        ],
        "populationDelta": 2,
        "births": 2,
        "deaths": 0,
        "metrics": {
            "populationLiving": 12,
            "resources": {
                "agentFieldsPresent": True,
                "factionResourcesPresent": True,
                "tile": {"food": 4, "wood": 8, "stone": 6},
                "stored": {"food": 5, "wood": 10, "stone": 20},
                "carried": {"food": 7, "wood": 3, "stone": 4},
                "energyZeroAgents": 1,
            },
            "structures": {"observedStructures": 4, "building": 1},
        },
        "topics": [
            {
                "kind": "resource_depleted",
                "title": "北側の採集地点で資源が枯渇した",
                "tick": 42,
                "eventId": "evt-1",
            },
            {
                "kind": "construction_completed",
                "title": "新しい住居の建設が完了した",
                "tick": 41,
                "eventId": "evt-2",
            },
        ],
        "focusAgentTracks": [
            {"id": "agent-1", "status": "living", "observations": 2, "displayName": "Azure 35"},
        ],
        "focusFamilyTracks": [
            {"key": "a" * 16, "status": "active", "observations": 2, "childCount": 3, "label": "Azure 35"},
        ],
        "viewerFocus": {"kind": "agent", "status": "matched", "line": "視聴者注目個体: Azure 35"},
        "predictionReviews": [
            {"kind": "population", "text": "人口は前回注目時の10体から12体（+2）。"},
        ],
        "weeklySummary": [
            "直近7日の観測2件（tick 40→42）。人口は10体から12体（+2）。",
            "主な出来事: 新しい住居の建設が完了した。",
        ],
        "chronicle": [
            {
                "week": "2026-W51",
                "observations": 2,
                "populationStart": 10,
                "populationEnd": 12,
                "topics": [{"kind": "construction_completed", "title": "新しい住居の建設が完了した", "count": 1}],
            },
        ],
        "worldMap": "地図: ~=水\n~~~~\n~AA~",
        "worldMapNarration": "中心地域の簡易地図です。生存個体は12体、構造物は4件です。",
        "haloWorldMapNarration": "周辺地域を含む合成地図は、隣接地域の公開座標がないため表示できません。",
        "lines": ["tick 40 から 42 までの観測窓。人口は 12 体（前回比 +2）。"],
        "nextFocus": ["garden-1 の人口推移", "resource_depleted の続報"],
        "health": {"tickMode": "active", "paused": False},
    }


def test_observer_frame_narrations_are_speakable_japanese(tmp_path):
    class Response:
        url = f"{BASE_URL}/api/world/snapshot?region=garden-1"
        text = "{}"

    record = observer_record_payload(_speech_draft(), [Response()])
    observation = record["observation"]
    for key in OBSERVER_NARRATION_KEYS:
        assert isinstance(observation.get(key), str) and observation[key].strip(), key
        assert len(observation[key]) <= 500

    frames = progress_frames(record, CORNER_ID)
    assert len(frames) == 17
    for frame in frames:
        speech = frame_narration_text(frame)
        assert speech, frame["key"]
        assert len(speech) <= 180
        assert "◆" not in speech and "★" not in speech, frame["key"]
        for raw in ("▁", "▂", "▃", "→", "tick ", "census", "positive", "depleted",
                    "resource_depleted", "construction_completed",
                    "garden-1", "agent id", "simulation:"):
            assert raw not in speech, (frame["key"], raw, speech)

    speech_by_key = {frame["key"]: frame_narration_text(frame) for frame in frames}
    assert "人口は12体" in speech_by_key["start"]
    assert "前回から2体増えました" in speech_by_key["start"]
    assert "地表には食料4、木材8、石材6があります" in speech_by_key["resourceCensus"]
    assert "北側の採集地点で資源が枯渇した" in speech_by_key["topics"]
    assert "resource_depleted" not in speech_by_key["topics"]
    assert "観測条件の答え合わせ" in speech_by_key["predictionReview"]
    assert "プラス2" in speech_by_key["weeklySummary"]
    assert "この地域の人口推移" in speech_by_key["nextFocus"]
    assert "完成、新しい住居の建設が完了した" in speech_by_key["previousEpisode"]
    assert record["observation"]["title"] == "AI文明観察日記 第30回『資源の試練』"
    assert speech_by_key["end"] == "AI文明観察日記を終わります。次回もこの世界の変化を定点観測します"

    payload_path = tmp_path / "new-corner.json"
    payload_path.write_text(
        json.dumps({"corner": CORNER_ID, "record": record}, ensure_ascii=False),
        encoding="utf-8",
    )
    loaded = load_payload(payload_path)
    assert all(frame.get("narration") for frame in loaded["frames"])


def test_previous_episode_lines_rejects_malformed_legacy_shapes():
    import docich.adapters.ai_civ_observer_program as program

    assert program._previous_episode_lines(None) == [
        "初回の観測 — これが第一回です。今回の記録が次回のあらすじになります。"
    ]
    assert program._previous_episode_lines({"journal": []}) == [
        "前回の観測記録にあらすじ用のジャーナルがありません。"
    ]
    malformed = {
        "journal": [
            {"tick": "bad", "populationLiving": None, "topics": {"not": "a list"}}
        ]
    }
    assert program._previous_episode_lines(malformed) == [
        "前回の観測",
        "前回は紹介すべき変化なし。",
    ]
    weird_topics = {
        "journal": [
            {
                "tick": 40,
                "populationLiving": 10,
                "topics": [
                    {"kind": ["unhashable"], "title": "   "},
                    {"kind": {"also": "unhashable"}, "title": " 見出し  "},
                ],
            }
        ]
    }
    assert program._previous_episode_lines(weird_topics) == [
        "前回の観測（tick 40）: 人口 10 体",
        "◆出来事 見出し",
    ]
    negative_counts = {
        "journal": [
            {
                "tick": 40,
                "populationLiving": 10,
                "births": -1,
                "deaths": 2,
                "topics": [],
            }
        ]
    }
    assert program._previous_episode_lines(negative_counts) == [
        "前回の観測（tick 40）: 人口 10 体",
        "前回は紹介すべき変化なし。",
    ]
    assert program._speech_clean("◆完成 新しい住居の建設が完了した") == "完成、新しい住居の建設が完了した"


def test_episode_number_advances_monotonically_past_history_cap():
    import docich.adapters.ai_civ_observer_program as program

    assert program._next_episode_number(None, {"tick": 1}) == 1
    legacy = {
        "tick": 50,
        "metricsHistory": [{"tick": index} for index in range(24)],
        "journal": [{"tick": index} for index in range(24)],
    }
    assert program._next_episode_number(legacy, {"tick": 51}) == 25
    saved = {"tick": 51, "episodeNumber": 25}
    assert program._next_episode_number(saved, {"tick": 51}) == 25
    assert program._next_episode_number(saved, {"tick": 52}) == 26


def test_observer_frame_narrations_prefer_llm_text_for_narrative_sections():
    class Response:
        url = f"{BASE_URL}/api/world/snapshot?region=garden-1"
        text = "{}"

    draft = _speech_draft()
    draft["narration"] = {
        "summary": "LLMが書いた概要です。",
        "whatChanged": ["LLMが書いた変化です。"],
        "whyItMatters": "LLMが書いた重要性です。",
        "nextFocus": ["LLMが書いた注目点です。"],
    }
    observation = observer_record_payload(draft, [Response()])["observation"]
    assert observation["summaryNarration"] == "LLMが書いた概要です。"
    assert observation["whatChangedNarration"] == "前回からの変化です。LLMが書いた変化です。"
    assert observation["whyItMattersNarration"] == "なぜ重要なのか。LLMが書いた重要性です。"
    assert observation["nextFocusNarration"] == "次回の注目点です。LLMが書いた注目点です。"
