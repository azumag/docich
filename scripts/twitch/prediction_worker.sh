#!/bin/bash
# scripts/twitch/prediction_worker.sh - チャネルポイント予想の foreground worker
#
# 起動: SOREN_ROOT=/home/ubuntu/soren ./scripts/twitch/prediction_worker.sh
# 停止: touch tmp/stop  or  kill <PID>  or  Ctrl+C
#
# implementation正本はdocich、runtime stateとsoviet側helper実行はSOREN_ROOTに残す。

set -o pipefail

_PREDICTION_WORKER_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCICH_ROOT="${DOCICH_ROOT:-$(cd "$_PREDICTION_WORKER_SCRIPT_DIR/../.." && pwd)}"
SOREN_ROOT="${SOREN_ROOT:-$PWD}"
if [ ! -d "$SOREN_ROOT" ]; then
	echo "[prediction_worker] SOREN_ROOT がありません: $SOREN_ROOT" >&2
	exit 78
fi
cd "$SOREN_ROOT" || {
	echo "[prediction_worker] SOREN_ROOT に移動できません: $SOREN_ROOT" >&2
	exit 78
}
# 相対パスで渡されても、cd後のruntime root参照が二重解決されないよう絶対化する。
SOREN_ROOT="$PWD"
SCRIPT_DIR="$SOREN_ROOT"

# --- 環境変数読み込み ---
[ -f .env ] && set -a && . ./.env && set +a

# --- 共通ライブラリ ---
if [ ! -r "$SOREN_ROOT/eloop_lib.sh" ]; then
	echo "[prediction_worker] eloop_lib.sh を読めません: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
if ! source "$SOREN_ROOT/eloop_lib.sh"; then
	echo "[prediction_worker] eloop_lib.sh の読込に失敗しました: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
source "$DOCICH_ROOT/lib/poll_wait.sh" 2>/dev/null || source ./lib/poll_wait.sh 2>/dev/null || docich_poll_sleep() { sleep "${1:-1}" 2>/dev/null || true; }
declare -F docich_poll_trap >/dev/null 2>&1 || docich_poll_trap() { "$@"; }
# docich#4144: change-gated reload helpers; without them reload every tick as before.
declare -F docich_reload_due >/dev/null 2>&1 || docich_reload_due() { return 0; }
declare -F docich_reload_mark >/dev/null 2>&1 || docich_reload_mark() { return 0; }
declare -F docich_reload_retry >/dev/null 2>&1 || docich_reload_retry() { return 0; }

WORKER_NAME="prediction_worker"
PID_FILE="tmp/state/${WORKER_NAME}.pid"
RELOAD_STAMP_FILE="tmp/state/${WORKER_NAME}.reload_stamp"
PAUSE_FILE="tmp/state/${WORKER_NAME}.paused"
POLL_INTERVAL="${PREDICTION_WORKER_INTERVAL:-5}"

_STOPPED=0
_RELOAD_REQUESTED=0
_LAST_GAME_NUM=""
_LAST_ACC_COUNT=""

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
	_log "停止処理開始"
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
		POLL_INTERVAL="${PREDICTION_WORKER_INTERVAL:-5}"
		_log "reload complete (interval=${POLL_INTERVAL}s)"
	else
		_log "WARNING: reload failed; keeping previous runtime"
	fi
}
trap '_cleanup' EXIT
trap 'docich_poll_trap _handle_signal' INT TERM
trap 'docich_poll_trap _request_reload HUP' HUP
trap 'docich_poll_trap _request_reload USR1' USR1

# --- 多重起動防止 ---
if [ -f "$PAUSE_FILE" ]; then
	_log "paused by $PAUSE_FILE → exit"
	exit 0
fi

if [ -f "$PID_FILE" ]; then
	old_pid=$(cat "$PID_FILE" 2>/dev/null)
	if _pid_alive "$old_pid"; then
		_log "ERROR: 既に起動中 (PID=$old_pid)"
		exit 1
	fi
	rm -f "$PID_FILE"
fi
mkdir -p "$(dirname "$PID_FILE")" 2>/dev/null || true
echo $$ >"$PID_FILE"

# --- ヘルパー ---
_read_json_field() {
	local file="$1" field="$2" default="${3:-}"
	python3 -c "import json; print(json.load(open('$file')).get('$field', '$default'))" 2>/dev/null || echo "$default"
}

_has_prediction() {
	[ -f "$TMP_STATE_DIR/current_prediction.json" ]
}

_get_acc_count() {
	[ -f "$ACCUMULATED_GAMES_FILE" ] || {
		echo 0
		return
	}
	_read_json_field "$ACCUMULATED_GAMES_FILE" "count" "0"
}

_get_improve_status() {
	[ -f "$IMPROVE_STATE_FILE" ] || {
		echo ""
		return
	}
	_read_json_field "$IMPROVE_STATE_FILE" "status" ""
}

_prediction_ab_test_running() {
	local state_file="${AB_STATE_FILE:-${TMP_STATE_DIR:-tmp/state}/ab_state.json}"
	# A/B state is authoritative. Keep the gate closed if the state file or
	# its runtime toggle remains during a partial cleanup/restart.
	[ -f "$state_file" ] && return 0
	[ -n "${SOREN_AB_ALT_STRATEGY:-}" ] && return 0
	# A complete candidate is waiting for the next game boundary; do not open
	# a public prediction round that would keep that boundary occupied.
	local ab_candidate_dir="${AB_CANDIDATE_DIR:-${TMP_STATE_DIR:-tmp/state}/ab_candidate}"
	[ -f "$ab_candidate_dir/meta.json" ] && [ -f "$ab_candidate_dir/strategy.py" ] && return 0
	return 1
}

_get_best_outcome() {
	_has_prediction || {
		echo 0
		return
	}
	_read_json_field "$TMP_STATE_DIR/current_prediction.json" "best_outcome" "0"
}

_prediction_retry_active_for() {
	local operation="$1" file="$TMP_STATE_DIR/prediction_retry/${1}.json" now next
	[ -f "$file" ] || return 1
	now=$(date +%s)
	next=$(python3 - "$file" <<'PY' 2>/dev/null
import json, sys
try:
    print(int((json.load(open(sys.argv[1], encoding="utf-8")) or {}).get("next_retry_at", 0) or 0))
except Exception:
    print(0)
PY
)
	case "$next" in ''|*[!0-9]*) next=0 ;; esac
	[ "$next" -gt "$now" ]
}


# 募集期間が終わったか。window_ends_at が無い旧 state は Helix の受付上限
# (1800秒) を安全な既定として使う。実判定/キャンセルは settle-window が行う。
_prediction_window_due() {
	python3 - "$TMP_STATE_DIR/current_prediction.json" <<'PY'
import json, sys, time
try:
    state = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("no")
    raise SystemExit(0)
try:
    ends = int(state.get("window_ends_at") or 0)
except (TypeError, ValueError):
    ends = 0
if ends <= 0:
    try:
        created = int(state.get("created_at") or 0)
    except (TypeError, ValueError):
        created = 0
    try:
        window = int(state.get("prediction_window") or 0)
    except (TypeError, ValueError):
        window = 0
    if window <= 0:
        try:
            max_games = int(state.get("max_games") or 0)
        except (TypeError, ValueError):
            max_games = 0
        window = min(1800, max_games * 40) if max_games > 0 else 1800
    ends = created + window if created > 0 else 0
print("yes" if ends > 0 and time.time() >= ends else "no")
PY
}

HOT_STREAK_PREDICTION_PENDING_FILE="$TMP_STATE_DIR/hot_streak_prediction_pending"
_PREDICTION_NOTICE_LOGGED=""
_PREDICTION_CORNER_LOGGED=""

_prediction_notice_mode() {
	# docich publishes the next-corner promise next to its rotation ledger.
	# A missing/broken helper is clear: no promise was shown, so keep the
	# existing gate rather than stalling every cycle on a projection error.
	local mode
	mode=$(python3 lib/corner_notice_state.py mode 2>/dev/null) || mode=clear
	case "$mode" in
	clear | time | pending | prediction | blocked) printf '%s\n' "$mode" ;;
	*) printf 'clear\n' ;;
	esac
}

_prediction_notice_blocked() {
	# The helper distinguishes a far clock (a new cycle may still fit) from an
	# imminent clock, a live prediction hold, or an unknown fail-safe hold.
	# A missing/broken projection is fail-open, matching the mode helper.
	local blocked
	blocked=$(python3 lib/corner_notice_state.py blocked prediction 2>/dev/null) || return 1
	[ "$blocked" = "1" ]
}

_prediction_corner_busy() {
	# docich's canonical state names a corner in two windows: a confirmed slot
	# that is about to start (corner_rotation.json pending/manual_pending) and
	# the corner's own view on air (game_switch.json active.game != sorengame,
	# PAPER is ``paper-view``). The Soren loop is parked for both, so a new
	# 48-game prediction must wait. A missing/broken projection is fail-open:
	# the next_corner gate still guards a promised clock.
	local active
	active=$(python3 lib/corner_notice_state.py corner 2>/dev/null) || return 1
	[ "$active" = "1" ]
}

_prediction_cycle_start_allowed() {
	# Predictions belong only to the fixed 48-game improvement batch. This
	# prevents explore/other cycle sizes from silently creating a different
	# public promise.
	case "${MIN_GAMES_BEFORE_IMPROVE:-}" in
	48) ;;
	*) return 1 ;;
	esac
	# A far clock still leaves room for the next 48-game cycle; only an
	# imminent clock, live/unknown hold, or confirmed/running corner blocks
	# creation. ``prediction-pending`` no longer bypasses the accumulator or
	# improvement checks below.
	local _notice_mode
	_notice_mode=$(_prediction_notice_mode)
	if _prediction_notice_blocked; then
		if [ "$_notice_mode" != "$_PREDICTION_NOTICE_LOGGED" ]; then
			case "$_notice_mode" in
			clear | pending) ;;
			*) _log "予想作成スキップ: 次コーナー掲示中 (${_notice_mode})" ;;
			esac
			_PREDICTION_NOTICE_LOGGED="$_notice_mode"
		fi
		return 1
	fi
	# A running (or just-confirmed) corner has no Soren game to cover: the
	# next_corner notice is withdrawn at the same moment, so check the
	# canonical pending/on-air state too.
	if _prediction_corner_busy; then
		if [ "$_PREDICTION_CORNER_LOGGED" != "1" ]; then
			_log "予想作成スキップ: コーナー実行中/開始準備中"
			_PREDICTION_CORNER_LOGGED=1
		fi
		return 1
	fi
	_PREDICTION_CORNER_LOGGED=0
	_prediction_ab_test_running && return 1
	[ ! -f "$HOT_STREAK_PREDICTION_PENDING_FILE" ] || return 1
	[ "${current_acc_count:-0}" -eq 0 ] 2>/dev/null || return 1
	[ "${improve_status:-}" != "running" ] || return 1
	[ ! -f "${IMPROVE_LOCK_FILE:-tmp/improve.lock}" ] || return 1
	return 0
}

# --- 初期状態 ---
_LAST_GAME_NUM=$(cat "$GAME_COUNT_FILE" 2>/dev/null || echo 0)
_LAST_ACC_COUNT=$(_get_acc_count)

# === メインループ ===
_log "起動 (PID=$$, interval=${POLL_INTERVAL}s, game=${_LAST_GAME_NUM})"

_PREDICTION_WINDOW_CHECK_NEXT=0
while true; do
	_reload_runtime
	# 停止チェック
	if [ -f "$PAUSE_FILE" ]; then
		_log "pause file detected → exit"
		break
	fi
	if [ -f tmp/stop ]; then
		_log "stop ファイル検出 → 終了"
		break
	fi

	# eloop_lib.sh を再読み込み (設定変更の反映)。docich#4144: 読み込む
	# ファイルが変わった時か WORKER_RELOAD_MAX_AGE_SEC 経過時だけ行う。
	if docich_reload_due "$RELOAD_STAMP_FILE"; then
		docich_reload_mark "$RELOAD_STAMP_FILE" || true
		source ./eloop_lib.sh 2>/dev/null || docich_reload_retry
	fi

	current_game_num=$(cat "$GAME_COUNT_FILE" 2>/dev/null || echo 0)
	current_acc_count=$(_get_acc_count)
	improve_status=$(_get_improve_status)
	_resolved_this_tick=0

	# 募集期間が終わった時点で、賭けが入った選択肢が1つ以下なら不成立キャンセル。
	# 判定は1分に1回まで。実コンテストは settle-window 側のマーカーで再照会を止める。
	if _has_prediction; then
		_now_window_check=${EPOCHSECONDS:-$(date +%s)}
		if [ "$_now_window_check" -ge "${_PREDICTION_WINDOW_CHECK_NEXT:-0}" ]; then
			if [ "$(_prediction_window_due)" = "yes" ]; then
				./twitch_predictions.sh settle-window >>tmp/prediction.log 2>&1 || true
			fi
			_PREDICTION_WINDOW_CHECK_NEXT=$((_now_window_check + 60))
		fi
	fi

	# Independent rounds retain their own result accounting, but a new round
	# may start only at the 48-game improvement-cycle boundary and outside A/B.
	_round_version=$(_read_json_field "$TMP_STATE_DIR/current_prediction.json" round_version 0)
	if ! _has_prediction || [ "$_round_version" = "2" ]; then
		if [ ! -f "$TMP_STATE_DIR/regression_check_in_progress" ]; then
			if _has_prediction; then
				_round_count=$(_read_json_field "$TMP_STATE_DIR/current_prediction.json" games_completed 0)
				_round_limit=$(_read_json_field "$TMP_STATE_DIR/current_prediction.json" max_games 48)
				best=$(python3 lib/prediction_round.py "$TMP_STATE_DIR/current_prediction.json" decision 2>/dev/null) || best=-1
				if ! _prediction_retry_active_for resolve && [ "$best" -ge 0 ]; then
					_log "予想ラウンド完了: games=${_round_count}/${_round_limit}, outcome=${best}"
					./twitch_predictions.sh resolve "$best" >>tmp/prediction.log 2>&1 || true
				elif [ "$current_game_num" != "$_LAST_GAME_NUM" ]; then
					./twitch_predictions.sh cleanup >>tmp/prediction.log 2>&1 || true
				fi
			elif [ "${TWITCH_PREDICTIONS_ENABLED:-0}" = "1" ] &&
				! _prediction_retry_active_for create &&
				_prediction_cycle_start_allowed; then
				./twitch_predictions.sh create "$current_game_num" >>tmp/prediction.log 2>&1 || true
			fi
		fi
		_LAST_GAME_NUM="$current_game_num"
		_LAST_ACC_COUNT="$current_acc_count"
		# #2688: never let a 0/invalid interval busy-loop this python3-heavy path.
		sleep "$(docich_poll_interval "${POLL_INTERVAL:-}" 5 1 2>/dev/null || printf '1')"
		continue
	fi

	if [ -f "$HOT_STREAK_PREDICTION_PENDING_FILE" ] && [ "$improve_status" = "running" ]; then
		_log "hot streak延長ペンディング解除: 改善開始を検知"
		rm -f "$HOT_STREAK_PREDICTION_PENDING_FILE"
	fi

	# --- 粛清 resolve: regression_pending フラグ (最優先) ---
	if _has_prediction && [ -f "$TMP_STATE_DIR/regression_pending" ] && ! _prediction_retry_active_for resolve; then
		_log "粛清検知 → resolve outcome=3"
		./twitch_predictions.sh resolve 3 >>tmp/prediction.log 2>&1 || true
		_resolved_this_tick=1
	# regression_pending は regression.sh 側で削除される
	fi

	# --- ソ連建国 resolve: best_outcome=2 かつ予想が active ---
	if [ "$_resolved_this_tick" -eq 0 ] && _has_prediction && ! _prediction_retry_active_for resolve; then
		best=$(_get_best_outcome)
		if [ "${best:-0}" -eq 2 ]; then
			_log "ソ連建国検知 → resolve outcome=2"
			./twitch_predictions.sh resolve 2 >>tmp/prediction.log 2>&1 || true
			_resolved_this_tick=1
		fi
	fi

	# --- サイクル完了 resolve: acc_count >= threshold ---
	# soren_loop の post_game_bookkeeping → check_regression 区間中は保留する。
	# この区間で resolve すると、粛清判定前に best_outcome=0 (建国なし) で確定してしまう。
	if [ "$_resolved_this_tick" -eq 0 ] &&
		_has_prediction &&
		! _prediction_retry_active_for resolve &&
		[ "${current_acc_count:-0}" -ge "${MIN_GAMES_BEFORE_IMPROVE:-12}" ] &&
		[ ! -f "$TMP_STATE_DIR/regression_check_in_progress" ]; then
		if [ "${HOT_STREAK_EXTEND_ENABLED:-1}" = "1" ] && _is_rank1_hot_streak; then
			best=$(_get_best_outcome)
			if [ ! -f "$HOT_STREAK_PREDICTION_PENDING_FILE" ]; then
				_log "rank1 hot streak延長突入 (acc=${current_acc_count}) → prediction resolve outcome=${best}, 次改善まで新規予想停止"
				enqueue_audio_text "ソ連ゲーム。現在の戦略が1位でスコア更新中のため、改善サイクルを延長して続行します。予想はいったん確定し、次の改善開始まで新しい予想は待機します。" "predictions"
				[ -x ./overlay_notify.sh ] && ./overlay_notify.sh prediction "予想 延長戦 (1位スコア更新中)" "rank1 hot streak | 蓄積ゲーム=${current_acc_count}/${MIN_GAMES_BEFORE_IMPROVE:-12} | best outcome=${best:-0} | 改善サイクル延長・次改善開始まで新規予想停止" "info" >/dev/null 2>&1 || true
				printf '%s\n' "$(date +%s)" >"$HOT_STREAK_PREDICTION_PENDING_FILE"
			else
				_log "rank1 hot streak延長中 (acc=${current_acc_count}) → prediction pending"
			fi
			./twitch_predictions.sh resolve "${best:-0}" >>tmp/prediction.log 2>&1 || true
		else
			best=$(_get_best_outcome)
			_log "サイクル完了 (acc=${current_acc_count}) → resolve outcome=${best}"
			./twitch_predictions.sh resolve "${best:-0}" >>tmp/prediction.log 2>&1 || true
		fi
		_resolved_this_tick=1
	fi

	# --- ゲーム番号変化時: cleanup (resolve 後に実行して stale 先行を防止) ---
	if [ "$current_game_num" != "$_LAST_GAME_NUM" ]; then
		_LAST_GAME_NUM="$current_game_num"
		./twitch_predictions.sh cleanup >>tmp/prediction.log 2>&1 || true
	fi

	# --- サイクル先頭: 前サイクルの予想を resolve ---
	# acc_count が非0→0 に変わった瞬間のみ resolve（毎ループ発火を防止）
	# ただし同 tick 内で既に resolve 済みならスキップ（二重投稿防止）
	if [ "$_resolved_this_tick" -eq 0 ] &&
		[ "${current_acc_count:-0}" -eq 0 ] &&
		[ "${_LAST_ACC_COUNT:-0}" -ne 0 ] &&
		_has_prediction &&
		! _prediction_retry_active_for resolve; then
		best=$(_get_best_outcome)
		_log "サイクル先頭: 前サイクルの予想を resolve (outcome=${best})"
		./twitch_predictions.sh resolve "${best:-0}" >>tmp/prediction.log 2>&1 || true
		_resolved_this_tick=1
	fi

	# --- 予想作成: 48試合の改善サイクル開始 (A/B中は作らない) ---
	if ! _has_prediction && ! _prediction_retry_active_for create; then
		if _prediction_cycle_start_allowed; then
			_log "予想作成: game=${current_game_num}, acc=0, improve=${improve_status}"
			./twitch_predictions.sh create "$current_game_num" >>tmp/prediction.log 2>&1 || true
		elif [ -f "$HOT_STREAK_PREDICTION_PENDING_FILE" ]; then
			_log "予想作成スキップ: rank1 hot streak延長ペンディング中"
		elif _prediction_ab_test_running; then
			_log "予想作成スキップ: A/Bテスト中"
		fi
	fi

	_LAST_ACC_COUNT="$current_acc_count"

	# sleep を1秒単位で分割
	# #2688: a 0/invalid interval must never skip the wait entirely.
	_sleep_remaining=$(docich_poll_interval "${POLL_INTERVAL:-}" 1 1 2>/dev/null || printf '1')
	while [ "${_sleep_remaining:-0}" -gt 0 ]; do
		[ -f tmp/stop ] && break 2
		docich_poll_sleep 1
		_sleep_remaining=$((_sleep_remaining - 1))
	done
done

_log "メインループ終了"
exit 0
