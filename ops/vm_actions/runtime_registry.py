#!/usr/bin/env python3
"""Single source of truth for production runtime diagnostics coverage.

This registry describes the soviet_now workers, queue lanes, and diagnostic
constants that the read-only VM diagnostics collector
(ops/vm_actions/collect_diagnostics.py) understands. It exists so a new
worker / queue lane / provider does not silently fall out of diagnostics:
the collector discovers live state by scanning, and CI checks this registry
against start_all.sh (worker names, pid-file mapping, process patterns).

Conventions mirrored from soviet_now start_all.sh (do not drift them here
without updating the collector and the CI check):
  - default pid file: tmp/state/<name>.pid holding a plain PID
  - soren_loop: tmp/.soren_loop.lock/pid
  - soviet_watchdog: tmp/state/.soviet_watchdog.lock/owner (first int token)
  - pause marker (honored generically by the supervisor): tmp/state/<name>.paused
  - default AI queue stale age: AI_GENERATION_QUEUE_STALE_SEC=900
"""

# Required workers: the base pipeline production always runs. A required
# worker that is stopped (and not intentionally paused) is critical.
# Conditional workers (stream backend, overlays, watchdogs, extra chats)
# are optional: their absence is reported but never critical.
# (name, required, category, pid_relpath or None for the default convention,
#  special pid-file kind: "pid" | "owner")
WORKERS = (
    ("soren_loop", True, "loop", "tmp/.soren_loop.lock/pid", "pid"),
    ("improve_daemon", True, "improvement", None, "pid"),
    ("chat_worker", True, "chat", None, "pid"),
    ("youtube_worker", False, "chat", None, "pid"),
    ("kick_worker", False, "chat", None, "pid"),
    ("audio_worker", True, "audio", None, "pid"),
    ("deadline_monitor", True, "monitor", None, "pid"),
    ("radio_worker", True, "radio", None, "pid"),
    ("prediction_worker", True, "prediction", None, "pid"),
    ("poll_worker", False, "chat", None, "pid"),
    ("goal_worker", False, "chat", None, "pid"),
    ("soviet_watchdog", False, "monitor", "tmp/state/.soviet_watchdog.lock/owner", "owner"),
    ("status_overlay_watch", False, "overlay", None, "pid"),
    ("show_status_overlay_watch", False, "overlay", None, "pid"),
    ("soren_overlay_watch", False, "overlay", None, "pid"),
    ("stream_noon_audit", False, "stream", None, "pid"),
    ("youtube_broadcast_guard", False, "stream", None, "pid"),
)

# Well-known AI generation lanes (see _ai_queue_lock_scope in lib/ai_generate.sh).
# Live lanes are discovered by scanning tmp/state/.ai_generation_locks, so new
# lanes never need a registry edit to be observed; this list only guarantees
# the historic lanes keep working.
KNOWN_LANES = ("radio", "comment", "corner", "improve", "local")

# Scheduler metadata directory suffixes that are not execution lanes. This
# includes owner guards and the priority scheduler's pending-request container.
LANE_GUARD_SUFFIXES = (".owner_guard.lock", ".owner_guard.d", ".pending")

# Pid files owned by the supervision infrastructure itself (not workers).
# Never reported as unregistered; liveness is still recorded in details.
KNOWN_INFRA_PIDFILES = ("tmp/state/start_all.pid",)

# Separately supervised common-corner music; it is not a start_all worker and
# shares no AI queue. Missing playback is normal outside eligible corners.
CORNER_BGM = {
    # ``unit`` remains the safe legacy default for existing consumers. Owner-aware
    # diagnostics use ``units`` plus docich.bgm_owner.resolve_unit().
    "unit": "soren-bgm.service",
    "units": ("soren-bgm.service", "docich-bgm.service"),
    "state_file": "tmp/state/bgm_worker.json",
    "diagnostics_key": "corner_bgm",
    "heartbeat_max_age_sec": 90,
    "queue_lane": None,
}

# Explicit bounded operator operation; absence is normal, no AI queue or
# automatic scheduling. The presenter uses the ordinary generation tmux tags.
EXTERNAL_VIDEO = {
    "receiver_file": "external_video_receiver.json",
    "corner_file": "external_video_corner.json",
    "module": "docich.external_video_corner",
    "diagnostics_key": "corners.external_video",
    "queue_lane": None,
    "frame_max_age_sec": 10,
    # Upper bound for the projected frame age; keeps the value a small int even
    # when the receiver has been stopped for days.
    "frame_age_max_sec": 604800,
}

# Encoder heartbeat sources. TwiCa's common adapter writes ``pipeline.json``
# only while it owns the output; Soren's direct_stream writes its own ffmpeg
# progress record. Both are optional and absence is normal on the other path.
# The collector copies fixed numeric/enum keys only -- the source records also
# carry stream configuration and the reconnect channel name.
ENCODER = {
    "twica_subpath": "twica-common/pipeline.json",
    "twica_stale_sec": 5,
    "direct_stream_subpath": "tmp/state/direct_stream/status.json",
    "direct_stream_stale_sec": 15,
    "schema_version": 1,
}

# Diagnostics window for AI telemetry aggregation (seconds).
DIAG_WINDOW_SEC = 900

# Lock older than this with a dead owner (or unparsable owner) is suspected stale.
# Mirrors the AI_GENERATION_QUEUE_STALE_SEC=900 default. Observation only:
# the collector never removes locks.
QUEUE_STALE_SEC = 900

# Freshness bound for the supervisor-written duplicates report.
DUPLICATES_FRESH_SEC = 600

# Output bounds. The collector needs enough room for one 24 KiB manual
# Soren91 evidence chunk after base64/JSON expansion; the gateway still applies
# the stricter outer 64 KiB sanitized-JSON cap after adding its own metadata.
MAX_RECENT_EVENTS = 20
MAX_ERROR_PREVIEW_LEN = 200
MAX_COMPONENTS = 10
MAX_UNREGISTERED = 50
MAX_JSON_BYTES = 36 * 1024
MAX_JSONL_SCAN_LINES = 20000
MAX_JSONL_SCAN_BYTES = 8 * 1024 * 1024

# Key substrings that must never appear as emitted keys/values. Mirrors the
# SECRET_SUBSTRINGS convention in src/docich/webui.py (case-insensitive).
REDACT_KEY_SUBSTRINGS = (
    "API_KEY",
    "TOKEN",
    "SECRET",
    "STREAM_KEY",
    "PASSWORD",
    "AUTHORIZATION",
    "COOKIE",
    "PRIVATE_KEY",
)


def worker_names():
    return tuple(name for name, _required, _category, _pid, _kind in WORKERS)


def required_workers():
    return tuple(name for name, required, _category, _pid, _kind in WORKERS if required)


def worker_entry(name):
    for entry in WORKERS:
        if entry[0] == name:
            return entry
    return None


def default_pid_relpath(name):
    return f"tmp/state/{name}.pid"

# Maintenance is a oneshot, not a supervised game worker or queue consumer.
OPENCODE_RETENTION_TIMER = "docich-opencode-retention.timer"
OPENCODE_RETENTION_MAX_AGE_SEC = 3 * 3600

# Game-owned, bounded oneshot. It has no supervisor PID file and is expected
# to be absent between verified facts. Health is its generation-bound journal,
# not the required/optional supervised-worker liveness rule above.
HANJUKU_SCENE_ONESHOT = {
    "game": "hanjuku-hero",
    "module": "docich.hanjuku_scene_worker",
    "producer_file": "hanjuku_scene.json",
    "worker_file": "hanjuku_scene_worker.json",
    "lock_file": "hanjuku_scene_worker.lock",
    "log_file": "hanjuku_scene_commentary.jsonl",
    "diagnostics_key": "corners.retro_corner.scene_narration",
    "queue_lane": "radio",
}

# Corner-owned, bounded periodic recap. It is not part of the input bot and is
# absent between requests; its own state/result/log files are the evidence.
HANJUKU_PERIODIC_ONESHOT = {
    "game": "hanjuku-hero",
    "module": "docich.hanjuku_periodic_worker",
    "request_file": "hanjuku_periodic_request.json",
    "state_file": "hanjuku_periodic.json",
    "result_file": "hanjuku_periodic_result.json",
    "lock_file": "hanjuku_periodic.lock",
    "log_file": "hanjuku_periodic_commentary.jsonl",
    "queue_lane": "radio",
}

# Read-only per-runtime evidence file, not a worker, lock or queue: the current
# Hanjuku runtime's own bounded decision tail. It exists so a corner that keeps
# answering with the same input (no chart-counter movement, no stall while the
# cursor blinks) is observable without an ad-hoc owner shell.
HANJUKU_DECISION_EVIDENCE = {
    "game": "hanjuku-hero",
    "module": "brains.hanjuku.bot",
    "log_file": "hanjuku_decisions.jsonl",
    "diagnostics_key": "corners.retro_corner.decision_plans",
    "queue_lane": None,
}

# Opt-in runtime-owned game pane. It replaces a structurally verified existing
# video-only ffplay through a physical child of the existing game window.
HANJUKU_PROJECTION_RECOVERY = {
    "game": "hanjuku-hero",
    "module": "docich.presentation_recovery",
    "role": "game",
    "receipt_file": "presentation_recovery.json",
    "diagnostics_key": "hanjuku_projection_recovery",
    "queue_lane": None,
}
