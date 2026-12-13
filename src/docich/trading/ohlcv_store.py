"""Durable 5-minute OHLCV and top-of-book spread store for backtests.

The database is private runtime state.  Numeric market values are stored as
strings so they round-trip exactly to ``Decimal``; completeness is evaluated
per UTC day and incomplete days are kept as evidence for a later refetch.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math
import os
from pathlib import Path
import sqlite3
import time
from typing import Iterable, Mapping, Sequence

D = Decimal
BAR_MS = 5 * 60 * 1000
BARS_PER_DAY = 288
DEFAULT_BACKFILL_DAYS = 90
DEFAULT_RETENTION_DAYS = 365
# Raw book-top samples are only needed while their 5-minute bucket can still
# receive observations.  Once a bucket has been closed for this long the
# aggregate ``book_top_5m`` row is final and the samples can be dropped.
BOOK_TOP_SAMPLE_GRACE_S = 86400.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume TEXT NOT NULL,
    utc_date TEXT NOT NULL,
    PRIMARY KEY (symbol, ts_ms)
);
CREATE TABLE IF NOT EXISTS days (
    symbol TEXT NOT NULL,
    utc_date TEXT NOT NULL,
    bar_count INTEGER NOT NULL,
    complete INTEGER NOT NULL,
    fetched_at REAL NOT NULL,
    PRIMARY KEY (symbol, utc_date)
);
CREATE TABLE IF NOT EXISTS book_top_5m (
    symbol TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    spread_bps_median TEXT NOT NULL,
    spread_bps_max TEXT NOT NULL,
    samples INTEGER NOT NULL,
    PRIMARY KEY (symbol, ts_ms)
);
CREATE TABLE IF NOT EXISTS book_top_samples (
    symbol TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    spread_bps TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bars_symbol_date
    ON bars(symbol, utc_date);
CREATE INDEX IF NOT EXISTS book_top_samples_bucket
    ON book_top_samples(symbol, ts_ms);
"""


@dataclass(frozen=True)
class DayStatus:
    symbol: str
    utc_date: str
    bar_count: int
    complete: bool
    fetched_at: float


@dataclass(frozen=True)
class BookTop:
    symbol: str
    ts_ms: int
    spread_bps_median: Decimal
    spread_bps_max: Decimal
    samples: int


def ohlcv_db_path(state_dir: Path) -> Path:
    """The configured location below the global docich state directory."""
    return Path(state_dir) / "trading" / "ohlcv" / "ohlcv_5m.sqlite"


def trading_ohlcv_db_path(trading_dir: Path) -> Path:
    """The same database when the caller already holds ``<state>/trading``."""
    return Path(trading_dir) / "ohlcv" / "ohlcv_5m.sqlite"


def utc_date_for_ms(ts_ms: int) -> str:
    return datetime.fromtimestamp(int(ts_ms) / 1000, tz=timezone.utc).date().isoformat()


def day_start_ms(utc_date: str) -> int:
    day = date.fromisoformat(str(utc_date))
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def bucket_start_ms(ts_ms: int) -> int:
    return int(ts_ms) // BAR_MS * BAR_MS


def _valid_symbol(symbol: object) -> str:
    value = str(symbol).strip()
    if not value:
        raise ValueError("symbol must be non-empty")
    return value


def _finite_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        result = D(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def _parse_bar(row: object) -> tuple[int, str, str, str, str, str] | None:
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        return None
    raw_ts = row[0]
    if isinstance(raw_ts, bool):
        return None
    try:
        ts_float = float(raw_ts)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(ts_float) or ts_float < 0 or ts_float != int(ts_float):
        return None
    values = [_finite_decimal(item) for item in row[1:6]]
    if any(item is None for item in values):
        return None
    open_, high, low, close, volume = [str(item) for item in values]
    return int(ts_float), open_, high, low, close, volume


def _median_decimal(values: Sequence[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / D("2")


class OhlcvStore:
    """Small SQLite repository with idempotent upserts and explicit retention."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self._conn = sqlite3.connect(self.path, timeout=5.0)
        self._conn.execute("PRAGMA busy_timeout = 5000")
        self._conn.execute("PRAGMA journal_mode = WAL")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "OhlcvStore":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def upsert_bars(self, symbol: object, rows: Iterable[object]) -> int:
        """Upsert CCXT-shaped bars; malformed rows are ignored, not guessed."""
        key = _valid_symbol(symbol)
        accepted = 0
        with self._conn:
            for row in rows:
                parsed = _parse_bar(row)
                if parsed is None:
                    continue
                ts_ms, open_, high, low, close, volume = parsed
                self._conn.execute(
                    """INSERT OR REPLACE INTO bars
                         (symbol, ts_ms, open, high, low, close, volume, utc_date)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (key, ts_ms, open_, high, low, close, volume, utc_date_for_ms(ts_ms)),
                )
                accepted += 1
        return accepted

    def evaluate_day(self, symbol: object, utc_date: str, *, fetched_at: float | None = None) -> DayStatus:
        """Recompute and persist the completeness marker for one UTC day."""
        key = _valid_symbol(symbol)
        day = date.fromisoformat(str(utc_date))
        stamp = time.time() if fetched_at is None else float(fetched_at)
        rows = self._conn.execute(
            """SELECT ts_ms, open, high, low, close, volume
                 FROM bars WHERE symbol = ? AND utc_date = ? ORDER BY ts_ms""",
            (key, day.isoformat()),
        ).fetchall()
        complete = len(rows) == BARS_PER_DAY
        if complete:
            start = day_start_ms(day.isoformat())
            for index, (ts_ms, open_, high, low, close, volume) in enumerate(rows):
                if int(ts_ms) != start + index * BAR_MS:
                    complete = False
                    break
                try:
                    open_d, high_d, low_d = D(str(open_)), D(str(high)), D(str(low))
                    close_d, volume_d = D(str(close)), D(str(volume))
                except InvalidOperation:
                    complete = False
                    break
                if not (open_d.is_finite() and high_d.is_finite() and low_d.is_finite()
                        and close_d.is_finite() and volume_d.is_finite()):
                    complete = False
                elif open_d <= 0 or high_d <= 0 or low_d <= 0:
                    complete = False
                elif not (low_d <= open_d <= high_d and low_d <= close_d <= high_d):
                    complete = False
                elif close_d <= 0 or volume_d < 0:
                    complete = False
                if not complete:
                    break
        with self._conn:
            self._conn.execute(
                """INSERT OR REPLACE INTO days
                     (symbol, utc_date, bar_count, complete, fetched_at)
                     VALUES (?, ?, ?, ?, ?)""",
                (key, day.isoformat(), len(rows), 1 if complete else 0, stamp),
            )
        return DayStatus(key, day.isoformat(), len(rows), complete, stamp)

    def store_day(
        self,
        symbol: object,
        utc_date: str,
        rows: Iterable[object],
        *,
        fetched_at: float | None = None,
    ) -> DayStatus:
        """Upsert one day's fetched rows and refresh its completeness marker.

        Only bars inside ``utc_date`` that sit exactly on the 5-minute grid are
        stored; rows for other days or off-grid timestamps are ignored.  In the
        same transaction any previously stored off-grid/out-of-day rows for
        this symbol and date are removed, so a refetch can repair a day that a
        stray row would otherwise keep permanently incomplete.
        """
        key = _valid_symbol(symbol)
        day = date.fromisoformat(str(utc_date))
        day_iso = day.isoformat()
        start_ms = day_start_ms(day_iso)
        end_ms = start_ms + 86400 * 1000
        accepted: list[tuple[int, str, str, str, str, str]] = []
        for row in rows:
            parsed = _parse_bar(row)
            if parsed is None:
                continue
            ts_ms = parsed[0]
            if ts_ms < start_ms or ts_ms >= end_ms or ts_ms % BAR_MS != 0:
                continue
            accepted.append(parsed)
        with self._conn:
            self._conn.execute(
                """DELETE FROM bars
                     WHERE symbol = ? AND utc_date = ?
                       AND (ts_ms < ? OR ts_ms >= ? OR ts_ms % ? != 0)""",
                (key, day_iso, start_ms, end_ms, BAR_MS),
            )
            for ts_ms, open_, high, low, close, volume in accepted:
                self._conn.execute(
                    """INSERT OR REPLACE INTO bars
                         (symbol, ts_ms, open, high, low, close, volume, utc_date)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (key, ts_ms, open_, high, low, close, volume, day_iso),
                )
        return self.evaluate_day(symbol, utc_date, fetched_at=fetched_at)

    def day_status(self, symbol: object, utc_date: str) -> DayStatus | None:
        row = self._conn.execute(
            """SELECT bar_count, complete, fetched_at
                 FROM days WHERE symbol = ? AND utc_date = ?""",
            (_valid_symbol(symbol), str(utc_date)),
        ).fetchone()
        if row is None:
            return None
        return DayStatus(_valid_symbol(symbol), str(utc_date), int(row[0]), bool(row[1]), float(row[2]))

    def day_statuses(self, symbol: object, start_date: str, end_date: str) -> dict[str, DayStatus]:
        rows = self._conn.execute(
            """SELECT utc_date, bar_count, complete, fetched_at
                 FROM days WHERE symbol = ? AND utc_date >= ? AND utc_date <= ?""",
            (_valid_symbol(symbol), str(start_date), str(end_date)),
        ).fetchall()
        key = _valid_symbol(symbol)
        return {
            str(day): DayStatus(key, str(day), int(count), bool(complete), float(fetched))
            for day, count, complete, fetched in rows
        }

    def missing_or_incomplete_days(
        self,
        symbol: object,
        start_date: str,
        end_date: str,
    ) -> list[str]:
        """Inclusive UTC date list needing a fetch for one symbol."""
        start = date.fromisoformat(str(start_date))
        end = date.fromisoformat(str(end_date))
        if end < start:
            return []
        known = self.day_statuses(symbol, start.isoformat(), end.isoformat())
        missing: list[str] = []
        current = start
        while current <= end:
            key = current.isoformat()
            status = known.get(key)
            if status is None or not status.complete:
                missing.append(key)
            current += timedelta(days=1)
        return missing

    def bars_for_day(self, symbol: object, utc_date: str) -> list[dict[str, object]]:
        rows = self._conn.execute(
            """SELECT ts_ms, open, high, low, close, volume, utc_date
                 FROM bars WHERE symbol = ? AND utc_date = ? ORDER BY ts_ms""",
            (_valid_symbol(symbol), str(utc_date)),
        ).fetchall()
        return [
            {
                "ts_ms": int(ts_ms), "open": D(str(open_)), "high": D(str(high)),
                "low": D(str(low)), "close": D(str(close)), "volume": D(str(volume)),
                "utc_date": str(day),
            }
            for ts_ms, open_, high, low, close, volume, day in rows
        ]

    def bars_between(self, symbol: object, start_ts_ms: object, end_ts_ms: object) -> list[dict[str, object]]:
        """Ordered bars with inclusive millisecond bounds, exactly as stored."""
        rows = self._conn.execute(
            """SELECT ts_ms, open, high, low, close, volume, utc_date
                 FROM bars WHERE symbol = ? AND ts_ms >= ? AND ts_ms <= ? ORDER BY ts_ms""",
            (_valid_symbol(symbol), int(start_ts_ms), int(end_ts_ms)),
        ).fetchall()
        return [
            {
                "ts_ms": int(ts_ms), "open": D(str(open_)), "high": D(str(high)),
                "low": D(str(low)), "close": D(str(close)), "volume": D(str(volume)),
                "utc_date": str(day),
            }
            for ts_ms, open_, high, low, close, volume, day in rows
        ]

    def complete_days(self, symbol: object, start_date: str, end_date: str) -> list[str]:
        """Ordered UTC dates explicitly marked complete in the inclusive range."""
        rows = self._conn.execute(
            """SELECT utc_date FROM days
                 WHERE symbol = ? AND utc_date >= ? AND utc_date <= ? AND complete = 1
                 ORDER BY utc_date""",
            (_valid_symbol(symbol), str(start_date), str(end_date)),
        ).fetchall()
        return [str(row[0]) for row in rows]

    @staticmethod
    def _book_top_parts(
        symbol: object,
        observed_at_ms: object,
        spread_bps: object,
    ) -> tuple[str, int, str]:
        """Validate one observation into ``(symbol, bucket_start_ms, spread)``."""
        key = _valid_symbol(symbol)
        if isinstance(observed_at_ms, bool):
            raise ValueError("observed_at_ms must be an integer millisecond timestamp")
        try:
            observed_float = float(observed_at_ms)
        except (TypeError, ValueError) as exc:
            raise ValueError("observed_at_ms must be an integer millisecond timestamp") from exc
        if not math.isfinite(observed_float) or observed_float < 0 or observed_float != int(observed_float):
            raise ValueError("observed_at_ms must be an integer millisecond timestamp")
        spread = _finite_decimal(spread_bps)
        if spread is None or spread < 0:
            raise ValueError("spread_bps must be a finite non-negative decimal")
        return key, bucket_start_ms(int(observed_float)), str(spread)

    def _write_book_top_samples(self, prepared: Iterable[tuple[str, int, str]]) -> None:
        """Insert samples and refresh each touched bucket's aggregate at once."""
        touched: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        with self._conn:
            for key, bucket, spread in prepared:
                self._conn.execute(
                    "INSERT INTO book_top_samples (symbol, ts_ms, spread_bps) VALUES (?, ?, ?)",
                    (key, bucket, spread),
                )
                if (key, bucket) not in seen:
                    seen.add((key, bucket))
                    touched.append((key, bucket))
            for key, bucket in touched:
                rows = self._conn.execute(
                    "SELECT spread_bps FROM book_top_samples WHERE symbol = ? AND ts_ms = ?",
                    (key, bucket),
                ).fetchall()
                values = [D(str(row[0])) for row in rows]
                median = _median_decimal(values)
                maximum = max(values)
                self._conn.execute(
                    """INSERT OR REPLACE INTO book_top_5m
                         (symbol, ts_ms, spread_bps_median, spread_bps_max, samples)
                         VALUES (?, ?, ?, ?, ?)""",
                    (key, bucket, str(median), str(maximum), len(values)),
                )

    def record_book_top(self, symbol: object, observed_at_ms: object, spread_bps: object) -> int:
        """Record one spread observation in its 5-minute bucket.

        Samples are kept in a private side table so the median remains exact
        when a worker observes a bucket more than once.  The public contract is
        the aggregate row in ``book_top_5m``.  Returns the bucket start.
        """
        key, bucket, spread = self._book_top_parts(symbol, observed_at_ms, spread_bps)
        self._write_book_top_samples([(key, bucket, spread)])
        return bucket

    def record_book_tops(self, samples: Iterable[object]) -> int:
        """Batch variant of :meth:`record_book_top` in a single transaction.

        Each item is a ``(symbol, observed_at_ms, spread_bps)`` triple; malformed
        items are skipped rather than failing the whole batch (same convention
        as :meth:`upsert_bars`).  Returns the number of samples written.
        """
        prepared: list[tuple[str, int, str]] = []
        for item in samples:
            try:
                symbol, observed_at_ms, spread_bps = item  # type: ignore[misc]
                prepared.append(self._book_top_parts(symbol, observed_at_ms, spread_bps))
            except (TypeError, ValueError):
                continue
        if prepared:
            self._write_book_top_samples(prepared)
        return len(prepared)

    def book_top(self, symbol: object, ts_ms: object) -> BookTop | None:
        row = self._conn.execute(
            """SELECT spread_bps_median, spread_bps_max, samples
                 FROM book_top_5m WHERE symbol = ? AND ts_ms = ?""",
            (_valid_symbol(symbol), int(ts_ms)),
        ).fetchone()
        if row is None:
            return None
        return BookTop(
            _valid_symbol(symbol), int(ts_ms), D(str(row[0])), D(str(row[1])), int(row[2])
        )

    def book_tops_between(self, symbol: object, start_ts_ms: object, end_ts_ms: object) -> list[BookTop]:
        """Ordered aggregate spread rows with inclusive millisecond bounds."""
        rows = self._conn.execute(
            """SELECT ts_ms, spread_bps_median, spread_bps_max, samples
                 FROM book_top_5m WHERE symbol = ? AND ts_ms >= ? AND ts_ms <= ?
                 ORDER BY ts_ms""",
            (_valid_symbol(symbol), int(start_ts_ms), int(end_ts_ms)),
        ).fetchall()
        key = _valid_symbol(symbol)
        return [
            BookTop(key, int(ts_ms), D(str(median)), D(str(maximum)), int(samples))
            for ts_ms, median, maximum, samples in rows
        ]

    def prune_old_days(
        self,
        *,
        now: float | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
    ) -> dict[str, int]:
        """Delete rows strictly older than the UTC retention cutoff date."""
        if type(retention_days) is not int or retention_days <= 0:
            raise ValueError("retention_days must be a positive integer")
        moment = time.time() if now is None else float(now)
        today = datetime.fromtimestamp(moment, tz=timezone.utc).date()
        cutoff = today - timedelta(days=retention_days)
        cutoff_iso = cutoff.isoformat()
        cutoff_ms = day_start_ms(cutoff_iso)
        deleted: dict[str, int] = {}
        with self._conn:
            for table, where, params in (
                ("bars", "utc_date < ?", (cutoff_iso,)),
                ("days", "utc_date < ?", (cutoff_iso,)),
                ("book_top_5m", "ts_ms < ?", (cutoff_ms,)),
                ("book_top_samples", "ts_ms < ?", (cutoff_ms,)),
            ):
                cursor = self._conn.execute(f"DELETE FROM {table} WHERE {where}", params)
                deleted[table] = max(0, int(cursor.rowcount))
            # Raw samples for long-closed 5-minute buckets are dead weight: the
            # aggregate row is already final.  Keep only samples observed within
            # the grace window so a late write cannot resurrect a stale bucket.
            compact_cutoff_ms = int((moment - BOOK_TOP_SAMPLE_GRACE_S) * 1000)
            cursor = self._conn.execute(
                "DELETE FROM book_top_samples WHERE ts_ms < ?", (compact_cutoff_ms,)
            )
            deleted["book_top_samples_compacted"] = max(0, int(cursor.rowcount))
        return deleted


def spread_samples_from_books(books: Mapping[str, object]) -> list[tuple[str, int, Decimal]]:
    """Extract ``(symbol, observed_at_ms, spread_bps)`` from duck-typed books."""
    from .liquidity import spread_bps

    samples: list[tuple[str, int, Decimal]] = []
    for symbol, book in books.items():
        spread = spread_bps(book)
        if spread is None:
            continue
        try:
            as_of = float(getattr(book, "as_of"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(as_of) or as_of < 0:
            continue
        samples.append((str(symbol), int(round(as_of * 1000)), spread))
    return samples
