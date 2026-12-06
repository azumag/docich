"""Read-only paper performance helpers for dashboard/narration/notifications.

All values are derived from the local PAPER ledger and public market prices.
The helpers never mutate the ledger and never access exchange credentials.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
import math
from pathlib import Path
import sqlite3
import stat
from typing import Mapping

from .cell_metrics import _CellMetricsError, buy_fee_correction_rate
from .market_cache import load_cache
from .paper import DEFAULT_SLIPPAGE_BPS, DEFAULT_TAKER_FEE_RATE

D = Decimal
ZERO = D("0")
JST = dt.timezone(dt.timedelta(hours=9), "JST")
BPS = D("10000")
BENCHMARK_TIMEFRAME_S = 300
BENCHMARK_TOLERANCE_BARS = 2
# A complete 5-minute series must not skip an interior bar.  The endpoint
# tolerance above covers a live fetch being a few bars behind; it must not
# hide a gap inside the observed day.
MAX_INTERNAL_GAP_BARS = 1


def _dec(value: object) -> Decimal | None:
    try:
        result = value if isinstance(value, Decimal) else D(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


class _PerformanceLedgerError(RuntimeError):
    """A PAPER fill ledger that cannot support a complete accounting result."""

    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


def _rows(db_path: Path) -> list[tuple[int, str, str, str, Decimal, Decimal, float, object]]:
    target = Path(db_path)
    try:
        metadata = target.stat()
    except FileNotFoundError as exc:
        raise _PerformanceLedgerError("ledger_missing") from exc
    except OSError as exc:
        # Path.is_file() can collapse some access failures into False on newer
        # Python versions.  stat() keeps a denied/unreadable ledger distinct
        # from a genuinely absent file.
        raise _PerformanceLedgerError("ledger_read_error") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise _PerformanceLedgerError("ledger_read_error")

    conn = None
    try:
        uri = f"file:{target.resolve()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(paper_fills)").fetchall()
        }
        required = {"fill_id", "symbol", "side", "amount", "price", "filled_at"}
        if not required.issubset(columns):
            raise _PerformanceLedgerError("ledger_schema_invalid")
        raw = conn.execute(
            f"""SELECT rowid, fill_id, symbol, side, amount, price, filled_at,
                      {"cost_context" if "cost_context" in columns else "NULL"}
                 FROM paper_fills ORDER BY filled_at, rowid"""
        ).fetchall()
    except _PerformanceLedgerError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise _PerformanceLedgerError("ledger_read_error") from exc
    finally:
        if conn is not None:
            conn.close()

    result: list[tuple[int, str, str, str, Decimal, Decimal, float, object]] = []
    for rowid, fill_id, symbol, side, amount_text, price_text, filled_at, cost_context in raw:
        amount = _dec(amount_text)
        price = _dec(price_text)
        try:
            stamp = float(filled_at)
        except (TypeError, ValueError, OverflowError) as exc:
            raise _PerformanceLedgerError("ledger_invalid_row") from exc
        if (
            not isinstance(fill_id, str) or not fill_id.strip()
            or not isinstance(symbol, str) or not symbol.strip()
            or side not in {"buy", "sell"}
            or amount is None or price is None or amount <= 0 or price <= 0
            or not math.isfinite(stamp) or stamp < 0
        ):
            raise _PerformanceLedgerError("ledger_invalid_row")
        if side == "buy":
            try:
                correction = buy_fee_correction_rate(symbol, cost_context)
            except _CellMetricsError as exc:
                raise _PerformanceLedgerError(exc.reason_code) from exc
            if correction is not None:
                price *= D("1") + correction
        result.append((int(rowid), fill_id, symbol, side, amount, price, stamp, cost_context))
    return result


def _day_start_epoch(now: float) -> float:
    moment = dt.datetime.fromtimestamp(float(now), tz=dt.timezone.utc).astimezone(JST)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp()


def _history_points(entry: Mapping[str, object]) -> list[tuple[float, Decimal]]:
    raw = entry.get("history")
    if not isinstance(raw, list):
        return []
    points: dict[int, tuple[float, Decimal]] = {}
    for row in raw:
        if isinstance(row, Mapping):
            raw_timestamp = row.get("timestamp")
            raw_close = row.get("close")
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            raw_timestamp, raw_close = row[0], row[1]
        else:
            continue
        try:
            timestamp = float(raw_timestamp)
        except (TypeError, ValueError):
            continue
        close = _dec(raw_close)
        if not math.isfinite(timestamp) or close is None or close <= 0:
            continue
        points[int(round(timestamp))] = (timestamp, close)
    return sorted(points.values(), key=lambda item: item[0])


def _benchmark_unavailable(
    *, date: str, actual: Decimal | None, reason: str
) -> dict[str, object]:
    return {
        "status": "unavailable",
        "date": date,
        "timeframe_seconds": BENCHMARK_TIMEFRAME_S,
        "basis": "5m_close",
        "scope": "best_single_symbol_round_trip",
        "taker_fee_bps": None,
        "slippage_bps": None,
        "theoretical_pnl_jpy": None,
        "theoretical_return_pct": None,
        "actual_interval_realized_pnl_jpy": None if actual is None else str(actual),
        # Deprecated compatibility alias; remove after consumers migrate.
        "actual_today_realized_pnl_jpy": None if actual is None else str(actual),
        "gap_jpy": None,
        "capture_rate_pct": None,
        "best_symbol": None,
        "best_entry_at": None,
        "best_exit_at": None,
        "best_entry_price": None,
        "best_exit_price": None,
        "observed_bars": 0,
        "observed_symbols": 0,
        "coverage_complete_to_now": False,
        "coverage_ratio": None,
        "reason": reason,
        "definition": (
            "指定区間（未指定時は当日）の5分足終値だけを使い、1銘柄を1回だけ買って売る場合の比較用の理論値。"
            "元本全額、手数料とスリッページ込みで計算します。実績の目標値やバックテスト結果ではありません。"
        ),
    }


def build_theoretical_benchmark(
    cache_path: Path | None,
    *,
    capital_reference: object,
    actual_today_realized: object,
    now: float,
    interval_start: float | None = None,
    taker_fee_rate: object = DEFAULT_TAKER_FEE_RATE,
    slippage_bps: object = DEFAULT_SLIPPAGE_BPS,
) -> dict[str, object]:
    """Compare realized PAPER P/L with a bounded hindsight benchmark.

    The benchmark is deliberately narrow: it picks the best single symbol and
    one buy-then-sell round trip from timestamped 5-minute closes observed in
    the interval [interval_start, now].  When interval_start is None the
    previous current-JST-day window is used.
    """
    moment = float(now)
    date = dt.datetime.fromtimestamp(moment, tz=dt.timezone.utc).astimezone(JST).date().isoformat()
    actual = _dec(actual_today_realized)
    capital = _dec(capital_reference)
    if cache_path is None:
        return _benchmark_unavailable(date=date, actual=actual, reason="history_not_configured")
    if capital is None or capital <= 0:
        return _benchmark_unavailable(date=date, actual=actual, reason="capital_unavailable")
    window_start = interval_start if interval_start is not None else _day_start_epoch(moment)
    day_end = window_start + 24 * 60 * 60
    target_end = min(moment, day_end)
    fee = _dec(taker_fee_rate)
    slippage = _dec(slippage_bps)
    if (
        fee is None or slippage is None or fee < 0 or fee >= 1
        or slippage < 0 or slippage >= BPS
    ):
        return _benchmark_unavailable(date=date, actual=actual, reason="execution_cost_unavailable")
    buy_factor = (D("1") + slippage / BPS) * (D("1") + fee)
    sell_factor = (D("1") - slippage / BPS) * (D("1") - fee)
    best: dict[str, object] | None = None
    best_complete: dict[str, object] | None = None
    observed_bars = 0
    observed_symbols = 0
    history_symbols = 0

    try:
        cache_path = Path(cache_path) if cache_path is not None else None
        cache = load_cache(cache_path) if cache_path is not None else {}
    except (OSError, ValueError):
        cache = {}
    if not cache:
        return _benchmark_unavailable(date=date, actual=actual, reason="intraday_history_unavailable")

    for symbol, entry in sorted(cache.items()):
        if not isinstance(entry, Mapping):
            continue
        try:
            timeframe_s = int(entry.get("timeframe_s", BENCHMARK_TIMEFRAME_S))
        except (TypeError, ValueError):
            continue
        if timeframe_s != BENCHMARK_TIMEFRAME_S:
            continue
        points = [
            (timestamp, close)
            for timestamp, close in _history_points(entry)
            if window_start <= timestamp <= target_end + 1
        ]
        if points:
            history_symbols += 1
        if len(points) < 2:
            continue
        observed_symbols += 1
        observed_bars += len(points)
        first_timestamp = points[0][0]
        last_timestamp = points[-1][0]
        elapsed = max(float(timeframe_s), target_end - window_start)
        covered = max(0.0, min(target_end, last_timestamp) - max(window_start, first_timestamp))
        coverage_ratio = min(1.0, covered / elapsed)
        max_internal_gap = max(
            next_timestamp - timestamp
            for (timestamp, _), (next_timestamp, _) in zip(points, points[1:])
        )
        coverage_complete = (
            first_timestamp <= window_start + timeframe_s * BENCHMARK_TOLERANCE_BARS
            and last_timestamp >= target_end - timeframe_s * BENCHMARK_TOLERANCE_BARS
            and max_internal_gap <= timeframe_s * MAX_INTERNAL_GAP_BARS
        )

        minimum: tuple[float, Decimal] | None = None
        symbol_best: dict[str, object] | None = None
        for timestamp, price in points:
            if minimum is not None:
                entry_timestamp, entry_price = minimum
                return_fraction = (price * sell_factor) / (entry_price * buy_factor) - D("1")
                if symbol_best is None or return_fraction > symbol_best["return_fraction"]:
                    symbol_best = {
                        "return_fraction": return_fraction,
                        "entry_timestamp": entry_timestamp,
                        "entry_price": entry_price,
                        "exit_timestamp": timestamp,
                        "exit_price": price,
                    }
            if minimum is None or price < minimum[1]:
                minimum = (timestamp, price)
        if symbol_best is None:
            continue
        symbol_best.update({
            "symbol": str(symbol),
            "coverage_complete": coverage_complete,
            "coverage_ratio": coverage_ratio,
            "bars": len(points),
        })
        if best is None or symbol_best["return_fraction"] > best["return_fraction"]:
            best = symbol_best
        if coverage_complete and (
            best_complete is None
            or symbol_best["return_fraction"] > best_complete["return_fraction"]
        ):
            best_complete = symbol_best

    best = best_complete or best
    if best is None:
        reason = "intraday_history_too_short" if history_symbols else "intraday_history_unavailable"
        return _benchmark_unavailable(date=date, actual=actual, reason=reason)

    return_fraction = max(ZERO, best["return_fraction"])
    theoretical_pnl = capital * return_fraction
    theoretical_return_pct = return_fraction * D("100")
    gap = None if actual is None else theoretical_pnl - actual
    capture = (
        None if actual is None or theoretical_pnl <= 0
        else actual / theoretical_pnl * D("100")
    )
    coverage_ratio = float(best["coverage_ratio"])
    return {
        "status": "ready" if bool(best["coverage_complete"]) else "partial",
        "date": date,
        "timeframe_seconds": BENCHMARK_TIMEFRAME_S,
        "basis": "5m_close",
        "scope": "best_single_symbol_round_trip",
        "taker_fee_bps": str(fee * BPS),
        "slippage_bps": str(slippage),
        "theoretical_pnl_jpy": str(theoretical_pnl),
        "theoretical_return_pct": str(theoretical_return_pct),
        "actual_interval_realized_pnl_jpy": None if actual is None else str(actual),
        # Deprecated compatibility alias; remove after consumers migrate.
        "actual_today_realized_pnl_jpy": None if actual is None else str(actual),
        "gap_jpy": None if gap is None else str(gap),
        "capture_rate_pct": None if capture is None else str(capture),
        "best_symbol": best["symbol"],
        "best_entry_at": float(best["entry_timestamp"]),
        "best_exit_at": float(best["exit_timestamp"]),
        "best_entry_price": str(best["entry_price"]),
        "best_exit_price": str(best["exit_price"]),
        "observed_bars": observed_bars,
        "observed_symbols": observed_symbols,
        "coverage_complete_to_now": bool(best["coverage_complete"]),
        "coverage_ratio": coverage_ratio,
        "reason": "partial_intraday_coverage" if not best["coverage_complete"] else "",
        "definition": (
            "指定区間（未指定時は当日）の5分足終値だけを使い、1銘柄を1回だけ買って売る場合の比較用の理論値。"
            "元本全額、手数料とスリッページ込みで計算します。"
        ),
    }


def _unavailable_performance(
    *,
    reason_code: str,
    capital_reference: object,
    positions: Mapping[str, object],
    prices: Mapping[str, object],
    now: float,
    market_cache_path: Path | None,
    interval_start: float | tuple[float, str] | None,
) -> dict[str, object]:
    """Keep an unreadable/invalid ledger from becoming a successful zero result."""
    position_rows: list[dict[str, object]] = []
    priced = 0
    for symbol, raw_amount in positions.items():
        amount = _dec(raw_amount)
        if amount is None or amount == 0:
            continue
        price = _dec(prices.get(str(symbol)))
        market_value = None
        if price is not None and price > 0:
            priced += 1
            market_value = amount * price
        position_rows.append({
            "symbol": str(symbol),
            "amount": str(amount),
            "avg_cost": None,
            "last_price": None if price is None else str(price),
            "market_value_jpy": None if market_value is None else str(market_value),
            "unrealized_pnl_jpy": None,
        })
    position_rows.sort(
        key=lambda item: _dec(item.get("market_value_jpy")) or ZERO,
        reverse=True,
    )
    interval_start_ts = (
        float(interval_start[0])
        if isinstance(interval_start, tuple) and len(interval_start) == 2
        else float(interval_start) if interval_start is not None else None
    )
    benchmark = build_theoretical_benchmark(
        market_cache_path,
        capital_reference=capital_reference,
        actual_today_realized=None,
        now=now,
        interval_start=interval_start_ts,
    )
    invalid = reason_code in {"ledger_invalid_row", "ledger_schema_invalid"}
    return {
        "as_of": float(now),
        "complete": False,
        "position_count": len(position_rows),
        "priced_positions": priced,
        "valued_positions": 0,
        "realized_total_jpy": None,
        "interval_realized_pnl_jpy": None,
        "today_realized_pnl_jpy": None,
        "unrealized_pnl_jpy": None,
        "cumulative_pnl_jpy": None,
        "equity_jpy": None,
        "ledger_status": "invalid" if invalid else "unavailable",
        "ledger_reason_code": reason_code,
        "unpaired_sell_count": None,
        "theoretical_benchmark": benchmark,
        "positions": position_rows,
    }


def _quote_conversion_rate(
    quote: str,
    prices: Mapping[str, object],
    conversion_rates: Mapping[str, object] | None,
    conversion_asof: Mapping[str, object] | None,
    now: float,
    max_age_s: float,
    seen: set[str] | None = None,
) -> Decimal | None:
    """Return quote-currency units per one JPY inverse as a fail-closed rate."""
    currency = str(quote).upper()
    if currency == "JPY":
        return D("1")
    seen = set() if seen is None else set(seen)
    if currency in seen:
        return None
    seen.add(currency)
    if conversion_rates is not None and currency in conversion_rates:
        rate = _dec(conversion_rates.get(currency))
        if conversion_asof is not None:
            try:
                age = float(now) - float(conversion_asof.get(currency, "nan"))
            except (TypeError, ValueError, OverflowError):
                return None
            if not math.isfinite(age) or age < -5 or age > max_age_s:
                return None
        return rate if rate is not None and rate > 0 else None
    direct = _dec(prices.get(f"{currency}/JPY"))
    if direct is not None and direct > 0:
        return direct
    # One controlled recursive hop covers BTC-quoted alts through BTC/JPY.
    for symbol, value in prices.items():
        text = str(symbol).upper()
        if not text.endswith("/" + currency):
            continue
        base = text.split("/", 1)[0]
        base_rate = _quote_conversion_rate(base, prices, conversion_rates, conversion_asof,
                                           now, max_age_s, seen)
        leg = _dec(value)
        if base_rate is not None and leg is not None and leg > 0:
            return leg * base_rate
    return None


def _cashflow_effect(db_path: Path, *, currency: str = "JPY") -> Decimal:
    conn = None
    try:
        conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
        rows = conn.execute(
            "SELECT kind, amount FROM paper_cashflows WHERE currency = ?", (currency.upper(),)
        ).fetchall()
    except (OSError, sqlite3.Error):
        return ZERO
    finally:
        if conn is not None:
            conn.close()
    total = ZERO
    for kind, amount_text in rows:
        amount = _dec(amount_text)
        if amount is None:
            continue
        total += -amount if kind == "withdrawal" else amount
    return total


def build_performance(
    db_path: Path,
    *,
    capital_reference: object,
    positions: Mapping[str, object],
    prices: Mapping[str, object],
    now: float,
    market_cache_path: Path | None = None,
    interval_start: float | tuple[float, str] | None = None,
    conversion_rates: Mapping[str, object] | None = None,
    conversion_asof: Mapping[str, object] | None = None,
    max_conversion_age_s: float = 300.0,
) -> dict[str, object]:
    """Return bounded JPY P/L facts using average-cost accounting.

    ``cumulative_pnl_jpy`` includes realized + current unrealized P/L only
    when every open position has both a usable public price and ledger cost
    basis. ``interval_realized`` is the realized P/L for fills since
    ``interval_start`` (epoch seconds) or a strict (timestamp, fill_id)
    cursor resolved to ledger (filled_at, rowid) order. When
    ``interval_start`` is None the previous JST-midnight
    ``today_realized`` semantics apply.
    """
    try:
        fills = _rows(db_path)
    except _PerformanceLedgerError as exc:
        return _unavailable_performance(
            reason_code=exc.reason_code,
            capital_reference=capital_reference,
            positions=positions,
            prices=prices,
            now=now,
            market_cache_path=market_cache_path,
            interval_start=interval_start,
        )

    capital = _dec(capital_reference)
    interval_cursor = None
    if isinstance(interval_start, tuple) and len(interval_start) == 2:
        interval_cursor = (float(interval_start[0]), str(interval_start[1]))
        interval_start_ts = interval_cursor[0]
    else:
        interval_start_ts = float(interval_start) if interval_start is not None else None
    day_start = interval_start_ts if interval_start_ts is not None else _day_start_epoch(now)
    # Resolve the cursor to its ledger rowid so same-second fills compare in
    # (filled_at, rowid) order, matching corner_interval's population contract.
    # A cursor fill absent from the ledger keeps the legacy fill_id fallback.
    cursor_rowid = None
    if interval_cursor is not None:
        cursor_rowid = next(
            (
                rowid for rowid, fill_id, _symbol, _side, _amount, _price,
                filled_at, _cost_context in fills
                if (filled_at, fill_id) == interval_cursor
            ),
            None,
        )
    lots: dict[str, list[Decimal]] = {}
    realized_total = ZERO
    realized_interval = ZERO

    unpaired_sells = 0
    trade_cash = ZERO
    for rowid, fill_id, symbol, side, amount, price, filled_at, _cost_context in fills:
        held, cost = lots.setdefault(symbol, [ZERO, ZERO])
        if side == "buy":
            lots[symbol][0] = held + amount
            lots[symbol][1] = cost + amount * price
            if str(symbol).endswith("/JPY"):
                trade_cash -= amount * price
            continue
        if side != "sell":
            continue
        if held <= 0:
            unpaired_sells += 1
            continue
        if amount > held:
            unpaired_sells += 1
        sold = min(amount, held)
        if str(symbol).endswith("/JPY"):
            trade_cash += sold * price
        average = cost / held
        pnl = sold * (price - average)
        realized_total += pnl
        if interval_cursor is not None:
            if filled_at != interval_cursor[0]:
                in_interval = filled_at > interval_cursor[0]
            elif cursor_rowid is not None:
                in_interval = rowid > cursor_rowid
            else:
                in_interval = (filled_at, fill_id) > interval_cursor
        else:
            in_interval = filled_at >= day_start
        if in_interval:
            realized_interval += pnl
        lots[symbol][0] = held - sold
        lots[symbol][1] = max(ZERO, cost - average * sold)

    # The public position snapshot must reconcile exactly with the fill-ledger
    # lots. Otherwise an omitted or stale holding could make realized-only P/L
    # look like complete equity.
    position_snapshot_matches = True
    supplied_positions: dict[str, Decimal] = {}
    for raw_symbol, raw_amount in positions.items():
        symbol = str(raw_symbol)
        amount = _dec(raw_amount)
        if amount is None:
            position_snapshot_matches = False
            continue
        supplied_positions[symbol] = amount
    for symbol, (held, _cost) in lots.items():
        if held != supplied_positions.get(symbol, ZERO):
            position_snapshot_matches = False
    for symbol, amount in supplied_positions.items():
        if amount != lots.get(symbol, [ZERO, ZERO])[0]:
            position_snapshot_matches = False

    position_rows: list[dict[str, object]] = []
    unrealized = ZERO
    priced = 0
    valued = 0
    total_positions = 0
    positions_value = ZERO
    conversion_missing = 0
    for symbol, raw_amount in positions.items():
        amount = _dec(raw_amount)
        if amount is None or amount == 0:
            continue
        total_positions += 1
        held, cost = lots.get(str(symbol), [amount, ZERO])
        # Prefer ledger amount for cost-basis math but never silently replace a
        # public-status position when a malformed/legacy ledger differs.
        basis_amount = held if held > 0 else amount
        average = (cost / basis_amount) if basis_amount > 0 and cost > 0 else None
        price = _dec(prices.get(str(symbol)))
        market_value = None
        position_pnl = None
        quote = str(symbol).split("/", 1)[1].upper() if "/" in str(symbol) else "JPY"
        conversion = _quote_conversion_rate(
            quote, prices, conversion_rates, conversion_asof, float(now), float(max_conversion_age_s)
        )
        if conversion is None:
            conversion_missing += 1
        if price is not None and price > 0 and conversion is not None:
            priced += 1
            market_value = amount * price * conversion
            positions_value += market_value
            if average is not None:
                valued += 1
                position_pnl = amount * (price - average) * conversion
                unrealized += position_pnl
        position_rows.append(
            {
                "symbol": str(symbol),
                "amount": str(amount),
                "avg_cost": None if average is None else str(average),
                "last_price": None if price is None else str(price),
                "market_value_jpy": None if market_value is None else str(market_value),
                "unrealized_pnl_jpy": None if position_pnl is None else str(position_pnl),
                "quote_currency": quote,
                "conversion_rate_to_jpy": None if conversion is None else str(conversion),
            }
        )

    position_rows.sort(
        key=lambda item: _dec(item.get("market_value_jpy")) or ZERO,
        reverse=True,
    )
    ledger_complete = unpaired_sells == 0
    conversion_complete = conversion_missing == 0
    complete = (total_positions == valued and ledger_complete and position_snapshot_matches
                and conversion_complete)
    cumulative = realized_total + unrealized if complete else None
    benchmark_actual = realized_interval if ledger_complete else None
    external_cashflow = _cashflow_effect(db_path, currency="JPY")
    cash = None if capital is None else capital + trade_cash + external_cashflow
    nav = None if cash is None or not conversion_complete else cash + positions_value
    equity = None if capital is None or cumulative is None else capital + cumulative
    benchmark = build_theoretical_benchmark(
        market_cache_path,
        capital_reference=capital,
        actual_today_realized=benchmark_actual,
        now=now,
        interval_start=day_start,
    )
    return {
        "as_of": float(now),
        "complete": bool(complete),
        "position_count": total_positions,
        "priced_positions": priced,
        "valued_positions": valued,
        "realized_total_jpy": str(realized_total) if ledger_complete else None,
        "interval_realized_pnl_jpy": str(realized_interval) if ledger_complete else None,
        # Deprecated compatibility alias; remove after all consumers migrate.
        "today_realized_pnl_jpy": str(realized_interval) if ledger_complete else None,
        "ledger_status": "partial" if not (ledger_complete and position_snapshot_matches) else "ok",
        "ledger_reason_code": (
            "unpaired_sell" if not ledger_complete
            else "position_snapshot_mismatch" if not position_snapshot_matches
            else "conversion_rate_missing" if not conversion_complete
            else "ok"
        ),
        "unpaired_sell_count": unpaired_sells,
        "unrealized_pnl_jpy": str(unrealized) if complete else None,
        "cumulative_pnl_jpy": None if cumulative is None else str(cumulative),
        "equity_jpy": None if equity is None else str(equity),
        "cash_jpy": None if cash is None else str(cash),
        "positions_value_jpy": str(positions_value) if conversion_complete else None,
        "nav_jpy": None if nav is None else str(nav),
        "external_cashflow_jpy": str(external_cashflow),
        "conversion_status": "ok" if conversion_complete else "conversion_rate_missing",
        "conversion_missing_count": conversion_missing,
        "theoretical_benchmark": benchmark,
        "positions": position_rows,
    }


def realized_pnl_for_fill(db_path: Path, fill_id: str) -> Decimal | None:
    """Return realized P/L for one sell fill, or None for buys/unknown rows."""
    target = str(fill_id)
    lots: dict[str, list[Decimal]] = {}
    try:
        fills = _rows(db_path)
    except _PerformanceLedgerError:
        return None
    for _rowid, current_id, symbol, side, amount, price, _filled_at, _cost_context in fills:
        held, cost = lots.setdefault(symbol, [ZERO, ZERO])
        if side == "buy":
            lots[symbol][0] = held + amount
            lots[symbol][1] = cost + amount * price
            if current_id == target:
                return None
            continue
        if side != "sell" or held <= 0:
            if current_id == target:
                return None
            continue
        if amount > held:
            # The unpaired excess invalidates this inventory lot. Retire the
            # matched remainder so later buys start a fresh, correctly based
            # lot instead of inheriting stale pre-oversell cost.
            lots[symbol] = [ZERO, ZERO]
            if current_id == target:
                return None
            continue
        sold = amount
        average = cost / held
        pnl = sold * (price - average)
        lots[symbol][0] = held - sold
        lots[symbol][1] = max(ZERO, cost - average * sold)
        if current_id == target:
            return pnl
    return None


def realized_pnl_map(db_path: Path) -> dict[str, Decimal]:
    """Realized P/L for every sell fill, computed in a single ledger pass.

    Same average-cost matching as :func:`realized_pnl_for_fill`, but returns a
    ``fill_id -> pnl`` map for the whole ledger at once. Callers that score
    many fills (corner pick selection over a large interval) must use this
    instead of one :func:`realized_pnl_for_fill` call per fill, which rescans
    and re-parses the entire table each time (O(n^2) on ~10k+ fills).
    """
    result: dict[str, Decimal] = {}
    lots: dict[str, list[Decimal]] = {}
    try:
        fills = _rows(db_path)
    except _PerformanceLedgerError:
        return result
    for _rowid, current_id, symbol, side, amount, price, _filled_at, _cost_context in fills:
        held, cost = lots.setdefault(symbol, [ZERO, ZERO])
        if side == "buy":
            lots[symbol][0] = held + amount
            lots[symbol][1] = cost + amount * price
            continue
        if side != "sell" or held <= 0:
            continue
        if amount > held:
            # Same oversell handling as realized_pnl_for_fill: retire the lot
            # so a later buy starts a fresh, correctly based lot.
            lots[symbol] = [ZERO, ZERO]
            continue
        sold = amount
        average = cost / held
        pnl = sold * (price - average)
        lots[symbol][0] = held - sold
        lots[symbol][1] = max(ZERO, cost - average * sold)
        result[current_id] = pnl
    return result


def _signal_context(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    try:
        import json
        data = json.loads(str(value))
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def build_round_trips(db_path: Path, *, limit: int = 8) -> list[dict[str, object]]:
    """Pair buys and sells into realized round trips for the corner review.

    Average-cost matching, the same basis as realized P/L. Each record carries
    the entry and exit reason/context so the narration can judge whether the
    decision was right and hand the lesson to strategy improvement.
    """
    target = Path(db_path)
    if not target.is_file() or limit <= 0:
        return []
    try:
        uri = f"file:{target.resolve()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except (OSError, sqlite3.Error):
        return []
    try:
        raw = conn.execute(
            """SELECT symbol, side, amount, price, filled_at, reason_code, signal_context,
                      strategy_id
                 FROM paper_fills ORDER BY filled_at, rowid"""
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    lots: dict[str, list[object]] = {}
    trips: list[dict[str, object]] = []
    for symbol, side, amount_text, price_text, filled_at, reason_code, context_text, strategy_id in raw:
        amount = _dec(amount_text)
        price = _dec(price_text)
        try:
            stamp = float(filled_at)
        except (TypeError, ValueError):
            continue
        if amount is None or price is None or amount <= 0 or price <= 0:
            continue
        symbol = str(symbol)
        state = lots.setdefault(symbol, [ZERO, ZERO, None, None, None])
        held, cost = state[0], state[1]
        if side == "buy":
            if held <= 0:
                # Opening buy: remember the entry context for the round trip.
                state[2] = stamp
                state[3] = str(reason_code)
                state[4] = _signal_context(context_text)
            lots[symbol][0] = held + amount
            lots[symbol][1] = cost + amount * price
            continue
        if side != "sell" or held <= 0:
            continue
        if amount > held:
            # Match the aggregate performance contract: an oversell is an
            # unpaired ledger event, not a valid partial round trip. Retire
            # the tainted lot so later buys start with a fresh cost basis.
            lots[symbol] = [ZERO, ZERO, None, None, None]
            continue
        sold = amount
        average = cost / held
        realized = sold * (price - average)
        trips.append(
            {
                "symbol": symbol,
                "amount": str(sold),
                "entry_price": str(average),
                "exit_price": str(price),
                "realized_jpy": str(realized),
                "opened_at": state[2],
                "closed_at": stamp,
                "hold_sec": None if state[2] is None else max(0.0, stamp - float(state[2])),
                "entry_reason": state[3],
                "entry_signal": state[4],
                "exit_reason": str(reason_code),
                "exit_signal": _signal_context(context_text),
                "strategy_id": str(strategy_id),
            }
        )
        lots[symbol][0] = held - sold
        lots[symbol][1] = max(ZERO, cost - average * sold)
        if lots[symbol][0] <= 0:
            lots[symbol][2] = None
            lots[symbol][3] = None
            lots[symbol][4] = None
    trips.sort(key=lambda item: float(item.get("closed_at") or 0.0), reverse=True)
    return trips[: int(limit)]


def recent_orders(db_path: Path, *, limit: int = 6) -> list[dict[str, object]]:
    """Read-only allowlist of the most recent paper orders.

    PAPER executes immediately, so an order and its fill share an
    opportunity, but they are distinct ledger records (decision vs execution).
    """
    target = Path(db_path)
    if not target.is_file() or limit <= 0:
        return []
    try:
        uri = f"file:{target.resolve()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except (OSError, sqlite3.Error):
        return []
    try:
        raw = conn.execute(
            """SELECT opportunity_id, strategy_id, symbol, side, quote, amount, price,
                      quote_notional, reference_notional, reason_code, created_at
                 FROM paper_orders ORDER BY created_at DESC, rowid DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    orders: list[dict[str, object]] = []
    for row in raw:
        try:
            created = float(row[10])
        except (TypeError, ValueError):
            continue
        orders.append(
            {
                "opportunity_id": str(row[0]),
                "strategy_id": str(row[1]),
                "symbol": str(row[2]),
                "side": str(row[3]),
                "quote": str(row[4]),
                "amount": str(row[5]),
                "price": str(row[6]),
                "quote_notional": str(row[7]),
                "reference_notional": str(row[8]),
                "reason_code": str(row[9]),
                "created_at": created,
            }
        )
    return orders
