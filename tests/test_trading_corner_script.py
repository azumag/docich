from __future__ import annotations

import json
import datetime as dt
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402

from docich.trading.corner_script import (  # noqa: E402
    MAX_INTERVAL_FACT_FILLS,
    MAX_SEGMENT_CHARS,
    SEGMENT_KEYS,
    CornerScriptError,
    _condition_text,
    build_facts,
    build_next_prompt,
    covered_entry,
    build_prompt,
    generate_corner_script,
    generate_next_narration,
    merge_script_segments,
    parse_next_narration,
    parse_script,
    render_fallback,
)
from docich.trading.strategies import StrategyPolicy  # noqa: E402


def _write_status(trading_dir: Path, **overrides) -> None:
    trading_dir.mkdir(parents=True, exist_ok=True)
    status = {
        "worker_state": "paper_worker_idle",
        "snapshot_generated_at": 1000.0,
        "capital_reference": "10000",
        "deployed_reference": "3000",
        "open_positions": {"btc_jpy": "0.001", "eth_jpy": "0"},
        "eligible_symbols": ["btc_jpy", "eth_jpy"],
        "recent_fills": [
            {
                "fill_id": "paper:x",
                "symbol": "btc_jpy",
                "side": "buy",
                "amount": "0.001",
                "price": "10000000",
                "quote": "btc_jpy",
                "filled_at": 990.0,
                "reason_code": "momentum_breakout",
            }
        ],
        "skipped_reason_codes": ["correlated_exposure"],
        "skipped_decisions": [
            {"symbol": "xrp_jpy", "side": "buy", "reason_code": "below_min_amount"}
        ],
        "signal_summary": {
            "candidate_count": 2,
            "candidate_reason_codes": ["momentum_breakout"],
        },
        "market_freshness": {
            "btc_jpy": {"quality": "fresh"},
            "eth_jpy": {"quality": "stale"},
        },
    }
    status.update(overrides)
    (trading_dir / "status.json").write_text(json.dumps(status), encoding="utf-8")
    (trading_dir / "market_cache.json").write_text(
        json.dumps({"symbols": {"btc_jpy": {"closes": [1, 2, 3, 4]}}}), encoding="utf-8"
    )


def _write_paper_fills(trading_dir: Path) -> Path:
    db = trading_dir / "paper.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE paper_fills("
            "fill_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, amount TEXT, "
            "price TEXT, filled_at TEXT, reason_code TEXT)"
        )
        conn.execute(
            "INSERT INTO paper_fills VALUES(?,?,?,?,?,?,?)",
            ("fill-1", "BTC/JPY", "sell", "0.01", "100", "1000", ""),
        )
    return db


def test_build_facts_uses_status_policy_and_skip_context(tmp_path):
    _write_status(tmp_path)
    policy = StrategyPolicy(momentum_lookback=9, momentum_threshold_bps=Decimal("111"))
    facts = build_facts(tmp_path, now=1010.0, policy=policy)
    assert facts["capital_jpy"] == "10000"
    assert facts["deployed_jpy"] == "3000"
    assert facts["position_count"] == 1
    assert facts["open_positions_top"][0]["symbol"] == "btc_jpy"
    assert facts["candidate_count"] == 2
    assert facts["policy"]["momentum_lookback"] == 9
    assert facts["policy"]["momentum_threshold_bps"] == "111"
    assert facts["fresh_markets"] == 1
    assert facts["total_markets"] == 2
    assert "モメンタム上振れ" in facts["candidate_reasons"]
    assert facts["skipped_decisions"][0]["symbol"] == "xrp_jpy"
    assert facts["skipped_decisions"][0]["side_label"] == "買い"
    assert "performance" in facts


def test_build_facts_survives_missing_files(tmp_path):
    facts = build_facts(tmp_path, now=5.0)
    assert facts["capital_jpy"] == "?"
    assert facts["open_positions_top"] == []
    assert facts["policy"]["momentum_lookback"] == 6


def test_prompt_keeps_news_provenance_and_benchmark_caveat(tmp_path):
    prompt = build_prompt(build_facts(tmp_path, now=1010.0))
    assert "本文取得済みの事実と分析・見通しを区別" in prompt
    assert "見出しのみ・本文取得失敗" in prompt
    assert "見出しだけで短絡終了しない" in prompt
    assert "実績の目標値やバックテスト結果ではない" in prompt


def test_prompt_requires_interpretation_and_pnl_commentary(tmp_path):
    _write_status(tmp_path)
    prompt = build_prompt(build_facts(tmp_path, now=1010.0))
    assert "数字の読み上げ係ではありません" in prompt
    assert "累積損益" in prompt
    assert "区間の確定損益（前回説明から今回説明まで）" in prompt
    assert "軽いツッコミ" in prompt
    assert "損失なら言い訳せず" in prompt


@pytest.mark.parametrize("target", [None, *SEGMENT_KEYS])
def test_both_prompts_connect_meriken_to_paper_with_grounding_and_no_canned_quip(target):
    facts = {"capital_jpy": "10000", "research": {"news_items": []}}
    covered = ["損益比較は話し済みです"]
    prompts = [build_prompt(facts), build_next_prompt(facts, covered, target_key=target)]
    for prompt in prompts:
        assert "メリケンAI（アメリカ製AI）" in prompt
        assert "ひねくれた自信家" in prompt
        assert "一人称は「僕」" in prompt
        assert "アメリカンジョーク" in prompt
        assert "PAPERとLIVEの成績を解説する" in prompt
        assert "免責や前置きを毎スロット繰り返さない" in prompt
        assert "日本語のです・ます調" in prompt
        assert "以下の実データ(facts)だけを根拠" in prompt
        assert "存在しない数値・銘柄・ニュース・因果関係は絶対に作らない" in prompt
        assert "記録されたBOTの判断" in prompt
        assert "事実や不確実性を曲げず" in prompt
        assert "人格設定を相場・損益の根拠にしない" in prompt
        assert "話し済みの内容をジョークで言い換えて再利用しない" in prompt
        assert "定型の名乗り・決まり文句" in prompt
        assert '"capital_jpy": "10000"' in prompt
        for game_context in ("ソ連ゲーム91", "駒を落と", "対戦相手", "デッドライン", "順位", "Twitchコメント"):
            assert game_context not in prompt
    assert covered[0] in prompts[1]
    assert "【重複の禁止】" in prompts[1]
    assert "同じ切り口とみなし、もう一度話さない" in prompts[1]


def test_result_prompts_include_free_strategy_details_and_no_fabrication_rule():
    facts = {"capital_jpy": "10000", "research": {"news_items": []}}
    full = build_prompt(facts)
    targeted = build_next_prompt(facts, [], target_key="result")
    assert "候補名・family・phase・純損益" in full
    assert "e_value / blocks" in full
    assert "available=false または候補が空なら捏造せず" in full
    assert "【自由戦略の解説】" in targeted
    assert "name・family・phase・net_pnl_jpy" in targeted
    assert "stale=true などヘルス異常" in targeted
    assert "available=false または候補が空なら" in targeted


def test_free_strategy_fallback_explains_phase_health_and_promotion_state():
    facts = {"free_strategies": {
        "available": True,
        "experiments": [
            {"name": "alpha", "family": "momentum", "phase": "incubation",
             "net_pnl_jpy": "123", "stale": True},
            {"name": "beta", "family": "mean_reversion", "phase": "validate",
             "net_pnl_jpy": "-45", "stale": False},
        ],
        "promotion_candidate": {"e_value": 0.625, "blocks": 12},
    }}
    script = render_fallback(facts)
    text = script["result"]
    assert "alpha（momentum、incubationフェーズ）は純損益123円" in text
    assert "観測が古く健全性の確認が必要" in text
    assert "beta（mean_reversion、validateフェーズ）は純損益-45円" in text
    assert "昇格候補の評価値は0.625、ブロックは12です" in text


def test_live_fallback_is_a_single_natural_transition_without_verbose_disclaimer():
    script = render_fallback({"live": {"available": True, "realized_pnl_jpy": "10"}})
    assert script["live"].startswith("ここからは実取引の結果です。")
    assert "仮想資金の成績とは別物" not in script["live"]
    missing = render_fallback({"live": {"available": False}})["live"]
    assert missing.startswith("ここからは実取引の結果ですが")
    assert "仮想資金の成績とは分けて" not in missing


@pytest.mark.parametrize(
    ("research", "expected"),
    [
        (
            {
                "research_backend": "websearch_verified_body",
                "news_items": [{"title": "ETF flows", "summary": "検証済み本文抜粋", "source": "example.com"}],
            },
            "ニュース本文の取得状態: 検証済み本文",
        ),
        (
            {
                "research_backend": "google_news_wikipedia",
                "news_items": [{"title": "ETF flows", "summary": "RSS要約", "source": "Source A"}],
            },
            "ニュース本文の取得状態: 見出しとRSS要約のみ",
        ),
        (
            {"status": "failed", "news_items": []},
            "ニュース本文の取得状態: 取得失敗または対象なし",
        ),
    ],
)
def test_next_news_prompt_distinguishes_body_headline_and_failure(research, expected):
    prompt = build_next_prompt(
        {"capital_jpy": "10000", "research": research},
        target_key="news",
    )
    assert expected in prompt
    assert "この枠を省略せず" in prompt


def test_corner_facts_and_fallback_include_theoretical_comparison(tmp_path):
    now = dt.datetime(2026, 9, 11, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=9))).timestamp()
    _write_status(tmp_path)
    day_start = dt.datetime.fromtimestamp(
        now, tz=dt.timezone(dt.timedelta(hours=9))
    ).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    history = [
        {
            "timestamp": day_start + index * 300,
            "close": {0: "100", 1: "90", 2: "120"}.get(index, "110"),
        }
        for index in range(int((now - day_start) // 300))
    ]
    (tmp_path / "market_cache.json").write_text(
        json.dumps({
            "schema_version": 1,
            "symbols": {
                "btc_jpy": {
                    "fetched_at": now,
                    "data_as_of": now - 300,
                    "timeframe_s": 300,
                    "closes": ["100", "90", "120", "110"],
                    "history": history,
                }
            },
        }),
        encoding="utf-8",
    )

    facts = build_facts(tmp_path, now=now)
    benchmark = facts["performance"]["theoretical_benchmark"]
    assert benchmark["status"] == "ready"
    assert benchmark["best_symbol"] == "btc_jpy"
    fallback = render_fallback(facts)
    assert "理論値" in fallback["result"]


def test_render_fallback_is_deterministic_and_grounded(tmp_path):
    _write_status(tmp_path)
    facts = build_facts(tmp_path, now=1010.0)
    first = render_fallback(facts)
    assert first == render_fallback(facts)
    assert set(first) == set(SEGMENT_KEYS)
    assert "10,000" in first["result"]
    assert "btc_jpy" in first["result"]
    assert "xrp_jpy" not in first["result"]
    # The fixture intentionally has no PAPER fill ledger; fail closed instead of narrating a zero/known interval result.
    assert "評価待ち" in first["result"]
    assert "区間の確定損益（前回説明から今回説明まで）" not in first["result"]
    assert "戦略" in first["strategy"]
    assert all(isinstance(value, str) and value for value in first.values())
    assert sum(len(value) for value in first.values()) >= 500


def test_build_facts_includes_latest_improvement(tmp_path):
    _write_status(tmp_path)
    logs = tmp_path.parent / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "paper-corner-improve-2026-09-11.log").write_text(
        json.dumps({
            "changed": True,
            "status": "improved",
            "policy": {
                "momentum_lookback": 5,
                "momentum_threshold_bps": "150",
                "mean_reversion_lookback": 10,
                "mean_reversion_z": "-1.8",
                "max_notional_fraction": "0.12",
            },
        }) + "\n",
        encoding="utf-8",
    )
    facts = build_facts(tmp_path, now=1010.0)
    assert facts["improvement"]["status"] == "improved"
    assert facts["improvement"]["changed"] is True
    assert facts["improvement"]["policy"]["momentum_lookback"] == 5
    assert "focus" in facts
    assert "improvement" in facts


def test_parse_script_accepts_fenced_and_partial_output():
    good = '```json\n{"corner":"a","strategy":"b","result":"c","improve":"d"}\n```'
    assert parse_script(good) == {
        "corner": "a", "strategy": "b", "result": "c", "improve": "d"
    }
    prose = '前置きです。\n{"corner":"a","strategy":"b","result":"c","improve":"d"}\n以上です。'
    assert parse_script(prose)["corner"] == "a"
    assert parse_script(
        '{"corner":"a","strategy":"b","result":"c","improve":"d","extra":"x"}'
    ) == {"corner": "a", "strategy": "b", "result": "c", "improve": "d"}
    truncated = parse_script(
        '{"corner":"' + "あ" * (MAX_SEGMENT_CHARS + 50) + '","strategy":"b","result":"c","improve":"d"}'
    )
    assert len(truncated["corner"]) == MAX_SEGMENT_CHARS
    # Partial output keeps the usable segments instead of failing the script.
    assert parse_script('{"corner":"a"}') == {"corner": "a"}
    assert parse_script('{"corner":"a","strategy":"","result":"c"}') == {
        "corner": "a", "result": "c"
    }
    with pytest.raises(CornerScriptError):
        parse_script("not json")
    with pytest.raises(CornerScriptError):
        parse_script('{"news_analysis":"x","improvement_hints":[]}')


def test_merge_script_segments_fills_missing_from_fallback():
    fallback = {key: f"F:{key}" for key in SEGMENT_KEYS}
    merged = merge_script_segments(fallback, {"chart": "A:chart", "strategy": "A:strategy"})
    assert set(merged) == set(SEGMENT_KEYS)
    assert merged["chart"] == "A:chart"
    assert merged["strategy"] == "A:strategy"
    assert merged["corner"] == "F:corner"
    assert merged["improve"] == "F:improve"


def test_generate_falls_back_when_ai_disabled(tmp_path, monkeypatch):
    _write_status(tmp_path)
    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    result = generate_corner_script(None, trading_dir=tmp_path, agents="opencode:x", now=1010.0)
    assert result["source"] == "fallback"
    assert result["reason"] == "real-ai-disabled"
    assert set(result["segments"]) == set(SEGMENT_KEYS)


def test_generate_dry_run_never_calls_ai(tmp_path):
    _write_status(tmp_path)
    result = generate_corner_script(
        None, trading_dir=tmp_path, agents="opencode:x", dry_run=True, now=1010.0
    )
    assert result["source"] == "fallback"
    assert result["reason"] == "dry-run"
    assert set(result["segments"]) == set(SEGMENT_KEYS)


_TIMEFRAME_FACTS = {
    "symbol": "btc_jpy",
    "generated_at": 1010.0,
    "timeframes": [
        {
            "timeframe": "1d",
            "label": "日足",
            "bars": 22,
            "trend": "上昇",
            "range_change_pct": 4.2,
            "momentum_pct": 1.1,
            "bb_upper": "110",
            "bb_lower": "90",
            "bb_position": 0.85,
            "bb_phrase": "バンド上限寄り",
            "high": "112",
            "low": "88",
            "last_close": "109",
            "stale": False,
        },
        {
            "timeframe": "1m",
            "label": "1分足",
            "bars": 60,
            "trend": "下降",
            "range_change_pct": -0.4,
            "momentum_pct": -0.2,
            "bb_upper": "110",
            "bb_lower": "108",
            "bb_position": 0.1,
            "bb_phrase": "バンド下限寄り",
            "high": "111",
            "low": "107",
            "last_close": "108.2",
            "stale": False,
        },
    ],
    "fill_timeframes": [
        {
            "symbol": "eth_jpy",
            "side": "sell",
            "price": "200",
            "filled_at": 990.0,
            "timeframes": [
                {
                    "timeframe": "1h",
                    "label": "1時間足",
                    "bars": 48,
                    "trend": "上昇",
                    "range_change_pct": 1.5,
                    "momentum_pct": 0.6,
                    "bb_upper": "210",
                    "bb_lower": "190",
                    "bb_position": 0.7,
                    "bb_phrase": "バンド上限寄り",
                    "stale": False,
                }
            ],
        }
    ],
}


def test_build_facts_and_prompt_include_multi_timeframe_walk(tmp_path):
    _write_status(tmp_path)
    facts = build_facts(tmp_path, now=1010.0, timeframes=_TIMEFRAME_FACTS)
    assert facts["timeframes"][0]["label"] == "日足"
    assert facts["fill_timeframes"][0]["symbol"] == "eth_jpy"
    prompt = build_prompt(facts)
    assert "時間足チャートの解説" in prompt
    assert "次の12キー" in prompt
    assert "- chart:" in prompt
    assert "- fills:" in prompt
    assert "- review:" in prompt
    assert "ボリンジャーバンド" in prompt


def test_build_facts_without_timeframes_stays_empty(tmp_path):
    _write_status(tmp_path)
    facts = build_facts(tmp_path, now=1010.0)
    assert facts["timeframes"] == []
    assert facts["fill_timeframes"] == []


def test_render_fallback_chart_is_grounded_or_honest(tmp_path):
    _write_status(tmp_path)
    grounded = render_fallback(build_facts(tmp_path, now=1010.0, timeframes=_TIMEFRAME_FACTS))
    assert "日足" in grounded["chart"]
    assert "1分足" in grounded["chart"]
    assert "eth_jpy" in grounded["chart"]
    assert "高値づかみ" in grounded["chart"]
    honest = render_fallback(build_facts(tmp_path, now=1010.0))
    assert "取得" in honest["chart"]
    assert set(grounded) == set(SEGMENT_KEYS)


def test_parse_script_treats_chart_segment_as_optional():
    four = '{"corner":"a","strategy":"b","result":"c","improve":"d"}'
    parsed = parse_script(four)
    assert set(parsed) == {"corner", "strategy", "result", "improve"}
    five = ('{"corner":"a","strategy":"b","result":"c","improve":"d",'
            '"chart":"1分足は上昇です"}')
    assert parse_script(five)["chart"] == "1分足は上昇です"
    blank = ('{"corner":"a","strategy":"b","result":"c","improve":"d","chart":"  "}')
    assert "chart" not in parse_script(blank)


def test_render_fallback_new_segments_are_grounded():
    facts = {
        "policy": {},
        "capital_jpy": "10000",
        "deployed_jpy": "0",
        "position_count": 1,
        "recent_fills": [
            {
                "symbol": "btc_jpy",
                "side": "buy",
                "amount": "0.001",
                "price": "100",
                "reason_code": "momentum_breakout",
                "signal": {
                    "kind": "builtin_entry",
                    "conditions": [
                        {"feature": "return_bps", "observed": "320", "threshold": "150",
                         "op": ">=", "lookback": 6}
                    ],
                },
            }
        ],
        "round_trips": [
            {
                "symbol": "btc_jpy",
                "entry_reason": "momentum_breakout",
                "exit_reason": "take_profit",
                "realized_jpy": "12",
                "hold_sec": 600,
                "entry_signal": {"conditions": [
                    {"feature": "return_bps", "observed": "320", "threshold": "150",
                     "op": ">=", "lookback": 6}
                ]},
                "exit_signal": {"conditions": [
                    {"feature": "pnl_bps", "observed": "120", "threshold": "100", "op": ">="}
                ]},
            }
        ],
        "research": {"news_items": [{"title": "A", "source": "X"}, {"title": "B", "source": "Y"}]},
    }
    fallback = render_fallback(facts)
    assert set(fallback) == set(SEGMENT_KEYS)
    # The fill explanation names the indicator in plain language and its
    # meaning, not the raw feature code, while keeping the real numbers.
    assert "return_bps" not in fallback["fills"]
    assert "直近の値上がり率" in fallback["fills"] and "150" in fallback["fills"]
    assert "値上がりの勢いが十分だった" in fallback["fills"]
    assert "反発の有無を次に見ます" in fallback["fills"]
    # News covers every available headline, not just one (by position; see
    # test_news_segment_explains_content_instead_of_reciting_title_and_source
    # for the "no verbatim recitation" contract).
    assert "1件目は" in fallback["news"] and "2件目は" in fallback["news"]
    # The review ties the round trip to its entry/exit grounds.
    assert "btc_jpy" in fallback["review"] and "12" in fallback["review"]
    assert "正しかった" in fallback["review"] or "利益" in fallback["review"]
    assert "根拠が再現した結果か" in fallback["review"]


@pytest.mark.parametrize(
    ("realized", "expected", "forbidden"),
    [
        ("12", "12円の利益", "損失"),
        ("-8", "-8円の損失", "損益なし"),
        ("0", "0円の損益なし", "損失"),
        (None, "損益は記録不明", "None円"),
        ("not-a-number", "損益は記録不明", "損失"),
        (True, "損益は記録不明", "損失"),
        (float("nan"), "損益は記録不明", "損失"),
        (float("inf"), "損益は記録不明", "損失"),
    ],
)
def test_review_fallback_distinguishes_zero_and_unknown_pnl(realized, expected, forbidden):
    fallback = render_fallback(
        {
            "policy": {},
            "research": {},
            "round_trips": [
                {
                    "symbol": "btc_jpy",
                    "entry_reason": "momentum_breakout",
                    "exit_reason": "take_profit",
                    "realized_jpy": realized,
                    "hold_sec": 60,
                }
            ],
        }
    )
    assert expected in fallback["review"]
    assert forbidden not in fallback["review"]


def test_render_fallback_without_news_is_honest():
    fallback = render_fallback({"policy": {}, "research": {}})
    assert "取得" in fallback["news"]
    assert "取得" in fallback["chart"]
    assert set(fallback) == set(SEGMENT_KEYS)


def test_generate_uses_injected_timeframe_facts_without_network(tmp_path):
    _write_status(tmp_path)
    result = generate_corner_script(
        None, trading_dir=tmp_path, agents="", now=1010.0, timeframe_facts=_TIMEFRAME_FACTS
    )
    assert result["source"] == "fallback"
    assert "日足" in result["segments"]["chart"]


def test_generate_merges_partial_ai_with_fallback(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    monkeypatch.setattr(
        corner_script,
        "generate_text",
        lambda *a, **k: '{"corner":"AI corner","chart":"AI chart"}',
    )
    result = generate_corner_script(
        object(),
        trading_dir=tmp_path,
        agents="opencode:x",
        now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result["source"] == "ai-partial"
    assert sorted(result["fallback_segments"]) == [
        "fills", "improve", "live", "news", "result", "review", "strategy"
    ]
    assert result["segments"]["corner"] == "AI corner"
    assert result["segments"]["chart"] == "AI chart"
    # The missing segments keep the grounded deterministic text.
    assert result["segments"]["strategy"]
    assert result["segments"]["review"]
    assert set(result["segments"]) == set(SEGMENT_KEYS)


def test_condition_text_explains_meaning_not_just_the_raw_feature_code():
    # RSI at/above threshold ("overbought") must read as such, not just the
    # bare code name and comparison symbol.
    overbought = _condition_text({"conditions": [
        {"feature": "rsi", "observed": "78.4", "threshold": "70", "op": ">=", "lookback": 12},
    ]})
    assert "rsiが" not in overbought  # bare code name, not the plain-language label
    assert "買われすぎ" in overbought
    # Whole-valued readings: the fraction of an ordinary figure is not spoken.
    assert "RSI)が78で閾値70以上" in overbought
    assert "78.4" not in overbought
    assert "以上" in overbought  # natural-language op, not a bare ">=" symbol

    # The same feature at/below threshold ("oversold") must read the other way.
    oversold = _condition_text({"conditions": [
        {"feature": "rsi", "observed": "22.1", "threshold": "30", "op": "<=", "lookback": 12},
    ]})
    assert "売られすぎ" in oversold
    assert "以下" in oversold

    unknown = _condition_text({"conditions": [
        {"feature": "some_future_feature", "observed": "1", "threshold": "2", "op": ">="},
    ]})
    assert "some_future_feature" in unknown  # unknown features degrade gracefully

    ranged = _condition_text({"conditions": [
        {"feature": "volatility_bps", "observed": "55", "threshold": "20",
         "threshold_upper": "100", "op": "between", "lookback": 12},
    ]})
    assert "閾値20〜100bpsの範囲" in ranged
    assert "直近12本基準" in ranged


def test_news_segment_has_no_repeated_disclaimer():
    fallback = render_fallback({
        "policy": {},
        "research": {"news_items": [
            {"title": "A", "source": "X"},
            {"title": "B", "source": "Y"},
        ]},
    })
    # Every item is addressed (by position), without reciting the raw title
    # text or the outlet name aloud (see test_news_segment_explains_content).
    assert "1件目は" in fallback["news"] and "2件目は" in fallback["news"]
    assert "A" not in fallback["news"] and "B" not in fallback["news"]
    assert "X" not in fallback["news"] and "Y" not in fallback["news"]
    assert "見出しの段階" not in fallback["news"]
    assert fallback["news"].count("事実と推測") == 0


def test_news_segment_explains_content_instead_of_reciting_title_and_source():
    """Do not read the headline verbatim or name the outlet aloud; explain

    what the headline is about instead (regulation/flows/price direction).
    """
    fallback = render_fallback({
        "policy": {},
        "research": {"news_items": [
            {"title": "米議会が暗号資産規制法案を否決、先送りへ", "source": "Example News"},
            {"title": "ビットコインETFに資金流入が拡大", "source": "Another Outlet"},
            {"title": "ビットコイン価格が急落、下値模索", "source": "Third Outlet"},
        ]},
    })
    news = fallback["news"]
    for raw in ("米議会が暗号資産規制法案を否決", "ビットコインETFに資金流入が拡大",
                "ビットコイン価格が急落", "Example News", "Another Outlet", "Third Outlet"):
        assert raw not in news, raw
    assert "規制" in news and ("否決" in news or "足踏み" in news)
    assert "資金" in news and "入ってきている" in news
    assert "下向き" in news


def test_spoken_numbers_drop_decimals_except_subunit_values():
    """Owner request (2026-09-23): never read the fraction of an ordinary

    amount; only a value whose integer part is zero (0.3, -0.5 …) keeps two
    decimals, so sub-unit quantities are not spoken as zero.
    """
    from docich.trading.corner_script import _fmt_num
    # Integer part present → no fraction, rounded and grouped.
    assert _fmt_num("-198.4754669238077029463999998") == "-198"
    assert _fmt_num("7.843078654615100") == "8"
    assert _fmt_num("69.31023953378063559684045000") == "69"
    assert _fmt_num("12345.67") == "12,346"
    # Sub-unit magnitudes keep two decimals even when they nearly reach 1,
    # and grouped whole numbers must not lose their trailing zeros.
    assert _fmt_num("0.99") == "0.99"
    assert _fmt_num("10000") == "10,000"
    assert _fmt_num("0.999") == "1"
    # Integer part zero (both signs) → two decimals, trailing zeros stripped.
    assert _fmt_num("0.3") == "0.3"
    assert _fmt_num("0.6") == "0.6"
    assert _fmt_num("0.30") == "0.3"
    assert _fmt_num("-0.55") == "-0.55"
    assert _fmt_num("0") == "0"
    # A tiny quantity that two decimals would collapse to zero falls back to
    # the raw string, exactly as before (never spoken as 0).
    assert _fmt_num("0.001") is None
    assert _fmt_num(None) is None
    assert _fmt_num("not-a-number") is None
    fallback = render_fallback({
        "policy": {},
        "capital_jpy": "10000",
        "deployed_jpy": "0",
        "position_count": 0,
        "recent_fills": [{
            "symbol": "ARB/JPY",
            "side": "sell",
            "amount": "58.1395",
            "price": "25.97877651380",
            "reason_code": "paper_lab_exit",
            "realized_pnl_jpy": "7.843078654615100",
            "signal": {"conditions": [
                {"feature": "pnl_bps", "observed": "69.31023953378063559684045000",
                 "threshold": "65", "op": ">="},
            ]},
        }],
        "performance": {
            "cumulative_pnl_jpy": "-198.4754669238077029463999998",
            "today_realized_pnl_jpy": "103.4405891598143589596000000",
            "unrealized_pnl_jpy": "0",
        },
        "research": {},
    })
    for key in ("result", "fills", "review"):
        assert "198.47546692380" not in fallback[key]
        assert "7.84307865461" not in fallback[key]
        assert "69.31023953" not in fallback[key]
    # The fallback prose speaks whole numbers: no fraction left behind.
    assert "累積損益は-198円" in fallback["result"]
    assert "-198.48" not in fallback["result"]
    assert "69bps" in fallback["fills"]
    assert "69.31" not in fallback["fills"]


def test_prompt_instructs_whole_number_speech_with_subunit_exception():
    prompt = build_prompt({"policy": {}})
    assert "小数点以下を読まず" in prompt
    assert "整数部が0" in prompt
    assert "小数第2位" in prompt
    assert "0.001のような極小数量はそのまま" in prompt
    # The superseded instruction must not survive anywhere.
    assert "小数第2位までに丸めて言うこと" not in prompt
    next_prompt = build_next_prompt({"policy": {}}, [])
    assert "小数点以下を読まず" in next_prompt
    assert "整数部が0" in next_prompt
    assert "小数第2位までに丸めて言うこと" not in next_prompt
    # Untouched wording checks from the previous contract.
    assert "見出しの段階なので" in prompt
    assert "数字ではなく相場や判断の意味を先に言う" in prompt
    assert "だから何を見るか" in prompt


def test_prompt_forbids_reciting_headline_and_outlet_name():
    prompt = build_prompt({"policy": {}})
    assert "見出しの文言をそのまま読み上げず" in prompt
    assert "媒体名も口に出さない" in prompt


def test_generate_accepts_multiline_model_json(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    body = '{\n  "corner": "生成文1\nつづき",\n  "news": "生成文2",\n  "chart": "生成文3",\n  "strategy": "生成文4",\n  "result": "生成文5",\n  "live": "生成文LIVE",\n  "fills": "生成文6",\n  "review": "生成文7",\n  "improve": "生成文8"\n}'
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: body)
    result = generate_corner_script(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result["source"] == "ai"
    assert "生成文1" in result["segments"]["corner"]


def test_generate_records_ai_text_error_kind_not_just_class_name(tmp_path, monkeypatch):
    """A generate_text failure must leave a diagnosable reason (issue: 9/18 corner

    outage where every AI attempt failed and state only recorded the bare
    exception class name ``AiTextError``, with no way to tell rate-limit vs
    provider failure vs empty output without re-running with instrumentation).
    """
    from docich.trading import corner_script
    from docich.trading.ai_text import AiTextError

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})

    def _raise(*a, **k):
        raise AiTextError("AI生成が失敗しました (rc=1)", kind="rc-1:rate_limit")

    monkeypatch.setattr(corner_script, "generate_text", _raise)
    result = generate_corner_script(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result["source"] == "fallback"
    assert result["reason"] == "AiTextError:rc-1:rate_limit"


def test_generate_records_parse_failure_kind(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: "ただの文章です。")
    result = generate_corner_script(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result["source"] == "fallback"
    assert result["reason"] == "CornerScriptError:no-json-object"
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: '{"other": 1}')
    result = generate_corner_script(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result["reason"] == "CornerScriptError:no-usable-segments"


def test_prompt_requires_single_line_json(tmp_path):
    _write_status(tmp_path)
    prompt = build_prompt(build_facts(tmp_path, now=1010.0))
    assert "1行で出力" in prompt


def test_prompts_forbidding_spoken_lead_in_at_segment_head(tmp_path):
    """The reported 「結論からお伝えしますと」 comes from the model paraphrasing

    the 「結論を先に言い…」 instruction, so both narration prompts must forbid
    the lead-in explicitly.
    """
    _write_status(tmp_path)
    facts = build_facts(tmp_path, now=1010.0)
    for prompt in (build_prompt(facts), build_next_prompt(facts, [])):
        assert "結論からお伝えしますと" in prompt
        assert "前口上・枕詞を置かない" in prompt
        # 「結論は、」「結論として」も2026-09-23の本番で51/58本の書き出しに
        # 残ったので、「結論」で話し始めること自体を禁じ、誘発元の
        # 「結論を先に言い」という指示も使わない。
        assert "「結論」という語で話し始めない" in prompt
        assert "結論を先に言い" not in prompt


def test_prompts_ask_for_plain_general_explanations(tmp_path):
    """Owner request (2026-09-23): the narration should stay general and easy

    to follow, so both prompts must state the plain-language contract instead
    of leaving it to the model's habits.
    """
    _write_status(tmp_path)
    facts = build_facts(tmp_path, now=1010.0)
    for prompt in (build_prompt(facts), build_next_prompt(facts, [])):
        assert "一般的で平易な言葉" in prompt
        assert "専門用語・略語" in prompt
        assert "身近なたとえ" in prompt


def test_parse_script_drops_leading_conclusion_lead_in():
    segments = parse_script(json.dumps({
        "corner": "結論からお伝えしますと、本日の相場は方向感が乏しいです。",
        "news": "通常の本文です。",
    }))
    assert segments["corner"] == "本日の相場は方向感が乏しいです。"
    assert segments["news"] == "通常の本文です。"


def test_parse_next_narration_drops_leading_conclusion_lead_in():
    item = parse_next_narration(json.dumps(
        {"topic": "相場", "text": "結論からお伝えしますと、見送りが正解でした。"}
    ))
    assert item == {"status": "item", "topic": "相場", "text": "見送りが正解でした。"}


def test_plain_sentences_starting_with_conclusion_are_kept():
    """Removal must be narrow: real statements that merely start with 結論, and

    a segment that is nothing but the lead-in, are passed through unchanged.
    """
    kept = [
        "結論は大事だ。そのうえで数字を見ます。",
        "結論と判断するのは早計だが、勢いは強い。",
        "結論からお伝えしますと",
    ]
    for text in kept:
        item = parse_next_narration(json.dumps({"topic": "方針", "text": text}))
        assert item["text"] == text, text
        assert parse_script(json.dumps({"corner": text}))["corner"] == text


def test_build_next_prompt_lists_covered_topics_and_done_option(tmp_path):
    _write_status(tmp_path)
    prompt = build_next_prompt(build_facts(tmp_path, now=1010.0), ["相場", "ニュース"])
    assert "相場" in prompt and "ニュース" in prompt
    assert '"done"' in prompt
    assert "JSON以外は出力しない" in prompt


def test_build_next_prompt_numbers_every_covered_entry_and_forbids_relabelled_repeats(tmp_path):
    _write_status(tmp_path)
    covered = [f"切り口{index}" for index in range(1, 31)]
    prompt = build_next_prompt(build_facts(tmp_path, now=1010.0), covered)
    # Nothing is dropped: the earliest topic is still visible after 30 entries.
    assert "\n1. 切り口1\n" in prompt
    assert "\n30. 切り口30\n" in prompt
    assert "見出しや言い回しを変えても同じ切り口とみなし" in prompt


def test_covered_entry_keeps_label_opening_sentence_and_key_figures():
    text = (
        "結論からお伝えすると、今日の利益は理論上のうまい一往復にはまだ距離がある状態です。"
        "比較用の理論値は1844.74円で、実際の今日の確定分109.50円との差は1735.24円、"
        "到達率は5.93%でした。この理論値は当日の5分足終値だけを使い、1銘柄を1回だけ売買します。"
    )
    entry = covered_entry("理論値との差", text)
    assert entry == (
        "理論値との差：今日の利益は理論上のうまい一往復にはまだ距離がある状態です。"
        "（数字: 1844.74円、109.50円、1735.24円、5.93%）"
    )


def test_covered_entry_skips_generic_counts_and_truncates_long_openings():
    text = "あ" * 80 + "。直近24本で5分足と1銘柄、8万7000.00ドル、マイナス351.57円。"
    entry = covered_entry("長文", text)
    assert entry.startswith("長文：" + "あ" * 60 + "…")
    assert entry.endswith("（数字: 24本、8万7000.00、マイナス351.57円）")
    assert covered_entry("", "本文だけです。") == "本文だけです。"


def test_parse_next_narration_accepts_item_and_done():
    assert parse_next_narration('{"done": true}') == {"status": "done"}
    with pytest.raises(CornerScriptError):
        parse_next_narration('{"done": true}', target_key="news")
    assert parse_next_narration('{"topic": "相場", "text": " 本文です "}') == {
        "status": "item", "topic": "相場", "text": "本文です",
    }
    with pytest.raises(CornerScriptError):
        parse_next_narration('{"topic": "見出しだけ"}')
    with pytest.raises(CornerScriptError):
        parse_next_narration('not json')


def test_generate_next_narration_fails_closed_without_agents_or_gate(tmp_path, monkeypatch):
    _write_status(tmp_path)
    assert generate_next_narration(None, trading_dir=tmp_path, agents="") == {
        "status": "failed", "reason": "no-agents",
    }
    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    assert generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0
    ) == {"status": "failed", "reason": "real-ai-disabled"}


def test_generate_next_narration_parses_item_then_done(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    outputs = iter(['{"topic":"相場","text":"AIの本文です。"}', '{"done":true}'])
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: next(outputs))

    item = generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", covered=["旧"], now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert item == {"status": "item", "topic": "相場", "text": "AIの本文です。"}
    assert generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    ) == {"status": "done"}


def test_generate_next_narration_carries_the_winning_agent(tmp_path, monkeypatch):
    from docich.trading import corner_script
    from docich.trading.ai_text import GeneratedText

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    monkeypatch.setattr(
        corner_script, "generate_text",
        lambda *a, **k: GeneratedText(
            '{"topic":"相場","text":"AIの本文です。"}', "amd-api:DeepSeek-V4.1-Flash"),
    )

    item = generate_next_narration(
        object(), trading_dir=tmp_path, agents="amd-api:DeepSeek-V4.1-Flash", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert item["generation_model"] == "amd-api:DeepSeek-V4.1-Flash"


def test_generate_next_narration_passes_output_validator_to_chain(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    seen = {}

    def fake_generate(*args, **kwargs):
        seen.update(kwargs)
        return '{"slot":"corner","topic":"相場","text":"AIの本文です。"}'

    monkeypatch.setattr(corner_script, "generate_text", fake_generate)
    item = generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS, target_key="corner",
    )
    assert item["status"] == "item"
    validator = seen["validator"]
    assert validator('{"slot":"corner","topic":"相場","text":"本文です。"}') is True
    assert validator('{"done":true}') is False
    assert validator('{"slot":"news","topic":"相場","text":"本文です。"}') is False
    assert validator('not json') is False
    assert validator('{"topic":"見出しだけ"}') is False


def test_generate_next_narration_reports_unusable_output_as_failure(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: 'not json')

    result = generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result == {"status": "failed", "reason": "CornerScriptError:no-json-object"}



def test_generate_next_narration_failure_does_not_advance_unexplained_fills(tmp_path, monkeypatch):
    from docich.trading import corner_interval, corner_script

    _write_status(tmp_path)
    db = _write_paper_fills(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: "not json")

    result = generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", now=1010.0,
        timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert result == {"status": "failed", "reason": "CornerScriptError:no-json-object"}
    assert corner_interval.get_cursor(db) is None


def test_generate_corner_script_dry_run_does_not_advance_unexplained_fills(tmp_path, monkeypatch):
    from docich.trading import corner_interval, corner_script

    _write_status(tmp_path)
    db = _write_paper_fills(tmp_path)
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: {})

    result = generate_corner_script(
        None, trading_dir=tmp_path, agents="opencode:x", dry_run=True, now=1010.0,
    )
    assert result["reason"] == "dry-run"
    assert corner_interval.get_cursor(db) is None


def test_build_next_prompt_news_slot_requests_hints_only_with_research(tmp_path):
    _write_status(tmp_path)
    facts = build_facts(tmp_path, now=1010.0)
    facts["research"] = {"status": "prepared", "news_items": [{"title": "見出し"}]}
    news_prompt = build_next_prompt(facts, ["旧"], target_key="news")
    assert "improvement_hints" in news_prompt
    assert "検証方法" in news_prompt
    chart_prompt = build_next_prompt(facts, ["旧"], target_key="chart")
    assert "improvement_hints" not in chart_prompt

    empty = build_facts(tmp_path, now=1010.0)
    empty["research"] = {"status": "prepared", "news_items": []}
    assert "improvement_hints" not in build_next_prompt(empty, ["旧"], target_key="news")


def test_generate_next_narration_news_slot_finalizes_research_for_improvement(tmp_path, monkeypatch):
    from docich.trading import corner_script
    from docich.trading.corner_research import load_research_result
    from docich.trading.paper_improve import build_improve_prompt

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    research = {
        "schema_version": 1,
        "status": "prepared",
        "date": "2027-01-15",
        "news_items": [{"title": "Exchange liquidity changes", "source": "Source D"}],
    }
    monkeypatch.setattr(corner_script, "prepare_research_context", lambda *a, **k: dict(research))
    response = json.dumps({
        "slot": "news",
        "topic": "流動性",
        "text": "板厚の変化を観測します。",
        "improvement_hints": [{
            "kind": "data",
            "title": "板厚の継続変化を観測する",
            "rationale": "ニュース単発ではなく継続変化を条件にして反証する。",
            "evidence": "Exchange liquidity changes",
            "confidence": "medium",
        }],
    })
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: response)

    item = generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", target_key="news",
        now=1010.0, timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert item["status"] == "item"
    assert item["text"] == "板厚の変化を観測します。"

    saved = load_research_result(tmp_path)
    assert saved["status"] == "finalized"
    assert saved["news_analysis"] == "板厚の変化を観測します。"
    assert saved["improvement_hints"][0]["title"] == "板厚の継続変化を観測する"

    prompt = build_improve_prompt(build_facts(tmp_path, now=1010.0))
    assert "external_research_hypotheses" in prompt
    assert "板厚の継続変化を観測する" in prompt
    assert "Exchange liquidity changes" in prompt


def test_generate_next_narration_keeps_segment_when_research_finalize_fails(tmp_path, monkeypatch):
    from docich.trading import corner_script

    _write_status(tmp_path)
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setattr(
        corner_script, "prepare_research_context",
        lambda *a, **k: {"schema_version": 1, "status": "prepared", "news_items": [{"title": "x"}]},
    )
    monkeypatch.setattr(corner_script, "generate_text", lambda *a, **k: json.dumps({
        "slot": "news", "topic": "流動性", "text": "板厚の変化を観測します。",
        "improvement_hints": [{"kind": "data", "title": "板厚", "rationale": "r", "confidence": "low"}],
    }))

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(corner_script, "finalize_research_result", boom)
    item = generate_next_narration(
        object(), trading_dir=tmp_path, agents="opencode:x", target_key="news",
        now=1010.0, timeframe_facts=_TIMEFRAME_FACTS,
    )
    assert item["status"] == "item"
    assert item["text"] == "板厚の変化を観測します。"


def test_build_facts_bounds_interval_fills_and_reports_total_count(tmp_path):
    """Regression: an unbounded interval_fills list produced a ~3MB prompt
    that failed the 1MB prompt limit on every AI call (invocation-error)."""
    from docich.llm.policy import MAX_PROMPT_BYTES

    _write_status(tmp_path)
    db = tmp_path / "paper.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE paper_fills("
            "fill_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, amount TEXT, "
            "price TEXT, filled_at TEXT, reason_code TEXT)"
        )
        conn.executemany(
            "INSERT INTO paper_fills VALUES(?,?,?,?,?,?,?)",
            [
                (f"fill-{i:03d}", "BTC/JPY", "buy", "1", "100", str(1000 + i), "")
                for i in range(80)
            ],
        )

    facts = build_facts(tmp_path, now=99999.0)
    assert facts["interval_fill_count"] == 80
    assert len(facts["interval_fills"]) == MAX_INTERVAL_FACT_FILLS
    # The most recent fills are kept, in interval (chronological) order.
    assert facts["interval_fills"][0]["fill_id"] == "fill-030"
    assert facts["interval_fills"][-1]["fill_id"] == "fill-079"
    prompt = build_next_prompt(facts, [], "fills")
    assert len(prompt.encode("utf-8")) < MAX_PROMPT_BYTES


def test_build_facts_interval_count_zero_without_db(tmp_path):
    facts = build_facts(tmp_path, now=5.0)
    assert facts["interval_fill_count"] == 0
    assert facts["interval_fills"] == []


def test_safe_reason_keeps_bounded_ai_text_detail():
    from docich.trading.ai_text import AiTextError
    from docich.trading.corner_script import _safe_reason

    exc = AiTextError(
        "AI呼び出しに失敗しました: プロンプトが大きすぎます",
        kind="invocation-error",
    )
    assert _safe_reason(exc) == (
        "AiTextError:invocation-error:AI呼び出しに失敗しました: プロンプトが大きすぎます"
    )

    long_exc = AiTextError("x" * 500, kind="invocation-error")
    reason = _safe_reason(long_exc)
    assert reason.startswith("AiTextError:invocation-error:")
    assert len(reason) <= len("AiTextError:invocation-error:") + 120

    # Non-AiTextError exceptions keep the class-name-only contract.
    assert _safe_reason(RuntimeError("boom")) == "RuntimeError"
