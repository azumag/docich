#!/bin/sh
# awkaster match loop for docich: runs the vendored AWK raycasting game in
# auto-play mode and records each match score.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${AWKASTER_SCORELOG:-}" ]; then
  SCORELOG="$AWKASTER_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/awkaster.jsonl"
else
  SCORELOG="$ROOT/run/scores/awkaster.jsonl"
fi
GAWK_BIN="${GAWK_BIN:-gawk}"
AWKASTER_AWK="${AWKASTER_AWK:-$ROOT/games/awkaster/awkaster.awk}"
MAX_MATCHES="${AWKASTER_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "AWKASTER_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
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
  AWKASTER_AUTO=1 AWKASTER_SCORELOG="$SCORELOG" \
    "$GAWK_BIN" -f "$AWKASTER_AWK" &
  game_pid=$!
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
