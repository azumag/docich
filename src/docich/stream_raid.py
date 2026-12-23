"""Raid a live Twitch follower shortly before the stream is restarted.

The stream is restarted in two predictable situations:

* Twitch's 48-hour forced disconnect (current session start + 48h), and
* the daily JST noon audit (``games/soviet_now/workers/stream_noon_audit.sh``)
  when the session start's JST time differs from noon by more than
  ``STREAM_NOON_AUDIT_TOLERANCE_SEC``.

Ten to two minutes before the planned restart, ``tick`` picks a live Twitch
channel, prioritising people who raided us before (one credit per unique
received raid, consumed when we raid them), sends ``POST /helix/raids`` and
announces it in chat and audio.

Subcommands (see ``docs/operations/stream-raid.md``):

* ``record --root <soren_root>`` reads one IRCv3 tag string (without the
  leading ``@``) from stdin and appends ``msg-id=raid`` events to
  ``tmp/state/twitch_raids/received.jsonl``.
* ``tick --config <toml>`` is called by the per-minute timer.
* ``status --config <toml>`` prints the saved, secret-free state.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import random
import re
import sys
import time
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Callable, Iterable

HELIX_BASE = "https://api.twitch.tv/helix"
STREAMS_URL = HELIX_BASE + "/streams"
FOLLOWERS_URL = HELIX_BASE + "/channels/followers"
RAIDS_URL = HELIX_BASE + "/raids"
USERS_URL = HELIX_BASE + "/users"

JST_OFFSET_SEC = 32400
NOON_SOD_SEC = 43200
DAY_SEC = 86400
TWITCH_48H_SEC = 48 * 3600
WINDOW_START_SEC = 600
WINDOW_END_SEC = 120
DEFAULT_TOLERANCE_SEC = 600

RECEIVED_RELATIVE = Path("tmp") / "state" / "twitch_raids" / "received.jsonl"
NOON_AUDIT_PAUSED_RELATIVE = Path("tmp") / "state" / "stream_noon_audit.paused"

MAX_FOLLOWER_PAGES = 100
MAX_CANDIDATES = 10
MAX_HISTORY = 20
MAX_CHAT_BYTES = 430
MAX_AUDIO_CHARS = 400
MANDATORY_PHRASE = "配信を張り直すためレイド致します"
CHAT_SOURCE = "stream-raid"
AUDIO_CONTEXT = "stream-raid"

TERMINAL_STATUSES = frozenset({
    "raided", "unknown", "starting",
    # Rate-limit/conflict aborts are terminal for the event: retrying the same
    # raid opportunity on the next tick just hammers the Helix limit the abort
    # was protecting (#7712). The next stream end opens a fresh event.
    "aborted_401", "aborted_429", "aborted_conflict",
})
# Twitch Helix POST /helix/raids allows 10 calls per 10 minutes per broadcaster.
# The persistent ledger keeps a margin below the hard limit and is shared by
# every candidate loop in one tick, so a single tick can never burst past it.
RAID_POST_WINDOW_SEC = 600
RAID_POST_LIMIT = 9
MAX_RATE_LEDGER = 20
RAID_TOKEN_SCOPES = frozenset({"channel:manage:raids", "moderator:read:followers"})
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})

_LOGIN_RE = re.compile(r"[a-z0-9_]{1,25}")
_USER_ID_RE = re.compile(r"[0-9]+")
_DIGITS_RE = re.compile(r"[0-9]+")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_BARE_URL_RE = re.compile(
    r"\b(?:[a-z0-9-]+\.)+(?:tv|com|net|org|jp|io|gg|co)(?:/\S*)?",
    re.IGNORECASE,
)
_IRC_ESCAPES = {"s": " ", ":": ";", "\\": "\\", "r": "\r", "n": "\n"}


class StateInvalid(RuntimeError):
    """The durable state file is unreadable; never silently reset consumed."""


class TransportError(RuntimeError):
    """A fixed-code transport failure; response bodies are never kept."""


# --- IRCv3 record -------------------------------------------------------

def _unescape_irc(value: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            nxt = value[index + 1]
            out.append(_IRC_ESCAPES.get(nxt, nxt))
            index += 2
        else:
            out.append(char)
            index += 1
    return "".join(out)


def parse_irc_tags(raw: str) -> dict[str, str]:
    """Parse an IRCv3 tag string (without the leading ``@``)."""
    text = raw.strip()
    if text.startswith("@"):
        text = text[1:]
    if not text:
        raise ValueError("empty_tags")
    tags: dict[str, str] = {}
    for part in text.split(";"):
        if not part:
            continue
        key, sep, value = part.partition("=")
        key = key.strip()
        if not key:
            raise ValueError("invalid_tag")
        tags[key] = _unescape_irc(value) if sep else ""
    return tags


def _remove_controls(text: str) -> str:
    return "".join(
        ch for ch in str(text) if not unicodedata.category(ch).startswith("C")
    )


def parse_raid_event(raw: str, *, now: float | None = None) -> dict | None:
    """Return the record for ``msg-id=raid``, ``None`` for other messages.

    Raises ``ValueError`` for malformed raid events so ``record`` exits
    non-zero without appending anything.
    """
    tags = parse_irc_tags(raw)
    if tags.get("msg-id") != "raid":
        return None

    event_id = _remove_controls(tags.get("id", "")).strip()
    if not event_id or len(event_id) > 128:
        raise ValueError("invalid_id")
    user_id = tags.get("user-id", "").strip()
    if not _USER_ID_RE.fullmatch(user_id):
        raise ValueError("invalid_user_id")
    login = (tags.get("login") or tags.get("msg-param-login") or "").strip()
    if not _LOGIN_RE.fullmatch(login):
        raise ValueError("invalid_login")
    display_raw = (
        tags.get("display-name")
        or tags.get("msg-param-displayName")
        or login
    )
    display_name = _remove_controls(display_raw).strip()[:60]
    if not display_name:
        display_name = login
    viewers_raw = tags.get("msg-param-viewerCount")
    viewers = (
        int(viewers_raw)
        if isinstance(viewers_raw, str) and _DIGITS_RE.fullmatch(viewers_raw)
        else None
    )
    sent_raw = tags.get("tmi-sent-ts")
    if sent_raw:
        if not _DIGITS_RE.fullmatch(sent_raw):
            raise ValueError("invalid_timestamp")
        stamp = int(sent_raw)
        at = stamp // 1000 if stamp >= 100_000_000_000 else stamp
    else:
        at = int(time.time() if now is None else now)
    return {
        "id": event_id,
        "user_id": user_id,
        "login": login,
        "display_name": display_name,
        "viewers": viewers,
        "at": at,
    }


def _ensure_private_dir(path: Path) -> None:
    path = Path(path)
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def record_raid(root: str | Path, raw: str, *, now: float | None = None) -> dict | None:
    """Append one raid event under ``root/tmp/state/twitch_raids``."""
    event = parse_raid_event(raw, now=now)
    if event is None:
        return None
    path = Path(root) / RECEIVED_RELATIVE
    _ensure_private_dir(path.parent)
    payload = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.chmod(path, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            view = memoryview(payload)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError("short write")
                view = view[written:]
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return event


def load_received(path: str | Path) -> list[dict]:
    """Read append-only raid records, skipping corrupt or truncated lines."""
    rows: list[dict] = []
    try:
        handle = open(path, "r", encoding="utf-8", errors="replace")
    except (FileNotFoundError, OSError):
        return rows
    with handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def credits_from(rows: Iterable[dict], consumed: dict[str, int]) -> dict[str, int]:
    """Unique received raid ids per user_id minus already consumed credits."""
    ids_by_user: dict[str, set[str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        user_id = row.get("user_id")
        event_id = row.get("id")
        if not isinstance(user_id, str) or not _USER_ID_RE.fullmatch(user_id):
            continue
        if not isinstance(event_id, str) or not event_id:
            continue
        ids_by_user.setdefault(user_id, set()).add(event_id)
    credits: dict[str, int] = {}
    for user_id, ids in ids_by_user.items():
        credits[user_id] = max(0, len(ids) - int(consumed.get(user_id, 0)))
    for user_id in consumed:
        credits.setdefault(user_id, 0)
    return credits


def _received_meta(rows: Iterable[dict]) -> dict[str, dict[str, str]]:
    meta: dict[str, dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        user_id = row.get("user_id")
        if not isinstance(user_id, str) or not _USER_ID_RE.fullmatch(user_id):
            continue
        login = row.get("login")
        display = row.get("display_name")
        if isinstance(login, str) and _LOGIN_RE.fullmatch(login):
            meta.setdefault(user_id, {})["login"] = login
        if isinstance(display, str):
            cleaned = _remove_controls(display).strip()[:60]
            if cleaned:
                meta.setdefault(user_id, {})["display_name"] = cleaned
    return meta


# --- Restart planning ---------------------------------------------------

def circular_noon_diff(started_at: float) -> int:
    """JST clock offset from noon, matching stream_noon_audit.sh."""
    epoch = int(started_at)
    sod = (epoch % DAY_SEC + JST_OFFSET_SEC) % DAY_SEC
    return ((sod - NOON_SOD_SEC) + NOON_SOD_SEC) % DAY_SEC - NOON_SOD_SEC


def next_jst_noon(now: float) -> int:
    """First JST noon strictly after ``now`` (epoch seconds)."""
    now_value = float(now)
    base = (int(now_value) // DAY_SEC) * DAY_SEC
    noon = base + (NOON_SOD_SEC - JST_OFFSET_SEC)
    if noon <= now_value:
        noon += DAY_SEC
    return noon


def plan_restart(
    started_at: float,
    now: float,
    *,
    audit_enabled: bool = True,
    tolerance_sec: int = DEFAULT_TOLERANCE_SEC,
) -> dict:
    """Choose the next planned restart time and its reason."""
    started = int(started_at)
    cut = started + TWITCH_48H_SEC
    noon = next_jst_noon(now)
    diff = circular_noon_diff(started)
    tolerance = max(0, int(tolerance_sec))
    use_noon = (
        bool(audit_enabled)
        and abs(diff) > tolerance
        and noon < cut
    )
    return {
        "planned": noon if use_noon else cut,
        "reason": "noon_audit" if use_noon else "twitch_48h",
        "cut": cut,
        "next_noon": noon,
        "circular_diff": diff,
    }


def in_window(planned: float, now: float) -> bool:
    """True inside ``[planned-600, planned-120)``."""
    return planned - WINDOW_START_SEC <= now < planned - WINDOW_END_SEC


def _parse_iso_epoch(value: object) -> int | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    try:
        return int(stamp.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


# --- Durable state ------------------------------------------------------

def default_state() -> dict:
    return {
        "version": 1,
        "status": "idle",
        "updated_at": None,
        "consumed": {},
        "events": {},
        "history": [],
        "raid_posts": [],
    }


def load_state(path: str | Path) -> dict:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default_state()
    except (OSError, UnicodeDecodeError) as exc:
        raise StateInvalid("state_invalid") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise StateInvalid("state_invalid") from exc
    if not isinstance(data, dict):
        raise StateInvalid("state_invalid")
    consumed_raw = data.get("consumed", {})
    if not isinstance(consumed_raw, dict):
        raise StateInvalid("state_invalid")
    consumed: dict[str, int] = {}
    for user_id, count in consumed_raw.items():
        if not isinstance(user_id, str) or not _USER_ID_RE.fullmatch(user_id):
            raise StateInvalid("state_invalid")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise StateInvalid("state_invalid")
        consumed[user_id] = count
    events = data.get("events", {})
    if not isinstance(events, dict) or not all(isinstance(e, dict) for e in events.values()):
        raise StateInvalid("state_invalid")
    history = data.get("history", [])
    if not isinstance(history, list):
        raise StateInvalid("state_invalid")
    updated = data.get("updated_at")
    if isinstance(updated, bool) or not isinstance(updated, (int, float)):
        updated = None
    raid_posts_raw = data.get("raid_posts", [])
    if not isinstance(raid_posts_raw, list) or len(raid_posts_raw) > MAX_RATE_LEDGER:
        raise StateInvalid("state_invalid")
    raid_posts: list[float] = []
    for stamp in raid_posts_raw:
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or stamp < 0:
            raise StateInvalid("state_invalid")
        raid_posts.append(float(stamp))
    status = data.get("status")
    return {
        "version": 1,
        "status": status if isinstance(status, str) else "idle",
        "updated_at": updated,
        "consumed": consumed,
        "events": events,
        "history": history[-MAX_HISTORY:],
        "raid_posts": raid_posts,
    }


def _atomic_write_json(path: Path, data: dict) -> None:
    path = Path(path)
    _ensure_private_dir(path.parent)
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n"
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# --- Announcement text --------------------------------------------------

def _sanitize_external(value: object, limit: int) -> str:
    text = "" if value is None else str(value)
    text = "".join(
        " " if unicodedata.category(ch).startswith("C") else ch
        for ch in text
    )
    text = _URL_RE.sub(" ", text)
    text = _BARE_URL_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _fallback_login(raw: object, user_id: str) -> str:
    text = raw if isinstance(raw, str) else ""
    cleaned = re.sub(r"[^a-z0-9_]", "", text.lower())[:25]
    return cleaned or user_id


def build_chat_text(
    *,
    display_name: str,
    game_name: str,
    title: str,
    login: str,
    priority: bool,
) -> str:
    head = f"まもなく{MANDATORY_PHRASE}！"
    url = f"https://www.twitch.tv/{login}"
    display = _sanitize_external(display_name, 50) or _sanitize_external(login, 25) or login
    category = _sanitize_external(game_name, 40)
    title_text = _sanitize_external(title, 100)
    thanks = "以前のレイドのお礼を申し上げます。" if priority else ""

    def render() -> str:
        parts = [head, f"レイド先は{display}さんのチャンネルです。"]
        if category and title_text:
            parts.append(f"「{category}」を配信中、タイトルは「{title_text}」。")
        elif category:
            parts.append(f"「{category}」を配信中。")
        elif title_text:
            parts.append(f"タイトルは「{title_text}」。")
        if thanks:
            parts.append(thanks)
        parts.append(" ")
        parts.append(url)
        return "".join(parts)

    while len(render().encode("utf-8")) > MAX_CHAT_BYTES:
        if title_text:
            title_text = title_text[:-1]
        elif category:
            category = category[:-1]
        elif len(display) > 1:
            display = display[:-1]
        elif thanks:
            thanks = ""
        else:
            break
    text = render()
    if len(text.encode("utf-8")) > MAX_CHAT_BYTES:
        text = head + " " + url
    return text


def build_audio_text(
    *,
    display_name: str,
    game_name: str,
    title: str,
    login: str,
    priority: bool,
    bio: str = "",
) -> str:
    head = f"まもなく{MANDATORY_PHRASE}！"
    display = _sanitize_external(display_name, 50) or _sanitize_external(login, 25) or login
    category = _sanitize_external(game_name, 40)
    title_text = _sanitize_external(title, 100)
    bio_text = _sanitize_external(bio, 80)
    thanks = "以前のレイドのお礼を申し上げます。" if priority else ""

    def render() -> str:
        parts = [head, f"レイド先は{display}さんのチャンネルです。"]
        if category and title_text:
            parts.append(f"「{category}」を配信中、タイトルは「{title_text}」。")
        elif category:
            parts.append(f"「{category}」を配信中。")
        elif title_text:
            parts.append(f"タイトルは「{title_text}」。")
        if thanks:
            parts.append(thanks)
        if bio_text:
            parts.append(f"自己紹介は「{bio_text}」。")
        return "".join(parts)

    while len(render()) > MAX_AUDIO_CHARS:
        if title_text:
            title_text = title_text[:-1]
        elif bio_text:
            bio_text = bio_text[:-1]
        elif category:
            category = category[:-1]
        else:
            break
    return render()


# --- Twitch Helix -------------------------------------------------------

def _helix_headers(token: str, client_id: str) -> dict[str, str]:
    return {"Client-Id": client_id, "Authorization": f"Bearer {token}"}


def _call(
    http: Callable[..., tuple[int, dict]],
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    form: dict | None = None,
    timeout: float = 15,
) -> tuple[int, dict]:
    try:
        result = http(method, url, headers=headers, form=form, timeout=timeout)
    except Exception as exc:
        raise TransportError("network_error") from exc
    if not isinstance(result, tuple) or len(result) != 2:
        raise TransportError("invalid_response")
    status, body = result
    if isinstance(status, bool) or not isinstance(status, int):
        raise TransportError("invalid_response")
    return status, body if isinstance(body, dict) else {}


def _chunks(items: list[str], size: int = 100) -> Iterable[list[str]]:
    for index in range(0, len(items), size):
        yield items[index:index + size]


def _fetch_live_streams(
    http: Callable[..., tuple[int, dict]],
    token: str,
    client_id: str,
    user_ids: list[str],
) -> list[dict]:
    rows: list[dict] = []
    for chunk in _chunks(user_ids, 100):
        params = [("user_id", user_id) for user_id in chunk]
        params.append(("first", 100))
        url = STREAMS_URL + "?" + urllib.parse.urlencode(params)
        status, body = _call(
            http, "GET", url, headers=_helix_headers(token, client_id)
        )
        if status != 200:
            raise TransportError(f"streams_http_{status}")
        data = body.get("data")
        if isinstance(data, list):
            rows.extend(row for row in data if isinstance(row, dict))
    return rows


def _fetch_followers(
    http: Callable[..., tuple[int, dict]],
    token: str,
    client_id: str,
    broadcaster: str,
) -> list[dict]:
    followers: list[dict] = []
    seen: set[str] = set()
    cursor: str | None = None
    for _ in range(MAX_FOLLOWER_PAGES):
        params = [("broadcaster_id", broadcaster), ("first", 100)]
        if cursor:
            params.append(("after", cursor))
        url = FOLLOWERS_URL + "?" + urllib.parse.urlencode(params)
        status, body = _call(
            http, "GET", url, headers=_helix_headers(token, client_id)
        )
        if status != 200:
            raise TransportError(f"followers_http_{status}")
        data = body.get("data")
        if not isinstance(data, list):
            break
        for row in data:
            if not isinstance(row, dict):
                continue
            user_id = row.get("user_id")
            if isinstance(user_id, int) and not isinstance(user_id, bool):
                user_id = str(user_id)
            if not isinstance(user_id, str) or not _USER_ID_RE.fullmatch(user_id):
                continue
            if user_id in seen:
                continue
            seen.add(user_id)
            followers.append({
                "user_id": user_id,
                "login": row.get("user_login") if isinstance(row.get("user_login"), str) else "",
                "display_name": row.get("user_name") if isinstance(row.get("user_name"), str) else "",
            })
        pagination = body.get("pagination")
        next_cursor = pagination.get("cursor") if isinstance(pagination, dict) else None
        if not isinstance(next_cursor, str) or not next_cursor or not data:
            break
        cursor = next_cursor
    return followers


def _stream_candidate(
    row: dict,
    *,
    priority: bool,
    source: str,
    meta: dict[str, dict[str, str]],
) -> dict | None:
    user_id = row.get("user_id")
    if isinstance(user_id, int) and not isinstance(user_id, bool):
        user_id = str(user_id)
    if not isinstance(user_id, str) or not _USER_ID_RE.fullmatch(user_id):
        return None
    known = meta.get(user_id, {})
    login_raw = row.get("user_login") or known.get("login") or ""
    if isinstance(login_raw, str) and _LOGIN_RE.fullmatch(login_raw):
        login = login_raw
    else:
        login = _fallback_login(login_raw, user_id)
    display_raw = row.get("user_name") or known.get("display_name") or login
    display = _sanitize_external(display_raw, 50) or login
    game_raw = row.get("game_name") if isinstance(row.get("game_name"), str) else ""
    title_raw = row.get("title") if isinstance(row.get("title"), str) else ""
    game_name = _sanitize_external(game_raw, 40)
    title = _sanitize_external(title_raw, 100)
    return {
        "user_id": user_id,
        "login": login,
        "display_name": display,
        "game_name": game_name,
        "title": title,
        "priority": priority,
        "source": source,
    }


def _fetch_bio(
    http: Callable[..., tuple[int, dict]],
    *,
    token: str,
    client_id: str,
    user_id: str,
) -> str:
    if not user_id:
        return ""
    url = USERS_URL + "?" + urllib.parse.urlencode({"id": user_id})
    try:
        status, body = _call(
            http, "GET", url, headers=_helix_headers(token, client_id), timeout=10
        )
    except TransportError:
        return ""
    if status != 200:
        return ""
    data = body.get("data")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return ""
    description = data[0].get("description")
    if not isinstance(description, str):
        return ""
    return _sanitize_external(description, 80)


# --- tick ---------------------------------------------------------------

def _base_event(key: str, stream_id: str, reason: str, now: float) -> dict:
    return {
        "key": key,
        "stream_id": stream_id,
        "reason": reason,
        "status": "pending",
        "updated_at": now,
        "target": None,
        "raided_at": None,
        "priority": False,
        "consumed_incremented": False,
        "chat_result": None,
        "audio_result": None,
    }


def _history_entry(record: dict) -> dict:
    target = record.get("target") if isinstance(record.get("target"), dict) else {}
    return {
        "key": record.get("key"),
        "status": record.get("status"),
        "at": record.get("raided_at") or record.get("updated_at"),
        "reason": record.get("reason"),
        "target_user_id": target.get("user_id"),
        "target_login": target.get("login"),
        "priority": bool(record.get("priority")),
        "chat_result": record.get("chat_result"),
        "audio_result": record.get("audio_result"),
    }


def _append_history(state: dict, record: dict) -> None:
    history = state.get("history")
    if not isinstance(history, list):
        history = []
    history.append(_history_entry(record))
    state["history"] = history[-MAX_HISTORY:]
    # Session ids never repeat, so only the latest events can still matter.
    recent = sorted(
        state["events"].items(), key=lambda item: item[1].get("updated_at") or 0
    )
    state["events"] = dict(recent[-MAX_HISTORY:])


def _finish_failure(
    state: dict,
    state_path: Path,
    key: str,
    stream_id: str,
    reason: str,
    status: str,
    now: float,
) -> dict:
    record = _base_event(key, stream_id, reason, now)
    record["status"] = status
    state["events"][key] = record
    state["status"] = status
    state["updated_at"] = now
    _append_history(state, record)
    _atomic_write_json(state_path, state)
    return {
        "status": status,
        "event_key": key,
        "stream_id": stream_id,
        "reason": reason,
    }


def _finish_unknown(
    state: dict,
    state_path: Path,
    key: str,
    record: dict,
    now: float,
) -> dict:
    record["status"] = "unknown"
    record["updated_at"] = now
    state["events"][key] = record
    state["status"] = "unknown"
    state["updated_at"] = now
    _append_history(state, record)
    _atomic_write_json(state_path, state)
    return {
        "status": "unknown",
        "event_key": key,
        "target": record.get("target"),
    }


def _env_value(env: dict[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip()


def _raid_enabled(env: dict[str, str]) -> bool:
    # Off until the owner turns it on explicitly; anything unclear stays off.
    return _env_value(env, "STREAM_RAID_ENABLED").lower() in TRUE_VALUES


def _noon_audit_enabled(env: dict[str, str], soren_root: Path) -> bool:
    value = _env_value(env, "STREAM_NOON_AUDIT_ENABLED", "1")
    if value != "1":
        return False
    return not (soren_root / NOON_AUDIT_PAUSED_RELATIVE).is_file()


def _noon_tolerance(env: dict[str, str]) -> int:
    raw = _env_value(env, "STREAM_NOON_AUDIT_TOLERANCE_SEC", str(DEFAULT_TOLERANCE_SEC))
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_TOLERANCE_SEC


def run_tick(
    soren_root: str | Path,
    state_dir: str | Path,
    *,
    g=None,
    http: Callable[..., tuple[int, dict]] | None = None,
    now: float | None = None,
    clock: Callable[[], float] = time.time,
    rng: random.Random | None = None,
    env: dict[str, str] | None = None,
    enqueue_chat_fn: Callable[..., None] | None = None,
    enqueue_audio_text_fn: Callable[..., None] | None = None,
) -> dict:
    """One timer tick with injectable HTTP, clock, RNG and output functions."""
    from . import stream_pause, twitch_oauth

    root = Path(soren_root)
    state_root = Path(state_dir)
    if now is None:
        now = float(clock())
    else:
        now = float(now)
    http = http or twitch_oauth._http
    rng = rng or random.Random()

    state_path = state_root / "state.json"
    lock_path = state_root / "tick.lock"
    _ensure_private_dir(state_root)
    lock_fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        os.chmod(lock_path, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "already_running"}
        try:
            return _run_tick_locked(
                root,
                state_root,
                state_path,
                g=g,
                http=http,
                now=now,
                rng=rng,
                env=env,
                enqueue_chat_fn=enqueue_chat_fn,
                enqueue_audio_text_fn=enqueue_audio_text_fn,
                stream_pause=stream_pause,
                twitch_oauth=twitch_oauth,
            )
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def _run_tick_locked(
    soren_root: Path,
    state_dir: Path,
    state_path: Path,
    *,
    g,
    http: Callable[..., tuple[int, dict]],
    now: float,
    rng: random.Random,
    env: dict[str, str] | None,
    enqueue_chat_fn: Callable[..., None] | None,
    enqueue_audio_text_fn: Callable[..., None] | None,
    stream_pause,
    twitch_oauth,
) -> dict:
    if env is None:
        try:
            env = twitch_oauth.read_env(soren_root / ".env")
        except twitch_oauth.TwitchOAuthError as exc:
            return {"status": exc.code}
    if not _raid_enabled(env):
        return {"status": "disabled"}
    if stream_pause.is_paused(soren_root):
        return {"status": "paused"}

    try:
        state = load_state(state_path)
    except StateInvalid:
        return {"status": "state_invalid"}

    token = _env_value(env, "TWITCH_BOT_TOKEN", "").removeprefix("oauth:")
    client_id = _env_value(env, "TWITCH_CLIENT_ID", "")
    broadcaster = _env_value(env, "TWITCH_BROADCASTER_ID", "")
    if not (token and client_id and broadcaster):
        return {"status": "not_configured"}

    own_url = STREAMS_URL + "?" + urllib.parse.urlencode({"user_id": broadcaster})
    try:
        stream_status, stream_body = _call(
            http, "GET", own_url, headers=_helix_headers(token, client_id)
        )
    except TransportError:
        return {"status": "streams_unavailable"}
    if stream_status != 200:
        return {"status": f"streams_http_{stream_status}"}
    data = stream_body.get("data")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return {"status": "not_live"}
    stream = data[0]
    if stream.get("type") != "live":
        return {"status": "not_live"}
    stream_id = stream.get("id")
    if isinstance(stream_id, int) and not isinstance(stream_id, bool):
        stream_id = str(stream_id)
    if not isinstance(stream_id, str) or not stream_id or len(stream_id) > 128:
        return {"status": "stream_unreadable"}
    started_at = _parse_iso_epoch(stream.get("started_at"))
    if started_at is None:
        return {"status": "stream_unreadable"}

    plan = plan_restart(
        started_at,
        now,
        audit_enabled=_noon_audit_enabled(env, soren_root),
        tolerance_sec=_noon_tolerance(env),
    )
    planned = plan["planned"]
    reason = plan["reason"]
    event_key = f"{stream_id}:{reason}"
    if reason == "noon_audit":
        # A restart Twitch merged into the same session is retried the next day.
        event_key += f":{planned}"

    if not in_window(planned, now):
        return {
            "status": "outside_window",
            "event_key": event_key,
            "planned": planned,
            "reason": reason,
        }

    existing = state["events"].get(event_key)
    if isinstance(existing, dict) and existing.get("status") in TERMINAL_STATUSES:
        return {
            "status": "already_handled",
            "event_key": event_key,
            "event_status": existing.get("status"),
        }

    try:
        facts = twitch_oauth.validate(token, broadcaster, http)
    except twitch_oauth.TwitchOAuthError as exc:
        return _finish_failure(
            state, state_path, event_key, stream_id, reason, exc.code, now
        )
    except Exception:
        return _finish_failure(
            state, state_path, event_key, stream_id, reason,
            "validate_unavailable", now,
        )
    if not facts.get("valid"):
        code = facts.get("reason") or "token_invalid"
        return _finish_failure(
            state, state_path, event_key, stream_id, reason, str(code), now
        )
    if RAID_TOKEN_SCOPES & set(facts.get("missing_optional_scopes") or []):
        return _finish_failure(
            state, state_path, event_key, stream_id, reason, "scope_missing", now
        )

    rows = load_received(soren_root / RECEIVED_RELATIVE)
    credits = credits_from(rows, state["consumed"])
    meta = _received_meta(rows)
    priority_ids = sorted(user_id for user_id, count in credits.items() if count > 0)

    # Raiders first. Followers are only looked up when no raider is live or
    # every live raider refused the raid.
    chosen: dict | None = None
    attempts = 0
    for source in ("priority", "followers"):
        try:
            if source == "priority":
                user_ids = priority_ids
            else:
                user_ids = [
                    row["user_id"]
                    for row in _fetch_followers(http, token, client_id, broadcaster)
                    if row["user_id"] not in priority_ids
                ]
            live_rows = _fetch_live_streams(http, token, client_id, user_ids)
        except TransportError as exc:
            return _finish_failure(
                state, state_path, event_key, stream_id, reason, str(exc), now
            )
        by_id: dict[str, dict] = {}
        for row in live_rows:
            candidate = _stream_candidate(
                row, priority=source == "priority", source=source, meta=meta
            )
            if candidate is not None and candidate["user_id"] != broadcaster:
                by_id.setdefault(candidate["user_id"], candidate)
        candidates = list(by_id.values())
        rng.shuffle(candidates)
        for candidate in candidates[:MAX_CANDIDATES]:
            ledger = [ts for ts in state.get("raid_posts", []) if isinstance(ts, (int, float)) and now - ts < RAID_POST_WINDOW_SEC]
            state["raid_posts"] = ledger[-MAX_RATE_LEDGER:]
            if len(ledger) >= RAID_POST_LIMIT:
                # At the Helix rate ceiling: stop spending candidates this tick.
                # The event stays non-terminal so a later tick may finish it.
                break
            attempts += 1
            target = {
                "user_id": candidate["user_id"],
                "login": candidate["login"],
                "display_name": candidate["display_name"],
                "game_name": candidate["game_name"],
                "title": candidate["title"],
            }
            starting = _base_event(event_key, stream_id, reason, now)
            starting["status"] = "starting"
            starting["target"] = target
            starting["priority"] = bool(credits.get(candidate["user_id"], 0) > 0)
            starting["source"] = candidate["source"]
            state["events"][event_key] = starting
            state["status"] = "starting"
            state["updated_at"] = now
            _atomic_write_json(state_path, state)

            raid_url = RAIDS_URL + "?" + urllib.parse.urlencode({
                "from_broadcaster_id": broadcaster,
                "to_broadcaster_id": candidate["user_id"],
            })
            state.setdefault("raid_posts", []).append(now)
            _atomic_write_json(state_path, state)
            try:
                raid_status, _raid_body = _call(
                    http, "POST", raid_url, headers=_helix_headers(token, client_id)
                )
            except TransportError:
                return _finish_unknown(state, state_path, event_key, starting, now)
            if raid_status == 200:
                chosen = candidate
                break
            if raid_status in (401, 429) or raid_status == 409:
                # 409 Conflict means this broadcaster is already raiding another
                # channel: trying the next candidate cannot succeed either, so
                # the whole attempt stops here instead of burning the rate budget.
                starting["status"] = "aborted_conflict" if raid_status == 409 else f"aborted_{raid_status}"
                starting["updated_at"] = now
                state["events"][event_key] = starting
                state["status"] = starting["status"]
                state["updated_at"] = now
                _append_history(state, starting)
                _atomic_write_json(state_path, state)
                return {
                    "status": starting["status"],
                    "event_key": event_key,
                    "target": target,
                }
            if 400 <= raid_status < 500:
                starting["status"] = "rejected"
                starting["updated_at"] = now
                state["events"][event_key] = starting
                state["status"] = "rejected"
                state["updated_at"] = now
                _atomic_write_json(state_path, state)
                continue
            return _finish_unknown(state, state_path, event_key, starting, now)
        if chosen is not None:
            break

    if chosen is None and not attempts:
        return _finish_failure(
            state, state_path, event_key, stream_id, reason, "no_candidate", now
        )

    if chosen is None:
        last = state["events"].get(event_key)
        if isinstance(last, dict):
            last["status"] = "rejected"
            last["updated_at"] = now
            state["events"][event_key] = last
            _append_history(state, last)
        state["status"] = "rejected"
        state["updated_at"] = now
        _atomic_write_json(state_path, state)
        return {"status": "rejected", "event_key": event_key}

    target = {
        "user_id": chosen["user_id"],
        "login": chosen["login"],
        "display_name": chosen["display_name"],
        "game_name": chosen["game_name"],
        "title": chosen["title"],
    }
    priority_target = bool(credits.get(chosen["user_id"], 0) > 0)
    if priority_target:
        state["consumed"][chosen["user_id"]] = (
            state["consumed"].get(chosen["user_id"], 0) + 1
        )
    raided = _base_event(event_key, stream_id, reason, now)
    raided["status"] = "raided"
    raided["target"] = target
    raided["priority"] = priority_target
    raided["consumed_incremented"] = priority_target
    raided["raided_at"] = now
    raided["source"] = chosen["source"]
    state["events"][event_key] = raided
    state["status"] = "raided"
    state["updated_at"] = now
    _atomic_write_json(state_path, state)

    if enqueue_chat_fn is None or enqueue_audio_text_fn is None:
        from .trading.soren_output import (
            enqueue_audio_text as _default_audio,
            enqueue_chat as _default_chat,
        )
        if enqueue_chat_fn is None:
            enqueue_chat_fn = _default_chat
        if enqueue_audio_text_fn is None:
            enqueue_audio_text_fn = _default_audio

    chat_text = build_chat_text(
        display_name=chosen["display_name"],
        game_name=chosen["game_name"],
        title=chosen["title"],
        login=chosen["login"],
        priority=priority_target,
    )
    chat_result = "ok"
    try:
        enqueue_chat_fn(
            g, chat_text, source=CHAT_SOURCE, delivery_key=event_key
        )
    except Exception:
        chat_result = "error"

    bio = _fetch_bio(
        http,
        token=token,
        client_id=client_id,
        user_id=chosen["user_id"],
    )
    audio_text = build_audio_text(
        display_name=chosen["display_name"],
        game_name=chosen["game_name"],
        title=chosen["title"],
        login=chosen["login"],
        priority=priority_target,
        bio=bio,
    )
    audio_result = "ok"
    try:
        enqueue_audio_text_fn(
            g, audio_text, context=AUDIO_CONTEXT, dedup_scope=event_key
        )
    except Exception:
        audio_result = "error"

    raided["chat_result"] = chat_result
    raided["audio_result"] = audio_result
    raided["updated_at"] = now
    state["events"][event_key] = raided
    state["status"] = "raided"
    state["updated_at"] = now
    _append_history(state, raided)
    _atomic_write_json(state_path, state)
    return {
        "status": "raided",
        "event_key": event_key,
        "target": target,
        "priority": priority_target,
        "chat_result": chat_result,
        "audio_result": audio_result,
    }


# --- CLI ----------------------------------------------------------------

def _paths(config: Path) -> tuple[object, Path, Path]:
    from .config import load_global
    from .trading.soren_output import resolve_soren_root

    g = load_global(Path(__file__).resolve().parents[2], config)
    state_dir = Path(g.state_dir) / "stream_raid"
    return g, resolve_soren_root(g), state_dir


def tick(
    config_path: Path,
    *,
    http: Callable[..., tuple[int, dict]] | None = None,
    now: float | None = None,
    clock: Callable[[], float] = time.time,
    rng: random.Random | None = None,
    env: dict[str, str] | None = None,
    enqueue_chat_fn: Callable[..., None] | None = None,
    enqueue_audio_text_fn: Callable[..., None] | None = None,
) -> dict:
    g, soren_root, state_dir = _paths(config_path)
    return run_tick(
        soren_root,
        state_dir,
        g=g,
        http=http,
        now=now,
        clock=clock,
        rng=rng,
        env=env,
        enqueue_chat_fn=enqueue_chat_fn,
        enqueue_audio_text_fn=enqueue_audio_text_fn,
    )


def status(config_path: Path) -> tuple[dict, int]:
    _g, soren_root, state_dir = _paths(config_path)
    state_path = state_dir / "state.json"
    existed = state_path.exists()
    try:
        state = load_state(state_path)
    except StateInvalid:
        return {"status": "state_invalid"}, 1
    if not existed:
        state["status"] = "unknown"
    credits = credits_from(
        load_received(soren_root / RECEIVED_RELATIVE), state["consumed"]
    )
    output = dict(state)
    output["credits"] = credits
    return output, 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docich-stream-raid")
    subparsers = parser.add_subparsers(dest="command", required=True)
    record_parser = subparsers.add_parser("record")
    record_parser.add_argument("--root", required=True, type=Path)
    tick_parser = subparsers.add_parser("tick")
    tick_parser.add_argument("--config", required=True, type=Path)
    status_parser = subparsers.add_parser("status")
    status_parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)

    if args.command == "record":
        raw = sys.stdin.read()
        try:
            record_raid(args.root, raw)
        except ValueError:
            print(json.dumps({"status": "invalid_event"}))
            return 2
        except OSError:
            print(json.dumps({"status": "io_error"}))
            return 1
        return 0

    if args.command == "tick":
        try:
            result = tick(args.config)
        except Exception:
            print(json.dumps({"status": "tick_error"}))
            return 1
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 1 if result.get("status") == "state_invalid" else 0

    try:
        result, code = status(args.config)
    except Exception:
        print(json.dumps({"status": "state_invalid"}))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
