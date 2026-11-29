import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.dashboard import render_dashboard
from docich.trading.dashboard_snapshot import build_dashboard_snapshot


def _write(trading_dir: Path, status: dict, cache: dict) -> None:
    trading_dir.mkdir(parents=True, exist_ok=True)
    (trading_dir / "status.json").write_text(json.dumps(status), encoding="utf-8")
    (trading_dir / "market_cache.json").write_text(json.dumps(cache), encoding="utf-8")


def test_snapshot_is_allowlisted_and_finite(tmp_path):
    trading_dir = tmp_path / "trading"
    _write(
        trading_dir,
        {
            "worker_state": "running",
            "snapshot_seq": 7,
            "snapshot_generated_at": 1000.0,
            "capital_reference": "10000",
            "deployed_reference": "3000",
            "open_positions": {"btc_jpy": "0.001", "eth_jpy": "0"},
            "eligible_symbols": ["btc_jpy"],
            "recent_fills": [
                {"fill_id": "paper:x", "symbol": "btc_jpy", "side": "buy", "amount": "0.001",
                 "price": "10000000", "quote": "btc_jpy", "filled_at": 990.0,
                 "reason_code": "momentum_breakout"}
            ],
            "skipped_reason_codes": ["correlated_exposure"],
            "skipped_decisions": [
                {"symbol": "xrp_jpy", "side": "buy", "reason_code": "below_min_amount"}
            ],
            "signal_summary": {"candidate_count": 2,
                               "candidate_reason_codes": ["momentum_breakout"]},
            "market_freshness": {"btc_jpy": {"quality": "fresh"}},
        },
        {"symbols": {"btc_jpy": {"closes": [1, 2, 3, 4], "fetched_at": 1000.0}}},
    )
    snap = build_dashboard_snapshot(trading_dir, now=1010.0)
    assert snap["schema_version"] == 1
    assert snap["header"]["worker_state"] == "running"
    assert snap["header"]["data_age_sec"] == 10
    assert snap["portfolio"]["capital_jpy"] == "10000"
    assert snap["portfolio"]["position_count"] == 1
    assert snap["portfolio"]["positions"][0]["symbol"] == "btc_jpy"
    assert snap["portfolio"]["positions"][0]["amount"] == "0.001"
    assert snap["portfolio"]["fresh_markets"] == 1
    assert snap["portfolio"]["total_markets"] == 1
    assert snap["chart"]["symbol"] == "btc_jpy"
    assert snap["chart"]["closes"] == [1.0, 2.0, 3.0, 4.0]
    assert snap["decision"]["candidate_count"] == 2
    assert snap["decision"]["reasons"][0]["label"] == "モメンタム上振れ"
    assert snap["decision"]["skipped"][0]["symbol"] == "xrp_jpy"
    assert snap["decision"]["skipped"][0]["side_label"] == "買い"
    assert snap["decision"]["skipped"][0]["label"] == "最小数量未満"
    assert snap["fills"][0]["symbol"] == "btc_jpy"
    assert "performance" in snap
    assert "模擬取引" in snap["disclaimer"]


def test_snapshot_distinguishes_per_symbol_signal_states(tmp_path):
    trading_dir = tmp_path / "trading"
    status = {
        "worker_state": "running",
        "capital_reference": "10000",
        "deployed_reference": "0",
        "open_positions": {},
        "eligible_symbols": ["BTC/JPY", "ETH/JPY", "SOL/JPY", "XRP/JPY"],
        "recent_fills": [],
        "signal_summary": {
            "candidate_count": 3,
            "selected_count": 1,
            "rejected_count": 1,
            "candidate_symbols": ["BTC/JPY", "ETH/JPY", "SOL/JPY"],
            "selected_symbols": ["BTC/JPY"],
            "candidate_reason_codes": ["momentum_breakout"],
        },
        "skipped_decisions": [
            {"symbol": "SOL/JPY", "side": "buy", "reason_code": "correlated_exposure"}
        ],
        "market_freshness": {},
    }
    _write(trading_dir, status, {"symbols": {}})
    snap = build_dashboard_snapshot(trading_dir, now=1010.0)
    assert snap["decision"]["candidate_symbols"] == ["BTC/JPY", "ETH/JPY", "SOL/JPY"]
    assert snap["decision"]["selected_symbols"] == ["BTC/JPY"]
    assert snap["decision"]["symbol_states"] == [
        {"symbol": "BTC/JPY", "state": "selected", "reason_code": ""},
        {"symbol": "ETH/JPY", "state": "candidate", "reason_code": ""},
        {"symbol": "SOL/JPY", "state": "rejected_after_signal", "reason_code": "correlated_exposure"},
        {"symbol": "XRP/JPY", "state": "no_signal", "reason_code": ""},
    ]

    rendered = render_dashboard(status, {}, now=1010.0)
    assert "BTC/JPY: 採用" in rendered
    assert "ETH/JPY: 候補" in rendered
    assert "SOL/JPY: 候補後却下" in rendered
    assert "XRP/JPY: シグナルなし" in rendered


def test_snapshot_reports_true_position_count_when_display_is_capped(tmp_path):
    trading_dir = tmp_path / "trading"
    positions = {f"coin{i:02d}_jpy": "1" for i in range(14)}
    cache = {
        "symbols": {
            symbol: {"closes": [100 + i, 101 + i], "fetched_at": 1000.0}
            for i, symbol in enumerate(positions)
        }
    }
    _write(
        trading_dir,
        {
            "worker_state": "running",
            "snapshot_generated_at": 1000.0,
            "capital_reference": "100000",
            "deployed_reference": "50000",
            "open_positions": positions,
            "eligible_symbols": list(positions),
            "recent_fills": [],
            "skipped_reason_codes": [],
            "signal_summary": {},
            "market_freshness": {symbol: {"quality": "fresh"} for symbol in positions},
        },
        cache,
    )
    snap = build_dashboard_snapshot(trading_dir, now=1010.0)
    assert snap["portfolio"]["position_count"] == 14
    assert snap["portfolio"]["displayed_position_count"] == 8
    assert len(snap["portfolio"]["positions"]) == 8


def test_snapshot_survives_missing_and_malformed(tmp_path):
    trading_dir = tmp_path / "trading"
    trading_dir.mkdir(parents=True)
    (trading_dir / "status.json").write_text("{not json", encoding="utf-8")
    snap = build_dashboard_snapshot(trading_dir, now=5.0)
    assert snap["header"]["worker_state"] == "unknown"
    assert snap["portfolio"]["positions"] == []
    assert snap["portfolio"]["position_count"] == 0
    assert snap["chart"]["closes"] == []
    assert snap["chart"]["symbol"] is None
    text = json.dumps(snap, ensure_ascii=False)
    assert len(text) < 24000


def test_snapshot_exposes_allowlisted_fill_signal_context(tmp_path):
    trading_dir = tmp_path / "trading"
    _write(
        trading_dir,
        {
            "worker_state": "running",
            "capital_reference": "10000",
            "eligible_symbols": ["btc_jpy"],
            "recent_fills": [
                {
                    "fill_id": "paper:y",
                    "symbol": "btc_jpy",
                    "side": "buy",
                    "amount": "0.001",
                    "price": "100",
                    "quote": "jpy",
                    "filled_at": 990.0,
                    "reason_code": "momentum_breakout",
                    "signal_context": {
                        "kind": "builtin_entry",
                        "conditions": [
                            {"feature": "return_bps", "observed": "320", "threshold": "150",
                             "op": ">=", "lookback": 6}
                        ],
                        "secret": "must-not-leak",
                    },
                }
            ],
        },
        {"symbols": {"btc_jpy": {"closes": [1, 2], "fetched_at": 1000.0}}},
    )
    snap = build_dashboard_snapshot(trading_dir, now=1010.0)
    context = snap["fills"][0]["signal_context"]
    assert context["kind"] == "builtin_entry"
    assert context["conditions"][0]["feature"] == "return_bps"
    assert "secret" not in context


def test_snapshot_includes_recent_orders(tmp_path):
    from decimal import Decimal

    from docich.trading.arbitrage import TopOfBook
    from docich.trading.ledger import PaperLedger
    from docich.trading.models import AllocationDecision
    from docich.trading.paper import PaperBroker

    trading_dir = tmp_path / "trading"
    trading_dir.mkdir(parents=True)
    (trading_dir / "status.json").write_text(
        json.dumps({"worker_state": "running", "capital_reference": "1000",
                    "eligible_symbols": ["BTC/JPY"]}),
        encoding="utf-8",
    )
    (trading_dir / "market_cache.json").write_text(
        json.dumps({"symbols": {"BTC/JPY": {"closes": [1, 2], "fetched_at": 1.0}}}),
        encoding="utf-8",
    )
    ledger = PaperLedger(trading_dir / "paper.sqlite3")
    broker = PaperBroker(ledger, taker_fee_rate="0", slippage_bps="0")
    broker.fill(
        AllocationDecision(
            opportunity_id="o1", strategy_id="momentum-v1", symbol="BTC/JPY", side="buy",
            quote="JPY", amount=Decimal("1"), price=Decimal("100"),
            quote_notional=Decimal("100"), reference_notional=Decimal("100"),
            reason_code="momentum_breakout",
        ),
        timestamp=1000.0,
        book=TopOfBook("BTC/JPY", Decimal("100"), Decimal("100"), 1000.0,
                       bid_amount=Decimal("1"), ask_amount=Decimal("1")),
    )
    ledger.close()

    snap = build_dashboard_snapshot(trading_dir, now=1010.0)
    assert snap["orders"], "recent orders must be exposed"
    assert snap["orders"][0]["symbol"] == "BTC/JPY"
    assert snap["orders"][0]["side"] == "buy"
    assert snap["orders"][0]["reason_code"] == "momentum_breakout"


def _write_corner(trading_dir: Path, started_at: float) -> None:
    (trading_dir.parent / "paper_corner.json").write_text(
        json.dumps({"status": "active", "started_at": started_at, "ends_at": started_at + 1800}),
        encoding="utf-8",
    )


def _perf(cumulative: str, equity: str) -> dict:
    return {
        "as_of": 2000.0,
        "complete": True,
        "realized_total_jpy": cumulative,
        "unrealized_pnl_jpy": "0",
        "cumulative_pnl_jpy": cumulative,
        "equity_jpy": equity,
        "position_count": 0,
    }


def test_prior_session_comparison_ready_and_terminal_row(tmp_path):
    from docich.trading.session_comparison import evaluation_model, update_session_history

    trading_dir = tmp_path / "trading"
    _write(
        trading_dir,
        {"worker_state": "running", "capital_reference": "10000", "eligible_symbols": []},
        {"symbols": {}},
    )
    model = evaluation_model({})
    update_session_history(
        trading_dir, {"status": "completed", "started_at": 1000.0, "ends_at": 2800.0},
        _perf("100", "10100"), model=model, now=2800.0,
    )
    current = {"status": "active", "started_at": 3000.0, "ends_at": 4800.0}
    _write_corner(trading_dir, 3000.0)
    update_session_history(
        trading_dir, current, _perf("130", "10130"), model=model, now=3100.0,
    )

    snap = build_dashboard_snapshot(trading_dir, now=3100.0)
    comparison = snap["prior_comparison"]
    assert comparison["status"] == "ready"
    assert comparison["delta"]["cumulative_pnl_jpy"] == "30"
    assert comparison["delta"]["equity_jpy"] == "30"
    assert comparison["prior_session"]["started_at"] == 1000.0

    rendered = render_dashboard(
        {"worker_state": "running", "capital_reference": "10000", "eligible_symbols": []},
        {}, now=3100.0, trading_dir=trading_dir,
    )
    assert "前回比+30円" in rendered


def test_prior_session_comparison_model_mismatch_is_explicitly_unavailable(tmp_path):
    from docich.trading.session_comparison import evaluation_model, update_session_history

    trading_dir = tmp_path / "trading"
    _write(trading_dir, {"worker_state": "running", "capital_reference": "10000"}, {"symbols": {}})
    old_model = evaluation_model({})
    old_model["accounting"] = "legacy-close-only"
    update_session_history(
        trading_dir, {"status": "completed", "started_at": 1000.0},
        _perf("100", "10100"), model=old_model, now=2800.0,
    )
    _write_corner(trading_dir, 3000.0)
    update_session_history(
        trading_dir, {"status": "active", "started_at": 3000.0},
        _perf("130", "10130"), model=evaluation_model({}), now=3100.0,
    )

    comparison = build_dashboard_snapshot(trading_dir, now=3100.0)["prior_comparison"]
    assert comparison["status"] == "unavailable"
    assert comparison["reason"] == "model_mismatch"
    assert comparison["label"] == "比較不可"


def _probe_settlement(*, complete=True):
    from decimal import Decimal

    from docich.trading.settlement import MultiLegSettlement, SettlementLeg

    d = Decimal
    legs = (
        SettlementLeg("BTC/JPY", "buy", d("1000"), d("0.01"), d("990"), d("10"), d("0.01"), 2, d("0"), d("1")),
        SettlementLeg("ETH/BTC", "buy", d("0.01"), d("0.2"), d("0.01"), d("0"), d("0.2"), 1, d("0"), d("0.00001")),
    ) if complete else ()
    return MultiLegSettlement(
        route_id="JPY>BTC@BTC/JPY|BTC>ETH@ETH/BTC|ETH>JPY@ETH/JPY",
        start_asset="JPY", start_amount=d("1000"),
        final_amount=d("1030") if complete else None,
        net_edge_bps=d("300") if complete else None,
        complete=complete,
        failed_leg_symbol=None if complete else "ETH/BTC",
        failure_reason=None if complete else "insufficient_depth",
        residuals={}, legs=legs,
    )


def test_arbitrage_probe_card_is_complete_and_never_enters_account_performance(tmp_path):
    from docich.trading.ledger import PaperLedger

    trading_dir = tmp_path / "trading"
    status = {"worker_state": "running", "capital_reference": "10000", "eligible_symbols": []}
    _write(trading_dir, status, {"symbols": {}})
    db = trading_dir / "paper.sqlite3"
    ledger = PaperLedger(db)
    ledger.close()
    before = build_dashboard_snapshot(trading_dir, now=3100.0)["performance"]

    ledger = PaperLedger(db)
    ledger.record_multileg_settlement("multileg-v1:complete", _probe_settlement(), observed_at=3000.0)
    ledger.close()

    snap = build_dashboard_snapshot(trading_dir, now=3100.0)
    probe = snap["arbitrage_probe"]
    assert probe["status"] == "complete"
    assert probe["label"] == "成立"
    assert probe["assumed_principal"] == "1000"
    assert probe["final_amount"] == "1030"
    assert probe["net_edge_bps"] == "300"
    assert probe["accounting_excluded"] is True
    assert probe["legs"][0]["levels_used"] == 2
    assert "手数料・板厚" in probe["cost_model"]
    after = snap["performance"]
    assert {key: value for key, value in after.items() if key != "positions"} == {
        key: value for key, value in before.items() if key != "positions"
    }

    rendered = render_dashboard(status, {}, now=3100.0, trading_dir=trading_dir)
    assert "裁定 成立+300.0bps" in rendered
    assert "口座損益に非加算" in rendered


def test_arbitrage_probe_card_shows_failed_leg(tmp_path):
    from docich.trading.ledger import PaperLedger

    trading_dir = tmp_path / "trading"
    _write(trading_dir, {"worker_state": "running", "capital_reference": "10000"}, {"symbols": {}})
    ledger = PaperLedger(trading_dir / "paper.sqlite3")
    ledger.record_multileg_settlement(
        "multileg-v1:failed", _probe_settlement(complete=False), observed_at=3000.0,
    )
    ledger.close()

    probe = build_dashboard_snapshot(trading_dir, now=3100.0)["arbitrage_probe"]
    assert probe["status"] == "failed"
    assert probe["label"] == "不成立"
    assert probe["failed_leg_symbol"] == "ETH/BTC"
    assert probe["failure_reason"] == "insufficient_depth"
    assert probe["accounting_excluded"] is True


def test_dashboard_assets_expose_ohlc_and_independent_probe_contracts():
    root = Path(__file__).resolve().parents[1] / "src/docich/trading/dashboard_assets"
    index = (root / "index.html").read_text(encoding="utf-8")
    script = (root / "dashboard.js").read_text(encoding="utf-8")
    timeframe_script = (root / "dashboard_timeframes.js").read_text(encoding="utf-8")

    assert 'id="priorcomp"' in index
    assert 'id="arbprobe"' in index
    assert "評価/手数料モデル不一致" in script
    assert "口座損益・含み損益・純資産へ加算しない" in script
    assert "gap_before" in timeframe_script
    assert "bar.closed" in timeframe_script
    assert "欠測区間あり" in timeframe_script
    assert "24時間" not in timeframe_script


def test_worker_performance_summary_updates_session_history_sidecar(tmp_path):
    from types import SimpleNamespace

    from docich.trading.ledger import PaperLedger
    from docich.trading.worker import _performance_summary

    trading_dir = tmp_path / "trading"
    trading_dir.mkdir(parents=True)
    _write_corner(trading_dir, 3000.0)
    ledger = PaperLedger(trading_dir / "paper.sqlite3")
    try:
        g = SimpleNamespace(
            state_dir=tmp_path,
            trading=SimpleNamespace(paper_capital_jpy=10000),
        )
        summary = _performance_summary(g, ledger, {}, now=3100.0, markets={})
    finally:
        ledger.close()
    assert summary["complete"] is True
    history = json.loads((trading_dir / "dashboard_session_history.json").read_text(encoding="utf-8"))
    assert history["sessions"][0]["key"] == "paper:3000000"
    assert history["sessions"][0]["metrics"]["equity_jpy"] == "10000"
    assert history["sessions"][0]["model"]["accounting"] == "average_cost"
