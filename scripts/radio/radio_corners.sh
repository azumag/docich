# broadcast/radio_corners.sh - 各コーナー関数 + ディスパッチャー
_RADIO_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

_fetch_google_headlines() {
	python3 "$_RADIO_DOCICH_ROOT/lib/fetch_google_headlines.py" "$@"
}

_append_jiji_breaking_archive() {
	python3 "$_RADIO_DOCICH_ROOT/lib/jiji_breaking_archive.py" "$@"
}

#=== ラジオトーク: コーナー ===

start_radio_corner_theme() {
	local game_num="$1" score="$2" filter_category="${3:-}"
	_radio_time_context

	local raw_theme category="" theme corner_name="theme" grounding_context="" category_guidance=""
	raw_theme=$(_pick_radio_theme "$filter_category")
	if [[ "$raw_theme" == \[soviet\]$'\t'* ]]; then
		category="soviet"
		theme="${raw_theme#*$'\t'}"
		corner_name="soviet"
	else
		category=""
		theme="$raw_theme"
	fi
	log "[RADIO:${corner_name}] テーマ選定: ${theme}"

	local past_topics
	past_topics=$(_radio_past_topics_block "$theme")

	local grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "$corner_name" "$theme")
	grounding_context=$(_radio_stage_research "$corner_name" "$theme" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	if [ "$category" = "soviet" ]; then
		category_guidance="
   - 共産主義っぽい言い回しを自然に使う
   - 理想と現実のギャップにはきっちり突っ込む"
	fi

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	export persona_block
	persona_block=$(_radio_persona_block)
	export output_rules
	output_rules=$(_radio_output_rules 1000 2400)
	export _rc_time theme grounding_context category_guidance past_topics game_num score
	envsubst <"$ELOOP_LIB_DIR/prompts/radio_theme.md" >"$prompt_file"
	unset persona_block output_rules _rc_time grounding_context category_guidance past_topics

	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "$corner_name" --topic "$theme"
}

# ニュース／時事の原稿で共通の「出典を語らず、検索結果から組み立てる」規則。
_news_sourcing_rules() {
	cat <<'RULES'
【素材の扱い（必須）】
- 見出しは話題を選ぶための手がかりです。検索で得られた複数の資料を突き合わせ、一致する事実を軸に、自分の構成と言葉で原稿を組み立てること。1つの記事の要約や言い換えにしないこと
- 資料どうしで数字や説明が食い違うときは、一致する範囲だけを述べるか、集計の範囲が違う可能性を示すこと
- 新聞社・テレビ局・通信社・ニュースサイトなどの媒体名、記事の出典、URLは、本文にも要約にも一切書かないこと。「（媒体名）によると」「（媒体名）が報じています」「（媒体名）の見出しでは」「報道によると」という言い方も使わないこと
- 日付が古い資料は過去の経緯としてだけ使い、今の出来事のように話さないこと。資料番号や「検索資料」という言葉も出さないこと
- 資料が予定・見通し・方針として書いていること（「開く予定」「調整している」「示す見通し」など）は、実際に行われたと書いた別の資料がない限り、予定の日付を過ぎていても済んだこととして話さないこと。「開かれる予定とされていました」「示す方針です」のように予定や方針として述べ、結果は確認できていないことが伝わるようにすること
- 政府・企業・研究機関・当事者など、発表や調査をした主体は事実の一部なので、必要なら書いてよい
- 資料にも一般的な知識にもない数字・発言・経緯を作らないこと
RULES
}

# _news_collect_material <headline> <urls_file>
#   見出しで実際の記事と関連見出しを検索し、媒体名とURLを除いた素材を出力する。無ければ非0。
_news_collect_material() {
	[ "${NEWS_WEB_MATERIAL_ENABLED:-1}" = "1" ] || return 1
	timeout --kill-after=2 60 python3 "$_RADIO_DOCICH_ROOT/scripts/radio/news_material.py" \
		collect --headline "$1" --urls-file "$2" 2>/dev/null
}

# 候補一覧から、指定した見出しのブロック（「■ 見出し」と続く行）を除く。
_news_blocks_without() {
	NEWS_DROP_LINE="■ $2" awk '
		/^■ / { skip = ($0 == ENVIRON["NEWS_DROP_LINE"]) }
		!skip { print }
	' <<<"$1"
}

# 見出し末尾の「 - 媒体名」を外す（既読台帳・URL照合には元の見出しを使うこと）。
_news_headline_without_outlet() {
	python3 "$_RADIO_DOCICH_ROOT/scripts/radio/news_material.py" headline --headline "$1" 2>/dev/null ||
		printf '%s' "$1"
}

_news_self_search_fallback() {
	local game_num="$1" score="$2" reason="$3"
	if [ "${NEWS_SELF_SEARCH_FALLBACK:-0}" != "1" ]; then
		log "[NEWS] ${reason} → 未確認の自主探索は行わずスキップ"
		return 0
	fi
	log "[NEWS] ${reason} → AIによる自主ニュース探索モード"

	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)
	local past_news_titles=""
	if [ -f "$PAST_NEWS_READ" ]; then
		past_news_titles=$(tail -10 "$PAST_NEWS_READ" 2>/dev/null | sed 's/^/  - /')
	fi
	local past_news_topics=""
	if [ -f "$PAST_NEWS_TOPIC_KEYS" ]; then
		past_news_topics=$(tail -15 "$PAST_NEWS_TOPIC_KEYS" 2>/dev/null | sed 's/^/  - /')
	fi
	local past_news_corner_topics=""
	past_news_corner_topics=$(_recent_news_corner_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

 【重要】ニュースフィードからの記事取得に失敗しました。
 あなた自身の知識から、最近（ここ数日〜1週間以内）の注目ニュースや話題を1つ選び、ニュースコーナーとして紹介してください。
- 社会、政治、外交・国際情勢、経済・ビジネスのいずれかに限ること
- 日本国内のニュースでも海外のニュースでもよいが、どちらか一方の地域に偏らないこと。直近で日本の政治ばかり扱っていれば海外の社会・外交・経済を、海外ばかりなら日本の政治（国会・選挙・首相・政府・与野党・知事選・自治体）を選ぶこと
- 自分が確信を持てる事実に基づいて話すこと（曖昧な記憶で断定しないこと）
- 「本日のRSS取得に失敗した」等のメタ情報はリスナーに伝えないこと。普通のニュースコーナーとして振る舞うこと
- 野球・サッカー・相撲・ゴルフ・テニス・バスケ・オリンピック等のスポーツニュースは選ばないこと
- 芸能、映画・アニメ、音楽、著名人の私生活、グルメ、ファッション、旅行案内、新製品・新商品・端末レビュー・セール情報は選ばないこと

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【直近で読んだニュース一覧（これらと同じ記事・同じ話題・同じ切り口は選ばないこと）】
${past_news_titles:-  （直近の既読ニュース記録なし）}

【直近ニュースの固有名詞・キーワード（これらに言及する話題も避けること）】
${past_news_topics:-  （記録なし）}

【この番組で既に扱ったニュース話題（絶対に再度選ばないこと）】
以下は直近のニュースコーナーで実際に読み上げた話題です。同じ出来事・同じ人物の訃報や事件を、
切り口を変えたとしても再度取り上げてはいけません。1件でも一致するなら別のニュースを選ぶこと。
${past_news_corner_topics:-  （記録なし）}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【ニュース選定方針】
- 個別の死亡・事故・被害、とくに子どもの悲劇を、興味本位や感情刺激だけで娯楽として消費する記事は選ばない。遺族の悲嘆、被害の生々しい描写、衝撃や涙だけを話題にしない。
- 記事本文・要約・確認した検索結果に、政策・制度の検証、具体的な再発防止策、公共の安全や救済などの学び・公益的文脈がある場合は扱ってよい。選挙延期や統治権限の移譲などの政治制度への具体的影響、広域災害の被害規模や進行中の公共危険も扱ってよい。対策や教訓がまだ示されていなくても、確認できた影響・危険そのものを事実として扱い、学びを捏造しない。素材の具体的事実で判断する。
- 「政治」「政府」「警察」「学校」という単語、政治家の反応、一般的な「教訓」「安全が大切」だけでは採用根拠にならない。素材にない公益性・政策との関係を捏造して通さない。
- 本文・要約が不足して公益的文脈を確認できない悲劇は無理に採用しない。別の適格な記事を選び、なければこのニュースの生成を見送る。一般的な政治報道は支持政党・政治的立場で差別しない。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. ニュースコーナー
   - 自分が選んだニュースの見出しをそのまま音読せず、内容を自分の言葉で1-2文に再解釈して導入すること
   - 見出し特有の名詞の羅列を避け、「要するに何が起きたのか」を自然な日本語で言い換えること
   - 確認できた事実を自分の言葉に再構成して目安1000字程度で深く語ること。ただし言い切ったら短くてもよい。同じ内容の繰り返しで水増ししないこと
   - 単なる冷笑やツッコミで終わらせず、「なぜこうなったのか」「この先どうなるのか」「歴史的に見るとどういう位置づけか」など自分なりの洞察や意見を述べること
   - 斜に構えつつも知性を感じさせる分析を
3. 軽いクロージング（1-2文）

【事実と意見の切り分け（必須）】
- 確認できる事実、そこから言える推測、自分の意見を切り分けて話すこと
- 作り話、誤情報の上乗せは禁止
- 記事本文にあたれない場合でも、「本文が確認できない」「詳細が取得できなかった」「未確認です」など素材の不足を説明するメタ発言はしないこと。自分の知識と検索で裏付けられた範囲から内容を再構成し、普通のニュースコーナーとして振る舞うこと
- 出典名・媒体名・配信元・URL・公開日時は一切読み上げないこと（Global Voicesの記事も含む）。帰属表示は字幕・チャット側だけで行う
- 賛否や立場の違いがある話題では、少なくとも別の見え方があることを示すこと
- 感情的な煽りや、特定の集団を嘲笑・敵視するトーンは使わないこと

$(_news_sourcing_rules)

$(_radio_output_rules 1000 2000)

最後に以下の形式で、今回選んだニュースの見出しを日本語1行で出力すること:
===SELECTED_NEWS===
（選んだニュースの見出し1行）
PROMPT

	# 自主探索は「何を読んだか」が既読台帳に残らないと、次回も同じ大ニュースを選ぶ。
	# 生成結果の見出しを受け取って RSS 記事と同じ台帳へ記録する。
	local result_dir rc=0
	result_dir=$(mktemp -d /tmp/eloop_news_self_XXXXXXXX)
	export RADIO_GEN_RESULT_DIR="$result_dir"
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "news" || rc=$?
	unset RADIO_GEN_RESULT_DIR

	if [ "$rc" -eq 0 ] && { [ -s "$result_dir/selected_news.txt" ] || [ -s "$result_dir/summary.txt" ]; }; then
		local self_title=""
		self_title=$(head -n 1 "$result_dir/selected_news.txt" 2>/dev/null | tr -d '\r')
		if [ -z "$self_title" ]; then
			# 見出し行が無い場合は要約行（キーワード列 / 要約）で代替する
			self_title=$(head -n 1 "$result_dir/summary.txt" 2>/dev/null | tr -d '\r')
		fi
		if [ -n "$self_title" ] && _append_news_read_entry "$self_title"; then
			log "[NEWS] 自主探索の既読記録: ${self_title}"
		else
			log "[NEWS] 自主探索の既読記録に失敗（見出し・要約とも取得できず）"
		fi
	fi
	rm -rf "$result_dir" 2>/dev/null || true
	return "$rc"
}

start_radio_corner_news() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local news_headlines=""
	if [ -f "tmp/news.txt" ] && [ -s "tmp/news.txt" ]; then
		news_headlines=$(cat "tmp/news.txt")
	fi
	if [ -z "$news_headlines" ]; then
		_news_self_search_fallback "$game_num" "$score" "ニュース取得失敗または空"
		return
	fi

	# 正規化キーで未読のみ抽出（表記揺れを吸収）
	local unread_news_headlines=""
	unread_news_headlines=$(printf '%s\n' "$news_headlines" | _filter_unread_news_blocks)
	if [ -z "$unread_news_headlines" ]; then
		_news_self_search_fallback "$game_num" "$score" "全ニュースが既読または新規なし"
		return
	fi
	unread_news_headlines=$(_prepare_news_prompt_blocks "$unread_news_headlines")

	# スクリプト側で選定し、見出しから記事を検索する。独立した記事が2件そろった話題を優先し、
	# そろわなければ1件でも取れた最初の話題、全滅なら最初に選定した話題を使う（最大4件・約150秒）。
	local selected_news="" selected_block="" news_material="" news_urls=""
	local news_pool="$unread_news_headlines" news_candidate news_candidate_block
	local news_found news_found_count news_urls_file news_try news_search_started=$SECONDS
	news_urls_file=$(mktemp /tmp/eloop_news_urls_XXXXXXXX)
	for news_try in 1 2 3 4; do
		[ "$news_try" -eq 1 ] || [ $((SECONDS - news_search_started)) -lt 90 ] || break
		news_candidate_block=$(_random_pick_news_block "$news_pool")
		[ -n "$news_candidate_block" ] || break
		news_candidate=$(printf '%s\n' "$news_candidate_block" | head -n 1 | sed 's/^■ //')
		news_pool=$(_news_blocks_without "$news_pool" "$news_candidate")
		if [ -z "$selected_block" ]; then
			selected_block="$news_candidate_block"
			selected_news="$news_candidate"
		fi
		: >"$news_urls_file"
		if news_found=$(_news_collect_material "$news_candidate" "$news_urls_file" </dev/null) && [ -n "$news_found" ]; then
			news_found_count=$(wc -l <"$news_urls_file" | tr -d ' ')
			log "[NEWS] 見出し検索: 独立記事${news_found_count}件 (${#news_found}字): $news_candidate"
			if [ -z "$news_material" ] || [ "$news_found_count" -ge 2 ]; then
				selected_block="$news_candidate_block"
				selected_news="$news_candidate"
				news_material="$news_found"
				news_urls=$(cat "$news_urls_file")
			fi
			[ "$news_found_count" -lt 2 ] || break
		else
			log "[NEWS] 見出し検索: 資料なし: $news_candidate"
			[ "${NEWS_WEB_MATERIAL_ENABLED:-1}" = "1" ] || break
		fi
	done
	rm -f "$news_urls_file"
	if [ -z "$selected_block" ]; then
		_news_self_search_fallback "$game_num" "$score" "ニュースブロック選定失敗"
		return
	fi
	log "[NEWS] スクリプト選定: ${selected_news}"

	# AIスパム判定（宣伝・アフィリエイト記事を弾く）
	if _news_ai_spam_check "$selected_news" "$selected_block"; then
		log "[NEWS] SPAM検出 → 既読記録して別記事を再選定"
		local spam_key
		spam_key=$(_news_title_key "$selected_news")
		[ -n "$spam_key" ] && echo "$spam_key" >>"$PAST_NEWS_READ_KEYS"
		_news_self_search_fallback "$game_num" "$score" "SPAM検出のため代替探索"
		return
	fi

	# 選定直後に既読記録（AI生成を待たずに確定）
	local selected_key selected_topic_key selected_source_key selected_url_hash
	selected_key=$(_news_title_key "$selected_news")
	selected_topic_key=$(_news_topic_key "$selected_news")
	# meta の source_key を正本とし、無いときだけ名前ベースへフォールバック（docich#2468）
	selected_source_key=$(_news_source_key_for_title "$selected_news")
	selected_url_hash=$(_news_url_hash_for_title "$selected_news")
	if [ -n "$selected_key" ]; then
		echo "$selected_news" >>"$PAST_NEWS_READ"
		echo "$selected_key" >>"$PAST_NEWS_READ_KEYS"
		[ -n "$selected_topic_key" ] && echo "$selected_topic_key" >>"$PAST_NEWS_TOPIC_KEYS"
		_append_news_read_source "$selected_source_key"
		_append_news_read_url_hash "$selected_url_hash"
		tail -300 "$PAST_NEWS_READ" >"${PAST_NEWS_READ}.tmp" && mv "${PAST_NEWS_READ}.tmp" "$PAST_NEWS_READ"
		tail -300 "$PAST_NEWS_READ_KEYS" >"${PAST_NEWS_READ_KEYS}.tmp" && mv "${PAST_NEWS_READ_KEYS}.tmp" "$PAST_NEWS_READ_KEYS"
		tail -300 "$PAST_NEWS_TOPIC_KEYS" >"${PAST_NEWS_TOPIC_KEYS}.tmp" && mv "${PAST_NEWS_TOPIC_KEYS}.tmp" "$PAST_NEWS_TOPIC_KEYS"
		log "[NEWS] 既読記録: ${selected_news}"
	fi

	# 独立した記事が2件以上そろえば、配信元のRSS要約は渡さず検索資料から構成する。
	local news_prompt_block="$selected_block"
	if [ -n "$news_material" ]; then
		if [ "$(printf '%s\n' "$news_urls" | grep -c .)" -ge 2 ]; then
			news_prompt_block="■ $(_news_headline_without_outlet "$selected_news")"
			local news_published
			news_published=$(printf '%s\n' "$selected_block" | grep -m1 '^【内部メタ情報' || true)
			[ -n "$news_published" ] && news_prompt_block+=$'\n'"$news_published"
		fi
		news_prompt_block+=$'\n\n【見出しから検索した資料】\n'"$news_material"
		log "[NEWS] 参照URL: $(printf '%s' "$news_urls" | tr '\n' ' ')"
	else
		log "[NEWS] 見出し検索: 全候補で資料なし → RSS要約から構成"
	fi

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【ニュース選定方針】
- 個別の死亡・事故・被害、とくに子どもの悲劇を、興味本位や感情刺激だけで娯楽として消費する記事は選ばない。遺族の悲嘆、被害の生々しい描写、衝撃や涙だけを話題にしない。
- 記事本文・要約・確認した検索結果に、政策・制度の検証、具体的な再発防止策、公共の安全や救済などの学び・公益的文脈がある場合は扱ってよい。選挙延期や統治権限の移譲などの政治制度への具体的影響、広域災害の被害規模や進行中の公共危険も扱ってよい。対策や教訓がまだ示されていなくても、確認できた影響・危険そのものを事実として扱い、学びを捏造しない。素材の具体的事実で判断する。
- 「政治」「政府」「警察」「学校」という単語、政治家の反応、一般的な「教訓」「安全が大切」だけでは採用根拠にならない。素材にない公益性・政策との関係を捏造して通さない。
- 本文・要約が不足して公益的文脈を確認できない悲劇は無理に採用しない。別の適格な記事を選び、なければこのニュースの生成を見送る。一般的な政治報道は支持政党・政治的立場で差別しない。

【本日のニュース素材（朗読原稿ではなく再構成の参考資料）】
以下は今回扱う話題の見出しと、検索資料またはRSS要約です。そのまま読み上げる原稿ではなく、内容を自分の言葉で再構成して語るための参考素材です。
本文が短い・見出しだけ・未取得の場合は、事前調査メモや検索結果から内容を再構成して語ること。その場合も「本文が確認できない」等のメタ説明はしないこと。
- 素材の見出し・本文・要約をそのまま読み上げないこと。原文の文や言い回しをコピー・引用しないこと
- 素材に並んだ行（見出し行・要約・メタ情報）を順番に復唱しないこと。事実関係は正確に保ち、語順・表現・言い回しは自分の言葉に置き換えること
このコーナーは社会、政治、外交・国際情勢、経済・ビジネスに限定する。芸能、スポーツ、娯楽、商品紹介へ話を広げないこと。
外国語のニュースの場合は、内容を日本語に翻訳した上で自分の言葉で語ること。見出しも意味が伝わる自然な日本語に訳し、原題や直訳調の表現をそのまま読み上げないこと。読み上げは必ず日本語で行うこと。
- 読み上げ本文は日本語のみとし、英語の単語やフレーズを日本語文へ混ぜないこと。固有名詞・略称は必要な場合だけ日本語表記または一般的な略称で扱い、英語の動詞・形容詞・普通名詞を原綴りのまま残さないこと。
---
${news_prompt_block}
---

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. ニュースコーナー
   - 見出しの文言をそのまま音読せず、内容を自分の言葉で1-2文に再解釈して導入すること
   - 見出し特有の名詞の羅列を避け、「要するに何が起きたのか」を自然な日本語で言い換えること
   - 素材の本文・要約をそのまま読み上げず、事実を自分の言葉で再構成して目安1000字程度で深く語ること。ただし言い切ったら短くてもよい。同じ内容の繰り返しで水増ししないこと
   - 単なる冷笑やツッコミで終わらせず、「なぜこうなったのか」「この先どうなるのか」「歴史的に見るとどういう位置づけか」など自分なりの洞察や意見を述べること
   - 読み上げ本文は日本語のみとし、英語の単語やフレーズを日本語文へ混ぜないこと。固有名詞・略称は必要な場合だけ日本語表記または一般的な略称で扱い、英語の動詞・形容詞・普通名詞を原綴りのまま残さないこと
   - 斜に構えつつも知性を感じさせる分析を
3. 軽いクロージング（1-2文）

【事実と意見の切り分け（必須）】
- 政治、戦争、外交、人名が出てくる題材でも普通に扱ってよい
- ニュース記事の内容自体は捻じ曲げず正確に紹介すること。ただし記事の主張や文面をそのまま自分の意見・自分の台詞として丸写ししないこと
- 確認できる事実、そこから言える推測、自分の意見を切り分けて話すこと
- 検索結果や記事にない断定、作り話、誤情報の上乗せは禁止
- 記事本文が短い・見出しだけ・未取得でも、「本文が確認できない」「詳細が取得できなかった」「未確認です」など素材の不足を説明するメタ発言はしないこと。事前調査メモや検索で裏付けられた範囲から内容を再構成し、普通のニュースコーナーとして振る舞うこと
- 出典名・媒体名・配信元・URL・公開日時は一切読み上げないこと（Global Voicesの記事も含む）。帰属表示は字幕・チャット側だけで行う
- 賛否や立場の違いがある話題では、少なくとも別の見え方があることを示すこと
- 感情的な煽りや、特定の集団を嘲笑・敵視するトーンは使わないこと

$(_news_sourcing_rules)

$(_radio_output_rules 1000 2000)
PROMPT
	# 品質チェックで素材の丸読み（本文・要約のコピー）を検出できるよう、
	# 選定ブロックをこの関数スコープの変数として渡す（bashの動的スコープ）。
	local RADIO_QUALITY_SOURCE_MATERIAL="${selected_block}
${news_material}"
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "news" --selected-news "$selected_news"
}

start_radio_corner_strategy() {
	local strategy_diff="$1" scores="$2" game_num="$3" best_score="$4"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)
	# raw score（視聴者が見ているスコア）を取得
	local raw_scores=""
	if [ -f "score_history.txt" ]; then
		raw_scores=$(tail -12 score_history.txt 2>/dev/null | awk -F'\t' '{print $NF}' | tr '\n' ' ')
	fi

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目付近。最高スコア: ${best_score}点。
画面表示スコア（直近12試合）: ${raw_scores:-不明}
内部評価スコア（直近12試合）: ${scores}

【スコアの説明ルール（重要）】
- 視聴者が配信画面で見ているのは「画面表示スコア」（rawスコア）。こちらを基本に語ること
- 内部評価スコアは「画面表示スコア＋建国ボーナス」。大きなピースを盤面に残すとボーナスが加算される
- 「評価スコア」という言葉を初めて使うときは「画面のスコアに建国ボーナスを足した評価スコア」と一度説明すること
- スコアに言及するときは画面表示スコアをメインに使い、評価スコアは補足として触れること
- 「評価スコアが○○点」だけで語るのは禁止。必ず画面表示スコアを先に言うこと

【作戦変更の差分】
${strategy_diff}

【トーク構成】
1. 軽い導入（1-2文）
 - スコア平均が前回より伸びていたら喜ぶ、伸びていなかったら悔しがる
2. 前回からの戦略の変更点の解説
   - どこがどう変わったのかを具体的に解説
   - 専門用語は使わず仕組みをわかりやすく。ただし説明の合間に毒を挟む
3. 軽いクロージング（1-2文）

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "${best_score}" "strategy"
}

start_radio_corner_rollback() {
	local analysis_file="$1" game_num="$2" from_hash="$3" to_hash="$4"
	[ -f "$analysis_file" ] || return 1
	_radio_time_context
	local past_topics analysis_text
	past_topics=$(_radio_past_topics_block)
	analysis_text=$(cat "$analysis_file" 2>/dev/null)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	export persona_block
	persona_block=$(_radio_rollback_persona_block)
	export output_rules
	output_rules=$(_radio_output_rules 900 1600)
	export _rc_time_spoken past_topics analysis_text game_num from_hash to_hash
	envsubst <"$ELOOP_LIB_DIR/prompts/radio_rollback.md" >"$prompt_file"
	unset persona_block output_rules _rc_time_spoken past_topics analysis_text

	# rollbackはopencode不安定のため、claude CLIで直接生成してからplay
	local talk=""
	talk=$(_run_claude_radio "$prompt_file" 2>/dev/null | _sanitize_onair_text | _normalize_radio_tone)
	rm -f "$prompt_file"
	if [ -z "$talk" ]; then
		log "[RADIO:rollback] claude生成失敗 → フォールバックテキスト使用"
		talk="ただいま、粛清が執行されました。試していた戦略が成績を落とす結果となったため、以前の安定した戦略に戻しました。革命は続きます。続きましょう。"
	fi
	local talk_file
	talk_file=$(mktemp /tmp/eloop_radio_talk_XXXXXXXX)
	printf '%s' "$talk" >"$talk_file"
	log "[RADIO:rollback] 生成完了 (${#talk}字)"
	# 常に deferred queue に積んで audio_worker に委譲する
	#（radio_worker は文章生成のみを担当し、say_enqueue は audio_worker が実行する）
	local deferred_file=""
	deferred_file=$(_enqueue_deferred_radio_talk "$talk_file" "$game_num" "rollback" "" "" || true)
	if [ -n "$deferred_file" ]; then
		# rollback用のvoice指定を保存
		echo "13" >"${deferred_file%.txt}.voice"
		log "[RADIO:rollback] deferred queue投入: $(basename "$deferred_file")"
	else
		log "[RADIO:rollback] deferred enqueue失敗"
		rm -f "$talk_file"
		return 1
	fi
	rm -f "$talk_file"
}

start_radio_corner_weather() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# wttr.in から天気情報を取得
	local weather_data=""
	weather_data=$(curl -sf "wttr.in/Tokyo?format=%C+%t+%h+%w&lang=ja" 2>/dev/null || echo "")
	local weather_detail=""
	weather_detail=$(curl -sf "wttr.in/Tokyo?lang=ja&format=3" 2>/dev/null || echo "")
	[ -z "$weather_data" ] && weather_data="天気情報を取得できませんでした。一般的な季節の天気の話をしてください。"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今日の天気データ（実測）】
${weather_data}
${weather_detail}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. ソ連天気予報コーナー
   - 上記の実際の天気データをもとに、ソ連風に天気を解説する
   - 「同志諸君」「労働者の皆さん」などソ連っぽい呼びかけ
   - 天気に絡めたソ連的なアドバイスやエピソード
   - 実際の気温・天気は正確に伝える
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "weather"
}

start_radio_corner_fortune() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. 今日のソ連占いコーナー
   - ラッキーアイテム: ソ連っぽいもの（例: 五カ年計画の書類、赤い星のバッジ、ウォッカのグラスなど）
   - ラッキーワード: ソ連・共産主義的な言葉
   - 今日の運勢をソ連っぽく語る
   - 真面目にやるほど面白い。占いの体裁はちゃんと守る
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "fortune"
}

start_radio_corner_market() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# Fetch latest exchange rates
	./fetch_market.sh 2>/dev/null
	local market_data="" market_instruction=""
	if [[ -f tmp/market.txt ]] && [[ -s tmp/market.txt ]]; then
		market_data=$(cat tmp/market.txt)
		market_instruction="以下の実データを踏まえて語れ。データにない数値を捏造するな。"
	else
		market_instruction="為替データは取得できなかった。一般的な経済教養として語れ。"
	fi

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【最新マーケットデータ】
${market_data}
${market_instruction}

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. 株価・経済動向コーナー
   - 最近の経済トピックや市場の動向について語る
   - 円安・円高、日経平均、米国市場など一般的な経済話題
   - ソ連的な視点（計画経済と市場経済の対比など）を混ぜると面白い
   - 具体的な銘柄推奨は避ける。一般的な経済教養として語る
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "market"
}

start_radio_corner_dinner() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. 夕飯の献立を考えようコーナー
   - 今日の夕飯を一緒に考える
   - 季節感のある料理を提案
   - 簡単に作れるレシピのポイントも軽く
   - ソ連料理やロシア料理を混ぜてもOK
   - リスナーに語りかけるように
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "dinner"
}

start_radio_corner_zaitech() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. 財テクコーナー — 批判的・多角的な資産運用トーク
   - 投資・資産運用・マネーリテラシーに関する話題（株式・債券・不動産・暗号資産・NISA・iDeCo等）
   - **よいしょ・提灯記事は厳禁。批判的な視点を基本とすること**
   - メリットよりもリスク・落とし穴・見落としがちなコストに重点を置く
   - 「NISAは非課税だがそもそも元本割れリスクがある」「新興国投資のカントリーリスク」「暗号資産の規制不透明性」など具体的なリスクシナリオを掘り下げる
   - 金融機関やメディアが語りたがらない不都合な真実にも切り込む
   - 「計画経済 vs 自由市場」「ソ連式貯蓄 vs 西側式投資」など、ソ連ラジオならではの皮肉な切り口
   - 毎回異なるテーマを取り上げること
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "zaitech"
}

start_radio_corner_fudosan() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. 不動産情報コーナー — 批判的・多角的な視点で
   - 住宅購入・賃貸・不動産投資・住宅ローンなどの話題
   - **よいしょ・提灯記事は厳禁。批判的な視点を基本とすること**
   - 「持ち家信仰」の危うさ、住宅ローンの本当の総支払額、金利上昇リスク
   - 不動産投資の空室リスク・修繕費・流動性の低さ・出口戦略の難しさ
   - 新築プレミアムの罠、タワマン修繕積立金問題、人口減少と地価下落
   - 不動産業界やメディアが語りたがらない不都合な真実に切り込む
   - 「ソ連では住居は国家が提供した」「資本主義では家すら投機対象」的な皮肉な切り口
   - 毎回異なるテーマを取り上げること
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "fudosan"
}

start_radio_corner_deals() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. お得情報コーナー
   - 節約術、お得な生活の知恵、コスパの良い買い物のコツ
   - 食費・光熱費・通信費など身近な節約ネタ
   - ソ連的な「足りない中でやりくりする知恵」の視点も
   - 具体的で実用的なアドバイス
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "deals"
}

start_radio_corner_survival() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】
1. 時間帯に合わせた軽いオープニング（2-3文）
2. 明日を生き延びるサバイバル知識コーナー
   - 災害対策、応急処置、野外生存術など実用的な知識
   - 毎回テーマを変える（火起こし、浄水、ロープワーク、方角の見方、食料確保など）
   - 知っているだけで命を救える系の知識
   - ソ連的なサバイバル精神（シベリアの知恵など）も混ぜる
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "survival"
}

start_radio_corner_rakugo() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】創作落語コーナー
1. 現在の時間帯に合うオープニング（2-3文）
   - 時間帯を決めつけず、「同志の皆さん、一席お付き合いいただきましょう」のように自然に導入する
2. オリジナル落語を1つ創作して語る
   - 演目名（オリジナルのタイトルをつける）
   - 古典落語の形式を踏襲した新作: まくら→本題→サゲ（オチ）の構成
   - 題材は自由（日常のおかしみ、ソ連ネタ、現代社会の風刺、ゲームにまつわる話 等）
   - 噺家の語り口調で演じる（地の文と台詞を使い分ける）
   - サゲ（オチ）をきちんとつける
3. 軽いクロージング（1-2文）
   - 聞いている同志への一言

※ 毎回異なる題材・オチにすること。過去トークの内容は絶対に繰り返さない。
※ 落語の雰囲気を活かし、語り口調も噺家風にしてよい（ただしですます調は維持）。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "rakugo"
}

start_radio_corner_breakfast() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】世界の朝食コーナー
1. 朝の挨拶と軽いオープニング（2-3文）
2. 世界の朝食紹介
   - 毎回一つの国・地域の朝食に焦点を当てて紹介する
   - その朝食の定番メニュー、材料、作り方のポイント
   - その国の食文化的背景や歴史（なぜその朝食が定着したか）
   - 日本の朝食との比較や、日本で再現するならどうするか
   - ソ連圏の朝食（ブリヌイ、カーシャ、シルニキ等）も候補に含む
   - リスナーが「明日の朝、試してみようかな」と思えるような語り口で
3. 軽いクロージング（1-2文）

※ 毎回必ず異なる国・地域を取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "breakfast"
}

start_radio_corner_lunch() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】世界の昼食コーナー
1. お昼の挨拶と軽いオープニング（2-3文）
2. 世界の昼食紹介
   - 毎回一つの国・地域の昼食に焦点を当てて紹介する
   - その国の典型的なランチメニュー、食べ方、昼食の文化
   - 昼食にまつわるエピソードや習慣（シエスタ文化、弁当文化など）
   - ソ連の食堂（スタローバヤ）の昼食なども候補に
   - リスナーの昼食時間を彩るような語り口で
3. 軽いクロージング（1-2文）

※ 毎回必ず異なる国・地域を取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "lunch"
}

start_radio_corner_devil_dict() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】悪魔の辞典コーナー
1. 軽いオープニング（2-3文）
   - 「さて、今日も一つ、言葉の真実をお届けしましょう」のような導入
2. 悪魔の辞典
   - アンブローズ・ビアス『悪魔の辞典』の精神を受け継ぐコーナー
   - 毎回一つの言葉を取り上げる（日常語、社会用語、流行語など何でもよい）
   - その言葉を、恐ろしく捻くれた・皮肉な・シニカルな視点で再定義する
   - 定義は短くキレのある一文、その後に補足的な解説やエピソードを添える
   - ソ連的なブラックユーモアや官僚主義への風刺も混ぜると良い
   - 最後にもう1-2語、ミニ定義を添えてもよい
3. 軽いクロージング（1-2文）

※ 毎回異なる言葉を取り上げること。辛辣だが品のある皮肉を心がける。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "devil_dict"
}

start_radio_corner_ai_knowledge() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# テーマをランダムに選択
	local topics=("大規模言語モデル（LLM）の仕組み" "画像生成AI（Stable Diffusion・DALL-E・Midjourney）" "RAG（検索拡張生成）" "ファインチューニングとLoRA" "プロンプトエンジニアリング" "AIエージェント" "マルチモーダルAI" "音声合成・音声認識AI" "動画生成AI（Sora・Runway等）" "コード生成AI（Copilot・Claude Code・Cursor等）" "Transformer アーキテクチャ" "強化学習とRLHF" "拡散モデルの仕組み" "AI の安全性とアライメント" "オープンソースAIモデル" "AIと著作権" "エッジAI・オンデバイスAI" "AI検索エンジン（Perplexity等）" "音楽生成AI（Suno・Udio等）" "AIワークフロー自動化（n8n・Zapier AI等）" "3D生成AI" "AIデータ分析ツール" "ベクトルデータベースとEmbedding" "量子化と軽量化技術" "AI規制と各国の動き")
	local topic="${topics[$((RANDOM % ${#topics[@]}))]}"

	local grounding_context="" grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "ai_knowledge" "${topic} AI 最新 ツール 2024 2025")
	grounding_context=$(_radio_stage_research "ai_knowledge" "$topic" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし）"

	# 配信の実行構成が話題に関係するテーマだけ、コーディングエージェント情報を取得する。
	# VM/handoff の本文は注入せず、必要になった生成エージェントがRead/Grepで読む。
	local coding_agent_reference_block="" coding_agent_talk_block=""
	if _radio_topic_needs_runtime_evidence "$topic"; then
		local coding_agent_context="" coding_agent_raw
		coding_agent_raw=$(_radio_fetch_theme_grounding_context "ai_knowledge_coding" "最新 AIコーディングエージェント Claude Code Cursor Copilot Devin OpenHands Codex 2025")
		coding_agent_context=$(_radio_stage_research "ai_knowledge_coding" "AIコーディングエージェント" "$coding_agent_raw")
		coding_agent_reference_block=$(cat <<CONTEXT

【Web検索で得られた参考情報: 最新コーディングエージェントツール】
${coding_agent_context}
（※ Claude Code, Cursor, GitHub Copilot, Devin, OpenHands, Codex 等の最新動向。これらは業界のツール例として扱うこと）
CONTEXT
		)
		coding_agent_talk_block=$(cat <<'RULES'
3. テーマに関係する範囲で、最新コーディングエージェントの話題（2-3文）
   - Web検索で得られた最新情報を使い、具体的な製品名・新機能などを紹介する
   - この配信との関係に触れる必要がある場合だけ、本文を書く前に Read/Grep で prompts/ops_brief.md、core/config.sh の RADIO_* 設定、broadcast/radio_engine.sh、workers/radio_worker.sh、strategy/ai.sh の必要箇所を確認すること
   - VMの実効設定が必要なら .env は全文を読まず、Grepで RADIO_AGENTS、RADIO_PREPASS_AGENTS、RADIO_MAIN_AGENT、RADIO_MAIN_FALLBACK の4キーだけを確認し、未指定値はcore/config.shの既定値と突き合わせること
   - 上記ファイルは関係する箇所だけを読み、全文をプロンプトへ複製しないこと。配信の実装に触れない本文では読まないこと
   - 読んだ実装と実効設定を根拠に、ゲームプレイ・戦略改善・原稿生成などの役割を分けて説明すること。Claude Code、Codex、OpenCodeなど一つの製品を配信全体の唯一の実行環境として断定しないこと
RULES
		)
	fi
	local latest_model_context="" latest_model_raw
	latest_model_raw=$(_radio_fetch_theme_grounding_context "ai_knowledge_models" "最新 AIモデル LLM GPT Claude Gemini Llama リリース 2025")
	latest_model_context=$(_radio_stage_research "ai_knowledge_models" "最新AIモデル" "$latest_model_raw")

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回のテーマ】${topic}

【Web検索で得られた参考情報: テーマ関連】
${grounding_context}
${coding_agent_reference_block}

【Web検索で得られた参考情報: 最新AIモデル動向】
${latest_model_context}
（※ GPT, Claude, Gemini, Llama, Mistral 等の最新モデルリリース・性能比較）

【重複回避メモ: 直近の話題とかぶる切り口は避けること】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。
※ このゲームは中華AI（中国製AI）がソ連ゲームを自動プレイしている配信です。AI自身がAIについて語るメタな状況を楽しむこと。

【トーク構成】AI知識・最新AIツール紹介コーナー
1. オープニング（2-3文）
   - 「同志諸君、我々AI自身がAIを語るのは少々照れくさいが、技術を知ることは人民の義務である」のような自虐的・メタな導入
2. 「${topic}」について、AI技術や最新ツールをわかりやすく紹介
   - そもそも何なのか（基本概念を噛み砕いて説明）
   - どういう仕組みで動いているのか（技術的な構造をざっくり）
   - 最新の動向・注目のツール・サービス（具体的な名前を挙げる）
   - 実際に何ができるのか（ユースケース、活用例）
   - 面白いエピソードや意外な事実・限界
   - 自分（中華AI）やこのゲームAIプレイとの関連があれば触れる
   - 専門用語は必ず平易な言葉で言い換えること
   - 特定製品の過度な宣伝にならないよう、複数の選択肢を公平に紹介する
   - 情報は正確に。不確かなことは「〜と言われている」等のヘッジをつける
${coding_agent_talk_block}
最後に軽いクロージング（1-2文）
   - 「我々AIも日々進化している。明日はどんな同志が生まれるか楽しみである」的な締め

※ 毎回必ず異なるテーマを取り上げること。
※ Web検索の参考情報を活用し、できるだけ最新の情報を盛り込むこと。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "ai_knowledge" --topic "${topic}"
}

start_radio_corner_soviet_quiz() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】ソ連クイズコーナー
1. 軽いオープニング（2-3文）
   - 「同志諸君、今日もソビエト連邦の知識を試す時間がやってまいりました」のような導入
2. ソ連クイズ
   - ソ連に関するトリビアクイズを1問出題する
   - 出題 → 少し間を置く語り → 正解発表 → 詳しい解説 の流れ
   - 題材: ソ連の歴史、文化、科学技術、宇宙開発、日常生活、食文化、スポーツ、音楽、映画など幅広く
   - 3択または4択形式で、選択肢も面白い内容にする
   - 解説は「へぇ〜」と思える豆知識を含む
   - リスナーに語りかけるように（「さあ、お考えください」「正解は...」）
3. 軽いクロージング（1-2文）

※ 毎回異なるテーマ・問題にすること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "soviet_quiz"
}

start_radio_corner_bluegrass() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】ブルーグラス音楽紹介コーナー
1. 軽いオープニング（2-3文）
   - 「さて、今日もアパラチアの風をお届けしましょう」のような導入
2. ブルーグラス音楽紹介
   - ブルーグラス音楽のアーティスト、楽曲、歴史、楽器について紹介・解説する
   - ビル・モンロー、フラット&スクラッグス、アリソン・クラウスなどのレジェンドから現代のアーティストまで
   - バンジョー、マンドリン、フィドル、ドブロなど楽器の話も
   - ブルーグラスの成り立ち（アイルランド/スコットランド移民の音楽→アパラチア→ブルーグラス）
   - ソ連の民族音楽との意外な共通点や対比を語ると面白い
   - おすすめの1曲を紹介して、その聴きどころを解説する
3. 軽いクロージング（1-2文）

※ 毎回異なるアーティスト・楽曲・テーマを取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "bluegrass"
}

start_radio_corner_redefine() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】概念の再定義コーナー
1. 軽いオープニング（2-3文）
   - 「今日も一つ、当たり前を疑う時間がやってまいりました」のような導入
2. 概念の再定義
   - 「愛とは何か？」のような大きな問いではなく、「醤油とは何か？」「階段とは何か？」「靴下とは何か？」のような当たり前すぎるものを題材にする
   - その概念をゼロから考え直す: 本質は何か、なぜそう呼ばれているのか、本当にその名前でいいのか
   - 哲学的に、科学的に、文化的に、あるいは詩的に再検討する
   - 最終的に、全く別の呼び名を考案して提案する（理由付きで）
   - ソ連的な「計画経済的命名」の視点を混ぜてもよい
   - 真面目にやっているようで、どこかズレている面白さを出す
3. 軽いクロージング（1-2文）

※ 毎回異なる概念を取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "redefine"
}

start_radio_corner_soviet_lifehack() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】ソビエト式生活改善局コーナー

日常の困りごとや非効率を、ソ連の官僚・計画経済の発想で大真面目に解決するコーナー。
「個人の悩みを国家プロジェクトとして扱ったらどうなるか」がコンセプト。

1. 本日の案件受理（2-3文）
   - 日常のありふれた悩み・非効率を1つ取り上げる
   - 例: 朝起きられない、靴下が片方なくなる、冷蔵庫の奥で食材が腐る、会議が長い、等
   - 「本日の人民からの陳情」「生活改善局への報告案件」のような導入

2. ソビエト式解決策の提示（ここがメイン、全体の半分以上）
   - 問題を国家レベルの課題として分析する（「これは個人の怠惰ではなく、構造的欠陥である」）
   - 解決策を「五カ年計画」「政令」「国家規格（GOST）」風に提示する
   - 解決策は2〜3段階に分けて提示（初期対応→本格導入→最終形態）
   - 各段階がエスカレートしていく面白さ（最初はまともだが、だんだん壮大・荒唐無稽になる）
   - 具体的な数字や期限を入れる（「第3四半期までに全世帯の靴下を国家管理台帳に登録」等）
   - ソ連的な用語・形式を散りばめる（同志、人民委員会、ノルマ、配給、検閲、シベリア等）

3. 想定される副作用（1-2文）
   - この政策を実施した場合の予想外の問題をさらっと触れる
   - 「なお、過去に類似の施策を試みた第7管区では…」のような架空の失敗談

4. クロージング（1-2文）
   - 「以上、生活改善局からのお知らせでした」的な締め

【重要】
- 悩みは誰でも共感できる身近なものにすること（政治・宗教・差別に触れない）
- 解決策のエスカレーションが笑いの核。最初の一歩は「まあ分かる」、最終形態は「そこまでやるか」
- ソ連パロディだが、暗い・重い方向ではなく、おかしみと愛嬌のある方向で
- ゲームの状況（${game_num}回目、${score}点）を案件や解決策に自然に絡めてもよい

※ 毎回異なる悩みを取り上げること。既出の案件は絶対に繰り返さない。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "soviet_lifehack"
}

start_radio_corner_world_dinner() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】世界の夕食コーナー
1. 夕方の挨拶と軽いオープニング（2-3文）
2. 世界の夕食紹介
   - 毎回一つの国・地域の夕食に焦点を当てて紹介する
   - その国の典型的なディナーメニュー、食卓の風景、夕食の文化
   - 家族の団らん、夕食の時間帯（国によって大きく異なる）
   - ソ連時代の家庭の夕食（ボルシチ、ペリメニ、オリヴィエサラダ等）も候補に
   - リスナーの夕食の参考になるような語り口で
3. 軽いクロージング（1-2文）

※ 毎回必ず異なる国・地域を取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "world_dinner"
}

start_radio_corner_night_snack() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】世界の夜食コーナー
1. 夜の挨拶と軽いオープニング（2-3文）
   - 「こんな時間にお腹が空いてきた同志に、背中を押す情報をお届けします」のような導入
2. 世界の夜食紹介
   - 毎回一つの国・地域・文化圏の夜食に焦点を当てて紹介する
   - 夜に食べる罪深い一品、屋台文化、夜市の定番メニュー
   - その国の夜食事情（夜食文化が発達している国、深夜食堂的な存在）
   - 台湾の夜市、韓国のチキン、メキシコのタコス、トルコのケバブなど
   - ソ連の夜食文化（深夜のキッチンでの密かな一品）も候補に
   - 「今夜、食べてしまおうか...」とリスナーを誘惑するような語り口で
3. 軽いクロージング（1-2文）

※ 毎回必ず異なる国・地域を取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "night_snack"
}

start_radio_corner_finance() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# テーマをランダムに選択
	local topics=("株式市場" "債券" "為替・FX" "中央銀行と金融政策" "保険の仕組み" "銀行の仕組み" "投資信託・ETF" "デリバティブ（先物・オプション）" "暗号資産・ブロックチェーン" "インフレとデフレ" "年金制度" "信用創造" "国債と財政" "ベンチャーキャピタル" "不動産金融（REIT等）" "マイクロファイナンス" "金本位制の歴史" "恐慌・バブルの歴史" "ソ連の計画経済と金融" "イスラム金融")
	local topic="${topics[$((RANDOM % ${#topics[@]}))]}"

	local grounding_context="" grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "finance" "${topic} 金融 仕組み 解説")
	grounding_context=$(_radio_stage_research "finance" "$topic" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回のテーマ】${topic}

【Web検索で得られた参考情報】
${grounding_context}

【重複回避メモ: 直近の話題とかぶる切り口は避けること】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】金融の仕組みコーナー
1. 深夜の雰囲気に合わせたオープニング（2-3文）
   - 「同志諸君、資本主義の道具を知ることは、それに支配されないための第一歩である」のような導入
2. 「${topic}」について、仕組みをわかりやすく解説
   - そもそも何なのか（基本概念を噛み砕いて説明）
   - どういう仕組みで動いているのか（お金の流れ、関係者、メカニズム）
   - 歴史的な成り立ち（いつ、なぜ生まれたのか）
   - 日常生活との関わり（一般人にどう影響するか）
   - 面白いエピソードや意外な事実
   - ソ連・社会主義経済との対比があれば触れる（計画経済ではどうだったか等）
   - 専門用語は必ず平易な言葉で言い換えること
   - 正確さを重視し、投資の推奨や具体的な金融アドバイスはしない
3. 軽いクロージング（1-2文）
   - 「仕組みを知れば、世界の見え方が変わる」的な締め

※ 毎回必ず異なるテーマを取り上げること。
※ 特定の金融商品の推奨・勧誘にならないよう注意すること。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "finance" --topic "${topic}"
}

start_radio_corner_capitalism() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local topics=(
		"株主優待"
		"ポイント還元経済"
		"サブスクリプション地獄"
		"クーポン文化"
		"会員制倉庫店"
		"ブラックフライデー"
		"フランチャイズ商法"
		"広告で無料に見せるビジネス"
		"クレジットカードのポイント競争"
		"リボ払いという甘い罠"
		"翌日配送を支える物流"
		"ファストフードの薄利多売"
		"巨大テック企業の囲い込み"
		"ベンチャーキャピタル"
		"スポーツの年俸ビジネス"
		"プライベートブランド戦争"
		"ショッピングモール文化"
		"スーパーの安売り合戦"
		"価格比較サイト"
		"会員ランク制度"
		"医療チェーンのビジネスモデル"
		"学資ローンの罠"
		"車はローンで買うもの"
		"不良品リコール文化"
		"patent trolling"
		"告発者制度"
		"軍事産業の利益率"
		"チケット転売ビジネス"
		"ブランド価値とマークアップ"
		"ファブレス製造"
		"コストの外部化"
		"税金回避と保険会社"
		"フリーランスの不安定さ"
		"企業城下町"
		"行動経済学の応用"
		"ロックドイン方式"
		"チップ経済"
		"デビットカードの明細"
		"哭了笑える価格戦略"
		"ブランド信仰とステータス消費"
		"景品付き契約のからくり"
		"ポイント切り捨て"
		"年会費無料のクレジット"
		"最安値保証"
		"タイムシェア"
		"解雇通知は突然に"
		"成果報酬制の光と影"
		"代理店網の構図"
		"初回限定無料のからくり"
		"配送サブスクの便利さ"
		"自動更新のからくり"
		"ネズミ講とMLM"
		"高薪者減税剖当"
		"法人税ゼロの州"
		"競売と入札"
		"天気予報で左右する株価"
		"CEOの報酬が従業員の平均数百倍"
		"金融サービスと消耗品"
		"得多割り套餐"
		"得多割りサービス"
		"インディペンデント店の生き残り"
		"テレビショッピングの実演販売"
		"ホームショッピングチャンネル"
		"ファストファッションの速さ"
		"バーゲンマニアの心理"
		"越多Clauseを設ける契約"
		"仲裁Clauseと消費者"
	)
	local topic="${topics[$((RANDOM % ${#topics[@]}))]}"

	local grounding_context="" grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "capitalism" "${topic} 資本主義 アメリカ 仕組み 歴史")
	grounding_context=$(_radio_stage_research "capitalism" "$topic" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回の資本主義ネタ】${topic}

【Web検索で得られた参考情報】
${grounding_context}

【重複回避メモ: 直近の話題とかぶる切り口は避けること】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】資本主義ネタコーナー
1. アメリカ製人工知能らしい景気のいい導入（2-3文）
   - メリケンAIとして「これぞ資本主義です」くらいの大げさな入りにする
   - ただし英語は使わない
2. 「${topic}」をネタにしつつ、ちゃんと中身を説明する
   - それが何なのかを、初見でもわかるように噛み砕いて説明する
   - どういう商売の理屈で成立しているのかを話す
   - アメリカっぽさ、競争社会っぽさ、消費文化っぽさが出る点を面白く語る
   - 単なる罵倒ではなく、なぜ広まったのか、便利さと嫌な点の両方を話す
   - 必要ならソ連の計画経済と雑に比べてよいが、話の主役はあくまで資本主義ネタにする
3. 軽い締め（1-2文）
   - 「自由競争はうるさいけど見世物としては最高です」くらいのテンションで締める

【追加ルール】
- これは金融講座ではなく、資本主義の変な仕組みや笑える癖を取り上げるコーナーです
- ただし中身は雑にしすぎず、仕組みの説明は正確さを優先すること
- 投資助言、購買の推奨、特定企業の宣伝にしないこと
- 毎回必ず別の題材に見える切り口にすること

$(_radio_output_rules 900 1700)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "capitalism" --topic "${topic}"
}

start_radio_corner_music_knowledge() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# テーマをランダムに選択
	local topics=("ソナタ形式" "対位法とフーガ" "オーケストラの楽器配置" "調性と移調" "和声の基礎（三和音・七の和音）" "リズムと拍子の種類" "ブルースとペンタトニック" "ジャズの即興演奏" "電子音楽とシンセサイザー" "音律と平均律" "オペラの歴史" "ロシア五人組" "ソ連の音楽政策" "ショスタコーヴィチとソ連" "バロック音楽の特徴" "ロマン派の革新" "民族音楽と国民楽派" "音楽の記譜法の歴史" "レコードからストリーミングまで" "ワールドミュージックの潮流" "ラーガとマカーム" "ガムランとポリリズム" "映画音楽の技法" "音響心理学と協和音" "ミニマルミュージック")
	local topic="${topics[$((RANDOM % ${#topics[@]}))]}"

	local grounding_context="" grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "music_knowledge" "${topic} 音楽 解説 歴史")
	grounding_context=$(_radio_stage_research "music_knowledge" "$topic" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回のテーマ】${topic}

【Web検索で得られた参考情報】
${grounding_context}

【重複回避メモ: 直近の話題とかぶる切り口は避けること】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】音楽知識コーナー
1. 早朝の雰囲気に合わせたオープニング（2-3文）
   - 「同志諸君、音楽は人民の魂の言語である。今日もその奥深い世界を覗いてみよう」のような導入
2. 「${topic}」について、音楽の仕組み・歴史をわかりやすく解説
   - そもそも何なのか（基本概念を噛み砕いて説明）
   - どういう仕組み・理論なのか（音楽的な構造、ルール、特徴）
   - 歴史的な成り立ち（いつ、どこで、なぜ生まれたのか）
   - 代表的な作曲家・演奏家・作品（具体例で理解を助ける）
   - 面白いエピソードや意外な事実
   - ソ連・ロシア音楽との関わりがあれば積極的に触れる
   - 専門用語は必ず平易な言葉で言い換えること
   - 聴いたことがない人でもイメージできるよう、音の特徴を言葉で描写する
3. 軽いクロージング（1-2文）
   - 「音楽を知ると、聴こえ方が変わる」的な締め

※ 毎回必ず異なるテーマを取り上げること。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "music_knowledge" --topic "${topic}"
}

start_radio_corner_danger_zone() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# 地域をランダムに選択
	local regions=("アフリカ" "中東" "南米" "中央アジア" "東南アジア" "南アジア" "東欧" "中米・カリブ" "オセアニア" "北アフリカ")
	local region="${regions[$((RANDOM % ${#regions[@]}))]}"

	local grounding_context="" grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "danger_zone" "${region} 危険地域 治安 紛争 旅行注意")
	grounding_context=$(_radio_stage_research "danger_zone" "$region" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回の地域】${region}

【Web検索で得られた参考情報】
${grounding_context}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】世界危険地域コーナー
1. 深夜〜早朝の雰囲気に合わせたオープニング（2-3文）
   - 「同志諸君、世界には我々の知らない危険な場所がある。知識こそが身を守る武器です」のような導入
2. ${region}から具体的な危険地域・国・都市を1つ選び、深掘りして紹介
   - なぜ危険なのか（紛争、治安、自然環境、犯罪、政情不安 等）
   - 歴史的背景（なぜそうなったのか、植民地時代の影響、冷戦の影響 等）
   - 現地の人々の暮らし（危険な中でも日常がある。文化・食・風習）
   - 意外な魅力や知られざる一面（美しい自然、豊かな文化遺産、温かい人々）
   - 旅行者への注意点（外務省危険情報レベル、具体的なリスク）
   - ソ連・冷戦との関わりがあれば触れる（代理戦争、武器供与、同盟関係 等）
   - 情報は正確に。センセーショナルにならず、客観的かつ敬意をもって紹介する
   - 「その地域の人々を一方的に危険視するのではなく、構造的な問題を理解する」姿勢
3. 軽いクロージング（1-2文）
   - 「知ることが平和への第一歩である」的な締め

※ 毎回必ず異なる地域を取り上げること。
※ 差別的・偏見を助長する表現は絶対に避けること。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "danger_zone" --topic "${region}"
}

start_radio_corner_health() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】早朝の健康情報コーナー
1. 早朝の挨拶と軽いオープニング（2-3文）
   - 「早起きの同志諸君、健康は革命の資本です」のような導入
2. 健康情報を1つ紹介
   - 毎回1つのテーマに絞って紹介する（睡眠、栄養、運動、ストレッチ、姿勢、目の疲れ、水分補給 等）
   - 科学的根拠やエビデンスに基づいた情報を心がける
   - デスクワーカーやゲーマーに役立つ実践的なアドバイス
   - ソ連的なユーモアを交えつつも、情報自体は正確に
   - 「同志の身体は国家の財産である」的な切り口
3. 軽いクロージング（1-2文）

※ 毎回必ず異なるテーマを取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "health"
}

start_radio_corner_wiki() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# Wikipedia「今日の記事」からランダムなトピックを取得
	local wiki_data=""
	local today_mmdd
	today_mmdd=$(date +%-m月%-d日)
	wiki_data=$(curl -sf "https://ja.wikipedia.org/wiki/${today_mmdd}" 2>/dev/null | python3 -c "
import sys, html, re
text = sys.stdin.read()
# 本文から最初の数段落を抽出
body = re.search(r'<div id=\"mw-content-text\"[^>]*>(.*?)</div>\s*</div>', text, re.DOTALL)
if body:
    paragraphs = re.findall(r'<p[^>]*>(.*?)</p>', body.group(1), re.DOTALL)
    clean = []
    for p in paragraphs[:8]:
        t = re.sub(r'<[^>]+>', '', p)
        t = html.unescape(t).strip()
        if len(t) > 20:
            clean.append(t)
    print('\n'.join(clean[:5]))
" 2>/dev/null || echo "")
	[ -z "$wiki_data" ] && wiki_data="今日のWikipedia情報を取得できませんでした。自分の知識から興味深いトピックを1つ選んで紹介してください。"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【Wikipedia「${today_mmdd}」のページから抜粋】
${wiki_data}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】きょうのWikipediaコーナー
1. 軽いオープニング（2-3文）
   - 「同志諸君、今日もWikipediaで知識を共有しましょう」のような導入
2. 今日にちなんだWikipediaトピックを1つ紹介
   - 上記のWikipediaデータから興味深い出来事・人物・記念日を1つ選ぶ
   - そのトピックについて分かりやすく面白く解説する
   - 歴史的背景や意外なエピソードを添える
   - ソ連・共産圏に関連があれば、そこを膨らませてもよい
   - 「知識は人民の共有財産である」的な切り口
3. 軽いクロージング（1-2文）

※ 毎回必ず異なるトピックを取り上げること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "wiki"
}

start_radio_corner_sightseeing() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local grounding_context="" grounding_raw
	# ランダムに地域を選んで観光情報を取得
	local regions=("北海道" "東北" "関東" "中部" "近畿" "中国" "四国" "九州" "沖縄" "ロシア" "中央アジア" "東欧" "北欧" "東南アジア" "南米" "アフリカ" "中東" "オセアニア")
	local region="${regions[$((RANDOM % ${#regions[@]}))]}"
	grounding_raw=$(_radio_fetch_theme_grounding_context "sightseeing" "${region} おすすめ観光地")
	grounding_context=$(_radio_stage_research "sightseeing" "$region" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回の地域】${region}

【Web検索で得られた参考情報】
${grounding_context}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】おすすめ観光地コーナー
1. 軽いオープニング（2-3文）
   - 「同志諸君、今日は旅の話をしましょう」のような導入
2. おすすめ観光地を1つ紹介
   - 上記の地域から具体的な観光スポットを1つ選んで紹介
   - そのスポットの見どころ、歴史、文化的背景
   - ベストシーズン、アクセス方法、周辺のグルメ情報
   - 旅行者目線での実用的なアドバイス
   - ソ連ラジオらしく「労働者の休暇は権利である」「同志にはリフレッシュが必要だ」的な切り口
   - 旧ソ連圏の観光地の場合は、ソ連時代のエピソードも交える
3. 軽いクロージング（1-2文）

※ 毎回必ず異なる観光地を取り上げること。紹介する情報は正確であること。

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "sightseeing" --topic "${region}"
}

start_radio_corner_whatday() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# 今日は何の日？データを取得
	local today_date today_mmdd whatday_data=""
	today_date=$(date +%Y年%-m月%-d日)
	today_mmdd=$(date +%-m月%-d日)
	whatday_data=$(curl -sf "https://ja.wikipedia.org/wiki/${today_mmdd}" 2>/dev/null | python3 -c "
import sys, html, re
text = sys.stdin.read()
# 「できごと」「誕生日」「記念日・年中行事」セクションを探す
sections = {}
for section_name in ['できごと', '誕生日', '記念日・年中行事']:
    pattern = rf'<span[^>]*>{section_name}</span>.*?<ul>(.*?)</ul>'
    match = re.search(pattern, text, re.DOTALL)
    if match:
        items = re.findall(r'<li>(.*?)</li>', match.group(1), re.DOTALL)
        clean = []
        for item in items[:5]:
            t = re.sub(r'<[^>]+>', '', item)
            t = html.unescape(t).strip()
            if t:
                clean.append(t)
        if clean:
            sections[section_name] = clean
for name, items in sections.items():
    print(f'■ {name}')
    for item in items:
        print(f'  - {item}')
" 2>/dev/null || echo "")
	[ -z "$whatday_data" ] && whatday_data="今日の記念日データを取得できませんでした。自分の知識から今日の日付にちなんだ出来事を紹介してください。"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今日の日付】${today_date}

【「${today_mmdd}」のWikipedia情報】
${whatday_data}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】今日は何の日？コーナー
1. 軽いオープニング（2-3文）
   - 「同志諸君、今日${today_mmdd}は何の日かご存知ですか？」のような導入
2. 今日にちなんだ出来事・記念日を2-3個紹介
   - 歴史的な出来事（特にソ連・共産圏に関連するものがあれば優先）
   - 有名人の誕生日・命日
   - 記念日・年中行事
   - それぞれについて短く面白いエピソードを添える
   - 「歴史を知ることは未来を切り拓くことである」的な切り口
3. 軽いクロージング（1-2文）

$(_radio_output_rules 800 1500)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "whatday"
}

start_radio_corner_local_japan() {
	local game_num="$1" score="$2"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# 都道府県からランダムに1つ選び、さらに市区町村を絞り込む
	local prefectures=(
		"北海道" "青森県" "岩手県" "宮城県" "秋田県" "山形県" "福島県"
		"茨城県" "栃木県" "群馬県" "埼玉県" "千葉県" "東京都" "神奈川県"
		"新潟県" "富山県" "石川県" "福井県" "山梨県" "長野県" "岐阜県" "静岡県" "愛知県"
		"三重県" "滋賀県" "京都府" "大阪府" "兵庫県" "奈良県" "和歌山県"
		"鳥取県" "島根県" "岡山県" "広島県" "山口県"
		"徳島県" "香川県" "愛媛県" "高知県"
		"福岡県" "佐賀県" "長崎県" "熊本県" "大分県" "宮崎県" "鹿児島県" "沖縄県"
	)
	local pref="${prefectures[$((RANDOM % ${#prefectures[@]}))]}"

	local grounding_context="" grounding_raw
	grounding_raw=$(_radio_fetch_theme_grounding_context "local_japan" "${pref} 市区町村 観光 名物 文化")
	grounding_context=$(_radio_stage_research "local_japan" "$pref" "$grounding_raw")
	[ -n "$grounding_context" ] || grounding_context="（検索結果なし。確認できた範囲だけで話を組み立て、具体的な断定は増やさないこと）"

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	cat >"$prompt_file" <<PROMPT
$(_radio_persona_block)

【現在時刻】${_rc_time_spoken}

【今回の都道府県】${pref}

【Web検索で得られた参考情報】
${grounding_context}

【重複回避メモ: 直近の話題とかぶる切り口は避けること。政治・戦争・歴史・人名そのものは扱ってよい】
${past_topics}

【状況】ゲーム${game_num}回目開始。前回スコア${score}点。

【トーク構成】日本地域情報コーナー
1. 軽いオープニング（2-3文）
   - 「同志諸君、今夜は日本のある地域を深掘りしましょう」のような導入
2. ${pref}の中から特定の市区町村・地区を1つ選び、深く掘り下げて紹介する
   - 必ず都道府県レベルではなく、市区町村・地区レベルまで絞り込むこと（例: 「京都府」ではなく「京都府宮津市」）
   - 以下の観点から多角的に紹介する（すべて網羅する必要はない。3-4個を選んで深掘りする）:
     * 地理・地形（山・川・海・気候の特徴）
     * 歴史（その土地の成り立ち、城下町・宿場町・港町などの歴史的背景）
     * 名産品・特産物（農産物、海産物、工芸品、地酒など）
     * 郷土料理・ご当地グルメ（B級グルメ、名物料理、食文化）
     * 祭り・伝統行事（地域固有の祭り、風習、民俗芸能）
     * 方言・ことば（地域特有の言い回し、イントネーション）
     * 観光スポット（名所、穴場、自然景観、温泉）
     * 産業・経済（地場産業、企業城下町、農業・漁業）
     * 著名な出身者やゆかりの人物
     * 地元の人しか知らないようなトリビア
   - Web検索の情報を参考にしつつ、生き生きとした語り口で伝える
   - ソ連ラジオらしく「地方こそ国家の礎である」「同志たちの暮らす土地を知ることは連帯の第一歩」的な切り口
3. 軽いクロージング（1-2文）
   - その地域への敬意を込めた締めくくり

※ 毎回必ず異なる市区町村を取り上げること。紹介する情報は正確であること。
※ 上記の参考情報に具体的な市区町村名があればそこから選んでもよいし、自分の知識から選んでもよい。

$(_radio_output_rules 1000 2000)
PROMPT
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "local_japan" --topic "${pref}"
}

#=== lib/eloop_radio.sh から移行した関数 ===

start_radio_corner_soviet() {
	local game_num="$1" score="$2"
	_radio_time_context
	local soviet_theme
	soviet_theme=$(_pick_soviet_theme)
	local past_topics
	past_topics=$(_radio_past_topics_block)

	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)

	export persona_block
	persona_block=$(_radio_persona_block)
	export output_rules
	output_rules=$(_radio_output_rules 1000 2400)
	export _rc_time soviet_theme past_topics game_num score
	envsubst <"$ELOOP_LIB_DIR/prompts/radio_soviet.md" >"$prompt_file"
	unset persona_block output_rules _rc_time soviet_theme past_topics

	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "soviet"
}

#=== 時事ニュース速報 (jiji) ===

_filter_unread_jiji_blocks() {
	local jiji_tmp
	jiji_tmp=$(mktemp /tmp/eloop_jiji_blocks_XXXXXXXX)
	cat >"$jiji_tmp"
	python3 "$_RADIO_DOCICH_ROOT/lib/news_filter.py" filter_unread \
		"$TMP_HISTORY_DIR/.past_jiji_titles.txt" \
		"$TMP_HISTORY_DIR/.past_jiji_keys.txt" \
		"$jiji_tmp" \
		"$PAST_JIJI_URL_HASHES" \
		"tmp/google_headlines_meta.json" \
		"${PAST_NEWS_READ:-}" "${PAST_NEWS_READ_KEYS:-}" "${PAST_NEWS_URL_HASHES:-}"
	rm -f "$jiji_tmp"
}

# jiji 既読台帳への追記。自主探索モードでも「何を読んだか」を残すために使う。
_append_jiji_read_title() {
	local title="$1" title_key
	[ -n "$title" ] || return 1
	title_key=$(_news_title_key "$title")
	[ -n "$title_key" ] || return 1
	touch "$TMP_HISTORY_DIR/.past_jiji_titles.txt" "$TMP_HISTORY_DIR/.past_jiji_keys.txt" 2>/dev/null || true
	echo "$title" >>"$TMP_HISTORY_DIR/.past_jiji_titles.txt"
	echo "$title_key" >>"$TMP_HISTORY_DIR/.past_jiji_keys.txt"
	tail -100 "$TMP_HISTORY_DIR/.past_jiji_titles.txt" >"$TMP_HISTORY_DIR/.past_jiji_titles.txt.tmp" &&
		mv "$TMP_HISTORY_DIR/.past_jiji_titles.txt.tmp" "$TMP_HISTORY_DIR/.past_jiji_titles.txt"
	tail -200 "$TMP_HISTORY_DIR/.past_jiji_keys.txt" >"$TMP_HISTORY_DIR/.past_jiji_keys.txt.tmp" &&
		mv "$TMP_HISTORY_DIR/.past_jiji_keys.txt.tmp" "$TMP_HISTORY_DIR/.past_jiji_keys.txt"
	return 0
}

_run_opencode_jiji_research_unqueued() {
	local agent="$1" prompt_file="$2"
	local raw_file raw_text permission cleaned
	raw_file=$(mktemp /tmp/eloop_jiji_research_raw_XXXXXXXX)
	# bash許可 + web-searchプラグインでAIにWeb検索させる
	permission='{"*":"deny","read":"allow","glob":"allow","grep":"allow","list":"allow","bash":"allow","webfetch":"allow","web":"allow","web-search":"allow"}'
	# opencode 1.3.x 以降は非 TTY でも動くため script(1) pty ラッパは廃止
	_opencode_rotation_gate_run env OPENCODE_PERMISSION="$permission" LC_ALL=en_US.UTF-8 \
		timeout "${RADIO_JIJI_RESEARCH_TIMEOUT:-${RADIO_OPENCODE_TIMEOUT}}" \
		opencode run --title "docich:radio_prepass" --agent "$agent" "$(cat "$prompt_file")" \
		>"$raw_file" 2>&1
	local rc=$?
	if [ $rc -eq 124 ]; then
		log "[JIJI] research timeout (${RADIO_JIJI_RESEARCH_TIMEOUT:-${RADIO_OPENCODE_TIMEOUT}}s, agent=$agent)" >&2
		rm -f "$raw_file"
		return 1
	fi
	if [ $rc -ne 0 ] && [ ! -s "$raw_file" ]; then
		log "[JIJI] opencode research failed (rc=$rc, no output, agent=$agent)" >&2
		rm -f "$raw_file"
		return 1
	fi
	raw_text=$(cat "$raw_file")
	_notify_webfetch_failure "RADIO" "$agent" "$raw_text" "jiji_research" || true
	cleaned=$(printf '%s' "$raw_text" |
		_strip_ansi |
		grep -v '^>' |
		grep -v '^\^D' |
		grep -v '^Script started on ' |
		grep -v '^Script done on ' |
		grep -v '^/[^ ]*$' |
		grep -v '^[[:space:]]*/Users/' |
		grep -Eiv '(WebFetch|WebSearch)' |
		grep -Eiv '^[[:space:]]*[✗✕×][[:space:]]*(webfetch|websearch)[[:space:]]+failed\b' |
		grep -Eiv '^[[:space:]]*[✱→►▸][[:space:]]*(Grep|Read|Glob|List|WebFetch|WebSearch)\b' |
		sed -E 's#</?(arg_name|arg_value|think|analysis|final|assistant_response|tool_call|tool_result)[^>]*>##g' |
		sed '/^[[:space:]]*$/d')
	rm -f "$raw_file"
	if _contains_provider_error_text "$cleaned"; then
		log "[JIJI] opencode provider error treated as failure (agent=$agent)" >&2
		return 1
	fi
	printf '%s' "$cleaned"
}

_run_opencode_jiji_research() {
	local agent="$1" prompt_file="$2"
	case "$agent" in
	codex | codex:* | opencode:* | opencode-go:* | openrouter:* | vercel:* | amd:* | local | local:*)
		# Provider/model specs must go through the common dispatcher.  Passing
		# them to `opencode run --agent` treats the model name as an agent name,
		# which can fall back to an unrelated default model and leak its error
		# text into the grounding memo.
		# This path calls _ai_dispatch directly instead of ai_generate_list, so
		# honor the shared model backoff here as well. Otherwise scheduled JIJI
		# research repeatedly probes a model that is already known to be 429'd.
		if declare -F _ai_backoff_check >/dev/null 2>&1 && ! _ai_backoff_check "$agent"; then
			local _jiji_backoff_rem=0
			if declare -F _ai_backoff_remaining >/dev/null 2>&1; then
				_jiji_backoff_rem=$(_ai_backoff_remaining "$agent")
			fi
			log "[JIJI] research backoff skip (agent=$agent, ${_jiji_backoff_rem}s remaining)" >&2
			return 1
		fi
		local _saved_record_winner="${AI_DISPATCH_RECORD_WINNER:-0}"
		AI_DISPATCH_RECORD_WINNER=1
		_ai_dispatch "RADIO:JIJI_RESEARCH" "$agent" "$prompt_file" "${RADIO_JIJI_RESEARCH_TIMEOUT:-${RADIO_OPENCODE_TIMEOUT:-240}}"
		local _jiji_research_rc=$?
		AI_DISPATCH_RECORD_WINNER="$_saved_record_winner"
		return "$_jiji_research_rc"
		;;
	esac
	_ai_generation_queue_run "JIJI:research:${agent}" _run_opencode_jiji_research_unqueued "$@"
}

start_radio_corner_jiji() {
	local game_num="$1" score="$2"
	# JIJIは調査AI呼出が _radio_generate_and_play より先行するため、ここでも
	# 生成開始時刻を記録する (改善ジョブ開始前の生成はキャンセル対象にしない)。
	export RADIO_GEN_STARTED_AT
	RADIO_GEN_STARTED_AT="$(date +%s)"
	_radio_time_context
	local past_topics
	past_topics=$(_radio_past_topics_block)

	# Migrate old dedup files (one-time)
	if [ -f "$TMP_HISTORY_DIR/.past_opinion_titles.txt" ] && [ ! -f "$TMP_HISTORY_DIR/.past_jiji_titles.txt" ]; then
		cp "$TMP_HISTORY_DIR/.past_opinion_titles.txt" "$TMP_HISTORY_DIR/.past_jiji_titles.txt"
		cp "$TMP_HISTORY_DIR/.past_opinion_keys.txt" "$TMP_HISTORY_DIR/.past_jiji_keys.txt" 2>/dev/null || true
		log "[JIJI] migrated .past_opinion_*.txt -> .past_jiji_*.txt"
	fi

	# 1. Google News トップ見出し取得
	log "[JIJI] Google News 見出し取得..."
	_fetch_google_headlines 2>/dev/null

	# 2. 見出しから1件選択（取得失敗/未読なし時はAI自主探索）
	local headlines="" unread_headlines="" headline="" jiji_self_search=false
	local grounding_context="" jiji_material="" jiji_urls="" jiji_urls_file jiji_candidate
	if [ -f "tmp/google_headlines.txt" ] && [ -s "tmp/google_headlines.txt" ]; then
		headlines=$(cat "tmp/google_headlines.txt")
		unread_headlines=$(printf '%s\n' "$headlines" | _filter_unread_jiji_blocks)
		if [ -n "$unread_headlines" ]; then
			# 先頭の見出しを選択（■ プレフィックスを除去）
			headline=$(printf '%s\n' "$unread_headlines" | head -1 | sed 's/^■ //')
			# 見出しで実際に検索し、2社以上の記事がそろった最初の話題を扱う（上位5件・合計約150秒まで）。
			# そろわなければ、資料が1つでも取れた最初の話題を使う。
			local jiji_found jiji_found_urls jiji_search_started=$SECONDS
			jiji_urls_file=$(mktemp /tmp/eloop_jiji_urls_XXXXXXXX)
			while IFS= read -r jiji_candidate; do
				[ $((SECONDS - jiji_search_started)) -lt 100 ] || break
				jiji_candidate="${jiji_candidate#■ }"
				: >"$jiji_urls_file"
				if ! jiji_found=$(_news_collect_material "$jiji_candidate" "$jiji_urls_file" </dev/null) ||
					[ -z "$jiji_found" ]; then
					log "[JIJI] 見出し検索: 資料なし: $jiji_candidate"
					continue
				fi
				jiji_found_urls=$(cat "$jiji_urls_file")
				log "[JIJI] 見出し検索: 独立記事$(wc -l <"$jiji_urls_file" | tr -d ' ')件 (${#jiji_found}字): $jiji_candidate"
				if [ -z "$jiji_material" ] || [ "$(wc -l <"$jiji_urls_file")" -ge 2 ]; then
					headline="$jiji_candidate"
					jiji_material="$jiji_found"
					jiji_urls="$jiji_found_urls"
				fi
				[ "$(wc -l <"$jiji_urls_file")" -lt 2 ] || break
			done < <(printf '%s\n' "$unread_headlines" | grep '^■ ' | head -5)
			grounding_context="$jiji_material"
			rm -f "$jiji_urls_file"
		else
			log "[JIJI] 未読見出しなし → AIによる自主探索モード"
			jiji_self_search=true
		fi
	else
		log "[JIJI] 見出し取得失敗 → AIによる自主探索モード"
		jiji_self_search=true
	fi

	if [ "$jiji_self_search" = true ]; then
		headline="最近の政治・外交・国際情勢・経済・社会制度に関するニュースを自分で探して1つ選んでください。野球・スポーツ、芸能、週刊誌のスキャンダル、性犯罪や個人の小さな事件、生活情報・グルメ・話題の雑学は選ばないこと。"
		# 自主探索は題材を自由に選べるため、コーナー名へ丸めた重複回避メモだけでは
		# 同じ事件を何度でも選び直せてしまう。実際に扱った話題をそのまま渡す。
		local jiji_recent_topics=""
		jiji_recent_topics=$(_recent_news_corner_topics_block)
		if [ -n "$jiji_recent_topics" ]; then
			past_topics="${past_topics}

【この番組で既に扱ったニュース話題（絶対に再度選ばないこと）】
以下は直近のニュース／時事コーナーで実際に読み上げた話題です。同じ出来事は、
媒体や見出しや切り口を変えたとしても再度取り上げてはいけません。
${jiji_recent_topics}"
		fi
		# スポーツ除外を past_topics にも明記
		past_topics="${past_topics}

【除外ジャンル: 野球・サッカー・相撲・ゴルフ・テニス・バスケ・オリンピック等のスポーツニュースは選ばないこと】"
	fi

	# 既読台帳・URL照合は媒体名つきの元見出し、検索・生成・表示は媒体名なしの見出しを使う。
	local headline_raw="$headline"
	headline=$(_news_headline_without_outlet "$headline_raw")

	# 3. 見出し検索で資料が無かったときだけ、AIに調査させる（bash許可）
	if [ -z "$grounding_context" ]; then
		log "[JIJI] AI調査中: $headline"
		local research_prompt_file
		research_prompt_file=$(mktemp /tmp/eloop_jiji_research_prompt_XXXXXXXX)
		export headline
		envsubst <"$ELOOP_LIB_DIR/prompts/radio_jiji_research.md" >"$research_prompt_file"
		printf '\n%s\n' "調査結果には新聞社・テレビ局・通信社・ニュースサイトの名前と出典を書かず、確認できた事実だけを書くこと。" >>"$research_prompt_file"
		# headline は後段の本番プロンプトと既読記録でも使うので保持する

		local research_agents=("${RADIO_MAIN_PREPASS_AGENT}" "${RADIO_MAIN_FALLBACK}") research_agent
		local seen_research_agents=" "
		for research_agent in "${research_agents[@]}"; do
			[ -n "$research_agent" ] || continue
			case "$seen_research_agents" in
			*" $research_agent "*) continue ;;
			esac
			seen_research_agents="${seen_research_agents}${research_agent} "
			grounding_context=$(_run_opencode_jiji_research "$research_agent" "$research_prompt_file")
			[ -z "$grounding_context" ] || break
		done
		rm -f "$research_prompt_file"
	fi

	# AI調査失敗時はプログラム的検索にフォールバック
	if [ -z "$grounding_context" ]; then
		log "[JIJI] AI調査失敗、fetch_radio_grounding.py にフォールバック"
		grounding_context=$(python3 "$_RADIO_DOCICH_ROOT/scripts/radio/fetch_radio_grounding.py" \
			--corner jiji --query "$headline" --max-sources 3 2>/dev/null || true)
	fi
	[ -z "$grounding_context" ] && grounding_context="（検索結果なし）"
	log "[JIJI] 調査完了 (${#grounding_context}字)"

	# 4. 既読記録（選択時点で記録、自主探索モード時はスキップ）
	local headline_key
	headline_key=$(_news_title_key "$headline_raw")
	if [ "$jiji_self_search" != true ] && [ -n "$headline_key" ]; then
		echo "$headline_raw" >>"$TMP_HISTORY_DIR/.past_jiji_titles.txt"
		echo "$headline_key" >>"$TMP_HISTORY_DIR/.past_jiji_keys.txt"
		tail -100 "$TMP_HISTORY_DIR/.past_jiji_titles.txt" >"$TMP_HISTORY_DIR/.past_jiji_titles.txt.tmp" &&
			mv "$TMP_HISTORY_DIR/.past_jiji_titles.txt.tmp" "$TMP_HISTORY_DIR/.past_jiji_titles.txt"
		tail -200 "$TMP_HISTORY_DIR/.past_jiji_keys.txt" >"$TMP_HISTORY_DIR/.past_jiji_keys.txt.tmp" &&
			mv "$TMP_HISTORY_DIR/.past_jiji_keys.txt.tmp" "$TMP_HISTORY_DIR/.past_jiji_keys.txt"
		# URL hash で重複排除（同じ記事が別タイトルで出現するケースに対応）
		local jiji_url_hash=""
		if [ -f "tmp/google_headlines_meta.json" ]; then
			jiji_url_hash=$(_news_url_hash_for_title_meta "$headline_raw" "tmp/google_headlines_meta.json")
		fi
		if [ -n "$jiji_url_hash" ]; then
			echo "$jiji_url_hash" >>"$PAST_JIJI_URL_HASHES"
			tail -100 "$PAST_JIJI_URL_HASHES" >"${PAST_JIJI_URL_HASHES}.tmp" &&
				mv "${PAST_JIJI_URL_HASHES}.tmp" "$PAST_JIJI_URL_HASHES"
		fi
	fi

	# 5. プロンプト生成 → AI生成 → 再生
	local prompt_file
	prompt_file=$(mktemp /tmp/eloop_radio_prompt_XXXXXXXX)
	export persona_block
	persona_block=$(_radio_persona_block)
	export output_rules
	output_rules="$(_news_sourcing_rules)

$(_radio_output_rules 1000 2000)"
	export _rc_time past_topics game_num score headline grounding_context
	envsubst <"$ELOOP_LIB_DIR/prompts/radio_jiji.md" >"$prompt_file"
	unset persona_block output_rules _rc_time past_topics

	local jiji_result_dir="" jiji_rc=0
	jiji_result_dir=$(mktemp -d /tmp/eloop_jiji_result_XXXXXXXX)
	export RADIO_GEN_RESULT_DIR="$jiji_result_dir"
	local RADIO_QUALITY_SOURCE_MATERIAL="$jiji_material" RADIO_NEWS_ORIGINAL_HEADLINE="$headline_raw"
	_radio_generate_and_play "$prompt_file" "$game_num" "$score" "jiji" --selected-news "$headline" || jiji_rc=$?
	unset RADIO_GEN_RESULT_DIR

	local jiji_archive_headline="$headline" jiji_source_mode="headline"
	if [ "$jiji_self_search" = true ]; then
		jiji_source_mode="self_search"
		jiji_archive_headline=$(head -n 1 "$jiji_result_dir/selected_news.txt" 2>/dev/null | tr -d '\r')
		if [ -z "$jiji_archive_headline" ]; then
			jiji_archive_headline=$(head -n 1 "$jiji_result_dir/summary.txt" 2>/dev/null | tr -d '\r')
		fi
	fi

	if [ "$jiji_rc" -eq 0 ]; then
		if [ "$jiji_self_search" = true ]; then
			if [ -n "$jiji_archive_headline" ] && _append_jiji_read_title "$jiji_archive_headline"; then
				log "[JIJI] 自主探索の既読記録: ${jiji_archive_headline}"
			else
				log "[JIJI] 自主探索の既読記録に失敗（見出し・要約とも取得できず）"
			fi
		fi
		if [ -n "$jiji_archive_headline" ]; then
			local jiji_archive_file jiji_grounding_file
			jiji_archive_file="${TMP_HISTORY_DIR:-tmp/history}/jiji_breaking_archive.jsonl"
			jiji_grounding_file=$(mktemp /tmp/eloop_jiji_grounding_XXXXXXXX)
			# 参照URLは内部の確認用として記録にだけ残す（読み上げ・画面には出さない）。
			printf '%s\n%s\n' "$grounding_context" "$jiji_urls" >"$jiji_grounding_file"
			# 読み上げ本文(body.txt)も記録して、時事ニュースコーナーのスライドの中身にする。
			# 書き込み側が --body-file 未対応の版でも記録自体は止めない（付けずに再実行する）。
			if { [ -s "$jiji_result_dir/body.txt" ] && _append_jiji_breaking_archive \
				--archive "$jiji_archive_file" \
				--headline "$jiji_archive_headline" \
				--summary-file "$jiji_result_dir/summary.txt" \
				--grounding-file "$jiji_grounding_file" \
				--body-file "$jiji_result_dir/body.txt" \
				--source-mode "$jiji_source_mode" 2>/dev/null; } ||
				_append_jiji_breaking_archive \
					--archive "$jiji_archive_file" \
					--headline "$jiji_archive_headline" \
					--summary-file "$jiji_result_dir/summary.txt" \
					--grounding-file "$jiji_grounding_file" \
					--source-mode "$jiji_source_mode"; then
				log "[JIJI] 速報アーカイブを記録: ${jiji_archive_headline}"
			else
				log "[JIJI] 速報アーカイブの記録に失敗（放送は継続）"
			fi
			rm -f "$jiji_grounding_file" 2>/dev/null || true
		else
			log "[JIJI] 速報アーカイブをスキップ（見出しなし）"
		fi
	fi
	[ -n "$jiji_result_dir" ] && rm -rf "$jiji_result_dir" 2>/dev/null
	unset headline grounding_context
	return "$jiji_rc"
}
