#!/usr/bin/env bash
set -euo pipefail

# restart_soren_overlay_watchers.sh - reviewed status-overlay watcher restart
#
# Exit contract:
#   0      success, or inert because the feature flag is disabled
#   11-15  unified soren_overlay_watch failure
#   21-25  legacy status_overlay_watch failure
#   31-35  legacy show_status_overlay_watch failure
#
# The final digit is the failure phase:
#   1  recorded live PID is not the reviewed watcher
#   2  TERM of the reviewed watcher failed
#   3  no live reviewed replacement appeared within the bounded wait
#   4  the old watcher PID stayed live beyond the bounded wait
#   5  no fresh render with the expected marker appeared
#
# All watchers are attempted even after a failure. The exit code is the first
# failure so the public gateway exit_code remains stable and machine-readable
# without exposing paths, PIDs, cmdlines, or log text.

root="/home/ubuntu/soren"
if [[ "${1:-}" == "--root" ]]; then
  [[ $# -eq 2 ]]
  root="$2"
  shift 2
fi
[[ $# -eq 0 ]]

env_file="$root/.env"
[[ -f "$env_file" ]]
set -a
# shellcheck disable=SC1090
. "$env_file"
set +a

if [[ "${SOREN_STATUS_OVERLAY_WATCHERS_ENABLED:-0}" != "1" ]]; then
  exit 0
fi

declare -a names scripts outputs markers
layout_unified=0
if [[ "${SOREN_UNIFIED_OVERLAY_ENABLED:-0}" == "1" ]]; then
  layout_unified=1
  names=("soren_overlay_watch")
  scripts=("generate_soren_overlay.sh")
  outputs=("tmp/state/soren_overlay.html")
  markers=("SOREN CONTROL DECK")
else
  names=("status_overlay_watch" "show_status_overlay_watch")
  scripts=("generate_status_overlay.sh" "generate_show_status_overlay.sh")
  outputs=("tmp/state/status_overlay.html" "tmp/state/show_status_overlay.html")
  markers=("GAME PERFORMANCE" "OPS HEALTH")
fi

# Read /proc/<pid>/stat without forking. Bash cannot split on the closing paren
# with a glob, so strip through the last ") " and take the first field.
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

read_pid() {
  local file="$1" pid=""
  [[ -r "$file" ]] || return 1
  pid="$(tr -d '[:space:]' < "$file")"
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  printf '%s\n' "$pid"
}

matches_script() {
  local pid="$1" script="$2" cmdline=""
  is_live_pid "$pid" || return 1
  [[ -r "/proc/$pid/cmdline" ]] || return 1
  cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  [[ "$cmdline" == *"$script watch"* ]]
}

restart_watcher() {
  local i="$1" name script output marker pid_file old_pid new_pid candidate rendered before_render old_needs_exit old_exited
  name="${names[$i]}"
  script="${scripts[$i]}"
  output="$root/${outputs[$i]}"
  marker="${markers[$i]}"
  pid_file="$root/tmp/state/$name.pid"

  before_render="$(stat -c '%y:%i' "$output" 2>/dev/null || true)"
  old_pid="$(read_pid "$pid_file" 2>/dev/null || true)"
  old_needs_exit=0

  # Only the reviewed overlay watch loop is replaced. start_all.sh remains the
  # sole owner of respawn and launches the newly deployed script.
  if [[ -n "$old_pid" ]] && is_live_pid "$old_pid"; then
    # A live PID with a different identity must never be killed.
    matches_script "$old_pid" "$script" || return 1
    # The watched process can exit between the identity check and TERM. That
    # race is already the desired end state; only a still-live unsignalled
    # process is a TERM failure.
    if ! kill -TERM "$old_pid"; then
      is_live_pid "$old_pid" && return 2
    else
      old_needs_exit=1
    fi
  fi

  # A graceful watcher can remain live briefly after TERM while shell traps or
  # child processes exit. Wait for the old PID before accepting a replacement;
  # otherwise a fast supervisor respawn is misclassified as a duplicate.
  if [[ "$old_needs_exit" -eq 1 ]]; then
    old_exited=0
    for _ in $(seq 1 80); do
      if ! is_live_pid "$old_pid"; then
        old_exited=1
        break
      fi
      sleep 0.25
    done
    [[ "$old_exited" -eq 1 ]] || return 4
  fi

  new_pid=""
  for _ in $(seq 1 160); do
    sleep 0.25
    candidate="$(read_pid "$pid_file" 2>/dev/null || true)"
    if [[ -n "$candidate" && "$candidate" != "$old_pid" ]] && matches_script "$candidate" "$script"; then
      new_pid="$candidate"
      break
    fi
  done
  [[ -n "$new_pid" ]] || return 3

  # Do not accept process replacement alone: require one fresh render from the
  # new layout so OBS/browser sources cannot keep showing the old terminal UI.
  rendered=0
  for _ in $(seq 1 80); do
    sleep 0.25
    if [[ -r "$output" ]] \
      && [[ "$(stat -c '%y:%i' "$output" 2>/dev/null || true)" != "$before_render" ]] \
      && grep -Fq "$marker" "$output"; then
      rendered=1
      break
    fi
  done
  [[ "$rendered" -eq 1 ]] || return 5
  return 0
}

# Attempt both standalone surfaces even if one watcher cannot be replaced.
first_failure=0
for i in "${!names[@]}"; do
  result=0
  if restart_watcher "$i"; then
    result=0
  else
    result=$?
  fi
  if [[ "$result" -ne 0 && "$first_failure" -eq 0 ]]; then
    if [[ "$layout_unified" -eq 1 ]]; then
      failure_base=10
    else
      failure_base=$((20 + i * 10))
    fi
    first_failure=$((failure_base + result))
  fi
done
exit "$first_failure"
