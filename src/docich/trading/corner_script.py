"""Fact-grounded narration script for the PAPER corner.

The corner speaks eight ordered segments. Trading facts are augmented, when
real AI narration is enabled, with bounded public crypto-news research and one
actually-held asset spotlight. Research failures never fail the corner and raw
model output is never persisted.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Mapping, Sequence

from ..config import GlobalConfig
from .ai_text import AiTextError, extract_json_object, generate_text
from .corner_research import (
    finalize_research_result,
    load_research_result,
    prepare_research_context,
)
from .dashboard_snapshot import build_dashboard_snapshot
from .narration_style import strip_leading_preamble
from .performance import build_round_trips
from .strategy_store import load_strategy_policy, policy_to_payload
from .strategies import StrategyPolicy
from .corner_live_facts import free_strategy_facts, live_facts


SEGMENT_KEYS = ("corner", "news", "chart", "strategy", "result", "fills", "review", "improve", "live")
SEGMENT_LABELS = {
    "corner": "市場概況", "news": "ニュースの含意", "chart": "時間足チャート",
    "strategy": "戦略パラメータ", "result": "PAPERの損益と保有", "live": "LIVE（本番）の結果",
    "fills": "直近約定の理由",
    "review": "往復売買の振り返り", "improve": "次回改善の検証案",
}
MAX_SEGMENT_CHARS = 700
MIN_SEGMENT_CHARS = 300
# facts.interval_fills is narration input, not an archive: the prompt already
# delegates >5-fill intervals to interval_picks, so the raw population is
# capped to the most recent fills plus an explicit total count. Without a
# bound a cursor-less/full-ledger interval (~14k fills) produced a ~3MB
# prompt and every AI call failed the 1MB prompt limit (invocation-error).
MAX_INTERVAL_FACT_FILLS = 50
SCRIPT_LABEL = "CORNER:paper-script"
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

# Adapt the character traits from Soren's prompts/comment_persona_soren91.md,
# without its puzzle-player perspective or Twitch comment-reply contract.
_PAPER_MERIKEN_PERSONA = (
    "【人格】あなたはメリケンAI（アメリカ製AI）、資本主義の申し子で、ちょっとひねくれた自信家です。\n"
    "暗号通貨コーナーで、PAPERとLIVEの成績を解説するラジオMC兼リサーチャーとして話します。"
    "一人称は「僕」。日本語のです・ます調を保ってください。\n"
    "短いアメリカンジョーク、皮肉、自虐、意外な比喩を話題に合わせて自然に添えます。"
    "ただし説明と実データを優先し、事実や不確実性を曲げず、損失を言い訳でごまかさないでください。\n"
    "売買判断は記録されたBOTの判断として述べ、僕が実際に注文したとは言わないでください。"
    "LIVEとPAPERを混同せず、人格設定を相場・損益の根拠にしないでください。\n"
    "定型の名乗り・決まり文句・同じ出だしやオチを繰り返さず、話し済みの内容をジョークで言い換えて再利用しないでください。\n"
)


_LIVE_RULES = (
    "【LIVEの扱い】\n"
    "- facts.live はLIVE（本番の資金での実際の約定）の成績です。PAPER（仮想資金）の数字と足したり、同じものとして扱ったりしないでください。\n"
    "- live では最初に『ここからは実取引の結果です』と分かる一言を入れ、総資金（capital_jpy）、投入額（deployed_jpy）、総資産（equity_jpy）、累計損益（cumulative_pnl_jpy）、確定損益（realized_pnl_jpy）、含み損益（unrealized_pnl_jpy）、前回解説からの区間確定損益（interval_realized_pnl_jpy）を円で具体的に言います。complete=false なら未評価があるため暫定だと言い添えます。\n"
    "- facts.live.prior_comparison が比較可なら、前回コーナーから総資産・累計損益・含み損益がどう動いたかを差分で説明します。数字の羅列ではなく、利益を伸ばしたのか、含み損を抱えたのか、安全停止で動けないのか、次に見る点まで語ります。\n"
    "- facts.live.open_positions_top と by_symbol_top から、どの銘柄が利益・損失・含み損益を作っているかを具体的に振り返ります。\n"
    "- facts.live.interval_fills と round_trip_details から、直近の実約定や往復売買を最大2件取り上げ、銘柄・実現損益・保有時間・勝敗を踏まえて『何が起きたか』を振り返ります。interval_fill_count が多い場合は全件読まず代表だけにします。\n"
    "- facts.live.last_promotion があれば、PAPERで成績の良かった戦略が自動でLIVEへ昇格したことを、対象の銘柄とともに伝えます。facts.live.free_strategy があれば、AIが書いた自由戦略も本番で動いていることを伝えます。\n"
    "- facts.live.safety_trips が空でなければ、安全装置で新規の買いが止まっていることを正直に言い、次は原因解消と約定記録の確認を見ると締めます。\n"
    "- facts.live.available=false なら、LIVEの記録を今は読めないとだけ言い、数字を作らないでください。\n"
    "- 本番の利益を誇張せず、損失はそのまま言います。投資の勧誘や、視聴者に売買を勧める表現は禁止です。\n"
)


class CornerScriptError(RuntimeError):
    """Raised when generated narration is malformed or out of bounds."""


def _safe_reason(exc: BaseException) -> str:
    """Reason for state/logs: type + non-secret kind, never model output/stderr.

    ``kind`` (when the exception carries one, e.g. :class:`AiTextError`) is
    drawn from a fixed small vocabulary (gate state / rc bucket / upstream
    failure_kind) so a class name alone ("AiTextError") stops being the only
    diagnostic left after AI narration fails end to end. For
    ``AiTextError`` with ``kind="invocation-error"`` a short projection of
    its fixed-format message is appended: that kind wraps an upstream
    ``AiError``/``OSError`` whose bounded message (e.g. the prompt exceeding
    the size limit) would otherwise be invisible behind the bare kind.
    """
    kind = getattr(exc, "kind", None)
    if isinstance(kind, str) and kind:
        reason = f"{type(exc).__name__}:{kind}"
    else:
        reason = type(exc).__name__
    if isinstance(exc, AiTextError) and kind == "invocation-error":
        detail = re.sub(r"\s+", " ", str(exc)).strip()
        if detail:
            reason = f"{reason}:{detail[:120]}"
    return reason


def _fmt_num(value) -> str | None:
    """Format a number the way the corner is supposed to speak it.

    Values with a nonzero integer part drop the fraction entirely and are
    rounded, not truncated: ``12345.67`` reads as ``12,346`` and ``-198.475``
    as ``-198`` (owner request 2026-09-23: do not read decimals aloud). Only
    sub-unit magnitudes — integer part zero, e.g. ``0.3`` or ``-0.5`` — keep
    up to two decimals with trailing zeros stripped (``0.30`` → ``0.3``).

    Returns None when the value is not numeric, or when two decimals would
    collapse a nonzero tiny quantity to zero (``0.001``); callers then fall
    back to the raw string so the value is never spoken as zero.
    """
    try:
        if value is None or isinstance(value, bool):
            return None
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    import math
    if not math.isfinite(number):
        return None
    ndigits = 2 if abs(number) < 1 else 0
    if number != 0.0 and round(number, ndigits) == 0.0:
        return None
    text = f"{number:,.{ndigits}f}"
    if ndigits:
        # Only strip the fractional zeros: with no fraction at all the plain
        # rstrip would eat the grouped integer's trailing zeros ("10,000" →
        # "10,"), which is how this helper used to break for whole numbers.
        text = text.rstrip("0").rstrip(".")
    return text if text not in ("", "-", "-0") else "0"


_POLICY_FACT_KEYS = (
    "momentum_lookback",
    "momentum_threshold_bps",
    "mean_reversion_lookback",
    "mean_reversion_z",
    "max_notional_fraction",
)


def _latest_improvement(logs_dir) -> dict:
    """Latest end-of-corner improvement record (allowlisted policy only)."""
    try:
        logs = sorted(
            Path(logs_dir).glob("paper-corner-improve-*.log"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return {}
    if not logs:
        return {}
    try:
        lines = [
            line for line in logs[0].read_text(encoding="utf-8", errors="ignore").splitlines()
            if line.strip()
        ]
    except OSError:
        return {}
    if not lines:
        return {}
    try:
        data = json.loads(lines[-1])
    except ValueError:
        return {}
    if not isinstance(data, Mapping):
        return {}
    record = {
        "date": logs[0].stem.replace("paper-corner-improve-", ""),
        "status": str(data.get("status", "")),
        "changed": bool(data.get("changed")),
    }
    policy = data.get("policy") if isinstance(data.get("policy"), Mapping) else None
    if policy is not None:
        record["policy"] = {key: policy.get(key) for key in _POLICY_FACT_KEYS}
    return record


MAX_SLOT_FACTS = 3


def _slot_facts(raw: object) -> dict:
    """Bounded slot facts; empty when no dedicated slot exists."""
    if not isinstance(raw, Mapping) or not raw.get("slot_count"):
        return {}
    strategies = []
    for item in raw.get("slots") or []:
        if not isinstance(item, Mapping) or not item.get("experiment_id"):
            continue
        strategies.append({
            "symbol": str(item.get("symbol", "")),
            "name": str(item.get("name") or ""),
            # The improvement AI's note written when the candidate was made.
            # Its figures describe the past, not this slot's results.
            "candidate_note": str(item.get("thesis") or ""),
            "closed_sells": item.get("closed_sells"),
            "age_days": item.get("age_days"),
            "entries_allowed": item.get("entries_allowed") is True,
        })
        if len(strategies) >= MAX_SLOT_FACTS:
            break
    return {
        "slot_summary": {
            "slot_count": raw.get("slot_count"),
            "entries_allowed_count": raw.get("entries_allowed_count"),
            "common_owned_symbol_count": raw.get("common_owned_symbol_count"),
            "rotation_closed_sells": raw.get("rotation_closed_sells"),
            "rotation_days": raw.get("rotation_days"),
        },
        "slot_strategies": strategies,
    }


def build_facts(trading_dir, *, now=None, policy: StrategyPolicy | None = None,
                timeframes: Mapping[str, object] | None = None) -> dict:
    """Compact, allowlisted facts for narration and policy improvement.

    ``timeframes`` is the bounded multi-timeframe block from
    :func:`docich.trading.timeframe_chart.build_narration_facts` (public
    candlesticks only). It is optional, so callers that must not touch the
    network still get the trading facts unchanged.
    """
    target = Path(trading_dir)
    moment = time.time() if now is None else float(now)
    snap = build_dashboard_snapshot(target, now=moment)
    effective = policy if policy is not None else load_strategy_policy(target)

    portfolio = snap["portfolio"]
    decision = snap["decision"]
    performance = snap.get("performance") if isinstance(snap.get("performance"), Mapping) else {}
    positions = [
        {
            "symbol": str(item.get("symbol", "")),
            "amount": str(item.get("amount", "")),
            "market_value_jpy": item.get("market_value_jpy"),
            "unrealized_pnl_jpy": item.get("unrealized_pnl_jpy"),
        }
        for item in portfolio.get("positions", [])
        if isinstance(item, Mapping)
    ]
    fills = [
        {
            "symbol": str(item.get("symbol", "")),
            "side": str(item.get("side", "")),
            "amount": str(item.get("amount", "")),
            "price": str(item.get("price", "")),
            "quote": str(item.get("quote", "")),
            "realized_pnl_jpy": item.get("realized_pnl_jpy"),
            "reason_code": str(item.get("reason_code", "")),
            "signal": item.get("signal_context") if isinstance(item.get("signal_context"), Mapping) else None,
        }
        for item in snap.get("fills", [])
        if isinstance(item, Mapping)
    ]
    # Interval fills/picks (Issue #2454): population since the last explanation
    # cursor, plus up to MAX_PICKS representative fills with grounds.
    interval_fills = []
    interval_picks = []
    interval_fill_count = 0
    try:
        from .corner_interval import (
            get_cursor as _ci_get_cursor,
            fills_in_interval as _ci_fills_in_interval,
            select_picks as _ci_select_picks,
            interval_realized as _ci_interval_realized,
        )

        _db_path = target / "paper.sqlite3"
        _cursor = _ci_get_cursor(_db_path, "paper")
        _interval_fills = _ci_fills_in_interval(_db_path, _cursor, now=moment)
        _picks = _ci_select_picks(_db_path, _interval_fills, max_picks=3)
        interval_fill_count = len(_interval_fills)
        interval_fills = [
            {
                "fill_id": str(f.get("fill_id", "")),
                "symbol": str(f.get("symbol", "")),
                "side": str(f.get("side", "")),
                "amount": str(f.get("amount", "")),
                "price": str(f.get("price", "")),
                "filled_at": f.get("filled_at"),
                "reason_code": str(f.get("reason_code", "")),
            }
            for f in _interval_fills[-MAX_INTERVAL_FACT_FILLS:]
        ]
        interval_picks = [
            {
                "fill_id": str(p.get("fill_id", "")),
                "symbol": str(p.get("symbol", "")),
                "side": str(p.get("side", "")),
                "amount": str(p.get("amount", "")),
                "price": str(p.get("price", "")),
                "filled_at": p.get("filled_at"),
                "reason_code": str(p.get("reason_code", "")),
            }
            for p in _picks
        ]
        interval_realized_value = str(_ci_interval_realized(_db_path, _cursor, now=moment))
    except Exception:
        interval_fills = []
        interval_picks = []
        interval_fill_count = 0
        interval_realized_value = None
    skipped = [
        {
            "symbol": str(item.get("symbol", "")),
            "side": str(item.get("side", "")),
            "side_label": str(item.get("side_label", "")),
            "reason": str(item.get("label", "")),
        }
        for item in decision.get("skipped", [])
        if isinstance(item, Mapping)
    ]
    chart = snap.get("chart") if isinstance(snap.get("chart"), Mapping) else {}
    focus = None
    if chart.get("symbol"):
        change_pct = None
        try:
            chart_first, chart_last = chart.get("first"), chart.get("last")
            if chart_first is not None and chart_last is not None and float(chart_first) != 0.0:
                change_pct = round(
                    (float(chart_last) - float(chart_first)) / float(chart_first) * 100.0, 2
                )
        except (TypeError, ValueError):
            change_pct = None
        focus = {
            "symbol": str(chart.get("symbol")),
            "bars": chart.get("count"),
            "first": chart.get("first"),
            "last": chart.get("last"),
            "change_pct": change_pct,
        }
    tf_block = timeframes if isinstance(timeframes, Mapping) else {}
    tf_timeframes = tf_block.get("timeframes")
    tf_timeframes = list(tf_timeframes) if isinstance(tf_timeframes, list) else []
    tf_fills = tf_block.get("fill_timeframes")
    tf_fills = list(tf_fills) if isinstance(tf_fills, list) else []
    return {
        "as_of": moment,
        "worker_state": str(snap["header"].get("worker_state", "unknown")),
        "data_age_sec": snap["header"].get("data_age_sec"),
        "capital_jpy": str(portfolio.get("capital_jpy", "?")),
        "deployed_jpy": str(portfolio.get("deployed_jpy", "?")),
        "position_count": int(portfolio.get("position_count", len(positions)) or 0),
        "open_positions_top": positions,
        "performance": {
            "complete": bool(performance.get("complete")),
            "equity_jpy": performance.get("equity_jpy"),
            "cumulative_pnl_jpy": performance.get("cumulative_pnl_jpy"),
            "today_realized_pnl_jpy": performance.get("today_realized_pnl_jpy"),
            "unrealized_pnl_jpy": performance.get("unrealized_pnl_jpy"),
            "realized_total_jpy": performance.get("realized_total_jpy"),
            "priced_positions": performance.get("priced_positions"),
            "position_count": performance.get("position_count"),
            "theoretical_benchmark": performance.get("theoretical_benchmark"),
        },
        "candidate_count": int(decision.get("candidate_count", 0) or 0),
        "candidate_reasons": [
            str(item.get("label", "")) for item in decision.get("reasons", [])
            if isinstance(item, Mapping)
        ],
        "skipped_decisions": skipped,
        "recent_fills": fills,
        "interval_fills": interval_fills,
        "interval_fill_count": interval_fill_count,
        "interval_picks": interval_picks,
        "fresh_markets": int(portfolio.get("fresh_markets", 0) or 0),
        "total_markets": int(portfolio.get("total_markets", 0) or 0),
        "focus": focus,
        "improvement": _latest_improvement(Path(target).parent / "logs"),
        "policy": policy_to_payload(effective),
        # Per-symbol slots (Issue #3623 §2.9): symbols listed here trade on
        # their own experiment, so the narration must not present ``policy``
        # (the common fallback parameters) as their strategy.
        **_slot_facts(snap.get("slots")),
        # Realized round trips (buy -> sell) with entry/exit context, for the
        # review segment and the strategy-improvement pass.
        "round_trips": build_round_trips(target / "paper.sqlite3", limit=6),
        # Finalized research contains only bounded public/news analysis and
        # structured improvement hints. A prepared same-corner record is also
        # useful while the narration AI is running.
        "research": load_research_result(target),
        # Public multi-timeframe candlestick views (Issue #348). Empty when the
        # public data could not be fetched; narration must then not imply it.
        "timeframes": tf_timeframes,
        "fill_timeframes": tf_fills,
        # The 暗号通貨 corner also announces LIVE (real money) and the free strategies.
        "live": live_facts(Path(target).parent, now=moment),
        "free_strategies": free_strategy_facts(target, now=moment),
    }


def build_prompt(facts: Mapping[str, object]) -> str:
    facts_json = json.dumps(dict(facts), ensure_ascii=False, sort_keys=True)
    research = facts.get("research") if isinstance(facts.get("research"), Mapping) else {}
    if research.get("research_backend") == "websearch_verified_body":
        research_note = (
            "- research.news_items はWeb Searchで候補を見つけた後、docichがHTTPS本文を取得し、"
            "receipt/hash検証した本文抜粋です。titleは検索snippetではなく取得本文から付けた短いラベルで、"
            "published_atがnullの場合は公開時刻を推測しないでください。summaryにない事実を補わず、"
            "取得済みの件数だけを扱ってください。\n"
        )
    else:
        research_note = (
            "- research.news_items はGoogle News RSSから取得した見出し・媒体・時刻・RSS要約です。記事全文ではありません。"
            "見出しだけで断定せず、複数項目の共通点や相違点を見て、事実とあなたの推測を言い分けてください。\n"
        )
    return (
        "あなたは暗号通貨コーナーのラジオMC兼リサーチャーです。数字の読み上げ係ではありません。\n"
        f"{_PAPER_MERIKEN_PERSONA}"
        "以下の実データ(facts)だけを根拠に、何が起きているか、戦略がうまく機能しているか、"
        "ニュースが何を意味しそうか、次に何を見るべきかまで自分の視点で噛み砕いてください。"
        "存在しない数値・銘柄・ニュース・因果関係は絶対に作らないでください。\n"
        f"{facts_json}\n\n"
        f"{_slot_guidance(facts)}"
        "【ニュースの扱い】\n"
        f"{research_note}"
        "- **見出しの文言をそのまま読み上げず、媒体名も口に出さないでください。** 「『見出し』（媒体）」という紹介は禁止です。"
        "見出しから読み取れる内容（規制・資金動向・価格変動・技術など）を自分の言葉で説明してください。\n"
        "- **取得済みの重要な項目をできるだけ複数扱い**、最大5〜6件を目安に、それぞれ『何が起きたか』→『市場やBOTにどう効き得るか』→"
        "『実際に何を観測すべきか』の順で、他の項目と関連づけながら具体的に掘り下げます。"
        "価格が動いた理由をニュースだけで決めつけないでください。\n"
        "- research.asset があれば、そのsymbolは実際にPAPERで現在保有中です。指定されたangle_labelを中心に、"
        "backgroundとasset.news_itemsを根拠に、その銘柄ならではの特徴、歴史、面白いエピソード、弱点などを視聴者向けに説明してください。\n"
        "【約定の「なぜ」— 最重要】\n"
        "- recent_fills[i].signal がその発注の理由です。signal.kind（builtin_entry / builtin_exit）、"
        "signal.conditions の feature（return_bps / zscore / pnl_bps / hold_minutes）、observed（観測値）、"
        "threshold（閾値）、op（比較）、lookback（本数）を使います。\n"
        "- fills では直近の約定を1件ずつ、『どの指標が・どの観測値で・どの閾値を越えたから発注したか』を"
        "数値で具体的に説明します。例: 『6本のリターンが+320bpsで閾値150bpsを上回ったので買った』。"
        "signalが無い約定は『記録が無い』と正直に言い、根拠を捏造しない。\n"
        "- そのうえで、その指標がチャートのどこに現れているか（facts.fill_timeframes の各足の位置・バンド・勢い）を"
        "結び付け、『だからこの値段で入った』まで踏み込みます。表示は参考で判断は保存済み5分足と戦略、と必要なら一言。\n"
        "【往復の振り返り】\n"
        "- facts.round_trips は買い→売りで損益が確定した往復です。entry_reason/entry_signal（買った根拠）、"
        "exit_reason/exit_signal（売った根拠）、realized_jpy、hold_sec を持ちます。\n"
        "- review では往復を1件ずつ、**その判断が正しかったのか間違っていたのか**を、エントリーと出口の根拠・"
        "保有時間・実現損益を並べて具体的に評価します。勝ちでも根拠が弱ければ『たまたま』と言い、"
        "負けでも条件どおりなら『ルール通り』と区別します。次に同じ状況でどうするかまで述べます。\n"
        "- ここで出た教訓は improve と improvement_hints に渡し、次回のパラメータ検証・反証条件につなげます。\n"
        "【改善への接続】\n"
        "- ニュース分析からBOT改善に有用な仮説がある場合だけ improvement_hints に構造化してください。無理に案を作らないでください。\n"
        "- kind は parameter / feature / risk / data のいずれか。featureは新機能、riskはリスク制御、dataは新しい観測データ、"
        "parameterは既存パラメータ調整です。各案に根拠(evidence)と確信度(confidence: low/medium/high)を付けます。\n"
        "- ニュース単発を根拠に自動売買ルールを直接追加する提案は禁止。検証方法・反証条件をrationaleに含めてください。\n"
        "【時間足チャートの解説】\n"
        "- facts.timeframes は注目銘柄の日足・1時間足・15分足・5分足・1分足の公開ローソクです。各要素は bars(本数)、"
        "last_close、range_change_pct(表示区間の変化率)、momentum_pct(直近数本の勢い)、sma、bb_upper/bb_lower"
        "(ボリンジャーバンド)、bb_position(0が下限・1が上限)、trend、bb_phrase を持ちます。\n"
        "- chart では facts.timeframes に含まれる全ての時間足を1つずつ、『事実』→『解釈』→『次に何を見るか』の順で解説します。"
        "数値は facts にあるものだけを使い、無い足や空のtimeframesは正直に『取得できていない』と述べる。作らない。\n"
        "- ボリンジャーバンドは終値が上限寄りか下限寄りか、モメンタムは勢いが強いか弱いかを、価格の丸暗記より先に噛み砕く。\n"
        "- facts.fill_timeframes は直近の模擬約定銘柄の1時間足・15分足です。直近の約定を1つずつ、"
        "どの時間足のどの位置（バンド位置・勢い）だったかを recent_fills と突き合わせて説明します。"
        "売買判断の根拠を捏造してはいけません。\n"
        "- 表示中のチャートは表示専用です。公開OHLCの5分足とは別に、売買判断は戦略用5分足（保存済み終値系列）と戦略パラメータで行う点を必要なら一言添える。\n"
        "【話し方】\n"
        "- です・ます調の自然な話し言葉。いちばん伝えたいことを最初の文で言い、その後に理由や数字を添える。\n"
        "- 各セグメントの最初の一文は、数字ではなく相場や判断の意味を先に言う。\n"
        "- 冒頭に「結論からお伝えしますと」「まず結論ですが」のような前口上・枕詞を置かない。"
        "「結論は、」「結論として」「結論から言うと」も含め、「結論」という語で話し始めない。"
        "前置きなしで最初の文から内容そのものを言う。\n"
        "- 解説は、一般の視聴者にすぐ伝わる、一般的で平易な言葉にする。専門用語・略語・専門家の言い回しは原則避け、"
        "避けて通れない用語は、意味を一言で噛み砕いてから使う。抽象的な指標や戦略は、身近なたとえに置き換えて説明する。\n"
        "- factsを順番に復唱するだけは禁止。数字同士を比較し、意味を説明する。\n- 画面上でPAPER/LIVEは明示されているため、「実際の取引ではありません」「模擬売買です」「仮想資金です」などの免責や前置きを毎スロット繰り返さない。\n"
        "- 数字は根拠として必要な分だけ使い、数値を二つ以上続けて読んだら、必ず『だから何を見るか』を続ける。\n"
        "- 金額・価格・指標などの数値は小数点以下を読まず、整数で読む（例: 12,346円）。ただし整数部が0の小さな数量"
        "（0.3、-0.5 など1未満）だけは小数第2位まで言い、0.001のような極小数量はそのまま。factsの桁数をそのまま読み上げない。\n"
        "- 「見出しの段階なので」のような決まり文句を各項目で繰り返さないこと。\n"
        "- 軽いツッコミ、たとえ、意外性のある一言を適度に入れる。ただし事実を曲げるギャグは禁止。\n"
        "- 損失なら言い訳せず率直に言う。利益でも一時的な含み益だけで戦略成功と断定しない。\n"
        "- 同じ文型・同じオチを各段落で繰り返さない。箇条書き、見出し、マークダウンは禁止。\n"
        "【損益の扱い】\n"
        "- performance.cumulative_pnl_jpy がある場合、resultで累積損益（評価込み）を具体的に言う。\n"
        "- performance.interval_realized_pnl_jpy は区間の確定損益（前回説明から今回説明まで）として触れる。\n- facts.interval_fill_count は区間の約定総数、facts.interval_fills はその直近分（最大50件・時系列）、facts.interval_picks は代表ピック（最大3件・根拠付き）です。review/fills セグメントで活用してください。\n- 区間約定の扱い: 0件なら「約定0件」と明言。1〜5件なら時系列で全件。6件以上なら facts.interval_picks の代表3件を根拠（P&L最大・数量最大・状態変化・損切り/リスク）付きで選抜し、母集団件数（interval_fill_count）も併記。\n"
        "- performance.unrealized_pnl_jpy がある場合、含み損益も使う。complete=falseなら累積評価を断定しない。\n"
        "- performance.theoretical_benchmark が status=ready または partial の場合、区間損益と理論値を比較する。\n"
        "  これは区間内の5分足終値だけを使い、1銘柄を1回だけ売買できた場合の後知恵比較であり、実績の目標値やバックテスト結果ではない。\n"
        "  partial は「区間ここまでの暫定値」と明示し、unavailable は数字を作らず比較待ちと伝える。\n"
        f"{_LIVE_RULES}"
        "次の12キーを持つJSONオブジェクト1つを出力してください。\n"
        "- corner: 今日の相場の見取り図と、今日いちばん見るべき点を語るオープニング。\n"
        "- news: research.news_items から5〜6件を個別に、事実→含意→観測点の順で詳しく解説する。\n"
        "  本文取得済みの事実と分析・見通しを区別し、出典（媒体名またはURL）を示す。\n"
        "  見出しのみ・本文取得失敗の項目は、その取得限界を明示し、見出しから記事本文や因果を創作しない。確認できる背景・対象資産との関連・観測点を説明し、見出しだけで短絡終了しない。\n"
        "- chart: facts.timeframes に含まれる全ての時間足を1つずつ解説する。timeframesが空なら正直に言い、数値を作らない。\n"
        "- strategy: facts.slot_strategies があれば【銘柄別の戦略】に従い、銘柄ごとの戦略の狙いを損益・見送り傾向・ニュースから観測すべき点と結び付ける。"
        "無ければ、現在の戦略パラメータの狙いを同じように結び付ける。\n"
        "- result: PAPERの累積損益・区間実績と理論値の差・直近約定・保有を分析し、facts.free_strategies があれば自由戦略を具体的に解説する。稼働中の候補名・family・phase・純損益、昇格候補の e_value / blocks、stale などヘルス異常があればその意味を噛み砕いて述べる。available=false または候補が空なら捏造せず、簡潔に触れるか省略する。research.assetがあれば保有銘柄の面白い解説を自然に織り込む。\n"
        "- fills: 直近約定を1件ずつ、signalの観測値と閾値で『なぜ発注したか』を数値つきで説明する。\n"
        "- review: facts.round_trips の往復を1件ずつ、判断の良し悪しを根拠つきで評価し、次に活かす点を述べる。\n"
        "- improve: 取引結果・往復レビュー・ニュース分析を分離して評価し、次回改善で何を検証するかを述べる。\n"
        "- live: facts.live の本番（LIVE）の結果発表。【LIVEの扱い】に従う。PAPER側の解説を終えたあとの最終枠として、画面をLIVEへ切り替えて締める。\n"
        "- news_analysis: ニュースから得た考察だけを400〜1200文字で要約。事実と推測を区別する。\n"
        "- asset_spotlight: 選択保有銘柄の解説だけを300〜1200文字。research.assetが無ければ空文字。\n"
        "- improvement_hints: 改善価値がある時だけ最大4件の配列。各要素は kind,title,rationale,evidence,confidence。無ければ空配列。\n"
         f"corner/news/chart/strategy/result/fills/review/improve/liveの各値は日本語で{MIN_SEGMENT_CHARS}〜{MAX_SEGMENT_CHARS}文字程度の本文にすること。"
         "JSONは1行で出力し、文字列値の中に改行や制御文字を入れないこと（整形のための改行も禁止）。"
         "JSON以外は出力しないこと。"
    )


def parse_script(text: str) -> dict:
    """Extract whichever narration segments the model returned.

    Partial output is intentionally accepted: a missing or empty segment is
    dropped here and filled from the deterministic fallback by
    :func:`generate_corner_script`, so one bad key cannot silence the whole
    AI narration. Only unparseable output or a response with no usable
    segment raises.
    """
    data = extract_json_object(text)
    if not isinstance(data, dict):
        raise CornerScriptError("台本のJSONオブジェクトを抽出できません")
    segments: dict[str, str] = {}
    for key in SEGMENT_KEYS:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        cleaned = value.strip().replace("\n", " ")
        # A spoken lead-in (「結論からお伝えしますと、」) is generated because the
        # prompt asks for the conclusion first; it carries no content, so it is
        # dropped before the segment is stored/overlayed/spoken.
        cleaned = strip_leading_preamble(cleaned)
        if len(cleaned) > MAX_SEGMENT_CHARS:
            cleaned = cleaned[:MAX_SEGMENT_CHARS]
        segments[key] = cleaned
    if not segments:
        raise CornerScriptError("台本に有効なセグメントがありません")
    return segments


def valid_script_candidate(text: str) -> bool:
    try:
        parse_script(text)
    except CornerScriptError:
        return False
    return True


def merge_script_segments(fallback: Mapping[str, object], parsed: Mapping[str, object]) -> dict:
    """Overlay parsed AI segments on the deterministic fallback.

    Every key in :data:`SEGMENT_KEYS` is guaranteed present, so a partial AI
    response still yields a complete, fact-grounded script.
    """
    merged = {key: str(fallback.get(key, "")) for key in SEGMENT_KEYS}
    for key in SEGMENT_KEYS:
        value = parsed.get(key)
        if isinstance(value, str) and value.strip():
            merged[key] = value
    return merged


_REASON_LABELS = {
    "momentum_breakout": "短期モメンタムの上振れ",
    "mean_reversion_discount": "平均からの下方乖離",
    "relative_value_lag": "相対的な出遅れ",
    "take_profit": "利確条件",
    "stop_loss": "損切り条件",
    "max_hold": "保有期限",
    "paper_lab_entry": "実験戦略の買い条件",
    "paper_lab_exit": "実験戦略の売り条件",
}


def _reason_label(code: object) -> str:
    value = str(code or "").strip()
    return _REASON_LABELS.get(value, value or "不明な条件")


def _policy_text(policy: Mapping[str, object]) -> str:
    if not policy:
        return (
            "戦略は既定のパラメータで動いており、値動きの勢いと平均回帰を組み合わせて"
            "売買の判断をします。つまり、動いたからすぐ追いかけるのではなく、"
            "動きの強さと平均からの距離が条件に合う場面だけを候補にします。"
        )
    return (
        "この戦略は、上昇の勢いがある局面では流れに乗り、平均から離れた局面では"
        "戻りを狙う二本立てです。"
        f"直近{policy.get('momentum_lookback')}本の上昇が"
        f"{_fmt_num(policy.get('momentum_threshold_bps')) or policy.get('momentum_threshold_bps')}bpsを超えたら買い、"
        f"平均回帰は{policy.get('mean_reversion_lookback')}本でz値"
        f"{_fmt_num(policy.get('mean_reversion_z')) or policy.get('mean_reversion_z')}以下、1回の投入は資金の"
        f"{_fmt_num(policy.get('max_notional_fraction')) or policy.get('max_notional_fraction')}までです。"
        "これらの数値は入口を決める境界であって、利益を保証する数字ではありません。"
    )


def _slot_guidance(facts: Mapping[str, object]) -> str:
    """Prompt rules for per-symbol slots; empty when no slot strategy is in facts."""
    if not facts.get("slot_strategies"):
        return ""
    return (
        "【銘柄別の戦略】facts.slot_strategies があるので、売買は銘柄ごとの専用の戦略で行っています。\n"
        "- 戦略を語るときは、その銘柄の name と candidate_note の狙いを噛み砕いて述べる。"
        "facts.policy は専用の戦略を持たない銘柄の既定値なので、その銘柄の戦略として語らない。\n"
        "- candidate_note の中の数字（決済数・勝ち数・損益・bpsなど）は、候補を作ったときの改善AIのメモで、今の成績ではない。"
        "今の成績として読まない。決済件数は closed_sells、損益はほかの facts から述べる。\n"
        "- 各戦略は決済 slot_summary.rotation_closed_sells 件か rotation_days 日で評価を区切り、次の案に交代する。"
        "件数が少ないうちは勝ち負けだけで良し悪しを決めない。\n"
    )


def _slot_strategy_text(facts: Mapping[str, object]) -> str:
    summary = facts.get("slot_summary") if isinstance(facts.get("slot_summary"), Mapping) else {}
    strategies = [item for item in facts.get("slot_strategies") or [] if isinstance(item, Mapping)]
    need = summary.get("rotation_closed_sells") or 10
    days = summary.get("rotation_days") or 7
    text = (
        f"今は{summary.get('slot_count')}銘柄が、それぞれ専用の戦略で売買しています。"
        f"どの戦略も決済{need}件か{days}日で評価を区切り、次の案に交代します。"
    )
    for item in strategies[:2]:
        symbol = str(item.get("symbol", "")).replace("/JPY", "")
        sells = item.get("closed_sells")
        progress = f"ここまで決済{sells}件です。" if type(sells) is int else "決済の集計はまだです。"
        # The thesis is the improvement AI's working note (bps, feature names);
        # read aloud verbatim it is jargon, so the fixed text names the strategy only.
        text += f"{symbol}の戦略は「{item.get('name') or '名前なし'}」で、" + progress
    return text + "件数が少ないうちは、勝ち負けだけで戦略の良し悪しを決めません。"


def _finite_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _pnl_interpretation(facts: Mapping[str, object]) -> str:
    """Explain what the PnL fields mean instead of leaving a number dump."""
    perf = facts.get("performance") if isinstance(facts.get("performance"), Mapping) else {}
    cumulative = _finite_float(perf.get("cumulative_pnl_jpy"))
    unrealized = _finite_float(perf.get("unrealized_pnl_jpy"))
    if cumulative is None:
        return "確定分と保有中の評価がそろっていないため、成績の方向はまだ判断待ちです。"
    if cumulative > 0 and unrealized is not None and unrealized > 0:
        return "評価上はプラスですが、保有中の利益はまだ確定していません。確定した往復でも同じ強さが出るかを見ます。"
    if cumulative > 0:
        return "数字はプラスでも、一度の利確だけで戦略成功とは決めません。確定した往復が積み上がるかを見ます。"
    if cumulative < 0:
        return "いまはマイナスなので、相場のせいにせず、どの条件で入り、どこで逃げたかを振り返る局面です。"
    return "損益は拮抗しています。勝ち負けを急いで決めず、条件が機能した場面と見送った場面を分けて見ます。"


def _pnl_text(facts: Mapping[str, object]) -> str:
    perf = facts.get("performance") if isinstance(facts.get("performance"), Mapping) else {}
    parts: list[str] = []
    cumulative = perf.get("cumulative_pnl_jpy")
    interval = perf.get("interval_realized_pnl_jpy")
    if interval is None:
        interval = perf.get("today_realized_pnl_jpy")  # deprecated compatibility alias
    unrealized = perf.get("unrealized_pnl_jpy")
    if cumulative is not None:
        parts.append(f"評価込みの累積損益は{_fmt_num(cumulative) or cumulative}円")
    else:
        parts.append("累積損益は一部の保有価格が不足していて評価待ち")
    if interval is not None:
        parts.append(f"区間の確定損益（前回説明から今回説明まで）は{_fmt_num(interval) or interval}円")
    if unrealized is not None:
        parts.append(f"現在の含み損益は{_fmt_num(unrealized) or unrealized}円")
    return "、".join(parts) + "です。" + _pnl_interpretation(facts)


def _benchmark_text(facts: Mapping[str, object]) -> str:
    performance = facts.get("performance") if isinstance(facts.get("performance"), Mapping) else {}
    benchmark = performance.get("theoretical_benchmark")
    if not isinstance(benchmark, Mapping):
        return "区間実績と理論値の比較は、まだ表示できません。"
    status = str(benchmark.get("status") or "unavailable")
    theoretical = benchmark.get("theoretical_pnl_jpy")
    actual = benchmark.get("actual_interval_realized_pnl_jpy")
    if actual is None:
        actual = benchmark.get("actual_today_realized_pnl_jpy")  # deprecated compatibility alias
    if status not in {"ready", "partial"} or theoretical is None:
        return "区間実績と理論値の比較は、区間内5分足の履歴がそろうまで待ちです。"
    theoretical_text = _fmt_num(theoretical) or str(theoretical)
    actual_text = _fmt_num(actual) if actual is not None else None
    if actual_text is None:
        actual_text = str(actual) if actual is not None else "確認待ち"
    capture = _fmt_num(benchmark.get("capture_rate_pct"))
    symbol = str(benchmark.get("best_symbol") or "対象銘柄")
    scope = "区間ここまでの暫定値" if status == "partial" else "区間の観測値"
    rate_text = f"捕捉率は{capture}%です" if capture is not None else "捕捉率は算出待ちです"
    return (
        f"{scope}で比べると、確定損益は{actual_text}円、理論値は{theoretical_text}円でした。"
        f"{symbol}を1回だけ最も有利に売買した場合の後知恵の数字で、実績との差を見ます。{rate_text}。"
    )


def _fmt_pct(value) -> str:
    try:
        if value is None:
            return "算出待ち"
        return f"{float(value):+.2f}"
    except (TypeError, ValueError, OverflowError):
        return "算出待ち"


def _chart_interpretation(view: Mapping[str, object]) -> str:
    """Turn trend/band facts into one bounded, qualitative takeaway."""
    trend = str(view.get("trend") or "")
    phrase = str(view.get("bb_phrase") or "")
    momentum = _finite_float(view.get("momentum_pct"))
    if trend == "上昇" and momentum is not None and momentum > 0:
        text = "大きな流れと直近の勢いが同じ向きなので、追随の候補にはなります"
    elif trend == "下降" and momentum is not None and momentum < 0:
        text = "大きな流れと直近の勢いが同じ向きなので、買い急ぎは避けたい場面です"
    elif trend == "上昇":
        text = "大きな流れは上ですが、直近の勢いが鈍っていないかを確認したい場面です"
    elif trend == "下降":
        text = "大きな流れが下なので、短い反発だけで底打ちとは決めない場面です"
    else:
        text = "方向感がはっきりしないため、次の足で勢いがそろうかを見ます"
    if "上限" in phrase:
        text += "。上限寄りなら、追いかけるより高値づかみを警戒します"
    elif "下限" in phrase:
        text += "。下限寄りなら、反発を待てるか、それとも弱さが続くかを見ます"
    return text + "。"


def _chart_text(facts: Mapping[str, object]) -> str:
    """Deterministic multi-timeframe walk from the public candlestick facts."""
    raw = facts.get("timeframes")
    timeframes = [item for item in raw if isinstance(item, Mapping)] if isinstance(raw, list) else []
    if not timeframes:
        return (
            "時間足チャートの解説です。今回は公開ローソクの取得が間に合わず、"
            "日足・1時間足・15分足・5分足・1分足の数字をお伝えできません。データが取れ次第、次のコーナーで扱います。"
        )
    parts = [f"時間足チャートの解説です。注目銘柄を{len(timeframes)}つの時間足で見ていきます。"]
    for view in timeframes:
        label = str(view.get("label") or view.get("timeframe") or "")
        trend = str(view.get("trend") or "不明")
        change = _fmt_pct(view.get("range_change_pct"))
        momentum = _fmt_pct(view.get("momentum_pct"))
        phrase = str(view.get("bb_phrase") or "バンド位置は算出待ち")
        bars = view.get("bars") if view.get("bars") is not None else "本数不明"
        parts.append(
            f"{label}は{trend}基調です。表示区間は{bars}本、変化率は{change}パーセント、"
            f"直近の勢いは{momentum}パーセントで、{phrase}。{_chart_interpretation(view)}"
        )
    raw_fills = facts.get("fill_timeframes")
    fills = [item for item in raw_fills if isinstance(item, Mapping)] if isinstance(raw_fills, list) else []
    if fills:
        first = fills[0]
        views = first.get("timeframes")
        view = views[0] if isinstance(views, list) and views and isinstance(views[0], Mapping) else None
        if view is not None:
            parts.append(
                f"なお直近約定の{first.get('symbol')}は、{view.get('label')}で{view.get('trend')}基調、"
                f"{view.get('bb_phrase')}です。発注の理由は約定の解説で扱います。"
            )
    parts.append("表示中のローソクは公開データの表示専用です。売買判断は戦略用5分足（保存済み終値系列）と戦略パラメータで行っています。")
    return "".join(parts)


# Plain-language label and directional interpretation for each strategy_lab
# feature (see ENTRY_FEATURES/EXIT_FEATURES in trading/strategy_lab.py -- this
# is the complete allowlisted set). "high" is what the condition means when
# the observed value sits at/above the threshold (op ">="/">"); "low" is the
# at/below case (op "<="/"<"). This turns a bare feature/threshold dump
# ("sma_gap_bpsが45.39bpsで閾値30bpsを>=") into an explanation a listener can
# act on ("移動平均からの乖離幅が45.39bpsと、移動平均を上回る勢いがあったため").
_FEATURE_GLOSS: dict[str, dict[str, str]] = {
    "return_bps": {
        "label": "直近の値上がり率", "unit": "bps",
        "high": "値上がりの勢いが十分だった", "low": "値下がりが目立った",
    },
    "zscore": {
        "label": "平均からの乖離度(zスコア)", "unit": "",
        "high": "平均よりかなり買われている(上に乖離)", "low": "平均よりかなり売られている(下に乖離)",
    },
    "rsi": {
        "label": "買われすぎ・売られすぎの指標(RSI)", "unit": "",
        "high": "買われすぎの水準", "low": "売られすぎの水準",
    },
    "sma_gap_bps": {
        "label": "移動平均からの乖離幅", "unit": "bps",
        "high": "移動平均を大きく上回る勢い", "low": "移動平均を大きく下回る弱さ",
    },
    "volatility_bps": {
        "label": "値動きの荒さ(実現ボラティリティ)", "unit": "bps",
        "high": "値動きが荒くなっている", "low": "値動きが落ち着いている",
    },
    "breakout_bps": {
        "label": "直近レンジからの突破幅", "unit": "bps",
        "high": "直近のレンジを上に突破した", "low": "直近のレンジを下に割り込んだ",
    },
    "drawdown_bps": {
        "label": "高値からの下落幅", "unit": "bps",
        "high": "高値からの下落が浅い", "low": "高値からかなり下落した",
    },
    "pnl_bps": {
        "label": "含み損益の割合", "unit": "bps",
        "high": "利益が目標水準に達した", "low": "損失が許容ラインを超えた",
    },
    "hold_minutes": {
        "label": "保有時間", "unit": "分",
        "high": "保有時間が長くなった", "low": "保有時間はまだ短い",
    },
}
_OP_WORDS = {">=": "以上", "<=": "以下", ">": "より大きく", "<": "より小さく"}


def _condition_text(signal: object) -> str:
    if not isinstance(signal, Mapping):
        return ""
    raw = signal.get("conditions")
    rows = raw if isinstance(raw, list) else []
    parts: list[str] = []
    for item in rows[:3]:
        if not isinstance(item, Mapping):
            continue
        feature = str(item.get("feature") or "")
        observed = item.get("observed")
        threshold = item.get("threshold")
        op = str(item.get("op") or "")
        lookback = item.get("lookback")
        if not (feature and observed not in (None, "") and threshold not in (None, "")):
            continue
        gloss = _FEATURE_GLOSS.get(feature, {"label": feature, "unit": "", "high": "", "low": ""})
        unit = gloss["unit"]
        look = f"、直近{lookback}本基準" if isinstance(lookback, int) else ""
        if op == "between":
            threshold_upper = item.get("threshold_upper")
            if threshold_upper in (None, ""):
                continue
            threshold_text = (
                f"{_fmt_num(threshold) or threshold}〜{_fmt_num(threshold_upper) or threshold_upper}{unit}"
            )
            op_word = "の範囲"
            interp = ""
        else:
            threshold_text = f"{_fmt_num(threshold) or threshold}{unit}"
            op_word = _OP_WORDS.get(op, op)
            interp = gloss["high"] if op in (">=", ">") else gloss["low"]
        meaning = f"（{interp}{look}）" if interp else f"（{look.lstrip('、')}）" if look else ""
        parts.append(
            f"{gloss['label']}が{_fmt_num(observed) or observed}{unit}で"
            f"閾値{threshold_text}{op_word}{meaning}"
        )
    return "、".join(parts)


# Keyword-driven topic/sentiment heuristic for the deterministic news
# fallback. Google News RSS gives only a headline (its "description" field
# is just the headline again, with no real article body), so there is no
# genuine content to summarize without fetching the linked page -- which
# this module deliberately does not do. This heuristic reads the headline
# for a topic and a directional cue and narrates *that* instead of reciting
# the headline text or naming the outlet aloud. Checked in order: an earlier
# match wins when a headline could plausibly match more than one topic.
_NEWS_TOPIC_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...], str, str, str], ...] = (
    (
        "regulation",
        ("規制", "法案", "金融庁", "sec", "上院", "下院", "議会", "当局"),
        ("否決", "廃案", "頓挫", "懸念", "延期", "困難"),
        ("可決", "承認", "前進", "成立", "明確化"),
        "規制・制度面の話題で、制度がどちらへ転ぶか足踏みしている内容です。相場の重しになり得るので続報を待ちます。",
        "規制・制度面の話題で、制度整備が前進した内容です。不透明感が薄れる材料になり得ます。",
    ),
    (
        "flows",
        ("etf", "資金流入", "資金流出", "機関投資家", "カストディ", "銀行"),
        ("流出", "撤退", "縮小"),
        ("流入", "参入", "開始", "拡大"),
        "ETFや機関投資家の資金動向に関する話題で、資金が抜けている内容です。中期的な需給の重しになり得ます。",
        "ETFや機関投資家の資金動向に関する話題で、資金が入ってきている内容です。中期的な需給の支えになり得ます。",
    ),
    (
        "price_action",
        ("価格", "相場", "btc", "ビットコイン", "イーサリアム", "eth"),
        ("下落", "下げ", "反落", "急落", "安値", "下値"),
        ("上昇", "上げ", "反発", "急騰", "高値", "上値"),
        "相場そのものの値動きに関する話題で、下向きの内容です。実際の値動きと突き合わせて確認します。",
        "相場そのものの値動きに関する話題で、上向きの内容です。実際の値動きと突き合わせて確認します。",
    ),
    (
        "technology",
        ("技術", "開発", "アップグレード", "量子", "ネットワーク"),
        (),
        (),
        "技術・開発面の話題です。すぐに値動きへ直結する材料ではありませんが、中長期の観点で押さえておきます。",
        "",
    ),
)


def _news_item_commentary(title: str) -> str:
    lowered = title.lower()
    for _key, topic_kw, negative_kw, positive_kw, negative_text, positive_text in _NEWS_TOPIC_RULES:
        if not any(kw in lowered for kw in topic_kw):
            continue
        if any(kw in lowered for kw in negative_kw) and negative_text:
            return negative_text
        if any(kw in lowered for kw in positive_kw) and positive_text:
            return positive_text
        return negative_text or positive_text or (
            "市場に関する話題ですが、見出しだけでは方向感を断定できません。実際の値動きと突き合わせて確認します。"
        )
    return (
        "個別銘柄や市場全体に関する話題です。見出し以上の詳細は確認できていないため、"
        "実際の値動きと突き合わせて確認します。"
    )


def _news_text(facts: Mapping[str, object]) -> str:
    research = facts.get("research") if isinstance(facts.get("research"), Mapping) else {}
    raw = research.get("news_items") if isinstance(research.get("news_items"), list) else []
    news = [item for item in raw if isinstance(item, Mapping) and str(item.get("title") or "").strip()]
    if not news:
        return (
            "暗号資産ニュースのコーナーです。今回は見出しの取得が間に合わず、"
            "個別のニュース解説はお休みします。取得できた次のコーナーでまとめて扱います。"
        )
    shown = news[:6]
    parts = [f"暗号資産ニュースです。今回は{len(shown)}件の話題が入っています。見出しをそのまま読み上げるのではなく、"
             "何についての話かを一件ずつかいつまんで伝えます。"]
    for index, item in enumerate(shown, start=1):
        title = str(item.get("title") or "").strip()
        parts.append(f"{index}件目は、{_news_item_commentary(title)}")
    return "".join(parts)


def _fills_text(facts: Mapping[str, object]) -> str:
    raw = facts.get("recent_fills")
    fills = [item for item in raw if isinstance(item, Mapping)] if isinstance(raw, list) else []
    if not fills:
        return "約定の解説です。直近は約定がなく、条件がそろうまで見送っています。無理に売買しないのも作戦のうちです。"
    parts = ["約定の解説です。直近の約定を1件ずつ、なぜ発注したのかまで掘り下げます。"]
    for item in fills[:3]:
        symbol = str(item.get("symbol") or "銘柄不明")
        side = "買い" if str(item.get("side")) == "buy" else "売り"
        reason = _reason_label(item.get("reason_code"))
        condition = _condition_text(item.get("signal"))
        if condition:
            if side == "買い":
                takeaway = "勢いに乗る買いなら継続、平均回帰なら反発の有無を次に見ます。"
            else:
                takeaway = "利確や損切りの条件を満たしたため、次の機会へ資金を戻す判断です。"
            parts.append(f"{symbol}の{side}は、{condition}を満たしたため発注しています。{takeaway}")
        else:
            parts.append(
                f"{symbol}の{side}約定は記録がありますが、発注根拠の詳細が残っていないため、"
                f"価格と{reason}だけをお伝えします。"
            )
    parts.append("表示中のチャートは参考です。実際の判断は戦略用5分足（保存済み終値系列）と戦略パラメータで行っています。")
    return "".join(parts)


def _review_text(facts: Mapping[str, object]) -> str:
    raw = facts.get("round_trips")
    trips = [item for item in raw if isinstance(item, Mapping)] if isinstance(raw, list) else []
    if not trips:
        return (
            "往復の振り返りです。買ってから売って損益が確定した取引はまだありません。"
            "保有中の分は決済した時点で、判断の良し悪しをここで検証します。"
        )
    parts = ["往復の振り返りです。買ってから売って損益が確定した取引を1件ずつ、判断が正しかったのか見ます。"]
    for item in trips[:3]:
        symbol = str(item.get("symbol") or "銘柄不明")
        entry_reason = _reason_label(item.get("entry_reason"))
        exit_reason = _reason_label(item.get("exit_reason"))
        entry = _condition_text(item.get("entry_signal"))
        realized = item.get("realized_jpy")
        hold = item.get("hold_sec")
        hold_min = f"{float(hold) / 60:.0f}分" if isinstance(hold, (int, float)) else "保有時間不明"
        if isinstance(realized, bool):
            pnl = None
        else:
            try:
                pnl = float(realized)
            except (TypeError, ValueError, OverflowError):
                pnl = None
        if pnl is not None and not math.isfinite(pnl):
            pnl = None
        if pnl is None:
            outcome = "損益は記録不明です。"
        else:
            realized_text = _fmt_num(realized) or str(realized)
            if pnl > 0:
                verdict = "利益"
            elif pnl < 0:
                verdict = "損失"
            else:
                verdict = "損益なし"
            outcome = f"{realized_text}円の{verdict}です。"
        entry_text = f"（{entry}）" if entry else ""
        if pnl is not None and pnl > 0:
            lesson = "利益にはなりましたが、根拠が再現した結果か、たまたま追い風だったかを分けて見ます。"
        elif pnl is not None and pnl < 0:
            lesson = "損失でしたが、条件どおりに撤退できたかまで含めて評価します。"
        elif pnl == 0:
            lesson = "損益はゼロなので、プラスマイナスの結果とは分けて判断の再現性を見ます。"
        else:
            lesson = "損益が記録不明のため、出口の判断はまだ保留です。"
        parts.append(
            f"{symbol}は{entry_reason}{entry_text}で入り、{exit_reason}で出口、{hold_min}保有で"
            f"{outcome}{lesson}次に同じ形が来たらどうするかを"
            "ここで切り分け、改善側の検証条件に渡します。"
        )
    return "".join(parts)


def _live_text(facts: Mapping[str, object]) -> str:
    """Deterministic LIVE (real money) announcement from ``facts.live``."""
    live = facts.get("live") if isinstance(facts.get("live"), Mapping) else {}
    if not live.get("available"):
        return ("ここからは実取引の結果ですが、今は記録を読めないため、"
                "数字はお伝えできません。読めるようになったら発表します。")
    parts = ["ここからは実取引の結果です。"]
    capital = _fmt_num(live.get("capital_jpy"))
    deployed = _fmt_num(live.get("deployed_jpy"))
    equity = _fmt_num(live.get("equity_jpy"))
    if capital is not None:
        text = f"総資金は{capital}円"
        if deployed is not None:
            text += f"、投入額は{deployed}円"
        if equity is not None:
            text += f"、総資産は{equity}円"
        parts.append(text + "です。")
    cumulative = _fmt_num(live.get("cumulative_pnl_jpy"))
    realized = _fmt_num(live.get("realized_pnl_jpy"))
    unrealized = _fmt_num(live.get("unrealized_pnl_jpy"))
    if cumulative is not None or realized is not None:
        text = "損益は"
        details = []
        if cumulative is not None:
            details.append(f"累計{cumulative}円")
        if realized is not None:
            details.append(f"確定{realized}円")
        if unrealized is not None:
            details.append(f"含み{unrealized}円")
        parts.append(text + "、".join(details) + "です。")
    interval = _fmt_num(live.get("interval_realized_pnl_jpy"))
    if interval is not None:
        count = int(live.get("interval_fill_count") or 0)
        parts.append(f"前回の解説からの確定損益は{interval}円、区間の約定は{count}件です。")
    comparison = live.get("prior_comparison") if isinstance(live.get("prior_comparison"), Mapping) else {}
    delta = comparison.get("delta") if isinstance(comparison.get("delta"), Mapping) else {}
    if comparison.get("status") == "ready":
        pieces = []
        for key, label in (("cumulative_pnl_jpy", "累計損益"), ("equity_jpy", "総資産"),
                           ("unrealized_pnl_jpy", "含み損益")):
            value = _fmt_num(delta.get(key))
            if value is not None:
                pieces.append(f"{label}は前回比{value}円")
        if pieces:
            parts.append("、".join(pieces) + "です。")
    positions = [item for item in live.get("open_positions_top") or [] if isinstance(item, Mapping)]
    if positions:
        _named_parts = []
        for item in positions[:2]:
            _mv = _fmt_num(item.get('market_value_jpy'))
            _up = _fmt_num(item.get('unrealized_pnl_jpy'))
            _mv_text = f"評価額{_mv}円" if _mv is not None else "評価待ち"
            _up_text = f"含み損益{_up}円" if _up is not None else "含み損益評価待ち"
            _named_parts.append(f"{item.get('symbol')}は{_mv_text}、{_up_text}")
        named = "、".join(_named_parts)
        parts.append(f"保有では{named}です。")
    elif int(live.get("open_position_count") or 0) == 0:
        parts.append("いまは保有がありません。")
    trips = [item for item in live.get("round_trip_details") or [] if isinstance(item, Mapping)]
    if trips:
        item = trips[0]
        hours = float(item.get("holding_seconds") or 0) / 3600
        outcome = "勝ち" if item.get("win") else "負け"
        parts.append(f"直近の往復では{item.get('symbol')}を{hours:.1f}時間保有して{_fmt_num(item.get('realized_pnl_jpy'))}円、{outcome}でした。")
    fills = [item for item in live.get("interval_fills") or [] if isinstance(item, Mapping)]
    if fills:
        item = fills[0]
        side = "買い" if item.get("side") == "buy" else "売り"
        parts.append(f"区間の新しい約定は{item.get('symbol')}の{side}{_fmt_num(item.get('notional_jpy'))}円です。")
    promoted = live.get("last_promotion") if isinstance(live.get("last_promotion"), Mapping) else None
    if promoted and promoted.get("symbols"):
        parts.append("PAPERで成績の良かった戦略が、" + "、".join(promoted["symbols"])
                     + "で本番へ自動で昇格しています。")
    if live.get("free_strategy"):
        parts.append("AIが書いた自由戦略も本番で動いています。")
    if live.get("safety_trips"):
        parts.append("安全装置が作動していて、新しい買いは止まっています。次は原因解消と約定記録を確認します。")
    else:
        parts.append("次は含み損益の変化と、区間約定の続きを見ます。")
    return "".join(parts)


def _free_strategy_text(facts: Mapping[str, object]) -> str:
    free = facts.get("free_strategies") if isinstance(facts.get("free_strategies"), Mapping) else {}
    items = [item for item in free.get("experiments") or [] if isinstance(item, Mapping)]
    if not free.get("available") or not items:
        return ""
    described = []
    for item in items[:2]:
        label = str(item.get("name") or "名前なし")
        family = str(item.get("family") or "")
        phase = str(item.get("phase") or "")
        detail = f"{label}"
        qualifiers = [text for text in (family, f"{phase}フェーズ" if phase else "") if text]
        if qualifiers:
            detail += f"（{'、'.join(qualifiers)}）"
        pnl = _fmt_num(item.get("net_pnl_jpy"))
        detail += f"は純損益{pnl}円" if pnl is not None else "はまだ集計待ち"
        if item.get("stale"):
            detail += "ですが、観測が古く健全性の確認が必要です"
        described.append(detail)
    text = "AIが書いた自由戦略では、" + "、".join(described) + "です。"
    candidate = free.get("promotion_candidate") if isinstance(free.get("promotion_candidate"), Mapping) else None
    if candidate:
        e_value = candidate.get("e_value")
        blocks = candidate.get("blocks")
        if e_value is not None or blocks is not None:
            try:
                score = f"{float(e_value):.3f}".rstrip("0").rstrip(".") if e_value is not None else "不明"
            except (TypeError, ValueError, OverflowError):
                score = str(e_value)
            text += f"昇格候補の評価値は{score}、ブロックは{blocks if blocks is not None else '未集計'}です。"
    return text


def render_fallback(facts: Mapping[str, object]) -> dict:
    """Deterministic narration from the same trading/research facts."""
    positions = facts.get("open_positions_top") or []
    focus = facts.get("focus") if isinstance(facts.get("focus"), Mapping) else {}
    improvement = facts.get("improvement") if isinstance(facts.get("improvement"), Mapping) else {}

    if focus.get("symbol") and _fmt_num(focus.get("change_pct")) is not None:
        direction = "上向き" if float(focus["change_pct"]) > 0 else (
            "下向き" if float(focus["change_pct"]) < 0 else "横ばい")
        corner = (
            f"市場概況です。注目中の{focus['symbol']}は観測期間で{direction}です。"
            "この値動きを、売買判断を考えるための背景として見ます。"
        )
    else:
        corner = "市場概況です。確認できる価格の動きが不足しているため、相場の方向を断定せず、データの更新を待ちます。"

    result = (
        f"まず成績の読み方です。{_pnl_text(facts)}模擬資金は{_fmt_num(facts.get('capital_jpy')) or facts.get('capital_jpy')}円、"
        f"投入は{_fmt_num(facts.get('deployed_jpy')) or facts.get('deployed_jpy')}円、保有は{facts.get('position_count', len(positions))}銘柄です。"
    )
    if positions and isinstance(positions[0], Mapping) and positions[0].get('symbol'):
        result += f"保有の代表例は{positions[0]['symbol']}です。"
    result += _benchmark_text(facts)
    result += _free_strategy_text(facts)

    improve = (
        "最後に改善です。利益が出ていても一回の利確だけで作戦成功とは決めませんし、"
        "損失なら相場のせいにして逃げません。累積損益、区間の確定損益、含み損益と見送りの偏りを"
        "並べて、エントリー条件と投入額がちゃんと仕事をしているかを次の改善で検証します。"
    )
    if improvement:
        improve += (
            f"前回の改善は{improvement.get('status')}で、戦略は"
            + ("更新されています。" if improvement.get("changed") else "変更なしでした。")
        )
    improve += "ニュースは仮説の材料にとどめ、取引結果で裏付けが取れない案は採用しません。"

    return {
        "corner": corner,
        "news": _news_text(facts),
        "chart": _chart_text(facts),
        "strategy": (_slot_strategy_text(facts) if facts.get("slot_strategies")
                     else _policy_text(dict(facts.get("policy") or {}))),
        "result": result,
        "live": _live_text(facts),
        "fills": _fills_text(facts),
        "review": _review_text(facts),
        "improve": improve,
    }


def generate_corner_script(
    g: GlobalConfig,
    *,
    trading_dir,
    policy: StrategyPolicy | None = None,
    agents: str,
    timeout: int = 180,
    dry_run: bool = False,
    now=None,
    timeframe_facts: Mapping[str, object] | None = None,
) -> dict:
    """Return the narration segments; optional public data never fails the caller."""
    target = Path(trading_dir)
    moment = time.time() if now is None else float(now)
    cleaned_agents = (agents or "").strip()
    real_ai = (
        not dry_run
        and bool(cleaned_agents)
        and g is not None
        and os.environ.get("DOCICH_ALLOW_REAL_AI") == "1"
    )

    research_context: dict = {}
    if real_ai:
        try:
            research_context = prepare_research_context(target, now=moment, env=os.environ)
        except Exception:
            # Network/public-research failures are commentary degradation only.
            research_context = {}

    # Multi-timeframe public candles (Issue #348). Fetched once per corner for
    # both the AI and the deterministic fallback; a failure is commentary
    # degradation only. Gated on the real-AI contract so tests and offline
    # calls never touch the network, and tests can inject a fixed block.
    tf_context: Mapping[str, object] = timeframe_facts if isinstance(timeframe_facts, Mapping) else {}
    if not tf_context and real_ai:
        try:
            from .timeframe_chart import build_narration_facts

            tf_context = build_narration_facts(target, now=moment)
        except Exception:
            tf_context = {}

    try:
        effective = policy if policy is not None else load_strategy_policy(target)
        facts = build_facts(target, now=moment, policy=effective, timeframes=tf_context)
        if research_context:
            facts["research"] = research_context
    except Exception as exc:
        return {
            "source": "fallback",
            "reason": _safe_reason(exc),
            "segments": render_fallback({}),
        }
    fallback = render_fallback(facts)

    # Do not advance the explanation cursor here. This function can return a
    # dry-run/fallback script and has no durable explanation record to commit.
    # M2 must commit that record and its cursor together at the manager boundary.

    if dry_run:
        return {"source": "fallback", "reason": "dry-run", "segments": fallback}
    if not cleaned_agents:
        return {"source": "fallback", "reason": "no-agents", "segments": fallback}
    if os.environ.get("DOCICH_ALLOW_REAL_AI") != "1":
        return {"source": "fallback", "reason": "real-ai-disabled", "segments": fallback}

    try:
        prompt = build_prompt(facts)
        raw = generate_text(
            g, label=SCRIPT_LABEL, agents=cleaned_agents, prompt_text=prompt, timeout=timeout,
            validator=valid_script_candidate,
        )
        model_data = extract_json_object(raw)
        parsed = parse_script(raw)
    except CornerScriptError as exc:
        # Record which half failed (type only, never model output): no JSON
        # object at all vs JSON without usable narration segments.
        message = str(exc)
        kind = "no-json-object" if "抽出" in message else "no-usable-segments"
        return {"source": "fallback", "reason": f"CornerScriptError:{kind}", "segments": fallback}
    except Exception as exc:
        return {"source": "fallback", "reason": _safe_reason(exc), "segments": fallback}

    # A partial AI response keeps its good segments; only the missing ones use
    # the deterministic fallback text. `source` records whether that happened.
    missing = [key for key in SEGMENT_KEYS if key not in parsed]
    segments = merge_script_segments(fallback, parsed)
    research_status = None
    if research_context and isinstance(model_data, Mapping):
        try:
            finalized = finalize_research_result(target, research_context, model_data, now=moment)
            research_status = finalized.get("status")
        except Exception:
            research_status = "finalize-failed"
    return {
        "source": "ai" if not missing else "ai-partial",
        "reason": None,
        "segments": segments,
        "fallback_segments": missing,
        "research_status": research_status,
    }


# --- Single-slot narration ----------------------------------------------------
# "covered" is the full list of segments already spoken in this corner, each
# summarised by covered_entry() as label + opening sentence + key figures.
# Labels alone were not enough: on 2026-09-23 a 58-segment corner re-told the
# same 理論値 comparison 9 times under fresh labels, and the list was also cut
# to the latest 24 so early topics were forgotten entirely.

NEXT_SCRIPT_LABEL = "CORNER:paper-next"

COVERED_SUMMARY_CHARS = 60
COVERED_MAX_FIGURES = 4
# Figures that identify what a segment was about: a number with a unit or a
# decimal part. Single-digit counts (「1銘柄」「4つ」) and timeframe names
# (「5分足」) are too generic to tell segments apart, so they are skipped.
_COVERED_FIGURE_RE = re.compile(
    r"(?:マイナス)?(?:\d[\d,万億]*\.\d+|\d[\d,万億]+)"
    r"(?:円|%|％|bps|ベーシスポイント|銘柄|市場|本|件|分|秒)(?!足)"
    r"|(?:マイナス)?\d[\d,万億]*\.\d+"
)
_SENTENCE_END_RE = re.compile(r"[。！？!?]")


def covered_entry(topic: object, text: object) -> str:
    """Summarise one spoken segment for the narrator's "already said" list."""
    label = str(topic or "").strip().replace("\n", " ")
    body = strip_leading_preamble(str(text or "").strip().replace("\n", " "))
    match = _SENTENCE_END_RE.search(body)
    first = body[: match.end()] if match else body
    if len(first) > COVERED_SUMMARY_CHARS:
        first = first[:COVERED_SUMMARY_CHARS] + "…"
    figures: list[str] = []
    for found in _COVERED_FIGURE_RE.findall(body):
        if found not in figures:
            figures.append(found)
        if len(figures) >= COVERED_MAX_FIGURES:
            break
    parts = [part for part in (label, first) if part]
    entry = "：".join(parts)
    if figures:
        entry += f"（数字: {'、'.join(figures)}）"
    return entry


def build_next_prompt(
    facts: Mapping[str, object], covered: Sequence[object] | None = None,
    target_key: str | None = None,
) -> str:
    """Prompt for one specified segment; untargeted callers retain the legacy API."""
    if target_key is not None and target_key not in SEGMENT_KEYS:
        raise ValueError("invalid narration target")
    facts_json = json.dumps(dict(facts), ensure_ascii=False, sort_keys=True)
    covered_list = [str(item).strip() for item in (covered or []) if str(item).strip()]
    covered_text = (
        "\n" + "\n".join(f"{index}. {item}" for index, item in enumerate(covered_list, start=1))
        if covered_list
        else "（まだ何も話していません）"
    )
    # The news slot doubles as the sequential narration's research pass: it is
    # the only slot asked for the structured hypotheses the end-of-corner
    # improvement consumes. Only requested when public research exists, so the
    # other seven slots keep their plain one-segment contract.
    research = facts.get("research") if isinstance(facts.get("research"), Mapping) else {}
    news_hints = target_key == "news" and bool(research.get("news_items"))
    hints_guidance = (
        "【改善への接続】\n"
        "- ニュース分析からBOT改善に有用な仮説がある場合だけ improvement_hints に構造化してください。無理に案を作らないでください。\n"
        "- kind は parameter / feature / risk / data のいずれか。各案に根拠(evidence)と確信度(confidence: low/medium/high)を付けます。\n"
        "- ニュース単発を根拠に自動売買ルールを直接追加する提案は禁止。検証方法・反証条件をrationaleに含めてください。\n"
        if news_hints else ""
    )
    hints_suffix = (
        ', "improvement_hints": [{"kind": "parameter|feature|risk|data", "title": "短い日本語", '
        '"rationale": "検証方法と反証条件", "evidence": "根拠", "confidence": "low|medium|high"}]'
        if news_hints else ""
    )
    free_guidance = ""
    if target_key in (None, "result"):
        free_guidance = (
            "【自由戦略の解説】\n"
            "- result 枠では facts.free_strategies を確認し、利用できる候補があれば name・family・phase・net_pnl_jpy を具体的に解説する。\n"
            "- promotion_candidate があれば e_value と blocks から昇格判定の状況を噛み砕き、stale=true などヘルス異常があればその意味も述べる。\n"
            "- available=false または候補が空なら、捏造せず簡潔に触れるか省略する。\n"
        )
    chart_guidance = ""
    if target_key == "chart":
        chart_guidance = (
            "【時間足チャートの解説】\n"
            "- facts.timeframes に含まれる全ての時間足（日足・1時間足・15分足・5分足・1分足）の公開ローソクを、"
            "存在する範囲で順に解説してください。4つに切り詰めないでください。\n"
            "- 取得できない時間足は取得できていないと述べ、足や数値を補わないでください。\n"
            "- 公開OHLCの5分足は表示専用です。売買判断に使う戦略用5分足（保存済み終値系列）と混同しないでください。\n"
        )
    news_guidance = ""
    if target_key == "news":
        news_items = research.get("news_items") if isinstance(research.get("news_items"), list) else []
        backend = str(research.get("research_backend") or "")
        if backend == "websearch_verified_body" and news_items:
            news_guidance = (
                "【ニュース本文の取得状態: 検証済み本文】\n"
                "- news_items.summary はHTTPS本文からreceipt/hash検証を通した抜粋です。抜粋に書かれた事実を中心に説明し、"
                "媒体・本文の事実とあなたの分析を分けてください。抜粋にない詳細や因果は補わないでください。\n"
            )
        elif backend == "google_news_wikipedia" and news_items:
            news_guidance = (
                "【ニュース本文の取得状態: 見出しとRSS要約のみ】\n"
                "- Google News RSSのtitle/source/published_at/summaryだけが根拠です。summaryも記事全文ではありません。"
                "本文を読んだように語らず、見出しから確認できる範囲と推測を分け、方向や因果を断定しないでください。\n"
            )
        else:
            news_guidance = (
                "【ニュース本文の取得状態: 取得失敗または対象なし】\n"
                "- 信頼できるニュース項目は取得できていません。存在しない記事・見出し・媒体を作らず、"
                "取得できなかったことを短く明示してください。ニュース枠は省略せず、他の実データとの関係だけを慎重に述べてください。\n"
            )
    label = SEGMENT_LABELS.get(target_key, "")
    if target_key == "strategy" and facts.get("slot_strategies"):
        label = "銘柄別の戦略"
    target_instruction = (
        f"【今回の固定枠】{target_key}（{label}）。"
        "この枠の内容だけを書き、別の枠の説明や総括を混ぜないでください。"
        "新しい切り口が少なくてもこの枠を省略せず、factsで裏付けられる範囲だけを述べてください。\n"
        if target_key is not None else
        "【切り口の例】今日の相場の見取り図、ニュースの含意、時間足チャート、戦略パラメータの狙い、"
        "損益と保有、直近約定の理由、往復の振り返り、次回改善で検証したいこと。\n"
    )
    response_instruction = (
        '次のJSONだけを出力してください。'
        f'{{"slot": "{target_key}", "topic": "短い日本語ラベル", "text": "本文"{hints_suffix}}}\n'
        "doneは出力しないでください。\n"
        if target_key is not None else
        'もう話す価値のある新しい切り口が無いと判断したら、次のJSONだけを出力してください。\n'
        '{"done": true}\n'
        'それ以外の場合は、次のJSONだけを出力してください。\n'
        '{"topic": "切り口を表す短い日本語ラベル", "text": "本文"}\n'
    )
    return (
        "あなたは暗号通貨コーナーのラジオMC兼リサーチャーです。"
        f"\n{_PAPER_MERIKEN_PERSONA}"
        "以下の実データ(facts)だけを根拠に、"
        "次の読み上げセグメントを1つだけ作ってください。存在しない数値・銘柄・ニュース・因果関係は絶対に作らないでください。\n"
        f"{facts_json}\n\n"
        f"【話し済みの切り口】{covered_text}\n"
        f"{target_instruction}"
        f"{_slot_guidance(facts)}"
        f"{news_guidance}"
        f"{free_guidance}"
        f"{chart_guidance}"
        f"{_LIVE_RULES if target_key in (None, 'live', 'result') else ''}"
        "【話し方】\n"
        "- です・ます調の自然な話し言葉。いちばん伝えたいことを最初の文で言い、その後に理由や数字を添える。\n"
        "- 冒頭に「結論からお伝えしますと」「まず結論ですが」のような前口上・枕詞を置かない。"
        "「結論は、」「結論として」「結論から言うと」も含め、「結論」という語で話し始めない。"
        "前置きなしで最初の文から内容そのものを言う。\n"
        "- 解説は、一般の視聴者にすぐ伝わる、一般的で平易な言葉にする。専門用語・略語・専門家の言い回しは原則避け、"
        "避けて通れない用語は、意味を一言で噛み砕いてから使う。抽象的な指標や戦略は、身近なたとえに置き換えて説明する。\n"
        "- factsを順番に復唱するだけは禁止。数字同士を比較し、意味を説明する。\n- 画面上でPAPER/LIVEは明示されているため、「実際の取引ではありません」「模擬売買です」「仮想資金です」などの免責や前置きを毎スロット繰り返さない。\n"
        "- 金額・価格・指標などの数値は小数点以下を読まず、整数で読む（例: 12,346円）。ただし整数部が0の小さな数量"
        "（0.3、-0.5 など1未満）だけは小数第2位まで言い、0.001のような極小数量はそのまま。\n"
        "- 事実と推測を言い分け、ニュースの見出しをそのまま読み上げない。\n"
        "- 同じ文型・同じオチを繰り返さない。箇条書き、見出し、マークダウンは禁止。\n"
        "【重複の禁止】話し済み一覧にある事実・比較・数字を主題にした話は、見出しや言い回しを変えても"
        "同じ切り口とみなし、もう一度話さない（別の話の補足として一言触れるのは可）。"
        "数字が少し更新されただけの同じ比較も話し済みとみなす。\n"
        f"{hints_guidance}"
        f"{response_instruction}"
        f"textは日本語で{MIN_SEGMENT_CHARS}〜{MAX_SEGMENT_CHARS}文字程度にすること。"
        "JSONは1行で出力し、文字列値の中に改行や制御文字を入れないこと。JSON以外は出力しないこと。"
    )


def parse_next_narration(text: str, target_key: str | None = None) -> dict:
    """Parse one next-narration response.

    Returns ``{"status": "done"}`` for an explicit exhaustion signal, or
    ``{"status": "item", "topic", "text"}`` for a usable segment. Malformed
    output raises :class:`CornerScriptError` so the caller can retry and, if it
    never recovers, distinguish a generation failure from material exhaustion.
    """
    data = extract_json_object(text)
    if not isinstance(data, Mapping):
        raise CornerScriptError("次の台本のJSONオブジェクトを抽出できません")
    if data.get("done") is True:
        if target_key is None:
            return {"status": "done"}
        raise CornerScriptError("固定枠の次の台本に有効な本文がありません")
    if target_key is not None and data.get("slot") != target_key:
        raise CornerScriptError("次の台本の枠が一致しません")
    body = data.get("text")
    if not isinstance(body, str) or not body.strip():
        raise CornerScriptError("次の台本に有効な本文がありません")
    cleaned = body.strip().replace("\n", " ")
    # Same spoken lead-in removal as parse_script: the segment is spoken as
    # soon as it is generated, so the preamble must not survive parsing.
    cleaned = strip_leading_preamble(cleaned)
    if len(cleaned) > MAX_SEGMENT_CHARS:
        cleaned = cleaned[:MAX_SEGMENT_CHARS]
    topic = data.get("topic")
    label = topic.strip().replace("\n", " ")[:40] if isinstance(topic, str) and topic.strip() else cleaned[:20]
    item = {"status": "item", "topic": label, "text": cleaned}
    if target_key == "news":
        # The news slot carries the bounded research analysis and the optional
        # structured hypotheses; generate_next_narration persists them through
        # finalize_research_result so the end-of-corner improvement receives
        # researched hypotheses instead of an eternal "prepared" record.
        item["news_analysis"] = cleaned
        hints = data.get("improvement_hints")
        if isinstance(hints, list):
            item["improvement_hints"] = hints[:4]
    return item


def _generation_model_metadata(value: object) -> str:
    from .soren_output import clean_generation_model_metadata

    return clean_generation_model_metadata(value)


def valid_next_narration_candidate(text: str, target_key: str | None = None) -> bool:
    try:
        parse_next_narration(text, target_key)
    except CornerScriptError:
        return False
    return True


def generate_next_narration(
    g: GlobalConfig,
    *,
    trading_dir,
    agents: str,
    timeout: int = 180,
    covered: Sequence[object] | None = None,
    target_key: str | None = None,
    now=None,
    policy: StrategyPolicy | None = None,
    timeframe_facts: Mapping[str, object] | None = None,
    env: Mapping[str, str] | None = None,
) -> dict:
    """Generate the single next narration segment from the freshest facts.

    Distinguishes exhaustion (``status="done"``) from any failure
    (``status="failed"`` with a bounded, non-secret ``reason``). The caller owns
    the real-AI gate and the fallback policy; failures are returned, never
    raised, so a broken model chain cannot crash the corner loop. ``env``
    carries the dispatch environment for concurrent callers that must not
    mutate the process-wide gate.
    """
    target = Path(trading_dir)
    moment = time.time() if now is None else float(now)
    cleaned_agents = (agents or "").strip()
    if not cleaned_agents:
        return {"status": "failed", "reason": "no-agents"}
    effective_env = os.environ if env is None else env
    if effective_env.get("DOCICH_ALLOW_REAL_AI") != "1":
        return {"status": "failed", "reason": "real-ai-disabled"}

    research_context: dict = {}
    try:
        research_context = prepare_research_context(target, now=moment, env=effective_env)
    except Exception:
        research_context = {}
    tf_context: Mapping[str, object] = timeframe_facts if isinstance(timeframe_facts, Mapping) else {}
    if not tf_context:
        try:
            from .timeframe_chart import build_narration_facts

            tf_context = build_narration_facts(target, now=moment)
        except Exception:
            tf_context = {}

    try:
        effective = policy if policy is not None else load_strategy_policy(target)
        facts = build_facts(target, now=moment, policy=effective, timeframes=tf_context)
        if research_context:
            facts["research"] = research_context
    except Exception as exc:
        return {"status": "failed", "reason": _safe_reason(exc)}

    # A generated segment is not durable until the manager saves it. Advancing
    # the cursor here could skip fills if the following state write fails.
    # Keep M2 fail-closed until record and cursor share one transaction.

    try:
        prompt = build_next_prompt(facts, covered, target_key)
        raw = generate_text(
            g, label=NEXT_SCRIPT_LABEL, agents=cleaned_agents, prompt_text=prompt,
            timeout=timeout, env=env,
            validator=lambda text: valid_next_narration_candidate(text, target_key),
        )
        item = parse_next_narration(raw, target_key)
        generation_model = _generation_model_metadata(getattr(raw, "agent", ""))
        if generation_model and isinstance(item, dict) and item.get("status") == "item":
            item["generation_model"] = generation_model
        if (
            isinstance(item, Mapping)
            and item.get("status") == "item"
            and "news_analysis" in item
            and isinstance(research_context, Mapping)
            and research_context.get("status") == "prepared"
        ):
            try:
                finalize_research_result(
                    target,
                    research_context,
                    {
                        "news_analysis": item.get("news_analysis"),
                        "improvement_hints": item.get("improvement_hints"),
                    },
                    now=moment,
                )
            except Exception:
                # Research persistence is improvement/commentary support only;
                # it must never lose the segment that was already generated.
                pass
        return item
    except CornerScriptError as exc:
        message = str(exc)
        kind = "no-json-object" if "抽出" in message else "no-usable-segment"
        return {"status": "failed", "reason": f"CornerScriptError:{kind}"}
    except Exception as exc:
        return {"status": "failed", "reason": _safe_reason(exc)}
