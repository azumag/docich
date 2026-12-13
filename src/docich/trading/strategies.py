"""Deterministic paper-only signal generation and diversification."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from statistics import fmean, pstdev
from typing import Mapping, Sequence

from .market_data import MarketFrame
from .models import Opportunity, SkipDecision, TradingValidationError, as_decimal
from .strategy_lab import (
    built_in_reason_context,
    exit_sell_execution_price,
    scan_experiment_entries,
    scan_experiment_exits,
)
from .strategy_runtime import (
    get_active_experiment,
    register_reason_context,
    register_reason_contexts,
)


D = Decimal
MOMENTUM_MIN_THRESHOLD_BPS = D("100")
MOMENTUM_VOLATILITY_MULTIPLIER = 2.0
MOMENTUM_VOLATILITY_BARS = 12
# Volume confirmation: a momentum breakout is more credible when recent volume
# exceeds the prior window. The factor is capped so a single volume spike cannot
# dominate the score; uniform volume yields 1.0 (no change, backward compat).
MOMENTUM_VOLUME_LOOKBACK = 6
MOMENTUM_VOLUME_MAX_BOOST = D("1.25")


@dataclass(frozen=True)
class StrategyPolicy:
    momentum_lookback: int = 6
    momentum_threshold_bps: Decimal = D("300")
    mean_reversion_lookback: int = 10
    mean_reversion_z: Decimal = D("-1.5")
    max_notional_fraction: Decimal = D("0.15")

    def __post_init__(self) -> None:
        if self.momentum_lookback < 2 or self.mean_reversion_lookback < 3:
            raise TradingValidationError("strategy lookbacks are too short")
        for name in ("momentum_threshold_bps", "max_notional_fraction", "mean_reversion_z"):
            object.__setattr__(self, name, as_decimal(getattr(self, name), name))
        if self.momentum_threshold_bps <= 0:
            raise TradingValidationError("momentum_threshold_bps must be positive")
        if self.mean_reversion_z >= 0:
            raise TradingValidationError("mean_reversion_z must be negative")
        if self.max_notional_fraction <= 0 or self.max_notional_fraction > 1:
            raise TradingValidationError("max_notional_fraction must be in (0, 1]")


@dataclass(frozen=True)
class StrategySelectionResult:
    selected: tuple[Opportunity, ...]
    rejected: tuple[SkipDecision, ...]


# --- Legacy policy adoption safety (docich#267) ---
#
# 根拠:
# - 絶対範囲: 既定値 (lookback 6/10、threshold 300bps、z -1.5、notional 0.15)
#   を中心に、シグナルが構造的に死ぬ値を除外する。momentum は
#   lookback+1 本の closes を要し、dashboard の cache closes は最大 24 本
#   (load_snapshot) のため `24 closes -> lookback max 23`。threshold 2000bps (20%の
#   値動きゲート) を超えると intraday ではほぼ発火せず、|z|>=5 も同様。
#   notional 1.0 への一気寄せ (all-in) を禁じ、上限は既定の約3倍の 0.5。
# - 1回あたりの bounded delta: 現行値からの逸脱を抑え、緩やかな探索にする。
#   lookback は 1/2〜2倍、threshold/z の大きさは 1/2〜2倍 (絶対範囲で丸め)、
#   notional は既定1ステップ分 (0.15) 以内の移動。
POLICY_ABSOLUTE_BOUNDS = {
    "momentum_lookback": (2, 23),
    "mean_reversion_lookback": (3, 24),
    "momentum_threshold_bps": (D("0"), D("2000")),
    "mean_reversion_z": (D("-5.0"), D("-0.1")),
    "max_notional_fraction": (D("0"), D("0.5")),
}
POLICY_DELTA_LOOKBACK_FACTOR = 2
POLICY_DELTA_RATIO_FACTOR = D("2")
POLICY_DELTA_NOTIONAL_STEP = D("0.15")


def _decimal_in_range(value: Decimal, low: Decimal, high: Decimal, low_open: bool = False) -> bool:
    if low_open:
        return bool(value > low and value <= high)
    return bool(value >= low and value <= high)


def check_policy_bounds(current: StrategyPolicy, candidate: StrategyPolicy) -> tuple[bool, str]:
    """採用可否を判定する。戻り値は (ok, reason_code)。

    reason_code は `ok` / `no-change` / `range-exceeded:<param>` /
    `delta-exceeded:<param>` のいずれか。StrategyPolicy 自体の検証
    (不正形式) はここでは扱わず、呼び出し前の domain validation に任せる。
    """
    if candidate == current:
        return True, "no-change"
    open_low = {"momentum_threshold_bps", "max_notional_fraction"}
    for name in (
        "momentum_lookback",
        "mean_reversion_lookback",
        "momentum_threshold_bps",
        "mean_reversion_z",
        "max_notional_fraction",
    ):
        value = getattr(candidate, name)
        if not isinstance(value, Decimal):
            value = D(value)
        low, high = POLICY_ABSOLUTE_BOUNDS[name]
        if not _decimal_in_range(value, low, high, low_open=name in open_low):
            return False, f"range-exceeded:{name}"
    pairs = (
        ("momentum_lookback", current.momentum_lookback, candidate.momentum_lookback),
        ("mean_reversion_lookback", current.mean_reversion_lookback, candidate.mean_reversion_lookback),
    )
    for name, old, new in pairs:
        # 上限・下限の絶対範囲は先に検証済み。ここでは現行の 1/2〜2倍に収める。
        lo = -(-old // POLICY_DELTA_LOOKBACK_FACTOR)
        hi = old * POLICY_DELTA_LOOKBACK_FACTOR
        if not (lo <= new <= hi):
            return False, f"delta-exceeded:{name}"
    ratio_pairs = (
        ("momentum_threshold_bps", current.momentum_threshold_bps, candidate.momentum_threshold_bps),
    )
    for name, old, new in ratio_pairs:
        if not (old / POLICY_DELTA_RATIO_FACTOR <= new <= old * POLICY_DELTA_RATIO_FACTOR):
            return False, f"delta-exceeded:{name}"
    old_mag = abs(current.mean_reversion_z)
    new_mag = abs(candidate.mean_reversion_z)
    if not (old_mag / POLICY_DELTA_RATIO_FACTOR <= new_mag <= old_mag * POLICY_DELTA_RATIO_FACTOR):
        return False, "delta-exceeded:mean_reversion_z"
    if abs(candidate.max_notional_fraction - current.max_notional_fraction) > POLICY_DELTA_NOTIONAL_STEP:
        return False, "delta-exceeded:max_notional_fraction"
    return True, "ok"


def _opportunity_id(strategy_id: str, symbol: str, as_of: float) -> str:
    return f"{strategy_id}:{symbol}:{int(as_of)}"


def _score(value: float) -> Decimal:
    return D(str(min(1.0, max(0.0, value))))


def _adaptive_momentum_threshold_bps(
    closes: Sequence[Decimal], policy: StrategyPolicy
) -> Decimal:
    """Scale the built-in momentum gate to recent realized volatility.

    ``momentum_threshold_bps`` remains the reviewed/tunable ceiling. Low-volatility
    markets can use a lower gate, but never below 100 bps unless the persisted
    policy itself is already stricter/lower. This avoids permanently starving BTC
    while keeping volatile altcoins near the existing 300 bps default.
    """
    ceiling = policy.momentum_threshold_bps
    floor = min(ceiling, MOMENTUM_MIN_THRESHOLD_BPS)
    returns_bps = [
        float((current / previous - D("1")) * D("10000"))
        for previous, current in zip(closes, closes[1:])
        if previous > 0
    ]
    sample = returns_bps[-MOMENTUM_VOLATILITY_BARS:]
    if len(sample) < 3:
        return ceiling
    sigma = pstdev(sample)
    if not math.isfinite(sigma) or sigma <= 0:
        return floor
    horizon_sigma = sigma * math.sqrt(float(policy.momentum_lookback))
    adaptive = D(str(horizon_sigma * MOMENTUM_VOLATILITY_MULTIPLIER))
    return min(ceiling, max(floor, adaptive))


def _momentum_volume_factor(volumes: Sequence[Decimal], lookback: int) -> Decimal:
    """Return a capped score multiplier reflecting recent volume confirmation.

    Uniform/insufficient volume returns 1.0 so existing behaviour is unchanged.
    A recent window whose average volume exceeds the prior window's average
    yields up to MOMENTUM_VOLUME_MAX_BOOST; a contraction yields 1.0 (we never
    penalise a signal purely for low volume here).
    """
    window = min(lookback, len(volumes) // 2)
    if window < 2:
        return D("1")
    if len(volumes) < window * 2:
        return D("1")
    recent = [float(v) for v in volumes[-window:]]
    prior = [float(v) for v in volumes[-window * 2:-window]]
    if not recent or not prior:
        return D("1")
    recent_avg = sum(recent) / len(recent)
    prior_avg = sum(prior) / len(prior)
    if prior_avg <= 0 or not math.isfinite(recent_avg) or not math.isfinite(prior_avg):
        return D("1")
    ratio = recent_avg / prior_avg
    if ratio <= 1.0:
        return D("1")
    # Scale [1.0 .. 2.0] ratio into [1.0 .. MAX_BOOST].
    boost = D("1") + (D(str(min(ratio, 2.0))) - D("1")) * (MOMENTUM_VOLUME_MAX_BOOST - D("1"))
    if boost > MOMENTUM_VOLUME_MAX_BOOST:
        boost = MOMENTUM_VOLUME_MAX_BOOST
    if boost < D("1"):
        boost = D("1")
    return boost


def scan_opportunities(
    frames: Mapping[str, MarketFrame],
    *,
    now: float,
    policy: StrategyPolicy | None = None,
) -> tuple[Opportunity, ...]:
    policy = policy or StrategyPolicy()
    experiment = get_active_experiment()
    if experiment is not None:
        result = scan_experiment_entries(frames, experiment, now=now)
        register_reason_contexts(result.reason_contexts)
        return result.opportunities

    opportunities: list[Opportunity] = []
    for symbol in sorted(frames):
        frame = frames[symbol]
        closes = frame.closes
        expires_at = float(now) + frame.timeframe_seconds * 2

        if len(closes) >= policy.momentum_lookback + 1:
            start = closes[-(policy.momentum_lookback + 1)]
            momentum_bps = (closes[-1] / start - D("1")) * D("10000")
            momentum_threshold = _adaptive_momentum_threshold_bps(closes, policy)
            volume_factor = _momentum_volume_factor(frame.volumes, MOMENTUM_VOLUME_LOOKBACK)
            if momentum_bps >= momentum_threshold:
                strategy_id = "momentum-v1"
                opportunities.append(
                    Opportunity(
                        opportunity_id=_opportunity_id(strategy_id, symbol, frame.as_of),
                        strategy_id=strategy_id,
                        symbol=symbol,
                        side="buy",
                        score=_score(float(momentum_bps / (momentum_threshold * D("2"))) * float(volume_factor)),
                        expected_edge_bps=momentum_bps / D("2"),
                        max_notional_fraction=policy.max_notional_fraction,
                        expires_at=expires_at,
                        reason_code="momentum_breakout",
                    )
                )

        if len(closes) >= policy.mean_reversion_lookback:
            window = [float(value) for value in closes[-policy.mean_reversion_lookback:]]
            mean = fmean(window)
            stddev = pstdev(window)
            if stddev > 0:
                zscore = (window[-1] - mean) / stddev
                if zscore <= float(policy.mean_reversion_z):
                    strategy_id = "mean-reversion-v1"
                    edge_bps = D(str((mean / window[-1] - 1.0) * 10000.0))
                    opportunities.append(
                        Opportunity(
                            opportunity_id=_opportunity_id(strategy_id, symbol, frame.as_of),
                            strategy_id=strategy_id,
                            symbol=symbol,
                            side="buy",
                            score=_score(abs(zscore) / 3.0),
                            expected_edge_bps=edge_bps,
                            max_notional_fraction=policy.max_notional_fraction,
                            expires_at=expires_at,
                            reason_code="mean_reversion_discount",
                        )
                    )
    for opportunity in opportunities:
        momentum_threshold = policy.momentum_threshold_bps
        if opportunity.reason_code == "momentum_breakout":
            frame = frames.get(opportunity.symbol)
            if frame is not None:
                momentum_threshold = _adaptive_momentum_threshold_bps(frame.closes, policy)
        context = built_in_reason_context(
            opportunity,
            frames,
            {},
            now=now,
            momentum_lookback=policy.momentum_lookback,
            momentum_threshold_bps=momentum_threshold,
            mean_reversion_lookback=policy.mean_reversion_lookback,
            mean_reversion_z=policy.mean_reversion_z,
            take_profit=EXIT_TAKE_PROFIT,
            stop_loss=EXIT_STOP_LOSS,
            max_hold_s=EXIT_MAX_HOLD_S,
        )
        register_reason_context(opportunity.opportunity_id, context)
    return tuple(sorted(opportunities, key=lambda item: (item.strategy_id, item.symbol, item.opportunity_id)))


EXIT_TAKE_PROFIT = D("0.01")
EXIT_STOP_LOSS = D("0.03")
EXIT_MAX_HOLD_S = 6 * 3600


def scan_exit_opportunities(
    frames: Mapping[str, MarketFrame],
    cost_basis: Mapping[str, object],
    *,
    now: float,
    take_profit: Decimal = EXIT_TAKE_PROFIT,
    stop_loss: Decimal = EXIT_STOP_LOSS,
    max_hold_s: float = EXIT_MAX_HOLD_S,
    books: Mapping[str, object] | None = None,
    markets: Mapping[str, object] | None = None,
) -> tuple[Opportunity, ...]:
    """SELL opportunities that release inventory (take-profit/stop-loss/max hold)."""
    experiment = get_active_experiment()
    if experiment is not None:
        result = scan_experiment_exits(frames, cost_basis, experiment, now=now, books=books, markets=markets)
        register_reason_contexts(result.reason_contexts)
        return result.opportunities

    take_profit = as_decimal(take_profit, "take_profit")
    stop_loss = as_decimal(stop_loss, "stop_loss")
    opportunities: list[Opportunity] = []
    for symbol in sorted(cost_basis):
        entry = cost_basis[symbol]
        if not isinstance(entry, (tuple, list)) or len(entry) < 3:
            continue
        average = as_decimal(entry[1], "average_price")
        if average <= 0:
            continue
        frame = frames.get(str(symbol))
        if frame is None:
            continue
        price = exit_sell_execution_price(
            str(symbol), entry[0], frame.last_price, books=books, markets=markets
        )
        change = price / average - D("1")
        reason: str | None = None
        if change >= take_profit:
            reason = "take_profit"
        elif change <= -stop_loss:
            reason = "stop_loss"
        elif float(now) - float(entry[2]) >= float(max_hold_s):
            reason = "max_hold"
        if reason is None:
            continue
        strategy_id = "exit-v1"
        opportunity = Opportunity(
            opportunity_id=_opportunity_id(strategy_id, str(symbol), frame.as_of),
            strategy_id=strategy_id,
            symbol=str(symbol),
            side="sell",
            score=_score(min(1.0, abs(float(change)) / 0.05 + 0.1)),
            expected_edge_bps=(change * D("10000")).copy_abs(),
            max_notional_fraction=D("1"),
            expires_at=float(now) + frame.timeframe_seconds * 2,
            reason_code=reason,
        )
        opportunities.append(opportunity)
        context = built_in_reason_context(
            opportunity,
            frames,
            cost_basis,
            now=now,
            momentum_lookback=StrategyPolicy().momentum_lookback,
            momentum_threshold_bps=StrategyPolicy().momentum_threshold_bps,
            mean_reversion_lookback=StrategyPolicy().mean_reversion_lookback,
            mean_reversion_z=StrategyPolicy().mean_reversion_z,
            take_profit=take_profit,
            stop_loss=stop_loss,
            max_hold_s=max_hold_s,
            books=books,
            markets=markets,
        )
        register_reason_context(opportunity.opportunity_id, context)
    return tuple(sorted(opportunities, key=lambda item: (item.symbol, item.opportunity_id)))


def _returns(frame: MarketFrame) -> list[float]:
    return [
        float(current / previous - D("1"))
        for previous, current in zip(frame.closes, frame.closes[1:])
        if previous > 0
    ]


def _pearson_returns(a: list[float], b: list[float]) -> float | None:
    count = min(len(a), len(b))
    if count < 3:
        return None
    a, b = a[-count:], b[-count:]
    mean_a, mean_b = fmean(a), fmean(b)
    da = [x - mean_a for x in a]
    db = [x - mean_b for x in b]
    denom = math.sqrt(sum(x*x for x in da) * sum(y*y for y in db))
    if denom == 0:
        return None
    return sum(x*y for x, y in zip(da, db)) / denom


def _pearson(left: MarketFrame, right: MarketFrame) -> float | None:
    return _pearson_returns(_returns(left), _returns(right))


def _skip(opportunity: Opportunity, reason: str) -> SkipDecision:
    return SkipDecision(
        opportunity.opportunity_id,
        opportunity.symbol,
        reason,
        side=opportunity.side,
    )


def select_diversified_opportunities(
    opportunities: Sequence[Opportunity],
    frames: Mapping[str, MarketFrame],
    *,
    max_pair_correlation: Decimal | None = None,
    symbol_thresholds: Mapping[str, object] | None = None,
) -> StrategySelectionResult:
    """``symbol_thresholds`` overrides the correlation cap for candidates of
    symbols that run their own slot experiment; other symbols keep the default."""
    experiment = get_active_experiment()
    selected_threshold = (
        experiment.max_pair_correlation
        if max_pair_correlation is None and experiment is not None
        else D("0.85") if max_pair_correlation is None
        else max_pair_correlation
    )
    threshold = as_decimal(selected_threshold, "max_pair_correlation")
    if threshold < 0 or threshold > 1:
        raise TradingValidationError("max_pair_correlation must be between 0 and 1")

    per_symbol: dict[str, Decimal] = {}
    for symbol, raw in (symbol_thresholds or {}).items():
        value = as_decimal(raw, "max_pair_correlation")
        if value < 0 or value > 1:
            raise TradingValidationError("max_pair_correlation must be between 0 and 1")
        per_symbol[str(symbol)] = value

    selected: list[Opportunity] = []
    rejected: list[SkipDecision] = []
    seen_symbols: set[str] = set()
    returns_cache: dict[str, list[float]] = {}

    def returns_for(symbol: str, frame: MarketFrame) -> list[float]:
        if symbol not in returns_cache:
            returns_cache[symbol] = _returns(frame)
        return returns_cache[symbol]

    ordered = sorted(opportunities, key=lambda item: (-item.score, item.opportunity_id))
    for opportunity in ordered:
        if opportunity.symbol in seen_symbols:
            rejected.append(_skip(opportunity, "duplicate_symbol"))
            continue
        frame = frames.get(opportunity.symbol)
        if frame is None:
            rejected.append(_skip(opportunity, "correlation_unknown"))
            continue
        correlated = False
        unknown = False
        for existing in selected:
            other = frames.get(existing.symbol)
            if other is None:
                unknown = True
                break
            correlation = _pearson_returns(
                returns_for(opportunity.symbol, frame), returns_for(existing.symbol, other)
            )
            if correlation is None:
                unknown = True
                break
            if correlation >= float(per_symbol.get(opportunity.symbol, threshold)):
                correlated = True
                break
        if correlated:
            rejected.append(_skip(opportunity, "correlated_exposure"))
            continue
        if unknown:
            rejected.append(_skip(opportunity, "correlation_unknown"))
            continue
        selected.append(opportunity)
        seen_symbols.add(opportunity.symbol)
    return StrategySelectionResult(tuple(selected), tuple(rejected))
