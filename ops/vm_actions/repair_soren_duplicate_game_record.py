#!/usr/bin/env python3
"""Repair duplicated records for Soren game 63308 (strategy 33b5a07cadaa).

The 2026-12-22 Soviet-hold bug recorded one real game twelve times.  This
fixed owner-only operation deduplicates only that reviewed incident:

* tmp/state/rolling_scores.json entry 33b5a07cadaa
* score_history.txt and eval_score_history.txt
* the duplicate game_history archives

It is dry-run by default (APPLY=0).  APPLY=1 backs up the affected files and
moves duplicate archives into a private backup directory before rewriting.
No arbitrary input is accepted; the target hash, score and expected duplicate
count are fixed constants in this reviewed file.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path("/home/ubuntu/soren")
REPORT = Path("/tmp/docich-soren-duplicate-repair.json")

TARGET_HASH = "33b5a07cadaa"
TARGET_SCORE = 7469
EXPECTED_DUPLICATES = 12

STATE_REL = Path("tmp/state/rolling_scores.json")
CURRENT_RUN_REL = Path("tmp/state/current_strategy_run.json")
ACCUM_REL = Path("tmp/state/accumulated_games.json")
AB_GAMES_REL = Path("tmp/state/ab_games.jsonl")
SOVIET_HISTORY_REL = Path("tmp/history/soviet_creation_history.tsv")
GAME_COUNT_REL = Path("game_count.txt")
SCORE_HISTORY_REL = Path("score_history.txt")
EVAL_HISTORY_REL = Path("eval_score_history.txt")
GAME_HISTORY_REL = Path("game_history")
BACKUP_REL = Path("tmp/state/repair_backups")

MAX_STATE_BYTES = 8 * 1024 * 1024
MAX_HISTORY_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_SCAN = 256

ARCHIVE_RE = re.compile(r"^(\d{8})_(\d{6})_score(-?\d+)\.jsonl\Z")
DERIVED_KEYS = (
    "max_types",
    "frontier_hints",
    "peak_high_type_counts",
    "deadline_guard_counts",
    "deadline_guard_reason_tops",
)


def _read_regular(path: Path, limit: int) -> bytes:
    if path.is_symlink():
        raise ValueError("symlink_not_allowed")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 <= info.st_size <= limit:
            raise ValueError("file_contract")
        raw = os.read(fd, limit + 1)
        if len(raw) > limit:
            raise ValueError("file_too_large")
        return raw
    finally:
        os.close(fd)


def _atomic_write(path: Path, data: bytes, mode: int = 0o644) -> None:
    if path.is_symlink():
        raise ValueError("symlink_not_allowed")
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _nation_progress(raw: bytes):
    max_type = 0
    russia = False
    soviet = False
    peak_type_counts = {}
    deadline_guard_count = 0
    deadline_guard_reasons = {}
    try:
        text = raw.decode("utf-8", "ignore")
    except Exception:
        text = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        if row.get("record_kind") == "match_end":
            continue
        if "DEADLINE_GUARD" in str(row.get("decision_reason") or ""):
            deadline_guard_count += 1
            reason = str(row.get("decision_reason") or "")
            deadline_guard_reasons[reason] = deadline_guard_reasons.get(reason, 0) + 1
        if row.get("russia_created"):
            russia = True
        if row.get("soviet_created"):
            soviet = True
        snapshot = row.get("state_snapshot")
        if not isinstance(snapshot, dict):
            continue
        pieces = snapshot.get("pieces") or []
        if not isinstance(pieces, list):
            continue
        for piece in pieces:
            if not isinstance(piece, dict):
                continue
            try:
                t = int(piece.get("type", 0) or 0)
            except Exception:
                continue
            if t > max_type:
                max_type = t
            if t >= 10:
                same_type_count = 0
                for p in pieces:
                    if not isinstance(p, dict):
                        continue
                    try:
                        if int((p or {}).get("type", 0) or 0) == t:
                            same_type_count += 1
                    except Exception:
                        pass
                peak_type_counts[t] = max(peak_type_counts.get(t, 0), same_type_count)
            if t >= 15:
                russia = True
            if t >= 16:
                soviet = True
    peak_counts = " ".join(
        f"T{t}x{peak_type_counts[t]}" for t in sorted(peak_type_counts, reverse=True)[:4]
    ) or "none"
    frontier_hint = "no-high-type"
    if max_type >= 10:
        frontier_hint = (
            f"T{max_type}_peak={peak_type_counts.get(max_type, 0)}"
            f" prev_T{max_type - 1}_peak={peak_type_counts.get(max_type - 1, 0)}"
        )
    guard_top = ", ".join(
        f"{name}x{count}"
        for name, count in sorted(deadline_guard_reasons.items(), key=lambda item: item[1], reverse=True)[:3]
    ) or "none"
    return {
        "max_type": max_type,
        "russia": russia,
        "soviet": soviet,
        "frontier_hint": frontier_hint,
        "peak_counts": peak_counts,
        "deadline_guard_count": deadline_guard_count,
        "guard_top": guard_top,
    }


def _archive_stamp(path: Path):
    match = ARCHIVE_RE.fullmatch(path.name)
    if not match:
        return None, None
    return f"{match.group(1)}_{match.group(2)}", int(match.group(3))


def _score_line_stamp(line: str):
    parts = line.rstrip("\n").split("\t")
    if len(parts) < 2:
        return None, None
    try:
        score = int(parts[1])
    except ValueError:
        return None, None
    ts = parts[0]
    # 2026-12-22T15:02:22+0900 -> 20261222_150222
    if len(ts) < 19:
        return None, None
    stamp = ts[:19].replace("-", "").replace(":", "").replace("T", "_")
    return stamp, score


def _stamp_seconds(stamp: str):
    try:
        return int(datetime.strptime(stamp, "%Y%m%d_%H%M%S").timestamp())
    except (TypeError, ValueError):
        return None


def _stamp_matches(stamp, candidates, tolerance=5):
    seconds = _stamp_seconds(stamp)
    if seconds is None:
        return False
    for candidate in candidates:
        other = _stamp_seconds(candidate)
        if other is not None and abs(seconds - other) <= tolerance:
            return True
    return False


def _scan_archives(root: Path):
    history = root / GAME_HISTORY_REL
    files = []
    if history.is_dir():
        for path in sorted(history.iterdir()):
            if len(files) >= MAX_ARCHIVE_SCAN:
                break
            if not path.is_file() or path.is_symlink():
                continue
            stamp, score = _archive_stamp(path)
            if score == TARGET_SCORE:
                files.append(path)
    return files


def _find_duplicate_group(root: Path, rolling_archives):
    candidates = {}
    for path in _scan_archives(root):
        try:
            raw = _read_regular(path, MAX_ARCHIVE_BYTES)
        except (OSError, ValueError):
            continue
        digest = _sha256(raw)
        candidates.setdefault(digest, []).append(path)
    # Include rolling-referenced paths that may live outside game_history.
    for rel in rolling_archives:
        if not isinstance(rel, str) or not rel:
            continue
        path = (root / rel) if not os.path.isabs(rel) else Path(rel)
        if path in [p for group in candidates.values() for p in group]:
            continue
        try:
            if not path.is_file() or path.is_symlink():
                continue
            if root.resolve() not in path.resolve().parents:
                continue
            stamp, score = _archive_stamp(path)
            if score != TARGET_SCORE:
                continue
            raw = _read_regular(path, MAX_ARCHIVE_BYTES)
        except (OSError, ValueError):
            continue
        candidates.setdefault(_sha256(raw), []).append(path)
    duplicate_groups = [sorted(paths, key=lambda p: p.name) for paths in candidates.values() if len(paths) > 1]
    if len(duplicate_groups) > 1:
        return None, None, "duplicate_group_ambiguous"
    if duplicate_groups:
        group = duplicate_groups[0]
        raw = _read_regular(group[0], MAX_ARCHIVE_BYTES)
        return group, raw, "none"
    # Archives may already be pruned from game_history. The rolling window
    # still carries their fixed-shape filenames; use those names as the
    # duplicate group when every referenced file is gone.
    referenced_targets = []
    for rel in rolling_archives:
        if not isinstance(rel, str) or not rel:
            continue
        path = (root / rel) if not os.path.isabs(rel) else Path(rel)
        stamp, score = _archive_stamp(path)
        if score == TARGET_SCORE and path not in referenced_targets:
            referenced_targets.append(path)
    if len(referenced_targets) > 1:
        group = sorted(referenced_targets, key=lambda p: p.name)
        existing = [p for p in group if p.is_file() and not p.is_symlink()]
        if existing:
            raw = _read_regular(existing[0], MAX_ARCHIVE_BYTES)
        else:
            raw = None
        return group, raw, "none"
    # Already repaired or never duplicated: find the single referenced archive.
    for rel in rolling_archives:
        if not isinstance(rel, str) or not rel:
            continue
        path = (root / rel) if not os.path.isabs(rel) else Path(rel)
        try:
            if not path.is_file() or path.is_symlink():
                continue
            if root.resolve() not in path.resolve().parents:
                continue
            stamp, score = _archive_stamp(path)
            if score != TARGET_SCORE:
                continue
            raw = _read_regular(path, MAX_ARCHIVE_BYTES)
            return [path], raw, "none"
        except (OSError, ValueError):
            continue
    if len(referenced_targets) == 1:
        return [referenced_targets[0]], None, "none"
    return [], None, "none"


def _preferred_keep_path(root: Path, group, rolling_archives):
    # Prefer the archive named by the single ab_games.jsonl record for the game.
    ab_path = root / AB_GAMES_REL
    if ab_path.is_file() and not ab_path.is_symlink():
        try:
            raw = _read_regular(ab_path, MAX_STATE_BYTES).decode("utf-8", "ignore")
            for line in raw.splitlines():
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if not isinstance(rec, dict):
                    continue
                if str(rec.get("hash") or "") != TARGET_HASH:
                    continue
                if rec.get("score") != TARGET_SCORE:
                    continue
                base = str(rec.get("archive") or "")
                if not base:
                    continue
                for path in group:
                    if path.name == base:
                        return path
        except (OSError, ValueError):
            pass
    for rel in rolling_archives:
        if not isinstance(rel, str) or not rel:
            continue
        for path in group:
            if path.name == rel or str(path).endswith("/" + rel):
                return path
    return group[0]


def _tail_equal(values, expected, k):
    if not isinstance(values, list) or len(values) < k:
        return False
    return all(values[-k + i] == expected for i in range(k))


def _tail_count(values, predicate):
    if not isinstance(values, list):
        return 0
    count = 0
    for value in reversed(values):
        if predicate(value):
            count += 1
        else:
            break
    return count


def _remove_tail(values, count):
    if count <= 0:
        return list(values or [])
    if not isinstance(values, list) or count > len(values):
        raise ValueError("array_contract")
    return list(values[:-count])


def _empty_report(apply=False):
    return {
        "schema": 1,
        "operation": "soren_duplicate_repair",
        "apply": bool(apply),
        "completed_at": int(time.time()),
        "status": "refused",
        "reason": "unexpected_failure",
        "target_hash": TARGET_HASH,
        "duplicate_count": 0,
        "rolling_found": False,
        "rolling_games_total_before": 0,
        "rolling_games_total_after": 0,
        "rolling_scores_len_before": 0,
        "rolling_scores_len_after": 0,
        "rolling_archives_len_before": 0,
        "rolling_archives_len_after": 0,
        "rolling_progress_len": 0,
        "rolling_max_types_len": 0,
        "rolling_scores_tail_target_count": 0,
        "rolling_soviet_before": 0,
        "rolling_soviet_after": 0,
        "rolling_russia_before": 0,
        "rolling_russia_after": 0,
        "score_history_score_count_before": 0,
        "score_history_score_count_after": 0,
        "eval_history_dup_count_before": 0,
        "eval_history_dup_count_after": 0,
        "archive_files_before": 0,
        "archive_files_after": 0,
        "backup_created": False,
        "files_rewritten": 0,
        "archives_removed": 0,
        "current_run_target": False,
        "accumulated_target": False,
        "archive_referenced_elsewhere": False,
        "game_count_before": 0,
        "game_count_after": 0,
        "ab_games_target_count": 0,
        "soviet_history_target_count": 0,
    }


def _plan(root: Path):
    report = _empty_report(apply=False)
    state_path = root / STATE_REL
    try:
        state_raw = _read_regular(state_path, MAX_STATE_BYTES)
        state = json.loads(state_raw.decode("utf-8"))
    except Exception:
        report["reason"] = "state_missing"
        return report, None
    if not isinstance(state, dict):
        report["reason"] = "state_missing"
        return report, None
    entry = state.get(TARGET_HASH)
    if not isinstance(entry, dict):
        report["reason"] = "target_missing"
        return report, None
    report["rolling_found"] = True
    archives = entry.get("_recent_archives")
    archives = archives if isinstance(archives, list) else []
    scores = entry.get("scores")
    scores = scores if isinstance(scores, list) else []
    report["rolling_games_total_before"] = int(entry.get("games_total", len(scores)) or 0)
    report["rolling_scores_len_before"] = len(scores)
    report["rolling_archives_len_before"] = len(archives)
    report["rolling_progress_len"] = len(entry.get("progress")) if isinstance(entry.get("progress"), list) else 0
    report["rolling_max_types_len"] = len(entry.get("max_types")) if isinstance(entry.get("max_types"), list) else 0
    report["rolling_soviet_before"] = int(entry.get("soviet_count", 0) or 0)
    report["rolling_russia_before"] = int(entry.get("russia_count", 0) or 0)
    report["rolling_scores_tail_target_count"] = _tail_count(
        scores, lambda value: isinstance(value, int) and value == TARGET_SCORE
    )

    group, archive_raw, group_reason = _find_duplicate_group(root, archives)
    if group_reason != "none":
        report["reason"] = group_reason
        return report, None
    k = len(group)
    report["duplicate_count"] = k
    if k == 0:
        # No archive found; the remaining history files can still be checked.
        pass
    if k not in (0, 1, EXPECTED_DUPLICATES):
        report["reason"] = "duplicate_count_unexpected"
        return report, None
    keep_path = group[0] if k <= 1 else _preferred_keep_path(root, group, archives)
    existing_group = [p for p in group if p.is_file() and not p.is_symlink()]
    report["archive_files_before"] = len(existing_group)
    if existing_group:
        report["archive_files_after"] = 1
    else:
        report["archive_files_after"] = 0
    if archive_raw is not None:
        progress = _nation_progress(archive_raw)
        if progress["max_type"] < 16 or not progress["soviet"]:
            report["reason"] = "archive_mismatch"
            return report, None
    else:
        progress = {
            "max_type": 16,
            "russia": True,
            "soviet": True,
            "frontier_hint": "no-high-type",
            "peak_counts": "none",
            "deadline_guard_count": 0,
            "guard_top": "none",
        }

    # Rolling entry plan.
    group_names = {path.name for path in group}
    rolling_group_indices = [
        idx for idx, rel in enumerate(archives)
        if isinstance(rel, str) and (Path(rel).name in group_names)
    ]
    rolling_duplicate_count = len(rolling_group_indices)
    if rolling_duplicate_count not in (0, 1, EXPECTED_DUPLICATES):
        report["reason"] = "rolling_mismatch"
        return report, None
    remove_count = max(0, rolling_duplicate_count - 1)
    target_eval_score = None
    if remove_count and len(scores) != len(archives):
        report["reason"] = "rolling_mismatch"
        return report, None
    if remove_count:
        duplicate_scores = [scores[idx] for idx in rolling_group_indices]
        if any(value != duplicate_scores[0] for value in duplicate_scores[1:]):
            report["reason"] = "rolling_mismatch"
            return report, None
        target_eval_score = duplicate_scores[0]
        report["rolling_scores_tail_target_count"] = sum(
            1 for value in duplicate_scores if value == duplicate_scores[0]
        )
    for key in ("progress",) + DERIVED_KEYS:
        values = entry.get(key)
        if remove_count and isinstance(values, list) and values and len(values) != len(archives):
            report["reason"] = "rolling_mismatch"
            return report, None

    new_archives = list(archives)
    if remove_count:
        keep_rel = None
        for idx in rolling_group_indices:
            rel = archives[idx]
            if isinstance(rel, str) and Path(rel).name == keep_path.name:
                keep_rel = rel
                break
        if keep_rel is None:
            keep_rel = archives[rolling_group_indices[0]]
        # Drop duplicate refs, keep the preferred one at the first position.
        first_idx = rolling_group_indices[0]
        rebuilt = []
        for idx, rel in enumerate(archives):
            if idx in rolling_group_indices:
                if idx == first_idx:
                    rebuilt.append(keep_rel)
                continue
            rebuilt.append(rel)
        new_archives = rebuilt
    drop_indices = set(rolling_group_indices[1:]) if remove_count else set()

    def _drop_duplicate_indices(values):
        if not isinstance(values, list):
            return values
        if not drop_indices:
            return list(values)
        return [value for idx, value in enumerate(values) if idx not in drop_indices]

    new_scores = _drop_duplicate_indices(scores)
    new_entry = dict(entry)
    new_entry["_recent_archives"] = new_archives
    new_entry["scores"] = new_scores
    new_entry["games_total"] = max(0, int(entry.get("games_total", len(scores)) or 0) - remove_count)
    if isinstance(entry.get("progress"), list):
        new_entry["progress"] = _drop_duplicate_indices(entry["progress"])
    for key in DERIVED_KEYS:
        if isinstance(entry.get(key), list):
            new_entry[key] = _drop_duplicate_indices(entry[key])
    if remove_count:
        # The duplicated game 63308 is the Soviet founding game, so every
        # duplicate contributed both russia and soviet to these counters.
        new_entry["russia_count"] = max(0, int(entry.get("russia_count", 0) or 0) - remove_count)
        new_entry["soviet_count"] = max(0, int(entry.get("soviet_count", 0) or 0) - remove_count)
    report["rolling_games_total_after"] = int(new_entry.get("games_total", 0) or 0)
    report["rolling_scores_len_after"] = len(new_scores)
    report["rolling_archives_len_after"] = len(new_archives)
    report["rolling_soviet_after"] = int(new_entry.get("soviet_count", 0) or 0)
    report["rolling_russia_after"] = int(new_entry.get("russia_count", 0) or 0)

    # score_history / eval_score_history plan.
    score_path = root / SCORE_HISTORY_REL
    eval_path = root / EVAL_HISTORY_REL
    try:
        score_raw = _read_regular(score_path, MAX_HISTORY_BYTES)
        eval_raw = _read_regular(eval_path, MAX_HISTORY_BYTES)
    except Exception:
        report["reason"] = "score_history_mismatch"
        return report, None
    score_lines = score_raw.decode("utf-8", "ignore").splitlines(keepends=True)
    eval_lines = eval_raw.decode("utf-8", "ignore").splitlines(keepends=True)
    target_stamps = set()
    for path in group:
        stamp, _ = _archive_stamp(path)
        if stamp:
            target_stamps.add(stamp)
    all_score_indices = []
    for idx, line in enumerate(score_lines):
        stamp, score = _score_line_stamp(line)
        if score != TARGET_SCORE or stamp is None:
            continue
        all_score_indices.append(idx)
    if len(all_score_indices) in (1, EXPECTED_DUPLICATES):
        score_indices = list(all_score_indices)
    else:
        score_indices = []
        for idx in all_score_indices:
            stamp, _ = _score_line_stamp(score_lines[idx])
            if not target_stamps or _stamp_matches(stamp, target_stamps):
                score_indices.append(idx)
    report["score_history_score_count_before"] = len(score_indices)
    if k == 0 and not target_stamps:
        report["reason"] = "archive_mismatch"
        return report, None
    if len(score_indices) not in (1, EXPECTED_DUPLICATES):
        report["reason"] = "score_history_mismatch"
        return report, None
    score_remove_indices = set(score_indices[1:]) if len(score_indices) > 1 else set()
    new_score_lines = [line for idx, line in enumerate(score_lines) if idx not in score_remove_indices]
    report["score_history_score_count_after"] = len(score_indices) - len(score_remove_indices)

    score_dup_stamps = set()
    for idx in score_indices:
        stamp, _ = _score_line_stamp(score_lines[idx])
        if stamp:
            score_dup_stamps.add(stamp)
    eval_indices = []
    if target_eval_score is not None:
        eval_indices = [
            idx for idx, line in enumerate(eval_lines)
            if _score_line_stamp(line)[1] == target_eval_score
        ]
    else:
        # Already-repaired rolling has no duplicate refs. Find any eval value
        # that still appears the full duplicate count near this game's
        # score_history timestamp; otherwise it is clean. Do not scan the
        # entire multi-year eval history: ordinary repeated eval values can
        # legitimately occur dozens of times across unrelated games.
        by_value = {}
        window_seconds = []
        for idx in score_indices:
            stamp, _ = _score_line_stamp(score_lines[idx])
            seconds = _stamp_seconds(stamp) if stamp else None
            if seconds is not None:
                window_seconds.append(seconds)
        for idx, line in enumerate(eval_lines):
            stamp, value = _score_line_stamp(line)
            if value is None or stamp is None:
                continue
            seconds = _stamp_seconds(stamp)
            if seconds is None:
                continue
            if window_seconds and not any(abs(seconds - target) <= 900 for target in window_seconds):
                continue
            by_value.setdefault(value, []).append(idx)
        duplicate_values = [
            indices for indices in by_value.values()
            if len(indices) >= EXPECTED_DUPLICATES
        ]
        if len(duplicate_values) > 1:
            report["reason"] = "eval_history_mismatch"
            return report, None
        if duplicate_values:
            eval_indices = duplicate_values[0]
    if not eval_indices and target_eval_score is None:
        # Nothing to deduplicate in the eval history.
        eval_remove_indices = set()
        report["eval_history_dup_count_before"] = 0
        report["eval_history_dup_count_after"] = 0
    else:
        if len(eval_indices) not in (1, EXPECTED_DUPLICATES):
            report["reason"] = "eval_history_mismatch"
            return report, None
        eval_remove_indices = set(eval_indices[1:]) if len(eval_indices) > 1 else set()
        report["eval_history_dup_count_before"] = len(eval_indices)
        report["eval_history_dup_count_after"] = len(eval_indices) - len(eval_remove_indices)
    report["eval_history_dup_count_before"] = len(eval_indices)
    new_eval_lines = [line for idx, line in enumerate(eval_lines) if idx not in eval_remove_indices]

    # Other fixed state references.
    current_path = root / CURRENT_RUN_REL
    if current_path.is_file():
        try:
            current = json.loads(_read_regular(current_path, MAX_STATE_BYTES).decode("utf-8"))
            report["current_run_target"] = isinstance(current, dict) and str(current.get("hash") or "") == TARGET_HASH
        except Exception:
            pass
    accum_path = root / ACCUM_REL
    if accum_path.is_file():
        try:
            accum = json.loads(_read_regular(accum_path, MAX_STATE_BYTES).decode("utf-8"))
            report["accumulated_target"] = isinstance(accum, dict) and str(accum.get("hash") or "") == TARGET_HASH
        except Exception:
            pass
    ab_path = root / AB_GAMES_REL
    if ab_path.is_file():
        try:
            ab_raw = _read_regular(ab_path, MAX_STATE_BYTES).decode("utf-8", "ignore")
            count = 0
            for line in ab_raw.splitlines():
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict) and str(rec.get("hash") or "") == TARGET_HASH and rec.get("score") == TARGET_SCORE:
                    count += 1
            report["ab_games_target_count"] = count
        except (OSError, ValueError):
            pass
    soviet_path = root / SOVIET_HISTORY_REL
    if soviet_path.is_file():
        try:
            soviet_raw = _read_regular(soviet_path, MAX_HISTORY_BYTES).decode("utf-8", "ignore")
            report["soviet_history_target_count"] = sum(
                1 for line in soviet_raw.splitlines() if "\t7469\t" in line
            )
        except (OSError, ValueError):
            pass
    game_count_path = root / GAME_COUNT_REL
    if game_count_path.is_file():
        try:
            report["game_count_before"] = int(_read_regular(game_count_path, 1024).decode("ascii").strip() or "0")
        except (OSError, ValueError):
            pass
    report["game_count_after"] = report["game_count_before"]

    if report["current_run_target"]:
        report["reason"] = "current_run_target"
        return report, None
    if report["accumulated_target"]:
        report["reason"] = "accumulated_target"
        return report, None
    # Check that the archives we would remove are not referenced by other state.
    remove_paths = [
        path for path in existing_group
        if path.name != keep_path.name and path != keep_path
    ]
    if remove_paths:
        for rel_path, limit in (
            (CURRENT_RUN_REL, MAX_STATE_BYTES),
            (ACCUM_REL, MAX_STATE_BYTES),
            (AB_GAMES_REL, MAX_STATE_BYTES),
        ):
            path = root / rel_path
            if not path.is_file():
                continue
            try:
                text = _read_regular(path, limit).decode("utf-8", "ignore")
            except (OSError, ValueError):
                continue
            for removed in remove_paths:
                if removed.name in text:
                    report["archive_referenced_elsewhere"] = True
                    break
            if report["archive_referenced_elsewhere"]:
                break
    if report["archive_referenced_elsewhere"]:
        report["reason"] = "archive_referenced_elsewhere"
        return report, None

    changes_needed = bool(
        remove_count
        or score_remove_indices
        or eval_remove_indices
        or len(remove_paths) > 0
    )
    plan = {
        "state_path": state_path,
        "state_raw": state_raw,
        "state": state,
        "new_entry": new_entry,
        "score_path": score_path,
        "score_raw": score_raw,
        "new_score_raw": "".join(new_score_lines).encode("utf-8"),
        "eval_path": eval_path,
        "eval_raw": eval_raw,
        "new_eval_raw": "".join(new_eval_lines).encode("utf-8"),
        "remove_paths": remove_paths,
        "keep_path": keep_path,
        "changes_needed": changes_needed,
    }
    if not changes_needed:
        report["status"] = "already_clean"
        report["reason"] = "already_clean"
        return report, plan
    report["status"] = "planned"
    report["reason"] = "dry_run"
    return report, plan


def _apply_plan(root: Path, report, plan):
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup_dir = root / BACKUP_REL / f"soren_duplicate_{stamp}_{os.getpid()}"
    backup_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    (backup_dir / "archives").mkdir(mode=0o700)
    # Back up state and history files first.
    for name, path, raw in (
        ("rolling_scores.json", plan["state_path"], plan["state_raw"]),
        ("score_history.txt", plan["score_path"], plan["score_raw"]),
        ("eval_score_history.txt", plan["eval_path"], plan["eval_raw"]),
    ):
        fd = os.open(backup_dir / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    report["backup_created"] = True

    written = []
    try:
        # Rewrite rolling_scores.json with CAS retry.
        new_state = dict(plan["state"])
        new_state[TARGET_HASH] = plan["new_entry"]
        new_state_raw = json.dumps(new_state).encode("utf-8")
        state_path = plan["state_path"]
        mode = stat.S_IMODE(state_path.stat().st_mode)
        for attempt in range(3):
            current = _read_regular(state_path, MAX_STATE_BYTES)
            if current != plan["state_raw"]:
                time.sleep(0.2)
                continue
            _atomic_write(state_path, new_state_raw, mode)
            written.append((state_path, plan["state_raw"], mode))
            report["files_rewritten"] += 1
            break
        else:
            report["reason"] = "concurrent_update"
            return report

        # score_history.txt CAS rewrite.
        for attempt in range(3):
            current = _read_regular(plan["score_path"], MAX_HISTORY_BYTES)
            if current != plan["score_raw"]:
                time.sleep(0.2)
                continue
            _atomic_write(plan["score_path"], plan["new_score_raw"], stat.S_IMODE(plan["score_path"].stat().st_mode))
            written.append((plan["score_path"], plan["score_raw"], stat.S_IMODE(plan["score_path"].stat().st_mode)))
            report["files_rewritten"] += 1
            break
        else:
            report["reason"] = "concurrent_update"
            _restore(written)
            return report

        # eval_score_history.txt CAS rewrite.
        for attempt in range(3):
            current = _read_regular(plan["eval_path"], MAX_HISTORY_BYTES)
            if current != plan["eval_raw"]:
                time.sleep(0.2)
                continue
            _atomic_write(plan["eval_path"], plan["new_eval_raw"], stat.S_IMODE(plan["eval_path"].stat().st_mode))
            written.append((plan["eval_path"], plan["eval_raw"], stat.S_IMODE(plan["eval_path"].stat().st_mode)))
            report["files_rewritten"] += 1
            break
        else:
            report["reason"] = "concurrent_update"
            _restore(written)
            return report

        # Move duplicate archives into the private backup directory.
        for path in plan["remove_paths"]:
            dest = backup_dir / "archives" / path.name
            if dest.exists():
                raise ValueError("backup_collision")
            os.replace(path, dest)
            report["archives_removed"] += 1
        report["status"] = "applied"
        report["reason"] = "applied"
        return report
    except Exception:
        _restore(written)
        report["status"] = "refused"
        report["reason"] = "write_failed"
        return report


def _restore(written):
    for path, raw, mode in reversed(written):
        try:
            _atomic_write(path, raw, mode)
        except Exception:
            pass


def _write_report(report) -> None:
    data = json.dumps(report, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(data) > 4096:
        raise ValueError("report_too_large")
    fd, tmp_name = tempfile.mkstemp(prefix=REPORT.name + ".", dir=str(REPORT.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, REPORT)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv:
        return 64
    apply_raw = (os.environ.get("APPLY") or "0").strip()
    if apply_raw not in ("0", "1"):
        return 2
    apply = apply_raw == "1"
    try:
        report, plan = _plan(ROOT)
        report["apply"] = apply
        report["completed_at"] = int(time.time())
        if apply and plan is not None and plan.get("changes_needed"):
            report = _apply_plan(ROOT, report, plan)
            report["completed_at"] = int(time.time())
        _write_report(report)
        return 0
    except Exception as exc:
        fallback = _empty_report(apply)
        fallback["completed_at"] = int(time.time())
        name = type(exc).__name__
        if name == "IndexError":
            fallback["reason"] = "plan_exception_index"
        elif name in ("AttributeError", "TypeError"):
            fallback["reason"] = "plan_exception_type"
        elif name in ("ValueError", "KeyError"):
            fallback["reason"] = "plan_exception_value"
        else:
            fallback["reason"] = "unexpected_failure"
        try:
            _write_report(fallback)
        except Exception:
            return 4
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
