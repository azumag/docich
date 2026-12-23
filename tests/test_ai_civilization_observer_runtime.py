"""Runtime behaviour tests for the AI civilization observer corner (#1705).

These pin the follow-up cards from docs/features/ai-civ-observer-corner.md:
bounded observation I/O, exact window diff, duplicate-event suppression,
deterministic topic selection, the structured diary draft, atomic record
persistence, and the bounded start/topic/end progression.  The module is
offline by construction; no test performs network I/O.
"""

import copy
import json
from pathlib import Path

import pytest

FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "ai_civilization_observer"
    / "observation_v1.json"
)


def load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def runtime():
    from docich import ai_civilization_observer_runtime as mod

    return mod


def test_runtime_loads_the_bounded_fixture():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    assert data["scenario"] == "basic-diff"
    assert mod.is_synthetic(data) is True


def test_runtime_derives_exact_window_births_and_deaths():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    expected = data["derivedExpectations"]
    assert diff["hasDiffBasis"] is True
    assert diff["tick"] == data["snapshot"]["tick"]
    assert diff["previousTick"] == data["previous"]["tick"]
    assert diff["births"] == expected["windowBirths"]
    assert diff["deaths"] == expected["windowDeaths"]
    assert diff["populationLiving"] == expected["living"]
    assert diff["populationDelta"] == expected["living"] - data["previous"]["metrics"]["populationLiving"]
    # living = previous living + births - deaths
    assert expected["living"] == (
        data["previous"]["metrics"]["populationLiving"] + diff["births"] - diff["deaths"]
    )
    assert diff["demographicFlow"] == {
        "classificationPresent": True,
        "newborns": 2,
        "arrivals": 0,
        "confirmedDeaths": 0,
        "unattributedDepartures": 2,
        "deathCauses": {},
        "coveredEventIds": (),
    }


def test_runtime_reports_unavailable_diff_without_a_complete_previous_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, None)
    assert diff["hasDiffBasis"] is False
    assert diff["births"] is None and diff["deaths"] is None
    assert diff["populationDelta"] is None
    assert diff["demographicFlow"]["classificationPresent"] is False


def test_runtime_rejects_an_incomplete_previous_evidence_set():
    mod = runtime()
    data = load_fixture()
    region_id = data["snapshot"]["regionId"]

    duplicated = copy.deepcopy(data["previous"])
    duplicated["livingAgentIds"] = ["agent-0", "agent-0", "agent-1"]
    duplicated["metrics"] = {"populationLiving": 3, "regionPopulation": {region_id: 3}}
    with pytest.raises(ValueError):
        mod.validate_previous(duplicated, region_id)

    over_cap = copy.deepcopy(data["previous"])
    ids = [f"agent-{i}" for i in range(mod.OBSERVER_MAX_TRACKED_AGENT_IDS + 1)]
    over_cap["livingAgentIds"] = ids
    over_cap["metrics"] = {"populationLiving": len(ids), "regionPopulation": {region_id: len(ids)}}
    with pytest.raises(ValueError):
        mod.validate_previous(over_cap, region_id)


def test_runtime_selects_topics_deterministically_within_the_corner_bound():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    assert len(topics) <= mod.OBSERVER_TOPIC_COUNT
    assert [topic["kind"] for topic in topics] == [
        "births",
        "deaths",
        "agent_conversation",
    ]
    # score desc, then tick asc, then eventId asc
    keys = [(-topic["score"], topic["tick"], topic["eventId"] or "") for topic in topics]
    assert keys == sorted(keys)
    # deep links to the upstream events are preserved verbatim
    assert topics[2]["eventId"] == "evt-1"
    assert topics[2]["title"] == data["events"][0]["message"]


def test_runtime_demographic_flow_classifies_birth_migration_and_confirmed_death():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    for agent in data["snapshot"]["agents"]:
        if agent["id"] == "agent-4":
            agent["birthTick"] = 20
    data["events"].insert(0, {
        "id": "evt-death-0",
        "tick": 42,
        "kind": "agent_died",
        "message": "agent-0 died",
        "agentId": "agent-0",
        "data": {"cause": "starvation"},
    })

    diff = mod.diff_observation(data, data["previous"])
    assert diff["demographicFlow"] == {
        "classificationPresent": True,
        "newborns": 1,
        "arrivals": 1,
        "confirmedDeaths": 1,
        "unattributedDepartures": 1,
        "deathCauses": {"starvation": 1},
        "coveredEventIds": ("evt-death-0",),
    }
    topics = mod.select_topics(diff)
    assert topics[0]["title"] == "観測窓で2体出現（出生1・流入1）"
    assert topics[1]["title"] == "観測窓で2体消失（死亡確認1（飢餓1）・原因不明1）"
    assert all(topic["kind"] != "agent_died" for topic in topics)


def test_runtime_covered_death_event_ids_are_persisted_without_duplicate_topics():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    death_event = {
        "id": "evt-death-covered",
        "tick": 42,
        "kind": "agent_died",
        "message": "agent-0 died",
        "agentId": "agent-0",
    }
    data["events"] = [death_event]
    data["snapshot"]["events"] = [death_event]

    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    assert all(topic["kind"] != "agent_died" for topic in topics)
    record = mod.build_record(
        data,
        observed_at="2026-12-14T01:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=topics,
    )
    assert "evt-death-covered" in record["seenEventIds"]

    same_tick_diff = mod.diff_observation(data, record, record["seenEventIds"])
    assert all(event["id"] != "evt-death-covered" for event in same_tick_diff["unseenEvents"])
    assert mod.should_persist(data, record) is False


def test_runtime_demographic_flow_keeps_transient_death_events_visible():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"].insert(0, {
        "id": "evt-death-transient",
        "tick": 41,
        "kind": "agent_died",
        "message": "a short-lived resident died",
        "agentId": "agent-transient",
    })

    diff = mod.diff_observation(data, data["previous"])
    assert diff["demographicFlow"]["confirmedDeaths"] == 0
    topics = mod.select_topics(diff)
    assert [topic["kind"] for topic in topics] == ["births", "deaths", "agent_died"]
    assert topics[2]["eventId"] == "evt-death-transient"


def test_runtime_out_of_window_death_event_is_not_treated_as_window_evidence():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [{
        "id": "evt-death-before-window",
        "tick": 30,
        "kind": "agent_died",
        "message": "an earlier death",
        "agentId": "agent-0",
    }]

    diff = mod.diff_observation(data, data["previous"])
    assert diff["demographicFlow"]["confirmedDeaths"] == 0
    assert diff["demographicFlow"]["coveredEventIds"] == ()
    topics = mod.select_topics(diff)
    assert any(topic["eventId"] == "evt-death-before-window" for topic in topics)


def test_runtime_demographic_flow_fails_closed_on_inconsistent_evidence():
    mod = runtime()

    duplicated = copy.deepcopy(load_fixture())
    duplicated["snapshot"]["agents"].append(copy.deepcopy(duplicated["snapshot"]["agents"][2]))
    with pytest.raises(ValueError, match="newcomers must be unique"):
        mod.diff_observation(duplicated, duplicated["previous"])

    future_birth = copy.deepcopy(load_fixture())
    for agent in future_birth["snapshot"]["agents"]:
        if agent["id"] == "agent-3":
            agent["birthTick"] = 43
    with pytest.raises(ValueError, match="birth tick is inconsistent"):
        mod.diff_observation(future_birth, future_birth["previous"])

    duplicated_death = copy.deepcopy(load_fixture())
    for index in range(2):
        duplicated_death["events"].append({
            "id": f"evt-death-duplicate-{index}",
            "tick": 42,
            "kind": "agent_died",
            "message": "agent-0 died",
            "agentId": "agent-0",
        })
    with pytest.raises(ValueError, match="must not duplicate"):
        mod.diff_observation(duplicated_death, duplicated_death["previous"])

    invalid_cause = copy.deepcopy(load_fixture())
    invalid_cause["events"] = [{
        "id": "evt-death-invalid-cause",
        "tick": 42,
        "kind": "agent_died",
        "message": "agent-0 died",
        "agentId": "agent-0",
        "data": {"cause": "mystery"},
    }]
    with pytest.raises(ValueError, match="death cause is invalid"):
        mod.diff_observation(invalid_cause, invalid_cause["previous"])


def test_runtime_topic_order_is_by_importance_not_input_order():
    """Selection must re-rank; upstream event order is not importance order."""

    mod = runtime()
    diff = {
        "tick": 50,
        "regionId": "garden-1",
        "populationLiving": 3,
        "populationDelta": 0,
        "births": 0,
        "deaths": 0,
        "hasDiffBasis": True,
        "unseenEvents": (
            {"id": "evt-low", "tick": 5, "kind": "agent_moved", "message": "moved"},
            {"id": "evt-high", "tick": 9, "kind": "trade_completed", "message": "traded"},
            # same score and tick as evt-b2, so eventId ascending breaks the tie
            {"id": "evt-b2", "tick": 7, "kind": "agent_conversation", "message": "b"},
            {"id": "evt-a1", "tick": 7, "kind": "agent_conversation", "message": "a"},
        ),
        "seenEventIds": (),
    }
    topics = mod.select_topics(diff)
    assert [topic["eventId"] for topic in topics] == ["evt-high", "evt-a1", "evt-b2"]
    assert [topic["score"] for topic in topics] == [
        mod.EVENT_KIND_WEIGHTS["trade_completed"],
        mod.EVENT_KIND_WEIGHTS["agent_conversation"],
        mod.EVENT_KIND_WEIGHTS["agent_conversation"],
    ]


def test_runtime_suppresses_events_already_introduced():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    seen = tuple(event["id"] for event in data["events"])
    diff = mod.diff_observation(data, data["previous"], seen)
    assert diff["unseenEvents"] == ()
    topics = mod.select_topics(diff)
    assert all(topic["eventId"] is None for topic in topics)
    assert [topic["kind"] for topic in topics] == ["births", "deaths"]


def test_runtime_reintroduced_topic_event_ids_are_appended_to_seen():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    updated = mod.update_seen_event_ids(("evt-old",), topics)
    assert "evt-old" in updated
    assert "evt-1" in updated
    assert len(updated) == len(set(updated))
    covered = mod.update_seen_event_ids(("evt-old",), topics, covered_event_ids=("evt-covered",))
    assert covered.index("evt-covered") < covered.index("evt-1")

    # The cap keeps the newest ids and drops the oldest (FIFO).
    capped = mod.update_seen_event_ids((f"evt-{i}" for i in range(600)), (), cap=500)
    assert len(capped) == 500
    assert capped[0] == "evt-100"
    assert capped[-1] == "evt-599"


def test_runtime_same_tick_observation_is_idempotent_and_change_free():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "metrics": dict(current["metrics"]),
        "livingAgentIds": list(current["livingAgentIds"]),
    }
    assert mod.should_persist(data, previous) is False
    diff = mod.diff_observation(data, previous, tuple(event["id"] for event in data["events"]))
    assert mod.has_changes(diff) is False
    assert mod.select_topics(diff) == ()
    assert mod.next_focus(diff) == ()


def test_runtime_record_is_saved_atomically_and_reloaded(tmp_path):
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=topics,
    )
    path = mod.save_record(tmp_path, record)
    assert path.name == mod.RECORD_FILENAME
    assert path.is_file()
    # No leftover temp file: the replace is the only visible write.
    assert not list(tmp_path.glob("*.tmp"))
    assert mod.load_record(tmp_path) == record
    assert record["schemaVersion"] == mod.RECORD_SCHEMA_VERSION
    assert record["seenEventIds"] == ["evt-1"]
    assert record["topicSeeds"][0]["eventId"] == "evt-1"
    assert mod.load_record(tmp_path / "missing") is None


def test_runtime_record_omits_unavailable_births_and_deaths(tmp_path):
    """Without a complete previous set the record must not invent integers."""

    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    assert diff["births"] is None and diff["deaths"] is None
    assert "births" not in record["metrics"]
    assert "deaths" not in record["metrics"]
    assert record["metrics"]["populationLiving"] == len(record["livingAgentIds"])


def test_runtime_draft_and_overlay_disclose_the_synthetic_source():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    focus = mod.next_focus(diff, topics)
    draft = mod.build_diary_draft(data, diff, topics, focus)
    assert draft["isSynthetic"] is True
    assert draft["topics"] and draft["lines"]
    assert all(topic["title"] for topic in draft["topics"])

    overlay = mod.render_overlay(draft)
    assert overlay["corner"] == mod.CORNER_ID
    assert overlay["isSynthetic"] is True
    assert overlay["tick"] == diff["tick"]
    assert len(overlay["topics"]) == len(topics)


def test_runtime_progression_start_and_topic_frames_match_the_status_overlay():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    overlay = mod.render_overlay(
        mod.build_diary_draft(data, diff, topics, mod.next_focus(diff, topics))
    )
    frames = mod.progress_frames(overlay)
    assert [frame["kind"] for frame in frames] == ["start", "topic", "topic", "topic", "end"]
    assert [frame["index"] for frame in frames] == list(range(len(frames)))
    assert all(frame["total"] == len(frames) for frame in frames)
    assert len(frames) <= mod.MAX_PROGRESS_FRAMES

    entry = mod.status_overlay_entry(overlay, frames)
    assert entry["totalFrames"] == len(frames)
    assert entry["startIndex"] == 0 and entry["endIndex"] == len(frames) - 1
    assert mod.validate_progression(overlay, frames) == entry


def test_runtime_progression_has_no_topic_frames_when_nothing_changed():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "metrics": dict(current["metrics"]),
        "livingAgentIds": list(current["livingAgentIds"]),
    }
    diff = mod.diff_observation(data, previous, tuple(e["id"] for e in data["events"]))
    overlay = mod.render_overlay(mod.build_diary_draft(data, diff, (), ()))
    frames = mod.progress_frames(overlay)
    assert [frame["kind"] for frame in frames] == ["start", "end"]
    assert mod.validate_progression(overlay, frames)


def test_runtime_progression_rejects_topic_frames_that_disagree_with_the_overlay():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)[:2]
    overlay = mod.render_overlay(mod.build_diary_draft(data, diff, topics, ()))

    frames = [dict(frame) for frame in mod.progress_frames(overlay)]
    extra = dict(frames[1])
    extra["key"] = "extra"
    frames.insert(2, extra)
    for index, frame in enumerate(frames):
        frame["index"] = index
        frame["total"] = len(frames)
    with pytest.raises(ValueError):
        mod.validate_progression(overlay, frames)


def test_runtime_rejects_observations_over_the_bounds():
    mod = runtime()
    data = load_fixture()

    oversized_snapshot = copy.deepcopy(data)
    oversized_snapshot["snapshot"]["blob"] = "x" * (mod.OBSERVATION_MAX_BYTES + 1)
    with pytest.raises(ValueError):
        mod.validate_observation(oversized_snapshot)

    too_many_events = copy.deepcopy(data)
    too_many_events["events"] = [
        {"id": f"evt-{i}", "tick": i, "kind": "agent_moved", "message": "m"}
        for i in range(mod.OBSERVATION_MAX_EVENTS_PER_RUN + 1)
    ]
    with pytest.raises(ValueError):
        mod.validate_observation(too_many_events)


def test_runtime_progression_rejects_an_empty_frame_set():
    mod = runtime()
    overlay = {
        "title": "AI文明観察日記",
        "isSynthetic": True,
        "tick": 1,
        "topics": [],
        "nextFocus": [],
    }
    with pytest.raises(ValueError):
        mod.validate_progression(overlay, [])
    with pytest.raises(ValueError):
        mod.status_overlay_entry(overlay, [])


def test_runtime_rejects_duplicate_event_ids():
    mod = runtime()
    data = load_fixture()
    data["events"][1]["id"] = data["events"][0]["id"]
    with pytest.raises(ValueError):
        mod.validate_observation(data)


def test_runtime_same_tick_introduces_remaining_events_across_reloads():
    """Regression for #2426 review P2: a same-tick introduced event must be
    persisted (keeping observedAt) instead of being re-selected forever."""

    mod = runtime()
    data = copy.deepcopy(load_fixture())
    events = [
        {"id": f"evt-{i}", "tick": i + 1, "kind": "trade_completed", "message": f"event {i}"}
        for i in range(4)
    ]
    data["events"] = events
    data["snapshot"]["events"] = events
    observed_at = "2026-10-17T00:00:00+09:00"

    import tempfile as _t
    from pathlib import Path as _P

    state_dir = _P(_t.mkdtemp())
    previous = None
    seen = ()

    # Run 1: 4 unseen -> 3 introduced, persisted.
    diff = mod.diff_observation(data, previous, seen)
    topics = mod.select_topics(diff)
    assert [t["eventId"] for t in topics] == ["evt-0", "evt-1", "evt-2"]
    assert mod.should_persist(data, previous) is True
    record = mod.build_record(
        data, observed_at=observed_at, source_base_url="https://example.org/moyogarden",
        diff=diff, topics=topics, seen_event_ids=seen,
    )
    assert record["observedAt"] == observed_at
    mod.save_record(state_dir, record)
    previous = record
    seen = tuple(record["seenEventIds"])
    assert seen == ("evt-0", "evt-1", "evt-2")

    assert len(record["journal"]) == 1
    assert [topic["title"] for topic in record["journal"][0]["topics"]] == ["event 0", "event 1", "event 2"]

    # Run 2: same tick -> 1 introduced, persisted, observedAt unchanged.
    loaded = mod.load_record(state_dir)
    seen2 = tuple(loaded["seenEventIds"])
    diff2 = mod.diff_observation(data, loaded, seen2)
    topics2 = mod.select_topics(diff2)
    assert [t["eventId"] for t in topics2] == ["evt-3"]
    assert mod.should_persist(data, loaded) is True
    record2 = mod.build_record(
        data, observed_at=observed_at, source_base_url="https://example.org/moyogarden",
        diff=diff2, topics=topics2, seen_event_ids=seen2,
    )
    assert record2["observedAt"] == observed_at
    assert [topic["title"] for topic in record2["journal"][0]["topics"]] == [
        "event 0", "event 1", "event 2", "event 3",
    ]
    mod.save_record(state_dir, record2)
    assert tuple(record2["seenEventIds"]) == ("evt-0", "evt-1", "evt-2", "evt-3")

    # Run 3: reload -> 0 introduced -> not persisted.
    loaded3 = mod.load_record(state_dir)
    seen3 = tuple(loaded3["seenEventIds"])
    diff3 = mod.diff_observation(data, loaded3, seen3)
    topics3 = mod.select_topics(diff3)
    assert topics3 == ()
    assert mod.should_persist(data, loaded3) is False


def test_runtime_exchange_activity_counts_only_public_events_inside_the_window():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {"id": "evt-before", "tick": 30, "kind": "trade_completed", "message": "before"},
        {"id": "evt-talk", "tick": 31, "kind": "agent_conversation", "message": "talk"},
        {"id": "evt-trade", "tick": 40, "kind": "trade_completed", "message": "trade"},
        {"id": "evt-failed", "tick": 42, "kind": "trade_failed", "message": "failed"},
        {"id": "evt-other", "tick": 41, "kind": "resource_gathered", "message": "other"},
    ]

    diff = mod.diff_observation(data, data["previous"])
    activity = diff["eventActivity"]
    assert {key: activity[key] for key in mod.OBSERVER_ACTIVITY_HISTORY_KEYS} == {
        "agentConversationEvents": 1,
        "tradeCompletedEvents": 1,
        "tradeFailedEvents": 1,
    }
    assert activity["classificationPresent"] is True
    assert activity["conversationTopicClassifiedEvents"] == 0
    assert all(activity[key] == 0 for key in mod.OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS)
    assert activity["tradeResourceClassifiedEvents"] == 0
    assert all(activity[key] == 0 for key in mod.OBSERVER_TRADE_RESOURCE_VOLUME_KEYS)
    assert activity["resourceGatheredEvents"] == 1
    assert activity["resourceGatheredClassifiedEvents"] == 0
    assert all(activity[key] == 0 for key in mod.OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS)
    assert activity["resourceDepletedEvents"] == 0
    assert activity["resourcesDepositedEvents"] == 0
    assert "会話・交易イベントが継続するか" in mod.next_focus(diff)

    first = mod.diff_observation(data, None)
    assert first["eventActivity"]["classificationPresent"] is False

    invalid = copy.deepcopy(data)
    invalid["events"][1]["tick"] = "31"
    with pytest.raises(ValueError, match="event tick is invalid"):
        mod.diff_observation(invalid, invalid["previous"])


def test_runtime_conversation_topic_activity_counts_fixed_enum_only():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {"id": "evt-before", "tick": 30, "kind": "agent_conversation", "data": {"topic": "trade"}},
        {"id": "evt-warning", "tick": 31, "kind": "agent_conversation", "data": {"topic": "warning"}},
        {"id": "evt-report", "tick": 32, "kind": "agent_conversation", "data": {"topic": "resource_report"}},
        {"id": "evt-shortage", "tick": 33, "kind": "agent_conversation", "data": {"topic": "supply_shortage"}},
        {"id": "evt-goal", "tick": 34, "kind": "agent_conversation", "data": {"topic": "goal"}},
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["agentConversationEvents"] == 4
    assert activity["conversationTopicClassifiedEvents"] == 4
    assert activity["conversationWarningEvents"] == 1
    assert activity["conversationResourceReportEvents"] == 1
    assert activity["conversationSupplyShortageEvents"] == 1
    assert activity["conversationGoalEvents"] == 1
    assert activity["conversationTradeEvents"] == 0

    unknown = copy.deepcopy(data)
    unknown["events"][1]["data"]["topic"] = "freeform"
    with pytest.raises(ValueError, match="conversation event topic is invalid"):
        mod.diff_observation(unknown, unknown["previous"])

    malformed = copy.deepcopy(data)
    malformed["events"][1]["data"] = ["warning"]
    with pytest.raises(ValueError, match="conversation event data is invalid"):
        mod.diff_observation(malformed, malformed["previous"])


def test_runtime_trade_resource_activity_sums_fixed_resource_kind_amounts_only():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {
            "id": "evt-before",
            "tick": 30,
            "kind": "trade_completed",
            "message": "before",
            "data": {
                "offer": {"wood": 9, "stone": 0, "food": 0},
                "request": {"wood": 0, "stone": 9, "food": 0},
            },
        },
        {
            "id": "evt-trade",
            "tick": 31,
            "kind": "trade_completed",
            "message": "trade",
            "data": {
                "targetAgentId": "agent-secret",
                "offer": {"wood": 1, "stone": 2, "food": 3},
                "request": {"wood": 4, "stone": 5, "food": 6},
            },
        },
        {
            "id": "evt-legacy",
            "tick": 32,
            "kind": "trade_completed",
            "message": "legacy",
        },
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["tradeCompletedEvents"] == 2
    assert activity["tradeResourceClassifiedEvents"] == 1
    assert {key: activity[key] for key in mod.OBSERVER_TRADE_RESOURCE_VOLUME_KEYS} == {
        "tradeOfferWood": 1,
        "tradeOfferStone": 2,
        "tradeOfferFood": 3,
        "tradeRequestWood": 4,
        "tradeRequestStone": 5,
        "tradeRequestFood": 6,
    }

    malformed = copy.deepcopy(data)
    malformed["events"][1]["data"]["offer"]["wood"] = -1
    with pytest.raises(ValueError, match="trade event offer resource amount is invalid"):
        mod.diff_observation(malformed, malformed["previous"])

    incomplete = copy.deepcopy(data)
    del incomplete["events"][1]["data"]["request"]["food"]
    with pytest.raises(ValueError, match="trade event request resources are invalid"):
        mod.diff_observation(incomplete, incomplete["previous"])

    malformed_data = copy.deepcopy(data)
    malformed_data["events"][1]["data"] = []
    with pytest.raises(ValueError, match="trade event data is invalid"):
        mod.diff_observation(malformed_data, malformed_data["previous"])


def test_runtime_resource_flow_activity_sums_fixed_kinds_without_positions_or_actors():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {
            "id": "evt-before", "tick": 30, "kind": "resource_gathered", "message": "before",
            "data": {"resource": "wood", "amount": 9},
        },
        {
            "id": "evt-gather", "tick": 31, "kind": "resource_gathered", "message": "raw actor text",
            "agentId": "agent-secret", "position": {"x": 9, "y": 9},
            "data": {"resource": "wood", "amount": 2},
        },
        {
            "id": "evt-depleted", "tick": 32, "kind": "resource_depleted", "message": "depleted",
            "position": {"x": 8, "y": 8}, "data": {"resource": "stone"},
        },
        {
            "id": "evt-deposit", "tick": 33, "kind": "resources_deposited", "message": "deposited",
            "agentId": "agent-secret", "position": {"x": 7, "y": 7},
            "data": {"deposited": {"wood": 1, "stone": 0, "food": 2}},
        },
        {"id": "evt-legacy", "tick": 34, "kind": "resource_gathered", "message": "legacy"},
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["resourceGatheredEvents"] == 2
    assert activity["resourceGatheredClassifiedEvents"] == 1
    assert {key: activity[key] for key in mod.OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS} == {
        "resourceGatheredWood": 2,
        "resourceGatheredStone": 0,
        "resourceGatheredFood": 0,
    }
    assert activity["resourceDepletedEvents"] == 1
    assert activity["resourceDepletedClassifiedEvents"] == 1
    assert {key: activity[key] for key in mod.OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS} == {
        "resourceDepletedWood": 0,
        "resourceDepletedStone": 1,
        "resourceDepletedFood": 0,
    }
    assert activity["resourcesDepositedEvents"] == 1
    assert activity["resourcesDepositedClassifiedEvents"] == 1
    assert {key: activity[key] for key in mod.OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS} == {
        "resourcesDepositedWood": 1,
        "resourcesDepositedStone": 0,
        "resourcesDepositedFood": 2,
    }
    assert "agent-secret" not in json.dumps(activity)
    assert "position" not in activity

    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert latest["resourceGatheredWood"] == 2
    assert latest["resourceDepletedStone"] == 1
    assert latest["resourcesDepositedFood"] == 2

    zero_gather = copy.deepcopy(data)
    zero_gather["events"][1]["data"]["amount"] = 0
    with pytest.raises(ValueError, match="resource flow event gathered amount is invalid"):
        mod.diff_observation(zero_gather, zero_gather["previous"])

    unknown_depleted = copy.deepcopy(data)
    unknown_depleted["events"][2]["data"]["resource"] = "gold"
    with pytest.raises(ValueError, match="resource flow event depleted resource kind is invalid"):
        mod.diff_observation(unknown_depleted, unknown_depleted["previous"])

    incomplete_deposit = copy.deepcopy(data)
    del incomplete_deposit["events"][3]["data"]["deposited"]["food"]
    with pytest.raises(ValueError, match="resource flow event deposited resources are invalid"):
        mod.diff_observation(incomplete_deposit, incomplete_deposit["previous"])

    zero_deposit = copy.deepcopy(data)
    zero_deposit["events"][3]["data"]["deposited"] = {"wood": 0, "stone": 0, "food": 0}
    with pytest.raises(ValueError, match="resource flow event deposited total is invalid"):
        mod.diff_observation(zero_deposit, zero_deposit["previous"])


def test_runtime_construction_activity_counts_fixed_types_without_ids_or_positions():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {
            "id": "evt-before", "tick": 30, "kind": "construction_started", "message": "before",
            "data": {"structureType": "camp"},
        },
        {
            "id": "evt-start", "tick": 31, "kind": "construction_started", "message": "raw actor text",
            "agentId": "agent-secret", "position": {"x": 9, "y": 9},
            "data": {"structureId": "structure-secret", "structureType": "camp"},
        },
        {
            "id": "evt-progress", "tick": 32, "kind": "construction_progress", "message": "progress",
            "agentId": "agent-secret", "position": {"x": 8, "y": 8},
            "data": {"structureId": "structure-secret", "progress": 4},
        },
        {
            "id": "evt-complete", "tick": 33, "kind": "construction_completed", "message": "completed",
            "agentId": "agent-secret", "position": {"x": 7, "y": 7},
            "data": {"structureId": "structure-secret", "structureType": "market"},
        },
        {"id": "evt-legacy", "tick": 34, "kind": "construction_started", "message": "legacy"},
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["constructionStartedEvents"] == 2
    assert activity["constructionStartedClassifiedEvents"] == 1
    assert activity["constructionStartedCampEvents"] == 1
    assert activity["constructionStartedMarketEvents"] == 0
    assert activity["constructionProgressEvents"] == 1
    assert activity["constructionCompletedEvents"] == 1
    assert activity["constructionCompletedClassifiedEvents"] == 1
    assert activity["constructionCompletedMarketEvents"] == 1
    assert activity["constructionCompletedCampEvents"] == 0
    assert "agent-secret" not in json.dumps(activity)
    assert "structure-secret" not in json.dumps(activity)
    assert "position" not in activity

    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert latest["constructionStartedCampEvents"] == 1
    assert latest["constructionProgressEvents"] == 1
    assert latest["constructionCompletedMarketEvents"] == 1

    unknown_type = copy.deepcopy(data)
    unknown_type["events"][1]["data"]["structureType"] = "castle"
    with pytest.raises(ValueError, match="construction event constructionStartedEvents structure type is invalid"):
        mod.diff_observation(unknown_type, unknown_type["previous"])

    malformed_progress = copy.deepcopy(data)
    malformed_progress["events"][2]["data"]["progress"] = "4"
    with pytest.raises(ValueError, match="construction event progress is invalid"):
        mod.diff_observation(malformed_progress, malformed_progress["previous"])

    malformed_data = copy.deepcopy(data)
    malformed_data["events"][1]["data"] = []
    with pytest.raises(ValueError, match="construction event data is invalid"):
        mod.diff_observation(malformed_data, malformed_data["previous"])


def test_runtime_pregnancy_loss_activity_counts_fixed_outcomes_and_causes_only():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {
            "id": "evt-before", "tick": 30, "kind": "pregnancy_lost", "message": "before",
            "data": {"outcome": "gestational_parent_died", "parentDeathCause": "natural_lifespan"},
        },
        {
            "id": "evt-loss", "tick": 31, "kind": "pregnancy_lost", "message": "raw parent text",
            "agentId": "parent-secret", "position": {"x": 9, "y": 9},
            "data": {
                "outcome": "gestational_parent_died",
                "parentId": "parent-secret",
                "partnerId": "partner-secret",
                "conceivedAtTick": 1,
                "position": {"x": 9, "y": 9},
                "parentDeathCause": "starvation",
            },
        },
        {
            "id": "evt-loss-two", "tick": 32, "kind": "pregnancy_lost", "message": "loss",
            "agentId": "parent-secret-2",
            "data": {"outcome": "gestational_parent_died"},
        },
        {"id": "evt-legacy", "tick": 33, "kind": "pregnancy_lost", "message": "legacy"},
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["pregnancyLostEvents"] == 3
    assert activity["pregnancyLostOutcomeClassifiedEvents"] == 2
    assert activity["pregnancyLostGestationalParentDiedEvents"] == 2
    assert activity["pregnancyLostDeathCauseClassifiedEvents"] == 1
    assert activity["pregnancyLostNaturalLifespanEvents"] == 0
    assert activity["pregnancyLostBasalFoodDeficitEvents"] == 0
    assert activity["pregnancyLostStarvationEvents"] == 1
    pregnancy_keys = {key: value for key, value in activity.items() if key.startswith("pregnancyLost")}
    assert "parent-secret" not in json.dumps(pregnancy_keys)
    assert "partner-secret" not in json.dumps(pregnancy_keys)
    assert "position" not in json.dumps(pregnancy_keys)
    assert "conceivedAtTick" not in json.dumps(pregnancy_keys)

    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert latest["pregnancyLostEvents"] == 3
    assert latest["pregnancyLostGestationalParentDiedEvents"] == 2
    assert latest["pregnancyLostStarvationEvents"] == 1

    missing_outcome = copy.deepcopy(data)
    del missing_outcome["events"][1]["data"]["outcome"]
    missing_outcome_activity = mod.diff_observation(missing_outcome, missing_outcome["previous"])["eventActivity"]
    assert missing_outcome_activity["pregnancyLostOutcomeClassifiedEvents"] == 1

    unknown_outcome = copy.deepcopy(data)
    unknown_outcome["events"][1]["data"]["outcome"] = "miscarriage"
    with pytest.raises(ValueError, match="pregnancy loss event outcome is invalid"):
        mod.diff_observation(unknown_outcome, unknown_outcome["previous"])

    unknown_cause = copy.deepcopy(data)
    unknown_cause["events"][1]["data"]["parentDeathCause"] = "conflict"
    with pytest.raises(ValueError, match="pregnancy loss parent death cause is invalid"):
        mod.diff_observation(unknown_cause, unknown_cause["previous"])

    malformed_data = copy.deepcopy(data)
    malformed_data["events"][1]["data"] = []
    with pytest.raises(ValueError, match="pregnancy loss event data is invalid"):
        mod.diff_observation(malformed_data, malformed_data["previous"])


def test_runtime_intervention_activity_counts_autonomy_and_goal_events_only():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {
            "id": "evt-before", "tick": 30, "kind": "autonomy_changed", "message": "before",
            "data": {"enabled": True},
        },
        {
            "id": "evt-autonomy-on", "tick": 31, "kind": "autonomy_changed", "message": "raw agent name",
            "agentId": "agent-secret", "position": {"x": 9, "y": 9},
            "data": {"enabled": True},
        },
        {
            "id": "evt-autonomy-off", "tick": 32, "kind": "autonomy_changed", "message": "off",
            "agentId": "agent-secret-2", "data": {"enabled": False},
        },
        {"id": "evt-autonomy-legacy", "tick": 33, "kind": "autonomy_changed", "message": "legacy"},
        {
            "id": "evt-goal", "tick": 34, "kind": "goal_changed",
            "message": "agent-secret received a new goal: secret goal text",
            "agentId": "agent-secret", "position": {"x": 8, "y": 8},
        },
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["autonomyChangedEvents"] == 3
    assert activity["autonomyChangedClassifiedEvents"] == 2
    assert activity["autonomyEnabledEvents"] == 1
    assert activity["autonomyDisabledEvents"] == 1
    assert activity["goalChangedEvents"] == 1
    intervention_keys = {
        key: value for key, value in activity.items()
        if key.startswith(("autonomy", "goalChanged"))
    }
    assert "agent-secret" not in json.dumps(intervention_keys)
    assert "secret goal text" not in json.dumps(intervention_keys)
    assert "position" not in json.dumps(intervention_keys)

    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert latest["autonomyChangedEvents"] == 3
    assert latest["autonomyChangedClassifiedEvents"] == 2
    assert latest["autonomyEnabledEvents"] == 1
    assert latest["autonomyDisabledEvents"] == 1
    assert latest["goalChangedEvents"] == 1

    malformed_data = copy.deepcopy(data)
    malformed_data["events"][1]["data"] = []
    with pytest.raises(ValueError, match="autonomy change event data is invalid"):
        mod.diff_observation(malformed_data, malformed_data["previous"])

    malformed_enabled = copy.deepcopy(data)
    malformed_enabled["events"][1]["data"]["enabled"] = "true"
    with pytest.raises(ValueError, match="autonomy change event data is invalid"):
        mod.diff_observation(malformed_enabled, malformed_enabled["previous"])


def test_intervention_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        "births": 0,
        "deaths": 0,
        "autonomyChangedEvents": 3,
        "autonomyChangedClassifiedEvents": 2,
        "autonomyEnabledEvents": 1,
        "autonomyDisabledEvents": 1,
        "goalChangedEvents": 2,
    }
    assert mod.validate_metrics_history([valid])[0]["autonomyChangedEvents"] == 3

    incomplete = dict(valid)
    del incomplete["autonomyDisabledEvents"]
    with pytest.raises(ValueError, match="intervention activity is incomplete"):
        mod.validate_metrics_history([incomplete])

    excessive = dict(valid, autonomyChangedClassifiedEvents=4, autonomyEnabledEvents=2, autonomyDisabledEvents=2)
    with pytest.raises(ValueError, match="intervention counts exceed their events"):
        mod.validate_metrics_history([excessive])

    inconsistent = dict(valid, autonomyDisabledEvents=0)
    with pytest.raises(ValueError, match="intervention autonomy counts are inconsistent"):
        mod.validate_metrics_history([inconsistent])


def test_runtime_mortality_activity_counts_fixed_causes_and_life_stages_only():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = [
        {
            "id": "evt-before", "tick": 30, "kind": "agent_died", "message": "before",
            "data": {"cause": "natural_lifespan", "lifeStage": "elder"},
        },
        {
            "id": "evt-death", "tick": 31, "kind": "agent_died", "message": "raw actor text",
            "agentId": "agent-secret-1", "position": {"x": 9, "y": 9},
            "data": {"cause": "natural_lifespan", "lifeStage": "elder", "position": {"x": 9, "y": 9}},
        },
        {
            "id": "evt-starved", "tick": 32, "kind": "agent_died", "message": "starved",
            "agentId": "agent-secret-2", "position": {"x": 8, "y": 8},
            "data": {"cause": "starvation"},
        },
        {"id": "evt-legacy", "tick": 33, "kind": "agent_died", "message": "legacy", "agentId": "agent-secret-3"},
    ]

    activity = mod.diff_observation(data, data["previous"])["eventActivity"]
    assert activity["agentDiedEvents"] == 3
    assert activity["agentDiedCauseClassifiedEvents"] == 2
    assert activity["agentDiedNaturalLifespanEvents"] == 1
    assert activity["agentDiedBasalFoodDeficitEvents"] == 0
    assert activity["agentDiedStarvationEvents"] == 1
    assert activity["agentDiedLifeStageClassifiedEvents"] == 1
    assert activity["agentDiedInfantEvents"] == 0
    assert activity["agentDiedJuvenileEvents"] == 0
    assert activity["agentDiedAdultEvents"] == 0
    assert activity["agentDiedElderEvents"] == 1
    assert "agent-secret" not in json.dumps(activity)
    assert "position" not in activity

    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert latest["agentDiedEvents"] == 3
    assert latest["agentDiedNaturalLifespanEvents"] == 1
    assert latest["agentDiedElderEvents"] == 1

    missing_cause = copy.deepcopy(data)
    del missing_cause["events"][1]["data"]["cause"]
    missing_cause_activity = mod.diff_observation(missing_cause, missing_cause["previous"])["eventActivity"]
    assert missing_cause_activity["agentDiedCauseClassifiedEvents"] == 1

    unknown_cause = copy.deepcopy(data)
    unknown_cause["events"][1]["data"]["cause"] = "conflict"
    with pytest.raises(ValueError, match="agent death event cause is invalid"):
        mod.diff_observation(unknown_cause, unknown_cause["previous"])

    unknown_stage = copy.deepcopy(data)
    unknown_stage["events"][1]["data"]["lifeStage"] = "child"
    with pytest.raises(ValueError, match="agent death event life stage is invalid"):
        mod.diff_observation(unknown_stage, unknown_stage["previous"])

    malformed_data = copy.deepcopy(data)
    malformed_data["events"][1]["data"] = []
    with pytest.raises(ValueError, match="agent death event data is invalid"):
        mod.diff_observation(malformed_data, malformed_data["previous"])


def test_runtime_exchange_activity_history_is_stored_bounded_and_fail_closed():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_ACTIVITY_HISTORY_KEYS} == {
        "agentConversationEvents": 1,
        "tradeCompletedEvents": 0,
        "tradeFailedEvents": 0,
    }
    assert latest["conversationTopicClassifiedEvents"] == 0
    assert all(latest[key] == 0 for key in mod.OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS)
    assert latest["tradeResourceClassifiedEvents"] == 0
    assert all(latest[key] == 0 for key in mod.OBSERVER_TRADE_RESOURCE_VOLUME_KEYS)
    assert latest["resourceGatheredEvents"] == 1
    assert latest["resourceGatheredClassifiedEvents"] == 0
    assert all(key in latest for key in mod.OBSERVER_RESOURCE_FLOW_HISTORY_KEYS)

    base_point = {
        "tick": 1,
        "observedAt": "2026-10-16T00:00:00+09:00",
        "populationLiving": 3,
        "births": 0,
        "deaths": 0,
    }
    partial = dict(base_point, agentConversationEvents=1)
    with pytest.raises(ValueError, match="exchange activity is incomplete"):
        mod.validate_metrics_history([partial])

    excessive = dict(
        base_point,
        agentConversationEvents=mod.OBSERVATION_MAX_EVENTS_PER_RUN,
        tradeCompletedEvents=1,
        tradeFailedEvents=0,
    )
    with pytest.raises(ValueError, match="exceeds the event bound"):
        mod.validate_metrics_history([excessive])

    valid = dict(
        base_point,
        agentConversationEvents=2,
        tradeCompletedEvents=1,
        tradeFailedEvents=0,
    )
    assert mod.validate_metrics_history([valid])[0]["tradeCompletedEvents"] == 1

    topic_counts = dict.fromkeys(mod.OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS, 0)
    topic_counts["conversationWarningEvents"] = 1
    topic_counts["conversationResourceReportEvents"] = 1
    valid_topics = dict(valid, conversationTopicClassifiedEvents=2, **topic_counts)
    assert mod.validate_metrics_history([valid_topics])[0]["conversationWarningEvents"] == 1

    partial_topic = copy.deepcopy(valid_topics)
    del partial_topic["conversationGoalEvents"]
    with pytest.raises(ValueError, match="conversation topic activity is incomplete"):
        mod.validate_metrics_history([partial_topic])

    inconsistent_topic = copy.deepcopy(valid_topics)
    inconsistent_topic["conversationGoalEvents"] = 1
    with pytest.raises(ValueError, match="conversation topic counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_topic])

    excessive_topic = copy.deepcopy(valid_topics)
    excessive_topic["agentConversationEvents"] = 1
    with pytest.raises(ValueError, match="conversation topic counts exceed conversation events"):
        mod.validate_metrics_history([excessive_topic])

    trade_volumes = dict.fromkeys(mod.OBSERVER_TRADE_RESOURCE_VOLUME_KEYS, 0)
    trade_volumes["tradeOfferFood"] = 2
    trade_volumes["tradeRequestStone"] = 1
    valid_trade = dict(valid, tradeResourceClassifiedEvents=1, **trade_volumes)
    assert mod.validate_metrics_history([valid_trade])[0]["tradeOfferFood"] == 2

    partial_trade = copy.deepcopy(valid_trade)
    del partial_trade["tradeRequestFood"]
    with pytest.raises(ValueError, match="trade resource activity is incomplete"):
        mod.validate_metrics_history([partial_trade])

    excessive_trade = copy.deepcopy(valid_trade)
    excessive_trade["tradeCompletedEvents"] = 0
    with pytest.raises(ValueError, match="trade resource counts exceed completed trades"):
        mod.validate_metrics_history([excessive_trade])

    inconsistent_trade = copy.deepcopy(valid_trade)
    inconsistent_trade["tradeOfferFood"] = mod.OBSERVER_AGENT_CAPACITY_MAX + 1
    with pytest.raises(ValueError, match="trade resource volumes are inconsistent"):
        mod.validate_metrics_history([inconsistent_trade])

    topic_without_activity = copy.deepcopy(valid_topics)
    for key in mod.OBSERVER_ACTIVITY_HISTORY_KEYS:
        del topic_without_activity[key]
    with pytest.raises(ValueError, match="conversation topic activity is incomplete"):
        mod.validate_metrics_history([topic_without_activity])

    trade_without_activity = copy.deepcopy(valid_trade)
    for key in mod.OBSERVER_ACTIVITY_HISTORY_KEYS:
        del trade_without_activity[key]
    with pytest.raises(ValueError, match="trade resource activity is incomplete"):
        mod.validate_metrics_history([trade_without_activity])

    flow_values = dict.fromkeys(mod.OBSERVER_RESOURCE_FLOW_HISTORY_KEYS, 0)
    flow_values.update({
        "resourceGatheredEvents": 2,
        "resourceGatheredClassifiedEvents": 1,
        "resourceGatheredWood": 2,
        "resourceDepletedEvents": 1,
        "resourceDepletedClassifiedEvents": 1,
        "resourceDepletedStone": 1,
        "resourcesDepositedEvents": 1,
        "resourcesDepositedClassifiedEvents": 1,
        "resourcesDepositedFood": 2,
    })
    valid_flow = dict(valid, **flow_values)
    assert mod.validate_metrics_history([valid_flow])[0]["resourceGatheredWood"] == 2

    partial_flow = copy.deepcopy(valid_flow)
    del partial_flow["resourcesDepositedFood"]
    with pytest.raises(ValueError, match="resource flow activity is incomplete"):
        mod.validate_metrics_history([partial_flow])

    excessive_flow = copy.deepcopy(valid_flow)
    excessive_flow["resourceGatheredClassifiedEvents"] = 3
    with pytest.raises(ValueError, match="resource flow counts exceed their events"):
        mod.validate_metrics_history([excessive_flow])

    inconsistent_volume = copy.deepcopy(valid_flow)
    inconsistent_volume["resourceGatheredWood"] = mod.OBSERVER_AGENT_CAPACITY_MAX + 1
    with pytest.raises(ValueError, match="resource flow volumes are inconsistent"):
        mod.validate_metrics_history([inconsistent_volume])

    missing_volume = copy.deepcopy(valid_flow)
    missing_volume["resourceGatheredWood"] = 0
    with pytest.raises(ValueError, match="resource flow volumes are inconsistent"):
        mod.validate_metrics_history([missing_volume])

    inconsistent_depletion = copy.deepcopy(valid_flow)
    inconsistent_depletion["resourceDepletedStone"] = 0
    with pytest.raises(ValueError, match="resource depletion counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_depletion])

    construction_values = dict.fromkeys(mod.OBSERVER_CONSTRUCTION_HISTORY_KEYS, 0)
    construction_values.update({
        "constructionStartedEvents": 2,
        "constructionStartedClassifiedEvents": 1,
        "constructionStartedCampEvents": 1,
        "constructionProgressEvents": 3,
        "constructionCompletedEvents": 1,
        "constructionCompletedClassifiedEvents": 1,
        "constructionCompletedMarketEvents": 1,
    })
    valid_construction = dict(valid, **construction_values)
    assert mod.validate_metrics_history([valid_construction])[0]["constructionStartedCampEvents"] == 1

    partial_construction = copy.deepcopy(valid_construction)
    del partial_construction["constructionCompletedMarketEvents"]
    with pytest.raises(ValueError, match="construction activity is incomplete"):
        mod.validate_metrics_history([partial_construction])

    excessive_construction = copy.deepcopy(valid_construction)
    excessive_construction["constructionStartedClassifiedEvents"] = 3
    with pytest.raises(ValueError, match="construction counts exceed their events"):
        mod.validate_metrics_history([excessive_construction])

    inconsistent_construction = copy.deepcopy(valid_construction)
    inconsistent_construction["constructionStartedCampEvents"] = 0
    with pytest.raises(ValueError, match="construction type counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_construction])

    mortality_values = dict.fromkeys(mod.OBSERVER_MORTALITY_HISTORY_KEYS, 0)
    mortality_values.update({
        "agentDiedEvents": 2,
        "agentDiedCauseClassifiedEvents": 2,
        "agentDiedNaturalLifespanEvents": 1,
        "agentDiedStarvationEvents": 1,
        "agentDiedLifeStageClassifiedEvents": 1,
        "agentDiedElderEvents": 1,
    })
    valid_mortality = dict(valid, **mortality_values)
    assert mod.validate_metrics_history([valid_mortality])[0]["agentDiedNaturalLifespanEvents"] == 1

    partial_mortality = copy.deepcopy(valid_mortality)
    del partial_mortality["agentDiedElderEvents"]
    with pytest.raises(ValueError, match="mortality activity is incomplete"):
        mod.validate_metrics_history([partial_mortality])

    excessive_mortality = copy.deepcopy(valid_mortality)
    excessive_mortality["agentDiedCauseClassifiedEvents"] = 3
    with pytest.raises(ValueError, match="mortality counts exceed their events"):
        mod.validate_metrics_history([excessive_mortality])

    inconsistent_mortality = copy.deepcopy(valid_mortality)
    inconsistent_mortality["agentDiedNaturalLifespanEvents"] = 0
    with pytest.raises(ValueError, match="mortality cause counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_mortality])

    inconsistent_stage = copy.deepcopy(valid_mortality)
    inconsistent_stage["agentDiedElderEvents"] = 0
    with pytest.raises(ValueError, match="mortality life stage counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_stage])


    pregnancy_loss_values = dict.fromkeys(mod.OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS, 0)
    pregnancy_loss_values.update({
        "pregnancyLostEvents": 2,
        "pregnancyLostOutcomeClassifiedEvents": 2,
        "pregnancyLostGestationalParentDiedEvents": 2,
        "pregnancyLostDeathCauseClassifiedEvents": 1,
        "pregnancyLostStarvationEvents": 1,
    })
    valid_pregnancy_loss = dict(valid, **pregnancy_loss_values)
    assert mod.validate_metrics_history([valid_pregnancy_loss])[0]["pregnancyLostGestationalParentDiedEvents"] == 2

    partial_pregnancy_loss = copy.deepcopy(valid_pregnancy_loss)
    del partial_pregnancy_loss["pregnancyLostStarvationEvents"]
    with pytest.raises(ValueError, match="pregnancy loss activity is incomplete"):
        mod.validate_metrics_history([partial_pregnancy_loss])

    excessive_pregnancy_loss = copy.deepcopy(valid_pregnancy_loss)
    excessive_pregnancy_loss["pregnancyLostOutcomeClassifiedEvents"] = 3
    with pytest.raises(ValueError, match="pregnancy loss counts exceed their events"):
        mod.validate_metrics_history([excessive_pregnancy_loss])

    inconsistent_outcome = copy.deepcopy(valid_pregnancy_loss)
    inconsistent_outcome["pregnancyLostGestationalParentDiedEvents"] = 1
    with pytest.raises(ValueError, match="pregnancy loss outcome counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_outcome])

    inconsistent_cause = copy.deepcopy(valid_pregnancy_loss)
    inconsistent_cause["pregnancyLostStarvationEvents"] = 0
    with pytest.raises(ValueError, match="pregnancy loss death cause counts are inconsistent"):
        mod.validate_metrics_history([inconsistent_cause])


    lineage_values = dict.fromkeys(mod.OBSERVER_LINEAGE_HISTORY_KEYS, 0)
    lineage_values.update({
        "lineageRecords": 3,
        "lineageParentedAgents": 2,
        "lineageMaxGeneration": 2,
        "lineageFamilyGroups": 1,
        "lineageLargestSiblingGroup": 2,
        "lineagePregnancies": 1,
        "lineageInfantAgents": 1,
        "lineageJuvenileAgents": 1,
        "lineageAdultAgents": 1,
    })
    valid_lineage = dict(valid, **lineage_values)
    assert mod.validate_metrics_history([valid_lineage])[0]["lineageMaxGeneration"] == 2

    partial_lineage = copy.deepcopy(valid_lineage)
    del partial_lineage["lineageAdultAgents"]
    with pytest.raises(ValueError, match="lineage census is incomplete"):
        mod.validate_metrics_history([partial_lineage])

    wrong_stage_sum = copy.deepcopy(valid_lineage)
    wrong_stage_sum["lineageAdultAgents"] = 0
    with pytest.raises(ValueError, match="lineage life stages do not match its population"):
        mod.validate_metrics_history([wrong_stage_sum])

    inconsistent_lineage_family = copy.deepcopy(valid_lineage)
    inconsistent_lineage_family["lineageFamilyGroups"] = 3
    with pytest.raises(ValueError, match="lineage family counts exceed parented agents"):
        mod.validate_metrics_history([inconsistent_lineage_family])

    inconsistent_lineage_generation = copy.deepcopy(valid_lineage)
    inconsistent_lineage_generation["lineageRecords"] = 0
    with pytest.raises(ValueError, match="lineage generation is inconsistent"):
        mod.validate_metrics_history([inconsistent_lineage_generation])


def test_runtime_metrics_history_is_seeded_appended_and_not_duplicated():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    previous = copy.deepcopy(data["previous"])
    previous["observedAt"] = "2026-10-16T00:00:00+09:00"

    diff = mod.diff_observation(data, previous)
    assert [entry["tick"] for entry in diff["metricsHistory"]] == [30]
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    assert [entry["tick"] for entry in record["metricsHistory"]] == [30, 42]
    assert record["metricsHistory"][-1]["populationLiving"] == record["metrics"]["populationLiving"]
    assert record["metricsHistory"][-1]["births"] == diff["births"]
    assert {key: record["metricsHistory"][-1][key] for key in mod.OBSERVER_FLOW_HISTORY_KEYS} == {
        "newborns": 2,
        "arrivals": 0,
        "confirmedDeaths": 0,
        "unattributedDepartures": 2,
    }

    same_tick_diff = mod.diff_observation(data, record)
    same_tick_record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert [entry["tick"] for entry in same_tick_record["metricsHistory"]] == [30, 42]


def test_runtime_metrics_history_is_bounded_and_fail_closed():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    previous = copy.deepcopy(data["previous"])
    previous["observedAt"] = "2026-10-16T00:00:00+09:00"
    previous["metricsHistory"] = [
        {"tick": tick, "observedAt": "2026-10-16T00:00:00+09:00", "populationLiving": 3}
        for tick in range(1, mod.OBSERVER_METRICS_HISTORY_CAP + 1)
    ]

    diff = mod.diff_observation(data, previous)
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    assert len(record["metricsHistory"]) == mod.OBSERVER_METRICS_HISTORY_CAP
    assert record["metricsHistory"][0]["tick"] == 2
    assert record["metricsHistory"][-1]["tick"] == 42

    malformed = copy.deepcopy(previous)
    malformed["metricsHistory"] = [
        {"tick": 2, "observedAt": "2026-10-16T00:00:00+09:00", "populationLiving": 3},
        {"tick": 2, "observedAt": "2026-10-16T01:00:00+09:00", "populationLiving": 3},
    ]
    with pytest.raises(ValueError):
        mod.diff_observation(data, malformed)

    inconsistent = copy.deepcopy(previous)
    inconsistent["metricsHistory"] = [
        {"tick": 1, "observedAt": "2026-10-16T00:00:00+09:00", "populationLiving": 3},
        {
            "tick": 2,
            "observedAt": "2026-10-16T01:00:00+09:00",
            "populationLiving": 4,
            "births": 0,
            "deaths": 0,
        },
    ]
    with pytest.raises(ValueError):
        mod.diff_observation(data, inconsistent)

    partial_flow = copy.deepcopy(previous)
    partial_flow["metricsHistory"] = [
        {
            "tick": 1,
            "observedAt": "2026-10-16T00:00:00+09:00",
            "populationLiving": 3,
            "births": 1,
            "deaths": 1,
            "newborns": 1,
            "arrivals": 0,
        },
    ]
    with pytest.raises(ValueError, match="demographic flow is incomplete"):
        mod.diff_observation(data, partial_flow)

    inconsistent_flow = copy.deepcopy(previous)
    inconsistent_flow["metricsHistory"] = [
        {
            "tick": 1,
            "observedAt": "2026-10-16T00:00:00+09:00",
            "populationLiving": 3,
            "births": 1,
            "deaths": 1,
            "newborns": 0,
            "arrivals": 0,
            "confirmedDeaths": 1,
            "unattributedDepartures": 0,
        },
    ]
    with pytest.raises(ValueError, match="arrivals do not match"):
        mod.diff_observation(data, inconsistent_flow)

    valid_flow = copy.deepcopy(previous)
    valid_flow["metricsHistory"] = [
        {
            "tick": 1,
            "observedAt": "2026-10-16T00:00:00+09:00",
            "populationLiving": 3,
            "births": 1,
            "deaths": 1,
            "newborns": 1,
            "arrivals": 0,
            "confirmedDeaths": 1,
            "unattributedDepartures": 0,
        },
    ]
    assert mod.diff_observation(data, valid_flow)["metricsHistory"]

    regressed = copy.deepcopy(data)
    regressed["snapshot"]["tick"] = 1
    with pytest.raises(ValueError):
        mod.diff_observation(regressed, previous)


def test_runtime_weekly_summary_uses_only_the_last_seven_days():
    mod = runtime()
    journal = [
        {
            "tick": 1,
            "observedAt": "2026-12-01T00:00:00+09:00",
            "populationLiving": 10,
            "topics": [{"kind": "world_started", "title": "古い出来事"}],
        },
        {
            "tick": 2,
            "observedAt": "2026-12-07T00:00:00+09:00",
            "populationLiving": 12,
            "populationDelta": 2,
            "births": 2,
            "deaths": 0,
            "topics": [{"kind": "births", "title": "新しい個体が現れた"}],
        },
        {
            "tick": 3,
            "observedAt": "2026-12-08T00:00:00+09:00",
            "populationLiving": 11,
            "populationDelta": -1,
            "births": 0,
            "deaths": 1,
            "topics": [{"kind": "deaths", "title": "個体が観測から消えた"}],
        },
    ]

    lines = mod.weekly_summary(journal, "2026-12-08T01:00:00+09:00")
    assert lines == (
        "直近7日の観測2件（tick 2→3）。人口は12体から11体（-1）。",
        "集計可能な1区間では新規0体 / 消失1体。",
        "主な出来事: 新しい個体が現れた / 個体が観測から消えた。",
    )


def test_runtime_journal_is_persisted_and_fail_closed_on_inconsistent_state():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    record = mod.build_record(
        data,
        observed_at="2026-12-14T01:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=topics,
    )
    assert len(record["journal"]) == 1
    assert record["journal"][0]["tick"] == 42
    assert record["journal"][0]["births"] == diff["births"]
    assert record["journal"][0]["topics"]

    same_tick_diff = mod.diff_observation(data, record)
    same_tick_record = mod.build_record(
        data,
        observed_at="2026-12-14T02:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert same_tick_record["journal"][0]["births"] == diff["births"]
    assert same_tick_record["journal"][0]["deaths"] == diff["deaths"]
    assert same_tick_record["journal"][0]["observedAt"] == "2026-12-14T01:00:00+09:00"

    malformed = copy.deepcopy(record)
    malformed["journal"] = malformed["journal"] + [dict(malformed["journal"][0])]
    with pytest.raises(ValueError):
        mod.diff_observation(data, malformed)

    wrong_tick = copy.deepcopy(record)
    wrong_tick["journal"][0]["tick"] = 41
    with pytest.raises(ValueError):
        mod.diff_observation(data, wrong_tick)

    naive_time = copy.deepcopy(record)
    naive_time["journal"][0]["observedAt"] = "2026-12-14T01:00:00"
    with pytest.raises(ValueError):
        mod.diff_observation(data, naive_time)

    with pytest.raises(ValueError):
        mod.weekly_summary(record["journal"], "2026-12-13T01:00:00+09:00")


def test_runtime_world_map_renders_terrain_structures_and_living_agents():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    world_map = mod.render_world_map(data["snapshot"])
    lines = world_map.splitlines()
    assert lines[0] == mod.MAP_LEGEND
    assert lines[1:] == [
        "~~~~",
        "~AA~",
        "~AC^",
        "~~~~",
    ]
    # agent-2 is dead and must not overwrite the hill tile.
    assert lines[3][3] == "^"

    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    draft = mod.build_diary_draft(data, diff, topics, ())
    assert draft["worldMap"] == mod.render_world_map(data["snapshot"], topics)
    assert draft["worldMap"].splitlines()[3] == "~AC3"
    assert mod.render_overlay(draft)["worldMap"] == draft["worldMap"]


def test_runtime_world_map_topic_markers_skip_positionless_and_prioritize_first_topic():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["events"][0]["position"] = {"x": 1, "y": 1}
    data["snapshot"]["events"][1]["position"] = {"x": 1, "y": 1}
    topics = [
        {"eventId": "evt-1", "kind": "agent_conversation", "title": "first"},
        {"eventId": "evt-2", "kind": "resource_gathered", "title": "second"},
    ]
    assert mod.render_world_map(data["snapshot"], topics).splitlines()[2][1] == "1"

    del data["snapshot"]["events"][1]["position"]
    assert mod.render_world_map(data["snapshot"], topics).splitlines()[2][1] == "1"


def test_runtime_world_map_rejects_uncovered_or_out_of_bounds_coordinates():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["tiles"] = data["snapshot"]["tiles"][:-1]
    with pytest.raises(ValueError):
        mod.render_world_map(data["snapshot"])

    data = copy.deepcopy(load_fixture())
    data["snapshot"]["agents"][0]["position"] = {"x": 4, "y": 0}
    with pytest.raises(ValueError):
        mod.render_world_map(data["snapshot"])

    data = copy.deepcopy(load_fixture())
    data["snapshot"]["tiles"][0]["terrain"] = "unknown-future-terrain"
    assert mod.render_world_map(data["snapshot"]).splitlines()[1][0] == "?"

    data = copy.deepcopy(load_fixture())
    topic = {"eventId": "missing-event", "kind": "agent_conversation", "title": "missing"}
    with pytest.raises(ValueError):
        mod.render_world_map(data["snapshot"], [topic])

    data = copy.deepcopy(load_fixture())
    data["snapshot"]["events"][0]["position"] = {"x": 0, "y": 4}
    topic = {"eventId": "evt-1", "kind": "agent_conversation", "title": "invalid position"}
    with pytest.raises(ValueError):
        mod.render_world_map(data["snapshot"], [topic])

    data = copy.deepcopy(load_fixture())
    data["snapshot"]["events"].append(dict(data["snapshot"]["events"][0]))
    with pytest.raises(ValueError):
        mod.render_world_map(data["snapshot"], [topic])


def test_runtime_world_map_visual_matches_the_text_map_layers():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    visual = mod.render_world_map_visual(data["snapshot"])
    assert visual["schemaVersion"] == 1
    assert (visual["width"], visual["height"]) == (4, 4)
    assert visual["terrain"] == ["~~~~", "~..~", "~.T^", "~~~~"]
    assert visual["structures"] == [[2, 2, "C"]]
    assert visual["agents"] == [[1, 1, "A"], [2, 1, "A"], [1, 2, "A"]]
    assert visual["markers"] == []

    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    draft = mod.build_diary_draft(data, diff, topics, ())
    assert draft["worldMapVisual"]["markers"] == [[3, 2, "3"]]
    assert draft["worldMapNarration"].startswith("garden-1 の簡易地図です。")
    assert "生存個体 3 体" in draft["worldMapNarration"]
    assert draft["haloWorldMapVisual"] is None
    assert "公開座標がない" in draft["haloWorldMapNarration"]
    overlay = mod.render_overlay(draft)
    assert overlay["worldMapVisual"] == draft["worldMapVisual"]
    assert overlay["worldMapNarration"] == draft["worldMapNarration"]


def test_runtime_prediction_seeds_are_persisted_and_reviewed_on_next_observation():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    first_diff = mod.diff_observation(data, data["previous"])
    first_topics = mod.select_topics(first_diff)
    record = mod.build_record(
        data,
        observed_at="2026-12-14T01:00:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=first_diff,
        topics=first_topics,
    )
    assert record["predictionSeeds"] == [
        {"kind": "births", "tick": 42, "agentIds": ["agent-3", "agent-4"]},
        {"kind": "deaths", "tick": 42, "agentIds": ["agent-0", "agent-2"]},
        {"kind": "event_followup", "tick": 42, "eventKind": "resource_gathered"},
    ]

    next_data = copy.deepcopy(data)
    next_data["health"]["tick"] = 50
    next_data["snapshot"]["tick"] = 50
    agents = [agent for agent in next_data["snapshot"]["agents"] if agent["id"] != "agent-4"]
    agents.append({
        "id": "agent-0",
        "hp": 8,
        "factionId": "faction-a",
        "birthTick": 20,
        "position": {"x": 1, "y": 1},
    })
    next_data["snapshot"]["agents"] = agents
    followup = {
        "id": "evt-3",
        "tick": 45,
        "kind": "resource_gathered",
        "message": "別の採集が進んだ",
        "agentId": "agent-3",
        "position": {"x": 1, "y": 1},
    }
    events = list(next_data["events"]) + [followup]
    next_data["events"] = events
    next_data["snapshot"]["events"] = events

    second_diff = mod.diff_observation(next_data, record)
    reviews = second_diff["predictionReviews"]
    assert [review["text"] for review in reviews] == [
        "前回の新規2体のうち1体が現在も観測内。",
        "前回消失2体のうち1体が再出現し、1体は未観測のまま（死亡/移出は区別不能）。",
        "resource_gathered の続報は観測イベント内で1件。",
    ]
    draft = mod.build_diary_draft(
        next_data, second_diff, mod.select_topics(second_diff), ()
    )
    assert draft["predictionReviews"] == list(reviews)
    assert mod.render_overlay(draft)["predictionReviews"] == list(reviews)


def test_runtime_prediction_seeds_fail_closed_on_invalid_previous_state():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    previous = copy.deepcopy(data["previous"])
    previous["predictionSeeds"] = [{"kind": "births", "tick": 30, "agentIds": ["agent-3", "agent-3"]}]
    with pytest.raises(ValueError):
        mod.diff_observation(data, previous)

    previous = copy.deepcopy(data["previous"])
    previous["predictionSeeds"] = [{"kind": "births", "tick": 30, "agentIds": ["agent-3"]}]
    with pytest.raises(ValueError):
        mod.diff_observation(data, previous)

    first_diff = mod.diff_observation(data, None)
    assert mod.prediction_seeds(first_diff, mod.select_topics(first_diff)) == ()


def test_runtime_lineage_metrics_are_bounded_demographic_counts():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"].update({
        "lifeStage": "juvenile",
        "reproductiveRole": "gestational",
        "parents": ["parent-1", "parent-2"],
        "lineage": {"generation": 1, "grandparents": ["gp-1", "gp-2"]},
        "pregnancy": {"partnerId": "agent-3", "conceivedAtTick": 40, "dueAtTick": 44},
    })
    agents["agent-3"].update({
        "lifeStage": "infant",
        "reproductiveRole": "partner",
        "parents": ["parent-1", "parent-2"],
        "lineage": {"generation": 1, "grandparents": ["gp-1", "gp-2"]},
    })
    agents["agent-4"].update({
        "parents": ["parent-3", "parent-4"],
        "lineage": {"generation": 2, "grandparents": ["gp-1", "gp-2", "gp-3", "gp-4"]},
    })
    agents["agent-2"].update({
        "lifeStage": "elder",
        "parents": ["dead-parent-1", "dead-parent-2"],
        "lineage": {"generation": 9, "grandparents": []},
    })

    lineage = mod.normalize_observation(data)["metrics"]["lineage"]
    assert lineage == {
        "demographicsPresent": True,
        "lineageRecords": 3,
        "parented": 3,
        "maxGeneration": 2,
        "familyGroups": 2,
        "largestSiblingGroup": 2,
        "pregnancies": 1,
        "reproductiveRoleObservedAgents": 2,
        "gestationalAgents": 1,
        "partnerAgents": 1,
        "birthExperiencedAgents": 0,
        "postpartumCooldownAgents": 0,
        "lifeStages": {"infant": 1, "juvenile": 1, "adult": 1, "elder": 0},
    }


def test_reproductive_census_counts_partial_optional_coverage_and_cooldown():
    mod = runtime()
    snapshot = {
        "tick": 50_000,
        "agents": [
            {"id": "a", "hp": 10, "reproductiveRole": "gestational", "lastBirthTick": 10_000},
            {"id": "b", "hp": 10, "reproductiveRole": "gestational", "lastBirthTick": 5_000},
            {"id": "c", "hp": 10, "reproductiveRole": "partner"},
            {"id": "d", "hp": 10},
            {"id": "dead", "hp": 0, "reproductiveRole": "gestational", "lastBirthTick": 1},
        ],
    }

    lineage = mod.lineage_metrics(snapshot)

    assert lineage["reproductiveRoleObservedAgents"] == 3
    assert lineage["gestationalAgents"] == 2
    assert lineage["partnerAgents"] == 1
    assert lineage["birthExperiencedAgents"] == 2
    assert lineage["postpartumCooldownAgents"] == 1

    future = copy.deepcopy(snapshot)
    future["agents"][0]["lastBirthTick"] = 50_001
    with pytest.raises(ValueError, match="last birth tick is in the future"):
        mod.lineage_metrics(future)


def test_validate_lineage_metrics_accepts_legacy_and_rejects_inconsistent_reproductive_census():
    mod = runtime()
    base = {
        "demographicsPresent": True,
        "lineageRecords": 2,
        "parented": 2,
        "maxGeneration": 1,
        "familyGroups": 1,
        "largestSiblingGroup": 2,
        "pregnancies": 0,
        "lifeStages": {"infant": 0, "juvenile": 0, "adult": 2, "elder": 0},
    }
    assert mod.validate_lineage_metrics(base)["lineageRecords"] == 2

    reproductive = dict(base, **{
        "reproductiveRoleObservedAgents": 3,
        "gestationalAgents": 2,
        "partnerAgents": 1,
        "birthExperiencedAgents": 1,
        "postpartumCooldownAgents": 1,
    })
    assert mod.validate_lineage_metrics(reproductive)["postpartumCooldownAgents"] == 1

    partial = dict(reproductive)
    del partial["gestationalAgents"]
    with pytest.raises(ValueError, match="reproductive census is incomplete"):
        mod.validate_lineage_metrics(partial)

    wrong_roles = dict(reproductive, gestationalAgents=3)
    with pytest.raises(ValueError, match="reproductive role counts are inconsistent"):
        mod.validate_lineage_metrics(wrong_roles)

    wrong_cooldown = dict(reproductive, postpartumCooldownAgents=2)
    with pytest.raises(ValueError, match="postpartum counts are inconsistent"):
        mod.validate_lineage_metrics(wrong_cooldown)

    empty = dict(base, demographicsPresent=False, lineageRecords=0, parented=0,
                 maxGeneration=0, familyGroups=0, largestSiblingGroup=0,
                 reproductiveRoleObservedAgents=1, gestationalAgents=1,
                 partnerAgents=0, birthExperiencedAgents=0,
                 postpartumCooldownAgents=0)
    with pytest.raises(ValueError, match="empty lineage census is inconsistent"):
        mod.validate_lineage_metrics(empty)


def test_runtime_lineage_metrics_fail_closed_on_malformed_present_fields():
    mod = runtime()

    def broken(mutate):
        data = copy.deepcopy(load_fixture())
        agent = next(agent for agent in data["snapshot"]["agents"] if agent["id"] == "agent-1")
        mutate(agent)
        with pytest.raises(ValueError):
            mod.normalize_observation(data)

    broken(lambda agent: agent.update({"lifeStage": "unknown"}))
    broken(lambda agent: agent.update({"parents": ["parent-1"]}))
    broken(lambda agent: agent.update({"parents": ["parent-1", "parent-1"]}))
    broken(lambda agent: agent.update({"lineage": {"generation": 1, "grandparents": ["gp", "gp"]}}))
    broken(lambda agent: agent.update({"lineage": {"generation": 1, "grandparents": [], "extra": True}}))
    broken(lambda agent: agent.update({"pregnancy": {
        "partnerId": "agent-3", "conceivedAtTick": 45, "dueAtTick": 44,
    }}))


def test_runtime_migration_metrics_count_only_living_route_markers():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"]["settlementMigrationOriginRegionId"] = "garden-1"
    agents["agent-3"]["settlementFamilyTargetRegionId"] = "garden-2"
    agents["agent-4"]["settlementMigrationOriginRegionId"] = "garden-3"
    agents["agent-4"]["settlementFamilyTargetRegionId"] = "garden-4"
    agents["agent-2"]["settlementMigrationOriginRegionId"] = "dead-agents-are-not-active"

    assert mod.normalize_observation(data)["metrics"]["migration"] == {
        "pioneerAgents": 2,
        "familyFollowers": 2,
        "agentsInvolved": 3,
    }


def test_runtime_migration_metrics_fail_closed_on_malformed_or_inconsistent_state():
    mod = runtime()

    def broken(mutate):
        data = copy.deepcopy(load_fixture())
        agent = next(agent for agent in data["snapshot"]["agents"] if agent["id"] == "agent-1")
        mutate(agent)
        with pytest.raises(ValueError):
            mod.normalize_observation(data)

    broken(lambda agent: agent.update({"settlementMigrationOriginRegionId": None}))
    broken(lambda agent: agent.update({"settlementMigrationOriginRegionId": ""}))
    broken(lambda agent: agent.update({"settlementFamilyTargetRegionId": "bad\nregion"}))

    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": dict(current["metrics"]),
    }
    previous["metrics"]["migration"] = {
        "pioneerAgents": 2,
        "familyFollowers": 2,
        "agentsInvolved": 4,
    }
    with pytest.raises(ValueError, match="migration census exceeds"):
        mod.diff_observation(data, previous)

    previous["metrics"]["migration"] = {
        "pioneerAgents": 2,
        "familyFollowers": 2,
        "agentsInvolved": 1,
    }
    with pytest.raises(ValueError, match="consistent agent census"):
        mod.diff_observation(data, previous)


def test_runtime_faction_metrics_are_bounded_counts_from_the_snapshot():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    factions = mod.normalize_observation(data)["metrics"]["factions"]
    assert factions == {
        "factionsPresent": True,
        "factions": [{
            "id": "faction-a",
            "name": "A",
            "population": 3,
            "activeStructures": 1,
            "buildingStructures": 0,
        }],
    }


def test_runtime_multi_faction_power_shift_is_a_topic_even_when_total_population_is_flat():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["factions"].append({"id": "faction-b", "name": "B"})
    agent = next(agent for agent in data["snapshot"]["agents"] if agent["id"] == "agent-3")
    agent["factionId"] = "faction-b"
    current = mod.normalize_observation(data)
    previous = {
        "tick": 41,
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": 3,
            "regionPopulation": {current["regionId"]: 3},
            "factions": {
                "factionsPresent": True,
                "factions": [
                    {
                        "id": "faction-a",
                        "name": "A",
                        "population": 3,
                        "activeStructures": 1,
                        "buildingStructures": 0,
                    },
                    {
                        "id": "faction-b",
                        "name": "B",
                        "population": 0,
                        "activeStructures": 0,
                        "buildingStructures": 0,
                    },
                ],
            },
        },
    }

    diff = mod.diff_observation(data, previous)
    assert diff["populationDelta"] == 0
    assert diff["births"] == diff["deaths"] == 0
    assert diff["factionDeltas"] == (
        {
            "factionId": "faction-a",
            "name": "A",
            "populationBefore": 3,
            "populationAfter": 2,
            "populationDelta": -1,
            "activeStructuresBefore": 1,
            "activeStructuresAfter": 1,
        },
        {
            "factionId": "faction-b",
            "name": "B",
            "populationBefore": 0,
            "populationAfter": 1,
            "populationDelta": 1,
            "activeStructuresBefore": 0,
            "activeStructuresAfter": 0,
        },
    )
    assert mod.has_changes(diff) is True
    topics = mod.select_topics(diff)
    assert [topic["kind"] for topic in topics[:2]] == ["faction_decline", "faction_growth"]
    assert topics[0]["title"] == "観測内の勢力Aの人口が3→2（-1）"
    assert topics[1]["title"] == "観測内の勢力Bの人口が0→1（+1）"
    assert "勢力Aの人口推移" in mod.next_focus(diff, topics)

    one_sided = copy.deepcopy(load_fixture())
    one_sided["snapshot"]["agents"].append({
        "id": "agent-5",
        "hp": 6,
        "factionId": "faction-a",
        "birthTick": 42,
        "position": {"x": 2, "y": 2},
    })
    one_sided_diff = mod.diff_observation(one_sided, previous)
    assert one_sided_diff["factionDeltas"]
    assert not any(topic["kind"].startswith("faction_") for topic in mod.select_topics(one_sided_diff))


def test_runtime_faction_metrics_fail_closed_on_inconsistent_state():
    mod = runtime()

    def broken(mutate):
        data = copy.deepcopy(load_fixture())
        mutate(data)
        with pytest.raises(ValueError):
            mod.normalize_observation(data)

    broken(lambda data: data["snapshot"]["factions"][0].update({"resources": {"food": -1}}))
    broken(lambda data: data["snapshot"]["factions"].append({"id": "faction-a", "name": "duplicate"}))
    broken(lambda data: data["snapshot"]["agents"][0].update({"factionId": "missing-faction"}))
    broken(lambda data: data["snapshot"]["structures"][0].update({"status": "unknown"}))

    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": 3,
            "regionPopulation": {current["regionId"]: 3},
            "factions": {
                "factionsPresent": True,
                "factions": [{
                    "id": "faction-a",
                    "name": "A",
                    "population": 2,
                    "activeStructures": 1,
                    "buildingStructures": 0,
                }],
            },
        },
    }
    with pytest.raises(ValueError, match="faction population"):
        mod.diff_observation(data, previous)


def _next_fixture_observation(data, *, tick, add_agent_id):
    next_data = copy.deepcopy(data)
    next_data["health"]["tick"] = tick
    next_data["snapshot"]["tick"] = tick
    next_data["events"] = []
    next_data["snapshot"]["events"] = []
    next_data["snapshot"]["agents"].append({
        "id": add_agent_id,
        "hp": 6,
        "factionId": "faction-a",
        "birthTick": tick,
        "position": {"x": 2, "y": 2},
    })
    return next_data


def test_runtime_chronicle_rolls_observations_into_bounded_iso_weeks():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    topics = mod.select_topics(diff)
    record = mod.build_record(
        data,
        observed_at="2026-12-14T01:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=topics,
    )
    assert len(record["chronicle"]) == 1
    first_week = record["chronicle"][0]
    assert first_week["week"] == "2026-W51"
    assert first_week["observations"] == 1
    assert first_week["populationStart"] == first_week["populationEnd"] == 3
    assert "births" not in first_week and "deaths" not in first_week
    assert [topic["count"] for topic in first_week["topics"]] == [1, 1, 1]

    same_tick_diff = mod.diff_observation(data, record)
    same_tick_record = mod.build_record(
        data,
        observed_at="2026-12-14T02:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert same_tick_record["chronicle"][0]["observations"] == 1
    assert [topic["count"] for topic in same_tick_record["chronicle"][0]["topics"]] == [1, 1, 1]

    second = _next_fixture_observation(data, tick=43, add_agent_id="agent-5")
    second_diff = mod.diff_observation(second, record)
    second_record = mod.build_record(
        second,
        observed_at="2026-12-15T01:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=second_diff,
        topics=mod.select_topics(second_diff),
    )
    assert len(second_record["chronicle"]) == 1
    week = second_record["chronicle"][0]
    assert week["observations"] == 2
    assert week["firstTick"] == 42 and week["lastTick"] == 43
    assert week["populationStart"] == 3 and week["populationEnd"] == 4
    assert week["births"] == 1 and week["deaths"] == 0

    third = _next_fixture_observation(second, tick=44, add_agent_id="agent-6")
    third_diff = mod.diff_observation(third, second_record)
    third_record = mod.build_record(
        third,
        observed_at="2026-12-21T01:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=third_diff,
        topics=mod.select_topics(third_diff),
    )
    assert [entry["week"] for entry in third_record["chronicle"]] == ["2026-W51", "2026-W52"]
    new_week = third_record["chronicle"][1]
    assert new_week["observations"] == 1
    assert new_week["populationStart"] == new_week["populationEnd"] == 5
    assert "births" not in new_week and "deaths" not in new_week

    lines = mod.chronicle_summary(third_record["chronicle"])
    assert lines == (
        "2026-W51: 人口3→4（+1）/ 観測2件 / 新規1・消失0 / 観測窓で2体出現（出生2・流入0）、観測窓で2体消失（死亡確認0・原因不明2）。",
        "2026-W52: 人口5→5（+0）/ 観測1件 / 観測窓で1体出現（出生1・流入0）、garden-1 の人口が前回比 1 体増加。",
    )


def test_runtime_chronicle_is_capped_and_fail_closed_on_inconsistent_state():
    mod = runtime()
    entries = []
    for index in range(mod.OBSERVER_CHRONICLE_CAP + 1):
        tick = index * 10 + 1
        entries.append({
            "week": f"2026-W{index + 1:02d}",
            "firstTick": tick,
            "lastTick": tick,
            "observations": 1,
            "populationStart": 3,
            "populationEnd": 3,
            "topics": [],
        })
    with pytest.raises(ValueError):
        mod.validate_chronicle(entries)
    assert len(mod.validate_chronicle(entries[:-1])) == mod.OBSERVER_CHRONICLE_CAP

    inconsistent = copy.deepcopy(entries[:-1])
    inconsistent[0]["births"] = 2
    inconsistent[0]["deaths"] = 0
    with pytest.raises(ValueError, match="population"):
        mod.validate_chronicle(inconsistent)

    data = mod.load_observation(FIXTURE)
    previous = copy.deepcopy(data["previous"])
    previous["chronicle"] = [dict(entries[0], lastTick=100)]
    with pytest.raises(ValueError, match="chronicle"):
        mod.diff_observation(data, previous)


def _focus_record(mod, data, previous, *, observed_at="2026-12-15T00:00:00+09:00", preferred_focus_agent_id=None):
    diff = mod.diff_observation(data, previous)
    topics = mod.select_topics(diff)
    return mod.build_record(
        data,
        observed_at=observed_at,
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=topics,
        preferred_focus_agent_id=preferred_focus_agent_id,
    )


def test_runtime_focus_agents_continue_and_make_room_for_newborns():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    record = _focus_record(mod, data, data["previous"])
    tracks = record["focusAgentTracks"]
    assert [track["id"] for track in tracks] == ["agent-3", "agent-4", "agent-1"]
    assert [track["observations"] for track in tracks] == [1, 1, 1]
    assert all(track["status"] == "living" for track in tracks)
    assert all(track["factionId"] == "faction-a" for track in tracks)

    same_tick = _focus_record(mod, data, record, observed_at="2026-12-15T00:01:00+09:00")
    assert [track["observations"] for track in same_tick["focusAgentTracks"]] == [1, 1, 1]

    second = _next_fixture_observation(data, tick=43, add_agent_id="agent-5")
    second_record = _focus_record(mod, second, record, observed_at="2026-12-15T00:05:00+09:00")
    second_tracks = second_record["focusAgentTracks"]
    assert [track["id"] for track in second_tracks] == ["agent-3", "agent-4", "agent-5"]
    assert [track["observations"] for track in second_tracks] == [2, 2, 1]
    assert all(track["status"] == "living" for track in second_tracks)


def test_runtime_viewer_preferred_focus_agent_takes_the_first_slot():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    record = _focus_record(mod, data, data["previous"], preferred_focus_agent_id="agent-1")
    assert [track["id"] for track in record["focusAgentTracks"]][0] == "agent-1"
    assert len(record["focusAgentTracks"]) <= mod.OBSERVER_FOCUS_LIVING_CAP


def test_runtime_focus_agent_departure_is_shown_once_without_claiming_death():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    record = _focus_record(mod, data, data["previous"])

    departed_observation = copy.deepcopy(data)
    departed_observation["health"]["tick"] = 43
    departed_observation["snapshot"]["tick"] = 43
    departed_observation["events"] = []
    departed_observation["snapshot"]["events"] = []
    agent3 = next(agent for agent in departed_observation["snapshot"]["agents"] if agent["id"] == "agent-3")
    agent3["hp"] = 0
    departed_record = _focus_record(mod, departed_observation, record, observed_at="2026-12-15T00:05:00+09:00")
    departed_tracks = {track["id"]: track for track in departed_record["focusAgentTracks"]}
    assert departed_tracks["agent-3"]["status"] == "departed"
    assert departed_tracks["agent-3"]["lastSeenTick"] == 42
    assert departed_tracks["agent-3"]["departedTick"] == 43

    later_observation = copy.deepcopy(departed_observation)
    later_observation["health"]["tick"] = 44
    later_observation["snapshot"]["tick"] = 44
    later_record = _focus_record(mod, later_observation, departed_record, observed_at="2026-12-15T00:10:00+09:00")
    assert "agent-3" not in {track["id"] for track in later_record["focusAgentTracks"]}


def test_runtime_focus_agent_reappearance_resumes_as_living_evidence():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    record = _focus_record(mod, data, data["previous"])

    departed_observation = copy.deepcopy(data)
    departed_observation["health"]["tick"] = 43
    departed_observation["snapshot"]["tick"] = 43
    departed_observation["events"] = []
    departed_observation["snapshot"]["events"] = []
    agent3 = next(agent for agent in departed_observation["snapshot"]["agents"] if agent["id"] == "agent-3")
    agent3["hp"] = 0
    departed_record = _focus_record(mod, departed_observation, record)

    returned_observation = copy.deepcopy(departed_observation)
    returned_observation["health"]["tick"] = 44
    returned_observation["snapshot"]["tick"] = 44
    next(agent for agent in returned_observation["snapshot"]["agents"] if agent["id"] == "agent-3")["hp"] = 5
    returned_record = _focus_record(mod, returned_observation, departed_record)
    returned = next(track for track in returned_record["focusAgentTracks"] if track["id"] == "agent-3")
    assert returned["status"] == "living"
    assert returned["firstSeenTick"] == 42
    assert returned["observations"] == 2
    assert "departedTick" not in returned


def test_runtime_focus_agent_tracks_are_bounded_and_consistent_with_previous_state():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    valid_track = {
        "id": "agent-1",
        "status": "living",
        "firstSeenTick": 30,
        "lastSeenTick": 30,
        "observations": 1,
    }
    previous = copy.deepcopy(data["previous"])
    previous["focusAgentTracks"] = [valid_track]
    mod.validate_previous(previous, data["snapshot"]["regionId"])

    missing_living = copy.deepcopy(previous)
    missing_living["focusAgentTracks"] = [dict(valid_track, id="agent-absent")]
    with pytest.raises(ValueError, match="living focus-agent"):
        mod.validate_previous(missing_living, data["snapshot"]["regionId"])

    inconsistent_departed = copy.deepcopy(previous)
    inconsistent_departed["focusAgentTracks"] = [dict(
        valid_track,
        status="departed",
        departedTick=31,
    )]
    with pytest.raises(ValueError, match="departed focus-agent"):
        mod.validate_previous(inconsistent_departed, data["snapshot"]["regionId"])

    malformed_departed = copy.deepcopy(valid_track)
    malformed_departed["status"] = "departed"
    with pytest.raises(ValueError, match="demographic tick"):
        mod.validate_focus_agent_tracks([malformed_departed])

    over_cap = [dict(valid_track, id=f"agent-{index}") for index in range(mod.OBSERVER_FOCUS_TRACK_CAP + 1)]
    with pytest.raises(ValueError, match="bounded cap"):
        mod.validate_focus_agent_tracks(over_cap)


def test_runtime_focus_agent_snapshot_fields_fail_closed_when_malformed():
    mod = runtime()
    data = mod.load_observation(FIXTURE)

    bad_name = copy.deepcopy(data)
    next(agent for agent in bad_name["snapshot"]["agents"] if agent["id"] == "agent-1")["name"] = "bad\nname"
    with pytest.raises(ValueError, match="focus-agent text"):
        _focus_record(mod, bad_name, data["previous"])

    duplicate = copy.deepcopy(data)
    duplicate["snapshot"]["agents"].append(copy.deepcopy(duplicate["snapshot"]["agents"][0]))
    with pytest.raises(ValueError, match="must be unique"):
        _focus_record(mod, duplicate, data["previous"])

    bad_generation = copy.deepcopy(data)
    next(agent for agent in bad_generation["snapshot"]["agents"] if agent["id"] == "agent-1")["lineage"] = {
        "generation": -1,
    }
    with pytest.raises(ValueError):
        _focus_record(mod, bad_generation, data["previous"])


def _family_fixture_observation(data):
    family_data = copy.deepcopy(data)
    by_id = {agent["id"]: agent for agent in family_data["snapshot"]["agents"]}
    by_id["agent-1"].update({
        "name": "Alpha",
        "parents": ["mother-a", "father-a"],
        "lineage": {"generation": 1, "grandparents": []},
    })
    by_id["agent-3"].update({
        "name": "Beta",
        "parents": ["mother-a", "father-a"],
        "lineage": {"generation": 1, "grandparents": []},
    })
    by_id["agent-4"].update({
        "name": "Gamma",
        "parents": ["mother-b", "father-b"],
        "lineage": {"generation": 2, "grandparents": []},
    })
    return family_data


def test_runtime_focus_families_track_parent_pairs_without_parent_ids():
    mod = runtime()
    data = _family_fixture_observation(mod.load_observation(FIXTURE))
    record = _focus_record(mod, data, data["previous"])
    tracks = record["focusFamilyTracks"]
    assert len(tracks) == 2
    assert all(len(track["key"]) == mod.OBSERVER_FOCUS_FAMILY_KEY_CHARS for track in tracks)
    assert all(track["status"] == "active" for track in tracks)
    assert tracks[0]["childCount"] == 2
    assert tracks[0]["maxGeneration"] == 1
    assert tracks[0]["label"] == "Alpha"
    assert tracks[1]["childCount"] == 1
    assert tracks[1]["maxGeneration"] == 2
    assert tracks[1]["label"] == "Gamma"
    assert all(track["observations"] == 1 for track in tracks)
    assert "mother-a" not in json.dumps(record["focusFamilyTracks"])

    second = _next_fixture_observation(data, tick=43, add_agent_id="agent-5")
    next(agent for agent in second["snapshot"]["agents"] if agent["id"] == "agent-5").update({
        "name": "Delta",
        "parents": ["mother-a", "father-a"],
        "lineage": {"generation": 1, "grandparents": []},
    })
    second_record = _focus_record(mod, second, record, observed_at="2026-12-15T00:05:00+09:00")
    second_tracks = second_record["focusFamilyTracks"]
    assert second_tracks[0]["key"] == tracks[0]["key"]
    assert second_tracks[0]["childCount"] == 3
    assert second_tracks[0]["observations"] == 2
    assert second_tracks[0]["label"] == "Alpha"
    assert second_tracks[1]["key"] == tracks[1]["key"]
    assert second_tracks[1]["observations"] == 2

    same_tick = _focus_record(mod, second, second_record, observed_at="2026-12-15T00:06:00+09:00")
    assert [track["observations"] for track in same_tick["focusFamilyTracks"]] == [2, 2]


def test_runtime_focus_family_unobserved_notice_is_bounded_and_not_extinction():
    mod = runtime()
    data = _family_fixture_observation(mod.load_observation(FIXTURE))
    record = _focus_record(mod, data, data["previous"])
    family_key = record["focusFamilyTracks"][0]["key"]

    unobserved_observation = copy.deepcopy(data)
    unobserved_observation["health"]["tick"] = 43
    unobserved_observation["snapshot"]["tick"] = 43
    unobserved_observation["events"] = []
    unobserved_observation["snapshot"]["events"] = []
    for agent_id in ("agent-1", "agent-3"):
        next(agent for agent in unobserved_observation["snapshot"]["agents"] if agent["id"] == agent_id)["hp"] = 0
    unobserved_record = _focus_record(mod, unobserved_observation, record, observed_at="2026-12-15T00:05:00+09:00")
    unobserved = next(track for track in unobserved_record["focusFamilyTracks"] if track["key"] == family_key)
    assert unobserved["status"] == "unobserved"
    assert unobserved["childCount"] == 2
    assert unobserved["unobservedTick"] == 43

    later_observation = copy.deepcopy(unobserved_observation)
    later_observation["health"]["tick"] = 44
    later_observation["snapshot"]["tick"] = 44
    later_record = _focus_record(mod, later_observation, unobserved_record, observed_at="2026-12-15T00:10:00+09:00")
    assert family_key not in {track["key"] for track in later_record["focusFamilyTracks"]}


def test_runtime_focus_family_tracks_are_bounded_and_fail_closed():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    valid_track = {
        "key": "a" * mod.OBSERVER_FOCUS_FAMILY_KEY_CHARS,
        "status": "active",
        "firstSeenTick": 30,
        "lastSeenTick": 30,
        "observations": 1,
        "childCount": 2,
        "maxGeneration": 1,
        "label": "Alpha",
    }
    previous = copy.deepcopy(data["previous"])
    previous["focusFamilyTracks"] = [valid_track]
    mod.validate_previous(previous, data["snapshot"]["regionId"])

    inconsistent = copy.deepcopy(previous)
    inconsistent["focusFamilyTracks"] = [dict(valid_track, childCount=4)]
    with pytest.raises(ValueError, match="exceeds the previous living set"):
        mod.validate_previous(inconsistent, data["snapshot"]["regionId"])

    with pytest.raises(ValueError, match="key"):
        mod.validate_focus_family_tracks([dict(valid_track, key="not-a-family-key")])
    with pytest.raises(ValueError, match="active focus family"):
        mod.validate_focus_family_tracks([dict(valid_track, childCount=0)])
    over_cap = [dict(valid_track, key=f"{index:x}" * mod.OBSERVER_FOCUS_FAMILY_KEY_CHARS) for index in range(4)]
    with pytest.raises(ValueError, match="bounded cap"):
        mod.validate_focus_family_tracks(over_cap)

    malformed = _family_fixture_observation(data)
    next(agent for agent in malformed["snapshot"]["agents"] if agent["id"] == "agent-1")["parents"] = ["mother-a"]
    with pytest.raises(ValueError, match="parents"):
        _focus_record(mod, malformed, data["previous"])


def test_runtime_focus_family_does_not_fabricate_missing_generation():
    mod = runtime()
    data = _family_fixture_observation(mod.load_observation(FIXTURE))
    for agent in data["snapshot"]["agents"]:
        agent.pop("lineage", None)
    record = _focus_record(mod, data, data["previous"])
    assert record["focusFamilyTracks"]
    assert all("maxGeneration" not in track for track in record["focusFamilyTracks"])


def _halo_observation(data):
    result = copy.deepcopy(data)
    neighbor = copy.deepcopy(result["snapshot"])
    neighbor["regionId"] = "garden-2"
    neighbor["tick"] = result["snapshot"]["tick"] + 1
    neighbor["agents"] = [
        {"id": "agent-halo-1", "hp": 10, "factionId": "faction-a", "position": {"x": 1, "y": 1}},
        {"id": "agent-halo-2", "hp": 10, "factionId": "faction-b", "position": {"x": 2, "y": 1}},
        {"id": "agent-halo-dead", "hp": 0, "factionId": "faction-b", "position": {"x": 3, "y": 1}},
    ]
    neighbor["structures"] = [
        {"id": "halo-active", "type": "camp", "status": "active", "factionId": "faction-a", "position": {"x": 1, "y": 1}},
        {"id": "halo-building", "type": "storehouse", "status": "building", "factionId": "faction-a", "position": {"x": 2, "y": 1}},
    ]
    result["halo"] = {
        "schemaVersion": 1,
        "centerRegion": "garden-1",
        "radius": 1,
        "neighbors": [
            {"regionId": "garden-2", "direction": "east", "snapshot": neighbor},
        ],
    }
    return result


def test_halo_census_summarizes_adjacent_passive_snapshots():
    normalized = runtime().normalize_observation(_halo_observation(load_fixture()))

    halo = normalized["metrics"]["halo"]
    assert halo["haloPresent"] is True
    assert halo["radius"] == 1
    assert halo["regions"] == [{
        "regionId": "garden-2",
        "direction": "east",
        "tick": 43,
        "populationLiving": 2,
        "activeStructures": 1,
        "buildingStructures": 1,
        "sharedWithCenter": 0,
        "migration": {"pioneerAgents": 0, "familyFollowers": 0, "agentsInvolved": 0},
    }]


def test_halo_counts_shared_living_ids_without_persisting_neighbor_ids():
    data = _halo_observation(load_fixture())
    data["halo"]["neighbors"][0]["snapshot"]["agents"][0]["id"] = "agent-1"
    normalized = runtime().normalize_observation(data)

    assert normalized["metrics"]["halo"]["regions"][0]["sharedWithCenter"] == 1
    encoded = json.dumps(normalized["metrics"]["halo"], ensure_ascii=False)
    assert "agent-halo-1" not in encoded and "agent-1" not in encoded


def test_halo_validation_fails_closed_on_region_mismatch_and_duplicate_neighbors():
    data = _halo_observation(load_fixture())
    data["halo"]["neighbors"][0]["regionId"] = "garden-3"
    with pytest.raises(ValueError, match="halo snapshot region"):
        runtime().validate_observation(data)

    data = _halo_observation(load_fixture())
    data["halo"]["neighbors"].append(copy.deepcopy(data["halo"]["neighbors"][0]))
    with pytest.raises(ValueError, match="unique neighbors"):
        runtime().validate_observation(data)


def test_previous_halo_metrics_are_validated_fail_closed():
    mod = runtime()
    halo_data = _halo_observation(load_fixture())
    previous = mod.build_record(
        halo_data,
        observed_at="2026-12-06T12:00:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(halo_data, None),
        topics=[],
    )
    previous["metrics"]["halo"]["regions"][0]["sharedWithCenter"] = 99
    with pytest.raises(ValueError, match="halo shared population"):
        mod.validate_previous(previous, "garden-1")


def test_observation_total_byte_bound_includes_halo_snapshots():
    mod = runtime()
    data = _halo_observation(load_fixture())
    padding = "x" * mod.OBSERVATION_MAX_TOTAL_BYTES
    data["halo"]["neighbors"][0]["snapshot"]["events"].append({
        "id": "padding", "tick": 43, "kind": "unknown", "message": padding,
    })
    with pytest.raises(ValueError, match="total byte bound"):
        mod.validate_observation(data)


def test_halo_rejects_duplicate_directions():
    mod = runtime()
    data = _halo_observation(load_fixture())
    duplicate = copy.deepcopy(data["halo"]["neighbors"][0])
    duplicate["regionId"] = "garden-3"
    duplicate["snapshot"]["regionId"] = "garden-3"
    data["halo"]["neighbors"].append(duplicate)
    with pytest.raises(ValueError, match="unique neighbors"):
        mod.validate_observation(data)

    record_data = _halo_observation(load_fixture())
    record = mod.build_record(
        record_data,
        observed_at="2026-12-06T12:00:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(record_data, None),
        topics=[],
    )
    record["metrics"]["halo"]["regions"].append(dict(record["metrics"]["halo"]["regions"][0], regionId="garden-3"))
    with pytest.raises(ValueError, match="directions must be unique"):
        mod.validate_previous(record, "garden-1")


def test_same_center_tick_still_persists_when_halo_census_changes():
    mod = runtime()
    first = _halo_observation(load_fixture())
    first["events"] = []
    record = mod.build_record(
        first,
        observed_at="2026-12-06T12:00:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(first, None),
        topics=[],
    )
    same = copy.deepcopy(first)
    assert mod.should_persist(same, record) is False

    changed = copy.deepcopy(first)
    changed["halo"]["neighbors"][0]["snapshot"]["agents"].pop(0)
    assert mod.should_persist(changed, record) is True


def _cross_region_pair():
    mod = runtime()
    base = _halo_observation(load_fixture())
    base["events"] = []
    previous = mod.build_record(
        base,
        observed_at="2026-12-06T12:00:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(base, None),
        topics=[],
    )
    current = copy.deepcopy(base)
    current["snapshot"]["tick"] += 1
    current["halo"]["neighbors"][0]["snapshot"]["tick"] += 1
    return mod, previous, current


def test_cross_region_flow_counts_only_conservative_exact_set_matches():
    mod, previous, current = _cross_region_pair()
    center = current["snapshot"]
    neighbor = current["halo"]["neighbors"][0]["snapshot"]
    halo_agent = next(agent for agent in neighbor["agents"] if agent["id"] == "agent-halo-1")
    neighbor["agents"] = [agent for agent in neighbor["agents"] if agent["id"] != "agent-halo-1"]
    center["agents"].append(dict(halo_agent, position={"x": 4, "y": 1}))
    departed = next(agent for agent in center["agents"] if agent["id"] == "agent-1")
    center["agents"] = [agent for agent in center["agents"] if agent["id"] != "agent-1"]
    neighbor["agents"].append(dict(departed, position={"x": 4, "y": 1}))

    diff = mod.diff_observation(current, previous)

    assert diff["crossRegionFlow"] == {
        "classificationPresent": True,
        "arrivals": 1,
        "departures": 1,
        "regions": ({
            "regionId": "garden-2",
            "direction": "east",
            "arrivals": 1,
            "departures": 1,
        },),
    }
    assert any(
        topic["kind"] == "cross_region_migration"
        and topic["title"] == "隣接地域との個体集合一致から、流入1・流出1の移住が示唆される"
        for topic in mod.select_topics(diff)
    )


def test_cross_region_flow_skips_still_visible_or_ambiguous_ids():
    mod, previous, current = _cross_region_pair()
    center = current["snapshot"]
    neighbor = current["halo"]["neighbors"][0]["snapshot"]
    halo_agent = next(agent for agent in neighbor["agents"] if agent["id"] == "agent-halo-1")
    center["agents"].append(dict(halo_agent, position={"x": 4, "y": 1}))
    # The same id is still visible in the non-atomic neighbor snapshot, so the
    # center arrival is evidence of duplication/ordering ambiguity rather than movement.

    diff = mod.diff_observation(current, previous)

    assert diff["crossRegionFlow"]["classificationPresent"] is True
    assert diff["crossRegionFlow"]["arrivals"] == 0
    assert diff["crossRegionFlow"]["departures"] == 0
    assert not any(topic["kind"] == "cross_region_migration" for topic in mod.select_topics(diff))


def test_previous_halo_ids_must_match_census_population():
    mod, previous, current = _cross_region_pair()
    previous["haloAgentIds"][0]["agentIds"] = previous["haloAgentIds"][0]["agentIds"][:-1]
    with pytest.raises(ValueError, match="census population"):
        mod.diff_observation(current, previous)


def test_halo_id_cap_is_fail_closed():
    mod = runtime()
    data = _halo_observation(load_fixture())
    data["halo"]["neighbors"][0]["snapshot"]["agents"] = [
        {"id": f"agent-halo-{index}", "hp": 1, "factionId": "faction-a", "position": {"x": 1, "y": 1}}
        for index in range(mod.OBSERVER_MAX_HALO_TRACKED_AGENT_IDS + 1)
    ]
    with pytest.raises(ValueError, match="halo living agent id set exceeds"):
        mod.normalize_observation(data)


def test_same_center_tick_persists_halo_id_composition_changes():
    mod, previous, current = _cross_region_pair()
    # Same center tick and same census counts, but a different living-id set in
    # the neighbor: this is the comparison basis for later movement evidence.
    same = copy.deepcopy(current)
    same["snapshot"]["tick"] -= 1
    same["halo"]["neighbors"][0]["snapshot"]["tick"] -= 1
    assert mod.should_persist(same, previous) is False
    neighbor = same["halo"]["neighbors"][0]["snapshot"]
    replacement = dict(neighbor["agents"][0], id="agent-halo-replacement")
    neighbor["agents"][0] = replacement
    assert mod.should_persist(same, previous) is True


def test_previous_halo_ids_require_census_metrics():
    mod, previous, current = _cross_region_pair()
    del previous["metrics"]["halo"]
    with pytest.raises(ValueError, match="require their census"):
        mod.diff_observation(current, previous)


def _add_halo_agents(snapshot, count, prefix="agent-halo-new"):
    for index in range(count):
        snapshot["agents"].append({
            "id": f"{prefix}-{index}",
            "hp": 1,
            "factionId": "faction-a",
            "position": {"x": 1, "y": 1},
        })


def test_halo_population_shift_is_reported_only_above_noise_threshold():
    mod, previous, current = _cross_region_pair()
    neighbor = current["halo"]["neighbors"][0]["snapshot"]
    _add_halo_agents(neighbor, 5)

    diff = mod.diff_observation(current, previous)

    assert diff["haloPopulationDeltas"] == {
        "classificationPresent": True,
        "totalDelta": 5,
        "regions": ({
            "regionId": "garden-2",
            "direction": "east",
            "populationBefore": 2,
            "populationAfter": 7,
            "populationDelta": 5,
        },),
    }
    assert any(
        topic["kind"] == "halo_population_shift"
        and topic["title"] == "周辺リージョン人口に観測間変化: 東+5（2→7）"
        for topic in mod.select_topics(diff)
    )


def test_halo_population_shift_suppresses_small_snapshot_ordering_noise():
    mod = runtime()
    base = _halo_observation(load_fixture())
    base["events"] = []
    neighbor = base["halo"]["neighbors"][0]["snapshot"]
    _add_halo_agents(neighbor, 18, prefix="agent-halo-base")
    assert len([agent for agent in neighbor["agents"] if agent.get("hp", 0) > 0]) == 20
    previous = mod.build_record(
        base,
        observed_at="2026-12-06T12:00:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(base, None),
        topics=[],
    )
    current = copy.deepcopy(base)
    current["snapshot"]["tick"] += 1
    current["halo"]["neighbors"][0]["snapshot"]["tick"] += 1
    _add_halo_agents(current["halo"]["neighbors"][0]["snapshot"], 1)

    diff = mod.diff_observation(current, previous)

    assert diff["haloPopulationDeltas"]["regions"] == ()
    assert not any(topic["kind"] == "halo_population_shift" for topic in mod.select_topics(diff))


def test_halo_population_shift_counts_large_relative_small_region_change():
    mod, previous, current = _cross_region_pair()
    previous_neighbor_count = len(previous["haloAgentIds"][0]["agentIds"])
    assert previous_neighbor_count == 2
    neighbor = current["halo"]["neighbors"][0]["snapshot"]
    # From 2 to 3 is below the absolute-5 floor but is a 50% change, so it is
    # still meaningful for a small settlement rather than ordering noise.
    _add_halo_agents(neighbor, 1)

    diff = mod.diff_observation(current, previous)

    assert diff["haloPopulationDeltas"]["regions"][0]["populationDelta"] == 1


def _halo_layout_observation(data):
    result = _halo_observation(data)
    # The shared 4x4 fixture uses a rectangular-envelope corner for its center
    # structure.  The combined hex map correctly rejects inactive-corner
    # entities, so this focused fixture keeps the same structure inside the
    # active axial hex.
    result["snapshot"]["structures"][0]["position"] = {"x": 1, "y": 2}
    result["worldLayout"] = {
        "schemaVersion": 1,
        "coordinateSpace": "global-grid",
        "regions": [
            {"regionId": "garden-1", "globalCellOrigin": {"x": 0, "y": 0}},
            {"regionId": "garden-2", "globalCellOrigin": {"x": 3, "y": -1}},
        ],
    }
    return result


def test_halo_world_layout_validates_and_renders_combined_overview():
    mod = runtime()
    data = mod.validate_observation(_halo_layout_observation(load_fixture()))

    rendered = mod.render_halo_world_map(data)
    lines = rendered.splitlines()

    assert lines[0].startswith("周辺合成地図(概略):")
    assert len(lines) <= mod.OBSERVER_MAP_MAX_HEIGHT + 1
    assert all(len(line) <= mod.OBSERVER_MAP_MAX_WIDTH for line in lines[1:])
    assert "A" in rendered

    visual = mod.render_halo_world_map_visual(data)
    assert visual is not None
    assert visual["schemaVersion"] == 1
    assert visual["height"] == len(lines) - 1
    assert 1 <= visual["width"] <= mod.OBSERVER_MAP_MAX_WIDTH
    assert len(visual["terrain"]) == visual["height"]
    assert all(len(row) == visual["width"] for row in visual["terrain"])
    assert any(agent[2] == "A" for agent in visual["agents"])
    assert any(agent[2] == "a" for agent in visual["agents"])
    diff = mod.diff_observation(data, data["previous"])
    draft = mod.build_diary_draft(data, diff, ())
    assert draft["haloWorldMapVisual"] == visual
    assert draft["haloWorldMapNarration"].startswith("周辺を含む合成地図です。")


def test_halo_world_layout_requires_exact_observed_region_set():
    mod = runtime()
    data = _halo_layout_observation(load_fixture())
    data["worldLayout"]["regions"].pop()

    with pytest.raises(mod.ObserverRuntimeError, match="does not match the observed regions"):
        mod.validate_observation(data)


def test_halo_world_layout_rejects_direction_inconsistent_origin():
    mod = runtime()
    data = mod.validate_observation(_halo_layout_observation(load_fixture()))
    data["worldLayout"]["regions"][1]["globalCellOrigin"] = {"x": 2, "y": -1}

    with pytest.raises(mod.ObserverRuntimeError, match="topology and global cell origins"):
        mod.render_halo_world_map(data)


def _large_passive_snapshot(region_id):
    return {
        "schemaVersion": 1,
        "worldId": "world-1",
        "regionId": region_id,
        "revision": 1,
        "tick": 1,
        "seed": 1,
        "rngState": 1,
        "width": 40,
        "height": 24,
        "tiles": [
            {"x": x, "y": y, "terrain": "plain"}
            for y in range(24)
            for x in range(40)
        ],
        "factions": [],
        "agents": [
            {"id": f"agent-{region_id}", "hp": 1, "position": {"x": 19, "y": 11}},
        ],
        "structures": [],
        "events": [],
        "processedCommandIds": [],
    }


def test_combined_halo_map_stays_within_display_bounds_for_full_radius_one_halo():
    mod = runtime()
    center = _large_passive_snapshot("center")
    offsets = {
        "east": (23, -11),
        "northEast": (12, -23),
        "northWest": (-11, -12),
        "west": (-23, 11),
        "southWest": (-12, 23),
        "southEast": (11, 12),
    }
    neighbors = []
    layout_regions = [{"regionId": "center", "globalCellOrigin": {"x": 0, "y": 0}}]
    for direction, (dx, dy) in offsets.items():
        region_id = f"region-{direction}"
        neighbors.append({
            "regionId": region_id,
            "direction": direction,
            "snapshot": _large_passive_snapshot(region_id),
        })
        layout_regions.append({"regionId": region_id, "globalCellOrigin": {"x": dx, "y": dy}})
    observation = {
        "snapshot": center,
        "halo": {"schemaVersion": 1, "centerRegion": "center", "radius": 1, "neighbors": neighbors},
        "worldLayout": {"schemaVersion": 1, "coordinateSpace": "global-grid", "regions": layout_regions},
    }

    rendered = mod.render_halo_world_map(observation)
    lines = rendered.splitlines()

    assert len(lines) == mod.OBSERVER_MAP_MAX_HEIGHT + 1
    assert all(len(line) <= mod.OBSERVER_MAP_MAX_WIDTH for line in lines[1:])
    assert "A" in rendered


def test_combined_halo_map_rejects_living_entities_in_inactive_envelope_corners():
    mod = runtime()
    data = mod.validate_observation(_halo_layout_observation(load_fixture()))
    data["snapshot"]["structures"][0]["position"] = {"x": 2, "y": 2}

    with pytest.raises(mod.ObserverRuntimeError, match="outside the active hex"):
        mod.render_halo_world_map(data)


def _halo_record(mod, data, observed_at="2026-12-06T12:00:00+09:00"):
    return mod.build_record(
        data,
        observed_at=observed_at,
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(data, None),
        topics=[],
    )


def test_halo_population_history_is_seeded_appended_and_same_tick_idempotent():
    mod = runtime()
    first = _halo_observation(load_fixture())
    record = _halo_record(mod, first)

    entry = record["haloPopulationHistory"][0]
    assert entry["regionId"] == "garden-2"
    assert entry["direction"] == "east"
    assert [(point["tick"], point["populationLiving"]) for point in entry["points"]] == [(43, 2)]

    current = copy.deepcopy(first)
    current["snapshot"]["tick"] += 1
    neighbor = current["halo"]["neighbors"][0]["snapshot"]
    neighbor["tick"] += 1
    _add_halo_agents(neighbor, 1)
    updated = mod.build_record(
        current,
        observed_at="2026-12-06T12:05:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(current, record),
        topics=[],
    )
    points = updated["haloPopulationHistory"][0]["points"]
    assert [(point["tick"], point["populationLiving"]) for point in points] == [(43, 2), (44, 3)]

    same_tick = mod.build_record(
        current,
        observed_at="2026-12-06T12:06:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(current, updated),
        topics=[],
    )
    assert same_tick["haloPopulationHistory"][0]["points"] == points


def test_halo_population_history_bootstraps_legacy_census_and_is_capped():
    mod = runtime()
    first = _halo_observation(load_fixture())
    record = _halo_record(mod, first)
    legacy = copy.deepcopy(record)
    del legacy["haloPopulationHistory"]

    same = copy.deepcopy(first)
    assert mod.should_persist(same, legacy) is True

    current = copy.deepcopy(first)
    current["snapshot"]["tick"] += 1
    current["halo"]["neighbors"][0]["snapshot"]["tick"] += 1
    diff = mod.diff_observation(current, legacy)
    assert [(point["tick"], point["populationLiving"]) for point in diff["haloPopulationHistory"][0]["points"]] == [(43, 2)]

    legacy["haloPopulationHistory"] = [{
        "regionId": "garden-2",
        "direction": "east",
        "points": [
            {
                "tick": tick,
                "observedAt": "2026-12-06T11:00:00+09:00",
                "populationLiving": 2,
            }
            for tick in range(20, 43)
        ] + [{
            "tick": 43,
            "observedAt": "2026-12-06T12:00:00+09:00",
            "populationLiving": 2,
        }],
    }]
    updated = mod.build_record(
        current,
        observed_at="2026-12-06T12:05:00+09:00",
        source_base_url="https://moyo.bluemoon.works",
        diff=mod.diff_observation(current, legacy),
        topics=[],
    )
    points = updated["haloPopulationHistory"][0]["points"]
    assert len(points) == mod.OBSERVER_HALO_POPULATION_HISTORY_CAP
    assert points[0]["tick"] == 21
    assert points[-1]["tick"] == 44


def test_halo_population_history_rejects_census_mismatch_same_tick_change_and_regression():
    mod = runtime()
    first = _halo_observation(load_fixture())
    record = _halo_record(mod, first)

    mismatched = copy.deepcopy(record)
    mismatched["haloPopulationHistory"][0]["points"][-1]["populationLiving"] = 99
    with pytest.raises(ValueError, match="must end at its census"):
        mod.diff_observation(first, mismatched)

    same_tick_changed = copy.deepcopy(first)
    same_tick_changed["halo"]["neighbors"][0]["snapshot"]["agents"].pop(0)
    with pytest.raises(ValueError, match="same-tick halo population"):
        mod.build_record(
            same_tick_changed,
            observed_at="2026-12-06T12:05:00+09:00",
            source_base_url="https://moyo.bluemoon.works",
            diff=mod.diff_observation(same_tick_changed, record),
            topics=[],
        )

    regressed = copy.deepcopy(record)
    current = copy.deepcopy(first)
    current["halo"]["neighbors"][0]["snapshot"]["tick"] -= 1
    with pytest.raises(ValueError, match="tick regressed"):
        mod.build_record(
            current,
            observed_at="2026-12-06T12:05:00+09:00",
            source_base_url="https://moyo.bluemoon.works",
            diff=mod.diff_observation(current, regressed),
            topics=[],
        )


def test_halo_population_history_validation_is_exact_bounded_and_ordered():
    mod = runtime()
    valid = [{
        "regionId": "garden-2",
        "direction": "east",
        "points": [{
            "tick": 43,
            "observedAt": "2026-12-06T12:00:00+09:00",
            "populationLiving": 2,
        }],
    }]
    assert mod.validate_halo_population_history(valid)[0]["points"][0]["populationLiving"] == 2

    extra_field = copy.deepcopy(valid)
    extra_field[0]["unexpected"] = True
    with pytest.raises(ValueError, match="entry fields"):
        mod.validate_halo_population_history(extra_field)

    duplicated_tick = copy.deepcopy(valid)
    duplicated_tick[0]["points"].append(dict(duplicated_tick[0]["points"][0]))
    with pytest.raises(ValueError, match="unique and ordered"):
        mod.validate_halo_population_history(duplicated_tick)

    duplicated_direction = valid + [copy.deepcopy(valid[0])]
    duplicated_direction[1]["regionId"] = "garden-3"
    with pytest.raises(ValueError, match="regions must be unique"):
        mod.validate_halo_population_history(duplicated_direction)

    too_many_points = copy.deepcopy(valid)
    too_many_points[0]["points"] = [
        {"tick": tick, "observedAt": "2026-12-06T12:00:00+09:00", "populationLiving": 2}
        for tick in range(mod.OBSERVER_HALO_POPULATION_HISTORY_CAP + 1)
    ]
    with pytest.raises(ValueError, match="bounded cap"):
        mod.validate_halo_population_history(too_many_points)


def test_halo_population_history_prunes_regions_absent_from_current_census():
    mod = runtime()
    history = (
        {
            "regionId": "garden-2",
            "direction": "east",
            "points": [{"tick": 43, "observedAt": "2026-12-06T12:00:00+09:00", "populationLiving": 2}],
        },
        {
            "regionId": "garden-3",
            "direction": "northEast",
            "points": [{"tick": 44, "observedAt": "2026-12-06T12:00:00+09:00", "populationLiving": 8}],
        },
    )
    current_halo = {
        "haloPresent": True,
        "radius": 1,
        "regions": [{
            "regionId": "garden-2",
            "direction": "east",
            "tick": 44,
            "populationLiving": 3,
            "activeStructures": 1,
            "buildingStructures": 0,
            "sharedWithCenter": 0,
            "migration": {"pioneerAgents": 0, "familyFollowers": 0, "agentsInvolved": 0},
        }],
    }

    updated = mod.update_halo_population_history(history, current_halo, "2026-12-06T12:05:00+09:00")
    assert [entry["regionId"] for entry in updated] == ["garden-2"]
    assert [(point["tick"], point["populationLiving"]) for point in updated[0]["points"]] == [(43, 2), (44, 3)]


def test_metrics_history_cross_region_counts_are_bounded_and_consistent():
    mod = runtime()
    valid = [
        {"tick": 1, "observedAt": "2026-12-06T12:00:00+09:00", "populationLiving": 10},
        {
            "tick": 2,
            "observedAt": "2026-12-06T12:05:00+09:00",
            "populationLiving": 11,
            "births": 2,
            "deaths": 1,
            "crossRegionArrivals": 1,
            "crossRegionDepartures": 1,
        },
    ]
    assert mod.validate_metrics_history(valid)[-1]["crossRegionArrivals"] == 1

    incomplete = copy.deepcopy(valid)
    del incomplete[-1]["crossRegionDepartures"]
    with pytest.raises(ValueError, match="cross-region migration is incomplete"):
        mod.validate_metrics_history(incomplete)

    too_many_arrivals = copy.deepcopy(valid)
    too_many_arrivals[-1]["crossRegionArrivals"] = 3
    with pytest.raises(ValueError, match="cross-region arrivals exceed"):
        mod.validate_metrics_history(too_many_arrivals)

    too_many_departures = copy.deepcopy(valid)
    too_many_departures[-1]["crossRegionDepartures"] = 2
    with pytest.raises(ValueError, match="cross-region departures exceed"):
        mod.validate_metrics_history(too_many_departures)


def _resource_ready_observation(data):
    inventories = {
        "agent-1": {"wood": 1, "stone": 0, "food": 0},
        "agent-3": {"wood": 2, "stone": 1, "food": 2},
        "agent-4": {"wood": 0, "stone": 3, "food": 1},
    }
    energies = {"agent-1": 0, "agent-3": 5, "agent-4": 3}
    for agent in data["snapshot"]["agents"]:
        if agent["id"] in inventories:
            agent["inventory"] = dict(inventories[agent["id"]])
            agent["energy"] = energies[agent["id"]]
    data["snapshot"]["factions"][0]["resources"] = {"wood": 10, "stone": 20, "food": 5}
    resources = [
        {"kind": "wood", "amount": 3, "maxAmount": 5},
        {"kind": "stone", "amount": 2, "maxAmount": 4},
        {"kind": "food", "amount": 4, "maxAmount": 8},
    ]
    for tile, resource in zip(data["snapshot"]["tiles"], resources):
        tile["resource"] = dict(resource)
    return data


def test_resource_metrics_aggregate_tile_storage_and_living_agent_inventories():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    baseline = mod.normalize_observation(data)["metrics"]["resources"]
    assert baseline["agentFieldsPresent"] is False
    assert baseline["carried"] == {"wood": 0, "stone": 0, "food": 0}
    assert baseline["factionResourcesPresent"] is False

    enriched = _resource_ready_observation(copy.deepcopy(data))
    metrics = mod.normalize_observation(enriched)["metrics"]["resources"]
    assert metrics == {
        "agentFieldsPresent": True,
        "carried": {"wood": 3, "stone": 4, "food": 3},
        "noCarriedFoodAgents": 1,
        "energyZeroAgents": 1,
        "factionResourcesPresent": True,
        "stored": {"wood": 10, "stone": 20, "food": 5},
        "tile": {"wood": 3, "stone": 2, "food": 4},
        "tileCapacity": {"wood": 5, "stone": 4, "food": 8},
        "tilePositive": {"wood": 1, "stone": 1, "food": 1},
        "tileDepleted": {"wood": 0, "stone": 0, "food": 0},
    }

    partial = copy.deepcopy(metrics)
    del partial["tilePositive"]
    with pytest.raises(ValueError, match="tile availability fields are incomplete"):
        mod.validate_resource_metrics(partial)

    inconsistent = copy.deepcopy(metrics)
    inconsistent["tilePositive"]["wood"] = 0
    with pytest.raises(ValueError, match="tile availability is inconsistent"):
        mod.validate_resource_metrics(inconsistent)


def test_resource_metrics_fail_closed_on_malformed_or_partial_fields():
    mod = runtime()

    def broken(mutate, match):
        data = _resource_ready_observation(copy.deepcopy(load_fixture()))
        mutate(data)
        with pytest.raises(ValueError, match=match):
            mod.normalize_observation(data)

    broken(
        lambda data: data["snapshot"]["tiles"][0]["resource"].update({"amount": 6}),
        "exceeds its capacity",
    )
    broken(
        lambda data: data["snapshot"]["tiles"][0]["resource"].pop("maxAmount"),
        "resource fields are invalid",
    )
    broken(
        lambda data: data["snapshot"]["agents"][0].pop("inventory"),
        "agent resource fields are incomplete",
    )
    broken(
        lambda data: data["snapshot"]["factions"].append({"id": "faction-b", "name": "B"}),
        "faction resource fields are incomplete",
    )


def test_previous_resource_metrics_are_validated_against_the_living_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    resources = copy.deepcopy(current["metrics"]["resources"])
    resources["agentFieldsPresent"] = True
    resources["noCarriedFoodAgents"] = len(current["livingAgentIds"]) + 1
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "resources": resources,
        },
    }
    with pytest.raises(ValueError, match="resource census exceeds"):
        mod.diff_observation(data, previous)


def _inventory_capacity_ready_observation(data):
    data = _resource_ready_observation(data)
    capacities = {"agent-1": 1, "agent-3": 8, "agent-4": 4}
    for agent in data["snapshot"]["agents"]:
        if agent["id"] in capacities:
            agent["capacity"] = capacities[agent["id"]]
        elif agent["id"] == "agent-2":
            agent["capacity"] = 1
            agent["inventory"] = {"wood": 999, "stone": 999, "food": 999}
    return data


def test_inventory_capacity_metrics_are_aggregate_and_ignore_dead_agents():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    baseline = mod.normalize_observation(data)["metrics"]["inventoryCapacity"]
    assert baseline == {
        "inventoryCapacityPresent": False,
        "observedAgents": 0,
        "totalCapacity": 0,
        "totalLoad": 0,
        "fullAgents": 0,
        "minCapacity": 0,
        "maxCapacity": 0,
    }

    enriched = _inventory_capacity_ready_observation(copy.deepcopy(data))
    metrics = mod.normalize_observation(enriched)["metrics"]["inventoryCapacity"]
    assert metrics == {
        "inventoryCapacityPresent": True,
        "observedAgents": 3,
        "totalCapacity": 13,
        "totalLoad": 10,
        "fullAgents": 2,
        "minCapacity": 1,
        "maxCapacity": 8,
    }
    assert "agent-1" not in repr(metrics)


def test_inventory_capacity_metrics_fail_closed_on_malformed_or_partial_fields():
    mod = runtime()

    def broken(mutate, match):
        data = _inventory_capacity_ready_observation(copy.deepcopy(load_fixture()))
        mutate(data)
        with pytest.raises(ValueError, match=match):
            mod.normalize_observation(data)

    broken(
        lambda data: data["snapshot"]["agents"][0].pop("capacity"),
        "agent capacity fields are incomplete",
    )
    broken(
        lambda data: data["snapshot"]["agents"][0].update({"capacity": 0}),
        "agent capacity is invalid",
    )
    broken(
        lambda data: data["snapshot"]["agents"][0]["inventory"].update({"food": 2}),
        "inventory exceeds its capacity",
    )

    valid = {
        "inventoryCapacityPresent": True,
        "observedAgents": 3,
        "totalCapacity": 13,
        "totalLoad": 10,
        "fullAgents": 2,
        "minCapacity": 1,
        "maxCapacity": 8,
    }
    missing_key = dict(valid)
    missing_key.pop("totalLoad")
    with pytest.raises(ValueError, match="inventory capacity metrics fields"):
        mod.validate_inventory_capacity_metrics(missing_key)
    for key, value in (
        ("fullAgents", 4),
        ("totalLoad", 14),
        ("minCapacity", 9),
        ("totalCapacity", 2),
    ):
        inconsistent = dict(valid, **{key: value})
        with pytest.raises(ValueError, match="inventory capacity"):
            mod.validate_inventory_capacity_metrics(inconsistent)


def test_previous_inventory_capacity_metrics_must_match_the_living_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    inventory_capacity = copy.deepcopy(current["metrics"]["inventoryCapacity"])
    inventory_capacity.update({
        "inventoryCapacityPresent": True,
        "observedAgents": len(current["livingAgentIds"]) + 1,
        "totalCapacity": 96,
        "totalLoad": 80,
        "fullAgents": 1,
        "minCapacity": 24,
        "maxCapacity": 24,
    })
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "inventoryCapacity": inventory_capacity,
        },
    }
    with pytest.raises(ValueError, match="inventory capacity census must match"):
        mod.diff_observation(data, previous)


def test_inventory_capacity_history_is_stored_and_same_tick_backfilled_once():
    mod = runtime()
    data = _inventory_capacity_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=diff,
    )
    point = record["metricsHistory"][-1]
    expected = {
        "inventoryCapacityObservedAgents": 3,
        "inventoryCapacityTotal": 13,
        "inventoryLoadTotal": 10,
        "inventoryFullAgents": 2,
    }
    assert {key: point[key] for key in expected} == expected

    legacy = copy.deepcopy(record)
    for key in expected:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=same_tick,
    )
    point = rebuilt["metricsHistory"][-1]
    assert {key: point[key] for key in expected} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["inventoryFullAgents"] = 1
    with pytest.raises(ValueError, match="inventory capacity history must end at its census"):
        mod.diff_observation(data, drifted)


def test_inventory_capacity_history_schema_is_fixed_and_bounded():
    mod = runtime()
    valid = [
        {"tick": 1, "observedAt": "2026-12-15T00:00:00+09:00", "populationLiving": 0},
        {
            "tick": 2,
            "observedAt": "2026-12-15T00:05:00+09:00",
            "populationLiving": 3,
            "inventoryCapacityObservedAgents": 3,
            "inventoryCapacityTotal": 13,
            "inventoryLoadTotal": 10,
            "inventoryFullAgents": 2,
        },
    ]
    assert mod.validate_metrics_history(valid)[-1]["inventoryCapacityTotal"] == 13

    incomplete = copy.deepcopy(valid)
    del incomplete[-1]["inventoryLoadTotal"]
    with pytest.raises(ValueError, match="inventory capacity census is incomplete"):
        mod.validate_metrics_history(incomplete)

    wrong_denominator = copy.deepcopy(valid)
    wrong_denominator[-1]["inventoryCapacityObservedAgents"] = 2
    with pytest.raises(ValueError, match="inventory capacity census exceeds"):
        mod.validate_metrics_history(wrong_denominator)

    inconsistent = copy.deepcopy(valid)
    inconsistent[-1]["inventoryLoadTotal"] = 14
    with pytest.raises(ValueError, match="inventory capacity totals are inconsistent"):
        mod.validate_metrics_history(inconsistent)

    fabricated_empty = copy.deepcopy(valid)
    fabricated_empty[0].update({
        "inventoryCapacityObservedAgents": 0,
        "inventoryCapacityTotal": 1,
        "inventoryLoadTotal": 0,
        "inventoryFullAgents": 0,
    })
    with pytest.raises(ValueError, match="empty inventory capacity census"):
        mod.validate_metrics_history(fabricated_empty)


def test_inventory_composition_metrics_are_aggregate_and_ignore_dead_agents():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    baseline = mod.normalize_observation(data)["metrics"]["inventoryComposition"]
    assert baseline == {
        "inventoryCompositionPresent": False,
        "observedAgents": 0,
        "emptyAgents": 0,
        "foodOnlyAgents": 0,
        "materialOnlyAgents": 0,
        "mixedAgents": 0,
    }

    enriched = _resource_ready_observation(copy.deepcopy(data))
    metrics = mod.normalize_observation(enriched)["metrics"]["inventoryComposition"]
    assert metrics == {
        "inventoryCompositionPresent": True,
        "observedAgents": 3,
        "emptyAgents": 0,
        "foodOnlyAgents": 0,
        "materialOnlyAgents": 1,
        "mixedAgents": 2,
    }
    assert "agent-1" not in repr(metrics)
    assert "wood" not in repr(metrics)


def test_inventory_composition_metrics_fail_closed_on_malformed_or_partial_fields():
    mod = runtime()
    valid = {
        "inventoryCompositionPresent": True,
        "observedAgents": 3,
        "emptyAgents": 0,
        "foodOnlyAgents": 0,
        "materialOnlyAgents": 1,
        "mixedAgents": 2,
    }
    missing_key = dict(valid)
    missing_key.pop("mixedAgents")
    with pytest.raises(ValueError, match="inventory composition metrics fields"):
        mod.validate_inventory_composition_metrics(missing_key)
    for key, value in (
        ("emptyAgents", 1),
        ("materialOnlyAgents", 4),
        ("mixedAgents", -1),
    ):
        inconsistent = dict(valid, **{key: value})
        with pytest.raises(ValueError, match="inventory composition"):
            mod.validate_inventory_composition_metrics(inconsistent)

    partial = {
        "agents": [
            {"id": "live-1", "hp": 10, "inventory": {"wood": 0, "stone": 0, "food": 1}},
            {"id": "live-2", "hp": 10},
        ]
    }
    with pytest.raises(ValueError, match="inventory fields are incomplete"):
        mod.inventory_composition_metrics(partial)
    invalid = {
        "agents": [{"id": "live-1", "hp": 10, "inventory": {"wood": 0, "stone": 0}}]
    }
    with pytest.raises(ValueError, match="inventory"):
        mod.inventory_composition_metrics(invalid)


def test_previous_inventory_composition_metrics_must_match_the_living_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    observed = len(current["livingAgentIds"]) + 1
    inventory_composition = copy.deepcopy(current["metrics"]["inventoryComposition"])
    inventory_composition.update({
        "inventoryCompositionPresent": True,
        "observedAgents": observed,
        "emptyAgents": 0,
        "foodOnlyAgents": observed,
        "materialOnlyAgents": 0,
        "mixedAgents": 0,
    })
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "inventoryComposition": inventory_composition,
        },
    }
    with pytest.raises(ValueError, match="inventory composition census must match"):
        mod.diff_observation(data, previous)


def test_inventory_composition_history_is_stored_and_same_tick_backfilled_once():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=diff,
    )
    point = record["metricsHistory"][-1]
    expected = {
        "inventoryCompositionObservedAgents": 3,
        "inventoryEmptyAgents": 0,
        "inventoryFoodOnlyAgents": 0,
        "inventoryMaterialOnlyAgents": 1,
        "inventoryMixedAgents": 2,
    }
    assert {key: point[key] for key in expected} == expected

    legacy = copy.deepcopy(record)
    for key in expected:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=same_tick,
    )
    point = rebuilt["metricsHistory"][-1]
    assert {key: point[key] for key in expected} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["inventoryFoodOnlyAgents"] = 1
    drifted["metricsHistory"][-1]["inventoryMixedAgents"] = 1
    with pytest.raises(ValueError, match="inventory composition history must end at its census"):
        mod.diff_observation(data, drifted)


def test_inventory_composition_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = [
        {"tick": 1, "observedAt": "2026-12-15T00:00:00+09:00", "populationLiving": 0},
        {
            "tick": 2,
            "observedAt": "2026-12-15T00:05:00+09:00",
            "populationLiving": 3,
            "inventoryCompositionObservedAgents": 3,
            "inventoryEmptyAgents": 0,
            "inventoryFoodOnlyAgents": 0,
            "inventoryMaterialOnlyAgents": 1,
            "inventoryMixedAgents": 2,
        },
    ]
    assert mod.validate_metrics_history(valid)[-1]["inventoryMixedAgents"] == 2

    incomplete = copy.deepcopy(valid)
    del incomplete[-1]["inventoryMixedAgents"]
    with pytest.raises(ValueError, match="inventory composition census is incomplete"):
        mod.validate_metrics_history(incomplete)

    wrong_denominator = copy.deepcopy(valid)
    wrong_denominator[-1]["inventoryCompositionObservedAgents"] = 2
    with pytest.raises(ValueError, match="inventory composition census exceeds"):
        mod.validate_metrics_history(wrong_denominator)

    inconsistent = copy.deepcopy(valid)
    inconsistent[-1]["inventoryEmptyAgents"] = 1
    with pytest.raises(ValueError, match="inventory composition census exceeds"):
        mod.validate_metrics_history(inconsistent)

    unknown = copy.deepcopy(valid)
    unknown[-1]["inventorySecrets"] = 1
    with pytest.raises(ValueError, match="unknown fields"):
        mod.validate_metrics_history(unknown)


def _energy_ready_observation(data):
    data = _resource_ready_observation(data)
    energies = {"agent-1": 0, "agent-3": 30, "agent-4": 80}
    for agent in data["snapshot"]["agents"]:
        if agent["id"] in energies:
            agent["energy"] = energies[agent["id"]]
    return data


def test_energy_vitals_metrics_are_aggregate_and_ignore_dead_agents():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    baseline = mod.normalize_observation(data)["metrics"]["energyVitals"]
    assert baseline == {
        "energyVitalsPresent": False,
        "observedAgents": 0,
        "energyTotal": 0,
        "energyMin": 0,
        "energyMax": 0,
        "energyExhaustedAgents": 0,
        "energyLowAgents": 0,
        "energyMidAgents": 0,
        "energyHighAgents": 0,
    }

    enriched = _energy_ready_observation(copy.deepcopy(data))
    metrics = mod.normalize_observation(enriched)["metrics"]["energyVitals"]
    assert metrics == {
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
    assert "agent-1" not in repr(metrics)


def test_energy_vitals_metrics_fail_closed_on_malformed_or_partial_fields():
    mod = runtime()

    valid = {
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
    missing_key = dict(valid)
    missing_key.pop("energyTotal")
    with pytest.raises(ValueError, match="energy vitals metrics fields"):
        mod.validate_energy_vitals_metrics(missing_key)
    for key, value in (
        ("energyExhaustedAgents", 2),
        ("energyTotal", 241),
        ("energyMin", 81),
        ("energyHighAgents", 4),
    ):
        inconsistent = dict(valid, **{key: value})
        with pytest.raises(ValueError, match="energy vitals"):
            mod.validate_energy_vitals_metrics(inconsistent)

    partial = {
        "agents": [
            {"id": "live-1", "hp": 10, "energy": 30},
            {"id": "live-2", "hp": 10},
        ]
    }
    with pytest.raises(ValueError, match="energy fields are incomplete"):
        mod.energy_vitals_metrics(partial)
    invalid = {
        "agents": [{"id": "live-1", "hp": 10, "energy": mod.OBSERVER_AGENT_ENERGY_MAX + 1}]
    }
    with pytest.raises(ValueError, match="agent energy is invalid"):
        mod.energy_vitals_metrics(invalid)


def test_previous_energy_vitals_metrics_must_match_the_living_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    energy_vitals = copy.deepcopy(current["metrics"]["energyVitals"])
    energy_vitals.update({
        "energyVitalsPresent": True,
        "observedAgents": len(current["livingAgentIds"]) + 1,
        "energyTotal": (len(current["livingAgentIds"]) + 1) * 100,
        "energyMin": 100,
        "energyMax": 100,
        "energyHighAgents": len(current["livingAgentIds"]) + 1,
    })
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "energyVitals": energy_vitals,
        },
    }
    with pytest.raises(ValueError, match="energy vitals census must match"):
        mod.diff_observation(data, previous)


def test_energy_vitals_history_is_stored_and_same_tick_backfilled_once():
    mod = runtime()
    data = _energy_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=diff,
    )
    point = record["metricsHistory"][-1]
    expected = {
        "energyObservedAgents": 3,
        "energyTotal": 110,
        "energyExhaustedAgents": 1,
        "energyLowAgents": 0,
        "energyMidAgents": 1,
        "energyHighAgents": 1,
    }
    assert {key: point[key] for key in expected} == expected

    legacy = copy.deepcopy(record)
    for key in expected:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=same_tick,
    )
    point = rebuilt["metricsHistory"][-1]
    assert {key: point[key] for key in expected} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["energyExhaustedAgents"] = 0
    drifted["metricsHistory"][-1]["energyLowAgents"] = 1
    with pytest.raises(ValueError, match="energy vitals history must end at its census"):
        mod.diff_observation(data, drifted)


def test_energy_vitals_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = [
        {"tick": 1, "observedAt": "2026-12-15T00:00:00+09:00", "populationLiving": 0},
        {
            "tick": 2,
            "observedAt": "2026-12-15T00:05:00+09:00",
            "populationLiving": 3,
            "energyObservedAgents": 3,
            "energyTotal": 110,
            "energyExhaustedAgents": 1,
            "energyLowAgents": 0,
            "energyMidAgents": 1,
            "energyHighAgents": 1,
        },
    ]
    assert mod.validate_metrics_history(valid)[-1]["energyTotal"] == 110

    incomplete = copy.deepcopy(valid)
    del incomplete[-1]["energyLowAgents"]
    with pytest.raises(ValueError, match="energy census is incomplete"):
        mod.validate_metrics_history(incomplete)

    wrong_denominator = copy.deepcopy(valid)
    wrong_denominator[-1]["energyObservedAgents"] = 2
    with pytest.raises(ValueError, match="energy census exceeds"):
        mod.validate_metrics_history(wrong_denominator)

    inconsistent = copy.deepcopy(valid)
    inconsistent[-1]["energyTotal"] = 301
    with pytest.raises(ValueError, match="energy total is inconsistent"):
        mod.validate_metrics_history(inconsistent)

    fabricated_empty = copy.deepcopy(valid)
    fabricated_empty[0].update({
        "energyObservedAgents": 0,
        "energyTotal": 1,
        "energyExhaustedAgents": 0,
        "energyLowAgents": 0,
        "energyMidAgents": 0,
        "energyHighAgents": 0,
    })
    with pytest.raises(ValueError, match="empty energy census"):
        mod.validate_metrics_history(fabricated_empty)


def _trait_ready_observation(data):
    traits = {
        "agent-1": {"vitality": 1.0, "carryingCapacity": 0.95},
        "agent-3": {"vitality": 1.1, "carryingCapacity": 1.05},
        "agent-4": {"vitality": 0.9, "carryingCapacity": 1.0},
    }
    for agent in data["snapshot"]["agents"]:
        if agent["id"] in traits:
            agent["heritableTraits"] = traits[agent["id"]]
    return data


def test_metrics_history_reproductive_fields_are_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-15T12:00:00+09:00",
        "populationLiving": 4,
        "reproductiveRoleObservedAgents": 3,
        "gestationalAgents": 2,
        "partnerAgents": 1,
        "birthExperiencedAgents": 2,
        "postpartumCooldownAgents": 1,
    }
    assert mod.validate_metrics_history([valid])[0]["postpartumCooldownAgents"] == 1

    partial = dict(valid)
    del partial["partnerAgents"]
    with pytest.raises(ValueError, match="reproductive census is incomplete"):
        mod.validate_metrics_history([partial])

    too_many = dict(valid, reproductiveRoleObservedAgents=5, gestationalAgents=4)
    with pytest.raises(ValueError, match="reproductive census exceeds its population"):
        mod.validate_metrics_history([too_many])

    wrong_roles = dict(valid, gestationalAgents=3)
    with pytest.raises(ValueError, match="reproductive roles are inconsistent"):
        mod.validate_metrics_history([wrong_roles])

    wrong_cooldown = dict(valid, postpartumCooldownAgents=3)
    with pytest.raises(ValueError, match="postpartum census is inconsistent"):
        mod.validate_metrics_history([wrong_cooldown])


def _reproductive_ready_observation(data):
    roles = {
        "agent-1": {"reproductiveRole": "gestational", "lastBirthTick": 10},
        "agent-3": {"reproductiveRole": "partner"},
        "agent-4": {"reproductiveRole": "gestational", "lastBirthTick": 20},
    }
    for agent in data["snapshot"]["agents"]:
        if agent["id"] in roles:
            agent.update(roles[agent["id"]])
    return data


def _lineage_ready_observation(data):
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"].update({
        "lifeStage": "juvenile",
        "parents": ["parent-1", "parent-2"],
        "lineage": {"generation": 1, "grandparents": ["gp-1", "gp-2"]},
        "pregnancy": {"partnerId": "agent-3", "conceivedAtTick": 40, "dueAtTick": 44},
    })
    agents["agent-3"].update({
        "lifeStage": "infant",
        "parents": ["parent-1", "parent-2"],
        "lineage": {"generation": 1, "grandparents": ["gp-1", "gp-2"]},
    })
    agents["agent-4"].update({
        "parents": ["parent-3", "parent-4"],
        "lineage": {"generation": 2, "grandparents": ["gp-1", "gp-2", "gp-3", "gp-4"]},
    })
    return data


def test_lineage_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _lineage_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = {
        "lineageRecords": 3,
        "lineageParentedAgents": 3,
        "lineageMaxGeneration": 2,
        "lineageFamilyGroups": 2,
        "lineageLargestSiblingGroup": 2,
        "lineagePregnancies": 1,
        "lineageInfantAgents": 1,
        "lineageJuvenileAgents": 1,
        "lineageAdultAgents": 1,
        "lineageElderAgents": 0,
    }
    assert {key: latest[key] for key in mod.OBSERVER_LINEAGE_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["lineagePregnancies"] += 1
    with pytest.raises(ValueError, match="lineage history must end at its census"):
        mod.diff_observation(data, drifted)

    rollout_legacy = copy.deepcopy(record)
    for history_entry in rollout_legacy["metricsHistory"]:
        for key in mod.OBSERVER_LINEAGE_HISTORY_KEYS:
            history_entry.pop(key, None)
    same_tick_diff = mod.diff_observation(data, rollout_legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert {key: rebuilt["metricsHistory"][-1][key] for key in mod.OBSERVER_LINEAGE_HISTORY_KEYS} == expected


def test_reproductive_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _reproductive_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = {
        "reproductiveRoleObservedAgents": 3,
        "gestationalAgents": 2,
        "partnerAgents": 1,
        "birthExperiencedAgents": 2,
        "postpartumCooldownAgents": 2,
    }
    assert {key: latest[key] for key in mod.OBSERVER_REPRODUCTIVE_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["birthExperiencedAgents"] += 1
    with pytest.raises(ValueError, match="reproductive history must end at its census"):
        mod.diff_observation(data, drifted)

    rollout_legacy = copy.deepcopy(record)
    for history_entry in rollout_legacy["metricsHistory"]:
        for key in mod.OBSERVER_REPRODUCTIVE_HISTORY_KEYS:
            history_entry.pop(key, None)
    same_tick_diff = mod.diff_observation(data, rollout_legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert {key: rebuilt["metricsHistory"][-1][key] for key in mod.OBSERVER_REPRODUCTIVE_HISTORY_KEYS} == expected

    absent_diff = mod.diff_observation(load_fixture(), load_fixture()["previous"])
    absent_record = mod.build_record(
        load_fixture(),
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=absent_diff,
    )
    absent_latest = absent_record["metricsHistory"][-1]
    assert {key: absent_latest[key] for key in mod.OBSERVER_REPRODUCTIVE_HISTORY_KEYS} == {
        "reproductiveRoleObservedAgents": 0,
        "gestationalAgents": 0,
        "partnerAgents": 0,
        "birthExperiencedAgents": 0,
        "postpartumCooldownAgents": 0,
    }


def test_trait_metrics_are_aggregate_milli_stats_and_ignore_dead_agents():
    mod = runtime()
    data = _trait_ready_observation(copy.deepcopy(load_fixture()))
    data["snapshot"]["agents"][1]["heritableTraits"] = {"vitality": "dead", "carryingCapacity": 1}

    traits = mod.normalize_observation(data)["metrics"]["traits"]

    assert traits == {
        "traitsPresent": True,
        "observedAgents": 3,
        "vitalityAverageMilli": 1000,
        "vitalityMinMilli": 900,
        "vitalityMaxMilli": 1100,
        "carryingCapacityAverageMilli": 1000,
        "carryingCapacityMinMilli": 950,
        "carryingCapacityMaxMilli": 1050,
    }
    serialized = json.dumps(traits, ensure_ascii=False)
    assert "agent-1" not in serialized and "agent-3" not in serialized
    assert "1.1" not in serialized and "0.95" not in serialized

    absent = mod.normalize_observation(load_fixture())["metrics"]["traits"]
    assert absent == {
        "traitsPresent": False,
        "observedAgents": 0,
        "vitalityAverageMilli": 0,
        "vitalityMinMilli": 0,
        "vitalityMaxMilli": 0,
        "carryingCapacityAverageMilli": 0,
        "carryingCapacityMinMilli": 0,
        "carryingCapacityMaxMilli": 0,
    }


def test_trait_metrics_accept_partial_legacy_coverage():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["agents"][0]["heritableTraits"] = {
        "vitality": 1.024,
        "carryingCapacity": 0.976,
    }

    traits = mod.normalize_observation(data)["metrics"]["traits"]

    assert traits["traitsPresent"] is True
    assert traits["observedAgents"] == 1
    assert traits["vitalityAverageMilli"] == 1024
    assert traits["carryingCapacityAverageMilli"] == 976
    assert mod.normalize_observation(data)["metrics"]["lineage"]["demographicsPresent"] is True


def test_pregnancy_partner_traits_are_validated_without_persisting_them():
    mod = runtime()
    data = _trait_ready_observation(copy.deepcopy(load_fixture()))
    data["snapshot"]["agents"][0]["pregnancy"] = {
        "partnerId": "agent-3",
        "conceivedAtTick": 1,
        "dueAtTick": 2,
        "partnerTraits": {"vitality": 1.01, "carryingCapacity": 0.99},
    }
    normalized = mod.normalize_observation(data)
    assert normalized["metrics"]["lineage"]["pregnancies"] == 1
    assert "partnerTraits" not in json.dumps(normalized["metrics"], ensure_ascii=False)

    malformed = copy.deepcopy(data)
    malformed["snapshot"]["agents"][0]["pregnancy"]["partnerTraits"] = {"vitality": 1.01}
    with pytest.raises(ValueError, match="partner traits are invalid"):
        mod.normalize_observation(malformed)


def test_trait_metrics_fail_closed_on_malformed_or_inconsistent_values():
    mod = runtime()
    malformed = _trait_ready_observation(copy.deepcopy(load_fixture()))
    malformed["snapshot"]["agents"][0]["heritableTraits"] = {"vitality": 1.0}
    with pytest.raises(ValueError, match="heritable traits are invalid"):
        mod.normalize_observation(malformed)

    invalid_type = _trait_ready_observation(copy.deepcopy(load_fixture()))
    invalid_type["snapshot"]["agents"][0]["heritableTraits"]["vitality"] = True
    with pytest.raises(ValueError, match="heritable trait value is invalid"):
        mod.normalize_observation(invalid_type)

    non_finite = _trait_ready_observation(copy.deepcopy(load_fixture()))
    non_finite["snapshot"]["agents"][0]["heritableTraits"]["vitality"] = float("nan")
    with pytest.raises(ValueError, match="heritable trait value is invalid"):
        mod.normalize_observation(non_finite)

    outside = _trait_ready_observation(copy.deepcopy(load_fixture()))
    outside["snapshot"]["agents"][0]["heritableTraits"]["vitality"] = 0.01
    with pytest.raises(ValueError, match="outside the bounded ratio"):
        mod.normalize_observation(outside)

    inconsistent = {
        "traitsPresent": True,
        "observedAgents": 2,
        "vitalityAverageMilli": 900,
        "vitalityMinMilli": 1000,
        "vitalityMaxMilli": 1100,
        "carryingCapacityAverageMilli": 1000,
        "carryingCapacityMinMilli": 1000,
        "carryingCapacityMaxMilli": 1000,
    }
    with pytest.raises(ValueError, match="range is inconsistent"):
        mod.validate_trait_metrics(inconsistent)


def test_metrics_history_trait_fields_are_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-15T12:00:00+09:00",
        "populationLiving": 3,
        "traitObservedAgents": 2,
        "traitVitalityAverageMilli": 1000,
        "traitCarryingCapacityAverageMilli": 1010,
    }
    assert mod.validate_metrics_history([valid])[0]["traitVitalityAverageMilli"] == 1000

    partial = dict(valid)
    del partial["traitCarryingCapacityAverageMilli"]
    with pytest.raises(ValueError, match="trait census is incomplete"):
        mod.validate_metrics_history([partial])

    too_many = dict(valid, traitObservedAgents=4)
    with pytest.raises(ValueError, match="trait census exceeds its population"):
        mod.validate_metrics_history([too_many])

    empty = dict(valid, traitObservedAgents=0, traitVitalityAverageMilli=1)
    with pytest.raises(ValueError, match="empty trait census is inconsistent"):
        mod.validate_metrics_history([empty])

    outside = dict(valid, traitVitalityAverageMilli=899)
    with pytest.raises(ValueError, match="trait averages are inconsistent"):
        mod.validate_metrics_history([outside])


def test_trait_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _trait_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = {
        "traitObservedAgents": 3,
        "traitVitalityAverageMilli": 1000,
        "traitCarryingCapacityAverageMilli": 1000,
    }
    assert {key: latest[key] for key in mod.OBSERVER_TRAIT_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["traitVitalityAverageMilli"] += 1
    with pytest.raises(ValueError, match="trait history must end at its census"):
        mod.diff_observation(data, drifted)

    rollout_legacy = copy.deepcopy(record)
    for history_entry in rollout_legacy["metricsHistory"]:
        for key in mod.OBSERVER_TRAIT_HISTORY_KEYS:
            history_entry.pop(key, None)
    same_tick_diff = mod.diff_observation(data, rollout_legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert {key: rebuilt["metricsHistory"][-1][key] for key in mod.OBSERVER_TRAIT_HISTORY_KEYS} == expected

    absent_diff = mod.diff_observation(load_fixture(), load_fixture()["previous"])
    absent_record = mod.build_record(
        load_fixture(),
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=absent_diff,
    )
    absent_latest = absent_record["metricsHistory"][-1]
    assert {key: absent_latest[key] for key in mod.OBSERVER_TRAIT_HISTORY_KEYS} == {
        "traitObservedAgents": 0,
        "traitVitalityAverageMilli": 0,
        "traitCarryingCapacityAverageMilli": 0,
    }


def test_previous_trait_metrics_are_validated_against_the_living_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    traits = {
        "traitsPresent": True,
        "observedAgents": len(current["livingAgentIds"]) + 1,
        "vitalityAverageMilli": 1000,
        "vitalityMinMilli": 1000,
        "vitalityMaxMilli": 1000,
        "carryingCapacityAverageMilli": 1000,
        "carryingCapacityMinMilli": 1000,
        "carryingCapacityMaxMilli": 1000,
    }
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "traits": traits,
        },
    }
    with pytest.raises(ValueError, match="heritable trait census exceeds"):
        mod.diff_observation(data, previous)


def _role_ready_observation(data):
    roles = {"agent-1": "forager", "agent-3": "builder", "agent-4": "builder", "agent-2": "scout"}
    for agent in data["snapshot"]["agents"]:
        agent["role"] = roles[agent["id"]]
    return data


def test_role_metrics_are_aggregate_counts_and_ignore_dead_agents():
    mod = runtime()
    data = _role_ready_observation(copy.deepcopy(load_fixture()))

    roles = mod.normalize_observation(data)["metrics"]["roles"]

    assert roles == {
        "rolesPresent": True,
        "observedAgents": 3,
        "counts": {"builder": 2, "forager": 1},
    }
    serialized = json.dumps(roles, ensure_ascii=False)
    assert "agent-1" not in serialized and "agent-3" not in serialized

    absent = mod.normalize_observation(load_fixture())["metrics"]["roles"]
    assert absent == {"rolesPresent": False, "observedAgents": 0, "counts": {}}


def test_role_metrics_fail_closed_on_malformed_or_excess_roles():
    mod = runtime()
    malformed = _role_ready_observation(copy.deepcopy(load_fixture()))
    malformed["snapshot"]["agents"][0]["role"] = "engineer"
    with pytest.raises(ValueError, match="agent role is invalid"):
        mod.normalize_observation(malformed)

    invalid_type = _role_ready_observation(copy.deepcopy(load_fixture()))
    invalid_type["snapshot"]["agents"][0]["role"] = None
    with pytest.raises(ValueError, match="agent role is invalid"):
        mod.normalize_observation(invalid_type)

    excess = {
        "rolesPresent": True,
        "observedAgents": 9,
        "counts": {f"role-{index}": 1 for index in range(mod.OBSERVER_ROLE_CAP + 1)},
    }
    with pytest.raises(ValueError, match="bounded role count"):
        mod.validate_role_metrics(excess)

    inconsistent = {
        "rolesPresent": True,
        "observedAgents": 2,
        "counts": {"forager": 1, "builder": 2},
    }
    with pytest.raises(ValueError, match="observed denominator"):
        mod.validate_role_metrics(inconsistent)


def test_previous_role_metrics_are_validated_against_the_living_set():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    current = mod.normalize_observation(data)
    previous = {
        "tick": current["tick"],
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "roles": {
                "rolesPresent": True,
                "observedAgents": len(current["livingAgentIds"]) + 1,
                "counts": {"forager": len(current["livingAgentIds"]) + 1},
            },
        },
    }
    with pytest.raises(ValueError, match="role census exceeds"):
        mod.diff_observation(data, previous)


def _role_history_values(**overrides):
    values = {
        "roleObservedAgents": 3,
        "roleBuilderAgents": 2,
        "roleWoodcutterAgents": 0,
        "roleMinerAgents": 0,
        "roleForagerAgents": 1,
        "roleScoutAgents": 0,
        "roleTraderAgents": 0,
    }
    values.update(overrides)
    return values


def test_role_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _role_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = _role_history_values()
    assert {key: latest[key] for key in mod.OBSERVER_ROLE_HISTORY_KEYS} == expected

    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_ROLE_HISTORY_KEYS:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick,
    )
    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_ROLE_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["roleObservedAgents"] = 2
    drifted["metricsHistory"][-1]["roleBuilderAgents"] = 1
    with pytest.raises(ValueError, match="role history must end at its census"):
        mod.diff_observation(data, drifted)


def test_role_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        **_role_history_values(),
    }
    assert mod.validate_metrics_history([valid])[0]["roleObservedAgents"] == 3

    partial_coverage = dict(valid, **_role_history_values(
        roleObservedAgents=2,
        roleBuilderAgents=1,
    ))
    assert mod.validate_metrics_history([partial_coverage])[0]["roleBuilderAgents"] == 1

    incomplete = dict(valid)
    del incomplete["roleBuilderAgents"]
    with pytest.raises(ValueError, match="role census is incomplete"):
        mod.validate_metrics_history([incomplete])

    too_many = dict(valid, roleObservedAgents=4, roleBuilderAgents=3)
    with pytest.raises(ValueError, match="role census exceeds its population"):
        mod.validate_metrics_history([too_many])

    wrong_sum = dict(valid, roleObservedAgents=2)
    with pytest.raises(ValueError, match="role census counts are inconsistent"):
        mod.validate_metrics_history([wrong_sum])


def _previous_role_record(data, current, roles):
    return {
        "tick": current["tick"] - 1,
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "roles": copy.deepcopy(roles),
        },
    }


def test_role_composition_shift_is_an_exact_aggregate_topic_and_focus():
    mod = runtime()
    data = _role_ready_observation(copy.deepcopy(load_fixture()))
    data["events"] = []
    data["snapshot"]["events"] = []
    current = mod.normalize_observation(data)
    previous_roles = {
        "rolesPresent": True,
        "observedAgents": 3,
        "counts": {"builder": 1, "forager": 2},
    }

    diff = mod.diff_observation(data, _previous_role_record(data, current, previous_roles))

    assert diff["roleDeltas"] == {
        "classificationPresent": True,
        "rows": (
            {
                "role": "builder",
                "before": 1,
                "after": 2,
                "countDelta": 1,
                "beforeSharePermille": 333,
                "afterSharePermille": 667,
                "shareDeltaPermille": 334,
            },
            {
                "role": "forager",
                "before": 2,
                "after": 1,
                "countDelta": -1,
                "beforeSharePermille": 667,
                "afterSharePermille": 333,
                "shareDeltaPermille": -334,
            },
        ),
    }
    topics = mod.select_topics(diff)
    assert topics[0]["kind"] == "role_shift"
    assert topics[0]["title"] == (
        "役割構成比が変化: builder 33.3%→66.7%（1→2体）・"
        "forager 66.7%→33.3%（2→1体）"
    )
    assert "役割構成比の変化が定着するか" in mod.next_focus(diff, topics)


def test_role_shift_requires_complete_coverage_and_ignores_proportional_growth():
    mod = runtime()
    proportional = mod.role_deltas(
        {
            "populationLiving": 100,
            "roles": {"rolesPresent": True, "observedAgents": 100, "counts": {"forager": 90, "builder": 10}},
        },
        {
            "populationLiving": 110,
            "roles": {"rolesPresent": True, "observedAgents": 110, "counts": {"forager": 99, "builder": 11}},
        },
    )
    assert proportional == {"classificationPresent": True, "rows": ()}

    diluted = mod.role_deltas(
        {
            "populationLiving": 100,
            "roles": {"rolesPresent": True, "observedAgents": 100, "counts": {"forager": 90, "builder": 10}},
        },
        {
            "populationLiving": 200,
            "roles": {"rolesPresent": True, "observedAgents": 200, "counts": {"forager": 90, "builder": 110}},
        },
    )
    assert diluted["classificationPresent"] is True
    assert [row["role"] for row in diluted["rows"]] == ["builder", "forager"]
    assert diluted["rows"][1]["before"] == diluted["rows"][1]["after"] == 90

    incomplete = mod.role_deltas(
        {
            "populationLiving": 100,
            "roles": {"rolesPresent": True, "observedAgents": 99, "counts": {"forager": 89, "builder": 10}},
        },
        {
            "populationLiving": 100,
            "roles": {"rolesPresent": True, "observedAgents": 100, "counts": {"forager": 80, "builder": 20}},
        },
    )
    assert incomplete == {"classificationPresent": False, "rows": ()}


def test_agent_activity_metrics_are_fixed_aggregate_counts_without_raw_status():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    statuses = {
        "agent-1": ("inventory full", True),
        "agent-2": ("\x00 malformed but dead", "not-a-bool"),
        "agent-3": ("gathering food", True),
        "agent-4": ("waiting in crowd", False),
    }
    for agent in data["snapshot"]["agents"]:
        status, autonomy = statuses[agent["id"]]
        agent["status"] = status
        agent["autonomy"] = autonomy

    activity = mod.normalize_observation(data)["metrics"]["agentActivity"]

    assert activity == {
        "activityPresent": True,
        "observedAgents": 3,
        "autonomyEnabled": 2,
        "autonomyDisabled": 1,
        "counts": {"gathering_food": 1, "hauling": 1, "waiting": 1},
    }
    serialized = json.dumps(activity, ensure_ascii=False)
    assert "inventory full" not in serialized
    assert "gathering food" not in serialized
    assert "agent-1" not in serialized


def test_agent_activity_classification_covers_upstream_generated_statuses():
    mod = runtime()
    cases = {
        "gathering wood": "gathering_wood",
        "seeking food": "gathering_food",
        "stone secured for founding camp": "gathering_stone",
        "inventory full": "hauling",
        "24 resources await storage": "hauling",
        "preparing camp": "construction",
        "building workshop 2/6": "construction",
        "missing materials for storehouse": "construction",
        "waiting to cross region for trade with agent-global:garden-2:x": "trading",
        "locating trade counterparty agent-global:garden-2:x": "trading",
        "trade failed": "trading",
        "moving to 13,7": "moving",
        "resting during pregnancy": "recovery",
        "path blocked": "waiting",
        "no food known": "resource_shortage",
        "wood depleted": "resource_shortage",
        "a future upstream status": "other",
    }
    for status, expected in cases.items():
        assert mod._activity_category(status) == expected, status


def test_agent_activity_gather_task_uses_only_the_fixed_resource_kind():
    mod = runtime()
    data = _activity_ready_observation(copy.deepcopy(load_fixture()))
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-3"]["task"] = {
        "type": "gather",
        "resource": "stone",
        "target": {"x": 987, "y": 654},
        "source": "autonomy",
        "issuedAtTick": 12,
    }

    activity = mod.normalize_observation(data)["metrics"]["agentActivity"]

    assert activity["counts"] == {"gathering_stone": 1, "hauling": 1, "waiting": 1}
    serialized = json.dumps(activity, ensure_ascii=False)
    assert "987" not in serialized
    assert "654" not in serialized
    assert "target" not in serialized


def test_agent_activity_malformed_task_is_fail_closed():
    mod = runtime()
    for task, match in (
        (None, "task is invalid"),
        ({"type": "combat"}, "task type is invalid"),
        ({"type": "gather", "resource": "gold", "source": "autonomy", "issuedAtTick": 1}, "gather task resource is invalid"),
    ):
        data = copy.deepcopy(load_fixture())
        data["snapshot"]["agents"][0].update({"autonomy": True, "status": "idle", "task": task})
        with pytest.raises(ValueError, match=match):
            mod.normalize_observation(data)


def test_agent_activity_metrics_fail_closed_on_partial_or_malformed_live_fields():
    mod = runtime()
    partial = copy.deepcopy(load_fixture())
    partial["snapshot"]["agents"][0]["autonomy"] = True
    with pytest.raises(ValueError, match="autonomy/status fields are incomplete"):
        mod.normalize_observation(partial)

    malformed = copy.deepcopy(load_fixture())
    malformed["snapshot"]["agents"][0].update({"autonomy": "yes", "status": "idle"})
    with pytest.raises(ValueError, match="autonomy is invalid"):
        mod.normalize_observation(malformed)

    malformed = copy.deepcopy(load_fixture())
    malformed["snapshot"]["agents"][0].update({"autonomy": True, "status": "x" * 257})
    with pytest.raises(ValueError, match="status is invalid"):
        mod.normalize_observation(malformed)

    inconsistent = {
        "activityPresent": True,
        "observedAgents": 2,
        "autonomyEnabled": 1,
        "autonomyDisabled": 1,
        "counts": {"waiting": 1},
    }
    with pytest.raises(ValueError, match="counts are inconsistent"):
        mod.validate_agent_activity_metrics(inconsistent)

    unknown = {
        "activityPresent": True,
        "observedAgents": 1,
        "autonomyEnabled": 1,
        "autonomyDisabled": 0,
        "counts": {"combat": 1},
    }
    with pytest.raises(ValueError, match="category is invalid"):
        mod.validate_agent_activity_metrics(unknown)


def test_previous_agent_activity_census_is_bounded_to_living_ids():
    mod = runtime()
    data = load_fixture()
    previous = copy.deepcopy(data["previous"])
    previous["metrics"]["agentActivity"] = {
        "activityPresent": True,
        "observedAgents": len(previous["livingAgentIds"]) + 1,
        "autonomyEnabled": len(previous["livingAgentIds"]) + 1,
        "autonomyDisabled": 0,
        "counts": {"waiting": len(previous["livingAgentIds"]) + 1},
    }
    with pytest.raises(ValueError, match="agent activity census exceeds"):
        mod.validate_previous(previous, data["snapshot"]["regionId"])


def _activity_ready_observation(data):
    statuses = {
        "agent-1": ("inventory full", True),
        "agent-2": ("\x00 malformed but dead", "not-a-bool"),
        "agent-3": ("gathering food", True),
        "agent-4": ("waiting in crowd", False),
    }
    for agent in data["snapshot"]["agents"]:
        status, autonomy = statuses[agent["id"]]
        agent["status"] = status
        agent["autonomy"] = autonomy
    return data


def _activity_history_values(**overrides):
    values = {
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
    values.update(overrides)
    return values


def test_agent_activity_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _activity_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = _activity_history_values()
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS} == expected
    assert "inventory full" not in json.dumps(latest, ensure_ascii=False)
    assert "gathering food" not in json.dumps(latest, ensure_ascii=False)

    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick,
    )
    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS} == expected

    pre_refinement = copy.deepcopy(record)
    for key in mod.OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS:
        pre_refinement["metricsHistory"][-1].pop(key)
    pre_refinement["metricsHistory"][-1]["agentActivityGatheringAgents"] = 1
    same_tick = mod.diff_observation(data, pre_refinement)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick,
    )
    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["agentActivityGatheringAgents"] = 1
    drifted["metricsHistory"][-1]["agentActivityGatheringFoodAgents"] = 0
    with pytest.raises(ValueError, match="agent activity history must end at its census"):
        mod.diff_observation(data, drifted)


def test_agent_activity_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        **_activity_history_values(),
    }
    assert mod.validate_metrics_history([valid])[0]["agentActivityWaitingAgents"] == 1

    pre_refinement = dict(valid)
    for key in mod.OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS:
        pre_refinement.pop(key)
    pre_refinement["agentActivityGatheringAgents"] = 1
    assert mod.validate_metrics_history([pre_refinement])[0]["agentActivityGatheringAgents"] == 1

    partial_refinement = dict(valid)
    del partial_refinement["agentActivityGatheringWoodAgents"]
    with pytest.raises(ValueError, match="agent activity census is incomplete"):
        mod.validate_metrics_history([partial_refinement])

    incomplete = dict(valid)
    del incomplete["agentActivityMovingAgents"]
    with pytest.raises(ValueError, match="agent activity census is incomplete"):
        mod.validate_metrics_history([incomplete])

    wrong_denominator = dict(valid, agentActivityObservedAgents=4)
    with pytest.raises(ValueError, match="agent activity census exceeds its population"):
        mod.validate_metrics_history([wrong_denominator])

    wrong_autonomy = dict(valid, agentActivityAutonomyEnabledAgents=1)
    with pytest.raises(ValueError, match="agent activity census counts are inconsistent"):
        mod.validate_metrics_history([wrong_autonomy])

    wrong_categories = dict(valid, agentActivityGatheringFoodAgents=0)
    with pytest.raises(ValueError, match="agent activity census counts are inconsistent"):
        mod.validate_metrics_history([wrong_categories])


def _task_assignment_ready_observation(data):
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"]["task"] = {
        "type": "move",
        "target": {"x": 987, "y": 654},
        "source": "autonomy",
        "issuedAtTick": 10,
    }
    agents["agent-3"]["task"] = {
        "type": "gather",
        "resource": "wood",
        "target": {"x": 876, "y": 543},
        "source": "external",
        "issuedAtTick": 11,
        "expiresAtTick": 20,
    }
    return data


def test_agent_task_assignment_metrics_are_fixed_counts_without_raw_targets():
    mod = runtime()
    data = _task_assignment_ready_observation(copy.deepcopy(load_fixture()))

    assignments = mod.normalize_observation(data)["metrics"]["agentTaskAssignments"]

    assert assignments == {
        "observedAgents": 3,
        "counts": {"move_autonomy": 1, "gather_external": 1, "unassigned": 1},
    }
    serialized = json.dumps(assignments, ensure_ascii=False)
    for raw in ("987", "654", "876", "543", "target", "agent-1", "agent-3", "issuedAtTick"):
        assert raw not in serialized


def test_agent_task_assignment_validation_covers_fixed_task_types_and_fail_closed_schema():
    mod = runtime()
    inventory = {"wood": 1, "stone": 0, "food": 0}
    valid_tasks = (
        ({"type": "move", "target": {"x": 1, "y": 2}, "source": "autonomy", "issuedAtTick": 1}, ("move", "autonomy")),
        ({"type": "gather", "resource": "stone", "source": "external", "issuedAtTick": 1}, ("gather", "external")),
        ({"type": "build", "structureType": "camp", "target": {"x": 1, "y": 2}, "source": "autonomy", "issuedAtTick": 1}, ("build", "autonomy")),
        ({"type": "deposit", "structureId": "structure-1", "source": "external", "issuedAtTick": 1}, ("deposit", "external")),
        ({"type": "trade", "targetAgentId": "agent-x", "offer": inventory, "request": inventory,
          "source": "autonomy", "issuedAtTick": 1}, ("trade", "autonomy")),
    )
    for task, expected in valid_tasks:
        assert mod._validated_agent_task(task) == expected

    invalid_tasks = (
        (None, "task is invalid"),
        ({"type": "move", "target": {"x": 1, "y": 2}, "issuedAtTick": 1}, "task source is invalid"),
        ({"type": "move", "target": {"x": 1, "y": 2}, "source": "autonomy"}, "task issued tick is invalid"),
        ({"type": "move", "source": "autonomy", "issuedAtTick": 1}, "task target is invalid"),
        ({"type": "build", "structureType": "castle", "source": "autonomy", "issuedAtTick": 1},
         "build task structure type is invalid"),
        ({"type": "trade", "targetAgentId": "agent-x", "offer": {"wood": 1}, "request": inventory,
          "source": "autonomy", "issuedAtTick": 1}, "trade task offer resource fields are invalid"),
    )
    for task, match in invalid_tasks:
        data = copy.deepcopy(load_fixture())
        data["snapshot"]["agents"][0]["task"] = task
        with pytest.raises(ValueError, match=match):
            mod.normalize_observation(data)


def test_agent_task_assignment_metrics_fail_closed_on_inconsistent_counts():
    mod = runtime()
    inconsistent = {
        "observedAgents": 2,
        "counts": {"unassigned": 1},
    }
    with pytest.raises(ValueError, match="counts are inconsistent"):
        mod.validate_agent_task_assignment_metrics(inconsistent)

    unknown = {
        "observedAgents": 1,
        "counts": {"combat_autonomy": 1},
    }
    with pytest.raises(ValueError, match="category is invalid"):
        mod.validate_agent_task_assignment_metrics(unknown)


def test_previous_agent_task_assignment_census_matches_living_ids():
    mod = runtime()
    data = load_fixture()
    previous = copy.deepcopy(data["previous"])
    previous["metrics"]["agentTaskAssignments"] = {
        "observedAgents": len(previous["livingAgentIds"]) + 1,
        "counts": {"unassigned": len(previous["livingAgentIds"]) + 1},
    }
    with pytest.raises(ValueError, match="agent task assignment census must match"):
        mod.validate_previous(previous, data["snapshot"]["regionId"])


def _task_assignment_history_values(**overrides):
    values = {
        "agentTaskAssignmentObservedAgents": 3,
        "agentTaskAssignmentMoveAutonomyAgents": 1,
        "agentTaskAssignmentMoveExternalAgents": 0,
        "agentTaskAssignmentGatherAutonomyAgents": 0,
        "agentTaskAssignmentGatherExternalAgents": 1,
        "agentTaskAssignmentBuildAutonomyAgents": 0,
        "agentTaskAssignmentBuildExternalAgents": 0,
        "agentTaskAssignmentDepositAutonomyAgents": 0,
        "agentTaskAssignmentDepositExternalAgents": 0,
        "agentTaskAssignmentTradeAutonomyAgents": 0,
        "agentTaskAssignmentTradeExternalAgents": 0,
        "agentTaskAssignmentUnassignedAgents": 1,
    }
    values.update(overrides)
    return values


def test_agent_task_assignment_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _task_assignment_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = _task_assignment_history_values()
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS} == expected
    serialized = json.dumps(latest, ensure_ascii=False)
    assert "987" not in serialized
    assert "654" not in serialized
    assert "agent-1" not in serialized

    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick,
    )
    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["agentTaskAssignmentMoveAutonomyAgents"] = 0
    drifted["metricsHistory"][-1]["agentTaskAssignmentGatherAutonomyAgents"] = 1
    with pytest.raises(ValueError, match="agent task assignment history must end at its census"):
        mod.diff_observation(data, drifted)


def test_agent_task_assignment_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        **_task_assignment_history_values(),
    }
    assert mod.validate_metrics_history([valid])[0]["agentTaskAssignmentGatherExternalAgents"] == 1

    incomplete = dict(valid)
    del incomplete["agentTaskAssignmentMoveExternalAgents"]
    with pytest.raises(ValueError, match="agent task assignment census is incomplete"):
        mod.validate_metrics_history([incomplete])

    wrong_denominator = dict(valid, agentTaskAssignmentObservedAgents=4)
    with pytest.raises(ValueError, match="agent task assignment census counts are inconsistent"):
        mod.validate_metrics_history([wrong_denominator])

    wrong_categories = dict(valid, agentTaskAssignmentUnassignedAgents=0)
    with pytest.raises(ValueError, match="agent task assignment census counts are inconsistent"):
        mod.validate_metrics_history([wrong_categories])


def test_agent_task_age_metrics_bucket_active_tasks_without_raw_ticks():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["tick"] = 2000
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"]["task"] = {
        "type": "move", "target": {"x": 1, "y": 2}, "source": "autonomy", "issuedAtTick": 1990,
    }
    agents["agent-3"]["task"] = {
        "type": "gather", "resource": "wood", "target": {"x": 1, "y": 2},
        "source": "external", "issuedAtTick": 1500,
    }
    agents["agent-4"]["task"] = {
        "type": "build", "structureType": "camp", "target": {"x": 1, "y": 2},
        "source": "autonomy", "issuedAtTick": 100,
    }

    age = mod.normalize_observation(data)["metrics"]["agentTaskAge"]

    assert age == {"observedAgents": 3, "counts": {"fresh": 1, "ongoing": 1, "stale": 1}}
    serialized = json.dumps(age, ensure_ascii=False)
    for raw in ("1990", "1500", "100", "agent-1", "agent-3", "agent-4", "issuedAtTick"):
        assert raw not in serialized

    no_tasks = copy.deepcopy(load_fixture())
    assert mod.normalize_observation(no_tasks)["metrics"]["agentTaskAge"] == {
        "observedAgents": 0,
        "counts": {},
    }


def test_agent_task_age_extraction_is_fail_closed():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"]["task"] = {
        "type": "move", "target": {"x": 1, "y": 2}, "source": "autonomy", "issuedAtTick": 999,
    }
    with pytest.raises(ValueError, match="issued tick is in the future"):
        mod.normalize_observation(data)


def test_agent_task_age_validation_fail_closed_schema():
    mod = runtime()
    valid = {"observedAgents": 2, "counts": {"fresh": 1, "stale": 1}}
    assert mod.validate_agent_task_age_metrics(valid) == valid

    bad = (
        ({"observedAgents": 2}, "fields are invalid"),
        (dict(valid, counts={"fresh": 1, "unknown": 1}), "bucket is invalid"),
        (dict(valid, counts={"fresh": 0, "stale": 2}), "count is invalid"),
        (dict(valid, observedAgents=1), "counts are inconsistent"),
        ({"observedAgents": 0, "counts": {"fresh": 1}}, "counts are inconsistent"),
        ({"observedAgents": -1, "counts": {}}, "census is invalid"),
    )
    for value, match in bad:
        with pytest.raises(ValueError, match=match):
            mod.validate_agent_task_age_metrics(value)


def test_previous_agent_task_age_census_matches_assignment_census():
    mod = runtime()
    data = load_fixture()
    previous = copy.deepcopy(data["previous"])
    previous["metrics"]["agentTaskAssignments"] = {
        "observedAgents": len(previous["livingAgentIds"]),
        "counts": {"unassigned": len(previous["livingAgentIds"])},
    }
    previous["metrics"]["agentTaskAge"] = {
        "observedAgents": 1,
        "counts": {"fresh": 1},
    }
    with pytest.raises(ValueError, match="agent task age census must match its assigned task census"):
        mod.validate_previous(previous, data["snapshot"]["regionId"])


def _task_age_history_values(**overrides):
    values = {
        "agentTaskAgeObservedAgents": 2,
        "agentTaskAgeFreshTasks": 2,
        "agentTaskAgeOngoingTasks": 0,
        "agentTaskAgeStaleTasks": 0,
    }
    values.update(overrides)
    return values


def test_agent_task_age_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _task_assignment_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = _task_age_history_values()
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS} == expected
    serialized = json.dumps(latest, ensure_ascii=False)
    assert "agent-1" not in serialized
    assert "issuedAtTick" not in serialized

    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick,
    )
    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["agentTaskAgeFreshTasks"] = 1
    drifted["metricsHistory"][-1]["agentTaskAgeOngoingTasks"] = 1
    with pytest.raises(ValueError, match="agent task age history must end at its census"):
        mod.diff_observation(data, drifted)


def test_agent_task_age_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        **_task_age_history_values(),
    }
    assert mod.validate_metrics_history([valid])[0]["agentTaskAgeFreshTasks"] == 2

    incomplete = dict(valid)
    del incomplete["agentTaskAgeStaleTasks"]
    with pytest.raises(ValueError, match="agent task age census is incomplete"):
        mod.validate_metrics_history([incomplete])

    wrong_denominator = dict(valid, agentTaskAgeObservedAgents=3)
    with pytest.raises(ValueError, match="agent task age census counts are inconsistent"):
        mod.validate_metrics_history([wrong_denominator])

    over_population = dict(valid, agentTaskAgeObservedAgents=2,
                             agentTaskAgeFreshTasks=2, agentTaskAgeOngoingTasks=2,
                             agentTaskAgeStaleTasks=0, populationLiving=2)
    # observedAgents (2) equals population here but the bucket sum (4) is wrong
    with pytest.raises(ValueError, match="agent task age census counts are inconsistent"):
        mod.validate_metrics_history([over_population])

    assignment_keys = _task_assignment_history_values()
    mismatched_assignment = dict(valid, **assignment_keys)
    # Assignment census says 2 tasked (3 - 1 unassigned) which matches, so
    # first prove the consistent pairing validates.
    assert mod.validate_metrics_history([mismatched_assignment])[0]["agentTaskAgeObservedAgents"] == 2
    inconsistent_pairing = dict(valid, **assignment_keys, agentTaskAgeObservedAgents=1,
                                agentTaskAgeFreshTasks=1, agentTaskAgeOngoingTasks=0,
                                agentTaskAgeStaleTasks=0)
    with pytest.raises(ValueError, match="agent task age census must match its assigned task census"):
        mod.validate_metrics_history([inconsistent_pairing])


def _migration_ready_observation(data):
    agents = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    agents["agent-1"]["settlementMigrationOriginRegionId"] = "garden-1"
    agents["agent-3"]["settlementFamilyTargetRegionId"] = "garden-2"
    return data


def _migration_history_values(**overrides):
    values = {
        "migrationPioneerAgents": 1,
        "migrationFamilyFollowerAgents": 1,
        "migrationAgentsInvolved": 2,
    }
    values.update(overrides)
    return values


def test_migration_history_is_stored_backfilled_once_and_drift_fails_closed():
    mod = runtime()
    data = _migration_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    expected = _migration_history_values()
    assert {key: latest[key] for key in mod.OBSERVER_MIGRATION_HISTORY_KEYS} == expected
    assert "garden-2" not in json.dumps(latest, ensure_ascii=False)

    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_MIGRATION_HISTORY_KEYS:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick,
    )
    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_MIGRATION_HISTORY_KEYS} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["migrationPioneerAgents"] = 0
    drifted["metricsHistory"][-1]["migrationAgentsInvolved"] = 1
    with pytest.raises(ValueError, match="migration history must end at its census"):
        mod.diff_observation(data, drifted)


def test_migration_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        **_migration_history_values(),
    }
    assert mod.validate_metrics_history([valid])[0]["migrationAgentsInvolved"] == 2

    incomplete = dict(valid)
    del incomplete["migrationFamilyFollowerAgents"]
    with pytest.raises(ValueError, match="migration census is incomplete"):
        mod.validate_metrics_history([incomplete])

    too_many = dict(valid, migrationAgentsInvolved=4, migrationFamilyFollowerAgents=3)
    with pytest.raises(ValueError, match="migration census counts are inconsistent"):
        mod.validate_metrics_history([too_many])

    wrong_union = dict(valid, migrationAgentsInvolved=0)
    with pytest.raises(ValueError, match="migration census counts are inconsistent"):
        mod.validate_metrics_history([wrong_union])

    impossible_union = dict(valid, migrationAgentsInvolved=3)
    with pytest.raises(ValueError, match="migration census counts are inconsistent"):
        mod.validate_metrics_history([impossible_union])


def test_structure_metrics_are_fixed_type_status_aggregate_counts():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["structures"].append({
        "id": "structure-workshop-1",
        "factionId": "faction-a",
        "type": "workshop",
        "position": {"x": 3, "y": 3},
        "status": "building",
        "progress": 1,
        "requiredProgress": 6,
    })

    structures = mod.normalize_observation(data)["metrics"]["structures"]

    assert structures == {
        "observedStructures": 2,
        "active": 1,
        "building": 1,
        "counts": {
            "camp": {"active": 1, "building": 0},
            "workshop": {"active": 0, "building": 1},
        },
    }
    serialized = json.dumps(structures, ensure_ascii=False)
    assert "structure-camp-1" not in serialized and "faction-a" not in serialized


def test_structure_metrics_fail_closed_on_unknown_type_status_or_inconsistent_counts():
    mod = runtime()
    malformed = copy.deepcopy(load_fixture())
    malformed["snapshot"]["structures"][0]["type"] = "castle"
    with pytest.raises(ValueError, match="structure type or status is invalid"):
        mod.normalize_observation(malformed)

    malformed = copy.deepcopy(load_fixture())
    malformed["snapshot"]["structures"][0]["status"] = "destroyed"
    with pytest.raises(ValueError, match="structure status is invalid"):
        mod.normalize_observation(malformed)

    inconsistent = {
        "observedStructures": 1,
        "active": 1,
        "building": 0,
        "counts": {"camp": {"active": 1, "building": 1}},
    }
    with pytest.raises(ValueError, match="counts are inconsistent"):
        mod.validate_structure_metrics(inconsistent)

    unknown = {
        "observedStructures": 1,
        "active": 1,
        "building": 0,
        "counts": {"castle": {"active": 1, "building": 0}},
    }
    with pytest.raises(ValueError, match="type row is invalid"):
        mod.validate_structure_metrics(unknown)


def _structure_history_fields():
    fields = {
        "observedStructures": 4,
        "activeStructures": 3,
        "buildingStructures": 1,
    }
    for structure_type in runtime().OBSERVER_STRUCTURE_TYPES:
        fields[f"{structure_type}ActiveStructures"] = 0
        fields[f"{structure_type}BuildingStructures"] = 0
    fields["campActiveStructures"] = 2
    fields["storehouseActiveStructures"] = 1
    fields["workshopBuildingStructures"] = 1
    return fields


def test_metrics_history_structure_fields_are_fixed_bounded_and_consistent():
    mod = runtime()
    entry = {
        "tick": 1,
        "observedAt": "2026-10-17T00:00:00+09:00",
        "populationLiving": 3,
        **_structure_history_fields(),
    }

    validated = mod.validate_metrics_history([entry])

    assert validated[0]["observedStructures"] == 4
    assert validated[0]["campActiveStructures"] == 2
    assert validated[0]["workshopBuildingStructures"] == 1

    partial = dict(entry)
    partial.pop("marketActiveStructures")
    with pytest.raises(ValueError, match="structure census is incomplete"):
        mod.validate_metrics_history([partial])

    inconsistent = dict(entry)
    inconsistent["observedStructures"] = 5
    with pytest.raises(ValueError, match="structure census is inconsistent"):
        mod.validate_metrics_history([inconsistent])


def test_structure_history_is_point_in_time_and_backfilled_once():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    first_diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=first_diff,
    )
    latest = record["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_STRUCTURE_HISTORY_KEYS} == {
        "observedStructures": 1,
        "activeStructures": 1,
        "buildingStructures": 0,
        "campActiveStructures": 1,
        "campBuildingStructures": 0,
        "storehouseActiveStructures": 0,
        "storehouseBuildingStructures": 0,
        "marketActiveStructures": 0,
        "marketBuildingStructures": 0,
        "workshopActiveStructures": 0,
        "workshopBuildingStructures": 0,
    }

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["observedStructures"] += 1
    drifted["metricsHistory"][-1]["activeStructures"] += 1
    drifted["metricsHistory"][-1]["campActiveStructures"] += 1
    with pytest.raises(ValueError, match="structure history must end at its census"):
        mod.diff_observation(data, drifted)

    rollout_legacy = copy.deepcopy(record)
    for history_entry in rollout_legacy["metricsHistory"]:
        for key in mod.OBSERVER_STRUCTURE_HISTORY_KEYS + mod.OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS:
            history_entry.pop(key, None)
    same_tick_diff = mod.diff_observation(data, rollout_legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )
    assert {key: rebuilt["metricsHistory"][-1][key] for key in mod.OBSERVER_STRUCTURE_HISTORY_KEYS} == {
        key: latest[key] for key in mod.OBSERVER_STRUCTURE_HISTORY_KEYS
    }


def _structure_storage_ready_observation(data):
    structures = data["snapshot"]["structures"]
    structures[0]["storage"] = {"wood": 80, "stone": 30, "food": 10}
    structures.append({
        "id": "structure-storehouse-1",
        "factionId": "faction-a",
        "type": "storehouse",
        "position": {"x": 4, "y": 4},
        "status": "active",
        "progress": 9,
        "requiredProgress": 9,
        "storage": {"wood": 100, "stone": 50, "food": 20},
    })
    structures.append({
        "id": "structure-market-1",
        "factionId": "faction-a",
        "type": "market",
        "position": {"x": 5, "y": 5},
        "status": "building",
        "progress": 1,
        "requiredProgress": 11,
        "storage": {"wood": 0, "stone": 0, "food": 0},
    })
    return data


def _structure_storage_expected():
    return {
        "structureStoragePresent": True,
        "observedStructures": 2,
        "capacityTotal": 620,
        "storedWood": 180,
        "storedStone": 80,
        "storedFood": 30,
        "fullStructures": 1,
        "foodPositiveStructures": 2,
    }


def test_structure_storage_metrics_are_aggregate_and_ignore_building_structures():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    baseline = mod.normalize_observation(data)["metrics"]["structureStorage"]
    assert baseline == {
        "structureStoragePresent": False,
        "observedStructures": 0,
        "capacityTotal": 0,
        "storedWood": 0,
        "storedStone": 0,
        "storedFood": 0,
        "fullStructures": 0,
        "foodPositiveStructures": 0,
    }

    enriched = _structure_storage_ready_observation(copy.deepcopy(data))
    metrics = mod.normalize_observation(enriched)["metrics"]["structureStorage"]
    assert metrics == _structure_storage_expected()
    assert "structure-camp-1" not in repr(metrics)
    assert "faction-a" not in repr(metrics)


def test_structure_storage_metrics_fail_closed_on_malformed_or_partial_fields():
    mod = runtime()
    valid = _structure_storage_expected()
    for key, value in (
        ("capacityTotal", 119),
        ("capacityTotal", 1001),
        ("fullStructures", 3),
        ("foodPositiveStructures", 3),
    ):
        inconsistent = dict(valid, **{key: value})
        with pytest.raises(ValueError, match="structure storage"):
            mod.validate_structure_storage_metrics(inconsistent)

    partial = copy.deepcopy(load_fixture())
    partial["snapshot"]["structures"][0]["storage"] = {"wood": 1, "stone": 0, "food": 0}
    partial["snapshot"]["structures"].append({
        "id": "structure-storehouse-1",
        "factionId": "faction-a",
        "type": "storehouse",
        "position": {"x": 4, "y": 4},
        "status": "active",
        "progress": 9,
        "requiredProgress": 9,
    })
    with pytest.raises(ValueError, match="storage fields are incomplete"):
        mod.normalize_observation(partial)

    over_capacity = _structure_storage_ready_observation(copy.deepcopy(load_fixture()))
    over_capacity["snapshot"]["structures"][0]["storage"]["wood"] = 121
    metrics = mod.normalize_observation(over_capacity)["metrics"]["structureStorage"]
    assert metrics["storedWood"] == 221
    assert metrics["fullStructures"] == 1


def test_structure_storage_history_schema_is_fixed_bounded_and_consistent():
    mod = runtime()
    entry = {
        "tick": 1,
        "observedAt": "2026-12-16T00:00:00+09:00",
        "populationLiving": 3,
        **_structure_history_fields(),
        "structureStorageObservedStructures": 2,
        "structureStorageCapacityTotal": 620,
        "structureStorageStoredWood": 180,
        "structureStorageStoredStone": 80,
        "structureStorageStoredFood": 30,
        "structureStorageFullStructures": 1,
        "structureStorageFoodPositiveStructures": 2,
    }
    # The type census helper is broader than this storage fixture; align its
    # active rows with the two active structures being validated here.
    entry["activeStructures"] = 2
    entry["campActiveStructures"] = 1
    entry["storehouseActiveStructures"] = 1
    entry["workshopBuildingStructures"] = 0
    entry["buildingStructures"] = 0
    entry["observedStructures"] = 2

    validated = mod.validate_metrics_history([entry])
    assert validated[0]["structureStorageStoredFood"] == 30

    partial = dict(entry)
    partial.pop("structureStorageStoredFood")
    with pytest.raises(ValueError, match="structure storage census is incomplete"):
        mod.validate_metrics_history([partial])

    inconsistent = dict(entry)
    inconsistent["structureStorageCapacityTotal"] = 621
    with pytest.raises(ValueError, match="structure storage capacity is inconsistent"):
        mod.validate_metrics_history([inconsistent])

    unknown = dict(entry)
    unknown["structureStorageSecrets"] = 1
    with pytest.raises(ValueError, match="unknown fields"):
        mod.validate_metrics_history([unknown])


def test_structure_storage_history_is_stored_and_same_tick_backfilled_once():
    mod = runtime()
    data = _structure_storage_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-16T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=diff,
    )
    point = record["metricsHistory"][-1]
    expected = {
        "structureStorageObservedStructures": 2,
        "structureStorageCapacityTotal": 620,
        "structureStorageStoredWood": 180,
        "structureStorageStoredStone": 80,
        "structureStorageStoredFood": 30,
        "structureStorageFullStructures": 1,
        "structureStorageFoodPositiveStructures": 2,
    }
    assert {key: point[key] for key in expected} == expected

    legacy = copy.deepcopy(record)
    for key in expected:
        legacy["metricsHistory"][-1].pop(key)
    same_tick = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-16T00:00:00+09:00",
        source_base_url="https://example.invalid",
        diff=same_tick,
    )
    point = rebuilt["metricsHistory"][-1]
    assert {key: point[key] for key in expected} == expected

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["structureStorageStoredFood"] += 1
    with pytest.raises(ValueError, match="structure storage history must end at its census"):
        mod.diff_observation(data, drifted)


def _previous_structure_record(data, current, structures):
    return {
        "tick": current["tick"] - 1,
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "structures": copy.deepcopy(structures),
        },
    }


def test_structure_shift_is_an_exact_aggregate_topic_and_focus():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = []
    data["snapshot"]["events"] = []
    data["snapshot"]["structures"].append({
        "id": "structure-workshop-1",
        "factionId": "faction-a",
        "type": "workshop",
        "position": {"x": 3, "y": 3},
        "status": "building",
        "progress": 1,
        "requiredProgress": 6,
    })
    current = mod.normalize_observation(data)
    previous_structures = {
        "observedStructures": 1,
        "active": 1,
        "building": 0,
        "counts": {"camp": {"active": 1, "building": 0}},
    }

    diff = mod.diff_observation(data, _previous_structure_record(data, current, previous_structures))

    assert diff["structureDeltas"] == {
        "classificationPresent": True,
        "activeDelta": 0,
        "buildingDelta": 1,
        "rows": (
            {"type": "workshop", "status": "building", "before": 0, "after": 1, "delta": 1},
        ),
    }
    topics = mod.select_topics(diff)
    assert topics[0]["kind"] == "structure_shift"
    assert topics[0]["title"] == "構造物censusが変化: workshop建設中0→1（+1）"
    assert "構造物の増設・完成が続くか" in mod.next_focus(diff, topics)

    data["snapshot"]["events"] = [{
        "id": "event-construction-1",
        "tick": data["snapshot"]["tick"],
        "kind": "construction_started",
        "message": "workshop construction started",
    }]
    data["events"] = list(data["snapshot"]["events"])
    diff = mod.diff_observation(data, _previous_structure_record(data, current, previous_structures))
    assert "structure_shift" not in {topic["kind"] for topic in mod.select_topics(diff)}


def test_structure_metrics_missing_from_previous_record_defers_classification():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    current = mod.normalize_observation(data)
    previous = {
        "tick": current["tick"] - 1,
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
        },
    }
    diff = mod.diff_observation(data, previous)
    assert diff["structureDeltas"]["classificationPresent"] is False
    assert "structure_shift" not in {topic["kind"] for topic in mod.select_topics(diff)}

    invalid = copy.deepcopy(previous)
    invalid["metrics"]["structures"] = {
        "observedStructures": 2,
        "active": 1,
        "building": 0,
        "counts": {"camp": {"active": 1, "building": 0}},
    }
    with pytest.raises(ValueError, match="structure metrics counts are inconsistent"):
        mod.diff_observation(data, invalid)


def _previous_record_for(data, current, resources):
    return {
        "tick": current["tick"] - 1,
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "resources": copy.deepcopy(resources),
        },
    }


def test_resource_energy_zero_transitions_are_exact_topics_and_focus():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    data["events"] = []
    data["snapshot"]["events"] = []
    current = mod.normalize_observation(data)
    before = copy.deepcopy(current["metrics"]["resources"])
    before["energyZeroAgents"] = 0
    previous = _previous_record_for(data, current, before)

    diff = mod.diff_observation(data, previous)
    assert diff["resourceDeltas"] == {
        "classificationPresent": True,
        "energyZeroBefore": 0,
        "energyZeroAfter": 1,
        "energyZeroDelta": 1,
    }
    topics = mod.select_topics(diff)
    assert topics[0]["kind"] == "resource_pressure"
    assert topics[0]["title"] == "エネルギー0の個体が新たに観測された（0→1体）"
    assert "エネルギー0の個体数が続くか" in mod.next_focus(diff, topics)

    recovered = copy.deepcopy(data)
    for agent in recovered["snapshot"]["agents"]:
        if agent.get("hp", 0) > 0:
            agent["energy"] = 5
    recovered_current = mod.normalize_observation(recovered)
    before_recovery = copy.deepcopy(recovered_current["metrics"]["resources"])
    before_recovery["energyZeroAgents"] = 1
    recovery_diff = mod.diff_observation(
        recovered,
        _previous_record_for(recovered, recovered_current, before_recovery),
    )
    recovery_topics = mod.select_topics(recovery_diff)
    assert recovery_topics[0]["kind"] == "resource_pressure"
    assert recovery_topics[0]["title"] == "エネルギー0の個体が観測上いなくなった（1→0体）"
    assert "エネルギー0の個体が再び現れるか" in mod.next_focus(recovery_diff, recovery_topics)


def test_resource_energy_topics_require_comparable_agent_fields():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    data["events"] = []
    data["snapshot"]["events"] = []
    current = mod.normalize_observation(data)
    before = copy.deepcopy(current["metrics"]["resources"])
    before.update({
        "agentFieldsPresent": False,
        "carried": {"wood": 0, "stone": 0, "food": 0},
        "noCarriedFoodAgents": 0,
        "energyZeroAgents": 0,
    })
    diff = mod.diff_observation(data, _previous_record_for(data, current, before))
    assert diff["resourceDeltas"]["classificationPresent"] is False
    assert not any(topic["kind"] == "resource_pressure" for topic in mod.select_topics(diff))


def test_metrics_history_resource_food_fields_are_bounded_and_consistent():
    mod = runtime()
    valid = [
        {"tick": 1, "observedAt": "2026-12-06T12:00:00+09:00", "populationLiving": 10},
        {
            "tick": 2,
            "observedAt": "2026-12-06T12:05:00+09:00",
            "populationLiving": 10,
            "tileFood": 8,
            "tileFoodCapacity": 9,
            "tileWood": 6,
            "tileStone": 4,
            "tileWoodPositiveTiles": 1,
            "tileWoodDepletedTiles": 0,
            "tileStonePositiveTiles": 1,
            "tileStoneDepletedTiles": 0,
            "tileFoodPositiveTiles": 1,
            "tileFoodDepletedTiles": 0,
            "storedFood": 5,
            "storedWood": 10,
            "storedStone": 15,
            "carriedFood": 7,
            "carriedWood": 5,
            "carriedStone": 3,
            "noCarriedFoodAgents": 2,
            "energyZeroAgents": 1,
        },
    ]
    entry = mod.validate_metrics_history(valid)[-1]
    assert entry["tileFood"] == 8
    assert entry["storedFood"] == 5
    assert entry["energyZeroAgents"] == 1
    assert entry["tileWood"] == 6
    assert entry["tileWoodPositiveTiles"] == 1
    assert entry["tileFoodDepletedTiles"] == 0
    assert entry["storedStone"] == 15
    assert entry["carriedWood"] == 5

    incomplete_tile = copy.deepcopy(valid)
    del incomplete_tile[-1]["tileFoodCapacity"]
    with pytest.raises(ValueError, match="tile resource fields are incomplete"):
        mod.validate_metrics_history(incomplete_tile)

    incomplete_agent = copy.deepcopy(valid)
    del incomplete_agent[-1]["energyZeroAgents"]
    with pytest.raises(ValueError, match="agent resource fields are incomplete"):
        mod.validate_metrics_history(incomplete_agent)

    over_capacity = copy.deepcopy(valid)
    over_capacity[-1]["tileFood"] = 10
    with pytest.raises(ValueError, match="tile food exceeds its capacity"):
        mod.validate_metrics_history(over_capacity)

    too_many_agents = copy.deepcopy(valid)
    too_many_agents[-1]["noCarriedFoodAgents"] = 11
    with pytest.raises(ValueError, match="resource agent counts exceed"):
        mod.validate_metrics_history(too_many_agents)

    incomplete_tile_material = copy.deepcopy(valid)
    del incomplete_tile_material[-1]["tileStone"]
    with pytest.raises(ValueError, match="tile material resource fields are incomplete"):
        mod.validate_metrics_history(incomplete_tile_material)

    incomplete_stored_material = copy.deepcopy(valid)
    del incomplete_stored_material[-1]["storedWood"]
    with pytest.raises(ValueError, match="stored material resource fields are incomplete"):
        mod.validate_metrics_history(incomplete_stored_material)

    material_without_base = copy.deepcopy(valid)
    del material_without_base[-1]["carriedFood"]
    with pytest.raises(ValueError, match="agent resource fields are incomplete"):
        mod.validate_metrics_history(material_without_base)

    incomplete_availability = copy.deepcopy(valid)
    del incomplete_availability[-1]["tileFoodPositiveTiles"]
    with pytest.raises(ValueError, match="tile resource availability fields are incomplete"):
        mod.validate_metrics_history(incomplete_availability)

    inconsistent_availability = copy.deepcopy(valid)
    inconsistent_availability[-1]["tileWoodPositiveTiles"] = 0
    with pytest.raises(ValueError, match="tile resource availability is inconsistent"):
        mod.validate_metrics_history(inconsistent_availability)


def test_build_record_persists_resource_food_history_points():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    point = record["metricsHistory"][-1]
    assert point["tileFood"] == 4
    assert point["tileFoodCapacity"] == 8
    assert point["storedFood"] == 5
    assert point["carriedFood"] == 3
    assert point["tileWood"] == 3
    assert point["tileStone"] == 2
    assert point["tileWoodPositiveTiles"] == 1
    assert point["tileWoodDepletedTiles"] == 0
    assert point["tileStonePositiveTiles"] == 1
    assert point["tileFoodPositiveTiles"] == 1
    assert point["storedWood"] == 10
    assert point["storedStone"] == 20
    assert point["carriedWood"] == 3
    assert point["carriedStone"] == 4
    assert point["noCarriedFoodAgents"] == 1
    assert point["energyZeroAgents"] == 1

    previous = copy.deepcopy(record)
    previous["metricsHistory"][-1]["tileFood"] += 1
    with pytest.raises(ValueError, match="resource history must end at its census"):
        mod.diff_observation(data, previous)


def test_same_tick_pre_material_resource_history_is_backfilled_once():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_RESOURCE_HISTORY_MATERIAL_KEYS + mod.OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS:
        del legacy["metricsHistory"][-1][key]

    same_tick_diff = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:05:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
        topics=(),
    )
    point = rebuilt["metricsHistory"][-1]
    assert point["tileWood"] == 3
    assert point["tileStone"] == 2
    assert point["storedWood"] == 10
    assert point["storedStone"] == 20
    assert point["carriedWood"] == 3
    assert point["carriedStone"] == 4


def test_same_tick_pre_availability_resource_history_is_backfilled_once():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    legacy = copy.deepcopy(record)
    for key in mod.OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS:
        del legacy["metricsHistory"][-1][key]

    same_tick_diff = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:05:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
        topics=(),
    )
    point = rebuilt["metricsHistory"][-1]
    assert point["tileWoodPositiveTiles"] == 1
    assert point["tileWoodDepletedTiles"] == 0
    assert point["tileStonePositiveTiles"] == 1
    assert point["tileFoodPositiveTiles"] == 1


def test_same_tick_resource_history_mismatch_fails_closed():
    mod = runtime()
    data = _resource_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    changed = copy.deepcopy(data)
    changed["snapshot"]["tiles"][2]["resource"]["amount"] += 1
    changed_diff = mod.diff_observation(changed, record)
    with pytest.raises(ValueError, match="same-tick resource history"):
        mod.build_record(
            changed,
            observed_at="2026-12-15T00:05:00+09:00",
            source_base_url="https://example.org/moyogarden",
            diff=changed_diff,
            topics=(),
        )


def _social_ready_observation(data):
    by_id = {agent["id"]: agent for agent in data["snapshot"]["agents"]}
    by_id["agent-1"]["socialMemory"] = [
        {"agentId": "agent-3", "familiarity": 2, "lastInteractionTick": 40},
        {"agentId": "region-x:agent-9", "familiarity": 1, "lastInteractionTick": 41},
    ]
    by_id["agent-3"]["socialMemory"] = [
        {"agentId": "agent-1", "familiarity": 2, "lastInteractionTick": 40},
        {"agentId": "agent-4", "familiarity": 1, "lastInteractionTick": 41},
    ]
    # agent-4 intentionally omits the optional field: mixed legacy/current
    # residents are valid, and the census denominator records exactly who was
    # observable instead of treating the missing field as a false zero.
    return data


def test_runtime_social_memory_census_is_aggregate_and_mixed_presence_aware():
    mod = runtime()
    data = _social_ready_observation(copy.deepcopy(load_fixture()))

    social = mod.normalize_observation(data)["metrics"]["social"]
    assert social == {
        "socialMemoryPresent": True,
        "socialObservedAgents": 2,
        "socialAgentsWithMemory": 2,
        "socialMemoryEntries": 4,
        "socialReciprocalPairs": 1,
        "socialMemoryFullAgents": 0,
    }
    serialized = json.dumps(social, ensure_ascii=False)
    assert "agent-1" not in serialized and "agent-3" not in serialized

    recency = mod.normalize_observation(data)["metrics"]["socialRecency"]
    assert recency == {
        "socialRecencyPresent": True,
        "socialRecencyMemoryEdges": 4,
        "socialRecencyActiveEdges": 4,
        "socialRecencyRecentEdges": 0,
        "socialRecencyDormantEdges": 0,
    }
    serialized = json.dumps(recency, ensure_ascii=False)
    assert "agent-1" not in serialized and "agent-3" not in serialized
    assert "40" not in serialized and "41" not in serialized

    absent = mod.normalize_observation(load_fixture())["metrics"]["social"]
    assert absent == {
        "socialMemoryPresent": False,
        "socialObservedAgents": 0,
        "socialAgentsWithMemory": 0,
        "socialMemoryEntries": 0,
        "socialReciprocalPairs": 0,
        "socialMemoryFullAgents": 0,
    }
    assert mod.normalize_observation(load_fixture())["metrics"]["socialRecency"] == {
        "socialRecencyPresent": False,
        "socialRecencyMemoryEdges": 0,
        "socialRecencyActiveEdges": 0,
        "socialRecencyRecentEdges": 0,
        "socialRecencyDormantEdges": 0,
    }


def test_runtime_social_recency_bucket_boundaries_are_inclusive_and_aggregate():
    mod = runtime()
    snapshot = {
        "tick": 1000,
        "agents": [{
            "id": "owner",
            "hp": 1,
            "socialMemory": [
                {"agentId": "active-edge", "familiarity": 1, "lastInteractionTick": 904},
                {"agentId": "recent-start", "familiarity": 1, "lastInteractionTick": 903},
                {"agentId": "recent-end", "familiarity": 1, "lastInteractionTick": 40},
                {"agentId": "dormant-edge", "familiarity": 1, "lastInteractionTick": 39},
            ],
        }],
    }
    assert mod.social_recency_metrics(snapshot) == {
        "socialRecencyPresent": True,
        "socialRecencyMemoryEdges": 4,
        "socialRecencyActiveEdges": 1,
        "socialRecencyRecentEdges": 2,
        "socialRecencyDormantEdges": 1,
    }


def test_runtime_social_memory_fails_closed_on_malformed_entries():
    mod = runtime()
    invalid_cases = []

    future = _social_ready_observation(copy.deepcopy(load_fixture()))
    future["snapshot"]["agents"][0]["socialMemory"][0]["lastInteractionTick"] = 43
    invalid_cases.append(future)

    high = _social_ready_observation(copy.deepcopy(load_fixture()))
    high["snapshot"]["agents"][0]["socialMemory"][0]["familiarity"] = 33
    invalid_cases.append(high)

    duplicate = _social_ready_observation(copy.deepcopy(load_fixture()))
    duplicate["snapshot"]["agents"][0]["socialMemory"][1]["agentId"] = "agent-3"
    invalid_cases.append(duplicate)

    self_target = _social_ready_observation(copy.deepcopy(load_fixture()))
    self_target["snapshot"]["agents"][0]["socialMemory"][0]["agentId"] = "agent-1"
    invalid_cases.append(self_target)

    too_many = _social_ready_observation(copy.deepcopy(load_fixture()))
    too_many["snapshot"]["agents"][0]["socialMemory"] = [
        {"agentId": f"agent-x-{index}", "familiarity": 1, "lastInteractionTick": 40}
        for index in range(9)
    ]
    invalid_cases.append(too_many)

    for invalid in invalid_cases:
        with pytest.raises(ValueError, match="social memory"):
            mod.normalize_observation(invalid)


def test_metrics_history_social_memory_fields_are_bounded_and_consistent():
    mod = runtime()
    valid = [{
        "tick": 42,
        "observedAt": "2026-12-15T00:00:00+09:00",
        "populationLiving": 3,
        "socialObservedAgents": 2,
        "socialAgentsWithMemory": 2,
        "socialMemoryEntries": 4,
        "socialReciprocalPairs": 1,
        "socialMemoryFullAgents": 0,
        "socialRecencyMemoryEdges": 4,
        "socialRecencyActiveEdges": 4,
        "socialRecencyRecentEdges": 0,
        "socialRecencyDormantEdges": 0,
    }]
    entry = mod.validate_metrics_history(valid)[-1]
    assert entry["socialMemoryEntries"] == 4

    incomplete = copy.deepcopy(valid)
    del incomplete[-1]["socialReciprocalPairs"]
    with pytest.raises(ValueError, match="social census is incomplete"):
        mod.validate_metrics_history(incomplete)

    over_population = copy.deepcopy(valid)
    over_population[-1]["socialObservedAgents"] = 4
    with pytest.raises(ValueError, match="social census exceeds"):
        mod.validate_metrics_history(over_population)

    too_many_entries = copy.deepcopy(valid)
    too_many_entries[-1]["socialMemoryEntries"] = 17
    with pytest.raises(ValueError, match="social memory counts"):
        mod.validate_metrics_history(too_many_entries)

    impossible_reciprocal = copy.deepcopy(valid)
    impossible_reciprocal[-1]["socialReciprocalPairs"] = 3
    with pytest.raises(ValueError, match="social memory counts"):
        mod.validate_metrics_history(impossible_reciprocal)

    inconsistent_presence = copy.deepcopy(valid)
    inconsistent_presence[-1]["socialMemoryEntries"] = 0
    inconsistent_presence[-1]["socialReciprocalPairs"] = 0
    with pytest.raises(ValueError, match="social memory presence"):
        mod.validate_metrics_history(inconsistent_presence)

    incomplete_recency = copy.deepcopy(valid)
    del incomplete_recency[-1]["socialRecencyDormantEdges"]
    with pytest.raises(ValueError, match="social recency census is incomplete"):
        mod.validate_metrics_history(incomplete_recency)

    bad_bucket_sum = copy.deepcopy(valid)
    bad_bucket_sum[-1]["socialRecencyActiveEdges"] = 3
    with pytest.raises(ValueError, match="social recency counts are inconsistent"):
        mod.validate_metrics_history(bad_bucket_sum)

    mismatched_memory = copy.deepcopy(valid)
    mismatched_memory[-1]["socialRecencyMemoryEdges"] = 3
    mismatched_memory[-1]["socialRecencyActiveEdges"] = 3
    with pytest.raises(ValueError, match="social recency counts are inconsistent"):
        mod.validate_metrics_history(mismatched_memory)


def test_build_record_persists_social_memory_history_points():
    mod = runtime()
    data = _social_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    point = record["metricsHistory"][-1]
    assert point["socialObservedAgents"] == 2
    assert point["socialAgentsWithMemory"] == 2
    assert point["socialMemoryEntries"] == 4
    assert point["socialReciprocalPairs"] == 1
    assert point["socialMemoryFullAgents"] == 0
    assert point["socialRecencyMemoryEdges"] == 4
    assert point["socialRecencyActiveEdges"] == 4
    assert point["socialRecencyRecentEdges"] == 0
    assert point["socialRecencyDormantEdges"] == 0

    same_tick_diff = mod.diff_observation(data, record)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:05:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
        topics=(),
    )
    assert rebuilt["metricsHistory"][-1]["tick"] == record["metricsHistory"][-1]["tick"]

    previous = copy.deepcopy(record)
    previous["metrics"]["social"]["socialMemoryEntries"] += 1
    previous["metrics"]["socialRecency"]["socialRecencyMemoryEdges"] += 1
    previous["metrics"]["socialRecency"]["socialRecencyActiveEdges"] += 1
    with pytest.raises(ValueError, match="social history must end at its census"):
        mod.diff_observation(data, previous)

    mismatched_recency = copy.deepcopy(record)
    mismatched_recency["metrics"]["socialRecency"]["socialRecencyMemoryEdges"] += 1
    mismatched_recency["metrics"]["socialRecency"]["socialRecencyActiveEdges"] += 1
    with pytest.raises(ValueError, match="social recency census must match its social memory census"):
        mod.diff_observation(data, mismatched_recency)


def test_same_tick_pre_recency_social_history_is_backfilled_once():
    mod = runtime()
    data = _social_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    legacy = copy.deepcopy(record)
    del legacy["metrics"]["socialRecency"]
    for key in mod.OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
        del legacy["metricsHistory"][-1][key]

    same_tick_diff = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-12-15T00:05:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
        topics=(),
    )
    point = rebuilt["metricsHistory"][-1]
    assert point["socialRecencyMemoryEdges"] == 4
    assert point["socialRecencyActiveEdges"] == 4
    assert point["socialRecencyRecentEdges"] == 0
    assert point["socialRecencyDormantEdges"] == 0


def test_same_tick_social_history_mismatch_fails_closed():
    mod = runtime()
    data = _social_ready_observation(copy.deepcopy(load_fixture()))
    diff = mod.diff_observation(data, None)
    record = mod.build_record(
        data,
        observed_at="2026-12-15T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
        topics=(),
    )
    changed = copy.deepcopy(data)
    agent = next(agent for agent in changed["snapshot"]["agents"] if agent["id"] == "agent-1")
    agent["socialMemory"] = agent["socialMemory"][:1]
    changed_diff = mod.diff_observation(changed, record)
    with pytest.raises(ValueError, match="same-tick social history"):
        mod.build_record(
            changed,
            observed_at="2026-12-15T00:05:00+09:00",
            source_base_url="https://example.org/moyogarden",
            diff=changed_diff,
            topics=(),
        )

    removed = copy.deepcopy(data)
    for agent in removed["snapshot"]["agents"]:
        agent.pop("socialMemory", None)
    removed_diff = mod.diff_observation(removed, record)
    with pytest.raises(ValueError, match="same-tick social history presence"):
        mod.build_record(
            removed,
            observed_at="2026-12-15T00:06:00+09:00",
            source_base_url="https://example.org/moyogarden",
            diff=removed_diff,
            topics=(),
        )


def test_vitals_metrics_are_exact_aggregate_counts_without_per_agent_values():
    mod = runtime()
    current = mod.normalize_observation(mod.load_observation(FIXTURE))

    assert current["metrics"]["vitals"] == {
        "hpObservedAgents": 3,
        "hpTotal": 22,
        "hpMin": 5,
        "hpMax": 10,
        "hpUnder20Agents": 3,
        "hp20To69Agents": 0,
        "hp70To99Agents": 0,
        "hp100Agents": 0,
    }
    encoded = json.dumps(current["metrics"]["vitals"], ensure_ascii=False)
    assert "agent-1" not in encoded and "agent-3" not in encoded


def _previous_vitals_record(data, current, vitals):
    return {
        "tick": current["tick"] - 1,
        "regionId": current["regionId"],
        "livingAgentIds": list(current["livingAgentIds"]),
        "metrics": {
            "populationLiving": len(current["livingAgentIds"]),
            "regionPopulation": {current["regionId"]: len(current["livingAgentIds"])},
            "vitals": copy.deepcopy(vitals),
        },
    }


def test_vitals_hp_total_decline_is_an_exact_topic_when_the_living_set_is_unchanged():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = []
    current = mod.normalize_observation(data)
    before = copy.deepcopy(current["metrics"]["vitals"])
    # A valid prior aggregate for the same three living agents: 10+10+5.
    before["hpTotal"] = 25

    diff = mod.diff_observation(data, _previous_vitals_record(data, current, before))

    assert diff["vitalsDeltas"] == {
        "classificationPresent": True,
        "hpTotalBefore": 25,
        "hpTotalAfter": 22,
        "hpTotalDelta": -3,
        "hpUnder20Before": 3,
        "hpUnder20After": 3,
        "hpUnder20Delta": 0,
    }
    topics = mod.select_topics(diff)
    assert topics[0]["kind"] == "health_pressure"
    assert topics[0]["title"] == "同じ居住者集合のHP総量が低下（HP総量25→22、HP20未満3→3体）"
    assert "同じ居住者のHP低下が続くか" in mod.next_focus(diff, topics)


def test_vitals_hp_topic_is_not_inferred_across_a_changed_living_set():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["events"] = []
    current = mod.normalize_observation(data)
    before = copy.deepcopy(current["metrics"]["vitals"])
    before["hpTotal"] = 25
    previous = _previous_vitals_record(data, current, before)
    previous["livingAgentIds"] = ["agent-1", "agent-3", "agent-x"]

    diff = mod.diff_observation(data, previous)

    assert diff["vitalsDeltas"]["classificationPresent"] is False
    assert not any(topic["kind"] == "health_pressure" for topic in mod.select_topics(diff))


def test_vitals_history_is_bounded_consistent_and_fail_closed():
    mod = runtime()
    valid = {
        "tick": 1,
        "observedAt": "2026-12-15T12:00:00+09:00",
        "populationLiving": 3,
        "hpTotal": 22,
        "hpMin": 5,
        "hpMax": 10,
        "hpUnder20Agents": 3,
        "hp20To69Agents": 0,
        "hp70To99Agents": 0,
        "hp100Agents": 0,
    }
    assert mod.validate_metrics_history([valid])[0]["hpTotal"] == 22

    partial = dict(valid)
    del partial["hpUnder20Agents"]
    with pytest.raises(ValueError, match="vitals census is incomplete"):
        mod.validate_metrics_history([partial])

    mismatched = dict(valid, hp20To69Agents=1)
    with pytest.raises(ValueError, match="buckets do not match"):
        mod.validate_metrics_history([mismatched])

    inconsistent = dict(valid, hpTotal=14)
    with pytest.raises(ValueError, match="vitals total is inconsistent"):
        mod.validate_metrics_history([inconsistent])


def test_vitals_are_stored_in_metrics_history_and_same_tick_drift_fails_closed():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=diff,
    )
    latest = record["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_VITALS_HISTORY_KEYS} == {
        key: record["metrics"]["vitals"][key] for key in mod.OBSERVER_VITALS_HISTORY_KEYS
    }

    drifted = copy.deepcopy(record)
    drifted["metricsHistory"][-1]["hpTotal"] += 1
    with pytest.raises(ValueError, match="vitals history must end at its census"):
        mod.diff_observation(data, drifted)


def test_snapshot_agent_hp_above_the_bounded_contract_fails_closed():
    mod = runtime()
    data = copy.deepcopy(load_fixture())
    data["snapshot"]["agents"][0]["hp"] = mod.OBSERVER_AGENT_HP_MAX + 1
    with pytest.raises(ValueError, match="HP exceeds the bounded maximum"):
        mod.normalize_observation(data)


def test_same_tick_legacy_history_backfills_the_required_vitals_census_once():
    mod = runtime()
    data = mod.load_observation(FIXTURE)
    first_diff = mod.diff_observation(data, data["previous"])
    record = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=first_diff,
    )
    legacy = copy.deepcopy(record)
    legacy["metrics"].pop("vitals")
    for entry in legacy["metricsHistory"]:
        for key in mod.OBSERVER_VITALS_HISTORY_KEYS:
            entry.pop(key, None)

    same_tick_diff = mod.diff_observation(data, legacy)
    rebuilt = mod.build_record(
        data,
        observed_at="2026-10-17T00:00:00+09:00",
        source_base_url="https://example.org/moyogarden",
        diff=same_tick_diff,
    )

    latest = rebuilt["metricsHistory"][-1]
    assert {key: latest[key] for key in mod.OBSERVER_VITALS_HISTORY_KEYS} == {
        key: rebuilt["metrics"]["vitals"][key] for key in mod.OBSERVER_VITALS_HISTORY_KEYS
    }
    assert [entry["tick"] for entry in rebuilt["metricsHistory"]] == [entry["tick"] for entry in record["metricsHistory"]]
