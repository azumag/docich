"""Continuously usable paper-only crypto worker orchestration."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from decimal import Decimal
import math
from pathlib import Path
import time
from typing import Any, Mapping

from ..config import GlobalConfig
from .arbitrage import TopOfBook, find_triangle_symbols, scan_triangular_arbitrage
from .backtest_store import backtest_warning_state
from .corner_interval import get_cursor
from .events import append_public_event, build_fill_event, build_settlement_event
from .experiment_control import ExperimentStep, assess_experiment, experiment_key, experiment_lock
from .freshness import (
    QUALITY_FRESH,
    MarketFreshness,
    assess_market_freshness,
)
from .ledger import PaperLedger
from .liquidity import MIN_ACTIVE_BAR_FRACTION, active_bar_fraction, best_bid_ask, entry_block
from .market_cache import load_cache, prune_cache, save_cache, store_frames
from .market_data import MarketFrame
from .models import AllocationDecision, MarketInfo, Opportunity, SkipReason
from .notifications import deliver_pending_notifications
from .ohlcv_store import OhlcvStore, ohlcv_db_path, spread_samples_from_books
from . import paper as paper_module
from .paper import PaperBroker, PaperFillSkipped
from .performance import build_performance
from .relative_value import scan_relative_value_opportunities
from .risk import CapitalPolicy, allocate_opportunities
from .status import (
    _snapshot_identity,
    build_public_status,
    freshness_summary_payload,
    write_public_status,
)
from .session_comparison import evaluation_model, update_session_history
from .settlement import settlement_observation_id, simulate_multileg_settlement
from .strategies import scan_exit_opportunities, scan_opportunities, select_diversified_opportunities
from .strategy_runtime import get_active_experiment, pop_reason_context
from . import slot_runtime
from .symbol_slots import read_slot_layout
from .strategy_lab import MAX_LOOKBACK
from .strategy_store import load_strategy_policy

D = Decimal
TIMEFRAME = "5m"
HISTORY_LIMIT = MAX_LOOKBACK + 1  # A 24-period return/RSI needs 25 closes.
BOOK_LIMIT = 20
ARB_MIN_EDGE_BPS = D("10")
ARB_PROBE_JPY = (D("1000"), D("3000"), D("10000"))
# Per-request public-data timeout (seconds). Enforced by the gateway
# transport (ccxt); the worker enforces the cycle budget below.
FETCH_TIMEOUT_S = 10
# Whole-cycle public-fetch budget (seconds, monotonic). Intentionally longer
# than the default 60s cycle interval: one slow cycle degrades to partial
# coverage and the loop sleep clamps at zero instead of compounding delays.
# Budgets bound a single cycle's fetches; they never gate trading decisions.
CYCLE_BUDGET_S = 120
# One rotating depth sample per minute gives every pair a trade-independent
# top-of-book observation about once per universe rotation.  The sampler is
# deliberately small: 43 symbols means one extra public depth request per cycle
# and roughly one sample per symbol per 43 minutes at the production interval.
BOOK_TOP_ROTATION_S = 60
BOOK_TOP_ROTATION_MIN_REMAINING_S = 15
_BOOK_TOP_ROTATION_THROTTLE_STATUSES = {
    "already_recorded", "sampled", "unavailable", "record_error", "not_persisted", "throttled",
}


@dataclass(frozen=True)
class WorkerCycleResult:
    cycle_index: int
    worker_state: str
    frame_error_count: int
    candidate_count: int
    selected_count: int
    arbitrage_candidate_count: int
    new_fill_count: int
    new_settlement_count: int
    error_codes: tuple[str, ...]
    last_success_at: float | None


def _read_previous_status(status_path) -> dict[str, object]:
    """Best-effort previous snapshot. Malformed/absent files yield {} (clean start)."""
    import json as _json

    try:
        raw = _json.loads(Path(status_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _preserved_symbols(previous: dict[str, object]) -> list[str]:
    symbols = previous.get("eligible_symbols")
    if not isinstance(symbols, list):
        return []
    return sorted({str(symbol) for symbol in symbols if str(symbol).strip()})


def _preserved_summary(previous: dict[str, object], key: str) -> dict[str, object]:
    summary = previous.get(key)
    return dict(summary) if isinstance(summary, dict) else {}


def _preserved_snapshot(previous: dict[str, object]) -> tuple[int | None, float | None, dict, dict]:
    seq = previous.get("snapshot_seq")
    generated = previous.get("snapshot_generated_at")
    freshness = previous.get("market_freshness")
    coverage = previous.get("coverage")
    seq_value: int | None = None
    if type(seq) is int:
        seq_value = seq
    generated_value: float | None = None
    if isinstance(generated, (int, float)) and not isinstance(generated, bool):
        candidate = float(generated)
        if math.isfinite(candidate):
            generated_value = candidate
    return (
        seq_value,
        generated_value,
        dict(freshness) if isinstance(freshness, dict) else {},
        dict(coverage) if isinstance(coverage, dict) else {},
    )


def _heartbeat_payload(
    g: GlobalConfig,
    ledger: PaperLedger,
    *,
    cycle_index: int,
    now: float,
    previous: dict[str, object],
) -> dict[str, object]:
    """Liveness heartbeat that preserves the last success snapshot.

    Unlike a fresh empty status, this never zeroes market_count or drops
    the last signal summary: readers keep seeing the last good observation
    until a newer successful batch replaces it.
    """
    capital = D(str(g.trading.paper_capital_jpy))
    seq, generated, freshness, coverage = _preserved_snapshot(previous)
    return build_public_status(
        worker_state="paper_worker_running",
        last_cycle_at=now,
        eligible_symbols=_preserved_symbols(previous),
        capital_reference=capital,
        deployed_reference=ledger.deployed_reference(),
        open_positions=ledger.positions(),
        recent_fills=ledger.recent_fills(limit=20),
        skipped_reason_codes=[],
        signal_summary=_preserved_summary(previous, "signal_summary") or None,
        worker_summary={**_preserved_summary(previous, "worker_summary"), "cycle_index": int(cycle_index)},
        heartbeat_at=now,
        snapshot_seq=seq,
        snapshot_generated_at=generated,
        market_freshness=freshness,
        coverage=coverage,
        performance_summary=_preserved_summary(previous, "performance_summary") or None,
    )


def _cache_prices(cache: dict[str, dict[str, object]]) -> dict[str, object]:
    """Last known public closes for display valuation; never used for trading."""
    prices: dict[str, object] = {}
    for symbol, entry in cache.items():
        if not isinstance(entry, dict):
            continue
        raw = entry.get("last_close")
        try:
            price = D(str(raw))
        except (ArithmeticError, TypeError, ValueError):
            continue
        if price.is_finite() and price > 0:
            prices[str(symbol)] = str(raw)
    return prices


def _performance_summary(
    g: GlobalConfig,
    ledger: PaperLedger,
    market_cache: dict[str, dict[str, object]],
    *,
    now: float,
    fallback: dict[str, object] | None = None,
    snapshot_id: str | None = None,
    markets: Mapping[str, MarketInfo] | None = None,
) -> dict[str, object]:
    """Read-only performance calculation; failures keep the last safe summary."""
    try:
        db_path = g.state_dir / "trading" / "paper.sqlite3"
        cursor = get_cursor(db_path, "paper")
        performance = build_performance(
            db_path,
            capital_reference=D(str(g.trading.paper_capital_jpy)),
            positions=ledger.positions(),
            prices=_cache_prices(market_cache),
            now=now,
            market_cache_path=g.state_dir / "trading" / "market_cache.json",
            interval_start=cursor,
        )
    except Exception:
        return dict(fallback or {})
    if snapshot_id is not None:
        try:
            ledger.record_nav_snapshot(
                snapshot_id,
                recorded_at=float(now),
                cash=performance.get("cash_jpy"),
                positions_value=performance.get("positions_value_jpy"),
                nav=performance.get("nav_jpy"),
                fee_model_version=(
                    "paper-cost-v4+legacy-v1-restore"
                    if paper_module.PAPER_ENTRY_EXECUTION == "maker"
                    else "paper-cost-v3+legacy-v1-restore"
                ),
                quote_currency="JPY",
                complete=performance.get("complete") is True,
                reason_code=performance.get("ledger_reason_code"),
            )
        except Exception:
            # NAV history is accounting evidence; it must never stop trading.
            pass
    try:
        import json as _json
        try:
            corner_state = _json.loads((g.state_dir / "paper_corner.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            corner_state = {}
        update_session_history(
            g.state_dir / "trading", corner_state, performance,
            model=evaluation_model(markets), now=now,
        )
    except Exception:
        # Session comparison is presentation evidence only; never degrade the
        # performance snapshot or the trading cycle because its sidecar write failed.
        pass
    return performance


def _rotation_order(symbols: list[str], cycle_index: int) -> list[str]:
    """Round-robin market order so an over-budget cycle cannot starve a symbol."""
    ordered = sorted(symbols)
    if not ordered:
        return ordered
    offset = max(0, int(cycle_index) - 1) % len(ordered)
    return ordered[offset:] + ordered[:offset]


def _status_payload(
    g: GlobalConfig,
    ledger: PaperLedger,
    *,
    worker_state: str,
    cycle_index: int,
    now: float,
    eligible_symbols,
    candidate_count: int = 0,
    selected_count: int = 0,
    rejected_count: int = 0,
    strategy_ids=(),
    candidate_reason_codes=(),
    candidate_symbols=(),
    selected_symbols=(),
    skipped_reason_codes=(),
    signal_summary=None,
    worker_summary=None,
    frame_error_count: int = 0,
    arbitrage_candidate_count: int = 0,
    new_fill_count: int = 0,
    new_settlement_count: int = 0,
    error_codes=(),
    last_success_at: float | None = None,
    performance_summary=None,
    market_freshness: Mapping[str, Mapping[str, object]] | None = None,
):
    capital = D(str(g.trading.paper_capital_jpy))
    if signal_summary is None:
        signal_summary = {
            "candidate_count": candidate_count,
            "selected_count": selected_count,
            "rejected_count": rejected_count,
            "strategy_ids": sorted(set(strategy_ids)),
            "candidate_reason_codes": sorted(set(candidate_reason_codes)),
            "candidate_symbols": sorted(set(candidate_symbols)),
            "selected_symbols": sorted(set(selected_symbols)),
        }
    if worker_summary is None:
        worker_summary = {
            "cycle_index": int(cycle_index),
            "last_success_at": last_success_at,
            "next_cycle_at": float(now) + g.trading.interval_s,
            "frame_error_count": int(frame_error_count),
            "arbitrage_candidate_count": int(arbitrage_candidate_count),
            "new_fill_count": int(new_fill_count),
            "new_settlement_count": int(new_settlement_count),
            "error_codes": list(error_codes),
        }
    else:
        worker_summary = dict(worker_summary)
    try:
        backtest_warning = backtest_warning_state(g.state_dir / "trading", now=now)
    except Exception:
        backtest_warning = None
    if backtest_warning is None:
        worker_summary.pop("backtest_warning", None)
    else:
        worker_summary["backtest_warning"] = backtest_warning
    return build_public_status(
        worker_state=worker_state,
        last_cycle_at=now,
        eligible_symbols=eligible_symbols,
        capital_reference=capital,
        deployed_reference=ledger.deployed_reference(),
        open_positions=ledger.positions(),
        recent_fills=ledger.recent_fills(limit=20),
        skipped_reason_codes=list(skipped_reason_codes),
        signal_summary=signal_summary,
        worker_summary=worker_summary,
        performance_summary=performance_summary,
        market_freshness=market_freshness,
    )


def _run_arbitrage_phase(
    *,
    gateway: Any,
    markets,
    ledger: PaperLedger,
    event_path,
    now: float,
    observation_now_fn=time.time,
    book_top_store: OhlcvStore | None = None,
    recorded_symbols: set[str] | None = None,
) -> tuple[int, int, list[str]]:
    """Scan and persist complete public-data multi-leg observations."""
    triangle_symbols = find_triangle_symbols(markets)
    if not triangle_symbols:
        return 0, 0, []

    pending = []
    try:
        circuit_statuses = gateway.fetch_circuit_break_statuses(triangle_symbols)
        depth_books = gateway.fetch_depth_books(triangle_symbols, now=now, limit=BOOK_LIMIT)
        persisted, _record_error = _record_book_top_samples(book_top_store, depth_books)
        if recorded_symbols is not None:
            recorded_symbols.update(persisted)
        expected = set(triangle_symbols)
        if set(circuit_statuses) != expected or set(depth_books) != expected:
            raise ValueError("arbitrage public data set is incomplete")
        # Freshness must use a local clock sampled *after* all public fetches.
        # Exchange timestamps may legitimately advance while the requests are in flight.
        observed_at = float(observation_now_fn())
        top_books = {
            symbol: TopOfBook(
                symbol,
                book.bids[0].price,
                book.asks[0].price,
                book.as_of,
                bid_amount=book.bids[0].amount,
                ask_amount=book.asks[0].amount,
            )
            for symbol, book in depth_books.items()
        }
        routes = scan_triangular_arbitrage(
            markets, top_books, now=observed_at, min_net_edge_bps=ARB_MIN_EDGE_BPS
        )
        jpy_routes = [
            route for route in routes
            if "JPY" in {leg.from_asset for leg in route.legs}
        ]
        for route in jpy_routes:
            for amount in ARB_PROBE_JPY:
                result = simulate_multileg_settlement(
                    route, depth_books, markets, circuit_statuses,
                    start_amount=amount, start_asset="JPY", now=observed_at,
                )
                pending.append((
                    settlement_observation_id(
                        route, result, depth_books, circuit_statuses, markets
                    ),
                    result,
                    observed_at,
                ))
    except Exception:
        # Never persist a partial arbitrage observation set from a failed fetch/scan.
        return 0, 0, ["arbitrage_data_error"]

    new_count = 0
    for settlement_id, result, observed_at in pending:
        recorded = ledger.record_multileg_settlement(
            settlement_id, result, observed_at=observed_at
        )
        if append_public_event(event_path, build_settlement_event(recorded)):
            new_count += 1
    return len({item[1].route_id for item in pending}), new_count, []


def _carry_snapshot(
    payload: dict[str, object],
    seq: int | None,
    generated: float | None,
    freshness: dict,
    coverage: dict,
) -> None:
    """Keep the previous snapshot identity: old values are never republished
    as new. Only a successful market batch or ledger update advances it."""
    payload["snapshot_seq"] = seq
    payload["snapshot_generated_at"] = generated
    snapshot_id = _snapshot_identity(seq, generated)
    payload["snapshot_id"] = snapshot_id
    performance = payload.get("performance_summary")
    if isinstance(performance, dict):
        if snapshot_id is None:
            performance.pop("snapshot_id", None)
        else:
            performance["snapshot_id"] = snapshot_id
    payload["market_freshness"] = freshness
    payload["coverage"] = coverage
    payload["freshness_summary"] = freshness_summary_payload(freshness)


def _cap_reduced_buy(
    decision: AllocationDecision,
    market: MarketInfo | None,
    book_price: Decimal,
) -> tuple[AllocationDecision | None, str | None]:
    """Keep a book-priced buy inside the decision's reference notional cap.

    Allocation sizes the amount at the close.  When the executable book VWAP
    makes that amount exceed the risk-approved reference notional, recompute the
    amount at the book price (rounding down to the market step).  Anything below
    the exchange minimum cannot be traded at this price and is skipped.
    """
    if market is None:
        return decision, None
    if decision.amount * book_price <= decision.reference_notional:
        return decision, None
    raw_amount = decision.reference_notional / book_price
    step = market.amount_step
    amount = raw_amount if step is None or step <= 0 else (raw_amount // step) * step
    if amount <= 0:
        return None, "below_min_amount"
    if market.min_amount is not None and amount < market.min_amount:
        return None, "below_min_amount"
    if market.min_cost is not None and amount * book_price < market.min_cost:
        return None, "below_min_cost"
    if amount * book_price > decision.reference_notional:
        # The market step cannot reduce this order enough to respect the cap.
        return None, "below_min_amount"
    quote_notional = amount * decision.price
    if decision.quote_notional > 0:
        reference_notional = (
            quote_notional * decision.reference_notional / decision.quote_notional
        )
    else:
        reference_notional = quote_notional
    return replace(
        decision,
        amount=amount,
        quote_notional=quote_notional,
        reference_notional=reference_notional,
    ), None


def _record_book_top_samples(store: OhlcvStore | None, books) -> tuple[frozenset[str], bool]:
    """Best-effort spread evidence; persistence failure must never stop trading.

    Returns ``(persisted_symbols, record_error)`` so observability callers can
    distinguish a fetched book from evidence that actually reached SQLite.
    Trading callers intentionally ignore the result.
    """
    if store is None or not isinstance(books, dict) or not books:
        return frozenset(), False
    try:
        samples = spread_samples_from_books(books)
    except Exception:
        return frozenset(), False
    if not samples:
        return frozenset(), False
    try:
        written = store.record_book_tops(samples)
    except Exception:
        return frozenset(), True
    if written != len(samples):
        return frozenset(), False
    return frozenset(str(symbol) for symbol, _observed_at, _spread in samples), False


def _fetch_cycle_books(
    gateway: Any,
    symbols: list[str],
    *,
    now: float,
    limit: int = BOOK_LIMIT,
    book_top_store: OhlcvStore | None = None,
    recorded_symbols: set[str] | None = None,
) -> dict[str, object]:
    """Fetch one executable book per symbol, isolating each symbol's failure.

    ``fetch_depth_books`` is preferred so the fill can walk the visible 20
    levels instead of only the best bid/ask.  The real gateway raises for the
    whole batch when one symbol's book is malformed, so call it one symbol at a
    time: a bad book must not erase the other symbols' books.  Gateways without
    depth support fall back to the top-of-book method with the same per-symbol
    isolation.
    """
    fetch = getattr(gateway, "fetch_depth_books", None)
    if not callable(fetch):
        fetch = getattr(gateway, "fetch_top_books", None)
    if not callable(fetch):
        return {}
    def fetch_one(symbol: str):
        try:
            batch = fetch([symbol], now=now, limit=limit)
        except Exception:
            return symbol, None
        if not isinstance(batch, dict):
            return symbol, None
        book = batch.get(symbol)
        if book is None or getattr(book, "symbol", symbol) != symbol:
            return symbol, None
        return symbol, book

    ordered = sorted(set(symbols))
    workers = getattr(gateway, "fetch_book_workers", getattr(gateway, "max_workers", 1))
    try:
        workers = max(1, min(4, int(workers)))
    except (TypeError, ValueError):
        workers = 1
    if len(ordered) > 1 and workers > 1:
        with ThreadPoolExecutor(max_workers=min(workers, len(ordered))) as pool:
            rows = list(pool.map(fetch_one, ordered))
    else:
        rows = [fetch_one(symbol) for symbol in ordered]
    books = {symbol: book for symbol, book in rows if book is not None}
    persisted, _record_error = _record_book_top_samples(book_top_store, books)
    if recorded_symbols is not None:
        recorded_symbols.update(persisted)
    return books


def _fetch_book_top_sample(
    gateway: Any,
    symbol: str,
    *,
    now: float,
    book_top_store: OhlcvStore | None,
) -> tuple[dict[str, object], int, bool]:
    """Fetch and persist one sample, returning ``(books, recorded_count, record_error)``."""
    fetch = getattr(gateway, "fetch_top_books", None)
    if not callable(fetch):
        fetch = getattr(gateway, "fetch_depth_books", None)
    if not callable(fetch):
        return {}, 0, False
    try:
        batch = fetch([symbol], now=now, limit=1)
    except Exception:
        return {}, 0, False
    if not isinstance(batch, dict):
        return {}, 0, False
    book = batch.get(symbol)
    if book is None or getattr(book, "symbol", symbol) != symbol:
        return {}, 0, False
    books = {symbol: book}
    persisted, record_error = _record_book_top_samples(book_top_store, books)
    return books, len(persisted), record_error


def _book_top_rotation_symbol(symbols, *, now: float, interval_s: float = BOOK_TOP_ROTATION_S) -> str | None:
    """Choose one symbol by wall-clock minute, independent of trading activity."""
    ordered = sorted({str(symbol) for symbol in symbols if str(symbol).strip()})
    if not ordered or interval_s <= 0:
        return None
    slot = int(float(now) // float(interval_s))
    return ordered[slot % len(ordered)]


def _sample_book_top_rotation(
    gateway: Any,
    symbols,
    *,
    observation_now_fn,
    book_top_store: OhlcvStore | None,
    remaining_budget_s: float,
    recorded_symbols: set[str] | None = None,
    previous_rotation: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Persist one best-effort trade-independent spread sample per wall-clock minute.

    Rotation deliberately continues even for inactive/waiting-candidate slots.
    Their opportunistic fill-time evidence can stop exactly when spread evidence
    is most needed, so this sampler adds a small trade-independent series instead.
    The aggregate table still mixes provenance, so the series is less biased rather
    than strictly unbiased. Failures are reported in status but never degrade or
    alter trading.
    """
    sample_now = float(observation_now_fn())
    symbol = _book_top_rotation_symbol(symbols, now=sample_now)
    rotation_slot = int(sample_now // float(BOOK_TOP_ROTATION_S))
    payload: dict[str, object] = {
        "rotation_seconds": BOOK_TOP_ROTATION_S,
        "rotation_slot": rotation_slot,
        "symbol": symbol,
    }
    if symbol is None:
        payload["status"] = "empty"
        return payload
    previous_status = previous_rotation.get("status") if isinstance(previous_rotation, Mapping) else None
    previous_slot = previous_rotation.get("rotation_slot") if isinstance(previous_rotation, Mapping) else None
    if (type(previous_slot) is int and previous_slot == rotation_slot
            and isinstance(previous_status, str)
            and previous_status in _BOOK_TOP_ROTATION_THROTTLE_STATUSES):
        root_status = previous_status
        if previous_status == "throttled":
            nested_status = previous_rotation.get("previous_status")
            if (isinstance(nested_status, str)
                    and nested_status in _BOOK_TOP_ROTATION_THROTTLE_STATUSES
                    and nested_status != "throttled"):
                # A worker can cycle several times inside one wall-clock
                # minute.  Keep the first sampler outcome visible instead of
                # overwriting it with the throttle marker itself on cycle 3.
                root_status = nested_status
        payload["status"] = "throttled"
        payload["previous_status"] = root_status
        return payload
    if recorded_symbols is not None and symbol in recorded_symbols:
        payload["status"] = "already_recorded"
        return payload
    if book_top_store is None:
        payload["status"] = "store_unavailable"
        return payload
    if remaining_budget_s < BOOK_TOP_ROTATION_MIN_REMAINING_S:
        payload["status"] = "skipped_budget"
        return payload
    books, recorded_count, record_error = _fetch_book_top_sample(
        gateway,
        symbol,
        now=sample_now,
        book_top_store=book_top_store,
    )
    if symbol not in books:
        payload["status"] = "unavailable"
    elif record_error:
        payload["status"] = "record_error"
    elif recorded_count <= 0:
        payload["status"] = "not_persisted"
    else:
        payload["status"] = "sampled"
        payload["recorded_samples"] = recorded_count
        if recorded_symbols is not None:
            recorded_symbols.add(symbol)
    return payload


def _maker_trigger(order, frame, book) -> str | None:
    """How a resting maker BUY filled, or None (design 2026-12-03 M1).

    A buy limit fills only when the market traded STRICTLY below it after the
    order was placed: a 5m close of a bar that started strictly after both the
    placement second and the newest bar already observed at placement (the
    +1s clock skew in ``frame_from_ohlcv`` cannot count either), or the cycle's
    best ask.  An equal price never fills (queue position is unknown).
    The frames carry closes only, so a dip inside a bar that closed back above
    the limit is not counted (conservative).
    """
    limit = order.decision.price
    threshold = order.created_at
    if order.placed_bar_start is not None:
        threshold = max(threshold, float(order.placed_bar_start))
    if frame is not None:
        for stamp, close in zip(frame.timestamps, frame.closes):
            if float(stamp) > threshold and close < limit:
                return "close_through"
    top = best_bid_ask(book)
    if top is not None and top[1] < limit:
        return "ask_through"
    return None


def _maker_limit_decision(decision: AllocationDecision, market: MarketInfo | None,
                          limit: Decimal) -> tuple[AllocationDecision | None, str | None]:
    """The resting buy at ``limit``: the amount kept inside the decision's cap."""
    adjusted, reason = _cap_reduced_buy(decision, market, limit)
    if reason is not None or adjusted is None:
        return None, reason or "below_min_amount"
    # ``_cap_reduced_buy`` returns early when the amount fits the reference
    # cap, so the exchange minimums must be rechecked at the (lower) limit.
    if market is not None:
        if market.min_amount is not None and adjusted.amount < market.min_amount:
            return None, "below_min_amount"
        if market.min_cost is not None and adjusted.amount * limit < market.min_cost:
            return None, "below_min_cost"
    quote_notional = adjusted.amount * limit
    reference = (quote_notional * decision.reference_notional / decision.quote_notional
                 if decision.quote_notional > 0 else quote_notional)
    return replace(adjusted, price=limit, quote_notional=quote_notional,
                   reference_notional=reference), None


def _executable_buy(
    decision: AllocationDecision,
    *,
    book: object,
    frame: MarketFrame | None,
    market: MarketInfo | None,
    broker: PaperBroker,
) -> tuple[AllocationDecision | None, str | None]:
    """The buy decision after execution-cost adjustment, or why it cannot run.

    Allocation applies this check as each candidate is sized.  A candidate
    rejected here must not reserve this cycle's capital and starve lower-ranked
    liquid entries.
    """
    # The liquidity gate only ever blocks NEW BUYS.  A sell must stay executable
    # even in a wide or empty market.
    block = entry_block(book, frame)
    if block is not None:
        return None, block
    if paper_module.PAPER_ENTRY_EXECUTION == "maker":
        top = best_bid_ask(book)
        if top is None:
            return None, "maker_book_unavailable"
        placed, cap_reason = _maker_limit_decision(decision, market, top[0])
        if cap_reason is not None or placed is None:
            return None, cap_reason or "below_min_amount"
        sell_fee, _fee_source = paper_module.resolve_fee_rate(market, "sell")
        round_trip_cost = paper_module.paper_maker_round_trip_cost_bps(
            placed.amount, book=book, taker_fee_rate=sell_fee)
        if (round_trip_cost is not None
                and round_trip_cost > paper_module.MAX_ENTRY_ROUND_TRIP_COST_BPS):
            return None, "depth_cost_too_high"
        return placed, None
    try:
        cost = broker.resolve_cost(decision, book=book)
    except PaperFillSkipped as exc:
        return None, exc.reason_code
    adjusted, cap_reason = _cap_reduced_buy(decision, market, cost.vwap)
    if cap_reason is not None or adjusted is None:
        return None, cap_reason or "below_min_amount"
    return adjusted, None


def run_worker_cycle(
    g: GlobalConfig,
    *,
    gateway: Any,
    cycle_index: int,
    now: float,
    last_success_at: float | None = None,
    observation_now_fn=time.time,
    monotonic_fn=time.monotonic,
) -> WorkerCycleResult:
    """Run one public-data strategy cycle and persist only paper evidence.

    The cycle heartbeat preserves the last success snapshot; only a
    successful market batch (or ledger update) advances the snapshot
    sequence. Symbols share a monotonic fetch budget and rotate each cycle
    so an over-budget cycle degrades to partial coverage instead of
    blocking.
    """
    state_dir = g.state_dir / "trading"
    ledger = PaperLedger(state_dir / "paper.sqlite3")
    status_path = state_dir / "status.json"
    event_path = state_dir / "events.jsonl"
    previous = _read_previous_status(status_path)
    prev_seq, prev_generated, prev_freshness, prev_coverage = _preserved_snapshot(previous)
    previous_book_top_rotation = _preserved_summary(previous, "worker_summary").get("book_top_rotation")
    if not isinstance(previous_book_top_rotation, Mapping):
        previous_book_top_rotation = None
    market_cache = load_cache((state_dir / "market_cache.json"))
    prune_cache(market_cache, now=now)
    book_top_store = None
    try:
        book_top_store = OhlcvStore(ohlcv_db_path(g.state_dir))
    except Exception:
        book_top_store = None
    try:
        write_public_status(
            status_path,
            _heartbeat_payload(g, ledger, cycle_index=cycle_index, now=now, previous=previous),
        )

        try:
            markets = gateway.discover_markets()
        except Exception:
            markets = None
        if not isinstance(markets, dict) or not markets:
            prev_worker_summary = _preserved_summary(previous, "worker_summary")
            prev_worker_summary["cycle_index"] = int(cycle_index)
            prev_worker_summary["error_codes"] = ["market_discovery_error"]
            payload = _status_payload(
                g, ledger, worker_state="paper_worker_degraded", cycle_index=cycle_index,
                now=now, eligible_symbols=_preserved_symbols(previous),
                skipped_reason_codes=[],
                signal_summary=_preserved_summary(previous, "signal_summary") or None,
                worker_summary=prev_worker_summary,
                error_codes=("market_discovery_error",), last_success_at=last_success_at,
                performance_summary=_preserved_summary(previous, "performance_summary") or None,
                market_freshness=prev_freshness,
            )
            _carry_snapshot(payload, prev_seq, prev_generated, prev_freshness, prev_coverage)
            payload["heartbeat_at"] = float(now)
            write_public_status(status_path, payload)
            return WorkerCycleResult(
                cycle_index=cycle_index, worker_state="paper_worker_degraded",
                frame_error_count=0, candidate_count=0, selected_count=0,
                arbitrage_candidate_count=0, new_fill_count=0, new_settlement_count=0,
                error_codes=("market_discovery_error",), last_success_at=last_success_at,
            )

        ordered = _rotation_order([str(symbol) for symbol in markets], cycle_index)
        fetch_deadline = float(monotonic_fn()) + CYCLE_BUDGET_S
        book_recorded_symbols: set[str] = set()
        frames: dict[str, MarketFrame] = {}
        freshness: dict[str, dict[str, object]] = {}
        frame_error_count = 0
        attempted = 0
        budget_exceeded = False
        retry_symbols: list[str] = []
        frame_workers = getattr(gateway, "market_frame_workers", getattr(gateway, "max_workers", 1))
        try:
            frame_workers = max(1, min(4, int(frame_workers)))
        except (TypeError, ValueError):
            frame_workers = 1

        def accept_frame(symbol: str, batch) -> bool:
            nonlocal frame_error_count
            fetched_at = float(observation_now_fn())
            frame = batch.get(symbol) if isinstance(batch, dict) else None
            if not isinstance(frame, MarketFrame) or frame.symbol != symbol:
                raise ValueError("public frame missing or mismatched")
            assessment = assess_market_freshness(
                symbol, fetched_at=fetched_at, data_as_of=frame.as_of,
                timeframe_s=frame.timeframe_seconds,
                last_bar_start=frame.timestamps[-1] if frame.timestamps else None,
                now=now,
            )
            freshness[symbol] = assessment.payload()
            if assessment.quality != QUALITY_FRESH:
                frame_error_count += 1
                return False
            frames[symbol] = frame
            store_frames(
                market_cache, symbol, fetched_at=fetched_at, data_as_of=frame.as_of,
                last_bar_start=frame.timestamps[-1] if frame.timestamps else None,
                timeframe_s=frame.timeframe_seconds, last_close=str(frame.last_price),
                closes=[str(value) for value in frame.closes],
                timestamps=frame.timestamps, now=now,
            )
            return True

        def fetch_frame(symbol: str):
            try:
                return symbol, gateway.fetch_market_frames(
                    [symbol], timeframe=TIMEFRAME, limit=HISTORY_LIMIT, now=now
                ), None
            except Exception as exc:
                return symbol, None, exc

        def frame_pass(pass_symbols: list[str], *, retrying: bool) -> None:
            nonlocal attempted, budget_exceeded, frame_error_count
            if not pass_symbols:
                return
            if len(pass_symbols) > 1 and frame_workers > 1:
                width = min(frame_workers, len(pass_symbols))
                chunks = [pass_symbols[index:index + width]
                          for index in range(0, len(pass_symbols), width)]
            else:
                chunks = [[symbol] for symbol in pass_symbols]
            for chunk in chunks:
                if float(monotonic_fn()) >= fetch_deadline:
                    budget_exceeded = True
                    break
                if not retrying:
                    attempted += len(chunk)
                if len(chunk) > 1 and frame_workers > 1:
                    with ThreadPoolExecutor(max_workers=min(frame_workers, len(chunk))) as pool:
                        rows = list(pool.map(fetch_frame, chunk))
                else:
                    rows = [fetch_frame(symbol) for symbol in chunk]
                for symbol, batch, error in rows:
                    if error is None:
                        try:
                            accept_frame(symbol, batch)
                            continue
                        except Exception as exc:
                            error = exc
                    if retrying:
                        frame_error_count += 1
                        freshness[symbol] = assess_market_freshness(
                            symbol, fetched_at=None, data_as_of=None, timeframe_s=None,
                            last_bar_start=None, now=now, error="fetch_error",
                        ).payload()
                    else:
                        retry_symbols.append(symbol)

        frame_pass(ordered, retrying=False)
        # One bounded retry pass for symbols whose first fetch raised. A
        # transient gateway/HTTP hiccup is the common case; a symbol that keeps
        # failing is isolated (cached values are never reused for trading).
        frame_pass(retry_symbols, retrying=True)
        if budget_exceeded:
            for symbol in ordered[attempted:]:
                freshness[symbol] = assess_market_freshness(
                    symbol, fetched_at=None, data_as_of=None, timeframe_s=None,
                    last_bar_start=None, now=now, attempted=False,
                ).payload()
            for symbol in retry_symbols:
                if symbol not in freshness:
                    freshness[symbol] = assess_market_freshness(
                        symbol, fetched_at=None, data_as_of=None, timeframe_s=None,
                        last_bar_start=None, now=now, error="fetch_error",
                    ).payload()
                    frame_error_count += 1
        save_cache((state_dir / "market_cache.json"), market_cache)

        with experiment_lock(state_dir):
            # The improvement job may persist a tuned policy; load it once per
            # cycle. Missing/corrupt file falls back to the built-in default,
            # so behavior is unchanged until a policy is written.
            capital = D(str(g.trading.paper_capital_jpy))
            # A candidate may have changed while public fetches were in flight.
            # Attribute decisions to the local commit phase, not a timestamp
            # preceding the newly activated experiment.
            decision_now = max(float(now), float(observation_now_fn()))
            # Dedicated per-symbol slots (Issue #3623 §2.9). With none on disk
            # every slot_* value below is empty and the cycle is the plain
            # common-slot cycle. An unreadable layout blocks the common slot's
            # entries (assess raises) because that slot may own any symbol.
            slot_layout = read_slot_layout(state_dir)
            slots_in_use = bool(slot_layout.dedicated) or not slot_layout.ok
            common_slot = {"layout": slot_layout} if slots_in_use else {}
            dedicated_symbols = frozenset(slot_layout.dedicated)
            try:
                experiment_step = assess_experiment(
                    state_dir, capital_jpy=capital, now=decision_now, **common_slot)
            except Exception:
                experiment_step = ExperimentStep(None, None, False, "blocked", "control-error")
            slot_steps = (slot_runtime.assess_slots(
                state_dir, slot_layout, capital_jpy=capital, now=decision_now)
                if dedicated_symbols else {})
            planned_slot_keys = slot_runtime.planned_keys(slot_steps)
            policy = load_strategy_policy(state_dir)
            planned_experiment_key = experiment_key(get_active_experiment())

            def current_entry_key(symbol: str) -> str | None:
                """The experiment key a new buy of ``symbol`` would use now, or None."""
                step = slot_steps.get(symbol) if symbol in dedicated_symbols else experiment_step
                if step is None or not step.entries_allowed:
                    return None
                return experiment_key(step.active)

            # Resting maker buys (design 2026-12-03 M1) settle before any new decision.
            maker_counts = {"maker_filled": 0, "maker_expired": 0, "maker_cancelled": 0,
                            "maker_placed": 0}
            maker_fill_count = 0
            open_resting = ledger.open_resting_orders()
            if open_resting:
                maker_broker = PaperBroker(ledger, markets=markets)
                resting_books = _fetch_cycle_books(
                    gateway, sorted({order.decision.symbol for order in open_resting}),
                    now=decision_now, book_top_store=book_top_store,
                    recorded_symbols=book_recorded_symbols)
                for order in open_resting:
                    symbol = order.decision.symbol
                    if decision_now >= order.expires_at:
                        if ledger.close_resting_order(order.order_id, status="expired",
                                                      reason="ttl", now=decision_now):
                            maker_counts["maker_expired"] += 1
                        continue
                    if current_entry_key(symbol) != order.experiment_key:
                        if ledger.close_resting_order(order.order_id, status="cancelled",
                                                      reason="experiment_changed", now=decision_now):
                            maker_counts["maker_cancelled"] += 1
                        continue
                    trigger = _maker_trigger(order, frames.get(symbol), resting_books.get(symbol))
                    if trigger is None:
                        continue
                    fill = maker_broker.fill_maker(
                        order.decision, timestamp=decision_now, trigger=trigger,
                        placed_at=order.created_at, signal_context=order.signal_context,
                        resting_order_id=order.order_id)
                    if fill is None:
                        continue
                    maker_counts["maker_filled"] += 1
                    if append_public_event(event_path, build_fill_event(
                            fill, reason_context=order.signal_context)):
                        maker_fill_count += 1
            resting_by_symbol = {order.decision.symbol: order.order_id
                                 for order in ledger.open_resting_orders()}
            common_frames = frames if not dedicated_symbols else {
                symbol: frame for symbol, frame in frames.items() if symbol not in dedicated_symbols
            }
            candidates = tuple(scan_opportunities(common_frames, now=decision_now, policy=policy)) + tuple(
                scan_relative_value_opportunities(frames, markets, now=decision_now)
            )
            if not experiment_step.entries_allowed:
                candidates = tuple(item for item in candidates if item.symbol in dedicated_symbols)
            if dedicated_symbols:
                # A dedicated symbol's buys (its own rules or another strategy)
                # follow that slot's gate, not the common experiment's.
                candidates = tuple(
                    item for item in candidates
                    if item.symbol not in dedicated_symbols
                    or slot_runtime.entries_allowed(slot_steps, item.symbol)
                ) + slot_runtime.scan_slot_entries(frames, slot_steps, now=decision_now)
            cost_basis = ledger.position_cost_basis()
            # Missing experiment rules are not permission to use legacy exits.
            # A readable strategy can still close holdings when only evaluation
            # is unavailable; unknown strategy ownership needs recovery first.
            unknown_exit_policy = get_active_experiment() is None and experiment_step.reason_code in {
                "invalid-active", "control-invalid", "control-error",
            }
            # A slot with readable rules exits its own symbol. A slot still
            # waiting for its first experiment leaves the symbol to the common
            # rules that bought it; an unreadable slot is exited by nobody.
            slot_owned = slot_runtime.owned_symbols(slot_steps)
            slot_excluded = slot_owned | slot_runtime.unowned_symbols(slot_steps)
            common_basis = cost_basis if not slot_excluded else {
                symbol: basis for symbol, basis in cost_basis.items() if symbol not in slot_excluded
            }
            held_books = _fetch_cycle_books(
                gateway, sorted(cost_basis), now=decision_now,
                book_top_store=book_top_store,
                recorded_symbols=book_recorded_symbols,
            ) if cost_basis else {}
            exit_opportunities = () if unknown_exit_policy else scan_exit_opportunities(
                frames, common_basis, now=decision_now,
                books=held_books, markets=markets,
            )
            if slot_owned:
                exit_opportunities = tuple(exit_opportunities) + slot_runtime.scan_slot_exits(
                    frames, cost_basis, slot_steps, now=decision_now,
                    books=held_books, markets=markets)
            exit_symbols = {opportunity.symbol for opportunity in exit_opportunities}
            entries = tuple(
                opportunity for opportunity in candidates if opportunity.symbol not in exit_symbols
            )
            # Drop illiquid BUYS before capital allocation: otherwise a high-ranked
            # illiquid candidate can reserve this cycle's remaining budget and starve
            # a liquid one.  Exits are never filtered.  The spread part of
            # entry_block stays at fill time because it needs the book; fetching
            # books for every candidate here would multiply public API calls.
            entry_filter_codes: list[SkipReason] = []
            liquid_entries: list[Opportunity] = []
            for opportunity in entries:
                if opportunity.symbol in cost_basis:
                    entry_filter_codes.append(
                        SkipReason("position_open", symbol=opportunity.symbol, side="buy"))
                elif opportunity.symbol in resting_by_symbol:
                    entry_filter_codes.append(
                        SkipReason("resting_order_exists", symbol=opportunity.symbol, side="buy"))
                elif active_bar_fraction(frames.get(opportunity.symbol)) < MIN_ACTIVE_BAR_FRACTION:
                    entry_filter_codes.append(
                        SkipReason("illiquid", symbol=opportunity.symbol, side="buy"))
                else:
                    liquid_entries.append(opportunity)
            entries = tuple(liquid_entries)
            selection = (
                select_diversified_opportunities(
                    entries, frames, symbol_thresholds=slot_runtime.correlation_thresholds(slot_steps))
                if slot_owned else select_diversified_opportunities(entries, frames)
            )
            prices = {symbol: frame.last_price for symbol, frame in frames.items()}
            capital = D(str(g.trading.paper_capital_jpy))
            # Open resting maker buys hold their notional: never allocate it twice.
            deployed_before = ledger.deployed_reference() + ledger.resting_buy_reserved()
            available_jpy = max(D("0"), capital - deployed_before)
            broker = PaperBroker(ledger, markets=markets)
            books = dict(held_books)
            new_fill_count = maker_fill_count
            fill_skip_codes: list[SkipReason] = []
            # Execution-screen each buy at the moment it is sized.  A rejected
            # candidate commits no capital, and a book-price-reduced candidate
            # commits only its adjusted notional, so lower-ranked liquid entries
            # can use the remaining budget in the same allocation pass.
            def execution_screen(decision: AllocationDecision):
                if decision.symbol not in books:
                    books.update(_fetch_cycle_books(
                        gateway,
                        [decision.symbol],
                        now=decision_now,
                        book_top_store=book_top_store,
                        recorded_symbols=book_recorded_symbols,
                    ))
                try:
                    return _executable_buy(
                        decision,
                        book=books.get(decision.symbol),
                        frame=frames.get(decision.symbol),
                        market=markets.get(decision.symbol),
                        broker=broker,
                    )
                except Exception:
                    # The screen runs before any order commit.  A malformed public
                    # book must fail closed for this buy without blocking exits.
                    return None, "execution_screen_error"

            allocation = allocate_opportunities(
                exit_opportunities + selection.selected,
                markets=markets,
                prices=prices,
                quote_to_reference={"JPY": D("1")},
                available_quote={"JPY": available_jpy},
                capital_reference=capital,
                deployed_reference=deployed_before,
                available_base=ledger.positions(),
                policy=CapitalPolicy(),
                now=decision_now,
                buy_decision_filter=execution_screen,
            )
            # An exit can be decided from the close even when the first held-book
            # fetch failed.  Retry only those sell symbols before the fill pass:
            # a recovered book must be able to close risk in this same cycle.
            books.update(_fetch_cycle_books(
                gateway,
                [item.symbol for item in allocation.decisions
                 if item.side == "sell" and item.symbol not in books],
                now=decision_now,
                book_top_store=book_top_store,
                recorded_symbols=book_recorded_symbols,
            ))
            checked_entry_gate = False
            # Realized losses become known on exits. Recheck before any buys,
            # not after executing all orders precomputed for this cycle.
            decisions = tuple(item for item in allocation.decisions if item.side == "sell") + tuple(
                item for item in allocation.decisions if item.side != "sell"
            )
            for decision in decisions:
                if decision.side == "buy":
                    if not checked_entry_gate:
                        try:
                            experiment_step = assess_experiment(
                                state_dir, capital_jpy=capital, now=decision_now, **common_slot)
                        except Exception:
                            experiment_step = ExperimentStep(None, None, False, "blocked", "control-error")
                        if dedicated_symbols:
                            slot_steps = slot_runtime.assess_slots(
                                state_dir, slot_layout, capital_jpy=capital, now=decision_now)
                        checked_entry_gate = True
                    if decision.symbol in dedicated_symbols:
                        gate_step = slot_steps.get(decision.symbol)
                        gate_key = planned_slot_keys.get(decision.symbol)
                    else:
                        gate_step, gate_key = experiment_step, planned_experiment_key
                    if (gate_step is None or not gate_step.entries_allowed
                            or experiment_key(gate_step.active) != gate_key):
                        pop_reason_context(decision.opportunity_id)
                        continue
                # The per-opportunity reason context is the allowlisted "why" of the
                # order (observed signal vs threshold). Pop it once and persist it
                # with the fill as well as the public event.
                signal_context = pop_reason_context(decision.opportunity_id)
                book = books.get(decision.symbol)
                if decision.side == "sell" and decision.symbol in resting_by_symbol:
                    # An exit decided for the symbol withdraws its waiting maker buy first.
                    if ledger.close_resting_order(resting_by_symbol.pop(decision.symbol),
                                                  status="cancelled", reason="exit_decided",
                                                  now=decision_now):
                        maker_counts["maker_cancelled"] += 1
                if decision.side == "buy":
                    # Allocation has already screened and adjusted this exact buy
                    # against the same book snapshot.  Re-applying price-cap
                    # reduction here would compound the reduction.
                    if paper_module.PAPER_ENTRY_EXECUTION == "maker":
                        # Design 2026-12-03 M1: rest a maker limit at the best bid
                        # instead of taking the asks.  It fills in a later cycle only
                        # when the market trades strictly through it.
                        if decision.symbol in resting_by_symbol:
                            fill_skip_codes.append(SkipReason(
                                "resting_order_exists", symbol=decision.symbol, side="buy"))
                            continue
                        placed_frame = frames.get(decision.symbol)
                        order = ledger.place_resting_order(
                            decision, experiment_key=experiment_key(gate_step.active),
                            signal_context=signal_context, now=decision_now,
                            expires_at=decision_now + paper_module.MAKER_TTL_S,
                            placed_bar_start=(
                                float(placed_frame.timestamps[-1])
                                if placed_frame is not None and placed_frame.timestamps
                                else None))
                        if order is None:
                            # The same 5m-bar opportunity is already recorded
                            # (filled/cancelled resting order or a fill).
                            fill_skip_codes.append(SkipReason(
                                "already_ordered", symbol=decision.symbol, side="buy"))
                            continue
                        resting_by_symbol[decision.symbol] = order.order_id
                        maker_counts["maker_placed"] += 1
                        continue
                try:
                    fill = broker.fill(
                        decision, timestamp=decision_now, signal_context=signal_context,
                        book=book,
                    )
                except PaperFillSkipped as exc:
                    fill_skip_codes.append(
                        SkipReason(exc.reason_code, symbol=decision.symbol, side=decision.side))
                    continue
                if append_public_event(event_path, build_fill_event(fill, reason_context=signal_context)):
                    new_fill_count += 1

            # Re-evaluate committed fills in the same local critical section, so a
            # loss gate is durable immediately and a flat account can use a queued
            # candidate without waiting for another narration/LLM job.
            if get_active_experiment() is not None or experiment_step.status != "legacy":
                try:
                    experiment_step = assess_experiment(
                        state_dir, capital_jpy=capital, now=decision_now, **common_slot)
                except Exception:
                    experiment_step = ExperimentStep(None, None, False, "blocked", "control-error")
            if dedicated_symbols:
                slot_steps = slot_runtime.assess_slots(
                    state_dir, slot_layout, capital_jpy=capital, now=decision_now)

        errors: list[str] = []
        if frame_error_count:
            errors.append("frame_fetch_error")
        if budget_exceeded:
            errors.append("cycle_budget_exceeded")
        arbitrage_candidate_count = 0
        new_settlement_count = 0
        # The budget is checked at the arbitrage gate only: depth/circuit
        # fetches inside the phase are bounded per request by the gateway
        # transport timeout (ccxt), not preempted mid-phase.
        if float(monotonic_fn()) >= fetch_deadline:
            errors.append("arbitrage_skipped_budget")
        else:
            arbitrage_candidate_count, new_settlement_count, arbitrage_errors = _run_arbitrage_phase(
                gateway=gateway, markets=markets, ledger=ledger, event_path=event_path, now=now,
                observation_now_fn=observation_now_fn, book_top_store=book_top_store,
                recorded_symbols=book_recorded_symbols,
            )
            errors.extend(arbitrage_errors)
        book_top_rotation = _sample_book_top_rotation(
            gateway,
            markets.keys(),
            observation_now_fn=observation_now_fn,
            book_top_store=book_top_store,
            remaining_budget_s=fetch_deadline - float(monotonic_fn()),
            recorded_symbols=book_recorded_symbols,
            previous_rotation=previous_book_top_rotation,
        )
        rejected_codes = [item.reason_code for item in selection.rejected]
        skipped_codes = rejected_codes + [item.reason_code for item in allocation.skipped]
        skipped_codes.extend(fill_skip_codes)
        skipped_codes.extend(entry_filter_codes)
        if not experiment_step.entries_allowed:
            skipped_codes.append("experiment_" + experiment_step.reason_code)
        # Two distinct success notions (documented, not a contradiction):
        # - last_success_at: last fully-clean cycle (no errors). Monitoring use.
        # - snapshot_generated_at: last cycle that delivered a successful
        #   market batch or ledger update, including partial ones. Display use:
        #   a partial batch is still newer data than a frozen snapshot.
        success_at = last_success_at if errors else float(now)
        state = "paper_worker_degraded" if errors else "paper_worker_idle"
        snapshot_seq = prev_seq
        snapshot_generated = prev_generated
        if frames or new_fill_count or new_settlement_count:
            snapshot_seq = (prev_seq or 0) + 1
            snapshot_generated = float(now)
        coverage = {
            "attempted": attempted,
            "total": len(ordered),
            "carried_symbols": sorted(set(_preserved_symbols(previous)) - set(frames)),
            "budget_exceeded": budget_exceeded,
        }
        # The fill timestamps are sampled after market I/O, whereas `now`
        # is the cycle start.  A start-of-cycle valuation timestamp makes a
        # newly completed fill appear newer than the otherwise valid P/L mark
        # and hides it from the notification as "評価待ち".
        valuation_now = max(float(now), float(observation_now_fn()))
        cycle_worker_summary = {
            "cycle_index": int(cycle_index),
            "last_success_at": success_at,
            "next_cycle_at": float(now) + g.trading.interval_s,
            "frame_error_count": int(frame_error_count),
            "arbitrage_candidate_count": int(arbitrage_candidate_count),
            "new_fill_count": int(new_fill_count),
            "new_settlement_count": int(new_settlement_count),
            "error_codes": list(errors),
            "resting_order_count": len(ledger.open_resting_orders()),
            **maker_counts,
            "experiment_status": experiment_step.status,
            "experiment_reason_code": experiment_step.reason_code,
            "experiment_entries_allowed": experiment_step.entries_allowed,
            "book_top_rotation": book_top_rotation,
            # The experiment_* trio above describes the common slot only. Once
            # symbols move to dedicated slots these counts say how many there
            # are and how many symbols the common slot still trades.
            **slot_runtime.slot_summary(slot_steps, markets.keys(), invalid=not slot_layout.ok),
        }
        payload = _status_payload(
            g,
            ledger,
            worker_state=state,
            cycle_index=cycle_index,
            now=now,
            eligible_symbols=markets.keys(),
            candidate_count=len(candidates),
            selected_count=len(selection.selected),
            rejected_count=len(selection.rejected),
            strategy_ids=[item.strategy_id for item in candidates],
            candidate_reason_codes=[item.reason_code for item in candidates],
            candidate_symbols=[item.symbol for item in candidates],
            selected_symbols=[item.symbol for item in selection.selected],
            skipped_reason_codes=skipped_codes,
            worker_summary=cycle_worker_summary,
            performance_summary=_performance_summary(
                g,
                ledger,
                market_cache,
                now=valuation_now,
                fallback=_preserved_summary(previous, "performance_summary"),
                snapshot_id=_snapshot_identity(snapshot_seq, snapshot_generated),
                markets=markets,
            ),
            market_freshness=freshness,
        )
        payload["heartbeat_at"] = float(now)
        _carry_snapshot(payload, snapshot_seq, snapshot_generated, freshness, coverage)
        write_public_status(status_path, payload)
        return WorkerCycleResult(
            cycle_index=cycle_index,
            worker_state=state,
            frame_error_count=frame_error_count,
            candidate_count=len(candidates),
            selected_count=len(selection.selected),
            arbitrage_candidate_count=arbitrage_candidate_count,
            new_fill_count=new_fill_count,
            new_settlement_count=new_settlement_count,
            error_codes=tuple(errors),
            last_success_at=success_at,
        )
    finally:
        ledger.close()
        if book_top_store is not None:
            try:
                book_top_store.close()
            except Exception:
                pass

def _write_cycle_failure_status(
    g: GlobalConfig, *, cycle_index: int, now: float, last_success_at: float | None
) -> None:
    state_dir = g.state_dir / "trading"
    ledger = PaperLedger(state_dir / "paper.sqlite3")
    try:
        previous = _read_previous_status(state_dir / "status.json")
        seq, generated, freshness, _coverage = _preserved_snapshot(previous)
        prev_worker_summary = _preserved_summary(previous, "worker_summary")
        prev_worker_summary["cycle_index"] = int(cycle_index)
        prev_worker_summary["error_codes"] = ["worker_cycle_error"]
        payload = _status_payload(
            g, ledger, worker_state="paper_worker_degraded", cycle_index=cycle_index,
            now=now, eligible_symbols=_preserved_symbols(previous),
            skipped_reason_codes=[],
            signal_summary=_preserved_summary(previous, "signal_summary") or None,
            worker_summary=prev_worker_summary,
            error_codes=("worker_cycle_error",),
            last_success_at=last_success_at,
            performance_summary=_preserved_summary(previous, "performance_summary") or None,
            market_freshness=freshness,
        )
        _carry_snapshot(payload, seq, generated, freshness, {})
        payload["heartbeat_at"] = float(now)
        write_public_status(state_dir / "status.json", payload)
    finally:
        ledger.close()


def _default_gateway_factory():
    from .exchanges.bitbank_ccxt import BitbankPublicGateway

    return BitbankPublicGateway(timeout_ms=FETCH_TIMEOUT_S * 1000)


def run_paper_worker(
    g: GlobalConfig,
    *,
    gateway_factory=_default_gateway_factory,
    sleep_fn=time.sleep,
    now_fn=time.time,
    max_cycles: int | None = None,
) -> None:
    """Run paper cycles forever; `max_cycles` is only for deterministic tests."""
    if max_cycles is not None and (type(max_cycles) is not int or max_cycles <= 0):
        raise ValueError("max_cycles must be a positive integer or None")
    cycle_index = 0
    last_success_at: float | None = None
    gateway = None
    while True:
        cycle_index += 1
        started_at = float(now_fn())
        try:
            if gateway is None:
                gateway = gateway_factory()
            result = run_worker_cycle(
                g, gateway=gateway, cycle_index=cycle_index, now=started_at,
                last_success_at=last_success_at,
            )
            last_success_at = result.last_success_at
            if g.trading.notifications_enabled:
                try:
                    notification_at = float(now_fn())
                    deliver_pending_notifications(g, now=notification_at)
                except Exception:
                    # Viewer-output failures are isolated from market-data/trading cycles.
                    print("[trading] notification delivery error", flush=True)
        except Exception as exc:
            # Internal logs may contain public-endpoint exception text; public JSON never does.
            print(f"[trading] paper worker cycle error: {exc}", flush=True)
            gateway = None
            _write_cycle_failure_status(
                g, cycle_index=cycle_index, now=started_at, last_success_at=last_success_at
            )
        if max_cycles is not None and cycle_index >= max_cycles:
            return
        ended_at = float(now_fn())
        sleep_fn(max(0.0, float(g.trading.interval_s) - max(0.0, ended_at - started_at)))
