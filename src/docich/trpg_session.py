"""One generation-owned TRPG session, driven only by its corner manager."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
import tomllib

from . import trpg_corner as core, trpg_narration as narration
from .game_switch import atomic_write_json
from .naming import runtime_directory
from .trading.soren_output import resolve_soren_root

SESSION_FILE = "trpg_session.json"
MAX_BYTES = 2 * 1024 * 1024
READ_BYTES = 64 * 1024
MAX_LINES = 128
HOLD_SECONDS = {"SCENE": core.SCENE_MIN_SECONDS, "RESOLVE": core.RESOLVE_SECONDS,
                "REVEAL": core.REVEAL_MIN_SECONDS}
# A ballot must not open (and the answer must not disappear) while its
# narration is still queued or being spoken; the wait itself is bounded.
NARRATED_MAX_SECONDS = {"SCENE": core.SCENE_MAX_SECONDS, "REVEAL": core.REVEAL_MAX_SECONDS}
MAX_CHAT_FILES = 9
MAX_MESSAGE_IDS = 512
MAX_BALLOT_IDS = 256
TERMINAL = {"END", "FAILED", "TIMEOUT"}
IDENTITY_KEYS = ("game", "runtime_id", "generation", "lease_id")
# The shared audio sink refuses a fence whose lifetime exceeds 120 seconds;
# a queued line may only start while that window is open.
FENCE_LIFETIME_S = 120


def settings(g):
    raw = tomllib.loads(Path(g.config_path).read_text(encoding="utf-8"))
    section = raw.get("trpg_corner", {})
    if not isinstance(section, dict):
        raise core.TrpgCornerError("invalid trpg settings")
    resolved = dict(section)
    if "generation_agents" in resolved:
        from .llm.policy import resolve_toml_chain

        try:
            resolved["generation_agents"] = resolve_toml_chain(raw, resolved["generation_agents"])
        except ValueError as exc:
            raise core.TrpgCornerError("invalid trpg generation_agents") from exc
    return resolved


def scenario(g):
    """Return a cheap preflight story or an explicitly configured static story.

    Production no longer needs a human-authored ``scenario_file``.  When that
    key is absent, eligibility/preflight use a deterministic preview only; the
    real per-slot scenario is generated exactly once by :func:`prepare` after
    GameSwitch has assigned a concrete runtime identity.
    """

    config = settings(g)
    if "scenario_file" not in config:
        from .trpg_generation import preview_scenario
        return preview_scenario(config)
    name = config.get("scenario_file")
    if not isinstance(name, str) or not name.strip():
        raise core.TrpgCornerError("trpg scenario_file must be a non-empty string")
    path = Path(name)
    if not path.is_absolute():
        path = Path(g.repo_root) / path
    if path.stat().st_size > core.MAX_BYTES:
        raise core.TrpgCornerError("trpg scenario is too large")
    return core.validate_scenario(json.loads(path.read_text(encoding="utf-8")))


def chat_path(g):
    name = settings(g).get("chat_file")
    if name is None:
        return resolve_soren_root(g) / "tmp/.twitch_chat/raw.log"
    if not isinstance(name, str) or not name:
        raise core.TrpgCornerError("invalid trpg chat_file")
    path = Path(name)
    return path if path.is_absolute() else Path(g.repo_root) / path


def iso(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat()


def identity(spec):
    return {key: getattr(spec, key) for key in IDENTITY_KEYS}


def _open_chat_files(path):
    """Open the chat log and its rotated snapshots, oldest first.

    ``twitch_chat.sh fetch`` renames ``raw.log`` to ``.raw_fetch.<pid>`` every
    poll and deletes that snapshot on the *next* fetch. Reading only ``raw.log``
    therefore loses every ballot the comment worker reaches first. The mirrored
    ``pending.log`` stream is no substitute: it drops a repeated line such as a
    second ``!2`` for 15 minutes.
    """
    streams = []
    try:
        streams.append(path.open("rb"))  # before listing, so a rename is seen twice, not missed
    except FileNotFoundError:
        pass
    snapshots = []
    for snapshot in path.parent.glob(".raw_fetch.*"):
        if snapshot.suffix == ".pos":
            continue
        try:
            snapshots.append((snapshot.stat().st_mtime_ns, snapshot))
        except OSError:
            continue
    for _, snapshot in sorted(snapshots, key=lambda item: item[0])[-(MAX_CHAT_FILES - 1):]:
        try:
            streams.append(snapshot.open("rb"))
        except OSError:
            continue
    seen, unique = set(), []
    for stream in streams:
        inode = os.fstat(stream.fileno()).st_ino
        if inode in seen:
            stream.close()
            continue
        seen.add(inode)
        unique.append(stream)
    # the live log (first, when it exists) is the newest one
    unique.sort(key=lambda stream: (stream.name == str(path), os.fstat(stream.fileno()).st_mtime_ns))
    return unique


def _head(stream):
    """Fingerprint of the first line; inode numbers are reused after deletion."""
    stream.seek(0)
    raw = stream.read(4096)
    newline = raw.find(b"\n")
    if newline < 0 and len(raw) < 4096:
        return ""
    return hashlib.sha256(raw if newline < 0 else raw[:newline]).hexdigest()[:16]


def _match(entries, inode, head, size):
    for entry in entries:
        if (entry["inode"] == inode and entry["head"] in ("", head)
                and entry["offset"] <= size):
            return entry
    return None


def cursor_at_end(g):
    files = []
    for stream in _open_chat_files(chat_path(g)):
        with stream:
            size = os.fstat(stream.fileno()).st_size
            head = _head(stream)
            stream.seek(max(0, size - 1))
            files.append({"inode": os.fstat(stream.fileno()).st_ino, "head": head, "offset": size,
                          "discard": bool(size and stream.read(1) != b"\n")})
    return {"files": files}


def prepare(g, spec, *, now=None):
    # Materialization prepares a view, not a running clock or an open ballot.
    # A generated scenario is bound to this runtime once and persisted in the
    # session; rollback/restoration therefore never regenerates a different one.
    config = settings(g)
    if "scenario_file" in config:
        story = scenario(g)
        from .trpg_generation import scenario_hash
        scenario_meta = {
            "schema": 1,
            "source": "scenario_file",
            "status": "static",
            "failure": "",
            "runtime_id": spec.runtime_id,
            "generation": spec.generation,
            "scenario_sha256": scenario_hash(story),
        }
    else:
        from .trpg_generation import generate_scenario
        story, scenario_meta = generate_scenario(g, spec, config)
    bound = identity(spec)
    data = {"schema": 1, **bound, "state": core.new_state(), "scenario": story,
            "scenario_meta": scenario_meta,
            "phase_at": None, "activated_at": None, "cursor": cursor_at_end(g),
            "announced": None, "intro_sent": False, "recorded": False, "polls": {},
            "view_identity": bound, "owners": [bound], "owner_request_id": None}
    atomic_write_json(spec.runtime_dir / SESSION_FILE, data)
    return data


def load(path, expected, *, view=False, related=False):
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise core.TrpgCornerError("trpg session is too large")
    data = json.loads(path.read_text(encoding="utf-8"))
    binding = data.get("view_identity") if view and isinstance(data, dict) else data
    same_runtime = isinstance(data, dict) and all(
        data.get(key) == expected.get(key) for key in IDENTITY_KEYS[:-1])
    if related and same_runtime and expected in data.get("owners", []):
        binding = expected
    if (not isinstance(data, dict) or data.get("schema") != 1
            or not isinstance(binding, dict)
            or any(binding.get(key) != expected.get(key) for key in IDENTITY_KEYS)
            or view and (not same_runtime or
                         {key: data.get(key) for key in IDENTITY_KEYS} not in data.get("owners", []))
            or type(data.get("generation")) is not int
            or not isinstance(data.get("state"), dict)
            or data["state"].get("phase") not in core.PHASE_SET):
        raise core.TrpgCornerError("trpg session identity is invalid")
    return data


def restore(g, spec, previous, *, live=False):
    """Rebind only the coordinator's proven previous TRPG session."""
    source = {key: previous[key] for key in IDENTITY_KEYS}
    path = runtime_directory(g.state_dir, source["runtime_id"]) / SESSION_FILE
    data = load(path, source, related=True)
    # A live server keeps its launch binding; its API reports the renewed lease.
    bound = identity(spec)
    data.update(bound)
    if bound not in data["owners"]:
        data["owners"] = (data["owners"] + [bound])[-32:]
    if not live:
        data["view_identity"] = bound
    atomic_write_json(spec.runtime_dir / SESSION_FILE, data)
    return data


def parse_chat(line):
    """Existing daemon metadata line, or the existing structured JSONL contract."""
    if len(line) > 4096:
        return None
    if line.startswith("{"):
        try:
            row = json.loads(line)
        except ValueError:
            return None
        if not isinstance(row, dict):
            return None
        uid, text = row.get("user_id"), row.get("text")
    else:
        fields = line.split("\t", 5)
        if len(fields) != 6 or not fields[1].startswith("user-id="):
            return None
        uid = fields[1][8:]
        if not uid.isascii() or not uid.isdecimal() or "self" in fields[4].removeprefix("flags=").split(","):
            return None
        _, separator, text = fields[5].partition(": ")
        if not separator:
            return None
    if (not isinstance(uid, str) or not 1 <= len(uid) <= core.MAX_USER_ID
            or not isinstance(text, str) or len(text) > 1024):
        return None
    return uid, text


def message_id(line):
    """The provider message id of one chat line, or an empty string."""
    if line.startswith("{"):
        try:
            value = json.loads(line).get("id")
        except (ValueError, AttributeError):
            return ""
    else:
        field = line.split("\t", 1)[0]
        value = field[3:] if field.startswith("id=") else ""
    return value if isinstance(value, str) and 1 <= len(value) <= 128 else ""


# --- Native Twitch choice polls --------------------------------------------

MAX_POLL_RECORDS = 64
POLL_QUESTION = "TRPG: 次の行動は？"
POLL_MIN_DURATION_S = 15
POLL_MAX_DURATION_S = 1800
POLL_CHOICE_LIMIT = 25
POLL_STATUS_MAX_ATTEMPTS = 3
_POLL_RETRY = object()


def default_poll_client_factory(g):
    from .mystery_api import configured_poll_client

    return configured_poll_client(g)


def _polls(data):
    polls = data.get("polls")
    if not isinstance(polls, dict):
        polls = {}
        data["polls"] = polls
    while len(polls) > MAX_POLL_RECORDS:
        polls.pop(next(iter(polls)))
    return polls


def _choice_poll_key(data):
    state = data["state"]
    raw = f"{state.get('scene_id')}:{data.get('phase_at')}"
    return "choice-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _choice_poll_record(data):
    if data["state"].get("phase") != "CHOICE":
        return None
    record = _polls(data).get(_choice_poll_key(data))
    return record if isinstance(record, dict) else None


def _choice_poll_active(data):
    record = _choice_poll_record(data)
    return isinstance(record, dict) and isinstance(record.get("id"), str) and bool(record["id"])


def _poll_choice_labels(choices):
    labels = []
    for index, choice in enumerate(choices, 1):
        compact = " ".join(choice.split())
        prefix = f"{index}. "
        room = POLL_CHOICE_LIMIT - len(prefix)
        if len(compact) > room:
            compact = compact[:max(0, room - 1)] + "…"
        labels.append(prefix + compact)
    return labels


def _poll_client(g, factory):
    if factory is None:
        return None, "disabled"
    try:
        client, reason = factory(g)
    except Exception:
        return None, "unavailable"
    if client is None:
        return None, reason if isinstance(reason, str) and reason else "unavailable"
    return client, None


def _valid_poll_counts(counts, choice_count):
    if not isinstance(counts, list) or len(counts) != choice_count:
        return False
    total = 0
    for value in counts:
        if isinstance(value, bool) or type(value) is not int or value < 0:
            return False
        total += value
        if value > core.MAX_PARTICIPANTS or total > core.MAX_PARTICIPANTS:
            return False
    return True


def _ensure_choice_poll(g, data, now, path, factory):
    """Create at most one native poll for the currently open choice window."""
    state = data["state"]
    if state.get("phase") != "CHOICE":
        return None
    key = _choice_poll_key(data)
    polls = _polls(data)
    record = polls.get(key)
    if isinstance(record, dict) and (record.get("id") or record.get("create_attempted")):
        return record if record.get("id") else None
    scene = next(s for s in state["scenario"]["scenes"] if s["id"] == state["scene_id"])
    choices = scene["choices"]
    record = {"create_attempted": True, "created_at": now}
    if not 2 <= len(choices) <= 5:
        record["error"] = "unsupported"
    else:
        client, reason = _poll_client(g, factory)
        if client is None:
            record["error"] = reason[:32]
        else:
            duration = state.get("vote_window_seconds")
            if type(duration) is not int:
                duration = core.MAX_VOTE_WINDOW_DEFAULT
            # Viewers see the countdown late, so the poll outlives it.
            duration += core.CLOSE_GRACE_SECONDS
            duration = max(POLL_MIN_DURATION_S, min(POLL_MAX_DURATION_S, duration))
            try:
                rows = client.create(POLL_QUESTION, _poll_choice_labels(choices), duration)
                row = rows[0] if rows else None
            except Exception:
                row = None
                record["error"] = "create_failed"
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
                record.update(id=row["id"], status=row.get("status", "ACTIVE"))
                record.pop("error", None)
            elif "error" not in record:
                record["error"] = "invalid_response"
    polls[key] = record
    # Persist immediately after creation so a manager restart cannot create a
    # duplicate Twitch poll for the same choice window.
    atomic_write_json(path, data)
    return record if record.get("id") else None


def _poll_status_retry(record, error):
    attempts = record.get("status_attempts", 0)
    if isinstance(attempts, bool) or type(attempts) is not int or attempts < 0:
        attempts = 0
    attempts += 1
    record["status_attempts"] = attempts
    if attempts < POLL_STATUS_MAX_ATTEMPTS:
        return _POLL_RETRY
    record["error"] = error
    return None


def _finish_choice_poll(g, data, now, factory):
    """Read aggregate counts for this window's poll, or None for chat fallback."""
    state = data["state"]
    record = _choice_poll_record(data)
    if not isinstance(record, dict) or not isinstance(record.get("id"), str):
        return None
    scene = next(s for s in state["scenario"]["scenes"] if s["id"] == state["scene_id"])
    client, _reason = _poll_client(g, factory)
    if client is None:
        return _poll_status_retry(record, "unavailable")
    try:
        rows = client.list(record["id"])
    except Exception:
        return _poll_status_retry(record, "status_failed")
    row = next((item for item in rows if item.get("id") == record["id"]), None)
    if row is None:
        return _poll_status_retry(record, "missing")
    from .mystery_api import poll_choice_votes

    counts = poll_choice_votes(row)
    if not _valid_poll_counts(counts, len(scene["choices"])):
        record["error"] = "invalid_response"
        return None
    record.update(status=row.get("status", "unknown"), counts=counts, finished_at=now)
    record.pop("error", None)
    return counts


def _remember(data, key, value, limit):
    values = data.get(key)
    values = values if isinstance(values, list) else []
    data[key] = (values + [value])[-limit:]


def _apply_line(data, line, now, *, needs_id):
    parsed = parse_chat(line)
    if not parsed:
        return
    ident = message_id(line)
    if ident:
        if ident in data.get("chat_ids", []):
            return
        _remember(data, "chat_ids", ident, MAX_MESSAGE_IDS)
    elif needs_id:
        # A log that replaced a known one may repeat old rows; without an id a
        # stale ballot cannot be told from a fresh one.
        return
    try:
        applied = core.observe_chat(data["state"], *parsed, now=iso(now))
    except core.TrpgCornerError:
        return
    if applied != "ignored" and ident:
        # The comment worker reads these ids to avoid replying to a ballot.
        _remember(data, "ballot_ids", ident, MAX_BALLOT_IDS)


def consume(g, data, now, *, through=None):
    """Apply new chat rows; with ``through``, only rows before that boundary.

    Returns True once everything up to the boundary (or the current end) has
    been read.
    """
    if not isinstance(data["cursor"].get("files"), list):
        data["cursor"] = cursor_at_end(g)  # session written by an older version
    if through is not None and not isinstance(through.get("files"), list):
        through = None  # its close boundary is in the old format too
    known = data["cursor"]["files"]
    had_log = bool(known)
    current, drained = [], True
    for stream in _open_chat_files(chat_path(g)):
        with stream:
            stat = os.fstat(stream.fileno())
            head = _head(stream)
            entry = _match(known, stat.st_ino, head, stat.st_size)
            if entry is None:
                entry = {"inode": stat.st_ino, "head": head, "offset": 0, "discard": False}
                if had_log:
                    entry["needs_id"] = True
            entry["head"] = head
            current.append(entry)
            limit = stat.st_size
            if through is not None:
                boundary = _match(through["files"], stat.st_ino, head, stat.st_size)
                if boundary is None:
                    continue  # this log appeared after the window closed
                limit = boundary["offset"]
            drained = _consume_file(stream, entry, limit, data, now,
                                    closing=through is not None) and drained
    data["cursor"] = {"files": current}
    return drained


def _consume_file(stream, entry, limit, data, now, *, closing):
    if entry["offset"] >= limit:
        return True
    stream.seek(entry["offset"])
    raw = stream.read(min(READ_BYTES, limit - entry["offset"]))
    newline = raw.find(b"\n")
    read_end = entry["offset"] + len(raw)
    if entry["discard"]:
        entry["offset"] += len(raw) if newline < 0 else newline + 1
        entry["discard"] = newline < 0
        return entry["offset"] >= limit
    complete = raw.split(b"\n")[:-1][:MAX_LINES]
    if not complete and len(raw) == READ_BYTES:
        entry.update(offset=entry["offset"] + len(raw), discard=True)
        return entry["offset"] >= limit
    for line in complete:
        _apply_line(data, line.decode("utf-8", errors="replace"), now,
                    needs_id=bool(entry.get("needs_id")))
        entry["offset"] += len(line) + 1
    if closing and read_end == limit and len(complete) < MAX_LINES:
        # An unterminated message at the close boundary is not a complete vote.
        entry["offset"] = limit
    return entry["offset"] >= limit


def public(data, *, now=None):
    state = data["state"]
    story = state.get("scenario") or data["scenario"]
    scene = next(s for s in story["scenes"] if s["id"] == (state["scene_id"] or story["first_scene"]))
    phase = state["phase"]
    window = (state.get("vote_window_seconds") if phase == "CHOICE" else
              story["climax"]["window_seconds"] if phase == "CLIMAX" else 0)
    remaining = max(0, int((data["phase_at"] or 0) + (window or 0) - (time.time() if now is None else now)))
    tally = state.get("tally") if isinstance(state.get("tally"), dict) else {}
    votes = {}
    for i in range(1, len(scene["choices"]) + 1):
        value = tally.get(str(i))
        if isinstance(value, bool) or type(value) is not int or value < 0:
            value = len(state["votes"].get(str(i), []))
        votes[str(i)] = value
    poll_record = _choice_poll_record(data)
    poll_error = poll_record.get("error", "") if isinstance(poll_record, dict) else ""
    suspects = (story.get("climax") or {}).get("suspects", [])
    guesses = {str(i): 0 for i in range(1, len(suspects) + 1)}
    for accusation in state["accusations"].values():
        if accusation.get("suspect") in suspects:
            guesses[str(suspects.index(accusation["suspect"]) + 1)] += 1
    out = {"ok": True, **{key: data[key] for key in IDENTITY_KEYS}, "phase": phase,
           "title": story["title"], "scene_text": scene["text"] if phase != "IDLE" else "",
           "choices": scene["choices"], "votes": votes,
           "poll_active": _choice_poll_active(data), "poll_error": poll_error,
           "suspects": suspects, "guesses": guesses,
           "participants": len(set(state["vote_order"]) | set(state["accusations"])),
           "accusations": len(state["accusations"]), "remaining_seconds": remaining}
    if phase in {"REVEAL", "END"}:
        result = state.get("climax_result") or {}
        out["answer"] = result.get("answer", "")
        out["trick"] = result.get("trick", "")
        out["correct_count"] = result.get("correct_count", 0)
    return out


def announce(g, data, audio_enabled, path):
    state = data["state"]
    if state["phase"] in TERMINAL:
        return
    mark = [state["phase"], state["scene_id"], data["phase_at"]]
    if data["announced"] == mark:
        return
    intro = not data["intro_sent"]
    data.update(announced=mark, intro_sent=True)
    atomic_write_json(path, data)  # do not replay speech after a manager restart
    view = public(data)
    texts = {"SCENE": ("scene", narration.scene_text(state["scene_id"], view["scene_text"])),
             "CHOICE": ("choice", narration.choice_text(native_poll=view["poll_active"])),
             "CLIMAX": ("accusation", narration.accusation_text(view["suspects"])),
             "REVEAL": ("reveal", narration.reveal_text(view.get("answer", ""), view.get("trick", ""), ""))}
    messages = ([("intro", narration.intro_text())] if intro else [])
    if state["phase"] in texts:
        messages.append(texts[state["phase"]])
    # Bind the line to this run so a stopped or superseded run is never
    # spoken, and scope the same-text suppression to this run+phase so a
    # legitimate repeat in a later scene or a later run is still spoken.
    identity = {k: data.get(k) for k in IDENTITY_KEYS}
    fence = {**identity, "expires_at": time.time() + FENCE_LIFETIME_S}
    scope = f"trpg:{data['runtime_id']}:{data['generation']}:{state['phase']}:{data['phase_at']}"
    for kind, text in messages:
        narration.publish(g, kind=kind, title=narration.TITLE, overlay_body=text,
                          speech_text=text, request_id=f"{data['runtime_id']}:{data['phase_at']}",
                          audio_enabled=audio_enabled, runtime_fence=fence,
                          dedup_scope=scope)


def _next_scene_without_votes(state):
    """Nobody voted: the host takes the first choice instead of ending the story."""
    if core.winning_choice(state) is not None:
        return None  # the core follows the winning choice itself
    scene = next(s for s in state["scenario"]["scenes"] if s["id"] == state["scene_id"])
    return scene["next"].get("1")


def tick(g, path, expected, *, audio_enabled=False, now=None, stop_reason=None,
         owner_request_id=None, poll_client_factory=None):
    now = time.time() if now is None else now
    data = load(path, expected)
    state = data["state"]
    if owner_request_id is not None:
        if data["owner_request_id"] not in (None, owner_request_id):
            raise core.TrpgCornerError("trpg session request owner mismatch")
        data["owner_request_id"] = owner_request_id
    just_activated = state["phase"] == "IDLE"
    if just_activated:
        core.start(state, data["scenario"], now=iso(now))
        data.update(activated_at=now, phase_at=now, cursor=cursor_at_end(g))
    phase = state["phase"]
    if stop_reason and phase not in TERMINAL:
        if stop_reason == "duration":
            core.timeout(state, now=iso(now))
        else:
            core.fail(state, "manual-stop", now=iso(now))
    elif phase not in TERMINAL and not just_activated:
        delay = (state["vote_window_seconds"] if phase == "CHOICE" else
                 state["scenario"]["climax"]["window_seconds"] if phase == "CLIMAX" else
                 HOLD_SECONDS.get(phase, 0))
        if phase in {"CHOICE", "CLIMAX"}:
            delay += core.CLOSE_GRACE_SECONDS
        elapsed = now - data["phase_at"]
        due = elapsed >= delay
        if due and audio_enabled and elapsed < NARRATED_MAX_SECONDS.get(phase, 0):
            due = not narration.pending(g)
        drained = True
        if phase in {"CHOICE", "CLIMAX"}:
            if due and "closing" not in data:
                # raw.log has no receive timestamps. The first deadline poll
                # freezes a byte cutoff; later appends cannot extend it.
                data["closing"] = cursor_at_end(g)
            drained = consume(g, data, now, through=data.get("closing"))
        if due and drained:
            advance = True
            poll_counts = None
            if phase == "CHOICE":
                poll_counts = _finish_choice_poll(g, data, now, poll_client_factory)
                advance = poll_counts is not _POLL_RETRY
            if advance:
                if phase == "SCENE":
                    core.open_choice(state, now=iso(now))
                elif phase == "CHOICE":
                    core.close_choice(state, now=iso(now), poll_counts=poll_counts)
                elif phase == "RESOLVE":
                    core.advance_scene(state, _next_scene_without_votes(state), now=iso(now))
                    if state["phase"] == "END":
                        core.finish(state, now=iso(now))
                elif phase == "CLIMAX":
                    core.close_climax(state, now=iso(now))
                elif phase == "REVEAL":
                    core.finish(state, now=iso(now))
                data["phase_at"] = now
                data.pop("closing", None)
                if state["phase"] in {"CHOICE", "CLIMAX"}:
                    # New windows start strictly after this observed byte boundary.
                    data["cursor"] = cursor_at_end(g)
    if state["phase"] == "CHOICE":
        _ensure_choice_poll(g, data, now, path, poll_client_factory)
    announce(g, data, audio_enabled, path)
    if state["phase"] in TERMINAL and not data["recorded"]:
        def record():
            directory = Path(g.state_dir) / "trpg"
            ledger_path = directory / core.LEDGER_FILE
            ledger = core.load_ledger(ledger_path)
            core.record_run(ledger, state, outcome="aborted" if stop_reason == "manual" else None)
            core.save_ledger(ledger_path, ledger)
        core.with_lock(Path(g.state_dir) / "trpg", record)
        data["recorded"] = True
    atomic_write_json(path, data)
    return state["phase"] in TERMINAL
