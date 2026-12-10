"""Promotion rule v5: rule v4 plus guards against lucky promotions under many tests.

Rule v4 (``promotion_shadow``) bounds the false-promotion chance *per cell* by 1/5.  The
promotion judge looks at every slot cell (and every free-strategy candidate) every hour,
so across tens of cells some null cells cross E >= 5 by luck; the v4 docstring says so.
Rule v5 keeps v4 as the *selection* step and adds three independent checks that a cell
must pass on top of it:

1. **Minimum evidence**: at least ``MIN_CLOSED_SELLS`` closed sells inside the v3 day
   blocks (when the caller knows the count; free strategies pass ``None``).
2. **Holdout (out of sample)**: the blocks *after* the first day v4 crossed its threshold
   were not used for that selection.  At least ``HOLDOUT_BLOCKS`` of them are required, and
   their mean must clear ``DELTA`` (the 20 bps round-trip stress of v4).  A cell that was
   selected on a lucky run and then reverts fails here.
3. **Deflated Sharpe ratio** (Bailey & Lopez de Prado, 2014): the per-block Sharpe ratio of
   ``block - DELTA`` over all of the cell's blocks is deflated by the number of trials (every
   cell judged with at least ``shadow.MIN_BLOCKS`` blocks) and the spread of their Sharpe
   ratios.  ``DSR >= DSR_MIN`` is required.  With few blocks or many trials this is hard to
   pass on purpose: it is the probability that the true Sharpe ratio is above what the best
   of N null trials would show by chance.

Everything is pure (no I/O) and never raises on bad numbers: a check that cannot be computed
fails with a reason.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Iterable, Sequence

from . import promotion_shadow as shadow

RULE_VERSION = "v5"
HOLDOUT_BLOCKS = 5
MIN_CLOSED_SELLS = 30
DSR_MIN = 0.95
# Below 1 bp of spread per block the Sharpe ratio is float noise, not evidence (real day
# blocks spread 0.4-1.2%): treated as undefined so one flat series cannot swamp the trials.
MIN_SD = 1e-4
EULER_GAMMA = 0.5772156649015329
_NORMAL = NormalDist()


@dataclass(frozen=True)
class Moments:
    sharpe: float          # mean / sample sd of (block - DELTA), per block
    skew: float
    kurtosis: float        # non-excess (normal = 3)
    count: int


def moments(values: Sequence[float]) -> Moments | None:
    """Per-block Sharpe ratio and shape of ``values - DELTA``; ``None`` when undefined."""
    xs = [float(v) - shadow.DELTA for v in values]
    n = len(xs)
    if n < 3 or any(not math.isfinite(x) for x in xs):
        return None
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    sd = math.sqrt(var) if var > 0 else 0.0
    if sd < MIN_SD:
        return None
    pop_sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / n)
    skew = sum(((x - mean) / pop_sd) ** 3 for x in xs) / n
    kurt = sum(((x - mean) / pop_sd) ** 4 for x in xs) / n
    return Moments(mean / sd, skew, kurt, n)


def expected_max_sharpe(n_trials: int, variance: float) -> float:
    """SR0: the Sharpe ratio the best of ``n_trials`` null trials reaches by chance."""
    if n_trials < 2 or not variance > 0:
        return 0.0
    sd = math.sqrt(variance)
    return sd * ((1 - EULER_GAMMA) * _NORMAL.inv_cdf(1 - 1 / n_trials)
                 + EULER_GAMMA * _NORMAL.inv_cdf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(m: Moments, *, n_trials: int, trial_variance: float) -> float | None:
    """Probability that the true Sharpe ratio exceeds SR0 (``None`` when undefined)."""
    sr0 = expected_max_sharpe(n_trials, trial_variance)
    denom = 1 - m.skew * m.sharpe + (m.kurtosis - 1) / 4 * m.sharpe ** 2
    if not denom > 0 or m.count < 2:
        return None
    z = (m.sharpe - sr0) * math.sqrt(m.count - 1) / math.sqrt(denom)
    return _NORMAL.cdf(z)


@dataclass(frozen=True)
class Trials:
    """The population the deflation is measured against."""
    count: int
    variance: float

    @classmethod
    def of(cls, block_lists: Iterable[Sequence[tuple[str, float]]]) -> "Trials":
        sharpes = []
        for blocks in block_lists:
            if len(blocks) < shadow.MIN_BLOCKS:
                continue
            m = moments([value for _, value in blocks])
            sharpes.append(0.0 if m is None else m.sharpe)
        if len(sharpes) < 2:
            return cls(len(sharpes), 0.0)
        mean = sum(sharpes) / len(sharpes)
        return cls(len(sharpes), sum((s - mean) ** 2 for s in sharpes) / (len(sharpes) - 1))


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str | None            # None when ok
    e_value: float
    blocks: int
    holdout_blocks: int
    holdout_mean: float | None
    dsr: float | None
    closed_sells: int | None

    def evidence(self) -> dict:
        def num(value):
            return None if value is None else round(float(value), 6)
        return {"rule": RULE_VERSION, "ok": self.ok, "reason": self.reason,
                "e_value": num(self.e_value), "blocks": self.blocks,
                "holdout_blocks": self.holdout_blocks, "holdout_mean": num(self.holdout_mean),
                "dsr": num(self.dsr), "closed_sells": self.closed_sells}


def judge(blocks: Sequence[tuple[str, float]], *, trials: Trials,
          closed_sells: int | None = None) -> Verdict:
    """Rule v5 on one cell's ``(day, mean net return)`` blocks."""
    ordered = sorted(blocks)
    outcome = shadow.e_process(ordered)
    e_value = float(outcome["e_value"])
    crossed = outcome["promoted_day"]

    def verdict(reason, holdout=(), dsr=None):
        mean = sum(v for _, v in holdout) / len(holdout) if holdout else None
        return Verdict(reason is None, reason, e_value, len(ordered), len(holdout), mean, dsr,
                       closed_sells)

    if crossed is None:
        return verdict("rule_v4_not_met")
    if closed_sells is not None and closed_sells < MIN_CLOSED_SELLS:
        return verdict("too_few_trades")
    holdout = [(day, value) for day, value in ordered if day > crossed]
    if len(holdout) < HOLDOUT_BLOCKS:
        return verdict("holdout_pending", holdout)
    if not sum(v for _, v in holdout) / len(holdout) > shadow.DELTA:
        return verdict("holdout_failed", holdout)
    m = moments([value for _, value in ordered])
    if m is None:
        return verdict("sharpe_undefined", holdout)
    dsr = deflated_sharpe(m, n_trials=max(1, trials.count), trial_variance=trials.variance)
    if dsr is None:
        return verdict("sharpe_undefined", holdout)
    if dsr < DSR_MIN:
        return verdict("deflated_sharpe_low", holdout, dsr)
    return verdict(None, holdout, dsr)


__all__ = ["RULE_VERSION", "HOLDOUT_BLOCKS", "MIN_CLOSED_SELLS", "DSR_MIN", "Moments",
           "Trials", "Verdict", "moments", "expected_max_sharpe", "deflated_sharpe", "judge"]
