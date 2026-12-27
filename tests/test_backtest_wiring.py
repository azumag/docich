"""M3 PR4 wiring: private persistence plus record-only/enforced gate behavior."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.trading import backtest_store  # noqa: E402
from docich.trading import paper_improve_slots as slots  # noqa: E402
from docich.trading.backtest import BacktestResult, BacktestTrade, GateDetail, summarize_trades  # noqa: E402
from docich.trading.ledger import PaperLedger  # noqa: E402
from docich.trading.paper_improve import run_paper_improve  # noqa: E402
from docich.trading.strategy_lab import (  # noqa: E402
    experiment_from_mapping, experiment_to_payload, load_pending_experiment, save_strategy_experiment,
)
from docich.trading.strategy_runtime import set_active_experiment  # noqa: E402
from docich.trading.status import build_public_status  # noqa: E402
from docich.trading.symbol_slots import SLOTS_DIRNAME  # noqa: E402

D = Decimal
NOW = 1_800_000_000.0
UNIVERSE = ["AAA/JPY", "BBB/JPY"]


@pytest.fixture(autouse=True)
def reset_active_experiment():
    set_active_experiment(None)
    yield
    set_active_experiment(None)


def _rules():
    return {
        "name": "配線 fixture",
        "thesis": "費用を超える値幅を確認する fixture",
        "entry_rules": [{
            "rule_id": "entry", "combine": "all", "max_notional_fraction": "0.10",
            "conditions": [{"feature": "return_bps", "lookback": 3, "op": ">=", "threshold": 100}],
        }],
        "exit_rules": [
            {"rule_id": "exit-loss", "combine": "all",
             "conditions": [{"feature": "pnl_bps", "op": "<=", "threshold": -80}]},
            {"rule_id": "exit-take", "combine": "all",
             "conditions": [{"feature": "pnl_bps", "op": ">=", "threshold": 150}]},
            {"rule_id": "exit-time", "combine": "all",
             "conditions": [{"feature": "hold_minutes", "op": ">=", "threshold": 60}]},
        ],
    }


def _spec(experiment_id="active"):
    return experiment_from_mapping({"experiment_id": experiment_id, **_rules()})


def _environment(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    cfg = root / "docich.toml"
    cfg.write_text(
        '[paths]\nstate_dir = "run"\n'
        '[trading]\npaper_worker_enabled = true\ninterval_s = 60\npaper_capital_jpy = 10000\n',
        encoding="utf-8",
    )
    g = config.load_global(root, config_path=cfg)
    target = g.state_dir / "trading"
    target.mkdir(parents=True)
    (target / "status.json").write_text(json.dumps({
        "worker_state": "paper_worker_idle", "capital_reference": "10000",
        "deployed_reference": "0", "open_positions": {}, "recent_fills": [],
        "skipped_reason_codes": [], "signal_summary": {"candidate_count": 0},
        "eligible_symbols": list(UNIVERSE),
    }), encoding="utf-8")
    (target / "market_cache.json").write_text(json.dumps({"schema_version": 1, "symbols": {
        symbol: {"history": [
            {"timestamp": NOW - (40 - index) * 300, "close": "100"} for index in range(40)
        ]}
        for symbol in UNIVERSE
    }}), encoding="utf-8")
    PaperLedger(target / "paper.sqlite3").close()
    save_strategy_experiment(target, _spec(), activated_at=NOW - 4 * 3600)
    return g, target


def _trade(symbol: str, net: object, day: str) -> BacktestTrade:
    net_d = D(str(net))
    return BacktestTrade(
        symbol=symbol,
        cost_model="v4",
        entry_rule_id="entry",
        exit_rule_id="exit",
        entry_at=1.0,
        exit_at=2.0,
        entry_reference_price=D("100"),
        exit_reference_price=D("101"),
        entry_price=D("100"),
        exit_price=D("101"),
        gross_bps=net_d,
        cost_bps=D("0"),
        net_bps=net_d,
        forced_close=False,
        settle_date=day,
    )


def _stats(symbol: str, *, trades: int, days: int, net: object):
    rows = [
        _trade(symbol, net, f"2026-01-{(index % days) + 1:02d}")
        for index in range(trades)
    ]
    return summarize_trades(rows)


def _result(
    decision: str,
    reason: str | None,
    *,
    experiment_id: str = "candidate",
    scope: str = "common",
    symbols=("AAA/JPY",),
) -> BacktestResult:
    if decision in {"unavailable", "timeout"}:
        is_stats = oos_stats = stress = None
        gates = ()
    else:
        symbol = symbols[0]
        is_stats = _stats(symbol, trades=30, days=10, net="20")
        oos_stats = _stats(symbol, trades=5, days=2, net="1")
        stress = _stats(symbol, trades=30, days=10, net="0")
        gates = tuple(
            GateDetail(
                gate,
                reason != f"backtest_reject:{gate}",
                f"backtest_reject:{gate}" if reason == f"backtest_reject:{gate}" else None,
            )
            for gate in ("G1", "G2", "G3", "G4", "G5", "G6")
        )
    passed = decision in {"accepted", "unavailable", "timeout"}
    return BacktestResult(
        experiment_id=experiment_id,
        scope=scope,
        symbols=tuple(symbols),
        decision=decision,
        reason_code=reason,
        gate_allows_candidate=passed,
        cost_model="v4",
        is_stats=is_stats,
        oos_stats=oos_stats,
        spread_2x_stats=stress,
        comparison_v3_stats=None,
        bootstrap_lower_bound_bps=D("1") if is_stats else None,
        bootstrap_iterations=10 if is_stats else 0,
        best_day_removed_mean_bps=D("1") if is_stats else None,
        profit_concentration=None,
        is_days=60 if is_stats else 0,
        oos_days=14 if oos_stats else 0,
        is_range=("2026-09-01", "2026-10-30") if is_stats else None,
        oos_range=("2026-10-31", "2026-11-13") if oos_stats else None,
        spread_bps={symbol: D("20") for symbol in symbols},
        spread_sources={symbol: "fixed_fallback" for symbol in symbols},
        gates=gates,
        trades=(),
        is_trades=(),
        oos_trades=(),
        oos_reason_code=None if decision == "accepted" else "oos_insufficient",
    )


def _fake_backtest(result: BacktestResult):
    def call(_trading_dir, spec, symbols, *, scope, now=None, timeout_s=None):
        return result
    return call


def _fake_engine(result: BacktestResult):
    def call(spec, bars_by_symbol, **kwargs):
        return result
    return call


def _common_llm(answer_id="candidate", capture=None):
    def call(prompt):
        if capture is not None:
            capture.append(prompt)
        return json.dumps({"strategy_experiment": experiment_to_payload(_spec(answer_id))})
    return call


def _slot_answer(symbols=UNIVERSE):
    return json.dumps({"symbol_experiments": {symbol: _rules() for symbol in symbols}})


def test_common_default_records_unavailable_but_still_stages_candidate(tmp_path):
    g, target = _environment(tmp_path)
    result = run_paper_improve(
        g, trading_dir=target, agents="fixture", llm=_common_llm(), now=NOW,
    )
    assert result["status"] == "improved"
    assert result["backtest"] == {"decision": "unavailable", "reason_code": "backtest_unavailable"}
    assert load_pending_experiment(target) is not None
    rows = json.loads((target / backtest_store.RESULTS_FILENAME).read_text(encoding="utf-8"))["entries"]
    assert len(rows) == 1
    assert rows[0]["decision"] == "unavailable"
    assert rows[0]["reason_code"] == "backtest_unavailable"
    assert rows[0]["scope"] == "common"
    assert (target / backtest_store.RESULTS_FILENAME).stat().st_mode & 0o777 == 0o600


def test_common_enforced_rejection_stops_before_stage(tmp_path, monkeypatch):
    g, target = _environment(tmp_path)
    rejected = _result("rejected", "backtest_reject:G2", scope="common", symbols=UNIVERSE)
    monkeypatch.setattr(backtest_store, "BACKTEST_GATE_ENFORCE", True)
    monkeypatch.setattr(backtest_store, "run_backtest", _fake_engine(rejected))
    result = run_paper_improve(
        g, trading_dir=target, agents="fixture", llm=_common_llm(), now=NOW,
    )
    assert result["status"] == "rejected"
    assert result["reason_code"] == "backtest_reject:G2"
    assert load_pending_experiment(target) is None
    rows = json.loads((target / backtest_store.RESULTS_FILENAME).read_text(encoding="utf-8"))["entries"]
    assert rows[0]["decision"] == "rejected"
    assert rows[0]["reason_code"] == "backtest_reject:G2"


def test_common_disable_switch_records_but_does_not_enforce(tmp_path, monkeypatch):
    g, target = _environment(tmp_path)
    (target / backtest_store.GATE_DISABLED_FILENAME).write_text("", encoding="utf-8")
    rejected = _result("rejected", "backtest_reject:G3", scope="common", symbols=UNIVERSE)
    monkeypatch.setattr(backtest_store, "BACKTEST_GATE_ENFORCE", True)
    monkeypatch.setattr(backtest_store, "run_backtest", _fake_engine(rejected))
    result = run_paper_improve(
        g, trading_dir=target, agents="fixture", llm=_common_llm(), now=NOW,
    )
    assert result["status"] == "improved"
    assert load_pending_experiment(target) is not None
    rows = json.loads((target / backtest_store.RESULTS_FILENAME).read_text(encoding="utf-8"))["entries"]
    assert rows[0]["decision"] == "rejected"


@pytest.mark.parametrize("decision,reason", [
    ("unavailable", "backtest_unavailable"),
    ("timeout", "backtest_timeout"),
])
def test_common_unavailable_and_timeout_are_fail_open_even_when_enforced(tmp_path, monkeypatch, decision, reason):
    g, target = _environment(tmp_path)
    unavailable = _result(decision, reason, scope="common", symbols=UNIVERSE)
    monkeypatch.setattr(backtest_store, "BACKTEST_GATE_ENFORCE", True)
    monkeypatch.setattr(backtest_store, "run_candidate_backtest", _fake_backtest(unavailable))
    result = run_paper_improve(
        g, trading_dir=target, agents="fixture", llm=_common_llm(), now=NOW,
    )
    assert result["status"] == "improved"
    assert result["backtest"]["reason_code"] == reason
    assert load_pending_experiment(target) is not None


def test_common_prompt_receives_only_allowlisted_rounded_backtest_facts(tmp_path):
    g, target = _environment(tmp_path)
    stored = _result("rejected", "backtest_reject:G2", experiment_id="old", scope="common", symbols=UNIVERSE)
    backtest_store.record_backtest_result(target, stored, _spec("old"), executed_at=NOW - 60)
    prompts = []
    result = run_paper_improve(
        g, trading_dir=target, agents="fixture", llm=_common_llm(capture=prompts), now=NOW,
    )
    assert result["status"] == "improved"
    assert prompts
    assert "バックテスト結果は過去の IS 期間の丸めた要約。OOS の数値は示していない。" in prompts[0]
    facts_json = prompts[0].split("facts=", 1)[1].split("\n\nround_trips", 1)[0]
    facts = json.loads(facts_json)
    entries = facts["backtest"]["entries"]
    assert len(entries) == 1
    assert entries[0]["experiment_id"] == "old"
    assert entries[0]["rounded"]["net_mean_bps"] == 20
    assert set(entries[0]) <= {
        "experiment_id", "symbol", "scope", "decision", "reason_code", "is_days", "rounded", "oos",
    }
    assert set(entries[0]["oos"]) == {"decision", "reason_code"}
    serialized = json.dumps(entries[0])
    assert "internal" not in serialized
    assert "is_stats" not in serialized
    assert "trades" not in entries[0]["oos"]


def test_slot_default_records_unavailable_but_still_stages_candidate(tmp_path):
    g, target = _environment(tmp_path)
    summary = slots.run_slot_improve(
        g, trading_dir=target, agents="fixture", llm=lambda _prompt: _slot_answer(), now=NOW,
    )
    assert summary["status"] == "improved"
    assert summary["results"] == {"AAA/JPY": "activated", "BBB/JPY": "activated"}
    rows = json.loads((target / backtest_store.RESULTS_FILENAME).read_text(encoding="utf-8"))["entries"]
    assert len(rows) == 2
    assert {row["symbol"] for row in rows} == set(UNIVERSE)
    assert all(row["decision"] == "unavailable" for row in rows)


def test_slot_enforced_rejection_marks_candidate_rejected_without_slot(tmp_path, monkeypatch):
    g, target = _environment(tmp_path)

    def fake_engine(spec, bars_by_symbol, **kwargs):
        symbols = tuple(sorted(bars_by_symbol))
        return _result(
            "rejected", "backtest_reject:G4", experiment_id=spec.experiment_id,
            scope="symbol", symbols=symbols,
        )

    monkeypatch.setattr(backtest_store, "BACKTEST_GATE_ENFORCE", True)
    monkeypatch.setattr(backtest_store, "run_backtest", fake_engine)
    summary = slots.run_slot_improve(
        g, trading_dir=target, agents="fixture", llm=lambda _prompt: _slot_answer(), now=NOW,
    )
    assert summary["results"] == {"AAA/JPY": "backtest_reject:G4", "BBB/JPY": "backtest_reject:G4"}
    assert not (target / SLOTS_DIRNAME).exists()
    rows = json.loads((target / backtest_store.RESULTS_FILENAME).read_text(encoding="utf-8"))["entries"]
    assert len(rows) == 2
    assert {row["reason_code"] for row in rows} == {"backtest_reject:G4"}


@pytest.mark.parametrize("disabled,decision,reason", [
    (False, "unavailable", "backtest_unavailable"),
    (False, "timeout", "backtest_timeout"),
    (True, "rejected", "backtest_reject:G5"),
])
def test_slot_disabled_switch_and_fail_open_decisions_do_not_stop_stage(
    tmp_path, monkeypatch, disabled, decision, reason,
):
    g, target = _environment(tmp_path)
    if disabled:
        (target / backtest_store.GATE_DISABLED_FILENAME).write_text("", encoding="utf-8")

    def fake(_trading_dir, spec, symbols, *, scope, now=None, timeout_s=None):
        return _result(decision, reason, experiment_id=spec.experiment_id, scope="symbol", symbols=symbols)

    monkeypatch.setattr(backtest_store, "BACKTEST_GATE_ENFORCE", True)
    monkeypatch.setattr(backtest_store, "run_candidate_backtest", fake)
    summary = slots.run_slot_improve(
        g, trading_dir=target, agents="fixture", llm=lambda _prompt: _slot_answer(), now=NOW,
    )
    assert summary["results"] == {"AAA/JPY": "activated", "BBB/JPY": "activated"}


def test_symbol_facts_contain_only_that_symbols_allowlisted_backtest_entries(tmp_path):
    _g, target = _environment(tmp_path)
    spec = _spec("old-aaa")
    aaa = _result("rejected", "backtest_reject:G2", experiment_id="old-aaa", scope="symbol", symbols=("AAA/JPY",))
    bbb = _result("rejected", "backtest_reject:G3", experiment_id="old-bbb", scope="symbol", symbols=("BBB/JPY",))
    backtest_store.record_backtest_result(target, aaa, spec, symbol="AAA/JPY", executed_at=NOW - 30)
    backtest_store.record_backtest_result(target, bbb, spec, symbol="BBB/JPY", executed_at=NOW - 20)
    targets = slots.select_slot_targets(target, now=NOW)
    facts = slots.build_symbol_facts(target, targets, now=NOW, rows=[])
    aaa_facts = facts["AAA/JPY"]["backtest"]["entries"]
    assert len(aaa_facts) == 1
    assert aaa_facts[0]["symbol"] == "AAA/JPY"
    assert aaa_facts[0]["experiment_id"] == "old-aaa"
    assert set(aaa_facts[0]) <= {
        "experiment_id", "symbol", "scope", "decision", "reason_code", "is_days", "rounded", "oos",
    }
    assert "internal" not in json.dumps(aaa_facts[0])
    prompt = slots.build_slot_prompt({"AAA/JPY": facts["AAA/JPY"]}, common_experiment=None)
    assert "OOS の数値は示していない" in prompt


def test_paper_fill_spread_samples_keep_fill_timestamps(tmp_path):
    target = tmp_path / "trading"
    target.mkdir()
    PaperLedger(target / "paper.sqlite3").close()
    conn = None
    try:
        conn = sqlite3.connect(target / "paper.sqlite3")
        conn.execute(
            """INSERT INTO paper_fills
                 (fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price,
                  quote_notional, reference_notional, reason_code, filled_at, signal_context, cost_context)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "paper:spread1", "spread1", "lab:exp:entry", "AAA/JPY", "buy", "JPY", "1", "100",
                "100", "100", "paper_lab_entry", 123.5, None, json.dumps({"spread_bps": "12.5"}),
            ),
        )
        conn.commit()
    finally:
        if conn is not None:
            conn.close()
    samples = backtest_store.paper_fill_spread_samples_by_symbol(target, ["AAA/JPY"])
    assert samples == {"AAA/JPY": (("12.5", 123.5),)}
    assert backtest_store.paper_fill_spreads_by_symbol(target, ["AAA/JPY"]) == {"AAA/JPY": ("12.5",)}


def test_oos_trials_are_recorded_for_judgments_but_not_for_unavailable(tmp_path, monkeypatch):
    target = tmp_path / "trading"
    target.mkdir()
    spec = _spec("candidate")
    rejected = _result("rejected", "backtest_reject:G2", scope="symbol", symbols=("AAA/JPY",))
    monkeypatch.setattr(backtest_store, "run_backtest", _fake_engine(rejected))
    first = backtest_store.run_candidate_backtest(
        target, spec, ["AAA/JPY"], scope="symbol", now=NOW,
    )
    assert first.decision == "rejected"
    trials = backtest_store.load_backtest_trials(target)
    assert len(trials) == 1
    assert trials[0]["experiment_id"] == "candidate"
    assert trials[0]["scope"] == "symbol"

    monkeypatch.setattr(
        backtest_store,
        "run_backtest",
        _fake_engine(_result("unavailable", "backtest_unavailable", scope="symbol", symbols=("AAA/JPY",))),
    )
    second = backtest_store.run_candidate_backtest(
        target, spec, ["AAA/JPY"], scope="symbol", now=NOW + 60,
    )
    assert second.decision == "unavailable"
    assert len(backtest_store.load_backtest_trials(target)) == 1


def test_results_are_capped_at_twenty_newest_rows_and_use_private_permissions(tmp_path):
    target = tmp_path / "trading"
    target.mkdir()
    spec = _spec("candidate")
    for index in range(25):
        result = _result("rejected", "backtest_reject:G2", experiment_id=f"exp{index:02d}", scope="common")
        backtest_store.record_backtest_result(target, result, spec, executed_at=NOW + index)
    rows = json.loads((target / backtest_store.RESULTS_FILENAME).read_text(encoding="utf-8"))["entries"]
    assert len(rows) == 20
    assert rows[0]["experiment_id"] == "exp24"
    assert rows[-1]["experiment_id"] == "exp05"
    assert (target / backtest_store.RESULTS_FILENAME).stat().st_mode & 0o777 == 0o600




def test_result_cap_is_per_slot_so_symbol_rows_do_not_evict_common_history(tmp_path):
    target = tmp_path / "trading"
    target.mkdir()
    spec = _spec("candidate")
    for index in range(20):
        result = _result("rejected", "backtest_reject:G2", experiment_id=f"common{index:02d}", scope="common")
        backtest_store.record_backtest_result(target, result, spec, executed_at=NOW + index)
    symbol_result = _result("rejected", "backtest_reject:G2", experiment_id="symbol-new", scope="symbol", symbols=("AAA/JPY",))
    backtest_store.record_backtest_result(target, symbol_result, spec, symbol="AAA/JPY", executed_at=NOW + 100)
    rows = backtest_store.load_backtest_results(target)
    assert len(rows) == 21
    assert rows[0]["experiment_id"] == "symbol-new"
    assert any(row["experiment_id"] == "common00" for row in rows)


def test_unavailable_warning_is_not_cleared_by_another_slot_success(tmp_path):
    rows = []
    for offset, decision in ((0, "timeout"), (1, "unavailable")):
        rows.append({
            "scope": "common",
            "decision": decision,
            "executed_at": NOW - offset * 86400,
        })
    rows.insert(0, {"scope": "symbol", "symbol": "AAA/JPY", "decision": "accepted", "executed_at": NOW})
    warning = backtest_store.consecutive_unavailable_warning(rows)
    assert warning is not None
    assert warning["scope"] == "common"


def test_backtest_trials_are_capped(tmp_path):
    target = tmp_path / "trading"
    target.mkdir()
    for index in range(backtest_store.TRIALS_LIMIT + 5):
        backtest_store.record_backtest_trial(
            target, experiment_id=f"exp{index}", scope="common", recorded_at=NOW + index,
        )
    rows = backtest_store.load_backtest_trials(target)
    assert len(rows) == backtest_store.TRIALS_LIMIT
    assert rows[0]["experiment_id"] == f"exp{backtest_store.TRIALS_LIMIT + 4}"


def test_trials_over_thirty_in_fourteen_days_set_status_warning(tmp_path):
    target = tmp_path / "trading"
    target.mkdir()
    for index in range(31):
        backtest_store.record_backtest_trial(
            target, experiment_id=f"exp{index}", scope="common", recorded_at=NOW - index * 60,
        )
    warning = backtest_store.update_backtest_status_warning(target, now=NOW)
    assert warning["oos_trials"]["count"] == 31
    assert not (target / "status.json").exists()


def test_two_consecutive_unavailable_days_set_status_warning(tmp_path):
    target = tmp_path / "trading"
    target.mkdir()
    rows = []
    for offset, decision in ((0, "timeout"), (1, "unavailable")):
        stamp = NOW - offset * 86400
        result = _result(decision, f"backtest_{decision}" if decision == "timeout" else "backtest_unavailable", scope="common")
        record = backtest_store.result_record(result, _spec("candidate"), executed_at=stamp)
        rows.append(record)
    (target / backtest_store.RESULTS_FILENAME).write_text(json.dumps({"schema_version": 1, "entries": rows}), encoding="utf-8")
    warning = backtest_store.update_backtest_status_warning(target, now=NOW)
    assert warning["unavailable_or_timeout"]["kind"] == "backtest_unavailable_or_timeout"
    assert not (target / "status.json").exists()


def test_consecutive_unavailable_warning_is_computed_by_candidate_runs(tmp_path, monkeypatch):
    target = tmp_path / "trading"
    target.mkdir()
    spec = _spec("candidate")
    unavailable = _result("unavailable", "backtest_unavailable", scope="symbol", symbols=("AAA/JPY",))
    monkeypatch.setattr(backtest_store, "run_backtest", _fake_engine(unavailable))
    backtest_store.run_candidate_backtest(target, spec, ["AAA/JPY"], scope="symbol", now=NOW - 86400)
    backtest_store.run_candidate_backtest(target, spec, ["AAA/JPY"], scope="symbol", now=NOW)
    warning = backtest_store.backtest_warning_state(target, now=NOW)
    assert warning["unavailable_or_timeout"]["kind"] == "backtest_unavailable_or_timeout"
    assert not (target / "status.json").exists()


def test_worker_status_allowlist_preserves_backtest_warning():
    payload = build_public_status(
        worker_state="paper_worker_running",
        last_cycle_at=NOW,
        eligible_symbols=[],
        capital_reference=D("10000"),
        deployed_reference=D("0"),
        open_positions={},
        recent_fills=[],
        skipped_reason_codes=[],
        worker_summary={"backtest_warning": {"kind": "oos_trials"}, "api_key": "must-not-leak"},
    )
    assert payload["worker_summary"] == {"backtest_warning": {"kind": "oos_trials"}}
