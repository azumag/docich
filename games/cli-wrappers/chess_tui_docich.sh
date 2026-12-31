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
# Three "+" key presses raise chess-tui from 1x to 2.5x.  Twenty autoplay
# seconds therefore cover the longest bundled game (47 plies, needing 18.8s)
# while leaving a short final-position pause instead of cutting off the mate.
SCENE_SECONDS="${CHESS_TUI_SCENE_SECONDS:-20}"
PGN_DIR="${CHESS_TUI_PGN_DIR:-$ROOT/games/chess-tui/pgn}"
PANE="${TMUX_PANE:-}"

case "$MAX_MATCHES" in
  ''|*[!0-9]*|0*) echo "CHESS_TUI_MAX_MATCHES must be a positive integer" >&2; exit 2 ;;
esac
case "$SCENE_SECONDS" in
  ''|*[!0-9]*|0*) echo "CHESS_TUI_SCENE_SECONDS must be a positive integer" >&2; exit 2 ;;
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
  printf '{"ts":%s,"game":"chess-tui","score":0,"source":"wrapper"}\n' "$(date +%s)" >>"$SCORELOG" 2>/dev/null || true
}

matches=0
while [ "$matches" -lt "$MAX_MATCHES" ]; do
  # Canonical attacking games are better broadcast material than the former
  # two-to-seven-move trap miniatures: they still finish inside one scene, but
  # develop, sacrifice and mate in front of the viewer instead of spending most
  # of the scene on a static final board.  Ply counts are 33/45/47, matching
  # the twenty-second 2.5x budget above.
  case $((matches % 3)) in
    0) PGN="$PGN_DIR/opera_game.pgn" ;;
    1) PGN="$PGN_DIR/immortal_game.pgn" ;;
    *) PGN="$PGN_DIR/evergreen_game.pgn" ;;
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
    tmux send-keys -t "$PANE" -l "+" 2>/dev/null || true
    tmux send-keys -t "$PANE" -l "+" 2>/dev/null || true
    tmux send-keys -t "$PANE" -l "+" 2>/dev/null || true
  fi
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
