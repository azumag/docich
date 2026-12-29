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


def test_popular_result_boosts_unique_top_choice(tmp_path, monkeypatch):
    g, _soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "popular")
    corner_poll.tick(g, now=1000, eligible=["alpha", "bravo", "charlie", "delta"])
    plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
    winner_index = 2
    votes = [0, 0, 0, 0]
    votes[winner_index] = 3
    write_history(g, poll_result(plan, votes))
    result = corner_poll.tick(g, now=2000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result["applied"][0]["applied"] is True
    winner = plan["values"][winner_index]
    tuning = corner_tuning.read(g)
    boost = tuning["boosts"][winner]
    # ブーストは期限なし — 次の人気アンケートか手動解除まで有効。
    assert boost["until"] is None
    assert (boost["cooldown_factor"], boost["gap_factor"]) == (
        corner_tuning.BOOST_COOLDOWN_FACTOR, corner_tuning.BOOST_GAP_FACTOR)
    # 24hを超えても失効しない。
    tuning = corner_tuning.read(g)
    assert winner in corner_tuning.active_boosts(tuning, now=2000 + 30 * 86400)
    # The same history row is never applied twice.
    corner_tuning.write(g, {"schema": 1, "updated_at": 0, "gaps": {}, "boosts": {}})
    corner_poll.tick(g, now=3000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert corner_tuning.read(g)["boosts"] == {}


def test_legacy_boost_with_finite_until_still_expires(tmp_path):
    # 旧フォーマット（有限 until を持つエントリ）は従来どおり失効する。
    g, _soren = make_env(tmp_path)
    now = 100_000.0
    corner_tuning.write(g, {
        "schema": 1, "updated_at": now, "gaps": {},
        "boosts": {
            "alpha": {"until": now + 3600, "cooldown_factor": 0.5,
                      "gap_factor": 0.5, "source": "popular", "at": now},
        },
    })
    tuning = corner_tuning.read(g)
    assert "alpha" in corner_tuning.active_boosts(tuning, now + 10)
    assert "alpha" not in corner_tuning.active_boosts(tuning, now + 7200)


def test_new_popular_winner_replaces_previous_boost(tmp_path):
    # 人気アンケートの勝者が替わったら、前の勝者のブーストは解除される
    # （期限撤廃で旧勝者の優遇が残り続けないようにする）。
    g, _soren = make_env(tmp_path)
    now = 100_000.0
    corner_tuning.apply_boost(g, "alpha", now)
    corner_tuning.apply_boost(g, "bravo", now + 100)
    boosts = corner_tuning.read(g)["boosts"]
    assert set(boosts) == {"bravo"}
    assert "bravo" in corner_tuning.active_boosts(
        corner_tuning.read(g), now + 30 * 86400)
    # 人気アンケート由来でないブーストは次の勝者でも解除しない。
    corner_tuning.write(g, {
        "schema": 1, "updated_at": now, "gaps": {},
        "boosts": {
            "manual": {"until": None, "cooldown_factor": 0.5,
                       "gap_factor": 0.5, "source": "manual", "at": now},
        },
    })
    corner_tuning.apply_boost(g, "alpha", now + 200)
    assert set(corner_tuning.read(g)["boosts"]) == {"manual", "alpha"}


@pytest.mark.parametrize("votes", [[0, 0, 0, 0], [2, 2, 0, 0]])
def test_popular_tie_or_no_votes_changes_nothing(tmp_path, monkeypatch, votes):
    g, _soren = make_env(tmp_path)
    monkeypatch.setenv(corner_poll.ENV_KINDS, "popular")
    corner_poll.tick(g, now=1000, eligible=["alpha", "bravo", "charlie", "delta"])
    plan = json.loads(corner_poll.plan_path(g).read_text(encoding="utf-8"))
    write_history(g, poll_result(plan, votes))
    result = corner_poll.tick(g, now=2000, eligible=["alpha", "bravo", "charlie", "delta"])
    assert result["applied"][0]["applied"] is False
    assert corner_tuning.read(g)["boosts"] == {}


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


def test_tuning_gaps_and_boost_reach_rotation(tmp_path):
    g, _soren = make_env(tmp_path)
    now = 100_000.0
    corner_tuning.write(g, {
        "schema": 1, "updated_at": now,
        "gaps": {"short": 5.0},
        "boosts": {
            "alpha": {"until": now + 3600, "cooldown_factor": 0.5,
                      "gap_factor": 0.5, "source": "popular", "at": now},
        },
    })
    manager = _manager(tmp_path, g)
    assert manager.explicit_post_corner_gap_seconds["short"] == 300.0
    assert manager._cooldown_for("alpha", now) == 43200.0
    assert manager._cooldown_for("bravo", now) == 86400.0
    assert manager._completion_gap_seconds("alpha") == 150.0
    assert manager._completion_gap_seconds("bravo") == 300.0
    state = {
        "seed": "seed", "slot": 0, "history": [
            {"corner": "alpha", "at": now - 13 * 3600},
            {"corner": "bravo", "at": now - 13 * 3600},
        ],
    }
    assert manager._auto_candidates(
        state, ["alpha", "bravo"], now, None) == ["alpha"]
    assert manager._least_cooled_corner(
        [{"corner": "alpha", "at": now - 11 * 3600},
         {"corner": "bravo", "at": now - 13 * 3600}],
        ["alpha", "bravo"], at=now) == "alpha"
    # The wait is measured from ``at``, not from any row, so row order is moot.
    assert manager._least_cooled_corner(
        [{"corner": "bravo", "at": now - 13 * 3600},
         {"corner": "alpha", "at": now - 11 * 3600}],
        ["alpha", "bravo"], at=now) == "alpha"
    # The fixed round cannot express a boost, so it stays disabled while one
    # is active.
    assert manager._maybe_generate_timetable(
        state, now, ["alpha", "bravo"], None) is None


@pytest.mark.parametrize("boosted", [True, False])
def test_boosted_corner_does_not_repeat_while_every_corner_is_cooling(tmp_path, boosted):
    """2026-12-29: a boosted corner was picked seven times in a row."""
    g, _soren = make_env(tmp_path)
    now = 100_000.0
    if boosted:
        corner_tuning.apply_boost(g, "alpha", now)
    manager = _manager(tmp_path, g)
    eligible = ["alpha", "bravo", "charlie", "delta"]
    # Same shape as production: the boosted corner ran last, and every other
    # corner still has more than the halved cooldown left.
    state = {
        "seed": "seed", "slot": 0, "last_slot_at": None, "next_due_at": now,
        "history": [
            {"corner": "bravo", "at": now - 8 * 3600},
            {"corner": "charlie", "at": now - 5 * 3600},
            {"corner": "delta", "at": now - 2 * 3600},
            {"corner": "alpha", "at": now - 60},
        ],
    }
    picked = []
    for index in range(20):
        at = now + index * 480
        state["next_due_at"] = at
        chosen, _due, _source = manager._auto_notice_choice(
            state, at, eligible, allow_planned=False)
        picked.append(chosen)
        state["history"].append({"corner": chosen, "at": at})
        state["slot"] += 1
    assert picked[0] == "bravo"
    assert all(a != b for a, b in zip(["alpha"] + picked, picked))
    assert set(picked) == set(eligible)
    if boosted:
        # The viewers' vote still counts: alpha runs more often than the rest.
        assert picked.count("alpha") > max(
            picked.count(corner) for corner in eligible if corner != "alpha")
    else:
        assert picked == ["bravo", "charlie", "delta", "alpha"] * 5
