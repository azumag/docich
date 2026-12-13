"""The owner's LIVE buy-execution switch (``<live root>/owner/execution.json``)."""
from __future__ import annotations

import json
from decimal import Decimal as D
from dataclasses import replace

import pytest

from docich.trading.live import execution
from docich.trading.live.cycle import CycleState, run_cycle
from docich.trading.live.execution import Execution, read_execution
from docich.trading.live.paths import live_layout
from docich.trading.live.ttl import cancel_expired

from test_trading_live_support import Harness, Workspace, block_network
import test_trading_live_act as act_tests
import test_trading_live_decide as decide_tests
import test_trading_live_ttl as ttl_tests


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    block_network(monkeypatch)


def write_owner(state_dir, payload) -> None:
    owner = live_layout(state_dir).owner_dir
    owner.mkdir(parents=True, exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (owner / execution.FILENAME).write_text(text, encoding="utf-8")


def test_no_file_keeps_taker_buys_with_the_cost_check(tmp_path):
    got = read_execution(tmp_path)
    assert got == Execution(buy="taker", edge_filter=True, invalid=False)
    settings = got.sizing_settings()
    assert settings.buy_execution == "taker" and settings.edge_filter is True
    assert got.buy_ttl_s() is None
    assert read_execution(None) == Execution()


def test_the_owner_can_choose_maker_buys_or_turn_the_cost_check_off(tmp_path):
    write_owner(tmp_path, {"buy": "maker"})
    got = read_execution(tmp_path)
    assert got.buy == "maker" and got.edge_filter is True and not got.invalid
    assert got.sizing_settings().buy_execution == "maker"
    assert got.buy_ttl_s() == 600
    write_owner(tmp_path, {"buy": "taker", "edge_filter": False})
    assert read_execution(tmp_path) == Execution(buy="taker", edge_filter=False)


@pytest.mark.parametrize("payload", [
    "{not json", [], {"buy": "post_only"}, {"edge_filter": "no"}, {"buy": "maker", "extra": 1},
])
def test_a_broken_file_falls_back_to_the_defaults(tmp_path, payload):
    write_owner(tmp_path, payload)
    assert read_execution(tmp_path) == Execution(invalid=True)


def test_maker_buys_get_the_long_ttl_and_the_cycle_reads_it(tmp_path):
    ws = Workspace()
    h = Harness(ws)
    try:
        rig = act_tests.make_rig(ws, h, ps=h.ps, rules={"OAS/JPY": decide_tests.rule()},
                                 decide=ttl_tests.noop_decide)
        rig.state = CycleState()
        intent = ttl_tests.resting_buy(h, key="b1")
        h.clock.advance(46)
        # With buy_ttl_s the 46 s old buy keeps resting; without it, it would be canceled.
        report = cancel_expired(rig.deps, rig.state, h.clock.seconds(), buy_ttl_s=600)
        assert report.canceled == ()
        assert h.ledger.get_intent(intent.intent_id).state == "ACKED"

        # The cycle passes the owner's choice: maker -> still resting at 46 s ...
        write_owner(tmp_path, {"buy": "maker"})
        deps = replace(rig.deps, state_dir=tmp_path)
        run_cycle(deps, rig.state)
        assert h.ledger.get_intent(intent.intent_id).state == "ACKED"
        # ... and canceled once it is older than 600 s.
        h.clock.advance(560)
        run_cycle(deps, rig.state)
        assert h.ledger.get_intent(intent.intent_id).state == "CANCELED"
    finally:
        h.close()
        ws.cleanup()


def _built(tmp_path, monkeypatch, *, owner=None, bids=(("99.9", "1000"),), asks=(("100", "1000"),)):
    import test_trading_live_signals as signals_tests
    from docich.trading.live.decide import build_decisions
    ws = Workspace()
    h = Harness(ws)
    try:
        ps = decide_tests.policy_set_for("OAS/JPY")
        decide_tests.store(h, ps)
        rig = decide_tests.make_rig(ws, h, ps=ps, rules={"OAS/JPY": decide_tests.rule(tick="0.1")},
                                    book_overrides={"OAS/JPY": decide_tests.book(bids=bids, asks=asks)})
        if owner is not None:
            write_owner(tmp_path, owner)
        rig.deps = replace(rig.deps, state_dir=tmp_path)
        monkeypatch.setattr(signals_tests, "NOW", decide_tests.NOW)
        ctx = decide_tests.make_ctx(rig, frames={
            "OAS/JPY": signals_tests.frame("OAS/JPY", [100, 100, 100, 100, 100, 100, 100,
                                                       110, 105, 100])})
        return build_decisions(rig.deps, rig.state, ctx)
    finally:
        h.close()
        ws.cleanup()


def test_the_live_cycle_places_maker_buys_at_the_bid_when_the_owner_chose_it(tmp_path, monkeypatch):
    taker = _built(tmp_path / "a", monkeypatch)
    (plan,) = taker.result.buys
    assert plan.price == 100 and plan.notes == ()
    maker = _built(tmp_path / "b", monkeypatch, owner={"buy": "maker"})
    (plan,) = maker.result.buys
    assert plan.price == D("99.9") and plan.notes == ("maker",) and plan.ttl_s == 600


def test_the_live_cycle_checks_the_cost_by_default(tmp_path, monkeypatch):
    # The test policy has no take-profit, so the fixed 40 bps cap applies:
    # fees 2 x 10 bps (the test rule's 0.1%) + a 30 bps spread = 50 bps -> refused.
    wide = dict(bids=(("99.7", "1000"),), asks=(("100", "1000"),))
    refused = _built(tmp_path / "a", monkeypatch, **wide)
    assert refused.result.buys == ()
    assert [skip.reason_code for skip in refused.result.skipped] == ["cost_too_high"]
    # The owner can turn the check off; a maker buy costs only the exit fee and passes.
    off = _built(tmp_path / "b", monkeypatch, owner={"edge_filter": False}, **wide)
    assert len(off.result.buys) == 1
    maker = _built(tmp_path / "c", monkeypatch, owner={"buy": "maker"}, **wide)
    assert len(maker.result.buys) == 1
