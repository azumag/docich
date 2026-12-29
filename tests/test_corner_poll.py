"""Viewer survey plans and rotation tuning for the 12-hour poll."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich import corner_poll, corner_tuning
from docich.corner_catalog import Corner
from docich.corner_rotation import CornerRotationManager


def make_env(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        """
[corner_rotation]
enabled = true
schedule_mode = "interval"
interval_minutes = 30
cooldown_hours = 24.0
very_short_gap_minutes = 5
short_gap_minutes = 15
medium_gap_minutes = 30
long_gap_minutes = 30
corners = [
  { id = "alpha", adapter = "game", game = "alpha", duration_class = "short" },
  { id = "bravo", adapter = "game", game = "bravo", duration_class = "short" },
  { id = "charlie", adapter = "game", game = "charlie", duration_class = "short" },
  { id = "delta", adapter = "game", game = "delta", duration_class = "short" },
  { id = "echo", adapter = "game", game = "echo", duration_class = "short" },
]
""",
        encoding="utf-8",
    )
    state_dir = tmp_path / "run"
    state_dir.mkdir()
    soren = tmp_path / "soren"
    g = SimpleNamespace(
        state_dir=state_dir,
        config_path=config,
        repo_root=tmp_path,
        webui=SimpleNamespace(soren_root=str(soren)),
    )
    return g, soren


def write_history(g, *entries):
    path = corner_poll.history_path(g)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for entry in entries:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


def poll_result(plan, votes):
    return {
        "recorded_at": 1234,
        "kind": plan["kind"],
        "plan_sequence": plan["sequence"],
        "choice_values": plan["values"],
        "poll": {
            "title": plan["title"],
            "choices": [
                {"title": label, "votes": vote}
                for label, vote in zip(plan["choices"], votes)
            ],
        },
    }


def test_plan_cycle_advances_after_a_planned_result(tmp_path, monkeypatch):
    g, soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "casual,popular,interval")
    result = corner_poll.tick(g, now=1000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result == {"status": "ok", "plan": {"sequence": 1, "kind": "casual"},
                      "applied": []}
    plan_path = soren / "tmp" / "state" / corner_poll.PLAN_NAME
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert (plan["sequence"], plan["kind"], plan["choices"]) == (1, "casual", [])
    # A completed casual poll advances the plan without tuning anything.
    write_history(g, poll_result(plan, []))
    result = corner_poll.tick(g, now=2000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result["plan"] == {"sequence": 2, "kind": "popular"}
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["kind"] == "popular"
    assert plan["title"] == corner_poll.QUESTION_POPULAR
    assert len(plan["choices"]) == 4 and len(plan["values"]) == 4
    assert all(len(choice) <= 25 for choice in plan["choices"])
    assert set(plan["values"]) <= {"alpha", "bravo", "charlie", "delta"}
    assert not corner_tuning.path(g).exists()


def test_unvoted_corners_accumulate_without_a_cap_and_one_vote_clears_them(tmp_path, monkeypatch):
    g, _soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "popular")
    eligible = ["alpha", "bravo", "charlie", "delta"]
    corner_poll.tick(g, now=1000, eligible=eligible)

    def vote(ballots, now):
        plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
        write_history(g, poll_result(plan, [ballots.get(c, 0) for c in plan["values"]]))
        return corner_poll.tick(g, now=now, eligible=eligible)

    for count in range(1, 13):
        result = vote({"alpha": 3}, 1000 + count)
        assert result["applied"][0]["voted"] == ["alpha"]
        assert corner_tuning.read(g)["losses"] == {
            "bravo": count, "charlie": count, "delta": count}
        # The same history row is never applied twice.
        corner_poll.tick(g, now=1000 + count, eligible=eligible)
        assert corner_tuning.read(g)["losses"]["bravo"] == count
    # One vote is enough even without winning, and a tie counts as well.
    vote({"alpha": 3, "bravo": 1}, 5000)
    assert corner_tuning.read(g)["losses"] == {"charlie": 13, "delta": 13}
    vote({"bravo": 2, "delta": 2}, 6000)
    tuning = corner_tuning.read(g)
    assert tuning["losses"] == {"alpha": 1, "charlie": 14}
    assert corner_tuning.cooldown_for(tuning, "bravo", 3600) == 3600
    assert corner_tuning.cooldown_for(tuning, "alpha", 3600) == 2 * 3600
    assert corner_tuning.cooldown_for(tuning, "charlie", 3600) == 15 * 3600


def test_legacy_boosts_are_ignored_and_gap_poll_keeps_losses(tmp_path):
    g, _soren = make_env(tmp_path)
    corner_tuning.path(g).write_text(json.dumps({
        "schema": 1, "updated_at": 1, "gaps": {"short": 10.0},
        "boosts": {"alpha": {"until": None, "cooldown_factor": 0.5}},
        "losses": {"bravo": 2, "charlie": 0, "delta": True, "echo": "3"},
    }), encoding="utf-8")
    tuning = corner_tuning.read(g)
    assert tuning["losses"] == {"bravo": 2}
    assert corner_tuning.cooldown_for(tuning, "alpha", 100) == 100
    corner_tuning.apply_gap_delta(g, 5, 2, {})
    assert corner_tuning.read(g)["losses"] == {"bravo": 2}


def test_popular_poll_without_any_vote_changes_nothing(tmp_path, monkeypatch):
    g, _soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "popular")
    corner_poll.tick(g, now=1000, eligible=["alpha", "bravo", "charlie", "delta"])
    plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
    write_history(g, poll_result(plan, [0, 0, 0, 0]))
    result = corner_poll.tick(g, now=2000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result["applied"][0]["applied"] is False
    assert corner_tuning.read(g)["losses"] == {}


def test_interval_majority_moves_all_gaps_together(tmp_path, monkeypatch):
    g, _soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "interval")
    corner_poll.tick(g, now=1000, eligible=["alpha", "bravo", "charlie", "delta"])
    plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
    assert plan["choices"] == ["5分短く", "今のまま", "5分長く"]
    write_history(g, poll_result(plan, [1, 1, 5]))
    result = corner_poll.tick(g, now=2000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result["applied"][0]["applied"] is True
    assert result["applied"][0]["delta_minutes"] == 5
    assert corner_tuning.read(g)["gaps"] == {
        "very_short": 10.0, "short": 20.0, "medium": 35.0, "long": 35.0,
    }
    # Another majority shortens again, clamped at the 5 minute floor.
    next_plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
    write_history(g, poll_result(next_plan, [3, 0, 1]))
    corner_poll.tick(g, now=3000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert corner_tuning.read(g)["gaps"] == {
        "very_short": 5.0, "short": 15.0, "medium": 30.0, "long": 30.0,
    }


def test_interval_without_majority_keeps_gaps(tmp_path, monkeypatch):
    g, _soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "interval")
    corner_poll.tick(g, now=1000, eligible=["alpha", "bravo", "charlie", "delta"])
    plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
    write_history(g, poll_result(plan, [2, 2, 2]))
    result = corner_poll.tick(g, now=2000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result["applied"][0]["applied"] is False
    assert corner_tuning.read(g)["gaps"] == {}


def _manager(tmp_path, g):
    catalog = tuple(
        Corner(id=name, adapter="game", game=name, duration_class="short")
        for name in ("alpha", "bravo", "charlie", "delta")
    )
    return CornerRotationManager(
        g, catalog=catalog, clock=lambda: 100_000.0,
        adapter_factory=lambda _g, corner: SimpleNamespace(eligible=lambda: True),
    )


def test_tuning_gaps_and_losses_reach_rotation(tmp_path):
    g, _soren = make_env(tmp_path)
    now = 1_000_000.0
    corner_tuning.write(g, {
        "schema": 1, "updated_at": now, "gaps": {"short": 5.0}, "losses": {"alpha": 2},
    })
    manager = _manager(tmp_path, g)
    assert manager.explicit_post_corner_gap_seconds["short"] == 300.0
    assert manager._completion_gap_seconds("alpha") == 300.0
    assert manager._cooldown_for("alpha") == 3 * 86400.0
    assert manager._cooldown_for("bravo") == 86400.0
    history = [{"corner": c, "at": now - 25 * 3600} for c in ("alpha", "bravo")]
    state = {"seed": "seed", "slot": 0, "last_slot_at": None, "next_due_at": now,
             "history": history}
    eligible = ["alpha", "bravo"]
    assert manager._auto_candidates(state, eligible, now, None) == ["bravo"]
    assert manager._auto_candidates(state, eligible, now + 47 * 3600, None) == eligible
    # The round leaves out the corner that is still sitting out.
    record = manager._maybe_generate_timetable(state, now, eligible, None)
    assert record["entries"] == ["bravo"]


def test_extended_cooldown_lowers_the_frequency_without_exceptions(tmp_path):
    g, _soren = make_env(tmp_path)
    corner_tuning.write(g, {"schema": 1, "updated_at": 0, "gaps": {}, "losses": {"alpha": 2}})
    manager = _manager(tmp_path, g)
    manager.cooldown_seconds = 4 * 3600.0
    eligible = ["alpha", "bravo", "charlie", "delta"]
    start = now = 1_000_000.0
    state = {"seed": "seed", "slot": 0, "last_slot_at": None, "next_due_at": now, "history": []}
    runs = {corner: [] for corner in eligible}
    while now < start + 10 * 86400:
        state["next_due_at"] = now
        chosen, due_at, _source = manager._auto_notice_choice(
            state, now, eligible, allow_planned=False)
        now = max(now, due_at)
        runs[chosen].append(now)
        state["history"].append({"corner": chosen, "at": now})
        state["slot"] += 1
        now += 1800
    for corner, times in runs.items():
        minimum = (12 if corner == "alpha" else 4) * 3600
        assert all(b - a >= minimum for a, b in zip(times, times[1:]))
    for corner in ("bravo", "charlie", "delta"):
        assert len(runs[corner]) > 2 * len(runs["alpha"]) > 0
