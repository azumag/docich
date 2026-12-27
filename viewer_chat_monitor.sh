#!/bin/bash
# viewer_chat_monitor.sh - summarize recent viewer chat for monitoring surfaces.

set -euo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "viewer_chat_monitor: canonical script path unavailable" >&2
	exit 78
}
# Runtime .env, chat history, and monitor output belong to the caller's game
# runtime. Delegation shims export SOREN_ROOT so those effects do not move into
# this canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "viewer_chat_monitor: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT"

[ -f .env ] && set -a && . ./.env && set +a
# Keep the effective defaults previously supplied by eloop_lib.sh without
# loading game workers: config.sh resolved these paths against the runtime root.
ELOOP_LIB_DIR="${ELOOP_LIB_DIR:-$RUNTIME_ROOT}"
COMMENT_CONTEXT_HISTORY_FILE="${COMMENT_CONTEXT_HISTORY_FILE:-$ELOOP_LIB_DIR/tmp/.viewer_chat/comment_context_history.log}"
VIEWER_CHAT_MONITOR_SOURCE="${VIEWER_CHAT_MONITOR_SOURCE:-$COMMENT_CONTEXT_HISTORY_FILE}"
VIEWER_CHAT_MONITOR_FILE="${VIEWER_CHAT_MONITOR_FILE:-$ELOOP_LIB_DIR/tmp/state/viewer_chat_monitor.json}"
VIEWER_CHAT_MONITOR_LOOKBACK="${VIEWER_CHAT_MONITOR_LOOKBACK:-200}"

HELPER_FILE="$SCRIPT_DIR/lib/viewer_chat_cache.py"
[ -r "$HELPER_FILE" ] || {
	echo "viewer_chat_monitor: viewer chat cache helper unavailable" >&2
	exit 78
}

mode="${1:-line}"

python3 - \
	"$VIEWER_CHAT_MONITOR_SOURCE" \
	"$VIEWER_CHAT_MONITOR_FILE" \
	"$VIEWER_CHAT_MONITOR_LOOKBACK" \
	"$mode" \
	"$HELPER_FILE" <<'PY'
import importlib.util
import json
import os
import re
import sys
import time

source_file, out_file, lookback_raw, mode, helper_file = sys.argv[1:6]
sys.dont_write_bytecode = True
helper_spec = importlib.util.spec_from_file_location("docich_viewer_chat_cache", helper_file)
if helper_spec is None or helper_spec.loader is None:
    sys.exit(78)
helper = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helper)
monitor_lookback = helper.monitor_lookback
source_snapshot = helper.source_snapshot

CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

def as_int(value, default):
    try:
        return int(value)
    except Exception:
        return default

def is_observer_comment(line):
    if looks_like_binary_noise(line):
        return False
    text = sanitize_text(line).strip()
    if not text:
        return False
    low = text.lower()
    if low.startswith(("streamelements:", "nightbot:")):
        return False
    # Card gacha/result lines dominate comment history but are operational
    # noise for strategy monitoring.
    if text.startswith("@") and ("獲得しました" in text or "連ガチャ" in text):
        return False
    if "Twitchエモート:" in text or "種中" in text:
        return False
    if re.search(r"https?://", text):
        return False
    if ":" not in text:
        return False
    message = text.split(":", 1)[1].strip()
    if len(message) < 2:
        return False
    if looks_like_emote_only(message):
        return False
    return True

def looks_like_emote_only(message):
    parts = message.split()
    if len(parts) != 1:
        return False
    token = parts[0]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,40}", token):
        return False
    return bool(re.search(r"[a-z][A-Z]", token) or token.lower().startswith(("azumag", "unagee")))

def looks_like_binary_noise(line):
    if not line:
        return False
    control_count = len(CONTROL_RE.findall(line))
    return control_count >= 3 or control_count > max(1, len(line) // 8)

def sanitize_text(line):
    return CONTROL_RE.sub(" ", line)

def compact(line):
    return re.sub(r"\s+", " ", sanitize_text(line).strip())[:96]

lookback = monitor_lookback(lookback_raw)
try:
    stream = open(source_file, encoding="utf-8", errors="ignore")
except FileNotFoundError:
    snapshot = None
    raw_lines = []
except OSError:
    # A transient read failure must not publish an empty successful watermark.
    # Preserve the previous summary and let the next render retry.
    sys.exit(1)
else:
    try:
        with stream as f:
            # Record the opened input before read, not the later JSON write time.
            # Changes during read/publication remain visible to the next refresh.
            snapshot = source_snapshot(os.fstat(f.fileno()))
            raw_lines = f.read().splitlines()
    except OSError:
        sys.exit(1)

lines = [compact(raw) for raw in raw_lines[-lookback:] if is_observer_comment(raw)]
recent = lines[-3:]
latest = recent[-1] if recent else ""
payload = {
    "epoch": int(time.time()),
    "source": source_file,
    "source_snapshot": snapshot,
    "lookback": lookback,
    "latest": latest,
    "recent": recent,
    "count": len(lines),
}
os.makedirs(os.path.dirname(out_file) or ".", exist_ok=True)
tmp = out_file + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False)
os.replace(tmp, out_file)

if mode == "json":
    print(json.dumps(payload, ensure_ascii=False))
elif latest:
    print(latest)
else:
    print("none")
PY
