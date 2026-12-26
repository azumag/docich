#!/bin/bash
# lib/poll_wait.sh - forkless poll waits for resident workers (#970)
#
# Resident workers split their poll interval into small slices so they can
# notice `tmp/stop` (and the operator pause file) promptly. Doing that with
# /bin/sleep forks one child process per slice, per worker. The 2026-10-07
# production CPU profile attributed the single largest process-spawn group to
# `sleep <- worker:*` (audio/chat/kick/youtube/poll/watchdog/bgm, ~9/s
# host-wide), i.e. the spawn churn was larger than the actual waiting.
#
# This helper waits the same wall-clock slices without per-tick forks. A
# long-lived ticker process answers one numbered request per second through a
# pipe owned by this shell, and the shell blocks on plain `read` for the matching
# answer. The request/answer protocol prevents idle time spent outside this
# helper from accumulating stale ticks that would make the next wait return
# immediately. It deliberately does not use bash's `read -t`: workers install
# HUP/USR1/USR2/TERM handlers, and the timeout implementation has been observed
# on production aarch64 bash as `longjmp causes uninitialized stack frame` when
# a trapped signal arrives while `read -t` is active (#8266). Plain `read` has
# no timeout longjmp; when a signal interrupts it, the fallback path below uses
# one external `sleep` for that slice, so a signal can cost one fork but cannot
# crash the worker.
#
# Contract:
#   - docich_poll_wait_open      idempotently open the private ticker
#   - docich_poll_sleep <secs>   wait ~<secs> seconds (>=1), never fails,
#                                no child per ordinary one-second slice
#   - docich_poll_trap <fn>...   run a signal handler safely around that wait
#   - docich_poll_interval ...   validate a configured loop interval (>=1s)
#
# When coproc/perl/python are unavailable, the helpers degrade to `sleep`, so
# callers keep working. Each shell process owns a separate ticker: a subshell
# must not share the parent's pipe because competing readers would steal ticks.

_DOCICH_POLL_WAIT_READY=""
_DOCICH_POLL_TICKER_OWNER=""
_DOCICH_POLL_TICKER_READ_FD=""
_DOCICH_POLL_TICKER_WRITE_FD=""
_DOCICH_POLL_TICKER_PID=""
_DOCICH_POLL_IN_READ=""
_DOCICH_POLL_DEFERRED=()

_docich_poll_close_ticker() {
	case "$_DOCICH_POLL_TICKER_READ_FD" in '' | *[!0-9]*) ;; *)
		eval "exec ${_DOCICH_POLL_TICKER_READ_FD}<&-" 2>/dev/null || true
		;;
	esac
	case "$_DOCICH_POLL_TICKER_WRITE_FD" in '' | *[!0-9]*) ;; *)
		eval "exec ${_DOCICH_POLL_TICKER_WRITE_FD}>&-" 2>/dev/null || true
		;;
	esac
	_DOCICH_POLL_WAIT_READY=""
	_DOCICH_POLL_TICKER_OWNER=""
	_DOCICH_POLL_TICKER_READ_FD=""
	_DOCICH_POLL_TICKER_WRITE_FD=""
	_DOCICH_POLL_TICKER_PID=""
}

_docich_poll_ticker_alive() {
	local pid="${_DOCICH_POLL_TICKER_PID:-}" stat_line stat_tail state
	case "$pid" in '' | *[!0-9]*) return 1 ;; esac
	kill -0 "$pid" 2>/dev/null || return 1
	# kill -0 still succeeds for a zombie coprocess. On Linux, detect that
	# without forking so EOF does not turn the caller into a busy loop.
	if [ -r "/proc/$pid/stat" ]; then
		IFS= read -r stat_line <"/proc/$pid/stat" 2>/dev/null || return 1
		stat_tail="${stat_line##*) }"
		state="${stat_tail%% *}"
		case "$state" in Z | X | x) return 1 ;; esac
	fi
	return 0
}

_docich_poll_run_deferred() {
	local _deferred
	while [ "${#_DOCICH_POLL_DEFERRED[@]}" -gt 0 ]; do
		_deferred="${_DOCICH_POLL_DEFERRED[0]}"
		_DOCICH_POLL_DEFERRED=("${_DOCICH_POLL_DEFERRED[@]:1}")
		eval "$_deferred"
	done
}

# docich_poll_trap <command> [args...]   use as: trap 'docich_poll_trap fn TERM' TERM
#
# A trapped signal interrupts the plain read used for the ticker wait. Keep the
# trap itself trivial while that read is active, then run the real handler as
# soon as read returns. This preserves the deferred-handler contract used by
# resident workers without reintroducing bash's read -t timeout longjmp path.
# Outside the read, the handler runs immediately.
docich_poll_trap() {
	if [ -n "$_DOCICH_POLL_IN_READ" ]; then
		local _quoted
		printf -v _quoted '%q ' "$@"
		_DOCICH_POLL_DEFERRED+=("$_quoted")
		return 0
	fi
	"$@"
}

docich_poll_wait_open() {
	local owner="${BASHPID:-$$}"
	if [ -n "$_DOCICH_POLL_WAIT_READY" ] && [ "$_DOCICH_POLL_TICKER_OWNER" = "$owner" ]; then
		return 0
	fi
	if [ -n "$_DOCICH_POLL_WAIT_READY" ]; then
		_docich_poll_close_ticker
	fi

	# Bash 3.2 (still the macOS system bash) has no coproc. Production uses
	# bash 5.x, where a named coproc gives the shell a private pipe without
	# creating temporary filesystem objects. The named form stays behind eval so
	# bash 3.2 can still parse this file even though it never executes that branch.
	case "${BASH_VERSINFO[0]:-0}" in 4 | 5 | 6 | 7 | 8 | 9) ;; *) return 1 ;; esac

	# A runtime reload can kill the ticker just before the next request write.
	# Without a PIPE handler that race can terminate the whole worker before the
	# write failure is recoverable. A caught no-op trap is reset on exec, unlike
	# an ignored trap, so external pipeline behavior is preserved. Installing it
	# only when no PIPE trap exists keeps caller-owned handlers authoritative.
	if [ -z "$(trap -p PIPE 2>/dev/null)" ]; then
		trap ':' PIPE
	fi

	local _ticker_script
	if command -v perl >/dev/null 2>&1; then
		_ticker_script='$|=1; while (defined(my $line = <STDIN>)) { chomp $line; sleep 1; print "$line\n" }'
		eval 'coproc _DOCICH_POLL_TICKER { exec perl -e "$_ticker_script" 2>/dev/null; }'
	elif command -v python3 >/dev/null 2>&1; then
		_ticker_script='import sys,time
for line in sys.stdin:
	time.sleep(1)
	sys.stdout.write(line)
	sys.stdout.flush()'
		eval 'coproc _DOCICH_POLL_TICKER { exec python3 -u -c "$_ticker_script" 2>/dev/null; }'
	else
		return 1
	fi
	[ -n "${_DOCICH_POLL_TICKER[0]:-}" ] || return 1
	[ -n "${_DOCICH_POLL_TICKER[1]:-}" ] || return 1
	_DOCICH_POLL_TICKER_READ_FD="${_DOCICH_POLL_TICKER[0]}"
	_DOCICH_POLL_TICKER_WRITE_FD="${_DOCICH_POLL_TICKER[1]}"

	# Keep both pipe endpoints open: the shell writes numbered requests to
	# stdin, then waits for the matching stdout answer. Bash does not hand
	# coprocess descriptors to unrelated subshells, so shell exit closes the
	# input pipe and lets the ticker exit without an explicit trap.
	_DOCICH_POLL_TICKER_OWNER="$owner"
	_DOCICH_POLL_TICKER_SEQ=0
	_DOCICH_POLL_WAIT_READY="1"
	return 0
}

# docich_poll_interval <raw> <default> <min>
#
# Validate a configured poll interval before it reaches `sleep`. Issue #2688
# observed a transient python3 poll loop burning a core: a loop whose interval
# came from the environment can become `sleep 0` (or an invalid value that
# makes `sleep` fail immediately), turning a 30s poll into a busy loop that
# spawns python3 back-to-back. Keep every loop's wait strictly positive.
#
# Contract:
#   - empty / non-numeric -> <default>
#   - numeric but below <min> (including 0) -> <min>
#   - <min> itself is normalized to at least 1 second
docich_poll_interval() {
	local raw="${1:-}" default="${2:-1}" min="${3:-1}" value
	case "$default" in
	'' | *[!0-9]*) default=1 ;;
	esac
	case "$min" in
	'' | *[!0-9]*) min=1 ;;
	esac
	[ "$min" -ge 1 ] || min=1
	[ "$default" -ge "$min" ] || default="$min"
	case "$raw" in
	'' | *[!0-9]*) value="$default" ;;
	*) value="$raw" ;;
	esac
	[ "$value" -ge "$min" ] || value="$min"
	printf '%s\n' "$value"
}

docich_poll_sleep() {
	local secs="${1:-1}"
	case "$secs" in
	'' | *[!0-9]*) secs=1 ;;
	esac
	# A busy loop is never a valid poll wait (#2688): 0/negative intervals
	# used to return immediately and let callers spin on python3/state reads.
	[ "$secs" -ge 1 ] 2>/dev/null || secs=1

	# A worker can intentionally kill its background jobs during runtime
	# reload. A coprocess is one of those jobs, so rebuild a dead ticker
	# before the next wait instead of degrading the rest of the process.
	if [ -n "$_DOCICH_POLL_WAIT_READY" ] && ! _docich_poll_ticker_alive; then
		_docich_poll_close_ticker
	fi
	if ! docich_poll_wait_open; then
		sleep "$secs" 2>/dev/null || true
		return 0
	fi

	local _remaining="$secs" _line _tick_ok _tick_fd="$_DOCICH_POLL_TICKER_READ_FD" _request_fd="$_DOCICH_POLL_TICKER_WRITE_FD"
	case "$_tick_fd" in '' | *[!0-9]*)
		sleep "$secs" 2>/dev/null || true
		return 0
		;;
	esac
	case "$_request_fd" in '' | *[!0-9]*)
		sleep "$secs" 2>/dev/null || true
		return 0
		;;
	esac
	while [ "$_remaining" -gt 0 ]; do
		_DOCICH_POLL_TICKER_SEQ=$(( ${_DOCICH_POLL_TICKER_SEQ:-0} + 1 ))
		_tick_ok=0
		# shellcheck disable=SC2261 # coproc fds are above stderr; write failures are handled as EOF.
		if { printf '%s\n' "$_DOCICH_POLL_TICKER_SEQ" >&"$_request_fd"; } 2>/dev/null; then
			_DOCICH_POLL_IN_READ=1
			while IFS= read -r -u "$_tick_fd" _line 2>/dev/null; do
				# A response can be stale when a trapped signal interrupted an
				# earlier read. Its number is lower than the current request;
				# discard it instead of letting it shorten this wait.
				if [ "$_line" = "$_DOCICH_POLL_TICKER_SEQ" ]; then
					_tick_ok=1
					break
				fi
			done
			_DOCICH_POLL_IN_READ=""
			_docich_poll_run_deferred
		fi
		if [ "$_tick_ok" -eq 1 ]; then
			_remaining=$((_remaining - 1))
			continue
		fi

		# A trapped signal can interrupt plain read. That is safe, but it must
		# not become a zero-time loop; use one external sleep for this slice.
		# EOF means the ticker died, in which case the same sleep prevents a
		# spin and the liveness check lets the next call build a fresh ticker.
		sleep 1 2>/dev/null || true
		_remaining=$((_remaining - 1))
		if ! _docich_poll_ticker_alive; then
			_docich_poll_close_ticker
			if docich_poll_wait_open; then
				_tick_fd="$_DOCICH_POLL_TICKER_READ_FD"
				_request_fd="$_DOCICH_POLL_TICKER_WRITE_FD"
			fi
		fi
	done
	return 0
}

# --- change-gated runtime reload (docich#4144) -------------------------------
#
# Resident workers used to re-source ./eloop_lib.sh (and .env) on every poll
# tick so config/code edits apply without a restart. One source of that shim
# forks ~110 children (dirname/grep/sed/cut/tail pipelines at file scope). On
# 2026-11-14 the production host made every TLB flush ~100x slower, each fork
# of a ~20MB worker shell then cost tens of milliseconds of kernel time, and
# six workers re-sourcing every 5-30s saturated all four vCPUs (measured:
# ~6 CPU-seconds and ~24k write-protect faults per re-source).
#
# These helpers keep the "edits apply without a restart" contract but skip the
# re-source while nothing it reads has changed. Both checks are forkless.
#
# Contract:
#   - docich_reload_due <stamp>   0 = re-source now, 1 = nothing changed
#   - docich_reload_mark <stamp>  record a reload; call it BEFORE sourcing so a
#                                 file edited mid-source is newer than the stamp
#   - docich_reload_retry         forget the last reload (call when source fails)
#
# A reload is due when: there is no usable stamp / no reload recorded in this
# shell yet, the last reload is older than WORKER_RELOAD_MAX_AGE_SEC (default
# 300; a safety net for edits whose mtime is not newer than the stamp, e.g. a
# deploy that preserves source mtimes), or any input of eloop_lib.sh is newer
# than the stamp. WORKER_RELOAD_MAX_AGE_SEC=0 restores the old behavior
# (reload on every tick). Paths are relative to the runtime root, which is the
# working directory of every resident worker.

_DOCICH_RELOAD_LAST_TS=""

docich_reload_due() {
	local stamp="${1:-}" max_age="${WORKER_RELOAD_MAX_AGE_SEC:-300}" now="" f
	[ -n "$stamp" ] || return 0
	case "$max_age" in
	'' | *[!0-9]*) max_age=300 ;;
	esac
	[ "$max_age" -gt 0 ] || return 0
	[ -n "$_DOCICH_RELOAD_LAST_TS" ] || return 0
	[ -f "$stamp" ] || return 0
	# bash < 4.2 has no %(...)T: fail open to the old every-tick reload.
	printf -v now '%(%s)T' -1 2>/dev/null || return 0
	case "$now" in
	'' | *[!0-9]*) return 0 ;;
	esac
	[ $((now - _DOCICH_RELOAD_LAST_TS)) -lt "$max_age" ] || return 0
	# tmp/state/explore_mode: core/config.sh がこのマーカの有無で EXPLORE_MODE を決める。
	for f in .env eloop_lib.sh soren91_control.sh tmp/state/explore_mode core/*.sh lib/*.sh strategy/*.sh broadcast/*.sh infra/*.sh; do
		[ -e "$f" ] || continue
		[ "$f" -nt "$stamp" ] && return 0
	done
	return 1
}

docich_reload_mark() {
	local stamp="${1:-}" now=""
	_DOCICH_RELOAD_LAST_TS=""
	[ -n "$stamp" ] || return 1
	{ : >"$stamp"; } 2>/dev/null || return 1
	printf -v now '%(%s)T' -1 2>/dev/null || return 1
	case "$now" in
	'' | *[!0-9]*) return 1 ;;
	esac
	_DOCICH_RELOAD_LAST_TS="$now"
	return 0
}

docich_reload_retry() {
	_DOCICH_RELOAD_LAST_TS=""
	return 0
}
