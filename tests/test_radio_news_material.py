"""ニュース原稿の素材を見出し検索で作り、媒体名の帰属表現を残さない契約。"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import subprocess

import pytest

from docich.jiji_news_briefing import sanitize_news_text

ROOT = Path(__file__).resolve().parent.parent
RADIO = ROOT / "scripts" / "radio"
_spec = importlib.util.spec_from_file_location("news_material", RADIO / "news_material.py")
news_material = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(news_material)

REST = "\nこの計画には複数の分野が含まれます。今後は国会で議論されます。影響は来年以降に出てきます。"


def strip(sentence: str, headline: str = "") -> str:
    return news_material.strip_attribution(sentence + REST, headline).replace(REST.strip("\n"), "").strip()


@pytest.mark.parametrize("spoken,expected", [
    ("日本経済新聞が報じるには、政府が計画をまとめました。", "政府が計画をまとめました。"),
    ("日本経済新聞の見出しによりますと、両国が一致しました。", "両国が一致しました。"),
    ("発表したのは財務長官で、日本経済新聞が伝えています。", "発表したのは財務長官です。"),
    ("朝日新聞は、支持率が3.6倍に達したと伝えています。", "支持率が3.6倍に達した。"),
    ("関係の強化を打診した、とエヌエイチケーなどが報じています。", "関係の強化を打診した。"),
    ("日本経済新聞が伝えたのは、政府が計画をまとめたという話です。", "政府が計画をまとめた。"),
    ("朝日新聞の社説が、強権政治と評した、というのが今回の見出しです。", ""),
])
def test_strips_outlet_attribution_but_keeps_the_fact(spoken, expected):
    assert strip(spoken) == expected


@pytest.mark.parametrize("sentence", [
    "気象庁によると、許可制度は1952年に始まりました。",
    "日経平均は3日ぶりに反発しました。",
    "契約の多い通信は、売り上げが急変しにくい業種です。",
])
def test_keeps_official_sources_and_ordinary_words(sentence):
    assert strip(sentence) == sentence


def test_outlet_from_the_headline_is_stripped_but_an_outlet_in_the_news_is_kept():
    assert strip("埼玉新聞によると、開票は夜です。", "市議選の開票作業 - 埼玉新聞") == "開票は夜です。"
    kept = "NHKは、受信料を下げると伝えました。"
    assert strip(kept, "NHKが受信料を値下げへ - 朝日新聞") == kept


def test_stripping_never_discards_most_of_the_script():
    text = "朝日新聞の社説が、強権政治と評しました。"
    assert news_material.strip_attribution(text) == text


ARTICLE = (
    "ログイン 会員登録 トップ 政治 経済 2026年12月24日 政府は半導体など17分野の官民投資の計画をまとめました。"
    "官民投資の総額は5年間で160兆円を見込みます。半導体への投資が最も大きくなります。"
    "メールアドレスとパスワードのみで登録できます。"
)
HEADLINE = "半導体など17分野の官民投資5年計画 政府支出は2割 - 日本経済新聞"


def test_collect_searches_by_headline_and_hides_outlets_and_urls():
    calls = []

    def web(queries, _timeout):
        calls.append(queries)
        second = "17分野の官民投資をめぐり、首相は会議で半導体の重要性を強調しました。民間の投資をどう促すかが課題です。"
        return [{"url": f"https://example{len(calls)}.com/a", "excerpt": ARTICLE if len(calls) == 1 else second}]

    material, urls = news_material.collect(
        HEADLINE, web=web, related=lambda _t: [{"title": "官民投資に160兆円 半導体が柱 - 時事ドットコム"}])
    assert calls[0][0] == "半導体など17分野の官民投資5年計画 政府支出は2割"
    assert calls[1] == ["官民投資に160兆円 半導体が柱"]  # 1社だけなら別の見出しで検索し直す
    assert urls == ["https://example1.com/a", "https://example2.com/a"]
    assert "2026年12月24日" in material and "5年間で160兆円" in material
    for hidden in ("日本経済新聞", "時事ドットコム", "https://", "パスワード", "ログイン"):
        assert hidden not in material


def test_collect_rejects_unrelated_pages():
    # 実例: 日産株の見出しに対して「東日本大震災」の項目が素材になっていた。
    page = "東日本大震災は、2011年3月11日に発生した大規模な地震災害の総称である。津波の被害も大きかった。"
    assert news_material.collect(
        "日産自動車株が一時14.5%高 経営再建に期待", web=lambda q, t: [{"url": "https://e.com", "excerpt": page}],
        related=lambda _t: []) == ("", [])


DIGEST_A = "ログイン 官民投資の計画を政府がまとめたと伝えられました。官民投資の総額は160兆円です。 Read more at yahoo.com"
DIGEST_B = "政府の官民投資は半導体が柱になります。官民投資の計画は17分野に及びます。 元記事: 別のサイト"


def _collect_pages(*pages):
    items = [{"url": f"https://e{i}.com/a", "excerpt": page} for i, page in enumerate(pages)]
    return news_material.collect(HEADLINE, web=lambda q, t: items, related=lambda _t: [])


def test_digest_pages_count_as_one_and_only_without_an_original_article():
    material, urls = _collect_pages(DIGEST_A, DIGEST_B)
    assert len(urls) == 1 and "検索資料2" not in material
    assert _collect_pages(DIGEST_A, ARTICLE)[1] == ["https://e1.com/a"]


def test_the_observed_english_digest_is_recognised():
    assert news_material.is_digest("Bishops prepare a lobbying push for AI safety rules, Politico reports . AI in Education")
    assert not news_material.is_digest("The bishop told Reuters that the task force would meet in January.")


def test_two_pages_of_one_site_are_one_source():
    items = [{"url": f"https://same.example/{i}", "excerpt": page} for i, page in enumerate(
        [ARTICLE, "政府は官民投資の会議を開きました。半導体を含む計画の進め方を話し合いました。"])]
    assert news_material.collect(HEADLINE, web=lambda q, t: items, related=lambda _t: [])[1] == [items[0]["url"]]


def test_reprinted_text_is_not_a_second_source():
    assert _collect_pages(ARTICLE, "別サイト " + ARTICLE)[1] == ["https://e0.com/a"]


def test_related_headlines_alone_are_not_material():
    related = [{"title": "官民投資に160兆円 半導体が柱 - 時事ドットコム"},
               {"title": "半導体の官民投資計画を決定 - 毎日新聞"}]
    assert news_material.collect(HEADLINE, web=lambda q, t: [], related=lambda _t: related) == ("", [])


def test_collect_survives_search_failures():
    def fail(*_args):
        raise OSError("down")

    assert news_material.collect(HEADLINE, web=fail, related=fail) == ("", [])


def test_corner_view_sanitizer_handles_the_same_phrase():
    assert sanitize_news_text("日本経済新聞が報じるには、政府が計画をまとめました。") == "政府が計画をまとめました。"


def _run_jiji(tmp_path: Path, collector_body: str) -> dict[str, str]:
    (tmp_path / "prompts").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "tmp" / "history").mkdir(parents=True)
    (tmp_path / "lib" / "fetch_google_headlines.py").write_text("", encoding="utf-8")
    (tmp_path / "lib" / "jiji_breaking_archive.py").write_text(
        "import sys\na=sys.argv\nopen('archive.txt','w').write(a[a.index('--headline')+1]+'\\n'"
        "+open(a[a.index('--grounding-file')+1]).read())\n", encoding="utf-8")
    (tmp_path / "prompts" / "radio_jiji.md").write_text(
        "H=${headline}\nG=${grounding_context}\n${output_rules}\n", encoding="utf-8")
    (tmp_path / "prompts" / "radio_jiji_research.md").write_text("${headline}\n", encoding="utf-8")
    (tmp_path / "tmp" / "google_headlines.txt").write_text(
        "■ 最初の話題です - 朝日新聞\n■ 二番目の話題です - 日本経済新聞\n■ 三番目の話題です - 毎日新聞\n", encoding="utf-8")
    script = r'''
source "$1"
log() { printf '%s\n' "$*" >>run.log; }
_radio_time_context() { _rc_time=now; }
_radio_past_topics_block() { :; }
_radio_persona_block() { :; }
_radio_output_rules() { echo RULES; }
_filter_unread_jiji_blocks() { cat; }
_news_title_key() { printf '%s' "$1"; }
_news_url_hash_for_title_meta() { :; }
_run_opencode_jiji_research() { echo research >>research.log; echo "AIの調査結果"; }
_fetch_google_headlines() { :; }
_append_jiji_breaking_archive() { python3 "$ELOOP_LIB_DIR/lib/jiji_breaking_archive.py" "$@"; }
_radio_generate_and_play() {
	cp "$1" prompt.txt; shift 5; printf '%s' "$1" >selected.txt
	printf '%s' "$RADIO_QUALITY_SOURCE_MATERIAL" >quality.txt
	printf '%s' "$RADIO_NEWS_ORIGINAL_HEADLINE" >original.txt
}
''' + collector_body + '\nstart_radio_corner_jiji 1 2\n'
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "LC_ALL": "C.UTF-8",
           "ELOOP_LIB_DIR": str(tmp_path), "TMP_HISTORY_DIR": "tmp/history",
           "PAST_JIJI_URL_HASHES": "tmp/history/hashes", "RADIO_MAIN_PREPASS_AGENT": "amd:test"}
    result = subprocess.run(["bash", "-c", script, "bash", str(RADIO / "radio_corners.sh")],
                            cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return {path.name: path.read_text(encoding="utf-8")
            for path in [*tmp_path.glob("*.txt"), *tmp_path.glob("*.log"),
                         tmp_path / "tmp/history/.past_jiji_titles.txt"]}


def test_jiji_picks_the_topic_with_multiple_articles_and_never_shows_the_outlet(tmp_path):
    out = _run_jiji(tmp_path, r'''
_news_collect_material() {
	case "$1" in
	最初*) printf 'https://a.example/1\n' >"$2"; echo "資料が一つ" ;;
	二番目*) printf 'https://b.example/1\nhttps://c.example/2\n' >"$2"; echo "資料が二つ" ;;
	*) echo unexpected >>unexpected.log; return 3 ;;
	esac
}''')
    assert "H=二番目の話題です\n" in out["prompt.txt"]
    assert "G=資料が二つ" in out["prompt.txt"]
    assert "日本経済新聞" not in out["prompt.txt"]
    assert "媒体名、記事の出典、URLは、本文にも要約にも一切書かない" in out["prompt.txt"]
    # 予告記事の内容を、実施済みのこととして話させない。
    assert "予定の日付を過ぎていても済んだこととして話さない" in out["prompt.txt"]
    assert out["selected.txt"] == "二番目の話題です"
    assert out["quality.txt"] == "資料が二つ"
    assert out["original.txt"] == "二番目の話題です - 日本経済新聞"
    # 既読判定は取得側と同じ元の見出しで残し、URLは内部の記録だけに残す。
    assert out[".past_jiji_titles.txt"].strip() == "二番目の話題です - 日本経済新聞"
    assert "https://b.example/1" in out["archive.txt"] and "https://" not in out["prompt.txt"]
    assert "research.log" not in out and "unexpected.log" not in out


def test_jiji_falls_back_to_research_when_search_finds_nothing(tmp_path):
    out = _run_jiji(tmp_path, "_news_collect_material() { return 3; }")
    assert "H=最初の話題です\n" in out["prompt.txt"]
    assert "G=AIの調査結果" in out["prompt.txt"]
    assert "research" in out["research.log"]


def test_spam_verdict_accepts_only_a_single_bounded_token():
    script = r'''
source "$1"
check() {
  if _news_spam_verdict_valid "$1"; then printf '%s=accept\n' "$2"; else printf '%s=reject\n' "$2"; fi
}
check 'NEWS' exact
check 'spam' lowercase
check 'NEWS because the article is timely' explained
check 'NEWS? No, actually SPAM' contradiction
check 'N E W S' splitletters
check 'SPAM.' punctuated
check $' NEWS\n' spaced
check $' NEWS\nsecond line' secondline
check 'NEWSです' prefixjp
check '記事はNEWS' embedded
check 'UNKNOWN' unknown
check '' empty
printf 'canonical=%s\n' "$(_news_spam_verdict_token 'SPAM.')"
(
  set -e
  invalid=$(_news_spam_verdict_token 'UNKNOWN' || true)
  printf 'invalid-empty=%s\n' "${invalid:-yes}"
)
'''
    result = subprocess.run(
        ["bash", "-c", script, "bash", str(RADIO / "radio_news.sh")],
        env={"PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8"},
        text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "exact=accept",
        "lowercase=accept",
        "explained=reject",
        "contradiction=reject",
        "splitletters=reject",
        "punctuated=accept",
        "spaced=accept",
        "secondline=reject",
        "prefixjp=reject",
        "embedded=reject",
        "unknown=reject",
        "empty=reject",
        "canonical=SPAM",
        "invalid-empty=yes",
    ]


def _run_news(tmp_path: Path, collector_body: str) -> tuple[str, str]:
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "news.txt").write_text(
        "■ 一番目の話題です - 朝日新聞\n一番目のRSS要約\n\n■ 二番目の話題です - 毎日新聞\n二番目のRSS要約\n\n"
        "■ 三番目の話題です - 日本経済新聞\n三番目のRSS要約\n【内部メタ情報・読み上げ禁止】公開日時=now\n", encoding="utf-8")
    script = r'''
source "$1"
log() { printf '%s\n' "$*" >>run.log; }
_radio_time_context() { :; }; _radio_past_topics_block() { :; }; _radio_persona_block() { :; }
_radio_output_rules() { echo RULES; }
_filter_unread_news_blocks() { cat; }
_prepare_news_prompt_blocks() { printf '%s\n' "$1"; }
_random_pick_news_block() { printf '%s\n' "$1" | awk '/^■ /{n++} n==1{print}'; }
_news_ai_spam_check() { return 1; }
_news_title_key() { printf '%s' "$1"; }
_news_topic_key() { :; }; _news_source_key_for_title() { :; }; _news_url_hash_for_title() { :; }
_append_news_read_source() { :; }; _append_news_read_url_hash() { :; }
_radio_generate_and_play() { cp "$1" prompt.txt; }
PAST_NEWS_READ=read.txt PAST_NEWS_READ_KEYS=keys.txt PAST_NEWS_TOPIC_KEYS=topics.txt
''' + collector_body + "\nstart_radio_corner_news 1 2\n"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "LC_ALL": "C.UTF-8"}
    result = subprocess.run(["bash", "-c", script, "bash", str(RADIO / "radio_corners.sh")],
                            cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return ((tmp_path / "prompt.txt").read_text(encoding="utf-8"),
            (tmp_path / "read.txt").read_text(encoding="utf-8").strip())


def test_news_tries_other_headlines_until_two_articles_are_found(tmp_path):
    prompt, read = _run_news(tmp_path, r'''
_news_collect_material() {
	case "$1" in
	一番目*) return 3 ;;
	二番目*) echo https://a.example/1 >"$2"; echo "資料が一つ" ;;
	三番目*) printf 'https://b.example/1\nhttps://c.example/2\n' >"$2"; echo "資料が二つ" ;;
	esac
}''')
    assert "■ 三番目の話題です\n【内部メタ情報・読み上げ禁止】公開日時=now\n" in prompt
    assert "資料が二つ" in prompt
    for absent in ("RSS要約\n【", "三番目のRSS要約", "資料が一つ", "日本経済新聞", "https://"):
        assert absent not in prompt
    # 使わなかった候補は既読にしない。
    assert read == "三番目の話題です - 日本経済新聞"


def test_news_keeps_the_first_pick_when_no_headline_has_material(tmp_path):
    prompt, read = _run_news(tmp_path, "_news_collect_material() { return 3; }")
    assert "一番目のRSS要約" in prompt and "二番目" not in prompt
    assert read == "一番目の話題です - 朝日新聞"


def test_news_corner_uses_search_material_and_model_never_sees_outlet_metadata():
    corners = (RADIO / "radio_corners.sh").read_text(encoding="utf-8")
    news = corners[corners.index("start_radio_corner_news() {"):corners.index("start_radio_corner_strategy() {")]
    assert "${news_prompt_block}\n---" in news
    assert "$(_news_sourcing_rules)" in news
    context = (RADIO / "radio_news_context.sh").read_text(encoding="utf-8")
    assert not re.search(r"媒体=", context)
