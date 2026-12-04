import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.trading.ledger import PaperLedger

_SPEC = importlib.util.spec_from_file_location(
    "review_snapshot_v4", ROOT / "ops" / "local" / "review_snapshot_v4.py"
)
review_snapshot_v4 = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(review_snapshot_v4)

V3 = {"model": "paper-cost-v3", "fee_rate": "0.0012", "price_source": "book_vwap"}
V4 = {
    "model": "paper-cost-v4",
    "price_source": "maker_limit",
    "limit": "100",
    "fill_trigger": "close_through",
    "fee_rate": "-0.0002",
    "fee_source": "maker_constant",
    "placed_at": "990.0",
}
V4_ETH = {**V4, "limit": "10"}


def _init_ledger(trading: Path) -> Path:
    trading.mkdir(parents=True, exist_ok=True)
    db = trading / "paper.sqlite3"
    ledger = PaperLedger(db)
    ledger.close()
    return db


def _insert_fill(db: Path, fill_id: str, symbol: str, side: str, amount: str,
                 price: str, filled_at: float, strategy_id: str, cost_context: dict | None) -> None:
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            """INSERT INTO paper_fills
               (fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price,
                quote_notional, reference_notional, reason_code, filled_at, signal_context, cost_context)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                fill_id,
                f"opp:{fill_id}",
                strategy_id,
                symbol,
                side,
                "JPY",
                amount,
                price,
                "1000",
                "1000",
                "test",
                filled_at,
                None,
                None if cost_context is None else json.dumps(cost_context, sort_keys=True),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _insert_resting(db: Path, order_id: str, symbol: str, status: str, created_at: float) -> None:
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            """INSERT INTO paper_resting_orders
               (order_id, opportunity_id, strategy_id, symbol, side, quote, amount,
                limit_price, quote_notional, reference_notional, reason_code, experiment_key,
                signal_context, created_at, expires_at, placed_bar_start, status, closed_at, close_reason)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                order_id,
                f"rest-opp:{order_id}",
                "lab:expv4:entry",
                symbol,
                "buy",
                "JPY",
                "1",
                "100",
                "100",
                "100",
                "test",
                "expv4",
                None,
                created_at,
                created_at + 600,
                created_at,
                status,
                created_at + 60 if status != "open" else None,
                "close_through" if status == "filled" else "ttl" if status == "expired" else None,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _tree_digest(root: Path) -> dict[str, tuple[int, str]]:
    result = {}
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        data = path.read_bytes()
        result[str(path.relative_to(root))] = (len(data), hashlib.sha256(data).hexdigest())
    return result


def test_empty_ledger_does_not_fail(tmp_path):
    state = tmp_path / "state"
    trading = state / "trading"
    _init_ledger(trading)

    snapshot = review_snapshot_v4.build_snapshot(state, now=2000.0)

    assert snapshot["schema_version"] == 1
    assert snapshot["fills_since_v4"]["total"] == 0
    assert snapshot["resting_orders_since_v4"]["placed"] == 0
    assert snapshot["v4_round_trips"]["overall"]["count"] == 0
    assert snapshot["v4_adverse_selection"]["v4_buy_count"] == 0
    assert snapshot["edge_below_cost_rejections"]["total"] == 0
    assert snapshot["live_control"]["state"] == "unknown"


def test_synthetic_v4_round_trips_adverse_edge_and_live_control(tmp_path):
    state = tmp_path / "state"
    trading = state / "trading"
    db = _init_ledger(trading)

    # A profitable v3 round trip is present only to prove that v4 aggregation
    # does not mix older cost models into the v4 result.
    _insert_fill(db, "v3-buy", "BTC/JPY", "buy", "1", "100", 900.0, "lab:expv3:entry", V3)
    _insert_fill(db, "v3-sell", "BTC/JPY", "sell", "1", "110", 950.0, "lab-exit:expv3:take", V3)
    _insert_fill(db, "v4-btc-buy", "BTC/JPY", "buy", "1", "99.98", 1000.0, "lab:expv4:entry", V4)
    _insert_fill(db, "v4-btc-sell", "BTC/JPY", "sell", "1", "105", 1100.0, "lab-exit:expv4:take", V3)
    _insert_fill(db, "v4-eth-buy", "ETH/JPY", "buy", "10", "9.998", 1000.0, "lab:expv4:entry", V4_ETH)
    _insert_fill(db, "v4-eth-sell", "ETH/JPY", "sell", "10", "9.5", 1200.0, "lab-exit:expv4:stop", V3)

    _insert_resting(db, "rest-filled", "BTC/JPY", "filled", 990.0)
    _insert_resting(db, "rest-expired", "ETH/JPY", "expired", 995.0)

    (trading / "market_cache.json").write_text(json.dumps({
        "schema_version": 1,
        "symbols": {
            "BTC/JPY": {
                "fetched_at": 3000.0,
                "last_close": "100",
                "history": [
                    # timestamps are 5-minute bar starts: these bars close at
                    # 1300/1900/2800, the exact 5/15/30-minute targets.
                    {"timestamp": 1000.0, "close": "99"},
                    {"timestamp": 1600.0, "close": "101"},
                    {"timestamp": 2500.0, "close": "98"},
                ],
            }
        },
    }), encoding="utf-8")
    (trading / "status.json").write_text(json.dumps({
        "worker_state": "paper_worker_running",
        "last_cycle_at": 1500.0,
        "capital_reference": "10000",
        "eligible_symbols": ["BTC/JPY", "ETH/JPY"],
        "worker_summary": {"cycle_index": 7, "maker_filled": 1},
        "skipped_reason_codes": ["resting_order_exists", "resting_order_exists", "illiquid"],
        "skipped_decisions": [
            {"symbol": "BTC/JPY", "side": "buy", "reason_code": "resting_order_exists"},
        ],
    }), encoding="utf-8")
    (trading / "paper_improve_status.json").write_text(json.dumps({
        "status": "failed",
        "detail": "edge_below_cost:take_profit",
    }), encoding="utf-8")
    (trading / "paper_improve_slots_status.json").write_text(json.dumps({
        "status": "failed",
        "results": {
            "BTC/JPY": "edge_below_cost:stop_loss",
            "ETH/JPY": "queued",
        },
    }), encoding="utf-8")

    live_owner = state / "trading-live" / "owner"
    live_owner.mkdir(parents=True)
    os.chmod(state / "trading-live", 0o700)
    os.chmod(live_owner, 0o700)
    control = live_owner / "live_control.json"
    control.write_text(json.dumps({
        "schema_version": 1,
        "kind": "docich-live-control",
        "state": "on",
        "mode": "shadow",
        "updated_at": "2026-12-08T00:00:00+00:00",
        "updated_by": "test-owner",
    }), encoding="utf-8")
    os.chmod(control, 0o600)

    before = _tree_digest(state)
    snapshot = review_snapshot_v4.build_snapshot(state, since=900.0, now=2000.0)
    after = _tree_digest(state)

    assert after == before

    round_trips = snapshot["v4_round_trips"]
    assert round_trips["method"] == "fifo"
    assert round_trips["overall"]["count"] == 2
    assert round_trips["overall"]["wins"] == 1
    assert round_trips["overall"]["mean_net_return_pct"] == pytest.approx(
        (((105 / 99.98) - 1) * 100 + ((9.5 / 9.998) - 1) * 100) / 2
    )
    assert round_trips["by_symbol"]["BTC/JPY"]["count"] == 1
    assert round_trips["by_symbol"]["ETH/JPY"]["count"] == 1
    assert round_trips["overall"]["mean_net_return_pct"] < 1.0  # v3's +10% is not mixed in

    fills = snapshot["fills_since_v4"]
    assert fills["by_model"]["paper-cost-v3"] == 4
    assert fills["by_model"]["paper-cost-v4"] == 2
    assert fills["maker_fill_trigger"] == {"close_through": 2}

    resting = snapshot["resting_orders_since_v4"]
    assert resting["placed"] == 2
    assert resting["by_status"] == {"expired": 1, "filled": 1}
    assert resting["fill_rate"] == pytest.approx(0.5)

    adverse = snapshot["v4_adverse_selection"]
    assert adverse["v4_buy_count"] == 2
    assert adverse["exit"]["count"] == 2
    # Entry comparison uses the raw limit (100 / 10), not the fee-adjusted fill price.
    assert adverse["exit"]["mean_bps"] == pytest.approx((500.0 - 500.0) / 2)
    assert adverse["exit"]["negative_fraction"] == pytest.approx(0.5)
    assert adverse["m5"]["count"] == 1
    assert adverse["m5"]["mean_bps"] == pytest.approx(-100.0)
    assert adverse["m15"]["mean_bps"] == pytest.approx(100.0)
    assert adverse["m30"]["mean_bps"] == pytest.approx(-200.0)

    edge = snapshot["edge_below_cost_rejections"]
    assert edge["total"] == 2
    assert edge["by_reason"] == {
        "edge_below_cost:stop_loss": 1,
        "edge_below_cost:take_profit": 1,
    }

    live_control = snapshot["live_control"]
    assert live_control["available"] is True
    assert live_control["state"] == "on"
    assert live_control["mode"] == "shadow"
    assert live_control["is_shadow"] is True

    assert snapshot["paper_worker_summary"]["worker_summary"]["cycle_index"] == 7
    assert snapshot["paper_latest_cycle_skips"]["by_reason"]["resting_order_exists"] == 2
    assert "paper_performance" in snapshot
    assert "promotion_shadow_v4" in snapshot


def test_since_argument_filters_outputs(tmp_path):
    state = tmp_path / "state"
    trading = state / "trading"
    db = _init_ledger(trading)
    _insert_fill(db, "old-buy", "BTC/JPY", "buy", "1", "99.98", 1000.0, "lab:expv4:entry", V4)
    _insert_fill(db, "old-sell", "BTC/JPY", "sell", "1", "105", 1100.0, "lab-exit:expv4:take", V3)
    _insert_fill(db, "new-buy", "BTC/JPY", "buy", "1", "99.98", 2000.0, "lab:expv4:entry", V4)
    _insert_fill(db, "new-sell", "BTC/JPY", "sell", "1", "100", 2100.0, "lab-exit:expv4:take", V3)

    snapshot = review_snapshot_v4.build_snapshot(state, since=1900.0, now=2200.0)

    assert snapshot["since"] == 1900.0
    assert snapshot["since_source"] == "argument"
    assert snapshot["fills_since_v4"]["total"] == 2
    assert snapshot["v4_round_trips"]["overall"]["count"] == 1
    assert snapshot["v4_round_trips"]["overall"]["wins"] == 1


def test_v4_fifo_does_not_mix_carried_v3_inventory(tmp_path):
    state = tmp_path / "state"
    trading = state / "trading"
    db = _init_ledger(trading)
    _insert_fill(db, "carry-v3-buy", "BTC/JPY", "buy", "1", "100", 900.0, "lab:expv3:entry", V3)
    _insert_fill(db, "new-v4-buy", "BTC/JPY", "buy", "1", "99.98", 1000.0, "lab:expv4:entry", V4)
    # The first sale consumes the older v3 lot under FIFO and must not enter v4 stats.
    _insert_fill(db, "sell-old-lot", "BTC/JPY", "sell", "1", "110", 1100.0, "lab-exit:expv4:take", V3)
    _insert_fill(db, "sell-v4-lot", "BTC/JPY", "sell", "1", "101", 1200.0, "lab-exit:expv4:take", V3)

    snapshot = review_snapshot_v4.build_snapshot(state, since=950.0, now=1300.0)

    stats = snapshot["v4_round_trips"]["overall"]
    assert stats["count"] == 1
    assert stats["mean_net_return_pct"] == pytest.approx((101 / 99.98 - 1) * 100)


def test_cached_close_uses_bar_end_not_bar_start():
    rows = [
        (1000.0, review_snapshot_v4.D("99")),
        (1300.0, review_snapshot_v4.D("101")),
    ]

    # At exactly 1300 the bar that started at 1000 has just closed.
    assert review_snapshot_v4._cached_close(rows, 1300.0) == review_snapshot_v4.D("99")
    # Inside the next bar, its close is the first close available after the target.
    assert review_snapshot_v4._cached_close(rows, 1301.0) == review_snapshot_v4.D("101")
    # A bar starting after the target cannot replace a missing covering bar.
    assert review_snapshot_v4._cached_close([(1600.0, review_snapshot_v4.D("102"))], 1301.0) is None


def test_legacy_fills_are_not_presented_as_since_v4_without_v4_evidence(tmp_path):
    state = tmp_path / "state"
    trading = state / "trading"
    db = _init_ledger(trading)
    _insert_fill(db, "legacy-buy", "BTC/JPY", "buy", "1", "100", 900.0, "lab:expv3:entry", V3)
    _insert_fill(db, "legacy-sell", "BTC/JPY", "sell", "1", "110", 950.0, "lab-exit:expv3:take", V3)

    snapshot = review_snapshot_v4.build_snapshot(state, now=2000.0)

    assert snapshot["since"] == 2000.0
    assert snapshot["since_source"] == "no_v4_evidence_since_set_to_now"
    assert snapshot["fills_since_v4"]["total"] == 0
    assert snapshot["v4_round_trips"]["overall"]["count"] == 0
