#!/usr/bin/env python3
"""ニュース見出しをWeb検索し、原稿モデルへ渡す素材を組み立てる / 原稿から媒体帰属を外す。

  news_material.py collect --headline H [--urls-file F]
      見出しで記事本文と他社の関連見出しを検索し、媒体名・URLを除いた素材を標準出力へ書く。
      素材が無ければ何も書かず終了コード3。確認用のURLは --urls-file だけへ残す。
  news_material.py headline --headline H
      見出し末尾の媒体名を外して書く。
  news_material.py strip-attribution [--headline H]
      標準入力の原稿から「（媒体名）によると」「（媒体名）が報じました」等を外して書く。
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys
import time
from typing import Callable, Sequence
import unicodedata
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
for _path in (str(HERE), str(HERE.parents[1] / "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

MAX_ARTICLES = 4
MAX_ARTICLE_CHARS = 1100
MAX_RELATED = 6
TOTAL_BUDGET_SEC = 45.0
ROUND_BUDGET_SEC = 20.0

# 読み上げ・素材から外す報道機関名。指数名や一般語と衝突するもの（日経平均、「通信」）は含めない。
_OUTLETS = (
    "読売新聞オンライン", "読売新聞", "朝日新聞デジタル", "朝日新聞", "毎日新聞", "日本経済新聞", "日経新聞",
    "日経電子版", "日経ビジネス", "産経新聞", "産経ニュース", "東京新聞", "中日新聞", "北海道新聞", "西日本新聞",
    "共同通信社", "共同通信", "時事通信社", "時事通信", "時事ドットコム", "ロイター通信", "ロイター",
    "ブルームバーグ通信", "ブルームバーグ", "AP通信", "エーピー通信", "AFP通信", "エーエフピー通信", "AFP時事",
    "NHKニュース", "NHK", "エヌエイチケー", "エヌ・エイチ・ケー", "日本テレビ", "日テレ", "テレビ朝日", "テレ朝",
    "TBSテレビ", "TBS", "ティービーエス", "フジテレビ", "テレビ東京", "テレ東", "BBC", "ビービーシー",
    "CNN", "シーエヌエヌ", "CNBC", "Yahoo!ニュース", "Yahoo!ファイナンス", "ヤフーニュース",
    "アルジャジーラ", "ニューヨーク・タイムズ", "ニューヨークタイムズ", "ワシントン・ポスト", "ワシントンポスト",
    "ウォール・ストリート・ジャーナル", "ウォールストリートジャーナル", "フィナンシャル・タイムズ",
    "フィナンシャルタイムズ", "ガーディアン", "ポリティコ", "ニューズウィーク", "ユーロニュース",
    "グローバル・ボイス", "グローバルボイス", "47NEWS", "聯合ニュース", "新華社", "タス通信",
)
_JA = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_OUTLET_TAIL = re.compile(r"\s+[-–—|｜]\s+([^-–—|｜]{1,60})$")
_REPORT_VERB = r"(?:報じ|伝え)"


def split_outlet(headline: str) -> tuple[str, str]:
    """Google News 形式の「見出し - 媒体名」を (見出し, 媒体名) に分ける。"""
    text = " ".join(str(headline or "").split())
    match = _OUTLET_TAIL.search(text)
    if match and match.start() >= 6:
        return text[: match.start()].strip(), match.group(1).strip()
    return text, ""


def _outlet_pattern(headline: str = "") -> str:
    title, outlet = split_outlet(headline)
    names = set(_OUTLETS)
    if len(outlet) >= 2:
        names.add(outlet)
    # その媒体自身がニュースの当事者（見出し本文に名前がある）なら、帰属ではないので触らない。
    names = {name for name in names if name.casefold() not in title.casefold()}
    parts = []
    for name in sorted(names, key=len, reverse=True):
        part = re.escape(name)
        if re.match(r"[A-Za-z0-9]", name):
            part = r"(?<![A-Za-z0-9])" + part
        if re.search(r"[A-Za-z0-9]$", name):
            part += r"(?![A-Za-z0-9])"
        parts.append(part)
    return "(?:" + "|".join(parts) + r")(?:や(?:" + "|".join(parts) + "))*"


def strip_attribution(text: str, headline: str = "") -> str:
    """出典としての媒体名だけを外す。事実の文は残し、当局・調査などの発表主体には触れない。"""
    outlet = _outlet_pattern(headline) + r"(?:など|等)?"
    kind = r"(?:の(?:[^、。\n]{0,6})?(?:報道|記事|見出し|社説|速報|配信|まとめ|サイト))?"
    lead = re.compile(outlet + kind + r"(?:に|で)?(?:よると|よれば|よりますと)[、,]?\s*")
    lead_verb = re.compile(outlet + kind + r"(?:が|の)(?:報じる|伝える)(?:ところ(?:では|によると|によれば)|には)[、,]?\s*")
    aside = re.compile(rf"で[、,]\s*{outlet}{kind}(?:が|は)(?:そう)?{_REPORT_VERB}(?:て(?:いま|おりま)す|ました|ている|た)(?=。|$)")
    said_topic = re.compile(
        rf"^(\s*){outlet}{kind}(?:が|の){_REPORT_VERB}(?:た|ている)のは[、,]?(.+?)"
        r"という(?:話|内容|もの|ニュース|報道|こと)です(。?)$")
    subject = re.compile(
        rf"^(\s*){outlet}{kind}(?:は|が)[、,]?\s*(.+?)[、,]?と{_REPORT_VERB}(?:て(?:いま|おりま)す|ました|ている|た)(。?)$")
    tail = re.compile(
        rf"[、,]?と[、,]?\s*{outlet}{kind}(?:が|は)[、,]?(?:[^、。\n]{{0,12}})?"
        rf"{_REPORT_VERB}(?:て(?:いま|おりま)す|ました|ている|た)(?=。|$)")
    leftover = re.compile(rf"{outlet}{kind}(?:[^。\n]{{0,60}})?(?:報じ|伝え|論じ|指摘し|問いかけ)|{outlet}の[^、。\n]{{0,6}}(?:社説|見出し|記事|報道)")
    mention = re.compile(r"[（(【\[]\s*(?:出典\s*[:：]\s*)?" + outlet + r"\s*[）)】\]]")

    lines = []
    for line in str(text or "").split("\n"):
        kept = []
        for sentence in re.findall(r"[^。]*。|[^。]+$", line):
            new = mention.sub("", sentence)
            new = lead_verb.sub("", lead.sub("", new))
            new = aside.sub("です", new)
            new = said_topic.sub(r"\1\2\3", new)
            new = subject.sub(r"\1\2\3", new)
            new = tail.sub("", new)
            if leftover.search(new):
                continue  # 言い換えられない帰属文は、壊れた文を残さず文ごと外す。
            kept.append(new)
        result = "".join(kept)
        if result.strip() or not line.strip():
            lines.append(result)
    cleaned = "\n".join(lines)
    # 大半が消える異常時は、短すぎる原稿にせず元の原稿を残す。
    return cleaned if len(cleaned.strip()) * 2 >= len(str(text or "").strip()) else str(text or "")


def _terms(text: str) -> set[str]:
    """関連度の比較に使う語（日本語は漢字・カタカナの2文字組、英語は4文字以上の単語）。"""
    norm = unicodedata.normalize("NFKC", text or "").casefold()
    terms = set(re.findall(r"[a-z][a-z'-]{3,}", norm))
    for run in re.findall(r"[\u30a1-\u30ff\u3400-\u9fff]+", norm):
        terms.update(run[i:i + 2] for i in range(len(run) - 1))
    return terms


_BOILERPLATE = re.compile(
    r"ログイン|会員|購読|Cookie|無断転載|著作権|利用規約|プライバシー|アプリ|お申し込み|メールアドレス|パスワード|"
    r"マイページ|お知らせください|フォロー|違反していると思う|"
    r"subscribe|sign in|sign up|newsletter|cookies|all rights reserved", re.I)


def _sentences(text: str) -> list[str]:
    result = []
    for raw in re.findall(r"[^。]*?。|[^。]+$", " ".join(str(text or "").split())):
        if not _JA.search(raw):
            result.extend(part.strip() for part in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", raw))
            continue
        if not raw.endswith("。"):
            continue
        # ページ上部のメニューは空白区切りの短い語の列なので、最後の長いまとまりだけを文とみなす。
        chunks = raw.strip().split(" ")
        kept = [chunks[-1]]
        for chunk in reversed(chunks[:-1]):
            if len(chunk) < 20 or len(chunk) + len(" ".join(kept)) > 240:
                break
            kept.insert(0, chunk)
        result.append(" ".join(kept).strip())
    return [s for s in result if 18 <= len(s) <= 400 and not _BOILERPLATE.search(s)]


def article_excerpt(text: str, headline: str) -> str:
    """記事本文から、見出しに関係する範囲の文だけを取り出す。無関係なページなら空。"""
    title, _ = split_outlet(headline)
    wanted = _terms(title)
    sentences = _sentences(text)
    if not wanted or not sentences:
        return ""
    hits = [len(wanted & _terms(sentence)) for sentence in sentences]
    covered = len(wanted & _terms(" ".join(sentences)))
    if covered < max(2, round(len(wanted) * 0.3)) or max(hits) < 2:
        return ""
    # 最初に関係する文から順に使う。見出しと1語も重ならない文が続いたら記事が終わったとみなす。
    start = next(i for i, count in enumerate(hits) if count >= 2)
    picked: list[str] = []
    misses = size = 0
    for sentence, count in zip(sentences[start:], hits[start:]):
        misses = 0 if count else misses + 1
        if misses > 2 or size + len(sentence) > MAX_ARTICLE_CHARS:
            break
        clean = strip_attribution(sentence).strip()
        if clean and clean not in picked:
            picked.append(clean)
            size += len(clean)
    return "\n".join(picked)


# 他媒体の記事を紹介しているだけのページの目印（例: 「Politico reports」「Read more at yahoo.com」）。
_DIGEST = re.compile(
    r"\bread (?:more|the (?:full|original) (?:story|article|report)) (?:at|on) |"
    r"\boriginally (?:published|appeared) (?:at|on|in|by) |"
    r"\b(?:Politico|Reuters|Bloomberg|AP|The Associated Press|Axios|CNBC|CNN|BBC|NBC News|CBS News|ABC News|"
    r"(?:The )?(?:New York Times|Wall Street Journal|Washington Post|Guardian|Financial Times)) report(?:s|ed)\b|"
    r"続き(?:は|を)[^。]{0,20}(?:元記事|配信元|提供元)|(?:元記事|引用元|情報源)\s*[:：]", re.I)


def is_digest(text: str) -> bool:
    """他媒体の記事の紹介・要約ページか。独立した取材としては数えない。"""
    return bool(_DIGEST.search(" ".join(str(text or "").split())[:3000]))


def is_reprint(left: str, right: str) -> bool:
    """文面の大半が共通する転載か（10文字の並びの重なりで判定）。"""
    def shingles(text: str) -> set[str]:
        norm = re.sub(r"\W+", "", unicodedata.normalize("NFKC", text)).casefold()
        return {norm[i:i + 10] for i in range(max(0, len(norm) - 9))}

    a, b = shingles(left), shingles(right)
    return bool(a and b) and len(a & b) >= 0.4 * min(len(a), len(b))


_PAGE_DATE = re.compile(r"(20\d{2})\s*(?:年|[-/.])\s*(1[0-2]|0?[1-9])\s*(?:月|[-/.])\s*(3[01]|[12]\d|0?[1-9])(?!\d)")


def page_date(text: str) -> str:
    """ページ先頭側に最初に現れる日付。検索には過去の記事も混ざるため、鮮度の手がかりとして渡す。"""
    match = _PAGE_DATE.search(unicodedata.normalize("NFKC", text or ""))
    return "{}年{}月{}日".format(*(int(part) for part in match.groups())) if match else "不明"


def _web_items(queries: Sequence[str], timeout_sec: float) -> list[dict]:
    from docich.web_material import collect_verified_web_material

    bundle = collect_verified_web_material(
        list(queries), env=os.environ, timeout_sec=timeout_sec, domain_diverse=True)
    return [{"url": item.url, "excerpt": item.excerpt} for item in bundle.items]


def _related_items(title: str) -> list[dict]:
    from fetch_radio_grounding import google_news_search

    return google_news_search(title, 12)


def collect(headline: str, *, web: Callable = _web_items, related: Callable = _related_items,
            clock: Callable[[], float] = time.monotonic) -> tuple[str, list[str]]:
    """(素材テキスト, 参照URL)。素材が取れなければ ("", [])。

    参照URLの件数は独立した記事の件数。転載は除き、紹介ページは独立記事が無いときだけ1件使う。
    """
    title, _ = split_outlet(headline)
    title = title[:120]
    if not title:
        return "", []
    deadline = clock() + TOTAL_BUDGET_SEC
    wanted = _terms(title)

    others: list[str] = []
    try:
        for item in related(title):
            other = split_outlet(item.get("title", ""))[0]
            if other and other != title and other not in others and len(wanted & _terms(other)) >= 2:
                others.append(other)
    except Exception as exc:  # 関連見出しは補助。失敗しても記事検索は続ける。
        print(f"related headline search failed: {type(exc).__name__}", file=sys.stderr)
    others = others[:MAX_RELATED]

    articles: list[str] = []
    dates: list[str] = []
    urls: list[str] = []
    digest: tuple[str, str, str] | None = None
    # 1社の記事だけに寄らないよう、2本そろうまで別の言い回しで検索し直す。
    first = [title, f"{title} 経緯 背景"] if _JA.search(title) else [title]
    rounds = [first] + [[other] for other in others[:2]]
    for queries in rounds:
        remaining = deadline - clock()
        if len(articles) >= 2 or remaining < 5:
            break
        try:
            items = web(queries, min(ROUND_BUDGET_SEC, remaining))
        except Exception as exc:
            print(f"article search failed: {type(exc).__name__}", file=sys.stderr)
            continue
        for item in items:
            host = urlsplit(item["url"]).hostname
            if host in {urlsplit(url).hostname for url in urls} or len(articles) >= MAX_ARTICLES:
                continue
            excerpt = article_excerpt(item["excerpt"], title)
            if excerpt and is_digest(item["excerpt"]):
                if digest is None or len(excerpt) > len(digest[0]):
                    digest = (excerpt, page_date(item["excerpt"]), item["url"])
            elif excerpt and not any(is_reprint(excerpt, other) for other in articles):
                articles.append(excerpt)
                dates.append(page_date(item["excerpt"]))
                urls.append(item["url"])

    if not articles and digest:
        articles, dates, urls = [digest[0]], [digest[1]], [digest[2]]
    # 関連見出しは本文の事実を持たない補助。記事が1件も無ければ資料なしとして呼び出し側の代替経路へ渡す。
    if not articles:
        return "", []
    parts = [f"（検索資料{index}・ページ内の日付 {date}）\n{text}"
             for index, (date, text) in enumerate(zip(dates, articles), 1)]
    if others:
        parts.append("（同じ話題を扱う他の見出し）\n" + "\n".join(f"・{item}" for item in others))
    return "\n\n".join(parts), urls


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("collect", "headline", "strip-attribution"))
    parser.add_argument("--headline", default="")
    parser.add_argument("--urls-file")
    args = parser.parse_args(argv)
    if args.command == "headline":
        sys.stdout.write(split_outlet(args.headline)[0])
        return 0
    if args.command == "strip-attribution":
        sys.stdout.write(strip_attribution(sys.stdin.read(), args.headline))
        return 0
    material, urls = collect(args.headline)
    if args.urls_file:
        Path(args.urls_file).write_text("".join(f"{url}\n" for url in urls), encoding="utf-8")
    if not material:
        return 3
    sys.stdout.write(material + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
