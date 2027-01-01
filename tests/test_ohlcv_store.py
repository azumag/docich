from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
import sqlite3
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config
from docich.trading.depth import DepthBook, DepthLevel
from docich.trading.market_data import MarketFrame
from docich.trading.models import MarketInfo
from docich.trading.ohlcv_daily import collect_daily_ohlcv, main as ohlcv_daily_main, resolve_target_symbols
from docich.trading.ohlcv_store import (
    BAR_MS,
    BARS_PER_DAY,
    OhlcvStore,
    day_start_ms,
    ohlcv_db_path,
    trading_ohlcv_db_path,
)
from docich.trading.worker import (
    BOOK_TOP_ROTATION_S,
    _book_top_rotation_symbol,
    _fetch_book_top_sample,
    _sample_book_top_rotation,
    run_worker_cycle,
)

D = Decimal
DAY = "2026-12-01"
NOW = datetime(2026, 12, 5, 3, 4, tzinfo=timezone.utc).timestamp()
WORKER_NOW = 1_800_000_000.0


def _rows(day: str = DAY, count: int = BARS_PER_DAY) -> list[list[object]]:
    start = day_start_ms(day)
    return [
        [start + index * BAR_MS, "100", "101", "99", "100.5", "1"]
        for index in range(count)
    ]


def _table_names(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {
            str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    finally:
        conn.close()


def test_schema_is_created_with_private_permissions(tmp_path):
    db = tmp_path / "state" / "trading" / "ohlcv" / "ohlcv_5m.sqlite"
    with OhlcvStore(db):
        pass
    assert {"bars", "days", "book_top_5m"} <= _table_names(db)
    assert db.parent.stat().st_mode & 0o777 == 0o700
    assert db.stat().st_mode & 0o777 == 0o600
    assert ohlcv_db_path(tmp_path / "state") == db
    assert trading_ohlcv_db_path(tmp_path / "state" / "trading") == db


def test_same_symbol_and_timestamp_upsert_is_idempotent(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        row = _rows(count=1)[0]
        assert store.upsert_bars("BTC/JPY", [row]) == 1
        assert store.upsert_bars("BTC/JPY", [row]) == 1
        bars = store.bars_for_day("BTC/JPY", DAY)
        assert len(bars) == 1
        replacement = [row[0], "100", "102", "99", "101.5", "2"]
        store.upsert_bars("BTC/JPY", [replacement])
        bars = store.bars_for_day("BTC/JPY", DAY)
        assert len(bars) == 1
        assert bars[0]["close"] == D("101.5")


def test_288_contiguous_valid_bars_make_a_complete_day(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        status = store.store_day("BTC/JPY", DAY, _rows(), fetched_at=NOW)
        assert status.bar_count == BARS_PER_DAY
        assert status.complete is True
        persisted = store.day_status("BTC/JPY", DAY)
        assert persisted is not None and persisted.complete is True
        assert store.complete_days("BTC/JPY", DAY, DAY) == [DAY]
        start = day_start_ms(DAY)
        assert len(store.bars_between("BTC/JPY", start, start + BAR_MS)) == 2


def test_missing_bar_makes_day_incomplete(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        rows = _rows()[:-1]
        status = store.store_day("BTC/JPY", DAY, rows, fetched_at=NOW)
        assert status.bar_count == BARS_PER_DAY - 1
        assert status.complete is False
        assert store.missing_or_incomplete_days("BTC/JPY", DAY, DAY) == [DAY]


def test_invalid_high_low_relationship_makes_day_incomplete(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        rows = _rows()
        rows[10] = [rows[10][0], "100", "98", "99", "100.5", "1"]
        status = store.store_day("BTC/JPY", DAY, rows, fetched_at=NOW)
        assert status.bar_count == BARS_PER_DAY
        assert status.complete is False


def test_non_contiguous_timestamps_make_day_incomplete(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        rows = _rows()
        # Keep 288 rows inside the UTC day, but replace one aligned slot with
        # a non-aligned timestamp.  Off-grid rows are rejected at ingest, so
        # only the 287 aligned rows are stored and the day stays incomplete.
        replacement = [rows[0][0] + 60_000, *rows[0][1:]]
        rows = [row for index, row in enumerate(rows) if index != 7] + [replacement]
        status = store.store_day("BTC/JPY", DAY, rows, fetched_at=NOW)
        assert status.bar_count == BARS_PER_DAY - 1
        assert status.complete is False


def test_zero_close_or_negative_volume_makes_day_incomplete(tmp_path):
    for column, value in ((4, "0"), (5, "-1")):
        with OhlcvStore(tmp_path / f"ohlcv-{column}.sqlite") as store:
            rows = _rows()
            rows[3][column] = value
            assert store.store_day("BTC/JPY", DAY, rows, fetched_at=NOW).complete is False


def test_prune_removes_data_older_than_365_days(tmp_path):
    old_day = "2024-12-01"
    keep_day = "2025-12-05"
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        store.store_day("BTC/JPY", old_day, _rows(old_day, 1), fetched_at=NOW)
        store.store_day("BTC/JPY", keep_day, _rows(keep_day, 1), fetched_at=NOW)
        old_bucket = store.record_book_top("BTC/JPY", day_start_ms(old_day), "10")
        keep_bucket = store.record_book_top("BTC/JPY", day_start_ms(keep_day), "11")
        deleted = store.prune_old_days(now=NOW, retention_days=365)
        assert deleted["bars"] == 1
        assert deleted["days"] == 1
        assert deleted["book_top_5m"] == 1
        assert store.bars_for_day("BTC/JPY", old_day) == []
        assert store.day_status("BTC/JPY", old_day) is None
        assert store.book_top("BTC/JPY", old_bucket) is None
        assert store.bars_for_day("BTC/JPY", keep_day)
        assert store.book_top("BTC/JPY", keep_bucket) is not None


def test_book_top_aggregates_exact_median_max_and_sample_count(tmp_path):
    bucket = (WORKER_NOW * 1000) // BAR_MS * BAR_MS
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        for offset, spread in ((1_000, "30"), (2_000, "10"), (3_000, "20")):
            assert store.record_book_top("BTC/JPY", int(bucket) + offset, spread) == int(bucket)
        top = store.book_top("BTC/JPY", int(bucket))
        assert top is not None
        assert top.spread_bps_median == D("20")
        assert top.spread_bps_max == D("30")
        assert top.samples == 3
        assert store.book_tops_between("BTC/JPY", int(bucket), int(bucket))[0].samples == 3


def test_book_top_rejects_invalid_spread_without_writing(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        for bad in ("-1", "NaN"):
            try:
                store.record_book_top("BTC/JPY", 300_000, bad)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid spread was accepted")
        assert store.book_top("BTC/JPY", 300_000) is None


class _OhlcvGateway:
    def __init__(self):
        self.calls = []

    def fetch_ohlcv(self, symbol, *, timeframe, since, limit):
        self.calls.append((symbol, timeframe, since, limit))
        day = datetime.fromtimestamp(since / 1000, tz=timezone.utc).date().isoformat()
        return _rows(day)


def test_daily_collection_backfills_missing_window_and_is_idempotent(tmp_path):
    trading_dir = tmp_path / "state" / "trading"
    gateway = _OhlcvGateway()
    sleeps = []
    result = collect_daily_ohlcv(
        trading_dir,
        gateway=gateway,
        symbols=["BTC/JPY"],
        now=NOW,
        backfill_days=2,
        sleep_s=0.01,
        sleep_fn=sleeps.append,
    )
    assert result["error_count"] == 0
    assert result["fetched_day_count"] == 2
    assert result["complete_day_count"] == 2
    assert len(gateway.calls) == 2
    assert sleeps == [0.01, 0.01]
    assert all(call[1] == "5m" and call[3] == 288 for call in gateway.calls)

    gateway.calls.clear()
    second = collect_daily_ohlcv(
        trading_dir,
        gateway=gateway,
        symbols=["BTC/JPY"],
        now=NOW,
        backfill_days=2,
        sleep_s=0,
    )
    assert second["fetched_day_count"] == 0
    assert gateway.calls == []


def test_daily_collection_isolates_one_symbol_failure(tmp_path):
    class FailingGateway(_OhlcvGateway):
        def fetch_ohlcv(self, symbol, **kwargs):
            if symbol == "ETH/JPY":
                raise RuntimeError("public API unavailable")
            return super().fetch_ohlcv(symbol, **kwargs)

    result = collect_daily_ohlcv(
        tmp_path / "state" / "trading",
        gateway=FailingGateway(),
        symbols=["BTC/JPY", "ETH/JPY"],
        now=NOW,
        backfill_days=1,
        sleep_s=0,
    )
    assert result["error_count"] == 1
    assert result["errors"][0]["symbol"] == "ETH/JPY"
    assert result["errors"][0]["error"] == "RuntimeError"
    assert result["complete_day_count"] == 1


def test_store_day_filters_off_grid_and_foreign_rows_and_repairs(tmp_path):
    db = tmp_path / "ohlcv.sqlite"
    off_grid = [day_start_ms(DAY) + 60_000, "100", "101", "99", "100.5", "1"]
    other_day = [day_start_ms("2026-12-02"), "100", "101", "99", "100.5", "1"]
    with OhlcvStore(db) as store:
        # Off-grid and other-day rows in the fetch payload are ignored.
        status = store.store_day("BTC/JPY", DAY, _rows() + [off_grid, other_day], fetched_at=NOW)
        assert status.bar_count == BARS_PER_DAY
        assert status.complete is True
        assert store.bars_for_day("BTC/JPY", "2026-12-02") == []

        # A stray off-grid row written by an older code path must not keep the
        # day permanently incomplete: the next store_day removes it.
        store.upsert_bars("BTC/JPY", [off_grid])
        status = store.store_day("BTC/JPY", DAY, _rows(), fetched_at=NOW)
        assert status.bar_count == BARS_PER_DAY
        assert status.complete is True
        assert store.complete_days("BTC/JPY", DAY, DAY) == [DAY]


def test_store_uses_wal_journal_mode(tmp_path):
    db = tmp_path / "ohlcv.sqlite"
    with OhlcvStore(db) as store:
        mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"


def test_record_book_tops_batch_aggregates_and_skips_malformed(tmp_path):
    bucket = int(WORKER_NOW * 1000) // BAR_MS * BAR_MS
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        written = store.record_book_tops([
            ("BTC/JPY", int(bucket) + 1_000, "30"),
            ("BTC/JPY", int(bucket) + 2_000, "10"),
            ("ETH/JPY", int(bucket) + 1_000, "20"),
            ("BTC/JPY", "not-a-timestamp", "5"),
            ("BTC/JPY", int(bucket) + 3_000, "-1"),
        ])
        assert written == 3
        btc = store.book_top("BTC/JPY", int(bucket))
        assert btc is not None
        assert btc.samples == 2
        assert btc.spread_bps_median == D("20")
        assert btc.spread_bps_max == D("30")
        eth = store.book_top("ETH/JPY", int(bucket))
        assert eth is not None and eth.samples == 1


def test_prune_old_days_compacts_closed_book_top_samples(tmp_path):
    db = tmp_path / "ohlcv.sqlite"
    old_bucket = day_start_ms("2026-11-01")  # closed well over a day before NOW
    recent_bucket = int(NOW * 1000) // BAR_MS * BAR_MS
    with OhlcvStore(db) as store:
        store.record_book_top("BTC/JPY", old_bucket, "10")
        store.record_book_top("BTC/JPY", recent_bucket, "11")
        store.record_book_top("BTC/JPY", recent_bucket + 1_000, "12")
        deleted = store.prune_old_days(now=NOW, retention_days=365)
        assert deleted["book_top_samples_compacted"] == 1
        # The aggregate rows are retained for the full retention window.
        assert store.book_top("BTC/JPY", old_bucket) is not None
        assert store.book_top("BTC/JPY", recent_bucket) is not None
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT ts_ms FROM book_top_samples WHERE symbol = 'BTC/JPY' ORDER BY ts_ms"
        ).fetchall()
    finally:
        conn.close()
    assert [int(row[0]) for row in rows] == [int(recent_bucket), int(recent_bucket)]


def test_daily_main_returns_nonzero_only_when_every_symbol_fails(tmp_path, capsys):
    class _AlwaysFails:
        def fetch_ohlcv(self, symbol, **kwargs):
            raise RuntimeError("public API unavailable")

    rc = ohlcv_daily_main(
        ["--state-dir", str(tmp_path / "state"), "--symbols", "BTC/JPY", "--now", str(NOW), "--backfill-days", "1", "--sleep-s", "0"],
        gateway_factory=lambda: _AlwaysFails(),
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["error_count"] > 0
    assert out["fetched_day_count"] == 0

    class _PartialGateway(_OhlcvGateway):
        def fetch_ohlcv(self, symbol, **kwargs):
            if symbol == "ETH/JPY":
                raise RuntimeError("public API unavailable")
            return super().fetch_ohlcv(symbol, **kwargs)

    rc = ohlcv_daily_main(
        ["--state-dir", str(tmp_path / "state2"), "--symbols", "BTC/JPY,ETH/JPY", "--now", str(NOW), "--backfill-days", "1", "--sleep-s", "0"],
        gateway_factory=lambda: _PartialGateway(),
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["error_count"] == 1
    assert out["complete_day_count"] == 1

    rc = ohlcv_daily_main(
        ["--state-dir", str(tmp_path / "state3"), "--symbols", "BTC/JPY", "--now", str(NOW), "--backfill-days", "1", "--sleep-s", "0"],
        gateway_factory=_OhlcvGateway,
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["error_count"] == 0


def test_target_symbols_are_status_slots_and_fill_history_union(tmp_path):
    trading_dir = tmp_path / "trading"
    trading_dir.mkdir(parents=True)
    (trading_dir / "status.json").write_text(
        json.dumps({"eligible_symbols": ["BTC/JPY"]}), encoding="utf-8"
    )
    slot = trading_dir / "slots" / "ETH_JPY"
    slot.mkdir(parents=True)
    (slot / "slot.json").write_text(
        json.dumps({"schema_version": 1, "symbol": "ETH/JPY", "created_at": 1.0}),
        encoding="utf-8",
    )
    (trading_dir / "paper_strategy_evaluation_history.json").write_text(
        json.dumps({"entries": [{"symbol_scope": {"mode": "include", "symbols": ["XRP/JPY"]}}]}),
        encoding="utf-8",
    )
    conn = sqlite3.connect(trading_dir / "paper.sqlite3")
    try:
        conn.execute("CREATE TABLE paper_fills (symbol TEXT)")
        conn.execute("INSERT INTO paper_fills VALUES ('SOL/JPY')")
        conn.commit()
    finally:
        conn.close()
    assert resolve_target_symbols(trading_dir) == ["BTC/JPY", "ETH/JPY", "SOL/JPY", "XRP/JPY"]


def _market(symbol: str) -> MarketInfo:
    base, quote = symbol.split("/")
    return MarketInfo(
        symbol=symbol,
        base=base,
        quote=quote,
        spot=True,
        active=True,
        amount_step=D("1"),
        min_amount=D("1"),
        min_cost=D("1"),
        market_order_enabled=True,
    )


def _frame(symbol: str) -> MarketFrame:
    timestamps = tuple(WORKER_NOW - (23 - index) * 300 for index in range(24))
    closes = tuple([D("100")] * 23 + [D("104")])
    return MarketFrame(
        symbol=symbol,
        timeframe_seconds=300,
        timestamps=timestamps,
        closes=closes,
        volumes=tuple(D("1") for _ in range(24)),
    )


def _book(symbol: str) -> DepthBook:
    return DepthBook(
        symbol,
        bids=(DepthLevel(D("103.9"), D("1000")),),
        asks=(DepthLevel(D("104.1"), D("1000")),),
        as_of=WORKER_NOW,
    )


class _WorkerGateway:
    max_workers = 1

    def discover_markets(self):
        return {"BTC/JPY": _market("BTC/JPY")}

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        symbol = list(symbols)[0]
        return {symbol: _frame(symbol)}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        symbol = list(symbols)[0]
        return {symbol: _book(symbol)}


def _global(root: Path):
    cfg = root / "docich.toml"
    cfg.write_text(
        "[paths]\nstate_dir = \"run\"\n"
        "[trading]\npaper_worker_enabled = true\ninterval_s = 60\npaper_capital_jpy = 10000\n",
        encoding="utf-8",
    )
    return config.load_global(root, config_path=cfg)


def test_worker_cycle_records_book_top_spread(tmp_path):
    g = _global(tmp_path)
    result = run_worker_cycle(
        g,
        gateway=_WorkerGateway(),
        cycle_index=1,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
    )
    assert result.worker_state == "paper_worker_idle"
    bucket = int(WORKER_NOW * 1000) // BAR_MS * BAR_MS
    with OhlcvStore(ohlcv_db_path(g.state_dir)) as store:
        top = store.book_top("BTC/JPY", bucket)
    assert top is not None
    # bid 103.9 / ask 104.1 around mid 104.0 is approximately 19.23 bps.
    assert D("19.2") < top.spread_bps_median < D("19.3")
    assert top.samples >= 1


def test_worker_cycle_survives_book_top_store_failure(tmp_path):
    g = _global(tmp_path)
    with mock.patch("docich.trading.worker.OhlcvStore", side_effect=sqlite3.Error("db unavailable")):
        result = run_worker_cycle(
            g,
            gateway=_WorkerGateway(),
            cycle_index=1,
            now=WORKER_NOW,
            observation_now_fn=lambda: WORKER_NOW,
        )
    assert result.worker_state == "paper_worker_idle"
    assert (g.state_dir / "trading" / "status.json").is_file()


def test_worker_cycle_survives_book_top_record_failure(tmp_path):
    g = _global(tmp_path)
    with mock.patch.object(OhlcvStore, "record_book_tops", side_effect=sqlite3.Error("write failed")):
        result = run_worker_cycle(
            g,
            gateway=_WorkerGateway(),
            cycle_index=1,
            now=WORKER_NOW,
            observation_now_fn=lambda: WORKER_NOW,
        )
    assert result.worker_state == "paper_worker_idle"
    assert (g.state_dir / "trading" / "status.json").is_file()



def _flat_frame(symbol: str) -> MarketFrame:
    timestamps = tuple(WORKER_NOW - (23 - index) * 300 for index in range(24))
    return MarketFrame(
        symbol=symbol,
        timeframe_seconds=300,
        timestamps=timestamps,
        closes=tuple(D("100") for _ in range(24)),
        volumes=tuple(D("1") for _ in range(24)),
    )


class _FlatWorkerGateway:
    max_workers = 1

    def __init__(self, *, depth_error: bool = False):
        self.depth_calls: list[tuple[tuple[str, ...], int]] = []
        self.depth_error = depth_error

    def discover_markets(self):
        return {"BTC/JPY": _market("BTC/JPY")}

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        symbol = list(symbols)[0]
        return {symbol: _flat_frame(symbol)}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        self.depth_calls.append((tuple(symbols), int(limit)))
        if self.depth_error:
            raise ValueError("depth unavailable")
        symbol = list(symbols)[0]
        return {symbol: _book(symbol)}


def test_book_top_rotation_symbol_uses_wall_clock_slot():
    symbols = ["ETH/JPY", "BTC/JPY"]
    assert _book_top_rotation_symbol(symbols, now=0) == "BTC/JPY"
    assert _book_top_rotation_symbol(symbols, now=60) == "ETH/JPY"
    assert _book_top_rotation_symbol(symbols, now=120) == "BTC/JPY"
    assert _book_top_rotation_symbol([], now=0) is None


def test_worker_cycle_samples_book_top_without_trade_signal(tmp_path):
    g = _global(tmp_path)
    gateway = _FlatWorkerGateway()
    result = run_worker_cycle(
        g,
        gateway=gateway,
        cycle_index=1,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
    )
    assert result.worker_state == "paper_worker_idle"
    assert gateway.depth_calls == [(('BTC/JPY',), 1)]
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    rotation = status["worker_summary"]["book_top_rotation"]
    assert rotation["status"] == "sampled"
    assert rotation["symbol"] == "BTC/JPY"
    bucket = int(WORKER_NOW * 1000) // BAR_MS * BAR_MS
    with OhlcvStore(ohlcv_db_path(g.state_dir)) as store:
        assert store.book_top("BTC/JPY", bucket) is not None


def test_worker_cycle_book_top_sampler_failure_is_observability_only(tmp_path):
    g = _global(tmp_path)
    gateway = _FlatWorkerGateway(depth_error=True)
    result = run_worker_cycle(
        g,
        gateway=gateway,
        cycle_index=1,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
    )
    assert result.worker_state == "paper_worker_idle"
    assert result.error_codes == ()
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    rotation = status["worker_summary"]["book_top_rotation"]
    assert rotation["status"] == "unavailable"
    assert rotation["symbol"] == "BTC/JPY"


def test_book_top_sampler_skips_duplicate_and_low_budget_without_fetch():
    gateway = _FlatWorkerGateway()
    duplicate = _sample_book_top_rotation(
        gateway,
        ["BTC/JPY"],
        observation_now_fn=lambda: WORKER_NOW,
        book_top_store=None,
        remaining_budget_s=120,
        recorded_symbols={"BTC/JPY"},
    )
    assert duplicate["status"] == "already_recorded"
    assert gateway.depth_calls == []
    low_budget = _sample_book_top_rotation(
        gateway,
        ["BTC/JPY"],
        observation_now_fn=lambda: WORKER_NOW,
        book_top_store=object(),
        remaining_budget_s=0,
    )
    assert low_budget["status"] == "skipped_budget"
    assert gateway.depth_calls == []


def test_book_top_sampler_throttle_preserves_the_first_outcome():
    gateway = _FlatWorkerGateway()
    rotation = _sample_book_top_rotation(
        gateway,
        ["BTC/JPY"],
        observation_now_fn=lambda: WORKER_NOW,
        book_top_store=None,
        remaining_budget_s=120,
        previous_rotation={
            "rotation_slot": int(WORKER_NOW // float(BOOK_TOP_ROTATION_S)),
            "status": "throttled",
            "previous_status": "unavailable",
        },
    )
    assert rotation["status"] == "throttled"
    assert rotation["previous_status"] == "unavailable"
    assert gateway.depth_calls == []


def test_worker_cycle_reports_book_top_record_error(tmp_path):
    g = _global(tmp_path)
    gateway = _FlatWorkerGateway()
    with mock.patch.object(OhlcvStore, "record_book_tops", side_effect=sqlite3.Error("write failed")):
        result = run_worker_cycle(
            g,
            gateway=gateway,
            cycle_index=1,
            now=WORKER_NOW,
            observation_now_fn=lambda: WORKER_NOW,
        )
    assert result.worker_state == "paper_worker_idle"
    assert result.error_codes == ()
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    rotation = status["worker_summary"]["book_top_rotation"]
    assert rotation["status"] == "record_error"
    assert rotation["symbol"] == "BTC/JPY"


def test_worker_cycle_throttles_rotation_to_one_attempt_per_minute(tmp_path):
    g = _global(tmp_path)
    gateway = _FlatWorkerGateway()
    observation_times = {1: WORKER_NOW, 2: WORKER_NOW + 10.0}
    for cycle_index in (1, 2):
        result = run_worker_cycle(
            g,
            gateway=gateway,
            cycle_index=cycle_index,
            now=WORKER_NOW,
            observation_now_fn=lambda cycle_index=cycle_index: observation_times[cycle_index],
        )
        assert result.worker_state == "paper_worker_idle"
    assert gateway.depth_calls == [(('BTC/JPY',), 1)]
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    rotation = status["worker_summary"]["book_top_rotation"]
    assert rotation["status"] == "throttled"
    assert rotation["previous_status"] == "sampled"


class _DiscoveryFailWorkerGateway(_FlatWorkerGateway):
    def discover_markets(self):
        raise ValueError("discovery unavailable")


def test_worker_cycle_error_status_preserves_allowlisted_rotation(tmp_path):
    g = _global(tmp_path)
    result = run_worker_cycle(
        g,
        gateway=_FlatWorkerGateway(),
        cycle_index=1,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
    )
    assert result.worker_state == "paper_worker_idle"
    result = run_worker_cycle(
        g,
        gateway=_DiscoveryFailWorkerGateway(),
        cycle_index=2,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
    )
    assert result.worker_state == "paper_worker_degraded"
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    rotation = status["worker_summary"]["book_top_rotation"]
    assert rotation["status"] == "sampled"
    assert rotation["symbol"] == "BTC/JPY"
    assert rotation["recorded_samples"] == 1


class _TradingBookFailWorkerGateway(_FlatWorkerGateway):
    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        symbol = list(symbols)[0]
        return {symbol: _frame(symbol)}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        self.depth_calls.append((tuple(symbols), int(limit)))
        if int(limit) != 1:
            raise ValueError("trading book unavailable")
        symbol = list(symbols)[0]
        return {symbol: _book(symbol)}


def test_failed_trading_book_does_not_suppress_rotation_sample(tmp_path):
    g = _global(tmp_path)
    gateway = _TradingBookFailWorkerGateway()
    result = run_worker_cycle(
        g,
        gateway=gateway,
        cycle_index=1,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
    )
    assert result.worker_state == "paper_worker_idle"
    assert (('BTC/JPY',), 20) in gateway.depth_calls
    assert (('BTC/JPY',), 1) in gateway.depth_calls
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    rotation = status["worker_summary"]["book_top_rotation"]
    assert rotation["status"] == "sampled"



def test_worker_cycle_low_budget_skips_rotation_without_fetch(tmp_path):
    g = _global(tmp_path)
    gateway = _FlatWorkerGateway()
    ticks = iter([0.0] + [999.0] * 100)

    def monotonic():
        return next(ticks, 999.0)

    run_worker_cycle(
        g,
        gateway=gateway,
        cycle_index=1,
        now=WORKER_NOW,
        observation_now_fn=lambda: WORKER_NOW,
        monotonic_fn=monotonic,
    )
    assert gateway.depth_calls == []
    status = json.loads((g.state_dir / "trading" / "status.json").read_text(encoding="utf-8"))
    assert status["worker_summary"]["book_top_rotation"]["status"] == "skipped_budget"


class _TopBookGateway:
    def __init__(self, *, mismatched: bool = False):
        self.top_calls = []
        self.depth_calls = []
        self.mismatched = mismatched

    def fetch_top_books(self, symbols, *, now, limit=1):
        self.top_calls.append((tuple(symbols), int(limit)))
        symbol = list(symbols)[0]
        if self.mismatched:
            return {symbol: _book("ETH/JPY")}
        return {symbol: _book(symbol)}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        self.depth_calls.append((tuple(symbols), int(limit)))
        symbol = list(symbols)[0]
        return {symbol: _book(symbol)}


def test_book_top_sample_prefers_top_books_and_rejects_mismatch(tmp_path):
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        gateway = _TopBookGateway()
        books, recorded, record_error = _fetch_book_top_sample(
            gateway, "BTC/JPY", now=WORKER_NOW, book_top_store=store,
        )
        assert "BTC/JPY" in books
        assert recorded == 1
        assert record_error is False
        assert gateway.top_calls == [(('BTC/JPY',), 1)]
        assert gateway.depth_calls == []

        mismatched = _TopBookGateway(mismatched=True)
        books, recorded, record_error = _fetch_book_top_sample(
            mismatched, "BTC/JPY", now=WORKER_NOW, book_top_store=store,
        )
        assert books == {}
        assert recorded == 0
        assert record_error is False
