#!/bin/bash
# update_stream_game.sh - ゲーム切替時に Twitch の配信カテゴリーと配信タイトルを切り替える。
#
# 背景: ゲーム切替 (docich switch / lifecycle broker) が別プロセスで整備中のため、
# 自動フックは未接続。切替が一段落するまでは切替時に手動で本スクリプトを実行する。
#   ./update_stream_game.sh --game robots --strategy "v wholesale..."
#
# 配信タイトル本文は prompts/viewer_title.md の明示的な視聴者向け候補を既定とし、
# ops_brief のPR番号・main・VM・CI等の内部作業ログは公開タイトルへ流さない。
# 候補が無ければ一般向けfallbackを使う。--activity / --strategy も公開向けとして検証する。
# 先頭は常に "[dayN]" とし、ゲーム名はタイトルの [] へ入れない。ゲームは Twitch カテゴリーで表現する。
# カテゴリーは Twitch (IGDB) の game_id を Helix PATCH /helix/channels で更新する。
# game_id の選定は --resolve/--verify で IGDB 照合する (docs/twitch_game_sync.md)。
#
# Usage:
#   ./update_stream_game.sh --game <id> [--strategy TEXT] [--activity TEXT]
#   ./update_stream_game.sh --game <id> --category-only
#   ./update_stream_game.sh --game <id> --dry-run
#   ./update_stream_game.sh --game <id> --show
#   ./update_stream_game.sh --game <id> --title-only [--strategy TEXT]
#   ./update_stream_game.sh --verify --game <id>   → toml と Twitch 実登録の照合のみ
#   ./update_stream_game.sh --resolve "query"      → IGDB カテゴリー候補の表示のみ
#
# ゲーム定義: docich config/games/<id>.toml の [twitch] テーブル。
#   [twitch]
#   category_id = "11585"
#   category_name = "Robots"      # Twitch上の正式名 (verify用)
#   title_prefix = "[Robots]"     # 互換用。現在はタイトル生成では無視する
#   tags = ["RTA", "Speedrun", "スピードラン"]  # 任意。通常切替で基本セットへ追加する
# 通常切替は baseline tags ["AI", "自動プレイ", "automation", "ニュース"] に
# [twitch].tags の追加分を連結して PATCH する (未指定・空配列でも基本セットは残す)。
# game TOML を持たない合成コーナーは --tag TAG を繰り返して追加分を渡す。
# --title-only / --category-only は現在のタグを変更しない。
# --toml PATH / --category-id ID などで上書き・単独指定も可。
# --title-prefix は後方互換のため受理するが、タイトル生成では使用しない。
#
# 必要な環境変数 (.env):
#   TWITCH_BROADCASTER_ID (既存と共通)。Client-Idは候補のvalidate応答から取得する。
#   トークン (優先順): TWITCH_GAME_TOKEN > TWITCH_TITLE_TOKEN >
#     TWITCH_BOT_TOKEN > TWITCH_PREDICTIONS_TOKEN
#   いずれも channel:manage:broadcast スコープ必須 (PATCH用)。
#   各候補を検証し、broadcaster本人・scope・client_idが有効な最初の候補を使う。
#   --verify/--resolve は読取のみで broadcast scope・本人一致は不要。
# 任意:
#   STREAM_DAY_EPOCH (既定 2026-03-14), STREAM_DAY_TZ (既定 Asia/Tokyo)
#   STREAM_VIEWER_TITLE_FILE (既定 prompts/viewer_title.md)
#   STREAM_TITLE_PUBLIC_FALLBACK, STREAM_GAME_STRATEGY
#   STREAM_VIEWER_TITLE_TTL_DAYS (候補の鮮度上限・日。既定 7)
#
# 終了コード: 0=更新済/変化なし, 1=設定・使い方エラー, 3=トークン/スコープ不足,
#            4=API エラー, 5=verify 不一致, 78=runtime/helper不足
SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "update_stream_game: canonical script path unavailable" >&2
	exit 78
}
# This is an executable runtime command, not a pure helper: `.env`, title
# update locks, viewer prompt files, runtime libs, sync state, and logs belong
# to the caller's game runtime. Delegation shims export SOREN_ROOT so production
# state stays in the Soviet runtime instead of moving into the canonical checkout.
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "update_stream_game: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || exit 1
# shellcheck source=/dev/null
source lib/curl_secure.sh || {
	echo "update_stream_game: curl secure helper unavailable" >&2
	exit 78
}

# broadcast yield (ADR 0009 §5.2): バックグラウンド中は配信メタデータ更新を抑制。
# コーナーが配信を所有している間にゲーム側がタイトル/カテゴリを上書きする事故を防ぐ。
if [ -f lib/broadcast_yield.sh ]; then
	source lib/broadcast_yield.sh
	broadcast_yield_suppress_or_exit "update_stream_game"
fi

# docich diagnostics reads tmp/state and tmp/logs through a fixed traversal that
# refuses group/other writable directories and files. Keep everything this
# script creates private regardless of the caller's umask (cron/CLI/unit).
umask 077

# Twitch API 呼び出しが配信メタデータ更新ロックを持ったまま滞留しないよう、
# 接続・全体時間を明示する。 validate は読み取りなので少し短くする。
TWITCH_API_CONNECT_TIMEOUT_SEC="${TWITCH_API_CONNECT_TIMEOUT_SEC:-5}"
TWITCH_API_MAX_TIME_SEC="${TWITCH_API_MAX_TIME_SEC:-15}"
TWITCH_VALIDATE_MAX_TIME_SEC="${TWITCH_VALIDATE_MAX_TIME_SEC:-10}"

# Shared with the daily title updater so concurrent PATCHes cannot overwrite each other.
if command -v flock >/dev/null 2>&1; then
    mkdir -p tmp/state
    exec 9>tmp/state/stream_title_update.lock
    flock -w 60 9 || exit 4
fi

# 毎回の実行で最新の .env を読む (cron/手動から呼ばれるため)。
[ -f .env ] && set -a && . ./.env && set +a

LOG_FILE="${STREAM_GAME_LOG_FILE:-tmp/logs/stream_game.log}"
mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true
_log() {
	local line="[stream_game $(date '+%Y-%m-%d %H:%M:%S')] $*"
	echo "$line" >&2
	echo "$line" >>"$LOG_FILE" 2>/dev/null || true
}

MODE="update"
GAME="" TOML="" GAMES_DIR="" CAT_ID_ARG="" CAT_NAME_ARG="" PREFIX_ARG=""
TITLE_ONLY=0 CATEGORY_ONLY=0 RESOLVE_QUERY=""
CLI_TAGS=()
while [ "$#" -gt 0 ]; do
	case "$1" in
		--game|--toml|--games-dir|--category-id|--category-name|--title-prefix|--activity|--strategy|--tag|--day|--resolve)
			if [ "$#" -lt 2 ] || [ -z "${2-}" ]; then
				_log "ERROR: $1 requires a value"
				exit 1
			fi
			;;
	esac
	case "$1" in
		--game) GAME="$2"; shift 2 ;;
		--toml) TOML="$2"; shift 2 ;;
		--games-dir) GAMES_DIR="$2"; shift 2 ;;
		--category-id) CAT_ID_ARG="$2"; shift 2 ;;
		--category-name) CAT_NAME_ARG="$2"; shift 2 ;;
		--title-prefix) PREFIX_ARG="$2"; shift 2 ;;
		--activity) ACTIVITY_ARG="$2"; shift 2 ;;
		--strategy) STRATEGY_ARG="$2"; shift 2 ;;
		--tag) CLI_TAGS+=("$2"); shift 2 ;;
		--day) DAY_OVERRIDE="$2"; shift 2 ;;
		--title-only) TITLE_ONLY=1; shift ;;
		--category-only) CATEGORY_ONLY=1; shift ;;
		--show) MODE="show"; shift ;;
		--dry-run) MODE="dryrun"; shift ;;
		--dryrun) MODE="dryrun"; shift ;;
		--force) MODE="force"; shift ;;
		--verify) MODE="verify"; shift ;;
		--resolve) RESOLVE_QUERY="$2"; MODE="resolve"; shift 2 ;;
		--help|-h) sed -n '1,40p' "$0"; exit 0 ;;
		*) _log "ERROR: unknown arg: $1"; exit 1 ;;
	esac
done

_title_sync_call_condition() {
    case "$MODE" in
        dryrun) echo "dry_run"; return ;;
        show) echo "show_only"; return ;;
    esac
    if [ "$CATEGORY_ONLY" = "1" ]; then
        echo "category_only"
    elif [ "$TITLE_ONLY" = "1" ]; then
        echo "title_only"
    elif [ "$MODE" = "force" ]; then
        echo "force"
    else
        echo "normal"
    fi
}

_record_title_sync_invocation() {
    case "$MODE" in
        verify|resolve) return 0 ;;
    esac
    [ -f lib/stream_title_sync.py ] || return 0
    local condition
    condition="$(_title_sync_call_condition)"
    python3 lib/stream_title_sync.py --record-invocation "$condition" </dev/null >/dev/null 2>&1 || true
    return 0
}

_record_title_sync_invocation

EPOCH="${STREAM_DAY_EPOCH:-2026-03-14}"
DAY_TZ="${STREAM_DAY_TZ:-Asia/Tokyo}"

# --- 認証情報: 優先順に検証し、使える既存候補を選ぶ ---
BROADCASTER_ID="${TWITCH_BROADCASTER_ID:-}"
if [ -z "$BROADCASTER_ID" ] && [ "$MODE" != "resolve" ]; then
    _log "ERROR: TWITCH_BROADCASTER_ID not set"; exit 1
fi
TOKEN=""
EFFECTIVE_CLIENT_ID=""
had_candidate=0
for token_name in TWITCH_GAME_TOKEN TWITCH_TITLE_TOKEN TWITCH_BOT_TOKEN TWITCH_PREDICTIONS_TOKEN; do
    candidate="${!token_name}"
    candidate="${candidate#oauth:}"
    [ -n "$candidate" ] || continue
    had_candidate=1
    # A failed/expired or wrong-scope first candidate must not hide a valid one.
    # Bound each validation and never expose the response or credential in logs.
    validate_cfg=$(_curl_cfg_build header "Authorization: OAuth ${candidate}")
    VALIDATE_JSON="$(printf '%s' "$validate_cfg" | _curl_secure_run -s --connect-timeout "$TWITCH_API_CONNECT_TIMEOUT_SEC" --max-time "$TWITCH_VALIDATE_MAX_TIME_SEC" https://id.twitch.tv/oauth2/validate -K - 2>/dev/null)"
    TOK_CLIENT_ID=$(printf '%s' "$VALIDATE_JSON" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    client = d.get("client_id")
    scopes = d.get("scopes")
    read_only = sys.argv[2] in ("verify", "resolve")
    allowed = read_only or (
        isinstance(scopes, list) and "channel:manage:broadcast" in scopes
        and d.get("user_id") == sys.argv[1]
    )
    if isinstance(client, str) and client and client.isalnum() and allowed:
        print(client)
except (ValueError, TypeError, AttributeError):
    pass
' "$BROADCASTER_ID" "$MODE")
    if [ -n "$TOK_CLIENT_ID" ]; then
        TOKEN="$candidate"
        EFFECTIVE_CLIENT_ID="$TOK_CLIENT_ID"
        break
    fi
done
unset candidate VALIDATE_JSON TOK_CLIENT_ID validate_cfg
if [ -z "$TOKEN" ]; then
    if [ "$had_candidate" = "0" ]; then
        _log "ERROR: no token (set TWITCH_GAME_TOKEN, TWITCH_TITLE_TOKEN, TWITCH_BOT_TOKEN or TWITCH_PREDICTIONS_TOKEN)"
        exit 1
    fi
    _log "ERROR: no valid broadcaster credential with channel:manage:broadcast"
    exit 3
fi

CHANNEL_CFG=$(_curl_cfg_build header "Authorization: Bearer ${TOKEN}" header "Client-Id: ${EFFECTIVE_CLIENT_ID}")
_twitch_get() {
	printf '%s' "$CHANNEL_CFG" | _curl_secure_run -s --connect-timeout "$TWITCH_API_CONNECT_TIMEOUT_SEC" --max-time "$TWITCH_API_MAX_TIME_SEC" "$1" -K - 2>/dev/null
}

# --- --resolve: IGDB カテゴリー候補の表示のみ (書込なし) ---
if [ "$MODE" = "resolve" ]; then
	QENC="$(python3 -c "import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1]))" "$RESOLVE_QUERY")"
	_twitch_get "https://api.twitch.tv/helix/search/categories?query=${QENC}" | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
except Exception as e:
    print(f'ERROR: bad response: {e}', file=sys.stderr); raise SystemExit(4)
rows = d.get('data', [])[:10]
if not rows:
    print('(no candidates)')
for x in rows:
    print(f\"{x.get('id')} | {x.get('name')}\")
"
	exit "$?"
fi

# --- ゲーム定義 [twitch] の解決 ---
if [ -z "$TOML" ] && [ -n "$GAME" ]; then
	if [ -z "$GAMES_DIR" ]; then
		# soviet_now submodule 内 (docich/games/soviet_now) → ../../config/games、
		# それ以外は ./config/games を既定にする。
		if [ -f "../../config/games/${GAME}.toml" ]; then
			GAMES_DIR="../../config/games"
		else
			GAMES_DIR="./config/games"
		fi
	fi
	TOML="${GAMES_DIR}/${GAME}.toml"
fi
if [ -z "$CAT_ID_ARG" ] && [ -z "$TOML" ]; then
	_log "ERROR: --game <id> (または --toml/--category-id) が必要です"; exit 1
fi
if [ -n "$TOML" ] && [ -z "$CAT_ID_ARG" ] && [ ! -f "$TOML" ]; then
	_log "ERROR: game toml not found: $TOML"; exit 1
fi

IFS=$'\x1f' read -r CAT_ID CAT_NAME PREFIX TAGS_JSON <<EOF
$(python3 - "$TOML" "$CAT_ID_ARG" "$CAT_NAME_ARG" "$PREFIX_ARG" -- "${CLI_TAGS[@]}" <<'PY'
import json, sys, tomllib
toml_path, id_arg, name_arg, prefix_arg = sys.argv[1:5]
if len(sys.argv) < 6 or sys.argv[5] != "--":
    print("ERR internal --tag argument separator missing", file=sys.stderr); raise SystemExit(1)
cli_tags = sys.argv[6:]
cat_id, cat_name, prefix = id_arg, name_arg, prefix_arg
baseline_tags = ["AI", "自動プレイ", "automation", "ニュース"]
tags = list(baseline_tags)
if not cat_id and toml_path and toml_path != "":
    try:
        with open(toml_path, "rb") as fh:
            data = tomllib.load(fh)
    except Exception as e:
        print(f"ERR load {toml_path}: {e}", file=sys.stderr); raise SystemExit(1)
    tw = data.get("twitch", {})
    if not isinstance(tw, dict):
        print("ERR [twitch] is not a table", file=sys.stderr); raise SystemExit(1)
    cat_id = str(tw.get("category_id") or "")
    if not name_arg:
        cat_name = str(tw.get("category_name") or "")
    if not prefix_arg:
        prefix = str(tw.get("title_prefix") or "")
    raw_tags = tw.get("tags", [])
    if raw_tags is None:
        raw_tags = []
    if not isinstance(raw_tags, list):
        print("ERR [twitch].tags must be an array of strings", file=sys.stderr); raise SystemExit(1)
    if len(raw_tags) > 10:
        print("ERR [twitch].tags must have at most 10 entries", file=sys.stderr); raise SystemExit(1)
else:
    raw_tags = []

def validate_tags(values, label):
    for tag in values:
        if (
            not isinstance(tag, str)
            or not tag.strip()
            or tag != tag.strip()
            or len(tag) > 25
            or any(c in tag for c in "\t\r\n")
        ):
            print(f"ERR invalid {label} entry: {tag!r}", file=sys.stderr); raise SystemExit(1)
    if len(set(values)) != len(values):
        print(f"ERR {label} must not contain duplicates", file=sys.stderr); raise SystemExit(1)

validate_tags(raw_tags, "[twitch].tags")
validate_tags(cli_tags, "--tag")
for tag in [*raw_tags, *cli_tags]:
    if tag not in tags:
        tags.append(tag)
if len(tags) > 10:
    print("ERR additional tags plus baseline tags must have at most 10 entries", file=sys.stderr); raise SystemExit(1)
if cat_id and not cat_id.isdigit():
    print(f"ERR category_id must be numeric: {cat_id!r}", file=sys.stderr); raise SystemExit(1)
print(f"{cat_id}\x1f{cat_name}\x1f{prefix}\x1f{json.dumps(tags, ensure_ascii=False, separators=(',', ':'))}")
PY
)
EOF
if [ -z "$CAT_ID" ]; then
	_log "ERROR: [twitch].category_id が解決できません (toml=$TOML)。docs/twitch_game_sync.md の手順で IGDB 照合して設定してください。"
	exit 1
fi
if [ "$TITLE_ONLY" != "1" ]; then
	_log "target game=${GAME:-?} category_id=$CAT_ID category_name=${CAT_NAME:-?}"
fi

# --- --verify: toml と Twitch 実登録の照合のみ (書込なし) ---
if [ "$MODE" = "verify" ]; then
	GAMES_JSON="$(_twitch_get "https://api.twitch.tv/helix/games?id=${CAT_ID}")"
	printf '%s' "$GAMES_JSON" | python3 -c "
import sys, json
want_id, want_name = sys.argv[1], sys.argv[2]
try:
    d = json.load(sys.stdin)
except Exception as e:
    print(f'ERROR: bad response: {e}', file=sys.stderr); raise SystemExit(4)
rows = d.get('data', [])
if not rows:
    print(f'MISMATCH: id {want_id} not found on Twitch', file=sys.stderr); raise SystemExit(5)
got = rows[0].get('name') or ''
print(f\"twitch registered: id={rows[0].get('id')} name={got!r}\")
if want_name and got != want_name:
    print(f'MISMATCH: toml category_name={want_name!r} != twitch {got!r}', file=sys.stderr); raise SystemExit(5)
print('OK: match')
" "$CAT_ID" "$CAT_NAME"
	exit "$?"
fi

# --- 当日の N を算出 ---
if [ -n "${DAY_OVERRIDE:-}" ]; then
	N="$DAY_OVERRIDE"
else
	TODAY="$(TZ="$DAY_TZ" date '+%Y-%m-%d')"
	N="$(python3 - "$EPOCH" "$TODAY" <<'PY'
import sys, datetime
try:
    e = datetime.date.fromisoformat(sys.argv[1])
    t = datetime.date.fromisoformat(sys.argv[2])
except Exception as ex:
    print("ERR", ex, file=sys.stderr); sys.exit(1)
n = (t - e).days + 1
if n < 1:
    print("ERR epoch in the future", file=sys.stderr); sys.exit(1)
print(n)
PY
)" || { _log "ERROR: failed to compute day N (epoch=$EPOCH today=$TODAY)"; exit 1; }
fi

# Reuse existing credentials only. Per-platform failure must never stop a game
# switch or a successful Twitch update. The helper emits fixed status enums.
_record_title_sync_skip() {
    [ -f lib/stream_title_sync.py ] || return 0
    local condition
    condition="$(_title_sync_call_condition)"
    if [ "$#" -ge 2 ]; then condition="$2"; fi
    python3 lib/stream_title_sync.py --record-skip "$1" --call-condition "$condition" </dev/null >/dev/null 2>&1 || true
    return 0
}

_sync_other_titles() {
    local condition
    condition="$(_title_sync_call_condition)"
    case "$MODE" in
        dryrun) _record_title_sync_skip dry_run "$condition"; return 0 ;;
        show) _record_title_sync_skip show_only "$condition"; return 0 ;;
    esac
    if [ "$CATEGORY_ONLY" = "1" ]; then
        _record_title_sync_skip category_only "$condition"
        return 0
    fi
    [ -f lib/stream_title_sync.py ] || return 0
    printf '%s' "$NEW_TITLE" | python3 lib/stream_title_sync.py --call-condition "$condition" || true
}

# --- 現在の title/game を取得 ---
CH_JSON="$(_twitch_get "https://api.twitch.tv/helix/channels?broadcaster_id=${BROADCASTER_ID}")"
CH_OUT="$(printf '%s' "$CH_JSON" | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin); it = (d.get('data') or [{}])[0]
    t = (it.get('title') or '').replace(chr(10), ' ')
    tags = it.get('tags')
    if not isinstance(tags, list):
        tags = []
    tags = [x for x in tags if isinstance(x, str)]
    print(t); print(it.get('game_id') or ''); print(it.get('game_name') or '')
    print(json.dumps(tags, ensure_ascii=False, separators=(',', ':')))
except Exception:
    print(''); print(''); print(''); print('[]')
")"
CUR_TITLE="$(printf '%s' "$CH_OUT" | sed -n '1p')"
CUR_GAME_ID="$(printf '%s' "$CH_OUT" | sed -n '2p')"
CUR_GAME_NAME="$(printf '%s' "$CH_OUT" | sed -n '3p')"
CUR_TAGS_JSON="$(printf '%s' "$CH_OUT" | sed -n '4p')"
if [ -z "$CUR_TITLE" ]; then
	_record_title_sync_skip twitch_read_failed
	_log "ERROR: failed to fetch current channel (resp: $(printf '%s' "$CH_JSON" | head -c 200))"; exit 4
fi
_log "current: game_id=$CUR_GAME_ID game_name=${CUR_GAME_NAME:-?} title=$CUR_TITLE"

# --- 視聴者向けタイトル本文を組成。ops_brief は公開タイトルの入力にしない。 ---
# 候補の valid_scope 照合に使うカテゴリ名は、通常切替では切替先 (--game の
# カテゴリ)、--title-only では変化しない実カテゴリ (live) を使う。
# docich#789 review: title-only で live と別の scope 候補を採用させない。
if [ "$TITLE_ONLY" = "1" ]; then
	CANDIDATE_SCOPE="$CUR_GAME_NAME"
else
	CANDIDATE_SCOPE="$CAT_NAME"
fi
TITLE_HELPER="${STREAM_TITLE_HELPER:-lib/stream_title_public.py}"
VIEWER_TITLE_FILE="${STREAM_VIEWER_TITLE_FILE:-prompts/viewer_title.md}"
PUBLIC_FALLBACK="${STREAM_TITLE_PUBLIC_FALLBACK:-AIたちがゲーム・ニュース・会話に挑戦する実験配信}"

if [ "$CATEGORY_ONLY" = "1" ]; then
	# --category-only は現在のタイトルを保持する契約のため、候補の組成にも
	# helper の存在にも依存しない（NEW_TITLE は後段で CUR_TITLE を設定する）。
	_log "category-only: keeping current title"
else
	[ -f "$TITLE_HELPER" ] || { _log "ERROR: public title helper not found: $TITLE_HELPER"; exit 1; }
	STRATEGY="${STRATEGY_ARG:-${STREAM_GAME_STRATEGY:-}}"
	compose_args=(
		compose
		--day "$N"
		--candidate-file "$VIEWER_TITLE_FILE"
		--fallback "$PUBLIC_FALLBACK"
		--strategy "$STRATEGY"
		--current-scope "$CANDIDATE_SCOPE"
	)
	if [ -n "${ACTIVITY_ARG+x}" ]; then
		compose_args+=(--activity "$ACTIVITY_ARG")
	fi
	NEW_TITLE="$(python3 "$TITLE_HELPER" "${compose_args[@]}")" || {
		_log "ERROR: failed to compose public title"
		exit 1
	}
	_log "desired title: $NEW_TITLE"
fi

# Automatic category synchronisation must not rewrite the title.  Keep this
# separate from --title-only: the latter intentionally changes the title while
# retaining the current category for the manual title workflow.
if [ "$CATEGORY_ONLY" = "1" ]; then
	NEW_TITLE="$CUR_TITLE"
fi

if [ "$MODE" = "show" ]; then
	_record_title_sync_skip show_only
	echo "current game : ${CUR_GAME_ID} ${CUR_GAME_NAME:-?}"
	echo "current title: $CUR_TITLE"
	echo "current tags : ${CUR_TAGS_JSON:-[]}"
	echo "new game     : $CAT_ID ${CAT_NAME:-?}"
	echo "new title    : $NEW_TITLE"
	echo "new tags     : ${TAGS_JSON:-[]}"
	exit 0
fi

WANT_GAME_ID="$CAT_ID"
if [ "$TITLE_ONLY" = "1" ]; then
	WANT_GAME_ID="$CUR_GAME_ID"
fi
SYNC_TAGS=1
if [ "$TITLE_ONLY" = "1" ] || [ "$CATEGORY_ONLY" = "1" ]; then
	SYNC_TAGS=0
fi
TAGS_CHANGED=0
if [ "$SYNC_TAGS" = "1" ]; then
	if ! python3 - "$CUR_TAGS_JSON" "${TAGS_JSON:-[]}" <<'PY'
import json, sys
try:
    current = json.loads(sys.argv[1] or "[]")
    wanted = json.loads(sys.argv[2] or "[]")
except Exception:
    raise SystemExit(1)
if not isinstance(current, list) or not isinstance(wanted, list):
    raise SystemExit(1)
raise SystemExit(0 if sorted(set(map(str, current))) == sorted(set(map(str, wanted))) else 1)
PY
	then
		TAGS_CHANGED=1
	fi
fi
if [ "$NEW_TITLE" = "$CUR_TITLE" ] && [ "$WANT_GAME_ID" = "$CUR_GAME_ID" ] && [ "$TAGS_CHANGED" = "0" ] && [ "$MODE" != "force" ]; then
	_log "already up to date; no change needed"
	_sync_other_titles
	exit 0
fi

if [ "$MODE" = "dryrun" ]; then
	_record_title_sync_skip dry_run
	if [ "$SYNC_TAGS" = "1" ]; then
		_log "dry-run: would PATCH title=$NEW_TITLE game_id=$WANT_GAME_ID tags=${TAGS_JSON:-[]}"
	else
		_log "dry-run: would PATCH title=$NEW_TITLE game_id=$WANT_GAME_ID (tags preserved)"
	fi
	echo "$NEW_TITLE"
	exit 0
fi

# --- 更新 (PATCH /helix/channels: title + game_id (+ tags) を1回で) ---
BODY="$(python3 - "$NEW_TITLE" "$WANT_GAME_ID" "$SYNC_TAGS" "${TAGS_JSON:-[]}" <<'PY'
import json, sys
payload = {"title": sys.argv[1], "game_id": sys.argv[2]}
if sys.argv[3] == "1":
    payload["tags"] = json.loads(sys.argv[4])
print(json.dumps(payload, ensure_ascii=False))
PY
)"
mkdir -p tmp/state 2>/dev/null || true
PATCH_RESP_FILE="$(mktemp tmp/state/.stream_game_patch_resp.XXXXXXXX)" || exit 4
HTTP_CODE="$(printf '%s' "$CHANNEL_CFG" | _curl_secure_run -s --connect-timeout "$TWITCH_API_CONNECT_TIMEOUT_SEC" --max-time "$TWITCH_API_MAX_TIME_SEC" -o "$PATCH_RESP_FILE" -w '%{http_code}' \
	-X PATCH "https://api.twitch.tv/helix/channels?broadcaster_id=${BROADCASTER_ID}" \
	-H "Content-Type: application/json" \
	-d "$BODY" \
	-K - 2>/dev/null)"
RESP="$(cat "$PATCH_RESP_FILE" 2>/dev/null)"; rm -f "$PATCH_RESP_FILE" 2>/dev/null
if [ "$HTTP_CODE" = "204" ]; then
	if [ "$SYNC_TAGS" = "1" ]; then
		_log "OK: updated title=$NEW_TITLE game_id=$WANT_GAME_ID tags=${TAGS_JSON:-[]}"
	else
		_log "OK: updated title=$NEW_TITLE game_id=$WANT_GAME_ID (tags preserved)"
	fi
	_sync_other_titles
	exit 0
fi
_record_title_sync_skip twitch_update_failed
_log "ERROR: PATCH failed (HTTP $HTTP_CODE): $(printf '%s' "$RESP" | head -c 300)"
exit 4
