#!/bin/bash
# lib/broadcast_yield.sh - ADR 0009 (docich) §5.2 のバックグラウンド yield 抑制ゲート。
#
# yield 状態は tmp/state/broadcast_yield.json （BROADCAST_YIELD_STATE_FILE で
# 上書き可）だけを見る。ファイルが無い・active でない・期限切れのときは非活性で、
# 非活性のとき抑制は一切働かない（既定 OFF。現行挙動は変わらない）。
#
# 状態ファイルの形式:
#   {"active": true, "corner": "weather", "since": 1766..., "expires_at": 1766...}
# expires_at は有限の正の未来時刻が必須。欠損・非数値・非正・期限切れは
# 非活性扱いとし、書き込み側の死亡で抑制が残り続けることを防ぐ安全弁。
#
# 使い方:
#   source lib/broadcast_yield.sh
#   if broadcast_yield_active; then ...    # 0=活性
#   broadcast_yield_suppress_or_exit "component-name"   # 活性なら監査して exit 0
#
# 監査は tmp/state/broadcast_yield_audit.jsonl に1行JSONで追記される。

broadcast_yield_state_file() {
	printf '%s' "${BROADCAST_YIELD_STATE_FILE:-tmp/state/broadcast_yield.json}"
}

broadcast_yield_audit_file() {
	printf '%s' "${BROADCAST_YIELD_AUDIT_FILE:-tmp/state/broadcast_yield_audit.jsonl}"
}

# 状態ファイルが活性か。python3 で厳密に判定し、壊れたファイルは非活性扱い
# （抑制は「配信面を持たないことの確実な関数」でなければならず、
#  不定なファイルを理由に誤って抑止し続けない）。
broadcast_yield_active() {
	local state_file
	state_file="$(broadcast_yield_state_file)"
	[ -f "$state_file" ] || return 1
	python3 - "$state_file" <<'PY' 2>/dev/null
import json, sys, time
try:
    state = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(1)
if not isinstance(state, dict) or state.get("active") is not True:
    sys.exit(1)
expires = state.get("expires_at")
# docich#7599: docich yield_driver.read_yield_state() と同じ fail-closed 検証。
# None/文字列/NaN/Infinity/非正/期限切れは非活性扱いにする（従来は active 扱いで
# 音声ミュート・PiP 退避・コメント抑止が恒久残存し得た）。
import math
if type(expires) not in (int, float) or not math.isfinite(expires) or expires <= 0:
    sys.exit(1)
if time.time() > expires:
    sys.exit(1)
sys.exit(0)
PY
}

# 監査イベントを監査 jsonl に追記する。失敗しても呼び出し側を止めない。
broadcast_yield_audit() {
	local component="$1" action="$2" detail="${3:-}"
	python3 - "$(broadcast_yield_audit_file)" "$component" "$action" "$detail" <<'PY' 2>/dev/null || true
import calendar, json, os, sys, time
path, component, action, detail = sys.argv[1:5]
try:
    # throttle: same component+action within 300s is a repeat (render loops
    # would otherwise append every few seconds for the whole yield window)
    now = time.time()
    try:
        with open(path, encoding="utf-8") as fh:
            tail = fh.readlines()[-200:]
        for line in reversed(tail):
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("component") == component and row.get("action") == action:
                try:
                    raw_ts = row.get("ts", "")
                    if raw_ts.endswith("Z"):
                        # New rows carry an explicit UTC marker.  calendar.timegm
                        # must not use the host timezone, unlike time.mktime.
                        last = calendar.timegm(time.strptime(raw_ts, "%Y-%m-%dT%H:%M:%SZ"))
                    else:
                        # Legacy rows had no timezone marker and were written in
                        # host local time; keep interpreting only those as local.
                        last = time.mktime(time.strptime(raw_ts, "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    break
                if now - last < 300:
                    sys.exit(0)
                break
    except OSError:
        pass
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "component": component,
            "action": action,
            "detail": detail,
        }, ensure_ascii=False) + "\n")
except Exception:
    pass
PY
}

# 活性なら監査して exit 0（呼び出しスクリプトを静かに成功終了させる）。
# 非活性なら何もしないで return し、現行どおりの処理を続けさせる。
broadcast_yield_suppress_or_exit() {
	if broadcast_yield_active; then
		broadcast_yield_audit "${1:-unknown}" "suppressed"
		exit 0
	fi
}
