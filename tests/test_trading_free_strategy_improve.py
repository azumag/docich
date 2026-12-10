"""Daily improvement loop and promotion judgement for free PAPER strategies (synthetic)."""
from __future__ import annotations

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.free_strategy import improve  # noqa: E402
from docich.trading.free_strategy.contract import Artifact  # noqa: E402
from docich.trading.free_strategy.store import LabStore  # noqa: E402

IMAGE = "sha256:" + "a" * 64
DAY = 86400.0
# 2026-11-10 00:00 JST
START = 1794236400.0


def _artifact(number: int) -> Artifact:
    return Artifact.create(
        source=("def decide(context): return "
                f"{{'schema_version':1,'target_positions':[],'state':{{'n':{number}}},'reason':'wait'}}"),
        image=IMAGE, name=f"cand-{number}", family=f"family-{number}",
        thesis=f"thesis {number}", symbols=["BTC/JPY"])


def _create(store: LabStore, number: int, *, now: float = START + 3600) -> str:
    artifact = _artifact(number)
    store.register(artifact)
    return store.create(artifact.digest, now=now, capital="10000", days=30)


def _equity(store: LabStore, identity: str, values: list[str]) -> None:
    """One end-of-day observation per day, starting the day after creation."""
    with store.transaction():
        for index, value in enumerate(values):
            at = START + (index + 1) * DAY + 20 * 3600
            store.db.execute("INSERT INTO equity_observations VALUES (?,?,?)", (identity, at, value))


def _growth(rate: float, days: int) -> list[str]:
    value, out = 10000.0, []
    for _ in range(days):
        value *= 1 + rate
        out.append(f"{value:.4f}")
    return out


def _wobble(rate: float, days: int) -> list[str]:
    """Daily growth alternating rate -+ 0.002 (rule v5 needs a defined Sharpe ratio)."""
    value, out = 10000.0, []
    for index in range(days):
        value *= 1 + rate + (0.002 if index % 2 else -0.002)
        out.append(f"{value:.4f}")
    return out


# Rule v5: five blocks to cross rule v4, then at least five holdout blocks.
STRONG_DAYS = 14
JUDGED_AT = START + 20 * DAY


def test_equity_day_returns_use_whole_days_after_creation(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        identity = _create(store, 1)
        _equity(store, identity, ["10100", "10201", "10201"])
        blocks = improve.equity_day_returns(store, identity, capital=improve.Decimal("10000"),
                                            created_at=START + 3600, now=START + 10 * DAY)
        assert [day for day, _ in blocks] == ["2026-11-11", "2026-11-12", "2026-11-13"]
        assert [round(value, 4) for _, value in blocks] == [0.01, 0.01, 0.0]
    finally:
        store.close()


def test_a_strong_candidate_is_eligible_and_a_weak_one_is_not(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        strong = _create(store, 1)
        weak = _create(store, 2)
        _equity(store, strong, _wobble(0.02, STRONG_DAYS))
        _equity(store, weak, _growth(0.001, STRONG_DAYS))
        report = improve.judge_promotion(store, now=JUDGED_AT)
        assert report["candidate"]["experiment"] == strong
        reasons = {item["experiment"]: item["reason"] for item in report["experiments"]}
        assert reasons == {strong: None, weak: "rule_not_met"}
    finally:
        store.close()


def test_the_challenger_must_beat_the_live_free_strategy(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        strong = _create(store, 1)
        _equity(store, strong, _wobble(0.02, STRONG_DAYS))
        live = {f"2026-11-{day}": 0.05 for day in range(11, 30)}
        report = improve.judge_promotion(store, now=JUDGED_AT, live_returns=live)
        assert report["candidate"] is None
        assert report["experiments"][0]["reason"] == "not_better_than_live"
        artifact = report["experiments"][0]["artifact"]
        report = improve.judge_promotion(store, now=JUDGED_AT, live_artifact=artifact)
        assert report["experiments"][0]["reason"] == "already_live"
    finally:
        store.close()


def test_quarantined_candidates_are_never_eligible(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        identity = _create(store, 1)
        _equity(store, identity, _growth(0.02, 7))
        with store.transaction():
            store.db.execute("UPDATE experiments SET phase='quarantined' WHERE id=?", (identity,))
        assert improve.judge_promotion(store, now=START + 12 * DAY)["candidate"] is None
    finally:
        store.close()


def test_risk_stopped_candidates_are_retired(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        identity = _create(store, 1)
        with store.transaction():
            store.db.execute("UPDATE experiments SET phase='paused', last_error='drawdown_limit' WHERE id=?",
                             (identity,))
        assert improve.retire_risk_stopped(store, now=START + DAY) == 1
        assert store.experiment(identity)["end_at"] == START + DAY
    finally:
        store.close()


def test_retire_inactive_ends_only_old_zero_fill_candidates(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        young = _create(store, 1, now=START)
        old = _create(store, 2, now=START - 3 * DAY)
        with store.transaction():
            store.db.execute("UPDATE experiments SET phase='paper_validating' WHERE id=?", (old,))
        assert improve.retire_inactive(store, now=START + DAY) == 1
        assert store.experiment(young)["end_at"] > START + DAY
        assert store.experiment(old)["end_at"] == START + DAY

        filled = _create(store, 3, now=START - 3 * DAY)
        with store.transaction():
            store.db.execute("INSERT INTO fills VALUES (?,?,?,?)",
                             ("fill-1", filled, START, b"{}"))
        assert improve.retire_inactive(store, now=START + DAY) == 0
        assert store.experiment(filled)["end_at"] > START + DAY
    finally:
        store.close()


def test_retire_inactive_excludes_live_mirrors(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        artifact = _artifact(1)
        store.register(artifact)
        mirror = store.create(artifact.digest, now=START - 3 * DAY, capital="10000", days=30, mirror=True)
        assert improve.retire_inactive(store, now=START + DAY) == 0
        assert store.experiment(mirror)["end_at"] > START + DAY
    finally:
        store.close()


def test_run_improve_is_deterministic_and_writes_the_report(tmp_path):
    lab = tmp_path / "free-strategies"
    store = LabStore(lab / "lab.sqlite3")
    try:
        _create(store, 1)
    finally:
        store.close()

    result = improve.run_improve(tmp_path, now_fn=lambda: START + 2 * DAY)
    assert result["status"] == "ok"
    assert result["retired"] == 0
    assert result["retired_inactive"] == 0
    assert improve.read_report(tmp_path)["rule"] == improve.RULE_ID


# ---- LIVE mirror ------------------------------------------------------------------------------
def test_a_promoted_candidate_becomes_the_live_mirror_outside_the_research_slots(tmp_path):
    lab = tmp_path / "free-strategies"
    store = LabStore(lab / "lab.sqlite3")
    try:
        strong = _create(store, 1)
        _create(store, 2)
        _equity(store, strong, _wobble(0.02, STRONG_DAYS))
    finally:
        store.close()
    result = improve.run_improve(tmp_path, now_fn=lambda: JUDGED_AT)
    store = LabStore(lab / "lab.sqlite3")
    try:
        mirror = store.mirror()
        assert mirror is not None and result["mirror"] == mirror["experiment"]
        assert mirror["artifact"] == store.experiment(strong)["artifact"]
        assert mirror["experiment"] in store.observed_ids()
        assert mirror["experiment"] not in store.research_observed_ids()
        # Within the 7-day hold a new candidate never replaces the mirror.
        assert improve.update_mirror(store, {"candidate": {"artifact": "b" * 64, "experiment": "x"}},
                                     now=JUDGED_AT + DAY) is None
    finally:
        store.close()
    report = improve.read_report(tmp_path)
    assert report["mirror"]["experiment"] == mirror["experiment"]


def test_the_mirror_weights_are_position_value_over_equity(tmp_path):
    from decimal import Decimal
    from docich.trading.free_strategy.service import write_live_weights

    artifact = _artifact(1)
    exp = {"id": "m1", "artifact": artifact.digest,
           "account": {"cash_jpy": "7000", "positions": {"BTC/JPY": "0.0002"}}}
    write_live_weights(tmp_path, exp, artifact, {"BTC/JPY": Decimal("15000000")}, now=START)
    data = json.loads((tmp_path / "live_weights.json").read_text())
    assert data["weights"] == {"BTC/JPY": "0.30000000"}
    assert data["symbols"] == ["BTC/JPY"] and data["experiment"] == "m1"


def test_a_strong_run_without_a_holdout_waits(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        strong = _create(store, 1)
        _equity(store, strong, _wobble(0.02, 7))
        report = improve.judge_promotion(store, now=START + 12 * DAY)
        assert report["candidate"] is None
        [item] = report["experiments"]
        assert item["reason"] == "holdout_pending" and item["gate"]["rule"] == "v5"
    finally:
        store.close()
