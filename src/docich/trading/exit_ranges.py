"""Shared classification of declarative range exit conditions."""
from __future__ import annotations

from decimal import Decimal


def pnl_bps_between_role(condition) -> str:
    lower = condition.threshold
    upper = condition.threshold_upper
    if lower >= 0:
        return "take_profit"
    if upper <= 0:
        return "stop_loss"
    return "zero_crossing"


def conservative_take_profit_bps(condition) -> Decimal | None:
    if getattr(condition, "feature", None) != "pnl_bps":
        return None
    if condition.op in (">=", ">"):
        return condition.threshold
    if condition.op == "between" and pnl_bps_between_role(condition) == "take_profit":
        return condition.threshold
    return None
