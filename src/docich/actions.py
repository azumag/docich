"""Action JSON schema and parsing (architecture.md §3.2)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

DEFAULT_HOLD_MS = 100

VALID_PAD_BUTTONS = {
    "a", "b", "x", "y", "l", "r", "start", "select", "up", "down", "left", "right",
}

VALID_TYPES = {"pad", "key", "text", "special", "mouse", "wait", "tap_seq"}


class ActionError(Exception):
    """Raised when an action JSON/dict payload is invalid."""


@dataclass
class Action:
    type: str
    buttons: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    text: str = ""
    key: str = ""
    x: int = 0
    y: int = 0
    button: int = 1
    ms: int = 0
    hold_ms: int = DEFAULT_HOLD_MS
    until: str = ""          # pad only: "command" holds until a command cursor blinks
    gap_ms: int = 0          # tap_seq only: release time between taps
    count: int = 1           # tap_seq only: number of taps in one adapter call
    background: bool = False # browser tap_seq only: keep injecting while observing


def extract_json(text: str) -> str:
    """Strip markdown fences (```json ... ```) around a JSON payload.

    Finds the first '{' or '[' and the last '}' or ']' and returns the slice
    between them (inclusive).
    """
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        raise ActionError("行動 JSON が見つかりません (テキストに { または [ がありません)")
    start = min(starts)

    ends = [i for i in (text.rfind("}"), text.rfind("]")) if i != -1]
    if not ends:
        raise ActionError("行動 JSON の終端が見つかりません ( } または ] がありません)")
    end = max(ends)

    if end < start:
        raise ActionError("行動 JSON の開始・終端が不整合です")
    return text[start : end + 1]


def _require_int(item: dict, key: str, action_type: str) -> int:
    if key not in item:
        raise ActionError(f"{action_type} アクションには {key} が必要です")
    value = item.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ActionError(f"{action_type} の {key} は整数である必要があります: {value!r}")
    return value


def _parse_one(item) -> Action:
    if not isinstance(item, dict):
        raise ActionError(f"各アクションは object である必要があります: {item!r}")

    action_type = item.get("type")
    if not action_type or not isinstance(action_type, str):
        raise ActionError(f"アクションに type がありません: {item!r}")
    if action_type not in VALID_TYPES:
        raise ActionError(
            f"未知のアクション type です: {action_type!r} (使用可能: {sorted(VALID_TYPES)})"
        )

    if action_type == "pad":
        buttons = item.get("buttons")
        if not isinstance(buttons, list) or not buttons:
            raise ActionError("pad アクションには buttons (空でないリスト) が必要です")
        invalid = [b for b in buttons if b not in VALID_PAD_BUTTONS]
        if invalid:
            raise ActionError(
                f"pad の buttons に不正な値があります: {invalid} "
                f"(使用可能: {sorted(VALID_PAD_BUTTONS)})"
            )
        hold_ms = item.get("hold_ms", DEFAULT_HOLD_MS)
        until = item.get("until", "")
        if until not in ("", "command"):
            raise ActionError(f"pad の until が不正です: {until!r}")
        return Action(type="pad", buttons=list(buttons), hold_ms=hold_ms, until=until)

    if action_type == "tap_seq":
        buttons = item.get("buttons")
        keys = item.get("keys")
        if buttons is not None and keys is not None:
            raise ActionError("tap_seq アクションに buttons と keys を同時指定できません")
        if buttons is not None:
            if not isinstance(buttons, list) or not buttons:
                raise ActionError("tap_seq アクションには buttons (空でないリスト) が必要です")
            invalid = [b for b in buttons if b not in VALID_PAD_BUTTONS]
            if invalid:
                raise ActionError(
                    f"tap_seq の buttons に不正な値があります: {invalid} "
                    f"(使用可能: {sorted(VALID_PAD_BUTTONS)})"
                )
        elif keys is not None:
            if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys):
                raise ActionError("tap_seq アクションの keys は空でない文字列リストである必要があります")
        else:
            raise ActionError("tap_seq アクションには buttons または keys (空でないリスト) が必要です")
        hold_ms = _require_int(item, "hold_ms", "tap_seq") if "hold_ms" in item else DEFAULT_HOLD_MS
        gap_ms = _require_int(item, "gap_ms", "tap_seq") if "gap_ms" in item else 0
        count = _require_int(item, "count", "tap_seq") if "count" in item else 1
        if hold_ms < 0 or gap_ms < 0:
            raise ActionError("tap_seq の hold_ms/gap_ms は0以上である必要があります")
        if not 1 <= count <= 1000:
            raise ActionError("tap_seq の count は1〜1000である必要があります")
        background = item.get("background", False)
        if type(background) is not bool:
            raise ActionError("tap_seq の background は boolean である必要があります")
        if background and buttons:
            raise ActionError("tap_seq の background は browser keys 指定でのみ使用できます")
        return Action(type="tap_seq", buttons=list(buttons or []), keys=list(keys or []),
                      hold_ms=hold_ms, gap_ms=gap_ms, count=count, background=background)

    if action_type == "key":
        keys = item.get("keys")
        if not isinstance(keys, list) or not keys:
            raise ActionError("key アクションには keys (空でないリスト) が必要です")
        hold_ms = item.get("hold_ms", DEFAULT_HOLD_MS)
        return Action(type="key", keys=list(keys), hold_ms=hold_ms)

    if action_type == "text":
        text = item.get("text")
        if not isinstance(text, str) or text == "":
            raise ActionError("text アクションには text (空でない文字列) が必要です")
        return Action(type="text", text=text)

    if action_type == "special":
        key = item.get("key")
        if not isinstance(key, str) or key == "":
            raise ActionError("special アクションには key (空でない文字列) が必要です")
        return Action(type="special", key=key)

    if action_type == "mouse":
        x = _require_int(item, "x", "mouse")
        y = _require_int(item, "y", "mouse")
        button = item.get("button", 1)
        if isinstance(button, bool) or not isinstance(button, int):
            raise ActionError(f"mouse の button は整数である必要があります: {button!r}")
        return Action(type="mouse", x=x, y=y, button=button)

    # wait
    ms = _require_int(item, "ms", "wait")
    return Action(type="wait", ms=ms)


def parse_actions(data) -> list[Action]:
    """Accept a JSON string, dict, list, or {"actions": [...]}."""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8")
    if isinstance(data, str):
        raw = extract_json(data)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ActionError(f"行動 JSON の解析に失敗しました: {exc}") from exc

    if isinstance(data, dict) and "actions" in data:
        data = data["actions"]

    if isinstance(data, dict):
        items = [data]
    elif isinstance(data, list):
        items = data
    else:
        raise ActionError(f"行動データの形式が不正です (object/array が必要): {type(data).__name__}")

    return [_parse_one(item) for item in items]
