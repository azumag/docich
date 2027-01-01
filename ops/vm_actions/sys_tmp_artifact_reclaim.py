#!/usr/bin/env python3
"""Bounded retention for reviewed fixed-shape agent/test artifacts in /tmp.

Dry-run by default.  The candidate set is never broadened here: it comes from
``scan_sys_tmp_test_artifacts.py --scan-ready``, which applies the reviewed
fixed names, ownership and idle gates, and the process-reference scan.  This
helper revalidates each emitted path against the same fixed shapes before
acting.  Deletion never follows symlinks.  Compressible evidence/log artifacts
are gzip'ed gradually so the hourly service does not create a CPU burst.

Only fixed section names and counts/sizes are printed; candidate paths are
never printed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

SCHEMA = "docich.sys_tmp_artifact_reclaim.v1"
DEFAULT_SYS_TMP = "/tmp"
MAX_TREE_ENTRIES = 200000
MAX_ACTIONS_PER_RUN = 500
MAX_COMPRESS_INPUT_BYTES_PER_RUN = 256 * 1024 * 1024
GZIP_TIMEOUT_SEC = 120
SCAN_TIMEOUT_SEC = 300
MIN_COMPRESS_BYTES = 65536


def _scanner_path():
    return Path(__file__).resolve().with_name("scan_sys_tmp_test_artifacts.py")


def _load_scanner(path):
    try:
        if not path.is_file() or path.is_symlink():
            return None
        spec = importlib.util.spec_from_file_location("sys_tmp_test_artifact_scanner", str(path))
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def _scan_ready(sys_tmp, scanner_path, owner_uid, *, use_sudo=True):
    command = [
        sys.executable, str(scanner_path), "--sys-tmp", str(sys_tmp),
        "--scan-ready", "--owner-uid", str(owner_uid),
    ]
    if use_sudo:
        command = ["sudo", "-n"] + command
    try:
        proc = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=SCAN_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return [line for line in proc.stdout.splitlines() if line]


def _classify(sys_tmp, candidate, scanner):
    """Return ``delete``/``compress`` for a scanner-emitted canonical path."""
    classified = scanner.classify_candidate(sys_tmp, candidate)
    if classified is None:
        return None
    _family, action = classified
    return action


def _delete_tree(path, *, max_entries=MAX_TREE_ENTRIES):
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


def _delete_candidate(path, owner_uid):
    st = os.lstat(path)
    if st.st_uid != owner_uid or stat.S_ISLNK(st.st_mode):
        raise OSError("unsafe_candidate")
    if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
        raise OSError("unsafe_candidate")
    if stat.S_ISREG(st.st_mode) and st.st_nlink != 1:
        raise OSError("unsafe_candidate")
    total = st.st_size if stat.S_ISREG(st.st_mode) else 0
    if stat.S_ISDIR(st.st_mode):
        for current, _dirs, files in os.walk(path, followlinks=False):
            for name in files:
                try:
                    total += os.lstat(Path(current) / name).st_size
                except OSError:
                    raise OSError("tree_scan") from None
    _delete_tree(path)
    return total


def _compression_state(path, owner_uid):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    gz_path = Path(str(path) + ".gz")
    if (st.st_uid != owner_uid or not stat.S_ISREG(st.st_mode)
            or stat.S_ISLNK(st.st_mode) or st.st_nlink != 1
            or st.st_size < MIN_COMPRESS_BYTES
            or gz_path.exists() or gz_path.is_symlink()):
        return None
    return st


def _compress_candidate(path, owner_uid, sys_tmp=DEFAULT_SYS_TMP):
    st = _compression_state(path, owner_uid)
    if st is None:
        raise OSError("unsafe_candidate")
    path = Path(path)
    parent = path.parent
    sys_tmp = Path(os.path.realpath(str(sys_tmp)))
    parent_fd = None
    parent_stat = None
    if parent != sys_tmp:
        try:
            parent_fd = os.open(
                parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            )
            parent_stat = os.fstat(parent_fd)
            if (not stat.S_ISDIR(parent_stat.st_mode)
                    or parent_stat.st_uid != owner_uid):
                os.close(parent_fd)
                parent_fd = None
                parent_stat = None
        except OSError:
            if parent_fd is not None:
                os.close(parent_fd)
            parent_fd = None
            parent_stat = None
    try:
        proc = subprocess.run(
            ["gzip", "-1", "--", str(path)], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=GZIP_TIMEOUT_SEC, check=False,
        )
        if proc.returncode != 0:
            raise OSError("gzip_failed")
    finally:
        # gzip preserves the file's own mtime, but creating ``<name>.gz`` and
        # unlinking the input are directory-entry mutations.  Evaluation output
        # sits directly inside top-level ``tsuitate-*`` work directories, so
        # this otherwise keeps the tree root artificially young and the idle
        # deletion gate never opens.  Restore only the pre-compression parent
        # timestamps.  This is safe for detection because a concurrent producer
        # still leaves the new child itself young, and the full descendant scan
        # remains authoritative; the root mtime must not be refreshed merely as
        # a side effect of retention compression.  The restore uses the fd
        # opened before compression rather than resolving ``parent`` again:
        # a renamed or replaced directory at the old pathname must not receive
        # the original timestamps.  ``sys_tmp`` itself is excluded because
        # retention must never make the shared temporary root look artificially
        # idle.
        if parent_fd is not None and parent_stat is not None:
            try:
                current_parent_stat = os.fstat(parent_fd)
                if (stat.S_ISDIR(current_parent_stat.st_mode)
                        and current_parent_stat.st_uid == owner_uid
                        and current_parent_stat.st_dev == parent_stat.st_dev
                        and current_parent_stat.st_ino == parent_stat.st_ino):
                    os.utime(
                        parent_fd,
                        ns=(parent_stat.st_atime_ns, parent_stat.st_mtime_ns),
                    )
            except OSError:
                pass
            finally:
                os.close(parent_fd)
    try:
        output_size = os.lstat(str(path) + ".gz").st_size
    except OSError:
        output_size = 0
    return st.st_size, output_size


def run(*, sys_tmp=DEFAULT_SYS_TMP, apply=False, owner_uid=None, use_sudo=True):
    owner_uid = os.geteuid() if owner_uid is None else int(owner_uid)
    result = {
        "schema": SCHEMA,
        "apply": bool(apply),
        "scan": {"candidates": 0, "errors": 0},
        "delete": {"entries": 0, "bytes": 0, "deferred_entries": 0, "errors": 0},
        "compress": {
            "files": 0, "input_bytes": 0, "output_bytes": 0,
            "deferred_files": 0, "errors": 0,
        },
    }
    sys_tmp = os.path.realpath(str(sys_tmp))
    scanner_path = _scanner_path()
    scanner = _load_scanner(scanner_path)
    if scanner is None:
        result["scan"]["errors"] += 1
        return result
    try:
        candidates = _scan_ready(sys_tmp, scanner_path, owner_uid, use_sudo=use_sudo)
    except OSError:
        candidates = None
    if candidates is None:
        result["scan"]["errors"] += 1
        return result

    planned = []
    for candidate in candidates:
        try:
            canonical = os.path.realpath(candidate)
            if canonical != candidate or not scanner._valid_candidate(sys_tmp, candidate):
                action = None
            else:
                action = _classify(sys_tmp, candidate, scanner)
        except (OSError, ValueError):
            action = None
        if action is None:
            result["scan"]["errors"] += 1
            continue
        planned.append((candidate, action))
    if result["scan"]["errors"]:
        return result

    actions = 0
    compress_input = 0
    for candidate, action in planned:
        if actions >= MAX_ACTIONS_PER_RUN:
            if action == "compress":
                result["compress"]["deferred_files"] += 1
            else:
                result["delete"]["deferred_entries"] += 1
            continue
        result["scan"]["candidates"] += 1
        path = Path(candidate)
        if action == "delete":
            actions += 1
            if not apply:
                result["delete"]["entries"] += 1
                continue
            try:
                total = _delete_candidate(path, owner_uid)
            except OSError:
                result["delete"]["errors"] += 1
                continue
            result["delete"]["entries"] += 1
            result["delete"]["bytes"] += total
            continue

        if compress_input >= MAX_COMPRESS_INPUT_BYTES_PER_RUN:
            result["compress"]["deferred_files"] += 1
            continue
        state = _compression_state(path, owner_uid)
        if state is None:
            result["compress"]["errors"] += 1
            continue
        if compress_input + state.st_size > MAX_COMPRESS_INPUT_BYTES_PER_RUN:
            result["compress"]["deferred_files"] += 1
            continue
        actions += 1
        compress_input += state.st_size
        if not apply:
            result["compress"]["files"] += 1
            result["compress"]["input_bytes"] += state.st_size
            continue
        try:
            input_size, output_size = _compress_candidate(path, owner_uid, sys_tmp)
        except (OSError, subprocess.TimeoutExpired):
            result["compress"]["errors"] += 1
            continue
        result["compress"]["files"] += 1
        result["compress"]["input_bytes"] += input_size
        result["compress"]["output_bytes"] += output_size
    return result


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    summary = run(apply=args.apply)
    print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    errors = (summary["scan"]["errors"] + summary["delete"]["errors"]
              + summary["compress"]["errors"])
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
