"""Deterministic paper execution; no exchange or private API access."""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Mapping

from .ledger import PaperLedger
from .liquidity import MAX_ENTRY_SPREAD_BPS, best_bid_ask, spread_bps
from .models import AllocationDecision, MarketInfo, PaperFill, TradingValidationError, as_decimal


D = Decimal
# PAPER uses immediate synthetic fills, so model them as taker-like executions.
# The fixed fee fallback applies only when public market metadata is missing;
# per-market wiring overrides it without changing the ledger schema.
DEFAULT_TAKER_FEE_RATE = D("0.0012")  # 12 bps
# Kept for the exit/notification estimate helpers.  Fill prices never add
# this on top of a book VWAP (that would double count the spread).
DEFAULT_SLIPPAGE_BPS = D("5")         # 5 bps each estimated exit
BPS = D("10000")
# v3: fills walk the executable side of the book (asks for buys, bids for
# sells) and add only the taker fee.  No close-price fallback and no extra
# slippage on top of the VWAP.
COST_MODEL_VERSION = "paper-cost-v3"
# v4 (design 2026-12-03 M1): new BUYS rest as maker limits at the best bid and
# fill only when the market trades strictly through the limit; exits stay v3.
MAKER_COST_MODEL_VERSION = "paper-cost-v4"
# bitbank's public ``spot/pairs`` lists a -0.02% maker fee (a rebate) for the
# JPY pairs the bot trades; the market metadata has no maker field, so it is a
# reviewed constant.
MAKER_FEE_RATE = D("-0.0002")
MAKER_TTL_S = 600.0  # two 5-minute bars
# The same 40 bps boundary as the top-of-book entry gate, applied to the
# depth-aware maker-entry/taker-exit round trip when full depth is available.
MAX_ENTRY_ROUND_TRIP_COST_BPS = MAX_ENTRY_SPREAD_BPS
# "maker" rests new buys (v4); "taker" restores the v3 immediate book fill.
PAPER_ENTRY_EXECUTION = "maker"


class PaperFillSkipped(TradingValidationError):
    """The public book cannot fill this decision (reason code on the instance)."""

    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class ExecutionCost:
    """Deterministic book-VWAP cost inputs for one synthetic fill."""

    fee_rate: Decimal
    fee_source: str  # "market" | "fallback"
    reference_close: Decimal
    top_bid: Decimal
    top_ask: Decimal
    spread_bps: Decimal
    vwap: Decimal

    def payload(self) -> dict[str, str]:
        return {
            "model": COST_MODEL_VERSION,
            "price_source": "book_vwap",
            "reference_close": str(self.reference_close),
            "top_bid": str(self.top_bid),
            "top_ask": str(self.top_ask),
            "spread_bps": str(self.spread_bps),
            "fee_rate": str(self.fee_rate),
            "fee_source": self.fee_source,
        }


def resolve_fee_rate(market: MarketInfo | None, side: str) -> tuple[Decimal, str]:
    """Return (taker fee rate, source) for a market/side pair.

    Sells use the quote-side fee. Buys use the higher of the quote-side and
    base-side fees: bitbank publishes ``taker_fee_rate_base`` = 0 next to a
    non-zero ``taker_fee_rate_quote`` for its JPY pairs, and trusting the zero
    base rate made every PAPER buy free (a ledger audit on 2026-11-07 found
    all 5,188 buys with a recorded cost at fee_rate=0). Charging the higher
    known rate keeps PAPER costs conservative until real fills show which
    currency the fee is taken in. A legacy single ``taker_fee_rate`` is used
    when no side-specific rate is known; a missing market or missing fee
    metadata fails safe to the fallback.
    """
    normalized = str(side or "").strip().lower()
    if normalized not in {"buy", "sell"}:
        raise TradingValidationError("paper fill side must be buy or sell")
    if market is not None:
        if normalized == "buy":
            known = [
                rate for rate in (market.taker_fee_rate_quote, market.taker_fee_rate_base)
                if rate is not None
            ]
            if known:
                return as_decimal(max(known), "taker_fee_rate"), "market"
            candidates = (market.taker_fee_rate,)
        else:
            candidates = (
                market.taker_fee_rate_quote,
                market.taker_fee_rate,
                market.taker_fee_rate_base,
            )
        for candidate in candidates:
            if candidate is not None:
                return as_decimal(candidate, "taker_fee_rate"), "market"
    return DEFAULT_TAKER_FEE_RATE, "fallback"


def _book_levels(book: object, side: str) -> list[tuple[Decimal, Decimal]] | None:
    """Extract (price, amount) levels for the execution side, best-first."""
    if book is None:
        return None
    wants_asks = side == "buy"
    levels: list[tuple[Decimal, Decimal]] = []
    raw_levels: object = None
    bids = getattr(book, "bids", None)
    asks = getattr(book, "asks", None)
    if bids is not None and asks is not None:
        raw_levels = asks if wants_asks else bids
    elif getattr(book, "bid", None) is not None and getattr(book, "ask", None) is not None:
        # Top-of-book quote: single level on the execution side.
        if wants_asks:
            raw_levels = [(getattr(book, "ask"), getattr(book, "ask_amount", D("1")))]
        else:
            raw_levels = [(getattr(book, "bid"), getattr(book, "bid_amount", D("1")))]
    else:
        return None
    try:
        items = list(raw_levels)  # type: ignore[arg-type]
    except TypeError:
        return None
    for item in items:
        try:
            item_price = getattr(item, "price", None)
            item_amount = getattr(item, "amount", None)
            if item_price is not None and item_amount is not None:
                price, amount = as_decimal(item_price, "depth price"), as_decimal(item_amount, "depth amount")
            else:
                price, amount = as_decimal(item[0], "depth price"), as_decimal(item[1], "depth amount")
        except (TradingValidationError, IndexError, TypeError, ValueError):
            return None
        if price <= 0 or amount <= 0:
            return None
        levels.append((price, amount))
    levels.sort(key=lambda level: level[0], reverse=not wants_asks)
    return levels or None


def paper_maker_round_trip_cost_bps(
    amount: Decimal | str,
    *,
    book: object = None,
    taker_fee_rate: Decimal | str = DEFAULT_TAKER_FEE_RATE,
) -> Decimal | None:
    """Immediate round-trip cost of a maker buy and a book-walking taker sell.

    The entry is priced at the best bid with the maker rebate because that is
    where the PAPER worker rests new buys.  The exit walks visible bid depth for
    the same quantity and applies the sell taker fee.  ``None`` means the book
    is not an explicit full-depth snapshot (or is malformed), so this extra
    screen is not applicable; the ordinary top-of-book liquidity gate still
    applies.  ``BPS`` is returned when the visible bids cannot absorb the
    quantity at all, making the liquidation cost unknowable rather than cheap.
    """
    if book is None or getattr(book, "bids", None) is None or getattr(book, "asks", None) is None:
        return None
    quantity = as_decimal(amount, "amount")
    if quantity <= 0:
        raise TradingValidationError("paper fill amount must be positive")
    fee = as_decimal(taker_fee_rate, "taker_fee_rate")
    if fee < 0 or fee >= 1:
        raise TradingValidationError("taker_fee_rate must be in [0, 1)")
    top = best_bid_ask(book)
    levels = _book_levels(book, "sell")
    if top is None or not levels:
        return None
    remaining = quantity
    notional = D("0")
    for price, level_amount in levels:
        if remaining <= 0:
            break
        take = min(remaining, level_amount)
        notional += take * price
        remaining -= take
    if remaining > 0:
        return BPS
    entry_price = top[0] * (D("1") + MAKER_FEE_RATE)
    exit_price = (notional / quantity) * (D("1") - fee)
    if entry_price <= 0 or exit_price <= 0:
        return None
    return (entry_price - exit_price) / entry_price * BPS


def resolve_slippage_bps(
    *,
    amount: Decimal | str,
    side: str,
    book: object = None,
    fallback_bps: Decimal = DEFAULT_SLIPPAGE_BPS,
) -> tuple[Decimal, str]:
    """Return (slippage bps, source) from public depth for a base amount.

    Walks the execution side of the book (asks for buys, bids for sells)
    and measures the volume-weighted average price against the top of
    book. Orders that exceed visible depth, missing books, or malformed
    levels fail safe to the conservative fixed fallback.
    """
    normalized = str(side or "").strip().lower()
    if normalized not in {"buy", "sell"}:
        raise TradingValidationError("paper fill side must be buy or sell")
    quantity = as_decimal(amount, "amount")
    if quantity <= 0:
        raise TradingValidationError("paper fill amount must be positive")
    levels = _book_levels(book, normalized)
    if not levels:
        return as_decimal(fallback_bps, "slippage_bps"), "fallback"
    top = levels[0][0]
    remaining = quantity
    notional = D("0")
    for price, level_amount in levels:
        if remaining <= 0:
            break
        take = min(remaining, level_amount)
        notional += take * price
        remaining -= take
    if remaining > 0:
        # Depth cannot absorb the order; slippage is unknowable from
        # public data, so stay conservative.
        return as_decimal(fallback_bps, "slippage_bps"), "fallback"
    vwap = notional / quantity
    if normalized == "buy":
        slip = (vwap - top) / top
    else:
        slip = (top - vwap) / top
    slip = max(D("0"), slip)
    return slip * BPS, "depth"


def paper_execution_price(
    price: Decimal | str,
    side: str,
    *,
    taker_fee_rate: Decimal | str = DEFAULT_TAKER_FEE_RATE,
    slippage_bps: Decimal | str = DEFAULT_SLIPPAGE_BPS,
) -> Decimal:
    """Return the same cost-adjusted price for strategy exits and PAPER fills."""
    price = as_decimal(price, "price")
    fee = as_decimal(taker_fee_rate, "taker_fee_rate")
    slippage = as_decimal(slippage_bps, "slippage_bps")
    if price <= 0:
        raise TradingValidationError("price must be positive")
    if fee < 0 or fee >= 1:
        raise TradingValidationError("taker_fee_rate must be in [0, 1)")
    if slippage < 0 or slippage >= BPS:
        raise TradingValidationError("slippage_bps must be in [0, 10000)")
    slip = slippage / BPS
    if side == "buy":
        effective = price * (D("1") + slip) * (D("1") + fee)
    elif side == "sell":
        effective = price * (D("1") - slip) * (D("1") - fee)
    else:
        raise TradingValidationError("paper fill side must be buy or sell")
    if effective <= 0:
        raise TradingValidationError("paper effective price must be positive")
    return effective


def paper_book_execution_price(
    amount: Decimal | str,
    side: str,
    *,
    book: object = None,
    market: MarketInfo | None = None,
) -> Decimal | None:
    """Cost-adjusted execution price from a public book, or None if unusable.

    The price matches the paper fill model: walk the executable side for the
    amount, but only when the visible depth can absorb it — the same
    ``depth_insufficient`` boundary ``PaperBroker.resolve_cost`` enforces.  A
    book that is missing, malformed, or too shallow returns None so callers
    use their conservative fixed-cost fallback instead of an optimistic
    best-quote estimate.  Only the resolved taker fee is applied (no extra
    fixed slippage on top of the book VWAP).
    """
    levels = _book_levels(book, side)
    if not levels:
        return None
    quantity = as_decimal(amount, "amount")
    if quantity <= 0:
        return None
    remaining = quantity
    notional = D("0")
    for price, level_amount in levels:
        if remaining <= 0:
            break
        take = min(remaining, level_amount)
        notional += take * price
        remaining -= take
    if remaining > 0:
        return None
    vwap = notional / quantity
    fee_rate, _source = resolve_fee_rate(market, side)
    return paper_execution_price(vwap, side, taker_fee_rate=fee_rate, slippage_bps=D("0"))


class PaperBroker:
    """Persist an allocation decision as an immediate book-priced synthetic fill.

    Execution costs are represented through the recorded fill price so existing
    average-cost and realized/unrealized P/L accounting automatically includes
    them.  The fill walks the executable side of the public book (asks for buys,
    bids for sells) for the decision amount and applies the taker fee; no extra
    slippage is added on top of that VWAP.  Allocation/reference notionals remain
    the risk-approved gross notionals; this avoids silently relaxing or exceeding
    the existing capital deployment ceiling merely because PAPER execution costs
    were introduced.

    A missing, malformed or too-shallow book does not fall back to the close:
    ``fill`` raises :class:`PaperFillSkipped` with ``book_unavailable`` or
    ``depth_insufficient`` and nothing is written to the ledger.
    """

    def __init__(
        self,
        ledger: PaperLedger,
        *,
        taker_fee_rate: Decimal | str = DEFAULT_TAKER_FEE_RATE,
        slippage_bps: Decimal | str = DEFAULT_SLIPPAGE_BPS,
        markets: Mapping[str, MarketInfo] | None = None,
        books: Mapping[str, object] | None = None,
    ):
        self.ledger = ledger
        fee = as_decimal(taker_fee_rate, "taker_fee_rate")
        slippage = as_decimal(slippage_bps, "slippage_bps")
        if fee < 0 or fee >= 1:
            raise TradingValidationError("taker_fee_rate must be in [0, 1)")
        if slippage < 0 or slippage >= BPS:
            raise TradingValidationError("slippage_bps must be in [0, 10000)")
        self.taker_fee_rate = fee
        # Retained so existing configuration/fixtures keep validating, but the
        # book-VWAP fill path intentionally does not apply it.
        self.slippage_bps = slippage
        self.markets: dict[str, MarketInfo] = dict(markets or {})
        self.books: dict[str, object] = dict(books or {})

    def resolve_cost(
        self,
        decision: AllocationDecision,
        *,
        market: MarketInfo | None = None,
        book: object = None,
    ) -> ExecutionCost:
        resolved_market = market if market is not None else self.markets.get(decision.symbol)
        fee_rate, fee_source = resolve_fee_rate(resolved_market, decision.side)
        if fee_source == "fallback":
            fee_rate = self.taker_fee_rate
        resolved_book = book if book is not None else self.books.get(decision.symbol)
        amount = as_decimal(decision.amount, "amount")
        if amount <= 0:
            raise TradingValidationError("paper fill amount must be positive")
        top = best_bid_ask(resolved_book)
        if top is None:
            raise PaperFillSkipped("book_unavailable")
        top_bid, top_ask = top
        levels = _book_levels(resolved_book, decision.side)
        if not levels:
            raise PaperFillSkipped("book_unavailable")
        remaining = amount
        notional = D("0")
        for price, level_amount in levels:
            if remaining <= 0:
                break
            take = min(remaining, level_amount)
            notional += take * price
            remaining -= take
        if remaining > 0:
            # No fallback to the close: an order the visible book cannot
            # absorb is simply not filled in this cycle.
            raise PaperFillSkipped("depth_insufficient")
        vwap = notional / amount
        relative_spread = spread_bps(resolved_book)
        if relative_spread is None:
            raise PaperFillSkipped("book_unavailable")
        return ExecutionCost(
            fee_rate=fee_rate,
            fee_source=fee_source,
            reference_close=decision.price,
            top_bid=top_bid,
            top_ask=top_ask,
            spread_bps=relative_spread,
            vwap=vwap,
        )

    def _cost_adjusted(
        self, decision: AllocationDecision, cost: ExecutionCost
    ) -> AllocationDecision:
        effective = paper_execution_price(
            cost.vwap, decision.side,
            taker_fee_rate=cost.fee_rate, slippage_bps=D("0"),
        )
        return replace(decision, price=effective)

    def fill_maker(
        self,
        decision: AllocationDecision,
        *,
        timestamp: float,
        trigger: str,
        placed_at: float,
        signal_context: Mapping[str, object] | None = None,
        resting_order_id: str | None = None,
    ) -> PaperFill | None:
        """Record a resting maker buy that filled at its limit (``decision.price``).

        The recorded price carries the maker fee: ``limit x (1 + MAKER_FEE_RATE)``
        (a rebate lowers the cost).  No slippage: a maker order fills at its limit.
        With ``resting_order_id`` the order's ``filled`` status and the fill are
        written in one ledger transaction; returns None when it was not open.
        """
        if decision.side != "buy":
            raise TradingValidationError("only maker buys are simulated")
        if trigger not in {"close_through", "ask_through"}:
            raise TradingValidationError("unknown maker fill trigger")
        limit = as_decimal(decision.price, "limit")
        if limit <= 0:
            raise TradingValidationError("maker limit must be positive")
        cost_context = {
            "model": MAKER_COST_MODEL_VERSION,
            "price_source": "maker_limit",
            "limit": str(limit),
            "fill_trigger": trigger,
            "fee_rate": str(MAKER_FEE_RATE),
            "fee_source": "maker_constant",
            "placed_at": str(float(placed_at)),
        }
        adjusted = replace(decision, price=limit * (D("1") + MAKER_FEE_RATE))
        if resting_order_id is None:
            return self.ledger.record_fill(
                adjusted,
                timestamp=timestamp,
                signal_context=signal_context,
                cost_context=cost_context,
            )
        return self.ledger.fill_resting_order(
            resting_order_id,
            adjusted,
            timestamp=timestamp,
            close_reason=trigger,
            signal_context=signal_context,
            cost_context=cost_context,
        )

    def fill(
        self,
        decision: AllocationDecision,
        *,
        timestamp: float,
        signal_context: Mapping[str, object] | None = None,
        market: MarketInfo | None = None,
        book: object = None,
    ) -> PaperFill:
        cost = self.resolve_cost(decision, market=market, book=book)
        return self.ledger.record_fill(
            self._cost_adjusted(decision, cost),
            timestamp=timestamp,
            signal_context=signal_context,
            cost_context=cost.payload(),
        )
