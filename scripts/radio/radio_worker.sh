#!/bin/bash
# scripts/radio/radio_worker.sh - ラジオ生成スケジュールの foreground worker
#
# 責務:
#   1. ゲーム進行 (game_count.txt) を監視し、新しい試合開始を検知
#   2. schedule_nonessential_audio_jobs() を呼んでラジオ生成をトリガー
#   3. 時刻ベースのコーナーも同関数が内部で処理する
#
# 生成されたラジオ本文は deferred radio queue に積まれ、
# audio_worker が再生する。
#
# 起動: SOREN_ROOT=/home/ubuntu/soren ./scripts/radio/radio_worker.sh
# 停止: touch tmp/stop  or  kill <PID>  or  Ctrl+C

set -o pipefail

_RADIO_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SOREN_ROOT="${SOREN_ROOT:-$PWD}"
if [ ! -d "$SOREN_ROOT" ]; then
	echo "[radio_worker] SOREN_ROOT がありません: $SOREN_ROOT" >&2
	exit 78
fi
cd "$SOREN_ROOT" || {
	echo "[radio_worker] SOREN_ROOT に移動できません: $SOREN_ROOT" >&2
	exit 78
}
# 相対パスで渡されても、以降の "$SOREN_ROOT/..." 参照が cd 後に二重解決されないよう絶対化する。
SOREN_ROOT="$PWD"
SCRIPT_DIR="$SOREN_ROOT"

# --- ログ出力 ---
# supervisor 起動時は start_all.sh が logs/radio_worker.log へ標準出力を保存する。
# ここで process substitution tee を使うと macOS/Codex sandbox の /dev/fd 制限で
# duplicate 起動の即時終了時に "Operation not permitted" が出るため、worker 側では
# 標準出力を差し替えない。
mkdir -p tmp 2>/dev/null || true

# --- 環境変数読み込み ---
[ -f .env ] && set -a && . ./.env && set +a

# --- 共通ライブラリ ---
# lib/background_priority.sh は docich に無い soren 側の任意依存。
# 欠けても起動を止めず、関数が定義されているときだけ呼ぶ。
if [ -r "$SOREN_ROOT/lib/background_priority.sh" ]; then
	source "$SOREN_ROOT/lib/background_priority.sh" || true
fi
if declare -F soren_background_priority >/dev/null 2>&1; then
	soren_background_priority || true
fi

if [ ! -r "$SOREN_ROOT/eloop_lib.sh" ]; then
	echo "[radio_worker] eloop_lib.sh を読めません: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
if ! source "$SOREN_ROOT/eloop_lib.sh"; then
	echo "[radio_worker] eloop_lib.sh の読込に失敗しました: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
source "$_RADIO_DOCICH_ROOT/lib/poll_wait.sh" 2>/dev/null || source ./lib/poll_wait.sh 2>/dev/null || docich_poll_sleep() { sleep "${1:-1}" 2>/dev/null || true; }
declare -F docich_poll_trap >/dev/null 2>&1 || docich_poll_trap() { "$@"; }

WORKER_NAME="radio_worker"
PID_FILE="tmp/state/${WORKER_NAME}.pid"
POLL_INTERVAL="${RADIO_WORKER_INTERVAL:-10}"

# docich production deploy は /home/ubuntu/soren へ reviewed submodule の変更
# ファイルを projection するが、live checkout 自身の git HEAD は動かさない。
# HEAD だけを監視すると長寿命 worker が新しい ai_generate/policy を source せず、
# deploy 後も古い timeout/provider policy を使い続ける。eloop_lib.sh が読み込む
# runtime shell 群の内容 signature も監視し、projection-only 更新を検知する。
_runtime_source_signature() {
	local dir file digest LC_ALL=C
	local -a files=(eloop_lib.sh)
	# Bash pathname expansion is already locale-sorted. Avoid spawning
	# find+sort for every directory on each refresh scan; symlinks stay excluded
	# to preserve the existing content-signature contract.
	# PR 14 以降、soren の broadcast/radio_*.sh は docich 正典への委譲
	# ラッパーになり内容が変わらない。長寿命 worker が docich 側の変更
	# （ラジオ本体と共有 lib）を検知できるよう、docich 側も署名に含める。
	for dir in core lib broadcast strategy \
		"$_RADIO_DOCICH_ROOT/scripts/radio" "$_RADIO_DOCICH_ROOT/lib"; do
		[ -d "$dir" ] || continue
		for file in "$dir"/*.sh; do
			[ -f "$file" ] && [ ! -L "$file" ] || continue
			files+=("$file")
		done
	done
	digest="$({
		# Keep paths in the signature even if a file disappears during the scan.
		# Batch all content checks into one process instead of forking per file.
		printf '%s\0' "${files[@]}"
		cksum "${files[@]}" 2>/dev/null || printf '%s\n' 'missing'
	} | cksum)"
	# Avoid a trailing awk process; cksum output is two numeric fields plus '-'.
	set -- $digest
	printf '%s:%s\n' "${1:-0}" "${2:-0}"
}

_STOPPED=0
_RELOAD_REQUESTED=0
_HEARTBEAT_PID=""
_TERMINATED_BACKGROUND_JOB_COUNT=0
_LAST_GAME_NUM=""
_LAST_SCHEDULER_RUN_FILE="tmp/state/.last_scheduler_run"
# 実行間隔制御に使う上のファイルとは別に、game開始・時刻ベースのどちらでも
# schedule_nonessential_audio_jobs へ進んだ最後の時刻だけを記録する。
# diagnostics はこちらを読む。game開始が続いても時刻ベース実行の有無へ
# 影響しないよう、間隔制御ファイルの意味は変えない。
_LAST_SCHEDULER_INVOCATION_FILE="tmp/state/.last_scheduler_invocation"
_SCHEDULER_INTERVAL_SEC="${RADIO_WORKER_SCHEDULER_INTERVAL:-300}" # 5分ごとに時刻ベース実行
_RUNTIME_SOURCE_HEAD="$(git rev-parse HEAD 2>/dev/null || true)"
_RUNTIME_SOURCE_SIGNATURE="$(_runtime_source_signature)"
_RUNTIME_SOURCE_CHECK_INTERVAL="${RADIO_WORKER_RUNTIME_SOURCE_CHECK_INTERVAL:-60}"
_RUNTIME_SOURCE_LAST_CHECK_SECONDS="$SECONDS"
_STOP_POLL_SLICE_SEC="${RADIO_WORKER_STOP_POLL_SEC:-5}"

_read_first_line_into() {
	local _target="$1" _path="$2" _fallback="${3:-}" _value=""
	_value="$_fallback"
	if [ -r "$_path" ]; then
		IFS= read -r _value <"$_path" || true
		[ -n "$_value" ] || _value="$_fallback"
	fi
	printf -v "$_target" '%s' "$_value"
}

_epoch_now_into() {
	local _target="$1" _value=""
	if [ "${BASH_VERSINFO[0]:-0}" -ge 4 ]; then
		printf -v _value '%(%s)T' -1
	else
		_value="$(date +%s)"
	fi
	printf -v "$_target" '%s' "$_value"
}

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

# 独立 worker: soren_loop の状態は一切参照しない。停止は tmp/stop か自プロセスへのシグナルのみ。
_DIAG_LOG="tmp/radio_worker_shutdown.log"
_LAST_SIGNAL=""

_dump_diag() {
	local cause="$1"
	{
		echo "===== $(date '+%F %T') shutdown ====="
		echo "cause:       $cause"
		echo "pid:         $$ (BASHPID=${BASHPID:-?})"
		echo "ppid:        $PPID"
		echo "last_cmd:    $BASH_COMMAND"
		echo "FUNCNAME:    ${FUNCNAME[*]}"
		echo "BASH_SOURCE: ${BASH_SOURCE[*]}"
		echo "BASH_LINENO: ${BASH_LINENO[*]}"
		echo "ps -p $$:"
		ps -p $$ -o pid,ppid,stat,etime,command 2>/dev/null
		echo
	} >>"$_DIAG_LOG" 2>&1 || true
}

# ラジオ生成は scheduler -> timed-corner wrapper -> AI command のように
# 複数段のバックグラウンドプロセスを作る。直下の jobs だけを止めると孫以下が
# 古いモデルチェーンを保持したまま残り、reload 後も旧providerを呼び続ける。
_job_tree_pids() {
	local parent_pid="${1:-}" child_pid
	case "$parent_pid" in
	'' | *[!0-9]*) return 0 ;;
	esac
	for child_pid in $(pgrep -P "$parent_pid" 2>/dev/null || true); do
		_job_tree_pids "$child_pid"
	done
	printf '%s\n' "$parent_pid"
}

_terminate_background_jobs() {
	local include_heartbeat="${1:-0}" root_pid pid pids="" count=0
	_TERMINATED_BACKGROUND_JOB_COUNT=0
	for root_pid in $(jobs -p); do
		if [ "$include_heartbeat" != "1" ] && [ -n "$_HEARTBEAT_PID" ] && [ "$root_pid" = "$_HEARTBEAT_PID" ]; then
			continue
		fi
		pids="$pids $(_job_tree_pids "$root_pid")"
	done
	for pid in $pids; do
		kill -TERM "$pid" 2>/dev/null || true
		count=$((count + 1))
	done
	_TERMINATED_BACKGROUND_JOB_COUNT="$count"
	[ "$count" -gt 0 ] || return 0
	sleep 1
	for pid in $pids; do
		kill -0 "$pid" 2>/dev/null && kill -KILL "$pid" 2>/dev/null || true
	done
}

_cleanup() {
	[ "$_STOPPED" -eq 1 ] && return
	_STOPPED=1
	# Corner generators are background jobs of this shell. Without this,
	# a worker restart leaves them running and they can enqueue duplicate
	# results after the replacement worker has started.
	_terminate_background_jobs 1 >/dev/null || true
	local active_pid=""
	active_pid=$(cat "$PID_FILE" 2>/dev/null || true)
	if [ "$active_pid" != "$$" ]; then
		_log "cleanup skipped: pidfile owner is ${active_pid:-none} (self=$$)"
		return 0
	fi
	_dump_diag "${_LAST_SIGNAL:-EXIT}"
	_log "shutdown: ${WORKER_NAME} 停止 (cause=${_LAST_SIGNAL:-EXIT})"
	if [ -n "$_HEARTBEAT_PID" ]; then
		kill "$_HEARTBEAT_PID" 2>/dev/null || true
	fi
	rm -f "$PID_FILE"
}

_handle_signal() {
	_LAST_SIGNAL="$1"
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
	local terminated=0
	# jobs は現在の worker shell のジョブ表を見る必要があるため、
	# command substitution の subshell 内では実行しない。
	_terminate_background_jobs 0
	terminated="${_TERMINATED_BACKGROUND_JOB_COUNT:-0}"
	[ "${terminated:-0}" -gt 0 ] && _log "reload: stale background process tree stopped (${terminated} processes)"
	if [ -f .env ]; then
		set -a
		. ./.env
		set +a
	fi
	if source "$SOREN_ROOT/eloop_lib.sh" 2>/dev/null; then
		_RUNTIME_SOURCE_HEAD="$(git rev-parse HEAD 2>/dev/null || true)"
		_RUNTIME_SOURCE_SIGNATURE="$(_runtime_source_signature)"
		_RUNTIME_SOURCE_LAST_CHECK_SECONDS="$SECONDS"
		POLL_INTERVAL="${RADIO_WORKER_INTERVAL:-10}"
		_SCHEDULER_INTERVAL_SEC="${RADIO_WORKER_SCHEDULER_INTERVAL:-300}"
		_RUNTIME_SOURCE_CHECK_INTERVAL="${RADIO_WORKER_RUNTIME_SOURCE_CHECK_INTERVAL:-60}"
		_STOP_POLL_SLICE_SEC="${RADIO_WORKER_STOP_POLL_SEC:-5}"
		_log "reload complete (interval=${POLL_INTERVAL}s, scheduler_interval=${_SCHEDULER_INTERVAL_SEC}s)"
	else
		_log "WARNING: reload failed; keeping previous runtime"
	fi
}

_refresh_runtime_if_checkout_changed() {
	local current_head="" current_signature="" _elapsed=0
	case "$_RUNTIME_SOURCE_CHECK_INTERVAL" in
	'' | *[!0-9]*) _RUNTIME_SOURCE_CHECK_INTERVAL=60 ;;
	esac
	[ "$_RUNTIME_SOURCE_CHECK_INTERVAL" -lt 1 ] && _RUNTIME_SOURCE_CHECK_INTERVAL=1
	_elapsed=$((SECONDS - _RUNTIME_SOURCE_LAST_CHECK_SECONDS))
	[ "$_elapsed" -ge "$_RUNTIME_SOURCE_CHECK_INTERVAL" ] || return 0
	_RUNTIME_SOURCE_LAST_CHECK_SECONDS="$SECONDS"
	current_head="$(git rev-parse HEAD 2>/dev/null || true)"
	current_signature="$(_runtime_source_signature)"
	[ -n "$current_signature" ] || return 0
	if [ "$current_head" = "$_RUNTIME_SOURCE_HEAD" ] && [ "$current_signature" = "$_RUNTIME_SOURCE_SIGNATURE" ]; then
		return 0
	fi

	# Production deploy は reviewed Soren source を live tree へ projection するため、
	# live checkout の HEAD が据え置きでも内容 signature の変化で更新を検知する。
	# unlike signal reload, do not terminate in-flight jobs.
	if source "$SOREN_ROOT/eloop_lib.sh" 2>/dev/null; then
		_RUNTIME_SOURCE_HEAD="$current_head"
		_RUNTIME_SOURCE_SIGNATURE="$current_signature"
		POLL_INTERVAL="${RADIO_WORKER_INTERVAL:-10}"
		_SCHEDULER_INTERVAL_SEC="${RADIO_WORKER_SCHEDULER_INTERVAL:-300}"
		_RUNTIME_SOURCE_CHECK_INTERVAL="${RADIO_WORKER_RUNTIME_SOURCE_CHECK_INTERVAL:-60}"
		_STOP_POLL_SLICE_SEC="${RADIO_WORKER_STOP_POLL_SEC:-5}"
		_log "runtime refresh complete (head=${current_head:0:12}, interval=${POLL_INTERVAL}s, scheduler_interval=${_SCHEDULER_INTERVAL_SEC}s)"
	else
		_log "WARNING: runtime refresh failed for checkout ${current_head:0:12}; keeping previous runtime"
	fi
}

_ensure_single_owner() {
	local active_pid=""
	active_pid=$(cat "$PID_FILE" 2>/dev/null || true)
	if [ -n "$active_pid" ] && [ "$active_pid" != "$$" ] && _pid_alive "$active_pid"; then
		_log "another ${WORKER_NAME} owns pidfile (owner=${active_pid}, self=$$) -> exit"
		_LAST_SIGNAL="PIDFILE_OWNER_CHANGED"
		_cleanup
		trap - EXIT
		exit 0
	fi
	echo $$ >"$PID_FILE"
}

_radio_linux_identity() {
	# /proc stat field 22 is starttime. comm can itself contain spaces or ')'.
	local _rli_tail="${1##*) }"
	local -a _rli_fields
	[ "$_rli_tail" != "$1" ] || return 1
	read -r -a _rli_fields <<<"$_rli_tail"
	[ "${#_rli_fields[@]}" -ge 20 ] || return 1
	case "${_rli_fields[0]}" in R|S|D|T|t|K|W|P|I) ;; *) return 1 ;; esac
	case "${_rli_fields[19]}" in ''|*[!0-9]*) return 1 ;; esac
	printf -v "$2" 'linux:%s' "${_rli_fields[19]}"
}

_radio_pid_identity() {
	local _rpi_pid="${1:-}" _rpi_line=""
	local -a _rpi_words
	case "$_rpi_pid" in ''|0*|*[!0-9]*) return 1 ;; esac
	if [ -d /proc ]; then
		# No kill probe, argv or environment read; absence/unreadability is unknown.
		IFS= read -r _rpi_line 2>/dev/null <"/proc/$_rpi_pid/stat" || return 1
		_radio_linux_identity "$_rpi_line" "$2"
		return $?
	fi
	# macOS has no /proc. ps exposes a second-resolution process birth time.
	_rpi_line=$(LC_ALL=C ps -p "$_rpi_pid" -o lstart= -o stat= 2>/dev/null) || return 1
	read -r -a _rpi_words <<<"$_rpi_line"
	[ "${#_rpi_words[@]}" -eq 6 ] || return 1
	case "${_rpi_words[5]}" in I*|R*|S*|T*|U*) ;; *) return 1 ;; esac
	printf -v "$2" 'ps:%s %s %s %s %s' "${_rpi_words[0]}" "${_rpi_words[1]}" \
		"${_rpi_words[2]}" "${_rpi_words[3]}" "${_rpi_words[4]}"
}

_start_pid_heartbeat() {
	local _radio_owner_pid="$$" _radio_owner_identity=""
	# Capture in the main shell, before forking: $$ is still the main PID in
	# the heartbeat subshell. An orphan must not keep publishing that dead PID.
	_radio_pid_identity "$_radio_owner_pid" _radio_owner_identity || return 1
	(
		_radio_current_identity=""
		while _radio_pid_identity "$_radio_owner_pid" _radio_current_identity \
			&& [ "$_radio_current_identity" = "$_radio_owner_identity" ]; do
			printf '%s\n' "$_radio_owner_pid" >"$PID_FILE" 2>/dev/null || true
			# #970: forkless pid-file heartbeat (no per-interval `/bin/sleep`).
			docich_poll_sleep "${WORKER_PID_HEARTBEAT_INTERVAL:-5}"
		done
	) &
	_HEARTBEAT_PID=$!
}
trap '_cleanup' EXIT
trap 'docich_poll_trap _handle_signal INT' INT
trap 'docich_poll_trap _handle_signal TERM' TERM
trap 'docich_poll_trap _request_reload HUP' HUP
trap ':' PIPE
trap 'docich_poll_trap _request_reload USR1' USR1
trap 'docich_poll_trap _request_reload USR2' USR2

# --- 多重起動防止 ---
if [ -f "$PID_FILE" ]; then
	old_pid=$(cat "$PID_FILE" 2>/dev/null)
	# The supervisor records our PID before we get here; that is not a rival.
	if [ "$old_pid" != "$$" ] && _pid_alive "$old_pid"; then
		_log "already running (PID=$old_pid) -> no-op"
		exit 0
	fi
	rm -f "$PID_FILE"
fi
mkdir -p "$(dirname "$PID_FILE")" 2>/dev/null || true
echo $$ >"$PID_FILE"
_start_pid_heartbeat || _log "pid heartbeat disabled: parent identity unavailable"

# 初期 game_num
_read_first_line_into _LAST_GAME_NUM "$GAME_COUNT_FILE" 0

# === ワーカーループ ===
# soren_loop や他の worker の状態は一切参照しない。
# 明示停止 (tmp/stop / SIGINT / SIGTERM) 以外では絶対に終わらない。
_log "起動 (PID=$$, interval=${POLL_INTERVAL}s, initial_game=${_LAST_GAME_NUM})"

_run_audio_scheduler() {
	local game_num="$1" score="$2" invoked_at
	_epoch_now_into invoked_at
	# observability 用の timestamp 更新に失敗しても生成自体は止めない。
	# 半開きファイルを diagnostics が読まないよう、小さな tmp + rename にする。
	if printf '%s\n' "$invoked_at" >"${_LAST_SCHEDULER_INVOCATION_FILE}.tmp" 2>/dev/null; then
		mv "${_LAST_SCHEDULER_INVOCATION_FILE}.tmp" "$_LAST_SCHEDULER_INVOCATION_FILE" 2>/dev/null || true
	fi
	rm -f "${_LAST_SCHEDULER_INVOCATION_FILE}.tmp" 2>/dev/null || true
	schedule_nonessential_audio_jobs "$game_num" "$score" 2>>"${AI_STDERR_LOG:-logs/ai_stderr.log}" || true
}

_run_iteration() {
	# Production deploy で runtime source が変わった場合、親 shell の定義を更新する。
	_refresh_runtime_if_checkout_changed

	local current_game_num score
	_read_first_line_into current_game_num "$GAME_COUNT_FILE" 0

	local _scheduler_ran_this_tick=0
	if [ "$current_game_num" != "$_LAST_GAME_NUM" ]; then
		_log "新試合検知: ${_LAST_GAME_NUM} → ${current_game_num}"
		_LAST_GAME_NUM="$current_game_num"
		score=$(_last_score 2>/dev/null || echo 0)
		_run_audio_scheduler "$current_game_num" "$score"
		_scheduler_ran_this_tick=1
	fi

	# 時刻ベース定期実行 (5 分ごと) — 同一 tick で新試合から既に実行済みならスキップ
	local _now_ts _last_run=0
	_epoch_now_into _now_ts
	_read_first_line_into _last_run "$_LAST_SCHEDULER_RUN_FILE" 0
	if [ "$_scheduler_ran_this_tick" -eq 0 ] && [ $((_now_ts - _last_run)) -ge $_SCHEDULER_INTERVAL_SEC ]; then
		_log "時刻ベースラジオ実行 ($((_now_ts - _last_run))s経過)"
		echo "$_now_ts" >"$_LAST_SCHEDULER_RUN_FILE"
		_read_first_line_into current_game_num "$GAME_COUNT_FILE" 0
		score=$(_last_score 2>/dev/null || echo 0)
		_run_audio_scheduler "$current_game_num" "$score"
	fi

	# 手動トリガーは空キューが通常。score は実際に .cmd がある時だけ
	# process_external_audio_triggers 側で取得し、idle tick の tail fork を避ける。
	process_external_audio_triggers "$current_game_num" "" 2>/dev/null || true

	# tmp/stop の応答性は保ちつつ、sleep 1 を毎秒spawnしない。既定10秒pollなら
	# 5秒×2回なので、待機用sleepは約60/min→12/minへ減る。
	# #2688: a 0/invalid interval must never skip the wait entirely.
	local _sleep_remaining _sleep_slice="$_STOP_POLL_SLICE_SEC"
	_sleep_remaining=$(docich_poll_interval "${POLL_INTERVAL:-}" 1 1 2>/dev/null || printf '1')
	case "$_sleep_slice" in
	'' | *[!0-9]*) _sleep_slice=5 ;;
	esac
	[ "$_sleep_slice" -lt 1 ] && _sleep_slice=1
	while [ "${_sleep_remaining:-0}" -gt 0 ]; do
		[ -f tmp/stop ] && return 0
		[ "$_sleep_remaining" -lt "$_sleep_slice" ] && _sleep_slice="$_sleep_remaining"
		docich_poll_sleep "$_sleep_slice"
		_sleep_remaining=$((_sleep_remaining - _sleep_slice))
	done
	return 0
}

# --- pause gate (durable operator stop via tmp/state/<name>.paused) ---
_worker_is_paused() { [ -f "tmp/state/${WORKER_NAME}.paused" ]; }
_park_while_paused() {
	# Idle quietly while the pause marker exists (no radio scheduling). Process
	# stays alive so the supervisor keeps adopting it (no respawn storm).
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

while true; do
	_ensure_single_owner
	_reload_runtime
	if [ -f tmp/stop ]; then
		_log "tmp/stop 検出 → 終了"
		break
	fi

	# pause gate (durable operator stop): idle without doing work
	_park_while_paused || break

	# 1イテレーションの失敗は握りつぶし、次回に継続
	_run_iteration || _log "WARNING: iteration failed (rc=$?) — 継続"
done
