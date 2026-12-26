#!/bin/bash
# lib/overlay_notify.sh - canonical native writer for the shared OBS event overlay.
#
# The queue/lock/atomic-write contract lives in src/docich/overlay_queue.py.
# This shell entrypoint preserves the worker-facing command contract: source the
# runtime config, honor broadcast-yield/explore suppression, append one bounded
# event, then prefer the reviewed docich renderer with the Soviet standalone
# renderer only as a rendering fallback.
set -euo pipefail

# 探索モード (EXPLORE_MODE=1) では OBS オーバーレイ通知を行わない
[ "${EXPLORE_MODE:-0}" = "1" ] && exit 0

_overlay_script_dir=$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P) || {
	echo "overlay_notify: canonical script path unavailable" >&2
	exit 78
}
_overlay_runtime_raw="${SOREN_ROOT:-${ELOOP_LIB_DIR:-}}"
if [ -z "$_overlay_runtime_raw" ]; then
	echo "overlay_notify: SOREN_ROOT is required for the runtime overlay state" >&2
	exit 78
fi
SOREN_ROOT=$(cd "$_overlay_runtime_raw" 2>/dev/null && pwd) || {
	echo "overlay_notify: SOREN_ROOT unavailable" >&2
	exit 78
}
export SOREN_ROOT
cd "$SOREN_ROOT" || exit 1

# broadcast yield (ADR 0009 §5.2): バックグラウンド中はオーバーレイ通知を抑制。
# 非活性時は現行どおり動く（既定 OFF）。
if [ -f lib/broadcast_yield.sh ]; then
	# shellcheck source=/dev/null
	source lib/broadcast_yield.sh
	broadcast_yield_suppress_or_exit "overlay_notify"
fi

ELOOP_LIB_DIR="$SOREN_ROOT"
export ELOOP_LIB_DIR
# shellcheck source=/dev/null
source "$SOREN_ROOT/core/config.sh"

_overlay_default_docich_root=$(cd -P "$_overlay_script_dir/.." 2>/dev/null && pwd -P) || {
	echo "overlay_notify: docich root unavailable" >&2
	exit 78
}
_docich_root_raw="${DOCICH_ROOT:-$_overlay_default_docich_root}"
DOCICH_ROOT=$(cd -P "$_docich_root_raw" 2>/dev/null && pwd -P) || {
	echo "overlay_notify: docich root unavailable" >&2
	exit 78
}
export DOCICH_ROOT

category="${1:-worker}"
title="${2:-event}"
body="${3:-}"
level="${4:-info}"

# Fail closed on unknown categories: docich strictly validates this shared
# queue, so one off-list category bricks every future append for all writers
# (2026-09-10 production incident with category='improve'). Keep in sync with
# docich OVERLAY_CATEGORIES.
case "$category" in
game | worker | chat | radio | prediction | rollback | system | deadline) ;;
*)
	echo "overlay_notify: unknown category '$category' (event not queued)" >&2
	exit 2
	;;
esac

mkdir -p "$(dirname "$EVENT_OVERLAY_EVENTS_FILE")" "$(dirname "$EVENT_OVERLAY_HTML_FILE")" 2>/dev/null || true

EVENT_OVERLAY_EVENTS_FILE="$EVENT_OVERLAY_EVENTS_FILE" \
EVENT_OVERLAY_KEEP_EVENTS="$EVENT_OVERLAY_KEEP_EVENTS" \
python3 - "$DOCICH_ROOT" "$SOREN_ROOT" "$category" "$title" "$body" "$level" <<'PY'
import sys
from pathlib import Path

docich_root = Path(sys.argv[1])
soren_root = Path(sys.argv[2])
category, title, body, level = sys.argv[3:7]
sys.path.insert(0, str(docich_root / "src"))
try:
    from docich.overlay_queue import OverlayQueueError, append_event
except Exception as exc:
    print(f"overlay_notify: docich overlay queue unavailable ({type(exc).__name__})", file=sys.stderr)
    raise SystemExit(78)
try:
    append_event(
        soren_root,
        {"category": category, "title": title[:120], "body": body[:500], "level": level[:20]},
        regenerate=False,
        # The historical shell writer appended every invocation, even when the
        # same text arrived twice in one second. Keep that command contract;
        # exact-row dedup remains the default for Python producers.
        dedupe_exact=False,
    )
except OverlayQueueError as exc:
    print(f"overlay_notify: {exc}", file=sys.stderr)
    raise SystemExit(1)
except Exception as exc:
    print(f"overlay_notify: queue append failed ({type(exc).__name__})", file=sys.stderr)
    raise SystemExit(1)
PY

# Event presentation belongs to docich. Keep the standalone Soviet renderer
# as a fallback until the live VM and its read-only overlay sources are verified.
# The queue append above runs exactly once; fallback retries only HTML rendering.
legacy_renderer="$SOREN_ROOT/generate_event_overlay.py"
docich_renderer="$DOCICH_ROOT/src/docich/broadcast_event_overlay.py"

render_event_overlay() {
	EVENT_OVERLAY_STATE_BASE="$SOREN_ROOT" \
	EVENT_OVERLAY_COMMENT_GEN_STATE="$COMMENT_GEN_STATE_FILE" \
	EVENT_OVERLAY_RADIO_STATE="$RADIO_STATE_FILE" \
	python3 "$1" \
		"$EVENT_OVERLAY_EVENTS_FILE" \
		"$EVENT_OVERLAY_HTML_FILE" \
		"$EVENT_OVERLAY_KEEP_EVENTS" \
		"$EVENT_OVERLAY_VISIBLE_SEC" \
		"$CODEX_WORK_OVERLAY_STATE_FILE"
}

if [ -f "$docich_renderer" ]; then
	if ! render_event_overlay "$docich_renderer"; then
		echo "overlay_notify: docich renderer failed; falling back to legacy" >&2
		render_event_overlay "$legacy_renderer"
	fi
else
	render_event_overlay "$legacy_renderer"
fi
