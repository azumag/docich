#!/bin/bash
# scripts/twitch/poll_worker.sh - Twitch 自動アンケートコーナー (docich#8)
#
# 起動: SOREN_ROOT=/home/ubuntu/soren ./scripts/twitch/poll_worker.sh
# 停止: touch tmp/stop  or  kill <PID>  or  Ctrl+C

set -o pipefail

_POLL_WORKER_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCICH_ROOT="${DOCICH_ROOT:-$(cd "$_POLL_WORKER_SCRIPT_DIR/../.." && pwd)}"
SOREN_ROOT="${SOREN_ROOT:-$PWD}"
if [ ! -d "$SOREN_ROOT" ]; then
	echo "[poll_worker] SOREN_ROOT がありません: $SOREN_ROOT" >&2
	exit 78
fi
cd "$SOREN_ROOT" || {
	echo "[poll_worker] SOREN_ROOT に移動できません: $SOREN_ROOT" >&2
	exit 78
}
# 相対パスで渡されても、cd 後の runtime root 参照が二重解決されないよう絶対化する。
SOREN_ROOT="$PWD"
SCRIPT_DIR="$SOREN_ROOT"

[ -f .env ] && set -a && . ./.env && set +a
if [ ! -r "$SOREN_ROOT/eloop_lib.sh" ]; then
	echo "[poll_worker] eloop_lib.sh を読めません: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
if ! source "$SOREN_ROOT/eloop_lib.sh"; then
	echo "[poll_worker] eloop_lib.sh の読込に失敗しました: $SOREN_ROOT/eloop_lib.sh" >&2
	exit 78
fi
source "$DOCICH_ROOT/lib/poll_wait.sh" 2>/dev/null || source ./lib/poll_wait.sh 2>/dev/null || docich_poll_sleep() { sleep "${1:-1}" 2>/dev/null || true; }
declare -F docich_poll_trap >/dev/null 2>&1 || docich_poll_trap() { "$@"; }

WORKER_NAME="poll_worker"
PID_FILE="tmp/state/${WORKER_NAME}.pid"
PAUSE_FILE="tmp/state/${WORKER_NAME}.paused"
STATE_FILE="${TWITCH_POLL_STATE_FILE:-tmp/state/current_poll.json}"
SCHEDULE_FILE="${TWITCH_POLL_SCHEDULE_FILE:-tmp/state/poll_schedule.json}"
# config.sh の HISTORY_FILE (ゲーム履歴) と同名にすると、reload のたびに保存先を奪われる。
POLL_HISTORY_FILE="${TWITCH_POLL_HISTORY_FILE:-tmp/history/polls.jsonl}"
PLAN_FILE="${TWITCH_POLL_PLAN_FILE:-tmp/state/corner_poll_plan.json}"
POLL_INTERVAL="${TWITCH_POLL_WORKER_INTERVAL:-10}"
_STOPPED=0
_RELOAD_REQUESTED=0

_log() { echo "[${WORKER_NAME} $(date '+%H:%M:%S')] $*"; }

_pid_alive() {
	local pid="${1:-}" err=""
	case "$pid" in ''|*[!0-9]*) return 1 ;; esac
	err=$( { kill -0 "$pid" >/dev/null; } 2>&1 ) && return 0
	case "$err" in *"operation not permitted"*|*"Operation not permitted"*) return 0 ;; esac
	return 1
}

_cleanup() {
	[ "$_STOPPED" -eq 1 ] && return
	_STOPPED=1
	local active_pid=""
	active_pid=$(cat "$PID_FILE" 2>/dev/null || true)
	[ "$active_pid" = "$$" ] && rm -f "$PID_FILE"
}
_handle_signal() { _cleanup; trap - EXIT; exit 130; }
_request_reload() { _RELOAD_REQUESTED=1; }
_reload_runtime() {
	[ "$_RELOAD_REQUESTED" -eq 1 ] || return 0
	_RELOAD_REQUESTED=0
	[ -f .env ] && set -a && . ./.env && set +a
	source ./eloop_lib.sh 2>/dev/null || true
	POLL_INTERVAL="${TWITCH_POLL_WORKER_INTERVAL:-10}"
	_log "reload complete (interval=${POLL_INTERVAL}s enabled=${TWITCH_POLLS_ENABLED:-0})"
}
trap '_cleanup' EXIT
trap 'docich_poll_trap _handle_signal' INT TERM
trap 'docich_poll_trap _request_reload' HUP USR1

if [ -f "$PAUSE_FILE" ]; then _log "paused by $PAUSE_FILE → exit"; exit 0; fi
if [ -f "$PID_FILE" ]; then
	old_pid=$(cat "$PID_FILE" 2>/dev/null || true)
	if _pid_alive "$old_pid"; then _log "ERROR: 既に起動中 (PID=$old_pid)"; exit 1; fi
	rm -f "$PID_FILE"
fi
mkdir -p "$(dirname "$PID_FILE")" "$(dirname "$POLL_HISTORY_FILE")"
echo $$ >"$PID_FILE"

_json_ok() {
	python3 -c 'import json,sys; print("1" if json.load(sys.stdin).get("ok") else "0")' 2>/dev/null
}

_json_field() {
	local path="$1"
	python3 -c 'import json,sys
d=json.load(sys.stdin)
for key in sys.argv[1].split("."):
    d=d.get(key) if isinstance(d,dict) else None
print("" if d is None else d)' "$path" 2>/dev/null
}

_next_run_at() {
	python3 - "$SCHEDULE_FILE" <<'PY' 2>/dev/null
import json, sys
try: print(int(json.load(open(sys.argv[1])).get("next_run_at", 0) or 0))
except Exception: print(0)
PY
}

_schedule_after() {
	local delay="$1" reason="${2:-scheduled}"
	python3 - "$SCHEDULE_FILE" "$delay" "$reason" <<'PY'
import json, os, sys, time
path, delay, reason = sys.argv[1:4]
data = {"next_run_at": int(time.time()) + max(1, int(delay)), "reason": reason}
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False)
os.replace(tmp, path)
PY
}

_normalize_poll_draft() {
	python3 - "$1" "$2" <<'PY'
import json, re, sys
raw, output = sys.argv[1:3]
raw = raw.strip()
raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
raw = re.sub(r"\s*```$", "", raw)
try: d = json.loads(raw)
except Exception: raise SystemExit(1)
title = " ".join(str(d.get("title", "")).split())
choices = [" ".join(str(x).split()) for x in d.get("choices", [])] if isinstance(d.get("choices"), list) else []
if not title or len(title) > 60 or not 2 <= len(choices) <= 5:
    raise SystemExit(1)
if any(not x or len(x) > 25 for x in choices) or len({x.casefold() for x in choices}) != len(choices):
    raise SystemExit(1)
with open(output, "w", encoding="utf-8") as f:
    json.dump({"title": title, "choices": choices}, f, ensure_ascii=False)
PY
}

_poll_draft_validator() {
	local tmp
	tmp=$(mktemp "tmp/.poll_validate.XXXXXXXX") || return 1
	_normalize_poll_draft "$1" "$tmp"
	local rc=$?
	rm -f "$tmp"
	return "$rc"
}

# 語彙ルールの正本 (prompts/speech_vocabulary_rule.md) をアンケート文面プロンプトへ注入する。
_append_poll_vocabulary_rule() {
	local prompt_file="$1"
	[ -n "${ELOOP_LIB_DIR:-}" ] || return 0
	[ -f "$ELOOP_LIB_DIR/prompts/speech_vocabulary_rule.md" ] || return 0
	printf '\n' >>"$prompt_file"
	cat "$ELOOP_LIB_DIR/prompts/speech_vocabulary_rule.md" >>"$prompt_file"
}

_generate_poll() {
	local prompt="" draft raw plan_info kind draft_ready create_result title
	draft=$(mktemp "tmp/.poll_draft.XXXXXXXX") || return 1
	plan_info=$(python3 - "$PLAN_FILE" "$draft" <<'PY'
import json, sys
plan_path, draft_path = sys.argv[1:3]
out = {"kind": "casual", "plan_sequence": None, "values": [], "draft_ready": False}
try:
    plan = json.load(open(plan_path, encoding="utf-8"))
except Exception:
    plan = None
if isinstance(plan, dict) and plan.get("schema") == 1 and type(plan.get("sequence")) is int:
    kind = plan.get("kind")
    sequence = plan["sequence"]
    if kind == "casual":
        out.update(kind="casual", plan_sequence=sequence)
    elif kind in ("popular", "interval"):
        title = plan.get("title")
        choices = plan.get("choices")
        values = plan.get("values")
        if (isinstance(title, str) and title.strip() and len(title) <= 60
                and isinstance(choices, list) and isinstance(values, list)
                and len(choices) == len(values) and 2 <= len(choices) <= 5
                and all(isinstance(c, str) and c.strip() and len(c) <= 25 for c in choices)
                and len(set(choices)) == len(choices)):
            with open(draft_path, "w", encoding="utf-8") as stream:
                json.dump({"title": title, "choices": choices}, stream, ensure_ascii=False)
            out.update(kind=kind, plan_sequence=sequence, values=values, draft_ready=True)
print(json.dumps(out, ensure_ascii=False))
PY
	)
	kind=$(printf '%s' "$plan_info" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("kind","casual"))' 2>/dev/null || echo casual)
	draft_ready=$(printf '%s' "$plan_info" | python3 -c 'import json,sys; print("1" if json.load(sys.stdin).get("draft_ready") else "0")' 2>/dev/null || echo 0)
	if [ "$draft_ready" != "1" ]; then
	prompt=$(mktemp "tmp/.poll_prompt.XXXXXXXX") || { rm -f "$draft"; return 1; }
	cat >"$prompt" <<'EOF'
あなたは日本語のライブ配信「ソ連ゲーム」のアンケートコーナーを作ります。ボケ強めで面白い質問を1つ作ってください。

人格: 共産主義者でソ連を愛し、資本主義や西側への皮肉をウィットとして効かせる。斜に構えた語り口で世の中を少し上から眺めるタイプ。褒めるときも素直に褒めない、けなすときも容赦しないが根底には愛がある。観察の効いたツッコミ、意外な比喩、言葉遊び、視点をずらすひねりを必ず入れる。淡白なだけは禁止。

方針:
- ボケ強め。常識的で当たり障りのない質問（例: 好きな季節は？）は禁止。選択肢のうち1〜2個は極端なボケ、妄想、ソ連・計画経済ネタ、資本主義あるある、時事パロディを入れる
- ソ連・共産主義vs資本主義・政治・時事ネタはむしろ積極的に使う。説教や押し付け、特定の政治的主張の断定、攻撃的な内容にはせず、ユーモアとして軽く扱う
- ゲーム、食べ物、日常、音楽、配信の楽しみ方などもOKだが、単なる一般常識クイズにはしない。時事や社会ネタを絡めるとより良い
- 個人情報、正解を要求する難問、配信運用の内部事情は避ける

制約:
- 質問は日本語60文字以内
- 選択肢は重複しない2〜4個、各25文字以内
- Markdownや説明を付けず、次のJSONだけを返す
{"title":"質問","choices":["選択肢1","選択肢2"]}
EOF
	_append_poll_vocabulary_rule "$prompt"
	raw=$(ai_generate_list "RADIO_POLL_QUESTION" "$prompt" "${TWITCH_POLL_AGENTS:-$RADIO_AGENTS}" "${TWITCH_POLL_AI_TIMEOUT:-120}" _poll_draft_validator) || {
		rm -f "$prompt" "$draft"
		return 1
	}
	if ! _normalize_poll_draft "$raw" "$draft"; then rm -f "$prompt" "$draft"; return 1; fi
	fi
	create_result=$(./twitch_polls.sh create "$draft")
	[ -n "$prompt" ] && rm -f "$prompt"
	rm -f "$draft"
	[ "$(printf '%s' "$create_result" | _json_ok)" = "1" ] || {
		_log "create failed: $(printf '%s' "$create_result" | _json_field error)"
		return 1
	}
	python3 - "$STATE_FILE" "$plan_info" <<'PY'
import json, os, sys
state_path, info_raw = sys.argv[1:3]
try:
    info = json.loads(info_raw)
except Exception:
    info = {}
try:
    state = json.load(open(state_path, encoding="utf-8"))
except Exception:
    state = {}
kind = info.get("kind")
sequence = info.get("plan_sequence")
values = info.get("values")
state["poll_kind"] = kind if kind in ("casual", "popular", "interval") else "casual"
state["plan_sequence"] = sequence if type(sequence) is int else None
state["choice_values"] = values if isinstance(values, list) else []
tmp = state_path + ".tmp"
with open(tmp, "w", encoding="utf-8") as stream:
    json.dump(state, stream, ensure_ascii=False)
os.replace(tmp, state_path)
PY
	title=$(printf '%s' "$create_result" | _json_field poll.title)
	_log "アンケート開始: ${title} (kind=${kind})"
	enqueue_chat_message "アンケートを始めました。「${title}」ぜひ投票してください。" "polls" 5 || true
	return 0
}

_store_commentary() {
	local commentary="$1" result_json="$2"
	python3 - "$STATE_FILE" "$commentary" "$result_json" <<'PY'
import json, os, sys
path, commentary, result_raw = sys.argv[1:4]
# sanitize surrogates from AI output
try:
    commentary = commentary.encode('utf-8', 'surrogateescape').decode('utf-8', 'ignore')
except Exception:
    commentary = commentary.encode('utf-8', errors='ignore').decode('utf-8', errors='ignore')
try: state = json.load(open(path, encoding="utf-8"))
except Exception: state = {}
state["phase"] = "commentary_ready"
state["commentary"] = commentary
try:
    poll = json.loads(result_raw).get("poll")
    if isinstance(poll, dict):
        poll["title"] = poll.get("title","").encode('utf-8', 'surrogateescape').decode('utf-8', 'ignore')
        for c in poll.get("choices", []):
            if isinstance(c, dict) and "title" in c:
                c["title"] = c["title"].encode('utf-8', 'surrogateescape').decode('utf-8', 'ignore')
    state["final_poll"] = poll
except Exception:
    state["final_poll"] = None
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f: json.dump(state, f, ensure_ascii=False)
os.replace(tmp, path)
PY
}

_poll_result_comment_validator() {
	python3 - "$1" <<'PY'
import re, sys
text = sys.argv[1].strip()
if not text or len(text) > 60 or "\n" in text or "\r" in text:
    raise SystemExit(1)
if not re.search(r"[ぁ-んァ-ヶ一-龠]", text):
    raise SystemExit(1)
# 集計は後段で機械生成する。モデルに票数を再掲させると不一致の原因になる。
if re.search(r"\d|票", text):
    raise SystemExit(1)
if re.search(r"[`*_#]|(^|\s)[-+•]\s|\[[^]]*\]\([^)]*\)", text):
    raise SystemExit(1)
lower = text.casefold()
blocked = (
    "the output", "required format", "let me", "i produced", "redo this",
    "集計結果", "出力形式", "以下のとおり", "コメント:", "コメント：",
)
if any(x in lower for x in blocked):
    raise SystemExit(1)
PY
}

_format_poll_result_commentary() {
	local result_json="$1" comment="${2:-}"
	python3 - "$result_json" "$comment" <<'PY'
import json, sys
p = json.loads(sys.argv[1]).get("poll") or {}
choices = p.get("choices") or []
parts = []
for choice in choices:
    title = " ".join(str(choice.get("title", "")).split())
    votes = int(choice.get("votes", 0) or 0)
    if title:
        parts.append(f"{title}{votes}票")
summary = "、".join(parts) + "。" if parts else "アンケートを集計しました。"
comment = " ".join(sys.argv[2].split())
if not comment:
    comment = "投票ありがとうございました。"
text = summary + comment
if len(text) > 200:
    text = summary
print(text[:200])
PY
}

_generate_result_commentary() {
	local result_json="$1" prompt raw total
	total=$(printf '%s' "$result_json" | python3 -c 'import json,sys; p=json.load(sys.stdin).get("poll") or {}; print(sum(int(x.get("votes",0) or 0) for x in p.get("choices",[])))' 2>/dev/null || echo 0)
	if [ "${total:-0}" -eq 0 ] 2>/dev/null; then
		printf '%s\n' "今回は投票がありませんでした。また次のアンケートで気軽に参加してください。"
		return 0
	fi
	prompt=$(mktemp "tmp/.poll_result_prompt.XXXXXXXX") || return 1
	python3 - "$result_json" >"$prompt" <<'PY'
import json, sys
p = json.loads(sys.argv[1]).get("poll") or {}
print("あなたはTwitch配信「ソ連ゲーム」のAIパーソナリティです。アンケート結果について、日本語でコメントしてください。")
print("人格: 共産主義者でソ連を愛しつつ資本主義や西側への皮肉をウィットとして使う。斜に構えた語り口で、褒めるときも素直に褒めない、けなすときも愛がある。ボケ強めのツッコミ、ソ連・計画経済・資本主義・時事を絡めた比喩や言葉遊び、視点をずらすひねりを必ず入れる。淡白なだけは禁止。")
print("出力形式:")
print("- 得票数の集計はシステムが別に付けるため、票数や選択肢を繰り返さず、結果への一言コメントだけを書く。")
print("- 日本語60文字以内の1文。です・ます調で統一し、「だ・である」調は禁止。")
print("- Markdown、見出し、箇条書き、説明、前置き、英語の作業メモを付けない。")
print("質問: " + str(p.get("title", "")))
for c in p.get("choices", []): print(f"- {c.get('title','')}: {int(c.get('votes',0) or 0)}票")
PY
	_append_poll_vocabulary_rule "$prompt"
	raw=$(ai_generate_list "RADIO_POLL_RESULT" "$prompt" "${TWITCH_POLL_AGENTS:-$RADIO_AGENTS}" "${TWITCH_POLL_AI_TIMEOUT:-120}" _poll_result_comment_validator) || true
	rm -f "$prompt"
	raw=$(printf '%s' "$raw" | _ai_guard_model_output | tr '\n' ' ' | sed 's/[[:space:]][[:space:]]*/ /g; s/^ //; s/ $//')
	_poll_result_comment_validator "$raw" || raw=""
	_format_poll_result_commentary "$result_json" "$raw"
}

_deliver_ready_commentary() {
	[ -f "$STATE_FILE" ] || return 1
	local phase commentary final_poll title
	phase=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("phase",""))' "$STATE_FILE" 2>/dev/null || true)
	[ "$phase" = "commentary_ready" ] || return 1
	commentary=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("commentary",""))' "$STATE_FILE" 2>/dev/null || true)
	[ -n "$commentary" ] || return 1
	final_poll=$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])).get("final_poll"),ensure_ascii=False))' "$STATE_FILE" 2>/dev/null || echo null)
	poll_kind=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("poll_kind","casual"))' "$STATE_FILE" 2>/dev/null || echo casual)
	plan_sequence=$(python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get("plan_sequence"); print("" if v is None else v)' "$STATE_FILE" 2>/dev/null || true)
	choice_values=$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])).get("choice_values",[]),ensure_ascii=False))' "$STATE_FILE" 2>/dev/null || echo "[]")
	title=$(printf '%s' "$final_poll" | python3 -c 'import json,sys; print(" ".join(str((json.load(sys.stdin) or {}).get("title","")).split()))' 2>/dev/null || true)
	# 読み上げはここで登録しない。チャット投稿がコメントとして拾われて読まれるため、
	# 直接登録すると同じ結果を二度読む。質問文は、読み上げ側が話を広げる材料として添える。
	enqueue_chat_message "アンケート結果：${title:+「${title}」}${commentary}" "polls" 5 || return 1
	python3 - "$POLL_HISTORY_FILE" "$final_poll" "$commentary" "$poll_kind" "$plan_sequence" "$choice_values" <<'PY'
import json, sys, time
path, poll_raw, commentary, kind, sequence_raw, values_raw = sys.argv[1:7]
try:
    commentary = commentary.encode('utf-8', 'surrogateescape').decode('utf-8', 'ignore')
except Exception:
    commentary = commentary.encode('utf-8', errors='ignore').decode('utf-8', errors='ignore')
try:
    poll = json.loads(poll_raw)
    if isinstance(poll, dict):
        poll['title'] = poll.get('title','').encode('utf-8', 'surrogateescape').decode('utf-8', 'ignore')
        for c in poll.get('choices', []):
            if isinstance(c, dict) and 'title' in c:
                c['title'] = c['title'].encode('utf-8', 'surrogateescape').decode('utf-8', 'ignore')
except Exception:
    poll = None
try:
    sequence = int(sequence_raw) if sequence_raw else None
except Exception:
    sequence = None
try:
    values = json.loads(values_raw)
except Exception:
    values = []
with open(path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"recorded_at": int(time.time()), "poll": poll,
                        "commentary": commentary,
                        "kind": kind if kind in ("casual", "popular", "interval") else "casual",
                        "plan_sequence": sequence,
                        "choice_values": values if isinstance(values, list) else []},
                       ensure_ascii=False) + "\n")
PY
	rm -f "$STATE_FILE"
	_schedule_after "${TWITCH_POLL_INTERVAL_SEC:-43200}" completed
	_log "結果コメントをキューへ登録"
	return 0
}

_check_active_poll() {
	[ -f "$STATE_FILE" ] || return 1
	_deliver_ready_commentary && return 0
	local poll_id result ok status commentary
	poll_id=$(python3 -c 'import json,sys; print((json.load(open(sys.argv[1])).get("poll") or {}).get("id",""))' "$STATE_FILE" 2>/dev/null || true)
	[ -n "$poll_id" ] || { rm -f "$STATE_FILE"; return 1; }
	result=$(./twitch_polls.sh status "$poll_id")
	ok=$(printf '%s' "$result" | _json_ok)
	[ "$ok" = "1" ] || { _log "status failed: $(printf '%s' "$result" | _json_field error)"; return 0; }
	status=$(printf '%s' "$result" | _json_field poll.status)
	case "$status" in
	ACTIVE) return 0 ;;
	COMPLETED|TERMINATED|ARCHIVED|MODERATED|INVALID)
		commentary=$(_generate_result_commentary "$result") || return 0
		_store_commentary "$commentary" "$result"
		_deliver_ready_commentary || true
		return 0
		;;
	"")
		_log "poll not found; clearing local state"
		rm -f "$STATE_FILE"
		_schedule_after "${TWITCH_POLL_RETRY_SEC:-600}" not_found
		return 0
		;;
	*) return 0 ;;
	esac
}

if [ ! -f "$SCHEDULE_FILE" ]; then _schedule_after "${TWITCH_POLL_INITIAL_DELAY_SEC:-900}" initial_delay; fi
_log "起動 (PID=$$, interval=${POLL_INTERVAL}s enabled=${TWITCH_POLLS_ENABLED:-0})"

while true; do
	_reload_runtime
	[ -f "$PAUSE_FILE" ] && break
	[ -f tmp/stop ] && break

	if [ "${TWITCH_POLLS_ENABLED:-0}" = "1" ]; then
		if [ -f "$STATE_FILE" ]; then
			_check_active_poll
		else
			now=$(date +%s)
			next=$(_next_run_at)
			if [ "$now" -ge "${next:-0}" ]; then
				remote=$(./twitch_polls.sh status)
				remote_status=$(printf '%s' "$remote" | _json_field poll.status)
				if [ "$remote_status" = "ACTIVE" ]; then
					_log "手動または別プロセスのアンケートが進行中のため延期"
					_schedule_after "${TWITCH_POLL_RETRY_SEC:-600}" remote_active
				else
					live=$(./twitch_polls.sh live)
					if [ "$(printf '%s' "$live" | _json_field live)" = "True" ]; then
						_generate_poll || _schedule_after "${TWITCH_POLL_RETRY_SEC:-600}" create_failed
					else
						_schedule_after "${TWITCH_POLL_RETRY_SEC:-600}" offline
					fi
				fi
			fi
		fi
	fi

	# #2688: a 0/invalid interval must never skip the wait entirely.
	_sleep_remaining=$(docich_poll_interval "${POLL_INTERVAL:-}" 1 1 2>/dev/null || printf '1')
	while [ "${_sleep_remaining:-0}" -gt 0 ]; do
		[ -f tmp/stop ] && break 2
		docich_poll_sleep 1
		_sleep_remaining=$((_sleep_remaining - 1))
	done
done

_log "メインループ終了"
exit 0
