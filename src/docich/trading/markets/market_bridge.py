"""Read-side consumer contract for published market-bridge envelopes.

Consumers never call the Windows bridge.  They validate the single atomically
published envelope on disk, then convert wire symbols at this one boundary.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from mbridge.common.contract import EXPECTED_SOURCE, validate_envelope
from mbridge.common.publish import load_published

from .core import Quote as PaperQuote
from .lab import write_json

WIRE_ENVELOPE_NAMES = {"stocks": "market-stocks-envelope.json", "fx": "market-fx-envelope.json"}
SUBSCRIPTION_NAMES = {"stocks": "market-stocks-subscriptions.json"}
FX_WORKER_SYMBOL = re.compile(r"([A-Z]{3})_JPY\Z")
# Fill-model input for size-less FX feeds (MT5): units assumed executable at
# the quoted price for paper fills.  Far above any paper position size, far
# below real interbank depth; paper results remain optimistic by design and
# this constant is part of the model, not a measurement.
FX_NOMINAL_LIQUIDITY = 1_000_000.0


def envelope_path(data_root: Path, market: str) -> Path:
    return Path(data_root) / WIRE_ENVELOPE_NAMES[market]


def subscriptions_path(data_root: Path, market: str) -> Path:
    return Path(data_root) / SUBSCRIPTION_NAMES[market]


def linux_host_epoch() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "unknown-host"


def wire_to_worker_symbol(symbol: str, market: str) -> str | None:
    """Convert one validated wire symbol to the existing PAPER worker format."""
    if market == "stocks" and isinstance(symbol, str) and re.fullmatch(r"JP\.([0-9A-Z]{4})", symbol):
        return symbol[3:]
    if market == "fx" and isinstance(symbol, str) and re.fullmatch(r"[A-Z]{6}", symbol):
        # Only JPY-quoted pairs have a meaningful JPY P&L in the current book.
        if symbol.endswith("JPY"):
            return f"{symbol[:3]}_JPY"
    return None


def worker_to_wire_symbol(symbol: str, market: str) -> str | None:
    """Convert one existing worker symbol to the canonical wire format."""
    if market == "stocks" and isinstance(symbol, str) and re.fullmatch(r"[0-9A-Z]{4}", symbol):
        return f"JP.{symbol}"
    if market == "fx" and isinstance(symbol, str):
        match = FX_WORKER_SYMBOL.fullmatch(symbol)
        if match:
            return f"{match.group(1)}JPY"
    return None


class PublishedEnvelopeReader:
    """Fail-closed consumer of one publisher's on-disk envelope.

    Generation/source epoch adoption belongs to the publisher.  The consumer
    checks schema, market/source allowlist, internal generation consistency,
    the current Linux boot id, lease freshness and quote freshness.  It does
    not trust process-local provider memory.
    """

    def __init__(self, market: str, path: Path, *, clock=time.time,
                 host_epoch: str | None = None, max_source_age_s: float = 15.0,
                 max_lease_age_s: float = 15.0) -> None:
        if market not in WIRE_ENVELOPE_NAMES:
            raise ValueError("invalid market")
        self.market = market
        self.path = Path(path)
        self.clock = clock
        self.host_epoch = host_epoch
        self.max_source_age_s = max_source_age_s
        self.max_lease_age_s = max_lease_age_s
        self.last_publisher = ""

    def _host_epoch(self) -> str:
        return self.host_epoch or linux_host_epoch()

    def ready_snapshot(self, now: float | None = None):
        """Return ``(snapshot, "ok")`` for a tradeable ready envelope, else ``(None, reason)``."""
        now = self.clock() if now is None else float(now)
        if not self.path.exists():
            return None, "provider_unavailable"
        envelope = load_published(self.path)
        if envelope is None:
            return None, "invalid_schema"
        snap = envelope.snapshot
        if not isinstance(snap.source_epoch, str) or not snap.source_epoch:
            return None, "invalid_schema"
        if not isinstance(envelope.publisher, str) or not envelope.publisher:
            return None, "invalid_schema"
        try:
            ok, reason = validate_envelope(
                envelope, expected_market=self.market,
                expected_source=EXPECTED_SOURCE[self.market],
                source_epoch=snap.source_epoch, generation=envelope.generation,
                host_epoch=self._host_epoch(), now=now,
                max_source_age_s=self.max_source_age_s,
                max_lease_age_s=self.max_lease_age_s)
        except Exception:
            return None, "invalid_schema"
        if not ok:
            return None, reason
        quote_symbols = [quote.symbol for quote in snap.quotes]
        candidate_symbols = [candidate.symbol for candidate in snap.candidates]
        if len(set(quote_symbols)) != len(quote_symbols) or len(set(candidate_symbols)) != len(candidate_symbols):
            return None, "invalid_quote"
        if snap.status != "ready":
            return None, snap.reason
        # docich#7602: selector の feature builder は publisher 変化で sequence を
        # リセットする必要があるが、publisher は envelope レベルのみに存在する。
        # 検証済み envelope の publisher を参照用に公開する（読み直しを避ける）。
        self.last_publisher = envelope.publisher
        return snap, "ok"

    def readiness(self, now=None, state=None):
        """MarketCorner provider contract: ``(ready, fixed_reason)``."""
        snapshot, reason = self.ready_snapshot(now)
        return (snapshot is not None), reason

    def paper_quotes(self, now: float | None = None):
        """Return ``(quotes, reason)`` in the existing worker representation."""
        snapshot, reason = self.ready_snapshot(now)
        if snapshot is None:
            return [], reason
        quotes = []
        for quote in snapshot.quotes:
            converted = paper_quote_from_wire(quote, self.market)
            if converted is not None:
                quotes.append(converted)
        return quotes, "ok"


def paper_quote_from_wire(quote, market: str) -> PaperQuote | None:
    symbol = wire_to_worker_symbol(getattr(quote, "symbol", None), market)
    if symbol is None:
        return None
    bid_size = float(getattr(quote, "bid_size", 0.0))
    ask_size = float(getattr(quote, "ask_size", 0.0))
    if market == "fx":
        # MT5 ticks carry no top-of-book depth at all (the fields do not
        # exist), so the honest wire value is zero.  The PAPER fill model still
        # needs a liquidity number: retail-size FX paper fills assume the
        # quoted price is executable for small unit counts, exactly like the
        # broker-side demo fill the feed mirrors.  This substitution is a
        # documented fill-model input at the paper boundary, never market
        # data; stocks never substitute because kabu publishes a real board
        # where zero size is a halt/one-sided book.
        if bid_size <= 0:
            bid_size = FX_NOMINAL_LIQUIDITY
        if ask_size <= 0:
            ask_size = FX_NOMINAL_LIQUIDITY
    # The wire schema has no per-quote tradeable flag.  Do not invent one for a
    # one-sided/empty board; positive displayed size is the minimum execution gate.
    tradeable = bid_size > 0 and ask_size > 0
    return PaperQuote(symbol=symbol, ts=float(quote.source_ts), bid=str(quote.bid), ask=str(quote.ask),
                      bid_size=str(bid_size), ask_size=str(ask_size),
                      tradeable=tradeable, source="market-bridge")


def write_desired_subscriptions(path: Path, market: str, symbols, *, updated_at: float,
                                lease_s: float = 15.0, max_symbols: int = 20) -> dict:
    """Atomically write worker desired subscriptions in wire-canonical form."""
    if not isinstance(symbols, (list, tuple)) or len(symbols) > max_symbols:
        raise ValueError("invalid subscription symbols")
    wire_symbols: list[str] = []
    seen: set[str] = set()
    for symbol in symbols:
        wire = worker_to_wire_symbol(symbol, market)
        if wire is None:
            raise ValueError("invalid subscription symbol")
        if wire not in seen:
            seen.add(wire)
            wire_symbols.append(wire)
    body = {
        "schema_version": 1,
        "market": market,
        "updated_at": float(updated_at),
        "lease_deadline": float(updated_at) + lease_s,
        "symbols": wire_symbols,
    }
    write_json(Path(path), body)
    return body


def reader_for_runtime(runtime) -> PublishedEnvelopeReader | None:
    """Build the corner's read-only readiness provider only for market-bridge feed."""
    if runtime.config.get("feed") != "market-bridge":
        return None
    return PublishedEnvelopeReader(
        runtime.market,
        runtime.data_root / runtime.config.get("envelope_file", WIRE_ENVELOPE_NAMES[runtime.market]),
    )
