from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .core import decimal, stamp
from .feeds import FeedUnavailable
from .lab import write_json
from .market_bridge import (PublishedEnvelopeReader, WIRE_ENVELOPE_NAMES,
                            linux_host_epoch, wire_to_worker_symbol)
from .selector import Candidate, SelectorPolicy

STATE_NAME = "selector-feature-state.json"
DIAGNOSTICS_NAME = "selector-feature-diagnostics.json"
MAX_STATE_BYTES = 1024 * 1024
MAX_SYMBOLS = 100
MAX_SAMPLES_PER_SYMBOL = 70
MAX_SAMPLE_AGE_S = 360.0
CLOCK_SKEW_S = 2.0


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _metric_text(value: float) -> str:
    return str(decimal(value))


def _failure_diagnostics(now: float, reason: str) -> dict:
    return {
        "schema_version": 1,
        "status": "unavailable",
        "reason": reason,
        "as_of": now,
        "generation": 0,
        "envelope_sequence": 0,
        "raw_candidate_count": 0,
        "candidate_count": 0,
        "sample_count": 0,
        "incomplete_raw_count": 0,
        "unknown_spread_count": 0,
        "unknown_tradeable_count": 0,
        "cooldown_active_count": 0,
        "quote_missing": [],
        "cooldowns": [],
        "feature_rejections": {},
        "ingest_rejections": {},
        "continuity": {"max_gap_s": 0.0, "state_reset": False, "generation_reset": False},
        "quote_cooldown": {"missing_threshold": 0, "cooldown_s": 0.0},
    }


class MarketBridgeFeatureBuilder:
    def __init__(self, root: Path, *, max_gap_s: float = 10.0,
                 quote_missing_threshold: int = 3, quote_cooldown_s: float = 60.0) -> None:
        if not _finite(max_gap_s) or not 1.0 <= max_gap_s <= 60.0:
            raise ValueError("invalid feature continuity gap")
        if type(quote_missing_threshold) is not int or not 1 <= quote_missing_threshold <= 20:
            raise ValueError("invalid quote missing threshold")
        if not _finite(quote_cooldown_s) or not 1.0 <= quote_cooldown_s <= 3600.0:
            raise ValueError("invalid quote cooldown")
        self.root = Path(root)
        self.state_path = self.root / STATE_NAME
        self.max_gap_s = float(max_gap_s)
        self.quote_missing_threshold = quote_missing_threshold
        self.quote_cooldown_s = float(quote_cooldown_s)

    def _empty_state(self, generation: int = 0, source_epoch: str = "",
                     host_epoch: str = "", publisher: str = "") -> dict:
        return {
            "schema_version": 1,
            "generation": generation,
            "source_epoch": source_epoch,
            "host_epoch": host_epoch,
            "publisher": publisher,
            "last_envelope_sequence": 0,
            "samples": {},
            "quote_failures": {},
            "cooldowns": {},
        }

    def _load_state(self, now: float) -> tuple[dict, bool]:
        try:
            if self.state_path.stat().st_size > MAX_STATE_BYTES:
                raise ValueError("state too large")
            raw = json.loads(self.state_path.read_text())
        except FileNotFoundError:
            return self._empty_state(), False
        except (OSError, UnicodeError, ValueError, TypeError):
            return self._empty_state(), True
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return self._empty_state(), True
        generation = raw.get("generation")
        source_epoch = raw.get("source_epoch")
        host_epoch = raw.get("host_epoch", "")
        sequence = raw.get("last_envelope_sequence")
        if (type(generation) is not int or generation < 0
                or not isinstance(source_epoch, str) or len(source_epoch) > 200
                or not isinstance(host_epoch, str) or len(host_epoch) > 200
                or type(sequence) is not int or sequence < 0):
            return self._empty_state(), True

        samples = {}
        raw_samples = raw.get("samples")
        if not isinstance(raw_samples, dict):
            return self._empty_state(), True
        for symbol, rows in list(raw_samples.items())[:MAX_SYMBOLS]:
            if not re.fullmatch(r"[0-9A-Z]{4}", str(symbol)) or not isinstance(rows, list):
                continue
            clean = []
            for row in rows[-MAX_SAMPLES_PER_SYMBOL:]:
                if not isinstance(row, dict):
                    continue
                try:
                    ts = stamp(row.get("ts"))
                    price = float(row.get("price"))
                    volume = float(row.get("volume"))
                    turnover = float(row.get("turnover"))
                except (TypeError, ValueError, OverflowError):
                    continue
                if (not all(math.isfinite(v) for v in (price, volume, turnover))
                        or price <= 0 or volume < 0 or turnover < 0
                        or ts > now + CLOCK_SKEW_S or now - ts > MAX_SAMPLE_AGE_S):
                    continue
                clean.append({"ts": ts, "price": price, "volume": volume, "turnover": turnover})
            clean.sort(key=lambda item: item["ts"])
            if clean:
                samples[str(symbol)] = clean

        quote_failures = {}
        raw_failures = raw.get("quote_failures")
        if not isinstance(raw_failures, dict):
            return self._empty_state(), True
        for symbol, count in list(raw_failures.items())[:MAX_SYMBOLS]:
            if re.fullmatch(r"[0-9A-Z]{4}", str(symbol)) and type(count) is int and 0 <= count <= 10000:
                quote_failures[str(symbol)] = count

        cooldowns = {}
        raw_cooldowns = raw.get("cooldowns")
        if not isinstance(raw_cooldowns, dict):
            return self._empty_state(), True
        for symbol, until in list(raw_cooldowns.items())[:MAX_SYMBOLS]:
            if (re.fullmatch(r"[0-9A-Z]{4}", str(symbol)) and _finite(until)
                    and 0 < float(until) <= now + 3600.0):
                cooldowns[str(symbol)] = float(until)

        publisher = raw.get("publisher", "")
        if not isinstance(publisher, str) or len(publisher) > 200:
            publisher = ""

        return {
            "schema_version": 1,
            "generation": generation,
            "source_epoch": source_epoch,
            "host_epoch": host_epoch,
            "last_envelope_sequence": sequence,
            "samples": samples,
            "quote_failures": quote_failures,
            "cooldowns": cooldowns,
            "publisher": publisher,
        }, False

    def _quote_map(self, snapshot) -> dict:
        result = {}
        for quote in getattr(snapshot, "quotes", ()):
            symbol = wire_to_worker_symbol(getattr(quote, "symbol", None), "stocks")
            if symbol is not None:
                result[symbol] = quote
        return result

    def _raw_sample(self, candidate, now: float, policy: SelectorPolicy) -> tuple[str | None, dict | None, str]:
        symbol = wire_to_worker_symbol(getattr(candidate, "symbol", None), "stocks")
        if symbol is None:
            return None, None, "invalid_symbol"
        values = (getattr(candidate, "price", None),
                  getattr(candidate, "cumulative_volume", None),
                  getattr(candidate, "cumulative_turnover", None))
        if any(not _finite(value) for value in values):
            return symbol, None, "invalid_schema"
        price, volume, turnover = (float(value) for value in values)
        try:
            ts = stamp(getattr(candidate, "source_ts", None))
        except (TypeError, ValueError, OverflowError):
            return symbol, None, "invalid_schema"
        if price <= 0 or volume < 0 or turnover < 0:
            return symbol, None, "invalid_schema"
        if ts > now + CLOCK_SKEW_S:
            return symbol, None, "future_timestamp"
        if now - ts > policy.candidate_age_s:
            return symbol, None, "stale_data"
        return symbol, {"ts": ts, "price": price, "volume": volume, "turnover": turnover}, "ok"

    def _ingest(self, state: dict, snapshot, now: float, policy: SelectorPolicy,
                tracked_symbols: tuple[str, ...]) -> dict:
        counters = {
            "incomplete_raw": 0,
            "invalid_schema": 0,
            "invalid_symbol": 0,
            "stale_data": 0,
            "future_timestamp": 0,
            "time_regressed": 0,
            "cumulative_regressed": 0,
        }
        quote_map = self._quote_map(snapshot)
        current_symbols = set()
        current_order: list[str] = []
        for raw in list(getattr(snapshot, "candidates", ()))[:MAX_SYMBOLS]:
            symbol, sample, raw_reason = self._raw_sample(raw, now, policy)
            if symbol is None:
                counters["invalid_symbol"] += 1
                continue
            if symbol not in current_symbols:
                current_order.append(symbol)
            current_symbols.add(symbol)
            if sample is None:
                counters[raw_reason] += 1
                if raw_reason == "invalid_schema":
                    counters["incomplete_raw"] += 1
            else:
                rows = state["samples"].setdefault(symbol, [])
                if rows and sample["ts"] < rows[-1]["ts"]:
                    state["samples"][symbol] = [sample]
                    counters["time_regressed"] += 1
                elif rows and sample["ts"] == rows[-1]["ts"]:
                    pass
                else:
                    if rows and (sample["volume"] < rows[-1]["volume"]
                                 or sample["turnover"] < rows[-1]["turnover"]):
                        state["samples"][symbol] = [sample]
                        counters["cumulative_regressed"] += 1
                    else:
                        rows.append(sample)
                rows = state["samples"].get(symbol, [])
                if len(rows) > MAX_SAMPLES_PER_SYMBOL:
                    del rows[:-MAX_SAMPLES_PER_SYMBOL]

            cooldown_until = float(state["cooldowns"].get(symbol, 0.0) or 0.0)
            if symbol in quote_map:
                state["quote_failures"].pop(symbol, None)
                state["cooldowns"].pop(symbol, None)
            elif symbol in tracked_symbols and cooldown_until <= now:
                state["cooldowns"].pop(symbol, None)
                count = int(state["quote_failures"].get(symbol, 0)) + 1
                if count >= self.quote_missing_threshold:
                    state["cooldowns"][symbol] = now + self.quote_cooldown_s
                    state["quote_failures"][symbol] = 0
                else:
                    state["quote_failures"][symbol] = count

        retention = max(policy.momentum_window_s, policy.volume_window_s) + self.max_gap_s + 5.0
        cutoff = now - retention
        for symbol in list(state["samples"]):
            rows = [row for row in state["samples"][symbol] if row["ts"] >= cutoff]
            if rows:
                state["samples"][symbol] = rows
            else:
                del state["samples"][symbol]
        for mapping in (state["quote_failures"], state["cooldowns"]):
            for symbol in list(mapping):
                if symbol not in current_symbols and symbol not in state["samples"]:
                    del mapping[symbol]
        if len(state["samples"]) > MAX_SYMBOLS:
            rows_by_symbol = state["samples"]
            preferred = [symbol for symbol in current_order if symbol in rows_by_symbol]
            preferred_set = set(preferred)
            remainder = [symbol for symbol in rows_by_symbol if symbol not in preferred_set]
            remainder.sort(key=lambda symbol: rows_by_symbol[symbol][-1]["ts"], reverse=True)
            keep = (preferred + remainder)[:MAX_SYMBOLS]
            state["samples"] = {symbol: rows_by_symbol[symbol] for symbol in keep}
        return counters

    def _continuous_window(self, samples: list[dict], end_ts: float, window_s: int):
        start = end_ts - window_s
        rows = [row for row in samples if start <= row["ts"] <= end_ts]
        if len(rows) < 3 or rows[0]["ts"] - start > self.max_gap_s:
            return None, "insufficient_history"
        if end_ts - rows[-1]["ts"] > self.max_gap_s:
            return None, "stale_data"
        for before, after in zip(rows, rows[1:]):
            gap = after["ts"] - before["ts"]
            if gap < 0 or gap > self.max_gap_s:
                return None, "observation_gap"
        return rows, "ok"

    def _features(self, samples: list[dict], end_ts: float, policy: SelectorPolicy):
        momentum_rows, reason = self._continuous_window(samples, end_ts, policy.momentum_window_s)
        if momentum_rows is None:
            return None, reason
        volume_rows, reason = self._continuous_window(samples, end_ts, policy.volume_window_s)
        if volume_rows is None:
            return None, reason
        for rows in (momentum_rows, volume_rows):
            for before, after in zip(rows, rows[1:]):
                if (after["volume"] < before["volume"] or after["turnover"] < before["turnover"]):
                    return None, "cumulative_regressed"

        base_price = momentum_rows[0]["price"]
        last_price = momentum_rows[-1]["price"]
        if base_price <= 0 or last_price <= 0:
            return None, "invalid_candidate"
        momentum_bps = (last_price / base_price - 1.0) * 10000.0
        high = max(row["price"] for row in momentum_rows)
        low = min(row["price"] for row in momentum_rows)
        mid = (high + low) / 2.0
        volatility_bps = (high - low) / mid * 10000.0 if mid > 0 else 5000.0
        if abs(momentum_bps) > 5000.0 or volatility_bps > 5000.0:
            return None, "metric_out_of_bounds"

        rolling_turnover = volume_rows[-1]["turnover"] - volume_rows[0]["turnover"]
        if rolling_turnover < 0:
            return None, "cumulative_regressed"
        start = end_ts - policy.volume_window_s
        midpoint = start + policy.volume_window_s / 2.0
        boundary = next((row for row in volume_rows if row["ts"] >= midpoint), None)
        if boundary is None:
            return None, "insufficient_history"
        first = [row for row in volume_rows if row["ts"] <= boundary["ts"]]
        second = [row for row in volume_rows if row["ts"] >= boundary["ts"]]
        if len(first) < 2 or len(second) < 2:
            return None, "insufficient_history"
        first_elapsed = boundary["ts"] - first[0]["ts"]
        second_elapsed = second[-1]["ts"] - boundary["ts"]
        if first_elapsed <= 0 or second_elapsed <= 0:
            return None, "insufficient_history"
        first_rate = max(0.0, boundary["volume"] - first[0]["volume"]) / first_elapsed
        second_rate = max(0.0, second[-1]["volume"] - boundary["volume"]) / second_elapsed
        if first_rate == 0.0:
            volume_accel = 1.0 if second_rate == 0.0 else 100.0
        else:
            volume_accel = second_rate / first_rate
        volume_accel = max(0.0, min(100.0, volume_accel))
        return {
            "price": last_price,
            "turnover_jpy": rolling_turnover,
            "momentum_bps": momentum_bps,
            "volume_accel": volume_accel,
            "volatility_bps": volatility_bps,
        }, "ok"

    def _diagnostics(self, *, now: float, snapshot, state: dict, status: str, reason: str,
                     candidates: list[Candidate], raw_count: int, incomplete_raw: int,
                     rejections: dict, ingest_rejections: dict,
                     state_reset: bool, generation_reset: bool) -> dict:
        missing = [
            {"symbol": symbol, "count": count}
            for symbol, count in sorted(state["quote_failures"].items())[:20]
            if count > 0
        ]
        cooldowns = [
            {"symbol": symbol, "remaining_s": max(0.0, until - now)}
            for symbol, until in sorted(state["cooldowns"].items())[:20]
            if until > now
        ]
        return {
            "schema_version": 1,
            "status": status,
            "reason": reason,
            "as_of": now,
            "generation": int(getattr(snapshot, "generation", 0) or 0),
            "envelope_sequence": int(getattr(snapshot, "sequence", 0) or 0),
            "raw_candidate_count": raw_count,
            "candidate_count": len(candidates),
            "sample_count": sum(len(rows) for rows in state["samples"].values()),
            "incomplete_raw_count": incomplete_raw,
            "unknown_spread_count": sum(1 for candidate in candidates if candidate.spread_bps is None),
            "unknown_tradeable_count": sum(1 for candidate in candidates if candidate.tradeable is None),
            "cooldown_active_count": len(cooldowns),
            "quote_missing": missing,
            "cooldowns": cooldowns,
            "feature_rejections": {key: rejections[key] for key in sorted(rejections) if rejections[key]},
            "ingest_rejections": {key: ingest_rejections[key] for key in sorted(ingest_rejections)
                                  if ingest_rejections[key] and key != "incomplete_raw"},
            "continuity": {
                "max_gap_s": self.max_gap_s,
                "state_reset": bool(state_reset),
                "generation_reset": bool(generation_reset),
            },
            "quote_cooldown": {
                "missing_threshold": self.quote_missing_threshold,
                "cooldown_s": self.quote_cooldown_s,
            },
        }

    def build(self, snapshot, now: float, policy: SelectorPolicy,
              tracked_symbols: tuple[str, ...] = (), publisher: str = "") -> tuple[list[Candidate], dict]:
        now = stamp(now)
        tracked_symbols = tuple(dict.fromkeys(
            symbol for symbol in tracked_symbols
            if isinstance(symbol, str) and re.fullmatch(r"[0-9A-Z]{4}", symbol)))
        state, state_reset = self._load_state(now)
        host_epoch = linux_host_epoch()
        if state.get("host_epoch") != host_epoch:
            had_hosted_history = bool(state.get("host_epoch") or state["last_envelope_sequence"] or state["samples"])
            state = self._empty_state(host_epoch=host_epoch)
            state_reset = state_reset or had_hosted_history
        generation = int(getattr(snapshot, "generation", 0) or 0)
        source_epoch = str(getattr(snapshot, "source_epoch", "") or "")
        sequence = int(getattr(snapshot, "sequence", 0) or 0)
        # docich#7602: provider は publisher 変化で sequence を 1 から再開する。
        # publisher を追跡せず sequence だけ引き継ぐと、再開した sequence=1 が
        # 旧 sequence へ追いつくまで全 envelope が sequence_regressed で拒否され
        # 新規 entry が止まる。publisher 変化時はフルリセットする。
        if publisher and (state.get("publisher") or "") != publisher:
            # docich#7714: a state migrated from before publisher tracking has
            # publisher="". The truthy check above treated that as "no publisher
            # yet" and skipped the reset, so the restarted sequence=1 was rejected
            # as sequence_regressed until it caught up with the old high-water
            # mark — and the early return never persisted the new publisher.
            # An empty stored publisher with any tracked sequence/samples is a
            # publisher change too.
            had_publisher_state = bool(
                state.get("publisher") or state["last_envelope_sequence"] or state["samples"]
            )
            state = self._empty_state(generation, source_epoch, host_epoch, publisher)
            state_reset = state_reset or had_publisher_state
        else:
            state["publisher"] = publisher or state.get("publisher", "")
        generation_reset = False
        if state["generation"] != generation or state["source_epoch"] != source_epoch:
            generation_reset = bool(state["generation"] or state["source_epoch"])
            last_envelope_sequence = state["last_envelope_sequence"]
            had_identity = bool(state["generation"] or state["source_epoch"])
            state = self._empty_state(generation, source_epoch, host_epoch, publisher or state.get("publisher", ""))
            # generation / source_epoch の変化では provider の sequence は
            # 連続する（publisher 変化でのみ 1 へ戻る）ため引き継ぐ。
            state["last_envelope_sequence"] = last_envelope_sequence
            state_reset = state_reset or had_identity

        raw_count = len(getattr(snapshot, "candidates", ()))
        if sequence < state["last_envelope_sequence"]:
            diagnostics = self._diagnostics(
                now=now, snapshot=snapshot, state=state, status="unavailable",
                reason="sequence_regressed", candidates=[], raw_count=raw_count,
                incomplete_raw=0, rejections={}, ingest_rejections={},
                state_reset=state_reset, generation_reset=generation_reset)
            return [], diagnostics

        ingest_counters = {"incomplete_raw": 0, "invalid_symbol": 0,
                           "time_regressed": 0, "cumulative_regressed": 0}
        if sequence > state["last_envelope_sequence"]:
            ingest_counters = self._ingest(state, snapshot, now, policy, tracked_symbols)
            state["last_envelope_sequence"] = sequence

        quote_map = self._quote_map(snapshot)
        candidates: list[Candidate] = []
        rejections = {}
        for raw in list(getattr(snapshot, "candidates", ()))[:MAX_SYMBOLS]:
            symbol, sample, raw_reason = self._raw_sample(raw, now, policy)
            if symbol is None:
                rejections["invalid_symbol"] = rejections.get("invalid_symbol", 0) + 1
                continue
            if sample is None:
                rejections[raw_reason] = rejections.get(raw_reason, 0) + 1
                continue
            cooldown_until = float(state["cooldowns"].get(symbol, 0.0) or 0.0)
            if cooldown_until > now:
                rejections["cooldown"] = rejections.get("cooldown", 0) + 1
                continue
            rows = state["samples"].get(symbol, [])
            features, reason = self._features(rows, sample["ts"], policy)
            if features is None:
                rejections[reason] = rejections.get(reason, 0) + 1
                continue

            spread_text = None
            tradeable = None
            quote = quote_map.get(symbol)
            if quote is not None:
                try:
                    bid = float(quote.bid)
                    ask = float(quote.ask)
                    bid_size = float(quote.bid_size)
                    ask_size = float(quote.ask_size)
                    if (not all(math.isfinite(value) for value in (bid, ask, bid_size, ask_size))
                            or not 0 < bid <= ask or bid_size < 0 or ask_size < 0):
                        raise ValueError("invalid quote")
                    spread = (ask - bid) / ((ask + bid) / 2.0) * 10000.0
                    if not 0 <= spread <= 1000.0:
                        raise ValueError("invalid spread")
                    spread_text = _metric_text(spread)
                    tradeable = bid_size > 0 and ask_size > 0
                except (TypeError, ValueError, OverflowError):
                    rejections["invalid_candidate"] = rejections.get("invalid_candidate", 0) + 1
                    continue

            candidate = Candidate(
                symbol=symbol,
                ts=sample["ts"],
                price=_metric_text(features["price"]),
                turnover_jpy=_metric_text(features["turnover_jpy"]),
                momentum_bps=_metric_text(features["momentum_bps"]),
                volume_accel=_metric_text(features["volume_accel"]),
                volatility_bps=_metric_text(features["volatility_bps"]),
                spread_bps=spread_text,
                tradeable=tradeable,
            )
            try:
                candidate.validate_feed(now, policy.candidate_age_s)
            except (ValueError, ArithmeticError):
                rejections["invalid_candidate"] = rejections.get("invalid_candidate", 0) + 1
                continue
            candidates.append(candidate)

        active_cooldowns = sum(1 for until in state["cooldowns"].values() if until > now)
        if candidates:
            status, reason = "ok", "ok"
        elif raw_count and rejections.get("invalid_schema", 0) >= raw_count:
            status, reason = "unavailable", "invalid_schema"
        elif raw_count and rejections.get("stale_data", 0) >= raw_count:
            status, reason = "warming_up", "stale_data"
        elif raw_count and rejections.get("future_timestamp", 0) >= raw_count:
            status, reason = "warming_up", "future_timestamp"
        elif not raw_count:
            status, reason = "warming_up", "no_candidates"
        elif active_cooldowns:
            status, reason = "warming_up", "quote_cooldown"
        else:
            status, reason = "warming_up", "insufficient_history"

        diagnostics = self._diagnostics(
            now=now, snapshot=snapshot, state=state, status=status, reason=reason,
            candidates=candidates, raw_count=raw_count,
            incomplete_raw=rejections.get("invalid_schema", 0), rejections=rejections,
            ingest_rejections=ingest_counters, state_reset=state_reset,
            generation_reset=generation_reset)
        write_json(self.state_path, state)
        return candidates, diagnostics


def read_market_bridge_candidates(config: dict, data_root: Path, worker_root: Path,
                                  now: float, policy: SelectorPolicy, *,
                                  envelope_file: str | None = None,
                                  tracked_symbols: tuple[str, ...] = ()) -> tuple[list[Candidate], dict]:
    now = stamp(now)
    name = envelope_file or config.get("envelope_file", WIRE_ENVELOPE_NAMES["stocks"])
    reader = PublishedEnvelopeReader("stocks", Path(data_root) / name)
    snapshot, reason = reader.ready_snapshot(now)
    diagnostics_path = Path(worker_root) / DIAGNOSTICS_NAME
    if snapshot is None:
        write_json(diagnostics_path, _failure_diagnostics(now, reason))
        raise FeedUnavailable(f"market-bridge selector unavailable ({reason})")
    builder = MarketBridgeFeatureBuilder(worker_root)
    candidates, diagnostics = builder.build(snapshot, now, policy, tracked_symbols,
                                            publisher=getattr(reader, "last_publisher", ""))
    write_json(diagnostics_path, diagnostics)
    if diagnostics["status"] == "unavailable":
        raise FeedUnavailable(f"market-bridge selector unavailable ({diagnostics['reason']})")
    return candidates, diagnostics
