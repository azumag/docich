#!/bin/sh
# GNU Robots match loop for docich: keeps the game pane alive across matches.
#
# The game process exits at each match end (program finished / robot died),
# so this wrapper restarts it up to GNUROBOTS_MAX_MATCHES.  The resolver
# script is re-read at every match start: the improvement loop can hot-swap
# the script file between matches without touching the pane.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
. "$SCRIPT_DIR/../cli-wrappers/_run_with_driver.sh"

GNUROBOTS_BIN="${GNUROBOTS_BIN:-/usr/local/bin/gnurobots}"
MAP="${GNUROBOTS_MAP:-/usr/local/share/gnurobots/maps/small.map}"
# 各試合終了時にゲーム本体が最終スコアを追記するスコアログ (スコア統計パネル用)。
export GNUROBOTS_SCORELOG="${GNUROBOTS_SCORELOG:-${DOCICH_STATE_DIR:-/home/ubuntu/docich/run-soren-live}/scores/gnurobots.jsonl}"
mkdir -p "$(dirname "$GNUROBOTS_SCORELOG")" 2>/dev/null || true
SCRIPT="${GNUROBOTS_SCRIPT:-${GNUROBOTS_RESOLVER:-/usr/local/share/gnurobots/resolver.scm}}"
MAX_MATCHES="${GNUROBOTS_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
RESTART_DELAY="${GNUROBOTS_RESTART_DELAY:-2}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "GNUROBOTS_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$RESTART_DELAY" in
  ''|*[!0-9]*) echo "GNUROBOTS_RESTART_DELAY must be a non-negative integer" >&2; exit 2 ;;
esac

game_pid=0
cleanup() {
  _docich_wrapper_stop_tree "$game_pid"
}
trap 'cleanup; exit 143' HUP INT TERM

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  # Preserve the tmux pane stdin explicitly (see _run_with_driver.sh).
  exec 9<&0
  "$GNUROBOTS_BIN" -f "$MAP" "$SCRIPT" <&9 9<&- &
  game_pid=$!
  exec 9<&-
  wait "$game_pid" 2>/dev/null || true
  game_pid=0
  docich_wrapper_boundary_pause
  matches=$((matches + 1))
  [ "$matches" -lt "$MAX_MATCHES" ] || break
  docich_wrapper_clear_boundary
  sleep "$RESTART_DELAY" &
  game_pid=$!
  wait "$game_pid" 2>/dev/null || true
  game_pid=0
done
trap - HUP INT TERM
exit 0
