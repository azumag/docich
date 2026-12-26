#!/usr/bin/env python3
"""Fetch news from public RSS sources and emit backward-compatible output."""

from __future__ import annotations

import html
import hashlib
import json
import os
import random
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def _default_root_dir() -> str:
    override = os.environ.get("NEWS_FETCH_ROOT")
    if override:
        return os.path.abspath(override)
    soren_root = os.environ.get("SOREN_ROOT")
    if soren_root:
        return os.path.abspath(soren_root)
    eloop_root = os.environ.get("ELOOP_LIB_DIR")
    if eloop_root:
        return os.path.abspath(eloop_root)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))


ROOT_DIR = _default_root_dir()
TMP_DIR = os.path.join(ROOT_DIR, "tmp")
TMP_HISTORY_DIR = os.path.join(TMP_DIR, "history")
TMP_STATE_DIR = os.path.join(TMP_DIR, "state")

OUTFILE = os.path.join(TMP_DIR, "news.txt")
META_OUTFILE = os.path.join(TMP_DIR, "news_meta.json")
# 取得しただけの記事ではなく、radio_news.sh が実際に選定した記事だけを既読にする。
PAST_NEWS = os.path.join(TMP_HISTORY_DIR, "past_news_read.txt")
PAST_NEWS_LINK_HASHES = os.path.join(TMP_HISTORY_DIR, "past_news_url_hashes.txt")
LAST_NEWS_CACHE = os.path.join(TMP_STATE_DIR, ".news_last_success.txt")
LAST_NEWS_META_CACHE = os.path.join(TMP_STATE_DIR, ".news_last_success_meta.json")
FETCH_STATUS_FILE = os.path.join(TMP_STATE_DIR, ".news_fetch_status.json")
NEWS_ALLOW_STALE_CACHE = os.environ.get("NEWS_ALLOW_STALE_CACHE", "0")
try:
    NEWS_MAX_AGE_HOURS = max(1, int(os.environ.get("NEWS_MAX_AGE_HOURS", "48")))
except ValueError:
    NEWS_MAX_AGE_HOURS = 48

PER_SOURCE_LIMIT = 30
SUMMARY_LIMIT = 4000
REQUEST_TIMEOUT = 8.0
USER_AGENT = "soren-news-fetcher/1.0"

# --- sports filter (shared logic) ---
try:
    sys_path_backup = os.path.dirname(__file__)
    if sys_path_backup not in sys.path:
        sys.path.insert(0, sys_path_backup)
    from sports_filter import is_sports_title  # type: ignore
except Exception:  # fallback: no filter if module missing
    def is_sports_title(title: str) -> bool:  # type: ignore
        return False

try:
    from news_topic_filter import is_low_value_news_title, is_public_interest_news_title  # type: ignore
except Exception:  # fallback: keep fetching if the optional filter cannot load
    def is_low_value_news_title(title: str) -> bool:  # type: ignore
        return False
    def is_public_interest_news_title(title: str) -> bool:  # type: ignore
        return True

DISABLED_SOURCE_NAMES = {"首相官邸", "Kantei", "kantei"}
FILTER_REASON_KEYS = (
    "missing_identity",
    "missing_published_at",
    "stale_published_at",
    "past_title",
    "past_link",
    "past_link_hash",
    "duplicate_title",
    "duplicate_link",
    "duplicate_link_hash",
    "sports",
    "low_value_topic",
    "outside_public_affairs",
    "passed",
)
FILTER_SAMPLE_LIMIT = 3


def should_exclude_wikinews_author(author: str, source_key: str) -> bool:
    if not source_key.startswith("wikinews"):
        return False
    normalized = unicodedata.normalize("NFKC", author or "")
    normalized = re.sub(r"\s+", "", normalized)
    return normalized in {"トモモ", "背後のトモモ"}

SOURCES = [
    # 社会・政治・国際情勢・経済/ビジネスに限定したGoogle News RSSを使う。
    # 総合トップと科学カテゴリは、芸能・スポーツ・製品紹介の混入が多いため使わない。
    # AIの記憶による自主選定は行わず、この実在見出し・URL・pubDateを後段へ渡す。
    {
        "url": "https://news.google.com/rss/search?q=%E7%A4%BE%E4%BC%9A+OR+%E5%8F%B8%E6%B3%95+OR+%E4%BA%8B%E4%BB%B6+OR+%E7%81%BD%E5%AE%B3+OR+%E5%8A%B4%E5%83%8D+OR+%E7%A6%8F%E7%A5%89&hl=ja&gl=JP&ceid=JP:ja",
        "key": "google_news_jp_society",
        "name": "Google News 日本社会",
        "license": "各配信元",
        "lang": "ja",
        "scope": "domestic",
    },
    {
        "url": "https://news.google.com/rss/search?q=%E6%94%BF%E6%B2%BB+OR+%E5%9B%BD%E4%BC%9A+OR+%E9%A6%96%E7%9B%B8+OR+%E6%94%BF%E5%BA%9C+OR+%E9%81%B8%E6%8C%99&hl=ja&gl=JP&ceid=JP:ja",
        "key": "google_news_jp_politics",
        "name": "Google News 日本政治",
        "license": "各配信元",
        "lang": "ja",
        "scope": "domestic",
    },
    {
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx6TVdZU0FtcGhHZ0pLVUNnQVAB?hl=ja&gl=JP&ceid=JP%3Aja",
        "key": "google_news_jp_business",
        "name": "Google News 日本経済",
        "license": "各配信元",
        "lang": "ja",
        "scope": "domestic",
    },
    {
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx1YlY4U0FtcGhHZ0pLVUNnQVAB?hl=ja&gl=JP&ceid=JP%3Aja",
        "key": "google_news_jp_world",
        "name": "Google News 国際",
        "license": "各配信元",
        "lang": "ja",
        "scope": "domestic",
    },
    # --- 日本の政治系ソース (国内政治の比率を上げるため) ---
    {
        "url": "https://www.nhk.or.jp/rss/news/cat4.xml",
        "key": "nhk_politics",
        "name": "NHK 政治",
        "license": "NHK",
        "lang": "ja",
        "scope": "domestic",
    },
    # --- 海外ソース (国内ニュースへの偏重を是正するため、2026-10-17 追加) ---
    # Google News の英語トピック面と、世界情勢・経済を継続配信している主要媒体。
    # 見出しは英語のまま取り込み、生成側で日本語に翻訳して扱う。
    # scope=overseas は選定時の domestic/overseas バランス (lib/news_priority.py) が使う。
    {
        "url": "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-US&gl=US&ceid=US:en",
        "key": "google_news_world_en",
        "name": "Google News World(EN)",
        "license": "各配信元",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-US&gl=US&ceid=US:en",
        "key": "google_news_business_en",
        "name": "Google News Business(EN)",
        "license": "各配信元",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "key": "bbc_world",
        "name": "BBC World",
        "license": "BBC",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://www.theguardian.com/world/rss",
        "key": "guardian_world",
        "name": "The Guardian World",
        "license": "Guardian News & Media",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml",
        "key": "nyt_world",
        "name": "The New York Times World",
        "license": "The New York Times",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://feeds.npr.org/1004/rss.xml",
        "key": "npr_world",
        "name": "NPR World",
        "license": "NPR",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://www.france24.com/en/world/rss",
        "key": "france24_world",
        "name": "France 24 World",
        "license": "France Médias Monde",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://rss.dw.com/rdf/rss-en-world",
        "key": "dw_world",
        "name": "DW World",
        "license": "Deutsche Welle",
        "lang": "en",
        "scope": "overseas",
    },
    # NOTE: Wikinews (ja/en/fr/ru/de/ar/cs/eo/fi/he/pl/uk/zh) は 2026-08-26 に削除した。
    # Special:NewPages の RSS も API (list=recentchanges&rctype=new) も全言語で 0 件を返し、
    # 上流が事実上休止していたため。13 ソース分の無駄な HTTP 取得も止まる。
    {
        "url": "https://jp.globalvoices.org/feed/",
        "key": "globalvoices",
        "name": "Global Voices",
        "license": "CC BY 3.0",
        "lang": "ja",
        "scope": "overseas",
    },
    {
        "url": "https://globalvoices.org/feed/",
        "key": "globalvoices_en",
        "name": "Global Voices(EN)",
        "license": "CC BY 3.0",
        "lang": "en",
        "scope": "overseas",
    },
    {
        "url": "https://fr.globalvoices.org/feed/",
        "key": "globalvoices_fr",
        "name": "Global Voices(FR)",
        "license": "CC BY 3.0",
        "lang": "fr",
        "scope": "overseas",
    },
    {
        "url": "https://ru.globalvoices.org/feed/",
        "key": "globalvoices_ru",
        "name": "Global Voices(RU)",
        "license": "CC BY 3.0",
        "lang": "ru",
        "scope": "overseas",
    },
    {
        "url": "https://es.globalvoices.org/feed/",
        "key": "globalvoices_es",
        "name": "Global Voices(ES)",
        "license": "CC BY 3.0",
        "lang": "es",
        "scope": "overseas",
    },
    {
        "url": "https://ar.globalvoices.org/feed/",
        "key": "globalvoices_ar",
        "name": "Global Voices(AR)",
        "license": "CC BY 3.0",
        "lang": "ar",
        "scope": "overseas",
    },
    {
        "url": "https://de.globalvoices.org/feed/",
        "key": "globalvoices_de",
        "name": "Global Voices(DE)",
        "license": "CC BY 3.0",
        "lang": "de",
        "scope": "overseas",
    },
    {
        "url": "https://pt.globalvoices.org/feed/",
        "key": "globalvoices_pt",
        "name": "Global Voices(PT)",
        "license": "CC BY 3.0",
        "lang": "pt",
        "scope": "overseas",
    },
    {
        "url": "https://zhs.globalvoices.org/feed/",
        "key": "globalvoices_zh",
        "name": "Global Voices(ZH)",
        "license": "CC BY 3.0",
        "lang": "zh",
        "scope": "overseas",
    },
]


def source_family(key: str) -> str:
    """Group wikinews/globalvoices variants together for balanced selection."""
    if key.startswith("wikinews"):
        return "wikinews"
    if key.startswith("globalvoices"):
        return "globalvoices"
    if key.startswith("google_news"):
        return "google_news"
    return key


def ensure_dirs() -> None:
    os.makedirs(TMP_DIR, exist_ok=True)
    os.makedirs(TMP_HISTORY_DIR, exist_ok=True)
    os.makedirs(TMP_STATE_DIR, exist_ok=True)


def http_get(url: str, timeout: float = REQUEST_TIMEOUT) -> str:
    url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=-._~%")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def strip_tags(text: str) -> str:
    text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text or "", flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return collapse_ws(text)


def trim_summary(text: str, limit: int = SUMMARY_LIMIT) -> str:
    text = collapse_ws(text)
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def title_key(title: str) -> str:
    s = unicodedata.normalize("NFKC", title or "").strip().lower()
    s = re.sub(r"[\s\u3000]+", "", s)
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] not in ("P", "S"))
    s = s.replace("yahooニュース", "").replace("yahoo!ニュース", "")
    return s[:240]


def link_hash(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


def safe_unlink(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def write_text(path: str, text: str) -> None:
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp_path, path)


def write_json(path: str, data) -> None:
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, path)


def write_fetch_status(data: dict) -> None:
    payload = dict(data)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    write_json(FETCH_STATUS_FILE, payload)


def new_filter_reason_counts() -> dict[str, int]:
    return {key: 0 for key in FILTER_REASON_KEYS}


def new_filter_stats() -> dict:
    return {
        "overall": new_filter_reason_counts(),
        "by_source": {},
        "samples": {},
    }


def note_filter_reason(stats: dict, source_key: str, reason: str, item: dict) -> None:
    overall = stats.setdefault("overall", new_filter_reason_counts())
    overall[reason] = int(overall.get(reason, 0) or 0) + 1

    by_source = stats.setdefault("by_source", {})
    source_counts = by_source.setdefault(source_key, new_filter_reason_counts())
    source_counts[reason] = int(source_counts.get(reason, 0) or 0) + 1

    if reason == "passed":
        return

    title = collapse_ws((item or {}).get("title", ""))
    if not title:
        return

    samples = stats.setdefault("samples", {}).setdefault(reason, [])
    if title in samples or len(samples) >= FILTER_SAMPLE_LIMIT:
        return
    samples.append(title)


def load_lines(path: str) -> list[str]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return [line.rstrip("\n") for line in f if line.strip()]
    except OSError:
        return []


def append_and_trim(path: str, values: list[str], max_lines: int) -> None:
    lines = load_lines(path)
    lines.extend(v for v in values if v)
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    if lines:
        write_text(path, "\n".join(lines) + "\n")
    else:
        safe_unlink(path)


def load_text(path: str) -> str:
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def load_json(path: str):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def filter_disabled_cached_outputs(news_text: str, meta: dict) -> tuple[str, dict]:
    filtered_meta = {
        title: item
        for title, item in meta.items()
        if collapse_ws((item or {}).get("source", "")) not in DISABLED_SOURCE_NAMES
        and not should_exclude_wikinews_author(
            (item or {}).get("author", ""),
            (item or {}).get("source_key", ""),
        )
        and not is_sports_title(title)
        and not is_low_value_news_title(title)
        # 日本語Google Newsは検索・トピック面の混入を抑えるため公開関心の
        # ポジティブ判定を通す。英語のWORLD/BUSINESSトピック面はもともと
        # 国際情勢・経済面なので、同じ日本語キーワード判定は適用しない。
        and (
            not (item or {}).get("source_key", "").startswith("google_news_jp_")
            or is_public_interest_news_title(title)
        )
    }
    # quick exit only if no filtering happened (including sports)
    if len(filtered_meta) == len(meta):
        # still need to check if any sports title would have been filtered
        # (len equal means no disabled/sports found)
        return news_text, filtered_meta

    blocks = []
    current = []
    for raw_line in news_text.splitlines():
        line = raw_line.rstrip()
        if line.startswith("■ "):
            if current:
                blocks.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append(current)

    filtered_blocks = []
    for block in blocks:
        title = block[0][2:].strip() if block and block[0].startswith("■ ") else ""
        if title in filtered_meta:
            filtered_blocks.append("\n".join(block).rstrip())

    filtered_text = "\n\n".join(filtered_blocks).strip()
    if filtered_text:
        filtered_text += "\n"
    return filtered_text, filtered_meta


def restore_stale_cache() -> bool:
    if NEWS_ALLOW_STALE_CACHE != "1":
        return False
    news_text = load_text(LAST_NEWS_CACHE)
    meta = load_json(LAST_NEWS_META_CACHE)
    if not news_text or not isinstance(meta, dict):
        return False
    news_text, meta = filter_disabled_cached_outputs(news_text, meta)
    if not news_text or not meta:
        return False
    write_text(OUTFILE, news_text)
    write_json(META_OUTFILE, meta)
    return True


def clear_outputs() -> None:
    safe_unlink(OUTFILE)
    safe_unlink(META_OUTFILE)


def localname(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def child_text(item: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in list(item):
        if localname(child.tag) in wanted:
            return collapse_ws("".join(child.itertext()))
    return ""


def child_attr(item: ET.Element, attr_name: str) -> str:
    for key, value in item.attrib.items():
        if localname(key) == attr_name:
            return collapse_ws(value)
    return ""


def extract_link(item: ET.Element) -> str:
    for child in list(item):
        if localname(child.tag) != "link":
            continue
        text = collapse_ws("".join(child.itertext()))
        if text:
            return text
        for key, value in child.attrib.items():
            if localname(key) in {"resource", "href"}:
                return collapse_ws(value)
    return child_attr(item, "about")


def extract_published_text(item: ET.Element) -> str:
    return child_text(item, "pubDate", "published", "updated", "date")


def parse_published(value: str) -> tuple[int, str]:
    value = collapse_ws(value)
    if not value:
        return 0, ""

    dt = None
    try:
        dt = parsedate_to_datetime(value)
    except Exception:
        dt = None

    if dt is None:
        iso_candidate = value.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(iso_candidate)
        except Exception:
            dt = None

    if dt is None:
        return 0, value

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ts = int(dt.timestamp())
    normalized = dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return ts, normalized


def iter_items(root: ET.Element):
    for elem in root.iter():
        if localname(elem.tag) == "item":
            yield elem


def strip_wikitext(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<ref\b[^>]*>.*?</ref>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", r"\2", text)
    for _ in range(4):
        new_text = re.sub(r"\{\{[^{}]*\}\}", " ", text)
        if new_text == text:
            break
        text = new_text
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"''+", "", text)
    text = strip_tags(text)
    return trim_summary(text)


def clean_item(source: dict, item: ET.Element) -> dict | None:
    title = strip_tags(child_text(item, "title"))
    url = extract_link(item)
    if not title or not url:
        return None

    raw_description = child_text(item, "description")
    if not raw_description:
        raw_description = child_text(item, "encoded")

    if source["key"].startswith("wikinews"):
        summary = strip_wikitext(raw_description)
    else:
        summary = trim_summary(strip_tags(raw_description))

    author = strip_tags(child_text(item, "creator", "author"))
    if should_exclude_wikinews_author(author, source["key"]):
        return None

    published_ts, published_at = parse_published(extract_published_text(item))

    return {
        "title": title,
        "url": url,
        "summary": summary,
        "source": source["name"],
        "author": author,
        "license": source["license"],
        "lang": source.get("lang", "ja"),
        "source_key": source["key"],
        "scope": source.get("scope", ""),
        "published_ts": published_ts,
        "published_at": published_at,
    }


def fetch_source_items(source: dict) -> list[dict]:
    try:
        raw = http_get(source["url"])
    except Exception:
        return []
    if not raw.strip():
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []

    items = []
    for item in iter_items(root):
        cleaned = clean_item(source, item)
        if cleaned:
            items.append(cleaned)
    items.sort(key=lambda item: (item.get("published_ts", 0), item.get("title", "")), reverse=True)
    return items


def dedupe_candidates(all_source_items: dict[str, list[dict]]) -> tuple[dict[str, list[dict]], dict]:
    past_title_keys = {title_key(title) for title in load_lines(PAST_NEWS)}
    past_link_hashes = set(load_lines(PAST_NEWS_LINK_HASHES))
    seen_title_keys: set[str] = set()
    seen_links: set[str] = set()
    seen_link_hashes: set[str] = set()
    filtered: dict[str, list[dict]] = {}
    filter_stats = new_filter_stats()
    freshness_cutoff = int(datetime.now(timezone.utc).timestamp()) - NEWS_MAX_AGE_HOURS * 3600

    for source in SOURCES:
        key = source["key"]
        source_items = []
        for item in all_source_items.get(key, []):
            item_title_key = title_key(item["title"])
            item_link = item["url"]
            item_link_hash = link_hash(item_link)
            try:
                published_ts = int(item.get("published_ts", 0) or 0)
            except (TypeError, ValueError):
                published_ts = 0
            reason = "passed"
            if not item_title_key or not item_link:
                reason = "missing_identity"
            elif published_ts <= 0:
                reason = "missing_published_at"
            elif published_ts < freshness_cutoff:
                reason = "stale_published_at"
            elif is_sports_title(item["title"]):
                reason = "sports"
            elif is_low_value_news_title(item["title"]):
                reason = "low_value_topic"
            elif key.startswith("google_news_jp_") and not is_public_interest_news_title(item["title"]):
                reason = "outside_public_affairs"
            elif item_title_key in past_title_keys:
                reason = "past_title"
            elif item_link_hash and item_link_hash in past_link_hashes:
                reason = "past_link_hash"
            elif item_title_key in seen_title_keys:
                reason = "duplicate_title"
            elif item_link in seen_links:
                reason = "duplicate_link"
            elif item_link_hash and item_link_hash in seen_link_hashes:
                reason = "duplicate_link_hash"

            note_filter_reason(filter_stats, key, reason, item)
            if reason != "passed":
                continue
            seen_title_keys.add(item_title_key)
            seen_links.add(item_link)
            if item_link_hash:
                seen_link_hashes.add(item_link_hash)
            source_items.append(item)
        if source_items:
            filtered[key] = source_items
    return filtered, filter_stats


def pick_articles(candidates: dict[str, list[dict]]) -> list[dict]:
    """Return candidate articles, preferring fresher items while keeping source diversity."""
    source_order = [source["key"] for source in SOURCES if candidates.get(source["key"])]
    source_order.sort(
        key=lambda key: max((item.get("published_ts", 0) for item in candidates.get(key, [])), default=0),
        reverse=True,
    )

    selected = []
    offsets = {key: 0 for key in source_order}

    # Round-robin across sources for diversity
    while True:
        progressed = False
        for key in source_order:
            index = offsets.get(key, 0)
            items = candidates.get(key, [])
            if index >= len(items) or index >= PER_SOURCE_LIMIT:
                continue
            selected.append(items[index])
            offsets[key] = index + 1
            progressed = True
        if not progressed:
            break

    return selected


def render_news(selected: list[dict]) -> str:
    blocks = []
    for item in selected:
        block = [f"■ {item['title']}"]
        if item["summary"]:
            block.append(item["summary"])
        blocks.append("\n".join(block))
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


def render_meta(selected: list[dict]) -> dict[str, dict]:
    meta = {}
    for item in selected:
        meta[item["title"]] = {
            "source": item["source"],
            "author": item["author"],
            "url": item["url"],
            "license": item["license"],
            "lang": item.get("lang", "ja"),
            "source_key": item.get("source_key", ""),
            "scope": item.get("scope", ""),
            "published_ts": item.get("published_ts", 0),
            "published_at": item.get("published_at", ""),
        }
    return meta


def main() -> int:
    ensure_dirs()

    write_fetch_status(
        {
            "status": "running",
            "source_count": len(SOURCES),
            "allow_stale_cache": NEWS_ALLOW_STALE_CACHE == "1",
        }
    )

    all_source_items = {source["key"]: fetch_source_items(source) for source in SOURCES}
    fetched_any = any(all_source_items.values())
    source_item_counts = {key: len(items) for key, items in all_source_items.items()}
    fetched_source_count = sum(1 for items in all_source_items.values() if items)
    fetched_item_count = sum(len(items) for items in all_source_items.values())

    if not fetched_any:
        restored_stale_cache = restore_stale_cache()
        if not restored_stale_cache:
            clear_outputs()
        write_fetch_status(
            {
                "status": "stale_cache_restored" if restored_stale_cache else "fetch_failed",
                "source_count": len(SOURCES),
                "fetched_source_count": fetched_source_count,
                "fetched_item_count": fetched_item_count,
                "source_item_counts": source_item_counts,
                "allow_stale_cache": NEWS_ALLOW_STALE_CACHE == "1",
            }
        )
        return 0

    candidates, filter_stats = dedupe_candidates(all_source_items)
    candidate_source_count = sum(1 for items in candidates.values() if items)
    candidate_item_count = sum(len(items) for items in candidates.values())
    selected = pick_articles(candidates)
    selected_source_counts: dict[str, int] = {}
    for item in selected:
        source_key = item.get("source_key", "")
        if not source_key:
            continue
        selected_source_counts[source_key] = selected_source_counts.get(source_key, 0) + 1
    if not selected:
        clear_outputs()
        write_fetch_status(
            {
                "status": "all_seen_or_filtered",
                "source_count": len(SOURCES),
                "fetched_source_count": fetched_source_count,
                "fetched_item_count": fetched_item_count,
                "candidate_source_count": candidate_source_count,
                "candidate_item_count": candidate_item_count,
                "selected_item_count": 0,
                "source_item_counts": source_item_counts,
                "filter_breakdown": filter_stats.get("overall", {}),
                "filter_breakdown_by_source": filter_stats.get("by_source", {}),
                "filter_samples": filter_stats.get("samples", {}),
                "selected_source_counts": selected_source_counts,
                "allow_stale_cache": NEWS_ALLOW_STALE_CACHE == "1",
            }
        )
        return 0

    news_text = render_news(selected)
    meta = render_meta(selected)

    if not news_text:
        clear_outputs()
        write_fetch_status(
            {
                "status": "render_empty",
                "source_count": len(SOURCES),
                "fetched_source_count": fetched_source_count,
                "fetched_item_count": fetched_item_count,
                "candidate_source_count": candidate_source_count,
                "candidate_item_count": candidate_item_count,
                "selected_item_count": len(selected),
                "source_item_counts": source_item_counts,
                "filter_breakdown": filter_stats.get("overall", {}),
                "filter_breakdown_by_source": filter_stats.get("by_source", {}),
                "filter_samples": filter_stats.get("samples", {}),
                "selected_source_counts": selected_source_counts,
                "allow_stale_cache": NEWS_ALLOW_STALE_CACHE == "1",
            }
        )
        return 0

    write_text(OUTFILE, news_text)
    write_json(META_OUTFILE, meta)
    write_text(LAST_NEWS_CACHE, news_text)
    write_json(LAST_NEWS_META_CACHE, meta)
    write_fetch_status(
        {
            "status": "ok",
            "source_count": len(SOURCES),
            "fetched_source_count": fetched_source_count,
            "fetched_item_count": fetched_item_count,
            "candidate_source_count": candidate_source_count,
            "candidate_item_count": candidate_item_count,
            "selected_item_count": len(selected),
            "source_item_counts": source_item_counts,
            "filter_breakdown": filter_stats.get("overall", {}),
            "filter_breakdown_by_source": filter_stats.get("by_source", {}),
            "filter_samples": filter_stats.get("samples", {}),
            "selected_source_counts": selected_source_counts,
            "allow_stale_cache": NEWS_ALLOW_STALE_CACHE == "1",
        }
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
