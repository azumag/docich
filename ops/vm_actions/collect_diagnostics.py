#!/usr/bin/env python3
"""Fixed read-only production runtime diagnostics collector.

Runs on the production VM from the deployed docich checkout (invoked only by
the owner-only VM gateway `diagnostics` operation with a fixed argv). It
observes soviet_now runtime state and prints one sanitized JSON document to
stdout. It never modifies production: no restarts, kills, cleanups, lock
removal, or writes of any kind.

Observed sources (all read-only):
  - tmp/state/*.pid pid files (+ specials from runtime_registry)
  - tmp/state/*.paused markers (supervisor pause gate)
  - tmp/state/worker_duplicates.json (supervisor duplicate report)
  - tmp/state/.ai_generation_locks/<lane>/owner lock files
  - tmp/state/ai_stats/YYYYMMDD.jsonl structured telemetry
  - tmp/state/improve_state.json, improve lock/monitor/retry/gate markers
  - deployed git HEADs (docich + intended soviet_now gitlink)
  - fixed Soren supervisor unit/pidfile/start-time and public script/FD-255
    fingerprints only; these do not attest already-defined Bash functions
  - one bounded owner-only Soren stream-title journal, projected to fixed enums,
    UTC time, SHA and two nonsecret ID presence booleans only
  - bounded tails of three fixed title-updater logs, classified in memory to
    reviewed outcomes only, plus the daily script's mode and fixed user/system
    unit states. Bodies, identities, URLs and arbitrary paths are never emitted;
    historical observations never attest a current failure or the same run
  - fixed, known temporary shared-object filename families under /tmp plus
    same-user /proc maps/fd references; only bounded counts/bytes/booleans are
    emitted, never filenames, PIDs, mappings or file contents
  - the latest staged storage maintenance evidence, projected to fixed
    stage/result/reason enums, apply mode and completion age only; paths,
    command output, sizes and filenames are never emitted
  - fixed-category storage attribution for OpenCode DB/WAL/SHM, Soren
    logs/tmp/runtime caches, run-soren-live browser profiles, the strategy
    archive (total plus a fixed
    plaintext/compressed format split: counts and bytes only, never
    filenames), Git metadata, and VOICEVOX;
    scans are bounded, never follow symlinks, and emit no paths or filenames
  - the fixed host metrics ring (the first of the reviewed candidate
    locations under <home>, docich#2578): host counters sampled once a minute onto the
    persistent root disk so the hour before a guest-OS hang (#2278) survives
    the reboot that follows it. Projected to fixed numeric fields, baked-in
    retention constants, the fixed unit-state mask and derived down-unit names
    only -- ring lines, paths and any other free text are never emitted, and
    unit names are never read from configuration.
  - a fixed-label Chromium process inventory (owner / type / count / CPU /
    RSS / age only; cmdline, URL, path and PID are never emitted) for #970
    browser attribution.
  - docich program/corner state under the production state_dir
    (game_switch.json, game-switch/requests/*.json, weather_corner.json, tsuitate_corner.json,
    yoso_corner.json, doushi_corner.json, lawsim_corner.json, retro_corner.json,
    paper_corner.json,
    paper_corner_manual.json, trading/presentation.json,
    trading/paper_improve_status.json, trading/paper_experiment_control.json,
    trading/paper_strategy_evaluation.json, trading/paper_improve_slots_status.json,
    trading/slots/<BASE>_<QUOTE>/{slot,paper_experiment_control,
    paper_strategy_evaluation}.json): lifecycle statuses, timestamps,
    counters and finite PAPER result totals only. Strategy identity, rules,
    announcement/script bodies, prompts and log bodies are
    never read out. FIFO output is limited to queued count and the head's
    fixed operation/target/age fields.
  - while the retro corner is actively running Hanjuku Hero, a bounded tail
    of Soren's speech debug log is parsed in memory for Hanjuku-only queue
    outcome counters. No log lines, queue names or speech text are emitted.
    Its current runtime's scene producer, worker and bounded event log are
    separately projected to fixed enums, counts and ages; facts and scene
    identities are never emitted.
  - while the retro corner is actively running Hanjuku Hero, a bounded tail of
    that runtime's own decision log, projected in memory to the fixed
    screen-kind vocabulary, allowlisted pad button names, counts, ages and the
    trailing identical-signature run, so a corner that keeps repeating one
    operation stays diagnosable. The same pass also projects fixed counters and
    ages for battle-occlusion, successor-capture, transition-frame and
    card-return audit evidence. Reasons, chart steps, names, hashes, runtime
    identifiers and log bodies are never read out.
  - run-soren-live/speedrun/hanjuku-speedrun/ timer, records, attempts.jsonl
    and attempts/*/{manifest,archive_state}.json, projected to fixed enums,
    counts, elapsed times and byte counts only. r2.env contributes lstat
    metadata only and is never opened. Runtime/attempt identifiers, paths,
    filenames and non-code strings are never emitted, and archive locks are
    never probed.
  - the owned channel-point prediction round (state_dir/hanjuku_predictions.json
    plus at most three bounded records under runtimes/<runtime_id>/): a fixed
    enum naming which external record is decisive when the round stops
    validating, the persisted retry delay, presence/readability booleans and the
    terminal-reason enum. Runtime/lease identifiers, frame hashes and record
    bodies are never emitted.
  - a bounded, redacted tail (last lines only) of the NetHack agent's own log
    (state_dir/logs/agent.log, written by supervise.run_callable_loop) so a
    corner that reaches gameplay but never acts stays diagnosable. No
    unrelated log body is read.
  - a bounded, redacted tail (last lines only) of the Soren bridge log
    (soren_root/tmp/soviet_local.log, or the newest
    soviet_local.log.hung-<stamp> left by a hung-log evacuation), emitted
    only while the bridge shows the #3154 stuck-live anomaly signature: the
    bridge pid is alive while game_state.json sits MOVE-frozen past the
    stuck window, or a JEV player_state has no board at all. Healthy runs
    emit no log body.
  - bounded, redacted captures of the committed NetHack runtime's tmux
    windows (window names, the birth/process window TTY, and the agent window)
    so a corner that is active but not progressing stays diagnosable. Never
    sends tmux input.
  - the committed NetHack tile supervisor manifest, projected to fixed
    lifecycle/mode/reason enums, generation match and age only. Ownership PIDs,
    process arguments, filesystem paths and raw failure details stay private.
  - Soren boundary/A-B wait markers the corners gate on
    (tmp/state/corner_boundary_*.json, ab_state.json, ab_games.jsonl,
    ab_candidate/): only presence, counts, enums and mtimes; strategy/hash
    bodies and environment values are never read out.
  - the shared comment/audio queue the corners also gate on
    (${COMMENT_QUEUE_DIR:-tmp/.comment_queue}): only comment_*.txt /
    comment_*.playing counts, a fixed reason enum and the oldest item's age.
    Item names, texts and the Soren .env are never read out.
  - Soren game-lifecycle pause provenance (tmp/state/game_lifecycle/
    request.json, ack.json and the four fixed pause-ownership records):
    only the fixed request/ack status enums, whether a handover is active,
    which of the four managed workers carry a proven lifecycle-owned pause,
    and the fixed waiting-for enum. Request ids, game names, generations,
    deadlines, paths and record bodies are never read out.
  - the PulseAudio sink-input list (`pactl list sink-inputs`, read-only) so a
    muted or silent BGM/SE playback stream is observable without an ad-hoc
    owner shell (#968). Only index, sink name, fixed media role, mute,
    corked-when-reported, volume percents and a fixed player category are
    emitted; PIDs, raw application names, module/client identifiers and stream
    property dumps are never emitted.
  - the registered chat_worker's own live environ (#882), restricted to a
    fixed 4-name allowlist (never the raw block, never any other name),
    projected through the already-reviewed
    docich.semantic_decision.diagnostics.describe(), which returns only
    backend/route/requested_model/credential-presence -- never a credential
    value; COMMENT_CLASSIFIER_BACKEND (the non-secret enum gate the docich
    classifier reads) is also reported as its plain, length-capped value. This is the one narrow, reviewed exception to "raw
    environment values are never read out" above: it is a fixed-shape
    projection of a handful of non-secret configuration strings and a
    presence boolean, the same bounded-projection contract every other
    source in this file already follows, never an environment dump.

Never emitted during normal diagnostics: secrets, tokens, raw environment,
prompt/generation bodies, HTTP headers, or file contents. Error previews are
truncated and redacted. The sole exception is an owner-prepared, short-lived
Soren91 manual evidence export: while its fixed state marker is active, this
collector returns only one bounded base64 chunk from the fixed export bundle
instead of normal diagnostics. That bundle itself is produced from a strict
Soren91 evidence allowlist for explicit manual review.

Usage: collect_diagnostics.py <soren_root>
Exit 0 with JSON on stdout on success; nonzero (no usable stdout) on crash,
in which case the gateway refuses fail-closed.
"""
import base64
import collections
import configparser
import datetime as dt
import fcntl
import hashlib
import json
import errno
import math
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROD_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD_ROOT / "src"))

from docich.runtime_backend import _pid_is_active, _process_is_zombie  # noqa: E402
from docich.stream_identity import is_docich_runner_args as _is_docich_stream_runner  # noqa: E402
from docich.bgm_owner import (  # noqa: E402
    BgmOwnerError as _BgmOwnerError,
    DOCICH_UNIT as _BGM_DOCICH_UNIT,
    SOREN_UNIT as _BGM_SOREN_UNIT,
    resolve_unit as _resolve_bgm_unit,
)
from docich.semantic_decision.diagnostics import describe as _describe_semantic_decision  # noqa: E402
from docich.hanjuku.state.regions import plan as _plan_region, owned_value, peek_owned_value  # noqa: E402
from docich.hanjuku_egg_reference import GENERAL_EGGS as _HANJUKU_GENERAL_EGGS  # noqa: E402
from docich.naming import RUNTIME_ID_PATTERN  # noqa: E402

import importlib.util as _importlib_util  # noqa: E402


def _load_registry():
    spec = _importlib_util.spec_from_file_location(
        "vm_runtime_registry", str(PROD_ROOT / "ops" / "vm_actions" / "runtime_registry.py")
    )
    module = _importlib_util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_founding_marker_rule():
    """The recovery guard's marker-ownership rule, shared instead of re-derived.

    Diagnostics report the same answer the guard acts on (#2345). A load
    failure must not fail the whole diagnostics operation, so it degrades to
    "unknown" rather than to a wrong answer.
    """
    try:
        spec = _importlib_util.spec_from_file_location(
            "recover_soren_game_rule", str(PROD_ROOT / "ops" / "vm_actions" / "recover_soren_game.py")
        )
        module = _importlib_util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.founding_marker_is_current
    except Exception:
        # Diagnostics must never fail closed here: an unavailable rule degrades
        # the two derived fields to null instead of failing the operation.
        return None


_REG = _load_registry()
_FOUNDING_MARKER_IS_CURRENT = _load_founding_marker_rule()
DIAG_WINDOW_SEC = _REG.DIAG_WINDOW_SEC
DUPLICATES_FRESH_SEC = _REG.DUPLICATES_FRESH_SEC
KNOWN_LANES = _REG.KNOWN_LANES
LANE_GUARD_SUFFIXES = _REG.LANE_GUARD_SUFFIXES
KNOWN_INFRA_PIDFILES = _REG.KNOWN_INFRA_PIDFILES
MAX_COMPONENTS = _REG.MAX_COMPONENTS
MAX_ERROR_PREVIEW_LEN = _REG.MAX_ERROR_PREVIEW_LEN
MAX_JSON_BYTES = _REG.MAX_JSON_BYTES
# The gateway reads this document over SSH with a 64 KiB stdout cap and then
# re-serializes it under a 64 KiB cap after adding its own metadata; exceeding
# either fails the whole diagnostics operation closed. Detail reductions aim at
# the softer MAX_JSON_BYTES target, and only the last-resort reductions below
# fall back to this hard ceiling. The ceiling is a guarantee, not a target: the
# final step of ``_diagnostics_budget`` drops whole sections until the envelope
# is under it, so the collector never returns a document the gateway rejects.
HARD_JSON_BYTES = 56 * 1024
# Heaviest-first drop order for the hard ceiling. ``corners`` is the largest
# remaining block (measured 23,374 B of a 50,280 B production envelope, #2533),
# so it goes first; the later entries only matter for a payload that is still
# over the ceiling once the corner projections are gone. ``host_metrics`` is
# deliberately last: it is the #2578 forensic evidence for the hour before a
# guest-OS hang (#2278), it cannot be reconstructed after the reboot, and the
# softer MAX_JSON_BYTES path already sheds half its sample list before any
# whole-section drop, so it yields only after every other section is gone.
_HARD_DROP_ORDER = ("corners", "ai", "workers", "nethack_history",
                    "soren91_drop_profile", "host_metrics")
# Sections that survive every ceiling reduction (#2805). ``corners`` is the
# first whole section dropped and every 予想王 input lives inside it, so while
# the production envelope stays above the ceiling the 予想王 ledger can only be
# observed from a run that happened to fit. ``prediction`` duplicates the same
# already-bounded dicts under a key the whole-section drops never take away.
_HARD_KEEP = ("meta", "prediction", "lawsim", "severity_triggers")
# Fixed tokens that let a reduced ``hanjuku_tactical`` section still say why
# its detail is missing (live status otherwise collapses every cause into
# ``output_omitted``: g1163 2026-11-14 13:38 could not tell a stopped game
# loop from a bot that had not written its record).
_HANJUKU_DETAIL_STATUSES = frozenset({
    "ok", "stale", "unavailable", "unsupported_chapter", "identity_changed",
})
_HANJUKU_DETAIL_REASONS = frozenset({
    "record_not_ready", "record_unbound", "identity_mismatch", "terminal",
    "unsupported_policy", "record_stale",
})
# Production thresholds of the 予想王 boards, kept in sync with
# ``docich.prediction_leaderboard.DEFAULT_MIN_ROUNDS`` /
# ``DEFAULT_MIN_PARTICIPATIONS``: the yoso adapter passes no ``--min-rounds`` or
# ``--min-participations`` override, so the defaults are the deployed values.
# The collector runs against a fixed argv and does not import the docich package.
_PREDICTION_MIN_ROUNDS = 3
_PREDICTION_MIN_PARTICIPATIONS = 1
MAX_JSONL_SCAN_BYTES = _REG.MAX_JSONL_SCAN_BYTES
MAX_JSONL_SCAN_LINES = _REG.MAX_JSONL_SCAN_LINES
MAX_RECENT_EVENTS = _REG.MAX_RECENT_EVENTS
MAX_UNREGISTERED = _REG.MAX_UNREGISTERED
QUEUE_STALE_SEC = _REG.QUEUE_STALE_SEC
WORKERS = _REG.WORKERS
default_pid_relpath = _REG.default_pid_relpath
required_workers = _REG.required_workers

RATE_LIMIT_RC = "79"
CHAIN_SUMMARY_MAX_COUNT = 1000
CHAIN_SUMMARY_RE = re.compile(
    r"\Avrl=(0|[1-9][0-9]{0,3});vda=(0|[1-9][0-9]{0,3});nfs=([01]);"
    r"term=(winner|all_failed|queue_giveup|gate_giveup)\Z"
)
QUEUE_GIVEUP_DETAIL_MAX_WAIT_SEC = 86400
QUEUE_GIVEUP_DETAIL_HOLDERS = (
    "radio_prepass",
    "radio_main",
    "news",
    "jiji",
    "celebration",
    "other",
    "unknown",
)
QUEUE_GIVEUP_DETAIL_RE = re.compile(
    r"\Await=(0|[1-9][0-9]{0,4});holder="
    r"(radio_prepass|radio_main|news|jiji|celebration|other|unknown)\Z"
)
QUEUE_ACQUIRED_DETAIL_MAX_WAIT_SEC = 86400
QUEUE_ACQUIRED_DETAIL_LANES = ("comment", "radio", "improve", "other")
QUEUE_ACQUIRED_DETAIL_RE = re.compile(
    r"\Await=(0|[1-9][0-9]{0,5});lane=(comment|radio|improve|other)\Z"
)
RADIO_GENERATION_RE = re.compile(r"\Arg[0-9]+-[0-9]+-[0-9]+\Z")
RADIO_GENERATION_MAX_GROUPS = 512
RADIO_GENERATION_MAX_STAGE_SEC = 86400
BUDGET_EXHAUSTED_DETAIL_COMPONENTS = ("radio_prepass", "radio_main")
BUDGET_EXHAUSTED_DETAIL_MAX_COUNT = 99
BUDGET_EXHAUSTED_DETAIL_MAX_LAST_BUDGET_SEC = 240
BUDGET_EXHAUSTED_DETAIL_RE = re.compile(
    r"\Aexec=(0|[1-9][0-9]?);skip=(0|[1-9][0-9]?);"
    r"last_budget=(0|[1-9][0-9]{0,2});rem=0\Z"
)
AI_COMPONENTS = (
    "radio_prepass",
    "radio_main",
    "news_spam_check",
    "comment",
    "improvement",
    "other",
)
TMP_SO_ROOT = Path("/tmp")
TMP_SO_PATTERNS = (
    re.compile(r"^\..+-00000000\.so\Z"),
    re.compile(r"^\.bun-[A-Za-z0-9._-]+\.so\Z"),
)
TMP_SO_STALE_SEC = 6 * 60 * 60
TMP_SO_MAX_CANDIDATES = 4096
TMP_SO_MAX_PROC_FDS = 50000

STORAGE_MAX_ENTRIES = 100000
# run-soren-live keeps one directory per generation; bound the generation
# enumeration separately from the per-profile entry budget (docich#6092).
STORAGE_MAX_GENERATIONS = 4096
# File-stage retention status projection (azumag/docich#3140). The helper
# writes only these fixed fields; anything else is dropped, so a compromised
# or future status file can never widen the diagnostics payload.
SESSION_FILE_STATUS_SCHEMA = 1
SESSION_FILE_MAX_AGE_SEC = 3 * 60 * 60
SESSION_FILE_ENUMS = {
    "status": {"completed", "failed", "gate_timeout"},
    "mode": {"dry-run", "apply"},
    "reason": {
        "ok", "gate_timeout", "invalid_batch", "invalid_gate_wait",
        "invalid_mode", "state_required", "manifest_required",
        "state_in_store", "manifest_in_store", "state_unreadable",
        "state_invalid", "state_policy_mismatch", "state_write",
        "manifest_invalid", "manifest_write", "plan_mismatch",
        "source_changed", "unsafe_entry", "tree_scan", "tree_scan_limit",
        "top_scan_limit", "io_error",
    },
}
SESSION_FILE_NUMBERS = (
    "completed_at", "cutoff_seconds", "entries_planned",
    "entries_confirmed", "entries_selected", "bytes_planned",
    "bytes_removed",
)
SESSION_FILE_BOOLEANS = ("auto_apply", "truncated", "state_written")
# Staged storage reclaim evidence (docich#6851). The reviewed helper writes only
# fixed stage/result/reason enums through record_storage_stage_evidence.py; the
# collector revalidates the same closed vocabulary before exposing it.
STORAGE_RECLAIM_REPORT = Path("/tmp/docich-storage-reclaim-staged.json")
STORAGE_RECLAIM_MAX_BYTES = 4096
STORAGE_RECLAIM_STALE_SEC = 24 * 60 * 60
STORAGE_RECLAIM_STAGES = frozenset({
    "journal_vacuum", "apt_clean", "snap_disabled", "snapd_cache",
    "docker_prune", "logrotate_install", "logrotate_run",
    "sys_tmp_test_artifacts",
})
STORAGE_RECLAIM_RESULTS = frozenset({"ok", "failed"})
STORAGE_RECLAIM_REASONS = frozenset({
    "none", "sudo_denied", "command_failed", "not_present", "skipped",
})
STORAGE_RECLAIM_RUN_RE = re.compile(r"[0-9]{1,20}-[0-9]{1,2}\Z")
# Fixed on-disk formats of the strategy permanent archive (by_hash). "plain" is
# what the soviet_now readers open today; "compressed" is what a reviewed
# reclaim step may produce once every reader can fall back to it. Bounded
# growth of this archive is judged by these two numbers only.
STRATEGY_ARCHIVE_FORMATS = (
    ("plain", ".py"),
    ("compressed", ".py.gz"),
)
OPENCODE_ATTRIBUTION_WINDOW_SEC = 24 * 60 * 60
OPENCODE_ATTRIBUTION_QUERY_TIMEOUT_SEC = 2.0
OPENCODE_CALLER_BUCKETS = (
    "radio_prepass",
    "radio_main",
    "corner",
    "comment",
    "improvement",
    "soren91",
    "probe",
    "other",
)
OPENCODE_CALLER_TITLES = {
    f"docich:{bucket}": bucket for bucket in OPENCODE_CALLER_BUCKETS
}


TWITCH_OAUTH_STATUSES = frozenset({
    "ok", "not_configured", "reauth_required", "network_error",
    "validate_unavailable", "token_endpoint_unavailable", "token_response_invalid",
    "env_unreadable", "token_format_rejected", "new_token_not_broadcaster",
    "new_token_missing_scopes", "new_token_token_invalid", "io_error",
    "consent_denied", "state_missing", "state_mismatch_or_expired",
    "client_credentials_missing", "refresh_token_missing",
})
TWITCH_OAUTH_SCOPES = frozenset({
    "channel:manage:broadcast", "chat:edit", "chat:read", "user:write:chat",
    "clips:edit", "channel:manage:polls", "channel:manage:predictions",
    "channel:read:goals",
})
KICK_OAUTH_STATUSES = frozenset({
    "ok", "not_configured", "reauth_required", "network_error",
    "validate_unavailable", "token_endpoint_unavailable", "token_response_invalid",
    "env_unreadable", "token_format_rejected", "new_token_not_broadcaster",
    "new_token_missing_scopes", "new_token_token_invalid",
    "new_token_token_inactive", "new_token_not_user_token",
    "new_token_principal_unreadable", "io_error",
    "consent_denied", "state_missing", "state_mismatch_or_expired",
    "client_credentials_missing", "client_id_missing", "refresh_token_missing",
})
KICK_OAUTH_SCOPES = frozenset({
    "channel:read", "channel:write",
})
KICK_OAUTH_BROADCASTER_RE = re.compile(r"\A[1-9][0-9]{0,18}\Z")


def _twitch_oauth_timestamp(value):
    """Normalize a producer timestamp, never forward arbitrary source text."""
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|\+00:00)", value):
        return None, None
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.isoformat(timespec="seconds"), stamp.timestamp()
    except (ValueError, OverflowError, OSError):
        return None, None


def _collect_oauth_status(now, subdir, statuses, scopes):
    """Read only the fixed status record, not credentials or live OAuth APIs.

    These are historical producer observations, not evidence that a token is
    currently valid/expired. Error records intentionally have no expiry facts.
    """
    result = {"present": False, "readable": False, "status": "unknown",
              "action": None, "checked_at": None, "expires_at": None,
              "age_sec": None, "checked_at_future": None,
              "missing_scopes": [], "missing_scopes_known": False}
    fd = directory = None
    try:
        fd, directory, before = _stream_title_open_fixed(
            _program_state_dir(), (subdir, "status.json"))
        result["present"] = True
        if before.st_size > 4096:
            return result
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(4097)
        after = os.fstat(fd)
        named = os.stat("status.json", dir_fd=directory, follow_symlinks=False)
        if (len(raw) > 4096
                or _stream_title_file_identity(before) != _stream_title_file_identity(after)
                or _stream_title_file_identity(after) != _stream_title_file_identity(named)):
            return result
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return result
        result["readable"] = True
        status = data.get("status")
        if isinstance(status, str) and status in statuses:
            result["status"] = status
        action = data.get("action")
        if isinstance(action, str) and action in {"authorized", "refreshed", "no_change"}:
            result["action"] = action
        result["checked_at"], checked = _twitch_oauth_timestamp(data.get("checked_at"))
        result["expires_at"], _ = _twitch_oauth_timestamp(data.get("expires_at"))
        if checked is not None:
            result["checked_at_future"] = checked > now
            if checked <= now:
                result["age_sec"] = min(int(now - checked), 2**31 - 1)
        missing = data.get("missing_scopes")
        if (isinstance(missing, list) and len(missing) <= len(scopes)
                and all(isinstance(s, str) and s in scopes for s in missing)):
            result["missing_scopes"] = sorted(set(missing))
            result["missing_scopes_known"] = True
        broadcaster = data.get("broadcaster_user_id")
        if isinstance(broadcaster, str) and KICK_OAUTH_BROADCASTER_RE.fullmatch(broadcaster):
            result["broadcaster_user_id"] = broadcaster
    except FileNotFoundError:
        pass
    except (OSError, ValueError, RecursionError, _StreamTitleUnsafe):
        result["present"] = True
    finally:
        if fd is not None:
            os.close(fd)
        if directory is not None:
            os.close(directory)
    return result


def _collect_twitch_oauth(now):
    return _collect_oauth_status(now, "twitch_oauth", TWITCH_OAUTH_STATUSES, TWITCH_OAUTH_SCOPES)


def _collect_kick_oauth(now):
    return _collect_oauth_status(now, "kick_oauth", KICK_OAUTH_STATUSES, KICK_OAUTH_SCOPES)


def _collect_soren_deadline_audit(soren, now):
    """Tiny liveness projection for the #5725 scanner; no paths or event text."""
    path = (Path(soren) / "tmp" / "state" / "soren_deadline_audit"
            / "soren_deadline_audit.json")
    present, readable, data = _load_state_file(path)
    result = {"present": present, "readable": readable}
    if not readable:
        return result
    seen = data.get("seen")
    if isinstance(seen, list):
        result["tracked_events"] = min(len(seen), 500)
    last = data.get("last_scan")
    if not isinstance(last, dict):
        return result
    scan = {}
    at = _finite_number(last.get("at"))
    if at is not None and 0 <= at <= now + 60:
        scan["at"] = int(at)
        scan["age_sec"] = max(0, int(now - at))
    status = last.get("status")
    if status in {"ok", "missing_log", "unreadable_log", "scan_error"}:
        scan["status"] = status
    for key in ("confirmed", "recorded", "reported", "duplicates", "ignored", "errors"):
        value = last.get(key)
        if type(value) is int and 0 < value <= 100000:
            scan[key] = value
    if scan:
        result["last_scan"] = scan
    return result


def _collect_opencode_retention(soren, now):
    """Project only bounded enums/numbers; never forward exception or DB text."""
    OPENCODE_RETENTION_TIMER = _REG.OPENCODE_RETENTION_TIMER
    OPENCODE_RETENTION_MAX_AGE_SEC = _REG.OPENCODE_RETENTION_MAX_AGE_SEC
    result = {}
    # Fixed enums emitted by lib/opencode_db_retention.py; unknown values
    # degrade to "unknown" and raw text is never forwarded.
    reason_values = {"ok", "deadline", "insufficient_space", "space_unknown", "checkpoint_busy",
                     "unsafe_journal_mode", "sqlite_busy", "sqlite_error", "filesystem_or_input", "interrupted",
                     "insufficient_memory", "memory_unknown",
                     "wal_limit_unavailable", "bounded_prune_committed", "bounded_prune_io_error",
                     "sparse_unsupported", "sparse_lock_required", "sparse_identity_changed",
                     "sparse_deadline", "sparse_alignment", "sparse_filesystem_unsupported", "sparse_fd_required"}
    enums = {
        "status": {"running", "completed", "gate_timeout", "disabled", "deferred", "failed"},
        "reason": reason_values,
        "compact_storage": {"disk", "memory"},
        "stage": {"preflight", "delete", "compact_copy", "compact_writeback", "checkpoint", "vacuum", "done",
                  "compact_deferred", "sparse_reclaim", "sparse_reclaimed"},
        "compact_defer_reason": reason_values,
        "preflight_phase": {"input", "budget", "connect", "busy_timeout", "temp_store", "synchronous",
                            "locking_mode", "begin_exclusive", "commit_exclusive", "journal_mode",
                            "checkpoint", "pages", "eligible_count", "delete_budget", "complete"},
        "prune_mode": {"bounded_wal"},
        "recovery_action": {"inspect_io_or_add_capacity"},
    }
    numbers = ("started_at", "completed_at", "retention_days", "deleted_sessions", "eligible_sessions",
               "before_bytes", "after_bytes", "available_before_bytes", "available_after_bytes",
               "compact_bytes", "page_size", "page_count", "freelist_count",
               "selected_sessions", "remaining_sessions", "prune_batches", "wal_limit_bytes",
               "skipped_batches", "skipped_sessions",
               "sqlite_error_code", "sqlite_extended_error_code",
               "sparse_scanned_bytes", "sparse_allocated_before_bytes",
               "sparse_allocated_after_bytes", "sparse_reclaimed_bytes")
    booleans = ("bounded_prune_blocked", "sparse_complete")
    for label, filename in (("attempt", "opencode_db_retention.json"),
                            ("default", "opencode_retention_default.json"),
                            ("worker", "opencode_retention_worker.json")):
        path = Path(soren) / "tmp/state" / filename
        item = {"present": False, "readable": False}
        try:
            st = path.lstat()
            item["present"] = True
            if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
                result[label] = item
                continue
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, encoding="utf-8") as handle:
                opened = os.fstat(handle.fileno())
                if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
                    raise ValueError()
                data = json.loads(handle.read(4097))
            if not isinstance(data, dict):
                raise ValueError()
            item["readable"] = True
            for key, allowed in enums.items():
                value = data.get(key)
                if isinstance(value, str):
                    item[key] = value if value in allowed else "unknown"
            for key in numbers:
                value = data.get(key)
                if type(value) is int and 0 <= value < 2**63:
                    item[key] = value
            for key in booleans:
                value = data.get(key)
                if type(value) is bool:
                    item[key] = value
            stamp = item.get("completed_at", item.get("started_at"))
            if stamp is not None:
                item["age_sec"] = max(0, int(now - stamp))
                item["stale"] = stamp > now + 60 or now - stamp > OPENCODE_RETENTION_MAX_AGE_SEC
        except (OSError, ValueError):
            pass
        result[label] = item
    result["timer"] = {"unit": OPENCODE_RETENTION_TIMER}
    for action, field in (("is-active", "active"), ("is-enabled", "enabled")):
        try:
            env = {**os.environ, "XDG_RUNTIME_DIR": "/run/user/%d" % os.getuid()}
            proc = subprocess.run(["systemctl", "--user", action, "--quiet", OPENCODE_RETENTION_TIMER],
                                  capture_output=True, timeout=2, env=env)
            result["timer"][field] = proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            result["timer"][field] = None
    return result


def _storage_allocated_bytes(st):
    blocks = getattr(st, "st_blocks", None)
    if isinstance(blocks, int) and blocks >= 0:
        return blocks * 512
    return max(0, int(getattr(st, "st_size", 0) or 0))


def _storage_base_result():
    return {
        "present": False,
        "scan_complete": True,
        "count": 0,
        "allocated_bytes": 0,
        "symlink_entries": 0,
        "hardlink_duplicates": 0,
    }


def _storage_remaining_usage(total, parts):
    """Derived remainder of disjoint fixed parts of one measured tree.

    ``parts`` must be non-overlapping children (or the db family at the root)
    of ``total``. The result is clamped at zero so a scan that lost entries
    cannot manufacture negative bytes. Completeness is true only when the
    total and every part completed, so the caller can tell a real zero from a
    partial scan.
    """
    complete = isinstance(total, dict) and total.get("scan_complete") is True
    remaining = _storage_base_result()
    remaining["present"] = bool(isinstance(total, dict) and total.get("present"))
    count = int(total.get("count", 0)) if isinstance(total, dict) else 0
    allocated = int(total.get("allocated_bytes", 0)) if isinstance(total, dict) else 0
    for part in parts:
        if not isinstance(part, dict) or part.get("scan_complete") is not True:
            complete = False
            continue
        count -= int(part.get("count", part.get("present_count", 0)) or 0)
        allocated -= int(part.get("allocated_bytes", 0) or 0)
    remaining["scan_complete"] = complete
    remaining["count"] = max(0, count)
    remaining["allocated_bytes"] = max(0, allocated)
    return remaining


def _storage_tree_usage(path, *, max_entries=STORAGE_MAX_ENTRIES, entry_observer=None):
    path = Path(path)
    result = _storage_base_result()
    try:
        root_st = os.lstat(path)
    except FileNotFoundError:
        return result
    except OSError:
        result["scan_complete"] = False
        return result

    result["present"] = True
    seen = set()

    def account(st):
        key = (int(st.st_dev), int(st.st_ino))
        result["count"] += 1
        if key in seen:
            result["hardlink_duplicates"] += 1
            return 0
        seen.add(key)
        allocated = _storage_allocated_bytes(st)
        result["allocated_bytes"] += allocated
        return allocated

    account(root_st)
    if stat.S_ISLNK(root_st.st_mode):
        result["symlink_entries"] += 1
        result["scan_complete"] = False
        return result
    if not stat.S_ISDIR(root_st.st_mode):
        if not stat.S_ISREG(root_st.st_mode):
            result["scan_complete"] = False
        return result

    stack = [(path, None, True)]
    while stack:
        current, current_shape, is_root = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            result["scan_complete"] = False
            continue
        try:
            with entries:
                for entry in entries:
                    if result["count"] >= max_entries:
                        result["scan_complete"] = False
                        return result
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        result["scan_complete"] = False
                        continue
                    allocated = account(st)
                    shape = current_shape
                    if entry_observer is not None:
                        try:
                            shape = entry_observer(entry, st, shape, is_root, allocated)
                        except Exception:
                            result["scan_complete"] = False
                    if stat.S_ISLNK(st.st_mode):
                        result["symlink_entries"] += 1
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append((Path(entry.path), shape, False))
        except OSError:
            result["scan_complete"] = False
    return result


def _storage_file_usage(path):
    path = Path(path)
    result = _storage_base_result()
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return result
    except OSError:
        result["scan_complete"] = False
        return result

    result["present"] = True
    result["count"] = 1
    result["allocated_bytes"] = _storage_allocated_bytes(st)
    if stat.S_ISLNK(st.st_mode):
        result["symlink_entries"] = 1
        result["scan_complete"] = False
    elif not stat.S_ISREG(st.st_mode):
        result["scan_complete"] = False
    return result


def _storage_suffix_usage(path, formats, *, max_entries=STORAGE_MAX_ENTRIES):
    """Bounded, identity-free per-format accounting for one fixed tree.

    Emits only counts and allocated bytes per fixed suffix (never a filename,
    a path or file content), so an archive whose on-disk format is being
    changed by a reviewed reclaim step stays observable. The scan mirrors
    ``_storage_tree_usage``: bounded by ``max_entries``, symlinks are never
    followed, and hardlinked inodes are charged once. Any doubt marks the
    result incomplete instead of silently reporting a partial total.
    """
    path = Path(path)
    result = {
        "present": False,
        "scan_complete": True,
        "max_entries": int(max_entries),
        "formats": {name: {"count": 0, "allocated_bytes": 0} for name, _suffix in formats},
    }
    suffixes = tuple(formats)
    try:
        root_st = os.lstat(path)
    except FileNotFoundError:
        return result
    except OSError:
        result["scan_complete"] = False
        return result

    result["present"] = True
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        result["scan_complete"] = False
        return result

    seen = set()
    scanned = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if scanned >= max_entries:
                        result["scan_complete"] = False
                        return result
                    scanned += 1
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        result["scan_complete"] = False
                        continue
                    if stat.S_ISLNK(st.st_mode):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(Path(entry.path))
                        continue
                    if not stat.S_ISREG(st.st_mode) or not any(
                        entry.name.endswith(suffix) for _name, suffix in suffixes
                    ):
                        continue
                    key = (int(st.st_dev), int(st.st_ino))
                    if key in seen:
                        continue
                    seen.add(key)
                    for name, suffix in suffixes:
                        if entry.name.endswith(suffix):
                            bucket = result["formats"][name]
                            bucket["count"] += 1
                            bucket["allocated_bytes"] += _storage_allocated_bytes(st)
        except OSError:
            result["scan_complete"] = False
    return result


def _storage_run_soren_live_profiles_usage(runtimes, *, max_entries=STORAGE_MAX_ENTRIES):
    """Bounded accounting for ``runtimes/g*/ *-browser-profile`` cache dirs.

    This is the docich#6092 growth category: per-generation Chromium
    user-data dirs under the run-soren-live state root. Only directories whose
    name is exactly ``browser-profile`` or ends in ``-browser-profile`` are
    measured; ``hanjuku_frames`` evidence and every other runtime artifact
    stay out of the count. Symlinks are never followed (a descendant symlink
    is counted as an entry but not traversed, matching ``_storage_tree_usage``),
    hardlinked inodes are charged once, and any doubt marks the scan
    incomplete instead of reporting a partial total as complete.
    """
    runtimes = Path(runtimes)
    result = _storage_base_result()
    try:
        root_st = os.lstat(runtimes)
    except FileNotFoundError:
        return result
    except OSError:
        result["scan_complete"] = False
        return result

    result["present"] = True
    if stat.S_ISLNK(root_st.st_mode):
        result["symlink_entries"] += 1
        result["scan_complete"] = False
        return result
    if not stat.S_ISDIR(root_st.st_mode):
        result["scan_complete"] = False
        return result

    seen = set()

    def account(st):
        key = (int(st.st_dev), int(st.st_ino))
        result["count"] += 1
        if key in seen:
            result["hardlink_duplicates"] += 1
            return
        seen.add(key)
        result["allocated_bytes"] += _storage_allocated_bytes(st)

    stack = []
    scanned_children = 0
    generations = 0
    try:
        with os.scandir(runtimes) as generation_entries:
            for generation in generation_entries:
                if generations >= STORAGE_MAX_GENERATIONS:
                    result["scan_complete"] = False
                    break
                generations += 1
                if RUNTIME_ID_PATTERN.fullmatch(generation.name) is None:
                    continue
                try:
                    generation_st = generation.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                except OSError:
                    result["scan_complete"] = False
                    continue
                if stat.S_ISLNK(generation_st.st_mode):
                    result["symlink_entries"] += 1
                    result["scan_complete"] = False
                    continue
                if not stat.S_ISDIR(generation_st.st_mode):
                    result["scan_complete"] = False
                    continue
                try:
                    with os.scandir(generation.path) as children:
                        for child in children:
                            if scanned_children >= max_entries:
                                result["scan_complete"] = False
                                return result
                            scanned_children += 1
                            name = child.name
                            if not (name == "browser-profile" or name.endswith("-browser-profile")):
                                continue
                            try:
                                child_st = child.stat(follow_symlinks=False)
                            except FileNotFoundError:
                                continue
                            except OSError:
                                result["scan_complete"] = False
                                continue
                            if stat.S_ISLNK(child_st.st_mode):
                                # A profile root that is itself a link cannot be
                                # enumerated safely; count it and mark partial.
                                account(child_st)
                                result["symlink_entries"] += 1
                                result["scan_complete"] = False
                                continue
                            if not stat.S_ISDIR(child_st.st_mode):
                                result["scan_complete"] = False
                                continue
                            account(child_st)
                            stack.append(Path(child.path))
                except OSError:
                    result["scan_complete"] = False
                    continue
    except OSError:
        result["scan_complete"] = False
        return result

    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if result["count"] >= max_entries:
                        result["scan_complete"] = False
                        return result
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        result["scan_complete"] = False
                        continue
                    account(st)
                    if stat.S_ISLNK(st.st_mode):
                        result["symlink_entries"] += 1
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(Path(entry.path))
        except OSError:
            result["scan_complete"] = False
    return result


def _storage_db_family(db_path):
    db_path = Path(db_path)
    entries = {
        "db": _storage_file_usage(db_path),
        "wal": _storage_file_usage(Path(str(db_path) + "-wal")),
        "shm": _storage_file_usage(Path(str(db_path) + "-shm")),
    }
    return {
        "scan_complete": all(item["scan_complete"] for item in entries.values()),
        "present_count": sum(1 for item in entries.values() if item["present"]),
        "allocated_bytes": sum(item["allocated_bytes"] for item in entries.values()),
        **entries,
    }


SYS_TMP_FIXED_SHAPES = (
    "devin_overflow",
    "evaluation_artifact",
    "test_artifact",
    "reproducible_env",
    "pytest_run",
    "git_worktree",
    "worktree_rescue",
    "agent_ops_file",
    "agent_log_file",
    "runtime_probe_file",
    "runtime_probe_dir",
    "agent_ops_dir",
    "cache_file",
    "cache_dir",
    "visual_eval_evidence",
    "runtime_evidence_file",
    "runtime_evidence_dir",
    "agent_workspace_dir",
    "runtime_scratch_dir",
    "other_dir",
    "other_file",
    "symlink",
)
SYS_TMP_OVERFLOW_ROOT_RE = re.compile(r"devin-overflows-[A-Za-z0-9_.=-]+\Z")
SYS_TMP_TEST_ARTIFACT_RE = re.compile(
    r"(?:(?:vmops-gw|vmops-config|playwright_chromiumdev_profile)-[A-Za-z0-9_.=-]+"
    r"|(?:broadcast-yield-test|docich-shared-overlay)-[A-Za-z0-9]{6})\Z")
# Exact private working directories created by reviewed runtime/helper code.
# They are not long-term stores; an idle unreferenced copy has no production
# consumer. The suffix widths mirror mktemp/tempfile exactly.
# retro-smoke stays excluded because its default output is user-facing evidence.
SYS_TMP_RUNTIME_SCRATCH_DIR_RE = re.compile(
    r"(?:(?:soren-english-tts|soren-bilingual-tts)\.[A-Za-z0-9]{6}"
    r"|(?:eloop_radio_factcheck|eloop_news_self|eloop_jiji_result|"
    r"eloop_radio_mixed_repair|eloop_radio_candidate|eloop_radio_parse)_[A-Za-z0-9]{8}"
    r"|(?:docich-free-strategy-smoke|docich-tts|docich-chat|docich-radio|"
    r"docich-overlay)-[a-z0-9_]{8})\Z")
SYS_TMP_REPRODUCIBLE_RE = re.compile(
    r"(?:sudachi-venv|pytest-[A-Za-z0-9_.=-]*venv[A-Za-z0-9_.=-]*|docich-pr[0-9]+-inspect)\Z")
SYS_TMP_EVAL_DIR_RE = re.compile(
    r"(?:tsuitate-exp|tsuitate-variant-labs|tsuitate-independent-eval|tsuitate-ab|"
    r"tsuitate-eval-[0-9]{8}(?:-verify)?|tsuitate-candidates(?:-[0-9]{8})?|"
    r"tsuitate-variants|tsuitate-brains|tsuitate-grid|"
    r"tsuitate-history-[0-9]{8}-(?:snapshot|recent[0-9]+)|"
    r"tsuitate-v[0-9]+-candidates-[0-9]{8}|tsuitate-ab-results-final)\Z")
SYS_TMP_EVAL_FILE_RE = re.compile(
    r"(?:ab|exp|lab|tsuitate-(?:ab|eval|lab|independent|fixedlab)|"
    r"tsuitate-v[0-9]+-replaylab|devin-(?:eval|lab)|"
    r"dsh-(?:ab|v[0-9]+-lab|verify-lab)|"
    r"eval-(?:v[0-9]+-(?:final|current)|time-test))[A-Za-z0-9_.=-]*"
    r"\.(?:json|pkl)(?:\.gz)?\Z")
SYS_TMP_PYTEST_RUN_RE = re.compile(r"pytest-of-[A-Za-z0-9_.=-]+\Z")
SYS_TMP_WORKTREE_RESCUE_RE = re.compile(r"worktree-rescue-[A-Za-z0-9_.=-]+\Z")
# Agent-operated hosts accumulate small issue/PR/scan scratch files in /tmp.
# These fixed prefixes are useful as a storage family, but the filenames stay
# local to the scanner and never enter diagnostics.
SYS_TMP_AGENT_OPS_FILE_RE = re.compile(
    r"(?:issue[-_]?[0-9]+(?:[-_a-z0-9]+)?\.(?:json|md)"
    r"|pr(?:[0-9]+[-_]body|[-_][a-z0-9_-]+[-_]body|[-_]body[-_a-z0-9]+)\.md"
    r"|(?:scan|pr-scan)(?:[-_a-z0-9]+)?[-.](?:out|err)"
    r"|open-issues(?:-digest)?\.(?:jsonl|graphql|err)"
    r"|docich_issues?\.json"
    r"|docich-issue-[0-9]+(?:[-_a-z0-9]+)?\.json"
    r"|pr[0-9]+(?:-[A-Za-z0-9_.=-]+)?\.(?:diff|patch)"
    r"|repo-probe\.txt"
    r"|i[0-9]+\.json"
    r"|devin-(?:export|tsuitate-export)(?:-[A-Za-z0-9_.=-]+)?\.json"
    r"|gh-runs-[A-Za-z0-9_.=-]+\.json"
    r"|docich-candidate-issues\.json"
    r"|docich-live-heads\.txt"
    r"|(?:gen[0-9]+|issue[0-9]+-generated)\.diff"
    r"|pr-body-diff\.txt"
    r"|docich_issue_comments\.json"
    r"|moyo_(?:health|snapshot|meta)\.json"
    r"|g[0-9]+snap\.json"
    r"|corner-comments\.txt"
    r"|hanjuku-new-issues\.txt"
    r"|devin-edit-[A-Za-z0-9_.=-]+)\Z")
SYS_TMP_AGENT_LOG_FILE_RE = re.compile(
    r"(?:remote\.log\.[A-Za-z0-9_.=-]+|vmops_watch\.log|pytest-extra\.err"
    r"|(?:vmops|deploy|diag|run|storage|vmrun)-?[0-9]{5,}(?:[-_a-z0-9]+)?\.log"
    r"|vmops-diagnostics-[0-9]+\.log|diag-post-[0-9]+\.log"
    r"|diag(?:-job)?\.log|deploy-fail\.log|vmops-success-full\.log"
    r"|watch-main-ci\.log|ci-watch-[0-9]+\.log|vmopsci[0-9]+-watch\.log|(?:j|op)[0-9]+\.log)\Z")
SYS_TMP_RUNTIME_PROBE_FILE_RE = re.compile(
    r"docich-(?:audio-gap-latest|cpu-profile-latest|storage-reclaim-staged)\.json\Z")
SYS_TMP_CACHE_FILE_RE = re.compile(
    r"(?:(?:feat[0-9]+_cache|ohlcv[0-9]+_cache)\.pkl"
    r"|(?:bitbank_jpy_[0-9]+m_[0-9]+d|free_strategy_[A-Za-z0-9_.=-]*ohlcv_cache)\.json"
    r"|\.bun-[0-9]+-[A-Za-z0-9_.=-]+\.(?:so|node))\Z")
SYS_TMP_CACHE_DIR_RE = re.compile(r"(?:gh-cli-cache|node-compile-cache|__pycache__)\Z")
SYS_TMP_VISUAL_EVAL_FILE_RE = re.compile(
    r"pursuit(?:[0-9]+)?(?:-[0-9]+)+\.png\Z")
SYS_TMP_RUNTIME_EVIDENCE_FILE_RE = re.compile(
    r"(?:(?:decisions|events)(?:-window)?-[0-9]+r?(?:-(?:full|after|cur|previous))?\.jsonl"
    r"|decisions-[0-9]+r?(?:-[0-9]+-window|-window|-previous)?\.json"
    r"|ev[0-9]+_hanjuku_(?:decisions|events)\.jsonl"
    r"|(?:ev|dec)(?:-(?:prev|cur))?-[0-9]+\.jsonl"
    r"|audit-[0-9]+\.jsonl|evidence-[0-9]+-decisions\.jsonl"
    r"|issue[0-9]+-runtime-evidence\.txt|g[0-9]+-final-timeline\.txt)\Z")
SYS_TMP_RUNTIME_PROBE_DIR_RE = re.compile(
    r"probe(?:[0-9]+[A-Za-z0-9_.=-]*|-ud-[A-Za-z0-9_.=-]+)\Z")
SYS_TMP_AGENT_OPS_DIR_RE = re.compile(
    r"(?:vmops|vmops(?:-diagnostics)?-?[0-9]{5,}(?:[-_a-z0-9]+)?|vmops-diag-gw-[A-Za-z0-9_.=-]+|"
    r"(?:run|pr)[0-9]+logs|job[0-9]{5,}|pr[0-9]+-junit)\Z")
SYS_TMP_RUNTIME_EVIDENCE_DIR_RE = re.compile(
    r"(?:hanjuku-(?:decision|frame)-sheets|hanjuku-[0-9]+-evidence|issue[0-9]+-evidence|"
    r"evidence-[0-9]+|adr[0-9]+_pr[0-9]+_frames|lawsim_shots)\Z")
SYS_TMP_AGENT_WORKSPACE_DIR_RE = re.compile(
    r"(?:docich-exp-code|soviet-audit-check|(?:docich-)?issue-round-[A-Za-z0-9_.=-]+|"
    r"dsh-(?:spill|subprocess)-[A-Za-z0-9_.=-]+)\Z")


def _sys_tmp_shape(entry, st):
    """Fixed shape of one top-level /tmp entry; the name never leaves the scan."""
    name = entry.name
    if stat.S_ISLNK(st.st_mode):
        return "symlink", False, True
    if stat.S_ISDIR(st.st_mode):
        complete = True
        try:
            has_git = (Path(entry.path) / ".git").exists()
        except OSError:
            has_git = False
            complete = False
        if SYS_TMP_OVERFLOW_ROOT_RE.fullmatch(name):
            shape = "devin_overflow"
        elif SYS_TMP_EVAL_DIR_RE.fullmatch(name):
            shape = "evaluation_artifact"
        elif SYS_TMP_TEST_ARTIFACT_RE.fullmatch(name):
            shape = "test_artifact"
        elif SYS_TMP_REPRODUCIBLE_RE.fullmatch(name):
            shape = "reproducible_env"
        elif SYS_TMP_PYTEST_RUN_RE.fullmatch(name):
            shape = "pytest_run"
        elif SYS_TMP_WORKTREE_RESCUE_RE.fullmatch(name):
            shape = "worktree_rescue"
        elif SYS_TMP_CACHE_DIR_RE.fullmatch(name):
            shape = "cache_dir"
        elif SYS_TMP_RUNTIME_EVIDENCE_DIR_RE.fullmatch(name):
            shape = "runtime_evidence_dir"
        elif SYS_TMP_RUNTIME_PROBE_DIR_RE.fullmatch(name):
            shape = "runtime_probe_dir"
        elif SYS_TMP_AGENT_OPS_DIR_RE.fullmatch(name):
            shape = "agent_ops_dir"
        elif SYS_TMP_AGENT_WORKSPACE_DIR_RE.fullmatch(name):
            shape = "agent_workspace_dir"
        elif SYS_TMP_RUNTIME_SCRATCH_DIR_RE.fullmatch(name):
            shape = "runtime_scratch_dir"
        else:
            shape = "git_worktree" if has_git else "other_dir"
        return shape, has_git, complete
    if SYS_TMP_EVAL_FILE_RE.fullmatch(name):
        return "evaluation_artifact", False, True
    if SYS_TMP_AGENT_OPS_FILE_RE.fullmatch(name):
        return "agent_ops_file", False, True
    if SYS_TMP_AGENT_LOG_FILE_RE.fullmatch(name):
        return "agent_log_file", False, True
    if SYS_TMP_RUNTIME_PROBE_FILE_RE.fullmatch(name):
        return "runtime_probe_file", False, True
    if SYS_TMP_CACHE_FILE_RE.fullmatch(name):
        return "cache_file", False, True
    if SYS_TMP_VISUAL_EVAL_FILE_RE.fullmatch(name):
        return "visual_eval_evidence", False, True
    if SYS_TMP_RUNTIME_EVIDENCE_FILE_RE.fullmatch(name):
        return "runtime_evidence_file", False, True
    return "other_file", False, True


def _scan_sys_tmp_usage_and_top_level(path, *, max_entries=STORAGE_MAX_ENTRIES):
    """Measure /tmp once while classifying fixed shapes recursively.

    The legacy direct keys keep their old meaning (top-level entries only).
    ``fixed_shapes`` is recursive and ranked by allocated bytes so a partial
    outer scan still exposes the largest reviewed artifact families without
    exposing a path, filename or content. Counts/bytes are proven lower bounds
    whenever ``scan_complete`` is false.
    """
    result = {"git_worktree": {"count": 0, "allocated_bytes": 0},
              "by_extension": {},
              "other": {"count": 0, "allocated_bytes": 0},
              "fixed_shapes": {name: {"count": 0, "allocated_bytes": 0}
                               for name in SYS_TMP_FIXED_SHAPES},
              "scan_complete": True}
    shapes_complete = True

    def observe(entry, st, shape, is_root_child, allocated):
        nonlocal shapes_complete
        if is_root_child:
            shape, has_git, shape_complete = _sys_tmp_shape(entry, st)
            shapes_complete = shapes_complete and shape_complete
            direct_bytes = _storage_allocated_bytes(st)
            if stat.S_ISLNK(st.st_mode) or stat.S_ISDIR(st.st_mode):
                key = "git_worktree" if stat.S_ISDIR(st.st_mode) and has_git else "other"
                result[key]["count"] += 1
                result[key]["allocated_bytes"] += direct_bytes
            else:
                name = entry.name
                ext = ""
                if "." in name and not name.startswith("."):
                    ext = name.rsplit(".", 1)[-1].lower()[:16]
                if not ext:
                    ext = "(none)"
                bucket = result["by_extension"].setdefault(
                    ext, {"count": 0, "allocated_bytes": 0})
                bucket["count"] += 1
                bucket["allocated_bytes"] += direct_bytes
        bucket = result["fixed_shapes"].get(shape)
        if bucket is not None:
            bucket["count"] += 1
            bucket["allocated_bytes"] += allocated
        return shape

    usage = _storage_tree_usage(
        path, max_entries=max_entries, entry_observer=observe)
    result["scan_complete"] = bool(usage["scan_complete"] and shapes_complete)
    ranked = sorted(
        result["fixed_shapes"].items(),
        key=lambda item: (item[1]["allocated_bytes"], item[1]["count"], item[0]),
        reverse=True,
    )
    result["fixed_shape_order"] = [
        name for name, bucket in ranked if bucket["count"] or bucket["allocated_bytes"]
    ]
    return usage, result


# Reviewed non-git /tmp artifact families (docich#7108). These are preliminary
# dry-run candidates before the final process-reference gate, which the actual
# reclaim helper must still enforce. Only aggregate counts/bytes leave this
# scanner; candidate paths stay in memory.
SYS_TMP_RECLAIM_PRE_FAMILIES = (
    "devin_overflow",
    "evaluation_artifact",
    "test_artifact",
    "pytest_run",
    "reproducible_env",
    "cache_file",
    "runtime_evidence_file",
    "agent_log_file",
    "runtime_scratch_dir",
)


def _load_sys_tmp_test_artifact_scanner():
    spec = _importlib_util.spec_from_file_location(
        "sys_tmp_test_artifact_scanner",
        str(PROD_ROOT / "ops" / "vm_actions" / "scan_sys_tmp_test_artifacts.py"),
    )
    if spec is None or spec.loader is None:
        return None
    module = _importlib_util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return None
    return module


def _empty_sys_tmp_reclaim_precandidates():
    # Sparse by design: the diagnostics envelope is close to its byte budget,
    # and a missing zero count/byte field reads back as zero. Nonzero totals
    # and only nonempty families are added by the scan below.
    return {"scan_complete": True, "reference_gate": "required"}


def _sys_tmp_reclaim_precandidate_family(sys_tmp, candidate, scanner):
    """Classify one scanner-emitted path without retaining the path."""
    try:
        rel = Path(candidate).relative_to(Path(sys_tmp))
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) == 2:
        parent, name = parts
        if scanner.OVERFLOW_ROOT_RE.fullmatch(parent) and scanner.NAME_RE.fullmatch(name):
            return "devin_overflow", "delete"
        if (scanner.EVAL_ARTIFACT_DIR_RE.fullmatch(parent)
                and scanner.EVAL_DIR_OUTPUT_RE.fullmatch(name)):
            return "evaluation_artifact", "compress"
        return None
    if len(parts) != 1:
        return None
    name = parts[0]
    if scanner.DIRECT_RE.fullmatch(name):
        return "test_artifact", "delete"
    if scanner.RUNTIME_SCRATCH_DIR_RE.fullmatch(name):
        return "runtime_scratch_dir", "delete"
    if scanner.PYTEST_VENV_DIR_RE.fullmatch(name):
        return "pytest_run", "delete"
    if scanner.REPRODUCIBLE_DIR_RE.fullmatch(name):
        return "reproducible_env", "delete"
    if scanner.CACHE_FILE_RE.fullmatch(name):
        return "cache_file", "delete"
    if scanner.EVAL_LOOSE_FILE_RE.fullmatch(name):
        return "evaluation_artifact", "compress"
    if scanner.RUNTIME_EVIDENCE_FILE_RE.fullmatch(name):
        return "runtime_evidence_file", "compress"
    if scanner.AGENT_LOG_FILE_RE.fullmatch(name):
        return "agent_log_file", "compress"
    return None


def _scan_sys_tmp_reclaim_precandidates(
    path,
    *,
    max_entries=STORAGE_MAX_ENTRIES,
    now=None,
    owner_uid=None,
):
    """Aggregate idle reviewed /tmp artifact pre-candidates, identity-free.

    This reuses the reviewed reclaim scanner's fixed-shape ownership and idle
    gates, but deliberately does not run the final process-reference scan: as
    an unprivileged diagnostics probe it cannot prove references in every
    process. The caller therefore labels the result ``reference_gate=required``
    and the owner-only reclaim helper remains the authority for deletion.
    """
    result = _empty_sys_tmp_reclaim_precandidates()
    scanner = _load_sys_tmp_test_artifact_scanner()
    if scanner is None:
        result["scan_complete"] = False
        return result
    uid = os.geteuid() if owner_uid is None else int(owner_uid)
    try:
        candidates = scanner.scan(str(path), owner_uid=uid, now=now)
        sys_tmp = scanner._canonical_sys_tmp(str(path))
    except Exception:
        result["scan_complete"] = False
        return result

    for candidate in candidates:
        classified = _sys_tmp_reclaim_precandidate_family(sys_tmp, candidate, scanner)
        if classified is None:
            result["scan_complete"] = False
            continue
        family, action = classified
        try:
            usage = _storage_tree_usage(candidate, max_entries=max_entries)
        except Exception:
            result["scan_complete"] = False
            continue
        if not usage["present"]:
            continue
        if not usage["scan_complete"]:
            result["scan_complete"] = False
            continue
        allocated = int(usage["allocated_bytes"])
        result["count"] = result.get("count", 0) + 1
        result["allocated_bytes"] = result.get("allocated_bytes", 0) + allocated
        count_key = f"{action}_count"
        bytes_key = f"{action}_allocated_bytes"
        result[count_key] = result.get(count_key, 0) + 1
        result[bytes_key] = result.get(bytes_key, 0) + allocated
        families = result.setdefault("families", {})
        bucket = families.setdefault(family, {"count": 0, "allocated_bytes": 0})
        bucket["count"] += 1
        bucket["allocated_bytes"] += allocated
    return result


# Case A of azumag/docich#2735: dry-run evidence only. A top-level /tmp entry is
# counted as a reclaim candidate when every gate passes; nothing is read for
# write, deleted or changed here. Deletion is a separate, later decision.
SYS_TMP_RECLAIM_MIN_BYTES = 100 * 1024 * 1024
SYS_TMP_RECLAIM_IDLE_SEC = 24 * 3600
SYS_TMP_RECLAIM_GIT_TIMEOUT_SEC = 5
SYS_TMP_RECLAIM_PROC_CMDLINE_BYTES = 1024 * 1024


def _sys_tmp_recently_touched(entry_path, *, now, idle_sec):
    """Cheap pre-gate: the entry, its .git and .git/objects mtimes.

    Returns ``(recent, complete)``. An unreadable entry is ``complete=False``
    and is kept by the caller.
    """
    for candidate in (entry_path, entry_path / ".git", entry_path / ".git" / "objects"):
        try:
            st = os.lstat(candidate)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return True, False
        if now - st.st_mtime < idle_sec:
            return True, True
    return False, True


def _sys_tmp_recent_activity(path, *, now, idle_sec, max_entries):
    """Return ``(recent, complete)`` for regular files under ``path``.

    Symlinks are never followed. Any file whose mtime is within ``idle_sec``
    (a future mtime included) makes the tree recent. An unreadable or
    over-bound walk returns ``complete=False`` so the caller keeps the entry.
    """
    seen = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    seen += 1
                    if seen > max_entries:
                        return False, False
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(Path(entry.path))
                    elif not stat.S_ISLNK(st.st_mode) and now - st.st_mtime < idle_sec:
                        return True, True
        except OSError:
            return False, False
    return False, True


def _sys_tmp_git_clean(path):
    """Tri-state git check: True clean work tree, False verified not-clean
    (dirty, or a bare/non-work-tree repo), None when git could not verify.
    """
    base = [
        "git", "-c", "core.fsmonitor=false", "--no-optional-locks", "-C", str(path),
    ]
    try:
        inside = subprocess.run(
            base + ["rev-parse", "--is-inside-work-tree"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=SYS_TMP_RECLAIM_GIT_TIMEOUT_SEC,
            check=False,
        )
        if inside.returncode != 0:
            return None
        inside_out = inside.stdout.strip()
        if inside_out == b"false":
            return False
        if inside_out != b"true":
            return None
        status = subprocess.run(
            base + ["status", "--porcelain"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=SYS_TMP_RECLAIM_GIT_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if status.returncode != 0:
        return None
    return status.stdout == b""


def _sys_tmp_reference_scan(roots, *, proc_root, max_proc_fds, own_pid, euid):
    """Return ``(referenced, complete)`` for the byte paths in ``roots``.

    A root is referenced when any process cmdline contains it. cwd and fd are
    read only for processes owned by ``euid`` (the same scope as the tmp .so
    scanner and the reviewed shell helper's effective view); other users'
    cwd/fd are not readable and must not make the whole scan incomplete.
    Fd overflow and a missing proc root return ``complete=False``.
    """
    referenced = set()
    complete = True
    fds_seen = 0
    try:
        proc_entries = os.scandir(proc_root)
    except OSError:
        return referenced, False

    def _mark(target):
        for root in roots:
            if target == root or target.startswith(root + b"/"):
                referenced.add(root)

    with proc_entries:
        for proc_entry in proc_entries:
            if not proc_entry.name.isdigit() or int(proc_entry.name) == own_pid:
                continue
            base = Path(proc_entry.path)
            try:
                with open(base / "cmdline", "rb") as handle:
                    cmdline = handle.read(SYS_TMP_RECLAIM_PROC_CMDLINE_BYTES)
            except FileNotFoundError:
                continue
            except OSError:
                complete = False
                continue
            for root in roots:
                if root in cmdline:
                    referenced.add(root)
            try:
                if proc_entry.stat(follow_symlinks=False).st_uid != euid:
                    continue
            except FileNotFoundError:
                continue
            except OSError:
                complete = False
                continue
            try:
                _mark(os.fsencode(os.readlink(base / "cwd")))
            except FileNotFoundError:
                pass
            except OSError:
                complete = False
            try:
                with os.scandir(base / "fd") as fds:
                    for fd_entry in fds:
                        fds_seen += 1
                        if fds_seen > max_proc_fds:
                            return referenced, False
                        try:
                            _mark(os.fsencode(os.readlink(fd_entry.path)))
                        except FileNotFoundError:
                            continue
            except FileNotFoundError:
                continue
            except OSError:
                complete = False
    return referenced, complete


def _sys_tmp_reclaim_gate(path, *, now, max_entries, min_bytes, idle_sec, result, passed):
    """Append ``(root_bytes, allocated_bytes)`` for entries passing gates 1-5.

    Gate order is fixed: form, idle pre-gate, size, full idle walk, clean tree.
    Each doubt keeps the entry and clears ``result["scan_complete"]`` only when
    the scan itself was partial; a single doubtful entry never adds a count.
    """
    try:
        entries = os.scandir(path)
    except OSError:
        result["scan_complete"] = False
        return
    with entries:
        seen = 0
        for entry in entries:
            seen += 1
            if seen > max_entries:
                result["scan_complete"] = False
                break
            try:
                st = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                result["scan_complete"] = False
                continue
            if not stat.S_ISDIR(st.st_mode):
                continue
            entry_path = Path(entry.path)
            try:
                if not (entry_path / ".git").exists():
                    continue
                recent, touch_complete = _sys_tmp_recently_touched(
                    entry_path, now=now, idle_sec=idle_sec
                )
                if not touch_complete:
                    result["scan_complete"] = False
                if recent or not touch_complete:
                    continue
                usage = _storage_tree_usage(entry_path, max_entries=max_entries)
                if not usage["scan_complete"]:
                    result["scan_complete"] = False
                    continue
                if usage["allocated_bytes"] < min_bytes:
                    continue
                recent, walk_complete = _sys_tmp_recent_activity(
                    entry_path, now=now, idle_sec=idle_sec, max_entries=max_entries
                )
                if not walk_complete:
                    result["scan_complete"] = False
                    continue
                if recent:
                    continue
                clean = _sys_tmp_git_clean(entry_path)
                if clean is None:
                    result["scan_complete"] = False
                    continue
                if not clean:
                    continue
            except OSError:
                result["scan_complete"] = False
                continue
            passed.append((os.fsencode(entry.path), usage["allocated_bytes"]))


def _sweep_sys_tmp_reclaim_candidates(
    path,
    *,
    max_entries=STORAGE_MAX_ENTRIES,
    now=None,
    proc_root="/proc",
    min_bytes=SYS_TMP_RECLAIM_MIN_BYTES,
    idle_sec=SYS_TMP_RECLAIM_IDLE_SEC,
    euid=None,
):
    """Identity-free dry-run count of /tmp entries a reclaim could consider.

    Only top-level directories that contain ``.git`` (clone or linked worktree)
    are considered, and an entry counts only when all of these hold: at least
    ``min_bytes`` allocated, no file touched within ``idle_sec``, a clean git
    work tree, and no running process whose cmdline, cwd or fd points at it.
    Symlinks are never followed. Anything that cannot be proven yields
    ``scan_complete=False`` and is not counted. Nothing is deleted or written.
    """
    now = time.time() if now is None else now
    result = {"count": 0, "allocated_bytes": 0, "scan_complete": True}
    passed = []
    try:
        path = Path(path)
        try:
            root_st = os.lstat(path)
        except FileNotFoundError:
            return result
        except OSError:
            result["scan_complete"] = False
            return result
        if not stat.S_ISDIR(root_st.st_mode):
            result["scan_complete"] = False
            return result
        _sys_tmp_reclaim_gate(
            path,
            now=now,
            max_entries=max_entries,
            min_bytes=min_bytes,
            idle_sec=idle_sec,
            result=result,
            passed=passed,
        )
        if passed:
            referenced, refs_complete = _sys_tmp_reference_scan(
                [root for root, _size in passed],
                proc_root=Path(proc_root),
                max_proc_fds=TMP_SO_MAX_PROC_FDS,
                own_pid=os.getpid(),
                euid=os.geteuid() if euid is None else int(euid),
            )
            if not refs_complete:
                result["scan_complete"] = False
            for root, allocated in passed:
                if not refs_complete or root in referenced:
                    continue
                result["count"] += 1
                result["allocated_bytes"] += allocated
    except Exception:
        # The collector must never raise; partial proven counts are kept.
        result["scan_complete"] = False
    return result


def _collect_opencode_session_file(soren, now):
    """Project the file-stage status file with fixed fields only.

    The helper writes ``tmp/state/opencode_session_file_retention.json`` with
    enums and non-negative integers only (never plan paths or content). A
    missing/old/foreign file degrades to ``present``/``readable`` booleans, so
    an old collector or a pre-deploy VM stays complete.
    """
    path = Path(soren) / "tmp" / "state" / "opencode_session_file_retention.json"
    result = {"present": False, "readable": False}
    try:
        st = path.lstat()
        result["present"] = True
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 4096:
            return result
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8") as handle:
            opened = os.fstat(handle.fileno())
            if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
                raise ValueError()
            data = json.loads(handle.read(4097))
        if not isinstance(data, dict) or data.get("schema") != SESSION_FILE_STATUS_SCHEMA:
            return result
        result["readable"] = True
        for key, allowed in SESSION_FILE_ENUMS.items():
            value = data.get(key)
            if isinstance(value, str):
                result[key] = value if value in allowed else "unknown"
        for key in SESSION_FILE_NUMBERS:
            value = data.get(key)
            if type(value) is int and 0 <= value < 2**63:
                result[key] = value
        for key in SESSION_FILE_BOOLEANS:
            value = data.get(key)
            if type(value) is bool:
                result[key] = value
        stamp = result.get("completed_at")
        if stamp is not None:
            result["age_sec"] = max(0, int(now - stamp))
            result["stale"] = stamp > now + 60 or now - stamp > SESSION_FILE_MAX_AGE_SEC
    except (OSError, ValueError):
        pass
    return result


def _collect_storage_reclaim_staged(now, path=STORAGE_RECLAIM_REPORT):
    """Project the latest staged reclaim evidence with fixed fields only."""
    result = {
        "schema_version": 1,
        "status": "missing",
        "present": False,
        "readable": False,
    }
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= STORAGE_RECLAIM_MAX_BYTES:
            return {**result, "present": True, "status": "invalid"}
        raw = os.read(fd, STORAGE_RECLAIM_MAX_BYTES + 1)
        if len(raw) > STORAGE_RECLAIM_MAX_BYTES:
            return {**result, "present": True, "status": "invalid"}
        data = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return result
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {**result, "present": True, "status": "unreadable"}
    finally:
        if fd is not None:
            os.close(fd)

    if (not isinstance(data, dict) or data.get("schema") != 1
            or data.get("operation") != "storage_reclaim_staged"
            or type(data.get("apply")) is not bool
            or type(data.get("completed_at")) is not int):
        return {**result, "present": True, "status": "invalid"}
    completed_at = data["completed_at"]
    if not 0 <= completed_at <= 253402300799:
        return {**result, "present": True, "status": "invalid"}
    run = data.get("run")
    if run is not None and (not isinstance(run, str) or not STORAGE_RECLAIM_RUN_RE.fullmatch(run)):
        return {**result, "present": True, "status": "invalid"}
    raw_stages = data.get("stages")
    if not isinstance(raw_stages, dict) or len(raw_stages) > len(STORAGE_RECLAIM_STAGES):
        return {**result, "present": True, "status": "invalid"}
    stages = {}
    for stage, item in raw_stages.items():
        if stage not in STORAGE_RECLAIM_STAGES or not isinstance(item, dict):
            return {**result, "present": True, "status": "invalid"}
        stage_result = item.get("result")
        reason = item.get("reason")
        if stage_result not in STORAGE_RECLAIM_RESULTS or reason not in STORAGE_RECLAIM_REASONS:
            return {**result, "present": True, "status": "invalid"}
        stages[stage] = {"result": stage_result, "reason": reason}

    age_sec = int(now - completed_at)
    if age_sec < -5:
        return {**result, "present": True, "status": "invalid"}
    projected = {
        **result,
        "status": "ok",
        "present": True,
        "readable": True,
        "apply": data["apply"],
        "completed_at": completed_at,
        "age_sec": max(0, age_sec),
        "stale": age_sec > STORAGE_RECLAIM_STALE_SEC,
        "stages": stages,
    }
    if run is not None:
        projected["run"] = run
    return projected


def _collect_storage_breakdown(
    soren,
    prod_root,
    *,
    home_root=None,
    voicevox_root=Path("/opt/voicevox"),
    sys_tmp=Path("/tmp"),
    var_log=Path("/var/log"),
    swap_file=Path("/swapfile"),
    run_soren_live=None,
    max_entries=STORAGE_MAX_ENTRIES,
):
    """Fixed, bounded, identity-free storage attribution.

    Categories overlap by design and must not be summed. No file content is
    read, symlinks are never followed, and partial scans are marked incomplete.

    Version 2 (azumag/docich#2583) adds the fixed roots version 1 could not
    see, so the unattributed share of a decline window becomes attributable:
    the gateway's own state tree (bundles and preview releases), the known
    alternative checkouts, the system fixed areas (journal, /var/log, the
    swapfile), /tmp, the run-soren-live per-generation browser-profile cache
    (docich#6092), and fixed subcategories of the production .git that
    separate repack churn from retained history. The container layers
    (/var/lib/docker) stay out on purpose: the collector uid cannot traverse
    them, and a permanently unreadable root would flip the shared incomplete
    flag forever instead of attributing bytes.
    """
    soren = Path(soren)
    prod_root = Path(prod_root)
    home = Path(home_root) if home_root is not None else soren.parent
    voicevox_root = Path(voicevox_root)
    sys_tmp = Path(sys_tmp)
    var_log = Path(var_log)
    swap_file = Path(swap_file)
    run_soren_live = (
        Path(run_soren_live) if run_soren_live is not None else prod_root / "run-soren-live"
    )
    default_db = home / ".local" / "share" / "opencode" / "opencode.db"
    worker_db = soren / "tmp" / "state" / "xdg_data" / "opencode" / "opencode.db"
    default_total = _storage_tree_usage(default_db.parent, max_entries=max_entries)
    default_family = _storage_db_family(default_db)
    default_snapshot = _storage_tree_usage(
        default_db.parent / "snapshot", max_entries=max_entries
    )
    default_storage = _storage_tree_usage(
        default_db.parent / "storage", max_entries=max_entries
    )
    default_tool_output = _storage_tree_usage(
        default_db.parent / "tool-output", max_entries=max_entries
    )
    default_log = _storage_tree_usage(
        default_db.parent / "log", max_entries=max_entries
    )
    sys_tmp_usage, sys_tmp_top_level = _scan_sys_tmp_usage_and_top_level(
        sys_tmp, max_entries=max_entries)
    sys_tmp_reclaim_precandidates = _scan_sys_tmp_reclaim_precandidates(
        sys_tmp, max_entries=max_entries)

    breakdown = {
        "version": 2,
        "categories_overlap": True,
        "max_entries_per_tree": int(max_entries),
        "opencode_default": default_family,
        "opencode_worker": _storage_db_family(worker_db),
        "opencode_default_total": default_total,
        "opencode_worker_total": _storage_tree_usage(worker_db.parent, max_entries=max_entries),
        # Subtrees of the opencode default data dir (azumag/docich#3140): the
        # session-file store outside opencode.db, split per fixed sub-path so
        # the retention baseline attributes growth without SSH. Same opt-in
        # shape as the gateway_state subtrees (optional keys, never charged
        # to the shared incomplete flag).
        "opencode_default_snapshot": default_snapshot,
        "opencode_default_storage": default_storage,
        "opencode_default_tool_output": default_tool_output,
        "opencode_default_log": default_log,
        # Derived remainder (DSH review, azumag/docich#3140): total minus the
        # known subtrees and the db family. It makes a new opencode data-dir
        # sub-path visible before an upgrade silently grows it, and is a
        # precondition for enabling automatic file retention.
        "opencode_default_other": _storage_remaining_usage(
            default_total,
            (default_family, default_snapshot, default_storage,
             default_tool_output, default_log),
        ),
        "soren_logs": _storage_tree_usage(soren / "logs", max_entries=max_entries),
        "soren_tmp": _storage_tree_usage(soren / "tmp", max_entries=max_entries),
        "say_queue": _storage_tree_usage(soren / "tmp" / ".say_queue", max_entries=max_entries),
        "browser_profile": _storage_tree_usage(
            soren / "tmp" / "soviet_local_chromium_profile", max_entries=max_entries
        ),
        # docich#6092: per-generation run-soren-live Chromium user-data dirs.
        # Optional version-2 key: an older summarizer ignores it, and an older
        # collector simply does not emit it.
        "docich_run_soren_live_profiles": _storage_run_soren_live_profiles_usage(
            run_soren_live / "runtimes", max_entries=max_entries
        ),
        "strategy_archive": _storage_tree_usage(
            soren / "strategy_versions_archive" / "by_hash", max_entries=max_entries
        ),
        "strategy_archive_formats": _storage_suffix_usage(
            soren / "strategy_versions_archive" / "by_hash",
            STRATEGY_ARCHIVE_FORMATS,
            max_entries=max_entries,
        ),
        "docich_git": _storage_tree_usage(prod_root / ".git", max_entries=max_entries),
        "soren_live_git": _storage_tree_usage(soren / ".git", max_entries=max_entries),
        "soren_persist_git": _storage_tree_usage(
            home / "soren-persist" / ".git", max_entries=max_entries
        ),
        "voicevox_root": _storage_tree_usage(voicevox_root, max_entries=max_entries),
        "voicevox_archive": _storage_file_usage(voicevox_root / "voicevox.7z.001"),
        # ---- version 2 fixed roots (azumag/docich#2583) ----
        "gateway_state": _storage_tree_usage(
            home / ".local" / "state" / "github-vm-ops", max_entries=max_entries
        ),
        # Overlapping subtrees of gateway_state (azumag/docich#365): bundles
        # are the git bundles, releases are the preview checkouts. Split so
        # the retention design can measure each without guessing.
        "gateway_bundles": _storage_tree_usage(
            home / ".local" / "state" / "github-vm-ops" / "bundles", max_entries=max_entries
        ),
        "gateway_releases": _storage_tree_usage(
            home / ".local" / "state" / "github-vm-ops" / "releases", max_entries=max_entries
        ),
        "alt_checkout_tmp_sync": _storage_tree_usage(
            sys_tmp / "opencode" / "docich-sync", max_entries=max_entries
        ),
        "alt_checkout_soren_src": _storage_tree_usage(home / "soren-src", max_entries=max_entries),
        "system_journal": _storage_tree_usage(var_log / "journal", max_entries=max_entries),
        "system_log": _storage_tree_usage(var_log, max_entries=max_entries),
        "swapfile": _storage_file_usage(swap_file),
        "sys_tmp": sys_tmp_usage,
        "sys_tmp_top_level": sys_tmp_top_level,
        "sys_tmp_reclaim_candidates": _sweep_sys_tmp_reclaim_candidates(
            sys_tmp, max_entries=max_entries
        ),
        "docich_git_objects": _storage_tree_usage(
            prod_root / ".git" / "objects", max_entries=max_entries
        ),
        "docich_git_objects_pack": _storage_tree_usage(
            prod_root / ".git" / "objects" / "pack", max_entries=max_entries
        ),
    }
    # Optional sparse key: omit a complete empty scan entirely. Missing zero
    # fields read back as zero, and keeping even the tiny skeleton in every
    # diagnostics envelope would evict older forensic detail near the byte
    # budget. Incomplete or nonempty scans must remain visible.
    if (sys_tmp_reclaim_precandidates.get("scan_complete") is not True
            or sys_tmp_reclaim_precandidates.get("count", 0)):
        breakdown["sys_tmp_reclaim_precandidates"] = sys_tmp_reclaim_precandidates
    return breakdown


# Fixed host metrics ring (docich#2578). The sampler writes
# ``<home>/.local/state/docich/host-metrics/ring.jsonl`` once a minute on the
# persistent root disk. That path is deliberately not the program ``state_dir``
# and not ``soren/tmp``: both are cleaned, while this ring has to survive the
# reboot that follows a guest-OS hang (#2278). The collector is installed and
# run standalone, so it must not import the sampler -- the contract constants
# are duplicated here and a regression test parses ``host_metrics.py`` with
# importlib and fails when the two sets drift. The single source of truth is
# ops/vm_actions/host_metrics_contract.md.
INTERVAL_SEC = 60                 # systemd timer OnCalendar=*:*:00
MAX_POINTS = 240                  # 4 hours of history
MAX_BYTES = 256 * 1024
SAMPLES_MAX = 8
STALE_SEC = 3 * INTERVAL_SEC
SCHEMA_VERSION = 1
UNIT_ORDER = (
    "docich-corner-rotation.timer",
    "docich-corner-rotation.service",
    "docich-webui.service",
    "docich-paper-corner.timer",
    "soren-runtime.service",
    "docich-audio-priority.service",
)
# The ring's fixed candidate locations, in the sampler's reviewed order. The
# XDG state home is first, but on the production VM ``~/.local/state`` and its
# ``docich`` child are root-owned (created by a root-time ``install -d`` in the
# gateway/canary installers), so the unprivileged sampler cannot create
# anything below it and falls back to the ubuntu-owned ``~/.local/share`` tree,
# then to a plain home directory. The reader checks them in the same order and
# reports which one it read as ``ring_path_kind`` -- never the path itself.
HOST_METRICS_RING_CANDIDATES = (
    ("state", Path(".local") / "state" / "docich" / "host-metrics"),
    ("share", Path(".local") / "share" / "docich" / "host-metrics"),
    ("home", Path("docich-host-metrics")),
)
# A ring that already broke its own MAX_BYTES bound is refused instead of
# projecting a partial read as if it were the retained history.
HOST_METRICS_MAX_READ_BYTES = MAX_BYTES + 4096
def _host_metrics_count(value, maximum=2**63 - 1):
    if type(value) is not int or not 0 <= value <= maximum:
        return None
    return value


def _host_metrics_float(value, maximum=10**12):
    if type(value) not in (int, float):
        return None
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= maximum:
        return None
    return value


def _host_metrics_round(value):
    return None if value is None else round(float(value), 2)


def _host_metrics_line(line, now):
    """Parse one ring line into the contract's fixed values, or ``None``.

    A v1 point is kept as long as ``v`` and ``t`` are valid; every other source
    is optional and may legitimately be ``null`` (the sampler writes null when a
    source was unreadable on that tick). A malformed value still makes the line
    malformed -- an unknown shape is skipped, never guessed at -- but a degraded
    record with a valid timestamp stays a real point. Nothing from the line is
    carried through except these fixed values.
    """
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or type(record.get("v")) is not int:
        return None
    if record["v"] != SCHEMA_VERSION:
        return None
    t = record.get("t")
    if type(t) is not int or not 0 <= t <= max(0, now) + 86400:
        return None

    boot = record.get("boot")
    if boot is not None and (
            not isinstance(boot, str)
            or re.fullmatch(r"[0-9a-f]{12}", boot) is None):
        return None
    uptime_s = record.get("uptime_s")
    if uptime_s is not None and (type(uptime_s) is not int or uptime_s < 0):
        return None
    units = record.get("units")
    if units is not None and (type(units) is not int or units < 0):
        return None

    cpu = record.get("cpu")
    if cpu is not None:
        if (not isinstance(cpu, (list, tuple)) or len(cpu) != 3
                or any(type(item) is not int or item < 0 for item in cpu)):
            return None
        cpu = tuple(cpu)

    load = record.get("load")
    if load is not None:
        if not isinstance(load, (list, tuple)) or len(load) != 3:
            return None
        load_values = []
        for item in load:
            value = _host_metrics_float(item, maximum=10**6)
            if value is None:
                return None
            load_values.append(value)
        load = tuple(load_values)

    # A missing or unknown ``mem_kb`` key is the same honest "not reported" as
    # an explicit null; neither is ever turned into a guessed 0.
    mem_values = {
        "available": None, "dirty": None, "swap_free": None,
        "swap_total": None, "total": None, "writeback": None,
    }
    mem = record.get("mem_kb")
    if mem is not None:
        if not isinstance(mem, dict):
            return None
        for key in mem_values:
            value = mem.get(key)
            if value is None:
                continue
            parsed = _host_metrics_count(value)
            if parsed is None:
                return None
            mem_values[key] = parsed

    # Both PSI halves are kept: ``some`` shows contention, ``full`` shows
    # everyone stalled -- the strongest pre-hang signal -- so neither may be
    # sampled and then discarded. Null stays null per half.
    psi_values = [(None, None), (None, None), (None, None)]
    psi = record.get("psi")
    if psi is not None:
        if not isinstance(psi, dict):
            return None
        for index, key in enumerate(("cpu", "io", "mem")):
            pair = psi.get(key)
            if pair is None:
                continue
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                return None
            parsed = []
            for item in pair:
                if item is None:
                    parsed.append(None)
                    continue
                value = _host_metrics_float(item)
                if value is None:
                    return None
                parsed.append(value)
            psi_values[index] = tuple(parsed)

    disk_sectors = record.get("disk_sectors")
    if disk_sectors is not None:
        if (not isinstance(disk_sectors, (list, tuple)) or len(disk_sectors) != 2
                or any(type(item) is not int or item < 0
                       for item in disk_sectors)):
            return None
        disk_sectors = tuple(disk_sectors)
    disk_io_ms = None
    disk_ms = record.get("disk_ms")
    if disk_ms is not None:
        if (not isinstance(disk_ms, (list, tuple)) or len(disk_ms) != 2
                or any(type(item) is not int or item < 0 for item in disk_ms)):
            return None
        disk_io_ms = disk_ms[0]

    return {
        "boot": boot,
        "t": t,
        "uptime_s": uptime_s,
        "cpu": cpu,
        "load": load,
        "mem": mem_values,
        "psi": tuple(psi_values),
        "disk_sectors": disk_sectors,
        "disk_io_ms": disk_io_ms,
        "units": units,
    }


#: 2-bit unit states. ``0b11`` is "unknown" (activating/reloading/deactivating,
#: a scope without the unit, or a failed probe) and is deliberately NOT "down":
#: at boot every unit is transiently activating, and a unit that does not exist
#: in this scope must not look like a failed one.
UNIT_STATE_INACTIVE = 0b00
UNIT_STATE_ACTIVE = 0b01
UNIT_STATE_FAILED = 0b10
UNIT_STATE_UNKNOWN = 0b11


def _host_metrics_down_units(units):
    """Fixed names that are installed but stopped or failed; null is unknown."""
    if units is None:
        return []
    return [
        name for index, name in enumerate(UNIT_ORDER)
        if ((units >> (2 * index)) & 0b11) in (UNIT_STATE_INACTIVE,
                                               UNIT_STATE_FAILED)
    ]


HOST_METRICS_BOUNDARY_BOOTS = 2


def _host_metrics_home():
    """Runtime user's home by the sampler's rule; PROD_ROOT.parent fallback.

    The sampler writes ``pwd.getpwuid(...).pw_dir``-based paths, so the reader
    must resolve the same directory or a moved checkout would silently read a
    different (absent) ring. The production passwd entry is
    ``/home/ubuntu`` -- identical to the deployed checkout's parent today; the
    fallback only covers environments without ``pwd``.
    """
    try:
        import pwd
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError):
        return PROD_ROOT.parent


def _host_metrics_trim_samples(samples, limit,
                               max_previous_boots=HOST_METRICS_BOUNDARY_BOOTS):
    """Keep the newest ``limit`` points plus the last point of older boots.

    "Newest N" alone is not enough for #2578: after the reboot that follows a
    guest-OS hang, the sampler refills the window with post-boot points, and a
    diagnostics run more than N intervals later would hide the last point before
    the hang -- the only evidence of the final hour. The last point of up to
    ``max_previous_boots`` older boots is therefore kept as a boundary, whatever
    the newest window contains. ``boot`` may be null (unknown); equality is the
    only test, because a null boot never proves a reboot either way.
    """
    if limit <= 0 or not samples:
        return []
    keep = set(range(max(0, len(samples) - limit), len(samples)))
    added = 0
    for index in range(len(samples) - 2, -1, -1):
        if samples[index]["boot"] == samples[index + 1]["boot"]:
            continue
        keep.add(index)
        added += 1
        if added >= max_previous_boots:
            break
    return [samples[index] for index in sorted(keep)]


# Read-only health of the #2578 sampler units themselves. The first production
# deploy of the ring failed inside the deploy hook with the VM-side output
# withheld, and the ring stayed absent: without these fields a dead sampler is
# invisible to the only sanctioned channel. Everything here is a fixed enum,
# count or age; the journal text and any path never leave the collector.
HOST_METRICS_SERVICE_UNIT = "docich-host-metrics.service"
HOST_METRICS_TIMER_UNIT = "docich-host-metrics.timer"
HOST_METRICS_JOURNAL_LINES = 40
# Five probes run per collection; a hung user manager must not eat the
# collector's 60 s gateway budget, so each probe gets a short leash.
HOST_METRICS_PROBE_TIMEOUT_SEC = 2.0
HOST_METRICS_UNIT_STATE_ENUMS = (
    "active", "inactive", "failed", "activating", "deactivating", "reloading",
)
HOST_METRICS_RESULT_ENUMS = (
    "success", "exit-code", "signal", "oom", "core-dump", "timeout",
    "start-limit-hit",
)
# Fixed journal classification, worst-first. Only the enum leaves; a run that
# finished normally therefore reads "finished" only when nothing worse matched.
# ``sampler_refused`` is the sampler's own bounded refusal line (its record
# could not fit the ring's line bound); the byte count it carries is parsed
# into ``refused_record_bytes`` and the journal text itself never leaves.
HOST_METRICS_JOURNAL_SIGNATURES = (
    "oom", "timeout", "python_traceback", "sampler_refused", "exited",
    "finished", "starting", "other",
)


def _host_metrics_runtime_state(name):
    """``systemctl --user is-active`` for one fixed unit, as a fixed enum."""
    proc = _systemctl_user(["is-active", name],
                           timeout=HOST_METRICS_PROBE_TIMEOUT_SEC)
    if proc is None:
        return "unknown"
    lines = (proc[1] or "").splitlines()
    state = lines[0].strip().lower() if lines else ""
    return state if state in HOST_METRICS_UNIT_STATE_ENUMS else "unknown"


def _host_metrics_runtime_enabled(name):
    """``systemctl --user is-enabled`` for one fixed unit, as a boolean."""
    proc = _systemctl_user(["is-enabled", name],
                            timeout=HOST_METRICS_PROBE_TIMEOUT_SEC)
    if proc is None:
        return None
    lines = (proc[1] or "").splitlines()
    value = lines[0].strip().lower() if lines else ""
    if value in ("enabled", "enabled-runtime"):
        return True
    if value in ("disabled", "static", "masked"):
        return False
    return None


def _host_metrics_runtime_properties():
    """Exit classification of the last service run from ``systemctl --user show``."""
    result = {
        "service_result": None,
        "service_exec_code": None,
        "service_exec_status": None,
        "service_n_restarts": None,
    }
    proc = _systemctl_user(
        ["show", HOST_METRICS_SERVICE_UNIT,
         "-p", "Result", "-p", "ExecMainCode", "-p", "ExecMainStatus",
         "-p", "NRestarts"],
        timeout=HOST_METRICS_PROBE_TIMEOUT_SEC,
    )
    if proc is None or proc[0] != 0:
        return result
    # Parse ``Key=Value`` lines instead of ``--value``: the value-only form
    # prints the properties in systemd's own order, not the ``-p`` order, and
    # the positional read mislabeled the real exit status (the incident was
    # exit 2, read as 1, for two deploy cycles #2578).
    values = {}
    for line in (proc[1] or "").splitlines():
        key, separator, raw = line.partition("=")
        if separator:
            values[key.strip()] = raw.strip()
    outcome = values.get("Result", "").lower()
    if outcome in HOST_METRICS_RESULT_ENUMS:
        result["service_result"] = outcome
    for key, prop in (("service_exec_code", "ExecMainCode"),
                      ("service_exec_status", "ExecMainStatus"),
                      ("service_n_restarts", "NRestarts")):
        if re.fullmatch(r"-?\d{1,10}", values.get(prop, "")):
            result[key] = int(values[prop])
    return result


def _host_metrics_runtime_journal(now):
    """Classify the bounded unit journal into one fixed enum; no text leaves."""
    out = {"readable": False, "lines": 0, "newest_age_sec": None,
           "signature": None, "refused_record_bytes": None}
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    try:
        proc = subprocess.run(
            ["journalctl", "--user-unit", HOST_METRICS_SERVICE_UNIT,
             "-n", str(HOST_METRICS_JOURNAL_LINES), "--no-pager",
             "-o", "short-unix"],
            capture_output=True, text=True,
            timeout=HOST_METRICS_PROBE_TIMEOUT_SEC, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return out
    if proc.returncode != 0:
        return out
    lines = [line for line in (proc.stdout or "").splitlines() if line]
    out["readable"] = True
    out["lines"] = len(lines)
    newest = None
    signatures = []
    for line in lines:
        fields = line.split(None, 1)
        try:
            stamp = float(fields[0])
        except (IndexError, ValueError, TypeError, OverflowError):
            stamp = None
        # ``inf``/``nan``/``1e400`` are a hostile or corrupt journal line, not
        # a timestamp; parsing them into an age would raise and take the whole
        # diagnostics operation down -- the one channel that must survive.
        if stamp is not None and math.isfinite(stamp):
            newest = stamp
        lower = line.lower()
        if (re.search(r"\boom\b", lower) or "out of memory" in lower):
            signature = "oom"
        elif "timed out" in lower:
            signature = "timeout"
        elif "traceback (most recent call last)" in lower:
            signature = "python_traceback"
        elif "cannot write host metrics ring" in lower:
            signature = "sampler_refused"
            match = re.search(r"record_bytes=(\d{1,20})", line)
            if match is not None:
                out["refused_record_bytes"] = int(match.group(1))
        elif "main process exited" in lower or "failed with" in lower:
            signature = "exited"
        elif "finished " in lower:
            signature = "finished"
        elif "starting " in lower:
            signature = "starting"
        else:
            signature = "other"
        signatures.append(signature)
    if newest is not None:
        try:
            out["newest_age_sec"] = max(0, int(now - newest))
        except (ValueError, TypeError, OverflowError):
            pass
    for signature in HOST_METRICS_JOURNAL_SIGNATURES:
        if signature in signatures:
            out["signature"] = signature
            break
    return out


def _collect_host_metrics_runtime(now):
    """Fixed-shape, read-only health of the #2578 sampler units (no raw text)."""
    return {
        "service_state": _host_metrics_runtime_state(HOST_METRICS_SERVICE_UNIT),
        "service_enabled": _host_metrics_runtime_enabled(
            HOST_METRICS_SERVICE_UNIT),
        "timer_state": _host_metrics_runtime_state(HOST_METRICS_TIMER_UNIT),
        "timer_enabled": _host_metrics_runtime_enabled(
            HOST_METRICS_TIMER_UNIT),
        **_host_metrics_runtime_properties(),
        "journal": _host_metrics_runtime_journal(now),
    }


def _collect_host_metrics(home_root=None, now=None):
    """Project the fixed host metrics ring (#2578) without exposing its file.

    The ring lives at the first of the reviewed candidate directories under
    the runtime user's home (``~/.local/state/docich/host-metrics``, then
    ``~/.local/share/docich/host-metrics``, then ``~/docich-host-metrics``).
    ``main`` passes the runtime user's home explicitly (``soren.parent``); this
    projection never resolves a path from config or the environment, because
    the location is part of the sampler contract and the ring is reboot-
    persistent evidence that must not follow a mutable state_dir. Only fixed
    contract fields are emitted: never a path, a raw line or free text.
    ``ring_bytes`` is the bounded byte count actually read (0 when absent or
    refused), so the ring's on-disk size stays measurable.
    """
    now = int(time.time()) if now is None else int(now)
    home = Path(home_root) if home_root is not None else PROD_ROOT.parent
    result = {
        "status": "absent",
        "retention": {
            "interval_sec": INTERVAL_SEC,
            "max_points": MAX_POINTS,
            "max_bytes": MAX_BYTES,
        },
        "unit_order": list(UNIT_ORDER),
        "ring_bytes": 0,
        "points_available": 0,
        "points": 0,
        "samples_omitted": 0,
        "oldest_age_sec": None,
        "newest_age_sec": None,
        "ring_path_kind": None,
        "boots": 0,
        "current_boot": None,
        "spans_reboot": False,
        # Read-only health of the sampler units themselves: a stopped, failing
        # or OOM-killed sampler must be visible through this same section
        # instead of silently reading as an absent ring (#2578 deploy evidence).
        "runtime": _collect_host_metrics_runtime(now),
        "samples": [],
    }
    fd = None
    kind = None
    refused = None
    info = None
    try:
        # The writer skips candidates it cannot use; the reader must too, or a
        # dead first candidate (unreadable, or a symlink/directory where the
        # ring belongs) hides a live ring further down the list. The first
        # refusal is remembered and reported only when no candidate yielded
        # evidence -- absence is never reported while a ring exists.
        for name, relpath in HOST_METRICS_RING_CANDIDATES:
            path = home / relpath / "ring.jsonl"
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            except OSError:
                if refused is None:
                    refused = name
                continue
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                if refused is None:
                    refused = name
                os.close(fd)
                fd = None
                continue
            kind = name
            break
        if fd is None or info is None:
            if refused is not None:
                return {**result, "status": "unreadable"}
            return result
        if info.st_size > MAX_BYTES:
            # Compaction failed; a partial read of the newest lines would look
            # authoritative while silently missing retained history.
            return {**result, "status": "invalid",
                    "ring_path_kind": kind}
        raw = os.read(fd, HOST_METRICS_MAX_READ_BYTES + 1)
        if len(raw) > HOST_METRICS_MAX_READ_BYTES:
            return {**result, "status": "invalid", "ring_path_kind": kind}
        # Bounded bytes actually read. It is a count, never a path, and it
        # stays at 0 when nothing was read (absent/unreadable/refused).
        result["ring_bytes"] = min(len(raw), MAX_BYTES)
        # Which fixed candidate was read: an enum, never the path itself.
        result["ring_path_kind"] = kind
    except (OSError, ValueError):
        # Permission/IO errors and the ``O_NOFOLLOW`` symlink refusal.
        return {**result, "status": "unreadable"}
    finally:
        if fd is not None:
            os.close(fd)

    records = []
    for line in raw.splitlines():
        parsed = _host_metrics_line(line, now)
        if parsed is not None:
            records.append(parsed)
    if not records:
        # Present but nothing parseable: empty file, torn lines, or a schema
        # version this collector does not know (never guessed at).
        return {**result, "status": "invalid"}
    records = records[-MAX_POINTS:]

    # Per-interval deltas only between consecutive records of the same boot.
    # Both sides must also carry the source, and a null boot never matches:
    # a degraded record is not evidence about the interval (docich#2578).
    intervals = []
    previous = None
    for record in records:
        delta = {
            "cpu_busy_pct": None,
            "disk_read_sectors": None,
            "disk_write_sectors": None,
            "disk_io_ms": None,
        }
        same_boot = (
            previous is not None
            and record["boot"] is not None
            and previous["boot"] == record["boot"]
        )
        if same_boot:
            if previous["cpu"] is not None and record["cpu"] is not None:
                d_total = record["cpu"][0] - previous["cpu"][0]
                d_idle = record["cpu"][1] - previous["cpu"][1]
                d_iowait = record["cpu"][2] - previous["cpu"][2]
                if d_total > 0:
                    busy = 100.0 * (d_total - d_idle - d_iowait) / d_total
                    delta["cpu_busy_pct"] = round(
                        min(100.0, max(0.0, busy)), 2)
            if (previous["disk_sectors"] is not None
                    and record["disk_sectors"] is not None):
                # A counter reset inside one boot is not negative I/O; clamp
                # it to zero instead of projecting an impossible value.
                delta["disk_read_sectors"] = max(
                    0, record["disk_sectors"][0] - previous["disk_sectors"][0])
                delta["disk_write_sectors"] = max(
                    0, record["disk_sectors"][1] - previous["disk_sectors"][1])
            if previous["disk_io_ms"] is not None and record["disk_io_ms"] is not None:
                delta["disk_io_ms"] = max(
                    0, record["disk_io_ms"] - previous["disk_io_ms"])
        intervals.append(delta)
        previous = record

    samples = []
    for record, delta in zip(records, intervals):
        load = record["load"]
        samples.append({
            "age_sec": max(0, now - record["t"]),
            "boot": record["boot"],
            "t": record["t"],
            "uptime_s": record["uptime_s"],
            "load1": None if load is None else round(load[0], 2),
            "load5": None if load is None else round(load[1], 2),
            "load15": None if load is None else round(load[2], 2),
            "cpu_busy_pct": delta["cpu_busy_pct"],
            "mem_available_kb": record["mem"]["available"],
            "mem_total_kb": record["mem"]["total"],
            "swap_free_kb": record["mem"]["swap_free"],
            "swap_total_kb": record["mem"]["swap_total"],
            "dirty_kb": record["mem"]["dirty"],
            "writeback_kb": record["mem"]["writeback"],
            "psi_cpu_some10": _host_metrics_round(record["psi"][0][0]),
            "psi_cpu_full10": _host_metrics_round(record["psi"][0][1]),
            "psi_io_some10": _host_metrics_round(record["psi"][1][0]),
            "psi_io_full10": _host_metrics_round(record["psi"][1][1]),
            "psi_mem_some10": _host_metrics_round(record["psi"][2][0]),
            "psi_mem_full10": _host_metrics_round(record["psi"][2][1]),
            "disk_read_sectors": delta["disk_read_sectors"],
            "disk_write_sectors": delta["disk_write_sectors"],
            "disk_io_ms": delta["disk_io_ms"],
            "units": record["units"],
            "down_units": _host_metrics_down_units(record["units"]),
        })
    samples = _host_metrics_trim_samples(samples, SAMPLES_MAX)

    newest = records[-1]
    oldest = records[0]
    # A future timestamp (clock step) is clamped to age 0 rather than reported
    # as negative age; it is not evidence of health either way.
    newest_age_sec = max(0, now - newest["t"])
    # Only non-null boot IDs identify a reboot; a null boot is unknown and must
    # not collapse into a fake "same boot" or a fake second boot.
    boots = {record["boot"] for record in records if record["boot"] is not None}
    current_boot = next(
        (record["boot"] for record in reversed(records)
         if record["boot"] is not None),
        None,
    )
    result.update({
        "status": "stale" if newest_age_sec > STALE_SEC else "ok",
        "points_available": len(records),
        "points": len(samples),
        "oldest_age_sec": max(0, now - oldest["t"]),
        "newest_age_sec": newest_age_sec,
        "boots": len(boots),
        "current_boot": current_boot,
        "spans_reboot": len(boots) > 1,
        "samples": samples,
    })
    return result


CPU_PROFILE_REPORT = Path("/tmp/docich-cpu-profile-latest.json")
CPU_PROFILE_MAX_BYTES = 32768
CPU_PROFILE_MAX_COMPONENTS = 30
CPU_PROFILE_MAX_SPAWNS = 30
CPU_PROFILE_MAX_TELEMETRY = 8
CPU_PROFILE_TELEMETRY_COUNTERS = (
    "cycles", "awaits", "observes", "decides", "acts", "waits",
    "actions_completed", "hotload_publish_failures",
    "captures", "capture_spawns", "brain_spawns",
)
CPU_PROFILE_TELEMETRY_TIMERS = (
    "fence_lock_s", "observe_s", "decide_s", "act_s", "hotload_publish_s",
    "capture_s",
)
# Output-pressure caps. The producer already orders both lists busiest-first,
# so only the tail is dropped, and the omitted counts stay visible.
CPU_PROFILE_BUDGET_COMPONENTS = 10
CPU_PROFILE_BUDGET_SPAWNS = 10
# Last-resort floor. Even under the hardest output pressure the busiest rows
# stay, so the projection can still name the top consumers / spawn paths
# (azumag/docich#970) rather than showing host totals only.
CPU_PROFILE_FLOOR_COMPONENTS = 5
CPU_PROFILE_FLOOR_SPAWNS = 5
CPU_PROFILE_FRESH_SEC = 900


# Fixed broadcast-audio gap measurement (docich#1811). The one-shot reviewed
# helper writes this bounded report; the collector projects only fixed fields.
AUDIO_GAP_REPORT = Path("/tmp/docich-audio-gap-latest.json")
AUDIO_GAP_MAX_BYTES = 32768
AUDIO_GAP_FRESH_SEC = 900
AUDIO_GAP_MAX_ITEMS = 50

# Read-only projection of the audio-priority keeper (docich#1811): the
# root-owned installed copies vs the deployed tree, the systemd unit state,
# the keeper process, per-target thread priorities, and the hanjuku mirror's
# effective capture framerate. Nothing here mutates the VM.
AUDIO_PRIORITY_SCRIPT = Path("/usr/local/libexec/azumag-vm-ops/audio_priority/priority.py")
AUDIO_PRIORITY_UNIT_FILE = Path("/etc/systemd/system/docich-audio-priority.service")
AUDIO_PRIORITY_SERVICE = "docich-audio-priority"
AUDIO_PRIORITY_MAX_FILE_BYTES = 262144
AUDIO_PRIORITY_TARGET_NICE = -10
AUDIO_PRIORITY_KINDS = ("retroarch", "pulseaudio", "encoder-ffmpeg", "twica-feeder")
AUDIO_PRIORITY_MAX_PIDS_PER_KIND = 8
AUDIO_PRIORITY_JOURNAL_LINES = 400
AUDIO_PRIORITY_ENABLED_STATES = frozenset({
    "enabled", "enabled-runtime", "disabled", "masked", "masked-runtime",
    "not-found", "static", "alias", "linked", "linked-runtime", "indirect", "bad",
})


def _cpu_profile_number(value, *, maximum=10**12):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    value = float(value)
    if value < 0 or value > maximum:
        return None
    return int(value) if value.is_integer() else value


def _cpu_profile_label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        return None
    if value in {
        "retroarch", "x_server", "xdotool", "x_capture_tool", "x_query_tool",
        "audio_server", "audio_cli", "media_player", "browser", "obs", "tmux",
        "node", "sshd", "tailscale", "container_runtime", "curl", "git", "sleep",
        "inotifywait", "jq", "cat", "grep", "sed", "awk", "tail", "head",
        "cut", "tr", "wc", "date", "stat", "ps", "pgrep", "find", "sort",
        "readlink", "realpath", "basename", "dirname", "tee", "touch", "rm",
        "mv", "mkdir", "chmod", "cmp", "env", "nice", "timeout", "cksum",
        "sha256sum", "mktemp", "flock", "xargs",
        "kernel", "shell", "python", "other", "profiler",
    }:
        return value
    if re.fullmatch(r"ffmpeg:(?:capture|stream|x11grab|other)", value):
        return value
    if re.fullmatch(r"(?:game|docich):[a-z0-9-]{1,32}", value):
        return value
    if re.fullmatch(r"(?:py|sh):[A-Za-z0-9_.-]{1,48}", value):
        return value
    if re.fullmatch(r"worker:[a-z0-9_-]{1,48}", value):
        return value
    return None


def _cpu_profile_comm_label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,15}", value):
        return None
    return value


def _cpu_profile_safe_label(value):
    """Fixed-shape label for telemetry game/brain names (no paths/argv)."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        return None
    return value


def _collect_cpu_profile(now, path=CPU_PROFILE_REPORT):
    """Project one fixed profiler report without exposing arbitrary /tmp JSON."""
    result = {
        "schema_version": 1,
        "status": "missing",
        "present": False,
        "readable": False,
    }
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= CPU_PROFILE_MAX_BYTES:
            return {**result, "present": True, "status": "invalid"}
        raw = os.read(fd, CPU_PROFILE_MAX_BYTES + 1)
        if len(raw) > CPU_PROFILE_MAX_BYTES:
            return {**result, "present": True, "status": "invalid"}
        data = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return result
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {**result, "present": True, "status": "unreadable"}
    finally:
        if fd is not None:
            os.close(fd)

    if not isinstance(data, dict) or data.get("schema") != "docich.cpu_profile.v1":
        return {**result, "present": True, "status": "invalid"}
    meta = data.get("meta")
    host = data.get("host")
    if not isinstance(meta, dict) or not isinstance(host, dict):
        return {**result, "present": True, "status": "invalid"}

    scenario = meta.get("scenario")
    generated_at = _cpu_profile_number(meta.get("generated_at"), maximum=253402300799)
    if (not isinstance(scenario, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", scenario)
            or generated_at is None):
        return {**result, "present": True, "status": "invalid"}
    age_sec = int(now - generated_at)
    if age_sec < -5:
        return {**result, "present": True, "status": "invalid"}

    projected_meta = {"scenario": scenario, "generated_at": int(generated_at)}
    for key, maximum in {
        "elapsed_sec": 1000,
        "interval_sec": 20,
        "samples": 10000,
        "ncpu": 4096,
        "worker_pidfiles_resolved": 10000,
        "profiler_cpu_sec": 1000,
    }.items():
        value = _cpu_profile_number(meta.get(key), maximum=maximum)
        if value is not None:
            projected_meta[key] = value

    projected_host = {}
    for key, maximum in {
        "cpu_busy_pct": 100,
        "cpu_iowait_pct": 100,
        "cpu_busy_pct_p50": 100,
        "cpu_busy_pct_p95": 100,
        "load1_p50": 100000,
        "load1_p95": 100000,
        "runnable_p50": 100000,
        "runnable_p95": 100000,
        "forks": 10**9,
        "forks_per_sec": 10**7,
        "ctxt_per_sec": 10**9,
        "processes_start": 10**7,
        "processes_end": 10**7,
        "processes_max": 10**7,
    }.items():
        value = _cpu_profile_number(host.get(key), maximum=maximum)
        if value is not None:
            projected_host[key] = value

    components = []
    raw_components = data.get("components")
    if isinstance(raw_components, list):
        for item in raw_components[:CPU_PROFILE_MAX_COMPONENTS]:
            if not isinstance(item, dict):
                continue
            label = _cpu_profile_label(item.get("component"))
            if label is None:
                continue
            row = {"component": label}
            for key, maximum in {
                "cpu_pct": 10**6,
                "cpu_share_pct": 100,
                "processes": 10**7,
                "spawned": 10**9,
                "vcs_per_sec": 10**9,
                "nvcs_per_sec": 10**9,
                "rss_kb": 10**12,
                "threads": 10**7,
            }.items():
                value = _cpu_profile_number(item.get(key), maximum=maximum)
                if value is not None:
                    row[key] = value
            components.append(row)

    spawns = []
    raw_spawns = data.get("spawns")
    if isinstance(raw_spawns, list):
        for item in raw_spawns[:CPU_PROFILE_MAX_SPAWNS]:
            if not isinstance(item, dict):
                continue
            component = _cpu_profile_label(item.get("component"))
            spawner = _cpu_profile_label(item.get("spawner"))
            count = _cpu_profile_number(item.get("count"), maximum=10**9)
            if component is None or spawner is None or count is None:
                continue
            spawns.append({"component": component, "spawner": spawner, "count": int(count)})

    telemetry = []
    raw_telemetry = data.get("telemetry")
    if isinstance(raw_telemetry, dict):
        raw_snapshots = raw_telemetry.get("snapshots")
        if isinstance(raw_snapshots, list):
            for item in raw_snapshots[:CPU_PROFILE_MAX_TELEMETRY]:
                if not isinstance(item, dict):
                    continue
                role = item.get("role")
                if role not in ("agent", "corner"):
                    continue
                game = _cpu_profile_safe_label(item.get("game"))
                brain = _cpu_profile_safe_label(item.get("brain"))
                if game is None or brain is None:
                    continue
                row = {"role": role, "game": game, "brain": brain,
                       "counters": {}, "seconds": {}}
                counters = item.get("counters")
                if isinstance(counters, dict):
                    for key in CPU_PROFILE_TELEMETRY_COUNTERS:
                        value = _cpu_profile_number(counters.get(key), maximum=10**9)
                        if value is not None:
                            row["counters"][key] = int(value)
                seconds = item.get("seconds")
                if isinstance(seconds, dict):
                    for key in CPU_PROFILE_TELEMETRY_TIMERS:
                        value = _cpu_profile_number(seconds.get(key), maximum=10**6)
                        if value is not None:
                            row["seconds"][key] = value
                written_at = _cpu_profile_number(item.get("written_at"),
                                                maximum=253402300799)
                if written_at is not None:
                    row["written_at"] = int(written_at)
                telemetry.append(row)

    # Compact summary that survives output pressure: even when the per-row
    # lists are trimmed to nothing, the top CPU consumers and spawn paths stay
    # visible (azumag/docich#970). The byte size is not a fixed cap: in the
    # synthetic fixture the value part is 58B usually (217B with long labels)
    # for cpu_top and 75B usually (375B with long labels) for spawn_top; labels
    # are already bounded to 64 chars and sanitized by _cpu_profile_label.
    cpu_top_parts = []
    for row in components[:3]:
        component = row.get("component")
        pct = row.get("cpu_pct")
        if isinstance(pct, (int, float)) and not isinstance(pct, bool):
            cpu_top_parts.append(f"{component} {pct:.0f}%")
        else:
            cpu_top_parts.append(str(component))
    cpu_top = " | ".join(cpu_top_parts)
    if len(components) > 3:
        # The aggregate tail is labeled `others` (plural) so it cannot be
        # confused with a real `other` component row in the head.
        others = 0.0
        for row in components[3:]:
            pct = row.get("cpu_pct")
            if isinstance(pct, (int, float)) and not isinstance(pct, bool):
                others += pct
        cpu_top = (cpu_top + f" | others {others:.0f}%") if cpu_top else f"others {others:.0f}%"

    spawn_top_parts = []
    for row in spawns[:3]:
        component = row.get("component")
        spawner = row.get("spawner")
        if component is None or spawner is None:
            continue
        count = row.get("count")
        if isinstance(count, (int, float)) and not isinstance(count, bool):
            spawn_top_parts.append(f"{component}<-{spawner} {count:.0f}")
        else:
            spawn_top_parts.append(f"{component}<-{spawner}")
    spawn_top = " | ".join(spawn_top_parts)

    # The residual `other` component is otherwise opaque. Expose only the
    # profiler's sanitized comm labels (<=16 chars, lowercase) and their CPU,
    # so the short-lived/generic consumers can be attributed without emitting
    # argv, paths or PIDs.
    other_top_parts = []
    raw_other = data.get("other_comms")
    if isinstance(raw_other, list):
        for item in raw_other[:5]:
            if not isinstance(item, dict):
                continue
            comm = _cpu_profile_comm_label(item.get("comm"))
            pct = _cpu_profile_number(item.get("cpu_pct"), maximum=10**6)
            if comm is None or pct is None:
                continue
            other_top_parts.append(f"{comm} {pct:.0f}%")
    other_top = " | ".join(other_top_parts)

    return {
        "schema_version": 1,
        "status": "ok" if age_sec <= CPU_PROFILE_FRESH_SEC else "stale",
        "present": True,
        "readable": True,
        "age_sec": age_sec,
        "meta": projected_meta,
        "host": projected_host,
        "components": components,
        "components_truncated": max(len(raw_components) - len(components), 0)
            if isinstance(raw_components, list) else 0,
        "spawns": spawns,
        "cpu_top": cpu_top,
        "spawn_top": spawn_top,
        "other_top": other_top,
        "telemetry": telemetry,
    }


def _collect_audio_gaps(now, path=AUDIO_GAP_REPORT):
    """Project one fixed broadcast-audio gap measurement (docich#1811) without
    exposing arbitrary /tmp JSON. The helper only records the encoder input
    monitor and counts digital-zero runs, so this projection carries the fixed
    counters and never raw audio or paths."""
    result = {
        "schema_version": 1,
        "status": "missing",
        "present": False,
        "readable": False,
    }
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= AUDIO_GAP_MAX_BYTES:
            return {**result, "present": True, "status": "invalid"}
        raw = os.read(fd, AUDIO_GAP_MAX_BYTES + 1)
        if len(raw) > AUDIO_GAP_MAX_BYTES:
            return {**result, "present": True, "status": "invalid"}
        data = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return result
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {**result, "present": True, "status": "unreadable"}
    finally:
        if fd is not None:
            os.close(fd)

    if not isinstance(data, dict) or data.get("schema") != "docich.audio_gap.v1":
        return {**result, "present": True, "status": "invalid"}
    meta = data.get("meta")
    gaps = data.get("gaps")
    if not isinstance(meta, dict) or not isinstance(gaps, dict):
        return {**result, "present": True, "status": "invalid"}

    generated_at = _cpu_profile_number(meta.get("generated_at"), maximum=253402300799)
    # The methodology (#1811) is the encoder input monitor at 48kHz stereo,
    # so anything else is not this measurement.
    if (meta.get("monitor") != "soren_null.monitor"
            or meta.get("rate") != 48000 or meta.get("channels") != 2
            or generated_at is None):
        return {**result, "present": True, "status": "invalid"}
    duration = _cpu_profile_number(meta.get("duration_sec"), maximum=10000)
    if duration is None or not 80 <= duration <= 120:
        return {**result, "present": True, "status": "invalid"}
    ratio = meta.get("nonzero_frame_ratio")
    if (isinstance(ratio, bool) or not isinstance(ratio, (int, float))
            or not math.isfinite(ratio) or not 0 <= ratio <= 1):
        return {**result, "present": True, "status": "invalid"}

    age_sec = int(now - generated_at)
    if age_sec < -5:
        return {**result, "present": True, "status": "invalid"}

    count = _cpu_profile_number(gaps.get("count"), maximum=10000)
    total_ms = _cpu_profile_number(gaps.get("total_ms"), maximum=10_000_000)
    max_ms = _cpu_profile_number(gaps.get("max_ms"), maximum=1000)
    long_silences = _cpu_profile_number(gaps.get("long_silences"), maximum=100_000)
    if count is None or total_ms is None or max_ms is None or long_silences is None:
        return {**result, "present": True, "status": "invalid"}

    raw_items = gaps.get("items")
    items = []
    if isinstance(raw_items, list):
        for item in raw_items:
            if len(items) >= AUDIO_GAP_MAX_ITEMS:
                break
            if not isinstance(item, dict):
                continue
            start_ms = _cpu_profile_number(item.get("start_ms"), maximum=10_000_000)
            ms = _cpu_profile_number(item.get("ms"), maximum=1000)
            if start_ms is None or ms is None:
                continue
            items.append({"start_ms": start_ms, "ms": ms})

    return {
        "schema_version": 1,
        "status": "ok" if age_sec <= AUDIO_GAP_FRESH_SEC else "stale",
        "present": True,
        "readable": True,
        "age_sec": age_sec,
        "meta": {
            "generated_at": int(generated_at),
            "monitor": "soren_null.monitor",
            "rate": 48000,
            "channels": 2,
            "duration_sec": round(duration, 2),
            "nonzero_frame_ratio": round(ratio, 4),
        },
        "gaps": {
            "count": count,
            "total_ms": total_ms,
            "max_ms": max_ms,
            "long_silences": long_silences,
            "items": items,
        },
    }


def _audio_priority_sha256(path, limit=AUDIO_PRIORITY_MAX_FILE_BYTES):
    """Hash one installed copy without following symlinks; None when the
    file is absent, oversized, or not a regular file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    digest = hashlib.sha256()
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            return None
        remaining = info.st_size
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    return digest.hexdigest()


def _audio_priority_module():
    """Load the keeper's own classification from the deployed tree so the
    target summary can never drift from priority.py's matching rules.
    Returns None whenever the reviewed module cannot be loaded; the summary
    then degrades to `classification: unavailable` instead of guessing."""
    path = PROD_ROOT / "ops" / "audio_priority" / "priority.py"
    name = "docich_ops_audio_priority"
    try:
        spec = _importlib_util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            return None
        module = _importlib_util.module_from_spec(spec)
        # dataclassの型解決はsys.modulesを参照するため、実行前に登録する。
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(name, None)
            raise
    except Exception:
        return None
    return module if hasattr(module, "wanted") and hasattr(module, "Proc") else None


def _audio_priority_thread_nice(proc_root, pid, tid):
    """Read one task's current nice from /proc/<pid>/task/<tid>/stat. The comm
    field may contain spaces or ')', so split after the last ')' like the
    keeper's own _thread() parser."""
    text = _read_text_capped(proc_root / str(pid) / "task" / str(tid) / "stat", limit=2048)
    if not text:
        return None
    rest = text.rsplit(")", 1)
    if len(rest) != 2:
        return None
    fields = rest[1].split()
    try:
        return int(fields[16])
    except (IndexError, ValueError):
        return None


def _audio_priority_cgroup(proc_root, pid):
    """Project the unified cgroup path of one audio process (#2008).

    A read-only, bounded system path. It answers a question diagnostics could
    not answer before: whether the shared PulseAudio server lives inside either
    BGM unit's cgroup (killed by that unit's restart, 2026-10-11 05:55/08:05)
    or under the user manager as intended. Anything unexpected is projected as
    None, never guessed.
    """
    raw = _read_text_capped(proc_root / str(pid) / "cgroup", limit=4096)
    if not raw:
        return None
    for line in raw.splitlines():
        # Unified hierarchy is the only line we read: "0::/system.slice/x.service".
        if not line.startswith("0::"):
            continue
        path = line[3:].strip()
        if not path.startswith("/") or len(path) > 256:
            return None
        if not all(ch.isalnum() or ch in "/@._:-" for ch in path):
            return None
        return path
    return None


def _audio_priority_bgm_cgroup_owner(path):
    """Return the fixed BGM owner whose unit cgroup contains ``path``."""
    if not isinstance(path, str):
        return None
    for owner, unit in (("soren", _BGM_SOREN_UNIT), ("docich", _BGM_DOCICH_UNIT)):
        needle = "/" + unit
        if path.endswith(needle) or needle + "/" in path:
            return owner
    return None


def _audio_priority_scan(proc_root, uid, module):
    """One bounded /proc pass. Returns (targets, keeper, mirror):
    targets maps each keeper kind to a bounded summary, keeper is the keeper
    process dict, mirror is the hanjuku mirror ffplay summary."""
    targets = {
        kind: {"present": False, "processes": 0, "threads": 0,
               "max_nice": None, "at_target": 0, "cgroup": None}
        for kind in AUDIO_PRIORITY_KINDS
    }
    keeper = {"present": False, "pid": None, "threads": 0}
    mirror = {"present": False, "framerate": None}
    try:
        names = os.listdir(proc_root)
    except OSError:
        return targets, keeper, mirror
    try:
        pids = sorted(int(name) for name in names if name.isdigit())
    except ValueError:
        return targets, keeper, mirror
    wanted = getattr(module, "wanted", None)
    proc_cls = getattr(module, "Proc", None)
    for pid in pids[:4000]:
        base = proc_root / str(pid)
        comm = _read_text_capped(base / "comm", limit=64)
        if not comm:
            continue
        comm = comm.strip()
        cmdline = _read_text_capped(base / "cmdline", limit=4096)
        argv = tuple(part for part in (cmdline or "").split("\0") if part)
        try:
            owner = os.stat(base).st_uid
        except OSError:
            continue
        if comm.startswith("python") and any(
                arg.endswith("audio_priority/priority.py") for arg in argv):
            try:
                threads = len(os.listdir(base / "task"))
            except OSError:
                threads = 0
            keeper = {"present": True, "pid": pid, "threads": threads}
            continue
        if comm == "ffplay" and "x11grab" in argv:
            # presentation.py L484 launches the mirror ffplay with the
            # single-dash "-framerate" (ffmpeg input option), not "--framerate";
            # accept both spellings so the effective value is readable either way.
            for index, arg in enumerate(argv):
                if arg in ("--framerate", "-framerate") and index + 1 < len(argv):
                    try:
                        mirror = {"present": True,
                                  "framerate": min(max(int(argv[index + 1]), 0), 240)}
                    except ValueError:
                        mirror = {"present": True, "framerate": None}
                    break
            else:
                mirror = {"present": True, "framerate": None}
            continue
        if wanted is None or proc_cls is None or owner != uid:
            continue
        try:
            proc = proc_cls(pid=pid, uid=owner, comm=comm, argv=argv)
        except TypeError:
            # The deployed keeper's Proc grew required fields; never guess.
            continue
        kind = wanted(proc, uid)
        if kind not in targets:
            continue
        summary = targets[kind]
        summary["present"] = True
        if summary["processes"] < AUDIO_PRIORITY_MAX_PIDS_PER_KIND:
            summary["processes"] += 1
        # The first process of each kind defines its owning cgroup; one bounded
        # path per kind is what the #2008 safety question needs.
        if summary["cgroup"] is None:
            cgroup = _audio_priority_cgroup(proc_root, pid)
            summary["cgroup"] = cgroup
            if kind == "pulseaudio":
                bgm_owner = _audio_priority_bgm_cgroup_owner(cgroup)
                if bgm_owner is not None:
                    summary["bgm_cgroup_owner"] = bgm_owner
        try:
            tids = os.listdir(base / "task")
        except OSError:
            continue
        for tid in tids:
            nice = _audio_priority_thread_nice(proc_root, pid, tid)
            if nice is None:
                continue
            summary["threads"] += 1
            summary["max_nice"] = nice if summary["max_nice"] is None else max(summary["max_nice"], nice)
            if nice <= AUDIO_PRIORITY_TARGET_NICE:
                summary["at_target"] += 1
    return targets, keeper, mirror


def _audio_priority_journal_tail(timeout=5):
    """Bounded recent keeper journal text, or None when journalctl is
    unavailable or refuses the reader (e.g. no membership). Output never
    leaves this collector; only fixed counters are projected."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    try:
        proc = subprocess.run(
            ["journalctl", "-u", f"{AUDIO_PRIORITY_SERVICE}.service",
             "--since", "-24h", "-n", str(AUDIO_PRIORITY_JOURNAL_LINES),
             "--no-pager", "-o", "cat"],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout or ""


def _collect_audio_priority(proc_root=Path("/proc"), uid=None,
                            script_path=None, unit_file=None,
                            deployed_script=None, deployed_unit=None):
    """Read-only projection of the audio-priority keeper state (docich#1811).

    Every sub-part fails open: a missing file, an unreadable journal, or an
    unavailable systemd query degrades to `None`/`unknown` and never raises,
    so one broken probe cannot blank the rest of diagnostics. The section
    never mutates the VM and never affects the top-level payload status; the
    owner reads the composite `status` to see whether the installed root-owned
    copies still match the deployed reviewed tree."""
    if uid is None:
        uid = os.getuid()
    script_path = Path(script_path) if script_path is not None else AUDIO_PRIORITY_SCRIPT
    unit_file = Path(unit_file) if unit_file is not None else AUDIO_PRIORITY_UNIT_FILE
    deployed_script = (Path(deployed_script) if deployed_script is not None
                       else PROD_ROOT / "ops" / "audio_priority" / "priority.py")
    deployed_unit = (Path(deployed_unit) if deployed_unit is not None
                     else PROD_ROOT / "ops" / "audio_priority" / "docich-audio-priority.service")

    files = {}
    for label, installed, deployed in (
            ("script", script_path, deployed_script),
            ("unit", unit_file, deployed_unit)):
        installed_sha = _audio_priority_sha256(installed)
        if installed_sha is None:
            # An absent copy carries its whole fact in present=false; the
            # huge-telemetry envelope has no room for null padding.
            files[label] = {"present": False}
            continue
        deployed_sha = _audio_priority_sha256(deployed)
        files[label] = {
            "present": True,
            # 16-hex prefix + the boolean verdict is the evidence; the full
            # digest of the deployed side is reproducible from the repo.
            "sha256_16": installed_sha[:16],
            "matches_deployed": installed_sha == deployed_sha,
        }

    service = {}
    result = _systemctl_system(["is-enabled", AUDIO_PRIORITY_SERVICE])
    if result is not None and result[1] in AUDIO_PRIORITY_ENABLED_STATES:
        service["enabled"] = result[1]
    active = _unit_is_active(AUDIO_PRIORITY_SERVICE, scope="system")
    if active is not None:
        service["active"] = active
    result = _systemctl_system(
        ["show", AUDIO_PRIORITY_SERVICE, "--property=SubState",
         "--property=NRestarts", "--property=ExecMainStartTimestamp"])
    if result is not None and result[0] == 0:
        # systemctl show prints Key=Value lines in its own property order,
        # never the request order, so parse by label -- the positional read
        # mis-assigned SubState ("running") into started_at in production.
        for line in result[1].splitlines():
            key, sep, value = line.partition("=")
            if not sep:
                continue
            key = key.strip()
            value = value.strip()
            if key == "SubState" and re.fullmatch(r"[a-z]+", value):
                service["sub_state"] = value
            elif key == "NRestarts" and re.fullmatch(r"\d{1,7}", value):
                service["n_restarts"] = int(value)
            elif (key == "ExecMainStartTimestamp" and 0 < len(value) <= 64
                  and re.fullmatch(r"[0-9A-Za-z:+\- ]+", value)):
                service["started_at"] = value

    module = _audio_priority_module()
    targets, keeper, mirror = _audio_priority_scan(
        proc_root, uid, module if module is not None else None)

    # Zero counters and empty breakdowns are omitted (absence means zero) so
    # the idle shape stays byte-cheap under the huge-telemetry envelope.
    journal = {"available": False}
    reniced_by_kind = {}
    text = _audio_priority_journal_tail()
    if text is not None:
        journal["available"] = True
        reniced = warnings = scan_failures = restarts = 0
        for line in text.splitlines():
            if line.startswith("audio-priority: reniced "):
                reniced += 1
                match = re.search(r"kind=([a-z-]+)", line)
                kind = match.group(1) if match else "other"
                if kind not in AUDIO_PRIORITY_KINDS:
                    kind = "other"
                reniced_by_kind[kind] = reniced_by_kind.get(kind, 0) + 1
            elif line.startswith("audio-priority: warning"):
                warnings += 1
            elif line.startswith("audio-priority: scan failed"):
                scan_failures += 1
            elif line.startswith("audio-priority: started "):
                restarts += 1
        if reniced:
            journal["reniced_24h"] = reniced
        if warnings:
            journal["warnings_24h"] = warnings
        if scan_failures:
            journal["scan_failures_24h"] = scan_failures
        if restarts:
            journal["restarts_24h"] = restarts
    if reniced_by_kind:
        journal["reniced_by_kind"] = reniced_by_kind

    enabled = service.get("enabled")
    if enabled == "not-found":
        status = "missing"
    elif enabled is None and "active" not in service:
        status = "unknown"
    elif (service.get("active") is True and keeper["present"]
          and files["script"].get("matches_deployed") is True
          and files["unit"].get("matches_deployed") is True):
        status = "ok"
    else:
        status = "degraded"

    # Absent targets/kinds and unknown service fields are omitted rather than
    # serialized as null so the fixed section stays small under the envelope.
    section = {
        "schema_version": 1,
        "status": status,
        "uid": uid,
        "service": service,
        "files": files,
        "targets": {kind: summary for kind, summary in targets.items()
                    if summary["present"]},
        "journal": journal,
    }
    if module is None:
        # The classification is worth its bytes only when it broke.
        section["classification"] = "unavailable"
    if keeper["present"]:
        section["keeper"] = keeper
    if mirror["present"]:
        section["mirror"] = mirror
    return section


BROWSER_OWNER_LABELS = (
    "soren-shared-overlay",
    "soren-game",
    "twica",
    "nethack-tiles",
    "obs",
    "webui",
    "other",
)
BROWSER_TYPE_LABELS = ("browser", "gpu", "renderer", "utility", "other")
BROWSER_CPU_SAMPLE_SEC = 0.5
# The first production samples still classified every Chromium child as
# "browser" even at 16 KiB. Read the full bounded line (64 KiB) and derive the
# type from the raw NUL-separated bytes at an argv boundary.
BROWSER_CMDLINE_BYTES = 65536
_BROWSER_EXECUTABLES = frozenset({
    "chrome",
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "headless_shell",
    "chrome-headless-shell",
})
_BROWSER_SKIPPED_EXECUTABLES = frozenset({"chrome_crashpad_handler"})


def _browser_read_cmdline(proc_root, pid, limit=BROWSER_CMDLINE_BYTES):
    """Read argv only to classify; the raw argv never leaves this module."""
    try:
        with open(proc_root / str(pid) / "cmdline", "rb") as fh:
            raw = fh.read(limit)
    except OSError:
        return None
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def _browser_read_stat(proc_root, pid):
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rpar = text.rfind(")")
    if rpar < 0:
        return None
    fields = text[rpar + 2:].split()
    try:
        return {
            "ppid": int(fields[1]),
            "ticks": int(fields[11]) + int(fields[12]),
            "starttime": int(fields[19]),
        }
    except (IndexError, ValueError):
        return None


def _browser_read_rss_kb(proc_root, pid):
    try:
        text = (proc_root / str(pid) / "status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1])
    return 0


def _browser_owner_label(argv):
    """Map a process/ancestor argv to a fixed owner label; no raw text escapes."""
    if not argv:
        return None
    joined = "\0".join(argv)
    exe = os.path.basename(argv[0])
    normalized = joined.lower().replace("-", "_")
    if ("shared_overlay.mjs" in joined
            or "start_shared_overlay_service.sh" in joined
            or "soren-shared-overlay" in joined
            or "docich-shared-overlay" in joined
            or "shared_overlay" in normalized
            or "soren_shared_overlay" in normalized
            or "docich_shared_overlay" in normalized):
        # One owner role covers both migration units (ADR 0006 stage 3):
        # soren-shared-overlay.service and docich-shared-overlay.service are
        # the same shared overlay, so diagnostics and the memory alert keep
        # working unchanged after the owner flag flips.
        return "soren-shared-overlay"
    if ("soviet_local" in joined
            or "soviet_local" in normalized
            or "soren_game" in normalized
            or "soren-game" in joined
            or "soren game" in joined.lower()):
        return "soren-game"
    if "twica" in normalized:
        return "twica"
    if ("nethack_tiles" in normalized
            or "nethack-tiles" in joined
            or "nethack tiles" in joined.lower()):
        return "nethack-tiles"
    if (exe in {"obs", "obs-studio", "obs-browser-page", "obs64"}
            or "obs_browser" in normalized
            or "obs-browser" in joined
            or "obs browser" in joined.lower()):
        return "obs"
    if ("docich_webui" in normalized
            or "docich-webui" in joined
            or "webui" in normalized):
        return "webui"
    return None


def _browser_read_type(proc_root, pid, limit=BROWSER_CMDLINE_BYTES):
    """Return (type, type_arg_offset, cmdline_bytes) from the raw cmdline.

    The argv split is not enough: production classified every Chromium child
    as "browser" even at 16 KiB, so the type is derived from the raw
    NUL-separated bytes at an argv boundary. Only the fixed label, offset and
    length leave this function; the bytes themselves never do.
    """
    try:
        with open(proc_root / str(pid) / "cmdline", "rb") as fh:
            raw = fh.read(limit)
    except OSError:
        return "browser", None, 0
    match = re.search(rb"(?:^|\x00)--type=([a-z-]+)", raw)
    if match is None:
        return "browser", None, len(raw)
    value = match.group(1).decode("ascii", "ignore")
    offset = match.start()
    if value == "gpu-process":
        return "gpu", offset, len(raw)
    if "renderer" in value:
        return "renderer", offset, len(raw)
    if "utility" in value:
        return "utility", offset, len(raw)
    return "other", offset, len(raw)


def _browser_owner_for_pid(proc_root, pid, stat, cmdlines):
    # Ancestors win over the Chromium process' own argv: a URL in the page
    # arguments must not re-label a browser launched by a known subsystem.
    current = stat["ppid"]
    for _ in range(10):
        if current <= 1:
            break
        argv = cmdlines.get(current)
        if argv is None:
            argv = _browser_read_cmdline(proc_root, current)
            cmdlines[current] = argv
        owner = _browser_owner_label(argv)
        if owner is not None:
            return owner
        parent_stat = _browser_read_stat(proc_root, current)
        parent = parent_stat["ppid"] if parent_stat else 1
        if parent == current:
            break
        current = parent
    # Only an orphaned Chromium (or one launched directly by an unclassified
    # parent) falls back to its own argv.
    return _browser_owner_label(cmdlines.get(pid)) or "other"


def _collect_browser_processes(proc_root=Path("/proc"), *,
                               sample_sec=BROWSER_CPU_SAMPLE_SEC,
                               sleep=time.sleep, clock=time.monotonic,
                               clk_tck=None):
    """Read-only Chromium inventory by fixed owner/type labels (#970 follow-up).

    Answers "which browser/view is eating CPU" without exposing any cmdline,
    URL, path or PID. Only fixed owner/type labels, counts, CPU percentages,
    RSS and age are emitted. A short two-sample CPU delta separates an idle
    helper from a busy renderer; an unavailable /proc fails open to
    ``unknown`` instead of failing the whole diagnostics operation.
    """
    if clk_tck is None:
        try:
            clk_tck = int(os.sysconf("SC_CLK_TCK"))
        except (AttributeError, ValueError, OSError):
            clk_tck = 100
    if clk_tck <= 0:
        clk_tck = 100
    try:
        pids = [int(name) for name in os.listdir(proc_root) if name.isdigit()]
    except OSError:
        return {"schema_version": 1, "status": "unknown", "scan_complete": 0}

    cmdlines = {}
    rows = []
    for pid in pids:
        argv = _browser_read_cmdline(proc_root, pid)
        cmdlines[pid] = argv
        if not argv:
            continue
        exe = os.path.basename(argv[0])
        if exe in _BROWSER_SKIPPED_EXECUTABLES:
            continue
        if exe not in _BROWSER_EXECUTABLES and "chrom" not in exe.lower():
            continue
        stat = _browser_read_stat(proc_root, pid)
        if stat is None:
            continue
        btype, type_offset, cmdline_bytes = _browser_read_type(proc_root, pid)
        rows.append({
            "pid": pid,
            "type": btype,
            "type_offset": type_offset,
            "cmdline_bytes": cmdline_bytes,
            "owner": _browser_owner_for_pid(proc_root, pid, stat, cmdlines),
            "ticks": stat["ticks"],
            "starttime": stat["starttime"],
            "rss_kb": _browser_read_rss_kb(proc_root, pid),
        })

    if not rows:
        return {
            "schema_version": 1,
            "status": "empty",
            "scan_complete": 1,
            "total": 0,
            "cpu_pct_total": 0.0,
            "rss_mb_total": 0.0,
            "by_type": {},
            "by_owner": {},
            "type_sources": {"type_arg": 0, "no_type_arg": 0},
        }

    start_clock = clock()
    if sample_sec > 0:
        sleep(sample_sec)
    end_clock = clock()
    elapsed = end_clock - start_clock
    if elapsed <= 0:
        elapsed = 0.001
    cpu_cap = 100.0 * max(1, os.cpu_count() or 1)
    for row in rows:
        after = _browser_read_stat(proc_root, row["pid"])
        delta = after["ticks"] - row["ticks"] if after else 0
        row["cpu_pct"] = round(
            min(max(delta, 0) / (elapsed * clk_tck) * 100.0, cpu_cap), 1)

    uptime = None
    try:
        uptime = float((proc_root / "uptime").read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError, UnicodeDecodeError):
        pass

    by_type = {}
    by_owner = {}
    type_sources = {"type_arg": 0, "no_type_arg": 0}
    for row in rows:
        if row["type_offset"] is None:
            type_sources["no_type_arg"] += 1
        else:
            type_sources["type_arg"] += 1
        by_type[row["type"]] = by_type.get(row["type"], 0) + 1
        owner = by_owner.setdefault(
            row["owner"],
            {"count": 0, "cpu_pct": 0.0, "rss_mb": 0.0, "renderer_rss_mb": 0.0},
        )
        owner["count"] += 1
        owner["cpu_pct"] += row["cpu_pct"]
        owner["rss_mb"] += row["rss_kb"] / 1024.0
        if row["type"] == "gpu":
            owner["gpu_cpu_pct"] = owner.get("gpu_cpu_pct", 0.0) + row["cpu_pct"]
        elif row["type"] == "renderer":
            owner["renderer_cpu_pct"] = owner.get("renderer_cpu_pct", 0.0) + row["cpu_pct"]
            owner["renderer_rss_mb"] += row["rss_kb"] / 1024.0

    for owner in by_owner.values():
        owner["cpu_pct"] = round(owner["cpu_pct"], 1)
        for key in ("gpu_cpu_pct", "renderer_cpu_pct"):
            if key in owner:
                owner[key] = round(owner[key], 1)
        for key in ("rss_mb", "renderer_rss_mb"):
            owner[key] = round(owner[key], 1)

    result = {
        "schema_version": 1,
        "status": "ok",
        "scan_complete": 1,
        "total": len(rows),
        "cpu_pct_total": round(sum(row["cpu_pct"] for row in rows), 1),
        "rss_mb_total": round(sum(row["rss_kb"] for row in rows) / 1024.0, 1),
        "by_type": by_type,
        "by_owner": by_owner,
        "type_sources": type_sources,
    }
    if uptime is not None and rows:
        ages = [max(0.0, uptime - row["starttime"] / clk_tck) for row in rows]
        result["oldest_age_sec"] = int(max(ages))
    if rows:
        result["cmdline_bytes_max"] = max(row["cmdline_bytes"] for row in rows)
        offsets = [row["type_offset"] for row in rows if row["type_offset"] is not None]
        if offsets:
            result["max_type_arg_offset"] = max(offsets)
    return result


def _empty_opencode_attribution_bucket():
    return {
        "sessions": 0,
        "messages": 0,
        "message_data_chars": 0,
        "message_max_chars": 0,
        "parts": 0,
        "part_data_chars": 0,
        "part_max_chars": 0,
        "events": 0,
        "event_data_chars": 0,
        "event_max_chars": 0,
    }


def _collect_opencode_session_attribution(
    db_path,
    now,
    *,
    window_sec=OPENCODE_ATTRIBUTION_WINDOW_SEC,
    query_timeout_sec=OPENCODE_ATTRIBUTION_QUERY_TIMEOUT_SEC,
):
    """Read fixed OpenCode caller aggregates without exposing stored content."""

    db_path = Path(db_path)
    result = {
        "version": 1,
        "present": False,
        "scan_complete": False,
        "schema_supported": False,
        "window_sec": int(window_sec),
        "buckets": {
            bucket: _empty_opencode_attribution_bucket()
            for bucket in OPENCODE_CALLER_BUCKETS
        },
        "coverage": {
            "scan_complete": False,
            "all_sessions": 0,
            "attributed_sessions": 0,
            "unattributed_sessions": 0,
            "unattributed_latest_age_sec": 0,
            "unattributed_15m_sessions": 0,
            "unattributed_1h_sessions": 0,
            "unattributed_2h_sessions": 0,
            "unattributed_6h_sessions": 0,
        },
    }
    try:
        st = db_path.lstat()
    except FileNotFoundError:
        result["scan_complete"] = True
        return result
    except OSError:
        return result
    result["present"] = True
    if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
        return result

    con = None
    deadline = time.monotonic() + max(0.05, float(query_timeout_sec))
    try:
        con = sqlite3.connect(
            f"file:{db_path}?mode=ro",
            uri=True,
            timeout=min(max(float(query_timeout_sec), 0.05), 1.0),
        )
        con.execute("PRAGMA query_only = ON")
        con.execute("PRAGMA busy_timeout = 500")
        con.set_progress_handler(
            lambda: 1 if time.monotonic() >= deadline else 0,
            1000,
        )

        required = {
            "session": {"id", "title", "time_created"},
            "message": {"id", "session_id", "data"},
            "part": {"id", "session_id", "data"},
            "event": {"id", "aggregate_id", "data"},
        }
        for table, columns in required.items():
            actual = {
                str(row[1])
                for row in con.execute(f"PRAGMA table_info({table})")
                if len(row) > 1
            }
            if not columns.issubset(actual):
                return result
        result["schema_supported"] = True

        cutoff_ms = int((float(now) - max(0, int(window_sec))) * 1000)
        titles = tuple(OPENCODE_CALLER_TITLES)
        placeholders = ",".join("?" for _ in titles)
        params = (cutoff_ms, *titles)

        # Preserve the existing allowlisted detail query: it is intentionally
        # narrow enough to stay within the production diagnostics deadline.
        for title, count in con.execute(
            f"""
            SELECT title, COUNT(*)
              FROM session
             WHERE time_created >= ?
               AND title IN ({placeholders})
             GROUP BY title
            """,
            params,
        ):
            bucket = OPENCODE_CALLER_TITLES.get(str(title))
            if bucket is not None:
                result["buckets"][bucket]["sessions"] = max(0, int(count or 0))

        table_specs = (
            ("message", "session_id", "messages", "message_data_chars", "message_max_chars"),
            ("part", "session_id", "parts", "part_data_chars", "part_max_chars"),
            ("event", "aggregate_id", "events", "event_data_chars", "event_max_chars"),
        )
        for table, session_column, count_key, chars_key, max_key in table_specs:
            sql = f"""
                SELECT s.title,
                       COUNT(x.id),
                       COALESCE(SUM(length(x.data)), 0),
                       COALESCE(MAX(length(x.data)), 0)
                  FROM session AS s
                  JOIN {table} AS x ON x.{session_column} = s.id
                 WHERE s.time_created >= ?
                   AND s.title IN ({placeholders})
                 GROUP BY s.title
            """
            for title, count, chars, max_chars in con.execute(sql, params):
                bucket = OPENCODE_CALLER_TITLES.get(str(title))
                if bucket is None:
                    continue
                item = result["buckets"][bucket]
                item[count_key] = max(0, int(count or 0))
                item[chars_key] = max(0, int(chars or 0))
                item[max_key] = max(0, int(max_chars or 0))

        # Coverage is deliberately session-table-only. Expanding the joins to
        # every unattributed message/part/event made a 7+ GiB production DB hit
        # the global 2s diagnostics deadline (#1334/#1454). Give this cheap,
        # read-only count query its own bounded 1s budget so a coverage timeout
        # never erases the proven fixed-bucket detail above.
        coverage = result["coverage"]
        coverage_deadline = time.monotonic() + min(
            1.0, max(0.05, float(query_timeout_sec))
        )
        con.set_progress_handler(
            lambda: 1 if time.monotonic() >= coverage_deadline else 0,
            1000,
        )
        try:
            all_sessions = max(
                0,
                int(
                    con.execute(
                        "SELECT COUNT(*) FROM session WHERE time_created >= ?",
                        (cutoff_ms,),
                    ).fetchone()[0]
                    or 0
                ),
            )
            attributed_sessions = sum(
                item["sessions"] for item in result["buckets"].values()
            )
            cutoffs_ms = (
                int((float(now) - 15 * 60) * 1000),
                int((float(now) - 60 * 60) * 1000),
                int((float(now) - 2 * 60 * 60) * 1000),
                int((float(now) - 6 * 60 * 60) * 1000),
            )
            row = con.execute(
                f"""
                SELECT COUNT(*),
                       MAX(time_created),
                       COALESCE(SUM(CASE WHEN time_created >= ? THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN time_created >= ? THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN time_created >= ? THEN 1 ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN time_created >= ? THEN 1 ELSE 0 END), 0)
                  FROM session
                 WHERE time_created >= ?
                   AND (title IS NULL OR title NOT IN ({placeholders}))
                """,
                (*cutoffs_ms, cutoff_ms, *titles),
            ).fetchone()
            unattributed_sessions = max(0, int(row[0] or 0))
            if all_sessions != attributed_sessions + unattributed_sessions:
                raise ValueError("attribution coverage mismatch")
            latest_ms = row[1]
            latest_age_sec = 0
            if type(latest_ms) is int and latest_ms >= 0 and unattributed_sessions:
                latest_age_sec = max(0, int(float(now) - latest_ms / 1000.0))
            coverage.update(
                scan_complete=True,
                all_sessions=all_sessions,
                attributed_sessions=attributed_sessions,
                unattributed_sessions=unattributed_sessions,
                unattributed_latest_age_sec=latest_age_sec,
                unattributed_15m_sessions=max(0, int(row[2] or 0)),
                unattributed_1h_sessions=max(0, int(row[3] or 0)),
                unattributed_2h_sessions=max(0, int(row[4] or 0)),
                unattributed_6h_sessions=max(0, int(row[5] or 0)),
            )
        except (sqlite3.Error, TypeError, ValueError):
            pass
        result["scan_complete"] = True
        return result
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return result
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


VALUE_REDACT_RES = (
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]+=*"),
    # A key/value pair whose name ends in a secret word, with any prefix
    # (SLACK_BOT_TOKEN=, api_key:) and in JSON form ("api_key": "…").
    re.compile(r"(?i)[A-Za-z0-9_.-]{0,64}(?:api[_-]?key|token|secret|password|passwd"
               r"|stream[_-]?key|credential)[\"']?\s*[:=]\s*[\"']?[^\s\"',}]+"),
    # CLI flag form: --bot-token <v> / --secret=<v>.
    re.compile(r"(?i)--?[A-Za-z0-9-]{0,32}(?:token|secret|password|key)[= ]+[^\s\"']+"),
    # Well-known token shapes, used bare in logs.
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    # Credentials embedded in a URL: scheme://user:pass@host
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^@\s/]+@"),
)

_VALUE_REDACT_HINT = re.compile(
    r"[:=]|bearer|xox[baprs]-|github_pat_|gh[pousr]_|AKIA|sk-|://", re.IGNORECASE
)

# Fixed lifecycle records that can prove ownership of a supervisor pause
# marker.  The record/marker contracts are owned by soviet_now's
# lib/game_lifecycle.sh.  Only the fixed ownership enum is ever emitted.
LIFECYCLE_PAUSE_RECORDS = {
    "improve_daemon": ("improvement_pause.json", "improvement_marker_created"),
    "prediction_worker": ("prediction_pause.json", "improvement_marker_created"),
    "soren_loop": ("loop_pause.json", "loop_marker_created"),
    "soviet_watchdog": ("watchdog_pause.json", "improvement_marker_created"),
}
LIFECYCLE_DEADLINE_STATUSES = frozenset({
    "accepted",
    "waiting",
    "boundary",
    "stop_requested",
    "stopping",
    "resume_requested",
})
# Sanitized ack statuses from the lifecycle broker contract
# (soren-integration/lib/game_lifecycle.sh). Only these fixed enums are ever
# emitted; request ids, game names, generations and deadlines are never
# exposed. Terminal stopped parks the bridge until an explicit fresh launch.
LIFECYCLE_ACK_STATUSES = frozenset({
    "accepted",
    "waiting",
    "boundary",
    "stop_requested",
    "stopping",
    "stopped",
    "resume_requested",
    "resumed",
    "cancelled",
    "failed",
    "timeout",
    "unsupported",
})
LIFECYCLE_ACTIVE_STATUSES = frozenset({
    "accepted",
    "waiting",
    "boundary",
    "stop_requested",
    "stopping",
    "resume_requested",
    "stopped",
})
LIFECYCLE_REQUEST_STATUSES = ("absent", "malformed", "present")
LIFECYCLE_WAITING_FOR = (
    "none",
    "lifecycle_handover",
    "fresh_launch",
    "operator_action",
    # An accepted/waiting handover whose request deadline has already passed
    # while its lifecycle pause markers survive (docich #2061).  The broker
    # only rewrites such an ack to ``timeout`` when something polls
    # ``boundary``, so a wedged cleanup keeps reporting ``waiting``; this enum
    # identifies the expired cleanup instead of reading as a live handover.
    "expired_waiting",
    # A pause marker whose ownership record proves a lifecycle request created
    # it, while that request is gone from the broker (consumed).  The #2061 fix
    # deliberately preserves this proof, so the residue the fixed operator
    # releases must not read as an unprovable "unknown" pause.
    "orphaned_lifecycle_pause",
    "unknown",
)
PAUSE_OWNERS = ("lifecycle_owned", "operator_owned", "unknown")
UNREGISTERED_HEALTH = ("alive", "paused", "stale_only", "unknown")


def _redact_text(text, limit=MAX_ERROR_PREVIEW_LEN):
    if not isinstance(text, str):
        text = str(text)
    # Fast reject: the value rules are comparatively expensive and only a
    # line that carries a separator or a known token prefix can hold a
    # secret. Skipping them keeps huge telemetry bounded.
    if _VALUE_REDACT_HINT.search(text):
        for rx in VALUE_REDACT_RES:
            text = rx.sub("[REDACTED]", text)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# Character cap for reading config/docich.soren-live.toml. Reads stay bounded,
# but the cap leaves ample headroom so normal config growth never truncates the
# file mid-value (which would make tomllib fail and drop state_dir/policy).
_PROD_CONFIG_TOML_MAX_CHARS = 131072


def _read_text_capped(path, limit=4096):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return None


def _read_json(path):
    try:
        raw = _read_text_capped(path, 65536)
        if not raw or not raw.strip():
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _tmp_so_name_matches(name):
    return any(pattern.fullmatch(name) for pattern in TMP_SO_PATTERNS)


def _device_inode(st):
    try:
        return (os.major(st.st_dev), os.minor(st.st_dev), int(st.st_ino))
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _collect_tmp_shared_objects(
    now,
    tmp_root=TMP_SO_ROOT,
    proc_root=Path("/proc"),
    euid=None,
    max_candidates=TMP_SO_MAX_CANDIDATES,
    max_proc_fds=TMP_SO_MAX_PROC_FDS,
):
    """Count known leaked temporary .so families without exposing identities.

    This is evidence collection only, not a deletion eligibility decision. The
    reference scan is intentionally scoped to processes owned by the same uid
    as the collector. Any truncation/read failure is reflected by a false
    completion flag so callers cannot interpret missing references as proof
    that a file is safe to remove.
    """
    euid = os.geteuid() if euid is None else int(euid)
    candidates = {}
    candidate_entries = 0
    foreign_owner_entries = 0
    hardlink_entries = 0
    scan_complete = True
    try:
        entries = os.scandir(tmp_root)
    except OSError:
        entries = None
        scan_complete = False
    if entries is not None:
        try:
            with entries:
                for entry in entries:
                    if not _tmp_so_name_matches(entry.name):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        scan_complete = False
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    candidate_entries += 1
                    if st.st_uid != euid:
                        foreign_owner_entries += 1
                        continue
                    key = _device_inode(st)
                    if key is None:
                        scan_complete = False
                        continue
                    if key not in candidates and len(candidates) >= max_candidates:
                        scan_complete = False
                        break
                    if st.st_nlink > 1:
                        hardlink_entries += 1
                    age = max(0, int(now - st.st_mtime))
                    candidates.setdefault(key, {"size": max(0, int(st.st_size)), "age": age})
        except OSError:
            scan_complete = False

    old_keys = {key for key, item in candidates.items() if item["age"] >= TMP_SO_STALE_SEC}
    referenced = set()
    reference_scan_complete = bool(scan_complete)
    fd_entries_scanned = 0
    try:
        proc_entries = os.scandir(proc_root)
    except OSError:
        proc_entries = None
        reference_scan_complete = False
    if proc_entries is not None:
        try:
            with proc_entries:
                for proc_entry in proc_entries:
                    if not proc_entry.name.isdigit():
                        continue
                    try:
                        pst = proc_entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        reference_scan_complete = False
                        continue
                    if pst.st_uid != euid:
                        continue

                    maps_path = Path(proc_entry.path) / "maps"
                    try:
                        with open(maps_path, "r", encoding="utf-8", errors="replace") as handle:
                            for line in handle:
                                fields = line.split(None, 5)
                                if len(fields) < 5 or fields[4] == "0":
                                    continue
                                try:
                                    major_hex, minor_hex = fields[3].split(":", 1)
                                    key = (int(major_hex, 16), int(minor_hex, 16), int(fields[4]))
                                except (TypeError, ValueError):
                                    continue
                                if key in candidates:
                                    referenced.add(key)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        reference_scan_complete = False

                    fd_root = Path(proc_entry.path) / "fd"
                    try:
                        fd_entries = os.scandir(fd_root)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        reference_scan_complete = False
                        continue
                    with fd_entries:
                        for fd_entry in fd_entries:
                            fd_entries_scanned += 1
                            if fd_entries_scanned > max_proc_fds:
                                reference_scan_complete = False
                                break
                            try:
                                fst = fd_entry.stat(follow_symlinks=True)
                            except FileNotFoundError:
                                continue
                            except OSError:
                                reference_scan_complete = False
                                continue
                            key = _device_inode(fst)
                            if key in candidates:
                                referenced.add(key)
                    if fd_entries_scanned > max_proc_fds:
                        break
        except OSError:
            reference_scan_complete = False

    candidate_bytes = sum(item["size"] for item in candidates.values())
    old_candidate_bytes = sum(candidates[key]["size"] for key in old_keys)
    referenced_bytes = sum(candidates[key]["size"] for key in referenced if key in candidates)
    if reference_scan_complete:
        old_unreferenced = old_keys - referenced
        old_unreferenced_count = len(old_unreferenced)
        old_unreferenced_bytes = sum(candidates[key]["size"] for key in old_unreferenced)
    else:
        old_unreferenced_count = None
        old_unreferenced_bytes = None
    return {
        "scan_complete": bool(scan_complete),
        "reference_scan_complete": bool(reference_scan_complete),
        "stale_age_sec": TMP_SO_STALE_SEC,
        "candidate_entries": candidate_entries,
        "candidate_count": len(candidates),
        "candidate_bytes": candidate_bytes,
        "old_candidate_count": len(old_keys),
        "old_candidate_bytes": old_candidate_bytes,
        "referenced_count": len(referenced),
        "referenced_bytes": referenced_bytes,
        "old_unreferenced_count": old_unreferenced_count,
        "old_unreferenced_bytes": old_unreferenced_bytes,
        "foreign_owner_entries": foreign_owner_entries,
        "hardlink_entries": hardlink_entries,
    }


def _lifecycle_request_active(state_dir, request_id, now):
    """Prove that a lifecycle-owned marker still belongs to an active handover.

    Matching marker/record ownership alone is insufficient: a controller can
    die after pausing workers and leave both behind.  Mirror the lifecycle
    broker's fixed identity/status contract and fail closed when the request is
    expired, terminal in a non-parked state, malformed, or mismatched.  No
    identity, game name, deadline, or free-form value is returned to callers.
    """
    lifecycle = state_dir / "game_lifecycle"
    request = _read_json(lifecycle / "request.json")
    ack = _read_json(lifecycle / "ack.json")
    if not isinstance(request, dict) or not isinstance(ack, dict):
        return False
    if request.get("schema") != 1 or ack.get("schema") != 1:
        return False
    if request.get("request_id") != request_id or ack.get("request_id") != request_id:
        return False
    for field in ("game", "generation", "deadline_epoch", "deadline_at"):
        if field not in request or field not in ack or ack.get(field) != request.get(field):
            return False
    status = ack.get("status")
    if status == "stopped":
        # The broker intentionally parks a stopped bridge until fresh-start.
        return True
    if status not in LIFECYCLE_DEADLINE_STATUSES:
        return False
    try:
        deadline = float(request.get("deadline_epoch"))
    except (TypeError, ValueError):
        return False
    return math.isfinite(deadline) and deadline > float(now)


def _pause_record_owner(state_dir, name):
    """The request a pause marker names, when its record proves creation.

    Deliberately independent of whether that request is still live.  This is
    the durable proof the #2061 fix preserves, so an orphaned lifecycle pause
    can be told apart from an operator pause or an unprovable residue.
    Never returns anything but the request id to internal callers; no caller
    emits it.
    """
    marker = state_dir / f"{name}.paused"
    raw = _read_text_capped(marker, 512)
    if raw is None:
        return None
    value = raw.strip()
    if not value.startswith("lifecycle:"):
        return None
    request_id = value[len("lifecycle:"):].strip()
    spec = LIFECYCLE_PAUSE_RECORDS.get(name)
    if not request_id or spec is None:
        return None
    record_name, owner_field = spec
    record = _read_json(state_dir / "game_lifecycle" / record_name)
    if (
        isinstance(record, dict)
        and record.get("request_id") == request_id
        and record.get(owner_field) is True
    ):
        return request_id
    return None


def _pause_owner(state_dir, name, now):
    """Classify one existing pause marker without exposing marker contents."""
    marker = state_dir / f"{name}.paused"
    raw = _read_text_capped(marker, 512)
    if raw is None:
        return "unknown"
    owner_raw = _read_text_capped(state_dir / f"{name}.paused.owner.json", 512)
    if owner_raw is not None:
        try:
            owner_data = json.loads(owner_raw.strip())
        except (TypeError, ValueError):
            owner_data = None
        if isinstance(owner_data, dict) and owner_data.get("owner") == "operator":
            return "operator_owned"
    value = raw.strip()
    if value.startswith("lifecycle:"):
        request_id = _pause_record_owner(state_dir, name)
        if request_id and _lifecycle_request_active(state_dir, request_id, now):
            return "lifecycle_owned"
        return "unknown"
    try:
        marker_data = json.loads(value)
    except (TypeError, ValueError):
        marker_data = None
    if (
        isinstance(marker_data, dict)
        and marker_data.get("paused") is True
        and marker_data.get("source") == "webui"
    ):
        return "operator_owned"
    return "unknown"


def _lifecycle_pair_status(state_dir):
    """Sanitize the lifecycle request/ack pair into fixed enums only.

    Returns (request_status, ack_status) where request_status is one of
    LIFECYCLE_REQUEST_STATUSES and ack_status is one of LIFECYCLE_ACK_STATUSES
    plus "absent", "malformed" or "mismatched".  No request id, game name,
    generation, deadline or free-form value is ever returned.
    """
    lifecycle = state_dir / "game_lifecycle"
    request = _read_json(lifecycle / "request.json")
    ack = _read_json(lifecycle / "ack.json")
    if request is None and ack is None:
        return "absent", "absent"
    if not isinstance(request, dict) or request.get("schema") != 1:
        if not isinstance(request, dict):
            if ack is None:
                return "absent", "absent"
            return "absent", "malformed"
        return "malformed", "malformed"
    request_id = request.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return "malformed", "malformed"
    if not isinstance(ack, dict) or ack.get("schema") != 1:
        return "present", "malformed" if ack is not None else "absent"
    if not isinstance(ack.get("request_id"), str) or not ack.get("request_id"):
        return "present", "malformed"
    for field in ("game", "generation", "deadline_epoch", "deadline_at"):
        if field not in request or field not in ack or ack.get(field) != request.get(field):
            return "present", "mismatched"
    if ack.get("request_id") != request_id:
        return "present", "mismatched"
    status = ack.get("status")
    if not isinstance(status, str) or status not in LIFECYCLE_ACK_STATUSES:
        return "present", "unknown"
    return "present", status


def _collect_lifecycle_pause(soren, now, workers=None):
    """Sanitized lifecycle pause provenance (read-only).

    Reports whether a lifecycle handover currently governs the supervisor
    pause markers, which of the four lifecycle-managed workers carry a proven
    lifecycle-owned pause, and what a paused worker is waiting for -- all as
    fixed enums.  Never emits request ids, game names, deadlines, paths,
    secrets or free-form text.  Never modifies markers or processes.
    """
    state_dir = soren / "tmp" / "state"
    request_status, ack_status = _lifecycle_pair_status(state_dir)
    details = {}
    if isinstance(workers, dict):
        details = workers.get("details") or {}
    owned = []
    orphaned = []
    operator_paused = False
    any_paused = False
    for name in LIFECYCLE_PAUSE_RECORDS:
        if isinstance(details, dict) and name in details:
            record = details[name] or {}
            is_paused = bool(record.get("paused"))
            owner = record.get("pause_owner")
        else:
            is_paused = (state_dir / f"{name}.paused").is_file()
            owner = _pause_owner(state_dir, name, now) if is_paused else None
        if is_paused:
            any_paused = True
        if owner == "operator_owned" and is_paused:
            operator_paused = True
        if is_paused and owner == "lifecycle_owned":
            owned.append(name)
        elif is_paused and _pause_record_owner(state_dir, name):
            # The record proves a lifecycle request created this marker, but
            # that request is not live: the residue #2061's fix preserves.
            orphaned.append(name)
    owned = sorted(owned)
    orphaned = sorted(orphaned)
    active = False
    expired_waiting = False
    if request_status == "present" and ack_status in LIFECYCLE_ACTIVE_STATUSES:
        if ack_status == "stopped":
            # Terminal park: the bridge intentionally waits for a fresh
            # launch, so no deadline applies.
            active = True
        elif ack_status in LIFECYCLE_DEADLINE_STATUSES:
            request = _read_json(state_dir / "game_lifecycle" / "request.json")
            deadline_raw = request.get("deadline_epoch") if isinstance(request, dict) else None
            if isinstance(deadline_raw, (int, float)) and math.isfinite(deadline_raw):
                active = bool(float(deadline_raw) > float(now))
                expired_waiting = bool(
                    not active and ack_status in {"accepted", "waiting"}
                )
            else:
                active = False
        else:
            # Any remaining live status is deadline-bound too; fail closed
            # rather than report an unproven handover as active.
            active = False
    if active and ack_status == "stopped" and owned:
        waiting_for = "fresh_launch"
    elif active and (owned or ack_status in LIFECYCLE_ACTIVE_STATUSES):
        waiting_for = "lifecycle_handover"
    elif operator_paused:
        waiting_for = "operator_action"
    elif expired_waiting and any_paused:
        # docich #2061: an accepted/waiting handover past its deadline left
        # lifecycle pause markers behind.  Reporting this as
        # "lifecycle_handover" hid the exact cleanup the operator has to
        # cancel, so it gets its own enum (see LIFECYCLE_WAITING_FOR).
        waiting_for = "expired_waiting"
    elif request_status == "absent" and orphaned:
        # The broker has no request at all, yet a pause record still proves a
        # lifecycle request created its marker: the residue a consumed switch
        # left behind, which the fixed operator releases (docich #2061).  It
        # must not read as an unprovable "unknown" pause.
        waiting_for = "orphaned_lifecycle_pause"
    elif any_paused:
        # Paused markers exist but none prove an active lifecycle handover
        # nor an operator webui pause: stale, expired or mismatched.
        waiting_for = "unknown"
    else:
        waiting_for = "none"
    return {
        "active": bool(active),
        "request_status": request_status,
        "ack_status": ack_status,
        "pause_owned_by_lifecycle": owned,
        "waiting_for": waiting_for,
    }


def _parse_pid_file(path):
    """Return (pid_or_None, stale_bool). Stale = file exists but unusable/dead."""
    raw = _read_text_capped(path, 256)
    if raw is None:
        return None, False
    first = raw.strip().split()
    pid = None
    for token in first:
        if token.isdigit():
            pid = int(token)
            break
    if pid is None:
        return None, True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None, True
    except PermissionError:
        return pid, False
    except OSError:
        return None, True
    if _process_is_zombie(pid):
        return pid, False
    return pid, False


def _collect_workers(soren, now):
    state_dir = soren / "tmp" / "state"
    required = set(required_workers())
    running = 0
    stopped = []
    paused = []
    duplicates = []
    zombies = []
    stale_pid_files = []
    unregistered = []
    pause_ownership = {key: 0 for key in PAUSE_OWNERS}
    paused_categories = {}
    stale_categories = {}
    unregistered_health = {key: 0 for key in UNREGISTERED_HEALTH}
    unregistered_flags = {"alive": 0, "stale": 0, "paused": 0}
    details = {}
    seen_pids = {}
    for name, is_required, category, pid_rel, _kind in WORKERS:
        paused_categories[category] = 0
        stale_categories[category] = 0
    for name, is_required, category, pid_rel, _kind in WORKERS:
        rel = pid_rel or default_pid_relpath(name)
        pid, stale = _parse_pid_file(soren / rel)
        is_paused = (state_dir / f"{name}.paused").is_file()
        pause_owner = _pause_owner(state_dir, name, now) if is_paused else None
        alive = pid is not None and _pid_is_active(pid)
        zombie = pid is not None and _process_is_zombie(pid)
        if alive:
            running += 1
        if zombie:
            zombies.append(name)
        if stale:
            stale_pid_files.append(name)
            stale_categories[category] += 1
        if is_paused:
            paused.append(name)
            pause_ownership[pause_owner] += 1
            paused_categories[category] += 1
        elif not alive:
            stopped.append(name)
        if alive:
            seen_pids.setdefault(pid, []).append(name)
        details[name] = {
            "required": bool(is_required),
            "pid": pid,
            "alive": bool(alive),
            "zombie": bool(zombie),
            "stale_pid_file": bool(stale),
            "paused": bool(is_paused),
            "pause_owner": pause_owner,
        }
    dup_report = _read_json(state_dir / "worker_duplicates.json")
    if isinstance(dup_report, dict):
        age = now - int(dup_report.get("updated_at") or 0)
        entries = dup_report.get("duplicates")
        if age <= DUPLICATES_FRESH_SEC and isinstance(entries, list):
            for item in entries:
                if isinstance(item, dict) and item.get("name") in details:
                    duplicates.append(item["name"])
    for pid, names in seen_pids.items():
        if len(names) > 1:
            for name in names:
                if name not in duplicates:
                    duplicates.append(name)
    if state_dir.is_dir():
        try:
            known_rels = {entry[3] or default_pid_relpath(entry[0]) for entry in WORKERS}
            for path in sorted(state_dir.glob("*.pid")):
                rel = f"tmp/state/{path.name}"
                if rel in known_rels:
                    continue
                name = path.stem
                pid, stale = _parse_pid_file(path)
                alive = pid is not None and _pid_is_active(pid)
                record = {
                    "required": False,
                    "pid": pid,
                    "alive": bool(alive),
                    "zombie": bool(pid is not None and _process_is_zombie(pid)),
                    "stale_pid_file": bool(stale),
                    "paused": (state_dir / f"{name}.paused").is_file(),
                }
                if rel in KNOWN_INFRA_PIDFILES:
                    record["infra"] = True
                    details[name] = record
                    continue
                if len(unregistered) >= MAX_UNREGISTERED:
                    continue
                record["unregistered"] = True
                unregistered.append(name)
                unregistered_flags["alive"] += int(record["alive"])
                unregistered_flags["stale"] += int(record["stale_pid_file"])
                unregistered_flags["paused"] += int(record["paused"])
                if record["alive"]:
                    health = "alive"
                elif record["paused"]:
                    health = "paused"
                elif record["stale_pid_file"]:
                    health = "stale_only"
                else:
                    health = "unknown"
                record["unregistered_health"] = health
                unregistered_health[health] += 1
                details[name] = record
        except OSError:
            pass
    return {
        "expected": len(WORKERS),
        "running": running,
        "stopped": sorted(stopped),
        "paused": sorted(paused),
        "pause_ownership": pause_ownership,
        "paused_categories": paused_categories,
        "stale_categories": stale_categories,
        "duplicates": sorted(duplicates),
        "zombies": sorted(zombies),
        "stale_pid_files": sorted(stale_pid_files),
        "unregistered": sorted(unregistered),
        "unregistered_health": unregistered_health,
        "unregistered_flags": unregistered_flags,
        "required_down": sorted(n for n in stopped if n in required),
        "required_stale": sorted(n for n in stale_pid_files if n in required),
        "details": details,
        # Deliberately outside ``details``: the size budget clears that whole
        # block (see _diagnostics_budget), but the registered chat worker's
        # identity is exactly what an owner switching the classifier's provider
        # (#2301) must be able to compare before and after the replacement. A
        # PID and liveness are not secrets and are already published elsewhere
        # in this projection (e.g. webui.main_pid).
        "chat_worker": {
            "pid": (details.get("chat_worker") or {}).get("pid"),
            "alive": bool((details.get("chat_worker") or {}).get("alive")),
            "stale_pid_file": bool((details.get("chat_worker") or {}).get("stale_pid_file")),
        },
    }


# Fixed name allowlist (#882): only these exact variable NAMES are ever read
# from a live worker's environ. Values for the credential names never leave
# _read_allowlisted_environ; docich.semantic_decision.diagnostics.describe()
# converts them to presence/shape-only before this module ever formats output.
# These are exactly the names docich.comment_classifier reads:
# COMMENT_CLASSIFIER_BACKEND (plain enum gate, never a credential, so its
# value is also reported as-is below) and DOCICH_JEV_ROUTE plus that route's
# own credential -- including Clef's account/token pair (#2301), without which
# a selected clef route cannot reach Workers AI at all. The retired
# DOCICH_SEMANTIC_BACKEND is no longer read by anything, so it is deliberately
# not read here either.
SEMANTIC_DECISION_ENV_ALLOWLIST = (
    "DOCICH_JEV_ROUTE",
    "TYPESAFE_API_KEY",
    "DOCICH_JEV_VERCEL_API_KEY",
    "DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID",
    "DOCICH_JEV_CLOUDFLARE_API_TOKEN",
    "COMMENT_CLASSIFIER_BACKEND",
)
COMMENT_CLASSIFIER_BACKEND_STR_MAX = 64


def _read_allowlisted_environ(pid, names):
    """Read only the given variable NAMES from /proc/<pid>/environ.

    Returns None on any read failure (process gone, permission, non-Linux).
    Never returns the raw environ block or a name outside ``names``.
    """
    try:
        raw = (Path("/proc") / str(pid) / "environ").read_bytes()
    except (FileNotFoundError, OSError):
        return None
    wanted = set(names)
    result = {}
    for item in raw.split(b"\0"):
        if b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        key = key.decode("utf-8", "replace")
        if key in wanted:
            result[key] = value.decode("utf-8", "replace")
    return result


def _collect_semantic_decision(workers):
    """Effective docich comment-classifier config on the live chat_worker (#882).

    Reports whether the registered chat_worker's docich classifier calls Jev
    ("backend":"jev") or runs the heuristic only, and over which route --
    never a credential value, only its presence. A missing/dead worker or an
    unreadable environ is reported as such, never guessed as "heuristic"
    (an absent observation is not evidence of a disabled backend). The gate's
    plain value is also kept as comment_classifier_backend.
    """
    detail = workers.get("details", {}).get("chat_worker") or {}
    pid = detail.get("pid")
    if not pid or not detail.get("alive"):
        return {"present": False, "readable": False}
    env = _read_allowlisted_environ(pid, SEMANTIC_DECISION_ENV_ALLOWLIST)
    if env is None:
        return {"present": True, "readable": False}
    classifier_backend = env.get("COMMENT_CLASSIFIER_BACKEND") or None
    if type(classifier_backend) is str and len(classifier_backend) > COMMENT_CLASSIFIER_BACKEND_STR_MAX:
        classifier_backend = classifier_backend[:COMMENT_CLASSIFIER_BACKEND_STR_MAX]
    return {"present": True, "readable": True, "comment_classifier_backend": classifier_backend,
            **_describe_semantic_decision(env)}


COMMENT_SCREEN_ENV_ALLOWLIST = (
    "COMMENT_SCREEN_CONTEXT_ENABLED",
    "COMMENT_SCREEN_SOURCE",
    "COMMENT_SCREEN_CAPTURE_APPROVED",
    "COMMENT_SCREEN_DISPLAY",
    "COMMENT_SCREEN_SIZE",
    "SOREN_DIRECT_STREAM_DISPLAY",
    "SOREN_DIRECT_STREAM_SIZE",
    "COMMENT_SCREEN_SCENE_FILE",
    "DOCICH_LLM_IMAGE_AGENTS",
)
COMMENT_SCREEN_CANONICAL_SCENE = "/home/ubuntu/docich/run-soren-live/game_switch.json"
COMMENT_SCREEN_MODEL_RE = re.compile(r"[A-Za-z0-9._:/-]{1,120}\Z")
COMMENT_SCREEN_REASON_RE = re.compile(r"[a-z_]{1,40}\Z")
COMMENT_SCREEN_STATE_MAX = 16384
COMMENT_SCREEN_LOG_TAIL_BYTES = 262144
COMMENT_SCREEN_RECENT_MAX = 5


def _comment_screen_state(path):
    """Read one fixed-shape private state file without following symlinks."""
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > COMMENT_SCREEN_STATE_MAX:
            return None
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(COMMENT_SCREEN_STATE_MAX + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > COMMENT_SCREEN_STATE_MAX:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError):
        return None
    return data if isinstance(data, dict) else None


def _comment_screen_model(value):
    return value if isinstance(value, str) and COMMENT_SCREEN_MODEL_RE.fullmatch(value) else None


def _comment_screen_reason(value):
    return value if isinstance(value, str) and COMMENT_SCREEN_REASON_RE.fullmatch(value) else "other"


def _collect_comment_screen_recent(soren):
    """Project fixed fields from recent screen_cli metric lines only.

    The log can contain unrelated provider/error text, so every line is parsed
    as JSON and only the exact fixed component fields are copied; raw lines,
    prompts, image bytes and paths never leave this function.
    """
    path = Path(soren) / "logs" / "ai_stderr.log"
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"present": False, "readable": False, "entries": []}
    except OSError:
        return {"present": True, "readable": False, "entries": []}
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return {"present": True, "readable": False, "entries": []}
        start = max(0, info.st_size - COMMENT_SCREEN_LOG_TAIL_BYTES)
        os.lseek(fd, start, os.SEEK_SET)
        raw = os.read(fd, COMMENT_SCREEN_LOG_TAIL_BYTES + 1)
    except OSError:
        return {"present": True, "readable": False, "entries": []}
    finally:
        os.close(fd)
    if len(raw) > COMMENT_SCREEN_LOG_TAIL_BYTES:
        raw = raw[-COMMENT_SCREEN_LOG_TAIL_BYTES:]
    entries = []
    for line in raw.decode("utf-8", "replace").splitlines():
        if '"component":"comment_screen"' not in line and '"component": "comment_screen"' not in line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("component") != "comment_screen":
            continue
        status = item.get("screen_status")
        if not isinstance(status, str) or COMMENT_SCREEN_REASON_RE.fullmatch(status) is None:
            status = "other"
        required = item.get("required_count")
        prepared = item.get("prepared_image_bytes")
        sent = item.get("reply_images_sent")
        capture = item.get("capture_ms")
        entries.append({
            "screen_status": status,
            "required_count": required if type(required) is int and 0 <= required <= 512 else None,
            "prepared_image_bytes": (prepared if type(prepared) is int
                                     and 0 <= prepared <= 2 * 1024 * 1024 else None),
            "reply_images_sent": sent if type(sent) is int and 0 <= sent <= 1 else None,
            "image_dispatch_requested": (item.get("image_dispatch_requested")
                                         if type(item.get("image_dispatch_requested")) is bool else None),
            "capture_ms": (round(capture, 3) if type(capture) in (int, float)
                           and math.isfinite(capture) and 0 <= capture <= 10000 else None),
        })
    return {"present": True, "readable": True,
            "entries": entries[-COMMENT_SCREEN_RECENT_MAX:]}


def _collect_comment_screen(workers, soren):
    """Project the live chat_worker's fixed screen config plus probe/configure state.

    Only fixed booleans, bounded non-secret enum/model strings and pids leave
    this section; never a path, prompt, image, credential or raw exception.
    """
    detail = workers.get("details", {}).get("chat_worker") or {}
    pid = detail.get("pid")
    result = {"present": False, "readable": False}
    if pid and detail.get("alive"):
        env = _read_allowlisted_environ(pid, COMMENT_SCREEN_ENV_ALLOWLIST)
        if env is None:
            result = {"present": True, "readable": False}
        else:
            display = env.get("COMMENT_SCREEN_DISPLAY") or None
            size = env.get("COMMENT_SCREEN_SIZE") or None
            if isinstance(display, str) and not re.fullmatch(r":[0-9]{1,5}(?:\.[0-9]{1,2})?", display):
                display = "invalid"
            if isinstance(size, str) and not re.fullmatch(r"[0-9]{3,4}x[0-9]{3,4}", size):
                size = "invalid"
            source = env.get("COMMENT_SCREEN_SOURCE") or None
            if source not in (None, "direct_x11"):
                source = "other"
            models = env.get("DOCICH_LLM_IMAGE_AGENTS") or None
            if isinstance(models, str) and len(models) > 240:
                models = models[:240]
            if isinstance(models, str) and not all(
                    COMMENT_SCREEN_MODEL_RE.fullmatch(item) for item in models.split(",")):
                models = None
            result = {
                "present": True,
                "readable": True,
                "enabled": env.get("COMMENT_SCREEN_CONTEXT_ENABLED") == "1",
                "source": source,
                "capture_approved": env.get("COMMENT_SCREEN_CAPTURE_APPROVED") == "1",
                "display": display,
                "size": size,
                "stream_config_match": bool(
                    display and size
                    and display == env.get("SOREN_DIRECT_STREAM_DISPLAY")
                    and size == env.get("SOREN_DIRECT_STREAM_SIZE")),
                "scene_file_canonical": env.get("COMMENT_SCREEN_SCENE_FILE") == COMMENT_SCREEN_CANONICAL_SCENE,
                "image_agents": models,
            }
    state_dir = Path(soren) / "tmp" / "state"
    result["recent"] = _collect_comment_screen_recent(soren)
    probe = _comment_screen_state(state_dir / "comment_screen_probe.json")
    if probe is None:
        result["probe"] = {"present": False, "readable": False}
    else:
        models = []
        for item in (probe.get("models") if isinstance(probe.get("models"), list) else [])[:4]:
            if not isinstance(item, dict):
                continue
            model = _comment_screen_model(item.get("model"))
            if model is None:
                continue
            status = item.get("status") if item.get("status") in {"ok", "failed"} else "failed"
            models.append({
                "model": model,
                "status": status,
                "failure_kind": (None if status == "ok"
                                 else _comment_screen_reason(item.get("failure_kind"))),
            })
        result["probe"] = {
            "present": True,
            "readable": True,
            "pillow": probe.get("pillow") is True,
            "ffmpeg": probe.get("ffmpeg") is True,
            "scene_ready": probe.get("scene_ready") is True,
            "models": models,
        }
    configured = _comment_screen_state(state_dir / "comment_screen_configure.json")
    if configured is None:
        result["configure"] = {"present": False, "readable": False}
    else:
        status = configured.get("status")
        if status not in {"configured", "disabled", "failed"}:
            status = "failed"
        old_pid = configured.get("old_pid")
        new_pid = configured.get("new_pid")
        result["configure"] = {
            "present": True,
            "readable": True,
            "status": status,
            "reason": None if status != "failed" else _comment_screen_reason(configured.get("reason")),
            "image_agent": _comment_screen_model(configured.get("image_agent")),
            "pillow": configured.get("pillow") is True,
            "capture_preflight": (configured.get("capture_preflight")
                                  if configured.get("capture_preflight") in {"ok", "skipped"}
                                  else _comment_screen_reason(configured.get("capture_preflight"))),
            "old_pid": old_pid if type(old_pid) is int and old_pid > 1 else None,
            "new_pid": new_pid if type(new_pid) is int and new_pid > 1 else None,
            "backup": configured.get("backup") is True,
        }
    return result


def _parse_lock_owner(owner_path):
    """Parsequeue owner file. Never returns the owner token, only liveness facts."""
    raw = _read_text_capped(owner_path, 1024)
    if raw is None:
        return None
    pid = None
    label = ""
    for line in raw.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key == "pid" and value.isdigit():
            pid = int(value)
        elif key == "label":
            label = _redact_text(value, 80)
    return {"pid": pid, "label": label}


def _collect_queues(soren, now):
    base = soren / "tmp" / "state" / ".ai_generation_locks"
    lanes = {}
    stale_locks = 0
    try:
        present = sorted(p.name for p in base.iterdir()) if base.is_dir() else []
    except OSError:
        present = []
    for lane in sorted(set(list(KNOWN_LANES) + present)):
        if any(lane.endswith(suffix) for suffix in LANE_GUARD_SUFFIXES):
            continue
        lock_dir = base / lane
        owner_path = lock_dir / "owner"
        locked = lock_dir.is_dir()
        info = {"locked": locked}
        if locked:
            try:
                age = int(now - lock_dir.stat().st_mtime)
            except OSError:
                age = -1
            owner = _parse_lock_owner(owner_path)
            owner_pid = owner["pid"] if owner else None
            alive = bool(owner_pid is not None and _pid_is_active(owner_pid))
            stale = (not alive) or (age >= 0 and age > QUEUE_STALE_SEC)
            if stale:
                stale_locks += 1
            info.update(
                {
                    "owner_alive": alive,
                    "owner_pid": owner_pid,
                    "age_sec": age,
                    "stale_suspected": bool(stale),
                }
            )
            if owner and owner["label"]:
                info["owner_label"] = owner["label"]
        lanes[lane] = info
    return {"lanes": lanes, "stale_locks": stale_locks}


def _iter_jsonl(paths, max_lines, max_bytes):
    lines = []
    for path in paths:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size <= 0:
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                if size > max_bytes:
                    handle.seek(max(0, size - max_bytes))
                    handle.readline()
                for line in handle:
                    lines.append(line)
                    if len(lines) >= max_lines:
                        return lines
        except OSError:
            continue
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return lines


def _split_agent(agent):
    if not agent or ":" not in agent:
        return "unknown", _redact_text(agent or "unknown", 80)
    provider, _, model = agent.partition(":")
    return _redact_text(provider or "unknown", 40), _redact_text(model or "unknown", 80)


def _parse_chain_summary(value):
    """Parse the fixed Soren chain_summary payload without exposing free text."""
    if not isinstance(value, str):
        return None
    match = CHAIN_SUMMARY_RE.fullmatch(value)
    if match is None:
        return None
    vrl, vda, nfs, terminal = match.groups()
    vrl = int(vrl)
    vda = int(vda)
    if vrl > CHAIN_SUMMARY_MAX_COUNT or vda > CHAIN_SUMMARY_MAX_COUNT or vda > vrl:
        return None
    return vrl, vda, int(nfs), terminal


def _parse_queue_giveup_detail(value):
    """Parse the producer's fixed queue holder record, fail-closed."""
    if not isinstance(value, str):
        return None
    match = QUEUE_GIVEUP_DETAIL_RE.fullmatch(value)
    if match is None:
        return None
    wait_raw, holder = match.groups()
    wait_sec = int(wait_raw)
    if wait_sec > QUEUE_GIVEUP_DETAIL_MAX_WAIT_SEC:
        return None
    return wait_sec, holder


def _parse_queue_acquired_detail(value):
    """Parse the fixed successful-queue wait record, fail-closed."""
    if not isinstance(value, str):
        return None
    match = QUEUE_ACQUIRED_DETAIL_RE.fullmatch(value)
    if match is None:
        return None
    wait_raw, lane = match.groups()
    wait_sec = int(wait_raw)
    if wait_sec > QUEUE_ACQUIRED_DETAIL_MAX_WAIT_SEC:
        return None
    return wait_sec, lane


def _parse_budget_exhausted_detail(value):
    """Parse Soren's fixed RADIO budget-exhaustion detail, fail-closed."""
    if not isinstance(value, str):
        return None
    match = BUDGET_EXHAUSTED_DETAIL_RE.fullmatch(value)
    if match is None:
        return None
    executed, skipped, last_budget = (int(item) for item in match.groups())
    if (
        executed > BUDGET_EXHAUSTED_DETAIL_MAX_COUNT
        or skipped > BUDGET_EXHAUSTED_DETAIL_MAX_COUNT
        or last_budget > BUDGET_EXHAUSTED_DETAIL_MAX_LAST_BUDGET_SEC
    ):
        return None
    return executed, skipped, last_budget


def _ai_component_bucket(label):
    """Collapse a private/dynamic AI label into the public fixed enum."""
    normalized = str(label or "").strip().lower()
    if normalized.startswith("news:spam_check"):
        return "news_spam_check"
    if normalized.startswith(("radio", "news", "jiji", "celebration", "corner")):
        return "radio_prepass" if "prepass" in normalized else "radio_main"
    if normalized.startswith("comment"):
        return "comment"
    if normalized.startswith(("improve", "improvement", "eloop")):
        return "improvement"
    return "other"


RADIO_CORRELATION_EVENT_KINDS = frozenset({
    "attempt", "ok", "fail", "winner", "all_failed",
    "queue_acquired", "queue_giveup", "queue_giveup_detail", "gate_giveup",
    "budget_exhausted",
    "radio_generation_started", "radio_item_queued", "radio_item_render_ready",
    "radio_item_playback_started", "radio_item_playback_completed",
    "radio_item_playback_retried", "radio_item_playback_discarded",
})


def _radio_correlation_group():
    return {"first_ts": None, "last_ts": None, "events": {}}


def _radio_correlation_note(groups, group_id, kind, ts):
    if len(groups) >= RADIO_GENERATION_MAX_GROUPS and group_id not in groups:
        return False
    group = groups.setdefault(group_id, _radio_correlation_group())
    group["first_ts"] = ts if group["first_ts"] is None else min(group["first_ts"], ts)
    group["last_ts"] = ts if group["last_ts"] is None else max(group["last_ts"], ts)
    row = group["events"].setdefault(kind, {"count": 0, "first": ts, "last": ts})
    row["count"] += 1
    row["first"] = min(row["first"], ts)
    row["last"] = max(row["last"], ts)
    return True


def _radio_correlation_first(group, kind):
    row = group["events"].get(kind)
    return row["first"] if isinstance(row, dict) else None


def _radio_correlation_has(group, kind):
    return kind in group["events"]


def _duration_stats():
    return {"count": 0, "sum": 0, "max": 0}


def _duration_add(stats, start, end):
    if not isinstance(start, int) or not isinstance(end, int):
        return
    value = end - start
    if value < 0 or value > RADIO_GENERATION_MAX_STAGE_SEC:
        return
    stats["count"] += 1
    stats["sum"] += value
    stats["max"] = max(stats["max"], value)


def _latest_improvement_run_window(soren, now):
    """Return only the current/last fixed improvement time window.

    ``improve_last_run.json`` is produced by soviet_now's terminal state wrapper.
    Missing or malformed data is not fatal: correlation then remains an empty
    fixed aggregate instead of guessing from free-text logs.
    """
    state_dir = soren / "tmp" / "state"
    live = _read_json(state_dir / "improve_state.json") or {}
    if isinstance(live, dict):
        status = str(live.get("status") or "")
        started = _parse_epoch(live.get("started_at"))
        if status in ("running", "manual") and started is not None and started <= now + 60:
            return {"basis": "current", "started_at": started, "ended_at": None}
    recorded = _read_json(state_dir / "improve_last_run.json") or {}
    if not isinstance(recorded, dict):
        return None
    started = _parse_epoch(recorded.get("started_at"))
    ended = _parse_epoch(recorded.get("ended_at"))
    duration = recorded.get("duration_sec")
    if (
        started is None
        or ended is None
        or ended < started
        or ended > now + 60
        or not isinstance(duration, int)
        or duration != ended - started
        or duration > 7 * 24 * 60 * 60
    ):
        return None
    return {"basis": "last", "started_at": started, "ended_at": ended}


def _radio_worker_correlation_snapshot(soren):
    """Return fixed radio-worker liveness flags for correlation summaries."""
    state_dir = soren / "tmp" / "state"
    pid, stale = _parse_pid_file(soren / default_pid_relpath("radio_worker"))
    alive = pid is not None and _pid_is_active(pid)
    zombie = pid is not None and _process_is_zombie(pid)
    return {
        "pid_present": pid is not None,
        "alive": bool(alive),
        "zombie": bool(zombie),
        "stale_pid_file": bool(stale),
        "paused": (state_dir / "radio_worker.paused").is_file(),
    }


def _summarize_radio_generation_correlation(groups, invalid_ids, id_overflow, soren, now):
    counts = {
        "generation_started": 0,
        "model_attempts": 0,
        "model_failures": 0,
        "queue_acquired": 0,
        "queue_giveups": 0,
        "gate_giveups": 0,
        "budget_exhausted": 0,
        "queued": 0,
        "render_ready": 0,
        "playback_started": 0,
        "playback_completed": 0,
        "playback_retried": 0,
        "playback_discarded": 0,
    }
    incomplete = {
        "started_not_queued": 0,
        "queued_not_render_ready": 0,
        "render_ready_not_playback_started": 0,
        "playback_started_not_completed": 0,
    }
    durations = {
        "generation_to_queue_sec": _duration_stats(),
        "generation_to_playback_start_sec": _duration_stats(),
        "queue_to_playback_start_sec": _duration_stats(),
        "render_to_playback_start_sec": _duration_stats(),
        "playback_sec": _duration_stats(),
    }
    improvement = _latest_improvement_run_window(soren, now)
    overlap = {
        "basis": improvement["basis"] if improvement else "none",
        "started_at": improvement["started_at"] if improvement else None,
        "ended_at": improvement["ended_at"] if improvement else None,
        "tracked_generations": 0,
        "playback_started": 0,
        "playback_completed": 0,
        "queue_giveups": 0,
        "gate_giveups": 0,
    }
    improvement_start = improvement["started_at"] if improvement else None
    improvement_end = (
        improvement["ended_at"] if improvement and improvement["ended_at"] is not None
        else now if improvement else None
    )

    for group in groups.values():
        if _radio_correlation_has(group, "radio_generation_started"):
            counts["generation_started"] += 1
        if _radio_correlation_has(group, "attempt"):
            counts["model_attempts"] += 1
        if _radio_correlation_has(group, "fail") or _radio_correlation_has(group, "all_failed"):
            counts["model_failures"] += 1
        if _radio_correlation_has(group, "queue_acquired"):
            counts["queue_acquired"] += 1
        if _radio_correlation_has(group, "queue_giveup") or _radio_correlation_has(group, "queue_giveup_detail"):
            counts["queue_giveups"] += 1
        if _radio_correlation_has(group, "gate_giveup"):
            counts["gate_giveups"] += 1
        if _radio_correlation_has(group, "budget_exhausted"):
            counts["budget_exhausted"] += 1
        if _radio_correlation_has(group, "radio_item_queued"):
            counts["queued"] += 1
        if _radio_correlation_has(group, "radio_item_render_ready"):
            counts["render_ready"] += 1
        if _radio_correlation_has(group, "radio_item_playback_started"):
            counts["playback_started"] += 1
        if _radio_correlation_has(group, "radio_item_playback_completed"):
            counts["playback_completed"] += 1
        if _radio_correlation_has(group, "radio_item_playback_retried"):
            counts["playback_retried"] += 1
        if _radio_correlation_has(group, "radio_item_playback_discarded"):
            counts["playback_discarded"] += 1

        generation_started = _radio_correlation_first(group, "radio_generation_started")
        queued = _radio_correlation_first(group, "radio_item_queued")
        render_ready = _radio_correlation_first(group, "radio_item_render_ready")
        playback_started = _radio_correlation_first(group, "radio_item_playback_started")
        playback_completed = _radio_correlation_first(group, "radio_item_playback_completed")
        _duration_add(durations["generation_to_queue_sec"], generation_started, queued)
        _duration_add(durations["generation_to_playback_start_sec"], generation_started, playback_started)
        _duration_add(durations["queue_to_playback_start_sec"], queued, playback_started)
        _duration_add(durations["render_to_playback_start_sec"], render_ready, playback_started)
        _duration_add(durations["playback_sec"], playback_started, playback_completed)

        if generation_started is not None and queued is None:
            incomplete["started_not_queued"] += 1
        if queued is not None and render_ready is None:
            incomplete["queued_not_render_ready"] += 1
        if render_ready is not None and playback_started is None:
            incomplete["render_ready_not_playback_started"] += 1
        if (
            playback_started is not None
            and playback_completed is None
            and not _radio_correlation_has(group, "radio_item_playback_discarded")
        ):
            incomplete["playback_started_not_completed"] += 1

        if (
            improvement_start is not None
            and improvement_end is not None
            and group["first_ts"] is not None
            and group["last_ts"] is not None
            and group["first_ts"] <= improvement_end
            and group["last_ts"] >= improvement_start
        ):
            overlap["tracked_generations"] += 1
            if _radio_correlation_has(group, "radio_item_playback_started"):
                overlap["playback_started"] += 1
            if _radio_correlation_has(group, "radio_item_playback_completed"):
                overlap["playback_completed"] += 1
            if _radio_correlation_has(group, "queue_giveup") or _radio_correlation_has(group, "queue_giveup_detail"):
                overlap["queue_giveups"] += 1
            if _radio_correlation_has(group, "gate_giveup"):
                overlap["gate_giveups"] += 1

    return {
        "window_sec": DIAG_WINDOW_SEC,
        "window_scoped": True,
        "tracked_generations": len(groups),
        "invalid_generation_ids": invalid_ids,
        "id_overflow": id_overflow,
        "counts": counts,
        "incomplete": incomplete,
        "durations": durations,
        "radio_worker": _radio_worker_correlation_snapshot(soren),
        "improvement_overlap": overlap,
    }


def _collect_ai(soren, now):
    stats_dir = soren / "tmp" / "state" / "ai_stats"
    window_start = now - DIAG_WINDOW_SEC
    days = {time.strftime("%Y%m%d", time.localtime(window_start)), time.strftime("%Y%m%d", time.localtime(now))}
    paths = [stats_dir / f"{day}.jsonl" for day in sorted(days)]
    attempts = successes = failures = rate_limits = winners = 0
    all_failed = queue_giveups = gate_giveups = 0
    all_failed_components = {component: 0 for component in AI_COMPONENTS}
    queue_giveup_components = {component: 0 for component in AI_COMPONENTS}
    budget_exhausted = 0
    budget_exhausted_components = {component: 0 for component in AI_COMPONENTS}
    budget_exhausted_detail_sampled = 0
    budget_exhausted_detail_malformed = 0
    budget_exhausted_detail_missing = 0
    budget_exhausted_detail_components = {
        component: {
            "sampled": 0,
            "exec_sum": 0,
            "skip_sum": 0,
            "last_budget_min_sec": 0,
            "last_budget_max_sec": 0,
        }
        for component in BUDGET_EXHAUSTED_DETAIL_COMPONENTS
    }
    chain_summary_sampled = 0
    multi_vercel_429_chains = 0
    multi_vercel_429_non_vercel_recovered = 0
    multi_vercel_429_all_failed = 0
    queue_giveup_detail_sampled = 0
    queue_giveup_detail_malformed = 0
    queue_giveup_detail_wait_max_sec = 0
    queue_giveup_detail_holders = {holder: 0 for holder in QUEUE_GIVEUP_DETAIL_HOLDERS}
    queue_acquired_detail_sampled = 0
    queue_acquired_detail_malformed = 0
    queue_acquired_detail_missing = 0
    queue_acquired_detail_wait_sum_sec = 0
    queue_acquired_detail_wait_max_sec = 0
    queue_acquired_detail_lanes = {lane: 0 for lane in QUEUE_ACQUIRED_DETAIL_LANES}
    radio_generation_groups = {}
    radio_generation_invalid_ids = 0
    radio_generation_id_overflow = 0
    by_label = {}
    recent = []
    malformed = 0
    for line in _iter_jsonl(paths, MAX_JSONL_SCAN_LINES, MAX_JSONL_SCAN_BYTES):
        try:
            event = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if not isinstance(event, dict):
            malformed += 1
            continue
        try:
            ts = int(event.get("ts") or 0)
        except (ValueError, TypeError):
            malformed += 1
            continue
        if ts < window_start or ts > now + 60:
            continue
        kind = str(event.get("event") or "")
        label = _redact_text(str(event.get("label") or "unknown"), 80)
        agent = str(event.get("agent") or "")
        rc = str(event.get("rc") or "")
        radio_generation = event.get("radio_generation")
        if radio_generation is not None:
            if not isinstance(radio_generation, str) or RADIO_GENERATION_RE.fullmatch(radio_generation) is None:
                radio_generation_invalid_ids += 1
            elif kind in RADIO_CORRELATION_EVENT_KINDS and not _radio_correlation_note(
                radio_generation_groups, radio_generation, kind, ts
            ):
                radio_generation_id_overflow += 1
        if kind == "queue_acquired":
            # Successful queue acquisition carries only wait+fixed lane in the
            # error field. Keep it out of recent_events just like giveup detail.
            raw_detail = event.get("error")
            if raw_detail is None:
                queue_acquired_detail_missing += 1
            else:
                detail = _parse_queue_acquired_detail(raw_detail)
                if detail is None:
                    queue_acquired_detail_malformed += 1
                else:
                    wait_sec, lane = detail
                    queue_acquired_detail_sampled += 1
                    queue_acquired_detail_wait_sum_sec += wait_sec
                    queue_acquired_detail_wait_max_sec = max(queue_acquired_detail_wait_max_sec, wait_sec)
                    queue_acquired_detail_lanes[lane] += 1
            continue
        if kind == "budget_exhausted":
            # Observability-only fixed counters. Never publish this event's
            # agent/provider/model/error or dynamic label into recent_events.
            component = _ai_component_bucket(label)
            budget_exhausted += 1
            budget_exhausted_components[component] += 1
            if component in BUDGET_EXHAUSTED_DETAIL_COMPONENTS:
                raw_detail = event.get("error")
                if raw_detail is None:
                    # Older events did not carry dispatch detail. Keep them
                    # compatible and distinguish absence from malformed input.
                    budget_exhausted_detail_missing += 1
                else:
                    detail = _parse_budget_exhausted_detail(raw_detail)
                    if detail is None:
                        budget_exhausted_detail_malformed += 1
                    else:
                        executed, skipped, last_budget = detail
                        budget_exhausted_detail_sampled += 1
                        row = budget_exhausted_detail_components[component]
                        row["sampled"] += 1
                        row["exec_sum"] += executed
                        row["skip_sum"] += skipped
                        if row["sampled"] == 1:
                            row["last_budget_min_sec"] = last_budget
                        else:
                            row["last_budget_min_sec"] = min(row["last_budget_min_sec"], last_budget)
                        row["last_budget_max_sec"] = max(row["last_budget_max_sec"], last_budget)
            continue
        if kind == "chain_summary":
            # The producer intentionally stores only this fixed aggregate in
            # the error field. Reject anything outside that exact grammar and
            # never add chain summaries to recent_events, where arbitrary
            # labels/models/errors could become public or evict fail evidence.
            chain = _parse_chain_summary(event.get("error"))
            if chain is not None:
                vrl, vda, non_vercel_success, terminal = chain
                chain_summary_sampled += 1
                if vrl >= 2 and vda >= 2:
                    multi_vercel_429_chains += 1
                    if non_vercel_success == 1 and terminal == "winner":
                        multi_vercel_429_non_vercel_recovered += 1
                    if terminal == "all_failed":
                        multi_vercel_429_all_failed += 1
            continue
        if kind == "queue_giveup_detail":
            # This event is emitted with a constant label and fixed grammar by
            # Soren's queue observability shim. Parse only the exact allowlist
            # and never copy the raw error/label into diagnostics or the recent
            # event sample. Malformed content is counted, not reproduced.
            detail = _parse_queue_giveup_detail(event.get("error"))
            if detail is None:
                queue_giveup_detail_malformed += 1
            else:
                wait_sec, holder = detail
                queue_giveup_detail_sampled += 1
                queue_giveup_detail_wait_max_sec = max(queue_giveup_detail_wait_max_sec, wait_sec)
                queue_giveup_detail_holders[holder] += 1
            continue
        entry = by_label.setdefault(label, {"fail": 0, "winner": 0, "agents": set(), "all_failed": 0})
        if kind == "attempt":
            attempts += 1
            continue
        if kind == "ok":
            successes += 1
            continue
        if kind == "fail":
            failures += 1
            entry["fail"] += 1
            entry["agents"].add(agent)
            if rc == RATE_LIMIT_RC:
                rate_limits += 1
        elif kind == "winner":
            winners += 1
            entry["winner"] += 1
            entry["agents"].add(agent)
        elif kind == "all_failed":
            all_failed += 1
            entry["all_failed"] += 1
            all_failed_components[_ai_component_bucket(label)] += 1
        elif kind == "queue_giveup":
            queue_giveups += 1
            queue_giveup_components[_ai_component_bucket(label)] += 1
        elif kind == "gate_giveup":
            gate_giveups += 1
        else:
            continue
        provider, model = _split_agent(agent)
        item = {
            "ts": ts,
            "component": label,
            "provider": provider,
            "model": model,
            "event": kind,
            "rc": _redact_text(rc, 16),
        }
        error = event.get("error")
        if error:
            item["error_preview"] = _redact_text(error)
        recent.append(item)
    recent = recent[-MAX_RECENT_EVENTS:]
    fallback_ok = 0
    for entry in by_label.values():
        if entry["fail"] > 0 and entry["winner"] > 0 and len(entry["agents"]) > 1:
            fallback_ok += 1
    anomalous = {}
    for label in sorted(by_label):
        entry = by_label[label]
        if entry["fail"] > 0 or entry["all_failed"] > 0:
            anomalous[label] = {
                "failures": entry["fail"],
                "all_failed": entry["all_failed"],
                "agents": sorted(a for a in entry["agents"] if a)[:5],
            }
            if len(anomalous) >= MAX_COMPONENTS:
                break
    radio_generation_correlation = _summarize_radio_generation_correlation(
        radio_generation_groups,
        radio_generation_invalid_ids,
        radio_generation_id_overflow,
        soren,
        now,
    )
    return {
        "window_sec": DIAG_WINDOW_SEC,
        "attempts": attempts,
        "successes": successes,
        "failures": failures,
        "rate_limits": rate_limits,
        "winners": winners,
        "fallbacks": fallback_ok,
        "all_failed": all_failed,
        "all_failed_components": all_failed_components,
        "recent_events_omitted": False,
        "queue_giveups": queue_giveups,
        "queue_giveup_components": queue_giveup_components,
        "gate_giveups": gate_giveups,
        "budget_exhausted": budget_exhausted,
        "budget_exhausted_components": budget_exhausted_components,
        "budget_exhausted_detail_sampled": budget_exhausted_detail_sampled,
        "budget_exhausted_detail_malformed": budget_exhausted_detail_malformed,
        "budget_exhausted_detail_missing": budget_exhausted_detail_missing,
        "budget_exhausted_detail_components": budget_exhausted_detail_components,
        "chain_summary_sampled": chain_summary_sampled,
        "multi_vercel_429_chains": multi_vercel_429_chains,
        "multi_vercel_429_non_vercel_recovered": multi_vercel_429_non_vercel_recovered,
        "multi_vercel_429_all_failed": multi_vercel_429_all_failed,
        "queue_giveup_detail_sampled": queue_giveup_detail_sampled,
        "queue_giveup_detail_malformed": queue_giveup_detail_malformed,
        "queue_giveup_detail_wait_max_sec": queue_giveup_detail_wait_max_sec,
        "queue_giveup_detail_holders": queue_giveup_detail_holders,
        "queue_acquired_detail_sampled": queue_acquired_detail_sampled,
        "queue_acquired_detail_malformed": queue_acquired_detail_malformed,
        "queue_acquired_detail_missing": queue_acquired_detail_missing,
        "queue_acquired_detail_wait_sum_sec": queue_acquired_detail_wait_sum_sec,
        "queue_acquired_detail_wait_max_sec": queue_acquired_detail_wait_max_sec,
        "queue_acquired_detail_lanes": queue_acquired_detail_lanes,
        **(
            {"radio_generation_correlation": radio_generation_correlation}
            if radio_generation_groups or radio_generation_invalid_ids or radio_generation_id_overflow
            else {}
        ),
        "malformed_lines": malformed,
        "anomalous_components": anomalous,
        "recent_events": recent,
    }


def _parse_epoch(value):
    try:
        number = int(value)
    except (ValueError, TypeError):
        return None
    return number if number > 0 else None


# Fixed enums mirrored from soviet_now strategy/persist.sh. A new upstream
# value is projected as "unknown", never as raw text.
PERSIST_RESULTS = ("ok", "no-change", "no-op", "fail", "unknown")
PERSIST_REASONS = frozenset({
    "none", "clone_missing", "invalid_message", "invalid_branch", "gh_missing",
    "identity_setup_failed", "fetch_failed", "remote_head_failed",
    "checkout_failed", "reset_failed", "copy_failed", "add_failed",
    "commit_failed", "tree_failed", "push_failed", "pr_failed", "unknown",
})
PERSIST_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,79}")
PERSIST_COMMIT = re.compile(r"[0-9a-f]{7,40}")
PERSIST_LABEL = re.compile(r"[A-Za-z0-9_-]{1,32}")
# A status file older than this while the improve loop runs means persist is
# no longer being called; the 2026-09-17 stalled-clone incident looked exactly
# like this before the file existed at all.
PERSIST_STALE_SEC = 7 * 24 * 60 * 60


def _collect_strategy_persist(soren, now):
    """Project the runtime strategy persist attempt (docich#2489).

    soviet_now's ``strategy/persist.sh`` writes a fixed-schema status document
    after every adoption attempt. Only fixed enums are emitted: the raw status
    message/error can name hosts or paths and never leaves the VM, and no file
    content is executed or evaluated here. A missing clone is the normal
    projection/no-op deployment and is not a failure.
    """
    soren = Path(soren)
    status_path = soren.parent / "soren-persist" / ".git" / "persist-status.json"
    clone_git = soren.parent / "soren-persist" / ".git"
    failure_path = soren / "tmp" / "state" / "strategy_persist_last_failure.json"
    data = _read_json(status_path)
    present = False
    try:
        present = status_path.is_file()
    except OSError:
        present = False
    clone_present = False
    try:
        clone_present = clone_git.is_dir()
    except OSError:
        clone_present = False
    entry = {
        "present": present,
        "clone_present": clone_present,
        "readable": data is not None,
        "result": "unknown",
        "reason": None,
        "rc": None,
        "origin_main": None,
        "last_success_at": None,
        "last_success_age_sec": -1,
        "age_sec": -1,
        "stale": False,
        "branch": None,
        "commit": None,
        "last_failure": None,
    }
    if present:
        try:
            entry["age_sec"] = int(now - status_path.stat().st_mtime)
        except OSError:
            entry["age_sec"] = -1
        entry["stale"] = entry["age_sec"] > PERSIST_STALE_SEC
    if data:
        result = data.get("result")
        entry["result"] = result if result in PERSIST_RESULTS else "unknown"
        reason = data.get("reason")
        if isinstance(reason, str) and reason in PERSIST_REASONS:
            entry["reason"] = reason
        elif entry["result"] == "fail":
            # Older status documents predate the reason field. Keep the
            # failure visible without inventing a cause.
            entry["reason"] = "unknown"
        rc = data.get("rc")
        if type(rc) is int and 0 <= rc <= 255:
            entry["rc"] = rc
        branch = data.get("branch")
        if isinstance(branch, str) and PERSIST_BRANCH.fullmatch(branch):
            entry["branch"] = branch
        commit = data.get("commit")
        if isinstance(commit, str) and PERSIST_COMMIT.fullmatch(commit):
            entry["commit"] = commit
        origin_main = data.get("origin_main")
        if isinstance(origin_main, str) and PERSIST_COMMIT.fullmatch(origin_main):
            entry["origin_main"] = origin_main
        last_success = _parse_epoch(data.get("last_success_at"))
        if last_success is not None:
            entry["last_success_at"] = last_success
            entry["last_success_age_sec"] = (
                int(now - last_success) if last_success <= now else -1
            )

    failure = _read_json(failure_path)
    if failure and failure.get("failure_code") == "strategy_persist_failed":
        reason = failure.get("reason")
        rc = failure.get("rc")
        label = failure.get("label")
        failed_at = _parse_epoch(failure.get("failed_at"))
        entry["last_failure"] = {
            "failure_code": "strategy_persist_failed",
            "reason": reason if isinstance(reason, str) and reason in PERSIST_REASONS else "unknown",
            "rc": rc if type(rc) is int and 0 <= rc <= 255 else None,
            "label": label if isinstance(label, str) and PERSIST_LABEL.fullmatch(label) else "unknown",
            "failed_at": failed_at,
            "age_sec": int(now - failed_at) if failed_at is not None and failed_at <= now else -1,
        }
    return entry


def _collect_improvement(soren, now):
    state_dir = soren / "tmp" / "state"
    state = _read_json(state_dir / "improve_state.json") or {}
    status = str(state.get("status") or "unknown")
    pid = state.get("pid")
    pid = pid if isinstance(pid, int) and pid > 0 else None
    pid_alive = bool(pid is not None and _pid_is_active(pid))
    started = _parse_epoch(state.get("started_at"))
    updated = _parse_epoch(state.get("updated_at"))
    lock_present = (soren / "tmp" / "improve.lock").is_file()
    monitor = _read_json(state_dir / "improve_monitor_status.json") or {}
    backoff_path = state_dir / "rate_limit_backoff"
    try:
        backing_off = backoff_path.is_file()
        backoff_age = int(now - backoff_path.stat().st_mtime) if backing_off else -1
    except OSError:
        backing_off, backoff_age = False, -1
    retry_batch = state_dir / "improve_retry_batch.json"
    try:
        retry_pending = retry_batch.is_file()
        retry_age = int(now - retry_batch.stat().st_mtime) if retry_pending else -1
        retry_bytes = int(retry_batch.stat().st_size) if retry_pending else 0
    except OSError:
        retry_pending, retry_age, retry_bytes = False, -1, 0
    running = status in ("running", "manual") and pid_alive
    stale = False
    if running and updated is not None and now - updated > 1800:
        stale = True
    if status in ("running", "manual") and not pid_alive:
        stale = True
    duration = int(now - started) if running and started else 0

    # Mirror the scheduler's stable file-backed gates without reading arbitrary
    # payloads. These fixed enums make idle retries actionable while preserving
    # the diagnostics contract: no policy evaluation, environment disclosure,
    # or runtime mutation occurs here.
    blocked_by = []
    if not running:
        if backing_off:
            blocked_by.append("rate_limit_backoff")
        if (state_dir / "peak_hour_defer").is_file():
            blocked_by.append("peak_hour_defer")
        # Soren's _improve_ab_pending intentionally treats mere presence as a
        # blocker until AB bookkeeping removes the state, including malformed
        # or aborted state.
        if (state_dir / "ab_state.json").exists():
            blocked_by.append("ab_pending")
        if (state_dir / "improve_daemon.paused").is_file():
            blocked_by.append("daemon_paused")
        if (lock_present or retry_pending) and not blocked_by:
            blocked_by.append("unknown")

    return {
        "running": bool(running),
        "status": _redact_text(status, 32),
        "pid": pid,
        "pid_alive": pid_alive,
        "started_at": started,
        "updated_at": updated,
        "duration_sec": duration,
        "phase": _redact_text(str(state.get("phase") or ""), 64),
        "stale": bool(stale),
        "lock_present": bool(lock_present),
        "backing_off": bool(backing_off),
        "backoff_age_sec": backoff_age,
        "retry_pending": bool(retry_pending),
        "retry_age_sec": retry_age,
        "retry_bytes": retry_bytes,
        "blocked_by": blocked_by,
        "persist": _collect_strategy_persist(soren, now),
        "monitor": {
            "checked_at": _parse_epoch(monitor.get("checked_at")),
            "status": _redact_text(str(monitor.get("status") or ""), 32),
        },
    }


def _git_text(repo, *args):
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *args],
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        return out.decode("utf-8", "strict").strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, UnicodeError):
        return None


STREAM_TITLE_SYNC_MAX_BYTES = 32 * 1024
STREAM_TITLE_SYNC_MAX_LINE_BYTES = 512
STREAM_TITLE_SYNC_MAX_AGE_SEC = 15 * 60
STREAM_TITLE_SYNC_FUTURE_TOLERANCE_SEC = 60
STREAM_TITLE_SYNC_EVENTS = frozenset({"invoked", "started", "result", "skipped"})
STREAM_TITLE_SYNC_SKIP_REASONS = frozenset({
    "category_only", "dry_run", "show_only", "twitch_read_failed",
    "twitch_update_failed", "category_not_configured", "updater_missing",
    "dispatch_failed", "invalid_title",
})
STREAM_TITLE_SYNC_CALL_CONDITIONS = frozenset({
    "unknown", "normal", "category_only", "dry_run", "show_only",
    "title_only", "force",
})
STREAM_TITLE_SYNC_YOUTUBE_RESULTS = frozenset({
    "not_configured", "stream_not_configured", "no_unique_live_broadcast",
    "invalid_video_id", "video_not_found", "invalid_video_snippet",
    "unchanged", "updated", "unconfirmed", "update_failed",
})
STREAM_TITLE_SYNC_KICK_RESULTS = frozenset({
    "not_configured", "invalid_broadcaster", "wrong_broadcaster", "not_live",
    "unchanged", "updated", "unconfirmed", "update_failed",
})
STREAM_TITLE_SYNC_LEGACY_RECORD_FIELDS = frozenset({
    "occurred_at", "event", "skip_reason", "youtube", "kick", "soviet_sha",
})
STREAM_TITLE_SYNC_RECORD_FIELDS = frozenset({
    "occurred_at", "event", "skip_reason", "youtube", "kick", "execution_head",
    "call_condition", "update_stream_game_sha256", "stream_title_sync_sha256",
})
STREAM_TITLE_SYNC_ID_PRESENCE_FIELDS = frozenset({
    "youtube_stream_id_present", "kick_broadcaster_id_present",
})
STREAM_TITLE_SYNC_SHA_RE = re.compile(r"\A[0-9a-f]{64}\Z")


def _stream_title_sync_empty(record_status):
    return {
        "record_status": record_status,
        "occurred_at": None,
        "age_sec": -1,
        "event": "unknown",
        "run_soren_sha": None,
        "execution_soren_head": None,
        "expected_soren_gitlink_sha": None,
        "same_soren_sha": None,
        "same_execution_head_as_gitlink": None,
        "runtime_code_matches_gitlink": None,
        "call_condition": "unknown",
        "youtube_stream_id_present": None,
        "kick_broadcaster_id_present": None,
        "update_stream_game_sha256": None,
        "stream_title_sync_sha256": None,
        "skip_reason": "unknown",
        "youtube": "unknown",
        "kick": "unknown",
        "journal_destination": {
            "root": "unknown",
            "tmp": "not_checked",
            "state": "not_checked",
            "directory": "not_checked",
            "lock_file": "not_checked",
            "events_file": "not_checked",
        },
    }


def _stream_title_sync_unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _stream_title_sync_path_status(info, *, directory=False, private=False):
    if directory:
        valid_type = stat.S_ISDIR(info.st_mode)
    else:
        valid_type = stat.S_ISREG(info.st_mode)
    if not valid_type or info.st_uid != os.getuid():
        return "unsafe"
    if not directory and getattr(info, "st_nlink", 1) != 1:
        return "unsafe"
    if private and info.st_mode & 0o077:
        return "unsafe"
    return "present"


def _stream_title_sync_source_sha256(path):
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 512 * 1024:
            return None
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(fd, 64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > 512 * 1024:
                return None
            digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None
    finally:
        os.close(fd)


def _stream_title_sync_git_blob_sha256(repo, commit_sha, relative_path):
    if (
        not isinstance(commit_sha, str)
        or not re.fullmatch(r"[0-9a-f]{40}", commit_sha)
        or relative_path not in {"update_stream_game.sh", "lib/stream_title_sync.py", "start_all.sh"}
    ):
        return None
    try:
        result = subprocess.run(
            [
                "git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                "show", commit_sha + ":" + relative_path,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or len(result.stdout) > 512 * 1024:
        return None
    return hashlib.sha256(result.stdout).hexdigest()


def _stream_title_sync_code_versions(soren, tracked_soren_root, expected_soren_sha=None):
    soren = Path(soren)
    tracked_soren_root = Path(tracked_soren_root)
    return {
        "runtime_update_stream_game_sha256": _stream_title_sync_source_sha256(
            soren / "update_stream_game.sh"
        ),
        "runtime_stream_title_sync_sha256": _stream_title_sync_source_sha256(
            soren / "lib" / "stream_title_sync.py"
        ),
        "expected_update_stream_game_sha256": _stream_title_sync_git_blob_sha256(
            tracked_soren_root, expected_soren_sha, "update_stream_game.sh"
        ),
        "expected_stream_title_sync_sha256": _stream_title_sync_git_blob_sha256(
            tracked_soren_root, expected_soren_sha, "lib/stream_title_sync.py"
        ),
    }


def _collect_stream_title_sync(soren, now, expected_soren_sha, expected_code=None):
    """Read one bounded private journal row and report fixed destination states."""
    result = _stream_title_sync_empty("absent")
    destination = result["journal_destination"]
    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    file_flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    dir_fds = []
    fd = None
    try:
        try:
            current_fd = os.open(soren, dir_flags)
        except FileNotFoundError:
            destination["root"] = "missing"
            return result
        except OSError:
            destination["root"] = "unavailable"
            result["record_status"] = "unreadable"
            return result
        dir_fds.append(current_fd)
        info = os.fstat(current_fd)
        destination["root"] = _stream_title_sync_path_status(info, directory=True)
        if destination["root"] != "present":
            result["record_status"] = "unreadable"
            return result

        for name, key, private in (
            ("tmp", "tmp", False),
            ("state", "state", False),
            ("stream_title_sync", "directory", True),
        ):
            try:
                current_fd = os.open(name, dir_flags, dir_fd=current_fd)
            except FileNotFoundError:
                destination[key] = "missing"
                return result
            except OSError:
                destination[key] = "unavailable"
                result["record_status"] = "unreadable"
                return result
            dir_fds.append(current_fd)
            info = os.fstat(current_fd)
            destination[key] = _stream_title_sync_path_status(
                info, directory=True, private=private
            )
            if destination[key] != "present":
                result["record_status"] = "unreadable"
                return result

        try:
            lock_info = os.stat("lock", dir_fd=current_fd, follow_symlinks=False)
        except FileNotFoundError:
            destination["lock_file"] = "missing"
        except OSError:
            destination["lock_file"] = "unavailable"
        else:
            destination["lock_file"] = _stream_title_sync_path_status(
                lock_info, private=True
            )

        try:
            fd = os.open("events.jsonl", file_flags, dir_fd=current_fd)
        except FileNotFoundError:
            destination["events_file"] = "missing"
            return result
        except OSError:
            destination["events_file"] = "unavailable"
            result["record_status"] = "unreadable"
            return result
        for dir_fd in reversed(dir_fds):
            try:
                os.close(dir_fd)
            except OSError:
                pass
        dir_fds.clear()

        info = os.fstat(fd)
        destination["events_file"] = _stream_title_sync_path_status(info, private=True)
        if destination["events_file"] != "present":
            result["record_status"] = "unreadable"
            return result
        if info.st_size == 0:
            result["record_status"] = "no_record"
            return result
        if info.st_size > STREAM_TITLE_SYNC_MAX_BYTES:
            result["record_status"] = "oversized"
            return result
        chunks = []
        remaining = STREAM_TITLE_SYNC_MAX_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(remaining, 4096))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > STREAM_TITLE_SYNC_MAX_BYTES:
            result["record_status"] = "oversized"
            return result
    except OSError:
        result["record_status"] = "unreadable"
        return result
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        for dir_fd in reversed(dir_fds):
            try:
                os.close(dir_fd)
            except OSError:
                pass

    if not data.endswith(b"\n"):
        result["record_status"] = "malformed"
        return result
    lines = data[:-1].split(b"\n")
    if not lines or any(not line or len(line) > STREAM_TITLE_SYNC_MAX_LINE_BYTES for line in lines):
        result["record_status"] = "malformed"
        return result
    try:
        row = json.loads(
            lines[-1].decode("utf-8", "strict"),
            object_pairs_hook=_stream_title_sync_unique_object,
        )
    except (UnicodeError, ValueError, json.JSONDecodeError):
        result["record_status"] = "malformed"
        return result
    if not isinstance(row, dict):
        result["record_status"] = "malformed"
        return result

    row_fields = set(row)
    is_legacy = row_fields == STREAM_TITLE_SYNC_LEGACY_RECORD_FIELDS
    has_id_presence = row_fields == (
        STREAM_TITLE_SYNC_RECORD_FIELDS | STREAM_TITLE_SYNC_ID_PRESENCE_FIELDS
    )
    if not is_legacy and not has_id_presence and row_fields != STREAM_TITLE_SYNC_RECORD_FIELDS:
        result["record_status"] = "malformed"
        return result

    occurred_at = row.get("occurred_at")
    event = row.get("event")
    skip_reason = row.get("skip_reason")
    youtube = row.get("youtube")
    kick = row.get("kick")
    if is_legacy:
        execution_head = row.get("soviet_sha")
        call_condition = "unknown"
        updater_sha256 = None
        helper_sha256 = None
    else:
        execution_head = row.get("execution_head")
        call_condition = row.get("call_condition")
        updater_sha256 = row.get("update_stream_game_sha256")
        helper_sha256 = row.get("stream_title_sync_sha256")

    valid_execution_head = (
        execution_head is None
        or (
            isinstance(execution_head, str)
            and re.fullmatch(r"[0-9a-f]{40}", execution_head)
        )
    )
    valid_source_sha256 = lambda value: value is None or (
        isinstance(value, str) and STREAM_TITLE_SYNC_SHA_RE.fullmatch(value)
    )
    if (
        not isinstance(occurred_at, str)
        or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", occurred_at)
        or not isinstance(event, str)
        or event not in STREAM_TITLE_SYNC_EVENTS
        or not isinstance(skip_reason, str)
        or not isinstance(youtube, str)
        or not isinstance(kick, str)
        or not valid_execution_head
        or (is_legacy and not isinstance(execution_head, str))
        or (
            not is_legacy
            and (
                not isinstance(call_condition, str)
                or call_condition not in STREAM_TITLE_SYNC_CALL_CONDITIONS
            )
        )
        or not valid_source_sha256(updater_sha256)
        or not valid_source_sha256(helper_sha256)
        or (has_id_presence and any(
            type(row[field]) is not bool for field in STREAM_TITLE_SYNC_ID_PRESENCE_FIELDS
        ))
    ):
        result["record_status"] = "malformed"
        return result

    if event == "result":
        if (
            skip_reason != "none"
            or youtube not in STREAM_TITLE_SYNC_YOUTUBE_RESULTS
            or kick not in STREAM_TITLE_SYNC_KICK_RESULTS
        ):
            result["record_status"] = "malformed"
            return result
    elif event in {"invoked", "started"}:
        if skip_reason != "none" or youtube != "not_run" or kick != "not_run":
            result["record_status"] = "malformed"
            return result
    elif (
        skip_reason not in STREAM_TITLE_SYNC_SKIP_REASONS
        or youtube != "not_run"
        or kick != "not_run"
    ):
        result["record_status"] = "malformed"
        return result

    try:
        stamp = dt.datetime.strptime(
            occurred_at, "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=dt.timezone.utc)
    except ValueError:
        result["record_status"] = "malformed"
        return result

    age = int(now - stamp.timestamp())
    expected_sha_valid = (
        isinstance(expected_soren_sha, str)
        and re.fullmatch(r"[0-9a-f]{40}", expected_soren_sha)
    )
    same_head = (
        execution_head == expected_soren_sha
        if execution_head is not None and expected_sha_valid
        else None
    )
    result.update({
        "occurred_at": occurred_at,
        "age_sec": max(0, age),
        "event": event,
        "run_soren_sha": execution_head,
        "execution_soren_head": execution_head,
        "expected_soren_gitlink_sha": expected_soren_sha if expected_sha_valid else None,
        "same_soren_sha": same_head,
        "same_execution_head_as_gitlink": same_head,
        "call_condition": call_condition,
        "update_stream_game_sha256": updater_sha256,
        "stream_title_sync_sha256": helper_sha256,
    })

    if is_legacy:
        if not expected_sha_valid:
            result["record_status"] = "source_unavailable"
            return result
        if not same_head:
            result["record_status"] = "source_mismatch"
            return result
    else:
        expected_updater_sha = (
            expected_code.get("expected_update_stream_game_sha256")
            if isinstance(expected_code, dict)
            else None
        )
        expected_helper_sha = (
            expected_code.get("expected_stream_title_sync_sha256")
            if isinstance(expected_code, dict)
            else None
        )
        code_comparison_available = (
            isinstance(expected_updater_sha, str)
            and STREAM_TITLE_SYNC_SHA_RE.fullmatch(expected_updater_sha)
            and isinstance(expected_helper_sha, str)
            and STREAM_TITLE_SYNC_SHA_RE.fullmatch(expected_helper_sha)
            and isinstance(updater_sha256, str)
            and isinstance(helper_sha256, str)
        )
        code_matches = (
            updater_sha256 == expected_updater_sha
            and helper_sha256 == expected_helper_sha
            if code_comparison_available
            else None
        )
        result["runtime_code_matches_gitlink"] = code_matches
        if not code_comparison_available or not expected_sha_valid:
            result["record_status"] = "source_unavailable"
            return result
        if not code_matches:
            result["record_status"] = "source_mismatch"
            return result

    if age < -STREAM_TITLE_SYNC_FUTURE_TOLERANCE_SEC:
        result["record_status"] = "future"
        return result
    if age > STREAM_TITLE_SYNC_MAX_AGE_SEC:
        result["record_status"] = "stale"
        return result

    result["record_status"] = "fresh"
    if has_id_presence:
        for field in STREAM_TITLE_SYNC_ID_PRESENCE_FIELDS:
            result[field] = row[field]
    result["skip_reason"] = skip_reason
    result["youtube"] = youtube
    result["kick"] = kick
    return result


STREAM_TITLE_LOG_MAX_BYTES = 32 * 1024
STREAM_TITLE_LOG_MAX_LINES = 256
STREAM_TITLE_LOG_MAX_LINE_BYTES = 4096
STREAM_TITLE_LOG_SOURCES = {
    "game": ("soren", ("tmp", "logs", "stream_game.log"), "stream_game"),
    "dispatch": ("state", ("logs", "stream-game.log"), "stream_game"),
    "day": ("soren", ("tmp", "logs", "stream_title_day.log"), "stream_title"),
}


STREAM_TITLE_READ_REJECTIONS = frozenset({
    "root_invalid", "root_owner_mismatch", "root_writable",
    "directory_owner_mismatch", "directory_writable", "not_regular",
    "file_owner_mismatch", "multiple_links", "file_writable",
})


class _StreamTitleUnsafe(ValueError):
    """Carry a fixed metadata-only refusal without paths, IDs or raw errors."""

    def __init__(self, reason):
        super().__init__("unsafe title source")
        self.reason = reason if reason in STREAM_TITLE_READ_REJECTIONS else "unknown"


def _stream_title_open_fixed(root, parts):
    """Open fixed sources through owned, non-writable-by-others directories.

    Keep the parent descriptor for a post-read identity check. No environment
    override, glob, symlink, device, FIFO or multiply linked file is accepted.
    """
    root = Path(root)
    if not root.is_absolute() or ".." in root.parts:
        raise _StreamTitleUnsafe("root_invalid")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root.anchor, directory_flags)
    fd = None
    try:
        # O_NOFOLLOW on a multi-component root protects only its final part.
        # Traverse every component, including ancestors of the configured root.
        for part in root.parts[1:]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        for part in (None, *parts[:-1]):
            if part is not None:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=directory)
                os.close(directory)
                directory = child
            info = os.fstat(directory)
            stage = "root" if part is None else "directory"
            if info.st_uid != os.getuid():
                raise _StreamTitleUnsafe(stage + "_owner_mismatch")
            if info.st_mode & 0o022:
                raise _StreamTitleUnsafe(stage + "_writable")
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=directory)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise _StreamTitleUnsafe("not_regular")
        if info.st_uid != os.getuid():
            raise _StreamTitleUnsafe("file_owner_mismatch")
        if info.st_nlink != 1:
            raise _StreamTitleUnsafe("multiple_links")
        if info.st_mode & 0o022:
            raise _StreamTitleUnsafe("file_writable")
        return fd, directory, info
    except Exception:
        if fd is not None:
            os.close(fd)
        os.close(directory)
        raise


def _stream_title_file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_uid, info.st_mode, info.st_nlink)


def _stream_title_log_observation(root, parts, prefix, now, sync):
    """Report the newest complete log observation, not a current root cause.

    The public producers have neither run IDs nor UTC offsets in these logs.
    Host-local time is only an estimate; even a nearby journal timestamp is
    explicitly time-window-only evidence. Retain stale observations, labelled
    as such, but never search backwards for an old failure after a newer
    success, unknown line, partial write or log rotation.
    """
    result = {"record_status": "unreadable", "observed_outcome": "unknown",
              "observed_reason": "unknown", "age_sec": -1,
              "time_basis": "host_local_unverified",
              "journal_relation": "unknown", "tail_truncated": False,
              "read_rejection": "unknown"}
    fd = directory = None
    try:
        fd, directory, before = _stream_title_open_fixed(root, parts)
        offset = max(0, before.st_size - STREAM_TITLE_LOG_MAX_BYTES)
        os.lseek(fd, offset, os.SEEK_SET)
        raw = bytearray()
        while len(raw) < STREAM_TITLE_LOG_MAX_BYTES + 1:
            chunk = os.read(fd, min(4096, STREAM_TITLE_LOG_MAX_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        after = os.fstat(fd)
        path_info = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        # Also reopen the fixed traversal: replacing any ancestor during the
        # read must not turn a historical inode into the current source.
        check_fd, check_dir, reopened = _stream_title_open_fixed(root, parts)
        os.close(check_fd)
        os.close(check_dir)
        identity = _stream_title_file_identity(before)
        if any(_stream_title_file_identity(item) != identity
               for item in (after, path_info, reopened)):
            result["record_status"] = "changed"
            return result
        result["tail_truncated"] = offset > 0
        if len(raw) > STREAM_TITLE_LOG_MAX_BYTES:
            result["record_status"] = "changed"
            return result
        result["read_rejection"] = "none"
    except FileNotFoundError:
        result["record_status"] = "absent"
        return result
    except _StreamTitleUnsafe as error:
        result.update(record_status="unsafe", read_rejection=error.reason)
        return result
    except ValueError:
        result["record_status"] = "unsafe"
        return result
    except OSError:
        return result
    finally:
        if fd is not None:
            os.close(fd)
        if directory is not None:
            os.close(directory)
    if not raw:
        result["record_status"] = "empty"
        return result
    if not raw.endswith(b"\n"):
        result["record_status"] = "incomplete"
        return result
    if offset:
        cut = raw.find(b"\n")
        raw = raw[cut + 1:] if cut >= 0 else b""
    lines = raw.splitlines()
    if len(lines) > STREAM_TITLE_LOG_MAX_LINES:
        lines = lines[-STREAM_TITLE_LOG_MAX_LINES:]
        result["tail_truncated"] = True
    if not lines or len(lines[-1]) > STREAM_TITLE_LOG_MAX_LINE_BYTES:
        result["record_status"] = "unrecognized"
        return result
    # Copied/rotated logs may append an older failure after a newer success.
    # A timestamp regression in this bounded source makes ordering ambiguous;
    # do not mistake the last physical line for the most recent execution.
    previous_stamp = None
    for item in lines:
        header = re.match(rb"\[" + prefix.encode("ascii") + rb" (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] ", item)
        if header:
            try:
                value = dt.datetime.strptime(header[1].decode("ascii"), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if previous_stamp is not None and value < previous_stamp:
                result["record_status"] = "ambiguous_order"
                return result
            previous_stamp = value
    try:
        line = lines[-1].decode("utf-8", "strict")
        match = re.fullmatch(r"\[" + prefix + r" (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] ([^\r\n\x00]*)", line)
        if not match:
            raise ValueError("unknown producer line")
        stamp = dt.datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S").timestamp()
    except (UnicodeError, ValueError, OverflowError, OSError):
        result["record_status"] = "unrecognized"
        return result
    age = int(now - stamp)
    result["age_sec"] = age
    if age < -STREAM_TITLE_SYNC_FUTURE_TOLERANCE_SEC:
        result["record_status"] = "future"
        return result
    message = match[2]
    reason = "unknown"
    exact_failures = {
        "ERROR: no token (set TWITCH_GAME_TOKEN, TWITCH_TITLE_TOKEN, TWITCH_BOT_TOKEN or TWITCH_PREDICTIONS_TOKEN)": "credential_missing",
        "ERROR: TWITCH_BROADCASTER_ID not set": "broadcaster_missing",
        "ERROR: no valid broadcaster credential with channel:manage:broadcast": "credential_candidates_rejected",
        "ERROR: failed to choose public title body": "body_selection_failed",
        "ERROR: failed to compose public title": "composition_failed",
    }
    starts = {
        "ERROR: no client id (token invalid? resp: ": "credential_validation_failed",
        "ERROR: public title helper not found: ": "helper_missing",
        "ERROR: failed to fetch current channel (resp: ": "channel_read_failed",
        "ERROR: failed to fetch current title (resp: ": "channel_read_failed",
        "ERROR: PATCH failed (HTTP ": "channel_update_failed",
        "ERROR: game toml not found: ": "game_config_missing",
        "ERROR: [twitch].category_id が解決できません ": "category_unresolved",
        "ERROR: failed to compute day N ": "day_computation_failed",
    }
    if message in exact_failures:
        reason = exact_failures[message]
    elif re.fullmatch(r"ERROR: token\(login=[^)\r\n]{1,128}\) lacks 'channel:manage:broadcast' scope\. TWITCH_GAME_TOKEN \(broadcaster の broadcast 付きトークン\) を設定してください。", message):
        reason = "broadcast_scope_missing"
    else:
        reason = next((value for start, value in starts.items() if message.startswith(start)), "unknown")
    outcome = "failure" if reason != "unknown" else "unknown"
    if (message == "already up to date; no change needed"
            or (prefix == "stream_title" and re.fullmatch(r"title already current for day [1-9][0-9]{0,8}; no change needed", message))):
        outcome, reason = "unchanged", "none"
    elif (message.startswith("OK: updated title=")
          or (prefix == "stream_title" and message.startswith("OK: title updated -> "))):
        outcome, reason = "twitch_updated", "none"
    elif message.startswith("current: ") or (prefix == "stream_title" and message.startswith("current title: ")):
        outcome, reason = "channel_read", "none"
    elif message.startswith("desired title: "):
        outcome, reason = "composed", "none"
    elif re.fullmatch(r"using credential: TWITCH_(?:TITLE|PREDICTIONS|BOT)_TOKEN", message):
        outcome, reason = "credential_selected", "none"
    result.update(observed_outcome=outcome, observed_reason=reason)
    result["record_status"] = (
        "unrecognized" if outcome == "unknown"
        else "stale" if age > STREAM_TITLE_SYNC_MAX_AGE_SEC else "fresh"
    )
    try:
        journal_stamp = dt.datetime.strptime(sync["occurred_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
        if sync.get("event") == "invoked":
            result["journal_relation"] = (
                "time_window_only" if 0 <= stamp - journal_stamp <= 120
                else "not_correlated"
            )
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    return result


def _stream_title_day_script(soren):
    result = {"record_status": "unreadable", "mode": None, "executable": None,
              "read_rejection": "unknown"}
    fd = directory = None
    try:
        fd, directory, info = _stream_title_open_fixed(soren, ("update_stream_title_day.sh",))
        result.update(record_status="observed", mode=f"{stat.S_IMODE(info.st_mode):04o}",
                      executable=bool(info.st_mode & stat.S_IXUSR), read_rejection="none")
    except FileNotFoundError:
        result["record_status"] = "absent"
    except _StreamTitleUnsafe as error:
        result["read_rejection"] = error.reason
    except (OSError, ValueError):
        pass
    finally:
        if fd is not None:
            os.close(fd)
        if directory is not None:
            os.close(directory)
    return result


def _stream_title_day_unit(scope, kind):
    # Result/exit_status are the manager's LAST execution, whose freshness and
    # relationship to a title log are unproven, not evidence of today's tick.
    result = {"load_state": "unknown", "active_state": "unknown",
              "enabled_state": "unknown", "result": "unknown",
              "exit_status": None, "result_freshness": "unknown"}
    properties = ("LoadState", "ActiveState", "UnitFileState", "Result",
                  "ExecMainCode", "ExecMainStatus")
    answer = _systemctl_scope(scope, ["show", f"soren-title-day.{kind}",
                                    "--property=" + ",".join(properties), "--no-pager"], timeout=1)
    if answer is None or len(answer[1]) > 4096:
        return result
    values = {}
    for line in answer[1].splitlines():
        key, separator, value = line.partition("=")
        if not separator or key not in properties or key in values:
            return result
        values[key] = value
    allowed = {
        "load_state": ("LoadState", {"loaded", "not-found", "error", "masked", "bad-setting", "merged", "stub"}),
        "active_state": ("ActiveState", {"active", "inactive", "failed", "activating", "deactivating", "reloading", "maintenance", "refreshing"}),
        "enabled_state": ("UnitFileState", {"enabled", "enabled-runtime", "disabled", "static", "masked", "masked-runtime", "linked", "linked-runtime", "alias", "indirect", "generated", "transient", "not-found", "bad"}),
        "result": ("Result", {"success", "exit-code", "signal", "core-dump", "timeout", "watchdog", "start-limit-hit", "resources", "protocol", "exec-condition", "oom-kill"}),
    }
    for field, (key, choices) in allowed.items():
        if values.get(key) in choices:
            result[field] = values[key]
    exit_status = values.get("ExecMainStatus", "")
    if values.get("ExecMainCode") == "1" and re.fullmatch(r"[0-9]{1,3}", exit_status) and int(exit_status) <= 255:
        result["exit_status"] = int(exit_status)
    return result


def _collect_stream_title_attempts(soren, state_dir, now, sync=None):
    roots = {"soren": soren, "state": state_dir}
    return {
        "schema_version": 1,
        "current_failure": "unknown",
        "logs": {name: _stream_title_log_observation(roots[root], parts, prefix, now, sync)
                 for name, (root, parts, prefix) in STREAM_TITLE_LOG_SOURCES.items()},
        "day_script": _stream_title_day_script(soren),
        "day_units": {scope: {kind: _stream_title_day_unit(scope, kind)
                              for kind in ("service", "timer")}
                      for scope in ("system", "user")},
    }


def _supervisor_directory(path, dir_fd=None):
    flags = (os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
             | getattr(os, "O_CLOEXEC", 0))
    return os.open(path, flags, dir_fd=dir_fd)


def _supervisor_read(path, limit, dir_fd=None):
    """Bounded regular-file read; never follow a state/metadata symlink."""
    flags = (os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_CLOEXEC", 0))
    fd = os.open(path, flags, dir_fd=dir_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("unsafe metadata")
        with os.fdopen(fd, "rb", closefd=False) as source:
            data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError("oversized metadata")
        return data
    finally:
        os.close(fd)


def _supervisor_unit_pid():
    """One fixed system-scope property, not ExecStart/argv/environment."""
    try:
        result = subprocess.run(
            ["systemctl", "show", "soren-runtime.service", "--property=MainPID", "--value"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=False,
        )
        value = result.stdout.strip()
        if result.returncode == 0 and re.fullmatch(rb"[1-9][0-9]{0,9}", value):
            return int(value)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _supervisor_process_start(proc_root, pid, process_fd):
    if os.fstat(process_fd).st_uid != os.getuid():
        raise ValueError("foreign process")
    data = _supervisor_read("stat", 4096, dir_fd=process_fd)
    # comm can itself contain ')' or whitespace; never emit it.
    if not data.startswith(str(pid).encode() + b" ("):
        raise ValueError("invalid process")
    fields = data[data.rfind(b")") + 2:].split()
    if len(fields) < 20 or fields[0] not in (b"R", b"S", b"D", b"T", b"t", b"I"):
        raise ValueError("inactive process")
    if not re.fullmatch(rb"[1-9][0-9]{0,19}", fields[19]):
        raise ValueError("invalid process start")
    ticks = int(fields[19])
    return ticks


def _supervisor_script_fingerprint(path, expected_fd_target=None, dir_fd=None):
    """Hash only fixed start_all.sh or Bash's validated script FD 255.

    Opening a Linux /proc FD creates a separate read description: do not seek
    or read the target process's descriptor itself. Never scan other FDs.
    """
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    if expected_fd_target is None:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    else:
        target = os.readlink(path, dir_fd=dir_fd)
        if target not in (expected_fd_target, expected_fd_target + " (deleted)"):
            raise ValueError("unexpected script descriptor")
    fd = os.open(path, flags, dir_fd=dir_fd)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_size <= 0 or before.st_size > 512 * 1024):
            raise ValueError("unsafe script")
        signature = lambda info: (info.st_dev, info.st_ino, info.st_size,
                                  info.st_mtime_ns, info.st_ctime_ns)
        if expected_fd_target is not None and (
                os.readlink(path, dir_fd=dir_fd) != target
                or signature(before) != signature(os.stat(path, dir_fd=dir_fd))):
            raise ValueError("descriptor changed")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(fd, min(64 * 1024, 512 * 1024 + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > 512 * 1024:
                raise ValueError("oversized script")
            digest.update(chunk)
        if (signature(before) != signature(os.fstat(fd))
                or signature(before) != signature(os.stat(path, dir_fd=dir_fd,
                    follow_symlinks=expected_fd_target is not None))):
            raise ValueError("script changed")
        if expected_fd_target is not None and os.readlink(path, dir_fd=dir_fd) != target:
            raise ValueError("descriptor changed")
        return digest.hexdigest(), int(before.st_mtime), int(before.st_ctime)
    finally:
        os.close(fd)


def _collect_supervisor_identity(soren, expected_sha, proc_root=Path("/proc")):
    """Source/age evidence only: never certify already-defined Bash functions.

    PID/start ticks stay internal for race detection. A matching disk/held-FD
    hash does not prove function memory, and a same-PID exec can reload code
    without changing process start time. No signal or runtime write is used.
    """
    source = Path(soren).absolute() / "start_all.sh"
    expected = _stream_title_sync_git_blob_sha256(
        PROD_ROOT / "games/soviet_now", expected_sha, "start_all.sh"
    )
    result = {
        "status": "unavailable", "reason": "pidfile_unavailable",
        "loaded_functions_status": "unverified",
        "expected_script_sha256": expected, "deployed_script_sha256": None,
        "open_script_sha256": None, "deployed_matches_expected": None,
        "open_script_matches_expected": None, "pidfile_matches_unit": None,
        "identity_stable": None, "process_started_at": None,
        "deployed_script_mtime": None, "deployed_script_ctime": None,
    }
    handles = []
    def pin(path, dir_fd=None):
        fd = _supervisor_directory(path, dir_fd)
        handles.append(fd)
        return fd
    try:
        root_fd = pin(soren)
        try:
            digest, mtime, ctime = _supervisor_script_fingerprint("start_all.sh", dir_fd=root_fd)
            result.update(deployed_script_sha256=digest, deployed_script_mtime=mtime,
                          deployed_script_ctime=ctime)
            if expected:
                result["deployed_matches_expected"] = digest == expected
        except (OSError, ValueError):
            pass
        tmp_fd = pin("tmp", root_fd)
        state_fd = pin("state", tmp_fd)
        value = _supervisor_read("start_all.pid", 32, dir_fd=state_fd).strip()
        if not re.fullmatch(rb"[1-9][0-9]{0,9}", value):
            return result
        pid = int(value)
        unit_pid = _supervisor_unit_pid()
        if unit_pid is None:
            result["reason"] = "unit_unavailable"
            return result
        result["pidfile_matches_unit"] = pid == unit_pid
        if pid != unit_pid:
            result["reason"] = "unit_pid_mismatch"
            return result
        result["reason"] = "process_unavailable"
        # A held /proc/PID directory cannot turn into a recycled PID's
        # directory. All process reads below are relative to this handle.
        process_fd = pin(proc_root / str(pid))
        started = _supervisor_process_start(proc_root, pid, process_fd)
        executable = os.readlink("exe", dir_fd=process_fd)
        if Path(executable).name != "bash":
            result["reason"] = "not_bash"
            return result
        try:
            boot = re.search(rb"(?m)^btime ([0-9]{1,12})$", _supervisor_read(proc_root / "stat", 512 * 1024))
            hz = os.sysconf("SC_CLK_TCK")
            if boot and hz > 0:
                result["process_started_at"] = int(int(boot[1]) + started / hz)
        except (OSError, ValueError):
            pass
        result["reason"] = "script_fd_unavailable"
        try:
            script_dir_fd = pin("fd", process_fd)
            digest, _, _ = _supervisor_script_fingerprint(
                "255", str(source), dir_fd=script_dir_fd
            )
            result["open_script_sha256"] = digest
        except (OSError, ValueError):
            pass
        try:
            current_fd = pin(proc_root / str(pid))
            stable = (_supervisor_process_start(proc_root, pid, process_fd) == started
                      and _supervisor_process_start(proc_root, pid, current_fd) == started
                      and os.fstat(process_fd).st_ino == os.fstat(current_fd).st_ino
                      and os.readlink("exe", dir_fd=process_fd) == executable
                      and _supervisor_read("start_all.pid", 32, dir_fd=state_fd).strip() == value
                      and _supervisor_unit_pid() == pid)
            if stable and result["open_script_sha256"] is not None:
                stable = (_supervisor_script_fingerprint(
                    "255", str(source), dir_fd=script_dir_fd
                )[0] == result["open_script_sha256"])
        except (OSError, ValueError):
            stable = False
        if not stable:
            result.update(reason="identity_changed", identity_stable=False,
                          process_started_at=None, open_script_sha256=None)
            return result
        result["identity_stable"] = True
        if result["open_script_sha256"] is not None:
            result.update(status="observed", reason="source_evidence_only")
            if expected:
                result["open_script_matches_expected"] = result["open_script_sha256"] == expected
                if not result["open_script_matches_expected"]:
                    result["reason"] = "open_script_differs_expected"
    except (OSError, ValueError):
        pass
    finally:
        for fd in reversed(handles):
            os.close(fd)
    return result


def _collect_meta(soren, now):
    docich_head = _git_text(PROD_ROOT, "rev-parse", "HEAD")
    if not docich_head or not re.fullmatch(r"[0-9a-f]{40}", docich_head):
        docich_head = None
    soviet_link = _git_text(PROD_ROOT, "ls-tree", "HEAD", "--", "games/soviet_now")
    soviet_head = None
    if soviet_link:
        fields = soviet_link.split()
        if len(fields) >= 3 and fields[0] == "160000" and re.fullmatch(r"[0-9a-f]{40}", fields[2]):
            soviet_head = fields[2]
    runtime_soren_head = _git_text(soren, "rev-parse", "--verify", "HEAD")
    if not runtime_soren_head or not re.fullmatch(r"[0-9a-f]{40}", runtime_soren_head):
        runtime_soren_head = None
    soren_code = _stream_title_sync_code_versions(
        soren, PROD_ROOT / "games" / "soviet_now", soviet_head
    )
    return {
        "generated_at": now,
        "window_sec": DIAG_WINDOW_SEC,
        "soren_root_exists": soren.is_dir(),
        "docich_head": docich_head,
        "soviet_head": soviet_head,
        "soren_gitlink_sha": soviet_head,
        "runtime_soren_head": runtime_soren_head,
        "soren_code": soren_code,
    }


# Owned submodule allowlist for tracked-drift attribution. This MUST stay
# identical to the gateway's ``OWNED_SUBMODULES`` contract; a regression test
# asserts the two mappings are equal. Only fixed categories/counters are ever
# emitted for drift -- never paths, file names, diffs, bytes or raw exception
# text.
OWNED_SUBMODULES = {
    "games/soviet_now": "https://github.com/azumag/soviet_now.git",
    "games/hanjuku-sfc-speedrun": "https://github.com/azumag/hanjuku-sfc-speedrun.git",
}

TRACKED_DRIFT_CATEGORIES = (
    "parent_tracked_dirty",
    "owned_submodule_head_mismatch",
    "owned_submodule_tracked_dirty",
    "owned_submodule_missing_or_invalid",
)


def classify_tracked_drift(scan_complete, parent_dirty, submodule_drift):
    """Reduce tracked-drift probes to fixed booleans/counters only.

    ``submodule_drift`` is an iterable of per-submodule probe dicts (or ``None``
    when an allowlisted path is simply absent from this commit). An incomplete
    scan makes ``unknown`` and ``drift_detected`` explicit, so a failed probe is
    never reported as a clean zero (#412).
    """
    probes = [item for item in submodule_drift if item]
    missing = any(item.get("missing_or_invalid") for item in probes)
    head_mismatch = any(item.get("head_mismatch") for item in probes)
    tracked_dirty = any(item.get("tracked_dirty") for item in probes)
    scan_complete = bool(scan_complete)
    result = {
        "scan_complete": int(scan_complete),
        "parent_tracked_dirty": int(bool(parent_dirty)),
        "owned_submodule_head_mismatch": int(head_mismatch),
        "owned_submodule_tracked_dirty": int(tracked_dirty),
        "owned_submodule_missing_or_invalid": int(missing),
        "unknown": int(not scan_complete),
    }
    result["drift_detected"] = int(
        not scan_complete or any(result[name] for name in TRACKED_DRIFT_CATEGORIES)
    )
    return result


def _declared_submodule_url(root, path):
    """Return the ``.gitmodules`` url for ``path`` (``""`` if absent/unreadable)."""
    try:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(root / ".gitmodules", encoding="utf-8")
    except (OSError, configparser.Error):
        return ""
    for section in parser.sections():
        if parser.get(section, "path", fallback="") == path:
            return parser.get(section, "url", fallback="") or ""
    return ""


def _probe_tracked_drift_submodule(root, path):
    """Return ``(probe, complete)`` for one allowlisted submodule.

    ``probe`` is ``None`` when the path is not a gitlink in ``HEAD`` (nothing to
    attribute), a fixed-category dict otherwise. ``complete=False`` marks a scan
    that could not be finished and must become ``unknown``.
    """
    probe = {"missing_or_invalid": False, "head_mismatch": False, "tracked_dirty": False}
    link = _git_text(root, "ls-tree", "HEAD", "--", path)
    if link is None:
        return None, False
    if not link:
        return None, True
    fields = link.split()
    if len(fields) < 3 or fields[0] != "160000" or not re.fullmatch(r"[0-9a-f]{40}", fields[2]):
        probe["missing_or_invalid"] = True
        return probe, True
    gitlink = fields[2]
    if _declared_submodule_url(root, path) != OWNED_SUBMODULES[path]:
        probe["missing_or_invalid"] = True
        return probe, True
    work = root / path
    if not work.is_dir():
        probe["missing_or_invalid"] = True
        return probe, True
    # ``git -C`` climbs to the nearest enclosing repository, so an
    # uninitialized/empty submodule directory would otherwise be probed as the
    # parent checkout. Require the submodule directory to be its own worktree
    # root before attributing a head mismatch or dirty state.
    toplevel = _git_text(work, "rev-parse", "--show-toplevel")
    if toplevel is None:
        return None, False
    if Path(toplevel).resolve() != work.resolve():
        probe["missing_or_invalid"] = True
        return probe, True
    head = _git_text(work, "rev-parse", "HEAD")
    if head is None:
        return None, False
    if head != gitlink:
        probe["head_mismatch"] = True
    porcelain = _git_text(work, "status", "--porcelain", "--untracked-files=no")
    if porcelain is None:
        return None, False
    if porcelain:
        probe["tracked_dirty"] = True
    return probe, True


def _collect_tracked_drift(root):
    """Fixed-category attribution for why ``git_clean(root)`` would be false.

    Read-only. Emits only the fixed categories/counters from
    ``TRACKED_DRIFT_CATEGORIES`` plus ``scan_complete``/``unknown``/
    ``drift_detected``. Never emits paths, file names, diffs, bytes or raw
    exception text.
    """
    scan_complete = True
    parent_dirty = False
    parent = _git_text(root, "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all")
    if parent is None:
        scan_complete = False
    else:
        parent_dirty = bool(parent)
    submodule_drift = []
    for path in OWNED_SUBMODULES:
        probe, complete = _probe_tracked_drift_submodule(root, path)
        submodule_drift.append(probe)
        if not complete:
            scan_complete = False
    return classify_tracked_drift(scan_complete, parent_dirty, submodule_drift)


# The direct broadcast template (next-corner card, rails) is served either from
# the docich production checkout or from the Soren runtime copy, depending on
# SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE. A deploy that changes the docich
# file can therefore leave the live rails on the old template (#4284/#4289).
# This read-only probe reports, per fixed candidate, the bounded identity and
# the next-corner font sizes so the served file is observable without exposing
# file contents, paths or the override value.
BROADCAST_TEMPLATE_REL = "overlays/direct_broadcast_overlay.html"
BROADCAST_TEMPLATE_MAX_BYTES = 8 * 1024 * 1024
BROADCAST_TEMPLATE_ENV_KEYS = (
    "SOREN_STREAM_BACKEND",
    "SOREN_DIRECT_STAGE_LAYOUT",
    "SOREN_DIRECT_OVERLAY_ENABLED",
    "SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED",
    "SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE",
)


def _env_file_value(path, key):
    """Read one ``KEY=value`` from an env file without sourcing it."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if not line.startswith(key + "="):
            continue
        value = line.split("=", 1)[1].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        return value
    return None


def _broadcast_template_probe(path, now):
    result = {"present": False}
    try:
        info = path.stat()
    except OSError:
        return result
    # stat() may succeed while the follow-up metadata checks still fail on a
    # protected production checkout; keep diagnostics best-effort (PR #4307
    # found the same residual path after the v883 collector guard).
    try:
        if path.is_symlink() or not path.is_file():
            return result
    except OSError:
        return result
    result["present"] = True
    result["size"] = info.st_size
    result["mtime_age_sec"] = max(0, int(now - info.st_mtime))
    try:
        with path.open("rb") as handle:
            data = handle.read(BROADCAST_TEMPLATE_MAX_BYTES)
    except OSError:
        result["readable"] = False
        return result
    result["readable"] = True
    result["sha256_16"] = hashlib.sha256(data).hexdigest()[:16]
    result["has_next_corner_card"] = b'id="next-corner"' in data
    for label in ("label", "when"):
        match = re.search(
            rb"\.next-corner-" + label.encode() + rb"\s*\{[^}]*font-size:\s*([0-9.]+)px",
            data,
        )
        result[f"next_corner_{label}_font_px"] = (
            float(match.group(1)) if match else None
        )
    return result


def _safe_is_file(path):
    """is_file() that treats an unreadable parent as absent.

    The diagnostics collector always probes the production docich path; on a
    runner where /home/ubuntu exists but is not readable, Path.is_file()
    raises PermissionError and crashed every collector test (security-
    regressions on PRs, 2026-11-15).
    """
    try:
        return path.is_file()
    except OSError:
        return False


def _collect_broadcast_template(soren, docich_root=None, now=None):
    """Fixed-category view of the resolved broadcast template identity."""
    soren = Path(soren)
    docich_root = Path(docich_root) if docich_root is not None else Path("/home/ubuntu/docich")
    now = time.time() if now is None else now
    env = {}
    for key in BROADCAST_TEMPLATE_ENV_KEYS:
        value = _env_file_value(soren / ".env", key)
        # Only the template path is classified below; never emit its value.
        env[key] = value if key != "SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE" else None
    override = _env_file_value(soren / ".env", "SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE") or ""
    override = override.strip()
    docich_template = docich_root / BROADCAST_TEMPLATE_REL
    soren_template = soren / BROADCAST_TEMPLATE_REL
    if override:
        if override == BROADCAST_TEMPLATE_REL:
            resolved = "override-soren-relative"
        elif Path(override).is_absolute() and Path(override) == docich_template:
            resolved = "override-docich-absolute"
        else:
            resolved = "override-other"
    elif _safe_is_file(docich_template):
        resolved = "docich"
    else:
        resolved = "soren-fallback"
    return {
        "backend": env.get("SOREN_STREAM_BACKEND"),
        "layout": env.get("SOREN_DIRECT_STAGE_LAYOUT"),
        "overlay_enabled": env.get("SOREN_DIRECT_OVERLAY_ENABLED"),
        "broadcast_enabled": env.get("SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED"),
        "override_present": bool(override),
        "resolved_source": resolved,
        "docich_template": _broadcast_template_probe(docich_template, now),
        "soren_template": _broadcast_template_probe(soren_template, now),
    }


# Corner/program state filenames under the docich production state_dir. These
# are the only files read by _collect_programs; announcement/script bodies are
# deliberately never surfaced (statuses, timestamps and counters only).
CORNER_STATE_FILES = {
    "corner_rotation": "corner_rotation.json",
    "game_switch": "game_switch.json",
    "weather_corner": "weather_corner.json",
    "tsuitate_corner": "tsuitate_corner.json",
    "yoso_corner": "yoso_corner.json",
    "doushi_corner": "doushi_corner.json",
    "mystery_corner": "mystery_corner.json",
    "lawsim_corner": "lawsim_corner.json",
    "retro_corner": "retro_corner.json",
    "paper_corner": "paper_corner.json",
    "paper_corner_manual": "paper_corner_manual.json",
    "nethack_corner": "nethack_corner.json",
    "nethack_corner_manual": "nethack_corner_manual.json",
    "soren91_corner": "soren91_corner.json",
    "soren91_corner_manual": "soren91_corner_manual.json",
    "retro_corner_manual": "retro_corner_manual.json",
    "new_corner": "new_corner.json",
}

NEW_CORNER_PREPARE_STATE_FILE = "new_corner_prepare.json"
NEW_CORNER_PREPARE_STAGES = frozenset({
    "config", "theme", "material", "draft", "record", "production", "validation", "storage",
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
})

def _prepare_safe_id(value):
    return (value if isinstance(value, str)
            and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) else None)


def _prepare_entry(data, now):
    """One fixed preflight outcome; never prompts, URLs, or model text."""
    if not isinstance(data, dict):
        data = {}
    recorded_at = _finite_number(data.get("recorded_at"))
    age_sec = None
    if recorded_at is not None and 0 < recorded_at <= now + 300:
        age_sec = max(0, min(30 * 86400, int(now - recorded_at)))
    generation = _bounded_int(data.get("generation"))
    return {
        "status": (data.get("status") if data.get("status") in NEW_CORNER_PREPARE_STATUSES
                   else "unknown"),
        "stage": (data.get("stage") if data.get("stage") in NEW_CORNER_PREPARE_STAGES
                  else "production"),
        "reason": (data.get("reason") if data.get("reason") in NEW_CORNER_PREPARE_REASONS
                   else None),
        "corner": _prepare_safe_id(data.get("corner")),
        "game": _prepare_safe_id(data.get("game")),
        "generation": generation if generation is not None and 0 < generation < 10**9 else None,
        "recorded_at": recorded_at,
        "age_sec": age_sec,
    }


# schema_version 2 stores one entry per game because the state file is shared
# by every new-corner program adapter. Bound the diagnostic envelope against a
# corrupt file, but keep enough room for the whole registered catalog and put
# non-ok outcomes first so a success cannot displace failure evidence.
NEW_CORNER_PREPARE_MAX_ENTRIES = 32


def _collect_new_corner_prepare(state_dir, now):
    """Fixed preflight outcome only; never prompts, URLs, or model text."""
    present, readable, data = _load_state_file(Path(state_dir) / NEW_CORNER_PREPARE_STATE_FILE)
    entry = {"present": present, "readable": readable}
    if not readable:
        return entry
    if data.get("schema_version") == 2 and isinstance(data.get("entries"), dict):
        rows = []
        for value in data["entries"].values():
            row = _prepare_entry(value, now)
            if row["game"] is not None:
                rows.append(row)
        rows.sort(key=lambda row: (
            row["status"] == "ok",
            -(row["recorded_at"] or 0),
            row["game"],
        ))
        entries = {}
        for row in rows[:NEW_CORNER_PREPARE_MAX_ENTRIES]:
            entries[row["game"]] = row
        entry["entries"] = entries
        return entry
    if data.get("schema_version") != 1:
        data = {}
    entry.update(_prepare_entry(data, now))
    return entry


# Fixed enum of the switch result a corner recorded in its own state file.
SWITCH_STATUSES = frozenset({"queued", "succeeded", "failed", "rolled_back"})

# Fixed docich.game_switch ERROR_* values. Keep in sync (a test compares them);
# corner_health.SWITCH_ERROR_CODES mirrors this set.
SWITCH_ERROR_CODES = frozenset({
    "busy", "queued", "request_conflict", "invalid_game", "already_active",
    "no_active_game", "invalid_rotation", "prepare_failed", "quiesce_failed",
    "round_boundary_unsupported", "start_failed", "readiness_timeout",
    "agent_start_failed", "rollback_failed", "state_corrupt",
    "recovery_required", "probe_failed", "timeout", "internal",
    "source_fence_lost",
})

# These are the remaining sources consulted by rotation's live and retired
# adapters. Do not derive filenames from state, catalog rows or request IDs.
ROTATION_CORNER_FILES = (
    "retro_corner", "retro_corner_manual", "paper_corner", "paper_corner_manual",
    "soren91_corner", "soren91_corner_manual", "nethack_corner", "nethack_corner_manual",
)
# geography-world manual reservations share the reviewed fixed new-corner owner
# file. Keep this separate from the legacy improvement evidence set above.
ROTATION_MANUAL_OWNER_FILES = (*ROTATION_CORNER_FILES, "new_corner")
ROTATION_MANUAL_CORNERS = (
    "gnurobots", "robots", "ninvaders", "nsnake", "bastet", "moon-buggy",
    "pacman4console", "twenty48", "minesweeper", "sokoban", "connect4",
    "astroterm", "chess-tui", "nethack", "hanjuku-hero", "soren91",
    "pokete", "wumpus", "awkaster", "astra",
    "text-game", "paper", "meriken", "geography-world",
)
# Automatic reservation ownership includes the weather manager. The separate
# manual-owner state_file contract stays intentionally narrower and is not
# inferred from catalog input.
ROTATION_PENDING_OWNER_FILES = (
    *ROTATION_CORNER_FILES, "weather_corner", "tsuitate_corner", "yoso_corner",
    "doushi_corner", "mystery_corner", "lawsim_corner", "new_corner",
)
ROTATION_IMPROVE_GAMES = (
    "gnurobots", "robots", "ninvaders", "nsnake", "bastet", "moon-buggy",
    "pacman4console", "twenty48", "minesweeper", "sokoban", "connect4",
    "astroterm", "chess-tui", "nethack", "hanjuku-hero", "soren91",
    "pokete", "wumpus", "awkaster", "astra",
)
ROTATION_STATUSES = frozenset({
    "idle", "waiting", "starting", "active", "restoring", "preparing",
    "recovery_required", "failed", "completed", "interrupted", "expired",
    "running", "promoted", "kept", "improved", "dry-run", "skipped", "ab-staged",
})
ROTATION_LAST_RESULT_STATUSES = frozenset({
    "completed", "interrupted", "expired", "unverified", "failed",
})
TRPG_RUN_OUTCOMES = frozenset({"completed", "failed", "timeout", "aborted"})
TRPG_VOTE_SOURCES = frozenset({"twitch-poll", "chat"})
TRPG_MAX_PARTICIPANTS = 100000

# Fixed end-of-corner improvement reason taxonomy. Keep in sync with
# docich.corner_improve; unknown values stay "unknown" instead of leaking
# free-text result reasons or exception bodies.
ROTATION_IMPROVE_REASON_CODES = frozenset({
    "state-read", "corner-window", "gate-disabled", "llm-call", "llm-rc",
    "llm-empty", "llm-format", "llm-keys", "llm-values", "llm-unexpected",
    "eval", "lane-busy", "policy-promoted", "policy-incomplete", "policy-faults",
    "policy-below-margin", "policy-not-significant", "policy-identical",
    "policy-invalid", "policy-kept", "policy-eval", "ab-pending",
    "ab-incomplete", "ab-adopted", "ab-rejected", "ab-stale", "ab-invalid",
    "ab-eval", "ab-state", "ab-baseline-changed", "unexpected",
})
# AiTextError.kind is normalized by docich.trading.ai_text before it enters
# PAPER state. Do not expose arbitrary rc suffixes or exception text here.
PAPER_IMPROVE_REASON_CODES = ROTATION_IMPROVE_REASON_CODES | frozenset({
    "gate-disabled", "invalid-timeout", "invocation-error", "empty-output",
    "timeout", "rate-limit", "queue-giveup", "gate-giveup", "provider-failed",
    "invalid-output", "unknown",
    "pending-exists", "baseline-changed", "candidate-invalid", "no-change",
})
PAPER_EXPERIMENT_STATUSES = frozenset({
    "active", "draining", "waiting-candidate", "blocked", "legacy",
})
PAPER_EXPERIMENT_REASON_CODES = frozenset({
    "invalid-active", "evaluation-unavailable", "control-invalid", "control-error",
    "early-stop", "sample-complete", "max-age", "initial-experiment", "loss-stop",
    "collecting", "pending-activated", "no-experiment",
})
PAPER_IMPROVE_REASON_CODES |= PAPER_EXPERIMENT_REASON_CODES
PAPER_EVALUATION_STATUSES = frozenset({"ok", "partial", "unavailable", "invalid"})
PAPER_EVALUATION_REASON_CODES = frozenset({
    "evaluated", "ledger_missing", "ledger_read_error", "ledger_invalid_row",
    "ledger_incomplete_basis", "evaluation_invalid_clock", "evaluation_invalid_capital",
})
ROTATION_IMPROVE_PHASES = frozenset({"state", "llm", "eval", "unknown"})

# Fixed latch taxonomy of `corner_rotation.json`'s `error_kind`. Keep in sync
# with docich.corner_rotation.ERROR_KINDS (regression-tested): the exception
# text is never persisted or published, only this category.
ROTATION_ERROR_KINDS = frozenset({
    "adapter-state",
    "adapter-timestamp",
    "catalog-mismatch",
    "execution-error",
    "execution-unverified",
    "invalid-state",
    "unexpected",
})
ROTATION_PENDING_PHASES = frozenset({"selected", "dispatched"})
ROTATION_NOTICE_SOURCES = frozenset({"auto", "manual"})
ROTATION_NOTICE_HOLDS = frozenset({"prediction", "prediction-pending"})
# Fixed exclusion vocabulary of `CornerRotationManager._eligible()`. An enabled
# manual-only corner is `manual-only`; a disabled or paused one is
# `disabled-or-paused`, so the map distinguishes "enabled for manual reservation"
# from "not enabled at all" without needing a reservation.
ROTATION_EXCLUDED_REASONS = frozenset({
    "disabled-or-paused", "manual-only", "adapter-unavailable",
    # A released owner on this corner's shared state file could not be retired
    # yet, so only that state file waits for the retry (#2354 review).
    "released-owner-unretired",
})
ROTATION_EXCLUDED_LIMIT = 32
# Fixed resolutions of the `failed_corners` ledger rows (#2187). `released`
# means the scheduler settled the failed corner and kept rotating; the other
# value means the shared slot could not be proven free, so the fail-closed
# latch stayed.
ROTATION_FAILED_CORNER_RESOLUTIONS = frozenset({"released", "released-unverified", "recovery-required"})
# Fixed reason codes of those rows, plus the bounded timer restore replay's
# own statuses (#2187). Keep in sync with docich.corner_rotation.
ROTATION_FAILED_CORNER_REASONS = frozenset({
    "failed-corner-slot-released",
    "execution-or-state-unverified",
    "base-game-unrestored",
    "restore-recovery-exhausted",
    "terminal-owner-absent",
    # Written by the fixed owner-only stale-owner release operation (#3682):
    # the release evidence had left every durable record and the operator
    # re-created it after re-proving the shared slot.
    "stale-owner-admin-released",
})
ROTATION_AUTO_RESTORE_STATUSES = frozenset({
    "succeeded", "queued", "failed", "noop", "interrupted", "completed", "unknown", "none",
})
# Fixed detail codes the bounded restore replay can leave in its durable
# record (#2479). Keep in sync with docich.corner_rotation.AUTO_RESTORE_DETAILS.
ROTATION_AUTO_RESTORE_DETAILS = frozenset({
    "not-a-restore-failure",
    "restore-failure-unproven",
    "restore-recovery-record-unproven",
    "restore-prepared-source-unproven",
    "restore-recovery-landing-unproven",
    "restore-replay-source-unproven",
    "restore-recovery-unproven",
    "already released by rotation",
    "bounded restore replay already terminal failed",
    "terminal restore already failed; not replayed",
    "terminal restore landing is not confirmed",
    "terminal restore proof refused",
    "terminal Hanjuku release was not confirmed",
    "canonical stateの照合待ちです",
    "canonicalと切替cleanupの完了を待っています",
    "restoreのlockまたは証跡照合待ちです",
    "同じrestore requestの受付待ちです",
    "同じrestore requestの完了を待っています",
    "restore再実行のreceiptとcleanupの照合待ちです",
    "restore再実行のlockまたは証跡照合待ちです",
    "restore終端とcleanupを確認してinterruptedとして確定しました",
    "期限切れ後もgame switchが処理中のため終端を待ちます",
})
# Fixed reasons a bounded restore replay was skipped without spending an
# attempt (#6029, PR #6032). Keep in sync with
# docich.corner_rotation.AUTO_RESTORE_SKIP_REASONS. The durable
# ``auto_restore_skip`` record carries the reason; a parked plane must not
# burn or reset the replay budget (#2479).
ROTATION_AUTO_RESTORE_SKIP_REASONS = frozenset({"plane_phase_parked"})
# Fixed per-corner outcomes of the released-owner settle (#2479). Keep in
# sync with docich.corner_rotation.RELEASED_SETTLE_OUTCOMES.
ROTATION_RELEASED_SETTLE_OUTCOMES = frozenset({
    "retired", "deferred", "unretirable",
})
ROTATION_AUTO_RESTORE_ATTEMPT_LIMIT = 3
# Bounded terminal-phase plane recovery replayed by the rotation timer
# (#4349).  Keep in sync with docich.corner_rotation.
ROTATION_AUTO_PLANE_RECOVERY_ATTEMPT_LIMIT = 3
ROTATION_AUTO_PLANE_RECOVERY_STATUSES = ROTATION_AUTO_RESTORE_STATUSES | frozenset({
    "busy", "rolled_back",
})
ROTATION_FAILED_CORNER_MAX = 8
# A corner whose own state file is already terminal while game-switch still
# holds its game as the canonical active owner is an operator action item,
# not an overlay rendering bug: the shared card correctly reports the corner
# as unavailable, and only diagnostics can say why the game stayed (#4226).
# The reason comes only from the fixed failed_corners vocabulary; an
# unexplained retention falls back to the fixed generic token.
CORNER_RETAINED_TERMINAL_STATUSES = frozenset({
    "idle", "completed", "interrupted", "expired", "failed",
})
CORNER_RETAINED_REASONS = ROTATION_FAILED_CORNER_REASONS | frozenset({
    "corner-terminal-game-retained",
})

WEATHER_CORNER_STATUSES = frozenset({
    "idle", "starting", "active", "restoring", "completed", "interrupted", "failed",
})
WEATHER_END_REASONS = frozenset({
    "forecast-unavailable-before-start", "forecast-expires-before-start",
    "forecast-fetch-failed-before-start", "operator-stopped-before-start",
    "operator-moved-after-start", "operator-moved-during-weather",
    "operator-moved-before-restore", "switch-terminal-before-corner-active",
    "manual", "forecast-expired", "duration", "audio-completed", "audio-unavailable",
})
WEATHER_RECEIPT_STATUSES = frozenset({
    "allocating", "accepted", "queued", "succeeded", "failed", "rolled_back",
})
WEATHER_RESULT_STATUSES = frozenset({"succeeded", "failed", "rolled_back"})
WEATHER_OPERATIONS = frozenset({"start", "switch", "stop"})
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
_WEATHER_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_WEATHER_GAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_WEATHER_RUNTIME_RE = re.compile(r"^g([1-9][0-9]{0,11})-([a-f0-9]{6,32})$")


def _weather_request_id(value):
    """Return only canonical lowercase UUIDs for fixed receipt lookups."""
    return value if isinstance(value, str) and _WEATHER_UUID_RE.fullmatch(value) else None


def _weather_selection_kind(request_id):
    """Rotation uses UUID5 for automatic picks and UUID4 for manual requests."""
    request_id = _weather_request_id(request_id)
    if request_id is None:
        return "unknown"
    return {"5": "automatic", "4": "manual"}.get(request_id[14], "unknown")


def _weather_game(value):
    return value if isinstance(value, str) and _WEATHER_GAME_RE.fullmatch(value) else None


def _weather_audio_delivery_reason(value):
    """Project one fixed audio stop/rejection vocabulary, never free text."""
    if not isinstance(value, str):
        return "unknown"
    if value in WEATHER_AUDIO_STOP_REASONS:
        return value
    prefix, separator, reason = value.partition(":")
    if separator and prefix == "rejected" and reason in WEATHER_AUDIO_REJECTED_REASONS:
        return value
    if separator and prefix == "interrupted" and reason in WEATHER_AUDIO_INTERRUPTED_REASONS:
        return value
    return "unknown"


def _weather_identity(value):
    """Validate the four-field runtime identity without returning it publicly."""
    if not isinstance(value, dict):
        return None
    game = _weather_game(value.get("game"))
    runtime_id = value.get("runtime_id")
    generation = value.get("generation")
    lease_id = _weather_request_id(value.get("lease_id"))
    match = _WEATHER_RUNTIME_RE.fullmatch(runtime_id) if isinstance(runtime_id, str) else None
    if (game is None or match is None or lease_id is None
            or type(generation) is not int or generation < 1
            or int(match.group(1)) != generation):
        return None
    return {
        "game": game,
        "runtime_id": runtime_id,
        "generation": generation,
        "lease_id": lease_id,
    }


def _weather_game_matches(value, expected):
    """Match nullable game fields without treating malformed non-null values as null."""
    return value is None if expected is None else _weather_game(value) == expected


def _weather_receipt_projection(state_dir, request_id, stage, state):
    """Project one owner-bound GameSwitch receipt from its validated fixed UUID path."""
    out = {
        "present": False, "readable": False, "status": "unknown",
        "operation": "unknown", "updated_at": None, "result_status": "unknown",
        "result_matches_owner": None, "runtime_matches_owner": None,
        "generation_matches_owner": None,
    }
    request_id = _weather_request_id(request_id)
    if request_id is None:
        return out
    present, readable, receipt = _rotation_evidence_file(
        state_dir, f"game-switch/requests/{request_id}.json"
    )
    out.update(present=present, readable=readable)
    if not readable:
        return out

    receipt_id = _weather_request_id(receipt.get("request_id"))
    receipt_status = _rotation_enum(receipt.get("status"), WEATHER_RECEIPT_STATUSES)
    operation = _rotation_enum(receipt.get("operation"), WEATHER_OPERATIONS)
    out.update(
        status=receipt_status,
        operation=operation,
        updated_at=_rotation_time(receipt.get("updated_at")),
    )
    if receipt_id != request_id:
        out["result_matches_owner"] = False
        out["runtime_matches_owner"] = False
        out["generation_matches_owner"] = False
        return out

    previous_game_raw = state.get("previous_game")
    previous_game = _weather_game(previous_game_raw)
    previous_game_valid = previous_game_raw is None or previous_game is not None
    expected_operation = ("start" if previous_game_raw is None else "switch") if stage == "start" else (
        "stop" if previous_game_raw is None else "switch"
    )
    expected_target = "weather-view" if stage == "start" else previous_game
    expected_from = previous_game if stage == "start" else "weather-view"
    expected_to = "weather-view" if stage == "start" else previous_game
    result = receipt.get("result")
    if not isinstance(result, dict):
        return out

    result_id = _weather_request_id(result.get("request_id"))
    result_status = _rotation_enum(result.get("status"), WEATHER_RESULT_STATUSES)
    out["result_status"] = result_status
    result_matches = (
        result_id == request_id
        and previous_game_valid
        and operation == expected_operation
        and _weather_game_matches(receipt.get("target"), expected_target)
        and result.get("operation") == expected_operation
        and _weather_game_matches(result.get("from_game"), expected_from)
        and _weather_game_matches(result.get("to_game"), expected_to)
    )
    out["result_matches_owner"] = bool(result_matches)

    result_runtime_raw = result.get("active_runtime")
    result_runtime = _weather_identity(result_runtime_raw)
    if stage == "start":
        expected_runtime = (
            _weather_identity(state.get("weather_runtime_identity"))
            or _weather_identity(state.get("starting_runtime_identity"))
        )
    else:
        expected_runtime = _weather_identity(state.get("restored_runtime_identity"))
    if expected_runtime is not None:
        out["runtime_matches_owner"] = result_runtime == expected_runtime
    elif stage == "restore" and state.get("previous_game") is None and "restored_runtime_identity" in state:
        out["runtime_matches_owner"] = result_runtime_raw is None
    expected_generation_identity = expected_runtime
    if stage == "restore" and state.get("previous_game") is None:
        expected_generation_identity = _weather_identity(state.get("weather_runtime_identity"))
    if expected_generation_identity is not None:
        receipt_generation = receipt.get("generation")
        result_generation = result.get("generation")
        out["generation_matches_owner"] = bool(
            type(receipt_generation) is int
            and type(result_generation) is int
            and receipt_generation == result_generation == expected_generation_identity["generation"]
        )
    return out


def _weather_corner_projection(state_dir, rotation, rotation_readable):
    """Read fixed weather owner state and prove only its reservation/receipt links."""
    present, readable, state = _rotation_evidence_file(
        state_dir, CORNER_STATE_FILES["weather_corner"]
    )
    out = {
        "present": present, "readable": readable, "status": "unknown",
        "rotation_request_matches_pending": None,
        "rotation_request_matches_last_result": None,
        "selection_kind": "unknown", "rotation_result_status": "unknown",
        "rotation_result_at": None, "requested_at": None, "started_at": None,
        "restore_requested_at": None, "completed_at": None, "end_reason": None,
        "previous_game": None, "starting_runtime_present": False,
        "weather_runtime_present": False, "restored_runtime_present": False,
        "start_request_matches_rotation": None,
        "start_receipt": {
            "present": False, "readable": False, "status": "unknown",
            "operation": "unknown", "updated_at": None, "result_status": "unknown",
            "result_matches_owner": None, "runtime_matches_owner": None,
            "generation_matches_owner": None,
        },
        "restore_receipt": {
            "present": False, "readable": False, "status": "unknown",
            "operation": "unknown", "updated_at": None, "result_status": "unknown",
            "result_matches_owner": None, "runtime_matches_owner": None,
            "generation_matches_owner": None,
        },
        "restored_runtime_matches_current": None,
        "audio_delivery_present": False,
        "audio_delivery_status": "unknown",
        "audio_delivery_reason": "unknown",
        "audio_next_index": None,
    }
    if not readable:
        return out

    status = _rotation_enum(state.get("status"), WEATHER_CORNER_STATUSES)
    owner_id = _weather_request_id(state.get("rotation_request_id"))
    start_id = _weather_request_id(state.get("start_request_id"))
    restore_id = _weather_request_id(state.get("restore_request_id"))
    rotation = rotation if rotation_readable and isinstance(rotation, dict) else None
    pending = rotation.get("pending") if rotation and isinstance(rotation.get("pending"), dict) else None
    last = rotation.get("last_result") if rotation and isinstance(rotation.get("last_result"), dict) else None

    pending_match = None
    if rotation is not None and owner_id is not None:
        pending_match = bool(
            pending is not None
            and pending.get("corner") == "weather"
            and _weather_request_id(pending.get("request_id")) == owner_id
        )
    last_match = None
    if rotation is not None and owner_id is not None:
        last_match = bool(
            last is not None
            and last.get("corner") == "weather"
            and _weather_request_id(last.get("request_id")) == owner_id
        )
    selection_kind = "unknown"
    if pending_match:
        source = pending.get("source")
        selection_kind = (
            "manual" if source == "manual" else
            _weather_selection_kind(owner_id) if source is None else "unknown"
        )
    elif last_match:
        selection_kind = _weather_selection_kind(owner_id)

    delivery = state.get("audio_delivery")
    audio_delivery_present = isinstance(delivery, dict)
    audio_delivery_status = (
        _rotation_enum(delivery.get("status"), WEATHER_AUDIO_DELIVERY_STATUSES)
        if audio_delivery_present else "unknown"
    )
    audio_delivery_reason = "unknown"
    if audio_delivery_present:
        audio_delivery_reason = _weather_audio_delivery_reason(delivery.get("reason"))
        if audio_delivery_reason == "unknown":
            audio_delivery_reason = _weather_audio_delivery_reason(delivery.get("stop_reason"))
    audio_next_index = delivery.get("next_index") if audio_delivery_present else None
    if type(audio_next_index) is not int or not 0 <= audio_next_index <= 13:
        audio_next_index = None

    rotation_result_status = "unknown"
    rotation_result_at = None
    if last_match:
        rotation_result_status = _rotation_enum(
            last.get("status"), {"completed", "failed", "queued", "waiting", "already-running"}
        )
        rotation_result_at = _rotation_time(last.get("at"))

    out.update(
        status=status,
        rotation_request_matches_pending=pending_match,
        rotation_request_matches_last_result=last_match,
        selection_kind=selection_kind,
        rotation_result_status=rotation_result_status,
        rotation_result_at=rotation_result_at,
        requested_at=_rotation_time(state.get("requested_at")),
        started_at=_rotation_time(state.get("started_at")),
        restore_requested_at=_rotation_time(state.get("restore_requested_at")),
        completed_at=_rotation_time(state.get("completed_at")),
        end_reason=(
            state.get("end_reason")
            if isinstance(state.get("end_reason"), str)
            and state.get("end_reason") in WEATHER_END_REASONS else None
        ),
        previous_game=_weather_game(state.get("previous_game")),
        starting_runtime_present=_weather_identity(state.get("starting_runtime_identity")) is not None,
        weather_runtime_present=_weather_identity(state.get("weather_runtime_identity")) is not None,
        restored_runtime_present=(
            _weather_identity(state.get("restored_runtime_identity")) is not None
            or (state.get("previous_game") is None and "restored_runtime_identity" in state
                and state.get("restored_runtime_identity") is None)
        ),
        audio_delivery_present=audio_delivery_present,
        audio_delivery_status=audio_delivery_status,
        audio_delivery_reason=audio_delivery_reason,
        audio_next_index=audio_next_index,
        start_request_matches_rotation=(
            start_id == owner_id if start_id is not None and owner_id is not None else None
        ),
    )
    if start_id is not None and start_id == owner_id:
        out["start_receipt"] = _weather_receipt_projection(
            state_dir, start_id, "start", state
        )
    elif start_id is not None:
        out["start_receipt"]["result_matches_owner"] = False
        out["start_receipt"]["runtime_matches_owner"] = False
    restore_is_owned = (
        restore_id is not None
        and (
            (status == "restoring"
             and _weather_request_id(state.get("switch_request_id")) == restore_id)
            or (status in {"completed", "interrupted", "failed"}
                and (state.get("switch_request_id") is None
                     or _weather_request_id(state.get("switch_request_id")) == restore_id))
        )
    )
    if restore_is_owned:
        out["restore_receipt"] = _weather_receipt_projection(
            state_dir, restore_id, "restore", state
        )
    _, current_readable, canonical = _rotation_evidence_file(
        state_dir, CORNER_STATE_FILES["game_switch"]
    )
    current_active = canonical.get("active") if current_readable else None
    current_identity = _weather_identity(current_active)
    restored_identity = _weather_identity(state.get("restored_runtime_identity"))
    if current_readable and status == "completed":
        if state.get("previous_game") is None:
            out["restored_runtime_matches_current"] = (
                canonical.get("phase") == "idle" and current_active is None
            )
        elif restored_identity is not None:
            out["restored_runtime_matches_current"] = current_identity == restored_identity
        else:
            out["restored_runtime_matches_current"] = False
    return out


def _rotation_evidence_file(state_dir, relative):
    """Bounded fixed-path read; do not follow links to unrelated runtime data."""
    path = state_dir / relative
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        return True, False, None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                return True, False, None
            raw = handle.read(65537)
            if len(raw) > 65536:
                return True, False, None
            data = json.loads(raw)
            return True, isinstance(data, dict), data if isinstance(data, dict) else None
    except FileNotFoundError:
        return False, False, None
    except (OSError, ValueError):
        return True, False, None


def _rotation_enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def _rotation_time(value):
    from docich.corner_rotation import timestamp, RotationError
    try:
        return timestamp(value)
    except (RotationError, ValueError, OverflowError, OSError):
        return None


def _rotation_lock_state(path):
    """Probe only an existing lock, retaining no lock and creating no files."""
    try:
        if any(parent.is_symlink() for parent in (path, *path.parents)):
            return "unknown"
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return "unknown"
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "held"
            fcntl.flock(handle, fcntl.LOCK_UN)
            return "free"
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unknown"


def _collect_rotation_evidence(state_dir):
    """Evidence for an overdue wait, not permission to recover or dispatch.

    Worker health does not cover per-game post-corner improvement jobs.
    Preserve missing/failed/stale evidence so an operator can distinguish
    those waits from a raw failed PAPER record or a retired corner owner.
    """
    result = {"corners": {}, "improvements": {}}
    for name in ROTATION_CORNER_FILES:
        present, readable, raw = _rotation_evidence_file(state_dir, name + ".json")
        entry = {"present": present, "readable": readable}
        if readable:
            job = raw.get("improve_job")
            entry.update(
                status=_rotation_enum(raw.get("status"), ROTATION_STATUSES),
                completed_at=_rotation_time(raw.get("completed_at")),
                game=_rotation_enum(raw.get("game"), ROTATION_IMPROVE_GAMES),
                previous_game=_rotation_enum(raw.get("previous_game"), (*ROTATION_IMPROVE_GAMES, "sorengame")),
                improve_spawned=job.get("spawned") if isinstance(job, dict)
                and type(job.get("spawned")) is bool else None,
                recovery_required=raw.get("recovery_required")
                if type(raw.get("recovery_required")) is bool else None,
            )
        result["corners"][name] = entry
    for game in (*ROTATION_IMPROVE_GAMES, "paper"):
        relative = ("trading/paper_improve_status.json" if game == "paper"
                    else f"corner_improve_{game}.json")
        lock_name = "paper-improve.lock" if game == "paper" else f"corner-improve-{game}.lock"
        present, readable, raw = _rotation_evidence_file(state_dir, relative)
        entry = {"present": present, "readable": readable,
                 "lock": _rotation_lock_state(state_dir / "locks" / lock_name)}
        if readable:
            entry.update(
                status=_rotation_enum(raw.get("status"), ROTATION_STATUSES),
                started_at=_rotation_time(raw.get("started_at")),
                completed_at=_rotation_time(raw.get("completed_at")),
                reason_code=_rotation_enum(raw.get("reason_code"), ROTATION_IMPROVE_REASON_CODES),
                phase=_rotation_enum(raw.get("phase"), ROTATION_IMPROVE_PHASES),
            )
        result["improvements"][game] = entry
    present, readable, raw = _rotation_evidence_file(state_dir, "moon_buggy_ab.json")
    ab = {"present": present, "readable": readable}
    if readable:
        status = raw.get("status")
        ab["status"] = _rotation_enum(
            status, {"staged", "running", "completed", "promoted", "kept"}
        )
        results = raw.get("results")
        ab["matches"] = len(results) if isinstance(results, list) and len(results) <= 4 else None
        ab["target_matches"] = 4
        winner = raw.get("winner")
        ab["winner"] = winner if isinstance(winner, str) and winner in {"A", "B"} else None
        means = raw.get("means")
        if isinstance(means, dict):
            for arm, key in (("A", "baseline_mean"), ("B", "candidate_mean")):
                value = means.get(arm)
                try:
                    number = float(value) if type(value) in (int, float) else None
                except (OverflowError, ValueError):
                    number = None
                ab[key] = number if number is not None and math.isfinite(number) else None
    result["moon_buggy_ab"] = ab
    return result


# Canonical and legacy user-unit names for the common corner rotation timer.
# The legacy name becomes a relative alias of the canonical unit after the
# reviewed migration; diagnostics reports the governing unit name and whether
# the legacy name currently is that alias.
CANONICAL_ROTATION_TIMER = "docich-corner-rotation.timer"
LEGACY_ROTATION_TIMER = "docich-retro-corner.timer"
# Hand-installed system-scope legacy rotation owner. The canonical user timer
# and this unit take the same corner-rotation lock, so at most one can own the
# rolling rotation. Diagnostics reports both without paths or unit bodies.
SYSTEM_LEGACY_ROTATION_SERVICE = "docich-soren91-corner.service"
SYSTEM_LEGACY_ROTATION_TIMER = "docich-soren91-corner.timer"


def _rotation_timer_selection(unit_dir=None):
    """Return (unit, legacy_alias) without executing anything.

    ``legacy_alias`` is True only when the legacy unit is a symlink resolving
    to the canonical name, False for a regular/missing legacy unit, and None
    when the unit directory cannot be inspected. Before migration the legacy
    name governs the timer; after migration the canonical name does.
    """
    directory = (
        Path(unit_dir)
        if unit_dir is not None
        else PROD_ROOT.parent / ".config" / "systemd" / "user"
    )
    legacy = directory / LEGACY_ROTATION_TIMER
    canonical = directory / CANONICAL_ROTATION_TIMER
    try:
        legacy_is_link = legacy.is_symlink()
        canonical_regular = canonical.is_file() and not canonical.is_symlink()
    except OSError:
        return LEGACY_ROTATION_TIMER, None
    if legacy_is_link:
        try:
            alias_ok = os.readlink(legacy) == CANONICAL_ROTATION_TIMER
        except OSError:
            return LEGACY_ROTATION_TIMER, None
        unit = CANONICAL_ROTATION_TIMER if (alias_ok or canonical_regular) else LEGACY_ROTATION_TIMER
        return unit, alias_ok
    if canonical_regular:
        return CANONICAL_ROTATION_TIMER, False
    return LEGACY_ROTATION_TIMER, False


def _program_state_dir():
    """Return the docich state_dir that holds corner state (read-only).

    Derives it from the same fixed config the corner systemd units use
    (`config/docich.soren-live.toml`), constrained to the production checkout;
    falls back to the known production directory name. Arbitrary paths from
    config or arguments are never followed.
    """
    try:
        import tomllib

        raw = _read_text_capped(PROD_ROOT / "config" / "docich.soren-live.toml", _PROD_CONFIG_TOML_MAX_CHARS) or ""
        rel = tomllib.loads(raw).get("paths", {}).get("state_dir")
        if isinstance(rel, str) and rel:
            candidate = (PROD_ROOT / rel).resolve()
            root = PROD_ROOT.resolve()
            if candidate == root or str(candidate).startswith(str(root) + os.sep):
                return candidate
    except (OSError, ValueError, ImportError):
        pass
    return PROD_ROOT / "run-soren-live"


def _load_state_file(path, *, limit=65536):
    """Return (present, readable, data) for a fixed corner state file."""
    try:
        if not path.is_file():
            return False, False, None
    except OSError:
        return False, False, None
    raw = _read_text_capped(path, limit)
    if raw is None or not raw.strip():
        return True, False, None
    try:
        data = json.loads(raw)
    except ValueError:
        return True, False, None
    if not isinstance(data, dict):
        return True, False, None
    return True, True, data


def _bounded_str(value, limit):
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    return _redact_text(value, limit)


def _bounded_int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _bounded_time(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _redact_text(value, 40)
    return None


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except (OverflowError, ValueError, TypeError):
        return None


def _file_age_sec(path, now):
    try:
        return int(now - path.stat().st_mtime)
    except OSError:
        return -1


AUDIO_QUEUE_DEFAULT = "tmp/.comment_queue"
AUDIO_ITEM_PREFIX = "comment_"
AUDIO_QUEUED_SUFFIX = ".txt"
AUDIO_PLAYING_SUFFIX = ".playing"


def _comment_queue_dir(soren):
    """The queue the audio worker consumes, as far as diagnostics may resolve it.

    ``COMMENT_QUEUE_DIR`` from the collector's own environment wins; otherwise
    the shell default ``tmp/.comment_queue`` below the Soren root. The Soren
    ``.env`` is deliberately not read here: it holds secrets, and production
    uses the default.
    """
    raw = os.environ.get("COMMENT_QUEUE_DIR", "")
    path = Path(raw) if raw else Path(AUDIO_QUEUE_DEFAULT)
    return path if path.is_absolute() else soren / path


def _collect_audio_queue(soren, now):
    """Backlog of the shared comment/audio queue the corners gate on.

    Only counts, fixed enums and ages are surfaced; item names, texts, the
    queue's own logs and the Soren ``.env`` are never read. A missing or
    unreadable queue is "quiet" because the corner boundary does not block on
    it.
    """
    directory = _comment_queue_dir(Path(soren))
    queued = playing = 0
    readable = True
    oldest_age = -1
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                if not name.startswith(AUDIO_ITEM_PREFIX):
                    continue
                try:
                    if not entry.is_file():
                        continue
                except OSError:
                    continue
                if name.endswith(AUDIO_QUEUED_SUFFIX):
                    queued += 1
                elif name.endswith(AUDIO_PLAYING_SUFFIX):
                    playing += 1
                else:
                    continue
                age = _file_age_sec(Path(entry.path), now)
                if age >= 0 and (oldest_age < 0 or age > oldest_age):
                    oldest_age = age
    except FileNotFoundError:
        pass  # No queue yet: nothing is queued, and that is not an error.
    except OSError:
        readable = False
    if not readable:
        reason = "unreadable"
    elif queued and playing:
        reason = "queued+playing"
    elif queued:
        reason = "queued"
    elif playing:
        reason = "playing"
    else:
        reason = "quiet"
    return {
        "present": directory.is_dir(),
        "readable": readable,
        "queued": queued,
        "playing": playing,
        "oldest_age_sec": oldest_age,
        "quiet": reason in ("quiet", "unreadable"),
        "reason": reason,
    }


def _collect_prediction_round(root, now, boundary_completed):
    """Progress of the Soren prediction round that holds the corner boundary.

    A contested prediction runs for the advertised 48 games, which can take
    hours, while the boundary file only carries ``completed_at``. Without the
    round's own counters an operator cannot tell "still counting" from
    "completed but the settlement never reached the boundary", and a corner
    that waits at the boundary looks stuck. Only fixed counters, enums and
    ages are emitted; the prediction id and outcome ids stay private.
    """
    path = root / "current_prediction.json"
    present, readable, data = _load_state_file(path)
    if not present:
        # No prediction round is running: emit no subsection at all so the
        # envelope is byte-identical to the pre-#4719 shape and cannot push
        # another section over the diagnostics budget.
        return None
    retry_present, retry_readable, retry = _load_state_file(
        root / "prediction_retry" / "resolve.json"
    )
    retry_next = _finite_number(retry.get("next_retry_at")) if retry_readable else None
    http_code = retry.get("http_code") if retry_readable else None
    fence = root / "regression_check_in_progress"
    entry = {
        "present": present,
        "readable": readable,
        "round_version": None,
        "games_completed": None,
        "max_games": None,
        "remaining_games": None,
        "target_first_game": None,
        "last_game_num": None,
        "created_age_sec": -1,
        "progress_age_sec": _file_age_sec(path, now),
        "fence_present": fence.is_file(),
        "fence_age_sec": _file_age_sec(fence, now),
        "retry": {
            "present": retry_present,
            "readable": retry_readable,
            "attempt": _bounded_int(retry.get("attempt")) if retry_readable else None,
            "next_retry_at": int(retry_next) if retry_next is not None else None,
            "retry_active": (retry_next is not None and retry_next > now),
            "http_code": (str(http_code)[:16] if http_code is not None else None),
        },
        "complete": None,
        "settlement_pending": None,
        "settlement_pending_sec": None,
    }
    if not readable:
        return entry

    def _counter(key, limit=1_000_000):
        value = _bounded_int(data.get(key))
        return value if value is not None and 0 <= value <= limit else None

    version = _counter("round_version", 99)
    completed = _counter("games_completed")
    maximum = _counter("max_games")
    entry.update(
        round_version=version,
        games_completed=completed,
        max_games=maximum,
        remaining_games=(max(0, maximum - completed)
                         if completed is not None and maximum is not None else None),
        target_first_game=_counter("target_first_game"),
        last_game_num=_counter("last_game_num"),
        created_age_sec=_bounded_age(data.get("created_at"), now),
    )
    if completed is not None and maximum is not None and maximum > 0 and completed >= maximum:
        entry["complete"] = True
        try:
            wrote_at = path.stat().st_mtime
        except OSError:
            wrote_at = None
        if wrote_at is not None:
            pending = boundary_completed is None or boundary_completed < wrote_at
            entry["settlement_pending"] = bool(pending)
            if pending:
                entry["settlement_pending_sec"] = max(0, int(now - wrote_at))
    elif completed is not None and maximum is not None:
        entry["complete"] = False
    return entry


def _collect_boundary(root, now):
    """Freshness of the confirmed cycle boundaries the corners gate on.

    The boundary is published in the Soren state dir (see
    strategy/ab_gate.sh, strategy/improve.sh, twitch_predictions.sh). The
    completion timestamp and its age are surfaced, plus the prediction round's
    own progress so a long contest can be told apart from a stalled settlement.
    """
    result = {}
    for kind in ("improvement", "prediction"):
        present, readable, data = _load_state_file(root / f"corner_boundary_{kind}.json")
        completed = _finite_number(data.get("completed_at")) if readable else None
        result[kind] = {
            "present": present,
            "readable": readable,
            "completed_at": completed,
            "age_sec": int(now - completed) if completed is not None else -1,
        }
    round_state = _collect_prediction_round(
        root, now, result["prediction"]["completed_at"]
    )
    if round_state is not None:
        result["prediction"]["round"] = round_state
    # root is <soren>/tmp/state, so the Soren root is two levels up.
    result["audio"] = _collect_audio_queue(root.parent.parent, now)
    return result


def _collect_ab(soren, now):
    """Sanitized interleaved A/B presence, progress and freshness.

    A/B state gates the improvement boundary, so a stalled A/B directly
    delays the PAPER/retro corner. Only counts, enums and mtimes are exposed;
    hashes, env strings and strategy bodies are not.
    """
    state_dir = soren / "tmp" / "state"
    present, readable, data = _load_state_file(state_dir / "ab_state.json")
    candidate_dir = state_dir / "ab_candidate"
    entry = {
        "state_present": present,
        "pattern": _bounded_str(data.get("pattern"), 16) if readable else None,
        "started_at": _bounded_str(data.get("started_at"), 32) if readable else None,
        "state_age_sec": _file_age_sec(state_dir / "ab_state.json", now),
        "games_recorded": _bounded_int(data.get("games_recorded")) if readable else None,
        "game_num_start": _bounded_int(data.get("game_num_start")) if readable else None,
        "games_lines": 0,
        "games_tainted": 0,
        "games_age_sec": _file_age_sec(state_dir / "ab_games.jsonl", now),
        "last_arm": None,
        "candidate_pending": (
            (candidate_dir / "meta.json").is_file()
            and (candidate_dir / "strategy.py").is_file()
        ),
    }
    lines = tainted = 0
    last_arm = None
    for line in _iter_jsonl([state_dir / "ab_games.jsonl"], MAX_JSONL_SCAN_LINES, MAX_JSONL_SCAN_BYTES):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        lines += 1
        if row.get("tainted") is True:
            tainted += 1
        if isinstance(row.get("arm"), str):
            last_arm = row["arm"]
    entry["games_lines"] = lines
    entry["games_tainted"] = tainted
    entry["last_arm"] = _bounded_str(last_arm, 8)
    return entry


# Fixed game set whose match-end records back the broadcast score-stats panel.
# Paths are always derived from this tuple, never from state input (#2392).
RETRO_SCORELOG_GAMES = (
    "gnurobots", "robots", "ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console",
    "twenty48", "minesweeper", "sokoban", "connect4",
    "astroterm", "chess-tui", "pokete", "wumpus", "awkaster", "astra",
)
RETRO_SCORELOG_TAIL_BYTES = 64 * 1024
# Safety cap for pathological (very short) lines; the byte bound is the real
# window.  A real match record is ~70-90 bytes, so production logs stay well
# inside both and are scanned in full (`truncated=false`).
RETRO_SCORELOG_MAX_LINES = 2000
RETRO_SCORELOG_LAST = 5
# Producers today: the CLI wrappers, the resolver brain and the corner-recorded
# live scores. Anything else is counted as "other" instead of echoed.
RETRO_SCORELOG_SOURCES = ("agent", "live", "wrapper")
RETRO_SCORELOG_MAX_SCORE = 10**9


def _collect_retro_scores(state_dir, now):
    """Bounded, sanitized tail of each game's match-end scorelog (#2392).

    A CLI wrapper appends one record per finished match.  The regression this
    evidence exists for is a wrapper that keeps treating a lingering game-over
    pane as "in play" and therefore appends the same confirmed score every
    poll, so the projection has to answer "how many records, and how long is
    the longest run of one repeated score" without exposing the raw log.

    Only the fixed game names are read, only the file tail is scanned, and
    only bounded integers, the enumerated producers and the duplicate-run
    length are emitted.  Other record fields (clip ids, hashes, paths, free
    text) are never projected.

    ``records`` and ``max_same_score_run`` are window-scoped.  While
    ``truncated=false`` the whole log was scanned, so the ``records`` delta
    across a corner run is the exact number of appended records; with
    ``truncated=true`` the count only lower-bounds the log, and acceptance
    reads ``last`` and ``max_same_score_run`` (the repeated-poll signature)
    instead.  ``last`` is oldest-first.
    """
    scores_dir = Path(state_dir) / "scores"
    result = {
        "present": False,
        "game_count": len(RETRO_SCORELOG_GAMES),
        "games": {},
    }
    for game in RETRO_SCORELOG_GAMES:
        entry = {
            "present": False,
            "readable": False,
            "records": 0,
            "invalid": 0,
            "truncated": False,
            "sources": {name: 0 for name in (*RETRO_SCORELOG_SOURCES, "other")},
            "max_same_score_run": 0,
            "last": [],
            "age_sec": -1,
        }
        missing_entry = {"present": False, "readable": False}
        path = scores_dir / f"{game}.jsonl"
        try:
            if path.is_symlink() or not path.is_file():
                result["games"][game] = dict(missing_entry)
                continue
            st = path.stat()
        except OSError:
            result["games"][game] = dict(missing_entry)
            continue
        entry["present"] = True
        result["present"] = True
        entry["age_sec"] = _file_age_sec(path, now)
        tail = st.st_size > RETRO_SCORELOG_TAIL_BYTES
        try:
            with open(path, "rb") as handle:
                if tail:
                    handle.seek(st.st_size - RETRO_SCORELOG_TAIL_BYTES)
                raw = handle.read(RETRO_SCORELOG_TAIL_BYTES)
        except OSError:
            result["games"][game] = entry
            continue
        entry["readable"] = True
        entry["truncated"] = tail
        lines = raw.split(b"\n")
        if tail:
            lines = lines[1:]  # drop the partial line the seek landed inside
        lines = [line for line in lines if line.strip()]
        if len(lines) > RETRO_SCORELOG_MAX_LINES:
            lines = lines[-RETRO_SCORELOG_MAX_LINES:]
            entry["truncated"] = True
        scores = []
        last = []
        for line in lines:
            try:
                row = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                row = None
            if not isinstance(row, dict):
                entry["invalid"] += 1
                continue
            score = row.get("score")
            if type(score) is not int or not 0 <= score <= RETRO_SCORELOG_MAX_SCORE:
                entry["invalid"] += 1
                continue
            producer = row.get("source")
            name = producer if producer in RETRO_SCORELOG_SOURCES else "other"
            entry["sources"][name] += 1
            entry["records"] += 1
            scores.append(score)
            last.append({
                "ts": _bounded_time(row.get("ts")),
                "score": score,
                "source": name,
            })
        run = 0
        previous = None
        for score in scores:
            run = run + 1 if score == previous else 1
            previous = score
            if run > entry["max_same_score_run"]:
                entry["max_same_score_run"] = run
        entry["last"] = last[-RETRO_SCORELOG_LAST:]
        result["games"][game] = entry
    return result


_HOTLOAD_STATES = frozenset({"consistent", "mixed", "partial", "unestablished"})
_HOTLOAD_ROLES = ("agent", "corner")
_HOTLOAD_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


def _hotload_digest(value):
    return value if isinstance(value, str) and _HOTLOAD_DIGEST.fullmatch(value) else None


def _project_hotload(value):
    """Hanjuku hot-load generation agreement (#1469): state, roles, digests.

    ``state=partial``/``mixed`` means the agent and the corner disagree (or one
    side's durable evidence never landed), and ``grace_exceeded=true`` means the
    bounded hold expired and the stall teardown was taken anyway.  Both are
    otherwise only visible in ``hanjuku_events.jsonl`` and the corner state, so
    the read-only diagnostics carry them explicitly.
    """
    if not isinstance(value, dict):
        return None
    state = value.get("state")
    published = value.get("published")
    return {
        "state": state if state in _HOTLOAD_STATES else None,
        "published": ([role for role in _HOTLOAD_ROLES if role in published]
                      if isinstance(published, list) else []),
        "agent": _hotload_digest(value.get("agent")),
        "corner": _hotload_digest(value.get("corner")),
        "deployed": _hotload_digest(value.get("deployed")),
        "grace_exceeded": (
            value.get("grace_exceeded") if isinstance(value.get("grace_exceeded"), bool) else None
        ),
    }


def _project_corner_state(data):
    reports = data.get("reports")
    announcements = None
    if isinstance(reports, dict):
        announcements = {
            "total": len(reports),
            "overlay": sum(
                1 for item in reports.values()
                if isinstance(item, dict) and item.get("overlay") is True
            ),
            "speech": sum(
                1 for item in reports.values()
                if isinstance(item, dict) and item.get("speech") is True
            ),
        }
    improve = data.get("improve_job") if isinstance(data.get("improve_job"), dict) else None
    improve_job = None
    if improve is not None:
        improve_job = {
            "spawned": improve.get("spawned") if isinstance(improve.get("spawned"), bool) else None,
            "date": _bounded_str(improve.get("date"), 16),
            "error": _bounded_str(improve.get("error"), 160),
        }
    error_code = data.get("last_error_code")
    legacy_recovery_error = (
        isinstance(data.get("last_error"), str)
        and "canonical stateの復旧が必要です" in data.get("last_error", "")
    )
    recovery_required = (
        data.get("status") == "failed"
        and (error_code == "recovery_required" or legacy_recovery_error)
    )
    finish_reason = data.get("finish_reason")
    start_failure_code = data.get("start_failure_code")
    unchanged_seconds = _finite_number(data.get("screen_unchanged_seconds"))
    screen_readable = data.get("screen_readable")
    return {
        "status": _bounded_str(data.get("status"), 32),
        # Persisted producer reasons only; never infer a boundary from timing.
        "finish_reason": (finish_reason if isinstance(finish_reason, str)
                          and finish_reason in {"terminal", "stalled", "recover", "force_recover"}
                          else None),
        "date": _bounded_str(data.get("date"), 16),
        "game": _bounded_str(data.get("game"), 64),
        "previous_game": _bounded_str(data.get("previous_game"), 64),
        "requested_at": _bounded_time(data.get("requested_at")),
        "started_at": _bounded_time(data.get("started_at")),
        "ends_at": _bounded_time(data.get("ends_at")),
        "completed_at": _bounded_time(data.get("completed_at")),
        "target_matches": (
            data["target_matches"] if type(data.get("target_matches")) is int
            and 1 <= data["target_matches"] <= 100 else None
        ),
        "last_error": _bounded_str(data.get("last_error"), 200),
        "last_error_code": (
            "recovery_required" if error_code == "recovery_required" else None
        ),
        "recovery_required": recovery_required,
        "start_failure_code": (
            start_failure_code if isinstance(start_failure_code, str)
            and start_failure_code in SWITCH_ERROR_CODES else None
        ),
        "announcements": announcements,
        "improve_job": improve_job,
        "end_reason": (data.get("end_reason") if data.get("end_reason")
                       in {"game_over", "screen_stalled", "input_stalled", "manual_saved_stop",
                           "manual_forced_stop",
                           "switch-terminal-before-corner-active", "game-completed", "game_clear",
                           "queue-timeout", "beta-stopped", "manual", "match-timeout",
                           "operator-moved-during-tsuitate",
                           "operator-moved-during-yosou",
                           "operator-moved-during-doushi",
                           "operator-moved-during-mystery",
                           "operator-moved-during-lawsim",
                           "operator-moved-during-new-corner",
                           "released-failure-before-retry",
                           "case-completed", "case-error",
                           "duration",
                           "audio-complete", "audio-completed",
                           "operator-moved-after-start",
                           "operator-moved-before-restore",
                           "operator-stopped-before-start",
                           # #3174: the admission gate expires a hanjuku start
                           # whose remaining budget cannot cover drain+probe;
                           # without this entry the refusal would project as
                           # null and be indistinguishable from an
                           # unregistered reason.
                           "start-budget-insufficient",
                           # #3174 follow-up: the queued-start expiry writes
                           # this reason when the slot deadline itself has
                           # elapsed; it predates the admission gate but was
                           # never allowlisted and would project as null.
                           "start-deadline-expired",
                           # #2479: a released owner that finished its run
                           # before the restore switch failed is retired
                           # with this reason; without it the settled state
                           # would project as null like an unknown reason.
                           "released-failure-after-corner-finished"} else None),
        "game_result": _project_game_result(data.get("beta_result")),
        "bot_phase": (data.get("bot_phase") if data.get("bot_phase") in {
            "transition", "name", "dialogue", "shop", "field", "field_menu",
            "battle_intro", "battle", "title_or_intro", "title", "month_menu", "concert", "event"} else None),
        "bot_actions_sent": _bounded_int(data.get("bot_actions_sent")),
        "battles_started": _bounded_int(data.get("battles_started")),
        "battles_finished": _bounded_int(data.get("battles_finished")),
        "screen_unchanged_seconds": (unchanged_seconds if unchanged_seconds is not None
                                     and unchanged_seconds >= 0 else None),
        "screen_readable": screen_readable if type(screen_readable) is bool else None,
        "bot_version": (data.get("bot_version") if data.get("bot_version") in {
            "hanjuku-script-v1", "hanjuku-chart-v2",
            "hanjuku-chart-v224-overwhelming-melee-egg-save",
            "hanjuku-chart-v225-merchant-bargains",
            "hanjuku-chart-v226-general-egg-recheck",
            "hanjuku-chart-v227-healthy-egg-margin",
            "hanjuku-chart-v228-bijin-request-decline",
            "hanjuku-chart-v229-bijin-hold-release",
            "hanjuku-chart-v232-low-army-refill-first",
            "hanjuku-chart-v233-boss-card-proven-absent",
            "hanjuku-chart-v234-refill-outcome",
            "hanjuku-chart-v235-boss-card-rebuy",
            "hanjuku-chart-v236-readable-prose-boundary",
            "hanjuku-chart-v237-clash-gauge-dropper-carry",
            "hanjuku-chart-v238-native-map-registration",
            "hanjuku-chart-v239-map-bootstrap-source-guard",
            "hanjuku-chart-v240-map-identity-hold",
            "hanjuku-chart-v241-deploy-endpoint-guard",
            "hanjuku-chart-v238-queen-command-window",
            "hanjuku-chart-v239-concert-picker-escape",
            "hanjuku-chart-v241-sortie-confirm-cancel",
            "hanjuku-chart-v244-payroll-roster-weakest",
            "hanjuku-chart-v245-hero-repair-reservation",
            "hanjuku-chart-v247-house-cancel-diagnostics",
            "hanjuku-chart-v248-bijin-house-policy",
            "hanjuku-chart-v249-shared-egg-plan",
            "hanjuku-chart-v250-low-hp-melee-advantage",
            "hanjuku-chart-v251-shared-egg-plan",
            "hanjuku-chart-v252-current-roster-recruit",
            "hanjuku-chart-v253-bijin-monthly-owner",
            "hanjuku-chart-v254-bijin-stall-bound",
            "hanjuku-chart-v255-native-map-registration",
            "hanjuku-chart-v256-approx-source-map",
            "hanjuku-chart-v257-approx-fallback",
            "hanjuku-chart-v258-approx-default",
            "hanjuku-chart-v259-known-reanchor",
            "hanjuku-chart-v260-reanchor-restart",
            "hanjuku-chart-v261-single-roof-reanchor",
            "hanjuku-chart-v262-status-label-edges",
            "hanjuku-chart-v263-probe-release-text",
            "hanjuku-chart-v264-house-needs-chapter",
            "hanjuku-chart-v265-resume-inherit-chapter",
            "hanjuku-chart-v266-interim-before-search",
            "hanjuku-chart-v267-chapter3-measured",
            "hanjuku-chart-v268-all-chapter-castles",
            "hanjuku-chart-v269-field-text-by-text",
            "hanjuku-chart-v270-battle-menu-open-wait",
            "hanjuku-chart-v271-y-jump-unreadable-bounded",
            "hanjuku-chart-v272-y-jump-stationary-bounded",
            "hanjuku-chart-v273-defense-break-execution",
            "hanjuku-chart-v275-battle-opening-dialogue",
            "hanjuku-chart-v276-chapter-three-relays",
            "hanjuku-chart-v277-nav-motion-continuity",
            "hanjuku-chart-v278-chapter-three-boss-cell",
            "hanjuku-chart-v279-jump-foreground-retry",
            "hanjuku-chart-v280-approx-fallback-source-chapters",
            "hanjuku-chart-v281-probe-empty-relay",
            "hanjuku-chart-v282-world-map-sea-cursor",
            "hanjuku-chart-v283-ring-edge-align-half",
            "hanjuku-chart-v284-long-march-bind",
            "hanjuku-chart-v285-egg-drop-substitute",
            "hanjuku-chart-v286-recall-yields-month-scene",
            "hanjuku-chart-v287-retry-owned-target",
            "hanjuku-chart-v288-boss-jump-fresh-attempt",
            "hanjuku-chart-v289-monster-skill-no-progress",
            "hanjuku-chart-v290-monster-stall-faster",
            "hanjuku-chart-v291-defense-handoff-win",
            "hanjuku-chart-v293-boss-cell-not-cave",
            "hanjuku-chart-v295-boss-marker-on-building",
            "hanjuku-chart-v297-camp-menu-reopen",
            "hanjuku-chart-v298-okunote-effect-label",
            "hanjuku-chart-v300-recall-picker-stationary",
            "hanjuku-chart-v302-defense-loss-flag",
            "hanjuku-chart-v303-boss-flag-not-read",
            "hanjuku-chart-v304-boss-sortie-overdue",
            "hanjuku-chart-v305-hero-castle-guard",
            "hanjuku-chart-v306-dome-camp",
            "hanjuku-chart-v307-card-egg-reach",
            "hanjuku-chart-v308-snow-field",
            "hanjuku-chart-v309-card-stock-skip",
            "hanjuku-chart-v310-monster-menu-drawing",
            "hanjuku-chart-v311-overtaken-confirm",
            "hanjuku-chart-v312-monster-unchosen-turn",
            "hanjuku-chart-v313-monster-overtaken-turn",
            "hanjuku-chart-v314-summon-box-pace",
            "hanjuku-chart-v315-summon-entrance-pace",
            "hanjuku-chart-v316-summon-dialogue-wait",
            "hanjuku-chart-v317-partial-box-fold",
            "hanjuku-chart-v318-nav-recover-bound",
            "hanjuku-chart-v319-attack-defender-successor",
            "hanjuku-chart-v320-dispatch-not-empty",
            "hanjuku-chart-v321-camp-unobserved-skip",
            "hanjuku-chart-v322-defense-win-unread-list",
            "hanjuku-chart-v323-okunote-open-menu",
            "hanjuku-chart-v324-hold-gate-reload",
            "hanjuku-chart-v325-lost-chart-general",
            "hanjuku-chart-v326-target-jump-settle",
            "hanjuku-chart-v327-season-king-sites",
            "hanjuku-chart-v328-site-card-kit",
            "hanjuku-chart-v329-hopeless-attack-retreat",
            "hanjuku-chart-v330-site-strongest-egg",
            "hanjuku-chart-v331-site-entry-repeat",
            "hanjuku-chart-v333-site-keep-defender",
            "hanjuku-chart-v335-y-jump-interrupted",
            "hanjuku-chart-v337-site-egg-stays",
            "hanjuku-chart-v338-season-king-panel",
            "hanjuku-chart-v339-okunote-redraw",
            "hanjuku-chart-v340-site-overdue-planned",
            "hanjuku-chart-v341-chikyu-harmagedon-general",
            "hanjuku-chart-v343-defender-okunote-melee-behind",
            "hanjuku-chart-v344-sortie-list-walk",
            "hanjuku-chart-v345-roster-unplaced",
            "hanjuku-chart-v346-thin-flag-camp",
            "hanjuku-chart-v347-late-boss-entry",
            "hanjuku-chart-v348-goals-ledger",
            "hanjuku-chart-v349-boss-attrition-pool",
            "hanjuku-chart-v350-boss-stale-retry",
            "hanjuku-chart-v351-boss-stall-recovery",
            "hanjuku-chart-v352-fort-camp-recall",
            "hanjuku-chart-v353-sortie-over-repair-retry",
            "hanjuku-chart-v354-bargains-after-low-army",
            "hanjuku-chart-v355-camp-read-recalls-now",
            "hanjuku-chart-v356-status-reads-only-changes",
            "hanjuku-chart-v357-cards-wear-down",
            "hanjuku-chart-v358-mechanical-conquest",
            "hanjuku-chart-v359-okunote-spent-egg-summon",
            "hanjuku-chart-v360-batch-recruit-no-rescan",
            "hanjuku-chart-v361-jump-foreground-retry",
            "hanjuku-chart-v362-summon-okunote-scroll",
            "hanjuku-chart-v363-summon-unconfirmed-scroll",
            "hanjuku-chart-v365-okunote-committed-menu",
            "hanjuku-chart-v366-okunote-parent-resend",
            "hanjuku-chart-v367-okunote-committed-select",
            "hanjuku-chart-v368-merchant-exit-log",
            "hanjuku-chart-v369-house-entry-retry",
            "hanjuku-chart-v370-move-overdue-settle",
            "hanjuku-chart-v371-probe-moved-into-castle",
            "hanjuku-chart-v372-plan-step-identity",
            "hanjuku-chart-v373-launch-marker-probe",
            "hanjuku-chart-v374-cheap-vendor-pass",
            "hanjuku-chart-v375-closing-text-advance",
            "hanjuku-chart-v376-plan-spare-reservation",
            "hanjuku-chart-v377-plan-exhausted-interim",
            "hanjuku-chart-v378-fort-menu-handover",
            "hanjuku-chart-v379-garrison-rotation",
            "hanjuku-chart-v380-fort-nearest-castle",
            "hanjuku-chart-v381-strong-card-first",
            "hanjuku-chart-v382-boss-wave-double",
            "hanjuku-chart-v383-boss-step-rearm",
            "hanjuku-chart-v384-boss-damage-cards",
            "hanjuku-chart-v385-boss-wave-past-stalled-retake",
            "hanjuku-chart-v386-ch6-world-map-grey-sea",
            "hanjuku-chart-v387-cards-open-proactively",
            "hanjuku-chart-v388-ch6-slate-enemy-castle",
            "hanjuku-chart-v389-recall-picker-fallback-egg-margin",
            "hanjuku-chart-v390-launch-roster-evidence",
            "hanjuku-chart-v391-country-status-after-recruit",
            "hanjuku-chart-v392-ch6-march-arrival",
            "hanjuku-chart-v393-recall-picker-axis-alternate",
            "hanjuku-chart-v394-merchant-recruit-reserve",
            "hanjuku-chart-v395-ch6-boss-cell",
            "hanjuku-chart-v396-recall-picker-cycle",
            "hanjuku-chart-v397-picker-visit-budget",
            "hanjuku-chart-v398-decision-record-dedupe",
            "hanjuku-chart-v399-house-idle-escape",
            "hanjuku-chart-v400-dedupe-json-signature",
            "hanjuku-chart-v401-boss-march-window",
            "hanjuku-chart-v402-boss-cell-evidence",
            "hanjuku-chart-v403-boss-cell-probe",
            "hanjuku-chart-v404-boss-probe-rotation",
            "hanjuku-chart-v405-plan-purpose",
            "hanjuku-chart-v406-plan-stale",
            "hanjuku-chart-v407-boss-wave-solo",
            "hanjuku-chart-v408-order-start-backoff",
            "hanjuku-chart-v409-stale-plan-once",
            "hanjuku-chart-v410-boss-marker-confirm",
            "hanjuku-chart-v411-stale-record-once",
            "hanjuku-chart-v412-stale-tally",
            "hanjuku-chart-v413-plan-readopt",
            "hanjuku-chart-v414-stale-active",
            "hanjuku-chart-v415-retry-suppress",
            "hanjuku-chart-v416-source-content-key",
            "hanjuku-chart-v417-source-mismatch",
            "hanjuku-chart-v418-giveup-fallback",
            "hanjuku-chart-v419-giveup-probe",
            "hanjuku-chart-v420-code-probe",
            "hanjuku-chart-v421-fallback-tally",
            "hanjuku-chart-v422-miss-reset",
            "hanjuku-chart-v423-giveup-gate",
            "hanjuku-chart-v424-stale-yjump",
            "hanjuku-chart-v425-yjump-active-only",
            "hanjuku-chart-v426-yjump-budget",
            "hanjuku-chart-v427-yjump-budget-hard",
            "hanjuku-chart-v428-unknown-hold",
            "hanjuku-chart-v429-select-centered",
            "hanjuku-chart-v430-cursor-still",
            "hanjuku-chart-v431-cursor-still-6",
            "hanjuku-chart-v432-nav-continuity",
            "hanjuku-chart-v433-map-no-cursor",
            "hanjuku-chart-v434-y-jump-block-lapses",
            "hanjuku-chart-v435-nav-last-seed",
            "hanjuku-chart-v436-stationary-budget-retry",
            "hanjuku-chart-v438-brain-exit-location",
            "hanjuku-chart-v439-drive-after-recenter",
            "hanjuku-chart-v440-mixed-key-state",
            "hanjuku-chart-v441-recall-skip-per-camp",
            "hanjuku-chart-v442-friendly-entry-after-long-march",
            "hanjuku-chart-v443-card-select-hand-left-edge",
            "hanjuku-chart-v444-boss-probe-rotation-key",
            "hanjuku-chart-v445-boss-march-plan-window",
            "hanjuku-chart-v446-boss-launch-kept",
            "hanjuku-chart-v447-surplus-card-buy",
            "hanjuku-chart-v448-boss-priority-moves",
            "hanjuku-chart-v449-boss-probe-shift",
            "hanjuku-chart-v450-boss-approx-cells",
            "hanjuku-chart-v451-boss-wave-volume",
            "hanjuku-chart-v452-lampkin-boss-forms",
            "hanjuku-chart-v453-boss-probe-source",
            "hanjuku-chart-v454-spent-sortie-expiry",
            "hanjuku-chart-v455-forget-defeated-unknown",
            "hanjuku-chart-v456-sortie-outcome",
            "hanjuku-chart-v457-boss-first-waves",
            "hanjuku-chart-v458-zombie-sortie-expiry",
            "hanjuku-chart-v459-post-month-status",
            "hanjuku-chart-v460-release-clears-sortie",
            "hanjuku-chart-v461-zombie-hard-expiry",
            "hanjuku-chart-v462-castle-jump",
            "hanjuku-chart-v463-post-month-marker",
            "hanjuku-chart-v464-locate-status-panel",
            "hanjuku-chart-v465-dialogue-yield",
            "hanjuku-chart-v466-castle-select-occluded-roof",
            "hanjuku-chart-v467-observed-march-end",
            "hanjuku-chart-v468-live-march-refresh",
            "hanjuku-chart-v469-boss-wave-nearest",
            "hanjuku-chart-v470-boss-wave-egg-rank",
            "hanjuku-chart-v471-boss-entry-no-return",
            "hanjuku-chart-v472-boss-hp-note",
            "hanjuku-chart-v473-house-entry-own-cell",
            "hanjuku-chart-v474-concert-text-advance",
            "hanjuku-chart-v475-event-text-advance",
            "hanjuku-chart-v476-house-entry-verified",
            "hanjuku-chart-v477-recall-interruption",
            "hanjuku-chart-v478-recruit-wage-headroom",
            "hanjuku-chart-v479-summon-monster-hp-9999",
            "hanjuku-chart-v480-recruit-partial-roster",
            "hanjuku-chart-v481-recruit-partial-gate",
            "hanjuku-chart-v482-recruit-partial-cash",
            "hanjuku-chart-v483-no-empty-castle",
            "hanjuku-chart-v484-recruit-month-count-carry",
            "hanjuku-chart-v485-recruit-garrison-lower-bound",
            "hanjuku-chart-v486-reanchor-resume",
            "hanjuku-chart-v487-shop-holding-limit",
            "hanjuku-chart-v488-card-hold-cap",
            "hanjuku-chart-v489-post-month-stray-menu",
            "hanjuku-chart-v490-reanchor-owner-resume",
            "hanjuku-chart-v491-post-month-battle-resume",
            "hanjuku-chart-v492-align-stall",
            "hanjuku-chart-v493-concert-trade-guard",
            "hanjuku-chart-v494-move-honors-plan-general",
            "hanjuku-chart-v495-sortie-stops-at-named-general",
            "hanjuku-chart-v496-align-limit-2",
            "hanjuku-chart-v497-castle-jump-hand-blink",
            "hanjuku-chart-v498-month-locate-ownership",
            "hanjuku-chart-v499-semantic-hold-key",
            "hanjuku-chart-v500-boss-roster-probe",
            "hanjuku-chart-v505-post-month-blocked-release",
            "hanjuku-chart-v506-roster-end-stall",
            "hanjuku-chart-v507-trade-result-release",
            "hanjuku-chart-v508-unknown-location-recheck",
            "hanjuku-chart-v509-month-status-counts-and-recruit-priority",
            "hanjuku-chart-v510-broken-boss-camp-recall",
            "hanjuku-chart-v511-month-status-single-read-and-counts",
            "hanjuku-chart-v512-month-status-page1-marker",
            "hanjuku-chart-v513-chapter-end-save-party",
            "hanjuku-chart-v514-plan-failed-step-rearm",
            "hanjuku-chart-v515-plan-identity-compare",
            "hanjuku-chart-v516-singleton-roster-probe",
            "hanjuku-chart-v517-summon-attack-data",
            "hanjuku-chart-v518-input-tempo",
            "hanjuku-chart-v519-carry-manifest",
            "hanjuku-chart-v520-recall-task-retry",
            "hanjuku-chart-v521-powerless-return",
            "hanjuku-chart-v522-hero-not-planned",
            "hanjuku-chart-v523-manifest-json-state",
            "hanjuku-chart-v524-menu-cursor-feedback",
            "hanjuku-chart-v525-card-scroll-catalogue",
            "hanjuku-chart-v526-completed-season-sites",
            "hanjuku-chart-v527-season-site-markers",
            "hanjuku-chart-v528-season-site-terrain",
            "hanjuku-chart-v529-site-step-rearm",
            "hanjuku-chart-v530-chapter-scope-clear",
            "hanjuku-chart-v531-endgame-boss-probes",
            "hanjuku-chart-v532-hero-guard-preflight",
            "hanjuku-chart-v534-probe-preflight-exemption",
            "hanjuku-chart-v535-adjust-part-salvage",
            "hanjuku-chart-v536-moving-boss-y-view",
            "hanjuku-chart-v537-launch-marker-size",
            "hanjuku-chart-v538-y-view-boss-cell",
            "hanjuku-chart-v539-boss-cell-diagnostics",
            "hanjuku-chart-v540-strongest-attacker",
            "hanjuku-chart-v541-chapter-scope-hygiene",
            "hanjuku-chart-v542-empty-garrison-read",
            "hanjuku-chart-v543-capped-card-skip",
            "hanjuku-chart-v544-boss-probe-fine-ring",
            "hanjuku-chart-v545-boss-probe-diagnostics",
            "hanjuku-chart-v546-boss-probe-diagonal",
            "hanjuku-chart-v547-static-roster-marker",
            "hanjuku-chart-v548-house-read-reuse",
            "hanjuku-chart-v549-march-rate",
            "hanjuku-chart-v550-post-month-diagnostics",
            "hanjuku-chart-v551-card-scroll-hold",
            "hanjuku-chart-v552-card-scroll-taps",
            "hanjuku-chart-v554-post-month-result-fix",
            "hanjuku-chart-v555-boss-phantom-step",
            "hanjuku-chart-v556-ch6-boss-cell-up",
            "hanjuku-chart-v557-battle-unknown-advance",
            "hanjuku-chart-v558-boss-wave-egg-first",
            "hanjuku-chart-v559-boss-panel-entry-bind",
            "hanjuku-chart-v562-boss-egg-unusable",
            "hanjuku-chart-v563-boss-egg-row-log",
            "hanjuku-chart-v564-ch6-boss-cell-revert",
            "hanjuku-chart-v565-boss-probe-scope",
            "hanjuku-chart-v566-live-status-region",
            "hanjuku-chart-v567-current-hp-sortie",
            "hanjuku-chart-v568-ch9-corridor",
            "hanjuku-chart-v569-general-label",
            "hanjuku-chart-v570-minimap-port",
            "hanjuku-chart-v571-march-blocked-settle",
            "hanjuku-chart-v572-gap-region-read",
            "hanjuku-chart-v573-ch9-hero-retreat-only",
            "hanjuku-chart-v576-defense-loss-record",
            "hanjuku-chart-v577-post-month-clean-reuse",
            "hanjuku-chart-v578-post-month-clean-reuse",
            "hanjuku-chart-v579-month-elapsed",
            "hanjuku-chart-v580-roster-end-assumed",
            "hanjuku-chart-v581-launch-probe-window",
            "hanjuku-chart-v582-loss-garrison-known",
            "hanjuku-chart-v583-unread-garrison-reinforce",
            "hanjuku-chart-v574-castle-cursor-feedback",
            "hanjuku-chart-v577-status-open-feedback",
            "hanjuku-chart-v584-map-cursor-alignment",
            "hanjuku-chart-v585-boss-hp-history",
            "hanjuku-chart-v586-probe-actor-token",
            "hanjuku-chart-v587-boss-hurtless-wave",
            "hanjuku-chart-v588-monster-all-attack",
            "hanjuku-chart-v589-monster-menu-identity",
            "hanjuku-chart-v590-marker-hint",
            "hanjuku-chart-v591-slot-egg-stop",
            "hanjuku-chart-v592-garrison-deficit-first",
            "hanjuku-chart-v593-empty-castle-staffing",
            "hanjuku-chart-v594-plan-superseded",
            "hanjuku-chart-v595-probe-dash",
            "hanjuku-chart-v596-marker-reason",
            "hanjuku-chart-v597-march-rate-default",
            "hanjuku-chart-v598-marker-fallback-cause",
            "hanjuku-chart-v599-marker-window",
            "hanjuku-chart-v600-marker-tolerance-hint",
            "hanjuku-chart-v601-rare-scan-jump",
            "hanjuku-chart-v602-actor-name-guard",
            "hanjuku-chart-v603-actor-ocr-slip",
            "hanjuku-chart-v604-unreadable-name-slip",
            "hanjuku-chart-v605-actor-slip-crash",
            "hanjuku-chart-v606-short-name-slip",
            "hanjuku-chart-v608-card-skip-departure",
            "hanjuku-chart-v609-substitute-nonboss",
            "hanjuku-chart-v610-confirm-blind-approve",
            "hanjuku-chart-v611-confirm-double-a",
            "hanjuku-chart-v612-hold-text-yield",
            "hanjuku-chart-v613-card-name-table",
            "hanjuku-chart-v614-rare-rewind-batch",
            "hanjuku-chart-v615-jump-across-replan",
            "hanjuku-chart-v616-jump-any-actor",
            "hanjuku-chart-v617-jump-survives-replan",
            "hanjuku-chart-v618-jump-orphan-hold",
            "hanjuku-chart-v619-jump-unresolved-hold",
            "hanjuku-chart-v620-wave-nearest-source",
            "hanjuku-chart-v621-card-note-tolerant",
            "hanjuku-chart-v622-kit-hold-shape",
            "hanjuku-chart-v623-periodic-savestate",
            "hanjuku-chart-v624-card-list-escape",
            "hanjuku-chart-v625-ordinary-card-escape",
            "hanjuku-chart-v626-confirm-unreadable-short",
            "hanjuku-chart-v627-wave-strongest",
            "hanjuku-chart-v628-wave-six",
            "hanjuku-chart-v629-native-pixels",
            "hanjuku-chart-v630-aspect-restored",
            "hanjuku-chart-v632-clear-terminal-cli",
            "hanjuku-chart-v633-okunote-exhausted-latch",
            "hanjuku-chart-v634-okunote-exhausted-confirm",
            "hanjuku-chart-v635-blind-confirm-top-row",
            "hanjuku-chart-v636-empty-egg-card-fallback",
            "hanjuku-chart-v637-rescue-exhausted-fallthrough",
            "hanjuku-chart-v638-brain-autosave",
            "hanjuku-chart-v639-autosave-on-observe",
            "hanjuku-chart-v640-autosave-port",
            "hanjuku-chart-v642-game-over-grace",
            "hanjuku-chart-v643-cleared-stamp-kept",
            "hanjuku-chart-v644-chapter-running-memory",
            "hanjuku-chart-v645-dual-decode",
            "hanjuku-chart-v646-chapterless-status-probe",
            "hanjuku-chart-v647-card-batch-feedback",
            "hanjuku-chart-v648-hero-castle-select-jump",
            "hanjuku-chart-v649-road-defeat-settles",
            "hanjuku-chart-v651-roster-marker-over-scroll-arrow",
            "hanjuku-chart-v652-visible-castle-batch",
            "hanjuku-chart-v654-sortie-retry-budget",
            "hanjuku-chart-v655-repair-panel-sprite",
            "hanjuku-chart-v656-target-close-settle",
            "hanjuku-chart-v657-ch9-y-cursor",
            "hanjuku-chart-v658-post-month-target-picker",
            "hanjuku-chart-v659-manifest-wait-release",
            "hanjuku-chart-v660-ch9-road-waves",
            "hanjuku-chart-v661-ch9-front-staging",
            "hanjuku-chart-v662-sortie-retry-deferral",
            "hanjuku-chart-v663-ch9-all-forward",
            "hanjuku-chart-v664-camp-recall-first",
            "hanjuku-chart-v665-ch9-cursor-order-sortie",
            "hanjuku-chart-v666-ch9-retake-waves",
            "hanjuku-chart-v667-castle-status-not-list",
            "hanjuku-chart-v668-ch9-mechanical-march",
            "hanjuku-chart-v669-ch9-listed-is-present",
            "hanjuku-chart-v670-status-check-on-list-kind",
            "hanjuku-chart-v671-ch9-squads",
            "hanjuku-chart-v672-okunote-candidate-close",
            "hanjuku-chart-v673-hold-and-chapter",
            "hanjuku-chart-v674-ch9-squad-not-reserved",
            "hanjuku-chart-v675-state-budget",
            "hanjuku-chart-v676-state-budget-bytes",
            "hanjuku-chart-v677-drained-on-arrival",
            "hanjuku-chart-v678-status-labels-not-generals",
            "hanjuku-chart-v679-garrison-sanitized",
            "hanjuku-chart-v680-location-unknown-ttl",
            "hanjuku-chart-v681-month-sub-abandon",
            "hanjuku-chart-v682-expire-on-observe",
            "hanjuku-chart-v683-drained-recheck-inflight",
            "hanjuku-chart-v684-hero-post-behind-front",
            "hanjuku-chart-v685-drained-probe",
            "hanjuku-chart-v686-present-generals-kinds",
            "hanjuku-chart-v687-attack-company",
            "hanjuku-chart-v688-settled-marches-pruned",
            "hanjuku-chart-v689-stale-orders-retired",
            "hanjuku-chart-v690-trade-song-tildes",
            "hanjuku-chart-v691-tolerable-display-reads",
            "hanjuku-chart-v693-recall-resume-after-scene",
            "hanjuku-chart-v694-battle-menu-hold-escape",
            "hanjuku-chart-v695-menu-hold-escape-kinds",
            "hanjuku-chart-v696-menu-hold-blink",
            "hanjuku-chart-v697-drained-across-months",
            "hanjuku-chart-v698-drained-probe-rotates",
            "hanjuku-chart-v699-yjump-unreachable-goal",
            "hanjuku-chart-v700-owner-change-values",
            "hanjuku-chart-v701-corridor-kit-approve",
            "hanjuku-chart-v702-flip-prone-company",
            "hanjuku-chart-v703-partial-page-residents",
            "hanjuku-chart-v704-drained-min-hold",
            "hanjuku-chart-v705-partial-page-candidates",
            "hanjuku-chart-v705-owner-confirm-twice",
            "hanjuku-chart-v706-company-deadline",
            "hanjuku-chart-v707-partial-page-candidates",
            "hanjuku-chart-v707-probe-budget",
            "hanjuku-chart-v708-hero-move-refused",
            "hanjuku-chart-v709-partial-page-candidates",
            "hanjuku-chart-v710-idle-probe",
            "hanjuku-chart-v711-march-no-refill",
            "hanjuku-chart-v712-partial-launch-settle",
            "hanjuku-chart-v713-idle-probe-spacing",
            "hanjuku-chart-v714-stale-attempt-ttl",
            "hanjuku-chart-v715-idle-tour-kept",
            "hanjuku-chart-v716-wait-for-company",
            "hanjuku-chart-v717-attack-defeat-cooldown",
            "hanjuku-chart-v718-road-defeat-ledger",
            "hanjuku-chart-v719-strongest-attacker",
            "hanjuku-chart-v720-attack-hero-row",
            "hanjuku-chart-v721-march-skips-chikujou",
            "hanjuku-chart-v722-wounded-attacker",
            "hanjuku-chart-v723-status-close-tempo",
            "hanjuku-chart-v724-front-guard",
            "hanjuku-chart-v725-attack-underpowered",
            "hanjuku-chart-v726-egg-retry",
            "hanjuku-chart-v727-wave-attacks",
            "hanjuku-chart-v728-overdue-retention",
            "hanjuku-chart-v729-capture-guard",
            "hanjuku-chart-v730-wave-keeps-probe-away",
            "hanjuku-chart-v731-idle-probe-reuse",
            "hanjuku-chart-v732-wave-first",
            "hanjuku-chart-v733-thin-front-refill",
            "hanjuku-chart-v734-front-guard",
            "hanjuku-chart-v735-front-guard-timeout",
            "hanjuku-chart-v736-idle-step-stale",
            "hanjuku-chart-v737-hero-mark-yield",
            "hanjuku-chart-v738-plain-text-hold",
            "hanjuku-chart-v739-repeat-hold-shorter",
            "hanjuku-chart-v740-idle-tour-back",
            "hanjuku-chart-v741-jump-verifies-source",
            "hanjuku-chart-v742-flip-keep-two",
            "hanjuku-chart-v743-capture-keep-two",
            "hanjuku-chart-v744-wounded-front",
            "hanjuku-chart-v745-healthy-mover",
            "hanjuku-chart-v746-fresh-recruit-forward",
            "hanjuku-chart-v747-whole-general-leads",
            "hanjuku-chart-v748-finish-the-defender",
            "hanjuku-chart-v749-front-two-can-attack",
            "hanjuku-chart-v750-defender-hp",
            "hanjuku-chart-v751-panel-finish",
            "hanjuku-chart-v752-retake-not-held",
            "hanjuku-chart-v753-battle-menu-soldiers",
            "hanjuku-chart-v754-okunote-only-box",
            "hanjuku-chart-v755-plan-step-map-budget",
            "hanjuku-chart-v756-ch9-empty-front-probe-reuse",
            "hanjuku-chart-v757-front-mass-wait",
            "hanjuku-chart-v758-probe-rearm-names",
            "hanjuku-chart-v759-retake-pair-wait",
            "hanjuku-chart-v760-destination-roster-probe",
            "hanjuku-chart-v761-due-probe-budget",
            "hanjuku-chart-v762-strongest-full-hp-leader",
            "hanjuku-chart-v763-owner-veto-order",
            "hanjuku-chart-v764-owned-target-settle",
            "hanjuku-chart-v765-defended-front-keep",
            "hanjuku-chart-v766-partial-tick-order",
            "hanjuku-chart-v767-finish-20",
            "hanjuku-chart-v768-own-target-marker",
            "hanjuku-chart-v769-guard-expiry-sticky",
            "hanjuku-chart-v770-flag-owner-confirm",
            "hanjuku-chart-v771-keep-defender",
            "hanjuku-chart-v772-recall-roster-due",
            "hanjuku-chart-v773-roster-due-ttl",
            "hanjuku-chart-v774-recall-read-delay",
            "hanjuku-chart-v775-capture-roster-read",
            "hanjuku-chart-v776-mass-hold-reset",
            "hanjuku-chart-v777-partial-on-move",
            "hanjuku-chart-v778-mass-retract-active",
            "hanjuku-chart-v779-front-hold-reinforcements",
            "hanjuku-chart-v780-receipt-during-wave",
            "hanjuku-chart-v781-defended-last-resident",
            "hanjuku-chart-v782-last-resort-stall",
            "hanjuku-chart-v783-front-marks-clean",
            "hanjuku-chart-v784-partial-move-update",
            "hanjuku-chart-v785-empty-front-reset",
            "hanjuku-chart-v786-hold-consistency",
            "hanjuku-chart-v787-panel-finish-precedence",
            "hanjuku-chart-v788-battle-start-defense-seen",
            "hanjuku-chart-v789-step-id-collision",
            "hanjuku-chart-v790-defense-seen-clean",
            "hanjuku-chart-v791-finish-pending-shopping",
            "hanjuku-chart-v792-lost-castle-page",
            "hanjuku-chart-v793-recruit-roster-due",
            "hanjuku-chart-v794-nonowned-page-clean",
            "hanjuku-chart-v795-camp-world-anchor",
            "hanjuku-chart-v796-camp-loss-record",
            "hanjuku-chart-v797-recruit-at-cap",
            "hanjuku-chart-v798-camp-occluded-tolerance",
            "hanjuku-chart-v799-camp-enter-record",
            "hanjuku-chart-v800-scene-abandon-record",
            "hanjuku-chart-v801-interrupt-record",
            "hanjuku-chart-v802-month-defer-recall",
            "hanjuku-chart-v803-month-default-estimate",
            "hanjuku-chart-v804-month-margin",
            "hanjuku-chart-v805-camp-timing-record",
            "hanjuku-chart-v806-recall-month-priority",
            "hanjuku-chart-v807-recall-roof-goal",
            "hanjuku-chart-v808-camp-origin-record",
            "hanjuku-chart-v809-interrupt-month-estimate",
            "hanjuku-chart-v810-camp-hunt-log",
            "hanjuku-chart-v811-hunt-timing",
            "hanjuku-chart-v812-jump-camps",
            "hanjuku-chart-v813-jump-camp-priority",
            "hanjuku-chart-v814-jump-camp-skip",
            "hanjuku-chart-v815-recall-battle-log",
            "hanjuku-chart-v816-hunt-origin",
            "hanjuku-chart-v817-camp-cursor-cell",
            "hanjuku-chart-v818-hunt-roof-detail",
            "hanjuku-chart-v819-picker-progress",
            "hanjuku-chart-v820-roof-support",
            "hanjuku-chart-v821-hunt-chart-cells",
            "hanjuku-chart-v822-picker-own",
            "hanjuku-chart-v823-hunt-chart-all",
            "hanjuku-chart-v824-picker-fallback-nearby",
            "hanjuku-chart-v825-picker-hero",
            "hanjuku-chart-v826-hero-status-goal",
            "hanjuku-chart-v827-picker-hero-status",
            "hanjuku-chart-v828-picker-hero-read",
            "hanjuku-chart-v829-picker-fallback-home",
            "hanjuku-chart-v830-picker-month-timing",
            "hanjuku-chart-v831-picker-no-goal-confirm",
            "hanjuku-chart-v832-retired-step-context",
            "hanjuku-chart-v833-picker-cpu-rollback",
            "hanjuku-chart-v834-picker-restored",
            "hanjuku-chart-v835-map-unsteerable-nudge",
            "hanjuku-chart-v836-camp-dest-yjump",
            "hanjuku-chart-v837-run-bot-version-live",
            "hanjuku-chart-v838-boss-camp-remarch",
            "hanjuku-chart-v839-recall-hp-priority",
            "hanjuku-chart-v840-roster-count-mismatch",
            "hanjuku-chart-v841-map-blind-advance",
            "hanjuku-chart-v842-visible-general-batch",
            "hanjuku-chart-v843-soldier-quantity-feedback",
            "hanjuku-chart-v844-hero-post-advance",
            "hanjuku-chart-v845-map-roof-feedback",
            "hanjuku-chart-v846-ch9-direct-resupply",
            "hanjuku-chart-v847-world-survey-reuse",
            "hanjuku-chart-v848-month-event-release",
            "hanjuku-chart-v849-map-terrain-phases",
            "hanjuku-chart-v850-discharge-border-row",
            "hanjuku-chart-v851-world-map-quantized",
            "hanjuku-chart-v853-camp-colour-quantized",
            "hanjuku-chart-v854-duel-hp-decline",
            "hanjuku-chart-v855-camp-cliff-goal",
            "hanjuku-chart-v856-omedetori-menu-latch",
            "hanjuku-chart-v857-duel-always-accept",
            "hanjuku-chart-v858-ch9-carried-cards",
            "hanjuku-chart-v859-plain-battle-menu",
            "hanjuku-chart-v860-plain-battle-fade",
            "hanjuku-chart-v861-version-transient-migrate",
            "hanjuku-chart-v863-load-screen",
            "hanjuku-chart-v864-camp-body-retry",
            "hanjuku-chart-v865-ch9-chikujou",
            "hanjuku-chart-v866-hero-post-priority",
            "hanjuku-chart-v867-clipped-dome",
            "hanjuku-chart-v868-picker-recover",
            "hanjuku-chart-v869-carried-cards-actor",
            "hanjuku-chart-v870-capture-guard-two",
            "hanjuku-chart-v871-battle-panel-tint",
            "hanjuku-chart-v872-battle-menu-hold",
            "hanjuku-chart-v873-orphan-command",
            "hanjuku-chart-v877-fight-to-the-end",
            "hanjuku-chart-v878-menu-close-b",
            "hanjuku-chart-v879-camp-recall-picker",
            "hanjuku-chart-v880-ch9-red-eye-boss",
            "hanjuku-chart-v881-camp-approach",
            "hanjuku-chart-v882-camp-menu-jump-retry",
            "hanjuku-chart-v883-castle-list-chapter",
            "hanjuku-chart-v884-boss-field-recall",
            "hanjuku-chart-v885-boss-home-recall-guard",
            "hanjuku-chart-v886-occluded-camp-probe",
            "hanjuku-chart-v887-occluded-camp-any",
            "hanjuku-chart-v888-camp-edge-scroll",
            "hanjuku-chart-v889-occluded-fort-pass",
            "hanjuku-chart-v890-camp-revisit",
            "hanjuku-chart-v891-chikujou-staff",
            "hanjuku-chart-v892-camp-gather",
            "hanjuku-chart-v895-shop-reenter-closed",
            "hanjuku-chart-v893-castle-check-current",
            "hanjuku-chart-v896-gather-marker-concert",
            "hanjuku-chart-v898-capture-reset",
            "hanjuku-chart-v899-recall-corridor",
            "hanjuku-chart-v900-cliff-detour",
            "hanjuku-chart-v901-battle-fact-winner",
            "hanjuku-chart-v902-tmux-persistent-session",
            "hanjuku-chart-v905-retiring-dead-dismiss",
            "hanjuku-chart-v903-boss-gather-moves",
            "hanjuku-chart-v904-boss-gather-no-cell",
            "hanjuku-chart-v906-gather-nearest-first",
            "hanjuku-chart-v907-camp-home-return",
            "hanjuku-chart-v908-blocked-reads",
            "hanjuku-chart-v909-field-recall-off",
            "hanjuku-chart-v910-boss-source-last",
            "hanjuku-chart-v911-boss-two-generals",
            "hanjuku-chart-v912-boss-no-unplaced",
            "hanjuku-chart-v914-corridor-boss-two",
            "hanjuku-chart-v915-yjump-digest",
            "hanjuku-chart-v916-gather-last-hop",
            "hanjuku-chart-v917-neighbour-no-yjump",
            "hanjuku-chart-v918-boss-home-detour",
            "hanjuku-chart-v919-boss-ide-north-house",
            "hanjuku-chart-v920-castle-scroll-wait",
            "hanjuku-chart-v921-waypoint-cell",
            "hanjuku-chart-v922-title-continue",
            "hanjuku-chart-v923-chapter-from-yview",
            "hanjuku-chart-v924-month-blind-nav",
            "hanjuku-chart-v925-month-hint-guard",
            "hanjuku-chart-v926-yview-anchor",
            "hanjuku-chart-v927-month-blind-wide",
            "hanjuku-chart-v928-month-blind-target",
            "hanjuku-chart-v929-month-blind-wait",
            "hanjuku-chart-v930-month-amount-back",
            "hanjuku-chart-v931-amount-quantity",
            "hanjuku-chart-v932-target-cell-accept",
            "hanjuku-chart-v933-cell-accept-action",
            "hanjuku-chart-v934-concert-b-total-cap",
            "hanjuku-chart-v935-concert-phase-budget",
            "hanjuku-chart-v936-cliff-detour-rearm",
            "hanjuku-chart-v937-fraction-clamp",
            "hanjuku-chart-v938-cliff-escape-move",
            "hanjuku-chart-v939-front-roster-stale",
            "hanjuku-chart-v940-portrait-march-kept",
            "hanjuku-chart-v941-cliff-escape-fort-565",
            "hanjuku-chart-v942-target-cell-evidence",
            "hanjuku-chart-v943-battle-menu-fallback-b",
            "hanjuku-chart-v944-ch9-retreat-menu-loop",
            "hanjuku-chart-v910-egg-drop-dedupe",
            "hanjuku-chart-v908-switch-rollback",
            "hanjuku-chart-v907-castle-jump-scroll",
            "hanjuku-chart-v909-castle-jump-scroll",
            "hanjuku-chart-v945-ch9-merge-main",
            "hanjuku-chart-v946-ch9-merge-fixes",
            "hanjuku-chart-v947-cliff-detour-sticky",
            "hanjuku-chart-v948-clipped-roof-confirm",
            "hanjuku-chart-v949-yjump-rough-then-tune",
            "hanjuku-chart-v950-corridor-one-hop",
            "hanjuku-chart-v951-yjump-goldg-only",
            "hanjuku-chart-v952-ch9-merge",
            "hanjuku-chart-v953-cliff-detour-cap",
            "hanjuku-chart-v954-reprobe-cooldown",
            "hanjuku-chart-v954-castle-shapes",
            "hanjuku-chart-v955-stale-attempt-claim",
            "hanjuku-chart-v957-boss-waypoint",
            "hanjuku-chart-v958-boss-waypoint-north",
            "hanjuku-chart-v959-boss-pocket-entry",
            "hanjuku-chart-v960-boss-waypoint-yjump",
            "hanjuku-chart-v961-boss-redirect-leg",
            "hanjuku-chart-v962-roster-walk-cap",
            "hanjuku-chart-v963-interim-retire",
            "hanjuku-chart-v964-waypoint-west",
            "hanjuku-chart-v965-waypoint-right-heart",
            "hanjuku-chart-v966-waypoint-grass-row",
            "hanjuku-chart-v967-waypoint-east",
            "hanjuku-chart-v968-waypoint-ne-field",
            "hanjuku-chart-v969-boss-pursuit",
            "hanjuku-chart-v970-second-leg",
            "hanjuku-chart-v971-second-leg-wave",
            "hanjuku-chart-v972-pursuit-gate",
            "hanjuku-chart-v973-month-nav",
            "hanjuku-chart-v974-pursuit-month-gate",
            "hanjuku-chart-v975-merchant-confirm",
            "hanjuku-chart-v976-merchant-blind",
            "hanjuku-chart-v977-cards-released",
            "hanjuku-chart-v978-cursor-corner",
            "hanjuku-chart-v979-merchant-skip",
            "hanjuku-chart-v980-blindexit",
            "hanjuku-chart-v981-cursor-allwin",
            "hanjuku-chart-v986-pursuit-yjump",
            "hanjuku-chart-v987-pursuit-fort",
            "hanjuku-chart-v988-wave-camped",
            "hanjuku-chart-v989-first-leg-forced",
            "hanjuku-chart-v990-pursuit-north-gate",
            "hanjuku-chart-v991-pursuit-own-skull",
            "hanjuku-chart-v992-pursuit-redirect-log",
            "hanjuku-chart-v993-boss-wave-eggless",
            "hanjuku-chart-v994-review-fixes",
            "hanjuku-chart-v995-egg-count-kept",
            "hanjuku-chart-v996-house-bookkeeping-reverted",
            "hanjuku-chart-v997-hero-alone-guard",
            "hanjuku-chart-v998-egg-observation-memory",
            "hanjuku-chart-v999-castle-label-width",
            "hanjuku-chart-v1000-title-continue-guided",
            "hanjuku-chart-v1002-recall-interrupt-budget",
            "hanjuku-chart-v1003-roster-resident",
            "hanjuku-chart-v1004-ch11-gateway",
            "hanjuku-chart-v1005-hub-gather",
            "hanjuku-chart-v1006-hub-gather-rate",
            "hanjuku-chart-v1007-picker-goal-bind",
            "hanjuku-chart-v1008-recall-yields-sortie",
            "hanjuku-chart-v1009-attack-min-hp",
            "hanjuku-chart-v1010-recall-same-side",
            "hanjuku-chart-v1011-recall-side-flags",
            "hanjuku-chart-v1012-camp-row-stale",
            "hanjuku-chart-v1013-recall-goal-retry",
            "hanjuku-chart-v1014-goal-retry-flags",
            "hanjuku-chart-v1015-recall-to-hub",
            "hanjuku-chart-v1016-hub-retake-order",
            "hanjuku-chart-v1017-revert-hub-recall",
            "hanjuku-chart-v1018-recall-side-source",
            "hanjuku-chart-v1019-target-cursor-tempo",
            "hanjuku-chart-v1020-recall-picker-cycle",
            "hanjuku-chart-v1021-recall-picker-feedback",
            "hanjuku-chart-v1022-plan-invalid-source",
            "hanjuku-chart-v1023-hub-guard",
            "hanjuku-chart-v1024-staging-first",
            "hanjuku-chart-v1025-stage-rate",
            "hanjuku-chart-v1026-recall-from-target",
            "hanjuku-chart-v1027-launch-evidence",
            "hanjuku-chart-v1028-move-dedup",
            "hanjuku-chart-v1029-phantom-camp",
            "hanjuku-chart-v1030-revert-phantom-camp",
            "hanjuku-chart-v1031-hub-recall-default",
            "hanjuku-chart-v1032-gather-all-hub",
            "hanjuku-chart-v1033-hero-to-hub",
            "hanjuku-chart-v1034-fine-yjump",
            "hanjuku-chart-v1035-blue-g-cursor",
            "hanjuku-chart-v1036-hero-flag",
            "hanjuku-chart-v1037-hero-alone",
            "hanjuku-chart-v1039-picker-hold",
            "hanjuku-chart-v1040-plan-drop-foreign",
            "hanjuku-chart-v1044-recall-picker-tempo",
            "hanjuku-chart-v1046-back-half-relay",
            "hanjuku-chart-v1101-level-visit-count",
            "hanjuku-chart-v1102-level-visit-count",
            "hanjuku-chart-v1103-relay-from-picker",
            "hanjuku-chart-v1104-relay-menu-grace",
            "hanjuku-chart-v1105-relay-picker-hold",
            "hanjuku-chart-v1106-relay-vs-recheck",
            "hanjuku-chart-v1107-quote-decline",
            "hanjuku-chart-v1108-phase-a-escape",
            "hanjuku-chart-v1109-recheck-backoff",
            "hanjuku-chart-v1110-relay-road",
            "hanjuku-chart-v1111-concert-b",
            "hanjuku-chart-v1112-hub-roof",
            "hanjuku-chart-v1113-recruit-shortage",
            "hanjuku-chart-v1114-army-recheck",
            "hanjuku-chart-v1115-boss-moved-reaim",
            "hanjuku-chart-v1116-boss-relaunch-free",
            "hanjuku-chart-v1117-hero-hub-move",
            "hanjuku-chart-v1118-boss-chase-camp",
            "hanjuku-chart-v1119-password-entry",
            "hanjuku-chart-v1120-boss-near-gate",
            "hanjuku-chart-v1121-summer-bonus-choice",
            "hanjuku-chart-v1122-boss-measure-gated",
            "hanjuku-chart-v1123-boss-gate-revert",
            "hanjuku-chart-v1124-quantity-confirm",
            "hanjuku-chart-v1130-road-defeat-settle",
            "hanjuku-chart-v1140-plan-starve-rearm",
            "hanjuku-chart-v1141-chikujou-prompt",
            "hanjuku-chart-v1142-chikujou-prompt",
            "hanjuku-chart-v1143-mainmenu-roster",
            "hanjuku-chart-v1131-dead-general-order",
            "hanjuku-chart-v1132-dead-general-order",
            "hanjuku-chart-v1133-plan-starve-rearm",
            "hanjuku-chart-v1125-camp-boss-wave",
            "hanjuku-chart-v1131-camp-open-field",
            "hanjuku-chart-v1133-camp-revisit-aimed",
            "hanjuku-chart-v1141-corridor-revisit",
            "hanjuku-chart-v1144-general-jump",
            "hanjuku-chart-v1145-general-self-jump",
            "hanjuku-chart-v1146-general-jump-map",
            "hanjuku-chart-v1147-battle-menu-empty-hold",
            "hanjuku-chart-v1148-reanchor-backoff",
            "hanjuku-chart-v1149-house-scan-month",
            "hanjuku-chart-v1150-yview-anchor",
            "hanjuku-chart-v1155-launch-probe-world",
            "hanjuku-chart-v1151-goal-expiry",
            "hanjuku-chart-v1152-order-hold-tally",
            "hanjuku-chart-v1153-unverified-launch",
            "hanjuku-chart-v1154-launch-probe-world",
            "hanjuku-chart-v1156-password-sweep",
            "hanjuku-chart-v1157-discharge-removal-skip",
            "hanjuku-chart-v1158-sortie-month-floor",
            "hanjuku-chart-v1159-dead-plan-rearm",
            "hanjuku-chart-v1159-battle-retreat",
            "hanjuku-chart-v1160-frontier-multi-fill",
            "hanjuku-chart-v1161-frontier-multi-fill",
            "hanjuku-chart-v1162-unstartable-plan-rearm",
            "hanjuku-chart-v1163-resolved-source-gate",
            "hanjuku-chart-v1164-integration",
            "hanjuku-chart-v1165-yesno-accept-settle",
            "hanjuku-chart-v1166-shop-exit-unowned",
            "hanjuku-chart-v1165-battle-card-selection",
            "hanjuku-chart-v1167-battle-card-selection",
            "hanjuku-chart-v1168-open-menu-retry",
            "hanjuku-chart-v1169-menu-blind-nav",
            "hanjuku-chart-v1170-menu-ownership",
            "hanjuku-chart-v1171-jump-menu-wait",
            "hanjuku-chart-v1172-jump-field-unstable",
            "hanjuku-chart-v1173-jump-hud-gate",
            "hanjuku-chart-v1174-revert-hud-gate",
            "hanjuku-chart-v1175-menu-fail-y-route",
            "hanjuku-chart-v1176-scan-menu-walk",
            "hanjuku-chart-v1177-scan-menu-priority",
            "hanjuku-chart-v1178-scan-menu-override",
            "hanjuku-chart-v1179-attack-hp-floor",
            "hanjuku-chart-v1180-scan-retry-visits",
            "hanjuku-chart-v1181-scan-open-giveup",
            "hanjuku-chart-v1169-hub-reinforce-near",
            "hanjuku-chart-v1182-hub-reinforce",
            "hanjuku-chart-v1183-card-row-walk",
            "hanjuku-chart-v1184-stuck-recall",
            "hanjuku-chart-v1185-scan-open-backoff",
            "hanjuku-chart-v1186-orphan-active",
            "hanjuku-chart-v1187-scan-giveup-early",
            "hanjuku-chart-v1188-army-floor",
            "hanjuku-chart-v1189-roster-label",
            "hanjuku-chart-v1190-scan-skip-five",
            "hanjuku-chart-v1191-stock-cards",
            "hanjuku-chart-v1192-hand-row-offset",
            "hanjuku-chart-v1193-recruit-stuck",
            "hanjuku-chart-v1194-home-probe",
            "hanjuku-chart-v1195-probe-ready",
            "hanjuku-chart-v1196-probe-first",
            "hanjuku-chart-v1197-panel-owner",
            "hanjuku-chart-v1199-recall-y-fallback",
            "hanjuku-chart-v1200-picker-progress",
            "hanjuku-chart-v1202-unknown-hold-4",
            "hanjuku-chart-v1203-card-hp-evidence",
            "hanjuku-chart-v1203-relay-menu-guard",
            "hanjuku-chart-v1204-frontier-probe",
            "hanjuku-chart-v1205-boss-reinforce",
            "hanjuku-chart-v1205-relay-menu-guard",
            "hanjuku-chart-v1206-card-delayed-confirm",
            "hanjuku-chart-v1207-relay-menu-guard",
            "hanjuku-chart-v1208-enroute-call",
            "hanjuku-chart-v1209-own-castle-x-only",
            "hanjuku-chart-v1209-relay-menu-guard",
            "hanjuku-chart-v1210-y-anchor-cap",
            "hanjuku-chart-v1211-general-reselect",
            "hanjuku-chart-v1212-stale-plan-rebuild",
            "hanjuku-chart-v1212-relay-menu-guard",
            "hanjuku-chart-v1213-bounded-deploy-hold",
            "hanjuku-chart-v1214-camp-recall-y",
            "hanjuku-chart-v1214-relay-menu-guard",
            "hanjuku-chart-v1215-monster-no-damage",
            "hanjuku-chart-v1215-relay-menu-guard",
            "hanjuku-chart-v1216-castle-jump-abandon",
            "hanjuku-chart-v1217-castle-jump-center",
            "hanjuku-chart-v1218-soldier-topup",
            "hanjuku-chart-v1220-stable-interim-step",
            "hanjuku-chart-v1220",
            "hanjuku-chart-v1221-interim-step-rid",
            "hanjuku-chart-v1222-y-anchor-24",
            "hanjuku-chart-v1223-recall-y-all",
            "hanjuku-chart-v1223",
            "hanjuku-chart-v1224",
            "hanjuku-chart-v1225",
            "hanjuku-chart-v1226-stall-return",
            "hanjuku-chart-v1198-stuck-roster-probe",
            "hanjuku-chart-v1227-roster-probe",
            "hanjuku-chart-v1228-month-menu-release",
            "hanjuku-chart-v1229-house-roof-match",
            "hanjuku-chart-v1230-marker-diag",
            "hanjuku-chart-v1231-house-entry-door",
            "hanjuku-chart-v1232-xmenu-close-guard",
            "hanjuku-chart-v1233-ch9-skull-hold",
            "hanjuku-chart-v1234-gjump-diag-text",
            "hanjuku-chart-v1235-recall-goal-campworld",
            "hanjuku-chart-v1236-fort-list-row",
            "hanjuku-chart-v1237-month-audit",
            "hanjuku-chart-v1238-recall-goal-float",
            "hanjuku-chart-v1239-gjump-global-roster",
            "hanjuku-chart-v1240-map-idle-bound",
            "hanjuku-chart-v1241-gjump-missing-diag",
            "hanjuku-chart-v1242-gjump-roster-fallback",
            "hanjuku-chart-v1243-gjump-text-grace",
            "hanjuku-chart-v1244-gjump-scroll-limit",
            "hanjuku-chart-v1245-gjump-seen-names",
            "hanjuku-chart-v1246-recall-goal-diag",
            "hanjuku-chart-v1247-recall-unconfirmed",
            "hanjuku-chart-v1248-unowned-scene-settle",
            "hanjuku-chart-v1249-text-menu-settle",
            "hanjuku-chart-v1250-month-audit-world",
            "hanjuku-chart-v1251-pursuit-start-gap",
            "hanjuku-chart-v1252-boss-phase-audit",
            "hanjuku-chart-v1253-recall-idou",
            "hanjuku-chart-v1254-pursuit-own-yjump",
            "hanjuku-chart-v1255-unowned-recenter-periodic",
            "hanjuku-chart-v1256-event-hold-release",
            "hanjuku-chart-v1258-boss-wave-stale",
            "hanjuku-chart-v1259-stale-wave-defer",
            "hanjuku-chart-v1260-pursuit-skip-stale",
            "hanjuku-chart-v1257-issue-on-seal",
            "hanjuku-chart-v1260-marker-est-tol",
            "hanjuku-chart-v1261-pursuit-skip-stale",
            "hanjuku-chart-v1262-recruit-own-screen",
            "hanjuku-chart-v1263-scroll-arrow",
            "hanjuku-chart-v1264-pursuit-pick-escape",
            "hanjuku-chart-v1265-resume-unknown",
            "hanjuku-chart-v1266-pursuit-suspend",
            "hanjuku-chart-v1267-pursuit-stale-cell",
            "hanjuku-chart-v1268-pursuit-lead",
            "hanjuku-chart-v1269-password-sweep",
            "hanjuku-chart-v1270-house-scroll-arrow",
            "hanjuku-chart-v1271-boss-ambush-track",
            "hanjuku-chart-v1272-house-marker-hint",
            "hanjuku-chart-v1273-ambush-contact",
            "hanjuku-chart-v1274-boss-jump-moves",
            "hanjuku-chart-v1275-ambush-wait",
            "hanjuku-chart-v1276-interim-failed-skip",
            "hanjuku-chart-v1277-unit-world",
            "hanjuku-chart-v1278-audit-unconfirmed",
            "hanjuku-chart-v1279-dense-boss-track",
            "hanjuku-chart-v1280-pursuit-origin-cell",
            "hanjuku-chart-v1281-unconfirmed-rearm",
            "hanjuku-chart-v1282-no-ambush-wait",
            "hanjuku-chart-v1283-boss-jump-64",
            "hanjuku-chart-v1284-pursuit-6h",
            "hanjuku-chart-v1285-boss-panel-kit",
            "hanjuku-chart-v1286-contact-pos",
            "hanjuku-chart-v1287-friendly-fire",
            "hanjuku-chart-v1288-revert-friendly-fire-guard",
            "hanjuku-chart-v1290-frozen-boss-aim",
            "hanjuku-chart-v1290-boss-unit-contact",
            "hanjuku-chart-v1291-gjump-absent",
            "hanjuku-chart-v1293-chikujou-refusal-cache",
            "hanjuku-chart-v1294-gjump-skip-map",
            "hanjuku-chart-v1295-chikujou-orch-refused",
            "hanjuku-chart-v1296-boss-panel-hp",
            "hanjuku-chart-v1297-clear-stale-general-override",
            "hanjuku-chart-v1298-arrival-probe-incoming",
            "hanjuku-chart-v1299-yjump-overshoot-damping",
            "hanjuku-chart-v1300-boss-seimeitai-balmung",
            "hanjuku-chart-v1301-gjump-pursuit-isolation",
            "hanjuku-chart-v1303-pursuit-cliff-detour",
            "hanjuku-chart-v1304-recall-picker-yroute",
            "hanjuku-chart-v1305-recovery-dead-proof",
            "hanjuku-chart-v1306-world-cursor-blue-g-priority",
            "hanjuku-chart-v1307-event-duel-no-menu",
            "hanjuku-chart-v1308-boss-wave-arrival-probe",
            "hanjuku-chart-v1309-cliff-detour-yview-origin",
            "hanjuku-chart-v1310-card-zero-live-stock",
            "hanjuku-chart-v1311-cattlemyu-stock-reuse",
            "hanjuku-chart-v1312-defense-no-stale-cards",
            "hanjuku-chart-v1313-camp-recheck-idou-dest",
            "hanjuku-chart-v1326-picker-from-menu",
            "hanjuku-chart-v1320-camp-body-retry-keep",
            "hanjuku-chart-v1319-castle-verify-paged",
            "hanjuku-chart-v1318-strong-stock-opener",
            "hanjuku-chart-v1317-post-month-task-yield",
            "hanjuku-chart-v1316-card-scroll-speed",
            "hanjuku-chart-v1158-progress-regress",
            "hanjuku-chart-v1161-refill-collapse",
            "hanjuku-chart-v1160-chapter-probe-field",
            "hanjuku-chart-v1020-recall-giveup",
            "hanjuku-chart-v1021-plan-invalid-source",
            "hanjuku-chart-v1041-egg-receipt-presence",
            "hanjuku-chart-v1043-recall-picker-evidence",
            "hanjuku-chart-v1045-battle-menu-cursor-nudge",
            "hanjuku-chart-v1100-defense-egg-menu-kit",
            "hanjuku-chart-v1101-relay-over-visible",
            "hanjuku-chart-v1327-no-move-reaim",
            "hanjuku-chart-v1328-recall-jump-skip",
            "hanjuku-chart-v1329-hold-limit-bisect",
            "hanjuku-chart-v1330-blind-nav-release",
            "hanjuku-chart-v1331-egg-repair-disabled",
            "hanjuku-chart-v1332-camp-issue",
            "hanjuku-chart-v1333-sortie-issue",
            "hanjuku-chart-v1334-recall-roofs-yjump",
            "hanjuku-chart-v1335-battle-resource-issue",
            "hanjuku-chart-v1337-road-stalemate",
            "hanjuku-chart-v1338-camp-abandon",
            "hanjuku-chart-v1340-whitehouse-south-gate",
            "hanjuku-chart-v1339-boss-first",
            "hanjuku-chart-v1341-boss-no-onehit",
            "hanjuku-chart-v1342-fort-picker-from-menu",
            "hanjuku-chart-v1343-ch10-wh-wall-detour",
            "hanjuku-chart-v1342-onehit-soldiers",
            "hanjuku-chart-v1344-ch9-recall-cliff-fort",
            "hanjuku-chart-v1345-unconfirmed-overdue-relaunch",
            "hanjuku-chart-v1343-planned-busy-partial",
            "hanjuku-chart-v1347-chikujou-issue",
            "hanjuku-chart-v1354-card-announce-evidence",
            "hanjuku-chart-v1348-summon-scroll-batch",
            "hanjuku-chart-v1349-card-panel-scroll-arrows",
            "hanjuku-chart-v1350-recall-dispatched",
                "hanjuku-chart-v1351-duel-dim-mash",
                "hanjuku-chart-v1352-password-measured-order",
            "hanjuku-chart-v1355-math-corner",
            "hanjuku-chart-v1356-scan-floor-idle-cap",
            "hanjuku-chart-v1352-card-ledger-diff",
            "hanjuku-chart-v1357-card-ledger-census",
            "hanjuku-chart-v1358-boss-month-issue",
            "hanjuku-chart-v1365-chikujou-list-limit",
            "hanjuku-chart-v1366-summon-scroll-rearm",
            "hanjuku-chart-v1369-egg-quote-owned",
            "hanjuku-chart-v1371-launch-interrupted-battle",
            "hanjuku-chart-v1360-spend-resources-before-retreat",
            "hanjuku-chart-v1362-camp-recall-ch2",
            "hanjuku-chart-v1363-chikujou-at-month-end",
            "hanjuku-chart-v1367-camp-arrival-timeout",
            "hanjuku-chart-v1370-chikujou-tried-ledger",
            "hanjuku-chart-v1372-card-census-owner-title",
            "hanjuku-chart-v1373-egg-receipt-settle",
            "hanjuku-chart-v1374-rich-merchant-entry",
            "hanjuku-chart-v1375-boss-dispatch-guarantee",
            "hanjuku-chart-v1376-unconfirmed-sortie-forget",
            "hanjuku-chart-v1377-recall-kikan-issue",
            "hanjuku-chart-v1378-corner-stall-issue",
            "hanjuku-chart-v1379-battle-menu-issue",
            "hanjuku-chart-v1380-sortie-cancel-retry",
            "hanjuku-chart-v1381-sortie-cards-issue",
            "hanjuku-chart-v1382-merchant-defer-buy-record",
            "hanjuku-chart-v1383-ch4-boss-stale-roster",
            "hanjuku-chart-v1384-empty-card-list-nanimomottenai",
            "hanjuku-chart-v1385-spend-card-before-retreat",
            "hanjuku-chart-v1386-missing-card-not-remaining",
            "hanjuku-chart-v1387-recall-arrival-confirm",
            "hanjuku-chart-v1388-crying-egg-battle-menu",
            "hanjuku-chart-v1389-idou-y-route-recall-hold",
            "hanjuku-chart-v1392-dispatch-starve-measure",
            "hanjuku-chart-v1572-sortie-picker-resume",
            "hanjuku-chart-v1574-audit-reissue-dedupe",
            "hanjuku-chart-v1393-roster-due-consume",
            "hanjuku-chart-v1397-recall-map-hold",
            "hanjuku-chart-v1398-egg-retry-on-hp-loss",
            "hanjuku-chart-v1399-recall-map-hold",
            "hanjuku-chart-v1445-early-resource-rescue",
            "hanjuku-chart-v1446-password-measured-order",
            "hanjuku-chart-v1446-boss-companion-wait-bound",
            "hanjuku-chart-v1447-password-measured-order",
            "hanjuku-chart-v1448-auto-carry-safe-card",
            "hanjuku-chart-v1449-chikujou-hold-note",
            "hanjuku-chart-v1450-attack-route-revalidation",
            "hanjuku-chart-v1450-password-dispatch",
            "hanjuku-chart-v1451-defense-wait-probe",
            "hanjuku-chart-v1452-battle-card-row-evidence",
            "hanjuku-chart-v1453-attack-route-revalidation",
            "hanjuku-chart-v1452-password-hold",
            "hanjuku-chart-v1453-okunote-unclassified",
            "hanjuku-chart-v1454-sortie-card-type",
            "hanjuku-chart-v1455-password-in-game-retry",
            "hanjuku-chart-v1456-live-boss-sortie-audit",
            "hanjuku-chart-v1456-password-phrase-ocr",
            "hanjuku-chart-v1457-empty-kit-cancel",
            "hanjuku-chart-v1458-merchant-mickey-priority",
            "hanjuku-chart-v1459-merchant-listed-unknown",
            "hanjuku-chart-v1461-survival-unconfirmed-ledger",
            "hanjuku-chart-v1460-retreat-unclassified-export",
            "hanjuku-chart-v1460-password-entered-field",
            "hanjuku-chart-v1461-melee-only-ugokazaru",
            "hanjuku-chart-v1462-status-panel-owner-guard",
            "hanjuku-chart-v1465-unowned-screen-review-guards",
            "hanjuku-chart-v1464-verified-month-blind-nav",
            "hanjuku-chart-v1463-battle-menu-scrolled-bottom",
            "hanjuku-chart-v1464-status-panel-owner-followups",
            "hanjuku-chart-v1466-status-panel-owner-name",
            "hanjuku-chart-v1467-status-panel-owner-unreadable-egg",
            "hanjuku-chart-v1470-interim-order-purpose",
            "hanjuku-chart-v1457-interim-order-failure-purpose",
            "hanjuku-chart-v1468-battle-menu-bounded-episode",
            "hanjuku-chart-v1469-recall-yjump-goal",
            "hanjuku-chart-v1470-ch4-site-bounded-wait",
            "hanjuku-chart-v1471-roster-due-probe",
            "hanjuku-chart-v1473-hidden-season-site-priority",
            "hanjuku-chart-v1474-departure-request-ownership",
            "hanjuku-chart-v1476-site-cursor-shape",
            "hanjuku-chart-v1480-ch4-boss-dispatch",
            "hanjuku-chart-v1478-site-nearest-source",
            "hanjuku-chart-v1472-status-panel-owner-unreadable-skip",
            "hanjuku-chart-v1477-boss-camp-recall",
            "hanjuku-chart-v1483-ch12-boss-staging",
            "hanjuku-chart-v1484-clear-ending-corner-end",
            "hanjuku-chart-v1485-locked-boss-activation",
            "hanjuku-chart-v1485-camp-watch-hint-identity",
            "hanjuku-chart-v1486-locked-boss-activation",
            "hanjuku-chart-v1486-ch4-southern-kings",
            "hanjuku-chart-v1484-sortie-kit-evidence-confidence",
            "hanjuku-chart-v1487-ch4-southern-kings",
            "hanjuku-chart-v1488-discharge-last-general",
            "hanjuku-chart-v1488-summon-card-without-egg",
            "hanjuku-chart-v1489-discharge-last-general",
            "hanjuku-chart-v1490-fort-recall-picker-owner-bounded",
            "hanjuku-chart-v1491-card-abandon-retreat-ban",
            "hanjuku-chart-v1492-boss-only-card-miss-eligibility",

            "hanjuku-chart-v1493-card-open-bounded",
            "hanjuku-chart-v1494-card-open-bounded-audit",
            "hanjuku-chart-v1493-recall-scene-covered-dispatch",
            "hanjuku-chart-v1495-recall-scene-covered-dispatch-audit",
            "hanjuku-chart-v1496-card-open-limit",
            "hanjuku-chart-v1497-boss-audit-live-sortie-defer",
            "hanjuku-chart-v1493-interim-order-purpose",
            "hanjuku-chart-v1494-boss-audit-live-sortie-defer",
            "hanjuku-chart-v1498-recall-battle-mode-lost",
            "hanjuku-chart-v1499-adjusted-stock-fallback",
            "hanjuku-chart-v1500-retreat-cards-unclassified",
            "hanjuku-chart-v1500-boss-wave-stock-cards",
            "hanjuku-chart-v1502-ch10-approach",
            "hanjuku-chart-v1503-battle-loss-unclassified",
            "hanjuku-chart-v1504-ch10-approach",
            "hanjuku-chart-v1505-egg-race-cards",
            "hanjuku-chart-v1506-hp1-nonboss-resource-hold",
            "hanjuku-chart-v1507-verified-month-blind-nav",
            "hanjuku-chart-v1508-score-pressure",
            "hanjuku-chart-v1509-card-at-hp1-audit",
            "hanjuku-chart-v1510-status-panel-close",
            "hanjuku-chart-v1510-live-march-status",
            "hanjuku-chart-v1511-status-panel-close",
            "hanjuku-chart-v1512-attack-route-revalidation",
            "hanjuku-chart-v1513-duel-decline-funded",
            "hanjuku-chart-v1514-ch4-site-orders-steady",
            "hanjuku-chart-v1515-monster-menu-total-cap",
            "hanjuku-chart-v1517-ch4-site-orders-steady",
            "hanjuku-chart-v1518-card-purchase-priority",
            "hanjuku-chart-v1519-card-ledger-all-kinds",
            "hanjuku-chart-v1520-summon-card-flow-hold",
            "hanjuku-chart-v1521-stall-60s-issue",
            "hanjuku-chart-v1522-summon-battle-carried-card",
            "hanjuku-chart-v1523-egg-choice-strongest",
            "hanjuku-chart-v1524-defense-cards-unusable",
            "hanjuku-chart-v1525-sortie-cards-eligible",
            "hanjuku-chart-v1527-audit-card-drop",
            "hanjuku-chart-v1528-card-list-unconfirmed-evidence",
            "hanjuku-chart-v1530-boss-card-unused-issue",
            "hanjuku-chart-v1531-boss-card-detect",
            "hanjuku-chart-v1532-sortie-cancel-state",
            "hanjuku-chart-v1534-shop-reenter-limit",
            "hanjuku-chart-v1535-shop-reenter-limit",
            "hanjuku-chart-v1537-egg-available-battle",
            "hanjuku-chart-v1538-cards-left-plan-fallback",
            "hanjuku-chart-v1539-shop-loop-issue",
            "hanjuku-chart-v1540-egg-white-latch",
            "hanjuku-chart-v1541-filer-failure-visible",
            "hanjuku-chart-v1533-egg-unused-measured",
            "hanjuku-chart-v1529-owned-target-settle",
            "hanjuku-chart-v1542-unconfirmed-march-end-reopen",
            "hanjuku-chart-v1544-egg-ledger-loss-option-b",
            "hanjuku-chart-v1545-egg-menu-escape",
            "hanjuku-chart-v1546-cards-left-sortie-fallback",
            "hanjuku-chart-v1548-victory-menu-hold",
            "hanjuku-chart-v1549-victory-menu-hold",
            "hanjuku-chart-v1550-camp-dispatch-receipt",
            "hanjuku-chart-v1551-boss-month-phase-guard",
            "hanjuku-chart-v1553-chapter-end-save",
            "hanjuku-chart-v1554-chapter-end-save",
            "hanjuku-chart-v1556-boss-dispatch-recovery",
            "hanjuku-chart-v1557-order-start-proof",
            "hanjuku-chart-v1560-residual-card-evidence",
            "hanjuku-chart-v1558-game-over-issue",
            "hanjuku-chart-v1561-camp-resend-scene-reset",
            "hanjuku-chart-v1562-duel-accept-evidence",
            "hanjuku-chart-v1562-ch9-road-and-boss-efficiency",
            "hanjuku-chart-v1563-speedrun-corner",
            "hanjuku-chart-v1564-speedrun-corner",
            "hanjuku-chart-v1565-camp-recall-dome-text-hold",
            "hanjuku-chart-v1566-egg-attempt-retry",
            "hanjuku-chart-v1567-sortie-launch-priority",
            "hanjuku-chart-v1552-chapter-end-save-accept",
            "hanjuku-chart-v1552-ch9-sortie-speed",
            "hanjuku-chart-v1559-selected-card-interruption",
            "hanjuku-chart-v1567-sortie-panel-occluded",
            "hanjuku-chart-v1568-launch-priority-house",
            "hanjuku-chart-v1569-chikujou-scan",
            "hanjuku-chart-v1570-launch-priority-start",
            "hanjuku-chart-v1571-duel-melee-only",
            "hanjuku-chart-v1573-recall-preempt",
            "hanjuku-chart-v1574-clear-ending-scene-scan",
            "hanjuku-chart-v1575-ch9-ambush-x-offset",
            "hanjuku-chart-v1576-commentary-desumasu",
            "hanjuku-chart-v1577-stale-wave-fresh-cell",
            "hanjuku-chart-v1578-chikujou-defer-bounded",
            "hanjuku-chart-v1579-move-leg-once",
            "hanjuku-chart-v1580-depleted-source",
            "hanjuku-chart-v1581-move-arrival-observed",
            "hanjuku-chart-v1582-ch1-blocked-legs",
            "hanjuku-chart-v1583-month-sub-budget",
            "hanjuku-chart-v1582-mechanical-boss-purpose",
            "hanjuku-chart-v1583-ch9-cavalry-and-ch12-keep-three",
            "hanjuku-chart-v1583-card-miss-evidence",
            "hanjuku-chart-v1584-stepless-card-ledger",
            
            "hanjuku-chart-v1585-card-row-unread",
            "hanjuku-chart-v1587-sortie-launch-latch",
            "hanjuku-chart-v1586-corridor-probe-count",
            "hanjuku-chart-v1586-no-card-refusal",
            "hanjuku-chart-v1587-no-card-refusal",
            "hanjuku-chart-v1588-corridor-probe-count",
            "hanjuku-chart-v1589-ch9-no-horse-ch12-three",
            "hanjuku-chart-v1590-evicted-boss-order-retired",
            "hanjuku-chart-v1591-clear-sortie-launch-latch",
            "hanjuku-chart-v1592-unreadable-card-loop",
            "hanjuku-chart-v1593-unreadable-card-source",
            "hanjuku-chart-v1594-boss-no-start",
            "hanjuku-chart-v1595-boss-order-recovery",
            "hanjuku-chart-v1598-boss-move-retry",
            "hanjuku-chart-v1599-boss-move-retry",
            "hanjuku-chart-v1600-ch4-boss-not-direct",
            "hanjuku-chart-v1601-sortie-identity",
            "hanjuku-chart-v1602-sortie-fail-identity",
            "hanjuku-chart-v1605-retreat-card-flow",
            "hanjuku-chart-v1606-normal-general-card-spend",
            "hanjuku-chart-v1607-chikujou-scan-inner",
            "hanjuku-chart-v1609-normal-loss-no-refusal",
            "hanjuku-chart-v1612-month-floor-dispatch",
            "hanjuku-chart-v1613-general-loss-card-spend",
            "hanjuku-chart-v1614-boss-last-general-escape",
            "hanjuku-chart-v1615-boss-egg-audit",
            "hanjuku-chart-v1616-fort-deferral-requeue",
            "hanjuku-chart-v1617-frontline-refill",
            "hanjuku-chart-v1618-chikujou-defer-resume",
            "hanjuku-chart-v1619-boss-entry-seed",
            "hanjuku-chart-v1620-boss-entry-seed-review",
            "hanjuku-chart-v1628-general-loop-permanent",
            "hanjuku-chart-v1629-general-jump-confirmed-absence",
            "hanjuku-chart-v1632-merchant-unbought-issue-body",
            "hanjuku-chart-v1640-summon-egg-reselect",
            "hanjuku-chart-v1659-flow-session-enums",
            "hanjuku-chart-v1648-menu-and-egg-loss-review",
            "hanjuku-chart-v1653-recall-stage-ownership",
            "hanjuku-chart-v1651-sortie-lifecycle-enum",
            "hanjuku-chart-v1646-blind-a-reviewed-decision",
            "hanjuku-chart-v1639-soldier-wait-plan",
            "hanjuku-chart-v1650-house-phase-enum",
            "hanjuku-chart-v1634-broken-egg-not-loss",
            "hanjuku-chart-v1655-camp-abandon-flow-summary",
            "hanjuku-chart-v1657-merchant-payroll-budget",
            "hanjuku-chart-v1658-hub-first-launch-priority",
            "hanjuku-chart-v1660-recall-stage-ownership",
            "hanjuku-chart-v1671-cursor-diagonal-feedback",
            "hanjuku-chart-v1680-stall-battle-counts",
            "hanjuku-chart-v1690-castle-jump-unlisted",
            "hanjuku-chart-v1696-cardless-escalation",
            "hanjuku-chart-v1695-diag-frame-staleness",
            "hanjuku-chart-v1699-wave-sortie-3way",
            "hanjuku-chart-v1701-dying-egg-priority",
            "hanjuku-chart-v1707-general-list-press-ceiling",
            "hanjuku-chart-v1708-unreadable-block-order-hold",
            "hanjuku-chart-v1709-month-menu-unowned-exit",
            "hanjuku-chart-v1710-card-unreadable-hold",
            "hanjuku-chart-v1711-card-unreadable-depart-record",
            "hanjuku-chart-v1712-unowned-exit-outranks-house",
            "hanjuku-chart-v1713-month-dialog-voicing-advance",
            "hanjuku-chart-v1714-unowned-escape-blink-pair",
            "hanjuku-chart-v1715-battle-panel-egg-evidence",
            "hanjuku-chart-v1716-spent-panel-egg-gray",
            "hanjuku-chart-v1717-conserved-panel-egg-order",
            "hanjuku-chart-v1718-panel-egg-zero-wins",
            "hanjuku-chart-v1719-unreadable-melee-power",
            "hanjuku-chart-v1720-yield-requeue-unpaid-month-sub",
            "hanjuku-chart-v1721-unreadable-command-open-expiry",
            "hanjuku-chart-v1722-ally-hp0-unreadable-recheck",
            "hanjuku-chart-v1723-chikujou-abort-scroll-state",
            "hanjuku-chart-v1724-chikujou-yield-requeue",
            "hanjuku-chart-v1725-payment-confirm-yield-guard",
            "hanjuku-chart-v1726-front-roster-walk",
            "hanjuku-chart-v1727-scan-cursor-restore",
            "hanjuku-chart-v1728-front-mass-release",
            "hanjuku-chart-v1729-scan-continuation",
            "hanjuku-chart-v1730-mass-release-scope",
            "hanjuku-chart-v1731-missing-card-egg-rescue",
            "hanjuku-chart-v1732-front-attack-before-probes",
            "hanjuku-chart-v1732-speedrun-front-attack-before-probes",
            "hanjuku-chart-v1733-discharge-wage-arithmetic",
            "hanjuku-chart-v1733-speedrun-discharge-wage-arithmetic",
            "hanjuku-chart-v1736-trade-guard-lease",
            "hanjuku-chart-v1736-speedrun-trade-guard-lease",
            "hanjuku-chart-v1738-recruit-cash-floor-60",
            "hanjuku-chart-v1738-speedrun-recruit-cash-floor-60",
            "hanjuku-chart-v1739-survival-egg-first",
            "hanjuku-chart-v1739-speedrun-survival-egg-first",
            "hanjuku-chart-v1740-month-status-refill-replan",
            "hanjuku-chart-v1740-speedrun-month-status-refill-replan",
            "hanjuku-chart-v1741-month-scan-notice-owner",
            "hanjuku-chart-v1741-speedrun-month-scan-notice-owner",
            "hanjuku-chart-v1742-roster-launch-miss-clear",
            "hanjuku-chart-v1742-speedrun-roster-launch-miss-clear",
            "hanjuku-chart-v1743-transit-status-continue",
            "hanjuku-chart-v1743-speedrun-transit-status-continue",
            "hanjuku-chart-v1744-recruit-intro-resume",
            "hanjuku-chart-v1744-speedrun-recruit-intro-resume",
            "hanjuku-chart-v1745-egg-availability-order",
            "hanjuku-chart-v1745-speedrun-egg-availability-order",
            "hanjuku-chart-v1746-low-army-unaffordable-repair",
            "hanjuku-chart-v1746-speedrun-low-army-unaffordable-repair",
            "hanjuku-chart-v1747-trade-guard-yesno-consume",
            "hanjuku-chart-v1747-speedrun-trade-guard-yesno-consume",
            "hanjuku-chart-v1748-ch1-boss-routing",
            "hanjuku-chart-v1748-speedrun-ch1-boss-routing",
            "hanjuku-chart-v1749-nonboss-boss-only-cards",
            "hanjuku-chart-v1749-speedrun-nonboss-boss-only-cards",
            "hanjuku-chart-v1753-stale-garrison-probe",
            "hanjuku-chart-v1753-speedrun-stale-garrison-probe",
            "hanjuku-chart-v1760-mechanical-boss-order-reuse",
            "hanjuku-chart-v1760-speedrun-mechanical-boss-order-reuse",
            "hanjuku-chart-v1757-okunote-melee-conserve",
            "hanjuku-chart-v1757-speedrun-okunote-melee-conserve",
            "hanjuku-chart-v1762-unknown-hold-single-a",
            "hanjuku-chart-v1762-speedrun-unknown-hold-single-a",
            "hanjuku-chart-v1767-camp-recall-yroute-cursor",
            "hanjuku-chart-v1767-speedrun-camp-recall-yroute-cursor",
            "hanjuku-chart-v1773-hero-melee-trade-loss",
            "hanjuku-chart-v1773-speedrun-hero-melee-trade-loss",
            "hanjuku-chart-v1774-corridor-move-batch",
            "hanjuku-chart-v1774-speedrun-corridor-move-batch",
            "hanjuku-chart-v1775-menu-terminal-review",
            "hanjuku-chart-v1775-speedrun-menu-terminal-review",
            "hanjuku-chart-v1763-confirmed-month-sub-yield",
            "hanjuku-chart-v1763-speedrun-confirmed-month-sub-yield",
            "hanjuku-chart-v1776-month-sub-exit-row",
            "hanjuku-chart-v1776-speedrun-month-sub-exit-row",
            "hanjuku-chart-v1777-chikujou-decline-continue",
            "hanjuku-chart-v1777-speedrun-chikujou-decline-continue",
            "hanjuku-chart-v1778-all-priority-bargains",
            "hanjuku-chart-v1778-speedrun-all-priority-bargains",
            "hanjuku-chart-v1779-no-enemy-hp-finish",
            "hanjuku-chart-v1779-speedrun-no-enemy-hp-finish",
            "hanjuku-chart-v1781-ch2-guron-boss-block",
            "hanjuku-chart-v1781-speedrun-ch2-guron-boss-block",
            "hanjuku-chart-v1782-bargain-necessities",
            "hanjuku-chart-v1782-speedrun-bargain-necessities",
            "hanjuku-chart-v1783-arrival-wait-release",
            "hanjuku-chart-v1783-speedrun-arrival-wait-release",
            "hanjuku-chart-v1784-field-summon-dialogue",
            "hanjuku-chart-v1784-speedrun-field-summon-dialogue",
            "hanjuku-chart-v1785-precached-broken-recall",
            "hanjuku-chart-v1785-speedrun-precached-broken-recall",
            "hanjuku-chart-v1786-phantom-campaign-rearm",
            "hanjuku-chart-v1786-speedrun-phantom-campaign-rearm",
            "hanjuku-chart-v1788-summon-dialogue-receipt",
            "hanjuku-chart-v1788-speedrun-summon-dialogue-receipt",
            "hanjuku-chart-v1788-summon-dialogue-receipt",
            "hanjuku-chart-v1788-speedrun-summon-dialogue-receipt",
            "hanjuku-chart-v1787-unrevealed-card-audit",
            "hanjuku-chart-v1787-speedrun-unrevealed-card-audit",
            "hanjuku-chart-v1789-phantom-observed-age",
            "hanjuku-chart-v1789-speedrun-phantom-observed-age",
            "hanjuku-chart-v1790-active-wave-zero-audit",
            "hanjuku-chart-v1790-speedrun-active-wave-zero-audit",
            "hanjuku-chart-v1791-stale-sortie-cancel-audit",
            "hanjuku-chart-v1791-speedrun-stale-sortie-cancel-audit",
            "hanjuku-chart-v1792-boss-summon-audit",
            "hanjuku-chart-v1792-speedrun-boss-summon-audit",
            "hanjuku-chart-v1793-boss-unknown-roster-recovery",
            "hanjuku-chart-v1793-speedrun-boss-unknown-roster-recovery",
            "hanjuku-chart-v1794-card-retry-effect-confirm",
            "hanjuku-chart-v1794-speedrun-card-retry-effect-confirm",
            "hanjuku-chart-v1795-boss-entry-paced-dialogue",
            "hanjuku-chart-v1795-speedrun-boss-entry-paced-dialogue",
            "hanjuku-chart-v1796-boss-entry-egg-ledger-reconcile",
            "hanjuku-chart-v1797-menu-hidden-card-rescue",
            "hanjuku-chart-v1797-speedrun-menu-hidden-card-rescue",
            "hanjuku-chart-v1798-boss-wave-spacing-audit",
            "hanjuku-chart-v1798-speedrun-boss-wave-spacing-audit",
            "hanjuku-chart-v1799-boss-no-source-audit",
            "hanjuku-chart-v1799-speedrun-boss-no-source-audit",
            "hanjuku-chart-v1800-successor-month-scan-hold",
            "hanjuku-chart-v1800-speedrun-successor-month-scan-hold",
            "hanjuku-chart-v1801-boss-entry-resource-labels",
            "hanjuku-chart-v1801-speedrun-boss-entry-resource-labels",
            "hanjuku-chart-v1802-balloon-inflate-cap",
            "hanjuku-chart-v1803-retreat-ban-reopen-guard",
            "hanjuku-chart-v1803-speedrun-retreat-ban-reopen-guard",
            "hanjuku-chart-v1804-boss-card-before-egg",
            "hanjuku-chart-v1804-speedrun-boss-card-before-egg",
            "hanjuku-chart-v1805-plain-text-owned-advance",
            "hanjuku-chart-v1805-speedrun-plain-text-owned-advance",
            "hanjuku-chart-v1806-typewriter-text-advance",
            "hanjuku-chart-v1807-summon-egg-unavailable-latch",
            "hanjuku-chart-v1808-summon-scene-forced-answer",
            "hanjuku-chart-v1809-no-sacrifice-autocarry",
            "hanjuku-chart-v1809-speedrun-no-sacrifice-autocarry",
            "hanjuku-chart-v1810-auto-carry-usable-cards",
            "hanjuku-chart-v1810-speedrun-auto-carry-usable-cards",
            "hanjuku-chart-v1811-event-merchant-reentry",
            "hanjuku-chart-v1811-speedrun-event-merchant-reentry",
            "hanjuku-chart-v1813-bugstorm-eggless-monster",
            "hanjuku-chart-v1814-boss-egg-bugstorm",
            "hanjuku-chart-v1814-speedrun-boss-egg-bugstorm",
            "hanjuku-chart-v1815-boss-carry-priority",
            "hanjuku-chart-v1816-cards-empty-latch",
            "hanjuku-chart-v1817-progress-stall-battle-outcome",
            "hanjuku-chart-v1818-survival-menu-unread",
            "hanjuku-chart-v1819-merchant-surplus-necessity",
            "hanjuku-chart-v1819-speedrun-merchant-surplus-necessity",
            "hanjuku-chart-v1820-attack-win-progress",
            "hanjuku-chart-v1820-speedrun-attack-win-progress",
            "hanjuku-chart-v1821-open-merchant-queue",
            "hanjuku-chart-v1821-speedrun-open-merchant-queue",
            "hanjuku-chart-v1822-ep9-ide-boss-sortie",
            "hanjuku-chart-v1822-speedrun-ep9-ide-boss-sortie",
            "hanjuku-chart-v1823-boss-card-preference",
            "hanjuku-chart-v1823-speedrun-boss-card-preference",
            "hanjuku-chart-v1824-mechanical-plan-no-reject",
            "hanjuku-chart-v1824-speedrun-mechanical-plan-no-reject",
            "hanjuku-chart-v1825-select-voids-source-check",
            "hanjuku-chart-v1825-speedrun-select-voids-source-check",
            "hanjuku-chart-v1826-stale-front-roster-reread",
            "hanjuku-chart-v1826-speedrun-stale-front-roster-reread",
            "hanjuku-chart-v1827-reread-stays-on-source",
            "hanjuku-chart-v1827-speedrun-reread-stays-on-source",
            "hanjuku-chart-v1829-corridor-boss-stays-at-end",
            "hanjuku-chart-v1829-speedrun-corridor-boss-stays-at-end",
            "hanjuku-chart-v1831-ch9-ambush-right",
            "hanjuku-chart-v1831-speedrun-ch9-ambush-right",
            "hanjuku-chart-v1832-shop-list-header-filter",
            "hanjuku-chart-v1832-speedrun-shop-list-header-filter",
            "hanjuku-chart-v1833-corridor-home-owned-audit",
            "hanjuku-chart-v1838-boss-launch-audit-evidence",
            "hanjuku-chart-v1838-speedrun-boss-launch-audit-evidence",
            "hanjuku-chart-v1839-empty-card-list-audit",
            "hanjuku-chart-v1839-speedrun-empty-card-list-audit",
            "hanjuku-chart-v1835-camp-target-shift-lock",
            "hanjuku-chart-v1837-merchant-review-followup",
            "hanjuku-chart-v1837-speedrun-merchant-review-followup",
            "hanjuku-chart-v1840-confirmed-card-kit-spent",
            "hanjuku-chart-v1840-speedrun-confirmed-card-kit-spent",
            "hanjuku-chart-v1841-ch9-boss-x-offset",
            "hanjuku-chart-v1841-speedrun-ch9-boss-x-offset",
            "hanjuku-chart-v1842-diag-map-movement",
            "hanjuku-chart-v1842-speedrun-diag-map-movement",
            "hanjuku-chart-v1843-opening-control-order",
            "hanjuku-chart-v1843-speedrun-opening-control-order",
            "hanjuku-chart-v1844-okunote-effect-text",
            "hanjuku-chart-v1844-speedrun-okunote-effect-text",
            "hanjuku-chart-v1845-card-refusal-retired",
            "hanjuku-chart-v1845-speedrun-card-refusal-retired",
            "hanjuku-chart-v1846-chapter-card-price-ceiling",
            "hanjuku-chart-v1846-speedrun-chapter-card-price-ceiling",
            "hanjuku-chart-v1847-ch10-direct-boss-gather",
            "hanjuku-chart-v1847-speedrun-ch10-direct-boss-gather",
            "hanjuku-chart-v1848-post-month-roster-reopen",
            "hanjuku-chart-v1849-egg-pending-settled",
            "hanjuku-chart-v1849-speedrun-egg-pending-settled",
            "hanjuku-chart-v1850-confused-egg-menu",
            "hanjuku-chart-v1851-sortie-interrupt-unsent",
            "hanjuku-chart-v1851-speedrun-sortie-interrupt-unsent",
            "hanjuku-chart-v1852-road-attack-win-progress",
            "hanjuku-chart-v1852-speedrun-road-attack-win-progress",
            "hanjuku-chart-v1853-confused-red-message",
            "hanjuku-chart-v1855-ch10-boss-two-sources",
            "hanjuku-chart-v1856-carry-priority-healing",
            "hanjuku-chart-v1856-speedrun-carry-priority-healing",
            "hanjuku-chart-v1857-egg-resummon-block",
            "hanjuku-chart-v1858-hero-only-retreat",
            "hanjuku-chart-v1859-nebaneba-grey-egg-menu",
            "hanjuku-chart-v1860-monster-enemy-cursor-hold",
            "hanjuku-chart-v1861-target-owner-mismatch",
            "hanjuku-chart-v1862-arrival-probe-menu-owner",
            "hanjuku-chart-v1863-roster-next-stray-menu",
            "hanjuku-chart-v1864-launched-kit-leftover",
            "hanjuku-chart-v1865-recall-yes-no-release",
            "hanjuku-chart-v1866-summon-plain-menu",
            "hanjuku-chart-v1867-summon-card-priority",
            "hanjuku-chart-v1869-status-attack-only",
            "hanjuku-chart-v1870-summon-box-generic",
            "hanjuku-chart-v1871-camp-abandon-receipt",
            "hanjuku-chart-v1872-gold-enemy-castle",
            "hanjuku-chart-v1873-card-chain-unconfirmed",
            "hanjuku-chart-v1874-white-egg-open-hold",
            "hanjuku-chart-v1875-card-open-per-card",
            "hanjuku-chart-v1876-progress-live-march-defer",
            "hanjuku-chart-v1876-speedrun-progress-live-march-defer",
            "hanjuku-chart-v1877-card-select-torn-header",
            "hanjuku-chart-v1877-speedrun-card-select-torn-header",
            "hanjuku-chart-v1878-chapter12-blocked-legs",
            "hanjuku-chart-v1879-retake-owner-mismatch",
            "hanjuku-chart-v1880-elabel-fighter-strength",
            "hanjuku-chart-v1881-ch12-staging-heliopolis",
            "hanjuku-chart-v1882-progress-launch-prep",
            "hanjuku-chart-v1883-egg-menu-retry",
            "hanjuku-chart-v1884-menu-open-grace",
            "hanjuku-chart-v1885-hero-castle-surplus",
            "hanjuku-chart-v1886-card-damage-receipt",
            "hanjuku-chart-v1887-card-census-unblock",
            "hanjuku-chart-v1888-ch12-staging-direct",
            "hanjuku-chart-v1889-card-open-transition",
            "hanjuku-chart-v1890-command-open-retry",
            "hanjuku-chart-v1891-petrified-mono-knight",
            "hanjuku-chart-v1892-spawned-boss-parallel",
            "hanjuku-chart-v1893-merchant-random-prices",
            "hanjuku-chart-v1894-pending-enemy-command",
            "hanjuku-chart-v1895-boss-egg-row-evidence",
            "hanjuku-chart-v1896-enemy-transform-egg",
            "hanjuku-chart-v1897-holding-limit-attribution",
            "hanjuku-chart-v1898-general-jump-battle-yield",
            "hanjuku-chart-v1899-trade-song-prose-advance",
            "hanjuku-chart-v1900-boss-entry-attribution",
            "hanjuku-chart-v1901-spaced-general-roster",
            "hanjuku-chart-v1902-no-hero-final-boss",
            "hanjuku-chart-v1903-hero-only-boss-no-issue",
            "hanjuku-chart-v1904-hero-attack-chapter-guard",
            "hanjuku-chart-v1905-hero-chapter-hubs",
            "hanjuku-chart-v1906-strong-retreat-permission",
            "hanjuku-chart-v1907-sortie-strength-order",
            "hanjuku-chart-v1908-starter-full-scan",
            "hanjuku-chart-v1909-monster-soldier-damage",
            "hanjuku-chart-v1910-egg-list-yield-close",
            "hanjuku-chart-v1911-monster-attack-scoring",
            "hanjuku-chart-v1912-monster-soldier-clipped-scan",
            "hanjuku-chart-v1913-resource-menu-opportunity",
            "hanjuku-chart-v1914-boss-terminal-window-close",
            "hanjuku-chart-v1915-boss-entry-spent-cards",
            "hanjuku-chart-v1916-source-probe-menu-ownership",
            "hanjuku-chart-v1917-successor-egg-evidence",
            "hanjuku-chart-v1918-boss-card-after-egg-stage",
            "hanjuku-chart-v1919-progress-live-unowned-target",
            "hanjuku-chart-v1920-boss-card-egg-priority",
            "hanjuku-chart-v1921-boss-overdue-relaunch",
            "hanjuku-chart-v1922-parallel-boss-entry",
            "hanjuku-chart-v1923-critical-open-melee",
            "hanjuku-chart-v1924-card-retry-copy",
            "hanjuku-chart-v1925-chapter-transition-progress",
            "hanjuku-chart-v1926-dying-egg-preempts-cardflow",
            "hanjuku-chart-v1927-unreadable-card-flow-melee",
            "hanjuku-chart-v1927-speedrun-unreadable-card-flow-melee",
            "hanjuku-chart-v1928-entry-launch-card-open",
            "hanjuku-chart-v1928-speedrun-entry-launch-card-open",
            "hanjuku-chart-v1929-unreadable-card-block",
            "hanjuku-chart-v1929-speedrun-unreadable-card-block",
            "hanjuku-chart-v1930-successor-empty-cards",
            "hanjuku-chart-v1931-critical-open-retry",
            "hanjuku-chart-v1932-merchant-deferred-replan",
            "hanjuku-chart-v1933-pre-scene-picker-close",
            "hanjuku-chart-v1934-dying-egg-open-retry",
            "hanjuku-chart-v1935-critical-card-open-retry",
            "hanjuku-chart-v1936-card-copy-reconcile",
            "hanjuku-chart-v1937-corridor-hero-restore",
            "hanjuku-chart-v1938-summon-card-press",
            "hanjuku-chart-v1939-ch6-boss-entry-cell",
            "hanjuku-chart-v1940-card-census-stale-sortie",
            "hanjuku-chart-v1941-ch9-boss-orbit-wall-relay",
            "hanjuku-chart-v1942-sortie-card-return-ledger",
            "hanjuku-chart-v1943-favard-egg-capture",
            "hanjuku-chart-v1944-egg-capture-boss-route-cattlemu",
            "hanjuku-chart-v1945-ch10-whitehouse-boss-cell",
            "hanjuku-chart-v1946-ch10-whitehouse-camp-relay",
            "hanjuku-chart-v1947-monster-general-attack-lock",
            "hanjuku-chart-v1948-monster-instant-death-measured-zero",
            "hanjuku-chart-v1949-monster-status-repeat-latch",
            "hanjuku-chart-v1950-ch10-boss-armamoon-only",
            "hanjuku-chart-v1951-ch10-relay-camp-audit-exemption",
            "hanjuku-chart-v1952-retreat-recheck-recall-goal",
            "hanjuku-chart-v1953-dome-battle-recall-hold",
            "hanjuku-chart-v1954-boss-entry-hold-kit-recovery",
            "hanjuku-chart-v1955-move-staging-grace",
            "hanjuku-chart-v1956-egg-last-resort-resummon",
            "hanjuku-chart-v1957-dropper-transform-owner",
            "hanjuku-chart-v1958-command-open-priority",
            "hanjuku-chart-v1959-reserved-dropper-open",
            "hanjuku-chart-v1960-burst-window-rescue",
            "hanjuku-chart-v1961-recall-menu-egg-evidence",
            "hanjuku-chart-v1962-defense-battle-stall-clock",
            "hanjuku-chart-v1963-ch12-terrain-line-legs",
            "hanjuku-chart-v1964-fort-status-recovery",
            "hanjuku-chart-v1966-monster-soldier-pool",
            "hanjuku-chart-v1967-normal-sortie-kit",
            "hanjuku-chart-v1968-ch12-front-push",
            "hanjuku-chart-v1969-egg-recheck-remainder",
            "hanjuku-chart-v1970-own-egg-denial-opening",
            "hanjuku-chart-v1971-retreat-open-critical-melee",
            "hanjuku-chart-v1972-fort-status-return-order",
            "hanjuku-chart-v1973-okunote-summon-stall",
            "hanjuku-chart-v1974-dying-egg-rescue",
            "hanjuku-chart-v1975-single-digit-eggless-melee",
            "hanjuku-chart-v1976-yjump-progress-grace",
            "hanjuku-chart-v1977-yjump-near-zone",
            "hanjuku-chart-v1978-align-progress-limit",
            "hanjuku-chart-v1979-periodic-war-story",
            "hanjuku-chart-v1980-survival-cumulative-latch",
            "hanjuku-chart-v1981-card-combat-return",
            "hanjuku-chart-v1982-yield-startable-only",
            "hanjuku-chart-v1983-boss-hold-tick-expiry",
            "hanjuku-chart-v1984-hero-hub-partial-proof",
            "hanjuku-chart-v1985-hero-hub-pending-replan",
            "hanjuku-chart-v1986-continuous-attack-resource-check",
            "hanjuku-chart-v1987-chikujou-before-merchant",
            "hanjuku-chart-v1989-spaced-name-successor",
            "hanjuku-chart-v1990-camp-recall-y-view-nearest",
            "hanjuku-chart-v1991-ch12-home-roster-union",
            "hanjuku-chart-v1992-occlusion-read-log",
            "hanjuku-chart-v1993-occlusion-context",
            "hanjuku-chart-v1994-roster-probe-loop-guard",
            "hanjuku-chart-v1995-menu-open-retry",
            "hanjuku-chart-v1996-pending-open-clock",
            "hanjuku-chart-v1997-open-pending-priority",
            "hanjuku-chart-v1998-voicing-context-match",
            "hanjuku-chart-v1999-capture-aftermath-log",
            "hanjuku-chart-v2000-ch12-boss-cell-east",
            "hanjuku-chart-v2001-transition-frame-log",
            "hanjuku-chart-v2002-card-return-audit",
            "hanjuku-chart-v2003-boss-window-guard",
            "hanjuku-chart-v2004-boss-window-choice-guard",
            "hanjuku-chart-v2005-summon-reconcile-copy-count",
            "hanjuku-chart-v2006-card-actor-audit",
            "hanjuku-chart-v2007-ch12-home-hub-gather",
            "hanjuku-chart-v2008-ch12-boss-wram-cell",
            "hanjuku-chart-v2009-boss-probe-unfix",
            "hanjuku-chart-v2010-ch12-relay-via-home",
            "hanjuku-chart-v2011-chikujou-scan-carry",
            "hanjuku-chart-v2012-stale-camp-pre-recall",
            "hanjuku-chart-v2013-boss-source-castle-jump",
            "hanjuku-chart-v2014-progress-boss-entry",
            "hanjuku-chart-v2015-recruit-boss-captured",
            "hanjuku-chart-v2016-unlisted-source-replan",
            "hanjuku-chart-v2017-castle-jump-retry-window",
            "hanjuku-chart-v2018-last-resort-resummon-turns",
            "hanjuku-chart-v2019-boss-castle-not-captured",
            "hanjuku-chart-v2021-okunote-defense-only",
            "hanjuku-chart-v2022-clear-reflection",
            "hanjuku-chart-v2023-periodic-military-style",
            "hanjuku-chart-v2024-duel-decline-guard",
            "hanjuku-chart-v2025-terminal-recap-scope",
            "hanjuku-chart-v2026-early-economy",
            "hanjuku-chart-v2027-early-interim-order",
            "hanjuku-chart-v2028-clear-detect-gate",
            "hanjuku-chart-v2029-map-coarse-navigation",
            "hanjuku-chart-v2030-dedupe-evidence-reads",
            "hanjuku-chart-v2031-terminal-transition-metrics",
            "hanjuku-chart-v2032-early-guard-free",
            "hanjuku-chart-v2032-speedrun-early-guard-free",
            "hanjuku-chart-v2033-fast-observation",
            "hanjuku-chart-v2033-speedrun-fast-observation",
            "hanjuku-chart-v2034-hero-hub-unread",
            "hanjuku-chart-v2034-speedrun-hero-hub-unread",
            "hanjuku-chart-v2035-roster-batch-read",
            "hanjuku-chart-v2035-speedrun-roster-batch-read",
            "hanjuku-chart-v2036-egg-confirmed-resummon",
            "hanjuku-chart-v2036-speedrun-egg-confirmed-resummon",
            "hanjuku-chart-v2037-card-carry-audit",
            "hanjuku-chart-v2037-speedrun-card-carry-audit",
            "hanjuku-chart-v2038-sortie-audit-windows",
            "hanjuku-chart-v2038-speedrun-sortie-audit-windows",
            "hanjuku-chart-v2039-siege-replan-clock",
            "hanjuku-chart-v2039-speedrun-siege-replan-clock",
            "hanjuku-chart-v2040-singleton-zero-evidence",
            "hanjuku-chart-v2040-speedrun-singleton-zero-evidence",
            "hanjuku-chart-v2041-spare-cash-recruit-batch",
            "hanjuku-chart-v2041-speedrun-spare-cash-recruit-batch",
            "hanjuku-chart-v2042-boss-after-egg-card",
            "hanjuku-chart-v2043-post-egg-card-priority",
            "hanjuku-chart-v2043-speedrun-post-egg-card-priority",
            "hanjuku-chart-v2044-instant-death-over-status",
            "hanjuku-chart-v2044-speedrun-instant-death-over-status",
            "hanjuku-chart-v2045-camp-world-recall",
            "hanjuku-chart-v2045-speedrun-camp-world-recall",
            "hanjuku-chart-v2046-home-relay-guard",
            "hanjuku-chart-v2046-speedrun-home-relay-guard",
            "hanjuku-chart-v2047-launch-order-audit",
            "hanjuku-chart-v2047-speedrun-launch-order-audit",
            "hanjuku-chart-v2048-ch3-singleton-sortie",
            "hanjuku-chart-v2048-speedrun-ch3-singleton-sortie",
            "hanjuku-chart-v2049-a-hold-fast-forward",
            "hanjuku-chart-v2049-speedrun-a-hold-fast-forward",
            "hanjuku-chart-v2050-postmonth-sortie-menu",
            "hanjuku-chart-v2050-mickmee-carry-fill",
            "hanjuku-chart-v2050-speedrun-mickmee-carry-fill",
            "hanjuku-chart-v2051-strong-card-after-pick",
            "hanjuku-chart-v2051-speedrun-strong-card-after-pick",
            "hanjuku-chart-v2052-carry-scan-fastpath",
            "hanjuku-chart-v2052-speedrun-carry-scan-fastpath",
            "hanjuku-chart-v2056-egg-overlay-data",
            "hanjuku-chart-v2056-speedrun-egg-overlay-data",
            "hanjuku-chart-v2053-ch4-hub-mihirgian",
            "hanjuku-chart-v2053-speedrun-ch4-hub-mihirgian",
            "hanjuku-chart-v2054-ch4-hub-victoria",
            "hanjuku-chart-v2054-speedrun-ch4-hub-victoria",
            "hanjuku-chart-v2055-strong-cards-fill",
            "hanjuku-chart-v2055-speedrun-strong-cards-fill",
            "hanjuku-chart-v2057-critical-egg-opening",
            "hanjuku-chart-v2057-speedrun-critical-egg-opening",
            "hanjuku-chart-v2059-battle-ahold",
            "hanjuku-chart-v2059-speedrun-battle-ahold",
            "hanjuku-chart-v2060-ch4-blocked-legs",
            "hanjuku-chart-v2060-speedrun-ch4-blocked-legs",
            "hanjuku-chart-v2061-summon-overlay-watch",
            "hanjuku-chart-v2061-speedrun-summon-overlay-watch",
            "hanjuku-chart-v2062-empty-summon-dialogue",
            "hanjuku-chart-v2063-battle-overlay-live",
            "hanjuku-chart-v2064-post-egg-critical-open",
            "hanjuku-chart-v2064-speedrun-post-egg-critical-open",
            "hanjuku-chart-v2065-ch6-boss-cell-up",
            "hanjuku-chart-v2066-ch6-boss-cell-fixed",
            "hanjuku-chart-v2067-ch6-boss-cell-anchor",
            "hanjuku-chart-v2068-menu-confirm-tempo",
            "hanjuku-chart-v2069-chapter-start-recruit",
            "hanjuku-chart-v2070-wait-retry-tempo",
            "hanjuku-chart-v2071-launch-roster-wait",
            "hanjuku-chart-v2073-launch-card-stock",
            "hanjuku-chart-v2074-card-up-receipt",
            "hanjuku-chart-v2075-frost-baby-lone-general",
            "hanjuku-chart-v2076-recruit-dance-receipt",
            "hanjuku-chart-v2077-zombie-card-melee",
            "hanjuku-chart-v2078-post-egg-recheck",
            "hanjuku-chart-v2079-post-egg-finished",
            "hanjuku-chart-v2080-card-pending-retry",
            "hanjuku-chart-v2081-boss-text-hold",
            "hanjuku-chart-v2082-unconfirmed-move-purpose",
            "hanjuku-chart-v2083-nav-target-evidence",
            "hanjuku-chart-v2084-departure-trace-tap",
            "hanjuku-chart-v2085-merchant-catalogue-scan",
            "hanjuku-chart-v2086-duel-ch7-decline",
            "hanjuku-chart-v2087-frost-lone-babuu",
            "hanjuku-chart-v2088-ch9-camp-wave-recall",
            "hanjuku-chart-v2089-ch9-wave-scan-rescue",
            "hanjuku-chart-v2090-battle-open-receipt",
            "hanjuku-chart-v2091-erabel-picker-panels",
            "hanjuku-chart-v2092-hero-select-menu-retry",
            "hanjuku-chart-v2093-egg-summon-white-reset",
            "hanjuku-chart-v2094-card-advantage-conserve",
            "hanjuku-chart-v2095-egg-ritual-colour-drift",
            "hanjuku-chart-v2096-critical-open-retry",
            "hanjuku-chart-v2097-thought-zero-egg-hold",
            "hanjuku-chart-v2098-unreadable-critical-open",
            "hanjuku-chart-v2099-duel-event-context",
            "hanjuku-chart-v2100-eggdrop-card-before-egg",
            "hanjuku-chart-v2101-boss-entry-actor-fallback",
            "hanjuku-chart-v2102-boss-entry-month-pause",
            "hanjuku-chart-v2103-defense-kit-open-transition",
            "hanjuku-chart-v2104-move-target-snapshot",
            "hanjuku-chart-v2105-hero-singleton-probe",
            "hanjuku-chart-v2106-active-plan-dialogue-advance",
            "hanjuku-chart-v2107-restock-empty-kit",
            "hanjuku-chart-v2111-autocarry-empty-diagnosis",
            "hanjuku-chart-v2112-command-open-kind-trace",
            "hanjuku-chart-v2113-input-silence-owners",
            "hanjuku-chart-v2114-selector-input-trace",
            "hanjuku-chart-v2115-concert-b-rearm",
            "hanjuku-chart-v2116-merchant-calibrated-batch",
            "hanjuku-chart-v2117-merchant-sequential-cursor",
            "hanjuku-chart-v2118-egg-lastresort-gates",
            "hanjuku-chart-v2119-sortie-cards-anachron-stock",
            "hanjuku-chart-v2120-battle-stale-text-expiry",
            "hanjuku-chart-v2121-merchant-wrap-scan",
            "hanjuku-chart-v2122-status-digit-failclosed",
            "hanjuku-chart-v2123-boss-scan-starvation-yield",
            "hanjuku-chart-v2124-country-page1-fingerprint-json",
            "hanjuku-chart-v2125-chapter7-duel-guard",
            "hanjuku-chart-v2126-opening-b-preempt",
            "hanjuku-chart-v2127-stall-silence-projection",
            "hanjuku-chart-v2128-preempt-zero-read-hp",
            "hanjuku-chart-v2129-sortie-cancel-castle-timing",
            "hanjuku-chart-v2130-fragile-thought-zero-egg",
            "hanjuku-chart-v2131-post-egg-terminal-guard",
            "hanjuku-chart-v2132-monthly-scan-battle-pending-yield",
            "hanjuku-chart-v2133-strong-general-egg-repair",
            "hanjuku-chart-v2134-visible-egg-choice-overrides-stale-empty",
            "hanjuku-chart-v2135-egg-positive-release-log",
            "hanjuku-chart-v2136-readable-egg-choice-releases-orphan",
            "hanjuku-chart-v2137-survival-unavailable-gate-log",
            "hanjuku-chart-v2138-staging-keeps-unread-roster",
            "hanjuku-chart-v2139-opening-panel-battle-record",
            "hanjuku-chart-v2140-camp-recall-owns-its-screens",
            "hanjuku-chart-v2141-camp-status-transition-wait",
            "hanjuku-chart-v2142-readable-egg-battle-releases-orphan",
            "hanjuku-chart-v2143-repeat-attack-defender-side",
            "hanjuku-chart-v2144-staging-needs-whole-roster",
            "hanjuku-chart-v2145-fast-forward-after-okunote",
            "hanjuku-chart-v2146-strong-egg-repair-runs",
            "hanjuku-chart-v2147-boss-wave-after-retake",
            "hanjuku-chart-v2148-summon-scene-without-battle",
            "hanjuku-chart-v2149-sortie-between-monthly-tasks",
            "hanjuku-chart-v2150-month-status-kept",
            "hanjuku-chart-v2151-boss-staging-resumes",
            "hanjuku-chart-v2153-house-own-cell",
            "hanjuku-chart-v2154-hold-contested-castles",
            "hanjuku-chart-v2155-yes-no-cede",
            "hanjuku-chart-v2156-unbought-census-state",
            "hanjuku-chart-v2157-recruit-page-turns",
            "hanjuku-chart-v2158-summon-turn-hold",
            "hanjuku-chart-v2160-hold-until-command",
            "hanjuku-chart-v2161-lethal-card-first",
            "hanjuku-chart-v2162-house-trip-kept",
            "hanjuku-chart-v2163-egg-picker-rising",
            "hanjuku-chart-v2164-recall-finds-castle",
            "hanjuku-chart-v2165-no-okunote-when-ahead",
            "hanjuku-chart-v2166-sortie-favard-first",
            "hanjuku-chart-v2168-opening-menu-hold",
            "hanjuku-chart-v2172-cursor-one-hold",
            "hanjuku-chart-v2169-ch9-no-egg-repair",
            "hanjuku-chart-v2171-protect-exclusions",
            "hanjuku-chart-v2174-camp-recall-evidence",
            "hanjuku-chart-v2159-dark-eggman-melee",
            "hanjuku-chart-v2167-audit-previous-month",
            "hanjuku-chart-v2108-source-probe-negative",
            "hanjuku-chart-v2109-review-followups",
            "hanjuku-chart-v2110-textless-dialogue-advance",

            "hanjuku-chart-v1828-corridor-boss-source-audit",
            "hanjuku-chart-v1828-speedrun-corridor-boss-source-audit",
            "hanjuku-chart-v1830-escape-preempted-terminal",
            "hanjuku-chart-v1830-speedrun-escape-preempted-terminal",
            "hanjuku-chart-v1706-soldier-receipt-settle",
            "hanjuku-chart-v1691-card-unclassified-bound",
            "hanjuku-chart-v1692-sortie-walk-inflight",
            "hanjuku-chart-v1693-order-blocker-record",
            "hanjuku-chart-v1694-order-starve-normal-yield",
            "hanjuku-chart-v1697-general-list-batch-scan",
            "hanjuku-chart-v1698-chikujou-unverified-hold",
            "hanjuku-chart-v1700-battle-card-proactive",
            "hanjuku-chart-v1701-launch-latch-offscreen",
            "hanjuku-chart-v1702-castle-menu-observe",
            "hanjuku-chart-v1702-unconfirmed-kit-depart",
            "hanjuku-chart-v1703-worn-opening-resources",
            "hanjuku-chart-v1703-unconfirmed-kit-depart",
            "hanjuku-chart-v1704-unconfirmed-kit-depart",
            "hanjuku-chart-v1705-dying-egg-priority",
            "hanjuku-chart-v1688-camp-first-month",
            "hanjuku-chart-v1689-camp-recall-arrival-track",
            "hanjuku-chart-v1683-chikujou-scan-evidence",
            "hanjuku-chart-v1684-chikujou-unseen-ledger",
            "hanjuku-chart-v1686-diag-frames-newest",
            "hanjuku-chart-v1681-chikujou-frames",
            "hanjuku-chart-v1682-chapter8-relay-staging",
            "hanjuku-chart-v1685-menu-lag-speedup",
            "hanjuku-chart-v1687-card-census-unblock",
            "hanjuku-chart-v1679-stall-months-advanced",
            "hanjuku-chart-v1678-stall-window-progress",
            "hanjuku-chart-v1677-battle-start-hp-unread",
            "hanjuku-chart-v1675-resume-close-bound",
            "hanjuku-chart-v1673-month-yield-dispatch",
            "hanjuku-chart-v1672-chapter8-blocked-legs",
            "hanjuku-chart-v1669-burst-pinch-resend",
            "hanjuku-chart-v1668-battle-opening-menu",
            "hanjuku-chart-v1662-camp-receipt-loss",
            "hanjuku-chart-v1664-menu-batch-diag-nav",
            "hanjuku-chart-v1661-corridor-cardless-wave",
            "hanjuku-chart-v1663-egg-loss-card-signature",
            "hanjuku-chart-v1647-egg-unavailable-menu-proof",
            "hanjuku-chart-v1633-empty-card-select-zero-stock",
            "hanjuku-chart-v1645-chikujou-sortie-deferred",
            "hanjuku-chart-v1621-boss-entry-seed-survival",
            "hanjuku-chart-v1622-recall-dispatch-owner",
            "hanjuku-chart-v1623-recall-y-jump-no-resend",
            "hanjuku-chart-v1624-progress-stall-issue",
            "hanjuku-chart-v1625-bounded-roster-retry",
            "hanjuku-chart-v1626-card-purchase-path",
            "hanjuku-chart-v1627-general-loop-diag",
            "hanjuku-chart-v1628-progress-stall-hardening",
            "hanjuku-chart-v1555-spend-eggs-and-cards",
            "hanjuku-chart-v1606-ch4-boss-source-reach",
            "hanjuku-chart-v1607-chikujou-noncontiguous",
            "hanjuku-chart-v1608-recall-y-recovery",
            "hanjuku-chart-v1610-general-list-recovery",
            "hanjuku-chart-v1611-sortie-floor-priority",
            "hanjuku-chart-v1611-card-block-month-window",
            "hanjuku-chart-v1601-comment-strategy",
            "hanjuku-chart-v1602-sortie-identity",
            "hanjuku-chart-v1605-boss-egg-unread",
            "hanjuku-chart-v1597-chikujou-defer-reason",
            "hanjuku-chart-v1598-egg-row-scroll",
            "hanjuku-chart-v1596-chikujou-deferral-skip",
            "hanjuku-chart-v1594-chikujou-hold-receipt",
            "hanjuku-chart-v1596-boss-card-retreat-residual",
            "hanjuku-chart-v1592-boss-source-consolidation",
            "hanjuku-chart-v1586-announce-interrupt-settle",
            "hanjuku-chart-v1590-boss-sole-starved-break",
            "hanjuku-chart-v1575-ch9-cliff-camp-recall",
            "hanjuku-chart-v1576-stale-wave-fresh-cell",
            "hanjuku-chart-v1577-boss-redirect-y-jump",
            "hanjuku-chart-v1547-victory-menu-advance",
            "hanjuku-chart-v1547-ch11-boss-gateway",
            "hanjuku-chart-v1543-summon-card-rearm-hold",
            "hanjuku-chart-v1544-egg-menu-escape",
            "hanjuku-chart-v1546-recall-dispatch-receipt",
            "hanjuku-chart-v1501-retreat-cards-unclassified",
            "hanjuku-chart-v1478-departure-request-ownership",
            "hanjuku-chart-v1481-boss-camp-recall-followup",
            "hanjuku-chart-v1482-departure-request-ownership",
            "hanjuku-chart-v1402-sortie-audit-confidence",
            "hanjuku-chart-v1403-boss-phase-scan-defer",
            "hanjuku-chart-v1404-defense-egg-rescue",
            "hanjuku-chart-v1405-boss-partial-garrison",
            "hanjuku-chart-v1408-boss-companion-partial-roster",
            "hanjuku-chart-v1409-audit-hp-floor-numeric",
            "hanjuku-chart-v1410-battle-loss-cooldown",
            "hanjuku-chart-v1415-merchant-strong-first",
            "hanjuku-chart-v1416-card-miss-after-use",
            "hanjuku-chart-v1417-stall-refresh",
            "hanjuku-chart-v1418-spend-next-card",
            "hanjuku-chart-v1419-hero-move-backoff",
            "hanjuku-chart-v1420-chikujou-reserve-check",
            "hanjuku-chart-v1421-critical-card-spend",
            "hanjuku-chart-v1422-ch9-oshiroga-aim",
            "hanjuku-chart-v1423-ch9-hero-front",
            "hanjuku-chart-v1424-ch9-oshiroga-up",
            "hanjuku-chart-v1424-sortie-measured-kit",
            "hanjuku-chart-v1425-zombie-melee",
            "hanjuku-chart-v1426-ch9-oshiroga-up",
            "hanjuku-chart-v1427-sortie-cell-placement",
            "hanjuku-chart-v1428-defense-summon-okunote-retry",
            "hanjuku-chart-v1429-final-jelly-shout",
            "hanjuku-chart-v1430-sortie-measured-kit",
            "hanjuku-chart-v1431-boss-companion-timeout",
            "hanjuku-chart-v1431-sortie-yjump-after-battle",
            "hanjuku-chart-v1432-boss-companion-timeout",
            "hanjuku-chart-v1433-fort-recall-evidence",
            "hanjuku-chart-v1434-camp-dispatch-evidence",
            "hanjuku-chart-v1435-recall-dispatch-unattributed",
            "hanjuku-chart-v1442-adjusted-plan-stock-cards",
            "hanjuku-chart-v1438-chikujou-castle-width-fold",
            "hanjuku-chart-v1443-boss-companion-stage-timeout",
            "hanjuku-chart-v1444-chikujou-skip-note",
            "hanjuku-chart-v1448-auto-carry-safe-card",
            "hanjuku-chart-v1449-dome-camp-terminal-evidence",
            "hanjuku-chart-v1449-chikujou-hold-note",
            "hanjuku-chart-v1450-attack-route-revalidation",
            "hanjuku-chart-v1451-dome-camp-terminal-evidence",
            "hanjuku-chart-v1450-password-dispatch",
            "hanjuku-chart-v1451-defense-wait-probe",
            "hanjuku-chart-v1452-battle-card-row-evidence",
            "hanjuku-chart-v1440-chikujou-event-text-advance",
            "hanjuku-chart-v1407-boss-wave-march-blocker",
            "hanjuku-chart-v1409-chikujou-affordability-retry",
            "hanjuku-chart-v985-roster-lost",
            "hanjuku-chart-v982-gbox",
            "hanjuku-chart-v984-roster-map-anchor",
            "hanjuku-chart-v864-shop-list-batch",
            "hanjuku-chart-v862-camp-field-move",
            "hanjuku-chart-v852-visible-menu-batches",
            "hanjuku-chart-v560-castle-list-scroll",
            "hanjuku-chart-v561-post-month-repair-status",
            "hanjuku-chart-v501-idle-reanchor",
            "hanjuku-chart-v502-idle-and-roster-joins",
            "hanjuku-chart-v503-month-start-counts",
            "hanjuku-chart-v504-namaste-dialogue",
            "hanjuku-chart-v129-battle-card-progress",
            "hanjuku-chart-v130-summer-cursor-evidence",
            "hanjuku-chart-v131-defense-month-economy",
            "hanjuku-chart-v132-card-damage-gate",
            "hanjuku-chart-v133-measured-egg-fee",
            "hanjuku-chart-v134-month-nav-cursor-guard",
            "hanjuku-chart-v135-month-foreground-state",
            "hanjuku-chart-v136-resource-priority",
            "hanjuku-chart-v137-camp-recheck",
            "hanjuku-chart-v150-summoned-monster-threat",
            "hanjuku-chart-v151-chikujou-scroll",
            "hanjuku-chart-v152-control-melee-followup",
            "hanjuku-chart-v153-visible-castle-levels",
                "hanjuku-chart-v154-nearest-recall",
                "hanjuku-chart-v155-sortie-source-probe",
                "hanjuku-chart-v156-starter-party",
                "hanjuku-chart-v157-eggless-wall-risk",
                "hanjuku-chart-v158-native-starter-pane",
                "hanjuku-chart-v159-egg-recheck-wall-risk",
                "hanjuku-chart-v162-starter-selected-row-cursor",
                "hanjuku-chart-v163-recruit-dialog-eligibility",
                "hanjuku-chart-v164-source-location-recheck",
                "hanjuku-chart-v165-resume-starter-readiness",
                "hanjuku-chart-v166-egg-recovery-receipt",
                "hanjuku-chart-v167-fake-hero-reveal",
                "hanjuku-chart-v1674-serve-worker-250ms",
                "hanjuku-chart-v1676-agent-hot-reload",
                "hanjuku-chart-v1670-launch-confirm-retry",
                "hanjuku-chart-v1672-month-yield-dispatch",
                "hanjuku-chart-v168-general-repair-budget",
                "hanjuku-chart-v169-repair-interruption",
                "hanjuku-chart-v170-chapter-two-boss",
                "hanjuku-chart-v173-resume-sortie-menu", "hanjuku-chart-v174-status-reuse-hero-guard", "hanjuku-chart-v175-combat-aware-force", "hanjuku-chart-v176-individual-egg-recovery", "hanjuku-chart-v177-continuous-chikujou", "hanjuku-chart-v178-native-individual-quote", "hanjuku-chart-v179-soldier-team-reading", "hanjuku-chart-v180-disabled-defense-probe", "hanjuku-chart-v181-merchant-reserve", "hanjuku-chart-v182-recovery-list-return", "hanjuku-chart-v184-ritual-foreground", "hanjuku-chart-v185-layered", "hanjuku-chart-v186-unicorn-layered", "hanjuku-chart-v187-ritual-recitation", "hanjuku-chart-v188-restored-terminal-context", "hanjuku-chart-v189-priest-sprite-dialogue", "hanjuku-chart-v190-bound-sortie-execution", "hanjuku-chart-v191-orphan-battle-menu", "hanjuku-chart-v192-conserved-army-reobserve", "hanjuku-chart-v193-wounded-summoner", "hanjuku-chart-v194-army-count-check", "hanjuku-chart-v195-melee-hp-continuation", "hanjuku-chart-v196-observed-menu-feedback", "hanjuku-chart-v197-unread-battle-force", "hanjuku-chart-v198-retry-exhaust-month-step", "hanjuku-chart-v199-no-hero-substitute", "hanjuku-chart-v200-live-summon-shield", "hanjuku-chart-v201-month-exit-bound", "hanjuku-chart-v202-steady-edition", "hanjuku-chart-v203-current-roster-budget", "hanjuku-chart-v204-observed-monster-alias", "hanjuku-chart-v205-unlocated-successor", "hanjuku-chart-v206-enemy-general-command", "hanjuku-chart-v207-recruit-return-ownership", "hanjuku-chart-v208-control-melee-option", "hanjuku-chart-v209-partial-enemy-command", "hanjuku-chart-v210-zero-army-egg-skip", "hanjuku-chart-v211-naruto-damage-priority", "hanjuku-chart-v212-roster-scroll-end", "hanjuku-chart-v213-unknown-text-boundaries", "hanjuku-chart-v214-trade-choice-safety", "hanjuku-chart-v215-roster-known-members", "hanjuku-chart-v216-roster-selected-name", "hanjuku-chart-v218-egg-before-retreat", "hanjuku-chart-v219-boss-and-army-refill", "hanjuku-chart-v220-finishing-resources",
            "hanjuku-chart-v221-recall-status-proof",
            "hanjuku-chart-v1485-camp-watch-identity-subset"} else None),
        "bot_chart": _project_bot_chart(data.get("bot_chart")),
        "narration": _project_counts(data.get("narration"),
                                     ("enqueued", "delivery_failed", "skipped")),
        "overlay_announcements": _project_counts(data.get("overlay_announcements"),
                                                 ("sent", "failed", "skipped")),
        "chat_announcements": _project_counts(data.get("chat_announcements"),
                                              ("sent", "failed", "skipped")),
        "review": _project_review(data.get("review")),
        "game_audio": _project_game_audio(data.get("game_audio")),
        "hotload": _project_hotload(data.get("hotload")),
    }


_PRESENTATION_FAILURE_STATUSES = frozenset({"viewer_timeout", "viewer_exited"})


def _read_presentation_failure(path):
    """Read and validate a presentation_failure.json file (read-only)."""
    try:
        if path is None or not path.is_file() or path.is_symlink():
            return None
        if path.stat().st_size > 4096:
            return None
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _project_soren91_corner(data, state_dir=None, presentation_failure=None):
    """Meriken/soren91 corner lifecycle plus why its last switch ended.

    The corner keeps the propagated switch error in its own state file. That
    is the only durable evidence for a ``readiness_timeout``: the presenter
    pane dies with its tmux window, so without this the operator sees only
    "failed" and has to reproduce the failure to learn the cause (docich#1221).
    ``switch_status`` stays a fixed enum; the recorded switch error code is a
    bounded token and the detail is redacted and length-capped.

    When the corner is in the interrupted-before-active path (docich#2658) the
    corner state carries no switch error, so the last switch failure is also
    projected from ``presentation_failure.json`` (runtime dir) and/or an
    embedded ``presentation_failure`` dict. Only fixed keys are emitted; unknown
    values become null. Free text, paths and request ids are never exposed.
    """
    entry = _project_corner_state(data)
    status = data.get("switch_status") if isinstance(data, dict) else None
    entry["switch_status"] = (
        status if isinstance(status, str) and status in SWITCH_STATUSES else None
    )
    entry["switch_error_code"] = _bounded_str(
        data.get("last_error_code") if isinstance(data, dict) else None, 64
    )

    # Resolve presentation_failure data from (in order): explicit arg, embedded
    # in data, or the runtime/state directory on disk.
    pf = presentation_failure
    if pf is None and isinstance(data, dict):
        pf = data.get("presentation_failure")
    if pf is None and state_dir is not None:
        state_dir = Path(state_dir)
        # Real writer layout: <state_dir>/runtimes/<runtime_id>/presentation_failure.json
        # (naming.runtime_directory). Enumerate the runtime entries and refuse
        # a symlinked runtime directory *before* descending into it: a glob
        # would follow the directory link and reach outside the runtimes tree.
        # Symlinked files are refused too, and the candidate count is capped.
        candidates = []
        runtimes_dir = state_dir / "runtimes"
        if runtimes_dir.is_dir() and not runtimes_dir.is_symlink():
            for runtime_entry in runtimes_dir.iterdir():
                if runtime_entry.is_symlink() or not runtime_entry.is_dir():
                    continue
                candidates.append(runtime_entry / "presentation_failure.json")
        candidates.sort(key=lambda p: p.stat().st_mtime if p.is_file() else 0.0, reverse=True)
        for candidate in candidates[:32]:
            if candidate.is_symlink():
                continue
            pf = _read_presentation_failure(candidate)
            if pf is not None:
                break

    if not isinstance(pf, dict):
        pf = {}

    pf_status = pf.get("status")
    entry["presentation_failure"] = {
        "status": (
            pf_status if isinstance(pf_status, str)
            and pf_status in _PRESENTATION_FAILURE_STATUSES else None
        ),
        "reason": (
            _bounded_str(pf.get("reason"), 200)
            if isinstance(pf.get("reason"), str) else None
        ),
        "viewer_wait_sec": (
            pf.get("viewer_wait_sec")
            if (isinstance(pf.get("viewer_wait_sec"), int)
                and not isinstance(pf.get("viewer_wait_sec"), bool)
                and pf.get("viewer_wait_sec") > 0) else None
        ),
        "elapsed_s": _finite_number(pf.get("elapsed_s")),
        "viewer_exit_code": (
            pf.get("viewer_exit_code")
            if (isinstance(pf.get("viewer_exit_code"), int)
                and not isinstance(pf.get("viewer_exit_code"), bool)) else None
        ),
    }
    # Flat aliases for callers that expect top-level keys.
    entry["presentation_failure_status"] = entry["presentation_failure"]["status"]
    entry["presentation_failure_reason"] = entry["presentation_failure"]["reason"]
    entry["presentation_failure_viewer_wait_sec"] = entry["presentation_failure"]["viewer_wait_sec"]
    entry["presentation_failure_elapsed_s"] = entry["presentation_failure"]["elapsed_s"]
    entry["presentation_failure_viewer_exit_code"] = entry["presentation_failure"]["viewer_exit_code"]
    return entry


_TSUITATE_SWITCH_ERROR_CODES = frozenset({
    # Fixed GameSwitch ERROR_* values plus Tsuitate's local fallback and the
    # ControlError codes it persists. Never echo a bounded-but-unknown token:
    # arbitrary messages, identifiers or credentials can fit within 64 bytes.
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


_TSUITATE_SETTLE_REFUSALS = frozenset({
    # Fixed vocabulary of the reason the released-owner settle refused once
    # (docich#1992). Only these are published; an unknown string is null.
    "not-failed", "other-owner", "became-active", "canonical-unstable",
    "canonical-busy", "canonical-owns-view", "receipt-open",
})

_RETRO_RESTORING_SETTLE_CODES = frozenset({
    # Fixed vocabulary of why the timer-safe restoring settle could not finish
    # (#4155/#4158/#4159). The restoring-finish-* suffixes are the fixed
    # CornerResult statuses. Only these are published; an unknown string is
    # null.
    "restoring-owner-unverified", "restoring-request-unverified",
    "restoring-finish-unverified", "restoring-finish-pending",
    "restoring-finish-unknown",
    "restoring-finish-queued", "restoring-finish-waiting",
    "restoring-finish-busy", "restoring-finish-accepted",
    "restoring-finish-in_progress", "restoring-finish-stopping",
    "restoring-finish-switching",
})


def _project_tsuitate_corner(data):
    """Expose the persisted failure category, not a new recovery decision.

    The generic last_error_code field intentionally classifies only
    recovery_required. Preserve that contract while making known Tsuitate
    producer codes observable under a separate field (docich#1992). The
    existing last_error preview remains redacted and length-capped; unknown
    codes are null rather than raw state content.

    ``settle_refused_reason`` is the corner's own fixed reason for refusing to
    retire a released failed owner. It exists so a settle that does not fire is
    diagnosable from diagnostics alone instead of needing another guess cycle.
    """
    entry = _project_corner_state(data)
    code = data.get("last_error_code")
    entry["switch_error_code"] = (
        code if isinstance(code, str) and code in _TSUITATE_SWITCH_ERROR_CODES else None
    )
    refusal = data.get("settle_refused_reason")
    # Only a still-failed owner has a meaningful refusal: after the settle (or
    # any other terminal path) retires it, the persisted reason is stale and
    # must not sit next to `interrupted` as if it still applied.
    entry["settle_refused_reason"] = (
        refusal if (entry.get("status") == "failed"
                    and isinstance(refusal, str)
                    and refusal in _TSUITATE_SETTLE_REFUSALS)
        else None
    )
    return entry


def _project_review(value):
    """Bounded 衝立将棋 感想戦 counters: where the facts came from and the kind.

    The narration text, the opponent's name, the move list and the board are
    never projected; only the fixed vocabulary and the move count.
    """
    if not isinstance(value, dict):
        return None
    source = value.get("source")
    kind = value.get("kind")
    failure = value.get("failure")
    boundary = value.get("boundary")
    model_failure = value.get("model_failure")
    moves = value.get("moves")
    return {
        "source": source if source in {"replay", "result-only"} else None,
        "kind": kind if kind in {"ai", "fallback"} else None,
        # Why the public replay was unusable: a fixed code, never a message.
        "failure": failure if failure in {"ok", "read-failed", "verify-failed",
                                          "invalid-color", "invalid-game-id",
                                          "unavailable"} else None,
        # Whether the 感想戦 waited for the shared audio queue's boundary.
        "boundary": boundary if boundary in {"quiet", "timeout", "unavailable",
                                             "skipped"} else None,
        # Why the model prose was not used, when it was not.
        "model_failure": model_failure if model_failure in {
            "none", "unsafe", "gate", "timeout", "rate_limit", "provider",
            "exception"} else None,
        "moves": moves if type(moves) is int and 0 <= moves <= 100000 else None,
    }


def _project_counts(value, keys):
    if not isinstance(value, dict):
        return None
    return {key: _bounded_int(value.get(key)) for key in keys}


def _project_lawsim_counters(data):
    """法案シミュレーター run counters, integers only (#3054).

    ``narration.frames`` is the per-frame scheduling index; the other fields are
    enqueue / delivery / skip / overlay outcome counts. No narration text, bill
    names or other lawsim state leave the state file through this projection.
    """
    return {
        "narration": _project_counts(data.get("narration"),
                                     ("enqueued", "delivery_failed", "skipped", "frames")),
        "overlay_announcements": _project_counts(data.get("overlay_announcements"),
                                                 ("sent", "failed", "skipped")),
    }


def _project_lawsim_status_overlay_hidden_count(data):
    """Count durable OBS status-rail restore obligations without emitting names."""
    value = data.get("status_overlay_hidden_sources")
    if value is None:
        return 0
    if not isinstance(value, list):
        return None
    return min(2, sum(1 for item in value if isinstance(item, str) and item))


# Fixed session-phase vocabulary of the mystery corner case runner
# (src/docich/mystery_corner.py ``_phase_*``). Anything else projects as null.
_MYSTERY_PHASES = frozenset({
    "intro", "investigate", "interrogate", "deduction", "prediction", "reveal",
})
# Room ids are engine-generated ``[a-z0-9_]`` tokens bounded to 32 chars
# (mystery_case ``_short``); suspect indices are small non-negative ints.
_MYSTERY_ROOM_ID = re.compile(r"[a-z0-9_-]{1,32}\Z")
_MYSTERY_MAX_REVEALED = 64
_MYSTERY_LEDGER_FILENAME = "mystery_history.json"
# mystery_participation.MAX_BYTES: the ledger writer refuses payloads above
# this, so a larger file is not a ledger this projection should trust.
_MYSTERY_LEDGER_MAX_BYTES = 256 * 1024
_MYSTERY_LEDGER_OUTCOMES = frozenset({"completed", "failed", "timeout", "aborted"})
# Session ``prediction.status`` is the Helix prediction status verbatim
# (ACTIVE/LOCKED/RESOLVED/CANCELED) or the corner's own "skipped"/"unknown".
_MYSTERY_PREDICTION_STATUSES = frozenset({
    "ACTIVE", "LOCKED", "RESOLVED", "CANCELED", "SKIPPED", "UNKNOWN",
})
# mystery_case.COMMITMENT_PREFIX. The commitment is public from the intro;
# the seed is not until the reveal has completed.
_MYSTERY_COMMITMENT_PREFIX = "docich-mystery-v1"


def _bounded_count(value):
    """Non-negative integer counter; bools, negatives and junk become None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _bounded_seed(value):
    """Case seed bound: 0 <= seed < 2**64 (mystery_case generation rule)."""
    if (isinstance(value, bool) or not isinstance(value, int)
            or not 0 <= value < 2**64):
        return None
    return value


def _project_mystery_commitment(case_version, seed):
    """Public commitment for a valid case identity; otherwise None."""
    if (_bounded_count(case_version) is None or case_version < 1
            or _bounded_seed(seed) is None):
        return None
    payload = f"{_MYSTERY_COMMITMENT_PREFIX}:{case_version}:{seed}"
    return hashlib.sha256(payload.encode()).hexdigest()


def _project_mystery_prediction(value):
    """Poll/prediction outcome summary: fixed enums and bools only.

    ``reason`` free text and predictor identities never leave the state file
    through this projection; only the settlement flags the ledger records.
    """
    if not isinstance(value, dict):
        return None
    status = value.get("status")
    status = status.upper() if isinstance(status, str) else None
    return {
        "status": status if status in _MYSTERY_PREDICTION_STATUSES else None,
        "resolved": (value.get("resolved")
                     if type(value.get("resolved")) is bool else None),
        "hit": value.get("hit") if type(value.get("hit")) is bool else None,
        "hit_by_users": (value.get("hit_by_users")
                         if type(value.get("hit_by_users")) is bool else None),
    }


def _project_mystery_revealed(value, *, rooms):
    """Bounded revealed-room ids or suspect indices; junk items are dropped."""
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:_MYSTERY_MAX_REVEALED]:
        if rooms:
            ok = isinstance(item, str) and _MYSTERY_ROOM_ID.fullmatch(item) is not None
        else:
            ok = (type(item) is int and 0 <= item <= 1000)
        if ok:
            out.append(item)
    return out


def _project_mystery_session(session):
    """The ``session`` block of mystery_corner.json, field by field."""
    if not isinstance(session, dict):
        session = {}
    phase = session.get("phase")
    seed = _bounded_seed(session.get("seed"))
    case_version = _bounded_count(session.get("case_version"))
    reveal_done = (session.get("reveal_done")
                   if type(session.get("reveal_done")) is bool else None)
    return {
        "phase": phase if phase in _MYSTERY_PHASES else None,
        "seed": seed if reveal_done is True else None,
        "commitment": _project_mystery_commitment(case_version, seed),
        "case_version": case_version,
        "polls_held": _bounded_count(session.get("polls_held")),
        "votes_total": _bounded_count(session.get("votes_total")),
        "participants": _bounded_count(session.get("participants")),
        "revealed_rooms": _project_mystery_revealed(
            session.get("revealed_rooms"), rooms=True),
        "revealed_suspects": _project_mystery_revealed(
            session.get("revealed_suspects"), rooms=False),
        "prediction": _project_mystery_prediction(session.get("prediction")),
        "dossier_complete": (session.get("dossier_complete")
                             if type(session.get("dossier_complete")) is bool else None),
        "reveal_done": reveal_done,
    }


def _read_mystery_ledger(state_dir):
    """Read ``mystery_history.json`` read-only; None when absent or untrusted."""
    path = Path(state_dir) / _MYSTERY_LEDGER_FILENAME
    try:
        if not path.is_file() or path.is_symlink():
            return None
        if path.stat().st_size > _MYSTERY_LEDGER_MAX_BYTES:
            return None
    except OSError:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _project_mystery_ledger_entry(value):
    """One run-ledger entry (mystery_participation.record_run shape), bounded."""
    if not isinstance(value, dict):
        return None
    outcome = value.get("outcome")
    end_reason = value.get("end_reason")
    error_code = value.get("error_code")
    commitment = value.get("commitment")
    culprit_index = value.get("culprit_index")
    return {
        "seed": _bounded_seed(value.get("seed")),
        "commitment": (commitment
                       if isinstance(commitment, str)
                       and re.fullmatch(r"[0-9a-f]{64}", commitment) else None),
        "culprit_index": (culprit_index
                          if type(culprit_index) is int
                          and not isinstance(culprit_index, bool)
                          and culprit_index >= 0 else None),
        "started_at": _bounded_time(value.get("started_at")),
        "ended_at": _bounded_time(value.get("ended_at")),
        "outcome": outcome if outcome in _MYSTERY_LEDGER_OUTCOMES else None,
        "participants": _bounded_count(value.get("participants")),
        "votes_total": _bounded_count(value.get("votes_total")),
        "polls": _bounded_count(value.get("polls")),
        "prediction": _project_mystery_prediction(value.get("prediction")),
        "end_reason": (_bounded_str(end_reason, 64)
                       if isinstance(end_reason, str) else None),
        "error_code": (_bounded_str(error_code, 64)
                       if isinstance(error_code, str) else None),
    }


def _project_mystery_corner(data, state_dir):
    """Mystery corner case-session counters plus run-ledger summary (#2494).

    Projects the ``session`` block of ``mystery_corner.json`` — phase, the
    public commitment, engine version, poll/vote/participant counts, revealed
    room/suspect ids, the prediction outcome and the dossier/reveal completion
    flags — and reads ``mystery_history.json`` for ``entry_count`` and a
    bounded ``latest_entry``. The seed itself is projected only after
    ``reveal_done``; before that the commitment is enough to correlate the
    case with the public board without disclosing the answer. This makes poll
    issuance and participation, prediction settlement/refund and
    commitment-checked ledger recording verifiable from diagnostics.

    Viewer identities, case text, poll bodies, announcement/script content and
    narration never leave the state files through this projection, and nothing
    here mutates any file.
    """
    session = data.get("session") if isinstance(data, dict) else None
    out = _project_mystery_session(session)
    ledger = _read_mystery_ledger(state_dir)
    entries = ledger.get("entries") if isinstance(ledger, dict) else None
    entries = entries if isinstance(entries, list) else []
    out["entry_count"] = len(entries)
    out["latest_entry"] = _project_mystery_ledger_entry(entries[-1] if entries else None)
    return out


_GAME_OUTCOMES = frozenset({"win", "loss", "draw", "unknown"})
_GAME_REASONS = frozenset({
    "normal", "checkmate", "stalemate", "resign", "timeout", "foul_limit", "repetition",
    "draw", "aborted", "disconnect", "transport_error", "protocol_error", "storage_error",
    "interrupted", "no_move", "unknown"})
_GAME_CONFIDENCE = frozenset({"verified", "unknown"})
_GAME_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z\Z")


def _project_game_result(value):
    """Settled Tsuitate result, enum by enum. Anything unexpected drops to null."""
    if not isinstance(value, dict):
        return None
    outcome = value.get("outcome")
    reason = value.get("reason")
    confidence = value.get("resultConfidence")
    moves = value.get("moveNumber")
    ended = value.get("endedAt")
    if (outcome not in _GAME_OUTCOMES or reason not in _GAME_REASONS
            or confidence not in _GAME_CONFIDENCE
            or isinstance(moves, bool) or not isinstance(moves, int)
            or not 0 <= moves <= 100000
            or not isinstance(ended, str) or not _GAME_TIME.fullmatch(ended)):
        return None
    return {"outcome": outcome, "reason": reason, "resultConfidence": confidence,
            "moveNumber": moves, "endedAt": ended}


_SINK = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _project_game_audio(value):
    """Per-game stream evidence: status, sink name, volume percents, mute."""
    if not isinstance(value, dict):
        return None
    status = value.get("status")
    streams = []
    for item in (value.get("streams") or [])[:4] if isinstance(value.get("streams"), list) else []:
        if not isinstance(item, dict):
            continue
        percents = item.get("volume_percent")
        streams.append({
            "sink": item.get("sink") if isinstance(item.get("sink"), str) and _SINK.match(item["sink"]) else None,
            "volume_percent": ([p for p in percents if type(p) is int and 0 <= p <= 200][:8]
                               if isinstance(percents, list) else None),
            "mute": item.get("mute") if isinstance(item.get("mute"), bool) else None,
        })
    return {
        "status": status if status in {"applied", "unverified", "no_stream", "pactl_failed", "error"} else None,
        "target_percent": _bounded_int(value.get("target_percent")),
        "streams": streams,
    }


_CHART_STEP = re.compile(r"^[0-9]{1,2}-[A-Za-z0-9]{1,4}$")
_MONTH = re.compile(r"^[0-9]{1,2}-[0-9]{1,2}$")
_VARIANT = re.compile(r"^[a-z_]{1,40}$")


def _project_bot_chart(value):
    """Allowlisted chart-progress counters only (no text, names or reasons)."""
    if not isinstance(value, dict):
        return None
    out = {}
    for key in ("chapter", "orders_launched", "orders_failed", "captured", "wins", "losses",
                "unclassified", "cards_used", "generals_lost", "gold"):
        out[key] = _bounded_int(value.get(key))
    step = value.get("chart_step")
    out["chart_step"] = step if isinstance(step, str) and _CHART_STEP.match(step) else None
    month = value.get("month")
    out["month"] = month if isinstance(month, str) and _MONTH.match(month) else None
    variant = value.get("strategy_variant")
    out["strategy_variant"] = variant if isinstance(variant, str) and _VARIANT.match(variant) else None
    out["name_entered"] = value.get("name_entered") is True
    out["name_matches"] = value.get("name_matches") is True
    return out


FIFO_OPERATIONS = frozenset({"start", "stop", "switch", "restart", "rotate", "recover"})
# The store prunes terminal receipts to 1000, so a full scan of the receipt
# directory stays small; the old 512-file window hid a non-terminal receipt
# that sorted past it (g1163 2026-11-14: the wedge blocked the corner restore
# while the projection reported no pending row). 4096 is the bound that keeps a
# pathological directory from unbounded reads.
FIFO_MAX_RECEIPTS = 4096


def _receipt_age_sec(value, now):
    if not isinstance(value, str) or not value:
        return -1
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return max(0, int(now - parsed.timestamp()))
    except (TypeError, ValueError, OverflowError, OSError):
        return -1


def _receipt_deadline_expired(value, now):
    """Tri-state check for a receipt's optional ISO hard deadline.

    ``hard_deadline_at`` is only present on hard-capped requests; None keeps
    the field distinguishable from a live (False) or elapsed (True) cap.
    """

    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    try:
        return parsed.timestamp() <= now
    except (OverflowError, OSError):
        return None


# Fixed stages a previous-runtime restore can refuse at (mirrors
# game_switch.RESTORE_STAGES). Never free text.
GAME_SWITCH_RESTORE_STAGES = frozenset({
    "unquiesced-runtime", "adapter-unavailable", "singleton-restart-refused",
    "alive-probe-failed", "readiness-failed", "singleton-recheck-failed",
    "agent-restart-failed", "continuation-unproven", "rollback-adapter-failed",
    "rollback-start-failed", "rollback-materialize-failed",
    "rollback-readiness-failed", "rollback-agent-start-failed",
})


def _collect_game_switch_restore(state_dir, now):
    """Fixed-token evidence of the last refused previous-runtime restore."""

    path = Path(state_dir) / "game-switch" / "restore_stage.json"
    present, readable, data = _load_state_file(path)
    entry = {"present": present, "readable": readable, "stage": None, "age_sec": None}
    if not readable or not isinstance(data, dict):
        return entry
    stage = data.get("stage")
    entry["stage"] = stage if isinstance(stage, str) and stage in GAME_SWITCH_RESTORE_STAGES else None
    entry["age_sec"] = _receipt_age_sec(data.get("updated_at"), now)
    return entry


def _collect_game_switch_fifo(state_dir, now):
    """Return a bounded, identity-free view of the durable switch FIFO."""

    directory = Path(state_dir) / "game-switch" / "requests"
    result = {
        "present": False,
        "readable": False,
        "scan_complete": True,
        "receipt_count": 0,
        "queued_count": 0,
        "terminal_count": 0,
        "malformed_count": 0,
        "head": None,
        "pending_count": 0,
        "pending": [],
    }
    try:
        if not directory.is_dir():
            return result
        result["present"] = True
        result["readable"] = True
        paths = sorted(directory.glob("*.json"))
    except OSError:
        result["readable"] = False
        return result
    if len(paths) > FIFO_MAX_RECEIPTS:
        result["scan_complete"] = False
        paths = paths[:FIFO_MAX_RECEIPTS]

    queued = []
    pending = []
    for path in paths:
        present, readable, data = _load_state_file(path)
        if not present or not readable or not isinstance(data, dict):
            result["malformed_count"] += 1
            continue
        result["receipt_count"] += 1
        status = data.get("status")
        if status == "queued":
            queued.append(data)
            result["queued_count"] += 1
        elif status in {"succeeded", "failed", "rolled_back"}:
            result["terminal_count"] += 1
        elif status in {"accepted", "allocating"}:
            # A receipt that never landed makes every later switch refuse with
            # busy (g1163 2026-11-10: an accepted receipt wedged the retro
            # corner restore for days). Project the pending rows so the wedge
            # is visible without the private ledger.
            pending.append(data)

    queued.sort(
        key=lambda item: (
            str(item.get("created_at", "")),
            int(item.get("generation", 0)) if isinstance(item.get("generation"), int) else 0,
        )
    )
    pending.sort(key=lambda item: str(item.get("updated_at", "")))
    if pending:
        result["pending_count"] = len(pending)
        result["pending"] = [
            {
                "status": row.get("status") if row.get("status") in {"accepted", "allocating"} else None,
                "operation": row.get("operation") if row.get("operation") in FIFO_OPERATIONS else None,
                "target": _bounded_str(row.get("target"), 64),
                "generation": row.get("generation")
                if isinstance(row.get("generation"), int) else None,
                "age_sec": _receipt_age_sec(row.get("updated_at"), now),
                # #4356: an accepted receipt left past its hard cap is the
                # wedge the watchdog must terminalize; surface the flag so a
                # stuck one is visible without the private ledger.
                "hard_deadline_expired": _receipt_deadline_expired(
                    row.get("hard_deadline_at"), now
                ),
            }
            for row in pending[:5]
        ]
    if queued:
        head = queued[0]
        operation = head.get("operation")
        result["head"] = {
            "status": "queued",
            "operation": operation if operation in FIFO_OPERATIONS else None,
            "target": _bounded_str(head.get("target"), 64),
            "age_sec": _receipt_age_sec(head.get("created_at"), now),
            "hard_deadline_expired": _receipt_deadline_expired(
                head.get("hard_deadline_at"), now
            ),
        }
    return result


def _collect_paper_improve_status(state_dir, now):
    path = state_dir / "trading" / "paper_improve_status.json"
    present, readable, data = _load_state_file(path)
    entry = {
        "present": present,
        "readable": readable,
        "age_sec": _file_age_sec(path, now),
    }
    if not readable:
        return entry
    progress = _bounded_int(data.get("progress"))
    if progress is not None:
        progress = max(0, min(100, progress))
    changed = data.get("changed") if isinstance(data.get("changed"), bool) else None
    entry.update(
        {
            "status": _bounded_str(data.get("status"), 32),
            "phase": _bounded_str(data.get("phase"), 32),
            "progress": progress,
            "detail": _bounded_str(data.get("detail"), 160),
            "reason_code": _rotation_enum(data.get("reason_code"), PAPER_IMPROVE_REASON_CODES),
            "started_at": _bounded_time(data.get("started_at")),
            "updated_at": _bounded_time(data.get("updated_at")),
            "completed_at": _bounded_time(data.get("completed_at")),
            "changed": changed,
        }
    )
    return entry


def _paper_observed_number(value, *, decimal_string=False, nonnegative=False):
    """Finite diagnostic numbers only; a string can contain no other text."""
    if isinstance(value, str) and decimal_string:
        if (len(value) > 64 or not re.fullmatch(
                r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value)):
            return None
    elif type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(number) or abs(number) > 9007199254740991:
        return None
    return None if nonnegative and number < 0 else number


def _paper_observed_count(value):
    return value if type(value) is int and 0 <= value <= 9007199254740991 else None


def _collect_paper_experiment_evaluation(trading_dir, control, now):
    path = trading_dir / "paper_strategy_evaluation.json"
    present, readable, data = _load_state_file(path)
    entry = {"present": present, "readable": readable, "age_sec": _file_age_sec(path, now)}
    if not readable:
        return entry
    status = _rotation_enum(data.get("status"), PAPER_EVALUATION_STATUSES)
    reason = _rotation_enum(data.get("reason_code"), PAPER_EVALUATION_REASON_CODES)
    matches = None
    if isinstance(control, dict) and isinstance(control.get("experiment_id"), str):
        active_at = _paper_observed_number(control.get("activated_at"), nonnegative=True)
        evaluated_activation = _paper_observed_number(data.get("activated_at"), nonnegative=True)
        matches = bool(
            control["experiment_id"]
            and active_at is not None and evaluated_activation is not None
            and control["experiment_id"] == data.get("experiment_id")
            and control["activated_at"] == data.get("activated_at")
        )
    if matches is False:
        # These separately atomic files can straddle an activation. Never
        # label a different activation's results as the current experiment.
        status, reason = "unavailable", "evaluation_identity_mismatch"
    entry.update(
        status=status, reason_code=reason, matches_active=matches,
        evaluated_at=_paper_observed_number(data.get("evaluated_at"), nonnegative=True),
    )
    usable = status in {"ok", "partial"}
    for key in (
        "closed_sells", "self_entry_closed_sells", "carry_in_closed_sells",
        "mixed_origin_closed_sells", "ignored_unpaired_exits", "open_position_count",
    ):
        entry[key] = _paper_observed_count(data.get(key)) if usable else None
    for key in (
        "realized_pnl_jpy", "self_entry_realized_pnl_jpy", "carry_in_realized_pnl_jpy",
        "profit_factor", "max_realized_drawdown_pct",
    ):
        entry[key] = _paper_observed_number(
            data.get(key), decimal_string=True,
            nonnegative=key in {"profit_factor", "max_realized_drawdown_pct"},
        ) if usable else None
    for key in ("inventory_complete", "promotion_ready"):
        entry[key] = data.get(key) if usable and isinstance(data.get(key), bool) else None
    return entry


def _collect_paper_experiment(state_dir, now):
    """Observe periodic control independently of the end-of-corner AI job."""
    trading_dir = Path(state_dir) / "trading"
    path = trading_dir / "paper_experiment_control.json"
    present, readable, data = _load_state_file(path)
    entry = {"present": present, "readable": readable, "age_sec": _file_age_sec(path, now)}
    if readable:
        entry.update(
            status=_rotation_enum(data.get("status"), PAPER_EXPERIMENT_STATUSES),
            reason_code=_rotation_enum(data.get("reason_code"), PAPER_EXPERIMENT_REASON_CODES),
            entries_allowed=data.get("entries_allowed") if isinstance(data.get("entries_allowed"), bool) else None,
            pending_available=data.get("pending_available") if isinstance(data.get("pending_available"), bool) else None,
            evaluation_status=_rotation_enum(data.get("evaluation_status"), PAPER_EVALUATION_STATUSES),
            open_position_count=_paper_observed_count(data.get("open_position_count")),
            updated_at=_paper_observed_number(data.get("updated_at"), nonnegative=True),
        )
    entry["evaluation"] = _collect_paper_experiment_evaluation(trading_dir, data if readable else None, now)
    return entry


PAPER_SLOT_SYMBOL_RE = re.compile(r"[A-Z0-9]{1,16}/[A-Z0-9]{1,16}")
PAPER_SLOT_DIR_RE = re.compile(r"[A-Z0-9]{1,16}_[A-Z0-9]{1,16}")
PAPER_SLOT_MAX_DIRS = 256
# The production envelope sits ~4.7 KiB under HARD_JSON_BYTES (headroom monitor,
# 2026-11-16); keep this section well under 1 KiB.
PAPER_SLOT_LISTED = 3
PAPER_SLOT_ROTATION_CLOSED_SELLS = 10
PAPER_SLOT_ROTATION_AGE_S = 7 * 86400
PAPER_SLOT_IMPROVE_STATUSES = frozenset({"running", "improved", "skipped", "failed", "dry-run"})
PAPER_SLOT_IMPROVE_REASON_CODES = frozenset({
    "disabled", "daily-limit", "already-running", "ledger-unavailable",
    "slot-layout-invalid", "facts-error", "no-targets", "no-agents",
    "lane-busy", "no-candidate-staged", "slots-error",
}) | PAPER_IMPROVE_REASON_CODES


def _collect_paper_slot(directory, now):
    """One dedicated slot: fixed enums and counts only, never rule text."""
    present, readable, data = _load_state_file(directory / "paper_experiment_control.json")
    entry = {"status": "unknown", "entries_allowed": False, "closed_sells": None, "age_sec": None,
             "reason_code": None, "evaluation_status": None, "open_position_count": None,
             "control_readable": readable}
    if not readable:
        return entry
    activated_at = _paper_observed_number(data.get("activated_at"), nonnegative=True)
    entry.update(
        status=_rotation_enum(data.get("status"), PAPER_EXPERIMENT_STATUSES),
        reason_code=_rotation_enum(data.get("reason_code"), PAPER_EXPERIMENT_REASON_CODES),
        entries_allowed=data.get("entries_allowed") is True,
        evaluation_status=_rotation_enum(data.get("evaluation_status"), PAPER_EVALUATION_STATUSES),
        open_position_count=_paper_observed_count(data.get("open_position_count")),
        age_sec=None if activated_at is None else max(0, int(now - activated_at)),
    )
    evaluation = _collect_paper_experiment_evaluation(directory, data, now)
    if evaluation.get("matches_active") is True:
        entry["closed_sells"] = evaluation.get("closed_sells")
    return entry


def _collect_paper_slots_improve(trading_dir, now):
    path = trading_dir / "paper_improve_slots_status.json"
    present, readable, data = _load_state_file(path)
    entry = {"present": present, "readable": readable, "age_sec": _file_age_sec(path, now)}
    if not readable:
        return entry
    entry.update(
        status=_rotation_enum(data.get("status"), PAPER_SLOT_IMPROVE_STATUSES),
        reason_code=(None if data.get("reason_code") is None
                     else _rotation_enum(data.get("reason_code"), PAPER_SLOT_IMPROVE_REASON_CODES)),
        started_at=_bounded_time(data.get("started_at")),
        completed_at=_bounded_time(data.get("completed_at")),
    )
    for key in ("targets", "calls", "queued", "activated", "rejected", "deferred"):
        entry[key] = _paper_observed_count(data.get(key))
    return entry


def _collect_paper_slots(state_dir, now):
    """Aggregate dedicated per-symbol slots (Issue #3623 §2.9).

    Counts by status plus the few slots nearest rotation; 40+ full entries
    would not fit the diagnostics budget and are not needed to triage.
    """
    trading_dir = Path(state_dir) / "trading"
    root = trading_dir / "slots"
    entry = {"present": root.is_dir(), "slot_count": 0, "invalid_count": 0,
             "status_counts": {}, "entries_allowed_count": 0, "closed_sells_total": 0,
             "nearest_rotation": [],
             "improve": _collect_paper_slots_improve(trading_dir, now)}
    if not entry["present"]:
        return entry
    try:
        children = sorted(root.iterdir())[:PAPER_SLOT_MAX_DIRS]
    except OSError:
        entry["invalid_count"] = None
        return entry
    slots = []
    for child in children:
        if child.is_symlink() or not child.is_dir() or not PAPER_SLOT_DIR_RE.fullmatch(child.name):
            entry["invalid_count"] += 1
            continue
        _, meta_readable, meta = _load_state_file(child / "slot.json")
        symbol = meta.get("symbol") if meta_readable else None
        if (not isinstance(symbol, str) or not PAPER_SLOT_SYMBOL_RE.fullmatch(symbol)
                or symbol.replace("/", "_") != child.name):
            entry["invalid_count"] += 1
            continue
        slot = _collect_paper_slot(child, now)
        slot["symbol"] = symbol
        slots.append(slot)
    counts = {}
    for slot in slots:
        counts[slot["status"]] = counts.get(slot["status"], 0) + 1
    entry["slot_count"] = len(slots)
    entry["status_counts"] = dict(sorted(counts.items()))
    entry["entries_allowed_count"] = sum(1 for slot in slots if slot["entries_allowed"])
    entry["closed_sells_total"] = sum(slot["closed_sells"] or 0 for slot in slots)

    def progress(slot):
        sells = (slot["closed_sells"] or 0) / PAPER_SLOT_ROTATION_CLOSED_SELLS
        age = (slot["age_sec"] or 0) / PAPER_SLOT_ROTATION_AGE_S
        return max(sells, age)

    # Slots that are not trading normally come first, then the nearest rotation.
    ranked = sorted(slots, key=lambda slot: (slot["status"] == "active" and slot["entries_allowed"],
                                             -progress(slot), slot["symbol"]))
    entry["nearest_rotation"] = [
        {key: slot[key] for key in ("symbol", "status", "reason_code", "entries_allowed",
                                    "closed_sells", "age_sec")}
        for slot in ranked[:PAPER_SLOT_LISTED]
    ]
    return entry


def _rotation_policy():
    """Fixed projection of the configured dispatch policy (no secrets).

    Returns (schedule_mode, cooldown_seconds); unknown/unreadable stays None so
    the projection never guesses a policy from stale files.
    """
    try:
        import tomllib

        raw = _read_text_capped(PROD_ROOT / "config" / "docich.soren-live.toml", _PROD_CONFIG_TOML_MAX_CHARS) or ""
        section = tomllib.loads(raw).get("corner_rotation", {})
        if not isinstance(section, dict):
            return None, None
        mode = section.get("schedule_mode", "interval")
        if mode not in {"interval", "queue"}:
            return None, None
        cooldown = section.get("cooldown_hours", 24.0)
        if type(cooldown) not in (int, float) or isinstance(cooldown, bool):
            return None, None
        if not 0 < float(cooldown) <= 24 * 30:
            return None, None
        return mode, float(cooldown) * 3600.0
    except (OSError, ValueError, ImportError):
        return None, None


def _rotation_error_kind(value):
    """Project only the fixed latch category; absent stays None, unknown is unknown."""
    if value is None:
        return None
    if isinstance(value, str) and value in ROTATION_ERROR_KINDS:
        return value
    return "unknown"


def _rotation_excluded_projection(value):
    """Bounded corner-id -> fixed exclusion reason map from the last rotation tick.

    ``CornerRotationManager._eligible()`` persists why each catalog corner was left
    out of the automatic rotation (``disabled-or-paused`` / ``manual-only`` /
    ``adapter-unavailable``). Projecting it makes catalog changes observable without
    a reservation: an enabled manual-only corner reads ``manual-only``, while a
    disabled one reads ``disabled-or-paused``. Only catalog ids, fixed reasons and
    a bounded count are emitted; unknown values collapse to ``unknown``.
    """
    if not isinstance(value, dict):
        return None
    out = {}
    for corner, reason in sorted(value.items()):
        if len(out) >= ROTATION_EXCLUDED_LIMIT:
            break
        if not isinstance(corner, str) or not corner or len(corner) > 64:
            continue
        out[corner] = reason if isinstance(reason, str) and reason in ROTATION_EXCLUDED_REASONS else "unknown"
    return out or None


def _rotation_failed_corners_projection(data):
    """Bounded, fixed-shape corner failures that no longer stop the rotation.

    Never emits request identity, payloads or exception text: the ledger row's
    corner id, time, fixed resolution, fixed reason code and fixed error kind
    are enough for an operator to find the failing corner and fix it (#2187).
    """
    rows = data.get("failed_corners")
    projected = []
    if isinstance(rows, list):
        for row in rows[-ROTATION_FAILED_CORNER_MAX:]:
            if not isinstance(row, dict):
                continue
            resolution = row.get("resolution")
            reason_code = row.get("reason_code")
            projected.append({
                "corner": _bounded_str(row.get("corner"), 64),
                "at": _bounded_time(row.get("at")),
                "resolution": (
                    resolution if resolution in ROTATION_FAILED_CORNER_RESOLUTIONS
                    else "unknown"
                ),
                "reason_code": (
                    reason_code if reason_code in ROTATION_FAILED_CORNER_REASONS
                    else ("unknown" if reason_code is not None else None)
                ),
                "error_kind": _rotation_error_kind(row.get("error_kind")),
            })
    return {"failed_corners": projected}


def _rotation_auto_restore_projection(data):
    """Bounded view of the timer's restore replay budget (#2187).

    A failed corner end can leave the corner's game on screen; the timer then
    replays the reviewed restore recovery a few times. The operator needs to
    see whether that is still running or already exhausted.
    """
    record = data.get("auto_restore")
    out = {"auto_restore_corner": None, "auto_restore_attempts": None,
           "auto_restore_attempt_limit": ROTATION_AUTO_RESTORE_ATTEMPT_LIMIT,
           "auto_restore_next_at": None, "auto_restore_status": None,
           "auto_restore_detail": None, "auto_restore_skip_reason": None,
           "auto_restore_skip_at": None}
    # The skip record is independent of the replay budget (#6029, PR #6032):
    # a parked plane writes ``auto_restore_skip`` without ever creating an
    # ``auto_restore`` record, so read it even when the budget is absent.
    skip = data.get("auto_restore_skip")
    if isinstance(skip, dict):
        reason = skip.get("reason")
        out["auto_restore_skip_reason"] = (
            reason if reason in ROTATION_AUTO_RESTORE_SKIP_REASONS
            else ("unknown" if reason is not None else None))
        out["auto_restore_skip_at"] = _bounded_time(skip.get("at"))
    if not isinstance(record, dict):
        return out
    out["auto_restore_corner"] = _bounded_str(record.get("corner"), 64)
    attempts = record.get("attempts")
    out["auto_restore_attempts"] = attempts if type(attempts) is int and 0 <= attempts <= 100 else None
    out["auto_restore_next_at"] = _bounded_time(record.get("next_attempt_at"))
    status = record.get("last_status")
    out["auto_restore_status"] = (status if status in ROTATION_AUTO_RESTORE_STATUSES
                                  else ("unknown" if status is not None else None))
    detail = record.get("last_detail")
    out["auto_restore_detail"] = (detail if detail in ROTATION_AUTO_RESTORE_DETAILS
                                  else ("unknown" if detail is not None else None))
    return out


def _rotation_released_settles_projection(data):
    """Last released-owner settle answer per corner (#2479).

    ``released-owner-unretired`` alone cannot tell a deferred retirement
    (retried every tick) from an owner no hook can ever retire. Only the
    fixed outcome vocabulary is published; request ids stay in the ledger.
    """

    rows = data.get("released_settle_outcomes")
    if not isinstance(rows, dict):
        return {"released_settles": None}
    out = {}
    for corner, row in rows.items():
        if len(out) >= ROTATION_EXCLUDED_LIMIT:
            break
        if not isinstance(corner, str) or not corner or len(corner) > 64:
            continue
        outcome = row.get("outcome") if isinstance(row, dict) else None
        out[corner] = (outcome if outcome in ROTATION_RELEASED_SETTLE_OUTCOMES
                       else "unknown")
    return {"released_settles": out or None}


def _rotation_auto_plane_recovery_projection(data):
    """Bounded view of the timer's terminal-phase plane recovery (#4349).

    A failed switch can park the shared game-switch plane in ``failed`` /
    ``recovery_required``; the timer then replays the reviewed coordinator
    recovery a few times.  The 2026-11-16 hanjuku incident recovered through
    this path, but the durable record was invisible in diagnostics.
    """

    record = data.get("auto_plane_recovery")
    out = {"auto_plane_recovery_corner": None, "auto_plane_recovery_attempts": None,
           "auto_plane_recovery_attempt_limit": ROTATION_AUTO_PLANE_RECOVERY_ATTEMPT_LIMIT,
           "auto_plane_recovery_next_at": None, "auto_plane_recovery_status": None}
    if not isinstance(record, dict):
        return out
    out["auto_plane_recovery_corner"] = _bounded_str(record.get("corner"), 64)
    attempts = record.get("attempts")
    out["auto_plane_recovery_attempts"] = (
        attempts if type(attempts) is int and 0 <= attempts <= 100 else None
    )
    out["auto_plane_recovery_next_at"] = _bounded_time(record.get("next_attempt_at"))
    status = record.get("last_status")
    out["auto_plane_recovery_status"] = (
        status if status in ROTATION_AUTO_PLANE_RECOVERY_STATUSES
        else ("unknown" if status is not None else None)
    )
    return out


def _retained_corner_reason(rotation_data, game):
    """Newest fixed failed-corner reason recorded for this corner's game (#4226).

    The corner state file names its game, not the catalog id, so the ledger's
    ``known_corners`` map is what links a ``failed_corners`` row back to the
    state file being projected. Only the fixed reason vocabulary is returned;
    anything else stays None and the caller uses the generic retained token.
    """
    if not isinstance(rotation_data, dict) or not isinstance(game, str):
        return None
    rows = rotation_data.get("failed_corners")
    known = rotation_data.get("known_corners")
    if not isinstance(rows, list) or not isinstance(known, dict):
        return None
    reason = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        corner_id = row.get("corner")
        if not isinstance(corner_id, str):
            continue
        record = known.get(corner_id)
        if not isinstance(record, dict):
            continue
        if record.get("adapter") == "text_game":
            games = record.get("games")
            row_game = row.get("game")
            matched = game == row_game or (isinstance(games, list) and game in games)
        else:
            matched = record.get("game") == game
        if matched:
            reason = row.get("reason_code")
    return reason if reason in CORNER_RETAINED_REASONS else None


def _rotation_next_notice_projection(state_dir, now):
    """Bounded projection of the public next-corner notice, without its label.

    The notice is already viewer-facing, but diagnostics need only the
    operational corner id, fixed source/hold vocabulary, and clocks.  Never
    project the label or formatted text here: they are display strings, not
    health signals.
    """
    out = {
        "next_corner": None,
        "next_corner_source": None,
        "next_corner_due_in_sec": None,
        "next_corner_updated_age_sec": -1,
        "next_corner_hold": None,
    }
    present, readable, data = _load_state_file(state_dir / "next_corner.json")
    if not present or not readable or not isinstance(data, dict) or data.get("schema") != 1:
        return out
    out["next_corner"] = _bounded_str(data.get("corner"), 64)
    source = data.get("source")
    out["next_corner_source"] = source if source in ROTATION_NOTICE_SOURCES else "unknown"
    hold = data.get("hold")
    out["next_corner_hold"] = hold if hold in ROTATION_NOTICE_HOLDS else None
    due = _rotation_time(data.get("due_at"))
    updated = _rotation_time(data.get("updated_at"))
    if due is not None:
        out["next_corner_due_in_sec"] = max(-3600, min(86400, int(due - now)))
    if updated is not None:
        out["next_corner_updated_age_sec"] = max(0, min(86400, int(now - updated)))
    return out


def _rotation_pending_projection(state_dir, data, now):
    """Bounded identity of the latched reservation (#986), request id never emitted.

    The reservation's request UUID is compared against the fixed corner state
    files only, so an operator can tell "never started" from "already ended"
    without publishing request identity, payloads or file contents.
    """
    out = {
        "pending_corner": None,
        "pending_phase": None,
        "pending_age_sec": -1,
        "pending_owner": "absent",
        "pending_owner_status": "unknown",
    }
    pending = data.get("pending")
    if not isinstance(pending, dict):
        if pending is not None:
            out["pending_phase"] = "unknown"
        return out
    out["pending_corner"] = _bounded_str(pending.get("corner"), 64)
    out["pending_phase"] = (
        pending.get("phase") if pending.get("phase") in ROTATION_PENDING_PHASES
        else "unknown"
    )
    selected = _rotation_time(pending.get("selected_at"))
    if selected is not None:
        out["pending_age_sec"] = max(0, int(now - selected))
    request_id = pending.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        out["pending_owner"] = "unknown"
        return out
    out["pending_owner"] = "none"
    for name in ROTATION_PENDING_OWNER_FILES:
        _, readable, raw = _rotation_evidence_file(state_dir, name + ".json")
        if not readable:
            # An unreadable fixed file may hold the owner; never report "none".
            out["pending_owner"] = "unknown"
            continue
        if raw.get("rotation_request_id") == request_id:
            out["pending_owner"] = name
            out["pending_owner_status"] = _rotation_enum(raw.get("status"), ROTATION_STATUSES)
            break
    return out


def _rotation_hanjuku_manual_receipt_projection(state_dir, manual, now):
    """Observe only this fixed manual reservation's UUID receipt, without IDs.

    Missing output means not observed; present=false means the fixed lookup
    found no file in this snapshot. Neither proves historical non-execution.
    This is read-only evidence and never authorizes cancellation or recovery.
    """
    out = {"observed": False, "present": None, "readable": None,
           "status": "unknown", "operation": "unknown",
           "request_matches": None, "target_matches": None,
           "terminal_result_matches": None, "cleanup_pending": None,
           "updated_after_selection": None, "runtime_identity_valid": None,
           "runtime_resources_released": None}
    if (not isinstance(manual, dict) or manual.get("corner") != "hanjuku-hero"
            or manual.get("state_file") != "retro_corner_manual.json"):
        return out
    request_id = _weather_request_id(manual.get("request_id"))
    selected = _rotation_time(manual.get("selected_at"))
    if request_id is None or selected is None or selected > now:
        return out
    present, readable, receipt = _rotation_evidence_file(
        state_dir, f"game-switch/requests/{request_id}.json")
    out.update(observed=True, present=present, readable=readable)
    if not readable:
        return out
    status = _rotation_enum(receipt.get("status"), WEATHER_RECEIPT_STATUSES)
    operation = _rotation_enum(receipt.get("operation"), WEATHER_OPERATIONS)
    matches = receipt.get("request_id") == request_id
    target_matches = receipt.get("target") == "hanjuku-hero"
    out.update(status=status, operation=operation, request_matches=matches,
               target_matches=target_matches)
    updated = _rotation_time(receipt.get("updated_at"))
    if updated is not None:
        out["updated_after_selection"] = updated >= selected
    result = receipt.get("result")
    if isinstance(result, dict):
        if status in WEATHER_RESULT_STATUSES:
            out["terminal_result_matches"] = bool(
                matches and target_matches and operation in {"start", "switch"}
                and result.get("request_id") == request_id
                and result.get("status") == status
                and result.get("operation") == operation)
        if isinstance(result.get("cleanup_pending"), bool):
            out["cleanup_pending"] = result["cleanup_pending"]
    if (not out["terminal_result_matches"] or not target_matches
            or out["cleanup_pending"] is not False):
        return out
    # Reuse the operator's validated runtime and read-only release contract.
    # No canonical/owner decision or cancellation authority comes from this
    # unlocked snapshot; the operator rechecks everything under writer locks.
    from docich.game_switch import validate_receipt
    from docich.hanjuku_manual_cancel import CancelRefused, _ProbeTmux, _released_runtime
    try:
        validate_receipt(receipt, state_dir, expected_request_id=request_id)
        runtime = state_dir / "runtimes" / receipt["runtime_id"]
        if any(parent.is_symlink() for parent in (runtime, *runtime.parents)):
            out["runtime_identity_valid"] = False
            return out
        out["runtime_identity_valid"] = True
        _released_runtime(state_dir, receipt["runtime_id"], _ProbeTmux())
        out["runtime_resources_released"] = True
    except CancelRefused as exc:
        if str(exc) == "runtime_resources_present":
            out["runtime_resources_released"] = False
    except Exception:
        # Invalid identity or a failed/timed-out probe stays unknown. Never
        # expose validation messages, tmux output, identifiers or paths.
        pass
    return out


def _rotation_manual_pending_projection(state_dir, data, now):
    """Observe the manual reservation separately from automatic ``pending``.

    A manual queue return keeps its reservation while automatic pending is
    absent. Only the declared, fixed allowlisted owner file can prove ownership;
    a matching request in a sibling file must not make it look resumable.
    This is evidence, never an instruction to resume or recover a corner.
    """
    from docich.hanjuku_manual_evidence import project as manual_evidence
    out = {
        "manual_pending": isinstance(data.get("manual_pending"), dict),
        "manual_pending_corner": None,
        "manual_pending_state_file": None,
        "manual_pending_age_sec": -1,
        "manual_pending_owner": "absent",
        "manual_pending_owner_status": "unknown",
        "manual_pending_fingerprint": None,
        "manual_pending_receipt": _rotation_hanjuku_manual_receipt_projection(
            state_dir, data.get("manual_pending"), now),
        "manual_pending_evidence": manual_evidence(
            state_dir, data.get("manual_pending"), now, read_fixed=_rotation_evidence_file),
    }
    manual = data.get("manual_pending")
    if manual is None:
        return out
    out["manual_pending_owner"] = "unknown"
    if not isinstance(manual, dict):
        return out
    out["manual_pending_corner"] = _rotation_enum(
        manual.get("corner"), ROTATION_MANUAL_CORNERS
    )
    selected = _rotation_time(manual.get("selected_at"))
    if selected is not None and selected <= now:
        out["manual_pending_age_sec"] = int(now - selected)
    # Never derive a filesystem path from reservation input, even a basename.
    files = {name + ".json": name for name in ROTATION_MANUAL_OWNER_FILES}
    filename = manual.get("state_file")
    name = files.get(filename) if isinstance(filename, str) else None
    request_id = manual.get("request_id")
    # An opaque compare-and-cancel token, never the request identity itself.
    # Only this fixed Hanjuku owner is cancellable by the owner operator.
    if (manual.get("corner") == "hanjuku-hero"
            and filename == "retro_corner_manual.json"
            and selected is not None and selected <= now
            and isinstance(request_id, str)
            and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", request_id)):
        out["manual_pending_fingerprint"] = hashlib.sha256(json.dumps(
            manual, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if name is None:
        return out
    out["manual_pending_state_file"] = name
    if not isinstance(request_id, str) or not request_id:
        return out
    present, readable, raw = _rotation_evidence_file(state_dir, name + ".json")
    if not present:
        out["manual_pending_owner"] = "none"
    elif readable:
        out["manual_pending_owner"] = "none"
        if raw.get("rotation_request_id") == request_id:
            out["manual_pending_owner"] = name
            out["manual_pending_owner_status"] = _rotation_enum(
                raw.get("status"), ROTATION_STATUSES
            )
    return out


def _collect_hanjuku_checkpoint(state_dir, corner):
    """Fixed receipt and file metadata only; never read/export saved game bytes."""
    if not isinstance(corner, dict) or corner.get("game") != "hanjuku-hero":
        return None
    owner = corner.get("bot_identity")
    if (not isinstance(owner, dict) or owner.get("game") != "hanjuku-hero"
            or type(owner.get("generation")) is not int or owner["generation"] < 1
            or not isinstance(owner.get("lease_id"), str) or not owner["lease_id"]
            or not isinstance(owner.get("runtime_id"), str)
            or not re.fullmatch(r"g[0-9]+-[a-f0-9]{8}", owner["runtime_id"])):
        return None
    runtime = Path(state_dir) / "runtimes" / owner["runtime_id"]
    receipt = runtime / "retroarch_boundary.json"
    if runtime.parent.is_symlink() or runtime.is_symlink() or receipt.is_symlink():
        return None
    present, readable, data = _load_state_file(receipt)
    out = {"receipt_present": present, "receipt_readable": readable,
           "save_status": "unverified", "file_present": None,
           "file_bytes": None, "file_metadata_matches": None}
    if not readable or any(data.get(k) != owner.get(k) for k in
                           ("game", "runtime_id", "generation", "lease_id")):
        return out
    if data.get("outcome") not in {"screen_stalled", "input_stalled", "suspended"}:
        return out
    if data.get("status") == "waiting" and data.get("save_required") is True:
        out["save_status"] = "failed" if data.get("save_error") in {
            "save_timeout", "save_failed"} else "waiting"
    sha = data.get("sha256")
    if (data.get("status") == "reached" and data.get("checkpoint") == "hanjuku-hero.state"
            and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
        out["save_status"] = "saved_receipt"
    # Do not accept a receipt-provided path or read the state contents/hash.
    directory = runtime / "states"
    path = directory / "hanjuku-hero.state"
    try:
        if directory.is_symlink() or path.is_symlink():
            return out
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= 64 * 1024 * 1024:
            out["file_present"] = False
            return out
        out.update(file_present=True, file_bytes=st.st_size)
        if (type(data.get("checkpoint_bytes")) is int
                and type(data.get("checkpoint_mtime_ns")) is int):
            out["file_metadata_matches"] = (st.st_size == data["checkpoint_bytes"]
                                           and st.st_mtime_ns == data["checkpoint_mtime_ns"])
    except OSError:
        out["file_present"] = False
    return out


def _bounded_participant_count(value):
    if isinstance(value, bool) or type(value) is not int:
        return None
    return value if 0 <= value <= TRPG_MAX_PARTICIPANTS else None


def _collect_trpg_ledger(state_dir, now):
    """Fixed terminal-run evidence for the TRPG native-poll path.

    The ledger itself is local operator state and may contain scenario titles,
    user ids and free-form failure details. This projection emits only fixed
    enums and bounded counts for its newest terminal entry.
    """
    path = Path(state_dir) / "trpg" / "trpg_corner_ledger.json"
    present, readable, data = _load_state_file(path, limit=256 * 1024)
    out = {
        "present": present,
        "readable": readable,
        "entries_count": None,
        "latest_outcome": "unknown",
        "latest_vote_source": "unknown",
        "latest_votes_total": None,
        "latest_poll_votes_total": None,
        "latest_participants": None,
        "latest_age_sec": None,
    }
    if not readable:
        return out
    entries = data.get("entries")
    if data.get("schema") != 1 or not isinstance(entries, list):
        return out
    out["entries_count"] = min(len(entries), 1000)
    latest = entries[-1] if entries and isinstance(entries[-1], dict) else None
    if latest is None:
        return out
    try:
        age = int(now - path.stat().st_mtime)
        out["latest_age_sec"] = min(30 * 86400, age) if age >= 0 else None
    except OSError:
        pass
    out.update(
        latest_outcome=_rotation_enum(latest.get("outcome"), TRPG_RUN_OUTCOMES),
        latest_vote_source=_rotation_enum(latest.get("vote_source"), TRPG_VOTE_SOURCES),
        latest_votes_total=_bounded_participant_count(latest.get("votes_total")),
        latest_poll_votes_total=_bounded_participant_count(latest.get("poll_votes_total")),
        latest_participants=_bounded_participant_count(latest.get("participants")),
    )
    return out


KENBUN_CORNER_ID = "kenbun"
KENBUN_MAX_TOPICS = 32


def _kenbun_pause_projection(state_dir):
    """Bounded nested-topic pause markers for the kenbun parent corner.

    The nested view names come only from the reviewed production catalog row;
    filesystem entries are never published. Missing/invalid config degrades to
    ``None`` rather than guessing.
    """
    try:
        import tomllib

        raw = _read_text_capped(
            PROD_ROOT / "config" / "docich.soren-live.toml",
            _PROD_CONFIG_TOML_MAX_CHARS,
        ) or ""
        rows = tomllib.loads(raw).get("corner_rotation", {}).get("corners", [])
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    games = None
    for row in rows:
        if isinstance(row, dict) and row.get("id") == KENBUN_CORNER_ID:
            raw_games = row.get("games")
            if (isinstance(raw_games, list) and raw_games
                    and all(isinstance(game, str) and game for game in raw_games)):
                games = raw_games[:KENBUN_MAX_TOPICS]
            break
    if games is None:
        return None
    corners = Path(state_dir) / "corners"
    paused = []
    for game in games:
        try:
            if (corners / f"{game}.paused").exists():
                paused.append(game)
        except OSError:
            continue
    return {
        "configured": len(games),
        "paused_count": len(paused),
        "paused": paused,
    }


def _kenbun_production_flag():
    """Whether the rotation service unit has the kenbun production env flag.

    Reads only the effective systemd Environment/UnsetEnvironment properties
    and returns a boolean (never raw environment values or file contents).
    """
    if not (PROD_ROOT / "config" / "docich.soren-live.toml").is_file():
        return None
    timer_unit, _ = _rotation_timer_selection()
    if not isinstance(timer_unit, str) or not timer_unit.endswith(".timer"):
        return None
    service_unit = timer_unit[:-len(".timer")] + ".service"
    result = _systemctl_user([
        "show", service_unit,
        "--property=Environment",
        "--property=UnsetEnvironment",
    ])
    if result is None:
        return None
    rc, out = result
    if rc != 0:
        return None
    env_value = ""
    unset_value = ""
    for line in out.splitlines():
        if line.startswith("Environment="):
            env_value = line[len("Environment="):]
        elif line.startswith("UnsetEnvironment="):
            unset_value = line[len("UnsetEnvironment="):]
    if re.search(r"(?:^|\s)DOCICH_NEW_CORNER_ENABLED(?:=|\s|$)", unset_value):
        return False
    return bool(re.search(
        r"(?:^|\s)DOCICH_NEW_CORNER_ENABLED=1(?:\s|$)", env_value))


def _collect_corner_files(state_dir, payload, now):
    present, readable, data = _load_state_file(state_dir / CORNER_STATE_FILES["corner_rotation"])
    rotation_data = data if readable else None
    rotation = {"present": present, "readable": readable}
    if readable:
        # Fixed projection only: never emit seed, adapter errors or arbitrary
        # request payloads. Queued ownership remains local for operator recovery.
        status = data.get("status")
        inbox_present, inbox_readable, inbox_data = _load_state_file(
            state_dir / "corner_manual_queue.json"
        )
        queued_record = data.get("queued_manual")
        if not isinstance(queued_record, dict) and inbox_readable:
            queued_record = inbox_data
        trigger_at = (
            _bounded_time(queued_record.get("trigger_at"))
            if isinstance(queued_record, dict) else None
        )
        scheduled_manual = trigger_at is not None
        scheduled_due = now >= trigger_at if scheduled_manual else None
        scheduled_blocked_reason = None
        if scheduled_manual and not scheduled_due:
            scheduled_blocked_reason = "not_due"
        elif scheduled_manual and (
                isinstance(data.get("pending"), dict)
                or isinstance(data.get("manual_pending"), dict)):
            scheduled_blocked_reason = "waiting_slot"
        try:
            from docich.corner_rotation import overdue_wait
            overdue = overdue_wait(data, now)
        except Exception:
            # An older deployed docich may not carry the probe yet; absence of
            # the helper must never break the diagnostics collection itself.
            overdue = None
        last_result = data.get("last_result") if isinstance(data.get("last_result"), dict) else {}
        last_result_at = _finite_number(last_result.get("at"))
        last_result_age = (
            min(30 * 86400, max(0, int(now - last_result_at)))
            if last_result_at is not None and 0 <= last_result_at <= now else None
        )
        rotation.update(
            status=status if status in {"ready", "waiting", "running", "recovery_required"} else "unknown",
            reason=_bounded_str(data.get("reason"), 64),
            reason_since=_bounded_time(data.get("reason_since")),
            # ``waiting_overdue`` is the #4333 wedge signal: next_due_at long
            # past while one unchanged reason keeps holding the wait.
            waiting_overdue=overdue is not None,
            overdue_sec=overdue.get("overdue_sec") if overdue else None,
            reason_age_sec=overdue.get("reason_age_sec") if overdue else None,
            next_due_at=_bounded_time(data.get("next_due_at")),
            last_seen_at=_bounded_time(data.get("last_seen_at")),
            last_slot_at=_bounded_time(data.get("last_slot_at")),
            interval_seconds=_finite_number(data.get("interval_seconds")),
            slot=_bounded_int(data.get("slot")),
            eligible_count=len(data["eligible"]) if isinstance(data.get("eligible"), list) else None,
            pending=isinstance(data.get("pending"), dict),
            queued_manual=(isinstance(data.get("queued_manual"), dict) or inbox_present),
            scheduled_manual=scheduled_manual,
            scheduled_manual_corner=(
                _bounded_str(queued_record.get("corner"), 64)
                if scheduled_manual and isinstance(queued_record, dict) else None
            ),
            scheduled_manual_trigger_at=trigger_at,
            scheduled_manual_due=scheduled_due,
            scheduled_manual_overdue_sec=(
                min(7 * 86400, max(0, int(now - trigger_at)))
                if scheduled_manual and scheduled_due else None
            ),
            scheduled_manual_blocked_reason=scheduled_blocked_reason,
            error_kind=_rotation_error_kind(data.get("error_kind")),
            excluded=_rotation_excluded_projection(data.get("excluded")),
            kenbun_eligible=(
                KENBUN_CORNER_ID in data["eligible"]
                if isinstance(data.get("eligible"), list) else None
            ),
            kenbun_paused_topics=_kenbun_pause_projection(state_dir),
            kenbun_production_flag=_kenbun_production_flag(),
        )
        if last_result:
            rotation.update(
                last_result_corner=_prepare_safe_id(last_result.get("corner")),
                last_result_status=_rotation_enum(last_result.get("status"), ROTATION_LAST_RESULT_STATUSES),
                last_result_age_sec=last_result_age,
            )
        rotation.update(_rotation_pending_projection(state_dir, data, now))
        rotation.update(_rotation_next_notice_projection(state_dir, now))
        rotation.update(_rotation_manual_pending_projection(state_dir, data, now))
        rotation.update(_rotation_failed_corners_projection(data))
        rotation.update(_rotation_auto_restore_projection(data))
        rotation.update(_rotation_released_settles_projection(data))
        rotation.update(_rotation_auto_plane_recovery_projection(data))
    payload["trpg_ledger"] = _collect_trpg_ledger(state_dir, now)
    mode, cooldown = _rotation_policy()
    rotation.update(schedule_mode=mode, cooldown_seconds=cooldown)
    payload["corner_rotation"] = rotation
    present, readable, data = _load_state_file(state_dir / CORNER_STATE_FILES["game_switch"])
    entry = {"present": present, "readable": readable}
    active_game = None
    switch_settled = False
    if readable:
        active = data.get("active") if isinstance(data.get("active"), dict) else {}
        active_game = active.get("game")
        # Only a settled switch can *retain* a corner game; mid-flight phases
        # still legitimately name it.
        switch_settled = data.get("phase") in {"idle", "ready"}
        last = data.get("last_result") if isinstance(data.get("last_result"), dict) else {}
        deadline_at = data.get("deadline_at")
        deadline_expired = None
        deadline_overdue_sec = None
        if isinstance(deadline_at, str) and deadline_at:
            try:
                from datetime import datetime, timezone
                deadline_dt = datetime.fromisoformat(deadline_at.replace('Z', '+00:00'))
                deadline_expired = deadline_dt.timestamp() < now
                if deadline_expired:
                    deadline_overdue_sec = min(
                        7 * 86400, max(0, int(now - deadline_dt.timestamp()))
                    )
            except (ValueError, TypeError, OverflowError):
                deadline_expired = None
                deadline_overdue_sec = None
        entry.update(
            {
                "phase": _bounded_str(data.get("phase"), 32),
                "operation": _bounded_str(data.get("operation"), 32),
                "active_game": _bounded_str(active.get("game"), 64),
                "active_generation": _bounded_int(active.get("generation")),
                "next_generation": _bounded_int(data.get("next_generation")),
                "revision": _bounded_int(data.get("revision")),
                "last_status": _bounded_str(last.get("status"), 32),
                "last_error_code": _bounded_str(last.get("error_code"), 64),
                "last_to_game": _bounded_str(last.get("to_game"), 64),
                "updated_at": _bounded_str(data.get("updated_at"), 40),
                "deadline_at": _bounded_str(deadline_at, 40),
                "deadline_expired": deadline_expired,
                "deadline_overdue_sec": deadline_overdue_sec,
            }
        )
    payload["game_switch"] = entry

    payload["weather_corner"] = _weather_corner_projection(
        state_dir, rotation_data, rotation_data is not None
    )
    payload["external_video"] = _collect_external_video(state_dir, now)
    payload["game_switch_fifo"] = _collect_game_switch_fifo(state_dir, now)
    payload["game_switch_restore"] = _collect_game_switch_restore(state_dir, now)
    payload["game_switch_watchdog"] = _collect_game_switch_watchdog()
    payload["corner_rotation_timer_alias"] = _collect_corner_rotation_timer_alias()

    for name in (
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
        "new_corner",
    ):
        present, readable, data = _load_state_file(state_dir / CORNER_STATE_FILES[name])
        entry = {"present": present, "readable": readable}
        if readable:
            if name == "soren91_corner":
                entry.update(_project_soren91_corner(data, state_dir=state_dir))
            elif name == "tsuitate_corner":
                entry.update(_project_tsuitate_corner(data))
            else:
                entry.update(_project_corner_state(data))
            if name == "lawsim_corner":
                entry["counters"] = _project_lawsim_counters(data)
                entry["status_overlay_hidden_count"] = (
                    _project_lawsim_status_overlay_hidden_count(data))
            if name == "mystery_corner":
                entry.update(_project_mystery_corner(data, state_dir))
            if name == "retro_corner":
                entry["saved_checkpoint"] = _collect_hanjuku_checkpoint(state_dir, data)
                settle_code = data.get("last_error_code")
                entry["restoring_settle_code"] = (
                    settle_code if isinstance(settle_code, str)
                    and settle_code in _RETRO_RESTORING_SETTLE_CODES else None)
                entry["lock_state"] = _probe_retro_lock(state_dir)
            # Game-switch retaining a corner's game while the corner itself is
            # already terminal is an operator action item (#4226): the shared
            # overlay card can only report the corner as unavailable, so the
            # fixed reason lives here instead.
            retained = (
                switch_settled
                and isinstance(data.get("game"), str)
                and data["game"] == active_game
                and data.get("status") in CORNER_RETAINED_TERMINAL_STATUSES
            )
            entry["retained_active"] = retained
            entry["retained_reason"] = (
                (_retained_corner_reason(rotation_data, data["game"])
                 or "corner-terminal-game-retained") if retained else None
            )
        payload[name] = entry

    prepare = _collect_new_corner_prepare(state_dir, now)
    if prepare["present"] or prepare["readable"]:
        payload["new_corner_prepare"] = prepare

    present, readable, data = _load_state_file(state_dir / "trading" / "presentation.json")
    entry = {"present": present, "readable": readable}
    if readable:
        entry.update(
            {
                "mode": _bounded_str(data.get("mode"), 16),
                "updated_at": _bounded_time(data.get("updated_at")),
            }
        )
    payload["presentation"] = entry
    payload["paper_improve"] = _collect_paper_improve_status(state_dir, now)
    payload["paper_experiment"] = _collect_paper_experiment(state_dir, now)
    payload["paper_slots"] = _collect_paper_slots(state_dir, now)
    payload["rotation_evidence"] = _collect_rotation_evidence(state_dir)


def _external_video_process_alive(receiver):
    pid, ticks = receiver.get("pid"), receiver.get("start_ticks")
    if type(pid) is not int or pid <= 1 or type(ticks) is not int or ticks <= 0:
        return False
    root = Path("/proc") / str(pid)
    try:
        before = (root / "stat").read_text().rsplit(") ", 1)[1].split()
        argv = (root / "cmdline").read_bytes().split(b"\0")
        after = (root / "stat").read_text().rsplit(") ", 1)[1].split()
        return (before[0] not in {"Z", "X"} and after[0] not in {"Z", "X"}
                and int(before[19]) == int(after[19]) == ticks
                and b"external-video-corner" in argv and b"receive" in argv
                and receiver["receiver_id"].encode() in argv)
    except (OSError, ValueError, IndexError, KeyError):
        return False


def _collect_external_video(state_dir, now):
    """Fixed enums/health only: no IP, request, PID, file body or argv output."""
    entry = {"receiver_present": False, "receiver_readable": False,
             "receiver_status": "absent", "receiver_alive": None,
             "frame_fresh": None, "frame_age_sec": None, "audio_present": None,
             "corner_status": "absent", "recovery_required": None}
    present, readable, corner = _load_state_file(Path(state_dir) / _REG.EXTERNAL_VIDEO["corner_file"])
    if present:
        entry["corner_status"] = "unknown"
    if readable:
        status = corner.get("status")
        if status in {"waiting", "starting", "active", "restoring", "failed", "completed", "interrupted"}:
            entry["corner_status"] = status
        entry["recovery_required"] = corner.get("recovery_required") is True
    receiver_path = Path(state_dir) / _REG.EXTERNAL_VIDEO["receiver_file"]
    entry["receiver_present"] = receiver_path.exists()
    if not entry["receiver_present"]:
        return entry
    entry["receiver_status"] = "unknown"
    _, readable, receiver = _load_state_file(receiver_path)
    if not readable:
        return entry
    rid = receiver.get("receiver_id")
    expiry = receiver.get("expires_at")
    if (receiver.get("schema_version") != 1 or not isinstance(rid, str)
            or re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", rid) is None
            or type(expiry) not in (int, float) or not math.isfinite(expiry)):
        return entry
    alive = _external_video_process_alive(receiver)
    try:
        age = now - (Path(state_dir) / "external-video" / rid / "current.png").stat().st_mtime
    except OSError:
        age = None
    fresh = (alive and receiver.get("status") == "receiving" and now < expiry
             and age is not None and 0 <= age <= _REG.EXTERNAL_VIDEO["frame_max_age_sec"])
    if age is not None and math.isfinite(age) and age >= 0:
        entry["frame_age_sec"] = min(int(age), _REG.EXTERNAL_VIDEO["frame_age_max_sec"])
    entry.update(receiver_readable=True, receiver_alive=alive,
                 frame_fresh=fresh, audio_present=receiver.get("audio_present") is True)
    if receiver.get("status") in {"launching", "waiting", "receiving", "stopped", "failed"}:
        entry["receiver_status"] = receiver["status"]
    return entry


# Encoder heartbeat projection (#AV projection). Only fixed numeric/enum keys
# are copied: the source records also carry stream configuration and the
# reconnect channel name, which must never cross this boundary.
_ENCODER_STATES = frozenset({"running", "stopped", "failed"})
_ENCODER_MAX_FRAMES = 2 ** 53 - 1


def _encoder_count(value):
    if type(value) is not int or not 0 <= value <= _ENCODER_MAX_FRAMES:
        return None
    return value


def _normalize_encoder(kind, data):
    """Return the fixed projection of one heartbeat record, or None."""
    normalized = {
        "state": "unknown",
        "ready": None,
        "frames_sent": None,
        "fps": None,
        "out_time_sec": None,
    }
    if kind == "twica":
        if (type(data.get("schema")) is not int
                or data["schema"] != _REG.ENCODER["schema_version"]):
            return None
        ready = data.get("ready")
        normalized["ready"] = ready if isinstance(ready, bool) else None
        normalized["frames_sent"] = _encoder_count(data.get("frames_sent"))
        fps = data.get("fps")
        if type(fps) in (int, float) and math.isfinite(fps) and 0 <= fps <= 240:
            normalized["fps"] = round(float(fps), 2)
        if normalized["ready"] is True:
            normalized["state"] = "running"
        elif data.get("frame_state") == "closed":
            normalized["state"] = "stopped"
        return normalized
    # Soren direct_stream writes the parsed ffmpeg progress record.
    state = data.get("state")
    if isinstance(state, str) and state in _ENCODER_STATES:
        normalized["state"] = state
    elif data.get("running") is True:
        normalized["state"] = "running"
    elif data.get("running") is False:
        normalized["state"] = "stopped"
    normalized["ready"] = data.get("running") if isinstance(data.get("running"), bool) else None
    normalized["frames_sent"] = _encoder_count(data.get("frame"))
    fps = data.get("fps")
    if type(fps) in (int, float) and math.isfinite(fps) and 0 <= fps <= 240:
        normalized["fps"] = round(float(fps), 2)
    out_time_us = data.get("out_time_us")
    if type(out_time_us) is int and 0 <= out_time_us <= 10 ** 15:
        normalized["out_time_sec"] = out_time_us // 1_000_000
    return normalized


def _collect_encoder(state_dir, soren, now):
    """Read-only encoder heartbeat from the two existing producer paths.

    TwiCa's common adapter owns ``run/twica-common/pipeline.json`` only while
    it holds the output; Soren's ``direct_stream`` owns its own progress record.
    Whichever is fresh wins, and a stale record is reported as ``stale`` rather
    than as a healthy encoder.
    """
    result = {
        "schema_version": _REG.ENCODER["schema_version"],
        "present": False,
        "readable": False,
        "source": "none",
        "state": "unknown",
        "ready": None,
        "frames_sent": None,
        "fps": None,
        "progress_age_sec": None,
        "out_time_sec": None,
        "reason": "absent",
    }
    candidates = (
        ("twica_common", Path(state_dir) / _REG.ENCODER["twica_subpath"],
         _REG.ENCODER["twica_stale_sec"], "twica"),
        ("direct_stream", Path(soren) / _REG.ENCODER["direct_stream_subpath"],
         _REG.ENCODER["direct_stream_stale_sec"], "direct"),
    )
    stale = None
    invalid = None
    for source, path, stale_sec, kind in candidates:
        present, readable, data = _load_state_file(path)
        if not present:
            continue
        if not readable or not isinstance(data, dict):
            invalid = invalid or (source, "unreadable")
            continue
        normalized = _normalize_encoder(kind, data)
        if normalized is None:
            invalid = invalid or (source, "invalid_schema")
            continue
        try:
            raw_age = now - path.stat().st_mtime
            # A clock jump must not make an old record look fresh; an mtime far
            # in the future is treated as stale rather than as age 0.
            age = None if raw_age < -300 else max(0, int(raw_age))
        except OSError:
            age = None
        if age is None or age > stale_sec:
            stale = stale or (source, normalized, age)
            continue
        result.update(normalized)
        result.update(source=source, present=True, readable=True,
                      progress_age_sec=age, reason="ok")
        return result
    if stale is not None:
        source, normalized, age = stale
        result.update(normalized)
        result.update(source=source, present=True, readable=True,
                      progress_age_sec=age, reason="stale")
        return result
    if invalid is not None:
        result.update(source=invalid[0], present=True, readable=False, reason=invalid[1])
    return result


_HANJUKU_PREDICTION_RECORD_LIMIT = 16384
_HANJUKU_PREDICTION_IDENTITY_KEYS = ("game", "runtime_id", "generation", "lease_id")
_HANJUKU_PREDICTION_TERMINAL_REASONS = ("game_over", "screen_stalled", "input_stalled")
_HANJUKU_PREDICTION_BLOCKERS = (
    "runtime-identity-invalid", "runtime-missing", "run-record-missing",
    "run-record-unreadable", "run-record-identity-mismatch",
    "terminal-evidence-malformed", "result-record-unreadable",
    "result-record-mismatch", "progress-record-unreadable",
)


def _bounded_prediction_record(path):
    """(value, present, readable) for one bounded no-follow JSON record."""
    directory_fd = None
    try:
        # Open every parent component without following links. The directory
        # descriptor anchors the record even if a pathname is replaced later.
        path = Path(path)
        parent = path.parent
        directory_fd = _supervisor_directory(parent.anchor or ".")
        components = parent.parts[1:] if parent.anchor else parent.parts
        for component in components:
            previous_fd = directory_fd
            directory_fd = _supervisor_directory(component, dir_fd=previous_fd)
            os.close(previous_fd)
        raw = _supervisor_read(path.name, _HANJUKU_PREDICTION_RECORD_LIMIT,
                               dir_fd=directory_fd)
        value = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return None, False, False
    except (OSError, ValueError, RecursionError):
        return None, True, False
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
    if not isinstance(value, dict):
        return None, True, False
    return value, True, True


def _is_digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(character in "0123456789abcdef" for character in value))


def _collect_hanjuku_prediction_ownership(state_dir, data, row):
    """Bounded, read-only classification of one owned prediction round.

    ``hanjuku_predictions`` keeps the round owned when an external record stops
    validating, so a permanent mismatch spins in ``error=invalid_state`` with the
    fixed 300 s retry. This reports *which* record is decisive and whether the
    persisted next poll is the retry backoff or the ordinary poll interval, using
    fixed enums, booleans and bounded integers only. No record body, viewer name
    or OAuth material is read out.
    """
    now = time.time()
    next_poll = _finite_number(data.get("next_poll_at") if isinstance(data, dict) else None)
    delay = None
    if next_poll is not None:
        delay = max(0, min(86400, int(next_poll - now)))
    out = {"retry_delay_seconds": delay, "blocker": None}
    if not isinstance(row, dict) or not row:
        return out

    runtime_id = row.get("runtime_id")
    if (not isinstance(runtime_id, str) or not runtime_id or len(runtime_id) > 128
            or "/" in runtime_id or "\\" in runtime_id or ".." in runtime_id):
        out["blocker"] = "runtime-identity-invalid"
        return out
    runtime = Path(state_dir) / "runtimes" / runtime_id
    try:
        present = (not any(parent.is_symlink() for parent in (runtime, *runtime.parents))
                   and runtime.is_dir())
    except OSError:
        present = None
    out["runtime_present"] = present
    if present is False:
        out["blocker"] = "runtime-missing"
        return out

    run_state, run_present, run_readable = _bounded_prediction_record(
        runtime / "hanjuku_run.json")
    out["run_record_present"] = run_present
    out["run_record_readable"] = run_readable
    if not run_present:
        out["blocker"] = "run-record-missing"
        return out
    if not run_readable:
        out["blocker"] = "run-record-unreadable"
        return out

    identity = {key: row.get(key) for key in _HANJUKU_PREDICTION_IDENTITY_KEYS}
    if any(run_state.get(key) != value for key, value in identity.items()):
        out["blocker"] = "run-record-identity-mismatch"
        return out

    reason = run_state.get("terminal_reason")
    reason = reason if reason in _HANJUKU_PREDICTION_TERMINAL_REASONS else None
    out["terminal_reason"] = reason
    if reason is None:
        # No terminal is recorded yet: the round waits rather than failing.
        return out
    if not _is_digest(run_state.get("frame_sha256")):
        out["blocker"] = "terminal-evidence-malformed"
        return out

    result_state, result_present, result_readable = _bounded_prediction_record(
        runtime / "hanjuku_prediction_result.json")
    out["result_record_present"] = result_present
    if result_present and not result_readable:
        out["blocker"] = "result-record-unreadable"
        return out
    if result_readable:
        mismatched = (
            any(result_state.get(key) != value for key, value in identity.items())
            or result_state.get("reason") != reason
            or result_state.get("frame_sha256") != run_state.get("frame_sha256")
        )
        if mismatched:
            out["blocker"] = "result-record-mismatch"
            return out

    _progress, progress_present, progress_readable = _bounded_prediction_record(
        runtime / "hanjuku_progress.json")
    out["progress_record_present"] = progress_present
    if progress_present and not progress_readable:
        out["blocker"] = "progress-record-unreadable"
    return out


def _collect_hanjuku_prediction_health(state_dir, errors):
    """Bounded consecutive-error projection; never expose a record body.

    The counter lives in its own record so it survives the case the durable
    ledger is rejected by ``_load`` and cannot be rewritten (#2216).
    """
    record, present, readable = _bounded_prediction_record(
        Path(state_dir) / "hanjuku_predictions_health.json")
    if not present:
        return None
    record = record if readable and isinstance(record, dict) else {}
    streak = record.get("consecutive_errors")
    last_error = record.get("last_error")
    last_error = last_error if isinstance(last_error, str) and last_error in errors else None
    return {"present": present, "readable": readable,
            "consecutive_errors": (streak if type(streak) is int
                                   and 0 <= streak <= 1_000_000 else None),
            "last_error": last_error,
            "last_ok_at": _finite_number(record.get("last_ok_at"))}


def _collect_hanjuku_predictions(state_dir):
    """Read-only bounded projection; never expose OAuth config or API payloads."""
    present, readable, data = _load_state_file(Path(state_dir) / "hanjuku_predictions.json")
    data = data if isinstance(data, dict) else {}
    row = data.get("round")
    row = row if isinstance(row, dict) else {}
    result = row.get("result") if isinstance(row.get("result"), dict) else {}
    modes = {"incompatible_soren", "idle", "disabled", "explore", "unconfigured", "paused", "blocked", "pending",
             "active", "settling", "resolved", "canceled", "known_result", "complete_record", "error"}
    errors = {"transport", "auth", "rate_limited", "rejected", "invalid_response", "configuration",
              "invalid_state", "unexpected", "create_unknown", "remote_missing", "remote_mismatch",
              "clock_regressed", "leaderboard"}
    def chapter(value):
        return value if type(value) is int and 0 <= value <= 12 else None
    def choice(value, allowed):
        return value if isinstance(value, str) and value in allowed else None
    entry = {"present": present, "readable": readable,
             "mode": choice(data.get("mode"), modes),
             "error": choice(data.get("error"), errors),
             "best_cleared": chapter(data.get("best_cleared")),
             "target": chapter(row.get("target")), "middle": chapter(row.get("middle")),
             "window_seconds": (row.get("window") if type(row.get("window")) is int
                                and 1 <= row["window"] <= 1800 else None),
             "status": choice(row.get("status"), {
                 "INTENT", "ACTIVE", "LOCKED", "RESOLVED", "CANCELED"}),
             # A goal settled at achievement carries no terminal result; its
             # verified count is `achieved` (2026-11-09). Counts only, no prose.
             "cleared": chapter(result.get("cleared") if result.get("cleared") is not None
                                else row.get("achieved")),
             "next_poll_at": _finite_number(data.get("next_poll_at"))}
    health = _collect_hanjuku_prediction_health(state_dir, errors)
    if health is not None:
        entry["health"] = health
    if present and readable and row:
        try:
            ownership = _collect_hanjuku_prediction_ownership(state_dir, data, row)
        except (OSError, ValueError, RecursionError):
            ownership = {"blocker": None, "retry_delay_seconds": None}
        if ownership.get("blocker") not in _HANJUKU_PREDICTION_BLOCKERS:
            ownership["blocker"] = None
        entry["ownership"] = ownership
    return entry


RETRO_PROGRAM_QUEUE_FILES = {
    "scheduled": "retro_corner.json",
    "manual": "retro_corner_manual.json",
}
RETRO_PROGRAM_QUEUE_STATUSES = frozenset({
    "waiting", "waiting_boundary", "waiting_turn", "running",
    "done", "expired", "cancelled", "error",
})


def _collect_retro_program_queues(soren):
    """Two fixed queue snapshots; no identifiers, paths or release authority."""
    queues = {}
    for kind, filename in RETRO_PROGRAM_QUEUE_FILES.items():
        row = {"present": None, "readable": False, "status": "unknown"}
        try:
            # Reuse the collector's descriptor-relative, all-components
            # no-follow reader and its regular-file/256 KiB bound.
            record = _read_hanjuku_scene_record(
                Path(soren) / "tmp/state/docich_program_queue" / filename
            )
        except FileNotFoundError:
            row["present"] = False
        except (ValueError, RecursionError):
            row["present"] = True
        except OSError:
            # An unsafe or inaccessible path cannot prove leaf existence.
            pass
        else:
            row.update(present=True, readable=True,
                       status=_rotation_enum(record.get("status"), RETRO_PROGRAM_QUEUE_STATUSES))
        queues[kind] = row
    return queues


def _parse_iso_utc(value):
    """Epoch seconds for an ISO-8601 UTC stamp, else None (#2805, #2925).

    Accepts second, microsecond and nanosecond (or any sub-microsecond)
    precision.  Fractional seconds with more than six digits are rounded to
    microseconds (with carry into the seconds field) so stamps such as
    ``2026-10-23T20:37:12.961559839Z`` parse instead of being dropped.
    """
    if not isinstance(value, str):
        return None
    match = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z",
        value,
    )
    if match is None:
        return None
    base, frac = match.group(1), match.group(2)
    microsecond = 0
    carry_seconds = 0
    if frac:
        if len(frac) <= 6:
            microsecond = int(frac.ljust(6, "0"))
        else:
            denom = 10 ** (len(frac) - 6)
            microsecond = (int(frac) + denom // 2) // denom
            if microsecond >= 1000000:
                microsecond -= 1000000
                carry_seconds = 1
    try:
        parsed = dt.datetime.strptime(base, "%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return None
    parsed = parsed.replace(microsecond=microsecond, tzinfo=dt.timezone.utc)
    if carry_seconds:
        parsed = parsed + dt.timedelta(seconds=carry_seconds)
    try:
        return parsed.timestamp()
    except (OverflowError, ValueError):
        return None


def _collect_prediction_leaderboard(state_dir, now=None):
    """Counts only; the 予想王 ledger never exposes viewer names or titles.

    The counts are chosen so one envelope can tell the three empty-ranking
    states apart without reading the ledger again (#2805):

    * ``rounds`` > 0 with ``graded_rounds`` 0 makes the hit-rate, won-points and
      lost-points boards empty by contract.
    * ``rounds`` > 0 with ``predictor_rows`` 0 means no participant row was
      recorded at all, so every board is empty for a different reason.
    * ``last_round_ended_at`` and ``last_round_age_sec`` say whether the ledger
      advanced since the measured snapshot, which separates "empty when the
      report was written" from "empty now".

    ``viewers_*`` are per-viewer aggregate counts, never identities. The
    thresholds are the production values recorded in ``min_rounds`` /
    ``min_participations``.
    """
    path = Path(state_dir) / "prediction_leaderboard.json"
    entry = {"present": False, "readable": False, "schema": None, "rounds": 0,
             "graded_rounds": 0, "viewers": 0, "predictor_rows": 0, "canceled": 0,
             "soren_canceled": 0, "viewers_won_gt0": 0,
             "viewers_used_gt0": 0, "viewers_hit_rate_eligible": 0,
             "last_round_ended_at": None, "last_round_age_sec": -1,
             "min_rounds": _PREDICTION_MIN_ROUNDS,
             "min_participations": _PREDICTION_MIN_PARTICIPATIONS}
    try:
        if path.is_symlink() or not path.is_file():
            return entry
    except OSError:
        return entry
    entry["present"] = True
    raw = _read_text_capped(path, 512 * 1024)
    try:
        data = json.loads(raw) if raw is not None else None
    except ValueError:
        data = None
    if (not isinstance(data, dict) or data.get("schema") not in (1, 2)
            or not isinstance(data.get("rounds"), dict)):
        return entry
    schema = data.get("schema")
    viewers = set()
    totals = {}
    ended = []
    canceled = soren_canceled = graded = predictor_rows = 0
    for round_ in data["rounds"].values():
        if not isinstance(round_, dict):
            continue
        status = round_.get("status")
        if status is None and schema == 1:
            # A schema-1 ledger stored graded rounds only (``_upgrade_legacy``).
            status = "RESOLVED"
        if status == "CANCELED":
            # 不成立キャンセルの参加実績（#933 §2.1）。理由・視聴者名は出さない。
            canceled += 1
            if round_.get("corner") == "soren":
                soren_canceled += 1
        elif status == "RESOLVED":
            graded += 1
        round_ended = round_.get("ended_at")
        if isinstance(round_ended, str) and round_ended:
            # ISO-8601 UTC sorts lexicographically, so the max string is the
            # newest round end; only the newest one leaves this projection.
            ended.append(round_ended[:40])
        predictors = round_.get("predictors")
        if not isinstance(predictors, list):
            continue
        for item in predictors:
            if not isinstance(item, dict) or not isinstance(item.get("user_id"), str):
                continue
            viewers.add(item["user_id"])
            predictor_rows += 1
            row = totals.setdefault(item["user_id"],
                                    {"rounds": 0, "used": 0, "won": 0})
            if status == "RESOLVED":
                row["rounds"] += 1
            used = item.get("used")
            if type(used) is int and used > 0:
                row["used"] += used
            won = item.get("won")
            if type(won) is int and won > 0:
                row["won"] += won
    last_round_ended_at = max(ended) if ended else None
    last_round_age_sec = -1
    if last_round_ended_at is not None and now is not None:
        parsed = _parse_iso_utc(last_round_ended_at)
        if parsed is not None:
            last_round_age_sec = _bounded_age(parsed, now)
    entry.update(readable=True, schema=schema,
                 rounds=min(len(data["rounds"]), 2000),
                 graded_rounds=min(graded, 2000),
                 viewers=min(len(viewers), 100000),
                 predictor_rows=min(predictor_rows, 100000),
                 canceled=min(canceled, 2000), soren_canceled=min(soren_canceled, 2000),
                 viewers_won_gt0=min(sum(1 for row in totals.values()
                                        if row["won"] > 0), 100000),
                 viewers_used_gt0=min(sum(1 for row in totals.values()
                                         if row["used"] > 0), 100000),
                 viewers_hit_rate_eligible=min(
                     sum(1 for row in totals.values()
                         if row["rounds"] >= _PREDICTION_MIN_ROUNDS), 100000),
                 last_round_ended_at=last_round_ended_at,
                 last_round_age_sec=last_round_age_sec)
    return entry


def _collect_soren_predictions(soren, state_dir):
    """Presence and bounded counts of the Soren→予想王 handoff; never its rows."""
    entry = {"handoff_present": False, "handoff_bytes": 0, "handoff_rows": 0,
             "handoff_oversized": False, "cursor_present": False}
    try:
        entry["cursor_present"] = (Path(state_dir) / "soren_predictions_cursor.json").is_file()
    except OSError:
        pass
    if soren is None:
        return entry
    path = Path(soren) / "tmp" / "state" / "prediction_resolved.jsonl"
    try:
        if path.is_symlink() or not path.is_file():
            return entry
        size = path.stat().st_size
    except OSError:
        return entry
    entry["handoff_present"] = True
    entry["handoff_bytes"] = min(size, 10 * 1024 * 1024)
    if size > 512 * 1024:
        entry["handoff_oversized"] = True
        return entry
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return entry
    entry["handoff_rows"] = min(sum(1 for line in lines if line.strip()), 1000)
    return entry


def _bounded_age(value, now):
    """Seconds since ``value`` for a plausible timestamp, else -1 (#2805)."""
    if type(value) not in (int, float) or value <= 0:
        return -1
    age = int(now - value)
    return age if 0 <= age <= 10 ** 9 else -1


def _prediction_round_copy(value):
    """Bounded copy of ``corners.boundary.prediction.round`` for the exempt section.

    ``_collect_prediction_round`` already bounds its fields; this keeps the
    fixed key shape for the top-level duplicate and never passes an unexpected
    value through when an older collector shape is read.
    """
    value = value if isinstance(value, dict) else {}
    if not value:
        return None
    retry = value.get("retry")
    retry = retry if isinstance(retry, dict) else {}

    def _int(raw, low, high):
        return (raw if isinstance(raw, int) and not isinstance(raw, bool)
                and low <= raw <= high else None)

    def _bool(raw):
        return raw if isinstance(raw, bool) else None

    http_code = retry.get("http_code")
    return {
        "present": value.get("present") is True,
        "readable": value.get("readable") is True,
        "round_version": _int(value.get("round_version"), 0, 99),
        "games_completed": _int(value.get("games_completed"), 0, 1_000_000),
        "max_games": _int(value.get("max_games"), 0, 1_000_000),
        "remaining_games": _int(value.get("remaining_games"), 0, 1_000_000),
        "target_first_game": _int(value.get("target_first_game"), 0, 10 ** 12),
        "last_game_num": _int(value.get("last_game_num"), 0, 10 ** 12),
        "created_age_sec": _int(value.get("created_age_sec"), -1, 10 ** 9),
        "progress_age_sec": _int(value.get("progress_age_sec"), -1, 10 ** 9),
        "fence_present": _bool(value.get("fence_present")),
        "fence_age_sec": _int(value.get("fence_age_sec"), -1, 10 ** 9),
        "retry": {
            "present": retry.get("present") is True,
            "readable": retry.get("readable") is True,
            "attempt": _int(retry.get("attempt"), 0, 1000),
            "next_retry_at": _int(retry.get("next_retry_at"), 0, 10 ** 12),
            "retry_active": _bool(retry.get("retry_active")),
            "http_code": (http_code[:16] if isinstance(http_code, str) else None),
        },
        "complete": _bool(value.get("complete")),
        "settlement_pending": _bool(value.get("settlement_pending")),
        "settlement_pending_sec": _int(value.get("settlement_pending_sec"), 0, 10 ** 9),
    }


def _prediction_projection(corners, now):
    """The 予想王 evidence as a top-level section the ceiling drops keep (#2805).

    ``corners`` is dropped whole against the hard ceiling, and the ledger, the
    Soren handoff, the HanJuku round state, the yoso corner run and the
    prediction boundary all live inside it. When the production envelope grew
    past the ceiling, every 予想王 report could only be answered from a run that
    still fitted, so this re-projects the same already-bounded dicts under a key
    that survives.

    This is a *duplicate* projection, not a move: the ``corners.*`` keys keep
    their existing shape and meaning so already documented consumers and the
    regression tests stay honest, while ``prediction`` is the exempt copy. Both
    read the same dict objects, so no file is read twice and the two cannot
    disagree within one envelope. ``state_dir_found`` is repeated here for the
    same reason: it is the only signal that separates "the 予想王 state dir was
    never found" from "the ledger is empty", and it used to disappear with
    ``corners``. No viewer name, login or title is added; the values are counts,
    fixed enums, bounded timestamps and ages only.
    """
    corners = corners if isinstance(corners, dict) else {}

    def _section(name):
        value = corners.get(name)
        return value if isinstance(value, dict) else {}

    leaderboard = _section("prediction_leaderboard")
    handoff = _section("soren_predictions")
    hanjuku = _section("hanjuku_predictions")
    corner = _section("yoso_corner")
    boundary = _section("boundary")
    prediction = boundary.get("prediction")
    prediction = prediction if isinstance(prediction, dict) else {}
    health = hanjuku.get("health")
    health = health if isinstance(health, dict) else {}
    health_ok = None
    if health:
        health_ok = (health.get("present") is True
                     and health.get("readable") is True
                     and health.get("consecutive_errors") == 0
                     and health.get("last_error") is None)

    def _text(value):
        return value if isinstance(value, str) else None

    result = {
        "state_dir_found": corners.get("state_dir_found") is True,
        "leaderboard": dict(leaderboard),
        "soren_handoff": dict(handoff),
        "hanjuku": {
            "present": hanjuku.get("present") is True,
            "readable": hanjuku.get("readable") is True,
            "status": _text(hanjuku.get("status")),
            "mode": _text(hanjuku.get("mode")),
            "health_ok": health_ok,
            "last_ok_age_sec": _bounded_age(health.get("last_ok_at"), now),
        },
        "corner": {
            "present": corner.get("present") is True,
            "readable": corner.get("readable") is True,
            "status": _text(corner.get("status")),
            "game": _text(corner.get("game")),
            "end_reason": _text(corner.get("end_reason")),
            "recovery_required": (corner.get("recovery_required")
                                  if isinstance(corner.get("recovery_required"), bool)
                                  else None),
            "completed_at": (corner.get("completed_at")
                             if type(corner.get("completed_at")) in (int, float)
                             else None),
            "age_sec": _bounded_age(corner.get("completed_at"), now),
        },
        "boundary": {
            "present": prediction.get("present") is True,
            "readable": prediction.get("readable") is True,
            "completed_at": (prediction.get("completed_at")
                             if type(prediction.get("completed_at")) in (int, float)
                             else None),
            "age_sec": _bounded_age(prediction.get("completed_at"), now),
        },
    }
    round_state = _prediction_round_copy(prediction.get("round"))
    if round_state is not None:
        result["boundary"]["round"] = round_state
    return result


# Fixed lawsim_corner.json status enum (lawsim_corner.py); anything else is None.
_LAWSIM_STATUSES = frozenset({
    "idle", "starting", "active", "restoring", "completed", "failed", "interrupted"})


def _lawsim_projection(corners, now):
    """The 法案シミュレーター corner's run state and counters as a top-level section (#3054).

    Same reason as ``_prediction_projection`` (#2805): ``corners`` is dropped whole
    against the hard ceiling, which made the narration and overlay counters
    unobservable in every production run. This duplicates the already-bounded
    ``corners.lawsim_corner`` fields under a key the ceiling never takes away.
    Only enums, counts, timestamps as ages and the fixed game id are emitted.
    """
    corners = corners if isinstance(corners, dict) else {}
    corner = corners.get("lawsim_corner")
    corner = corner if isinstance(corner, dict) else {}
    counters = corner.get("counters")
    counters = counters if isinstance(counters, dict) else {}
    status = corner.get("status")
    game = corner.get("game")
    return {
        "state_dir_found": corners.get("state_dir_found") is True,
        "present": corner.get("present") is True,
        "readable": corner.get("readable") is True,
        "status": status if status in _LAWSIM_STATUSES else None,
        "game": game if game == "lawsim-view" else None,
        "end_reason": corner.get("end_reason"),
        "age_sec": _bounded_age(corner.get("completed_at"), now),
        "narration": counters.get("narration"),
        "overlay_announcements": counters.get("overlay_announcements"),
        "status_overlay_hidden_count": (
            corner.get("status_overlay_hidden_count")
            if type(corner.get("status_overlay_hidden_count")) is int
            and 0 <= corner.get("status_overlay_hidden_count") <= 2 else None
        ),
    }


def _probe_retro_lock(state_dir):
    """Whether the retro corner's exclusive lock is free, without writing.

    The timer-safe restore driver (``RetroCornerManager.recover_failed_restore``)
    runs under ``locks/retro-corner.lock``; a stuck ``restoring`` row with no
    ``last_error_code`` means the driver's exception (typically a busy lock) is
    swallowed by the rotation. A shared, non-blocking probe distinguishes a
    held lock from a missing one and never creates the file or waits.
    """
    path = Path(state_dir) / "locks" / "retro-corner.lock"
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return "held"
        except OSError:
            return "unreadable"
        return "free"
    finally:
        os.close(fd)


def _collect_programs(state_dir, soren, now, *, decision_plans=None):
    """Sanitized corner/program lifecycle plus boundary and A/B wait state.

    Combines the docich state_dir corner files with the Soren boundary/A-B
    markers the corners gate on. It never emits announcement text, script
    bodies, request payloads, environment values or file paths, and never
    mutates any file.
    """
    state_dir = Path(state_dir)
    timer_unit, legacy_alias = _rotation_timer_selection()
    canonical_timer_active = _unit_is_active(timer_unit)
    system_legacy = _collect_system_legacy_rotation_owner(canonical_timer_active)
    payload = {
        "state_dir_found": state_dir.is_dir(),
        "corner_rotation": {"present": False, "readable": False},
        "corner_rotation_timer": {
            "unit": timer_unit,
            "active": canonical_timer_active,
            "enabled": _unit_is_enabled(timer_unit),
            "legacy_alias": legacy_alias,
            "system_legacy": system_legacy["system_legacy"],
            "duplicate_owner": system_legacy["duplicate_owner"],
        },
        "game_switch": {"present": False, "readable": False},
        "weather_corner": {"present": False, "readable": False},
        "yoso_corner": {"present": False, "readable": False},
        "doushi_corner": {"present": False, "readable": False},
        "mystery_corner": {"present": False, "readable": False},
        "lawsim_corner": {"present": False, "readable": False},
        "soren91_corner": {"present": False, "readable": False},
        "prediction_leaderboard": {"present": False, "readable": False, "rounds": 0, "viewers": 0},
        "soren_predictions": {"handoff_present": False, "handoff_bytes": 0, "handoff_rows": 0,
                              "handoff_oversized": False, "cursor_present": False},
        "game_switch_fifo": {
            "present": False,
            "readable": False,
            "scan_complete": True,
            "receipt_count": 0,
            "queued_count": 0,
            "terminal_count": 0,
            "malformed_count": 0,
            "head": None,
        },
        "trpg_ledger": {"present": False, "readable": False},
        "retro_corner": {"present": False, "readable": False},
        "paper_corner": {"present": False, "readable": False},
        "paper_corner_manual": {"present": False, "readable": False},
        "presentation": {"present": False, "readable": False},
        "paper_improve": {"present": False, "readable": False, "age_sec": -1},
        "paper_experiment": {
            "present": False, "readable": False, "age_sec": -1,
            "evaluation": {"present": False, "readable": False, "age_sec": -1},
        },
        "paper_slots": {"present": False, "slot_count": 0},
    }
    if state_dir.is_dir():
        _collect_corner_files(state_dir, payload, now)
    soren = Path(soren)
    payload["prediction_leaderboard"] = _collect_prediction_leaderboard(state_dir, now)
    payload["soren_predictions"] = _collect_soren_predictions(soren, state_dir)
    retro = payload.get("retro_corner")
    game_switch = payload.get("game_switch")
    if (isinstance(retro, dict) and retro.get("readable") is True
            and retro.get("status") == "active"
            and retro.get("game") == "hanjuku-hero"
            and isinstance(game_switch, dict)
            and game_switch.get("active_game") == "hanjuku-hero"):
        retro["narration_playback"] = _collect_hanjuku_narration_playback(soren)
        retro["scene_narration"] = _collect_hanjuku_scene_narration(state_dir)
        retro["decision_plans"] = (decision_plans if decision_plans is not None
                                   else _collect_hanjuku_decision_plans(state_dir))
    payload["hanjuku_predictions"] = _collect_hanjuku_predictions(state_dir)
    payload["boundary"] = _collect_boundary(soren / "tmp" / "state", now)
    payload["retro_program_queues"] = _collect_retro_program_queues(soren)
    payload["ab"] = _collect_ab(soren, now)
    payload["retro_scores"] = _collect_retro_scores(state_dir, now)
    payload["soren_game"] = _collect_soren_game(soren, now)
    payload["soren_gameover"] = _collect_soren_gameover(soren, now)
    return payload


HANJUKU_PLAYBACK_LOG_MAX_BYTES = 128 * 1024
HANJUKU_PLAYBACK_LOG_MAX_LINES = 2048
_HANJUKU_QUEUE_BASENAME_RE = re.compile(
    r"(?P<name>[^/\s]*_hanjuku(?:_commentary|:commentary)\.(?:txt|playing))(?=$|[\s),])"
)
_HANJUKU_FENCE_REJECTION_RE = re.compile(
    r"^\[say_enqueue [^\]\r\n]+\] 半熟英雄実況を破棄 \(runtime fence失効\) \| "
)
_HANJUKU_SAY_LABEL_RE = re.compile(r"(?:^|\s)label=hanjuku_commentary(?:\s|$)")
_HANJUKU_PLAYBACK_EMPTY = {
    "status": "unavailable",
    "sampled_bytes": None,
    "sampled_lines": None,
    "tail_truncated": None,
    "queue_started": None,
    "queue_completed": None,
    "queue_failed": None,
    "queue_failed_fence_rejection": None,
    "queue_failed_unclassified": None,
    "queue_unmatched_starts": None,
    "external_kill_markers": None,
    "truncated_playback_suspected": None,
    "partial_audio_retry_suppressed": None,
}


def _open_hanjuku_playback_log(soren):
    """Open one fixed log without following symlinks in the Soren path."""
    directory_flags = (
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    )
    directory_fd = os.open(Path(soren), directory_flags)
    try:
        for part in ("tmp", ".say_queue"):
            next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        return os.open(
            "debug.log",
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=directory_fd,
        )
    finally:
        os.close(directory_fd)


def _collect_hanjuku_narration_playback(soren):
    """Return fixed Hanjuku playback counters from a bounded, private log tail.

    Queue basenames are used only as in-memory correlation keys. A start with
    no matching terminal event is evidence of an incomplete observation, not
    proof of cancellation: it can also be the currently playing item or fall
    across log rotation. Soren also rotates this file upstream, so even an
    untruncated collector sample is not a whole-run total. A fence rejection
    is classified only when the same item's fixed marker precedes failure;
    it does not distinguish expiry from identity or read failures.
    """
    result = dict(_HANJUKU_PLAYBACK_EMPTY)
    fd = None
    try:
        fd = _open_hanjuku_playback_log(soren)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return result
        offset = max(0, info.st_size - HANJUKU_PLAYBACK_LOG_MAX_BYTES)
        os.lseek(fd, offset, os.SEEK_SET)
        chunks = []
        remaining = HANJUKU_PLAYBACK_LOG_MAX_BYTES + 1
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        truncated = offset > 0 or len(raw) > HANJUKU_PLAYBACK_LOG_MAX_BYTES
        raw = raw[:HANJUKU_PLAYBACK_LOG_MAX_BYTES]
        if offset > 0:
            newline = raw.find(b"\n")
            raw = raw[newline + 1:] if newline >= 0 else b""
        lines = raw.decode("utf-8", errors="replace").splitlines()
        if len(lines) > HANJUKU_PLAYBACK_LOG_MAX_LINES:
            lines = lines[-HANJUKU_PLAYBACK_LOG_MAX_LINES:]
            truncated = True
    except (OSError, ValueError, TypeError):
        return result
    finally:
        if fd is not None:
            os.close(fd)

    active = {}
    started = completed = failed = 0
    fence_rejected = set()
    failed_fence_rejection = 0
    kill_markers = truncated_suspected = retry_suppressed = 0
    for line in lines:
        match = _HANJUKU_QUEUE_BASENAME_RE.search(line)
        if match is None:
            continue
        identity = match.group("name").rsplit(".", 1)[0]
        if line.startswith("[_play_comment_queue "):
            if "再生開始:" in line:
                started += 1
                active[identity] = active.get(identity, 0) + 1
                fence_rejected.discard(identity)
            elif "再生完了:" in line:
                completed += 1
                fence_rejected.discard(identity)
                if active.get(identity, 0) > 1:
                    active[identity] -= 1
                else:
                    active.pop(identity, None)
            elif "再生失敗:" in line:
                failed += 1
                failed_fence_rejection += identity in fence_rejected
                fence_rejected.discard(identity)
                if active.get(identity, 0) > 1:
                    active[identity] -= 1
                else:
                    active.pop(identity, None)
        elif line.startswith("[say_enqueue ") and _HANJUKU_SAY_LABEL_RE.search(line):
            if _HANJUKU_FENCE_REJECTION_RE.match(line):
                fence_rejected.add(identity)
            if "外部killフラグ検出" in line:
                kill_markers += 1
            if "say途中切断の疑い" in line:
                truncated_suspected += 1
            if "再試行せず完了扱い" in line and "既に" in line:
                retry_suppressed += 1

    result.update({
        "status": "available",
        "sampled_bytes": len(raw),
        "sampled_lines": len(lines),
        "tail_truncated": truncated,
        "queue_started": started,
        "queue_completed": completed,
        "queue_failed": failed,
        "queue_failed_fence_rejection": failed_fence_rejection,
        "queue_failed_unclassified": failed - failed_fence_rejection,
        "queue_unmatched_starts": sum(active.values()),
        "external_kill_markers": kill_markers,
        "truncated_playback_suspected": truncated_suspected,
        "partial_audio_retry_suppressed": retry_suppressed,
    })
    return result


HANJUKU_SCENE_RECORD_MAX_BYTES = 256 * 1024
HANJUKU_SCENE_LOG_MAX_BYTES = 128 * 1024
HANJUKU_SCENE_LOG_MAX_LINES = 2048
HANJUKU_SCENE_IDENTITY = ("game", "runtime_id", "generation", "lease_id")
HANJUKU_SCENE_EVENTS = (
    "requested", "skipped", "generate_started", "generate_succeeded",
    "generate_failed", "deliver_enqueued", "deliver_failed",
)
HANJUKU_SCENE_REASONS = (
    "disabled", "no_facts", "duplicate", "cooldown", "in_flight", "stale",
    "scene_changed", "fence_lost", "unavailable", "invalid_output",
    "generation_failed", "timeout", "queue_giveup", "gate_giveup",
    "rate_limit", "backoff", "delivery_failed", "worker_error", "none",
)
HANJUKU_SCENE_ROLES = (
    "BATCH_COMMENTARY_AGENTS", "RADIO_AGENTS", "AI_COMMON_AGENTS",
)


def _open_hanjuku_scene_source(path):
    """Open a fixed runtime source without following any directory symlink."""
    directory_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        parts = Path(path).absolute().parts[1:]
        for part in parts[:-1]:
            next_fd = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_fd
        return os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory_fd,
        )
    finally:
        os.close(directory_fd)


def _read_hanjuku_scene_record(path):
    fd = _open_hanjuku_scene_source(path)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= HANJUKU_SCENE_RECORD_MAX_BYTES:
            raise ValueError("invalid bounded record")
        raw = os.read(fd, HANJUKU_SCENE_RECORD_MAX_BYTES + 1)
        if len(raw) > HANJUKU_SCENE_RECORD_MAX_BYTES:
            raise ValueError("record grew")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not object")
        return data
    finally:
        os.close(fd)


def _hanjuku_scene_int(value, maximum=1_000_000_000):
    return value if type(value) is int and 0 <= value <= maximum else None


def _hanjuku_scene_latency(value):
    if type(value) not in (int, float) or not 0 <= value <= 3_600_000 or not math.isfinite(value):
        return None
    return round(value, 3)


def _hanjuku_scene_age(value, now):
    if type(value) not in (int, float) or not 0 <= value <= now or not math.isfinite(value):
        return None
    return round(now - value, 3)


def _hanjuku_scene_matches(data, active, *, schema=True):
    return (
        isinstance(data, dict)
        and (not schema or type(data.get("schema")) is int and data["schema"] == 1)
        and all(type(data.get(key)) is type(active[key]) and data.get(key) == active[key]
                for key in HANJUKU_SCENE_IDENTITY)
    )


def _project_hanjuku_scene_record(path, active, now, *, producer=False):
    if producer:
        out = dict(read_status="unavailable", enabled=None, age_sec=None,
                   request_present=None, request_seq=None, request_age_sec=None,
                   request_scope=None, request_unexpired=None, request_matches_scene=None)
    else:
        out = dict(read_status="unavailable", status=None, reason=None, role=None,
                   age_sec=None, last_request_seq=None, counters=None)
    try:
        data = _read_hanjuku_scene_record(path)
        # main's timestamp predates other diagnostics and drops fractional
        # seconds. Compare live records against a clock sampled after this read.
        now = time.time() if now is None else now
        if not _hanjuku_scene_matches(data, active):
            return out
        age = _hanjuku_scene_age(data.get("observed_at" if producer else "at"), now)
        if age is None or producer and type(data.get("enabled")) is not bool:
            return out
        out.update(read_status="available", age_sec=age)
        if producer:
            request = data.get("request")
            out.update(enabled=data["enabled"], request_present=isinstance(request, dict))
            if isinstance(request, dict):
                out["request_seq"] = _hanjuku_scene_int(request.get("seq"))
                out["request_age_sec"] = _hanjuku_scene_age(request.get("at"), now)
                scope = request.get("scope")
                out["request_scope"] = scope if scope in ("history", "scene") else None
                expiry = request.get("expires_at")
                if type(expiry) in (int, float) and math.isfinite(expiry) and expiry >= 0:
                    out["request_unexpired"] = now < expiry
                current_scene = data.get("scene_id")
                request_scene = request.get("scene_id")
                if isinstance(current_scene, str) and current_scene and isinstance(request_scene, str) and request_scene:
                    out["request_matches_scene"] = current_scene == request_scene
        else:
            out.update(
                status=data.get("status") if data.get("status") in HANJUKU_SCENE_EVENTS else None,
                reason=data.get("reason") if data.get("reason") in HANJUKU_SCENE_REASONS else None,
                role=data.get("role") if data.get("role") in HANJUKU_SCENE_ROLES else None,
                last_request_seq=_hanjuku_scene_int(data.get("last_request_seq")),
            )
            counts = data.get("counters")
            if isinstance(counts, dict):
                out["counters"] = {
                    key: _hanjuku_scene_int(counts.get(key, 0))
                    for key in (*HANJUKU_SCENE_EVENTS, *HANJUKU_SCENE_REASONS)
                    if key != "none"
                }
        return out
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return out


def _collect_hanjuku_scene_log(path, active, now):
    out = dict(status="unavailable", sampled_bytes=None, sampled_lines=None,
               tail_truncated=None, matched_records=None, rejected_records=None,
               unknown_reasons=None, event_counts=None, reason_counts=None,
               last_event=None, last_reason=None, last_age_sec=None,
               last_seq=None, last_latency_ms=None, last_char_count=None)
    fd = None
    try:
        fd = _open_hanjuku_scene_source(path)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return out
        offset = max(0, info.st_size - HANJUKU_SCENE_LOG_MAX_BYTES)
        os.lseek(fd, offset, os.SEEK_SET)
        raw = os.read(fd, HANJUKU_SCENE_LOG_MAX_BYTES + 1)
        truncated = offset > 0 or len(raw) > HANJUKU_SCENE_LOG_MAX_BYTES
        raw = raw[:HANJUKU_SCENE_LOG_MAX_BYTES]
        if offset:
            newline = raw.find(b"\n")
            raw = raw[newline + 1:] if newline >= 0 else b""
        lines = raw.decode("utf-8", errors="replace").splitlines()
        if len(lines) > HANJUKU_SCENE_LOG_MAX_LINES:
            lines = lines[-HANJUKU_SCENE_LOG_MAX_LINES:]
            truncated = True
    except (OSError, ValueError, TypeError):
        return out
    finally:
        if fd is not None:
            os.close(fd)

    now = time.time() if now is None else now
    events = dict.fromkeys(HANJUKU_SCENE_EVENTS, 0)
    reasons = dict.fromkeys(HANJUKU_SCENE_REASONS, 0)
    matched = rejected = unknown_reasons = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not _hanjuku_scene_matches(row, active):
                raise ValueError("unattributed event")
            event = row.get("event")
            age = _hanjuku_scene_age(row.get("at"), now)
            seq = _hanjuku_scene_int(row.get("seq"))
            if event not in events or age is None or seq is None and row.get("seq") is not None:
                raise ValueError("invalid event")
        except (ValueError, TypeError, OverflowError, RecursionError):
            rejected += 1
            continue
        matched += 1
        events[event] += 1
        reason = row.get("reason")
        if isinstance(reason, str) and reason in reasons:
            reasons[reason] += 1
        else:
            reason = None
            unknown_reasons += 1
        out.update(last_event=event, last_reason=reason, last_age_sec=age,
                   last_seq=seq, last_latency_ms=_hanjuku_scene_latency(row.get("latency_ms")),
                   last_char_count=_hanjuku_scene_int(row.get("char_count"), 10_000))
    out.update(sampled_bytes=len(raw), sampled_lines=len(lines), tail_truncated=truncated,
               matched_records=matched, rejected_records=rejected, unknown_reasons=unknown_reasons)
    if matched or not rejected and (not truncated or lines):
        out.update(status="partial" if rejected else "available", event_counts=events,
                   reason_counts=reasons)
    return out


def _hanjuku_active_runtime(root):
    """Resolve the current Hanjuku runtime identity from the canonical switch record.

    The identity (game/runtime_id/generation/lease_id) is used only to match
    records and to resolve one runtime directory. It is never emitted.
    """
    canonical = _read_hanjuku_scene_record(Path(root) / "game_switch.json")
    active = canonical.get("active")
    if (canonical.get("phase") != "ready" or not isinstance(active, dict)
            or active.get("game") != "hanjuku-hero"
            or _hanjuku_scene_int(active.get("generation")) is None
            or not isinstance(active.get("runtime_id"), str)
            or not re.fullmatch(r"g[0-9]+-[a-f0-9]{8}", active["runtime_id"])
            or not isinstance(active.get("lease_id"), str) or not active["lease_id"]):
        return None, None
    return active, Path(root) / "runtimes" / active["runtime_id"]


def _collect_hanjuku_scene_narration(state_dir, now=None):
    """Current-runtime scene progress, never facts, text, hashes or identity tokens."""
    empty = dict(status="unavailable", generation=None, producer=None, worker=None, log=None)
    try:
        if now is not None and (type(now) not in (int, float) or not math.isfinite(now) or now < 0):
            return empty
        root = Path(state_dir)
        active, runtime = _hanjuku_active_runtime(root)
        if active is None:
            return empty
        run = _read_hanjuku_scene_record(runtime / "hanjuku_run.json")
        if (not _hanjuku_scene_matches(run, active, schema=False)
                or run.get("playing") is not True
                or run.get("terminal_reason") or run.get("terminal_candidate")):
            return empty
        result = dict(
            status="available", generation=active["generation"],
            producer=_project_hanjuku_scene_record(runtime / "hanjuku_scene.json", active, now, producer=True),
            worker=_project_hanjuku_scene_record(runtime / "hanjuku_scene_worker.json", active, now),
            log=_collect_hanjuku_scene_log(runtime / "hanjuku_scene_commentary.jsonl", active, now),
        )
        again = _read_hanjuku_scene_record(root / "game_switch.json")
        if again.get("phase") != "ready" or again.get("active") != active:
            return {**empty, "status": "identity_changed"}
        return result
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return empty


HANJUKU_DECISION_LOG_MAX_BYTES = 128 * 1024
HANJUKU_DECISION_LOG_MAX_LINES = 1024
# Bounded window of the newest planned-action records the aggregate covers.
HANJUKU_DECISION_WINDOW_PLANS = 128
HANJUKU_DECISION_MAX_ACTIONS = 4
HANJUKU_DECISION_MAX_BUTTONS = 4
HANJUKU_DECISION_TOP_KINDS = 6
HANJUKU_DECISION_MAX_PERIOD = 4
HANJUKU_DECISION_EVENTS = ("action_plan", "decision")
# Owned by hanjuku_screen.classify_text plus the literal screen.kind overrides
# in hanjuku_screen.parse and the layered docich.hanjuku package.
# tests/test_hanjuku_decision_diagnostics.py re-derives that vocabulary from
# source, so a new kind fails closed as "other" instead of being emitted.
HANJUKU_DECISION_SCREEN_KINDS = frozenset({
    "attack_started", "barrier_removed", "battle", "battle_menu",
    "battle_menu_pending", "boss_attack_started", "field_encounter_started", "card_select", "castle_info",
    "castle_menu", "defense_started", "discharge_menu", "egg_battle_menu",
    "egg_battle_menu_pending", "egg_choice_menu", "field_card_list", "general_list", "gift_request", "main_menu", "map",
    "map_target", "monster_menu", "monster_menu_pending", "month_menu", "name_entry", "okunote_menu", "password_entry",
    "password_entry",
    "sealed_castle", "shop_exit_confirm", "shop_list", "shop_quantity",
    "shop_quantity_prompt", "sortie_confirm", "summer_bonus",
    "summer_bonus_message", "text", "unknown", "world_map", "yes_no",
})
# Pad buttons the reviewed policy can emit; anything else becomes "other".
HANJUKU_DECISION_BUTTONS = frozenset({
    "a", "b", "x", "y", "l", "r", "up", "down", "left", "right", "start",
    "select",
})


def _hanjuku_decision_buttons(value):
    """Normalize planned actions to allowlisted button names.

    An empty list is a real plan that sends nothing; None means the shape was
    not a bounded list of pad actions and must not be reported as an operation.
    """
    if not isinstance(value, list) or len(value) > HANJUKU_DECISION_MAX_ACTIONS:
        return None
    out = []
    for action in value:
        if not isinstance(action, dict) or action.get("type") != "pad":
            return None
        names = action.get("buttons")
        if not isinstance(names, list) or not names or len(names) > HANJUKU_DECISION_MAX_BUTTONS:
            return None
        for name in names:
            if not isinstance(name, str):
                return None
            out.append(name if name in HANJUKU_DECISION_BUTTONS else "other")
    return out


def _hanjuku_decision_buttons_skipping_wait(value):
    """Pad button names from one planned action list, ignoring wait actions.

    ``_hanjuku_decision_buttons`` treats any non-pad action (including the
    release waits between two presses) as an unreadable plan. Diagnostics need
    to name the buttons actually planned for a menu loop, so this variant
    skips ``wait`` entries and keeps only allowlisted pad tokens (at most 8,
    the same bound the decision rows document). ``None`` still means the shape
    was not a bounded list of pad/wait actions.
    """
    if not isinstance(value, list) or len(value) > HANJUKU_DECISION_MAX_ACTIONS:
        return None
    out = []
    for action in value:
        if not isinstance(action, dict):
            return None
        if action.get("type") == "wait":
            continue
        if action.get("type") != "pad":
            return None
        names = action.get("buttons")
        if not isinstance(names, list) or not names or len(names) > HANJUKU_DECISION_MAX_BUTTONS:
            return None
        for name in names:
            if not isinstance(name, str):
                return None
            out.append(name if name in HANJUKU_DECISION_BUTTONS else "other")
    return out[:8]


def _hanjuku_decision_signature(kind, buttons):
    return {"screen_kind": kind, "buttons": buttons}


def _hanjuku_decision_tail(window):
    """Trailing whole repetitions of the newest short signature unit.

    A blind confirm/cancel fallback alternates two different plans, so a plain
    "same plan N times" counter would miss it. Period 1 covers one plan pressed
    over and over, period 2-4 the alternating cycles, and period null means the
    runtime is not repeating at the tail of the sampled window.
    """
    best = None
    for period in range(1, HANJUKU_DECISION_MAX_PERIOD + 1):
        if len(window) < 2 * period:
            continue
        unit = window[-period:]
        repeats = 0
        while (len(window) >= (repeats + 1) * period
               and window[-(repeats + 1) * period:len(window) - repeats * period] == unit):
            repeats += 1
        if repeats < 2:
            continue
        covered = period * repeats
        if best is None or covered > best[0] * best[1]:
            best = (period, repeats, unit)
    if best is None:
        kind, buttons = window[-1]
        return {"period": None, "repeats": 1,
                "signatures": [_hanjuku_decision_signature(
                    kind, None if buttons is None else list(buttons))]}
    period, repeats, unit = best
    return {"period": period, "repeats": repeats,
            "signatures": [_hanjuku_decision_signature(
                kind, None if buttons is None else list(buttons))
                for kind, buttons in unit]}


def _collect_hanjuku_decision_plans(state_dir, now=None):
    """Bounded repeat evidence for the current runtime's planned pad actions.

    A corner that keeps answering with the same input is invisible in the
    chart counters (they only move on purchases, battles and months) and never
    trips the stall watchdog while the cursor keeps blinking. This projects the
    repeated operation itself: the fixed screen-kind vocabulary, allowlisted
    button names, counts, ages and the trailing repeating signature unit.

    Decision reasons, chart steps, general/castle names, frame or decision
    hashes, runtime identifiers, planned hold times and log bodies are never
    read out or emitted.
    """
    empty = dict(status="unavailable", sampled_bytes=None, sampled_lines=None,
                 tail_truncated=None, matched_records=None, rejected_records=None,
                 plan_records=None, window_plans=None, distinct_signatures=None,
                 distinct_screen_kinds=None, screen_kind_counts=None,
                 button_counts=None, top_signature=None, trailing_repeat=None,
                 last_plan_age_sec=None)
    try:
        if now is not None and (type(now) not in (int, float) or not math.isfinite(now) or now < 0):
            return empty
        root = Path(state_dir)
        active, runtime = _hanjuku_active_runtime(root)
        if active is None:
            return empty
        run = _read_hanjuku_scene_record(runtime / "hanjuku_run.json")
        if (not _hanjuku_scene_matches(run, active, schema=False)
                or run.get("playing") is not True
                or run.get("terminal_reason") or run.get("terminal_candidate")):
            return empty
        fd = _open_hanjuku_scene_source(runtime / "hanjuku_decisions.jsonl")
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return empty
            offset = max(0, info.st_size - HANJUKU_DECISION_LOG_MAX_BYTES)
            os.lseek(fd, offset, os.SEEK_SET)
            raw = os.read(fd, HANJUKU_DECISION_LOG_MAX_BYTES + 1)
            truncated = offset > 0 or len(raw) > HANJUKU_DECISION_LOG_MAX_BYTES
            raw = raw[:HANJUKU_DECISION_LOG_MAX_BYTES]
            if offset:
                newline = raw.find(b"\n")
                raw = raw[newline + 1:] if newline >= 0 else b""
            lines = raw.decode("utf-8", errors="replace").splitlines()
            if len(lines) > HANJUKU_DECISION_LOG_MAX_LINES:
                lines = lines[-HANJUKU_DECISION_LOG_MAX_LINES:]
                truncated = True
        finally:
            os.close(fd)
        sampled_bytes, sampled_lines = len(raw), len(lines)
        if not lines:
            return {**empty, "sampled_bytes": sampled_bytes,
                    "sampled_lines": sampled_lines, "tail_truncated": truncated}
        # Compare live records against a clock sampled after this read: main's
        # timestamp predates the other collectors and drops fractional seconds.
        clock = time.time() if now is None else now
        matched = rejected = 0
        signatures = []
        last_plan_age = None
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not _hanjuku_scene_matches(row, active):
                    raise ValueError("unattributed event")
                event = row.get("event")
                if event not in HANJUKU_DECISION_EVENTS:
                    raise ValueError("invalid event")
                age = _hanjuku_scene_age(row.get("at"), clock)
                if age is None:
                    raise ValueError("invalid event age")
            except (ValueError, TypeError, OverflowError, RecursionError):
                rejected += 1
                continue
            matched += 1
            if event != "action_plan":
                continue
            kind = row.get("screen_kind")
            if not isinstance(kind, str) or kind not in HANJUKU_DECISION_SCREEN_KINDS:
                kind = "other"
            buttons = _hanjuku_decision_buttons(row.get("planned_actions"))
            last_plan_age = age if last_plan_age is None else min(last_plan_age, age)
            signatures.append((kind, None if buttons is None else tuple(buttons)))
        out = dict(status="unavailable", sampled_bytes=sampled_bytes,
                   sampled_lines=sampled_lines, tail_truncated=truncated,
                   matched_records=matched, rejected_records=rejected,
                   plan_records=len(signatures), window_plans=None,
                   distinct_signatures=None, distinct_screen_kinds=None,
                   screen_kind_counts=None, button_counts=None,
                   top_signature=None, trailing_repeat=None,
                   last_plan_age_sec=last_plan_age)
        if not signatures:
            return out if rejected else {**out, "status": "available"}
        window = signatures[-HANJUKU_DECISION_WINDOW_PLANS:]
        kinds, buttons_seen, repeats = {}, {}, {}
        for signature in window:
            kind, buttons = signature
            kinds[kind] = kinds.get(kind, 0) + 1
            for name in (buttons or ()):
                buttons_seen[name] = buttons_seen.get(name, 0) + 1
            repeats[signature] = repeats.get(signature, 0) + 1
        # Keep unknown buttons distinct from empty plans without comparing None to tuples.
        ranked = sorted(repeats.items(), key=lambda item: (
            -item[1], item[0][0], item[0][1] is None, item[0][1] or ()))
        top_kind, top_buttons = ranked[0][0]
        out.update(
            status="partial" if rejected else "available",
            window_plans=len(window), distinct_signatures=len(repeats),
            distinct_screen_kinds=len(kinds),
            screen_kind_counts=dict(sorted(
                sorted(kinds.items(), key=lambda item: (-item[1], item[0]))
                [:HANJUKU_DECISION_TOP_KINDS])),
            button_counts={name: buttons_seen.get(name, 0)
                           for name in sorted(HANJUKU_DECISION_BUTTONS | {"other"})},
            top_signature={**_hanjuku_decision_signature(
                top_kind, None if top_buttons is None else list(top_buttons)),
                "count": ranked[0][1]},
            trailing_repeat=_hanjuku_decision_tail(window),
        )
        again = _read_hanjuku_scene_record(root / "game_switch.json")
        if again.get("phase") != "ready" or again.get("active") != active:
            return {**empty, "status": "identity_changed"}
        return out
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return empty


def _collect_soren_game(soren, now):
    """Fixed, read-only progress evidence for the active Soren match."""
    soren = Path(soren)
    path = soren / "game_state.json"
    state = _read_json(path)
    runner = _read_json(soren / "tmp/state/main_strategy_runner_active.json")
    result = {"present": path.is_file(), "readable": isinstance(state, dict),
              "state": "unknown", "age_sec": -1, "founding_seen": None,
              "founding_marker_current": None, "founding_marker_stale": None,
              "make_soren_count": None, "game_count": None, "score": None,
              "pieces_count": None,
              "runner_pid": None, "runner_alive": None}
    if isinstance(state, dict):
        value = state.get("state")
        result["state"] = value if value in {"MOVE", "DROP", "WAITING", "STOP", "GAMEOVER"} else "unknown"
        count = state.get("makeSorenCount")
        result["make_soren_count"] = count if type(count) is int and 0 <= count <= 100000 else None
        score = state.get("score")
        result["score"] = score if type(score) is int and 0 <= score <= 1000000000 else None
        pieces = state.get("pieces")
        result["pieces_count"] = len(pieces) if isinstance(pieces, list) and len(pieces) <= 100000 else None
        try:
            result["age_sec"] = max(0, int(now - path.stat().st_mtime))
        except OSError:
            pass
    result["founding_seen"] = (soren / "tmp/markers/.soviet_created").exists()
    # #2345: the raw marker only says that *some* match founded. Operators need
    # to know whether it still belongs to this board; a stale marker used to
    # read as founding evidence and hid a real GAME OVER for ~15h40m.
    if _FOUNDING_MARKER_IS_CURRENT is not None:
        result["founding_marker_current"] = _FOUNDING_MARKER_IS_CURRENT(soren, path)
        result["founding_marker_stale"] = bool(
            result["founding_seen"] and not result["founding_marker_current"])
    try:
        count = int((soren / "game_count.txt").read_text(encoding="utf-8").strip())
        result["game_count"] = count if 0 <= count <= 100000000 else None
    except (OSError, ValueError):
        pass
    if isinstance(runner, dict):
        pid = runner.get("pid")
        if type(pid) is int and 0 < pid <= 4194304:
            result["runner_pid"] = pid
            try:
                os.kill(pid, 0)
                result["runner_alive"] = True
            except (ProcessLookupError, PermissionError, OSError):
                result["runner_alive"] = False
    return result


# Per-match Soren game-over projection.  Each finished match leaves one
# ``game_history/<end_ts>_score<N>.jsonl`` turn log; the last record carries
# the final board in ``state_snapshot.pieces``.  Reviewing every match-end
# board (top-type histogram, unmerged high pairs, end reason) is the input
# the strategy-improvement loop needs to find recurring bottlenecks, so the
# owner-only diagnostics exposes a bounded summary instead of the raw log.
# Only numeric fields, booleans, the fixed strategy-hash token and a
# charset-filtered end reason are ever projected.
SOREN_GAMEOVER_MAX_GAMES = 3
SOREN_GAMEOVER_TAIL_BYTES = 96 * 1024
SOREN_GAMEOVER_MAX_REASON_LEN = 80
SOREN_GAMEOVER_MAX_PIECES = 100000
SOREN_GAMEOVER_REASON_RE = re.compile(r"[^A-Za-z0-9_|:+\-.]")
SOREN_GAMEOVER_NAME_RE = re.compile(
    r"^(?:wildcard_parallel_\d+_game\d+_|\d{8}_\d{6}_)score\d{1,9}\.jsonl$")


def _soren_gameover_reason(record):
    reason = record.get("decision_reason")
    if not isinstance(reason, str) or not reason:
        return None
    cleaned = SOREN_GAMEOVER_REASON_RE.sub("", reason)[:SOREN_GAMEOVER_MAX_REASON_LEN]
    return cleaned or None


def _soren_gameover_piece(entry):
    """Project one board piece to (bounded type, bounded x)."""
    if not isinstance(entry, dict):
        return None
    piece_type = entry.get("type")
    piece_x = entry.get("x")
    if type(piece_type) is not int or not 1 <= piece_type <= 64:
        return None
    if type(piece_x) not in (int, float) or not -64.0 <= piece_x <= 64.0:
        return None
    return piece_type, round(float(piece_x), 3)


def _soren_gameover_pair_gap(pieces):
    """Min horizontal separation of the highest type that still exists in
    duplicate on the end board — the 'two Russias never merged' bottleneck."""
    by_type = {}
    for piece_type, piece_x in pieces:
        if piece_type >= 10:
            by_type.setdefault(piece_type, []).append(piece_x)
    for piece_type in sorted(by_type, reverse=True):
        xs = sorted(by_type[piece_type])
        if len(xs) < 2:
            continue
        gap = round(min(b - a for a, b in zip(xs, xs[1:])), 3)
        return {"type": piece_type, "count": len(xs), "min_dx": gap}
    return None


def _collect_soren_gameover_one(path, now):
    entry = {"present": True, "readable": False, "age_sec": _file_age_sec(path, now),
             "turns": None, "score": None, "strategy_hash": None,
             "russia_created": None, "type_hist": {}, "top_pair": None,
             "end_reason": None, "deadline_crossed": None,
             "danger_pieces": None, "truncated": False}
    try:
        size = path.stat().st_size
    except OSError:
        entry["present"] = False
        return entry
    try:
        with open(path, "rb") as handle:
            if size > SOREN_GAMEOVER_TAIL_BYTES:
                handle.seek(size - SOREN_GAMEOVER_TAIL_BYTES)
                entry["truncated"] = True
            raw = handle.read(SOREN_GAMEOVER_TAIL_BYTES)
    except OSError:
        return entry
    lines = raw.split(b"\n")
    if entry["truncated"]:
        lines = lines[1:]
    lines = [line for line in lines if line.strip()]
    entry["readable"] = True
    if not lines:
        return entry
    try:
        record = json.loads(lines[-1].decode("utf-8", "replace"))
    except ValueError:
        return entry
    if not isinstance(record, dict):
        return entry
    turn = record.get("turn")
    if type(turn) is int and 0 <= turn <= 1000000:
        entry["turns"] = turn
    score = record.get("score")
    if type(score) is int and 0 <= score <= 10**9:
        entry["score"] = score
    strategy_hash = record.get("strategy_hash")
    if isinstance(strategy_hash, str) and re.fullmatch(r"[0-9a-f]{6,16}", strategy_hash):
        entry["strategy_hash"] = strategy_hash
    russia = record.get("russia_created")
    if isinstance(russia, bool):
        entry["russia_created"] = russia
    if isinstance(record.get("deadline_crossed"), bool):
        entry["deadline_crossed"] = record["deadline_crossed"]
    danger = record.get("danger_piece_count")
    if type(danger) is int and 0 <= danger <= 100000:
        entry["danger_pieces"] = danger
    entry["end_reason"] = _soren_gameover_reason(record)
    snapshot = record.get("state_snapshot")
    pieces_raw = snapshot.get("pieces") if isinstance(snapshot, dict) else None
    if isinstance(pieces_raw, list) and len(pieces_raw) <= SOREN_GAMEOVER_MAX_PIECES:
        pieces = [p for p in (_soren_gameover_piece(e) for e in pieces_raw) if p]
        hist = {}
        for piece_type, _x in pieces:
            if piece_type >= 10:
                key = str(piece_type)
                hist[key] = hist.get(key, 0) + 1
        entry["type_hist"] = hist
        entry["top_pair"] = _soren_gameover_pair_gap(pieces)
    return entry


def _collect_soren_gameover(soren, now):
    """Bounded tail of the newest finished Soren match logs (#gameover-review)."""
    result = {"present": False, "games": []}
    history_dir = Path(soren) / "game_history"
    try:
        candidates = []
        for child in history_dir.iterdir():
            try:
                if (not child.is_file() or child.is_symlink()
                        or not SOREN_GAMEOVER_NAME_RE.fullmatch(child.name)):
                    continue
                candidates.append(child)
            except OSError:
                continue
    except OSError:
        return result
    candidates.sort(key=lambda p: (p.name, p.stat().st_mtime), reverse=True)
    for child in candidates[:SOREN_GAMEOVER_MAX_GAMES]:
        result["games"].append(_collect_soren_gameover_one(child, now))
        result["present"] = True
    return result


# Opt-in stocks/FX paper-trading corners (src/docich/trading/markets/). Both
# markets default to enabled=false; this section only ever reads the same
# fixed config, systemd --user unit state and the worker's own health/
# experiment/report JSON that Runtime already writes. It never reads broker
# credentials, order paths, account identifiers or position prices.
MARKET_PAPER_MARKETS = ("stocks", "fx")
MARKET_PAPER_WORKER_STALE_SEC = 30
MARKET_PAPER_LINGER_USER = "ubuntu"


def _market_paper_config():
    try:
        import tomllib
    except ImportError:
        return {}
    raw = _read_text_capped(PROD_ROOT / "config" / "market-paper.toml", 16384)
    if raw is None:
        return {}
    try:
        data = tomllib.loads(raw)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _linger_enabled(user=MARKET_PAPER_LINGER_USER):
    """Whether `loginctl enable-linger <user>` has been set (own-user marker
    file under /var/lib/systemd/linger/, world-readable; no root needed)."""
    try:
        return Path("/var/lib/systemd/linger", user).is_file()
    except OSError:
        return None


def _systemctl_user(args, timeout=5):
    """Run `systemctl --user <args>` as this same VM-ops session. Returns
    (returncode, stdout) or None when the command cannot run at all (missing
    binary, timeout, no user session bus). A non-zero returncode with output
    (e.g. "inactive") is still a valid answer, not an error."""
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(PROD_ROOT.parent),
        "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
        "LANG": "C.UTF-8",
    }
    try:
        proc = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.returncode, (proc.stdout or "").strip()


def _systemctl_system(args, timeout=5):
    """Run `systemctl <args>` against the *system* manager (no `--user`).
    Returns (returncode, stdout) or None when the command cannot run at all
    (missing binary, timeout). A non-zero returncode with output (e.g.
    "inactive") is still a valid answer, not an error."""
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
    }
    try:
        proc = subprocess.run(
            ["systemctl", *args],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.returncode, (proc.stdout or "").strip()


def _systemctl_scope(scope, args, timeout=5):
    """Read-only `systemctl` query against the ``user`` or ``system`` manager."""
    if scope == "system":
        return _systemctl_system(args, timeout=timeout)
    return _systemctl_user(args, timeout=timeout)


def _unit_is_active(unit, scope="user"):
    result = _systemctl_scope(scope, ["is-active", unit])
    if result is None:
        return None
    _, out = result
    if out in ("active", "activating", "reloading"):
        return True
    if out in ("inactive", "failed", "deactivating", "unknown"):
        return False
    return None


def _unit_is_enabled(unit, scope="user"):
    result = _systemctl_scope(scope, ["is-enabled", unit])
    if result is None:
        return None
    _, out = result
    if out in ("enabled", "enabled-runtime", "static", "alias", "linked", "linked-runtime"):
        return True
    if out in ("disabled", "masked", "masked-runtime", "not-found", "bad"):
        return False
    return None


# --- resolver improve daemon observation (read-only) ----------------------------
#
# #1286 follow-up: the resolver improve daemons (python -m docich.resolver.improve
# --daemon) are long-lived. If one is installed and running, it keeps using the
# production default tmux server until the next restart — the exact path #1284
# fixed for the corner. This section answers "is one running?" directly.

RESOLVER_IMPROVE_UNITS = (
    "docich-resolver-improve.service",
    "docich-resolver-improve-gnurobots.service",
)
# 2026-10-08 VM observation: both units are installed in the *system* manager
# (/etc/systemd/system, root-owned, WantedBy=default.target). A user-scope
# probe therefore answers "not-found" while the daemon is actually running —
# on 2026-10-01 `docich-resolver-improve.service` had been up since 06:18 JST
# and the user-scope-only projection reported it absent (#1286). Read both
# scopes; a running unit in either manager is a running daemon.
RESOLVER_IMPROVE_SCOPES = ("system", "user")


def _resolver_unit_scopes(unit):
    return {
        scope: {
            "active": _unit_is_active(unit, scope=scope),
            "enabled": _unit_is_enabled(unit, scope=scope),
        }
        for scope in RESOLVER_IMPROVE_SCOPES
    }


def _aggregate_scope_flag(values):
    """True when any scope says True, False when any says False, else None.

    Unknown readings never mask a known one: a unit the system manager runs is
    reported active even when the user-scope probe cannot answer.
    """
    if any(value is True for value in values):
        return True
    if any(value is False for value in values):
        return False
    return None


def _collect_resolver_daemon():
    """Active/enabled state of the resolver improve daemons (#1286 follow-up).

    ``active`` / ``enabled`` aggregate the system and user managers; ``scopes``
    keeps the per-manager readings so a partial read is never flattened into
    "absent".
    """
    units = {}
    for unit in RESOLVER_IMPROVE_UNITS:
        scopes = _resolver_unit_scopes(unit)
        units[unit] = {
            'active': _aggregate_scope_flag(
                [scopes[scope]['active'] for scope in RESOLVER_IMPROVE_SCOPES]),
            'enabled': _aggregate_scope_flag(
                [scopes[scope]['enabled'] for scope in RESOLVER_IMPROVE_SCOPES]),
            'scopes': scopes,
        }
    return {'schema_version': 2, 'units': units}


CC_ADAPTER_DEFAULT_PORT = 4100


def _probe_cc_adapter(port, timeout=1.0):
    """Read-only loopback GET of the CC adapter ``/healthz`` (docich#2894).

    Self-contained on purpose: the gateway copies only a fixed file set into
    its collector checkout, so this must not import ``docich.cc_translation_adapter``.
    Returns ``{"state": "ok", "upstream": ...}`` or a state in
    {"unreachable", "invalid"}; the body is reduced to the upstream name.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as response:
            body = json.loads(response.read(4096).decode("utf-8"))
    except Exception:
        return {"state": "unreachable"}
    if not isinstance(body, dict) or body.get("status") != "ok" or not isinstance(
        body.get("upstream"), str
    ):
        return {"state": "invalid"}
    health = {"state": "ok", "upstream": body["upstream"]}
    failures = body.get("consecutive_failures")
    if isinstance(failures, int) and not isinstance(failures, bool) and failures >= 0:
        health["consecutive_failures"] = failures
    kind = body.get("last_failure_kind")
    if isinstance(kind, str) and kind:
        health["last_failure_kind"] = kind
    return health


def _collect_cc_translation_adapter():
    """Read-only healthz of the CC translation adapter (docich#2894).

    Reports the probe state, the upstream name the adapter advertises, and its
    failure counters only; no prompt, key, or response body is read into the
    envelope.
    """
    port = CC_ADAPTER_DEFAULT_PORT
    raw_port = os.environ.get("DOCICH_CC_ADAPTER_PORT", "")
    if raw_port.isdigit() and 1 <= int(raw_port) <= 65535:
        port = int(raw_port)
    health = _probe_cc_adapter(port)
    return {
        "port": port,
        "state": health["state"],
        "upstream": health.get("upstream"),
        "consecutive_failures": health.get("consecutive_failures"),
        "last_failure_kind": health.get("last_failure_kind"),
    }


GAME_SWITCH_WATCHDOG_UNIT = "docich-game-switch-fifo.timer"


def _collect_game_switch_watchdog():
    """Active/enabled state of the game-switch FIFO watchdog timer (#1041).

    The watchdog (docich-game-switch-fifo.timer / maintain-fifo) is the
    recovery path for expired draining. If it is not running, an expired
    draining request stays stuck forever.
    """
    result = {
        'timer_active': _unit_is_active(GAME_SWITCH_WATCHDOG_UNIT),
        'timer_enabled': _unit_is_enabled(GAME_SWITCH_WATCHDOG_UNIT),
    }
    # Latest service result from the timer's unit
    show = _systemctl_user(["show", GAME_SWITCH_WATCHDOG_UNIT, "--property", "ExecMainStatus,ExecMainCode,Result,ActiveEnterTimestamp"])
    if show is not None:
        _, out = show
        props = {}
        for line in out.splitlines():
            if '=' in line:
                key, _, value = line.partition('=')
                props[key.strip()] = value.strip()
        result['last_exit_code'] = int(props['ExecMainCode']) if props.get('ExecMainCode', '').lstrip('-').isdigit() else None
        result['last_result'] = props.get('Result') or None
        result['last_active_at'] = props.get('ActiveEnterTimestamp') or None
    return result


CORNER_ROTATION_LEGACY_SERVICE = "docich-retro-corner.service"
CORNER_ROTATION_LEGACY_TIMER = "docich-retro-corner.timer"
CORNER_ROTATION_CANONICAL_SERVICE = "docich-corner-rotation.service"
CORNER_ROTATION_CANONICAL_TIMER = "docich-corner-rotation.timer"


def _collect_system_legacy_rotation_owner(canonical_timer_active):
    """Sanitized projection of the hand-installed system-scope rotation owner.

    The canonical user timer and the system-scope ``docich-soren91-corner``
    unit compete for the same rotation lock, so a host that has both can show a
    healthy user timer while the legacy unit owns every tick. Only booleans and
    the duplicate-owner verdict leave this collector; unit paths, unit bodies
    and command lines never do.
    """
    service_active = _unit_is_active(SYSTEM_LEGACY_ROTATION_SERVICE, scope="system")
    timer_active = _unit_is_active(SYSTEM_LEGACY_ROTATION_TIMER, scope="system")
    projected = {
        "service_active": service_active,
        "service_enabled": _unit_is_enabled(SYSTEM_LEGACY_ROTATION_SERVICE, scope="system"),
        "timer_active": timer_active,
        "timer_enabled": _unit_is_enabled(SYSTEM_LEGACY_ROTATION_TIMER, scope="system"),
    }
    duplicate = None
    if canonical_timer_active is not None:
        duplicate = bool(
            canonical_timer_active is True
            and (service_active is True or timer_active is True)
        )
    return {"system_legacy": projected, "duplicate_owner": duplicate}


def _collect_corner_rotation_timer_alias():
    """Fixed projection of corner rotation timer alias state (#1092).

    The deploy hook (ensure_corner_rotation_timer.sh) fails with exit 23
    when the legacy alias pair is inconsistent (one side only, or wrong
    target). This projection makes the alias state directly observable in
    diagnostics without publishing paths or unit file contents.
    """
    # The gateway deliberately sets HOME=/tmp. Use the same reviewed user
    # unit root as _rotation_timer_selection(), rather than that scrubbed HOME.
    unit_dir = PROD_ROOT.parent / ".config" / "systemd" / "user"
    legacy_service = unit_dir / CORNER_ROTATION_LEGACY_SERVICE
    legacy_timer = unit_dir / CORNER_ROTATION_LEGACY_TIMER
    service_is_link = legacy_service.is_symlink()
    timer_is_link = legacy_timer.is_symlink()
    service_target = legacy_service.resolve().name if service_is_link else None
    timer_target = legacy_timer.resolve().name if timer_is_link else None
    pair_valid = (service_is_link and timer_is_link
                  and service_target == CORNER_ROTATION_CANONICAL_SERVICE
                  and timer_target == CORNER_ROTATION_CANONICAL_TIMER)
    return {
        'schema_version': 1,
        'legacy_service_alias': service_is_link,
        'legacy_timer_alias': timer_is_link,
        'legacy_service_target': service_target,
        'legacy_timer_target': timer_target,
        'legacy_alias_pair_valid': pair_valid,
        'canonical_service_present': (unit_dir / CORNER_ROTATION_CANONICAL_SERVICE).exists(),
        'canonical_timer_present': (unit_dir / CORNER_ROTATION_CANONICAL_TIMER).exists(),
    }


# --- webui unit / served-UI observation (read-only) ---------------------------
#
# The webui is a long-running process, so "deployed" and "what the operator
# sees" can diverge: another instance holding the port, a unit installed from
# a different checkout, or a unit that never came back after a restart. This
# section answers only that question. Everything published is a bool / int /
# null — no path, no cmdline, no response bytes — and severity is unchanged
# (the webui is optional; see wiki/WebUI.md).

WEBUI_UNIT = "docich-webui.service"
WEBUI_PORT_DEFAULT = 8787
WEBUI_HTTP_TIMEOUT_SEC = 4
WEBUI_MAX_HTML_BYTES = 1_000_000
WEBUI_SOURCE_MAX_BYTES = 4_000_000
WEBUI_INDEX_RE = re.compile(r'INDEX_HTML = r"""(.*?)"""', re.S)


def _webui_config_port():
    """Port the service binds, read from the same config it reads."""
    try:
        import tomllib

        with open(PROD_ROOT / "config" / "docich.toml", "rb") as fh:
            cfg = tomllib.load(fh).get("webui") or {}
        port = int(cfg.get("port", WEBUI_PORT_DEFAULT))
    except Exception:
        return WEBUI_PORT_DEFAULT
    return port if 0 < port < 65536 else WEBUI_PORT_DEFAULT


def _webui_unit_dir():
    return PROD_ROOT.parent / ".config" / "systemd" / "user"


def _webui_deployed_index_digest():
    """Digest of the deployed resource HTML (legacy inline source if absent)."""
    resources = PROD_ROOT / "src" / "docich" / "webui_resources"
    if resources.exists():
        try:
            with (resources / "index.html").open("rb") as stream:
                html = stream.read(WEBUI_MAX_HTML_BYTES + 1)
            with (resources / "manifest.json").open("rb") as stream:
                manifest_bytes = stream.read(4097)
            if len(html) > WEBUI_MAX_HTML_BYTES or len(manifest_bytes) > 4096:
                return None
            manifest = json.loads(manifest_bytes)
            digest = hashlib.sha256(html)
            if manifest.get("schema") != 1 or manifest.get("files", {}).get("index.html") != digest.hexdigest():
                return None
            return digest.digest()
        except (OSError, ValueError, TypeError, AttributeError):
            return None
    path = PROD_ROOT / "src" / "docich" / "webui.py"
    try:
        if path.stat().st_size > WEBUI_SOURCE_MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    match = WEBUI_INDEX_RE.search(text)
    if not match:
        return None
    return hashlib.sha256(match.group(1).encode("utf-8")).digest()


def _webui_fetch(port):
    """Bounded loopback GET of the webui index.

    Returns ``(body, error)`` with error in {None, "unreachable", "too_large"};
    never raises and never trusts a proxy (loopback only)."""
    url = f"http://127.0.0.1:{port}/"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    limit = WEBUI_MAX_HTML_BYTES
    body = bytearray()
    try:
        with opener.open(url, timeout=WEBUI_HTTP_TIMEOUT_SEC) as resp:
            length = resp.headers.get("Content-Length") if resp.headers is not None else None
            if length:
                try:
                    if int(length) > limit:
                        return b"", "too_large"
                except ValueError:
                    pass
            while len(body) <= limit:
                chunk = resp.read(min(65536, limit + 1 - len(body)))
                if not chunk:
                    break
                body += chunk
    except Exception:
        return b"", "unreachable"
    if len(body) > limit:
        return bytes(body), "too_large"
    return bytes(body), None


def _webui_unit_properties():
    """(MainPID, NRestarts) from one `systemctl --user show`, or None each."""
    main_pid = n_restarts = None
    result = _systemctl_user(
        ["show", WEBUI_UNIT, "--property=MainPID", "--property=NRestarts"], timeout=4
    )
    if result is None:
        return None, None
    _, out = result
    match = re.search(r"(?m)^MainPID=(\d+)$", out)
    if match:
        main_pid = int(match.group(1))
    match = re.search(r"(?m)^NRestarts=(\d+)$", out)
    if match:
        n_restarts = int(match.group(1))
    return main_pid, n_restarts


def _listen_inodes(port):
    """Socket inodes in TCP_LISTEN state on ``port``; None without /proc."""
    if not Path("/proc/net/tcp").exists() and not Path("/proc/net/tcp6").exists():
        return None
    inodes = set()
    for name in ("tcp", "tcp6"):
        try:
            text = Path("/proc/net", name).read_text(encoding="ascii", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 10 or parts[3] != "0A":
                continue
            try:
                if int(parts[1].rsplit(":", 1)[1], 16) != port:
                    continue
            except (IndexError, ValueError):
                continue
            inodes.add(parts[9])
    return inodes


def _pid_owns_socket(pid, inodes):
    """True when pid holds one of inodes; False / None when it cannot."""
    read_any = False
    try:
        # NOTE: Path(...).iterdir() is lazy, so a missing /proc/<pid> raises
        # FileNotFoundError on iteration, not on creation.
        for fd in Path(f"/proc/{pid}/fd").iterdir():
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            read_any = True
            if target.startswith("socket:[") and target[8:-1] in inodes:
                return True
    except FileNotFoundError:
        return False
    except OSError:
        return None
    if not read_any:
        return None
    return False


def _listener_is_unit(port, main_pid):
    """Is the unit's MainPID the process listening on the webui port?"""
    inodes = _listen_inodes(port)
    if inodes is None:
        return None
    if not inodes:
        return False
    if main_pid is None:
        return None
    if main_pid <= 0:
        return False
    return _pid_owns_socket(main_pid, inodes)


def _collect_webui():
    """Bounded observation: is the deployed UI what the operator can see?"""
    port = _webui_config_port()
    unit_file = (_webui_unit_dir() / WEBUI_UNIT).is_file()
    active = _unit_is_active(WEBUI_UNIT)
    enabled = _unit_is_enabled(WEBUI_UNIT)
    main_pid, n_restarts = _webui_unit_properties()
    listener = _listener_is_unit(port, main_pid)
    expected = _webui_deployed_index_digest()
    body, error = _webui_fetch(port)
    reachable = error in (None, "too_large")
    matches = None
    if reachable and expected is not None:
        if error == "too_large":
            matches = False
        else:
            matches = hashlib.sha256(body).digest() == expected
    return {
        "unit_file": unit_file,
        "unit_active": active,
        "unit_enabled": enabled,
        "main_pid": main_pid,
        "n_restarts": n_restarts,
        "served_port": port,
        "served_reachable": reachable,
        "served_matches_deployed": matches,
        "listener_is_unit": listener,
    }


def _market_paper_report_age_sec(sqlite_path, market, now):
    if not sqlite_path.is_file():
        return -1
    try:
        conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return -1
    try:
        conn.execute("PRAGMA query_only=1")
        row = conn.execute(
            "SELECT id FROM reports WHERE id LIKE ? ORDER BY id DESC LIMIT 1",
            (f"{market}:%",),
        ).fetchone()
    except sqlite3.Error:
        return -1
    finally:
        conn.close()
    if not row or not isinstance(row[0], str) or ":" not in row[0]:
        return -1
    try:
        end_ts = int(row[0].rsplit(":", 1)[1])
    except ValueError:
        return -1
    return int(now - end_ts) if end_ts > 0 else -1


def _collect_one_market_paper(state_dir, market, now, market_cfg, unit_dir):
    unit = f"docich-market-worker@{market}.service"
    worker_root = state_dir / "market-paper" / market
    health_path = worker_root / "health.json"
    experiment_path = worker_root / "experiment-status.json"
    sqlite_path = worker_root / "paper.sqlite3"

    h_present, h_readable, h_data = _load_state_file(health_path)
    health_status = _bounded_str(h_data.get("status"), 32) if h_readable else None
    health_age_sec = _file_age_sec(health_path, now) if h_present else -1
    market_as_of = _finite_number(h_data.get("market_as_of")) if h_readable else None
    positions = h_data.get("positions") if h_readable else None
    pending_liquidation = (
        h_data.get("pending_liquidation")
        if h_readable and isinstance(h_data.get("pending_liquidation"), bool)
        else None
    )
    risk_stopped = (
        h_data.get("risk_stopped") if h_readable and isinstance(h_data.get("risk_stopped"), bool) else None
    )
    accepted_quotes = h_data.get("accepted_quotes") if h_readable else None
    rejected_quotes = h_data.get("rejected_quotes") if h_readable else None

    e_present, e_readable, e_data = _load_state_file(experiment_path)

    corner_active = None
    if market == "stocks":
        c_present, c_readable, c_data = _load_state_file(state_dir / f"market-{market}-corner.json")
        if c_readable:
            corner_active = c_data.get("status") == "active"
        elif not c_present:
            corner_active = False

    # install_units() (manage_market_paper_units.sh) writes the shared
    # systemd *template* file (docich-market-worker@.service, no instance
    # name) once for both markets; systemd resolves the per-market instance
    # name (docich-market-worker@<market>.service, used for is-active/
    # is-enabled below) from that same template file at query/start time.
    try:
        unit_installed = (unit_dir / "docich-market-worker@.service").is_file()
    except OSError:
        unit_installed = False

    return {
        "enabled": market_cfg.get("enabled") is True,
        "mode": _bounded_str(market_cfg.get("mode"), 16),
        "unit_installed": unit_installed,
        "unit_active": _unit_is_active(unit),
        "unit_enabled": _unit_is_enabled(unit),
        "health_present": h_present,
        "health_readable": h_readable,
        "health_status": health_status,
        "health_age_sec": health_age_sec,
        "worker_stale": bool(h_present and health_age_sec > MARKET_PAPER_WORKER_STALE_SEC),
        "feed_unavailable": health_status == "price_feed_unavailable",
        "last_quote_age_sec": int(now - market_as_of) if market_as_of else -1,
        "market_as_of_raw": market_as_of,
        "pending_liquidation": pending_liquidation,
        "risk_stopped": risk_stopped,
        "positions_count": len(positions) if isinstance(positions, dict) else None,
        "accepted_quotes": _bounded_int(accepted_quotes) if isinstance(accepted_quotes, int) else None,
        "rejected_quotes": (
            [_bounded_str(s, 20) for s in rejected_quotes[:10]] if isinstance(rejected_quotes, list) else None
        ),
        "experiment_present": e_present,
        "experiment_status": _bounded_str(e_data.get("status"), 32) if e_readable else None,
        "experiment_age_sec": _file_age_sec(experiment_path, now) if e_present else -1,
        "sqlite_present": sqlite_path.is_file(),
        "last_report_age_sec": _market_paper_report_age_sec(sqlite_path, market, now),
        "corner_active": corner_active,
    }


def _collect_market_paper(state_dir, now, unit_dir=None):
    """Sanitized read-only view of the opt-in stocks/FX paper-trading
    corners. A failure anywhere degrades a field to null/false; it never
    raises, so a bug here can never break the rest of diagnostics."""
    if unit_dir is None:
        unit_dir = PROD_ROOT.parent / ".config" / "systemd" / "user"
    state_dir = Path(state_dir)
    try:
        config = _market_paper_config()
    except Exception:
        config = {}
    try:
        unit_dir_entries = sorted(p.name for p in unit_dir.iterdir())[:20] if unit_dir.is_dir() else []
    except OSError:
        unit_dir_entries = []
    payload = {
        "config_readable": bool(config),
        "linger_enabled": _linger_enabled(),
        "prod_root": str(PROD_ROOT),
        "unit_dir": str(unit_dir),
        "unit_dir_exists": unit_dir.is_dir(),
        "unit_dir_entries": unit_dir_entries,
    }
    for market in MARKET_PAPER_MARKETS:
        market_cfg = config.get(market)
        if not isinstance(market_cfg, dict):
            market_cfg = {}
        try:
            payload[market] = _collect_one_market_paper(state_dir, market, now, market_cfg, unit_dir)
        except Exception:
            payload[market] = {"error": "collect_failed"}
    return payload


def _count_map_matches(items, counts, keys):
    if not isinstance(items, list) or not isinstance(counts, dict):
        return False
    total = 0
    for key in keys:
        value = counts.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return False
        total += value
    return total == len(items)


def _paused_workers_actionable(workers):
    paused = workers.get("paused") if isinstance(workers, dict) else None
    if not isinstance(paused, list) or not paused:
        return bool(paused)
    counts = workers.get("pause_ownership")
    if not _count_map_matches(paused, counts, PAUSE_OWNERS):
        return True
    return counts.get("unknown", 0) > 0


def _unregistered_workers_actionable(workers):
    unregistered = workers.get("unregistered") if isinstance(workers, dict) else None
    if not isinstance(unregistered, list) or not unregistered:
        return bool(unregistered)
    counts = workers.get("unregistered_health")
    if not _count_map_matches(unregistered, counts, UNREGISTERED_HEALTH):
        return True
    return any(counts.get(key, 0) > 0 for key in ("alive", "paused", "unknown"))


def _worker_down_severity(workers, lifecycle_pause=None):
    """Return the severity contributed by required-worker down/stale state.

    Returns "critical" when a required worker is stale or down without evidence
    of an active lifecycle handover, "warn" when a required worker is down but
    an active lifecycle handover is proven to be holding it, or None when no
    required worker is down or stale.
    """
    required_down = workers.get("required_down") if isinstance(workers, dict) else None
    required_down = required_down or []
    required_stale = workers.get("required_stale") if isinstance(workers, dict) else None
    required_stale = required_stale or []
    # Fail-safe: a required worker that is down only becomes a WARN (instead of
    # CRITICAL) when the lifecycle broker proves an active handover is holding
    # it.  Without that evidence the original CRITICAL verdict stands, so an
    # ordinary crash is never hidden behind a lifecycle excuse.
    lifecycle_handover_active = (
        isinstance(lifecycle_pause, dict)
        and lifecycle_pause.get("active") is True
        and lifecycle_pause.get("waiting_for") == "lifecycle_handover"
    )
    if required_stale:
        return "critical"
    if not required_down:
        return None
    if not lifecycle_handover_active:
        return "critical"
    return "warn"


# Fixed names for every condition that can raise ``status`` above ``ok``
# (#3658). The map is emitted under ``severity_triggers`` so the public runtime
# summary can name the branch that fired instead of showing ``warn`` next to
# all-zero actionable counters. It is computed at severity time -- before
# ``_diagnostics_budget`` may stub the evidence sections -- and the key is in
# ``_HARD_KEEP`` so the trigger names survive even when the section that
# caused them does not.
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
    "severity_unattributed",
)

# docich#5708: canonical phases in which a switch waits on the old runtime
# (round boundary / quiesce / stop).  Holding one past ``deadline_at`` means
# the driver could not finish *or* cancel it -- the 2026-11-26 NetHack drain
# sat there ~3.5 h with no alert.  A short grace absorbs the seconds a live
# driver legitimately needs to notice the deadline and cancel.
GAME_SWITCH_WAITING_PHASES = frozenset({"draining", "quiescing", "stopping"})
GAME_SWITCH_EXPIRED_GRACE_SEC = 120


def _game_switch_in_flight_expired(game_switch):
    if not isinstance(game_switch, dict) or game_switch.get("readable") is not True:
        return False
    overdue = game_switch.get("deadline_overdue_sec")
    return (
        game_switch.get("phase") in GAME_SWITCH_WAITING_PHASES
        and game_switch.get("deadline_expired") is True
        and isinstance(overdue, int)
        and not isinstance(overdue, bool)
        and overdue >= GAME_SWITCH_EXPIRED_GRACE_SEC
    )


def _positive_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonnegative_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _opencode_retention_health_triggers(opencode_retention):
    triggers = {
        "opencode_retention_attempt_unreadable": False,
        "opencode_retention_attempt_stale": False,
        "opencode_retention_attempt_unhealthy_status": False,
        "opencode_retention_timer_inactive": False,
    }
    if not isinstance(opencode_retention, dict):
        return triggers
    attempt = opencode_retention.get("attempt")
    if not isinstance(attempt, dict) or attempt.get("present") is not True:
        return triggers
    triggers["opencode_retention_attempt_unreadable"] = attempt.get("readable") is not True
    triggers["opencode_retention_attempt_stale"] = attempt.get("stale") is True
    triggers["opencode_retention_attempt_unhealthy_status"] = (
        attempt.get("status") in {"failed", "deferred", "gate_timeout", "unknown"}
    )
    timer = opencode_retention.get("timer")
    triggers["opencode_retention_timer_inactive"] = (
        not isinstance(timer, dict) or timer.get("active") is not True
    )
    return triggers


def _severity_report(workers, queues, ai, improvement, corners=None, hanjuku_resume=None, lifecycle_pause=None, opencode_retention=None, corner_bgm=None):
    """Evaluate every severity condition and name the branches that fired.

    Returns ``{"status": ..., "triggers": {name: bool}}``. Unlike the former
    early-return ladder, every warn condition is evaluated so the payload can
    carry all contributing triggers; ``status`` keeps the exact same value as
    before.
    """
    triggers = {name: False for name in SEVERITY_TRIGGERS}
    worker_down_sev = _worker_down_severity(workers, lifecycle_pause)
    workers = workers if isinstance(workers, dict) else {}
    queues = queues if isinstance(queues, dict) else {}
    ai = ai if isinstance(ai, dict) else {}
    improvement = improvement if isinstance(improvement, dict) else {}
    triggers["required_worker_stale"] = bool(workers.get("required_stale"))
    triggers["required_worker_down"] = bool(workers.get("required_down"))
    # A detached resume claim is an actionable operational condition: raise it
    # through the runtime health alert so the owner is notified within hours
    # (#2870). Normal claimed/queued/verified transitions must not trigger.
    triggers["hanjuku_resume_detached_claim"] = (
        isinstance(hanjuku_resume, dict)
        and hanjuku_resume.get("status") == "detached_claim"
    )
    retro = corners.get("retro_corner") if isinstance(corners, dict) else None
    triggers["retro_corner_recovery_required"] = (
        isinstance(retro, dict) and retro.get("recovery_required") is True
    )
    # A latched common rotation stops every automatic corner while the shared
    # plane stays healthy, so it must reach the runtime health alert (#986).
    rotation = corners.get("corner_rotation") if isinstance(corners, dict) else None
    triggers["corner_rotation_recovery_required"] = (
        isinstance(rotation, dict) and rotation.get("status") == "recovery_required"
    )
    # A wait held on one unchanged reason well past next_due_at is the wedge
    # symptom from #4333: the slot wants to fire but cannot. The ledger
    # reason itself is ambiguous, so the projection pre-ages it.
    triggers["corner_rotation_overdue"] = (
        isinstance(rotation, dict) and rotation.get("waiting_overdue") is True
    )
    triggers["game_switch_in_flight_expired"] = _game_switch_in_flight_expired(
        corners.get("game_switch") if isinstance(corners, dict) else None
    )
    # Both BGM owner units running at once is never a valid handoff state;
    # without a severity branch the fail-closed corner_bgm projection would
    # stay invisible to the runtime health alert.
    triggers["corner_bgm_split_brain"] = (
        isinstance(corner_bgm, dict) and corner_bgm.get("ownership") == "split_brain"
    )
    triggers["paused_workers_actionable"] = _paused_workers_actionable(workers)
    triggers["unregistered_workers_actionable"] = _unregistered_workers_actionable(workers)
    triggers["worker_duplicates"] = bool(workers.get("duplicates"))
    triggers["worker_zombies"] = bool(workers.get("zombies"))
    triggers["stale_locks"] = _positive_count(queues.get("stale_locks"))
    # radio_prepass is an optional pre-pass: its all_failed / budget_exhausted
    # iterations are structural (8-candidate chain vs 60s/30s cap, docich#3657)
    # and only cost a skipped corner generation, so they must not raise WARN.
    # budget_exhausted never feeds this gate anyway; only the all_failed count
    # needs the prepass contribution subtracted. queue_giveups and every other
    # component's all_failed still signal real provider outages (docich#3661).
    all_failed_components = ai.get("all_failed_components")
    all_failed_components = all_failed_components if isinstance(all_failed_components, dict) else {}
    raw_all_failed = ai.get("all_failed")
    prepass_all_failed = all_failed_components.get("radio_prepass", 0)
    actionable_all_failed = (
        raw_all_failed - prepass_all_failed
        if _nonnegative_int(raw_all_failed) and _nonnegative_int(prepass_all_failed)
        else 0
    )
    triggers["ai_all_failed"] = actionable_all_failed > 0
    triggers["ai_queue_giveups"] = _positive_count(ai.get("queue_giveups"))
    triggers["improvement_stale"] = bool(improvement.get("stale"))
    triggers["improvement_retry_pending"] = bool(improvement.get("retry_pending"))
    # An adopted strategy that never reached the reviewed lineage (docich#657,
    # #2489) is an actionable regression even while the loop itself keeps
    # running. A later successful/no-change persist overwrites the status and
    # clears the durable failure record.
    persist = improvement.get("persist")
    persist = persist if isinstance(persist, dict) else {}
    triggers["improvement_persist_fail"] = persist.get("result") == "fail"
    triggers["improvement_persist_stale"] = bool(persist.get("stale"))
    triggers["improvement_persist_unreadable"] = (
        bool(persist.get("present")) and not persist.get("readable")
    )
    # clone_missing is only actionable while the improve loop is running; a
    # projection deployment without soren-persist is normal when it is idle.
    failure = persist.get("last_failure")
    triggers["improvement_persist_failure"] = (
        isinstance(failure, dict)
        and (failure.get("reason") != "clone_missing" or bool(improvement.get("running")))
    )
    triggers["improvement_persist_clone_disappeared"] = (
        persist.get("clone_present") is False
        and (
            bool(improvement.get("running"))
            or persist.get("last_success_at") is not None
        )
    )
    triggers.update(_opencode_retention_health_triggers(opencode_retention))
    status = (
        "critical" if worker_down_sev == "critical"
        else "warn" if any(triggers.values())
        else "ok"
    )
    if status in {"warn", "critical"} and not any(triggers.values()):
        triggers["severity_unattributed"] = True
    return {"status": status, "triggers": triggers}


def _severity(workers, queues, ai, improvement, corners=None, hanjuku_resume=None, lifecycle_pause=None, opencode_retention=None, corner_bgm=None):
    return _severity_report(
        workers, queues, ai, improvement, corners, hanjuku_resume, lifecycle_pause,
        opencode_retention=opencode_retention, corner_bgm=corner_bgm
    )["status"]


def _enforce_severity_trigger_invariant(payload):
    """Name an otherwise-unexplained WARN/CRITICAL at the output boundary.

    Trigger evaluation happens before budget compaction, while gateway-side
    augmentation can add further severity after the collector has finished.
    Re-checking the final payload prevents a transformation in either layer
    from emitting a top-level WARN/CRITICAL with every fixed trigger false.
    Only boolean True is evidence; malformed truthy values do not satisfy the
    invariant.
    """
    if not isinstance(payload, dict) or payload.get("status") not in {"warn", "critical"}:
        return payload
    triggers = payload.get("severity_triggers")
    if not isinstance(triggers, dict):
        triggers = {}
        payload["severity_triggers"] = triggers
    if not any(value is True for value in triggers.values()):
        triggers["severity_unattributed"] = True
    return payload


# Fixed v1 Soren91 sent-to-sent metrics, never game acceptance or raw records.
DROP_STAGES = ('capture', 'analyze', 'ranking', 'decide', 'input', 'holdInput',
               'cooldown', 'poll', 'overlap', 'unattributed')
DROP_CALLS = DROP_STAGES[:-2]
# Top-level loop stages as written by the v1 `flush()` (no holdInput / overlap /
# unattributed). Used for the open-attempt projection.
DROP_LOOP_STAGES = ('capture', 'analyze', 'ranking', 'decide', 'input',
                    'cooldown', 'poll')
DROP_REASONS = ('unknown-current', 'uncalibrated', 'invalid-board', 'confirm-frame',
                'preview-changed', 'board-moving', 'stable', 'stable-slow-advance',
                'non-move', 'other')
DROP_OUTCOMES = ('observe', 'hold-sent', 'drop-sent', 'error')
# Mirrors SAFE_FAILURE_CLASSES in soviet_now `soren91/loop_metrics.mjs`. A class
# added upstream is reported as the fixed label `unknown`, never as raw text.
DROP_FAILURE_CLASSES = (
    'capture-budget-exhausted', 'capture-session-busy', 'capture-timeout',
    'capture-invalid-geometry', 'capture-invalid-png', 'capture-invalid-jpeg',
    'capture-invalid-image', 'capture-pixel-scale-mismatch',
    'capture-geometry-changed', 'input-stale-observation',
    'input-calibration-mismatch', 'input-geometry-changed', 'other',
)
DROP_INTERVAL_KEYS = ('samples', 'last', 'p50', 'p95', 'max')
DROP_MAX_BYTES = 2 * 1024 * 1024


def _drop_number(value, integer=False):
    return (type(value) in (int, float) and math.isfinite(value)
            and 0 <= value <= 9007199254740991
            and (not integer or type(value) is int))


def _drop_stats(values):
    if not values:
        return dict.fromkeys(('mean', 'median', 'p95', 'max', 'total'))
    values = sorted(values)
    return {k: round(v, 6) for k, v in {
        'mean': sum(values) / len(values),
        'median': values[math.ceil(len(values) * .5) - 1],
        'p95': values[math.ceil(len(values) * .95) - 1],
        'max': values[-1], 'total': sum(values),
    }.items()}


def _drop_summary(rows):
    total = sum(r['durationMs'] for r in rows)
    phases = {}
    for stage in ('interval', *DROP_STAGES):
        values = [r['durationMs'] if stage == 'interval' else r['stageMs'][stage]
                  for r in rows]
        phases[stage] = {
            **_drop_stats([v / 1000 for v in values]),
            'sharePercent': round(sum(values) / total * 100, 6) if total else None,
            'calls': sum(r['phaseCalls'][stage] for r in rows)
                     if rows and stage in DROP_CALLS else None,
        }
    return {'samples': len(rows), 'phasesSeconds': phases,
            'observations': sum(r['observations'] for r in rows),
            'holds': sum(r['holds'] for r in rows),
            'errors': sum(r['errors'] for r in rows),
            'reasonCounts': {k: sum(r['reasonCounts'][k] for r in rows) for k in DROP_REASONS}}


def _drop_current_summary(data):
    """Bounded projection of the currently open loop attempt in the metrics file.

    The legacy top-level counters are rewritten while the bot loop is alive,
    including while it never reaches a drop. They are the only read-only
    evidence of what the loop is doing now: a plot that sends no drop has no
    completed ``dropProfile.records`` at all, so ``all`` stays empty. Only
    fixed enums and finite numbers are published; every unexpected or
    oversized value degrades to ``null`` / ``unknown`` and raw text, paths,
    error messages and free-form reasons are never emitted.
    """
    outcome = data.get('outcome')
    if outcome not in DROP_OUTCOMES:
        outcome = 'unknown'
    counters = {}
    for key in ('observations', 'holds'):
        value = data.get(key)
        counters[key] = value if _drop_number(value, True) else None
    raw_stages = data.get('stageMs')
    stage_ms = {}
    for stage in DROP_LOOP_STAGES:
        value = raw_stages.get(stage) if isinstance(raw_stages, dict) else None
        stage_ms[stage] = value if _drop_number(value) else None
    raw_reasons = data.get('reasonCounts')
    reason_counts = {}
    for reason in DROP_REASONS:
        value = raw_reasons.get(reason) if isinstance(raw_reasons, dict) else None
        reason_counts[reason] = value if _drop_number(value, True) else None
    last_failure = None
    raw_failure = data.get('lastFailure')
    if isinstance(raw_failure, dict):
        stage = raw_failure.get('stage')
        error_class = raw_failure.get('errorClass')
        last_failure = {
            'stage': stage if stage in DROP_LOOP_STAGES else 'unknown',
            'errorClass': error_class if error_class in DROP_FAILURE_CLASSES else 'unknown',
        }
    raw_intervals = data.get('dropSentIntervalMs')
    intervals = {}
    for key in DROP_INTERVAL_KEYS:
        value = raw_intervals.get(key) if isinstance(raw_intervals, dict) else None
        intervals[key] = value if _drop_number(value, key == 'samples') else None
    return {
        'outcome': outcome,
        'observations': counters['observations'],
        'holds': counters['holds'],
        'stageMs': stage_ms,
        'reasonCounts': reason_counts,
        'lastFailure': last_failure,
        'dropSentIntervals': intervals,
    }


def _drop_profile_summary(data):
    p = data.get('dropProfile')
    current = _drop_current_summary(data)
    # The open attempt stays observable even when the completed-interval
    # schema is unknown/unsupported: it is the only view of a stalled loop.
    invalid = {'profileStatus': 'invalid', 'current': current}
    if p is None:
        return {'profileStatus': 'missing', 'current': current}
    if (type(data.get('schemaVersion')) is not int or data['schemaVersion'] != 1
            or not isinstance(p, dict) or type(p.get('schemaVersion')) is not int
            or p['schemaVersion'] != 1 or p.get('basis') != 'sent-to-sent'
            or p.get('acceptedDropsMeasured') is not False
            or not isinstance(p.get('session'), str)
            or not re.fullmatch(r'[a-f0-9-]{36}', p['session'])
            or p.get('capacity') != 128
            or not all(_drop_number(p.get(k), True) for k in ('totalSamples', 'evictedSamples'))
            or not isinstance(p.get('records'), list) or len(p['records']) > 128
            or p['totalSamples'] != p['evictedSamples'] + len(p['records'])):
        return dict(invalid)
    rows = p['records']
    usable = []
    for i, r in enumerate(rows, p['evictedSamples'] + 1):
        if (not isinstance(r, dict)
                or not all(_drop_number(r.get(k), True) for k in
                           ('sample', 'game', 'fromTurn', 'toTurn', 'endedAtMs',
                            'observations', 'holds', 'errors'))
                or r['sample'] != i or not _drop_number(r.get('durationMs'))
                or type(r.get('accountingValid')) is not bool
                or type(r.get('accountingErrorMs')) not in (int, float)
                or not math.isfinite(r['accountingErrorMs'])):
            return dict(invalid)
        for field, keys, integer in (('stageMs', DROP_STAGES, False),
                                     ('phaseCalls', DROP_CALLS, True),
                                     ('reasonCounts', DROP_REASONS, True)):
            if (not isinstance(r.get(field), dict)
                    or not all(_drop_number(r[field].get(k), integer) for k in keys)):
                return dict(invalid)
        error = r['durationMs'] - sum(r['stageMs'][k] for k in DROP_STAGES)
        if abs(error - r['accountingErrorMs']) > .11:
            return dict(invalid)
        if r['accountingValid'] and abs(error) <= 1 and r['durationMs'] > 0:
            usable.append(r)
    deferred = lambda r: any(r['reasonCounts'][k] for k in DROP_REASONS
                             if k not in ('stable', 'stable-slow-advance'))
    groups = {
        'withoutHold': [r for r in usable if not r['holds']],
        'withHold': [r for r in usable if r['holds']],
        'beforeTurn10': [r for r in usable if r['fromTurn'] < 10],
        'fromTurn10': [r for r in usable if r['fromTurn'] >= 10],
        'withoutDeferral': [r for r in usable if not deferred(r)],
        'withDeferral': [r for r in usable if deferred(r)],
    }
    games = sorted(set(r['game'] for r in usable))
    result = {
        'profileStatus': 'ok', 'basis': 'sent-to-sent', 'acceptedDropsMeasured': False,
        'session': p['session'], 'totalSamples': p['totalSamples'],
        'missingSamples': p['evictedSamples'], 'retainedSamples': len(rows),
        'excludedSamples': len(rows) - len(usable),
        'firstSample': rows[0]['sample'] if rows else None,
        'lastSample': rows[-1]['sample'] if rows else None,
        'firstEndedAtMs': rows[0]['endedAtMs'] if rows else None,
        'latestDropAtMs': max((r['endedAtMs'] for r in rows), default=None),
        'gameCount': len(games), 'omittedGameGroups': max(0, len(games) - 4),
        'current': current,
        'all': _drop_summary(usable),
        'groups': {k: _drop_summary(v) for k, v in groups.items()},
        'games': [{'game': g, **_drop_summary([r for r in usable if r['game'] == g])}
                  for g in games[-4:]],
        # Bounded numeric representative, not a raw record or arbitrary map.
        'slowest': [{k: r[k] for k in ('sample', 'game', 'fromTurn', 'toTurn', 'endedAtMs')}
                    | _drop_summary([r])
                    for r in sorted(usable, key=lambda r: r['durationMs'], reverse=True)[:1]],
    }
    for key in ('updatedAtMs', 'sinceDropSentMs', 'game', 'turn', 'elapsedMs'):
        value = data.get(key)
        result[key] = value if _drop_number(value) else None
    # sinceDropSentMs is the open tail at the last flush, NOT a live stall clock.
    result['omittedComparisonGroups'] = 0
    while len(json.dumps(result).encode('utf-8')) > 24000:
        if result['games']:
            result['games'].pop(0)
            result['omittedGameGroups'] += 1
        elif result['groups']:
            result['groups'].popitem()
            result['omittedComparisonGroups'] += 1
        else:
            break
    return result



MANUAL_EVIDENCE_STATE_NAME = "soren91_manual_evidence_export.json"
MANUAL_EVIDENCE_BUNDLE_NAME = "soren91_manual_evidence_export.tar.gz"
MANUAL_EVIDENCE_STATE_MAX = 4096
MANUAL_EVIDENCE_BUNDLE_MAX = 3 * 1024 * 1024
MANUAL_EVIDENCE_CHUNK_BYTES = 24 * 1024
MANUAL_EVIDENCE_PART_CHARS = 480
MANUAL_EVIDENCE_MAX_CHUNKS = 256
MANUAL_EVIDENCE_TTL_MS = 10 * 60 * 1000
_MANUAL_EVIDENCE_SHA_RE = re.compile(r"[0-9a-f]{64}\Z")


def _collect_soren91_manual_evidence(soren, now_ms=None):
    """Return one fixed chunk only for a short-lived owner-prepared export.

    No paths come from state, and this function never writes or advances the
    cursor. Chunk selection is a separate owner-only exec action, preserving
    the diagnostics operation's read-only contract.
    """
    result = {"active": False}
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    runtime = soren / "soren91"
    state_dir = runtime / "tmp" / "state"
    state_path = state_dir / MANUAL_EVIDENCE_STATE_NAME
    bundle_path = state_dir / MANUAL_EVIDENCE_BUNDLE_NAME
    try:
        current = soren
        for part in ("soren91", "tmp", "state"):
            current = current / part
            if current.is_symlink():
                return result
        if state_path.is_symlink() or bundle_path.is_symlink():
            return result

        state_fd = os.open(state_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(state_fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MANUAL_EVIDENCE_STATE_MAX:
                return result
            raw = handle.read(MANUAL_EVIDENCE_STATE_MAX + 1)
        if len(raw) > MANUAL_EVIDENCE_STATE_MAX:
            return result
        state = json.loads(raw)
        if not isinstance(state, dict) or state.get("version") != 1:
            return result

        created = state.get("createdAtMs")
        expires = state.get("expiresAtMs")
        bundle_bytes = state.get("bundleBytes")
        chunk_bytes = state.get("chunkBytes")
        chunk_count = state.get("chunkCount")
        chunk_index = state.get("currentChunk")
        digest = state.get("bundleSha256")
        games = state.get("games")
        if (
            not isinstance(created, int)
            or not isinstance(expires, int)
            or created > now_ms + 60_000
            or expires < now_ms
            or expires - created != MANUAL_EVIDENCE_TTL_MS
            or not isinstance(bundle_bytes, int)
            or not 1 <= bundle_bytes <= MANUAL_EVIDENCE_BUNDLE_MAX
            or chunk_bytes != MANUAL_EVIDENCE_CHUNK_BYTES
            or not isinstance(chunk_count, int)
            or not 1 <= chunk_count <= MANUAL_EVIDENCE_MAX_CHUNKS
            or not isinstance(chunk_index, int)
            or not 0 <= chunk_index < chunk_count
            or not isinstance(digest, str)
            or not _MANUAL_EVIDENCE_SHA_RE.fullmatch(digest)
            or not isinstance(games, list)
            or not 1 <= len(games) <= 3
            or any(isinstance(game, bool) or not isinstance(game, int) or game < 0 for game in games)
        ):
            return result
        expected_chunks = (bundle_bytes + chunk_bytes - 1) // chunk_bytes
        if chunk_count != expected_chunks:
            return result

        bundle_fd = os.open(bundle_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(bundle_fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != bundle_bytes:
                return result
            offset = chunk_index * chunk_bytes
            expected_len = min(chunk_bytes, bundle_bytes - offset)
            handle.seek(offset)
            chunk = handle.read(expected_len)
        if len(chunk) != expected_len:
            return result
        encoded = base64.b64encode(chunk).decode("ascii")
        parts = [
            encoded[index:index + MANUAL_EVIDENCE_PART_CHARS]
            for index in range(0, len(encoded), MANUAL_EVIDENCE_PART_CHARS)
        ]
        if len(parts) > 100 or any(len(part) > MANUAL_EVIDENCE_PART_CHARS for part in parts):
            return result
        return {
            "active": True,
            "version": 1,
            "createdAtMs": created,
            "expiresAtMs": expires,
            "bundleBytes": bundle_bytes,
            "bundleSha256": digest,
            "chunkBytes": chunk_bytes,
            "chunkCount": chunk_count,
            "chunkIndex": chunk_index,
            "games": games,
            "parts": parts,
        }
    except (OSError, ValueError, TypeError, OverflowError, json.JSONDecodeError):
        return result



def _collect_soren91_drop_profile(soren):
    """One fixed regular file; no state writes, subprocesses or game observations."""
    path = soren / 'soren91' / 'tmp' / 'state' / 'soren91_loop_metrics.json'
    result = {'present': False, 'readable': False, 'profileStatus': 'unavailable'}
    try:
        # Reject symlinks in the entire path below the authorized Soren root.
        current = soren
        for part in ('soren91', 'tmp', 'state', 'soren91_loop_metrics.json'):
            current = current / part
            if current.is_symlink():
                return result
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            result['present'] = True
            if not stat.S_ISREG(info.st_mode) or info.st_size > DROP_MAX_BYTES:
                return result
            result['fileMtimeMs'] = int(info.st_mtime * 1000)
            result['fileBytes'] = info.st_size
            raw = handle.read(DROP_MAX_BYTES + 1)
            if len(raw) > DROP_MAX_BYTES:
                return result
        data = json.loads(raw)
        if not isinstance(data, dict):
            return result
        result['readable'] = True
        result.update(_drop_profile_summary(data))
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        result['profileStatus'] = 'unavailable'
    return result


NETHACK_AGENT_LOG_TAIL_BYTES = 8192
NETHACK_AGENT_LOG_LINES = 12
NETHACK_AGENT_LOG_LINE_LIMIT = 240


def _read_tail_lines(path, *, max_bytes=NETHACK_AGENT_LOG_TAIL_BYTES):
    """Read only the tail bytes of an append-only log (never the whole file)."""
    try:
        size = path.stat().st_size
        with path.open('rb') as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
            raw = handle.read(max_bytes)
    except OSError:
        return None
    text = raw.decode('utf-8', errors='replace')
    return [line for line in text.splitlines() if line.strip()]


def _collect_nethack_agent_log(state_dir, now):
    """Bounded, redacted tail of the NetHack agent's own log.

    The agent loop appends one line per start/exit/error to
    ``logs/agent.log`` (supervise.run_callable_loop). A corner that reaches
    gameplay but never acts is otherwise invisible through this read-only
    channel, so emit only the last few lines, redacted and length-capped.
    No other log bodies are read.
    """
    path = Path(state_dir) / "logs" / "agent.log"
    entry = {"present": False, "readable": False, "mtime": None, "lines": []}
    if not path.is_file():
        return entry
    entry["present"] = True
    try:
        entry["mtime"] = int(path.stat().st_mtime)
    except OSError:
        return entry
    lines = _read_tail_lines(path)
    if lines is None:
        return entry
    entry["readable"] = True
    entry["lines"] = [
        _redact_text(line, NETHACK_AGENT_LOG_LINE_LIMIT)
        for line in lines[-NETHACK_AGENT_LOG_LINES:]
    ]
    return entry


NETHACK_MANUAL_LOG_DIR = "logs"
NETHACK_MANUAL_LOG_ENTRIES = 256
NETHACK_MANUAL_LOG_TAIL_BYTES = 8192
NETHACK_MANUAL_LOG_LINES = 8
NETHACK_MANUAL_LOG_LINE_LIMIT = 300
NETHACK_MANUAL_LOG_MAX_BYTES = 8 * 1024 * 1024
# ``nethack_corner_operator.launch`` names its private log
# ``nethack-manual-<epoch>-<uuid4 hex8>.log``. Only that exact shape is read;
# any other file in ``logs/`` is ignored.
_NETHACK_MANUAL_LOG_RE = re.compile(r"^nethack-manual-[0-9]{1,12}-[0-9a-f]{8}\.log$")


def _collect_nethack_manual_log(state_dir, now):
    """Bounded, redacted tail of the newest bounded-manual runner log (#2666).

    ``nethack-corner-operator --start`` spawns ``docich-nethack-corner-manual``
    detached and treats an exit inside the one-second startup grace as a
    generic failure (operator exit code 2). The runner's own stderr is the only
    evidence for that failure, and the gateway withholds production stdout, so
    this projection is the read-only way to see why a manual run never started.

    Only the newest file matching the fixed name shape directly under
    ``logs/`` is read: symlinks and non-regular files are refused with
    ``O_NOFOLLOW`` + ``fstat``, and only the tail bytes are decoded.
    """
    entry = {
        "schema_version": 1,
        "collected_at": now,
        "present": False,
        "readable": False,
        "mtime": None,
        "bytes": None,
        "lines": [],
        "tail_truncated": None,
    }
    directory = Path(state_dir) / NETHACK_MANUAL_LOG_DIR
    best = None
    scanned = 0
    try:
        with os.scandir(directory) as entries:
            for item in entries:
                if scanned >= NETHACK_MANUAL_LOG_ENTRIES:
                    break
                scanned += 1
                if _NETHACK_MANUAL_LOG_RE.fullmatch(item.name) is None:
                    continue
                try:
                    info = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                if info.st_size > NETHACK_MANUAL_LOG_MAX_BYTES:
                    continue
                if best is None or info.st_mtime > best[0]:
                    best = (info.st_mtime, item.name, info.st_size)
    except OSError:
        return entry
    if best is None:
        return entry
    entry["present"] = True
    entry["mtime"] = int(best[0])
    entry["bytes"] = int(best[2])
    path = directory / best[1]
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return entry
            size = int(info.st_size)
            truncated = size > NETHACK_MANUAL_LOG_TAIL_BYTES
            if truncated:
                handle.seek(size - NETHACK_MANUAL_LOG_TAIL_BYTES)
            raw = handle.read(NETHACK_MANUAL_LOG_TAIL_BYTES)
    except OSError:
        return entry
    entry["readable"] = True
    entry["tail_truncated"] = truncated
    lines = [line for line in raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
    entry["lines"] = [
        _redact_text(line, NETHACK_MANUAL_LOG_LINE_LIMIT)
        for line in lines[-NETHACK_MANUAL_LOG_LINES:]
    ]
    return entry


SOREN_BRIDGE_LOG_DIR = "tmp"
SOREN_BRIDGE_LOG_NAME = "soviet_local.log"
SOREN_BRIDGE_LOG_ENTRIES = 256
SOREN_BRIDGE_LOG_TAIL_BYTES = 8192
SOREN_BRIDGE_LOG_LINES = 24
SOREN_BRIDGE_LOG_LINE_LIMIT = 240
SOREN_BRIDGE_LOG_MAX_BYTES = 32 * 1024 * 1024
SOREN_BRIDGE_STUCK_AGE_S = 7200
# The stuck-live recovery path renames the hung bridge log to
# ``soviet_local.log.hung-<stamp>`` before relaunch (#3154). Only that exact
# name shape is read; anything else under ``tmp/`` is ignored.
_SOREN_BRIDGE_LOG_HUNG_RE = re.compile(
    r"^soviet_local\.log\.hung-[0-9A-Za-z._-]{1,64}$")


def _soren_bridge_pid_alive(soren):
    """Whether the persisted bridge capability pid still names a live
    process. ``None`` means no usable pid was persisted at all."""
    capability = _read_json(
        Path(soren) / "tmp/state/game_lifecycle/player_capabilities.json")
    pid = capability.get("pid") if isinstance(capability, dict) else None
    if type(pid) is not int or not 0 < pid <= 4194304:
        return None
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    return True


def _soren_bridge_stuck_anomaly(soren, now):
    """The #3154 stuck-live anomaly signature, or None when healthy.

    Mirrors the persisted evidence the recovery gate
    (``recover-diagnose=player_policy_jev_bridge_stuck_live``, code 97) keys
    on, without importing docich or running the operator: the bridge pid is
    still alive while its board evidence stopped advancing -- either a
    ``game_state.json`` MOVE board frozen for at least
    ``SOREN_BRIDGE_STUCK_AGE_S`` seconds, or a JEV ``player_state.json``
    whose board is absent entirely (the gate treats a missing board as
    frozen-equivalent). Healthy runs return None so no log body leaves.
    """
    if _soren_bridge_pid_alive(soren) is not True:
        return None
    board_path = Path(soren) / "game_state.json"
    board = _read_json(board_path)
    if isinstance(board, dict) and board.get("state") == "MOVE":
        try:
            if now - board_path.stat().st_mtime >= SOREN_BRIDGE_STUCK_AGE_S:
                return "move_frozen_bridge_alive"
        except OSError:
            return None
    player = _read_json(
        Path(soren) / "tmp/state/game_lifecycle/player_state.json")
    if (not board_path.is_file() and isinstance(player, dict)
            and player.get("policy") == "jev"):
        return "jev_board_absent_bridge_alive"
    return None


def _read_soren_bridge_tail(path, size):
    """Bounded tail read of one bridge log: O_NOFOLLOW + fstat, regular
    files only, capped size. Returns (lines, tail_truncated) or None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            truncated = size > SOREN_BRIDGE_LOG_TAIL_BYTES
            if truncated:
                handle.seek(size - SOREN_BRIDGE_LOG_TAIL_BYTES)
            raw = handle.read(SOREN_BRIDGE_LOG_TAIL_BYTES)
    except OSError:
        return None
    lines = [line for line in raw.decode("utf-8", errors="replace")
             .splitlines() if line.strip()]
    return lines, truncated


def _collect_soren_bridge_log(soren, now):
    """Bounded, redacted bridge-log tail, emitted only on the #3154 anomaly.

    ``tmp/soviet_local.log`` is the bridge's own stdout: its tail is the only
    read-only evidence that separates "bridge hung inside the page-side
    evaluate" from a clean stop. Because it is raw log text, the collector
    contract keeps it sealed on healthy runs and projects just the last few
    bounded, redacted lines while the stuck-live signature holds -- the same
    pattern as the NetHack ``agent.log`` tail. When a hung-log evacuation
    renamed the file, the newest ``soviet_local.log.hung-<stamp>`` is read
    instead of the fresh post-relaunch log. Symlinks and non-regular files
    are refused; nothing else under ``tmp/`` is opened.
    """
    entry = {
        "anomaly": None,
        "projected": False,
        "source": None,
        "present": False,
        "readable": False,
        "mtime": None,
        "bytes": None,
        "tail_truncated": None,
        "lines": [],
    }
    soren = Path(soren)
    anomaly = _soren_bridge_stuck_anomaly(soren, now)
    if anomaly is None:
        return entry
    entry["anomaly"] = anomaly
    directory = soren / SOREN_BRIDGE_LOG_DIR
    # Prefer the newest hung evacuation: its tail is the incident evidence;
    # the fresh post-relaunch soviet_local.log only documents the new run.
    name = None
    best = None
    scanned = 0
    try:
        with os.scandir(directory) as entries:
            for item in entries:
                if scanned >= SOREN_BRIDGE_LOG_ENTRIES:
                    break
                scanned += 1
                if _SOREN_BRIDGE_LOG_HUNG_RE.fullmatch(item.name) is None:
                    continue
                try:
                    info = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                if info.st_size > SOREN_BRIDGE_LOG_MAX_BYTES:
                    continue
                if best is None or info.st_mtime > best[0]:
                    best = (info.st_mtime, item.name)
    except OSError:
        pass
    if best is not None:
        name = best[1]
        entry["source"] = "hung_evacuated"
    else:
        name = SOREN_BRIDGE_LOG_NAME
        entry["source"] = "live_log"
    path = directory / name
    if not path.is_file():
        return entry
    entry["present"] = True
    try:
        info = path.stat()
        entry["mtime"] = int(info.st_mtime)
        entry["bytes"] = int(info.st_size)
    except OSError:
        return entry
    tail = _read_soren_bridge_tail(path, info.st_size)
    if tail is None:
        return entry
    lines, truncated = tail
    entry["readable"] = True
    entry["tail_truncated"] = truncated
    entry["projected"] = True
    entry["lines"] = [
        _redact_text(line, SOREN_BRIDGE_LOG_LINE_LIMIT)
        for line in lines[-SOREN_BRIDGE_LOG_LINES:]
    ]
    return entry


NETHACK_PANE_LINES = 14
# NetHack draws its message row -- and therefore ``--More--`` -- on the TOP
# screen row, which the tail-only capture structurally misses (#2271). The
# head rows are captured separately and bounded to the message row plus the
# row the marker is pushed onto: ``more()`` moves it there once the cursor
# reaches ``CO - 8``. Two redacted lines add under a kilobyte.
NETHACK_PANE_HEAD_LINES = 2
NETHACK_PANE_LINE_LIMIT = 240
_TMUX_TARGET_RE = re.compile(r"^[A-Za-z0-9_.@:-]+$")
_RUNTIME_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
# Fixed vocabularies for the NetHack boundary diag (#1015). Kept in sync with
# ``docich.adapters.nethack.CANCEL_REFUSAL_REASONS`` /
# ``PROMPT_CLASSES`` by ``test_nethack_boundary_diag.py``; duplicated here so
# this read-only collector never imports runtime code.
_BOUNDARY_DIAG_REASONS = frozenset(
    {
        "deadline_exceeded",
        "cancel_requested",
        "session_missing",
        "session_unowned",
        "process_target_absent",
        "process_window_ambiguous",
        "process_window_probe_failed",
        "capture_failed",
        "prompt_not_pending",
        "process_gone",
        "post_key_probe_failed",
        "post_key_capture_failed",
        "wait_timeout",
        "runtime_processes_gone",
    }
)
_BOUNDARY_DIAG_PROMPT_CLASSES = frozenset(
    {
        "save_prompt_pending",
        "save_confirmation",
        "character_creation",
        "dead_disclosure",
        "capture_failed",
        "unknown",
    }
)
_BOUNDARY_DIAG_OUTCOMES = frozenset({"suspended", "ended", "unknown"})


def _capture_tmux_pane_head(target, *, head_lines=NETHACK_PANE_HEAD_LINES):
    """Read the first visible rows of one pane read-only; never sends input.

    The NetHack message/pager row is the top screen row, so a tail-only
    capture cannot distinguish "a ``--More--`` the brain failed to answer"
    from "a decision loop returning no action" (#2271). Return the leading
    ``head_lines`` rows as-is: blank rows are preserved as empty strings so
    row 0 stays row 0, which makes "no message row displayed" readable.
    """
    if not isinstance(target, str) or _TMUX_TARGET_RE.fullmatch(target) is None:
        return []
    try:
        proc = subprocess.run(
            ["tmux", "capture-pane", "-p", "-t", target],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [
        _redact_text(line, NETHACK_PANE_LINE_LIMIT)
        for line in proc.stdout.splitlines()[:head_lines]
    ]


def _capture_tmux_pane(target, *, max_lines=NETHACK_PANE_LINES):
    """Read one pane's visible lines read-only; never sends input."""
    if not isinstance(target, str) or _TMUX_TARGET_RE.fullmatch(target) is None:
        return []
    try:
        proc = subprocess.run(
            ["tmux", "capture-pane", "-p", "-t", target],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return [_redact_text(line, NETHACK_PANE_LINE_LIMIT) for line in lines[-max_lines:]]


def _list_window_names(session):
    if not isinstance(session, str) or _TMUX_TARGET_RE.fullmatch(session) is None:
        return []
    try:
        proc = subprocess.run(
            ["tmux", "list-windows", "-t", session, "-F", "#{window_name}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [name.strip() for name in proc.stdout.splitlines() if name.strip()]


HANJUKU_TACTICAL_CASTLES = ('アルマムーン', 'キカンドン', 'ナキューメラ', 'ジョンリギ',
           'ゴーメン', 'スペンソニア', 'カストーラ', 'けっかい')
HANJUKU_TACTICAL_KEYS = ('game', 'runtime_id', 'generation', 'lease_id')
HANJUKU_TACTICAL_LIMIT = 256 * 1024

# `tmux -L` server names. The production corner (game, agent, obs, bridge
# sessions) runs on tmux's *default* server — the socket tmux names "default"
# when no -L is given; `docich` is a *session* name inside it, not a server
# name. Evaluation jobs must run on the private `docich-eval` server
# (`docich.tmux.EVAL_SERVER`). Reading `-L default` therefore reads exactly the
# production server; the earlier `-L docich` target never existed on the VM and
# reported the production server as absent (#1286).
TMUX_SERVER_NAMES = ('default', 'docich-eval')
TMUX_SERVER_OUTPUT_LIMIT = 4096


def _tmux_server_session_count(server):
    """Read a count without requesting session names; None means unknown."""
    if server not in TMUX_SERVER_NAMES:
        return None
    try:
        proc = subprocess.run(
            ["tmux", "-L", server, "list-sessions", "-F", "1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    if proc.returncode != 0:
        return None
    output = proc.stdout
    if not isinstance(output, str) or len(output) > TMUX_SERVER_OUTPUT_LIMIT:
        return None
    if any(char not in '1\n' for char in output):
        return None
    markers = output.splitlines()
    if any(marker != '1' for marker in markers):
        return None
    return len(markers)


def _collect_tmux_servers():
    """Fixed projection of tmux server ownership (#1286 follow-up).

    The production corner runs on tmux's default server (session ``docich``);
    evaluation jobs must run on ``docich-eval``. This projection makes the
    separation directly observable in diagnostics instead of inferring it from
    process trees. Read-only: ``list-sessions`` never sends input.
    """
    servers = {}
    for name in TMUX_SERVER_NAMES:
        count = _tmux_server_session_count(name)
        servers[name] = {
            'readable': count is not None,
            'present': bool(count) if count is not None else None,
            'session_count': count,
        }
    return {'schema_version': 2, 'servers': servers}


PULSE_SINK_INPUTS_TIMEOUT = 5
# Bounded so the projection cannot crowd the 36 KiB diagnostics envelope; the
# production session has far fewer streams than this, and the omitted remainder
# is reported rather than silently dropped.
# Bounded detail list; the attribution summary carries the ownership signal
# when this cap (or the output budget) drops the per-stream rows.
PULSE_SINK_INPUTS_MAX = 8
PULSE_SINK_INPUTS_OUTPUT_MAX = 256 * 1024
# ``application.name`` is an externally supplied free-form string, so it is
# never emitted verbatim. These fixed categories still separate the bridge's
# BGM player from a speech worker, which is what the #968 report needs.
PULSE_PLAYER_CATEGORIES = (
    ('ffplay', 'bridge-ffplay'),
    ('retroarch', 'retroarch'),
    ('chrom', 'browser'),
    ('firefox', 'browser'),
    ('speech', 'speech-worker'),
    ('voicevox', 'speech-worker'),
    ('tts', 'speech-worker'),
    ('parec', 'monitor-capture'),
    ('monitor', 'monitor-capture'),
    ('ffmpeg', 'stream-capture'),
    ('stream', 'stream-capture'),
)


def _pulse_player_category(name):
    """Coarse fixed category for a PulseAudio application name."""
    if not isinstance(name, str):
        return None
    lowered = name.lower()
    for needle, category in PULSE_PLAYER_CATEGORIES:
        if needle in lowered:
            return category
    return 'other'


def _pulse_server_argv():
    """Point ``pactl`` at the session's own PulseAudio socket.

    The gateway runs this collector with a scrubbed environment and no
    ``XDG_RUNTIME_DIR``, so ``pactl`` cannot find the server on its own. The
    per-user runtime directory is the only derived path used here; if it is not
    a socket, ``pactl`` falls back to its compiled-in default and the
    projection reports the failure instead of guessing.
    """
    runtime_dir = Path('/run/user') / str(os.getuid())
    socket_path = runtime_dir / 'pulse' / 'native'
    try:
        if stat.S_ISSOCK(socket_path.stat().st_mode):
            return ['--server=unix:' + str(socket_path)]
    except OSError:
        pass
    return []


def _pulse_listing(*args):
    """Return one bounded pactl listing, or a fixed failure reason."""
    try:
        proc = subprocess.run(
            ['pactl', *_pulse_server_argv(), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=PULSE_SINK_INPUTS_TIMEOUT,
            env={**os.environ, 'LC_ALL': 'C'},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, 'pactl_unavailable'
    if proc.returncode != 0:
        return None, 'pactl_failed'
    output = proc.stdout
    if not isinstance(output, str) or len(output) > PULSE_SINK_INPUTS_OUTPUT_MAX:
        return None, 'unbounded_output'
    return output, None


def _project_pulse_stream(item, names, roles):
    """One sink input as a fixed, sanitized shape.

    ``application.process.id`` and the module/client identifiers are parsed by
    the shared helper but deliberately dropped: a pid is neither stable nor
    needed to tell "the BGM is muted" from "the BGM is missing".
    """
    sink = item.get('sink')
    percents = item.get('volume_percent')
    if not isinstance(percents, list):
        percents = None
    else:
        percents = [p for p in percents if type(p) is int and 0 <= p <= 200] or None
    role = item.get('role')
    return {
        'index': item.get('index') if type(item.get('index')) is int else None,
        'sink': names.get(sink) if isinstance(sink, str) else None,
        # The role vocabulary is fixed in pulse_volume; re-checked here so this
        # projection's contract holds on its own.
        'role': role if role in roles else None,
        'mute': item.get('mute') if isinstance(item.get('mute'), bool) else None,
        # None means the daemon did not report it, never "not corked".
        'corked': item.get('corked') if isinstance(item.get('corked'), bool) else None,
        'volume_percent': percents,
        'player': _pulse_player_category(item.get('application')),
    }


PULSE_PLAYER_CATEGORY_KEYS = tuple(
    dict.fromkeys(category for _needle, category in PULSE_PLAYER_CATEGORIES)
) + ("other", "unknown")


def _pulse_attribution(items, roles):
    """Fixed-axis attribution that survives the output budget.

    ``media.role`` is rarely set by the players, so ``by_player`` is the useful
    axis: it separates the BGM bridge (``bridge-ffplay``), game audio
    (``retroarch``), overlay audio (``browser``) and the encoder's monitor
    capture (``stream-capture``). ``by_role`` keeps only the roles that are
    actually present plus an explicit ``unattributed`` count, so the projection
    stays small and never looks like a role was assumed.
    """
    by_player = {key: 0 for key in PULSE_PLAYER_CATEGORY_KEYS}
    by_role = {"unattributed": 0}
    for item in items:
        category = _pulse_player_category(item.get("application")) or "unknown"
        by_player[category] = by_player.get(category, 0) + 1
        role = item.get("role")
        if isinstance(role, str) and role in roles:
            by_role[role] = by_role.get(role, 0) + 1
        else:
            by_role["unattributed"] += 1
    return {"by_player": by_player, "by_role": by_role}


def _collect_pulse_sink_inputs():
    """Read-only PulseAudio sink-input projection (#968).

    BGM/SE playback silence after a corner switch was previously only visible
    through an ad-hoc owner shell: the bridge's ffplay stream stayed alive with
    a normal volume while its sink input carried ``Mute: yes``, and
    ``module-stream-restore`` re-applied that mute to every new stream with the
    same key. Making mute/volume/sink/role readable here is the observability
    half of that follow-up; the fixed recovery operation is deliberately not
    part of this projection.

    Every field is a fixed key with a bounded value, and an unreachable daemon
    is reported as unreadable rather than as "no muted streams".
    """
    from docich.pulse_volume import MEDIA_ROLES, parse_sink_inputs, sink_names

    listing, failure = _pulse_listing('list', 'sink-inputs')
    if failure is not None:
        return {'schema_version': 1, 'readable': False, 'reason': failure,
                'total': None, 'muted': None, 'streams': [], 'attribution': None}
    # ``list sink-inputs`` reports the sink by index; the name is what makes a
    # muted shared stream recognizable, so the fixed short listing is read too.
    # A missing name mapping is not a failure: mute is still readable.
    short, _short_failure = _pulse_listing('list', 'short', 'sinks')
    try:
        items = parse_sink_inputs(listing)
        # The shared parser deliberately ignores unknown lines. Nonempty
        # output with no recognized stream must not look like a healthy empty
        # daemon (for example when a localized or changed format is returned).
        if listing.strip() and not items:
            raise ValueError('unrecognized sink-input listing')
        names = sink_names(short or '')
    except (TypeError, ValueError):
        return {'schema_version': 1, 'readable': False, 'reason': 'unparsable',
                'total': None, 'muted': None, 'streams': [], 'attribution': None}
    streams = [_project_pulse_stream(item, names, MEDIA_ROLES)
               for item in items[:PULSE_SINK_INPUTS_MAX]]
    return {
        'schema_version': 1,
        'readable': True,
        'reason': None,
        'total': len(items),
        # Count all parsed streams before limiting the per-stream details.
        'muted': sum(1 for item in items if item.get('mute') is True),
        # Bounded list; the omitted remainder is explicit so a full list is
        # never mistaken for a complete one.
        'truncated': len(items) > PULSE_SINK_INPUTS_MAX,
        'streams': streams,
        # Kept even when the budget drops ``streams`` (#AV projection).
        'attribution': _pulse_attribution(items, MEDIA_ROLES),
    }


def _collect_pulse_source_outputs():
    """Read-only PulseAudio source-output (capture/recording) projection (#1964).

    Playback can be audible while the stream capture (encoder input) is
    missing: the encoder's source output may be absent, corked, or pointing at
    the wrong source. This projection makes the capture side independently
    observable, mirroring ``_collect_pulse_sink_inputs`` but for source
    outputs (recording streams). An unreachable daemon is reported as
    unreadable rather than as "no capture streams".
    """
    from docich.pulse_volume import MEDIA_ROLES, parse_source_outputs, sink_names

    listing, failure = _pulse_listing('list', 'source-outputs')
    if failure is not None:
        return {'schema_version': 1, 'readable': False, 'reason': failure,
                'total': None, 'streams': [], 'attribution': None}
    # ``list source-outputs`` reports the source by index; resolve names via
    # the short source listing. A missing name mapping is not a failure.
    short, _short_failure = _pulse_listing('list', 'short', 'sources')
    try:
        items = parse_source_outputs(listing)
        if listing.strip() and not items:
            raise ValueError('unrecognized source-output listing')
        names = sink_names(short or '')
    except (TypeError, ValueError):
        return {'schema_version': 1, 'readable': False, 'reason': 'unparsable',
                'total': None, 'streams': [], 'attribution': None}

    def _project(item):
        source = item.get('source')
        percents = item.get('volume_percent')
        if not isinstance(percents, list):
            percents = None
        else:
            percents = [p for p in percents if type(p) is int and 0 <= p <= 200] or None
        role = item.get('role')
        return {
            'index': item.get('index') if type(item.get('index')) is int else None,
            'source': names.get(source) if isinstance(source, str) else None,
            'role': role if role in MEDIA_ROLES else None,
            'mute': item.get('mute') if isinstance(item.get('mute'), bool) else None,
            'corked': item.get('corked') if isinstance(item.get('corked'), bool) else None,
            'volume_percent': percents,
            'player': _pulse_player_category(item.get('application')),
        }

    streams = [_project(item) for item in items[:PULSE_SINK_INPUTS_MAX]]
    return {
        'schema_version': 1,
        'readable': True,
        'reason': None,
        'total': len(items),
        'truncated': len(items) > PULSE_SINK_INPUTS_MAX,
        'streams': streams,
        'attribution': _pulse_attribution(items, MEDIA_ROLES),
    }


# Aliases for alternate naming used by callers/tests.
_collect_pulse_capture = _collect_pulse_source_outputs
_collect_pulse_source_output = _collect_pulse_source_outputs
_collect_capture = _collect_pulse_source_outputs
_collect_stream_capture = _collect_pulse_source_outputs


BGM_REASONS = frozenset({
    'eligible', 'audio_missing', 'canonical_unreadable', 'request_unreadable',
    'ack_unreadable', 'pause_unreadable', 'invalid_state', 'switch_not_ready',
    'invalid_game', 'excluded_game', 'native_stop_unconfirmed', 'invalid_request',
    'invalid_generation', 'invalid_deadline', 'ack_mismatch', 'handover_changed',
    'policy_unavailable', 'worker_stopped',
})


def _bgm_owned_player(pid, worker_pid, proc_root=Path('/proc')):
    """Require the tagged ffplay to be the systemd worker's direct child."""
    if type(pid) is not int or pid <= 0 or not worker_pid:
        return False
    try:
        root = proc_root / str(pid)
        args = _supervisor_read(root / 'cmdline', 8192).split(b'\0')
        fields = _supervisor_read(root / 'stat', 4096).rsplit(b')', 1)[1].split()
        return (fields[0] != b'Z' and int(fields[1]) == worker_pid
                and _supervisor_read(root / 'comm', 64).strip() == b'ffplay'
                and any(args[i:i + 2] == [b'-window_title', b'soren-bgm-loop']
                        for i in range(len(args) - 1)))
    except (OSError, ValueError, IndexError):
        return False


def _corner_bgm_active_probe(unit):
    """Probe one fixed BGM unit with the same read-only owner semantics."""
    answer = _systemctl_system(['is-active', '--quiet', unit])
    if answer is None:
        return None
    return answer[0] == 0


def _collect_corner_bgm(soren, now):
    """Small independent BGM summary, retained when generic Pulse rows drop.

    Live ownership and the worker heartbeat are distinct from audibility.
    No environment, arbitrary command line, player stderr or audio is emitted.
    """
    unit_names = tuple(_REG.CORNER_BGM.get('units') or (_REG.CORNER_BGM['unit'],))
    probe_states = {name: _corner_bgm_active_probe(name) for name in unit_names}
    active_units = tuple(name for name in unit_names if probe_states.get(name) is True)
    if len(active_units) > 1:
        ownership = 'split_brain'
    elif any(state is None for state in probe_states.values()):
        ownership = 'unknown'
    elif active_units:
        ownership = 'single_active'
    else:
        ownership = 'none_active'

    result = dict(service='unknown', unit='unresolved', ownership=ownership,
                  worker_present=None, telemetry='missing',
                  state='unknown', reason='unknown', age_sec=None,
                  player_present=None, player_exits=None, last_exit=None,
                  pulse_readable=False, identified_streams=None,
                  owned_streams=None, streams=[])
    selected_unit = None
    try:
        candidate = _resolve_bgm_unit(
            environ={},
            env_file=Path(soren) / '.env',
            probe=lambda name: probe_states.get(name) is True,
        )
        if candidate in unit_names:
            selected_unit = candidate
            result['unit'] = candidate
        else:
            result['resolution'] = 'unexpected_unit'
    except _BgmOwnerError as exc:
        message = str(exc)
        if 'both bgm units' in message:
            result['resolution'] = 'split_brain'
        elif 'invalid' in message:
            result['resolution'] = 'invalid_owner'
        else:
            result['resolution'] = 'unresolved'

    unit = None
    if selected_unit is not None:
        unit = _systemctl_system(['show', selected_unit,
                                  '--property=ActiveState,MainPID'])
    worker_pid = None
    if unit and unit[0] == 0:
        props = dict(line.split('=', 1) for line in unit[1].splitlines() if '=' in line)
        if props.get('ActiveState') in {'active', 'inactive', 'failed', 'activating', 'deactivating'}:
            result['service'] = props['ActiveState']
        value = props.get('MainPID', '')
        if value.isdigit() and len(value) <= 10:
            worker_pid = int(value)
            result['worker_present'] = worker_pid > 0
    try:
        data = json.loads(_supervisor_read(Path(soren) / _REG.CORNER_BGM['state_file'], 4096))
        if not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1:
            raise ValueError('invalid snapshot')
        observed = data.get('observed_at')
        if type(observed) not in (int, float) or not math.isfinite(observed) or observed > now:
            raise ValueError('invalid timestamp')
        result['age_sec'] = min(int(now - observed), 2**31 - 1)
        fresh = result['age_sec'] <= _REG.CORNER_BGM['heartbeat_max_age_sec']
        matches = type(data.get('worker_pid')) is int and data['worker_pid'] == worker_pid and bool(worker_pid)
        result['telemetry'] = 'current' if fresh and matches else 'stale'
        # Never present a previous worker's decision as the live worker's state.
        if result['telemetry'] == 'current':
            if data.get('state') in {'blocked', 'starting', 'running', 'restarting', 'stopped'}:
                result['state'] = data['state']
            if isinstance(data.get('reason'), str) and data['reason'] in BGM_REASONS:
                result['reason'] = data['reason']
            result['player_present'] = _bgm_owned_player(data.get('player_pid'), worker_pid)
            for key, upper in (('player_exits', 2**31 - 1), ('last_exit', 255)):
                value = data.get(key)
                if type(value) is int and 0 <= value <= upper:
                    result[key] = value
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError):
        result['telemetry'] = 'unreadable'
    from docich.pulse_volume import MEDIA_ROLES, parse_sink_inputs, sink_names
    listing, failure = _pulse_listing('list', 'sink-inputs')
    if failure is not None:
        return result
    items = parse_sink_inputs(listing)
    if listing.strip() and not items:
        return result
    identified = [s for s in items if s.get('corner_bgm_id') and s.get('corner_bgm_restore')]
    owned = [s for s in identified if _bgm_owned_player(s.get('pid'), worker_pid)]
    result.update(pulse_readable=True, identified_streams=len(identified), owned_streams=len(owned))
    short, _ = _pulse_listing('list', 'short', 'sinks')
    names = sink_names(short or '')
    # Only the fixed target name crosses this additional boundary.
    for item in owned[:2]:
        projected = _project_pulse_stream(item, names, MEDIA_ROLES)
        result['streams'].append({key: projected[key] for key in ('mute', 'corked', 'volume_percent')} |
                                 {'on_target_sink': projected['sink'] == 'soren_null' if projected['sink'] else None})
    return result


def _read_hanjuku_record(path):
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    file_fd = None
    try:
        parts = Path(path).absolute().parts[1:]
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        info = os.fstat(file_fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= HANJUKU_TACTICAL_LIMIT:
            raise ValueError('invalid bounded record')
        raw = os.read(file_fd, HANJUKU_TACTICAL_LIMIT + 1)
        if len(raw) > HANJUKU_TACTICAL_LIMIT:
            raise ValueError('record grew')
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('not object')
        return data, info.st_mtime
    finally:
        if file_fd is not None:
            os.close(file_fd)
        os.close(fd)


# Fixed vocabulary duplicated from the hanjuku-speedrun RTA modules.  The
# collector deliberately does not import that package: its normal readers may
# quarantine/rewrite damaged files, take locks, or read r2.env.
_SPEEDRUN_GAME = "hanjuku-speedrun"
_SPEEDRUN_SEGMENTS = 12
_SPEEDRUN_TIMER_STATUSES = frozenset({"pending", "running", "finished", "dnf"})
_SPEEDRUN_ENVS = frozenset({"soren", "local"})
_SPEEDRUN_DNF_REASONS = frozenset({"game_over", "stalled", "stopped"})
_SPEEDRUN_START_SOURCES = frozenset({"name_screen"})
_SPEEDRUN_STALE_SEC = 30
_SPEEDRUN_MAX_ATTEMPT_DIRS = 256
_SPEEDRUN_MAX_ENTRIES = 20000
_SPEEDRUN_TIMER_LIMIT = 64 * 1024
_SPEEDRUN_RECORDS_LIMIT = 256 * 1024
_SPEEDRUN_HISTORY_LIMIT = 4 * 1024 * 1024
_SPEEDRUN_HISTORY_LINE_LIMIT = 16 * 1024
_SPEEDRUN_HISTORY_ROWS = 2000
_SPEEDRUN_SMALL_JSON_LIMIT = 256 * 1024
_SPEEDRUN_ENDED_STATUSES = frozenset({"finished", "dnf"})
_SPEEDRUN_RECENT_ATTEMPTS = 2
_SPEEDRUN_LOG_STATES = frozenset({
    "ok", "absent", "dropped", "local_clock", "read_error", "budget",
})
_SPEEDRUN_LLM_STATES = frozenset({"ok", "rotated", "absent", "deferred"})
# Column order of one ``recent_segments[].segments`` row, after ``index`` and
# ``end_index``.  Readers depend on the positions.
_SPEEDRUN_SEGMENT_VALUES = (
    "segment_ms", "battles", "sorties", "sortie_failures", "hold_ms",
    "stall_ms", "llm_wait_ms", "observations",
)
# Compact-JSON ceiling of the whole section; ``recent_segments`` goes first.
_SPEEDRUN_SECTION_BYTES = 4000
_SPEEDRUN_ARCHIVE_CODES = frozenset({
    "invalid_attempt_id", "gzip_pending", "frames_tar_failed", "internal_error",
    "head_failed", "head_missing", "size_mismatch", "missing_attempt",
    "unsafe_directory", "local_changed", "put_failed", "not_ended", "invalid_attempt",
    "invalid_snapshot",
    "unconfigured", "invalid_env", "unreadable_env", "insecure_permissions", "invalid_config",
    "invalid_credentials", "missing_host", "file_unreadable", "invalid_endpoint",
    "insecure_endpoint", "invalid_object_key", "invalid_bucket", "network",
    "invalid_content_length",
    "file_unwritable", "incomplete_body", "invalid_attempt_name", "invalid_listing",
    "invalid_remote_manifest", "not_found", "output_not_empty", "output_not_writable",
    "too_large", "too_many_files", "total_too_large", "unsafe_key", "unsafe_output",
})
_SPEEDRUN_HTTP_CODE_RE = re.compile(r"http_[1-5][0-9]{2}")


def _speedrun_open_no_follow(path):
    """Open one regular file with every path component pinned nofollow."""
    directory_fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    file_fd = None
    try:
        parts = Path(path).absolute().parts[1:]
        for part in parts[:-1]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = following
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                          dir_fd=directory_fd)
        os.close(directory_fd)
        return file_fd
    except BaseException:
        if file_fd is not None:
            try:
                os.close(file_fd)
            except OSError:
                pass
        try:
            os.close(directory_fd)
        except OSError:
            pass
        raise


def _speedrun_read_fd(file_fd, limit):
    chunks = []
    size = 0
    while True:
        remaining = limit + 1 - size
        if remaining <= 0:
            raise ValueError('record grew')
        chunk = os.read(file_fd, min(65536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            raise ValueError('record grew')
    return b''.join(chunks)


def _speedrun_read_json(path, limit):
    """Bounded nofollow JSON object reader used only by the speedrun section."""
    file_fd = _speedrun_open_no_follow(path)
    try:
        info = os.fstat(file_fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError('invalid bounded record')
        raw = _speedrun_read_fd(file_fd, limit)
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('not object')
        return data, info.st_mtime
    finally:
        os.close(file_fd)


def _speedrun_valid_component(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        if len(value.encode('utf-8', 'replace')) > 128:
            return False
        if value in {'.', '..'} or '\x00' in value or '/' in value or '\\' in value:
            return False
        return Path(value).name == value
    except (TypeError, ValueError):
        return False


def _speedrun_int(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        return None
    return value


def _speedrun_prune(value, depth=0):
    """Omit schema defaults; top-level ``status``/``active`` are explicit."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            item = _speedrun_prune(item, depth + 1)
            if depth == 0 and key in {'status', 'active'}:
                out[key] = item
                continue
            if item is None or item is False:
                continue
            if type(item) in (int, float) and item == 0:
                continue
            if isinstance(item, dict) and not item:
                continue
            out[key] = item
        return out
    if isinstance(value, list):
        return [_speedrun_prune(item, depth + 1) for item in value]
    return value


def _speedrun_game_active(state_dir):
    try:
        switch, _mtime = _speedrun_read_json(
            Path(state_dir) / 'game_switch.json', _SPEEDRUN_SMALL_JSON_LIMIT)
    except (OSError, ValueError, UnicodeError, TypeError):
        return False, {}
    active = switch.get('active')
    if (switch.get('phase') == 'ready' and isinstance(active, dict)
            and active.get('game') == _SPEEDRUN_GAME):
        return True, active
    return False, active if isinstance(active, dict) else {}


def _speedrun_timer_projection(data_dir, now, active, active_record):
    empty = {
        'state': 'absent', 'status': None, 'env': None, 'attempt_no': None,
        'generation': None, 'runtime_matches_active': None,
        'attempt_id_consistent': None, 'current_index': None,
        'splits_count': None, 'start_source': None, 'dnf_reason': None,
        'pb_eligible': None, 'total_ms': None, 'heartbeat_age_sec': None,
        'heartbeat_future': False, 'file_age_sec': None, 'stale': None,
    }
    path = Path(data_dir) / 'timer.json'
    try:
        timer, modified = _speedrun_read_json(path, _SPEEDRUN_TIMER_LIMIT)
    except FileNotFoundError:
        return dict(empty), {}
    except (OSError, ValueError, UnicodeError, TypeError):
        return {**empty, 'state': 'invalid'}, {}
    if (timer.get('schema') != 1 or timer.get('game') != _SPEEDRUN_GAME
            or timer.get('status') not in _SPEEDRUN_TIMER_STATUSES
            or not isinstance(timer.get('runtime_id'), str)):
        return {**empty, 'state': 'invalid'}, timer

    now_int = int(now)
    runtime_id = timer.get('runtime_id')
    attempt_no = _speedrun_int(timer.get('attempt_no'), 1, 1000000)
    attempt_id = timer.get('attempt_id')
    if isinstance(attempt_id, str):
        expected = (f'a{attempt_no:04d}-{runtime_id}' if attempt_no is not None else None)
        attempt_id_consistent = expected is not None and attempt_id == expected
    else:
        attempt_id_consistent = None
    heartbeat_ms = timer.get('heartbeat_at_ms')
    heartbeat_age = None
    heartbeat_future = False
    if type(heartbeat_ms) is int and heartbeat_ms >= 0:
        heartbeat_future = heartbeat_ms > now_int * 1000 + 60000
        heartbeat_age = min(max(0, now_int - heartbeat_ms // 1000), 7 * 86400)
    status = timer.get('status')
    start_source = timer.get('start_source')
    dnf_reason = timer.get('dnf_reason')
    total_ms = (_speedrun_int(timer.get('total_ms'), 0, 10**10)
                if status in {'finished', 'dnf'} else None)
    stale = None
    if (active and timer.get('env') == 'soren' and status in {'pending', 'running'}
            and not heartbeat_future and heartbeat_age is not None):
        stale = heartbeat_age > _SPEEDRUN_STALE_SEC
    try:
        file_age = min(max(0, int(now_int - modified)), 7 * 86400)
    except (TypeError, ValueError, OverflowError):
        file_age = None
    return {
        'state': 'ok',
        'status': status,
        'env': timer.get('env') if timer.get('env') in _SPEEDRUN_ENVS else None,
        'attempt_no': attempt_no,
        'generation': _speedrun_int(timer.get('generation'), 1, 10**9),
        'runtime_matches_active': (runtime_id == active_record.get('runtime_id')) if active else None,
        'attempt_id_consistent': attempt_id_consistent,
        'current_index': _speedrun_int(timer.get('current_index'), 0, _SPEEDRUN_SEGMENTS),
        'splits_count': min(len(timer.get('splits')), 99) if isinstance(timer.get('splits'), list) else None,
        'start_source': (start_source if start_source in _SPEEDRUN_START_SOURCES
                         else 'other' if isinstance(start_source, str) else None),
        'dnf_reason': (dnf_reason if dnf_reason in _SPEEDRUN_DNF_REASONS
                       else 'other' if isinstance(dnf_reason, str) else None),
        'pb_eligible': timer.get('pb_eligible') if type(timer.get('pb_eligible')) is bool else None,
        'total_ms': total_ms,
        'heartbeat_age_sec': heartbeat_age,
        'heartbeat_future': heartbeat_future,
        'file_age_sec': file_age,
        'stale': stale,
    }, timer


def _speedrun_records_projection(data_dir):
    result = {'state': 'absent', 'next_attempt_no': None,
              'pb_total_ms': None, 'sum_of_best_ms': None, 'rebuilt': False}
    try:
        records, _mtime = _speedrun_read_json(
            Path(data_dir) / 'records.json', _SPEEDRUN_RECORDS_LIMIT)
    except FileNotFoundError:
        return result
    except (OSError, ValueError, UnicodeError, TypeError):
        return {**result, 'state': 'invalid'}
    pb = records.get('pb') if isinstance(records.get('pb'), dict) else {}
    return {
        'state': 'ok',
        'next_attempt_no': _speedrun_int(records.get('next_attempt_no'), 1, 10**9),
        'pb_total_ms': _speedrun_int(pb.get('total_ms'), 0, 10**10),
        'sum_of_best_ms': _speedrun_int(records.get('sum_of_best_ms'), 0, 10**10),
        'rebuilt': records.get('rebuilt') is True,
    }


def _speedrun_history_projection(data_dir):
    result = {'state': 'absent', 'rows': 0, 'bytes': 0}
    rows = collections.deque(maxlen=_SPEEDRUN_HISTORY_ROWS)
    path = Path(data_dir) / 'attempts.jsonl'
    try:
        meta = os.lstat(path)
    except FileNotFoundError:
        return result, []
    except OSError:
        return {**result, 'state': 'invalid'}, []
    result['bytes'] = max(0, int(meta.st_size))
    if stat.S_ISLNK(meta.st_mode) or not stat.S_ISREG(meta.st_mode):
        return {**result, 'state': 'invalid'}, []
    if meta.st_size > _SPEEDRUN_HISTORY_LIMIT:
        return {**result, 'state': 'oversize', 'rows': 0}, []
    try:
        file_fd = _speedrun_open_no_follow(path)
    except FileNotFoundError:
        return result, []
    except OSError:
        return {**result, 'state': 'invalid'}, []
    try:
        try:
            if not stat.S_ISREG(os.fstat(file_fd).st_mode):
                return {**result, 'state': 'invalid'}, []
            raw = _speedrun_read_fd(file_fd, _SPEEDRUN_HISTORY_LIMIT)
        except ValueError:
            return {**result, 'state': 'oversize', 'rows': 0}, []
        except OSError:
            return {**result, 'state': 'invalid', 'rows': 0}, []
    finally:
        os.close(file_fd)
    damaged = False
    for line in raw.splitlines(keepends=True):
        if not line.strip():
            continue
        if len(line) > _SPEEDRUN_HISTORY_LINE_LIMIT:
            damaged = True
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            damaged = True
            continue
        if not isinstance(row, dict):
            damaged = True
            continue
        rows.append({
            'attempt_id': row.get('attempt_id'),
            'attempt_no': _speedrun_int(row.get('attempt_no'), 1, 1000000),
            'status': row.get('status'),
            'archived': row.get('archived') is True,
        })
    rows = list(rows)
    result['rows'] = len(rows)
    result['state'] = 'damaged' if damaged else 'ok'
    return result, rows


def _speedrun_attempt_dirs(data_dir):
    path = Path(data_dir) / 'attempts'
    try:
        meta = os.lstat(path)
    except (FileNotFoundError, OSError):
        return [], False
    if stat.S_ISLNK(meta.st_mode) or not stat.S_ISDIR(meta.st_mode):
        return [], False
    names = []
    truncated = False
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                name = entry.name
                if name.startswith('.') or not _speedrun_valid_component(name):
                    continue
                if len(names) >= _SPEEDRUN_MAX_ATTEMPT_DIRS:
                    truncated = True
                    break
                names.append(name)
    except OSError:
        pass
    return names, truncated


def _speedrun_real_dir(path):
    try:
        meta = os.lstat(path)
    except (FileNotFoundError, OSError):
        return False
    return not stat.S_ISLNK(meta.st_mode) and stat.S_ISDIR(meta.st_mode)


def _speedrun_attempt_layout(data_dir, attempt_id):
    attempts_dir = Path(data_dir) / 'attempts'
    attempt_dir = attempts_dir / attempt_id
    spool_dir = attempt_dir / 'spool'
    valid = (_speedrun_real_dir(attempts_dir)
             and _speedrun_real_dir(attempt_dir))
    return attempts_dir, attempt_dir, spool_dir, valid


def _speedrun_spool_has_files(path, budget):
    """Whether a spool has a regular file; budget exhaustion means True."""
    path = Path(path)
    attempt_dir = path.parent
    attempts_dir = attempt_dir.parent
    if not (_speedrun_real_dir(attempts_dir)
            and _speedrun_real_dir(attempt_dir)
            and _speedrun_real_dir(path)):
        return False, False
    stack = [path]
    while stack:
        if budget[0] <= 0:
            return True, True
        current = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            continue
        try:
            with entries:
                for entry in entries:
                    if budget[0] <= 0:
                        return True, True
                    budget[0] -= 1
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            return True, False
                    except OSError:
                        continue
        except OSError:
            continue
    return False, False


def _speedrun_storage_usage(data_dir):
    result = {'scan_complete': True, 'files': 0, 'apparent_bytes': 0,
              'allocated_bytes': 0, 'symlink_entries': 0}
    try:
        root_st = os.lstat(data_dir)
    except OSError:
        result['scan_complete'] = False
        return result
    seen = set()

    def account(st):
        result['files'] += 1
        if not stat.S_ISLNK(st.st_mode):
            result['apparent_bytes'] += max(0, int(st.st_size))
        key = (int(st.st_dev), int(st.st_ino))
        if key not in seen:
            seen.add(key)
            result['allocated_bytes'] += _storage_allocated_bytes(st)

    account(root_st)
    if not stat.S_ISDIR(root_st.st_mode) or stat.S_ISLNK(root_st.st_mode):
        result['scan_complete'] = False
        return result
    stack = [Path(data_dir)]
    while stack:
        current = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            result['scan_complete'] = False
            continue
        try:
            with entries:
                for entry in entries:
                    if result['files'] >= _SPEEDRUN_MAX_ENTRIES:
                        result['scan_complete'] = False
                        return result
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        result['scan_complete'] = False
                        continue
                    account(st)
                    if stat.S_ISLNK(st.st_mode):
                        result['symlink_entries'] += 1
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(Path(entry.path))
        except OSError:
            result['scan_complete'] = False
    return result


def _speedrun_r2_env_state(home):
    try:
        meta = os.lstat(Path(home) / '.config' / 'docich' / 'r2.env')
    except FileNotFoundError:
        return 'absent'
    except OSError:
        return 'unreadable'
    if not stat.S_ISREG(meta.st_mode):
        return 'not_regular'
    if meta.st_mode & 0o077:
        return 'insecure_mode'
    return 'present'


def _speedrun_archive_projection(data_dir, rows, dir_names, dir_truncated, timer, now):
    attempts_root = Path(data_dir) / 'attempts'
    try:
        attempts_meta = os.lstat(attempts_root)
        attempts_root_bad = (stat.S_ISLNK(attempts_meta.st_mode)
                             or not stat.S_ISDIR(attempts_meta.st_mode))
    except FileNotFoundError:
        attempts_root_bad = False
    except OSError:
        attempts_root_bad = True
    ids = []
    for row in rows:
        attempt_id = row.get('attempt_id')
        if (_speedrun_valid_component(attempt_id) and attempt_id not in ids):
            ids.append(attempt_id)
    for name in dir_names:
        if name not in ids:
            ids.append(name)

    pending = archived = failed = backoff_active = 0
    dropped_for_cap = 0
    error_counts = {}
    spool_budget = [_SPEEDRUN_MAX_ENTRIES]
    spool_budget_exhausted = False
    now_ms = int(now) * 1000
    for attempt_id in ids:
        if attempts_root_bad:
            continue
        row = {}
        for candidate in reversed(rows):
            if candidate.get('attempt_id') == attempt_id:
                row = candidate
                break
        _attempts_dir, attempt_dir, spool_dir, layout_valid = _speedrun_attempt_layout(
            data_dir, attempt_id)
        manifest = {}
        if layout_valid:
            try:
                manifest, _mtime = _speedrun_read_json(
                    attempt_dir / 'manifest.json', _SPEEDRUN_SMALL_JSON_LIMIT)
            except (OSError, ValueError, UnicodeError, TypeError):
                manifest = {}
        status = row.get('status')
        if not (isinstance(status, str) and status in _SPEEDRUN_TIMER_STATUSES):
            candidate = manifest.get('status') or manifest.get('result')
            status = candidate if isinstance(candidate, str) else None
        if (isinstance(timer, dict) and timer.get('status') == 'running'
                and timer.get('attempt_id') == attempt_id):
            status = 'running'
        is_archived = row.get('archived') is True or manifest.get('archived') is True
        if not layout_valid:
            has_files = False
        elif spool_budget_exhausted:
            has_files = True
        else:
            has_files, spool_budget_exhausted = _speedrun_spool_has_files(
                spool_dir, spool_budget)
        if status in {'finished', 'dnf'}:
            if is_archived and not has_files:
                archived += 1
            else:
                pending += 1
        archive_state = {}
        if layout_valid:
            try:
                archive_state, _mtime = _speedrun_read_json(
                    attempt_dir / 'archive_state.json', _SPEEDRUN_SMALL_JSON_LIMIT)
            except (OSError, ValueError, UnicodeError, TypeError):
                archive_state = {}
        last_error = archive_state.get('last_error')
        if last_error:
            failed += 1
            if (isinstance(last_error, str) and len(last_error) <= 64
                    and (last_error in _SPEEDRUN_ARCHIVE_CODES
                         or _SPEEDRUN_HTTP_CODE_RE.fullmatch(last_error))):
                code = last_error
            else:
                code = 'other'
            error_counts[code] = error_counts.get(code, 0) + 1
        retry_at = archive_state.get('next_retry_at_ms')
        if type(retry_at) is int and retry_at > now_ms:
            backoff_active += 1
        dropped = archive_state.get('dropped_for_cap')
        if type(dropped) is int and dropped > 0:
            dropped_for_cap = min(10**9, dropped_for_cap + dropped)

    ranked = sorted(error_counts.items(), key=lambda item: (-item[1], item[0]))
    last_errors = dict(ranked[:4])
    remainder = sum(count for _code, count in ranked[4:])
    if remainder:
        last_errors['other'] = last_errors.get('other', 0) + remainder
    return {
        'pending': pending,
        'archived': archived,
        'failed': failed,
        'backoff_active': backoff_active,
        'dropped_for_cap': dropped_for_cap,
        'last_errors': last_errors,
        'attempt_dirs': len(dir_names),
        'attempt_dirs_truncated': dir_truncated,
    }


def _speedrun_quarantined_files(data_dir):
    count = 0
    try:
        with os.scandir(data_dir) as entries:
            for entry in entries:
                if count >= 1000:
                    break
                try:
                    if ('.corrupt-' in entry.name
                            and entry.is_file(follow_symlinks=False)):
                        count += 1
                except OSError:
                    continue
    except OSError:
        pass
    return count


def _speedrun_code(value, allowed):
    """A fixed code, ``other`` for an unknown string, otherwise ``None``."""
    if not isinstance(value, str):
        return None
    return value if value in allowed else 'other'


def _speedrun_segment_row(segment):
    row = [_speedrun_int(segment.get(key), 0, _SPEEDRUN_SEGMENTS - 1)
           for key in ('index', 'end_index')]
    row.extend(_speedrun_int(segment.get(key), 0, 10**10)
               for key in _SPEEDRUN_SEGMENT_VALUES)
    return row


def _speedrun_segments_entry(data_dir, attempt_id, attempt_no, status):
    """Integer summary of one attempt's ``segments.json``."""
    entry = {'state': 'invalid', 'attempt_no': attempt_no, 'result': status}
    try:
        document, _mtime = _speedrun_read_json(
            Path(data_dir) / 'attempts' / attempt_id / 'segments.json',
            _SPEEDRUN_SMALL_JSON_LIMIT)
    except FileNotFoundError:
        return {**entry, 'state': 'absent'}
    except (OSError, ValueError, UnicodeError, TypeError, RecursionError):
        return entry
    segments = document.get('segments')
    if (document.get('schema') != 1 or document.get('game') != _SPEEDRUN_GAME
            or document.get('attempt_id') != attempt_id
            or not isinstance(segments, list)):
        return entry
    measurement = document.get('measurement')
    if not isinstance(measurement, dict):
        measurement = {}
    rows = [_speedrun_segment_row(segment)
            for segment in segments[:_SPEEDRUN_SEGMENTS]
            if isinstance(segment, dict)]
    return {
        **entry,
        'state': 'ok',
        'total_ms': _speedrun_int(document.get('total_ms'), 0, 10**10),
        'measurement': _speedrun_code(measurement.get('logs'), _SPEEDRUN_LOG_STATES),
        'llm': _speedrun_code(measurement.get('llm'), _SPEEDRUN_LLM_STATES),
        'segments': rows or None,
        'truncated': len(segments) > _SPEEDRUN_SEGMENTS,
    }


def _speedrun_recent_segments(data_dir, rows):
    """The newest ended attempts, newest first; ``None`` when there are none.

    ``attempt_id`` only locates the file and is never part of the output.
    """
    entries = []
    seen = set()
    for row in reversed(rows):
        attempt_id = row.get('attempt_id')
        if not _speedrun_valid_component(attempt_id) or attempt_id in seen:
            continue
        seen.add(attempt_id)
        status = row.get('status')
        if not (isinstance(status, str) and status in _SPEEDRUN_ENDED_STATUSES):
            continue
        entries.append(_speedrun_segments_entry(
            data_dir, attempt_id, row.get('attempt_no'), status))
        if len(entries) >= _SPEEDRUN_RECENT_ATTEMPTS:
            break
    return entries or None


def _speedrun_fit_section(section):
    """Drop ``recent_segments`` first when the section exceeds its ceiling."""
    if 'recent_segments' in section:
        encoded = json.dumps(section, separators=(',', ':'), sort_keys=True,
                             ensure_ascii=False).encode('utf-8')
        if len(encoded) > _SPEEDRUN_SECTION_BYTES:
            del section['recent_segments']
            section['recent_segments_omitted'] = True
    return section


def _collect_hanjuku_speedrun(state_dir, now, *, home):
    """Read-only fixed projection of the speedrun RTA records.

    This deliberately reimplements the file reads.  The RTA package's normal
    readers can repair/quarantine files, create locks, or read credentials;
    diagnostics must only observe fixed enums, counts, ages and bytes.
    """
    active = False
    active_record = {}
    try:
        active, active_record = _speedrun_game_active(state_dir)
    except Exception:
        active = False
        active_record = {}
    try:
        speedrun_dir = Path(state_dir) / 'speedrun'
        for component in (speedrun_dir, speedrun_dir / 'hanjuku-speedrun'):
            try:
                comp_st = os.lstat(component)
            except FileNotFoundError:
                return {'status': 'absent', 'active': active}
            except OSError:
                return {'status': 'unavailable', 'active': active}
            if stat.S_ISLNK(comp_st.st_mode) or not stat.S_ISDIR(comp_st.st_mode):
                return {'status': 'unavailable', 'active': active}
        data_dir = speedrun_dir / 'hanjuku-speedrun'

        timer, timer_raw = _speedrun_timer_projection(data_dir, now, active, active_record)
        records = _speedrun_records_projection(data_dir)
        history, rows = _speedrun_history_projection(data_dir)
        dir_names, dir_truncated = _speedrun_attempt_dirs(data_dir)
        archive = _speedrun_archive_projection(
            data_dir, rows, dir_names, dir_truncated, timer_raw, now)
        archive['r2_env'] = _speedrun_r2_env_state(home)
        storage = _speedrun_storage_usage(data_dir)
        try:
            recent_segments = _speedrun_recent_segments(data_dir, rows)
        except Exception:
            # Optional evidence must not blank the rest of the section.
            recent_segments = None
        full = {
            'status': 'ok',
            'active': active,
            'timer': timer,
            'records': records,
            'history': history,
            'archive': archive,
            'storage': storage,
            'quarantined_files': _speedrun_quarantined_files(data_dir),
            'recent_segments': recent_segments,
        }
        if not active:
            full = {
                'status': 'ok',
                'active': False,
                'timer': {
                    'status': timer.get('status'),
                    'attempt_no': timer.get('attempt_no'),
                },
                'archive': {
                    'pending': archive.get('pending'),
                    'failed': archive.get('failed'),
                    'r2_env': archive.get('r2_env'),
                },
                'storage': {
                    'apparent_bytes': storage.get('apparent_bytes'),
                    'scan_incomplete': storage.get('scan_complete') is False,
                },
                'quarantined_files': full['quarantined_files'],
                'recent_segments': recent_segments,
            }
        return _speedrun_fit_section(_speedrun_prune(full))
    except Exception:
        return {'status': 'unavailable', 'active': active}


HANJUKU_DAMAGE_CARDS = frozenset({
    'イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース', 'ダンスライン',
    'グリンボー', 'カルゲンジー', 'ピッグローラー', 'ラピニアール', 'カンケリン',
    'デッドガン', 'ノリウツール', 'ブレイコウ', 'クースカン', 'ブンシーン', 'ゼンマイン',
    'バルムンク', 'ミックミー', 'ファイアーボイス', 'グルミー', 'ブラックホール',
    'シュプレボイス', 'エンジェリン', 'ころぼぐんだん', 'バグストーム', 'リューキーシ',
    'ドデカヘー', 'マグネガキン', 'キャトルミュー', 'ビッグウェイブ', 'ハリケーン', 'ファバード',
})
HANJUKU_DAMAGE_REASONS = frozenset({
    'single_card_lethal', 'healing_not_a_kill', 'no_autonomous_egg_trigger',
    'egg_drop_candidate_not_a_kill', 'observed_control_chain_not_a_kill',
    'summon_already_observed', 'inspect_live_inventory_before_selection',
    'control_has_no_observed_followup', 'nonlethal_egg_risk',
    'damage_or_egg_risk_unclassified', 'egg_capture_lethal',
})


def _project_hanjuku_card_assessment(value, tick):
    """One numerical prediction, not a card-use or victory receipt."""
    if (not isinstance(value, dict) or type(tick) is not int or tick < 0
            or type(value.get('tick')) is not int or not 0 <= value['tick'] <= tick):
        return None
    def bounded(value, upper):
        return value if type(value) is int and 0 <= value <= upper else None
    def enum(value, allowed):
        return value if type(value) is str and value in allowed else None
    out = {'prediction_only': True, 'age_ticks': bounded(tick-value['tick'], 10000000),
           'card': enum(value.get('card'), HANJUKU_DAMAGE_CARDS),
           'target_kind': enum(value.get('target_kind'), {
               'general', 'boss_general', 'egg_monster', 'boss_monster', 'unknown'}),
           'reason': enum(value.get('reason'), HANJUKU_DAMAGE_REASONS)}
    for key in ('enemy_hp', 'raw_damage_min', 'enemy_soldier_hp_upper',
                'damage_lower_bound', 'remaining_hp_upper'):
        out[key] = bounded(value.get(key), 9999)
    for key in ('ally_soldiers', 'enemy_soldiers'):
        out[key] = bounded(value.get(key), 6)
    for key in ('lethal', 'egg_drop_fit', 'allowed'):
        out[key] = value.get(key) if type(value.get(key)) is bool else None
    return out


def _collect_hanjuku_projection_recovery(state_dir):
    """Current adopted mirror/guard births only; no identifiers or argv emitted."""
    result = {'status': 'unavailable', 'present': False, 'identity_matches': None,
              'guard_alive': None, 'player_alive': None}
    try:
        root = Path(state_dir)
        canonical, _ = _read_hanjuku_record(root / 'game_switch.json')
        active = canonical.get('active')
        if (not isinstance(active, dict) or active.get('game') != 'hanjuku-hero'
                or type(active.get('generation')) is not int
                or not isinstance(active.get('runtime_id'), str)
                or not re.fullmatch(r'g[1-9][0-9]*-[a-f0-9]{8}', active['runtime_id'])
                or active['generation'] != int(active['runtime_id'].split('-')[0][1:])
                or not isinstance(active.get('lease_id'), str) or not active['lease_id']):
            return result
        runtime = root / 'runtimes' / active['runtime_id']
        if runtime.is_symlink():
            return result
        path = runtime / _REG.HANJUKU_PROJECTION_RECOVERY['receipt_file']
        if not path.exists():
            return result
        result['present'] = True
        record, _ = _read_hanjuku_record(path)
        expected = {k: active[k] for k in ('game', 'runtime_id', 'generation', 'lease_id')}
        result['identity_matches'] = record.get('identity') == expected
        if not result['identity_matches']:
            result['status'] = 'unverified'
            return result
        def alive(entry, role):
            if (not isinstance(entry, dict) or type(entry.get('pid')) is not int
                    or entry['pid'] < 2 or not isinstance(entry.get('start'), str)
                    or not entry['start'].isdecimal()):
                return False
            try:
                raw = (Path('/proc') / str(entry['pid']) / 'stat').read_text()
                fields = raw[raw.rfind(')')+2:].split()
                if fields[0] == 'Z' or fields[19] != entry['start']:
                    return False
                argv_raw = (Path('/proc') / str(entry['pid']) / 'cmdline').read_bytes()
                if len(argv_raw) > 8192:
                    return False
                argv = [word.decode() for word in argv_raw.split(b'\0') if word]
                if role == 'guard':
                    owner=record.get('game_owner') or {}
                    return argv[1:] == ['-m', _REG.HANJUKU_PROJECTION_RECOVERY['module'], 'guard',
                                        active['runtime_id'],str(owner.get('pid')),str(owner.get('start'))]
                digest = record.get('player_argv_sha256')
                if not argv or Path(argv[0]).name != 'ffplay' or not isinstance(digest, str):
                    return False
                argv[0] = 'ffplay'
                return hashlib.sha256(json.dumps(argv).encode()).hexdigest() == digest
            except (OSError, ValueError, IndexError):
                return False
        result['guard_alive'] = alive(record.get('guard'), 'guard')
        result['player_alive'] = alive(record.get('player'), 'player')
        status = record.get('status')
        result['status'] = status if status in {'prepared', 'stopped', 'failed', 'cleanup_failed'} else 'unverified'
        if status == 'ready' and result['guard_alive'] and result['player_alive']:
            presentation, _ = _read_hanjuku_record(runtime / 'presentation.json')
            recovery = presentation.get('recovery')
            if (presentation.get('status') == 'ready' and presentation.get('projection') == record.get('projection')
                    and isinstance(recovery, dict) and recovery.get('identity') == expected
                    and recovery.get('player') == record.get('player') and recovery.get('guard') == record.get('guard')):
                result['status'] = 'healthy'
        again, _ = _read_hanjuku_record(root / 'game_switch.json')
        if again != canonical:
            result.update(status='unverified', identity_matches=False)
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return {**result, 'status': 'unverified'}


def _hanjuku_runtime_terminal(root, runtime_id):
    """Fixed-enemy projection of a rolled-back/failed Hanjuku runtime dir:
    which reviewed terminal markers are present. Enums and booleans only;
    no bytes, paths beyond the fixed layout, or private state escape."""
    result = {
        'runtime_present': False, 'presentation_status': None,
        'receipt_status': None, 'gameplay_files': None,
        'states_files': None,
    }
    try:
        runtime = root / 'runtimes' / runtime_id
        if not re.fullmatch(r'g[0-9]+-[a-f0-9]{8}', runtime_id) or not runtime.is_dir():
            return result
        result['runtime_present'] = True
        presentation, _ = _read_hanjuku_record(runtime / 'presentation.json')
        status = presentation.get('status')
        if status in {'prepared', 'ready', 'stopped', 'presentation_failed',
                      'cleanup_failed', 'failed'}:
            result['presentation_status'] = status
        elif status is not None:
            result['presentation_status'] = 'other'
        receipt, _ = _read_hanjuku_record(runtime / 'hanjuku_resume.json')
        rstatus = receipt.get('status')
        if rstatus in {'prepared', 'claimed', 'queued'}:
            result['receipt_status'] = rstatus
        elif rstatus is not None:
            result['receipt_status'] = 'other'
        result['gameplay_files'] = sorted(
            name for name in ('hanjuku_bot.json', 'hanjuku_run.json',
                              'hanjuku_events.jsonl')
            if (runtime / name).exists())
        states = runtime / 'states'
        if states.is_dir():
            result['states_files'] = sorted(entry.name for entry in states.iterdir())
    except (OSError, ValueError, TypeError):
        pass
    return result


def _collect_hanjuku_resume(state_dir):
    """Fixed metadata projection; does not read checkpoint/ROM bytes."""
    unavailable = {'status': 'unavailable', 'basis': 'resume_receipt'}
    try:
        root = Path(state_dir)
        canonical, _ = _read_hanjuku_record(root / 'game_switch.json')
        request, _ = _read_hanjuku_record(root / 'hanjuku-resume/hanjuku_resume.json')
        status = request.get('status')
        if status in {'prepared', 'queued'}:
            ledger = {}
            try:
                ledger, _ = _read_hanjuku_record(root / 'corner_rotation.json')
            except (OSError, ValueError):
                pass
            inbox = None
            try:
                inbox, _ = _read_hanjuku_record(root / 'corner_manual_queue.json')
            except (OSError, ValueError):
                pass
            choices = [inbox, ledger.get('queued_manual'), ledger.get('pending')]
            if any(isinstance(q, dict) and q.get('resume_latest') is True
                   and q.get('request_id') == request.get('request_id')
                   and q.get('corner') == 'hanjuku-hero' for q in choices):
                return {**unavailable, 'status': 'queued'}
            return {**unavailable, 'status': 'prepared' if status == 'prepared' else 'unverified'}
        owner = canonical.get('candidate') if status == 'claimed' else canonical.get('active')
        keys = ('game', 'runtime_id', 'generation', 'lease_id', 'request_id')
        active = canonical.get('active')
        if active is not None and not isinstance(active, dict):
            return unavailable
        if (status == 'claimed' and request.get('game') == 'hanjuku-hero'
                and request.get('corner') == 'hanjuku-hero'
                and isinstance(request.get('runtime_id'), str)
                and re.fullmatch(r'g[0-9]+-[a-f0-9]{8}', request['runtime_id'])
                and canonical.get('phase') in {'ready', 'idle'}
                and not any(canonical.get(k) for k in ('candidate', 'previous', 'retiring',
                                                       'operation', 'request_id'))
                and (active or {}).get('game') != 'hanjuku-hero'):
            receipt, _ = _read_hanjuku_record(
                root / 'runtimes' / request['runtime_id'] / 'hanjuku_resume.json')
            request_again, _ = _read_hanjuku_record(root / 'hanjuku-resume/hanjuku_resume.json')
            again, _ = _read_hanjuku_record(root / 'game_switch.json')
            if again != canonical or request_again != request:
                return {**unavailable, 'status': 'identity_changed'}
            if receipt != request:
                return {**unavailable, 'status': 'unverified'}
            # Metadata only: this is NOT proof that recovery is safe. The
            # operator rechecks rollback, gameplay, resources and sealed bytes
            # under writer locks before accepting this reservation fingerprint.
            digest = hashlib.sha256(json.dumps(request, sort_keys=True,
                separators=(',', ':'), allow_nan=False).encode()).hexdigest()
            return {**unavailable, 'status': 'detached_claim',
                    'reservation_fingerprint': digest,
                    'runtime_terminal': _hanjuku_runtime_terminal(
                        root, request['runtime_id'])}
        if (not isinstance(owner, dict) or owner.get('game') != 'hanjuku-hero'
                or not isinstance(owner.get('runtime_id'), str)
                or not re.fullmatch(r'g[0-9]+-[a-f0-9]{8}', owner['runtime_id'])
                or any(request.get(k) != owner.get(k) for k in keys[:-1])):
            return unavailable
        receipt, _ = _read_hanjuku_record(root / 'runtimes' / owner['runtime_id'] / 'hanjuku_resume.json')
        if any(receipt.get(k) != request.get(k) for k in keys) or receipt.get('status') != status:
            return {**unavailable, 'status': 'unverified'}
        again, _ = _read_hanjuku_record(root / 'game_switch.json')
        if again != canonical:
            return {**unavailable, 'status': 'identity_changed'}
        if status == 'claimed':
            return {**unavailable, 'status': 'claimed'}
        chapter = receipt.get('chapter')
        if status == 'verified' and type(chapter) is int and 1 <= chapter <= 12:
            return {**unavailable, 'status': 'verified_receipt', 'chapter': chapter,
                    'core_roundtrip_record': True}
        return {**unavailable, 'status': 'unverified'}
    except (OSError, ValueError, TypeError):
        return unavailable


_HANJUKU_REFILL_ENUMS = {
    'scope': frozenset({'current', 'unknown'}),
    'count': frozenset({'zero', 'low', 'below_target', 'enough', 'unknown'}),
    'basis': frozenset({'screen_total', 'observed_plus_paid_refill', 'unread_total',
                        'unverified_refill', 'unknown'}),
    'check': frozenset({'none', 'opening', 'requested', 'quantity_requested',
                        'closing', 'measured', 'unverified', 'unknown'}),
    'check_result': frozenset({'none', 'measured', 'unverified', 'unknown'}),
    'outcome': frozenset({'none', 'cancelled', 'insufficient_funds', 'unverified',
                          'attempt_limit', 'not_attempted', 'unknown'}),
    'receipt': frozenset({'none', 'pending', 'paid', 'unverified', 'unknown'}),
    'repair': frozenset({'none', 'hero', 'general', 'both', 'unknown'}),
    'planned': frozenset({'zero', 'positive', 'unknown'}),
    # Release condition of the hero repair reserve (#2601); wounded/moving are the only writer codes.
    'hero_deferred': frozenset({'none', 'wounded', 'moving', 'unknown'}),
    'roster': frozenset({'unavailable', 'partial', 'complete_no_pending',
                          'complete_all_seen', 'complete_missing', 'unknown'}),
    'recruit': frozenset({'none', 'pending', 'check', 'opened', 'done', 'unverified',
                         'deferred_army', 'deferred_egg', 'deferred_cash', 'deferred_roster',
                         'deferred_economy', 'not_affordable', 'not_needed', 'unknown'}),
}
_HANJUKU_REFILL_BOOLS = ('payroll_pending', 'low_priority', 'done', 'egg_hold', 'recruit_hold')
# Bounded gold amounts of the repair reserves (#2601); bools are excluded.
_HANJUKU_REFILL_INTS = ('hero_reserve', 'general_reserve')


def _compact_hanjuku_refill(value):
    """Only fixed enums/bools/bounded ints survive: never a writer's reason or names."""
    if not isinstance(value, dict) or value.get('scope') != 'current':
        return {'scope': 'unknown'}
    out = {key: value[key] if isinstance(value.get(key), str) and value[key] in allowed
           else 'unknown' for key, allowed in _HANJUKU_REFILL_ENUMS.items()}
    out.update({key: value.get(key) if type(value.get(key)) is bool else None
                for key in _HANJUKU_REFILL_BOOLS})
    out.update({key: value.get(key) if type(value.get(key)) is int and 0 <= value[key] <= 1_000_000
                else None for key in _HANJUKU_REFILL_INTS})
    return out


def _hanjuku_refill_roster(mem, same_identity, chapter, month):
    """Validate stored roster receipts without importing unverified bot code.

    Mirrors roster.fresh's raw/completed-survey choice, with exact scope types.
    Contract tests compare both paths with the strategy's read-only reader.
    """
    now = mem.get('tick')
    if type(now) is not int:
        return None

    def valid(receipt, *, surveyed=False):
        if not isinstance(receipt, dict):
            return False
        names, tick = receipt.get('names'), receipt.get('tick')
        return (same_identity(receipt.get('identity'))
                and type(receipt.get('chapter')) is int and receipt['chapter'] == chapter
                and type(receipt.get('month')) is str and receipt['month'] == month
                and type(tick) is int
                and (0 <= tick <= now if surveyed else 0 <= now - tick < 400)
                and isinstance(names, list) and 1 <= len(names) <= 32
                and all(isinstance(n, str) and n and
                        (not surveyed or len(n) <= 32 and '\ufffd' not in n) for n in names)
                and len(set(names)) == len(names))

    house = peek_owned_value(mem, 'house')
    if house is not None and not isinstance(house, dict):
        return None
    survey, house = mem.get('roster_survey'), house or {}
    if isinstance(house, dict) and 'roster_started' not in house and isinstance(survey, dict):
        receipt, scope = survey.get('receipt'), survey.get('scope')
        statuses, dirty = survey.get('statuses'), survey.get('dirty')
        if (type(survey.get('schema')) is int and survey['schema'] == 1
                and same_identity(survey.get('identity'))
                and isinstance(scope, list) and len(scope) == 2
                and type(scope[0]) is int and scope[0] == chapter
                and type(scope[1]) is str and scope[1] == month
                and valid(receipt, surveyed=True) and receipt.get('complete') is True
                and isinstance(statuses, dict) and set(statuses) == set(receipt['names'])
                and isinstance(dirty, dict) and set(dirty) <= set(receipt['names'])
                and all(isinstance(fields, list) and all(isinstance(f, str) for f in fields)
                        and set(fields) <= {'hp', 'location', 'egg'} for fields in dirty.values())
                and all(isinstance(row, dict) and row.get('general') == name
                        and row.get('month') == month
                        and type(row.get('observed_chapter')) is int and row['observed_chapter'] == chapter
                        and type(row.get('observed_tick')) is int
                        and receipt['tick'] <= row['observed_tick'] <= now
                        and type(row.get('broken')) is bool for name, row in statuses.items())
                and all(isinstance(survey.get(key, {}), dict)
                        and set(survey.get(key, {})) <= set(receipt['names'])
                        and all(type(v) is int and 0 <= v <= 10**6
                                for v in survey.get(key, {}).values())
                        for key in ('dirty_revisions', 'read_revisions'))):
            return receipt
    receipt = mem.get('recruit_roster')
    return receipt if valid(receipt) else None


def _project_hanjuku_refill(mem, active):
    """Current-month recorded gates only, not a newly computed spend decision.

    Caller already pins bot/run identity and a <=30s bot mtime. No extra file
    or log is read. The writer's unverified receipt/ended attempt stays so.
    """
    identity = {key: active[key] for key in HANJUKU_TACTICAL_KEYS}
    def same_identity(value):
        return (isinstance(value, dict) and value.keys() == identity.keys()
                and all(type(value[key]) is type(expected) and value[key] == expected
                        for key, expected in identity.items()))
    chapter, month, shop = mem.get('chapter'), mem.get('month'), mem.get('shop')
    if (not same_identity(mem.get('_run_identity')) or type(chapter) is not int
            or not 1 <= chapter <= 12 or not isinstance(month, str)
            or re.fullmatch(r'[1-9][0-9]*-(?:[1-9]|1[0-2])', month) is None
            or not isinstance(shop, dict) or shop.get('key') != month):
        return {'scope': 'unknown'}
    def same_scope(value):
        return (isinstance(value, list) and len(value) == 3 and same_identity(value[0])
                and type(value[1]) is int and value[1] == chapter
                and type(value[2]) is str and value[2] == month)
    count = mem.get('soldiers_seen')
    current = (same_scope(mem.get('soldiers_seen_scope')) and mem.get('soldiers_seen_key') == month
               and type(count) is int and 0 <= count <= 1_000_000)
    check, receipt = mem.get('army_count_check'), shop.get('soldier_receipt')
    check_current = isinstance(check, dict) and same_scope(check.get('scope'))
    low, pending = shop.get('low_army_refill'), mem.get('recruit_payroll_pending')
    hero, general = shop.get('hero_repair_reserve', 0), shop.get('general_repair_reserve', 0)
    repair_valid = all(type(n) is int and 0 <= n <= 1_000_000 for n in (hero, general))
    planned = shop.get('soldiers')
    outcome = shop.get('refill_outcome')
    # Use the same read-only freshness contract as recruitment. Only the
    # relationship is public; names and historical membership stay private.
    roster_gate = 'unknown'
    try:
        seen = _hanjuku_refill_roster(mem, same_identity, chapter, month)
        valid_pending = (pending is None or isinstance(pending, list)
                         and len(pending) <= 32
                         and all(isinstance(n, str) and n for n in pending))
        if (seen is None or not same_identity(seen.get('identity'))
                or type(seen.get('chapter')) is not int or seen['chapter'] != chapter
                or type(seen.get('month')) is not str or seen['month'] != month):
            roster_gate = 'unavailable'
        elif seen.get('complete') is not True:
            roster_gate = 'partial'
        elif valid_pending:
            roster_gate = ('complete_no_pending' if not pending else
                           'complete_all_seen' if set(pending) <= set(seen['names'])
                           else 'complete_missing')
    except (ImportError, ValueError, TypeError, KeyError, RecursionError):
        pass
    out = {'scope': 'current', 'roster': roster_gate,
           'count': ('unknown' if not current else 'zero' if count == 0 else
                     'low' if count <= 20 else 'below_target' if count < 50 else 'enough'),
           'basis': mem.get('soldiers_seen_basis') if current else 'unknown',
           'check': ('none' if check is None else check.get('stage') if isinstance(check, dict)
                     and check_current else 'unknown'),
           'check_result': ('none' if check is None else
                            check.get('result', 'none') if check_current else 'unknown'),
           'outcome': 'none' if outcome is None else outcome,
           'receipt': ('none' if receipt is None or receipt is False else receipt.get('status')
                       if isinstance(receipt, dict) and receipt.get('key') == month else 'unknown'),
           'repair': ('unknown' if not repair_valid else 'both' if hero and general else
                      'hero' if hero else 'general' if general else 'none'),
           'hero_reserve': hero if repair_valid else None,
           'general_reserve': general if repair_valid else None,
           'hero_deferred': 'none' if shop.get('hero_repair_deferred') is None else shop['hero_repair_deferred'],
           'planned': ('unknown' if type(planned) is not int or not 0 <= planned <= 99 else
                       'positive' if planned else 'zero'),
           'recruit': 'none' if shop.get('recruit') is None else shop['recruit'],
           'payroll_pending': (False if pending is None else bool(pending) if isinstance(pending, list)
                               and len(pending) <= 32 and all(isinstance(x, str) for x in pending) else None),
           'low_priority': (False if low is None else low.get('active') if isinstance(low, dict)
                            and type(low.get('version')) is int and low['version'] == 1
                            and same_scope(low.get('scope')) else None),
           'done': shop.get('soldiers_done')}
    for field, key in (('egg_hold', 'reserve'), ('recruit_hold', 'recruit_reserve')):
        value = shop.get(key, 0)
        out[field] = bool(value) if type(value) is int and 0 <= value <= 1_000_000 else None
    return _compact_hanjuku_refill(out)


def _project_hanjuku_house_deferral(mem, active):
    """Recent recorded cancellation, not proof of the physical reason or outcome."""
    record = mem.get('last_house_deferral')
    if not isinstance(record, dict):
        return None
    for identity in (mem.get('_run_identity'), record.get('identity')):
        if (not isinstance(identity, dict) or any(
                type(identity.get(k)) is not type(active.get(k)) or identity.get(k) != active.get(k)
                for k in HANJUKU_TACTICAL_KEYS)):
            return None
    tick, observed = mem.get('tick'), record.get('tick')
    if (type(tick) is not int or type(observed) is not int or observed < 0
            or not 0 <= tick - observed <= 400
            or type(record.get('chapter')) is not int or record['chapter'] != mem.get('chapter')
            or not isinstance(mem.get('month'), str)
            or not re.fullmatch(r'[1-9][0-9]*-(?:[1-9]|1[0-2])', mem['month'])
            or record.get('month') != mem['month']):
        return None
    return _compact_hanjuku_house_deferral({
        'age_ticks': tick - observed, 'code': record.get('code'), 'phase': record.get('phase')})


def _compact_hanjuku_house_deferral(value):
    if not isinstance(value, dict) or type(value.get('age_ticks')) is not int or not 0 <= value['age_ticks'] <= 400:
        return None
    code = value.get('code')
    phase = value.get('phase')
    return {'age_ticks': value['age_ticks'],
            'code': code if isinstance(code, str) and code in (
                'position_unread', 'alignment_limit', 'route_unverified', 'other') else 'unknown',
            'phase': phase if isinstance(phase, str) and phase in (
                'castle_confirm', 'house_view', 'house_confirm') else 'other'}


def _hanjuku_decision_rows(runtime, active, clock):
    """Parsed decision/event rows from the active runtime's own log tail.

    Only allowlisted tokens, fixed screen kinds and ages leave this reader.
    Reasons, chart steps, general/castle names, frame hashes and identities
    remain private; a malformed or unattributed line is skipped.
    """
    out = []
    try:
        fd = _open_hanjuku_scene_source(Path(runtime) / "hanjuku_decisions.jsonl")
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return out
            offset = max(0, info.st_size - 64 * 1024)
            os.lseek(fd, offset, os.SEEK_SET)
            raw = os.read(fd, 64 * 1024 + 1)[:64 * 1024]
            if offset:
                newline = raw.find(b"\n")
                raw = raw[newline + 1:] if newline >= 0 else b""
            lines = raw.decode("utf-8", errors="replace").splitlines()[-256:]
        finally:
            os.close(fd)
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not _hanjuku_scene_matches(row, active):
                    continue
                event = row.get("event")
                decision = row.get("decision")
                if not isinstance(event, str) or not re.fullmatch(r"[a-z_]{1,48}", event):
                    continue
                if decision is not None and (
                        not isinstance(decision, str)
                        or not re.fullmatch(r"[a-z_]{1,64}", decision)):
                    continue
                age = _hanjuku_scene_age(row.get("at"), clock)
                if age is None:
                    continue
                kind = row.get("screen_kind")
                kind = kind if kind in HANJUKU_DECISION_SCREEN_KINDS else "other"
                variant = row.get("strategy_variant")
                out.append({"event": event, "decision": decision,
                            "screen_kind": kind, "age_sec": age,
                            "strategy_variant": (
                                variant if isinstance(variant, str)
                                and re.fullmatch(r"[a-z_]{1,40}", variant) else None),
                            # Only the planned pad buttons (release waits are
                            # skipped): "which input kept being sent" was the
                            # missing evidence for a menu livelock. None for a
                            # decision row or an unreadable action shape.
                            "buttons": _hanjuku_decision_buttons_skipping_wait(
                                row.get("planned_actions"))})
            except (ValueError, TypeError, OverflowError, RecursionError):
                continue
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return []
    return out


HANJUKU_EGG_OUTCOME_TAIL_BYTES = 4 * 1024 * 1024
HANJUKU_EGG_OUTCOME_MAX_VERSIONS = 8
HANJUKU_EGG_OUTCOME_COUNTERS = (
    'rows', 'egg_rescue', 'egg_rescue_dying', 'hero_recheck', 'battle_results',
    'battle_losses', 'loss_egg_available_unused', 'loss_egg_white_seen',
    'hero_egg_rescue', 'hero_egg_rescue_dying',
    'hero_results', 'hero_losses', 'hero_loss_egg_available_unused',
)


def _empty_hanjuku_battle_observability(status='unavailable'):
    return {
        'status': status,
        'window_rows': 0,
        'occlusion_readthrough': 0,
        'occlusion_context_match': 0,
        'occlusion_voiced_mark_fade': 0,
        'capture_evidence': 0,
        'capture_sources': {'roof': 0, 'world_map': 0, 'other': 0},
        'transition_frames': 0,
        'transition_unknown_screen': 0,
        'transition_dark80': 0,
        'transition_panel_missing': 0,
        'transition_hand_missing': 0,
        'transition_text_present': 0,
        'transition_pending_successor': 0,
        'transition_pending_command_open': 0,
        'transition_pending_card_flow': 0,
        'card_return_rows': 0,
        'card_return_uncredited': 0,
        'card_return_missing': 0,
        'card_return_receipt_missing': 0,
        'last_age_sec': {
            'occlusion_readthrough': None,
            'capture_evidence': None,
            'transition_frame': None,
            'card_return': None,
        },
    }


def _hanjuku_egg_outcome_counts(runtime, active, now, *, include_battle_observability=False):
    """Fixed egg/battle outcome counters per bot version, no names emitted.

    Counts the active runtime's own decision-log tails (previous, then
    current; at most 4 MiB each) against the pinned active identity. Only
    ``decision`` rows with a finite numeric ``at`` count. The ally name is
    compared in-process for the hero subset and never leaves this function;
    only version keys and integer counters are returned. The optional battle
    observability projection reuses the same pass and emits only counts,
    fixed source tokens and ages for the #6972 follow-up signals.
    """
    def unavailable_result():
        out = {'status': 'unavailable', 'window_rows': 0, 'window_sec': 0,
               'versions_omitted': 0, 'versions': {}}
        if include_battle_observability:
            out['battle_observability'] = _empty_hanjuku_battle_observability()
        return out

    if type(now) not in (int, float) or not math.isfinite(now):
        return unavailable_result()
    try:
        versions = {}
        window_rows = 0
        min_at = None
        opened_any = False
        battle_obs = _empty_hanjuku_battle_observability('ok')
        battle_last_at = {}

        def remember_signal(key, at):
            battle_last_at[key] = max(at, battle_last_at.get(key, at))
        for filename in ('hanjuku_decisions.previous.jsonl',
                         'hanjuku_decisions.jsonl'):
            fd = None
            try:
                fd = _open_hanjuku_scene_source(Path(runtime) / filename)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    continue
                offset = max(0, info.st_size - HANJUKU_EGG_OUTCOME_TAIL_BYTES)
                os.lseek(fd, offset, os.SEEK_SET)
                raw = os.read(fd, HANJUKU_EGG_OUTCOME_TAIL_BYTES + 1)[
                    :HANJUKU_EGG_OUTCOME_TAIL_BYTES]
                if offset:
                    newline = raw.find(b"\n")
                    raw = raw[newline + 1:] if newline >= 0 else b""
                lines = raw.decode("utf-8", errors="replace").splitlines()
                opened_any = True
            except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                continue
            finally:
                if fd is not None:
                    os.close(fd)
            for line in lines:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or not _hanjuku_scene_matches(row, active):
                        continue
                    if row.get('event') != 'decision':
                        continue
                    at = row.get('at')
                    # Match _hanjuku_decision_rows: only timestamps inside
                    # [0, now] count, so window_sec stays bounded.
                    if (type(at) not in (int, float) or not math.isfinite(at)
                            or at < 0 or at > now):
                        continue
                except (ValueError, TypeError, OverflowError, RecursionError):
                    continue
                # bot_version originates from the BOT_VERSION constant the bot
                # writes itself; this pattern only bounds its output shape.
                version = row.get('bot_version')
                version = (version if isinstance(version, str) and re.fullmatch(
                    r'hanjuku-chart-v\d+-[a-z0-9-]{1,60}', version) else 'unknown')
                counters = versions.get(version)
                if counters is None:
                    counters = versions[version] = dict.fromkeys(
                        HANJUKU_EGG_OUTCOME_COUNTERS, 0)
                counters['rows'] += 1
                window_rows += 1
                if min_at is None or at < min_at:
                    min_at = at
                metric = row.get('observed_metric')
                metric = metric if isinstance(metric, dict) else {}
                decision = row.get('decision')
                if include_battle_observability:
                    battle_obs['window_rows'] += 1
                    if decision == 'battle_occlusion_readthrough':
                        battle_obs['occlusion_readthrough'] += 1
                        remember_signal('occlusion_readthrough', at)
                        source = row.get('match_source') or metric.get('match_source')
                        if source in {'attack_plan', 'garrison'}:
                            battle_obs['occlusion_context_match'] += 1
                        if metric.get('evidence') == 'voiced_mark_fade':
                            battle_obs['occlusion_voiced_mark_fade'] += 1
                    elif decision == 'attack_successor_capture_evidence':
                        battle_obs['capture_evidence'] += 1
                        remember_signal('capture_evidence', at)
                        source = metric.get('capture_source')
                        source = source if source in {'roof', 'world_map'} else 'other'
                        battle_obs['capture_sources'][source] += 1
                    elif decision == 'battle_transition_frame':
                        battle_obs['transition_frames'] += 1
                        remember_signal('transition_frame', at)
                        if row.get('screen') == 'unknown':
                            battle_obs['transition_unknown_screen'] += 1
                        dark = metric.get('dark25')
                        if (type(dark) in (int, float) and math.isfinite(dark)
                                and dark >= 0.8):
                            battle_obs['transition_dark80'] += 1
                        if metric.get('battle_panel_present') is False:
                            battle_obs['transition_panel_missing'] += 1
                        if metric.get('hand_present') is False:
                            battle_obs['transition_hand_missing'] += 1
                        text_chars = metric.get('text_chars')
                        if type(text_chars) is int and text_chars > 0:
                            battle_obs['transition_text_present'] += 1
                        pending = metric.get('pending')
                        pending = pending if isinstance(pending, list) else []
                        successor_keys = {
                            'successor_seen', 'attack_successor_seen',
                            'entry_successor_seen', 'unlocated_successor_seen',
                            'unlocated_zero_candidate', 'finished_replacement_seen'}
                        if any(isinstance(item, str) and item in successor_keys
                               for item in pending):
                            battle_obs['transition_pending_successor'] += 1
                        if 'command_open_pending' in pending:
                            battle_obs['transition_pending_command_open'] += 1
                        if any(isinstance(item, str) and item.startswith('card_flow:')
                               for item in pending):
                            battle_obs['transition_pending_card_flow'] += 1
                    elif decision == 'sortie_outcome':
                        returned = metric.get('cards_returned')
                        if isinstance(returned, list) and returned:
                            battle_obs['card_return_rows'] += 1
                            remember_signal('card_return', at)
                            uncredited = metric.get('card_stock_uncredited')
                            if (isinstance(uncredited, dict) and any(
                                    type(value) is int and value > 0
                                    for value in uncredited.values())):
                                battle_obs['card_return_uncredited'] += 1
                            audit = metric.get('card_return_audit')
                            if isinstance(audit, dict):
                                missing = audit.get('missing_cards')
                                if isinstance(missing, list) and missing:
                                    battle_obs['card_return_missing'] += 1
                                if type(audit.get('receipt_confirm_tick')) is not int:
                                    battle_obs['card_return_receipt_missing'] += 1
                if decision == 'battle_egg_before_retreat':
                    counters['egg_rescue'] += 1
                    general = row.get('general')
                    is_hero_general = (isinstance(general, str)
                                       and general in ('どうし', 'しゅじんこう'))
                    if is_hero_general:
                        counters['hero_egg_rescue'] += 1
                    if metric.get('dying_with_egg') is True:
                        counters['egg_rescue_dying'] += 1
                        if is_hero_general:
                            counters['hero_egg_rescue_dying'] += 1
                elif decision == 'battle_hero_survival_recheck':
                    counters['hero_recheck'] += 1
                elif decision == 'battle_result':
                    counters['battle_results'] += 1
                    ally = row.get('ally')
                    is_hero = isinstance(ally, str) and ally in ('どうし', 'しゅじんこう')
                    if is_hero:
                        counters['hero_results'] += 1
                    if row.get('outcome') == 'loss':
                        counters['battle_losses'] += 1
                        if metric.get('egg_available_unused') is True:
                            counters['loss_egg_available_unused'] += 1
                            if is_hero:
                                counters['hero_loss_egg_available_unused'] += 1
                        egg_selected = metric.get('egg_selected')
                        if (metric.get('egg_white_seen') is True
                                and type(egg_selected) is int and egg_selected == 0):
                            counters['loss_egg_white_seen'] += 1
                        if is_hero:
                            counters['hero_losses'] += 1
        if not opened_any:
            return unavailable_result()
        ranked = sorted(versions.items(),
                        key=lambda item: (item[1]['rows'], item[0]), reverse=True)
        window_sec = 0 if min_at is None else max(0, int(now - min_at))
        for key, signal_at in battle_last_at.items():
            if key in battle_obs['last_age_sec']:
                battle_obs['last_age_sec'][key] = max(0, int(now - signal_at))
        result = {'status': 'ok', 'window_rows': window_rows,
                  'window_sec': window_sec,
                  'versions_omitted': max(0, len(ranked) - HANJUKU_EGG_OUTCOME_MAX_VERSIONS),
                  'versions': dict(ranked[:HANJUKU_EGG_OUTCOME_MAX_VERSIONS])}
        if include_battle_observability:
            result['battle_observability'] = battle_obs
        return result
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return unavailable_result()


def _recent_hanjuku_decisions(runtime, active, clock, *, limit=8):
    """Last fixed decision/event names from the active runtime's own log."""
    return _hanjuku_decision_rows(runtime, active, clock)[-limit:]


def _hanjuku_sortie_launch(rows):
    """Bounded launch-vs-repick signal from the decision tail itself.

    A picked order fires ``order_start``; a sortie that actually leaves fires
    ``order_launched``. Repeated picks with no launch in the same tail window
    is the observed select-then-cancel loop (order_start → castle_menu → map),
    which carried no signal until now and read as a healthy map walk.
    """
    counts = {}
    for row in rows:
        decision = row.get('decision')
        if isinstance(decision, str):
            counts[decision] = counts.get(decision, 0) + 1
    starts = counts.get('order_start', 0)
    launched = counts.get('order_launched', 0)
    return {'order_start': starts,
            'order_launched': launched,
            'stalled': starts >= 3 and launched == 0}


HANJUKU_CAMP_DECISIONS = frozenset({
    'camp_found', 'camp_enter', 'camp_menu_not_opened', 'camp_menu_unread',
    'camp_position_unconfirmed', 'camp_recall_aborted', 'camp_recall_skipped',
    'camp_recall_unconfirmed', 'camp_recall_requested', 'camp_recall_input_sent',
    'camp_recall_preempted',
    'camp_recall_picker_not_open', 'camp_recall_scene_abandoned',
    'camp_recall_battle_reset',
    'hero_recall_skipped', 'retreat_recheck_pending', 'retreat_recheck_unconfirmed',
    'retreat_recheck_invalidated', 'camp_fort_sortie', 'camp_hp_observation',
})


def _hanjuku_camp_tail(rows):
    """Bounded camp events in the same decision tail as ``sortie_launch``.

    The last-eight window is dominated by ``action_plan`` rows, so a camp that
    keeps being found, entered and given up on was invisible: "the bot ignores
    the tent" and "the bot is inside a bounded retry window" read the same.
    """
    counts = {}
    for row in rows:
        decision = row.get('decision')
        if isinstance(decision, str) and decision in HANJUKU_CAMP_DECISIONS:
            counts[decision] = counts.get(decision, 0) + 1
    return {'counts': counts}


HANJUKU_RECALL_STAGES = frozenset({
    'to_camp', 'hero_focus', 'hero_open', 'menu', 'dest', 'await_dispatch',
    'recheck_roster_open', 'recheck_roster_read', 'recheck_status', 'recheck_read',
    'recheck_close', 'fort_menu', 'fort_list', 'fort_status', 'fort_status_read',
})


HANJUKU_HERO_HUB_SKIP_REASONS = frozenset({
    'partial 名簿', '計画競合', '守備不足', '経路不可',
})


def _compact_hanjuku_hero_hub_move(mem):
    """Bounded hero->hub move bookkeeping: planned flag and hold reasons.

    The once-a-month hero hub move used to be invisible in diagnostics
    when held, so a month of ``partial 名簿`` / ``計画競合`` holds looked
    identical to a move that simply had not been evaluated. Only the
    fixed skip-reason tokens, the planned flag and the bookkeeping month
    leave here; reasons text and castle names stay in the private log.
    """
    book = _plan_region(mem).get('hero_hub_move_eval')
    if not isinstance(book, dict):
        book = mem.get('hero_hub_move_eval')
    if not isinstance(book, dict):
        return None
    skipped = book.get('skipped')
    month = book.get('month')
    return {
        'month': month if isinstance(month, str) and len(month) <= 16 else None,
        'planned': book.get('planned') is True,
        'skipped': ([reason for reason in skipped
                     if reason in HANJUKU_HERO_HUB_SKIP_REASONS][:4]
                    if isinstance(skipped, list) else []),
    }


def _compact_hanjuku_hero_plan(mem):
    """Ground truth for the hero->hub move inside the stored plan.

    The bookkeeping row (``hero_hub_move``) only says the month was spent
    with a ``計画競合`` hold; it cannot tell a hero order queued behind its
    escorts from a hero order that is not in the plan at all, nor which
    escort step still gates it. Ch12 production (19-5..19-7) sat at
    ``planned: true, skipped: [計画競合]`` for months with no hero sortie,
    and the bounded orders view (statuses of attempted steps only) never
    showed the pending hero step itself. Project the stored plan's hero /
    escort rows with their execution statuses, the interim hero order,
    the boss-staging phase and any hero sortie, so one diagnostics run
    names the exact gate. General names stay allowlist-only; castles,
    steps and statuses are the same fixed tokens already projected.
    """
    def _text(value, limit=32):
        return value if isinstance(value, str) and len(value) <= limit else None

    def _general(value):
        return value if value in HANJUKU_PROJECTABLE_GENERAL_NAMES else None

    region = _plan_region(mem)
    statuses = region.get('orders') if isinstance(region.get('orders'), dict) else {}
    if not statuses and isinstance(mem.get('orders'), dict):
        statuses = mem['orders']

    def _row(order):
        if not isinstance(order, dict):
            return None
        hero = order.get('hero_hub_move') is True
        escort = order.get('hero_escort_move') is True
        if not (hero or escort):
            return None
        step = _text(order.get('step'))
        return {'step': step,
                'general': _general(order.get('general')),
                'source': _text(order.get('source')),
                'target': _text(order.get('target')),
                'purpose': _text(order.get('purpose'), 16),
                'status': (_text(statuses.get(step), 32)
                           if isinstance(step, str) else None),
                'hero': hero, 'escort': escort}

    plan = region.get('chart_plan')
    if not isinstance(plan, dict):
        plan = mem.get('chart_plan') if isinstance(mem.get('chart_plan'), dict) else {}
    rows = [row for row in (_row(o) for o in (plan.get('orders') or ()))
            if row is not None][:8]
    adjust = mem.get('chart_adjust') if isinstance(mem.get('chart_adjust'), dict) else {}
    interim = _row(adjust.get('interim_order'))
    staging = region.get('boss_staging')
    if not isinstance(staging, dict):
        staging = mem.get('boss_staging') if isinstance(mem.get('boss_staging'), dict) else {}
    phase = staging.get('phase')
    if phase not in ('gathering', 'ready', 'abandoned', 'idle'):
        phase = None
    world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
    sorties = mem.get('sorties') if isinstance(mem.get('sorties'), dict) else world.get('sorties', {})
    hero_sorties = [{'step': _text(step),
                     'status': _text(value.get('status')),
                     'target': _text(value.get('target'))}
                    for step, value in (sorties.items() if isinstance(sorties, dict) else ())
                    if isinstance(value, dict) and value.get('general') == 'どうし'][:4]
    if not rows and interim is None and phase is None and not hero_sorties:
        return None
    return {'plan_source': _text(plan.get('source'), 16),
            'orders': rows,
            'interim': interim,
            'staging_phase': phase,
            'hero_sorties': hero_sorties}


def _compact_hanjuku_recall(mem):
    """Bounded camp-recall state: why a visible camp is or is not recalled.

    Only fixed stage tokens, bounded counts and the cursor-cell target leave
    this reader; generals, castles and reasons stay in the private log. The
    retry window is the reason a still-visible tent can sit for hundreds of
    observations, so its age and length are projected beside the state.
    """
    flow = mem.get('flow') if isinstance(mem.get('flow'), dict) else {}
    out = {'state': 'idle'}
    state = flow.get('recall')
    if isinstance(state, dict):
        stage = state.get('stage')
        target = state.get('target')
        steps = state.get('steps')
        out = {'state': 'recalling',
               'stage': stage if stage in HANJUKU_RECALL_STAGES else 'other',
               'steps': steps if type(steps) is int and 0 <= steps <= 1000 else None,
               'named': state.get('retreat_recheck') is True,
               'hero': state.get('hero') is True,
               'target': (list(target) if isinstance(target, (list, tuple)) and len(target) == 2
                          and all(type(axis) is int for axis in target) else None)}
    skip = flow.get('recall_skip')
    if isinstance(skip, dict):
        tick, armed = mem.get('tick'), skip.get('tick')
        window = flow.get('recall_skip_ticks')
        window = window if type(window) is int and 0 < window <= 100000 else 400
        age = tick - armed if type(tick) is int and type(armed) is int else None
        retry = flow.get('recall_retry')
        count = retry.get('count') if isinstance(retry, dict) else None
        out['skip'] = {'age': age if age is not None and 0 <= age <= 100000 else None,
                       'window': window,
                       'retry': count if type(count) is int and 0 <= count <= 100 else None}
    queue = flow.get('retreat_rechecks')
    if isinstance(queue, dict):
        out['queue'] = len(queue) if len(queue) <= 64 else None
    budget = flow.get('retreat_anonymous_budget')
    if isinstance(budget, dict):
        reads = budget.get('reads')
        out['anonymous_reads'] = reads if type(reads) is int and 0 <= reads <= 1000 else None
    return out


# Mirror of strategy/orders.BOSS_RELAUNCH_LIMIT: the bot re-sends a boss
# sortie this many times before parking it. The collector runs as a standalone
# file on the VM, so a test pins the two values together instead of importing
# game code at runtime.
HANJUKU_MARCH_RELAUNCH_LIMIT = 2
HANJUKU_PROJECTABLE_GENERAL_NAMES = (
    frozenset(_HANJUKU_GENERAL_EGGS)
    | frozenset({'どうし', '騎馬A', '騎馬B', '騎馬C'})
)
HANJUKU_SORTIE_PURPOSES = frozenset({'attack', 'house', 'move', 'retake'})
# Fixed chapter-4 site names. A victory record's free-form site label must not
# become a channel for arbitrary text; only these reviewed labels are emitted.
HANJUKU_SEASON_SITES = frozenset({
    '四季王城(北西)', '四季王城(北東)', '四季王城(南西)', '四季王城(南東)'})


def _compact_post_month(last):
    """The month's status-walk outcome: fixed tokens and counts only.

    The walk records ``complete``, ``failed`` and the hero-castle manifest
    result; there is no free-text result token (v550 projected one that the
    policy never writes, so it always read null).
    """
    if not isinstance(last, dict):
        return None
    carry = last.get('carry')
    manifest = last.get('manifest') if isinstance(last.get('manifest'), dict) else {}
    return {'complete': last.get('complete') is True,
            'failed': last.get('failed') if isinstance(last.get('failed'), str) else None,
            'manifest_done': manifest.get('done') is True,
            'manifest_arrived': (len(manifest['arrived'])
                                 if isinstance(manifest.get('arrived'), (list, tuple)) else None),
            'carry': len(carry) if isinstance(carry, (list, tuple)) else None}


def _compact_boss_probes(probes):
    """Which boss-cell candidates the adopted plan rotates (v544): counts only."""
    if not isinstance(probes, dict) or not probes:
        return None
    indices = sorted({v for v in probes.values() if type(v) is int and v >= 0})
    return {'steps': len(probes), 'indices': indices[:12]}


def _compact_boss_cell(reading, now):
    """The Y-view measured boss cell (v538): fixed chapter/cell/counts only."""
    if not isinstance(reading, dict):
        return None
    chapter = reading.get('chapter')
    cell = reading.get('cell')
    tick = reading.get('tick')
    readings = reading.get('readings')
    point = None
    if isinstance(cell, (list, tuple)) and len(cell) == 2 and all(type(v) is int for v in cell):
        point = [cell[0], cell[1]]
    age = tick if type(tick) is int and type(now) is int else None
    return {'chapter': chapter if type(chapter) is int else None,
            'cell': point,
            'readings': readings if type(readings) is int and readings > 0 else None,
            'age_ticks': (max(0, now - age) if age is not None else None)}


HANJUKU_SELECTION_STATES = frozenset({'watching', 'exhausted', 'other'})
HANJUKU_SELECTION_ACTIONS = frozenset({'a', 'move', 'scan', 'hold', 'other'})
HANJUKU_GENERAL_JUMP_PHASES = frozenset({'menu', 'list', 'confirm'})
# Fixed failure classifications written by map._end_general_jump / confirm.
# Anything else collapses to "other" (never free text).
HANJUKU_GENERAL_JUMP_WHY = frozenset({
    'limit', 'menu_not_open', 'unexpected_menu', 'hand_hidden',
    'roster_missing', 'list_not_open', 'unexpected_list', 'general_missing',
    'select_opens_status', 'month_menu', 'confirm', 'other',
})
HANJUKU_GENERAL_JUMP_SKIP_LIMIT = 200
HANJUKU_GENERAL_JUMP_ABSENT_LIMIT = 3600
HANJUKU_GENERAL_JUMP_ABSENT_MAX = 14400
HANJUKU_JUMP_TRIPS_PER_SORTIE = 3


def _hanjuku_absent_skip_window(strikes):
    """Same bounded backoff as map._absent_skip_window (no bot import)."""
    n = strikes if type(strikes) is int and strikes >= 1 else 1
    return min(HANJUKU_GENERAL_JUMP_ABSENT_LIMIT << min(n - 1, 4),
               HANJUKU_GENERAL_JUMP_ABSENT_MAX)


def _hanjuku_policy_int(value, maximum=1_000_000):
    return value if type(value) is int and 0 <= value <= maximum else None


def _compact_hanjuku_selection_loop(mem):
    """Latest general-select episode, without its castle/step key or names.

    ``mem['general_select_watch']`` is keyed by the logical sortie (which can
    contain a castle name) and each entry keeps the step and the cursor's
    general for its own bookkeeping. Only the bounded counters, the fixed
    state/action tokens, the roster/slot numbers and the age leave here.
    """
    watch = mem.get('general_select_watch')
    if not isinstance(watch, dict):
        return None
    latest = None
    latest_tick = None
    for entry in watch.values():
        if not isinstance(entry, dict):
            continue
        tick = entry.get('last_tick')
        if type(tick) is not int:
            continue
        if latest is None or tick >= latest_tick:
            latest, latest_tick = entry, tick
    if latest is None:
        return None
    tick = mem.get('tick')
    age = (tick - latest_tick if type(tick) is int and 0 <= tick - latest_tick <= 10_000_000
           else None)
    state = latest.get('state')
    action = latest.get('last_action')
    return {
        'state': state if state in HANJUKU_SELECTION_STATES else 'other',
        'obs': _hanjuku_policy_int(latest.get('obs')),
        'limit': _hanjuku_policy_int(latest.get('limit'), 1_000),
        'roster_size': _hanjuku_policy_int(latest.get('roster_size'), 64),
        'target_slot': _hanjuku_policy_int(latest.get('target_slot'), 64),
        'target_switches': _hanjuku_policy_int(latest.get('target_switches'), 1_000),
        'direction_flips': _hanjuku_policy_int(latest.get('direction_flips'), 1_000),
        'confirm_without_transition': _hanjuku_policy_int(latest.get('confirm_miss'), 1_000),
        'unconfirmed_visits': _hanjuku_policy_int(latest.get('unconfirmed_visits'), 8),
        'last_action': (action if action in HANJUKU_SELECTION_ACTIONS else 'other'),
        'age_ticks': age,
    }


def _compact_hanjuku_general_jump(mem):
    """Anonymous summary of the roster-jump budget and its last failure."""
    jump = mem.get('general_jump')
    active = isinstance(jump, dict)
    tick = mem.get('tick')
    last = mem.get('general_jump_last')
    budget = mem.get('general_jump_budget')
    sorties = budget.get('sorties') if isinstance(budget, dict) else None
    sorties = sorties if isinstance(sorties, dict) else {}
    spent = 0
    for row in sorties.values():
        if (isinstance(row, dict) and type(row.get('count')) is int
                and row['count'] >= HANJUKU_JUMP_TRIPS_PER_SORTIE):
            spent += 1
    skips = mem.get('general_jump_skip')
    skips = skips if isinstance(skips, dict) else {}
    active_skips = 0
    active_absent = 0
    for row in skips.values():
        if not isinstance(row, dict):
            continue
        since = row.get('tick')
        if type(tick) is not int or type(since) is not int:
            continue
        if row.get('absent') is True:
            limit = _hanjuku_absent_skip_window(row.get('strikes'))
        else:
            limit = HANJUKU_GENERAL_JUMP_SKIP_LIMIT
        if 0 <= tick - since < limit:
            active_skips += 1
            if row.get('absent') is True:
                active_absent += 1
    why = last.get('why') if isinstance(last, dict) else None
    last_tick = last.get('tick') if isinstance(last, dict) else None
    last_age = (tick - last_tick if type(tick) is int and type(last_tick) is int
                and 0 <= tick - last_tick <= 10_000_000 else None)
    phase = jump.get('phase') if active else None
    return {
        'active': active,
        'phase': phase if phase in HANJUKU_GENERAL_JUMP_PHASES else None,
        'age': _hanjuku_policy_int(jump.get('age'), 10_000) if active else None,
        'total': _hanjuku_policy_int(jump.get('total'), 10_000) if active else None,
        'scrolls': _hanjuku_policy_int(jump.get('scrolls'), 1_000) if active else None,
        'skips_active': min(active_skips, 64),
        'absent_active': min(active_absent, 64),
        'budget_spent_sorties': min(spent, 64),
        'last_why': (why if why in HANJUKU_GENERAL_JUMP_WHY else 'other') if why is not None else None,
        'last_age_ticks': last_age,
    }


def _compact_hanjuku_orders_duplicates(orders):
    """How many local steps were re-issued under several A:/I: prefixes."""
    if not isinstance(orders, dict):
        return {'orders_total': 0, 'local_steps': 0,
                'duplicated_local_steps': 0, 'max_prefixes_per_local_step': 0}
    groups = {}
    for step in orders:
        if not isinstance(step, str):
            continue
        local = step.rsplit(':', 1)[-1]
        groups.setdefault(local, []).append(step)
    duplicated = sum(1 for steps in groups.values() if len(steps) > 1)
    return {
        'orders_total': min(len(orders), 10_000),
        'local_steps': min(len(groups), 10_000),
        'duplicated_local_steps': min(duplicated, 10_000),
        'max_prefixes_per_local_step': min(max((len(steps) for steps in groups.values()),
                                               default=0), 1_000),
    }


def _hanjuku_plan_signature(value):
    """Fixed screen-kind/button pair for one decision-plan signature."""
    if not isinstance(value, dict):
        return None
    kind = value.get('screen_kind')
    kind = kind if kind in HANJUKU_DECISION_SCREEN_KINDS else 'other'
    buttons = value.get('buttons')
    if buttons is None:
        buttons_out = None
    elif isinstance(buttons, list) and len(buttons) <= 16:
        buttons_out = [name if isinstance(name, str) and name in HANJUKU_DECISION_BUTTONS
                       else 'other' for name in buttons][:8]
    else:
        buttons_out = None
    return {'screen_kind': kind, 'buttons': buttons_out}


def _compact_hanjuku_plan_repeats(plans):
    """Only the repeat evidence that must survive when ``corners`` is dropped.

    ``retro_corner.decision_plans`` is the full projection; this keeps just
    ``top_signature`` and ``trailing_repeat`` inside the always-retained policy
    so a hard-ceiling ``corners`` omission cannot hide a menu loop. The values
    are already fixed tokens/counts, re-bounded here.
    """
    if not isinstance(plans, dict):
        return None
    top = _hanjuku_plan_signature(plans.get('top_signature'))
    if top is not None:
        count = plans.get('top_signature', {}).get('count')
        top = {**top, 'count': _hanjuku_policy_int(count, 1_000_000)}
    trailing = plans.get('trailing_repeat')
    trailing_out = None
    if isinstance(trailing, dict):
        period = trailing.get('period')
        period = period if type(period) is int and 1 <= period <= 4 else None
        repeats = trailing.get('repeats')
        signatures = trailing.get('signatures')
        signatures_out = None
        if isinstance(signatures, list) and len(signatures) <= 4:
            signatures_out = [_hanjuku_plan_signature(item) for item in signatures]
            if any(item is None for item in signatures_out):
                signatures_out = None
        trailing_out = {'period': period,
                        'repeats': _hanjuku_policy_int(repeats, 1_000_000),
                        'signatures': signatures_out}
    return {'top_signature': top, 'trailing_repeat': trailing_out}


def _compact_hanjuku_policy(mem, state=None, *, plan_repeats=None):
    """Small map/route summary that survives the tactical detail drop.

    The full tactical section is dropped when the diagnostics envelope is
    large, which hid chapter/active/orders exactly when a sortie had stopped.
    Keep only fixed names, bounded counts and status tokens; no arbitrary
    free text, runtime identities, frame hashes or decision reasons.
    """
    if not isinstance(mem, dict):
        return None
    def text(value, limit=64):
        return value if isinstance(value, str) and len(value) <= limit else None
    def names(value, limit=12):
        return ([item for item in value if isinstance(item, str)][:limit]
                if isinstance(value, list) else None)
    def count(value, maximum=1_000_000):
        return value if type(value) is int and 0 <= value <= maximum else None
    def general_name(value):
        value = text(value, 32)
        return value if value in HANJUKU_PROJECTABLE_GENERAL_NAMES else None
    orders = _plan_region(mem).get('orders') if isinstance(_plan_region(mem).get('orders'), dict) else {}
    world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
    garrison = mem.get('garrison') if isinstance(mem.get('garrison'), dict) else world.get('garrison', {})
    sorties = mem.get('sorties') if isinstance(mem.get('sorties'), dict) else world.get('sorties', {})
    launched_orders = (mem.get('launched_orders') if isinstance(mem.get('launched_orders'), dict)
                       else world.get('launched_orders', {}))
    if not isinstance(launched_orders, dict):
        launched_orders = {}
    relaunches = mem.get('boss_relaunch') if isinstance(mem.get('boss_relaunch'), dict) else {}
    victories = mem.get('boss_victories') if isinstance(mem.get('boss_victories'), dict) else {}
    retries = mem.get('retries') if isinstance(mem.get('retries'), dict) else {}
    lost = mem.get('lost') if isinstance(mem.get('lost'), list) else None
    unknown = mem.get('general_location_unknown')
    unknown = unknown if isinstance(unknown, list) else None
    discovery = mem.get('map_discovery') if isinstance(mem.get('map_discovery'), dict) else {}
    registration = mem.get('map_registration') if isinstance(mem.get('map_registration'), dict) else {}
    chart_adjust = mem.get('chart_adjust') if isinstance(mem.get('chart_adjust'), dict) else {}
    battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    monster = mem.get('monster_panel') if isinstance(mem.get('monster_panel'), dict) else {}
    cursor = mem.get('cursor')
    tick = mem.get('tick')
    state = state if isinstance(state, dict) else {}
    def sortie_row(step, value):
        # A stalled march is an age, not only a status: the same overdue row
        # may be waiting for its bounded retry or parked after exhaustion.
        started = value.get('tick')
        age = (tick - started if type(tick) is int and type(started) is int
               and 0 <= tick - started <= 10_000_000 else None)
        purpose = text(value.get('purpose'), 16)
        return {'status': text(value.get('status'), 32),
                'target': text(value.get('target'), 32),
                'planned_target': text(value.get('planned_target'), 32),
                'purpose': purpose if purpose in HANJUKU_SORTIE_PURPOSES else None,
                'general': general_name(value.get('general')),
                'age_ticks': age,
                'relaunch': count(relaunches.get(step), 1000)}
    rows = [(text(step, 32) or '?', sortie_row(step, value))
            for step, value in sorties.items() if isinstance(value, dict)]
    # Keep in-flight marches in the bounded view even when many sorties
    # exist, so who is moving now stays visible — and the hero's own march
    # first within the in-flight group: the headroom trim keeps only the
    # first four rows, and a hero sortie that sorts late by step id was
    # trimmed away exactly when its launch needed confirming (ch12
    # production: hero hub move unobservable behind older sorties).
    rows.sort(key=lambda row: (row[1]['status'] not in
                               ('overdue', 'en_route', 'launched_unconfirmed'),
                               row[1]['general'] != 'どうし',
                               row[0]))
    def launched_order_row(value):
        # docich#7257 evidence: the in-flight sortie rows are transient — five
        # consecutive production diagnostics missed them while battles and
        # menus owned the screen. The launch ledger persists after the march
        # resolves, so its fixed-enum purpose proves whether the v2082
        # recording works without catching a march mid-flight.
        purpose = text(value.get('purpose'), 16)
        return {'purpose': purpose if purpose in HANJUKU_SORTIE_PURPOSES else None,
                'target': text(value.get('target'), 32),
                'source': text(value.get('source'), 32),
                'general': general_name(value.get('general'))}
    launched_rows = [(text(step, 32) or '?', launched_order_row(value))
                     for step, value in launched_orders.items() if isinstance(value, dict)]
    overdue = [step for step, row in rows if row['status'] == 'overdue']
    exhausted = [step for step, row in rows
                 if row['status'] == 'overdue'
                 and (row['relaunch'] or 0) >= HANJUKU_MARCH_RELAUNCH_LIMIT]
    active = text(_plan_region(mem).get('active'), 32)
    # The hero hub move / escort steps of the stored plan lead the bounded
    # orders view for the same reason: with dozens of accumulated execution
    # statuses, insertion order alone pushed the current hero steps past
    # both the 20-row builder cap and the 4-row headroom trim.
    _hero_steps = {
        order.get('step')
        for order in ((_plan_region(mem).get('chart_plan') or {}).get('orders') or ())
        if isinstance(order, dict)
        and (order.get('hero_hub_move') is True
             or order.get('hero_escort_move') is True)}
    _order_items = ([item for item in orders.items() if item[0] in _hero_steps]
                    + [item for item in orders.items() if item[0] not in _hero_steps])
    if active:
        march_state = 'active'
    elif not rows and not orders:
        march_state = 'idle'
    elif [step for step in overdue if orders.get(step) == 'launched']:
        # Launched with nothing measurable arriving: distinguish a retry
        # still inside its budget from one parked at the relaunch limit.
        march_state = 'parked' if exhausted else 'overdue'
    else:
        march_state = 'idle'
    won_sites = sorted({value.get('site') for value in victories.values()
                        if isinstance(value, dict)
                        and value.get('site') in HANJUKU_SEASON_SITES})
    return {
        'chapter': mem.get('chapter') if type(mem.get('chapter')) is int else None,
        'bot_version': text(state.get('bot_version') or mem.get('bot_version'), 64),
        'screen_kind': text(state.get('screen_kind'), 32),
        'phase': text(state.get('phase'), 32),
        'step': state.get('step') if type(state.get('step')) is int else None,
        'no_input_streak': (state.get('no_input_streak')
                            if type(state.get('no_input_streak')) is int else None),
        'variant': text(mem.get('variant'), 32),
        'active': text(_plan_region(mem).get('active'), 32),
        'tick': tick if type(tick) is int and tick >= 0 else None,
        'month': text(mem.get('month'), 16),
        'orders': {text(step, 32) or '?': text(status, 32) or '?'
                   for step, status in _order_items[:20]
                   if isinstance(step, str) and isinstance(status, str)},
        'captured_count': (len(mem['captured']) if isinstance(mem.get('captured'), list)
                           and len(mem['captured']) <= 64 else None),
        'castle_loss_count': (len(lost) if isinstance(lost, list) and len(lost) <= 64 else None),
        'home_taken': mem.get('home_lost') is True,
        'boss_defeated': count(mem.get('boss_defeated'), 12),
        'retries': {text(step, 32) or '?': count(value, 1000)
                    for step, value in list(retries.items())[:20] if isinstance(step, str)},
        'garrison': {text(castle, 32) or '?': len(present) if isinstance(present, list) else None
                     for castle, present in list(garrison.items())[:12] if isinstance(castle, str)},
        'unknown_generals': (len(unknown) if unknown is not None and len(unknown) <= 64 else None),
        'sorties': dict(rows[:12]),
        # Non-transient launch ledger: newest entries last, kept bounded.
        'launched_orders': dict(launched_rows[-8:]),
        # Direct march-stall evidence: whether a launched sortie is overdue,
        # how long it has gone unmeasured and whether its bounded relaunch
        # budget is exhausted. Only fixed status tokens, castle labels and
        # counts leave this reader.
        'march': {'state': march_state,
                  'overdue': overdue[:12],
                  'exhausted': exhausted[:12],
                  'oldest_age_ticks': max((row['age_ticks'] for _, row in rows
                                            if row['status'] == 'overdue'
                                            and row['age_ticks'] is not None), default=None)},
        'boss_victories': {'count': len(victories), 'sites': won_sites[:8]},
        'boss_cell': _compact_boss_cell(mem.get('boss_cell'), mem.get('tick')),
        'boss_probes': _compact_boss_probes(mem.get('boss_step_probe')),
        'post_month': _compact_post_month(owned_value(mem, 'post_month_status_last')),
        'cursor': ([item for item in cursor[:2] if type(item) is int]
                   if isinstance(cursor, (list, tuple)) and len(cursor) == 2 else None),
        'uncertain': mem.get('uncertain') is True,
        'nav_search': mem.get('nav_search') is True,
        'y_jump': ({'mode': text((mem.get('y_jump') or {}).get('mode'), 16),
                    'goal': text((mem.get('y_jump') or {}).get('goal'), 32)}
                   if isinstance(mem.get('y_jump'), dict) else None),
        'approx_map': mem.get('approx_map') is True,
        'approx_fallback': mem.get('approx_fallback') is True,
        'approx_localize_miss': (mem.get('approx_localize_miss')
                                 if type(mem.get('approx_localize_miss')) is int else None),
        'map_discovery': ({'candidate': text(discovery.get('candidate'), 32),
                           'attempts': discovery.get('attempts')
                           if type(discovery.get('attempts')) is int else None}
                          if discovery else None),
        'map_registration_castles': (len(registration.get('castles'))
                                     if isinstance(registration.get('castles'), dict) else None),
        'chart_adjust': ({'interim_wanted': chart_adjust.get('interim_wanted') is True,
                          'has_plan': isinstance(_plan_region(mem).get('chart_plan'), dict)}
                         if chart_adjust else None),
        # A visible tent nobody acts on had no projection at all. Project the
        # flow's own bounded recall state beside it so the reason (no
        # detection, an armed retry window, a queue budget or a stuck recall)
        # is readable without the private decision log.
        'recall': _compact_hanjuku_recall(mem),
        'hero_hub_move': _compact_hanjuku_hero_hub_move(mem),
        'hero_plan': _compact_hanjuku_hero_plan(mem),
        # General-selection / roster-jump loop evidence. These live inside
        # ``policy`` because the soft stub and the hard-ceiling skeleton keep
        # policy whole while ``corners.retro_corner.decision_plans`` is the
        # first thing dropped. Only fixed tokens, slot indexes and bounded
        # counters leave here; keys (castle names), steps, general names and
        # failure text never do.
        'selection_loop': _compact_hanjuku_selection_loop(mem),
        'general_jump': _compact_hanjuku_general_jump(mem),
        'orders_duplicates': _compact_hanjuku_orders_duplicates(orders),
        'plan_repeats': _compact_hanjuku_plan_repeats(plan_repeats),
        # A long battle looks like a frozen month/capture count. Project the
        # bounded HP evidence so diagnostics can say whether it is progressing.
        'battle': ({'enemy': text(battle.get('enemy'), 32),
                    'ally': text(battle.get('ally'), 32),
                    'start_enemy_hp': (battle.get('start_enemy_hp')
                                       if type(battle.get('start_enemy_hp')) is int else None),
                    'start_ally_hp': (battle.get('start_ally_hp')
                                      if type(battle.get('start_ally_hp')) is int else None),
                    'egg_battle': battle.get('egg_battle') is True}
                   if battle else None),
        'monster_panel': ({'ally': text(monster.get('ally'), 32),
                           'ally_hp': (monster.get('ally_hp')
                                       if type(monster.get('ally_hp')) is int else None),
                           'enemy': text(monster.get('enemy'), 32),
                           'enemy_hp': (monster.get('enemy_hp')
                                        if type(monster.get('enemy_hp')) is int else None)}
                          if monster else None),
    }


HANJUKU_CHART_WORKER_STATUSES = frozenset(
    {'saved', 'invalid_output', 'generate_failed', 'worker_error', 'superseded'})
# Same allowlist as the worker's own _DETAIL contract: fixed classifications
# only (validator constant strings, ``rc-N:kind`` dispatcher kinds), never
# provider or model text.
_HANJUKU_WORKER_DETAIL = re.compile(r'[A-Za-z0-9 _/:.\-]{1,80}\Z')
HANJUKU_CHART_HISTORY_EVENTS = frozenset(
    {'adjust_worker', 'adjust_requested', 'adjusted_chart_saved',
     'adjusted_orders_dropped'})


def _project_hanjuku_chart_worker(runtime, now):
    """Bounded view of the LLM chart-adjust worker for the active runtime.

    g1075 recorded ``invalid_output`` 13 times in a row with no readable
    reason and re-claimed a rate-limited request in 5 ms (#2936): the
    runtime files held all of it but diagnostics projected none. Keep only
    the claim counters, the last fixed status/detail classification, and a
    few recent history rows (event/status/detail/age) -- request ids,
    digests, prompts and payloads never leave the runtime.
    """
    out = {'present': False, 'readable': False}
    runtime = Path(runtime)
    try:
        data, _modified = _read_hanjuku_record(runtime / 'hanjuku_chart_worker.json')
    except FileNotFoundError:
        return out
    except (OSError, ValueError):
        out['present'] = True
        return out
    out['present'] = True
    out['readable'] = True

    def _enum(value):
        return value if value in HANJUKU_CHART_WORKER_STATUSES else None

    def _detail(value):
        return (value if isinstance(value, str)
                and _HANJUKU_WORKER_DETAIL.fullmatch(value) else None)

    def _count(value):
        return value if type(value) is int and 0 <= value <= 100000 else None

    def _age(value):
        return (int(now - value) if type(value) in (int, float)
                and math.isfinite(value) and 0 <= now - value <= 30 * 86400
                else None)

    cooldown_until = data.get('cooldown_until')
    out.update(
        attempts=_count(data.get('attempts')),
        rate_limited=_count(data.get('rate_limited')),
        last_status=_enum(data.get('last_status')),
        last_detail=_detail(data.get('last_detail')),
        last_age_sec=_age(data.get('last_at')),
        claim_age_sec=_age(data.get('at')),
        cooldown_remaining_sec=(
            int(cooldown_until - now)
            if type(cooldown_until) in (int, float)
            and math.isfinite(cooldown_until)
            and 0 < cooldown_until - now <= 86400 else None),
        recent=[],
    )

    try:
        fd = _open_hanjuku_scene_source(runtime / 'hanjuku_chart_history.jsonl')
    except OSError:
        return out
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return out
        offset = max(0, info.st_size - 64 * 1024)
        os.lseek(fd, offset, os.SEEK_SET)
        raw = os.read(fd, 64 * 1024 + 1)[:64 * 1024]
        if offset:
            newline = raw.find(b"\n")
            raw = raw[newline + 1:] if newline >= 0 else b""
        lines = raw.decode("utf-8", errors="replace").splitlines()[-128:]
    finally:
        os.close(fd)
    recent = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (not isinstance(row, dict)
                or row.get('event') not in HANJUKU_CHART_HISTORY_EVENTS):
            continue
        age = _age(row.get('at'))
        if age is None:
            continue
        entry = {'event': row['event'], 'age_sec': age,
                 'status': _enum(row.get('status')),
                 'detail': _detail(row.get('detail'))}
        for key in ('elapsed_s', 'cooldown_s'):
            value = row.get(key)
            if (type(value) in (int, float) and math.isfinite(value)
                    and 0 <= value <= 86400):
                entry[key] = round(value, 3)
        recent.append(entry)
    out['recent'] = recent[-4:]
    return out


def _collect_hanjuku_tactical(state_dir, now, *, decision_plans=None):
    """Fresh fixed castle, card-prediction and monthly-refill records.

    These are the bot's recorded beliefs, not independently verified ownership
    or roster/payment. Castle labels remain chapter-1 only; refill gates do not
    imply an input was received. An absent garrison remains unknown, not empty.
    """
    out = {'status': 'unavailable', 'basis': 'bot_record', 'age_sec': None}
    try:
        if type(now) not in (int, float) or not math.isfinite(now):
            return out
        root = Path(state_dir)
        canonical, _ = _read_hanjuku_record(root / 'game_switch.json')
        active = canonical.get('active')
        if (canonical.get('phase') != 'ready' or not isinstance(active, dict)
                or active.get('game') != 'hanjuku-hero'
                or type(active.get('generation')) is not int
                or not isinstance(active.get('lease_id'), str) or not active['lease_id']
                or not isinstance(active.get('runtime_id'), str)
                or not re.fullmatch(r'g[0-9]+-[a-f0-9]{8}', active['runtime_id'])):
            return {**out, 'reason': 'record_not_ready'}
        runtime = root / 'runtimes' / active['runtime_id']
        out['chart_worker'] = _project_hanjuku_chart_worker(runtime, now)
        bot, modified = _read_hanjuku_record(runtime / 'hanjuku_bot.json')
        run, _ = _read_hanjuku_record(runtime / 'hanjuku_run.json')
        trace = bot.get('decision_trace')
        if not isinstance(trace, dict):
            return {**out, 'reason': 'record_unbound'}
        if any(trace.get(k) != active.get(k) or run.get(k) != active.get(k)
               for k in HANJUKU_TACTICAL_KEYS):
            return {**out, 'reason': 'identity_mismatch'}
        if run.get('terminal_reason') or run.get('terminal_candidate'):
            return {**out, 'reason': 'terminal'}
        age = now - modified
        if not 0 <= age <= 30:
            # Keep a bounded age: live status must tell "the bot stopped
            # writing" from "the record is unreadable" without the detail.
            # The last written chapter/month/phase stay available, explicitly
            # under ``status: stale``: during a stalled game (g1163
            # 2026-11-14, bot silent >1 h) the operator needs the last known
            # position to decide the recovery, and the live status prints the
            # stale label beside it.
            stale = {**out, 'status': 'stale', 'reason': 'record_stale',
                     'age_sec': min(int(age), 3600)}
            last = bot.get('policy')
            if (isinstance(last, dict) and type(last.get('chapter')) is int
                    and 1 <= last['chapter'] <= 12):
                stale['chapter'] = last['chapter']
                stale['policy'] = _compact_hanjuku_policy(
                    last, bot, plan_repeats=decision_plans)
            return stale
        mem = bot.get('policy')
        if (not isinstance(mem, dict) or type(mem.get('chapter')) is not int
                or not 1 <= mem['chapter'] <= 12):
            return {**out, 'status': 'unsupported_chapter', 'reason': 'unsupported_policy'}
        assessment = _project_hanjuku_card_assessment(mem.get('last_card_assessment'), mem.get('tick'))
        refill = _project_hanjuku_refill(mem, active)
        house_deferral = _project_hanjuku_house_deferral(mem, active)
        egg_scan = _hanjuku_egg_outcome_counts(
            runtime, active, now, include_battle_observability=True)
        battle_observability = egg_scan.pop(
            'battle_observability', _empty_hanjuku_battle_observability())
        egg_outcomes = egg_scan
        if mem['chapter'] != 1:
            again, _ = _read_hanjuku_record(root / 'game_switch.json')
            if again.get('phase') != 'ready' or again.get('active') != active:
                return {**out, 'status': 'identity_changed'}
            rows = _hanjuku_decision_rows(runtime, active, now)
            return {**out, 'status': 'unsupported_chapter', 'chapter': mem['chapter'],
                    'age_sec': int(age), 'policy': {**_compact_hanjuku_policy(
                                   mem, bot, plan_repeats=decision_plans),
                               'recent_decisions': rows[-8:],
                               'sortie_launch': _hanjuku_sortie_launch(rows),
                               'camp': _hanjuku_camp_tail(rows)},
                    'last_card_assessment': assessment, 'refill': refill,
                    'last_house_deferral': house_deferral, 'egg_outcomes': egg_outcomes,
                    'battle_observability': battle_observability}
        captured = mem.get('captured', [])
        world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
        garrison = mem.get('garrison', world.get('garrison', {}))
        sorties = mem.get('sorties', world.get('sorties', {}))
        tick = mem.get('tick')
        unknown = mem.get('general_location_unknown', world.get('general_location_unknown', []))
        if (not isinstance(captured, list) or not isinstance(garrison, dict)
                or not isinstance(sorties, dict) or not isinstance(unknown, list)
                or type(tick) is not int or tick < 0):
            return out
        busy = {g for g in unknown if isinstance(g, str)}
        reserved = set()
        for entry in sorties.values():
            if (not isinstance(entry, dict)
                    or entry.get('status') not in ('en_route', 'launched_unconfirmed')
                    or type(entry.get('tick')) is not int or not 0 <= tick-entry['tick'] < 400):
                continue
            if isinstance(entry.get('general'), str):
                busy.add(entry['general'])
            if entry.get('target') in HANJUKU_TACTICAL_CASTLES:
                reserved.add(entry['target'])
        rows = []
        for castle in HANJUKU_TACTICAL_CASTLES[:-1]:
            names = garrison.get(castle)
            known = isinstance(names, list) and len(names) <= 64 and all(isinstance(g, str) for g in names)
            idle = len(set(names) - busy) if known else None
            rows.append({'castle': castle, 'captured_record': castle in captured,
                         'garrison_known': known, 'idle_generals_record': idle,
                         'target_reserved_record': castle in reserved})
        again, _ = _read_hanjuku_record(root / 'game_switch.json')
        if again.get('phase') != 'ready' or again.get('active') != active:
            return {**out, 'status': 'identity_changed'}
        dec_rows = _hanjuku_decision_rows(runtime, active, now)
        out.update(status='ok', age_sec=int(age), chapter=1,
                   policy={**_compact_hanjuku_policy(
                       mem, bot, plan_repeats=decision_plans),
                           'recent_decisions': dec_rows[-8:],
                           'sortie_launch': _hanjuku_sortie_launch(dec_rows),
                           'camp': _hanjuku_camp_tail(dec_rows)},
                   remaining_castles=[c for c in HANJUKU_TACTICAL_CASTLES[1:-1] if c not in captured],
                   castles=rows, home_lost_record=mem.get('home_lost') is True,
                   last_card_assessment=assessment, refill=refill,
                   last_house_deferral=house_deferral, egg_outcomes=egg_outcomes,
                   battle_observability=battle_observability)
        return out
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return out



class _NethackEvidenceError(ValueError):
    """Only fixed codes leave this read-only evidence reader."""


class _NethackEvidenceReader:
    """Pin every path component; never create a directory, lock or state file."""
    FILE_BYTES = 65536
    RUNTIME_LIMIT = 4096

    def __init__(self, root):
        self.root = Path(root).absolute()
        self.records = {}
        self.runtime_listing = None

    def directory(self, parts=()):
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in (*self.root.parts[1:], *parts):
                if part in {'.', '..'} or '/' in part:
                    raise _NethackEvidenceError('unsafe_path')
                following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=fd)
                os.close(fd)
                fd = following
            return fd
        except BaseException:
            os.close(fd)
            raise

    @staticmethod
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise _NethackEvidenceError('invalid_record')
            result[key] = value
        return result

    def read(self, parts):
        parts = tuple(parts)
        try:
            directory = self.directory(parts[:-1])
            try:
                fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
            finally:
                os.close(directory)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size > self.FILE_BYTES:
                    raise _NethackEvidenceError('invalid_record')
                raw = stream.read(self.FILE_BYTES + 1)
                after = os.fstat(stream.fileno())
                if ((before.st_ino, before.st_size, before.st_mtime_ns) !=
                        (after.st_ino, after.st_size, after.st_mtime_ns)):
                    raise _NethackEvidenceError('evidence_changed')
                if len(raw) > self.FILE_BYTES:
                    raise _NethackEvidenceError('invalid_record')
            value = json.loads(raw, object_pairs_hook=self.unique_object,
                               parse_constant=lambda _: (_ for _ in ()).throw(
                                   _NethackEvidenceError('invalid_record')))
            if not isinstance(value, dict):
                raise _NethackEvidenceError('invalid_record')
        except FileNotFoundError:
            value, raw = None, None
        if parts in self.records and self.records[parts] != raw:
            raise _NethackEvidenceError('evidence_changed')
        self.records[parts] = raw
        return value

    def restored_runtime(self, generation):
        if type(generation) is not int or not 0 < generation < 10**9:
            raise _NethackEvidenceError('invalid_identity')
        directory = self.directory(('runtimes',))
        try:
            with os.scandir(directory) as entries:
                names = []
                for index, entry in enumerate(entries):
                    if index >= self.RUNTIME_LIMIT:
                        raise _NethackEvidenceError('scan_limit')
                    names.append(entry.name)
        finally:
            os.close(directory)
        names = sorted(names)
        if self.runtime_listing is not None and names != self.runtime_listing:
            raise _NethackEvidenceError('evidence_changed')
        self.runtime_listing = names
        matches = [name for name in names if name.startswith(f'g{generation}-')]
        if len(matches) != 1:
            raise _NethackEvidenceError('runtime_ambiguous')
        return _nethack_evidence_runtime(matches[0])

    def recheck(self):
        for parts in tuple(self.records):
            self.read(parts)
        if self.runtime_listing is not None:
            # Reuse one known generation only to verify the whole listing.
            name = next((n for n in self.runtime_listing
                         if re.fullmatch(r'g[1-9][0-9]{0,8}-[a-f0-9]{6,32}', n)), None)
            if name is None:
                raise _NethackEvidenceError('invalid_identity')
            self.restored_runtime(int(name.split('-')[0][1:]))


# Admission observations are deliberately separate from recovery authority.
# Keep this mapping fixed: never turn a state-provided corner/path into a read.
PROGRAM_ADMISSION_OWNERS = {
    **{name: 'retro_corner' for name in (
        'ninvaders', 'nsnake', 'bastet', 'moon-buggy', 'pacman4console', 'robots',
        'gnurobots', 'twenty48', 'minesweeper', 'sokoban', 'connect4',
        'astroterm', 'chess-tui', 'pokete', 'wumpus', 'awkaster', 'astra',
        'hanjuku-hero', 'text-game')},
    'nethack': 'nethack_corner', 'paper': 'paper_corner', 'meriken': 'soren91_corner',
    'tsuitate': 'tsuitate_corner', 'weather': 'weather_corner',
    'yosou-oh': 'yoso_corner', 'doushi-card': 'doushi_corner',
    'mystery': 'mystery_corner',
    'communist-law-simulator': 'lawsim_corner',
    'geography-world': 'new_corner',
    'international-politics': 'new_corner',
    'engineering': 'new_corner',
    'english': 'new_corner',
    'physics': 'new_corner',
    'architecture': 'new_corner',
    'electronics': 'new_corner',
    'information_engineering': 'new_corner',
    'mega-infrastructure': 'new_corner',
    'world-history': 'new_corner',
    'research-paper': 'new_corner',
    'ai-civilization-observer': 'new_corner',
}
PROGRAM_ADMISSION_QUEUE_STATUSES = frozenset({
    'waiting', 'waiting_turn', 'waiting_boundary', 'running', 'done', 'error',
    'expired', 'cancelled',
})


PROGRAM_ADMISSION_FAILURE_STAGES = frozenset({
    'none', 'pending', 'owner', 'queue', 'lock', 'registry', 'fifo',
    'prediction', 'audio', 'recheck_owners', 'recheck_runtime', 'recheck_audio',
})
PROGRAM_ADMISSION_FAILURE_CODES = frozenset({
    'none', 'missing', 'unsafe_path', 'non_regular', 'oversize', 'json_invalid',
    'schema_invalid', 'queue_mismatch', 'scan_limit', 'evidence_changed', 'read_error',
})


class _ProgramAdmissionFailure(ValueError):
    """Only a reviewed fixed code, never exception text, reaches diagnostics."""
    def __init__(self, code):
        self.code = code if code in PROGRAM_ADMISSION_FAILURE_CODES else 'schema_invalid'
        super().__init__(self.code)


def _program_admission_failure_code(exc):
    if isinstance(exc, _ProgramAdmissionFailure):
        return exc.code
    if isinstance(exc, OSError):
        return ('unsafe_path' if exc.errno in {errno.ELOOP, errno.ENOTDIR}
                else 'missing' if exc.errno == errno.ENOENT
                else 'non_regular' if exc.errno == errno.EISDIR else 'read_error')
    if isinstance(exc, _NethackEvidenceError):
        # This shared reader/UUID validator uses only fixed internal codes.
        return 'unsafe_path' if exc.args == ('unsafe_path',) else 'schema_invalid'
    return 'schema_invalid'


class _ProgramAdmissionReader(_NethackEvidenceReader):
    """Bounded no-follow reads, including same-byte replacement detection.

    Rechecking is an optimistic observation window, not an atomic snapshot or
    a lease. Missing files and directory listings are rechecked as well.
    """
    SCAN_LIMIT = 128

    def __init__(self, root, *, audio_only=False):
        super().__init__(root)
        self.samples = {}
        self.audio_only = audio_only is True

    @staticmethod
    def fingerprint(info):
        return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns)

    def sample(self, parts, mode='json'):
        parts = tuple(parts)
        try:
            directory = self.directory(parts[:-1])
            try:
                if mode == 'presence':
                    info = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        raise _ProgramAdmissionFailure(
                            'unsafe_path' if stat.S_ISLNK(info.st_mode) else 'non_regular')
                    signature, value = self.fingerprint(info), True
                else:
                    fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=directory)
                    with os.fdopen(fd, 'rb') as stream:
                        before = os.fstat(stream.fileno())
                        if not stat.S_ISREG(before.st_mode):
                            raise _ProgramAdmissionFailure('non_regular')
                        if before.st_size > self.FILE_BYTES:
                            raise _ProgramAdmissionFailure('oversize')
                        raw = stream.read(self.FILE_BYTES + 1)
                        after = os.fstat(stream.fileno())
                    if self.fingerprint(before) != self.fingerprint(after):
                        raise _ProgramAdmissionFailure('evidence_changed')
                    if len(raw) > self.FILE_BYTES:
                        raise _ProgramAdmissionFailure('oversize')
                    signature = (self.fingerprint(after), raw)
                    value = raw
                    if mode == 'json':
                        try:
                            value = json.loads(raw, object_pairs_hook=self.unique_object,
                                               parse_constant=lambda _: (_ for _ in ()).throw(
                                                   _ProgramAdmissionFailure('json_invalid')))
                        except (ValueError, RecursionError) as exc:
                            raise _ProgramAdmissionFailure('json_invalid') from exc
                        if not isinstance(value, dict):
                            raise _ProgramAdmissionFailure('schema_invalid')
            finally:
                os.close(directory)
        except FileNotFoundError:
            signature, value = None, None
        key = (parts, mode)
        if key in self.samples and self.samples[key] != signature:
            raise _ProgramAdmissionFailure('evidence_changed')
        self.samples[key] = signature
        return value

    def listing(self, parts):
        parts = tuple(parts)
        try:
            directory = self.directory(parts)
            try:
                before = self.fingerprint(os.fstat(directory))
                rows = []
                with os.scandir(directory) as entries:
                    for index, entry in enumerate(entries):
                        if index >= self.SCAN_LIMIT:
                            raise _ProgramAdmissionFailure('scan_limit')
                        name = entry.name
                        if self.audio_only and not (
                                name.startswith(AUDIO_ITEM_PREFIX) and
                                name.endswith((AUDIO_QUEUED_SUFFIX, AUDIO_PLAYING_SUFFIX))):
                            # Keep every name in the bounded/rechecked listing,
                            # but never stat, follow or descend into non-audio.
                            rows.append((name, None))
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if not stat.S_ISREG(info.st_mode):
                            raise _ProgramAdmissionFailure(
                                'unsafe_path' if stat.S_ISLNK(info.st_mode) else 'non_regular')
                        rows.append((entry.name, self.fingerprint(info)))
                after = self.fingerprint(os.fstat(directory))
                if before != after:
                    raise _ProgramAdmissionFailure('evidence_changed')
                value = tuple(sorted(rows))
                signature = (after, value)
            finally:
                os.close(directory)
        except FileNotFoundError:
            signature, value = None, None
        key = (parts, 'listing')
        if key in self.samples and self.samples[key] != signature:
            raise _ProgramAdmissionFailure('evidence_changed')
        self.samples[key] = signature
        return value

    def recheck(self):
        for parts, mode in tuple(self.samples):
            if mode == 'listing':
                self.listing(parts)
            else:
                self.sample(parts, mode)


def _program_admission_empty(reason='unavailable', *, stage='none', code='none'):
    return {
        'status': 'unknown', 'reason': reason, 'recovery_authority': False,
        # Method vocabulary alone is not proof that recheck was reached.
        'observation': 'rechecked_non_atomic', 'recheck_completed': False,
        'failure_stage': stage if stage in PROGRAM_ADMISSION_FAILURE_STAGES else 'none',
        'failure_code': code if code in PROGRAM_ADMISSION_FAILURE_CODES else 'schema_invalid',
        'queue_identity_basis': 'fixed_owner_and_selected_at_only',
        'pending_queue_matches': None,
        'owner_created_for_request': None, 'queue_status': 'unknown',
        'program_lock': {'state': 'unknown', 'present': None},
        'registry_owner_free': None, 'fifo_scan_complete': None,
        'earlier_waiter': None,
        'prediction': {'worker_running': None, 'local_active': None,
                       'boundary_after_request': None, 'waiting': None},
        'audio': {'readable': None, 'queued': None, 'playing': None,
                  'quiet': None, 'runtime_source_verified': False,
                  'source_basis': 'collector_env_or_default'},
    }


def _program_admission_owner_free(runtime, owners, expected):
    registry = runtime.sample(('docich_program_active.json',))
    if registry is None:
        return True
    previous = registry.get('owner_state')
    if previous == str(owners.root / (expected + '.json')):
        return True
    allowed = {str(owners.root / (name + '.json')): name
               for name in ROTATION_PENDING_OWNER_FILES}
    if not isinstance(previous, str) or previous not in allowed:
        return None
    name = allowed[previous]
    state = owners.sample((name + '.json',))
    if state is None:
        return True
    status = state.get('status')
    if not isinstance(status, str) or status not in ROTATION_STATUSES:
        return None
    # These views have a canonical restoration exception. Do not reproduce it
    # incompletely or call them occupied/free without its additional evidence.
    # lawsim は例外集合に入れない: 実行側（rotation/admission）は failed の
    # lawsim を「占有中（要回収）」と判定するため、診断だけ unknown にすると
    # 不一致になる（PR #2502 の独立検証で再現）。mystery と同じ扱い。
    if status == 'failed' and name in {'paper_corner', 'paper_corner_manual', 'doushi_corner'}:
        return None
    return status not in {'starting', 'active', 'restoring', 'recovery_required', 'failed'}


def _program_admission_worker(runtime):
    if runtime.sample(('prediction_worker.paused',), 'presence'):
        return False
    raw = runtime.sample(('prediction_worker.pid',), 'raw')
    if raw is None or len(raw) > 256:
        return None
    try:
        pid = next((int(word) for word in raw.decode('utf-8').split()
                    if word.isdigit()), None)
        if pid is None or pid <= 0:
            return None
        os.kill(pid, 0)  # Existence probe only, exactly as corner_boundary.
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError, OverflowError, UnicodeError):
        return None


def _collect_program_admission_evidence(state_dir, soren, now):
    """Observe pre-owner admission gates; never grant recovery or acquire locks.

    A queue has no request UUID, so a match means only fixed-owner/time
    correspondence. No deadline is inferred from selected_at. Manual sibling
    reservations and unfamiliar schemas stay unknown. Runtime fail-open paths
    remain unknown here when their inputs cannot be safely observed.
    """
    result = _program_admission_empty()
    stage = 'pending'
    try:
        owners = _ProgramAdmissionReader(Path(state_dir))
        runtime = _ProgramAdmissionReader(Path(soren) / 'tmp' / 'state')
        ledger = owners.sample(('corner_rotation.json',))
        if not isinstance(ledger, dict) or ledger.get('manual_pending'):
            return _program_admission_empty('pending_unavailable', stage=stage,
                                            code='missing' if ledger is None else 'schema_invalid')
        pending = ledger.get('pending')
        if (not isinstance(pending, dict) or pending.get('phase') != 'dispatched'
                or not isinstance(pending.get('corner'), str)
                or pending['corner'] not in PROGRAM_ADMISSION_OWNERS):
            return _program_admission_empty('pending_unavailable', stage=stage, code='schema_invalid')
        requested = _finite_number(pending.get('selected_at'))
        request = _nethack_evidence_uuid(pending.get('request_id'))
        if requested is None or not 0 <= requested <= now:
            return _program_admission_empty('pending_unavailable', stage=stage, code='schema_invalid')
        expected = PROGRAM_ADMISSION_OWNERS[pending['corner']]
        stage = 'owner'
        owner = owners.sample((expected + '.json',))
        owner_request = owner.get('rotation_request_id') if owner is not None else None
        result['owner_created_for_request'] = (False if owner is None else
            owner_request == request if isinstance(owner_request, str) and re.fullmatch(
                r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
                owner_request) else None)
        stage = 'queue'
        queue = runtime.sample(('docich_program_queue', expected + '.json'))
        if (queue is None or _finite_number(queue.get('requested_at')) != requested
                or queue.get('status') not in PROGRAM_ADMISSION_QUEUE_STATUSES):
            return _program_admission_empty('pending_queue_unverified', stage=stage,
                                            code='missing' if queue is None else 'queue_mismatch')
        result['pending_queue_matches'] = True
        result['queue_status'] = queue['status']
        stage = 'lock'
        result['program_lock']['present'] = bool(runtime.sample(('docich_program.lock',), 'presence'))
        stage = 'registry'
        result['registry_owner_free'] = _program_admission_owner_free(runtime, owners, expected)
        stage = 'fifo'
        rows = runtime.listing(('docich_program_queue',))
        if rows is None:
            raise _ProgramAdmissionFailure('missing')
        earlier = False
        for name, _ in rows:
            if not name.endswith('.json') or name == expected + '.json':
                continue
            entry = runtime.sample(('docich_program_queue', name))
            if entry is None or entry.get('status') not in PROGRAM_ADMISSION_QUEUE_STATUSES:
                raise _ProgramAdmissionFailure('schema_invalid')
            if entry['status'] in {'waiting', 'waiting_turn'}:
                stamp = _finite_number(entry.get('requested_at'))
                if stamp is None or stamp < 0 or stamp > now:
                    raise _ProgramAdmissionFailure('schema_invalid')
                earlier |= stamp < requested  # No age cutoff or lexical tie-break.
        result['fifo_scan_complete'], result['earlier_waiter'] = True, earlier
        stage = 'prediction'
        prediction = runtime.sample(('current_prediction.json',))
        local_status = prediction.get('status') if prediction is not None else None
        local_active = (local_status in {'ACTIVE', 'LOCKED'} if local_status in {
            'ACTIVE', 'LOCKED', 'RESOLVED', 'CANCELED', 'CANCELLED', 'CLOSED', 'NONE', 'IDLE'} else None)
        boundary = runtime.sample(('corner_boundary_prediction.json',))
        stamp = _finite_number(boundary.get('completed_at')) if boundary is not None else None
        fresh = requested <= stamp <= now if stamp is not None else None
        worker = _program_admission_worker(runtime)
        waiting = (False if worker is False or local_active is False else
                   not fresh if worker is True and local_active is True and fresh is not None else None)
        result['prediction'].update(worker_running=worker, local_active=local_active,
                                    boundary_after_request=fresh, waiting=waiting)
        # Reuse the existing resolver, suffixes and count/quiet semantics.
        # Do not invoke the legacy unbounded scan a second time: every scan
        # in this projection is bounded and no-follow. No bodies or .env reads.
        stage = 'audio'
        audio_path = _comment_queue_dir(Path(soren))
        audio_reader = _ProgramAdmissionReader(audio_path, audio_only=True)
        audio_rows = audio_reader.listing(())
        counts = [0, 0]
        for name, _ in audio_rows or ():
            if name.startswith(AUDIO_ITEM_PREFIX):
                counts[0] += name.endswith(AUDIO_QUEUED_SUFFIX)
                counts[1] += name.endswith(AUDIO_PLAYING_SUFFIX)
        # Neither the collector environment nor current .env existence proves
        # the running worker's inherited environment. Do not read either the
        # worker environment or .env; runtime source verification stays false.
        result['audio'].update(readable=True, queued=counts[0], playing=counts[1],
                               quiet=not any(counts))
        stage = 'prediction'
        worker_again = _program_admission_worker(runtime)
        if worker_again != worker:
            raise _ProgramAdmissionFailure('evidence_changed')
        for stage, reader in (('recheck_owners', owners), ('recheck_runtime', runtime),
                              ('recheck_audio', audio_reader)):
            reader.recheck()
        result['recheck_completed'] = True
        result.update(status='observed', reason=(
            'pre_owner' if result['owner_created_for_request'] is False else
            'owner_already_created' if result['owner_created_for_request'] is True else
            'owner_identity_unverified'))
        return result
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
            _NethackEvidenceError) as exc:
        return _program_admission_empty('evidence_unverified', stage=stage,
                                        code=_program_admission_failure_code(exc))


def _nethack_evidence_uuid(value):
    if not isinstance(value, str) or re.fullmatch(
            r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', value) is None:
        raise _NethackEvidenceError('invalid_identity')
    return value


def _nethack_evidence_runtime(value):
    if not isinstance(value, str) or re.fullmatch(r'g[1-9][0-9]{0,8}-[a-f0-9]{6,32}', value) is None:
        raise _NethackEvidenceError('invalid_identity')
    return value


def _nethack_evidence_time(value):
    if not isinstance(value, str):
        raise _NethackEvidenceError('invalid_record')
    parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed.timestamp() < 0:
        raise _NethackEvidenceError('invalid_record')
    return parsed.timestamp()


def _nethack_evidence_player():
    """Read the fixed reviewed game definition, never a boundary-selected path."""
    try:
        import tomllib
        reader = _NethackEvidenceReader(PROD_ROOT)
        directory = reader.directory(('config', 'games'))
        try:
            fd = os.open('nethack.toml', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory)
        finally:
            os.close(directory)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 16384:
                return None
            raw = stream.read(16385)
        if len(raw) > 16384:
            return None
        value = tomllib.loads(raw.decode('utf-8')).get('nethack', {}).get('player_name')
        return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_]{1,31}', value) else None
    except (OSError, ValueError, TypeError, AttributeError, ImportError):
        return None


def _nethack_evidence_receipt(reader, request):
    request = _nethack_evidence_uuid(request)
    receipt = reader.read(('game-switch', 'requests', request + '.json'))
    if receipt is None:
        return None
    result = receipt.get('result')
    generation = receipt.get('generation')
    runtime = _nethack_evidence_runtime(receipt.get('runtime_id'))
    if (type(receipt.get('schema_version')) is not int or receipt['schema_version'] != 1
            or receipt.get('request_id') != request or receipt.get('operation') != 'switch'
            or receipt.get('target') != 'sorengame' or not isinstance(result, dict)
            or receipt.get('status') not in {'succeeded', 'failed', 'rolled_back'}
            or result.get('request_id') != request or result.get('operation') != 'switch'
            or result.get('status') != receipt['status']
            or result.get('from_game') != 'nethack' or result.get('to_game') != 'sorengame'
            or type(generation) is not int or generation != int(runtime.split('-')[0][1:])
            or type(result.get('generation')) is not int or result['generation'] != generation
            or receipt.get('adapter_session') != f'docich-game-g{generation}'
            or receipt.get('game_window') != f'game-g{generation}'
            or receipt.get('agent_window') != f'agent-g{generation}'
            or receipt.get('runtime_dir') != str(reader.root / 'runtimes' / runtime)
            or (result.get('cleanup_pending') is not None
                and type(result['cleanup_pending']) is not bool)
            or _nethack_evidence_time(receipt.get('created_at')) >
               _nethack_evidence_time(receipt.get('updated_at'))):
        raise _NethackEvidenceError('receipt_mismatch')
    return receipt


def _nethack_evidence_boundary(reader, runtime, receipt, player, *, active_started=None):
    boundary = reader.read(('runtimes', runtime, 'nethack_boundary.json'))
    result = dict(present=boundary is not None, identity_matches=None,
                  request_matches=None, player_matches=None, ended=None, time_matches=None)
    if boundary is None:
        return result
    result.update(
        identity_matches=(type(boundary.get('schema_version')) is int
                          and boundary['schema_version'] == 1
                          and boundary.get('game') == 'nethack'
                          and boundary.get('runtime_id') == runtime
                          and type(boundary.get('generation')) is int
                          and boundary['generation'] == int(runtime.split('-')[0][1:])),
        request_matches=boundary.get('request_id') == receipt['request_id'],
        player_matches=bool(player) and boundary.get('player_name') == player,
        ended=boundary.get('outcome') == 'ended',
        time_matches=(_nethack_evidence_time(receipt['created_at']) <=
                      _nethack_evidence_time(boundary.get('recorded_at')) <=
                      (active_started if active_started is not None else
                       _nethack_evidence_time(receipt['updated_at']))),
    )
    return result


def _nethack_evidence_source(receipt, runtime):
    """A present modern source must agree with the selected NetHack boundary."""
    if 'source_runtime' not in receipt['result']:
        return
    source = receipt['result']['source_runtime']
    if (not isinstance(source, dict)
            or set(source) != {'game', 'adapter', 'runtime_id', 'generation', 'lease_id'}
            or source.get('game') != 'nethack' or source.get('adapter') != 'cli'
            or source.get('runtime_id') != runtime
            or type(source.get('generation')) is not int
            or source['generation'] != int(runtime.split('-')[0][1:])
            or source['generation'] >= receipt['generation']):
        raise _NethackEvidenceError('source_mismatch')
    _nethack_evidence_uuid(source.get('lease_id'))


def _nethack_evidence_tmux_absent(generation):
    # Only exact-generation read-only targets. No recovery/teardown helper,
    # input, shell, new-window or signal is invoked.
    from docich.hanjuku_manual_cancel import _ProbeTmux
    probe = _ProbeTmux()
    return (not probe.window_target_exists(f'docich:game-g{generation}', strict=True)
            and not probe.window_target_exists(f'docich:agent-g{generation}', strict=True)
            and not probe.session_target_exists(f'docich-game-g{generation}', strict=True))


def _nethack_evidence_resources(reader, runtime, probe):
    generation = int(runtime.split('-')[0][1:])
    presentation = reader.read(('runtimes', runtime, 'presentation.json'))
    tiles = reader.read(('runtimes', runtime, 'nethack_tiles.json'))
    result = dict(presentation_stopped=None, tiles_identity_matches=None,
                  tiles_cleanup_complete=None, tmux_absent=None,
                  all_resources_released=None, coverage='release_records_and_tmux',
                  unknown_reasons=[])
    if presentation is None:
        result['unknown_reasons'].append('presentation_record_missing')
    if presentation is not None:
        result['presentation_stopped'] = presentation.get('status') == 'stopped'
    if tiles is not None:
        matches = (type(tiles.get('schema_version')) is int and tiles['schema_version'] == 1
                   and tiles.get('runtime_id') == runtime
                   and type(tiles.get('generation')) is int and tiles['generation'] == generation
                   and tiles.get('adapter_session') == f'docich-game-g{generation}'
                   and tiles.get('game_window') == f'game-g{generation}')
        result['tiles_identity_matches'] = matches
        if matches and type(tiles.get('cleanup_complete')) is bool:
            result['tiles_cleanup_complete'] = (tiles['cleanup_complete']
                                               and tiles.get('status') == 'stopped')
        elif matches:
            result['unknown_reasons'].append('tiles_cleanup_unproven')
    else:
        result['unknown_reasons'].append('tiles_record_missing')
    try:
        absent = probe(generation)
        if type(absent) is bool:
            result['tmux_absent'] = absent
    except Exception:
        pass
    if result['tmux_absent'] is None:
        result['unknown_reasons'].append('tmux_probe_unavailable')
    result['unknown_reasons'] += ['detached_children_unobserved', 'unregistered_workers_unobserved']
    # A stopped presenter / empty tmux cannot prove detached game children or
    # an unregistered improvement worker gone. Preserve unknown; positive
    # contrary evidence, however, can prove incomplete cleanup.
    if any(result[k] is False for k in ('presentation_stopped', 'tiles_identity_matches',
                                       'tiles_cleanup_complete', 'tmux_absent')):
        result['all_resources_released'] = False
    return result


def _nethack_evidence_dispatch_history(owner, ledger, now):
    """Observe the legacy producer checks in the already-read ledger only."""
    unknown = ('invalid', 'invalid')
    history = ledger.get('history')
    if not isinstance(history, list):
        return unknown
    if len(history) > 512:
        return ('scan_limit', 'scan_limit')

    def stamp(value):
        if isinstance(value, str):
            return _nethack_evidence_time(value)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('invalid timestamp')
        return value

    try:
        selected = stamp(ledger['pending']['selected_at'])
        started = stamp(owner['started_at'])
        if not selected <= started <= now or stamp(ledger['last_seen_at']) > now:
            return unknown
        automatic, manual = False, False
        for row in history:
            if not isinstance(row, dict):
                return unknown
            recorded = stamp(row.get('at'))
            if recorded > now:
                return unknown
            if row.get('corner') == 'nethack' and recorded >= selected:
                manual |= row.get('source') == 'manual-reservation'
                automatic |= row.get('source') == 'reservation' and recorded <= started
        return ('matched' if automatic else 'missing', 'present' if manual else 'absent')
    except (KeyError, ValueError, TypeError, OverflowError):
        return unknown


def _nethack_evidence_contract_conditions(owner, ledger, original, landed, now):
    """Fixed input observations, never a recovery verdict or a historical error."""
    def category(key, expected):
        if key not in owner:
            return 'absent'
        value = owner[key]
        if value is None:
            return 'null'
        if not isinstance(value, str):
            return 'invalid'
        return expected if value == expected else 'other'

    automatic, manual = _nethack_evidence_dispatch_history(owner, ledger, now)
    result = original['result']
    cleanup = result.get('cleanup_pending')
    return dict(
        previous_game=category('previous_game', 'sorengame'),
        finish_reason=category('finish_reason', 'terminal'),
        pending_source_absent='source' not in ledger['pending'],
        original_source_absent='source_runtime' not in result,
        original_restored_identity_absent='restored_runtime' not in result,
        return_source_absent='source_runtime' not in landed['result'],
        restore_request_distinct=original['request_id'] != ledger['pending']['request_id'],
        original_cleanup_pending=('absent' if 'cleanup_pending' not in result else
                                  'null' if cleanup is None else 'pending' if cleanup else 'clear'),
        automatic_dispatch_history=automatic,
        manual_reservation_since_selection=manual,
    )


def _collect_nethack_rotation_evidence(state_dir, now, *, player=None, probe=None):
    """Observe one automatic failed owner; evidence is never recovery authority.

    No locks/writes or manager constructors. Re-read every input after probes;
    stable bytes are an observation, not an atomic snapshot or a future fence.
    """
    result = dict(schema_version=1, status='unavailable', reason='missing_evidence',
                  recovery_authority=False, snapshot_stable=None,
                  owner_matches=None, owner_terminal=None, legacy_contract_applicable=None,
                  contract_conditions=None,
                  restore_recovery_present=None, cleanup_record_present=None,
                  adopted_return_record_present=None,
                  cleanup_attempt_present=None, chronology_matches=None, terminal_chain_matches=None,
                  manual_clear=None, original_receipt=None, original_boundary=None,
                  return_receipt=None, return_boundary=None, canonical=None,
                  original_resources=None, rollback_resources=None)
    reader = _NethackEvidenceReader(state_dir)
    try:
        ledger = reader.read(('corner_rotation.json',))
        if ledger is None:
            return result
        pending = ledger.get('pending')
        if not isinstance(pending, dict) or pending.get('corner') != 'nethack':
            result.update(status='not_applicable', reason='no_automatic_nethack_pending')
            return result
        slot = _nethack_evidence_uuid(pending.get('request_id'))
        owner = reader.read(('nethack_corner.json',))
        canonical = reader.read(('game_switch.json',))
        manual = reader.read(('nethack_corner_manual.json',))
        if owner is None or canonical is None:
            return result
        result['owner_matches'] = (type(ledger.get('schema_version')) is int
                                   and ledger['schema_version'] == 1
                                   and ledger.get('status') == 'recovery_required'
                                   and pending.get('phase') == 'dispatched'
                                   and owner.get('rotation_request_id') == slot
                                   and type(owner.get('schema_version')) is int
                                   and owner['schema_version'] == 1 and owner.get('game') == 'nethack')
        result['owner_terminal'] = owner.get('status') in {'failed', 'interrupted'}
        result.update(adopted_return_record_present='nethack_adopted_return' in owner,
                      restore_recovery_present='restore_recovery' in owner,
                      cleanup_record_present='restore_cleanup' in owner,
                      cleanup_attempt_present='restore_cleanup_attempt' in owner)
        result['legacy_contract_applicable'] = (owner.get('previous_game', 'sorengame') == 'sorengame'
            and owner.get('finish_reason') == 'terminal'
            and all(k not in owner for k in ('restore_recovery', 'restore_cleanup', 'restore_cleanup_attempt', 'nethack_adopted_return')))
        result['manual_clear'] = (ledger.get('manual_pending') is None
            and (manual is None or (type(manual.get('schema_version')) is int
                                   and manual['schema_version'] == 1
                                   and manual.get('status') in {'idle', 'completed', 'interrupted', 'expired'})))
        if result['owner_matches'] is not True or result['owner_terminal'] is not True:
            raise _NethackEvidenceError('owner_mismatch')
        original = _nethack_evidence_receipt(reader, owner.get('switch_request_id'))
        if original is None:
            raise _NethackEvidenceError('missing_evidence')
        result['original_receipt'] = dict(status=original['status'], request_matches=True,
            cleanup_clear=original['result'].get('cleanup_pending') is False,
            source_identity_present=isinstance(original['result'].get('source_runtime'), dict))
        source = original['result'].get('source_runtime')
        source_runtime = owner.get('rotation_runtime_id')
        if isinstance(source, dict):
            if source_runtime is not None and source.get('runtime_id') != source_runtime:
                raise _NethackEvidenceError('source_mismatch')
            source_runtime = source.get('runtime_id')
        runtime = _nethack_evidence_runtime(source_runtime)
        _nethack_evidence_source(original, runtime)
        result['original_boundary'] = _nethack_evidence_boundary(reader, runtime, original, player)
        last = canonical.get('last_result')
        if not isinstance(last, dict):
            raise _NethackEvidenceError('missing_evidence')
        landed = _nethack_evidence_receipt(reader, last.get('request_id'))
        if landed is None:
            raise _NethackEvidenceError('missing_evidence')
        active = canonical.get('active')
        identity = landed['result'].get('active_runtime')
        identity_fields = ('game', 'runtime_id', 'generation', 'lease_id')
        identity_complete = isinstance(active, dict) and isinstance(identity, dict)
        active_started = None
        if identity_complete:
            _nethack_evidence_runtime(active.get('runtime_id'))
            _nethack_evidence_uuid(active.get('lease_id'))
            active_started = _nethack_evidence_time(active.get('started_at'))
            identity_complete = (active.get('game') == 'sorengame' and active.get('adapter') == 'soren'
                and type(active.get('generation')) is int
                and active['generation'] == int(active['runtime_id'].split('-')[0][1:])
                and active.get('adapter_session') == f"docich-game-g{active['generation']}"
                and active.get('game_window') == f"game-g{active['generation']}"
                and active.get('agent_window') == f"agent-g{active['generation']}"
                and _nethack_evidence_time(landed['created_at']) <= active_started <=
                    _nethack_evidence_time(landed['updated_at']) <=
                    _nethack_evidence_time(canonical.get('updated_at')) <= now)
        result['return_receipt'] = dict(status=landed['status'],
            distinct_request=landed['request_id'] not in {slot, original['request_id']},
            result_matches=(json.dumps(last, sort_keys=True) == json.dumps(landed['result'], sort_keys=True)))
        result['legacy_contract_applicable'] = (result['legacy_contract_applicable']
            and 'source' not in pending
            and all(k not in original['result'] for k in ('source_runtime', 'restored_runtime'))
            and 'source_runtime' not in landed['result'])
        result['canonical'] = dict(
            identity_complete=identity_complete,
            lease_matches=(identity_complete and all(type(active.get(k)) is type(identity.get(k))
                                                   and active.get(k) == identity.get(k) for k in identity_fields)
                           and active['runtime_id'] == landed['runtime_id']
                           and active['generation'] == landed['generation']),
            record_clear=(type(canonical.get('schema_version')) is int and canonical['schema_version'] == 2
                   and canonical.get('phase') == 'ready'
                   and all(k in canonical and canonical[k] is None
                           for k in ('request_id', 'operation', 'candidate', 'previous', 'deadline_at'))
                   and canonical.get('retiring') == []
                   and type(canonical.get('revision')) is int and canonical['revision'] >= 0
                   and _nethack_evidence_time(canonical.get('updated_at')) <= now
                   and landed['result'].get('cleanup_pending') in (None, False)),
        )
        restored = reader.restored_runtime(original['result'].get('restored_generation'))
        _nethack_evidence_source(landed, restored)
        result['return_boundary'] = _nethack_evidence_boundary(
            reader, restored, landed, player, active_started=active_started)
        result['chronology_matches'] = (
            _nethack_evidence_time(owner.get('started_at')) <=
            _nethack_evidence_time(owner.get('completed_at')) <=
            _nethack_evidence_time(original['created_at']) <=
            _nethack_evidence_time(original['updated_at']) <=
            _nethack_evidence_time(landed['created_at']) <=
            _nethack_evidence_time(landed['updated_at']) <= now
            and int(runtime.split('-')[0][1:]) < original['generation']
                < original['result']['restored_generation'] < landed['generation'])
        result['contract_conditions'] = _nethack_evidence_contract_conditions(
            owner, ledger, original, landed, now)
        probe = probe or _nethack_evidence_tmux_absent
        result['original_resources'] = _nethack_evidence_resources(reader, runtime, probe)
        result['rollback_resources'] = _nethack_evidence_resources(reader, restored, probe)
        checks = [result['owner_matches'], result['owner_terminal'], result['manual_clear'],
                  result['chronology_matches'], original['status'] == 'rolled_back',
                  landed['status'] == 'succeeded', result['return_receipt']['distinct_request'],
                  result['return_receipt']['result_matches'], result['canonical']['record_clear'],
                  result['canonical']['identity_complete'], result['canonical']['lease_matches']]
        checks += [v for b in (result['original_boundary'], result['return_boundary'])
                   for v in b.values()]
        result['terminal_chain_matches'] = (False if False in checks else
                                            None if None in checks else True)
        reader.recheck()
        result.update(status='observed',
                      reason=('resource_coverage_incomplete' if result['terminal_chain_matches'] is True
                              else 'terminal_chain_unproven'), snapshot_stable=True)
    except _NethackEvidenceError as exc:
        # Any failed read/recheck can straddle a changed record. Never retain
        # affirmative fields from an incomplete or unverified observation.
        for key in tuple(result):
            if key not in {'schema_version', 'recovery_authority', 'status', 'reason'}:
                result[key] = None
        result.update(status='unavailable', reason=str(exc), snapshot_stable=False)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        for key in tuple(result):
            if key not in {'schema_version', 'recovery_authority', 'status', 'reason'}:
                result[key] = None
        result.update(status='unavailable', reason='unreadable_or_invalid_evidence',
                      snapshot_stable=False)
    return result


def _collect_nethack_boundary(state_dir, now):
    """Bounded, sanitized view of the active NetHack boundary diag (#1015).

    Reads only ``<state_dir>/runtimes/<runtime_id>/nethack_boundary_diag.json``
    for the *active* runtime, and projects fixed enums/booleans only: why a
    cancel was refused must be answerable without ever exposing pane text,
    paths, keys or argv.
    """
    result = {
        "present": False,
        "readable": False,
        "active_runtime": False,
        "stale_runtime": False,
        "operation": None,
        "reason": None,
        "prompt_class": None,
        "process_target_present": None,
        "process_alive": None,
        "save_signature_changed": None,
        "boundary_outcome": None,
        "orphan_processes_present": None,
        "generation": None,
        "age_sec": None,
    }
    try:
        data = json.loads((Path(state_dir) / "game_switch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if not isinstance(data, dict):
        return result
    active = data.get("active")
    if not isinstance(active, dict):
        return result
    runtime_id = active.get("runtime_id")
    if not isinstance(runtime_id, str) or not _RUNTIME_ID_RE.fullmatch(runtime_id):
        return result
    result["active_runtime"] = True
    generation = active.get("generation")
    if type(generation) is int:
        result["generation"] = generation
    present, readable, diag = _load_state_file(
        Path(state_dir) / "runtimes" / runtime_id / "nethack_boundary_diag.json"
    )
    result["present"] = present
    result["readable"] = readable
    if not readable or not isinstance(diag, dict):
        return result
    operation = diag.get("operation")
    if operation in ("cancel", "wait"):
        result["operation"] = operation
    reason = diag.get("reason")
    if isinstance(reason, str) and reason in _BOUNDARY_DIAG_REASONS:
        result["reason"] = reason
    prompt_class = diag.get("prompt_class")
    if isinstance(prompt_class, str) and prompt_class in _BOUNDARY_DIAG_PROMPT_CLASSES:
        result["prompt_class"] = prompt_class
    boundary_outcome = diag.get("boundary_outcome")
    if isinstance(boundary_outcome, str) and boundary_outcome in _BOUNDARY_DIAG_OUTCOMES:
        result["boundary_outcome"] = boundary_outcome
    for key in ("process_target_present", "process_alive", "save_signature_changed"):
        value = diag.get(key)
        if isinstance(value, bool):
            result[key] = value
    orphan_count = diag.get("orphan_processes_present")
    if type(orphan_count) is int and orphan_count >= 0:
        result["orphan_processes_present"] = orphan_count
    recorded = diag.get("recorded_at")
    if isinstance(recorded, str):
        try:
            recorded_ts = dt.datetime.fromisoformat(recorded.replace("Z", "+00:00")).timestamp()
            if 0 <= recorded_ts <= now + 86400:
                result["age_sec"] = max(0, int(now - recorded_ts))
        except ValueError:
            pass
    diag_generation = diag.get("generation")
    if type(diag_generation) is int and diag_generation == generation:
        result["active_runtime"] = True
    else:
        # A diag left behind by an older generation must never be read as the
        # active runtime's evidence.
        result["active_runtime"] = False
        result["stale_runtime"] = True
    return result


_PRESENTATION_STATUSES = ("starting", "ready", "presentation_failed", "cleanup_failed", "stopped")


def _presentation_record_nofollow(path):
    """Bounded JSON object and mtime from one pinned regular record."""
    directory_fd = record_fd = None
    try:
        path = Path(path)
        parent = path.parent
        directory_fd = _supervisor_directory(parent.anchor or ".")
        components = parent.parts[1:] if parent.anchor else parent.parts
        for component in components:
            previous_fd = directory_fd
            directory_fd = _supervisor_directory(component, dir_fd=previous_fd)
            os.close(previous_fd)
        flags = (os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
                 | getattr(os, "O_CLOEXEC", 0))
        record_fd = os.open(path.name, flags, dir_fd=directory_fd)
        info = os.fstat(record_fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("unsafe presentation record")
        with os.fdopen(record_fd, "rb", closefd=False) as stream:
            raw = stream.read(65536 + 1)
        if len(raw) > 65536:
            raise ValueError("oversized presentation record")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("invalid presentation record")
        return True, True, value, info.st_mtime
    except FileNotFoundError:
        return False, False, None, None
    except (OSError, ValueError, RecursionError):
        return True, False, None, None
    finally:
        if record_fd is not None:
            os.close(record_fd)
        if directory_fd is not None:
            os.close(directory_fd)


def _collect_runtime_presentation(state_dir, now):
    """Bounded view of the *active* runtime's projector state (#2097).

    Reads only ``<state_dir>/runtimes/<runtime_id>/presentation.json`` for the
    runtime that currently owns the slot, and projects fixed enums plus the
    projection geometry and the record's mtime. A shared display restart must be
    observable (``presentation_failed`` -> ``ready``) without ever exposing
    pids, argv, paths or pane text.
    """
    result = {
        "present": False,
        "readable": False,
        "reason": None,
        "active_runtime": False,
        "status": None,
        "display": None,
        "window": None,
        "width": None,
        "height": None,
        "age_sec": None,
    }
    _, readable, data, _ = _presentation_record_nofollow(
        Path(state_dir) / "game_switch.json"
    )
    if not readable:
        result["reason"] = "active_unreadable"
        return result
    active = data.get("active")
    if not isinstance(active, dict):
        result["reason"] = "no_active_runtime"
        return result
    runtime_id = active.get("runtime_id")
    if (not isinstance(runtime_id, str) or runtime_id in (".", "..")
            or not _RUNTIME_ID_RE.fullmatch(runtime_id)):
        result["reason"] = "runtime_id_invalid"
        return result
    result["active_runtime"] = True
    path = Path(state_dir) / "runtimes" / runtime_id / "presentation.json"
    present, readable, state, modified = _presentation_record_nofollow(path)
    result["present"] = present
    result["readable"] = readable
    if not present:
        result["reason"] = "record_absent"
        return result
    if not readable or not isinstance(state, dict):
        result["reason"] = "record_unreadable"
        return result
    status = state.get("status")
    result["reason"] = "status_unknown"
    if isinstance(status, str) and status in _PRESENTATION_STATUSES:
        result["status"] = status
        result["reason"] = "ok"
    display = state.get("display")
    if isinstance(display, str) and re.fullmatch(r":[0-9]{1,3}", display):
        result["display"] = display
    window = state.get("window")
    if isinstance(window, str) and window.isdigit() and len(window) <= 12:
        result["window"] = window
    for key in ("width", "height"):
        value = state.get(key)
        if type(value) is int and 0 < value <= 4096:
            result[key] = value
    if 0 <= modified <= now + 86400:
        result["age_sec"] = max(0, int(now - modified))
    return result


def _collect_nethack_panes(state_dir, now):
    """Bounded read-only view of the committed NetHack runtime's tmux windows.

    A corner that is active but not progressing is otherwise invisible through
    this channel. The NetHack TTY lives in the runtime's birth/process window,
    not the presentation xterm window, so capture every window by name plus the
    resolved process and agent panes. Never sends tmux input.

    ``game_head`` carries the leading rows of the same game pane so the
    message/pager row -- structurally outside the 14-line tail -- is visible
    enough to tell an unanswered ``--More--`` from a zero-action decision loop
    (#2271).
    """
    result = {
        "present": False,
        "phase": None,
        "active_game": None,
        "windows": [],
        "game": [],
        "game_head": [],
        "agent": [],
    }
    try:
        data = json.loads((Path(state_dir) / "game_switch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if not isinstance(data, dict):
        return result
    result["present"] = True
    result["phase"] = _redact_text(str(data.get("phase") or ""), 32)
    active = data.get("active")
    if not isinstance(active, dict):
        return result
    result["active_game"] = _redact_text(str(active.get("game") or ""), 32)
    if active.get("game") != "nethack":
        return result
    session = active.get("adapter_session")
    game_window = active.get("game_window")
    generation = active.get("generation")
    if (
        not isinstance(session, str)
        or not isinstance(game_window, str)
        or type(generation) is not int
    ):
        return result
    agent_window = f"agent-g{generation}"
    names = _list_window_names(session)
    result["windows"] = [name for name in names if _TMUX_TARGET_RE.fullmatch(name)]
    for name in result["windows"][:4]:
        result.setdefault("all", []).append(
            {"name": name, "lines": _capture_tmux_pane(f"{session}:{name}")}
        )
    candidates = [name for name in names if name not in {game_window, agent_window}]
    if len(candidates) == 1:
        result["game"] = _capture_tmux_pane(f"{session}:{candidates[0]}")
        result["game_head"] = _capture_tmux_pane_head(f"{session}:{candidates[0]}")
    result["agent"] = _capture_tmux_pane(f"{session}:{agent_window}")
    return result


# NetHack evidence only: never invoke the game/retrospective/provider or probe locks.
NETHACK_HISTORY_SCAN_LIMIT = 128
NETHACK_HISTORY_FILE_BYTES = 65536
NETHACK_TERMINAL = frozenset({'dead', 'ascended', 'ended', 'ended_unknown'})
# Compact per-run depth/turn digest that survives the record budget (#2666).
# ``records`` is the first part of this projection the 36KiB envelope drops, so
# "did the run ever leave Dlvl 1?" was unanswerable from diagnostics exactly
# when the envelope was full. Five rows stay well under 1 KiB.
NETHACK_RECENT_RUN_LIMIT = 5
# Fixed producer codes from ``docich.nethack_run`` ``_terminal_records_since``;
# duplicated here (see test_nethack_boundary_diag.py precedent) so the
# diagnostics projection can aggregate them without importing game modules.
NETHACK_ANALYSIS_ERRORS = frozenset({
    'xlogfile-missing', 'xlogfile-truncated', 'no-new-player-xlog-record'})
NETHACK_LESSONS = frozenset({'repeated_death', 'survival_signal', 'food_survival',
                            'proposal_drift', 'evidence_gap', 'terminal_evidence',
                            'progress_stall'})


def _nethack_number(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def _nethack_time(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            return None
        epoch = parsed.timestamp()
        return epoch if math.isfinite(epoch) and 0 <= epoch <= 253402300799 else None
    except (ValueError, OverflowError, OSError):
        return None


def _nethack_progress(raw):
    if not isinstance(raw, dict):
        return {'status': 'missing'}
    result = {'status': _rotation_enum(raw.get('status'),
              {'ok', 'empty', 'missing', 'error', 'too_large', 'invalid_run_id'})}
    for key in ('sample_count', 'malformed_lines', 'first_turn', 'last_turn',
                'max_turn', 'max_depth', 'same_frame_sent_pairs', 'max_same_frame_sent_streak',
                'same_frame_hold_pairs', 'max_same_frame_hold_streak'):
        result[key] = _nethack_number(raw.get(key))
    for key in ('first_ts', 'last_ts', 'min_hp_ratio'):
        value = raw.get(key)
        result[key] = value if type(value) in (int, float) and 0 <= value <= 10**12 and math.isfinite(value) else None
    result['truncated'] = raw.get('truncated') if type(raw.get('truncated')) is bool else None
    result['phase_counts'] = {key: _nethack_number(raw.get('phase_counts', {}).get(key))
                             for key in ('sent', 'hold')} if isinstance(raw.get('phase_counts'), dict) else {}
    result['prompt_counts'] = {
        key: _nethack_number(raw.get('prompt_counts', {}).get(key))
        for key in ('none', 'more', 'yes_no', 'direction', 'selection', 'text', 'unknown')
        if _nethack_number(raw.get('prompt_counts', {}).get(key)) is not None
    } if isinstance(raw.get('prompt_counts'), dict) else {}
    return result


def _nethack_record(raw, daily):
    if type(raw.get('schema_version')) is not int or raw['schema_version'] != 1:
        return None
    if daily:
        if _rotation_enum(raw.get('status'), {'review_ready', 'no_new_runs'}) == 'unknown':
            return None
        date = raw.get('date')
        if not isinstance(date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
            return None
        try:
            dt.date.fromisoformat(date)
        except ValueError:
            return None
        if raw.get('policy_effect') != 'none' or raw.get('automatic_promotion') is not False:
            return None
        count = _nethack_number(raw.get('run_count'))
        if count is None or count > 8:
            return None
        candidates = raw.get('candidates')
        if not isinstance(candidates, list) or len(candidates) > 100:
            return None
        categories = {}
        for item in candidates:
            category = _rotation_enum(item.get('category') if isinstance(item, dict) else None, NETHACK_LESSONS)
            categories[category] = categories.get(category, 0) + 1
        result = {'date': date, 'status': raw['status'], 'run_count': count,
                  'candidate_state': _rotation_enum(raw.get('candidate_state'), {'no_change', 'pending_canary_evaluation'}),
                  'candidate_categories': categories, 'policy_effect': 'none', 'automatic_promotion': False}
        timestamp = _nethack_time(raw.get('generated_at'))
    else:
        if _rotation_enum(raw.get('status'), NETHACK_TERMINAL) == 'unknown':
            return None
        # The run producer persists session closure on the root under
        # last_finished_at; ended_at exists only inside individual sessions.
        timestamp = _nethack_time(raw.get('last_finished_at'))
        retrospective = raw.get('retrospective')
        retrospective = retrospective if (
            isinstance(retrospective, dict)
            and type(retrospective.get('schema_version')) is int
            and retrospective['schema_version'] == 1
            and retrospective.get('source') == 'p5a_retrospective'
            and retrospective.get('run_id') == raw.get('run_id')
            and retrospective.get('terminal_status') == raw['status']
        ) else {}
        result = {'terminal_status': raw['status'], 'started_at': _nethack_time(raw.get('started_at')),
                  'expedition': _nethack_number(raw.get('expedition')),
                  'retrospective_present': bool(retrospective),
                  'retrospective_generated_at': _nethack_time(retrospective.get('generated_at')),
                  'same_death_total_count': _nethack_number(retrospective.get('same_death_total_count')),
                  'progress': _nethack_progress(retrospective.get('progress_evidence'))}
        for key in ('score', 'turns', 'max_depth'):
            result[key] = _nethack_number(raw.get(key))
        # ``terminal.analysis_error`` is the run store's own fixed reason code
        # for "game ended but xlog evidence was missing" (#753). Reviewed codes
        # are projected verbatim; any other producer value collapses to the
        # fixed token ``other`` so it is still countable without being exposed.
        # The type guard also keeps unhashable producer values (list/dict)
        # away from the frozenset membership test (#2515 review).
        terminal = raw.get('terminal')
        error = terminal.get('analysis_error') if isinstance(terminal, dict) else None
        if isinstance(error, str) and error in NETHACK_ANALYSIS_ERRORS:
            result['analysis_error'] = error
        else:
            result['analysis_error'] = 'other' if error else None
    if timestamp is None:
        return None
    result['generated_at' if daily else 'ended_at'] = timestamp
    return result


def _nethack_run_digest(record):
    """Fixed-shape per-run depth/turn row for the budget-proof summary.

    ``_nethack_history_budget`` trims ``records`` first, so on a full envelope
    the only surviving depth evidence is this digest inside ``summary``
    (#2666). Values are the same nullable projections ``records`` already
    carries: no run id, death reason, path or free text is added.
    """
    progress = record.get('progress')
    progress = progress if isinstance(progress, dict) else {}
    return {
        'ended_at': record.get('ended_at'),
        'terminal_status': record.get('terminal_status'),
        'max_depth': record.get('max_depth'),
        'turns': record.get('turns'),
        'progress_max_depth': progress.get('max_depth'),
        'progress_last_turn': progress.get('last_turn'),
    }


def _nethack_history(state_dir, daily):
    """Open each directory relative to a pinned fd: no symlink traversal/races."""
    result = {'status': 'unavailable', 'scan_complete': False, 'scanned_entries': 0,
              'invalid_records': 0, 'excluded_active': 0, 'omitted_records': 0, 'records': []}
    # Summary counters cover every valid terminal record seen during the scan,
    # not just the bounded ``records`` projection, so they survive the output
    # budget reductions that trim old records away (#753).
    summary = (None if daily else {
        'terminal_status_counts': {status: 0 for status in sorted(NETHACK_TERMINAL)},
        'score_present_count': 0,
        'analysis_error_counts': {code: 0 for code in sorted(NETHACK_ANALYSIS_ERRORS)}
        | {'other': 0},
        # Survives the record trimming below, so depth progress stays readable
        # from a full envelope (#2666).
        'recent_runs': [],
    })
    directory = Path(state_dir) / 'nethack' / ('daily-improvements' if daily else 'runs')
    fd = None
    try:
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        for component in directory.absolute().parts[1:]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        records = []
        with os.scandir(fd) as entries:
            for entry in entries:
                if result['scanned_entries'] >= NETHACK_HISTORY_SCAN_LIMIT:
                    break
                result['scanned_entries'] += 1
                pattern = r'\d{4}-\d{2}-\d{2}\.json' if daily else r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.json'
                if not re.fullmatch(pattern, entry.name):
                    continue
                try:
                    file_fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                    with os.fdopen(file_fd, 'rb') as handle:
                        info = os.fstat(handle.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_size > NETHACK_HISTORY_FILE_BYTES:
                            raise ValueError('bounded file required')
                        content = handle.read(NETHACK_HISTORY_FILE_BYTES + 1)
                    if len(content) > NETHACK_HISTORY_FILE_BYTES:
                        raise ValueError('bounded file required')
                    raw = json.loads(content)
                    if not isinstance(raw, dict):
                        raise ValueError('object required')
                    if not daily and _rotation_enum(raw.get('status'), {'active', 'starting', 'suspended', 'saved'}) != 'unknown':
                        result['excluded_active'] += 1
                        continue
                    record = _nethack_record(raw, daily)
                    if record is None or (daily and raw['date'] + '.json' != entry.name) or (
                        not daily and raw.get('run_id') != entry.name[:-5]
                    ):
                        raise ValueError('invalid evidence')
                    record['file_mtime'] = info.st_mtime
                    records.append(record)
                    if summary is not None:
                        status = record.get('terminal_status')
                        if status in summary['terminal_status_counts']:
                            summary['terminal_status_counts'][status] += 1
                        if type(record.get('score')) is int:
                            summary['score_present_count'] += 1
                        error = record.get('analysis_error')
                        if error is not None:
                            summary['analysis_error_counts'][error] += 1
                        summary['recent_runs'].append(_nethack_run_digest(record))
                except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
                    # A hostile run file must cost one invalid_records entry,
                    # never the whole read-only diagnostics scan (#2515 review).
                    result['invalid_records'] += 1
            else:
                result['scan_complete'] = True
        key = 'generated_at' if daily else 'ended_at'
        records.sort(key=lambda item: item[key], reverse=True)
        limit = 7 if daily else 8
        result['records'] = records[:limit]
        result['omitted_records'] = max(0, len(records) - limit)
        result['status'] = 'partial' if not result['scan_complete'] or result['invalid_records'] else ('ok' if records else 'empty')
        if summary is not None:
            summary['recent_runs'].sort(key=lambda item: item['ended_at'], reverse=True)
            summary['recent_runs'] = summary['recent_runs'][:NETHACK_RECENT_RUN_LIMIT]
            result['summary'] = summary
    except FileNotFoundError:
        result['status'] = 'missing'
    except OSError:
        pass
    finally:
        if fd is not None:
            os.close(fd)
    return result


def _collect_nethack_history(state_dir, now):
    return {'schema_version': 1, 'collected_at': now, 'scan_limit_per_source': NETHACK_HISTORY_SCAN_LIMIT,
            'file_byte_limit': NETHACK_HISTORY_FILE_BYTES,
            'daily': _nethack_history(state_dir, True), 'completed_runs': _nethack_history(state_dir, False)}


def _nethack_history_budget(payload, *, keep_latest=False):
    """Trim oldest history first, keeping the latest of each source if possible."""
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    history = payload.get("nethack_history")
    if not isinstance(history, dict):
        # A section the hard ceiling already dropped has nothing to trim. Return
        # the envelope unchanged so the drop order stays total instead of
        # raising on the next pass (#2533).
        return text
    while len(text.encode("utf-8")) > MAX_JSON_BYTES:
        sources = [history[name] for name in ("daily", "completed_runs")
                   if isinstance(history.get(name), dict)
                   and len(history[name].get("records") or []) > int(keep_latest)]
        if not sources:
            break  # Existing diagnostics retain their original budget handling.
        # Each source is newest-first. Exhaust older records before removing
        # either source's latest record; never mark an empty/missing source.
        heaviest = max(sources, key=lambda item: len(item["records"]))
        heaviest["records"].pop()
        heaviest["omitted_records"] = heaviest.get("omitted_records", 0) + 1
        heaviest["output_omitted"] = True
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return text


# ---------------------------------------------------------------------------
# NetHack xlogfile writer diagnostics (#753, read-only).
#
# ``src/docich/nethack_run.py`` treats the machine-readable xlogfile as the
# canonical source of terminal facts. NetHack 3.6.x on Linux appends a record
# at game end only when ``link(xlogfile, xlogfile_lock)`` succeeds: the file
# must already exist (ENOENT silently skips the write and never creates it)
# and a leftover lock hard link (EEXIST) silently skips every later write
# after 10 retries. Both failures are invisible to the run store, so this
# projection stats the fixed contract files and derived counters only. It
# never follows symlinks, never writes, never outputs xlog content, player
# names, or death text, and resolves paths only from the reviewed production
# game config.
# ---------------------------------------------------------------------------

NETHACK_XLOG_TAIL_BYTES = 65536
NETHACK_XLOG_DIR_SCAN_LIMIT = 128
NETHACK_XLOG_PROCESS_LIMIT = 4
NETHACK_XLOG_SYSCONF_BYTES = 65536
NETHACK_XLOG_SYSCONF_KEYS = frozenset({'xlogfile', 'logfile', 'dumplogfile'})
NETHACK_XLOG_SYSCONF_PATH = Path('/etc/nethack/sysconf')
NETHACK_XLOG_PACKAGES = frozenset({'nethack-common', 'nethack-console'})
# Fixed launcher / alternate-path candidates from the #753 investigation
# checklist; never discovered from the environment at runtime.
NETHACK_XLOG_LAUNCHERS = (Path('/usr/games/nethack'), Path('/usr/local/bin/nethack'))
NETHACK_XLOG_ALTERNATES = (Path('/var/lib/nethack/xlogfile'),
                           Path('/usr/games/lib/nethackdir/xlogfile'))
NETHACK_XLOG_LAUNCHER_BYTES = 4096
NETHACK_XLOG_LAUNCHER_KEYS = frozenset({'hackdir', 'nethackplayground',
                                        'playground', 'xlogfile'})
NETHACK_XLOG_BINARY_BYTES = 8 * 1024 * 1024
NETHACK_XLOG_SIBLING_LIMIT = 8


def _nethack_xlog_stat(path):
    """Bounded lstat projection of one fixed path; symlinks are never followed.

    Missing paths stay minimal: absence is reported as ``{"exists": false}``
    rather than a full dict of nulls, so the fixed envelope is spent on real
    evidence.
    """
    try:
        info = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return {"exists": False}
    except OSError:
        return {"exists": None}
    result = {
        "exists": True,
        "symlink": stat.S_ISLNK(info.st_mode),
        "regular": stat.S_ISREG(info.st_mode),
        "dir": stat.S_ISDIR(info.st_mode),
        "size": int(info.st_size),
        "mtime": info.st_mtime,
        "mode": stat.S_IMODE(info.st_mode),
        "uid": int(info.st_uid),
        "gid": int(info.st_gid),
        "nlink": int(info.st_nlink),
    }
    return result


def _nethack_xlog_same_inode(path_a, path_b):
    """True/False only when both fixed paths stat; otherwise None (unknown)."""
    try:
        info_a = os.stat(path_a, follow_symlinks=False)
        info_b = os.stat(path_b, follow_symlinks=False)
    except OSError:
        return None
    return (info_a.st_dev, info_a.st_ino) == (info_b.st_dev, info_b.st_ino)


def _nethack_xlog_game_paths():
    """Resolve the reviewed production game paths; never arbitrary input."""
    resolved = {
        "player": "docich",
        "save_dir": Path("/var/games/nethack/save"),
        "xlogfile": Path("/var/games/nethack/xlogfile"),
        "dump_dir": Path("/var/games/nethack/dumps"),
    }
    try:
        import tomllib
        raw = _read_text_capped(
            PROD_ROOT / "config" / "games" / "nethack.toml", 16384)
        table = tomllib.loads(raw or "").get("nethack")
    except (OSError, ValueError, TypeError, ImportError):
        table = None
    source = "defaults"
    if isinstance(table, dict):
        player = table.get("player_name")
        if isinstance(player, str) and re.fullmatch(r"[A-Za-z0-9_]{1,31}", player):
            resolved["player"] = player
            source = "production-config"
        for key in ("save_dir", "xlogfile", "dump_dir"):
            value = table.get(key)
            if (isinstance(value, str) and value.startswith("/")
                    and 0 < len(value) <= 4096 and "\x00" not in value
                    and ".." not in Path(value).parts):
                resolved[key] = Path(value)
                source = "production-config"
    resolved["source"] = source
    return resolved


def _nethack_xlog_save_files(save_dir, player):
    """Count the player's save files through a pinned dirfd; names stay local."""
    result = {"present": False, "scan_complete": False, "scanned_entries": 0,
              "player_saves": 0, "newest_player_save_mtime": None}
    pattern = re.compile(
        rf"\d+{re.escape(player)}(?:\.[A-Za-z0-9]+)?\Z", re.IGNORECASE)
    fd = None
    try:
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        for component in Path(save_dir).absolute().parts[1:]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=fd)
            os.close(fd)
            fd = next_fd
        result["present"] = True
        with os.scandir(fd) as entries:
            for entry in entries:
                if result["scanned_entries"] >= NETHACK_XLOG_DIR_SCAN_LIMIT:
                    break
                result["scanned_entries"] += 1
                if pattern.fullmatch(entry.name) is None:
                    continue
                try:
                    info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                result["player_saves"] += 1
                newest = result["newest_player_save_mtime"]
                if newest is None or info.st_mtime > newest:
                    result["newest_player_save_mtime"] = info.st_mtime
        result["scan_complete"] = result["scanned_entries"] < NETHACK_XLOG_DIR_SCAN_LIMIT
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        pass
    finally:
        if fd is not None:
            os.close(fd)
    return result


def _nethack_xlog_processes():
    """Effective uid/gid of live nethack processes; no argv is ever read."""
    result = {"count": 0, "entries": []}
    try:
        candidates = [name for name in os.listdir('/proc') if name.isdigit()]
    except OSError:
        return result
    for name in candidates[:256]:
        if len(result["entries"]) >= NETHACK_XLOG_PROCESS_LIMIT:
            break
        base = Path('/proc') / name
        try:
            if base.joinpath('comm').read_text(
                    encoding='utf-8', errors='replace').strip() != 'nethack':
                continue
            entry = {"pid": int(name), "euid": None, "egid": None, "start_ticks": None}
            for line in base.joinpath('status').read_text(
                    encoding='utf-8', errors='replace').splitlines():
                if not (line.startswith('Uid:') or line.startswith('Gid:')):
                    continue
                fields = line.split()
                if len(fields) >= 3 and fields[1].isdigit() and fields[2].isdigit():
                    entry['euid' if line.startswith('Uid:') else 'egid'] = int(fields[2])
            stat_text = base.joinpath('stat').read_text(
                encoding='utf-8', errors='replace')
            tail = stat_text[stat_text.rindex(')') + 2:].split()
            if len(tail) > 19 and tail[19].isdigit():
                entry["start_ticks"] = int(tail[19])
            result["entries"].append(entry)
            result["count"] += 1
        except (OSError, ValueError):
            continue
    return result


def _nethack_xlog_packages():
    """dpkg metadata for the two fixed Debian package names; nothing else."""
    result = {"available": False, "entries": []}
    try:
        proc = subprocess.run(
            ["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Status}\n",
             *sorted(NETHACK_XLOG_PACKAGES)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return result
    for line in (proc.stdout or "").splitlines():
        fields = (line.split("\t") + ["", "", ""])[:3]
        package, version, status = fields
        if package not in NETHACK_XLOG_PACKAGES:
            continue
        result["available"] = True
        result["entries"].append({
            "package": package,
            "version": version[:64] if version else None,
            "installed": status == "install ok installed",
        })
    return result


def _nethack_xlog_sysconf():
    """Project only the three allowlisted xlog-related sysconf keys."""
    result = {"present": False, "readable": False, "configured": [], "values": {}}
    try:
        fd = os.open(NETHACK_XLOG_SYSCONF_PATH,
                     os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return result
    except OSError:
        result["present"] = True
        return result
    result["present"] = True
    try:
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > NETHACK_XLOG_SYSCONF_BYTES:
                return result
            raw = stream.read(NETHACK_XLOG_SYSCONF_BYTES + 1)
        if len(raw) > NETHACK_XLOG_SYSCONF_BYTES:
            return result
    except OSError:
        return result
    result["readable"] = True
    for line in raw.decode('utf-8', errors='replace').splitlines():
        text = line.strip()
        if not text or text.startswith('#'):
            continue
        for separator in ('=', ':'):
            if separator in text:
                key, _, value = text.partition(separator)
                break
        else:
            continue
        name = key.strip().casefold()
        if name not in NETHACK_XLOG_SYSCONF_KEYS or name in result["values"]:
            continue
        result["configured"].append(name)
        cleaned = value.strip().strip('"').strip()
        if re.fullmatch(r"[A-Za-z0-9._/%{}-]{1,200}", cleaned or ""):
            result["values"][name] = cleaned
        else:
            result["values"][name] = None
    return result


def _nethack_xlog_parse_line(line):
    """Minimal copy of ``docich.nethack_run.parse_xlog_line`` (import-light)."""
    record = {}
    for fragment in line.rstrip("\r\n").split("\t"):
        if "=" not in fragment:
            continue
        key, _, value = fragment.partition("=")
        if key:
            record[key] = value
    return record


def _nethack_xlog_int(record, key, base=10):
    raw = record.get(key)
    if raw is None or raw == "":
        return None
    try:
        return int(raw, base)
    except ValueError:
        return None


def _nethack_xlog_record_fields(record, player):
    """Allowlisted numeric projection of one parsed xlog record; no text."""
    return {
        "name_matches_player": (record.get("name") == player) if player else None,
        "starttime": _nethack_xlog_int(record, "starttime"),
        "endtime": _nethack_xlog_int(record, "endtime"),
        "points": _nethack_xlog_int(record, "points"),
        "turns": _nethack_xlog_int(record, "turns"),
        "maxlvl": _nethack_xlog_int(record, "maxlvl"),
        "achieve": _nethack_xlog_int(record, "achieve", base=0),
    }


def _nethack_xlog_tail(xlogfile, player):
    """Derived counters from the bounded xlog tail; content never leaves.

    ``record_span`` (oldest record's birth time, newest record's end time,
    complete-line count) is the #753 timeline evidence and stays small enough
    to survive the soft budget reductions. An unreadable xlogfile reports
    only ``{"readable": false}`` so absence never spends envelope bytes.
    """
    result = {"readable": False}
    try:
        fd = os.open(xlogfile, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (FileNotFoundError, OSError):
        return result
    head_trimmed = False
    try:
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return result
            size = int(info.st_size)
            start = max(0, size - NETHACK_XLOG_TAIL_BYTES)
            if start:
                # Peek one byte back: when the window happens to start on a
                # line boundary the first line is complete and must survive
                # (#753 review). Only a real mid-line cut is trimmed below.
                stream.seek(start - 1)
                raw = stream.read(NETHACK_XLOG_TAIL_BYTES + 1)
                head_trimmed = raw[:1] != b'\n'
                raw = raw[1:]
            else:
                raw = stream.read(NETHACK_XLOG_TAIL_BYTES)
    except OSError:
        return result
    result["size"] = size
    result["tail_complete_lines"] = 0
    result["tail_head_truncated"] = bool(start)
    result["record_span"] = None
    result["first_record"] = None
    result["last_record"] = None
    result["readable"] = True
    if head_trimmed:
        # The window may begin mid-line; only bytes after the first newline
        # are complete records (#2515 review). With no newline in the window
        # there is no complete line at all.
        newline = raw.find(b'\n')
        raw = raw[newline + 1:] if newline != -1 else b''
    raw = raw[:raw.rfind(b'\n') + 1]
    lines = [line for line in raw.split(b'\n') if line]
    result["tail_complete_lines"] = len(lines)
    if not lines:
        return result
    first = _nethack_xlog_record_fields(
        _nethack_xlog_parse_line(lines[0].decode('utf-8', errors='replace')), player)
    last = _nethack_xlog_record_fields(
        _nethack_xlog_parse_line(lines[-1].decode('utf-8', errors='replace')), player)
    result["first_record"] = first
    result["last_record"] = last
    result["record_span"] = {
        "first_starttime": first["starttime"],
        "last_endtime": last["endtime"],
        "complete_lines": len(lines),
    }
    return result


def _nethack_xlog_safe_value(text, cap=200):
    """Project a config-derived value only when it is plain path-like text."""
    if not isinstance(text, str) or not text:
        return None
    cleaned = text.strip().strip('"').strip()
    pattern = r"[A-Za-z0-9._/{}%+-]{1," + str(int(cap)) + "}"
    if re.fullmatch(pattern, cleaned or ""):
        return cleaned
    return None


def _nethack_xlog_launcher(path):
    """Stat one fixed launcher and project only allowlisted playground vars."""
    entry = {"stat": _nethack_xlog_stat(path), "target": None, "vars": {}}
    if not entry["stat"]["exists"]:
        return entry
    if entry["stat"]["symlink"]:
        try:
            entry["target"] = _nethack_xlog_safe_value(os.readlink(path))
        except OSError:
            entry["target"] = None
        return entry
    if not entry["stat"]["regular"] or entry["stat"]["size"] > 16384:
        return entry
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            raw = stream.read(NETHACK_XLOG_LAUNCHER_BYTES)
    except OSError:
        return entry
    for line in raw.decode('utf-8', errors='replace').splitlines():
        text = line.strip()
        if text.startswith('export '):
            text = text[len('export '):].strip()
        for separator in ('=', ':'):
            if separator in text:
                key, _, value = text.partition(separator)
                break
        else:
            continue
        name = key.strip().casefold()
        if name not in NETHACK_XLOG_LAUNCHER_KEYS or name in entry["vars"]:
            continue
        entry["vars"][name] = _nethack_xlog_safe_value(value)
    return entry


def _nethack_xlog_siblings(playground):
    """Names/size/mtime of bounded xlogfile* siblings; no other entries."""
    result = {"present": False, "scan_complete": False, "scanned_entries": 0,
              "entries": []}
    fd = None
    try:
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        for component in Path(playground).absolute().parts[1:]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=fd)
            os.close(fd)
            fd = next_fd
        result["present"] = True
        with os.scandir(fd) as entries:
            matched = []
            for entry in entries:
                if result["scanned_entries"] >= NETHACK_XLOG_DIR_SCAN_LIMIT:
                    break
                result["scanned_entries"] += 1
                name = entry.name
                if not name.startswith('xlogfile'):
                    continue
                info = entry.stat(follow_symlinks=False)
                matched.append({
                    "name": _nethack_xlog_safe_value(name, cap=64) or 'xlogfile',
                    "size": int(info.st_size), "mtime": info.st_mtime,
                })
        matched.sort(key=lambda item: item["name"])
        result["entries"] = matched[:NETHACK_XLOG_SIBLING_LIMIT]
        result["scan_complete"] = result["scanned_entries"] < NETHACK_XLOG_DIR_SCAN_LIMIT
    except (FileNotFoundError, NotADirectoryError, OSError):
        pass
    finally:
        if fd is not None:
            os.close(fd)
    return result


def _nethack_xlog_binary_has_xlog_string(path):
    """Scan a fixed binary for the compiled-in ``xlogfile`` name (read-only).

    Reads at most ``NETHACK_XLOG_BINARY_BYTES`` bytes and reports whether the
    scan was complete, so a capped probe is never mistaken for a full
    negative (#2515 review). The needle is also matched across read-chunk
    boundaries by carrying an overlap of ``len(needle) - 1`` bytes.
    """
    needle = b'xlogfile'
    overlap = b''
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (FileNotFoundError, OSError):
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        total = int(info.st_size)
        planned = min(total, NETHACK_XLOG_BINARY_BYTES)
        consumed = 0
        while consumed < planned:
            chunk = os.read(fd, min(256 * 1024, planned - consumed))
            if not chunk:
                # The file shrank under the plan; the scan did not complete.
                break
            consumed += len(chunk)
            data = overlap + chunk
            if needle in data:
                return {"present": True, "complete_scan": True}
            overlap = data[1 - len(needle):]
        # ``complete_scan`` is true only when the whole file was examined;
        # a capped or short probe is never a full negative (#2515 review).
        return {"present": False, "complete_scan": consumed == planned == total}
    except OSError:
        return None
    finally:
        os.close(fd)


def _nethack_xlog_binaries(launcher_targets):
    """Locate the real nethack binaries via dpkg -L and fixed launcher targets."""
    result = {"available": False, "complete_scan": True, "entries": []}
    candidates = []
    try:
        proc = subprocess.run(
            ["dpkg-query", "-L", *sorted(NETHACK_XLOG_PACKAGES)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        proc = None
    if proc is not None:
        for line in (proc.stdout or "").splitlines():
            path = line.strip()
            if path.startswith('/') and path.rpartition('/')[2] == 'nethack':
                candidates.append(("dpkg", path))
    for launcher, target in launcher_targets:
        if target and target.startswith('/'):
            candidates.append((launcher, target))
    seen = set()
    for origin, path in candidates:
        if len(result["entries"]) >= 2:
            result["complete_scan"] = False
            break
        if path in seen:
            continue
        seen.add(path)
        probe = _nethack_xlog_binary_has_xlog_string(path)
        if probe is None:
            continue
        result["available"] = True
        result["entries"].append({
            "origin": origin,
            "xlog_string_present": probe["present"],
            "binary_scan_complete": probe["complete_scan"],
        })
    return result


def _collect_nethack_xlog(now):
    settings = _nethack_xlog_game_paths()
    xlogfile = settings["xlogfile"]
    playground = settings["save_dir"].parent
    xlog_lock = xlogfile.parent / (xlogfile.name + "_lock")
    logfile = playground / "logfile"
    logfile_lock = playground / (logfile.name + "_lock")
    record = playground / "record"
    launchers = {str(path): _nethack_xlog_launcher(path)
                 for path in NETHACK_XLOG_LAUNCHERS}
    launcher_targets = [(origin, entry["target"]) for origin, entry in launchers.items()
                        if entry["target"]]
    paths = {
        "xlogfile": _nethack_xlog_stat(xlogfile),
        "xlogfile_lock": _nethack_xlog_stat(xlog_lock),
        "logfile": _nethack_xlog_stat(logfile),
        "logfile_lock": _nethack_xlog_stat(logfile_lock),
        "record": _nethack_xlog_stat(record),
    }
    paths["xlogfile_lock"]["same_inode_as_xlogfile"] = _nethack_xlog_same_inode(
        xlogfile, xlog_lock)
    paths["logfile_lock"]["same_inode_as_logfile"] = _nethack_xlog_same_inode(
        logfile, logfile_lock)
    nlink = paths["xlogfile"].get("nlink")
    return {
        "schema_version": 1,
        "collected_at": now,
        "config": {"source": settings["source"], "player": settings["player"]},
        "paths": paths,
        "dirs": {
            "playground": _nethack_xlog_stat(playground),
            "save_dir": _nethack_xlog_stat(settings["save_dir"]),
            "dump_dir": _nethack_xlog_stat(settings["dump_dir"]),
        },
        "launchers": launchers,
        "alternates": {str(path): _nethack_xlog_stat(path)
                       for path in NETHACK_XLOG_ALTERNATES},
        "xlog_siblings": _nethack_xlog_siblings(playground),
        "binaries": _nethack_xlog_binaries(launcher_targets),
        "save_dir_entries": _nethack_xlog_save_files(
            settings["save_dir"], settings["player"]),
        "processes": _nethack_xlog_processes(),
        "packages": _nethack_xlog_packages(),
        "sysconf": _nethack_xlog_sysconf(),
        "xlog": _nethack_xlog_tail(xlogfile, settings["player"]),
        "findings": {
            "xlog_lock_present": paths["xlogfile_lock"]["exists"] is True,
            "xlog_lock_shares_inode": paths["xlogfile_lock"]["same_inode_as_xlogfile"],
            "xlog_file_shared_hardlink": (nlink > 1) if nlink is not None else None,
        },
    }


def _nethack_xlog_budget(payload):
    """Yield the xlog projection's optional detail under envelope pressure.

    The stat-level lock/permission evidence and the ``record_span`` timeline
    (oldest birth time / newest end time / line count) are the incident's
    first-order proof, so they go last. Optional detail (first/last record
    field detail, binaries, sibling list, process entries, sysconf values) is
    dropped first, and each drop is visible through an ``*_omitted`` marker.
    """
    section = payload.get("nethack_xlog")
    if not isinstance(section, dict):
        return payload
    xlog = section.get("xlog")
    if isinstance(xlog, dict):
        for key in ("first_record", "last_record"):
            if xlog.get(key) is not None:
                xlog[key] = None
                xlog[key + "_omitted"] = True
    for key in ("binaries", "processes", "xlog_siblings", "sysconf"):
        part = section.get(key)
        detail_key = "values" if key == "sysconf" else "entries"
        if isinstance(part, dict) and part.get(detail_key):
            part["values_omitted" if key == "sysconf" else "entries_omitted"] = True
            part[detail_key] = {} if key == "sysconf" else []
    return payload


def _nethack_xlog_drop(payload):
    """Collapse the xlog projection to its first-order evidence as the last resort.

    Preserve the stat-level lock/permission evidence (``paths``/``dirs``), the
    ``findings`` summary and the ``xlog.record_span`` timeline even at the hard
    ceiling, so #753 recurrence monitoring stays visible. Everything else is
    dropped and marked ``output_omitted``.
    """
    section = payload.get("nethack_xlog")
    if not isinstance(section, dict):
        return payload
    xlog = section.get("xlog")
    record_span = xlog.get("record_span") if isinstance(xlog, dict) else None
    dropped = {
        "schema_version": section.get("schema_version"),
        "collected_at": section.get("collected_at"),
        "status": "output_omitted",
    }
    for key in ("paths", "dirs", "findings"):
        value = section.get(key)
        if value is not None:
            dropped[key] = value
    if record_span is not None:
        dropped["xlog"] = {"record_span": record_span,
                           "record_span_omitted": False}
    payload["nethack_xlog"] = dropped
    return payload


def _cpu_profile_budget(payload):
    """Keep the busiest profiler rows when the fixed envelope is still full.

    The profiler report is the largest optional section left after the worker
    and AI reductions, and it is already ordered busiest-first by the
    producer, so dropping its tail frees room for the current game's evidence
    instead of forcing it into ``output_omitted``. The dropped row counts stay
    visible: an omitted row is never reported as absent.
    """
    profile = payload.get("cpu_profile")
    if not isinstance(profile, dict):
        return payload
    for key, limit in (("components", CPU_PROFILE_BUDGET_COMPONENTS),
                       ("spawns", CPU_PROFILE_BUDGET_SPAWNS)):
        rows = profile.get(key)
        if isinstance(rows, list) and len(rows) > limit:
            profile[f"{key}_omitted"] = len(rows) - limit
            profile[key] = rows[:limit]
    return payload


def _cpu_profile_detail_budget(payload):
    """Trim per-component rows to a small floor under pressure.

    Host totals are always retained; the busiest few rows survive too, so the
    sanitized projection can still name the top CPU consumers and spawn paths
    (azumag/docich#970) instead of degrading to host totals only. The producer
    already orders both lists busiest-first, and the dropped-row counts stay
    visible in ``*_omitted``.
    """
    profile = payload.get("cpu_profile")
    if not isinstance(profile, dict):
        return payload
    for key, floor in (("components", CPU_PROFILE_FLOOR_COMPONENTS),
                       ("spawns", CPU_PROFILE_FLOOR_SPAWNS)):
        rows = profile.get(key)
        if not isinstance(rows, list) or not rows:
            continue
        kept = rows[:floor]
        dropped = len(rows) - len(kept)
        profile[key] = kept
        if not dropped:
            continue
        omitted_key = f"{key}_omitted"
        previous = profile.get(omitted_key, 0)
        if type(previous) is not int or previous < 0:
            previous = 0
        profile[omitted_key] = previous + dropped
    return payload


def _cpu_profile_detail_drop(payload):
    """Drop the remaining per-component rows as the last optional detail.

    The floor kept by ``_cpu_profile_detail_budget`` is still optional detail:
    it must go before the latest NetHack result, which the reviewed priority
    order ranks above CPU/audio detail. Host totals survive, and the dropped
    rows move into ``*_omitted`` so an omitted row is never reported as absent.
    """
    profile = payload.get("cpu_profile")
    if not isinstance(profile, dict):
        return payload
    for key in ("components", "spawns"):
        rows = profile.get(key)
        if not isinstance(rows, list) or not rows:
            continue
        omitted_key = f"{key}_omitted"
        previous = profile.get(omitted_key, 0)
        if type(previous) is not int or previous < 0:
            previous = 0
        profile[omitted_key] = previous + len(rows)
        profile[key] = []
    return payload


def _host_metrics_floor_fits_hard_ceiling(payload):
    """Whether the protected host-metrics floor can fit under the hard ceiling."""
    section = payload.get("host_metrics")
    if (not isinstance(section, dict)
            or not isinstance(section.get("samples"), list)):
        return True
    samples = section["samples"]
    floor = _host_metrics_trim_samples(samples, 1)
    if len(samples) <= len(floor):
        return True
    original_samples = samples
    section["samples"] = floor
    floor_text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    section["samples"] = original_samples
    return len(floor_text.encode("utf-8")) <= HARD_JSON_BYTES


def _host_metrics_hard_trim(payload, text):
    """Shed the oldest ring samples before any whole section is dropped.

    The ring is the only read-only evidence of the hour before a guest-OS hang
    (#2278) and cannot be recreated after the reboot, but it must not evict an
    existing section either: ``corners`` alone is ~23 KB, so a few hundred bytes
    of overflow would otherwise trade the whole game evidence block for the last
    minutes of host metrics. Trimming only under the hard ceiling -- never under
    the softer ``MAX_JSON_BYTES`` target, which the production envelope already
    exceeds on its own (#2533 measured 50,280 B) -- keeps both: drop the oldest
    projected points one at a time, down to the floor of the newest point plus
    the retained boot-boundary points (at most ``HOST_METRICS_BOUNDARY_BOOTS``
    of them). The floor itself is never crossed: when even the floor cannot
    fit, a whole section is dropped by the cascade regardless, so burning the
    pre-hang boundary for a trim that cannot help would only destroy evidence
    (#2578 review N1/N2). ``samples_omitted`` stays accurate either way.
    """
    section = payload.get("host_metrics")
    if (not isinstance(section, dict)
            or not isinstance(section.get("samples"), list)):
        return text
    samples = section["samples"]
    floor = _host_metrics_trim_samples(samples, 1)
    if len(samples) <= len(floor):
        return text
    original_samples = samples
    section["samples"] = floor
    floor_text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    section["samples"] = original_samples
    if len(floor_text.encode("utf-8")) > HARD_JSON_BYTES:
        # The floor does not fit: some section is dropped below whatever this
        # one sheds, so keep the full evidence instead of burning the boundary.
        return text
    while len(text.encode("utf-8")) > HARD_JSON_BYTES and len(samples) > len(floor):
        # The floor members (the newest point plus each retained previous-boot
        # boundary) are exactly the samples ``_host_metrics_trim_samples``
        # keeps, so they are protected as a set and re-resolved every
        # iteration: an older boundary must not be mistaken for droppable.
        protected = {id(item) for item in _host_metrics_trim_samples(samples, 1)}
        candidates = [
            index for index, sample in enumerate(samples)
            if id(sample) not in protected
        ]
        if not candidates:
            break
        samples.pop(candidates[0])
        omitted = section.get("samples_omitted")
        section["samples_omitted"] = (
            (omitted if type(omitted) is int and omitted > 0 else 0) + 1)
        section["points"] = len(samples)
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return text


# Lifecycle fields kept when one corners entry is stubbed at the hard
# ceiling: enough to read each corner's state without the bounded-but-heavy
# evidence bodies that pushed the envelope over (#2884).
_CORNER_STUB_KEYS = (
    "present", "readable", "status", "game", "previous_game",
    "end_reason", "finish_reason", "last_error_code", "started_at", "completed_at",
    "updated_at", "phase", "active_game", "recovery_required",
    # corner_health reads the weather end/audio evidence and the start-failure
    # alert from these fields; stubbing them away would silently close or
    # misclassify the alert on a fat envelope.
    "audio_delivery_status", "audio_delivery_reason", "audio_next_index",
    "start_failure_code",
    # Retro-corner wedges are diagnosed from these two evidence fields alone
    # (g1163 2026-11-14: the whole entry was stubbed at the hard ceiling and
    # both the settle code and the lock probe disappeared).
    "restoring_settle_code", "lock_state",
)

# The monitor's fixed corner state names. Keep in sync with
# ops/vm_actions/corner_health.py CORNER_STATE_NAMES (regression-tested). These
# skeletons ride inside the hard-kept rotation ledger only when the whole
# corners section is dropped; normal envelopes carry the full entries instead.
CORNER_HEALTH_STATE_NAMES = (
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
)

_CORNER_MONITOR_KEYS = (
    "present", "readable", "status", "game", "started_at", "completed_at",
    "recovery_required", "end_reason", "start_failure_code",
    "audio_delivery_status", "audio_delivery_reason", "audio_next_index",
)


def _corner_monitor_projection(entry):
    """Minimum corner-health lifecycle evidence retained at the hard ceiling."""
    if not isinstance(entry, dict) or entry.get("readable") is not True:
        return None
    row = {key: entry[key] for key in _CORNER_MONITOR_KEYS if key in entry}
    return row or None


# Corners entries that never stub individually: ``game_switch`` is the
# identity of what is actually on screen, ``corner_rotation`` is the
# ledger an operator opens diagnostics to check when the rotation wedges,
# and ``new_corner_prepare`` is the fixed preflight outcome for a view whose
# runtime evidence is rolled back with the failed start. All are bounded and
# small, so the whole-section drop keeps them inside the omission marker too
# (#3149): a fat envelope that still cannot fit must not blank the switch
# identity, the failed-corner ledger, and that start-failure evidence at the
# same time.
_CORNER_HARD_KEEP = ("game_switch", "corner_rotation", "new_corner_prepare")


def _section_omission_stub(key, value):
    """Marker that replaces a whole dropped section at the hard ceiling.

    ``corners`` is the heaviest section and drops first, but its
    ``game_switch`` (what is on screen) and ``corner_rotation`` (the ledger
    an operator opens diagnostics to read when the rotation wedges,
    including ``failed_corners``) are already bounded, fixed-shape
    projections. Keeping them inside the omission marker costs a few KiB
    while the other sections are still being dropped, so a fat envelope
    can never blank both at once (#3149). Only when the remaining sections
    still cannot fit does the pathological fallback take this skeleton too.
    """
    stub = {"status": "output_omitted", "reason": "hard_ceiling"}
    if key == "corners" and isinstance(value, dict):
        for keep in _CORNER_HARD_KEEP:
            entry = value.get(keep)
            if isinstance(entry, dict):
                if keep == "corner_rotation":
                    # Copy before attaching the monitor fallback: the entry
                    # itself stays the operator's ledger projection.
                    entry = dict(entry)
                    corner_states = {}
                    for name in CORNER_HEALTH_STATE_NAMES:
                        row = _corner_monitor_projection(value.get(name))
                        if row is not None:
                            corner_states[name] = row
                    if corner_states:
                        entry["corner_states"] = corner_states
                stub[keep] = entry
    elif key == "hanjuku_tactical" and isinstance(value, dict):
        # #4152: keep the same small projections the soft budget keeps, so a
        # fat envelope cannot blank the chapter/month/phase evidence an
        # operator reads to tell whether the game is still moving.
        stub["basis"] = "bot_record"
        for keep in ("policy", "chart_worker", "egg_outcomes", "battle_observability"):
            entry = value.get(keep)
            if isinstance(entry, dict):
                stub[keep] = entry
        for keep in ("chapter", "age_sec"):
            entry = value.get(keep)
            if type(entry) is int:
                stub[keep] = entry
    return stub


def _corner_stub(entry):
    """Minimal lifecycle skeleton of one corners entry (#2884)."""
    stub = {key: entry[key] for key in _CORNER_STUB_KEYS if key in entry}
    stub["output_omitted"] = "hard_ceiling"
    return stub


def _corners_hard_trim(payload, text):
    """Stub the largest corners entries before the whole section is dropped.

    ``corners`` sits first in ``_HARD_DROP_ORDER`` because it is the
    heaviest section, but its entries are independent state files: one fat
    entry (a retro run's evidence body, a FIFO scan, a long failed_corners
    ledger) used to take every other corner's lifecycle summary down with
    it, which is how #2884 lost the whole section over a few KiB and why
    prediction/lawsim needed top-level copies. Stub the largest entries
    first -- keeping each corner's present/readable/status skeleton and
    recording the omitted size -- so the small corners stay observable
    until the section truly cannot fit. The whole-section drop in the
    cascade remains the last resort.
    """
    corners = payload.get("corners")
    if not isinstance(corners, dict):
        return text
    stubbed = {}
    for key, value in corners.items():
        if (key in _CORNER_HARD_KEEP or not isinstance(value, dict)
                or value.get("output_omitted") == "hard_ceiling"):
            stubbed[key] = value
            continue
        stub = _corner_stub(value)
        stub["omitted_bytes"] = len(
            json.dumps(value, sort_keys=True, ensure_ascii=False))
        stubbed[key] = stub
    trial = dict(payload)
    trial["corners"] = stubbed
    if len(json.dumps(trial, sort_keys=True, ensure_ascii=False)
           .encode("utf-8")) > HARD_JSON_BYTES:
        # Even every entry skeletoned cannot fit: a whole section is dropped
        # regardless, so do not trade full corner detail for skeletons first
        # (same rule as the host-metrics floor in _host_metrics_hard_trim).
        return text
    while len(text.encode("utf-8")) > HARD_JSON_BYTES:
        candidates = [
            (len(json.dumps(value, sort_keys=True, ensure_ascii=False)), key)
            for key, value in corners.items()
            if key not in _CORNER_HARD_KEEP
            and isinstance(value, dict)
            and value.get("output_omitted") != "hard_ceiling"
        ]
        if not candidates:
            break
        size, key = max(candidates)
        stub = _corner_stub(corners[key])
        stub["omitted_bytes"] = size
        corners[key] = stub
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return text


# Per-section byte accounting (#3341, Phase 0 measurement only). The map is
# reported under ``meta`` after ``_diagnostics_budget`` has already reduced the
# payload, so it is excluded from the soft budget target by construction. Its
# own footprint is bounded: the ``top`` map holds at most
# ``_SECTION_BYTES_TOP_N`` key names with integer byte counts, plus the two
# integer totals, and serializes to a few hundred bytes. The public boundary
# carries key names and byte counts only -- never section contents, paths or
# values -- matching the monitor's existing aggregate-only contract.
_SECTION_BYTES_TOP_N = 5


# Lightweight compaction for the headroom band between the soft detail budget
# and the hard ceiling (#5754). The gateway envelope alerts at 80% of 64 KiB;
# compact once the collector payload is close enough to 70% that the injected
# section accounting and gateway wrapper could cross it, so ordinary runs keep
# the full fixed-shape projections while a hot run sheds
# values that are already implied by absence (null/empty/default-zero fields),
# duplicate corner evidence and the oldest host samples before any incident
# section reaches the hard-ceiling drop cascade.
# Tightened 2026-12-01 (#5754 follow-up): the array caps below and in
# _compact_hanjuku_headroom (orders/retries/sorties 4, recent_decisions 2)
# were lowered so the trim pass engages before the hard-ceiling band and a
# hot run lands near 60% instead of ~81%.
# docich#5754: auxiliary evidence that may be stubbed while the envelope is in
# the headroom band. These sections are profile/title/attribution summaries;
# the incidents they describe are also in logs and in the sections kept whole.
HEADROOM_AUX_SECTIONS = (
    "soren91_drop_profile",
    "stream_title_attempts",
    "opencode_session_attribution",
    "opencode_retention",
)
HEADROOM_COMPACT_BYTES = 43 * 1024
HEADROOM_HOST_SAMPLES = 3
SYS_TMP_EXTENSION_KEEP = 4
SYS_TMP_SHAPE_KEEP = 5
SYS_TMP_OTHER_SHAPE_BREAKDOWN_KEEP = 5
_STORAGE_ZERO_DEFAULT_KEYS = frozenset({
    "allocated_bytes", "count", "hardlink_duplicates", "present_count",
    "symlink_entries", "delete_count", "delete_allocated_bytes",
    "compress_count", "compress_allocated_bytes",
})


def _compact_null_empty(value):
    """Drop object members whose null/empty value is the schema default."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            item = _compact_null_empty(item)
            if item is None or type(item) in (dict, list) and not item:
                continue
            out[key] = item
        return out
    if isinstance(value, list):
        return [_compact_null_empty(item) for item in value]
    return value


def _compact_storage_defaults(value):
    """Drop zero/false defaults inside the fixed storage accounting trees.

    ``scan_complete`` is never dropped: it is the contract bit the storage
    summarizer charges to its incomplete flag. Every removed field has the
    same meaning when read back through ``dict.get`` as it had explicitly
    (absent tree/count, zero bytes, no symlink or hardlink anomaly).
    """
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            item = _compact_storage_defaults(item)
            if key == "present" and item is False:
                continue
            if key in _STORAGE_ZERO_DEFAULT_KEYS and type(item) is int and item == 0:
                continue
            if key == "max_entries" and item == STORAGE_MAX_ENTRIES:
                continue
            if item is None or type(item) in (dict, list) and not item:
                continue
            out[key] = item
        return out
    if isinstance(value, list):
        return [_compact_storage_defaults(item) for item in value]
    return value


def _compact_storage_headroom(section):
    """Compact storage defaults and bound the /tmp histograms."""
    if not isinstance(section, dict):
        return section
    top_level = section.get("sys_tmp_top_level")
    if isinstance(top_level, dict) and isinstance(top_level.get("by_extension"), dict):
        buckets = top_level["by_extension"]
        if len(buckets) > SYS_TMP_EXTENSION_KEEP:
            ranked = sorted(
                ((name, bucket) for name, bucket in buckets.items()
                 if isinstance(bucket, dict)),
                key=lambda item: (int(item[1].get("allocated_bytes") or 0),
                                  int(item[1].get("count") or 0), item[0]),
                reverse=True,
            )
            keep = dict(ranked[:SYS_TMP_EXTENSION_KEEP])
            rest = ranked[SYS_TMP_EXTENSION_KEEP:]
            keep["other_extensions"] = {
                "count": sum(int(bucket.get("count") or 0) for _name, bucket in rest),
                "allocated_bytes": sum(int(bucket.get("allocated_bytes") or 0)
                                       for _name, bucket in rest),
                "omitted_extensions": len(rest),
            }
            top_level["by_extension"] = keep
    if isinstance(top_level, dict) and isinstance(top_level.get("fixed_shapes"), dict):
        shapes = top_level["fixed_shapes"]
        order = top_level.get("fixed_shape_order")
        ranked = [name for name in order if name in shapes] if isinstance(order, list) else []
        ranked.extend(name for name in shapes if name not in ranked)
        if len(ranked) > SYS_TMP_SHAPE_KEEP:
            keep_names = ranked[:SYS_TMP_SHAPE_KEEP]
            rest_names = ranked[SYS_TMP_SHAPE_KEEP:]
            rest = [shapes.get(name) for name in rest_names]
            rest = [bucket for bucket in rest if isinstance(bucket, dict)]
            kept = {name: shapes[name] for name in keep_names}
            rest_rows = []
            nonempty_rest = 0
            for name in rest_names:
                bucket = shapes.get(name)
                if not isinstance(bucket, dict):
                    continue
                count = int(bucket.get("count") or 0)
                allocated = int(bucket.get("allocated_bytes") or 0)
                if not count and not allocated:
                    continue
                nonempty_rest += 1
                if len(rest_rows) < SYS_TMP_OTHER_SHAPE_BREAKDOWN_KEEP:
                    rest_rows.append({"shape": name, "count": count,
                                      "allocated_bytes": allocated})
            kept["other_shapes"] = {
                "count": sum(int(bucket.get("count") or 0) for bucket in rest),
                "allocated_bytes": sum(int(bucket.get("allocated_bytes") or 0)
                                       for bucket in rest),
                "omitted_shapes": len(rest_names),
                "shape_breakdown": rest_rows,
                "breakdown_omitted_shapes": max(0, nonempty_rest - len(rest_rows)),
            }
            top_level["fixed_shapes"] = kept
            top_level["fixed_shape_order"] = keep_names
    return _compact_storage_defaults(section)


def _compact_host_metrics_headroom(section, *, trim_arrays=True):
    """Shed redundant host-sample detail before incident sections yield."""
    if not isinstance(section, dict):
        return section
    samples = section.get("samples")
    if (trim_arrays and isinstance(samples, list)
            and len(samples) > HEADROOM_HOST_SAMPLES):
        before = len(samples)
        samples = _host_metrics_trim_samples(samples, HEADROOM_HOST_SAMPLES)
        dropped = before - len(samples)
        if dropped:
            omitted = section.get("samples_omitted")
            section["samples_omitted"] = (
                omitted if type(omitted) is int and omitted > 0 else 0) + dropped
            section["points"] = len(samples)
        section["samples"] = samples
    if isinstance(section.get("samples"), list):
        section["samples"] = [_compact_null_empty(sample) for sample in section["samples"]]
    if isinstance(section.get("runtime"), dict):
        section["runtime"] = _compact_null_empty(section["runtime"])
    return section


def _compact_hanjuku_headroom(section, *, trim_arrays=True):
    """Drop null/empty tactical detail and trim duplicate decision tails."""
    if not isinstance(section, dict):
        return section
    if trim_arrays:
        policy = section.get("policy")
        if isinstance(policy, dict):
            rows = policy.get("recent_decisions")
            if isinstance(rows, list) and len(rows) > 2:
                policy["recent_decisions"] = rows[-2:]
            chapter = policy.get("chapter")
            boss_steps = ({f"{chapter}-B{index}" for index in range(1, 5)}
                          if type(chapter) is int else set())
            active = policy.get("active")
            orders = policy.get("orders")
            if isinstance(orders, dict) and len(orders) > 4:
                keep = [step for step in orders
                        if step == active or step in boss_steps]
                keep += [step for step in orders if step not in keep][:max(0, 4 - len(keep))]
                policy["orders"] = {step: orders[step] for step in keep[:4]}
                policy["orders_omitted"] = len(orders) - len(policy["orders"])
            retries = policy.get("retries")
            if isinstance(retries, dict) and len(retries) > 4:
                policy["retries"] = dict(list(retries.items())[:4])
                policy["retries_omitted"] = len(retries) - 4
            sorties = policy.get("sorties")
            if isinstance(sorties, dict) and len(sorties) > 4:
                policy["sorties"] = dict(list(sorties.items())[:4])
                policy["sorties_omitted"] = len(sorties) - 4
            launched = policy.get("launched_orders")
            if isinstance(launched, dict) and len(launched) > 4:
                # The ledger is chronological: the newest launches carry the
                # current version's evidence, so trim from the oldest end.
                policy["launched_orders"] = dict(list(launched.items())[-4:])
                policy["launched_orders_omitted"] = len(launched) - 4
        worker = section.get("chart_worker")
        if isinstance(worker, dict):
            rows = worker.get("recent")
            if isinstance(rows, list) and len(rows) > 1:
                worker["recent"] = rows[-1:]
    return _compact_null_empty(section)


def _compact_corners_headroom(section):
    """Drop duplicate/default corner detail under envelope pressure."""
    if not isinstance(section, dict):
        return section
    retro = section.get("retro_corner")
    if isinstance(retro, dict) and "decision_plans" in retro:
        # ``hanjuku_tactical.policy.plan_repeats`` is the always-retained copy
        # of the same bounded evidence (see the collection site below).
        retro["decision_plans"] = {
            "status": "output_omitted", "reason": "headroom_compact"}
    return _compact_null_empty(section)


def _headroom_compact_budget(payload, text, *, trim_arrays=True, preserve_host_floor=False):
    """Apply default/duplicate compaction in the collector-side headroom band."""
    def compact_size():
        compact = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"))
        return len(compact.encode("utf-8"))

    if compact_size() <= HEADROOM_COMPACT_BYTES:
        return text
    storage = payload.get("storage_breakdown")
    if isinstance(storage, dict):
        payload["storage_breakdown"] = _compact_storage_headroom(storage)
    # Null/default compaction is safe even when the hard ceiling will still
    # drop a section. Array trimming is not: if the host floor itself cannot
    # fit, the hard-ceiling rule deliberately preserves every boundary point.
    host = payload.get("host_metrics")
    if isinstance(host, dict):
        payload["host_metrics"] = _compact_host_metrics_headroom(
            host, trim_arrays=False)
    hanjuku = payload.get("hanjuku_tactical")
    if isinstance(hanjuku, dict):
        payload["hanjuku_tactical"] = _compact_hanjuku_headroom(
            hanjuku, trim_arrays=False)
    corners = payload.get("corners")
    if isinstance(corners, dict):
        payload["corners"] = _compact_corners_headroom(corners)
    # docich#5754: only after the fixed sections are compacted, and only
    # while the envelope is still in the band, stub the auxiliary
    # evidence. The key stays present so readers see why.
    # docich#5754: only inside the headroom band. Above the hard ceiling the
    # dedicated cascade decides what to drop (and it preserves retro_scores),
    # so stubbing auxiliary sections there would change that contract.
    if HEADROOM_COMPACT_BYTES < compact_size() <= HARD_JSON_BYTES:
        # A tiny auxiliary section is not worth stubbing: the hard-ceiling
        # cascade already accounts for it, and changing which section it may
        # drop would alter that contract (docich#5754 regression).
        for key in HEADROOM_AUX_SECTIONS:
            value = payload.get(key)
            if value is None:
                continue
            if len(json.dumps(value, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"))) < 1024:
                continue
            payload[key] = {"status": "output_omitted", "reason": "headroom_compact"}
    if trim_arrays and compact_size() <= HARD_JSON_BYTES:
        host = payload.get("host_metrics")
        if isinstance(host, dict):
            payload["host_metrics"] = _compact_host_metrics_headroom(
                host, trim_arrays=not preserve_host_floor)
        hanjuku = payload.get("hanjuku_tactical")
        if isinstance(hanjuku, dict):
            payload["hanjuku_tactical"] = _compact_hanjuku_headroom(
                hanjuku, trim_arrays=True)
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def _compute_section_bytes(payload):
    """Measure the serialized UTF-8 byte share of each top-level section.

    Every top-level key -- ``meta`` included, since ``section_bytes`` is not
    yet present when this runs -- is serialized with the same settings as the
    final envelope (``sort_keys=True, ensure_ascii=False,
    separators=(",", ":")``) and measured including the quoted key name and
    the ``:`` separator, so ``total`` tracks the real envelope size (differing
    only by the outer braces, commas and the ``section_bytes`` entry itself,
    which is injected after measurement). ``total`` is a collector-side
    measurement: the headroom monitor publishes the gateway's re-serialized
    output, which differs by the sanitizer's truncation and the sections the
    gateway appends, so these two numbers are not expected to match. Returns
    ``{"top": {name: bytes,
    ...}, "others": n, "total": n}`` where ``top`` holds the largest
    ``_SECTION_BYTES_TOP_N`` sections and ``others`` sums the rest.
    Serialization failure cannot occur in practice -- the caller runs this on
    a payload ``_diagnostics_budget`` already serialized -- but such a
    section is counted at 0 bytes so it folds into ``others`` instead of
    crashing the collector.
    """
    byte_sizes = {}
    for key, value in payload.items():
        try:
            entry = json.dumps(key) + ":" + json.dumps(
                value, sort_keys=True, ensure_ascii=False,
                separators=(",", ":"))
        except (TypeError, ValueError):
            byte_sizes[key] = 0
            continue
        byte_sizes[key] = len(entry.encode("utf-8"))
    ranked = sorted(byte_sizes.items(), key=lambda item: item[1], reverse=True)
    top = {key: size for key, size in ranked[:_SECTION_BYTES_TOP_N]}
    total = sum(byte_sizes.values())
    return {"top": top, "others": total - sum(top.values()), "total": total}


def _diagnostics_budget(payload):
    """Keep latest history through existing detail reductions, then bound it."""
    text = _nethack_history_budget(payload, keep_latest=True)
    # Default/null compaction is lossless at the JSON reader's ``dict.get``
    # boundary, so apply it before the older detail reductions: it can keep
    # optional evidence below the soft target instead of blanking it first.
    text = _headroom_compact_budget(payload, text, trim_arrays=False)
    soft_first_detail = None
    soft_anomalous_detail = None
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        ai = payload.get("ai") if isinstance(payload.get("ai"), dict) else {}
        workers = payload.get("workers") if isinstance(payload.get("workers"), dict) else {}
        soft_first_detail = (
            ai.get("recent_events"), "recent_events" in ai,
            ai.get("recent_events_omitted"), "recent_events_omitted" in ai,
            workers.get("details"), "details" in workers)
        # Restoration is for structured telemetry that still carries forensic
        # value. Legacy scalar placeholders and an already-empty event list are
        # indistinguishable from the reduction itself, so keep the established
        # reduction marker for those instead of treating them as evidence.
        if not (isinstance(ai.get("recent_events"), list)
                and any(isinstance(item, dict)
                        for item in ai.get("recent_events", []))):
            soft_first_detail = None
        payload["ai"]["recent_events"] = []
        payload["ai"]["recent_events_omitted"] = True
        payload["workers"]["details"] = {}
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        if len(text.encode("utf-8")) > MAX_JSON_BYTES:
            soft_anomalous_detail = (ai.get("anomalous_components"),
                                     "anomalous_components" in ai)
            payload["ai"]["anomalous_components"] = {}
            text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # The profiler lists are the largest optional section left. Reducing them
    # before any game evidence keeps a full envelope from pushing the current
    # corner's read-only projections into output_omitted.
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        payload = _cpu_profile_budget(payload)
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        profile = payload["soren91_drop_profile"]
        if profile.get('profileStatus') == 'ok':
            profile['omittedComparisonGroups'] += len(profile['groups'])
            profile['omittedGameGroups'] += len(profile['games'])
            profile['groups'] = {}
            profile['games'] = []
            profile['slowest'] = []
            profile['representativeOmitted'] = True
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # Scene narration is optional detail; keep tactical game evidence ahead of
    # its event histograms if the fixed diagnostics envelope is still full.
    corners = payload.get("corners")
    retro = corners.get("retro_corner") if isinstance(corners, dict) else None
    if (len(text.encode("utf-8")) > MAX_JSON_BYTES and isinstance(retro, dict)
            and "scene_narration" in retro):
        retro["scene_narration"] = {"status": "output_omitted"}
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # Keep current game evidence through the older detail reductions first.
    if len(text.encode("utf-8")) > MAX_JSON_BYTES and "hanjuku_tactical" in payload:
        refill = payload['hanjuku_tactical'].get('refill') if isinstance(payload['hanjuku_tactical'], dict) else None
        house_deferral = (payload['hanjuku_tactical'].get('last_house_deferral')
                          if isinstance(payload['hanjuku_tactical'], dict) else None)
        summary = payload['hanjuku_tactical']
        policy = summary.get('policy') if isinstance(summary, dict) else None
        chapter = summary.get('chapter') if isinstance(summary, dict) else None
        age_sec = summary.get('age_sec') if isinstance(summary, dict) else None
        detail_status = summary.get('status') if isinstance(summary, dict) else None
        detail_reason = summary.get('reason') if isinstance(summary, dict) else None
        payload["hanjuku_tactical"] = {"status": "output_omitted", "basis": "bot_record"}
        # The omission says "detail reduced", not "game state unknown". Keep
        # the collector's fixed cause tokens so live status can still name it.
        if detail_status in _HANJUKU_DETAIL_STATUSES:
            payload['hanjuku_tactical']['detail_status'] = detail_status
        if detail_reason in _HANJUKU_DETAIL_REASONS:
            payload['hanjuku_tactical']['detail_reason'] = detail_reason
        if isinstance(policy, dict):
            payload['hanjuku_tactical']['policy'] = policy
        worker = summary.get('chart_worker') if isinstance(summary, dict) else None
        if isinstance(worker, dict):
            payload['hanjuku_tactical']['chart_worker'] = worker
        if type(chapter) is int:
            payload['hanjuku_tactical']['chapter'] = chapter
        if type(age_sec) is int:
            payload['hanjuku_tactical']['age_sec'] = age_sec
        if house_deferral is not None:
            payload['hanjuku_tactical']['last_house_deferral'] = _compact_hanjuku_house_deferral(house_deferral)
        if refill is not None:
            payload['hanjuku_tactical']['refill'] = _compact_hanjuku_refill(refill)
        egg_outcomes = summary.get('egg_outcomes') if isinstance(summary, dict) else None
        if isinstance(egg_outcomes, dict):
            payload['hanjuku_tactical']['egg_outcomes'] = egg_outcomes
        battle_observability = (summary.get('battle_observability')
                                if isinstance(summary, dict) else None)
        if isinstance(battle_observability, dict):
            payload['hanjuku_tactical']['battle_observability'] = battle_observability
    # Keep the bounded CPU overview (meta/host) and PulseAudio counts ahead of
    # their per-component/per-stream details and the latest NetHack result.
    # ``encoder`` and ``pulse_sink_inputs.attribution`` are never reduced here
    # (#AV projection): they are the only read-only evidence for "is the encoder
    # still sending" and "which player owns this stream", and each is bounded
    # well under 1 KiB. Only ``streams`` yields below.
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    pulse = payload.get("pulse_sink_inputs")
    if (len(text.encode("utf-8")) > MAX_JSON_BYTES and isinstance(pulse, dict)
            and isinstance(pulse.get("streams"), list) and pulse["streams"]):
        payload["pulse_sink_inputs"] = {
            key: value for key, value in pulse.items() if key != 'streams'
        } | {'streams': [], 'truncated': True, 'output_omitted': True}
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    pulse2 = payload.get("pulse_source_outputs")
    if (len(text.encode("utf-8")) > MAX_JSON_BYTES and isinstance(pulse2, dict)
            and isinstance(pulse2.get("streams"), list) and pulse2["streams"]):
        payload["pulse_source_outputs"] = {
            key: value for key, value in pulse2.items() if key != 'streams'
        } | {'streams': [], 'truncated': True, 'output_omitted': True}
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        payload = _cpu_profile_detail_budget(payload)
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # The #753 xlog projection is small and is the incident's first-order
    # evidence, but its optional detail still yields with the other optional
    # details before any history record goes.
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        payload = _nethack_xlog_budget(payload)
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # Old history is still the first part of the NetHack projection to go. The
    # latest result is allowed to go only after optional CPU/audio detail.
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        text = _nethack_history_budget(payload, keep_latest=True)
    # The CPU floor is still optional detail: drop it entirely before the latest
    # NetHack result, preserving the reviewed priority order (review of #2406).
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        payload = _cpu_profile_detail_drop(payload)
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        text = _nethack_history_budget(payload)
    # The audio keeper summary and the audio-gap projection (docich#1811)
    # deliberately survive the soft budget: the production envelope routinely
    # sits above MAX_JSON_BYTES, so a soft-level stub here would blank them
    # from every run and break the audio_gap_measure operation's read-back.
    # Both sections are compact (a few hundred bytes) and yield only at the
    # hard ceiling below, where the largest-first fallback drops them last.
    # The repeated-operation projection deliberately survives the soft budget.
    # It is bounded well under 1 KiB and is the only evidence that separates
    # "corner alive and looping" from "corner progressing" -- the chart
    # counters and the stall watchdog stay quiet in that state. It is dropped
    # only against the gateway's hard ceiling, where keeping it would fail the
    # whole diagnostics operation instead of one field.
    text = _nethack_history_budget(payload)
    # The first soft reduction is speculative: the later reductions can create
    # enough room that blanking the AI/worker detail was unnecessary.
    # Restore those details only when the fully reduced envelope still fits the
    # soft target with them present; otherwise the original priority is unchanged.
    if soft_anomalous_detail is not None:
        anomalous, anomalous_present = soft_anomalous_detail
        current = payload["ai"].get("anomalous_components")
        current_present = "anomalous_components" in payload["ai"]
        if anomalous_present:
            payload["ai"]["anomalous_components"] = anomalous
        else:
            payload["ai"].pop("anomalous_components", None)
        candidate = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"))
        if len(candidate.encode("utf-8")) <= MAX_JSON_BYTES:
            text = candidate
            soft_anomalous_detail = None
        else:
            if current_present:
                payload["ai"]["anomalous_components"] = current
            else:
                payload["ai"].pop("anomalous_components", None)
    if soft_first_detail is not None:
        (events, events_present, events_omitted, omitted_present,
         worker_details, details_present) = soft_first_detail
        current_events = payload["ai"].get("recent_events")
        current_omitted = payload["ai"].get("recent_events_omitted")
        current_details = payload["workers"].get("details")
        if events_present:
            payload["ai"]["recent_events"] = events
        else:
            payload["ai"].pop("recent_events", None)
        if omitted_present:
            payload["ai"]["recent_events_omitted"] = events_omitted
        else:
            payload["ai"].pop("recent_events_omitted", None)
        if details_present:
            payload["workers"]["details"] = worker_details
        else:
            payload["workers"].pop("details", None)
        candidate = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"))
        if len(candidate.encode("utf-8")) <= MAX_JSON_BYTES:
            text = candidate
        else:
            payload["ai"]["recent_events"] = current_events
            payload["ai"]["recent_events_omitted"] = current_omitted
            payload["workers"]["details"] = current_details
    # #5754: the production envelope can sit below the hard ceiling yet still
    # inside the monitor's headroom alert band. Before any hard-ceiling drop,
    # shed duplicate/default detail from the four largest fixed sections. The
    # lossless part already ran above; this second pass may also trim arrays.
    text = _headroom_compact_budget(payload, text, trim_arrays=True)
    # Compaction rebuilds nested objects; refresh the references the hard
    # ceiling reductions below are meant to mutate.
    corners = payload.get("corners")
    retro = corners.get("retro_corner") if isinstance(corners, dict) else None
    if (len(text.encode("utf-8")) > HARD_JSON_BYTES and isinstance(retro, dict)
            and "decision_plans" in retro):
        retro["decision_plans"] = {"status": "output_omitted"}
        # Re-measure: the omission above may already bring the envelope back
        # under the hard ceiling, and the retro_scores branch below must not
        # decide on a stale size.
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # The scorelog tail is the only read-only evidence for "one score record per
    # match" (#2392). It stays under a few KiB, so it yields only against the
    # gateway's hard ceiling rather than the softer budget, and only if the
    # envelope is still over that ceiling after the reductions above.
    if (len(text.encode("utf-8")) > HARD_JSON_BYTES and isinstance(corners, dict)
            and "retro_scores" in corners):
        corners["retro_scores"] = {"status": "output_omitted"}
    # The xlog stat evidence is the last NetHack projection to go, and only
    # against the hard ceiling: collapsing it hides the lock/permission facts
    # that #753 needs, so it must survive every softer reduction.
    if len(text.encode("utf-8")) > HARD_JSON_BYTES:
        payload = _nethack_xlog_drop(payload)
    text = _nethack_history_budget(payload)
    # #2578: the ring samples are the only evidence of the hour before a
    # guest-OS hang and cannot be recreated after the reboot. Trim only against
    # the hard ceiling (and only the oldest samples) before any whole section is
    # dropped, so this section can never evict `corners` for a small overflow.
    host_floor_fits = _host_metrics_floor_fits_hard_ceiling(payload)
    text = _host_metrics_hard_trim(payload, text)
    # #2884: ``corners`` is still the first whole section the drop order takes,
    # so a single fat entry must not be allowed to cost every other corner its
    # lifecycle summary once the ring trim above could not make room. Stub the
    # largest entries to their present/readable/status skeletons before the
    # whole-section drop below can fire.
    text = _corners_hard_trim(payload, text)
    # Hard ceiling guarantee (#2533). Every reduction above is reviewed and
    # preserves the evidence its own incident review depends on, but none of them
    # is unconditional: a payload that was still over the ceiling after them was
    # returned as-is, and the gateway rejected the whole diagnostics operation
    # closed ("diagnostics output too large") -- which is exactly how #2533 took
    # the read-only diagnostics path down. Drop whole sections heaviest-first
    # until the envelope fits, so the collector never hands the gateway a
    # document it must reject. Each dropped section is marked, so the omission is
    # visible in the envelope instead of looking like absent data.
    for key in _HARD_DROP_ORDER:
        if len(text.encode("utf-8")) <= HARD_JSON_BYTES:
            break
        if not isinstance(payload.get(key), dict):
            continue
        payload[key] = _section_omission_stub(key, payload[key])
        text = _nethack_history_budget(payload)
    # Pathological fallback: a payload whose surviving sections are individually
    # small but numerous. Drop the remaining top-level sections largest-first,
    # keeping ``meta`` (the deployed SHA and collection status) so the envelope
    # still identifies what it came from, and ``prediction`` so the 予想王 counts
    # stay observable (#2805).
    if len(text.encode("utf-8")) > HARD_JSON_BYTES:
        for key, value in sorted(
                payload.items(),
                key=lambda item: -len(json.dumps(item[1], sort_keys=True))):
            if key in _HARD_KEEP or not isinstance(value, dict):
                continue
            payload[key] = _section_omission_stub(key, value)
            text = _nethack_history_budget(payload)
            if len(text.encode("utf-8")) <= HARD_JSON_BYTES:
                break
    # #6269: an envelope can enter the headroom band only after the hard
    # ceiling cascade has dropped a section. Re-run the bounded headroom pass
    # at the end; the hard ceiling order above is unchanged, and payloads still
    # over that ceiling remain outside the pass by the helper's own gate.
    text = _headroom_compact_budget(payload, text, trim_arrays=True,
                                             preserve_host_floor=not host_floor_fits)
    # JSON whitespace is not evidence. Keep the new bounded summary without
    # pushing previously fitting envelopes over their byte budget; all values
    # and the existing conservative detail-reduction order stay unchanged.
    # The severity invariant is part of this final boundary: enforce it only
    # after every budget mutation above, then serialize the same payload once.
    _enforce_severity_trigger_invariant(payload)
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _collect_nethack_tiles(state_dir, now):
    """Project the fixed, generation-owned tile supervisor health fields.

    The private manifest contains ownership PIDs and paths for local cleanup;
    the diagnostics boundary deliberately exposes neither. Raw browser/server
    output, argv, and exception details are never part of this projection.
    """
    statuses = {
        "starting", "tiles_active", "fallback_starting", "fallback_tty",
        "failed", "stopped", "cleanup_failed",
    }
    reasons = {
        "server_start_failed", "server_stopped", "browser_start_failed",
        "browser_exited", "browser_window_missing", "projection_failed",
        "reader_failed", "reader_unavailable", "fallback_start_failed",
        "fallback_exited", "fallback_window_missing", "startup_failed",
    }
    result = {
        "present": False,
        "status": "unknown",
        "mode": "unknown",
        "reason": None,
        "active_runtime": False,
        "stale_runtime": False,
        "age_sec": None,
        "cleanup_complete": None,
    }
    try:
        switch = json.loads((Path(state_dir) / "game_switch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if not isinstance(switch, dict):
        return result
    active = switch.get("active")
    if not isinstance(active, dict) or active.get("game") != "nethack":
        return result
    runtime_id = active.get("runtime_id")
    generation = active.get("generation")
    session = active.get("adapter_session")
    game_window = active.get("game_window")
    if (
        not isinstance(runtime_id, str)
        or re.fullmatch(r"[A-Za-z0-9._-]{1,96}", runtime_id) is None
        or type(generation) is not int
        or generation < 1
        or not isinstance(session, str)
        or not isinstance(game_window, str)
    ):
        return result
    path = Path(state_dir) / "runtimes" / runtime_id / "nethack_tiles.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if not isinstance(manifest, dict):
        result["present"] = True
        return result
    result["present"] = True
    matches = (
        type(manifest.get("schema_version")) is int
        and manifest.get("schema_version") == 1
        and type(manifest.get("generation")) is int
        and manifest.get("runtime_id") == runtime_id
        and manifest.get("generation") == generation
        and manifest.get("adapter_session") == session
        and manifest.get("game_window") == game_window
    )
    result["active_runtime"] = bool(matches)
    result["stale_runtime"] = not matches
    if not matches:
        return result
    status = manifest.get("status")
    if isinstance(status, str) and status in statuses:
        result["status"] = status
    mode = manifest.get("mode")
    if isinstance(mode, str) and mode in {"tiles", "tty"}:
        result["mode"] = mode
    reason = manifest.get("reason")
    if isinstance(reason, str) and reason in reasons:
        result["reason"] = reason
    cleanup_complete = manifest.get("cleanup_complete")
    if isinstance(cleanup_complete, bool):
        result["cleanup_complete"] = cleanup_complete
    updated_at = manifest.get("updated_at")
    if type(updated_at) in (int, float) and 0 <= updated_at <= now + 86400:
        result["age_sec"] = max(0, int(now - updated_at))
    return result


SHARED_RUNTIME_ROLES = ("shared_stream", "encoder", "audio")
SHARED_RUNTIME_ROLE_LABELS = {
    "shared_stream": "shared stream / distribution",
    "encoder": "stream encoder",
    "audio": "audio worker",
}
SHARED_RUNTIME_MAX_PIDS = 64


def _shared_runtime_boot_id(proc_root):
    """Read only the fixed kernel boot UUID, with no symlink traversal."""
    fd = None
    try:
        root = Path(proc_root).absolute()
        fd = _supervisor_directory(root.anchor)
        for part in (*root.parts[1:], 'sys', 'kernel', 'random'):
            child = _supervisor_directory(part, dir_fd=fd)
            os.close(fd)
            fd = child
        value = _supervisor_read('boot_id', 64, dir_fd=fd).decode('ascii').strip()
        if re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
            return value
    except (OSError, ValueError, UnicodeError):
        pass
    finally:
        if fd is not None:
            os.close(fd)
    return None


class _SharedRuntimeSourceError(ValueError):
    """Fixed producer and refusal enums; never publish raw errors or paths."""
    def __init__(self, source, reason):
        super().__init__('runtime source unavailable')
        self.source = source if source in {'stream', 'audio', 'identities'} else 'unknown'
        allowed = STREAM_TITLE_READ_REJECTIONS | {
            'missing', 'permission_denied', 'io_error', 'changed', 'oversized',
            'invalid_json', 'not_running', 'invalid_pid', 'unknown'}
        self.reason = reason if reason in allowed else 'unknown'


def _shared_runtime_sources(soren):
    values = []
    for source, parts in (('stream', ('tmp', 'state', 'direct_stream', 'status.json')),
                          ('audio', ('tmp', 'state', 'audio_worker.pid'))):
        fd = directory = None
        try:
            fd, directory, before = _stream_title_open_fixed(soren, parts)
            raw = os.read(fd, 262145)
            after = os.fstat(fd)
            linked = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
            if len(raw) > 262144:
                raise _SharedRuntimeSourceError(source, 'oversized')
            if (_stream_title_file_identity(before) != _stream_title_file_identity(after)
                    or _stream_title_file_identity(after) != _stream_title_file_identity(linked)):
                raise _SharedRuntimeSourceError(source, 'changed')
            values.append(raw)
        except _StreamTitleUnsafe as exc:
            raise _SharedRuntimeSourceError(source, exc.reason) from None
        except FileNotFoundError:
            raise _SharedRuntimeSourceError(source, 'missing') from None
        except PermissionError:
            raise _SharedRuntimeSourceError(source, 'permission_denied') from None
        except OSError:
            raise _SharedRuntimeSourceError(source, 'io_error') from None
        finally:
            if fd is not None:
                os.close(fd)
            if directory is not None:
                os.close(directory)
    try:
        stream = json.loads(values[0])
    except (ValueError, UnicodeError):
        raise _SharedRuntimeSourceError('stream', 'invalid_json') from None
    if not isinstance(stream, dict) or stream.get('running') is not True:
        raise _SharedRuntimeSourceError('stream', 'not_running')
    audio = values[1].strip()
    if not re.fullmatch(rb'[1-9][0-9]{0,9}', audio):
        raise _SharedRuntimeSourceError('audio', 'invalid_pid')
    pids = {'shared_stream': stream.get('pid'), 'encoder': stream.get('ffmpeg_pid'),
            'audio': int(audio)}
    if (any(type(pid) is not int or not 1 < pid <= 2**31-1 for pid in pids.values())
            or len(set(pids.values())) != len(pids)):
        raise _SharedRuntimeSourceError('identities', 'invalid_pid')
    return pids


def _shared_runtime_process(soren, proc_root, role, pid):
    root = Path(proc_root).absolute()
    directory = _supervisor_directory(root.anchor)
    process = None
    try:
        for part in root.parts[1:]:
            child = _supervisor_directory(part, dir_fd=directory)
            os.close(directory)
            directory = child
        process = _supervisor_directory(str(pid), dir_fd=directory)
        info = os.fstat(process)
        ticks = _supervisor_process_start(proc_root, pid, process)
        if not 0 < ticks <= 2**63-1:
            raise ValueError('invalid process start')
        raw = _supervisor_read('cmdline', 4096, dir_fd=process)
        if not raw.endswith(b'\0'):
            raise ValueError('incomplete command')
        argv = raw[:-1].split(b'\0')
        exe = os.readlink('exe', dir_fd=process)
        executable = Path(exe).name
        cwd = os.readlink('cwd', dir_fd=process)
        fields = _supervisor_read('stat', 4096, dir_fd=process).rsplit(b')', 1)[1].split()
        parent = int(fields[1])
        process_kind = role
        python = re.fullmatch(r'python3(?:\.[0-9]+)?', executable) is not None
        if role in ('encoder', 'guardian'):
            if cwd != str(soren):
                raise ValueError('unexpected encoder cwd')
            module = b'docich.twica_encoder' if role == 'guardian' else b'docich.twica_ffmpeg'
            if python and len(argv) >= 3 and argv[1:3] == [b'-m', module]:
                process_kind = 'guardian' if role == 'guardian' else 'adapter'
            elif (role == 'encoder' and executable == 'ffmpeg' and argv
                  and Path(os.fsdecode(argv[0])).name == 'ffmpeg'
                  and b'x11grab' in argv and b'-progress' in argv):
                process_kind = 'native'
            else:
                raise ValueError('unexpected encoder')
        elif role == 'shared_stream' and _is_docich_stream_runner([os.fsdecode(arg) for arg in argv], soren):
            # ADR 0007: docich-stream.service owns the encoder. Exact argv shape only
            # (`python3 -m docich.stream_supervisor [--root <soren>] run`), same user,
            # same working directory as the legacy runner.
            if not python:
                raise ValueError('unexpected interpreter')
            if cwd != str(soren):
                raise ValueError('unexpected working directory')
        else:
            expected = 'lib/direct_stream.py' if role == 'shared_stream' else 'workers/audio_worker.sh'
            if (role == 'shared_stream' and not re.fullmatch(r'python3(?:\.[0-9]+)?', executable)
                    or role == 'audio' and executable != 'bash' or len(argv) < 2):
                raise ValueError('unexpected interpreter')
            script = Path(os.fsdecode(argv[1]))
            cwd = os.readlink('cwd', dir_fd=process)
            if not script.is_absolute():
                if cwd != str(soren):
                    raise ValueError('unexpected working directory')
                script = Path(soren) / script
            if script != Path(soren) / expected:
                raise ValueError('unexpected script')
        again = os.stat(str(pid), dir_fd=directory, follow_symlinks=False)
        if ((info.st_dev, info.st_ino, info.st_uid) != (again.st_dev, again.st_ino, again.st_uid)
                or ticks != _supervisor_process_start(proc_root, pid, process)
                or raw != _supervisor_read('cmdline', 4096, dir_fd=process)
                or exe != os.readlink('exe', dir_fd=process)
                or cwd != os.readlink('cwd', dir_fd=process)
                or parent != int(_supervisor_read('stat', 4096, dir_fd=process).rsplit(b')', 1)[1].split()[1])):
            raise ValueError('changed process identity')
        return {'pid': pid, 'start_ticks': ticks, 'parent': parent, 'kind': process_kind}
    finally:
        if process is not None:
            os.close(process)
        os.close(directory)


def _shared_runtime_pipeline(docich_root, adapter, boot_id):
    parts = ('twica-common', 'pipeline.json')
    fd, directory, before = _stream_title_open_fixed(Path(docich_root) / 'run', parts)
    try:
        raw = os.read(fd, 4097)
        after = os.fstat(fd)
        linked = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        if (len(raw) > 4096 or _stream_title_file_identity(before) != _stream_title_file_identity(after)
                or _stream_title_file_identity(after) != _stream_title_file_identity(linked)):
            raise ValueError('changed pipeline')
        data = json.loads(raw)
        now_ns = time.monotonic_ns()  # Sample after the atomic heartbeat read.
        if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
                or type(data.get('pid')) is not int or data['pid'] != adapter['pid']
                or data.get('identity') != f"{boot_id}:{adapter['start_ticks']}"
                or type(data.get('monotonic_ns')) is not int
                or not 0 <= now_ns - data['monotonic_ns'] < 3_000_000_000
                or data.get('ready') is not True
                or type(data.get('encoder_pid')) is not int or not 1 < data['encoder_pid'] <= 2**31-1):
            raise ValueError('unverified pipeline')
        # Health counters may advance between reads; identity may not.
        return data['encoder_pid']
    finally:
        os.close(fd)
        os.close(directory)


def _shared_runtime_chain(soren, proc_root, docich_root, pids, boot_id, probe=None):
    # Only collector-owned literal stage names may reach the public receipt.
    probe = {} if probe is None else probe
    probe['failure_stage'] = 'stream_process'
    runner = _shared_runtime_process(soren, proc_root, 'shared_stream', pids['shared_stream'])
    probe['failure_stage'] = 'audio_process'
    audio = _shared_runtime_process(soren, proc_root, 'audio', pids['audio'])
    probe['failure_stage'] = 'encoder_process'
    child = _shared_runtime_process(soren, proc_root, 'encoder', pids['encoder'])
    probe['failure_stage'] = 'encoder_parent'
    if child['parent'] != runner['pid']:
        raise ValueError('unrelated encoder')
    shared = [runner]
    if child['kind'] == 'adapter':
        probe['failure_stage'] = 'pipeline_receipt'
        native_pid = _shared_runtime_pipeline(docich_root, child, boot_id)
        probe['failure_stage'] = 'native_encoder_process'
        native = _shared_runtime_process(soren, proc_root, 'encoder', native_pid)
        if native['kind'] != 'native':
            raise ValueError('native encoder missing')
        probe['failure_stage'] = 'guardian_process'
        guardian = _shared_runtime_process(soren, proc_root, 'guardian', native['parent'])
        probe['failure_stage'] = 'guardian_parent'
        if guardian['parent'] != child['pid']:
            raise ValueError('unrelated guardian')
        shared.extend([child, guardian])
    else:
        native = child
    records = {'shared_stream': shared, 'encoder': [native], 'audio': [audio]}
    all_pids = [row['pid'] for rows in records.values() for row in rows]
    probe['failure_stage'] = 'distinct_processes'
    if len(set(all_pids)) != len(all_pids):
        raise ValueError('overlapping runtime identities')
    return records


def _collect_shared_runtime_pids(soren=Path('/home/ubuntu/soren'), proc_root=Path('/proc'),
                                 docich_root=PROD_ROOT):
    """Fixed producer chain only; never enumerate processes or emit argv."""
    roles = {role: {'count': 0, 'pids': [], 'entries': []} for role in SHARED_RUNTIME_ROLES}
    boot_id = _shared_runtime_boot_id(proc_root)
    section = {'schema_version': 2, 'scan_complete': False, 'boot_id': boot_id, 'roles': roles,
               'failure_stage': 'boot_identity'}
    try:
        if boot_id is None:
            return section
        soren = Path(soren).absolute()
        section['failure_stage'] = 'producer_sources'
        pids = _shared_runtime_sources(soren)
        entries = _shared_runtime_chain(soren, proc_root, docich_root, pids, boot_id, section)
        section['failure_stage'] = 'source_recheck'
        if pids != _shared_runtime_sources(soren):
            return section
        section['failure_stage'] = 'identity_recheck'
        again = _shared_runtime_chain(soren, proc_root, docich_root, pids, boot_id)
        if entries != again or boot_id != _shared_runtime_boot_id(proc_root):
            return section
        for role, rows in entries.items():
            clean = [{'pid': row['pid'], 'start_ticks': row['start_ticks']}
                     for row in sorted(rows, key=lambda row: row['pid'])]
            roles[role] = {'count': len(clean), 'pids': [row['pid'] for row in clean], 'entries': clean}
        section['scan_complete'] = True
        section.pop('failure_stage')
    except _SharedRuntimeSourceError as exc:
        section['failure_source'] = exc.source
        section['failure_reason'] = exc.reason
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, IndexError):
        pass
    return section


def _shared_runtime_pid_set(section):
    """Validate the whole v2 receipt before comparing nonempty required roles."""
    if (not isinstance(section, dict)
            or set(section) != {'schema_version', 'boot_id', 'scan_complete', 'roles'}
            or type(section.get('schema_version')) is not int or section['schema_version'] != 2
            or section.get('scan_complete') is not True):
        return None
    boot = section.get('boot_id')
    if not isinstance(boot, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot):
        return None
    roles = section.get('roles')
    if not isinstance(roles, dict) or set(roles) != set(SHARED_RUNTIME_ROLES):
        return None
    result, seen = {}, set()
    for role in SHARED_RUNTIME_ROLES:
        data = roles[role]
        if not isinstance(data, dict) or set(data) != {'count', 'pids', 'entries'}:
            return None
        count, pids, entries = data['count'], data['pids'], data['entries']
        if (type(count) is not int or not 1 <= count <= SHARED_RUNTIME_MAX_PIDS
                or not isinstance(pids, list) or not isinstance(entries, list)
                or len(pids) != count or len(entries) != count):
            return None
        values, projected = set(), []
        for item in entries:
            if not isinstance(item, dict) or set(item) not in (
                    {'pid', 'start_ticks'}, {'pid', 'start_ticks', 'started_at'}):
                return None
            pid, ticks = item['pid'], item['start_ticks']
            if (type(pid) is not int or not 1 < pid <= 2**31-1 or pid in seen
                    or type(ticks) is not int or not 0 < ticks <= 2**63-1):
                return None
            started = item.get('started_at')
            if 'started_at' in item and (type(started) is not int or not 0 < started <= 2**63-1):
                return None
            seen.add(pid)
            projected.append(pid)
            values.add((boot, pid, ticks, started))
        if (any(type(pid) is not int for pid in pids)
                or len(set(pids)) != count or set(pids) != set(projected)):
            return None
        result[role] = values
    return result


def compare_shared_runtime_pids(before, after):
    """Fail-closed before/after comparison of shared runtime PID sets.

    Accepts either full diagnostics dicts (with a ``shared_runtime_pids`` key)
    or the section itself. Returns a dict with ``match`` (bool), the list of
    mismatched roles, and a short ``reason``. Unknown/partial/missing sides
    never count as a match.
    """
    if isinstance(before, dict) and "shared_runtime_pids" in before:
        before = before["shared_runtime_pids"]
    if isinstance(after, dict) and "shared_runtime_pids" in after:
        after = after["shared_runtime_pids"]
    before_set = _shared_runtime_pid_set(before)
    after_set = _shared_runtime_pid_set(after)
    if before_set is None or after_set is None:
        return {
            "match": False,
            "mismatched_roles": list(SHARED_RUNTIME_ROLES),
            "reason": "unavailable_or_partial",
        }
    mismatched = []
    for role in SHARED_RUNTIME_ROLES:
        if before_set[role] != after_set[role]:
            mismatched.append(role)
    if mismatched:
        return {
            "match": False,
            "mismatched_roles": mismatched,
            "reason": "pid_set_changed",
        }
    return {"match": True, "mismatched_roles": [], "reason": "ok"}


def main(argv):
    if len(argv) != 2:
        print("usage: collect_diagnostics.py <soren_root>", file=sys.stderr)
        return 2
    now = int(time.time())
    soren = Path(argv[1])
    manual_evidence = _collect_soren91_manual_evidence(soren, now * 1000)
    if manual_evidence.get("active"):
        # Keep the envelope intentionally tiny so the installed gateway's
        # 49 KiB diagnostics cap and 500-char per-string sanitizer remain
        # effective. Base64 is split into <=480-char list items above.
        payload = {
            "status": "ok",
            "soren91_manual_evidence": manual_evidence,
        }
        text = json.dumps(payload, sort_keys=True, ensure_ascii=True)
        if len(text.encode("utf-8")) > MAX_JSON_BYTES:
            return 1
        sys.stdout.write(text + "\n")
        return 0
    meta = _collect_meta(soren, now)
    workers = _collect_workers(soren, now)
    queues = _collect_queues(soren, now)
    ai = _collect_ai(soren, now)
    improvement = _collect_improvement(soren, now)
    program_state_dir = _program_state_dir()
    # Read the decision-plan tail once: ``corners.retro_corner`` and the
    # always-retained ``hanjuku_tactical.policy.plan_repeats`` present the same
    # bounded evidence, so a hard-ceiling corner drop can no longer hide it
    # while a second read doubles the work.
    decision_plans = _collect_hanjuku_decision_plans(program_state_dir)
    corners = _collect_programs(program_state_dir, soren, now,
                                decision_plans=decision_plans)
    hanjuku_resume = _collect_hanjuku_resume(_program_state_dir())
    lifecycle_pause = _collect_lifecycle_pause(soren, now, workers)
    opencode_retention = _collect_opencode_retention(soren, now)
    corner_bgm = _collect_corner_bgm(soren, time.time())
    severity_report = _severity_report(
        workers, queues, ai, improvement, corners, hanjuku_resume, lifecycle_pause,
        opencode_retention=opencode_retention, corner_bgm=corner_bgm
    )
    title_sync = _collect_stream_title_sync(
        soren, now, meta.get("soren_gitlink_sha"), meta.get("soren_code")
    )
    payload = {
        "status": severity_report["status"],
        "severity_triggers": severity_report["triggers"],
        "meta": meta,
        "stream_title_sync": title_sync,
        "twitch_oauth": _collect_twitch_oauth(now),
        "kick_oauth": _collect_kick_oauth(now),
        "stream_title_attempts": _collect_stream_title_attempts(
            soren, _program_state_dir(), now, title_sync
        ),
        "tracked_drift": _collect_tracked_drift(PROD_ROOT),
        "broadcast_template": _collect_broadcast_template(soren),
        # The ring lives in the runtime user's home. Resolve it with the same
        # rule the sampler uses (the passwd entry), not the checkout location
        # and not a config/state_dir value (#2578: reboot-persistent evidence).
        "host_metrics": _collect_host_metrics(_host_metrics_home(), now),
        "workers": workers,
        "lifecycle_pause": lifecycle_pause,
        "supervisor_identity": _collect_supervisor_identity(soren, meta.get("soren_gitlink_sha")),
        "semantic_decision": _collect_semantic_decision(workers),
        "comment_screen": _collect_comment_screen(workers, soren),
        "queues": {**queues, "queue_giveups_15m": ai["queue_giveups"]},
        "ai": {
            **ai,
            "attempts_15m": ai["attempts"],
            "failures_15m": ai["failures"],
            "rate_limits_15m": ai["rate_limits"],
            "fallbacks_15m": ai["fallbacks"],
            "all_failed_15m": ai["all_failed"],
            "budget_exhausted_15m": ai["budget_exhausted"],
        },
        "improvement": improvement,
        "corners": corners,
        "prediction": _prediction_projection(corners, now),
        "lawsim": _lawsim_projection(corners, now),
        "hanjuku_resume": hanjuku_resume,
        "hanjuku_tactical": _collect_hanjuku_tactical(
            program_state_dir, time.time(), decision_plans=decision_plans),
        "hanjuku_projection_recovery": _collect_hanjuku_projection_recovery(_program_state_dir()),
        "hanjuku_speedrun": _collect_hanjuku_speedrun(
            program_state_dir, now, home=_host_metrics_home()),
        "tmux_servers": _collect_tmux_servers(),
        "pulse_sink_inputs": _collect_pulse_sink_inputs(),
        "pulse_source_outputs": _collect_pulse_source_outputs(),
        "encoder": _collect_encoder(_program_state_dir(), soren, now),
        "corner_bgm": corner_bgm,
        "resolver_daemon": _collect_resolver_daemon(),
        "nethack_history": _collect_nethack_history(_program_state_dir(), now),
        "nethack_xlog": _collect_nethack_xlog(now),
        "nethack_agent": _collect_nethack_agent_log(_program_state_dir(), now),
        "soren_bridge_log": _collect_soren_bridge_log(soren, now),
        "nethack_manual_log": _collect_nethack_manual_log(_program_state_dir(), now),
        "nethack_boundary": _collect_nethack_boundary(_program_state_dir(), now),
        "runtime_presentation": _collect_runtime_presentation(_program_state_dir(), now),
        "program_admission_evidence": _collect_program_admission_evidence(
            _program_state_dir(), soren, now),
        "nethack_rotation_evidence": _collect_nethack_rotation_evidence(
            _program_state_dir(), now, player=_nethack_evidence_player()),
        "nethack_panes": _collect_nethack_panes(_program_state_dir(), now),
        "nethack_tiles": _collect_nethack_tiles(_program_state_dir(), now),
        "market_paper": _collect_market_paper(_program_state_dir(), now),
        "webui": _collect_webui(),
        "cpu_profile": _collect_cpu_profile(now),
        "browser_processes": _collect_browser_processes(),
        "audio_priority": _collect_audio_priority(),
        "audio_gaps": _collect_audio_gaps(now),
        "shared_runtime_pids": _collect_shared_runtime_pids(soren),
        "storage_breakdown": _collect_storage_breakdown(
            soren, PROD_ROOT, run_soren_live=_program_state_dir()
        ),
        "storage_reclaim_staged": _collect_storage_reclaim_staged(now),
        "opencode_session_attribution": _collect_opencode_session_attribution(
            Path(soren).parent / ".local" / "share" / "opencode" / "opencode.db",
            now,
        ),
        "opencode_retention": opencode_retention,
        "soren_deadline_audit": _collect_soren_deadline_audit(soren, now),
        "opencode_session_file": _collect_opencode_session_file(soren, now),
        "storage_artifacts": _collect_tmp_shared_objects(now),
        "soren91_drop_profile": _collect_soren91_drop_profile(soren),
        "cc_translation_adapter": _collect_cc_translation_adapter(),
    }
    text = _diagnostics_budget(payload)
    # Per-section byte accounting (#3341): measured on the post-budget payload
    # and injected under ``meta`` (a _HARD_KEEP section), so it is excluded
    # from the budget target by construction rather than competing with
    # evidence for bytes. Re-serialize with the same compact separators the
    # budget path emits. Only the gateway's hard ceiling is re-checked: the
    # production envelope legitimately sits above the softer MAX_JSON_BYTES,
    # and dropping the accounting there would blank the measurement the Phase
    # 0 issue exists to collect. If the injection itself pushes the envelope
    # past the hard ceiling -- only possible within a few hundred bytes of it
    # -- the accounting is dropped instead of failing the whole operation.
    # ``meta`` is built as a dict in this collector. If that contract ever
    # changes, skip optional accounting rather than breaking diagnostics output.
    if isinstance(payload.get("meta"), dict):
        payload["meta"]["section_bytes"] = _compute_section_bytes(payload)
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))
        if len(text.encode("utf-8")) > HARD_JSON_BYTES:
            del payload["meta"]["section_bytes"]
            text = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                              separators=(",", ":"))
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
