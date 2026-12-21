#!/bin/sh
# Hunt the Wumpus match loop for docich: drives the real wumpus binary with
# the tracked auto-player and records one score per match.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${WUMPUS_SCORELOG:-}" ]; then
  SCORELOG="$WUMPUS_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/wumpus.jsonl"
else
  SCORELOG="$ROOT/run/scores/wumpus.jsonl"
fi
WUMPUS_BIN="${WUMPUS_BIN:-wumpus}"
MAX_MATCHES="${WUMPUS_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
PYTHON="${DOCICH_PYTHON:-python3}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "WUMPUS_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$SCORELOG")" 2>/dev/null || true

game_pid=0
sleep_pid=0
cleanup() {
  _docich_wrapper_stop_tree "$game_pid"
  _docich_wrapper_stop_tree "$sleep_pid"
}
trap 'cleanup; exit 143' HUP INT TERM

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  exec 9<&0
  "$PYTHON" "$ROOT/games/wumpus_auto.py" --bin "$WUMPUS_BIN" --scorelog "$SCORELOG" <&9 9<&- &
  game_pid=$!
  exec 9<&-
  wait "$game_pid" 2>/dev/null || true
  game_pid=0
  docich_wrapper_boundary_pause
  matches=$((matches + 1))
  [ "$matches" -lt "$MAX_MATCHES" ] || break
  docich_wrapper_clear_boundary
  sleep 1 &
  sleep_pid=$!
  wait "$sleep_pid" 2>/dev/null || true
  sleep_pid=0
done
trap - HUP INT TERM
exit 0
