"""Pure historical replay and pre-PAPER gate evaluation for strategy experiments.

This module deliberately performs no network access and writes no files.  It
accepts complete 5-minute bars (normally loaded from :class:`OhlcvStore`) and
returns deterministic result objects.  The simulation is not a portfolio
reconstruction: each symbol is treated as one independent one-position lane,
so the result measures whether entry/exit rules had fee-inclusive edge.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import math
import random
import time
from typing import Callable, Iterable, Mapping, MutableMapping, Sequence

from .liquidity import ACTIVITY_BARS, MAX_ENTRY_SPREAD_BPS, MIN_ACTIVE_BAR_FRACTION
from .market_data import MarketFrame, MarketFrameError
from .models import MarketInfo
from .ohlcv_store import BAR_MS, OhlcvStore, day_start_ms
from .paper import MAKER_TTL_S
from .strategy_lab import (
    MAX_LOOKBACK,
    StrategyExperiment,
    scan_experiment_entries,
    scan_experiment_exits,
)

D = Decimal
BPS = D("10000")
BAR_SECONDS = 300
HISTORY_LIMIT = MAX_LOOKBACK + 1
DEFAULT_TIMEOUT_S = 120.0
BOOTSTRAP_ITERATIONS = 2000
BOOTSTRAP_LOWER_QUANTILE = D("0.20")
FALLBACK_SPREAD_BPS = D("20")
MIN_PROXY_SPREAD_BPS = D("2")
MIN_BOOK_TOP_ROWS_FOR_PROXY = 200
MIN_COMPLETE_DAYS = 44
OOS_DAYS = 14
MIN_IS_DAYS = MIN_COMPLETE_DAYS - OOS_DAYS
MAX_IS_LOOKBACK_DAYS = 74
COMMON_MIN_TRADES = 30
COMMON_MIN_SETTLED_DAYS = 10
SYMBOL_MIN_TRADES = 12
SYMBOL_MIN_SETTLED_DAYS = 8
MIN_NET_MEAN_BPS = D("10")
MAX_SYMBOL_PROFIT_CONCENTRATION = D("0.60")
TAKER_FEE_RATE = D("0.0012")
MIN_SLIPPAGE_RATE = D("0.0005")
MAKER_FILL_REBATE_RATE = D("0.0002")

BACKTEST_SCHEMA_VERSION = 1
FACTS_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class NormalizedBar:
    ts_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    utc_date: str

    def ohlcv_row(self) -> list[object]:
        return [self.ts_ms, self.open, self.high, self.low, self.close, self.volume]


@dataclass(frozen=True)
class BacktestTrade:
    symbol: str
    cost_model: str
    entry_rule_id: str
    exit_rule_id: str
    entry_at: float
    exit_at: float
    entry_reference_price: Decimal
    exit_reference_price: Decimal
    entry_price: Decimal
    exit_price: Decimal
    gross_bps: Decimal
    cost_bps: Decimal
    net_bps: Decimal
    forced_close: bool
    settle_date: str


@dataclass(frozen=True)
class PeriodStats:
    trades: int
    settled_days: int
    gross_mean_bps: Decimal | None
    cost_mean_bps: Decimal | None
    net_mean_bps: Decimal | None
    win_rate: Decimal | None
    forced_close: int
    low_touch_count: int
    low_only_count: int
    symbol_net_bps: Mapping[str, Decimal]
    day_net_bps: Mapping[str, Decimal]
    day_mean_net_bps: Mapping[str, Decimal]

    def payload(self) -> dict[str, object]:
        return {
            "trades": self.trades,
            "settled_days": self.settled_days,
            "gross_mean_bps": _decimal_or_none(self.gross_mean_bps),
            "cost_mean_bps": _decimal_or_none(self.cost_mean_bps),
            "net_mean_bps": _decimal_or_none(self.net_mean_bps),
            "win_rate": _decimal_or_none(self.win_rate),
            "forced_close": self.forced_close,
            "low_touch_count": self.low_touch_count,
            "low_only_count": self.low_only_count,
            "symbol_net_bps": {key: _decimal_or_none(value) for key, value in sorted(self.symbol_net_bps.items())},
            "day_net_bps": {key: _decimal_or_none(value) for key, value in sorted(self.day_net_bps.items())},
        }


@dataclass(frozen=True)
class GateDetail:
    gate: str
    passed: bool
    reason_code: str | None
    detail: str = ""


@dataclass(frozen=True)
class BacktestResult:
    experiment_id: str
    scope: str
    symbols: tuple[str, ...]
    decision: str  # accepted | rejected | unavailable | timeout
    reason_code: str | None
    gate_allows_candidate: bool
    cost_model: str
    is_stats: PeriodStats | None
    oos_stats: PeriodStats | None
    spread_2x_stats: PeriodStats | None
    comparison_v3_stats: PeriodStats | None
    bootstrap_lower_bound_bps: Decimal | None
    bootstrap_iterations: int
    best_day_removed_mean_bps: Decimal | None
    profit_concentration: Decimal | None
    is_days: int
    oos_days: int
    is_range: tuple[str, str] | None
    oos_range: tuple[str, str] | None
    spread_bps: Mapping[str, Decimal]
    spread_sources: Mapping[str, str]
    gates: tuple[GateDetail, ...]
    # ``trades`` is the backward-friendly alias for IS trades.  The explicit
    # period fields are the canonical representation for offline comparison.
    trades: tuple[BacktestTrade, ...]
    is_trades: tuple[BacktestTrade, ...]
    oos_trades: tuple[BacktestTrade, ...]
    oos_reason_code: str | None

    def payload(self, *, include_trades: bool = True) -> dict[str, object]:
        """JSON-safe internal representation for the private result store."""
        payload: dict[str, object] = {
            "schema_version": BACKTEST_SCHEMA_VERSION,
            "experiment_id": self.experiment_id,
            "scope": self.scope,
            "symbols": list(self.symbols),
            "decision": self.decision,
            "reason_code": self.reason_code,
            "gate_allows_candidate": self.gate_allows_candidate,
            "cost_model": self.cost_model,
            "is_days": self.is_days,
            "oos_days": self.oos_days,
            "is_range": list(self.is_range) if self.is_range else None,
            "oos_range": list(self.oos_range) if self.oos_range else None,
            "is_stats": self.is_stats.payload() if self.is_stats else None,
            "oos_stats": self.oos_stats.payload() if self.oos_stats else None,
            "spread_2x_stats": self.spread_2x_stats.payload() if self.spread_2x_stats else None,
            "comparison_v3_stats": self.comparison_v3_stats.payload() if self.comparison_v3_stats else None,
            "bootstrap_lower_bound_bps": _decimal_or_none(self.bootstrap_lower_bound_bps),
            "bootstrap_iterations": self.bootstrap_iterations,
            "best_day_removed_mean_bps": _decimal_or_none(self.best_day_removed_mean_bps),
            "profit_concentration": _decimal_or_none(self.profit_concentration),
            "spread_bps": {key: _decimal_or_none(value) for key, value in sorted(self.spread_bps.items())},
            "spread_sources": dict(sorted(self.spread_sources.items())),
            "oos_reason_code": self.oos_reason_code,
            "gates": [
                {"gate": gate.gate, "passed": gate.passed, "reason_code": gate.reason_code, "detail": gate.detail}
                for gate in self.gates
            ],
        }
        if include_trades:
            payload["trades"] = [_trade_payload(trade) for trade in self.trades]
            payload["is_trades"] = [_trade_payload(trade) for trade in self.is_trades]
            payload["oos_trades"] = [_trade_payload(trade) for trade in self.oos_trades]
        return payload


@dataclass(frozen=True)
class _Window:
    start_ms: int
    end_ms: int
    start_date: str
    end_date: str


@dataclass(frozen=True)
class _PreparedSymbol:
    symbol: str
    bars: tuple[NormalizedBar, ...]
    is_window: _Window
    oos_window: _Window
    is_days: int
    oos_days: int


def make_replay_window(start_ms: object, end_ms: object) -> _Window:
    """Build a validated millisecond window for offline replay callers.

    The bounds are bar-start timestamps, with ``end_ms`` exclusive.  Date
    labels are informational UTC bounds; simulations compare only the integer
    millisecond bounds.
    """
    try:
        start = int(start_ms)
        end = int(end_ms)
    except (TypeError, ValueError) as exc:
        raise ValueError("replay window bounds must be integer milliseconds") from exc
    if start < 0 or end < start:
        raise ValueError("replay window must satisfy 0 <= start_ms <= end_ms")
    start_date = datetime.fromtimestamp(start / 1000, tz=timezone.utc).date().isoformat()
    end_label_ms = max(start, end - 1)
    end_date = datetime.fromtimestamp(end_label_ms / 1000, tz=timezone.utc).date().isoformat()
    return _Window(start, end, start_date, end_date)


@dataclass(frozen=True)
class _SyntheticBook:
    bid: Decimal
    ask: Decimal
    bid_amount: Decimal = D("1000000000")
    ask_amount: Decimal = D("1000000000")


def _decimal_or_none(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _trade_payload(trade: BacktestTrade) -> dict[str, object]:
    return {
        "symbol": trade.symbol,
        "cost_model": trade.cost_model,
        "entry_rule_id": trade.entry_rule_id,
        "exit_rule_id": trade.exit_rule_id,
        "entry_at": trade.entry_at,
        "exit_at": trade.exit_at,
        "entry_reference_price": str(trade.entry_reference_price),
        "exit_reference_price": str(trade.exit_reference_price),
        "entry_price": str(trade.entry_price),
        "exit_price": str(trade.exit_price),
        "gross_bps": _decimal_or_none(trade.gross_bps),
        "cost_bps": _decimal_or_none(trade.cost_bps),
        "net_bps": _decimal_or_none(trade.net_bps),
        "forced_close": trade.forced_close,
        "settle_date": trade.settle_date,
    }


def _as_decimal(value: object, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite decimal")
    try:
        result = value if isinstance(value, Decimal) else D(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite decimal") from exc
    if not result.is_finite():
        raise ValueError(f"{name} must be a finite decimal")
    return result


def normalize_bars(rows: Iterable[object]) -> tuple[NormalizedBar, ...]:
    """Validate and order caller-supplied complete bars without mutating them."""
    result: list[NormalizedBar] = []
    seen: set[int] = set()
    for row in rows:
        if isinstance(row, NormalizedBar):
            bar = row
        else:
            if isinstance(row, Mapping):
                values = [row.get("ts_ms"), row.get("open"), row.get("high"), row.get("low"), row.get("close"), row.get("volume")]
                utc_date = str(row.get("utc_date") or "")
            elif isinstance(row, Sequence) and not isinstance(row, (str, bytes)) and len(row) >= 6:
                values = list(row[:6])
                utc_date = ""
            else:
                continue
            try:
                ts_float = float(values[0])
                if not math.isfinite(ts_float) or ts_float < 0 or ts_float != int(ts_float):
                    continue
                ts_ms = int(ts_float)
                open_, high, low, close, volume = (_as_decimal(item, "bar value") for item in values[1:6])
            except (TypeError, ValueError):
                continue
            if min(open_, high, low, close) <= 0 or volume < 0:
                continue
            if not (low <= open_ <= high and low <= close <= high):
                continue
            if not utc_date:
                utc_date = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date().isoformat()
            bar = NormalizedBar(ts_ms, open_, high, low, close, volume, utc_date)
        if bar.ts_ms in seen:
            continue
        seen.add(bar.ts_ms)
        result.append(bar)
    return tuple(sorted(result, key=lambda item: item.ts_ms))


def _valid_nonnegative_decimal_values(values: Iterable[object]) -> list[Decimal]:
    """Parse proxy evidence rows, dropping malformed and negative samples."""
    clean: list[Decimal] = []
    for value in values:
        try:
            number = _as_decimal(value, "percentile input")
        except ValueError:
            continue
        if number >= 0:
            clean.append(number)
    return clean


def _percentile_75_from_clean(clean: list[Decimal]) -> Decimal | None:
    if not clean:
        return None
    ordered = sorted(clean)
    index = max(0, math.ceil(D("0.75") * len(ordered)) - 1)
    return ordered[index]


def percentile_75_nearest_rank(values: Iterable[object]) -> Decimal | None:
    """Conservative nearest-rank 75th percentile used for spread proxies."""
    return _percentile_75_from_clean(_valid_nonnegative_decimal_values(values))


def resolve_proxy_spread_bps(
    *,
    book_top_medians: Iterable[object] = (),
    paper_fill_spreads: Iterable[object] = (),
) -> tuple[Decimal, str]:
    """Resolve the symbol proxy by the documented priority and floor it at 2 bps.

    Book-top rows are opportunistic observations rather than a continuous
    sampler.  A handful of rows can therefore make an illiquid symbol look
    artificially tight; below the evidence threshold the proxy is raised at
    least to the fixed fallback, while genuinely wide observations remain wide.
    When the book evidence itself is sparse, paper-fill evidence may only
    widen the proxy, never hide a wide book observation.
    """
    book_values = tuple(book_top_medians)
    clean_book_values = _valid_nonnegative_decimal_values(book_values)
    book_value = _percentile_75_from_clean(clean_book_values)
    if book_value is not None:
        value = max(book_value, MIN_PROXY_SPREAD_BPS)
        # Liquidity evidence is counted only after validation.  A long row of
        # malformed/negative samples plus one valid tight median is still a
        # sparse book and must not bypass the conservative fallback floor.
        if len(clean_book_values) >= MIN_BOOK_TOP_ROWS_FOR_PROXY:
            return value, "book_top_5m"
        fill_value = percentile_75_nearest_rank(paper_fill_spreads)
        candidates = [value, FALLBACK_SPREAD_BPS]
        if fill_value is not None:
            candidates.append(max(fill_value, MIN_PROXY_SPREAD_BPS))
        return max(candidates), "book_top_5m_sparse"
    fill_value = percentile_75_nearest_rank(paper_fill_spreads)
    if fill_value is not None:
        return max(fill_value, MIN_PROXY_SPREAD_BPS), "paper_fills"
    return FALLBACK_SPREAD_BPS, "fixed_fallback"


def spread_samples_from_cost_contexts(rows: Iterable[object]) -> tuple[Decimal, ...]:
    """Extract positive ``cost_context.spread_bps`` values from decoded fill rows.

    The pure engine does not open the PAPER ledger.  PR4/offline tooling can
    pass decoded rows (or already-extracted cost-context mappings) here and feed
    the result into :func:`resolve_proxy_spread_bps`; malformed or legacy rows
    without cost context are ignored rather than guessed.
    """
    values: list[Decimal] = []
    for row in rows:
        context: object = row
        if isinstance(row, Mapping) and "cost_context" in row:
            context = row.get("cost_context")
        if not isinstance(context, Mapping) or "spread_bps" not in context:
            continue
        try:
            value = _as_decimal(context.get("spread_bps"), "cost_context.spread_bps")
        except ValueError:
            continue
        if value >= 0:
            values.append(value)
    return tuple(values)


def store_proxy_spread_bps(
    store: OhlcvStore,
    symbol: str,
    *,
    reference_ts_ms: int | None = None,
    paper_fill_spreads: Iterable[object] = (),
) -> tuple[Decimal, str]:
    """Read the recent 30-day book-top spread samples and apply the fallback chain."""
    if reference_ts_ms is None:
        # The store only exposes bounded range reads; use the newest aggregate
        # when the caller did not supply the replay horizon.
        rows = store.book_tops_between(symbol, 0, 9_999_999_999_999)
        reference_ts_ms = rows[-1].ts_ms if rows else 0
    start = max(0, int(reference_ts_ms) - 30 * 86400 * 1000)
    rows = store.book_tops_between(symbol, start, int(reference_ts_ms)) if reference_ts_ms else []
    return resolve_proxy_spread_bps(
        book_top_medians=(row.spread_bps_median for row in rows),
        paper_fill_spreads=paper_fill_spreads,
    )


def spread_rate(spread_bps: object) -> Decimal:
    return _as_decimal(spread_bps, "spread_bps") / BPS


def maker_limit_price(close: object, spread_bps: object) -> Decimal:
    price = _as_decimal(close, "close")
    return price * (D("1") - spread_rate(spread_bps) / D("2"))


def maker_fill_price(limit: object) -> Decimal:
    # A negative maker fee (rebate) lowers the effective acquisition cost.
    return _as_decimal(limit, "limit") * (D("1") - MAKER_FILL_REBATE_RATE)


def v3_buy_execution_price(close: object, spread_bps: object) -> Decimal:
    price = _as_decimal(close, "close")
    slippage = max(spread_rate(spread_bps) / D("2"), MIN_SLIPPAGE_RATE)
    return price * (D("1") + slippage) * (D("1") + TAKER_FEE_RATE)


def sell_execution_price(close: object, spread_bps: object) -> Decimal:
    price = _as_decimal(close, "close")
    slippage = max(spread_rate(spread_bps) / D("2"), MIN_SLIPPAGE_RATE)
    return price * (D("1") - slippage) * (D("1") - TAKER_FEE_RATE)


def _market_for_synthetic_book(symbol: str) -> MarketInfo:
    base, quote = (symbol.split("/", 1) + ["JPY"])[:2] if "/" in symbol else (symbol, "JPY")
    return MarketInfo(
        symbol=symbol,
        base=base,
        quote=quote,
        spot=True,
        active=True,
        taker_fee_rate_quote=TAKER_FEE_RATE,
    )


def _sell_valuation_book(close: Decimal, spread_bps: Decimal) -> _SyntheticBook:
    slippage = max(spread_rate(spread_bps) / D("2"), MIN_SLIPPAGE_RATE)
    bid = close * (D("1") - slippage)
    # The ask side is present only to satisfy the generic book shape; sells
    # walk bids and never use it.
    return _SyntheticBook(bid=bid, ask=max(bid, close))


def replay_frame(symbol: str, bars: Sequence[NormalizedBar], end_index: int) -> MarketFrame:
    """Build exactly the 25-bar past-only frame visible at one bar close."""
    start = max(0, end_index - HISTORY_LIMIT + 1)
    window = bars[start:end_index + 1]
    # ``load_complete_symbol_bars`` concatenates only complete UTC days, so a
    # missing day leaves a multi-day hole between neighbouring bars.  A frame
    # that spans such a hole would feed lookback indicators production-impossible
    # inputs, so the window must be one unbroken run of 5-minute bars.
    for previous, current in zip(window, window[1:]):
        if current.ts_ms - previous.ts_ms != BAR_MS:
            raise MarketFrameError(f"{symbol} history contains a non-contiguous gap")
    # ``NormalizedBar`` rows were already decimal-validated and ordered by
    # ``normalize_bars``; the contiguous-window check above is the freshness/
    # monotonicity invariant this replay depends on.  Construct the immutable
    # frame directly instead of re-decimalizing the same 25 rows for every
    # IS/OOS/stress pass.  OHLCV timestamps remain bucket-start seconds, exactly
    # as ``frame_from_ohlcv`` exposed them.
    return MarketFrame(
        symbol=str(symbol),
        timeframe_seconds=BAR_SECONDS,
        timestamps=tuple(bar.ts_ms / 1000.0 for bar in window),
        closes=tuple(bar.close for bar in window),
        volumes=tuple(bar.volume for bar in window),
    )


def _date_for_ts_ms(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date().isoformat()


def _next_day_ms(day_ms: int) -> int:
    return int(day_ms + 86400 * 1000)


def _prepare_symbol(symbol: str, rows: Iterable[object]) -> _PreparedSymbol | None:
    bars = normalize_bars(rows)
    complete_dates = sorted({bar.utc_date for bar in bars})
    if not bars or not complete_dates:
        return None
    last_day = complete_dates[-1]
    end_ms = _next_day_ms(day_start_ms(last_day))
    oos_start_ms = end_ms - OOS_DAYS * 86400 * 1000
    is_start_ms = end_ms - MAX_IS_LOOKBACK_DAYS * 86400 * 1000
    is_end_ms = oos_start_ms
    relevant_days = len({
        bar.utc_date for bar in bars
        if is_start_ms <= bar.ts_ms < end_ms
    })
    is_days = len({
        bar.utc_date for bar in bars
        if is_start_ms <= bar.ts_ms < is_end_ms
    })
    oos_days = len({
        bar.utc_date for bar in bars
        if oos_start_ms <= bar.ts_ms < end_ms
    })
    # The design requires a full 14-day OOS horizon plus at least 30 complete
    # IS days (44 complete days in total).  A symbol whose recent days are
    # missing must be unavailable rather than rejected by G6, otherwise a
    # single surviving OOS day would masquerade as an insufficient sample.
    if relevant_days < MIN_COMPLETE_DAYS or is_days < MIN_IS_DAYS or oos_days < OOS_DAYS:
        return None
    # ``make_replay_window`` labels ``end_ms`` (exclusive) by the last included
    # day, keeping is_range/oos_range consistent with every other replay caller.
    return _PreparedSymbol(
        symbol=str(symbol),
        bars=bars,
        is_window=make_replay_window(is_start_ms, is_end_ms),
        oos_window=make_replay_window(oos_start_ms, end_ms),
        is_days=is_days,
        oos_days=oos_days,
    )


def load_complete_symbol_bars(store: OhlcvStore, symbol: str) -> tuple[dict[str, object], ...]:
    """Load every bar belonging to days explicitly marked complete."""
    days = store.complete_days(symbol, "1970-01-01", "2999-12-31")
    rows: list[dict[str, object]] = []
    for utc_date in days:
        rows.extend(store.bars_for_day(symbol, utc_date))
    return tuple(rows)


def _deadline_exceeded(clock: Callable[[], float], started: float, timeout_s: float | None) -> bool:
    return timeout_s is not None and float(clock()) - started > float(timeout_s)


def simulate_symbol(
    bars_input: Iterable[object],
    spec: StrategyExperiment,
    *,
    symbol: str,
    spread_bps: object,
    window: _Window | None = None,
    cost_model: str = "v4",
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
    entry_scan_cache: MutableMapping[int, str | None] | None = None,
) -> tuple[tuple[BacktestTrade, ...], int, int, bool]:
    """Replay one symbol inside ``window`` (or all bars when omitted).

    Returns ``(trades, low_touch_count, low_only_count, timed_out)``.  The
    timeout is cooperative and checked at deterministic bar boundaries; no
    partial trade is fabricated after it fires.  ``entry_scan_cache`` is a
    per-symbol/per-spec memo of the first matching entry rule at each bar;
    callers must not share it across different bars or experiments.
    """
    started = float(clock())
    bars = normalize_bars(bars_input)
    spread = max(_as_decimal(spread_bps, "spread_bps"), MIN_PROXY_SPREAD_BPS)
    model = str(cost_model).lower()
    if model not in {"v4", "v3"}:
        raise ValueError("cost_model must be v4 or v3")
    if window is None and bars:
        window = _Window(bars[0].ts_ms, bars[-1].ts_ms + BAR_MS, _date_for_ts_ms(bars[0].ts_ms), _date_for_ts_ms(bars[-1].ts_ms + BAR_MS))
    if window is None:
        return (), 0, 0, False

    trades: list[BacktestTrade] = []
    low_touch_count = 0
    low_only_count = 0
    position: dict[str, object] | None = None
    pending: dict[str, object] | None = None
    timed_out = False

    # Contiguity and activity are deterministic properties of the normalized
    # bar sequence.  Compute them once in O(n) instead of rescanning the same
    # 24/25-bar window for every IS, OOS, v3-comparison and spread-stress pass.
    contiguous_lengths: list[int] = []
    active_counts: list[int] = []
    contiguous_length = 0
    active_count = 0
    for index, item in enumerate(bars):
        if index and item.ts_ms - bars[index - 1].ts_ms == BAR_MS:
            contiguous_length += 1
        else:
            contiguous_length = 1
        contiguous_lengths.append(contiguous_length)
        active_count += 1 if item.volume > 0 else 0
        if index >= ACTIVITY_BARS:
            active_count -= 1 if bars[index - ACTIVITY_BARS].volume > 0 else 0
        active_counts.append(active_count)

    def finish_position(
        *,
        bar: NormalizedBar,
        exit_rule_id: str,
        forced: bool,
        exit_at: float,
    ) -> None:
        nonlocal position
        assert position is not None
        entry_reference = position["entry_reference_price"]
        entry_price = position["entry_price"]
        exit_reference = bar.close
        exit_price = sell_execution_price(bar.close, spread)
        gross = (exit_reference / entry_reference - D("1")) * BPS
        net = (exit_price / entry_price - D("1")) * BPS
        trades.append(BacktestTrade(
            symbol=str(symbol),
            cost_model=model,
            entry_rule_id=str(position["entry_rule_id"]),
            exit_rule_id=exit_rule_id,
            entry_at=float(position["entry_at"]),
            exit_at=float(exit_at),
            entry_reference_price=entry_reference,
            exit_reference_price=exit_reference,
            entry_price=entry_price,
            exit_price=exit_price,
            gross_bps=gross,
            cost_bps=gross - net,
            net_bps=net,
            forced_close=forced,
            settle_date=bar.utc_date,
        ))
        position = None

    for index, bar in enumerate(bars):
        if _deadline_exceeded(clock, started, timeout_s):
            timed_out = True
            break
        bar_close_at = bar.ts_ms / 1000.0 + BAR_SECONDS
        if bar.ts_ms >= window.end_ms:
            break
        in_window = window.start_ms <= bar.ts_ms < window.end_ms
        if not in_window:
            continue
        if index + 1 < HISTORY_LIMIT:
            continue
        # ``replay_frame`` rejects a 25-bar window containing a UTC-day hole.
        # The precomputed run length is the same predicate, and knowing it up
        # front lets cache-hit passes avoid constructing thousands of frames
        # whose only use was an entry scan that is already memoized.
        if contiguous_lengths[index] < HISTORY_LIMIT:
            continue
        frame: MarketFrame | None = None

        def current_frame() -> MarketFrame:
            nonlocal frame
            if frame is None:
                start = index - HISTORY_LIMIT + 1
                replay_window = bars[start:index + 1]
                frame = MarketFrame(
                    symbol=str(symbol),
                    timeframe_seconds=BAR_SECONDS,
                    timestamps=tuple(item.ts_ms / 1000.0 for item in replay_window),
                    closes=tuple(item.close for item in replay_window),
                    volumes=tuple(item.volume for item in replay_window),
                )
            return frame

        # Exits are evaluated before new entry logic, matching the worker's
        # close-first safety posture.  No same-bar exit is possible for a buy
        # that only becomes filled later in this iteration.
        if position is not None:
            book = _sell_valuation_book(bar.close, spread)
            markets = {str(symbol): _market_for_synthetic_book(str(symbol))}
            books = {str(symbol): book}
            cost_basis = {str(symbol): (D("1"), position["entry_price"], position["entry_at"])}
            exits = scan_experiment_exits(
                {str(symbol): current_frame()}, cost_basis, spec, now=bar_close_at, books=books, markets=markets
            )
            if exits.opportunities:
                chosen = exits.opportunities[0]
                exit_rule_id = chosen.strategy_id.split(":")[-1]
                finish_position(bar=bar, exit_rule_id=exit_rule_id, forced=False, exit_at=bar_close_at)
                continue

        if position is None and pending is not None:
            if bar_close_at > float(pending["deadline_at"]):
                # A touch after the TTL is not evidence for this order: the
                # resting limit no longer exists and must not fill or affect
                # the optimistic low-touch reference counters.
                if pending["low_counted"]:
                    low_only_count += 1
                pending = None
            else:
                touched_by_low = bar.low < pending["limit"]
                if touched_by_low and not pending["low_counted"]:
                    low_touch_count += 1
                    pending["low_counted"] = True
                if bar.close < pending["limit"]:
                    limit = pending["limit"]
                    position = {
                        "entry_reference_price": limit,
                        "entry_price": maker_fill_price(limit),
                        "entry_at": bar_close_at,
                        "entry_rule_id": str(pending["entry_rule_id"]),
                    }
                    pending = None
                    continue

        if position is None and pending is None:
            if spread > MAX_ENTRY_SPREAD_BPS:
                continue
            # At this point the replay window always has exactly HISTORY_LIMIT
            # bars; active_bar_fraction() inspects the newest ACTIVITY_BARS of
            # those volumes.  Normalized volumes are already finite Decimals,
            # so this rolling count is the same value without another window scan.
            if D(active_counts[index]) / D(ACTIVITY_BARS) < MIN_ACTIVE_BAR_FRACTION:
                continue
            if entry_scan_cache is not None and index in entry_scan_cache:
                entry_rule_id = entry_scan_cache[index]
            else:
                entries = scan_experiment_entries({str(symbol): current_frame()}, spec, now=bar_close_at)
                entry_rule_id = (
                    entries.opportunities[0].strategy_id.split(":")[-1]
                    if entries.opportunities else None
                )
                if entry_scan_cache is not None:
                    entry_scan_cache[index] = entry_rule_id
            if entry_rule_id is None:
                continue
            if model == "v3":
                position = {
                    "entry_reference_price": bar.close,
                    "entry_price": v3_buy_execution_price(bar.close, spread),
                    "entry_at": bar_close_at,
                    "entry_rule_id": entry_rule_id,
                }
            else:
                limit = maker_limit_price(bar.close, spread)
                pending = {
                    "limit": limit,
                    "created_at": bar_close_at,
                    "deadline_at": bar_close_at + MAKER_TTL_S,
                    "entry_rule_id": entry_rule_id,
                    "low_counted": False,
                }

    if not timed_out and position is not None:
        # The position is marked at the final bar inside the evaluation window
        # using the normal taker sell cost.  It remains part of every gate so
        # favourable open positions cannot be hidden past the horizon.
        closing_index = max(
            (index for index, item in enumerate(bars) if window.start_ms <= item.ts_ms < window.end_ms),
            default=None,
        )
        if closing_index is not None:
            final_bar = bars[closing_index]
            finish_position(
                bar=final_bar,
                exit_rule_id="forced_close",
                forced=True,
                exit_at=final_bar.ts_ms / 1000.0 + BAR_SECONDS,
            )
    return tuple(trades), low_touch_count, low_only_count, timed_out


def summarize_trades(
    trades: Sequence[BacktestTrade],
    *,
    low_touch_count: int = 0,
    low_only_count: int = 0,
) -> PeriodStats:
    count = len(trades)
    if count:
        gross_mean = sum((trade.gross_bps for trade in trades), D("0")) / D(count)
        cost_mean = sum((trade.cost_bps for trade in trades), D("0")) / D(count)
        net_mean = sum((trade.net_bps for trade in trades), D("0")) / D(count)
        win_rate = D(sum(1 for trade in trades if trade.net_bps > 0)) / D(count)
    else:
        gross_mean = cost_mean = net_mean = win_rate = None
    symbol_net: dict[str, Decimal] = {}
    day_net: dict[str, Decimal] = {}
    day_values: dict[str, list[Decimal]] = {}
    for trade in trades:
        symbol_net[trade.symbol] = symbol_net.get(trade.symbol, D("0")) + trade.net_bps
        day_net[trade.settle_date] = day_net.get(trade.settle_date, D("0")) + trade.net_bps
        day_values.setdefault(trade.settle_date, []).append(trade.net_bps)
    day_mean = {
        day: sum(values, D("0")) / D(len(values))
        for day, values in day_values.items()
    }
    return PeriodStats(
        trades=count,
        settled_days=len(day_values),
        gross_mean_bps=gross_mean,
        cost_mean_bps=cost_mean,
        net_mean_bps=net_mean,
        win_rate=win_rate,
        forced_close=sum(1 for trade in trades if trade.forced_close),
        low_touch_count=low_touch_count,
        low_only_count=low_only_count,
        symbol_net_bps=symbol_net,
        day_net_bps=day_net,
        day_mean_net_bps=day_mean,
    )


def bootstrap_seed(experiment_id: str) -> int:
    digest = hashlib.sha256(str(experiment_id).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def bootstrap_day_block_lower_bound(
    day_net_values: Mapping[str, object],
    experiment_id: str,
    *,
    iterations: int = BOOTSTRAP_ITERATIONS,
) -> Decimal | None:
    """One-sided 80% lower bound of per-trade net bps by day-block bootstrap.

    Settlement days are the resampling unit, preserving correlation between
    trades closed on the same day.  Each bootstrap replicate recomputes the
    per-trade mean over *all trades belonging to the sampled days* rather than
    resampling individual trades.  A scalar value per day is accepted as a
    one-trade cluster, which keeps the helper easy to use in boundary tests.
    """
    clusters: list[tuple[Decimal, ...]] = []
    for day in sorted(day_net_values):
        raw = day_net_values[day]
        items: Iterable[object]
        if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
            items = raw
        else:
            items = (raw,)
        values: list[Decimal] = []
        try:
            for item in items:
                values.append(_as_decimal(item, "day trade net"))
        except ValueError:
            continue
        if values:
            clusters.append(tuple(values))
    if not clusters or iterations <= 0:
        return None
    rng = random.Random(bootstrap_seed(experiment_id))
    means: list[Decimal] = []
    size = len(clusters)
    for _ in range(iterations):
        sampled: list[Decimal] = []
        for _ in range(size):
            sampled.extend(clusters[rng.randrange(size)])
        if sampled:
            means.append(sum(sampled, D("0")) / D(len(sampled)))
    if not means:
        return None
    means.sort()
    index = int(math.floor(float(BOOTSTRAP_LOWER_QUANTILE) * (len(means) - 1)))
    return means[index]


def profit_concentration(symbol_net_bps: Mapping[str, object]) -> Decimal | None:
    """Largest non-negative symbol contribution divided by total positive P&L."""
    values: dict[str, Decimal] = {}
    for symbol, raw in symbol_net_bps.items():
        try:
            values[str(symbol)] = _as_decimal(raw, "symbol net")
        except ValueError:
            continue
    total = sum(values.values(), D("0"))
    if total <= 0 or not values:
        return None
    largest_positive = max((max(value, D("0")) for value in values.values()), default=D("0"))
    return largest_positive / total


def best_day_removed_mean(day_net_bps: Mapping[str, object], trades: Sequence[BacktestTrade]) -> Decimal | None:
    if not day_net_bps or not trades:
        return None
    numeric: dict[str, Decimal] = {}
    for day, raw in day_net_bps.items():
        try:
            numeric[str(day)] = _as_decimal(raw, "day net")
        except ValueError:
            continue
    if not numeric:
        return None
    best_day = max(sorted(numeric), key=lambda day: numeric[day])
    remaining = [trade.net_bps for trade in trades if trade.settle_date != best_day]
    if not remaining:
        return None
    return sum(remaining, D("0")) / D(len(remaining))


def evaluate_gates(
    *,
    scope: str,
    is_stats: PeriodStats,
    oos_stats: PeriodStats,
    spread_2x_stats: PeriodStats,
    bootstrap_lower_bps: Decimal | None,
    best_day_removed_mean_bps: Decimal | None,
) -> tuple[GateDetail, ...]:
    """Evaluate G1 through G6 in order against precomputed statistics."""
    normalized_scope = "symbol" if str(scope).lower() == "symbol" else "common"
    min_trades = SYMBOL_MIN_TRADES if normalized_scope == "symbol" else COMMON_MIN_TRADES
    min_days = SYMBOL_MIN_SETTLED_DAYS if normalized_scope == "symbol" else COMMON_MIN_SETTLED_DAYS
    concentration = profit_concentration(is_stats.symbol_net_bps)
    concentration_ok = True
    if normalized_scope == "common" and concentration is not None:
        concentration_ok = concentration <= MAX_SYMBOL_PROFIT_CONCENTRATION
    g1_ok = is_stats.trades >= min_trades and is_stats.settled_days >= min_days and concentration_ok
    g2_ok = is_stats.net_mean_bps is not None and is_stats.net_mean_bps >= MIN_NET_MEAN_BPS
    g3_ok = bootstrap_lower_bps is not None and bootstrap_lower_bps > 0
    g4_ok = best_day_removed_mean_bps is not None and best_day_removed_mean_bps >= 0
    g5_ok = spread_2x_stats.net_mean_bps is not None and spread_2x_stats.net_mean_bps >= 0
    oos_enough = oos_stats.trades >= 5
    g6_ok = oos_enough and oos_stats.net_mean_bps is not None and oos_stats.net_mean_bps > 0
    details = [
        GateDetail("G1", g1_ok, None if g1_ok else "backtest_reject:G1",
                   f"trades={is_stats.trades}/{min_trades},days={is_stats.settled_days}/{min_days}"),
        GateDetail("G2", g2_ok, None if g2_ok else "backtest_reject:G2"),
        GateDetail("G3", g3_ok, None if g3_ok else "backtest_reject:G3"),
        GateDetail("G4", g4_ok, None if g4_ok else "backtest_reject:G4"),
        GateDetail("G5", g5_ok, None if g5_ok else "backtest_reject:G5"),
        GateDetail("G6", g6_ok, None if g6_ok else "backtest_reject:G6",
                   "" if oos_enough else "oos_insufficient"),
    ]
    return tuple(details)


def _normalize_spreads(
    symbols: Sequence[str],
    spread_bps_by_symbol: Mapping[str, object] | None,
    spread_bps: object,
) -> tuple[dict[str, Decimal], dict[str, str]]:
    spreads: dict[str, Decimal] = {}
    sources: dict[str, str] = {}
    mapping = spread_bps_by_symbol or {}
    for symbol in symbols:
        raw = mapping.get(symbol, spread_bps)
        value = max(_as_decimal(raw, "spread_bps"), MIN_PROXY_SPREAD_BPS)
        spreads[str(symbol)] = value
        sources[str(symbol)] = "caller"
    return spreads, sources


def run_backtest(
    spec: StrategyExperiment,
    bars_by_symbol: Mapping[str, Iterable[object]],
    *,
    scope: str = "common",
    spread_bps_by_symbol: Mapping[str, object] | None = None,
    spread_bps: object = FALLBACK_SPREAD_BPS,
    spread_sources: Mapping[str, str] | None = None,
    cost_model: str = "v4",
    include_v3_comparison: bool = True,
    bootstrap_iterations: int = BOOTSTRAP_ITERATIONS,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
) -> BacktestResult:
    """Run the complete pure IS/OOS replay and evaluate the PAPER-entry gates."""
    started = float(clock())
    symbols = tuple(sorted(str(symbol) for symbol in bars_by_symbol))
    normalized_scope = "symbol" if str(scope).lower() == "symbol" else "common"
    spreads, sources = _normalize_spreads(symbols, spread_bps_by_symbol, spread_bps)
    if spread_sources:
        sources.update({str(key): str(value)[:64] for key, value in spread_sources.items()})

    def unavailable(reason: str) -> BacktestResult:
        return BacktestResult(
            experiment_id=spec.experiment_id,
            scope=normalized_scope,
            symbols=symbols,
            decision="unavailable" if reason == "backtest_unavailable" else "timeout",
            reason_code=reason,
            gate_allows_candidate=True,
            cost_model=str(cost_model),
            is_stats=None,
            oos_stats=None,
            spread_2x_stats=None,
            comparison_v3_stats=None,
            bootstrap_lower_bound_bps=None,
            bootstrap_iterations=0,
            best_day_removed_mean_bps=None,
            profit_concentration=None,
            is_days=0,
            oos_days=0,
            is_range=None,
            oos_range=None,
            spread_bps=spreads,
            spread_sources=sources,
            gates=(),
            trades=(),
            is_trades=(),
            oos_trades=(),
            oos_reason_code=None,
        )

    if _deadline_exceeded(clock, started, timeout_s):
        return unavailable("backtest_timeout")
    prepared: dict[str, _PreparedSymbol] = {}
    for symbol in symbols:
        item = _prepare_symbol(symbol, bars_by_symbol[symbol])
        if item is None:
            return unavailable("backtest_unavailable")
        prepared[symbol] = item
    if not prepared:
        return unavailable("backtest_unavailable")

    all_is_trades: list[BacktestTrade] = []
    all_oos_trades: list[BacktestTrade] = []
    is_low_touch = is_low_only = oos_low_touch = oos_low_only = 0
    comparison_is_trades: list[BacktestTrade] = []
    comparison_low_touch = comparison_low_only = 0
    entry_scan_caches: dict[str, dict[int, str | None]] = {symbol: {} for symbol in symbols}

    for symbol in symbols:
        if _deadline_exceeded(clock, started, timeout_s):
            return unavailable("backtest_timeout")
        item = prepared[symbol]
        trades, low_touch, low_only, timed_out = simulate_symbol(
            item.bars,
            spec,
            symbol=symbol,
            spread_bps=spreads[symbol],
            window=item.is_window,
            cost_model=cost_model,
            timeout_s=None if timeout_s is None else max(0.0, float(timeout_s) - (float(clock()) - started)),
            clock=clock,
            entry_scan_cache=entry_scan_caches[symbol],
        )
        if timed_out:
            return unavailable("backtest_timeout")
        all_is_trades.extend(trades)
        is_low_touch += low_touch
        is_low_only += low_only
        trades, low_touch, low_only, timed_out = simulate_symbol(
            item.bars,
            spec,
            symbol=symbol,
            spread_bps=spreads[symbol],
            window=item.oos_window,
            cost_model=cost_model,
            timeout_s=None if timeout_s is None else max(0.0, float(timeout_s) - (float(clock()) - started)),
            clock=clock,
            entry_scan_cache=entry_scan_caches[symbol],
        )
        if timed_out:
            return unavailable("backtest_timeout")
        all_oos_trades.extend(trades)
        oos_low_touch += low_touch
        oos_low_only += low_only
        if include_v3_comparison:
            trades, low_touch, low_only, timed_out = simulate_symbol(
                item.bars,
                spec,
                symbol=symbol,
                spread_bps=spreads[symbol],
                window=item.is_window,
                cost_model="v3",
                timeout_s=None if timeout_s is None else max(0.0, float(timeout_s) - (float(clock()) - started)),
                clock=clock,
                entry_scan_cache=entry_scan_caches[symbol],
            )
            if timed_out:
                return unavailable("backtest_timeout")
            comparison_is_trades.extend(trades)
            comparison_low_touch += low_touch
            comparison_low_only += low_only

    is_stats = summarize_trades(all_is_trades, low_touch_count=is_low_touch, low_only_count=is_low_only)
    oos_stats = summarize_trades(all_oos_trades, low_touch_count=oos_low_touch, low_only_count=oos_low_only)
    comparison_stats = (
        summarize_trades(comparison_is_trades, low_touch_count=comparison_low_touch, low_only_count=comparison_low_only)
        if include_v3_comparison else None
    )

    # G5 is a full re-run of the IS period with doubled proxy spreads.  This
    # intentionally affects both execution cost and the >40 bps entry gate.
    if _deadline_exceeded(clock, started, timeout_s):
        return unavailable("backtest_timeout")
    stress_trades: list[BacktestTrade] = []
    stress_low_touch = stress_low_only = 0
    for symbol in symbols:
        item = prepared[symbol]
        trades, low_touch, low_only, timed_out = simulate_symbol(
            item.bars,
            spec,
            symbol=symbol,
            spread_bps=spreads[symbol] * D("2"),
            window=item.is_window,
            cost_model=cost_model,
            timeout_s=None if timeout_s is None else max(0.0, float(timeout_s) - (float(clock()) - started)),
            clock=clock,
            entry_scan_cache=entry_scan_caches[symbol],
        )
        if timed_out:
            return unavailable("backtest_timeout")
        stress_trades.extend(trades)
        stress_low_touch += low_touch
        stress_low_only += low_only
    spread_2x_stats = summarize_trades(stress_trades, low_touch_count=stress_low_touch, low_only_count=stress_low_only)

    is_trade_nets_by_day: dict[str, list[Decimal]] = {}
    for trade in all_is_trades:
        is_trade_nets_by_day.setdefault(trade.settle_date, []).append(trade.net_bps)
    lower = bootstrap_day_block_lower_bound(
        is_trade_nets_by_day,
        spec.experiment_id,
        iterations=bootstrap_iterations,
    )
    without_best = best_day_removed_mean(is_stats.day_net_bps, all_is_trades)
    gates = evaluate_gates(
        scope=normalized_scope,
        is_stats=is_stats,
        oos_stats=oos_stats,
        spread_2x_stats=spread_2x_stats,
        bootstrap_lower_bps=lower,
        best_day_removed_mean_bps=without_best,
    )
    failed = next((gate for gate in gates if not gate.passed), None)
    passed = failed is None
    oos_reason = None
    if oos_stats.trades < 5:
        oos_reason = "oos_insufficient"
    elif not gates[-1].passed:
        oos_reason = "backtest_reject:G6"
    # Each symbol derives T from its own last complete day, so the reported
    # ranges span the union of every symbol's replayed IS/OOS windows.
    return BacktestResult(
        experiment_id=spec.experiment_id,
        scope=normalized_scope,
        symbols=symbols,
        decision="accepted" if passed else "rejected",
        reason_code=None if passed else failed.reason_code,
        gate_allows_candidate=passed,
        cost_model=str(cost_model),
        is_stats=is_stats,
        oos_stats=oos_stats,
        spread_2x_stats=spread_2x_stats,
        comparison_v3_stats=comparison_stats,
        bootstrap_lower_bound_bps=lower,
        bootstrap_iterations=bootstrap_iterations,
        best_day_removed_mean_bps=without_best,
        profit_concentration=profit_concentration(is_stats.symbol_net_bps),
        is_days=max(item.is_days for item in prepared.values()),
        oos_days=max(item.oos_days for item in prepared.values()),
        is_range=(
            min(item.is_window.start_date for item in prepared.values()),
            max(item.is_window.end_date for item in prepared.values()),
        ),
        oos_range=(
            min(item.oos_window.start_date for item in prepared.values()),
            max(item.oos_window.end_date for item in prepared.values()),
        ),
        spread_bps=spreads,
        spread_sources=sources,
        gates=gates,
        trades=tuple(all_is_trades),
        is_trades=tuple(all_is_trades),
        oos_trades=tuple(all_oos_trades),
        oos_reason_code=oos_reason,
    )


def run_store_backtest(
    store: OhlcvStore,
    spec: StrategyExperiment,
    symbols: Sequence[str],
    *,
    scope: str = "common",
    paper_fill_spreads: Mapping[str, Iterable[object]] | None = None,
    paper_fill_spread_samples: Mapping[str, Iterable[tuple[object, object]]] | None = None,
    cost_model: str = "v4",
    include_v3_comparison: bool = True,
    bootstrap_iterations: int = BOOTSTRAP_ITERATIONS,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
) -> BacktestResult:
    """Load complete bars/spread observations from the private store and replay.

    Timestamped paper-fill samples are truncated at the close of each symbol's
    last complete bar so later fills cannot move the fixed replay horizon.
    """
    selected = tuple(sorted(str(symbol) for symbol in symbols))
    bars: dict[str, tuple[dict[str, object], ...]] = {}
    spreads: dict[str, Decimal] = {}
    sources: dict[str, str] = {}
    for symbol in selected:
        rows = load_complete_symbol_bars(store, symbol)
        bars[symbol] = rows
        reference = rows[-1]["ts_ms"] if rows else None
        fill_values = (paper_fill_spreads or {}).get(symbol, ())
        if paper_fill_spread_samples is not None:
            cutoff_s = (int(reference) + BAR_MS) / 1000.0 if reference is not None else -1.0
            bounded = []
            for item in paper_fill_spread_samples.get(symbol, ()):
                try:
                    value_raw, filled_at = item
                    filled_s = float(filled_at)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(filled_s) and filled_s < cutoff_s:
                    bounded.append(value_raw)
            fill_values = tuple(bounded)
        value, source = store_proxy_spread_bps(
            store,
            symbol,
            reference_ts_ms=int(reference) if reference is not None else None,
            paper_fill_spreads=fill_values,
        )
        spreads[symbol] = value
        sources[symbol] = source
    return run_backtest(
        spec,
        bars,
        scope=scope,
        spread_bps_by_symbol=spreads,
        spread_sources=sources,
        cost_model=cost_model,
        include_v3_comparison=include_v3_comparison,
        bootstrap_iterations=bootstrap_iterations,
        timeout_s=timeout_s,
        clock=clock,
    )


def _round_decimal_step(value: Decimal | None, step: object) -> Decimal | None:
    if value is None:
        return None
    quantum = _as_decimal(step, "rounding step")
    if quantum <= 0:
        raise ValueError("rounding step must be positive")
    return (value / quantum).quantize(D("1"), rounding=ROUND_HALF_UP) * quantum


def round_bps_for_facts(value: object) -> int | float | None:
    try:
        number = _as_decimal(value, "bps")
    except ValueError:
        return None
    rounded = _round_decimal_step(number, D("5"))
    return _decimal_or_none(rounded)


def round_rate_for_facts(value: object) -> int | float | None:
    try:
        number = _as_decimal(value, "rate")
    except ValueError:
        return None
    rounded = _round_decimal_step(number, D("0.05"))
    return _decimal_or_none(rounded)


_FACTS_ROUNDED_KEYS = {
    "trades", "settled_days", "gross_mean_bps", "cost_mean_bps", "net_mean_bps",
    "win_rate", "profit_concentration", "bootstrap_ok", "best_day_removed_ok", "spread_2x_ok",
}


def facts_entry(result_or_payload: object) -> dict[str, object]:
    """Build the allowlisted, rounded AI-prompt entry for one backtest result.

    No OOS numeric field, individual trade, timestamp sequence, daily series or
    internal unrounded statistic can pass through this helper.  Mapping input
    is filtered key-by-key so future internal fields are dropped by default.
    """
    if isinstance(result_or_payload, BacktestResult):
        result = result_or_payload
        is_stats = result.is_stats
        if result.oos_stats is None:
            oos_decision = result.decision
            oos_reason = result.reason_code
        else:
            oos_pass = result.oos_stats.trades >= 5 and result.oos_stats.net_mean_bps is not None and result.oos_stats.net_mean_bps > 0
            oos_decision = "pass" if oos_pass else ("oos_insufficient" if result.oos_reason_code == "oos_insufficient" else "fail")
            oos_reason = None if oos_pass else ("oos_insufficient" if oos_decision == "oos_insufficient" else "backtest_reject:G6")
        gates = {gate.gate: gate.passed for gate in result.gates}
        rounded = {
            "trades": is_stats.trades if is_stats else 0,
            "settled_days": is_stats.settled_days if is_stats else 0,
            "gross_mean_bps": round_bps_for_facts(is_stats.gross_mean_bps) if is_stats else None,
            "cost_mean_bps": round_bps_for_facts(is_stats.cost_mean_bps) if is_stats else None,
            "net_mean_bps": round_bps_for_facts(is_stats.net_mean_bps) if is_stats else None,
            "win_rate": round_rate_for_facts(is_stats.win_rate) if is_stats else None,
            "profit_concentration": round_rate_for_facts(result.profit_concentration),
            "bootstrap_ok": bool(gates.get("G3", False)),
            "best_day_removed_ok": bool(gates.get("G4", False)),
            "spread_2x_ok": bool(gates.get("G5", False)),
        }
        return {
            "experiment_id": result.experiment_id,
            "symbol": result.symbols[0] if len(result.symbols) == 1 else None,
            "scope": result.scope,
            "decision": result.decision,
            "reason_code": result.reason_code,
            "is_days": result.is_days,
            "rounded": rounded,
            "oos": {"decision": oos_decision, "reason_code": oos_reason},
        }

    if not isinstance(result_or_payload, Mapping):
        raise TypeError("facts_entry expects a BacktestResult or mapping")
    raw = result_or_payload
    rounded_raw = raw.get("rounded") if isinstance(raw.get("rounded"), Mapping) else {}
    oos_raw = raw.get("oos") if isinstance(raw.get("oos"), Mapping) else {}
    rounded: dict[str, object] = {}
    for key in sorted(_FACTS_ROUNDED_KEYS):
        if key not in rounded_raw:
            continue
        value = rounded_raw[key]
        if key.endswith("_bps"):
            value = round_bps_for_facts(value)
        elif key in {"win_rate", "profit_concentration"}:
            value = round_rate_for_facts(value)
        elif key in {"trades", "settled_days"}:
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
        elif key.endswith("_ok"):
            value = bool(value)
        rounded[key] = value
    return {
        "experiment_id": str(raw.get("experiment_id") or "")[:64],
        "symbol": raw.get("symbol"),
        "scope": str(raw.get("scope") or "")[:16],
        "decision": str(raw.get("decision") or "")[:24],
        "reason_code": raw.get("reason_code"),
        "is_days": int(raw.get("is_days") or 0),
        "rounded": rounded,
        "oos": {
            "decision": str(oos_raw.get("decision") or "")[:24],
            "reason_code": oos_raw.get("reason_code"),
        },
    }


def facts_payload(results_or_payloads: Sequence[object], *, limit: int = 6) -> dict[str, object]:
    """The exact top-level ``facts['backtest']`` shape, capped at six entries."""
    return {
        "schema_version": FACTS_SCHEMA_VERSION,
        "entries": [facts_entry(item) for item in list(results_or_payloads)[:max(0, int(limit))]],
    }
