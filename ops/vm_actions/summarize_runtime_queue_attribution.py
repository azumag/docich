#!/usr/bin/env python3
"""Extend the public runtime summary with bounded operational attribution.

The VM diagnostics already expose the 15-minute aggregate queue-giveup count
plus a bounded, redacted recent-event sample.  A queue_giveup can therefore age
out of the sample while remaining present in the aggregate.  This helper keeps
the existing runtime summary unchanged and adds fixed-category caller
attribution where sample evidence exists; any aggregate remainder is assigned
to ``unknown`` rather than being silently reported as zero for every
component.

Soren also emits a dedicated ``queue_giveup_detail`` event with only a bounded
wait and a fixed holder category.  The collector validates that strict grammar
before placing fixed counters in diagnostics; this helper projects those
counters separately so caller attribution can never be confused with the lane
holder that caused the wait.

It is the single runtime-summary entry point used by the VM monitor, so it also
composes the fixed ``ai_rate_limit_pressure`` signal and bounded improvement
retry state.  That keeps observability additions in one ``severity``/``summary``
step-output pair instead of competing for the same GitHub Actions output key.

Only fixed counts/booleans and capped ages are emitted. Dynamic component
labels, providers, models, errors, paths, prompts, credentials and free-form
blocker values are never printed.
"""
import json
import sys

from summarize_runtime import COMPONENTS, _component_bucket, _failure_cause, summarize
from summarize_runtime_pressure import rate_limit_pressure


ATTRIBUTION_COMPONENTS = COMPONENTS + ("unknown",)
QUEUE_GIVEUP_HOLDERS = (
    "radio_prepass",
    "radio_main",
    "news",
    "jiji",
    "celebration",
    "other",
    "unknown",
)
QUEUE_GIVEUP_WAIT_CAP_SEC = 86400
CHAIN_SUMMARY_KEYS = (
    "chain_summary_sampled",
    "multi_vercel_429_chains",
    "multi_vercel_429_non_vercel_recovered",
    "multi_vercel_429_all_failed",
)
BUDGET_EXHAUSTED_DETAIL_COMPONENTS = ("radio_prepass", "radio_main")
BUDGET_EXHAUSTED_DETAIL_MAX_COUNT = 99
BUDGET_EXHAUSTED_DETAIL_MAX_LAST_BUDGET_SEC = 240
QUEUE_ACQUIRED_LANES = ("comment", "radio", "improve", "other")
RADIO_CORRELATION_COUNT_KEYS = (
    "generation_started",
    "model_attempts",
    "model_failures",
    "queue_acquired",
    "queue_giveups",
    "gate_giveups",
    "budget_exhausted",
    "queued",
    "render_ready",
    "playback_started",
    "playback_completed",
    "playback_retried",
    "playback_discarded",
)
RADIO_CORRELATION_INCOMPLETE_KEYS = (
    "started_not_queued",
    "queued_not_render_ready",
    "render_ready_not_playback_started",
    "playback_started_not_completed",
)
RADIO_CORRELATION_DURATION_KEYS = (
    "generation_to_queue_sec",
    "generation_to_playback_start_sec",
    "queue_to_playback_start_sec",
    "render_to_playback_start_sec",
    "playback_sec",
)
RADIO_CORRELATION_WORKER_KEYS = (
    "pid_present",
    "alive",
    "zombie",
    "stale_pid_file",
    "paused",
)
RADIO_CORRELATION_QUEUE_COUNT_KEYS = ("pending", "playing", "ready", "rendering", "retry")
RADIO_CORRELATION_QUEUE_SCAN_STATES = ("ok", "capped", "error")
RADIO_SCHEDULER_GATE_MASKS = {
    "backpressure_gate_marker": 1,
    "peak_queue_gate_marker": 2,
    "cpu_load_gate_marker": 4,
    "program_corner_gate_marker": 8,
}
RADIO_PLAYBACK_BLOCKER_MASKS = {
    "comment_backlog_present": 1,
    "audio_worker_unavailable": 2,
    "render_retry_due": 4,
    "rendering_stale": 8,
    "scan_incomplete": 16,
}
RADIO_CORRELATION_MAX_GROUPS = 512
RADIO_CORRELATION_MAX_STAGE_SEC = 86400
RADIO_CORRELATION_SCHEDULER_MAX_AGE_SEC = 30 * 86400
RADIO_CORRELATION_DEFERRED_SCAN_LIMIT = 512
IMPROVEMENT_BLOCKERS = (
    "rate_limit_backoff",
    "peak_hour_defer",
    "ab_pending",
    "daemon_paused",
    "unknown",
)
IMPROVEMENT_AGE_CAP_SEC = 86400
PAPER_IMPROVE_ACTIVE_STATUSES = frozenset({"queued", "running"})
PAPER_IMPROVE_STALE_SEC = 1800


def _integer(mapping, name):
    value = mapping.get(name, 0) if isinstance(mapping, dict) else 0
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _bounded_age(mapping, name):
    """Return a non-negative age capped at one day plus a capped flag."""
    value = mapping.get(name) if isinstance(mapping, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0, False
    return min(value, IMPROVEMENT_AGE_CAP_SEC), value > IMPROVEMENT_AGE_CAP_SEC


def _improvement_metrics(data):
    """Project retry state to fixed booleans/capped counters only.

    ``blocked_by`` is private runtime state even though the collector already
    restricts it to stable values.  Re-check the allowlist here and emit only
    one boolean per known category so an unexpected/free-form value can never
    enter the public GitHub issue body.
    """
    improvement = data.get("improvement") if isinstance(data, dict) else None
    improvement = improvement if isinstance(improvement, dict) else {}
    retry_age, retry_age_capped = _bounded_age(improvement, "retry_age_sec")
    backoff_age, backoff_age_capped = _bounded_age(improvement, "backoff_age_sec")
    raw_blockers = improvement.get("blocked_by")
    blockers = {
        item for item in raw_blockers
        if isinstance(raw_blockers, list) and isinstance(item, str) and item in IMPROVEMENT_BLOCKERS
    } if isinstance(raw_blockers, list) else set()
    metrics = [
        f"improvement_running={int(improvement.get('running') is True)}",
        f"improvement_backing_off={int(improvement.get('backing_off') is True)}",
        f"improvement_retry_age_sec={retry_age}",
        f"improvement_retry_age_capped={int(retry_age_capped)}",
        f"improvement_backoff_age_sec={backoff_age}",
        f"improvement_backoff_age_capped={int(backoff_age_capped)}",
    ]
    metrics.extend(
        f"improvement_blocked_by_{blocker}={int(blocker in blockers)}"
        for blocker in IMPROVEMENT_BLOCKERS
    )
    return metrics


def _paper_improve_stale(data):
    """Return a fixed stale flag for PAPER improve metadata only.

    The collector already reduces PAPER improve state to fixed lifecycle fields
    and a file age.  Treat queued/running metadata older than the conservative
    30-minute bound as stale, while failing closed to zero for malformed shapes.
    This is observability-only: it does not change runtime severity or mutate
    production state.
    """
    corners = data.get("corners") if isinstance(data, dict) else None
    paper = corners.get("paper_improve") if isinstance(corners, dict) else None
    if not isinstance(paper, dict) or paper.get("status") not in PAPER_IMPROVE_ACTIVE_STATUSES:
        return 0
    age = paper.get("age_sec")
    if isinstance(age, bool) or not isinstance(age, int) or age < 0:
        return 0
    return int(age > PAPER_IMPROVE_STALE_SEC)


def budget_exhausted_metrics(data):
    """Project budget exhaustion to fixed component counters only.

    The collector owns the dynamic-label trust boundary and emits only the
    fixed COMPONENTS mapping. Re-check the shape here before publishing it in a
    GitHub issue; inconsistent maps fail closed to zeroed attribution while the
    aggregate count remains visible.
    """
    ai = data.get("ai") if isinstance(data, dict) else None
    ai = ai if isinstance(ai, dict) else {}
    total = _integer(ai, "budget_exhausted_15m")
    raw_counts = ai.get("budget_exhausted_components")
    raw_counts = raw_counts if isinstance(raw_counts, dict) else {}
    counts = {component: _integer(raw_counts, component) for component in COMPONENTS}
    consistent = sum(counts.values()) == total
    if not consistent:
        counts = {component: 0 for component in COMPONENTS}
    return total, counts, consistent


def budget_exhausted_detail_metrics(data):
    """Project validated RADIO dispatch detail to bounded fixed counters."""
    ai = data.get("ai") if isinstance(data, dict) else None
    ai = ai if isinstance(ai, dict) else {}

    def strict_nonnegative(mapping, name):
        value = mapping.get(name) if isinstance(mapping, dict) else None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value

    sampled_raw = strict_nonnegative(ai, "budget_exhausted_detail_sampled")
    malformed_raw = strict_nonnegative(ai, "budget_exhausted_detail_malformed")
    missing_raw = strict_nonnegative(ai, "budget_exhausted_detail_missing")
    sampled = sampled_raw if sampled_raw is not None else 0
    malformed = malformed_raw if malformed_raw is not None else 0
    missing = missing_raw if missing_raw is not None else 0
    consistent = all(value is not None for value in (sampled_raw, malformed_raw, missing_raw))

    raw_components = ai.get("budget_exhausted_detail_components")
    raw_components = raw_components if isinstance(raw_components, dict) else {}
    rows = {}
    component_samples = 0
    for component in BUDGET_EXHAUSTED_DETAIL_COMPONENTS:
        raw = raw_components.get(component)
        values = {
            name: strict_nonnegative(raw, name)
            for name in (
                "sampled",
                "exec_sum",
                "skip_sum",
                "last_budget_min_sec",
                "last_budget_max_sec",
            )
        }
        if any(value is None for value in values.values()):
            consistent = False
            values = {name: 0 for name in values}
        row_sampled = values["sampled"]
        component_samples += row_sampled
        if (
            values["exec_sum"] > row_sampled * BUDGET_EXHAUSTED_DETAIL_MAX_COUNT
            or values["skip_sum"] > row_sampled * BUDGET_EXHAUSTED_DETAIL_MAX_COUNT
            or values["last_budget_min_sec"] > BUDGET_EXHAUSTED_DETAIL_MAX_LAST_BUDGET_SEC
            or values["last_budget_max_sec"] > BUDGET_EXHAUSTED_DETAIL_MAX_LAST_BUDGET_SEC
            or values["last_budget_min_sec"] > values["last_budget_max_sec"]
            or (
                row_sampled == 0
                and any(values[name] != 0 for name in values if name != "sampled")
            )
        ):
            consistent = False
        rows[component] = values
    if component_samples != sampled:
        consistent = False
    if not consistent:
        rows = {
            component: {
                "sampled": 0,
                "exec_sum": 0,
                "skip_sum": 0,
                "last_budget_min_sec": 0,
                "last_budget_max_sec": 0,
            }
            for component in BUDGET_EXHAUSTED_DETAIL_COMPONENTS
        }

    raw_budget_counts = ai.get("budget_exhausted_components")
    raw_budget_counts = raw_budget_counts if isinstance(raw_budget_counts, dict) else {}
    radio_total = sum(
        _integer(raw_budget_counts, component)
        for component in BUDGET_EXHAUSTED_DETAIL_COMPONENTS
    )
    coverage_exact = consistent and sampled + malformed + missing == radio_total
    return sampled, malformed, missing, rows, consistent, coverage_exact


def invalid_output_component_metrics(data):
    """Attribute sampled invalid-output failures to fixed component buckets.

    ``recent_events`` is already bounded/redacted by the VM collector. Reuse
    the same fixed failure classifier and component allowlist as the base
    summary, and publish counts only. Dynamic labels, providers, models and
    error previews are never copied into the output.
    """
    ai = data.get("ai") if isinstance(data, dict) else None
    recent = ai.get("recent_events") if isinstance(ai, dict) else None
    counts = {component: 0 for component in COMPONENTS}
    if not isinstance(recent, list):
        return counts
    for event in recent:
        if _failure_cause(event) == "invalid_output":
            counts[_component_bucket(event)] += 1
    return counts


def attribute_queue_giveups(data):
    """Return fixed caller buckets, failing closed to ``unknown``.

    ``consistent`` means the bounded recent sample does not contain more
    queue-giveup events than the full-window aggregate. ``exact`` means every
    aggregate event is still present in the recent sample, so no unknown
    remainder was required. These are caller metrics only; holder metrics are
    projected independently by :func:`attribute_queue_giveup_holders`.
    """
    queues = data.get("queues") if isinstance(data, dict) else None
    ai = data.get("ai") if isinstance(data, dict) else None
    aggregate = _integer(queues or {}, "queue_giveups_15m")
    recent = (ai or {}).get("recent_events") if isinstance(ai, dict) else None

    aggregate_components = ai.get("queue_giveup_components") if isinstance(ai, dict) else None
    if isinstance(aggregate_components, dict):
        fixed = {component: 0 for component in ATTRIBUTION_COMPONENTS}
        valid = True
        for component in COMPONENTS:
            value = aggregate_components.get(component, 0)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                valid = False
                break
            fixed[component] = value
        if valid and sum(fixed.values()) == aggregate:
            return fixed, True, True

    counts = {component: 0 for component in ATTRIBUTION_COMPONENTS}
    if not isinstance(recent, list):
        counts["unknown"] = aggregate
        return counts, False, False

    sampled = 0
    for event in recent:
        if not isinstance(event, dict) or event.get("event") != "queue_giveup":
            continue
        sampled += 1
        counts[_component_bucket(event)] += 1

    if sampled > aggregate:
        # The payload is internally inconsistent. Do not publish partial fixed
        # buckets as though they covered the aggregate.
        counts = {component: 0 for component in ATTRIBUTION_COMPONENTS}
        counts["unknown"] = aggregate
        return counts, False, False

    counts["unknown"] = aggregate - sampled
    return counts, True, counts["unknown"] == 0


def attribute_queue_giveup_holders(data):
    """Return fixed holder counters from validated detail telemetry.

    The collector is the trust boundary for the detail grammar, but re-check
    every shape here before publishing it to a GitHub issue.  An inconsistent
    holder map fails closed to zeroed holder buckets. ``exact`` additionally
    requires one valid detail record for every aggregate queue giveup and no
    malformed detail records in the window.
    """
    queues = data.get("queues") if isinstance(data, dict) else None
    ai = data.get("ai") if isinstance(data, dict) else None
    ai = ai if isinstance(ai, dict) else {}
    aggregate = _integer(queues or {}, "queue_giveups_15m")
    sampled = _integer(ai, "queue_giveup_detail_sampled")
    malformed = _integer(ai, "queue_giveup_detail_malformed")
    wait_max = min(_integer(ai, "queue_giveup_detail_wait_max_sec"), QUEUE_GIVEUP_WAIT_CAP_SEC)
    raw_counts = ai.get("queue_giveup_detail_holders")
    raw_counts = raw_counts if isinstance(raw_counts, dict) else {}
    counts = {holder: _integer(raw_counts, holder) for holder in QUEUE_GIVEUP_HOLDERS}
    consistent = sum(counts.values()) == sampled
    if not consistent:
        counts = {holder: 0 for holder in QUEUE_GIVEUP_HOLDERS}
        wait_max = 0
    exact = consistent and malformed == 0 and sampled == aggregate
    return counts, sampled, malformed, wait_max, consistent, exact


def queue_acquired_detail_metrics(data):
    """Project successful queue waits to fixed lane/counter metrics."""
    ai = data.get("ai") if isinstance(data, dict) else None
    ai = ai if isinstance(ai, dict) else {}

    def strict_nonnegative(mapping, name):
        value = mapping.get(name) if isinstance(mapping, dict) else None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value

    sampled_raw = strict_nonnegative(ai, "queue_acquired_detail_sampled")
    malformed_raw = strict_nonnegative(ai, "queue_acquired_detail_malformed")
    missing_raw = strict_nonnegative(ai, "queue_acquired_detail_missing")
    wait_sum_raw = strict_nonnegative(ai, "queue_acquired_detail_wait_sum_sec")
    wait_max_raw = strict_nonnegative(ai, "queue_acquired_detail_wait_max_sec")
    sampled = sampled_raw or 0
    malformed = malformed_raw or 0
    missing = missing_raw or 0
    wait_sum = wait_sum_raw or 0
    wait_max = wait_max_raw or 0
    raw_lanes = ai.get("queue_acquired_detail_lanes")
    raw_lanes = raw_lanes if isinstance(raw_lanes, dict) else {}
    lanes = {lane: strict_nonnegative(raw_lanes, lane) for lane in QUEUE_ACQUIRED_LANES}
    consistent = all(value is not None for value in (sampled_raw, malformed_raw, missing_raw, wait_sum_raw, wait_max_raw))
    consistent = consistent and all(value is not None for value in lanes.values())
    lanes = {lane: value if value is not None else 0 for lane, value in lanes.items()}
    if sum(lanes.values()) != sampled:
        consistent = False
    if wait_max > QUEUE_GIVEUP_WAIT_CAP_SEC or wait_sum > sampled * QUEUE_GIVEUP_WAIT_CAP_SEC or wait_max > wait_sum:
        consistent = False
    if not consistent:
        lanes = {lane: 0 for lane in QUEUE_ACQUIRED_LANES}
        wait_sum = 0
        wait_max = 0
    return sampled, malformed, missing, wait_sum, wait_max, lanes, consistent


def radio_generation_correlation_metrics(data):
    """Project radio generation/playback correlation without exposing IDs."""
    ai = data.get("ai") if isinstance(data, dict) else None
    corr = ai.get("radio_generation_correlation") if isinstance(ai, dict) else None
    present = isinstance(corr, dict)
    corr = corr if isinstance(corr, dict) else {}

    def strict_nonnegative(mapping, name):
        value = mapping.get(name) if isinstance(mapping, dict) else None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value

    tracked = strict_nonnegative(corr, "tracked_generations")
    invalid_ids = strict_nonnegative(corr, "invalid_generation_ids")
    overflow = strict_nonnegative(corr, "id_overflow")
    raw_counts = corr.get("counts") if isinstance(corr.get("counts"), dict) else {}
    raw_incomplete = corr.get("incomplete") if isinstance(corr.get("incomplete"), dict) else {}
    raw_durations = corr.get("durations") if isinstance(corr.get("durations"), dict) else {}
    raw_worker = corr.get("radio_worker") if isinstance(corr.get("radio_worker"), dict) else {}
    raw_scheduler = corr.get("scheduler") if isinstance(corr.get("scheduler"), dict) else {}
    scheduler_present = isinstance(corr.get("scheduler"), dict)
    raw_overlap = corr.get("improvement_overlap") if isinstance(corr.get("improvement_overlap"), dict) else {}
    worker = {key: raw_worker.get(key) for key in RADIO_CORRELATION_WORKER_KEYS}
    counts = {key: strict_nonnegative(raw_counts, key) for key in RADIO_CORRELATION_COUNT_KEYS}
    incomplete = {key: strict_nonnegative(raw_incomplete, key) for key in RADIO_CORRELATION_INCOMPLETE_KEYS}
    overlap_keys = ("tracked_generations", "playback_started", "playback_completed", "queue_giveups", "gate_giveups")
    overlap = {key: strict_nonnegative(raw_overlap, key) for key in overlap_keys}
    durations = {}
    consistent = present
    for name in RADIO_CORRELATION_DURATION_KEYS:
        row = raw_durations.get(name)
        values = {
            key: strict_nonnegative(row, key)
            for key in ("count", "sum", "max")
        }
        durations[name] = values
        if any(value is None for value in values.values()):
            consistent = False
            continue
        if (
            values["count"] > RADIO_CORRELATION_MAX_GROUPS
            or values["max"] > RADIO_CORRELATION_MAX_STAGE_SEC
            or values["sum"] > values["count"] * RADIO_CORRELATION_MAX_STAGE_SEC
            or values["max"] > values["sum"]
            or (values["count"] == 0 and (values["sum"] != 0 or values["max"] != 0))
        ):
            consistent = False
    if tracked is None or invalid_ids is None or overflow is None or tracked > RADIO_CORRELATION_MAX_GROUPS:
        consistent = False
    if any(value is None or value > RADIO_CORRELATION_MAX_GROUPS for value in counts.values()):
        consistent = False
    if any(value is None or value > RADIO_CORRELATION_MAX_GROUPS for value in incomplete.values()):
        consistent = False
    if any(value is None or value > RADIO_CORRELATION_MAX_GROUPS for value in overlap.values()):
        consistent = False
    if any(not isinstance(value, bool) for value in worker.values()):
        consistent = False

    scheduler_valid = True
    raw_queue_counts = (raw_scheduler.get("queue_counts")
                        if isinstance(raw_scheduler.get("queue_counts"), dict) else {})
    last_run_age = raw_scheduler.get("last_run_age_sec")
    if (isinstance(last_run_age, bool) or not isinstance(last_run_age, int)
            or not -1 <= last_run_age <= RADIO_CORRELATION_SCHEDULER_MAX_AGE_SEC):
        scheduler_valid = False
        last_run_age = -1
    gate_mask = raw_scheduler.get("gate_mask")
    max_gate_mask = sum(RADIO_SCHEDULER_GATE_MASKS.values())
    if (isinstance(gate_mask, bool) or not isinstance(gate_mask, int)
            or not 0 <= gate_mask <= max_gate_mask):
        scheduler_valid = False
        gate_mask = 0
    queue_counts = {}
    for key in RADIO_CORRELATION_QUEUE_COUNT_KEYS:
        value = raw_queue_counts.get(key)
        if (isinstance(value, bool) or not isinstance(value, int)
                or not 0 <= value <= RADIO_CORRELATION_DEFERRED_SCAN_LIMIT):
            scheduler_valid = False
            value = 0
        queue_counts[key] = value
    scan_state = raw_scheduler.get("queue_scan_state")
    if scan_state not in RADIO_CORRELATION_QUEUE_SCAN_STATES:
        scheduler_valid = False
        scan_state = "ok"
    playback_mask = raw_scheduler.get("playback_blocker_mask", 0)
    max_playback_mask = sum(RADIO_PLAYBACK_BLOCKER_MASKS.values())
    if (isinstance(playback_mask, bool) or not isinstance(playback_mask, int)
            or not 0 <= playback_mask <= max_playback_mask):
        scheduler_valid = False
        playback_mask = 0
    scheduler = {
        "last_run_age_sec": last_run_age,
        "queue_counts": queue_counts,
        "queue_scan_state": scan_state,
        "gate_mask": gate_mask,
        "playback_blocker_mask": playback_mask,
    }
    if scheduler_present and not scheduler_valid:
        consistent = False

    basis = raw_overlap.get("basis")
    if basis not in ("none", "current", "last"):
        consistent = False
        basis = "none"

    zero_counts = {key: 0 for key in RADIO_CORRELATION_COUNT_KEYS}
    zero_incomplete = {key: 0 for key in RADIO_CORRELATION_INCOMPLETE_KEYS}
    zero_overlap = {key: 0 for key in overlap_keys}
    zero_worker = {key: False for key in RADIO_CORRELATION_WORKER_KEYS}
    zero_scheduler = {
        "last_run_age_sec": -1,
        "queue_counts": {key: 0 for key in RADIO_CORRELATION_QUEUE_COUNT_KEYS},
        "queue_scan_state": "ok",
        "gate_mask": 0,
        "playback_blocker_mask": 0,
    }
    zero_durations = {
        name: {"count": 0, "sum": 0, "max": 0}
        for name in RADIO_CORRELATION_DURATION_KEYS
    }
    if not present:
        consistent = True
        worker = zero_worker
        basis = "none"
    if not consistent:
        tracked = invalid_ids = overflow = 0
        counts = zero_counts
        incomplete = zero_incomplete
        overlap = zero_overlap
        worker = zero_worker
        scheduler = zero_scheduler
        durations = zero_durations
        basis = "none"
    else:
        counts = {key: value or 0 for key, value in counts.items()}
        incomplete = {key: value or 0 for key, value in incomplete.items()}
        overlap = {key: value or 0 for key, value in overlap.items()}
        durations = {
            name: {key: value or 0 for key, value in row.items()}
            for name, row in durations.items()
        }
    return {
        "present": int(present),
        "consistent": int(consistent),
        "tracked_generations": tracked or 0,
        "invalid_generation_ids": invalid_ids or 0,
        "id_overflow": overflow or 0,
        "counts": counts,
        "incomplete": incomplete,
        "durations": durations,
        "worker": worker,
        "scheduler": scheduler,
        "scheduler_present": int(scheduler_present),
        "overlap": overlap,
        "basis": basis,
    }


def render(data):
    severity, summary = summarize(data)
    invalid_output_counts = invalid_output_component_metrics(data)
    summary += "," + ",".join(
        f"ai_recent_invalid_output_component_{component}={invalid_output_counts[component]}"
        for component in COMPONENTS
    )
    ai = data.get("ai") if isinstance(data, dict) else None
    summary = f"{summary},ai_rate_limit_pressure={rate_limit_pressure(ai)}"
    summary += "," + ",".join(
        f"ai_{name}={_integer(ai or {}, name)}" for name in CHAIN_SUMMARY_KEYS
    )
    budget_total, budget_counts, budget_consistent = budget_exhausted_metrics(data)
    summary += f",ai_budget_exhausted_15m={budget_total}"
    summary += f",ai_budget_exhausted_attribution_consistent={int(budget_consistent)}"
    summary += "," + ",".join(
        f"ai_budget_exhausted_component_{component}={budget_counts[component]}"
        for component in COMPONENTS
    )
    (
        detail_sampled,
        detail_malformed,
        detail_missing,
        detail_rows,
        detail_consistent,
        detail_coverage_exact,
    ) = budget_exhausted_detail_metrics(data)
    summary += f",ai_budget_exhausted_detail_sampled={detail_sampled}"
    summary += f",ai_budget_exhausted_detail_malformed={detail_malformed}"
    summary += f",ai_budget_exhausted_detail_missing={detail_missing}"
    summary += f",ai_budget_exhausted_detail_attribution_consistent={int(detail_consistent)}"
    summary += f",ai_budget_exhausted_detail_coverage_exact={int(detail_coverage_exact)}"
    for component in BUDGET_EXHAUSTED_DETAIL_COMPONENTS:
        row = detail_rows[component]
        summary += f",ai_budget_exhausted_detail_{component}_sampled={row['sampled']}"
        summary += f",ai_budget_exhausted_detail_{component}_exec_sum={row['exec_sum']}"
        summary += f",ai_budget_exhausted_detail_{component}_skip_sum={row['skip_sum']}"
        summary += (
            f",ai_budget_exhausted_detail_{component}_last_budget_min_sec="
            f"{row['last_budget_min_sec']}"
        )
        summary += (
            f",ai_budget_exhausted_detail_{component}_last_budget_max_sec="
            f"{row['last_budget_max_sec']}"
        )
    (
        acquired_sampled,
        acquired_malformed,
        acquired_missing,
        acquired_wait_sum,
        acquired_wait_max,
        acquired_lanes,
        acquired_consistent,
    ) = queue_acquired_detail_metrics(data)
    summary += f",ai_queue_acquired_detail_sampled={acquired_sampled}"
    summary += f",ai_queue_acquired_detail_malformed={acquired_malformed}"
    summary += f",ai_queue_acquired_detail_missing={acquired_missing}"
    summary += f",ai_queue_acquired_detail_wait_sum_sec={acquired_wait_sum}"
    summary += f",ai_queue_acquired_detail_wait_max_sec={acquired_wait_max}"
    summary += f",ai_queue_acquired_detail_attribution_consistent={int(acquired_consistent)}"
    summary += "," + ",".join(
        f"ai_queue_acquired_lane_{lane}={acquired_lanes[lane]}"
        for lane in QUEUE_ACQUIRED_LANES
    )
    radio_corr = radio_generation_correlation_metrics(data)
    summary += f",ai_radio_corr_present={radio_corr['present']}"
    summary += f",ai_radio_corr_consistent={radio_corr['consistent']}"
    summary += f",ai_radio_corr_tracked_generations={radio_corr['tracked_generations']}"
    summary += f",ai_radio_corr_invalid_generation_ids={radio_corr['invalid_generation_ids']}"
    summary += f",ai_radio_corr_id_overflow={radio_corr['id_overflow']}"
    for key in RADIO_CORRELATION_COUNT_KEYS:
        summary += f",ai_radio_corr_count_{key}={radio_corr['counts'][key]}"
    for key in RADIO_CORRELATION_INCOMPLETE_KEYS:
        summary += f",ai_radio_corr_incomplete_{key}={radio_corr['incomplete'][key]}"
    for key in RADIO_CORRELATION_DURATION_KEYS:
        row = radio_corr["durations"][key]
        summary += f",ai_radio_corr_duration_{key}_count={row['count']}"
        summary += f",ai_radio_corr_duration_{key}_sum={row['sum']}"
        summary += f",ai_radio_corr_duration_{key}_max={row['max']}"
    for key in RADIO_CORRELATION_WORKER_KEYS:
        summary += f",ai_radio_corr_radio_worker_{key}={int(radio_corr['worker'][key])}"
    summary += f",ai_radio_corr_scheduler_present={radio_corr['scheduler_present']}"
    scheduler = radio_corr["scheduler"]
    summary += f",ai_radio_corr_scheduler_last_run_age_sec={scheduler['last_run_age_sec']}"
    summary += f",ai_radio_corr_scheduler_gate_mask={scheduler['gate_mask']}"
    for key in RADIO_CORRELATION_QUEUE_COUNT_KEYS:
        summary += f",ai_radio_corr_scheduler_deferred_queue_{key}={scheduler['queue_counts'][key]}"
    summary += (
        f",ai_radio_corr_scheduler_deferred_queue_scan_capped="
        f"{int(scheduler['queue_scan_state'] == 'capped')}"
    )
    summary += (
        f",ai_radio_corr_scheduler_deferred_queue_scan_error="
        f"{int(scheduler['queue_scan_state'] == 'error')}"
    )
    for key, bit in RADIO_SCHEDULER_GATE_MASKS.items():
        summary += f",ai_radio_corr_scheduler_{key}={int(bool(scheduler['gate_mask'] & bit))}"
    summary += f",ai_radio_corr_scheduler_playback_blocker_mask={scheduler['playback_blocker_mask']}"
    for key, bit in RADIO_PLAYBACK_BLOCKER_MASKS.items():
        summary += (
            f",ai_radio_corr_scheduler_playback_{key}="
            f"{int(bool(scheduler['playback_blocker_mask'] & bit))}"
        )
    for key, value in radio_corr["overlap"].items():
        summary += f",ai_radio_corr_improvement_overlap_{key}={value}"
    for basis in ("none", "current", "last"):
        summary += f",ai_radio_corr_improvement_basis_{basis}={int(radio_corr['basis'] == basis)}"
    summary += "," + ",".join(_improvement_metrics(data))
    summary += f",corner_paper_improve_stale={_paper_improve_stale(data)}"
    counts, consistent, exact = attribute_queue_giveups(data)
    extra = [
        # Keep the historical names for dashboards while adding explicit
        # caller-prefixed aliases so they cannot be mistaken for holder data.
        f"ai_queue_giveup_attribution_consistent={int(consistent)}",
        f"ai_queue_giveup_attribution_exact={int(exact)}",
        f"ai_queue_giveup_caller_attribution_consistent={int(consistent)}",
        f"ai_queue_giveup_caller_attribution_exact={int(exact)}",
    ]
    extra.extend(
        f"ai_queue_giveup_component_{component}={counts[component]}"
        for component in ATTRIBUTION_COMPONENTS
    )
    (
        holder_counts,
        detail_sampled,
        detail_malformed,
        holder_wait_max,
        holder_consistent,
        holder_exact,
    ) = attribute_queue_giveup_holders(data)
    extra.extend(
        [
            f"ai_queue_giveup_holder_detail_sampled={detail_sampled}",
            f"ai_queue_giveup_holder_detail_malformed={detail_malformed}",
            f"ai_queue_giveup_holder_wait_max_sec={holder_wait_max}",
            f"ai_queue_giveup_holder_attribution_consistent={int(holder_consistent)}",
            f"ai_queue_giveup_holder_coverage_exact={int(holder_exact)}",
        ]
    )
    extra.extend(
        f"ai_queue_giveup_holder_{holder}={holder_counts[holder]}"
        for holder in QUEUE_GIVEUP_HOLDERS
    )
    return severity, summary + "," + ",".join(extra)


def main(argv):
    if len(argv) != 2:
        print("usage: summarize_runtime_queue_attribution.py <runtime-diagnostics.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        wrapper = json.load(handle)
    if wrapper.get("status") != "diagnosed" or not isinstance(wrapper.get("diagnostics"), dict):
        raise SystemExit("invalid diagnostics envelope")
    try:
        severity, summary = render(wrapper["diagnostics"])
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"severity={severity}")
    print(f"summary={summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
