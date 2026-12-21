"""PAPER-only intake of researched strategies (``docich.trading.paper_intake``)."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from docich.trading import paper_intake as intake
from docich.trading.strategy_lab import load_pending_experiment, load_strategy_experiment
from docich.trading.symbol_slots import read_slot_layout, slot_dir

import test_paper_improve_slots as slot_tests

NOW = slot_tests.NOW


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    from docich.trading.strategy_runtime import set_active_experiment
    set_active_experiment(None)
    yield
    set_active_experiment(None)


def spec(symbol="AAA/JPY", **rules):
    return {"schema": 1, "symbol": symbol, "experiment": slot_tests._rules(**rules),
            "research": {"source": "daily research 2026-12-11", "summary": "momentum after a dip"}}


def fake_backtest(decision="accepted", calls=None):
    def run(root, candidate, symbols, *, scope, now):
        if calls is not None:
            calls.append((candidate.experiment_id, tuple(symbols), scope))
        return SimpleNamespace(decision=decision, reason_code=None if decision == "accepted" else "G1")
    return run


def log(target):
    return [json.loads(line) for line in (target / intake.LOG_FILENAME).read_text().splitlines()]


def test_an_accepted_candidate_goes_into_its_symbol_slot_after_the_backtest(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    calls = []
    out = intake.submit(target, spec(), now=NOW, backtest=fake_backtest(calls=calls))
    assert out.status == "accepted" and out.staged == "activated"
    assert out.experiment_id == "aaa_270115"
    assert calls == [("aaa_270115", ("AAA/JPY",), "symbol")]
    assert "AAA/JPY" in read_slot_layout(target).dedicated
    assert load_strategy_experiment(slot_dir(target, "AAA/JPY")).experiment_id == "aaa_270115"
    assert load_strategy_experiment(target).experiment_id == "active"    # common untouched
    (entry,) = log(target)
    assert entry["status"] == "accepted" and entry["research"]["source"].startswith("daily")
    assert entry["backtest"] == {"decision": "accepted", "reason_code": None}
    assert oct(os.stat(target / intake.LOG_FILENAME).st_mode & 0o777) == "0o600"


@pytest.mark.parametrize("decision", ["rejected", "unavailable", "timeout"])
def test_only_an_accepted_backtest_lets_a_candidate_in(tmp_path, decision):
    _g, target = slot_tests._environment(tmp_path)
    out = intake.submit(target, spec(), now=NOW, backtest=fake_backtest(decision))
    assert out.status == "rejected" and out.reason == f"backtest_{decision}"
    assert "AAA/JPY" not in read_slot_layout(target).dedicated
    assert log(target)[0]["reason"] == f"backtest_{decision}"


def test_shape_and_cost_rules_are_checked_before_any_backtest(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    calls = []
    bad = [
        ({**spec(), "extra": 1}, "spec_invalid:shape"),
        ({**spec(), "schema": 2}, "spec_invalid:shape"),
        (spec(symbol="aaa"), "spec_invalid:symbol"),
        ({**spec(), "research": {"source": ""}}, "spec_invalid:research.source"),
        ({**spec(), "experiment": {**spec()["experiment"], "experiment_id": "mine"}},
         "spec_invalid:experiment"),
        (spec(symbol="ZZZ/JPY"), "symbol_not_traded"),
        (None, "spec_invalid:shape"),
    ]
    for data, reason in bad:
        out = intake.submit(target, data, now=NOW, backtest=fake_backtest(calls=calls))
        assert (out.status, out.reason) == ("rejected", reason)
    low_tp = spec()
    low_tp["experiment"]["exit_rules"][1]["conditions"][0]["threshold"] = 50
    out = intake.submit(target, low_tp, now=NOW, backtest=fake_backtest(calls=calls))
    assert out.reason == "edge_below_cost:take_profit"
    assert calls == []
    assert all("backtest" not in entry for entry in log(target))


def test_a_missing_time_stop_is_added(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    out = intake.submit(target, spec(time_stop=False), now=NOW, backtest=fake_backtest())
    assert out.status == "accepted"
    exits = load_strategy_experiment(slot_dir(target, "AAA/JPY")).exit_rules
    assert any(rule.rule_id == "exit-timecap" for rule in exits)


def test_a_slot_with_a_queued_candidate_refuses_another(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    slot_tests._fill(target, "held", "buy", 100, symbol="BBB/JPY", at=NOW - 300)
    first = intake.submit(target, spec("BBB/JPY"), now=NOW, backtest=fake_backtest())
    assert first.staged == "queued"
    assert load_pending_experiment(slot_dir(target, "BBB/JPY")).experiment_id == "bbb_270115"
    second = intake.submit(target, spec("BBB/JPY"), now=NOW + 60, backtest=fake_backtest())
    assert second.reason == "pending_exists"


def test_backtests_are_capped_per_day(tmp_path, monkeypatch):
    _g, target = slot_tests._environment(tmp_path)
    monkeypatch.setattr(intake, "MAX_BACKTESTS_PER_DAY", 2)
    reasons = [intake.submit(target, spec(), now=NOW + i, backtest=fake_backtest("rejected")).reason
               for i in range(3)]
    assert reasons == ["backtest_rejected", "backtest_rejected", "daily_limit"]
    later = intake.submit(target, spec(), now=NOW + intake.DAY_S + 5, backtest=fake_backtest())
    assert later.status == "accepted"
    assert intake.status(target, now=NOW + intake.DAY_S + 5)["backtests_last_24h"] == 1


def test_dry_run_validates_without_backtest_slot_or_log(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    out = intake.submit(target, spec(), dry_run=True, now=NOW, backtest=fake_backtest("rejected"))
    assert out.status == "dry-run" and out.experiment_id == "aaa_270115"
    assert "AAA/JPY" not in read_slot_layout(target).dedicated
    assert not (target / intake.LOG_FILENAME).exists()


def test_cli_submits_a_file(tmp_path, capsys):
    _g, target = slot_tests._environment(tmp_path)
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(spec()), encoding="utf-8")
    assert intake.main(["--trading-dir", str(target), "submit", str(path), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "dry-run"
    path.write_text("{", encoding="utf-8")
    assert intake.main(["--trading-dir", str(target), "submit", str(path)]) == 1
    assert intake.main(["--trading-dir", str(target), "status"]) == 0


def test_intake_accepts_an_inclusive_between_condition(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    data = spec()
    data["experiment"]["entry_rules"][0]["conditions"] = [
        {"feature": "volatility_bps", "lookback": 12, "op": "between",
         "threshold": 20, "threshold_upper": 100},
    ]
    out = intake.submit(target, data, now=NOW, backtest=fake_backtest())
    assert out.status == "accepted"
    condition = load_strategy_experiment(slot_dir(target, "AAA/JPY")).entry_rules[0].conditions[0]
    assert condition.op == "between"
    assert str(condition.threshold_upper) == "100"


@pytest.mark.parametrize("lower, upper, reason", [
    (20, 60, "edge_below_cost:take_profit"),
    (-120, -50, "edge_below_cost:stop_loss"),
    (-100, 150, "edge_below_cost:pnl_range_crosses_zero"),
])
def test_intake_rejects_cost_losing_between_exit_ranges(tmp_path, lower, upper, reason):
    _g, target = slot_tests._environment(tmp_path)
    data = spec()
    if lower >= 0:
        target_rule = data["experiment"]["exit_rules"][1]
    elif upper <= 0:
        target_rule = data["experiment"]["exit_rules"][0]
    else:
        target_rule = data["experiment"]["exit_rules"][1]
    target_rule["conditions"][0] = {
        "feature": "pnl_bps", "op": "between", "threshold": lower, "threshold_upper": upper,
    }
    calls = []
    out = intake.submit(target, data, now=NOW, backtest=fake_backtest(calls=calls))
    assert (out.status, out.reason) == ("rejected", reason)
    assert calls == []


def test_intake_accepts_valid_between_profit_and_stop_ranges(tmp_path):
    _g, target = slot_tests._environment(tmp_path)
    data = spec()
    data["experiment"]["exit_rules"][0]["conditions"][0] = {
        "feature": "pnl_bps", "op": "between", "threshold": -150, "threshold_upper": -100,
    }
    data["experiment"]["exit_rules"][1]["conditions"][0] = {
        "feature": "pnl_bps", "op": "between", "threshold": 100, "threshold_upper": 150,
    }
    out = intake.submit(target, data, now=NOW, backtest=fake_backtest())
    assert out.status == "accepted"
    exits = load_strategy_experiment(slot_dir(target, "AAA/JPY")).exit_rules
    assert any(cond.op == "between" and cond.threshold_upper is not None
               for rule in exits for cond in rule.conditions)
