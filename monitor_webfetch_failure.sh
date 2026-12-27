#!/bin/bash
# monitor_webfetch_failure.sh - detect WebFetch/WebSearch failure leakage in live output artifacts.

set -o pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "monitor_webfetch_failure: canonical script path unavailable" >&2
	exit 78
}
# Runtime artifacts, monitor cursors, status files, and logs belong to the
# caller's game runtime. Delegation shims export SOREN_ROOT so scanning and
# state publication do not move into this canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "monitor_webfetch_failure: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || exit 1

STATE_DIR="${TMP_STATE_DIR:-tmp/state}"
START_FILE="${WEBFETCH_MONITOR_START_FILE:-$STATE_DIR/webfetch_monitor_start_epoch}"
STATUS_FILE="${WEBFETCH_MONITOR_STATUS_FILE:-$STATE_DIR/webfetch_monitor_status.json}"
LOG_FILE="${WEBFETCH_MONITOR_LOG_FILE:-$STATE_DIR/webfetch_failure_monitor_log.jsonl}"
CURSOR_FILE="${WEBFETCH_MONITOR_CURSOR_FILE:-$STATE_DIR/webfetch_monitor_last_checked_epoch}"
LOOKBACK_SEC="${WEBFETCH_MONITOR_LOOKBACK_SEC:-21600}"
SINCE="${WEBFETCH_MONITOR_START_EPOCH:-}"

case "$LOOKBACK_SEC" in
	''|*[!0-9]*) LOOKBACK_SEC=21600 ;;
esac
now=$(date +%s)

if [ -z "$SINCE" ] && [ -f "$CURSOR_FILE" ]; then
	SINCE=$(cat "$CURSOR_FILE" 2>/dev/null || true)
fi
if [ -z "$SINCE" ] && [ -f "$START_FILE" ]; then
	SINCE=$(cat "$START_FILE" 2>/dev/null || true)
fi
case "$SINCE" in
	''|*[!0-9]*) SINCE=0 ;;
esac
if [ "$SINCE" -le 0 ]; then
	SINCE=$((now - LOOKBACK_SEC))
	[ "$SINCE" -ge 0 ] || SINCE=0
fi

failure_terms='(失敗(した|しました|です|でした|のため|により|で|、|。|$)|取得できなかった|取得できません|権限確認|許可(が必要|を得|待ち|されていません|されません)|permission|denied|rejected)'
pattern="webfetch failed|WebFetchの権限確認|WebFetch.*${failure_terms}|WebSearch.*${failure_terms}|✗[[:space:]]*(webfetch|websearch)[[:space:]]+failed"

tmp_hits=$(mktemp /tmp/soren_webfetch_monitor_hits_XXXXXXXX) || exit 1
trap 'rm -f "$tmp_hits"' EXIT

# Status and cursor consumers can read these files at any time. Write each
# complete JSON/epoch document to a same-directory temporary file and rename it,
# so a crash or concurrent reader never observes a truncated status document.
atomic_write() {
	local target="$1" tmp
	mkdir -p "$(dirname "$target")" 2>/dev/null || true
	tmp=$(mktemp "${target}.tmp.XXXXXX" 2>/dev/null) || return 1
	if cat >"$tmp"; then
		if mv "$tmp" "$target" 2>/dev/null; then
			return 0
		fi
	fi
	rm -f "$tmp" 2>/dev/null || true
	return 1
}

scan_file() {
	local f="$1" mt
	case "$f" in
		*_prompt.txt|*/prompt.txt|*/storage/session_diff/*|*/xdg_data/opencode/log/*) return 0 ;;
	esac
	if [ "$f" = "tmp/state/overlay_events.jsonl" ]; then
		python3 - "$f" "$SINCE" <<'PY' >>"$tmp_hits"
import json
import re
import sys

path, since_raw = sys.argv[1], sys.argv[2]
since = int(since_raw or 0)
failure_terms = r'(?:失敗(?:した|しました|です|でした|のため|により|で|、|。|$)|取得できなかった|取得できません|権限確認|許可(?:が必要|を得|待ち|されていません|されません)|permission|denied|rejected)'
rx = re.compile(rf'webfetch failed|WebFetchの権限確認|WebFetch.*{failure_terms}|WebSearch.*{failure_terms}|[✗✕×]\s*(?:webfetch|websearch)\s+failed', re.I)
try:
    with open(path, encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            try:
                event = json.loads(line)
            except Exception:
                continue
            try:
                event_ts = int(event.get("ts") or 0)
            except (TypeError, ValueError):
                # One malformed event must not abort the scan and falsely
                # advance the cursor past later unread rows.
                continue
            if event_ts < since:
                continue
            if str(event.get("category") or "") == "system":
                continue
            text = " ".join(str(event.get(k) or "") for k in ("title", "body"))
            if rx.search(text):
                print(f"{lineno}:{line.rstrip()}")
except FileNotFoundError:
    pass
PY
		return $?
	fi
	mt=$(stat -f %m "$f" 2>/dev/null) \
		|| mt=$(stat -c %Y "$f" 2>/dev/null) \
		|| mt=0
	[ "${mt:-0}" -ge "$SINCE" ] || return 0
	if grep -Eiq "$pattern" "$f" 2>/dev/null; then
		grep -EHin "$pattern" "$f" 2>/dev/null | head -5 >>"$tmp_hits"
	fi
}

scan_errors=0
while IFS= read -r f; do
	[ -f "$f" ] || continue
	scan_file "$f" || scan_errors=$((scan_errors + 1))
done < <(
	find tmp/debug tmp/.radio_deferred_queue tmp/.say_queue -type f 2>/dev/null
	[ -f tmp/state/overlay_events.jsonl ] && printf '%s\n' tmp/state/overlay_events.jsonl
)

mkdir -p "$STATE_DIR" 2>/dev/null || true
write_status() {
	local ok_json="$1" hits_json="$2"
	printf '{"ok":%s,"checked_at":%s,"since":%s,"hits":%s}\n' \
		"$ok_json" "$now" "$SINCE" "$hits_json" | atomic_write "$STATUS_FILE"
}

if [ -s "$tmp_hits" ]; then
	hits_json=$(python3 -c 'import json,sys; print(json.dumps(sys.stdin.read().splitlines()[:50], ensure_ascii=False), end="")' <"$tmp_hits") || exit 1
	write_status false "$hits_json" || exit 1
	python3 - "$LOG_FILE" "$STATUS_FILE" <<'PY'
import json
import sys
from pathlib import Path

log_path = Path(sys.argv[1])
status_path = Path(sys.argv[2])
event = json.loads(status_path.read_text(encoding="utf-8"))
event["event"] = "webfetch_failure_detected"
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
PY
	cat "$tmp_hits"
	exit 1
fi

if [ "$scan_errors" -ne 0 ]; then
	# Keep the established status schema unchanged: ok=false with an empty hit
	# list is the fixed scan-incomplete signal, and the cursor is not advanced.
	write_status false '[]' || exit 1
	printf 'WebFetch monitor scan incomplete since %s\n' "$SINCE" >&2
	exit 1
fi

write_status true '[]' || exit 1
printf '%s\n' "$now" | atomic_write "$CURSOR_FILE" || exit 1
printf 'OK no WebFetch failure leakage since %s\n' "$SINCE"
