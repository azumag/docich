"""Allowlisted public status for the paper trading subsystem."""
from __future__ import annotations

from decimal import Decimal
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Iterable, Mapping, Sequence

from .models import PaperFill, as_decimal


_SIGNAL_SUMMARY_KEYS = {
    "candidate_count", "selected_count", "rejected_count",
    "strategy_ids", "candidate_reason_codes", "candidate_symbols", "selected_symbols",
}

_WORKER_SUMMARY_KEYS = {
    "cycle_index", "last_success_at", "next_cycle_at", "frame_error_count",
    "arbitrage_candidate_count", "new_fill_count", "new_settlement_count",
    "error_codes", "experiment_status", "experiment_reason_code", "experiment_entries_allowed",
    "slot_count", "slot_active_count", "slot_entries_allowed_count", "slot_blocked_count",
    "slot_layout_invalid", "common_owned_symbol_count",
    "resting_order_count", "maker_placed", "maker_filled", "maker_expired", "maker_cancelled",
    "backtest_warning", "book_top_rotation",
}

_BOOK_TOP_ROTATION_STATUSES = {
    "empty", "already_recorded", "store_unavailable", "skipped_budget",
    "sampled", "unavailable", "record_error", "not_persisted", "throttled",
}

_PERFORMANCE_COUNT_KEYS = {"position_count", "priced_positions", "valued_positions", "unpaired_sell_count", "conversion_missing_count"}
_PERFORMANCE_MONEY_KEYS = {
    "realized_total_jpy", "interval_realized_pnl_jpy", "today_realized_pnl_jpy", "unrealized_pnl_jpy",
    "cumulative_pnl_jpy", "equity_jpy", "cash_jpy", "positions_value_jpy", "nav_jpy",
    "external_cashflow_jpy",
}
_PERFORMANCE_LEDGER_STATUS = {"ok", "partial", "unavailable", "invalid"}
_PERFORMANCE_LEDGER_REASONS = {
    "ok", "ledger_missing", "ledger_read_error", "ledger_schema_invalid",
    "ledger_invalid_row", "unpaired_sell", "position_snapshot_mismatch",
    "conversion_rate_missing", "cost_context_invalid", "cost_context_unknown_model",
}
_MAX_SKIP_DETAILS = 16


def book_top_rotation_payload(value: object) -> dict[str, object]:
    """Allowlisted nested public shape for the observability-only sampler."""
    if not isinstance(value, Mapping):
        return {}
    payload: dict[str, object] = {}
    status = value.get("status")
    if isinstance(status, str) and status in _BOOK_TOP_ROTATION_STATUSES:
        payload["status"] = status
    previous_status = value.get("previous_status")
    if isinstance(previous_status, str) and previous_status in _BOOK_TOP_ROTATION_STATUSES:
        payload["previous_status"] = previous_status
    symbol = value.get("symbol")
    if isinstance(symbol, str) and 0 < len(symbol) <= 64:
        payload["symbol"] = symbol
    rotation_seconds = value.get("rotation_seconds")
    if type(rotation_seconds) is int and rotation_seconds > 0:
        payload["rotation_seconds"] = rotation_seconds
    rotation_slot = value.get("rotation_slot")
    if type(rotation_slot) is int and rotation_slot >= 0:
        payload["rotation_slot"] = rotation_slot
    recorded_samples = value.get("recorded_samples")
    if type(recorded_samples) is int and recorded_samples >= 0:
        payload["recorded_samples"] = recorded_samples
    return payload


def _decimal_text(value: Decimal | str | int | float) -> str:
    return str(as_decimal(value, "status decimal"))


def _snapshot_identity(snapshot_seq: object, snapshot_generated_at: object) -> str | None:
    """Return the stable identity shared by every consumer of one PAPER snapshot."""
    if type(snapshot_seq) is not int or snapshot_seq < 0:
        return None
    if not isinstance(snapshot_generated_at, (int, float)) or isinstance(snapshot_generated_at, bool):
        return None
    generated = float(snapshot_generated_at)
    scaled = generated * 1_000_000
    if not math.isfinite(generated) or generated < 0 or not math.isfinite(scaled):
        return None
    return f"paper:{snapshot_seq}:{int(round(scaled))}"


def _valid_snapshot_id(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 96:
        return None
    parts = value.split(":")
    if len(parts) != 3 or parts[0] != "paper" or not all(part.isdecimal() for part in parts[1:]):
        return None
    return value


_SIGNAL_CONTEXT_KEYS = (
    "kind", "experiment_id", "rule_id", "combine",
    "average_price", "last_price", "pnl_bps", "hold_minutes",
)
_SIGNAL_CONDITION_KEYS = ("feature", "observed", "threshold", "threshold_upper", "op", "unit", "lookback")


def signal_context_payload(value: object) -> dict[str, object] | None:
    """Allowlisted, bounded view of a fill's decision context (the "why")."""
    if not isinstance(value, Mapping):
        return None
    result: dict[str, object] = {}
    for key in _SIGNAL_CONTEXT_KEYS:
        if key in value:
            text = str(value.get(key) or "").replace("\n", " ").strip()[:160]
            if text:
                result[key] = text
    raw = value.get("conditions")
    if isinstance(raw, list):
        conditions: list[dict[str, object]] = []
        for item in raw[:4]:
            if not isinstance(item, Mapping):
                continue
            row: dict[str, object] = {}
            for key in _SIGNAL_CONDITION_KEYS:
                if key not in item:
                    continue
                if key == "lookback":
                    lookback = item.get(key)
                    if type(lookback) is int and 2 <= lookback <= 24:
                        row["lookback"] = lookback
                    continue
                text = str(item.get(key) or "").replace("\n", " ").strip()[:80]
                if text:
                    row[key] = text
            if row:
                conditions.append(row)
        if conditions:
            result["conditions"] = conditions
    return result or None


def performance_summary_payload(value: object) -> dict[str, object]:
    """Allowlisted, scalar-only PAPER performance facts for public status."""
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, object] = {}
    snapshot_id = _valid_snapshot_id(value.get("snapshot_id"))
    if snapshot_id is not None:
        result["snapshot_id"] = snapshot_id
    raw_as_of = value.get("as_of")
    if isinstance(raw_as_of, (int, float)) and not isinstance(raw_as_of, bool):
        as_of = float(raw_as_of)
        if math.isfinite(as_of):
            result["as_of"] = as_of
    if type(value.get("complete")) is bool:
        result["complete"] = value["complete"]
    ledger_status = value.get("ledger_status")
    if isinstance(ledger_status, str) and ledger_status in _PERFORMANCE_LEDGER_STATUS:
        result["ledger_status"] = ledger_status
    ledger_reason = value.get("ledger_reason_code")
    if isinstance(ledger_reason, str) and ledger_reason in _PERFORMANCE_LEDGER_REASONS:
        result["ledger_reason_code"] = ledger_reason
    for key in _PERFORMANCE_COUNT_KEYS:
        raw = value.get(key)
        if type(raw) is int and raw >= 0:
            result[key] = raw
    optional_money = {"cash_jpy", "positions_value_jpy", "nav_jpy", "external_cashflow_jpy"}
    for key in _PERFORMANCE_MONEY_KEYS:
        if key in optional_money and key not in value:
            continue
        raw = value.get(key)
        if raw is None:
            result[key] = None
            continue
        try:
            result[key] = _decimal_text(raw)
        except (ArithmeticError, TypeError, ValueError):
            result[key] = None
    return result


def _fill_payload(fill: PaperFill) -> dict[str, object]:
    payload = {
        "fill_id": fill.fill_id,
        "opportunity_id": fill.opportunity_id,
        "strategy_id": fill.strategy_id,
        "symbol": fill.symbol,
        "side": fill.side,
        "quote": fill.quote,
        "amount": _decimal_text(fill.amount),
        "price": _decimal_text(fill.price),
        "quote_notional": _decimal_text(fill.quote_notional),
        "reference_notional": _decimal_text(fill.reference_notional),
        "reason_code": fill.reason_code,
        "filled_at": float(fill.filled_at),
    }
    context = signal_context_payload(fill.signal_context)
    if context is not None:
        payload["signal_context"] = context
    return payload


def _skip_payloads(
    items: Sequence[Mapping[str, object]], reason_codes: Sequence[object]
) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for item in items[:_MAX_SKIP_DETAILS]:
        if not isinstance(item, Mapping):
            continue
        symbol = str(item.get("symbol") or "").strip()[:80]
        side = str(item.get("side") or "").strip().lower()
        reason = str(item.get("reason_code") or "").strip()[:80]
        if not symbol or not reason:
            continue
        if side not in {"buy", "sell"}:
            side = "unknown"
        result.append({"symbol": symbol, "side": side, "reason_code": reason})
    if result:
        return result

    # Existing worker code aggregates ``SkipDecision.reason_code`` values.
    # SkipReason is a str subclass carrying the context, so this adds detail
    # without changing the legacy reason-code list or worker call signature.
    for code in reason_codes[:_MAX_SKIP_DETAILS]:
        symbol = str(getattr(code, "symbol", "") or "").strip()[:80]
        side = str(getattr(code, "side", "") or "").strip().lower()
        reason = str(code or "").strip()[:80]
        if not symbol or not reason:
            continue
        if side not in {"buy", "sell"}:
            side = "unknown"
        result.append({"symbol": symbol, "side": side, "reason_code": reason})
    return result


def freshness_summary_payload(
    market_freshness: Mapping[str, Mapping[str, object]] | None,
) -> dict[str, object]:
    """Aggregate per-market freshness into a compact, allowlisted summary."""
    counts = {"fresh": 0, "stale": 0, "missing": 0, "invalid": 0}
    reason_counts: dict[str, int] = {}
    stale_symbols: list[str] = []
    missing_symbols: list[str] = []
    for symbol, entry in (market_freshness or {}).items():
        if not isinstance(entry, Mapping):
            continue
        quality = str(entry.get("quality") or "").strip().lower()
        if quality not in counts:
            quality = "invalid"
        counts[quality] += 1
        reason = str(entry.get("reason_code") or "").strip()
        if reason:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
        if quality == "stale":
            stale_symbols.append(str(symbol))
        elif quality in {"missing", "invalid"}:
            missing_symbols.append(str(symbol))
    total = sum(counts.values())
    return {
        "total": total,
        "fresh": counts["fresh"],
        "stale": counts["stale"],
        "missing": counts["missing"],
        "invalid": counts["invalid"],
        "reason_counts": dict(sorted(reason_counts.items())),
        "stale_symbols": sorted(stale_symbols),
        "unavailable_symbols": sorted(missing_symbols),
    }
def build_public_status(
    *,
    worker_state: str,
    last_cycle_at: float | None,
    eligible_symbols: Iterable[str],
    capital_reference: Decimal,
    deployed_reference: Decimal,
    open_positions: Mapping[str, Decimal],
    recent_fills: Sequence[PaperFill],
    skipped_reason_codes: Sequence[str],
    skipped_decisions: Sequence[Mapping[str, object]] = (),
    signal_summary: Mapping[str, object] | None = None,
    worker_summary: Mapping[str, object] | None = None,
    heartbeat_at: float | None = None,
    snapshot_seq: int | None = None,
    snapshot_generated_at: float | None = None,
    market_freshness: Mapping[str, Mapping[str, object]] | None = None,
    coverage: Mapping[str, object] | None = None,
    performance_summary: Mapping[str, object] | None = None,
) -> dict[str, object]:
    symbols = sorted({str(symbol).strip() for symbol in eligible_symbols if str(symbol).strip()})
    positions = {
        str(symbol): _decimal_text(amount)
        for symbol, amount in sorted(open_positions.items())
        if as_decimal(amount, f"position[{symbol}]") != 0
    }
    snapshot_seq_value = snapshot_seq if type(snapshot_seq) is int and snapshot_seq >= 0 else None
    snapshot_generated_value = None
    if isinstance(snapshot_generated_at, (int, float)) and not isinstance(snapshot_generated_at, bool):
        candidate = float(snapshot_generated_at)
        if math.isfinite(candidate) and candidate >= 0:
            snapshot_generated_value = candidate
    snapshot_id = _snapshot_identity(snapshot_seq_value, snapshot_generated_value)
    performance_values = dict(performance_summary) if isinstance(performance_summary, Mapping) else {}
    if snapshot_id is None:
        performance_values.pop("snapshot_id", None)
    else:
        performance_values["snapshot_id"] = snapshot_id
    worker_values = {
        key: worker_summary[key]
        for key in _WORKER_SUMMARY_KEYS
        if worker_summary is not None and key in worker_summary
    }
    if "book_top_rotation" in worker_values:
        worker_values["book_top_rotation"] = book_top_rotation_payload(worker_values["book_top_rotation"])
    return {
        "schema_version": 1,
        "mode": "paper",
        "worker_state": str(worker_state),
        "last_cycle_at": None if last_cycle_at is None else float(last_cycle_at),
        "market_count": len(symbols),
        "eligible_symbols": symbols,
        "capital_reference": _decimal_text(capital_reference),
        "deployed_reference": _decimal_text(deployed_reference),
        "open_positions": positions,
        "recent_fills": [_fill_payload(fill) for fill in recent_fills],
        "skipped_reason_codes": [str(code) for code in skipped_reason_codes],
        "skipped_decisions": _skip_payloads(skipped_decisions, skipped_reason_codes),
        "signal_summary": {
            key: signal_summary[key]
            for key in _SIGNAL_SUMMARY_KEYS
            if signal_summary is not None and key in signal_summary
        },
        "worker_summary": worker_values,
        "heartbeat_at": None if heartbeat_at is None else float(heartbeat_at),
        "snapshot_seq": snapshot_seq_value,
        "snapshot_generated_at": snapshot_generated_value,
        "snapshot_id": snapshot_id,
        "market_freshness": {
            str(symbol): dict(entry)
            for symbol, entry in sorted((market_freshness or {}).items())
            if isinstance(entry, Mapping)
        },
        "freshness_summary": freshness_summary_payload(market_freshness),
        "coverage": dict(coverage or {}),
        "performance_summary": performance_summary_payload(performance_values),
    }


def write_public_status(path: Path, payload: Mapping[str, object]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        tmp_path.unlink(missing_ok=True)
        raise
