# Shared shell bridge to bin/docich-direct-generate (ADR 0008).
# This file is sourced by broadcast shell paths; it never enables generation by
# itself.  The caller still chooses its legacy fallback policy.

_RADIO_DIRECT_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." >/dev/null 2>&1 && pwd)"

_docich_direct_generate_bin() {
	printf '%s' "${DOCICH_DIRECT_GENERATE_BIN:-${_RADIO_DIRECT_DOCICH_ROOT}/bin/docich-direct-generate}"
}

_docich_direct_generate_available() {
	local direct_bin
	direct_bin=$(_docich_direct_generate_bin)
	[ -n "$direct_bin" ] && [ -x "$direct_bin" ]
}

# Serialize the already trusted in-memory shell validator into a temporary
# executable.  docich-direct-generate intentionally accepts only an external
# validator command; bash functions do not cross that process boundary.  The
# serialized copy runs in the same trust boundary, receives the candidate on
# stdin, and keeps only safe path variables needed by the validators.
_docich_direct_validator_wrapper() {
	local validator="$1" prompt_file="${2:-}" wrapper var
	[ -n "$validator" ] || return 1
	declare -F "$validator" >/dev/null 2>&1 || return 1
	wrapper=$(mktemp "${TMPDIR:-/tmp}/docich_direct_validator_XXXXXXXX") || return 1
	{
		printf '%s\n' '#!/usr/bin/env bash'
		# declare -f copies function bodies into a new bash process, but not the
		# shell variables those bodies close over.  Export the fixed roots needed
		# by radio/comment validators; otherwise the child looks for parser and
		# helper files under a wrong root and every structural parse becomes a
		# generic validation failure.
		for var in _COMMENT_DOCICH_ROOT _RADIO_DIRECT_DOCICH_ROOT _RADIO_ENGINE_DOCICH_ROOT ELOOP_LIB_DIR SOREN_ROOT DOCICH_BIN TMP_STATE_DIR TMP_DEBUG_DIR \
			comment_batch_file \
			COMMENT_SEMANTIC_QUALITY_ENABLED COMMENT_MIN_JP_RATIO RADIO_FACT_CHECK_MIN_CHARS RADIO_FRAMING_LEAD_MAX; do
			if [ "${!var+x}" = "x" ]; then
				printf 'export %s=%q\n' "$var" "${!var}"
			fi
		done
		declare -f
		printf '%s\n' 'raw=$(cat)'
		printf '%q "$raw"' "$validator"
		if [ -n "$prompt_file" ]; then
			printf ' %q' "$prompt_file"
		fi
		printf '\n'
	} >"$wrapper" || {
		rm -f "$wrapper"
		return 1
	}
	chmod 700 "$wrapper" 2>/dev/null || {
		rm -f "$wrapper"
		return 1
	}
	printf '%s' "$wrapper"
}

# Legacy shell observability reads tmp/state/ai_stats.  The native dispatcher
# keeps its detailed telemetry in its own stats directory; this opt-in second
# projection preserves the established WebUI/runtime-diagnostics contract for
# shell callers without sharing incompatible queue/backoff lock layouts.
_docich_direct_legacy_stats_dir() {
	if [ -n "${DOCICH_LLM_LEGACY_STATS_DIR:-}" ]; then
		printf '%s' "$DOCICH_LLM_LEGACY_STATS_DIR"
	elif [ -n "${AI_STATS_DIR:-}" ]; then
		printf '%s' "$AI_STATS_DIR"
	elif [ -n "${ELOOP_LIB_DIR:-}" ]; then
		printf '%s' "$ELOOP_LIB_DIR/tmp/state/ai_stats"
	else
		printf '%s' "tmp/state/ai_stats"
	fi
}

# In the hybrid shell migration, an all-stage Direct HTTP failure is followed
# by the legacy CLI chain when that fallback is enabled.  Suppress the native
# chain-final all_failed row in that case so a legacy recovery is not counted
# as a terminal outage.  With the fallback explicitly disabled, the direct
# chain is terminal and may emit all_failed.
_docich_direct_legacy_all_failed() {
	case "$1" in
	COMMENT*)
		[ "${DOCICH_COMMENT_DIRECT_FALLBACK_CLI:-1}" = "1" ] && printf '%s' 0 || printf '%s' 1
		;;
	RADIO*)
		[ "${DOCICH_RADIO_DIRECT_FALLBACK_CLI:-1}" = "1" ] && printf '%s' 0 || printf '%s' 1
		;;
	*)
		printf '%s' 1
		;;
	esac
}

# Fact-check has additional length/style acceptance checks after the provider
# chain returns.  Let that caller record winner only after final acceptance;
# other direct shell lanes treat chain validation as the selection boundary.
_docich_direct_legacy_winner() {
	case "$1" in
	RADIO:*:factcheck) printf '%s' 0 ;;
	*) printf '%s' 1 ;;
	esac
}

# Run one generation through the native Direct HTTP chain.  stdout is exactly
# the accepted candidate; operational detail remains on stderr/sidecars.
# Arguments: label prompt_file agents timeout_sec budget_sec validator_fn
#            last_agent_file failure_kind_file
_docich_direct_generate() {
	local label="$1" prompt_file="$2" agents="$3" timeout_sec="$4" budget_sec="$5" validator="$6" last_agent_file="$7" failure_kind_file="$8"
	local direct_bin wrapper="" rc validator_cmd
	direct_bin=$(_docich_direct_generate_bin)
	[ -n "$direct_bin" ] && [ -x "$direct_bin" ] || return 127
	local -a cmd=("$direct_bin" --label "$label" --prompt-file "$prompt_file" --agents "$agents")
	[ -n "$timeout_sec" ] && cmd+=(--timeout "$timeout_sec")
	[ -n "$budget_sec" ] && cmd+=(--budget "$budget_sec")
	[ -n "$last_agent_file" ] && cmd+=(--last-agent-file "$last_agent_file")
	[ -n "$failure_kind_file" ] && cmd+=(--failure-kind-file "$failure_kind_file")
	if [ -n "$validator" ]; then
		wrapper=$(_docich_direct_validator_wrapper "$validator" "$prompt_file") || wrapper=""
		# A validator that cannot be serialized must not weaken validation into
		# an unvalidated Direct HTTP lane.  Fail this attempt so the caller uses
		# its legacy path, where the original in-process validator still runs.
		[ -n "$wrapper" ] || return 2
		printf -v validator_cmd '%q' "$wrapper"
		cmd+=(--validator-cmd "$validator_cmd")
	fi
	if DOCICH_ALLOW_REAL_AI=1 \
		DOCICH_LLM_LEGACY_STATS_DIR="$(_docich_direct_legacy_stats_dir)" \
		DOCICH_LLM_LEGACY_ALL_FAILED="$(_docich_direct_legacy_all_failed "$label")" \
		DOCICH_LLM_LEGACY_WINNER="$(_docich_direct_legacy_winner "$label")" \
		"${cmd[@]}"; then
		rc=0
	else
		rc=$?
	fi
	[ -n "$wrapper" ] && rm -f "$wrapper"
	return "$rc"
}

# Terminal dispatcher control outcomes are not provider failures.  In
# particular rc 91/92 are runtime gate/queue give-up contracts, rc 124 means
# the bounded chain already consumed its time budget, and rc 130 is an
# interrupt.  Retrying those through the legacy CLI would change the contract
# or silently exceed the operator budget.  Ordinary rc 1/2 failures may use
# the caller's legacy fallback.
_docich_direct_fallback_allowed_rc() {
	case "$1" in
	91|92|124|130) return 1 ;;
	*) return 0 ;;
	esac
}

# Radio generation policy shared by ai_generate_list call sites.  Direct HTTP
# gets the long-generation ceiling explicitly; all-stage failure falls back to
# the exact legacy ai_generate_list invocation unless the operator disables it.
_docich_radio_generate_with_ai_fallback() {
	local label="$1" prompt_file="$2" legacy_agents="$3" legacy_timeout="$4" validator="$5" last_agent_file="$6" failure_kind_file="$7"
	local output="" rc=1 direct_attempted=0
	if [ "${DOCICH_RADIO_DIRECT_HTTP:-1}" = "1" ] &&
		declare -F _docich_direct_generate >/dev/null 2>&1 &&
		_docich_direct_generate_available; then
		direct_attempted=1
		if output=$(_docich_direct_generate \
			"$label" "$prompt_file" "${DOCICH_RADIO_DIRECT_AGENTS:-@direct_default}" \
			"${DOCICH_RADIO_DIRECT_TIMEOUT:-240}" "${DOCICH_RADIO_DIRECT_BUDGET:-240}" \
			"$validator" "$last_agent_file" "$failure_kind_file"); then
			rc=0
		else
			rc=$?
		fi
		[ "$rc" -eq 0 ] || output=""
	fi
	if { [ "$direct_attempted" != "1" ] ||
		{ [ "${DOCICH_RADIO_DIRECT_FALLBACK_CLI:-1}" = "1" ] && _docich_direct_fallback_allowed_rc "$rc"; }; } &&
		{ [ "$rc" -ne 0 ] || [ -z "$output" ]; }; then
		if [ -n "$failure_kind_file" ]; then
			if output=$(ai_generate_list "$label" "$prompt_file" "$legacy_agents" \
				"$legacy_timeout" "$validator" "$last_agent_file" "$failure_kind_file"); then
				rc=0
			else
				rc=$?
			fi
		else
			if output=$(ai_generate_list "$label" "$prompt_file" "$legacy_agents" \
				"$legacy_timeout" "$validator" "$last_agent_file"); then
				rc=0
			else
				rc=$?
			fi
		fi
	fi
	printf '%s' "$output"
	return "$rc"
}
