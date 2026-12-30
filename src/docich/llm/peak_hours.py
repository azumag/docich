"""Peak-hour ordering helpers for Direct HTTP model chains (stdlib only)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo


DEFAULT_WINDOWS = "10-13,15-19"
DEFAULT_TZ = "Asia/Tokyo"


def _to_minutes(token: str) -> int | None:
    token = token.strip()
    if not token:
        return None
    if ":" in token:
        parts = token.split(":")
        if len(parts) != 2:
            return None
        h_str, m_str = parts[0].strip(), parts[1].strip()
        if not h_str.isdigit() or not m_str.isdigit():
            return None
        hour, minute = int(h_str), int(m_str)
    elif token.isdigit() and len(token) in (3, 4):
        if len(token) == 3:
            hour, minute = int(token[0]), int(token[1:])
        else:
            hour, minute = int(token[:2]), int(token[2:])
    elif token.isdigit():
        hour, minute = int(token), 0
    else:
        return None
    if hour == 24 and minute == 0:
        return 1440
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def _is_peak_at(now_min: int, windows: str) -> bool:
    if not windows or not windows.strip():
        return False
    for window in windows.split(","):
        window = window.strip()
        if not window or "-" not in window:
            continue
        start_token, end_token = window.split("-", 1)
        start = _to_minutes(start_token)
        end = _to_minutes(end_token)
        if start is None or end is None or start == end:
            continue
        if start < end:
            if start <= now_min < end:
                return True
        elif now_min >= start or now_min < end:
            return True
    return False


def _now_minutes(env, now=None) -> int | None:
    if type(now) is int:
        return now
    token = ""
    if isinstance(now, str):
        token = now.strip()
    if not token:
        token = str(env.get("PEAK_HOURS_TEST_NOW", "") or "").strip()
    if token:
        return _to_minutes(token)
    tz = str(env.get("PEAK_HOURS_TZ", DEFAULT_TZ) or "").strip() or DEFAULT_TZ
    try:
        current = datetime.now(ZoneInfo(tz))
        return current.hour * 60 + current.minute
    except Exception:
        return None


def is_peak_hours(env, *, now=None) -> bool:
    """Whether the existing DeepSeek peak-hour swap applies right now."""

    if str(env.get("PEAK_HOURS_AGENT_SWAP_ENABLED", "1")) != "1":
        return False
    windows = env.get("PEAK_HOURS_WINDOWS", DEFAULT_WINDOWS)
    if not isinstance(windows, str) or not windows.strip():
        return False
    now_min = _now_minutes(env, now)
    if now_min is None:
        return False
    return _is_peak_at(now_min, windows)


def _is_ember(spec) -> bool:
    return "muse-ember-1.1" in str(getattr(spec, "model", "") or "").lower()


def _is_free_go(spec) -> bool:
    return (getattr(spec, "provider", "") == "opencode-go-api"
            and getattr(spec, "model", "") == "beam-contributor")


def peak_priority_agents(agents, env, *, now=None):
    """Put non-DeepSeek candidates first during DeepSeek peak hours.

    The free Go model leads, then muse-ember-1.1, so the swap never spends a
    paid call before the free one. The reorder is stable and never drops or
    adds a candidate; all other specs keep their relative order.
    """

    agents = tuple(agents)
    if not is_peak_hours(env, now=now):
        return agents
    free = tuple(spec for spec in agents if _is_free_go(spec))
    ember = tuple(spec for spec in agents if _is_ember(spec))
    rest = tuple(spec for spec in agents if not (_is_free_go(spec) or _is_ember(spec)))
    return free + ember + rest
