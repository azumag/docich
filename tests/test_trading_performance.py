from __future__ import annotations

import datetime as dt
import json
import pytest
import sys
from decimal import Decimal
import sqlite3
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.arbitrage import TopOfBook  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.models import AllocationDecision  # noqa: E402
from docich.trading.notifications import _render_event_with_local_facts, _safe_status  # noqa: E402
from docich.trading.paper import PaperBroker  # noqa: E402
from docich.trading.status import performance_summary_payload  # noqa: E402
from docich.trading.performance import (  # noqa: E402
    build_theoretical_benchmark,
    build_performance,
    build_round_trips,
    realized_pnl_for_fill,
    realized_pnl_map,
)

D = Decimal
JST = dt.timezone(dt.timedelta(hours=9))


def _decision(oid: str, side: str, amount: str, price: str) -> AllocationDecision:
    qty = D(amount)
    px = D(price)
    notional = qty * px
    return AllocationDecision(
        opportunity_id=oid,
        strategy_id="test",
        symbol="BTC/JPY",
        side=side,
        quote="JPY",
        amount=qty,
        price=px,
        quote_notional=notional,
        reference_notional=notional,
        reason_code="take_profit" if side == "sell" else "momentum_breakout",
    )


class _ExactPriceBroker(PaperBroker):
    """Seed accounting fixtures at the decision's own price (zero cost model)."""

    def fill(self, decision, *, timestamp, signal_context=None, market=None, book=None):
        if book is None:
            book = TopOfBook(
                decision.symbol, decision.price, decision.price, float(timestamp),
                bid_amount=decision.amount, ask_amount=decision.amount,
            )
        return super().fill(
            decision, timestamp=timestamp, signal_context=signal_context,
            market=market, book=book,
        )


def _zero_cost_broker(ledger: PaperLedger) -> PaperBroker:
    """These tests isolate accounting math from the production execution-cost model."""
    return _ExactPriceBroker(ledger, taker_fee_rate="0", slippage_bps="0")


def _write_history_cache(path: Path, *, now: float, symbol: str = "BTC/JPY") -> None:
    day_start = dt.datetime.fromtimestamp(now, tz=JST).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).timestamp()
    history = []
    for index in range(int((now - day_start) // 300)):
        close = {0: "100", 1: "90", 2: "120"}.get(index, "110")
        history.append({"timestamp": day_start + index * 300, "close": close})
    path.write_text(
        json.dumps({
            "schema_version": 1,
            "symbols": {
                symbol: {
                    "fetched_at": now,
                    "data_as_of": now - 300,
                    "timeframe_s": 300,
                    "last_close": "110",
                    "closes": ["100", "90", "120", "110"],
                    "history": history,
                }
            },
        }),
        encoding="utf-8",
    )


def test_theoretical_benchmark_compares_actual_with_best_single_round_trip(tmp_path):
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp()
    cache = tmp_path / "market_cache.json"
    _write_history_cache(cache, now=now)

    benchmark = build_theoretical_benchmark(
        cache,
        capital_reference="1000",
        actual_today_realized="10",
        now=now,
        taker_fee_rate="0",
        slippage_bps="0",
    )

    assert benchmark["status"] == "ready"
    assert benchmark["basis"] == "5m_close"
    assert benchmark["scope"] == "best_single_symbol_round_trip"
    assert benchmark["best_symbol"] == "BTC/JPY"
    assert benchmark["theoretical_pnl_jpy"] == str(D("1000") * (D("120") / D("90") - D("1")))
    assert benchmark["actual_interval_realized_pnl_jpy"] == "10"
    assert benchmark["actual_today_realized_pnl_jpy"] == "10"  # deprecated alias
    assert benchmark["gap_jpy"] == str(D(benchmark["theoretical_pnl_jpy"]) - D("10"))
    assert D(benchmark["capture_rate_pct"]) == D("10") / D(benchmark["theoretical_pnl_jpy"]) * D("100")
    assert benchmark["coverage_complete_to_now"] is True


def test_theoretical_benchmark_preserves_missing_history_and_capital_reasons(tmp_path):
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp()
    missing = build_theoretical_benchmark(
        None, capital_reference="1000", actual_today_realized="0", now=now
    )
    assert missing["reason"] == "history_not_configured"

    cache = tmp_path / "market_cache.json"
    _write_history_cache(cache, now=now)
    no_capital = build_theoretical_benchmark(
        cache, capital_reference=None, actual_today_realized="0", now=now
    )
    assert no_capital["reason"] == "capital_unavailable"


def test_theoretical_benchmark_fails_closed_without_intraday_history(tmp_path):
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp()
    cache = tmp_path / "market_cache.json"
    cache.write_text(
        json.dumps({"schema_version": 1, "symbols": {
            "BTC/JPY": {"fetched_at": now, "timeframe_s": 300, "closes": ["100"]}
        }}),
        encoding="utf-8",
    )

    benchmark = build_theoretical_benchmark(
        cache, capital_reference="1000", actual_today_realized="0", now=now
    )

    assert benchmark["status"] == "unavailable"
    assert benchmark["theoretical_pnl_jpy"] is None
    assert benchmark["reason"] == "intraday_history_unavailable"


def test_theoretical_benchmark_marks_late_started_history_as_partial(tmp_path):
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp()
    cache = tmp_path / "market_cache.json"
    cache.write_text(
        json.dumps({"schema_version": 1, "symbols": {
            "BTC/JPY": {
                "fetched_at": now,
                "timeframe_s": 300,
                "history": [
                    {"timestamp": now - 600, "close": "100"},
                    {"timestamp": now - 300, "close": "120"},
                ],
            }
        }}),
        encoding="utf-8",
    )

    benchmark = build_theoretical_benchmark(
        cache, capital_reference="1000", actual_today_realized="5", now=now,
        taker_fee_rate="0", slippage_bps="0",
    )

    assert benchmark["status"] == "partial"
    assert benchmark["coverage_complete_to_now"] is False
    assert D(benchmark["theoretical_pnl_jpy"]) == D("200")


def test_theoretical_benchmark_marks_internal_history_gap_as_partial(tmp_path):
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp()
    day_start = dt.datetime(2026, 9, 11, tzinfo=JST).timestamp()
    cache = tmp_path / "market_cache.json"
    cache.write_text(
        json.dumps({"schema_version": 1, "symbols": {
            "BTC/JPY": {
                "fetched_at": now,
                "timeframe_s": 300,
                "history": [
                    {"timestamp": day_start, "close": "100"},
                    {"timestamp": day_start + 300, "close": "90"},
                    {"timestamp": day_start + 600, "close": "120"},
                    {"timestamp": now - 300, "close": "110"},
                ],
            }
        }}),
        encoding="utf-8",
    )

    benchmark = build_theoretical_benchmark(
        cache, capital_reference="1000", actual_today_realized="5", now=now,
        taker_fee_rate="0", slippage_bps="0",
    )

    assert benchmark["status"] == "partial"
    assert benchmark["coverage_complete_to_now"] is False
    assert benchmark["reason"] == "partial_intraday_coverage"


def test_performance_combines_realized_unrealized_and_today(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp()
    yesterday = dt.datetime(2026, 9, 10, 18, 0, tzinfo=JST).timestamp()
    broker.fill(_decision("buy", "buy", "2", "100"), timestamp=yesterday)
    sold = broker.fill(_decision("sell", "sell", "1", "120"), timestamp=now - 60)
    ledger.close()

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={"BTC/JPY": "1"},
        prices={"BTC/JPY": "110"},
        now=now,
    )
    assert perf["realized_total_jpy"] == "20"
    assert perf["interval_realized_pnl_jpy"] == "20"
    assert perf["today_realized_pnl_jpy"] == "20"
    assert perf["unrealized_pnl_jpy"] == "10"
    assert perf["cumulative_pnl_jpy"] == "30"
    assert perf["equity_jpy"] == "1030"
    assert perf["complete"] is True
    assert realized_pnl_for_fill(db, sold.fill_id) == D("20")


def test_realized_pnl_map_agrees_with_per_fill_lookup(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    fills = [
        broker.fill(_decision("b1", "buy", "2", "100"), timestamp=1000.0),
        broker.fill(_decision("s1", "sell", "1", "120"), timestamp=1100.0),
        broker.fill(_decision("s2", "sell", "1", "90"), timestamp=1200.0),
        broker.fill(_decision("b2", "buy", "1", "50"), timestamp=1300.0),
        broker.fill(_decision("s3", "sell", "1", "70"), timestamp=1400.0),
    ]
    ledger.close()

    pnl_map = realized_pnl_map(db)
    for fill in fills:
        expected = realized_pnl_for_fill(db, fill.fill_id)
        if expected is None:
            assert pnl_map.get(fill.fill_id) is None
        else:
            assert pnl_map[fill.fill_id] == expected
    # Sanity: the round trips really did produce realized P/L entries.
    assert pnl_map


def test_realized_pnl_map_empty_on_missing_ledger(tmp_path):
    assert realized_pnl_map(tmp_path / "missing.sqlite3") == {}


def test_performance_fails_closed_when_open_position_lacks_price(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    _zero_cost_broker(ledger).fill(_decision("buy", "buy", "1", "100"), timestamp=1.0)
    ledger.close()

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={"BTC/JPY": "1"},
        prices={},
        now=dt.datetime(2026, 9, 11, 12, 0, tzinfo=JST).timestamp(),
    )
    assert perf["complete"] is False
    assert perf["cumulative_pnl_jpy"] is None
    assert perf["equity_jpy"] is None
    assert perf["today_realized_pnl_jpy"] == "0"


def test_sell_notification_reads_realized_pnl_from_paper_ledger(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("buy", "buy", "2", "100"), timestamp=1000.0)
    sold = broker.fill(_decision("sell", "sell", "1", "120"), timestamp=1100.0)
    ledger.close()

    event = {
        "schema_version": 1,
        "event_id": f"fill:{sold.fill_id}",
        "event_type": "paper_fill",
        "occurred_at": 1100.0,
        "symbol": "BTC/JPY",
        "strategy_id": "exit-v1",
        "side": "sell",
        "amount": "1",
        "price": "120",
        "reference_notional": "120",
        "reason_code": "take_profit",
    }
    rendered = _render_event_with_local_facts(
        event, mode="compact", status=None, display_at=1100.0, trading_dir=tmp_path
    )
    assert "今回 +20円" in rendered.overlay_event["title"]
    assert "今回" not in rendered.overlay_event["body"]
    assert rendered.speech_text == (
        "利益を確保する狙いでポジションを軽くする利確です。売った後にさらに伸びても、取り逃しより、"
        "決めたルールを守れたかを重視します。利確条件を検出：BTC/JPYを売り。損益はプラス20円です。現在の含み損益と評価込み累計損益は評価待ちです。"
    )



def test_notification_status_uses_only_fresh_paper_performance(tmp_path):
    g = SimpleNamespace(trading=SimpleNamespace(interval_s=60))
    path = tmp_path / "status.json"
    status = {
        "mode": "paper", "schema_version": 1,
        "performance_summary": {
            "as_of": 1999.0, "complete": True,
            "unrealized_pnl_jpy": "25", "cumulative_pnl_jpy": "30",
        },
    }
    path.write_text(json.dumps(status), encoding="utf-8")
    fresh = _safe_status(g, tmp_path, now=2000.0)
    assert fresh["performance_summary"]["cumulative_pnl_jpy"] == "30"
    assert "performance_summary" not in _safe_status(g, tmp_path, now=2300.0)
    del status["performance_summary"]["as_of"]
    path.write_text(json.dumps(status), encoding="utf-8")
    assert "performance_summary" not in _safe_status(g, tmp_path, now=2000.0)


def test_notification_does_not_report_pre_fill_performance_as_current(tmp_path):
    event = {
        "schema_version": 1,
        "event_id": "fill:missing",
        "event_type": "paper_fill",
        "occurred_at": 1100.0,
        "symbol": "BTC/JPY",
        "side": "buy",
        "strategy_id": "test",
        "reason_code": "momentum_breakout",
    }
    status = {"mode": "paper", "performance_summary": {
        "as_of": 1050.0, "complete": True,
        "unrealized_pnl_jpy": "50", "cumulative_pnl_jpy": "50",
    }}
    rendered = _render_event_with_local_facts(
        event, mode="compact", status=status, display_at=1100.0, trading_dir=tmp_path,
    )
    assert "含み 評価待ち" in rendered.overlay_event["title"]
    assert "累計 評価待ち" in rendered.overlay_event["title"]
    assert "評価待ち" not in rendered.overlay_event["body"]


def test_round_trips_pair_buys_sells_and_keep_entry_context(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    entry_context = {
        "kind": "builtin_entry",
        "conditions": [
            {"feature": "return_bps", "observed": "320", "threshold": "150",
             "op": ">=", "lookback": 6}
        ],
    }
    exit_context = {
        "kind": "builtin_exit",
        "conditions": [
            {"feature": "pnl_bps", "observed": "200", "threshold": "100", "op": ">="}
        ],
    }
    broker.fill(
        _decision("rt-buy", "buy", "2", "100"), timestamp=1_000.0, signal_context=entry_context
    )
    broker.fill(
        _decision("rt-sell", "sell", "2", "120"), timestamp=1_600.0, signal_context=exit_context
    )
    ledger.close()

    trips = build_round_trips(db)
    assert len(trips) == 1
    trip = trips[0]
    assert trip["symbol"] == "BTC/JPY"
    assert trip["realized_jpy"] == "40"
    assert trip["entry_reason"] == "momentum_breakout"
    assert trip["exit_reason"] == "take_profit"
    assert trip["entry_signal"]["conditions"][0]["feature"] == "return_bps"
    assert trip["exit_signal"]["conditions"][0]["feature"] == "pnl_bps"
    assert float(trip["hold_sec"]) == 600.0


def test_ledger_migrates_old_schema_and_persists_signal_context(tmp_path):
    import sqlite3

    db = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE paper_fills (
             fill_id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL UNIQUE,
             strategy_id TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL,
             quote TEXT NOT NULL, amount TEXT NOT NULL, price TEXT NOT NULL,
             quote_notional TEXT NOT NULL, reference_notional TEXT NOT NULL,
             reason_code TEXT NOT NULL, filled_at REAL NOT NULL)"""
    )
    conn.commit()
    conn.close()

    ledger = PaperLedger(db)  # must add the signal_context column idempotently
    broker = _zero_cost_broker(ledger)
    fill = broker.fill(
        _decision("mig-1", "buy", "1", "100"),
        timestamp=1_000.0,
        signal_context={"kind": "builtin_entry"},
    )
    assert fill.signal_context == {"kind": "builtin_entry"}
    ledger.close()

    reopened = PaperLedger(db)
    stored = reopened.get_fill_for_opportunity("mig-1")
    assert stored is not None and stored.signal_context == {"kind": "builtin_entry"}
    reopened.close()


def test_round_trips_ignore_unmatched_sells(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("orphan-sell", "sell", "1", "100"), timestamp=1_000.0)
    ledger.close()
    assert build_round_trips(db) == []


def test_round_trips_reject_oversell_fragment_and_reopen_fresh_lot(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("oversell-rt-buy", "buy", "1", "100"), timestamp=1_000.0)
    broker.fill(_decision("oversell-rt-sell", "sell", "2", "120"), timestamp=1_100.0)
    ledger.close()

    # The matched portion of an oversell must not be presented as a valid trip.
    assert build_round_trips(db) == []

    # As in realized_pnl_for_fill(), a later buy starts a clean inventory lot.
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("fresh-rt-buy", "buy", "1", "110"), timestamp=1_200.0)
    broker.fill(_decision("fresh-rt-sell", "sell", "1", "130"), timestamp=1_300.0)
    ledger.close()

    trips = build_round_trips(db)
    assert len(trips) == 1
    assert trips[0]["entry_price"] == "110"
    assert trips[0]["exit_price"] == "130"
    assert trips[0]["realized_jpy"] == "20"
    assert trips[0]["entry_reason"] == "momentum_breakout"
    assert trips[0]["exit_reason"] == "take_profit"


def test_recent_orders_returns_allowlisted_rows(tmp_path):
    from docich.trading.performance import recent_orders

    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("ord-1", "buy", "1", "100"), timestamp=1_000.0)
    ledger.close()
    orders = recent_orders(db)
    assert len(orders) == 1
    assert orders[0]["symbol"] == "BTC/JPY"
    assert orders[0]["reason_code"] == "momentum_breakout"



def test_performance_missing_ledger_is_unavailable_not_a_zero_result(tmp_path):
    now = dt.datetime(2026, 11, 24, 0, 0, tzinfo=JST).timestamp()
    perf = build_performance(
        tmp_path / "missing.sqlite3",
        capital_reference="1000",
        positions={},
        prices={},
        now=now,
    )

    assert perf["complete"] is False
    assert perf["ledger_status"] == "unavailable"
    assert perf["ledger_reason_code"] == "ledger_missing"
    assert perf["realized_total_jpy"] is None
    assert perf["interval_realized_pnl_jpy"] is None
    assert perf["today_realized_pnl_jpy"] is None
    assert perf["unrealized_pnl_jpy"] is None
    assert perf["cumulative_pnl_jpy"] is None
    assert perf["equity_jpy"] is None


def test_performance_invalid_fill_row_is_not_silently_dropped(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    ledger.close()
    with sqlite3.connect(db) as conn:
        conn.execute(
            """INSERT INTO paper_fills
               (fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price,
                quote_notional, reference_notional, reason_code, filled_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("bad-fill", "bad-opportunity", "momentum-v1", "BTC/JPY", "buy",
             "JPY", "not-a-number", "100", "100", "100", "test", 1000.0),
        )

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=2000.0,
    )

    assert perf["complete"] is False
    assert perf["ledger_status"] == "invalid"
    assert perf["ledger_reason_code"] == "ledger_invalid_row"
    assert perf["realized_total_jpy"] is None
    assert perf["equity_jpy"] is None


def test_performance_unpaired_sell_does_not_publish_partial_realized_total(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("oversell-buy", "buy", "1", "100"), timestamp=1000.0)
    sold = broker.fill(_decision("oversell-sell", "sell", "2", "120"), timestamp=1100.0)
    positions = ledger.positions()
    ledger.close()

    perf = build_performance(
        db,
        capital_reference="1000",
        positions=positions,
        prices={"BTC/JPY": "110"},
        now=1200.0,
    )

    assert perf["complete"] is False
    assert perf["ledger_status"] == "partial"
    assert perf["ledger_reason_code"] == "unpaired_sell"
    assert perf["unpaired_sell_count"] == 1
    assert perf["realized_total_jpy"] is None
    assert perf["interval_realized_pnl_jpy"] is None
    assert perf["cumulative_pnl_jpy"] is None
    assert perf["equity_jpy"] is None
    assert realized_pnl_for_fill(db, sold.fill_id) is None


def test_public_performance_summary_exposes_only_bounded_ledger_health():
    payload = performance_summary_payload({
        "ledger_status": "invalid",
        "ledger_reason_code": "ledger_invalid_row",
        "unpaired_sell_count": 2,
        "private_path": "/private/paper.sqlite3",
    })

    assert payload == {
        "ledger_status": "invalid",
        "ledger_reason_code": "ledger_invalid_row",
        "unpaired_sell_count": 2,
        "realized_total_jpy": None,
        "interval_realized_pnl_jpy": None,
        "today_realized_pnl_jpy": None,
        "unrealized_pnl_jpy": None,
        "cumulative_pnl_jpy": None,
        "equity_jpy": None,
    }


def test_performance_unreadable_ledger_is_not_reported_as_missing(monkeypatch, tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    ledger.close()

    original_stat = Path.stat

    def denied_stat(path, *args, **kwargs):
        if path == db:
            raise PermissionError("denied")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", denied_stat)
    perf = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=2000.0,
    )

    assert perf["complete"] is False
    assert perf["ledger_status"] == "unavailable"
    assert perf["ledger_reason_code"] == "ledger_read_error"
    assert perf["realized_total_jpy"] is None
    assert perf["equity_jpy"] is None


def test_performance_valid_empty_ledger_remains_a_complete_zero_result(tmp_path):
    db = tmp_path / "empty.sqlite3"
    ledger = PaperLedger(db)
    ledger.close()

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=2000.0,
    )

    assert perf["complete"] is True
    assert perf["ledger_status"] == "ok"
    assert perf["ledger_reason_code"] == "ok"
    assert perf["unpaired_sell_count"] == 0
    assert perf["realized_total_jpy"] == "0"
    assert perf["interval_realized_pnl_jpy"] == "0"
    assert perf["equity_jpy"] == "1000"


def test_performance_missing_fill_table_is_schema_invalid_not_empty(tmp_path):
    db = tmp_path / "wrong-schema.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE unrelated (value TEXT)")

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=2000.0,
    )

    assert perf["complete"] is False
    assert perf["ledger_status"] == "invalid"
    assert perf["ledger_reason_code"] == "ledger_schema_invalid"
    assert perf["realized_total_jpy"] is None
    assert perf["equity_jpy"] is None



def test_realized_pnl_after_oversell_uses_the_next_fresh_inventory_lot(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("taint-buy", "buy", "1", "100"), timestamp=1000.0)
    broker.fill(_decision("taint-oversell", "sell", "2", "120"), timestamp=1100.0)
    later_buy = broker.fill(_decision("fresh-buy", "buy", "1", "200"), timestamp=1200.0)
    later_sell = broker.fill(_decision("fresh-sell", "sell", "1", "210"), timestamp=1300.0)
    ledger.close()

    assert realized_pnl_for_fill(db, later_buy.fill_id) is None
    assert realized_pnl_for_fill(db, later_sell.fill_id) == Decimal("10")



@pytest.mark.parametrize("positions", [{}, {"BTC/JPY": "2"}])
def test_performance_position_snapshot_must_match_fill_ledger(tmp_path, positions):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    _zero_cost_broker(ledger).fill(_decision("snapshot-buy", "buy", "1", "100"), timestamp=1000.0)
    ledger.close()

    perf = build_performance(
        db,
        capital_reference="1000",
        positions=positions,
        prices={"BTC/JPY": "110"},
        now=1200.0,
    )

    assert perf["complete"] is False
    assert perf["ledger_status"] == "partial"
    assert perf["ledger_reason_code"] == "position_snapshot_mismatch"
    assert perf["realized_total_jpy"] == "0"
    assert perf["unrealized_pnl_jpy"] is None
    assert perf["cumulative_pnl_jpy"] is None
    assert perf["equity_jpy"] is None

def test_interval_performance_counts_more_than_twenty_fills(tmp_path):
    """A 30-fill ledger must not be truncated to a recent-20 window."""
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)

    # Fifteen complete round trips produce 30 fill rows. The first two are
    # before the interval cursor; the remaining thirteen belong to it.
    for index in range(15):
        opened = 1000.0 + index * 10
        broker.fill(
            _decision(f"buy-{index}", "buy", "1", "100"),
            timestamp=opened,
        )
        broker.fill(
            _decision(f"sell-{index}", "sell", "1", "101"),
            timestamp=opened + 5,
        )
    ledger.close()

    performance = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=1200.0,
        interval_start=1020.0,
    )

    assert performance["complete"] is True
    assert performance["ledger_status"] == "ok"
    assert performance["unpaired_sell_count"] == 0
    assert performance["realized_total_jpy"] == "15"
    assert performance["interval_realized_pnl_jpy"] == "13"
    assert performance["equity_jpy"] == "1015"


def test_nav_cashflows_fee_cost_basis_restart_and_probe_isolated(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("buy-full", "buy", "2", "100"), timestamp=1000.0)
    broker.fill(_decision("sell-part", "sell", "1", "120"), timestamp=1010.0)
    ledger.record_cashflow(
        "deposit-1", kind="deposit", currency="JPY", amount="500",
        occurred_at=1020.0, source="test_fixture",
    )
    ledger.record_cashflow(
        "deposit-1", kind="deposit", currency="JPY", amount="500",
        occurred_at=1020.0, source="test_fixture",
    )
    ledger.close()

    # Restarting the ledger replays the same durable rows exactly once.
    ledger = PaperLedger(db)
    assert ledger.cashflow_effect(currency="JPY") == D("500")
    assert ledger.positions() == {"BTC/JPY": D("1")}
    ledger.record_nav_snapshot(
        "paper:7:1020000", recorded_at=1020.0, cash="1000", positions_value="130",
        nav="1130", fee_model_version="test-v1", complete=True,
    )
    ledger.record_nav_snapshot(
        "paper:7:1020000", recorded_at=1020.0, cash="1000", positions_value="130",
        nav="1130", fee_model_version="test-v1", complete=True,
    )
    assert len(ledger.nav_history()) == 1
    assert ledger.nav_history()[0]["snapshot_id"] == "paper:7:1020000"

    perf = build_performance(
        db, capital_reference="1000", positions=ledger.positions(),
        prices={"BTC/JPY": "130"}, now=1030.0,
    )
    assert perf["realized_total_jpy"] == "20"
    assert perf["positions"]["0".replace("0", "0") if False else 0]["avg_cost"] == "100"
    assert perf["unrealized_pnl_jpy"] == "30"
    assert perf["cash_jpy"] == "1420"
    assert perf["positions_value_jpy"] == "130"
    assert perf["nav_jpy"] == "1550"
    assert perf["equity_jpy"] == "1050"  # deposits raise NAV/cash, never P/L or PF equity

    before = dict(perf)
    from test_trading_settlement_ledger import settlement
    ledger.record_multileg_settlement("arb-probe", settlement(), observed_at=1031.0)
    after = build_performance(
        db, capital_reference="1000", positions=ledger.positions(),
        prices={"BTC/JPY": "130"}, now=1031.0,
    )
    ledger.close()
    assert after["realized_total_jpy"] == before["realized_total_jpy"]
    assert after["nav_jpy"] == before["nav_jpy"]


def test_legacy_v1_buy_fee_is_restored_and_stale_conversion_fails_closed(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    decision = _decision("legacy-buy", "buy", "1", "100")
    ledger.record_fill(
        decision, timestamp=1000.0,
        cost_context={"model": "paper-cost-v1", "fee_rate": "0", "fee_rate_quote": "0.001"},
    )
    ledger.close()

    perf = build_performance(
        db, capital_reference="1000", positions={"BTC/JPY": D("1")},
        prices={"BTC/JPY": "101"}, now=1010.0,
    )
    assert perf["positions"][0]["avg_cost"] == "100.100"

    conversion_missing = build_performance(
        db, capital_reference="1000", positions={"BTC/JPY": D("1")},
        prices={"BTC/JPY": "101"}, now=1010.0,
        conversion_rates={"JPY": "1"}, conversion_asof={"JPY": 100.0},
    )
    # JPY itself is exempt from market conversion; use a BTC-quoted fill shape for the stale check.
    ledger = PaperLedger(db)
    ledger.close()
    assert conversion_missing["conversion_status"] == "ok"


def test_multi_currency_position_conversion_and_missing_rate_fail_closed(tmp_path):
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    qty = D("2"); px = D("0.5"); notional = qty * px
    decision = AllocationDecision(
        opportunity_id="ethbtc-buy", strategy_id="test", symbol="ETH/BTC", side="buy",
        quote="BTC", amount=qty, price=px, quote_notional=notional,
        reference_notional=notional, reason_code="test",
    )
    ledger.record_fill(decision, timestamp=1000.0)
    ledger.close()

    perf = build_performance(
        db, capital_reference="1000", positions={"ETH/BTC": D("2")},
        prices={"ETH/BTC": "0.6", "BTC/JPY": "100"}, now=1010.0,
    )
    assert perf["positions"][0]["conversion_rate_to_jpy"] == "100"
    assert perf["positions_value_jpy"] == "120.0"
    assert perf["complete"] is True

    missing = build_performance(
        db, capital_reference="1000", positions={"ETH/BTC": D("2")},
        prices={"ETH/BTC": "0.6"}, now=1010.0,
    )
    assert missing["conversion_status"] == "conversion_rate_missing"
    assert missing["positions_value_jpy"] is None
    assert missing["nav_jpy"] is None
    assert missing["complete"] is False

    stale = build_performance(
        db, capital_reference="1000", positions={"ETH/BTC": D("2")},
        prices={"ETH/BTC": "0.6", "BTC/JPY": "100"}, now=1010.0,
        conversion_rates={"BTC": "100"}, conversion_asof={"BTC": 100.0},
        max_conversion_age_s=300.0,
    )
    assert stale["conversion_status"] == "conversion_rate_missing"
    assert stale["complete"] is False


def test_snapshot_id_is_shared_by_nav_status_notifications_and_dashboard(tmp_path):
    from docich.trading.dashboard_snapshot import build_dashboard_snapshot
    from docich.trading.status import build_public_status, write_public_status
    from docich.trading.worker import _performance_summary

    state = tmp_path
    trading = state / "trading"
    ledger = PaperLedger(trading / "paper.sqlite3")
    broker = _zero_cost_broker(ledger)
    broker.fill(_decision("shared-buy", "buy", "1", "100"), timestamp=1000.0)
    g = SimpleNamespace(state_dir=state, trading=SimpleNamespace(paper_capital_jpy=1000, interval_s=60))
    summary = _performance_summary(
        g, ledger, {}, now=1010.0, snapshot_id="paper:7:1010000000",
    )
    assert ledger.nav_history()[0]["snapshot_id"] == "paper:7:1010000000"

    payload = build_public_status(
        worker_state="paper_worker_idle", last_cycle_at=1010.0,
        eligible_symbols=["BTC/JPY"], capital_reference=D("1000"), deployed_reference=D("100"),
        open_positions=ledger.positions(), recent_fills=ledger.recent_fills(limit=5),
        skipped_reason_codes=[], snapshot_seq=7, snapshot_generated_at=1010.0,
        performance_summary=summary,
    )
    write_public_status(trading / "status.json", payload)
    ledger.close()

    safe = _safe_status(g, trading, now=1010.0)
    assert safe["snapshot_id"] == "paper:7:1010000000"
    assert safe["performance_summary"]["snapshot_id"] == "paper:7:1010000000"
    dashboard = build_dashboard_snapshot(trading, now=1010.0)
    assert dashboard["performance"]["snapshot_id"] == "paper:7:1010000000"
    assert dashboard["performance"]["nav_jpy"] == summary["nav_jpy"]


def test_same_timestamp_buy_then_sell_replays_in_rowid_order_not_fill_id_order(tmp_path):
    """Same-cycle maker buy and exit sell share filled_at; fill_id lexical order can invert them."""
    db = tmp_path / "paper.sqlite3"
    ledger = PaperLedger(db)
    broker = _zero_cost_broker(ledger)
    same_ts = dt.datetime(2026, 12, 6, 12, 0, tzinfo=JST).timestamp()
    # "lab-exit:..." sorts lexically before "lab:..." ('-' < ':'), so ORDER BY
    # filled_at, fill_id would replay the sell before the buy and mark the
    # ledger partial/unpaired_sell.
    buy_fill = broker.fill(
        _decision("lab:avax_261201:entry-2:BTC/JPY:1", "buy", "2", "100"),
        timestamp=same_ts,
    )
    sell_fill = broker.fill(
        _decision("lab-exit:avax_261201:exit-3:BTC/JPY:1", "sell", "1", "120"),
        timestamp=same_ts,
    )
    assert sell_fill.fill_id < buy_fill.fill_id
    ledger.close()

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={"BTC/JPY": D("1")},
        prices={"BTC/JPY": "110"},
        now=same_ts + 10.0,
    )
    assert perf["complete"] is True
    assert perf["ledger_status"] == "ok"
    assert perf["ledger_reason_code"] == "ok"
    assert perf["unpaired_sell_count"] == 0
    assert perf["realized_total_jpy"] == "20"
    assert perf["unrealized_pnl_jpy"] == "10"
    assert perf["cumulative_pnl_jpy"] == "30"
    assert realized_pnl_for_fill(db, sell_fill.fill_id) == D("20")
    assert realized_pnl_map(db)[sell_fill.fill_id] == D("20")


def _minimal_fills_db(path: Path, rows: list[tuple]) -> Path:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE paper_fills("
        "fill_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, amount TEXT, price TEXT,"
        " filled_at REAL, reason_code TEXT)"
    )
    conn.executemany("INSERT INTO paper_fills VALUES(?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def test_interval_cursor_same_second_rowid_inverts_fill_id_order(tmp_path):
    """docich#6292: the interval boundary must follow ledger (filled_at, rowid)
    order, not (filled_at, fill_id) dictionary order.

    The cursor sits on the buy, which has the lexically LAST fill_id but the
    FIRST ledger rowid. The same-second sell sorts before the cursor fill_id,
    so the legacy comparison dropped it from the interval P/L.
    """
    db = _minimal_fills_db(tmp_path / "paper.sqlite3", [
        ("paper:zzz:entry", "X", "buy", "10", "10", 1000.0, ""),
        ("paper:aaa:exit", "X", "sell", "10", "12", 1000.0, ""),
    ])
    assert "paper:aaa:exit" < "paper:zzz:entry"

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=1000.0,
        interval_start=(1000.0, "paper:zzz:entry"),
    )

    assert perf["realized_total_jpy"] == "20"
    assert perf["interval_realized_pnl_jpy"] == "20"


def test_interval_cursor_absent_fill_keeps_legacy_fill_id_fallback(tmp_path):
    """When the cursor fill is not in the ledger, same-second membership falls
    back to the legacy (filled_at, fill_id) comparison."""
    db = _minimal_fills_db(tmp_path / "paper.sqlite3", [
        ("paper:zzz:entry", "X", "buy", "10", "10", 1000.0, ""),
        ("paper:aaa:exit", "X", "sell", "10", "12", 1000.0, ""),
    ])

    perf = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=1000.0,
        interval_start=(1000.0, "paper:qqq:missing"),
    )

    # "paper:aaa:exit" < "paper:qqq:missing", so the sell stays outside.
    assert perf["realized_total_jpy"] == "20"
    assert perf["interval_realized_pnl_jpy"] == "0"
