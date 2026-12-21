"""Linux fail-closed provider: validate -> lease -> atomic publish.

A missing/hanging Windows bridge makes this provider *alive but unready*: the
process stays up for monitoring and never stops the worker/encoder by itself.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..common.contract import (EXPECTED_SOURCE, Envelope, Snapshot,
                               decode_snapshot, is_tradeable, safe_reason,
                               validate_envelope, validate_quote, validate_snapshot)
from dataclasses import replace
from ..common.publish import load_published, publish_atomic
from ..common.subscriptions import validate_desired_subscriptions
from .client import BridgeClient, BridgeError

def _host_epoch() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "unknown-host"


class MarketBridgeProvider:
    def __init__(self, *, market: str, client: BridgeClient, source_epoch: str,
                 state_dir: Path | str, publisher: str,
                 generation: int = 1, host_epoch: str | None = None,
                 expected_source: str | None = None, lease_ttl_s: float = 5.0,
                 max_source_age_s: float = 15.0, required_symbols: tuple[str, ...] = (),
                 fetch_scanner: bool = False, snapshot_name: str | None = None,
                 subscriptions_path: Path | str | None = None,
                 subscription_max_symbols: int = 50,
                 clock=time.time, monotonic=time.monotonic) -> None:
        if market not in ("stocks", "fx"):
            raise ValueError("invalid_market")
        self.market = market
        self.client = client
        self.expected_source = expected_source or EXPECTED_SOURCE[market]
        self.source_epoch = source_epoch
        self.state_dir = Path(state_dir)
        self.publisher = publisher
        self.generation = generation
        self.host_epoch = host_epoch or _host_epoch()
        self.lease_ttl_s = lease_ttl_s
        self.max_source_age_s = max_source_age_s
        self.required_symbols = tuple(required_symbols)
        self.fetch_scanner = fetch_scanner
        self.snapshot_name = snapshot_name or f"market-{market}-envelope.json"
        self.subscriptions_path = Path(subscriptions_path) if subscriptions_path is not None else None
        self.subscription_max_symbols = subscription_max_symbols
        self.clock = clock
        self.monotonic = monotonic

        self._last_envelope: Envelope | None = None
        self._last_ok_mon: float | None = None
        self._last_upstream_sequence = -1
        self._published_sequence = 0
        self._last_reason = "provider_unavailable"
        self._last_subscription_key: tuple[str, ...] | None = None
        self._last_subscription_status = "disabled" if self.subscriptions_path is None else "absent"
        self._last_subscription_count = 0
        self._additive_subscription_symbols: set[str] = set()
        self._last_dropped_quote_count = 0
        self._restore_published_cursor()

    def _restore_published_cursor(self) -> None:
        """Resume the provider sequence after a same-host process restart.

        The already published envelope is the cursor.  A different publisher or
        Linux boot cannot safely continue the sequence and must bootstrap anew;
        consumers reject cross-boot envelopes through host_epoch validation.
        """
        envelope = load_published(self.path)
        if envelope is None:
            return
        if envelope.publisher != self.publisher or envelope.host_epoch != self.host_epoch:
            return
        snapshot = envelope.snapshot
        if type(snapshot.sequence) is int and snapshot.sequence > 0:
            self._published_sequence = snapshot.sequence
        if (snapshot.generation == self.generation
                and snapshot.source_epoch == self.source_epoch
                and type(snapshot.upstream_sequence) is int and snapshot.upstream_sequence > 0):
            self._last_upstream_sequence = snapshot.upstream_sequence

    @property
    def alive(self) -> bool:
        """Process liveness only; never used as readiness evidence."""
        return True

    @property
    def path(self) -> Path:
        return self.state_dir / self.snapshot_name

    def read_published(self) -> Envelope | None:
        return load_published(self.path)

    def sync_subscriptions(self, now: float | None = None) -> tuple[bool, str]:
        """Validate and forward the worker's desired quote set at most once per change.

        A missing file is not a feed failure: the provider may start before the
        worker. Invalid/stale input is never forwarded.  A PUT failure is recorded
        for diagnostics; quote validation remains the final fail-closed gate.
        """
        if self.subscriptions_path is None:
            self._last_subscription_status = "disabled"
            return True, "disabled"
        now = self.clock() if now is None else float(now)
        try:
            raw = self.subscriptions_path.read_text(encoding="utf-8")
            if len(raw) > 64 * 1024:
                raise ValueError("payload_too_large")
            payload = json.loads(raw)
        except FileNotFoundError:
            self._last_subscription_status = "absent"
            return True, "absent"
        except (OSError, UnicodeError, ValueError):
            self._last_subscription_status = "invalid_schema"
            return False, "invalid_schema"
        symbols, reason = validate_desired_subscriptions(
            payload, expected_market=self.market, now=now,
            max_symbols=self.subscription_max_symbols)
        if reason != "ok":
            self._last_subscription_status = reason
            return False, reason
        self._last_subscription_count = len(symbols)
        if symbols == self._last_subscription_key:
            self._last_subscription_status = "ok"
            return True, "ok"
        if not symbols:
            # Empty is a valid desired state, but registration is additive-only:
            # there is nothing useful or safe to transmit as a registration plan.
            self._last_subscription_key = symbols
            self._last_subscription_status = "ok"
            return True, "ok"
        try:
            self.client.put("/v1/subscriptions", {"symbols": list(symbols)})
        except BridgeError as exc:
            self._last_subscription_status = exc.reason
            return False, exc.reason
        except Exception:
            self._last_subscription_status = "upstream_error"
            return False, "upstream_error"
        self._last_subscription_key = symbols
        if len(self._additive_subscription_symbols) < self.subscription_max_symbols:
            for symbol in symbols:
                if len(self._additive_subscription_symbols) >= self.subscription_max_symbols:
                    break
                self._additive_subscription_symbols.add(symbol)
        self._last_subscription_status = "ok"
        return True, "ok"

    def poll(self) -> Envelope:
        """One bounded fetch+validate+publish cycle.  Always returns an envelope."""
        now = self.clock()
        mon = self.monotonic()
        self.sync_subscriptions(now)
        ok = False
        reason = "provider_unavailable"
        snap: Snapshot | None = None
        self._last_dropped_quote_count = 0
        try:
            snap = decode_snapshot(self.client.get("/v1/snapshot"))
            snap, self._last_dropped_quote_count = self._drop_invalid_quotes(snap, now)
            if snap.generation > self.generation:
                # A new bridge instance starts a new generation; regressing to
                # an older one is rejected below as generation_conflict.
                self.generation = snap.generation
                self._last_upstream_sequence = -1
                # A new upstream generation may have lost bridge-local desired
                # subscriptions; allow the unchanged file to be forwarded again.
                self._last_subscription_key = None
            ok, reason = validate_snapshot(
                snap, expected_market=self.market, expected_source=self.expected_source,
                source_epoch=self.source_epoch, generation=self.generation, now=now,
                max_source_age_s=self.max_source_age_s,
                required_symbols=self.required_symbols)
            if ok and self.fetch_scanner:
                ok, reason, candidates = self._validate_scanner(snap, now)
                if ok:
                    snap = replace(snap, candidates=candidates)
            if ok and snap.upstream_sequence <= self._last_upstream_sequence:
                ok, reason = False, "sequence_regressed"
        except BridgeError as exc:
            ok, reason = False, exc.reason
        except (ValueError, TypeError):
            ok, reason = False, "invalid_schema"
        except Exception:
            ok, reason = False, "upstream_error"

        if ok and snap is not None:
            # The published envelope sequence is issued by this provider, never
            # copied from the upstream bridge.  The upstream sequence is
            # preserved verbatim in upstream_sequence.
            self._published_sequence += 1
            snap = replace(snap, sequence=self._published_sequence)
            published = self._publish(snap, now)
            self._last_ok_mon = mon
            self._last_upstream_sequence = snap.upstream_sequence
            self._last_reason = "ok" if snap.status == "ready" else snap.reason
        else:
            published = self._publish_unready(reason or "provider_unavailable", now)
            self._last_ok_mon = None
            self._last_reason = reason or "provider_unavailable"
        self._last_envelope = published
        return published

    def _drop_invalid_quotes(self, snap: Snapshot, now: float) -> tuple[Snapshot, int]:
        """Drop individually invalid quotes while preserving valid executions.

        A measurement-only symbol must not make fresh held-position quotes
        disappear.  Required execution symbols remain fail-closed downstream:
        if their quote was dropped, the worker treats it as missing rather than
        trading on stale or malformed data.
        """
        valid = []
        dropped = 0
        for quote in snap.quotes:
            reason = validate_quote(
                quote, market=snap.market, now=now,
                max_source_age_s=self.max_source_age_s, clock_skew_s=2.0)
            if reason is None:
                valid.append(quote)
            else:
                dropped += 1
        if not dropped or not valid:
            return snap, dropped
        return replace(snap, quotes=tuple(valid),
                       source_ts=max(quote.source_ts for quote in valid)), dropped

    def _validate_scanner(self, snap: Snapshot, now: float) -> tuple[bool, str, tuple]:
        try:
            payload = self.client.get("/v1/scanner")
        except BridgeError as exc:
            return False, exc.reason, ()
        if not isinstance(payload, dict) or int(payload.get("generation", -1)) != self.generation:
            return False, "generation_conflict", ()
        from ..common.contract import decode_candidate  # local import keeps namespace small
        raw = payload.get("candidates", [])
        if not isinstance(raw, list):
            return False, "invalid_schema", ()
        if len(raw) > 100:
            return False, "payload_too_large", ()
        try:
            candidates = tuple(decode_candidate(c) for c in raw)
        except (ValueError, TypeError):
            return False, "invalid_schema", ()
        merged = Snapshot(
            market=snap.market, source=snap.source, source_epoch=snap.source_epoch,
            generation=snap.generation, sequence=snap.sequence,
            upstream_sequence=snap.upstream_sequence, status=snap.status,
            reason=snap.reason, market_state=snap.market_state,
            source_ts=snap.source_ts, received_ts=snap.received_ts,
            quotes=snap.quotes, candidates=candidates)
        ok, reason = validate_snapshot(
            merged, expected_market=self.market, expected_source=self.expected_source,
            source_epoch=self.source_epoch, generation=self.generation, now=now,
            max_source_age_s=self.max_source_age_s,
            required_symbols=self.required_symbols)
        return ok, reason, candidates if ok else ()

    def _publish(self, snap: Snapshot, now: float) -> Envelope:
        envelope = Envelope(
            schema_version=1, snapshot=snap, published_at=now,
            lease_deadline=now + self.lease_ttl_s, host_epoch=self.host_epoch,
            publisher=self.publisher, generation=snap.generation)
        publish_atomic(self.state_dir, self.snapshot_name, envelope)
        return envelope

    def _publish_unready(self, reason: str, now: float) -> Envelope:
        self._published_sequence += 1
        snap = Snapshot(
            market=self.market, source=self.expected_source,
            source_epoch=self.source_epoch, generation=self.generation,
            sequence=self._published_sequence, upstream_sequence=0,
            status="unavailable", reason=safe_reason(reason),
            market_state="unknown", source_ts=0.0, received_ts=now)
        return self._publish(snap, now)

    def readiness(self, now=None, state=None) -> tuple[bool, str]:
        """Contract used by MarketCorner: (ready, fixed_reason)."""
        now = self.clock() if now is None else float(now)
        mon = self.monotonic()
        if self._last_envelope is None:
            return False, "provider_unavailable"
        if self._last_ok_mon is None:
            # Last poll failed: keep its fixed reason (auth/adapter/stale/...).
            return False, self._last_envelope.snapshot.reason
        if mon - self._last_ok_mon > self.lease_ttl_s:
            return False, "lease_expired"
        kwargs = dict(expected_market=self.market, expected_source=self.expected_source,
                      source_epoch=self.source_epoch, generation=self.generation,
                      host_epoch=self.host_epoch, now=now,
                      max_source_age_s=self.max_source_age_s,
                      max_lease_age_s=self.lease_ttl_s,
                      required_symbols=self.required_symbols)
        ok, reason = validate_envelope(self._last_envelope, **kwargs)
        if not ok:
            return False, reason
        ok, reason = is_tradeable(self._last_envelope, **kwargs)
        return (True, "ok") if ok else (False, reason)

    def diagnostics(self) -> dict[str, Any]:
        """Fixed allowlist, no prices/accounts/secrets."""
        ready, reason = self.readiness()
        return {
            "market": self.market, "alive": self.alive, "ready": ready,
            "reason": reason, "generation": self.generation,
            "source": self.expected_source, "publisher": self.publisher,
            "host_epoch": self.host_epoch,
            "dropped_quote_count": self._last_dropped_quote_count,
            "subscriptions": {"status": self._last_subscription_status,
                              "symbol_count": self._last_subscription_count,
                              "max_symbols": self.subscription_max_symbols,
                              "additive_only": True,
                              "process_local": True,
                              "unique_transmitted_count": len(self._additive_subscription_symbols),
                              "budget_saturated": len(self._additive_subscription_symbols) >= self.subscription_max_symbols},
        }
