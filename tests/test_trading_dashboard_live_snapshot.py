import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docich.trading.corner_interval import _ensure_cursor_table, _upsert_cursor_exclusive
from docich.trading.dashboard_snapshot import LIVE_DISCLAIMER, LIVE_TITLE, build_live_dashboard_snapshot
from docich.trading.live.ledger import FillRecord, IntentRequest, OrderObservation
from docich.trading.session_comparison import update_live_session_history
from test_trading_live_support import Harness, Workspace
from test_trading_live_decide import fill_position


@pytest.fixture
def ws():
    workspace = Workspace()
    yield workspace
    workspace.cleanup()


def _sell_position(h, ps, *, symbol="OAS/JPY", amount="5", price="120", key="exit-1"):
    sell = h.ledger.create_intent(
        h.lease,
        IntentRequest(
            decision_key=f"live-test:{key}", symbol=symbol, side="sell", order_type="limit",
            amount=amount, price=price, policy_digest=ps.policy_for(symbol).digest,
            rule_id="exit-1",
        ),
        now=h.clock.seconds(),
    )
    order_id = f"o-{key}"
    h.ledger.record_order_observation(
        h.lease,
        OrderObservation(
            exchange_order_id=order_id, intent_id=sell.intent_id, symbol=symbol,
            side="sell", order_type="limit", amount=amount, status="FULLY_FILLED",
            executed_amount=amount, remaining_amount="0", price=price,
        ),
        now=h.clock.seconds(),
    )
    h.ledger.record_fill(
        h.lease,
        FillRecord(
            fill_id=f"f-{key}", exchange_order_id=order_id, symbol=symbol,
            side="sell", amount=amount, price=price,
            quote_notional=str(Decimal(amount) * Decimal(price)),
            executed_at=h.clock.seconds(), fee_status="known",
            fee_amount="0", fee_currency=symbol.split("/")[1],
        ),
        now=h.clock.seconds(),
    )
    for expected, to_state in (("PLANNED", "SUBMITTING"), ("SUBMITTING", "ACKED"), ("ACKED", "FILLED")):
        h.ledger.transition_intent(h.lease, sell.intent_id, expected_state=expected,
                                   to_state=to_state, now=h.clock.seconds())
    return sell


@pytest.fixture
def live_harness(ws):
    h = Harness(ws)
    fill_position(h, h.ps, amount="10", price="100", key="buy-1")
    h.clock.advance(60)
    _sell_position(h, h.ps, amount="5", price="120", key="sell-1")
    yield h
    h.close()


def _write_cache(ws):
    (ws.paper / "market_cache.json").write_text(json.dumps({"symbols": {
        "OAS/JPY": {"fetched_at": 1_700_000_060.0, "last_close": "130", "closes": ["100", "115", "130"]}
    }}), encoding="utf-8")


def _walk_keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key)
            yield from _walk_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_keys(child)


def test_live_snapshot_uses_only_live_values_and_hides_identifiers(ws, live_harness):
    _write_cache(ws)
    snap = build_live_dashboard_snapshot(ws.paper, now=1_700_000_060.0)

    assert snap["mode"] == "live"
    assert snap["available"] is True
    assert snap["header"]["title"] == LIVE_TITLE
    assert snap["disclaimer"] == LIVE_DISCLAIMER
    assert snap["portfolio"]["capital_jpy"] == "10000"
    assert snap["portfolio"]["deployed_jpy"] == "500"
    assert snap["performance"]["cash_jpy"] == "9600"
    assert snap["performance"]["positions_value_jpy"] == "650"
    assert snap["performance"]["equity_jpy"] == "10250"
    assert snap["performance"]["realized_total_jpy"] == "100"
    assert snap["performance"]["unrealized_pnl_jpy"] == "150"
    assert snap["performance"]["cumulative_pnl_jpy"] == "250"
    assert snap["performance"]["interval_realized_pnl_jpy"] == "100"
    assert snap["performance"]["complete"] is True
    assert snap["chart"]["symbol"] == "OAS/JPY"
    assert snap["chart"]["closes"] == [100.0, 115.0, 130.0]
    assert snap["fills"][0]["side"] == "sell"
    assert snap["fills"][0]["realized_pnl_jpy"] == "100"
    assert snap["performance"]["theoretical_benchmark"]["status"] == "unavailable"
    assert snap["arbitrage_probe"]["status"] == "not_applicable"

    forbidden = {"order_id", "fill_id", "intent_id", "position_id", "client_order_id", "exchange_order_id"}
    assert forbidden.isdisjoint(set(_walk_keys(snap)))
    serialized = json.dumps(snap)
    assert "f-sell-1" not in serialized and "o-sell-1" not in serialized
    assert "api_key" not in serialized.lower()


def test_live_snapshot_marks_unpriced_positions_incomplete(ws, live_harness):
    snap = build_live_dashboard_snapshot(ws.paper, now=1_700_000_060.0)
    assert snap["available"] is True
    assert snap["performance"]["complete"] is False
    assert snap["performance"]["ledger_reason_code"] == "unpriced_position"
    assert snap["performance"]["equity_jpy"] is None
    assert snap["performance"]["unrealized_pnl_jpy"] is None
    assert snap["performance"]["cumulative_pnl_jpy"] is None


def test_live_interval_cursor_limits_realized_pnl_and_prior_comparison_is_live(ws, live_harness):
    _write_cache(ws)
    first = build_live_dashboard_snapshot(ws.paper, now=1_700_000_060.0)
    assert first["performance"]["interval_realized_pnl_jpy"] == "100"

    db = ws.paper / "paper.sqlite3"
    _ensure_cursor_table(db)
    conn = sqlite3.connect(db)
    try:
        _upsert_cursor_exclusive(conn, "live", 1_700_000_060.0, "f-sell-1", 1_700_000_061.0)
        conn.commit()
    finally:
        conn.close()
    second = build_live_dashboard_snapshot(ws.paper, now=1_700_000_061.0)
    assert second["performance"]["interval_realized_pnl_jpy"] == "0"

    base = {"as_of": 1_700_000_050.0, "complete": True, "position_count": 1,
            "realized_total_jpy": "50", "unrealized_pnl_jpy": "20",
            "cumulative_pnl_jpy": "50", "equity_jpy": "10100"}
    update_live_session_history(ws.paper, {"started_at": 100.0}, base, now=1_700_000_050.0)
    current = dict(base, cumulative_pnl_jpy="250", equity_jpy="10250", unrealized_pnl_jpy="150")
    update_live_session_history(ws.paper, {"started_at": 200.0}, current, now=1_700_000_060.0)
    (ws.state / "paper_corner.json").write_text(json.dumps({
        "status": "active", "started_at": 200.0, "display_mode": "live"
    }), encoding="utf-8")
    third = build_live_dashboard_snapshot(ws.paper, now=1_700_000_061.0)
    comparison = third["prior_comparison"]
    assert comparison["status"] == "ready"
    assert comparison["current_session"]["key"].startswith("live:")
    assert comparison["prior_session"]["key"].startswith("live:")
    assert comparison["delta"]["cumulative_pnl_jpy"] == "200"
    assert comparison["delta"]["equity_jpy"] == "150"
    assert comparison["delta"]["unrealized_pnl_jpy"] == "130"


def test_live_dashboard_assets_expose_mode_theme_and_labels():
    root = Path(__file__).resolve().parents[1] / "src/docich/trading/dashboard_assets"
    html = (root / "index.html").read_text(encoding="utf-8")
    css = (root / "dashboard.css").read_text(encoding="utf-8")
    js = (root / "dashboard.js").read_text(encoding="utf-8")
    assert 'id="mode-badge"' in html
    assert 'id="fills-mode-tag"' in html
    assert '#app[data-mode="live"]' in css
    for color in ("#1a0d12", "#26131b", "#5c2434", "#dc2626", "#f59e0b"):
        assert color in css
    assert "暗号通貨コーナー実取引結果" in js
    assert "LIVE / 実取引" in js
    assert "PAPER理論値は表示しません" in js
