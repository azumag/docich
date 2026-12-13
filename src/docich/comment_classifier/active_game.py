"""Optional active-game hint for comment classification (#1243 PR-1).

Jev never receives raw game state, screenshots, scores, ranks, personal data,
prompts, history, or arbitrary game-owned strings. When the host knows an
active game session is running, it may attach a fixed-vocabulary hint
(reviewed enum kind + interaction kind) so short deictic game remarks
(``右じゃない?``) are not misread as general chitchat.

Body-only classification wins whenever the text alone suffices, and explicit
non-game topics (weather, politics, songs, stream bugs) are never pulled into
game categories. A missing, stale, or unknown hint degrades to body-only
classification; it is never an error.
"""
from __future__ import annotations

import re

from ..hanjuku_family import ORIGINAL, SPEEDRUN
from ..comment.hanjuku_glossary import classifier_names

ENABLE_ENV = "COMMENT_ACTIVE_GAME_ENABLED"
KIND_ENV = "COMMENT_ACTIVE_GAME_KIND"
INTERACTION_ENV = "COMMENT_ACTIVE_GAME_INTERACTION"

# Reviewed allowlist. Public display names live with the game-owned adapter
# (``docich.comment.sorengame_context.GAME_BLURBS``); only these keys may ever
# reach the classifier. Anything else is treated as stale/unknown.
GAME_KINDS = frozenset({
    "sorengame", "robots", "nethack", ORIGINAL, SPEEDRUN, "tsuitate-view",
})
INTERACTION_KINDS = frozenset({"board", "action", "menu", "unknown"})

# Explicit non-game topics that must never be reinterpreted as gameplay,
# checked before any deictic/direction rule. ``右派/左派`` contain direction
# characters but are politics, not board positions.
_NON_GAME_RE = re.compile(
    r"天気|気温|雨|雪|晴|台風|地震|"
    r"右派|左派|政党|政治|選挙|内閣|総理|大統領|議員|"
    r"歌|うた|カラオケ|"
    r"配信|映像|音|声が|フリーズ|止まっ|固ま|バグ|不具合|OBS|"
    r"ワーカー|worker|分類器|classifier"
)
# Short deictic / direction / placement / operation references. Long texts are
# left to body-only classification so general questions merely containing 右
# are not hijacked.
_DEICTIC_QUESTION_RE = re.compile(r"右|左|上|下|そこ|あそこ|こっち|そっち|あっち|今の|これ|それ")
_PLACEMENT_RE = re.compile(r"置|動か|狙|避け|守|攻め|合体|連鎖|積")
_CORRECTION_RE = re.compile(r"違う|ちがう|ダメ|だめ|間違")
_QUESTION_RE = re.compile(r"[?？]")
# Hanjuku-family vocabulary. It is applied only when the reviewed active-game
# hint names the original corner or its speedrun copy; body-only and Soviet
# classification are byte-identical. Everyday words like 城/ボス/たまご/HP are
# matched only alongside gameplay actions so casual chitchat ("大阪城に行った",
# "たまごかけごはん食べたの") is not hijacked.
_COMMENT_FEEDBACK_RE = re.compile(
    r"コメント|返答|返信|読み上げ|拾|ワーカー|worker|閾値|分類|classifier", re.I)
# Reference-owned monster/card names are prefiltered by the glossary against
# two-character and everyday-word false positives.  The priority of
# _NON_GAME_RE and body-only classification is unchanged.
_HANJUKU_REFERENCE_VOCAB = "|".join(re.escape(name) for name in classifier_names())
_HANJUKU_SPECIFIC_VOCAB_RE = re.compile(
    r"半熟|何話|何年目|将軍|エッグ|召喚|切り札|きりふだ|ふくら|膨ら|シャウト|"
    r"退却|築城|バルーン|バルーンフィンチ|ヒュドラ"
    + ("|" + _HANJUKU_REFERENCE_VOCAB if _HANJUKU_REFERENCE_VOCAB else ""))
_HANJUKU_CONTEXTUAL_VOCAB_RE = re.compile(
    r"(?:(?:たまご|タマゴ).{0,10}(?:使|割|戻|出|持|温存))|"
    r"(?:(?:使|割|戻|出|持|温存).{0,10}(?:たまご|タマゴ))|"
    r"(?:(?:城|ボス).{0,10}(?:攻|守|戦|倒|落|制圧|出撃|進軍|勝|負))|"
    r"(?:(?:攻|守|戦|倒|落|制圧|出撃|進軍|どの).{0,10}(?:城|ボス))|"
    r"(?:(?:HP|エイチピー|兵士).{0,10}(?:増|減|削|回復|残|足|補充|ゼロ|0))",
    re.I)
_HANJUKU_ADVICE_RE = re.compile(
    r"したほうが|した方が|ほうがいい|方がいい|すべき|使おう|使ったほうが|"
    r"戻そう|攻めよう|守ろう|撃ったほうが|選んだほうが")
_HANJUKU_STATUS_RE = re.compile(r"ずっと|残ってる|残っている|選んで|終わらない|ループ|増えてない")
_HANJUKU_STRONG_STATUS_RE = re.compile(r"(?:試合|戦闘).{0,12}終わらない|(?:試合|戦闘|技|選択).{0,8}ループ|ループしてない|HP.{0,8}増えてない", re.I)
_HANJUKU_QUESTION_RE = re.compile(r"[?？]|(?:ですか|ますか|かな|かい)[。！!]*$")

MAX_HINT_TEXT_CHARS = 80


def settings(env) -> tuple[bool, str | None, str]:
    """Read the host-supplied hint; unknown kinds degrade to inactive.

    Returns ``(enabled, kind_or_None, interaction)``. Only an explicit ``1``
    enables the hint; an unlisted kind (stale/unknown game) returns inactive
    instead of raising. An unlisted interaction degrades to ``unknown``.
    """
    flag = env.get(ENABLE_ENV, "0")
    if type(flag) is not str or flag not in {"0", "1"}:
        raise ValueError("invalid_config")
    if flag == "0":
        return False, None, "unknown"
    kind = env.get(KIND_ENV, "")
    if type(kind) is not str or kind not in GAME_KINDS:
        return False, None, "unknown"
    interaction = env.get(INTERACTION_ENV, "unknown")
    if type(interaction) is not str or interaction not in INTERACTION_KINDS:
        interaction = "unknown"
    return True, kind, interaction


def hint(kind: str, interaction: str = "unknown") -> dict | None:
    """Build a validated hint mapping, or None for stale/unknown input."""
    if type(kind) is not str or kind not in GAME_KINDS:
        return None
    if type(interaction) is not str or interaction not in INTERACTION_KINDS:
        interaction = "unknown"
    return {"game_active": True, "active_game_kind": kind,
            "interaction_kind": interaction}


def check_hint(value) -> dict | None:
    """Strictly validate a caller-supplied hint mapping; reject anything else."""
    if not isinstance(value, dict) or set(value) != {
            "game_active", "active_game_kind", "interaction_kind"}:
        raise ValueError("invalid_config")
    if value["game_active"] is not True:
        raise ValueError("invalid_config")
    built = hint(value["active_game_kind"], value["interaction_kind"])
    if built is None:
        raise ValueError("invalid_config")
    return built


def sentence(active_hint: dict) -> str:
    """Fixed-vocabulary Jev instruction fragment for an active hint."""
    return (
        f'An active game session is running (kind: {active_hint["active_game_kind"]}, '
        f'interaction: {active_hint["interaction_kind"]}). Short deictic, direction, '
        'placement, or operation references (there/that/right/left/place) may refer '
        'to the current game even without an explicit game name. Topics that are '
        'explicitly non-game (weather, politics, songs, stream bugs) stay non-game. '
        'Do not invent game facts from an ambiguous referent.'
    )


def suggest_category(
    text: str,
    active_kind: str | None = None,
    *,
    from_comment_advice: bool = False,
) -> str | None:
    """Heuristic game-intent suggestion under an active hint, else None.

    Only called when body-only classification landed on a non-game category
    (``general_question`` / ``chitchat``; for Hanjuku only, generic
    ``comment_advice`` may also be refined to ``strategy_advice`` when no
    comment/reply feedback term is present). It never overrides an explicit
    game, notification, or bug-report category.
    """
    if not isinstance(text, str):
        return None
    if len(text) > MAX_HINT_TEXT_CHARS:
        return None
    if _NON_GAME_RE.search(text):
        return None
    if from_comment_advice:
        if active_kind in (ORIGINAL, SPEEDRUN) and not _COMMENT_FEEDBACK_RE.search(text):
            hanjuku_term = bool(_HANJUKU_SPECIFIC_VOCAB_RE.search(text)
                                or _HANJUKU_CONTEXTUAL_VOCAB_RE.search(text))
            if hanjuku_term and _HANJUKU_ADVICE_RE.search(text):
                return "strategy_advice"
        return None
    if active_kind in (ORIGINAL, SPEEDRUN) and not _COMMENT_FEEDBACK_RE.search(text):
        hanjuku_term = bool(_HANJUKU_SPECIFIC_VOCAB_RE.search(text)
                            or _HANJUKU_CONTEXTUAL_VOCAB_RE.search(text))
        question = bool(_HANJUKU_QUESTION_RE.search(text))
        if hanjuku_term and _HANJUKU_ADVICE_RE.search(text):
            return "strategy_advice"
        if hanjuku_term and question:
            return "game_question"
        if (hanjuku_term and _HANJUKU_STATUS_RE.search(text)) or _HANJUKU_STRONG_STATUS_RE.search(text):
            return "game_status"
    if _PLACEMENT_RE.search(text) and _QUESTION_RE.search(text):
        return "strategy_advice"
    if _QUESTION_RE.search(text) and _DEICTIC_QUESTION_RE.search(text):
        return "game_question"
    if _CORRECTION_RE.search(text) and re.search(r"そこ|それ|これ|あそこ", text):
        return "game_status"
    return None
