"""Bounded deterministic Japanese commentary for reviewed P3b decisions.

One in-flight enqueue, no local backlog/retry, no model or direct playback.
The existing Soren audio worker owns FIFO playback, pauses and sink deduplication.
"""
from __future__ import annotations

import math
import re
import sys
import threading
import time
from typing import Callable

from .nethack_observation import NethackObservation
from .nethack_policy import PolicyDecision
from .trading.soren_output import enqueue_audio_text


_TEXT = {
    "advance_message": "画面の続きを確認するため、メッセージを送ります。",
    "decline_save": "終了を避けるため、セーブ確認を断って冒険を続けます。",
    "decline_burden": "重くなりすぎる荷物を拾わず、移動力を守ります。",
    "prompt_decision": "ゲームの質問が表示されているため、内容を確認してから回答します。",
    "decline_floor_food": "床にある食べ物は今回は食べず、確認済みの携帯食を選びます。",
    "survival_emergency": "体力が危険な水準です。安全な画面では . で1ターン待機します。",
    "status_emergency": "重い状態異常が見えています。安全な画面では . で1ターン進めます。",
    "status_recovery": "重い状態異常に対して祈りによる回復を試みます。",
    "food_emergency": "空腹が危険な水準です。安全な画面では . で1ターン進めます。",
    "seek_food": "空腹が見えます。安全な地形を一歩進み、進めない時は . で1ターン進めます。",
    "hold_low_hp": "体力が半分以下です。安全な画面では . で1ターン待機します。",
    "hold_impaired": "状態異常で移動が不確かです。安全な画面では . で1ターン待機します。",
    "inspect_screen": "自分の位置を確認できないため、入力せず再観測します。",
    "assess_contact": "隣に生き物が見えるため、安全な退避または通常の接触を選びます。",
    "explore_step": "見えている安全な地形を選び、一歩ずつ探索します。",
    "descend_stairs": "下り階段の上にいるので、次の階へ降ります。",
    "unblock_step": "床の物品が唯一の通り道なので、その上へ一歩進みます。",
    "push_boulder": "大岩を押して、塞がれた通路を開きます。",
    "search_hidden": "行き止まりの壁を調べ、隠し扉や隠し通路を探します。",
    "search_step": "壁の近くの未調査の位置へ移動して、隠し扉を探す準備をします。",
    "kick_door": "鍵のかかった扉を蹴り破って、先へ進めるようにします。",
    "kick_step": "鍵のかかった扉の近くへ移動して、蹴り破る準備をします。",
    "exploration_blocked": "安全に進める道が見えないので、. で1ターン進めて様子を見ます。",
}

# #2742: game text messages get a fixed per-kind explanation. The raw message is
# never read aloud (unknown text is not spoken), and this only changes narration.
_MESSAGE_TEXT = {
    "engraving": "床に文字が刻まれています。内容を画面で確認しながら進みます。",
    "rumor": "噂話のメッセージが表示されています。内容を確認しながら進みます。",
    "pager": "メッセージの続きがあるため、画面の内容を確認しながら次へ進みます。",
}
_MESSAGE_KIND_RE = (
    ("engraving", re.compile(r"written (?:here|in the dust)|\bengrav\w*|\bin the dust\b", re.I)),
    ("rumor", re.compile(r"\brumou?rs?\b|\bfortune\b|scrap of paper", re.I)),
)
# Intents whose narration is a neutral explanation; safety emergencies keep their own text.
_MESSAGE_NARRATABLE = {"advance_message", "prompt_decision", "explore_step", "inspect_screen", "exploration_blocked"}


def message_kind(obs: NethackObservation) -> str | None:
    """Fixed kind for a visible game message, or None when unrecognized."""
    for kind, pattern in _MESSAGE_KIND_RE:
        if pattern.search(obs.message):
            return kind
    if obs.prompt == "more":
        return "pager"
    return None


def runtime_table(game, name: str) -> dict:
    raw = game.raw.get("nethack", {})
    if not isinstance(raw, dict):
        raise ValueError("nethack must be a table")
    table = raw.get(name, {})
    if not isinstance(table, dict):
        raise ValueError(f"nethack.{name} must be a table")
    return table


def enabled_flag(raw: dict) -> bool:
    enabled = raw.get("enabled", False)
    if type(enabled) is not bool:
        raise ValueError("enabled must be boolean")
    return enabled


class NethackNarrator:
    def __init__(self, g, game, *, clock: Callable[[], float] = time.monotonic):
        raw = runtime_table(game, "narration")
        self.enabled = enabled_flag(raw)
        self.cooldown_s = raw.get("cooldown_s", 20.0)
        if (
            type(self.cooldown_s) not in (int, float)
            or not math.isfinite(self.cooldown_s)
            or not 5 <= self.cooldown_s <= 300
        ):
            raise ValueError("narration cooldown_s must be between 5 and 300")
        self.speaker = raw.get("speaker", "")
        if not isinstance(self.speaker, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{0,64}", self.speaker):
            raise ValueError("invalid narration speaker")
        self.g = g
        self.clock = clock
        self._last_at = -math.inf
        self._last_key = ""
        self._last_level: int | None = None
        self._busy = threading.Event()
        self.status = "idle" if self.enabled else "disabled"

    def _deliver(self, text: str) -> None:
        try:
            enqueue_audio_text(self.g, text, context="nethack:policy", speaker=self.speaker)
            self.status = "enqueued"
        except Exception:
            self.status = "delivery_failed"
            # No exception text: providers/queues can include private payloads.
            print("[nethack-narration] status=delivery_failed", file=sys.stderr)
        finally:
            self._busy.clear()

    def consider(self, obs: NethackObservation, decision: PolicyDecision) -> None:
        if not self.enabled:
            return
        level = obs.vitals.dungeon_level
        key = decision.intent
        text = _TEXT.get(key)
        # Report visible facts, never infer death from a temporarily absent @.
        if re.search(r"(?:^|\s)You (?:die|have died)\.", obs.message):
            key, text = "death", "死亡の表示を確認したので、今回の冒険の結果を記録から確認します。"
        elif key in _MESSAGE_NARRATABLE and (kind := message_kind(obs)) is not None:
            key, text = f"message:{kind}", _MESSAGE_TEXT[kind]
        elif (
            level is not None and level != self._last_level
            and key in {"explore_step", "advance_message", "inspect_screen"}
        ):
            key = f"level:{level}"
            text = f"現在は地下{level}階で、見えている地形と体力を確認します。"
        elif key == "explore_step" and decision.reason.startswith("visible frontier"):
            text = "未探索部分に近い安全な地形を選び、一歩ずつ探索します。"
        # Deduplicate by semantic intent, not coordinates/HP text changing every
        # observation. Unknown future intents/reasons are never read verbatim.
        now = self.clock()
        if not text or key == self._last_key or now - self._last_at < self.cooldown_s or self._busy.is_set():
            return
        self._last_key = key
        self._last_at = now
        self._last_level = level if level is not None else self._last_level
        self._busy.set()
        self.status = "enqueue_pending"
        try:
            threading.Thread(target=self._deliver, args=(text,), daemon=True, name="nethack-narration").start()
        except Exception:
            self._busy.clear()
            self.status = "delivery_failed"
            print("[nethack-narration] status=delivery_failed", file=sys.stderr)
