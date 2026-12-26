#!/usr/bin/env python3
"""Enumerate fixed-shape idle test/runtime artifacts under /tmp without shell fan-out."""

import argparse
import math
import os
import re
import stat
import sys
from pathlib import Path

IDLE_SECONDS = 86400
EVAL_ARTIFACT_IDLE_SECONDS = 86400
COMPRESSIBLE_ARTIFACT_IDLE_SECONDS = 3 * 86400
PYTEST_VENV_IDLE_SECONDS = 86400
REPRODUCIBLE_IDLE_SECONDS = 7 * 86400
CACHE_FILE_IDLE_SECONDS = 7 * 86400
TSUITATE_WORK_IDLE_SECONDS = 3 * 86400
COMPRESSIBLE_MIN_BYTES = 65536
MAX_TOP_LEVEL_ENTRIES = 100000
MAX_SCANNED_ENTRIES = 500000
MAX_ENTRIES_PER_CANDIDATE = 10000
NAME_RE = re.compile(r"[A-Za-z0-9_.=-]+\Z")
# Reviewed test-only tempdir prefixes use exact generator suffixes: Node
# mkdtemp uses six random alphanumerics and Python tempfile uses eight lowercase
# alphanumerics/underscores. Keep collector, scanner and staged-validator copies
# in sync; underscore-separated dynamic labels stay out.
DIRECT_RE = re.compile(
    r"(?:(?:vmops-gw|vmops-config|playwright_chromiumdev_profile)-[A-Za-z0-9_.=-]+"
    r"|(broadcast-yield-test|burial-evidence(-cli)?|docich-((browser|stage)-owner|context|owned-broadcast|shared-overlay|speedrun-timer|visibility)|evaluate-deadline(-(jev|ok))?|game-(lifecycle-node(-(identity|invalid))?|observation)|paper-improve-overlay|s91-(profile|report)|soren-(((no-)?ab|direct)-overlay|broadcast-(improve|nethack|overlay|system-metrics)|docich-state|overlay-selection|vis)|soren91-(audio-admission|bootstrap|calibration|comment-variation|critical-shots(-(fallback|reset|skip|duplicate))?|history-(report|session(-evidence)?)|jev-(follow|queue|rename)|latency|mute|old-anchor|outside|reject-frames|retention(-outside)?|session-shots)|soviet-static-(build|external)|stage-docich|stale-mute-e2e|twica-(legacy|policy|roles|real)|yield-startup)-[A-Za-z0-9]{6}|(legacy-soviet-now|golden-docich-shadow)-[a-z0-9_]{8})\Z")
# Exact private working directories created by reviewed runtime/helper code.
# They are not long-term stores; an idle unreferenced copy has no production
# consumer. The suffix widths mirror mktemp/tempfile exactly.
# retro-smoke stays excluded because its default output is user-facing evidence.
RUNTIME_SCRATCH_DIR_RE = re.compile(
    r"(?:(?:soren-english-tts|soren-bilingual-tts)\.[A-Za-z0-9]{6}"
    r"|(?:eloop_radio_factcheck|eloop_news_self|eloop_jiji_result|"
    r"eloop_radio_mixed_repair|eloop_radio_candidate|eloop_radio_parse)_[A-Za-z0-9]{8}"
    r"|(?:docich-free-strategy-smoke|docich-tts|docich-chat|docich-radio|"
    r"docich-overlay|soren-repair-model|vm-repair-broker|soren91-launcher|"
    r"docich-comment-canary|docich-web-material|docich-web-batch|"
    r"docich-bot-weights|docich-paper-primary|docich-ninvaders-cand|"
    r"docich-web-direct|docich-research|docich-paper-ai-canary|hanjuku-preview|"
    r"hanjuku-recipient|n04b-repro|"
    r"docich-say-text)-[a-z0-9_]{8})\Z")
PYTEST_VENV_DIR_RE = re.compile(r"pytest-[A-Za-z0-9_.=-]*venv[A-Za-z0-9_.=-]*\Z")
REPRODUCIBLE_DIR_RE = re.compile(
    r"(?:sudachi-venv|pytest-[A-Za-z0-9_.=-]*venv[A-Za-z0-9_.=-]*|docich-pr[0-9]+-inspect)\Z")
OVERFLOW_ROOT_RE = re.compile(r"devin-overflows-[A-Za-z0-9_.=-]+\Z")
EVAL_ARTIFACT_DIR_RE = re.compile(
    r"(?:tsuitate-exp|tsuitate-variant-labs|tsuitate-independent-eval|tsuitate-ab|"
    r"tsuitate-eval-[0-9]{8}(?:-verify)?)\Z")
EVAL_DIR_OUTPUT_RE = re.compile(r"[A-Za-z0-9_.=-]+\.(?:json|pkl)\Z")
EVAL_LOOSE_FILE_RE = re.compile(
    r"(?:ab|exp|lab|devin-(?:eval|lab)|"
    r"dsh-(?:ab|v[0-9]+-lab|verify-lab)|"
    r"eval-(?:v[0-9]+-(?:final|current)|time-test))[A-Za-z0-9_.=-]*\.(?:json|pkl)\Z")
# Tsuitate analysis output (owner decision 2026-12-23): sweeps, candidates and
# reports add about 1GB every few days and have no consumer once idle.
TSUITATE_WORK_RE = re.compile(r"tsuitate[A-Za-z0-9_.=-]*\Z")
RUNTIME_EVIDENCE_FILE_RE = re.compile(
    r"(?:(?:decisions|events)(?:-window)?-[0-9]+r?(?:-(?:full|after|cur|previous))?\.jsonl"
    r"|decisions-[0-9]+r?(?:-[0-9]+-window|-window|-previous)?\.json"
    r"|ev[0-9]+_hanjuku_(?:decisions|events)\.jsonl"
    r"|(?:ev|dec)(?:-(?:prev|cur))?-[0-9]+\.jsonl"
    r"|audit-[0-9]+\.jsonl|evidence-[0-9]+-decisions\.jsonl"
    r"|issue[0-9]+-runtime-evidence\.txt|g[0-9]+-final-timeline\.txt)\Z")
CACHE_FILE_RE = re.compile(
    r"(?:(?:feat[0-9]+_cache|ohlcv[0-9]+_cache)\.pkl"
    r"|(?:bitbank_jpy_[0-9]+m_[0-9]+d|free_strategy_[A-Za-z0-9_.=-]*ohlcv_cache)\.json)\Z")
AGENT_LOG_FILE_RE = re.compile(
    r"(?:remote\.log\.[A-Za-z0-9_.=-]+|vmops_watch\.log|pytest-extra\.err"
    r"|(?:vmops|deploy|diag|run|storage|vmrun)-?[0-9]{5,}(?:[-_a-z0-9]+)?\.log"
    r"|vmops-diagnostics-[0-9]+\.log|diag-post-[0-9]+\.log"
    r"|diag(?:-job)?\.log|deploy-fail\.log|vmops-success-full\.log"
    r"|watch-main-ci\.log|ci-watch-[0-9]+\.log|vmopsci[0-9]+-watch\.log|(?:j|op)[0-9]+\.log)\Z")


class ScanIncomplete(Exception):
    pass


class CandidateTooLarge(ScanIncomplete):
    """One candidate exceeds the per-candidate entry bound."""


def _lstat(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ScanIncomplete() from exc


def _owned_dir(path, euid):
    info = _lstat(path)
    return (info is not None and stat.S_ISDIR(info.st_mode)
            and not path.is_symlink() and info.st_uid == euid)


def _owned_file(path, euid):
    info = _lstat(path)
    return (info is not None and stat.S_ISREG(info.st_mode)
            and not path.is_symlink() and info.st_uid == euid)


def _owned_candidate(path, euid):
    return _owned_dir(path, euid) or _owned_file(path, euid)


def _valid_name(name):
    return bool(NAME_RE.fullmatch(name))


def _idle_tree_probe(path, now, budget, idle_seconds=IDLE_SECONDS):
    """Return ``(idle, first_non_idle_probe)`` without exposing any path."""
    info = _lstat(path)
    if info is None:
        return False, {}
    age = now - info.st_mtime
    if age <= idle_seconds:
        return False, {"site": "root", "age": age}
    stack = [path]
    scanned = 0
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    scanned += 1
                    budget[0] += 1
                    if budget[0] > MAX_SCANNED_ENTRIES:
                        raise ScanIncomplete()
                    if scanned > MAX_ENTRIES_PER_CANDIDATE:
                        raise CandidateTooLarge()
                    try:
                        child_info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        raise ScanIncomplete() from exc
                    child_age = now - child_info.st_mtime
                    if child_age <= idle_seconds:
                        return False, {"site": "descendant", "age": child_age}
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
        except NotADirectoryError:
            return False, {}
        except FileNotFoundError:
            return False, {}
        except OSError as exc:
            raise ScanIncomplete() from exc
    return True, {}


def _idle_tree(path, now, budget, idle_seconds=IDLE_SECONDS):
    """True when path and every bounded descendant are idle for the required age."""
    idle, _probe = _idle_tree_probe(path, now, budget, idle_seconds)
    return idle


def _idle_file(path, now, idle_seconds):
    info = _lstat(path)
    return info is not None and now - info.st_mtime > idle_seconds


def _deletable_cache_file(path, euid):
    if not _owned_file(path, euid):
        return False
    info = _lstat(path)
    return info is not None and info.st_nlink == 1


def _deletable_tsuitate_work(path, euid):
    # A git checkout may hold unpushed work: never an automatic candidate.
    if _owned_dir(path, euid):
        return _lstat(path / ".git") is None
    return _deletable_cache_file(path, euid)


def _compressible_file(path, euid):
    if not _owned_file(path, euid):
        return False
    info = _lstat(path)
    if info is None or info.st_size < COMPRESSIBLE_MIN_BYTES or info.st_nlink != 1:
        return False
    return _lstat(Path(str(path) + ".gz")) is None


def _compressible_loose_file(name):
    return bool(EVAL_LOOSE_FILE_RE.fullmatch(name)
                or RUNTIME_EVIDENCE_FILE_RE.fullmatch(name)
                or AGENT_LOG_FILE_RE.fullmatch(name))


def _scan_entry(budget):
    budget[0] += 1
    if budget[0] > MAX_SCANNED_ENTRIES:
        raise ScanIncomplete()


def _direct_candidates(sys_tmp, euid, budget):
    direct = []
    overflow_children = []
    top_level = 0
    try:
        with os.scandir(sys_tmp) as entries:
            for entry in entries:
                top_level += 1
                if top_level > MAX_TOP_LEVEL_ENTRIES:
                    raise ScanIncomplete()
                _scan_entry(budget)
                name = entry.name
                if not _valid_name(name):
                    continue
                path = Path(entry.path)
                if TSUITATE_WORK_RE.fullmatch(name) and _deletable_tsuitate_work(path, euid):
                    direct.append(path)
                if (DIRECT_RE.fullmatch(name) or RUNTIME_SCRATCH_DIR_RE.fullmatch(name)
                        or REPRODUCIBLE_DIR_RE.fullmatch(name)):
                    if _owned_dir(path, euid):
                        direct.append(path)
                elif _compressible_loose_file(name):
                    if _compressible_file(path, euid):
                        direct.append(path)
                elif CACHE_FILE_RE.fullmatch(name):
                    if _deletable_cache_file(path, euid):
                        direct.append(path)
                elif EVAL_ARTIFACT_DIR_RE.fullmatch(name) and _owned_dir(path, euid):
                    try:
                        with os.scandir(path) as children:
                            for child in children:
                                _scan_entry(budget)
                                if not _valid_name(child.name):
                                    continue
                                if not EVAL_DIR_OUTPUT_RE.fullmatch(child.name):
                                    continue
                                child_path = Path(child.path)
                                if _compressible_file(child_path, euid):
                                    direct.append(child_path)
                    except FileNotFoundError:
                        continue
                    except NotADirectoryError:
                        continue
                elif OVERFLOW_ROOT_RE.fullmatch(name) and _owned_dir(path, euid):
                    try:
                        with os.scandir(path) as children:
                            for child in children:
                                _scan_entry(budget)
                                if not _valid_name(child.name):
                                    continue
                                child_path = Path(child.path)
                                if not _owned_dir(child_path, euid):
                                    continue
                                content = child_path / "content.txt"
                                info = _lstat(content)
                                if (info is not None and stat.S_ISREG(info.st_mode)
                                        and not content.is_symlink()):
                                    overflow_children.append(child_path)
                    except FileNotFoundError:
                        continue
    except OSError as exc:
        raise ScanIncomplete() from exc
    return direct + overflow_children


def _canonical_sys_tmp(sys_tmp):
    path = str(Path(sys_tmp))
    if not Path(path).is_absolute():
        raise ScanIncomplete()
    return os.path.realpath(path)


def _eval_file_candidate(parts):
    if len(parts) == 1:
        return bool(EVAL_LOOSE_FILE_RE.fullmatch(parts[0]))
    return (len(parts) == 2
            and bool(EVAL_ARTIFACT_DIR_RE.fullmatch(parts[0]))
            and bool(EVAL_DIR_OUTPUT_RE.fullmatch(parts[1])))


def classify_candidate(sys_tmp, path):
    """Return the fixed ``(family, action)`` for one canonical candidate path."""
    try:
        rel = Path(path).relative_to(Path(sys_tmp))
    except ValueError:
        return None
    parts = rel.parts
    if _eval_file_candidate(parts):
        return "evaluation_artifact", "compress"
    if len(parts) == 2:
        parent, name = parts
        if OVERFLOW_ROOT_RE.fullmatch(parent) and NAME_RE.fullmatch(name):
            return "devin_overflow", "delete"
        return None
    if len(parts) != 1:
        return None
    name = parts[0]
    if DIRECT_RE.fullmatch(name):
        return "test_artifact", "delete"
    if RUNTIME_SCRATCH_DIR_RE.fullmatch(name):
        return "runtime_scratch_dir", "delete"
    if PYTEST_VENV_DIR_RE.fullmatch(name):
        return "pytest_run", "delete"
    if REPRODUCIBLE_DIR_RE.fullmatch(name):
        return "reproducible_env", "delete"
    if CACHE_FILE_RE.fullmatch(name):
        return "cache_file", "delete"
    if TSUITATE_WORK_RE.fullmatch(name):
        return "tsuitate_work", "delete"
    if RUNTIME_EVIDENCE_FILE_RE.fullmatch(name):
        return "runtime_evidence_file", "compress"
    if AGENT_LOG_FILE_RE.fullmatch(name):
        return "agent_log_file", "compress"
    return None


def _valid_candidate(sys_tmp, path):
    return classify_candidate(sys_tmp, path) is not None


def _candidate_idle_seconds(sys_tmp, path):
    try:
        rel = Path(path).relative_to(Path(sys_tmp))
    except ValueError:
        return IDLE_SECONDS
    if len(rel.parts) == 1 and PYTEST_VENV_DIR_RE.fullmatch(rel.parts[0]):
        return PYTEST_VENV_IDLE_SECONDS
    if len(rel.parts) == 1 and REPRODUCIBLE_DIR_RE.fullmatch(rel.parts[0]):
        return REPRODUCIBLE_IDLE_SECONDS
    if len(rel.parts) == 1 and CACHE_FILE_RE.fullmatch(rel.parts[0]):
        return CACHE_FILE_IDLE_SECONDS
    if len(rel.parts) == 1 and TSUITATE_WORK_RE.fullmatch(rel.parts[0]):
        return TSUITATE_WORK_IDLE_SECONDS
    if _eval_file_candidate(rel.parts):
        return EVAL_ARTIFACT_IDLE_SECONDS
    if len(rel.parts) == 1 and _compressible_loose_file(rel.parts[0]):
        return COMPRESSIBLE_ARTIFACT_IDLE_SECONDS
    return IDLE_SECONDS


def _idle_candidate(path, now, budget, idle_seconds):
    info = _lstat(path)
    if info is None:
        return False
    if stat.S_ISREG(info.st_mode):
        return _idle_file(path, now, idle_seconds)
    if stat.S_ISDIR(info.st_mode):
        try:
            return _idle_tree(path, now, budget, idle_seconds)
        except CandidateTooLarge:
            # Free-form agent output: keep one oversized tree instead of
            # stopping every other family's cleanup.
            if TSUITATE_WORK_RE.fullmatch(Path(path).name):
                return False
            raise
    return False


def _referenced_candidate(target, candidates, sys_tmp):
    current = target.rstrip("/") or target
    prefix = sys_tmp.rstrip("/") + "/"
    while current.startswith(prefix):
        if current in candidates:
            return current
        parent = os.path.dirname(current)
        if parent == current or parent == sys_tmp.rstrip("/"):
            break
        current = parent
    return None


def _validated_candidates(sys_tmp, paths):
    sys_tmp = _canonical_sys_tmp(sys_tmp)
    candidates = set()
    for raw in paths:
        path = os.path.realpath(str(Path(raw)))
        if not _valid_candidate(sys_tmp, path):
            raise ScanIncomplete()
        candidates.add(path)
    return sys_tmp, candidates


def _reference_set(sys_tmp, candidates, include_cmdline=False):
    referenced = set()
    candidate_bytes = tuple(os.fsencode(path) for path in candidates)
    sys_tmp_bytes = os.fsencode(sys_tmp.rstrip("/") + "/")
    skipped_cmdline_pids = {os.getpid(), os.getppid()}
    proc = Path("/proc")
    if not proc.is_dir():
        return referenced
    try:
        proc_entries = list(proc.iterdir())
    except OSError as exc:
        raise ScanIncomplete() from exc
    for entry in proc_entries:
        if not entry.name.isdigit():
            continue
        if include_cmdline and int(entry.name) not in skipped_cmdline_pids:
            try:
                cmdline = (entry / "cmdline").read_bytes()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise ScanIncomplete() from exc
            if sys_tmp_bytes in cmdline:
                for candidate in candidate_bytes:
                    if candidate in cmdline:
                        referenced.add(os.fsdecode(candidate))
        targets = []
        try:
            targets.append(os.readlink(entry / "cwd"))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ScanIncomplete() from exc
        fd_dir = entry / "fd"
        try:
            fd_names = list(os.listdir(fd_dir))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ScanIncomplete() from exc
        for fd in fd_names:
            try:
                targets.append(os.readlink(fd_dir / fd))
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise ScanIncomplete() from exc
        for target in targets:
            matched = _referenced_candidate(target, candidates, sys_tmp)
            if matched is not None:
                referenced.add(matched)
    return referenced


def summarize_tsuitate_work_gate(sys_tmp, owner_uid, now=None):
    """Aggregate why top-level tsuitate work entries fail the reclaim gate.

    The result is fixed-shape and identity-free: counts and gate names only,
    never paths.  It is a pre-reference explanation, so the authoritative
    process-reference scan remains required before any deletion.  Probe age
    buckets describe the first non-idle filesystem entry encountered by the
    bounded scan, not a newest-descendant percentile distribution.
    """
    import time

    now = time.time() if now is None else now
    result = {
        "scan_complete": True,
        "reference_gate": "required",
        "idle_seconds": TSUITATE_WORK_IDLE_SECONDS,
        "seen_count": 0,
        "pre_reference_candidate_count": 0,
        "reject_type_count": 0,
        "reject_owner_count": 0,
        "reject_git_present_count": 0,
        "reject_hardlink_count": 0,
        "reject_not_idle_count": 0,
        "reject_not_idle_root_count": 0,
        "reject_not_idle_descendant_count": 0,
        "first_not_idle_probe_age_future_count": 0,
        "first_not_idle_probe_age_lt1h_count": 0,
        "first_not_idle_probe_age_1h_1d_count": 0,
        "first_not_idle_probe_age_1d_3d_count": 0,
        "reject_scan_incomplete_count": 0,
    }
    try:
        sys_tmp = _canonical_sys_tmp(sys_tmp)
    except ScanIncomplete:
        result["scan_complete"] = False
        result["reject_scan_incomplete_count"] += 1
        return result

    budget = [0]
    try:
        entries_iter = os.scandir(sys_tmp)
    except OSError:
        result["scan_complete"] = False
        result["reject_scan_incomplete_count"] += 1
        return result

    def scan_incomplete():
        result["reject_scan_incomplete_count"] += 1
        result["scan_complete"] = False

    try:
        with entries_iter:
            top_level = 0
            for entry in entries_iter:
                top_level += 1
                if top_level > MAX_TOP_LEVEL_ENTRIES:
                    scan_incomplete()
                    break
                _scan_entry(budget)
                if not TSUITATE_WORK_RE.fullmatch(entry.name):
                    continue
                result["seen_count"] += 1
                path = Path(entry.path)
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                except OSError:
                    scan_incomplete()
                    continue
                if stat.S_ISLNK(info.st_mode) or not (
                        stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    result["reject_type_count"] += 1
                    continue
                try:
                    owned = _owned_candidate(path, owner_uid)
                except ScanIncomplete:
                    scan_incomplete()
                    continue
                if not owned:
                    result["reject_owner_count"] += 1
                    continue
                if stat.S_ISDIR(info.st_mode):
                    try:
                        has_git = _lstat(path / ".git") is not None
                    except ScanIncomplete:
                        scan_incomplete()
                        continue
                    if has_git:
                        result["reject_git_present_count"] += 1
                        continue
                elif info.st_nlink != 1:
                    result["reject_hardlink_count"] += 1
                    continue
                idle_seconds = _candidate_idle_seconds(sys_tmp, os.path.realpath(path))
                try:
                    # Deliberately do not use _idle_candidate here: deletion
                    # scanning suppresses CandidateTooLarge as a keep decision,
                    # while this diagnostic must distinguish that scan bound
                    # from a genuinely recent descendant.
                    probe = {}
                    if stat.S_ISREG(info.st_mode):
                        idle = _idle_file(path, now, idle_seconds)
                        if not idle:
                            probe = {"site": "root", "age": now - info.st_mtime}
                    else:
                        idle, probe = _idle_tree_probe(path, now, budget, idle_seconds)
                except ScanIncomplete:
                    scan_incomplete()
                    continue
                if idle:
                    result["pre_reference_candidate_count"] += 1
                else:
                    result["reject_not_idle_count"] += 1
                    site = probe.get("site")
                    if site == "root":
                        result["reject_not_idle_root_count"] += 1
                    elif site == "descendant":
                        result["reject_not_idle_descendant_count"] += 1
                    probe_age = probe.get("age")
                    if type(probe_age) in (int, float) and math.isfinite(probe_age):
                        if probe_age < 0:
                            result["first_not_idle_probe_age_future_count"] += 1
                        elif probe_age < 3600:
                            result["first_not_idle_probe_age_lt1h_count"] += 1
                        elif probe_age < 86400:
                            result["first_not_idle_probe_age_1h_1d_count"] += 1
                        else:
                            result["first_not_idle_probe_age_1d_3d_count"] += 1
    except OSError:
        scan_incomplete()
    except ScanIncomplete:
        scan_incomplete()
    return result


def scan_refs(sys_tmp, paths):
    sys_tmp, candidates = _validated_candidates(sys_tmp, paths)
    return sorted(_reference_set(sys_tmp, candidates))


def scan_ready(sys_tmp, paths, owner_uid, now=None):
    import time
    now = time.time() if now is None else now
    sys_tmp, candidates = _validated_candidates(sys_tmp, paths)
    referenced = _reference_set(sys_tmp, candidates, include_cmdline=True)
    budget = [0]
    ready = []
    for raw in sorted(candidates - referenced):
        path = Path(raw)
        idle_seconds = _candidate_idle_seconds(sys_tmp, raw)
        if CACHE_FILE_RE.fullmatch(path.name) and not _deletable_cache_file(path, owner_uid):
            continue
        if (TSUITATE_WORK_RE.fullmatch(path.name) and path.parent == Path(sys_tmp)
                and not _deletable_tsuitate_work(path, owner_uid)):
            continue
        if _owned_candidate(path, owner_uid) and _idle_candidate(path, now, budget, idle_seconds):
            ready.append(raw)
    return ready


def scan(sys_tmp, owner_uid=None, now=None):
    import time
    now = time.time() if now is None else now
    sys_tmp = Path(_canonical_sys_tmp(sys_tmp))
    euid = os.geteuid() if owner_uid is None else owner_uid
    budget = [0]
    result = []
    for path in _direct_candidates(sys_tmp, euid, budget):
        idle_seconds = _candidate_idle_seconds(sys_tmp, path)
        if _idle_candidate(path, now, budget, idle_seconds):
            result.append(str(path))
    # A whole idle directory supersedes compressing files inside it.
    selected = set(result)
    return sorted(path for path in result if os.path.dirname(path) not in selected)


def scan_ready_tree(sys_tmp, owner_uid):
    candidates = scan(sys_tmp, owner_uid=owner_uid)
    return scan_ready(sys_tmp, candidates, owner_uid)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--sys-tmp", default="/tmp")
    parser.add_argument("--refs", action="store_true")
    parser.add_argument("--ready", action="store_true")
    parser.add_argument("--scan-ready", action="store_true")
    parser.add_argument("--owner-uid", type=int)
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args(argv)
    if sum((args.refs, args.ready, args.scan_ready)) > 1 or (args.scan_ready and args.paths):
        return 64
    try:
        if args.refs:
            output = scan_refs(args.sys_tmp, args.paths)
        elif args.ready:
            owner_uid = os.geteuid() if args.owner_uid is None else args.owner_uid
            output = scan_ready(args.sys_tmp, args.paths, owner_uid)
        elif args.scan_ready:
            owner_uid = os.geteuid() if args.owner_uid is None else args.owner_uid
            output = scan_ready_tree(args.sys_tmp, owner_uid)
        else:
            output = scan(args.sys_tmp)
    except ScanIncomplete:
        return 2
    for path in output:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
