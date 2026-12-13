"""Bounded mystery-corner narration for the shared overlay and audio queues.

The corner manager owns *when* this runs; this module only formats facts that
the deterministic case engine already verified and hands them to the reviewed
shared sinks (overlay ``append_event`` with the ``prediction`` category, and
``enqueue_audio_text`` when the catalog row has ``audio_enabled = true``).

When a non-empty ``[mystery_corner] narration_agents`` chain is configured,
the shared LLM dispatch may turn the same verified facts into natural prose.
Any failure, timeout or unsafe output falls back to the fixed text here. The
model never sees the hidden solution (culprit/method/motive) before the
reveal phase, is never allowed to decide game state, and its output is
display-only: the reveal facts it may retell come from the engine, never the
other way around.

Both sinks are best-effort: failures are fixed counters and never fail the
corner or the game switch.
"""
from __future__ import annotations

import os
import re
import time
import tomllib
from pathlib import Path

from .comment_queue import comment_queue_dir
from .overlay_queue import OVERLAY_BODY_LIMIT, OVERLAY_TITLE_LIMIT, append_event
from .trading.soren_output import enqueue_audio_text, resolve_soren_root

TITLE = "AI探偵ミステリー"
INTRO_TITLE = "AI探偵ミステリー コーナー紹介"
MAX_SPEECH = 300
GENERATE_TIMEOUT_S = 20
NARRATION_LABEL = "CORNER:mystery-narration"
CONTEXTS = {
    "intro": "mystery:intro",
    "investigate": "mystery:investigate",
    "interrogate": "mystery:interrogate",
    "deduction": "mystery:deduction",
    "prediction": "mystery:prediction",
    "reveal": "mystery:reveal",
}
VOICE_CONTEXTS = tuple(CONTEXTS.values())
#: The audio worker consumes ``comment_*_<context>.txt`` and renames it to
#: ``.playing`` while it plays; both suffixes count as in-flight.
VOICE_MARKER_SUFFIXES = (".txt", ".playing")

_UNSAFE = re.compile(
    r"(?i)thinking|reasoning|as an ai|assistant|<[^>]+>|```|https?://|\$\{|\bprompt\b")
_KANA_KANJI = re.compile(r"[぀-ヿ㐀-鿿]")
_SENTENCE = re.compile(r"[。！？!?]")

_INTRO_TEXT = (
    "舞台は{theme}、{place}。{time}、{victim}が殺されました。"
    "容疑者は{count}人です。みんなで推理して、最後に犯人を"
    "チャンネルポイント予想で当ててください。"
    "事件の答えは配信のハッシュですでに確定しています。公正な事件です。"
)

_INVESTIGATE_TEXT = "現場調査です。「{room}」を調べました。見つかったのは{clue}。"
_INTERROGATE_TEXT = "{suspect}を尋問しました。{relation}アリバイは「{alibi}」。"
_DEDUCTION_TEXT = "そろそろ推理の時間です。手がかりを整理して、犯人だと思う容疑者を予想で選んでください。"
_DEDUCTION_SUMMARY_TEXT = (
    "推理タイムです。{theme}の事件。{rooms}室の手がかりと、容疑者{count}人ぶんのアリバイがそろいました。"
    "決め手は{pattern}です。{rule}"
)
_DEDUCTION_RULE_TEXTS = {
    "time_shift": (
        "一見アリバイが成立しているように見えても、時刻の記録にズレは"
        "ありませんか。どの時計や記録を信じられるかを確かめてください。"),
    "slip_of_tongue": (
        "現場でしか知り得ない細部に触れた証言はありませんか。"
        "誰が、知っているはずのないことを口にしたか注目してください。"),
    "frame_swap": (
        "現場の持ち物は本当に持ち主を示していますか。持ち主本人のアリバイと、"
        "その持ち物がいつ誰の手に渡ったかを見比べてください。"),
    "two_factor": (
        "仕掛けには二つの条件が必要です。権限や道具と、時間帯の居場所を"
        "別々に整理してみてください。"),
}
_REVEAL_TRICK_BRIDGE = {
    "time_shift": "冒頭の時計の異変は、犯行時刻そのものを偽装する仕掛けでした。",
    "slip_of_tongue": "冒頭の細部は、現場へ入った者だけが知る手がかりでした。",
    "frame_swap": "冒頭の持ち物は、濡れ衣を作るための偽装でした。",
    "two_factor": "冒頭の異変は、実行に二つの条件がいる仕掛けを示していました。",
}
_REVEAL_TEXT = (
    "答えの開示です。犯人は{culprit}。手法は{method}、動機は{motive}でした。"
    "開示した種で誰でも事件を再計算できます。みなさんの推理は当たったでしょうか。"
)
_REVEAL_STORY_LEAD = "事件の全容です。"
_REVEAL_REASONING_LEAD = "決め手はここです。"
_REVEAL_EXCLUSION_TAIL = (
    "残る{n}人は、それぞれ決め手の条件を欠いています。"
    "トリックを崩したうえで条件を重ねると、犯人は一人に絞られます。"
)
_NO_CONTEST_TEXT = "予想は対立投票がなく成立しなかったため、返金処理になりました。"
_RESULT_HIT_TEXT = "視聴者の指名は的中しました。犯人は{culprit}でした。"
_RESULT_MISS_TEXT = "視聴者の指名は外れました。犯人は{culprit}でした。"


def narration_agents(g) -> str:
    """The configured narration chain; empty means deterministic text only."""
    try:
        raw = tomllib.loads(Path(g.config_path).read_text(encoding="utf-8"))
        section = raw.get("mystery_corner", {})
        value = section.get("narration_agents", "") if isinstance(section, dict) else ""
    except (OSError, ValueError, AttributeError, TypeError):
        return ""
    return value.strip() if isinstance(value, str) else ""


# --- Deterministic fallback text --------------------------------------------


def intro_text(case) -> str:
    body = _INTRO_TEXT.format(
        theme=case.theme_label, place=case.place, victim=case.victim,
        time=case.time_label, count=len(case.suspects))
    for line in case.intro:
        body += line + "。"
    return _fit(body)


def investigate_text(room_name: str, clue_text: str | None) -> str:
    clue = clue_text if clue_text else "何も見つかりませんでした"
    return _INVESTIGATE_TEXT.format(room=room_name, clue=clue)[:MAX_SPEECH]


def interrogate_text(suspect_name: str, alibi: str, *,
                     relation: str = "", sighting: str | None = None) -> str:
    rel = f"{relation}とのことです。" if relation else ""
    body = _INTERROGATE_TEXT.format(suspect=suspect_name, relation=rel,
                                    alibi=alibi)
    if sighting:
        body += f"追加証言では、「{sighting}」とのことです。"
    return _fit(body)


def deduction_text() -> str:
    return _DEDUCTION_TEXT[:MAX_SPEECH]


def deduction_rule_text(case) -> str:
    """The archetype-specific reading of the completed public dossier."""
    return _DEDUCTION_RULE_TEXTS.get(
        case.pattern,
        "手がかりとアリバイを重ね、唯一残る容疑者を探してください。")


def deduction_summary_text(case) -> str:
    """The organised review: what is now on the board and how to read it."""
    from .mystery_case import PATTERN_LABELS

    return _fit(_DEDUCTION_SUMMARY_TEXT.format(
        theme=case.theme_label, rooms=len(case.rooms),
        count=len(case.suspects),
        pattern=PATTERN_LABELS.get(case.pattern, case.pattern),
        rule=deduction_rule_text(case)))


def reveal_text(culprit_name: str, method: str, motive: str) -> str:
    return _REVEAL_TEXT.format(culprit=culprit_name, method=method, motive=motive)[:MAX_SPEECH]


def reveal_story_text(case) -> str:
    """Reveal part 2: the timeline and how the method was executed.

    #6073: the spoken story must keep its ending — the method's execution
    and the victim's discovery with the scene evidence. The full timeline
    overflows ``MAX_SPEECH`` for most seeds, so ``_fit`` used to cut the
    final sentence in ~60% of cases. Instead of raising the utterance cap
    (which would also loosen ``sanitize``'s bound and lengthen the part),
    the text is assembled from candidate line sets, richest first: the
    whole timeline, then without the two prologue recaps (already narrated
    in the intro), then without the summon/alibi-move connective lines.
    The deduction beat and the discovery ending are kept whenever they
    fit; the board overlay still shows the complete timeline.
    """
    from .mystery_case import timeline

    lines = timeline(case)
    head = (f"{case.theme_label}の事件です。冒頭の「{case.intro[2]}」は"
            f"{case.method}への手がかりでした。証拠は{case.method_evidence}です。"
            + _REVEAL_STORY_LEAD)
    # timeline() always ends: …, deduction beat, alibi move, discovery —
    # and always opens with the two prologue recaps intro[1]/intro[2].
    murder = next(line for line in lines if case.method_how in line)
    deduction = lines[-3]
    alibi_move = lines[-2]
    discovery = lines[-1]
    candidates = (
        # ``head`` already quotes the opening anomaly as the trick link, so
        # keep the spark recap but do not repeat that anomaly verbatim.
        "".join((lines[0], *lines[2:])),
        "".join(lines[2:]),
        "".join((murder, deduction, alibi_move, discovery)),
        "".join((murder, deduction, discovery)),
        "".join((murder, discovery)),
    )
    for tail in candidates:
        body = head + tail
        if len(body) <= MAX_SPEECH:
            return body
    return _fit(head + discovery)


def reveal_motive_text(case) -> str:
    """Reveal part 3: why the culprit did it, and what proves the link."""
    body = (f"動機は{case.motive}。{case.motive_reason}ためです。"
            f"その証拠は{case.motive_room}で見つかった"
            f"「{case.motive_evidence}」でした。")
    return _fit(body)


def reveal_reasoning_text(case) -> str:
    """Reveal part 4: the decisive contradiction and why the rest are cleared."""
    from .mystery_case import contradiction_text

    bridge = _REVEAL_TRICK_BRIDGE.get(case.pattern, "")
    body = (_REVEAL_REASONING_LEAD + bridge + contradiction_text(case)
            + _REVEAL_EXCLUSION_TAIL.format(n=len(case.suspects) - 1))
    if any(suspect.sub_motive for suspect in case.suspects):
        body += ("被害者と確執めいた利害を持つ容疑者もいましたが、"
                 "利害の有無だけでは犯人は決まりませんでした。")
    return _fit(body)


def _fit(text: str) -> str:
    """Bound one utterance, cutting at a sentence end when possible."""
    if len(text) <= MAX_SPEECH:
        return text
    head = text[:MAX_SPEECH]
    cut = max(head.rfind("。"), head.rfind("！"), head.rfind("？"))
    if cut > MAX_SPEECH // 2:
        return head[:cut + 1]
    return head


def prediction_result_text(*, resolved: bool, hit: bool | None, culprit_name: str) -> str:
    if not resolved:
        return _NO_CONTEST_TEXT[:MAX_SPEECH]
    if hit:
        return _RESULT_HIT_TEXT.format(culprit=culprit_name)[:MAX_SPEECH]
    return _RESULT_MISS_TEXT.format(culprit=culprit_name)[:MAX_SPEECH]


# --- Optional LLM prose over the same verified facts ------------------------

_MODEL_RULES = (
    "条件: 与えられた事実だけを使う / 犯人・手法・動機を推測して新しく書かない / "
    "事実にない手がかり・人物・出来事を発明しない / 絵文字・記号・箇条書き・括弧書き・URLを使わない / "
    "話し言葉の日本語で2〜3文、200字以内 / 最後は視聴者へのひとことで締める。\n"
    "出力は読み上げる本文だけにしてください。前置きや説明は書かないでください。"
)


def sanitize(text) -> str | None:
    """One spoken paragraph, or ``None`` when the model output is unusable."""
    if not isinstance(text, str):
        return None
    value = " ".join(text.replace("　", " ").split()).strip("「」『』\"' ")
    if not 40 <= len(value) <= MAX_SPEECH or _UNSAFE.search(value):
        return None
    if len(_KANA_KANJI.findall(value)) < len(value) * 0.5:
        return None
    if not _SENTENCE.search(value):
        return None
    return value


def generate_text(g, agents: str, facts_text: str, fallback: str) -> tuple[str, str]:
    """Return ``(spoken, kind)`` where kind is ``ai`` or ``fallback``.

    The prompt carries only engine-verified facts; the model's output can
    never change them.
    """
    if not agents:
        return fallback, "fallback"
    prompt = (
        "あなたは推理配信の司会（AI探偵）です。事件の確定した事実は次のとおりです。\n"
        + facts_text + "\nこの場面を、視聴者へ話しかけるように生き生きと読み上げてください。\n"
        + _MODEL_RULES
    )
    try:
        from .ai_generate import run_prompt

        env = {**os.environ, "DOCICH_ALLOW_REAL_AI": "1"}
        result = run_prompt(
            g, label=NARRATION_LABEL, agents=agents, prompt_text=prompt,
            timeout=GENERATE_TIMEOUT_S, timeout_sec=float(GENERATE_TIMEOUT_S + 10), env=env,
        )
    except Exception:
        return fallback, "fallback"
    if not getattr(result, "ok", False):
        return fallback, "fallback"
    spoken = sanitize(result.output)
    if spoken is None:
        return fallback, "fallback"
    return spoken, "ai"


# --- Shared sinks -----------------------------------------------------------


def _counts(total, *, skipped=0):
    return {"sent": 0, "failed": 0, "skipped": min(total, max(0, skipped))}


def publish(g, *, kind: str, title: str, overlay_body: str, speech_text: str,
            request_id: str, audio_enabled: bool, speaker: str = "",
            overlay=append_event, speech=enqueue_audio_text, now=time.time) -> dict:
    """One overlay event + one optional utterance. Never raises.

    Returns bounded per-sink counters like ``yoso_narration.announce`` so the
    corner state can project how the item reached the shared queues.
    """
    result = {"overlay": _counts(1),
              "speech": _counts(1, skipped=0 if audio_enabled else 1)}
    event = {
        "ts": int(now()),
        "category": "prediction",
        "level": "info",
        "title": title[:OVERLAY_TITLE_LIMIT],
        "body": overlay_body[:OVERLAY_BODY_LIMIT],
    }
    if isinstance(request_id, str) and request_id:
        event["source_id"] = f"mystery:{kind}:{request_id}"
    try:
        overlay(resolve_soren_root(g), event)
        result["overlay"]["sent"] += 1
    except Exception:
        # Never surface sink errors: they can contain private queue payloads.
        result["overlay"]["failed"] += 1
    if audio_enabled:
        try:
            speech(g, speech_text, context=CONTEXTS[kind], speaker=speaker)
            result["speech"]["sent"] += 1
        except Exception:
            result["speech"]["failed"] += 1
    return result


def voice_queue_dir(g) -> Path:
    """Directory of the shared comment queue this corner speaks through."""
    return comment_queue_dir(resolve_soren_root(g))


def voice_items_in_flight(g) -> int:
    """Count this corner's speech items still queued or being played.

    Same contract as ``yoso_narration.voice_items_in_flight``: only this
    corner's own ``mystery:*`` contexts are counted, so a viewer comment or
    another corner's audio never extends the drain wait. Zero means nothing
    is left to read — playback finished, the worker removed the marker, or
    the sink dropped a duplicate before writing a file.
    """
    queue = voice_queue_dir(g)
    count = 0
    for context in VOICE_CONTEXTS:
        for suffix in VOICE_MARKER_SUFFIXES:
            try:
                count += sum(1 for _ in queue.glob(f"*_{context}{suffix}"))
            except OSError:
                continue
    return count
