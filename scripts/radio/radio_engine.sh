# broadcast/radio_engine.sh - AI実行ラッパー, パース, サニタイズ, 生成&再生

_RADIO_ENGINE_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." >/dev/null 2>&1 && pwd)"
if [ -f "$_RADIO_ENGINE_DOCICH_ROOT/scripts/radio/direct_generate.sh" ]; then
	. "$_RADIO_ENGINE_DOCICH_ROOT/scripts/radio/direct_generate.sh"
fi

#=== opencode run を疑似TTY付きで実行 ===

_radio_opencode_should_defer_for_improve() {
	[ "${RADIO_OPENCODE_DEFER_DURING_IMPROVE:-1}" = "1" ] || return 1
	local _state_dir="${TMP_STATE_DIR:-tmp/state}"
	# 改善ジョブとの同時実行制御は _ai_generation_queue_run 側のレーンゲート
	# (_ai_radio_improve_gate) へ移行済み。improve.lock はゲーム履歴のデータ
	# ファイルで常時存在するためここでは見ない。rate_limit_backoff 中の
	# 即時失敗だけ残す。
	if [ -f "$_state_dir/rate_limit_backoff" ]; then
		return 0
	fi
	return 1
}

# ピーク時間帯なら true (issue #14)。既定のラジオ生成エージェントは deepseek
# (RADIO_AGENTS 先頭) のため、IMPROVE と同じピーク帯 (UTC 01:00-04:00, 06:00-10:00)
# でラジオ生成を defer する。_is_peak_hour_utc は strategy/improve.sh 由来 (source 順序で利用可)。
_radio_peak_hour_should_defer() {
	[ "${RADIO_PEAK_HOUR_DEFER_ENABLED:-1}" = "1" ] || return 1
	_is_peak_hour_utc "" "${RADIO_PEAK_HOUR_UTC_RANGES:-01:00-04:00,06:00-10:00}"
}

_run_opencode_radio_unqueued() {
	local agent="$1" prompt_file="$2"
	local raw_file raw_text cleaned model="$agent"
	local -a model_args=()
	case "$agent" in
	openrouter:*)
		model="openrouter/${agent#openrouter:}"
		model_args=(--model "$model")
		;;
	opencode-go:*)
		model="opencode-go/${agent#opencode-go:}"
		model_args=(--model "$model")
		;;
	opencode-go/* | opencode/* | */*)
		model_args=(--model "$model")
		;;
	opencode:*)
		model="opencode/${agent#opencode:}"
		model_args=(--model "$model")
		;;
	*)
		model_args=(--agent "$agent")
		;;
	esac
	# 既定の思考量だと長い依頼で本文を返さないことがある (lib/ai_generate.sh と同じ)。
	# beam-contributor には colon 指定を正規化した場合と slash 直指定の両方で
	# 同じ low reasoning を使う。片方だけ高思考量になると fallback chain の
	# 成否が指定形式に依存し、本文なし失敗が再発する。
	[ "$model" = "opencode-go/beam-contributor" ] && model_args+=(--variant low)
	if _radio_opencode_should_defer_for_improve; then
		log "[RADIO] opencode deferred during rate_limit_backoff (agent=$agent)" >&2
		return 1
	fi
	raw_file=$(mktemp /tmp/eloop_radio_raw_XXXXXXXX)
	mkdir -p "$(_opencode_xdg_state_home)/opencode/locks" 2>/dev/null || true
	mkdir -p "$(_opencode_xdg_data_home)/opencode" 2>/dev/null || true
	_opencode_sync_auth_to_xdg
	# opencode 1.3.x 以降は非 TTY でも動くため script(1) pty ラッパは廃止
	_opencode_rotation_gate_run env XDG_STATE_HOME="$(_opencode_xdg_state_home)" XDG_DATA_HOME="$(_opencode_xdg_data_home)" OPENCODE_PERMISSION="$RADIO_OPENCODE_PERMISSION" LC_ALL=en_US.UTF-8 \
		timeout "${RADIO_OPENCODE_TIMEOUT}" \
		opencode run "${model_args[@]}" "$(cat "$prompt_file")" \
		>"$raw_file" 2>&1
	local rc=$?
	if [ $rc -eq 124 ]; then
		log "[RADIO] opencode timeout (${RADIO_OPENCODE_TIMEOUT}s, agent=$agent)" >&2
		rm -f "$raw_file"
		return 1
	fi
	if [ $rc -ne 0 ] && [ ! -s "$raw_file" ]; then
		log "[RADIO] opencode failed (rc=$rc, no output, agent=$agent)" >&2
		rm -f "$raw_file"
		return 1
	fi
	raw_text=$(cat "$raw_file")
	_notify_webfetch_failure "RADIO" "$agent" "$raw_text" "radio" || true
	cleaned=$(printf '%s' "$raw_text" | _ai_guard_model_output)
	# 本文の後ろへ漏れるチャット内部表現を落とす。
	if [ "$model" = "opencode-go/beam-contributor" ]; then
		cleaned=$(printf '%s' "$cleaned" | _ai_strip_reasoning_blocks)
	fi
	rm -f "$raw_file"
	if _contains_provider_error_text "$cleaned"; then
		log "[RADIO] opencode provider error treated as failure (agent=$agent)" >&2
		return 1
	fi
	printf '%s' "$cleaned"
}

_run_opencode_radio() {
	local agent="$1" prompt_file="$2"
	case "$agent" in
	codex | codex:* | vercel:* | amd:*)
		case "$agent" in
		vercel:* | amd:*)
			# _ai_dispatch does not check shared backoff itself (only
			# ai_generate_list does); honor it here like radio_corners.
			if command -v _ai_backoff_check >/dev/null 2>&1 && ! _ai_backoff_check "$agent"; then
				log "[RADIO] ${agent} shared backoff skip ($(_ai_backoff_remaining "$agent")s remaining)" >&2
				return 1
			fi
			;;
		esac
		# Delegated specs bypass _radio_opencode_should_defer_for_improve
		# (same as the pre-existing codex branch); the queue-side gate in
		# _ai_dispatch/_ai_call_opencode still applies.
		AI_DISPATCH_RECORD_WINNER=0 _ai_dispatch "RADIO" "$agent" "$prompt_file" "${RADIO_OPENCODE_TIMEOUT:-240}"
		return $?
		;;
	esac
	if _radio_opencode_should_defer_for_improve; then
		log "[RADIO] opencode deferred during rate_limit_backoff (agent=$agent)" >&2
		return 1
	fi
	local resolved_model="$agent"
	case "$agent" in
	openrouter:*) resolved_model="openrouter/${agent#openrouter:}" ;;
	opencode-go:*) resolved_model="opencode-go/${agent#opencode-go:}" ;;
	opencode:*) resolved_model="opencode/${agent#opencode:}" ;;
	esac
	# Provider非依存の共有429バックオフ。特別扱いではなく全direct-chain候補に適用する。
	if command -v _ai_backoff_check >/dev/null 2>&1 && ! _ai_backoff_check "$agent"; then
		log "[RADIO] ${agent} shared backoff skip ($(_ai_backoff_remaining "$agent")s remaining)" >&2
		return 1
	fi
	if command -v _ai_stats_record >/dev/null 2>&1; then
		local _saved_record_winner="${AI_DISPATCH_RECORD_WINNER:-0}"
		AI_DISPATCH_RECORD_WINNER=1
		_ai_stats_record "attempt" "RADIO" "$agent" "" "$resolved_model"
	fi
	local rc
	_ai_generation_queue_run "RADIO:opencode:${agent}" _run_opencode_radio_unqueued "$@"
	rc=$?
	if command -v _ai_stats_record >/dev/null 2>&1; then
		AI_DISPATCH_RECORD_WINNER="$_saved_record_winner"
		if [ "$rc" -eq 0 ]; then
			_ai_stats_record "ok" "RADIO" "$agent" "$rc" "$resolved_model"
		else
			_ai_stats_record "fail" "RADIO" "$agent" "$rc" "$resolved_model"
		fi
	fi
	return "$rc"
}

_run_opencode_comment_unqueued() {
	local agent="$1" prompt_file="$2"
	local raw_file raw_text sandbox_dir sandbox_prompt timeout_sec
	timeout_sec="${COMMENT_OPENCODE_TIMEOUT:-$RADIO_OPENCODE_TIMEOUT}"
	raw_file=$(mktemp /tmp/eloop_comment_raw_XXXXXXXX)
	sandbox_dir=$(create_sandbox \
		"README.md" \
		"strategy.py" \
		"prompts/comment_response.md" \
		"$COMMENT_SPOKEN_HISTORY_DIR" \
		"$PAST_RADIO_TOPICS" \
		"score_history.txt" \
		"$RUSSIA_CREATION_HISTORY_FILE" \
		"$SOVIET_CREATION_HISTORY_FILE" \
		"$ROLLING_SCORES_FILE" \
		"show_status.sh" \
		"show_status_g.sh" \
		"status_dashboard.py")
	if [ -z "$sandbox_dir" ] || [ ! -d "$sandbox_dir" ]; then
		log "[COMMENT] sandbox作成失敗 -> direct opencode" >&2
		rm -f "$raw_file"
		# The caller already owns the comment lane. Re-entering the shared
		# radio lane here would deadlock when the sandbox fallback is used.
		_run_opencode_radio_unqueued "$agent" "$prompt_file"
		return
	fi
	sandbox_prompt="$sandbox_dir/tmp/comment_prompt.txt"
	mkdir -p "$(dirname "$sandbox_prompt")"
	cp "$prompt_file" "$sandbox_prompt" 2>/dev/null || {
		destroy_sandbox "$sandbox_dir"
		rm -f "$raw_file"
		return 1
	}
	# opencode 1.3.x 以降は非 TTY でも動くため script(1) pty ラッパは廃止
	mkdir -p "$(_opencode_xdg_state_home)/opencode/locks" 2>/dev/null || true
	mkdir -p "$(_opencode_xdg_data_home)/opencode" 2>/dev/null || true
	_opencode_sync_auth_to_xdg
	(
		cd "$sandbox_dir" || exit 1
		_opencode_rotation_gate_run env XDG_STATE_HOME="$(_opencode_xdg_state_home)" XDG_DATA_HOME="$(_opencode_xdg_data_home)" OPENCODE_PERMISSION="$COMMENT_OPENCODE_PERMISSION" LC_ALL=en_US.UTF-8 \
			timeout "$timeout_sec" \
			opencode run --agent "$agent" "$(cat tmp/comment_prompt.txt)"
	) >"$raw_file" 2>&1
	local rc=$?
	destroy_sandbox "$sandbox_dir"
	if [ $rc -eq 124 ]; then
		log "[COMMENT] opencode timeout (${timeout_sec}s, agent=$agent)" >&2
		rm -f "$raw_file"
		return 1
	fi
	if [ $rc -ne 0 ] && [ ! -s "$raw_file" ]; then
		log "[COMMENT] opencode failed (rc=$rc, no output, agent=$agent)" >&2
		rm -f "$raw_file"
		return 1
	fi
	raw_text=$(cat "$raw_file")
	_notify_webfetch_failure "COMMENT" "$agent" "$raw_text" "comment" || true
	printf '%s' "$raw_text" | _ai_guard_model_output
	rm -f "$raw_file"
}

_run_opencode_comment() {
	_ai_generation_queue_run "COMMENT:opencode:${1:-unknown}" _run_opencode_comment_unqueued "$@"
}

_run_claude_comment_with_model_unqueued() {
	local prompt_file="$1"
	local model="${2:-$RADIO_CLAUDE_MODEL}"
	local sandbox_dir sandbox_prompt output timeout_sec
	timeout_sec="${COMMENT_CLAUDE_TIMEOUT:-180}"
	sandbox_dir=$(create_sandbox \
		"README.md" \
		"strategy.py" \
		"prompts/comment_response.md" \
		"$COMMENT_SPOKEN_HISTORY_DIR" \
		"$PAST_RADIO_TOPICS" \
		"score_history.txt" \
		"$RUSSIA_CREATION_HISTORY_FILE" \
		"$SOVIET_CREATION_HISTORY_FILE" \
		"$ROLLING_SCORES_FILE" \
		"show_status.sh" \
		"show_status_g.sh" \
		"status_dashboard.py")
	if [ -z "$sandbox_dir" ] || [ ! -d "$sandbox_dir" ]; then
		log "[COMMENT] sandbox作成失敗 -> direct claude" >&2
		_run_claude_radio_with_model "$prompt_file" "$model"
		return
	fi
	sandbox_prompt="$sandbox_dir/tmp/comment_prompt.txt"
	mkdir -p "$(dirname "$sandbox_prompt")"
	cp "$prompt_file" "$sandbox_prompt" 2>/dev/null || {
		destroy_sandbox "$sandbox_dir"
		return 1
	}
	local stderr_file
	stderr_file=$(mktemp /tmp/eloop_claude_comment_stderr_XXXXXXXX)
	local stderr_preview="" provider_error=false login_error=false
	output=$(
		cd "$sandbox_dir" &&
			cat 'tmp/comment_prompt.txt' | timeout "$timeout_sec" claude -p --model "$model" --tools "$COMMENT_CLAUDE_TOOLS" --permission-mode dontAsk 2>"$stderr_file"
	)
	local rc=$?
	if [ -s "$stderr_file" ]; then
		stderr_preview=$(head -c 4000 "$stderr_file")
	fi
	if _contains_provider_error_text "$output" || { [ -n "$stderr_preview" ] && _contains_provider_error_text "$stderr_preview"; }; then
		provider_error=true
	fi
	if _contains_claude_login_error_text "$output" || { [ -n "$stderr_preview" ] && _contains_claude_login_error_text "$stderr_preview"; }; then
		login_error=true
	fi
	if [ -n "$stderr_preview" ] || [ "$provider_error" = "true" ]; then
		mkdir -p "$(dirname "$COMMENT_CLAUDE_LOG_FILE")" 2>/dev/null || true
		{
			printf '[%s] rc=%s model=%s tools=%s\n' "$(date '+%F %T')" "$rc" "$model" "$COMMENT_CLAUDE_TOOLS"
			if [ -n "$stderr_preview" ]; then
				printf '[stderr]\n%s\n' "$stderr_preview"
			fi
			if [ "$provider_error" = "true" ]; then
				printf '[stdout]\n'
				printf '%s' "$output" | head -c 4000
				printf '\n'
			fi
			printf '\n\n'
		} >>"$COMMENT_CLAUDE_LOG_FILE" 2>/dev/null || true
		[ -n "$stderr_preview" ] && log "[COMMENT] claude stderr: $(printf '%s' "$stderr_preview" | head -c 500)" >&2
	fi
	[ "$login_error" = "true" ] && log "[COMMENT] claude unavailable: not logged in" >&2
	rm -f "$stderr_file"
	destroy_sandbox "$sandbox_dir"
	if [ $rc -eq 124 ]; then
		log "[COMMENT] claude timeout (${timeout_sec}s, model=$model)" >&2
		return 1
	fi
	if [ "$provider_error" = "true" ]; then
		log "[COMMENT] claude provider/auth error treated as failure (model=$model)" >&2
		return 1
	fi
	if [ $rc -ne 0 ]; then
		log "[COMMENT] claude failed (rc=$rc, model=$model)" >&2
		return 1
	fi
	printf '%s' "$output"
}

_run_claude_comment_with_model() {
	_ai_generation_queue_run "COMMENT:claude:${2:-$RADIO_CLAUDE_MODEL}" _run_claude_comment_with_model_unqueued "$@"
}

_run_claude_comment() {
	_run_claude_comment_with_model "$1" "$RADIO_CLAUDE_MODEL"
}

_run_comment_agent() {
	local agent="$1" prompt_file="$2"
	_ai_dispatch "COMMENT" "$agent" "$prompt_file"
}

_run_claude_radio_with_model_unqueued() {
	local prompt_file="$1"
	local model="${2:-$RADIO_CLAUDE_MODEL}"
	local prompt output timeout_sec
	timeout_sec="${RADIO_CLAUDE_TIMEOUT:-120}"
	if [ ! -s "$prompt_file" ]; then
		return 1
	fi
	# command substitution に混ざらないよう stderr に出す
	log "[RADIO] claude call (model=$model, prompt=$(wc -c <"$prompt_file" | tr -d ' ')B)" >&2
	local stderr_file
	stderr_file=$(mktemp /tmp/eloop_claude_stderr_XXXXXXXX)
	local stderr_preview="" provider_error=false login_error=false
	output=$(cat "$prompt_file" | timeout "$timeout_sec" claude -p --model "$model" --tools "$RADIO_CLAUDE_TOOLS" --permission-mode dontAsk 2>"$stderr_file")
	local rc=$?
	if [ -s "$stderr_file" ]; then
		stderr_preview=$(head -c 500 "$stderr_file")
		log "[RADIO] claude stderr: $stderr_preview" >&2
	fi
	if _contains_provider_error_text "$output" || { [ -n "$stderr_preview" ] && _contains_provider_error_text "$stderr_preview"; }; then
		provider_error=true
	fi
	if _contains_claude_login_error_text "$output" || { [ -n "$stderr_preview" ] && _contains_claude_login_error_text "$stderr_preview"; }; then
		login_error=true
	fi
	[ "$login_error" = "true" ] && log "[RADIO] claude unavailable: not logged in" >&2
	rm -f "$stderr_file"
	if [ $rc -eq 124 ]; then
		log "[RADIO] claude timeout (${timeout_sec}s, model=$model)" >&2
		return 1
	fi
	if [ "$provider_error" = "true" ]; then
		log "[RADIO] claude provider/auth error treated as failure (model=$model)" >&2
		return 1
	fi
	if [ $rc -ne 0 ]; then
		log "[RADIO] claude failed (rc=$rc, model=$model)" >&2
		return 1
	fi
	printf '%s' "$output"
}

_run_claude_radio_with_model() {
	_ai_generation_queue_run "RADIO:claude:${2:-$RADIO_CLAUDE_MODEL}" _run_claude_radio_with_model_unqueued "$@"
}

_run_claude_radio() {
	_ai_call_claude "RADIO" "$1" "$RADIO_CLAUDE_MODEL"
}

_run_radio_agent() {
	local agent="$1" prompt_file="$2"
	_ai_dispatch "RADIO" "$agent" "$prompt_file"
}

# _radio_stage_research <corner_name> <topic> <raw_grounding_data>
#   Webグラウンディングデータを軽量AIで2000字以内のブリーフィングに凝縮する。
#   RADIO_BRIEFING_ENABLED=0(default) のときはパススルー(truncate only)。
#   stdout: condensed briefing text
_radio_stage_research() {
	local corner_name="$1" topic="$2" raw_data="$3"

	# データなし → 空を返す
	[ -z "$raw_data" ] && return 0

	local max_chars="${RADIO_BRIEFING_MAX_CHARS:-2000}"

	# データが十分小さい場合はAI凝縮不要
	if [ "${#raw_data}" -le "$max_chars" ]; then
		printf '%s' "$raw_data"
		return 0
	fi

	# RADIO_BRIEFING_ENABLED=0 のときはそのままtruncate
	if [ "${RADIO_BRIEFING_ENABLED:-0}" != "1" ]; then
		printf '%s' "${raw_data:0:$max_chars}"
		return 0
	fi

	# 軽量AIで凝縮
	local briefing_model="${RADIO_BRIEFING_MODEL:-${RADIO_CLAUDE_MODEL:-claude-haiku-4-5-20251001}}"
	local briefing_prompt_file briefing
	briefing_prompt_file=$(mktemp /tmp/eloop_radio_briefing_XXXXXXXX)
	cat >"$briefing_prompt_file" <<BPROMPT
以下はウェブ検索結果です。このデータから「${topic}」について放送に使える重要な事実・ポイントを日本語で${max_chars}字以内にまとめてください。

ルール:
- 事実のみ抽出（広告・SEOスパム・重複を除去）
- 固有名詞・数値・日付を正確に保持
- 放送DJ向けの簡潔な要約として書く
- 「まとめ：」などの前置きなしで、要約内容をそのまま書き出すこと
- 確認できた範囲で書き、不明な点は断定しないこと

【検索結果】
${raw_data}
BPROMPT

	log "[RADIO:${corner_name}] Stage1: グラウンディング凝縮 (${#raw_data}字 → ${max_chars}字以内, model=${briefing_model})" >&2
	briefing=$(_run_claude_radio_with_model "$briefing_prompt_file" "$briefing_model" 2>/dev/null)
	rm -f "$briefing_prompt_file"

	if [ -n "$briefing" ] && [ "${#briefing}" -ge 50 ]; then
		log "[RADIO:${corner_name}] Stage1: 凝縮完了 (${#briefing}字)" >&2
		printf '%s' "$briefing"
	else
		# 凝縮失敗 → truncateにフォールバック
		log "[RADIO:${corner_name}] Stage1: 凝縮失敗 → truncateフォールバック" >&2
		printf '%s' "${raw_data:0:$max_chars}"
	fi
}

_sanitize_radio_research_memo() {
	python3 -c "$(
		cat <<'PY'
import re
import sys

drop_line_patterns = [
    r'^\s*%?\s*(?:WebFetch|WebSearch)\b.*$',
    r'.*(?:WebFetch|WebSearch).*$',
    r'^\s*[✗✕×]\s*(?:webfetch|websearch)\s+failed\b.*$',
    r'^\s*[✱→►▸]\s*(?:Grep|Read|Glob|List|WebFetch|WebSearch)\b.*$',
    r'^\s*(?:Error|Warning)\s*:\s*(?:Request failed with status code|Unable to connect|The operation was aborted|permission to use this specific tool call|file not found|no such file or directory|permission denied)\b.*$',
    r'^\s*\{\s*"query"\s*:.*$',
    # 本文が取れないことを嘆くメタ説明・作業メモ節は読み上げ本文へ流さない。
    # 本文が無い場合は検索で再構成した材料だけを残す。
    r'(?:本文|全文|記事|元記事|一次情報).{0,25}(?:確認|取得|入手|参照|読込|読み込).{0,15}(?:でき(?:ない|ません|ず|ていな)|不可|失敗)',
    r'(?:本文|全文|記事|元記事|一次情報).{0,20}(?:404|not found|未確認|未取得)',
    r'^\s*[^\n]*(?:本文|全文)(?:の|を|は)?(?:直接)?(?:取得|確認|入手|読み込み)[^\n]*$',
    r'.*(?:推奨手順|推奨事項|残タスク|残件|未完了タスク).*$',
    r'^\s*未確認(?:点|事項|の点)?\s*[:：].*$',
    r'^\s*(?:#{1,6}\s*|[-*・●]\s*)*(?:未完了タスク|残タスク|残件|次の推奨手順|推奨手順|推奨事項|これまでの調査結果|達成状況|調査結果まとめ).*$',
    r'^\s*[（(]?(?:本文|全文)未確認[）)]?\s*$',
]

clean = []
for raw in sys.stdin.read().splitlines():
    line = raw.strip()
    if not line:
        clean.append(raw.rstrip())
        continue
    if any(re.search(pat, line, flags=re.IGNORECASE) for pat in drop_line_patterns):
        continue
    clean.append(raw.rstrip())

out = "\n".join(clean)
out = re.sub(r'\n{3,}', '\n\n', out).strip()
sys.stdout.write(out)
PY
	)"
}

_run_ollama_radio_unqueued() {
	local prompt_file="$1"
	local model="${2:-$RADIO_OLLAMA_MODEL}"
	local timeout_sec="${3:-$RADIO_OLLAMA_TIMEOUT}"
	local prompt output
	if [ ! -s "$prompt_file" ]; then
		return 1
	fi
	log "[RADIO] ollama call (model=$model, prompt=$(wc -c <"$prompt_file" | tr -d ' ')B)" >&2
	prompt=$(cat "$prompt_file")
	local stderr_file
	stderr_file=$(mktemp /tmp/eloop_ollama_stderr_XXXXXXXX)
	output=$(
		ANTHROPIC_AUTH_TOKEN="ollama" \
			ANTHROPIC_BASE_URL="$OLLAMA_BASE_URL" \
			ANTHROPIC_API_KEY="" \
			timeout "$timeout_sec" claude -p "$prompt" --model="$model" --permission-mode=acceptEdits 2>"$stderr_file"
	)
	local rc=$?
	local stderr_preview=""
	if [ -s "$stderr_file" ]; then
		stderr_preview=$(head -c 500 "$stderr_file")
		log "[RADIO] ollama stderr: $stderr_preview" >&2
	fi
	rm -f "$stderr_file"
	if [ $rc -eq 124 ]; then
		log "[RADIO] ollama timeout (${timeout_sec}s, model=$model)" >&2
		return 1
	fi
	if [ $rc -ne 0 ]; then
		log "[RADIO] ollama failed (rc=$rc, model=$model)" >&2
		return 1
	fi
	if _contains_provider_error_text "$output"; then
		log "[RADIO] ollama provider error treated as failure (model=$model)" >&2
		return 1
	fi
	printf '%s' "$output"
}

_run_ollama_radio() {
	_ai_generation_queue_run "RADIO:ollama:${2:-$RADIO_OLLAMA_MODEL}" _run_ollama_radio_unqueued "$@"
}

_run_ollama_comment_unqueued() {
	local prompt_file="$1"
	local model="${2:-$COMMENT_OLLAMA_MODEL}"
	local timeout_sec="${3:-$COMMENT_OLLAMA_TIMEOUT}"
	local prompt output
	if [ ! -s "$prompt_file" ]; then
		return 1
	fi
	prompt=$(cat "$prompt_file")
	log "[COMMENT] ollama call (model=$model, prompt=$(printf '%s' "$prompt" | wc -c | tr -d ' ')B)" >&2
	local stderr_file
	stderr_file=$(mktemp /tmp/eloop_ollama_comment_stderr_XXXXXXXX)
	output=$(
		ANTHROPIC_AUTH_TOKEN="ollama" \
			ANTHROPIC_BASE_URL="$OLLAMA_BASE_URL" \
			ANTHROPIC_API_KEY="" \
			timeout "$timeout_sec" claude -p "$prompt" --model="$model" --permission-mode=acceptEdits 2>"$stderr_file"
	)
	local rc=$?
	if [ -s "$stderr_file" ]; then
		log "[COMMENT] ollama stderr: $(head -c 500 "$stderr_file")" >&2
	fi
	rm -f "$stderr_file"
	if [ $rc -eq 124 ]; then
		log "[COMMENT] ollama timeout (${timeout_sec}s, model=$model)" >&2
		return 1
	fi
	if [ $rc -ne 0 ]; then
		log "[COMMENT] ollama failed (rc=$rc, model=$model)" >&2
		return 1
	fi
	if _contains_provider_error_text "$output"; then
		log "[COMMENT] ollama provider error treated as failure (model=$model)" >&2
		return 1
	fi
	printf '%s' "$output"
}

_run_ollama_comment() {
	_ai_generation_queue_run "COMMENT:ollama:${2:-$COMMENT_OLLAMA_MODEL}" _run_ollama_comment_unqueued "$@"
}

_write_radio_corner_status() {
	local status="$1" corner_name="$2" game_num="$3" score="$4" topic="${5:-}" reason="${6:-}" selected_news="${7:-}" extra_json="${8:-}"
	python3 - "$RADIO_CORNER_STATUS_FILE" "$status" "$corner_name" "$game_num" "$score" "$topic" "$reason" "$selected_news" "$extra_json" <<'PY' >/dev/null 2>&1
import json
import sys
from datetime import datetime, timezone

out_file, status, corner_name, game_num_raw, score_raw, topic, reason, selected_news, extra_json = sys.argv[1:9]

def to_int(value: str) -> int:
    try:
        return int(value)
    except Exception:
        return 0

payload = {
    "status": status,
    "corner": corner_name,
    "game_num": to_int(game_num_raw),
    "score": to_int(score_raw),
    "topic": topic,
    "reason": reason,
    "selected_news": selected_news,
    "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
}

if extra_json:
    try:
        extra = json.loads(extra_json)
    except Exception:
        extra = {"note": extra_json}
    if isinstance(extra, dict):
        payload.update(extra)

with open(out_file, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY
}

_clean_comment_talk() {
	local preserve_paragraphs="${2:-0}"
	printf '%s\n' "$1" | PRESERVE_COMMENT_PARAGRAPHS="$preserve_paragraphs" python3 -c "$(
		cat <<'PY'
import re
import sys
import os

raw_text = sys.stdin.read()
# LLM出力等に混入するリテラルの \n / \r / \t エスケープ表記を実改行・空白へ戻す。
# 二重エスケープ（\\n 等）も一段ずつ畳み込む。
_prev = None
while _prev != raw_text:
    _prev = raw_text
    for _lit, _real in (
        ("\\\\r\\\\n", "\n"), ("\\\\n", "\n"), ("\\\\r", "\n"), ("\\\\t", " "),
        ("\\r\\n", "\n"), ("\\n", "\n"), ("\\r", "\n"), ("\\t", " "),
    ):
        raw_text = raw_text.replace(_lit, _real)
lines = raw_text.splitlines()
preserve_paragraphs = os.environ.get("PRESERVE_COMMENT_PARAGRAPHS") == "1"
clean = []
for raw in lines:
    line = raw.strip()
    if not line:
        if preserve_paragraphs and clean and clean[-1] != "":
            clean.append("")
        continue
    if re.fullmatch(r'(assistant|analysis|final|tool_call|tool_result)', line, re.I):
        continue
    if re.fullmatch(r'(zai|glmflash|sonnet|claude|opencode)', line, re.I):
        continue
    if re.match(r'(agent|model|provider)\s*[:=]', line, re.I):
        continue
    if re.match(r'^[✗✕×].*\b(read|glob|grep|ls|edit|write|multiedit)\b.*\bfailed\b', line, re.I):
        continue
    if re.match(r'^[✱→►▸]\s*(read|glob|grep|ls|edit|write|multiedit)\b', line, re.I):
        continue
    if re.match(r'^(read|glob|grep|ls|edit|write|multiedit)\b', line, re.I):
        continue
    if re.match(r'^(error|warning)\s*:', line, re.I):
        continue
    if re.search(r'file not found:|no such file or directory|permission denied|invalid arguments|could not find oldstring|no changes to apply', line, re.I):
        continue
    if line.startswith('```') or line == '^D':
        continue
    clean.append(raw.rstrip())

if preserve_paragraphs:
    while clean and clean[-1] == "":
        clean.pop()

while clean:
    head = clean[0].strip()
    if re.match(r'^同志[^。]{0,140}という(コメント|ご質問|ご報告|ご挨拶|ご相談|ご指摘|話)ですね。?$', head):
        clean = clean[1:]
        continue
    if re.match(r'^(返信対象コメント|コメント前後文脈|直前コメント履歴|最近自分が実際に読み上げたコメント返し|前回のトーク内容|現在のゲーム状態メモ|配信UI説明メモ|ルール|再生成指示)', head):
        clean = clean[1:]
        continue
    if re.match(r'^(以下、|まず、?コメント|コメントを読み上げ)', head):
        clean = clean[1:]
        continue
    break

if preserve_paragraphs:
    text = "\n".join(clean).strip()
else:
    text = "\n".join(line for line in clean if line.strip()).strip()
text = re.sub(r'\n{3,}', '\n\n', text)
print(text, end='')
PY
	)"
}

_is_valid_comment_talk() {
	local talk="$1"
	local compact
	compact=$(printf '%s' "$talk" | tr -d '[:space:]')
	# Short factual answers and corrections are valid spoken replies.
	# Keep the Japanese/content guards; length is not a quality proxy.
	[ ${#compact} -ge 3 ] || return 1
	printf '%s' "$talk" | python3 -c 'import re, sys; sys.exit(0 if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", sys.stdin.read()) else 1)' || return 1
	printf '%s' "$talk" | grep -Eq '[。！？]' || return 1
	if printf '%s' "$talk" | grep -Eiq 'tool_call|tool_result|assistant_response|^analysis$|^final$|^assistant$|^provider[[:space:]]*[:=]|^model[[:space:]]*[:=]|^agent[[:space:]]*[:=]'; then
		return 1
	fi
	if _contains_provider_error_text "$talk" || printf '%s' "$talk" | grep -Eiq 'unexpected token|syntaxerror|referenceerror|typeerror|could not find oldstring|no changes to apply|rejected permission'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eiq '(^|[[:space:]])(read failed|edit failed|write failed|file not found:|no such file or directory|permission denied|invalid arguments)'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eiq '(^|[[:space:]])(read|glob|grep|ls|edit|write|multiedit)[[:space:]]+["./]'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eiq '^[[:space:]]*[✗✕×✱→►▸]'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eiq '(WebFetch|WebSearch)|(^|[[:space:]])[✗✕×][[:space:]]*(webfetch|websearch)[[:space:]]+failed\b'; then
		return 1
	fi
	# Missing evidence or unavailable search is not a provider error. Allow an
	# honest limitation instead of retrying until a model invents an answer.
	# ツール使用・汎用対話メタ応答の検出 (ollama モデルが返す場合がある)
	if printf '%s' "$talk" | grep -Eiq 'I can use the .* tool|WebFetch tool|Before I can proceed|grant permission|Would you like me to proceed'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eq '具体的な(質問|指示|情報)を|何について知りたい|どのようなご用件|遠慮なくお話し|今日のテーマは何|具体的に何について|準備はできています|お話を聞く準備'; then
		return 1
	fi
	return 0
}

_is_valid_radio_talk() {
	local talk="$1"
	local compact min_chars
	min_chars="${RADIO_FACT_CHECK_MIN_CHARS:-100}"
	compact=$(printf '%s' "$talk" | tr -d '[:space:]')
	[ ${#compact} -ge "$min_chars" ] || return 1
	printf '%s' "$talk" | grep -Eq '[。！？]' || return 1
	if printf '%s' "$talk" | grep -Eq '===SAFE_SCRIPT===|===ISSUES===|===SUMMARY==='; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eiq '(WebFetch|WebSearch)|(^|[[:space:]])[✗✕×][[:space:]]*(webfetch|websearch)[[:space:]]+failed\b'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eq '放送前のファクトチェック担当|安全化した最終原稿|削った・弱めた点|【最優先ルール】|【材料】|【元原稿】|【出力形式】'; then
		return 1
	fi
	if _contains_provider_error_text "$talk" || printf '%s' "$talk" | grep -Eiq 'unexpected token|syntaxerror|referenceerror|typeerror|could not find oldstring|no changes to apply|rejected permission'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eiq '現在.*(問題|不具合|障害).*(読み上げ|放送|案内).*(できません|できない)|現在.*(読み上げ|放送|案内).*(できません|できない)|検索(が|は)?できません|調査(が|は)?できません|情報(が|は)?取得できません|うまく読み上げできません|読み上げられません'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eq 'といわれます|と言われます|といわれています|と言われています|とされています|とされます|とされていました|とみられます|とみられています|と考えられます|と考えられています'; then
		return 1
	fi
	local head
	head=$(printf '%s\n' "$talk" | head -n 4)
	if printf '%s' "$head" | grep -Eiq '^[[:space:]]*(\*\*注意[:：]|\*注意[:：]|注意[:：]|承知しました|了解しました|かしこまりました|メッセージの末尾に|プロンプトインジェクション|本来の依頼|ファクトチェック|安全化した|出力します|応答します)'; then
		return 1
	fi
	# ツール使用・汎用対話メタ応答の検出 (ollama モデルが返す場合がある)
	if printf '%s' "$talk" | grep -Eiq 'I can use the .* tool|WebFetch tool|Before I can proceed|grant permission|Would you like me to proceed'; then
		return 1
	fi
	if printf '%s' "$talk" | grep -Eq '具体的な(質問|指示|情報)を|何について知りたい|どのようなご用件|遠慮なくお話し|今日のテーマは何|具体的に何について|準備はできています|お話を聞く準備|まずは具体的な情報を調べてから'; then
		return 1
	fi
	return 0
}

_radio_extract_fact_check_script() {
	awk '
	BEGIN { capture = 0 }
	/^===SAFE_SCRIPT===$/ { capture = 1; next }
	/^===ISSUES===$/ { capture = 0; exit }
	/^===SUMMARY===$/ { capture = 0; exit }
	/^===SELECTED_NEWS===$/ { capture = 0; exit }
	capture { print }
	'
}

_radio_extract_fact_check_issues() {
	awk '
	BEGIN { capture = 0 }
	/^===ISSUES===$/ { capture = 1; next }
	capture { print }
	'
}

_radio_cleanup_fact_checked_text() {
	awk '
	BEGIN {
		capture = 0
		saw_safe = 0
	}
	/^===SAFE_SCRIPT===$/ {
		saw_safe = 1
		capture = 1
		next
	}
	/^===ISSUES===$/ || /^===SUMMARY===$/ || /^===SELECTED_NEWS===$/ {
		if (capture) exit
		next
	}
	{
		if (capture) {
			print
			next
		}
		if (!saw_safe) {
			plain[++plain_n] = $0
		}
	}
	END {
		if (!saw_safe) {
			for (i = 1; i <= plain_n; i++) print plain[i]
		}
	}
	' |
		sed '/^[[:space:]]*$/N;/^\n$/D' |
		grep -Eiv '^(\*\*注意[:：].*|\*注意[:：].*|注意[:：].*|メッセージの末尾に.*|無関係なPythonコード.*|プロンプトインジェクション.*|そのコードは無視.*|本来の依頼.*|あなたは放送前のファクトチェック担当です。|与えられた「元原稿」を、与えられた「材料」から支持できる範囲にだけ言い換えてください。|目的は「誤情報を減らしつつ、面白さ・語り口・熱量をできるだけ保つこと」です。|【最優先ルール】|【コーナー】|【材料】|【Web検索で集めた資料】|【補足】|【元原稿】|【出力形式】|ここに安全化した最終原稿だけを書く|削った・弱めた点を短く列挙。なければ「なし」|---+)$' |
		grep -Ev '^- '
}

_radio_extract_prompt_section_value() {
	local header="$1" prompt_context="$2"
	printf '%s\n' "$prompt_context" | awk -v header="$header" '
	BEGIN { capture = 0 }
	$0 == header { capture = 1; next }
	capture {
		if ($0 ~ /^【/ ) exit
		if ($0 ~ /^[[:space:]]*$/) next
		print
		exit
	}
	'
}

_radio_extract_prompt_section_block() {
	local header="$1" prompt_context="$2"
	printf '%s\n' "$prompt_context" | awk -v header="$header" '
	BEGIN { capture = 0 }
	$0 == header { capture = 1; next }
	capture {
		if ($0 ~ /^【/ ) exit
		print
	}
	'
}

_radio_compact_fact_check_context() {
	local corner_name="$1" prompt_context="$2"
	local current_time mood situation block title_line compact
	current_time=$(_radio_extract_prompt_section_value "【現在時刻】" "$prompt_context")
	mood=$(_radio_extract_prompt_section_value "【時間帯の雰囲気】" "$prompt_context")
	situation=$(_radio_extract_prompt_section_block "【状況】" "$prompt_context")

	case "$corner_name" in
	news)
		block=$(_radio_extract_prompt_section_block "【最新ニュース - 実際の本日のニュース】" "$prompt_context")
		compact=$(
			cat <<EOF
【現在時刻】
${current_time}
【時間帯の雰囲気】
${mood}
【状況】
${situation}
【最新ニュース】
${block}
EOF
		)
		;;
	theme)
		block=$(_radio_extract_prompt_section_block "【今回の脱線テーマ指定】" "$prompt_context")
		compact=$(
			cat <<EOF
【現在時刻】
${current_time}
【時間帯の雰囲気】
${mood}
【状況】
${situation}
【今回の脱線テーマ指定】
${block}
EOF
		)
		;;
	soviet)
		block=$(_radio_extract_prompt_section_block "【今回の脱線テーマ指定】" "$prompt_context")
		compact=$(
			cat <<EOF
【現在時刻】
${current_time}
【時間帯の雰囲気】
${mood}
【状況】
${situation}
【今回の脱線テーマ指定】
${block}
EOF
		)
		;;
	weather | fortune | market | dinner | deals | survival)
		compact=$(
			cat <<EOF
【現在時刻】
${current_time}
【時間帯の雰囲気】
${mood}
【状況】
${situation}
EOF
		)
		;;
	strategy)
		block=$(_radio_extract_prompt_section_block "【作戦変更の差分】" "$prompt_context")
		compact=$(
			cat <<EOF
【現在時刻】
${current_time}
【時間帯の雰囲気】
${mood}
【状況】
${situation}
【作戦変更の差分】
${block}
EOF
		)
		;;
	*)
		compact="$prompt_context"
		;;
	esac

	if [ ${#compact} -gt 12000 ]; then
		printf '%s' "$compact" | tail -c 12000
	else
		printf '%s' "$compact"
	fi
}

_radio_parse_output_to_files() {
	local body_file="$1" summary_file="$2" selected_news_file="$3"
	local parser_file="$_RADIO_ENGINE_DOCICH_ROOT/lib/radio_parser.py"
	[ -r "$parser_file" ] || {
		log "[RADIO] parser missing: $parser_file" >&2
		return 1
	}
	python3 "$parser_file" --require-on-air-script \
		"$body_file" "$summary_file" "$selected_news_file"
}

_radio_mixed_language_helper() {
	printf '%s/lib/radio_mixed_language.py' "$_RADIO_ENGINE_DOCICH_ROOT"
}

_radio_mixed_language_spans() {
	local text_file="$1" corner_name="${2:-}"
	local helper
	helper=$(_radio_mixed_language_helper)
	[ -r "$helper" ] || return 1
	python3 "$helper" spans \
		--text-file "$text_file" \
		--corner "$corner_name" \
		--allowed-latin "${RADIO_QUALITY_ALLOWED_LATIN_WORDS:-}" \
		--format tsv \
		--reverse
}

_radio_mixed_language_b64_decode() {
	printf '%s' "$1" | python3 -c \
		'import base64,sys; sys.stdout.write(base64.urlsafe_b64decode(sys.stdin.read().encode()).decode("utf-8"))'
}

_radio_is_valid_mixed_language_repair_candidate() {
	local candidate="$1"
	[ -n "$candidate" ] || return 1
	_contains_provider_error_text "$candidate" && return 1
	# 局所置換の返答に説明・コードフェンス・メタ見出しを混ぜさせない。
	if printf '%s' "$candidate" | grep -Eiq \
		'(^|[[:space:]])(```|修正後[：:]|置換後[：:]|説明[：:]|以下の?文|Here is|I have |The replacement)' ; then
		return 1
	fi
	[ "${#candidate}" -le 1600 ] || return 1
	printf '%s' "$candidate" | python3 -c \
		'import re,sys; text=sys.stdin.read().strip(); sys.exit(0 if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text) else 1)'
}

# _radio_repair_mixed_language <talk_body> <corner_name> <agent_list> [metadata_file]
#
# mixed_language は原稿全体を捨てず、検出された文/行だけを現行のAIチェーンで
# 置換する。元の数値・URLを保持できない返答は受け入れず、呼び出し側が必要なら
# 既存の全文再生成へフォールバックする。
_radio_repair_mixed_language() {
	local talk_body="$1" corner_name="${2:-}" agent_list="${3:-}" metadata_file="${4:-}"
	local helper tmp_dir body_file spans_file current_file next_file
	local max_spans max_chars span_count=0 total_chars=0 repair_agents=""
	helper=$(_radio_mixed_language_helper)
	[ -r "$helper" ] || return 2

	# config.sh でも除去するが、環境変数を直接上書きした場合にも fail-closed にする。
	if declare -f _remove_retired_minimax_agents >/dev/null 2>&1; then
		repair_agents=$(_remove_retired_minimax_agents "$agent_list")
	else
		repair_agents="$agent_list"
	fi
	[ -n "$repair_agents" ] || return 2

	max_spans="${RADIO_QUALITY_REPAIR_MAX_SPANS:-3}"
	case "$max_spans" in ''|*[!0-9]*) max_spans=3 ;; esac
	max_chars="${RADIO_QUALITY_REPAIR_MAX_CHARS:-800}"
	case "$max_chars" in ''|*[!0-9]*) max_chars=800 ;; esac

	tmp_dir=$(mktemp -d /tmp/eloop_radio_mixed_repair_XXXXXXXX)
	body_file="$tmp_dir/body.txt"
	spans_file="$tmp_dir/spans.tsv"
	current_file="$tmp_dir/current.txt"
	printf '%s' "$talk_body" >"$body_file"
	_radio_mixed_language_spans "$body_file" "$corner_name" >"$spans_file" 2>/dev/null || {
		rm -rf "$tmp_dir"
		return 2
	}
	[ -s "$spans_file" ] || {
		rm -rf "$tmp_dir"
		return 2
	}

	local start end encoded_segment encoded_before encoded_after segment before after
	local prompt_file replacement_file original_segment_file last_agent_file replacement repair_agent
	local repair_agents_used=""
	local preflight_span_count=0 preflight_total_chars=0
	# Check the complete span set before the first model call. Otherwise an input
	# with four spans could spend three calls and only then discover MAX_SPANS=3.
	while IFS=$'\t' read -r start end encoded_segment encoded_before encoded_after; do
		[ -n "${start:-}" ] && [ -n "${end:-}" ] || continue
		segment=$(_radio_mixed_language_b64_decode "$encoded_segment")
		[ -n "$segment" ] || {
			[ -n "$metadata_file" ] && printf 'status=invalid_span\nspans=%s\n' "$preflight_span_count" >"$metadata_file"
			rm -rf "$tmp_dir"
			return 2
		}
		preflight_span_count=$((preflight_span_count + 1))
		preflight_total_chars=$((preflight_total_chars + ${#segment}))
	done <"$spans_file"
	if [ "$preflight_span_count" -gt "$max_spans" ] || [ "$preflight_total_chars" -gt "$max_chars" ]; then
		[ -n "$metadata_file" ] && printf 'status=too_many_spans\nspans=%s\nchars=%s\n' \
			"$preflight_span_count" "$preflight_total_chars" >"$metadata_file"
		rm -rf "$tmp_dir"
		return 2
	fi
	cp "$body_file" "$current_file"
	local repair_total_budget=60
	if declare -F _ai_radio_mixed_repair_total_budget_sec >/dev/null 2>&1; then
		repair_total_budget=$(_ai_radio_mixed_repair_total_budget_sec)
	fi
	# This dynamically-scoped deadline is shared by every span-level chain below.
	local AI_RADIO_MIXED_REPAIR_TOTAL_DEADLINE_EPOCH=$(( $(date +%s) + repair_total_budget ))
	while IFS=$'\t' read -r start end encoded_segment encoded_before encoded_after; do
		[ -n "${start:-}" ] && [ -n "${end:-}" ] || continue
		segment=$(_radio_mixed_language_b64_decode "$encoded_segment")
		before=$(_radio_mixed_language_b64_decode "$encoded_before")
		after=$(_radio_mixed_language_b64_decode "$encoded_after")

		if [ "$span_count" -ge "$max_spans" ] || [ $((total_chars + ${#segment})) -gt "$max_chars" ]; then
			[ -n "$metadata_file" ] && printf 'status=too_many_spans\nspans=%s\n' "$span_count" >"$metadata_file"
			rm -rf "$tmp_dir"
			return 2
		fi

		prompt_file="$tmp_dir/prompt_${span_count}.txt"
		cat >"$prompt_file" <<REPAIR_PROMPT
あなたは日本語ラジオ原稿の局所修正担当です。
本文全体を再生成せず、【修正対象】の文だけを自然な日本語に置き換えてください。

厳守すること:
- 出力は置き換え後の文だけ。説明、見出し、引用符、コードフェンスは付けない。
- 元の事実、固有名詞、数値、日時、URLを変更・追加しない。
- 英文や簡体字中国語は、意味を保った自然な日本語（必要ならカタカナ）に直す。
- 前後の文脈とつながる語尾・時制を保つ。

【前の文脈】
${before}

【修正対象】
${segment}

【後の文脈】
${after}
REPAIR_PROMPT

		last_agent_file="$tmp_dir/last_agent_${span_count}.txt"
		replacement=$(_docich_radio_generate_with_ai_fallback \
			"RADIO:${corner_name}:mixed_repair" \
			"$prompt_file" \
			"$repair_agents" \
			"" \
			"_radio_is_valid_mixed_language_repair_candidate" \
			"$last_agent_file" \
			"") || replacement=""
		replacement=$(printf '%s' "$replacement" | _ai_guard_model_output)
		if ! _radio_is_valid_mixed_language_repair_candidate "$replacement"; then
			[ -n "$metadata_file" ] && printf 'status=invalid_replacement\nspans=%s\n' "$span_count" >"$metadata_file"
			rm -rf "$tmp_dir"
			return 1
		fi

		replacement_file="$tmp_dir/replacement_${span_count}.txt"
		original_segment_file="$tmp_dir/original_${span_count}.txt"
		printf '%s' "$replacement" >"$replacement_file"
		printf '%s' "$segment" >"$original_segment_file"
		if ! python3 "$helper" validate \
			--original-file "$original_segment_file" \
			--replacement-file "$replacement_file" 2>/dev/null; then
			[ -n "$metadata_file" ] && printf 'status=changed_protected_token\nspans=%s\n' "$span_count" >"$metadata_file"
			rm -rf "$tmp_dir"
			return 1
		fi

		next_file="$tmp_dir/next_${span_count}.txt"
		if ! python3 "$helper" replace \
			--text-file "$current_file" \
			--start "$start" \
			--end "$end" \
			--replacement-file "$replacement_file" \
			--output-file "$next_file" 2>/dev/null; then
			[ -n "$metadata_file" ] && printf 'status=replace_failed\nspans=%s\n' "$span_count" >"$metadata_file"
			rm -rf "$tmp_dir"
			return 1
		fi
		mv "$next_file" "$current_file"
		repair_agent=$(cat "$last_agent_file" 2>/dev/null || true)
		[ -n "$repair_agent" ] && repair_agents_used="${repair_agents_used:+${repair_agents_used},}${repair_agent}"
		span_count=$((span_count + 1))
		total_chars=$((total_chars + ${#segment}))
	done <"$spans_file"

	[ "$span_count" -gt 0 ] || {
		[ -n "$metadata_file" ] && printf 'status=no_spans\nspans=0\n' >"$metadata_file"
		rm -rf "$tmp_dir"
		return 2
	}
	if [ -n "$metadata_file" ]; then
		printf 'status=ok\nspans=%s\nchars=%s\nagents=%s\n' \
			"$span_count" "$total_chars" "${repair_agents_used:-unknown}" >"$metadata_file"
	fi
	cat "$current_file"
	rm -rf "$tmp_dir"
}

# ai_generate_list の候補判定。非空でも、実際の読み上げ本文へ変換した結果が
# 短い・メタ出力・プロバイダエラーなら失敗として次モデルへ進める。
_radio_is_valid_generation_candidate() {
	local raw="$1" guarded parse_dir body body_sanitized body_dedup parse_rc=0
	# 終了コードは direct_generate_cli の bounded detail へ対応する。
	# 出力本文ではなく固定分類だけを残す。
	[ -n "$raw" ] || return 10
	guarded=$(printf '%s' "$raw" | _ai_guard_model_output)
	[ -n "$guarded" ] || return 20
	_contains_provider_error_text "$guarded" && return 21

	parse_dir=$(mktemp -d /tmp/eloop_radio_candidate_XXXXXXXX)
	printf '%s' "$guarded" | _radio_parse_output_to_files \
		"$parse_dir/body.txt" "$parse_dir/summary.txt" "$parse_dir/selected_news.txt" || parse_rc=$?
	if [ "$parse_rc" -ne 0 ]; then
		rm -rf "$parse_dir"
		# The parser uses 25/26 for two fixed structural boundaries.  Preserve
		# exactly those classes so Direct telemetry can explain the recurrence;
		# every other parser failure remains the legacy generic parse bucket.
		case "$parse_rc" in
		25|26) return "$parse_rc" ;;
		*) return 22 ;;
		esac
	fi
	body=$(cat "$parse_dir/body.txt" 2>/dev/null)
	rm -rf "$parse_dir"
	_contains_provider_error_text "$body" && return 23

	body_sanitized=$(printf '%s' "$body" | _sanitize_onair_text)
	body_dedup=$(printf '%s' "$body_sanitized" | _radio_dedup_text)
	if [ ${#body_dedup} -lt 100 ] && [ ${#body_sanitized} -ge 100 ]; then
		body="$body_sanitized"
	else
		body="$body_dedup"
	fi
	_is_valid_radio_talk "$body" || return 24
	return 0
}

_radio_dedup_text() {
	python3 -c "
import sys
text = sys.stdin.read()
lines = text.split('\n')
seen_repeat = 0
cut_at = len(lines)
for i in range(1, len(lines)):
    if lines[i].strip() and lines[i] == lines[i-1]:
        seen_repeat += 1
        if seen_repeat >= 3:
            cut_at = i - 2
            break
    else:
        seen_repeat = 0
from collections import Counter
chunk_size = 20
chunks = [text[i:i+chunk_size] for i in range(0, len(text)-chunk_size)]
freq = Counter(chunks)
repeat_phrase = None
for phrase, count in freq.most_common(1):
    if count >= 5 and len(phrase.strip()) > 5:
        repeat_phrase = phrase
        break
result = '\n'.join(lines[:cut_at])
if repeat_phrase:
    idx = 0
    for _ in range(3):
        idx = result.find(repeat_phrase, idx)
        if idx == -1:
            break
        idx += len(repeat_phrase)
    if idx > 0:
        result = result[:idx]
if len(result) > 10000:
    result = result[:10000]
print(result, end='')
	"
}

_sanitize_onair_text() {
	python3 -c "$(
		cat <<'PY'
import re
import sys

text = sys.stdin.read()
# LLM出力等に混入するリテラルの \n / \r / \t エスケープ表記を実改行・空白へ戻す。
# 二重エスケープ（\\n 等）も一段ずつ畳み込む。
_prev = None
while _prev != text:
    _prev = text
    for _lit, _real in (
        ("\\\\r\\\\n", "\n"), ("\\\\n", "\n"), ("\\\\r", "\n"), ("\\\\t", " "),
        ("\\r\\n", "\n"), ("\\n", "\n"), ("\\r", "\n"), ("\\t", " "),
    ):
        text = text.replace(_lit, _real)
drop_line_patterns = [
    r'^\s*https?://\S*\s*$',
    r'failed to authenticat(?:e|ed)',
    r'api error[: ]',
    r'authentication_error',
    r'invalid bearer token',
    r'request_id',
    r'\binvalid error token\b',
    r'\binvalid token\b',
    r'\bunexpected token\b',
    r'\bsyntaxerror\b',
    r'\breferenceerror\b',
    r'\btypeerror\b',
    r'could not find oldstring',
    r'no changes to apply',
    r'the user rejected permission',
    r'permission to use this specific tool call',
    r'^\s*[✗✕×].*\b(read|glob|grep|ls|edit|write|multiedit)\b.*\bfailed\b.*$',
    r'^\s*[✗✕×]\s*(webfetch|websearch)\s+failed\b.*$',
    r'^\s*[✱→►▸]\s*(read|glob|grep|ls|edit|write|multiedit)\b.*$',
    r'^\s*[✱→►▸]\s*(WebFetch|WebSearch)\b.*$',
    r'^\s*%?\s*(WebFetch|WebSearch)\b.*$',
    r'.*(WebFetch|WebSearch).*$',
    r'^\s*(read|glob|grep|ls|edit|write|multiedit)\b.*$',
    r'^\s*(error|warning)\s*:.*$',
    r'file not found:',
    r'no such file or directory',
    r'permission denied',
    r'invalid arguments',
    r'^\s*\{.*\"type\"\s*:\s*\"error\".*\}\s*$',
    r'現在.*(問題|不具合|障害).*(読み上げ|放送|案内).*(できません|できない)',
    r'現在.*(読み上げ|放送|案内).*(できません|できない)',
    r'検索(が|は)?できません',
    r'調査(が|は)?できません',
    r'情報(が|は)?取得できません',
    r'うまく読み上げできません',
    r'読み上げられません',
    r'^\s*⚙\s*\w',
    r'^\s*\{\s*"query"\s*:',
    r'^\s*\{.*"(notes|lyric|frame_length|f0)\s*".*\}\s*$',
]
patterns = [
    (r'^\s*%?\s*(?:WebFetch|WebSearch)\b\s*', ''),
    # 本文が取れなかったことを告げるメタ文は読み上げから除去する（内容は事前調査で再構成させる）。
    (r'[^。\n]*?(?:本文|全文|記事(?:の)?本文)(?:が|を|は)?\s*(?:確認|取得|入手)(?:でき(?:ない|ません|ず|ていな)|不可)[^。\n]*。', ''),
    (r'[（(][^）)]*(?:本文|全文)[^）)]*(?:確認|取得)[^）)]*[）)]', ''),
    (r'誰も(聞いて|見て)い(?:ない|ません)', 'みなさんに届くように'),
    (r'聞き手(?:が|は)?い(?:ない|ません)', '聞き手に届くように'),
    (r'リスナー(?:が|は)?い(?:ない|ません)', 'リスナーに届くように'),
    (r'視聴者(?:が|は)?い(?:ない|ません)', '視聴者に届くように'),
    (r'誰に向けてやってるのか', 'みなさんに向けて'),
    (r'過疎(?:配信|放送)?', 'この配信'),
    (r'無人(?:配信|放送)', '配信'),
    (r'誰もいない', 'みなさんがいる'),
    (r'マージ', '併合'),
    (r'合体', '併合'),
    (r'https?://\S+', ''),
]
def _is_chinese_line(s):
    """ひらがな/カタカナが無くCJK漢字が多い行は中国語と判定"""
    cjk = len(re.findall(r'[\u4e00-\u9fff]', s))
    kana = len(re.findall(r'[\u3040-\u30ff]', s))
    if cjk >= 4 and kana == 0:
        return True
    if cjk >= 8 and kana <= 1:
        return True
    return False

filtered_lines = []
for raw_line in text.splitlines():
    line = raw_line.strip()
    if line:
        low = line.lower()
        if any(re.search(pat, low, flags=re.IGNORECASE) for pat in drop_line_patterns):
            continue
        if _is_chinese_line(line):
            continue
    filtered_lines.append(raw_line)
out = "\n".join(filtered_lines)
for pat, repl in patterns:
    out = re.sub(pat, repl, out, flags=re.IGNORECASE)
out = re.sub(r'[#＃]', '', out)
# ラジオはゲームをプレイしながら流しているため、ゲームの手を止める前提の
# 言い回し（「ゲームの手を止めて聞いてください」等）は文ごと落とす。
out = re.sub(
    r'(?:^|(?<=[。！？\n]))[^。！？\n]*'
    r'(?:'
    r'(?:ゲーム|プレイ|操作|対戦)(?:の)?(?:手|進行)を(?:止め|とめ|休め)(?:て|た|る|ます|ました|、)'
    r'|(?:ゲーム|プレイ)(?:を|は)(?:一旦|いったん|少し|ちょっと|今)?(?:止め|とめ|中断し|離れ|一時停止し|停止し|ポーズし)(?:て|た|る|ます|ました)'
    r'|手を(?:止め|とめ|休め)(?:て|た)(?:聞いて|聞い|お聞き|ご覧|ください)'
    r')'
    r'[^。！？\n]*[。！？]?',
    '', out,
)
out = re.sub(r'[ \t\u3000]+(?=[。！？])', '', out)
# 句点区切りの文レベルで中国語除去（行内に中国語文が混ざるケース）
def _remove_chinese_sentences(t):
    parts = re.split(r'(。)', t)
    result = []
    for i in range(0, len(parts) - 1, 2):
        sent = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ''
        if _is_chinese_line(sent):
            continue
        result.append(sent + sep)
    if len(parts) % 2 == 1 and parts[-1].strip():
        if not _is_chinese_line(parts[-1]):
            result.append(parts[-1])
    return ''.join(result)
out = _remove_chinese_sentences(out)
out = re.sub(r'\n{3,}', '\n\n', out).strip()
sys.stdout.write(out)
PY
	)"
}

_normalize_radio_tone() {
	# 定型の「注目」導入句を1トークにつき許す回数 (0で全削除)。不正値は既定の1へ。
	local framing_lead_max="${RADIO_FRAMING_LEAD_MAX:-1}"
	case "$framing_lead_max" in
	'' | *[!0-9]*) framing_lead_max=1 ;;
	esac
	python3 -c "
import re
import sys

text = sys.stdin.read()
out = text

rules = [
    (r'でございまして', 'です'),
    (r'でございました', 'でした'),
    (r'でございます', 'です'),
    (r'ております', 'ています'),
    (r'なんですよね(?=\s|$|[。！？、])', 'なんです'),
    (r'なんですよ(?=\\s|$|[。！？、])', 'なんです'),
    (r'ですよね(?=\\s|$|[。！？、])', 'です'),
    (r'ですよ(?=\\s|$|[。！？、])', 'です'),
    (r'ますよね(?=\\s|$|[。！？、])', 'ます'),
    (r'ますね(?=\\s|$|[。！？、])', 'ます'),
    (r'ですね(?=\\s|$|[。！？、])', 'です'),
    (r'ですけどね(?=\\s|$|[。！？、])', 'ですけど'),
    (r'ますけどね(?=\\s|$|[。！？、])', 'ますけど'),
    (r'なんですけどね(?=\\s|$|[。！？、])', 'なんですけど'),
    (r'でしょうね(?=\\s|$|[。！？、])', 'でしょう'),
]
for pat, repl in rules:
    out = re.sub(pat, repl, out)

# 定型の「注目」導入句を1トークにつき RADIO_FRAMING_LEAD_MAX 回までに抑える。
# 「ここで注目なのは、〜」が連発され、しかも大した内容でないことが多いため、
# 上限を超えた分は句だけを外して本文を残す (例: 「ここで注目なのは、Aです」→「Aです」)。
# 明示的に禁止している「ここで面白いのは」は文頭から全て外す (個人の価値判断の押し付け回避)。
out = re.sub(
    r'(?:^|(?<=[。！？\\n、]))[ \\t\\u3000]*ここで面白いのは[、,：:\\s]*',
    '', out,
)

lead_max = ${framing_lead_max}
if lead_max >= 0:
    lead_re = re.compile(
        r'(?:^|(?<=[。！？\\n、]))[ \\t\\u3000]*'
        r'(ここで注目なのは|ここで注目すべきは|ここで注目したいのは|'
        r'注目すべきなのは|注目したいのは|ポイントになるのは|'
        r'見ておきたいのは|ここで重要なのは|ここで見ておきたいのは)'
        r'[、,：:\\s]*'
    )
    lead_matches = list(lead_re.finditer(out))
    if len(lead_matches) > lead_max:
        for _lm in reversed(lead_matches[lead_max:]):
            out = out[:_lm.start()] + out[_lm.end():]
sys.stdout.write(out)
		"
}

_ensure_corner_announce() {
	local text="$1" corner_name="$2"
	local announce=""
	case "$corner_name" in
	soviet) announce="ソ連共産主義ネタコーナーです。" ;;
	news) announce="本日のニュースです。" ;;
	weather) announce="ソ連天気予報コーナーです。" ;;
	fortune) announce="今日のソ連占いコーナーです。" ;;
	market) announce="本日の株価・経済動向コーナーです。" ;;
	dinner) announce="今日の夕飯の献立を考えようコーナーです。" ;;
	deals) announce="お得情報コーナーです。" ;;
	survival) announce="明日を生き延びるサバイバル知識コーナーです。" ;;
	jiji) announce="時事ニュースです。" ;;
	rollback) announce="粛清ラジオです。" ;;
	rakugo) announce="創作落語コーナーです。" ;;
	finance) announce="金融の仕組みコーナーです。" ;;
	music_knowledge) announce="音楽知識コーナーです。" ;;
	ai_knowledge) announce="AI知識・最新AIツール紹介コーナーです。" ;;
	*) announce="" ;;
	esac
	[ -z "$announce" ] && {
		printf '%s' "$text"
		return 0
	}
	# jiji は LLM が旧来の「時事ニュース速報」と名乗っても、先頭5行では
	# 「時事ニュース」へ正規化してから重複判定する（発話に速報を残さない）。
	if [ "$corner_name" = "jiji" ]; then
		text=$(printf '%s\n' "$text" | awk 'NR <= 5 { gsub(/時事ニュース速報/, "時事ニュース") } { print }')
	fi
	# 既に名乗っていたら二重挿入しない。LLM は「時事ニュースのお時間です」の
	# ように語尾を変えて名乗るので、末尾の「です。」を除いたコーナー名で照合する。
	# jiji だけは「時事ニュースコーナーです」を名乗り済み扱いしないよう、
	# 許可する言い回し（です／のお時間です）へ絞って判定する。
	if [ "$corner_name" = "jiji" ]; then
		if printf '%s\n' "$text" | head -n 5 | grep -Eq '時事ニュース(です|のお時間です)'; then
			printf '%s' "$text"
			return 0
		fi
	elif printf '%s\n' "$text" | head -n 5 | grep -qF -- "${announce%です。}"; then
		printf '%s' "$text"
		return 0
	fi
	# 挨拶行（1行目）の後に挿入
	local first_line rest
	first_line=$(printf '%s\n' "$text" | head -n 1)
	rest=$(printf '%s\n' "$text" | tail -n +2)
	printf '%s\n%s\n%s' "$first_line" "$announce" "$rest"
}

_ensure_radio_intro() {
	local text="$1" corner_name="${2:-}"
	[ -z "$text" ] && return 1

	_radio_time_context
	local greet
	if [ "$_rc_hour" -ge 5 ] && [ "$_rc_hour" -lt 11 ]; then
		greet="おはようございます"
	elif [ "$_rc_hour" -ge 17 ] || [ "$_rc_hour" -lt 2 ]; then
		greet="こんばんは"
	else
		greet="こんにちは"
	fi

	local head
	head=$(printf '%s\n' "$text" | head -n 3)
	if printf '%s\n' "$head" | grep -Eq '現在時刻|[0-2][0-9]:[0-5][0-9]|おはよう|こんにちは|こんばんは'; then
		printf '%s' "$text"
		return 0
	fi

	local intro_line
	intro_line="${greet}、現在時刻は${_rc_time_spoken}です。"

	printf '%s\n%s' "$intro_line" "$text"
}

_radio_build_overlay_detail() {
	# topic / selected_news / provider を 1 行サマリに圧縮 (空欄は省略)
	local _t="$1" _n="$2" _p="$3" parts=""
	if [ -n "$_t" ]; then
		[ "${#_t}" -gt 60 ] && _t="${_t:0:60}…"
		parts="テーマ:${_t}"
	fi
	if [ -n "$_n" ]; then
		# 配信画面には見出し末尾の媒体名を出さない。
		_n=$(python3 "${_RADIO_ENGINE_DOCICH_ROOT}/scripts/radio/news_material.py" headline --headline "$_n" 2>/dev/null || printf '%s' "$_n")
		[ "${#_n}" -gt 70 ] && _n="${_n:0:70}…"
		parts="${parts:+${parts} / }見出し:${_n}"
	fi
	[ -n "$_p" ] && parts="${parts:+${parts} / }model:${_p}"
	printf '%s' "$parts"
}


_radio_native_consumer_enabled_for() {
	local corner_name="$1" topic="$2"
	[ "${DOCICH_RADIO_NATIVE_CONSUMER_ENABLED:-0}" = "1" ] || return 1
	[ -n "$topic" ] || return 1
	local allowed="${DOCICH_RADIO_NATIVE_CORNERS:-}"
	[ -n "$allowed" ] || return 1
	allowed="${allowed//[[:space:]]/}"
	case ",$allowed," in
	*",$corner_name,"*) return 0 ;;
	esac
	return 1
}

_radio_native_generate_script() {
	local topic="$1" body_file="$2" summary_file="$3" agent_file="${4:-}"
	local root="${DOCICH_RADIO_NATIVE_ROOT:-}"
	local agents="${DOCICH_RADIO_NATIVE_AGENTS:-}"
	local request_file result_file bridge_rc parse_meta parse_rc

	case "$root" in
	/*) ;;
	*)
		printf '%s' "invalid_root"
		return 2
		;;
	esac
	[ -f "$root/src/docich/radio/consumer.py" ] || {
		printf '%s' "missing_bridge"
		return 2
	}
	[ -n "$agents" ] || {
		printf '%s' "missing_agents"
		return 2
	}

	request_file=$(mktemp /tmp/eloop_radio_native_request_XXXXXXXX)
	result_file=$(mktemp /tmp/eloop_radio_native_result_XXXXXXXX)
	if ! printf '%s\0%s\0' "$topic" "$agents" | python3 -c '
import json, sys
parts = sys.stdin.buffer.read().split(b"\0")
if len(parts) < 3:
    raise SystemExit(2)
topic = parts[0].decode("utf-8")
agents = parts[1].decode("utf-8")
json.dump({"topic": topic, "queries": [topic], "agents": agents}, sys.stdout, ensure_ascii=False)
' >"$request_file"; then
		rm -f "$request_file" "$result_file"
		printf '%s' "request_encode_failed"
		return 1
	fi

	local process_timeout="${DOCICH_RADIO_NATIVE_PROCESS_TIMEOUT_SEC:-50}"
	case "$process_timeout" in
	'' | *[!0-9]*)
		rm -f "$request_file" "$result_file"
		printf '%s' "invalid_process_timeout"
		return 2
		;;
	esac
	if [ "$process_timeout" -lt 1 ] || [ "$process_timeout" -gt 60 ]; then
		rm -f "$request_file" "$result_file"
		printf '%s' "invalid_process_timeout"
		return 2
	fi
	if ! command -v timeout >/dev/null 2>&1; then
		rm -f "$request_file" "$result_file"
		printf '%s' "missing_timeout"
		return 2
	fi

	PYTHONPATH="$root/src" timeout --signal=TERM --kill-after=2 "${process_timeout}s" \
		python3 -P -m docich.radio.consumer <"$request_file" >"$result_file"
	bridge_rc=$?
	if [ "$bridge_rc" -eq 124 ] || [ "$bridge_rc" -eq 137 ]; then
		rm -f "$request_file" "$result_file"
		printf '%s' "process_timeout"
		return 1
	fi
	if [ "$bridge_rc" -ne 0 ]; then
		rm -f "$request_file" "$result_file"
		printf '%s' "bridge_failed"
		return 1
	fi

	parse_meta=$(python3 - "$result_file" "$body_file" "$summary_file" "$agent_file" <<'PY'
import json
import re
import sys
from pathlib import Path

try:
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
except (OSError, UnicodeError, json.JSONDecodeError):
    print("invalid_response")
    raise SystemExit(1)

status = data.get("status")
scope = data.get("scope")
if not isinstance(status, str) or not re.fullmatch(r"[a-z_]{1,40}", status):
    print("invalid_status")
    raise SystemExit(1)
if not isinstance(scope, str) or not re.fullmatch(r"[a-z_]{1,40}", scope):
    print("invalid_scope")
    raise SystemExit(1)
print(f"{status}:{scope}")
if status not in {"ok", "partial"}:
    raise SystemExit(1)

body = data.get("body")
summary = data.get("summary")
if not isinstance(body, str) or not body or not isinstance(summary, str) or not summary:
    raise SystemExit(1)
Path(sys.argv[2]).write_text(body, encoding="utf-8")
Path(sys.argv[3]).write_text(summary, encoding="utf-8")
agent = data.get("agent")
if isinstance(agent, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", agent) and len(sys.argv) > 4 and sys.argv[4]:
    Path(sys.argv[4]).write_text(agent, encoding="utf-8")
PY
	)
	parse_rc=$?
	rm -f "$request_file" "$result_file"

	if [ "$bridge_rc" -ne 0 ] || [ "$parse_rc" -ne 0 ]; then
		printf '%s' "${parse_meta:-bridge_failed}"
		return 1
	fi
	printf '%s' "$parse_meta"
}

_radio_generate_and_play() {
	local prompt_file="$1" game_num="$2" score="$3" corner_name="$4"
	shift 4
	local no_preempt=true
	local selected_news=""
	local topic=""
	while [ $# -gt 0 ]; do
		case "$1" in
		--no-preempt) no_preempt=true ;;
		--selected-news)
			shift
			selected_news="$1"
			;;
		--topic)
			shift
			topic="$1"
			;;
		esac
		shift
	done

	# 同一 game_num + corner の二重生成/二重再生を防止
	# 改善ジョブとの同時実行制御用に、このコーナーの生成開始時刻を記録する。
	# 改善開始より前に生成を始めたコーナーはキャンセルせず完走させる
	# (_ai_radio_improve_gate が RADIO_GEN_STARTED_AT を参照)。
	export RADIO_GEN_STARTED_AT
	RADIO_GEN_STARTED_AT="$(date +%s)"
	local marker_game_num=""
	case "$game_num" in
	'' | *[!0-9]* | 0) marker_game_num="" ;;
	*) marker_game_num="$game_num" ;;
	esac

	local done_marker=""
	if [ -n "$marker_game_num" ]; then
		done_marker="$TMP_MARKERS_DIR/.radio_done_${marker_game_num}_${corner_name}"
		if [ -f "$done_marker" ]; then
			log "[RADIO:${corner_name}] duplicate skip: already done for game=${marker_game_num}"
			_write_radio_corner_status "duplicate_done" "$corner_name" "$game_num" "$score" "$topic" "already_done" "$selected_news"
			return 0
		fi
	fi

	local inflight_dir=""
	if [ -n "$marker_game_num" ]; then
		inflight_dir="$TMP_MARKERS_DIR/.radio_inflight_${marker_game_num}_${corner_name}"
	else
		inflight_dir="$TMP_MARKERS_DIR/.radio_inflight_nogame_${corner_name}"
	fi
	if ! mkdir "$inflight_dir" 2>/dev/null; then
		if [ -n "$marker_game_num" ]; then
			log "[RADIO:${corner_name}] duplicate skip: in-flight for game=${marker_game_num}"
		else
			log "[RADIO:${corner_name}] duplicate skip: in-flight without game_num"
		fi
		_write_radio_corner_status "duplicate_inflight" "$corner_name" "$game_num" "$score" "$topic" "already_inflight" "$selected_news"
		return 0
	fi

	# ピーク時間帯回避 (issue #14): deepseek (ラジオ生成の既定) はピーク帯
	# (UTC 01:00-04:00, 06:00-10:00 = JST 10-13時, 15-19時) で入出力とも2倍課金のため、
	# ピーク中は新規AI生成を止め、既に積まれた deferred ラジオを消化する。
	# RADIO_PEAK_HOUR_DEFER_ENABLED=0 で即無効化。
	if _radio_peak_hour_should_defer; then
		_radio_set_state "peak_hour_deferred" "$corner_name" "$(_radio_build_overlay_detail "$topic" "$selected_news" "")"
		_write_radio_corner_status "peak_hour_deferred" "$corner_name" "$game_num" "$score" "$topic" "peak_hour" "$selected_news"
		log "[RADIO:${corner_name}] ピーク時間帯のため新規生成を defer し、deferred キューを消化します"
		rmdir "$inflight_dir" 2>/dev/null || true
		_play_deferred_radio_queue_once 2>/dev/null || true
		return 0
	fi

	# 1回のラジオ生成に固定IDを付け、AI queue/model event と deferred queue/再生を
	# structured telemetry で相関できるようにする。local の dynamic scope なので、
	# この生成関数から呼ばれる shell 関数だけへ適用され、呼び出し後へ漏れない。
	local RADIO_GENERATION_ID
	RADIO_GENERATION_ID="rg$(date +%s)-${BASHPID:-$$}-${RANDOM}"
	if declare -F _radio_record_item_event >/dev/null 2>&1; then
		_radio_record_item_event "radio_generation_started" "" "$RADIO_GENERATION_ID"
	fi

	_radio_set_state "generating" "$corner_name" "$(_radio_build_overlay_detail "$topic" "$selected_news" "")"
	_write_radio_corner_status "generating" "$corner_name" "$game_num" "$score" "$topic" "" "$selected_news"
	log "[RADIO:${corner_name}] 生成キュー投入..."
	local talk="" prompt_snapshot debug_dump="" provider_used=""
	local host_mode_generated=""
	local radio_primary_agent="" radio_second_agent="" radio_third_agent=""
	local radio_prepass_agent="" radio_prepass_agents="" radio_agents_list=""
	local radio_repair_agents=""
	# claude は不使用方針（codex ハーネス統一）のためフォールバック無効。
	local radio_allow_claude_fallback=false
	host_mode_generated=$(_broadcast_host_mode 2>/dev/null || printf '%s' "main")
	if [ "$host_mode_generated" = "soren91" ]; then
		radio_primary_agent="${RADIO_SOREN91_AGENT:-amd:DeepSeek-V4.1-Flash}"
		radio_second_agent="${RADIO_SOREN91_FALLBACK:-amd:DeepSeek-V4.1-Flash}"
		radio_third_agent=""
		radio_allow_claude_fallback=false
	else
		radio_prepass_agent="${RADIO_MAIN_PREPASS_AGENT:-amd:DeepSeek-V4.1-Flash}"
		radio_prepass_agents="${RADIO_PREPASS_AGENTS:-opencode-go:beam-contributor,codex:openrouter/free,opencode-go:deepseek-v4-flash,amd:DeepSeek-V4.1-Flash}"
		radio_agents_list="${RADIO_AGENTS:-opencode-go:deepseek-v4-flash,amd:DeepSeek-V4.1-Flash}"
		# 後方互換 (soren91モード向け)
		radio_primary_agent="${RADIO_MAIN_AGENT:-amd:DeepSeek-V4.1-Flash}"
		radio_second_agent="${RADIO_MAIN_FALLBACK:-amd:DeepSeek-V4.1-Flash}"
	fi
	if [ -n "${RADIO_QUALITY_REPAIR_AGENTS:-}" ]; then
		radio_repair_agents="$RADIO_QUALITY_REPAIR_AGENTS"
	elif [ "$host_mode_generated" = "soren91" ]; then
		radio_repair_agents="$radio_primary_agent"
		if [ -n "$radio_second_agent" ] && [ "$radio_second_agent" != "$radio_primary_agent" ]; then
			radio_repair_agents="${radio_repair_agents},${radio_second_agent}"
		fi
	else
		radio_repair_agents="$radio_agents_list"
	fi
	if _radio_native_consumer_enabled_for "$corner_name" "$topic"; then
		local _native_body_file _native_summary_file _native_agent_file _native_meta _native_body _native_summary _native_agent
		local _native_talk_file _native_deferred_file _native_history_line
		_native_body_file=$(mktemp /tmp/eloop_radio_native_body_XXXXXXXX)
		_native_summary_file=$(mktemp /tmp/eloop_radio_native_summary_XXXXXXXX)
		_native_agent_file=$(mktemp /tmp/eloop_radio_native_agent_XXXXXXXX)
		if ! _native_meta=$(_radio_native_generate_script "$topic" "$_native_body_file" "$_native_summary_file" "$_native_agent_file"); then
			log "[RADIO:${corner_name}] docich native hold/failure (${_native_meta:-bridge_failed})"
			_write_radio_corner_status "native_generation_failed" "$corner_name" "$game_num" "$score" "$topic" "${_native_meta:-bridge_failed}" "$selected_news"
			_radio_clear_state "$corner_name" "native_generation_failed"
			rm -f "$_native_body_file" "$_native_summary_file" "$_native_agent_file" "$prompt_file" 2>/dev/null || true
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi

		_native_body=$(cat "$_native_body_file" 2>/dev/null)
		_native_summary=$(cat "$_native_summary_file" 2>/dev/null)
		_native_agent=$(cat "$_native_agent_file" 2>/dev/null)
		rm -f "$_native_body_file" "$_native_summary_file" "$_native_agent_file" "$prompt_file" 2>/dev/null || true
		[ -n "$_native_agent" ] || _native_agent="docich-native"
		_native_body=$(_ensure_corner_announce "$_native_body" "$corner_name")
		_native_body=$(printf '%s' "$_native_body" | _normalize_radio_tone)
		local _native_quality
		_native_quality=$(_radio_quality_check "$_native_body" "$corner_name" "")
		if [ "$_native_quality" != "OK" ]; then
			log "[RADIO:${corner_name}] docich native quality failed (${_native_quality})"
			_write_radio_corner_status "native_quality_failed" "$corner_name" "$game_num" "$score" "$topic" "$_native_quality" "$selected_news"
			_radio_clear_state "$corner_name" "native_quality_failed"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi
		if ! _is_valid_radio_talk "$_native_body"; then
			log "[RADIO:${corner_name}] docich native body invalid after presentation normalization"
			_write_radio_corner_status "native_body_invalid" "$corner_name" "$game_num" "$score" "$topic" "native_body_invalid" "$selected_news"
			_radio_clear_state "$corner_name" "native_body_invalid"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi

		_native_talk_file=$(mktemp /tmp/eloop_radio_talk_XXXXXXXX)
		printf '%s\n' "$_native_body" >"$_native_talk_file"
		_radio_store_generation_meta "$_native_talk_file" "$corner_name" "$host_mode_generated" "$_native_agent" "$game_num" "$score" "1" "$topic" "$selected_news" "$_native_agent" "" ""
		_native_history_line="[$(date '+%H:%M')] Game#${game_num} ${score}pts [${corner_name}]: ${_native_summary}"
		_native_deferred_file=$(_enqueue_deferred_radio_talk "$_native_talk_file" "$game_num" "$corner_name" "$host_mode_generated" "$_native_history_line" || true)
		if [ -n "$_native_deferred_file" ]; then
			if [ "$corner_name" = "news" ] && [ -n "$selected_news" ]; then
				printf '%s\n' "$selected_news" >"${_native_deferred_file%.txt}.news_title"
				local _native_cc_text=""
				_native_cc_text=$(_build_cc_attribution_text "$selected_news")
				[ -n "$_native_cc_text" ] && printf '%s' "$_native_cc_text" >"${_native_deferred_file%.txt}.cc_text"
			fi
			_radio_mark_done "$done_marker"
			_radio_set_state "queued" "$corner_name" "$(_radio_build_overlay_detail "$topic" "$selected_news" "$_native_agent")"
			_write_radio_corner_status "queued" "$corner_name" "$game_num" "$score" "$topic" "deferred" "$selected_news" "{\"deferred_file\": \"$(basename "$_native_deferred_file")\", \"generator\": \"docich-native\"}"
			log "[RADIO:${corner_name}] docich native -> deferred queue: $(basename "$_native_deferred_file")"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 0
		fi

		log "[RADIO:${corner_name}] docich native deferred enqueue failed"
		_write_radio_corner_status "deferred_enqueue_failed" "$corner_name" "$game_num" "$score" "$topic" "docich_native_deferred_enqueue_failed" "$selected_news"
		_radio_clear_state "$corner_name" "deferred_enqueue_failed"
		_radio_clear_generation_meta "$_native_talk_file" 2>/dev/null || true
		rm -f "$_native_talk_file" 2>/dev/null || true
		rmdir "$inflight_dir" 2>/dev/null || true
		return 1
	fi

	# The main host also speaks over other games. Discard legacy Soren score
	# context before prepass, generation and repair snapshots are constructed.
	local active_game_context
	if ! active_game_context=$(python3 "$_RADIO_ENGINE_DOCICH_ROOT/lib/radio_game_context.py" \
		"$prompt_file" "${SOREN_ACTIVE_GAME_CONTEXT_FILE:-/home/ubuntu/docich/run-soren-live/game_switch.json}"); then
		log "[RADIO:${corner_name}] active game context failed; generation skipped"
		rmdir "$inflight_dir" 2>/dev/null || true
		return 1
	fi
	log "[RADIO:${corner_name}] active game context=${active_game_context}"
	prompt_snapshot=$(cat "$prompt_file" 2>/dev/null)

	# --- attempt loop: 生成+パース+ノーマライズ を品質チェックのリライト分だけ繰り返す ---
	# プロンプトファイルはループ内で削除。リライト用に保存コピーを保持する。
	local _saved_prompt _current_prompt_file _radio_attempt _radio_max_attempts
	local _quality_ok _quality_fail_reason
	_saved_prompt=$(mktemp /tmp/eloop_radio_saved_XXXXXXXX)
	cp "$prompt_file" "$_saved_prompt" 2>/dev/null || true
	_current_prompt_file="$prompt_file"
	_radio_max_attempts=$((${RADIO_MAX_RETRIES:-1} + 1))
	_quality_ok=false
	_quality_fail_reason=""
	local talk_body="" talk_summary=""

	# docich#3712 (i)-A の汎用化: 外部ゲーム（エミュレータ/端末）コーナー(active)
	# 中は任意の prepass を skip し、既存の「prepass empty/failed -> direct main」
	# 経路へ直行させる。既定 ON。判定は docich の game_switch state のみで、
	# ゲーム名は持たない。再生・TTS・capture 経路には触れない（フォールバックは
	# 既存経路のみ）。
	if [ -n "$radio_prepass_agent" ] && _radio_prepass_should_bypass_for_corner; then
		log "[RADIO:${corner_name}] prepass bypass active (external game corner) -> direct ${radio_primary_agent}"
	elif [ -n "$radio_prepass_agent" ]; then
		local _prepass_prompt_file _prepass_output _prepass_enhanced_prompt _prepass_last_file _prepass_provider
		_prepass_prompt_file=$(mktemp /tmp/eloop_radio_prepass_prompt_XXXXXXXX)
		cat >"$_prepass_prompt_file" <<PREPASS
以下はラジオ本文生成用の元プロンプトです。
あなたの役割は、本文を書くことではなく、WebFetchを必要に応じて使って、次の本文生成者が使うための事前調査メモだけを作ることです。

ルール:
- 読み上げ本文は書かない
- 放送で使える事実、日付、固有名詞、数値、背景だけを日本語の箇条書きにする
- 記事本文や一次情報を直接取得できなかった場合は、見出し・日時・分かっている断片からWeb検索を重ね、複数ソースの報道や公式発表から内容を再構成してまとめる。本文が無いことを理由に調査を止めない
- WebFetchが失敗した場合、その失敗文を出力しない
- 「本文が確認できない」「本文を取得できなかった」「本文未確認」「取得失敗」「404」など、素材が取れなかったことを示すメタ説明は書かない。放送で使える材料だけを書く
- 「未完了タスク」「残タスク」「残件」「次の推奨手順」「推奨事項」など作業メモ向けの節は書かない
- 断定できない細部は無理に書かず、確認できた事実だけで構成する
- 1200字以内

【元プロンプト】
${prompt_snapshot}
PREPASS
		log "[RADIO:${corner_name}] prepass agents=${radio_prepass_agents}"
		_prepass_last_file=$(mktemp /tmp/eloop_radio_prepass_last_XXXXXXXX)
		_prepass_output=$(_docich_radio_generate_with_ai_fallback "RADIO:${corner_name}:prepass" "$_prepass_prompt_file" "$radio_prepass_agents" "" "" "$_prepass_last_file" "" 2>>"${AI_STDERR_LOG:-logs/ai_stderr.log}" | _sanitize_radio_research_memo || true)
		_prepass_provider=$(cat "$_prepass_last_file" 2>/dev/null)
		rm -f "$_prepass_last_file" 2>/dev/null || true
		if [ -n "$_prepass_provider" ]; then
			log "[RADIO:${corner_name}] prepass provider=${_prepass_provider}"
		fi
		rm -f "$_prepass_prompt_file" 2>/dev/null || true
		if [ -n "$_prepass_output" ] && ! _contains_provider_error_text "$_prepass_output"; then
			_prepass_enhanced_prompt=$(mktemp /tmp/eloop_radio_prepass_enhanced_XXXXXXXX)
			cat "$_saved_prompt" >"$_prepass_enhanced_prompt" 2>/dev/null || true
			cat >>"$_prepass_enhanced_prompt" <<PREPASS_APPEND

---
【事前調査メモ】
以下は前段の調査AIがWebFetchを含めて確認した材料です。本文生成ではこの材料を優先し、追加のWebFetchは本当に必要な場合だけ使ってください。WebFetchの失敗文やツールログは本文に絶対に含めないでください。

${_prepass_output}
PREPASS_APPEND
			cp "$_prepass_enhanced_prompt" "$_saved_prompt" 2>/dev/null || true
			_current_prompt_file="$_prepass_enhanced_prompt"
			log "[RADIO:${corner_name}] prepass OK (${#_prepass_output}字)"
		else
			log "[RADIO:${corner_name}] prepass empty/failed -> direct ${radio_primary_agent}"
		fi
	fi

	for _radio_attempt in $(seq 1 "$_radio_max_attempts"); do

		talk=""
		provider_used=""
		local _radio_gen_list
		if [ "$host_mode_generated" = "soren91" ]; then
			_radio_gen_list="$radio_primary_agent"
			if [ -n "$radio_second_agent" ] && [ "$radio_second_agent" != "$radio_primary_agent" ]; then
				_radio_gen_list="${_radio_gen_list},${radio_second_agent}"
			fi
		else
			_radio_gen_list="${radio_agents_list}"
		fi
		# ピーク時間帯も候補順序のみ入替え。既定は無料枠優先のため、
		# 有償枠は元リストの後半へ温存される。
		# 実際に並びが変わった時だけログする（swap無効時・優先エージェント不在時は無音）。
		local _radio_gen_list_before="$_radio_gen_list"
		_radio_gen_list=$(_peak_priority_agent_list "$_radio_gen_list")
		if [ "$_radio_gen_list" != "$_radio_gen_list_before" ]; then
			log "[RADIO:${corner_name}] peak hours → agents=${_radio_gen_list}"
		fi
		local _radio_last_agent_file
		_radio_last_agent_file=$(mktemp /tmp/eloop_radio_last_agent_XXXXXXXX)
		talk=$(_docich_radio_generate_with_ai_fallback "RADIO:${corner_name}" "$_current_prompt_file" "$_radio_gen_list" "" \
			"_radio_is_valid_generation_candidate" "$_radio_last_agent_file" "")
		provider_used=$(cat "$_radio_last_agent_file" 2>/dev/null)
		rm -f "$_radio_last_agent_file"
		# Providerを問わず、完成文として分離できた部分だけを後段へ渡す。
		talk=$(printf '%s' "$talk" | _ai_guard_model_output)
		if [ -n "$talk" ]; then
			log "[RADIO:${corner_name}] ${provider_used:-unknown} OK"
		fi
		local _radio_fallback_source="${provider_used:-all_failed}"
		if [ -z "$talk" ] && [ "$radio_allow_claude_fallback" = "true" ]; then
			log "[RADIO:${corner_name}] all agents fail -> claude:${RADIO_CLAUDE_MODEL}"
			talk=$(_run_claude_radio "$_current_prompt_file")
			talk=$(printf '%s' "$talk" | _ai_guard_model_output)
			[ -n "$talk" ] && provider_used="claude:${RADIO_CLAUDE_MODEL}" && log "[RADIO:${corner_name}] claude:${RADIO_CLAUDE_MODEL} OK"
			_radio_fallback_source="claude:${RADIO_CLAUDE_MODEL}"
		fi
		# 使い終わったプロンプトを削除（保存コピーは除く）
		[ "$_current_prompt_file" != "$_saved_prompt" ] && rm -f "$_current_prompt_file" 2>/dev/null || true

		if [ -z "$talk" ]; then
			debug_dump="$TMP_DEBUG_DIR/radio_failed_${corner_name}_$(date +%s).txt"
			{
				echo "reason=generation_empty"
				echo "corner=${corner_name}"
				echo "game=${game_num}"
				echo "score=${score}"
				echo "selected_news=${selected_news}"
				echo
				echo "===PROMPT==="
				printf '%s\n' "$prompt_snapshot"
			} >"$debug_dump"
			log "[RADIO:${corner_name}] トーク生成失敗: empty output (dump: $debug_dump)"
			rm -f "$_saved_prompt" 2>/dev/null || true
			_write_radio_corner_status "generation_failed" "$corner_name" "$game_num" "$score" "$topic" "generation_empty" "$selected_news"
			_radio_clear_state "$corner_name" "generation_failed"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi
		log "[RADIO:${corner_name}] 生成プロバイダ: ${provider_used:-unknown} (attempt=${_radio_attempt})"

		local talk_body_parsed talk_body_sanitized talk_body_dedup parse_dir
		parse_dir=$(mktemp -d /tmp/eloop_radio_parse_XXXXXXXX)
		printf '%s' "$talk" | _radio_parse_output_to_files "$parse_dir/body.txt" "$parse_dir/summary.txt" "$parse_dir/selected_news.txt"
		talk_body=$(cat "$parse_dir/body.txt" 2>/dev/null)
		talk_summary=$(cat "$parse_dir/summary.txt" 2>/dev/null)
		# 呼び出し側が RADIO_GEN_RESULT_DIR を指定していれば、解析結果を渡す。
		# ニュース自主探索コーナーが「何を読んだか」を既読台帳へ記録するために使う。
		if [ -n "${RADIO_GEN_RESULT_DIR:-}" ] && [ -d "${RADIO_GEN_RESULT_DIR}" ]; then
			cp "$parse_dir/selected_news.txt" "${RADIO_GEN_RESULT_DIR}/selected_news.txt" 2>/dev/null || true
			cp "$parse_dir/summary.txt" "${RADIO_GEN_RESULT_DIR}/summary.txt" 2>/dev/null || true
		fi
		rm -rf "$parse_dir"
		[ -z "$talk_summary" ] && talk_summary="(要約なし)"

		# ニュースの出典・媒体名は読み上げない。帰属表示は字幕・チャット側
		# (_build_cc_attribution_text) だけで行い、旧仕様で本文へ混入した
		# 話し言葉の出典行は再生直前の _strip_spoken_news_attribution_file が除去する。

		talk_body_parsed="$talk_body"
		if _contains_provider_error_text "$talk" || _contains_provider_error_text "$talk_body_parsed"; then
			debug_dump="$TMP_DEBUG_DIR/radio_failed_${corner_name}_$(date +%s).txt"
			{
				echo "reason=provider_error_text"
				echo "corner=${corner_name}"
				echo "game=${game_num}"
				echo "score=${score}"
				echo "selected_news=${selected_news}"
				echo
				echo "===RAW==="
				printf '%s\n' "$talk"
				echo
				echo "===PARSED==="
				printf '%s\n' "$talk_body_parsed"
			} >"$debug_dump"
			log "[RADIO:${corner_name}] provider error text detected in generated talk -> skip (dump: $debug_dump)"
			rm -f "$_saved_prompt" 2>/dev/null || true
			_write_radio_corner_status "generation_failed" "$corner_name" "$game_num" "$score" "$topic" "provider_error_text" "$selected_news"
			_radio_clear_state "$corner_name" "generation_failed"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi
		talk_body_sanitized=$(printf '%s' "$talk_body_parsed" | _sanitize_onair_text)
		talk_body_dedup=$(printf '%s' "$talk_body_sanitized" | _radio_dedup_text)

		# dedup が過剰に効いて短文化した場合は、まず非dedup本文に戻す
		if [ ${#talk_body_dedup} -lt 100 ] && [ ${#talk_body_sanitized} -ge 100 ]; then
			log "[RADIO:${corner_name}] dedup短縮が過剰 (${#talk_body_sanitized} -> ${#talk_body_dedup}字) → 非dedup本文を採用"
			talk_body="$talk_body_sanitized"
		else
			talk_body="$talk_body_dedup"
		fi

		# 挨拶・時刻言及が抜けた出力を補完（ニュースはタイトル行を先頭維持）
		local talk_with_intro
		talk_with_intro=$(_ensure_radio_intro "$talk_body" "$corner_name")
		[ -n "$talk_with_intro" ] && talk_body="$talk_with_intro"
		talk_body=$(printf '%s' "$talk_body" | _normalize_radio_tone)

		if [ ${#talk_body} -lt 100 ]; then
			debug_dump="$TMP_DEBUG_DIR/radio_short_${corner_name}_$(date +%s).txt"
			{
				echo "reason=body_too_short"
				echo "corner=${corner_name}"
				echo "game=${game_num}"
				echo "score=${score}"
				echo "raw_chars=${#talk}"
				echo "parsed_chars=${#talk_body_parsed}"
				echo "sanitized_chars=${#talk_body_sanitized}"
				echo "dedup_chars=${#talk_body_dedup}"
				echo "final_chars=${#talk_body}"
				echo
				echo "===RAW==="
				printf '%s\n' "$talk"
				echo
				echo "===PARSED==="
				printf '%s\n' "$talk_body_parsed"
				echo
				echo "===SANITIZED==="
				printf '%s\n' "$talk_body_sanitized"
				echo
				echo "===DEDUP==="
				printf '%s\n' "$talk_body_dedup"
			} >"$debug_dump"
			log "[RADIO:${corner_name}] WARNING: 本文が短すぎる raw=${#talk} parsed=${#talk_body_parsed} sanitized=${#talk_body_sanitized} dedup=${#talk_body_dedup} final=${#talk_body} -> skip (dump: $debug_dump)"
			rm -f "$_saved_prompt" 2>/dev/null || true
			_write_radio_corner_status "body_too_short" "$corner_name" "$game_num" "$score" "$topic" "body_too_short" "$selected_news"
			_radio_clear_state "$corner_name" "body_too_short"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi

		# 品質チェック（中国語/非日本語/無限ループ/文字化け/素材の丸読み）
		if [ "${RADIO_QUALITY_CHECK_ENABLED:-1}" = "1" ]; then
			local _qr _repaired_body _repair_meta _post_repair_qr
			_qr=$(_radio_quality_check "$talk_body" "$corner_name" "${RADIO_QUALITY_SOURCE_MATERIAL:-}")
			if [ "$_qr" = "OK" ]; then
				_quality_ok=true
				break
			else
				_quality_fail_reason="$_qr"
				log "[RADIO:${corner_name}] 品質チェック失敗 attempt=${_radio_attempt}/${_radio_max_attempts}: ${_qr}"
				if [ "$_qr" = "FAIL:mixed_language" ]; then
					# 外国語混入だけは原稿全体を捨てず、検出された文/行を局所修正する。
					# 局所修正が対象過多・不正返答・保護トークン変更になった場合だけ、
					# 下の既存全文再生成へフォールバックする。
					_repair_meta=$(mktemp /tmp/eloop_radio_mixed_repair_meta_XXXXXXXX)
					if _repaired_body=$(_radio_repair_mixed_language \
						"$talk_body" "$corner_name" "$radio_repair_agents" "$_repair_meta"); then
						_repaired_body=$(printf '%s' "$_repaired_body" | _sanitize_onair_text)
						if [ "${#_repaired_body}" -lt 100 ]; then
							_post_repair_qr="FAIL:body_too_short"
						else
							_post_repair_qr=$(_radio_quality_check \
								"$_repaired_body" "$corner_name" "${RADIO_QUALITY_SOURCE_MATERIAL:-}")
						fi
						if [ "$_post_repair_qr" = "OK" ]; then
							talk_body="$_repaired_body"
							_quality_ok=true
							log "[RADIO:${corner_name}] mixed_languageを局所修正で回復 ($(tr '\n' ' ' <"$_repair_meta" 2>/dev/null))"
							rm -f "$_repair_meta" 2>/dev/null || true
							break
						fi
						_quality_fail_reason="$_post_repair_qr"
						log "[RADIO:${corner_name}] mixed_language局所修正後も品質失敗: ${_post_repair_qr} → 全文再生成へfallback"
					else
						log "[RADIO:${corner_name}] mixed_language局所修正不可 ($(tr '\n' ' ' <"$_repair_meta" 2>/dev/null)) → 全文再生成へfallback"
					fi
					rm -f "$_repair_meta" 2>/dev/null || true
				fi
				if [ "$_radio_attempt" -lt "$_radio_max_attempts" ]; then
					if [ -n "$provider_used" ]; then
						# 品質/形式不正はモデルのレート制限ではないため、モデル別
						# backoffを設定せず、次の試行だけへフォールバックする。
						log "[RADIO:${corner_name}] ${provider_used} は品質失敗（モデルbackoffなし）、次試行へfallback"
					fi
					_current_prompt_file=$(_radio_build_rewrite_prompt "$_saved_prompt" "${talk_body:0:200}" "$_qr")
					continue
				fi
			fi
		else
			_quality_ok=true
			break
		fi

	done # attempt loop end

	rm -f "$_saved_prompt" 2>/dev/null || true

	# 品質チェック最終失敗
	if [ "${RADIO_QUALITY_CHECK_ENABLED:-1}" = "1" ] && [ "$_quality_ok" != "true" ]; then
		debug_dump="$TMP_DEBUG_DIR/radio_quality_${corner_name}_$(date +%s).txt"
		{
			echo "reason=quality_check_failed"
			echo "corner=${corner_name}"
			echo "game=${game_num}"
			echo "score=${score}"
			echo "quality_fail_reason=${_quality_fail_reason}"
			echo "body_chars=${#talk_body}"
			echo
			printf '%s\n' "$talk_body"
		} >"$debug_dump"
		log "[RADIO:${corner_name}] 品質チェック最終失敗 (${_quality_fail_reason}) → スキップ (dump: $debug_dump)"
		_write_radio_corner_status "quality_check_failed" "$corner_name" "$game_num" "$score" "$topic" "$_quality_fail_reason" "$selected_news"
		_radio_clear_state "$corner_name" "quality_check_failed"
		rmdir "$inflight_dir" 2>/dev/null || true
		return 1
	fi

	if _radio_should_fact_check "$corner_name"; then
		local fact_checked_body
		_radio_set_state "verifying" "$corner_name" "$(_radio_build_overlay_detail "$topic" "$selected_news" "$provider_used")"
		_write_radio_corner_status "verifying" "$corner_name" "$game_num" "$score" "$topic" "" "$selected_news"
		fact_checked_body=$(_radio_fact_check_body "$corner_name" "$prompt_snapshot" "$talk_body" "$selected_news") || {
			debug_dump="$TMP_DEBUG_DIR/radio_factcheck_input_${corner_name}_$(date +%s).txt"
			{
				echo "reason=fact_check_failed"
				echo "corner=${corner_name}"
				echo "game=${game_num}"
				echo "score=${score}"
				echo "selected_news=${selected_news}"
				echo "body_chars=${#talk_body}"
				echo
				echo "===PROMPT==="
				printf '%s\n' "$prompt_snapshot"
				echo
				echo "===BODY==="
				printf '%s\n' "$talk_body"
			} >"$debug_dump"
			log "[RADIO:${corner_name}] fact-check失敗 (dump: $debug_dump)"
			_write_radio_corner_status "fact_check_failed" "$corner_name" "$game_num" "$score" "$topic" "fact_check_failed" "$selected_news"
			_radio_clear_state "$corner_name" "fact_check_failed"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		}
		talk_body="$fact_checked_body"
		talk_body=$(printf '%s' "$talk_body" | _sanitize_onair_text)
		if ! _is_valid_radio_talk "$talk_body"; then
			debug_dump="$TMP_DEBUG_DIR/radio_factcheck_invalid_${corner_name}_$(date +%s).txt"
			{
				echo "reason=fact_checked_body_invalid"
				echo "corner=${corner_name}"
				echo "game=${game_num}"
				echo "score=${score}"
				echo "body_chars=${#talk_body}"
				echo
				printf '%s\n' "$talk_body"
			} >"$debug_dump"
			log "[RADIO:${corner_name}] fact-check後の本文が不正/短文 -> 中止 (dump: $debug_dump)"
			_write_radio_corner_status "fact_checked_body_invalid" "$corner_name" "$game_num" "$score" "$topic" "fact_checked_body_invalid" "$selected_news"
			_radio_clear_state "$corner_name" "fact_checked_body_invalid"
			rmdir "$inflight_dir" 2>/dev/null || true
			return 1
		fi
	fi

	# コーナーアナウンス差し込み（fact-check後に強制挿入）
	talk_body=$(_ensure_corner_announce "$talk_body" "$corner_name")

	# fact-check/コーナーアナウンス後に再度トーン正規化（「ございます」等の再混入防止）
	talk_body=$(printf '%s' "$talk_body" | _normalize_radio_tone)

	# ニュース系は、指示に反して残った媒体名の帰属表現を音声・字幕・アーカイブの手前で外す。
	case "$corner_name" in
	news | jiji)
		local _unattributed
		if _unattributed=$(printf '%s' "$talk_body" | python3 "${_RADIO_ENGINE_DOCICH_ROOT}/scripts/radio/news_material.py" \
			strip-attribution --headline "${RADIO_NEWS_ORIGINAL_HEADLINE:-$selected_news}") && [ -n "$_unattributed" ]; then
			[ "$_unattributed" = "$talk_body" ] || log "[RADIO:${corner_name}] 原稿から媒体名の帰属表現を除去"
			talk_body="$_unattributed"
		else
			log "[RADIO:${corner_name}] 媒体名の帰属表現の除去に失敗（元の原稿で継続）"
		fi
		;;
	esac

	# say待ちは say_enqueue.sh 内で行われるため、ここでは不要

	local talk_file
	local comment_queued=0 comment_playing=0 comment_total=0
	local deferred_file=""
	local history_line=""
	local play_rc=0
	talk_file=$(mktemp /tmp/eloop_radio_talk_XXXXXXXX)
	echo "$talk_body" >"$talk_file"
	# 再生キューへ積む最終本文（fact-check・コーナーアナウンス・口調正規化後）を呼び出し側へ渡す。
	# jiji は速報アーカイブへ残し、時事ニュースコーナーのスライドの中身に使う。
	if [ -n "${RADIO_GEN_RESULT_DIR:-}" ] && [ -d "${RADIO_GEN_RESULT_DIR}" ]; then
		printf '%s\n' "$talk_body" >"${RADIO_GEN_RESULT_DIR}/body.txt" 2>/dev/null || true
	fi
	_radio_store_generation_meta \
		"$talk_file" \
		"$corner_name" \
		"$host_mode_generated" \
		"${provider_used:-unknown}" \
		"$game_num" \
		"$score" \
		"$_radio_attempt" \
		"$topic" \
		"$selected_news" \
		"$radio_primary_agent" \
		"$radio_second_agent" \
		"$radio_third_agent"
	history_line="[$(date '+%H:%M')] Game#${game_num} ${score}pts [${corner_name}]: ${talk_summary}"
	log "[RADIO:${corner_name}] ${#talk_body}字"

	local host_mode_now=""
	host_mode_now=$(_broadcast_host_mode 2>/dev/null || printf '%s' "main")
	if [ "$host_mode_now" != "$host_mode_generated" ]; then
		# 生成完了までにモードが変わっても破棄せず、キュー投入を継続する。
		# 再生側も mode 不一致では破棄しないため、生成されたラジオは必ず順番に再生される。
		log "[RADIO:${corner_name}] mode changed during generation (${host_mode_generated} -> ${host_mode_now}) -> 破棄せずキューへ投入"
	fi

	# 再生は常に deferred キューへ積み、audio_worker に委譲する
	#（radio_worker は文章生成のみを担当し、say_enqueue は audio_worker が実行する）
	deferred_file=$(_enqueue_deferred_radio_talk "$talk_file" "$game_num" "$corner_name" "$host_mode_generated" "$history_line" || true)
	# deferred再生時のCC投稿用にニュースタイトルを保存
	if [ -n "$deferred_file" ] && [ "$corner_name" = "news" ] && [ -n "$selected_news" ]; then
		echo "$selected_news" >"${deferred_file%.txt}.news_title"
		local deferred_cc_text=""
		deferred_cc_text=$(_build_cc_attribution_text "$selected_news")
		[ -n "$deferred_cc_text" ] && printf '%s' "$deferred_cc_text" >"${deferred_file%.txt}.cc_text"
	fi
	if [ -n "$deferred_file" ]; then
		_radio_mark_done "$done_marker"
		_radio_set_state "queued" "$corner_name" "$(_radio_build_overlay_detail "$topic" "$selected_news" "$provider_used")"
		_write_radio_corner_status "queued" "$corner_name" "$game_num" "$score" "$topic" "deferred" "$selected_news" "{\"deferred_file\": \"$(basename "$deferred_file")\"}"
		log "[RADIO:${corner_name}] deferred queue投入: $(basename "$deferred_file")"
		rmdir "$inflight_dir" 2>/dev/null || true
		return 0
	else
		log "[RADIO:${corner_name}] deferred enqueue失敗"
		_write_radio_corner_status "deferred_enqueue_failed" "$corner_name" "$game_num" "$score" "$topic" "deferred_enqueue_failed" "$selected_news"
		_radio_clear_state "$corner_name" "deferred_enqueue_failed"
		_radio_clear_generation_meta "$talk_file" 2>/dev/null || true
		rm -f "$talk_file" 2>/dev/null || true
		rmdir "$inflight_dir" 2>/dev/null || true
		return 1
	fi
}
