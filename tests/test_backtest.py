from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.backtest import (  # noqa: E402
    BOOTSTRAP_ITERATIONS,
    HISTORY_LIMIT,
    BacktestTrade,
    bootstrap_day_block_lower_bound,
    bootstrap_seed,
    evaluate_gates,
    facts_entry,
    facts_payload,
    maker_fill_price,
    maker_limit_price,
    normalize_bars,
    percentile_75_nearest_rank,
    replay_frame,
    resolve_proxy_spread_bps,
    round_bps_for_facts,
    round_rate_for_facts,
    run_backtest,
    run_store_backtest,
    sell_execution_price,
    simulate_symbol,
    spread_samples_from_cost_contexts,
    store_proxy_spread_bps,
    summarize_trades,
    v3_buy_execution_price,
)
import docich.trading.backtest as backtest_module  # noqa: E402
from docich.trading.liquidity import active_bar_fraction  # noqa: E402
from docich.trading.market_data import frame_from_ohlcv  # noqa: E402
from docich.trading.ohlcv_store import BAR_MS, OhlcvStore, day_start_ms  # noqa: E402
from docich.trading.strategy_lab import experiment_from_mapping  # noqa: E402

D = Decimal


def experiment(*, exit_threshold: str = "100000", experiment_id: str = "bt_test"):
    return experiment_from_mapping({
        "experiment_id": experiment_id,
        "name": "backtest fixture",
        "thesis": "deterministic fixture",
        "entry_rules": [{
            "rule_id": "entry",
            "combine": "all",
            "conditions": [{"feature": "return_bps", "op": ">=", "threshold": "-100000", "lookback": 2}],
        }],
        "exit_rules": [{
            "rule_id": "exit",
            "combine": "all",
            "conditions": [{"feature": "pnl_bps", "op": ">=", "threshold": exit_threshold}],
        }],
    })


def rows(closes, *, volumes=None, start_ts=0):
    volumes = volumes or ["1"] * len(closes)
    result = []
    for index, close in enumerate(closes):
        close_d = D(str(close))
        low = min(close_d, D("99"))
        high = max(close_d, D("101"))
        result.append([start_ts + index * BAR_MS, "100", str(high), str(low), str(close_d), str(volumes[index])])
    return result


def period_stats(trades):
    return summarize_trades(trades)


def trade(symbol, net, day, *, gross=None, cost="0"):
    net_d = D(str(net))
    gross_d = D(str(gross if gross is not None else net))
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
        gross_bps=gross_d,
        cost_bps=D(str(cost)),
        net_bps=net_d,
        forced_close=False,
        settle_date=day,
    )


def stats_for_gate(*, scope_symbols=("BTC/JPY",), trades=30, days=10, net="20", oos_trades=5, oos_net="1"):
    rows_out = []
    positive_days = [f"2026-01-{index:02d}" for index in range(1, days + 1)]
    per_symbol = trades // len(scope_symbols)
    for symbol_index, symbol in enumerate(scope_symbols):
        for index in range(per_symbol):
            rows_out.append(trade(symbol, net, positive_days[index % days]))
    is_stats = summarize_trades(rows_out)
    oos_rows = [trade(scope_symbols[0], oos_net, "2026-02-01") for _ in range(oos_trades)]
    oos_stats = summarize_trades(oos_rows)
    return is_stats, oos_stats


def gates_for(*, scope="common", is_stats, oos_stats, stress_mean="0", bootstrap="1", best_removed="0"):
    stress = summarize_trades([trade("BTC/JPY", stress_mean, "2026-01-01")])
    return evaluate_gates(
        scope=scope,
        is_stats=is_stats,
        oos_stats=oos_stats,
        spread_2x_stats=stress,
        bootstrap_lower_bps=D(str(bootstrap)),
        best_day_removed_mean_bps=D(str(best_removed)),
    )


def test_replay_frame_injects_bar_close_and_never_includes_future_bars():
    data = rows([100 + index for index in range(31)])
    bars = normalize_bars(data)
    frame = replay_frame("BTC/JPY", bars, 29)
    assert len(frame.closes) == HISTORY_LIMIT == 25
    assert frame.timestamps[0] == bars[5].ts_ms / 1000
    assert frame.timestamps[-1] == bars[29].ts_ms / 1000
    assert bars[30].ts_ms / 1000 not in frame.timestamps
    assert frame.last_price == bars[29].close
    # now is the close of bar 29; the frame is neither stale nor future-dated.
    assert frame.as_of <= bars[29].ts_ms / 1000 + 300


def test_replay_frame_active_fraction_uses_past_volumes():
    volumes = ["1"] * 6 + ["0", "1"] * 12 + ["1"]
    data = rows([100] * 31, volumes=volumes)
    bars = normalize_bars(data)
    frame = replay_frame("BTC/JPY", bars, 29)
    # The frame has the newest 25 bars; active_bar_fraction looks at its newest
    # 24, twelve of which are positive in this fixture.
    assert active_bar_fraction(frame) == D("0.5")


def test_replay_frame_matches_generic_frame_constructor():
    data = rows([100 + index for index in range(31)])
    bars = normalize_bars(data)
    end_index = 29
    actual = replay_frame("BTC/JPY", bars, end_index)
    window = bars[end_index - HISTORY_LIMIT + 1:end_index + 1]
    expected = frame_from_ohlcv(
        "BTC/JPY",
        [bar.ohlcv_row() for bar in window],
        timeframe="5m",
        now=bars[end_index].ts_ms / 1000.0 + 300,
        min_bars=HISTORY_LIMIT,
    )
    assert actual == expected


def test_entry_scan_cache_reuses_identical_deterministic_simulation(monkeypatch):
    spec = experiment()
    base = [100] * 25 + [99.8, 100, 101] * 10
    original = backtest_module.scan_experiment_entries
    calls = []

    def counting(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(backtest_module, "scan_experiment_entries", counting)
    cache = {}
    first = simulate_symbol(
        rows(base), spec, symbol="BTC/JPY", spread_bps="20", entry_scan_cache=cache
    )
    first_scan_count = len(calls)
    assert first_scan_count > 0
    assert cache
    calls.clear()
    second = simulate_symbol(
        rows(base), spec, symbol="BTC/JPY", spread_bps="20", entry_scan_cache=cache
    )
    assert second == first
    assert calls == []


def test_entry_scan_cache_hit_does_not_rebuild_replay_frame(monkeypatch):
    spec = experiment_from_mapping({
        "experiment_id": "bt_no_entry",
        "name": "backtest no-entry fixture",
        "thesis": "cache-hit frame construction regression fixture",
        "entry_rules": [{
            "rule_id": "entry",
            "combine": "all",
            "conditions": [{"feature": "return_bps", "op": ">=", "threshold": "100000", "lookback": 2}],
        }],
        "exit_rules": [{
            "rule_id": "exit",
            "combine": "all",
            "conditions": [{"feature": "pnl_bps", "op": ">=", "threshold": "100"}],
        }],
    })
    data = rows([100] * 40)
    cache = {}
    first = simulate_symbol(data, spec, symbol="BTC/JPY", spread_bps="20", entry_scan_cache=cache)
    assert cache and set(cache.values()) == {None}

    real_frame = backtest_module.MarketFrame
    frame_calls = []

    def counting_frame(*args, **kwargs):
        frame_calls.append(1)
        return real_frame(*args, **kwargs)

    monkeypatch.setattr(backtest_module, "MarketFrame", counting_frame)
    second = simulate_symbol(data, spec, symbol="BTC/JPY", spread_bps="20", entry_scan_cache=cache)
    assert second == first
    assert frame_calls == []


def test_simulate_symbol_rolling_activity_matches_liquidity_threshold():
    spec = experiment()
    closes = [100] * 30

    def cache_for(positive_count):
        volumes = ["0"] * len(closes)
        for index in range(1, positive_count + 1):
            volumes[index] = "1"
        cache = {}
        simulate_symbol(
            rows(closes, volumes=volumes), spec, symbol="BTC/JPY", spread_bps="20",
            entry_scan_cache=cache,
        )
        return cache

    # At the first eligible bar the frame contains indices 0..24 and the
    # liquidity check inspects the newest 24 volumes (indices 1..24).
    assert cache_for(12)[24] == "entry"
    # A blocked bar never reaches the entry scan, so it has no memoized rule.
    assert 24 not in cache_for(11)


def test_v4_limit_is_half_spread_below_close_and_fill_has_maker_rebate():
    limit = maker_limit_price(D("100"), D("20"))
    assert limit == D("99.900")
    assert maker_fill_price(limit) == D("99.900") * (D("1") - D("0.0002"))


def test_v4_fills_only_when_next_close_is_strictly_below_limit():
    spec = experiment()
    base = [100] * 25 + [99.89] + [100] * 4
    trades, low_touches, low_only, timed_out = simulate_symbol(
        rows(base), spec, symbol="BTC/JPY", spread_bps="20"
    )
    assert timed_out is False
    assert len(trades) == 1
    assert trades[0].entry_reference_price == D("99.900")
    assert trades[0].entry_price == maker_fill_price(D("99.900"))
    assert low_touches == 1
    assert low_only == 0


def test_v4_equal_close_does_not_fill_and_order_expires_after_two_bars():
    spec = experiment()
    # Signal on bar 24.  The next two closes equal the 99.9 limit, so neither
    # can fill; the third close is below it but is already outside the TTL.
    fixture = []
    for index, close in enumerate([100] * 25 + [99.9, 99.9, 99.8, 99.8]):
        row = rows([close], start_ts=index * BAR_MS)[0]
        if index in {25, 26}:
            row[3] = "99.9"  # exactly the limit: observable, but not a strict low touch
        fixture.append(row)
    trades, low_touches, low_only, timed_out = simulate_symbol(
        fixture, spec, symbol="BTC/JPY", spread_bps="20"
    )
    assert timed_out is False
    assert trades == ()
    assert low_only == 0


def test_v4_low_touch_is_reference_only_and_not_a_fill():
    spec = experiment()
    fixture = []
    for index, close in enumerate([100] * 25 + [100, 100, 100]):
        row = rows([close], start_ts=index * BAR_MS)[0]
        if index in {25, 26}:
            row[3] = "99.8"  # low < 99.9, while close stays at 100
        fixture.append(row)
    trades, low_touches, low_only, timed_out = simulate_symbol(
        fixture, spec, symbol="BTC/JPY", spread_bps="20"
    )
    assert timed_out is False
    assert trades == ()
    assert low_touches == 1
    assert low_only == 1


def test_forced_close_is_marked_and_included_in_trades():
    spec = experiment(exit_threshold="100000")
    trades, _low_touches, _low_only, _timed_out = simulate_symbol(
        rows([100] * 25 + [99.89] + [100] * 4),
        spec,
        symbol="BTC/JPY",
        spread_bps="20",
    )
    assert len(trades) == 1
    assert trades[0].forced_close is True
    assert trades[0].exit_rule_id == "forced_close"




def test_exit_scan_uses_cost_inclusive_sell_price():
    spec = experiment(exit_threshold="-100000")
    trades, _low_touches, _low_only, _timed_out = simulate_symbol(
        rows([100] * 25 + [99.89] + [100] * 4),
        spec,
        symbol="BTC/JPY",
        spread_bps="20",
    )
    assert len(trades) == 1
    assert trades[0].forced_close is False
    assert trades[0].exit_rule_id == "exit"
    assert trades[0].exit_price == sell_execution_price(D("100"), D("20"))

def test_v3_buy_and_sell_cost_signs_are_conservative():
    close = D("100")
    assert v3_buy_execution_price(close, D("20")) == close * (D("1") + D("0.001")) * (D("1") + D("0.0012"))
    assert sell_execution_price(close, D("20")) == close * (D("1") - D("0.001")) * (D("1") - D("0.0012"))
    # Spreads below 10 bps still use the conservative five-bps minimum leg.
    assert v3_buy_execution_price(close, D("2")) == close * (D("1") + D("0.0005")) * (D("1") + D("0.0012"))
    assert sell_execution_price(close, D("2")) == close * (D("1") - D("0.0005")) * (D("1") - D("0.0012"))
    assert v3_buy_execution_price(close, D("20")) > close
    assert sell_execution_price(close, D("20")) < close


def test_spread_proxy_priority_floor_and_nearest_rank_percentile():
    assert percentile_75_nearest_rank(["10", "20", "30", "40"]) == D("30")
    assert resolve_proxy_spread_bps(book_top_medians=["1"] * 200) == (D("2"), "book_top_5m")
    assert resolve_proxy_spread_bps(book_top_medians=["30"] * 200, paper_fill_spreads=["50"]) == (D("30"), "book_top_5m")
    assert resolve_proxy_spread_bps(paper_fill_spreads=["25"]) == (D("25"), "paper_fills")
    assert resolve_proxy_spread_bps() == (D("20"), "fixed_fallback")


def test_sparse_book_top_spread_is_conservative_but_never_hidden():
    assert resolve_proxy_spread_bps(book_top_medians=["1"]) == (D("20"), "book_top_5m_sparse")
    assert resolve_proxy_spread_bps(book_top_medians=["1"], paper_fill_spreads=["50"]) == (D("50"), "book_top_5m_sparse")
    assert resolve_proxy_spread_bps(book_top_medians=["30"], paper_fill_spreads=["2"]) == (D("30"), "book_top_5m_sparse")
    assert resolve_proxy_spread_bps(book_top_medians=["1"] * 199)[1] == "book_top_5m_sparse"
    assert resolve_proxy_spread_bps(book_top_medians=["1"] * 200)[1] == "book_top_5m"
    assert resolve_proxy_spread_bps(
        book_top_medians=["bad"] * 199 + ["1"],
    ) == (D("20"), "book_top_5m_sparse")
    assert resolve_proxy_spread_bps(
        book_top_medians=["-1"] * 199 + ["1"],
    ) == (D("20"), "book_top_5m_sparse")


def test_store_proxy_sparse_book_rows_use_conservative_floor(tmp_path):
    ts_ms = day_start_ms("2026-12-01")
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        store.record_book_top("BTC/JPY", ts_ms, "1")
        assert store_proxy_spread_bps(store, "BTC/JPY", reference_ts_ms=ts_ms) == (D("20"), "book_top_5m_sparse")
        assert store_proxy_spread_bps(
            store, "BTC/JPY", reference_ts_ms=ts_ms, paper_fill_spreads=["50"],
        ) == (D("50"), "book_top_5m_sparse")


def test_bootstrap_is_deterministic_and_seed_depends_on_experiment_id():
    days = {f"2026-01-{day:02d}": D("1" if day % 3 else "-2") for day in range(1, 13)}
    first = bootstrap_day_block_lower_bound(days, "exp-a", iterations=200)
    second = bootstrap_day_block_lower_bound(days, "exp-a", iterations=200)
    third = bootstrap_day_block_lower_bound(days, "exp-b", iterations=200)
    assert first == second
    assert bootstrap_seed("exp-a") != bootstrap_seed("exp-b")
    # Discrete daily means can coincidentally produce the same order statistic;
    # the contract is that the underlying deterministic seed is not reused.
    assert isinstance(third, Decimal)
    assert bootstrap_day_block_lower_bound(days, "exp-a", iterations=BOOTSTRAP_ITERATIONS) is not None


def test_g1_common_profit_concentration_boundary_60_percent_passes():
    # 18 BTC trades x +20 versus 12 ETH trades x +20 is exactly 60 percent.
    rows_out = [trade("BTC/JPY", "20", f"2026-01-{(index % 10) + 1:02d}") for index in range(18)]
    rows_out += [trade("ETH/JPY", "20", f"2026-01-{(index % 10) + 1:02d}") for index in range(12)]
    is_stats = summarize_trades(rows_out)
    oos_stats = summarize_trades([trade("BTC/JPY", "1", "2026-02-01") for _ in range(5)])
    gates = gates_for(is_stats=is_stats, oos_stats=oos_stats)
    assert gates[0].gate == "G1"
    assert gates[0].passed is True


def test_g1_common_profit_concentration_above_60_percent_fails():
    rows_out = [trade("BTC/JPY", "61", "2026-01-01") for _ in range(18)]
    rows_out += [trade("ETH/JPY", "39", "2026-01-01") for _ in range(12)]
    # Spread the rows over ten distinct settlement days without changing the
    # symbol totals: pair a positive day with a tiny offsetting loss.
    rows_out = []
    for index in range(10):
        rows_out.extend([
            trade("BTC/JPY", "61", f"2026-01-{index + 1:02d}"),
            trade("BTC/JPY", "0", f"2026-01-{index + 1:02d}"),
            trade("ETH/JPY", "39", f"2026-01-{index + 1:02d}"),
            trade("ETH/JPY", "1", f"2026-01-{index + 1:02d}"),
        ])
    is_stats = summarize_trades(rows_out)
    _oos = summarize_trades([trade("BTC/JPY", "1", "2026-02-01") for _ in range(5)])
    gates = gates_for(is_stats=is_stats, oos_stats=_oos)
    assert gates[0].passed is False
    assert gates[0].reason_code == "backtest_reject:G1"


def test_g1_symbol_scope_uses_12_trades_and_8_days_boundary():
    is_stats, oos_stats = stats_for_gate(scope_symbols=("BTC/JPY",), trades=12, days=8, net="20")
    gates = gates_for(scope="symbol", is_stats=is_stats, oos_stats=oos_stats)
    assert gates[0].passed is True
    weak = summarize_trades(is_stats.symbol_net_bps and [trade("BTC/JPY", "20", "2026-01-01") for _ in range(11)])
    gates = gates_for(scope="symbol", is_stats=weak, oos_stats=oos_stats)
    assert gates[0].passed is False


def test_g2_to_g6_boundary_values():
    is_stats, oos_stats = stats_for_gate(net="10")
    gates = gates_for(scope="symbol", is_stats=is_stats, oos_stats=oos_stats, stress_mean="0", bootstrap="0.000001", best_removed="0")
    assert [gate.passed for gate in gates] == [True] * 6
    gates = gates_for(scope="symbol", is_stats=is_stats, oos_stats=oos_stats, stress_mean="-0.1", bootstrap="0", best_removed="-0.1")
    assert gates[1].passed is True  # exactly +10 is acceptable
    assert gates[2].passed is False  # lower bound must be strictly positive
    assert gates[3].passed is False
    assert gates[4].passed is False


def test_g6_requires_at_least_five_oos_trades():
    is_stats, _oos_stats = stats_for_gate(net="20")
    insufficient = summarize_trades([trade("BTC/JPY", "100", "2026-02-01") for _ in range(4)])
    gates = gates_for(is_stats=is_stats, oos_stats=insufficient)
    assert gates[5].passed is False
    assert gates[5].reason_code == "backtest_reject:G6"
    assert gates[5].detail == "oos_insufficient"
    negative = summarize_trades([trade("BTC/JPY", "-1", "2026-02-01") for _ in range(5)])
    gates = gates_for(is_stats=is_stats, oos_stats=negative)
    assert gates[5].passed is False
    assert gates[5].detail == ""


def test_run_backtest_reports_unavailable_below_44_complete_days(tmp_path):
    day = "2026-12-01"
    start = day_start_ms(day)
    sparse = []
    for index in range(43):
        ts = start + index * 86400 * 1000
        sparse.append([ts, "100", "101", "99", "100", "1"])
    result = run_backtest(experiment(), {"BTC/JPY": sparse}, scope="symbol", include_v3_comparison=False)
    assert result.decision == "unavailable"
    assert result.reason_code == "backtest_unavailable"
    assert result.gate_allows_candidate is True


def test_run_backtest_timeout_is_reported_without_partial_results():
    ticks = iter([0.0] + [999.0] * 20)
    result = run_backtest(
        experiment(),
        {"BTC/JPY": rows([100] * 30)},
        scope="symbol",
        timeout_s=120,
        clock=lambda: next(ticks),
        include_v3_comparison=False,
    )
    assert result.decision == "timeout"
    assert result.reason_code == "backtest_timeout"
    assert result.gate_allows_candidate is True
    assert result.trades == ()


def test_facts_rounding_and_oos_nondisclosure():
    assert round_bps_for_facts("12.5") == 15
    assert round_bps_for_facts("-12.5") == -15  # Decimal ROUND_HALF_UP is away from zero
    assert round_rate_for_facts("0.625") == 0.65
    raw = {
        "experiment_id": "btc_261205a",
        "symbol": "BTC/JPY",
        "scope": "symbol",
        "decision": "rejected",
        "reason_code": "backtest_reject:G2",
        "is_days": 60,
        "internal_secret_numeric": 12345,
        "rounded": {
            "trades": 30,
            "settled_days": 10,
            "gross_mean_bps": 12.4,
            "cost_mean_bps": 7.6,
            "net_mean_bps": 4.9,
            "win_rate": 0.626,
            "bootstrap_ok": True,
            "best_day_removed_ok": False,
            "spread_2x_ok": True,
            "unapproved": "drop-me",
        },
        "oos": {
            "decision": "oos_insufficient",
            "reason_code": "oos_insufficient",
            "trades": 4,
            "net_mean_bps": 200,
        },
        "trades": [{"secret": "individual trade"}],
    }
    entry = facts_entry(raw)
    assert entry["rounded"]["gross_mean_bps"] == 10
    assert entry["rounded"]["cost_mean_bps"] == 10
    assert entry["rounded"]["net_mean_bps"] == 5
    assert entry["rounded"]["win_rate"] == 0.65
    assert "unapproved" not in entry["rounded"]
    assert entry["oos"] == {"decision": "oos_insufficient", "reason_code": "oos_insufficient"}
    assert "trades" not in entry
    assert "internal_secret_numeric" not in entry
    payload = facts_payload([raw] * 8)
    assert payload["schema_version"] == 1
    assert len(payload["entries"]) == 6




def test_run_backtest_accepts_a_profitable_symbol_scope_fixture():
    # 44 contiguous complete UTC days exercise the shortened-IS path (30 IS
    # days plus 14 OOS days).  The repeating pullback is deep enough to fill
    # the v4 maker order and still survives the doubled-spread stress run.
    start = day_start_ms("2026-10-01")
    closes = [[100, 99.75, 101][index % 3] for index in range(44 * 288)]
    result = run_backtest(
        experiment(exit_threshold="0"),
        {"BTC/JPY": rows(closes, start_ts=start)},
        scope="symbol",
        spread_bps="20",
        bootstrap_iterations=200,
        include_v3_comparison=True,
    )
    assert result.decision == "accepted"
    assert result.reason_code is None
    assert result.gate_allows_candidate is True
    assert result.is_days == 30
    assert result.oos_days == 14
    assert result.is_stats.trades >= 12
    assert result.oos_stats.trades >= 5
    assert [gate.passed for gate in result.gates] == [True] * 6
    assert result.spread_2x_stats.trades == result.is_stats.trades
    assert result.comparison_v3_stats is not None
    assert len(result.is_trades) == result.is_stats.trades
    assert len(result.oos_trades) == result.oos_stats.trades




def test_run_store_backtest_uses_only_complete_days_and_book_top_spread(tmp_path):
    base = date(2026, 10, 1)
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        for day_index in range(44):
            day = (base + timedelta(days=day_index)).isoformat()
            start = day_start_ms(day)
            closes = [[100, 99.75, 101][(day_index * 288 + index) % 3] for index in range(288)]
            store.store_day("BTC/JPY", day, rows(closes, start_ts=start))
        # An incomplete trailing day is evidence for a later refetch and must
        # not move T or enter the replay.
        incomplete = base + timedelta(days=44)
        incomplete_start = day_start_ms(incomplete.isoformat())
        store.store_day("BTC/JPY", incomplete.isoformat(), rows([100] * 287, start_ts=incomplete_start))
        last_complete_start = day_start_ms((base + timedelta(days=43)).isoformat())
        for offset in range(200):
            store.record_book_top("BTC/JPY", last_complete_start - offset * BAR_MS, "20")
        result = run_store_backtest(
            store,
            experiment(exit_threshold="0"),
            ["BTC/JPY"],
            scope="symbol",
            include_v3_comparison=False,
            bootstrap_iterations=100,
        )
    assert result.decision == "accepted"
    assert result.is_days == 30
    assert result.oos_days == 14
    assert result.oos_range == ("2026-10-31", "2026-11-13")  # inclusive last day, like make_replay_window
    assert result.spread_sources["BTC/JPY"] == "book_top_5m"
    assert result.spread_bps["BTC/JPY"] == D("20")


def test_run_store_backtest_bounds_paper_fill_spread_evidence_to_replay_end(tmp_path):
    base = date(2026, 10, 1)
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        for day_index in range(44):
            day = (base + timedelta(days=day_index)).isoformat()
            store.store_day("BTC/JPY", day, rows([100] * 288, start_ts=day_start_ms(day)))
        last_day = base + timedelta(days=43)
        last_bar_start = day_start_ms(last_day.isoformat()) + 287 * BAR_MS
        replay_end_s = (last_bar_start + BAR_MS) / 1000.0
        store.record_book_top("BTC/JPY", last_bar_start, "1")
        result = run_store_backtest(
            store,
            experiment(exit_threshold="0"),
            ["BTC/JPY"],
            scope="symbol",
            paper_fill_spread_samples={"BTC/JPY": [("30", replay_end_s - 1), ("50", replay_end_s)]},
            include_v3_comparison=False,
            bootstrap_iterations=100,
        )
        assert result.spread_bps["BTC/JPY"] == D("30")
        assert result.spread_sources["BTC/JPY"] == "book_top_5m_sparse"
        after_only = run_store_backtest(
            store,
            experiment(exit_threshold="0", experiment_id="bt_after_only"),
            ["BTC/JPY"],
            scope="symbol",
            paper_fill_spread_samples={"BTC/JPY": [("50", replay_end_s)]},
            include_v3_comparison=False,
            bootstrap_iterations=100,
        )
        assert after_only.spread_bps["BTC/JPY"] == D("20")
        assert after_only.spread_sources["BTC/JPY"] == "book_top_5m_sparse"


def test_cost_context_spread_extraction_ignores_legacy_and_malformed_rows():
    assert spread_samples_from_cost_contexts([
        {"cost_context": {"spread_bps": "12.5"}},
        {"cost_context": {"spread_bps": "bad"}},
        {"cost_context": {}},
        {"legacy": True},
        {"spread_bps": "30"},
    ]) == (D("12.5"), D("30"))

def test_complete_store_rows_normalize_for_replay(tmp_path):
    # This small regression guard pins the OhlcvStore mapping shape consumed by
    # the pure engine; full daily-store behavior is covered in test_ohlcv_store.
    day = "2026-12-01"
    with OhlcvStore(tmp_path / "ohlcv.sqlite") as store:
        one = [day_start_ms(day), "100", "101", "99", "100", "1"]
        store.upsert_bars("BTC/JPY", [one])
        loaded = store.bars_for_day("BTC/JPY", day)
    bars = normalize_bars(loaded)
    assert len(bars) == 1
    assert bars[0].close == D("100")
    assert bars[0].utc_date == day


def _sparse_day_bars(day: str, count: int = 12) -> list[list[object]]:
    """A few contiguous bars at the start of one UTC day (date counting only)."""
    return rows([100] * count, start_ts=day_start_ms(day))


def test_run_backtest_unavailable_when_oos_window_lacks_complete_days():
    # 44 complete IS days (2026-09-17..2026-10-30), a 13-day hole, then a
    # single complete day (2026-11-13).  The relevant-day total is 45 (>=44)
    # but the 14-day OOS window holds only one complete day, so the symbol
    # must be unavailable instead of reaching G6 as oos_insufficient.
    complete_days = [date(2026, 9, 17) + timedelta(days=index) for index in range(44)]
    complete_days.append(date(2026, 11, 13))
    bars = [
        bar
        for day in complete_days
        for bar in _sparse_day_bars(day.isoformat())
    ]
    result = run_backtest(
        experiment(), {"BTC/JPY": bars}, scope="symbol", include_v3_comparison=False
    )
    assert result.decision == "unavailable"
    assert result.reason_code == "backtest_unavailable"
    assert result.gate_allows_candidate is True


def test_run_backtest_unavailable_when_is_days_below_thirty():
    # Only 43 complete days in total (29 IS + 14 OOS) already fails the
    # combined 44-day floor; this pins the boundary from the short side.
    complete_days = [date(2026, 9, 17) + timedelta(days=index) for index in range(29)]
    complete_days += [date(2026, 10, 16) + timedelta(days=index) for index in range(14)]
    bars = [
        bar
        for day in complete_days
        for bar in _sparse_day_bars(day.isoformat())
    ]
    result = run_backtest(
        experiment(), {"BTC/JPY": bars}, scope="symbol", include_v3_comparison=False
    )
    assert result.decision == "unavailable"
    assert result.reason_code == "backtest_unavailable"


def test_replay_frame_rejects_window_spanning_a_missing_day():
    day1 = day_start_ms("2026-12-01")
    day3 = day_start_ms("2026-12-03")  # 2026-12-02 is absent
    bars = normalize_bars(rows([100] * 24, start_ts=day1) + rows([100] * 24, start_ts=day3))
    try:
        replay_frame("BTC/JPY", bars, len(bars) - 1)
    except ValueError:
        pass
    else:
        raise AssertionError("replay_frame accepted a window spanning a data gap")


def test_simulate_symbol_skips_lookbacks_that_span_a_gap():
    spec = experiment(exit_threshold="0")
    pattern = [100, 99.75, 101]
    closes = [pattern[index % 3] for index in range(48)]
    contiguous = rows(closes, start_ts=day_start_ms("2026-12-01"))
    control_trades, _t, _o, _to = simulate_symbol(
        contiguous, spec, symbol="BTC/JPY", spread_bps="20"
    )
    assert control_trades != ()

    day1 = day_start_ms("2026-12-01")
    day3 = day_start_ms("2026-12-03")
    gapped = rows(closes[:24], start_ts=day1) + rows(closes[24:], start_ts=day3)
    trades, _t, _o, timed_out = simulate_symbol(
        gapped, spec, symbol="BTC/JPY", spread_bps="20"
    )
    # Every 25-bar lookback still contains the missing 2026-12-02, so no bar
    # is eligible for entry or exit evaluation at all.
    assert timed_out is False
    assert trades == ()


def test_run_backtest_ranges_span_union_of_per_symbol_windows():
    # BTC's last complete day is 2026-11-13, ETH's is 2026-11-12, so each
    # symbol derives a different T.  The reported ranges cover the union.
    btc_days = [date(2026, 10, 1) + timedelta(days=index) for index in range(44)]
    eth_days = [date(2026, 9, 30) + timedelta(days=index) for index in range(44)]
    bars = {
        "BTC/JPY": [bar for day in btc_days for bar in _sparse_day_bars(day.isoformat())],
        "ETH/JPY": [bar for day in eth_days for bar in _sparse_day_bars(day.isoformat())],
    }
    result = run_backtest(
        experiment(),
        bars,
        scope="common",
        spread_bps="20",
        include_v3_comparison=False,
        bootstrap_iterations=50,
    )
    assert result.is_range == ("2026-08-31", "2026-10-30")
    assert result.oos_range == ("2026-10-30", "2026-11-13")
