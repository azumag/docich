"""Viewer-selected focus state for the AI civilization observer (docich#1705).

The Twitch mirror writes only explicit bounded commands into one latest-wins
JSON state file.  The observer resolves that state against the passive snapshot
at preflight time; chat text is never interpolated into prompts or stored as an
unbounded event log.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import stat
import tempfile

from .game_switch import atomic_write_json

STATE_FILENAME = "ai_civ_viewer_focus.json"
SEEN_FILENAME = "ai_civ_viewer_focus.seen"
LOCK_FILENAME = "ai_civ_viewer_focus.lock"
MAX_STATE_BYTES = 4096
MAX_SEEN_BYTES = 160 * 1024
MAX_QUERY_CHARS = 80
MAX_MSG_ID_CHARS = 128
MAX_AGENT_ID_CHARS = 128
MAX_DISPLAY_NAME_CHARS = 80
MAX_UPDATED_AT_CHARS = 40
SEEN_KEEP = 256
SEEN_COMPACT_AT = 1024

_DIRECTION_ALIASES = {
    "e": "east", "east": "east", "東": "east",
    "ne": "northEast", "northeast": "northEast", "北東": "northEast",
    "nw": "northWest", "northwest": "northWest", "北西": "northWest",
    "w": "west", "west": "west", "西": "west",
    "sw": "southWest", "southwest": "southWest", "南西": "southWest",
    "se": "southEast", "southeast": "southEast", "南東": "southEast",
}


class ViewerFocusError(RuntimeError):
    """A fixed, non-sensitive viewer-focus write failure."""


def _clean_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.strip().split())
    if len(text) > limit or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return ""
    return text


def parse_focus_command(text) -> dict | None:
    """Parse one explicit viewer command; ordinary chat returns ``None``.

    Supported forms are deliberately small and fixed:
    ``!civ focus <query>``, ``!文明注目 <query>``, ``!civ clear`` and
    ``!文明解除``.  The query is data, never a template or instruction.
    """
    if not isinstance(text, str):
        return None
    normalized = " ".join(text.strip().split())
    if not normalized or len(normalized) > 200:
        return None
    lowered = normalized.casefold()
    if lowered == "!civ clear" or normalized == "!文明解除":
        return {"action": "clear"}

    query = ""
    parts = normalized.split(maxsplit=2)
    if len(parts) == 3 and parts[0].casefold() == "!civ" and parts[1].casefold() in {"focus", "watch"}:
        query = parts[2]
    elif normalized.startswith("!文明注目"):
        query = normalized[len("!文明注目"):].strip()
    if not query:
        return None
    query = _clean_text(query, MAX_QUERY_CHARS)
    if not query:
        return None
    return {"action": "focus", "query": query}


def validate_focus_request(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    allowed = {"schemaVersion", "action", "updatedAt", "query"}
    if value.get("schemaVersion") != 1 or not set(value) <= allowed:
        return None
    action = value.get("action")
    if action not in {"focus", "clear"}:
        return None
    updated_at = value.get("updatedAt")
    if not isinstance(updated_at, str) or not 1 <= len(updated_at) <= MAX_UPDATED_AT_CHARS:
        return None
    result = {"schemaVersion": 1, "action": action, "updatedAt": updated_at}
    if action == "focus":
        query = _clean_text(value.get("query"), MAX_QUERY_CHARS)
        if not query:
            return None
        result["query"] = query
    elif "query" in value:
        return None
    return result


def focus_state_path(state_dir) -> Path:
    return Path(state_dir) / STATE_FILENAME


def _bounded_regular_file_size(path: Path, maximum: int) -> int | None:
    """Return a regular file size, rejecting links and oversized state."""

    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
        raise OSError("viewer focus file is not a bounded regular file")
    return info.st_size


def _read_bounded_text(path: Path, maximum: int) -> str | None:
    """Read a small regular file without following a symlink at open time."""

    if _bounded_regular_file_size(path, maximum) is None:
        return None
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, os.O_RDONLY | nofollow)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise OSError("viewer focus file is not a bounded regular file")
        chunks = []
        remaining = maximum + 1
        while remaining > 0:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
        if len(payload) > maximum:
            raise OSError("viewer focus file exceeds its size bound")
        return payload.decode("utf-8")
    finally:
        os.close(fd)


def load_focus_request(state_dir) -> dict | None:
    """Load the latest request, treating unreadable/corrupt input as absent."""
    try:
        import json

        text = _read_bounded_text(focus_state_path(state_dir), MAX_STATE_BYTES)
        if text is None:
            return None
        value = json.loads(text)
    except (OSError, UnicodeError, ValueError):
        return None
    return validate_focus_request(value)


def _read_seen(path: Path) -> list[str]:
    text = _read_bounded_text(path, MAX_SEEN_BYTES)
    if text is None:
        return []
    return [line for line in text.splitlines() if line]


def _fsync_directory(path: Path) -> None:
    dir_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _seen_append(path: Path, msg_id: str) -> None:
    ids = _read_seen(path)
    if msg_id in ids:
        return
    ids.append(msg_id)
    if len(ids) > SEEN_COMPACT_AT:
        ids = ids[-SEEN_KEEP:]
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
        tmp = Path(tmp_name)
        try:
            payload = ("\n".join(ids) + "\n").encode("utf-8")
            written = os.write(fd, payload)
            if written != len(payload):
                raise OSError("short viewer focus seen compaction write")
            os.fsync(fd)
            os.close(fd)
            fd = -1
            os.replace(tmp, path)
            _fsync_directory(path)
        finally:
            if fd >= 0:
                os.close(fd)
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
        return
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | nofollow, 0o600)
    try:
        original_size = os.fstat(fd).st_size
        try:
            encoded = (msg_id + "\n").encode("utf-8")
            if original_size + len(encoded) > MAX_SEEN_BYTES:
                raise OSError("viewer focus seen file exceeds its size bound")
            written = os.write(fd, encoded)
            if written != len(encoded):
                raise OSError("short viewer focus seen write")
            os.fsync(fd)
        except OSError:
            os.ftruncate(fd, original_size)
            os.fsync(fd)
            raise
    finally:
        os.close(fd)


@contextmanager
def _focus_state_lock(state_dir: Path):
    """Serialize duplicate checks, state writes, and seen-file compaction."""

    nofollow = getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(state_dir / LOCK_FILENAME, os.O_RDWR | os.O_CREAT | nofollow, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def update_focus_from_chat(state_dir, *, text, msg_id=None, now=None) -> dict:
    """Apply one chat line to the latest-wins focus state.

    Ordinary chat is ignored.  Explicit commands are idempotent state updates;
    Twitch message ids are still deduplicated so IRC redelivery cannot make an
    old command overwrite a newer one.
    """
    parsed = parse_focus_command(text)
    if parsed is None:
        return {"status": "ignored"}
    msg_id = _clean_text(msg_id, MAX_MSG_ID_CHARS)
    state_dir = Path(state_dir)
    seen = state_dir / SEEN_FILENAME
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        with _focus_state_lock(state_dir):
            if msg_id and msg_id in _read_seen(seen):
                return {"status": "duplicate"}
            timestamp = now or datetime.now(timezone.utc).isoformat(timespec="seconds")
            payload = {
                "schemaVersion": 1,
                "action": parsed["action"],
                "updatedAt": str(timestamp)[:MAX_UPDATED_AT_CHARS],
            }
            if parsed["action"] == "focus":
                payload["query"] = parsed["query"]
            if validate_focus_request(payload) is None:
                return {"status": "invalid"}
            atomic_write_json(focus_state_path(state_dir), payload)
            # Mark redelivery only after the latest-wins state is durable.  A
            # crash before this point may reapply the same idempotent command;
            # marking it first could instead drop that command permanently.
            if msg_id:
                _seen_append(seen, msg_id)
    except (OSError, UnicodeError) as exc:
        raise ViewerFocusError("viewer focus update failed") from exc
    return {"status": "updated", "action": parsed["action"]}


def _clip_display(value, limit=32) -> str:
    if not isinstance(value, str):
        return "不明"
    text = " ".join(value.strip().split())
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return "不明"
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text or "不明"


def _living_agent_entries(snapshot: dict) -> list[dict]:
    agents = snapshot.get("agents") if isinstance(snapshot, dict) else None
    if not isinstance(agents, list):
        return []
    entries = []
    for agent in agents:
        if not isinstance(agent, dict):
            continue
        hp = agent.get("hp")
        agent_id = agent.get("id")
        if (type(hp) is not int or isinstance(hp, bool) or hp <= 0
                or not isinstance(agent_id, str)
                or not 1 <= len(agent_id) <= MAX_AGENT_ID_CHARS):
            continue
        entry = {"id": agent_id}
        name = agent.get("name")
        if isinstance(name, str) and 1 <= len(name) <= MAX_DISPLAY_NAME_CHARS:
            entry["displayName"] = name
        entries.append(entry)
    return entries


def _region_population(snapshot: dict) -> int:
    return len(_living_agent_entries(snapshot))


def _region_candidates(observation: dict) -> list[dict]:
    snapshot = observation.get("snapshot") if isinstance(observation, dict) else None
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("regionId"), str):
        return []
    candidates = [{
        "regionId": snapshot["regionId"],
        "direction": "center",
        "population": _region_population(snapshot),
    }]
    halo = observation.get("halo") if isinstance(observation.get("halo"), dict) else None
    neighbors = halo.get("neighbors") if isinstance(halo, dict) else None
    if isinstance(neighbors, list):
        for neighbor in neighbors:
            if not isinstance(neighbor, dict):
                continue
            region_id = neighbor.get("regionId")
            direction = neighbor.get("direction")
            neighbor_snapshot = neighbor.get("snapshot")
            if (isinstance(region_id, str) and isinstance(direction, str)
                    and isinstance(neighbor_snapshot, dict)):
                candidates.append({
                    "regionId": region_id,
                    "direction": direction,
                    "population": _region_population(neighbor_snapshot),
                })
    return candidates


def resolve_focus_request(request: dict | None, observation: dict) -> dict:
    """Resolve the latest viewer request against one passive observation.

    The result is display-safe and intentionally small.  ``agentId`` is present
    only when exactly one living center-region agent matches the query.
    """
    valid = validate_focus_request(request)
    if valid is None:
        return {"kind": "none", "status": "none", "line": None}
    if valid["action"] == "clear":
        return {"kind": "none", "status": "cleared", "line": "視聴者注目指定は解除済み。"}

    query = valid["query"]
    folded = query.casefold()
    snapshot = observation.get("snapshot") if isinstance(observation, dict) else None
    agents = _living_agent_entries(snapshot if isinstance(snapshot, dict) else {})

    exact = []
    suffix = []
    for agent in agents:
        keys = [agent["id"].casefold()]
        if "displayName" in agent:
            keys.append(agent["displayName"].casefold())
        if folded in keys:
            exact.append(agent)
        elif len(folded) >= 4 and agent["id"].casefold().endswith(folded):
            suffix.append(agent)
    matches = exact or suffix
    if len(matches) == 1:
        agent = matches[0]
        label = _clip_display(agent.get("displayName") or agent["id"])
        return {
            "kind": "agent",
            "status": "matched",
            "agentId": agent["id"],
            "line": f"視聴者注目個体: {label}（視聴者指定に一致）",
        }
    if len(matches) > 1:
        return {
            "kind": "none",
            "status": "ambiguous",
            "line": "視聴者指定は複数個体に一致するため未適用。",
        }

    region_matches = []
    direction = _DIRECTION_ALIASES.get(folded)
    for candidate in _region_candidates(observation):
        if candidate["regionId"].casefold() == folded:
            region_matches.append(candidate)
        elif candidate["direction"] == "center" and folded in {"center", "中心", "中央"}:
            region_matches.append(candidate)
        elif direction is not None and candidate["direction"] == direction:
            region_matches.append(candidate)
    unique = []
    seen_regions = set()
    for candidate in region_matches:
        key = (candidate["regionId"], candidate["direction"])
        if key not in seen_regions:
            seen_regions.add(key)
            unique.append(candidate)
    if len(unique) == 1:
        candidate = unique[0]
        direction_label = "中心" if candidate["direction"] == "center" else candidate["direction"]
        return {
            "kind": "region",
            "status": "matched",
            "regionId": candidate["regionId"],
            "direction": candidate["direction"],
            "population": candidate["population"],
            "line": (
                f"視聴者注目地域: {_clip_display(candidate['regionId'], 32)}"
                f"（{direction_label}、人口{candidate['population']}体）"
            ),
        }
    if len(unique) > 1:
        return {
            "kind": "none",
            "status": "ambiguous",
            "line": "視聴者指定は複数地域に一致するため未適用。",
        }
    return {
        "kind": "none",
        "status": "not_found",
        "line": "視聴者指定の対象は今回の公開snapshotでは未一致。",
    }
