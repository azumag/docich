# Thin, opt-in bridge to docich's screen-aware common generation (#1233).
# Loaded after the base dispatcher and comment policy. No classifier, capture,
# provider, delivery or ack implementation lives here. Remove this adapter when
# #829 moves the caller into docich's native comment pipeline.

_COMMENT_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
_docich_screen_text_fallback() (
	# This extra subshell owns only the temporary prompt, including on signals.
	local temporary="" rc=1
	temporary=$(mktemp "${TMPDIR:-/tmp}/eloop_comment_screen_text_XXXXXXXX") || return 1
	trap 'rm -f -- "$temporary"' EXIT
	cat -- "$2" >"$temporary" || return 1
	printf '\n\n【画面参照状態】添付画像なし。テキストのゲーム状態・UIメモとコメント本文から自然に返答し、見えていない配置・文字・過去の場面を創作しないこと。『画面を確認できていません』『画像が見えません』といったシステム事情の弁解は口にしないこと。\n' >>"$temporary"
	_docich_screen_base_ai_generate_list "$1" "$temporary" "${@:3}"
	rc=$?
	return "$rc"
)

_docich_screen_route() {
	# Bash's dynamic scope supplies the exact already-classified reply batch
	# and attempt from generate_comment_response. Other call sites are unchanged.
	local validator_name="${5:-}"
	if [ "${COMMENT_SCREEN_CONTEXT_ENABLED:-0}" != "1" ] || [ "$#" -ne 7 ] \
		|| [ "${1:-}" != "COMMENT" ] \
		|| { [ "$validator_name" != "_comment_is_valid_generation_candidate" ] \
			&& [ "$validator_name" != "_comment_is_valid_generation_candidate_detailed" ]; } \
		|| [ "${classification_json+x}" != "x" ] || [ "${attempt+x}" != "x" ]; then
		_docich_screen_base_ai_generate_list "$@"
		return $?
	fi
	local screen_cli="${DOCICH_COMMENT_SCREEN_CLI:-$_COMMENT_DOCICH_ROOT/bin/docich-comment-screen}"
	if [ -x "$screen_cli" ]; then
		local screen_agents="$3"
		if [ "${DOCICH_COMMENT_DIRECT_HTTP:-1}" = "1" ]; then
			screen_agents="${DOCICH_COMMENT_SCREEN_AGENTS:-${DOCICH_COMMENT_DIRECT_AGENTS:-@direct_default}}"
		fi
		local screen_rc=0
		local screen_expiry_file="${7}.screen_expiry"
		printf '%s' "${classification_json:-[]}" | \
			COMMENT_SCREEN_CONTEXT_ENABLED=1 DOCICH_ALLOW_REAL_AI=1 \
			COMMENT_SCREEN_CAPTURE_ATTEMPT="$attempt" "$screen_cli" \
			--prompt-file "$2" --agents "$screen_agents" --timeout "$4" \
			--last-agent-file "$6" --failure-kind-file "$7" \
			--screen-expiry-file "$screen_expiry_file" || screen_rc=$?
		if [ "$screen_rc" -eq 0 ]; then
			return 0
		fi
		local fallback_allowed=1
		local failure_kind=""
		if [ -n "${7:-}" ] && [ -f "$7" ]; then
			failure_kind=$(head -n 1 -- "$7" 2>/dev/null || true)
		fi
		case "$failure_kind" in
		screen_scene_changed | screen_frame_stale) fallback_allowed=0 ;;
		esac
		if declare -F _docich_direct_fallback_allowed_rc >/dev/null 2>&1; then
			if ! _docich_direct_fallback_allowed_rc "$screen_rc"; then
				fallback_allowed=0
			fi
		else
			case "$screen_rc" in
			91 | 92 | 124 | 130) fallback_allowed=0 ;;
			esac
		fi
		if [ "${DOCICH_COMMENT_DIRECT_FALLBACK_CLI:-1}" = "1" ] && [ "$fallback_allowed" = "1" ]; then
			_docich_screen_text_fallback "$@"
			return $?
		fi
		return "$screen_rc"
	fi
	_docich_screen_text_fallback "$@"
}

_docich_install_screen_bridge() {
	local definition=""
	definition=$(declare -f ai_generate_list) || return 0
	case "$definition" in *'_docich_screen_route "$@"'*) return 0 ;; esac
	# Only a definition from the already sourced, trusted dispatcher is renamed.
	# Viewer text, configuration and prompts never enter this eval.
	eval "${definition/#ai_generate_list /_docich_screen_base_ai_generate_list }"
	ai_generate_list() { _docich_screen_route "$@"; }
}
_docich_install_screen_bridge
