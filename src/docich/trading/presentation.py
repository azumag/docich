"""Persistent presentation mode and deterministic PAPER notification wording."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Mapping

from ..overlay_queue import OVERLAY_TITLE_LIMIT, validate_event

MODES = {"compact", "detailed"}
_REASON_TEXT = {
    "momentum_breakout": "短期モメンタムの上振れ",
    "mean_reversion_discount": "平均からの下方乖離",
    "relative_value_lag": "同一建値グループ内の相対的な出遅れ",
    "take_profit": "利確条件",
    "stop_loss": "損切り条件",
    "max_hold": "保有期限",
    "paper_lab_entry": "実験戦略の買い条件",
    "paper_lab_exit": "実験戦略の売り条件",
}
_FAILURE_TEXT = {
    "insufficient_depth": "板不足",
    "below_min_amount": "最低注文数量未満",
    "below_min_cost": "最低注文金額未満",
    "no_inventory": "保有なし",
    "take_profit": "利確",
    "stop_loss": "損切",
    "max_hold": "保有期限",
    "market_constraints_missing": "市場制約不足",
    "market_order_disabled": "成行注文停止",
    "circuit_status_stale": "サーキット状態が古い",
    "depth_stale": "板情報が古い",
}


class PresentationError(ValueError):
    """Raised for corrupt/unsafe presentation state or event payloads."""


@dataclass(frozen=True)
class PresentationState:
    mode: str
    updated_at: float | None


@dataclass(frozen=True)
class RenderedNotification:
    overlay_event: dict[str, object]
    speech_text: str


def _validate_mode(mode: str) -> str:
    value = str(mode or "").strip().lower()
    if value not in MODES:
        raise PresentationError("presentation mode must be compact or detailed")
    return value


def read_presentation(path: Path) -> PresentationState:
    target = Path(path)
    if not target.is_file():
        return PresentationState("compact", None)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PresentationError("presentation state is corrupt") from exc
    if not isinstance(raw, dict) or set(raw) - {"schema_version", "mode", "updated_at"}:
        raise PresentationError("presentation state schema is invalid")
    if raw.get("schema_version") != 1:
        raise PresentationError("presentation state schema is invalid")
    mode = _validate_mode(raw.get("mode"))
    updated = raw.get("updated_at")
    if updated is None:
        updated_at = None
    else:
        try:
            updated_at = float(updated)
        except (TypeError, ValueError) as exc:
            raise PresentationError("presentation updated_at is invalid") from exc
        if not math.isfinite(updated_at):
            raise PresentationError("presentation updated_at is invalid")
    return PresentationState(mode, updated_at)


def write_presentation(path: Path, mode: str, *, now: float) -> PresentationState:
    target = Path(path)
    value = _validate_mode(mode)
    timestamp = float(now)
    if not math.isfinite(timestamp):
        raise PresentationError("presentation updated_at is invalid")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"schema_version": 1, "mode": value, "updated_at": timestamp}, handle,
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush(); os.fsync(handle.fileno())
        os.replace(tmp, target)
        try: os.chmod(target, 0o600)
        except OSError: pass
    finally:
        tmp.unlink(missing_ok=True)
    return PresentationState(value, timestamp)


def _decimal(value, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PresentationError(f"{label} is invalid") from exc
    if not result.is_finite():
        raise PresentationError(f"{label} is invalid")
    return result


def _money(value) -> str:
    amount = _decimal(value, "money")
    if amount == amount.to_integral_value():
        return f"{int(amount):,}"
    return f"{amount:,.4f}".rstrip("0").rstrip(".")


def _signed_money(value) -> tuple[str, str]:
    amount = _decimal(value, "pnl")
    if amount > 0:
        return f"+{_money(amount)}", "プラス"
    if amount < 0:
        return f"-{_money(-amount)}", "マイナス"
    return _money(amount), "プラスマイナスゼロ"


def _title_yen(value: object) -> str:
    """Round a PAPER P/L amount to the nearest yen for the visual headline.

    Keep the original decimal P/L in accounting and speech. Use half-up to
    round positive and negative halves symmetrically; never print signed zero.
    """
    rounded = _decimal(value, "pnl").to_integral_value(rounding=ROUND_HALF_UP)
    if rounded > 0:
        return f"+{int(rounded):,}円"
    if rounded < 0:
        return f"{int(rounded):,}円"
    return "0円"


def _portfolio_pnl(status: Mapping[str, object] | None) -> tuple[str, str]:
    """Brief, truthful mark-to-market P/L from the published PAPER snapshot.

    Missing or incomplete marks are not zero, and realized totals must not be
    mistaken for cumulative P/L while any position is unpriced.
    """
    perf = status.get("performance_summary") if isinstance(status, Mapping) else None
    if not isinstance(perf, Mapping) or perf.get("complete") is not True:
        return ("含み損益 評価待ち / 累計損益 評価待ち",
                "現在の含み損益と評価込み累計損益は評価待ちです。")

    def shown(value: object) -> tuple[str, str]:
        numeric = _decimal(value, "performance pnl")
        _, spoken_sign = _signed_money(numeric)
        speech = "0円" if numeric == 0 else f"{spoken_sign}{_money(abs(numeric))}円"
        return _title_yen(numeric), speech

    try:
        unrealized, unrealized_speech = shown(perf.get("unrealized_pnl_jpy"))
        cumulative, cumulative_speech = shown(perf.get("cumulative_pnl_jpy"))
    except PresentationError:
        return ("含み損益 評価待ち / 累計損益 評価待ち",
                "現在の含み損益と評価込み累計損益は評価待ちです。")
    return (
        f"含み損益 {unrealized} / 累計損益 {cumulative}",
        f"現在の含み損益は{unrealized_speech}、評価込み累計損益は{cumulative_speech}です。",
    )


def _pnl_overlay_title(prefix: str, pnl_text: str, *, trade_pnl: str | None = None) -> str:
    """Show P/L prominently, without repeating it in the notification body.

    Titles have a hard limit in the shared overlay queue. If an unusually
    large number would exceed it, do not clip digits into a false amount.
    """
    compact = (
        pnl_text.replace("含み損益 ", "含み ")
        .replace("累計損益 ", "累計 ")
        .replace(" / ", "｜")
    )
    # Show transaction P/L first and portfolio P/L next. Currency pairs and
    # reasoning stay in the body to keep the first title line readable.
    marks = compact.split("｜")
    if len(marks) == 2:
        marks.reverse()  # cumulative, then unrealized
    parts = [prefix]
    if trade_pnl is not None:
        parts.append(trade_pnl)
    parts.extend(marks)
    title = "｜".join(parts)
    if len(title) > OVERLAY_TITLE_LIMIT:
        return f"{prefix}｜損益 桁数超過"
    return title


def _safe_code(value: object, fallback: str = "unknown") -> str:
    text = str(value or fallback).strip()
    if not text:
        return fallback
    return "".join(ch for ch in text if ch.isalnum() or ch in "._:-/")[:80] or fallback


def _plain_number(value: object, digits: int = 2) -> str:
    number = _decimal(value, "reason")
    quantum = Decimal("1").scaleb(-digits)
    text = f"{number.quantize(quantum):f}".rstrip("0").rstrip(".")
    return text or "0"


def _pct_from_bps(value: object) -> Decimal:
    return _decimal(value, "bps") / Decimal("100")


def _duration(minutes: object) -> str:
    total = max(0, int(_decimal(minutes, "minutes")))
    hours, mins = divmod(total, 60)
    if hours and mins:
        return f"{hours}時間{mins}分"
    if hours:
        return f"{hours}時間"
    return f"{mins}分"


def _range_threshold_phrase(feature: str, lower: object, upper: object) -> str:
    if feature.endswith("_bps") or feature == "pnl_bps":
        low = _plain_number(_pct_from_bps(lower))
        high = _plain_number(_pct_from_bps(upper))
        return f"{low}%〜{high}%の範囲"
    if feature == "hold_minutes":
        return f"{_duration(lower)}〜{_duration(upper)}の範囲"
    if feature == "rsi":
        return f"RSI{_plain_number(lower)}〜{_plain_number(upper)}の範囲"
    if feature == "zscore":
        return f"Zスコア{_plain_number(lower)}〜{_plain_number(upper)}の範囲"
    return f"{_plain_number(lower)}〜{_plain_number(upper)}の範囲"


def _threshold_phrase(item: Mapping[str, object]) -> str:
    feature = str(item.get("feature") or "")
    op = str(item.get("op") or "")
    threshold = item.get("threshold")
    if threshold is None:
        return ""
    if op == "between":
        threshold_upper = item.get("threshold_upper")
        if threshold_upper is None:
            return ""
        return _range_threshold_phrase(feature, threshold, threshold_upper)
    op_ja = {">=": "以上", "<=": "以下", ">": "超", "<": "未満"}.get(op, op)
    if feature.endswith("_bps") or feature == "pnl_bps":
        value = _pct_from_bps(threshold)
        return f"{_plain_number(abs(value))}%{op_ja}"
    if feature == "hold_minutes":
        return f"{_duration(threshold)}{op_ja}"
    if feature == "rsi":
        return f"RSI{_plain_number(threshold)}{op_ja}"
    if feature == "zscore":
        return f"Zスコア{_plain_number(threshold)}{op_ja}"
    return f"{_plain_number(threshold)}{op_ja}"


def _stop_loss_threshold_phrase(item: Mapping[str, object]) -> str:
    if str(item.get("op") or "") == "between" and item.get("threshold_upper") is not None:
        nearest = abs(_pct_from_bps(item.get("threshold_upper")))
        farthest = abs(_pct_from_bps(item.get("threshold")))
        return f"{_plain_number(nearest)}%〜{_plain_number(farthest)}%の範囲"
    return f"{_plain_number(abs(_pct_from_bps(item.get('threshold'))))}%以上"


def _condition_reason(item: Mapping[str, object], *, reason_code: str = "") -> str:
    feature = str(item.get("feature") or "")
    observed = item.get("observed")
    lookback = item.get("lookback")
    if observed is None:
        return ""
    threshold = _threshold_phrase(item)
    if feature == "pnl_bps":
        pct = _pct_from_bps(observed)
        if item.get("unit") == "net_pnl_bps":
            sign = "プラス" if pct >= 0 else "マイナス"
            estimate = f"売却費用を含む推定損益率{sign}{_plain_number(abs(pct))}%"
            if reason_code == "take_profit":
                return f"{estimate}、利確基準{threshold}"
            if reason_code == "stop_loss":
                return f"{estimate}、損切り基準{_stop_loss_threshold_phrase(item)}"
            return f"{estimate}、条件{threshold}"
        direction = "上昇" if pct >= 0 else "下落"
        if reason_code == "take_profit":
            return f"平均取得価格から{_plain_number(abs(pct))}%{direction}、利確基準{threshold}"
        if reason_code == "stop_loss":
            return f"平均取得価格から{_plain_number(abs(pct))}%{direction}、損切り基準{_stop_loss_threshold_phrase(item)}"
        return f"平均取得価格から{_plain_number(abs(pct))}%{direction}、条件{threshold}"
    if feature == "hold_minutes":
        if str(item.get("op") or "") == "between":
            return f"保有{_duration(observed)}、基準{threshold}"
        return f"保有{_duration(observed)}、最大保有{_duration(item.get('threshold'))}を超過したこと"
    if feature == "return_bps":
        pct = _pct_from_bps(observed)
        direction = "上昇" if pct >= 0 else "下落"
        return f"直近{lookback}本で{_plain_number(abs(pct))}%{direction}、基準{threshold}"
    if feature == "zscore":
        return f"直近{lookback}本のZスコア{_plain_number(observed)}、基準{threshold}"
    if feature == "rsi":
        return f"RSI{lookback}が{_plain_number(observed)}、基準{threshold}"
    if feature == "sma_gap_bps":
        pct = _pct_from_bps(observed)
        side = "上" if pct >= 0 else "下"
        return f"{lookback}本移動平均の{_plain_number(abs(pct))}%{side}、基準{threshold}"
    if feature == "volatility_bps":
        pct = _pct_from_bps(observed)
        return f"直近{lookback}本のボラティリティ{_plain_number(abs(pct))}%、基準{threshold}"
    if feature == "breakout_bps":
        pct = _pct_from_bps(observed)
        return f"直近{lookback}本高値を{_plain_number(pct)}%上抜け、基準{threshold}"
    if feature == "drawdown_bps":
        pct = _pct_from_bps(observed)
        return f"直近{lookback}本高値から{_plain_number(abs(pct))}%下落、基準{threshold}"
    return f"{feature}={_plain_number(observed)}、基準{threshold}"


def _reason_text(code: str, context: object = None) -> str:
    if isinstance(context, Mapping):
        raw = context.get("conditions")
        if isinstance(raw, list):
            parts = [
                _condition_reason(item, reason_code=code)
                for item in raw[:2] if isinstance(item, Mapping)
            ]
            parts = [part for part in parts if part]
            if parts:
                joiner = " または " if str(context.get("combine")) == "any" else " かつ "
                suffix = "など" if len(raw) > 2 else ""
                return joiner.join(parts) + suffix
    return _REASON_TEXT.get(code, f"取引条件 {code}" if code != "unknown" else "取引条件")


def _decision_commentary(reason_code: str, *, is_sell: bool) -> str:
    """Add the meaning of a fill without inventing market facts.

    The event notification is intentionally short, but a bare condition and
    symbol sound like a ticker readout when several fills arrive close
    together.  These lines explain the role of the decision and name the next
    thing worth watching.  They are derived only from the allowlisted reason
    code; prices, forecasts, and extra trade claims do not belong here.
    """
    if is_sell:
        if reason_code == "take_profit":
            return (
                "利益を確保する狙いでポジションを軽くする利確です。売った後にさらに伸びても、"
                "取り逃しより、決めたルールを守れたかを重視します。"
            )
        if reason_code == "stop_loss":
            return (
                "想定が外れたため損失を限定する撤退です。取り返そうとすぐ入り直さず、"
                "弱さが収まるかを次に見ます。"
            )
        if reason_code == "max_hold":
            return (
                "決めた時間内に決済条件が成立しなかったため、資金を解放する売りです。"
                "動かないこともコストなので、次の機会へ回します。"
            )
        if reason_code == "paper_lab_exit":
            return (
                "実験ルールによる売りです。結果だけでなく、仮説どおりの場面で"
                "手仕舞いできたかをあとで振り返ります。"
            )
        return "ポジションを閉じ、次の条件を待つ売りです。売却後の値動きも判断材料として残します。"
    if reason_code == "momentum_breakout":
        return (
            "短期の勢いに乗るエントリーです。上がったから無条件に追うのではなく、"
            "勢いが続くか、平均へ戻るかを次に確認します。"
        )
    if reason_code == "mean_reversion_discount":
        return (
            "平均から売られた反動を狙う買いです。反発がまだ確認できない逆張りなので、"
            "戻らなければ小さく撤退します。"
        )
    if reason_code == "relative_value_lag":
        return (
            "同じ値動きの仲間に比べた出遅れを拾う買いです。遅れが埋まるのか、"
            "全体が弱いだけなのかを見分けます。"
        )
    if reason_code == "paper_lab_entry":
        return (
            "実験ルールによる買いです。通常条件とは別の仮説なので、"
            "単発の結果ではなく同じ条件の積み重ねで評価します。"
        )
    return "条件がそろったための買いですが、約定後に想定した動きが出るかを確認します。"


def _fill(
    event: Mapping[str, object], mode: str, status: Mapping[str, object] | None, *, display_at: float
) -> RenderedNotification:
    del mode
    pnl_body, pnl_speech = _portfolio_pnl(status)
    symbol = _safe_code(event.get("symbol"))
    is_sell = str(event.get("side")) == "sell"
    side = "売り" if is_sell else "買い"
    strategy = _safe_code(event.get("strategy_id"))
    reason_code = _safe_code(event.get("reason_code"))
    reason = _reason_text(reason_code, event.get("reason_context"))
    brief = f"{reason}を検出：{symbol}を{side}"
    body = f"{brief} / {strategy}"
    speech = f"{_decision_commentary(reason_code, is_sell=is_sell)}{brief}。"
    trade_pnl_title = None
    if is_sell:
        if event.get("realized_pnl_reference") is None:
            trade_pnl_title = "今回 取得失敗"
            speech += "損益は確認できませんでした。"
        else:
            try:
                _, spoken_sign = _signed_money(event.get("realized_pnl_reference"))
                pnl_value = _decimal(event.get("realized_pnl_reference"), "pnl")
            except PresentationError:
                trade_pnl_title = "今回 取得失敗"
                speech += "損益は確認できませんでした。"
            else:
                trade_pnl_title = f"今回 {_title_yen(pnl_value)}"
                if pnl_value == 0:
                    speech += "損益はプラスマイナスゼロです。"
                else:
                    speech += f"損益は{spoken_sign}{_money(abs(pnl_value))}円です。"
    title = _pnl_overlay_title(
        "売" if is_sell else "買", pnl_body, trade_pnl=trade_pnl_title,
    )
    speech += pnl_speech
    overlay = validate_event(
        {
            "ts": int(display_at), "category": "worker", "title": title, "body": body[:500],
            "level": "info", "source_id": str(event.get("event_id") or ""),
        },
        now=int(display_at),
    )
    return RenderedNotification(overlay, speech[:1000])


def _settlement(
    event: Mapping[str, object], mode: str, status: Mapping[str, object] | None, *, display_at: float
) -> RenderedNotification:
    del mode
    pnl_body, pnl_speech = _portfolio_pnl(status)
    route = str(event.get("route_id") or "unknown").replace("\n", " ").strip()[:220]
    start_asset = _safe_code(event.get("start_asset"))
    start_amount = _money(event.get("start_amount"))
    complete = bool(event.get("complete"))
    title = _pnl_overlay_title("裁定", pnl_body)
    if complete:
        edge = _money(event.get("net_edge_bps"))
        body = f"{route} / {start_amount} {start_asset} / 模擬edge {edge} bps"
        speech = (
            f"ペーパー裁定観測。{start_amount}{start_asset}の模擬経路が成立し、"
            f"模擬エッジは{edge}ベーシスポイントでした。複数の交換を通した価格差の候補ですが、"
            "実運用の利益を保証するものではないため、板の厚みとコストを含めて検証します。"
        )
        level = "info"
    else:
        code = _safe_code(event.get("failure_reason"))
        reason = _FAILURE_TEXT.get(code, f"失敗理由 {code}")
        body = f"{route} / {start_amount} {start_asset} / 模擬不成立: {reason}"
        speech = (
            f"ペーパー裁定観測。{start_amount}{start_asset}の模擬経路は成立しませんでした。"
            f"理由は{reason}です。無理に通さず見送れたので、次は条件が戻るかを見ます。"
        )
        level = "warn"
    speech += pnl_speech
    overlay = validate_event(
        {
            "ts": int(display_at), "category": "worker", "title": title, "body": body[:500],
            "level": level, "source_id": str(event.get("event_id") or ""),
        },
        now=int(display_at),
    )
    return RenderedNotification(overlay, speech[:1000])


def render_notification(
    event: Mapping[str, object], *, mode: str, status: Mapping[str, object] | None = None,
    display_at: float | None = None,
) -> RenderedNotification:
    selected = _validate_mode(mode)
    if not isinstance(event, Mapping):
        raise PresentationError("notification event must be an object")
    event_type = str(event.get("event_type") or "")
    try:
        occurred_at = float(event.get("occurred_at"))
    except (TypeError, ValueError) as exc:
        raise PresentationError("event occurred_at is invalid") from exc
    if not math.isfinite(occurred_at):
        raise PresentationError("event occurred_at is invalid")
    shown_at = occurred_at if display_at is None else float(display_at)
    if not math.isfinite(shown_at):
        raise PresentationError("notification display_at is invalid")
    if event_type == "paper_fill":
        return _fill(event, selected, status, display_at=shown_at)
    if event_type == "multileg_settlement":
        return _settlement(event, selected, status, display_at=shown_at)
    raise PresentationError("unsupported notification event type")
