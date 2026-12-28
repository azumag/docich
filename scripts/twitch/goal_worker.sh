#!/bin/bash
# scripts/twitch/goal_worker.sh - Twitch Creator Goals の監視 worker
#
# 責務:
#   Twitch Creator Goals を監視し、初回の達成境界だけをAIコメント経路へ流す。
#
# 起動: SOREN_ROOT=/home/ubuntu/soren ./scripts/twitch/goal_worker.sh
# 停止: kill <PID> または Ctrl+C

set -o pipefail

_GOAL_WORKER_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCICH_ROOT="${DOCICH_ROOT:-$(cd "$_GOAL_WORKER_SCRIPT_DIR/../.." && pwd)}"
SOREN_ROOT="${SOREN_ROOT:-$PWD}"
if [ ! -d "$SOREN_ROOT" ]; then
	echo "[goal_worker] SOREN_ROOT がありません: $SOREN_ROOT" >&2
	exit 78
fi
cd "$SOREN_ROOT" || {
	echo "[goal_worker] SOREN_ROOT に移動できません: $SOREN_ROOT" >&2
	exit 78
}
if [ ! -r "$DOCICH_ROOT/lib/twitch_goal_monitor.py" ]; then
	echo "[goal_worker] twitch goal monitor がありません: docich delegation target unavailable" >&2
	exit 78
fi
[ -f .env ] && set -a && . ./.env && set +a

WORKER_NAME="goal_worker"
PID_FILE="tmp/state/${WORKER_NAME}.pid"
STATE_FILE="${TWITCH_GOALS_STATE_FILE:-tmp/state/twitch_goals.json}"
RAW_LOG="${TWITCH_CHAT_DIR:-tmp/.twitch_chat}/raw.log"
INTERVAL="${TWITCH_GOALS_POLL_SEC:-60}"
ONCE=0
[ "${1:-}" = "--once" ] && ONCE=1
_STOPPED=0
_RELOAD_REQUESTED=0

_log() { echo "[${WORKER_NAME} $(date '+%H:%M:%S')] $*"; }
_cleanup() {
	[ "$_STOPPED" -eq 1 ] && return
	_STOPPED=1
	[ "$(cat "$PID_FILE" 2>/dev/null || true)" = "$$" ] && rm -f "$PID_FILE"
}
_stop() { _cleanup; trap - EXIT; exit 130; }
_reload() { _RELOAD_REQUESTED=1; }
trap '_cleanup' EXIT
trap '_stop' INT TERM
trap '_reload' HUP USR1

_format_goal_event() {
	python3 -c 'import json,re,sys
d=json.loads(sys.argv[1])
labels={"follower":"フォロワー", "subscription":"サブスクポイント", "subscription_count":"サブスク", "new_subscription":"新規サブスクポイント", "new_subscription_count":"新規サブスク", "new_bit":"Bits", "new_cheerer":"応援者"}
label=labels.get(str(d.get("type", "")), "配信")
desc=re.sub(r"[\\x00-\\x1f`$\\\\{}|;<>&]", "", str(d.get("description", "")))
desc=" ".join(desc.split())[:80]
current=int(d.get("current_amount", 0)); target=int(d.get("target_amount", 0))
name=(f"「{desc}」" if desc else "")
print(f"配信目標: [配信目標達成] {label}目標{name}を{current}/{target}で達成しました。みんなと一緒に一度だけ祝ってください。")' "$1"
}

# .env の現在値を1つ読む（値は出力しない呼び出し側で使う）。Twitch トークンは
# 定期自動更新で .env 側が差し替わるため、起動時に読んだ値を使い続けない。
_env_file_value() {
	[ -f .env ] || return 0
	sed -n "s/^\(export \)\{0,1\}$1=//p" .env | tail -n 1 | sed -e "s/^[\"']//" -e "s/[\"']\$//"
}

_poll_once() {
	[ "${TWITCH_GOALS_ENABLED:-0}" = "1" ] || return 0
	[ "${EXPLORE_MODE:-0}" != "1" ] || return 0
	local token
	token="$(_env_file_value TWITCH_GOALS_TOKEN)"
	[ -n "$token" ] || token="$(_env_file_value TWITCH_PREDICTIONS_TOKEN)"
	[ -n "$token" ] || token="${TWITCH_GOALS_TOKEN:-${TWITCH_PREDICTIONS_TOKEN:-}}"
	local client_id="${TWITCH_CLIENT_ID:-}" broadcaster_id="${TWITCH_BROADCASTER_ID:-}"
	if [ -z "$token" ] || [ -z "$client_id" ] || [ -z "$broadcaster_id" ]; then
		_log "SKIP: missing Twitch goals credentials/config"
		return 0
	fi
	token="${token#oauth:}"
	local response events http_code body event line
	response=$(mktemp "tmp/.goal_response.XXXXXXXX") || return 1
	events=$(mktemp "tmp/.goal_events.XXXXXXXX") || { rm -f "$response"; return 1; }
	http_code=$(curl -sS -o "$response" -w '%{http_code}' \
		-H "Authorization: Bearer ${token}" -H "Client-Id: ${client_id}" \
		"https://api.twitch.tv/helix/goals?broadcaster_id=${broadcaster_id}" 2>/dev/null || true)
	if [ "$http_code" != "200" ]; then
		_log "WARN: Twitch goals request failed (HTTP=${http_code:-network})"
		rm -f "$response" "$events"
		return 0
	fi
	if ! python3 "$DOCICH_ROOT/lib/twitch_goal_monitor.py" "$response" "$STATE_FILE" >"$events"; then
		_log "WARN: invalid Twitch goals response"
		rm -f "$response" "$events"
		return 0
	fi
	mkdir -p "$(dirname "$RAW_LOG")"
	while IFS= read -r event; do
		[ -n "$event" ] || continue
		line=$(_format_goal_event "$event") || continue
		printf '%s\n' "$line" >>"$RAW_LOG"
		_log "goal completion queued for AI response"
	done <"$events"
	rm -f "$response" "$events"
}

mkdir -p "$(dirname "$PID_FILE")"
if [ "$ONCE" -eq 0 ]; then
	if [ -f "$PID_FILE" ]; then
		old_pid=$(cat "$PID_FILE" 2>/dev/null || true)
		case "$old_pid" in
			''|*[!0-9]*) ;;
			*)
				# The supervisor records our PID before we get here; that is not a rival.
				if [ "$old_pid" != "$$" ] && kill -0 "$old_pid" 2>/dev/null; then
					_log "already running (PID=$old_pid) -> no-op"
					exit 0
				fi
				;;
		esac
	fi
	echo $$ >"$PID_FILE"
fi

while :; do
	if [ "$_RELOAD_REQUESTED" -eq 1 ]; then
		_RELOAD_REQUESTED=0
		[ -f .env ] && set -a && . ./.env && set +a
		INTERVAL="${TWITCH_GOALS_POLL_SEC:-60}"
		_log "reload complete (interval=${INTERVAL}s enabled=${TWITCH_GOALS_ENABLED:-0})"
	fi
	_poll_once
	[ "$ONCE" -eq 1 ] && break
	sleep "$INTERVAL" & wait $!
done
