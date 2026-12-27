#!/bin/bash
# broadcast_yield_control.sh - yield 状態の activate/deactivate（ADR 0009 §5.2）。
#
# 段階 4 の lifecycle 配線が呼ぶための制御入口。段階 2 ではテストと手動検証の
# ために存在し、本番の自動経路からは呼ばれない。
#
# Usage:
#   ./broadcast_yield_control.sh activate <corner> [ttl_sec] [pip_mode] [pip_rect] [game]
#   ./broadcast_yield_control.sh deactivate
#   ./broadcast_yield_control.sh status
#
# pip_mode は hidden（既定）または show。show のとき pip_rect（例:
# "256x144@992,560"）が必須で、両者は yield 状態ファイルに保存され、段階 3 の
# PiP 制御経路（tools/pip_control.mjs）が参照する。pip_rect は具体矩形文字列を
# そのまま保存し、プリセット名の解決は docich 側の責務とする。activate/deactivate は
# それぞれ best-effort で PiP 収束を呼ぶ（失敗しても yield 制御自体は成功。
# deactivate・非活性への収束は必ずフルサイズ復帰を試みる）。
#
# activate 時の副作用（ADR §5.2）:
#   - 状態ファイルを書く（expires_at は ttl_sec 後。既定 6 時間の安全弁）
#   - 進行中の Twitch 予想があれば既存の cancel 経路でキャンセルする
#   - current_prediction.json に broadcast_suppressed: true をマージする
#     （配信投影の抑止。帳簿の bookkeeping 自体は止めない）
# deactivate 時:
#   - 状態ファイルを消し、current_prediction.json から broadcast_suppressed を除く
set -euo pipefail
SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "broadcast_yield_control: canonical script path unavailable" >&2
	exit 78
}
# This is an executable runtime command, not a pure helper: yield state,
# prediction projection state, runtime adapters, and audit logs belong to the
# caller's game runtime. Delegation shims export SOREN_ROOT so production state
# stays in the Soviet runtime instead of moving into the canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "broadcast_yield_control: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || exit 1

# shellcheck source=/dev/null
source lib/broadcast_yield.sh || {
	echo "broadcast_yield_control: broadcast yield helper unavailable" >&2
	exit 78
}

CMD="${1:-status}"

# 本番 VM 上で走る pytest が、本番の yield を解除・上書きした事故の防止
# （2026-12-24: 配信中に PiP が消え、Soren の BGM が混入）。古いブランチの
# テストからも呼ばれるため、呼び出し側ではなくここで拒否する。
PROD_ROOT_RAW="${SOREN_PROD_ROOT:-/home/ubuntu/soren}"
PROD_ROOT="$(cd -P "$PROD_ROOT_RAW" 2>/dev/null && pwd -P)" || PROD_ROOT="$PROD_ROOT_RAW"
if [ -n "${PYTEST_CURRENT_TEST:-}" ] && [ "$CMD" != status ] \
	&& [ -z "${BROADCAST_YIELD_STATE_FILE:-}" ] \
	&& [ "$PWD" = "$PROD_ROOT" ]; then
	echo "broadcast_yield_control: refused under pytest" >&2
	exit 3
fi
STATE_FILE="$(broadcast_yield_state_file)"
PREDICTION_FILE="${TMP_STATE_DIR:-tmp/state}/current_prediction.json"

# docich#7599: activate/deactivate/renew の状態変更は state 隣の lockfile で
# 直列化する。docich yield_driver の renew fallback も同じ `<state>.lock` を
# 掴むため、read〜write の間に削除・再生成が割り込む競合（削除済み yield の
# 6時間 TTL 蘇生）を防ぐ。
case "$CMD" in
activate|deactivate|renew)
	mkdir -p "$(dirname "$STATE_FILE")"
	LOCK_FILE="${STATE_FILE}.lock"
	exec 9>"$LOCK_FILE"
	if ! flock -x 9; then
		echo "broadcast_yield_control: state lock failed" >&2
		exit 1
	fi
	;;
esac

case "$CMD" in
activate)
	corner="${2:-unknown}"
	ttl="${3:-21600}"
	pip_mode="${4:-${SOREN_YIELD_PIP_MODE:-hidden}}"
	pip_rect="${5:-${SOREN_YIELD_PIP_RECT:-}}"
	game="${6:-}"
	mkdir -p "$(dirname "$STATE_FILE")"
	python3 - "$STATE_FILE" "$corner" "$ttl" "$pip_mode" "$pip_rect" "$game" <<'PY'
import json, os, sys, tempfile, time
path, corner, ttl, pip_mode, pip_rect, game = (sys.argv[1], sys.argv[2],
    int(sys.argv[3]), sys.argv[4], sys.argv[5], sys.argv[6])
state = {
    "active": True,
    "corner": corner,
    "since": int(time.time()),
    "expires_at": int(time.time()) + ttl,
}
# コーナー id と game 名がずれるコーナー（meriken -> soren91）では
# game_switch の切替 target は game 名になるため、drain/stop スキップの
# マッチ用に game 名も状態へ載せる。未指定（旧 docich）ではキーを残さない。
if game:
    state["game"] = game
# 段階 3: pip_mode=show のときだけ矩形を状態へ載せる。hidden や不正値では
# PiP 用のキーを残さない（fail-closed: pip 側は show+正当 rect のときだけ動く）。
# 矩形文字列は docich 側でプリセット解決済みのものをそのまま保存する。未知の値は
# 従来どおりそのまま保存し、下流の fail-closed 検証で hidden に倒す。
if pip_mode == "show" and pip_rect:
    state["pip_mode"] = "show"
    state["pip_rect"] = pip_rect
fd, name = tempfile.mkstemp(prefix=os.path.basename(path), dir=os.path.dirname(path) or ".")
try:
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(name, path)
except Exception:
    try:
        os.unlink(name)
    except OSError:
        pass
    raise
PY
	broadcast_yield_audit "broadcast_yield_control" "activate" "corner=$corner ttl=$ttl"

	# 進行中の Twitch 予想を既存キャンセル経路で止める。失敗しても activate は成功とする
	# （キャンセル失敗は返金されない事故ではなく既存予想の継続で、配信面事故ではない）。
	if [ -x ./twitch_predictions.sh ]; then
		if ./twitch_predictions.sh cancel >/dev/null 2>&1; then
			broadcast_yield_audit "twitch_predictions" "cancel_on_activate"
		else
			broadcast_yield_audit "twitch_predictions" "cancel_on_activate_failed"
		fi
	fi

	# 配信投影の抑止マーカー。ファイルが無ければ何もしない。
	if [ -f "$PREDICTION_FILE" ]; then
		if python3 - "$PREDICTION_FILE" <<'PY' 2>/dev/null
import json, os, sys, tempfile
path = sys.argv[1]
try:
    state = json.load(open(path, encoding="utf-8"))
except Exception:
    # 破損した帳簿を抑止マーカーだけのJSONで上書きしない。
    sys.exit(1)
if not isinstance(state, dict):
    sys.exit(1)
state["broadcast_suppressed"] = True
fd, name = tempfile.mkstemp(prefix=os.path.basename(path), dir=os.path.dirname(path) or ".")
try:
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(name, path)
except Exception:
    try:
        os.unlink(name)
    except OSError:
        pass
    raise
PY
		then
			broadcast_yield_audit "current_prediction" "projection_suppressed"
		fi
	fi
	# 段階 3: pip_mode=show なら PiP へ、それ以外は必ずフルサイズへ収束。
	# best-effort: CDP/X11 が掴めなくても yield の activate 自体は成功とする
	# （PiP の失敗は見た目の問題であり、配信面の抑制契約を壊さない）。
	if command -v node >/dev/null 2>&1 && [ -f tools/pip_control.mjs ]; then
		if node tools/pip_control.mjs ensure >/dev/null 2>&1; then
			broadcast_yield_audit "pip_control" "ensure_on_activate"
		else
			broadcast_yield_audit "pip_control" "ensure_on_activate_failed"
		fi
	fi
	echo "broadcast_yield: activated (corner=$corner ttl=${ttl}s)"
	;;
deactivate)
	if [ -f "$STATE_FILE" ]; then
		rm -f "$STATE_FILE"
		broadcast_yield_audit "broadcast_yield_control" "deactivate"
	fi
	if [ -f "$PREDICTION_FILE" ]; then
		python3 - "$PREDICTION_FILE" <<'PY' 2>/dev/null || true
import json, os, sys, tempfile
path = sys.argv[1]
try:
    state = json.load(open(path, encoding="utf-8"))
except Exception:
    state = {}
if isinstance(state, dict) and "broadcast_suppressed" in state:
    state.pop("broadcast_suppressed", None)
    fd, name = tempfile.mkstemp(prefix=os.path.basename(path), dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(state, fh, ensure_ascii=False)
        os.replace(name, path)
    except Exception:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise
PY
	fi
	# 段階 3: 非 yield への復帰では必ずフルサイズへ戻す。状態ファイルは
	# 既に消えているため ensure の収束先は fullscreen（中途半端なサイズの
	# 残留を禁止する契約）。best-effort: 失敗しても deactivate は成功とする。
	if command -v node >/dev/null 2>&1 && [ -f tools/pip_control.mjs ]; then
		if node tools/pip_control.mjs ensure >/dev/null 2>&1; then
			broadcast_yield_audit "pip_control" "restore_on_deactivate"
		else
			broadcast_yield_audit "pip_control" "restore_on_deactivate_failed"
		fi
	fi
	echo "broadcast_yield: deactivated"
	;;
renew)
	corner="${2:-}"
	ttl="${3:-21600}"
	if [ -z "$corner" ]; then
		echo "Usage: $0 renew <corner> [ttl_sec]" >&2
		exit 2
	fi
	# 既存の active state の TTL だけを延長する。activate と違い PiP 操作や
	# predictions cancel を行わない（rotation tick ごとの副作用再実行を防ぐ）。
	# expires_at の fail-closed 検証は lib/broadcast_yield.sh と同じ契約:
	# 欠損・非数値・非有限・非正・期限切れは refuse し、蘇生しない。
	if python3 - "$STATE_FILE" "$corner" "$ttl" <<'PY'
import json, math, os, sys, tempfile, time
path, corner, ttl = sys.argv[1], sys.argv[2], int(sys.argv[3])
try:
    state = json.load(open(path, encoding="utf-8"))
except Exception:
    sys.exit(1)
if (not isinstance(state, dict) or state.get("active") is not True
        or state.get("corner") != corner):
    sys.exit(1)
expires = state.get("expires_at")
if (type(expires) not in (int, float) or not math.isfinite(expires)
        or expires <= 0 or time.time() > expires):
    sys.exit(1)
state["expires_at"] = int(time.time()) + ttl
fd, name = tempfile.mkstemp(prefix=os.path.basename(path), dir=os.path.dirname(path) or ".")
try:
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(name, path)
except Exception:
    try:
        os.unlink(name)
    except OSError:
        pass
    raise
sys.exit(0)
PY
	then
		broadcast_yield_audit "broadcast_yield_control" "renew" "corner=$corner ttl=$ttl"
		echo "broadcast_yield: renewed (corner=$corner ttl=${ttl}s)"
	else
		echo "broadcast_yield: renew refused (corner=$corner)" >&2
		exit 1
	fi
	;;
status)
	if broadcast_yield_active; then
		echo "broadcast_yield: active"
		cat "$STATE_FILE" 2>/dev/null || true
	else
		echo "broadcast_yield: inactive"
	fi
	;;
*)
	echo "Usage: $0 activate <corner> [ttl_sec] [pip_mode] [pip_rect] [game] | renew <corner> [ttl_sec] | deactivate | status" >&2
	exit 2
	;;
esac
