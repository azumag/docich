from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.backtest_reconcile import main  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.ohlcv_store import BAR_MS, OhlcvStore, day_start_ms  # noqa: E402
from docich.trading.strategy_lab import experiment_from_mapping, experiment_to_payload  # noqa: E402

START_DATE = date(2026, 1, 1)
ACTIVATED_AT = datetime(2026, 2, 15, 0, 2, tzinfo=timezone.utc).timestamp()
EVALUATED_AT = datetime(2026, 2, 17, 0, 2, tzinfo=timezone.utc).timestamp()
SYMBOL = "BTC/JPY"
EXPERIMENT_ID = "exp1"


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    if not root.exists():
        return {}
    result = {}
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        data = path.read_bytes()
        result[str(path.relative_to(root))] = (len(data), hashlib.sha256(data).hexdigest())
    return result


def _experiment():
    return experiment_from_mapping({
        "experiment_id": EXPERIMENT_ID,
        "name": "reconcile fixture",
        "thesis": "synthetic sawtooth",
        "entry_rules": [{
            "rule_id": "entry",
            "combine": "all",
            "conditions": [{"feature": "return_bps", "op": ">=", "threshold": "-100000", "lookback": 2}],
        }],
        "exit_rules": [{
            "rule_id": "exit",
            "combine": "all",
            "conditions": [{"feature": "pnl_bps", "op": ">=", "threshold": "100"}],
        }],
    }, activated_at=ACTIVATED_AT)


def _write_complete_ohlcv(trading_dir: Path) -> None:
    """45 pre-activation days plus two activation days, all marked complete."""
    store = OhlcvStore(trading_dir / "ohlcv" / "ohlcv_5m.sqlite")
    pattern = [100, 99.7, 101.5]
    index = 0
    try:
        for offset in range(47):
            utc_day = START_DATE + timedelta(days=offset)
            rows = []
            base = day_start_ms(utc_day.isoformat())
            for bar_index in range(288):
                close = pattern[index % 3]
                index += 1
                rows.append([
                    base + bar_index * BAR_MS,
                    str(close), str(close + 0.2), str(close - 0.2), str(close), "1",
                ])
            status = store.store_day(SYMBOL, utc_day.isoformat(), rows, fetched_at=EVALUATED_AT + 60)
            assert status.complete is True
    finally:
        store.close()


def _insert_fill(conn: sqlite3.Connection, oid: str, strategy_id: str, side: str, price: str, at: float) -> None:
    conn.execute(
        """INSERT INTO paper_fills
             (fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price,
              quote_notional, reference_notional, reason_code, filled_at, signal_context, cost_context)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            f"paper:{oid}", oid, strategy_id, SYMBOL, side, "JPY", "1", price,
            price, price, "paper_lab_entry" if side == "buy" else "paper_lab_exit",
            at, None, None,
        ),
    )


def _write_paper_db(trading_dir: Path) -> None:
    PaperLedger(trading_dir / "paper.sqlite3").close()
    conn = sqlite3.connect(trading_dir / "paper.sqlite3")
    try:
        # The first two replayed round-trips: buy at the 00:10 bar close and
        # sell at 00:15, then repeat one cycle later.  The full replay has many
        # more trades, which makes the count difference explicit.
        for index, (buy_offset, sell_offset) in enumerate(((480, 780), (1380, 1680))):
            _insert_fill(conn, f"buy{index}", f"lab:{EXPERIMENT_ID}:entry", "buy", "99.88002", ACTIVATED_AT + buy_offset)
            _insert_fill(conn, f"sell{index}", f"lab-exit:{EXPERIMENT_ID}:exit", "sell", "101.27622", ACTIVATED_AT + sell_offset)
        conn.execute(
            """INSERT INTO paper_resting_orders
                 (order_id, opportunity_id, strategy_id, symbol, side, quote, amount,
                  limit_price, quote_notional, reference_notional, reason_code,
                  experiment_key, signal_context, created_at, expires_at, placed_bar_start,
                  status, closed_at, close_reason)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "rest:expired1", "expired1", f"lab:{EXPERIMENT_ID}:entry", SYMBOL, "buy", "JPY", "1",
                "99.9", "99.9", "99.9", "paper_lab_entry", "fixture-key", None,
                ACTIVATED_AT + 2100, ACTIVATED_AT + 2700, ACTIVATED_AT + 1800,
                "expired", ACTIVATED_AT + 2700, "ttl_expired",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _write_slot_history(trading_dir: Path) -> None:
    slot = trading_dir / "slots" / "BTC_JPY"
    slot.mkdir(parents=True)
    (slot / "slot.json").write_text(
        json.dumps({"schema_version": 1, "symbol": SYMBOL, "created_at": 1.0}),
        encoding="utf-8",
    )
    entry = {
        "schema_version": 2,
        "experiment_id": EXPERIMENT_ID,
        "activated_at": ACTIVATED_AT,
        "evaluated_at": EVALUATED_AT,
        "closed_sells": 2,
        "status": "ok",
        "reason_code": "evaluated",
        "experiment": experiment_to_payload(_experiment()),
    }
    (slot / "paper_strategy_evaluation_history.json").write_text(
        json.dumps({"schema_version": 1, "entries": [entry]}),
        encoding="utf-8",
    )


def _synthetic_trading_dir(root: Path) -> Path:
    trading_dir = root / "trading"
    trading_dir.mkdir()
    _write_complete_ohlcv(trading_dir)
    _write_paper_db(trading_dir)
    _write_slot_history(trading_dir)
    return trading_dir


def _run_json(args, capsys) -> dict:
    rc = main(args)
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    return json.loads(captured.out)


def test_empty_state_dir_does_not_fail_or_write(tmp_path, capsys):
    trading_dir = tmp_path / "trading"
    trading_dir.mkdir()

    report = _run_json(["--trading-dir", str(trading_dir), "--now", "1000"], capsys)

    assert report["schema_version"] == 1
    assert report["experiment_count"] == 0
    assert report["skipped_count"] == 0
    assert report["gate_summary"]["experiments_with_gate_evaluation"] == 0
    assert report["input_status"]["paper"]["reason_code"] == "ledger_missing"
    assert report["input_status"]["ohlcv"]["reason_code"] == "ohlcv_missing"
    assert _snapshot_tree(trading_dir) == {}


def test_reconcile_report_gate_summary_and_inputs_are_not_modified(tmp_path, capsys):
    trading_dir = _synthetic_trading_dir(tmp_path)
    before = _snapshot_tree(trading_dir)

    report = _run_json([
        "--trading-dir", str(trading_dir),
        "--bootstrap-iterations", "50",
        "--timeout-s", "30",
        "--now", "1000",
    ], capsys)

    assert _snapshot_tree(trading_dir) == before
    assert report["experiment_count"] == 1
    assert report["skipped_count"] == 0
    assert report["gate_summary"]["experiments_with_gate_evaluation"] == 1
    assert report["gate_summary"]["accepted_count"] == 1
    for gate in ("G1", "G2", "G3", "G4", "G5", "G6"):
        assert report["gate_summary"]["gates"][gate] == {
            "evaluated": 1,
            "pass_count": 1,
            "fail_count": 0,
            "pass_rate": 1.0,
        }

    entry = report["experiments"][0]
    assert entry["status"] == "ok"
    assert entry["experiment_id"] == EXPERIMENT_ID
    assert entry["slot"] == SYMBOL
    assert entry["symbols"] == [SYMBOL]
    assert entry["symbol_source"] == "slot"
    assert entry["gate"]["decision"] == "accepted"

    comparison = entry["comparison"]
    backtest = comparison["backtest"]
    paper = comparison["paper"]
    diff = comparison["diff"]
    assert backtest["trade_count"] == 192
    assert backtest["settled_days"] == 2
    assert backtest["forced_close_count"] == 0
    assert backtest["net_mean_bps"] > 100
    assert paper["entry_fill_count"] == 2
    assert paper["exit_fill_count"] == 2
    assert paper["round_trip_count"] == 2
    assert paper["settled_days"] == 1
    assert paper["forced_close_count"] == 0
    assert paper["net_mean_bps"] > 100
    assert paper["resting_order_count"] == 1
    assert paper["resting_orders_by_status"] == {"expired": 1}
    assert diff["trade_count"] == 190
    assert diff["fill_count"] == 380
    assert diff["settled_days"] == 1
    assert diff["forced_close_count"] == 0
    assert diff["net_sign_match"] is True
    assert comparison["timing"]["entry_time_match_count"] == 2
    assert comparison["timing"]["exit_time_match_count"] == 2
    assert comparison["timing"]["exit_reason_match_count"] == 2

    assert entry["v4_fill_model"] == {
        "close_limit_fill_count": 192,
        "low_touch_count": 192,
        "low_only_count": 0,
    }
    assert entry["spread"]["fixed_fallback_ratio"] == 1.0
    assert entry["spread"]["fixed_fallback_symbols"] == [SYMBOL]
    assert entry["data_coverage"] == {
        "expected_symbol_days": 3,
        "complete_symbol_days": 3,
        "missing_symbol_days": 0,
        "complete_ratio": 1.0,
    }


def test_spec_unavailable_is_recorded_and_other_experiments_continue(tmp_path, capsys):
    trading_dir = tmp_path / "trading"
    trading_dir.mkdir()
    entries = [
        {"experiment_id": "broken", "activated_at": 10, "evaluated_at": 20},
        {"experiment_id": "also-broken", "activated_at": 30, "evaluated_at": 40, "experiment": {}},
    ]
    (trading_dir / "paper_strategy_evaluation_history.json").write_text(
        json.dumps({"schema_version": 1, "entries": entries}), encoding="utf-8"
    )

    report = _run_json(["--trading-dir", str(trading_dir), "--now", "1000"], capsys)

    assert report["experiment_count"] == 2
    assert report["skipped_count"] == 2
    assert [item["skip_reason"] for item in report["experiments"]] == ["spec_unavailable", "spec_unavailable"]


def test_explicit_relative_output_writes_inside_private_state_dir(tmp_path, capsys):
    trading_dir = tmp_path / "trading"
    trading_dir.mkdir()

    rc = main(["--trading-dir", str(trading_dir), "--output", "reconcile-report.json", "--now", "1000"])
    captured = capsys.readouterr()

    assert rc == 0, captured.err
    ack = json.loads(captured.out)
    assert ack["written"] is True
    target = trading_dir / "reconcile-report.json"
    assert ack["output"] == str(target.resolve())
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["schema_version"] == 1
    assert report["experiment_count"] == 0


def test_output_outside_private_state_dir_is_rejected(tmp_path, capsys):
    trading_dir = tmp_path / "trading"
    trading_dir.mkdir()
    outside = tmp_path / "outside.json"

    rc = main(["--trading-dir", str(trading_dir), "--output", str(outside), "--now", "1000"])
    captured = capsys.readouterr()

    assert rc == 2
    assert "inside the private trading state directory" in captured.err
    assert not outside.exists()
