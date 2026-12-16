#!/usr/bin/env python3
"""Bounded post-fetch git maintenance for the production checkout (docich#3344).

Each deploy/rebaseline fetch unbundles a full-history bundle into a new
non-thin pack (tens of MB per deploy) and, before this helper, nothing ever
removed them.  This is the bounded gc path and it is deliberately narrow:

- ``git prune-packed`` always removes loose objects that are already present
  in a pack (cheap and safe); additionally ``git gc`` runs when the daily
  ``min_interval_seconds`` elapsed OR when loose objects/pack count cross the
  reviewed thresholds, with a hard ``trigger_min_interval_seconds`` floor so
  a burst of operations cannot serialize repeated full repacks into the
  deploy path;
- the prune grace is a knob: every caller uses ``--prune=2.weeks.ago`` so
  recently-written objects can never be collected while a concurrent reader
  might still reference them; only the post-successful-deploy call site may
  pass ``post_deploy`` for ``--prune=now``, because immediately after a
  verified ``reset --hard`` every required object is reachable from HEAD and
  the gateway lock already serializes readers;
- each real submodule gitdir under .git/modules is maintained separately,
  with its own daily state and conservative two-week prune grace;
- on the first run it records a canary (``count-objects -v`` output and a
  bounded ``git fsck`` result) into the state file so the operator can
  compare the object store before and after gc was introduced;
- it always reports ``size-pack`` and sets ``warn_size_exceeded`` past the
  configured threshold (3 GiB in production) so growth stays visible even on
  runs where gc itself is skipped.

The verdict is a single JSON object on stdout which the gateway merges into
the operation result; every failure mode still returns a verdict because
maintenance must never wedge a deploy.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PRUNE_MODES = {"grace": "--prune=2.weeks.ago", "post_deploy": "--prune=now"}
GIT_TIMEOUT = 600
FSCK_TIMEOUT = 300
CANARY_MAX_CHARS = 64 * 1024
STATE_MAX_BYTES = 4096
LOOSE_SIZE_GC_KIB = 128 * 1024
LOOSE_COUNT_GC_THRESHOLD = 2000
PACK_COUNT_GC_THRESHOLD = 8
TRIGGER_MIN_INTERVAL_SECONDS = 30 * 60


def _git(root: Path, *args: str, timeout: int = GIT_TIMEOUT) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", *args],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=timeout)


def _count_objects(root: Path) -> str:
    return _git(root, "count-objects", "-v").stdout


def _parse_count_objects(count_output: str) -> dict:
    parsed = {
        "loose_count": None,
        "loose_kib": None,
        "packs": None,
        "size_pack_kib": None,
        "prune_packable": None,
    }
    for line in count_output.splitlines():
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        try:
            number = int(value)
        except ValueError:
            continue
        if key == "count":
            parsed["loose_count"] = number
        elif key == "size":
            parsed["loose_kib"] = number
        elif key == "packs":
            parsed["packs"] = number
        elif key == "size-pack":
            parsed["size_pack_kib"] = number
        elif key == "prune-packable":
            parsed["prune_packable"] = number
    return parsed


def _size_pack_kib(count_output: str) -> int | None:
    return _parse_count_objects(count_output)["size_pack_kib"]


def _read_state(state_file: Path) -> dict:
    try:
        if state_file.stat().st_size > STATE_MAX_BYTES:
            return {}
        state = json.loads(state_file.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        # A missing or corrupt marker is treated as a fresh state: the worst
        # outcome is an extra gc or a repeated canary, both safe directions.
        return {}


def _state_size(state: dict) -> int:
    return len(json.dumps(state, sort_keys=True).encode("utf-8"))


def _json_copy(state: dict) -> dict:
    try:
        copied = json.loads(json.dumps(state))
    except (TypeError, ValueError):
        return {}
    return copied if isinstance(copied, dict) else {}


def _canary_text_fields(state: dict) -> list[tuple[dict, str]]:
    canary = state.get("canary")
    if not isinstance(canary, dict):
        return []
    fields = []
    if isinstance(canary.get("count_objects"), str):
        fields.append((canary, "count_objects"))
    fsck = canary.get("fsck")
    if isinstance(fsck, dict) and isinstance(fsck.get("output"), str):
        fields.append((fsck, "output"))
    return fields


def _bounded_state(state: dict) -> dict:
    bounded = _json_copy(state)
    while _state_size(bounded) > STATE_MAX_BYTES:
        fields = _canary_text_fields(bounded)
        if not fields:
            break
        container, key = max(fields, key=lambda item: len(item[0][item[1]]))
        current = container[key]
        if not current:
            break
        keep = max(0, len(current) // 2)
        if keep == len(current):
            keep -= 1
        container[key] = current[:keep]
    if _state_size(bounded) <= STATE_MAX_BYTES:
        return bounded
    minimal = {}
    last = bounded.get("last_gc_epoch")
    if isinstance(last, (int, float)) and not isinstance(last, bool):
        minimal["last_gc_epoch"] = last
    canary = bounded.get("canary")
    if isinstance(canary, dict):
        fsck = canary.get("fsck") if isinstance(canary.get("fsck"), dict) else {}
        minimal["canary"] = {
            "epoch": canary.get("epoch") if isinstance(canary.get("epoch"), int) else 0,
            "count_objects": "",
            "fsck": {"status": fsck.get("status") if isinstance(fsck.get("status"), str) else "unavailable"},
        }
    return minimal


def _write_state(state_file: Path, state: dict) -> dict:
    bounded = _bounded_state(state)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".git-gc-", dir=state_file.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(bounded, handle, sort_keys=True)
        os.replace(tmp, state_file)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return bounded


def _canary(root: Path) -> dict:
    """One-time baseline record of the object store before gc ever ran.

    ``count-objects -v`` is cheap and recorded verbatim; ``git fsck`` is
    bounded by FSCK_TIMEOUT and only its status plus a truncated log is kept,
    because a full fsck log can be arbitrarily large.
    """
    count_output = _count_objects(root)
    try:
        proc = _git(root, "fsck", "--no-dangling", timeout=FSCK_TIMEOUT)
        fsck = {"status": "ok" if proc.returncode == 0 else "error",
                "exit_code": proc.returncode,
                "output": (proc.stdout + proc.stderr)[:CANARY_MAX_CHARS]}
    except subprocess.TimeoutExpired:
        fsck = {"status": "timeout"}
    except (FileNotFoundError, OSError):
        fsck = {"status": "unavailable"}
    return {"epoch": int(time.time()), "count_objects": count_output[:CANARY_MAX_CHARS],
            "fsck": fsck}


def maintain(root: Path, state_file: Path, min_interval_seconds: int,
             warn_size_kib: int, prune_mode: str = "grace",
             *, now: float | None = None,
             loose_size_threshold_kib: int = LOOSE_SIZE_GC_KIB,
             loose_count_threshold: int = LOOSE_COUNT_GC_THRESHOLD,
             pack_count_threshold: int = PACK_COUNT_GC_THRESHOLD,
             trigger_min_interval_seconds: int = TRIGGER_MIN_INTERVAL_SECONDS) -> dict:
    if prune_mode not in PRUNE_MODES:
        return {"gc": "error", "reason": "bad_prune_mode"}
    now = time.time() if now is None else now
    state = _read_state(state_file)
    canary = state.get("canary")
    if canary is None:
        canary = _canary(root)
        state["canary"] = canary
        state = _write_state(state_file, state)
        canary = state.get("canary")
    # Cheap duplicate cleanup: remove only loose objects already present in a
    # pack.  It never drops unreachable objects, so it is safe on every path.
    prune_packed = "not_run"
    try:
        proc = _git(root, "prune-packed")
        prune_packed = "ok" if proc.returncode == 0 else "error"
    except (subprocess.SubprocessError, OSError):
        prune_packed = "error"
    parsed = _parse_count_objects(_count_objects(root))
    size_before = parsed["size_pack_kib"]
    loose_count = parsed["loose_count"]
    loose_kib = parsed["loose_kib"]
    packs = parsed["packs"]
    loose_trigger = (
        (loose_kib is not None and loose_kib >= loose_size_threshold_kib)
        or (loose_count is not None and loose_count >= loose_count_threshold)
        or (packs is not None and packs >= pack_count_threshold)
    )
    verdict = {"gc": "skipped_interval", "size_pack_kib": size_before,
               "warn_size_exceeded": size_before is not None and size_before > warn_size_kib,
               "last_gc_epoch": state.get("last_gc_epoch"), "canary": canary,
               "loose_count": loose_count, "loose_kib": loose_kib,
               "pack_count": packs, "prune_packed": prune_packed,
               "trigger": "none"}
    last = state.get("last_gc_epoch")
    last_valid = isinstance(last, (int, float)) and not isinstance(last, bool)
    if not last_valid or now - last >= min_interval_seconds:
        trigger = "initial" if not last_valid else "interval"
    elif loose_trigger and now - last >= trigger_min_interval_seconds:
        trigger = "loose_threshold"
    else:
        return verdict
    verdict["trigger"] = trigger
    proc = _git(root, "gc", PRUNE_MODES[prune_mode], "--quiet")
    if proc.returncode != 0:
        verdict.update(gc="error", reason="gc_failed", trigger=trigger)
        return verdict
    parsed_after = _parse_count_objects(_count_objects(root))
    size_after = parsed_after["size_pack_kib"]
    state["last_gc_epoch"] = int(now)
    state = _write_state(state_file, state)
    canary = state.get("canary")
    verdict["canary"] = canary
    verdict.update(gc="run", prune=PRUNE_MODES[prune_mode],
                   size_pack_kib=size_after, size_pack_kib_before=size_before,
                   loose_count=parsed_after["loose_count"],
                   loose_kib=parsed_after["loose_kib"],
                   pack_count=parsed_after["packs"],
                   warn_size_exceeded=size_after is not None and size_after > warn_size_kib,
                   last_gc_epoch=int(now), trigger=trigger)
    return verdict



def _module_gitdirs(root: Path) -> list[tuple[str, Path]]:
    """Discover real submodule stores without following symlinks or worktrees."""
    gitdir = root / ".git"
    if gitdir.is_symlink() or not gitdir.is_dir():
        return []
    modules = gitdir / "modules"
    if modules.is_symlink() or not modules.is_dir():
        return []
    found = []
    for parent, dirs, files in os.walk(modules, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(parent) / d).is_symlink()]
        current = Path(parent)
        if "config" in files and (current / "objects").is_dir() and not (current / "objects").is_symlink():
            relative = current.relative_to(modules).as_posix()
            found.append((relative, current))
            # A nested submodule can have its own modules/ directory.
            dirs[:] = [d for d in dirs if d == "modules"]
    return found


def maintain_all(root: Path, state_file: Path, interval: int,
                 warn_size_kib: int, prune_mode: str) -> dict:
    """Parent and modules use independent GC state and separate invocations."""
    parent = maintain(root, state_file, interval, warn_size_kib, prune_mode)
    # Modules are never pruned immediately, even on post-deploy.
    modules = {}
    for name, gitdir in _module_gitdirs(root):
        key = hashlib.sha256(name.encode("utf-8")).hexdigest()[:24]
        module_state = state_file.parent / (state_file.stem + "-modules") / (key + ".json")
        try:
            modules[name] = maintain(gitdir, module_state, interval, warn_size_kib, "grace")
        except (OSError, subprocess.SubprocessError, ValueError):
            modules[name] = {"gc": "error", "reason": "maintenance_failed"}
    # Avoid embedding large fsck canaries from every module in the gateway log.
    parent["modules"] = {
        name: {key: value for key, value in result.items() if key != "canary"}
        for name, result in modules.items()
    }
    return parent


def main() -> int:
    if len(sys.argv) != 6:
        print(json.dumps({"gc": "error", "reason": "usage"}))
        return 2
    root, state_file = Path(sys.argv[1]), Path(sys.argv[2])
    try:
        verdict = maintain_all(root, state_file, int(sys.argv[3]),
                           int(sys.argv[4]), sys.argv[5])
    except Exception:
        verdict = {"gc": "error", "reason": "maintenance_failed"}
    print(json.dumps(verdict, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
