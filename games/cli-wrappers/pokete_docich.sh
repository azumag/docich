#!/bin/sh
# Pokete scene loop for docich: runs the installed pokete package through the
# external auto-player and records one score per match.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${POKETE_SCORELOG:-}" ]; then
  SCORELOG="$POKETE_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/pokete.jsonl"
else
  SCORELOG="$ROOT/run/scores/pokete.jsonl"
fi
POKETE_BIN="${POKETE_BIN:-pokete}"
MAX_MATCHES="${POKETE_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
# Pokete's throw/attack animations make one battle round take several seconds.
# The old three independent 15s scenes repeatedly reset the same save before a
# battle could resolve.  A 55s scene gives the meadow encounter enough time to
# reach a result; the live rotation configures one such scene for Pokete.
SCENE_SECONDS="${POKETE_SCENE_SECONDS:-55}"
PYTHON="${DOCICH_PYTHON:-python3}"
# The save directory is long-lived progression, not a per-scene fixture.  The
# driver keeps XP/HP/AP/money/inventory across invocations and only normalizes
# the next starting coordinate back into the meadow, so the broadcast still
# begins near wild encounters after a faint or a map transition.
SAVE_DIR="${POKETE_SAVE_DIR:-${DOCICH_STATE_DIR:-$ROOT/run}/pokete_save}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "POKETE_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "POKETE_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$SCORELOG")" "$SAVE_DIR" 2>/dev/null || true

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
  "$PYTHON" "$ROOT/games/pokete_auto.py" \
    --bin "$POKETE_BIN" --save-dir "$SAVE_DIR" \
    --scene-seconds "$SCENE_SECONDS" --scorelog "$SCORELOG" \
    <&9 9<&- &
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
