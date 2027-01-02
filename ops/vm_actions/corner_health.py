#!/usr/bin/env python3
"""File deduplicated Issues for abnormal corner exits and rotation wedges.

This module is the read-only companion of the corner rotation ledger. It
consumes the already-sanitized diagnostics envelope produced by the owner-only
gateway and keeps two fixed Issues in sync:

* ``[corner] 不正終了アラート`` -- a corner state still records ``failed``, or
  the rotation audit recorded a recent failure it had to release.
* ``[corner rotation] ローテーション異常アラート`` -- the rotation is latched,
  its wait is overdue, its timer is stopped, a released owner cannot be
  retired, a reservation has no owner, or the tick stopped updating.

The module never starts, stops, restarts or mutates a corner and never writes
the production state. Only fixed enums, bounded ids, ages, counts and the
bounded numeric board rows of one recent Soren deadline incident are
published; raw state bodies, exception text, paths, seeds and credentials are
never read out. An unavailable or unreadable diagnostics snapshot leaves both
Issues untouched (fail closed) so a broken probe cannot hide an open alert.

Exit codes: 0 synced or nothing to do, 2 diagnostics/query unavailable (state
untouched), 3 a bounded Issue mutation failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Callable, Sequence

ABNORMAL_TITLE = "[corner] 不正終了アラート"
ROTATION_TITLE = "[corner rotation] ローテーション異常アラート"
MONITOR_WORKFLOW = "vm-corner-monitor.yml"
DEFAULT_SERVER = "https://github.com"

EXIT_OK = 0
EXIT_UNAVAILABLE = 2
EXIT_PUBLISH_FAILED = 3
# Keep in sync with collect_diagnostics.HOST_METRICS_STREAM_RECENT_MAX: fifteen one-minute
# rows cover ordinary GitHub scheduler delay without making the monitor line
# unbounded.
STREAM_HISTORY_LIMIT = 15

Runner = Callable[[Sequence[str]], str]

# Fixed corner state files the collector projects under ``corners``. Keep in
# sync with collect_diagnostics.CORNER_STATE_FILES; unknown entries are never
# published from diagnostics.
CORNER_STATE_NAMES = (
    "retro_corner",
    "retro_corner_manual",
    "paper_corner",
    "paper_corner_manual",
    "nethack_corner",
    "nethack_corner_manual",
    "tsuitate_corner",
    "yoso_corner",
    "doushi_corner",
    "mystery_corner",
    "lawsim_corner",
    "soren91_corner",
    "soren91_corner_manual",
    "weather_corner",
    "new_corner",
    "trpg_corner",
)

# Positional schema used by the collector when the whole corners section is
# omitted at the diagnostics hard ceiling. The monitor must accept both this
# schema and the legacy object rows: a scheduler/deploy race can otherwise pair
# a new monitor with diagnostics produced by the previous production checkout.
CORNER_STATE_WIRE_SCHEMA = 2
CORNER_STATE_WIRE_FIELDS = (
    "present", "status", "game", "started_at", "completed_at",
    "recovery_required", "end_reason",
    "audio_delivery_status", "audio_delivery_reason", "audio_next_index",
    "start_failure_code", "switch_error_code", "settle_refused_reason",
)


def _decode_corner_state_wire(value):
    """Decode one schema-2 positional fallback row, or return ``None``."""
    if (not isinstance(value, list) or not value
            or len(value) > len(CORNER_STATE_WIRE_FIELDS)):
        return None
    row = dict(zip(CORNER_STATE_WIRE_FIELDS, value))
    # The producer emits a row only after proving the state file was readable.
    # Restoring that invariant here keeps the downstream fallback contract the
    # same as the legacy object rows without paying for the repeated key/value.
    row["readable"] = True
    return row

# Fixed latch taxonomy (docich.corner_rotation.ERROR_KINDS /
# collect_diagnostics.ROTATION_ERROR_KINDS). Unknown values project as
# ``unknown`` instead of free text.
ERROR_KINDS = frozenset({
    "adapter-state",
    "adapter-timestamp",
    "catalog-mismatch",
    "execution-error",
    "execution-unverified",
    "invalid-state",
    "unexpected",
})
FAILED_CORNER_RESOLUTIONS = frozenset({"released", "released-unverified", "recovery-required"})
FAILED_CORNER_REASONS = frozenset({
    "failed-corner-slot-released",
    "execution-or-state-unverified",
    "base-game-unrestored",
    "restore-recovery-exhausted",
    "terminal-owner-absent",
    "stale-owner-admin-released",
})
PENDING_PHASES = frozenset({"selected", "dispatched", "unknown"})
PENDING_OWNERS = frozenset({"absent", "none", "unknown", "trpg_corner", *CORNER_STATE_NAMES})
ROTATION_STATUSES = frozenset({"ready", "waiting", "running", "recovery_required"})
ROTATION_WAIT_REASONS = frozenset({
    "all-corners-cooling-down", "clock-gap-quarantine", "clock-regressed",
    "execution-pending", "manual-capture-profile-expired", "manual-clock-hold-cleared", "manual-execution-pending",
    "manual-request-needs-resume-or-recovery", "no-enabled-corner", "not-due",
    "other-corner-needs-finish-or-recovery", "prediction-handoff", "prediction-hold",
    "queued-manual-disabled-or-paused", "recovery-retry", "scheduled-manual-not-due",
    "selected-corner-cooling-down", "selected-corner-disabled-or-paused",
})
ROTATION_EXCLUDED_REASONS = frozenset({
    "disabled-or-paused", "manual-only", "adapter-unavailable", "released-owner-unretired",
})
CORNER_BUSY_STATUSES = frozenset({
    "waiting", "starting", "active", "restoring", "preparing", "recovery_required", "failed",
})
LAST_RESULT_STATUSES = frozenset({"completed", "interrupted", "expired", "unverified", "failed"})
TRPG_RUN_OUTCOMES = frozenset({"completed", "failed", "timeout", "aborted"})
TRPG_VOTE_SOURCES = frozenset({"twitch-poll", "chat"})
SOREN_GAME_STATES = frozenset({"MOVE", "DROP", "WAITING", "STOP", "GAMEOVER", "unknown"})
SOREN_BRIDGE_ANOMALIES = frozenset({"move_frozen_bridge_alive", "jev_board_absent_bridge_alive"})
SOREN_RESIDUAL_STATUSES = frozenset({
    "ok", "script_missing", "history_missing", "timeout", "exec_failed",
    "output_too_large", "invalid_output",
})
ENCODER_STATUSES = frozenset({"running", "stopped", "failed", "unknown"})
RELAY_EGRESS_STATUSES = frozenset({"ok", "user_missing", "proc_unavailable"})
STREAM_NOON_AUDIT_DECISIONS = frozenset({
    "skipped_bad_owner", "skipped_paused", "skipped_not_running",
    "skipped_bad_status", "no_action", "restart_required",
})
STREAM_NOON_AUDIT_OUTCOMES = frozenset({
    "restarted", "restart_failed", "restart_session_merged",
})
STREAM_NOON_AUDIT_PHASE_SOURCES = frozenset({"twitch", "local"})
HOST_METRICS_STATUSES = frozenset({"absent", "unreadable", "invalid", "stale", "ok"})
HOST_METRICS_UNIT_STATES = frozenset({
    "active", "inactive", "failed", "activating", "deactivating", "reloading", "unknown",
})
HOST_METRICS_SERVICE_RESULTS = frozenset({
    "success", "exit-code", "signal", "oom", "core-dump", "timeout", "start-limit-hit", "unknown",
})
HOST_METRICS_JOURNAL_SIGNATURES = frozenset({
    "oom", "timeout", "python_traceback", "sampler_refused", "exited",
    "finished", "starting", "other",
})
NEW_CORNER_PREPARE_STAGES = frozenset({
    "config", "theme", "material", "discovery", "primary", "draft", "record", "production", "validation", "storage",
})
NEW_CORNER_PREPARE_STATUSES = frozenset({
    "ok", "disabled", "invalid_config", "invalid_input", "material_unavailable",
    "input_limit", "timeout", "generation_failed", "invalid_output", "invalid_record",
    "draft_agents_missing", "record_contract_failed", "record_too_large",
    "record_store_failed", "unknown",
})
NEW_CORNER_PREPARE_REASONS = frozenset({
    "empty_output", "output_too_large", "no_json", "json_parse_error",
    "duplicate_key", "not_object", "missing_keys", "extra_keys",
    "wrong_type", "invalid_text", "unsafe_url", "invalid_items",
    "invalid_map_spec", "invalid_output",
    "discovery_timeout", "search_transport_failure", "search_rate_limited", "search_auth_failed", "search_empty",
    "candidates_rejected", "mixed_discovery_failure",
    "material_fetch_failure", "search_invalid_config",
    "collector_invalid_input", "collector_invalid_config",
    "collector_io_error", "collector_internal_error",
})
NEW_CORNER_PREPARE_SEARCH_BACKENDS = frozenset({"exa", "cloudflare", "wikipedia", "arxiv"})
NEW_CORNER_PREPARE_SEARCH_FALLBACK_REASONS = frozenset({"transport_failure", "search_rate_limited"})
TIMETABLE_SKIP_REASONS = frozenset({
    "not-eligible", "reserved-manual", "reused-after-freeze",
})

# A switch that failed before the corner became active settles as
# ``interrupted`` within about a minute, so the ``failed`` rule never sees it.
# Only corners whose manager records ``start_failure_code`` are listed.
START_FAILURE_CORNERS = frozenset({
    "retro_corner", "retro_corner_manual", "soren91_corner",
    "soren91_corner_manual", "nethack_corner", "nethack_corner_manual",
    "new_corner",
})
START_FAILURE_END_REASON = "switch-terminal-before-corner-active"
START_FAILURE_ABNORMAL_CODES = frozenset({
    "readiness_timeout", "start_failed", "agent_start_failed",
    "prepare_failed", "rollback_failed", "timeout",
})
# The outgoing game never reached its boundary: reported under its own label.
START_FAILURE_BOUNDARY_CODES = frozenset({"quiesce_failed"})
# Mirror of collect_diagnostics.SWITCH_ERROR_CODES (docich.game_switch ERROR_*).
# Codes outside the two alert sets above (source_fence_lost, busy, ...) are
# operator takeovers or contention and are deliberately silent.
SWITCH_ERROR_CODES = frozenset({
    "busy", "queued", "request_conflict", "invalid_game", "already_active",
    "no_active_game", "invalid_rotation", "prepare_failed", "quiesce_failed",
    "round_boundary_unsupported", "start_failed", "readiness_timeout",
    "agent_start_failed", "rollback_failed", "state_corrupt",
    "recovery_required", "probe_failed", "timeout", "internal",
    "source_fence_lost",
})

# Mirror of collect_diagnostics._TSUITATE_SWITCH_ERROR_CODES /
# _TSUITATE_SETTLE_REFUSALS. These are already fixed producer vocabularies;
# unknown or malformed values never leave the public monitor log.
TSUITATE_STATUSES = frozenset({
    "idle", "starting", "active", "restoring", "completed", "interrupted", "failed",
})
TSUITATE_SWITCH_ERROR_CODES = frozenset({
    "busy", "queued", "request_conflict", "invalid_game", "already_active",
    "no_active_game", "invalid_rotation", "prepare_failed", "quiesce_failed",
    "round_boundary_unsupported", "start_failed", "readiness_timeout",
    "agent_start_failed", "rollback_failed", "state_corrupt",
    "recovery_required", "probe_failed", "timeout", "internal",
    "source_fence_lost", "switch_failed", "control_unavailable",
    "control_not_configured", "invalid_beta_operation",
    "token_not_configured", "run_locked", "run_mismatch",
    "control_authentication_failed", "control_timeout", "terminal_unconfirmed",
    "recovery_not_available", "recovery_checkpoint_invalid",
    "terminal_result_unavailable", "terminal_storage_failure",
})
TSUITATE_SETTLE_REFUSALS = frozenset({
    "not-failed", "other-owner", "became-active", "canonical-unstable",
    "canonical-busy", "canonical-owns-view", "receipt-open",
})

WEATHER_END_REASONS = frozenset({
    "forecast-unavailable-before-start", "forecast-expires-before-start",
    "forecast-fetch-failed-before-start", "operator-stopped-before-start",
    "operator-moved-after-start", "operator-moved-during-weather",
    "operator-moved-before-restore", "switch-terminal-before-corner-active",
    "manual", "forecast-expired", "duration", "audio-completed", "audio-unavailable",
})
WEATHER_ABNORMAL_COMPLETED_END_REASONS = frozenset({
    "audio-unavailable", "forecast-expired",
})
WEATHER_ABNORMAL_INTERRUPTED_END_REASONS = frozenset({
    "forecast-fetch-failed-before-start", "forecast-unavailable-before-start",
    "forecast-expires-before-start",
})
WEATHER_AUDIO_DELIVERY_STATUSES = frozenset({
    "running", "stopping", "completed", "stopped", "failed",
})
WEATHER_AUDIO_STOP_REASONS = frozenset({
    "request-invalid", "audio-disabled", "forecast-expired", "runtime-transition",
    "operator-moved", "corner-ended", "resume-stop",
})
WEATHER_AUDIO_REJECTED_REASONS = frozenset({
    "expired", "runtime_mismatch", "queue_rejected", "player_rejected",
})
WEATHER_AUDIO_INTERRUPTED_REASONS = frozenset({
    "runtime_fence_lost", "worker_interrupted", "playback_interrupted",
})

# Detection thresholds. They are intentionally conservative: the monitor runs
# every ten minutes and a transient failure that the rotation settles in one
# tick must not page the owner.
FAILED_GRACE_SECONDS = 300.0
RECENT_RELEASED_FAILURE_SECONDS = 86400.0
FAILED_STATE_MAX_AGE_SECONDS = 7 * 86400.0
PENDING_UNOWNED_SECONDS = 900.0
MANUAL_PENDING_UNOWNED_SECONDS = 6 * 3600.0
STALE_TICK_SECONDS = 2 * 3600.0
TIMER_INACTIVE_GRACE_SECONDS = 600.0

_SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class GhError(RuntimeError):
    """A bounded ``gh`` invocation failed."""


class QueryError(RuntimeError):
    """An Issue lookup failed; no alert state may change."""


class PublishError(RuntimeError):
    """An Issue mutation failed."""


def _number(value):
    """Return a finite non-bool number, else ``None``."""
    if isinstance(value, bool) or type(value) not in (int, float):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _epoch(value):
    """Epoch seconds from a projected numeric or ISO-8601 timestamp.

    ``collect_diagnostics._bounded_time`` may pass through a bounded ISO string
    for producer timestamps. Only a parseable value is used; the original text
    is never published.
    """
    number = _number(value)
    if number is not None:
        return number
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def _age(seconds):
    """A non-negative whole-second age.

    The collector uses ``-1`` for an unknown age (for example
    ``pending_age_sec`` when the reservation timestamp is unreadable); that
    must stay unknown, not become a fresh zero-second age.
    """
    value = _number(seconds)
    if value is None or value < 0:
        return None
    return int(value)


def _fixed(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def _optional_fixed(value, allowed):
    if value is None:
        return "none"
    return value if isinstance(value, str) and value in allowed else "unknown"


def _safe_id(value):
    return value if isinstance(value, str) and _SAFE_ID.fullmatch(value) else None


def _rotation_excluded_summary(value, omitted=0):
    if not isinstance(value, dict):
        return "none"
    rows = []
    for corner, reason in sorted(value.items()):
        safe_corner = _safe_id(corner)
        if safe_corner is None:
            continue
        fixed_reason = (
            reason if isinstance(reason, str) and reason in ROTATION_EXCLUDED_REASONS else "unknown"
        )
        rows.append(f"{safe_corner}:{fixed_reason}")
    omitted_count = omitted if type(omitted) is int and omitted > 0 else 0
    if not rows:
        return f"+{omitted_count}" if omitted_count else "none"
    visible = rows[:8]
    summary = ",".join(visible)
    # ``omitted`` is supplied by diagnostics pressure compaction after it has
    # already clipped the map.  Count hidden rows relative to what is actually
    # rendered, not relative to a nominal eight rows: invalid ids can make the
    # renderable row count smaller than eight even when further rows were
    # compacted away.
    hidden = len(rows) - len(visible) + omitted_count
    if hidden:
        summary += f",+{hidden}"
    return summary


def _weather_audio_reason(value):
    if not isinstance(value, str):
        return None
    if value in WEATHER_AUDIO_STOP_REASONS:
        return value
    prefix, separator, reason = value.partition(":")
    if separator and prefix == "rejected" and reason in WEATHER_AUDIO_REJECTED_REASONS:
        return value
    if separator and prefix == "interrupted" and reason in WEATHER_AUDIO_INTERRUPTED_REASONS:
        return value
    return "unknown"


def _weather_details(entry):
    """Carry only fixed weather fields useful for triage into an alert row."""
    end_reason = entry.get("end_reason")
    audio_status = entry.get("audio_delivery_status")
    audio_reason = entry.get("audio_delivery_reason")
    audio_next_index = entry.get("audio_next_index")
    return {
        "end_reason": end_reason if isinstance(end_reason, str) and end_reason in WEATHER_END_REASONS else None,
        "audio_delivery_status": (
            audio_status if isinstance(audio_status, str)
            and audio_status in WEATHER_AUDIO_DELIVERY_STATUSES
            else "unknown" if isinstance(audio_status, str) else None
        ),
        "audio_delivery_reason": _weather_audio_reason(audio_reason),
        "audio_next_index": (
            audio_next_index if type(audio_next_index) is int and 0 <= audio_next_index <= 13 else None
        ),
    }


def _bool(value):
    return value if isinstance(value, bool) else None


def _yes_no(value):
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "unknown"


def _bounded_int(value, maximum):
    return value if type(value) is int and 0 <= value <= maximum else -1


def _prepare_fixed_list(value, allowed):
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, str) and item in allowed and item not in result:
            result.append(item)
    return result[:3]


def _kenbun_pause_summary(value):
    """Compact fixed pause state for nested kenbun topics.

    The collector already binds the topic names to the reviewed production
    catalog row.  Re-validate the shape here because this line is public
    operational evidence; filesystem names or free text must never pass
    through even if diagnostics are corrupt.
    """
    if not isinstance(value, dict):
        return None
    configured = value.get("configured")
    # The collector's ordinary headroom compaction sheds the schema-default
    # empty topic array but keeps the explicit zero count.  Absence therefore
    # means no paused topics here, while a present malformed value remains
    # corruption evidence.
    paused_count = value.get("paused_count")
    paused = value.get("paused", [])
    if (type(configured) is not int or not 0 <= configured <= 32
            or type(paused_count) is not int or not 0 <= paused_count <= configured
            or not isinstance(paused, list) or len(paused) != paused_count):
        return "unknown"
    names = []
    for item in paused:
        name = _safe_id(item)
        if name is None or name in names:
            return "unknown"
        names.append(name)
    suffix = ""
    if names:
        shown = names[:6]
        suffix = ":" + ",".join(shown)
        if len(names) > len(shown):
            suffix += f",+{len(names) - len(shown)}more"
    return f"{paused_count}/{configured}{suffix}"


def _prepare_detail_row(item):
    age = _age(item.get("age_sec"))
    if age is not None and age > 30 * 86400:
        age = None
    reason = item.get("reason")
    return {
        "prepare_status": _fixed(item.get("status"), NEW_CORNER_PREPARE_STATUSES),
        "prepare_stage": _fixed(item.get("stage"), NEW_CORNER_PREPARE_STAGES),
        "prepare_reason": reason if reason in NEW_CORNER_PREPARE_REASONS else None,
        "prepare_age_sec": age if age is not None else -1,
        "prepare_game": _safe_id(item.get("game")),
        "prepare_search_backends": _prepare_fixed_list(
            item.get("search_backends"), NEW_CORNER_PREPARE_SEARCH_BACKENDS),
        "prepare_search_fallback_reasons": _prepare_fixed_list(
            item.get("search_fallback_reasons"), NEW_CORNER_PREPARE_SEARCH_FALLBACK_REASONS),
        "prepare_search_attempted_backends": _prepare_fixed_list(
            item.get("search_attempted_backends"), NEW_CORNER_PREPARE_SEARCH_BACKENDS),
        "prepare_material_cache": item.get("material_cache") if item.get("material_cache") == "hit" else None,
        "prepare_material_cache_reason": (
            item.get("material_cache_reason")
            if item.get("material_cache_reason") in NEW_CORNER_PREPARE_REASONS else None
        ),
        "prepare_material_cache_fallback_count": (
            item.get("material_cache_fallback_count")
            if type(item.get("material_cache_fallback_count")) is int
            and 1 <= item.get("material_cache_fallback_count") <= 2 else None
        ),
    }


def _prepare_details(entry):
    """Map of game -> fixed new-corner preflight outcome.

    schema_version 2 of the state file carries one entry per game because the
    file is shared by every new-corner program adapter.  A single-slot file
    let one corner's successful prepare overwrite another corner's failure
    evidence within the same rotation cycle, so the alert could never name
    the failing stage (docich#7401).
    """
    if not isinstance(entry, dict) or entry.get("present") is not True:
        return None
    if entry.get("readable") is not True:
        return {}
    entries = entry.get("entries")
    iterable = entries.values() if isinstance(entries, dict) else [entry]
    rows = {}
    for item in iterable:
        if not isinstance(item, dict):
            continue
        detail = _prepare_detail_row(item)
        if detail["prepare_game"] is not None:
            rows[detail["prepare_game"]] = detail
    return rows


def _iso_utc(epoch):
    try:
        return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except (OverflowError, OSError, ValueError):
        return "unknown"


def _age_text(seconds):
    if seconds is None:
        return "不明"
    if seconds < 3600:
        return f"{seconds // 60}分 ({seconds}s)"
    if seconds < 86400:
        return f"{seconds / 3600:.1f}時間 ({seconds}s)"
    return f"{seconds / 86400:.1f}日 ({seconds}s)"


def _unavailable(reason):
    return {
        "available": False,
        "reason": reason,
        "abnormal": [],
        "rotation": [],
        "now": None,
    }


def _prepare_summary_part(game, detail):
    age = detail["prepare_age_sec"]
    age_text = f"{age}s" if age >= 0 else "-"
    part = (f"{game}:{detail['prepare_status']}/{detail['prepare_stage']}/"
            f"{detail['prepare_reason'] or '-'}/{age_text}")
    if detail.get("prepare_material_cache") == "hit":
        count = detail.get("prepare_material_cache_fallback_count")
        reason = detail.get("prepare_material_cache_reason") or "-"
        part += f"/cache{count if count is not None else '-'}:{reason}"
    return part


def _terminal_state_age(entry, now):
    if entry.get("status") not in {"completed", "failed", "interrupted"}:
        return -1
    completed = _epoch(entry.get("completed_at"))
    if completed is None or completed > now + 300:
        return -1
    return min(30 * 86400, max(0, int(now - completed)))


def _timetable_skip_summary(rotation, now):
    rows = rotation.get("timetable_skips")
    if not isinstance(rows, list):
        return None
    parts = []
    for row in rows[-4:]:
        if not isinstance(row, dict):
            continue
        corner = _safe_id(row.get("corner"))
        if corner is None:
            continue
        reason = _fixed(row.get("reason"), TIMETABLE_SKIP_REASONS)
        at = _epoch(row.get("at"))
        age = -1 if at is None or at > now + 300 else max(0, min(30 * 86400, int(now - at)))
        age_text = f"{age}s" if age >= 0 else "-"
        parts.append(f"{corner}:{reason}/{age_text}")
    return ",".join(parts) if parts else None


def _history_number(value):
    if type(value) is bool or type(value) not in (int, float) or not math.isfinite(float(value)):
        return "-"
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):.2f}".rstrip("0").rstrip(".")


def _host_metrics_sampler_summary(host_metrics):
    """Fixed sampler health line; journal text and unit output never leave."""
    if not isinstance(host_metrics, dict):
        return ""
    runtime = host_metrics.get("runtime")
    runtime = runtime if isinstance(runtime, dict) else {}
    journal = runtime.get("journal")
    journal = journal if isinstance(journal, dict) else {}
    newest_age = _bounded_int(host_metrics.get("newest_age_sec"), 7 * 86400)
    points = _bounded_int(host_metrics.get("points_available"), 1000)
    refused = _bounded_int(journal.get("refused_record_bytes"), 10 * 1024 * 1024)
    return (
        f"status={_fixed(host_metrics.get('status'), HOST_METRICS_STATUSES)}"
        f" newest={newest_age}s"
        f" points={points}"
        f" timer={_fixed(runtime.get('timer_state'), HOST_METRICS_UNIT_STATES)}"
        f" service={_fixed(runtime.get('service_state'), HOST_METRICS_UNIT_STATES)}"
        f" result={_fixed(runtime.get('service_result'), HOST_METRICS_SERVICE_RESULTS)}"
        f" journal={_optional_fixed(journal.get('signature'), HOST_METRICS_JOURNAL_SIGNATURES)}"
        f" refused={refused if refused >= 0 else '-'}"
    )


def _stream_history_entry(age, stream):
    if type(age) is not int or not 0 <= age <= 86400:
        return ""
    if not isinstance(stream, list) or len(stream) != 9:
        return ""
    return (
        f"{age}s"
        f"/e{stream[0] if isinstance(stream[0], str) and len(stream[0]) == 1 else '-'}"
        f"/r{stream[6] if isinstance(stream[6], str) and len(stream[6]) == 1 else '-'}"
        f"/br{_history_number(stream[2])}"
        f"/fps{_history_number(stream[1])}"
        f"/sp{_history_number(stream[5])}"
        f"/dup{_history_number(stream[3])}"
        f"/drop{_history_number(stream[4])}"
        f"/txq{_history_number(stream[7])}"
        f"/retr{_history_number(stream[8])}"
    )


def _stream_history(host_metrics):
    """Compact newest-first encoder/relay history from fixed ring projections."""
    if not isinstance(host_metrics, dict):
        return ""
    parts = []
    # ``stream_recent`` is the hard-ceiling-resilient positional copy. Prefer
    # it because the full ring samples are legitimately trimmed to the newest
    # point on production envelopes.
    recent = host_metrics.get("stream_recent")
    if isinstance(recent, list):
        for item in reversed(recent[-STREAM_HISTORY_LIMIT:]):
            if not isinstance(item, list) or len(item) != 10:
                continue
            rendered = _stream_history_entry(item[0], item[1:])
            if rendered:
                parts.append(rendered)
    if parts:
        return ",".join(parts)

    samples = host_metrics.get("samples")
    if not isinstance(samples, list):
        return ""
    for sample in reversed(samples[-STREAM_HISTORY_LIMIT:]):
        if not isinstance(sample, dict):
            continue
        rendered = _stream_history_entry(sample.get("age_sec"), sample.get("stream"))
        if rendered:
            parts.append(rendered)
    return ",".join(parts)


DEADLINE_INCIDENT_ID_RE = re.compile(r"soren-deadline-[0-9a-f]{8,64}\Z")
DEADLINE_PIECE_FIELDS = ["index", "type", "x", "y", "r"]
DEADLINE_VERIFICATIONS = frozenset({"independent_geometry", "monitor_status"})
DEADLINE_MAX_PIECES = 80
DEADLINE_RENDER_MAX_CHARS = 12000
DEADLINE_RECENT_RENDER_LIMIT = 4
DEADLINE_ENCODED_PREFIX = "dzx:"
RESIDUAL_ENCODED_PREFIX = "srx:"
RESIDUAL_SAMPLE_SCHEMA = "srs1"
RESIDUAL_SAMPLE_ROW_CHARS = 30
RESIDUAL_SAMPLE_MAX_ROWS = 60
RESIDUAL_SAMPLE_DATA_RE = re.compile(r"\A[pnAB-J]*\Z")
# GitHub workflow logs redact even short secret-like numeric substrings. Encode
# digits reversibly so numeric board/residual evidence is not corrupted in
# public logs.
DEADLINE_DIGIT_ENCODE = str.maketrans("0123456789", "ABCDEFGHIJ")
DEADLINE_PROJECTION_STATUSES = frozenset({
    "ok", "log_empty_or_unreadable", "no_matching_record",
    "malformed_record", "stale_record", "invalid_record",
})
DEADLINE_SCAN_STATUSES = frozenset({"ok", "missing_log", "unreadable_log", "scan_error"})
DEADLINE_INCIDENT_KEYS = frozenset({
    "incident_id", "created_at", "age_sec", "piece_fields", "verification",
    "turn", "next_turn", "score", "candidate_count", "lower_candidate_count",
    "decision_x", "deadline_y", "actual_new_piece", "chosen_estimate",
    "best_lower_alternative", "best_merge_alternative", "prev_piece_count",
    "curr_piece_count", "prev_pieces", "curr_pieces", "pieces_truncated",
    "skipped_unusable_records", "decision_had_safety_override",
    "decision_risk_top_y_after_drop", "decision_top_y_after_drop",
    "decision_motion_margin", "decision_pocket_divergence",
    "decision_wall_hang_top_y", "decision_covers_nextnext_open_target",
    "decision_merge_contact_overlap",
    "rescue_merge_lane_count", "rescue_merge_direct_count",
    "rescue_merge_best_x", "rescue_merge_best_top_y", "settle_fast_drop",
    "settle_awake", "settle_max_speed", "merge_opportunity_outcome",
    "deadline_candidate_count", "deadline_safe_candidate_count",
    "deadline_clean_candidate_count", "reactor_reactive_pairs",
    "danger_piece_count", "deadline_crossed", "merge_available",
    "decision_crosses_deadline", "decision_strategy_deadline_risk",
    "decision_merge_result_crosses_deadline", "danger_merge_available",
    "danger_direct_merge_available", "best_merge_grade", "reason_tags",
})
DEADLINE_ESTIMATE_KEYS = frozenset({
    "x", "landing_y", "top_y", "contact_gap", "target_x", "target_y",
    "support_index", "target_index",
})
DEADLINE_PIECE_SUMMARY_KEYS = frozenset({"type", "x", "y", "r", "top_y"})
DEADLINE_REASON_TAG_RE = re.compile(r"\A[a-z0-9_]{1,80}\Z")
DEADLINE_MERGE_GRADES = frozenset({"no", "far", "near", "direct"})


def _deadline_reason_tags(value):
    if not isinstance(value, dict):
        return None
    main = value.get("main")
    aux = value.get("aux")
    if not isinstance(main, str) or not DEADLINE_REASON_TAG_RE.fullmatch(main):
        return None
    if not isinstance(aux, list) or len(aux) > 16:
        return None
    if any(not isinstance(tag, str) or not DEADLINE_REASON_TAG_RE.fullmatch(tag) for tag in aux):
        return None
    if len(main) + sum(len(tag) for tag in aux) > 240:
        return None
    return {"main": main, "aux": list(aux)}


def _deadline_number(value, limit):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value) or abs(value) > limit:
            return None
        return round(float(value), 4)
    except (OverflowError, ValueError, TypeError):
        return None


def _deadline_int(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        return None
    return value


def _deadline_piece_rows(value):
    if not isinstance(value, list) or len(value) > DEADLINE_MAX_PIECES:
        return None
    rows = []
    for index, row in enumerate(value):
        if not isinstance(row, list) or len(row) != 5 or row[0] != index:
            return None
        piece_type = row[1]
        if piece_type is not None and (type(piece_type) is not int or not 1 <= piece_type <= 15):
            return None
        x = _deadline_number(row[2], 100.0)
        y = _deadline_number(row[3], 100.0)
        radius = _deadline_number(row[4], 20.0)
        if row[2] is not None and x is None:
            return None
        if row[3] is not None and y is None:
            return None
        if row[4] is not None and radius is None:
            return None
        rows.append([index, piece_type, x, y, radius])
    return rows


def _deadline_piece_summary(value):
    if not isinstance(value, dict) or not set(value).issubset(DEADLINE_PIECE_SUMMARY_KEYS):
        return None
    out = {}
    piece_type = value.get("type")
    if piece_type is not None:
        if type(piece_type) is not int or not 1 <= piece_type <= 15:
            return None
        out["type"] = piece_type
    for key, limit in (("x", 100.0), ("y", 100.0), ("r", 20.0), ("top_y", 100.0)):
        number = _deadline_number(value.get(key), limit)
        if number is not None:
            out[key] = number
        elif key in value:
            return None
    return out or None


def _deadline_estimate(value, prev_piece_count):
    if not isinstance(value, dict) or not set(value).issubset(DEADLINE_ESTIMATE_KEYS):
        return None
    out = {}
    for key in ("x", "landing_y", "top_y", "contact_gap", "target_x", "target_y"):
        number = _deadline_number(value.get(key), 1000.0)
        if number is not None:
            out[key] = number
        elif key in value:
            return None
    for key in ("support_index", "target_index"):
        raw_index = value.get(key)
        index = raw_index if (type(raw_index) is int and 0 <= raw_index < prev_piece_count) else None
        if index is not None:
            out[key] = index
        elif key in value:
            return None
    return out or None


def _deadline_incident_render_one(incident):
    if not isinstance(incident, dict) or not set(incident).issubset(DEADLINE_INCIDENT_KEYS):
        return ""
    incident_id = incident.get("incident_id")
    if not isinstance(incident_id, str) or not DEADLINE_INCIDENT_ID_RE.fullmatch(incident_id):
        return ""
    age = _deadline_int(incident.get("age_sec"), 86400)
    created = _deadline_number(incident.get("created_at"), 2**32)
    if age is None or created is None or incident.get("piece_fields") != DEADLINE_PIECE_FIELDS:
        return ""
    prev_rows = _deadline_piece_rows(incident.get("prev_pieces"))
    curr_rows = _deadline_piece_rows(incident.get("curr_pieces"))
    if prev_rows is None or curr_rows is None:
        return ""
    out = {
        "incident_id": incident_id,
        "age_sec": age,
        "piece_fields": list(DEADLINE_PIECE_FIELDS),
        "prev_pieces": prev_rows,
        "curr_pieces": curr_rows,
    }
    for key in ("prev_piece_count", "curr_piece_count", "turn", "next_turn", "score",
                "candidate_count", "lower_candidate_count", "skipped_unusable_records",
                "deadline_candidate_count", "deadline_safe_candidate_count",
                "deadline_clean_candidate_count", "reactor_reactive_pairs",
                "danger_piece_count"):
        number = _deadline_int(incident.get(key), 1000000)
        if number is not None:
            out[key] = number
        elif key in incident:
            return ""
    verification = incident.get("verification")
    if verification is not None:
        if verification not in DEADLINE_VERIFICATIONS:
            return ""
        out["verification"] = verification
    for key in ("decision_x", "deadline_y"):
        number = _deadline_number(incident.get(key), 100.0)
        if number is not None:
            out[key] = number
        elif key in incident:
            return ""
    piece = _deadline_piece_summary(incident.get("actual_new_piece"))
    if piece is not None:
        out["actual_new_piece"] = piece
    elif "actual_new_piece" in incident:
        return ""
    for key in ("chosen_estimate", "best_lower_alternative", "best_merge_alternative"):
        estimate = _deadline_estimate(incident.get(key), len(prev_rows))
        if estimate is not None:
            out[key] = estimate
        elif key in incident:
            return ""
    if incident.get("pieces_truncated") is True:
        out["pieces_truncated"] = True
    elif "pieces_truncated" in incident:
        return ""
    safety_override = incident.get("decision_had_safety_override")
    if type(safety_override) is bool:
        out["decision_had_safety_override"] = safety_override
    elif "decision_had_safety_override" in incident:
        return ""
    for key in ("deadline_crossed", "merge_available",
                "decision_crosses_deadline", "decision_strategy_deadline_risk",
                "decision_merge_result_crosses_deadline", "danger_merge_available",
                "danger_direct_merge_available", "decision_covers_nextnext_open_target"):
        value = incident.get(key)
        if type(value) is bool:
            out[key] = value
        elif key in incident:
            return ""
    for key in ("rescue_merge_lane_count", "rescue_merge_direct_count"):
        number = _deadline_int(incident.get(key), 1000000)
        if number is not None:
            out[key] = number
        elif key in incident:
            return ""
    grade = incident.get("best_merge_grade")
    if grade is not None:
        if grade not in DEADLINE_MERGE_GRADES:
            return ""
        out["best_merge_grade"] = grade
    if "reason_tags" in incident:
        tags = _deadline_reason_tags(incident.get("reason_tags"))
        if tags is None:
            return ""
        out["reason_tags"] = tags
    for key in ("decision_risk_top_y_after_drop", "decision_top_y_after_drop",
                "decision_motion_margin", "decision_pocket_divergence",
                "decision_merge_contact_overlap", "decision_wall_hang_top_y",
                "rescue_merge_best_x",
                "rescue_merge_best_top_y", "settle_max_speed"):
        number = _deadline_number(incident.get(key), 1000.0)
        if number is not None:
            out[key] = number
        elif key in incident:
            return ""
    fast_drop = incident.get("settle_fast_drop")
    if type(fast_drop) is bool:
        out["settle_fast_drop"] = fast_drop
    elif "settle_fast_drop" in incident:
        return ""
    awake = _deadline_int(incident.get("settle_awake"), 1000)
    if awake is not None:
        out["settle_awake"] = awake
    elif "settle_awake" in incident:
        return ""
    outcome = incident.get("merge_opportunity_outcome")
    if outcome is not None:
        if outcome not in {"none", "selected", "kept_original", "invalid"}:
            return ""
        out["merge_opportunity_outcome"] = outcome
    try:
        rendered = json.dumps(out, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return ""
    encoded = DEADLINE_ENCODED_PREFIX + rendered.translate(DEADLINE_DIGIT_ENCODE)
    if len(encoded) > DEADLINE_RENDER_MAX_CHARS:
        return ""
    return encoded


def _deadline_incident_render(deadline_audit):
    if not isinstance(deadline_audit, dict):
        return ""
    candidates = []
    latest = deadline_audit.get("latest_incident")
    if isinstance(latest, dict):
        candidates.append(latest)
    recent = deadline_audit.get("recent_incidents")
    if isinstance(recent, list):
        for item in recent:
            if isinstance(item, dict) and len(candidates) < DEADLINE_RECENT_RENDER_LIMIT:
                candidates.append(item)
    encoded_items = []
    for incident in candidates:
        encoded = _deadline_incident_render_one(incident)
        if encoded:
            encoded_items.append(encoded)
    while encoded_items:
        try:
            rendered = json.dumps(encoded_items, separators=(",", ":"))
        except (TypeError, ValueError):
            return ""
        if len(rendered) <= DEADLINE_RENDER_MAX_CHARS:
            return rendered
        encoded_items.pop()
    return ""


def _deadline_audit_status_render(deadline_audit, incident_rendered):
    """Compact fixed-shape audit pipeline state; no ids, paths, or log text."""
    if not isinstance(deadline_audit, dict):
        return ""
    parts = [
        f"present={_yes_no(deadline_audit.get('present'))}",
        f"readable={_yes_no(deadline_audit.get('readable'))}",
    ]
    tracked = _bounded_int(deadline_audit.get("tracked_events"), 100000)
    if tracked >= 0:
        parts.append(f"tracked={tracked}")
    tail_lines = _bounded_int(deadline_audit.get("audit_log_tail_lines"), 100000)
    if tail_lines >= 0:
        parts.append(f"tail_lines={tail_lines}")
    projection = deadline_audit.get("latest_incident_status")
    if projection in DEADLINE_PROJECTION_STATUSES:
        parts.append(f"projection={projection}")
    scan = deadline_audit.get("last_scan")
    if isinstance(scan, dict):
        status = scan.get("status")
        if status in DEADLINE_SCAN_STATUSES:
            age = _bounded_int(scan.get("age_sec"), 30 * 86400)
            parts.append(f"scan={status}/{age}s")
    if isinstance(deadline_audit.get("latest_incident"), dict):
        parts.append("incident=present")
        parts.append("render=ok" if incident_rendered else "render=invalid_or_oversize")
    else:
        parts.append("incident=absent")
        parts.append("render=absent")
    return " ".join(parts)


def _residual_finite(value, limit=1000.0):
    number = _number(value)
    if number is None or abs(number) > limit:
        return None
    return round(float(number), 4)


def _residual_n_median(stats, measure):
    if not isinstance(stats, dict):
        return None
    measure_stats = stats.get(measure)
    if not isinstance(measure_stats, dict):
        return None
    n = measure_stats.get("n")
    median = _residual_finite(measure_stats.get("median"))
    if type(n) is not int or not 0 <= n <= 1_000_000 or median is None:
        return None
    return f"{n}/{median}"


def _residual_n_median_p90(stats, measure):
    if not isinstance(stats, dict):
        return None
    measure_stats = stats.get(measure)
    if not isinstance(measure_stats, dict):
        return None
    n = measure_stats.get("n")
    median = _residual_finite(measure_stats.get("median"))
    p90 = _residual_finite(measure_stats.get("p90"))
    if type(n) is not int or not 0 <= n <= 1_000_000 or median is None or p90 is None:
        return None
    return f"{n}/{median}/{p90}"


def _soren_residual_breakdown(value):
    """Compact fixed numeric residual decomposition for public monitor logs."""
    parts = []
    overall = value.get("overall")
    center = _residual_n_median(overall, "center") if isinstance(overall, dict) else None
    if center:
        parts.append(f"center={center}")

    by_type = value.get("by_type")
    type_parts = []
    if isinstance(by_type, dict):
        rows = []
        for type_name, stats in by_type.items():
            if not isinstance(type_name, str) or not type_name.isdigit():
                continue
            summary = _residual_n_median(stats, "collider")
            if summary is None:
                continue
            n = int(summary.split("/", 1)[0])
            rows.append((-n, type_name, summary))
        for _n, type_name, summary in sorted(rows)[:6]:
            type_parts.append(f"{type_name}:{summary}")
        omitted = len(rows) - len(type_parts)
        if omitted > 0:
            type_parts.append(f"+{omitted}")
    if type_parts:
        parts.append("types_collider=" + ",".join(type_parts))

    center_type_parts = []
    if isinstance(by_type, dict):
        center_rows = []
        for type_name, stats in by_type.items():
            if not isinstance(type_name, str) or not type_name.isdigit():
                continue
            type_number = int(type_name)
            if not 1 <= type_number <= 99 or str(type_number) != type_name:
                continue
            summary = _residual_n_median_p90(stats, "center")
            if summary is None:
                continue
            center_rows.append((type_number, type_name, summary))
        for _type_number, type_name, summary in sorted(center_rows)[:20]:
            center_type_parts.append(f"{type_name}:{summary}")
        omitted = len(center_rows) - len(center_type_parts)
        if omitted > 0:
            center_type_parts.append(f"+{omitted}")
    if center_type_parts:
        parts.append("types_center=" + ",".join(center_type_parts))

    for source, label, order in (
            ("by_fast_drop", "fast_center", ("true", "false")),
            ("by_crowding", "crowd_center", ("sparse", "mid", "crowded")),
            ("by_lane", "lane_center", ("edge", "center"))):
        group = value.get(source)
        if not isinstance(group, dict):
            continue
        values = []
        tail_values = []
        for key in order:
            summary = _residual_n_median(group.get(key), "center")
            if summary is not None:
                values.append(f"{key}:{summary}")
            if source == "by_crowding":
                tail_summary = _residual_n_median_p90(group.get(key), "center")
                if tail_summary is not None:
                    tail_values.append(f"{key}:{tail_summary.rsplit('/', 1)[-1]}")
        if values:
            parts.append(label + "=" + ",".join(values))
        if tail_values:
            parts.append("crowd_center_p90=" + ",".join(tail_values))
    return " ".join(parts)


def _soren_residual_fields(value):
    """Fixed overall residual summary from the collector's numeric projection."""
    if not isinstance(value, dict):
        return {}
    status = value.get("status")
    fields = {"soren_residual_status": status if status in SOREN_RESIDUAL_STATUSES else "unknown"}
    if fields["soren_residual_status"] != "ok":
        return fields
    overall = value.get("overall")
    collider = overall.get("collider") if isinstance(overall, dict) else None
    if not isinstance(collider, dict):
        return fields
    n = collider.get("n")
    if type(n) is int and 0 <= n <= 1_000_000:
        fields["soren_residual_n"] = n
    for source, target in (("median", "soren_residual_median"),
                           ("p90", "soren_residual_p90"),
                           ("max", "soren_residual_max")):
        number = _residual_finite(collider.get(source))
        if number is not None:
            fields[target] = number
    for measure, prefix in (("bbox", "soren_residual_bbox_median"),
                            ("risk_collider", "soren_residual_risk_median")):
        stats = overall.get(measure) if isinstance(overall, dict) else None
        number = _residual_finite(stats.get("median")) if isinstance(stats, dict) else None
        if number is not None:
            fields[prefix] = number
    age = value.get("history_age_sec")
    if type(age) is int and 0 <= age <= 30 * 86400:
        fields["soren_residual_history_age_sec"] = age
    breakdown = _soren_residual_breakdown(value)
    if breakdown:
        fields["soren_residual_breakdown"] = breakdown

    encoded = value.get("sample_rows_encoded")
    chunks = value.get("sample_rows_encoded_chunks")
    if isinstance(chunks, list) and len(chunks) <= 4 and all(isinstance(chunk, str) for chunk in chunks):
        encoded = "".join(chunks)
    row_count = value.get("sample_row_count")
    total = value.get("sample_rows_total")
    window_index = value.get("sample_window_index")
    window_count = value.get("sample_window_count")
    row_start = value.get("sample_row_start")
    invalid = value.get("sample_rows_invalid")
    status = value.get("sample_status")
    if invalid is None:
        invalid = 0
    if status in {"ok", "rows_missing", "schema_mismatch", "rows_shape_invalid"}:
        fields["soren_residual_sample_status"] = status
    if (
        isinstance(encoded, str)
        and RESIDUAL_SAMPLE_DATA_RE.fullmatch(encoded)
        and type(row_count) is int and 0 <= row_count <= RESIDUAL_SAMPLE_MAX_ROWS
        and len(encoded) == row_count * RESIDUAL_SAMPLE_ROW_CHARS
        and type(total) is int and 0 <= total <= 240
        and type(invalid) is int and 0 <= invalid <= 500
        and type(window_count) is int and 1 <= window_count <= 4
        and type(window_index) is int and 0 <= window_index < window_count
        and type(row_start) is int and 0 <= row_start <= total
    ):
        fields["soren_residual_sample_window"] = (
            f"{window_index + 1}/{window_count}"
            f" start={row_start} rows={row_count} total={total} invalid={invalid}"
        )
        fields["soren_residual_sample_encoded"] = encoded
    return fields


def _snapshot(corners, rotation, audio_priority=None, now=None,
              encoder=None, relay_egress=None, soren_game=None, soren_bridge_log=None,
              host_metrics=None, soren_deadline_audit=None,
              soren_landing_residuals=None, stream_noon_audit=None):
    """Small positive observability line using only safe ids/fixed-ish states."""
    switch = corners.get("game_switch")
    if not isinstance(switch, dict):
        switch = {}
    corner_states = _corner_state_entries(corners, rotation)
    new_corner = corner_states.get("new_corner")
    if not isinstance(new_corner, dict):
        new_corner = {}
    trpg_corner = corner_states.get("trpg_corner")
    if not isinstance(trpg_corner, dict):
        trpg_corner = {}
    if now is None:
        now = time.time()
    trpg = corners.get("trpg_ledger")
    if not isinstance(trpg, dict):
        trpg = {}
    trpg_projection = isinstance(trpg, dict) and ("present" in trpg or "readable" in trpg)
    trpg_entries = trpg.get("entries_count")
    trpg_has_entry = type(trpg_entries) is int and trpg_entries > 0
    trpg_age = trpg.get("latest_age_sec")
    trpg_poll_votes = trpg.get("latest_poll_votes_total")
    pending_age = rotation.get("pending_age_sec")
    next_due = rotation.get("next_corner_due_in_sec")
    next_age = rotation.get("next_corner_updated_age_sec")
    last_age = rotation.get("last_result_age_sec")
    result = {
        "active_game": _safe_id(switch.get("active_game")) or "none",
        "switch_phase": _safe_id(switch.get("phase")) or "unknown",
        "new_corner_status": _safe_id(new_corner.get("status")) or "absent",
        "new_corner_game": _safe_id(new_corner.get("game")) or "none",
        "new_corner_end_reason": _safe_id(new_corner.get("end_reason")) or "none",
        "new_corner_start_failure_code": _safe_id(new_corner.get("start_failure_code")) or "none",
        "new_corner_end_age_sec": _terminal_state_age(new_corner, now),
        "rotation_status": (
            rotation.get("status")
            if isinstance(rotation.get("status"), str)
            and rotation.get("status") in ROTATION_STATUSES else "unknown"
        ),
        "rotation_reason": _optional_fixed(rotation.get("reason"), ROTATION_WAIT_REASONS),
        "rotation_excluded": _rotation_excluded_summary(
            rotation.get("excluded"), rotation.get("excluded_omitted")),
        "rotation_toire_go_eligible": _yes_no(rotation.get("toire_go_eligible")),
        "busy_states": _busy_corner_summary(corner_states, now) or "none",
        "queued_manual": "present" if rotation.get("queued_manual") is True else "absent",
        "manual_pending": "present" if rotation.get("manual_pending") is True else "absent",
        "pending_corner": _safe_id(rotation.get("pending_corner")) or "none",
        "pending_phase": (
            rotation.get("pending_phase")
            if rotation.get("pending_phase") in PENDING_PHASES else "none"
        ),
        "pending_age_sec": (
            pending_age if type(pending_age) is int and 0 <= pending_age <= 86400 else -1
        ),
        "last_result_corner": _safe_id(rotation.get("last_result_corner")) or "none",
        "last_result_status": _fixed(rotation.get("last_result_status"), LAST_RESULT_STATUSES),
        "last_result_age_sec": (
            last_age if type(last_age) is int and 0 <= last_age <= 30 * 86400 else -1
        ),
        "trpg_ledger_present": (
            "present" if trpg.get("present") is True else "absent" if trpg_projection else "unknown"
        ),
        "trpg_ledger_readable": (
            "readable" if trpg.get("readable") is True else "unreadable" if trpg_projection else "unknown"
        ),
        "trpg_ledger_entries_count": (
            trpg_entries if type(trpg_entries) is int and 0 <= trpg_entries <= 1000 else -1
        ),
        "trpg_outcome": (
            _fixed(trpg.get("latest_outcome"), TRPG_RUN_OUTCOMES) if trpg_has_entry else "none"
        ),
        "trpg_vote_source": (
            _fixed(trpg.get("latest_vote_source"), TRPG_VOTE_SOURCES) if trpg_has_entry else "none"
        ),
        "trpg_poll_votes_total": (
            trpg_poll_votes if type(trpg_poll_votes) is int and 0 <= trpg_poll_votes <= 100000 else -1
        ),
        "trpg_age_sec": (
            trpg_age if type(trpg_age) is int and 0 <= trpg_age <= 30 * 86400 else -1
        ),
        "trpg_state_status": _safe_id(trpg_corner.get("status")) or "absent",
        "trpg_state_end_reason": _safe_id(trpg_corner.get("end_reason")) or "none",
        "next_corner": _safe_id(rotation.get("next_corner")) or "none",
        "next_corner_due_in_sec": (
            next_due if type(next_due) is int and -3600 <= next_due <= 86400 else -99999
        ),
        "next_corner_updated_age_sec": (
            next_age if type(next_age) is int and 0 <= next_age <= 86400 else -1
        ),
    }
    kenbun_paused = _kenbun_pause_summary(rotation.get("kenbun_paused_topics"))
    if kenbun_paused is not None:
        result["kenbun_paused"] = kenbun_paused
    if isinstance(soren_game, dict):
        result["soren_state"] = _fixed(soren_game.get("state"), SOREN_GAME_STATES)
        result["soren_age_sec"] = _bounded_int(soren_game.get("age_sec"), 7 * 86400)
        result["soren_runner_alive"] = _yes_no(soren_game.get("runner_alive"))
    if isinstance(encoder, dict):
        result["encoder_state"] = _fixed(encoder.get("state"), ENCODER_STATUSES)
        result["encoder_progress_age_sec"] = _bounded_int(
            encoder.get("progress_age_sec"), 86400)
        fps = encoder.get("fps")
        result["encoder_fps"] = (
            round(float(fps), 2)
            if type(fps) in (int, float) and math.isfinite(fps) and 0 <= fps <= 240
            else -1
        )
        result["encoder_output_bytes"] = _bounded_int(encoder.get("output_bytes"), 2 ** 53 - 1)
        result["encoder_dup_frames"] = _bounded_int(encoder.get("dup_frames"), 2 ** 53 - 1)
        result["encoder_drop_frames"] = _bounded_int(encoder.get("drop_frames"), 2 ** 53 - 1)
        bitrate = encoder.get("bitrate_kbps")
        result["encoder_bitrate_kbps"] = (
            round(float(bitrate), 1)
            if type(bitrate) in (int, float) and math.isfinite(bitrate) and 0 <= bitrate <= 1000000
            else -1
        )
        speed = encoder.get("speed")
        result["encoder_speed"] = (
            round(float(speed), 2)
            if type(speed) in (int, float) and math.isfinite(speed) and 0 <= speed <= 1000
            else -1
        )
    if isinstance(stream_noon_audit, dict):
        result["stream_noon_audit_present"] = _yes_no(stream_noon_audit.get("present"))
        result["stream_noon_audit_decision"] = _fixed(
            stream_noon_audit.get("decision"), STREAM_NOON_AUDIT_DECISIONS)
        result["stream_noon_audit_outcome"] = _optional_fixed(
            stream_noon_audit.get("outcome"), STREAM_NOON_AUDIT_OUTCOMES)
        result["stream_noon_audit_phase_source"] = _fixed(
            stream_noon_audit.get("phase_source"), STREAM_NOON_AUDIT_PHASE_SOURCES)
        offset = stream_noon_audit.get("offset_diff_sec")
        result["stream_noon_audit_offset_diff_sec"] = (
            offset if type(offset) is int and -43200 <= offset <= 43200 else -99999
        )
        result["stream_noon_audit_age_sec"] = _bounded_int(
            stream_noon_audit.get("age_sec"), 86400)
        tolerance = stream_noon_audit.get("tolerance_sec")
        result["stream_noon_audit_tolerance_sec"] = (
            tolerance if type(tolerance) is int and 1 <= tolerance <= 86400 else -1
        )
    if isinstance(relay_egress, dict):
        result["relay_egress_status"] = _fixed(relay_egress.get("status"), RELAY_EGRESS_STATUSES)
        result["relay_egress_connections"] = _bounded_int(relay_egress.get("connections"), 4096)
        result["relay_egress_established"] = _bounded_int(relay_egress.get("established"), 4096)
        result["relay_egress_tx_queue_bytes_total"] = _bounded_int(
            relay_egress.get("tx_queue_bytes_total"), 2 ** 40)
        result["relay_egress_tx_queue_bytes_max"] = _bounded_int(
            relay_egress.get("tx_queue_bytes_max"), 2 ** 40)
        result["relay_egress_retransmissions_total"] = _bounded_int(
            relay_egress.get("retransmissions_total"), 2 ** 31 - 1)
        result["relay_egress_retransmissions_max"] = _bounded_int(
            relay_egress.get("retransmissions_max"), 2 ** 31 - 1)
    if isinstance(soren_bridge_log, dict):
        anomaly = soren_bridge_log.get("anomaly")
        result["soren_bridge_anomaly"] = (
            anomaly if isinstance(anomaly, str) and anomaly in SOREN_BRIDGE_ANOMALIES
            else "none" if anomaly is None else "unknown"
        )
    tsuitate = corners.get("tsuitate_corner")
    if isinstance(tsuitate, dict) and tsuitate.get("readable") is True:
        result["tsuitate_status"] = _optional_fixed(
            tsuitate.get("status"), TSUITATE_STATUSES)
        result["tsuitate_switch_error"] = _optional_fixed(
            tsuitate.get("switch_error_code"), TSUITATE_SWITCH_ERROR_CODES)
        result["tsuitate_settle_refusal"] = _optional_fixed(
            tsuitate.get("settle_refused_reason"), TSUITATE_SETTLE_REFUSALS)
    prepare = _prepare_details(corners.get("new_corner_prepare"))
    if prepare:
        result["prepare_summary"] = ",".join(
            _prepare_summary_part(game, detail)
            for game, detail in sorted(prepare.items())
        )
    timetable_skips = _timetable_skip_summary(rotation, now)
    if timetable_skips:
        result["timetable_skips"] = timetable_skips
    timetable_skips_omitted = rotation.get("timetable_skips_omitted")
    if type(timetable_skips_omitted) is int and 0 <= timetable_skips_omitted <= 100000:
        result["timetable_skips_omitted"] = timetable_skips_omitted
    if isinstance(audio_priority, dict):
        mirror = audio_priority.get("mirror")
        framerate = mirror.get("framerate") if isinstance(mirror, dict) else None
        result["hanjuku_mirror"] = (
            "present" if isinstance(mirror, dict) and mirror.get("present") is True
            else "absent"
        )
        result["hanjuku_mirror_framerate"] = (
            framerate if type(framerate) is int and 0 <= framerate <= 240 else -1
        )
    host_metrics_sampler = _host_metrics_sampler_summary(host_metrics)
    if host_metrics_sampler:
        result["host_metrics_sampler"] = host_metrics_sampler
    result.update(_soren_residual_fields(soren_landing_residuals))
    stream_history = _stream_history(host_metrics)
    if stream_history:
        result["stream_history"] = stream_history
    deadline_incident = _deadline_incident_render(soren_deadline_audit)
    deadline_audit_status = _deadline_audit_status_render(
        soren_deadline_audit, bool(deadline_incident))
    if deadline_audit_status:
        result["deadline_audit_status"] = deadline_audit_status
    if deadline_incident:
        result["deadline_incident"] = deadline_incident
    return result


def assess(document, *, now=None):
    """Assess one diagnostics document.

    ``document`` may be the gateway envelope (``{"diagnostics": {...}}``) or
    the inner diagnostics object. The result is sanitized: every string is a
    fixed enum, a safe corner id, or a numeric age.
    """
    if not isinstance(document, dict):
        return _unavailable("diagnostics_not_object")
    diagnostics = document.get("diagnostics")
    if not isinstance(diagnostics, dict):
        diagnostics = document
    corners = diagnostics.get("corners")
    if not isinstance(corners, dict):
        return _unavailable("corners_missing")
    rotation = corners.get("corner_rotation")
    if not isinstance(rotation, dict):
        return _unavailable("corner_rotation_missing")
    if rotation.get("present") is not True:
        return _unavailable("corner_rotation_absent")

    if now is None:
        meta = diagnostics.get("meta")
        generated = _epoch(meta.get("generated_at")) if isinstance(meta, dict) else None
        now = generated if generated is not None else time.time()
    now = float(now)

    return {
        "available": True,
        "reason": "ok",
        "abnormal": _abnormal_rows(corners, rotation, now),
        "rotation": _rotation_rows(corners, rotation, now),
        "snapshot": _snapshot(
            corners, rotation, diagnostics.get("audio_priority"), now=now,
            encoder=diagnostics.get("encoder"),
            relay_egress=diagnostics.get("relay_egress"),
            soren_game=corners.get("soren_game"),
            soren_bridge_log=diagnostics.get("soren_bridge_log"),
            host_metrics=diagnostics.get("host_metrics"),
            soren_deadline_audit=diagnostics.get("soren_deadline_audit"),
            soren_landing_residuals=diagnostics.get("soren_landing_residuals"),
            stream_noon_audit=diagnostics.get("stream_noon_audit"),
        ),
        "now": now,
    }


def _corner_state_entries(corners, rotation):
    """Projected corner states, including the hard-ceiling fallback.

    Diagnostics hard-keeps the rotation ledger when the whole corners section
    is omitted. The collector embeds this small fixed-shape ``corner_states``
    map there so a fat envelope cannot erase either an alertable failed state
    or the later completion that clears a released audit row.
    """
    fallback = (rotation or {}).get("corner_states")
    if not isinstance(fallback, dict):
        fallback = {}
    fallback_schema = (rotation or {}).get("corner_states_schema")
    entries = {}
    for name in CORNER_STATE_NAMES:
        entry = corners.get(name)
        if not isinstance(entry, dict) or entry.get("readable") is not True:
            entry = fallback.get(name)
            if fallback_schema == CORNER_STATE_WIRE_SCHEMA:
                entry = _decode_corner_state_wire(entry)
        if isinstance(entry, dict) and entry.get("readable") is True:
            entries[name] = entry
    return entries


def _busy_corner_summary(corner_states, now):
    """Fixed corner-name/status/age rows for states rotation treats as busy."""
    parts = []
    omitted = 0
    for name in CORNER_STATE_NAMES:
        entry = corner_states.get(name)
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if status not in CORNER_BUSY_STATUSES:
            continue
        if len(parts) >= 4:
            omitted += 1
            continue
        started = _epoch(entry.get("started_at"))
        requested = _epoch(entry.get("requested_at"))
        basis = started if started is not None else requested
        age = int(now - basis) if basis is not None and 0 <= basis <= now else -1
        age = min(age, 30 * 86400) if age >= 0 else -1
        game = _safe_id(entry.get("game"))
        label = f"{name}({game})" if game is not None else name
        parts.append(f"{label}:{status}/{age}s")
    if omitted:
        parts.append(f"+{omitted}")
    return ",".join(parts)


def _matching_row(rows, corner):
    """Find a state row by state name or by the game it recorded.

    Rotation audit rows use catalog ids (``nethack``) while the state files
    use their own names (``nethack_corner``). Matching the projected game id
    merges both pieces of evidence for the same current run.
    """
    current = rows.get(corner)
    if current is not None:
        return current
    for row in rows.values():
        if row.get("game") == corner:
            return row
    return None


def _start_failure(name, entry):
    """The alertable cause of a corner that never started, else ``None``."""
    if (name not in START_FAILURE_CORNERS
            or entry.get("status") != "interrupted"
            or entry.get("end_reason") != START_FAILURE_END_REASON):
        return None
    code = entry.get("start_failure_code")
    if not isinstance(code, str):
        return None
    if code in START_FAILURE_ABNORMAL_CODES or code in START_FAILURE_BOUNDARY_CODES:
        return code
    return None


def _later_completed_corner_state(states, corner, at):
    """Whether a later clean completed state proves the released corner recovered.

    Rotation audit rows use catalog ids (``nethack``) while corner state files
    use manager names (``nethack_corner``) and may be manual or automatic.  A
    completed state is deliberately conservative evidence: failed,
    recovery-required, interrupted, and weather-abnormal states never clear an
    audit row early.
    """
    for name in CORNER_STATE_NAMES:
        entry = states.get(name)
        if not isinstance(entry, dict):
            continue
        same_corner = (
            entry.get("game") == corner
            or name == corner
            or name in {f"{corner}_corner", f"{corner}_corner_manual"}
        )
        if not same_corner or entry.get("status") != "completed":
            continue
        if _bool(entry.get("recovery_required")) is True:
            continue
        if name == "weather_corner":
            details = _weather_details(entry)
            if details.get("end_reason") in WEATHER_ABNORMAL_COMPLETED_END_REASONS:
                continue
        completed_at = _epoch(entry.get("completed_at"))
        if completed_at is not None and completed_at > at:
            return True
    return False


def _abnormal_rows(corners, rotation, now):
    rows = {}
    states = _corner_state_entries(corners, rotation)
    prepare = _prepare_details(corners.get("new_corner_prepare"))
    for name in CORNER_STATE_NAMES:
        entry = states.get(name)
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        weather_details = _weather_details(entry) if name == "weather_corner" else {}
        weather_abnormal_end = False
        if name == "weather_corner":
            end_reason = weather_details.get("end_reason")
            weather_abnormal_end = (
                (status == "completed" and end_reason in WEATHER_ABNORMAL_COMPLETED_END_REASONS)
                or (status == "interrupted" and end_reason in WEATHER_ABNORMAL_INTERRUPTED_END_REASONS)
            )
        start_failure_code = _start_failure(name, entry)
        if status != "failed" and not weather_abnormal_end and start_failure_code is None:
            continue
        at = _epoch(entry.get("completed_at"))
        if at is None:
            at = _epoch(entry.get("started_at"))
        age = _age(now - at) if at is not None and at <= now else None
        if age is not None and age < FAILED_GRACE_SECONDS:
            continue
        # A start failure is only a recent event; without a timestamp it could
        # never age out of the alert.
        if age is None and start_failure_code is not None:
            continue
        recovery_required = _bool(entry.get("recovery_required"))
        max_age = (
            FAILED_STATE_MAX_AGE_SECONDS
            if status == "failed" else RECENT_RELEASED_FAILURE_SECONDS
        )
        if (age is not None and age > max_age
                and (status != "failed" or recovery_required is not True)):
            continue
        row = {
            "corner": name,
            "game": _safe_id(entry.get("game")),
            "source": "state",
            "state_status": status if isinstance(status, str) else "unknown",
            "age_sec": age,
            "recovery_required": recovery_required,
            "resolution": "recovery-required" if recovery_required else None,
            "reason_code": None,
            "error_kind": None,
        }
        row.update(weather_details)
        if start_failure_code is not None:
            row["end_reason"] = START_FAILURE_END_REASON
            row["start_failure_code"] = start_failure_code
            prepare_detail = prepare.get(row.get("game")) if prepare else None
            if name == "new_corner" and prepare_detail is not None:
                row["prepare_status"] = prepare_detail["prepare_status"]
                row["prepare_stage"] = prepare_detail["prepare_stage"]
                if prepare_detail.get("prepare_reason"):
                    row["prepare_reason"] = prepare_detail["prepare_reason"]
                for key in (
                    "prepare_search_backends",
                    "prepare_search_fallback_reasons",
                    "prepare_search_attempted_backends",
                ):
                    if prepare_detail.get(key):
                        row[key] = prepare_detail[key]
                row["prepare_age_sec"] = prepare_detail["prepare_age_sec"]
        rows[name] = row

    audit = rotation.get("failed_corners")
    if isinstance(audit, list):
        for row in audit:
            if not isinstance(row, dict):
                continue
            corner = _safe_id(row.get("corner"))
            if corner is None:
                continue
            resolution = _fixed(row.get("resolution"), FAILED_CORNER_RESOLUTIONS)
            at = _epoch(row.get("at"))
            if at is None or at > now:
                continue
            age = _age(now - at)
            if age < FAILED_GRACE_SECONDS:
                continue
            max_age = (
                RECENT_RELEASED_FAILURE_SECONDS
                if resolution in {"released", "released-unverified"}
                else FAILED_STATE_MAX_AGE_SECONDS
            )
            if age > max_age:
                continue
            if (resolution in {"released", "released-unverified"}
                    and _later_completed_corner_state(states, corner, at)):
                continue
            current = _matching_row(rows, corner)
            if current is None:
                # A recovery-required audit row outlives the latch it was
                # written for. Once the rotation is no longer latched, the
                # row is history, not a current abnormal exit; the corner
                # state still reports any unresolved failure on its own.
                if (resolution == "recovery-required"
                        and rotation.get("status") != "recovery_required"):
                    continue
                current = {
                    "corner": corner,
                    "game": None,
                    "source": "rotation-audit",
                    "age_sec": age,
                    "recovery_required": resolution == "recovery-required",
                    "resolution": resolution,
                    "reason_code": None,
                    "error_kind": None,
                }
                rows[corner] = current
            # A state row can be newer than the audit row for the same game.
            # In that case keep the current state failure authoritative and do
            # not attach an older reason code to it.
            state_row = current.get("source") == "state"
            newer = (not state_row
                     or current.get("age_sec") is None
                     or age <= current["age_sec"])
            if current.get("age_sec") is None or age < current["age_sec"]:
                current["age_sec"] = age
            if not newer:
                continue
            if current.get("resolution") is None:
                current["resolution"] = resolution
            if resolution == "recovery-required" and current.get("recovery_required") is None:
                current["recovery_required"] = True
            current["reason_code"] = _fixed(row.get("reason_code"), FAILED_CORNER_REASONS)
            current["error_kind"] = _fixed(row.get("error_kind"), ERROR_KINDS)

    return sorted(
        rows.values(),
        key=lambda row: (row["age_sec"] is None, row["age_sec"] or 0, row["corner"]),
    )


def _rotation_rows(corners, rotation, now):
    rows = []
    if rotation.get("readable") is not True:
        return [{"code": "ledger_unreadable"}]

    raw_status = rotation.get("status")
    valid_status = isinstance(raw_status, str) and raw_status in ROTATION_STATUSES
    status = raw_status if valid_status else "unknown"
    pending = rotation.get("pending") is True
    manual_pending = rotation.get("manual_pending") is True
    last_seen = _epoch(rotation.get("last_seen_at"))
    last_seen_age = _age(now - last_seen) if last_seen is not None and last_seen <= now else None

    invalid_state = (
        not valid_status
        or (status == "running" and not pending and not manual_pending)
        or (pending and manual_pending)
    )
    if invalid_state:
        rows.append({"code": "invalid_state", "status": status})

    if status == "recovery_required":
        rows.append({
            "code": "latched",
            "status": status,
            "error_kind": _fixed(rotation.get("error_kind"), ERROR_KINDS),
            "pending_corner": _safe_id(rotation.get("pending_corner")),
            "pending_phase": _fixed(rotation.get("pending_phase"), PENDING_PHASES),
            "pending_age_sec": _age(rotation.get("pending_age_sec"))
            if _number(rotation.get("pending_age_sec")) is not None else None,
            "pending_owner": _fixed(rotation.get("pending_owner"), PENDING_OWNERS),
        })

    excluded = rotation.get("excluded")
    unretired = []
    if isinstance(excluded, dict):
        for corner, reason in sorted(excluded.items()):
            if reason != "released-owner-unretired":
                continue
            safe = _safe_id(corner)
            if safe is not None:
                unretired.append(safe)
    if unretired:
        rows.append({"code": "released_owner_unretired", "corners": unretired[:8]})

    timer = corners.get("corner_rotation_timer")
    if isinstance(timer, dict):
        active = _bool(timer.get("active"))
        enabled = _bool(timer.get("enabled"))
        if (active is False and enabled is not False
                and (last_seen_age is None
                     or last_seen_age > TIMER_INACTIVE_GRACE_SECONDS)):
            rows.append({
                "code": "timer_inactive",
                "timer_active": active,
                "timer_enabled": enabled,
                "last_seen_age_sec": last_seen_age,
            })
        if _bool(timer.get("duplicate_owner")) is True:
            legacy = timer.get("system_legacy")
            legacy = legacy if isinstance(legacy, dict) else {}
            rows.append({
                "code": "rotation_owner_duplicate",
                "canonical_timer_active": active,
                "legacy_service_active": _bool(legacy.get("service_active")),
                "legacy_service_enabled": _bool(legacy.get("service_enabled")),
                "legacy_timer_active": _bool(legacy.get("timer_active")),
                "legacy_timer_enabled": _bool(legacy.get("timer_enabled")),
            })

    if (rotation.get("waiting_overdue") is True
            and not pending and not manual_pending):
        rows.append({
            "code": "waiting_overdue",
            "overdue_sec": _age(rotation.get("overdue_sec")),
            "reason_age_sec": _age(rotation.get("reason_age_sec")),
            "rotation_reason": _optional_fixed(rotation.get("reason"), ROTATION_WAIT_REASONS),
            "busy_states": _busy_corner_summary(_corner_state_entries(corners, rotation), now) or "none",
        })

    if (status in {"ready", "waiting"} and not pending and not manual_pending
            and last_seen_age is not None and last_seen_age > STALE_TICK_SECONDS):
        rows.append({
            "code": "stalled",
            "status": status,
            "last_seen_age_sec": last_seen_age,
        })

    if pending:
        owner = _fixed(rotation.get("pending_owner"), PENDING_OWNERS)
        age = _age(rotation.get("pending_age_sec"))
        if owner in {"none", "absent", "unknown"} and age is not None \
                and age >= PENDING_UNOWNED_SECONDS:
            rows.append({
                "code": "pending_unowned",
                "pending_corner": _safe_id(rotation.get("pending_corner")),
                "pending_phase": _fixed(rotation.get("pending_phase"), PENDING_PHASES),
                "pending_owner": owner,
                "pending_age_sec": age,
            })

    if manual_pending:
        owner = _fixed(rotation.get("manual_pending_owner"), PENDING_OWNERS)
        age = _age(rotation.get("manual_pending_age_sec"))
        if owner in {"none", "absent", "unknown"} and age is not None \
                and age >= MANUAL_PENDING_UNOWNED_SECONDS:
            rows.append({
                "code": "manual_pending_unowned",
                "manual_pending_corner": _safe_id(rotation.get("manual_pending_corner")),
                "manual_pending_owner": owner,
                "manual_pending_age_sec": age,
            })

    return rows


def _abnormal_label(row):
    if row.get("source") == "state":
        code = row.get("start_failure_code")
        if code in START_FAILURE_BOUNDARY_CODES:
            return "前ゲームの区切り待ちが失敗しコーナー未開始"
        if code in START_FAILURE_ABNORMAL_CODES:
            return "開始前に切替が失敗しコーナー未開始"
        if row.get("state_status") == "completed":
            return "状態ファイルが completed で異常な end_reason"
        if row.get("state_status") == "interrupted":
            return "状態ファイルが interrupted で開始前異常の end_reason"
        return "状態ファイルが failed"
    if row.get("resolution") == "released":
        return "解放確認済みの失敗を記録してローテーションを継続"
    if row.get("resolution") == "released-unverified":
        return "失敗を記録してローテーションを継続"
    if row.get("resolution") == "recovery-required":
        return "要復旧の失敗を記録"
    return "失敗を記録"


def render_abnormal_body(assessment, *, repo, server=DEFAULT_SERVER):
    rows = assessment.get("abnormal") or []
    workflow_url = f"{server.rstrip('/')}/{repo}/actions/workflows/{MONITOR_WORKFLOW}"
    lines = [
        "コーナーの不正終了を自動検知しました。",
        "",
        f"- 検知時刻 (UTC): {_iso_utc(assessment['now'])}",
        f"- 検知件数: {len(rows)}",
        f"- Workflow: {workflow_url}",
        "",
        "### 検知内容",
        "",
    ]
    for row in rows:
        lines.append(f"- `{row['corner']}`")
        if row.get("game"):
            lines.append(f"  - ゲーム: `{row['game']}`")
        lines.append(f"  - 種別: {_abnormal_label(row)}")
        lines.append(f"  - 失敗からの経過: {_age_text(row.get('age_sec'))}")
        recovery = row.get("recovery_required")
        lines.append(
            "  - 要復旧: "
            + ("yes" if recovery is True else "no" if recovery is False else "不明")
        )
        if row.get("resolution"):
            lines.append(f"  - 監査上の扱い: {row['resolution']}")
        if row.get("end_reason"):
            lines.append(f"  - end_reason: `{row['end_reason']}`")
        if row.get("start_failure_code"):
            lines.append(f"  - start_failure_code: `{row['start_failure_code']}`")
        if row.get("prepare_status"):
            lines.append(f"  - prepare_status: `{row['prepare_status']}`")
        if row.get("prepare_stage"):
            lines.append(f"  - prepare_stage: `{row['prepare_stage']}`")
        if row.get("prepare_reason"):
            lines.append(f"  - prepare_reason: `{row['prepare_reason']}`")
        if row.get("prepare_search_backends"):
            lines.append(f"  - search_backends: `{','.join(row['prepare_search_backends'])}`")
        if row.get("prepare_search_fallback_reasons"):
            lines.append(f"  - search_fallback_reasons: `{','.join(row['prepare_search_fallback_reasons'])}`")
        if row.get("prepare_search_attempted_backends"):
            lines.append(f"  - search_attempted_backends: `{','.join(row['prepare_search_attempted_backends'])}`")
        if row.get("audio_delivery_status"):
            lines.append(f"  - audio_delivery_status: `{row['audio_delivery_status']}`")
        if row.get("audio_delivery_reason"):
            lines.append(f"  - audio_delivery_reason: `{row['audio_delivery_reason']}`")
        if type(row.get("audio_next_index")) is int:
            lines.append(f"  - audio_next_index: {row['audio_next_index']}")
        if row.get("reason_code"):
            lines.append(f"  - 理由コード: {row['reason_code']}")
        if row.get("error_kind"):
            lines.append(f"  - エラー分類: {row['error_kind']}")
    lines += [
        "",
        "状態ファイルが `failed` のままのコーナーは、異常終了後に回復していないことを示します。",
        "ローテーションの監査に失敗だけが残っている場合は、同じコーナーの完了を確認するか、記録から24時間でこの一覧から外れます。",
        "開始前の切替失敗は、同じコーナーの次回の開始か24時間の経過でこの一覧から外れます。",
        "ローテーションを再開・復旧する操作はこの監視では行いません。",
        "異常が解消すると、このIssueは監視workflowにより自動でクローズされます。",
        "恒久対応が必要なら別Issueで追跡してください。",
        "診断の生データ・例外本文・パス・資格情報は含めていません。",
    ]
    return "\n".join(lines)


def _rotation_label(row):
    return {
        "ledger_unreadable": "ローテーション台帳を読めない",
        "invalid_state": "ローテーション台帳の状態が不正",
        "latched": "ローテーションが recovery_required で停止",
        "released_owner_unretired": "解放済みownerを退役できず対象stateを回避",
        "timer_inactive": "ローテーションタイマーが停止",
        "rotation_owner_duplicate": "system-scope の旧rotation所有者が残っている",
        "waiting_overdue": "待機が next_due_at を大きく超過",
        "stalled": "tickが長時間更新されていない",
        "pending_unowned": "予約の所有者がいない",
        "manual_pending_unowned": "手動予約の所有者がいない",
    }.get(row.get("code"), "不明")


def render_rotation_body(assessment, *, repo, server=DEFAULT_SERVER):
    rows = assessment.get("rotation") or []
    workflow_url = f"{server.rstrip('/')}/{repo}/actions/workflows/{MONITOR_WORKFLOW}"
    lines = [
        "コーナーローテーションの異常を自動検知しました。",
        "",
        f"- 検知時刻 (UTC): {_iso_utc(assessment['now'])}",
        f"- 検知件数: {len(rows)}",
        f"- Workflow: {workflow_url}",
        "",
        "### 検知内容",
        "",
    ]
    for row in rows:
        lines.append(f"- {_rotation_label(row)} (`{row['code']}`)")
        if row.get("status"):
            lines.append(f"  - 状態: {row['status']}")
        if row.get("rotation_reason"):
            lines.append(f"  - 待機理由: `{row['rotation_reason']}`")
        if row.get("busy_states") and row.get("busy_states") != "none":
            lines.append(f"  - busy状態: {row['busy_states']}")
        if row.get("error_kind"):
            lines.append(f"  - エラー分類: {row['error_kind']}")
        if row.get("pending_corner"):
            lines.append(f"  - 予約コーナー: `{row['pending_corner']}`")
        if row.get("pending_phase"):
            lines.append(f"  - 予約フェーズ: {row['pending_phase']}")
        if row.get("pending_age_sec") is not None:
            lines.append(f"  - 予約からの経過: {_age_text(row['pending_age_sec'])}")
        if row.get("pending_owner"):
            lines.append(f"  - 予約owner: {row['pending_owner']}")
        if row.get("manual_pending_corner"):
            lines.append(f"  - 手動予約コーナー: `{row['manual_pending_corner']}`")
        if row.get("manual_pending_age_sec") is not None:
            lines.append(
                f"  - 手動予約からの経過: {_age_text(row['manual_pending_age_sec'])}"
            )
        if row.get("manual_pending_owner"):
            lines.append(f"  - 手動予約owner: {row['manual_pending_owner']}")
        if row.get("corners"):
            lines.append("  - 対象コーナー: " + ", ".join(f"`{c}`" for c in row["corners"]))
        if row.get("overdue_sec") is not None:
            lines.append(f"  - 超過時間: {_age_text(row['overdue_sec'])}")
        if row.get("reason_age_sec") is not None:
            lines.append(f"  - 同じ理由の継続: {_age_text(row['reason_age_sec'])}")
        if row.get("last_seen_age_sec") is not None:
            lines.append(f"  - 最終tickからの経過: {_age_text(row['last_seen_age_sec'])}")
        if row.get("timer_active") is not None:
            lines.append(
                "  - timer active/enabled: "
                f"{row.get('timer_active')}/{row.get('timer_enabled')}"
            )
    lines += [
        "",
        "この監視は読み取り専用です。ローテーションの復旧・再起動・台帳編集は行いません。",
        "異常が解消すると、このIssueは監視workflowにより自動でクローズされます。",
        "恒久対応が必要なら別Issueで追跡してください。",
        "診断の生データ・例外本文・パス・資格情報は含めていません。",
    ]
    return "\n".join(lines)


def _query(runner, args):
    try:
        return runner(args)
    except (GhError, subprocess.SubprocessError, OSError) as exc:
        raise QueryError("gh query failed") from exc


def _publish(runner, args):
    try:
        runner(args)
    except (GhError, subprocess.SubprocessError, OSError) as exc:
        raise PublishError("gh publish failed") from exc


def _list_issues(runner, repo, title, *, search):
    args = ["issue", "list", "--repo", repo, "--state", "open"]
    if search:
        args += ["--search", f'"{title}" in:title']
    args += ["--limit", "10" if search else "100", "--json", "number,title,body"]
    out = _query(runner, args)
    try:
        data = json.loads(out or "[]")
    except ValueError as exc:
        raise QueryError("unexpected issue list shape") from exc
    if not isinstance(data, list):
        raise QueryError("unexpected issue list shape")
    issues = []
    for item in data:
        if not isinstance(item, dict) or item.get("title") != title:
            continue
        number = item.get("number")
        if type(number) is not int or number <= 0:
            raise QueryError("unexpected issue number")
        body = item.get("body")
        issues.append({"number": number, "body": body if isinstance(body, str) else ""})
    return issues


def _open_issues(runner, repo, title):
    """Find exact-title open Issues, with a bounded non-search fallback.

    GitHub's search index can lag behind a just-created Issue. The fallback
    lists the newest 100 open Issues (the alert is new, so it is in that
    window) before the caller creates a duplicate.
    """
    issues = _list_issues(runner, repo, title, search=True)
    if issues:
        return issues
    return _list_issues(runner, repo, title, search=False)


def sync_issues(
    runner,
    *,
    repo,
    assessment,
    server=DEFAULT_SERVER,
    dry_run=False,
    log=print,
):
    """Keep the two deduplicated alert Issues consistent with ``assessment``.

    Both Issue lookups happen before any mutation so a failed query leaves the
    alert state untouched. Returns a small summary dict.
    """
    if assessment.get("available") is not True:
        raise QueryError("assessment unavailable")
    titles = (
        ("abnormal", ABNORMAL_TITLE, render_abnormal_body(
            assessment, repo=repo, server=server),
         "コーナーの不正終了状態が解消したことを確認しました。自動クローズします。"
         "恒久対応が必要なら別Issueで追跡してください。"),
        ("rotation", ROTATION_TITLE, render_rotation_body(
            assessment, repo=repo, server=server),
         "コーナーローテーションの異常が解消したことを確認しました。自動クローズします。"
         "恒久対応が必要なら別Issueで追跡してください。"),
    )
    open_issues = {
        key: _open_issues(runner, repo, title)
        for key, title, _body, _comment in titles
    }
    actions = []
    for key, title, body, comment in titles:
        active = bool(assessment.get(key))
        issues = open_issues[key]
        if active:
            if issues:
                for issue in issues:
                    if issue["body"].strip() == body.strip():
                        continue
                    if not dry_run:
                        _publish(
                            runner,
                            ["issue", "edit", str(issue["number"]), "--repo", repo,
                             "--body", body],
                        )
                    actions.append(
                        {"key": key, "action": "edit", "number": issue["number"]}
                    )
            else:
                if not dry_run:
                    _publish(
                        runner,
                        ["issue", "create", "--repo", repo, "--title", title, "--body", body],
                    )
                actions.append({"key": key, "action": "create", "title": title})
        else:
            for issue in issues:
                if not dry_run:
                    _publish(
                        runner,
                        ["issue", "close", str(issue["number"]), "--repo", repo,
                         "--comment", comment],
                    )
                actions.append({"key": key, "action": "close", "number": issue["number"]})
    for action in actions:
        log(f"corner health {action['key']}: {action['action']} {action.get('number', '')}".strip())
    if not actions:
        log("corner health: no alert changes")
    return {"actions": actions, "abnormal": bool(assessment.get("abnormal")),
            "rotation": bool(assessment.get("rotation"))}


def run(
    runner,
    *,
    repo,
    diagnostics_path,
    server=DEFAULT_SERVER,
    now=None,
    dry_run=False,
    log=print,
):
    try:
        raw = Path(diagnostics_path).read_text(encoding="utf-8")
        document = json.loads(raw)
    except (OSError, ValueError) as exc:
        log("corner health unavailable; alert state left unchanged")
        return EXIT_UNAVAILABLE
    assessment = assess(document, now=now)
    if assessment.get("available") is not True:
        log(
            "corner health unavailable ("
            + str(assessment.get("reason") or "unknown")
            + "); alert state left unchanged"
        )
        return EXIT_UNAVAILABLE
    snapshot = assessment.get("snapshot")
    if isinstance(snapshot, dict):
        line = (
            "corner health snapshot: "
            f"active_game={snapshot['active_game']} "
            f"switch_phase={snapshot['switch_phase']} "
            f"rotation_status={snapshot['rotation_status']} "
            f"rotation_reason={snapshot['rotation_reason']} "
            f"rotation_excluded={snapshot['rotation_excluded']} "
            f"toire_go_eligible={snapshot['rotation_toire_go_eligible']} "
            f"busy_states={snapshot['busy_states']} "
            f"queued_manual={snapshot['queued_manual']} "
            f"manual_pending={snapshot['manual_pending']} "
            f"new_corner_status={snapshot['new_corner_status']} "
            f"new_corner_game={snapshot['new_corner_game']} "
            f"new_corner_end_reason={snapshot['new_corner_end_reason']} "
            f"new_corner_start_failure={snapshot['new_corner_start_failure_code']} "
            f"new_corner_end_age_sec={snapshot['new_corner_end_age_sec']} "
            f"pending_corner={snapshot['pending_corner']} "
            f"pending_phase={snapshot['pending_phase']} "
            f"pending_age_sec={snapshot['pending_age_sec']} "
            f"last_result={snapshot['last_result_corner']}/{snapshot['last_result_status']} "
            f"last_result_age_sec={snapshot['last_result_age_sec']} "
            f"trpg_last={snapshot['trpg_outcome']}/{snapshot['trpg_vote_source']} "
            f"trpg_ledger={snapshot['trpg_ledger_present']}/{snapshot['trpg_ledger_readable']}/{snapshot['trpg_ledger_entries_count']} "
            f"trpg_poll_votes={snapshot['trpg_poll_votes_total']} "
            f"trpg_age_sec={snapshot['trpg_age_sec']} "
            f"trpg_state={snapshot['trpg_state_status']}/{snapshot['trpg_state_end_reason']} "
            f"next_corner={snapshot['next_corner']} "
            f"next_due_in_sec={snapshot['next_corner_due_in_sec']} "
            f"next_notice_age_sec={snapshot['next_corner_updated_age_sec']}"
        )
        if "kenbun_paused" in snapshot:
            line += f" kenbun_paused={snapshot['kenbun_paused']}"
        if "soren_state" in snapshot:
            line += (
                f" soren={snapshot['soren_state']}/{snapshot['soren_age_sec']}s"
                f" runner_alive={snapshot['soren_runner_alive']}"
            )
        if "soren_residual_status" in snapshot:
            line += (
                f" soren_resid={snapshot['soren_residual_status']}"
                f" resid_n={snapshot.get('soren_residual_n', -1)}"
                f" resid_med={snapshot.get('soren_residual_median', -1)}"
                f" resid_p90={snapshot.get('soren_residual_p90', -1)}"
                f" resid_max={snapshot.get('soren_residual_max', -1)}"
                f" resid_bmed={snapshot.get('soren_residual_bbox_median', -1)}"
                f" resid_rmed={snapshot.get('soren_residual_risk_median', -1)}"
                f" resid_age={snapshot.get('soren_residual_history_age_sec', -1)}s"
            )
        if "encoder_state" in snapshot:
            line += (
                f" encoder={snapshot['encoder_state']}"
                f" progress_age_sec={snapshot['encoder_progress_age_sec']}"
                f" fps={snapshot['encoder_fps']}"
                f" out_bytes={snapshot['encoder_output_bytes']}"
                f" bitrate_kbps={snapshot['encoder_bitrate_kbps']}"
                f" dup={snapshot['encoder_dup_frames']}"
                f" drop={snapshot['encoder_drop_frames']}"
                f" speed={snapshot['encoder_speed']}"
            )
        if "relay_egress_status" in snapshot:
            line += (
                f" relay={snapshot['relay_egress_status']}"
                f" conn={snapshot['relay_egress_connections']}"
                f" est={snapshot['relay_egress_established']}"
                f" txq={snapshot['relay_egress_tx_queue_bytes_total']}/{snapshot['relay_egress_tx_queue_bytes_max']}"
                f" retr={snapshot['relay_egress_retransmissions_total']}/{snapshot['relay_egress_retransmissions_max']}"
            )
        if "stream_noon_audit_decision" in snapshot:
            line += (
                f" noon_audit={snapshot['stream_noon_audit_decision']}"
                f"/{snapshot['stream_noon_audit_outcome']}"
                f"/{snapshot['stream_noon_audit_phase_source']}"
                f"/off{snapshot['stream_noon_audit_offset_diff_sec']}s"
                f"/age{snapshot['stream_noon_audit_age_sec']}s"
            )
        if "soren_bridge_anomaly" in snapshot:
            line += f" bridge_anomaly={snapshot['soren_bridge_anomaly']}"
        if "tsuitate_status" in snapshot:
            line += (
                f" tsuitate={snapshot['tsuitate_status']}"
                f" switch_error={snapshot['tsuitate_switch_error']}"
                f" settle_refusal={snapshot['tsuitate_settle_refusal']}"
            )
        if "prepare_summary" in snapshot:
            line += f" prepare={snapshot['prepare_summary']}"
        if "timetable_skips" in snapshot:
            line += f" timetable_skips={snapshot['timetable_skips']}"
        if "timetable_skips_omitted" in snapshot:
            line += f" timetable_skips_omitted={snapshot['timetable_skips_omitted']}"
        if "hanjuku_mirror" in snapshot:
            line += (
                f" hanjuku_mirror={snapshot['hanjuku_mirror']}"
                f" mirror_fps={snapshot['hanjuku_mirror_framerate']}"
            )
        log(line)
        if "host_metrics_sampler" in snapshot:
            log(f"host metrics sampler: {snapshot['host_metrics_sampler']}")
        if "stream_history" in snapshot:
            log(f"stream history snapshot: {snapshot['stream_history']}")
        if "soren_residual_breakdown" in snapshot:
            breakdown = snapshot["soren_residual_breakdown"]
            log(f"soren residual breakdown: {breakdown}")
            encoded = breakdown.translate(DEADLINE_DIGIT_ENCODE)
            log(f"soren residual breakdown encoded: {RESIDUAL_ENCODED_PREFIX}{encoded}")
        sample_status = snapshot.get("soren_residual_sample_status")
        if sample_status is not None and sample_status != "ok":
            log(
                "soren residual samples encoded: "
                f"{RESIDUAL_SAMPLE_SCHEMA} "
                f"status={sample_status}"
            )
        elif "soren_residual_sample_encoded" in snapshot:
            log(
                "soren residual samples encoded: "
                f"{RESIDUAL_SAMPLE_SCHEMA} "
                f"{snapshot['soren_residual_sample_window']} "
                f"data={snapshot['soren_residual_sample_encoded']}"
            )
        elif sample_status is not None:
            log(
                "soren residual samples encoded: "
                f"{RESIDUAL_SAMPLE_SCHEMA} "
                f"status={sample_status}"
            )
        if "deadline_audit_status" in snapshot:
            log(f"soren deadline audit: {snapshot['deadline_audit_status']}")
        if "deadline_incident" in snapshot:
            log(f"soren deadline incident: {snapshot['deadline_incident']}")
    try:
        sync_issues(
            runner,
            repo=repo,
            assessment=assessment,
            server=server,
            dry_run=dry_run,
            log=log,
        )
    except QueryError:
        log("corner health query failed; alert state left unchanged")
        return EXIT_UNAVAILABLE
    except PublishError:
        log("corner health alert could not be published")
        return EXIT_PUBLISH_FAILED
    return EXIT_OK


def gh_runner(args: Sequence[str]) -> str:
    completed = subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        raise GhError("gh failed")
    return completed.stdout


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="corner_health.py")
    parser.add_argument("--diagnostics", required=True)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--server", default=os.environ.get("GITHUB_SERVER_URL", DEFAULT_SERVER))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not args.repo or "/" not in args.repo:
        print("corner health requires --repo or GITHUB_REPOSITORY", file=sys.stderr)
        return EXIT_UNAVAILABLE
    return run(
        gh_runner,
        repo=args.repo,
        diagnostics_path=args.diagnostics,
        server=args.server,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    raise SystemExit(main())
