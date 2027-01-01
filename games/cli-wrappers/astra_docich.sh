#!/bin/sh
# Astra 3D scene loop for docich: runs the autonomous city tour (--demo)
# for ASTRA_SCENE_SECONDS per city seed and records one score per scene.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${ASTRA_SCORELOG:-}" ]; then
  SCORELOG="$ASTRA_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/astra.jsonl"
else
  SCORELOG="$ROOT/run/scores/astra.jsonl"
fi
ASTRA_MAIN="${ASTRA_MAIN:-$ROOT/games/astra/main.py}"
PYTHON="${DOCICH_PYTHON:-python3}"
MAX_MATCHES="${ASTRA_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
SCENE_SECONDS="${ASTRA_SCENE_SECONDS:-20}"
STATE_DIR="${DOCICH_STATE_DIR:-$ROOT/run}"
ROTATION_FILE="$STATE_DIR/astra_city_rotation"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "ASTRA_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "ASTRA_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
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
  printf '{"ts":%s,"game":"astra","score":0,"source":"wrapper"}\n' "$(date +%s)" >>"$SCORELOG" 2>/dev/null || true
}

# A firing normally contains three scenes.  With only the original three seeds
# every firing therefore repeated the same three procedurally generated cities.
# Twelve seeds plus a persisted tour offset spread later firings over distinct
# city layouts while preserving the established first set for continuity.  The
# counter is non-gameplay state: a corrupt or missing value simply restarts at
# the first city rather than blocking the corner.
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
    0) SEED="5" ;;
    1) SEED="42" ;;
    2) SEED="101" ;;
    3) SEED="7" ;;
    4) SEED="23" ;;
    5) SEED="256" ;;
    6) SEED="11" ;;
    7) SEED="19" ;;
    8) SEED="37" ;;
    9) SEED="73" ;;
    10) SEED="89" ;;
    *) SEED="127" ;;
  esac
  # Preserve the tmux pane stdin explicitly (see _run_with_driver.sh).
  exec 9<&0
  "$PYTHON" "$ASTRA_MAIN" --demo --seed "$SEED" --fps 15 \
    --width 80 --height 24 <&9 9<&- &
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
