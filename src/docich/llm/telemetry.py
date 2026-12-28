"""Secret-free, bounded telemetry for native dispatch attempts."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .contracts import AgentSpec, KNOWN_FAILURE_DETAILS, VALIDATOR_FAILURE_DETAILS


def record(
    directory: Path,
    *,
    event: str,
    label: str,
    spec: AgentSpec | None = None,
    returncode: int = 0,
    failure_kind: str = "",
    latency_ms: int = 0,
    detail: str = "",
) -> None:
    """Write only fixed metadata; prompt, output, stderr and credentials never enter it."""

    if os.environ.get("DOCICH_LLM_TELEMETRY", "1") == "0":
        return
    if event not in {"attempt", "success", "failure", "skipped", "queue_giveup"}:
        return
    row = {
        "ts": int(time.time()),
        "event": event,
        "label": label,
        "agent": spec.raw if spec else "",
        "resolved_model": spec.resolved_model if spec else "",
        "rc": int(returncode),
        "failure_kind": failure_kind,
        "latency_ms": max(int(latency_ms), 0),
    }
    if isinstance(detail, str) and detail in KNOWN_FAILURE_DETAILS:
        row["detail"] = detail
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{time.strftime('%Y%m%d')}.jsonl"
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        # Metrics are diagnostic only; a read-only or full state directory must
        # never turn a successful provider response into a failed generation.
        return


def _legacy_row(
    event: str,
    label: str,
    spec: AgentSpec | None,
    returncode: int,
    failure_kind: str,
    detail: str = "",
) -> dict[str, object]:
    """Build one row in the legacy shell ai_stats JSONL contract.

    The compatibility row intentionally carries only fixed generation metadata.
    Prompt text, generated output, provider stderr, HTTP details and credentials
    are outside this contract.  ``failure_kind`` is already a bounded safe enum,
    so it may occupy the legacy free-form ``error`` field without becoming a new
    secret channel.  Validator detail is also a fixed structural enum; keeping
    only the outer ``validator_failed`` bucket made production radio failures
    indistinguishable in runtime diagnostics, so that narrow case carries the
    detail instead.  Direct provider transport detail remains native-only.
    """

    now = time.time()
    row: dict[str, object] = {
        "ts": int(now),
        "day": time.strftime("%Y%m%d", time.localtime(now)),
        "event": event,
        "label": label,
        "agent": spec.raw if spec else "",
        "rc": str(int(returncode)) if event in {"ok", "fail", "winner"} else "",
        "resolved_model": spec.resolved_model if spec else "",
    }
    if event == "fail" and failure_kind:
        error = failure_kind
        if failure_kind == "validator_failed" and detail in VALIDATOR_FAILURE_DETAILS:
            error = detail
        row["error"] = error
    return row


def legacy_events(
    *,
    event: str,
    spec: AgentSpec | None,
    returncode: int,
    failure_kind: str,
) -> tuple[str, ...]:
    """Map native dispatcher events to the legacy ai_stats event vocabulary."""

    if event == "attempt":
        return ("attempt",)
    if event == "success":
        # Native dispatch records one successful provider, which is both the
        # provider-level ok and the chain-level winner in the shell contract.
        return ("ok", "winner")
    if event == "queue_giveup":
        return ("queue_giveup",)
    if event != "failure":
        return ()
    if failure_kind == "gate_giveup" or returncode == 91:
        return ("gate_giveup",)
    if spec is not None:
        return ("fail",)
    # The final spec-less failure is emitted only after every chain candidate
    # was exhausted.  Other spec-less terminal failures (for example expired
    # image context) are not chain all_failed events.
    if failure_kind in {"failed", "rate_limit"}:
        return ("all_failed",)
    return ()


def record_legacy(
    directory: Path,
    *,
    event: str,
    label: str,
    spec: AgentSpec | None = None,
    returncode: int = 0,
    failure_kind: str = "",
    latency_ms: int = 0,
    detail: str = "",
    agents: tuple[AgentSpec, ...] = (),
    include_all_failed: bool = True,
    include_winner: bool = True,
) -> None:
    """Best-effort projection into legacy shell ai_stats JSONL."""

    if os.environ.get("DOCICH_LLM_TELEMETRY", "1") == "0":
        return
    events = legacy_events(event=event, spec=spec, returncode=returncode,
                           failure_kind=failure_kind)
    if not include_all_failed:
        # Hybrid shell migration tries the legacy CLI chain after a native
        # all-stage failure.  That outer chain owns the terminal all_failed
        # row; emitting it here would make a recovered generation look like an
        # outage.
        events = tuple(candidate for candidate in events if candidate != "all_failed")
    if not include_winner:
        # Fact-check applies additional length/style selection outside the
        # provider-chain validator.  Its caller records winner only after that
        # final acceptance, while ok still means the provider produced a valid
        # chain candidate.
        events = tuple(candidate for candidate in events if candidate != "winner")
    if not events:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{time.strftime('%Y%m%d')}.jsonl"
        with target.open("a", encoding="utf-8") as handle:
            for legacy_event in events:
                row = _legacy_row(legacy_event, label, spec, returncode, failure_kind, detail)
                if legacy_event == "all_failed" and agents:
                    row["resolved_model"] = ",".join(candidate.resolved_model for candidate in agents)
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        return
