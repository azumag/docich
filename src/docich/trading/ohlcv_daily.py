"""Daily public OHLCV collection for the M3 backtest data foundation.

Run as ``python3 -m docich.trading.ohlcv_daily``.  The command uses public
market data only and writes the private SQLite store below the trading state
directory.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import time
from typing import Callable, Iterable, Mapping

from ..config import load_global
from .exchanges.bitbank_ccxt import BitbankPublicGateway, CCXTUnavailableError
from .ohlcv_store import (
    DEFAULT_BACKFILL_DAYS,
    DEFAULT_RETENTION_DAYS,
    OhlcvStore,
    day_start_ms,
    trading_ohlcv_db_path,
)
from .symbol_slots import read_slot_layout, validate_symbol

TIMEFRAME = "5m"


def _read_status_symbols(trading_dir: Path) -> set[str]:
    try:
        raw = json.loads((Path(trading_dir) / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    symbols = raw.get("eligible_symbols") if isinstance(raw, Mapping) else None
    if not isinstance(symbols, list):
        return set()
    return {str(symbol) for symbol in symbols if str(symbol).strip()}


def _read_fill_symbols(trading_dir: Path) -> set[str]:
    path = Path(trading_dir) / "paper.sqlite3"
    if not path.is_file():
        return set()
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        rows = conn.execute("SELECT DISTINCT symbol FROM paper_fills").fetchall()
    except sqlite3.Error:
        return set()
    finally:
        if conn is not None:
            conn.close()
    return {str(row[0]) for row in rows if str(row[0]).strip()}


def _read_evaluation_history_symbols(trading_dir: Path) -> set[str]:
    """Symbols explicitly scoped by past experiment evaluations, when recorded."""
    root = Path(trading_dir)
    paths = [root / "paper_strategy_evaluation_history.json"]
    try:
        slot_entries = sorted((root / "slots").iterdir(), key=lambda item: item.name)
    except OSError:
        slot_entries = []
    for directory in slot_entries:
        if directory.is_symlink() or not directory.is_dir():
            continue
        candidate = directory / "paper_strategy_evaluation_history.json"
        if not candidate.is_symlink():
            paths.append(candidate)
    symbols: set[str] = set()
    for path in paths:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        entries = raw.get("entries") if isinstance(raw, Mapping) else None
        if not isinstance(entries, list):
            continue
        for entry in entries:
            scope = entry.get("symbol_scope") if isinstance(entry, Mapping) else None
            if not isinstance(scope, Mapping) or scope.get("mode") != "include":
                continue
            raw_symbols = scope.get("symbols")
            if not isinstance(raw_symbols, list):
                continue
            for item in raw_symbols:
                try:
                    symbols.add(validate_symbol(item))
                except Exception:
                    continue
    return symbols


def resolve_target_symbols(trading_dir: Path) -> list[str]:
    """Current eligible symbols plus symbols evidenced by experiments, slots and fills."""
    root = Path(trading_dir)
    symbols = _read_status_symbols(root) | _read_fill_symbols(root) | _read_evaluation_history_symbols(root)
    try:
        symbols.update(read_slot_layout(root).dedicated)
    except Exception:
        pass
    return sorted(symbols)


def update_dates(
    store: OhlcvStore,
    symbol: str,
    *,
    now: float,
    backfill_days: int = DEFAULT_BACKFILL_DAYS,
) -> list[str]:
    """Missing/incomplete UTC dates in the rolling backfill window.

    The previous UTC day is the newest eligible date; the current day is never
    requested because its 288 bars cannot be complete yet.  On a first run the
    whole window is missing, which naturally performs the 90-day backfill.
    Later runs contain only the new previous day and days still absent or
    marked incomplete.
    """
    if type(backfill_days) is not int or backfill_days <= 0:
        raise ValueError("backfill_days must be a positive integer")
    today = datetime.fromtimestamp(float(now), tz=timezone.utc).date()
    end = today - timedelta(days=1)
    start = end - timedelta(days=backfill_days - 1)
    return store.missing_or_incomplete_days(symbol, start.isoformat(), end.isoformat())


def collect_daily_ohlcv(
    trading_dir: Path,
    *,
    gateway,
    symbols: Iterable[str] | None = None,
    now: float | None = None,
    backfill_days: int = DEFAULT_BACKFILL_DAYS,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    sleep_s: float = 0.2,
    sleep_fn: Callable[[float], object] = time.sleep,
) -> dict[str, object]:
    """Fetch missing daily bars and prune old data; failures are isolated."""
    moment = time.time() if now is None else float(now)
    target_symbols = sorted({str(item) for item in symbols if str(item).strip()}) if symbols is not None else resolve_target_symbols(trading_dir)
    store = OhlcvStore(trading_ohlcv_db_path(trading_dir))
    errors: list[dict[str, str]] = []
    fetched: list[dict[str, object]] = []
    requested_count = 0
    try:
        for symbol in target_symbols:
            try:
                dates = update_dates(store, symbol, now=moment, backfill_days=backfill_days)
            except Exception as exc:
                errors.append({"symbol": symbol, "utc_date": "", "error": type(exc).__name__})
                continue
            requested_count += len(dates)
            for utc_date in dates:
                try:
                    rows = gateway.fetch_ohlcv(
                        symbol,
                        timeframe=TIMEFRAME,
                        since=day_start_ms(utc_date),
                        limit=288,
                    )
                    status = store.store_day(symbol, utc_date, rows, fetched_at=moment)
                    fetched.append({
                        "symbol": symbol,
                        "utc_date": utc_date,
                        "bar_count": status.bar_count,
                        "complete": status.complete,
                    })
                except Exception as exc:
                    errors.append({"symbol": symbol, "utc_date": utc_date, "error": type(exc).__name__})
                if sleep_s > 0:
                    sleep_fn(float(sleep_s))
        deleted = store.prune_old_days(now=moment, retention_days=retention_days)
    finally:
        store.close()
    return {
        "schema_version": 1,
        "as_of": moment,
        "symbols": target_symbols,
        "requested_day_count": requested_count,
        "fetched_day_count": len(fetched),
        "complete_day_count": sum(1 for item in fetched if item.get("complete") is True),
        "days": fetched,
        "error_count": len(errors),
        "errors": errors,
        "pruned": deleted,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m docich.trading.ohlcv_daily",
        description="collect missing public bitbank 5m OHLCV days into the private backtest store",
    )
    parser.add_argument("--config", metavar="TOML", help="docich config used to resolve paths.state_dir")
    parser.add_argument("--state-dir", metavar="PATH", help="global docich state directory (overrides --config)")
    parser.add_argument("--symbols", metavar="CSV", help="comma-separated symbols; default: status + slot + fill history")
    parser.add_argument("--backfill-days", type=int, default=DEFAULT_BACKFILL_DAYS, metavar="N")
    parser.add_argument("--retention-days", type=int, default=DEFAULT_RETENTION_DAYS, metavar="N")
    parser.add_argument("--sleep-s", type=float, default=0.2, metavar="SECONDS")
    parser.add_argument("--now", type=float, default=None, metavar="EPOCH", help=argparse.SUPPRESS)
    return parser


def _global_state_dir(args) -> Path:
    if args.state_dir:
        return Path(args.state_dir).expanduser()
    if args.config:
        config = load_global(Path.cwd(), config_path=Path(args.config).expanduser())
        return config.state_dir
    return Path.cwd() / "run"


def main(argv: list[str] | None = None, *, gateway_factory=None) -> int:
    args = _parser().parse_args(argv)
    gateway_factory = BitbankPublicGateway if gateway_factory is None else gateway_factory
    if args.backfill_days <= 0 or args.retention_days <= 0 or args.sleep_s < 0:
        print("ohlcv_daily: backfill/retention days must be positive and sleep_s non-negative", file=sys.stderr)
        return 2
    symbols = None
    if args.symbols is not None:
        symbols = [item.strip() for item in str(args.symbols).split(",") if item.strip()]
    try:
        gateway = gateway_factory()
    except CCXTUnavailableError as exc:
        print(f"ohlcv_daily: {exc}", file=sys.stderr)
        return 2
    result = collect_daily_ohlcv(
        _global_state_dir(args) / "trading",
        gateway=gateway,
        symbols=symbols,
        now=args.now,
        backfill_days=args.backfill_days,
        retention_days=args.retention_days,
        sleep_s=args.sleep_s,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    # Exit non-zero only when every target symbol failed and nothing was
    # stored.  Partial failures return 0: the JSON report carries
    # ``error_count``/``errors`` for observability, incomplete days stay
    # eligible for the next daily run, and systemd only needs the hard-failure
    # signal to notice a fully broken collection.
    symbols = {str(item) for item in result.get("symbols") or ()}
    errored_symbols = {
        str(item.get("symbol")) for item in result.get("errors") or () if isinstance(item, Mapping)
    }
    total_failure = (
        bool(symbols)
        and symbols <= errored_symbols
        and int(result.get("fetched_day_count") or 0) == 0
    )
    return 1 if total_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
