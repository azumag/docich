#!/usr/bin/env python3
"""State machine for the outbound chat queue.

The queue remains file based so the existing shell workers can operate it, but
claim/finalize transitions are centralized here.  A processing item whose owner
disappears is never re-sent automatically: once the provider result is
uncertain it moves to ``unknown`` and requires human/provider reconciliation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any

SCHEMA = 1
STATES = ("pending", "processing", "sent", "failed", "unknown", "dlq", "expired")
ACTIVE_STATES = ("pending", "processing")
DEFAULT_PRIORITY = 5
DEFAULT_TTL_SEC = 3600.0
DEFAULT_LEASE_SEC = 120.0
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_MAX_COUNT = 200
DEFAULT_MAX_BYTES = 256 * 1024
DEFAULT_HIGH_WATERMARK = 90.0
DEFAULT_LOW_WATERMARK = 70.0
PRESSURE_MARKER = ".capacity_pressure"
LOCK_DIR = ".enqueue.lock"
_LOCK_TIMEOUT_SEC = 5.0
_LOCK_STALE_SEC = 30.0
_PRIORITY_RE = re.compile(r"^[0-9]+$")
_LEADING_TIMESTAMP_RE = re.compile(r"^([0-9]+)")
_SAFE_SOURCE_RE = re.compile(r"[^A-Za-z0-9_.:-]")


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _now() -> float:
    return time.time()


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _ensure_dirs(queue: Path) -> None:
    for state in STATES:
        (queue / state).mkdir(parents=True, exist_ok=True)
    (queue / "meta").mkdir(parents=True, exist_ok=True)
    (queue / "dedup").mkdir(parents=True, exist_ok=True)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (".%s.tmp.%d" % (path.name, os.getpid()))
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _meta_path(queue: Path, item_id: str) -> Path:
    return queue / "meta" / (item_id + ".json")


def _load_meta(queue: Path, item_id: str) -> dict[str, Any] | None:
    path = _meta_path(queue, item_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save_meta(queue: Path, meta: dict[str, Any]) -> None:
    meta["schema"] = SCHEMA
    meta["updated_at"] = _now()
    _atomic_write(_meta_path(queue, str(meta["id"])), json.dumps(meta, ensure_ascii=False, sort_keys=True) + "\n")


def _legacy_priority_and_time(path: Path) -> tuple[int, float]:
    name = path.name
    stem = name[:-4] if name.endswith(".msg") else name
    timestamp_token, separator, remainder = stem.partition("_")
    priority = DEFAULT_PRIORITY
    if separator and "_" in remainder:
        _source, _sep, priority_text = remainder.rpartition("_")
        if _PRIORITY_RE.fullmatch(priority_text):
            priority = int(priority_text)
    try:
        stat = path.stat()
        enqueued = stat.st_mtime
    except OSError:
        enqueued = _now()
    return priority, enqueued


def _ensure_meta(queue: Path, state: str, path: Path) -> dict[str, Any]:
    existing = _load_meta(queue, path.name)
    if existing is not None:
        return existing
    priority, enqueued = _legacy_priority_and_time(path)
    meta: dict[str, Any] = {
        "schema": SCHEMA,
        "id": path.name,
        "source": "legacy",
        "priority": priority,
        # Legacy rows predate the TTL contract.  Drain them safely instead of
        # silently discarding user-visible messages during migration.
        "ttl": 0,
        "coalesce_key": "",
        "state": state,
        "owner": "",
        "generation": 1,
        "attempt": 0,
        "idempotency_key": "legacy-" + _md5(path.name),
        "enqueued_at": enqueued,
        "created_by_migration": True,
    }
    _save_meta(queue, meta)
    return meta


def _items(queue: Path, state: str) -> list[Path]:
    try:
        return [path for path in (queue / state).glob("*.msg") if path.is_file()]
    except OSError:
        return []


def _pending_sort_key(path: Path) -> tuple[int, int, str]:
    name = path.name
    stem = name[:-4] if name.endswith(".msg") else name
    timestamp_token, separator, remainder = stem.partition("_")
    match = _LEADING_TIMESTAMP_RE.match(timestamp_token)
    if match:
        enqueue_time = int(match.group(1))
    else:
        try:
            enqueue_time = path.stat().st_mtime_ns
        except OSError:
            enqueue_time = 0
    priority = DEFAULT_PRIORITY
    if separator and "_" in remainder:
        _source, _sep, priority_text = remainder.rpartition("_")
        if _PRIORITY_RE.fullmatch(priority_text):
            priority = int(priority_text)
    return priority, enqueue_time, name


def _lease_path(queue: Path, item_id: str) -> Path:
    return queue / "processing" / (item_id + ".lease")


def _read_lease(queue: Path, item_id: str) -> dict[str, Any] | None:
    try:
        data = json.loads(_lease_path(queue, item_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _remove_lease(queue: Path, item_id: str) -> None:
    try:
        _lease_path(queue, item_id).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _move_item(queue: Path, item_id: str, source_state: str, target_state: str,
               meta: dict[str, Any], *, owner: str = "", lease_expires_at: float = 0,
               reason: str = "") -> bool:
    current = _load_meta(queue, item_id)
    if current is not None:
        if current.get("state") != source_state:
            return False
    source = queue / source_state / item_id
    target = queue / target_state / item_id
    source_existed = source.exists()
    moved = False
    try:
        os.replace(source, target)
        moved = True
    except FileNotFoundError:
        if source_existed:
            # A competing transition won the atomic rename after our state
            # check.  Do not overwrite its newer metadata with a stale outcome.
            return False
        # The state machine can still complete the metadata transition when the
        # payload was already removed by an operator.  This keeps a missing
        # payload from resurrecting as a retry later.
        moved = False
    except OSError:
        return False

    meta["state"] = target_state
    meta["owner"] = owner
    meta["lease_expires_at"] = lease_expires_at
    if reason:
        meta["last_reason"] = reason
    if target_state not in ("processing",):
        meta["processing_finished_at"] = _now() if source_state == "processing" else meta.get("processing_finished_at", 0)
    _save_meta(queue, meta)
    if target_state != "processing":
        _remove_lease(queue, item_id)
    return moved or not source.exists()


def _state_counts(queue: Path) -> dict[str, int]:
    return {state: len(_items(queue, state)) for state in STATES}


def _active_stats(queue: Path) -> tuple[int, int, float | None]:
    count = 0
    bytes_total = 0
    oldest: float | None = None
    for state in ACTIVE_STATES:
        for path in _items(queue, state):
            count += 1
            try:
                stat = path.stat()
                bytes_total += stat.st_size
                oldest = stat.st_mtime if oldest is None else min(oldest, stat.st_mtime)
            except OSError:
                pass
    return count, bytes_total, oldest


def _watermarks() -> tuple[int, int, float, float]:
    max_count = _int_env("OUTBOUND_CHAT_MAX_COUNT", DEFAULT_MAX_COUNT)
    max_bytes = _int_env("OUTBOUND_CHAT_MAX_BYTES", DEFAULT_MAX_BYTES)
    high = _float_env("OUTBOUND_CHAT_HIGH_WATERMARK_PCT", DEFAULT_HIGH_WATERMARK)
    low = _float_env("OUTBOUND_CHAT_LOW_WATERMARK_PCT", DEFAULT_LOW_WATERMARK)
    if high < 0:
        high = DEFAULT_HIGH_WATERMARK
    if low < 0:
        low = DEFAULT_LOW_WATERMARK
    if low > high:
        low = high
    return max_count, max_bytes, high, low


def _utilization(count: int, bytes_total: int, max_count: int, max_bytes: int) -> float:
    values: list[float] = []
    if max_count > 0:
        values.append(count / float(max_count))
    if max_bytes > 0:
        values.append(bytes_total / float(max_bytes))
    return max(values, default=0.0) * 100.0


def _update_pressure(queue: Path) -> bool:
    max_count, max_bytes, high, low = _watermarks()
    count, bytes_total, _oldest = _active_stats(queue)
    marker = queue / PRESSURE_MARKER
    util = _utilization(count, bytes_total, max_count, max_bytes)
    pressure = marker.exists()
    if pressure and util <= low:
        try:
            marker.unlink()
        except OSError:
            pass
        pressure = False
    elif not pressure and util >= high:
        try:
            _atomic_write(marker, str(_now()) + "\n")
        except OSError:
            pass
        pressure = True
    return pressure


def _expire_or_recover(queue: Path, *, now: float | None = None, lease_sec: float | None = None) -> dict[str, int]:
    _ensure_dirs(queue)
    now = _now() if now is None else now
    lease_sec = _float_env("OUTBOUND_CHAT_LEASE_SEC", DEFAULT_LEASE_SEC) if lease_sec is None else lease_sec
    expired = 0
    unknown = 0

    for path in list(_items(queue, "pending")):
        meta = _ensure_meta(queue, "pending", path)
        if meta.get("state") != "pending":
            if meta.get("state") != "processing":
                continue
            # A crash in the move→metadata part of a retry transition can leave
            # the payload back in pending while the metadata still says
            # processing.  The payload location is authoritative for this known
            # provider failure; make the item claimable again instead of
            # stranding it forever.
            meta["state"] = "pending"
            meta["owner"] = ""
            meta["lease_expires_at"] = 0
            _save_meta(queue, meta)
        try:
            payload_mtime = path.stat().st_mtime
        except OSError:
            payload_mtime = now
        ttl = float(meta.get("ttl") or 0)
        enqueued = float(meta.get("enqueued_at") or payload_mtime)
        if ttl > 0 and now - enqueued > ttl:
            if _move_item(queue, path.name, "pending", "expired", meta, reason="ttl_expired"):
                expired += 1

    for path in list(_items(queue, "processing")):
        meta = _ensure_meta(queue, "processing", path)
        ttl = float(meta.get("ttl") or 0)
        try:
            payload_mtime = path.stat().st_mtime
        except OSError:
            payload_mtime = now
        if meta.get("state") != "processing":
            if meta.get("state") != "pending":
                continue
            # A producer/consumer killed in the small rename→metadata window can
            # leave the payload in processing while its metadata still says
            # pending.  The payload location is authoritative; re-materialize it
            # as an ownerless processing claim so the missing-lease recovery
            # below moves it to unknown instead of leaving it stuck forever.
            meta["state"] = "processing"
            meta["owner"] = ""
            meta["claimed_at"] = now
            meta["lease_expires_at"] = 0
            _save_meta(queue, meta)
        enqueued = float(meta.get("enqueued_at") or payload_mtime)
        lease = _read_lease(queue, path.name)
        lease_expires = float(meta.get("lease_expires_at") or 0)
        if lease is not None:
            try:
                lease_expires = max(lease_expires, float(lease.get("expires_at") or 0))
            except (TypeError, ValueError):
                pass
        try:
            claim_reference = float(meta.get("claimed_at") or payload_mtime)
        except (TypeError, ValueError):
            claim_reference = payload_mtime
        claim_age = now - claim_reference
        if ttl > 0 and now - enqueued > ttl:
            # The provider result is uncertain once transmission may have
            # started.  Expiry never turns an in-flight item into a retry.
            if _move_item(queue, path.name, "processing", "unknown", meta,
                          reason="ttl_expired_in_processing"):
                unknown += 1
        elif lease_expires > 0 and lease_expires <= now:
            if _move_item(queue, path.name, "processing", "unknown", meta,
                          reason="lease_expired"):
                unknown += 1
        elif lease is None and claim_age > lease_sec:
            if _move_item(queue, path.name, "processing", "unknown", meta,
                          reason="lease_missing"):
                unknown += 1

    _update_pressure(queue)
    return {"expired": expired, "unknown": unknown}


def _dedup_identity(message: str, source: str, priority: str, delivery_key: str) -> str:
    identity = source + "\x1f" + priority + "\x1f" + message
    if delivery_key:
        identity += "\x1fdelivery_key\x1f" + delivery_key
    return _md5(identity)


def _cleanup_dedup_markers(queue: Path, now: float) -> None:
    ttl = _int_env("OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC", 30)
    if ttl <= 0:
        return
    try:
        markers = list((queue / "dedup").iterdir())
    except OSError:
        return
    for marker in markers:
        try:
            if not marker.is_dir():
                continue
            if now - marker.stat().st_mtime > ttl:
                shutil.rmtree(marker, ignore_errors=True)
        except OSError:
            pass


def _claim_dedup(queue: Path, message: str, source: str, priority: str, delivery_key: str) -> bool:
    """Return True when this enqueue is a fresh claim, False when coalesced."""
    ttl = _int_env("OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC", 30)
    if ttl <= 0:
        return True
    key = _dedup_identity(message, source, priority, delivery_key)
    marker = queue / "dedup" / key
    now = _now()
    try:
        marker.mkdir(parents=True, exist_ok=False)
        _atomic_write(marker / "ts", str(int(now)) + "\n")
        return True
    except FileExistsError:
        pass
    except OSError:
        return True
    try:
        age = now - marker.stat().st_mtime
    except OSError:
        age = ttl + 1
    if age <= ttl:
        return False
    # Refresh an expired marker by remove+mkdir so only one concurrent
    # producer can reclaim it.  The loser is coalesced rather than double-posted.
    try:
        try:
            (marker / "ts").unlink()
        except FileNotFoundError:
            pass
        marker.rmdir()
        marker.mkdir()
        _atomic_write(marker / "ts", str(int(now)) + "\n")
        return True
    except (FileExistsError, OSError):
        return False


def _capacity_admission(queue: Path, message_bytes: int) -> tuple[bool, str]:
    max_count, max_bytes, high, _low = _watermarks()
    count, bytes_total, _oldest = _active_stats(queue)
    if max_count > 0 and count + 1 > max_count:
        _update_pressure(queue)
        return False, "count_capacity"
    if max_bytes > 0 and bytes_total + message_bytes > max_bytes:
        _update_pressure(queue)
        return False, "bytes_capacity"
    current = _utilization(count, bytes_total, max_count, max_bytes)
    if (queue / PRESSURE_MARKER).exists() or current >= high:
        try:
            _atomic_write(queue / PRESSURE_MARKER, str(_now()) + "\n")
        except OSError:
            pass
        return False, "high_watermark"
    return True, "capacity_ok"


_LOCK_OWNER_PREFIX = ".owner."
_LOCK_RECOVERY_DIR = ".enqueue.lock.recovering"


def _lock_identity(lock: Path) -> tuple[int, int]:
    stat = lock.stat()
    return stat.st_dev, stat.st_ino


def _new_lock_owner_token() -> str:
    return "%s%d.%d.%s" % (
        _LOCK_OWNER_PREFIX,
        os.getpid(),
        time.time_ns(),
        os.urandom(6).hex(),
    )


def _lock_recovery_marker(queue: Path) -> Path:
    return queue / _LOCK_RECOVERY_DIR


def _recovery_marker_active(marker: Path, now: float) -> bool:
    try:
        return now - marker.stat().st_mtime <= _LOCK_STALE_SEC
    except OSError:
        return False


def _claim_lock_recovery(queue: Path, now: float) -> Path | None:
    marker = _lock_recovery_marker(queue)
    for _attempt in range(2):
        try:
            marker.mkdir()
            return marker
        except FileExistsError:
            try:
                age = now - marker.stat().st_mtime
            except OSError:
                continue
            if age <= _LOCK_STALE_SEC:
                return None
            try:
                marker.rmdir()
            except OSError:
                return None
        except OSError:
            return None
    return None


def _owner_tokens(lock: Path) -> list[Path]:
    try:
        return sorted(
            child for child in lock.iterdir()
            if child.is_file() and child.name.startswith(_LOCK_OWNER_PREFIX)
        )
    except OSError:
        return []


def _recover_stale_enqueue_lock(queue: Path, lock: Path, now: float) -> None:
    marker = _claim_lock_recovery(queue, now)
    if marker is None:
        return
    detached_token: Path | None = None
    try:
        try:
            if now - lock.stat().st_mtime <= _LOCK_STALE_SEC:
                return
        except OSError:
            return
        tokens = _owner_tokens(lock)
        for token in tokens:
            try:
                if now - token.stat().st_mtime <= _LOCK_STALE_SEC:
                    return
            except OSError:
                return
        if tokens:
            detached_token = queue / (".enqueue.owner.%d.%d" % (os.getpid(), time.time_ns()))
            try:
                os.rename(tokens[0], detached_token)
            except OSError:
                return
        quarantine = queue / (".enqueue.lock.recovered.%d.%d" % (os.getpid(), time.time_ns()))
        try:
            os.rename(lock, quarantine)
        except OSError:
            return
        shutil.rmtree(quarantine, ignore_errors=True)
    finally:
        if detached_token is not None:
            try:
                detached_token.unlink()
            except OSError:
                pass
        try:
            marker.rmdir()
        except OSError:
            pass


def _write_lock_owner_token(lock: Path, token: str) -> bool:
    path = lock / token
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write((token + "\n").encode("ascii"))
    except OSError:
        return False
    return True


def _discard_unvalidated_lock(lock: Path, token: str, identity: tuple[int, int]) -> None:
    try:
        if _lock_identity(lock) != identity:
            return
    except OSError:
        return
    try:
        (lock / token).unlink()
    except OSError:
        pass
    try:
        lock.rmdir()
    except OSError:
        pass


def _validate_new_enqueue_lock(queue: Path, lock: Path, token: str, identity: tuple[int, int], now: float) -> bool:
    try:
        if _lock_identity(lock) != identity:
            return False
        if {child.name for child in lock.iterdir()} != {token}:
            return False
    except OSError:
        return False
    return not _recovery_marker_active(_lock_recovery_marker(queue), now)


def _acquire_enqueue_lock(queue: Path):
    lock = queue / LOCK_DIR
    deadline = _now() + _LOCK_TIMEOUT_SEC
    while True:
        now = _now()
        try:
            lock.mkdir()
            identity = _lock_identity(lock)
            token = _new_lock_owner_token()
            if _write_lock_owner_token(lock, token) and _validate_new_enqueue_lock(queue, lock, token, identity, now):
                return lock, token, identity
            _discard_unvalidated_lock(lock, token, identity)
            if now >= deadline:
                return None
            time.sleep(0.02)
        except FileExistsError:
            try:
                if now - lock.stat().st_mtime > _LOCK_STALE_SEC:
                    # The critical section is small and bounded; a lock this old
                    # belongs to a killed producer.
                    _recover_stale_enqueue_lock(queue, lock, now)
                    continue
            except OSError:
                pass
            if now >= deadline:
                return None
            time.sleep(0.02)
        except OSError:
            return None


def _release_enqueue_lock(lock_handle) -> None:
    if lock_handle is None:
        return
    lock, token, identity = lock_handle
    try:
        if _lock_identity(lock) != identity:
            return
    except OSError:
        return
    try:
        (lock / token).unlink()
    except OSError:
        return
    try:
        lock.rmdir()
    except OSError:
        pass


def _enqueue(args: argparse.Namespace) -> int:
    queue = Path(args.queue_dir)
    _ensure_dirs(queue)
    message = args.message
    source = args.source or "unknown"
    priority = args.priority or "5"
    delivery_key = args.delivery_key or ""
    result = "rejected"
    if not message or not source:
        print(result)
        return 1
    if args.pause_marker and Path(args.pause_marker).exists():
        print("deferred")
        return 0
    lock = _acquire_enqueue_lock(queue)
    if lock is None:
        print("deferred")
        return 0
    try:
        _expire_or_recover(queue)
        _cleanup_dedup_markers(queue, _now())
        encoded = (message + "\n").encode("utf-8")
        admitted, _reason = _capacity_admission(queue, len(encoded))
        if not admitted:
            print("deferred")
            return 0
        if not _claim_dedup(queue, message, source, priority, delivery_key):
            print("coalesced")
            return 0

        ts = time.time_ns()
        safe_source = _SAFE_SOURCE_RE.sub("_", source)
        if delivery_key:
            delivery_id = _md5(message + "\x1f" + delivery_key)
            ts_text = "%d-%s" % (ts, delivery_id)
        else:
            ts_text = str(ts)
        filename = "%s_%s_%s.msg" % (ts_text, safe_source, priority)
        now = _now()
        ttl = _float_env("OUTBOUND_CHAT_ITEM_TTL_SEC", DEFAULT_TTL_SEC)
        meta = {
            "schema": SCHEMA,
            "id": filename,
            "source": source,
            "priority": int(priority) if priority.isdigit() else DEFAULT_PRIORITY,
            "ttl": ttl,
            "coalesce_key": delivery_key,
            "state": "pending",
            "owner": "",
            "generation": 1,
            "attempt": 0,
            "idempotency_key": _md5(delivery_key or (source + "\x1f" + message)),
            "enqueued_at": now,
        }
        pending = queue / "pending" / filename
        tmp = queue / "pending" / ("." + filename + ".tmp")
        try:
            tmp.write_bytes(encoded)
            _save_meta(queue, meta)
            os.replace(tmp, pending)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            try:
                _meta_path(queue, filename).unlink()
            except OSError:
                pass
            print("rejected")
            return 1
        result = "accepted"
        print(result)
        return 0
    finally:
        _release_enqueue_lock(lock)


def _claim(args: argparse.Namespace) -> int:
    queue = Path(args.queue_dir)
    _ensure_dirs(queue)
    lease_sec = float(args.lease_sec)
    now = _now()
    _expire_or_recover(queue, now=now, lease_sec=lease_sec)
    candidates = sorted(_items(queue, "pending"), key=_pending_sort_key)
    for candidate in candidates:
        meta = _ensure_meta(queue, "pending", candidate)
        target = queue / "processing" / candidate.name
        try:
            os.rename(candidate, target)
        except FileNotFoundError:
            continue
        except OSError:
            continue
        owner = args.owner
        lease_expires = now + lease_sec
        lease = {
            "owner": owner,
            "claimed_at": now,
            "expires_at": lease_expires,
            "pid": os.getpid(),
        }
        try:
            _atomic_write(_lease_path(queue, candidate.name), json.dumps(lease, sort_keys=True) + "\n")
        except OSError:
            # A claim without a lease is still owned by the rename winner.  The
            # recovery pass will make it unknown after the lease window rather
            # than re-sending it.
            pass
        meta["state"] = "processing"
        meta["owner"] = owner
        meta["lease_expires_at"] = lease_expires
        meta["claimed_at"] = now
        _save_meta(queue, meta)
        print(candidate.name)
        return 0
    return 1


def _finish(args: argparse.Namespace) -> int:
    queue = Path(args.queue_dir)
    _ensure_dirs(queue)
    item_id = args.item_id
    processing = queue / "processing" / item_id
    meta = _load_meta(queue, item_id)
    if meta is None:
        if processing.exists():
            meta = _ensure_meta(queue, "processing", processing)
        else:
            return 1
    if meta.get("state") != "processing":
        return 3
    owner = str(meta.get("owner") or "")
    if owner and args.owner and owner != args.owner:
        return 3

    outcome = args.outcome
    if outcome == "retry":
        meta["attempt"] = int(meta.get("attempt") or 0) + 1
        if meta["attempt"] >= int(args.max_attempts):
            target = "dlq"
            reason = "max_attempts"
        else:
            target = "pending"
            reason = "provider_failed"
    elif outcome in ("sent", "failed", "unknown", "dlq", "expired"):
        target = outcome
        reason = outcome
    else:
        return 2
    ok = _move_item(queue, item_id, "processing", target, meta, reason=reason)
    _update_pressure(queue)
    return 0 if ok else 1


def _reap(args: argparse.Namespace) -> int:
    queue = Path(args.queue_dir)
    result = _expire_or_recover(queue)
    print(json.dumps(result, sort_keys=True))
    return 0


def _owners(queue: Path) -> list[str]:
    owners: list[str] = []
    for path in _items(queue, "processing"):
        meta = _ensure_meta(queue, "processing", path)
        owner = str(meta.get("owner") or "")
        if owner and owner not in owners:
            owners.append(owner)
    return owners


def _status_payload(queue: Path) -> dict[str, Any]:
    _ensure_dirs(queue)
    _expire_or_recover(queue)
    counts = _state_counts(queue)
    active_count, active_bytes, oldest = _active_stats(queue)
    max_count, max_bytes, high, low = _watermarks()
    now = _now()
    return {
        "counts": counts,
        "active": {"count": active_count, "bytes": active_bytes},
        "oldest_age_sec": int(now - oldest) if oldest is not None else None,
        "pressure": (queue / PRESSURE_MARKER).exists(),
        "owners": _owners(queue),
        "capacity": {
            "max_count": max_count,
            "max_bytes": max_bytes,
            "high_watermark_pct": high,
            "low_watermark_pct": low,
            "utilization_pct": round(_utilization(active_count, active_bytes, max_count, max_bytes), 2),
        },
    }


def _status(args: argparse.Namespace) -> int:
    payload = _status_payload(Path(args.queue_dir))
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return 0


def _summary(args: argparse.Namespace) -> int:
    payload = _status_payload(Path(args.queue_dir))
    counts = payload["counts"]
    oldest = payload["oldest_age_sec"]
    owner = ",".join(payload["owners"]) or "none"
    print(
        "pending={pending} proc={processing} sent={sent} failed={failed} "
        "unknown={unknown} dlq={dlq} expired={expired} oldest={oldest} "
        "pressure={pressure} owner={owner}".format(
            pending=counts["pending"], processing=counts["processing"], sent=counts["sent"],
            failed=counts["failed"], unknown=counts["unknown"], dlq=counts["dlq"],
            expired=counts["expired"], oldest="-" if oldest is None else str(oldest) + "s",
            pressure="on" if payload["pressure"] else "off", owner=owner,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="outbound_queue_state.py")
    sub = parser.add_subparsers(dest="command", required=True)

    enqueue = sub.add_parser("enqueue")
    enqueue.add_argument("--queue-dir", required=True)
    enqueue.add_argument("--message", required=True)
    enqueue.add_argument("--source", default="unknown")
    enqueue.add_argument("--priority", default="5")
    enqueue.add_argument("--delivery-key", default="")
    enqueue.add_argument("--pause-marker", default="")
    enqueue.set_defaults(func=_enqueue)

    claim = sub.add_parser("claim")
    claim.add_argument("--queue-dir", required=True)
    claim.add_argument("--owner", required=True)
    claim.add_argument("--lease-sec", type=float, default=DEFAULT_LEASE_SEC)
    claim.set_defaults(func=_claim)

    finish = sub.add_parser("finish")
    finish.add_argument("--queue-dir", required=True)
    finish.add_argument("--item-id", required=True)
    finish.add_argument("--owner", required=True)
    finish.add_argument("--outcome", required=True,
                        choices=("sent", "retry", "failed", "unknown", "dlq", "expired"))
    finish.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS)
    finish.set_defaults(func=_finish)

    reap = sub.add_parser("reap")
    reap.add_argument("--queue-dir", required=True)
    reap.set_defaults(func=_reap)

    status = sub.add_parser("status")
    status.add_argument("--queue-dir", required=True)
    status.set_defaults(func=_status)

    summary = sub.add_parser("summary")
    summary.add_argument("--queue-dir", required=True)
    summary.set_defaults(func=_summary)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
