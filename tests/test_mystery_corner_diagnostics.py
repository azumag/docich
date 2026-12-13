"""#2494/#6244: the mystery corner session and run ledger are projected read-only."""

import hashlib
import importlib.util
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_COMMITMENT = "a" * 64
_SESSION_COMMITMENT = hashlib.sha256(
    b"docich-mystery-v1:5:123456789").hexdigest()


def _session(**overrides):
    session = {
        "seed": 123456789,
        "case_version": 5,
        "phase": "prediction",
        "announced": {"intro": True},
        "revealed_rooms": ["soviet_train", "capital_bank"],
        "revealed_suspects": [0, 2],
        "revealed": False,
        "polls_held": 4,
        "votes_total": 17,
        "participants": 6,
        "dossier_complete": True,
        "prediction": {
            "status": "RESOLVED",
            "resolved": True,
            "hit": True,
            "hit_by_users": False,
        },
        "reveal_done": False,
    }
    session.update(overrides)
    return session


def _state_file(state_dir, session=None, **state_overrides):
    state = {
        "schema_version": 1,
        "game": "mystery-view",
        "status": "active",
        "session": _session() if session is None else session,
    }
    state.update(state_overrides)
    (state_dir / "mystery_corner.json").write_text(json.dumps(state), encoding="utf-8")
    return state


def _ledger(state_dir, entries):
    (state_dir / "mystery_history.json").write_text(json.dumps({
        "schema": 1,
        "entries": entries,
    }), encoding="utf-8")


def _ledger_entry(**overrides):
    entry = {
        "seed": 123456789,
        "commitment": _COMMITMENT,
        "culprit_index": 1,
        "started_at": 1700000000.0,
        "ended_at": 1700001800.0,
        "outcome": "completed",
        "participants": 6,
        "votes_total": 17,
        "polls": 4,
        "prediction": {"status": "RESOLVED", "resolved": True, "hit": True},
        "end_reason": "case-completed",
        "error_code": None,
    }
    entry.update(overrides)
    return entry


def test_mystery_session_and_ledger_are_projected(tmp_path):
    module = load_collector()
    _state_file(tmp_path)
    _ledger(tmp_path, [_ledger_entry(), _ledger_entry(
        outcome="aborted", end_reason="duration", participants=3)])
    data = json.loads((tmp_path / "mystery_corner.json").read_text())

    output = module._project_mystery_corner(data, tmp_path)

    assert output["phase"] == "prediction"
    assert output["seed"] is None
    assert output["commitment"] == _SESSION_COMMITMENT
    assert output["case_version"] == 5
    assert output["polls_held"] == 4
    assert output["votes_total"] == 17
    assert output["participants"] == 6
    assert output["revealed_rooms"] == ["soviet_train", "capital_bank"]
    assert output["revealed_suspects"] == [0, 2]
    assert output["prediction"] == {
        "status": "RESOLVED", "resolved": True, "hit": True, "hit_by_users": False,
    }
    assert output["dossier_complete"] is True
    assert output["reveal_done"] is False
    assert output["entry_count"] == 2
    latest = output["latest_entry"]
    assert latest["outcome"] == "aborted"
    assert latest["end_reason"] == "duration"
    assert latest["participants"] == 3
    assert latest["commitment"] == _COMMITMENT
    assert latest["prediction"]["status"] == "RESOLVED"


def test_mystery_pre_reveal_seed_is_not_projected(tmp_path):
    module = load_collector()
    _state_file(tmp_path, session=_session(phase="prediction", reveal_done=False))
    data = json.loads((tmp_path / "mystery_corner.json").read_text())

    output = module._project_mystery_corner(data, tmp_path)

    assert output["seed"] is None
    assert output["commitment"] == _SESSION_COMMITMENT
    assert output["reveal_done"] is False
    assert "123456789" not in json.dumps(output)


def test_mystery_projection_is_visible_through_collect_programs(tmp_path):
    module = load_collector()
    _state_file(tmp_path, session=_session(phase="reveal", reveal_done=True))
    _ledger(tmp_path, [_ledger_entry(outcome="completed")])

    payload = module._collect_programs(tmp_path, tmp_path / "soren", int(time.time()))

    entry = payload["mystery_corner"]
    assert entry["present"] is True and entry["readable"] is True
    assert entry["phase"] == "reveal"
    assert entry["reveal_done"] is True
    assert entry["seed"] == 123456789
    assert entry["commitment"] == _SESSION_COMMITMENT
    assert entry["entry_count"] == 1
    assert entry["latest_entry"]["outcome"] == "completed"
    assert entry["latest_entry"]["seed"] == 123456789
    dumped = json.dumps(payload)
    assert str(tmp_path) not in dumped
    assert "announced" not in dumped


def test_mystery_hostile_session_values_are_dropped(tmp_path):
    module = load_collector()
    _state_file(tmp_path, session={
        "phase": "root-shell",
        "seed": -1,
        "case_version": True,
        "polls_held": "four",
        "votes_total": -3,
        "participants": 2.5,
        "revealed_rooms": ["soviet_train", "../etc/passwd", "has space", 7, None],
        "revealed_suspects": [0, True, -1, "x", 5000],
        "prediction": {"status": "PWNED", "resolved": "yes", "hit": 1},
        "dossier_complete": "yes",
        "reveal_done": 1,
    })
    data = json.loads((tmp_path / "mystery_corner.json").read_text())

    output = module._project_mystery_corner(data, tmp_path)

    assert output["phase"] is None
    assert output["seed"] is None
    assert output["commitment"] is None
    assert output["case_version"] is None
    assert output["polls_held"] is None
    assert output["votes_total"] is None
    assert output["participants"] is None
    assert output["revealed_rooms"] == ["soviet_train"]
    assert output["revealed_suspects"] == [0]
    assert output["prediction"] == {
        "status": None, "resolved": None, "hit": None, "hit_by_users": None,
    }
    assert output["dossier_complete"] is None
    assert output["reveal_done"] is None
    assert output["entry_count"] == 0
    assert output["latest_entry"] is None


def test_mystery_missing_session_still_reports_the_ledger(tmp_path):
    module = load_collector()
    _state_file(tmp_path, session=None)
    state = json.loads((tmp_path / "mystery_corner.json").read_text())
    state.pop("session")
    (tmp_path / "mystery_corner.json").write_text(json.dumps(state))
    _ledger(tmp_path, [_ledger_entry()])

    output = module._project_mystery_corner(state, tmp_path)

    assert output["phase"] is None and output["seed"] is None
    assert output["commitment"] is None
    assert output["revealed_rooms"] == [] and output["revealed_suspects"] == []
    assert output["entry_count"] == 1
    assert output["latest_entry"]["outcome"] == "completed"


def test_mystery_ledger_guards(tmp_path):
    module = load_collector()
    _state_file(tmp_path)
    data = json.loads((tmp_path / "mystery_corner.json").read_text())

    # Absent ledger.
    output = module._project_mystery_corner(data, tmp_path)
    assert output["entry_count"] == 0 and output["latest_entry"] is None

    # Broken JSON.
    (tmp_path / "mystery_history.json").write_text("{not json", encoding="utf-8")
    output = module._project_mystery_corner(data, tmp_path)
    assert output["entry_count"] == 0 and output["latest_entry"] is None

    # Oversized ledger (writer bound is 256KiB).
    (tmp_path / "mystery_history.json").write_text(
        json.dumps({"schema": 1, "entries": [], "pad": "x" * (256 * 1024)}),
        encoding="utf-8")
    output = module._project_mystery_corner(data, tmp_path)
    assert output["entry_count"] == 0 and output["latest_entry"] is None

    # Symlinked ledger is refused even when the target is valid.
    target = tmp_path / "planted_history.json"
    _ledger(tmp_path, [_ledger_entry()])
    planted = tmp_path / "mystery_history.json"
    planted.unlink()
    target.write_text(json.dumps({"schema": 1, "entries": [_ledger_entry()]}))
    planted.symlink_to(target)
    output = module._project_mystery_corner(data, tmp_path)
    assert output["entry_count"] == 0 and output["latest_entry"] is None


def test_mystery_ledger_entry_hostile_values_are_dropped(tmp_path):
    module = load_collector()
    _state_file(tmp_path)
    _ledger(tmp_path, [_ledger_entry(
        seed=2**64,
        commitment="not-a-commitment DO-NOT-PUBLISH",
        culprit_index=-2,
        outcome="root-shell",
        end_reason="x" * 500,
        error_code={"bad": "type"},
        prediction={"status": "weird", "hit": "yes"},
    )])
    data = json.loads((tmp_path / "mystery_corner.json").read_text())

    output = module._project_mystery_corner(data, tmp_path)

    latest = output["latest_entry"]
    assert latest["seed"] is None
    assert latest["commitment"] is None
    assert latest["culprit_index"] is None
    assert latest["outcome"] is None
    assert len(latest["end_reason"]) <= 64
    assert latest["error_code"] is None
    assert latest["prediction"] == {
        "status": None, "resolved": None, "hit": None, "hit_by_users": None,
    }
    dumped = json.dumps(output)
    assert "DO-NOT-PUBLISH" not in dumped
