#!/usr/bin/env bash
set -euo pipefail

# Reviewed, bounded restart of the resident Soren deadline monitor.
# The production root is fixed; --root exists only for repository tests.
# TERM is intentional: the supervisor owns respawn, while the resident Python
# process cannot pick up projected code merely because the file changed.

root="/home/ubuntu/soren"
if [[ "${1:-}" == "--root" ]]; then
  [[ $# -eq 2 ]]
  root="$2"
  shift 2
fi
[[ $# -eq 0 ]]

pid_file="$root/tmp/state/deadline_monitor.pid"
pause_file="$root/tmp/state/deadline_monitor.paused"

read_pid() {
  local pid=""
  [[ -r "$pid_file" ]] || return 1
  pid="$(tr -d '[:space:]' < "$pid_file")"
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  printf '%s\n' "$pid"
}

is_live_pid() {
  local pid="$1" stat="" state=""
  kill -0 "$pid" 2>/dev/null || return 1
  if IFS= read -r stat < "/proc/$pid/stat" 2>/dev/null; then
    state="${stat##*) }"
    state="${state%% *}"
    [[ "$state" == Z ]] && return 1
  fi
  return 0
}

is_deadline_monitor() {
  local pid="$1" token="" matched=1
  is_live_pid "$pid" || return 1
  [[ -r "/proc/$pid/cmdline" ]] || return 1
  while IFS= read -r -d '' token; do
    case "$token" in
      *workers/deadline_monitor.sh*|*deadline_misplacement_monitor.py*)
        matched=0
        break
        ;;
    esac
  done < "/proc/$pid/cmdline"
  [[ "$matched" -eq 0 ]]
}

if [[ -e "$pause_file" ]]; then
  echo "skip: deadline_monitor is intentionally paused" >&2
  exit 0
fi

if ! old_pid="$(read_pid)" || ! is_live_pid "$old_pid"; then
  echo "skip: deadline_monitor has no live recorded PID" >&2
  exit 0
fi

if ! is_deadline_monitor "$old_pid"; then
  echo "deadline_monitor: recorded PID is alive but is not the reviewed worker" >&2
  exit 10
fi

kill -TERM "$old_pid" 2>/dev/null || {
  echo "deadline_monitor: TERM failed for recorded PID" >&2
  exit 10
}

for _ in $(seq 1 40); do
  is_live_pid "$old_pid" || break
  sleep 0.25
done
if is_live_pid "$old_pid"; then
  echo "deadline_monitor: TERM delivered; still winding down after bounded wait" >&2
  exit 0
fi

for _ in $(seq 1 80); do
  new_pid="$(read_pid 2>/dev/null || true)"
  if [[ -n "$new_pid" && "$new_pid" != "$old_pid" ]] && is_deadline_monitor "$new_pid"; then
    echo "deadline_monitor: replaced recorded PID" >&2
    exit 0
  fi
  sleep 0.25
done

echo "deadline_monitor: no live reviewed replacement appeared within bounded wait" >&2
exit 12
