from __future__ import annotations

import json
import stat
import sys

import pytest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.trading.events import build_fill_event  # noqa: E402
from docich.trading.market_data import MarketFrame  # noqa: E402
from docich.trading.models import PaperFill  # noqa: E402
from docich.trading.paper_improve import run_paper_improve  # noqa: E402
from docich.trading.presentation import render_notification  # noqa: E402
from docich.trading.strategies import (  # noqa: E402
    scan_exit_opportunities,
    scan_opportunities,
)
from docich.trading.strategy_lab import (  # noqa: E402
    StrategyExperiment,
    evaluate_experiment,
    experiment_from_mapping,
    experiment_to_payload,
    load_evaluation_history,
    load_strategy_experiment,
    persist_evaluation,
    save_pending_experiment,
    save_strategy_experiment,
    scan_experiment_entries,
)
from docich.trading.strategy_runtime import set_active_experiment  # noqa: E402

D = Decimal
NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def reset_active_experiment():
    # The improvement path loads the persisted experiment into process-local
    # strategy_runtime state. Never let it change the following test's signals.
    set_active_experiment(None)
    yield
    set_active_experiment(None)


def frame(symbol: str, prices: list[object]) -> MarketFrame:
    count = len(prices)
    return MarketFrame(
        symbol=symbol,
        timeframe_seconds=300,
        timestamps=tuple(NOW - (count - index - 1) * 300 for index in range(count)),
        closes=tuple(D(str(value)) for value in prices),
        volumes=tuple(D("1") for _ in prices),
    )


def paper_fill(opportunity, *, price: str = "101.5") -> PaperFill:
    return PaperFill(
        fill_id=f"paper:{opportunity.opportunity_id}",
        opportunity_id=opportunity.opportunity_id,
        strategy_id=opportunity.strategy_id,
        symbol=opportunity.symbol,
        side=opportunity.side,
        quote="JPY",
        amount=D("1"),
        price=D(price),
        quote_notional=D(price),
        reference_notional=D(price),
        reason_code=opportunity.reason_code,
        filled_at=NOW,
    )


def experiment_payload(experiment_id: str = "lab-a") -> dict:
    return {
        "experiment_id": experiment_id,
        "name": "複合モメンタム実験",
        "thesis": "値動きとRSIを組み合わせ、単純な閾値より誤発注を減らせるか検証する。",
        "entry_rules": [
            {
                "rule_id": "entry-1",
                "combine": "all",
                "max_notional_fraction": 0.10,
                "conditions": [
                    {"feature": "return_bps", "lookback": 3, "op": ">=", "threshold": 100},
                    {"feature": "rsi", "lookback": 3, "op": ">=", "threshold": 60},
                ],
            }
        ],
        "exit_rules": [
            {
                "rule_id": "exit-1",
                "combine": "any",
                "conditions": [
                    {"feature": "pnl_bps", "op": ">=", "threshold": 150},
                    {"feature": "hold_minutes", "op": ">=", "threshold": 90},
                ],
            }
        ],
        "max_pair_correlation": 0.70,
    }


def test_scan_entries_stops_all_rule_after_first_false_condition(monkeypatch):
    import docich.trading.strategy_lab as lab

    payload = experiment_payload("lab-all-short-circuit")
    spec = experiment_from_mapping(payload)
    frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 100, 100])}

    original = lab._feature
    calls = []

    def counting_feature(*args, **kwargs):
        calls.append((args[1], args[2]))
        return original(*args, **kwargs)

    monkeypatch.setattr(lab, "_feature", counting_feature)
    result = scan_experiment_entries(frames, spec, now=NOW)
    assert result.opportunities == ()
    # return_bps is already false on the flat frame; the expensive RSI rolling
    # calculation cannot alter an all-of rule after that false condition.
    assert calls == [("return_bps", 3)]


def test_scan_entries_reuses_repeated_feature_calculation_across_rules(monkeypatch):
    import docich.trading.strategy_lab as lab

    payload = experiment_payload("lab-feature-cache")
    second_rule = dict(payload["entry_rules"][0])
    second_rule["rule_id"] = "entry-2"
    second_rule["conditions"] = [dict(item) for item in payload["entry_rules"][0]["conditions"]]
    payload["entry_rules"].append(second_rule)
    spec = experiment_from_mapping(payload)
    frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 100, 103])}

    original = lab._feature
    calls = []

    def counting_feature(*args, **kwargs):
        calls.append((args[1], args[2]))
        return original(*args, **kwargs)

    monkeypatch.setattr(lab, "_feature", counting_feature)
    result = scan_experiment_entries(frames, spec, now=NOW)
    assert len(result.opportunities) == 2
    # Both rules use the same return/RSI lookbacks.  The scan-local memo keeps
    # the deterministic value computation at two calls instead of four.
    assert calls == [("return_bps", 3), ("rsi", 3)]


def _global(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    cfg = root / "docich.toml"
    cfg.write_text(
        '[paths]\nstate_dir = "run"\n[trading]\npaper_worker_enabled = true\n',
        encoding="utf-8",
    )
    return config.load_global(root, config_path=cfg)


def _trading_dir(g) -> Path:
    target = g.state_dir / "trading"
    target.mkdir(parents=True, exist_ok=True)
    (target / "status.json").write_text(
        json.dumps({
            "worker_state": "paper_worker_idle",
            "capital_reference": "10000",
            "deployed_reference": "0",
            "open_positions": {},
            "recent_fills": [],
            "skipped_reason_codes": [],
            "signal_summary": {"candidate_count": 0},
        }),
        encoding="utf-8",
    )
    from docich.trading.ledger import PaperLedger
    PaperLedger(target / "paper.sqlite3").close()
    return target


def test_take_profit_brief_says_observed_move_and_threshold():
    set_active_experiment(None)
    frames = {"BTC/JPY": frame("BTC/JPY", [100] * 9 + [101.5])}
    exits = scan_exit_opportunities(
        frames, {"BTC/JPY": (D("1"), D("100"), NOW - 600)}, now=NOW
    )
    assert len(exits) == 1 and exits[0].reason_code == "take_profit"
    event = build_fill_event(paper_fill(exits[0]))
    event["realized_pnl_reference"] = "1.5"
    rendered = render_notification(event, mode="compact")
    assert "売却費用を含む推定損益率プラス1.33%" in rendered.speech_text
    assert "利確基準1%以上" in rendered.speech_text
    assert "BTC/JPYを売り。損益はプラス1.5円です。" in rendered.speech_text
    assert "利確条件を検出" not in rendered.speech_text


def test_stop_loss_and_max_hold_briefs_say_actual_conditions():
    set_active_experiment(None)
    loss_frame = {"BTC/JPY": frame("BTC/JPY", [100] * 9 + [96.5])}
    loss = scan_exit_opportunities(
        loss_frame, {"BTC/JPY": (D("1"), D("100"), NOW - 600)}, now=NOW
    )[0]
    loss_event = build_fill_event(paper_fill(loss, price="96.5"))
    loss_event["realized_pnl_reference"] = "-3.5"
    loss_text = render_notification(loss_event, mode="detailed").speech_text
    assert "売却費用を含む推定損益率マイナス3.66%" in loss_text
    assert "損切り基準3%以上" in loss_text

    set_active_experiment(None)
    flat_frame = {"BTC/JPY": frame("BTC/JPY", [100] * 10)}
    timed = scan_exit_opportunities(
        flat_frame, {"BTC/JPY": (D("1"), D("100"), NOW - 7 * 3600)}, now=NOW
    )[0]
    timed_event = build_fill_event(paper_fill(timed, price="100"))
    timed_event["realized_pnl_reference"] = "0"
    timed_text = render_notification(timed_event, mode="compact").speech_text
    assert "保有7時間" in timed_text
    assert "最大保有6時間を超過" in timed_text


def test_strategy_experiment_is_private_and_drives_entry_and_exit(tmp_path):
    spec = experiment_from_mapping(experiment_payload())
    path = save_strategy_experiment(tmp_path, spec, activated_at=NOW - 3600)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    loaded = load_strategy_experiment(tmp_path)
    assert loaded is not None
    assert loaded.experiment_id == "lab-a"
    assert loaded.max_pair_correlation == D("0.70")

    set_active_experiment(loaded)
    rising = {"BTC/JPY": frame("BTC/JPY", [100, 100, 100, 100, 101, 102, 103])}
    entries = scan_opportunities(rising, now=NOW)
    assert len(entries) == 1
    assert entries[0].reason_code == "paper_lab_entry"
    entry_event = build_fill_event(paper_fill(entries[0], price="103"))
    entry_text = render_notification(entry_event, mode="compact").speech_text
    assert "直近3本" in entry_text
    assert "RSI3" in entry_text
    assert "BTC/JPYを買い。" in entry_text

    set_active_experiment(loaded)
    exits = scan_exit_opportunities(
        rising, {"BTC/JPY": (D("1"), D("100"), NOW - 30 * 60)}, now=NOW
    )
    assert len(exits) == 1
    assert exits[0].reason_code == "paper_lab_exit"
    exit_event = build_fill_event(paper_fill(exits[0], price="103"))
    exit_event["realized_pnl_reference"] = "3"
    exit_text = render_notification(exit_event, mode="compact").speech_text
    assert "売却費用を含む推定損益率プラス2.82%" in exit_text
    assert "BTC/JPYを売り。損益はプラス3円です。" in exit_text


def test_paper_improve_prefers_strategy_experiment_and_legacy_still_works(tmp_path):
    g = _global(tmp_path)
    trading_dir = _trading_dir(g)
    response = json.dumps({"strategy_experiment": experiment_payload("lab-new")})
    result = run_paper_improve(
        g, trading_dir=trading_dir, agents="opencode:x", llm=lambda prompt: response, now=NOW
    )
    assert result["status"] == "improved"
    assert result["kind"] == "strategy-experiment"
    assert result["activated"] is True
    loaded = load_strategy_experiment(trading_dir)
    assert loaded is not None and loaded.experiment_id == "lab-new"

    legacy = json.dumps({
        "momentum_lookback": 8,
        "momentum_threshold_bps": 250,
        "mean_reversion_lookback": 12,
        "mean_reversion_z": -2.0,
        "max_notional_fraction": 0.2,
    })
    other = _global(tmp_path / "legacy")
    legacy_dir = _trading_dir(other)
    old = run_paper_improve(
        other, trading_dir=legacy_dir, agents="opencode:x", llm=lambda prompt: legacy, now=NOW
    )
    assert old["status"] == "improved"
    assert old["kind"] == "legacy-policy"


def test_fresh_active_experiment_keeps_next_candidate_pending(tmp_path):
    g = _global(tmp_path)
    trading_dir = _trading_dir(g)
    active = experiment_from_mapping(experiment_payload("active"))
    save_strategy_experiment(trading_dir, active, activated_at=NOW - 60)
    response = json.dumps({"strategy_experiment": experiment_payload("next")})
    result = run_paper_improve(
        g, trading_dir=trading_dir, agents="opencode:x", llm=lambda prompt: response, now=NOW
    )
    assert result["status"] == "improved"
    assert result["pending"] is True
    assert result["activated"] is False
    assert load_strategy_experiment(trading_dir).experiment_id == "active"
    pending = json.loads((trading_dir / "paper_strategy_pending.json").read_text(encoding="utf-8"))
    assert pending["experiment_id"] == "next"


def test_rotation_activates_queued_pending_and_queues_new_candidate(tmp_path):
    g = _global(tmp_path)
    trading_dir = _trading_dir(g)
    stale = experiment_from_mapping(experiment_payload("lab-old"))
    save_strategy_experiment(trading_dir, stale, activated_at=NOW - 49 * 3600)
    queued = experiment_from_mapping(experiment_payload("lab-queued"))
    save_pending_experiment(trading_dir, queued, proposed_at=NOW - 3600)

    response = json.dumps({"strategy_experiment": experiment_payload("lab-fresh")})
    result = run_paper_improve(
        g, trading_dir=trading_dir, agents="opencode:x", llm=lambda prompt: response, now=NOW
    )
    assert result["status"] == "improved"
    assert result["activated"] is True
    assert result["activated_from"] == "pending"
    assert result["pending_queued"] is True
    active = load_strategy_experiment(trading_dir)
    assert active is not None and active.experiment_id == "lab-queued"
    pending = json.loads((trading_dir / "paper_strategy_pending.json").read_text(encoding="utf-8"))
    assert pending["experiment_id"] == "lab-fresh"
    assert pending["proposed_at"] == NOW


def test_rotation_ignores_pending_identical_to_active(tmp_path):
    g = _global(tmp_path)
    trading_dir = _trading_dir(g)
    same = experiment_from_mapping(experiment_payload("lab-same"))
    save_strategy_experiment(trading_dir, same, activated_at=NOW - 49 * 3600)
    save_pending_experiment(
        trading_dir, experiment_from_mapping(experiment_payload("lab-same")), proposed_at=NOW - 60
    )

    response = json.dumps({"strategy_experiment": experiment_payload("lab-fresh")})
    result = run_paper_improve(
        g, trading_dir=trading_dir, agents="opencode:x", llm=lambda prompt: response, now=NOW
    )
    assert result["activated_from"] == "generated"
    active = load_strategy_experiment(trading_dir)
    assert active is not None and active.experiment_id == "lab-fresh"


def test_evaluation_history_upserts_latest_row_per_experiment(tmp_path):
    spec_a = experiment_from_mapping(experiment_payload("lab-a"))
    for closed in (3, 9):
        persist_evaluation(
            tmp_path,
            {"schema_version": 1, "experiment_id": "lab-a", "closed_sells": closed},
            spec_a,
        )
    persist_evaluation(
        tmp_path,
        {"schema_version": 1, "experiment_id": "lab-b", "closed_sells": 1,
         "realized_pnl_jpy": "-500", "profit_factor": "0.4"},
        experiment_from_mapping(experiment_payload("lab-b")),
    )
    history = load_evaluation_history(tmp_path, limit=10)
    assert [entry["experiment_id"] for entry in history] == ["lab-a", "lab-b"]
    assert history[0]["closed_sells"] == 9
    assert history[1]["realized_pnl_jpy"] == "-500"
    assert load_evaluation_history(tmp_path, limit=0) == []


def test_improve_prompt_includes_experiment_history_and_cost_model(tmp_path):
    g = _global(tmp_path)
    trading_dir = _trading_dir(g)
    active = experiment_from_mapping(experiment_payload("lab-active"))
    save_strategy_experiment(trading_dir, active, activated_at=NOW - 60)
    persist_evaluation(
        trading_dir,
        {
            "schema_version": 1,
            "experiment_id": "lab-old",
            "closed_sells": 40,
            "wins": 10,
            "realized_pnl_jpy": "-500",
            "profit_factor": "0.4",
            "promotion_ready": False,
        },
        experiment_from_mapping(experiment_payload("lab-old")),
    )
    captured = {}

    def llm(prompt):
        captured["prompt"] = prompt
        return json.dumps({"strategy_experiment": experiment_payload("lab-next")})

    run_paper_improve(g, trading_dir=trading_dir, agents="opencode:x", llm=llm, now=NOW)
    prompt = captured["prompt"]
    assert "experiment_history" in prompt
    assert "lab-old" in prompt
    assert "-500" in prompt
    assert "cost_model" in prompt
    assert '"round_trip_cost_bps": "34"' in prompt
    assert '"per_execution_cost_bps": "17"' in prompt
    assert "負けが続いた条件構造を繰り返さず" in prompt


def test_promotion_candidate_is_evidence_only_and_private(tmp_path):
    spec = experiment_from_mapping(experiment_payload())
    evaluation = {
        "schema_version": 1,
        "experiment_id": "lab-a",
        "closed_sells": 25,
        "wins": 16,
        "realized_pnl_jpy": "1000",
        "profit_factor": "1.5",
        "max_realized_drawdown_pct": "4",
        "promotion_ready": True,
    }
    persist_evaluation(tmp_path, evaluation, spec)
    path = tmp_path / "paper_strategy_promotion_candidate.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["status"] == "candidate"
    assert "自動反映は行わない" in payload["note"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_evaluate_experiment_with_no_closed_sells_is_not_promotable(tmp_path):
    spec = StrategyExperiment(**{
        **experiment_from_mapping(experiment_payload()).__dict__,
        "activated_at": NOW - 3600,
    })
    evaluation = evaluate_experiment(tmp_path, spec, capital_jpy="10000", now=NOW)
    assert evaluation["status"] == "unavailable"
    assert evaluation["closed_sells"] is None
    assert evaluation["promotion_ready"] is False



# ---- design 2026-12-03 M2: candidates must aim beyond the trading cost --------------------
def _edge_spec(*exit_conditions):
    from docich.trading.strategy_lab import experiment_from_mapping
    return experiment_from_mapping({
        "experiment_id": "edge_v1", "name": "edge", "thesis": "edge floor",
        "entry_rules": [{"rule_id": "entry", "combine": "all", "max_notional_fraction": "0.05",
                         "conditions": [{"feature": "return_bps", "lookback": 3, "op": ">=",
                                         "threshold": 50}]}],
        "exit_rules": [{"rule_id": f"exit-{i}", "combine": "all", "conditions": [cond]}
                       for i, cond in enumerate(exit_conditions)],
    })


def test_edge_constraint_accepts_a_wide_take_profit_and_stop():
    from docich.trading.strategy_lab import edge_constraint_violation
    spec = _edge_spec({"feature": "pnl_bps", "op": ">=", "threshold": 100},
                      {"feature": "pnl_bps", "op": "<=", "threshold": -80},
                      {"feature": "hold_minutes", "op": ">=", "threshold": 60})
    assert edge_constraint_violation(spec) is None


@pytest.mark.parametrize("condition, reason", [
    ({"feature": "pnl_bps", "op": ">=", "threshold": 60}, "edge_below_cost:take_profit"),
    ({"feature": "pnl_bps", "op": "<=", "threshold": -50}, "edge_below_cost:stop_loss"),
    ({"feature": "hold_minutes", "op": ">=", "threshold": 30}, "edge_below_cost:hold_minutes"),
])
def test_edge_constraint_rejects_cost_losing_exits(condition, reason):
    from docich.trading.strategy_lab import edge_constraint_violation
    spec = _edge_spec({"feature": "pnl_bps", "op": ">=", "threshold": 150}, condition)
    assert edge_constraint_violation(spec) == reason


def test_edge_constraint_requires_a_take_profit():
    from docich.trading.strategy_lab import edge_constraint_violation
    spec = _edge_spec({"feature": "hold_minutes", "op": ">=", "threshold": 120})
    assert edge_constraint_violation(spec) == "edge_below_cost:no_take_profit"


def test_edge_constraint_accepts_valid_pnl_and_hold_ranges():
    from docich.trading.strategy_lab import edge_constraint_violation
    spec = _edge_spec(
        {"feature": "pnl_bps", "op": "between", "threshold": 100, "threshold_upper": 150},
        {"feature": "pnl_bps", "op": "between", "threshold": -150, "threshold_upper": -100},
        {"feature": "hold_minutes", "op": "between", "threshold": 60, "threshold_upper": 120},
    )
    assert edge_constraint_violation(spec) is None


@pytest.mark.parametrize("condition, reason", [
    ({"feature": "pnl_bps", "op": "between", "threshold": 20, "threshold_upper": 60},
     "edge_below_cost:take_profit"),
    ({"feature": "pnl_bps", "op": "between", "threshold": -120, "threshold_upper": -50},
     "edge_below_cost:stop_loss"),
    ({"feature": "pnl_bps", "op": "between", "threshold": -100, "threshold_upper": 150},
     "edge_below_cost:pnl_range_crosses_zero"),
    ({"feature": "hold_minutes", "op": "between", "threshold": 30, "threshold_upper": 120},
     "edge_below_cost:hold_minutes"),
])
def test_edge_constraint_rejects_cost_losing_range_exits(condition, reason):
    from docich.trading.strategy_lab import edge_constraint_violation
    spec = _edge_spec({"feature": "pnl_bps", "op": ">=", "threshold": 150}, condition)
    assert edge_constraint_violation(spec) == reason


def test_edge_constraint_does_not_count_a_stop_range_as_a_take_profit():
    from docich.trading.strategy_lab import edge_constraint_violation
    spec = _edge_spec(
        {"feature": "pnl_bps", "op": "between", "threshold": -150, "threshold_upper": -100},
        {"feature": "hold_minutes", "op": "between", "threshold": 60, "threshold_upper": 120},
    )
    assert edge_constraint_violation(spec) == "edge_below_cost:no_take_profit"


def test_common_candidate_validation_applies_cost_rules_to_range_exits():
    from docich.trading.paper_improve import PaperImproveError, parse_experiment_candidate
    payload = experiment_payload("range-exit-valid")
    payload["exit_rules"][0]["conditions"][0] = {
        "feature": "pnl_bps", "op": "between", "threshold": 100, "threshold_upper": 150,
    }
    text = json.dumps({"strategy_experiment": payload})
    spec = parse_experiment_candidate(text)
    assert spec.exit_rules[0].conditions[0].threshold_upper == D("150")

    payload = experiment_payload("range-exit-crossing")
    payload["exit_rules"][0]["conditions"][0] = {
        "feature": "pnl_bps", "op": "between", "threshold": -100, "threshold_upper": 150,
    }
    with pytest.raises(PaperImproveError, match="pnl_range_crosses_zero"):
        parse_experiment_candidate(json.dumps({"strategy_experiment": payload}))


def test_loading_an_existing_experiment_is_not_constrained():
    # Running experiments and LIVE policies keep loading even with a 60 bps take profit.
    spec = _edge_spec({"feature": "pnl_bps", "op": ">=", "threshold": 60})
    assert spec.experiment_id == "edge_v1"


def test_between_ranges_count_as_single_conditions_and_roundtrip():
    payload = experiment_payload("range-shape")
    payload["entry_rules"][0]["conditions"] = [
        {"feature": "sma_gap_bps", "lookback": 12, "op": "<=", "threshold": -10},
        {"feature": "return_bps", "lookback": 3, "op": "between", "threshold": 40,
         "threshold_upper": 60},
        {"feature": "volatility_bps", "lookback": 12, "op": "between", "threshold": 20,
         "threshold_upper": 100},
    ]
    spec = experiment_from_mapping(payload)
    entry_conditions = spec.entry_rules[0].conditions
    assert len(entry_conditions) == 3
    assert entry_conditions[1].threshold_upper == D("60")
    assert entry_conditions[2].threshold_upper == D("100")

    serialized_spec = experiment_to_payload(spec)
    serialized = serialized_spec["entry_rules"][0]["conditions"]
    assert serialized[1]["threshold"] == "40"
    assert serialized[1]["threshold_upper"] == "60"
    reloaded = experiment_from_mapping(serialized_spec)
    assert reloaded.entry_rules[0].conditions == entry_conditions


def test_float_pstdev_matches_statistics_exactly():
    from statistics import pstdev

    from docich.trading.strategy_lab import _pstdev_float

    windows = [
        [100.0, 100.4, 99.8, 101.2, 100.7],
        [12_000_000.0 + delta for delta in (0.0, -120.5, 80.25, -40.5, 15.75, 90.0)],
        [0.0001, -0.0002, 0.0, 0.0003, -0.0001, 0.0002],
        [1e-300, 2e-300, 3e-300, 2.5e-300],
    ]
    for values in windows:
        assert _pstdev_float(values) == pstdev(values)

    constant = _pstdev_float([123.456] * 6)
    assert constant == 0.0
    with pytest.raises(ValueError, match="must not be empty"):
        _pstdev_float([])


def test_between_entry_condition_is_inclusive_at_both_endpoints():
    from docich.trading.strategy_lab import scan_experiment_entries
    payload = experiment_payload("range-entry")
    payload["entry_rules"][0]["conditions"] = [
        {"feature": "return_bps", "lookback": 3, "op": "between", "threshold": 40,
         "threshold_upper": 60},
    ]
    spec = experiment_from_mapping(payload)
    for close, expected in [(100.3, 0), (100.4, 1), (100.5, 1), (100.6, 1), (100.7, 0)]:
        frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 100, 100, close])}
        result = scan_experiment_entries(frames, spec, now=NOW)
        assert len(result.opportunities) == expected

    scores = {}
    for close in (100.4, 100.5, 100.6):
        frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 100, 100, close])}
        scores[close] = scan_experiment_entries(frames, spec, now=NOW).opportunities[0].score
    assert scores[100.5] > scores[100.4] == scores[100.6] > D("0")

    frames = {"BTC/JPY": frame("BTC/JPY", [100, 100, 100, 100, 100.5])}
    result = scan_experiment_entries(frames, spec, now=NOW)
    context = result.reason_contexts[result.opportunities[0].opportunity_id]
    condition = context["conditions"][0]
    assert condition["op"] == "between"
    assert condition["threshold"] == "40"
    assert condition["threshold_upper"] == "60"


@pytest.mark.parametrize("condition", [
    {"feature": "return_bps", "lookback": 3, "op": "between", "threshold": 40},
    {"feature": "return_bps", "lookback": 3, "op": "between", "threshold": 60,
     "threshold_upper": 40},
    {"feature": "return_bps", "lookback": 3, "op": ">=", "threshold": 40,
     "threshold_upper": 60},
])
def test_between_condition_validation_is_strict(condition):
    from docich.trading.strategy_lab import StrategyLabError
    payload = experiment_payload("range-invalid")
    payload["entry_rules"][0]["conditions"] = [condition]
    with pytest.raises(StrategyLabError, match="threshold"):
        experiment_from_mapping(payload)
