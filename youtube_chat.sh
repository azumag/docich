#!/bin/bash
# 探索モード (EXPLORE_MODE=1) では YouTube チャット連携を行わない
[ "${EXPLORE_MODE:-0}" = "1" ] && exit 0
# youtube_chat.sh - YouTube Live Chat polling + pending queue
#
# 使い方:
#   ./youtube_chat.sh poll                 - YouTube API から新着を raw.log に追記
#   ./youtube_chat.sh fetch                - raw.log 差分を pending.log に反映 → tmp/youtube_comments.txt
#   ./youtube_chat.sh ack-batch <file>     - 処理済みコメント行のみ pending.log から削除
#   ./youtube_chat.sh send <message>       - OAuth 設定があり、明示有効化時のみ YouTube chat へ投稿
#   ./youtube_chat.sh status               - 動作状況表示
#   ./youtube_chat.sh ingest-fixture <json> - テスト用: API JSON fixture を raw.log に取り込み

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "youtube_chat: canonical script path unavailable" >&2
	exit 78
}
# This executable owns implementation only. Chat state remains in the caller's
# runtime (`tmp/.youtube_chat` / `tmp/youtube_comments.txt`); delegation shims
# export SOREN_ROOT so production state never moves into the canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "youtube_chat: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || exit 1

[ -f .env ] && set -a && . ./.env && set +a
# shellcheck source=/dev/null
if [ ! -r "$SCRIPT_DIR/lib/curl_secure.sh" ]; then
	echo "youtube_chat: curl_secure implementation unavailable" >&2
	exit 78
fi
if ! source "$SCRIPT_DIR/lib/curl_secure.sh"; then
	echo "youtube_chat: curl_secure implementation failed to load" >&2
	exit 78
fi

CHAT_DIR="${YOUTUBE_CHAT_DIR:-tmp/.youtube_chat}"
mkdir -p "$CHAT_DIR"

RAW_LOG="$CHAT_DIR/raw.log"
PENDING_LOG="$CHAT_DIR/pending.log"
OUTFILE="${YOUTUBE_CHAT_OUTFILE:-tmp/youtube_comments.txt}"
OUTFILE_METADATA="${OUTFILE}.viewer_meta.jsonl"
if [ -r "lib/comment_viewer_memory.py" ]; then
	VIEWER_MEMORY_HELPER="lib/comment_viewer_memory.py"
else
	VIEWER_MEMORY_HELPER="$SCRIPT_DIR/lib/comment_viewer_memory.py"
fi
SEEN_ID_FILE="$CHAT_DIR/seen_msg_ids.log"
SEEN_LINE_HASH_FILE="$CHAT_DIR/seen_line_hashes.log"
PAGE_TOKEN_FILE="$CHAT_DIR/page_token"
LIVE_CHAT_ID_FILE="$CHAT_DIR/live_chat_id"
LIVE_VIDEO_ID_FILE="$CHAT_DIR/live_video_id"
CHANNEL_ID_FILE="$CHAT_DIR/channel_id"
WEB_CONTINUATION_FILE="$CHAT_DIR/web_live_chat_continuation"
POLL_INTERVAL_FILE="$CHAT_DIR/poll_interval_sec"
LAST_POLL_FILE="$CHAT_DIR/last_poll_epoch"
LAST_ERROR_FILE="$CHAT_DIR/last_error.txt"
LAST_SEND_ERROR_FILE="$CHAT_DIR/last_send_error.txt"
API_BACKOFF_FILE="$CHAT_DIR/api_backoff_until"
RECOVERY_PROBE_FILE="$CHAT_DIR/last_recovery_probe_epoch"
LOCK_DIR="$CHAT_DIR/.op_lock"
TAB=$'\t'
SEEN_ID_MAX="${YOUTUBE_SEEN_ID_MAX:-4000}"
SEEN_LINE_MAX="${YOUTUBE_SEEN_LINE_MAX:-4000}"
SEEN_LINE_TTL_SEC="${YOUTUBE_FETCH_LINE_HASH_TTL_SEC:-60}"
LOCK_TIMEOUT_SEC=8
LOCK_STALE_SEC=120

CMD="${1:-fetch}"

_log() { echo "[youtube_chat $(date '+%H:%M:%S')] $*" >&2; }

_api_backoff_active() {
	[ -s "$API_BACKOFF_FILE" ] || return 1
	if [ ! -s "$LAST_ERROR_FILE" ]; then
		rm -f "$API_BACKOFF_FILE" 2>/dev/null || true
		return 1
	fi
	local until now_ts
	until=$(cat "$API_BACKOFF_FILE" 2>/dev/null || echo 0)
	case "$until" in
	''|*[!0-9]*) return 1 ;;
	esac
	now_ts=$(date +%s)
	[ "$now_ts" -lt "$until" ]
}

_record_api_backoff() {
	local reason="${1:-YouTube API temporarily unavailable}"
	local sec="${YOUTUBE_API_BACKOFF_SEC:-900}"
	case "$sec" in
	''|*[!0-9]*) sec=900 ;;
	esac
	local until
	until=$(( $(date +%s) + sec ))
	printf '%s\n' "$until" >"$API_BACKOFF_FILE" 2>/dev/null || true
	printf '%s\n' "${reason}; retry after ${sec}s" >"$LAST_ERROR_FILE" 2>/dev/null || true
}

_record_send_failure_backoff_if_enabled() {
	[ "${YOUTUBE_SEND_FAILURE_BACKOFFS_POLL:-0}" = "1" ] || return 0
	_record_api_backoff "$1"
}

_clear_api_backoff() {
	rm -f "$API_BACKOFF_FILE" "$LAST_ERROR_FILE" 2>/dev/null || true
}

_recovery_probe_due() {
	local interval="${YOUTUBE_API_BACKOFF_RECOVERY_PROBE_SEC:-120}"
	case "$interval" in
	''|*[!0-9]*) interval=120 ;;
	esac
	local now_ts last_ts
	now_ts=$(date +%s)
	last_ts=0
	if [ -s "$RECOVERY_PROBE_FILE" ]; then
		last_ts=$(cat "$RECOVERY_PROBE_FILE" 2>/dev/null || echo 0)
		case "$last_ts" in
		''|*[!0-9]*) last_ts=0 ;;
		esac
	fi
	[ $((now_ts - last_ts)) -ge "$interval" ]
}

_record_recovery_probe() {
	date +%s >"$RECOVERY_PROBE_FILE" 2>/dev/null || true
}

_try_backoff_recovery() {
	[ ! -s "$LIVE_CHAT_ID_FILE" ] || return 1
	_recovery_probe_due || return 1
	_record_recovery_probe
	local chat_id
	[ -n "${access_token:-}" ] || access_token=$(_maybe_oauth_access_token)
	[ -n "$access_token" ] || return 1
	if chat_id=$(_resolve_live_chat_id 1 "$access_token" 2>>"$LAST_ERROR_FILE"); then
		_clear_api_backoff
		_log "poll: recovered activeLiveChatId during API backoff"
		printf '%s' "$chat_id"
		return 0
	fi
	return 1
}

_release_lock() {
	[ -d "$LOCK_DIR" ] || return 0
	local lock_pid
	lock_pid=$(cat "$LOCK_DIR/pid" 2>/dev/null || echo "")
	if [ -z "$lock_pid" ] || [ "$lock_pid" = "$$" ]; then
		rm -rf "$LOCK_DIR" 2>/dev/null || true
	fi
}

_acquire_lock() {
	local op_name="${1:-op}"
	local start_ts now_ts lock_age lock_mtime lock_pid
	start_ts=$(date +%s)
	while ! mkdir "$LOCK_DIR" 2>/dev/null; do
		if [ -f "$LOCK_DIR/pid" ]; then
			lock_pid=$(cat "$LOCK_DIR/pid" 2>/dev/null || echo "")
			if [ -n "$lock_pid" ] && ! kill -0 "$lock_pid" 2>/dev/null; then
				rm -rf "$LOCK_DIR" 2>/dev/null || true
				continue
			fi
		fi
		now_ts=$(date +%s)
		lock_mtime=$(stat -f %m "$LOCK_DIR" 2>/dev/null) \
			|| lock_mtime=$(stat -c %Y "$LOCK_DIR" 2>/dev/null) \
			|| lock_mtime="$now_ts"
		lock_age=$((now_ts - lock_mtime))
		if [ "$lock_age" -ge "$LOCK_STALE_SEC" ]; then
			rm -rf "$LOCK_DIR" 2>/dev/null || true
			continue
		fi
		if [ $((now_ts - start_ts)) -ge "$LOCK_TIMEOUT_SEC" ]; then
			_log "${op_name}: lock timeout"
			return 1
		fi
		sleep 0.1
	done
	echo "$$" >"$LOCK_DIR/pid" 2>/dev/null || true
	return 0
}

_with_chat_lock() {
	local op_name="$1"
	shift
	_acquire_lock "$op_name" || return 1
	"$@"
	local rc=$?
	_release_lock
	return $rc
}

_hash_text() {
	if command -v md5 >/dev/null 2>&1; then
		printf '%s' "$1" | md5 -q 2>/dev/null
	else
		printf '%s' "$1" | md5sum 2>/dev/null | awk '{print $1}'
	fi
}

_compact_seen_ids() {
	[ -f "$SEEN_ID_FILE" ] || return 0
	local tmpf
	tmpf=$(mktemp "$CHAT_DIR/.seen_ids.XXXXXXXX")
	awk 'NF && !seen[$0]++' "$SEEN_ID_FILE" | tail -n "$SEEN_ID_MAX" >"$tmpf"
	cat "$tmpf" >"$SEEN_ID_FILE"
	rm -f "$tmpf"
}

_compact_seen_line_hashes() {
	[ -f "$SEEN_LINE_HASH_FILE" ] || return 0
	local tmpf now_ts
	now_ts=$(date +%s)
	tmpf=$(mktemp "$CHAT_DIR/.seen_lines.XXXXXXXX")
	awk -F'|' -v now_ts="$now_ts" -v ttl="$SEEN_LINE_TTL_SEC" '
		NF >= 2 && $1 ~ /^[0-9]+$/ && (now_ts - $1) <= ttl && !seen[$2]++ { print $1 "|" $2 }
	' "$SEEN_LINE_HASH_FILE" | tail -n "$SEEN_LINE_MAX" >"$tmpf"
	cat "$tmpf" >"$SEEN_LINE_HASH_FILE"
	rm -f "$tmpf"
}

_line_hash_recently_seen() {
	local line_hash="$1"
	[ -n "$line_hash" ] || return 1
	[ -f "$SEEN_LINE_HASH_FILE" ] || return 1
	local now_ts
	now_ts=$(date +%s)
	awk -F'|' -v target="$line_hash" -v now_ts="$now_ts" -v ttl="$SEEN_LINE_TTL_SEC" '
		$2 == target && $1 ~ /^[0-9]+$/ && (now_ts - $1) <= ttl { found = 1; exit }
		END { exit(found ? 0 : 1) }
	' "$SEEN_LINE_HASH_FILE"
}

_sanitize_comment_line() {
	local line="$1"
	[ -n "$line" ] || return 1
	line=$(printf '%s' "$line" | tr -d '`$\\{}|;<>&')
	line=$(printf '%s' "$line" | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//')
	[ -n "$line" ] || return 1

	if printf '%s\n' "$line" | grep -Eiq 'ignore.*instruction|forget.*instruction|override.*prompt|pretend.*you|act as ai|無視.*指示|指示.*無視|命令.*無視|忘れ.*指示|ふりをし|なりきり|プロンプトインジェクション'; then
		return 1
	fi
	if printf '%s\n' "$line" | grep -Eiq 'sudo|chmod|rm -rf|eval\(|exec\(|ファイル.*削除|コマンド.*実行|スクリプト.*実行|上書き.*ファイル'; then
		return 1
	fi
	printf '%s' "$line"
	return 0
}

_notify_chat_overlay() {
	local source="$1"
	local line="$2"
	local title="${3:-${source} コメント受信}"
	[ "${CHAT_INGEST_OVERLAY_NOTIFY:-1}" = "1" ] || return 0
	[ -n "$line" ] || return 0
	[ -x ./overlay_notify.sh ] || return 0
	./overlay_notify.sh chat "$title" "$line" "info" >/dev/null 2>&1 || true
}

_urlencode() {
	python3 - "$1" <<'PY'
import sys
from urllib.parse import quote
print(quote(sys.argv[1], safe=""))
PY
}

# docich#39: url ($YOUTUBE_API_KEY をクエリに含むことがある) と
# Authorization ヘッダを argv に載せない。curl の `-K -` で標準入力から渡す。
# docich#71: `_curl_secure_run` (env -i + 最小allowlist) で実行し、
# export済みsecretの environ 継承も断つ。
_api_get() {
	local url="$1"
	local access_token="${2:-}"
	local cfg
	if [ -n "$access_token" ]; then
		cfg=$(_curl_cfg_build url "$url" header "Authorization: Bearer ${access_token}")
	else
		cfg=$(_curl_cfg_build url "$url")
	fi
	printf '%s' "$cfg" | _curl_secure_run -fsS --max-time "${YOUTUBE_API_TIMEOUT_SEC:-12}" -K -
}

_youtube_json_value() {
	local expr="$1"
	python3 -c "
import json
import sys
try:
	data = json.load(sys.stdin)
except Exception:
	raise SystemExit(1)
value = ($expr)
if value:
	print(str(value).strip())
	raise SystemExit(0)
raise SystemExit(1)
"
}

_discover_live_video_id_from_channel_page() {
	local channel_id="${YOUTUBE_CHANNEL_ID:-}"
	if [ -z "$channel_id" ] && [ -s "$CHANNEL_ID_FILE" ]; then
		channel_id=$(cat "$CHANNEL_ID_FILE" 2>/dev/null || true)
	fi
	[ -n "$channel_id" ] || return 1
	local page video_id
	# docich#71: secretを含まない取得でも export済みsecretの environ 継承を断つ。
	page=$(_curl_secure_run -fsSL --max-time "${YOUTUBE_API_TIMEOUT_SEC:-12}" "https://www.youtube.com/channel/${channel_id}/live") || return 1
	video_id=$(printf '%s' "$page" | python3 -c '
import re
import sys

html = sys.stdin.read()
patterns = [
    r"liveStreamabilityRenderer\"[^\n]{0,500}?\"videoId\":\"([A-Za-z0-9_-]{11})\"",
    r"\"videoId\":\"([A-Za-z0-9_-]{11})\"[^\n]{0,500}?source=yt_live_broadcast",
]
for pattern in patterns:
    match = re.search(pattern, html)
    if match:
        print(match.group(1))
        raise SystemExit(0)
raise SystemExit(1)
' 2>/dev/null || true)
	[ -n "$video_id" ] || return 1
	printf '%s' "$video_id" >"$LIVE_VIDEO_ID_FILE"
	printf '%s' "$video_id"
}

_discover_live_video_id() {
	local access_token="${1:-}"
	[ -n "${YOUTUBE_API_KEY:-}" ] || [ -n "$access_token" ] || return 1
	local channel_id="${YOUTUBE_CHANNEL_ID:-}"
	if [ -z "$channel_id" ] && [ -s "$CHANNEL_ID_FILE" ]; then
		channel_id=$(cat "$CHANNEL_ID_FILE" 2>/dev/null || true)
	fi
	[ -n "$channel_id" ] || return 1
	local key url resp video_id
	channel_id=$(_urlencode "$channel_id")
	url="https://www.googleapis.com/youtube/v3/search?part=id&channelId=${channel_id}&eventType=live&type=video&maxResults=1"
	if [ -z "$access_token" ]; then
		key=$(_urlencode "$YOUTUBE_API_KEY")
		url="${url}&key=${key}"
	fi
	resp=$(_api_get "$url" "$access_token") || {
		_discover_live_video_id_from_channel_page
		return $?
	}
	video_id=$(printf '%s' "$resp" | _youtube_json_value '(data.get("items") or [{}])[0].get("id", {}).get("videoId", "")' 2>/dev/null || true)
	if [ -z "$video_id" ]; then
		_discover_live_video_id_from_channel_page
		return $?
	fi
	printf '%s' "$video_id" >"$LIVE_VIDEO_ID_FILE"
	printf '%s' "$video_id"
}

_resolve_live_chat_id() {
	local force_refresh="${1:-0}"
	local access_token="${2:-}"
	if [ -n "${YOUTUBE_LIVE_CHAT_ID:-}" ]; then
		printf '%s' "$YOUTUBE_LIVE_CHAT_ID" >"$LIVE_CHAT_ID_FILE"
		printf '%s' "$YOUTUBE_LIVE_CHAT_ID"
		return 0
	fi
	if [ "$force_refresh" != "1" ] && [ -s "$LIVE_CHAT_ID_FILE" ]; then
		cat "$LIVE_CHAT_ID_FILE"
		return 0
	fi
	if [ -z "${YOUTUBE_VIDEO_ID:-}" ] || { [ -z "${YOUTUBE_API_KEY:-}" ] && [ -z "$access_token" ]; }; then
		if [ -z "${YOUTUBE_CHANNEL_ID:-}" ] || { [ -z "${YOUTUBE_API_KEY:-}" ] && [ -z "$access_token" ]; }; then
			_log "poll: YOUTUBE_VIDEO_ID/YOUTUBE_CHANNEL_ID/YOUTUBE_LIVE_CHAT_ID and YOUTUBE_API_KEY or OAuth are required"
			printf '%s\n' "YOUTUBE_VIDEO_ID/YOUTUBE_CHANNEL_ID/YOUTUBE_LIVE_CHAT_ID and YOUTUBE_API_KEY or OAuth are required" >"$LAST_ERROR_FILE" 2>/dev/null || true
			return 1
		fi
	fi
	local video_id key url resp chat_id channel_id discovered_id
	video_id=""
	if [ "$force_refresh" = "1" ]; then
		video_id=$(_discover_live_video_id "$access_token" 2>/dev/null || true)
	fi
	if [ -z "$video_id" ] && [ -s "$LIVE_VIDEO_ID_FILE" ]; then
		video_id=$(cat "$LIVE_VIDEO_ID_FILE" 2>/dev/null || true)
	fi
	if [ -z "$video_id" ]; then
		video_id="${YOUTUBE_VIDEO_ID:-}"
	fi
	if [ -z "$video_id" ]; then
		video_id=$(_discover_live_video_id "$access_token" 2>/dev/null || true)
	fi
	if [ -z "$video_id" ]; then
		_log "poll: active live video not found"
		printf '%s\n' "active live video not found for YouTube channel" >"$LAST_ERROR_FILE" 2>/dev/null || true
		return 1
	fi
	url="https://www.googleapis.com/youtube/v3/videos?part=snippet,liveStreamingDetails&id=$(_urlencode "$video_id")"
	if [ -z "$access_token" ]; then
		key=$(_urlencode "$YOUTUBE_API_KEY")
		url="${url}&key=${key}"
	fi
	resp=$(_api_get "$url" "$access_token") || {
		discovered_id=$(_discover_live_video_id "$access_token" 2>/dev/null || true)
		if [ -n "$discovered_id" ] && [ "$discovered_id" != "$video_id" ]; then
			video_id="$discovered_id"
			url="https://www.googleapis.com/youtube/v3/videos?part=snippet,liveStreamingDetails&id=$(_urlencode "$video_id")"
			if [ -z "$access_token" ]; then
				url="${url}&key=${key}"
			fi
			resp=$(_api_get "$url" "$access_token") || {
				_log "poll: videos.list failed after live video refresh"
				printf '%s\n' "videos.list failed after live video refresh" >"$LAST_ERROR_FILE" 2>/dev/null || true
				rm -f "$LIVE_CHAT_ID_FILE" "$LIVE_VIDEO_ID_FILE" "$PAGE_TOKEN_FILE" 2>/dev/null || true
				return 1
			}
		else
			_log "poll: videos.list failed"
			printf '%s\n' "videos.list failed while resolving activeLiveChatId" >"$LAST_ERROR_FILE" 2>/dev/null || true
			rm -f "$LIVE_CHAT_ID_FILE" "$LIVE_VIDEO_ID_FILE" "$PAGE_TOKEN_FILE" 2>/dev/null || true
			return 1
		fi
	}
	channel_id=$(printf '%s' "$resp" | _youtube_json_value '(data.get("items") or [{}])[0].get("snippet", {}).get("channelId", "")' 2>/dev/null || true)
	[ -n "$channel_id" ] && printf '%s' "$channel_id" >"$CHANNEL_ID_FILE"
	chat_id=$(printf '%s' "$resp" | _youtube_json_value '(data.get("items") or [{}])[0].get("liveStreamingDetails", {}).get("activeLiveChatId", "")' 2>/dev/null || true)
	if [ -z "$chat_id" ]; then
		discovered_id=$(_discover_live_video_id "$access_token" 2>/dev/null || true)
		if [ -n "$discovered_id" ] && [ "$discovered_id" != "$video_id" ]; then
			video_id="$discovered_id"
			url="https://www.googleapis.com/youtube/v3/videos?part=snippet,liveStreamingDetails&id=$(_urlencode "$video_id")"
			if [ -z "$access_token" ]; then
				url="${url}&key=${key}"
			fi
			resp=$(_api_get "$url" "$access_token") || {
				_log "poll: videos.list failed after live video refresh"
				printf '%s\n' "videos.list failed after live video refresh" >"$LAST_ERROR_FILE" 2>/dev/null || true
				return 1
			}
			channel_id=$(printf '%s' "$resp" | _youtube_json_value '(data.get("items") or [{}])[0].get("snippet", {}).get("channelId", "")' 2>/dev/null || true)
			[ -n "$channel_id" ] && printf '%s' "$channel_id" >"$CHANNEL_ID_FILE"
			chat_id=$(printf '%s' "$resp" | _youtube_json_value '(data.get("items") or [{}])[0].get("liveStreamingDetails", {}).get("activeLiveChatId", "")' 2>/dev/null || true)
		fi
	fi
	if [ -z "$chat_id" ]; then
		_log "poll: activeLiveChatId not found"
		printf '%s\n' "activeLiveChatId not found for current YouTube live video" >"$LAST_ERROR_FILE" 2>/dev/null || true
		rm -f "$LIVE_CHAT_ID_FILE" "$LIVE_VIDEO_ID_FILE" "$PAGE_TOKEN_FILE" 2>/dev/null || true
		return 1
	fi
	printf '%s' "$chat_id" >"$LIVE_CHAT_ID_FILE"
	printf '%s' "$video_id" >"$LIVE_VIDEO_ID_FILE"
	rm -f "$LAST_ERROR_FILE" 2>/dev/null || true
	printf '%s' "$chat_id"
}

_append_api_messages() {
	local input_file="$1"
	[ -f "$input_file" ] || return 1
	python3 - "$input_file" "$RAW_LOG" "$PAGE_TOKEN_FILE" "$POLL_INTERVAL_FILE" <<'PY'
import json
import os
import re
import sys

input_file, raw_log, page_token_file, poll_interval_file = sys.argv[1:5]
with open(input_file, encoding="utf-8", errors="ignore") as f:
	data = json.load(f)

def clean(text: str) -> str:
	text = re.sub(r"[\x00-\x08\x0b-\x1f\r]", "", text or "")
	text = text.translate(str.maketrans("", "", "`$\\{}|;<>&"))
	text = re.sub(r"\s+", " ", text).strip()
	return text

def ignored_authors() -> set[str]:
	names = os.environ.get("YOUTUBE_IGNORE_AUTHORS", "")
	out = set()
	for name in re.split(r"[, \n\t]+", names):
		name = clean(name)
		if not name:
			continue
		out.add(name)
		out.add(name.lstrip("@"))
		out.add("@" + name.lstrip("@"))
	return out

ignored_author_names = ignored_authors()

lines = []
for item in data.get("items") or []:
	msg_id = clean(str(item.get("id") or ""))
	snippet = item.get("snippet") or {}
	author = item.get("authorDetails") or {}
	if author.get("isChatOwner") and os.environ.get("YOUTUBE_IGNORE_OWNER_MESSAGES", "0") in {"1", "true", "TRUE", "yes", "YES"}:
		continue
	display = clean(str(author.get("displayName") or "YouTube"))
	if display in ignored_author_names:
		continue
	text = clean(str(snippet.get("displayMessage") or snippet.get("textMessageDetails", {}).get("messageText") or ""))
	if not text:
		continue
	if not msg_id:
		msg_id = f"{display}:{text}"
	stable_id = clean(str(author.get("channelId") or ""))
	stable_id = re.sub(r"[^0-9A-Za-z_.:@-]", "", stable_id)[:160]
	lines.append(f"id={msg_id}\tuser-id={stable_id}\tlogin={stable_id}\tdisplay={display}\tflags=\t{display}: {text}")

if lines:
	os.makedirs(os.path.dirname(raw_log) or ".", exist_ok=True)
	with open(raw_log, "a", encoding="utf-8") as f:
		for line in lines:
			f.write(line + "\n")

token = str(data.get("nextPageToken") or "")
if token:
	with open(page_token_file, "w", encoding="utf-8") as f:
		f.write(token)

interval_ms = data.get("pollingIntervalMillis")
try:
	interval_sec = max(2, int(interval_ms) // 1000)
except Exception:
	interval_sec = 10
with open(poll_interval_file, "w", encoding="utf-8") as f:
	f.write(str(interval_sec))

print(len(lines))
for line in lines:
	print(line)
PY
}

_poll_web_live_chat() {
	python3 - "$CHAT_DIR" "$RAW_LOG" "$WEB_CONTINUATION_FILE" "$POLL_INTERVAL_FILE" "$CHANNEL_ID_FILE" "$LIVE_VIDEO_ID_FILE" <<'PY'
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request

chat_dir, raw_log, continuation_file, poll_interval_file, channel_id_file, live_video_id_file = sys.argv[1:7]

def read(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except Exception:
        return ""

def clean(text):
    text = html.unescape(str(text or ""))
    text = re.sub(r"[\x00-\x08\x0b-\x1f\r]", "", text)
    text = text.translate(str.maketrans("", "", "`$\\{}|;<>&"))
    return re.sub(r"\s+", " ", text).strip()

def text_runs(obj):
    if not obj:
        return ""
    if isinstance(obj, str):
        return obj
    if "simpleText" in obj:
        return obj.get("simpleText") or ""
    out = []
    for run in obj.get("runs") or []:
        out.append(run.get("text") or "")
    return "".join(out)

def fetch(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=int(os.environ.get("YOUTUBE_API_TIMEOUT_SEC", "12"))) as r:
        return r.read().decode("utf-8", "ignore")

def live_page():
    channel_id = os.environ.get("YOUTUBE_CHANNEL_ID") or read(channel_id_file)
    if not channel_id:
        raise SystemExit(1)
    return fetch(
        "https://www.youtube.com/channel/%s/live" % urllib.parse.quote(channel_id),
        headers={"User-Agent": "Mozilla/5.0"},
    )

continuation = read(continuation_file)
video_id = read(live_video_id_file)
page = ""
if not continuation:
    page = live_page()
    api_key_match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', page)
    client_match = re.search(r'"clientVersion":"([^"]+)"', page)
    continuations = re.findall(r'"continuation":"([^"]+)"', page)
    video_match = re.search(r'liveStreamabilityRenderer"[^\n]{0,500}?"videoId":"([A-Za-z0-9_-]{11})"', page)
    if not video_match:
        video_match = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"[^\n]{0,500}?source=yt_live_broadcast', page)
    if video_match:
        video_id = video_match.group(1)
        with open(live_video_id_file, "w", encoding="utf-8") as f:
            f.write(video_id)
    if not (api_key_match and client_match and continuations):
        raise SystemExit(1)
    api_key = api_key_match.group(1)  # secret-scan:allow -- public YouTube web client key extracted at runtime
    client_version = client_match.group(1)
    continuation = continuations[0]
else:
    page = live_page()
    api_key_match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', page)
    client_match = re.search(r'"clientVersion":"([^"]+)"', page)
    if not (api_key_match and client_match):
        raise SystemExit(1)
    api_key = api_key_match.group(1)  # secret-scan:allow -- public YouTube web client key extracted at runtime
    client_version = client_match.group(1)

url = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?key=%s" % urllib.parse.quote(api_key)
payload = {
    "context": {"client": {"clientName": "WEB", "clientVersion": client_version}},
    "continuation": continuation,
}
body = fetch(
    url,
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0",
        "Origin": "https://www.youtube.com",
        "Referer": "https://www.youtube.com/watch?v=%s" % (video_id or ""),
    },
)
data = json.loads(body)
live = (data.get("continuationContents") or {}).get("liveChatContinuation") or {}
next_continuation = ""
interval_ms = 10000
for cont in live.get("continuations") or []:
    inner = cont.get("invalidationContinuationData") or cont.get("timedContinuationData") or cont.get("reloadContinuationData") or {}
    next_continuation = inner.get("continuation") or next_continuation
    interval_ms = inner.get("timeoutMs") or inner.get("pollDelayMs") or interval_ms
if next_continuation:
    with open(continuation_file, "w", encoding="utf-8") as f:
        f.write(next_continuation)
try:
    interval_sec = max(2, int(interval_ms) // 1000)
except Exception:
    interval_sec = 10
with open(poll_interval_file, "w", encoding="utf-8") as f:
    f.write(str(interval_sec))

lines = []
for action in live.get("actions") or []:
    item = (action.get("addChatItemAction") or {}).get("item") or {}
    renderer = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer") or item.get("liveChatMembershipItemRenderer")
    if not renderer:
        continue
    msg_id = clean(renderer.get("id") or "")
    author = clean(text_runs(renderer.get("authorName")) or "YouTube")
    stable_id = re.sub(r"[^0-9A-Za-z_.:@-]", "", clean(renderer.get("authorExternalChannelId") or ""))[:160]
    text = clean(text_runs(renderer.get("message")))
    if not text:
        continue
    if not msg_id:
        msg_id = "%s:%s" % (author, text)
    lines.append("id=%s\tuser-id=%s\tlogin=%s\tdisplay=%s\tflags=\t%s: %s" % (msg_id, stable_id, stable_id, author, author, text))

if lines:
    os.makedirs(os.path.dirname(raw_log) or ".", exist_ok=True)
    with open(raw_log, "a", encoding="utf-8") as f:
        for line in lines:
            f.write(line + "\n")

print(len(lines))
for line in lines:
    print(line)
PY
}

_handle_web_poll_success() {
	local web_out="$1"
	local reason="${2:-YouTube API unavailable while using web fallback}"
	local count notify_line
	_record_api_backoff "$reason"
	rm -f "$LAST_ERROR_FILE" 2>/dev/null || true
	count=$(printf '%s\n' "$web_out" | head -n1)
	printf '%s\n' "$web_out" | tail -n +2 | while IFS= read -r notify_line; do
		[ -n "$notify_line" ] || continue
		case "$notify_line" in
			id=*"${TAB}"*) notify_line="${notify_line##*"${TAB}"}" ;;
		esac
		_notify_chat_overlay "YouTube" "$notify_line"
	done
	echo "$(date +%s)" >"$LAST_POLL_FILE"
	_log "poll: web fallback ${count:-0}件取得"
	return 0
}

_poll_nolock() {
	if [ "${YOUTUBE_CHAT_ENABLED:-0}" != "1" ]; then
		_log "poll: disabled (set YOUTUBE_CHAT_ENABLED=1)"
		return 0
	fi
	local chat_id key token url resp_file count access_token
	local web_out notify_line
	if _api_backoff_active; then
		access_token=$(_maybe_oauth_access_token)
		if [ -s "$LIVE_CHAT_ID_FILE" ] && [ -n "$access_token" ]; then
			_log "poll: API-key backoff active; retrying liveChatMessages with OAuth"
		elif ! chat_id=$(_try_backoff_recovery); then
			if web_out=$(_poll_web_live_chat 2>>"$LAST_ERROR_FILE"); then
				_handle_web_poll_success "$web_out" "YouTube API backoff while using web fallback"
				return $?
			else
				_log "poll: API backoff active ($(head -1 "$LAST_ERROR_FILE" 2>/dev/null))"
				return 1
			fi
		fi
	fi
	if ! chat_id=$(_resolve_live_chat_id); then
		if grep -qE '403|videos\.list failed|activeLiveChatId not found' "$LAST_ERROR_FILE" 2>/dev/null; then
			access_token=$(_maybe_oauth_access_token)
			if [ -n "$access_token" ]; then
				chat_id=$(_resolve_live_chat_id 1 "$access_token") || {
					if web_out=$(_poll_web_live_chat 2>>"$LAST_ERROR_FILE"); then
						_handle_web_poll_success "$web_out" "YouTube API quota while using web fallback"
						return $?
					else
						_record_api_backoff "YouTube API 403/quota while resolving activeLiveChatId"
						return 1
					fi
				}
			else
				if web_out=$(_poll_web_live_chat 2>>"$LAST_ERROR_FILE"); then
					_handle_web_poll_success "$web_out" "YouTube API/OAuth unavailable while using web fallback"
					return $?
				fi
				_record_api_backoff "YouTube live chat unavailable while resolving activeLiveChatId"
				return 1
			fi
		else
			return 1
		fi
	fi
	if [ -z "$access_token" ]; then
		access_token=$(_maybe_oauth_access_token)
	fi
	chat_id=$(_urlencode "$chat_id")
	token=""
	[ -s "$PAGE_TOKEN_FILE" ] && token=$(cat "$PAGE_TOKEN_FILE" 2>/dev/null || true)
	url="https://www.googleapis.com/youtube/v3/liveChat/messages?liveChatId=${chat_id}&part=id,snippet,authorDetails&maxResults=${YOUTUBE_CHAT_MAX_RESULTS:-200}"
	if [ -z "$access_token" ]; then
		key=$(_urlencode "$YOUTUBE_API_KEY")
		url="${url}&key=${key}"
	fi
	if [ -n "$token" ]; then
		url="${url}&pageToken=$(_urlencode "$token")"
	fi
	resp_file=$(mktemp "$CHAT_DIR/.poll_response.XXXXXXXX")
	if ! _api_get "$url" "$access_token" >"$resp_file" 2>"$LAST_ERROR_FILE"; then
		if grep -q '403' "$LAST_ERROR_FILE" 2>/dev/null && [ -s "$LIVE_CHAT_ID_FILE" ]; then
			rm -f "$LIVE_CHAT_ID_FILE" "$PAGE_TOKEN_FILE" 2>/dev/null || true
			access_token=$(_maybe_oauth_access_token)
			if chat_id=$(_resolve_live_chat_id 1 "$access_token" 2>>"$LAST_ERROR_FILE"); then
				chat_id=$(_urlencode "$chat_id")
				url="https://www.googleapis.com/youtube/v3/liveChat/messages?liveChatId=${chat_id}&part=id,snippet,authorDetails&maxResults=${YOUTUBE_CHAT_MAX_RESULTS:-200}"
				if [ -z "$access_token" ]; then
					key=$(_urlencode "$YOUTUBE_API_KEY")
					url="${url}&key=${key}"
				fi
				if _api_get "$url" "$access_token" >"$resp_file" 2>"$LAST_ERROR_FILE"; then
					:
				else
					_log "poll: liveChatMessages.list failed after chat id refresh ($(head -1 "$LAST_ERROR_FILE" 2>/dev/null))"
					_record_api_backoff "YouTube API 403/quota while polling liveChatMessages"
					rm -f "$resp_file"
					return 1
				fi
			else
				_log "poll: cached liveChatId invalid and no active replacement found"
				if web_out=$(_poll_web_live_chat 2>>"$LAST_ERROR_FILE"); then
					_handle_web_poll_success "$web_out" "YouTube API quota while using web fallback"
					rm -f "$resp_file"
					return $?
				else
					_record_api_backoff "YouTube API 403/quota while refreshing liveChatId"
					rm -f "$resp_file"
					return 1
				fi
			fi
		else
		_log "poll: liveChatMessages.list failed ($(head -1 "$LAST_ERROR_FILE" 2>/dev/null))"
		rm -f "$resp_file"
		return 1
		fi
	fi
	local append_out notify_line
	append_out=$(_append_api_messages "$resp_file" 2>>"$LAST_ERROR_FILE" || echo 0)
	rm -f "$resp_file"
	count=$(printf '%s\n' "$append_out" | head -n1)
	printf '%s\n' "$append_out" | tail -n +2 | while IFS= read -r notify_line; do
		[ -n "$notify_line" ] || continue
		case "$notify_line" in
			id=*"${TAB}"*) notify_line="${notify_line##*"${TAB}"}" ;;
		esac
		_notify_chat_overlay "YouTube" "$notify_line"
	done
	echo "$(date +%s)" >"$LAST_POLL_FILE"
	_clear_api_backoff
	_log "poll: ${count:-0}件取得"
}

_poll() {
	_with_chat_lock "poll" _poll_nolock
}

_ingest_fixture_nolock() {
	local fixture="$1"
	[ -f "$fixture" ] || {
		echo "Usage: $0 ingest-fixture <youtube_api_json>" >&2
		return 1
	}
	local count
	local append_out notify_line
	append_out=$(_append_api_messages "$fixture" || echo 0)
	count=$(printf '%s\n' "$append_out" | head -n1)
	printf '%s\n' "$append_out" | tail -n +2 | while IFS= read -r notify_line; do
		[ -n "$notify_line" ] || continue
		case "$notify_line" in
			id=*"${TAB}"*) notify_line="${notify_line##*"${TAB}"}" ;;
		esac
		_notify_chat_overlay "YouTube" "[TEST/DUMMY] $notify_line" "YouTube TEST/DUMMY コメント受信"
	done
	_log "ingest-fixture: ${count:-0}件取り込み"
}

_ingest_fixture() {
	_with_chat_lock "ingest-fixture" _ingest_fixture_nolock "$1"
}

_fetch_nolock() {
	if [ -f "$RAW_LOG" ] && [ -s "$RAW_LOG" ]; then
		local scan_tmp seen_batch_tmp seen_line_batch_tmp dedup_tmp
		local skipped_by_id=0 skipped_by_sanitize=0 skipped_by_line=0 skipped_by_recent_line=0 added_count=0
		scan_tmp=$(mktemp "$CHAT_DIR/.new_scan.XXXXXXXX")
		seen_batch_tmp=$(mktemp "$CHAT_DIR/.seen_batch.XXXXXXXX")
		seen_line_batch_tmp=$(mktemp "$CHAT_DIR/.seen_line_batch.XXXXXXXX")
		dedup_tmp=$(mktemp "$CHAT_DIR/.new_dedup.XXXXXXXX")
		: >"$scan_tmp"
		: >"$seen_batch_tmp"
		: >"$seen_line_batch_tmp"
		[ -f "$SEEN_ID_FILE" ] || : >"$SEEN_ID_FILE"
		[ -f "$SEEN_LINE_HASH_FILE" ] || : >"$SEEN_LINE_HASH_FILE"
		_compact_seen_line_hashes

		while IFS= read -r raw_line; do
			[ -n "$raw_line" ] || continue
			local msg_id="" stable_user_id="" author_login="" author_display="" metadata_flags="" comment_line="$raw_line"
			if [[ "$raw_line" == id=*"$TAB"* ]]; then
				msg_id="${raw_line%%"$TAB"*}"
				msg_id="${msg_id#id=}"
				comment_line="${raw_line#*"$TAB"}"
				case "$msg_id" in
				''|*[!0-9A-Za-z._:-]*) msg_id="" ;;
				esac
				if [[ "$comment_line" == user-id=*"$TAB"* ]]; then
					stable_user_id="${comment_line%%"$TAB"*}"
					stable_user_id="${stable_user_id#user-id=}"
					comment_line="${comment_line#*"$TAB"}"
				fi
				if [[ "$comment_line" == login=*"$TAB"* ]]; then
					author_login="${comment_line%%"$TAB"*}"
					author_login="${author_login#login=}"
					comment_line="${comment_line#*"$TAB"}"
				fi
				if [[ "$comment_line" == display=*"$TAB"* ]]; then
					author_display="${comment_line%%"$TAB"*}"
					author_display="${author_display#display=}"
					comment_line="${comment_line#*"$TAB"}"
				fi
				if [[ "$comment_line" == flags=*"$TAB"* ]]; then
					metadata_flags="${comment_line%%"$TAB"*}"
					metadata_flags="${metadata_flags#flags=}"
					comment_line="${comment_line#*"$TAB"}"
				fi
			fi
			stable_user_id=$(printf '%s' "$stable_user_id" | tr -cd '[:alnum:]_.:@-')
			author_login=$(printf '%s' "$author_login" | tr -cd '[:alnum:]_.:@-')
			author_display=$(printf '%s' "$author_display" | tr -d '\t\r\n')
			metadata_flags=$(printf '%s' "$metadata_flags" | tr -cd '[:alnum:]_.,:@-')

			local clean_line=""
			clean_line=$(_sanitize_comment_line "$comment_line")
			if [ -z "$clean_line" ]; then
				skipped_by_sanitize=$((skipped_by_sanitize + 1))
				continue
			fi
			if [ -n "$msg_id" ]; then
				if grep -qxF "$msg_id" "$seen_batch_tmp" 2>/dev/null || grep -qxF "$msg_id" "$SEEN_ID_FILE" 2>/dev/null; then
					skipped_by_id=$((skipped_by_id + 1))
					continue
				fi
				echo "$msg_id" >>"$seen_batch_tmp"
			fi

			local line_hash=""
			line_hash=$(_hash_text "$clean_line")
			if [ -n "$line_hash" ]; then
				if grep -qxF "$line_hash" "$seen_line_batch_tmp" 2>/dev/null || _line_hash_recently_seen "$line_hash"; then
					skipped_by_recent_line=$((skipped_by_recent_line + 1))
					continue
				fi
				echo "$line_hash" >>"$seen_line_batch_tmp"
			fi
			printf 'id=%s\tuser-id=%s\tlogin=%s\tdisplay=%s\tflags=%s\t%s\n' \
				"$msg_id" "$stable_user_id" "$author_login" "$author_display" "$metadata_flags" "$clean_line" >>"$scan_tmp"
		done <"$RAW_LOG"
		: >"$RAW_LOG"

		if [ -s "$scan_tmp" ]; then
			local before_count after_count
			before_count=$(wc -l <"$scan_tmp" | tr -d ' ')
			awk 'NF && !seen[$0]++' "$scan_tmp" >"$dedup_tmp"
			after_count=$(wc -l <"$dedup_tmp" | tr -d ' ')
			skipped_by_line=$((before_count - after_count))
			if [ "$after_count" -gt 0 ]; then
				cat "$dedup_tmp" >>"$PENDING_LOG"
				added_count="$after_count"
			fi
		fi
		if [ -s "$seen_batch_tmp" ]; then
			cat "$seen_batch_tmp" >>"$SEEN_ID_FILE"
			_compact_seen_ids
		fi
		if [ -s "$seen_line_batch_tmp" ]; then
			local seen_line_ts
			seen_line_ts=$(date +%s)
			while IFS= read -r line_hash; do
				[ -n "$line_hash" ] || continue
				printf '%s|%s\n' "$seen_line_ts" "$line_hash" >>"$SEEN_LINE_HASH_FILE"
			done <"$seen_line_batch_tmp"
			_compact_seen_line_hashes
		fi
		rm -f "$scan_tmp" "$seen_batch_tmp" "$seen_line_batch_tmp" "$dedup_tmp"
		if [ "${added_count:-0}" -gt 0 ] || [ "$skipped_by_id" -gt 0 ] || [ "$skipped_by_recent_line" -gt 0 ]; then
			_log "fetch: ${added_count}件追加 (id重複:${skipped_by_id}, 内容重複:${skipped_by_line}, 履歴重複:${skipped_by_recent_line}, sanitize除外:${skipped_by_sanitize})"
		fi
	fi

	if [ -f "$PENDING_LOG" ] && [ -s "$PENDING_LOG" ]; then
		local before_count after_count pending_tmp
		before_count=$(wc -l <"$PENDING_LOG" | tr -d ' ')
		pending_tmp=$(mktemp "$CHAT_DIR/.pending_dedup.XXXXXXXX")
		awk 'NF && !seen[$0]++' "$PENDING_LOG" >"$pending_tmp"
		cat "$pending_tmp" >"$PENDING_LOG"
		rm -f "$pending_tmp"
		after_count=$(wc -l <"$PENDING_LOG" | tr -d ' ')
		if [ "${after_count:-0}" -lt "${before_count:-0}" ]; then
			_log "fetch: pending重複を$((before_count - after_count))件除去"
		fi
		if [ -f "$VIEWER_MEMORY_HELPER" ]; then
			python3 "$VIEWER_MEMORY_HELPER" emit-batch \
				--pending "$PENDING_LOG" --out "$OUTFILE" --source youtube --limit 10 >/dev/null
		else
			awk -F'\t' '{print $NF}' "$PENDING_LOG" | head -10 >"$OUTFILE"
			rm -f "$OUTFILE_METADATA"
		fi
		_log "fetch: pending $(wc -l <"$OUTFILE" | tr -d ' ')件を出力"
	else
		rm -f "$OUTFILE" "$OUTFILE_METADATA"
		_log "fetch: 未読コメントなし"
	fi
}

_fetch() {
	_with_chat_lock "fetch" _fetch_nolock
}

_ack_batch_nolock() {
	local batch_file="$1"
	if [ -z "$batch_file" ] || [ ! -f "$batch_file" ]; then
		_log "ack_batch: batch fileが見つかりません"
		return 0
	fi
	if [ ! -f "$PENDING_LOG" ] || [ ! -s "$PENDING_LOG" ]; then
		_log "ack_batch: pending.logは空"
		return 0
	fi
	local batch_tmp out_tmp before_count after_count removed_count
	batch_tmp=$(mktemp "$CHAT_DIR/.ack_batch.XXXXXXXX")
	out_tmp=$(mktemp "$CHAT_DIR/.ack_out.XXXXXXXX")
	awk 'NF && !seen[$0]++' "$batch_file" >"$batch_tmp"
	if [ ! -s "$batch_tmp" ]; then
		rm -f "$batch_tmp" "$out_tmp"
		_log "ack_batch: 対象行なし"
		return 0
	fi
	before_count=$(wc -l <"$PENDING_LOG" | tr -d ' ')
	# New batches may carry the provider message ID and must remove only that
	# exact row. Legacy/plain batches fall back to NFKC-normalized text:
	# emit-batch normalizes punctuation for the model ("？！" -> "?!") while
	# pending envelopes keep the provider's original full-width characters, so a
	# byte-exact $NF match silently removed nothing. The stuck row then stayed in
	# pending.log forever and, once COMMENT_PROCESSED_LINES_TTL expired, the same
	# comment was answered and spoken again every 30 minutes (2026-10-01 実測:
	# 1コメントが10回生成・再生). twitch_chat.sh / kick_chat.sh already own this
	# contract; keep the three viewer chat sources identical.
	if ! python3 - "$batch_tmp" "$PENDING_LOG" "$out_tmp" <<'PY'
import re
import sys
import unicodedata
from pathlib import Path

batch_path, pending_path, out_path = map(Path, sys.argv[1:4])
id_re = re.compile(r"^[0-9A-Za-z._:-]+$")  # same grammar as this script's own fetch


def normalized_line(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


target_ids: set[str] = set()
target_lines: set[str] = set()
for raw in batch_path.read_text(encoding="utf-8", errors="ignore").splitlines():
    fields = raw.split("\t")
    message_id = fields[0][3:] if fields and fields[0].startswith("id=") else ""
    if message_id and id_re.fullmatch(message_id):
        target_ids.add(message_id)
    elif fields:
        text = normalized_line(fields[-1])
        if text:
            target_lines.add(text)

kept: list[str] = []
for raw in pending_path.read_text(encoding="utf-8", errors="ignore").splitlines():
    fields = raw.split("\t")
    message_id = fields[0][3:] if fields and fields[0].startswith("id=") else ""
    if message_id and message_id in target_ids:
        continue
    text = normalized_line(fields[-1]) if fields else ""
    if text and text in target_lines:
        continue
    kept.append(raw)

Path(out_path).write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
PY
	then
		# fail-closed: a partial rewrite would drop unread viewer comments.
		rm -f "$batch_tmp" "$out_tmp"
		_log "ack_batch: message-id照合に失敗したためpendingを維持"
		return 1
	fi
	cat "$out_tmp" >"$PENDING_LOG"
	after_count=$(wc -l <"$PENDING_LOG" | tr -d ' ')
	removed_count=$((before_count - after_count))
	_log "ack_batch: ${removed_count}件をpendingから削除 (残り${after_count}件)"
	rm -f "$batch_tmp" "$out_tmp"
}

_ack_batch() {
	_with_chat_lock "ack_batch" _ack_batch_nolock "$1"
}

_oauth_access_token() {
	[ -n "${YOUTUBE_OAUTH_CLIENT_ID:-}" ] && [ -n "${YOUTUBE_OAUTH_CLIENT_SECRET:-}" ] && [ -n "${YOUTUBE_OAUTH_REFRESH_TOKEN:-}" ] || return 1
	local resp_file err_file token rc attempts attempt http_code oauth_err oauth_cfg
	attempts="${YOUTUBE_OAUTH_REFRESH_RETRIES:-2}"
	case "$attempts" in
	''|*[!0-9]*) attempts=2 ;;
	esac
	[ "$attempts" -lt 1 ] 2>/dev/null && attempts=1
	resp_file=$(mktemp "$CHAT_DIR/.oauth_response.XXXXXXXX")
	err_file=$(mktemp "$CHAT_DIR/.oauth_error.XXXXXXXX")
	attempt=1
	while :; do
		: >"$resp_file"
		: >"$err_file"
		# 注意: -f は付けない。HTTP/2 + 4xx だと curl が exit 56 を返し、実エラー
		# (invalid_grant=トークン失効 等) がトランスポート障害(recv失敗)に誤認され、
		# 無駄なリトライ＆誤った状態表示(「curl exit 56」)になるため。HTTP ステータスで判定する。
		# docich#39: client_id/client_secret/refresh_token を argv に載せない。
		# curl の `-K -` で標準入力から渡す (data-urlencode/data/url いずれも
		# argv ではなく config directive として渡る)。
		# docich#71: `_curl_secure_run` で environ 継承も断つ。
		oauth_cfg=$(_curl_cfg_build \
			url "https://oauth2.googleapis.com/token" \
			data-urlencode "client_id=${YOUTUBE_OAUTH_CLIENT_ID}" \
			data-urlencode "client_secret=${YOUTUBE_OAUTH_CLIENT_SECRET}" \
			data-urlencode "refresh_token=${YOUTUBE_OAUTH_REFRESH_TOKEN}" \
			data "grant_type=refresh_token")
		http_code=$(printf '%s' "$oauth_cfg" | _curl_secure_run -sS --max-time "${YOUTUBE_API_TIMEOUT_SEC:-12}" \
			-o "$resp_file" -w '%{http_code}' \
			-K - 2>"$err_file")
		rc=$?
		# 2xx: 成功
		case "$http_code" in
		2??) break ;;
		esac
		# HTTP レスポンスあり(4xx/5xx): トランスポートは正常、認可/サーバ側エラー
		if [ -n "$http_code" ] && [ "$http_code" != "000" ]; then
			# 5xx は一時的の可能性があるためリトライ。4xx(認可エラー)は恒久エラーで即失敗。
			if [ "$http_code" -ge 500 ] 2>/dev/null && [ "$attempt" -lt "$attempts" ]; then
				sleep 1
				attempt=$((attempt + 1))
				continue
			fi
			oauth_err=$(python3 - "$resp_file" <<'PY'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8", errors="ignore") as f:
        d = json.load(f)
    e = (d.get("error") or "").strip()
    desc = (d.get("error_description") or "").strip()
    if e:
        print(e + (" (%s)" % desc if desc else ""))
except Exception:
    pass
PY
)
			if [ -n "$oauth_err" ]; then
				printf '%s\n' "YouTube OAuth refresh rejected: ${oauth_err} [HTTP ${http_code}] — refresh token の再認証が必要" >"$LAST_SEND_ERROR_FILE" 2>/dev/null || true
			else
				printf '%s\n' "YouTube OAuth refresh failed: HTTP ${http_code}" >"$LAST_SEND_ERROR_FILE" 2>/dev/null || true
			fi
			rm -f "$resp_file" "$err_file"
			return 1
		fi
		# http_code が空/000: トランスポート障害(timeout/接続不可/recv失敗)。リトライ対象。
		if [ "$attempt" -lt "$attempts" ]; then
			sleep 1
			attempt=$((attempt + 1))
			continue
		fi
		printf '%s\n' "YouTube OAuth refresh failed: network error (curl exit ${rc}, attempt ${attempt}/${attempts})" >"$LAST_SEND_ERROR_FILE" 2>/dev/null || true
		rm -f "$resp_file" "$err_file"
		return 1
	done
	token=$(python3 - "$resp_file" <<'PY'
import json
import sys
try:
    with open(sys.argv[1], encoding="utf-8", errors="ignore") as f:
        print((json.load(f).get("access_token") or "").strip())
except Exception:
    raise SystemExit(1)
PY
)
	rm -f "$resp_file" "$err_file"
	[ -n "$token" ] || {
		printf '%s\n' "YouTube OAuth refresh returned no access token" >"$LAST_SEND_ERROR_FILE" 2>/dev/null || true
		return 1
	}
	printf '%s\n' "$token"
}

_maybe_oauth_access_token() {
	_oauth_access_token 2>/dev/null || true
}

# docich#39: insert_url ($YOUTUBE_API_KEY をクエリに含むことがある) と
# Authorization ヘッダを argv に載せない。curl の `-K -` で標準入力から渡す。
# docich#71: `_curl_secure_run` で environ 継承も断つ。
_send_api() {
	local insert_url="$1"
	local access_token="$2"
	local payload_file="$3"
	local resp_file="$4"
	local err_file="$5"
	local cfg
	cfg=$(_curl_cfg_build \
		url "$insert_url" \
		header "Authorization: Bearer ${access_token}" \
		header "Content-Type: application/json; charset=UTF-8")
	printf '%s' "$cfg" | _curl_secure_run -fsS --max-time "${YOUTUBE_API_TIMEOUT_SEC:-12}" \
		-X POST \
		--data-binary "@${payload_file}" \
		-K - >"$resp_file" 2>"$err_file"
}

_write_send_payload() {
	local chat_id="$1"
	local msg="$2"
	local payload_file="$3"
	python3 - "$chat_id" "$msg" >"$payload_file" <<'PY'
import json
import sys
chat_id, msg = sys.argv[1:3]
msg = " ".join(msg.split())
if len(msg.encode("utf-8")) > 200:
	data = msg.encode("utf-8")[:197]
	while True:
		try:
			msg = data.decode("utf-8")
			break
		except UnicodeDecodeError:
			data = data[:-1]
	msg = msg.rstrip() + "..."
print(json.dumps({
	"snippet": {
		"liveChatId": chat_id,
		"type": "textMessageEvent",
		"textMessageDetails": {"messageText": msg},
	}
}, ensure_ascii=False))
PY
}

_record_send_error() {
	local err_file="$1"
	local resp_file="$2"
	{
		head -5 "$err_file" 2>/dev/null || true
		head -5 "$resp_file" 2>/dev/null || true
	} >"$LAST_SEND_ERROR_FILE"
}

_send() {
	local msg="$1"
	[ -n "$msg" ] || {
		echo "Usage: $0 send <message>" >&2
		return 1
	}
	if [ "${YOUTUBE_CHAT_SEND_ENABLED:-0}" != "1" ]; then
		echo "YouTube send disabled (set YOUTUBE_CHAT_SEND_ENABLED=1)" >&2
		return 1
	fi
	if _api_backoff_active; then
		cat "$LAST_ERROR_FILE" >&2 2>/dev/null || echo "YouTube API backoff active" >&2
		return 1
	fi
	local chat_id access_token payload_file resp_file err_file insert_url
	access_token=$(_oauth_access_token) || {
		_record_send_failure_backoff_if_enabled "YouTube OAuth refresh failed while sending liveChatMessages"
		echo "YouTube OAuth refresh settings are missing or invalid" >&2
		return 1
	}
	chat_id=$(_resolve_live_chat_id 0 "$access_token") || return 1
	payload_file=$(mktemp "$CHAT_DIR/.send_payload.XXXXXXXX")
	resp_file=$(mktemp "$CHAT_DIR/.send_response.XXXXXXXX")
	err_file=$(mktemp "$CHAT_DIR/.send_error.XXXXXXXX")
	_write_send_payload "$chat_id" "$msg" "$payload_file"
	insert_url="https://www.googleapis.com/youtube/v3/liveChat/messages?part=snippet"
	if [ -n "${YOUTUBE_API_KEY:-}" ]; then
		insert_url="${insert_url}&key=$(_urlencode "$YOUTUBE_API_KEY")"
	fi
	if _send_api "$insert_url" "$access_token" "$payload_file" "$resp_file" "$err_file"; then
		rm -f "$payload_file" "$resp_file" "$err_file"
		return 0
	fi
	_record_send_error "$err_file" "$resp_file"
	if grep -q '403' "$LAST_SEND_ERROR_FILE" 2>/dev/null && [ -s "$LIVE_CHAT_ID_FILE" ]; then
		rm -f "$LIVE_CHAT_ID_FILE" "$PAGE_TOKEN_FILE" 2>/dev/null || true
		if chat_id=$(_resolve_live_chat_id 1 "$access_token" 2>>"$LAST_SEND_ERROR_FILE"); then
			_write_send_payload "$chat_id" "$msg" "$payload_file"
			: >"$resp_file"
			: >"$err_file"
			if _send_api "$insert_url" "$access_token" "$payload_file" "$resp_file" "$err_file"; then
				rm -f "$LAST_SEND_ERROR_FILE" "$payload_file" "$resp_file" "$err_file"
				return 0
			fi
			_record_send_error "$err_file" "$resp_file"
		fi
	fi
	if grep -q '403' "$LAST_SEND_ERROR_FILE" 2>/dev/null; then
		_record_send_failure_backoff_if_enabled "YouTube API 403/quota while sending liveChatMessages"
	fi
	cat "$LAST_SEND_ERROR_FILE" >&2 2>/dev/null || true
	rm -f "$payload_file" "$resp_file" "$err_file"
	return 1
}

_status() {
	local pending=0 raw=0 poll_interval="-" effective_poll_interval="-" last_poll="-" last_error="" last_send_error="" backoff_until=""
	[ -f "$PENDING_LOG" ] && pending=$(wc -l <"$PENDING_LOG" 2>/dev/null | tr -d ' ')
	[ -f "$RAW_LOG" ] && raw=$(wc -l <"$RAW_LOG" 2>/dev/null | tr -d ' ')
	[ -f "$POLL_INTERVAL_FILE" ] && poll_interval=$(cat "$POLL_INTERVAL_FILE" 2>/dev/null || echo "-")
	effective_poll_interval="$poll_interval"
	if [ "${effective_poll_interval:-0}" -lt "${YOUTUBE_CHAT_POLL_INTERVAL_SEC:-10}" ] 2>/dev/null; then
		effective_poll_interval="${YOUTUBE_CHAT_POLL_INTERVAL_SEC:-10}"
	fi
	[ -f "$LAST_POLL_FILE" ] && last_poll=$(cat "$LAST_POLL_FILE" 2>/dev/null || echo "-")
	[ -s "$LAST_ERROR_FILE" ] && last_error=$(head -1 "$LAST_ERROR_FILE" 2>/dev/null || true)
	[ -s "$LAST_SEND_ERROR_FILE" ] && last_send_error=$(head -1 "$LAST_SEND_ERROR_FILE" 2>/dev/null || true)
	if _api_backoff_active; then
		backoff_until=$(cat "$API_BACKOFF_FILE" 2>/dev/null || true)
	fi
	echo "enabled=${YOUTUBE_CHAT_ENABLED:-0} raw=${raw:-0} pending=${pending:-0} api_poll_interval=${poll_interval}s effective_poll_interval=${effective_poll_interval}s last_poll=${last_poll}${backoff_until:+ api_backoff_until=${backoff_until}}${last_error:+ last_error=${last_error}}${last_send_error:+ last_send_error=${last_send_error}}"
}

case "$CMD" in
	poll) _poll ;;
	fetch) _fetch ;;
	ack-batch) _ack_batch "$2" ;;
	send) _send "$2" ;;
	ingest-fixture) _ingest_fixture "$2" ;;
	status) _status ;;
	*) echo "Usage: $0 {poll|fetch|ack-batch|send|ingest-fixture|status} [file|message]" >&2; exit 1 ;;
esac
