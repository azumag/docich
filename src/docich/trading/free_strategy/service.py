"""Separate PAPER research loop. It never shares the existing paper account."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
from decimal import Decimal
import hashlib
import math
import os
from pathlib import Path
import tempfile
import time

from ..market_data import MarketFrame
from .broker import settle_observation
from .contract import MAX_INPUT, StrategyError, decimal_text, encode
from .evaluation import evaluate
from .sandbox import DockerSandbox, SandboxError
from .store import LabStore


def write_health(directory: Path, *, now: float, status: str, codes: list[str], completed: int = 0):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {"schema_version": 1, "mode": "PAPER", "status": status, "heartbeat_at": now,
               "completed_experiments": completed, "error_codes": sorted(set(codes))[:8]}
    fd, filename = tempfile.mkstemp(dir=directory, prefix=".health-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encode(payload))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(filename, directory / "health.json")
    finally:
        Path(filename).unlink(missing_ok=True)


LIVE_WEIGHTS_FILENAME = "live_weights.json"


def write_live_weights(directory: Path, exp: dict, artifact, prices: dict, *, now: float) -> None:
    """Publish the LIVE mirror's position weights (value / equity per symbol) for LIVE.

    Read by ``trading/live/free_mirror.py``; LIVE never runs the candidate code.  Written
    after the mirror's settlement and before its next decision, from the same prices.
    """
    account = exp["account"]
    cash = Decimal(account["cash_jpy"])
    values = {symbol: Decimal(amount) * prices[symbol]
              for symbol, amount in account["positions"].items()
              if Decimal(amount) > 0 and symbol in prices}
    equity = cash + sum(values.values(), Decimal(0))
    if equity <= 0:
        return
    payload = {"schema_version": 1, "mode": "PAPER", "artifact": exp["artifact"],
               "experiment": exp["id"], "observed_at": now, "equity_jpy": decimal_text(equity),
               "symbols": sorted(artifact.payload["symbols"]),
               "weights": {symbol: decimal_text((value / equity).quantize(Decimal("1e-8")))
                           for symbol, value in sorted(values.items())}}
    fd, filename = tempfile.mkstemp(dir=directory, prefix=".weights-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encode(payload))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(filename, directory / LIVE_WEIGHTS_FILENAME)
    finally:
        Path(filename).unlink(missing_ok=True)


@contextmanager
def cycle_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / "cycle.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StrategyError("cycle_busy") from exc
        yield


def build_context(store: LabStore, exp: dict, frames: dict, *, now: float) -> tuple[dict, dict]:
    artifact = store.artifact(exp["artifact"])
    symbols = artifact.payload["symbols"]
    series = {}
    for symbol in symbols:
        frame = frames.get(symbol)
        if (not isinstance(frame, MarketFrame) or frame.symbol != symbol or frame.timeframe_seconds != 300
                or len(frame.timestamps) != len(frame.closes) or len(frame.closes) != len(frame.volumes)
                or len(frame.closes) > 144):
            raise StrategyError("history_unavailable")
        if (any(not math.isfinite(stamp) for stamp in frame.timestamps)
                or any(b <= a for a, b in zip(frame.timestamps, frame.timestamps[1:]))
                or any(not price.is_finite() or price <= 0 for price in frame.closes)
                or any(not volume.is_finite() or volume < 0 for volume in frame.volumes)):
            raise StrategyError("history_invalid")
        # Only completed candles are delivered. No future suffix exists in the guest.
        values = [{"start_at": stamp, "end_at": stamp + 300,
                   "close": decimal_text(price), "volume": decimal_text(volume), "available_at": now}
                  for stamp, price, volume in zip(frame.timestamps, frame.closes, frame.volumes)
                  if stamp + 300 <= now]
        if len(values) < 2 or not 0 <= now - values[-1]["end_at"] <= 600:
            raise StrategyError("history_stale")
        series[symbol] = values
    cutoff = min(values[-1]["end_at"] for values in series.values())
    series = {symbol: [v for v in values if v["end_at"] <= cutoff] for symbol, values in series.items()}
    if any(len(values) < 2 for values in series.values()):
        raise StrategyError("history_unaligned")
    run_id = hashlib.sha256(f"{exp['id']}:{cutoff:.6f}".encode()).hexdigest()
    context = {"schema_version": 1, "run_id": run_id, "logical_time": now, "data_cutoff": cutoff,
        "seed": int(run_id[:8], 16), "market_history": series,
        "balances": {"JPY": exp["account"]["cash_jpy"]}, "positions": exp["account"]["positions"],
        "pending_targets": exp["pending"], "recent_fills": store.recent_fills(exp["id"]),
        "state": exp["strategy_state"], "state_revision": exp["revision"],
        "parameters": artifact.payload["parameters"], "constraints": exp["policy"],
        "allowed_symbols": symbols}
    from decimal import Decimal
    prices = {symbol: Decimal(values[-1]["close"]) for symbol, values in series.items()}
    return context, prices


def _valuation_inputs(gateway, symbols: list[str], *, now_fn) -> tuple[dict, dict, float]:
    statuses = gateway.fetch_circuit_break_statuses(symbols, fetched_at=now_fn()) if symbols else {}
    books = gateway.fetch_depth_books(symbols, now=now_fn(), limit=20) if symbols else {}
    return statuses, books, float(now_fn())


def run_cycle(trading_dir: Path, *, image: str, gateway, runner=None, now_fn=time.time) -> dict:
    directory = Path(trading_dir) / "free-strategies"
    with cycle_lock(directory):
        store = LabStore(directory / "lab.sqlite3")
        codes, completed = [], 0
        runner = runner or DockerSandbox(image, state_dir=directory)
        runner_verified = False
        write_health(directory, now=now_fn(), status="running", codes=[])
        try:
            reconcile_orphan = getattr(runner, "reconcile_orphan", None)
            if callable(reconcile_orphan):
                try:
                    reconcile_orphan()
                except StrategyError as exc:
                    codes.append(str(exc))
                except (OSError, UnicodeError):
                    codes.append("sandbox_cleanup_unavailable")
            ids = store.observed_ids()
            mirror_ids = set(store.observed_mirror_ids())
            markets = gateway.discover_markets() if ids else {}
            for identity in ids:
                exp = store.experiment(identity)
                execution_failure = None
                try:
                    now = float(now_fn())
                    if now >= exp["end_at"]:
                        # No candidate execution after the deadline. Existing
                        # holdings still require a fresh terminal valuation.
                        position_symbols = sorted(exp["account"]["positions"])
                        statuses, books, observed_at = _valuation_inputs(
                            gateway, position_symbols, now_fn=now_fn
                        )
                        settle_observation(
                            store, identity, markets=markets, books=books,
                            statuses=statuses, now=observed_at,
                        )
                        evaluate(store, identity, now=observed_at)
                        completed += 1
                        continue

                    if exp["phase"] == "paused":
                        # Paused PAPER strategies never run guest code or create
                        # new fills, but their holdings remain marked to market.
                        position_symbols = sorted(exp["account"]["positions"])
                        statuses, books, observed_at = _valuation_inputs(
                            gateway, position_symbols, now_fn=now_fn
                        )
                        settle_observation(
                            store, identity, markets=markets, books=books,
                            statuses=statuses, now=observed_at,
                        )
                        evaluate(store, identity, now=observed_at)
                        completed += 1
                        continue

                    artifact = store.artifact(exp["artifact"])
                    if artifact.payload["image"] != image:
                        raise StrategyError("runtime_image_mismatch")
                    symbols = artifact.payload["symbols"]
                    frames = gateway.fetch_market_frames(symbols, timeframe="5m", limit=144, now=now)
                    # Settlement/evaluation is host-owned and does not depend on
                    # gVisor being available for the next decision.
                    valuation_symbols = sorted(set(exp["account"]["positions"]) | set(exp["pending"]))
                    statuses, books, observed_at = _valuation_inputs(
                        gateway, valuation_symbols, now_fn=now_fn
                    )
                    exp = settle_observation(
                        store, identity, markets=markets, books=books,
                        statuses=statuses, now=observed_at,
                    )
                    evaluate(store, identity, now=observed_at)
                    if exp["phase"] not in {"research", "paper_validating"}:
                        completed += 1
                        continue
                    context, prices = build_context(store, exp, frames, now=observed_at)
                    # Pre-check the exact gVisor stdin envelope before any guest launch.
                    # More symbols are allowed, so the context (not a symbol cap) is the
                    # bound; an oversized cycle fails with a fixed code and no container.
                    if len(encode({"source": artifact.payload["source"], "context": context})) > MAX_INPUT:
                        raise StrategyError("context_input_limit")
                    if identity in mirror_ids:
                        write_live_weights(directory, exp, artifact, prices, now=observed_at)
                    if exp["last_bar"] is None or context["data_cutoff"] > exp["last_bar"]:
                        # Only candidate execution needs gVisor. A broken runner
                        # cannot freeze host-owned valuation of existing PAPER risk.
                        if not runner_verified:
                            runner.preflight()
                            runner_verified = True
                        try:
                            decision = runner.run(artifact, context)
                        except StrategyError as exc:
                            detail = dict(getattr(exc, "diagnostics", {}) or {})
                            detail.setdefault("schema_version", 1)
                            detail["error"] = str(exc)
                            execution_failure = {
                                "run_id": context["run_id"],
                                "failed_at": float(now_fn()),
                                "detail": detail,
                            }
                            raise
                        store.accept(identity, exp["revision"], bar=context["data_cutoff"],
                                     accepted_at=now_fn(), run_id=context["run_id"], decision=decision, prices=prices)
                    completed += 1
                except StrategyError as exc:
                    code = str(exc)
                    codes.append(code)
                    quarantine = code != "invalid_cleanup_receipt" and (
                        code.startswith(("invalid_", "nonfinite_", "json_", "duplicate_", "strategy_")) or code in {
                            "sandbox_timeout", "sandbox_output_limit", "artifact_integrity_failed"}
                    )
                    store.error(identity, exp["revision"], code, quarantine=quarantine, failure=execution_failure)
                except Exception:
                    # Neither source nor public-API/provider exception text leaves here.
                    codes.append("public_data_unavailable")
                    store.error(identity, exp["revision"], "public_data_unavailable")
        except (StrategyError, SandboxError) as exc:
            codes.append(str(exc))
        except Exception:
            codes.append("lab_cycle_failed")
        finally:
            store.close()
        status = "degraded" if codes else "idle"
        write_health(directory, now=now_fn(), status=status, codes=codes, completed=completed)
        return {"mode": "PAPER", "status": status, "completed": completed, "error_codes": sorted(set(codes))}
