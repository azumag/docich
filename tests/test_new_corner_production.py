"""Offline wiring contracts for the #5584 common new-corner production adapter.

Covers: the geography-world / international-politics catalog rows, the
``DOCICH_NEW_CORNER_ENABLED`` flag gate, theme-candidate selection, record
production through injected (fake) material collection + generation (the
recorded-response contract — the same ``build_draft``/``render_overlay``/``progress_frames``/
``validate_status`` validation applies to the synthetic fixture and to a
produced record), the loopback view, and the GameSwitch-integrated bounded
lifecycle. No network, no real LLM, no Twitch.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time
import uuid

import pytest
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.config import load_global  # noqa: E402
from docich.corner_adapters import CornerExecutionError, NewCornerAdapter  # noqa: E402
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog  # noqa: E402
from docich.corner_rotation import STOP_REQUEST_DIR, CornerRotationManager  # noqa: E402
from docich.game_switch import (  # noqa: E402
    ERROR_PREPARE_FAILED,
    GameSwitchCoordinator,
    GameSwitchStore,
    RuntimeSpec,
    StepTimeouts,
)
from docich.llm.contracts import DispatchResult  # noqa: E402
from docich.llm.policy import label_lane  # noqa: E402
from docich.new_corner_manager import (  # noqa: E402
    DEFAULT_DURATION_MINUTES,
    MAX_DURATION_MINUTES,
    NewCornerError,
    NewCornerManager,
)
from docich.new_corner_production import (  # noqa: E402
    ENABLE_ENV,
    REPAIR_LABEL,
    THEME_LABEL,
    generated_keys,
    pick_theme_id,
    produce_record,
    production_enabled,
    validate_record,
)
from docich.new_corner_runtime import (  # noqa: E402
    CORNER_SPECS,
    load_corner_fixture,
    list_theme_candidates,
    select_theme,
)
from docich.new_corner_narration import frame_narration_text  # noqa: E402
from docich.new_corner_view import (  # noqa: E402
    ACTIVE_FRAME_FILENAME,
    NewCornerViewError,
    handler_for,
    load_payload,
    port_for,
    read_active_frame,
    view_name_for,
)
from docich.adapters.new_corner_program import (  # noqa: E402
    PREPARE_STATE_FILENAME,
    AdapterError,
    NewCornerProgramViewAdapter,
    new_corner_view_game_config,
)
from docich.adapters import make_coordinator_adapter  # noqa: E402
from docich.naming import runtime_names  # noqa: E402
from docich.web_material import VerifiedWebBundle, VerifiedWebMaterial  # noqa: E402

CORNER_ID = "geography-world"
VIEW_NAME = "geography-world-view"
INTERNATIONAL_ID = "international-politics"
INTERNATIONAL_VIEW = "international-politics-view"
ENGLISH_ID = "english"
ENGLISH_VIEW = "english-view"
ENGINEERING_ID = "engineering"
ENGINEERING_VIEW = "engineering-view"
PHYSICS_ID = "physics"
PHYSICS_VIEW = "physics-view"
ARCHITECTURE_ID = "architecture"
ELECTRONICS_ID = "electronics"
INFORMATION_ENGINEERING_ID = "information_engineering"
MEGA_INFRASTRUCTURE_ID = "mega-infrastructure"
WORLD_HISTORY_ID = "world-history"
WORLD_HISTORY_VIEW = "world-history-view"
ADDITIONAL_CORNERS = (
    (ARCHITECTURE_ID, "architecture-view", "high-rise-seismic"),
    (ELECTRONICS_ID, "electronics-view", "inverter-induction-motor"),
    (INFORMATION_ENGINEERING_ID, "information_engineering-view", "cpu-cache-coherence-false-sharing"),
    (MEGA_INFRASTRUCTURE_ID, "mega-infrastructure-view", "interbasin-water-transfer-purification"),
    (WORLD_HISTORY_ID, WORLD_HISTORY_VIEW, "industrial-revolution-britain"),
)


def _global(tmp_path, config_text=""):
    config = tmp_path / "docich.toml"
    config.write_text(config_text, encoding="utf-8")
    return load_global(tmp_path, config)


# --- catalog and flag gate ----------------------------------------------------


def test_production_catalog_registers_geography_world_inside_kenbun():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "kenbun")
    assert (row.adapter, row.game) == ("kenbun", "kenbun")
    assert VIEW_NAME in row.games
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 6 and row.audio_enabled is True
    assert row.production_enabled is True
    assert row.fetch_on_start is False and row.target_matches is None


def test_production_catalog_registers_international_politics_inside_kenbun():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "kenbun")
    assert INTERNATIONAL_VIEW in row.games
    assert row.production_enabled is True


def test_production_catalog_registers_engineering_inside_kenbun():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "kenbun")
    assert ENGINEERING_VIEW in row.games


def test_newcorner_catalog_row_requires_a_spec_id_and_derived_view(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n")
        return load_catalog(load_global(tmp_path, config))

    row = load(f'{{id="{CORNER_ID}",adapter="newcorner",game="{VIEW_NAME}"}}')
    assert len(row) == 1 and row[0].duration_minutes is None
    for bad in (
        '{id="not-a-spec",adapter="newcorner",game="not-a-spec-view"}',
        f'{{id="{CORNER_ID}",adapter="newcorner",game="other-view"}}',
    ):
        with pytest.raises(CornerCatalogError, match="newcorner"):
            load(bad)
    with pytest.raises(CornerCatalogError, match="fetch_on_start"):
        load(f'{{id="{CORNER_ID}",adapter="newcorner",game="{VIEW_NAME}",fetch_on_start=true}}')
    with pytest.raises(CornerCatalogError, match="audio_enabled"):
        load(f'{{id="{CORNER_ID}",adapter="newcorner",game="{VIEW_NAME}",audio_enabled="yes"}}')
    for duration in ("0", "15", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-14"):
            load(f'{{id="{CORNER_ID}",adapter="newcorner",game="{VIEW_NAME}",duration_minutes={duration}}}')


def _corner(duration=None, **overrides):
    kwargs = {"duration_minutes": duration, "production_enabled": True}
    kwargs.update(overrides)
    return Corner(CORNER_ID, "newcorner", VIEW_NAME, **kwargs)


def test_adapter_is_flag_gated_and_uses_the_catalog_duration(tmp_path, monkeypatch):
    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)

    adapter = NewCornerAdapter(g, _corner(duration=5))
    assert adapter.manager.duration_minutes == 5
    assert adapter.manager.eligible() is False  # flag OFF: never in rotation
    assert adapter.state_path.name == "new_corner.json"

    monkeypatch.setenv(ENABLE_ENV, "1")
    assert adapter.manager.eligible() is True
    assert NewCornerAdapter(g, _corner()).manager.duration_minutes == DEFAULT_DURATION_MINUTES

    with pytest.raises(CornerExecutionError, match="identity"):
        NewCornerAdapter(g, Corner(CORNER_ID, "newcorner", "other-view"))
    with pytest.raises(CornerExecutionError, match="identity"):
        NewCornerAdapter(g, _corner(live_eligible=True))
    with pytest.raises(CornerExecutionError, match="audio"):
        NewCornerAdapter(g, _corner(audio_enabled=1))
    with pytest.raises(NewCornerError, match="duration"):
        NewCornerManager(g, CORNER_ID, duration_minutes=MAX_DURATION_MINUTES + 1)


def test_default_coordinator_receives_the_kenbun_game_matcher(tmp_path):
    g = _global(
        tmp_path,
        '[corner_rotation]\n'
        'corners=[{id="kenbun",adapter="kenbun",game="kenbun",'
        f'games=["{VIEW_NAME}"]}}]\n',
    )

    manager = NewCornerManager(g, CORNER_ID)

    matcher = manager.coordinator.corner_owns_game
    assert matcher is not None
    assert matcher("kenbun", VIEW_NAME) is True
    assert matcher("kenbun", "nethack") is False


def test_international_adapter_uses_the_catalog_identity_and_flag_gate(tmp_path, monkeypatch):
    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    corner = Corner(
        INTERNATIONAL_ID, "newcorner", INTERNATIONAL_VIEW,
        duration_minutes=4, audio_enabled=False,
    )
    adapter = NewCornerAdapter(g, corner)
    assert adapter.manager.corner_id == INTERNATIONAL_ID
    assert adapter.manager.view_name == INTERNATIONAL_VIEW
    assert adapter.manager.duration_minutes == 4
    assert adapter.manager.eligible() is False
    monkeypatch.setenv(ENABLE_ENV, "1")
    assert adapter.manager.eligible() is False


def test_run_rotation_fails_closed_when_the_flag_is_off(tmp_path, monkeypatch):
    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    manager = NewCornerManager(g, CORNER_ID)
    with pytest.raises(NewCornerError, match="disabled"):
        manager.run_rotation(str(uuid.uuid4()))


# --- theme candidates ---------------------------------------------------------


def test_theme_candidates_load_and_select_for_geography_world():
    candidates = list_theme_candidates(CORNER_ID)
    assert len(candidates) >= 3
    ids = [c["id"] for c in candidates]
    assert len(set(ids)) == len(ids)
    theme = select_theme(ids[0], CORNER_ID)
    assert theme["id"] == ids[0] and theme["title"].strip()
    assert pick_theme_id(CORNER_ID, generation=1) == ids[0]
    assert pick_theme_id(CORNER_ID, generation=len(ids) + 1) == ids[0]


def test_theme_candidates_load_and_select_for_international_politics():
    candidates = list_theme_candidates(INTERNATIONAL_ID)
    assert len(candidates) >= 5
    ids = [c["id"] for c in candidates]
    assert len(set(ids)) == len(ids)
    assert "maritime-boundary-dialogue" in ids
    assert "international-court-arbitration-dispute" in ids
    theme = select_theme("maritime-boundary-dialogue", INTERNATIONAL_ID)
    assert theme["fixtureId"] == "fixed-international-politics-deepdive-001"
    assert pick_theme_id(INTERNATIONAL_ID, generation=1) == ids[0]
    assert pick_theme_id(INTERNATIONAL_ID, generation=len(ids) + 1) == ids[0]


def test_production_catalog_registers_english_inside_kenbun():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "kenbun")
    assert ENGLISH_VIEW in row.games


def test_theme_candidates_load_and_select_for_english():
    candidates = list_theme_candidates(ENGLISH_ID)
    assert len(candidates) >= 3
    ids = [c["id"] for c in candidates]
    assert len(set(ids)) == len(ids)
    expected = {
        "stack-trace-reading", "deploy-rollback",
        "central-bank-rate-decision", "election-headline",
        "coffee-shop-order", "weekend-plan",
    }
    assert expected <= set(ids)
    theme = select_theme("stack-trace-reading", ENGLISH_ID)
    assert theme["id"] == "stack-trace-reading" and theme["title"].strip()
    assert pick_theme_id(ENGLISH_ID, generation=1) == ids[0]
    assert pick_theme_id(ENGLISH_ID, generation=len(ids) + 1) == ids[0]


def test_production_catalog_registers_physics_inside_kenbun():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "kenbun")
    assert PHYSICS_VIEW in row.games


def test_theme_candidates_load_and_select_for_physics():
    candidates = list_theme_candidates(PHYSICS_ID)
    assert len(candidates) >= 3
    ids = [c["id"] for c in candidates]
    assert len(set(ids)) == len(ids)
    assert "mountain-boiling-point" in ids
    assert "gps-clock-relativity" in ids
    theme = select_theme("mountain-boiling-point", PHYSICS_ID)
    assert theme["domain"] == "thermodynamics"
    assert pick_theme_id(PHYSICS_ID, generation=1) == ids[0]
    assert pick_theme_id(PHYSICS_ID, generation=len(ids) + 1) == ids[0]


def test_physics_adapter_uses_the_catalog_identity_and_flag_gate(tmp_path, monkeypatch):
    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    corner = Corner(
        PHYSICS_ID, "newcorner", PHYSICS_VIEW,
        duration_minutes=4, audio_enabled=False,
    )
    adapter = NewCornerAdapter(g, corner)
    assert adapter.manager.corner_id == PHYSICS_ID
    assert adapter.manager.view_name == PHYSICS_VIEW
    assert adapter.manager.duration_minutes == 4
    assert adapter.manager.eligible() is False
    monkeypatch.setenv(ENABLE_ENV, "1")
    assert adapter.manager.eligible() is False


def test_adapter_is_ineligible_for_english_when_flag_is_off(tmp_path, monkeypatch):
    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    corner = Corner(
        ENGLISH_ID, "newcorner", ENGLISH_VIEW,
        duration_minutes=4, audio_enabled=False,
    )
    adapter = NewCornerAdapter(g, corner)
    assert adapter.manager.corner_id == ENGLISH_ID
    assert adapter.manager.view_name == ENGLISH_VIEW
    assert adapter.manager.duration_minutes == 4
    # flag 未指定／OFF: adapter は rotation に入りえない（fail-closed）
    assert adapter.manager.eligible() is False


def test_english_produce_record_is_disabled_when_flag_unset(tmp_path, monkeypatch):
    g = _global(tmp_path)
    # DOCICH_NEW_CORNER_ENABLED 未指定: produce_record は disabled を返し発火しない
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    result = produce_record(
        ENGLISH_ID,
        env={},
        agents="",
        root=ROOT,
    )
    assert result.status == "disabled"
    assert result.record is None
    assert not result.ok


# --- record production (fake material + recorded generation) ------------------


def _material(
    url="https://geo.example/verified/singapore",
    excerpt="Verified excerpt about Singapore and the Strait of Malacca.",
):
    return VerifiedWebMaterial(
        url=url,
        body_sha256="a" * 64,
        text_sha256="b" * 64,
        excerpt_sha256="c" * 64,
        excerpt=excerpt,
        query_indexes=(0,),
    )


def _bundle(status="ok", items=None):
    return VerifiedWebBundle(
        status,
        tuple(items if items is not None else [_material()]),
        ("singapore malacca",),
    )


def _formula_entries_payload():
    return [{
        "formula": "p_sat(T) = p_ambient",
        "whatItExplains": "沸騰が飽和蒸気圧と周囲圧力の一致で起きることを示す。",
        "symbolDefinitions": "p_satは飽和蒸気圧、Tは温度、p_ambientは周囲圧力。",
        "units": "圧力はPa、温度はKで表す。",
        "validityRange": "液相と気相が平衡にある範囲で使う近似である。",
        "numericExample": "周囲圧力0.70 atmなら沸点は約90℃になる。",
        "plainRestatement": "まわりの圧力が低いほど、水は低い温度で沸く。",
        "diagramReference": "蒸気圧曲線と周囲圧力線の交点を示す概略図。",
    }]


def _generation_payload(corner_id=CORNER_ID):
    payload = {key: ("項目 " + key) for key in generated_keys(corner_id)}
    if corner_id == CORNER_ID:
        fixture = load_corner_fixture(CORNER_ID)
        payload["mapSpec"] = fixture["topic"]["mapSpec"]
    if "formulaEntries" in payload:
        payload["formulaEntries"] = _formula_entries_payload()
    return payload


def _theme_payload(**overrides):
    payload = {
        "id": "malacca-chokepoint-logistics",
        "title": "マラッカ海峡と物流の要衝",
        "domain": "strait-logistics",
        "description": "狭い海峡が船舶交通を一点へ集中させる構造を見る。港と都市の発展を地形から読む。",
        "searchQueries": [
            "Malacca Strait shipping official statistics",
            "Singapore port geography transport corridor",
        ],
    }
    payload.update(overrides)
    return payload


def _env(**extra):
    env = {ENABLE_ENV: "1", "DOCICH_ALLOW_REAL_AI": "1"}
    env.update(extra)
    return env


AGENTS = "openrouter-api:openai/gpt-4.1-nano,sarashina-api:sarashina3-nano"


def _generator(output=None, *, theme_output=None):
    def run(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        assert "openrouter-api" in agents
        if label == "CORNER:new-corner-theme":
            return DispatchResult(
                returncode=0,
                output=json.dumps(theme_output if theme_output is not None else _theme_payload()),
            )
        assert label.startswith("CORNER:")
        return DispatchResult(
            returncode=0,
            output=json.dumps(output if output is not None else _generation_payload()),
        )
    return run


def _collector(bundle=None):
    def collect(queries, *, env, timeout_sec, max_sources, **kwargs):
        assert 1 <= len(queries) <= 3
        return bundle if bundle is not None else _bundle()
    return collect


def test_produce_record_is_disabled_without_the_flag():
    result = produce_record(
        CORNER_ID, env={"DOCICH_ALLOW_REAL_AI": "1"}, agents=AGENTS,
        collector=_collector(), generator=_generator(),
    )
    assert result.status == "disabled" and result.record is None


def test_produce_record_requires_the_real_ai_gate():
    result = produce_record(
        CORNER_ID, env={ENABLE_ENV: "1"}, agents=AGENTS,
        collector=_collector(), generator=_generator(),
    )
    assert result.status == "invalid_config"


def test_produce_record_rejects_a_non_direct_agent_chain():
    # non-direct providers are rejected by the chain policy
    result = produce_record(
        CORNER_ID, env=_env(), agents="opencode:some-model",
        collector=_collector(), generator=_generator(),
    )
    assert result.status == "invalid_config"


def test_produce_record_reports_unavailable_material():
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(_bundle("unavailable", items=[])),
        generator=_generator(),
    )
    assert result.status == "material_unavailable"


def test_produce_record_projects_material_failure_reason():
    bundle = VerifiedWebBundle("unavailable", (), ("synthetic query",), "search_empty")
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(bundle),
        generator=_generator(),
    )
    assert result.status == "material_unavailable"
    assert result.phase == "material"
    assert result.reason == "search_empty"


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ValueError("invalid_query"), "collector_invalid_input"),
        (ValueError("invalid_timeout"), "collector_invalid_input"),
        (ValueError("invalid_hosts"), "collector_invalid_config"),
        (OSError("synthetic io failure"), "collector_io_error"),
        (RuntimeError("sensitive detail must not be projected"), "collector_internal_error"),
    ],
)
def test_produce_record_classifies_collector_exceptions_without_exception_text(exc, expected):
    def collect(*_args, **_kwargs):
        raise exc

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=collect,
        generator=_generator(),
    )
    assert result.status == "material_unavailable"
    assert result.phase == "material"
    assert result.reason == expected
    assert "sensitive detail" not in repr(result)
    assert "synthetic io failure" not in repr(result)


def test_produced_record_passes_the_same_contract_as_the_fixture():
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS, generation=3,
        collector=_collector(), generator=_generator(), clock=lambda: 1000.0,
    )
    assert result.status == "ok" and result.record is not None
    record = dict(result.record)
    assert record["corner"] == CORNER_ID
    assert record["isSyntheticFixture"] is False
    assert record["verifiedWebMaterial"]["status"] == "ok"
    topic = record["topic"]
    # deterministic provenance fields come from theme + bundle, never the model
    assert topic["url"] == "https://geo.example/verified/singapore"
    assert topic["primarySources"] == ["https://geo.example/verified/singapore"]
    assert topic["citationKeepUrl"] is True
    assert topic["segmentLabels"] == ["fact", "analysis", "forecast"]
    assert topic["mapFocus"] == "項目 mapFocus"  # model-provided section
    assert topic["mapSpec"]["center"] == [1.2644, 103.8203]
    assert len(topic["mapSpec"]["markers"]) <= 8
    assert len(topic["mapSpec"]["routes"]) <= 5
    assert len(topic["mapSpec"]["zones"]) <= 4
    entry = validate_record(record, CORNER_ID)
    assert entry["corner"] == CORNER_ID and entry["totalFrames"] >= 3

    # Same contract over the canonical synthetic fixture.
    fixture = load_corner_fixture(CORNER_ID)
    fixture_entry = validate_record(fixture, CORNER_ID)
    assert fixture_entry["corner"] == CORNER_ID


def test_geography_unused_category3_fields_are_not_generated_or_required():
    # #9239 category 3: these fields had no runtime/view/pipeline consumer.
    # Requiring them only spent generation tokens and added schema failures.
    retired = {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"}
    assert not retired & set(generated_keys(CORNER_ID))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS, generation=3,
        collector=_collector(), generator=_generator(), clock=lambda: 1000.0,
    )
    assert result.status == "ok" and result.record is not None
    topic = result.record["topic"]
    assert not retired & set(topic)
    assert validate_record(result.record, CORNER_ID)["corner"] == CORNER_ID


def test_meriken_unused_category3_fields_are_not_generated_or_required():
    # Same category-3 horizontal cleanup as the geography pilot: the runtime
    # broadcasts only the declared sections, while these three fields have no
    # view or downstream-pipeline consumer.
    retired = {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"}
    for corner_id in ("meriken-economics", "meriken-business"):
        assert not retired & set(generated_keys(corner_id))
        fixture = load_corner_fixture(corner_id)
        assert not retired & set(fixture["topic"])
        assert validate_record(fixture, corner_id)["corner"] == corner_id


def test_engineering_group_unused_category3_fields_are_not_generated_or_required():
    # Same horizontal category-3 cleanup for the structure/principles family.
    # The canonical fixtures double as runtime contract inputs here, so both
    # generation keys and fixture readability must move together.
    retired = {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"}
    for corner_id in (
        "engineering",
        "information_engineering",
        "electronics",
        "architecture",
    ):
        assert not retired & set(generated_keys(corner_id))
        fixture = load_corner_fixture(corner_id)
        assert not retired & set(fixture["topic"])
        assert validate_record(fixture, corner_id)["corner"] == corner_id


def test_social_group_unused_category3_fields_are_not_generated_or_required():
    # Category-2 context metadata such as era/region/eventDate remains
    # unchanged in this round; only the three unused auxiliary drafts retire.
    retired = {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"}
    for corner_id in ("world-history", "international-politics"):
        assert not retired & set(generated_keys(corner_id))
        fixture = load_corner_fixture(corner_id)
        assert not retired & set(fixture["topic"])
        assert validate_record(fixture, corner_id)["corner"] == corner_id


def test_science_and_english_unused_category3_fields_are_not_generated_or_required():
    # Final horizontal slice for the shared category-3 fields.  Corner-specific
    # reductions are covered separately below after scoped reference checks.
    retired = {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"}
    for corner_id in ("mega-infrastructure", "physics", "english", "math"):
        assert not retired & set(generated_keys(corner_id))
        fixture = load_corner_fixture(corner_id)
        assert not retired & set(fixture["topic"])
        assert validate_record(fixture, corner_id)["corner"] == corner_id


def test_science_scaffold_category3_fields_are_not_generated_or_required():
    # These scaffold notes were required generation output but had no runtime,
    # view, or downstream consumer in mega-infrastructure/physics/math.  The
    # requirementsAndConstraints stays intact in engineering-family corners
    # where it is a real broadcast section, so this assertion is scoped per corner.
    retired = {
        "mega-infrastructure": {"requirementsAndConstraints", "mapAndDiagramHandling"},
        "physics": {"requirementsAndConstraints", "figureAndFormulaHandling"},
        "math": {"requirementsAndConstraints", "figureAndFormulaHandling"},
    }
    for corner_id, keys in retired.items():
        assert not keys & set(generated_keys(corner_id))
        fixture = load_corner_fixture(corner_id)
        assert not keys & set(fixture["topic"])
        assert validate_record(fixture, corner_id)["corner"] == corner_id


def test_legacy_records_with_removed_scaffold_fields_remain_readable():
    # Records prepared just before this reduction may still carry the retired
    # scaffold notes.  They are not generated anymore, but cached or in-flight
    # records must remain readable during deploy rollback and reuse.
    retired = {
        "mega-infrastructure": ("requirementsAndConstraints", "mapAndDiagramHandling"),
        "physics": ("requirementsAndConstraints", "figureAndFormulaHandling"),
        "math": ("requirementsAndConstraints", "figureAndFormulaHandling"),
    }
    for corner_id, keys in retired.items():
        data = json.loads(json.dumps(load_corner_fixture(corner_id)))
        for key in keys:
            data["topic"][key] = (
                ["legacy scaffold note"]
                if key == "requirementsAndConstraints"
                else "legacy scaffold note"
            )
        assert validate_record(data, corner_id)["corner"] == corner_id


def test_international_produced_record_passes_the_same_contract_as_the_fixture():
    material = _material(
        url="https://example.org/international-politics/verified-material",
        excerpt="Verified excerpt about maritime boundary negotiations.",
    )
    result = produce_record(
        INTERNATIONAL_ID, env=_env(), agents=AGENTS, generation=1,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(INTERNATIONAL_ID)),
        clock=lambda: 1000.0,
    )
    assert result.status == "ok" and result.record is not None
    record = dict(result.record)
    assert record["corner"] == INTERNATIONAL_ID
    assert record["isSyntheticFixture"] is False
    topic = record["topic"]
    assert topic["topicId"] == f"{INTERNATIONAL_ID}-maritime-boundary-dialogue"
    assert topic["url"] == "https://example.org/international-politics/verified-material"
    assert topic["primarySources"] == [
        "https://example.org/international-politics/verified-material"
    ]
    assert topic["citationKeepUrl"] is True
    assert topic["segmentLabels"] == ["fact", "analysis", "forecast"]
    assert topic["whatHappened"] == "項目 whatHappened"
    entry = validate_record(record, INTERNATIONAL_ID)
    assert entry["corner"] == INTERNATIONAL_ID and entry["totalFrames"] == 10

    fixture = load_corner_fixture(INTERNATIONAL_ID)
    fixture_entry = validate_record(fixture, INTERNATIONAL_ID)
    assert fixture_entry["corner"] == INTERNATIONAL_ID


def test_english_source_metadata_is_deterministic_not_generated():
    # The verified-material receipt proves URL/excerpt/hashes only.  Source
    # title, publication date and citation policy cannot be derived by the
    # draft model, so they are fixed uncertainty/provenance values rather than
    # generated fields.  This prevents the recurring invalid_text failure mode
    # where a model correctly has no evidence but emits empty required strings.
    for key in ("sourceType", "sourceTitle", "publishedDate", "domainCategory",
                "citationRange", "quotePolicy"):
        assert key not in generated_keys(ENGLISH_ID)

    material = _material(
        url="https://example.org/english/verified-material",
        excerpt="Verified excerpt containing a short technical English example.",
    )
    result = produce_record(
        ENGLISH_ID, env=_env(), agents=AGENTS, generation=1,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(ENGLISH_ID)),
        clock=lambda: 1000.0,
    )

    assert result.status == "ok" and result.record is not None
    topic = result.record["topic"]
    assert topic["sourceType"] == "verified-web-material"
    assert topic["sourceTitle"] == "公開Web資料（タイトル未確認）"
    assert topic["publishedDate"] == "公開日未確認"
    assert topic["domainCategory"] == "technical-english"
    assert topic["citationRange"] == "必要な短い引用と出典URLのみ"
    assert topic["quotePolicy"] == "short-quote-only"
    assert topic["todayExample"] == "項目 todayExample"
    entry = validate_record(result.record, ENGLISH_ID)
    assert entry["corner"] == ENGLISH_ID


def test_english_redundant_category3_fields_are_not_generated_or_required():
    # keyPhrases and differenceFromSimilar are the broadcast sections.  These
    # duplicate lists/quotes had no runtime/view/pipeline consumer, so keeping
    # them required only added generation cost and schema-failure surface.
    retired = {"keyExpressions", "similarExpressions", "shortQuote"}
    assert not retired & set(generated_keys(ENGLISH_ID))
    fixture = load_corner_fixture(ENGLISH_ID)
    assert not retired & set(fixture["topic"])
    assert validate_record(fixture, ENGLISH_ID)["corner"] == ENGLISH_ID


def test_legacy_english_records_with_removed_redundant_fields_remain_readable():
    data = json.loads(json.dumps(load_corner_fixture(ENGLISH_ID)))
    data["topic"]["keyExpressions"] = ["legacy expression"]
    data["topic"]["similarExpressions"] = ["legacy similar expression"]
    data["topic"]["shortQuote"] = "legacy short quote"
    assert validate_record(data, ENGLISH_ID)["corner"] == ENGLISH_ID


def test_math_duplicate_category3_fields_are_not_generated_or_required():
    # mathematicalModel / realWorldApplication / intuitiveSummary are the math
    # broadcast sections.  The retired keys are physics-derived or duplicate
    # inputs with no runtime/view/pipeline consumer in math.  The overlapping
    # physics keys remain generated there because they are real physics sections.
    retired = {
        "mathematicalPrinciple",
        "mathematicalLaw",
        "formulaAndModel",
        "experimentAndTechnologyApplication",
        "application",
        "intuitionFailurePoint",
    }
    assert not retired & set(generated_keys("math"))
    fixture = load_corner_fixture("math")
    assert not retired & set(fixture["topic"])
    assert validate_record(fixture, "math")["corner"] == "math"
    for physics_key in ("formulaAndModel", "experimentAndTechnologyApplication", "intuitionFailurePoint"):
        assert physics_key in generated_keys("physics")


def test_legacy_math_records_with_removed_duplicate_fields_remain_readable():
    data = json.loads(json.dumps(load_corner_fixture("math")))
    for key in (
        "mathematicalPrinciple",
        "mathematicalLaw",
        "formulaAndModel",
        "experimentAndTechnologyApplication",
        "application",
        "intuitionFailurePoint",
    ):
        data["topic"][key] = "legacy duplicate note"
    assert validate_record(data, "math")["corner"] == "math"


def test_engineering_adapter_uses_the_catalog_identity_and_flag_gate(tmp_path, monkeypatch):
    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    corner = Corner(
        ENGINEERING_ID, "newcorner", ENGINEERING_VIEW,
        duration_minutes=4, audio_enabled=False,
    )
    adapter = NewCornerAdapter(g, corner)
    assert adapter.manager.corner_id == ENGINEERING_ID
    assert adapter.manager.view_name == ENGINEERING_VIEW
    assert adapter.manager.duration_minutes == 4
    assert adapter.manager.eligible() is False
    monkeypatch.setenv(ENABLE_ENV, "1")
    assert adapter.manager.eligible() is False


def test_engineering_produced_record_passes_the_same_contract_as_the_fixture(tmp_path):
    material = _material(
        url="https://example.org/engineering/verified-material",
        excerpt="Verified excerpt about Shinkansen nose pressure-wave mitigation.",
    )
    result = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        clock=lambda: 1000.0,
    )
    assert result.status == "ok" and result.record is not None
    record = dict(result.record)
    assert record["corner"] == ENGINEERING_ID
    assert record["isSyntheticFixture"] is False
    topic = record["topic"]
    assert topic["topicId"] == f"{ENGINEERING_ID}-train-nose-air-pressure"
    assert topic["primarySources"] == [
        "https://example.org/engineering/verified-material"
    ]
    assert topic["citationKeepUrl"] is True
    assert topic["problemStatement"] == "項目 problemStatement"
    assert not {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"} & set(topic)
    entry = validate_record(record, ENGINEERING_ID)
    assert entry["corner"] == ENGINEERING_ID and entry["totalFrames"] == 13

    payload_path = tmp_path / "engineering_record.json"
    payload_path.write_text(
        json.dumps({"corner": ENGINEERING_ID, "record": record}, ensure_ascii=False),
        encoding="utf-8",
    )
    payload = load_payload(payload_path)
    assert payload["ok"] is True and payload["corner"] == ENGINEERING_ID
    assert payload["view"] == ENGINEERING_VIEW
    assert payload["mapSpec"] is None
    assert payload["isSynthetic"] is False
    assert payload["citationUrls"] == ["https://example.org/engineering/verified-material"]
    assert len(payload["frames"]) == 13

    fixture = load_corner_fixture(ENGINEERING_ID)
    fixture_entry = validate_record(fixture, ENGINEERING_ID)
    assert fixture_entry["corner"] == ENGINEERING_ID


def test_physics_produced_record_passes_the_same_contract_as_the_fixture():
    material = _material(
        url="https://example.org/physics/verified-material",
        excerpt="Verified excerpt about pressure, boiling, and thermodynamics.",
    )
    result = produce_record(
        PHYSICS_ID, env=_env(), agents=AGENTS, generation=1,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(PHYSICS_ID)),
        clock=lambda: 1000.0,
    )
    assert result.status == "ok" and result.record is not None
    record = dict(result.record)
    assert record["corner"] == PHYSICS_ID
    assert record["isSyntheticFixture"] is False
    topic = record["topic"]
    assert topic["topicId"] == f"{PHYSICS_ID}-mountain-boiling-point"
    assert topic["url"] == "https://example.org/physics/verified-material"
    assert topic["primarySources"] == ["https://example.org/physics/verified-material"]
    assert topic["citationKeepUrl"] is True
    assert topic["segmentLabels"] == ["fact", "analysis", "forecast"]
    assert topic["todaysQuestion"] == "項目 todaysQuestion"
    assert topic["formulaEntries"] == _formula_entries_payload()
    entry = validate_record(record, PHYSICS_ID)
    assert entry["corner"] == PHYSICS_ID and entry["totalFrames"] == 9

    fixture = load_corner_fixture(PHYSICS_ID)
    fixture_entry = validate_record(fixture, PHYSICS_ID)
    assert fixture_entry["corner"] == PHYSICS_ID


def test_physics_draft_prompt_declares_the_bounded_formula_entry_schema():
    prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        prompts.append((label, prompt_text))
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload(PHYSICS_ID)))

    result = produce_record(
        PHYSICS_ID, env=_env(), agents=AGENTS,
        collector=_collector(_bundle()), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    draft_prompt = dict(prompts)["CORNER:new-corner-draft"]
    for required in (
        "formulaEntries is an array of 1 to 4 objects",
        "formula, whatItExplains, symbolDefinitions, units, validityRange, numericExample, plainRestatement, diagramReference",
        "plain ASCII notation",
    ):
        assert required in draft_prompt


def test_physics_formula_entries_reject_a_missing_contract_key_as_wrong_type():
    invalid_entry = dict(_formula_entries_payload()[0])
    invalid_entry.pop("units")
    invalid = json.dumps(
        {**_generation_payload(PHYSICS_ID), "formulaEntries": [invalid_entry]},
        ensure_ascii=False,
    )

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        if label == "CORNER:new-corner-draft":
            assert validator(invalid) is False
            return DispatchResult(returncode=0, output=invalid)
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        PHYSICS_ID, env=_env(), agents=AGENTS,
        collector=_collector(_bundle()), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.reason == "wrong_type"


@pytest.mark.parametrize(("corner_id", "view_name", "first_theme"), ADDITIONAL_CORNERS)
def test_additional_production_catalog_rows_are_inside_kenbun(corner_id, view_name, first_theme):
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    row = next(c for c in load_catalog(g) if c.id == "kenbun")
    assert view_name in row.games
    assert list_theme_candidates(corner_id)[0]["id"] == first_theme


@pytest.mark.parametrize(("corner_id", "view_name", "first_theme"), ADDITIONAL_CORNERS)
def test_additional_theme_candidates_and_adapter_gate(corner_id, view_name, first_theme, tmp_path, monkeypatch):
    candidates = list_theme_candidates(corner_id)
    ids = [c["id"] for c in candidates]
    assert len(candidates) >= 5
    assert len(set(ids)) == len(ids)
    assert first_theme in ids
    theme = select_theme(first_theme, corner_id)
    assert theme["id"] == first_theme and theme["title"].strip()
    assert pick_theme_id(corner_id, generation=1) == ids[0]
    assert pick_theme_id(corner_id, generation=len(ids) + 1) == ids[0]

    g = _global(tmp_path)
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    corner = Corner(corner_id, "newcorner", view_name, duration_minutes=4, audio_enabled=False)
    adapter = NewCornerAdapter(g, corner)
    assert adapter.manager.corner_id == corner_id
    assert adapter.manager.view_name == view_name
    assert adapter.manager.duration_minutes == 4
    assert adapter.manager.eligible() is False
    monkeypatch.setenv(ENABLE_ENV, "1")
    assert adapter.manager.eligible() is False


@pytest.mark.parametrize(("corner_id", "view_name", "first_theme"), ADDITIONAL_CORNERS)
def test_additional_produced_records_pass_the_runtime_contract(corner_id, view_name, first_theme):
    material = _material(
        url=f"https://example.org/{corner_id}/verified-material",
        excerpt=f"Verified primary-material excerpt for {corner_id}.",
    )
    result = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=1,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(corner_id)),
        clock=lambda: 1000.0,
    )
    assert result.status == "ok" and result.record is not None
    record = dict(result.record)
    assert record["corner"] == corner_id
    assert record["isSyntheticFixture"] is False
    topic = record["topic"]
    assert topic["topicId"] == f"{corner_id}-{first_theme}"
    assert topic["primarySources"] == [f"https://example.org/{corner_id}/verified-material"]
    assert topic["citationKeepUrl"] is True
    entry = validate_record(record, corner_id)
    assert entry["corner"] == corner_id and entry["totalFrames"] >= 3
    assert entry["citationUrls"] == [f"https://example.org/{corner_id}/verified-material"]

    fixture_entry = validate_record(load_corner_fixture(corner_id), corner_id)
    assert fixture_entry["corner"] == corner_id


def test_world_history_production_keys_and_overlay_sections_are_explicit():
    keys = generated_keys(WORLD_HISTORY_ID)
    for required in (
        "currentQuestion", "era", "region", "mapFocus",
        "thirtySecondSummary", "directPrehistory",
        "deeperCauses", "turningPoints", "multipleRegionPerspectives",
        "lastingImpact", "timeline", "limitations", "uncertainty",
    ):
        assert required in keys
    assert not {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"} & set(keys)
    for deterministic in (
        "title", "topicId", "mapHandling", "labelsPolicy", "segmentLabels",
        "primarySources", "sourcePriority", "citationKeepUrl", "url",
        "materialContract",
    ):
        assert deterministic not in keys

    overlay = validate_record(load_corner_fixture(WORLD_HISTORY_ID), WORLD_HISTORY_ID)
    assert overlay["corner"] == WORLD_HISTORY_ID
    assert overlay["totalFrames"] == 12


def test_geography_theme_generation_uses_the_corner_generation_lane():
    assert THEME_LABEL == "CORNER:new-corner-theme"
    assert label_lane(THEME_LABEL) == "corner"


def test_dynamic_theme_generation_feeds_search_queries_and_history(tmp_path):
    labels = []
    collected = []

    def collect(queries, *, env, timeout_sec, max_sources, **kwargs):
        collected.append(tuple(queries))
        return _bundle()

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            assert '"recentThemes":[]' in prompt_text.replace(" ", "")
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=collect, generator=generate, clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "ok" and result.record is not None
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-draft"]
    assert collected == [tuple(_theme_payload()["searchQueries"])]
    assert result.record["topic"]["topicId"] == f"{CORNER_ID}-malacca-chokepoint-logistics"
    history = json.loads((tmp_path / "geography_world_theme_history.json").read_text())
    assert history == [{"id": "malacca-chokepoint-logistics",
                        "title": "マラッカ海峡と物流の要衝"}]


def test_dynamic_theme_history_is_not_written_for_a_failed_draft(tmp_path):
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output={}), clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "invalid_output"
    assert result.phase == "draft"
    assert not (tmp_path / "geography_world_theme_history.json").exists()


def test_dynamic_theme_retries_a_duplicate_once(tmp_path):
    duplicate = _theme_payload(id="panama-canal-corridor", title="パナマ運河と両洋の結節")
    (tmp_path / "geography_world_theme_history.json").write_text(
        json.dumps([{"id": duplicate["id"], "title": duplicate["title"]}], ensure_ascii=False),
        encoding="utf-8",
    )
    theme_outputs = iter((duplicate, _theme_payload()))
    labels = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            assert "panama-canal-corridor" in prompt_text
            assert "パナマ運河と両洋の結節" in prompt_text
            return DispatchResult(returncode=0, output=json.dumps(next(theme_outputs)))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "ok"
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-theme",
                      "CORNER:new-corner-draft"]
    history = json.loads((tmp_path / "geography_world_theme_history.json").read_text())
    assert history[-1] == {"id": "malacca-chokepoint-logistics",
                           "title": "マラッカ海峡と物流の要衝"}


def test_dynamic_theme_fails_closed_when_the_retry_is_still_duplicate(tmp_path):
    duplicate = _theme_payload()
    (tmp_path / "geography_world_theme_history.json").write_text(
        json.dumps([{"id": duplicate["id"], "title": "別タイトル"}], ensure_ascii=False),
        encoding="utf-8",
    )
    labels = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(duplicate))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "invalid_output"
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-theme"]


@pytest.mark.parametrize("raw_theme", (
    "not json",
    json.dumps(_theme_payload(description="地図は https://bad.example を見る。")),
    json.dumps(_theme_payload(searchQueries=["Malacca https://bad.example"])),
))
def test_dynamic_theme_rejects_invalid_json_and_urls(raw_theme, tmp_path):
    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=raw_theme)
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "invalid_output"


def test_dynamic_theme_history_is_trimmed_to_thirty_entries(tmp_path):
    rows = [{"id": f"old-theme-{index}", "title": f"古いテーマ{index}"}
            for index in range(30)]
    (tmp_path / "geography_world_theme_history.json").write_text(
        json.dumps(rows, ensure_ascii=False), encoding="utf-8")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(), clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "ok"
    history = json.loads((tmp_path / "geography_world_theme_history.json").read_text())
    assert len(history) == 30
    assert {"id": "old-theme-0", "title": "古いテーマ0"} not in history
    assert history[0] == {"id": "old-theme-1", "title": "古いテーマ1"}
    assert history[-1] == {"id": "malacca-chokepoint-logistics",
                           "title": "マラッカ海峡と物流の要衝"}


def test_explicit_geography_theme_id_keeps_the_fixed_selection_path(tmp_path):
    labels = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    fixed = list_theme_candidates(CORNER_ID)[0]["id"]
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS, theme_id=fixed,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
        state_dir=tmp_path,
    )

    assert result.status == "ok"
    assert result.record["topic"]["topicId"] == f"{CORNER_ID}-{fixed}"
    assert labels == ["CORNER:new-corner-draft"]
    assert not (tmp_path / "geography_world_theme_history.json").exists()




def test_geography_generation_prompt_defines_the_map_spec_schema():
    prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        prompts.append(prompt_text)
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert len(prompts) == 1
    for required in (
        "mapSpec", "center is [lat,lon]", "bbox is [minLon,minLat,maxLon,maxLat]",
        "at most 8 objects", "at most 5 objects", "at most 4 objects",
        "radiusKm", "latitude is within +/-90", "longitude within +/-180",
    ):
        assert required in prompts[0]
    for retired in ("oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"):
        assert retired not in prompts[0]


def test_generation_prompt_states_exact_text_and_array_limits():
    prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        prompts.append(prompt_text)
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert len(prompts) == 1
    for required in (
        "at most 1600 characters",
        "array of 1 to 6 unique non-empty strings",
        "each at most 200 characters",
        "Never return an empty or whitespace-only value or a control character.",
    ):
        assert required in prompts[0]


def test_generation_schema_validators_are_passed_to_the_direct_chain():
    validators = {}

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        validators[label] = validator
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert callable(validators["CORNER:new-corner-theme"])
    assert validators["CORNER:new-corner-theme"]("not json") is False
    assert validators["CORNER:new-corner-theme"](json.dumps(_theme_payload())) is True
    assert callable(validators["CORNER:new-corner-draft"])
    assert validators["CORNER:new-corner-draft"]("not json") is False
    assert validators["CORNER:new-corner-draft"](json.dumps(_generation_payload())) is True


def test_validator_rejection_is_reported_as_invalid_output():
    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        assert label == "CORNER:new-corner-draft"
        assert validator("not json") is False
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.phase == "draft"


def test_schema_failure_gets_one_bounded_repair_with_verified_material():
    invalid = json.dumps({**_generation_payload(), "unexpected": "schema noise"})
    labels = []
    repair_prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        if label == "CORNER:new-corner-draft":
            assert validator(invalid) is False
            return DispatchResult(returncode=1, output="")
        assert label == REPAIR_LABEL
        repair_prompts.append(prompt_text)
        output = json.dumps(_generation_payload(), ensure_ascii=False)
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-draft", REPAIR_LABEL]
    assert len(repair_prompts) == 1
    assert "invalidDraft" in repair_prompts[0]
    assert "unexpected" in repair_prompts[0]
    assert "Verified excerpt about Singapore" in repair_prompts[0]
    assert "exactly these keys" in repair_prompts[0]
    assert "extra_keys" in repair_prompts[0]


def test_draft_prompt_requires_compact_array_items_and_uncertainty_fallback():
    prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        prompts.append((label, prompt_text))
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    draft_prompt = dict(prompts)["CORNER:new-corner-draft"]
    for required in (
        "Use an array only for naturally list-valued keys",
        "short atomic labels or phrases rather than explanatory sentences",
        "one short explicit Japanese uncertainty statement instead of padding",
    ):
        assert required in draft_prompt


def test_repair_prompt_explains_json_parse_error_without_model_text():
    invalid = '{"region": "壊れたJSON",'
    repair_prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        if label == "CORNER:new-corner-draft":
            assert validator(invalid) is False
            return DispatchResult(returncode=0, output=invalid)
        assert label == REPAIR_LABEL
        repair_prompts.append(prompt_text)
        output = json.dumps(_generation_payload(), ensure_ascii=False)
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert len(repair_prompts) == 1
    for required in (
        "json_parse_error",
        "complete syntactically valid JSON object",
        "Escape quotes, backslashes, and control characters",
    ):
        assert required in repair_prompts[0]


def test_repair_prompt_explains_invalid_text_limits():
    invalid = json.dumps({**_generation_payload(), "region": ""}, ensure_ascii=False)
    repair_prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        if label == "CORNER:new-corner-draft":
            assert validator(invalid) is False
            return DispatchResult(returncode=1, output="")
        assert label == REPAIR_LABEL
        repair_prompts.append(prompt_text)
        output = json.dumps(_generation_payload(), ensure_ascii=False)
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert len(repair_prompts) == 1
    for required in (
        "invalid_text",
        "Every string must be non-empty and at most 1600 characters",
        "every array item must be a non-empty string of at most 200 characters",
        "remove control characters",
    ):
        assert required in repair_prompts[0]


def test_generated_text_normalizes_control_characters():
    payload = {**_generation_payload(), "region": "確認\x01します"}

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload), clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert result.record["topic"]["region"] == "確認 します"


def test_generated_array_drops_empty_items_but_keeps_content():
    payload = {**_generation_payload(), "transportRoutes": ["海路", "", "  "]}

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload), clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert result.record["topic"]["transportRoutes"] == ["海路"]


@pytest.mark.parametrize("field,value", (
    ("region", ""),
))
def test_invalid_text_is_reported_without_spending_extra_repairs(field, value):
    invalid = json.dumps({**_generation_payload(), field: value}, ensure_ascii=False)
    labels = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        assert validator(invalid) is False
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.phase == "draft"
    assert result.reason == "invalid_text"
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-draft", REPAIR_LABEL]


def test_overlong_string_is_cut_at_a_sentence_boundary_instead_of_failing():
    # docich#7781: production models cannot reliably hit exact length budgets,
    # so length overflow is clamped deterministically rather than rejecting
    # the whole draft and killing the corner.
    long_text = "あ" * 1500 + "。" + "い" * 500
    payload = {**_generation_payload(), "region": long_text}

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload), clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert result.record["topic"]["region"] == "あ" * 1500 + "。"


def test_overlong_string_without_a_boundary_is_hard_cut():
    payload = {**_generation_payload(), "region": "あ" * 1601}

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload), clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert result.record["topic"]["region"] == "あ" * 1600


def test_overlong_array_item_is_clamped_not_dropped():
    payload = {**_generation_payload(), "transportRoutes": ["う" * 100 + "。" + "え" * 150]}

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload), clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert result.record["topic"]["transportRoutes"] == ["う" * 100 + "。"]


def test_invalid_reason_uses_the_same_length_repair_as_validation():
    invalid_payload = {
        **_generation_payload(),
        "region": "あ" * 1601,
        "transportRoutes": [],
    }
    invalid = json.dumps(invalid_payload, ensure_ascii=False)

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        assert validator(invalid) is False
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.reason == "invalid_items"


def test_a_url_beyond_the_truncation_budget_is_still_rejected():
    long_text = "あ" * 1500 + "。詳しくは https://example.com を見よ" + "い" * 200
    invalid = json.dumps({**_generation_payload(), "region": long_text}, ensure_ascii=False)

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        assert validator(invalid) is False
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.reason == "unsafe_url"


@pytest.mark.parametrize("field,value", (
    ("region", "詳しくは HTTPS://example.com を見よ"),
    ("transportRoutes", ["詳しくは HttP://example.com を見よ"]),
))
def test_generated_urls_are_rejected_case_insensitively(field, value):
    invalid = json.dumps({**_generation_payload(), field: value}, ensure_ascii=False)

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        assert validator(invalid) is False
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.reason == "unsafe_url"


def test_nested_array_objects_are_reported_as_wrong_type_with_shape_hint():
    invalid = json.dumps(
        {**_generation_payload(), "transportRoutes": [{"label": "海路"}]},
        ensure_ascii=False,
    )
    repair_prompts = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        if label == "CORNER:new-corner-draft":
            assert validator(invalid) is False
            return DispatchResult(returncode=1, output="")
        assert label == REPAIR_LABEL
        repair_prompts.append(prompt_text)
        output = json.dumps(_generation_payload(), ensure_ascii=False)
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert len(repair_prompts) == 1
    assert "wrong_type" in repair_prompts[0]
    assert "Every value must be a string or an array of strings" in repair_prompts[0]


def test_valid_initial_schema_does_not_spend_a_repair_call():
    labels = []

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        output = json.dumps(_generation_payload(), ensure_ascii=False)
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-draft"]


def test_theme_validator_rejection_is_reported_in_the_theme_phase():
    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        assert label == "CORNER:new-corner-theme"
        assert validator("not json") is False
        return DispatchResult(returncode=1, output="")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.phase == "theme"


def test_single_markdown_json_fence_is_accepted_without_relaxing_the_schema():
    def fenced(payload):
        return "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            output = fenced(_theme_payload())
        else:
            output = fenced(_generation_payload())
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"


def test_json_embedded_in_short_commentary_is_accepted_without_relaxing_the_schema():
    def wrapped(payload):
        return "Result:\n" + json.dumps(payload, ensure_ascii=False) + "\nEnd"

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        if label == "CORNER:new-corner-theme":
            output = wrapped(_theme_payload())
        else:
            output = wrapped(_generation_payload())
        assert validator(output) is True
        return DispatchResult(returncode=0, output=output)

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generate, clock=lambda: 1000.0,
    )

    assert result.status == "ok"


def test_japanese_json_content_is_not_discarded_as_a_cli_work_note():
    payload = {
        **_generation_payload(),
        "region": "確認します。この地域は海峡と港の関係を示します。",
    }

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload), clock=lambda: 1000.0,
    )

    assert result.status == "ok"


def test_produce_record_rejects_bad_model_output():
    for output in (
        "not json",
        json.dumps({"region": "only-one-key"}),
        json.dumps({**_generation_payload(), "mapFocus": "see https://leak.example/x"}),
        json.dumps({**_generation_payload(), "mapSpec": {
            **_generation_payload()["mapSpec"], "center": [91.0, 103.8],
        }}),
        json.dumps({**_generation_payload(), "mapSpec": {
            **_generation_payload()["mapSpec"],
            "markers": [
                {"label": f"extra{index}", "lat": 1.0, "lon": 103.0, "kind": "city"}
                for index in range(9)
            ],
        }}),
        json.dumps({**_generation_payload(), "extra": "unexpected"}),
    ):
        result = produce_record(
            CORNER_ID, env=_env(), agents=AGENTS,
            collector=_collector(), generator=_generator(output=output),
            clock=lambda: 1000.0,
        )
        assert result.status in {"invalid_output", "invalid_record"}, output[:40]




def test_invalid_output_reports_only_a_fixed_structural_reason():
    payload = _generation_payload()
    payload.pop("region")

    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=_generator(output=payload),
        clock=lambda: 1000.0,
    )

    assert result.status == "invalid_output"
    assert result.phase == "draft"
    assert result.reason == "missing_keys"


def test_produce_record_rejects_failed_generation():
    def generator(_g, **kwargs):
        return DispatchResult(returncode=1, output="")
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(), generator=generator, clock=lambda: 1000.0,
    )
    assert result.status == "generation_failed"


# --- view: payload re-derivation and fail-closed serving ---------------------


def _produced_record():
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS, generation=1,
        collector=_collector(), generator=_generator(), clock=lambda: 1000.0,
    )
    assert result.ok
    return dict(result.record)


def _stored_body(record=None):
    return json.dumps(
        {"corner": CORNER_ID, "record": record if record is not None else _produced_record()},
        ensure_ascii=False,
    ).encode("utf-8")


def test_view_payload_rederives_frames_from_a_produced_record(tmp_path):
    path = tmp_path / "record.json"
    path.write_bytes(_stored_body())
    payload = load_payload(path)
    assert payload["ok"] is True and payload["corner"] == CORNER_ID
    assert payload["isSynthetic"] is False
    assert payload["view"] == VIEW_NAME
    assert payload["frames"][0]["kind"] == "start"
    assert payload["frames"][0]["key"] == "start"
    assert payload["frames"][1]["key"] == "mapFocus"
    assert payload["frames"][-1]["kind"] == "end"
    assert payload["mapSpec"]["bbox"] == [100.0, -4.0, 108.0, 6.0]
    assert len(payload["mapSpec"]["markers"]) <= 8
    assert payload["citationUrls"] == ["https://geo.example/verified/singapore"]
    assert payload["statusEntry"]["totalFrames"] == len(payload["frames"])
    assert payload["pageSeconds"] == 12


def test_view_payload_accepts_the_synthetic_fixture_with_the_same_contract(tmp_path):
    fixture = load_corner_fixture(CORNER_ID)
    path = tmp_path / "record.json"
    path.write_bytes(_stored_body(record=fixture))
    payload = load_payload(path)
    assert payload["ok"] is True and payload["isSynthetic"] is True
    assert payload["frames"][0]["kind"] == "start"


def test_view_payload_fails_closed_on_missing_unreadable_or_tampered(tmp_path):
    with pytest.raises(NewCornerViewError, match="missing"):
        load_payload(tmp_path / "absent.json")
    path = tmp_path / "broken.json"
    path.write_bytes(b"{ not json")
    with pytest.raises(NewCornerViewError, match="unreadable"):
        load_payload(path)
    tampered = json.loads(_stored_body())
    tampered["record"]["topic"]["mapFocus"] = ""
    path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(NewCornerViewError):
        load_payload(path)
    path.write_text(json.dumps({"corner": "other", "record": {}}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(NewCornerViewError):
        load_payload(path)


@pytest.fixture
def served(tmp_path):
    path = tmp_path / "record.json"
    path.write_bytes(_stored_body())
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
    _, port, lease = served
    status, body = _get(port, "/api/new-corner")
    assert status == 200
    data = json.loads(body)
    assert data["ok"] is True and data["corner"] == CORNER_ID
    assert data["mapSpec"]["center"] == [1.2644, 103.8203]
    assert data["frames"][1]["key"] == "mapFocus"
    assert data["runtime_id"] == "g4-view" and data["generation"] == 4
    assert data["lease_id"] == lease
    status, body = _get(port, "/broadcast")
    assert status == 200 and 'lang="ja"' in body


def test_view_serves_the_offline_basemap_and_map_markup(served):
    _, port, _ = served
    status, body = _get(port, "/api/new-corner-basemap")
    assert status == 200
    basemap = json.loads(body)
    assert basemap["schema"] == "docich-world-basemap/v1"
    assert "Natural Earth" in basemap["attribution"]
    assert basemap["polygons"]
    status, html = _get(port, "/broadcast")
    assert status == 200
    for required in (
        'id="map-panel"', 'id="map-canvas"', 'id="map-legend"',
        "/api/new-corner-basemap", "focusSets", "drawMap",
    ):
        assert required in html
    assert "tile.openstreetmap" not in html
    assert "unpkg.com" not in html and "cdn.jsdelivr" not in html


def test_view_retries_initial_load_until_first_verified_payload(served):
    _, port, _ = served
    status, html = _get(port, "/broadcast")
    assert status == 200
    assert "async function boot()" in html
    assert "if(await load()){schedule();return;}" in html
    assert "setTimeout(boot,2000);" in html
    assert "load().then(schedule);" not in html


def test_view_active_sync_loss_resumes_verified_frame_rotation_after_grace():
    """A lost active-frame poller must not freeze the corner forever.

    Once narration sync was acquired, one loopback failure may keep the current
    frame.  If sync stays unavailable for more than five seconds, the already
    verified fixed frames resume local rotation; a later successful poll must
    re-acquire the authoritative active frame.
    """
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    import docich.new_corner_view as corner_view
    script = re.search(r"<script>(.*?)</script>", corner_view.HTML, re.S)
    assert script is not None
    runner = ROOT / "tests" / "fixtures" / "new_corner_view" / "sync_contract.js"
    result = subprocess.run(
        [node, str(runner)], input=json.dumps({"script": script.group(1)}),
        text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_view_api_exposes_a_valid_manager_active_frame(tmp_path):
    path = tmp_path / "record.json"
    path.write_bytes(_stored_body())
    payload = load_payload(path)
    active_file = tmp_path / ACTIVE_FRAME_FILENAME
    active_file.write_text(json.dumps({
        "schema_version": 1,
        "active_frame_index": 1,
        "speaking": True,
        "updated_at": time.time(),
    }), encoding="utf-8")
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        handler_for(payload, "g4-view", generation=4, lease_id=str(uuid.uuid4()),
                    active_frame_file=active_file),
    )
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        status, body = _get(server.server_port, "/api/new-corner")
        data = json.loads(body)
        assert status == 200
        assert data["activeFrame"]["index"] == 1
        assert data["activeFrame"]["speaking"] is True
        assert abs(data["activeFrame"]["updatedAt"] - time.time()) < 5.0

        active_file.write_text(json.dumps({"active_frame_index": len(payload["frames"])}), encoding="utf-8")
        status, body = _get(server.server_port, "/api/new-corner")
        data = json.loads(body)
        assert status == 200 and "activeFrame" not in data

        active_file.write_text(json.dumps({
            "schema_version": 1,
            "active_frame_index": 1,
            "speaking": True,
            "updated_at": time.time() - 11.0,
        }), encoding="utf-8")
        status, body = _get(server.server_port, "/api/new-corner")
        data = json.loads(body)
        assert status == 200 and "activeFrame" not in data
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_read_active_frame_requires_a_finite_recent_timestamp(tmp_path):
    path = tmp_path / ACTIVE_FRAME_FILENAME

    def write(updated_at):
        path.write_text(json.dumps({
            "schema_version": 1,
            "active_frame_index": 1,
            "speaking": True,
            "updated_at": updated_at,
        }), encoding="utf-8")

    write(95.0)
    assert read_active_frame(path, 3, clock=lambda: 100.0) == {
        "index": 1, "speaking": True, "updatedAt": 95.0,
    }
    # The manager refreshes the pointer every second while alive.  Stale,
    # future, absent, boolean and nonfinite/overflowing values are all treated
    # as no authoritative active frame rather than pinning the view forever.
    for updated_at in (89.999, 100.001, None, True, 10**1000):
        write(updated_at)
        assert read_active_frame(path, 3, clock=lambda: 100.0) is None
    path.write_text(json.dumps({
        "schema_version": 1,
        "active_frame_index": 1,
        "speaking": True,
    }), encoding="utf-8")
    assert read_active_frame(path, 3, clock=lambda: 100.0) is None
    # Exponent overflow is a nonfinite float even though it is not one of
    # JSON's nonstandard Infinity/NaN literals rejected during parsing.
    path.write_text(
        '{"schema_version":1,"active_frame_index":1,"speaking":true,"updated_at":1e999}',
        encoding="utf-8",
    )
    assert read_active_frame(path, 3, clock=lambda: 100.0) is None


def test_view_rejects_unknown_paths_and_non_loopback_hosts(served):
    _, port, _ = served
    assert _get(port, "/api/other")[0] == 404
    assert _get(port, "/api/new-corner", host="evil.example:1")[0] == 403


def test_view_responses_keep_the_strict_offline_csp(served):
    _, port, _ = served
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/broadcast")
        response = connection.getresponse()
        response.read()
        csp = response.getheader("Content-Security-Policy")
    finally:
        connection.close()
    assert csp == (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    )


def test_view_identity_helpers_and_handler_bounds():
    assert view_name_for(CORNER_ID) == VIEW_NAME
    assert port_for(CORNER_ID) == 8811
    assert view_name_for(INTERNATIONAL_ID) == INTERNATIONAL_VIEW
    assert port_for(INTERNATIONAL_ID) == 8812
    assert view_name_for(ENGINEERING_ID) == ENGINEERING_VIEW
    assert port_for(ENGINEERING_ID) == 8814
    assert view_name_for(ENGLISH_ID) == ENGLISH_VIEW
    assert port_for(ENGLISH_ID) == 8815
    assert view_name_for(PHYSICS_ID) == PHYSICS_VIEW
    assert port_for(PHYSICS_ID) == 8816
    for corner_id, view_name, port in (
        (ARCHITECTURE_ID, "architecture-view", 8817),
        (ELECTRONICS_ID, "electronics-view", 8818),
        (INFORMATION_ENGINEERING_ID, "information_engineering-view", 8819),
        (MEGA_INFRASTRUCTURE_ID, "mega-infrastructure-view", 8820),
        (WORLD_HISTORY_ID, WORLD_HISTORY_VIEW, 8821),
    ):
        assert view_name_for(corner_id) == view_name
        assert port_for(corner_id) == port
    with pytest.raises(NewCornerViewError, match="runtime id"):
        handler_for({}, "../etc/passwd")
    with pytest.raises(NewCornerViewError, match="generation"):
        handler_for({}, "g4-view", generation=0)
    with pytest.raises(NewCornerViewError, match="lease"):
        handler_for({}, "g4-view", generation=4, lease_id="not-a-uuid")


# --- program adapter ----------------------------------------------------------


def _spec(tmp_path, *, generation=4, runtime_id="g4-a1b2c3d4"):
    names = runtime_names(generation)
    return RuntimeSpec(
        game=VIEW_NAME, adapter="program", generation=generation,
        runtime_id=runtime_id, lease_id=str(uuid.uuid4()),
        runtime_dir=tmp_path / "run" / "runtimes" / runtime_id,
        game_window=names.game_window, agent_window=names.agent_window,
        adapter_session=names.adapter_session,
    )


def test_static_corner_passes_wikipedia_opt_in_but_politics_does_not():
    captured = {}

    def collect(queries, *, env, timeout_sec, max_sources, allow_wikipedia=False):
        captured.setdefault("allow_wikipedia", []).append(allow_wikipedia)
        return _bundle()

    for corner in (CORNER_ID, INTERNATIONAL_ID):
        result = produce_record(
            corner, env=_env(), agents=AGENTS,
            collector=collect, generator=_generator(output=_generation_payload(corner)),
            clock=lambda: 1000.0,
        )
        assert result.status == "ok"
    assert captured["allow_wikipedia"] == [True, False]


def test_material_backend_provenance_is_projected_to_production_result():
    bundle = _bundle()
    bundle = VerifiedWebBundle(
        bundle.status, bundle.items, bundle.queries_used, bundle.failure_reason,
        search_backends=("wikipedia",),
        search_fallback_reasons=("search_rate_limited",),
        search_attempted_backends=("exa", "wikipedia"),
    )
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(bundle), generator=_generator(), clock=lambda: 1000.0,
    )
    assert result.status == "ok"
    assert result.search_backends == ("wikipedia",)
    assert result.search_fallback_reasons == ("search_rate_limited",)
    assert result.search_attempted_backends == ("exa", "wikipedia")


def _program_adapter(tmp_path, *, generation=4, config_text='[new_corner]\ndraft_agents="openrouter-api:openai/gpt-4.1-nano"\n'):
    from types import SimpleNamespace

    (tmp_path / "docich.toml").write_text(config_text, encoding="utf-8")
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
    return NewCornerProgramViewAdapter(g, _spec(tmp_path, generation=generation))


def _viewer_arg(command, flag):
    return command[command.index(flag) + 1]


def test_kenbun_topic_viewer_owns_the_full_broadcast_frame(tmp_path, monkeypatch):
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    base = _program_adapter(tmp_path)
    base.g.display.viewport_x = 0
    base.g.display.viewport_y = 90
    base.g.display.viewport_width = 960
    base.g.display.viewport_height = 540
    adapter = make_coordinator_adapter(base.g, _spec(tmp_path, generation=5))

    viewer = adapter._viewer_command()

    assert (_viewer_arg(viewer, "--x"), _viewer_arg(viewer, "--y")) == ("0", "0")
    assert (_viewer_arg(viewer, "--width"), _viewer_arg(viewer, "--height")) == ("1280", "720")
    assert "--window-size=1280,720" in viewer
    assert f"--app=http://127.0.0.1:{port_for(CORNER_ID)}/broadcast" in viewer


def test_kenbun_topic_viewer_falls_back_to_viewport_without_display_size(tmp_path, monkeypatch):
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    base = _program_adapter(tmp_path)
    base.g.display.width = 0
    base.g.display.height = 0
    base.g.display.viewport_x = 0
    base.g.display.viewport_y = 90
    base.g.display.viewport_width = 960
    base.g.display.viewport_height = 540
    adapter = make_coordinator_adapter(base.g, _spec(tmp_path, generation=5))

    viewer = adapter._viewer_command()

    assert (_viewer_arg(viewer, "--x"), _viewer_arg(viewer, "--y")) == ("0", "90")
    assert (_viewer_arg(viewer, "--width"), _viewer_arg(viewer, "--height")) == ("960", "540")
    assert "--window-size=960,540" in viewer


def test_default_new_corner_view_keeps_the_game_viewport(tmp_path, monkeypatch):
    from docich.adapters import program

    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    adapter = _program_adapter(tmp_path)
    adapter.g.display.viewport_x = 0
    adapter.g.display.viewport_y = 90
    adapter.g.display.viewport_width = 960
    adapter.g.display.viewport_height = 540

    viewer = adapter._viewer_command()

    assert (_viewer_arg(viewer, "--x"), _viewer_arg(viewer, "--y")) == ("0", "90")
    assert (_viewer_arg(viewer, "--width"), _viewer_arg(viewer, "--height")) == ("960", "540")
    assert "--window-size=960,540" in viewer


def test_program_adapter_declares_bounded_generation_preflight_outside_lock():
    assert NewCornerProgramViewAdapter.preflight_timeout_s == 120.0
    assert NewCornerProgramViewAdapter.preflight_outside_lock is True


def test_program_adapter_requires_draft_agents_config(tmp_path):
    adapter = _program_adapter(tmp_path, config_text="")
    with pytest.raises(AdapterError, match="draft agents"):
        adapter.build_session_payload()
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert evidence["schema_version"] == 2
    assert entry["status"] == "draft_agents_missing"
    assert entry["stage"] == "config"
    assert entry["corner"] == CORNER_ID
    assert entry["game"] == VIEW_NAME


def test_program_adapter_scopes_real_ai_consent_to_newcorner_preflight(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program

    captured = {}

    def fake_produce(*_args, **kwargs):
        captured["env"] = kwargs["env"]
        return type("R", (), {"ok": True, "record": _produced_record(), "status": "ok"})()

    monkeypatch.setenv(ENABLE_ENV, "1")
    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    monkeypatch.setattr(new_corner_program, "produce_record", fake_produce)

    adapter = _program_adapter(tmp_path, generation=1)
    assert adapter.build_session_payload()["corner"] == CORNER_ID
    assert captured["env"]["DOCICH_ALLOW_REAL_AI"] == "1"
    assert "DOCICH_ALLOW_REAL_AI" not in os.environ


def test_program_adapter_preserves_arxiv_search_provenance_in_prepare_evidence(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program
    from docich.new_corner_production import ProductionResult

    monkeypatch.setenv(ENABLE_ENV, "1")
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(
        new_corner_program, "produce_record",
        lambda *a, **k: ProductionResult(
            "ok", record=_produced_record(),
            search_backends=("arxiv",),
            search_attempted_backends=("exa", "arxiv"),
        ),
    )
    adapter = _program_adapter(tmp_path, generation=1)
    assert adapter.build_session_payload()["corner"] == CORNER_ID
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["search_backends"] == ["arxiv"]
    assert entry["search_attempted_backends"] == ["exa", "arxiv"]


def test_program_adapter_preserves_an_explicit_real_ai_denial(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program

    captured = {}

    def fake_produce(*_args, **kwargs):
        captured["env"] = kwargs["env"]
        return type("R", (), {"ok": True, "record": _produced_record(), "status": "ok"})()

    monkeypatch.setenv(ENABLE_ENV, "1")
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "0")
    monkeypatch.setattr(new_corner_program, "produce_record", fake_produce)

    adapter = _program_adapter(tmp_path, generation=1)
    assert adapter.build_session_payload()["corner"] == CORNER_ID
    assert captured["env"]["DOCICH_ALLOW_REAL_AI"] == "0"


def test_program_adapter_writes_a_payload_the_view_can_reload(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program

    monkeypatch.setenv(ENABLE_ENV, "1")
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(
        new_corner_program, "produce_record",
        lambda *a, **k: type("R", (), {"ok": True, "record": _produced_record(), "status": "ok"})(),
    )
    adapter = _program_adapter(tmp_path, generation=1)
    payload = adapter.write_session_payload()
    assert payload["corner"] == CORNER_ID
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["status"] == "ok"
    assert entry["stage"] == "production"
    assert entry["generation"] == 1
    loaded = load_payload(adapter.payload_path)
    assert loaded["ok"] is True and loaded["corner"] == CORNER_ID
    runtime_state = json.loads(adapter.runtime_state_path.read_text(encoding="utf-8"))
    assert runtime_state == {
        "game": VIEW_NAME,
        "runtime_id": adapter.spec.runtime_id,
        "generation": adapter.spec.generation,
        "lease_id": adapter.spec.lease_id,
        "corner": CORNER_ID,
        "status": "prepared",
    }

    config = new_corner_view_game_config(CORNER_ID)
    assert config.name == VIEW_NAME and config.adapter == "program"
    assert config.agent.enabled is False


def test_program_adapter_fails_closed_when_production_fails(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program
    from docich.new_corner_production import ProductionResult

    monkeypatch.delenv(ENABLE_ENV, raising=False)
    monkeypatch.setattr(
        new_corner_program, "produce_record",
        lambda *a, **k: ProductionResult("disabled"),
    )
    adapter = _program_adapter(tmp_path)
    with pytest.raises(AdapterError, match="unavailable"):
        adapter.build_session_payload()
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["status"] == "disabled"
    assert entry["stage"] == "production"


def test_program_adapter_preserves_the_fixed_production_phase_in_prepare_evidence(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program
    from docich.new_corner_production import ProductionResult

    monkeypatch.setattr(
        new_corner_program, "produce_record",
        lambda *a, **k: ProductionResult("invalid_output", phase="draft", reason="missing_keys"),
    )
    adapter = _program_adapter(tmp_path)
    with pytest.raises(AdapterError, match="invalid_output"):
        adapter.build_session_payload()
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["status"] == "invalid_output"
    assert entry["stage"] == "draft"
    assert entry["reason"] == "missing_keys"


def test_program_adapter_preserves_material_failure_reason_in_prepare_evidence(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program
    from docich.new_corner_production import ProductionResult

    monkeypatch.setattr(
        new_corner_program, "produce_record",
        lambda *a, **k: ProductionResult(
            "material_unavailable", phase="material", reason="search_invalid_config"
        ),
    )
    adapter = _program_adapter(tmp_path)
    with pytest.raises(AdapterError, match="material_unavailable"):
        adapter.build_session_payload()
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["status"] == "material_unavailable"
    assert entry["stage"] == "material"
    assert entry["reason"] == "search_invalid_config"


def test_program_adapter_preserves_collector_failure_reason_in_prepare_evidence(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program
    from docich.new_corner_production import ProductionResult

    monkeypatch.setattr(
        new_corner_program, "produce_record",
        lambda *a, **k: ProductionResult(
            "material_unavailable", phase="material", reason="collector_io_error"
        ),
    )
    adapter = _program_adapter(tmp_path)
    with pytest.raises(AdapterError, match="material_unavailable"):
        adapter.build_session_payload()
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["status"] == "material_unavailable"
    assert entry["stage"] == "material"
    assert entry["reason"] == "collector_io_error"


def test_program_adapter_records_an_unexpected_production_exception(tmp_path, monkeypatch):
    from docich.adapters import new_corner_program

    def fail_unexpectedly(*_args, **_kwargs):
        raise RuntimeError("synthetic production crash")

    monkeypatch.setattr(new_corner_program, "produce_record", fail_unexpectedly)
    adapter = _program_adapter(tmp_path)
    with pytest.raises(RuntimeError, match="synthetic production crash"):
        adapter.build_session_payload()
    evidence = json.loads((tmp_path / "run" / PREPARE_STATE_FILENAME).read_text(encoding="utf-8"))
    entry = evidence["entries"][VIEW_NAME]
    assert entry["status"] == "unknown"
    assert entry["stage"] == "production"


# --- GameSwitch-integrated bounded lifecycle (lawsim/doushi contract) ---------


class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec, payload_body=None):
        self.spec = spec
        self.payload_body = payload_body
        self.name = "program" if spec.game == VIEW_NAME else "cli"
        self.requires_round_boundary = False
        self.request_round_boundary = None
        self.live = False

    def preflight(self, deadline, cancel):
        pass

    def materialize_runtime(self, deadline, cancel):
        self.live = True
        if self.spec.game == VIEW_NAME:
            self.spec.runtime_dir.mkdir(parents=True, exist_ok=True)
            body = self.payload_body if self.payload_body is not None else _stored_body()
            (self.spec.runtime_dir / "new_corner_record.json").write_bytes(body)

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
    def __init__(self, payload_body=None):
        self.adapters = {}
        self.payload_body = payload_body

    def __call__(self, spec):
        if spec.runtime_id not in self.adapters:
            self.adapters[spec.runtime_id] = FakeRuntimeAdapter(spec, self.payload_body)
        return self.adapters[spec.runtime_id]


def _setup(tmp_path, *, duration=1, payload_body=None):
    state = tmp_path / "run"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\nstate_dir="{state}"\n'
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n'
        f'corners=[{{id="{CORNER_ID}",adapter="newcorner",game="{VIEW_NAME}",'
        f'enabled=true,duration_minutes={duration},production_enabled=true}}]\n'
    )
    g = load_global(tmp_path, config)
    now = [time.time()]
    factory = FakeFactory(payload_body)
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


def _newcorner_adapter(g, corner, switch, now, sleep):
    adapter = NewCornerAdapter(g, corner)
    adapter.manager.coordinator = switch
    adapter.manager.clock = lambda: now[0]
    adapter.manager.sleep = sleep
    adapter.manager.poll_s = 1.0
    return adapter


def test_new_corner_failed_start_preserves_the_bounded_failure_code(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g, now, _factory, _store, _switch = _setup(tmp_path)

    class FailedCoordinator:
        def start(self, *_args, **_kwargs):
            return type("R", (), {"status": "failed", "error_code": ERROR_PREPARE_FAILED})()

        def switch(self, *_args, **_kwargs):
            return self.start()

    def sleep(seconds):
        now[0] += seconds

    adapter = _newcorner_adapter(g, _corner(), FailedCoordinator(), now, sleep)
    with pytest.raises(NewCornerError, match="start did not succeed"):
        adapter.manager.run_rotation(str(uuid.uuid4()))

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "failed"
    assert state["last_error_code"] == ERROR_PREPARE_FAILED
    assert state["start_failure_code"] == ERROR_PREPARE_FAILED


def test_new_corner_runs_a_bounded_slot_then_restores_the_previous_game(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    manager = CornerRotationManager(
        g,
        clock=lambda: now[0],
        sleep=sleep,
        seed="newcorner-test",
        adapter_factory=lambda gg, corner: _newcorner_adapter(gg, corner, switch, now, sleep),
    )

    result = manager.tick()

    assert result["status"] == "ready"
    state = json.loads((Path(g.state_dir) / "new_corner.json").read_text())
    assert state["status"] == "completed" and state["end_reason"] == "duration"
    assert state["game"] == VIEW_NAME and state["corner"] == CORNER_ID
    assert state["previous_runtime_identity"]["game"] == "robots"
    assert state["new_corner_runtime_identity"]["game"] == VIEW_NAME
    assert state["ends_at"] - state["started_at"] == 60
    assert "narration" not in state
    assert state["restored_runtime_identity"]["game"] == "robots"
    runtime_dir = Path(g.state_dir) / "runtimes" / state["new_corner_runtime_identity"]["runtime_id"]
    assert not (runtime_dir / ACTIVE_FRAME_FILENAME).exists()
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"


def test_new_corner_manual_stop_restores_before_the_duration_bound(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g, now, _factory, store, switch = _setup(tmp_path)
    calls = {"sleep": 0}

    def sleep(seconds):
        now[0] += seconds
        calls["sleep"] += 1
        if calls["sleep"] == 5:
            path = Path(g.state_dir) / STOP_REQUEST_DIR / "new_corner.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"state_file": "new_corner.json", "requested_at": now[0]}))

    adapter = _newcorner_adapter(g, _corner(), switch, now, sleep)
    request_id = str(uuid.uuid4())

    assert adapter.manager.run_rotation(request_id) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "manual"
    assert state["new_corner_runtime_identity"]["game"] == VIEW_NAME
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    assert not (Path(g.state_dir) / STOP_REQUEST_DIR / "new_corner.json").exists()


def test_new_corner_audio_progresses_every_frame_and_restores_early(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g, now, _factory, store, switch = _setup(tmp_path, duration=6)
    spoken = []
    speech_kwargs = []

    def fake_speech(_g, text, **kwargs):
        spoken.append(text)
        speech_kwargs.append(kwargs)
        return "sent"

    import docich.new_corner_narration as narration
    monkeypatch.setattr(narration, "speech", fake_speech)

    def sleep(seconds):
        now[0] += seconds

    adapter = _newcorner_adapter(
        g, _corner(duration=6, audio_enabled=True), switch, now, sleep,
    )
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "audio-completed"
    assert state["narration"]["enqueued"] == len(spoken)
    assert state["narration_frame_count"] == len(spoken)
    assert len(spoken) == 10  # start + geography-world's 8 sections + end
    assert all("http://" not in text and "https://" not in text for text in spoken)
    assert all("mapFocus" not in text and "fact" not in text and "analysis" not in text for text in spoken)
    assert all(len(text) <= 180 for text in spoken)
    assert len(set(spoken)) == len(spoken)
    assert speech_kwargs
    fence = speech_kwargs[0]["runtime_fence"]
    assert fence["game"] == VIEW_NAME
    assert fence["expires_at"] < state["ends_at"]
    assert fence["expires_at"] <= time.time() + 120

    runtime_dir = Path(g.state_dir) / "runtimes" / state["new_corner_runtime_identity"]["runtime_id"]
    active = json.loads((runtime_dir / ACTIVE_FRAME_FILENAME).read_text(encoding="utf-8"))
    assert active["active_frame_index"] == len(spoken) - 1
    assert active["speaking"] is False
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"


def test_new_corner_audio_stops_new_frames_at_the_duration_bound(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g, now, _factory, _store, switch = _setup(tmp_path, duration=1)
    spoken = []

    import docich.new_corner_narration as narration
    monkeypatch.setattr(narration, "speech", lambda *_a, **_k: spoken.append("x") or "sent")
    monkeypatch.setattr(narration, "estimated_speech_seconds", lambda _text: 30.0)

    def sleep(seconds):
        now[0] += seconds

    adapter = _newcorner_adapter(
        g, _corner(duration=1, audio_enabled=True), switch, now, sleep,
    )
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["end_reason"] == "duration"
    assert state["narration_cutoff"] is True
    assert 1 <= len(spoken) < state["narration_frame_count"]


def test_new_corner_speech_uses_the_fenced_game_in_its_source_namespace(monkeypatch):
    import docich.new_corner_narration as narration

    captured = {}

    def fake_enqueue(_g, text, **kwargs):
        captured.update(kwargs)
        captured["text"] = text

    monkeypatch.setattr(narration, "enqueue_audio_text", fake_enqueue)
    status = narration.speech(
        None, "読み上げます", audio_enabled=True, request_id="request:0",
        runtime_fence={"game": VIEW_NAME},
    )

    assert status == "sent"
    assert captured["context"] == f"new-corner:{VIEW_NAME}"
    assert captured["dedup_scope"] == f"new-corner:{VIEW_NAME}:request:0"
    assert captured["runtime_fence"] == {"game": VIEW_NAME}


def test_new_corner_voice_markers_match_game_scoped_and_legacy_sources(tmp_path, monkeypatch):
    import docich.new_corner_narration as narration

    queue = tmp_path / "queue"
    queue.mkdir()
    monkeypatch.setattr(narration, "voice_queue_dir", lambda _g: queue)
    for name in (
        "comment_announce_1_new-corner.txt",
        "comment_announce_2_new-corner:geography-world-view.txt",
        "comment_announce_3_new-corner:geography-world-view.playing",
        "comment_announce_4_other.txt",
    ):
        (queue / name).write_text("x", encoding="utf-8")

    (queue / "comment_announce_1_new-corner.meta.json").write_text("x", encoding="utf-8")
    (queue / "comment_announce_1_new-corner.dedup_key").write_text("x", encoding="utf-8")
    (queue / "comment_announce_3_new-corner:geography-world-view.meta.json").write_text("x", encoding="utf-8")

    assert narration.voice_items_in_flight(None) == 3
    assert narration.cancel_pending(None, queue_dir=queue) == 2
    assert not (queue / "comment_announce_1_new-corner.txt").exists()
    assert not (queue / "comment_announce_2_new-corner:geography-world-view.txt").exists()
    assert not (queue / "comment_announce_1_new-corner.meta.json").exists()
    assert not (queue / "comment_announce_1_new-corner.dedup_key").exists()
    assert (queue / "comment_announce_3_new-corner:geography-world-view.playing").exists()
    assert (queue / "comment_announce_3_new-corner:geography-world-view.meta.json").exists()


def test_geography_world_dynamic_record_view_audio_end_to_end(tmp_path, monkeypatch):
    """Dynamic theme -> verified material mock -> mapSpec record -> view -> audio completion."""
    monkeypatch.setenv(ENABLE_ENV, "1")
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    labels = []
    collected = []

    def collect(queries, *, env, timeout_sec, max_sources, **kwargs):
        collected.append(tuple(queries))
        return _bundle()

    def generate(_g, *, label, agents, prompt_text, timeout_sec=None, env=None, validator=None):
        labels.append(label)
        if label == "CORNER:new-corner-theme":
            return DispatchResult(returncode=0, output=json.dumps(_theme_payload()))
        return DispatchResult(returncode=0, output=json.dumps(_generation_payload()))

    production_state = tmp_path / "production-state"
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=collect, generator=generate, clock=lambda: 1000.0,
        state_dir=production_state,
    )
    assert result.status == "ok" and result.record is not None
    assert labels == ["CORNER:new-corner-theme", "CORNER:new-corner-draft"]
    assert collected == [tuple(_theme_payload()["searchQueries"])]

    record = dict(result.record)
    entry = validate_record(record, CORNER_ID)
    assert entry["corner"] == CORNER_ID and entry["totalFrames"] == 10
    body = json.dumps({"corner": CORNER_ID, "record": record}, ensure_ascii=False).encode("utf-8")

    payload_path = tmp_path / "new_corner_record.json"
    payload_path.write_bytes(body)
    payload = load_payload(payload_path)
    assert payload["ok"] is True and payload["mapSpec"]["center"] == [1.2644, 103.8203]
    lease = str(uuid.uuid4())
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        handler_for(payload, "g4-view", generation=4, lease_id=lease),
    )
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        status, html = _get(server.server_port, "/broadcast")
        assert status == 200 and 'id="map-canvas"' in html
        status, api_body = _get(server.server_port, "/api/new-corner")
        api = json.loads(api_body)
        assert status == 200 and api["ok"] is True
        assert api["runtime_id"] == "g4-view" and api["generation"] == 4
        assert api["lease_id"] == lease and api["mapSpec"]["markers"]
        assert len(api["frames"]) == 10
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)

    manager_root = tmp_path / "manager"
    manager_root.mkdir()
    g, now, _factory, store, switch = _setup(
        manager_root, duration=6, payload_body=body,
    )
    spoken = []

    import docich.new_corner_narration as narration
    monkeypatch.setattr(narration, "speech", lambda *_a, **_k: spoken.append(_a[1]) or "sent")

    def sleep(seconds):
        now[0] += seconds

    adapter = _newcorner_adapter(
        g, _corner(duration=6, audio_enabled=True), switch, now, sleep,
    )
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "audio-completed"
    assert len(spoken) == 10
    runtime_dir = Path(g.state_dir) / "runtimes" / state["new_corner_runtime_identity"]["runtime_id"]
    active = json.loads((runtime_dir / ACTIVE_FRAME_FILENAME).read_text(encoding="utf-8"))
    assert active["active_frame_index"] == 9 and active["speaking"] is False
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"


def test_frame_narration_text_removes_urls_and_bounds_length():
    text = frame_narration_text({
        "heading": "世界地図",
        "text": ["海峡の構造を見ます https://example.invalid/detail", "fact analysis"],
    })
    assert "https://" not in text and "example.invalid" not in text
    assert len(text) <= 180


def test_frame_narration_text_prefers_map_narration_over_ascii_text():
    text = frame_narration_text({
        "heading": "世界の簡易地図",
        "text": "地図: ~=水 .=平地\n~~~~\n~AA~",
        "narration": "garden-1 の簡易地図です。tick 42、生存個体 3 体。",
    })
    assert text == "garden-1 の簡易地図です。tick 42、生存個体 3 体"
    assert "~~~~" not in text


def test_shared_state_file_blocks_a_second_newcorner_owner(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g, now, _factory, _store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _newcorner_adapter(g, _corner(), switch, now, sleep)
    # Seed an active geography-world owner.
    state = {
        "schema_version": 1,
        "game": VIEW_NAME,
        "corner": CORNER_ID,
        "status": "active",
        "rotation_request_id": str(uuid.uuid4()),
        "new_corner_runtime_identity": {
            "game": VIEW_NAME, "runtime_id": "g4-a1b2c3d4",
            "generation": 4, "lease_id": str(uuid.uuid4()),
        },
        "ends_at": now[0] + 60,
    }
    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps(state))
    # The other production newcorner row must not take over the shared file.
    other = NewCornerManager(
        g, INTERNATIONAL_ID,
        duration_minutes=1, coordinator=adapter.manager.coordinator,
        clock=lambda: now[0], sleep=sleep,
    )
    with pytest.raises(NewCornerError, match="owns the state"):
        other.run_rotation(str(uuid.uuid4()))
    assert other.observations() == []


# --- static educational material cache ---------------------------------------


def _cacheable_material(
    url="https://engineering.example/verified/train-nose",
    excerpt="Verified excerpt about train nose air pressure.",
):
    import hashlib
    return VerifiedWebMaterial(
        url=url,
        body_sha256="a" * 64,
        text_sha256="b" * 64,
        excerpt_sha256=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
        excerpt=excerpt,
        query_indexes=(0,),
    )


def _rate_limited_bundle():
    return VerifiedWebBundle(
        "unavailable",
        (),
        ("synthetic query",),
        "search_rate_limited",
        search_backends=("wikipedia",),
        search_fallback_reasons=("search_rate_limited",),
        search_attempted_backends=("exa", "wikipedia"),
    )


def test_static_corner_material_cache_is_written_then_used_only_after_rate_limit(tmp_path):
    theme_id = "train-nose-air-pressure"
    material = _cacheable_material()
    live = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[material])), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    assert live.ok and live.material_cache == ""
    assert (tmp_path / "new_corner_material_cache.json").is_file()

    fallback = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert fallback.ok
    assert fallback.material_cache == "hit"
    assert fallback.material_cache_reason == "search_rate_limited"
    assert fallback.material_cache_fallback_count == 1
    assert fallback.material_cache_age_sec == 1
    # The original live backend outage remains visible even though generation succeeded.
    assert fallback.search_backends == ("wikipedia",)
    assert fallback.search_fallback_reasons == ("search_rate_limited",)
    assert fallback.search_attempted_backends == ("exa", "wikipedia")
    assert fallback.record["verifiedWebMaterial"]["items"][0]["excerpt"] == material.excerpt


def test_static_material_cache_keeps_catalog_domains_with_underscores(tmp_path):
    theme_id = "information-system-architecture"
    material = _cacheable_material(
        url="https://engineering.example/verified/system-architecture",
        excerpt="Verified excerpt about redundant information system architecture.",
    )
    live = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    assert live.ok
    cache_file = tmp_path / "new_corner_material_cache.json"
    assert cache_file.is_file()
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    assert [entry["theme_id"] for entry in data["entries"]] == [theme_id]

    fallback = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert fallback.ok
    assert fallback.material_cache == "hit"


def test_static_material_cache_stops_after_two_consecutive_fallbacks(tmp_path):
    theme_id = "train-nose-air-pressure"
    produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[_cacheable_material()])), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    results = []
    for step in (1, 2, 3):
        results.append(produce_record(
            ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
            theme_id=theme_id, root=ROOT,
            collector=_collector(_rate_limited_bundle()), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
            wall_clock=lambda: 1000.0 + step,
            state_dir=tmp_path,
        ))
    assert [result.ok for result in results] == [True, True, False]
    assert [result.material_cache_fallback_count for result in results[:2]] == [1, 2]
    assert results[2].status == "material_unavailable"
    assert results[2].reason == "search_rate_limited"


def test_static_material_cache_expires_after_24_hours(tmp_path):
    theme_id = "train-nose-air-pressure"
    produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[_cacheable_material()])), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    result = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0 + 24 * 60 * 60,
        state_dir=tmp_path,
    )
    assert result.status == "material_unavailable"
    assert result.material_cache == ""


def test_static_material_cache_rejects_hash_mismatch_and_theme_mismatch(tmp_path):
    candidates = list_theme_candidates(ENGINEERING_ID, root=ROOT)
    first, second = candidates[0]["id"], candidates[1]["id"]
    produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=first, root=ROOT,
        collector=_collector(_bundle(items=[_cacheable_material()])), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    mismatch_theme = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=2,
        theme_id=second, root=ROOT,
        collector=_collector(_rate_limited_bundle()), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert mismatch_theme.status == "material_unavailable"

    cache_path = tmp_path / "new_corner_material_cache.json"
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    data["entries"][0]["items"][0]["excerpt"] = "tampered excerpt"
    cache_path.write_text(json.dumps(data), encoding="utf-8")
    mismatch_hash = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=first, root=ROOT,
        collector=_collector(_rate_limited_bundle()), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1002.0,
        state_dir=tmp_path,
    )
    assert mismatch_hash.status == "material_unavailable"


def test_material_cache_is_not_used_for_news_shape_or_search_quality_failure(tmp_path):
    international_material = _cacheable_material(
        url="https://example.org/international-politics/verified-material",
        excerpt="Verified excerpt about maritime boundary negotiations.",
    )
    live = produce_record(
        INTERNATIONAL_ID, env=_env(), agents=AGENTS, generation=1,
        root=ROOT,
        collector=_collector(_bundle(items=[international_material])),
        generator=_generator(output=_generation_payload(INTERNATIONAL_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    assert live.ok
    assert not (tmp_path / "new_corner_material_cache.json").exists()
    news_result = produce_record(
        INTERNATIONAL_ID, env=_env(), agents=AGENTS, generation=1,
        root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(INTERNATIONAL_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert news_result.status == "material_unavailable"

    theme_id = "train-nose-air-pressure"
    produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[_cacheable_material()])), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    empty = VerifiedWebBundle("unavailable", (), ("synthetic query",), "search_empty")
    quality = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(empty), generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert quality.status == "material_unavailable"
    assert quality.reason == "search_empty"


def test_static_material_cache_preserves_partial_status_and_rejects_oversized_cache_file(tmp_path):
    theme_id = "train-nose-air-pressure"
    produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle("partial", items=[_cacheable_material()])),
        generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    fallback = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert fallback.ok
    assert fallback.record["verifiedWebMaterial"]["status"] == "partial"

    cache_path = tmp_path / "new_corner_material_cache.json"
    cache_path.write_bytes(b" " * (1024 * 1024 + 1))
    oversized = produce_record(
        ENGINEERING_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(ENGINEERING_ID)),
        wall_clock=lambda: 1002.0,
        state_dir=tmp_path,
    )
    assert oversized.status == "material_unavailable"


def _geography_theme(index):
    return _theme_payload(
        id=f"cached-map-theme-{index}",
        title=f" cached-title-{index} ".strip(),
        domain=f"map-domain-{index}",
        description=f"地図テーマ{index}の構造を見る。",
        searchQueries=[f"map theme {index} public evidence"],
    )


def _live_geography_theme(tmp_path, index, at):
    theme = _geography_theme(index)
    material = _cacheable_material(
        url=f"https://geography.example/verified/{index}",
        excerpt=f"Verified geography excerpt {index}.",
    )
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(theme_output=theme),
        wall_clock=lambda: at,
        state_dir=tmp_path,
    )
    assert result.ok
    return theme, material


@pytest.mark.parametrize(
    ("corner_id", "theme_id"),
    [
        (ELECTRONICS_ID, "inverter-induction-motor"),
        (WORLD_HISTORY_ID, "industrial-revolution-britain"),
    ],
)
def test_added_static_corner_material_cache_is_written_then_used_after_rate_limit(
        tmp_path, corner_id, theme_id):
    material = _cacheable_material(
        url=f"https://education.example/verified/{theme_id}",
        excerpt=f"Verified educational excerpt for {theme_id}.",
    )
    live = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[material])),
        generator=_generator(output=_generation_payload(corner_id)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    assert live.ok and live.material_cache == ""
    assert (tmp_path / "new_corner_material_cache.json").is_file()

    fallback = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(corner_id)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert fallback.ok
    assert fallback.material_cache == "hit"
    assert fallback.material_cache_reason == "search_rate_limited"
    assert fallback.material_cache_fallback_count == 1
    assert fallback.record["verifiedWebMaterial"]["items"][0]["excerpt"] == material.excerpt


@pytest.mark.parametrize(
    ("corner_id", "theme_id"),
    [
        (ELECTRONICS_ID, "inverter-induction-motor"),
        (WORLD_HISTORY_ID, "industrial-revolution-britain"),
    ],
)
def test_added_static_material_cache_keeps_existing_bounds(tmp_path, corner_id, theme_id):
    material = _cacheable_material(
        url=f"https://education.example/verified/{theme_id}",
        excerpt=f"Verified educational excerpt for {theme_id}.",
    )

    def live(state_dir, at=1000.0):
        result = produce_record(
            corner_id, env=_env(), agents=AGENTS, generation=1,
            theme_id=theme_id, root=ROOT,
            collector=_collector(_bundle(items=[material])),
            generator=_generator(output=_generation_payload(corner_id)),
            wall_clock=lambda: at,
            state_dir=state_dir,
        )
        assert result.ok

    count_dir = tmp_path / "count"
    count_dir.mkdir()
    live(count_dir)
    bounded = []
    for step in (1, 2, 3):
        bounded.append(produce_record(
            corner_id, env=_env(), agents=AGENTS, generation=1,
            theme_id=theme_id, root=ROOT,
            collector=_collector(_rate_limited_bundle()),
            generator=_generator(output=_generation_payload(corner_id)),
            wall_clock=lambda: 1000.0 + step,
            state_dir=count_dir,
        ))
    assert [result.ok for result in bounded] == [True, True, False]
    assert [result.material_cache_fallback_count for result in bounded[:2]] == [1, 2]
    assert bounded[2].reason == "search_rate_limited"

    expiry_dir = tmp_path / "expiry"
    expiry_dir.mkdir()
    live(expiry_dir)
    expired = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(corner_id)),
        wall_clock=lambda: 1000.0 + 24 * 60 * 60,
        state_dir=expiry_dir,
    )
    assert expired.status == "material_unavailable"
    assert expired.material_cache == ""

    mismatch_dir = tmp_path / "mismatch"
    mismatch_dir.mkdir()
    live(mismatch_dir)
    other_theme = next(
        row["id"] for row in list_theme_candidates(corner_id, root=ROOT)
        if row["id"] != theme_id
    )
    mismatch = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=2,
        theme_id=other_theme, root=ROOT,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(output=_generation_payload(corner_id)),
        wall_clock=lambda: 1001.0,
        state_dir=mismatch_dir,
    )
    assert mismatch.status == "material_unavailable"
    assert mismatch.material_cache == ""


@pytest.mark.parametrize(
    ("corner_id", "theme_id"),
    [
        (ELECTRONICS_ID, "inverter-induction-motor"),
        (WORLD_HISTORY_ID, "industrial-revolution-britain"),
    ],
)
def test_added_static_material_cache_is_used_for_material_fetch_failure(
        tmp_path, corner_id, theme_id):
    live = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[_cacheable_material()])),
        generator=_generator(output=_generation_payload(corner_id)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    assert live.ok
    fetch_failure = VerifiedWebBundle("unavailable", (), ("synthetic query",), "material_fetch_failure")
    result = produce_record(
        corner_id, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(fetch_failure),
        generator=_generator(output=_generation_payload(corner_id)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )
    assert result.ok
    assert result.material_cache == "hit"
    assert result.material_cache_reason == "material_fetch_failure"
    assert result.material_cache_fallback_count == 1
    assert result.material_cache_age_sec == 1


def test_material_cache_provenance_survives_a_later_draft_failure(tmp_path):
    theme_id = "inverter-induction-motor"
    live = produce_record(
        ELECTRONICS_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(_bundle(items=[_cacheable_material()])),
        generator=_generator(output=_generation_payload(ELECTRONICS_ID)),
        wall_clock=lambda: 1000.0,
        state_dir=tmp_path,
    )
    assert live.ok

    fetch_failure = VerifiedWebBundle("unavailable", (), ("synthetic query",), "material_fetch_failure")
    result = produce_record(
        ELECTRONICS_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id=theme_id, root=ROOT,
        collector=_collector(fetch_failure),
        generator=_generator(output={}),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )

    assert result.status == "invalid_output"
    assert result.phase == "draft"
    assert result.material_cache == "hit"
    assert result.material_cache_reason == "material_fetch_failure"
    assert result.material_cache_fallback_count == 1
    assert result.material_cache_age_sec == 1


def test_static_material_cache_still_fails_closed_for_fetch_failure_without_cache(tmp_path):
    fetch_failure = VerifiedWebBundle("unavailable", (), ("synthetic query",), "material_fetch_failure")
    result = produce_record(
        ELECTRONICS_ID, env=_env(), agents=AGENTS, generation=1,
        theme_id="inverter-induction-motor", root=ROOT,
        collector=_collector(fetch_failure),
        generator=_generator(output=_generation_payload(ELECTRONICS_ID)),
        wall_clock=lambda: 1001.0,
        state_dir=tmp_path,
    )

    assert result.status == "material_unavailable"
    assert result.reason == "material_fetch_failure"
    assert result.material_cache == ""


def test_geography_cache_fallback_reuses_one_integrated_package(tmp_path):
    themes = []
    materials = []
    for index, at in enumerate((1000.0, 1001.0, 1002.0)):
        theme, material = _live_geography_theme(tmp_path, index, at)
        themes.append(theme)
        materials.append(material)

    discarded = _theme_payload(
        id="discarded-rate-limit-candidate",
        title="捨てる新規テーマ",
        searchQueries=["discarded new geography search"],
    )
    fallback = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(theme_output=discarded),
        wall_clock=lambda: 1003.0,
        state_dir=tmp_path,
    )

    assert fallback.ok
    assert fallback.material_cache == "hit"
    assert fallback.material_cache_reason == "search_rate_limited"
    assert fallback.material_cache_fallback_count == 1
    assert fallback.material_cache_age_sec == 3
    assert fallback.record["production"]["themeId"] == themes[0]["id"]
    assert fallback.record["topic"]["title"] == themes[0]["title"]
    assert fallback.record["verifiedWebMaterial"]["queries_used"] == themes[0]["searchQueries"]
    assert fallback.record["verifiedWebMaterial"]["items"][0]["excerpt"] == materials[0].excerpt

    history = json.loads((tmp_path / "geography_world_theme_history.json").read_text())
    ids = [row["id"] for row in history]
    assert discarded["id"] not in ids
    assert ids[-1] == themes[0]["id"]
    assert ids[-3:] == [themes[1]["id"], themes[2]["id"], themes[0]["id"]]


def test_geography_cache_fallback_rejects_when_only_recent_packages_exist(tmp_path):
    themes = []
    for index, at in enumerate((1000.0, 1001.0)):
        theme, _material = _live_geography_theme(tmp_path, index, at)
        themes.append(theme)

    discarded = _theme_payload(
        id="uncached-rate-limit-candidate",
        title="履歴へ残さない新規テーマ",
    )
    result = produce_record(
        CORNER_ID, env=_env(), agents=AGENTS,
        collector=_collector(_rate_limited_bundle()),
        generator=_generator(theme_output=discarded),
        wall_clock=lambda: 1002.0,
        state_dir=tmp_path,
    )

    assert result.status == "material_unavailable"
    assert result.reason == "search_rate_limited"
    assert result.material_cache == ""
    history = json.loads((tmp_path / "geography_world_theme_history.json").read_text())
    assert [row["id"] for row in history] == [theme["id"] for theme in themes]
    data = json.loads((tmp_path / "new_corner_material_cache.json").read_text())
    assert [entry["fallback_count"] for entry in data["entries"]] == [0, 0]


def test_geography_material_cache_keeps_at_most_five_packages(tmp_path):
    from docich.new_corner_material_cache import CACHE_FILENAME, store_live_material

    for index in range(6):
        theme = _geography_theme(index)
        store_live_material(
            tmp_path,
            corner_id=CORNER_ID,
            theme_id=theme["id"],
            queries=theme["searchQueries"],
            items=[_cacheable_material(
                url=f"https://geography.example/verified/{index}",
                excerpt=f"Verified geography excerpt {index}.",
            )],
            fetched_at=1000.0 + index,
            theme={key: theme[key] for key in ("id", "title", "domain", "description")},
        )

    data = json.loads((tmp_path / CACHE_FILENAME).read_text())
    entries = [entry for entry in data["entries"] if entry["corner"] == CORNER_ID]
    assert len(entries) == 5
    ids = [entry["theme_id"] for entry in entries]
    assert "cached-map-theme-0" not in ids
    assert ids[0] == "cached-map-theme-5"
