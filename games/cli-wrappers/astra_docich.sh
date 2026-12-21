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

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "ASTRA_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "ASTRA_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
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
  printf '{"ts":%s,"game":"astra","score":0,"source":"wrapper"}\n' "$(date +%s)" >>"$SCORELOG" 2>/dev/null || true
}

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  case $((matches % 3)) in
    0) SEED="5" ;;
    1) SEED="42" ;;
    *) SEED="101" ;;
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
