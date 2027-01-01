#!/bin/sh
# Shared lifecycle guard for CLI game wrappers.
#
# tmux stops a pane by signalling its shell, but a shell that is waiting for a
# foreground game is not required to forward that signal to the game. Run the
# game as a tracked child, stop its driver first, and reap both children on
# every exit path so a rotation cannot leave an orphan game behind.

_docich_wrapper_children() {
  ps -eo pid=,ppid= 2>/dev/null | awk -v parent="$1" '$2 == parent {print $1}'
}

_docich_wrapper_running() {
  pid="$1"
  kill -0 "$pid" 2>/dev/null || return 1
  state="$(ps -p "$pid" -o stat= 2>/dev/null | tr -d '[:space:]')"
  [ -n "$state" ] || return 1
  case "$state" in
    Z*) return 1 ;;
  esac
  return 0
}

_docich_wrapper_stop_tree() {
  case "$1" in
    ''|*[!0-9]*|0) return 0 ;;
  esac

  # Freeze each process before walking its children. A driver shell can be
  # waiting for sleep(1) and start a replacement immediately after that
  # child is terminated; stopping the parent first closes that race and
  # prevents a newly-created child from becoming an orphan when the parent
  # is finally killed.
  # Each recursive call runs in a subshell because POSIX sh has no portable
  # local-variable declaration. Without that isolation, the recursive
  # function's loop variables overwrite the parent's root PID and the driver
  # is left alive after the game exits; its inherited capture pipe then keeps
  # the caller blocked forever on Linux.
  kill -STOP "$1" 2>/dev/null || true
  children="$(_docich_wrapper_children "$1")"
  # macOS can briefly omit a just-created asynchronous child from a `ps`
  # snapshot even after the parent is stopped. Take one delayed snapshot so
  # that child is still included before the parent is terminated.
  if [ -z "$children" ]; then
    sleep 0.05
    children="$(_docich_wrapper_children "$1")"
  fi
  for child in $children; do
    (_docich_wrapper_stop_tree "$child")
  done

  # Resume only for the graceful TERM opportunity. If the process ignores
  # TERM, the bounded wait below falls through to KILL while no child can be
  # spawned behind it.
  kill -TERM "$1" 2>/dev/null || true
  kill -CONT "$1" 2>/dev/null || true
  waited=0
  while _docich_wrapper_running "$1" && [ "$waited" -lt 10 ]; do
    sleep 0.1
    waited=$((waited + 1))
  done
  if _docich_wrapper_running "$1"; then
    kill -KILL "$1" 2>/dev/null || true
  fi
  # The driver and game are direct children of this wrapper. wait() is the
  # actual zombie-prevention step; kill alone only changes them into zombies.
  wait "$1" 2>/dev/null || true
}

# Natural one-match boundary for CLI round-boundary switching.
# The CLI adapter observes the pane for "Another game?" before it stops the
# runtime; the current match's scorelog record is already durable by the time
# callers invoke this.  Keep the prompt visible briefly in a tmux pane so the
# 0.5s boundary poll can observe it; non-tmux test runs do not need to wait.
#
# A TUI stopped by a signal can leave the tty raw (no NL -> CRNL), so a bare
# newline keeps the old column and the prompt wraps mid-word; the adapter then
# never sees it. Return to column 0 explicitly on every line.
docich_wrapper_boundary_pause() {
  if [ -n "${1:-}" ]; then
    printf '\n\rAnother game?\n\rScore: %s\n\r' "$1"
  else
    printf '\n\rAnother game?\n\r'
  fi
  pause="${DOCICH_ROUND_BOUNDARY_PAUSE:-}"
  if [ -z "$pause" ]; then
    if [ -n "${TMUX_PANE:-}" ]; then
      pause=2
    else
      pause=0
    fi
  fi
  case "$pause" in
    ''|*[!0-9]*) pause=0 ;;
  esac
  if [ "$pause" -gt 0 ]; then
    sleep "$pause"
  fi
  return 0
}

# Clear a completed match boundary only when another match is about to start.
# Keeping the final match's boundary visible lets the corner monitor observe
# the terminal result after the wrapper stops; clearing before the next match
# prevents the CLI adapter from mistaking a stale prompt for a new boundary.
docich_wrapper_clear_boundary() {
  printf '\033[2J\033[H'
}

docich_wrapper_run_with_driver() {
  driver_pid="$1"
  shift
  game_pid=0
  cleanup_done=0

  docich_wrapper_cleanup() {
    [ "$cleanup_done" -eq 0 ] || return 0
    cleanup_done=1
    _docich_wrapper_stop_tree "$driver_pid"
    _docich_wrapper_stop_tree "$game_pid"
  }

  docich_wrapper_signal() {
    signal_name="$1"
    docich_wrapper_cleanup
    trap - HUP INT TERM
    if [ "$signal_name" = "INT" ]; then
      exit 130
    fi
    exit 143
  }

  trap 'docich_wrapper_signal HUP' HUP
  trap 'docich_wrapper_signal INT' INT
  trap 'docich_wrapper_signal TERM' TERM

  # POSIX sh connects an asynchronous command's stdin to /dev/null when job
  # control is disabled unless that command has an explicit stdin redirection.
  # These games are interactive terminal programs, so preserve the wrapper's
  # tmux pane stdin explicitly while still keeping the game PID trackable.
  exec 9<&0
  "$@" <&9 9<&- &
  game_pid=$!
  exec 9<&-
  wait "$game_pid"
  rc=$?
  trap - HUP INT TERM
  docich_wrapper_cleanup
  return "$rc"
}

# Optional local record outbox. Disabled for standalone/evaluation wrappers.
docich_wrapper_record_clip() {
  [ "${DOCICH_RECORD_CLIPS:-0}" = "1" ] || return 0
  [ -z "${DOCICH_MOON_BUGGY_AB_STATE:-}" ] || return 0
  PYTHONPATH="$SCRIPT_DIR/../../src${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -m docich.record_clips score --game "$1" --value "$2" \
      --sequence "${matches:-0}" >/dev/null 2>&1 || true
}

docich_wrapper_seed_clips() {
  [ "${DOCICH_RECORD_CLIPS:-0}" = "1" ] || return 0
  [ -z "${DOCICH_MOON_BUGGY_AB_STATE:-}" ] || return 0
  PYTHONPATH="$SCRIPT_DIR/../../src${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -m docich.record_clips seed-score --game "$1" --scorelog "$SCORELOG" \
      >/dev/null 2>&1 || true
}
