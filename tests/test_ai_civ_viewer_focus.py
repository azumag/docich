import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.ai_civ_viewer_focus import (  # noqa: E402
    focus_state_path,
    load_focus_request,
    parse_focus_command,
    resolve_focus_request,
    update_focus_from_chat,
)

ROOT = Path(__file__).resolve().parents[1]


def _observation():
    return json.loads((ROOT / "tests/fixtures/ai_civilization_observer/observation_v1.json").read_text(encoding="utf-8"))


def test_parse_fixed_viewer_commands_and_ignore_ordinary_chat():
    assert parse_focus_command("!civ focus agent-3") == {"action": "focus", "query": "agent-3"}
    assert parse_focus_command("!civ watch 東") == {"action": "focus", "query": "東"}
    assert parse_focus_command("!文明注目 garden-1") == {"action": "focus", "query": "garden-1"}
    assert parse_focus_command("!civ clear") == {"action": "clear"}
    assert parse_focus_command("!文明解除") == {"action": "clear"}
    assert parse_focus_command("!puyo join") is None
    assert parse_focus_command("!civ") is None
    assert parse_focus_command("文明注目 agent-3") is None


def test_focus_state_is_latest_wins_and_msg_id_deduped(tmp_path):
    first = update_focus_from_chat(
        tmp_path,
        text="!civ focus agent-3",
        msg_id="msg-1",
        now="2026-12-15T00:00:00+00:00",
    )
    assert first == {"status": "updated", "action": "focus"}
    request = load_focus_request(tmp_path)
    assert request["action"] == "focus"
    assert request["query"] == "agent-3"

    replayed_clear = update_focus_from_chat(
        tmp_path,
        text="!civ clear",
        msg_id="msg-1",
        now="2026-12-15T00:01:00+00:00",
    )
    assert replayed_clear == {"status": "duplicate"}
    assert load_focus_request(tmp_path)["action"] == "focus"

    cleared = update_focus_from_chat(
        tmp_path,
        text="!文明解除",
        msg_id="msg-2",
        now="2026-12-15T00:02:00+00:00",
    )
    assert cleared == {"status": "updated", "action": "clear"}
    assert load_focus_request(tmp_path)["action"] == "clear"
    assert focus_state_path(tmp_path).is_file()


def test_resolve_exact_living_agent_and_missing_target():
    observation = _observation()
    matched = resolve_focus_request(
        {"schemaVersion": 1, "action": "focus", "updatedAt": "2026-12-15T00:00:00+00:00", "query": "agent-3"},
        observation,
    )
    assert matched["kind"] == "agent"
    assert matched["status"] == "matched"
    assert matched["agentId"] == "agent-3"
    assert "agent-3" in matched["line"]

    missing = resolve_focus_request(
        {"schemaVersion": 1, "action": "focus", "updatedAt": "2026-12-15T00:00:00+00:00", "query": "agent-2"},
        observation,
    )
    # agent-2 exists in the fixture but hp=0, so it is not a living focus target.
    assert missing["status"] == "not_found"


def test_resolve_center_and_halo_region_aliases():
    observation = _observation()
    center = resolve_focus_request(
        {"schemaVersion": 1, "action": "focus", "updatedAt": "2026-12-15T00:00:00+00:00", "query": "中心"},
        observation,
    )
    assert center["kind"] == "region"
    assert center["regionId"] == "garden-1"
    assert center["population"] == 3
    assert "人口3体" in center["line"]

    halo_observation = dict(observation)
    halo_snapshot = json.loads(json.dumps(observation["snapshot"]))
    halo_snapshot["regionId"] = "garden-2"
    halo_observation["halo"] = {
        "neighbors": [
            {"regionId": "garden-2", "direction": "east", "snapshot": halo_snapshot},
        ]
    }
    east = resolve_focus_request(
        {"schemaVersion": 1, "action": "focus", "updatedAt": "2026-12-15T00:00:00+00:00", "query": "東"},
        halo_observation,
    )
    assert east["kind"] == "region"
    assert east["regionId"] == "garden-2"
    assert east["direction"] == "east"


def test_corrupt_focus_state_is_not_used(tmp_path):
    focus_state_path(tmp_path).write_text("not json", encoding="utf-8")
    assert load_focus_request(tmp_path) is None
    assert resolve_focus_request(None, _observation())["status"] == "none"
