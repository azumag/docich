"""Offline ledger for the 連続視聴ランキング corner.

Twitch's IRC ``USERNOTICE`` watch-streak milestones are already written into
the chat stream by ``twitch_chat_daemon.sh`` as::

    [視聴記録] <display-name>: <N>連続視聴を達成しました

The chat worker hands those lines to :func:`record_lines`; this module keeps
one bounded, atomically replaced JSON ledger under the docich state directory.
The broadcast view reads the same ledger read-only. No Twitch I/O, shell
execution, or credentials live here.

The owner supplied one initial entry (``nimdavirus`` = 50) on 2026-12-23. It
is merged into the ledger whenever that viewer has no recorded observation yet,
so an existing real record is never overwritten by the seed.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata

SCHEMA = 1
FILE = "watch_streak_leaderboard.json"
LOCK_FILE = "watch-streak-leaderboard.json.lock"
MAX_BYTES = 256 * 1024
MAX_VIEWERS = 2000
MAX_NAME_CHARS = 80
MAX_STREAK = 1_000_000
DEFAULT_LIMIT = 10
MAX_LIMIT = 50

#: 2026-12-23 オーナー指定の初期値（先程引き換えられた nimdavirus さん = 50連続視聴）。
INITIAL_ENTRIES = {"nimdavirus": 50}

_WATCH_STREAK_RE = re.compile(
    r"^\[視聴記録\]\s*(?P<name>.{1,80}?)\s*:\s*(?P<streak>[0-9][0-9,]*)\s*連続視聴を達成しました$"
)


class WatchStreakError(ValueError):
    """The watch-streak line, ledger, or request violates the fixed contract."""


def normalize_name(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = "".join(
        " " if ch.isspace() else ch
        for ch in text
        if not unicodedata.category(ch).startswith("C")
    )
    text = " ".join(text.split()).strip().lstrip("@")
    return text[:MAX_NAME_CHARS]


def name_key(value) -> str:
    return normalize_name(value).casefold()


def parse_line(line) -> tuple[str, int] | None:
    """Extract ``(display_name, streak)`` from one chat comment line.

    Pending-log envelopes put the plain comment after a tab; only that last
    field is inspected. Lines without a numeric watch-streak value (for example
    the generic ``連続視聴記録を達成しました`` form) are ignored rather than
    recorded as a guessed number.
    """
    if not isinstance(line, str):
        return None
    raw = line.rstrip("\r\n")
    if "\t" in raw:
        raw = raw.split("\t")[-1]
    text = unicodedata.normalize("NFKC", raw).strip()
    match = _WATCH_STREAK_RE.match(text)
    if match is None:
        return None
    name = normalize_name(match.group("name"))
    digits = match.group("streak").replace(",", "")
    if not name or not digits.isdigit():
        return None
    streak = int(digits)
    if not 1 <= streak <= MAX_STREAK:
        return None
    return name, streak


def new_ledger() -> dict:
    ledger = {"schema": SCHEMA, "viewers": {}}
    _merge_initial(ledger)
    return ledger


def _merge_initial(ledger: dict) -> None:
    viewers = ledger.get("viewers")
    if not isinstance(viewers, dict):
        return
    for name, streak in INITIAL_ENTRIES.items():
        display = normalize_name(name)
        key = name_key(display)
        if display and key and key not in viewers:
            viewers[key] = {"name": display, "streak": int(streak), "updated_at": 0}


def _check_entry(key, entry) -> None:
    if not isinstance(key, str) or not 1 <= len(key) <= MAX_NAME_CHARS * 2:
        raise WatchStreakError("invalid viewer key")
    if not isinstance(entry, dict) or set(entry) != {"name", "streak", "updated_at"}:
        raise WatchStreakError("invalid viewer record")
    name = entry.get("name")
    if not isinstance(name, str) or not 1 <= len(name) <= MAX_NAME_CHARS:
        raise WatchStreakError("invalid viewer name")
    if name != normalize_name(name) or key != name_key(name):
        raise WatchStreakError("viewer identity does not match its key")
    streak = entry.get("streak")
    if type(streak) is not int or isinstance(streak, bool) or not 1 <= streak <= MAX_STREAK:
        raise WatchStreakError("invalid streak")
    updated = entry.get("updated_at")
    if type(updated) is not int or isinstance(updated, bool) or updated < 0:
        raise WatchStreakError("invalid observation time")


def _check_ledger(ledger) -> None:
    if (
        not isinstance(ledger, dict)
        or set(ledger) != {"schema", "viewers"}
        or type(ledger.get("schema")) is not int
        or ledger["schema"] != SCHEMA
        or not isinstance(ledger.get("viewers"), dict)
    ):
        raise WatchStreakError("invalid watch-streak ledger")
    viewers = ledger["viewers"]
    if len(viewers) > MAX_VIEWERS:
        raise WatchStreakError("watch-streak ledger exceeds viewer limit")
    for key, entry in viewers.items():
        _check_entry(key, entry)


def _prune(ledger: dict) -> None:
    viewers = ledger["viewers"]
    if len(viewers) <= MAX_VIEWERS:
        return
    order = sorted(viewers, key=lambda key: (viewers[key]["updated_at"], key))
    for key in order[: len(viewers) - MAX_VIEWERS]:
        del viewers[key]


def record_observations(ledger: dict, observations, *, now: int | None = None) -> bool:
    """Apply ``(display_name, streak)`` observations to ``ledger`` in order.

    The newest observed value replaces the previous one for that viewer (a
    watch streak resets after a missed stream, so a lower later value is a real
    reset, not a reason to keep a stale maximum). Replaying the same line is a
    no-op. Returns True only when the ledger changed.
    """
    _check_ledger(ledger)
    stamp = int(time.time()) if now is None else now
    if type(stamp) is not int or isinstance(stamp, bool) or stamp < 0:
        raise WatchStreakError("invalid observation time")
    changed = False
    viewers = ledger["viewers"]
    # Collapse repeated observations to the final value per viewer first, so
    # replaying the same pending batch is a byte-for-byte no-op.
    final = {}
    for raw_name, raw_streak in observations:
        display = normalize_name(raw_name)
        key = name_key(display)
        if not display or not key:
            raise WatchStreakError("invalid viewer name")
        if type(raw_streak) is not int or isinstance(raw_streak, bool) or not 1 <= raw_streak <= MAX_STREAK:
            raise WatchStreakError("invalid streak")
        final[key] = (display, raw_streak)
    for key, (display, raw_streak) in final.items():
        current = viewers.get(key)
        if current is not None and current["streak"] == raw_streak and current["name"] == display:
            continue
        viewers[key] = {"name": display, "streak": raw_streak, "updated_at": stamp}
        changed = True
    if changed:
        _prune(ledger)
    return changed


def load(path) -> dict:
    path = Path(path)
    if not path.exists():
        return new_ledger()
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise WatchStreakError("ledger is not a bounded regular file")
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if isinstance(exc, WatchStreakError):
            raise
        raise WatchStreakError("ledger is unreadable") from exc
    _check_ledger(ledger)
    _merge_initial(ledger)
    return ledger


def save(path, ledger: dict) -> None:
    _merge_initial(ledger)
    _check_ledger(ledger)
    payload = (
        json.dumps(ledger, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise WatchStreakError("watch-streak ledger exceeds the byte limit")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def record_lines(state_dir, lines, *, now: int | None = None) -> int:
    """Record every valid watch-streak line in ``lines`` under the shared lock."""
    observations = []
    for line in lines:
        parsed = parse_line(line)
        if parsed is not None:
            observations.append(parsed)
    if not observations:
        return 0
    state_dir = Path(state_dir)
    lock_path = state_dir / "locks" / LOCK_FILE
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = state_dir / FILE
        ledger = load(path)
        if record_observations(ledger, observations, now=now):
            save(path, ledger)
    return len(observations)


def record_observation(state_dir, name: str, streak: int, *, now: int | None = None) -> bool:
    state_dir = Path(state_dir)
    lock_path = state_dir / "locks" / LOCK_FILE
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = state_dir / FILE
        ledger = load(path)
        changed = record_observations(ledger, [(name, streak)], now=now)
        if changed:
            save(path, ledger)
        return changed


def ranking(ledger: dict, *, limit: int = DEFAULT_LIMIT) -> list:
    _check_ledger(ledger)
    if type(limit) is not int or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise WatchStreakError("invalid ranking limit")
    entries = sorted(
        ledger["viewers"].items(),
        key=lambda item: (-item[1]["streak"], item[0]),
    )
    return [
        {"rank": index, "user_name": entry["name"], "streak": entry["streak"]}
        for index, (_key, entry) in enumerate(entries[:limit], 1)
    ]


def stats(ledger: dict) -> dict:
    _check_ledger(ledger)
    return {
        "viewers": len(ledger["viewers"]),
        "max_streak": max((entry["streak"] for entry in ledger["viewers"].values()), default=0),
    }


def board(state_dir, *, limit: int = DEFAULT_LIMIT, clock=time.time) -> dict:
    if type(limit) is not int or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise WatchStreakError("invalid ranking limit")
    ledger = load(Path(state_dir) / FILE)
    counts = stats(ledger)
    return {
        "ok": True,
        "updated_at": int(clock()),
        "viewers": counts["viewers"],
        "limit": limit,
        "ranking": ranking(ledger, limit=limit),
    }


def resolve_state_dir() -> Path:
    """Resolve the docich state directory for the chat-side recorder CLI."""
    configured = (os.environ.get("DOCICH_STATE_DIR") or "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else Path.cwd() / path
    canonical = (os.environ.get("DOCICH_GAME_SWITCH_CANONICAL_FILE") or "").strip()
    if canonical:
        path = Path(canonical).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        return path.parent
    from .soren_corner_stats import resolve_state_dir as shared_resolve

    return shared_resolve()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="docich-watch-streak")
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record-lines", help="record watch-streak lines from a comment batch file")
    record.add_argument("--state-dir", type=Path, default=None)
    record.add_argument("--file", type=Path, required=True)
    one = sub.add_parser("record", help="record one explicit watch-streak observation")
    one.add_argument("--state-dir", type=Path, default=None)
    one.add_argument("--name", required=True)
    one.add_argument("--streak", type=int, required=True)
    show = sub.add_parser("show", help="print the public board projection as JSON")
    show.add_argument("--state-dir", type=Path, default=None)
    show.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args(argv)
    state_dir = args.state_dir if args.state_dir is not None else resolve_state_dir()
    try:
        if args.command == "record-lines":
            try:
                lines = args.file.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                lines = []
            count = record_lines(state_dir, lines)
            print(json.dumps({"ok": True, "recorded": count}, ensure_ascii=False))
        elif args.command == "record":
            changed = record_observation(state_dir, args.name, args.streak)
            print(json.dumps({"ok": True, "changed": changed}, ensure_ascii=False))
        else:
            print(json.dumps(board(state_dir, limit=args.limit), ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, WatchStreakError):
        print(json.dumps({"ok": False}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
