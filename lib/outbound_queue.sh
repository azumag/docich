# lib/outbound_queue.sh - outbound chat queue helpers
#
# 全 worker は配信チャットに直接投稿せず、この queue にメッセージを積む。
# 送信は chat_worker が一元的に行う。twitch_chat_daemon.sh は IRC ingest 専用。


# Canonical helper resolution. This library lives in docich/lib, while the
# Python contract helpers live in docich/src/docich. Runtime queue state still
# belongs to the caller's cwd (SOREN_RUNTIME_REPO); only code paths are pinned
# to this docich checkout.
_DOCICH_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_DOCICH_ROOT="$(cd "$_DOCICH_LIB_DIR/.." && pwd)"
DOCICH_RUNTIME_AUDIO_FENCE_PY="${DOCICH_RUNTIME_AUDIO_FENCE_PY:-$_DOCICH_ROOT/src/docich/runtime_audio_fence.py}"
DOCICH_OUTBOUND_QUEUE_ORDER_PY="${DOCICH_OUTBOUND_QUEUE_ORDER_PY:-$_DOCICH_ROOT/src/docich/outbound_queue_order.py}"
DOCICH_OUTBOUND_QUEUE_STATE_PY="${DOCICH_OUTBOUND_QUEUE_STATE_PY:-$_DOCICH_ROOT/src/docich/outbound_queue_state.py}"
DOCICH_WEATHER_AUDIO_CONSUMER_PY="${DOCICH_WEATHER_AUDIO_CONSUMER_PY:-$_DOCICH_ROOT/src/docich/weather_audio_consumer.py}"
OUTBOUND_CHAT_QUEUE_ORDER_PY="${OUTBOUND_CHAT_QUEUE_ORDER_PY:-$DOCICH_OUTBOUND_QUEUE_ORDER_PY}"
OUTBOUND_CHAT_QUEUE_STATE_PY="${OUTBOUND_CHAT_QUEUE_STATE_PY:-$DOCICH_OUTBOUND_QUEUE_STATE_PY}"
OUTBOUND_CHAT_RUNTIME_FENCE_PY="${OUTBOUND_CHAT_RUNTIME_FENCE_PY:-$DOCICH_RUNTIME_AUDIO_FENCE_PY}"
WEATHER_AUDIO_CONSUMER_PY="${WEATHER_AUDIO_CONSUMER_PY:-$DOCICH_WEATHER_AUDIO_CONSUMER_PY}"

OUTBOUND_CHAT_QUEUE_DIR="${OUTBOUND_CHAT_QUEUE_DIR:-tmp/.outbound_chat_queue}"
OUTBOUND_CHAT_PENDING_DIR="$OUTBOUND_CHAT_QUEUE_DIR/pending"
OUTBOUND_CHAT_PROCESSING_DIR="$OUTBOUND_CHAT_QUEUE_DIR/processing"
OUTBOUND_CHAT_SENT_DIR="$OUTBOUND_CHAT_QUEUE_DIR/sent"
OUTBOUND_CHAT_FAILED_DIR="$OUTBOUND_CHAT_QUEUE_DIR/failed"
OUTBOUND_CHAT_UNKNOWN_DIR="$OUTBOUND_CHAT_QUEUE_DIR/unknown"
OUTBOUND_CHAT_DLQ_DIR="$OUTBOUND_CHAT_QUEUE_DIR/dlq"
OUTBOUND_CHAT_EXPIRED_DIR="$OUTBOUND_CHAT_QUEUE_DIR/expired"
OUTBOUND_CHAT_META_DIR="$OUTBOUND_CHAT_QUEUE_DIR/meta"
OUTBOUND_CHAT_DEDUP_DIR="$OUTBOUND_CHAT_QUEUE_DIR/dedup"

mkdir -p "$OUTBOUND_CHAT_PENDING_DIR" "$OUTBOUND_CHAT_PROCESSING_DIR" "$OUTBOUND_CHAT_SENT_DIR" "$OUTBOUND_CHAT_FAILED_DIR" "$OUTBOUND_CHAT_UNKNOWN_DIR" "$OUTBOUND_CHAT_DLQ_DIR" "$OUTBOUND_CHAT_EXPIRED_DIR" "$OUTBOUND_CHAT_META_DIR" "$OUTBOUND_CHAT_DEDUP_DIR" 2>/dev/null || true

_outbound_chat_hash() {
	if command -v md5 >/dev/null 2>&1; then
		printf '%s' "$1" | md5 -q 2>/dev/null
	else
		printf '%s' "$1" | md5sum 2>/dev/null | awk '{print $1}'
	fi
}

_outbound_chat_truthy() {
	case "${1:-}" in
	1|true|TRUE|yes|YES|on|ON) return 0 ;;
	esac
	return 1
}

_outbound_chat_load_env_for_youtube_mirror() {
	[ -f .env ] || return 0
	set -a
	. ./.env
	set +a
}

_outbound_chat_youtube_mirror_enabled() {
	if [ -n "${OUTBOUND_CHAT_YOUTUBE_MIRROR_ENABLED:-}" ]; then
		_outbound_chat_truthy "$OUTBOUND_CHAT_YOUTUBE_MIRROR_ENABLED"
		return $?
	fi
	_outbound_chat_truthy "${YOUTUBE_CHAT_SEND_ENABLED:-0}"
}

_outbound_chat_youtube_mirror_configured() {
	_outbound_chat_load_env_for_youtube_mirror
	_outbound_chat_youtube_mirror_enabled || return 1
	[ -n "${YOUTUBE_OAUTH_CLIENT_ID:-}" ] || return 1
	[ -n "${YOUTUBE_OAUTH_CLIENT_SECRET:-}" ] || return 1
	[ -n "${YOUTUBE_OAUTH_REFRESH_TOKEN:-}" ] || return 1
	return 0
}

_outbound_chat_youtube_backoff_active() {
	local backoff_file="${YOUTUBE_CHAT_DIR:-tmp/.youtube_chat}/api_backoff_until"
	local until now
	[ -f "$backoff_file" ] || return 1
	until=$(cat "$backoff_file" 2>/dev/null || true)
	case "$until" in
		''|*[!0-9]*) return 1 ;;
	esac
	now=$(date +%s)
	[ "$until" -gt "$now" ]
}

_outbound_chat_log_youtube_mirror_failure() {
	local basename="$1"
	local err_file="$2"
	local log_dir="${TMP_DEBUG_DIR:-tmp/debug}"
	local log_file="$log_dir/outbound_chat_youtube.log"
	mkdir -p "$log_dir" 2>/dev/null || true
	{
		printf '[%s] youtube mirror failed: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$basename"
		if [ -f "$err_file" ]; then
			head -5 "$err_file" 2>/dev/null
		fi
	} >>"$log_file" 2>/dev/null || true
}

_outbound_chat_log_twitch_failure() {
	local basename="$1"
	local err_file="$2"
	local log_dir="${TMP_DEBUG_DIR:-tmp/debug}"
	local log_file="$log_dir/outbound_chat_twitch.log"
	mkdir -p "$log_dir" 2>/dev/null || true
	{
		printf '[%s] twitch send failed: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$basename"
		if [ -f "$err_file" ]; then
			head -8 "$err_file" 2>/dev/null
		fi
	} >>"$log_file" 2>/dev/null || true
	cp "$err_file" "$log_dir/last_twitch_send_error.txt" 2>/dev/null || true
}

_outbound_chat_log_twitch_success() {
	local basename="$1"
	local log_dir="${TMP_DEBUG_DIR:-tmp/debug}"
	local log_file="$log_dir/outbound_chat_twitch.log"
	mkdir -p "$log_dir" 2>/dev/null || true
	printf '[%s] twitch send ok: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$basename" >>"$log_file" 2>/dev/null || true
}

_outbound_chat_twitch_backoff_file() {
	printf '%s/twitch_backoff_until\n' "$OUTBOUND_CHAT_QUEUE_DIR"
}

_outbound_chat_twitch_backoff_count_file() {
	printf '%s/twitch_backoff_count\n' "$OUTBOUND_CHAT_QUEUE_DIR"
}

_outbound_chat_twitch_backoff_active() {
	local backoff_file until now
	backoff_file=$(_outbound_chat_twitch_backoff_file)
	[ -f "$backoff_file" ] || return 1
	until=$(cat "$backoff_file" 2>/dev/null || true)
	case "$until" in
		''|*[!0-9]*) return 1 ;;
	esac
	now=$(date +%s)
	[ "$until" -gt "$now" ]
}

_outbound_chat_maybe_backoff_twitch_failure() {
	local err_file="$1"
	[ -f "$err_file" ] || return 0
	if grep -Eiq "Invalid OAuth token|Login authentication failed|Improperly formatted auth|Error logging in" "$err_file" 2>/dev/null; then
		local backoff_base="${OUTBOUND_CHAT_TWITCH_AUTH_BACKOFF_SEC:-60}"
		local backoff_max="${OUTBOUND_CHAT_TWITCH_AUTH_BACKOFF_MAX_SEC:-900}"
		case "$backoff_base" in
			''|*[!0-9]*) backoff_base=60 ;;
		esac
		case "$backoff_max" in
			''|*[!0-9]*) backoff_max=900 ;;
		esac
		[ "$backoff_max" -ge "$backoff_base" ] || backoff_max="$backoff_base"
		local count_file count backoff_sec
		count_file=$(_outbound_chat_twitch_backoff_count_file)
		count=$(cat "$count_file" 2>/dev/null || echo 0)
		case "$count" in
			''|*[!0-9]*) count=0 ;;
		esac
		count=$((count + 1))
		backoff_sec=$((backoff_base * count))
		[ "$backoff_sec" -le "$backoff_max" ] || backoff_sec="$backoff_max"
		mkdir -p "$OUTBOUND_CHAT_QUEUE_DIR" 2>/dev/null || true
		printf '%s\n' "$(( $(date +%s) + backoff_sec ))" > "$(_outbound_chat_twitch_backoff_file)" 2>/dev/null || true
		printf '%s\n' "$count" > "$count_file" 2>/dev/null || true
	fi
}

_outbound_chat_clear_twitch_failure_state() {
	local log_dir="${TMP_DEBUG_DIR:-tmp/debug}"
	rm -f "$(_outbound_chat_twitch_backoff_file)" "$(_outbound_chat_twitch_backoff_count_file)" "$log_dir/last_twitch_send_error.txt" 2>/dev/null || true
}

_outbound_chat_source_from_basename() {
	local basename="$1"
	basename="${basename%.msg}"
	basename="${basename#*_}"
	printf '%s' "${basename%_*}"
}

_outbound_chat_source_is_youtube_mirror_excluded() {
	local source="$1"
	local excludes="${OUTBOUND_CHAT_YOUTUBE_MIRROR_EXCLUDE_SOURCES:-}"
	local item
	for item in $excludes; do
		[ "$source" = "$item" ] && return 0
	done
	return 1
}


# Split a mirror message before youtube_chat.sh so the sink never silently
# truncates a multibyte result. The Twitch copy keeps its own, larger budget.
_outbound_chat_split_utf8() {
	local message="${1:-}"
	local limit="${2:-200}"
	[ -n "$message" ] || return 0
	case "$limit" in
	''|*[!0-9]*) return 1 ;;
	esac
	[ "$limit" -gt 0 ] || return 1
	# youtube_chat.sh truncates at 200 bytes; an override may only lower it.
	[ "$limit" -le 200 ] || limit=200
	python3 - "$message" "$limit" <<'PY'
import sys

message = sys.argv[1].replace("\r", " ").replace("\n", " ")
limit = int(sys.argv[2])
remaining = message
while remaining:
    data = remaining.encode("utf-8")
    if len(data) <= limit:
        print(remaining)
        break
    piece = data[:limit].decode("utf-8", "ignore")
    if not piece:
        raise SystemExit(1)

    # Prefer a complete sentence, then a clause/space, but do not make a tiny
    # fragment merely because an early punctuation mark exists.
    cut = 0
    for marks in ("。！？!?", "、，, \t"):
        candidate = max((piece.rfind(mark) for mark in marks), default=-1) + 1
        if candidate > 0 and len(piece[:candidate].encode("utf-8")) >= limit // 2:
            cut = candidate
            break
    if cut:
        piece = piece[:cut]
    print(piece)
    remaining = remaining[len(piece):]
PY
}

_outbound_chat_send_youtube_mirror() {
	local message="$1"
	local basename="$2"
	_outbound_chat_youtube_mirror_configured || return 0
	[ -x ./youtube_chat.sh ] || return 0
	# Poll/send share the same YouTube quota backoff. Avoid retrying every Twitch
	# outbound message while the mirror is known to be unavailable.
	_outbound_chat_youtube_backoff_active && return 0
	local source
	source=$(_outbound_chat_source_from_basename "$basename")
	_outbound_chat_source_is_youtube_mirror_excluded "$source" && return 0

	local err_file parts_file part
	err_file=$(mktemp "${OUTBOUND_CHAT_QUEUE_DIR}/.youtube_send_err.XXXXXXXX" 2>/dev/null || echo "${OUTBOUND_CHAT_QUEUE_DIR}/.youtube_send_err_${RANDOM}")
	parts_file=$(mktemp "${OUTBOUND_CHAT_QUEUE_DIR}/.youtube_parts.XXXXXXXX" 2>/dev/null || echo "${OUTBOUND_CHAT_QUEUE_DIR}/.youtube_parts_${RANDOM}")
	if ! _outbound_chat_split_utf8 "$message" "${OUTBOUND_CHAT_YOUTUBE_MAX_BYTES:-200}" >"$parts_file"; then
		printf '%s\n' 'youtube mirror split failed' >"$err_file"
		_outbound_chat_log_youtube_mirror_failure "$basename" "$err_file"
		rm -f "$err_file" "$parts_file"
		return 0
	fi
	while IFS= read -r part || [ -n "$part" ]; do
		[ -n "$part" ] || continue
		if ! ./youtube_chat.sh send "$part" >/dev/null 2>"$err_file"; then
			_outbound_chat_log_youtube_mirror_failure "$basename" "$err_file"
			rm -f "$err_file" "$parts_file"
			return 0
		fi
	done <"$parts_file"
	rm -f "$err_file" "$parts_file"
	return 0
}

_outbound_chat_cleanup_dedup_markers() {
	local ttl="${1:-30}"
	local now marker mt age
	case "$ttl" in
	''|*[!0-9]*) return 0 ;;
	esac
	now=$(date +%s)
	for marker in "$OUTBOUND_CHAT_DEDUP_DIR"/*; do
		[ -d "$marker" ] || continue
		mt=$(stat -f %m "$marker" 2>/dev/null) \
			|| mt=$(stat -c %Y "$marker" 2>/dev/null) \
			|| mt="$now"
		age=$((now - mt))
		[ "$age" -gt "$ttl" ] && rm -rf "$marker" 2>/dev/null || true
	done
}

_outbound_chat_claim_enqueue_key() {
	local message="$1"
	local source="$2"
	local priority="$3"
	local delivery_key="${4:-}"
	local ttl="${OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC:-30}"
	case "$ttl" in
	''|*[!0-9]*) ttl=30 ;;
	esac
	[ "$ttl" -gt 0 ] || return 0

	mkdir -p "$OUTBOUND_CHAT_DEDUP_DIR" 2>/dev/null || true
	local key marker now mt age
	local identity="${source}"$'\037'"${priority}"$'\037'"${message}"
	# Transport identity belongs only in dedup, never in the source category or
	# visible body. Keep the legacy hash exactly unchanged when no key is given.
	if [ -n "$delivery_key" ]; then
		identity="${identity}"$'\037delivery_key\037'"${delivery_key}"
	fi
	key=$(_outbound_chat_hash "$identity")
	[ -n "$key" ] || return 0
	marker="$OUTBOUND_CHAT_DEDUP_DIR/$key"
	now=$(date +%s)
	if mkdir "$marker" 2>/dev/null; then
		printf '%s\n' "$now" > "$marker/ts" 2>/dev/null || true
		return 0
	fi

	mt=$(stat -f %m "$marker" 2>/dev/null) \
		|| mt=$(stat -c %Y "$marker" 2>/dev/null) \
		|| mt="$now"
	age=$((now - mt))
	if [ "$age" -le "$ttl" ]; then
		return 1
	fi
	rm -rf "$marker" 2>/dev/null || true
	mkdir "$marker" 2>/dev/null || return 1
	printf '%s\n' "$now" > "$marker/ts" 2>/dev/null || true
	_outbound_chat_cleanup_dedup_markers "$ttl" 2>/dev/null || true
	return 0
}

_comment_audio_cleanup_dedup_markers() {
	local ttl="${1:-120}"
	local now marker mt age
	local dedup_dir="${COMMENT_AUDIO_DEDUP_DIR:-${COMMENT_QUEUE_DIR:-tmp/.comment_queue}/audio_dedup}"
	case "$ttl" in
	''|*[!0-9]*) return 0 ;;
	esac
	now=$(date +%s)
	for marker in "$dedup_dir"/*; do
		[ -d "$marker" ] || continue
		mt=$(stat -f %m "$marker" 2>/dev/null) \
			|| mt=$(stat -c %Y "$marker" 2>/dev/null) \
			|| mt="$now"
		age=$((now - mt))
		[ "$age" -gt "$ttl" ] && rm -rf "$marker" 2>/dev/null || true
	done
}

_comment_audio_claim_enqueue_key() {
	local text="$1"
	local scope="${2:-}"
	local ttl="${COMMENT_AUDIO_DEDUP_TTL_SEC:-120}"
	case "$ttl" in
	''|*[!0-9]*) ttl=120 ;;
	esac
	[ "$ttl" -gt 0 ] || return 0
	local dedup_dir="${COMMENT_AUDIO_DEDUP_DIR:-${COMMENT_QUEUE_DIR:-tmp/.comment_queue}/audio_dedup}"
	mkdir -p "$dedup_dir" 2>/dev/null || true
	local key marker now mt age
	# The scope narrows the suppression to one runtime occurrence, so the same
	# sentence in a later scene or a later run is not treated as a duplicate.
	# The scope is hashed together with the text and never leaves this host.
	# An empty scope keeps the historical global key, so existing markers and
	# existing callers are unaffected.
	if [ -n "$scope" ]; then
		key=$(_outbound_chat_hash "$scope
$text")
	else
		key=$(_outbound_chat_hash "$text")
	fi
	[ -n "$key" ] || return 0
	marker="$dedup_dir/$key"
	now=$(date +%s)
	if mkdir "$marker" 2>/dev/null; then
		printf '%s\n' "$now" > "$marker/ts" 2>/dev/null || true
		return 0
	fi
	mt=$(stat -f %m "$marker" 2>/dev/null) \
		|| mt=$(stat -c %Y "$marker" 2>/dev/null) \
		|| mt="$now"
	age=$((now - mt))
	if [ "$age" -le "$ttl" ]; then
		return 1
	fi
	rm -rf "$marker" 2>/dev/null || true
	mkdir "$marker" 2>/dev/null || return 1
	printf '%s\n' "$now" > "$marker/ts" 2>/dev/null || true
	_comment_audio_cleanup_dedup_markers "$ttl" 2>/dev/null || true
	return 0
}

# enqueue_chat_message MESSAGE [SOURCE] [PRIORITY] [DELIVERY_KEY]
#   MESSAGE  : 投稿する本文 (1行)
#   SOURCE   : 呼び出し元の識別子 (default: "unknown")
#   PRIORITY : 数値 (小さいほど高優先, default: 5)
#   DELIVERY_KEY : optional run/part identity used only for enqueue dedup
#
# ファイル名: {epoch_ns}_{source}_{priority}.msg
# 内容: メッセージ本文のみ
# chat worker を pause 中（tmp/state/chat_worker.paused）はキューに積まず no-op にする。
# これにより投稿停止中に outbound queue が蓄積しない（40箇所以上の呼び出し元を
# 個別に触らず、enqueue 側で一括抑止）。再開（マーカー削除）で自動的に積み直される。
_outbound_chat_paused() {
	[ -f "${OUTBOUND_CHAT_PAUSE_MARKER:-tmp/state/chat_worker.paused}" ]
}
enqueue_chat_message() {
	local message="${1:-}"
	local source="${2:-unknown}"
	local priority="${3:-5}"
	local delivery_key="${4:-}"
	OUTBOUND_CHAT_ENQUEUE_RESULT=rejected

	if [ -z "$message" ]; then
		return 1
	fi

	# chat pause 中は投稿を止めるだけでなく、キューに積まない（蓄積防止）
	if _outbound_chat_paused; then
		OUTBOUND_CHAT_ENQUEUE_RESULT=deferred
		return 0
	fi

	if [ -f "$OUTBOUND_CHAT_QUEUE_STATE_PY" ]; then
		local helper_result
		helper_result=$(python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" enqueue \
			--queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" \
			--message "$message" \
			--source "$source" \
			--priority "$priority" \
			--delivery-key "$delivery_key" \
			--pause-marker "${OUTBOUND_CHAT_PAUSE_MARKER:-tmp/state/chat_worker.paused}" 2>/dev/null || true)
		case "$helper_result" in
		accepted|coalesced|deferred)
			OUTBOUND_CHAT_ENQUEUE_RESULT="$helper_result"
			return 0
			;;
		rejected)
			OUTBOUND_CHAT_ENQUEUE_RESULT=rejected
			return 1
			;;
		esac
	fi

	# Legacy fallback for a stripped-down checkout without the Python state
	# helper.  Production uses the state machine above; this path preserves the
	# pre-protocol enqueue behavior rather than making the queue unavailable.
	if ! _outbound_chat_claim_enqueue_key "$message" "$source" "$priority" "$delivery_key"; then
		OUTBOUND_CHAT_ENQUEUE_RESULT=coalesced
		return 0
	fi

	mkdir -p "$OUTBOUND_CHAT_PENDING_DIR" 2>/dev/null || true

	# BSD date exits successfully while leaving %N literal. Validate its output
	# before using it as a filename, or all same-second parts overwrite one file.
	local ts
	ts=$(date +%s%N 2>/dev/null || true)
	case "$ts" in
	''|*[!0-9]*)
		ts=$(python3 -c 'import time; print(time.time_ns())' 2>/dev/null) \
			|| ts="$(date +%s)${RANDOM}${RANDOM}"
		;;
	esac
	# Distinct keyed passages must also have distinct filenames if the clock
	# returns the same timestamp. Keep the source/priority fields unchanged.
	if [ -n "$delivery_key" ]; then
		local delivery_id
		delivery_id=$(_outbound_chat_hash "${message}"$'\037'"${delivery_key}")
		[ -n "$delivery_id" ] || return 1
		ts="${ts}-${delivery_id}"
	fi

	local filename="${ts}_${source}_${priority}.msg"
	local tmpfile="${OUTBOUND_CHAT_PENDING_DIR}/.${filename}.tmp"
	local destfile="${OUTBOUND_CHAT_PENDING_DIR}/${filename}"

	# atomic write: tmp → rename
	printf '%s\n' "$message" > "$tmpfile" 2>/dev/null || return 1
	mv "$tmpfile" "$destfile" 2>/dev/null || return 1
	OUTBOUND_CHAT_ENQUEUE_RESULT=accepted
	return 0
}

# _outbound_queue_has_msg_files DIR
#   DIR に消費対象の .msg ファイルが存在するかを fork なしで判定する。
#   shopt (nullglob/dotglob/failglob) は変更しない。failglob 有効時は
#   安全側（非アイドル扱い）に倒す。
_outbound_queue_has_msg_files() {
	local dir="${1:-}" file
	[ -n "$dir" ] && [ -d "$dir" ] || return 1
	if shopt -q failglob; then
		return 0
	fi
	for file in "$dir"/*.msg "$dir"/.*.msg "$dir"/.msg; do
		if [ -f "$file" ]; then
			return 0
		fi
	done
	return 1
}

# _outbound_queue_ensure_dirs
#   9 個のキューディレクトリを確認し、欠けていればまとめて作成する。
#   すべて存在する場合のアイドル tick を fork 0 回にする。
_outbound_queue_ensure_dirs() {
	if [ -d "$OUTBOUND_CHAT_PENDING_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_PROCESSING_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_SENT_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_FAILED_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_UNKNOWN_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_DLQ_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_EXPIRED_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_META_DIR" ] \
		&& [ -d "$OUTBOUND_CHAT_DEDUP_DIR" ]; then
		return 0
	fi
	mkdir -p "$OUTBOUND_CHAT_PENDING_DIR" "$OUTBOUND_CHAT_PROCESSING_DIR" "$OUTBOUND_CHAT_SENT_DIR" "$OUTBOUND_CHAT_FAILED_DIR" "$OUTBOUND_CHAT_UNKNOWN_DIR" "$OUTBOUND_CHAT_DLQ_DIR" "$OUTBOUND_CHAT_EXPIRED_DIR" "$OUTBOUND_CHAT_META_DIR" "$OUTBOUND_CHAT_DEDUP_DIR" 2>/dev/null || true
}

# _outbound_queue_is_idle
#   consume_once が何もする必要のないアイドル状態かを判定する。
_outbound_queue_is_idle() {
	if _outbound_queue_has_msg_files "$OUTBOUND_CHAT_PENDING_DIR"; then
		return 1
	fi
	if _outbound_queue_has_msg_files "$OUTBOUND_CHAT_PROCESSING_DIR"; then
		return 1
	fi
	if [ -f "$OUTBOUND_CHAT_QUEUE_STATE_PY" ] && [ -e "$OUTBOUND_CHAT_QUEUE_DIR/.capacity_pressure" ]; then
		return 1
	fi
	return 0
}

# outbound_queue_consume_once
#   pending/ から最も古い1件を取得して送信し、sent/ に移動する。
#   Twitch 送信には ./twitch_chat.sh send を使用。
#   YOUTUBE_CHAT_SEND_ENABLED=1 か OUTBOUND_CHAT_YOUTUBE_MIRROR_ENABLED=1 の場合、
#   Twitch 送信成功後に YouTube の安全な送信予算へ意味単位で分割して mirror する。
#   戻り値: 0=送信成功, 1=キューが空 or 送信失敗
outbound_queue_consume_once() {
	_outbound_queue_ensure_dirs
	if _outbound_queue_is_idle; then
		return 1
	fi

	local use_state=0 owner lease_sec claim_out basename claim_file
	if [ -f "$OUTBOUND_CHAT_QUEUE_STATE_PY" ]; then
		use_state=1
		python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" reap --queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" >/dev/null 2>&1 || true
	fi
	_outbound_chat_twitch_backoff_active && return 1

	if [ "$use_state" -eq 1 ]; then
		owner="${OUTBOUND_CHAT_OWNER:-chat_worker}:${BASHPID:-$$}"
		lease_sec="${OUTBOUND_CHAT_LEASE_SEC:-120}"
		case "$lease_sec" in ''|*[!0-9.]*) lease_sec=120 ;; esac
		claim_out=$(python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" claim \
			--queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" \
			--owner "$owner" \
			--lease-sec "$lease_sec" 2>/dev/null || true)
		[ -n "$claim_out" ] || return 1
		basename="$claim_out"
	else
		local msg_file
		msg_file=$(python3 "$OUTBOUND_CHAT_QUEUE_ORDER_PY" "$OUTBOUND_CHAT_PENDING_DIR" 2>/dev/null || true)
		if [ -z "$msg_file" ] || [ ! -f "$msg_file" ]; then
			msg_file=$(ls -1t "$OUTBOUND_CHAT_PENDING_DIR"/*.msg 2>/dev/null | tail -1)
		fi
		[ -n "$msg_file" ] && [ -f "$msg_file" ] || return 1
		basename=$(basename "$msg_file")
		claim_file="$OUTBOUND_CHAT_PROCESSING_DIR/$basename"
		if ! mv "$msg_file" "$claim_file" 2>/dev/null; then
			return 1
		fi
	fi

	claim_file="$OUTBOUND_CHAT_PROCESSING_DIR/$basename"
	local message
	message=$(cat "$claim_file" 2>/dev/null)
	if [ -z "$message" ]; then
		if [ "$use_state" -eq 1 ]; then
			python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" finish \
				--queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" \
				--item-id "$basename" \
				--owner "$owner" \
				--outcome failed >/dev/null 2>&1 || true
		else
			rm -f "$claim_file"
		fi
		return 1
	fi

	local err_file
	err_file=$(mktemp "${OUTBOUND_CHAT_QUEUE_DIR}/.twitch_send_err.XXXXXXXX" 2>/dev/null || echo "${OUTBOUND_CHAT_QUEUE_DIR}/.twitch_send_err_${RANDOM}")
	if ./twitch_chat.sh send "$message" >/dev/null 2>"$err_file"; then
		_outbound_chat_log_twitch_success "$basename"
		rm -f "$err_file"
		_outbound_chat_clear_twitch_failure_state
		_outbound_chat_send_youtube_mirror "$message" "$basename"
		if [ "$use_state" -eq 1 ]; then
			python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" finish \
				--queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" \
				--item-id "$basename" \
				--owner "$owner" \
				--outcome sent >/dev/null 2>&1 || return 1
		else
			mv "$claim_file" "$OUTBOUND_CHAT_SENT_DIR/$basename" 2>/dev/null || rm -f "$claim_file"
		fi
		return 0
	else
		_outbound_chat_log_twitch_failure "$basename" "$err_file"
		_outbound_chat_maybe_backoff_twitch_failure "$err_file"
		rm -f "$err_file"
		if [ "$use_state" -eq 1 ]; then
			local max_attempts="${OUTBOUND_CHAT_MAX_ATTEMPTS:-5}"
			case "$max_attempts" in ''|*[!0-9]*) max_attempts=5 ;; esac
			# A synchronous provider failure is safe to retry.  A crash or stale
			# lease is different: recovery moves that item to unknown instead.
			python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" finish \
				--queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" \
				--item-id "$basename" \
				--owner "$owner" \
				--outcome retry \
				--max-attempts "$max_attempts" >/dev/null 2>&1 || true
		else
			# 送信失敗: pending に戻す (次回リトライ)
			mv "$claim_file" "$OUTBOUND_CHAT_PENDING_DIR/$basename" 2>/dev/null || true
		fi
		return 1
	fi
}

# outbound_queue_status
#   state 件数・最古 active age・pressure・processing owner を JSON で返す。
outbound_queue_status() {
	[ -f "$OUTBOUND_CHAT_QUEUE_STATE_PY" ] || return 1
	python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" status --queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" 2>/dev/null
}

# outbound_queue_summary
#   show_status などの人向け表示用に1行 summary を返す。
outbound_queue_summary() {
	[ -f "$OUTBOUND_CHAT_QUEUE_STATE_PY" ] || return 1
	python3 "$OUTBOUND_CHAT_QUEUE_STATE_PY" summary --queue-dir "$OUTBOUND_CHAT_QUEUE_DIR" 2>/dev/null
}

# outbound_queue_cleanup_sent [MAX_AGE_SEC]
#   sent/ 内の古いファイルを削除する。
#   MAX_AGE_SEC: default 3600 (1時間)
# === Audio playback queue ===
# audio_worker が消化する comment queue にファイルを積む。
# soren_loop / eloop / improve から直接 say_enqueue.sh を呼ばず、
# この関数で queue に書いて audio_worker に再生を委譲する。

# COMMENT_AUDIO_MAX_COUNT / COMMENT_AUDIO_MAX_BYTES / COMMENT_AUDIO_ITEM_TTL_SEC
# bound the best-effort audio playback queue.  Producers report the admission
# result in COMMENT_AUDIO_ENQUEUE_RESULT and silently defer overload instead of
# building unbounded backlog while audio_worker is stopped.
_comment_audio_path_mtime() {
	local mt
	mt=$(stat -f %m "$1" 2>/dev/null) || mt=$(stat -c %Y "$1" 2>/dev/null) || mt=""
	printf '%s' "$mt"
}

_comment_audio_path_identity() {
	stat -c '%d:%i' "$1" 2>/dev/null || stat -f '%d:%i' "$1" 2>/dev/null
}

_comment_audio_lock_token() {
	printf '.owner.%s.%s.%s' "$$" "$(date +%s%N 2>/dev/null || date +%s)" "$RANDOM"
}

_comment_audio_recovery_marker_active() {
	local marker="$1" now mt
	[ -e "$marker" ] || return 1
	now=$(date +%s)
	mt=$(_comment_audio_path_mtime "$marker")
	case "$mt" in ''|*[!0-9]*) return 1 ;; esac
	[ $((now - mt)) -le 30 ]
}

_comment_audio_lock_recovery_claim() {
	local marker="$1" now mt attempt=0
	now=$(date +%s)
	while [ "$attempt" -lt 2 ]; do
		if mkdir "$marker" 2>/dev/null; then
			return 0
		fi
		mt=$(_comment_audio_path_mtime "$marker")
		case "$mt" in ''|*[!0-9]*) return 1 ;; esac
		[ $((now - mt)) -gt 30 ] || return 1
		rmdir "$marker" 2>/dev/null || return 1
		attempt=$((attempt + 1))
	done
	return 1
}

_comment_audio_lock_first_owner_token() {
	local lock="$1" token
	for token in "$lock"/.owner.*; do
		[ -f "$token" ] || continue
		printf '%s' "$token"
		return 0
	done
	return 1
}

_comment_audio_lock_has_fresh_owner_token() {
	local lock="$1" now token mt
	now=$(date +%s)
	for token in "$lock"/.owner.*; do
		[ -f "$token" ] || continue
		mt=$(_comment_audio_path_mtime "$token")
		case "$mt" in ''|*[!0-9]*) continue ;; esac
		if [ $((now - mt)) -le 30 ]; then
			return 0
		fi
	done
	return 1
}

_comment_audio_lock_recover_stale() {
	local queue_dir="$1" lock="$2" marker="$1/.enqueue.lock.recovering"
	local now mt token="" backup="" quarantine=""
	now=$(date +%s)
	_comment_audio_lock_recovery_claim "$marker" || return 0
	mt=$(_comment_audio_path_mtime "$lock")
	case "$mt" in ''|*[!0-9]*)
		rmdir "$marker" 2>/dev/null || true
		return 0
		;;
	esac
	if [ $((now - mt)) -le 30 ] || _comment_audio_lock_has_fresh_owner_token "$lock"; then
		rmdir "$marker" 2>/dev/null || true
		return 0
	fi
	token=$(_comment_audio_lock_first_owner_token "$lock" || true)
	if [ -n "$token" ]; then
		backup="$queue_dir/.enqueue.owner.$$.$(date +%s%N 2>/dev/null || date +%s).$RANDOM"
		if ! mv "$token" "$backup" 2>/dev/null; then
			rmdir "$marker" 2>/dev/null || true
			return 0
		fi
	fi
	quarantine="$queue_dir/.enqueue.lock.recovered.$$.$(date +%s%N 2>/dev/null || date +%s).$RANDOM"
	if mv "$lock" "$quarantine" 2>/dev/null; then
		rm -rf "$quarantine" 2>/dev/null || true
	fi
	[ -z "$backup" ] || rm -f "$backup" 2>/dev/null || true
	rmdir "$marker" 2>/dev/null || true
}

_comment_audio_lock_validate_new() {
	local queue_dir="$1" lock="$2" token="$3" identity="$4" entries current
	current=$(_comment_audio_path_identity "$lock")
	[ -n "$current" ] && [ "$current" = "$identity" ] || return 1
	entries=$(find "$lock" -mindepth 1 -maxdepth 1 -print 2>/dev/null)
	[ "$entries" = "$lock/$token" ] || return 1
	! _comment_audio_recovery_marker_active "$queue_dir/.enqueue.lock.recovering"
}

_comment_audio_lock_write_owner() {
	local lock="$1" token="$2"
	(set -o noclobber; umask 077; printf '%s\n' "$token" >"$lock/$token") 2>/dev/null
}

_comment_audio_lock_acquire() {
	local queue_dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}"
	local lock="$queue_dir/.enqueue.lock" now deadline mt identity token current
	mkdir -p "$queue_dir" 2>/dev/null || true
	deadline=$(( $(date +%s) + 5 ))
	while true; do
		if mkdir "$lock" 2>/dev/null; then
			identity=$(_comment_audio_path_identity "$lock")
			token=$(_comment_audio_lock_token)
			if [ -n "$identity" ] \
				&& _comment_audio_lock_write_owner "$lock" "$token" \
				&& _comment_audio_lock_validate_new "$queue_dir" "$lock" "$token" "$identity"; then
				_COMMENT_AUDIO_LOCK_DIR="$lock"
				_COMMENT_AUDIO_LOCK_TOKEN="$token"
				_COMMENT_AUDIO_LOCK_IDENTITY="$identity"
				return 0
			fi
			current=$(_comment_audio_path_identity "$lock")
			if [ -n "$current" ] && [ "$current" = "$identity" ]; then
				rm -f "$lock/$token" 2>/dev/null || true
				rmdir "$lock" 2>/dev/null || true
			fi
			[ "$(date +%s)" -lt "$deadline" ] || return 1
			sleep 0.02 2>/dev/null || sleep 1
			continue
		fi
		now=$(date +%s)
		mt=$(_comment_audio_path_mtime "$lock")
		case "$mt" in ''|*[!0-9]*) mt="$now" ;; esac
		if [ $((now - mt)) -gt 30 ]; then
			_comment_audio_lock_recover_stale "$queue_dir" "$lock"
			continue
		fi
		[ "$now" -lt "$deadline" ] || return 1
		sleep 0.02 2>/dev/null || sleep 1
	done
}

_comment_audio_lock_release() {
	[ -n "${_COMMENT_AUDIO_LOCK_DIR:-}" ] || return 0
	local lock="$_COMMENT_AUDIO_LOCK_DIR" token="${_COMMENT_AUDIO_LOCK_TOKEN:-}"
	local identity="${_COMMENT_AUDIO_LOCK_IDENTITY:-}" current=""
	_COMMENT_AUDIO_LOCK_DIR=""
	_COMMENT_AUDIO_LOCK_TOKEN=""
	_COMMENT_AUDIO_LOCK_IDENTITY=""
	[ -n "$token" ] && [ -n "$identity" ] || return 0
	current=$(_comment_audio_path_identity "$lock")
	[ -n "$current" ] && [ "$current" = "$identity" ] || return 0
	[ -f "$lock/$token" ] || return 0
	rm -f "$lock/$token" 2>/dev/null || return 0
	rmdir "$lock" 2>/dev/null || true
}

_comment_audio_file_size() {
	local file="$1" size=""
	size=$(stat -f %z "$file" 2>/dev/null) || size=$(stat -c %s "$file" 2>/dev/null) || size=0
	case "$size" in ''|*[!0-9]*) size=0 ;; esac
	printf '%s' "$size"
}

_comment_audio_active_stats() {
	local queue_dir="$1" file size count=0 bytes=0
	while IFS= read -r file; do
		[ -f "$file" ] || continue
		size=$(_comment_audio_file_size "$file")
		count=$((count + 1))
		bytes=$((bytes + size))
	done < <(find "$queue_dir" -maxdepth 1 -type f \( -name 'comment_*.txt' -o -name 'comment_*.playing' \) -print 2>/dev/null)
	printf '%s %s' "$count" "$bytes"
}

_comment_audio_capacity_admit() {
	local message_bytes="${1:-0}"
	local queue_dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}"
	local max_count="${COMMENT_AUDIO_MAX_COUNT:-100}"
	local max_bytes="${COMMENT_AUDIO_MAX_BYTES:-262144}"
	local high="${COMMENT_AUDIO_HIGH_WATERMARK_PCT:-90}"
	local low="${COMMENT_AUDIO_LOW_WATERMARK_PCT:-70}"
	case "$message_bytes" in ''|*[!0-9]*) message_bytes=0 ;; esac
	case "$max_count" in ''|*[!0-9]*) max_count=100 ;; esac
	case "$max_bytes" in ''|*[!0-9]*) max_bytes=262144 ;; esac
	case "$high" in ''|*[!0-9]*) high=90 ;; esac
	case "$low" in ''|*[!0-9]*) low=70 ;; esac
	[ "$low" -le "$high" ] || low="$high"
	mkdir -p "$queue_dir" 2>/dev/null || true

	local stats count bytes count_util=0 bytes_util=0 util=0
	stats=$(_comment_audio_active_stats "$queue_dir")
	count="${stats% *}"
	bytes="${stats#* }"
	case "$count" in ''|*[!0-9]*) count=0 ;; esac
	case "$bytes" in ''|*[!0-9]*) bytes=0 ;; esac
	if [ "$max_count" -gt 0 ]; then
		[ $((count + 1)) -le "$max_count" ] || return 1
		count_util=$(( (count * 100) / max_count ))
	fi
	if [ "$max_bytes" -gt 0 ]; then
		[ $((bytes + message_bytes)) -le "$max_bytes" ] || return 1
		bytes_util=$(( (bytes * 100) / max_bytes ))
	fi
	util="$count_util"
	[ "$bytes_util" -gt "$util" ] && util="$bytes_util"

	local marker="$queue_dir/.capacity_pressure"
	if [ -f "$marker" ]; then
		if [ "$util" -le "$low" ]; then
			rm -f "$marker" 2>/dev/null || true
		else
			return 1
		fi
	fi
	if [ "$util" -ge "$high" ]; then
		printf '%s\n' "$(date +%s)" >"$marker" 2>/dev/null || true
		return 1
	fi
	return 0
}

# enqueue_audio_text TEXT [SOURCE] [SPEAKER_OVERRIDE] [RUNTIME_FENCE_JSON] [DEDUP_SCOPE]
# Runtime fence: game/runtime_id/generation/lease_id/expires_at (<=120s).
#   A fence binds the line to one live runtime; the sink refuses a fence it
#   does not understand, and a runtime-bound source without a fence.
# Dedup scope: narrows the same-text suppression to one runtime occurrence.
#   Without it the text hash is global, so a legitimate repeat in a later
#   scene or a later run is dropped instead of spoken.
#   テキストを comment queue に積む。audio_worker の _play_comment_queue が再生する。
_enqueue_audio_text_unlocked() {
	local text="${1:-}"
	local source="${2:-unknown}"
	local speaker_override="${3:-}"
	local runtime_fence="${4:-}" encoded_fence=""
	local dedup_scope="${5:-}"
	local dedup_key="" dedup_key_file=""
	COMMENT_AUDIO_ENQUEUE_RESULT=rejected
	# Source becomes a filename component; never accept paths or shell syntax.
	case "$source" in ''|hanjuku:commentary|*[!a-zA-Z0-9_.:-]*) return 1 ;; esac
	# A runtime-bound source must carry its fence, and a fence only belongs to
	# the source namespace of the game it names.  A fence that does not match
	# its source is rejected rather than silently ignored.
	local source_game="" fence_game=""
	case "$source" in
	# The speedrun corner is a fork of the same narrator and shares its source.
	hanjuku_commentary|hanjuku:commentary) source_game="hanjuku-hero hanjuku-speedrun" ;;
	trpg:*) source_game="trpg-view" ;;
	# Retired chart-659 namespace: keep it bound so old producers stay fail-closed.
	chart:chart-659) source_game="chart-659" ;;
	new-corner:*-view) source_game="${source#new-corner:}" ;;
	esac
	if [ -n "$runtime_fence" ]; then
		encoded_fence=$(python3 "$OUTBOUND_CHAT_RUNTIME_FENCE_PY" encode "$runtime_fence") || return 1
		fence_game=$(printf '%s' "$encoded_fence" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("game",""))' 2>/dev/null) || return 1
		[ -n "$source_game" ] || return 1
		[ -n "$fence_game" ] || return 1
		# source_game may list several games that share one source namespace.
		case " $source_game " in *" $fence_game "*) ;; *) return 1 ;; esac
	elif [ -n "$source_game" ]; then
		# Runtime-bound narration without a fence would play unbounded, so a
		# stopped or superseded run could still be heard.
		return 1
	fi
	[ -n "$text" ] || return 1
	local text_bytes
	text_bytes=$(printf '%s\n' "$text" | wc -c | tr -d ' ')
	if ! _comment_audio_capacity_admit "$text_bytes"; then
		COMMENT_AUDIO_ENQUEUE_RESULT=deferred
		return 0
	fi
	if ! _comment_audio_claim_enqueue_key "$text" "$dedup_scope"; then
		COMMENT_AUDIO_ENQUEUE_RESULT=coalesced
		return 0
	fi
	# Persist the dedup identity so the consumer can keep the same-text
	# suppression scoped to this occurrence instead of comparing raw text.
	if [ -n "$dedup_scope" ]; then
		dedup_key=$(_outbound_chat_hash "$dedup_scope\n$text")
	fi

	local queue_dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}"
	mkdir -p "$queue_dir" 2>/dev/null || true

	local ts
	ts=$(date +%s%N 2>/dev/null || echo "$(date +%s)${RANDOM}")
	local filename="comment_announce_${ts}_${BASHPID:-$$}_${RANDOM}_${source}.txt"
	local tmpfile="${queue_dir}/.${filename}.tmp"
	local destfile="${queue_dir}/${filename}"

	local fencefile="${destfile%.txt}.runtime_fence.json"
	local generation_metafile="${destfile%.txt}.meta.json" generation_model="${COMMENT_AUDIO_GENERATION_MODEL:-}"
	# Sidecar carrying the scoped dedup identity for the consumer.
	if [ -n "$dedup_key" ]; then
		dedup_key_file="${destfile%.txt}.dedup_key"
	fi
	if [ -n "$generation_model" ]; then
		case "$generation_model" in
		*[!A-Za-z0-9._:/-]*) return 1 ;;
		esac
		[ "${#generation_model}" -le 128 ] || return 1
	fi
	# Publish metadata first: a consumer must never see unfenced Hanjuku text.
	if [ -n "$encoded_fence" ]; then
		printf '%s\n' "$encoded_fence" > "$fencefile" 2>/dev/null || return 1
	fi
	if [ -n "$speaker_override" ]; then
		printf '%s' "$speaker_override" > "${destfile}.speaker" 2>/dev/null || true
	fi
	if [ -n "$dedup_key_file" ]; then
		printf '%s' "$dedup_key" > "$dedup_key_file" 2>/dev/null || true
	fi
	if [ -n "$generation_model" ]; then
		printf '{"model":"%s","corner":"%s"}\n' "$generation_model" "$source" >"$generation_metafile" 2>/dev/null || return 1
	else
		printf '{"corner":"%s"}\n' "$source" >"$generation_metafile" 2>/dev/null || return 1
	fi
	if ! printf '%s\n' "$text" > "$tmpfile" 2>/dev/null || ! mv "$tmpfile" "$destfile" 2>/dev/null; then
		rm -f "$tmpfile" "$fencefile" "${destfile}.speaker" "$dedup_key_file" "$generation_metafile"
		return 1
	fi
	COMMENT_AUDIO_ENQUEUE_RESULT=accepted
	return 0
}

enqueue_audio_text() {
	COMMENT_AUDIO_ENQUEUE_RESULT=rejected
	if ! _comment_audio_lock_acquire; then
		COMMENT_AUDIO_ENQUEUE_RESULT=deferred
		return 0
	fi
	_enqueue_audio_text_unlocked "$@"
	local rc=$?
	_comment_audio_lock_release
	return "$rc"
}

# enqueue_weather_audio_request REQUEST_JSON
#   Weather-corner only entrypoint. The consumer validates the request and
#   GameSwitch identity before publishing into the shared comment queue.
#   Its receipt ledger is metadata in that queue, not a second playback queue.
enqueue_weather_audio_request() {
	local request_json="${1:-}"
	[ -n "$request_json" ] || return 1
	python3 "$WEATHER_AUDIO_CONSUMER_PY" enqueue \
		--queue-dir "${COMMENT_QUEUE_DIR:-tmp/.comment_queue}" "$request_json"
}

# get_weather_audio_receipt ITEM_KEY
#   Return the durable per-item consumer receipt, or JSON null before enqueue.
get_weather_audio_receipt() {
	local item_key="${1:-}"
	[ -n "$item_key" ] || return 1
	python3 "$WEATHER_AUDIO_CONSUMER_PY" get \
		--queue-dir "${COMMENT_QUEUE_DIR:-tmp/.comment_queue}" "$item_key"
}

# enqueue_audio_file FILE [SOURCE] [SPEAKER_OVERRIDE]
#   既存のテキストファイルを comment queue にコピーして積む。
_enqueue_audio_file_unlocked() {
	local file="${1:-}"
	local source="${2:-unknown}"
	local speaker_override="${3:-}"
	COMMENT_AUDIO_ENQUEUE_RESULT=rejected
	[ -f "$file" ] && [ -s "$file" ] || return 1
	local file_bytes
	file_bytes=$(_comment_audio_file_size "$file")
	if ! _comment_audio_capacity_admit "$file_bytes"; then
		COMMENT_AUDIO_ENQUEUE_RESULT=deferred
		return 0
	fi
	# dedup by file content hash (same text file should not be enqueued twice within TTL)
	local _audio_file_hash=""
	if command -v md5 >/dev/null 2>&1; then
		_audio_file_hash=$(md5 -q "$file" 2>/dev/null || cat "$file" 2>/dev/null | md5 -q 2>/dev/null || echo "")
	else
		_audio_file_hash=$(md5sum "$file" 2>/dev/null | awk '{print $1}')
	fi
	if [ -n "$_audio_file_hash" ]; then
		if ! _comment_audio_claim_enqueue_key "$_audio_file_hash"; then
			COMMENT_AUDIO_ENQUEUE_RESULT=coalesced
			return 0
		fi
	else
		# fallback: hash file content via _outbound_chat_hash
		local _content
		_content=$(cat "$file" 2>/dev/null || echo "")
		if [ -n "$_content" ] && ! _comment_audio_claim_enqueue_key "$_content"; then
			COMMENT_AUDIO_ENQUEUE_RESULT=coalesced
			return 0
		fi
	fi

	local queue_dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}"
	mkdir -p "$queue_dir" 2>/dev/null || true

	local ts
	ts=$(date +%s%N 2>/dev/null || echo "$(date +%s)${RANDOM}")
	local filename="comment_announce_${ts}_${source}.txt"
	local destfile="${queue_dir}/${filename}"

	cp "$file" "$destfile" 2>/dev/null || return 1

	if [ -n "$speaker_override" ]; then
		printf '%s' "$speaker_override" > "${destfile}.speaker" 2>/dev/null || true
	fi
	COMMENT_AUDIO_ENQUEUE_RESULT=accepted
	return 0
}

enqueue_audio_file() {
	COMMENT_AUDIO_ENQUEUE_RESULT=rejected
	if ! _comment_audio_lock_acquire; then
		COMMENT_AUDIO_ENQUEUE_RESULT=deferred
		return 0
	fi
	_enqueue_audio_file_unlocked "$@"
	local rc=$?
	_comment_audio_lock_release
	return "$rc"
}

outbound_queue_cleanup_sent() {
	local max_age="${1:-3600}"
	local now
	now=$(date +%s)
	for f in "$OUTBOUND_CHAT_SENT_DIR"/*.msg; do
		[ -f "$f" ] || continue
		local mtime
		mtime=$(stat -f %m "$f" 2>/dev/null) \
			|| mtime=$(stat -c %Y "$f" 2>/dev/null) \
			|| mtime="$now"
		local age=$((now - mtime))
		if [ "$age" -gt "$max_age" ]; then
			rm -f "$f"
		fi
	done
}
