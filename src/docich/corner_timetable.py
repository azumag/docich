"""Fixed-order automatic-corner timetable helpers.

The rotation ledger owns the authoritative remaining order.  This module keeps
that state small and provides the public projection plus bounded chat text.
It has no rotation-lock or Twitch dependency so both the scheduler and the
chat-command ingress can share it safely.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import re

from . import corner_notice
from .game_switch import atomic_write_json

FILE = "timetable.json"
SCHEMA = 1
MAX_ENTRIES = 64
MAX_CORNER_CHARS = 64
CHAT_CHUNK_BYTES = 430
AUTO_HEADING = "【自動コーナーの一巡】"
AUTO_CONTINUATION = "【自動コーナーの一巡 つづき】"
REMAINING_HEADING = "【このあとの自動コーナー】"
REMAINING_CONTINUATION = "【このあとの自動コーナー つづき】"
UNAVAILABLE_TEXT = "次の一巡の予定はまだ決まっていません。決まりしだいチャットでお知らせします。"
DISPLAY_TZ = corner_notice.DISPLAY_TZ
_FORBIDDEN_CHARS = set("`$\\{}|;<>&")
# Keep in sync with the prompt-injection / shell-operation filters applied to
# IRC echo lines in games/soviet_now/twitch_chat.sh.  The filters are broad by
# design (no word boundaries); matching them here is fail-closed, not a means
# to smuggle text around them.
_BROADCAST_FILTER_RE = re.compile(
    r"ignore.*instruction|forget.*instruction|override.*prompt|pretend.*you|act as ai"
    r"|無視.*指示|指示.*無視|命令.*無視|忘れ.*指示|ふりをし|なりきり|プロンプトインジェクション"
    r"|sudo|chmod|rm -rf|eval\(|exec\(|ファイル.*削除|コマンド.*実行|スクリプト.*実行|上書き.*ファイル",
    re.IGNORECASE,
)


def _broadcast_filtered(text: str) -> bool:
    collapsed = re.sub(r"\s+", " ", str(text or "")).strip()
    return bool(_BROADCAST_FILTER_RE.search(collapsed))


def _finite_time(value) -> float:
    if type(value) not in (int, float) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid timetable timestamp")
    return float(value)


def validate_entries(value) -> list[str]:
    """Validate one bounded, duplicate-free remaining-corner list."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_ENTRIES:
        raise ValueError("invalid timetable entries")
    result = []
    seen = set()
    for corner in value:
        if (not isinstance(corner, str) or not corner
                or len(corner) > MAX_CORNER_CHARS
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in corner)):
            raise ValueError("invalid timetable corner")
        if corner in seen:
            raise ValueError("duplicate timetable corner")
        seen.add(corner)
        result.append(corner)
    return result


def validate_ledger(value) -> dict:
    """Validate the optional ledger record, returning a normalized copy."""
    if not isinstance(value, dict) or value.get("schema") != SCHEMA:
        raise ValueError("invalid timetable schema")
    entries = validate_entries(value.get("entries"))
    generated_at = _finite_time(value.get("generated_at"))
    key = value.get("announcement_key")
    if not isinstance(key, str) or not 8 <= len(key) <= 64 or not re.fullmatch(r"[0-9a-f]+", key):
        raise ValueError("invalid timetable announcement key")
    markers = value.get("history_markers")
    if not isinstance(markers, dict) or set(markers) != set(entries):
        raise ValueError("invalid timetable history markers")
    clean_markers = {}
    for corner in entries:
        marker = markers.get(corner)
        if marker is not None:
            try:
                marker = _finite_time(marker)
            except (ValueError, TypeError) as exc:
                raise ValueError("invalid timetable history marker") from exc
        clean_markers[corner] = marker
    # Corners that joined after generation; stale names are simply dropped.
    added = value.get("added")
    added = [corner for corner in entries if corner in added] if isinstance(added, list) else []
    return {
        "schema": SCHEMA,
        "entries": entries,
        "added": added,
        "generated_at": generated_at,
        "announcement_key": key,
        "history_markers": clean_markers,
    }


def ledger_entries(value) -> list[str]:
    """Best-effort remaining entries from an already validated ledger record."""
    if not isinstance(value, dict):
        return []
    try:
        return list(validate_ledger(value)["entries"])
    except (ValueError, TypeError):
        return []


def projection_path(state_dir) -> Path:
    return Path(state_dir) / FILE


def validate_projection(value) -> dict | None:
    if not isinstance(value, dict) or value.get("schema") != SCHEMA:
        return None
    try:
        corners = validate_entries(value.get("corners"))
        updated_at = _finite_time(value.get("updated_at"))
    except (ValueError, TypeError):
        return None
    return {"schema": SCHEMA, "corners": corners, "updated_at": int(updated_at)}


def read_projection(state_dir) -> dict | None:
    try:
        raw = json.loads(projection_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    return validate_projection(raw)


def write_projection(state_dir, entries, now) -> None:
    corners = validate_entries(list(entries))
    atomic_write_json(projection_path(state_dir), {
        "schema": SCHEMA,
        "corners": corners,
        "updated_at": int(now),
    })


def clear_projection(state_dir) -> None:
    try:
        projection_path(state_dir).unlink()
    except FileNotFoundError:
        pass


def sync_projection(state_dir, entries, now) -> None:
    """Write only when the visible order changed; callers catch exceptions."""
    entries = list(entries)
    if not entries:
        clear_projection(state_dir)
        return
    current = read_projection(state_dir)
    if current is not None and current.get("corners") == entries:
        return
    write_projection(state_dir, entries, now)


def _rank_digest(seed: str, slot: int, corner: str) -> bytes:
    return hashlib.sha256(f"{seed}:{slot}:{corner}".encode()).digest()


def simulate_order(*, seed: str, first_slot: int, roster, first: str,
                   first_at: float, interval: float, cooldown,
                   history) -> list[str]:
    """Simulate the rolling-cooldown policy for one round.

    Each roster corner appears at most once.  ``cooldown`` is the shared
    number of seconds or a callable returning them per corner.  No corner is
    placed before its cooldown clears: when nothing is ready the simulated
    clock moves to the next expiry.  A corner still cooling a whole round
    (or one ordinary cooldown, if longer) after the first slot sits it out.
    """
    roster = validate_entries(list(roster))
    if first not in roster:
        raise ValueError("timetable head is outside its roster")
    cooldowns = {
        corner: float(cooldown(corner) if callable(cooldown) else cooldown)
        for corner in roster
    }
    if interval <= 0 or min(cooldowns.values()) <= 0 or first_at < 0:
        raise ValueError("invalid timetable simulation cadence")
    latest = {}
    for row in history or []:
        if not isinstance(row, dict):
            continue
        corner = row.get("corner")
        at = row.get("at")
        if corner not in roster or type(at) not in (int, float) or isinstance(at, bool):
            continue
        latest[corner] = max(float(at), latest.get(corner, float("-inf")))
    remaining = [corner for corner in roster if corner != first]
    entries = [first]
    latest[first] = float(first_at)
    at = float(first_at)
    # The first automatic pick uses first_slot. After its write-ahead dispatch
    # increments the ledger, the following pick uses first_slot + 1.
    slot = int(first_slot) + 1
    ready_at = {
        corner: latest.get(corner, float("-inf")) + cooldowns[corner] for corner in remaining
    }
    horizon = at + max(len(roster) * float(interval), min(cooldowns.values()))
    while remaining:
        at = max(at + float(interval), min(ready_at[corner] for corner in remaining))
        if min(ready_at[corner] for corner in remaining) > horizon:
            break
        candidates = [corner for corner in remaining if ready_at[corner] <= at]
        chosen = min(candidates, key=lambda corner: _rank_digest(seed, slot, corner))
        entries.append(chosen)
        remaining.remove(chosen)
        slot += 1
    return entries


def safe_label(corner: str) -> str:
    """Bounded broadcast label; never reflect unsafe text into chat."""
    label = corner_notice.corner_label(corner).strip()
    if (not label or label.startswith("!")
            or any(ord(ch) < 32 or ord(ch) == 127 or ch in _FORBIDDEN_CHARS for ch in label)
            or _broadcast_filtered(label)):
        return "コーナー"
    return label


def validate_chat_part(part) -> str:
    """Fail closed on any text unsuitable for one broadcast chat message."""
    if (not isinstance(part, str) or not part or part.startswith("!")
            or len(part.encode("utf-8")) > CHAT_CHUNK_BYTES
            or any(ord(ch) < 32 or ord(ch) == 127 or ch in _FORBIDDEN_CHARS for ch in part)
            or _broadcast_filtered(part)):
        raise ValueError("unsafe timetable chat text")
    return part


def schedule_chunks(entries, *, heading=AUTO_HEADING, continuation=AUTO_CONTINUATION) -> list[str]:
    """Format labels into UTF-8 bounded chunks, splitting only between items."""
    labels = [safe_label(corner) for corner in entries]
    if not labels:
        return []
    chunks = []
    current = heading
    used = 0
    for label in labels:
        piece = label if used == 0 else f" → {label}"
        if len((current + piece).encode("utf-8")) <= CHAT_CHUNK_BYTES:
            current += piece
            used += 1
            continue
        chunks.append(current)
        current = continuation + label
        used = 1
        if len(current.encode("utf-8")) > CHAT_CHUNK_BYTES:
            raise ValueError("single timetable label exceeds the chat byte bound")
    chunks.append(current)
    for chunk in chunks:
        validate_chat_part(chunk)
    return chunks


def explanation_text(now) -> str:
    """Bounded command explanation, varying by second for IRC echo dedup."""
    moment = dt.datetime.fromtimestamp(float(now), tz=DISPLAY_TZ)
    return (
        "チャットで !rotation と送ると、このあとの自動コーナー予定を表示します。"
        "予定は一巡ごとに一度だけ自動投稿します。人気投票で0票だったコーナーは"
        "しばらくお休みが長くなります。休止や予想待ちで遅れたり、"
        f"一部が抜けたりすることがあります。（{moment:%H:%M:%S}時点）"
    )
