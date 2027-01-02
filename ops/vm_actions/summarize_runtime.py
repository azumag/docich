#!/usr/bin/env python3
"""Render the public runtime-health summary from sanitized VM diagnostics.

The diagnostics payload is already bounded and redacted on the VM. This helper
runs on the GitHub Actions runner and deliberately emits only counts, booleans,
and fixed category names. It never emits provider/model identifiers, paths,
prompt text, dynamic component labels, or error previews.
"""
from collections import Counter
import json
import re
import sys

CAUSES = (
    "rate_limit",
    "timeout",
    "auth_policy",
    "provider_server",
    "model_unavailable",
    "invalid_output",
    "other",
)

COMPONENTS = (
    "radio_prepass",
    "radio_main",
    "news_spam_check",
    "comment",
    "improvement",
    "other",
)

TIMEOUT_BUCKETS = (
    "exact_20s",
    "other_known",
    "unknown",
)

TIMEOUT_ORIGINS = (
    "local_budget",
    "upstream_or_cli",
    "unknown",
)

BACKEND_FAMILIES = (
    "local",
    "codex",
    "opencode",
    "vercel",
    "amd",
    "other",
)

# Fixed structural validator outcomes emitted by the native Direct HTTP chain.
# They explain *why* a candidate was rejected without carrying any candidate
# text.  ``unspecified`` is the legacy shell validator path, whose validator
# only returned a boolean to ai_stats.
VALIDATOR_DETAIL_BUCKETS = (
    "empty_candidate",
    "provider_error_text",
    "japanese_guard_empty",
    "clean_empty",
    "invalid_comment_talk",
    "semantic_quality_rejected",
    "radio_guard_empty",
    "radio_provider_error_text",
    "radio_parse_failed",
    "radio_parse_missing_onair_marker",
    "radio_parse_missing_summary_marker",
    "radio_body_provider_error_text",
    "radio_invalid_talk",
    "timeout",
    "spawn_error",
    "error",
    "rejected",
    "exception",
    "unspecified",
    "other",
)

STALE_LOCK_LANES = (
    "radio",
    "comment",
    "corner",
    "improve",
    "local",
    "other",
)

# Named lanes that keep their own bucket in ``_stale_lock_counts``; every
# other stale lane collapses into "other". Derived from STALE_LOCK_LANES so
# the output lanes and the allowlist cannot drift apart.
STALE_LOCK_NAMED_LANES = frozenset(STALE_LOCK_LANES) - {"other"}

STALE_LOCK_OWNER_STATES = (
    "alive",
    "dead",
    "unknown",
)

# Keep in sync with ``collect_diagnostics.SEVERITY_TRIGGERS`` (#3658). Each
# fixed name is projected as ``severity_trigger_<name>=0/1`` so a WARN runtime
# health alert names the branch that fired even when the public actionable
# counters all read zero. Unknown keys in the payload are ignored; missing
# keys emit 0.
SEVERITY_TRIGGERS = (
    "hanjuku_resume_detached_claim",
    "retro_corner_recovery_required",
    "corner_rotation_recovery_required",
    "corner_rotation_overdue",
    "game_switch_in_flight_expired",
    "corner_bgm_split_brain",
    "required_worker_stale",
    "required_worker_down",
    "paused_workers_actionable",
    "unregistered_workers_actionable",
    "worker_duplicates",
    "worker_zombies",
    "stale_locks",
    "ai_all_failed",
    "ai_queue_giveups",
    "improvement_stale",
    "improvement_retry_pending",
    "improvement_persist_fail",
    "improvement_persist_stale",
    "improvement_persist_unreadable",
    "improvement_persist_failure",
    "improvement_persist_clone_disappeared",
    "opencode_retention_attempt_unreadable",
    "opencode_retention_attempt_stale",
    "opencode_retention_attempt_unhealthy_status",
    "opencode_retention_timer_inactive",
    "stream_profile_drift",
    "stream_profile_comparison_unavailable",
    "ops_brief_projection_drift",
    "ops_brief_projection_unknown",
    "market_paper_stocks_unhealthy",
    "market_paper_fx_unhealthy",
    "severity_unattributed",
)

ACTIVE_CORNER_STATUSES = frozenset({"starting", "active", "restoring"})
ACTIVE_PAPER_IMPROVE_STATUSES = frozenset({"queued", "running"})
# Keep in sync with the intermediate ``observed_outcome`` values assigned by
# collect_diagnostics._stream_title_log_observation.
TITLE_DAY_INTERMEDIATE_OUTCOMES = frozenset({
    "credential_selected", "channel_read", "composed",
})
AB_AGE_CAP_SEC = 86400


def _integer(mapping, name):
    value = mapping.get(name, 0) if isinstance(mapping, dict) else 0
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def queue_giveups_15m(data):
    """15-minute queue-giveup count with the hard-kept AI fallback.

    ``queues`` is the authoritative live-lock section when it is present.  At
    the diagnostics hard ceiling that whole section can be omitted while the
    AI stub retains the tiny fixed counter that explains
    ``severity_trigger_ai_queue_giveups``; use that scalar only when the
    authoritative key is absent or malformed.
    """
    def valid_count(mapping, name):
        value = mapping.get(name) if isinstance(mapping, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
        return None

    queues = data.get("queues") if isinstance(data, dict) else None
    count = valid_count(queues, "queue_giveups_15m")
    if count is not None:
        return count
    ai = data.get("ai") if isinstance(data, dict) else None
    if not isinstance(ai, dict):
        return 0
    count = valid_count(ai, "queue_giveups_15m")
    if count is not None:
        return count
    count = valid_count(ai, "queue_giveups")
    return count if count is not None else 0


def _capped_age(mapping, name):
    """Non-negative age seconds capped at one day, plus the capped flag."""
    value = mapping.get(name) if isinstance(mapping, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0, 0
    return min(value, AB_AGE_CAP_SEC), int(value > AB_AGE_CAP_SEC)


def _ab_experiment(data):
    """Fixed A/B gate evidence, accepting the pre-duplication payload shape."""
    ab = data.get("ab_experiment") if isinstance(data, dict) else None
    if isinstance(ab, dict):
        return ab
    corners = data.get("corners") if isinstance(data, dict) else None
    ab = corners.get("ab") if isinstance(corners, dict) else None
    return ab if isinstance(ab, dict) else {}


def _nlist(mapping, name):
    value = mapping.get(name) if isinstance(mapping, dict) else None
    return len(value) if isinstance(value, list) else 0


def _worker_list_count(workers, severity_summary, list_name, categories_name):
    """Worker-list count with the hard-kept fixed-category fallback.

    The large ``workers`` section can be replaced by an output_omitted marker
    while ``worker_severity_summary`` survives. An explicit list remains
    authoritative; only its absence uses the category total.
    """
    value = workers.get(list_name) if isinstance(workers, dict) else None
    if isinstance(value, list):
        return len(value)
    categories = severity_summary.get(categories_name) if isinstance(severity_summary, dict) else None
    if not isinstance(categories, dict):
        return 0
    total = 0
    for count in categories.values():
        if isinstance(count, int) and not isinstance(count, bool) and count > 0:
            total += count
    return total


def _fixed_component_counts(mapping, name, total):
    """Return validated fixed-enum counts, failing closed on malformed input."""
    value = mapping.get(name) if isinstance(mapping, dict) else None
    if not isinstance(value, dict) or set(value) != set(COMPONENTS):
        return False, Counter()
    counts = Counter()
    for component in COMPONENTS:
        count = value.get(component)
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return False, Counter()
        counts[component] = count
    expected = mapping.get(total) if isinstance(mapping, dict) else None
    if (
        not isinstance(expected, int)
        or isinstance(expected, bool)
        or expected < 0
        or sum(counts.values()) != expected
    ):
        return False, Counter()
    return True, counts


def _fixed_count_map(value, allowed):
    """Validate a compact fixed-enum count map; omitted keys mean zero."""
    if not isinstance(value, dict) or not set(value).issubset(set(allowed)):
        return None
    counts = Counter()
    for key in allowed:
        count = value.get(key, 0)
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return None
        counts[key] = count
    return counts


def _fixed_recent_failure_summary(ai):
    """Read the collector's pre-budget fixed failure attribution fail-closed."""
    value = ai.get("recent_failure_summary") if isinstance(ai, dict) else None
    if not isinstance(value, dict) or value.get("schema") != 1:
        return None
    allowed_keys = {
        "schema", "sampled", "causes", "components",
        "rate_limit_backends", "rate_limit_backend_distinct_agents",
        "timeout_buckets", "timeout_exact_20s_origins",
        "timeout_exact_20s_backends", "timeout_components", "validator_details",
    }
    if not set(value).issubset(allowed_keys):
        return None
    sampled = value.get("sampled")
    if not isinstance(sampled, int) or isinstance(sampled, bool) or sampled < 0:
        return None
    causes = _fixed_count_map(value.get("causes", {}), CAUSES)
    components = _fixed_count_map(value.get("components", {}), COMPONENTS)
    backends = _fixed_count_map(value.get("rate_limit_backends", {}), BACKEND_FAMILIES)
    distinct_agents = _fixed_count_map(value.get("rate_limit_backend_distinct_agents", {}), BACKEND_FAMILIES)
    timeout_buckets = _fixed_count_map(value.get("timeout_buckets", {}), TIMEOUT_BUCKETS)
    timeout_origins = _fixed_count_map(value.get("timeout_exact_20s_origins", {}), TIMEOUT_ORIGINS)
    timeout_backends = _fixed_count_map(value.get("timeout_exact_20s_backends", {}), BACKEND_FAMILIES)
    validator_details = _fixed_count_map(value.get("validator_details", {}), VALIDATOR_DETAIL_BUCKETS)
    if None in (causes, components, backends, distinct_agents, timeout_buckets, timeout_origins, timeout_backends, validator_details):
        return None
    nested_value = value.get("timeout_components", {})
    if not isinstance(nested_value, dict) or not set(nested_value).issubset(set(TIMEOUT_BUCKETS)):
        return None
    timeout_components = {}
    for bucket in TIMEOUT_BUCKETS:
        counts = _fixed_count_map(nested_value.get(bucket, {}), COMPONENTS)
        if counts is None:
            return None
        timeout_components[bucket] = counts
    if sum(causes.values()) != sampled or sum(components.values()) != sampled:
        return None
    if sum(timeout_buckets.values()) != causes["timeout"]:
        return None
    if sum(backends.values()) != causes["rate_limit"]:
        return None
    if sum(timeout_origins.values()) != timeout_buckets["exact_20s"]:
        return None
    if sum(timeout_backends.values()) != timeout_buckets["exact_20s"]:
        return None
    if sum(validator_details.values()) > causes["invalid_output"]:
        return None
    for family in BACKEND_FAMILIES:
        if distinct_agents[family] > backends[family]:
            return None
    for bucket in TIMEOUT_BUCKETS:
        if sum(timeout_components[bucket].values()) != timeout_buckets[bucket]:
            return None
    return {
        "sampled": sampled,
        "causes": causes,
        "components": components,
        "backends": backends,
        "distinct_agents": distinct_agents,
        "timeout_buckets": timeout_buckets,
        "timeout_origins": timeout_origins,
        "timeout_backends": timeout_backends,
        "timeout_components": timeout_components,
        "validator_details": validator_details,
    }


def _fixed_status_is(mapping, allowed):
    """Return a boolean for an allowlisted lifecycle state without echoing it."""
    if not isinstance(mapping, dict):
        return False
    value = mapping.get("status")
    return isinstance(value, str) and value in allowed


def _game_switch_busy(corners):
    """Expose only whether the switch is outside its stable ready phase."""
    if not isinstance(corners, dict):
        return False
    switch = corners.get("game_switch")
    if not isinstance(switch, dict) or switch.get("readable") is not True:
        return False
    phase = switch.get("phase")
    return isinstance(phase, str) and phase not in {"", "ready"}


def _stale_lock_counts(queues):
    """Collapse private/dynamic AI lock lanes into fixed public buckets."""
    counts = Counter()
    lanes = queues.get("lanes") if isinstance(queues, dict) else None
    if not isinstance(lanes, dict):
        return counts
    for name, state in lanes.items():
        if not isinstance(name, str) or not isinstance(state, dict):
            continue
        if state.get("stale_suspected") is not True:
            continue
        normalized = name.strip().lower()
        bucket = normalized if normalized in STALE_LOCK_NAMED_LANES else "other"
        counts[bucket] += 1
    return counts


def _stale_lock_owner_counts(queues):
    """Count stale locks by owner liveness without exposing owner identity."""
    counts = Counter()
    lanes = queues.get("lanes") if isinstance(queues, dict) else None
    if not isinstance(lanes, dict):
        return counts
    for state in lanes.values():
        if not isinstance(state, dict) or state.get("stale_suspected") is not True:
            continue
        if state.get("owner_alive") is True:
            counts["alive"] += 1
        elif type(state.get("owner_pid")) is int:
            counts["dead"] += 1
        else:
            counts["unknown"] += 1
    return counts


def _failure_cause(event):
    """Map one already-redacted recent failure event to a fixed enum."""
    if not isinstance(event, dict) or event.get("event") != "fail":
        return None
    rc = str(event.get("rc") or "").lower()
    preview = str(event.get("error_preview") or "").lower()
    text = f"{rc} {preview}"

    if rc == "79" or re.search(r"\b429\b|rate[ _-]?limit|quota", text):
        return "rate_limit"
    # Native validator detail is a fixed structural rejection even when its
    # enum name contains a transport-like word such as ``validator_timeout``.
    # Preserve the outer validator_failed classification instead of folding it
    # into the provider-timeout cause.
    if re.search(r"(?<![a-z0-9_])validator_[a-z0-9_]+(?![a-z0-9_])", preview):
        return "invalid_output"
    if re.search(r"timed? out|timeout|deadline exceeded", text):
        return "timeout"
    if re.search(r"\b401\b|\b403\b|unauthori[sz]ed|forbidden|permission denied|restricted.?model", text):
        return "auth_policy"
    if re.search(r"\b50[0-4]\b|server error|internal server|bad gateway|service unavailable|gateway timeout", text):
        return "provider_server"
    if re.search(r"\b404\b|model not found|unknown model|model unavailable|model is not available", text):
        return "model_unavailable"
    if re.search(r"validation|validator|empty output|output empty|too short|provider error text|invalid output", text):
        return "invalid_output"
    return "other"


def _validator_detail_bucket(event):
    """Return the fixed validator-rejection bucket, or None outside validators."""
    if _failure_cause(event) != "invalid_output" or not isinstance(event, dict):
        return None
    preview = str(event.get("error_preview") or "").lower()
    for bucket in VALIDATOR_DETAIL_BUCKETS:
        if bucket in {"unspecified", "other"}:
            continue
        if re.search(rf"(?<![a-z0-9_])validator_{re.escape(bucket)}(?![a-z0-9_])", preview):
            return bucket
    if re.search(r"invalid output rejected by validator", preview):
        return "unspecified"
    if re.search(r"validation|validator", preview):
        return "other"
    return None


def _timeout_bucket(event):
    """Classify timeout duration without publishing arbitrary numeric values."""
    if not isinstance(event, dict) or event.get("event") != "fail":
        return None
    preview = str(event.get("error_preview") or "").lower()
    match = re.search(r"(?:timeout|timed? out)\s+(?:after\s+)?(\d{1,4})\s*(?:s|sec(?:ond)?s?)\b", preview)
    if not match:
        return "unknown"
    try:
        seconds = int(match.group(1))
    except (TypeError, ValueError):
        return "unknown"
    return "exact_20s" if seconds == 20 else "other_known"


def _timeout_origin(event):
    """Distinguish our local timeout budget from timeout text reported upstream.

    Soren's local timeout wrappers store a canonical ``timeout after Ns`` error
    preview. Provider/CLI failures retain their own bounded prefix/text instead.
    Publish only this fixed origin enum so the production alert can tell whether
    a 20-second signature came from our configured process budget without
    exposing provider/model identifiers or the preview itself.
    """
    if not isinstance(event, dict) or event.get("event") != "fail":
        return None
    preview = str(event.get("error_preview") or "").strip().lower()
    if re.match(r"^timeout\s+after\s+\d{1,4}\s*(?:s|sec(?:ond)?s?)\b", preview):
        return "local_budget"
    if preview and re.search(r"timed? out|timeout|deadline exceeded", preview):
        return "upstream_or_cli"
    return "unknown"


def _backend_family(event):
    """Collapse the private provider field to a fixed non-model backend family."""
    if not isinstance(event, dict):
        return "other"
    provider = str(event.get("provider") or "").strip().lower()
    if provider == "local":
        return "local"
    if provider == "codex":
        return "codex"
    if provider in {"opencode", "opencode-go"}:
        return "opencode"
    if provider == "vercel":
        return "vercel"
    if provider == "amd":
        return "amd"
    return "other"


def _component_bucket(event):
    """Collapse a private/dynamic component label into a small fixed enum."""
    if not isinstance(event, dict):
        return "other"
    label = str(event.get("component") or "").lower()
    if label.startswith("news:spam_check"):
        return "news_spam_check"
    if label.startswith(("radio", "news", "jiji", "celebration", "corner")):
        if "prepass" in label:
            return "radio_prepass"
        return "radio_main"
    if label.startswith("comment"):
        return "comment"
    if label.startswith(("improve", "improvement", "eloop")):
        return "improvement"
    return "other"


def summarize(data):
    if not isinstance(data, dict):
        raise ValueError("diagnostics must be an object")
    severity = data.get("status")
    if severity not in {"ok", "warn", "critical"}:
        raise ValueError("invalid diagnostics severity")
    # A detached resume claim is an actionable operational condition (#2870):
    # promote an otherwise-ok payload to warn so the runtime health alert fires.
    hanjuku_resume = data.get("hanjuku_resume")
    detached_claim_promoted = False
    if (isinstance(hanjuku_resume, dict)
            and hanjuku_resume.get("status") == "detached_claim"
            and severity == "ok"):
        severity = "warn"
        detached_claim_promoted = True

    workers = data.get("workers") or {}
    worker_severity_summary = data.get("worker_severity_summary") or {}
    queues = data.get("queues") or {}
    ai = data.get("ai") or {}
    improvement = data.get("improvement") or {}
    corners = data.get("corners") or {}
    storage_artifacts = data.get("storage_artifacts") or {}
    bundle_storage = data.get("bundle_storage") or {}

    recent = ai.get("recent_events")
    cause_counts = Counter()
    rate_limit_backend_counts = Counter()
    rate_limit_backend_agents = {family: set() for family in BACKEND_FAMILIES}
    fixed_distinct_agent_counts = None
    timeout_counts = Counter()
    exact_20s_origin_counts = Counter()
    exact_20s_backend_counts = Counter()
    timeout_component_counts = Counter()
    fail_component_counts = Counter()
    validator_detail_counts = Counter()
    queue_giveup_component_counts = Counter()
    all_failed_component_counts = Counter()
    stale_lock_counts = _stale_lock_counts(queues)
    stale_lock_owner_counts = _stale_lock_owner_counts(queues)
    if isinstance(recent, list):
        for event in recent:
            cause = _failure_cause(event)
            if cause is not None:
                cause_counts[cause] += 1
                component = _component_bucket(event)
                fail_component_counts[component] += 1
                if cause == "rate_limit":
                    family = _backend_family(event)
                    rate_limit_backend_counts[family] += 1
                    if isinstance(event, dict):
                        provider = str(event.get("provider") or "").strip().lower()
                        model = str(event.get("model") or "").strip().lower()
                        if provider or model:
                            rate_limit_backend_agents[family].add((provider, model))
                if cause == "invalid_output":
                    detail_bucket = _validator_detail_bucket(event)
                    if detail_bucket is not None:
                        validator_detail_counts[detail_bucket] += 1
                if cause == "timeout":
                    bucket = _timeout_bucket(event)
                    timeout_counts[bucket] += 1
                    timeout_component_counts[(bucket, component)] += 1
                    if bucket == "exact_20s":
                        exact_20s_origin_counts[_timeout_origin(event)] += 1
                        exact_20s_backend_counts[_backend_family(event)] += 1
            if isinstance(event, dict) and event.get("event") == "queue_giveup":
                queue_giveup_component_counts[_component_bucket(event)] += 1
            if isinstance(event, dict) and event.get("event") == "all_failed":
                all_failed_component_counts[_component_bucket(event)] += 1

    sampled_queue_giveups = sum(queue_giveup_component_counts.values())
    sampled_all_failed = sum(all_failed_component_counts.values())
    all_failed_attribution_consistent, full_all_failed_component_counts = _fixed_component_counts(
        ai, "all_failed_components", "all_failed_15m"
    )
    recent_events_omitted = isinstance(ai, dict) and ai.get("recent_events_omitted") is True
    if recent_events_omitted:
        fixed_recent = _fixed_recent_failure_summary(ai)
        if fixed_recent is not None:
            cause_counts.update(fixed_recent["causes"])
            fail_component_counts.update(fixed_recent["components"])
            rate_limit_backend_counts.update(fixed_recent["backends"])
            timeout_counts.update(fixed_recent["timeout_buckets"])
            exact_20s_origin_counts.update(fixed_recent["timeout_origins"])
            exact_20s_backend_counts.update(fixed_recent["timeout_backends"])
            fixed_distinct_agent_counts = fixed_recent["distinct_agents"]
            validator_detail_counts.update(fixed_recent["validator_details"])
            for bucket in TIMEOUT_BUCKETS:
                for component in COMPONENTS:
                    timeout_component_counts[(bucket, component)] += fixed_recent["timeout_components"][bucket][component]
    sampled = sum(cause_counts.values())
    retro = corners.get("retro_corner") if isinstance(corners, dict) else None
    fifo = corners.get("game_switch_fifo") if isinstance(corners, dict) else None
    paper = corners.get("paper_corner") if isinstance(corners, dict) else None
    paper_manual = corners.get("paper_corner_manual") if isinstance(corners, dict) else None
    paper_improve = corners.get("paper_improve") if isinstance(corners, dict) else None
    ab = _ab_experiment(data)
    ab_state_age, ab_state_age_capped = _capped_age(ab, "state_age_sec")
    ab_games_age, ab_games_age_capped = _capped_age(ab, "games_age_sec")
    improvement_pause_age, improvement_pause_age_capped = _capped_age(
        improvement, "daemon_pause_age_sec"
    )
    improvement_pause_owner = (
        improvement.get("daemon_pause_owner") if isinstance(improvement, dict) else None
    )
    improvement_pause_waiting = (
        improvement.get("daemon_pause_waiting_for") if isinstance(improvement, dict) else None
    )
    overlay_runtime = data.get("direct_overlay_runtime_implementation") or {}
    overlay_runtime_age, overlay_runtime_age_capped = _capped_age(overlay_runtime, "age_sec")
    overlay_runtime_status = overlay_runtime.get("status") if isinstance(overlay_runtime, dict) else None
    overlay_runtime_source = overlay_runtime.get("source") if isinstance(overlay_runtime, dict) else None
    title_day = data.get("stream_title_day") if isinstance(data.get("stream_title_day"), dict) else {}
    title_day_age, title_day_age_capped = _capped_age(title_day, "age_sec")
    title_day_record = title_day.get("status") or "unknown"
    title_day_outcome = title_day.get("outcome") or "unknown"
    title_day_record_observed = title_day_record in {"fresh", "stale"}
    title_day_record_other = not title_day_record_observed and title_day_record != "absent"
    radio_archive_raw = data.get("radio_archive") if isinstance(data.get("radio_archive"), dict) else {}
    radio_archive_present = (
        isinstance(radio_archive_raw.get("state"), dict)
        and isinstance(radio_archive_raw.get("timer"), dict)
    )
    radio_archive = radio_archive_raw if radio_archive_present else {}
    radio_state = radio_archive.get("state") if isinstance(radio_archive.get("state"), dict) else {}
    radio_timer = radio_archive.get("timer") if isinstance(radio_archive.get("timer"), dict) else {}
    radio_age, radio_age_capped = _capped_age(radio_state, "age_sec")
    radio_record = radio_state.get("record") or "unknown"
    radio_outcome = radio_state.get("outcome") or "unknown"
    old_unref_known = (
        isinstance(storage_artifacts, dict)
        and storage_artifacts.get("reference_scan_complete") is True
        and isinstance(storage_artifacts.get("old_unreferenced_count"), int)
        and not isinstance(storage_artifacts.get("old_unreferenced_count"), bool)
        and isinstance(storage_artifacts.get("old_unreferenced_bytes"), int)
        and not isinstance(storage_artifacts.get("old_unreferenced_bytes"), bool)
    )
    bundle_unref_known = (
        isinstance(bundle_storage, dict)
        and bundle_storage.get("scan_complete") is True
        and bundle_storage.get("reference_scan_complete") is True
        and isinstance(bundle_storage.get("unreferenced_count"), int)
        and not isinstance(bundle_storage.get("unreferenced_count"), bool)
        and isinstance(bundle_storage.get("unreferenced_bytes"), int)
        and not isinstance(bundle_storage.get("unreferenced_bytes"), bool)
    )
    unregistered_names = workers.get("unregistered")
    unregistered_total = _nlist(workers, 'unregistered')
    if not isinstance(unregistered_names, list):
        unregistered_total = max(
            unregistered_total,
            _integer(worker_severity_summary, 'unregistered_count'),
        )
    parts = [
        f"required_down={_worker_list_count(workers, worker_severity_summary, 'required_down', 'required_down_categories')}",
        f"required_stale={_worker_list_count(workers, worker_severity_summary, 'required_stale', 'required_stale_categories')}",
        f"paused={_nlist(workers, 'paused')}",
        f"duplicates={_nlist(workers, 'duplicates')}",
        f"zombies={_nlist(workers, 'zombies')}",
        f"stale_pid_files={_nlist(workers, 'stale_pid_files')}",
        f"unregistered={unregistered_total}",
        f"stale_locks={_integer(queues, 'stale_locks')}",
    ]
    parts.extend(f"stale_lock_{lane}={stale_lock_counts[lane]}" for lane in STALE_LOCK_LANES)
    parts.extend(
        f"stale_lock_owner_{state}={stale_lock_owner_counts[state]}"
        for state in STALE_LOCK_OWNER_STATES
    )
    parts.extend(
        [
            f"queue_giveups_15m={queue_giveups_15m(data)}",
            f"ai_attempts_15m={_integer(ai, 'attempts_15m')}",
            f"ai_successes_15m={_integer(ai, 'successes')}",
            f"ai_failures_15m={_integer(ai, 'failures_15m')}",
            f"ai_rate_limits_15m={_integer(ai, 'rate_limits_15m')}",
            f"ai_fallbacks_15m={_integer(ai, 'fallbacks_15m')}",
            f"ai_all_failed_15m={_integer(ai, 'all_failed_15m')}",
            f"ai_recent_fail_sampled={sampled}",
        ]
    )
    parts.extend(f"ai_recent_fail_{cause}={cause_counts[cause]}" for cause in CAUSES)
    parts.append(f"ai_recent_validator_detail_sampled={sum(validator_detail_counts.values())}")
    parts.extend(
        f"ai_recent_validator_detail_{bucket}={validator_detail_counts[bucket]}"
        for bucket in VALIDATOR_DETAIL_BUCKETS
    )
    parts.extend(
        f"ai_recent_rate_limit_backend_{family}={rate_limit_backend_counts[family]}"
        for family in BACKEND_FAMILIES
    )
    parts.extend(
        f"ai_recent_rate_limit_backend_{family}_distinct_agents={(fixed_distinct_agent_counts[family] if fixed_distinct_agent_counts is not None else len(rate_limit_backend_agents[family]))}"
        for family in BACKEND_FAMILIES
    )
    parts.extend(f"ai_recent_timeout_{bucket}={timeout_counts[bucket]}" for bucket in TIMEOUT_BUCKETS)
    parts.extend(
        f"ai_recent_timeout_exact_20s_origin_{origin}={exact_20s_origin_counts[origin]}"
        for origin in TIMEOUT_ORIGINS
    )
    parts.extend(
        f"ai_recent_timeout_exact_20s_backend_{family}={exact_20s_backend_counts[family]}"
        for family in BACKEND_FAMILIES
    )
    parts.extend(
        f"ai_recent_timeout_{bucket}_component_{component}={timeout_component_counts[(bucket, component)]}"
        for bucket in TIMEOUT_BUCKETS
        for component in COMPONENTS
    )
    parts.extend(f"ai_recent_fail_component_{component}={fail_component_counts[component]}" for component in COMPONENTS)
    parts.append(f"ai_recent_queue_giveup_sampled={sampled_queue_giveups}")
    parts.extend(
        f"ai_recent_queue_giveup_component_{component}={queue_giveup_component_counts[component]}"
        for component in COMPONENTS
    )
    parts.append(f"ai_recent_all_failed_sampled={sampled_all_failed}")
    parts.extend(
        f"ai_recent_all_failed_component_{component}={all_failed_component_counts[component]}"
        for component in COMPONENTS
    )
    parts.append(f"ai_recent_events_omitted={int(recent_events_omitted)}")
    parts.append(f"ai_all_failed_attribution_consistent={int(all_failed_attribution_consistent)}")
    parts.extend(
        f"ai_all_failed_component_{component}="
        f"{full_all_failed_component_counts[component] if all_failed_attribution_consistent else 0}"
        for component in COMPONENTS
    )
    parts.extend(
        [
            f"improvement_stale={int(improvement.get('stale') is True)}",
            f"retry_pending={int(improvement.get('retry_pending') is True)}",
            f"improvement_daemon_pause_present={int(improvement.get('daemon_pause_present') is True)}",
            f"improvement_daemon_pause_owner_operator={int(improvement_pause_owner == 'operator_owned')}",
            f"improvement_daemon_pause_owner_lifecycle={int(improvement_pause_owner == 'lifecycle_owned')}",
            f"improvement_daemon_pause_owner_unknown={int(improvement.get('daemon_pause_present') is True and improvement_pause_owner == 'unknown')}",
            f"improvement_daemon_pause_age_sec={improvement_pause_age}",
            f"improvement_daemon_pause_age_capped={improvement_pause_age_capped}",
            f"improvement_daemon_pause_waiting_lifecycle_handover={int(improvement_pause_waiting == 'lifecycle_handover')}",
            f"improvement_daemon_pause_waiting_fresh_launch={int(improvement_pause_waiting == 'fresh_launch')}",
            f"improvement_daemon_pause_waiting_expired={int(improvement_pause_waiting == 'expired_waiting')}",
            f"improvement_daemon_pause_waiting_orphaned={int(improvement_pause_waiting == 'orphaned_lifecycle_pause')}",
            f"improvement_daemon_pause_waiting_unknown={int(improvement.get('daemon_pause_present') is True and improvement_pause_waiting == 'unknown')}",
            f"direct_overlay_runtime_record_present={int(overlay_runtime_status in {'ok', 'invalid'})}",
            f"direct_overlay_runtime_record_ok={int(overlay_runtime_status == 'ok')}",
            f"direct_overlay_runtime_record_invalid={int(overlay_runtime_status == 'invalid')}",
            f"direct_overlay_runtime_source_docich={int(overlay_runtime_source == 'docich')}",
            f"direct_overlay_runtime_source_fallback={int(overlay_runtime_source == 'soren-fallback')}",
            f"direct_overlay_runtime_source_unknown={int(overlay_runtime_source == 'unknown')}",
            f"direct_overlay_runtime_age_sec={overlay_runtime_age}",
            f"direct_overlay_runtime_age_capped={overlay_runtime_age_capped}",
            f"stream_title_day_log_record_observed={int(title_day_record_observed)}",
            f"stream_title_day_log_record_absent={int(title_day_record == 'absent')}",
            f"stream_title_day_log_record_other={int(title_day_record_other)}",
            f"stream_title_day_log_outcome_unchanged={int(title_day_outcome == 'unchanged')}",
            f"stream_title_day_log_outcome_updated={int(title_day_outcome == 'twitch_updated')}",
            f"stream_title_day_log_outcome_failure={int(title_day_outcome == 'failure')}",
            f"stream_title_day_log_outcome_unknown={int(title_day_outcome == 'unknown')}",
            f"stream_title_day_log_outcome_intermediate={int(title_day_outcome in TITLE_DAY_INTERMEDIATE_OUTCOMES)}",
            f"stream_title_day_log_age_sec={title_day_age}",
            f"stream_title_day_log_age_capped={title_day_age_capped}",
            f"stream_title_day_system_timer_active={int(title_day.get('system_active') == 'active')}",
            f"stream_title_day_system_timer_enabled={int(title_day.get('system_enabled') == 'enabled')}",
            f"stream_title_day_user_timer_active={int(title_day.get('user_active') == 'active')}",
            f"stream_title_day_user_timer_enabled={int(title_day.get('user_enabled') == 'enabled')}",
            f"radio_archive_section_present={int(radio_archive_present)}",
            f"radio_archive_state_record_present={int(radio_record == 'present')}",
            f"radio_archive_state_record_absent={int(radio_record == 'absent')}",
            f"radio_archive_state_record_other={int(radio_record not in {'present', 'absent'})}",
            f"radio_archive_state_outcome_ok={int(radio_outcome == 'ok')}",
            f"radio_archive_state_outcome_unknown={int(radio_outcome == 'unknown')}",
            f"radio_archive_state_age_sec={radio_age}",
            f"radio_archive_state_age_capped={radio_age_capped}",
            f"radio_archive_system_timer_active={int(radio_timer.get('system_active') == 'active')}",
            f"radio_archive_system_timer_enabled={int(radio_timer.get('system_enabled') == 'enabled')}",
            f"radio_archive_user_timer_active={int(radio_timer.get('user_active') == 'active')}",
            f"radio_archive_user_timer_enabled={int(radio_timer.get('user_enabled') == 'enabled')}",
            f"corner_game_switch_busy={int(_game_switch_busy(corners))}",
            f"hanjuku_resume_detached_claim={int(isinstance(hanjuku_resume, dict) and hanjuku_resume.get('status') == 'detached_claim')}",
            f"game_switch_fifo_queued={_integer(fifo, 'queued_count')}",
            f"game_switch_fifo_malformed={_integer(fifo, 'malformed_count')}",
            f"game_switch_fifo_head_present={int(isinstance(fifo, dict) and isinstance(fifo.get('head'), dict))}",
            f"corner_retro_active={int(_fixed_status_is(retro, ACTIVE_CORNER_STATUSES))}",
            f"corner_retro_waiting={int(_fixed_status_is(retro, frozenset({'waiting'})))}",
            f"corner_retro_recovery_required={int(isinstance(retro, dict) and retro.get('recovery_required') is True)}",
            f"corner_paper_active={int(_fixed_status_is(paper, ACTIVE_CORNER_STATUSES))}",
            f"corner_paper_degraded={int(isinstance(paper, dict) and paper.get('degraded') is True)}",
            f"corner_paper_manual_active={int(_fixed_status_is(paper_manual, ACTIVE_CORNER_STATUSES))}",
            f"corner_paper_improve_running={int(_fixed_status_is(paper_improve, ACTIVE_PAPER_IMPROVE_STATUSES))}",
            f"corner_ab_candidate_pending={int(isinstance(ab, dict) and ab.get('candidate_pending') is True)}",
            f"corner_ab_state_present={int(ab.get('state_present') is True)}",
            f"corner_ab_state_readable={int(ab.get('state_readable') is True)}",
            f"corner_ab_state_age_sec={ab_state_age}",
            f"corner_ab_state_age_capped={ab_state_age_capped}",
            f"corner_ab_games_recorded={_integer(ab, 'games_recorded')}",
            f"corner_ab_games_present={int(ab.get('games_present') is True)}",
            f"corner_ab_games_age_sec={ab_games_age}",
            f"corner_ab_games_age_capped={ab_games_age_capped}",
            f"tmp_so_scan_complete={int(isinstance(storage_artifacts, dict) and storage_artifacts.get('scan_complete') is True)}",
            f"tmp_so_reference_scan_complete={int(isinstance(storage_artifacts, dict) and storage_artifacts.get('reference_scan_complete') is True)}",
            f"tmp_so_candidate_count={_integer(storage_artifacts, 'candidate_count')}",
            f"tmp_so_candidate_bytes={_integer(storage_artifacts, 'candidate_bytes')}",
            f"tmp_so_old_candidate_count={_integer(storage_artifacts, 'old_candidate_count')}",
            f"tmp_so_old_candidate_bytes={_integer(storage_artifacts, 'old_candidate_bytes')}",
            f"tmp_so_referenced_count={_integer(storage_artifacts, 'referenced_count')}",
            f"tmp_so_referenced_bytes={_integer(storage_artifacts, 'referenced_bytes')}",
            f"tmp_so_old_unreferenced_known={int(old_unref_known)}",
            f"tmp_so_old_unreferenced_count={_integer(storage_artifacts, 'old_unreferenced_count') if old_unref_known else 0}",
            f"tmp_so_old_unreferenced_bytes={_integer(storage_artifacts, 'old_unreferenced_bytes') if old_unref_known else 0}",
            f"tmp_so_foreign_owner_entries={_integer(storage_artifacts, 'foreign_owner_entries')}",
            f"tmp_so_hardlink_entries={_integer(storage_artifacts, 'hardlink_entries')}",
            f"bundle_scan_complete={int(isinstance(bundle_storage, dict) and bundle_storage.get('scan_complete') is True)}",
            f"bundle_reference_scan_complete={int(isinstance(bundle_storage, dict) and bundle_storage.get('reference_scan_complete') is True)}",
            f"bundle_count={_integer(bundle_storage, 'bundle_count')}",
            f"bundle_bytes={_integer(bundle_storage, 'bundle_bytes')}",
            f"bundle_older_7d_count={_integer(bundle_storage, 'older_7d_count')}",
            f"bundle_older_7d_bytes={_integer(bundle_storage, 'older_7d_bytes')}",
            f"bundle_older_30d_count={_integer(bundle_storage, 'older_30d_count')}",
            f"bundle_older_30d_bytes={_integer(bundle_storage, 'older_30d_bytes')}",
            f"bundle_referenced_count={_integer(bundle_storage, 'referenced_count')}",
            f"bundle_referenced_bytes={_integer(bundle_storage, 'referenced_bytes')}",
            f"bundle_current_ref_count={_integer(bundle_storage, 'current_ref_count')}",
            f"bundle_previous_ref_count={_integer(bundle_storage, 'previous_ref_count')}",
            f"bundle_preview_ref_count={_integer(bundle_storage, 'preview_ref_count')}",
            f"bundle_intent_ref_count={_integer(bundle_storage, 'intent_ref_count')}",
            f"bundle_pending_repair_ref_count={_integer(bundle_storage, 'pending_repair_ref_count')}",
            f"bundle_unreferenced_known={int(bundle_unref_known)}",
            f"bundle_unreferenced_count={_integer(bundle_storage, 'unreferenced_count') if bundle_unref_known else 0}",
            f"bundle_unreferenced_bytes={_integer(bundle_storage, 'unreferenced_bytes') if bundle_unref_known else 0}",
        ]
    )
    raw_triggers = data.get("severity_triggers")
    triggers = raw_triggers if isinstance(raw_triggers, dict) else {}
    projected_triggers = {
        name: triggers.get(name) is True
        for name in SEVERITY_TRIGGERS
    }
    if detached_claim_promoted:
        projected_triggers["hanjuku_resume_detached_claim"] = True
    if severity in {"warn", "critical"} and not any(projected_triggers.values()):
        projected_triggers["severity_unattributed"] = True
    parts.append(f"severity_triggers_reported={int(isinstance(raw_triggers, dict))}")
    parts.extend(
        f"severity_trigger_{name}={int(projected_triggers[name])}"
        for name in SEVERITY_TRIGGERS
    )
    return severity, ",".join(parts)


def main(argv):
    if len(argv) != 2:
        print("usage: summarize_runtime.py <runtime-diagnostics.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        wrapper = json.load(handle)
    if wrapper.get("status") != "diagnosed" or not isinstance(wrapper.get("diagnostics"), dict):
        raise SystemExit("invalid diagnostics envelope")
    try:
        severity, summary = summarize(wrapper["diagnostics"])
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"severity={severity}")
    print(f"summary={summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
