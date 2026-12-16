#!/usr/bin/env python3
"""Bounded retention for T3/Devin agent logs, scratch and stale tool versions.

This helper is owner-reviewed and deliberately narrow:

- log files older than 48 hours under the fixed T3/Devin log roots;
- top-level T3 scratch directories whose newest entry is older than 48 hours;
- unused old version directories under the fixed T3/Devin tool roots, never
  the current symlink target, the newest ``tools/devin`` version, or any
  path referenced by a running process or a user systemd unit;
- the fixed ``/root/.debug`` perf debug-symbol cache.

SQLite state databases (``statev2.sqlite``, ``sessions.db``), secrets, open
files, symlinks at candidate boundaries and anything outside the fixed roots
are never touched. Dry-run is the default; ``--apply`` performs deletions.
Only fixed section names and counts/sizes are printed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

SCHEMA = "docich.agent_state_reclaim.v1"
DEFAULT_HOME = "/home/ubuntu"
DEFAULT_ROOT_DEBUG = "/root/.debug"
DEFAULT_CUTOFF_HOURS = 48.0
MAX_TREE_ENTRIES = 200000
MAX_UNIT_BYTES = 64 * 1024
LOG_ROOTS = (".t3/userdata/logs", ".local/share/devin/cli/logs")
SCRATCH_ROOT = ".t3/scratch"
VERSION_ROOTS = (
    ".t3/runtime/versions",
    ".local/share/devin/cli/_versions",
    ".t3/tools/devin",
)
KEEP_NEWEST_ROOTS = (".t3/tools/devin",)
VERSION_RE = re.compile(r"^\d+(?:\.\d+)+$")


def _version_key(name):
    return tuple(int(part) for part in name.split("."))


def _readlink(path):
    try:
        return os.readlink(path)
    except OSError:
        return None


def _strip_deleted(value):
    return value[:-10] if value.endswith(" (deleted)") else value


def _maps_line_target(line):
    """Protected path referenced by one /proc/<pid>/maps row, if any.

    maps rows are six whitespace-separated columns (addr perms offset dev
    inode pathname); splitting with a maxsplit of 5 keeps whitespace inside
    the pathname in the last field.  rsplit(None, 1) instead picked only the
    final token, so paths with spaces and entries carrying a trailing
    " (deleted)" tag never matched the "/" test and silently dropped out of
    the protected refs (docich#7198).
    """
    parts = line.strip().split(None, 5)
    if len(parts) == 6:
        target = _strip_deleted(parts[5].strip())
        if target.startswith("/"):
            return target
    return None


def _process_references():
    """Resolve paths referenced by accessible /proc entries (never printed)."""
    refs = set()
    try:
        pids = os.listdir("/proc")
    except OSError:
        return refs
    for pid in pids:
        if not pid.isdigit():
            continue
        base = f"/proc/{pid}"
        for sub in ("exe", "cwd"):
            target = _readlink(f"{base}/{sub}")
            if target:
                target = _strip_deleted(target)
                if target.startswith("/"):
                    refs.add(target)
        fd_root = f"{base}/fd"
        try:
            fds = os.listdir(fd_root)
        except OSError:
            fds = []
        for fd in fds:
            target = _readlink(f"{fd_root}/{fd}")
            if target:
                target = _strip_deleted(target)
                if target.startswith("/"):
                    refs.add(target)
        try:
            with open(f"{base}/maps", "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    target = _maps_line_target(line)
                    if target is not None:
                        refs.add(target)
        except OSError:
            pass
    return refs


def _systemd_unit_text(home_root):
    unit_dir = Path(home_root) / ".config/systemd/user"
    chunks = []
    try:
        if not unit_dir.is_dir() or unit_dir.is_symlink():
            return ""
        entries = sorted(unit_dir.iterdir())
    except OSError:
        return ""
    for entry in entries:
        if entry.suffix not in (".service", ".timer"):
            continue
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            if entry.stat().st_size > MAX_UNIT_BYTES:
                continue
            chunks.append(entry.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(chunks)


def _path_referenced(path, refs, unit_text):
    target = str(path)
    real_target = os.path.realpath(target)
    prefixes = (target.rstrip("/") + "/", real_target.rstrip("/") + "/")
    if target in unit_text or prefixes[0] in unit_text:
        return True
    if real_target != target and (real_target in unit_text or prefixes[1] in unit_text):
        return True
    for ref in refs:
        if ref in (target, real_target) or ref.startswith(prefixes):
            return True
    return False


def _tree_summary(root, *, max_entries=MAX_TREE_ENTRIES):
    """Return (newest_mtime_ns, logical_bytes, complete) without following links."""
    try:
        root_stat = os.lstat(root)
    except OSError:
        return 0, 0, False
    newest_ns = root_stat.st_mtime_ns
    total = 0
    seen = 0
    stack = [Path(root)]
    while stack:
        current = stack.pop()
        try:
            st = os.lstat(current)
        except OSError:
            return 0, 0, False
        if current != Path(root):
            seen += 1
            if seen > max_entries:
                return 0, 0, False
            if st.st_mtime_ns > newest_ns:
                newest_ns = st.st_mtime_ns
        if stat.S_ISDIR(st.st_mode):
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        stack.append(Path(entry.path))
            except OSError:
                return 0, 0, False
        elif stat.S_ISREG(st.st_mode):
            total += st.st_size
    return newest_ns, total, True


def _delete_tree(path, *, max_entries=MAX_TREE_ENTRIES):
    """Delete a tree bottom-up without following symlinks."""
    seen = 0

    def remove(current):
        nonlocal seen
        seen += 1
        if seen > max_entries:
            raise OSError("tree_scan_limit")
        st = os.lstat(current)
        if stat.S_ISDIR(st.st_mode):
            with os.scandir(current) as entries:
                children = [Path(entry.path) for entry in entries]
            for child in children:
                remove(child)
            os.rmdir(current)
        else:
            os.unlink(current)

    remove(Path(path))


def _reclaim_logs(home_root, cutoff_ns, apply, refs, unit_text):
    result = {"files": 0, "bytes": 0, "errors": 0}
    for rel in LOG_ROOTS:
        root = Path(home_root) / rel
        try:
            st = os.lstat(root)
        except FileNotFoundError:
            continue
        except OSError:
            result["errors"] += 1
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            result["errors"] += 1
            continue
        seen = 0
        stack = [root]
        while stack:
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError:
                result["errors"] += 1
                continue
            for entry in entries:
                seen += 1
                if seen > MAX_TREE_ENTRIES:
                    result["errors"] += 1
                    return result
                try:
                    est = entry.stat(follow_symlinks=False)
                except OSError:
                    result["errors"] += 1
                    continue
                path = Path(entry.path)
                if stat.S_ISLNK(est.st_mode):
                    continue
                if stat.S_ISDIR(est.st_mode):
                    stack.append(path)
                    continue
                if entry.name.startswith("."):
                    continue
                if not stat.S_ISREG(est.st_mode) or est.st_nlink != 1:
                    continue
                if est.st_mtime_ns >= cutoff_ns:
                    continue
                if _path_referenced(path, refs, unit_text):
                    continue
                if apply:
                    try:
                        os.unlink(path)
                    except OSError:
                        result["errors"] += 1
                        continue
                result["files"] += 1
                result["bytes"] += est.st_size
    return result


def _reclaim_scratch(home_root, cutoff_ns, apply, refs, unit_text):
    result = {"dirs": 0, "bytes": 0, "errors": 0}
    root = Path(home_root) / SCRATCH_ROOT
    try:
        st = os.lstat(root)
    except FileNotFoundError:
        return result
    except OSError:
        result["errors"] += 1
        return result
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        result["errors"] += 1
        return result
    try:
        entries = list(os.scandir(root))
    except OSError:
        result["errors"] += 1
        return result
    if len(entries) > MAX_TREE_ENTRIES:
        result["errors"] += 1
        return result
    for entry in entries:
        path = Path(entry.path)
        try:
            est = entry.stat(follow_symlinks=False)
        except OSError:
            result["errors"] += 1
            continue
        if stat.S_ISLNK(est.st_mode) or not stat.S_ISDIR(est.st_mode):
            continue
        if _path_referenced(path, refs, unit_text):
            continue
        newest_ns, total, complete = _tree_summary(path)
        if not complete or newest_ns >= cutoff_ns:
            continue
        if apply:
            try:
                _delete_tree(path)
            except OSError:
                result["errors"] += 1
                continue
        result["dirs"] += 1
        result["bytes"] += total
    return result


def _reclaim_unused_versions(home_root, cutoff_ns, apply, refs, unit_text):
    result = {"dirs": 0, "bytes": 0, "errors": 0}
    for rel in VERSION_ROOTS:
        root = Path(home_root) / rel
        try:
            st = os.lstat(root)
        except FileNotFoundError:
            continue
        except OSError:
            result["errors"] += 1
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            result["errors"] += 1
            continue
        protected = set()
        candidates = []
        try:
            entries = list(os.scandir(root))
        except OSError:
            result["errors"] += 1
            continue
        if len(entries) > MAX_TREE_ENTRIES:
            result["errors"] += 1
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                est = entry.stat(follow_symlinks=False)
            except OSError:
                result["errors"] += 1
                continue
            if stat.S_ISLNK(est.st_mode):
                try:
                    protected.add(str(path.resolve(strict=False)))
                except OSError:
                    pass
                continue
            if stat.S_ISDIR(est.st_mode):
                candidates.append(path)
        if rel in KEEP_NEWEST_ROOTS:
            versioned = [
                path for path in candidates if VERSION_RE.fullmatch(path.name)
            ]
            if versioned:
                newest = max(versioned, key=lambda path: _version_key(path.name))
                protected.add(str(newest.resolve(strict=False)))
        for path in candidates:
            if not VERSION_RE.fullmatch(path.name):
                continue
            if str(path.resolve(strict=False)) in protected:
                continue
            if _path_referenced(path, refs, unit_text):
                continue
            newest_ns, total, complete = _tree_summary(path)
            if not complete or newest_ns >= cutoff_ns:
                continue
            if apply:
                try:
                    _delete_tree(path)
                except OSError:
                    result["errors"] += 1
                    continue
            result["dirs"] += 1
            result["bytes"] += total
    return result


def _reclaim_root_debug(root_debug, apply):
    result = {"found": 0, "bytes": 0, "errors": 0}
    path = Path(root_debug)
    if str(path) == DEFAULT_ROOT_DEBUG:
        check = subprocess.run(
            ["sudo", "-n", "test", "-d", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, check=False,
        )
        if check.returncode != 0:
            # `test -d` exits 1 silently when the directory is absent, but when
            # sudo itself refuses (NOPASSWD not configured) it exits 1 with a
            # diagnostic on stderr.  Surface that distinction: previously both
            # cases returned the same empty result and a missing sudoers entry
            # was indistinguishable from a clean VM (docich#7198).
            if check.stderr.strip():
                result["sudo_denied"] = True
            return result
        link = subprocess.run(
            ["sudo", "-n", "test", "-L", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=False,
        )
        if link.returncode == 0:
            result["errors"] += 1
            return result
        size = subprocess.run(
            ["sudo", "-n", "du", "-sb", "--", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, check=False,
        )
        try:
            total = int(size.stdout.split()[0])
        except (IndexError, ValueError):
            total = 0
        result["found"] = 1
        result["bytes"] = total
        if apply:
            removed = subprocess.run(
                ["sudo", "-n", "rm", "-rf", "--", str(path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, check=False,
            )
            if removed.returncode != 0:
                result["errors"] += 1
        return result
    # Test/local override: keep the same tree summary/deletion semantics.
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return result
    except OSError:
        result["errors"] += 1
        return result
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        result["errors"] += 1
        return result
    _, total, complete = _tree_summary(path)
    if not complete:
        result["errors"] += 1
        return result
    result["found"] = 1
    result["bytes"] = total
    if apply:
        try:
            _delete_tree(path)
        except OSError:
            result["errors"] += 1
    return result


def run(*, home_root=DEFAULT_HOME, root_debug=DEFAULT_ROOT_DEBUG, apply=False,
        cutoff_hours=DEFAULT_CUTOFF_HOURS, now=None):
    now = time.time() if now is None else now
    cutoff_ns = int((now - cutoff_hours * 3600) * 1_000_000_000)
    refs = _process_references()
    unit_text = _systemd_unit_text(home_root)
    logs = _reclaim_logs(home_root, cutoff_ns, apply, refs, unit_text)
    scratch = _reclaim_scratch(home_root, cutoff_ns, apply, refs, unit_text)
    versions = _reclaim_unused_versions(home_root, cutoff_ns, apply, refs, unit_text)
    root_debug_result = _reclaim_root_debug(root_debug, apply)
    return {
        "schema": SCHEMA,
        "apply": bool(apply),
        "cutoff_hours": cutoff_hours,
        "logs": logs,
        "scratch": scratch,
        "versions": versions,
        "root_debug": root_debug_result,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    summary = run(apply=args.apply)
    print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    errors = sum(
        int(section.get("errors", 0))
        for section in (
            summary["logs"], summary["scratch"],
            summary["versions"], summary["root_debug"],
        )
    )
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
