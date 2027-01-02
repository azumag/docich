"""Contract tests for the consolidated 見聞コーナー parent."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.config import load_global  # noqa: E402
from docich.corner_adapters import CornerExecutionError, KenbunCornerAdapter  # noqa: E402
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog  # noqa: E402
from docich.corner_rotation import CornerRotationManager  # noqa: E402
from docich.kenbun_topic_history import KenbunTopicHistoryError, load as load_topic_history, record_completion  # noqa: E402
from docich.new_corner_production import ENABLE_ENV  # noqa: E402

GAMES = (
    "geography-world-view",
    "international-politics-view",
    "english-view",
    "engineering-view",
    "physics-view",
    "architecture-view",
    "electronics-view",
    "information_engineering-view",
    "mega-infrastructure-view",
    "world-history-view",
)


def _global(tmp_path, row=None):
    config = tmp_path / "config.toml"
    if row is None:
        row = ('{id="kenbun",adapter="kenbun",game="kenbun",enabled=true,'
               'duration_minutes=6,audio_enabled=true,production_enabled=true,'
               'games=["geography-world-view","english-view","physics-view"]}')
    config.write_text(
        f'[paths]\nstate_dir="run"\n[corner_rotation]\nenabled=true\ncorners=[{row}]\n',
        encoding="utf-8",
    )
    return load_global(tmp_path, config)


def _corner(games=GAMES):
    return Corner(
        "kenbun", "kenbun", "kenbun", duration_minutes=6,
        audio_enabled=True, production_enabled=True, games=tuple(games),
    )


def test_production_catalog_has_one_kenbun_parent_and_no_individual_newcorner_rows():
    g = load_global(ROOT, ROOT / "config" / "docich.soren-live.toml")
    rows = load_catalog(g)
    row = next(c for c in rows if c.id == "kenbun")
    assert row.adapter == "kenbun" and row.game == "kenbun"
    assert row.enabled is True and row.manual_only is False
    assert row.duration_minutes == 6 and row.audio_enabled is True
    assert row.production_enabled is True
    assert row.games == GAMES
    assert not [c for c in rows if c.adapter == "newcorner"]


def test_kenbun_catalog_requires_the_reviewed_parent_and_nested_views(tmp_path):
    def load(row):
        return load_catalog(_global(tmp_path, row))

    row = load('{id="kenbun",adapter="kenbun",game="kenbun",games=["geography-world-view"]}')
    assert row[0].games == ("geography-world-view",)
    for bad in (
        '{id="geography-world",adapter="kenbun",game="kenbun",games=["geography-world-view"]}',
        '{id="kenbun",adapter="kenbun",game="geography-world-view",games=["geography-world-view"]}',
        '{id="kenbun",adapter="kenbun",game="kenbun",games=["not-a-spec-view"]}',
        '{id="kenbun",adapter="kenbun",game="kenbun",games=["geography-world-view","geography-world-view"]}',
        '{id="kenbun",adapter="kenbun",game="kenbun",games=["geography-world-view"],fetch_on_start=true}',
        '{id="kenbun",adapter="kenbun",game="kenbun",games=["geography-world-view"],audio_enabled="yes"}',
        '{id="kenbun",adapter="kenbun",game="kenbun",games=["geography-world-view"],duration_minutes=15}',
    ):
        with pytest.raises(CornerCatalogError):
            load(bad)


def test_kenbun_selection_missing_history_uses_seed_tiebreak_and_avoids_immediate_repeat(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner())
    request_id = "12345678-1234-5678-1234-567812345678"
    expected = min(
        GAMES,
        key=lambda game: hashlib.sha256(f"{request_id}:{game}".encode()).digest(),
    )

    first = adapter._select_game(request_id)
    assert first == expected
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "game": first,
        "rotation_request_id": "another-request",
    }), encoding="utf-8")

    second = adapter._select_game(request_id)
    assert second != first
    assert second in GAMES


def test_kenbun_retry_keeps_the_same_request_topic_and_manual_pin_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner())
    request_id = "12345678-1234-5678-1234-567812345678"
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "game": "english-view",
        "rotation_request_id": request_id,
    }), encoding="utf-8")

    assert adapter._select_game(request_id) == "english-view"
    assert adapter._select_game(request_id, pinned="physics-view") == "physics-view"
    with pytest.raises(CornerExecutionError, match="outside"):
        adapter._select_game(request_id, pinned="math-view")

    monkeypatch.delenv(ENABLE_ENV)
    with pytest.raises(CornerExecutionError, match="not playable"):
        adapter._select_game("another-request", pinned="physics-view")


def test_kenbun_run_delegates_the_selected_topic_to_its_own_manager(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner())
    calls = []

    class StubManager:
        def __init__(self, game):
            self.game = game

        def eligible(self):
            return True

        def run_rotation(self, request_id):
            calls.append((self.game, request_id))
            return "completed"

    for game in GAMES:
        adapter._managers[game] = StubManager(game)
    request_id = "12345678-1234-5678-1234-567812345678"

    assert adapter.run({"request_id": request_id, "game": "english-view"}) == "completed"
    assert calls == [("english-view", request_id)]

    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "game": "english-view",
        "rotation_request_id": request_id,
    }), encoding="utf-8")
    assert adapter.run({"request_id": request_id}) == "completed"
    assert calls[-1][0] == "english-view"  # the recorded retry pin wins
    adapter.state_path.write_text(json.dumps({
        "game": "english-view",
        "rotation_request_id": "another-request",
    }), encoding="utf-8")
    assert adapter.run({"request_id": request_id}) == "completed"
    assert calls[-1][0] in GAMES
    assert calls[-1][0] != "english-view"


def test_kenbun_completion_evidence_is_recorded_and_preserved_across_reselection(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    now = [1000.0]
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: now[0])
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)

    class CompletingManager:
        def eligible(self):
            return True

        def run_rotation(self, request_id):
            adapter.state_path.write_text(json.dumps({
                "game": "english-view",
                "rotation_request_id": request_id,
                "status": "completed",
                "completed_at": 1234.0,
            }), encoding="utf-8")
            return "completed"

    adapter._managers["english-view"] = CompletingManager()
    request_id = "12345678-1234-5678-1234-567812345678"
    assert adapter.run({"request_id": request_id, "game": "english-view"}) == "completed"

    row = load_topic_history(adapter.g, GAMES)["english-view"]
    assert row["at"] == 1000.0
    assert row["completed_at"] == 1234.0
    stored = json.loads((Path(adapter.g.state_dir) / "kenbun_topic_history.json").read_text())
    assert stored["topics"]["english-view"].keys() == {"at", "sequence"}
    assert stored["completions"]["english-view"] == 1234.0

    now[0] = 2000.0
    adapter.state_path.write_text(json.dumps({
        "game": "english-view",
        "rotation_request_id": "another-request",
    }), encoding="utf-8")
    assert adapter._select_game("next-request", pinned="english-view") == "english-view"
    row = load_topic_history(adapter.g, GAMES)["english-view"]
    assert row["at"] == 2000.0
    assert row["completed_at"] == 1234.0


def test_kenbun_result_without_matching_completed_owner_state_is_not_broadcast_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: 1000.0)
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)

    class IncompleteStateManager:
        def eligible(self):
            return True

        def run_rotation(self, request_id):
            adapter.state_path.write_text(json.dumps({
                "game": "english-view",
                "rotation_request_id": request_id,
                "status": "active",
            }), encoding="utf-8")
            return "completed"

    adapter._managers["english-view"] = IncompleteStateManager()
    assert adapter.run({
        "request_id": "12345678-1234-5678-1234-567812345678",
        "game": "english-view",
    }) == "completed"
    assert "completed_at" not in load_topic_history(adapter.g, GAMES)["english-view"]


def test_kenbun_completion_history_write_failure_does_not_repeat_completed_corner(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: 1000.0)
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    history_path = Path(adapter.g.state_dir) / "kenbun_topic_history.json"

    class CorruptingManager:
        def eligible(self):
            return True

        def run_rotation(self, request_id):
            adapter.state_path.write_text(json.dumps({
                "game": "english-view",
                "rotation_request_id": request_id,
                "status": "completed",
                "completed_at": 1234.0,
            }), encoding="utf-8")
            # Selection has already succeeded, so corrupting the evidence file
            # here exercises only the post-completion best-effort write path.
            history_path.write_text("not json", encoding="utf-8")
            return "completed"

    adapter._managers["english-view"] = CorruptingManager()
    assert adapter.run({
        "request_id": "12345678-1234-5678-1234-567812345678",
        "game": "english-view",
    }) == "completed"
    assert "completion history was not recorded" in capsys.readouterr().err



def test_kenbun_corrupt_huge_completion_time_does_not_turn_completed_corner_into_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: 1000.0)
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)

    class HugeTimeManager:
        def eligible(self):
            return True

        def run_rotation(self, request_id):
            adapter.state_path.write_text(json.dumps({
                "game": "english-view",
                "rotation_request_id": request_id,
                "status": "completed",
                "completed_at": 10 ** 4000,
            }), encoding="utf-8")
            return "completed"

    adapter._managers["english-view"] = HugeTimeManager()
    assert adapter.run({
        "request_id": "12345678-1234-5678-1234-567812345678",
        "game": "english-view",
    }) == "completed"
    assert "completion history was not recorded" in capsys.readouterr().err
    assert "completed_at" not in load_topic_history(adapter.g, GAMES)["english-view"]

def test_kenbun_topic_completion_requires_a_selection_row_and_validates_schema(tmp_path):
    g = _global(tmp_path)
    with pytest.raises(KenbunTopicHistoryError, match="selection row"):
        record_completion(g, GAMES, "english-view", 1234.0)

    Path(g.state_dir).mkdir(parents=True, exist_ok=True)
    history_path = Path(g.state_dir) / "kenbun_topic_history.json"
    history_path.write_text(json.dumps({
        "schema_version": 1,
        "topics": {"english-view": {"at": 1000.0, "sequence": 0, "completed_at": "bad"}},
    }), encoding="utf-8")
    with pytest.raises(KenbunTopicHistoryError, match="invalid"):
        load_topic_history(g, GAMES)

    history_path.write_text(json.dumps({
        "schema_version": 1,
        "topics": {"english-view": {"at": 10 ** 4000, "sequence": 0}},
    }), encoding="utf-8")
    with pytest.raises(KenbunTopicHistoryError, match="invalid"):
        load_topic_history(g, GAMES)

    history_path.write_text(json.dumps({
        "schema_version": 1,
        "topics": {"english-view": {"at": 1000.0, "sequence": 0}},
        "completions": {"english-view": 1100.0},
    }), encoding="utf-8")
    assert load_topic_history(g, GAMES)["english-view"]["completed_at"] == 1100.0

    history_path.write_text(json.dumps({
        "schema_version": 1,
        "topics": {"english-view": {"at": 1000.0, "sequence": 0}},
    }), encoding="utf-8")
    record_completion(g, GAMES, "english-view", 1234.0)
    record_completion(g, GAMES, "english-view", 1200.0)
    assert load_topic_history(g, GAMES)["english-view"]["completed_at"] == 1234.0

def test_kenbun_observes_only_a_nested_owned_shared_state(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner())
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "schema_version": 1,
        "game": "english-view",
        "status": "active",
    }), encoding="utf-8")
    assert [state["game"] for state in adapter.observations()] == ["english-view"]
    assert adapter._owner_manager().corner_id == "english"

    adapter.state_path.write_text(json.dumps({
        "schema_version": 1,
        "game": "math-view",
        "status": "active",
    }), encoding="utf-8")
    assert list(adapter.observations()) == []
    assert adapter.resources_released() is True


def test_preparent_geography_identity_migrates_to_a_pinned_kenbun_request(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    g = _global(tmp_path)
    manager = CornerRotationManager(g, seed="kenbun-test")
    request_id = "12345678-1234-5678-1234-567812345678"
    ledger = {
        "schema_version": 1,
        "seed": "kenbun-test",
        "slot": 0,
        "last_seen_at": 1000.0,
        "next_due_at": 1000.0,
        "last_slot_at": None,
        "history": [{"corner": "geography-world", "at": 999.0}],
        "pending": {
            "corner": "geography-world",
            "phase": "selected",
            "request_id": request_id,
            "selected_at": 995.0,
        },
        "manual_pending": None,
        "queued_manual": None,
        "status": "running",
    }
    manager.path.parent.mkdir(parents=True, exist_ok=True)
    manager.path.write_text(json.dumps(ledger), encoding="utf-8")

    migrated = manager.load(1000.0)

    assert migrated["pending"]["corner"] == "kenbun"
    assert migrated["pending"]["game"] == "geography-world-view"
    assert migrated["history"][0]["corner"] == "kenbun"
    assert migrated["history"][0]["game"] == "geography-world-view"


def test_manual_queue_can_pin_a_nested_view_and_parent_queue_stays_random(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    manager = CornerRotationManager(_global(tmp_path), seed="kenbun-test")

    pinned = manager.queue_manual("geography-world-view")
    assert pinned["corner"] == "kenbun"
    inbox = json.loads((Path(manager.g.state_dir) / "corner_manual_queue.json").read_text())
    assert inbox["game"] == "geography-world-view"

    (Path(manager.g.state_dir) / "corner_manual_queue.json").unlink()
    parent = manager.queue_manual("kenbun")
    assert parent["corner"] == "kenbun"
    inbox = json.loads((Path(manager.g.state_dir) / "corner_manual_queue.json").read_text())
    assert "game" not in inbox


def test_kenbun_selection_uses_oldest_topic_and_cycles_before_repeating(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    now = [1000.0]
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: now[0])
    selected = []
    for index in range(len(GAMES)):
        now[0] = 1000.0 + index
        selected.append(adapter._select_game(f"request-{index}"))

    assert len(set(selected)) == len(GAMES)
    now[0] = 2000.0
    assert adapter._select_game("request-after-round") == selected[0]


def test_kenbun_selection_sequence_breaks_equal_time_ties(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: 1000.0)
    selected = [adapter._select_game(f"request-{index}") for index in range(len(GAMES))]

    assert len(set(selected)) == len(GAMES)
    assert adapter._select_game("request-after-round") == selected[0]


def test_kenbun_selection_tie_break_is_reproducible(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first = KenbunCornerAdapter(_global(first_root), _corner(), clock=lambda: 1000.0)
    second = KenbunCornerAdapter(_global(second_root), _corner(), clock=lambda: 1000.0)

    request_id = "12345678-1234-5678-1234-567812345678"
    assert first._select_game(request_id) == second._select_game(request_id)


def test_kenbun_pause_is_excluded_and_single_eligible_topic_is_selected(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: 1000.0)
    corners = Path(adapter.g.state_dir) / "corners"
    corners.mkdir(parents=True)
    (corners / "english-view.paused").write_text("", encoding="utf-8")

    for index in range(5):
        assert adapter._select_game(f"request-{index}") != "english-view"

    for game in set(GAMES) - {"english-view"}:
        (corners / f"{game}.paused").write_text("", encoding="utf-8")
    (corners / "english-view.paused").unlink()
    assert adapter._select_game("request-single") == "english-view"


def test_kenbun_retry_does_not_refresh_topic_recency(tmp_path, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    now = [1000.0]
    adapter = KenbunCornerAdapter(_global(tmp_path), _corner(), clock=lambda: now[0])
    request_id = "12345678-1234-5678-1234-567812345678"
    selected = adapter._select_game(request_id)
    history_path = Path(adapter.g.state_dir) / "kenbun_topic_history.json"
    before = json.loads(history_path.read_text(encoding="utf-8"))["topics"][selected]["at"]
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "game": selected,
        "rotation_request_id": request_id,
    }), encoding="utf-8")

    now[0] = 2000.0
    assert adapter._select_game(request_id) == selected
    after = json.loads(history_path.read_text(encoding="utf-8"))["topics"][selected]["at"]
    assert after == before
