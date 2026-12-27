#!/usr/bin/env bash
# system_progress_report.sh - queue a Codex/system-improvement progress report for audio_worker.
#
# Usage:
#   ./system_progress_report.sh "短い進捗本文"
#
# Runtime .env, the comment audio queue, logs, and overlay state belong to the
# caller's game runtime. Delegation shims export SOREN_ROOT so those effects do
# not move into this canonical checkout.

set -euo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "system_progress_report: canonical script path unavailable" >&2
	exit 78
}
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "system_progress_report: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || {
	echo "system_progress_report: SOREN_ROOT unavailable" >&2
	exit 78
}

[ -f .env ] && set -a && . ./.env && set +a

message="${1:-}"
if [ -z "$message" ]; then
	echo "usage: $0 \"progress message\"" >&2
	exit 2
fi

QUEUE_HELPER="$SCRIPT_DIR/lib/outbound_queue.sh"
[ -r "$QUEUE_HELPER" ] || {
	echo "system_progress_report: outbound queue helper unavailable" >&2
	exit 78
}
# shellcheck source=/dev/null
source "$QUEUE_HELPER"

text="$message"
enqueue_audio_text "$text" "system_progress" "${SYSTEM_PROGRESS_AUDIO_SPEAKER:-${SOREN91_VOICEVOX_SPEAKER:-46}}" || exit 1

if [ -x "$RUNTIME_ROOT/overlay_notify.sh" ]; then
	"$RUNTIME_ROOT/overlay_notify.sh" system "システム改善進捗" "$message" "info" >/dev/null 2>&1 || true
fi

printf '%s\n' "$text"
