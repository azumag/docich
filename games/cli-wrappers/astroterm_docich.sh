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
STATE_DIR="${DOCICH_STATE_DIR:-$ROOT/run}"
ROTATION_FILE="$STATE_DIR/astroterm_location_rotation"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "ASTROTERM_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "ASTROTERM_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$SCORELOG")" "$STATE_DIR" 2>/dev/null || true

game_pid=0
sleep_pid=0
cleanup() {
  _docich_wrapper_stop_tree "$game_pid"
  _docich_wrapper_stop_tree "$sleep_pid"
}
trap 'cleanup; exit 143' HUP INT TERM

save_rotation() {
  next_index="$1"
  rotation_tmp="$ROTATION_FILE.$$"
  if printf '%s\n' "$next_index" >"$rotation_tmp" 2>/dev/null; then
    mv -f "$rotation_tmp" "$ROTATION_FILE" 2>/dev/null || rm -f "$rotation_tmp" 2>/dev/null
  else
    rm -f "$rotation_tmp" 2>/dev/null || true
  fi
}

record_scene() {
  mkdir -p "$(dirname "$SCORELOG")" "$STATE_DIR" 2>/dev/null || true
  printf '{"ts":%s,"game":"astroterm","score":0,"source":"wrapper"}\n' "$(date +%s)" >>"$SCORELOG" 2>/dev/null || true
}

# The normal corner shows only three scenes, while twelve locations are configured.
# Without a persisted offset every firing repeated the same first three and most
# of the planetarium tour was unreachable.  Keep one tiny counter
# in the state directory; corruption only resets the tour because the file has
# no gameplay or security meaning.  The list itself interleaves hemispheres and
# continents so both halves of the cycle are geographically varied.
start_index=0
if [ -r "$ROTATION_FILE" ]; then
  IFS= read -r saved_index <"$ROTATION_FILE" || saved_index=""
  case "$saved_index" in
    0|[1-9]|1[01]) start_index="$saved_index" ;;
  esac
fi

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  case $(( (start_index + matches) % 12 )) in
    0) LAT="35.6762"; LON="139.6503" ;;    # Tokyo
    1) LAT="51.5074"; LON="-0.1278" ;;     # London
    2) LAT="-33.8688"; LON="151.2093" ;;   # Sydney
    3) LAT="1.3521";  LON="103.8198" ;;    # Singapore
    4) LAT="40.7128"; LON="-74.0060" ;;    # New York
    5) LAT="30.0444"; LON="31.2357" ;;     # Cairo
    6) LAT="-22.9068"; LON="-43.1729" ;;   # Rio de Janeiro
    7) LAT="64.1466"; LON="-21.9426" ;;    # Reykjavik
    8) LAT="-1.2921"; LON="36.8219" ;;     # Nairobi
    9) LAT="21.3099"; LON="-157.8581" ;;   # Honolulu
    10) LAT="-33.9249"; LON="18.4241" ;;   # Cape Town
    *) LAT="19.4326"; LON="-99.1332" ;;    # Mexico City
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
  matches=$((matches + 1))
  # A scene is complete here even when the broad corner is interrupted before
  # the outer loop reaches its normal exit.  Persist the tour position at this
  # boundary; otherwise every terminated firing restarts from the same city or
  # sky location even though it already consumed broadcast time.
  save_rotation $(( (start_index + matches) % 12 ))
  docich_wrapper_boundary_pause 0
  [ "$matches" -lt "$MAX_MATCHES" ] || break
  docich_wrapper_clear_boundary
  sleep 1 &
  sleep_pid=$!
  wait "$sleep_pid" 2>/dev/null || true
  sleep_pid=0
done

save_rotation $(( (start_index + matches) % 12 ))
trap - HUP INT TERM
exit 0
