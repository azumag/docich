#!/bin/bash
# twitch_polls.sh - Twitch Polls API wrapper (docich#8)
# Usage:
#   ./twitch_polls.sh live
#   ./twitch_polls.sh create DRAFT_JSON_FILE
#   ./twitch_polls.sh status [POLL_ID]

set -o pipefail
SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "twitch_polls: canonical script path unavailable" >&2
	exit 78
}
# This is an executable runtime command, not a pure helper: poll state lives in
# the caller's game runtime (`tmp/state`), while the implementation lives in
# docich. Delegation shims export SOREN_ROOT so production state stays in the
# Soviet runtime instead of moving into the canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "twitch_polls: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || exit 1

[ -f .env ] && set -a && . ./.env && set +a
# shellcheck source=/dev/null
source ./lib/curl_secure.sh || {
	echo "twitch_polls: curl secure helper unavailable" >&2
	exit 78
}

COMMAND="${1:-status}"
STATE_DIR="${TMP_STATE_DIR:-tmp/state}"
STATE_FILE="${TWITCH_POLL_STATE_FILE:-$STATE_DIR/current_poll.json}"
TOKEN="${TWITCH_POLLS_TOKEN:-${TWITCH_PREDICTIONS_TOKEN:-}}"
TOKEN="${TOKEN#oauth:}"
CLIENT_ID="${TWITCH_CLIENT_ID:-}"
BROADCASTER_ID="${TWITCH_BROADCASTER_ID:-}"
# docich#39: テスト時にmockサーバへ差し替えるためのbase URL (既定は本番と同一)。
TWITCH_API_BASE="${TWITCH_API_BASE:-https://api.twitch.tv/helix}"

_json_error() {
	python3 - "$1" "${2:-}" <<'PY'
import json, sys
print(json.dumps({"ok": False, "error": sys.argv[1], "detail": sys.argv[2][:240]}, ensure_ascii=False))
PY
}

if [ "${TWITCH_POLLS_ENABLED:-0}" != "1" ]; then
	_json_error disabled
	exit 0
fi
if [ -z "$TOKEN" ] || [ -z "$CLIENT_ID" ] || [ -z "$BROADCASTER_ID" ]; then
	_json_error missing_configuration
	exit 0
fi
if [ "${EXPLORE_MODE:-0}" = "1" ] && [ "$COMMAND" != "status" ] && [ "$COMMAND" != "live" ]; then
	_json_error explore_mode
	exit 0
fi

mkdir -p "$STATE_DIR" 2>/dev/null || true

# docich#39: Authorization/Client-Id を argv に載せない。
# curl の `-K -` (config from stdin) でヘッダを渡す。stdin は argv とは別の
# FD なので /proc/*/cmdline (macOSでは `ps` のcmdline相当) に出ない。
# docich#71: `_curl_secure_run` (env -i + 最小allowlist) で実行し、
# export済みsecretの environ 継承も断つ。
_request() {
	local method="$1" url="$2" output="$3" payload="${4:-}" code cfg
	cfg=$(_curl_cfg_build header "Authorization: Bearer ${TOKEN}" header "Client-Id: ${CLIENT_ID}")
	if [ -n "$payload" ]; then
		code=$(printf '%s' "$cfg" | _curl_secure_run -sS --max-time 20 -o "$output" -w '%{http_code}' -X "$method" "$url" \
			-H "Content-Type: application/json" \
			-d "$payload" \
			-K - 2>/dev/null || echo 000)
	else
		code=$(printf '%s' "$cfg" | _curl_secure_run -sS --max-time 20 -o "$output" -w '%{http_code}' -X "$method" "$url" \
			-K - 2>/dev/null || echo 000)
	fi
	case "$code" in ''|*[!0-9]*) code=000 ;; esac
	printf '%s\n' "$code"
}

_api_error() {
	python3 - "$1" "$2" <<'PY'
import json, sys
code, path = sys.argv[1:3]
try:
    body = json.load(open(path, encoding="utf-8"))
except Exception:
    body = {}
message = str(body.get("message") or body.get("error") or "request_failed")
print(json.dumps({"ok": False, "http_code": int(code or 0), "error": message[:240]}, ensure_ascii=False))
PY
}

case "$COMMAND" in
live)
	tmp=$(mktemp "$STATE_DIR/.poll_live.XXXXXXXX") || exit 1
	code=$(_request GET "${TWITCH_API_BASE}/streams?user_id=${BROADCASTER_ID}" "$tmp")
	if [ "$code" != "200" ]; then _api_error "$code" "$tmp"; rm -f "$tmp"; exit 0; fi
	python3 - "$tmp" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8")).get("data", [])
print(json.dumps({"ok": True, "live": bool(data)}, ensure_ascii=False))
PY
	rm -f "$tmp"
	;;
create)
	draft_file="${2:-}"
	if [ ! -s "$draft_file" ]; then _json_error missing_draft; exit 0; fi
	payload=$(python3 - "$draft_file" "$BROADCASTER_ID" "${TWITCH_POLL_DURATION_SEC:-1800}" <<'PY' 2>/dev/null
import json, sys
path, broadcaster_id, duration_raw = sys.argv[1:4]
d = json.load(open(path, encoding="utf-8"))
title = " ".join(str(d.get("title", "")).split())[:60]
raw = d.get("choices", [])
choices = []
seen = set()
for item in raw if isinstance(raw, list) else []:
    value = " ".join(str(item).split())[:25]
    key = value.casefold()
    if value and key not in seen:
        seen.add(key)
        choices.append({"title": value})
if not title or not 2 <= len(choices) <= 5:
    raise SystemExit(2)
duration = max(15, min(1800, int(duration_raw)))
print(json.dumps({"broadcaster_id": broadcaster_id, "title": title,
                  "choices": choices, "duration": duration}, ensure_ascii=False))
PY
)
	if [ -z "$payload" ]; then _json_error invalid_draft; exit 0; fi
	tmp=$(mktemp "$STATE_DIR/.poll_create.XXXXXXXX") || exit 1
	code=$(_request POST "${TWITCH_API_BASE}/polls" "$tmp" "$payload")
	if [ "$code" != "200" ]; then _api_error "$code" "$tmp"; rm -f "$tmp"; exit 0; fi
	python3 - "$tmp" "$STATE_FILE" <<'PY'
import json, os, sys, tempfile, time
response_path, state_path = sys.argv[1:3]
item = (json.load(open(response_path, encoding="utf-8")).get("data") or [{}])[0]
state = {"poll": item, "phase": "active", "created_at_epoch": int(time.time())}
directory = os.path.dirname(state_path) or "."
os.makedirs(directory, exist_ok=True)
fd, temp_path = tempfile.mkstemp(prefix=os.path.basename(state_path) + ".", dir=directory)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(temp_path, state_path)
except Exception:
    try:
        os.unlink(temp_path)
    except OSError:
        pass
    raise
print(json.dumps({"ok": True, "poll": item}, ensure_ascii=False))
PY
	rm -f "$tmp"
	;;
status)
	poll_id="${2:-}"
	if [ -z "$poll_id" ] && [ -f "$STATE_FILE" ]; then
		poll_id=$(python3 -c 'import json,sys; print((json.load(open(sys.argv[1])).get("poll") or {}).get("id", ""))' "$STATE_FILE" 2>/dev/null || true)
	fi
	url="${TWITCH_API_BASE}/polls?broadcaster_id=${BROADCASTER_ID}&first=20"
	[ -n "$poll_id" ] && url="${url}&id=${poll_id}"
	tmp=$(mktemp "$STATE_DIR/.poll_status.XXXXXXXX") || exit 1
	code=$(_request GET "$url" "$tmp")
	if [ "$code" != "200" ]; then _api_error "$code" "$tmp"; rm -f "$tmp"; exit 0; fi
	python3 - "$tmp" "$poll_id" <<'PY'
import json, sys
path, poll_id = sys.argv[1:3]
items = json.load(open(path, encoding="utf-8")).get("data", [])
if poll_id:
    items = [x for x in items if str(x.get("id", "")) == poll_id]
else:
    active = [x for x in items if x.get("status") == "ACTIVE"]
    items = active[:1]
print(json.dumps({"ok": True, "poll": items[0] if items else None}, ensure_ascii=False))
PY
	rm -f "$tmp"
	;;
*)
	_json_error unknown_command "$COMMAND"
	;;
esac
