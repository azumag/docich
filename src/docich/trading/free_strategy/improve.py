"""Deterministic maintenance and LIVE promotion judgement for free PAPER strategies.

Built-in LLM/DSH generation and the systemd timer path are retired.  ``run_improve``
only performs deterministic maintenance: retire risk-stopped candidates, judge promotion
from recorded PAPER equity, write the promotion report, and keep the LIVE mirror artifact
updated.  External agents may register or inspect candidates through the CLI; this module
never calls a provider.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Callable, Mapping

from .. import promotion_shadow as shadow
from .. import promotion_v5 as v5
from .contract import decode
from .store import LabStore

RULE_ID = "free-v2"   # v1 (e-process alone) + rule v5 gates (holdout, deflated Sharpe)
PROMOTION_FILENAME = "promotion.json"
MIRROR_DAYS = 365
MIRROR_CAPITAL = "10000"
MIRROR_MIN_HOLD_S = 7 * 86400
JST = dt.timezone(dt.timedelta(hours=9), "JST")


def _day(epoch: float) -> str:
    return dt.datetime.fromtimestamp(float(epoch), tz=dt.timezone.utc).astimezone(JST).date().isoformat()


def equity_day_returns(store: LabStore, identity: str, *, capital: Decimal,
                       created_at: float, now: float) -> list[tuple[str, float]]:
    """``[(jst_day, return)]`` of whole days after creation, from the equity journal."""
    rows = store.db.execute("SELECT observed_at, equity FROM equity_observations WHERE experiment=? "
                            "ORDER BY observed_at", (identity,)).fetchall()
    first_day, today = _day(created_at), _day(now)
    closes: dict[str, Decimal] = {}
    for observed_at, equity in rows:
        closes[_day(observed_at)] = Decimal(equity)       # the last observation of the day wins
    previous = capital
    blocks = []
    for day in sorted(closes):
        value = closes[day]
        if first_day < day < today and previous > 0:
            blocks.append((day, float(value / previous - 1)))
        previous = value
    return blocks


def retire_risk_stopped(store: LabStore, *, now: float) -> int:
    """End candidates paused by the drawdown stop now, so their slot frees up."""
    with store.transaction():
        cursor = store.db.execute("""UPDATE experiments SET end_at=?, revision=revision+1
            WHERE phase='paused' AND last_error='drawdown_limit' AND end_at>?""", (now, now))
    return cursor.rowcount


def retire_inactive(store: LabStore, *, now: float, min_age_s: float = 48 * 3600) -> int:
    """Retire old research candidates that never produced a fill; mirrors are exempt."""
    cutoff = float(now) - float(min_age_s)
    rows = store.db.execute(
        """SELECT id FROM experiments
        WHERE phase IN ('research', 'paper_validating') AND created_at<=? AND end_at>?
        AND NOT EXISTS (SELECT 1 FROM fills WHERE fills.experiment=experiments.id)""",
        (cutoff, float(now)),
    ).fetchall()
    mirrors = set(store.mirror_ids())
    identities = [row[0] for row in rows if row[0] not in mirrors]
    if not identities:
        return 0
    marks = ",".join("?" for _ in identities)
    with store.transaction():
        cursor = store.db.execute(
            f"UPDATE experiments SET end_at=?, revision=revision+1 WHERE id IN ({marks})",
            (float(now), *identities),
        )
    return cursor.rowcount


def judge_promotion(store: LabStore, *, now: float,
                    live_returns: Mapping[str, float] | None = None,
                    live_artifact: str | None = None) -> dict:
    """Judge every candidate; the best eligible one is ``candidate``.  Reads only."""
    rows = store.db.execute("""SELECT e.id, e.artifact, e.phase, e.created_at, e.policy, v.report
        FROM experiments e LEFT JOIN evaluations v ON e.id=v.experiment
        ORDER BY e.created_at, e.id""").fetchall()
    mirrors = store.mirror_ids()
    candidates = []
    for identity, artifact, phase, created_at, policy, report in rows:
        if identity in mirrors:
            continue   # a LIVE mirror is the champion, not a challenger
        capital = Decimal(decode(policy)["capital_jpy"])
        blocks = equity_day_returns(store, identity, capital=capital,
                                    created_at=float(created_at), now=now)
        candidates.append((identity, artifact, phase, report, blocks))
    # Every candidate is a trial: the deflated Sharpe ratio is measured against all of them.
    trials = v5.Trials.of(blocks for *_, blocks in candidates)
    judged = []
    for identity, artifact, phase, report, blocks in candidates:
        data = decode(report) if report else {}
        outcome = shadow.e_process(blocks) if blocks else {"blocks": 0, "e_value": 1.0,
                                                           "ruined": False, "promoted_day": None}
        verdict = v5.judge(blocks, trials=trials) if outcome["promoted_day"] is not None else None
        reason = None
        if phase == "quarantined":
            reason = "quarantined"
        elif "valuation_stale" in (data.get("blockers") or []):
            reason = "valuation_stale"
        elif outcome["promoted_day"] is None:
            reason = "rule_not_met"
        elif verdict is not None and not verdict.ok:
            reason = str(verdict.reason)
        elif artifact == live_artifact:
            reason = "already_live"
        mean = sum(value for _, value in blocks) / len(blocks) if blocks else 0.0
        live_mean = None
        if reason is None and live_returns is not None:
            live_mean = sum(live_returns.get(day, 0.0) for day, _ in blocks) / len(blocks)
            if not mean - live_mean > 0:
                reason = "not_better_than_live"
        judged.append({"experiment": identity, "artifact": artifact, "phase": phase,
                       "blocks": outcome["blocks"], "e_value": round(float(outcome["e_value"]), 4),
                       "mean_day_return": round(mean, 8),
                       "live_mean_day_return": None if live_mean is None else round(live_mean, 8),
                       "gate": None if verdict is None else verdict.evidence(),
                       "eligible": reason is None, "reason": reason})
    eligible = sorted((item for item in judged if item["eligible"]), key=lambda item: -item["e_value"])
    return {"schema_version": 1, "rule": RULE_ID, "judged_at": now,
            "threshold": shadow.THRESHOLD, "min_blocks": shadow.MIN_BLOCKS,
            "candidate": eligible[0] if eligible else None, "experiments": judged[-12:]}


def mirror_day_returns(store: LabStore, mirror: Mapping, *, now: float) -> dict[str, float]:
    exp = store.experiment(mirror["experiment"])
    return dict(equity_day_returns(store, mirror["experiment"],
                                   capital=Decimal(exp["policy"]["capital_jpy"]),
                                   created_at=float(exp["created_at"]), now=now))


def update_mirror(store: LabStore, report: Mapping, *, now: float) -> dict | None:
    """Start the LIVE mirror of the promoted candidate; ``None`` when nothing changes.

    The current mirror is replaced at most once per ``MIRROR_MIN_HOLD_S``; the judgement
    already required the challenger to beat it on the same days.
    """
    candidate = report.get("candidate")
    if not isinstance(candidate, Mapping):
        return None
    current = store.mirror()
    if current is not None:
        if current["artifact"] == candidate["artifact"] or now - current["promoted_at"] < MIRROR_MIN_HOLD_S:
            return None
        store.end_now(current["experiment"], now=now)
    identity = store.create(candidate["artifact"], now=now, capital=MIRROR_CAPITAL,
                            days=MIRROR_DAYS, mirror=True)
    return {"experiment": identity, "artifact": candidate["artifact"], "promoted_at": now,
            "from_experiment": candidate["experiment"],
            "replaced": None if current is None else current["experiment"]}


def write_report(directory: Path, payload: Mapping) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".promotion-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, directory / PROMOTION_FILENAME)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_report(trading_dir) -> dict | None:
    path = Path(trading_dir) / "free-strategies" / PROMOTION_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def run_improve(trading_dir, *, now_fn: Callable[[], float] = time.time,
                live_returns: Mapping[str, float] | None = None,
                live_artifact: str | None = None) -> dict:
    """Run deterministic maintenance; no generation, provider call, or timer kill-switch."""
    directory = Path(trading_dir) / "free-strategies"
    now = float(now_fn())
    store = LabStore(directory / "lab.sqlite3")
    try:
        retired = retire_risk_stopped(store, now=now)
        retired_inactive = retire_inactive(store, now=now)
        mirror = store.mirror()
        if mirror is not None and live_returns is None:
            live_returns = mirror_day_returns(store, mirror, now=now)
            live_artifact = mirror["artifact"]
        report = judge_promotion(store, now=now, live_returns=live_returns, live_artifact=live_artifact)
        report["mirror"] = update_mirror(store, report, now=now) or (
            None if mirror is None else {"experiment": mirror["experiment"], "artifact": mirror["artifact"],
                                         "promoted_at": mirror["promoted_at"]})
        write_report(directory, report)
    finally:
        store.close()
    return {"mode": "PAPER", "status": "ok", "retired": retired,
            "retired_inactive": retired_inactive,
            "mirror": None if report.get("mirror") is None else report["mirror"]["experiment"],
            "promotion_candidate": None if report["candidate"] is None
            else report["candidate"]["experiment"]}


__all__ = ["run_improve", "judge_promotion", "equity_day_returns", "retire_risk_stopped", "retire_inactive",
           "read_report", "RULE_ID", "PROMOTION_FILENAME"]
