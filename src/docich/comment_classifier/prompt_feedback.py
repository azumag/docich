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
# Bare gerunds are accepted only at a sentence boundary; otherwise statements
# such as 「更新しています」 and negations such as 「更新していません」 would
# look like the terse imperative 「更新して」.
_ACTION_END = r"(?=$|[\s。！？!?、,」』]|[^\w]+$)"
_STRONG_ACTION_END = r"(?=$|[\s。！？!?」』]|[^\w、，,]+$)"
_PROMPT_CHANGE_ACTION = (
    r"(?:アップデート|更新|変更|変え|書き換え)"
    rf"(?:(?:しておいてください|しておいて下さい|してください|して下さい|てください|て下さい)[ねよ]?{_ACTION_END}|"
    rf"(?:して|て)ほしい(?:です|な|んだけど|んです)?[ねよ]?{_ACTION_END}|"
    rf"(?:して|て)くれ[ねよ]?{_ACTION_END}|"
    rf"(?:して|て)(?:くれ|もらえ|いただけ|頂け)(?:る|ない|ますか|ませんか){_ACTION_END}|"
    rf"(?:して|て)みて(?:ほしい(?:です|な|んだけど|んです)?)?[ねよ]?{_ACTION_END}|"
    rf"(?:して|て)[ねよ]?{_ACTION_END}|"
    rf"(?:し)?たい(?:です|と思います|な|んだけど|んです)?[ねよ]?{_ACTION_END}|"
    rf"(?:したほうがいい|した方がいい|たほうがいい|た方がいい)(?:です|と思います)?{_ACTION_END}|"
    rf"(?:する|る)ように(?:してください|して下さい|してほしい(?:です|な|んだけど|んです)?|お願いします)[ねよ]?{_ACTION_END}|"
    rf"(?:する|る)ようにして[ねよ]?{_STRONG_ACTION_END}|"
    rf"(?:する|る)ように[ねよ]?{_ACTION_END}|(?:する|る)よう(?=お願い|{_ACTION_END})|"
    rf"(?:すべき|るべき|べき)(?:です|だ)?{_ACTION_END}|"
    rf"(?:を)?お願い(?:します|です)?[ねよ]?{_ACTION_END}|"
    rf"(?:を)?希望(?:します|です)?[ねよ]?{_ACTION_END})"
)
PROMPT_CHANGE_REQUEST = re.compile(
    # A clause break separates the prompt mention from another object's edit
    # request (for example, keeping the prompt unchanged while changing reply
    # wording). Do not let the loose Japanese association span that boundary.
    rf"(?:プロンプト(?:を|は|が|も)?[、，,]?[^\n。、，,]{{0,80}}{_PROMPT_CHANGE_ACTION}|"
    rf"{_PROMPT_CHANGE_ACTION}[^\n。、，,]{{0,80}}プロンプト)",
    re.IGNORECASE,
)
_ACTION_IN_TEXT = re.compile(_PROMPT_CHANGE_ACTION, re.IGNORECASE)
_PROCEDURE_GUIDANCE = re.compile(
    r"(?:手順|方法|やり方|どうすれば|どうやって|どこに|どこへ)[^\n。]{0,40}"
    r"(?:教えて|教えろ|知りたい)",
    re.IGNORECASE,
)
_KEEP_UNCHANGED_TERM = re.compile(
    r"(?:そのまま|このまま|今のまま|変えず|変更せず|更新せず|いじらず|触らず|いじらない|触らない)",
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


_QUESTION = re.compile(r"[?？][?？！!\s]*$")
# Only a question whose requested verb is the prompt edit itself is a request.
# A procedure question can end in 「教えてもらえる？」 while quoting or
# mentioning an imperative; that final auxiliary is not the requested edit.
_REQUEST_QUESTION = re.compile(
    r"(?:アップデート|更新|変更|変え|書き換え)(?:して|て)"
    r"(?:くれ|もらえ|いただけ|頂け)(?:る|ない|ますか|ませんか)[?？]+[？?！!\s]*$"
)
# Remove reported speech/payload quotations, but keep quoted objects such as
# 「コメント返信プロンプト」を更新してください. The latter is the viewer's own
# edit target, not a quotation of what the AI said.
_QUOTED_SPAN = re.compile(r"「[^」\n]*」|『[^』\n]*』|“[^”\n]*”")
_QUOTE_CLOSE = {"「": "」", "『": "』", "“": "”"}
_EXPLICIT_EDIT_REQUEST = re.compile(
    r"(?:アップデート|更新|変更|変え|書き換え)"
    r"(?:(?:しておいてください|しておいて下さい|してください|して下さい|"
    r"てください|て下さい)[ねよ]?|(?:して|て)(?:くれ|[ねよ]))"
    r"[?？！!。、\s]*$"
)


def _keep_instruction_precedes_prompt_action(clause: str) -> bool:
    prompt = clause.find("プロンプト")
    if prompt < 0:
        return False
    tail = clause[prompt:]
    keep = _KEEP_UNCHANGED_TERM.search(tail)
    if keep is None:
        return False
    action = _ACTION_IN_TEXT.search(tail)
    return action is None or keep.start() < action.start()


def _strip_nonobject_quotes(text: str) -> str:
    parts = []
    pos = 0
    for match in _QUOTED_SPAN.finditer(text):
        parts.append(text[pos:match.start()])
        quoted = match.group(0)
        inner = quoted[1:-1]
        following = text[match.end():match.end() + 1]
        is_object = (
            "プロンプト" in inner
            and len(inner) <= 40
            and not any(mark in inner for mark in "。！？!?")
            and not _ACTION_IN_TEXT.search(inner)
            and following
            and following in "をがはのも"
        )
        if is_object:
            parts.append(inner)
        pos = match.end()
    parts.append(text[pos:])
    return "".join(parts)


def _clauses(text: str):
    """Yield sentence-like clauses, keeping punctuation inside JP quotes."""
    start = 0
    quote = None
    i = 0
    while i < len(text):
        char = text[i]
        if quote is not None:
            if char == _QUOTE_CLOSE[quote]:
                quote = None
        elif char in _QUOTE_CLOSE:
            quote = char
        elif char == "\n":
            if start < i:
                yield text[start:i]
            start = i + 1
        elif char in "。！？!?":
            end = i + 1
            while end < len(text) and text[end] in "。！？!?":
                end += 1
            yield text[start:end]
            start = end
            i = end - 1
        i += 1
    if start < len(text):
        yield text[start:]


def is_prompt_change_request(text: str) -> bool:
    # Judge each sentence independently. A direct request followed by a separate
    # question about timing is still a request, while a topic/procedure question
    # that merely mentions the same prompt wording is not.
    # Quoting the AI's words is not itself the viewer's instruction. Payload
    # quotes in a real edit request do not matter here because the request
    # verb and prompt object remain outside the quoted span.
    unquoted = _strip_nonobject_quotes(text)
    for clause in _clauses(unquoted):
        if _PROCEDURE_GUIDANCE.search(clause):
            continue
        if _keep_instruction_precedes_prompt_action(clause):
            continue
        if not PROMPT_CHANGE_REQUEST.search(clause):
            continue
        if (_QUESTION.search(clause)
                and not _REQUEST_QUESTION.search(clause)
                and not _EXPLICIT_EDIT_REQUEST.search(clause)):
            continue
        return True
    return False


def is_prompt_change_only(text: str) -> bool:
    # Quoted stock text is payload only when the sentence explicitly attaches it
    # to the prompt edit. Other quoted failure phrases can be the viewer's
    # first-hand evidence and must stay visible to the malfunction matcher.
    unquoted = _QUOTED_PROMPT_PAYLOAD.sub("", text)
    return bool(
        is_prompt_change_request(text)
        and not any(pattern.search(unquoted) for pattern in STREAM_MALFUNCTION_PATTERNS)
    )
