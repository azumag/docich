"""LIVE decisions: signals -> inputs -> books -> sizing -> recorded decisions (L4b-5b-2a).

The ledger, lease, policy storage, mock exchange and executor are the real LIVE pieces
from the shared harness; only the reader hooks (health/reload/balance/rules/books) and the
public market data are faked, as in the cycle tests.  Every number is pinned against the
hand calculation in the task; money is ``Decimal`` and compared with ``==``.  Nothing here
touches the network, and no order is planned, sent or intended: the decision event log is
the only write this module makes.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import threading
import time
import textwrap
from dataclasses import dataclass
from decimal import Decimal as D
from pathlib import Path

import pytest

from docich.trading.live import decide as decide_module
from docich.trading.live.act import decide_and_act as act_decide
from docich.trading.live import views
from docich.trading.live.cycle import CycleContext, CycleDeps, CycleOutcome, CycleState
from docich.trading.live.decide import build_decisions, decide_and_act
from docich.trading.live.exchange import MarketRules, OrderBook
from docich.trading.live.executor import OrderExecutor
from docich.trading.live.lease import LeaseLost
from docich.trading.live.ledger import (FillRecord, IntentRequest, LiveLedgerError,
                                        OrderObservation)
from docich.trading.live.policy import build_policy, policy_set_from_policies
from docich.trading.live.safety import SafetyReason, read_safety_state
from docich.trading.live.signals import LiveSignals
from docich.trading.market_data import MarketFrame
from docich.trading.models import Opportunity
from docich.trading.strategy_lab import Condition, Rule, StrategyExperiment

from test_trading_live_support import Harness, Workspace, block_network
import test_trading_live_signals as signals_tests

NOW = 1_700_000_000.0
SRC = Path(decide_module.__file__).parents[3]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    block_network(monkeypatch)


@pytest.fixture
def ws():
    workspace = Workspace()
    yield workspace
    workspace.cleanup()


@pytest.fixture
def harnesses(ws):
    made = []

    def make(**kw):
        harness = Harness(ws, **kw)
        made.append(harness)
        return harness

    yield make
    for harness in made:
        harness.close()


# ---- builders -------------------------------------------------------------------------
def spec(experiment_id: str = "exp-1", *, entry_fraction: str = "0.30",
         trigger_fraction: str = "0.05") -> StrategyExperiment:
    """A policy whose fraction is 0.30; its firing entry rule asks for only 0.05."""
    return StrategyExperiment(
        experiment_id=experiment_id,
        name=f"{experiment_id} name",
        thesis=f"{experiment_id} thesis",
        entry_rules=(
            Rule("entry-1", "all",
                 (Condition("return_bps", ">=", D("10000"), 2),), D(entry_fraction)),
            Rule("entry-2", "all",
                 (Condition("return_bps", "<=", D("-100"), 2),), D(trigger_fraction)),
        ),
        exit_rules=(
            Rule("exit-1", "all", (Condition("hold_minutes", ">=", D("100000")),),
                 D("0.10")),
        ),
        max_pair_correlation=D("0.85"),
    )


def policy_set_for(*symbols):
    return policy_set_from_policies(
        {symbol: build_policy(spec(), symbol) for symbol in symbols}
    )


def rule(symbol: str = "OAS/JPY", *, fee: str | None = "0.001", step: str = "0.01",
         min_amount: str = "0.01", tick: str = "1", quote_unit: str = "1",
         base_unit: str = "0.01") -> MarketRules:
    base, quote = symbol.split("/")
    return MarketRules(
        symbol=symbol, base=base, quote=quote, amount_step=D(step),
        min_amount=D(min_amount), price_tick=D(tick), base_unit=D(base_unit),
        quote_unit=D(quote_unit),
        max_fee_rate=None if fee is None else D(fee),
    )


def frame(symbol: str = "OAS/JPY", *, price: str = "100", at: float = NOW,
          timeframe: int = 300) -> MarketFrame:
    return MarketFrame(symbol=symbol, timeframe_seconds=timeframe,
                       timestamps=(float(at),), closes=(D(price),), volumes=(D("1"),))


def book(symbol: str = "OAS/JPY", *, bids=(("100", "1000"),), asks=(("100", "1000"),),
         ts: int | None = None) -> OrderBook:
    return OrderBook(
        symbol=symbol,
        bids=tuple((D(price), D(amount)) for price, amount in bids),
        asks=tuple((D(price), D(amount)) for price, amount in asks),
        exchange_ts_ms=int(NOW * 1000) if ts is None else int(ts),
    )


def opportunity(symbol: str, side: str, *, oid: str = "opp-1", fraction: str = "0.05",
                score: str = "0.5", expires_at: float = NOW + 60) -> Opportunity:
    if side == "buy":
        strategy, reason = "lab:exp-1:entry-2", "entry_signal"
    else:
        strategy, reason = "lab:exp-1:exit-1", "exit_signal"
    return Opportunity(
        opportunity_id=oid,
        strategy_id=strategy,
        symbol=symbol,
        side=side,
        score=D(score),
        expected_edge_bps=D("10"),
        max_notional_fraction=D(fraction),
        expires_at=expires_at,
        reason_code=reason,
    )


@dataclass(frozen=True)
class FakeHealth:
    last_error_kind: str | None = None
    consecutive_failures: int = 0


class DecideReader:
    """The executor's inner reader: test rules/books/health, everything else the mock's."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.rules: dict[str, MarketRules] = {}
        self.health_value = FakeHealth()
        self.health_error: Exception | None = None
        self.reload_error: Exception | None = None
        self.balance_error: Exception | None = None
        self.books: dict[str, object] = {}
        self.book_calls: list[tuple[str, int]] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def health(self):
        if self.health_error is not None:
            raise self.health_error
        return self.health_value

    def reload_rules(self) -> None:
        if self.reload_error is not None:
            raise self.reload_error
        inner = getattr(self._inner, "reload_rules", None)
        if callable(inner):
            inner.reload_rules()

    def fetch_balance(self):
        if self.balance_error is not None:
            raise self.balance_error
        return self._inner.fetch_balance()

    def market_rules(self, symbol: str) -> MarketRules:
        return self.rules.get(symbol, self._inner.market_rules(symbol))

    def fetch_order_book(self, symbol: str, *, depth: int = 20) -> OrderBook:
        self.book_calls.append((symbol, depth))
        value = self.books.get(symbol)
        if isinstance(value, Exception):
            raise value
        if value is not None:
            return value
        return self._inner.fetch_order_book(symbol, depth=depth)


class FakeMarketData:
    def __init__(self, clock) -> None:
        self.clock = clock
        self.overrides: dict[str, object] = {}
        self.calls: list[tuple[str, float]] = []

    def fetch_frame(self, symbol: str, now: float) -> MarketFrame:
        self.calls.append((symbol, now))
        value = self.overrides.get(symbol)
        if isinstance(value, Exception):
            raise value
        if value is not None:
            return value
        return frame(symbol, at=float(self.clock()))


@dataclass
class Rig:
    h: Harness
    ws: Workspace
    ps: object
    rules: dict[str, MarketRules]
    reader: DecideReader
    executor: object
    gate: object
    clock: object
    market: FakeMarketData
    deps: CycleDeps
    deps_kwargs: dict
    state: CycleState


def make_rig(ws: Workspace, h: Harness, *, ps, rules, symbols=("OAS/JPY",),
             book_overrides=None) -> Rig:
    symbols = tuple(symbols)
    clock = h.clock.seconds
    gate = h._gate
    reader = DecideReader(h.mock)
    reader.rules = dict(rules)
    for symbol in symbols:
        reader.books[symbol] = book(symbol)
    if book_overrides:
        reader.books.update(book_overrides)
    executor = OrderExecutor(h.ledger, h.lease, reader=reader, sender=None,
                             enable_check=gate, clock=clock, symbols=symbols,
                             config=h.config)
    market = FakeMarketData(clock)
    kwargs = dict(ledger=h.ledger, lease=h.lease, executor=executor, reader=reader,
                  market_data=market, gate=gate, policy_set=ps, symbols=symbols,
                  clock=clock, stop_requested=lambda: False, decide=decide_and_act)
    return Rig(h=h, ws=ws, ps=ps, rules=rules, reader=reader, executor=executor,
               gate=gate, clock=clock, market=market, deps=CycleDeps(**kwargs),
               deps_kwargs=kwargs, state=CycleState(cycle_number=1))


def make_ctx(rig: Rig, *, mode: str = "shadow", block_reasons=(), frames=None,
             safety=None) -> CycleContext:
    return CycleContext(
        now=rig.clock(),
        mode=mode,
        enable=rig.gate(),
        safety=read_safety_state(rig.h.ledger) if safety is None else safety,
        balance=rig.h.mock.fetch_balance(),
        frames=({symbol: frame(symbol) for symbol in rig.deps.symbols}
                if frames is None else frames),
        stale_symbols=(),
        block_reasons=set(block_reasons),
        can_decide=True,
    )


# ---- ledger builders ------------------------------------------------------------------
def store(h: Harness, ps) -> None:
    h.ledger.store_policy_set(h.lease, ps, now=h.clock.seconds())


def open_buy(h: Harness, ps, *, symbol="OAS/JPY", amount="10", price="100", key="entry-1"):
    return h.ledger.create_intent(
        h.lease,
        IntentRequest(
            decision_key=f"live1:{key}",
            symbol=symbol,
            side="buy",
            order_type="limit",
            amount=amount,
            price=price,
            policy_digest=ps.policy_for(symbol).digest,
            rule_id="entry-1",
        ),
        now=h.clock.seconds(),
    )


def fill_position(h: Harness, ps, *, symbol="OAS/JPY", amount="10", price="100",
                  key="entry-1", fee_amount="0", fee_currency=None):
    buy = open_buy(h, ps, symbol=symbol, amount=amount, price=price, key=key)
    order_id = f"o-{key}"
    h.ledger.record_order_observation(
        h.lease,
        OrderObservation(
            exchange_order_id=order_id,
            intent_id=buy.intent_id,
            symbol=symbol,
            side="buy",
            order_type="limit",
            amount=amount,
            status="FULLY_FILLED",
            executed_amount=amount,
            remaining_amount="0",
            price=price,
        ),
        now=h.clock.seconds(),
    )
    quote = symbol.split("/")[1]
    h.ledger.record_fill(
        h.lease,
        FillRecord(
            fill_id=f"f-{key}",
            exchange_order_id=order_id,
            symbol=symbol,
            side="buy",
            amount=amount,
            price=price,
            quote_notional=str(D(amount) * D(price)),
            executed_at=h.clock.seconds(),
            fee_status="known",
            fee_amount=fee_amount,
            fee_currency=quote if fee_currency is None else fee_currency,
        ),
        now=h.clock.seconds(),
    )
    for expected, to_state in (("PLANNED", "SUBMITTING"), ("SUBMITTING", "ACKED"),
                               ("ACKED", "FILLED")):
        h.ledger.transition_intent(h.lease, buy.intent_id, expected_state=expected,
                                   to_state=to_state, now=h.clock.seconds())
    return buy


def intent_count(ledger) -> int:
    with ledger.read_cursor() as cur:
        return cur.execute("SELECT COUNT(*) FROM intents").fetchone()[0]


def position_status(ledger, position_id: str) -> str:
    with ledger.read_cursor() as cur:
        return cur.execute("SELECT status FROM positions WHERE position_id=?",
                           (position_id,)).fetchone()[0]


def decision_rows(ledger) -> list[views.EventRow]:
    return views.events_of_kind(ledger, "live_decision")


# ---- g1: the buy hand calculation (real scan_live) -------------------------------------
def test_a_buy_opportunity_is_sized_and_recorded_as_a_plan(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    # The signals tests' own frame builder: ten bars ending at 100, two bars after a 110
    # print, so the real scan_live fires the 0.05 entry rule.
    monkeypatch.setattr(signals_tests, "NOW", NOW)
    ctx = make_ctx(rig, frames={
        "OAS/JPY": signals_tests.frame("OAS/JPY", [100, 100, 100, 100, 100, 100, 100,
                                                   110, 105, 100])})

    built = build_decisions(rig.deps, rig.state, ctx)

    # The real scan_live finds exactly one entry, from the 0.05 rule, under a 0.30 policy.
    assert len(built.signals.entries) == 1
    entry = built.signals.entries[0]
    assert entry.symbol == "OAS/JPY"
    assert entry.max_notional_fraction == D("0.05")
    assert ps.policy_for("OAS/JPY").max_opportunity_fraction == D("0.30")
    assert built.signals.exits == ()

    assert built.result is not None
    assert built.result.sells == ()
    assert len(built.result.buys) == 1
    plan = built.result.buys[0]
    # cap 500; amount 5.00 at 100; required_quote 5*100*1.001+1
    assert plan.amount == D("5")
    assert plan.price == D("100")
    assert plan.required_quote == D("501.5")
    assert plan.side == "buy" and plan.symbol == "OAS/JPY"
    assert built.buys_blocked is False and built.block_causes == ()
    assert built.over_budget is False

    rows = decision_rows(h.ledger)
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["action"] == "plan" and payload["side"] == "buy"
    assert D(payload["amount"]) == D("5")
    assert D(payload["price"]) == D("100")
    assert D(payload["required_quote"]) == D("501.5")
    assert payload["blocks"] == ""
    assert payload["cycle"] == "1"
    assert intent_count(h.ledger) == 0


# ---- g2: a sell under the position's entry digest ---------------------------------------
def test_a_sell_is_planned_for_a_held_position_under_its_entry_digest(ws, harnesses,
                                                                     monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    h.mock.adjust_balance("OAS", "10")
    bought = fill_position(h, ps, amount="10", price="100")
    digest = ps.policy_for("OAS/JPY").digest
    assert bought.policy_digest == digest

    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    exit_opportunity = opportunity("OAS/JPY", "sell", oid="exit-1")
    signals = LiveSignals((), (exit_opportunity,), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: signals)

    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert built.result is not None
    assert built.result.buys == ()
    assert len(built.result.sells) == 1
    plan = built.result.sells[0]
    assert plan.amount == D("10")
    assert plan.price == D("100")
    assert plan.policy_digest == digest
    assert plan.position_id == bought.position_id
    assert plan.decision_key.endswith(":a0")

    rows = decision_rows(h.ledger)
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["action"] == "plan" and payload["side"] == "sell"
    assert payload["decision_key"].endswith(":a0")
    assert payload["digest"] == digest[:16]


# ---- g3: dedupe and pruning ------------------------------------------------------------
def test_dedupe_records_each_decision_once_per_reason(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})

    buy = opportunity("OAS/JPY", "buy", oid="opp-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    rig.reader.books["OAS/JPY"] = book(ts=int(NOW * 1000) - 16_000)

    first = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert first.result is None
    assert first.signals.entries == ()
    rows = decision_rows(h.ledger)
    assert [row.payload["reason"] for row in rows] == ["stale_book"]
    first_key = ("skip", "opp-1", "stale_book")
    assert first_key in rig.state.dedupe

    # The same cycle again: the stale_book decision is already present.
    second = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert second.result is None
    assert len(decision_rows(h.ledger)) == 1

    # The same opportunity with a different reason (fresh book -> plan) is one new row.
    rig.reader.books["OAS/JPY"] = book()
    third = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert third.result is not None and len(third.result.buys) == 1
    rows = decision_rows(h.ledger)
    assert len(rows) == 2
    assert rows[1].payload["action"] == "plan"
    plan_key = ("plan", third.result.buys[0].decision_key, "entry_signal")
    assert plan_key in rig.state.dedupe

    # Pruning: a small cap and cycle numbers far apart delete the old keys, keep the new one.
    monkeypatch.setattr(decide_module, "DEDUPE_MAX_ENTRIES", 2)
    rig.state.cycle_number = 5000
    later = opportunity("OAS/JPY", "buy", oid="opp-2")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((later,), (), (), {}))
    fourth = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert fourth.result is not None and len(fourth.result.buys) == 1

    assert first_key not in rig.state.dedupe
    assert plan_key not in rig.state.dedupe
    new_key = ("plan", fourth.result.buys[0].decision_key, "entry_signal")
    assert rig.state.dedupe[new_key] == 5000
    assert len(decision_rows(h.ledger)) == 3


# ---- g4: blocks stop buys but never sells ----------------------------------------------
@pytest.mark.parametrize("case,cause", [
    ("safety", "safety"),
    ("fee", "fee_rate_unknown"),
    ("rules", "rules_unavailable"),
])
def test_blocks_stop_buys_but_not_sells(ws, harnesses, monkeypatch, case, cause):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    h.mock.adjust_balance("OAS", "10")
    fill_position(h, ps, amount="10", price="100")

    fee = None if case == "fee" else "0.001"
    rules = {"OAS/JPY": rule(fee=fee)}
    if case == "fee":
        # An open buy whose symbol has no fee bound makes build_cycle_inputs raise
        # open_buy_exposure's "fee rate unknown" ValueError, so inputs.block_buys is set.
        open_buy(h, ps, key="open-buy", amount="1", price="100")
    if case == "safety":
        h.ledger.trip_safety(SafetyReason.UNKNOWN_ORDER, detail="test trip",
                             now=h.clock.seconds())

    rig = make_rig(ws, h, ps=ps, rules=rules)
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    sell = opportunity("OAS/JPY", "sell", oid="sell-1")
    signals = LiveSignals((buy,), (sell,), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: signals)
    block_reasons = {"rules_unavailable"} if case == "rules" else set()

    built = build_decisions(rig.deps, rig.state,
                            make_ctx(rig, block_reasons=block_reasons))

    assert built.buys_blocked is True
    assert built.block_causes == (cause,)
    assert built.result is not None
    assert built.result.buys == ()
    assert len(built.result.sells) == 1
    assert built.result.sells[0].symbol == "OAS/JPY"
    assert any(str(skip.reason_code) == "buys_blocked_safety"
               and skip.opportunity_id == "buy-1" for skip in built.result.skipped)

    rows = decision_rows(h.ledger)
    buy_skips = [row.payload for row in rows
                 if row.payload["action"] == "skip" and row.payload["side"] == "buy"]
    assert len(buy_skips) == 1
    assert buy_skips[0]["reason"] == "buys_blocked_safety"
    assert cause in buy_skips[0]["blocks"]
    sell_plans = [row.payload for row in rows
                  if row.payload["action"] == "plan" and row.payload["side"] == "sell"]
    assert len(sell_plans) == 1


# ---- g5: stale/missing books drop the symbol before sizing ------------------------------
def test_a_stale_or_missing_book_drops_the_symbol_before_sizing(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    sell = opportunity("OAS/JPY", "sell", oid="sell-1")
    both = LiveSignals((buy,), (sell,), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: both)

    # 16 s old: both the entry and the exit of the symbol are dropped before sizing.
    rig.reader.books["OAS/JPY"] = book(ts=int(NOW * 1000) - 16_000)
    real_size = decide_module.size_orders
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(1)
        raise AssertionError("a fully dropped symbol must never reach size_orders")

    monkeypatch.setattr(decide_module, "size_orders", forbidden)
    built = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert built.result is None
    assert calls == []
    assert built.signals.entries == () and built.signals.exits == ()
    rows = decision_rows(h.ledger)
    assert [(row.payload["side"], row.payload["reason"]) for row in rows] == [
        ("buy", "stale_book"), ("sell", "stale_book")]
    monkeypatch.setattr(decide_module, "size_orders", real_size)

    # A fetch that raises is book_unavailable for both sides.
    rig.reader.books["OAS/JPY"] = RuntimeError("book down")
    built = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert built.result is None
    rows = decision_rows(h.ledger)
    assert [(row.payload["side"], row.payload["reason"]) for row in rows[-2:]] == [
        ("buy", "book_unavailable"), ("sell", "book_unavailable")]

    # A book for another symbol is book_unavailable too.
    rig.reader.books["OAS/JPY"] = book(symbol="XYM/JPY")
    built = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert built.result is None
    assert [row.payload["reason"] for row in decision_rows(h.ledger)][-2:] == [
        "book_unavailable", "book_unavailable"]

    # Exactly 15 s old is not stale (the boundary is exclusive).
    rig.reader.books["OAS/JPY"] = book(ts=int(NOW * 1000) - 15_000)
    fresh_only = LiveSignals((buy,), (), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: fresh_only)
    built = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert built.result is not None and len(built.result.buys) == 1



def test_parallel_book_fetch_is_serial_unless_reader_declares_workers(ws, harnesses, monkeypatch):
    """Undeclared readers share one transport and must stay serial; only a
    reader that explicitly declares ``fetch_book_workers``/``max_workers``
    (a thread-safe one) may fan out."""
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")},
                   symbols=("OAS/JPY", "XYM/JPY"))
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))
    real_fetch = rig.reader.fetch_order_book
    lock = threading.Lock()
    active = {"count": 0, "max": 0}

    def overlapping_fetch(symbol, *, depth=20):
        with lock:
            active["count"] += 1
            active["max"] = max(active["max"], active["count"])
        try:
            time.sleep(0.01)
            return real_fetch(symbol, depth=depth)
        finally:
            with lock:
                active["count"] -= 1

    monkeypatch.setattr(rig.reader, "fetch_order_book", overlapping_fetch)

    # No fetch_book_workers/max_workers on the reader: serial fetch.
    built = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert active["max"] == 1
    assert sorted(rig.reader.book_calls) == [("OAS/JPY", 20), ("XYM/JPY", 20)]
    assert built.result is not None and built.result.buys

    # An explicit worker declaration opts the reader into parallel fetches.
    rig.reader.fetch_book_workers = 2
    active["max"] = 0
    rig.reader.book_calls.clear()
    second = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert active["max"] == 2
    assert sorted(rig.reader.book_calls) == [("OAS/JPY", 20), ("XYM/JPY", 20)]
    assert second.result is not None


def test_parallel_book_fetch_isolates_one_symbols_failure(ws, harnesses, monkeypatch):
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")},
                   symbols=("OAS/JPY", "XYM/JPY"))
    rig.reader.fetch_book_workers = 4  # this reader is declared thread-safe
    rig.reader.books["OAS/JPY"] = RuntimeError("one book failed")
    rig.reader.books["XYM/JPY"] = book("XYM/JPY")
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))
    real_fetch = rig.reader.fetch_order_book
    lock = threading.Lock()
    active = {"count": 0, "max": 0}

    def overlapping_fetch(symbol, *, depth=20):
        with lock:
            active["count"] += 1
            active["max"] = max(active["max"], active["count"])
        try:
            time.sleep(0.01)
            return real_fetch(symbol, depth=depth)
        finally:
            with lock:
                active["count"] -= 1

    monkeypatch.setattr(rig.reader, "fetch_order_book", overlapping_fetch)
    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert active["max"] == 2
    assert sorted(rig.reader.book_calls) == [("OAS/JPY", 20), ("XYM/JPY", 20)]
    assert built.result is not None
    assert [plan.symbol for plan in built.result.buys] == ["XYM/JPY"]
    rows = decision_rows(h.ledger)
    assert any(row.payload["symbol"] == "OAS/JPY"
               and row.payload["reason"] == "book_unavailable" for row in rows)


# ---- g6: one invalid market must not stop the others -----------------------------------
def test_one_invalid_market_does_not_stop_the_other_symbols(ws, harnesses, monkeypatch):
    """XYM/JPY has price_tick 0, which ``sizing._rules_values`` really refuses with a
    ValueError; no size_orders monkeypatch is needed to make that market invalid."""
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rules = {"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY", tick="0")}
    rig = make_rig(ws, h, ps=ps, rules=rules, symbols=("OAS/JPY", "XYM/JPY"),
                   book_overrides={"OAS/JPY": book("OAS/JPY"),
                                   "XYM/JPY": book("XYM/JPY")})
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))

    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert built.result is not None
    assert len(built.result.buys) == 1
    assert built.result.buys[0].symbol == "OAS/JPY"
    assert {item.symbol for item in built.signals.entries} == {"OAS/JPY"}

    rows = decision_rows(h.ledger)
    invalid = [row.payload for row in rows if row.payload["reason"] == "market_invalid"]
    assert len(invalid) == 1
    assert invalid[0]["symbol"] == "XYM/JPY"
    plans = [row.payload for row in rows if row.payload["action"] == "plan"]
    assert len(plans) == 1 and plans[0]["symbol"] == "OAS/JPY"


# ---- g7: the cycle budget --------------------------------------------------------------
def test_the_cycle_budget(ws, harnesses, monkeypatch):
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    h.mock.adjust_balance("XYM", "10")
    fill_position(h, ps, symbol="XYM/JPY", amount="10", price="100", key="entry-xym")
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")},
                   symbols=("OAS/JPY", "XYM/JPY"))
    rig.reader.books["XYM/JPY"] = book("XYM/JPY", ts=int((NOW + 41) * 1000))  # fetch-time clock is NOW+41
    entry = opportunity("OAS/JPY", "buy", oid="buy-1")
    exit_opportunity = opportunity("XYM/JPY", "sell", oid="exit-1")
    signals = LiveSignals((entry,), (exit_opportunity,), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: signals)

    ctx = make_ctx(rig)
    h.clock.advance(41)

    # (a) an entry-only symbol is not even fetched; a symbol with an exit still is.
    first = build_decisions(rig.deps, rig.state, ctx)
    assert rig.reader.book_calls == [("XYM/JPY", 20)]
    assert first.result is not None
    assert first.result.buys == ()
    assert len(first.result.sells) == 1 and first.result.sells[0].symbol == "XYM/JPY"
    assert first.signals.entries == ()
    assert first.over_budget is True
    rows = decision_rows(h.ledger)
    assert any(row.payload["action"] == "skip"
               and row.payload["reason"] == "cycle_budget"
               and row.payload["symbol"] == "OAS/JPY" for row in rows)

    # (b) the clock crosses the budget only after the real sizing call: buys are dropped,
    # sells stay.  The real sizing call is call 1 and the buy-free re-run is call 2.
    h.clock.advance(-41)
    assert rig.clock() == NOW
    # g7(b) fetches at NOW again: move the fixture book's timestamp to that fetch clock,
    # otherwise the two-sided age check sees a book 41 s in the future and drops XYM/JPY.
    rig.reader.books["XYM/JPY"] = book("XYM/JPY", ts=int(NOW * 1000))
    buy = opportunity("XYM/JPY", "buy", oid="buy-2")
    sell = opportunity("XYM/JPY", "sell", oid="exit-2")
    both = LiveSignals((buy,), (sell,), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: both)
    real_size = decide_module.size_orders
    calls: list[int] = []
    sized_buys: list[int] = []

    def wrapper(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg, **kwargs):
        out = real_size(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                        **kwargs)
        calls.append(1)
        sized_buys.append(len(out.buys))
        if len(calls) == 1:
            h.clock.advance(41)
        return out

    monkeypatch.setattr(decide_module, "size_orders", wrapper)
    state = CycleState(cycle_number=1)
    second = build_decisions(rig.deps, state, make_ctx(rig))

    assert len(calls) == 2
    assert sized_buys == [1, 0]                # the real call planned the buy; the re-run did not
    assert second.over_budget is True
    assert second.result is not None
    assert second.result.buys == ()
    assert len(second.result.sells) == 1
    payloads = [row.payload for row in decision_rows(h.ledger)]
    assert any(payload["action"] == "skip" and payload["reason"] == "cycle_budget"
               and payload["side"] == "buy" and payload["cycle"] == "1"
               for payload in payloads)
    assert any(payload["action"] == "plan" and payload["side"] == "sell"
               for payload in payloads)


# ---- g8: dust positions become residual inventory ---------------------------------------
def test_dust_positions_are_marked_residual(ws, harnesses, monkeypatch):
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rules = {"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")}
    h.mock.adjust_balance("OAS", "0.005")
    dust = fill_position(h, ps, amount="0.005", price="100", key="dust-oas")
    rig = make_rig(ws, h, ps=ps, rules=rules, symbols=("OAS/JPY", "XYM/JPY"))
    exit_opportunity = opportunity("OAS/JPY", "sell", oid="exit-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((), (exit_opportunity,), (), {}))

    built = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert built.result is not None
    assert built.result.sells == ()
    assert built.result.residual_position_ids == (dust.position_id,)
    assert views.open_position_rows(h.ledger) == []
    assert position_status(h.ledger, dust.position_id) == "residual_inventory"

    # A second cycle over the same (now residual) position does not fail.
    rig.state.cycle_number += 1
    again = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert again.result is not None
    assert again.result.sells == ()

    # A mark that the ledger refuses becomes a skip, never an exception.
    h.mock.adjust_balance("XYM", "0.005")
    dust2 = fill_position(h, ps, symbol="XYM/JPY", amount="0.005", price="100",
                          key="dust-xym")
    exit2 = opportunity("XYM/JPY", "sell", oid="exit-2")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((), (exit2,), (), {}))

    def refuse_mark(*args, **kwargs):
        raise LiveLedgerError("mark refused")

    monkeypatch.setattr(h.ledger, "mark_residual_inventory", refuse_mark)
    rig.state.cycle_number += 1
    failed = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert failed.result is not None
    assert failed.result.residual_position_ids == (dust2.position_id,)
    assert position_status(h.ledger, dust2.position_id) == "open"
    residual_skips = [row.payload for row in decision_rows(h.ledger)
                      if row.payload["reason"] == "residual_mark_failed"]
    assert len(residual_skips) == 1
    assert residual_skips[0]["symbol"] == "XYM/JPY"


# ---- g9: shadow and trade record the same decisions -------------------------------------
def test_shadow_and_trade_modes_record_the_same_decisions(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))

    def forbidden(*args, **kwargs):
        raise AssertionError("decide must not plan, submit or cancel an order")

    rig.executor.plan = forbidden
    rig.executor.submit = forbidden
    rig.executor.cancel = forbidden

    shadow = build_decisions(rig.deps, CycleState(cycle_number=1),
                             make_ctx(rig, mode="shadow"))
    trade = build_decisions(rig.deps, CycleState(cycle_number=1),
                            make_ctx(rig, mode="trade"))

    assert shadow.result is not None and len(shadow.result.buys) == 1
    assert trade.result is not None and len(trade.result.buys) == 1
    rows = decision_rows(h.ledger)
    assert len(rows) == 2
    keys = [(row.payload["action"], row.payload["reason"], row.payload["symbol"],
             row.payload["side"]) for row in rows]
    assert keys[0] == keys[1]
    assert rows[0].payload["mode"] == "shadow"
    assert rows[1].payload["mode"] == "trade"
    assert intent_count(h.ledger) == 0


# ---- g10: through run_cycle ------------------------------------------------------------
def test_decide_and_act_through_run_cycle(ws, harnesses, monkeypatch):
    from docich.trading.live.cycle import run_cycle

    h = harnesses(gate_open=False)
    ps = h.ps
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()},
                   book_overrides={"OAS/JPY": book()})
    buy = opportunity("OAS/JPY", "buy", oid="decide-buy")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))

    # monitor: no enable file, no decide, no decision row
    monitor = run_cycle(rig.deps, rig.state)
    assert monitor.outcome is CycleOutcome.CONTINUE and monitor.mode is None
    assert decision_rows(h.ledger) == []

    # shadow: the normal ACT hook records one plan and one simulated fill
    ws.write_control(mode="shadow")
    rig.deps = CycleDeps(**{**rig.deps_kwargs, "decide": act_decide})
    shadow = run_cycle(rig.deps, rig.state)
    assert shadow.mode == "shadow"
    assert len(decision_rows(h.ledger)) == 1
    assert len(views.events_of_kind(h.ledger, "shadow_fill")) == 1

    # the default CycleDeps (no decide argument) keeps the no-op placeholder
    default_deps = CycleDeps(**{key: value for key, value in rig.deps_kwargs.items()
                                if key != "decide"})
    still_shadow = run_cycle(default_deps, rig.state)
    assert still_shadow.mode == "shadow"
    assert len(decision_rows(h.ledger)) == 1

    # the owner switches the bot off: decide is not reached
    ws.write_control(state="off", mode="shadow")
    disabled = run_cycle(rig.deps, rig.state)
    assert disabled.mode is None
    assert len(decision_rows(h.ledger)) == 1


# ---- g11: recording failures -----------------------------------------------------------
def test_recording_failures(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))

    real_record = h.ledger.record_live_event

    def record_down(*args, **kwargs):
        raise RuntimeError("record down")

    monkeypatch.setattr(h.ledger, "record_live_event", record_down)
    built = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert built.result is not None and len(built.result.buys) == 1
    assert decision_rows(h.ledger) == []
    assert rig.state.dedupe == {}

    # The key was not stored, so the same decision is retried on the next cycle.
    monkeypatch.setattr(h.ledger, "record_live_event", real_record)
    rig.state.cycle_number += 1
    retried = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert retried.result is not None and len(retried.result.buys) == 1
    assert len(decision_rows(h.ledger)) == 1

    def record_lost(*args, **kwargs):
        raise LeaseLost("lease gone")

    monkeypatch.setattr(h.ledger, "record_live_event", record_lost)
    with pytest.raises(LeaseLost):
        build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))


# ---- g12: payload shape ----------------------------------------------------------------
def test_payloads_are_strings_and_small(ws, harnesses, monkeypatch):
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps,
                   rules={"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")},
                   symbols=("OAS/JPY", "XYM/JPY"),
                   book_overrides={"OAS/JPY": book("OAS/JPY"),
                                   "XYM/JPY": book("XYM/JPY",
                                                   ts=int(NOW * 1000) - 16_000)})
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))

    built = build_decisions(rig.deps, rig.state, make_ctx(rig))
    assert built.result is not None and len(built.result.buys) == 1
    rows = decision_rows(h.ledger)
    assert {row.payload["action"] for row in rows} == {"plan", "skip"}

    for row in rows:
        payload = row.payload
        assert all(isinstance(value, str) for value in payload.values())
        assert all(not isinstance(value, (dict, list)) for value in payload.values())
        assert len(json.dumps(payload).encode("utf-8")) < 16_384

    with h.ledger.read_cursor() as cur:
        kinds = [row[0] for row in cur.execute(
            "SELECT kind FROM events WHERE kind='live_decision'")]
    assert kinds and set(kinds) == {"live_decision"}


# ---- g13: imports and static order-call check ------------------------------------------
def test_import_leaves_no_network_modules_and_no_order_calls(tmp_path):
    code = textwrap.dedent(f"""
        import os, sys
        before = sorted(os.listdir({str(tmp_path)!r}))
        import docich.trading.live.decide
        bad = [m for m in ("ssl", "ccxt", "http.client", "urllib.request", "requests",
                           "socket") if m in sys.modules]
        assert not bad, bad
        exchanges = [m for m in sys.modules if m == "docich.trading.exchanges"
                     or m.startswith("docich.trading.exchanges.")]
        assert not exchanges, exchanges
        for name in ("docich.trading.worker", "docich.trading.slot_runtime",
                     "docich.trading.cli"):
            assert name not in sys.modules, name
        assert sorted(os.listdir({str(tmp_path)!r})) == before
        print("clean")
    """)
    out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True,
                         text=True, cwd=tmp_path,
                         env=dict(os.environ, PYTHONPATH=str(SRC)))
    assert out.stdout.strip() == "clean", out.stderr

    tree = ast.parse(Path(decide_module.__file__).read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in {"exit", "quit"}:
            bad.append(func.id)
        elif isinstance(func, ast.Attribute):
            if func.attr in {"exit", "_exit"}:
                bad.append(func.attr)
            if func.attr in {"plan", "submit", "cancel", "create_intent"}:
                bad.append("." + func.attr)
    assert bad == []


# ---- h1: the book age is measured from the fetch clock, not the cycle start --------------
def test_book_age_is_measured_at_the_fetch_clock(ws, harnesses, monkeypatch):
    """A book fetched 30 s after the cycle start is filtered by its age AT THE FETCH."""
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    sell = opportunity("OAS/JPY", "sell", oid="sell-1")
    both = LiveSignals((buy,), (sell,), (), {})

    real_fetch = rig.reader.fetch_order_book
    fetched: list[float] = []

    def fetch_and_advance(symbol, *, depth=20):
        value = real_fetch(symbol, depth=depth)
        h.clock.advance(30)
        fetched.append(float(rig.clock()))
        return value

    monkeypatch.setattr(rig.reader, "fetch_order_book", fetch_and_advance)
    real_size = decide_module.size_orders
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(1)
        raise AssertionError("a stale book must never reach size_orders")

    # T = NOW is the cycle start; the fetch happens 30 s later.  The (T+10) book is 20 s
    # old at the fetch, so both the entry and the exit must be skipped as stale_book.
    rig.reader.books["OAS/JPY"] = book(ts=int((NOW + 10) * 1000))
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: both)
    monkeypatch.setattr(decide_module, "size_orders", forbidden)
    ctx = make_ctx(rig)
    assert ctx.now == NOW
    built = build_decisions(rig.deps, CycleState(cycle_number=1), ctx)
    assert fetched == [NOW + 30]
    assert calls == []
    assert built.result is None
    assert built.signals.entries == () and built.signals.exits == ()
    rows = decision_rows(h.ledger)
    assert [(row.payload["side"], row.payload["reason"]) for row in rows] == [
        ("buy", "stale_book"), ("sell", "stale_book")]
    assert not any(row.payload["action"] == "plan" for row in rows)

    # The boundary is measured at the fetch too.  (T+16) is 14 s old at T+30: NOT stale.
    h.clock.advance(-30)
    rig.reader.books["OAS/JPY"] = book(ts=int((NOW + 16) * 1000))
    monkeypatch.setattr(decide_module, "size_orders", real_size)
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    before = len(decision_rows(h.ledger))
    fresh = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert fetched[-1] == NOW + 30
    assert fresh.result is not None and len(fresh.result.buys) == 1
    assert [row.payload["action"] for row in decision_rows(h.ledger)[before:]] == ["plan"]

    # Exactly 15 s old at the fetch (T+15 against the T+30 fetch clock): NOT stale.
    h.clock.advance(-30)
    rig.reader.books["OAS/JPY"] = book(ts=int((NOW + 15) * 1000))
    before = len(decision_rows(h.ledger))
    edge = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert fetched[-1] == NOW + 30
    assert edge.result is not None and len(edge.result.buys) == 1
    assert [row.payload["action"] for row in decision_rows(h.ledger)[before:]] == ["plan"]


# ---- h2: recording failures are counted, not just swallowed ------------------------------
def test_record_failures_are_counted(ws, harnesses, monkeypatch):
    """One plan and one skip are two writes; every swallowed failure is counted."""
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps,
                   rules={"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")},
                   symbols=("OAS/JPY", "XYM/JPY"),
                   book_overrides={"OAS/JPY": book("OAS/JPY"),
                                   "XYM/JPY": book("XYM/JPY",
                                                   ts=int(NOW * 1000) - 16_000)})
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))
    state = CycleState(cycle_number=1)

    real_record = h.ledger.record_live_event
    attempts: list[str] = []

    def record_down(lease, kind, payload, *, now):
        attempts.append(payload["action"])
        raise RuntimeError("record down")

    # A failing write is swallowed, but every attempted write is counted: one plan from
    # OAS/JPY and one stale_book skip from XYM/JPY make exactly two.
    monkeypatch.setattr(h.ledger, "record_live_event", record_down)
    failed = build_decisions(rig.deps, state, make_ctx(rig))
    assert failed.result is not None and len(failed.result.buys) == 1
    assert attempts == ["plan", "skip"]
    assert failed.record_failures == 2
    assert decision_rows(h.ledger) == []
    assert state.dedupe == {}

    # The same decisions with a working writer: both are recorded and nothing is counted.
    monkeypatch.setattr(h.ledger, "record_live_event", real_record)
    state.cycle_number += 1
    clean = build_decisions(rig.deps, state, make_ctx(rig))
    assert clean.record_failures == 0
    rows = decision_rows(h.ledger)
    assert [row.payload["action"] for row in rows] == ["plan", "skip"]
    assert len(state.dedupe) == 2

    # The clean run stored the keys: the next cycle attempts no write at all, so a reader
    # that fails every write still reports zero failures.
    attempts.clear()
    monkeypatch.setattr(h.ledger, "record_live_event", record_down)
    state.cycle_number += 1
    repeated = build_decisions(rig.deps, state, make_ctx(rig))
    assert repeated.record_failures == 0
    assert attempts == []
    assert len(decision_rows(h.ledger)) == 2


# ---- k1: the book loop keeps an entry-only symbol AT the budget -------------------------
def test_an_entry_only_symbol_is_still_fetched_at_exactly_the_budget(ws, harnesses,
                                                                    monkeypatch):
    """Exactly CYCLE_BUDGET_S is NOT over budget: the entry-only book is fetched and sized."""
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    # Fresh against the fetch clock (NOW+40), which is also the cycle-budget boundary.
    rig.reader.books["OAS/JPY"] = book(ts=int((NOW + 40) * 1000))

    ctx = make_ctx(rig)
    assert ctx.now == NOW
    h.clock.advance(40)
    assert rig.clock() - ctx.now == decide_module.CYCLE_BUDGET_S == 40.0

    at_budget = build_decisions(rig.deps, rig.state, ctx)

    # The entry-only symbol IS fetched and its buy IS planned at exactly the budget.
    assert rig.reader.book_calls == [("OAS/JPY", 20)]
    assert at_budget.result is not None
    assert len(at_budget.result.buys) == 1
    assert at_budget.result.buys[0].symbol == "OAS/JPY"
    assert at_budget.over_budget is False
    assert not any(row.payload["reason"] == "cycle_budget"
                   for row in decision_rows(h.ledger))

    # One millisecond later the same entry-only symbol is not fetched at all: cycle_budget.
    h.clock.advance(-40)
    assert rig.clock() == NOW
    rig.reader.book_calls.clear()
    late_ctx = make_ctx(rig)
    assert late_ctx.now == NOW
    h.clock.advance(40.001)
    assert rig.clock() - late_ctx.now > decide_module.CYCLE_BUDGET_S
    before = len(decision_rows(h.ledger))

    over = build_decisions(rig.deps, CycleState(cycle_number=1), late_ctx)

    assert rig.reader.book_calls == []
    assert over.result is None
    assert over.signals.entries == ()
    rows = decision_rows(h.ledger)
    assert len(rows) == before + 1
    assert rows[-1].payload["action"] == "skip"
    assert rows[-1].payload["reason"] == "cycle_budget"
    assert rows[-1].payload["symbol"] == "OAS/JPY"
    assert rows[-1].payload["side"] == "buy"


# ---- k2: buys survive a sizing call that ends exactly at the budget ---------------------
def test_buys_are_kept_at_exactly_the_budget_after_sizing(ws, harnesses, monkeypatch):
    """A clock that reaches CYCLE_BUDGET_S inside the real sizing call keeps the buys."""
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    real_size = decide_module.size_orders

    def run(offset: float, state: CycleState):
        calls: list[int] = []
        sized_buys: list[int] = []

        def wrapper(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                    **kwargs):
            out = real_size(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                            **kwargs)
            calls.append(1)
            sized_buys.append(len(out.buys))
            if len(calls) == 1:      # the real sizing call is now the only first pass
                h.clock.advance(offset)
            return out

        monkeypatch.setattr(decide_module, "size_orders", wrapper)
        ctx = make_ctx(rig)
        assert ctx.now == NOW and rig.clock() == NOW
        return build_decisions(rig.deps, state, ctx), calls, sized_buys

    # Exactly the budget after sizing: the planned buy is not dropped, over_budget is False.
    at_budget, calls, sized_buys = run(40.0, CycleState(cycle_number=1))
    assert len(calls) == 1
    assert sized_buys[-1] == 1
    assert rig.clock() - NOW == decide_module.CYCLE_BUDGET_S == 40.0
    assert at_budget.over_budget is False
    assert at_budget.result is not None and len(at_budget.result.buys) == 1
    assert at_budget.result.buys[0].symbol == "OAS/JPY"

    # One millisecond later the same real call plans the buy, the budget drops it, and the
    # buy-free re-run is call 2.
    h.clock.advance(-40)
    assert rig.clock() == NOW
    over, calls, sized_buys = run(40.001, CycleState(cycle_number=1))
    assert len(calls) == 2
    assert sized_buys == [1, 0]
    assert rig.clock() - NOW > decide_module.CYCLE_BUDGET_S
    assert over.over_budget is True
    assert over.result is not None and over.result.buys == ()
    payloads = [row.payload for row in decision_rows(h.ledger)]
    assert any(payload["action"] == "skip" and payload["reason"] == "cycle_budget"
               and payload["side"] == "buy" and payload["symbol"] == "OAS/JPY"
               for payload in payloads)


# ---- k3: the dedupe prune keeps the cutoff cycle, drops only what is below it -----------
def test_dedupe_prune_keeps_the_entry_at_exactly_the_cutoff(ws, harnesses, monkeypatch):
    """The prune cutoff is exclusive: value == cutoff survives, cutoff - 1 is deleted."""
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    monkeypatch.setattr(decide_module, "DEDUPE_MAX_ENTRIES", 2)

    state = rig.state
    state.cycle_number = 5000
    cutoff = state.cycle_number - decide_module.DEDUPE_KEEP_CYCLES
    keep_key = ("skip", "old-at-cutoff", "stale_book")
    drop_key = ("skip", "old-below-cutoff", "stale_book")
    state.dedupe[keep_key] = cutoff
    state.dedupe[drop_key] = cutoff - 1

    built = build_decisions(rig.deps, state, make_ctx(rig))

    assert built.result is not None and len(built.result.buys) == 1
    new_key = ("plan", built.result.buys[0].decision_key, "entry_signal")
    # The prune ran (three keys against a cap of two) and kept exactly the cutoff value.
    assert keep_key in state.dedupe
    assert state.dedupe[keep_key] == cutoff
    assert drop_key not in state.dedupe
    assert state.dedupe[new_key] == 5000
    assert len(state.dedupe) == 2


# ---- m1/m3 fixtures: the writer lease is per-layout, so a second Harness needs a second
# workspace; the alt fixtures mirror ``ws``/``harnesses`` without changing them.
@pytest.fixture
def ws_alt():
    """A second workspace: the writer lease is per-layout, so a second Harness needs one."""
    workspace = Workspace()
    yield workspace
    workspace.cleanup()


@pytest.fixture
def harnesses_alt(ws_alt):
    made = []

    def make(**kw):
        harness = Harness(ws_alt, **kw)
        made.append(harness)
        return harness

    yield make
    for harness in made:
        harness.close()


# ---- m1: a zero exchange minimum must not abort the dust mark ----------------------------
def test_dust_with_a_zero_exchange_minimum_is_marked_not_fatal(ws, ws_alt, harnesses,
                                                               harnesses_alt,
                                                               monkeypatch):
    """min_amount 0: the sizer's min_lot still reports the dust, and the mark must see it."""
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rules = {"OAS/JPY": rule(min_amount="0"), "XYM/JPY": rule("XYM/JPY")}
    h.mock.adjust_balance("OAS", "0.005")
    dust = fill_position(h, ps, amount="0.005", price="100", key="dust-oas")
    rig = make_rig(ws, h, ps=ps, rules=rules, symbols=("OAS/JPY", "XYM/JPY"))
    exit_opportunity = opportunity("OAS/JPY", "sell", oid="exit-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((), (exit_opportunity,), (), {}))

    # The exchange minimum is 0, but the sizer's min_lot is the 0.01 amount_step: the
    # position is residual inventory and the mark gets that min_lot, not the raw 0.
    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert built.result is not None
    assert built.result.sells == ()
    assert built.result.residual_position_ids == (dust.position_id,)
    assert views.open_position_rows(h.ledger) == []
    assert position_status(h.ledger, dust.position_id) == "residual_inventory"
    assert not any(str(skip.reason_code) == "residual_mark_failed"
                   for skip in built.result.skipped)

    # A ValueError from the ledger (not just LiveLedgerError) is a skip, never a cycle
    # abort: the remaining symbol is still sized and recorded.
    h2 = harnesses_alt(symbols=("OAS/JPY", "XYM/JPY"))
    ps2 = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h2, ps2)
    h2.mock.adjust_balance("OAS", "0.005")
    dust2 = fill_position(h2, ps2, amount="0.005", price="100", key="dust-oas-2")
    rig2 = make_rig(ws_alt, h2, ps=ps2, rules=rules, symbols=("OAS/JPY", "XYM/JPY"))
    entry = opportunity("XYM/JPY", "buy", oid="buy-xym")
    exit2 = opportunity("OAS/JPY", "sell", oid="exit-2")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((entry,), (exit2,), (), {}))

    def refuse_mark(*args, **kwargs):
        raise ValueError("min_amount must be positive")

    monkeypatch.setattr(h2.ledger, "mark_residual_inventory", refuse_mark)
    failed = build_decisions(rig2.deps, CycleState(cycle_number=1), make_ctx(rig2))

    assert failed.result is not None
    assert failed.result.residual_position_ids == (dust2.position_id,)
    assert len(failed.result.buys) == 1 and failed.result.buys[0].symbol == "XYM/JPY"
    assert position_status(h2.ledger, dust2.position_id) == "open"
    payloads = [row.payload for row in decision_rows(h2.ledger)]
    assert any(payload["action"] == "skip"
               and payload["reason"] == "residual_mark_failed"
               and payload["symbol"] == "OAS/JPY"
               and payload["side"] == "sell" for payload in payloads)
    assert any(payload["action"] == "plan"
               and payload["side"] == "buy"
               and payload["symbol"] == "XYM/JPY" for payload in payloads)


# ---- D2: the entry liquidity gate blocks buys, never exits ------------------------------
def test_wide_spread_drops_only_the_buy_and_keeps_the_exit(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    wide = book("OAS/JPY", bids=(("100", "1000"),), asks=(("101", "1000"),))
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()},
                   book_overrides={"OAS/JPY": wide})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    sell = opportunity("OAS/JPY", "sell", oid="sell-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (sell,), (), {}))

    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert built.signals.entries == ()
    assert built.signals.exits == (sell,)
    reasons = {(row.payload["side"], row.payload["reason"])
               for row in decision_rows(h.ledger) if row.payload["action"] == "skip"}
    assert ("buy", "spread_too_wide") in reasons


def test_illiquid_recent_bars_drop_the_buy(ws, harnesses, monkeypatch):
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(
                            (opportunity("OAS/JPY", "buy", oid="buy-1"),), (), (), {}))
    ctx = make_ctx(rig, frames={
        "OAS/JPY": MarketFrame(
            symbol="OAS/JPY", timeframe_seconds=300,
            timestamps=tuple(NOW + i for i in range(4)),
            closes=(D("100"),) * 4, volumes=(D("0"),) * 4,
        )
    })

    built = build_decisions(rig.deps, rig.state, ctx)

    assert built.signals.entries == ()
    reasons = [row.payload["reason"] for row in decision_rows(h.ledger)
               if row.payload["action"] == "skip"]
    assert "illiquid" in reasons


# ---- m2: a book can age while the later books are fetched serially -----------------------
def test_a_book_that_aged_while_other_books_were_fetched_is_dropped(ws, harnesses,
                                                                    monkeypatch):
    """The first check sees each fetch; the second check sees the clock at sizing time."""
    symbols = ("OAS/JPY", "XYM/JPY", "ZEC/JPY")
    h = harnesses(symbols=symbols)
    ps = policy_set_for(*symbols)
    store(h, ps)
    rules = {symbol: rule(symbol) for symbol in symbols}
    rig = make_rig(ws, h, ps=ps, rules=rules, symbols=symbols)
    rig.reader.fetch_book_workers = 1  # this scenario intentionally measures serial aging
    for symbol in symbols:
        rig.reader.books[symbol] = book(symbol, ts=int(NOW * 1000))
    real_fetch = rig.reader.fetch_order_book
    fetch_step = {"seconds": 10.0}

    def fetch_and_advance(symbol, *, depth=20):
        h.clock.advance(fetch_step["seconds"])
        return real_fetch(symbol, depth=depth)

    monkeypatch.setattr(rig.reader, "fetch_order_book", fetch_and_advance)

    # Two entries, +10 s per fetch: OAS is 10 s old at its own (fresh) check, then XYM is
    # 20 s old at its check.  By the time sizing would run the clock is NOW+20, so even the
    # first book (fresh when fetched) is now over 15 s old.
    first_entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
                     opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(first_entries, (), (), {}))
    first = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert rig.reader.book_calls == [("OAS/JPY", 20), ("XYM/JPY", 20)]
    assert rig.clock() == NOW + 20
    assert first.result is None
    assert first.signals.entries == ()
    assert [(row.payload["symbol"], row.payload["side"], row.payload["reason"])
            for row in decision_rows(h.ledger)] == [
        ("XYM/JPY", "buy", "stale_book"),   # stale at the first check
        ("OAS/JPY", "buy", "stale_book"),   # accepted at the first check, stale at sizing
    ]

    # Three entries, +6 s per fetch: ZEC is 18 s old at its own (first) check; at sizing
    # time the clock is NOW+18, so OAS (18 s) and XYM (18 s) are dropped by the second
    # check too.  Nothing may reach sizing.
    h.clock.advance(-20)
    assert rig.clock() == NOW
    fetch_step["seconds"] = 6.0
    rig.reader.book_calls.clear()
    three_entries = (opportunity("OAS/JPY", "buy", oid="buy-oas-3"),
                     opportunity("XYM/JPY", "buy", oid="buy-xym-3"),
                     opportunity("ZEC/JPY", "buy", oid="buy-zec-3"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(three_entries, (), (), {}))
    before = len(decision_rows(h.ledger))
    second = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))

    assert rig.reader.book_calls == [("OAS/JPY", 20), ("XYM/JPY", 20), ("ZEC/JPY", 20)]
    assert rig.clock() == NOW + 18
    assert second.result is None
    assert second.signals.entries == ()
    assert [(row.payload["symbol"], row.payload["side"], row.payload["reason"])
            for row in decision_rows(h.ledger)[before:]] == [
        ("ZEC/JPY", "buy", "stale_book"),   # stale at the first check
        ("OAS/JPY", "buy", "stale_book"),   # stale at the second check (18 > 15)
        ("XYM/JPY", "buy", "stale_book"),   # stale at the second check (18 > 15)
    ]

    # Two entries, +6 s per fetch: at sizing time both books are 12 s old (<= 15), so the
    # second check keeps them and both buys are planned.
    h.clock.advance(-18)
    assert rig.clock() == NOW
    rig.reader.book_calls.clear()
    fresh_entries = (opportunity("OAS/JPY", "buy", oid="buy-oas-fresh"),
                     opportunity("XYM/JPY", "buy", oid="buy-xym-fresh"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(fresh_entries, (), (), {}))
    before = len(decision_rows(h.ledger))
    third = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))

    assert rig.reader.book_calls == [("OAS/JPY", 20), ("XYM/JPY", 20)]
    assert rig.clock() == NOW + 12
    assert third.result is not None
    assert {plan.symbol for plan in third.result.buys} == {"OAS/JPY", "XYM/JPY"}
    new_rows = decision_rows(h.ledger)[before:]
    assert {row.payload["symbol"] for row in new_rows} == {"OAS/JPY", "XYM/JPY"}
    assert not any(row.payload["reason"] == "stale_book" for row in new_rows)


# ---- m3: the dropped buys must not keep their free_quote/headroom footprint --------------
def test_dropping_buys_for_the_budget_restores_the_leftovers(ws, ws_alt, harnesses,
                                                             harnesses_alt, monkeypatch):
    """The budget drop re-runs sizing without the buys, so the leftovers match a no-buy run."""
    # Case A: one entry, no exits.  Capital 10000, nothing deployed, free_quote 10000.
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    real_size = decide_module.size_orders
    calls: list[int] = []
    sized_entries: list[int] = []

    def wrapper(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg, **kwargs):
        out = real_size(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                        **kwargs)
        calls.append(1)
        sized_entries.append(len(signals_arg.entries))
        if len(calls) == 1:          # the real sizing call is now the only first pass
            h.clock.advance(41)
        return out

    monkeypatch.setattr(decide_module, "size_orders", wrapper)
    over = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert over.over_budget is True
    assert over.result is not None
    assert over.result.buys == () and over.result.sells == ()
    # The buy-free re-run is call 2: no entry reaches it, and the leftovers are the full
    # starting free quote / capital rather than the first result's after-buy numbers.
    assert len(calls) == 2
    assert sized_entries == [1, 0]
    assert over.result.free_quote_left == over.inputs.funds.free_quote == D("10000")
    assert over.result.headroom_left == D("10000")

    # Control: the same cycle with no buy opportunity at all (the exit has no position).
    h.clock.advance(-41)
    assert rig.clock() == NOW
    monkeypatch.setattr(decide_module, "size_orders", real_size)
    no_buy = LiveSignals((), (opportunity("OAS/JPY", "sell", oid="exit-no-position"),), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: no_buy)
    control = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert control.result is not None
    assert control.result.buys == () and control.result.sells == ()
    assert over.result.free_quote_left == control.result.free_quote_left
    assert over.result.headroom_left == control.result.headroom_left

    # Case B: a sell is kept (same symbol as the buy, as in g7(b), so there is one market
    # and one sizing first pass).  Its effect on free_quote_left/headroom_left must be the
    # same as a control run with the same sell and no buy.
    h2 = harnesses_alt(symbols=("XYM/JPY",))
    ps2 = policy_set_for("XYM/JPY")
    store(h2, ps2)
    h2.mock.adjust_balance("XYM", "10")
    fill_position(h2, ps2, symbol="XYM/JPY", amount="10", price="100", key="hold-xym")
    rig2 = make_rig(ws_alt, h2, ps=ps2, rules={"XYM/JPY": rule("XYM/JPY")},
                    symbols=("XYM/JPY",))
    buy2 = opportunity("XYM/JPY", "buy", oid="buy-2")
    sell2 = opportunity("XYM/JPY", "sell", oid="exit-2")
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy2,), (sell2,), (), {}))
    real_size2 = decide_module.size_orders
    calls2: list[int] = []
    sized_entries2: list[int] = []

    def wrapper2(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg, **kwargs):
        out = real_size2(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                         **kwargs)
        calls2.append(1)
        sized_entries2.append(len(signals_arg.entries))
        if len(calls2) == 1:
            h2.clock.advance(41)
        return out

    monkeypatch.setattr(decide_module, "size_orders", wrapper2)
    dropped = build_decisions(rig2.deps, rig2.state, make_ctx(rig2))

    assert dropped.over_budget is True
    assert dropped.result is not None
    assert dropped.result.buys == ()
    assert len(dropped.result.sells) == 1 and dropped.result.sells[0].symbol == "XYM/JPY"
    assert len(calls2) == 2
    assert sized_entries2 == [1, 0]

    h2.clock.advance(-41)
    assert rig2.clock() == NOW
    monkeypatch.setattr(decide_module, "size_orders", real_size2)
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((), (sell2,), (), {}))
    control2 = build_decisions(rig2.deps, CycleState(cycle_number=1), make_ctx(rig2))

    assert control2.result is not None
    assert control2.result.buys == () and len(control2.result.sells) == 1
    # Capital is the live JPY (10000; the fixture did not spend the mock's cash) plus the
    # position's 1000 cost = 11000, so the free quote is the exchange's 10000 and the sell
    # restores the 10000 headroom (11000 capital - 1000 deployed).
    assert dropped.result.free_quote_left == control2.result.free_quote_left == D("10000")
    assert dropped.result.headroom_left == control2.result.headroom_left == D("11000")


# ---- m4: the budget drop must not lose the skips the first sizing made -------------------
def test_budget_drop_keeps_the_skips_of_the_first_sizing(ws, harnesses, monkeypatch):
    """g7(b) with two entries: sizing skips one itself, and that skip must survive the drop.

    OAS/JPY already has an open buy intent, so the sizer skips its entry with
    ``open_buy_exists`` and plans the XYM/JPY buy.  The clock crosses the budget only at the
    real sizing call, so the planned buy becomes a ``cycle_budget``
    skip and sizing is re-run without any entries.  That re-run cannot know about
    ``open_buy_exists``: the first result's skips must be carried over, and the recorded
    rows must show both skips exactly once.
    """
    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    # The real input the sizer reads: an open buy on OAS/JPY is in open_buy_symbols.
    open_buy(h, ps, symbol="OAS/JPY", amount="1", price="100", key="held-open")
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY")},
                   symbols=("OAS/JPY", "XYM/JPY"))
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))

    real_size = decide_module.size_orders
    sized_entries: list[int] = []
    real_skips: list[tuple] = []
    real_buys: list[tuple[str, ...]] = []

    def wrapper(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg, **kwargs):
        out = real_size(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                        **kwargs)
        sized_entries.append(len(signals_arg.entries))
        if len(signals_arg.entries) == 2:   # the real call: both entries
            real_skips.append(out.skipped)
            real_buys.append(tuple(plan.symbol for plan in out.buys))
            h.clock.advance(41)             # the budget is crossed after sizing, not before
        return out

    monkeypatch.setattr(decide_module, "size_orders", wrapper)
    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    # The real call sees both entries and the budget re-run sees none.
    assert sized_entries == [2, 0]
    assert rig.clock() == NOW + 41
    # Hand-checked first sizing: OAS/JPY is skipped (open buy) and XYM/JPY buys 5 @ 100
    # (capital 10000, deployed 100, policy fraction 0.30, entry fraction 0.05 -> 500).
    assert real_buys == [("XYM/JPY",)]
    assert [(str(skip.opportunity_id), str(skip.reason_code), str(skip.side))
            for skip in real_skips[0]] == [("buy-oas", "open_buy_exists", "buy")]

    assert built.over_budget is True
    assert built.result is not None
    assert built.result.buys == () and built.result.sells == ()

    rows = decision_rows(h.ledger)
    assert [(row.payload["action"], row.payload["side"], row.payload["symbol"],
             row.payload["opportunity_id"], row.payload["reason"]) for row in rows] == [
        ("skip", "buy", "XYM/JPY", "buy-xym", "cycle_budget"),      # (b) the dropped plan
        ("skip", "buy", "OAS/JPY", "buy-oas", "open_buy_exists"),   # (a) the sizing skip
    ]
    # (c) one row per decision: nothing recorded twice, and the dropped buy is not a plan.
    assert len({(row.payload["action"], row.payload["side"], row.payload["opportunity_id"],
                 row.payload["reason"]) for row in rows}) == len(rows) == 2
    assert not any(row.payload["action"] == "plan" for row in rows)

    # The re-run sized no entries, so only the first result can report the OAS skip: this is
    # exactly that carried-over tuple, not something the re-run could have produced.
    assert built.result.skipped == real_skips[0]


# ---- n1: the book age is two-sided ------------------------------------------------------
def test_book_age_is_two_sided(ws, harnesses, monkeypatch):
    """Up to 10 s of clock skew (a book from the future) is legal; > 10 s and > 15 s old are not."""
    sampled_at = NOW
    ts = int(sampled_at * 1000)
    assert decide_module.BOOK_FUTURE_TOLERANCE_S == 10.0
    assert decide_module.book_age_problem(sampled_at, ts) is None
    assert decide_module.book_age_problem(sampled_at, ts + 10_000) is None
    assert decide_module.book_age_problem(sampled_at, ts + 10_001) == "book_from_future"
    assert decide_module.book_age_problem(sampled_at, ts - 15_000) is None
    assert decide_module.book_age_problem(sampled_at, ts - 15_001) == "stale_book"

    # Integration: a 10.001 s future book drops the entry AND the exit of its symbol.
    h = harnesses()
    ps = policy_set_for("OAS/JPY")
    store(h, ps)
    rig = make_rig(ws, h, ps=ps, rules={"OAS/JPY": rule()})
    buy = opportunity("OAS/JPY", "buy", oid="buy-1")
    sell = opportunity("OAS/JPY", "sell", oid="sell-1")
    both = LiveSignals((buy,), (sell,), (), {})
    monkeypatch.setattr(decide_module, "scan_live", lambda *a, **k: both)
    rig.reader.books["OAS/JPY"] = book(ts=int(NOW * 1000) + 10_001)
    built = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert built.result is None
    assert built.signals.entries == () and built.signals.exits == ()
    rows = decision_rows(h.ledger)
    assert [(row.payload["side"], row.payload["reason"]) for row in rows] == [
        ("buy", "book_from_future"), ("sell", "book_from_future")]
    assert not any(row.payload["action"] == "plan" for row in rows)

    # Exactly 15 s old is still fresh (the boundary is exclusive).
    rig.reader.books["OAS/JPY"] = book(ts=int(NOW * 1000) - 15_000)
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals((buy,), (), (), {}))
    before = len(decision_rows(h.ledger))
    edge = build_decisions(rig.deps, CycleState(cycle_number=1), make_ctx(rig))
    assert edge.result is not None and len(edge.result.buys) == 1
    assert [row.payload["action"] for row in decision_rows(h.ledger)[before:]] == ["plan"]


# ---- n2: the decision set exposes the final markets -------------------------------------
def test_decision_set_exposes_the_final_markets(ws, harnesses, monkeypatch):
    """The LAST field is the very markets mapping the real sizing call received."""
    import dataclasses

    h = harnesses(symbols=("OAS/JPY", "XYM/JPY"))
    ps = policy_set_for("OAS/JPY", "XYM/JPY")
    store(h, ps)
    rules = {"OAS/JPY": rule(), "XYM/JPY": rule("XYM/JPY", tick="0")}
    rig = make_rig(ws, h, ps=ps, rules=rules, symbols=("OAS/JPY", "XYM/JPY"))
    entries = (opportunity("OAS/JPY", "buy", oid="buy-oas"),
               opportunity("XYM/JPY", "buy", oid="buy-xym"))
    monkeypatch.setattr(decide_module, "scan_live",
                        lambda *a, **k: LiveSignals(entries, (), (), {}))
    seen: list[dict] = []
    real_size = decide_module.size_orders

    def wrapper(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg, **kwargs):
        seen.append(dict(markets_arg))
        return real_size(signals_arg, policy_set_arg, markets_arg, held_arg, funds_arg,
                         **kwargs)

    monkeypatch.setattr(decide_module, "size_orders", wrapper)
    built = build_decisions(rig.deps, rig.state, make_ctx(rig))

    assert [field.name for field in dataclasses.fields(type(built))][-1] == "markets"
    assert built.result is not None
    assert [plan.symbol for plan in built.result.buys] == ["OAS/JPY"]
    # XYM/JPY was dropped by the bad-market pre-filter, so the final map is OAS/JPY only.
    assert list(built.markets) == ["OAS/JPY"]
    assert built.markets == seen[-1]
    assert built.markets["OAS/JPY"].book is rig.reader.books["OAS/JPY"]
    assert built.markets["OAS/JPY"].last_close == D("100")
