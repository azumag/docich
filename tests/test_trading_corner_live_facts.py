"""LIVE (real money) and free-strategy facts for the 暗号通貨 corner (synthetic, no network)."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from docich.trading.corner_live_facts import free_strategy_facts, live_facts
from docich.trading.corner_script import SEGMENT_KEYS, SEGMENT_LABELS, render_fallback
from docich.trading.live.ledger import FillRecord, OrderObservation

from test_trading_live_support import Harness, Workspace, block_network

NOW = 1795748400.0   # 2026-11-27 12:00 JST


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    block_network(monkeypatch)


@pytest.fixture
def ws():
    workspace = Workspace()
    yield workspace
    workspace.cleanup()


def _trade(h, *, key, side, amount, price, at, order_id):
    intent = h.ledger.create_intent(h.lease, h.req(symbol="OAS/JPY", side=side, key=key,
                                                   amount=amount, price=price), now=at)
    h.ledger.record_order_observation(h.lease, OrderObservation(
        exchange_order_id=order_id, intent_id=intent.intent_id, symbol="OAS/JPY", side=side,
        order_type="limit", amount=amount, status="FULLY_FILLED", executed_amount=amount,
        remaining_amount="0", price=price), now=at)
    h.ledger.record_fill(h.lease, FillRecord(
        fill_id=f"f-{order_id}", exchange_order_id=order_id, symbol="OAS/JPY", side=side,
        amount=amount, price=price, quote_notional=str(D(amount) * D(price)), executed_at=at,
        fee_status="known", fee_amount="0", fee_currency="JPY"), now=at)
    for before, after in (("PLANNED", "SUBMITTING"), ("SUBMITTING", "ACKED"), ("ACKED", "FILLED")):
        h.ledger.transition_intent(h.lease, intent.intent_id, expected_state=before,
                                   to_state=after, now=at)
    return intent


def test_live_facts_without_a_ledger_are_unavailable(ws):
    assert live_facts(ws.state, now=NOW) == {"available": False, "reason": "no_ledger"}


def test_live_facts_report_realized_and_today_in_yen(ws):
    h = Harness(ws, symbols=("OAS/JPY",), jpy="10000")
    try:
        h.ledger.record_owner_activation(h.lease, h.ps, operator="test", note="initial", now=NOW - 86400 * 5)
        buy_intent = _trade(h, key="b1", side="buy", amount="10", price="100", at=NOW - 86400 * 2, order_id="o1")
        _trade(h, key="s1", side="sell", amount="5", price="120", at=NOW - 86400 * 2 + 60, order_id="o2")
        _trade(h, key="s2", side="sell", amount="5", price="90", at=NOW - 600, order_id="o3")
        try:
            h.ledger.close_position(h.lease, buy_intent.position_id, now=NOW - 300)
        except Exception:
            pass
    finally:
        h.close()
    facts = live_facts(ws.state, now=NOW)
    assert facts["available"] is True
    assert facts["realized_pnl_jpy"] == "50"          # +100 then -50
    assert facts["today_realized_pnl_jpy"] == "-50"
    assert facts["today_complete"] is True
    assert facts["sell_orders"] == 2
    assert facts["by_symbol_top"] == [{"symbol": "OAS/JPY", "realized_pnl_jpy": "50"}]
    assert facts["capital_jpy"] == "10000"
    assert facts["deployed_jpy"] == "0"
    assert facts["equity_jpy"] == "10050"
    assert facts["complete"] is True
    assert facts["cumulative_pnl_jpy"] == "50"
    assert facts["unrealized_pnl_jpy"] == "0"
    assert facts["interval_realized_pnl_jpy"] == "50"
    assert facts["interval_fill_count"] == 3
    assert len(facts["interval_fills"]) == 3
    assert facts["interval_fills"][0]["side"] == "sell"
    assert facts["round_trip_details"][0]["symbol"] == "OAS/JPY"
    assert facts["round_trip_details"][0]["realized_pnl_jpy"] == "50"
    assert facts["round_trip_details"][0]["win"] is True
    assert facts["round_trip_details"][0]["holding_seconds"] > 0
    assert facts["prior_comparison"]["status"] == "unavailable"
    assert "_id'" not in str(facts)  # no order/fill/intent/position ids


def test_live_facts_exclude_open_round_trips_and_future_fills(ws):
    h = Harness(ws, symbols=("OAS/JPY",), jpy="10000")
    try:
        h.ledger.record_owner_activation(h.lease, h.ps, operator="test", note="initial", now=NOW - 2000)
        _trade(h, key="open-b", side="buy", amount="10", price="100", at=NOW - 1000, order_id="open-o1")
        _trade(h, key="open-s1", side="sell", amount="5", price="120", at=NOW - 500, order_id="open-o2")
        _trade(h, key="open-s2", side="sell", amount="5", price="130", at=NOW + 500, order_id="open-o3")
    finally:
        h.close()

    facts = live_facts(ws.state, now=NOW)

    assert facts["available"] is True
    assert facts["round_trip_details"] == []
    assert facts["interval_fill_count"] == 2
    assert len(facts["interval_fills"]) == 2
    assert all(float(row["at"]) <= NOW for row in facts["interval_fills"])


def test_live_fallback_does_not_read_none_position_values_as_yen():
    text = render_fallback({"live": {
        "available": True,
        "open_positions_top": [{"symbol": "OAS/JPY", "market_value_jpy": None,
                                "unrealized_pnl_jpy": None}],
    }})["live"]

    assert "None円" not in text
    assert "評価待ち" in text
    assert "含み損益評価待ち" in text


def test_free_strategy_facts_without_a_lab_are_unavailable(ws):
    assert free_strategy_facts(ws.paper, now=NOW)["available"] is False


def test_the_corner_has_a_live_slot_with_a_real_money_fallback():
    assert SEGMENT_KEYS.index("live") == SEGMENT_KEYS.index("result") + 1
    assert "LIVE" in SEGMENT_LABELS["live"]
    text = render_fallback({"live": {"available": True, "capital_jpy": "10000", "deployed_jpy": "500",
                                     "equity_jpy": "10250", "realized_pnl_jpy": "1234",
                                     "cumulative_pnl_jpy": "1400", "unrealized_pnl_jpy": "166",
                                     "interval_realized_pnl_jpy": "234", "interval_fill_count": 2,
                                     "today_realized_pnl_jpy": "-56", "today_complete": False,
                                     "sell_orders": 7, "by_symbol_top": [], "open_position_count": 1,
                                     "open_positions_top": [{"symbol": "OAS/JPY", "market_value_jpy": "650",
                                                             "unrealized_pnl_jpy": "166"}],
                                     "round_trip_details": [{"symbol": "OAS/JPY", "realized_pnl_jpy": "100",
                                                             "holding_seconds": 7200, "win": True}],
                                     "interval_fills": [{"symbol": "OAS/JPY", "side": "sell",
                                                         "notional_jpy": "600", "at": 1.0}],
                                     "prior_comparison": {"status": "ready", "delta": {
                                         "cumulative_pnl_jpy": "200", "equity_jpy": "150",
                                         "unrealized_pnl_jpy": "30"}},
                                     "last_promotion": {"symbols": ["OAS/JPY"]}}})["live"]
    assert "実取引の結果" in text and "1,234円" in text and "OAS/JPY" in text
    assert "総資金は10,000円" in text and "総資産は10,250円" in text
    assert "前回の解説からの確定損益は234円" in text
    assert "前回比200円" in text and "2.0時間保有" in text
    assert "数字はお伝えできません" in render_fallback({})["live"]


def test_live_prompt_requires_detailed_values_interval_positions_roundtrips_and_next_focus():
    from docich.trading.corner_script import build_next_prompt

    prompt = build_next_prompt({}, target_key="live")
    for text in ("capital_jpy", "deployed_jpy", "equity_jpy", "cumulative_pnl_jpy",
                 "interval_realized_pnl_jpy", "prior_comparison", "open_positions_top",
                 "interval_fills", "round_trip_details", "何が起きたか", "次に見る点"):
        assert text in prompt
