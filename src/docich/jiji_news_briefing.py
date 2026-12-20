"""時事ニュース速報アーカイブからスライド解説ペイロードを作る。

入力は soviet_now が保存する ``jiji_breaking_archive.jsonl``。このモジュールは
公開済み速報の選択・既解説台帳・決定論的フォールバックだけを所有し、ローテーション
や runtime 起動は持たない。入力が無いときは fail-closed の辞書を返し、LLM や追加
Web 裏取りが使えないときも速報本文だけから bounded なスライドを組み立てる。
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Callable, Mapping, Sequence
from urllib.parse import urlsplit

from .game_switch import atomic_write_json

ARCHIVE_RELATIVE_PATH = Path("tmp/history/jiji_breaking_archive.jsonl")
COVERED_FILENAME = "jiji_news_covered.json"
SCHEMA = "jiji-news-briefing/v1"
CORNER_ID = "jiji-news"
TITLE = "時事ニュースコーナー"
MAX_ARCHIVE_BYTES = 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_COVERED_IDS = 500
DEFAULT_WINDOW_SECONDS = 24 * 60 * 60
MAX_DIGEST_ITEMS = 5
MAX_DEEP_TOPICS = 2
MAX_SLIDE_BULLETS = 4
MAX_URLS_PER_SLIDE = 3
MAX_SLIDES = 7
# LLM budget (measured 2026-12-17 on production: one Direct stage takes ~57-91 s
# for this 5-7 slide JSON). Each stage may use the generation ceiling and the
# chain gets an explicit shared budget so a stage that fails validation can
# still fall back to the next one. The program adapter's preflight cap must
# cover this plus the web research (see adapters/jiji_news_program.py).
LLM_STAGE_TIMEOUT_S = 120
LLM_TOTAL_TIMEOUT_S = 300.0

_BREAKING_MODES = {"headline", "self_search"}
_IMPACT_TERMS = (
    "政府", "首相", "国会", "省庁", "制度", "政策", "外交", "国際", "制裁", "安保",
    "経済", "金利", "為替", "エネルギー", "選挙", "災害", "気候", "感染", "停電",
    "世界", "影響", "発表", "合意", "紛争",
)


class JijiNewsBriefingError(ValueError):
    """Fixed, non-sensitive validation failure for this module."""


def _iso_now(clock: Callable[[], float] | None = None) -> str:
    value = (clock or time.time)()
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_ts(value: object) -> float | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def _bounded_text(value: object, limit: int, *, required: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    if len(value) > limit or any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        return None
    text = value.strip()
    if required and not text:
        return None
    return text


def _urls(value: object) -> list[str] | None:
    if not isinstance(value, list) or len(value) > 5:
        return None
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or len(item) > 500:
            return None
        try:
            parsed = urlsplit(item)
        except ValueError:
            return None
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        if item not in result:
            result.append(item)
    return result


def parse_archive_line(line: str) -> dict | None:
    """One validated archive record, or ``None`` for a broken/malformed line."""
    if not isinstance(line, str) or not line.strip() or len(line.encode("utf-8", errors="ignore")) > MAX_LINE_BYTES:
        return None
    try:
        raw = json.loads(line)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    record_id = _bounded_text(raw.get("id"), 64, required=True)
    ts_text = _bounded_text(raw.get("ts"), 64, required=True)
    headline = _bounded_text(raw.get("headline"), 240, required=True)
    summary = _bounded_text(raw.get("summary"), 600)
    excerpt = _bounded_text(raw.get("grounding_excerpt"), 1600)
    urls = _urls(raw.get("urls"))
    source_mode = raw.get("source_mode")
    ts_epoch = _parse_ts(ts_text)
    if (record_id is None or ts_text is None or ts_epoch is None or headline is None
            or summary is None or excerpt is None or urls is None
            or source_mode not in _BREAKING_MODES):
        return None
    return {
        "id": record_id,
        "ts": ts_text,
        "ts_epoch": ts_epoch,
        "headline": headline,
        "summary": summary,
        "grounding_excerpt": excerpt,
        "urls": urls,
        "source_mode": source_mode,
    }


def read_breaking_archive(path: Path, *, now: float | None = None,
                          window_seconds: int = DEFAULT_WINDOW_SECONDS,
                          clock: Callable[[], float] | None = None) -> list[dict]:
    """Read recent valid records; a missing or broken line never aborts the corner."""
    if type(window_seconds) is not int or not 300 <= window_seconds <= 7 * 24 * 3600:
        raise JijiNewsBriefingError("invalid window")
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return []
    if len(raw) > MAX_ARCHIVE_BYTES:
        raw = raw[-MAX_ARCHIVE_BYTES:]
    try:
        lines = raw.decode("utf-8", errors="ignore").splitlines()
    except UnicodeError:
        return []
    current = float(now if type(now) in (int, float) and math.isfinite(now) else (clock or time.time)())
    cutoff = current - window_seconds
    records = []
    seen = set()
    for line in lines:
        record = parse_archive_line(line)
        if record is None or record["id"] in seen or record["ts_epoch"] < cutoff:
            continue
        seen.add(record["id"])
        records.append(record)
    return records



def resolve_window_seconds(window_seconds: int | None = None,
                           env: Mapping[str, str] | None = None) -> int:
    """Resolve the archive age window; ``DOCICH_JIJI_NEWS_WINDOW_SECONDS`` may tune it."""
    if window_seconds is not None and window_seconds != DEFAULT_WINDOW_SECONDS:
        value = window_seconds
    else:
        source = os.environ if env is None else env
        raw = source.get("DOCICH_JIJI_NEWS_WINDOW_SECONDS") if isinstance(source, Mapping) else None
        if raw in (None, ""):
            value = DEFAULT_WINDOW_SECONDS if window_seconds is None else window_seconds
        else:
            try:
                value = int(str(raw), 10)
            except (TypeError, ValueError):
                raise JijiNewsBriefingError("invalid window") from None
    if type(value) is not int or not 300 <= value <= 7 * 24 * 3600:
        raise JijiNewsBriefingError("invalid window")
    return value

def load_covered_ids(state_dir: Path) -> set[str]:
    try:
        raw = json.loads((Path(state_dir) / COVERED_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return set()
    values = raw.get("covered_ids") if isinstance(raw, dict) else raw
    if not isinstance(values, list):
        return set()
    return {item for item in values if isinstance(item, str) and item and len(item) <= 64}


def save_covered_ids(state_dir: Path, ids: Sequence[str]) -> None:
    clean: list[str] = []
    for item in ids:
        if isinstance(item, str) and item and len(item) <= 64 and item not in clean:
            clean.append(item)
    atomic_write_json(Path(state_dir) / COVERED_FILENAME, {"covered_ids": clean[-MAX_COVERED_IDS:]})


def select_uncovered(records: Sequence[dict], covered_ids: set[str]) -> list[dict]:
    return [record for record in records if record.get("id") not in covered_ids]


def _sentences(text: str) -> list[str]:
    parts = []
    for part in re.split(r"(?<=[。！？!?])\s*|\n+", text or ""):
        item = " ".join(part.split()).strip(" 。")
        if item and item not in parts:
            parts.append(item)
    return parts


def _short(text: str, limit: int = 64) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


_MARKDOWN_LINK = re.compile(r"\[([^\[\]]{1,160})\]\((?:https?://)?[^\s)]{1,600}\)")
_URL = re.compile(r"https?://\S+", re.I)
_REFERENCE_TAG = re.compile(
    r"\[(?:\d{1,3}|出典\s*[:：][^\]]{0,160}|source\s*[:：][^\]]{0,160}|references?\s*[:：][^\]]{0,160})\]",
    re.I,
)
_INTERNAL_LABEL = re.compile(
    r"===[A-Z0-9_ -]{2,48}===|(?:^|\s)(?:RADIO|speech_text|title|bullets|highlight|sources)\s*[:：]",
    re.I,
)
_META_OUTPUT = re.compile(
    r"了解しました|以下が(?:\s*JSON|json)|Thinking|thought process|Traceback \(most recent call last\)|"
    r"JSONDecodeError|ModuleNotFoundError|Permission denied|command not found|python3?:\s|bash:\s",
    re.I,
)
_JSON_KEY = re.compile(r"[\"'][A-Za-z_][A-Za-z0-9_]{0,40}[\"']\s*[:：]")
_MEDIA_NAMES = (
    "読売新聞", "朝日新聞", "毎日新聞", "日本経済新聞", "日経新聞", "日経", "産経新聞",
    "東京新聞", "NHK", "日本テレビ", "テレビ朝日", "TBS", "フジテレビ", "テレビ東京", "日テレ", "テレ朝",
    "共同通信", "共同通信社", "時事通信", "時事通信社", "ロイター", "ブルームバーグ", "AP通信",
    "AFP通信", "AFP", "BBC", "CNN", "Yahoo!ニュース", "ヤフーニュース",
)
# 日経平均・日経225は指数名であり報道機関名ではないため、裸の「日経」だけ除外対象を絞る。
_MEDIA_PATTERN = "|".join(
    "日経(?!平均|株価|225|先物)" if name == "日経" else re.escape(name)
    for name in sorted(_MEDIA_NAMES, key=len, reverse=True)
)
_MEDIA_ENTITY = re.compile(_MEDIA_PATTERN, re.I)
_BRACKETED_MEDIA = re.compile(
    rf"[【\[（(][^】\]）)]{{0,100}}(?:{_MEDIA_PATTERN})[^】\]）)]{{0,100}}[】\]）)]",
    re.I,
)
_MEDIA_ATTRIBUTION = re.compile(
    rf"(?:{_MEDIA_PATTERN})(?:の報道)?によると[、,]?\s*|"
    rf"(?:{_MEDIA_PATTERN})(?:の報道)?が(?:[^。！？\n]{{0,32}})?報じ(?:ました|ている|た)[。、,]?",
    re.I,
)
_SUFFIX_REPORT = re.compile(r"と\S{1,32}が報じ(?:ました|ている|た)([。！？]?)", re.I)
_GENERIC_ATTRIBUTION = re.compile(
    r"\S{1,32}によると[、,]?\s*|\S{1,32}が報じ(?:ました|ている|た)[。、,]?"
)
_BARE_DOMAIN = re.compile(
    r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|net|org|jp|co\.jp|ne\.jp|or\.jp|go\.jp)\b",
    re.I,
)


def sanitize_news_text(text: str) -> str:
    """Remove source attribution, publisher names and URL/domain strings.

    The corner presents cross-source synthesis, not a wire-service clipping. This
    filter is intentionally conservative about facts: it removes attribution
    machinery and publisher identifiers, then normalizes the punctuation left
    behind instead of inventing replacement claims.
    """
    if not isinstance(text, str):
        return ""
    text = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else " " for ch in text)
    text = _MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    text = _URL.sub(" ", text)
    text = _BARE_DOMAIN.sub(" ", text)
    text = _BRACKETED_MEDIA.sub(" ", text)
    text = _SUFFIX_REPORT.sub(lambda match: match.group(1), text)
    text = _MEDIA_ATTRIBUTION.sub(" ", text)
    text = _GENERIC_ATTRIBUTION.sub(" ", text)
    text = _MEDIA_ENTITY.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"([。！？!?])\s+", r"\1", text)
    text = re.sub(r"\s+([。、！？!?,.])", r"\1", text)
    text = re.sub(r"([。、]){2,}", r"\1", text)
    text = re.sub(r"と(?=\s*$)", "", text)
    return text.strip(" 　\r\n\t")


def sanitize_speech_text(text: str) -> str:
    """Return the VOICEVOX-facing plain text for one news narration.

    Display rows may carry citations and lightweight markup. Speech must not:
    URLs, Markdown links/emphasis/headings/list markers, internal generation
    labels, control characters and decorative ASCII are removed or normalized
    here. The function never invents facts; callers supply a slide-specific
    Japanese fallback when the cleaned result is empty or abnormal.
    """
    if not isinstance(text, str):
        return ""
    text = sanitize_news_text(text)
    lines = []
    for line in text.splitlines():
        line = line.strip()
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\d{1,2}[.)]\s+", "", line)
        lines.append(line)
    text = " ".join(lines)
    text = re.sub(r"```[A-Za-z0-9_-]*", " ", text)
    text = _MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    text = _URL.sub(" ", text)
    text = _REFERENCE_TAG.sub(" ", text)
    text = _INTERNAL_LABEL.sub(" ", text)
    text = re.sub(r"[*_`~\\{}<>|■◆◇▲△▼▽●○◎★☆]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([。、！？!?,.])", r"\1", text)
    return text.strip(" 　\r\n\t")


def _speech_text_machine_like(text: str) -> bool:
    """Whether the original candidate is visibly agent output rather than prose."""
    return (not isinstance(text, str) or not text.strip()
            or bool(_META_OUTPUT.search(text) or _JSON_KEY.search(text)
                    or "{" in text or "}" in text))


def _speech_text_abnormal(text: str) -> bool:
    """Whether a speech candidate still looks like agent machinery, not prose."""
    if _speech_text_machine_like(text):
        return True
    compact = "".join(text.split())
    if len(compact) < 8:
        return True
    japanese = sum(1 for ch in compact if "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff")
    asciiish = sum(1 for ch in compact if ord(ch) < 128)
    return japanese / len(compact) < 0.25 and asciiish / len(compact) > 0.50


def _fallback_speech_text(title: str, bullets: Sequence[str]) -> str:
    parts = []
    for item in [title, *(bullets or [])[:3]]:
        clean = sanitize_speech_text(item).strip(" 。")
        if clean and clean not in parts:
            parts.append(clean)
    return "。".join(parts[:4]) + "。" if parts else "このスライドの内容を確認します。"


def _safe_slide_speech(speech: object, title: object, bullets: object) -> str:
    fallback = _fallback_speech_text(
        title if isinstance(title, str) else "",
        bullets if isinstance(bullets, list) else [],
    )
    if not isinstance(speech, str):
        return fallback
    if _speech_text_machine_like(speech):
        return fallback
    clean = sanitize_speech_text(speech)
    if not clean or _speech_text_abnormal(clean):
        return fallback
    return clean


def _impact_score(record: dict) -> tuple[int, float]:
    text = f"{record.get('headline', '')} {record.get('summary', '')} {record.get('grounding_excerpt', '')}"
    score = sum(2 for term in _IMPACT_TERMS if term in text)
    score += min(4, len(record.get("urls") or []))
    if record.get("source_mode") == "headline":
        score += 1
    return score, float(record.get("ts_epoch") or 0)


def _sources(record: dict) -> list[str]:
    urls = list(record.get("urls") or [])[:MAX_URLS_PER_SLIDE]
    return urls or ["速報アーカイブ"]


def _bullet_lines(items: list[str]) -> list[str]:
    clean = [_short(item, 70) for item in items if str(item or "").strip()]
    if len(clean) <= MAX_SLIDE_BULLETS:
        return clean
    # digest は最大5件の一覧要求と bullets 3〜4点を両立させるため先頭2件だけを併記する。
    return [clean[0] + "／" + clean[1], *clean[2:MAX_SLIDE_BULLETS + 1]]


def _slide(slide_index: int, kind: str, badge: str, title: str, topic: str,
           bullets: list[str], highlight: str, sources: list[str], speech_text: str) -> dict:
    return {
        "slide_index": slide_index,
        "kind": kind,
        "badge": _short(badge, 24),
        "title": _short(title, 80),
        "topic": _short(topic, 80),
        "bullets": [_short(item, 76) for item in bullets[:MAX_SLIDE_BULLETS]],
        "highlight": _short(highlight, 110),
        "sources": [str(item)[:240] for item in sources[:MAX_URLS_PER_SLIDE]],
        "speech_text": _short(speech_text, 700),
    }


def _deep_bullets(record: dict, phase: str) -> tuple[list[str], str]:
    summary_parts = _sentences(record.get("summary", ""))
    excerpt_parts = _sentences(record.get("grounding_excerpt", ""))
    headline = record.get("headline", "")
    if phase == "facts":
        bullets = [
            summary_parts[0] if summary_parts else headline,
            excerpt_parts[0] if excerpt_parts else "速報時点の公開情報を優先して整理します",
            excerpt_parts[1] if len(excerpt_parts) > 1 else "未確認の憶測は除外し、確認できた事実に限定します",
        ]
        return bullets, _short(summary_parts[0] if summary_parts else headline, 100)
    if phase == "background":
        bullets = [
            excerpt_parts[1] if len(excerpt_parts) > 1 else (excerpt_parts[0] if excerpt_parts else headline),
            "政策・制度や広域の影響が確認できる部分を速報と分けて見ます",
            "速報値は暫定情報として扱い、確定情報との差を注視します",
        ]
        return bullets, "影響範囲と制度上の位置づけが焦点です"
    bullets = [
        "関係機関や当事者の次の発表",
        "数値・対象範囲・実施時期の更新",
        "速報段階で未確認だった論点の確定状況",
    ]
    return bullets, "次の公式発表と確定値が注目点です"


def build_fallback_slides(records: Sequence[dict]) -> list[dict]:
    """Build the deterministic 5–7 slide deck from archive facts only."""
    valid = [record for record in records if isinstance(record, dict) and record.get("headline")]
    if not valid:
        raise JijiNewsBriefingError("no briefing records")
    newest = sorted(valid, key=lambda item: (float(item.get("ts_epoch") or 0), str(item.get("id") or "")), reverse=True)
    digest_records = newest[:MAX_DIGEST_ITEMS]
    digest_items = []
    for record in digest_records:
        one_line = record.get("summary") or record.get("grounding_excerpt") or record.get("headline")
        digest_items.append(f"{record['headline']} — {_short(_sentences(one_line)[0] if _sentences(one_line) else one_line, 44)}")
    digest_bullets = _bullet_lines(digest_items)
    while len(digest_bullets) < 3:
        digest_bullets.append("直近24時間の未解説速報を対象にしています")
    digest_sources = []
    for record in digest_records:
        for source in _sources(record):
            if source not in digest_sources:
                digest_sources.append(source)
    slides = [
        _slide(
            0, "digest", "速報まとめ", "時事ニュースまとめ", "直近の速報",
            digest_bullets,
            f"未解説の速報 {len(valid)}件から最大5件を整理します",
            digest_sources,
            "時事ニュースまとめです。直近の速報から重要な項目を整理し、続いて影響の大きいトピックを深掘りします。"
            + "。".join(item.split(" — ", 1)[0] for item in digest_items[:3]) + "。",
        )
    ]

    topics = sorted(digest_records, key=_impact_score, reverse=True)[:MAX_DEEP_TOPICS]
    if not topics:
        topics = digest_records[:1]
    for topic_index, record in enumerate(topics):
        phases = ["facts", "background", "outlook"] if topic_index == 0 else ["facts", "background"]
        labels = {"facts": "事実の整理", "background": "背景・構造", "outlook": "今後の注目点"}
        for phase in phases:
            bullets, highlight = _deep_bullets(record, phase)
            while len(bullets) < 3:
                bullets.append("公開速報の確認できた範囲で整理します")
            title = f"{labels[phase]}：{_short(record['headline'], 34)}"
            speech = (
                f"{record['headline']}について、{labels[phase]}です。"
                + "。".join(bullets[:3]) + "。"
            )
            slides.append(_slide(
                len(slides), "deep_dive", labels[phase], title, record["headline"],
                bullets, highlight, _sources(record), speech,
            ))
            if len(slides) >= MAX_SLIDES - 1:
                break
        if len(slides) >= MAX_SLIDES - 1:
            break

    topic_names = "と".join(_short(record["headline"], 28) for record in topics[:2])
    closing_bullets = [
        f"今回は{topic_names}を中心に確認しました",
        "次は公式発表・確定値・関係各方の反応を追います",
        "速報と確定情報の差分を次回の整理に反映します",
    ]
    slides.append(_slide(
        len(slides), "closing", "まとめ", "全体のまとめ", "次の注目点",
        closing_bullets, "続報では事実関係の更新を優先して確認します", digest_sources[:MAX_URLS_PER_SLIDE],
        "全体のまとめです。" + "。".join(closing_bullets) + "。以上、時事ニュースコーナーでした。",
    ))
    for index, slide in enumerate(slides):
        slide["slide_index"] = index
    return validate_slides(slides)



def _valid_slide_source(item: object) -> bool:
    if not isinstance(item, str) or len(item) > 240 or not item.strip():
        return False
    if item == "速報アーカイブ":
        return True
    try:
        parsed = urlsplit(item)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

def validate_slides(slides: object) -> list[dict]:
    if not isinstance(slides, list) or not 5 <= len(slides) <= MAX_SLIDES:
        raise JijiNewsBriefingError("invalid slide count")
    result = []
    kinds = []
    for index, raw in enumerate(slides):
        if not isinstance(raw, dict):
            raise JijiNewsBriefingError("invalid slide")
        kind = raw.get("kind")
        if kind not in {"digest", "deep_dive", "closing"}:
            raise JijiNewsBriefingError("invalid slide kind")
        bullets = raw.get("bullets")
        sources = raw.get("sources")
        speech = raw.get("speech_text")
        if (type(raw.get("slide_index")) is not int or raw["slide_index"] != index
                or not isinstance(raw.get("badge"), str) or not raw["badge"]
                or not isinstance(raw.get("title"), str) or not raw["title"]
                or not isinstance(raw.get("topic"), str)
                or not isinstance(bullets, list) or not 3 <= len(bullets) <= MAX_SLIDE_BULLETS
                or any(not isinstance(item, str) or not item or len(item) > 90 for item in bullets)
                or not isinstance(raw.get("highlight"), str) or not raw["highlight"]
                or not isinstance(sources, list) or len(sources) > MAX_URLS_PER_SLIDE
                or any(not _valid_slide_source(item) for item in sources)
                or not isinstance(speech, str) or not speech or len(speech) > 800):
            raise JijiNewsBriefingError("invalid slide fields")
        badge = sanitize_news_text(raw["badge"]) or "解説"
        title = sanitize_news_text(raw["title"]) or "時事ニュース"
        topic = sanitize_news_text(raw["topic"])
        clean_bullets = []
        for item in bullets:
            clean = sanitize_news_text(item)
            if clean:
                clean_bullets.append(clean)
        while len(clean_bullets) < 3:
            clean_bullets.append("公開情報の確認できた範囲で整理します")
        highlight = sanitize_news_text(raw["highlight"]) or "公開情報の確認できた範囲で整理します"
        speech = _safe_slide_speech(speech, title, clean_bullets)
        if (not speech or len(speech) > 800 or len(clean_bullets) > MAX_SLIDE_BULLETS
                or any(len(item) > 90 for item in clean_bullets)):
            raise JijiNewsBriefingError("invalid slide speech")
        kinds.append(kind)
        result.append(dict(
            raw,
            badge=badge,
            title=title,
            topic=topic,
            bullets=list(clean_bullets),
            highlight=highlight,
            sources=list(sources),
            speech_text=speech,
        ))
    if kinds[0] != "digest" or kinds[-1] != "closing" or "deep_dive" not in kinds:
        raise JijiNewsBriefingError("invalid slide structure")
    return result


def validate_briefing_payload(payload: object) -> dict:
    if (not isinstance(payload, dict) or payload.get("schema") != SCHEMA
            or payload.get("corner") != CORNER_ID or payload.get("ok") is not True
            or _parse_ts(payload.get("generated_at")) is None):
        raise JijiNewsBriefingError("invalid payload")
    slides = validate_slides(payload.get("slides"))
    archive_ids = payload.get("archive_ids", [])
    active_index = payload.get("active_slide_index", 0)
    if (not isinstance(archive_ids, list) or len(archive_ids) > MAX_COVERED_IDS
            or any(not isinstance(item, str) or not item or len(item) > 64 for item in archive_ids)
            or type(active_index) is not int or isinstance(active_index, bool)
            or not 0 <= active_index < len(slides)):
        raise JijiNewsBriefingError("invalid payload fields")
    result = dict(payload)
    result["slides"] = slides
    result["slide_count"] = len(slides)
    result["active_slide_index"] = active_index
    return result


def build_llm_prompt(records: Sequence[dict], *, material: Mapping | None = None) -> str:
    facts = []
    for record in records[:MAX_DIGEST_ITEMS]:
        facts.append({
            "id": record.get("id"), "ts": record.get("ts"), "headline": record.get("headline"),
            "summary": record.get("summary", ""), "grounding_excerpt": record.get("grounding_excerpt", "")[:500],
            "urls": record.get("urls", [])[:3], "source_mode": record.get("source_mode"),
        })
    material_text = ""
    if isinstance(material, Mapping) and material.get("topics"):
        material_text = (
            "\n複数ソース統合リサーチJSON: "
            + json.dumps({
                "topics": material.get("topics"),
                "source_count": material.get("source_count", 0),
                "domain_count": material.get("domain_count", 0),
            }, ensure_ascii=False, separators=(",", ":"))
        )
    return (
        "あなたは報道番組の編集者です。以下の速報JSONと複数ソース統合リサーチを突き合わせ、"
        "時事ニュースコーナーの5〜7枚のスライドをJSONで作ってください。憶測や出典にない固有名詞・数値を足さないこと。\n"
        "単一記事の要約や言い換えは禁止し、複数ソースから確認できる事実関係、背景・構造"
        "（なぜ今問題になっているか）、複数の立場・論点、今後の注目点を統合して自分の言葉で解説すること。\n"
        "特定の報道機関名・新聞社名・テレビ局名・通信社名・ニュースサイト名・URL・ドメイン"
        "（例: 読売新聞、朝日新聞、毎日新聞、日本経済新聞、日経、産経新聞、NHK、共同通信、時事通信、"
        "Yahoo!ニュース等）や、『〜の報道によると』『〜が報じた』などの出典帰属表現は、"
        "title / bullets / highlight / speech_text のいずれにも一切書かないこと。\n"
        "必須形式: {\"slides\":[{\"slide_index\":0,\"kind\":\"digest\",\"badge\":\"...\",\"title\":\"...\",\"topic\":\"...\",\"bullets\":[\"...\"],\"highlight\":\"...\",\"sources\":[\"...\"],\"speech_text\":\"...\"}]}\n"
        "slidesは必ず5〜7枚（4枚以下は不可）。"
        "先頭はdigest、最後はclosing、中間は1〜2トピックのdeep_dive。bulletsは各3〜4点の短文。"
        "speech_textはそのスライドを自然に読み上げる日本語。sourcesは入力URLだけを使う。\n"
        "速報JSON: " + json.dumps(facts, ensure_ascii=False, separators=(",", ":")) + material_text
    )


def _extract_json_object(text: str) -> dict | None:
    """Parse only a whole-response JSON object, never surrounding agent prose.

    Agent runners sometimes prepend «了解しました» / Thinking logs or append
    errors after a fenced block. Slicing from the first ``{`` would adopt that
    contaminated response, so the strict contract here is either exactly one
    JSON object or exactly one fenced JSON block with no text around it.
    """
    if not isinstance(text, str) or not text:
        return None
    text = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.S | re.I)
    if fenced:
        text = fenced.group(1).strip()
    elif not (text.startswith("{") and text.endswith("}")):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def llm_output_valid(text: str) -> bool:
    """Dispatch validator: a reply is usable only as a whole valid slide JSON."""
    raw = _extract_json_object(text)
    if raw is None:
        return False
    try:
        validate_slides(raw.get("slides"))
    except Exception:
        return False
    return True


def web_material_collector(queries: Sequence[str], *, env: Mapping[str, str],
                           timeout_sec: float = 12.0):
    """Adapter hook for the existing verified public-web material path.

    Corner wiring can pass this callable as ``material_collector``. Keeping it
    explicit prevents a unit generation path from unexpectedly performing
    network retrieval while still making the production hook one argument away.
    """
    from .web_material import collect_verified_web_material

    return collect_verified_web_material(queries, env=env, timeout_sec=timeout_sec, domain_diverse=True)


def research_queries_for(record: Mapping) -> list[str]:
    """Bounded fact/background/outlook query set for one deep-dive topic."""
    headline = _short(str(record.get("headline") or ""), 56).strip()
    if not headline:
        return []
    return [
        f"{headline} 事実 経緯 公式発表 数値",
        f"{headline} 背景 原因 構造 論点 関係者",
        f"{headline} 影響 今後 スケジュール 見通し",
    ]


def _source_host(url: object) -> str:
    if not isinstance(url, str):
        return ""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    labels = [label for label in host.split(".") if label]
    if len(labels) >= 3 and ".".join(labels[-2:]) in {"co.jp", "ne.jp", "or.jp", "go.jp"}:
        return ".".join(labels[-3:])
    if len(labels) >= 2:
        return ".".join(labels[-2:])
    return host


def _research_excerpt(value: object, limit: int = 420) -> str:
    if not isinstance(value, str):
        return ""
    text = sanitize_news_text(value)
    parts = _sentences(text)
    compact = "。".join(parts[:3]) if parts else text
    return _short(compact, limit)


def collect_topic_material(records: Sequence[dict], *, env: Mapping[str, str] | None = None,
                           collector: Callable | None = None):
    """Collect multi-query, domain-diverse verified material for deep dives.

    The returned mapping is prompt-safe: evidence entries carry generic source
    labels and sanitized excerpts, never URLs or publisher names. Counts are
    retained separately so operations can tell multi-source synthesis from a
    single-source or archive-only fallback.
    """
    topics = sorted(records, key=_impact_score, reverse=True)[:MAX_DEEP_TOPICS]
    result = {
        "status": "unavailable",
        "topics": [],
        "queries_used": [],
        "source_count": 0,
        "domain_count": 0,
        "fallback_reason": "collector_disabled" if collector is None else "no_verified_sources",
    }
    if collector is None or not topics:
        if not topics:
            result["fallback_reason"] = "no_deep_dive_topic"
        return result

    active_env = dict(os.environ if env is None else env)
    seen_urls = set()
    all_domains = set()
    collector_errors = 0
    for topic_index, record in enumerate(topics):
        headline = str(record.get("headline") or "")
        queries = research_queries_for(record)
        if not queries:
            continue
        topic_row = {
            "topic_index": topic_index,
            "topic": _short(headline, 80),
            "queries": queries,
            "items": [],
            "source_count": 0,
            "domain_count": 0,
        }
        for query in queries:
            if query not in result["queries_used"]:
                result["queries_used"].append(query)
        try:
            bundle = collector(queries, env=active_env, timeout_sec=12.0)
            wire = bundle.wire() if hasattr(bundle, "wire") else bundle
        except Exception:
            wire = None
            collector_errors += 1
        items = wire.get("items") if isinstance(wire, Mapping) else None
        used = wire.get("queries_used") if isinstance(wire, Mapping) else None
        if isinstance(used, list):
            for query in used:
                if isinstance(query, str) and query not in result["queries_used"]:
                    result["queries_used"].append(query)
        domains = set()
        if isinstance(items, list):
            for item in items:
                if len(topic_row["items"]) >= 5 or not isinstance(item, Mapping):
                    continue
                url = item.get("url")
                host = _source_host(url)
                if isinstance(url, str) and url in seen_urls:
                    continue
                if host and host in domains:
                    continue
                excerpt = _research_excerpt(item.get("excerpt"))
                if not excerpt:
                    continue
                if isinstance(url, str):
                    seen_urls.add(url)
                if host:
                    domains.add(host)
                    all_domains.add(host)
                topic_row["items"].append({
                    "source": f"S{result['source_count'] + 1}",
                    "excerpt": excerpt,
                })
                result["source_count"] += 1
        topic_row["source_count"] = len(topic_row["items"])
        topic_row["domain_count"] = len(domains)
        result["topics"].append(topic_row)

    result["domain_count"] = len(all_domains)
    if result["source_count"]:
        result["status"] = "ok" if result["source_count"] >= 3 else "partial"
        result["fallback_reason"] = None
    elif collector_errors:
        result["fallback_reason"] = "collector_error"
    return result


def generate_briefing(g=None, *, soren_root: Path | None = None, state_dir: Path | None = None,
                      window_seconds: int = DEFAULT_WINDOW_SECONDS,
                      script_agents: str = "", env: Mapping[str, str] | None = None,
                      llm_runner: Callable | None = None,
                      material_collector: Callable | None = None,
                      clock: Callable[[], float] | None = None,
                      mark_covered: bool = True,
                      deadline: float | None = None,
                      cancel=None) -> dict:
    """Generate one validated slide payload, or a fail-closed status dictionary."""
    clock = clock or time.time
    if soren_root is None:
        if g is None:
            raise JijiNewsBriefingError("soren root unavailable")
        from .trading.soren_output import resolve_soren_root
        soren_root = resolve_soren_root(g)
    if state_dir is None:
        if g is None or not getattr(g, "state_dir", None):
            raise JijiNewsBriefingError("state dir unavailable")
        state_dir = Path(g.state_dir)
    window_seconds = resolve_window_seconds(window_seconds, env)
    archive_path = Path(soren_root) / ARCHIVE_RELATIVE_PATH
    now = float(clock())
    records = read_breaking_archive(archive_path, now=now, window_seconds=window_seconds, clock=clock)
    covered = load_covered_ids(state_dir)
    uncovered = select_uncovered(records, covered)
    if not uncovered:
        return {"ok": False, "reason": "no-uncovered-breaking-news", "archive_path": str(archive_path)}

    newest_first = sorted(uncovered, key=lambda item: (float(item.get("ts_epoch") or 0), str(item.get("id") or "")), reverse=True)
    dispatch_env = dict(os.environ if env is None else env)
    llm_allowed = bool(script_agents) and dispatch_env.get("DOCICH_ALLOW_REAL_AI") == "1"
    material = (collect_topic_material(newest_first, env=dispatch_env, collector=material_collector)
                if llm_allowed else None)
    slides = None
    generation_source = "fallback"
    generation_model = ""
    candidate_generation_model = ""
    if script_agents:
        try:
            prompt = build_llm_prompt(newest_first, material=material)
            output = ""
            # When invoked from the game-switch preflight, the coordinator's
            # cancel/deadline bounds the expensive chain: once the switch has
            # been cancelled or timed out, the payload is discarded anyway, so
            # starting (or continuing) paid chain stages would only burn quota.
            aborted = bool(cancel is not None and cancel.is_set())
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                aborted = True
            if llm_allowed and not aborted:
                budget = LLM_TOTAL_TIMEOUT_S if remaining is None else min(LLM_TOTAL_TIMEOUT_S, max(1.0, remaining))
                if llm_runner is not None:
                    output = llm_runner(prompt, script_agents, dispatch_env)
                else:
                    from .ai_generate import run_prompt
                    result = run_prompt(g, label="CORNER:jiji-news-briefing", agents=script_agents,
                                        prompt_text=prompt, timeout=LLM_STAGE_TIMEOUT_S,
                                        timeout_sec=budget, env=dispatch_env,
                                        validator=llm_output_valid,
                                        direct_chain_budget_sec=budget,
                                        cancelled=(lambda: bool(cancel is not None and cancel.is_set()))
                                        if cancel is not None else None)
                    output = result.output if result.returncode == 0 else ""
                    last_agent = getattr(result, "last_agent", "")
                    if result.returncode == 0 and isinstance(last_agent, str):
                        candidate_generation_model = last_agent
            if not isinstance(output, str):
                output = getattr(output, "output", "")
            raw = _extract_json_object(output if isinstance(output, str) else "")
            if raw is not None:
                slides = validate_slides(raw.get("slides"))
                generation_source = "ai"
                generation_model = candidate_generation_model
        except Exception:
            slides = None
    if slides is None:
        slides = build_fallback_slides(newest_first)

    if isinstance(material, Mapping):
        research_summary = {
            "enabled": True,
            "status": material.get("status", "unavailable"),
            "source_count": int(material.get("source_count") or 0),
            "domain_count": int(material.get("domain_count") or 0),
            "query_count": len(material.get("queries_used") or []),
            "fallback_reason": material.get("fallback_reason"),
            "topics": [
                {
                    "topic_index": row.get("topic_index"),
                    "query_count": len(row.get("queries") or []),
                    "source_count": int(row.get("source_count") or 0),
                    "domain_count": int(row.get("domain_count") or 0),
                }
                for row in (material.get("topics") or []) if isinstance(row, Mapping)
            ],
        }
    else:
        research_summary = {
            "enabled": False,
            "status": "disabled",
            "source_count": 0,
            "domain_count": 0,
            "query_count": 0,
            "fallback_reason": "research_disabled",
            "topics": [],
        }

    payload = {
        "ok": True,
        "schema": SCHEMA,
        "corner": CORNER_ID,
        "title": TITLE,
        "generated_at": _iso_now(clock),
        "window_seconds": window_seconds,
        "generation_source": generation_source,
        "research": research_summary,
        "archive_ids": [record["id"] for record in newest_first[:MAX_DIGEST_ITEMS]],
        "slides": slides,
        "slide_count": len(slides),
        "active_slide_index": 0,
    }
    if generation_model:
        payload["generation_model"] = generation_model
    payload = validate_briefing_payload(payload)
    if mark_covered:
        used_ids = [record["id"] for record in newest_first[:MAX_DIGEST_ITEMS]]
        save_covered_ids(state_dir, list(covered) + used_ids)
    return payload
