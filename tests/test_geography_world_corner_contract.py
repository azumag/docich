import json
import re
from pathlib import Path

import pytest

FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "geography_world_corner"
    / "fixed_geography_example.json"
)

HASH_RE = re.compile(r"^[0-9a-f]{64}$")
URL_RE = re.compile(r"^https://")

REQUIRED_TOPIC_FIELDS = {
    "title",
    "topicId",
    "region",
    "mapFocus",
    "mapSpec",
    "thirtySecondSummary",
    "terrainClimate",
    "population",
    "resources",
    "transportRoutes",
    "industry",
    "historyPoliticsImpact",
    "currentMeaning",
    "mapHandling",
    "labelsPolicy",
    "segmentLabels",
    "limitations",
    "uncertainty",
    "primarySources",
    "sourcePriority",
    "citationKeepUrl",
    "url",
}


def load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_fixture_exists_and_parses():
    assert FIXTURE.exists()
    assert load_fixture()["corner"] == "geography-world"


def test_top_level_contract():
    data = load_fixture()
    assert data["schemaVersion"] == 1
    assert data["isSyntheticFixture"] is True
    assert "nonProductionAcceptance" in data
    topic = data["topic"]
    assert REQUIRED_TOPIC_FIELDS.issubset(topic.keys())
    # Category-3 audit fields are not generated for this corner: they had no
    # runtime, view, or downstream pipeline consumer.  Keeping them out of the
    # canonical fixture makes the reduced generation contract explicit.
    assert not {"oneLineSummary", "figureOrDiagram", "youtubeIndependentDraft"} & set(topic)
    assert topic["citationKeepUrl"] is True
    assert isinstance(topic["primarySources"], list) and topic["primarySources"]
    assert isinstance(topic["transportRoutes"], list) and topic["transportRoutes"]
    assert isinstance(topic["industry"], list) and topic["industry"]
    assert isinstance(topic["segmentLabels"], list) and topic["segmentLabels"]


def test_source_urls_are_https():
    data = load_fixture()
    topic = data["topic"]
    assert URL_RE.match(topic["url"])
    for url in topic["primarySources"]:
        assert URL_RE.match(url)
    for item in data["verifiedWebMaterial"]["items"]:
        assert URL_RE.match(item["url"])


def test_source_priority_and_sections_are_explicit():
    data = load_fixture()
    topic = data["topic"]
    assert "official-geographic-or-public-source" in topic["sourcePriority"]
    assert topic["mapFocus"]
    assert topic["terrainClimate"]
    assert topic["population"]
    assert topic["resources"]
    assert topic["transportRoutes"]
    assert topic["industry"]
    assert topic["historyPoliticsImpact"]
    assert topic["currentMeaning"]
    assert topic["mapHandling"]
    assert topic["labelsPolicy"]
    assert "fact" in topic["segmentLabels"]
    assert "analysis" in topic["segmentLabels"]
    assert "forecast" in topic["segmentLabels"]
    assert topic["limitations"]
    assert topic["uncertainty"]
    acceptance = data["nonProductionAcceptance"]
    assert acceptance["mustPrioritizeOfficialGeographicSources"] is True
    assert acceptance["mustIncludeMapHandling"] is True
    assert acceptance["mustIncludeTerrainClimate"] is True
    assert acceptance["mustIncludePopulation"] is True
    assert acceptance["mustIncludeResources"] is True
    assert acceptance["mustIncludeTransport"] is True
    assert acceptance["mustIncludeIndustry"] is True
    assert acceptance["mustIncludeHistoryPolitics"] is True
    assert acceptance["mustIncludeCurrentMeaning"] is True
    assert acceptance["mustIncludeFactAnalysisForecastLabels"] is True


def test_map_handling_states_the_offline_overlay_contract():
    data = load_fixture()
    assert data["isSyntheticFixture"] is True
    note = data["topic"]["mapHandling"]
    for required in (
        "offline simplified world base map",
        "coordinate, route and zone overlays",
        "license = Natural Earth public domain",
        "usage conditions = offline broadcast illustration only",
        "not suitable for navigation or surveying",
        "attribution = Natural Earth",
    ):
        assert required in note


def test_fixture_map_spec_is_bounded_and_geographically_valid():
    from docich.new_corner_runtime import validate_map_spec

    topic = load_fixture()["topic"]
    spec = validate_map_spec(topic["mapSpec"])
    assert spec["center"] == [1.2644, 103.8203]
    assert spec["bbox"] == [100.0, -4.0, 108.0, 6.0]
    assert 1 <= len(spec["markers"]) <= 8
    assert 1 <= len(spec["routes"]) <= 5
    assert 1 <= len(spec["zones"]) <= 4
    assert {row["kind"] for row in spec["markers"]} <= {
        "city", "port", "chokepoint", "resource", "landmark"
    }
    assert {row["kind"] for row in spec["routes"]} <= {
        "sea", "land", "canal", "river", "corridor"
    }
    assert {row["kind"] for row in spec["zones"]} <= {
        "mountain", "climate", "resource", "border"
    }


@pytest.mark.parametrize("mutate", (
    lambda spec: spec["markers"][0].update(lat=91.0),
    lambda spec: spec["markers"][0].update(lon=-181.0),
    lambda spec: spec.update(center=[-90.1, 103.8]),
    lambda spec: spec.update(bbox=[108.0, -4.0, 100.0, 6.0]),
    lambda spec: spec["markers"].extend(
        {"label": f"extra{index}", "lat": 1.0, "lon": 103.0, "kind": "city"}
        for index in range(8)
    ),
    lambda spec: spec["routes"].extend(
        {"label": f"extra{index}", "points": [[1.0, 103.0], [2.0, 104.0]], "kind": "sea"}
        for index in range(5)
    ),
    lambda spec: spec["zones"].extend(
        {"label": f"extra{index}", "lat": 1.0, "lon": 103.0, "radiusKm": 10.0, "kind": "climate"}
        for index in range(4)
    ),
))
def test_map_spec_rejects_out_of_range_coordinates_and_count_overruns(mutate):
    import copy

    from docich.new_corner_runtime import CornerRuntimeError, validate_map_spec

    spec = copy.deepcopy(load_fixture()["topic"]["mapSpec"])
    mutate(spec)
    with pytest.raises(CornerRuntimeError):
        validate_map_spec(spec)


def test_verified_material_hashes_are_well_formed():
    import hashlib

    data = load_fixture()
    material = data["verifiedWebMaterial"]
    assert material["status"] in {"ok", "partial"}
    queries_used = material["queries_used"]
    assert isinstance(queries_used, list) and queries_used
    assert 1 <= len(queries_used) <= 3
    assert isinstance(material["items"], list)
    assert 1 <= len(material["items"]) <= 4
    for item in material["items"]:
        for key in ("url", "body_sha256", "text_sha256", "excerpt_sha256", "excerpt", "query_indexes"):
            assert key in item
        assert HASH_RE.fullmatch(item["body_sha256"])
        assert HASH_RE.fullmatch(item["text_sha256"])
        assert HASH_RE.fullmatch(item["excerpt_sha256"])
        assert 0 < len(item["excerpt"].encode("utf-8")) <= 8192
        assert hashlib.sha256(item["excerpt"].encode("utf-8")).hexdigest() == item["excerpt_sha256"]
        query_indexes = item["query_indexes"]
        assert isinstance(query_indexes, list) and query_indexes
        assert query_indexes == sorted(set(query_indexes))
        assert all(
            isinstance(index, int) and 0 <= index < len(queries_used)
            for index in query_indexes
        )


def test_non_production_acceptance_boundary():
    data = load_fixture()
    acceptance = data["nonProductionAcceptance"]
    assert acceptance["requiresReviewerApproval"] is True
    assert acceptance["mustNotPresentSyntheticAsReal"] is True
    assert acceptance["mustKeepSourceUrls"] is True
    assert acceptance["overlayAndProgressSplitAfterInputContract"] is True
    assert acceptance["partialCompletionAllowed"] is True
    assert acceptance["independentYouTubeDraftRequired"] is False


def test_synthetic_fixture_contains_historical_improvement_input():
    """Check this fixed fixture's fictional input, not real-history validation."""
    data = load_fixture()
    assert data["isSyntheticFixture"] is True
    narrative = data["topic"]["historyPoliticsImpact"]
    assert "durable political and economic asset." in narrative
    for required in (
        "合成fixture内の改良履歴",
        "旧案",
        "改良案",
        "架空の地図読解履歴",
        "実地理の事実や歴史評価の改善を示さない",
    ):
        assert required in narrative, required




def test_bundled_basemap_asset_is_lightweight_and_carries_attribution():
    asset = RUNTIME_ROOT / "src" / "docich" / "assets" / "ne_110m_land_simplified.json"
    license_note = RUNTIME_ROOT / "src" / "docich" / "assets" / "ne_110m_land_simplified.LICENSE.md"
    assert asset.is_file() and license_note.is_file()
    assert 10_000 <= asset.stat().st_size <= 110_000
    data = json.loads(asset.read_text(encoding="utf-8"))
    assert data["schema"] == "docich-world-basemap/v1"
    assert "Natural Earth" in data["attribution"]
    assert "public domain" in license_note.read_text(encoding="utf-8")
    assert data["polygons"]


# --- runtime slice: overlay payload + start/end progression -----------------
#
# These tests pin the runtime behaviour (design doc phase 2) for this corner.
# Each one fails when the runtime stops preserving the fixed section set, the
# citation URLs, the explicit labels, or the start/end/status alignment.

RUNTIME_ROOT = Path(__file__).resolve().parents[1]

RUNTIME_SECTION_ORDER = (
    "mapFocus",
    "terrainClimate",
    "population",
    "resources",
    "transportRoutes",
    "industry",
    "historyPoliticsImpact",
    "currentMeaning",
)


def test_runtime_overlay_keeps_sections_labels_and_citations():
    from docich.new_corner_runtime import load_corner_fixture, render_overlay

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    overlay = render_overlay(data)
    assert overlay["corner"] == "geography-world"
    assert overlay["isSynthetic"] is True
    assert overlay["title"] == data["topic"]["title"]
    assert overlay["question"] == data["topic"]["mapFocus"]
    assert overlay["summary"] == data["topic"]["thirtySecondSummary"]
    assert tuple(section["key"] for section in overlay["sections"]) == RUNTIME_SECTION_ORDER
    assert overlay["segmentLabels"] == ["fact", "analysis", "forecast"]
    for url in data["topic"]["primarySources"]:
        assert url in overlay["citationUrls"]
    assert overlay["caveats"]["limitations"] == data["topic"]["limitations"]
    assert overlay["caveats"]["mapHandling"] == data["topic"]["mapHandling"]
    assert overlay["caveats"]["uncertainty"] == data["topic"]["uncertainty"]


def test_runtime_progression_start_and_end_match_the_status_overlay():
    from docich.new_corner_runtime import (
        load_corner_fixture,
        progress_frames,
        status_overlay_entry,
        validate_status,
    )

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    frames = progress_frames(data)
    assert [frame["kind"] for frame in frames] == (
        ["start"] + ["section"] * len(RUNTIME_SECTION_ORDER) + ["end"]
    )
    assert [frame["index"] for frame in frames] == list(range(len(frames)))
    assert all(frame["total"] == len(frames) for frame in frames)

    entry = status_overlay_entry(data)
    assert entry["totalFrames"] == len(frames)
    assert entry["startIndex"] == 0
    assert entry["endIndex"] == len(frames) - 1
    assert validate_status(data, frames) == entry

    assert frames[-1]["citationUrls"] == frames[0]["citationUrls"]
    assert frames[-1]["citationUrls"] == entry["citationUrls"]
    assert frames[-1]["caveats"]["limitations"] == data["topic"]["limitations"]


def test_runtime_frame_budget_is_bounded():
    from docich.new_corner_runtime import (
        MAX_PROGRESS_FRAMES,
        load_corner_fixture,
        progress_frames,
    )

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    frames = progress_frames(data)
    assert len(frames) == len(RUNTIME_SECTION_ORDER) + 2
    assert len(frames) <= MAX_PROGRESS_FRAMES


def test_runtime_overlay_fails_when_a_required_section_is_removed():
    import copy

    from docich.new_corner_runtime import load_corner_fixture, render_overlay

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    mutated = copy.deepcopy(data)
    del mutated["topic"]["industry"]
    try:
        render_overlay(mutated)
    except ValueError:
        pass
    else:
        raise AssertionError("runtime overlay did not reject a missing section")


def test_runtime_overlay_fails_when_citation_urls_are_removed():
    import copy

    from docich.new_corner_runtime import load_corner_fixture, render_overlay

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    mutated = copy.deepcopy(data)
    del mutated["topic"]["url"]
    mutated["topic"]["primarySources"] = []
    mutated["verifiedWebMaterial"]["items"] = []
    try:
        render_overlay(mutated)
    except ValueError as exc:
        assert "citation" in str(exc).lower()
    else:
        raise AssertionError("runtime overlay did not fail on mutated citations")


def test_runtime_progression_fails_when_the_end_frame_drops_its_citations():
    from docich.new_corner_runtime import (
        load_corner_fixture,
        progress_frames,
        validate_status,
    )

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    frames = [dict(frame) for frame in progress_frames(data)]
    frames[-1]["citationUrls"] = []
    try:
        validate_status(data, frames)
    except ValueError:
        pass
    else:
        raise AssertionError("status check accepted an end frame without citations")


def test_runtime_progression_fails_when_it_cites_something_else_than_the_status():
    from docich.new_corner_runtime import (
        load_corner_fixture,
        progress_frames,
        validate_status,
    )

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    frames = [dict(frame) for frame in progress_frames(data)]
    for frame in (frames[0], frames[-1]):
        frame["citationUrls"] = ["https://example.org/other/synthetic-source"]
    try:
        validate_status(data, frames)
    except ValueError:
        pass
    else:
        raise AssertionError("status check accepted frames that disagree with it")


def test_runtime_progression_fails_when_caveats_are_dropped():
    import copy

    from docich.new_corner_runtime import load_corner_fixture, progress_frames

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    mutated = copy.deepcopy(data)
    for key in ("mapHandling", "limitations", "uncertainty"):
        del mutated["topic"][key]
    try:
        progress_frames(mutated)
    except ValueError:
        pass
    else:
        raise AssertionError("runtime progression did not reject dropped caveats")


def test_runtime_section_order_follows_the_design_doc():
    """The design doc's 8-step order: map → terrain/climate → ... → current meaning."""

    from docich.new_corner_runtime import build_draft, load_corner_fixture

    data = load_corner_fixture("geography-world", root=RUNTIME_ROOT)
    draft = build_draft(data)
    assert [record["order"] for record in draft] == list(range(1, 9))
    assert [record["key"] for record in draft] == list(RUNTIME_SECTION_ORDER)
    assert [record["label"] for record in draft] == [
        "fact",
        "fact",
        "fact",
        "fact",
        "fact",
        "fact",
        "analysis",
        "analysis",
    ]


def test_legacy_records_with_removed_generation_fields_remain_readable():
    """Older prepared drafts may still carry the retired optional fields.

    The reduction removes generation cost and schema surface; it must not make
    an already prepared record unreadable during rollback or cache reuse.
    """

    import copy

    from docich.new_corner_runtime import load_corner_fixture, progress_frames, validate_status
    from docich.new_corner_production import validate_record

    data = copy.deepcopy(load_corner_fixture("geography-world", root=RUNTIME_ROOT))
    data["topic"].update({
        "oneLineSummary": "legacy summary",
        "figureOrDiagram": "legacy diagram plan",
        "youtubeIndependentDraft": "legacy independent draft",
    })
    entry = validate_record(data, "geography-world")
    assert entry["corner"] == "geography-world"
    assert validate_status(data, progress_frames(data))["totalFrames"] == len(RUNTIME_SECTION_ORDER) + 2
