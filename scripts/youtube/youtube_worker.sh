#!/bin/bash
# scripts/youtube/youtube_worker.sh - YouTube Live Chat の受信とコメント生成を担当する foreground worker
#
# 責務:
#   1. YouTube chat helper の poll/fetch 呼び出し
#   2. コメント生成 (generate_comment_response youtube)
#
# 起動: SOREN_ROOT=/home/ubuntu/soren YOUTUBE_CHAT_ENABLED=1 ./scripts/youtube/youtube_worker.sh
# 停止: touch tmp/stop  or  kill <PID>  or  Ctrl+C

set -o pipefail

_YOUTUBE_WORKER_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCICH_ROOT="${DOCICH_ROOT:-$(cd "$_YOUTUBE_WORKER_SCRIPT_DIR/../.." && pwd)}"
SOREN_ROOT="${SOREN_ROOT:-$PWD}"
if [ ! -d "$SOREN_ROOT" ]; then
	echo "[youtube_worker] SOREN_ROOT がありません: $SOREN_ROOT" >&2
	exit 78
fi
cd "$SOREN_ROOT" || {
	echo "[youtube_worker] SOREN_ROOT に移動できません: $SOREN_ROOT" >&2
	exit 78
}
# 相対パスで渡されても、cd 後の runtime root 参照が二重解決されないよう絶対化する。
SOREN_ROOT="$PWD"
export SOREN_ROOT

[ -f .env ] && set -a && . ./.env && set +a
if [ ! -r "$SOREN_ROOT/eloop_lib.sh" ]; then
	echo "[youtube_worker] eloop_lib.sh を読めません: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
if ! source "$SOREN_ROOT/eloop_lib.sh"; then
	echo "[youtube_worker] eloop_lib.sh の読込に失敗しました: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
source "$DOCICH_ROOT/lib/poll_wait.sh" 2>/dev/null || source ./lib/poll_wait.sh 2>/dev/null || docich_poll_sleep() { sleep "${1:-1}" 2>/dev/null || true; }
declare -F docich_poll_trap >/dev/null 2>&1 || docich_poll_trap() { "$@"; }
# docich#4144: change-gated reload helpers; without them reload every tick as before.
declare -F docich_reload_due >/dev/null 2>&1 || docich_reload_due() { return 0; }
declare -F docich_reload_mark >/dev/null 2>&1 || docich_reload_mark() { return 0; }
declare -F docich_reload_retry >/dev/null 2>&1 || docich_reload_retry() { return 0; }

WORKER_NAME="youtube_worker"
YOUTUBE_CHAT_SCRIPT="${YOUTUBE_CHAT_SCRIPT:-$DOCICH_ROOT/youtube_chat.sh}"
PID_FILE="tmp/state/${WORKER_NAME}.pid"
RELOAD_STAMP_FILE="tmp/state/${WORKER_NAME}.reload_stamp"
POLL_INTERVAL="${YOUTUBE_CHAT_POLL_INTERVAL_SEC:-10}"
TMP_MARKERS_DIR="${TMP_MARKERS_DIR:-tmp/markers}"
TMP_DEBUG_DIR="${TMP_DEBUG_DIR:-tmp/debug}"

_STOPPED=0
_RELOAD_REQUESTED=0
_HEARTBEAT_PID=""

_log() {
	echo "[${WORKER_NAME} $(date '+%H:%M:%S')] $*"
}

_pid_alive() {
	local pid="${1:-}" err=""
	case "$pid" in
	''|*[!0-9]*) return 1 ;;
	esac
	err=$( { kill -0 "$pid" >/dev/null; } 2>&1 ) && return 0
	case "$err" in
	*"operation not permitted"*|*"Operation not permitted"*) return 0 ;;
	esac
	return 1
}

_cleanup() {
	[ "$_STOPPED" -eq 1 ] && return
	_STOPPED=1
	local active_pid=""
	active_pid=$(cat "$PID_FILE" 2>/dev/null || true)
	if [ "$active_pid" != "$$" ]; then
		_log "cleanup skipped: pidfile owner is ${active_pid:-none} (self=$$)"
		return 0
	fi
	if [ -n "$_HEARTBEAT_PID" ]; then
		kill "$_HEARTBEAT_PID" 2>/dev/null || true
	fi
	_kill_comment_gen 2>/dev/null || true
	rm -f "$PID_FILE"
	_log "停止完了"
}

_handle_signal() {
	_cleanup
	trap - EXIT
	exit 130
}

_request_reload() {
	_RELOAD_REQUESTED=1
	_log "reload requested (signal=$1)"
}

_reload_runtime() {
	[ "$_RELOAD_REQUESTED" -eq 1 ] || return 0
	_RELOAD_REQUESTED=0
	if [ -f .env ]; then
		set -a
		. ./.env
		set +a
	fi
	if source ./eloop_lib.sh 2>/dev/null; then
		POLL_INTERVAL="${YOUTUBE_CHAT_POLL_INTERVAL_SEC:-$POLL_INTERVAL}"
		TMP_MARKERS_DIR="${TMP_MARKERS_DIR:-tmp/markers}"
		TMP_DEBUG_DIR="${TMP_DEBUG_DIR:-tmp/debug}"
		mkdir -p "$TMP_MARKERS_DIR" "$TMP_DEBUG_DIR" 2>/dev/null || true
		_log "reload complete (interval=${POLL_INTERVAL}s)"
	else
		_log "WARNING: reload failed; keeping previous runtime"
	fi
}

trap '_cleanup' EXIT
trap 'docich_poll_trap _handle_signal' INT TERM
trap 'docich_poll_trap _request_reload HUP' HUP
trap 'docich_poll_trap _request_reload USR1' USR1

if [ "${YOUTUBE_CHAT_ENABLED:-0}" != "1" ]; then
	_log "disabled (set YOUTUBE_CHAT_ENABLED=1)"
	exit 0
fi

if [ -f "$PID_FILE" ]; then
	old_pid=$(cat "$PID_FILE" 2>/dev/null)
	# The supervisor records our PID before we get here; that is not a rival.
	if [ "$old_pid" != "$$" ] && _pid_alive "$old_pid"; then
		_log "already running (PID=$old_pid) -> no-op"
		exit 0
	fi
	rm -f "$PID_FILE"
fi
mkdir -p "$(dirname "$PID_FILE")" "$TMP_MARKERS_DIR" "$TMP_DEBUG_DIR" tmp/.youtube_chat 2>/dev/null || true
echo $$ >"$PID_FILE"
(
	# $$ stays the worker PID in this subshell. Exit once the worker dies: an
	# orphan has the worker's cmdline, so the supervisor would adopt it and
	# never restart the real worker.
	while kill -0 "$$" 2>/dev/null; do
		echo $$ >"$PID_FILE" 2>/dev/null || true
		# #970: forkless pid-file heartbeat (no per-interval `/bin/sleep`).
		docich_poll_sleep "${WORKER_PID_HEARTBEAT_INTERVAL:-5}"
	done
) &
_HEARTBEAT_PID=$!

_is_comment_gen_running() {
	local gen_pidfile="tmp/.twitch_chat/comment_gen.pid"
	[ -f "$gen_pidfile" ] || return 1
	local gen_pid
	gen_pid=$(cat "$gen_pidfile" 2>/dev/null)
	gen_pid="${gen_pid%%|*}"
	case "$gen_pid" in
	''|*[!0-9]*) return 1 ;;
	esac
	kill -0 "$gen_pid" 2>/dev/null
}

_sleep_for_poll_interval() {
	local interval="$1"
	case "$interval" in
	''|*[!0-9]*) interval="$POLL_INTERVAL" ;;
	esac
	[ "$interval" -lt 2 ] 2>/dev/null && interval=2
	local remaining="$interval"
	while [ "${remaining:-0}" -gt 0 ]; do
		[ -f tmp/stop ] && return 0
		docich_poll_sleep 1
		remaining=$((remaining - 1))
	done
}

# --- pause gate (durable operator stop via tmp/state/<name>.paused) ---
_worker_is_paused() { [ -f "tmp/state/${WORKER_NAME}.paused" ]; }
_park_while_paused() {
	# Idle quietly while the pause marker exists (no YouTube poll/replies).
	# Process stays alive so the supervisor keeps adopting it (no respawn storm).
	# Auto-resumes when the marker is removed. Returns 1 if tmp/stop appeared.
	_worker_is_paused || return 0
	_log "paused (tmp/state/${WORKER_NAME}.paused) → アイドル待機 (作業停止・マーカー削除で自動再開)"
	while _worker_is_paused; do
		[ -f tmp/stop ] && return 1
		echo $$ >"$PID_FILE" 2>/dev/null || true
		_reload_runtime 2>/dev/null || true
		sleep "${WORKER_PAUSE_POLL_SEC:-10}"
	done
	_log "resumed (marker removed) → 通常運転に復帰"
	return 0
}

if [ ! -r "$YOUTUBE_CHAT_SCRIPT" ]; then
	_log "chat helper implementation を読めません: $YOUTUBE_CHAT_SCRIPT"
	exit 78
fi

_log "起動 (PID=$$, interval=${POLL_INTERVAL}s)"

while true; do
	echo $$ >"$PID_FILE" 2>/dev/null || true
	_reload_runtime
	if [ -f tmp/stop ]; then
		_log "stop ファイル検出 → 終了"
		break
	fi

	# pause gate (durable operator stop): idle without doing work
	_park_while_paused || break

	# eloop_lib.sh を再読み込み (設定変更の反映)。docich#4144: 読み込む
	# ファイルが変わった時か WORKER_RELOAD_MAX_AGE_SEC 経過時だけ行う。
	if docich_reload_due "$RELOAD_STAMP_FILE"; then
		docich_reload_mark "$RELOAD_STAMP_FILE" || true
		if [ -f .env ]; then
			set -a
			. ./.env
			set +a
		fi
		if ! source ./eloop_lib.sh 2>/dev/null; then
			docich_reload_retry
			_log "WARNING: eloop_lib.sh の再読込に失敗 (前回定義で継続)"
		fi
	fi
	if [ "${YOUTUBE_CHAT_ENABLED:-0}" != "1" ]; then
		_log "disabled by env → 終了"
		break
	fi

	"$YOUTUBE_CHAT_SCRIPT" poll 2>/dev/null || true
	if _is_comment_gen_running; then
		"$YOUTUBE_CHAT_SCRIPT" fetch 2>/dev/null || true
	else
		generate_comment_response youtube 2>/dev/null || true
	fi
	[ -x ./codex_bug_dispatcher.sh ] && ./codex_bug_dispatcher.sh kick >/dev/null 2>&1 || true

	interval="$POLL_INTERVAL"
	if [ -f tmp/.youtube_chat/poll_interval_sec ]; then
		interval=$(cat tmp/.youtube_chat/poll_interval_sec 2>/dev/null || echo "$POLL_INTERVAL")
	fi
	if [ "${interval:-0}" -lt "${POLL_INTERVAL:-10}" ] 2>/dev/null; then
		interval="$POLL_INTERVAL"
	fi
	_sleep_for_poll_interval "$interval"
done

exit 0
