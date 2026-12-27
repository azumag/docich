#!/bin/bash
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/runtime/tmp/state" "$TMP/runtime/lib" "$TMP/standalone/lib"
cp "$ROOT/lib/curl_secure.sh" "$TMP/runtime/lib/curl_secure.sh"
cp "$ROOT/lib/curl_secure.sh" "$TMP/standalone/lib/curl_secure.sh"
cp "$ROOT/twitch_polls.sh" "$TMP/standalone/twitch_polls.sh"
chmod +x "$TMP/standalone/twitch_polls.sh"

cat >"$TMP/bin/curl" <<'SH'
#!/bin/bash
out="" method="GET" url=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -X) method="$2"; shift 2 ;;
    http*) url="$1"; shift ;;
    *) shift ;;
  esac
done
case "$url:$method" in
  *helix/streams*:GET)
    printf '%s' '{"data":[{"id":"stream-1"}]}' >"$out" ;;
  *helix/polls*:POST)
    printf '%s' '{"data":[{"id":"poll-1","title":"好きな季節は？","choices":[{"id":"a","title":"春","votes":0},{"id":"b","title":"秋","votes":0}],"status":"ACTIVE","duration":120}]}' >"$out" ;;
  *helix/polls*id=poll-1*:GET)
    printf '%s' '{"data":[{"id":"poll-1","title":"好きな季節は？","choices":[{"id":"a","title":"春","votes":2},{"id":"b","title":"秋","votes":3}],"status":"COMPLETED","duration":120}]}' >"$out" ;;
  *helix/polls*:GET)
    printf '%s' '{"data":[]}' >"$out" ;;
  *) printf '%s' '{"message":"unexpected"}' >"$out"; printf '500'; exit 0 ;;
esac
printf '200'
SH
chmod +x "$TMP/bin/curl"

export PATH="$TMP/bin:$PATH"
export TWITCH_POLLS_ENABLED=1
export TWITCH_POLLS_TOKEN=test-token
export TWITCH_CLIENT_ID=test-client
export TWITCH_BROADCASTER_ID=test-broadcaster

pass=0 fail=0
ok() { pass=$((pass + 1)); printf 'ok %d - %s\n' "$pass" "$1"; }
not_ok() { fail=$((fail + 1)); printf 'not ok - %s\n' "$1"; }
assert_json() {
  local json="$1" expr="$2" label="$3"
  if printf '%s' "$json" | python3 -c "import json,sys; d=json.load(sys.stdin); assert $expr" 2>/dev/null; then ok "$label"; else not_ok "$label: $json"; fi
}

# Delegated production shape: implementation is canonical, while SOREN_ROOT keeps
# credentials, lib compatibility shims, tmp state, and the poll state file in
# the caller runtime.
live=$(cd / && SOREN_ROOT="$TMP/runtime" TMP_STATE_DIR="tmp/state" bash "$ROOT/twitch_polls.sh" live)
assert_json "$live" 'd["ok"] and d["live"]' "SOREN_ROOT runtimeでライブ状態を取得"

printf '%s' '{"title":"好きな季節は？","choices":["春","秋"]}' >"$TMP/draft.json"
created=$(cd / && SOREN_ROOT="$TMP/runtime" TMP_STATE_DIR="tmp/state" bash "$ROOT/twitch_polls.sh" create "$TMP/draft.json")
assert_json "$created" 'd["ok"] and d["poll"]["id"] == "poll-1"' "SOREN_ROOT runtimeでアンケートを作成"
if [ -s "$TMP/runtime/tmp/state/current_poll.json" ]; then ok "作成stateはSOREN_ROOT側へ永続化"; else not_ok "作成stateはSOREN_ROOT側へ永続化"; fi
if [ ! -e "$ROOT/tmp/state/current_poll.json" ]; then ok "canonical checkoutへstateを書かない"; else not_ok "canonical checkoutへstateを書かない"; fi

status=$(cd / && SOREN_ROOT="$TMP/runtime" TMP_STATE_DIR="tmp/state" bash "$ROOT/twitch_polls.sh" status poll-1)
assert_json "$status" 'd["poll"]["status"] == "COMPLETED" and d["poll"]["choices"][1]["votes"] == 3' "終了結果と得票数を取得"

printf '%s' '{"title":"壊れた質問","choices":["一つだけ"]}' >"$TMP/invalid.json"
invalid=$(cd / && SOREN_ROOT="$TMP/runtime" TMP_STATE_DIR="tmp/state" bash "$ROOT/twitch_polls.sh" create "$TMP/invalid.json")
assert_json "$invalid" 'not d["ok"] and d["error"] == "invalid_draft"' "不正な選択肢数を拒否"

disabled=$(cd / && SOREN_ROOT="$TMP/runtime" TWITCH_POLLS_ENABLED=0 bash "$ROOT/twitch_polls.sh" status)
assert_json "$disabled" 'not d["ok"] and d["error"] == "disabled"' "無効時はAPI操作しない"

nested=$(cd / && SOREN_ROOT="$TMP/runtime" TMP_STATE_DIR="tmp/state" TWITCH_POLL_STATE_FILE="tmp/custom/nested/poll.json" bash "$ROOT/twitch_polls.sh" create "$TMP/draft.json")
assert_json "$nested" 'd["ok"] and d["poll"]["id"] == "poll-1"' "custom state fileの親directoryを作成"
if [ -s "$TMP/runtime/tmp/custom/nested/poll.json" ] && [ ! -e "$TMP/runtime/tmp/custom/nested/poll.json.tmp" ]; then ok "custom state fileをatomicに配置"; else not_ok "custom state fileをatomicに配置"; fi

mkdir -p "$TMP/runtime-no-helper/tmp/state"
missing_helper_output=$(cd / && SOREN_ROOT="$TMP/runtime-no-helper" bash "$ROOT/twitch_polls.sh" status 2>/dev/null)
missing_helper_rc=$?
if [ "$missing_helper_rc" -eq 78 ]; then ok "curl helper欠落時はAPI前にfail closed"; else not_ok "curl helper欠落時はAPI前にfail closed: rc=$missing_helper_rc output=$missing_helper_output"; fi

# Standalone fallback: with no SOREN_ROOT the historical script directory is
# still the runtime root, so direct copies remain self-contained.
standalone=$(cd "$TMP/standalone" && TMP_STATE_DIR="tmp/state" ./twitch_polls.sh live)
assert_json "$standalone" 'd["ok"] and d["live"]' "SOREN_ROOT未設定時はscript dirをruntime rootにする"

printf '1..%d\n' "$((pass + fail))"
[ "$fail" -eq 0 ]
