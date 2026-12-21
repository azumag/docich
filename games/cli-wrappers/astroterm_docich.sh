#!/bin/sh
# astroterm scene loop for docich: auto-animates the terminal star map.
#
# astroterm is an interactive planetarium; for the broadcast corner this
# wrapper runs it with the fast animated sky view for ASTROTERM_SCENE_SECONDS
# and then moves to the next location, up to DOCICH_TARGET_MATCHES scenes.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${ASTROTERM_SCORELOG:-}" ]; then
  SCORELOG="$ASTROTERM_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/astroterm.jsonl"
else
  SCORELOG="$ROOT/run/scores/astroterm.jsonl"
fi
ASTROTERM_BIN="${ASTROTERM_BIN:-astroterm}"
MAX_MATCHES="${ASTROTERM_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
SCENE_SECONDS="${ASTROTERM_SCENE_SECONDS:-15}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "ASTROTERM_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "ASTROTERM_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$SCORELOG")" 2>/dev/null || true

game_pid=0
sleep_pid=0
cleanup() {
  _docich_wrapper_stop_tree "$game_pid"
  _docich_wrapper_stop_tree "$sleep_pid"
}
trap 'cleanup; exit 143' HUP INT TERM

record_scene() {
  mkdir -p "$(dirname "$SCORELOG")" 2>/dev/null || true
  printf '{"ts":%s,"game":"astroterm","score":0,"source":"wrapper"}\n' "$(date +%s)" >>"$SCORELOG" 2>/dev/null || true
}

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  case $((matches % 6)) in
    0) LAT="35.6762"; LON="139.6503" ;;   # Tokyo
    1) LAT="1.3521";  LON="103.8198" ;;   # Singapore
    2) LAT="-33.8688"; LON="151.2093" ;;  # Sydney
    3) LAT="51.5074"; LON="-0.1278" ;;    # London
    4) LAT="40.7128"; LON="-74.0060" ;;   # New York
    *) LAT="30.0444"; LON="31.2357" ;;    # Cairo
  esac
  # Preserve the tmux pane stdin explicitly (see _run_with_driver.sh).
  exec 9<&0
  "$ASTROTERM_BIN" --color --constellations --grid --unicode \
    --speed 10000 --fps 64 --latitude "$LAT" --longitude "$LON" <&9 9<&- &
  game_pid=$!
  exec 9<&-
  sleep "$SCENE_SECONDS" &
  sleep_pid=$!
  wait "$sleep_pid" 2>/dev/null || true
  sleep_pid=0
  _docich_wrapper_stop_tree "$game_pid"
  game_pid=0
  record_scene
  docich_wrapper_boundary_pause 0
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
