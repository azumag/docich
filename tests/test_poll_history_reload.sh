#!/bin/bash
# reload で config.sh を読み直しても、アンケート結果が polls.jsonl に残ること。
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
SRC="$ROOT/scripts/twitch/poll_worker.sh"

{
	# 本物のファイル変数と関数だけを取り出す (メインループは動かさない)。
	grep -E '^[A-Z_]+_FILE=' "$SRC"
	sed -n '/^_reload_runtime()/,/^}/p' "$SRC"
	sed -n '/^_deliver_ready_commentary()/,/^}/p' "$SRC"
} >"$TMP/functions.sh"

cd "$TMP" || exit 1
mkdir -p tmp/state tmp/history game_history
# reload で読まれる共通ライブラリがゲーム履歴の HISTORY_FILE を再代入しても、
# poll_worker 側の保存先変数が上書きされないことを確認する。
cat >eloop_lib.sh <<'EOF'
HISTORY_DIR=tmp/history
HISTORY_FILE=game_history/latest.jsonl
EOF

unset TWITCH_POLL_STATE_FILE TWITCH_POLL_HISTORY_FILE
WORKER_NAME=poll_worker
_log() { :; }
enqueue_chat_message() { printf '%s\n' "$1" >>chat.log; }
enqueue_audio_text() { printf '%s\n' "$1" >>audio.log; }
_schedule_after() { :; }
# shellcheck source=/dev/null
. ./functions.sh

cat >"$STATE_FILE" <<'JSON'
{"phase":"commentary_ready","commentary":"結果です。","poll_kind":"interval","plan_sequence":4,
 "choice_values":[-5,0,5],
 "final_poll":{"title":"コーナーの間隔は？","choices":[{"title":"5分短く","votes":2},{"title":"今のまま","votes":0},{"title":"5分長く","votes":0}]}}
JSON

_RELOAD_REQUESTED=1
_reload_runtime
_deliver_ready_commentary || { echo "not ok - 結果の配信に失敗"; exit 1; }

# 読み上げはチャット投稿のコメント読みに任せる。直接登録すると二度読まれる。
[ ! -e audio.log ] || { echo "not ok - 結果を読み上げキューへ直接登録した"; exit 1; }
[ "$(cat chat.log)" = "アンケート結果：「コーナーの間隔は？」結果です。" ] || { echo "not ok - 結果のチャット投稿が不正: $(cat chat.log)"; exit 1; }
[ ! -e game_history/latest.jsonl ] || { echo "not ok - ゲーム履歴へ書き込んだ"; exit 1; }
python3 - tmp/history/polls.jsonl <<'PY' || { echo "not ok - polls.jsonl の記録が不正"; exit 1; }
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8")]
assert len(rows) == 1
assert rows[0]["kind"] == "interval" and rows[0]["plan_sequence"] == 4
assert rows[0]["choice_values"] == [-5, 0, 5]
PY
echo "ok - reload 後も polls.jsonl に計画番号付きで残る"
