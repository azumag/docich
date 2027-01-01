#!/bin/sh
# chess-tui scene loop for docich: auto-plays bundled famous-game PGNs.
#
# chess-tui's PGN viewer (--pgn) supports Space to toggle auto-play and +/- to
# adjust speed.  This wrapper opens one bundled PGN at a time, enables
# auto-play, lets it run for CHESS_TUI_SCENE_SECONDS, then stops the child tree
# and moves to the next scene up to DOCICH_TARGET_MATCHES.
SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd "$SCRIPT_DIR/../.." && pwd)
. "$SCRIPT_DIR/_run_with_driver.sh"

if [ -n "${CHESS_TUI_SCORELOG:-}" ]; then
  SCORELOG="$CHESS_TUI_SCORELOG"
elif [ -n "${DOCICH_STATE_DIR:-}" ]; then
  SCORELOG="$DOCICH_STATE_DIR/scores/chess-tui.jsonl"
else
  SCORELOG="$ROOT/run/scores/chess-tui.jsonl"
fi
CHESS_TUI_BIN="${CHESS_TUI_BIN:-chess-tui}"
MAX_MATCHES="${CHESS_TUI_MAX_MATCHES:-${DOCICH_TARGET_MATCHES:-3}}"
# Three "+" key presses raise chess-tui from 1x to 2.5x; six reach its 4x
# maximum.  The original three games fit the scene at 2.5x, while the two longer
# attacks use 4x so they also finish inside twenty seconds instead of being cut
# before the decisive attack or resignation.
SCENE_SECONDS="${CHESS_TUI_SCENE_SECONDS:-20}"
PGN_DIR="${CHESS_TUI_PGN_DIR:-$ROOT/games/chess-tui/pgn}"
STATE_DIR="${DOCICH_STATE_DIR:-$ROOT/run}"
ROTATION_FILE="$STATE_DIR/chess_tui_pgn_rotation"
PANE="${TMUX_PANE:-}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "CHESS_TUI_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "CHESS_TUI_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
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
  printf '{"ts":%s,"game":"chess-tui","score":0,"source":"wrapper"}\n' "$(date +%s)" >>"$SCORELOG" 2>/dev/null || true
}

# A normal corner firing shows only three scenes.  Persist the tour position so
# later firings reach all five canonical games instead of repeating the first
# three forever.  Corruption only resets the tour because the file has no
# gameplay or security meaning.
start_index=0
if [ -r "$ROTATION_FILE" ]; then
  IFS= read -r saved_index <"$ROTATION_FILE" || saved_index=""
  case "$saved_index" in
    0|[1-4]) start_index="$saved_index" ;;
  esac
fi

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  # Canonical attacking games are better broadcast material than the former
  # two-to-seven-move trap miniatures: they still finish inside one scene, but
  # develop, sacrifice and decide the game in front of the viewer instead of
  # spending most of the scene on a static final board.  Ply counts are
  # 33/45/47/65/75; the first three use the established 2.5x timing and the
  # longer two use 4x.
  case $(( (start_index + matches) % 5 )) in
    0) PGN="$PGN_DIR/opera_game.pgn"; SPEED_UPS=3 ;;
    1) PGN="$PGN_DIR/immortal_game.pgn"; SPEED_UPS=3 ;;
    2) PGN="$PGN_DIR/evergreen_game.pgn"; SPEED_UPS=3 ;;
    3) PGN="$PGN_DIR/zukertort_immortal.pgn"; SPEED_UPS=6 ;;
    *) PGN="$PGN_DIR/lasker_bauer.pgn"; SPEED_UPS=6 ;;
  esac
  # Preserve the tmux pane stdin explicitly (see _run_with_driver.sh).
  exec 9<&0
  "$CHESS_TUI_BIN" --pgn "$PGN" --no-sound --skin ASCII <&9 9<&- &
  game_pid=$!
  exec 9<&-
  # Let the TUI draw once, then start PGN auto-play and increase its speed.
  sleep 1 &
  sleep_pid=$!
  wait "$sleep_pid" 2>/dev/null || true
  sleep_pid=0
  if [ -n "$PANE" ]; then
    tmux send-keys -t "$PANE" Space 2>/dev/null || true
    speed_index=0
    while [ "$speed_index" -lt "$SPEED_UPS" ]; do
      tmux send-keys -t "$PANE" -l "+" 2>/dev/null || true
      speed_index=$((speed_index + 1))
    done
  fi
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
  # boundary; otherwise every terminated firing restarts from the same game even
  # though it already consumed broadcast time.
  save_rotation $(( (start_index + matches) % 5 ))
  docich_wrapper_boundary_pause 0
  [ "$matches" -lt "$MAX_MATCHES" ] || break
  docich_wrapper_clear_boundary
  sleep 1 &
  sleep_pid=$!
  wait "$sleep_pid" 2>/dev/null || true
  sleep_pid=0
done

save_rotation $(( (start_index + matches) % 5 ))
trap - HUP INT TERM
exit 0
