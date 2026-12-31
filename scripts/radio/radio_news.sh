# broadcast/radio_news.sh - ニュース取得・フィルタ・再生
_RADIO_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"


# --- AIスパム判定 ---
_news_spam_verdict_token() {
	local verdict="${1:-}" normalized compact token
	normalized=$(printf '%s' "$verdict" | tr '[:lower:]' '[:upper:]')
	compact=$(printf '%s' "$normalized" | tr -d '[:space:]')
	if [ "$compact" = "SPAM" ] || [ "$compact" = "NEWS" ]; then
		printf '%s\n' "$compact"
		return 0
	fi
	# 補助フィルタなので、厳密な全文一致だけを求めて主力モデルへ落とすより、
	# 先頭の独立した判定語だけを構造化出力の修復として受け付ける。説明文を
	# 後続へ許すのは先頭トークンが SPAM/NEWS のときだけで、文中に出た語や
	# 「NEWSです」のような接頭一致は判定に使わない。validator と呼び出し側は
	# 必ず同じ canonical token を使う。片方だけ修復すると、説明付きの SPAM を
	# UNKNOWN(PASS) へ変えてしまいフィルタを弱める。
	token=$(printf '%s' "$normalized" | awk 'NF {
		value = $1
		sub(/^[[:punct:]]+/, "", value)
		sub(/[[:punct:]]+$/, "", value)
		print value
		exit
	}')
	case "$token" in
	SPAM | NEWS)
		printf '%s\n' "$token"
		return 0
		;;
	esac
	return 1
}

_news_spam_verdict_valid() {
	_news_spam_verdict_token "$1" >/dev/null
}

_news_ai_spam_check() {
	local title="$1" block="$2"
	local spam_timeout="${NEWS_SPAM_CHECK_TIMEOUT_SEC:-20}"
	local primary_agent="${NEWS_SPAM_CHECK_PRIMARY_AGENT:-local}"
	local fallback_agent="${NEWS_SPAM_CHECK_FALLBACK_AGENT:-amd:DeepSeek-V4.1-Flash}"
	local body_excerpt
	body_excerpt=$(printf '%s' "$block" | head -n 5 | tail -n +2 | head -c 300)

	local verdict rc prompt_text prompt_file
	prompt_text="以下の記事がニュースとして紹介する価値があるか判定してください。
宣伝、広告、アフィリエイト、プロモーションコード紹介、商品レビュー偽装、SEOスパム、企業PR記事であれば SPAM と答えてください。
正当な報道・ニュース・時事であれば NEWS と答えてください。
SPAM か NEWS の1単語だけ答えてください。

タイトル: ${title}
本文冒頭: ${body_excerpt}"
	prompt_file=$(mktemp /tmp/news_spam_prompt_XXXXXXXX)
	printf '%s\n' "$prompt_text" >"$prompt_file"
	# スパム判定は補助フィルタであり、改善ジョブを最大20分待って
	# ニュース枠そのものを遅延させてはいけない。provider timeout と同程度に
	# improve gate 待ちも束縛し、打ち切り時は従来どおり fail-open とする。
	local improve_wait_max="${NEWS_SPAM_CHECK_IMPROVE_WAIT_MAX_SEC:-$spam_timeout}"
	# 補助フィルタが共有radio生成レーンの混雑だけで数分待つのを防ぐ。
	# queue側の打ち切りはprovider失敗とは別扱いで、fallback/backoffを汚さずfail-open。
	local queue_wait_max="${NEWS_SPAM_CHECK_QUEUE_WAIT_MAX_SEC:-$spam_timeout}"
	verdict=$(AI_RADIO_IMPROVE_WAIT_MAX_SEC="$improve_wait_max" \
		AI_GENERATION_QUEUE_MAX_WAIT_SEC="$queue_wait_max" ai_generate \
		"NEWS:spam_check" "$prompt_file" \
		"$primary_agent" "$fallback_agent" \
		"$spam_timeout" _news_spam_verdict_valid)
	rc=$?
	rm -f "$prompt_file"
	verdict=$(_news_spam_verdict_token "$verdict" || true)

	if [ "$rc" -eq 0 ] && [ "$verdict" = "SPAM" ]; then
		log "[NEWS:SPAM] AI判定: SPAM → ${title}"
		return 0
	fi
	if [ "$rc" -eq "${AI_QUEUE_GIVEUP_RC:-92}" ]; then
		log "[NEWS:SPAM] 生成キュー待ち上限(${queue_wait_max}s) → PASS: ${title}"
		return 1
	fi
	if [ "$rc" -ne 0 ]; then
		log "[NEWS:SPAM] AI判定失敗 rc=${rc} verdict=${verdict:-EMPTY} → PASS: ${title}"
		return 1
	fi
	log "[NEWS:SPAM] AI判定: ${verdict:-UNKNOWN}(PASS) → ${title}"
	return 1
}

_news_title_key() {
	local title="$1"
	python3 - "$title" <<'PY'
import re
import sys
import unicodedata

s = sys.argv[1] if len(sys.argv) > 1 else ""
s = unicodedata.normalize("NFKC", s).strip().lower()
s = re.sub(r'[\s\u3000]+', '', s)
s = ''.join(ch for ch in s if unicodedata.category(ch)[0] not in ('P', 'S'))
s = s.replace("yahooニュース", "").replace("yahoo!ニュース", "")
print(s[:240])
PY
}

_news_topic_key() {
	local title="$1"
	python3 - "$title" <<'PY'
import re
import sys
import unicodedata

title = sys.argv[1] if len(sys.argv) > 1 else ""
s = unicodedata.normalize("NFKC", title).strip().lower()
s = re.sub(r'【[^】]*】', ' ', s)
s = re.sub(r'\[[^\]]*\]', ' ', s)
parts = [p for p in re.split(r'[\s\u3000・／/|｜:：,，、。!！?？]+', s) if p]
head = parts[0] if parts else s
head = re.sub(r'^(速報|続報|解説|独自|動画|写真|社説|論説)', '', head)
head = re.sub(r'[0-9０-９]+', '', head)

mk = re.match(r'([ァ-ヶー]{3,})', head)
if mk:
    print(mk.group(1)[:32])
    raise SystemExit(0)

ma = re.match(r'([a-z]{3,})', head)
if ma:
    print(ma.group(1)[:32])
    raise SystemExit(0)

norm = unicodedata.normalize("NFKC", head)
norm = re.sub(r'[\s\u3000]+', '', norm)
norm = ''.join(ch for ch in norm if unicodedata.category(ch)[0] not in ('P', 'S'))
norm = norm.replace("yahooニュース", "").replace("yahoo!ニュース", "")
print(norm[:8])
PY
}

_filter_unread_news_blocks() {
	local news_tmp
	news_tmp=$(mktemp /tmp/eloop_news_blocks_XXXXXXXX)
	cat >"$news_tmp"
	python3 - "$PAST_NEWS_READ" "$PAST_NEWS_READ_KEYS" "$PAST_NEWS_TOPIC_KEYS" "$PAST_NEWS_URL_HASHES" "$news_tmp" \
		"${TMP_HISTORY_DIR:-tmp/history}/.past_jiji_titles.txt" \
		"${TMP_HISTORY_DIR:-tmp/history}/.past_jiji_keys.txt" "${PAST_JIJI_URL_HASHES:-}" \
		"$_RADIO_DOCICH_ROOT" <<'PY'
import hashlib
import json
import os
import re
import sys
import unicodedata

# sports filter (shared lib/sports_filter.py)
try:
    import importlib.util
    _cand = None
    for _p in [
        os.path.join(sys.argv[9], "lib", "sports_filter.py"),
        os.path.join("lib", "sports_filter.py"),
        os.path.join(os.environ.get("ELOOP_LIB_DIR", ""), "lib/sports_filter.py"),
        "games/soviet_now/lib/sports_filter.py",
        os.path.join(os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd(), "sports_filter.py"),
    ]:
        if _p and os.path.exists(_p):
            _cand = _p
            break
    if _cand:
        _spec = importlib.util.spec_from_file_location("sports_filter", _cand)
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        is_sports_title = _mod.is_sports_title
    else:
        raise ImportError
except Exception:
    def is_sports_title(title: str) -> bool:
        return False

try:
    import importlib.util
    _topic_cand = None
    for _p in [
        os.path.join(sys.argv[9], "lib", "news_topic_filter.py"),
        os.path.join("lib", "news_topic_filter.py"),
        os.path.join(os.environ.get("ELOOP_LIB_DIR", ""), "lib/news_topic_filter.py"),
        "games/soviet_now/lib/news_topic_filter.py",
    ]:
        if _p and os.path.exists(_p):
            _topic_cand = _p
            break
    if not _topic_cand:
        raise ImportError
    _topic_spec = importlib.util.spec_from_file_location("news_topic_filter", _topic_cand)
    _topic_mod = importlib.util.module_from_spec(_topic_spec)
    _topic_spec.loader.exec_module(_topic_mod)
    is_low_value_news_title = _topic_mod.is_low_value_news_title
    is_public_interest_news_title = _topic_mod.is_public_interest_news_title
    is_uncontextualized_tragedy = _topic_mod.is_uncontextualized_tragedy
except Exception:
    # Withhold candidates if the editorial policy cannot be loaded.
    raise

try:
    for _news_filter_dir in [
        os.path.join(os.environ.get("ELOOP_LIB_DIR", ""), "lib"),
        os.path.join(sys.argv[9], "lib"),
    ]:
        if _news_filter_dir and os.path.isdir(_news_filter_dir) and _news_filter_dir not in sys.path:
            sys.path.insert(0, _news_filter_dir)
    from news_filter import event_dedup_enabled, event_tokens, generic_tokens, same_event
except Exception:
    def event_dedup_enabled() -> bool:
        return False
    def event_tokens(title: str) -> set:
        return set()
    def generic_tokens(titles) -> frozenset:
        return frozenset()
    def same_event(a: set, b: set, generic: frozenset = frozenset()) -> bool:
        return False

past_title_file = sys.argv[1]
past_key_file = sys.argv[2]
past_topic_key_file = sys.argv[3]
past_url_hash_file = sys.argv[4]
news_file = sys.argv[5]
news_text = ""
if os.path.exists(news_file):
    with open(news_file, encoding="utf-8", errors="ignore") as f:
        news_text = f.read()
try:
    with open("tmp/news_meta.json", encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    meta = {}

def key(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).strip().lower()
    s = re.sub(r'[\s\u3000]+', '', s)
    s = ''.join(ch for ch in s if unicodedata.category(ch)[0] not in ('P', 'S'))
    s = s.replace("yahooニュース", "").replace("yahoo!ニュース", "")
    return s[:240]

def url_hash_for_title(title: str) -> str:
    item = meta.get(title, {}) if isinstance(meta, dict) else {}
    url = (item.get("url") or "").strip()
    if not url:
        return ""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()

def topic_key(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).strip().lower()
    s = re.sub(r'【[^】]*】', ' ', s)
    s = re.sub(r'\[[^\]]*\]', ' ', s)
    parts = [p for p in re.split(r'[\s\u3000・／/|｜:：,，、。!！?？]+', s) if p]
    head = parts[0] if parts else s
    head = re.sub(r'^(速報|続報|解説|独自|動画|写真|社説|論説)', '', head)
    head = re.sub(r'[0-9０-９]+', '', head)
    head = re.sub(r'^(高市総理は|岸田総理は|石破総理は|首相は|大統領は|президент)', '', head)

    m = re.match(r'([ァ-ヶー]{3,})', head)
    if m:
        return m.group(1)[:32]
    m = re.match(r'([a-z]{3,})', head)
    if m:
        return m.group(1)[:32]

    k = key(head)
    if len(k) < 6:
        return ''
    return k[:16]

past_keys = set()
if os.path.exists(past_title_file):
    for ln in open(past_title_file, encoding="utf-8", errors="ignore"):
        t = ln.strip()
        if not t:
            continue
        k = key(t)
        if k:
            past_keys.add(k)
if os.path.exists(past_key_file):
    for ln in open(past_key_file, encoding="utf-8", errors="ignore"):
        k = ln.strip()
        if k:
            past_keys.add(k)

past_topic_keys = set()
if os.path.exists(past_topic_key_file):
    for ln in open(past_topic_key_file, encoding="utf-8", errors="ignore"):
        k = ln.strip()
        if k:
            past_topic_keys.add(k)

past_url_hashes = set()
if os.path.exists(past_url_hash_file):
    for ln in open(past_url_hash_file, encoding="utf-8", errors="ignore"):
        k = ln.strip()
        if k:
            past_url_hashes.add(k)

# Compare both existing ledgers; keep their ownership and retention unchanged.
def history_lines(path):
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="ignore") as f:
        return [line.strip() for line in f if line.strip()]

peer_titles = history_lines(sys.argv[6])
past_keys.update(key(title) for title in peer_titles)
past_keys.update(history_lines(sys.argv[7]))
past_url_hashes.update(history_lines(sys.argv[8]))

blocks = []
current = []
for line in news_text.splitlines():
    if line.startswith("■ "):
        if current:
            blocks.append(current)
        current = [line]
    elif current:
        current.append(line)
if current:
    blocks.append(current)

# 同じ事件の別媒体見出しを、jiji と同じ内容語判定で候補から除外する。
past_titles_for_events = []
if event_dedup_enabled() and os.path.exists(past_title_file):
    try:
        recent_limit = max(1, int(os.environ.get("NEWS_EVENT_HISTORY_LIMIT", "60")))
    except ValueError:
        recent_limit = 60
    past_titles_for_events = [
        ln.strip()
        for ln in open(past_title_file, encoding="utf-8", errors="ignore")
        if ln.strip()
    ][-recent_limit:]
if event_dedup_enabled():
    try:
        peer_limit = max(1, int(os.environ.get("NEWS_EVENT_HISTORY_LIMIT", "60")))
    except ValueError:
        peer_limit = 60
    past_titles_for_events += peer_titles[-peer_limit:]
past_event_tokens = [
    tokens for tokens in (event_tokens(title) for title in past_titles_for_events) if tokens
]
generic_event_tokens = generic_tokens(
    past_titles_for_events + [block[0][2:].strip() for block in blocks]
) if event_dedup_enabled() else frozenset()

seen = set()
seen_topics = set()
seen_url_hashes = set()
seen_event_tokens = []
out = []
for b in blocks:
    title = b[0][2:].strip()
    if is_sports_title(title):
        continue
    if is_uncontextualized_tragedy(title, "\n".join(b[1:])):
        continue
    if is_low_value_news_title(title):
        continue
    item = meta.get(title, {}) if isinstance(meta, dict) else {}
    source_key = (item.get("source_key") or "").strip()
    # 日本語Google Newsだけ公開関心のポジティブ判定を通す。英語WORLD/BUSINESS面は
    # もともと国際情勢・経済面のため、日本語キーワード判定で落とさない。
    if source_key.startswith("google_news_jp_") and not is_public_interest_news_title(title):
        continue
    k = key(title)
    tk = topic_key(title)
    uh = url_hash_for_title(title)
    if not k:
        continue
    if k in seen:
        continue
    if tk and tk in seen_topics:
        continue
    if uh and uh in seen_url_hashes:
        continue
    if k in past_keys:
        continue
    if tk and tk in past_topic_keys:
        continue
    if uh and uh in past_url_hashes:
        continue
    tokens = event_tokens(title) if event_dedup_enabled() else set()
    if tokens:
        already_seen = any(same_event(tokens, previous, generic_event_tokens) for previous in seen_event_tokens)
        # Keep rejected candidates in the chain so differently worded variants
        # can still be connected through an intermediate headline.
        seen_event_tokens.append(tokens)
        if any(same_event(tokens, previous, generic_event_tokens) for previous in past_event_tokens):
            continue
        if already_seen:
            continue
    seen.add(k)
    if tk:
        seen_topics.add(tk)
    if uh:
        seen_url_hashes.add(uh)
    out.append("\n".join(b).rstrip())

print("\n\n".join(out))
PY
	rm -f "$news_tmp"
}

_resolve_selected_news_title() {
	local selected_title="$1" news_file="$2"
	python3 - "$selected_title" "$news_file" <<'PY'
import os
import re
import sys
import unicodedata

selected = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
news_file = sys.argv[2] if len(sys.argv) > 2 else ""

def key(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).strip().lower()
    s = re.sub(r'[\s\u3000]+', '', s)
    s = ''.join(ch for ch in s if unicodedata.category(ch)[0] not in ('P', 'S'))
    s = s.replace("yahooニュース", "").replace("yahoo!ニュース", "")
    return s[:240]

titles = []
if os.path.exists(news_file):
    with open(news_file, encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith("■ "):
                titles.append(line[2:].strip())

if not selected:
    print("")
    raise SystemExit(0)
if not titles:
    print(selected)
    raise SystemExit(0)

sel_key = key(selected)
for t in titles:
    if t.strip() == selected:
        print(t)
        raise SystemExit(0)
for t in titles:
    if key(t) == sel_key and sel_key:
        print(t)
        raise SystemExit(0)
for t in titles:
    tk = key(t)
    if sel_key and (sel_key in tk or tk in sel_key):
        print(t)
        raise SystemExit(0)

print(selected)
PY
}

_news_source_name_for_title() {
	local title="$1"
	[ -f "tmp/news_meta.json" ] || return 0
	python3 - "$title" <<'PY'
import json
import sys

title = sys.argv[1] if len(sys.argv) > 1 else ""
try:
    with open("tmp/news_meta.json", encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    raise SystemExit(0)

item = meta.get(title, {})
source = (item.get("source") or "").strip()
if source:
    print(source)
PY
}

_news_url_hash_for_title_meta() {
	local title="$1" meta_file="${2:-tmp/news_meta.json}"
	[ -f "$meta_file" ] || return 0
	python3 - "$title" "$meta_file" <<'PY'
import hashlib
import json
import sys

title = sys.argv[1] if len(sys.argv) > 1 else ""
meta_file = sys.argv[2] if len(sys.argv) > 2 else "tmp/news_meta.json"
try:
    with open(meta_file, encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    raise SystemExit(0)

item = meta.get(title, {})
url = (item.get("url") or "").strip()
if url:
    print(hashlib.sha1(url.encode("utf-8")).hexdigest())
PY
}

_news_url_hash_for_title() {
	_news_url_hash_for_title_meta "$1" "tmp/news_meta.json"
}

# news_meta.json の source_key（fetch_news.py の source 定義で付与される正本キー、
# 例: bbc_world / guardian_world / google_news_jp_politics）を返す。
# 名前ベースの case 文（_news_source_key_from_name）では新規海外ソースが
# 空キーになり past_news_read_sources に残らない（docich#2468）ため、
# meta 参照を正本にする。フォールバックは _news_source_key_from_name に委ねる。
_news_source_key_for_title_meta() {
	local title="$1" meta_file="${2:-tmp/news_meta.json}"
	[ -f "$meta_file" ] || return 0
	python3 - "$title" "$meta_file" <<'PY'
import json
import sys

title = sys.argv[1] if len(sys.argv) > 1 else ""
meta_file = sys.argv[2] if len(sys.argv) > 2 else "tmp/news_meta.json"
try:
    with open(meta_file, encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    raise SystemExit(0)

item = meta.get(title, {})
key = (item.get("source_key") or "").strip()
if key:
    # fetch_news.source_family() と同じ正規化。既存の
    # past_news_read_sources 履歴（wikinews / globalvoices / google_news）と
    # news_priority._read_source_counts の集計キーを壊さないため。
    for prefix, family in (
        ("wikinews", "wikinews"),
        ("globalvoices", "globalvoices"),
        ("google_news", "google_news"),
    ):
        if key.startswith(prefix):
            key = family
            break
    print(key)
PY
}

_news_source_key_for_title() {
	local title="$1" key
	key=$(_news_source_key_for_title_meta "$title")
	if [ -z "$key" ]; then
		key=$(_news_source_key_from_name "$(_news_source_name_for_title "$title")")
	fi
	printf '%s\n' "$key"
}

_news_source_key_from_name() {
	local name="$1"
	case "$name" in
		"ウィキニュース"|wikinews|Wikinews) echo "wikinews" ;;
		Wikinews\(*) echo "wikinews" ;;
		wikinews_*) echo "wikinews" ;;
		"Global Voices"|globalvoices|GlobalVoices) echo "globalvoices" ;;
		Google\ News*) echo "google_news" ;;
		*) echo "" ;;
	esac
}

_append_news_read_source() {
	local source_key="$1"
	[ -n "$source_key" ] || return 0
	echo "$source_key" >>"$PAST_NEWS_READ_SOURCES"
	tail -400 "$PAST_NEWS_READ_SOURCES" >"${PAST_NEWS_READ_SOURCES}.tmp" && mv "${PAST_NEWS_READ_SOURCES}.tmp" "$PAST_NEWS_READ_SOURCES"
}

_append_news_read_url_hash() {
	local url_hash="$1"
	[ -n "$url_hash" ] || return 0
	echo "$url_hash" >>"$PAST_NEWS_URL_HASHES"
	tail -"${PAST_NEWS_URL_HASHES_KEEP:-80}" "$PAST_NEWS_URL_HASHES" >"${PAST_NEWS_URL_HASHES}.tmp" && \
		mv "${PAST_NEWS_URL_HASHES}.tmp" "$PAST_NEWS_URL_HASHES"
}

# 既読ニュース台帳への追記。RSS 記事も AI 自主探索の題材も同じ台帳に入れる。
# title だけは必須、source_key / url_hash は分かる場合のみ渡す。
_append_news_read_entry() {
	local title="$1" source_key="${2:-}" url_hash="${3:-}"
	local title_key topic_key
	[ -n "$title" ] || return 1
	title_key=$(_news_title_key "$title")
	[ -n "$title_key" ] || return 1
	topic_key=$(_news_topic_key "$title")

	touch "$PAST_NEWS_READ" "$PAST_NEWS_READ_KEYS" "$PAST_NEWS_TOPIC_KEYS" 2>/dev/null || true
	echo "$title" >>"$PAST_NEWS_READ"
	echo "$title_key" >>"$PAST_NEWS_READ_KEYS"
	[ -n "$topic_key" ] && echo "$topic_key" >>"$PAST_NEWS_TOPIC_KEYS"
	_append_news_read_source "$source_key"
	_append_news_read_url_hash "$url_hash"
	tail -300 "$PAST_NEWS_READ" >"${PAST_NEWS_READ}.tmp" && mv "${PAST_NEWS_READ}.tmp" "$PAST_NEWS_READ"
	tail -300 "$PAST_NEWS_READ_KEYS" >"${PAST_NEWS_READ_KEYS}.tmp" && mv "${PAST_NEWS_READ_KEYS}.tmp" "$PAST_NEWS_READ_KEYS"
	tail -300 "$PAST_NEWS_TOPIC_KEYS" >"${PAST_NEWS_TOPIC_KEYS}.tmp" && mv "${PAST_NEWS_TOPIC_KEYS}.tmp" "$PAST_NEWS_TOPIC_KEYS"
	return 0
}

# 自主探索コーナー用: 直近の news / jiji コーナーで実際に扱った話題を生の形で返す。
# _radio_past_topics_block はコーナー名だけの定型文へ丸めるため、
# 「同じニュースをもう一度選ばない」判断には使えない。
_recent_news_corner_topics_block() {
	local limit="${NEWS_SELF_SEARCH_TOPIC_LIMIT:-30}"
	[ -f "$PAST_RADIO_TOPICS" ] || return 0
	grep -E '^\[[0-9]{2}:[0-9]{2}\] Game#[0-9]+( [^ ]+)? \[(news|jiji)\]:' "$PAST_RADIO_TOPICS" 2>/dev/null \
		| tail -"$limit" | sed 's/^/  - /'
}

_prepare_news_prompt_blocks() {
	local blocks_text="$1"
	python3 - "$PAST_NEWS_READ_SOURCES" "$blocks_text" <<'PY'
import json
import os
import sys
from collections import Counter

source_hist_path = sys.argv[1]
raw = sys.argv[2] if len(sys.argv) > 2 else ""

try:
    with open("tmp/news_meta.json", encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    meta = {}

pref_order = {"google_news": 0, "globalvoices": 1, "wikinews": 2}
def _name_to_key(name):
    if name == "ウィキニュース" or name.startswith("Wikinews"):
        return "wikinews"
    if name.startswith("Google News"):
        return "google_news"
    return {"Global Voices": "globalvoices"}.get(name, "")
display = {"wikinews": "ウィキニュース", "globalvoices": "Global Voices"}
lang_labels = {
    "ja": "", "en": " [英語]", "fr": " [フランス語]", "ru": " [ロシア語]",
    "de": " [ドイツ語]", "ar": " [アラビア語]", "cs": " [チェコ語]",
    "eo": " [エスペラント]", "fi": " [フィンランド語]", "he": " [ヘブライ語]",
    "pl": " [ポーランド語]", "uk": " [ウクライナ語]", "zh": " [中国語]",
}

hist = []
if os.path.exists(source_hist_path):
    with open(source_hist_path, encoding="utf-8", errors="ignore") as f:
        hist = [ln.strip() for ln in f if ln.strip()]
recent = hist[-12:]
counts = Counter(recent)

blocks = []
current = []
for line in raw.splitlines():
    if line.startswith("■ "):
        if current:
            blocks.append(current)
        current = [line.rstrip()]
    elif current:
        current.append(line.rstrip())
if current:
    blocks.append(current)

def block_title(block):
    return block[0][2:].strip() if block and block[0].startswith("■ ") else ""

def block_source_name(block):
    title = block_title(block)
    item = meta.get(title, {})
    return (item.get("source") or "").strip()

def block_source_key(block):
    title = block_title(block)
    item = meta.get(title, {})
    source_key = (item.get("source_key") or "").strip()
    if source_key:
        return "globalvoices" if source_key.startswith("globalvoices") else source_key
    return _name_to_key(block_source_name(block))

def block_published_ts(block):
    title = block_title(block)
    item = meta.get(title, {})
    try:
        return int(item.get("published_ts", 0) or 0)
    except Exception:
        return 0

def block_priority(block):
    key = block_source_key(block)
    return (-block_published_ts(block), counts.get(key, 0), pref_order.get(key, 99), block_title(block))

blocks.sort(key=block_priority)

out_blocks = []
for block in blocks:
    # 出典・公開日時のメタ行は生成プロンプトへ出さない。見出しと要約だけを
    # 「再構成の参考素材」として渡し、読み上げ原稿として扱わせない。
    # 帰属表示（ライセンス）は字幕・チャット側の _build_cc_attribution_text が担う。
    out_blocks.append("\n".join(block).rstrip())

print("\n\n".join(out_blocks))
PY
}

_random_pick_news_block() {
	local blocks_text="$1"
	python3 - "$PAST_NEWS_READ_SOURCES" "$blocks_text" <<'PY'
import os
import random
import sys
from collections import Counter

source_hist_path = sys.argv[1]
raw = sys.argv[2] if len(sys.argv) > 2 else ""

try:
    import json
    with open("tmp/news_meta.json", encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    meta = {}

def _name_to_key(name):
    if name == "ウィキニュース" or name.startswith("Wikinews"):
        return "wikinews"
    if name.startswith("Google News"):
        return "google_news"
    return {"Global Voices": "globalvoices"}.get(name, "")

# Parse blocks
blocks = []
current = []
for line in raw.splitlines():
    if line.startswith("■ "):
        if current:
            blocks.append(current)
        current = [line.rstrip()]
    elif current:
        current.append(line.rstrip())
if current:
    blocks.append(current)

if not blocks:
    sys.exit(0)

# Weight by inverse source frequency (prefer underrepresented sources)
hist = []
if os.path.exists(source_hist_path):
    with open(source_hist_path, encoding="utf-8", errors="ignore") as f:
        hist = [ln.strip() for ln in f if ln.strip()]
recent = hist[-12:]
counts = Counter(recent)
published_values = []
for block in blocks:
    title = block[0][2:].strip() if block[0].startswith("■ ") else ""
    item = meta.get(title, {})
    try:
        published_values.append(int(item.get("published_ts", 0) or 0))
    except Exception:
        published_values.append(0)
newest_ts = max(published_values) if published_values else 0

weights = []
for block in blocks:
    title = block[0][2:].strip() if block[0].startswith("■ ") else ""
    item = meta.get(title, {})
    source_name = (item.get("source") or "").strip()
    source_key = _name_to_key(source_name)
    freq = counts.get(source_key, 0) if source_key else 0
    try:
        published_ts = int(item.get("published_ts", 0) or 0)
    except Exception:
        published_ts = 0
    if newest_ts > 0 and published_ts > 0:
        age_hours = max(0.0, (newest_ts - published_ts) / 3600.0)
        recency_weight = 1.0 / (1.0 + age_hours / 12.0)
    elif published_ts > 0:
        recency_weight = 1.0
    else:
        recency_weight = 0.25
    source_weight = 1.0 / (1 + freq)
    weights.append((recency_weight * 6.0) + source_weight)

chosen = random.choices(blocks, weights=weights, k=1)[0]
print("\n".join(chosen))
PY
}

_news_source_balance_hint() {
	local blocks_text="$1"
	python3 - "$PAST_NEWS_READ_SOURCES" "$blocks_text" <<'PY'
import json
import os
import sys
from collections import Counter

source_hist_path = sys.argv[1]
raw = sys.argv[2] if len(sys.argv) > 2 else ""

try:
    with open("tmp/news_meta.json", encoding="utf-8") as f:
        meta = json.load(f)
except Exception:
    meta = {}

def _name_to_key(name):
    if name == "ウィキニュース" or name.startswith("Wikinews"):
        return "wikinews"
    return {"Global Voices": "globalvoices"}.get(name, "")
label = {"wikinews": "ウィキニュース", "globalvoices": "Global Voices"}

hist = []
if os.path.exists(source_hist_path):
    with open(source_hist_path, encoding="utf-8", errors="ignore") as f:
        hist = [ln.strip() for ln in f if ln.strip()]
recent = hist[-12:]
counts = Counter(recent)

seen = []
for line in raw.splitlines():
    if not line.startswith("■ "):
        continue
    title = line[2:].strip()
    source_name = (meta.get(title, {}) or {}).get("source", "").strip()
    key = _name_to_key(source_name)
    if key and key not in seen:
        seen.append(key)

if not seen:
    raise SystemExit(0)

parts = [f"{label.get(k, k)}:{counts.get(k, 0)}" for k in seen]
under = sorted(seen, key=lambda k: (counts.get(k, 0), {"wikinews": 0, "globalvoices": 1}.get(k, 99)))
prefer = label.get(under[0], under[0])
print(f"直近12回のニュース出典件数: {', '.join(parts)}。内容が同程度なら最近少ない出典を優先。特に今回は {prefer} をやや優先。")
PY
}
