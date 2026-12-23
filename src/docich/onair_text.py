"""On-air text sanitizer shared by comment replies and radio (#829).

Native port of soviet_now ``broadcast/radio_engine.sh`` ``_sanitize_onair_text``:
drops provider-error / tool-log / URL / Chinese lines, rewrites a few
self-deprecating phrases, removes ``#`` and Chinese sentences. Pinned by
``tests/fixtures/comment_guard_golden.json``.
"""
from __future__ import annotations

import re

_DROP_LINE_PATTERNS = [
    r'^\s*https?://\S*\s*$',
    r'failed to authenticat(?:e|ed)',
    r'api error[: ]',
    r'authentication_error',
    r'invalid bearer token',
    r'request_id',
    r'\binvalid error token\b',
    r'\binvalid token\b',
    r'\bunexpected token\b',
    r'\bsyntaxerror\b',
    r'\breferenceerror\b',
    r'\btypeerror\b',
    r'could not find oldstring',
    r'no changes to apply',
    r'the user rejected permission',
    r'permission to use this specific tool call',
    r'^\s*[✗✕×].*\b(read|glob|grep|ls|edit|write|multiedit)\b.*\bfailed\b.*$',
    r'^\s*[✗✕×]\s*(webfetch|websearch)\s+failed\b.*$',
    r'^\s*[✱→►▸]\s*(read|glob|grep|ls|edit|write|multiedit)\b.*$',
    r'^\s*[✱→►▸]\s*(WebFetch|WebSearch)\b.*$',
    r'^\s*%?\s*(WebFetch|WebSearch)\b.*$',
    r'.*(WebFetch|WebSearch).*$',
    r'^\s*(read|glob|grep|ls|edit|write|multiedit)\b.*$',
    r'^\s*(error|warning)\s*:.*$',
    r'file not found:',
    r'no such file or directory',
    r'permission denied',
    r'invalid arguments',
    r'^\s*\{.*\"type\"\s*:\s*\"error\".*\}\s*$',
    r'現在.*(問題|不具合|障害).*(読み上げ|放送|案内).*(できません|できない)',
    r'現在.*(読み上げ|放送|案内).*(できません|できない)',
    r'検索(が|は)?できません',
    r'調査(が|は)?できません',
    r'情報(が|は)?取得できません',
    r'うまく読み上げできません',
    r'読み上げられません',
    r'^\s*⚙\s*\w',
    r'^\s*\{\s*"query"\s*:',
    r'^\s*\{.*"(notes|lyric|frame_length|f0)\s*".*\}\s*$',
]
_REWRITES = [
    (r'^\s*%?\s*(?:WebFetch|WebSearch)\b\s*', ''),
    (r'[^。\n]*?(?:本文|全文|記事(?:の)?本文)(?:が|を|は)?\s*(?:確認|取得|入手)(?:でき(?:ない|ません|ず|ていな)|不可)[^。\n]*。', ''),
    (r'[（(][^）)]*(?:本文|全文)[^）)]*(?:確認|取得)[^）)]*[）)]', ''),
    (r'誰も(聞いて|見て)い(?:ない|ません)', 'みなさんに届くように'),
    (r'聞き手(?:が|は)?い(?:ない|ません)', '聞き手に届くように'),
    (r'リスナー(?:が|は)?い(?:ない|ません)', 'リスナーに届くように'),
    (r'視聴者(?:が|は)?い(?:ない|ません)', '視聴者に届くように'),
    (r'誰に向けてやってるのか', 'みなさんに向けて'),
    (r'過疎(?:配信|放送)?', 'この配信'),
    (r'無人(?:配信|放送)', '配信'),
    (r'誰もいない', 'みなさんがいる'),
    (r'マージ', '併合'),
    (r'合体', '併合'),
    (r'https?://\S+', ''),
]

# ラジオはゲームをプレイしながら流しているため、ゲームの手を止める前提の
# 言い回し（「ゲームの手を止めて聞いてください」等）は読み上げない。
# 該当する文は文ごと落とし、前後の本文は残す。
_GAME_STOP_SENTENCE = re.compile(
    r'(?:^|(?<=[。！？\n]))[^。！？\n]*'
    r'(?:'
    r'(?:ゲーム|プレイ|操作|対戦)(?:の)?(?:手|進行)を(?:止め|とめ|休め)(?:て|た|る|ます|ました|、)'
    r'|(?:ゲーム|プレイ)(?:を|は)(?:一旦|いったん|少し|ちょっと|今)?(?:止め|とめ|中断し|離れ|一時停止し|停止し|ポーズし)(?:て|た|る|ます|ました)'
    r'|手を(?:止め|とめ|休め)(?:て|た)(?:聞いて|聞い|お聞き|ご覧|ください)'
    r')'
    r'[^。！？\n]*[。！？]?'
)


def strip_game_stop_phrases(text: str) -> str:
    """ゲームを止める前提の文を落とす（ラジオはプレイしながら放送している）。"""
    if not isinstance(text, str) or not text:
        return text
    out = _GAME_STOP_SENTENCE.sub('', text)
    return re.sub(r'[ \t\u3000]+(?=[。！？])', '', out)


def _is_chinese_line(s: str) -> bool:
    """No kana and many CJK ideographs -> Chinese."""
    cjk = len(re.findall(r'[一-鿿]', s))
    kana = len(re.findall(r'[぀-ヿ]', s))
    return (cjk >= 4 and kana == 0) or (cjk >= 8 and kana <= 1)


# LLM出力等に混入するリテラルの \n / \r / \t エスケープ表記を実改行・空白へ戻す。
# 二重エスケープ（\\n 等）も一段ずつ畳み込む。soviet_now radio_engine.sh の
# _clean_comment_talk / _sanitize_onair_text と同一の畳み込み規則。
_LITERAL_ESCAPE_PAIRS = (
    ("\\\\r\\\\n", "\n"), ("\\\\n", "\n"), ("\\\\r", "\n"), ("\\\\t", " "),
    ("\\r\\n", "\n"), ("\\n", "\n"), ("\\r", "\n"), ("\\t", " "),
)


def normalize_literal_escapes(text: str) -> str:
    """リテラルの ``\\n`` / ``\\r`` / ``\\t`` 表記を実改行・空白へ正規化する。

    ``"\\n"``（バックスラッシュ+n の2文字）だけでなく ``"\\\\n"`` のような
    二重エスケープも、変化がなくなるまで一段ずつ畳み込む。
    """
    prev = None
    while prev != text:
        prev = text
        for literal, real in _LITERAL_ESCAPE_PAIRS:
            text = text.replace(literal, real)
    return text


def _remove_chinese_sentences(t: str) -> str:
    parts = re.split(r'(。)', t)
    result = []
    for i in range(0, len(parts) - 1, 2):
        sent = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ''
        if _is_chinese_line(sent):
            continue
        result.append(sent + sep)
    if len(parts) % 2 == 1 and parts[-1].strip():
        if not _is_chinese_line(parts[-1]):
            result.append(parts[-1])
    return ''.join(result)


def sanitize_onair_text(text: str) -> str:
    text = normalize_literal_escapes(text)
    filtered = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line:
            low = line.lower()
            if any(re.search(pat, low, flags=re.IGNORECASE) for pat in _DROP_LINE_PATTERNS):
                continue
            if _is_chinese_line(line):
                continue
        filtered.append(raw_line)
    out = "\n".join(filtered)
    for pat, repl in _REWRITES:
        out = re.sub(pat, repl, out, flags=re.IGNORECASE)
    out = re.sub(r'[#＃]', '', out)
    out = strip_game_stop_phrases(out)
    out = _remove_chinese_sentences(out)
    return re.sub(r'\n{3,}', '\n\n', out).strip()
