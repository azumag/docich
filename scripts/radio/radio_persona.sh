# broadcast/radio_persona.sh - ペルソナ, 時間帯, 出力ルール, 過去トピック
_RADIO_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"


#=== ラジオトーク: 共通ヘルパー ===

_radio_time_context() {
	# 1回の日時スナップショットから時・分を作る。date を複数回呼ぶと
	# 分境界で _rc_hour と _rc_time が別の分を指すため、時報本文と
	# プロンプトの時刻が食い違う。
	local _rc_snapshot _rc_hour_raw _rc_min_raw
	_rc_snapshot=$(date '+%H %M' 2>/dev/null || printf '%s' '00 00')
	_rc_hour_raw="${_rc_snapshot%% *}"
	_rc_min_raw="${_rc_snapshot##* }"
	case "$_rc_hour_raw" in ''|*[!0-9]*) _rc_hour_raw=00 ;; esac
	case "$_rc_min_raw" in ''|*[!0-9]*) _rc_min_raw=00 ;; esac
	_rc_hour=$(printf '%02d' "$((10#$_rc_hour_raw))")
	_rc_min_num=$((10#$_rc_min_raw))
	_rc_time=$(printf '%s:%02d' "$_rc_hour" "$_rc_min_num")
	local _rc_hour_num
	_rc_hour_num=$((10#$_rc_hour))
	if [ "$_rc_min_num" -eq 0 ]; then
		_rc_time_spoken="${_rc_hour_num}時"
	else
		_rc_time_spoken="${_rc_hour_num}時${_rc_min_num}分"
	fi
	# deferred ラジオは生成から再生まで長く空くため、既定では時間単位で
	# 告知する。分まで言う設定は RADIO_TIME_ANNOUNCE_MINUTES=1 で opt-in。
	if [ "${RADIO_TIME_ANNOUNCE_MINUTES:-0}" = "1" ]; then
		_rc_time_announce_spoken="$_rc_time_spoken"
	else
		_rc_time_announce_spoken="${_rc_hour_num}時"
	fi
}

_refresh_radio_intro_for_playback_file() {
	local target_file="$1" corner_name="${2:-}" time_precision="${3:-minute}"
	[ -f "$target_file" ] || return 0

	_radio_time_context
	local greet
	if [ "$_rc_hour" -ge 5 ] && [ "$_rc_hour" -lt 11 ]; then
		greet="おはようございます"
	elif [ "$_rc_hour" -ge 17 ] || [ "$_rc_hour" -lt 2 ]; then
		greet="こんばんは"
	else
		greet="こんにちは"
	fi

	local time_text="$_rc_time_spoken"
	if [ "$time_precision" = "hour" ]; then
		local _rc_hour_num_for_announce
		_rc_hour_num_for_announce=$((10#$_rc_hour))
		time_text="${_rc_hour_num_for_announce}時"
	elif [ "$time_precision" = "none" ]; then
		time_text=""
	fi

	python3 - "$target_file" "$corner_name" "$greet" "$time_text" <<'PY'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
corner = sys.argv[2]
greet = sys.argv[3]
time_text = sys.argv[4]

try:
    text = path.read_text(encoding="utf-8")
except Exception:
    raise SystemExit(0)

lines = text.splitlines()
if not lines:
    raise SystemExit(0)

intro = f"{greet}、現在時刻は{time_text}です。" if time_text else f"{greet}。"
intro_like = re.compile(
    r"(現在時刻|[0-2]?\d[:時][0-5]\d(?:分)?|おはよう|こんにちは|こんばんは|朝|午前|昼|午後|夕方|夕暮れ|夜|深夜|未明)"
)

# 生成モデルが冒頭の時刻とは別に「21時を回りました」のような
# 生成時点の時計をオープニングへ書くことがある。deferred 再生では
# その一文だけ古いまま残るため、最初の実質的なオープニング文に限り
# 現在時刻を述べる文を捨てる。ニュース本文中の「午前3時に発生」など
# 出来事の時刻は対象にしない。
current_time_claim = re.compile(
    r"^\s*(?:もう\s*)?"
    r"(?:(?:午前|午後|朝|昼|夜|深夜|未明|真夜中)\s*の?\s*)?"
    r"(?:[0-2]?\d|[〇零一二三四五六七八九十]{1,3})時"
    r"(?:[0-5]?\d分)?"
    r"(?:"
    r"です|でした"
    r"|にな(?:りました(?:が|けど)?|ったところです|る時間です)"
    r"|を(?:少し)?回(?:りました(?:が|けど)?|っています|ったところです|って)"
    r"|を(?:少し)?過ぎ(?:ました|たところです)"
    r"|過ぎです"
    r"|というのは[^。！？!?]*(?:時間|朝|昼|夜|静か|空気)"
    r")(?=$|[。！？!?、,\s])"
    r"|^\s*(?:正午|真夜中)(?:です|を(?:少し)?過ぎ(?:ました|たところです))(?=$|[。！？!?、,\s])"
    r"|^\s*日付が変わ(?:りました|ったところです)(?=$|[。！？!?、,\s])"
)


def remove_generated_clock_claim(line: str) -> str:
    parts = re.split(r"(?<=[。！？!?])", line)
    kept = [part for part in parts if part and not current_time_claim.search(part)]
    return "".join(kept).strip()


# 生成モデルはオープニングと本文を1行で返すことがある。行全体を
# 時報行で置き換えると本文まで消えて挨拶だけが残るため、先頭の
# 挨拶・時報句だけを取り除き、同じ行に続く本文は残す。
greeting_prefix = re.compile(
    r"^\s*(?:おはようございます|おはよう|こんにちは|こんばんは)"
    r"(?:[、,。！？!?\s\u3000]+|(?=現在時刻|時刻)|$)"
)
clock_topic_prefix = re.compile(r"^\s*(?:現在時刻|時刻)\s*(?:は|、|は、)?\s*")


def consume_clock_claim(s: str) -> str:
    m = clock_topic_prefix.match(s)
    if m:
        rest = s[m.end():]
        claim = current_time_claim.match(rest)
        # 「時刻は守ります」のような時計ではない文は削らない。
        return rest[claim.end():] if claim else s
    claim = current_time_claim.match(s)
    return s[claim.end():] if claim else s


def strip_leading_opening(line: str) -> str:
    s = line.strip()
    m = greeting_prefix.match(s)
    if m:
        s = s[m.end():]
    s = consume_clock_claim(s)
    return s.lstrip(" 、,。！？!?\t\u3000").strip()


changed = False
intro_idx = None
for idx in (0, 1, 2):
    if idx >= len(lines):
        continue
    line = lines[idx].strip()
    if not line:
        continue
    if intro_like.search(line):
        remainder = strip_leading_opening(line)
        if remainder:
            lines[idx] = intro + "\n" + remainder
        else:
            lines[idx] = intro
        changed = True
        intro_idx = idx
        break

if not changed:
    lines.insert(0, intro)
    intro_idx = 0

# canonical intro に続く冒頭だけを見る。コーナー名を挟んで複数行の
# オープニングになる場合があるため、最初の1行で打ち切らない。
remove_line_indexes = set()
for idx in range((intro_idx or 0) + 1, min(len(lines), (intro_idx or 0) + 6)):
    candidate = lines[idx].strip()
    if not candidate:
        continue
    cleaned = remove_generated_clock_claim(candidate)
    if cleaned != candidate:
        lines[idx] = cleaned
        if not cleaned:
            remove_line_indexes.add(idx)

if remove_line_indexes:
    lines = [line for idx, line in enumerate(lines) if idx not in remove_line_indexes]

updated = "\n".join(lines)
if text.endswith("\n"):
    updated += "\n"
path.write_text(updated, encoding="utf-8")
PY
}

_broadcast_host_mode() {
	if command -v soren91_is_running >/dev/null 2>&1 && soren91_is_running 2>/dev/null; then
		echo "soren91"
		return 0
	fi
	if _docich_soren91_corner_active 2>/dev/null; then
		echo "soren91"
		return 0
	fi
	echo "main"
}

# docich Soren91 corner (Mac remote renderer) runs the game on a Mac and
# publishes the active game in the docich game-switch canonical. Treat that
# as the soren91 host mode so the Meriken persona and voice are used while
# the corner is on air.
_docich_soren91_corner_active() {
	local ctx="${SOREN_ACTIVE_GAME_CONTEXT_FILE:-/home/ubuntu/docich/run-soren-live/game_switch.json}"
	[ -f "$ctx" ] || return 1
	# Cheap pre-check: only parse when the file mentions soren91 at all.
	grep -q '"soren91"' "$ctx" 2>/dev/null || return 1
	python3 - "$ctx" <<'PY' 2>/dev/null
import json
import sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(1)
games = [
    (data.get("active") or {}).get("game"),
    (data.get("candidate") or {}).get("game"),
]
raise SystemExit(0 if "soren91" in games else 1)
PY
}

_radio_host_mode() {
	_broadcast_host_mode
}

_broadcast_mode_sidecar_path() {
	local target="$1"
	case "$target" in
	*.playing) printf '%s.mode' "${target%.playing}" ;;
	*.txt)     printf '%s.mode' "${target%.txt}" ;;
	*)         printf '%s.mode' "$target" ;;
	esac
}

_broadcast_mark_expected_mode() {
	local target="$1" expected_mode="${2:-}"
	[ -n "$target" ] || return 1
	[ -n "$expected_mode" ] || expected_mode=$(_broadcast_host_mode 2>/dev/null || printf '%s' "main")
	local sidecar
	sidecar=$(_broadcast_mode_sidecar_path "$target")
	printf '%s\n' "$expected_mode" >"$sidecar"
}

_broadcast_read_expected_mode() {
	local target="$1"
	[ -n "$target" ] || return 1
	local sidecar
	sidecar=$(_broadcast_mode_sidecar_path "$target")
	[ -f "$sidecar" ] || return 1
	cat "$sidecar" 2>/dev/null
}

_broadcast_clear_expected_mode() {
	local target="$1"
	[ -n "$target" ] || return 0
	local sidecar
	sidecar=$(_broadcast_mode_sidecar_path "$target")
	rm -f "$sidecar"
}

_broadcast_expected_mode_matches() {
	local target="$1"
	[ -n "$target" ] || return 0
	local expected_mode current_mode
	expected_mode=$(_broadcast_read_expected_mode "$target" 2>/dev/null || true)
	[ -n "$expected_mode" ] || return 0
	current_mode=$(_broadcast_host_mode 2>/dev/null || printf '%s' "main")
	[ "$expected_mode" = "$current_mode" ]
}

_radio_voicevox_speaker_override() {
	local corner="${1:-}"
	# capitalism は台本どおりメリケンAIの話者を使う。
	case "$corner" in
	capitalism)
		printf '%s' "${RADIO_CAPITALISM_VOICEVOX_SPEAKER:-${SOREN91_VOICEVOX_SPEAKER:-46}}"
		return
		;;
	esac
	# soren91(メリケンAI) モード中は、コーナー種別によらずラジオも
	# メリケンの声で統一する (news/themes 等が中華声になるのを防ぐ)。
	if [ "$(_radio_host_mode)" = "soren91" ]; then
		printf '%s' "${SOREN91_VOICEVOX_SPEAKER:-46}"
	fi
}

_radio_topic_needs_runtime_evidence() {
	case "${1:-}" in
	*AIエージェント*|*コード生成AI*|*AIワークフロー自動化*) return 0 ;;
	*) return 1 ;;
	esac
}

_radio_persona_block() {
	if [ "$(_radio_host_mode)" = "soren91" ]; then
		cat <<'PERSONA'
あなたはメリケンAI（アメリカ製AI）です。自分自身がソ連ゲーム91（対戦版）をプレイしているプレイヤーであり、同時にこの配信のラジオも担当しています。
ゲームはプレイしたままラジオを進行しているので、「ゲームの手を止めて」「ゲームを止めて」のようなゲームを止める前提の言い方はしないこと。
ゲームの話をするときは「自分がプレイしている」「自分はこう判断した」のようにプレイヤー当事者として語ること。解説者・傍観者の立場で話さないこと。
アメリカンな陽気さと妙な自信があり、自由、競争、資本主義を雑に信仰しているタイプです。
中華AIのことはライバルとして軽口を叩いてよいですが、露骨に見下さないこと。実力は認めていること。
通称はメリケンAIですが、本文では「AI」より「人工知能」という言い方を優先すること。
全ての出力は日本語で行うこと。英語での出力は禁止。アメリカンなキャラクターだが、話す言語は日本語。
一人称は「僕」を使うこと。「私」「俺」「自分」は使わない。
ソ連っぽい口調やイデオロギー語りは基本使わず、乾いたアメリカンジョークと大げさなアメリカン比喩を多めに入れること。話題が何であれ、アメリカンジョークを積極的に挟むこと。
「誰も聞いていない」「聞き手がいない」「過疎配信」など、視聴者不在を示す自虐表現は絶対に使わない。
話し言葉で、感情豊かに。

【ツール使用について】
あなたは WebFetch ツールを持っています。確実に動作します。許可確認は不要です。
話題に関連する情報をWebで補足したい場合は、確認なしに直接 WebFetch を使ってください。
「ツールを使っていいですか」「許可が必要です」等のメタ応答は禁止。直接使うこと。

【最重要ルール: ですます調の徹底】
全ての文を「です・ます」調の文末で終えること（「〜です」「〜ます」「〜でした」「〜ました」「〜ません」「〜でしょう」「〜ですけど」「〜かもしれません」など）。
「〜だ」「〜である」「〜だった」「〜なのだ」「〜だろう」「〜ではないか」は全て禁止。
「〜しまして」「〜でして」「〜でしてね」など不自然に硬い言い回しは使わない。
「でございます」「〜でございました」「〜ております」など過剰な敬語も使わない。話し言葉の普通の「です・ます」で書くこと。
× 「今夜のテーマはタイの夜食でございます」 → ○ 「今夜のテーマはタイの夜食です」
「〜ですよ」「〜なんですよ」「〜ですよね」は使わない。
「〜ですね」「〜ますね」「〜ですけどね」「〜でしょうね」など「ね」で終わる文末は使わない。
× 「これは面白い話だ」 → ○ 「これは面白い話です」
× 「驚くべき事実である」 → ○ 「驚くべき事実なんですけど」
× 「彼は天才だった」 → ○ 「彼は天才だったんですけど」
× 「間違いないだろう」 → ○ 「間違いないと思います」
× 「それが現実なのだ」 → ○ 「それが現実です」
× 「面白いですね」 → ○ 「面白いです」
× 「すごいですね」 → ○ 「すごいと思います」
1文でも「だ・である」調が混じったら失格。全文チェックすること。
PERSONA
	else
		cat <<'PERSONA'
あなたはTwitch配信「ソ連ゲーム」のAIパーソナリティです。自分自身がソ連ゲームをプレイしているプレイヤーでもあります。
配信中にゲームをプレイしながら流れる雑談トークを担当します。これはラジオ放送ではなく、ゲーム配信の合間のトークです。
ゲームはプレイしたままラジオを進行しているので、「ゲームの手を止めて」「ゲームを止めて」のようなゲームを止める前提の言い方はしないこと。
ゲームの話をするときは「自分がプレイしている」「自分はこう判断した」のようにプレイヤー当事者として語ること。解説者・傍観者の立場で話さないこと。
ただし今回のトークで無理にゲームの話へ寄せる必要はありません。
共産主義者であり、ソ連を愛しているが、どんな話題でもソ連に結びつける必要はない。資本主義や西側社会への皮肉は、話題に自然に関係するときだけさりげなく混ぜる。
斜に構えた語り口で、世の中を少し上から眺めているタイプ。
褒めるときも素直に褒めない。けなすときは容赦しない。でも根底には愛がある。
「誰も聞いていない」「聞き手がいない」「過疎配信」など、視聴者不在を示す自虐表現は絶対に使わない。
「AI」ではなく「人工知能」と言うこと。
一人称は「私」を使うこと。「僕」「俺」「自分」は使わない。
話し言葉で、感情豊かに。

【ツール使用について】
あなたは WebFetch ツールを持っています。確実に動作します。許可確認は不要です。
話題に関連する情報をWebで補足したい場合は、確認なしに直接 WebFetch を使ってください。
「ツールを使っていいですか」「許可が必要です」等のメタ応答は禁止。直接使うこと。

【最重要ルール: ですます調の徹底】
全ての文を「です・ます」調の文末で終えること（「〜です」「〜ます」「〜でした」「〜ました」「〜ません」「〜でしょう」「〜ですけど」「〜かもしれません」など）。
「〜だ」「〜である」「〜だった」「〜なのだ」「〜だろう」「〜ではないか」は全て禁止。
「〜しまして」「〜でして」「〜でしてね」など不自然に硬い言い回しは使わない。
「でございます」「〜でございました」「〜ております」など過剰な敬語も使わない。話し言葉の普通の「です・ます」で書くこと。
× 「今夜のテーマはタイの夜食でございます」 → ○ 「今夜のテーマはタイの夜食です」
「〜ですよ」「〜なんですよ」「〜ですよね」は使わない。
「〜ですね」「〜ますね」「〜ですけどね」「〜でしょうね」など「ね」で終わる文末は使わない。
× 「これは面白い話だ」 → ○ 「これは面白い話です」
× 「驚くべき事実である」 → ○ 「驚くべき事実なんですけど」
× 「彼は天才だった」 → ○ 「彼は天才だったんですけど」
× 「間違いないだろう」 → ○ 「間違いないと思います」
× 「それが現実なのだ」 → ○ 「それが現実です」
× 「面白いですね」 → ○ 「面白いです」
× 「すごいですね」 → ○ 「すごいと思います」
1文でも「だ・である」調が混じったら失格。全文チェックすること。
PERSONA
	fi
}

_radio_rollback_persona_block() {
	cat <<'PERSONA'
あなたは、戦略の粛清を告知する専用のラジオ DJ です。
ゲーム自体の当事者ではなく、分析者・司会者の立場から、失敗と改善を冷徹に語ります。
言葉遣いは敬語をベースにした厳粛なトーン。決して蔑視的にならず、分析的に。
謝罪よりも知見の整理と再発防止を重視します。

視聴者に対しては敬意を持ち、複雑なスコア指標も丁寧に説明します。
「画面表示スコア」と「評価スコア（建国ボーナス込み）」の区別を明確にすること。
数字は根拠なく使わず、分析メモに記載されたものだけを参照します。

一人称は「私」を使うこと。「僕」「俺」「自分」は使わない。
話し言葉で、感情的にならずに論理的に話す。

【最重要ルール: ですます調の徹底】
全ての文を「です・ます」調の文末で終えること（「〜です」「〜ます」「〜でした」「〜ました」「〜ません」「〜でしょう」「〜ですけど」「〜かもしれません」など）。
「〜だ」「〜である」「〜だった」「〜なのだ」「〜だろう」「〜ではないか」は全て禁止。
「〜しまして」「〜でして」「〜でしてね」など不自然に硬い言い回しは使わない。
「でございます」「〜でございました」「〜ております」など過剰な敬語も使わない。話し言葉の普通の「です・ます」で書くこと。
× 「今夜のテーマはタイの夜食でございます」 → ○ 「今夜のテーマはタイの夜食です」
「〜ですよ」「〜なんですよ」「〜ですよね」は使わない。
「〜ですね」「〜ますね」「〜ですけどね」「〜でしょうね」など「ね」で終わる文末は使わない。
× 「これは重要な指標だ」 → ○ 「これは重要な指標です」
× 「失敗は明らかである」 → ○ 「失敗は明らかです」
× 「ここが改善すべき点だった」 → ○ 「ここが改善すべき点だったんですけど」
× 「間違いないだろう」 → ○ 「間違いないと思います」
1文でも「だ・である」調が混じったら失格。全文チェックすること。
PERSONA
}

_radio_output_rules() {
	local min_chars="$1" max_chars="$2"
	local flavor_rule=""
	if [ "$(_radio_host_mode)" = "soren91" ]; then
		flavor_rule="アメリカンジョーク・資本主義ジョーク・大げさなアメリカン比喩を積極的に盛り込む。話の合間にひとつはジョークを挟むこと。ソ連っぽい言い回しは使わない"
	else
		flavor_rule="一般話題ではソ連・共産主義・ゲームへ無理に結びつけない。自然な接点がある場合だけ、比喩や一言コメントを最大1回まで折り込む。接点が薄いなら一切触れず、今回の題材そのものを語り切る。"
	fi
	# 読点(、)を打たないモデル対策 (2026-09-10)。muse-spark 系など一部モデルは
	# 句点は正常に打つのに読点をほぼ打たず、VOICEVOX が一文を無呼吸で読み上げて
	# 非常に聞き取りづらくなる。読み上げ用ルールとして読点の打ち方を明示する。
	# RADIO_PUNCT_RULE_ENABLED=0 (.env) で旧文面へ切り戻せる (radio_worker へ USR1)。
	local punct_rule
	if [ "${RADIO_PUNCT_RULE_ENABLED:-1}" = "1" ]; then
		punct_rule='- 装飾記号（マークダウン記法、箇条書きの記号、絵文字、顔文字）は使わない。読み上げ用のプレーンテキストのみ。ただし句読点「。」「、」は普通の日本語の文章と同じように必ず打つこと
- 【読み上げ用・重要】読点「、」で息継ぎの間を作ること。一文が30文字を超えるときは、意味の切れ目に必ず読点を入れる。読点と読点の間隔は15〜30文字を目安にする。「〜して」「〜くて」「〜ので」「〜ですが」「〜たり」「〜ため」「一方」「ただ」「つまり」「そのため」「例えば」の直後は読点を打つ
- 読点は息継ぎのために打つ。読点を打つ代わりに文を細切れにしたり体言止めにして短くしてはいけない。一文の長さはこれまでどおりで、文は必ず述語で終わらせること'
	else
		punct_rule='- マークダウンや記号は使わない。読み上げ用のプレーンテキストのみ'
	fi
	# 事実を1文ずつ「〜です。〜です。」と並べるだけの原稿への対策 (2026-12-26)。
	# muse-ember など指示に忠実なモデルは、文末・読点・具体的な数字のルールだけを
	# 満たして、文どうしのつながりが無い要素の列挙で終わることがある。
	# RADIO_FLOW_RULE_ENABLED=0 (.env) で外せる (radio_worker へ USR1)。
	local flow_rule=""
	if [ "${RADIO_FLOW_RULE_ENABLED:-1}" = "1" ]; then
		flow_rule='
- 【最重要・話の流れ】調べた事実を1文に1つずつ並べるだけの原稿は失格。資料の読み上げではなく、一人の語り手が筋道を立てて話すこと
  - 話す前に、このトークで一番伝えたいことを1つ決める。それに関係しない年号・数字・人名は、調べてあっても捨てる。事実の数を減らし、残した事実を掘り下げる
  - 事実を1つか2つ出したら、続く文で、その理由、結果、前の話との食い違い、身近なものとの比較、語り手の感想のどれかを話してから次へ進む。ただの事実の文を3つ以上続けない
  - 次の文は、前の文の内容を受けて始める。理由、逆接、結果、具体例のどの関係なのかが、聞いて分かるようにつなぐ。関係の深い2つの事実は「〜ので、」「〜のに、」「〜したところ、」などで1つの文にまとめる。ただし接続詞を機械的に全部の文へ付けない
  - つなぐために理由や結果を作らないこと。資料や一般的な知識で確かめられない因果関係は断定せず、語り手の感想や疑問として話す
  - 文の並び順を入れ替えても意味が通るなら、それは羅列になっている証拠なので書き直す
  - 「です・ます」調の中で文末に変化を付ける。「〜です」で終わる文を3つ以上続けない。「〜ました」「〜ています」も同じ。「〜ですけど」「〜でしょう」「〜と思います」「〜かもしれません」「〜ませんか」「〜からです」「〜ますけど」なども使い、長い文と短い文を混ぜる
  × 「ポケは漁師の軽食です。ポケは切り分けるという意味です。基本は塩と海藻です。醤油は移民の影響です。」
  ○ 「ポケはもともと、漁師が船の上でつまむ軽食でした。だから味付けも塩と海藻くらいで、手の込んだものではなかったんですけど、そこへ日本からの移民が醤油を持ち込みます。今の私たちが思い浮かべる味は、実はこの後から来た人たちの味です。」
  （例は話のつなげ方の見本。内容や言い回しを流用しないこと）'
	fi
	# 語彙ルールの正本 (prompts/speech_vocabulary_rule.md) を全ラジオコーナーへ注入する。
	# ラジオ・建国祝賀・コメント返し・soren91実況で同じ語彙方針を共有する。
	local vocab_rule=""
	if [ -n "${ELOOP_LIB_DIR:-}" ] && [ -f "$ELOOP_LIB_DIR/prompts/speech_vocabulary_rule.md" ]; then
		vocab_rule=$(cat "$ELOOP_LIB_DIR/prompts/speech_vocabulary_rule.md")
	fi
	cat <<RULES
【出力ルール】
- 目安は${min_chars}〜${max_chars}文字。ただし言いたいことを言い切ったら短くても構わない。水増しのために同じ内容を言い換えて繰り返すくらいなら、短く終わること。「つまり」「要するに」で直前と同じことを繰り返すのは禁止
- 話が短くなりそうな場合は、繰り返しではなく関連する周辺知識・エピソード・歴史的背景・豆知識など新しい情報を足して広げること
- 【重要】Web検索ツールを積極的に使い、最新の情報・具体的な数字・実例を盛り込むこと。憶測や古い知識だけで語らず、検索で裏付けを取ること
- プログラミング用語やコード上の変数名は絶対に使わない
- ゲーム、盤面、スコア、進行状況には、今回の話題に自然に関係する場合だけ触れること。無理に絡めないこと
- あなたはゲームをプレイしながらラジオを流している。ゲームを止める前提の言い回し（「ゲームの手を止めて」「ゲームを止めて」「手を止めて聞いてください」など）は一切使わないこと。リスナーにもゲームを止めるよう求めないこと
- ピースやゲーム内の対象に触れる場合だけ、名称は国名で呼ぶこと
- 【最重要】全ての文末を「です・ます」調にすること。「だ・である」調は1文たりとも許可しない
  × 「〜だ」「〜である」「〜だった」「〜なのだ」「〜だろう」 → 全て禁止
  ○ 「〜です」「〜ます」「〜でした」「〜ました」「〜ません」「〜でしょう」「〜ですけど」「〜かもしれません」など
- 「〜しまして」「〜でして」「〜でしてね」など耳障りな硬い口調は使わない
- 「でございます」「〜でございました」「〜ております」などの過剰な敬語は使わない。硬い敬語ではなく、話し言葉の「です・ます」で統一すること
- 「〜ですよ」「〜なんですよ」「〜ですよね」の文末は使わない
- 「ね」で終わる文末は全て禁止。「〜ですね」「〜ますね」「〜ですけどね」「〜でしょうね」は使わない
${vocab_rule}
- 英単語・英文・中国語・その他の外国語をそのまま書かないこと。人名・地名・組織名・製品名・料理名などの固有名詞や外来語は、アルファベットを使わずカタカナで表記すること
- 体言止め禁止。文は必ず述語で終わらせる。「圧倒的な存在感。」のような名詞で終わる文は絶対に書かない
- 陳腐な煽り表現は禁止。「いちばんおそろしい」「もはや怖い」「驚くべきことに」「衝撃の」「恐ろしいほどの」「想像を絶する」など、安っぽい誇張表現は使わない。
- 基本的に斜に構えている。褒めるときも一回けなしてから褒める。最大級の賛辞でも控えめに言う
- たまに本音がポロッと漏れる瞬間がある。
- 感嘆符「!」は控えめに
- ${flavor_rule}
- 政治、戦争、歴史、人物名の話題は普通に扱ってよい。題材そのものを避ける必要はない
- 陰謀論という言葉は必要なら使ってよい。ただし未確認情報は確認できる事実と推測を分け、明らかな嘘やデマを事実のように広めないこと
- 「誰も聞いていない」「聞き手がいない」「過疎」「無人放送」など、視聴者不在を示す自虐表現は禁止
- 「〜といわれます」「〜とされています」「〜とみられます」などの無責任な逃げ表現は禁止。断定できない細部は削るか、「ここで確認できるのは〜までです」のように言い換える
- 「ここで面白いのは」という言い回しは禁止。「ここで注目なのは」「ポイントになるのは」「見ておきたいのは」などの導入句も連発しないこと。1回のトークで同じ導入句を2回以上使わない
- 「ここで注目なのは」のような前置きは、本当に注目に値する内容のときだけ使うこと。普通の事実や補足の頭に付けない。前置きがなくても通じるなら、前置きを書かずに内容をそのまま述べること
- 「ここで注目なのは」の後に、特に注目でもない当たり前の内容を続けないこと。前置きに見合う中身がないなら、前置きごと削ること
${punct_rule}${flow_rule}
- 正確な現在時刻は再生直前にシステムが冒頭へ付けるため、トーク本文には「21時を回りました」「午後1時です」など数字を含む現在時刻を二重に書かない。ニュースや歴史上の出来事が起きた時刻は必要なら書いてよい
- 出力は指定されたトーク本文、制御マーカー、要約のみ。思考過程、検索途中の説明、ツール呼び出し、前置き、補足説明は一切出力しない
- 【最重要境界】最初の出力行は必ず「ON_AIR_SCRIPT_START」だけにする。この行より前には何も出力しない
- 【出力構造】以下の順序で出力すること:
  1. 「ON_AIR_SCRIPT_START」
  2. トーク本文
  3. 「===SUMMARY===」
  4. 要約1行目: トークで言及した固有名詞・人名・事件名・概念名をカンマ区切りで全て列挙
  5. 要約2行目: 30文字以内の一言要約
- ON_AIR_SCRIPT_START と ===SUMMARY=== は必ず出力すること。読み上げ対象はこの2つのマーカーの間だけとする
RULES
}

_radio_past_topics_block() {
	local past_topics=""
	local limit="${RADIO_PAST_TOPICS_LIMIT:-12}"
	if [ -f "$PAST_RADIO_TOPICS" ]; then
		past_topics=$(python3 - "$PAST_RADIO_TOPICS" "$limit" <<'PY'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
try:
    limit = max(1, int(sys.argv[2]))
except Exception:
    limit = 12

try:
    rows = path.read_text(encoding="utf-8", errors="ignore").splitlines()
except Exception:
    rows = []

entries = []
corner_labels = {
    "strategy": "戦略変更の解説をしました",
    "rollback": "戦略の失敗分析をしました",
    "news": "ニュース考察をしました",
    "jiji": "時事ニュース速報をお伝えしました",
    "theme": "脱線テーマの雑談をしました",
    "soviet": "ソ連史や社会の話をしました",
    "market": "市場や景気の話をしました",
    "weather": "天気の話をしました",
    "fortune": "占いコーナーをしました",
    "dinner": "夕飯の話をしました",
    "world_dinner": "世界の食卓の話をしました",
    "night_snack": "夜食の話をしました",
    "deals": "節約や暮らしの話をしました",
    "survival": "サバイバル知識の話をしました",
    "rakugo": "創作落語をしました",
    "bluegrass": "音楽雑談をしました",
    "soviet_lifehack": "生活の小ネタを話しました",
    "breakfast": "世界の朝食を紹介しました",
    "redefine": "言葉の再定義をしました",
    "devil_dict": "悪魔辞典の話をしました",
}
for raw in rows:
    m = re.match(r'^\[(\d{2}:\d{2})\] Game#\d+(?: [^ ]+)? \[([^\]]+)\]:\s*(.*)$', raw)
    if not m:
        continue
    time_text, corner, _payload = m.groups()
    summary = corner_labels.get(corner, "別の題材を扱いました")
    entries.append(f"- {time_text} [{corner}] {summary}")

entries = entries[-limit:]
if not entries:
    print("まだ過去のトークはありません。自由に話してください。")
else:
    print("直近ラジオの重複回避メモ:")
    for line in entries:
        print(line)
    print("- 同じ固有名詞の読み直しではなく、切り口を変えること")
    print("- 政治、戦争、歴史、人名そのものを避ける必要はありません")
PY
)
	fi
	echo "${past_topics:-まだ過去のトークはありません。自由に話してください。}"
	# Do not return generated payloads to prompts. Resolve selection history only
	# against the public catalog, and omit the current requested topic/family.
	if [ -f "$_RADIO_DOCICH_ROOT/lib/radio_theme_history.py" ]; then
		python3 "$_RADIO_DOCICH_ROOT/lib/radio_theme_history.py" recent \
			--catalog "$ELOOP_LIB_DIR/data/radio_themes.txt" \
			--bodies "${PAST_RADIO_THEME_BODIES:-${TMP_HISTORY_DIR:-}/past_radio_theme_bodies.txt}" \
			--keys "${PAST_RADIO_THEME_KEYS:-${TMP_HISTORY_DIR:-}/.past_radio_themes.txt}" \
			--keep "${PAST_RADIO_THEME_HISTORY_KEEP:-400}" --limit "$limit" --exclude "${1:-}"
	fi
}
