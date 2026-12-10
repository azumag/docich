"""Account-wide LIVE loss limit: daily cap and drawdown latch (new buys stop, sells go on).

Mock exchange, synthetic fills and frames only.  No network.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from docich.trading.live import act, loss_limit
from docich.trading.live.ledger import FillRecord, OrderObservation
from docich.trading.live.paths import live_layout

from test_trading_live_support import Harness, Workspace, block_network
import test_trading_live_decide as decide_tests
import test_trading_live_free_mirror as free_tests

NOW = 1795748400.0          # 2026-11-27 12:00 JST
DAY = 86400.0
RATES = {"OAS/JPY": D("0.001"), "XYM/JPY": D("0.001")}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    block_network(monkeypatch)


@pytest.fixture
def ws():
    workspace = Workspace()
    yield workspace
    workspace.cleanup()


@pytest.fixture
def h(ws):
    harness = Harness(ws, symbols=("OAS/JPY", "XYM/JPY"), jpy="10000")
    yield harness
    harness.close()


def _trade(h, *, key, side, amount, price, at, fee="0", symbol="OAS/JPY"):
    intent = h.ledger.create_intent(h.lease, h.req(symbol=symbol, side=side, key=key,
                                                   amount=amount, price=price), now=at)
    order_id = f"o-{key}"
    h.ledger.record_order_observation(h.lease, OrderObservation(
        exchange_order_id=order_id, intent_id=intent.intent_id, symbol=symbol, side=side,
        order_type="limit", amount=amount, status="FULLY_FILLED", executed_amount=amount,
        remaining_amount="0", price=price), now=at)
    h.ledger.record_fill(h.lease, FillRecord(
        fill_id=f"f-{key}", exchange_order_id=order_id, symbol=symbol, side=side,
        amount=amount, price=price, quote_notional=str(D(amount) * D(price)), executed_at=at,
        fee_status="known", fee_amount=fee, fee_currency="JPY"), now=at)
    for before, after in (("PLANNED", "SUBMITTING"), ("SUBMITTING", "ACKED"), ("ACKED", "FILLED")):
        h.ledger.transition_intent(h.lease, intent.intent_id, expected_state=before,
                                   to_state=after, now=at)
    return intent


def _eval(ws, h, *, now, closes=None, capital="10000"):
    return loss_limit.evaluate(ws.state, h.ledger, capital=D(capital),
                               last_closes={k: D(v) for k, v in (closes or {}).items()},
                               fee_rates=RATES, now=now)


# ---- P&L ------------------------------------------------------------------------------------
def test_account_pnl_is_net_of_fees_and_marks_open_positions_at_the_close(h):
    _trade(h, key="b1", side="buy", amount="10", price="100", at=NOW - DAY, fee="1")
    _trade(h, key="s1", side="sell", amount="10", price="90", at=NOW - 60, fee="1")
    _trade(h, key="b2", side="buy", amount="10", price="100", at=NOW - 30, symbol="XYM/JPY")
    pnl = loss_limit.account_pnl(h.ledger, since=NOW - 2 * DAY, day=loss_limit.jst_day(NOW),
                                 last_closes={"XYM/JPY": D("80")}, fee_rates=RATES)
    # realized: 900 - 1 - 1001 = -102; unrealized: 10 x 80 x 0.999 - 1000 = -200.8
    assert pnl.realized_since == D("-102")
    assert pnl.realized_day == D("-102")
    assert pnl.unrealized == D("-200.8")
    assert pnl.unpriced == 0
    later = loss_limit.account_pnl(h.ledger, since=NOW, day="2026-11-28",
                                   last_closes={}, fee_rates=RATES)
    assert (later.realized_since, later.realized_day) == (D(0), D(0))
    assert later.unpriced == 1 and later.unrealized == D(0)       # held at cost


# ---- the guard ------------------------------------------------------------------------------
def test_a_missing_state_takes_a_baseline_and_blocks_nothing(ws, h):
    guard = _eval(ws, h, now=NOW)
    assert guard.causes == ()
    state = loss_limit.read_state(ws.state)
    assert state["baseline_at"] == NOW and state["high_water"] == "0"
    path = live_layout(ws.state).root / loss_limit.STATE_FILENAME
    assert path.stat().st_mode & 0o777 == 0o600


def test_the_daily_cap_stops_buys_until_the_next_jst_day(ws, h):
    assert _eval(ws, h, now=NOW).causes == ()
    _trade(h, key="b1", side="buy", amount="10", price="100", at=NOW + 60)
    _trade(h, key="s1", side="sell", amount="10", price="80", at=NOW + 120)   # -200 = 2%
    assert _eval(ws, h, now=NOW + 180).causes == ()
    _trade(h, key="b2", side="buy", amount="10", price="100", at=NOW + 240)
    # an open loss counts too: 10 x 88 x 0.999 - 1000 = -120.88; -320.88 <= -300
    assert _eval(ws, h, now=NOW + 300, closes={"OAS/JPY": "88"}).causes == (loss_limit.DAILY_CAUSE,)
    # latched for the day even when the price comes back
    assert _eval(ws, h, now=NOW + 360, closes={"OAS/JPY": "120"}).causes == (loss_limit.DAILY_CAUSE,)
    # the next JST day starts clean
    assert _eval(ws, h, now=NOW + DAY, closes={"OAS/JPY": "100"}).causes == ()


def test_the_drawdown_latch_needs_the_owner_to_reset_it(ws, h):
    assert _eval(ws, h, now=NOW).causes == ()
    day = NOW
    # ten days of -101 each: never 3% in a day, but 10% (1000) from the high-water mark
    for index in range(10):
        day = NOW + (index + 1) * DAY
        _trade(h, key=f"b{index}", side="buy", amount="10", price="100", at=day)
        _trade(h, key=f"s{index}", side="sell", amount="10", price="90", at=day + 60, fee="1")
        causes = _eval(ws, h, now=day + 120).causes
        assert loss_limit.DAILY_CAUSE not in causes
    assert causes == (loss_limit.DRAWDOWN_CAUSE,)
    assert _eval(ws, h, now=day + 5 * DAY).causes == (loss_limit.DRAWDOWN_CAUSE,)   # latched
    (live_layout(ws.state).root / loss_limit.STATE_FILENAME).unlink()                # owner reset
    assert _eval(ws, h, now=day + 6 * DAY).causes == ()


def test_the_drawdown_is_measured_from_the_high_water_mark(ws, h):
    assert _eval(ws, h, now=NOW).causes == ()
    _trade(h, key="b1", side="buy", amount="10", price="100", at=NOW + DAY)
    _trade(h, key="s1", side="sell", amount="10", price="150", at=NOW + DAY + 60)    # +500
    assert _eval(ws, h, now=NOW + DAY + 120).causes == ()
    for index in range(4):   # -280 a day: 1120 below the mark, only 620 below the baseline
        at = NOW + (index + 2) * DAY
        _trade(h, key=f"b{index + 2}", side="buy", amount="10", price="100", at=at)
        _trade(h, key=f"s{index + 2}", side="sell", amount="10", price="72", at=at + 60)
        causes = _eval(ws, h, now=at + 120).causes
    assert causes == (loss_limit.DRAWDOWN_CAUSE,)


def test_owner_overrides_and_broken_files_fail_closed(ws, h):
    owner = live_layout(ws.state).owner_dir
    owner.mkdir(parents=True, exist_ok=True)
    (owner / loss_limit.OWNER_FILENAME).write_text(json.dumps({"daily_fraction": "0.01"}))
    assert _eval(ws, h, now=NOW).causes == ()
    _trade(h, key="b1", side="buy", amount="10", price="100", at=NOW + 60)
    _trade(h, key="s1", side="sell", amount="10", price="89", at=NOW + 120)   # -110 >= 1%
    assert _eval(ws, h, now=NOW + 180).causes == (loss_limit.DAILY_CAUSE,)
    (owner / loss_limit.OWNER_FILENAME).write_text(json.dumps({"daily_fraction": "0.9"}))
    assert _eval(ws, h, now=NOW + 240).causes == (loss_limit.CONFIG_INVALID_CAUSE,)
    (owner / loss_limit.OWNER_FILENAME).unlink()
    (live_layout(ws.state).root / loss_limit.STATE_FILENAME).write_text("{not json")
    assert _eval(ws, h, now=NOW + 300).causes == (loss_limit.STATE_INVALID_CAUSE,)
    # the broken file is left for the owner to look at
    assert (live_layout(ws.state).root / loss_limit.STATE_FILENAME).read_text() == "{not json"


def test_an_unexpected_error_blocks_buys(ws, h, monkeypatch):
    monkeypatch.setattr(loss_limit, "account_pnl", lambda *a, **k: 1 / 0)
    assert _eval(ws, h, now=NOW).causes == (loss_limit.UNAVAILABLE_CAUSE,)


# ---- trade mode: buys stop, sells go on -------------------------------------------------------
def _latch(ws):
    root = live_layout(ws.state).root
    (root / loss_limit.STATE_FILENAME).write_text(json.dumps({
        "schema_version": 1, "baseline_at": 0.0, "baseline_capital": "10000",
        "baseline_unrealized": "0", "high_water": "0", "drawdown_stopped": True,
        "day": "2000-01-01", "day_capital": "10000", "daily_stopped": False}))


def test_a_latched_account_places_no_buy_but_still_sells(ws, h, monkeypatch):
    monkeypatch.setattr(free_tests.decide_module, "scan_live",
                        lambda *a, **k: free_tests.LiveSignals((), (), (), {}))
    _base, ps = free_tests._sets()
    decide_tests.store(h, ps)
    free_tests._fill(h, ps.free.digest, amount="5", price="100")
    free_tests._weights(ws, h.clock.seconds(), {"XYM/JPY": "0.2"})     # OAS left the mirror
    _latch(ws)
    rig, ctx = free_tests._rig(ws, h, ps)
    act.decide_and_act(rig.deps, rig.state, ctx)
    intents = free_tests._free_intents(h, ps.free)
    assert [(i.symbol, i.side) for i in intents if i.decision_key != "live1f:free-1"] == [
        ("OAS/JPY", "sell")]
    assert loss_limit.DRAWDOWN_CAUSE in ctx.block_reasons


def test_without_a_latch_the_same_cycle_buys(ws, h, monkeypatch):
    monkeypatch.setattr(free_tests.decide_module, "scan_live",
                        lambda *a, **k: free_tests.LiveSignals((), (), (), {}))
    _base, ps = free_tests._sets()
    decide_tests.store(h, ps)
    free_tests._weights(ws, h.clock.seconds(), {"XYM/JPY": "0.2"})
    rig, ctx = free_tests._rig(ws, h, ps)
    act.decide_and_act(rig.deps, rig.state, ctx)
    assert [(i.symbol, i.side) for i in free_tests._free_intents(h, ps.free)] == [("XYM/JPY", "buy")]
    assert loss_limit.read_state(ws.state) is not None


def test_shadow_mode_does_not_judge(ws, h, monkeypatch):
    calls = []
    monkeypatch.setattr(loss_limit, "judge_cycle", lambda *a, **k: calls.append(1))
    monkeypatch.setattr(free_tests.decide_module, "scan_live",
                        lambda *a, **k: free_tests.LiveSignals((), (), (), {}))
    _base, ps = free_tests._sets()
    decide_tests.store(h, ps)
    rig, _ = free_tests._rig(ws, h, ps)
    ctx = decide_tests.make_ctx(rig, mode="shadow")
    act.decide_and_act(rig.deps, rig.state, ctx)
    assert calls == []
