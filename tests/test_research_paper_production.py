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
from docich.game_switch import RuntimeSpec  # noqa: E402
from docich.naming import runtime_names  # noqa: E402
from docich.new_corner_manager import NewCornerManager  # noqa: E402
from docich.new_corner_narration import (  # noqa: E402
    MAX_FRAME_SPEECH_CHARS,
    frame_narration_text,
)
from docich.new_corner_runtime import progress_frames  # noqa: E402
from docich.new_corner_view import PORTS, load_payload, port_for  # noqa: E402
from docich.reply_research_web import arxiv_search_query  # noqa: E402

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


def test_prepare_evidence_preserves_other_corner_entries(tmp_path):
    """docich#7401: the shared state file must key entries per game so one
    corner's successful prepare cannot overwrite another corner's failure."""
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    adapter._write_prepare_evidence("ok", "production")
    ai_civ_spec = _spec(tmp_path, game="ai-civilization-observer-view")
    ai_civ_adapter = ResearchPaperProgramViewAdapter(adapter.g, ai_civ_spec)
    ai_civ_adapter._write_prepare_evidence("material_unavailable", "material")

    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    assert evidence["schema_version"] == 2
    entries = evidence["entries"]
    assert entries[VIEW_NAME]["status"] == "ok"
    assert entries["ai-civilization-observer-view"]["status"] == "material_unavailable"
    assert entries["ai-civilization-observer-view"]["stage"] == "material"


def test_prepare_evidence_migrates_schema_v1_file(tmp_path):
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    adapter.prepare_state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.prepare_state_path.write_text(json.dumps({
        "schema_version": 1,
        "corner": "ai-civilization-observer",
        "game": "ai-civilization-observer-view",
        "generation": 3,
        "status": "material_unavailable",
        "stage": "material",
        "recorded_at": 1000,
    }), encoding="utf-8")
    adapter._write_prepare_evidence("ok", "production")

    entries = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))["entries"]
    assert entries["ai-civilization-observer-view"]["status"] == "material_unavailable"
    assert entries[VIEW_NAME]["status"] == "ok"


def test_production_catalog_registers_research_paper_for_auto_rotation():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == CORNER_ID)
    from docich.llm.policy import direct_chain
    from docich.research_paper_config import load_research_paper_config

    paper_config = load_research_paper_config(g)
    assert direct_chain(paper_config["script_agents"], {}, max_agents=8) == AGENTS
    # The primary verifier is deliberately arXiv-only. Keep live discovery
    # queries site-restricted so broad OpenReview/bioRxiv hits cannot consume
    # the candidate budget while being impossible primary sources.
    assert paper_config["discovery_queries"]
    assert all(query.startswith("site:arxiv.org/abs ") for query in paper_config["discovery_queries"])
    transformed = [arxiv_search_query(query) for query in paper_config["discovery_queries"]]
    # Generic novelty-only queries all collapse to the same fallback arXiv
    # search. Keep the production clusters discipline-specific and distinct so
    # the three discovery rounds cover different research areas.
    assert len(set(transformed)) == len(transformed) == 3
    assert transformed == [
        "cat:q-bio.* OR cat:q-bio.NC OR all:psychology",
        "cat:physics.* OR all:quantum OR cat:cond-mat.mtrl-sci OR all:energy OR cat:physics.ao-ph",
        "cat:cs.* OR cat:math.* OR all:hci OR all:games",
    ]
    assert (row.adapter, row.game) == ("research_paper", VIEW_NAME)
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 6 and row.audio_enabled is True
    assert row.fetch_on_start is False and row.target_matches is None


def test_research_paper_frames_have_bounded_natural_narration():
    frames = progress_frames(_fixture_record(), CORNER_ID)
    utterances = [frame_narration_text(frame) for frame in frames]

    assert len(frames) >= 4
    figure_frames = [frame for frame in frames if frame.get("key") == "figureOrSimpleExplanation"]
    assert len(figure_frames) == 1
    assert figure_frames[0]["heading"] == "図や簡単な例えで見る"
    assert "目標指標を縦軸" in utterances[frames.index(figure_frames[0])]
    assert all(utterances)
    assert all(len(text) <= MAX_FRAME_SPEECH_CHARS for text in utterances)
    assert all("http://" not in text and "https://" not in text for text in utterances)
    assert frames[0]["byline"].startswith("著者: Fixture Author A・Fixture Author B")
    assert "Fixture Author" not in utterances[0]
    # The shared fallback must speak the presented Japanese content rather
    # than internal schema key names when no explicit narration override is
    # present.
    assert not any("thirtySecondSummary" in text or "researchQuestion" in text
                   for text in utterances)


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
        '{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,audio_enabled=false}',
    ):
        with pytest.raises(CornerCatalogError, match="research_paper"):
            load(bad)
    for duration in ("0", "15", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-14"):
            load('{id="research-paper",adapter="research_paper",game="research-paper-view",manual_only=true,audio_enabled=false,'
                 f"duration_minutes={duration}" + "}")


def test_run_rotation_gate_matches_research_paper_eligibility_without_generic_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCICH_NEW_CORNER_ENABLED", raising=False)
    g = _global(tmp_path)
    corner = Corner(
        CORNER_ID,
        "research_paper",
        VIEW_NAME,
        duration_minutes=6,
        audio_enabled=False,
    )
    adapter = ResearchPaperCornerAdapter(g, corner)
    request_id = str(uuid.uuid4())

    class FakeCoordinator:
        def start(self, game, *, request_id):
            assert game == VIEW_NAME
            return SimpleNamespace(status="queued")

    adapter.manager.coordinator = FakeCoordinator()
    assert adapter.eligible() is True
    assert adapter.run({"request_id": request_id}) == "queued"
    state = json.loads(adapter.state_path.read_text(encoding="utf-8"))
    assert state["status"] == "starting"
    assert state["rotation_request_id"] == request_id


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


def test_program_adapter_is_selected_before_generic_newcorner_adapter(tmp_path):
    g = _global(tmp_path)
    adapter = make_coordinator_adapter(g, _spec(tmp_path))
    assert isinstance(adapter, ResearchPaperProgramViewAdapter)
    assert adapter.corner_id == CORNER_ID
    assert adapter.dashboard_port == 8822
    assert port_for(CORNER_ID) == 8822
    assert len(set(PORTS.values())) == len(PORTS)


def test_research_paper_viewer_keeps_the_game_viewport(tmp_path, monkeypatch):
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    g = _global(tmp_path)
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


def test_pipeline_env_preserves_shared_search_backend_boundary(monkeypatch):
    import docich.adapters.research_paper_program as program

    monkeypatch.delenv("DOCICH_REPLY_WEB_SEARCH_BACKEND", raising=False)
    env = program._pipeline_env()
    assert env["DOCICH_REPLY_WEB_SEARCH_ENABLED"] == "1"
    assert "DOCICH_REPLY_WEB_SEARCH_BACKEND" not in env

    monkeypatch.setenv("DOCICH_REPLY_WEB_SEARCH_BACKEND", "cloudflare")
    env = program._pipeline_env()
    assert env["DOCICH_REPLY_WEB_SEARCH_BACKEND"] == "cloudflare"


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
        assert env["DOCICH_ALLOW_REAL_AI"] == "1"
        assert 0 < timeout_sec <= 20
        return SimpleNamespace(
            ok=True,
            candidates=(candidate,),
            queries_used=tuple(queries),
            search_backends=("wikipedia",),
            search_fallback_reasons=("search_rate_limited",),
            search_attempted_backends=("exa", "wikipedia"),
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
        assert env["DOCICH_ALLOW_REAL_AI"] == "1"
        assert timeout_sec == program.DRAFT_MAX_TIMEOUT_S == 75.0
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
    assert loaded["frames"][0]["byline"].startswith("著者: Fixture Author A・Fixture Author B")
    assert all("byline" not in frame for frame in loaded["frames"][1:])
    from docich.new_corner_view import HTML
    assert 'id="byline"' in HTML
    assert "frame.byline||''" in HTML
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    evidence = evidence["entries"][VIEW_NAME]
    assert evidence["corner"] == CORNER_ID
    assert evidence["game"] == VIEW_NAME
    assert evidence["status"] == "ok" and evidence["stage"] == "production"
    assert evidence["search_backends"] == ["wikipedia"]
    assert evidence["search_fallback_reasons"] == ["search_rate_limited"]
    assert evidence["search_attempted_backends"] == ["exa", "wikipedia"]


def test_draft_budget_reuses_fast_discovery_time_inside_preflight_budget():
    import docich.adapters.research_paper_program as program
    from docich.adapters.new_corner_program import PREFLIGHT_TIMEOUT_S

    pre_draft_worst_case = (
        program.DISCOVERY_ROUNDS * program.DISCOVERY_TIMEOUT_S
        + (program.DISCOVERY_ROUNDS - 1) * program.DISCOVERY_RETRY_DELAY_S
        + program.PRIMARY_TIMEOUT_S
    )
    assert program.DRAFT_MIN_TIMEOUT_S == 45.0
    assert program.DRAFT_MAX_TIMEOUT_S == 75.0
    assert pre_draft_worst_case == 60.0
    assert program._draft_timeout(0.0) == 75.0
    assert program._draft_timeout(40.0) == 70.0
    assert program._draft_timeout(pre_draft_worst_case) == 50.0
    assert program._draft_timeout(66.0) is None
    assert program._draft_timeout(float("nan")) is None
    assert program._draft_timeout(float("inf")) is None
    assert pre_draft_worst_case + program._draft_timeout(pre_draft_worst_case) == 110.0
    assert program.PREFLIGHT_DRAFT_CUTOFF_S + 10.0 == PREFLIGHT_TIMEOUT_S


def test_late_pipeline_refuses_paid_draft_before_generation(tmp_path, monkeypatch):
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
        lambda *args, **kwargs: SimpleNamespace(
            ok=True, status="ok", metadata={"trusted": True}, bundle=object()
        ),
    )
    monkeypatch.setattr(program, "_draft_timeout", lambda elapsed: None)
    monkeypatch.setattr(
        program,
        "generate_record",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("paid generation")),
    )

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match="draft unavailable"):
        adapter.build_session_payload()
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    evidence = evidence["entries"][VIEW_NAME]
    assert evidence["status"] == "timeout" and evidence["stage"] == "draft"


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
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    evidence = evidence["entries"][VIEW_NAME]
    assert evidence["status"] == "disabled" and evidence["stage"] == "config"

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match="discovery unavailable"):
        adapter.build_session_payload()
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    evidence = evidence["entries"][VIEW_NAME]
    assert evidence["status"] == "material_unavailable" and evidence["stage"] == "discovery"


def test_primary_failure_is_recorded_at_the_primary_stage(tmp_path, monkeypatch):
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
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="unavailable", metadata=None, bundle=None
        ),
    )

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match="primary source unavailable"):
        adapter.build_session_payload()
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    evidence = evidence["entries"][VIEW_NAME]
    assert evidence["status"] == "material_unavailable" and evidence["stage"] == "primary"
    assert evidence["reason"] == "material_fetch_failure"


@pytest.fixture(autouse=True)
def _record_discovery_pauses(monkeypatch):
    import docich.adapters.research_paper_program as program

    pauses = []
    monkeypatch.setattr(program, "sleep", pauses.append)
    return pauses


def _prepare_entry(adapter):
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    return evidence["entries"][VIEW_NAME]


def test_discovery_without_a_supported_source_is_retried_after_a_pause(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    """2026-12-23 15:30 JST: every candidate was openreview/biorxiv, so primary
    could only answer unsupported_source, while the very next search round
    returned arXiv URLs. A round with nothing fetchable is searched again."""
    import docich.adapters.research_paper_program as program

    unsupported = SimpleNamespace(url="https://openreview.net/forum?id=unsupported")
    supported = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")
    rounds = [(unsupported,), (supported,)]
    discovered = []

    def discovery(*args, **kwargs):
        discovered.append(kwargs.get("timeout_sec"))
        return SimpleNamespace(ok=True, candidates=rounds[len(discovered) - 1], queries_used=("q",))

    seen = []

    def primary(candidate, **kwargs):
        seen.append(candidate)
        if candidate is unsupported:
            return SimpleNamespace(ok=False, status="unsupported_source", metadata=None, bundle=None)
        return SimpleNamespace(ok=True, status="ok", metadata={"trusted": True}, bundle=object())

    monkeypatch.setattr(program, "discover_candidates", discovery)
    monkeypatch.setattr(program, "fetch_primary_paper", primary)
    monkeypatch.setattr(
        program,
        "generate_record",
        lambda *args, **kwargs: SimpleNamespace(ok=True, record=_fixture_record()),
    )

    payload = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path)
    ).build_session_payload()
    assert seen == [unsupported, supported]
    assert len(discovered) == 2
    assert _record_discovery_pauses == [program.DISCOVERY_RETRY_DELAY_S]
    assert payload["record"]["corner"] == CORNER_ID


def test_failed_discovery_round_is_retried_before_giving_up(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    supported = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")
    results = [
        SimpleNamespace(ok=False, status="unavailable", candidates=(), queries_used=()),
        SimpleNamespace(ok=True, status="ok", candidates=(supported,), queries_used=("q",)),
    ]
    calls = []

    def discovery(*args, **kwargs):
        calls.append(1)
        return results[len(calls) - 1]

    monkeypatch.setattr(program, "discover_candidates", discovery)
    monkeypatch.setattr(
        program,
        "fetch_primary_paper",
        lambda *args, **kwargs: SimpleNamespace(
            ok=True, status="ok", metadata={"trusted": True}, bundle=object()
        ),
    )
    monkeypatch.setattr(
        program,
        "generate_record",
        lambda *args, **kwargs: SimpleNamespace(ok=True, record=_fixture_record()),
    )

    payload = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path)
    ).build_session_payload()
    assert len(calls) == 2
    assert payload["record"]["corner"] == CORNER_ID


def test_persistent_lack_of_supported_sources_is_a_primary_stage_failure(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    import docich.adapters.research_paper_program as program

    unsupported = SimpleNamespace(url="https://www.biorxiv.org/lookup/doi/10.64898/2026.08.14.744826")
    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=True, candidates=(unsupported,), queries_used=("q",)
        ),
    )
    monkeypatch.setattr(
        program,
        "fetch_primary_paper",
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="unsupported_source", metadata=None, bundle=None
        ),
    )

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError) as raised:
        adapter.build_session_payload()
    message = str(raised.value)
    assert "primary source unavailable (unsupported_source" in message
    assert "discovery_rounds=3" in message and "fetch_attempts=0" in message
    assert len(calls) == program.DISCOVERY_ROUNDS == 3
    assert _record_discovery_pauses == [program.DISCOVERY_RETRY_DELAY_S] * 2
    entry = _prepare_entry(adapter)
    assert entry["status"] == "material_unavailable" and entry["stage"] == "primary"


def test_real_fetch_failure_does_not_repeat_discovery(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    import docich.adapters.research_paper_program as program

    supported = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")
    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=True, candidates=(supported,), queries_used=("q",)
        ),
    )
    monkeypatch.setattr(
        program,
        "fetch_primary_paper",
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="unavailable", metadata=None, bundle=None
        ),
    )

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError) as raised:
        adapter.build_session_payload()
    assert "discovery_rounds=1" in str(raised.value) and "fetch_attempts=1" in str(raised.value)
    assert len(calls) == 1
    assert _record_discovery_pauses == []
    assert _prepare_entry(adapter)["stage"] == "primary"


def test_discovery_that_fails_every_round_is_a_discovery_stage_failure(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=False, status="unavailable", candidates=(), queries_used=(),
            search_failures=1, empty_results=0, rejected_results=0,
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match=r"discovery unavailable \(unavailable; discovery_rounds=3\)"):
        adapter.build_session_payload()
    assert len(calls) == 3
    entry = _prepare_entry(adapter)
    assert entry["status"] == "material_unavailable" and entry["stage"] == "discovery"
    assert entry["reason"] == "search_transport_failure"


def test_rate_limited_discovery_is_not_retried_or_mislabeled(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    import docich.adapters.research_paper_program as program

    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=False, status="rate_limited", candidates=(), queries_used=("q",),
            search_failures=1, empty_results=0, rejected_results=0,
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match=r"discovery unavailable \(rate_limited; discovery_rounds=1\)"):
        adapter.build_session_payload()
    assert len(calls) == 1
    assert _record_discovery_pauses == []
    entry = _prepare_entry(adapter)
    assert entry["status"] == "material_unavailable" and entry["stage"] == "discovery"
    assert entry["reason"] == "search_rate_limited"


def test_auth_failed_discovery_is_not_retried_or_mislabeled(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    import docich.adapters.research_paper_program as program

    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=False, status="auth_failed", candidates=(), queries_used=("q",),
            search_failures=1, empty_results=0, rejected_results=0,
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match=r"discovery unavailable \(auth_failed; discovery_rounds=1\)"):
        adapter.build_session_payload()
    assert len(calls) == 1
    assert _record_discovery_pauses == []
    entry = _prepare_entry(adapter)
    assert entry["status"] == "material_unavailable" and entry["stage"] == "discovery"
    assert entry["reason"] == "search_auth_failed"


def test_rate_limited_unsupported_candidates_do_not_repeat_discovery(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    import docich.adapters.research_paper_program as program

    unsupported = SimpleNamespace(url="https://openreview.net/forum?id=synthetic")
    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=True, status="ok", candidates=(unsupported,), queries_used=("q",),
            rate_limited=True,
        ),
    )
    monkeypatch.setattr(
        program,
        "fetch_primary_paper",
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="unsupported_source", metadata=None, bundle=None
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match=r"discovery_rounds=1"):
        adapter.build_session_payload()
    assert len(calls) == 1
    assert _record_discovery_pauses == []
    assert _prepare_entry(adapter)["stage"] == "primary"


def test_auth_failed_unsupported_candidates_do_not_repeat_discovery(
    tmp_path, monkeypatch, _record_discovery_pauses
):
    import docich.adapters.research_paper_program as program

    unsupported = SimpleNamespace(url="https://openreview.net/forum?id=synthetic")
    calls = []
    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: calls.append(1) or SimpleNamespace(
            ok=True, status="ok", candidates=(unsupported,), queries_used=("q",),
            auth_failed=True,
        ),
    )
    monkeypatch.setattr(
        program,
        "fetch_primary_paper",
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="unsupported_source", metadata=None, bundle=None
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match=r"discovery_rounds=1"):
        adapter.build_session_payload()
    assert len(calls) == 1
    assert _record_discovery_pauses == []
    assert _prepare_entry(adapter)["stage"] == "primary"


def test_discovery_invalid_config_is_not_mislabeled_as_mixed_failure(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    monkeypatch.setattr(
        program,
        "discover_candidates",
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="invalid_config", candidates=(), queries_used=(),
            search_failures=0, empty_results=0, rejected_results=0,
        ),
    )
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match=r"discovery unavailable \(invalid_config; discovery_rounds=3\)"):
        adapter.build_session_payload()
    entry = _prepare_entry(adapter)
    assert entry["status"] == "invalid_config" and entry["stage"] == "discovery"
    assert "reason" not in entry


def test_discovery_failure_reason_uses_only_fixed_operational_classes():
    import docich.adapters.research_paper_program as program

    reason = program._discovery_failure_reason
    assert reason(SimpleNamespace(status="timeout")) == "discovery_timeout"
    assert reason(SimpleNamespace(status="rate_limited")) == "search_rate_limited"
    assert reason(SimpleNamespace(status="auth_failed")) == "search_auth_failed"
    assert reason(SimpleNamespace(
        status="unavailable", search_failures=1, empty_results=0, rejected_results=0,
    )) == "search_transport_failure"
    assert reason(SimpleNamespace(
        status="unavailable", search_failures=0, empty_results=1, rejected_results=0,
    )) == "search_empty"
    assert reason(SimpleNamespace(
        status="unavailable", search_failures=0, empty_results=0, rejected_results=2,
    )) == "candidates_rejected"
    assert reason(SimpleNamespace(
        status="unavailable", search_failures=1, empty_results=1, rejected_results=0,
    )) == "mixed_discovery_failure"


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
        lambda *args, **kwargs: SimpleNamespace(
            ok=False, status="invalid_output", record=None, reason="missing_keys"
        ),
    )

    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path))
    with pytest.raises(AdapterError, match="draft unavailable"):
        adapter.write_session_payload()
    assert not adapter.payload_path.exists()
    evidence = json.loads(adapter.prepare_state_path.read_text(encoding="utf-8"))
    evidence = evidence["entries"][VIEW_NAME]
    assert evidence["status"] == "invalid_output" and evidence["stage"] == "draft"
    assert evidence["reason"] == "missing_keys"


def _cache_test_inputs():
    from docich.web_material import VerifiedWebBundle, VerifiedWebMaterial

    fixture = _fixture_record()
    paper = fixture["paper"]
    metadata = {
        key: paper[key]
        for key in ("title", "authors", "affiliations", "field", "publishedAt", "reviewStatus", "url", "primarySources")
    }
    if "doi" in paper:
        metadata["doi"] = paper["doi"]
    arxiv_url = "https://arxiv.org/abs/2610.12345"
    metadata["url"] = arxiv_url
    metadata["primarySources"] = [arxiv_url]
    item = fixture["verifiedWebMaterial"]["items"][0]
    material = VerifiedWebMaterial(
        url=arxiv_url,
        body_sha256=item["body_sha256"],
        text_sha256=item["text_sha256"],
        excerpt_sha256=item["excerpt_sha256"],
        excerpt=item["excerpt"],
        query_indexes=tuple(item["query_indexes"]),
    )
    bundle = VerifiedWebBundle("ok", (material,), ("arxiv synthetic systems research",))
    return metadata, bundle


def test_research_paper_cache_is_written_then_used_for_rate_limited_discovery(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    metadata, bundle = _cache_test_inputs()
    candidate = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")

    def live_discovery(queries, *, env, timeout_sec):
        return SimpleNamespace(
            ok=True,
            candidates=(candidate,),
            queries_used=tuple(queries),
            search_backends=("arxiv",),
            search_fallback_reasons=(),
            search_attempted_backends=("arxiv",),
        )

    def live_primary(value, *, queries_used, env, timeout_sec):
        return SimpleNamespace(ok=True, status="ok", metadata=metadata, bundle=bundle)

    def draft(metadata_value, bundle_value, *, agents, env, timeout_sec):
        assert metadata_value["title"] == metadata["title"]
        assert bundle_value.items[0].excerpt == bundle.items[0].excerpt
        return SimpleNamespace(ok=True, record=_fixture_record())

    monkeypatch.setattr(program, "discover_candidates", live_discovery)
    monkeypatch.setattr(program, "fetch_primary_paper", live_primary)
    monkeypatch.setattr(program, "generate_record", draft)
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path, generation=7, runtime_id="g7-cache0001"))
    assert adapter.build_session_payload()["corner"] == CORNER_ID
    cache_file = tmp_path / "run" / "new_corner_material_cache.json"
    assert cache_file.is_file()
    cached = json.loads(cache_file.read_text(encoding="utf-8"))["entries"][0]
    assert cached["corner"] == CORNER_ID
    assert cached["metadata"]["title"] == metadata["title"]

    calls = []

    def rate_limited_discovery(queries, *, env, timeout_sec):
        calls.append("discovery")
        return SimpleNamespace(
            ok=False,
            status="rate_limited",
            candidates=(),
            queries_used=(),
            search_backends=("arxiv",),
            search_fallback_reasons=("search_rate_limited",),
            search_attempted_backends=("exa", "arxiv"),
        )

    def forbidden_primary(*args, **kwargs):
        raise AssertionError("primary fetch must not run after cached material is selected")

    monkeypatch.setattr(program, "discover_candidates", rate_limited_discovery)
    monkeypatch.setattr(program, "fetch_primary_paper", forbidden_primary)
    fallback_adapter = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path, generation=8, runtime_id="g8-cache0002")
    )
    payload = fallback_adapter.build_session_payload()
    assert payload["corner"] == CORNER_ID
    assert payload["record"]["production"]["discoveryQueries"] == ["arxiv synthetic systems research"]
    assert calls == ["discovery"]

    evidence = json.loads(fallback_adapter.prepare_state_path.read_text(encoding="utf-8"))["entries"][VIEW_NAME]
    assert evidence["status"] == "ok"
    assert evidence["material_cache"] == "hit"
    assert evidence["material_cache_reason"] == "search_rate_limited"
    assert evidence["material_cache_fallback_count"] == 1
    assert "material_cache_age_sec" in evidence
    assert evidence["search_backends"] == ["arxiv"]
    assert evidence["search_fallback_reasons"] == ["search_rate_limited"]
    assert evidence["search_attempted_backends"] == ["exa", "arxiv"]


def test_research_paper_cache_is_used_when_every_primary_fetch_fails(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    metadata, bundle = _cache_test_inputs()
    candidate = SimpleNamespace(url="https://arxiv.org/abs/2610.12345")
    now = [1000.0]
    monkeypatch.setattr(program, "time", lambda: now[0])
    monkeypatch.setattr(program, "discover_candidates", lambda queries, *, env, timeout_sec: SimpleNamespace(
        ok=True,
        candidates=(candidate,),
        queries_used=tuple(queries),
        search_backends=("arxiv",),
        search_fallback_reasons=(),
        search_attempted_backends=("arxiv",),
    ))
    monkeypatch.setattr(program, "fetch_primary_paper", lambda *args, **kwargs: SimpleNamespace(
        ok=True, status="ok", metadata=metadata, bundle=bundle,
    ))
    monkeypatch.setattr(program, "generate_record", lambda *args, **kwargs: SimpleNamespace(
        ok=True, record=_fixture_record(),
    ))
    adapter = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path, generation=9, runtime_id="g9-cache0001")
    )
    assert adapter.build_session_payload()["corner"] == CORNER_ID

    now[0] = 1001.0
    monkeypatch.setattr(program, "fetch_primary_paper", lambda *args, **kwargs: SimpleNamespace(
        ok=False, status="unavailable", metadata=None, bundle=None,
    ))
    fallback_adapter = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path, generation=10, runtime_id="ga-cache0002")
    )
    payload = fallback_adapter.build_session_payload()

    assert payload["corner"] == CORNER_ID
    evidence = json.loads(fallback_adapter.prepare_state_path.read_text(encoding="utf-8"))["entries"][VIEW_NAME]
    assert evidence["status"] == "ok"
    assert evidence["material_cache"] == "hit"
    assert evidence["material_cache_reason"] == "material_fetch_failure"
    assert evidence["material_cache_fallback_count"] == 1
    assert evidence["material_cache_age_sec"] == 1

    now[0] = 1002.0
    monkeypatch.setattr(program, "generate_record", lambda *args, **kwargs: SimpleNamespace(
        ok=False, status="invalid_output", reason="invalid_text", record=None,
    ))
    draft_failure_adapter = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path, generation=11, runtime_id="gb-cache0003")
    )
    with pytest.raises(AdapterError, match="draft unavailable"):
        draft_failure_adapter.build_session_payload()
    evidence = json.loads(draft_failure_adapter.prepare_state_path.read_text(encoding="utf-8"))["entries"][VIEW_NAME]
    assert evidence["status"] == "invalid_output"
    assert evidence["material_cache"] == "hit"
    assert evidence["material_cache_reason"] == "material_fetch_failure"
    assert evidence["material_cache_fallback_count"] == 2
    assert evidence["material_cache_age_sec"] == 2


def test_research_paper_cache_corruption_cannot_widen_the_arxiv_primary_contract(tmp_path, monkeypatch):
    import docich.adapters.research_paper_program as program

    metadata, bundle = _cache_test_inputs()
    candidate = SimpleNamespace(url=metadata["url"])

    monkeypatch.setattr(program, "discover_candidates", lambda queries, *, env, timeout_sec: SimpleNamespace(
        ok=True,
        candidates=(candidate,),
        queries_used=tuple(queries),
    ))
    monkeypatch.setattr(program, "fetch_primary_paper", lambda *args, **kwargs: SimpleNamespace(
        ok=True, status="ok", metadata=metadata, bundle=bundle,
    ))
    monkeypatch.setattr(program, "generate_record", lambda *args, **kwargs: SimpleNamespace(
        ok=True, record=_fixture_record(),
    ))
    adapter = ResearchPaperProgramViewAdapter(_global(tmp_path), _spec(tmp_path, runtime_id="g4-corrupt01"))
    assert adapter.build_session_payload()["corner"] == CORNER_ID

    cache_file = tmp_path / "run" / "new_corner_material_cache.json"
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    cached["entries"][0]["metadata"]["url"] = "https://example.org/not-arxiv"
    cached["entries"][0]["metadata"]["primarySources"] = ["https://example.org/not-arxiv"]
    cache_file.write_text(json.dumps(cached), encoding="utf-8")

    monkeypatch.setattr(program, "discover_candidates", lambda queries, *, env, timeout_sec: SimpleNamespace(
        ok=False,
        status="rate_limited",
        candidates=(),
        queries_used=(),
    ))
    fallback_adapter = ResearchPaperProgramViewAdapter(
        _global(tmp_path), _spec(tmp_path, runtime_id="g4-corrupt02")
    )
    with pytest.raises(AdapterError, match="discovery unavailable"):
        fallback_adapter.build_session_payload()
