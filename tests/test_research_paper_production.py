"""Production wiring contracts for the research-paper corner (#1706).

The pipeline is fully injected here: no Web search, no primary-source fetch and
no paid model call. These tests pin the integration boundary — catalog
admission, the manual-only safety gate, the shared GameSwitch lifecycle, the
custom preflight ordering and the loopback view identity.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import sys
import time
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.adapters import make_coordinator_adapter  # noqa: E402
from docich.adapters.research_paper_program import (  # noqa: E402
    ResearchPaperProgramViewAdapter,
    VIEW_NAME,
)
from docich.adapters.base import AdapterError  # noqa: E402
from docich.config import load_global  # noqa: E402
from docich.corner_adapters import ResearchPaperCornerAdapter  # noqa: E402
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog  # noqa: E402
from docich.game_switch import (  # noqa: E402
    GameSwitchCoordinator,
    GameSwitchStore,
    RuntimeSpec,
    StepTimeouts,
)
from docich.naming import runtime_names  # noqa: E402
from docich.new_corner_manager import NewCornerManager  # noqa: E402
from docich.new_corner_view import PORTS, load_payload, port_for  # noqa: E402

CORNER_ID = "research-paper"
AGENTS = "cloudflare-api:cf/zai-org/glm-4.7-flash"


def _config_text(*, enabled=True):
    return (
        "[research_paper_corner]\n"
        f"enabled={'true' if enabled else 'false'}\n"
        f"script_agents=\"{AGENTS}\"\n"
        "discovery_queries=[\"arxiv synthetic systems research\"]\n"
        "[paths]\nstate_dir=\"run\"\n"
    )


def _global(tmp_path, *, enabled=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    config = tmp_path / "docich.toml"
    config.write_text(_config_text(enabled=enabled), encoding="utf-8")
    return load_global(tmp_path, config)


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


def _fixture_record():
    path = ROOT / "tests/fixtures/research_paper_corner/fixed_paper_example.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["isSyntheticFixture"] = False
    return record


def test_production_catalog_registers_research_paper_manual_only():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == CORNER_ID)
    from docich.llm.policy import direct_chain
    from docich.research_paper_config import load_research_paper_config

    paper_config = load_research_paper_config(g)
    assert direct_chain(paper_config["script_agents"], {}, max_agents=8) == AGENTS
    assert (row.adapter, row.game) == ("research_paper", VIEW_NAME)
    assert row.enabled is True and row.manual_only is True
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 6 and row.audio_enabled is False
    assert row.fetch_on_start is False and row.target_matches is None


def test_research_paper_catalog_row_is_fail_closed(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n", encoding="utf-8")
        return load_catalog(load_global(tmp_path, config))

    rows = load('{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,duration_minutes=6,audio_enabled=false}')
    assert len(rows) == 1
    for bad in (
        '{id="research-paper",adapter="research_paper",game="other-view",manual_only=true,duration_minutes=6}',
        '{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,duration_minutes=6,fetch_on_start=true}',
        '{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,duration_minutes=6,audio_enabled="yes"}',
        '{id="research-paper",adapter="research_paper",game="research-paper-view",duration_minutes=6,audio_enabled=false}',
        '{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,audio_enabled=false}',
    ):
        with pytest.raises(CornerCatalogError, match="research_paper"):
            load(bad)
    for duration in ("0", "15", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-14"):
            load('{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,audio_enabled=false,'
                 f"duration_minutes={duration}" + "}")


def test_adapter_uses_shared_newcorner_lifecycle_and_config_gate(tmp_path):
    g = _global(tmp_path)
    corner = Corner(
        CORNER_ID,
        "research_paper",
        VIEW_NAME,
        duration_minutes=6,
        audio_enabled=False,
    )
    adapter = ResearchPaperCornerAdapter(g, corner)
    assert isinstance(adapter.manager, NewCornerManager)
    assert adapter.manager.corner_id == CORNER_ID
    assert adapter.manager.view_name == VIEW_NAME
    assert adapter.manager.duration_minutes == 6
    assert adapter.state_path.name == "new_corner.json"
    assert adapter.eligible() is True

    disabled = _global(tmp_path / "disabled", enabled=False)
    assert ResearchPaperCornerAdapter(disabled, corner).eligible() is False
    missing_duration = Corner(
        CORNER_ID,
        "research_paper",
        VIEW_NAME,
        audio_enabled=False,
    )
    assert ResearchPaperCornerAdapter(g, missing_duration).eligible() is False


class _FakeRuntimeAdapter:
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


class _FakeFactory:
    def __init__(self):
        self.adapters = {}

    def __call__(self, spec):
        if spec.runtime_id not in self.adapters:
            self.adapters[spec.runtime_id] = _FakeRuntimeAdapter(spec)
        return self.adapters[spec.runtime_id]


def _fake_switch(state_dir):
    store = GameSwitchStore(state_dir)
    switch = GameSwitchCoordinator(
        store,
        _FakeFactory(),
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
    return store, switch


def test_research_paper_run_uses_its_config_gate_without_shared_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCICH_NEW_CORNER_ENABLED", raising=False)
    g = _global(tmp_path)
    _store, switch = _fake_switch(g.state_dir)
    corner = Corner(CORNER_ID, "research_paper", VIEW_NAME, duration_minutes=1, audio_enabled=False)
    adapter = ResearchPaperCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    now = [time.time()]
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)

    assert adapter.eligible() is True
    assert adapter.run({"request_id": str(uuid.uuid4())}) == "completed"

    state = json.loads(adapter.state_path.read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert state["end_reason"] == "duration"
    assert state["game"] == VIEW_NAME
    assert state["new_corner_runtime_identity"]["game"] == VIEW_NAME
    canonical, _missing = adapter.manager.store.canonical.load()
    assert canonical["active"]["game"] == "robots"


def test_program_adapter_is_selected_before_generic_newcorner_adapter(tmp_path):
    g = _global(tmp_path)
    adapter = make_coordinator_adapter(g, _spec(tmp_path))
    assert isinstance(adapter, ResearchPaperProgramViewAdapter)
    assert adapter.corner_id == CORNER_ID
    assert adapter.dashboard_port == 8822
    assert port_for(CORNER_ID) == 8822
    assert len(set(PORTS.values())) == len(PORTS)


def test_preflight_pipeline_order_gates_and_payload_contract(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    calls = []
    candidate = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")

    def discovery(queries, *, env, timeout_sec):
        calls.append("discovery")
        assert queries == ["arxiv synthetic systems research"]
        assert env["DOCICH_RESEARCH_PAPER_DISCOVERY_ENABLED"] == "1"
        assert env["DOCICH_REPLY_WEB_SEARCH_ENABLED"] == "1"
        assert "DOCICH_ALLOW_REAL_AI" not in env
        assert 0 < timeout_sec <= 20
        return SimpleNamespace(
            ok=True,
            candidates=(candidate,),
            queries_used=tuple(queries),
        )

    def primary(value, *, queries_used, env, timeout_sec):
        calls.append("primary")
        assert value is candidate
        assert queries_used == ("arxiv synthetic systems research",)
        assert env["DOCICH_RESEARCH_PAPER_PRIMARY_ENABLED"] == "1"
        assert 0 < timeout_sec <= 20
        return SimpleNamespace(ok=True, status="ok", metadata={"trusted": True}, bundle=object())

    def draft(metadata, bundle, *, agents, env, timeout_sec):
        calls.append("draft")
        assert metadata == {"trusted": True}
        assert agents == AGENTS
        assert env["DOCICH_RESEARCH_PAPER_DIRECT_ENABLED"] == "1"
        assert "DOCICH_ALLOW_REAL_AI" not in env
        assert 0 < timeout_sec <= 45
        return SimpleNamespace(ok=True, record=_fixture_record())

    monkeypatch.setattr(program, "discover_candidates", discovery)
    monkeypatch.setattr(program, "fetch_primary_paper", primary)
    monkeypatch.setattr(program, "generate_record", draft)

    g = _global(tmp_path)
    adapter = ResearchPaperProgramViewAdapter(g, _spec(tmp_path, generation=7, runtime_id="g7-b2c3d4e5"))
    payload = adapter.write_session_payload()

    assert calls == ["discovery", "primary", "draft"]
    assert payload["corner"] == CORNER_ID
    record = payload["record"]
    assert record["corner"] == CORNER_ID
    assert record["isSyntheticFixture"] is False
    assert record["production"] == {
        "adapter": "research_paper",
        "discoveryQueries": ["arxiv synthetic systems research"],
        "generation": 7,
        "runtimeId": "g7-b2c3d4e5",
    }
    assert record["paper"]["citationKeepUrl"] is True
    assert record["paper"]["primarySources"]
    loaded = load_payload(adapter.payload_path)
    assert loaded["ok"] is True and loaded["corner"] == CORNER_ID
    assert loaded["view"] == VIEW_NAME
    assert loaded["citationUrls"]
    assert loaded["statusEntry"]["totalFrames"] == len(loaded["frames"])


def test_primary_fallback_uses_the_next_ranked_candidate(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    first = SimpleNamespace(url="https://openreview.net/forum?id=unsupported")
    second = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: SimpleNamespace(
            ok=True, candidates=(first, second), queries_used=("q",)
        ),
    )
    seen = []

    def primary(candidate, **kwargs):
        seen.append(candidate)
        if candidate is first:
            return SimpleNamespace(ok=False, status="unsupported_source", metadata=None, bundle=None)
        return SimpleNamespace(ok=True, status="ok", metadata={"trusted": True}, bundle=object())

    monkeypatch.setattr(program, "fetch_primary_paper", primary)
    monkeypatch.setattr(
        program,
        "generate_record",
        lambda *args, **kwargs: SimpleNamespace(ok=True, record=_fixture_record()),
    )

    payload = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path)
    ).build_session_payload()
    assert seen == [first, second]
    assert payload["record"]["corner"] == CORNER_ID


def test_disabled_or_failed_pipeline_fails_closed_before_switch(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    called = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: called.append("discovery") or SimpleNamespace(
            ok=False, status="unavailable", candidates=(), queries_used=()
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path, enabled=False), _spec(tmp_path))
    with pytest.raises(AdapterError, match="disabled"):
        adapter.build_session_payload()
    assert called == []

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match="discovery unavailable"):
        adapter.build_session_payload()


def test_draft_failure_is_not_written_as_a_view_payload(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    candidate = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: SimpleNamespace(
            ok=True, candidates=(candidate,), queries_used=("q",)
        ),
    )
    monkeypatch.setattr(
        program,
        "fetch_primary_paper",
        lambda *args, **kwargs: SimpleNamespace(ok=True, status="ok", metadata={}, bundle=object()),
    )
    monkeypatch.setattr(
        program,
        "generate_record",
        lambda *args, **kwargs: SimpleNamespace(ok=False, status="generation_failed", record=None),
    )

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match="draft unavailable"):
        adapter.write_session_payload()
    assert not adapter.payload_path.exists()
