#!/usr/bin/env python3
"""Append one sanitized breaking-news record to the jiji JSONL archive."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

MAX_RECORDS = 100
MAX_EXCERPT_CHARS = 1200
# 放送で読み上げた本文。コーナー側（docich の時事ニュースコーナー）がスライドの中身に使う。
MAX_BODY_CHARS = 2400
MAX_URLS = 5
_URL_RE = re.compile(r"https?://[^\s<>\"']+")


def _one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _excerpt(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    return normalized[:MAX_EXCERPT_CHARS]


def _body(value: str) -> str:
    """Spoken narration, newline-normalized and bounded at a sentence boundary."""
    normalized = re.sub(r"[ \t]+", " ", value.replace("\r\n", "\n").replace("\r", "\n")).strip()
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    if len(normalized) <= MAX_BODY_CHARS:
        return normalized
    clipped = normalized[:MAX_BODY_CHARS]
    cut = max(clipped.rfind("。"), clipped.rfind("！"), clipped.rfind("？"))
    return clipped[:cut + 1] if cut >= MAX_BODY_CHARS // 2 else clipped


def _urls(value: str) -> list[str]:
    urls = []
    seen = set()
    for match in _URL_RE.finditer(value):
        url = match.group(0).rstrip(").,;、。]»")
        if url not in seen:
            seen.add(url)
            urls.append(url)
        if len(urls) >= MAX_URLS:
            break
    return urls


def _read_text(path: str | None) -> str:
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def append_record(archive: Path, *, headline: str, summary: str,
                  grounding_context: str, source_mode: str,
                  now: dt.datetime | None = None, body: str = "") -> dict:
    if source_mode not in {"headline", "self_search"}:
        raise ValueError("source_mode must be headline or self_search")
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    now = now.astimezone(dt.timezone.utc)
    ts = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    headline = _one_line(headline)
    summary = _one_line(summary)
    grounding_excerpt = _excerpt(grounding_context)
    record = {
        "id": hashlib.sha256(f"{ts}\n{headline}".encode("utf-8")).hexdigest()[:16],
        "ts": ts,
        "headline": headline,
        "summary": summary,
        "grounding_excerpt": grounding_excerpt,
        "urls": _urls(grounding_context),
        "source_mode": source_mode,
    }
    # 本文が無い放送（生成失敗など）では項目自体を作らず、従来の記録形式を保つ。
    spoken = _body(body)
    if spoken:
        record["body"] = spoken

    archive.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = archive.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        existing = []
    lines = [*existing[-(MAX_RECORDS - 1):], json.dumps(record, ensure_ascii=False, separators=(",", ":"))]
    fd, tmp_name = tempfile.mkstemp(prefix=f".{archive.name}.", dir=str(archive.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
        os.replace(tmp_name, archive)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return record


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", required=True)
    parser.add_argument("--headline", required=True)
    parser.add_argument("--summary-file")
    parser.add_argument("--grounding-file")
    parser.add_argument("--body-file")
    parser.add_argument("--source-mode", required=True, choices=("headline", "self_search"))
    args = parser.parse_args(argv)

    append_record(
        Path(args.archive),
        headline=args.headline,
        summary=_read_text(args.summary_file),
        grounding_context=_read_text(args.grounding_file),
        source_mode=args.source_mode,
        body=_read_text(args.body_file),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
