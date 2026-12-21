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
from docich.trading.dashboard_live_snapshot import _corner_state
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


def _record_external_fill(h, *, symbol, side, amount, price, key, executed_at=None,
                          fee_amount="0", fee_currency=None):
    at = h.clock.seconds() if executed_at is None else float(executed_at)
    order_id = f"external-{key}"
    h.ledger.record_order_observation(
        h.lease,
        OrderObservation(
            exchange_order_id=order_id, symbol=symbol, side=side, order_type="limit",
            amount=amount, status="FULLY_FILLED", executed_amount=amount,
            remaining_amount="0", price=price,
        ),
        now=at,
    )
    h.ledger.record_fill(
        h.lease,
        FillRecord(
            fill_id=f"f-{key}", exchange_order_id=order_id, symbol=symbol,
            side=side, amount=amount, price=price,
            quote_notional=str(Decimal(amount) * Decimal(price)),
            executed_at=at, fee_status="known", fee_amount=fee_amount,
            fee_currency=fee_currency or symbol.split("/")[1],
        ),
        now=at,
    )
    return order_id


def _record_partial_sell(h, ps, *, symbol="OAS/JPY", amount="6", price="120", key="partial",
                         fill_ids=None, same_timestamp=False):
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
    fill_keys = []
    parts = (("2", "first"), ("4", "second"))
    ids = fill_ids or tuple(f"f-{key}-{suffix}" for _, suffix in parts)
    for index, ((part_amount, suffix), fill_id) in enumerate(zip(parts, ids)):
        if index and not same_timestamp:
            h.clock.advance(1)
        at = h.clock.seconds()
        h.ledger.record_fill(
            h.lease,
            FillRecord(
                fill_id=fill_id, exchange_order_id=order_id, symbol=symbol,
                side="sell", amount=part_amount, price=price,
                quote_notional=str(Decimal(part_amount) * Decimal(price)),
                executed_at=at, fee_status="known", fee_amount="0",
                fee_currency=symbol.split("/")[1],
            ),
            now=at,
        )
        fill_keys.append((at, fill_id))
    h.clock.advance(1)
    for expected, to_state in (("PLANNED", "SUBMITTING"), ("SUBMITTING", "ACKED"), ("ACKED", "FILLED")):
        h.ledger.transition_intent(h.lease, sell.intent_id, expected_state=expected,
                                   to_state=to_state, now=h.clock.seconds())
    return sell, fill_keys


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


def test_live_cash_uses_jpy_fill_cashflows_without_base_fee_double_count(ws):
    h = Harness(ws)
    try:
        fill_position(h, h.ps, amount="10", price="100", key="basefee-buy",
                      fee_amount="1", fee_currency="OAS")
        _record_external_fill(h, symbol="OAS/ETH", side="buy", amount="2", price="5",
                              key="nonjpy-buy", fee_amount="0", fee_currency="ETH")
        moment = h.clock.seconds()
    finally:
        h.close()
    _write_cache(ws)

    snap = build_live_dashboard_snapshot(ws.paper, now=moment)

    assert snap["available"] is True
    assert snap["performance"]["cash_jpy"] == "9000"
    assert snap["performance"]["positions_value_jpy"] == "1170"
    assert snap["performance"]["equity_jpy"] == "10170"
    assert snap["performance"]["unrealized_pnl_jpy"] == "170"
    assert snap["performance"]["cumulative_pnl_jpy"] == "170"


def test_live_interval_partial_fills_are_accounted_per_fill(ws):
    h = Harness(ws)
    try:
        fill_position(h, h.ps, amount="10", price="100", key="partial-buy")
        h.clock.advance(60)
        _, fill_keys = _record_partial_sell(h, h.ps, key="partial-sell")
        moment = h.clock.seconds()
    finally:
        h.close()
    _write_cache(ws)

    first_at, first_fill_id = fill_keys[0]
    db = ws.paper / "paper.sqlite3"
    _ensure_cursor_table(db)
    conn = sqlite3.connect(db)
    try:
        _upsert_cursor_exclusive(conn, "live", first_at, first_fill_id, moment)
        conn.commit()
    finally:
        conn.close()

    snap = build_live_dashboard_snapshot(ws.paper, now=moment)

    assert snap["performance"]["realized_total_jpy"] == "120"
    assert snap["performance"]["interval_realized_pnl_jpy"] == "80"
    sell_rows = [row for row in snap["fills"] if row["side"] == "sell"]
    assert [row["realized_pnl_jpy"] for row in sell_rows] == ["80", "40"]


def test_live_interval_uses_numeric_trade_id_order_for_same_second_fills(ws):
    h = Harness(ws)
    symbol = "OAS/JPY"
    try:
        fill_position(h, h.ps, amount="10", price="100", key="tie-buy")
        h.clock.advance(60)
        _, fill_keys = _record_partial_sell(
            h, h.ps, key="tie-sell", fill_ids=(f"{symbol}:999", f"{symbol}:1000"),
            same_timestamp=True,
        )
        moment = h.clock.seconds()
    finally:
        h.close()
    _write_cache(ws)

    first_at, first_fill_id = fill_keys[0]
    db = ws.paper / "paper.sqlite3"
    _ensure_cursor_table(db)
    conn = sqlite3.connect(db)
    try:
        _upsert_cursor_exclusive(conn, "live", first_at, first_fill_id, moment)
        conn.commit()
    finally:
        conn.close()

    snap = build_live_dashboard_snapshot(ws.paper, now=moment)

    assert first_fill_id.endswith(":999")
    assert snap["performance"]["interval_realized_pnl_jpy"] == "80"
    sell_rows = [row for row in snap["fills"] if row["side"] == "sell"]
    assert [row["realized_pnl_jpy"] for row in sell_rows] == ["80", "40"]


def test_live_interval_unaccounted_sell_marks_result_incomplete(ws):
    h = Harness(ws)
    try:
        _record_external_fill(h, symbol="OAS/JPY", side="sell", amount="1", price="100",
                              key="stray-sell", fee_amount="0", fee_currency="JPY")
        moment = h.clock.seconds()
    finally:
        h.close()

    snap = build_live_dashboard_snapshot(ws.paper, now=moment)

    assert snap["available"] is True
    assert snap["performance"]["realized_total_jpy"] is None
    assert snap["performance"]["interval_realized_pnl_jpy"] is None
    assert snap["performance"]["complete"] is False
    assert snap["performance"]["ledger_reason_code"] == "trade_pnl_incomplete"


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


def test_signal_text_shows_between_upper_threshold():
    # docich#7602: between 条件の上限 threshold_upper がダッシュボード両面で
    # 表示されることを実際の JS 実行で確認する。
    import subprocess
    root = Path(__file__).resolve().parents[1] / "src/docich/trading/dashboard_assets"
    probe = """
const fs = require('fs');
function extract(file) {
  const src = fs.readFileSync(file, 'utf-8');
  const start = src.indexOf('function signalText');
  if (start < 0) throw new Error('signalText not found in ' + file);
  let depth = 0, end = start;
  const open = src.indexOf('{', start);
  for (let i = open; i < src.length; i++) {
    if (src[i] === '{') depth++;
    if (src[i] === '}') depth--;
    if (depth === 0) { end = i + 1; break; }
  }
  return src.slice(start, end);
}
const fnSource = extract(process.env.DASHBOARD_ASSET);
eval(fnSource);
const cond = { feature: 'pnl_bps', observed: 45, op: 'between', threshold: 20,
               threshold_upper: 100, unit: 'bps', lookback: 3 };
const text = signalText({ conditions: [cond] });
if (!text.includes('20〜100')) {
  throw new Error('upper threshold missing: ' + text);
}
if (!text.includes('between')) {
  throw new Error('op missing: ' + text);
}
console.log('ok');
"""
    import glob, os, shutil
    node = shutil.which("node")
    if not node:
        candidates = sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")))
        node = candidates[-1] if candidates else None
    if not node:
        pytest.skip("node runtime unavailable")
    for asset in ("dashboard.js", "dashboard_timeframes.js"):
        result = subprocess.run(
            [node, "-e", probe],
            env={"PATH": os.environ.get("PATH", ""),
                 "DASHBOARD_ASSET": str(root / asset)},
            capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, f"{asset}: {result.stderr.strip()}"
        assert "ok" in result.stdout

def test_live_dashboard_assets_expose_mode_theme_and_labels():
    root = Path(__file__).resolve().parents[1] / "src/docich/trading/dashboard_assets"
    html = (root / "index.html").read_text(encoding="utf-8")
    css = (root / "dashboard.css").read_text(encoding="utf-8")
    js = (root / "dashboard.js").read_text(encoding="utf-8")
    assert 'id="mode-badge"' in html
    assert 'id="fills-mode-tag"' in html
    assert '#app[data-mode="live"]' in css
    assert '--muted: #8fa6c9;' in css
    assert '--muted: var(--muted);' not in css
    for color in ("#1a0d12", "#26131b", "#5c2434", "#dc2626", "#f59e0b"):
        assert color in css
    assert "暗号通貨コーナー実取引結果" in js
    assert "LIVE / 実取引" in js
    assert "PAPER理論値は表示しません" in js

def test_live_snapshot_uses_active_manual_corner_state(ws):
    (ws.state / "paper_corner.json").write_text(json.dumps({
        "status": "completed", "started_at": 10.0, "display_mode": "paper", "narration_seq": 1
    }), encoding="utf-8")
    (ws.state / "paper_corner_manual.json").write_text(json.dumps({
        "status": "active", "started_at": 100.0, "last_progress_at": 120.0,
        "display_mode": "live", "narration_seq": 42
    }), encoding="utf-8")

    snap = build_live_dashboard_snapshot(ws.paper, now=1_700_000_000.0)

    assert snap["header"]["snapshot_seq"] == 42


def test_corner_state_prefers_newest_active_and_terminal_manual_falls_back_to_paper(ws):
    regular = ws.state / "paper_corner.json"
    manual = ws.state / "paper_corner_manual.json"
    regular.write_text(json.dumps({
        "status": "active", "started_at": 100.0, "last_progress_at": 200.0,
        "display_mode": "paper", "narration_seq": 7
    }), encoding="utf-8")
    manual.write_text(json.dumps({
        "status": "active", "started_at": 150.0, "last_progress_at": 150.0,
        "display_mode": "live", "narration_seq": 9
    }), encoding="utf-8")
    assert _corner_state(ws.paper)["narration_seq"] == 7

    manual.write_text(json.dumps({
        "status": "active", "started_at": 150.0, "last_progress_at": 250.0,
        "display_mode": "live", "narration_seq": 9
    }), encoding="utf-8")
    assert _corner_state(ws.paper)["narration_seq"] == 9

    regular.write_text("{broken", encoding="utf-8")
    manual.write_text(json.dumps({
        "status": "completed", "started_at": 150.0, "last_progress_at": 250.0,
        "display_mode": "live", "narration_seq": 9
    }), encoding="utf-8")
    state = _corner_state(ws.paper)
    assert state["narration_seq"] == 9
    assert state["display_mode"] == "paper"
