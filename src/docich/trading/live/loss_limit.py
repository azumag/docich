"""Account-wide LIVE loss limit: a daily loss cap and a drawdown cap that stop new buys.

Before this module only per-trade sizing (30% of C per buy), the safety latch (unknown
orders, data problems, ...) and the free strategy's own -10% stop limited losses.  Nothing
stopped the whole account when every strategy lost at once.  This guard does, judged once
per trade-mode cycle from the LIVE ledger (every position, per-symbol and free alike):

* **P&L** = realized P&L of every JPY sell (average cost, fees included; an unknown fee is
  charged at the symbol's maximum fee rate) plus the unrealized P&L of every open position
  marked at the last fresh 5-minute close minus the maximum fee rate (what a taker exit
  would get).  An open position whose symbol has no fresh close this cycle is held at cost
  and counted in ``unpriced``.
* **daily cap**: realized P&L of the JST day plus every unrealized *loss* now
  (``min(0, unrealized)``) at or below ``-daily_fraction x C_day`` stops new buys until
  the next JST day.  ``C_day`` is the capital at the day's first judgement.  An unrealized
  gain never offsets a realized loss here (conservative on purpose).
* **drawdown cap**: equity since the baseline (realized since the baseline plus the
  change of unrealized P&L since the baseline) is tracked against its high-water mark.
  A drop of ``drawdown_fraction x C_base`` from the mark stops new buys **until the owner
  resets it** (a latch, like the safety trips).  ``C_base`` is the capital when the
  baseline was taken.

What "stop" means (owner decision 2026-11-16 for safety stops): new buys stop, sells
(exits) keep going so open positions can still be closed.  The guard never cancels an
order and never sells on its own.

State: ``<live root>/loss_limit_state.json`` (0600, atomic).  Missing -> a new baseline is
taken now (no stop).  Unreadable or malformed -> buys are blocked (fail closed) and the file
is left as it is for the owner to look at.  Owner reset: remove the file; the next cycle
takes a new baseline.  Optional owner overrides: ``<live root>/owner/loss_limit.json`` with
``{"daily_fraction": "0.03", "drawdown_fraction": "0.10"}`` (each in ``(0, 0.5]``); an
invalid override file blocks buys (fail closed) rather than silently using the defaults.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

from . import views
from .paths import live_layout

STATE_FILENAME = "loss_limit_state.json"
OWNER_FILENAME = "loss_limit.json"
DEFAULT_DAILY_FRACTION = Decimal("0.03")
DEFAULT_DRAWDOWN_FRACTION = Decimal("0.10")
MAX_FRACTION = Decimal("0.5")
DEFAULT_FEE_RATE = Decimal("0.0012")      # bitbank taker, used when a symbol has no rule
MAX_FILE_BYTES = 64 * 1024
SCHEMA_VERSION = 1

DAILY_CAUSE = "loss_limit_daily"
DRAWDOWN_CAUSE = "loss_limit_drawdown"
STATE_INVALID_CAUSE = "loss_limit_state_invalid"
CONFIG_INVALID_CAUSE = "loss_limit_config_invalid"
UNAVAILABLE_CAUSE = "loss_limit_unavailable"

JST = dt.timezone(dt.timedelta(hours=9), "JST")
ZERO = Decimal(0)


def jst_day(epoch: float) -> str:
    return dt.datetime.fromtimestamp(float(epoch), tz=dt.timezone.utc).astimezone(JST).date().isoformat()


# ---- P&L ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class AccountPnl:
    realized_since: Decimal      # realized P&L of sells executed at or after ``since``
    realized_day: Decimal        # realized P&L of sells executed on ``day`` (JST)
    unrealized: Decimal          # open positions at the last close net of the exit fee
    unpriced: int                # open positions held at cost (no fresh close)
    unaccounted: int             # sells without a provable cost basis (left out)


def _fee_rate(fee_rates: Mapping[str, Decimal | None], symbol: str) -> Decimal:
    rate = fee_rates.get(symbol)
    return DEFAULT_FEE_RATE if rate is None else Decimal(rate)


def account_pnl(ledger, *, since: float, day: str, last_closes: Mapping[str, Decimal],
                fee_rates: Mapping[str, Decimal | None]) -> AccountPnl:
    """Realized and unrealized P&L of the whole LIVE account (JPY pairs), read-only."""
    by_position: dict[str, list[views.FillRow]] = {}
    unaccounted = 0
    for fill in views.all_fills(ledger):
        if not str(fill.symbol).endswith("/JPY"):
            continue
        if fill.position_id is None:
            if fill.side == "sell":
                unaccounted += 1
            continue
        by_position.setdefault(fill.position_id, []).append(fill)

    realized_since = ZERO
    realized_day = ZERO
    for fills in by_position.values():
        symbol = fills[0].symbol
        rate = _fee_rate(fee_rates, symbol)
        before = views.CostBasis(ZERO, ZERO, ZERO, None)
        for fill, after in views.cost_basis_steps(fills, rate):
            if fill.side == "sell":
                consumed = before.cost - after.cost
                if before.net_base <= 0:
                    unaccounted += 1
                else:
                    fee = ZERO
                    if fill.fee_status == "known" and fill.fee_amount is not None:
                        if fill.fee_currency == "JPY":
                            fee = Decimal(fill.fee_amount)
                    else:
                        fee = rate * Decimal(fill.quote_notional)
                    pnl = Decimal(fill.quote_notional) - fee - consumed
                    if fill.executed_at >= since:
                        realized_since += pnl
                    if jst_day(fill.executed_at) == day:
                        realized_day += pnl
            before = after

    unrealized = ZERO
    unpriced = 0
    for position_id, symbol in views.open_positions(ledger):
        if not symbol.endswith("/JPY"):
            continue
        rate = _fee_rate(fee_rates, symbol)
        basis = views.position_cost(ledger, position_id, rate)
        if basis.net_base <= 0:
            continue
        close = last_closes.get(symbol)
        if close is None:
            unpriced += 1
            continue
        unrealized += basis.net_base * Decimal(close) * (1 - rate) - basis.cost
    return AccountPnl(realized_since, realized_day, unrealized, unpriced, unaccounted)


# ---- files ----------------------------------------------------------------------------------
def _read_json(path: Path) -> tuple[bool, object]:
    """(exists, payload); payload is None when the file exists but cannot be parsed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False, None
    except OSError:
        return os.path.lexists(path), None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            return True, None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return True, json.loads(handle.read(MAX_FILE_BYTES + 1).decode("utf-8"))
    except (OSError, ValueError):
        return True, None
    finally:
        if fd >= 0:
            os.close(fd)


def _write_state(root: Path, payload: Mapping) -> None:
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".loss-limit-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, root / STATE_FILENAME)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@dataclass(frozen=True)
class Limits:
    daily_fraction: Decimal = DEFAULT_DAILY_FRACTION
    drawdown_fraction: Decimal = DEFAULT_DRAWDOWN_FRACTION


def _fraction(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or not (ZERO < number <= MAX_FRACTION):
        return None
    return number


def read_limits(state_dir) -> Limits | None:
    """The owner's limits (defaults when there is no file); ``None`` when the file is invalid."""
    exists, data = _read_json(live_layout(state_dir).owner_dir / OWNER_FILENAME)
    if not exists:
        return Limits()
    if not isinstance(data, Mapping):
        return None
    allowed = {"daily_fraction", "drawdown_fraction"}
    if set(data) - allowed:
        return None
    daily = _fraction(data.get("daily_fraction", DEFAULT_DAILY_FRACTION))
    drawdown = _fraction(data.get("drawdown_fraction", DEFAULT_DRAWDOWN_FRACTION))
    if daily is None or drawdown is None:
        return None
    return Limits(daily, drawdown)


# ---- the guard ------------------------------------------------------------------------------
@dataclass(frozen=True)
class Guard:
    causes: tuple[str, ...]          # buy-block causes (empty: buys allowed)
    state: Mapping[str, object]      # what was written (or would have been) to the state file

    @property
    def blocked(self) -> bool:
        return bool(self.causes)


_REQUIRED = ("schema_version", "baseline_at", "baseline_capital", "baseline_unrealized",
             "high_water", "drawdown_stopped", "day", "day_capital", "daily_stopped")


def _decimal(value: object) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite():
        raise InvalidOperation("not finite")
    return number


def evaluate(state_dir, ledger, *, capital: Decimal, last_closes: Mapping[str, Decimal],
             fee_rates: Mapping[str, Decimal | None], now: float) -> Guard:
    """Judge the account now, update the state file and return the buy-block causes.

    Never raises: an unexpected error blocks buys with ``loss_limit_unavailable``.
    """
    try:
        return _evaluate(state_dir, ledger, capital=Decimal(capital), last_closes=last_closes,
                         fee_rates=fee_rates, now=float(now))
    except Exception as exc:  # a broken guard is a closed guard
        return Guard((UNAVAILABLE_CAUSE,), {"error": type(exc).__name__})


def _evaluate(state_dir, ledger, *, capital: Decimal, last_closes, fee_rates, now: float) -> Guard:
    layout = live_layout(state_dir)
    root = layout.root
    limits = read_limits(state_dir)
    if limits is None:
        return Guard((CONFIG_INVALID_CAUSE,), {})
    day = jst_day(now)
    exists, data = _read_json(root / STATE_FILENAME)
    if exists:
        if not isinstance(data, Mapping) or any(key not in data for key in _REQUIRED) \
                or data.get("schema_version") != SCHEMA_VERSION:
            return Guard((STATE_INVALID_CAUSE,), {})
        try:
            baseline_at = float(data["baseline_at"])
            baseline_capital = _decimal(data["baseline_capital"])
            baseline_unrealized = _decimal(data["baseline_unrealized"])
            high_water = _decimal(data["high_water"])
            day_capital = _decimal(data["day_capital"])
        except (InvalidOperation, TypeError, ValueError):
            return Guard((STATE_INVALID_CAUSE,), {})
        state = dict(data)
    else:
        pnl0 = account_pnl(ledger, since=now, day=day, last_closes=last_closes,
                           fee_rates=fee_rates)
        baseline_at, baseline_capital = now, capital
        baseline_unrealized, high_water, day_capital = pnl0.unrealized, ZERO, capital
        state = {"schema_version": SCHEMA_VERSION, "baseline_at": baseline_at,
                 "baseline_capital": format(baseline_capital, "f"),
                 "baseline_unrealized": format(baseline_unrealized, "f"),
                 "high_water": "0", "drawdown_stopped": False, "day": day,
                 "day_capital": format(capital, "f"), "daily_stopped": False}

    if state.get("day") != day:
        day_capital = capital
        state.update({"day": day, "day_capital": format(capital, "f"), "daily_stopped": False})
        state.pop("daily_stopped_at", None)

    pnl = account_pnl(ledger, since=baseline_at, day=day, last_closes=last_closes,
                      fee_rates=fee_rates)
    equity = pnl.realized_since + pnl.unrealized - baseline_unrealized
    high_water = max(high_water, equity)
    drawdown = high_water - equity
    day_loss = pnl.realized_day + min(ZERO, pnl.unrealized)

    causes: list[str] = []
    if not state.get("drawdown_stopped") and baseline_capital > 0 \
            and drawdown >= limits.drawdown_fraction * baseline_capital:
        state.update({"drawdown_stopped": True, "drawdown_stopped_at": now})
    if not state.get("daily_stopped") and day_capital > 0 \
            and day_loss <= -limits.daily_fraction * day_capital:
        state.update({"daily_stopped": True, "daily_stopped_at": now})
    if state.get("drawdown_stopped"):
        causes.append(DRAWDOWN_CAUSE)
    if state.get("daily_stopped"):
        causes.append(DAILY_CAUSE)

    state.update({
        "high_water": format(high_water, "f"),
        "last": {"at": now, "equity": format(equity, "f"), "drawdown": format(drawdown, "f"),
                 "day_loss": format(day_loss, "f"),
                 "realized_day": format(pnl.realized_day, "f"),
                 "unrealized": format(pnl.unrealized, "f"), "unpriced": pnl.unpriced,
                 "unaccounted": pnl.unaccounted,
                 "daily_limit": format(limits.daily_fraction * day_capital, "f"),
                 "drawdown_limit": format(limits.drawdown_fraction * baseline_capital, "f")},
    })
    if root.is_dir() and not root.is_symlink():
        _write_state(root, state)
    return Guard(tuple(sorted(causes)), state)


def judge_cycle(deps, ctx) -> Guard | None:
    """The trade-mode hook: judge with this cycle's balance and fresh closes.

    ``None`` when the worker has no state directory or no balance (no decision is made
    then anyway).  The capital is the same equity at cost as ``inputs``: the exchange's
    JPY total plus the cost of every open bot position.
    """
    state_dir = getattr(deps, "state_dir", None)
    if state_dir is None or ctx.balance is None:
        return None
    try:
        rules = deps.executor.rules()
        fee_rates = {symbol: rule.max_fee_rate for symbol, rule in rules.items()}
        jpy = ctx.balance.assets.get("JPY")
        capital = ZERO if jpy is None else Decimal(jpy.total)
        for position_id, symbol in views.open_positions(deps.ledger):
            capital += views.position_cost(deps.ledger, position_id,
                                           _fee_rate(fee_rates, symbol)).cost
        last_closes = {symbol: frame.last_price for symbol, frame in ctx.frames.items()}
    except Exception as exc:
        return Guard((UNAVAILABLE_CAUSE,), {"error": type(exc).__name__})
    return evaluate(state_dir, deps.ledger, capital=max(ZERO, capital), last_closes=last_closes,
                    fee_rates=fee_rates, now=ctx.now)


def read_state(state_dir) -> dict | None:
    exists, data = _read_json(live_layout(state_dir).root / STATE_FILENAME)
    return data if exists and isinstance(data, dict) else None


__all__ = ["AccountPnl", "Guard", "Limits", "account_pnl", "evaluate", "read_limits",
           "read_state", "judge_cycle", "DAILY_CAUSE", "DRAWDOWN_CAUSE", "STATE_INVALID_CAUSE",
           "CONFIG_INVALID_CAUSE", "UNAVAILABLE_CAUSE", "STATE_FILENAME", "OWNER_FILENAME"]
