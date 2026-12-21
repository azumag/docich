#!/bin/sh
# Match loop for docich's self-contained Python text games.
#
# Each game script plays one match in auto-play mode and appends its final
# score to the scorelog.  This wrapper restarts it up to DOCICH_TARGET_MATCHES
# and tears the child tree down on TERM/HUP/INT.
GAME="${1:-}"
case "$GAME" in
  twenty48|minesweeper|sokoban|connect4) SCRIPT="$GAME.py" ;;
  *) echo "usage: selfplay_docich.sh <twenty48|minesweeper|sokoban|connect4>" >&2; exit 2 ;;
esac
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${DOCICH_SELFPLAY_SCORELOG:-}" ]; then
  SCORELOG="$DOCICH_SELFPLAY_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/$GAME.jsonl"
else
  SCORELOG="$ROOT/run/scores/$GAME.jsonl"
fi
MAX_MATCHES="${DOCICH_SELFPLAY_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
RESTART_DELAY="${DOCICH_SELFPLAY_RESTART_DELAY:-1}"
PYTHON="${DOCICH_PYTHON:-python3}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "DOCICH_SELFPLAY_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$RESTART_DELAY" in
  ''|*[!0-9]*) echo "DOCICH_SELFPLAY_RESTART_DELAY must be a non-negative integer" >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$SCORELOG")" 2>/dev/null || true

game_pid=0
cleanup() {
  _docich_wrapper_stop_tree "$game_pid"
}
trap 'cleanup; exit 143' HUP INT TERM

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  # Preserve the tmux pane stdin explicitly (see _run_with_driver.sh).
  exec 9<&0
  "$PYTHON" "$ROOT/games/text-games/$SCRIPT" --auto --scorelog "$SCORELOG" <&9 9<&- &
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
