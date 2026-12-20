"""Desired quote-subscription file contract shared by Linux worker and provider.

The worker writes only wire-canonical symbols.  The provider treats the file as
untrusted input, validates market/bounds/freshness, and is the only component
that may send PUT /v1/subscriptions to the Windows bridge.
"""
from __future__ import annotations

import math
from typing import Any

from .contract import symbol_ok

SCHEMA_VERSION = 1
DEFAULT_MAX_SYMBOLS = 50
DEFAULT_MAX_LEASE_S = 30.0


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_desired_subscriptions(data: Any, *, expected_market: str, now: float,
                                   max_symbols: int = DEFAULT_MAX_SYMBOLS,
                                   max_lease_s: float = DEFAULT_MAX_LEASE_S,
                                   clock_skew_s: float = 2.0) -> tuple[tuple[str, ...], str]:
    """Return ``(symbols, "ok")`` or ``((), fixed_reason)``; never raises."""
    if not isinstance(data, dict):
        return (), "invalid_schema"
    if data.get("schema_version") != SCHEMA_VERSION:
        return (), "invalid_schema"
    if data.get("market") != expected_market:
        return (), "wrong_market"
    updated_at = data.get("updated_at")
    lease_deadline = data.get("lease_deadline")
    if not (_finite(updated_at) and _finite(lease_deadline)):
        return (), "invalid_schema"
    if updated_at <= 0 or lease_deadline <= updated_at:
        return (), "invalid_schema"
    if lease_deadline - updated_at > max_lease_s + clock_skew_s:
        return (), "invalid_schema"
    if updated_at > now + clock_skew_s or lease_deadline > now + max_lease_s + clock_skew_s:
        return (), "future_timestamp"
    if now >= lease_deadline:
        return (), "lease_expired"
    symbols = data.get("symbols")
    if not isinstance(symbols, list) or len(symbols) > max_symbols:
        return (), "payload_too_large"
    result: list[str] = []
    seen: set[str] = set()
    for symbol in symbols:
        if not symbol_ok(symbol, expected_market):
            return (), "wrong_symbol"
        if symbol in seen:
            return (), "invalid_schema"
        seen.add(symbol)
        result.append(symbol)
    return tuple(result), "ok"
