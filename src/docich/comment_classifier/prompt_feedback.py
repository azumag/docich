"""Shared detection for viewer requests to change reply prompts.

The classifier, restricted diagnostics ingest, and issue filing all need the
same boundary: a pure prompt-editing request is feedback, while concrete
stream malfunction evidence in the same sentence must still be treated as an
incident report.
"""
from __future__ import annotations

import re

# Keep this narrower than repair wording: "プロンプトを直して" can still
# describe a broken comment pipeline rather than a process-feedback request.
_PROMPT_CHANGE_ACTION = (
    r"(?:アップデート|更新|変更|変え|書き換え)"
    r"(?:しておいてください|してください|してほしい|てください|てほしい|して|て|"
    r"たい|したほうがいい|した方がいい|たほうがいい|た方がいい|"
    r"するように|ように|よう|すべき|るべき|べき|をお願い|お願い|を希望します|を希望です|希望します|希望です|"
    r"を希望(?![ぁ-ヶ一-龯])|希望(?![ぁ-ヶ一-龯]))"
)
PROMPT_CHANGE_REQUEST = re.compile(
    rf"(?:プロンプト[^\n。]{{0,80}}{_PROMPT_CHANGE_ACTION}|"
    rf"{_PROMPT_CHANGE_ACTION}[^\n。]{{0,80}}プロンプト)",
    re.IGNORECASE,
)
_QUOTED_PROMPT_PAYLOAD = re.compile(
    r"(?:(?:定型文|文言|返答例|テンプレート)として)?"
    r"(?:「[^」\n]{0,120}」|『[^』\n]{0,120}』)と"
    r"(?=(?:(?:コメント|返信|返答)?プロンプト)|(?:返す|返答する|応答する|答える|言うように))",
    re.IGNORECASE,
)

# Failure phrases, not symptom topic words alone: "音声の口調" is style
# feedback, while "音声が聞こえない" is malfunction evidence.
STREAM_MALFUNCTION_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?:画面|映像|オーバーレイ|overlay)[^。]{0,24}"
        r"(?:消え|固ま|フリーズ|止ま|映ら|出てない|出ない|真っ黒|カク)",
        r"(?:音声|音|声|bgm)[^。]{0,24}"
        r"(?:聞こえない|聞こえなくなる|聞こえん|聞こえにくい|鳴らない|止ま|消え|出てない|出ない)",
        r"(?:返信|返答|コメント|字幕)[^。]{0,24}"
        r"(?:来ない|来ません|こない|出てない|出ない|遅延|止ま|消え|反応しない|拾えてない|拾ってない)",
        r"(?:返信|返答|コメント|字幕)(?:が|は)?(?:ない|無い)(?!とき|時|場合|間|なら)",
        r"無音|真っ黒|フリーズ|カクカク|カクつ",
    )
)


_QUESTION = re.compile(r"[?？]\s*$")
_REQUEST_QUESTION = re.compile(
    r"(?:くれ|くれない|もらえ|もらえない|いただけ|いただけない|頂け|頂けない)"
    r"(?:ますか|ませんか)[?？]\s*$"
)


def is_prompt_change_request(text: str) -> bool:
    if not PROMPT_CHANGE_REQUEST.search(text):
        return False
    # Topic/procedure questions mention the same words as a request, but do not
    # ask the stream to perform the edit. Direct polite questions such as
    # 「更新してくれませんか？」 remain requests.
    if _QUESTION.search(text) and not _REQUEST_QUESTION.search(text):
        return False
    return True


def is_prompt_change_only(text: str) -> bool:
    # Quoted stock text is payload only when the sentence explicitly attaches it
    # to the prompt edit. Other quoted failure phrases can be the viewer's
    # first-hand evidence and must stay visible to the malfunction matcher.
    unquoted = _QUOTED_PROMPT_PAYLOAD.sub("", text)
    return bool(
        is_prompt_change_request(text)
        and not any(pattern.search(unquoted) for pattern in STREAM_MALFUNCTION_PATTERNS)
    )
