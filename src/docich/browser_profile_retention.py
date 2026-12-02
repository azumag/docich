"""Bounded retention for retired runtime browser profiles (docich#6092).

Chromium ``browser-profile`` / ``*-browser-profile`` directories are cache,
not evidence.  This pass removes only those directories from generations that
carry the common ``retired.json`` marker written after confirmed teardown,
and only outside the newest ``BROWSER_PROFILE_RETENTION_GENERATIONS``
generations.  Generation directories, ``hanjuku_frames`` and every other
artifact are left alone.

The walk is descriptor-based and never follows symlinks: a symlink inside a
profile (for example Chromium's ``Singleton*`` links) is unlinked as a leaf,
never traversed.  Profile roots that are not real directories make the whole
generation skip, as does any scan/delete error, so a doubtful tree is kept.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import stat
from typing import Callable

from .naming import RUNTIME_ID_PATTERN
from .retire_marker import MARKER_FILE, MARKER_KIND, MARKER_SCHEMA

# Reviewed policy constant (docich#6092): keep the same safety margin as the
# emergency cleanup.  Changing it requires a reviewed PR.
BROWSER_PROFILE_RETENTION_GENERATIONS = 3
# Bound one housekeeping pass; older backlog converges over later passes.
MAX_GENERATIONS_PER_RUN = 8
MAX_RUNTIME_ENTRIES = 4096
MAX_PROFILE_ENTRIES = 65536
MAX_MARKER_BYTES = 4096
PROFILE_SUFFIX = "-browser-profile"
CANONICAL_KEYS = ("active", "candidate", "previous")
FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW


class RetentionError(Exception):
    """Fixed-code failure; never carries paths or profile content."""


@dataclass
class PruneResult:
    generations: list[str] = field(default_factory=list)
    profiles_removed: int = 0
    bytes_removed: int = 0
    skipped: int = 0


def _protected_ids(state: dict) -> set[str]:
    """Runtime ids the game switch still owns (active, switching, retiring)."""
    ids: set[str] = set()
    for key in CANONICAL_KEYS:
        entry = state.get(key)
        if entry is None:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("runtime_id"), str):
            raise RetentionError("canonical_unverified")
        ids.add(entry["runtime_id"])
    retiring = state.get("retiring") or []
    if not isinstance(retiring, list):
        raise RetentionError("canonical_unverified")
    for entry in retiring:
        if not isinstance(entry, dict) or not isinstance(entry.get("runtime_id"), str):
            raise RetentionError("canonical_unverified")
        ids.add(entry["runtime_id"])
    return ids


def _is_profile_name(name: str) -> bool:
    return name == "browser-profile" or name.endswith(PROFILE_SUFFIX)


def _stamp(st) -> tuple:
    # ctime plus the file type make content/metadata or symlink replacement
    # detectable between the scan and the delete.
    return (
        st.st_dev,
        st.st_ino,
        stat.S_IFMT(st.st_mode),
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
    )


def _open_parent(profile_fd: int, parent_rel: str) -> tuple[int, bool]:
    """Open ``parent_rel`` below ``profile_fd`` one component at a time.

    Returns ``(fd, owned)``; ``owned`` is False only for the profile fd itself.
    Every component is opened with ``O_NOFOLLOW`` so a swapped symlink cannot
    redirect the delete outside the profile tree.
    """
    if not parent_rel:
        return profile_fd, False
    current = profile_fd
    owned = False
    try:
        for part in parent_rel.split("/"):
            nxt = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=current)
            if owned:
                os.close(current)
            current = nxt
            owned = True
        return current, True
    except OSError:
        if owned:
            os.close(current)
        raise


def _walk_profile(profile_fd: int) -> list[tuple[str, os.stat_result, bool]]:
    """Collect ``(relpath, st, is_dir)`` for every descendant of a profile.

    Symlinks and non-directory special files are leaves: they are unlinked,
    never followed or traversed.  Bounded by ``MAX_PROFILE_ENTRIES``.
    """
    entries: list[tuple[str, os.stat_result, bool]] = []
    stack = [(profile_fd, "")]
    try:
        while stack:
            dir_fd, rel = stack.pop()
            try:
                with os.scandir(dir_fd) as children:
                    for child in children:
                        if len(entries) >= MAX_PROFILE_ENTRIES:
                            raise RetentionError("profile_scan_limit")
                        try:
                            st = child.stat(follow_symlinks=False)
                        except OSError:
                            raise RetentionError("profile_scan") from None
                        child_rel = f"{rel}/{child.name}" if rel else child.name
                        if stat.S_ISDIR(st.st_mode):
                            entries.append((child_rel, st, True))
                            child_fd = os.open(
                                child.name,
                                FLAGS | os.O_DIRECTORY,
                                dir_fd=dir_fd,
                            )
                            stack.append((child_fd, child_rel))
                            continue
                        entries.append((child_rel, st, False))
            except OSError:
                raise RetentionError("profile_scan") from None
            finally:
                if dir_fd != profile_fd:
                    os.close(dir_fd)
    except Exception:
        for fd, _rel in stack:
            if fd != profile_fd:
                try:
                    os.close(fd)
                except OSError:
                    pass
        raise
    return entries


def _remove_profile(profile_fd: int, tree: list[tuple[str, os.stat_result, bool]]) -> int:
    """Delete one scanned profile tree below its already-open fd.

    Every planned entry is re-stamped before the first unlink, then files are
    removed and directories removed deepest-first.  The profile root itself
    is removed by the caller after this returns.
    """
    files = [(rel, st) for rel, st, is_dir in tree if not is_dir]
    dirs = sorted(
        ((rel, st) for rel, st, is_dir in tree if is_dir),
        key=lambda item: item[0].count("/"),
        reverse=True,
    )
    planned_stamps = {rel: _stamp(st) for rel, st, _is_dir in tree}

    for rel, _st, _is_dir in tree:
        parent_rel, _, leaf = rel.rpartition("/")
        parent_fd, owned = _open_parent(profile_fd, parent_rel)
        try:
            try:
                current = os.stat(leaf, dir_fd=parent_fd, follow_symlinks=False)
            except OSError:
                raise RetentionError("source_changed") from None
            if _stamp(current) != planned_stamps[rel]:
                raise RetentionError("source_changed")
        finally:
            if owned:
                os.close(parent_fd)

    removed = 0
    for rel, st in files:
        parent_rel, _, leaf = rel.rpartition("/")
        parent_fd, owned = _open_parent(profile_fd, parent_rel)
        try:
            os.unlink(leaf, dir_fd=parent_fd)
        finally:
            if owned:
                os.close(parent_fd)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            removed += st.st_size
    for rel, _st in dirs:
        parent_rel, _, leaf = rel.rpartition("/")
        parent_fd, owned = _open_parent(profile_fd, parent_rel)
        try:
            os.rmdir(leaf, dir_fd=parent_fd)
        finally:
            if owned:
                os.close(parent_fd)
    return removed


def _marker_valid(runtime_fd: int, name: str) -> bool:
    """True only for the exact common retire marker identity."""
    match = RUNTIME_ID_PATTERN.fullmatch(name)
    if match is None:
        return False
    try:
        fd = os.open(MARKER_FILE, FLAGS, dir_fd=runtime_fd)
    except OSError:
        return False
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or before.st_size > MAX_MARKER_BYTES):
            return False
        chunks = []
        total = 0
        while total <= MAX_MARKER_BYTES:
            chunk = os.read(fd, MAX_MARKER_BYTES + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > MAX_MARKER_BYTES:
            return False
        marker = json.loads(b"".join(chunks))
    except (OSError, ValueError):
        return False
    finally:
        os.close(fd)
    return (isinstance(marker, dict)
            and type(marker.get("schema")) is int and marker["schema"] == MARKER_SCHEMA
            and marker.get("kind") == MARKER_KIND
            and marker.get("runtime_id") == name
            and type(marker.get("generation")) is int
            and marker["generation"] == int(match[1]))


def _scan_profiles(runtime_fd: int, names: list[str]) -> list[tuple[str, list]]:
    """Scan every profile root before any deletion (all-or-nothing per gen)."""
    profiles = []
    for name in sorted(names):
        try:
            st = os.stat(name, dir_fd=runtime_fd, follow_symlinks=False)
        except OSError:
            raise RetentionError("unsafe_profile") from None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise RetentionError("unsafe_profile")
        profile_fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=runtime_fd)
        try:
            profiles.append((name, _walk_profile(profile_fd)))
        finally:
            os.close(profile_fd)
    return profiles


def _delete_profiles(runtime_fd: int, profiles: list[tuple[str, list]]) -> tuple[int, int]:
    count = 0
    removed = 0
    for name, tree in profiles:
        profile_fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=runtime_fd)
        try:
            removed += _remove_profile(profile_fd, tree)
        finally:
            os.close(profile_fd)
        os.rmdir(name, dir_fd=runtime_fd)
        count += 1
    return count, removed


def _runtime_profile_names(runtime_fd: int) -> list[str]:
    names = []
    with os.scandir(runtime_fd) as entries:
        for item in entries:
            if _is_profile_name(item.name):
                names.append(item.name)
    return names


def prune_retired(
    state_dir: Path,
    reload: Callable[[], dict],
    *,
    keep: int = BROWSER_PROFILE_RETENTION_GENERATIONS,
    limit: int = MAX_GENERATIONS_PER_RUN,
) -> PruneResult:
    """Remove browser profiles from retired generations beyond ``keep``.

    Caller must hold the game-switch lock.  ``reload`` returns the canonical
    state and is consulted again immediately before a generation is touched,
    so a generation that became active or retiring after the scan is skipped.
    """
    if type(keep) is not int or keep < 0 or type(limit) is not int or limit < 1:
        raise RetentionError("invalid_policy")
    result = PruneResult()
    runtimes = Path(state_dir) / "runtimes"
    try:
        root_st = os.lstat(runtimes)
    except FileNotFoundError:
        return result
    except OSError:
        raise RetentionError("runtime_scan") from None
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return result

    protected = _protected_ids(reload())
    generations: list[tuple[int, str]] = []
    runtimes_fd = os.open(runtimes, FLAGS | os.O_DIRECTORY)
    try:
        with os.scandir(runtimes_fd) as entries:
            for index, item in enumerate(entries):
                if index >= MAX_RUNTIME_ENTRIES:
                    raise RetentionError("runtime_scan_limit")
                match = RUNTIME_ID_PATTERN.fullmatch(item.name)
                if match is not None:
                    generations.append((int(match[1]), item.name))

        unique_generations = sorted({generation for generation, _name in generations}, reverse=True)
        keep_generations = set(unique_generations[:keep])
        candidates = sorted(
            (
                (generation, name)
                for generation, name in generations
                if generation not in keep_generations and name not in protected
            ),
            reverse=True,
        )

        for _generation, name in candidates:
            if len(result.generations) >= limit:
                break
            try:
                runtime_fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=runtimes_fd)
            except OSError:
                result.skipped += 1
                continue
            try:
                profile_names = _runtime_profile_names(runtime_fd)
                if not profile_names:
                    continue
                if not _marker_valid(runtime_fd, name):
                    result.skipped += 1
                    continue
                profiles = _scan_profiles(runtime_fd, profile_names)
            except (RetentionError, OSError):
                result.skipped += 1
                continue
            finally:
                os.close(runtime_fd)

            # Re-open for the delete after the canonical re-check.  The scan
            # above proved the tree shape; _remove_profile re-stamps every
            # entry before unlinking, so a swapped tree fails closed.
            try:
                runtime_fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=runtimes_fd)
            except OSError:
                result.skipped += 1
                continue
            try:
                if name in _protected_ids(reload()) or not _marker_valid(runtime_fd, name):
                    result.skipped += 1
                    continue
                count, removed = _delete_profiles(runtime_fd, profiles)
            except (RetentionError, OSError):
                result.skipped += 1
                continue
            finally:
                os.close(runtime_fd)
            result.generations.append(name)
            result.profiles_removed += count
            result.bytes_removed += removed
    finally:
        os.close(runtimes_fd)
    return result
