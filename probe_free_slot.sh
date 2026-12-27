#!/usr/bin/env bash
# free枠モデルの上流復旧を1回だけ確認するプローブ。
# cron 例: */30 * * * * /home/ubuntu/soren/probe_free_slot.sh >> logs/ai_stderr.log 2>&1
#
# - FREE_PROBE_MODELS (カンマ区切り。空なら既定の3モデル)
# - 各モデルへ短文を投げ、成功/失敗を tmp/state/free_slot_probe/<key> に記録
# - 前回失敗→今回成功の遷移で overlay_notify し、ai_stderr.log へ復旧を記録
# - probe失敗・helper不足では exit 0 (cron で安全)。runtime root不正はrc78でfail closed
set -u

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	printf '%s\n' "probe_free_slot: canonical script path unavailable" >&2
	exit 78
}
# Runtime state, helper delegation shims, overlay notification, logs, and probe
# results belong to the caller's game runtime. Delegation shims export SOREN_ROOT
# so those effects do not move into this canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	printf '%s\n' "probe_free_slot: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || exit 0
log() { printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*"; }

MODELS="${FREE_PROBE_MODELS:-opencode:muse-spark-1.3-contributor-free,opencode:deepseek-v4-flash-free,opencode:muse-spark-1.2-contributor-free}"
STATE_DIR="${FREE_PROBE_STATE_DIR:-tmp/state/free_slot_probe}"
TIMEOUT_SEC="${FREE_PROBE_TIMEOUT:-45}"
mkdir -p "$STATE_DIR" 2>/dev/null || true

opencode_bin="${OPENCODE_BIN:-/snap/bin/opencode}"
[ -x "$opencode_bin" ] || opencode_bin="opencode"
gate_exec="${OPENCODE_ROTATION_GATE_EXEC:-./lib/opencode_rotation_gate_exec.sh}"
if [ ! -f "$gate_exec" ]; then
	log "[FreeProbe] rotation gate helper missing; skip probes"
	exit 0
fi

IFS=',' read -ra _models <<<"$MODELS"
for agent in "${_models[@]}"; do
	agent="${agent#"${agent%%[![:space:]]*}"}"
	agent="${agent%"${agent##*[![:space:]]}"}"
	[ -z "$agent" ] && continue
	model="$agent"
	case "$agent" in
	opencode:*) model="opencode/${agent#opencode:}" ;;
	esac
	key=$(printf '%s' "$agent" | tr ':/ ' '___')
	state_file="$STATE_DIR/$key"
	prev=""
	[ -f "$state_file" ] && prev=$(cat "$state_file" 2>/dev/null)
	queue_token=""
	queue_token=$(AI_GENERATION_QUEUE_OWNER_PID="$$" ./lib/ai_generation_queue_cli.sh acquire radio)
	queue_rc=$?
	if [ "$queue_rc" -ne 0 ]; then
		log "[FreeProbe] ${agent} skipped: AI queue unavailable (rc=${queue_rc})"
		continue
	fi

	case "$model" in
	opencode/muse-spark-1.[23]-contributor-free)
		out=$(python3 lib/opencode_rate_limit_guard.py "$TIMEOUT_SEC" bash "$gate_exec" "$opencode_bin" run --title docich:probe --print-logs --model "$model" \
			'「はい」とだけ返してください。他の文字は出力しないでください。' </dev/null 2>&1)
		;;
	*)
		out=$(timeout --kill-after=5s "$TIMEOUT_SEC" bash "$gate_exec" "$opencode_bin" run --title docich:probe --model "$model" \
			'「はい」とだけ返してください。他の文字は出力しないでください。' </dev/null 2>&1)
		;;
	esac
	rc=$?
	[ -n "$queue_token" ] && AI_GENERATION_QUEUE_OWNER_PID="$$" ./lib/ai_generation_queue_cli.sh release radio "$queue_token" >/dev/null 2>&1 || true
	if [ "$rc" -eq 0 ] && printf '%s\n' "$out" | grep -qx 'はい' && ! printf '%s' "$out" | grep -Eiq 'error|unexpected server'; then
		printf 'ok %s\n' "$(date +%s)" >"$state_file"
		if [ "${prev%% *}" != "ok" ] && [ -n "$prev" ]; then
			log "[FreeProbe] ${agent} RECOVERED (prev=${prev})"
			if [ -x ./overlay_notify.sh ]; then
				./overlay_notify.sh radio "free枠復旧" "${agent} が応答を返しました。通常チェーンは休止期限後に再試行します。" "info" >/dev/null 2>&1 || true
			fi
		fi
	else
		reason="rc=$rc"
		[ "$rc" -eq 79 ] && reason="rate_limited"
		[ "$rc" -eq 124 ] && reason="timeout ${TIMEOUT_SEC}s"
		printf '%s %s\n' "$(date +%s)" "$reason" >"$state_file"
		log "[FreeProbe] ${agent} down (${reason})"
	fi
done
exit 0
