"""Bounded prior-session comparison state for the PAPER dashboard.

The worker owns writes. Dashboard rendering only reads the normalized result,
so a display poll cannot mutate trading or session state.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Mapping

from .paper import DEFAULT_SLIPPAGE_BPS, DEFAULT_TAKER_FEE_RATE

HISTORY_FILE = "dashboard_session_history.json"
LIVE_HISTORY_FILE = "dashboard_live_session_history.json"
MAX_SESSIONS = 8
MODEL_VERSION = "paper-performance-v1"
LIVE_MODEL_VERSION = "live-performance-v1"


def _finite(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _decimal_text(value: object) -> str | None:
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return str(number) if number.is_finite() else None


def _decimal_delta(current: object, prior: object) -> str | None:
    try:
        left = Decimal(str(current))
        right = Decimal(str(prior))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not left.is_finite() or not right.is_finite():
        return None
    return str(left - right)


def evaluation_model(markets: Mapping[str, object] | None = None) -> dict[str, object]:
    """Fingerprint the valuation and execution-cost model used for comparison."""
    fee_markets: dict[str, object] = {}
    for symbol, market in sorted((markets or {}).items()):
        fee_markets[str(symbol)] = {
            "taker": None if getattr(market, "taker_fee_rate", None) is None else str(market.taker_fee_rate),
            "base": None if getattr(market, "taker_fee_rate_base", None) is None else str(market.taker_fee_rate_base),
            "quote": None if getattr(market, "taker_fee_rate_quote", None) is None else str(market.taker_fee_rate_quote),
        }
    return {
        "version": MODEL_VERSION,
        "accounting": "average_cost",
        "execution": "public_book_vwap_plus_taker_fee",
        "fallback_taker_fee_rate": str(DEFAULT_TAKER_FEE_RATE),
        "benchmark_slippage_bps": str(DEFAULT_SLIPPAGE_BPS),
        "market_fees": fee_markets,
    }


def model_fingerprint(model: Mapping[str, object]) -> str:
    raw = json.dumps(model, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def session_identity(corner_state: Mapping[str, object] | None, *, prefix: str = "paper") -> dict[str, object] | None:
    if not isinstance(corner_state, Mapping):
        return None
    started = _finite(corner_state.get("started_at"))
    if started is None or started <= 0:
        return None
    key = f"{prefix}:{int(started * 1000)}"
    return {
        "key": key,
        "started_at": started,
        "ends_at": _finite(corner_state.get("ends_at")),
        "status": str(corner_state.get("status", "unknown"))[:24],
    }


def _metrics(performance: Mapping[str, object]) -> dict[str, object]:
    return {
        "as_of": _finite(performance.get("as_of")),
        "complete": performance.get("complete") is True,
        "realized_total_jpy": _decimal_text(performance.get("realized_total_jpy")),
        "unrealized_pnl_jpy": _decimal_text(performance.get("unrealized_pnl_jpy")),
        "cumulative_pnl_jpy": _decimal_text(performance.get("cumulative_pnl_jpy")),
        "equity_jpy": _decimal_text(performance.get("equity_jpy")),
        "position_count": performance.get("position_count") if type(performance.get("position_count")) is int else None,
    }


def _read_history(path: Path) -> list[dict[str, object]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("sessions"), list):
        return []
    return [dict(item) for item in data["sessions"] if isinstance(item, dict) and isinstance(item.get("key"), str)]


def _write_history(path: Path, sessions: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema_version": 1, "sessions": sessions[-MAX_SESSIONS:]},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload + "\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def update_session_history(
    trading_dir: Path,
    corner_state: Mapping[str, object] | None,
    performance: Mapping[str, object],
    *,
    model: Mapping[str, object],
    now: float,
    history_file: str = HISTORY_FILE,
    session_prefix: str = "paper",
) -> None:
    """Record the latest valuation for the current corner session."""
    identity = session_identity(corner_state, prefix=session_prefix)
    if identity is None or not performance:
        return
    fingerprint = model_fingerprint(model)
    path = Path(trading_dir) / history_file
    sessions = _read_history(path)
    entry = {
        **identity,
        "updated_at": float(now),
        "model_fingerprint": fingerprint,
        "model": dict(model),
        "metrics": _metrics(performance),
    }
    for index, old in enumerate(sessions):
        if old.get("key") == identity["key"]:
            sessions[index] = entry
            break
    else:
        sessions.append(entry)
    sessions.sort(key=lambda item: float(item.get("started_at") or 0.0))
    _write_history(path, sessions)


def build_prior_comparison(
    trading_dir: Path,
    corner_state: Mapping[str, object] | None,
    *,
    history_file: str = HISTORY_FILE,
    session_prefix: str = "paper",
) -> dict[str, object]:
    """Read-only comparison between the latest session and the prior one."""
    identity = session_identity(corner_state, prefix=session_prefix)
    if identity is None:
        return {"status": "unavailable", "reason": "session_unavailable", "label": "比較不可"}
    sessions = _read_history(Path(trading_dir) / history_file)
    current_key = str(identity["key"])
    current = next((item for item in sessions if item.get("key") == current_key), None)
    prior_items = [item for item in sessions if item.get("key") != current_key]
    prior = prior_items[-1] if prior_items else None
    if current is None:
        return {"status": "unavailable", "reason": "current_missing", "label": "比較不可"}
    if prior is None:
        return {"status": "unavailable", "reason": "prior_missing", "label": "比較不可"}
    if current.get("model_fingerprint") != prior.get("model_fingerprint"):
        return {
            "status": "unavailable", "reason": "model_mismatch", "label": "比較不可",
            "current_session": {"key": current_key, "started_at": current.get("started_at")},
            "prior_session": {"key": prior.get("key"), "started_at": prior.get("started_at")},
        }
    cur = current.get("metrics") if isinstance(current.get("metrics"), Mapping) else {}
    old = prior.get("metrics") if isinstance(prior.get("metrics"), Mapping) else {}
    keys = ("cumulative_pnl_jpy", "equity_jpy", "realized_total_jpy", "unrealized_pnl_jpy")
    if any(cur.get(key) is None or old.get(key) is None for key in keys):
        return {
            "status": "unavailable", "reason": "missing_metrics", "label": "比較不可",
            "current_session": {"key": current_key, "started_at": current.get("started_at")},
            "prior_session": {"key": prior.get("key"), "started_at": prior.get("started_at")},
        }
    return {
        "status": "ready",
        "label": "比較可",
        "model_fingerprint": current.get("model_fingerprint"),
        "current_session": {
            "key": current_key,
            "started_at": current.get("started_at"),
            "ends_at": current.get("ends_at"),
            "metrics": dict(cur),
        },
        "prior_session": {
            "key": prior.get("key"),
            "started_at": prior.get("started_at"),
            "ends_at": prior.get("ends_at"),
            "metrics": dict(old),
        },
        "delta": {
            "cumulative_pnl_jpy": _decimal_delta(cur.get("cumulative_pnl_jpy"), old.get("cumulative_pnl_jpy")),
            "equity_jpy": _decimal_delta(cur.get("equity_jpy"), old.get("equity_jpy")),
            "realized_total_jpy": _decimal_delta(cur.get("realized_total_jpy"), old.get("realized_total_jpy")),
            "unrealized_pnl_jpy": _decimal_delta(cur.get("unrealized_pnl_jpy"), old.get("unrealized_pnl_jpy")),
            "position_count": (
                cur.get("position_count") - old.get("position_count")
                if type(cur.get("position_count")) is int and type(old.get("position_count")) is int
                else None
            ),
        },
    }


def live_evaluation_model() -> dict[str, object]:
    """Fingerprint the read-only LIVE accounting/valuation model."""
    return {
        "version": LIVE_MODEL_VERSION,
        "accounting": "live_average_cost_plus_public_market_value",
        "execution": "recorded_bitbank_fills",
    }


def update_live_session_history(
    trading_dir: Path,
    corner_state: Mapping[str, object] | None,
    performance: Mapping[str, object],
    *,
    now: float,
) -> None:
    update_session_history(
        trading_dir, corner_state, performance,
        model=live_evaluation_model(), now=now,
        history_file=LIVE_HISTORY_FILE, session_prefix="live",
    )


def build_live_prior_comparison(
    trading_dir: Path,
    corner_state: Mapping[str, object] | None,
) -> dict[str, object]:
    return build_prior_comparison(
        trading_dir, corner_state,
        history_file=LIVE_HISTORY_FILE, session_prefix="live",
    )
