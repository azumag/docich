"""Crash-safe primitives and replace-mode coordinator for game switching.

P0 (:class:`GameSwitchStore`) establishes the canonical state, locking,
generation allocation and request-receipt contracts.

P1 (:class:`GameSwitchCoordinator`) drives those contracts through the
design's replace-mode state machine. Requests that arrive while another
transition owns the canonical driver slot are recorded as durable FIFO
receipts and claimed only after the current transition reaches a stable phase.

The coordinator runs every adapter call inside a bounded worker thread so a
hung adapter cannot hold the exclusive game-switch lock forever.  Adapters
must additionally respect the monotonic deadline passed to each call.
"""
from __future__ import annotations

import copy
import contextvars
import datetime as dt
import fcntl
import hashlib
import importlib
import inspect
import json
import math
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterator, Mapping, Protocol, runtime_checkable

from .watchdog import next_rotation_game

from .naming import (
    NameValidationError,
    runtime_directory,
    runtime_id_generation,
    runtime_names,
    validate_game_name,
    validate_runtime_id,
)
from .teardown_evidence import TeardownEvidence, bind_recorder
from .hanjuku_family import SPEEDRUN, is_hanjuku, module
from .hanjuku_log_retention import prune_completed  # family: original-only
from .browser_profile_retention import prune_retired as prune_browser_profiles
from .retire_marker import RetireMarkerError, write_retire_marker
from .log_redaction import redact_log_detail


SCHEMA_VERSION = 2
RECEIPT_SCHEMA_VERSION = 1
STATE_FILE = "game_switch.json"
LOCK_FILE = "locks/game-switch.lock"
REQUESTS_DIR = "game-switch/requests"

PHASES = frozenset(
    {
        "idle",
        "validating",
        "preparing",
        "draining",
        "quiescing",
        "starting",
        "probing",
        "committing",
        "ready",
        "stopping",
        "rolling_back",
        "failed",
        "recovery_required",
    }
)
OPERATIONS = frozenset({"start", "stop", "switch", "restart", "rotate", "recover"})
TERMINAL_RECEIPT_STATUSES = frozenset({"succeeded", "failed", "rolled_back"})
QUEUED_RECEIPT_STATUS = "queued"

CrashHook = Callable[[str, Path], None]


class GameSwitchError(RuntimeError):
    """Base error for the game-switch contract."""


class StateCorruptError(GameSwitchError):
    """The canonical state cannot be trusted and must fail closed."""


class GameSwitchBusyError(GameSwitchError):
    """Another process currently holds the switch lock."""


class RequestConflictError(GameSwitchError):
    """A request id was reused with a different payload."""


class InvalidTransitionError(GameSwitchError):
    """The requested state transition is not valid from the current phase."""


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


# An in-progress canonical phase that has not been written for this long can
# no longer have a live driver: claims write the canonical before each retry
# and the whole transition is bounded by the switch timeout, so silence beyond
# this bound means the owner died mid-phase.  The bound is deliberately far
# above the default switch timeout so a slow but live boundary is untouched.
_STALE_IN_PROGRESS_S = 600.0


def _stale_in_progress(updated_at: object, *, now: float | None = None) -> bool:
    """True when a canonical in-progress phase has gone silent too long."""

    if not isinstance(updated_at, str) or not updated_at:
        return True
    try:
        last = dt.datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=dt.timezone.utc)
    reference = dt.datetime.fromtimestamp(
        now if now is not None else time.time(), tz=dt.timezone.utc
    )
    return (reference - last).total_seconds() > _STALE_IN_PROGRESS_S


def _wall_deadline_expired(value: object) -> bool:
    """Return true for an invalid or elapsed canonical wall-clock deadline."""

    if not isinstance(value, str) or not value:
        return True
    try:
        deadline = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return True
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.now(dt.timezone.utc) >= deadline


def _wall_deadline_remaining_s(value: object) -> float | None:
    """Return seconds left on an optional validated wall-clock deadline."""

    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise StateCorruptError("request receiptのhard deadlineが不正です")
    try:
        deadline = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise StateCorruptError("request receiptのhard deadlineが不正です") from exc
    if deadline.tzinfo is None:
        raise StateCorruptError("request receiptのhard deadlineにtimezoneがありません")
    return (deadline.astimezone(dt.timezone.utc) - dt.datetime.now(dt.timezone.utc)).total_seconds()


def _safe_detail(exc: BaseException) -> str:
    return str(exc).replace("\n", " ")[:240]


def _sanitize_log_detail(detail: str | None) -> str | None:
    """Redact complete input before enforcing the event log's 240-char limit."""

    return _safe_detail(redact_log_detail(detail)) if detail else None


def _prepare_private_dir(path: Path) -> None:
    missing: list[Path] = []
    cursor = path
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    for created in reversed(missing):
        os.chmod(created, 0o700)
        _fsync_directory(created)
        _fsync_directory(created.parent)


def _fsync_directory(path: Path) -> None:
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_json(
    path: Path,
    payload: Mapping[str, object],
    *,
    crash_hook: CrashHook | None = None,
) -> None:
    """Durably replace a private JSON file in the documented commit order."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    temporary_path = Path(temporary)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            # Same bytes as json.dump, which never uses the C encoder.
            stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if crash_hook is not None:
            crash_hook("after_file_fsync", path)
        os.replace(temporary_path, path)
        if crash_hook is not None:
            crash_hook("after_replace", path)
        _fsync_directory(path.parent)
        if crash_hook is not None:
            crash_hook("after_directory_fsync", path)
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


def validate_request_id(request_id: str) -> str:
    try:
        parsed = uuid.UUID(str(request_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise NameValidationError("request_id はUUIDで指定してください") from exc
    canonical = str(parsed)
    if str(request_id).lower() != canonical:
        raise NameValidationError("request_id は標準UUID形式で指定してください")
    return canonical


def new_request_id() -> str:
    return str(uuid.uuid4())


def new_runtime_id(generation: int) -> str:
    runtime_names(generation)  # validates generation
    return f"g{generation}-{secrets.token_hex(4)}"


def validate_request(operation: str, target: str | None) -> tuple[str, str | None]:
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise NameValidationError("operation が不正です")
    if target is not None:
        target = validate_game_name(target)
    if operation in {"start", "switch", "restart"} and target is None:
        raise NameValidationError(f"{operation} にはtarget gameが必要です")
    if operation in {"stop", "recover", "rotate"} and target is not None:
        raise NameValidationError(f"{operation} にはtarget gameを指定できません")
    return operation, target


def _initial_state() -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "revision": 0,
        "phase": "idle",
        "operation": None,
        "request_id": None,
        "deadline_at": None,
        "next_generation": 1,
        "active": None,
        "candidate": None,
        "previous": None,
        "retiring": [],
        "last_result": None,
        "last_error": None,
        "updated_at": _utc_now(),
    }


def _runtime_generations(state: Mapping[str, object]) -> list[int]:
    values: list[int] = []
    for key in ("active", "candidate", "previous"):
        value = state.get(key)
        if isinstance(value, dict) and isinstance(value.get("generation"), int):
            values.append(value["generation"])
    retiring = state.get("retiring")
    if isinstance(retiring, list):
        for value in retiring:
            if isinstance(value, dict) and isinstance(value.get("generation"), int):
                values.append(value["generation"])
    return values


def _validate_runtime(value: object, label: str) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise StateCorruptError(f"{label} はobjectまたはnullである必要があります")
    required = {
        "game",
        "adapter",
        "generation",
        "runtime_id",
        "lease_id",
        "game_window",
        "agent_window",
        "adapter_session",
        "started_at",
    }
    missing = sorted(required - value.keys())
    if missing:
        raise StateCorruptError(f"{label} に必須項目がありません: {missing}")
    try:
        validate_game_name(value["game"])
        validate_runtime_id(value["runtime_id"])
        names = runtime_names(value["generation"])
    except (NameValidationError, TypeError) as exc:
        raise StateCorruptError(f"{label} の識別子が不正です: {_safe_detail(exc)}") from exc
    if runtime_id_generation(value["runtime_id"]) != value["generation"]:
        raise StateCorruptError(f"{label}.runtime_id がgenerationと一致しません")
    if value["game_window"] != names.game_window:
        raise StateCorruptError(f"{label}.game_window がgenerationと一致しません")
    if value["agent_window"] != names.agent_window:
        raise StateCorruptError(f"{label}.agent_window がgenerationと一致しません")
    if value["adapter_session"] != names.adapter_session:
        raise StateCorruptError(f"{label}.adapter_session がgenerationと一致しません")
    if not isinstance(value["adapter"], str) or not value["adapter"]:
        raise StateCorruptError(f"{label}.adapter が不正です")
    if value["lease_id"] is not None:
        try:
            validate_request_id(value["lease_id"])
        except NameValidationError as exc:
            raise StateCorruptError(f"{label}.lease_id が不正です") from exc
    if not isinstance(value["started_at"], str) or not value["started_at"]:
        raise StateCorruptError(f"{label}.started_at が不正です")


def validate_state(state: Mapping[str, object]) -> None:
    required = {
        "schema_version",
        "revision",
        "phase",
        "operation",
        "request_id",
        "deadline_at",
        "next_generation",
        "active",
        "candidate",
        "previous",
        "retiring",
        "last_result",
        "last_error",
        "updated_at",
    }
    missing = sorted(required - state.keys())
    if missing:
        raise StateCorruptError(f"canonical stateに必須項目がありません: {missing}")
    if state.get("schema_version") != SCHEMA_VERSION:
        raise StateCorruptError("未対応のgame_switch schemaです")
    revision = state.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise StateCorruptError("revision が不正です")
    phase = state.get("phase")
    if phase not in PHASES:
        raise StateCorruptError("phase が不正です")
    operation = state.get("operation")
    if operation is not None and operation not in OPERATIONS:
        raise StateCorruptError("operation が不正です")
    request_id = state.get("request_id")
    if request_id is not None:
        try:
            validate_request_id(request_id)
        except NameValidationError as exc:
            raise StateCorruptError("request_id が不正です") from exc
    in_progress_phases = PHASES - {"idle", "ready", "failed", "recovery_required"}
    if phase in in_progress_phases and (operation is None or request_id is None):
        raise StateCorruptError("進行中phaseにはoperationとrequest_idが必要です")
    if phase in {"idle", "ready"} and (operation is not None or request_id is not None):
        raise StateCorruptError("安定phaseではoperationとrequest_idを保持できません")
    if (operation is None) != (request_id is None):
        raise StateCorruptError("operationとrequest_idは同時に設定または解除してください")
    next_generation = state.get("next_generation")
    if (
        not isinstance(next_generation, int)
        or isinstance(next_generation, bool)
        or next_generation < 1
    ):
        raise StateCorruptError("next_generation が不正です")
    for label in ("active", "candidate", "previous"):
        _validate_runtime(state.get(label), label)
    retiring = state.get("retiring")
    if not isinstance(retiring, list):
        raise StateCorruptError("retiring はlistである必要があります")
    for index, runtime in enumerate(retiring):
        _validate_runtime(runtime, f"retiring[{index}]")
    active = state.get("active")
    candidate = state.get("candidate")
    previous = state.get("previous")
    if phase == "idle" and any(value is not None for value in (active, candidate, previous)):
        raise StateCorruptError("idle phaseはruntimeを保持できません")
    if phase == "ready" and (active is None or candidate is not None or previous is not None):
        raise StateCorruptError("ready phaseはactiveだけを保持する必要があります")
    if phase in {"validating", "stopping"} and candidate is not None:
        raise StateCorruptError(f"{phase} phaseはcandidateを保持できません")
    if phase == "draining" and (
        active is None or candidate is not None or previous is not None
    ):
        raise StateCorruptError(
            "draining phaseは旧activeだけを保持する必要があります"
        )
    runtime_generations: list[int] = []
    for runtime in [active, candidate, previous, *retiring]:
        if isinstance(runtime, dict):
            runtime_generations.append(int(runtime["generation"]))
    if len(runtime_generations) != len(set(runtime_generations)):
        raise StateCorruptError("runtime generationが重複しています")
    generations = _runtime_generations(state)
    if generations and next_generation <= max(generations):
        raise StateCorruptError("next_generation が既存generationより先へ進んでいません")
    if not isinstance(state.get("updated_at"), str):
        raise StateCorruptError("updated_at が不正です")


class GameSwitchLock:
    def __init__(self, state_dir: Path):
        self.path = Path(state_dir) / LOCK_FILE
        self._file = None
        self.exclusive: bool | None = None

    def acquire(self, *, exclusive: bool, blocking: bool = False) -> "GameSwitchLock":
        if self._file is not None:
            raise RuntimeError("game switch lock は既に取得済みです")
        _prepare_private_dir(self.path.parent)
        lock_file = self.path.open("a+", encoding="utf-8")
        os.chmod(self.path, 0o600)
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if not blocking:
            operation |= fcntl.LOCK_NB
        try:
            fcntl.flock(lock_file.fileno(), operation)
        except BlockingIOError as exc:
            holder = self._read_holder(lock_file)
            lock_file.close()
            detail = "ゲーム切替が進行中です"
            if holder:
                detail += f"（直近の排他保持: {holder}）"
            raise GameSwitchBusyError(detail) from exc
        self._file = lock_file
        self.exclusive = exclusive
        if exclusive:
            self._record_holder()
        return self

    def _record_holder(self) -> None:
        """Leave the last exclusive holder's identity in the lock file.

        ``flock`` alone cannot answer "who is busy"; recording the holder
        here lets a failed acquisition say which process held the lock
        (#2937).  Best-effort only — the lock itself is unchanged.
        """

        if self._file is None:
            return
        try:
            self._file.seek(0)
            existing = self._file.read().strip()
            if existing:
                try:
                    holder = json.loads(existing)
                except ValueError:
                    holder = None
                if isinstance(holder, dict) and holder.get("pid") == os.getpid():
                    # Same process re-acquiring keeps its first sighting; a
                    # rewrite would only churn the timestamp and make the
                    # record look like a fresh contention point.
                    return
            self._file.seek(0)
            self._file.truncate()
            json.dump(
                {
                    "pid": os.getpid(),
                    "acquired_at": _utc_now(),
                },
                self._file,
                sort_keys=True,
            )
            self._file.flush()
            os.fsync(self._file.fileno())
        except OSError:
            pass

    def _read_holder(self, lock_file) -> str | None:
        try:
            lock_file.seek(0)
            raw = lock_file.read().strip()
        except OSError:
            return None
        if not raw:
            return None
        try:
            holder = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(holder, dict):
            return None
        pid = holder.get("pid")
        acquired_at = holder.get("acquired_at")
        if not isinstance(pid, int):
            return None
        return f"pid={pid} acquired_at={acquired_at}"

    def release(self) -> None:
        if self._file is None:
            return
        try:
            fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file.close()
            self._file = None
            self.exclusive = None

    def __enter__(self) -> "GameSwitchLock":
        if self._file is None:
            self.acquire(exclusive=True)
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.release()


class CanonicalStateStore:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / STATE_FILE

    def load(self) -> tuple[dict[str, object], bool]:
        if not self.path.is_file():
            return _initial_state(), True
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StateCorruptError(f"canonical stateを読み込めません: {_safe_detail(exc)}") from exc
        if not isinstance(raw, dict):
            raise StateCorruptError("canonical stateはJSON objectである必要があります")
        schema = raw.get("schema_version")
        if schema != SCHEMA_VERSION:
            raise StateCorruptError("未対応または欠落したgame_switch schemaです")
        validate_state(raw)
        return raw, False

    def save(
        self,
        state: Mapping[str, object],
        *,
        increment_revision: bool = True,
        crash_hook: CrashHook | None = None,
    ) -> dict[str, object]:
        saved = copy.deepcopy(dict(state))
        if increment_revision:
            saved["revision"] = int(saved.get("revision", 0)) + 1
        saved["schema_version"] = SCHEMA_VERSION
        saved["updated_at"] = _utc_now()
        validate_state(saved)
        atomic_write_json(self.path, saved, crash_hook=crash_hook)
        return saved

    def initialize(self, *, crash_hook: CrashHook | None = None) -> dict[str, object]:
        state, needs_write = self.load()
        if needs_write:
            state = self.save(state, crash_hook=crash_hook)
        return state

    def transition(
        self,
        expected_phases: set[str] | frozenset[str],
        phase: str,
        *,
        updates: Mapping[str, object] | None = None,
        crash_hook: CrashHook | None = None,
    ) -> dict[str, object]:
        if phase not in PHASES:
            raise InvalidTransitionError(f"未知のphaseです: {phase}")
        state, _migrated = self.load()
        if state["phase"] not in expected_phases:
            raise InvalidTransitionError(
                f"phase {state['phase']} から {phase} へ遷移できません"
            )
        next_state = copy.deepcopy(state)
        next_state["phase"] = phase
        if updates:
            for key, value in updates.items():
                if key in {"schema_version", "revision", "updated_at"}:
                    raise InvalidTransitionError(f"coordinator管理項目は直接更新できません: {key}")
                next_state[key] = copy.deepcopy(value)
        return self.save(next_state, crash_hook=crash_hook)


def _request_payload_hash(operation: str, target: str | None, payload: Mapping[str, object]) -> str:
    encoded = json.dumps(
        {"operation": operation, "target": target, "payload": payload},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_receipt(
    receipt: Mapping[str, object],
    state_dir: Path,
    *,
    expected_request_id: str | None = None,
) -> None:
    required = {
        "schema_version",
        "request_id",
        "operation",
        "target",
        "payload_hash",
        "generation",
        "runtime_id",
        "runtime_dir",
        "game_window",
        "agent_window",
        "adapter_session",
        "status",
        "result",
        "created_at",
        "updated_at",
    }
    missing = sorted(required - receipt.keys())
    if missing:
        raise StateCorruptError(f"request receiptに必須項目がありません: {missing}")
    if (type(receipt.get("schema_version")) is not int
            or receipt["schema_version"] != RECEIPT_SCHEMA_VERSION):
        raise StateCorruptError("request receiptのschemaが不正です")
    try:
        request_id = validate_request_id(receipt.get("request_id"))
    except NameValidationError as exc:
        raise StateCorruptError("request receiptのIDが不正です") from exc
    if expected_request_id is not None and request_id != validate_request_id(expected_request_id):
        raise StateCorruptError("request receiptのIDがファイル名と一致しません")
    try:
        validate_request(receipt.get("operation"), receipt.get("target"))
    except NameValidationError as exc:
        raise StateCorruptError("request receiptのoperation/targetが不正です") from exc
    generation = receipt.get("generation")
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
        raise StateCorruptError("request receiptのgenerationが不正です")
    payload_hash = receipt.get("payload_hash")
    if (
        not isinstance(payload_hash, str)
        or len(payload_hash) != 64
        or any(ch not in "0123456789abcdef" for ch in payload_hash)
    ):
        raise StateCorruptError("request receiptのpayload hashが不正です")
    boundary_extension = receipt.get("allow_boundary_timeout_extension")
    if boundary_extension is not None and type(boundary_extension) is not bool:
        raise StateCorruptError("request receiptのboundary timeout policyが不正です")
    hard_deadline_at = receipt.get("hard_deadline_at")
    if hard_deadline_at is not None:
        _wall_deadline_remaining_s(hard_deadline_at)
        if boundary_extension is not False:
            raise StateCorruptError("request receiptのhard deadline policyが不正です")
    try:
        runtime_id = validate_runtime_id(receipt.get("runtime_id"))
        names = runtime_names(generation)
        expected_dir = runtime_directory(Path(state_dir), runtime_id)
    except (NameValidationError, TypeError) as exc:
        raise StateCorruptError("request receiptのruntime identityが不正です") from exc
    if runtime_id_generation(runtime_id) != generation:
        raise StateCorruptError("request receiptのruntime_idがgenerationと一致しません")
    if receipt.get("runtime_dir") != str(expected_dir):
        raise StateCorruptError("request receiptのruntime_dirが不正です")
    if receipt.get("game_window") != names.game_window:
        raise StateCorruptError("request receiptのgame_windowが不正です")
    if receipt.get("agent_window") != names.agent_window:
        raise StateCorruptError("request receiptのagent_windowが不正です")
    if receipt.get("adapter_session") != names.adapter_session:
        raise StateCorruptError("request receiptのadapter_sessionが不正です")
    status = receipt.get("status")
    if status not in {"allocating", "accepted", QUEUED_RECEIPT_STATUS, *TERMINAL_RECEIPT_STATUSES}:
        raise StateCorruptError("request receiptのstatusが不正です")
    result = receipt.get("result")
    if status in TERMINAL_RECEIPT_STATUSES:
        if not isinstance(result, dict):
            raise StateCorruptError("terminal request receiptにはresult objectが必要です")
    elif result is not None:
        raise StateCorruptError("非terminal request receiptのresultはnullである必要があります")
    for label in ("created_at", "updated_at"):
        if not isinstance(receipt.get(label), str) or not receipt.get(label):
            raise StateCorruptError(f"request receiptの{label}が不正です")


RUNTIME_IDENTITY_KEYS = ("game", "adapter", "runtime_id", "generation", "lease_id")


def committed_retirement_result(
    runtime: Mapping[str, object],
    receipt: Mapping[str, object] | None,
    *,
    require_terminal: bool = True,
) -> Mapping[str, object] | None:
    """Validate the immutable normal-commit proof on a retiring runtime.

    The canonical commit and its terminal receipt bind *both* runtime
    identities to the original request. Neither current active nor
    last_result is authority for delayed retirement. An accepted receipt is
    usable only by the locked coordinator to close the commit/receipt crash
    window, never directly by an adapter to authorize a stop.
    """
    if "retirement" not in runtime:
        return None
    result = runtime["retirement"]
    if not isinstance(result, dict) or not isinstance(receipt, Mapping):
        raise StateCorruptError("retirement commit/receiptがありません")
    # This proof boundary can also be called with a receipt already in memory.
    if (type(receipt.get("schema_version")) is not int
            or receipt["schema_version"] != RECEIPT_SCHEMA_VERSION):
        raise StateCorruptError("retirement receiptのschemaが不正です")
    source = result.get("source_runtime")
    active = result.get("active_runtime")
    if (not isinstance(source, dict) or set(source) != set(RUNTIME_IDENTITY_KEYS)
            or type(source.get("generation")) is not int
            or source != {key: runtime.get(key) for key in RUNTIME_IDENTITY_KEYS}
            or not isinstance(active, dict)
            or set(active) != {"game", "runtime_id", "generation", "lease_id"}
            or type(active.get("generation")) is not int
            or type(result.get("generation")) is not int
            or result["generation"] != active["generation"]
            or active["generation"] <= source["generation"]):
        raise StateCorruptError("retirement source/destination identityが一致しません")
    try:
        request_id = validate_request_id(result.get("request_id"))
        validate_game_name(source["game"])
        validate_game_name(active["game"])
        validate_request_id(active["lease_id"])
        if source["lease_id"] is not None:
            validate_request_id(source["lease_id"])
        if (runtime_id_generation(source["runtime_id"]) != source["generation"]
                or runtime_id_generation(active["runtime_id"]) != active["generation"]):
            raise NameValidationError("retirement generation mismatch")
    except (NameValidationError, TypeError) as exc:
        raise StateCorruptError("retirement identityの形式が不正です") from exc
    operation = result.get("operation")
    if (operation not in {"start", "switch", "restart", "rotate"}
            or result.get("status") != "succeeded"
            or result.get("from_game") != source["game"]
            or result.get("to_game") != active["game"]
            or receipt.get("request_id") != request_id
            or receipt.get("operation") != operation
            or receipt.get("target") != (None if operation == "rotate" else active["game"])
            or type(receipt.get("generation")) is not int
            or receipt["generation"] != active["generation"]
            or receipt.get("runtime_id") != active["runtime_id"]):
        raise StateCorruptError("retirement request/receipt identityが一致しません")
    if receipt.get("status") == "succeeded":
        saved_result = receipt.get("result")
        # Python equality aliases True/1 and 3.0/3. Reject those in each
        # copy of the proof instead of treating dict equality as type proof.
        if (not isinstance(saved_result, dict) or saved_result != result
                or type(saved_result.get("generation")) is not int
                or type(saved_result.get("source_runtime", {}).get("generation")) is not int
                or type(saved_result.get("active_runtime", {}).get("generation")) is not int):
            raise StateCorruptError("terminal retirement receiptの証拠が一致しません")
    elif require_terminal or receipt.get("status") != "accepted" or receipt.get("result") is not None:
        raise StateCorruptError("retirement receiptは成功済みではありません")
    return result


class RequestReceiptStore:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.directory = Path(state_dir) / REQUESTS_DIR

    def _path(self, request_id: str) -> Path:
        request_id = validate_request_id(request_id)
        return self.directory / f"{request_id}.json"

    def load(self, request_id: str) -> dict[str, object] | None:
        path = self._path(request_id)
        if not path.is_file():
            return None
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StateCorruptError(f"request receiptを読み込めません: {_safe_detail(exc)}") from exc
        if not isinstance(receipt, dict):
            raise StateCorruptError("request receiptはJSON objectである必要があります")
        validate_receipt(receipt, self.state_dir, expected_request_id=request_id)
        return receipt

    def save(
        self,
        receipt: Mapping[str, object],
        *,
        crash_hook: CrashHook | None = None,
    ) -> dict[str, object]:
        request_id = validate_request_id(receipt.get("request_id"))
        _prepare_private_dir(self.directory)
        saved = copy.deepcopy(dict(receipt))
        saved["schema_version"] = RECEIPT_SCHEMA_VERSION
        saved["request_id"] = request_id
        saved["updated_at"] = _utc_now()
        validate_receipt(saved, self.state_dir, expected_request_id=request_id)
        atomic_write_json(self._path(request_id), saved, crash_hook=crash_hook)
        return saved

    def receipts(self) -> list[dict[str, object]]:
        if not self.directory.is_dir():
            return []
        found: list[dict[str, object]] = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                found_receipt = self.load(path.stem)
            except NameValidationError as exc:
                raise StateCorruptError(f"不正なrequest receipt名です: {path.name}") from exc
            if found_receipt is not None:
                found.append(found_receipt)
        return found

    def queued(self) -> list[dict[str, object]]:
        """Return queued requests in durable FIFO order."""

        return sorted(
            (
                receipt
                for receipt in self.receipts()
                if receipt.get("status") == QUEUED_RECEIPT_STATUS
            ),
            key=lambda receipt: (
                str(receipt.get("created_at", "")),
                int(receipt.get("generation", 0)),
                str(receipt.get("request_id", "")),
            ),
        )

    def max_generation(self) -> int:
        return max((int(r["generation"]) for r in self.receipts()), default=0)

    def prune_terminal(self, max_receipts: int = 1000) -> int:
        if max_receipts < 1:
            raise ValueError("max_receipts は1以上である必要があります")
        receipts = self.receipts()
        if len(receipts) <= max_receipts:
            return 0
        # A pending retirement still needs its original terminal receipt.
        # Retention is a soft cap until those exact identities are cleaned.
        state, _missing = CanonicalStateStore(self.state_dir).load()
        pinned: set[str] = set()
        for runtime in state.get("retiring") or []:
            if "retirement" not in runtime:
                continue
            proof = runtime["retirement"]
            if not isinstance(proof, dict):
                raise StateCorruptError("retirement receipt pinが不正です")
            try:
                pinned.add(validate_request_id(proof.get("request_id")))
            except NameValidationError as exc:
                raise StateCorruptError("retirement receipt pinが不正です") from exc
        terminal = sorted(
            (r for r in receipts if r.get("status") in TERMINAL_RECEIPT_STATUSES
             and r.get("request_id") not in pinned),
            key=lambda r: str(r.get("updated_at", "")),
        )
        removable = min(len(terminal), len(receipts) - max_receipts)
        for receipt in terminal[:removable]:
            self._path(receipt["request_id"]).unlink()
        if removable:
            _fsync_directory(self.directory)
        return removable


@dataclass(frozen=True)
class RequestAcceptance:
    request_id: str
    generation: int
    status: str
    existing: bool
    receipt: Mapping[str, object]
    claimed_from_queue: bool = False


class GameSwitchTransaction:
    """Exclusive-lock scope for a transition.

    Boundary waits temporarily release this writer lock so the active game's
    input/observation path can continue; every canonical write reacquires it.
    """

    def __init__(self, store: "GameSwitchStore", lock: GameSwitchLock):
        self.store = store
        self.lock = lock

    def accept_request(
        self,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
        *,
        crash_hook: CrashHook | None = None,
    ) -> RequestAcceptance:
        return self.store._accept_request_locked(
            self.lock,
            request_id,
            operation,
            target,
            payload,
            crash_hook=crash_hook,
        )

    def enqueue_request(
        self,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
        *,
        allow_boundary_timeout_extension: bool = True,
        hard_deadline_at: str | None = None,
    ) -> RequestAcceptance:
        return self.store._enqueue_request_locked(
            self.lock,
            request_id,
            operation,
            target,
            payload,
            allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            hard_deadline_at=hard_deadline_at,
        )

    def requeue_request(self, request_id: str) -> RequestAcceptance:
        return self.store._requeue_request_locked(self.lock, request_id)

    def finish_request(
        self,
        request_id: str,
        status: str,
        result: Mapping[str, object],
    ) -> dict[str, object]:
        return self.store._finish_request_locked(self.lock, request_id, status, result)

    def transition(
        self,
        expected_phases: set[str] | frozenset[str],
        phase: str,
        *,
        updates: Mapping[str, object] | None = None,
        crash_hook: CrashHook | None = None,
    ) -> dict[str, object]:
        self.store._require_exclusive_lock(self.lock)
        return self.store.canonical.transition(
            expected_phases,
            phase,
            updates=updates,
            crash_hook=crash_hook,
        )

    def release_for_wait(self) -> None:
        """Release the writer lock while the active game keeps running.

        Round-boundary adapters must be able to observe and control the
        active game while a switch is waiting.  In particular, the agent's
        shared lock must not be blocked by the switch writer.  The caller
        must reacquire this transaction before writing canonical state again.
        """

        self.store._require_exclusive_lock(self.lock)
        self.lock.release()

    def reacquire_for_wait(
        self, *, deadline: float, poll_interval_s: float | None = None
    ) -> None:
        """Reacquire the writer lock with a bounded wait.

        If the deadline expires while another writer is completing, the
        caller receives :class:`DeadlineExceededError` and canonical state is
        intentionally left in ``draining`` for recovery; no unguarded write
        is attempted without the lock.
        """

        interval = poll_interval_s if poll_interval_s is not None else 0.1
        while time.monotonic() < deadline:
            try:
                self.lock.acquire(exclusive=True, blocking=False)
                return
            except GameSwitchBusyError:
                time.sleep(min(interval, max(deadline - time.monotonic(), 0.0)))
        raise DeadlineExceededError("draining後のwriter lock再取得がdeadlineを超過しました")


class GameSwitchStore:
    """Single-writer P0 facade used by the future coordinator."""

    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.canonical = CanonicalStateStore(self.state_dir)
        self.receipts = RequestReceiptStore(self.state_dir)

    @contextmanager
    def lock(self, *, exclusive: bool, blocking: bool = False) -> Iterator[GameSwitchLock]:
        held = GameSwitchLock(self.state_dir).acquire(exclusive=exclusive, blocking=blocking)
        try:
            yield held
        finally:
            held.release()

    @contextmanager
    def transaction(self, *, blocking: bool = False) -> Iterator[GameSwitchTransaction]:
        """Hold the exclusive lock across a complete coordinator transition."""

        with self.lock(exclusive=True, blocking=blocking) as held:
            yield GameSwitchTransaction(self, held)

    def initialize(self) -> dict[str, object]:
        with self.lock(exclusive=True):
            return self.canonical.initialize()

    def _classify_existing(
        self,
        receipt: Mapping[str, object],
        payload_hash: str,
    ) -> RequestAcceptance:
        if receipt.get("payload_hash") != payload_hash:
            raise RequestConflictError("同じrequest_idが異なるpayloadで使用されています")
        status = str(receipt.get("status", "in_progress"))
        if status not in TERMINAL_RECEIPT_STATUSES and status != QUEUED_RECEIPT_STATUS:
            status = "in_progress"
        return RequestAcceptance(
            request_id=str(receipt["request_id"]),
            generation=int(receipt["generation"]),
            status=status,
            existing=True,
            receipt=copy.deepcopy(receipt),
        )

    def classify_request(
        self,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
    ) -> RequestAcceptance:
        request_id = validate_request_id(request_id)
        operation, target = validate_request(operation, target)
        payload_hash = _request_payload_hash(operation, target, payload or {})
        receipt = self.receipts.load(request_id)
        if receipt is None:
            raise GameSwitchBusyError("別のゲーム切替が進行中です")
        return self._classify_existing(receipt, payload_hash)

    def accept_request(
        self,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
        *,
        crash_hook: CrashHook | None = None,
    ) -> RequestAcceptance:
        """Reserve a request in a short P0 transaction.

        P1 must use :meth:`transaction` and call ``transaction.accept_request``
        so the same exclusive lock remains held through quiesce, commit and
        cleanup. This convenience is useful for receipt recovery and tests.
        """

        try:
            with self.transaction(blocking=False) as transaction:
                return transaction.accept_request(
                    request_id,
                    operation,
                    target,
                    payload,
                    crash_hook=crash_hook,
                )
        except GameSwitchBusyError:
            return self.classify_request(request_id, operation, target, payload)

    def enqueue_request(
        self,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
        *,
        allow_boundary_timeout_extension: bool = True,
        hard_deadline_at: str | None = None,
    ) -> RequestAcceptance:
        if type(allow_boundary_timeout_extension) is not bool:
            raise ValueError("allow_boundary_timeout_extension はboolである必要があります")
        if hard_deadline_at is not None:
            _wall_deadline_remaining_s(hard_deadline_at)
            if allow_boundary_timeout_extension:
                raise ValueError("hard_deadline_atにはboundary延長禁止が必要です")
        request_payload = copy.deepcopy(dict(payload or {}))
        try:
            with self.transaction(blocking=False) as transaction:
                return transaction.enqueue_request(
                    request_id,
                    operation,
                    target,
                    request_payload,
                    allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                    hard_deadline_at=hard_deadline_at,
                )
        except GameSwitchBusyError:
            existing = self.receipts.load(request_id)
            legacy_hash = _request_payload_hash(operation, target, request_payload)
            if isinstance(existing, dict) and existing.get("payload_hash") == legacy_hash:
                return self._classify_existing(existing, legacy_hash)
            identity_payload = copy.deepcopy(request_payload)
            if not allow_boundary_timeout_extension:
                identity_payload["_allow_boundary_timeout_extension"] = False
            return self.classify_request(request_id, operation, target, identity_payload)

    def _claim_queued_head_locked(
        self,
        lock: GameSwitchLock,
        state: Mapping[str, object],
        canonical_request_id: str | None,
        request_id: str,
        operation: str,
        target: str | None,
        existing: Mapping[str, object],
        payload_hash: str,
    ) -> RequestAcceptance:
        """Claim the FIFO head after the exact-head checks.

        Shared by the queued-replay path and the orphaned pre-FIFO
        ``accepted`` migration (#1159): only the durable queue head may
        run while canonical is stable (idle/ready) with no owner.
        """
        queued = self.receipts.queued()
        if not queued or queued[0].get("request_id") != request_id:
            raise GameSwitchBusyError("先行するゲーム切替要求がキューに残っています")
        if canonical_request_id is not None or state.get("phase") not in {"idle", "ready"}:
            raise GameSwitchBusyError("現在のゲーム切替が完了していません")
        hard_deadline_at = existing.get("hard_deadline_at")
        hard_remaining_s = _wall_deadline_remaining_s(hard_deadline_at)
        if hard_remaining_s is not None and hard_remaining_s <= 0:
            active = state.get("active")
            result = {
                "request_id": request_id,
                "operation": operation,
                "status": "failed",
                "from_game": (
                    active.get("game") if isinstance(active, dict) else None
                ),
                "to_game": target,
                "generation": existing.get("generation"),
                "error_code": ERROR_TIMEOUT,
                "detail": "FIFO requestのhard deadlineがclaim前に終了しました",
            }
            saved = self._finish_request_locked(
                lock, request_id, "failed", result
            )
            return replace(
                self._classify_existing(saved, payload_hash),
                status="failed",
            )
        next_state = copy.deepcopy(dict(state))
        next_state.update(
            {
                "phase": "validating",
                "operation": operation,
                "request_id": request_id,
            }
        )
        if hard_deadline_at is not None:
            # Keep the durable absolute cap in canonical state in the
            # same transaction which claims the FIFO head.  A caller's
            # relative timeout must never move this boundary later.
            next_state["deadline_at"] = hard_deadline_at
        self.canonical.save(next_state)
        claimed = dict(existing)
        claimed["status"] = "accepted"
        claimed = self.receipts.save(claimed)
        return replace(
            self._classify_existing(claimed, payload_hash),
            status="accepted",
            claimed_from_queue=True,
        )

    def _accept_request_locked(
        self,
        lock: GameSwitchLock,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
        *,
        crash_hook: CrashHook | None = None,
    ) -> RequestAcceptance:
        self._require_exclusive_lock(lock)
        request_id = validate_request_id(request_id)
        operation, target = validate_request(operation, target)
        request_payload = copy.deepcopy(dict(payload or {}))
        payload_hash = _request_payload_hash(operation, target, request_payload)

        state = self.canonical.initialize()
        existing = self.receipts.load(request_id)
        if existing is not None:
            classified = self._classify_existing(existing, payload_hash)
            if existing.get("status") in TERMINAL_RECEIPT_STATUSES:
                return classified
        canonical_request_id = state.get("request_id")
        if canonical_request_id is not None and canonical_request_id != request_id:
            raise GameSwitchBusyError(
                "別requestの未完了canonical stateがあるため、先に復旧が必要です"
            )
        if state.get("phase") in {"failed", "recovery_required"}:
            raise GameSwitchBusyError("canonical stateの復旧が必要です")
        if canonical_request_id == request_id and existing is None:
            raise StateCorruptError("canonical requestに対応するreceiptがありません")

        nonterminal_receipts = [
            receipt
            for receipt in self.receipts.receipts()
            if receipt.get("status") not in TERMINAL_RECEIPT_STATUSES
            and receipt.get("status") != QUEUED_RECEIPT_STATUS
            and receipt.get("request_id") != request_id
        ]
        if nonterminal_receipts:
            raise GameSwitchBusyError(
                "別requestの未完了receiptがあるため、先に復旧が必要です"
            )

        if existing is not None:
            if state["next_generation"] <= classified.generation:
                next_state = copy.deepcopy(state)
                next_state["next_generation"] = classified.generation + 1
                state = self.canonical.save(next_state)
            if existing.get("status") == "allocating":
                if canonical_request_id == request_id and state.get("phase") != "validating":
                    raise StateCorruptError(
                        "allocating receiptとcanonical phaseを安全にreconcileできません"
                    )
                if canonical_request_id is None and state.get("phase") not in {"idle", "ready"}:
                    raise StateCorruptError(
                        "allocating receiptとcanonical phaseを安全にreconcileできません"
                    )
                next_state = copy.deepcopy(state)
                next_state.update(
                    {
                        "phase": "validating",
                        "operation": operation,
                        "request_id": request_id,
                    }
                )
                self.canonical.save(next_state)
                existing = dict(existing)
                existing["status"] = "accepted"
                existing = self.receipts.save(existing)
                classified = self._classify_existing(existing, payload_hash)
            elif existing.get("status") == QUEUED_RECEIPT_STATUS:
                return self._claim_queued_head_locked(
                    lock,
                    state,
                    canonical_request_id
                    if isinstance(canonical_request_id, str)
                    else None,
                    request_id,
                    operation,
                    target,
                    existing,
                    payload_hash,
                )
            elif canonical_request_id is None:
                if (
                    state.get("phase") in {"idle", "ready"}
                    and existing.get("status") == "accepted"
                ):
                    last_result = state.get("last_result")
                    if (
                        (isinstance(last_result, dict)
                         and last_result.get("request_id") == request_id
                         and last_result.get("status") in TERMINAL_RECEIPT_STATUSES)
                        or any(isinstance(rt.get("retirement"), dict)
                               and rt["retirement"].get("request_id") == request_id
                               for rt in state.get("retiring") or [])
                    ):
                        # The commit already landed (crash between the
                        # commit write and the receipt finish): canonical
                        # last_result names this request terminal while
                        # the receipt is still accepted.  Fail closed so
                        # the caller reconciles the receipt instead of
                        # re-executing an already-committed operation
                        # (#1909).
                        raise StateCorruptError(
                            "accepted receiptに対応するcanonical requestがありません"
                        )
                    # Orphaned pre-FIFO accepted receipt (#1159): its drain
                    # already left canonical (a stale driver rolled back to
                    # a stable phase while this request was entering), so
                    # the draining-path migration never ran.  No live
                    # driver can own canonical here -- we hold the writer
                    # and the phase is stable with no owner -- so migrate
                    # it through the durable queue and claim the head
                    # under the same exact-head checks as a queued replay
                    # instead of leaking StateCorruptError to the caller.
                    requeued = self._requeue_request_locked(lock, request_id)
                    return self._claim_queued_head_locked(
                        lock,
                        state,
                        None,
                        request_id,
                        operation,
                        target,
                        dict(requeued.receipt),
                        payload_hash,
                    )
                raise StateCorruptError("accepted receiptに対応するcanonical requestがありません")
            return classified

        if canonical_request_id is not None or state.get("phase") not in {"idle", "ready"}:
            raise GameSwitchBusyError("未完了canonical stateがあるため、先に復旧が必要です")

        generation = max(int(state["next_generation"]), self.receipts.max_generation() + 1)
        runtime_id = new_runtime_id(generation)
        names = runtime_names(generation)
        runtime_dir = runtime_directory(self.state_dir, runtime_id)
        receipt: dict[str, object] = {
            "schema_version": RECEIPT_SCHEMA_VERSION,
            "request_id": request_id,
            "operation": operation,
            "target": target,
            "payload_hash": payload_hash,
            "generation": generation,
            "runtime_id": runtime_id,
            "runtime_dir": str(runtime_dir),
            "game_window": names.game_window,
            "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "status": "allocating",
            "result": None,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }

        def receipt_hook(stage: str, path: Path) -> None:
            if crash_hook is not None:
                crash_hook(f"receipt_{stage}", path)

        receipt = self.receipts.save(receipt, crash_hook=receipt_hook)

        next_state = copy.deepcopy(state)
        next_state.update(
            {
                "phase": "validating",
                "operation": operation,
                "request_id": request_id,
                "next_generation": generation + 1,
            }
        )

        def canonical_hook(stage: str, path: Path) -> None:
            if crash_hook is not None:
                crash_hook(f"canonical_{stage}", path)

        self.canonical.save(next_state, crash_hook=canonical_hook)
        receipt["status"] = "accepted"
        receipt = self.receipts.save(receipt)
        self.receipts.prune_terminal()
        return RequestAcceptance(
            request_id=request_id,
            generation=generation,
            status="accepted",
            existing=False,
            receipt=copy.deepcopy(receipt),
        )

    def _enqueue_request_locked(
        self,
        lock: GameSwitchLock,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None = None,
        *,
        allow_boundary_timeout_extension: bool = True,
        hard_deadline_at: str | None = None,
    ) -> RequestAcceptance:
        """Durably append a request without claiming the canonical driver slot."""

        self._require_exclusive_lock(lock)
        request_id = validate_request_id(request_id)
        operation, target = validate_request(operation, target)
        if type(allow_boundary_timeout_extension) is not bool:
            raise ValueError("allow_boundary_timeout_extension はboolである必要があります")
        if hard_deadline_at is not None:
            _wall_deadline_remaining_s(hard_deadline_at)
            if allow_boundary_timeout_extension:
                raise ValueError("hard_deadline_atにはboundary延長禁止が必要です")
        request_payload = copy.deepcopy(dict(payload or {}))
        state = self.canonical.initialize()
        existing = self.receipts.load(request_id)
        if existing is not None:
            # A pre-policy receipt may legitimately have the old `{}` hash.
            # Classify that exact identity before normalizing new capped
            # requests; otherwise a non-head replay gains a marker and
            # conflicts with its own durable receipt.
            legacy_hash = _request_payload_hash(operation, target, request_payload)
            if existing.get("payload_hash") == legacy_hash:
                return self._classify_existing(existing, legacy_hash)
        if not allow_boundary_timeout_extension:
            request_payload["_allow_boundary_timeout_extension"] = False
        payload_hash = _request_payload_hash(operation, target, request_payload)
        if existing is not None:
            return self._classify_existing(existing, payload_hash)
        if state.get("phase") in {"failed", "recovery_required"}:
            raise GameSwitchBusyError("canonical stateの復旧が必要です")

        generation = max(int(state["next_generation"]), self.receipts.max_generation() + 1)
        runtime_id = new_runtime_id(generation)
        names = runtime_names(generation)
        runtime_dir = runtime_directory(self.state_dir, runtime_id)
        receipt: dict[str, object] = {
            "schema_version": RECEIPT_SCHEMA_VERSION,
            "request_id": request_id,
            "operation": operation,
            "target": target,
            "payload_hash": payload_hash,
            # This fixed policy is the only executable attribute persisted for
            # automatic FIFO replay. Arbitrary request payloads remain absent.
            "allow_boundary_timeout_extension": allow_boundary_timeout_extension,
            "generation": generation,
            "runtime_id": runtime_id,
            "runtime_dir": str(runtime_dir),
            "game_window": names.game_window,
            "agent_window": names.agent_window,
            "adapter_session": names.adapter_session,
            "status": QUEUED_RECEIPT_STATUS,
            "result": None,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        if hard_deadline_at is not None:
            receipt["hard_deadline_at"] = hard_deadline_at
        receipt = self.receipts.save(receipt)
        next_state = copy.deepcopy(state)
        next_state["next_generation"] = generation + 1
        self.canonical.save(next_state)
        self.receipts.prune_terminal()
        return RequestAcceptance(
            request_id=request_id,
            generation=generation,
            status=QUEUED_RECEIPT_STATUS,
            existing=False,
            receipt=copy.deepcopy(receipt),
        )

    def _requeue_request_locked(
        self, lock: GameSwitchLock, request_id: str
    ) -> RequestAcceptance:
        """Move a pre-queue non-terminal receipt into the durable FIFO.

        Older coordinators could leave a second request as ``accepted`` while
        another request owned the canonical draining slot.  Such a receipt is
        not a live driver (only ``canonical.request_id`` owns that slot), so
        preserving it as an accepted receipt would strand it forever after a
        restart or deploy.  Keep its original creation time/generation and
        only change the durable status to ``queued``.
        """

        self._require_exclusive_lock(lock)
        receipt = self.receipts.load(request_id)
        if receipt is None:
            raise StateCorruptError("再キュー対象のrequest receiptがありません")
        status = receipt.get("status")
        if status in TERMINAL_RECEIPT_STATUSES or status == QUEUED_RECEIPT_STATUS:
            return RequestAcceptance(
                request_id=str(receipt["request_id"]),
                generation=int(receipt["generation"]),
                status=str(status),
                existing=True,
                receipt=copy.deepcopy(receipt),
            )
        if status not in {"allocating", "accepted"}:
            raise StateCorruptError(f"再キュー対象のrequest statusが不正です: {status}")
        updated = dict(receipt)
        updated["status"] = QUEUED_RECEIPT_STATUS
        updated["result"] = None
        saved = self.receipts.save(updated)
        return RequestAcceptance(
            request_id=str(saved["request_id"]),
            generation=int(saved["generation"]),
            status=QUEUED_RECEIPT_STATUS,
            existing=True,
            receipt=copy.deepcopy(saved),
        )

    def _require_exclusive_lock(self, lock: GameSwitchLock) -> None:
        if lock.path != self.state_dir / LOCK_FILE or lock.exclusive is not True or lock._file is None:
            raise RuntimeError("有効なexclusive game-switch lockが必要です")

    def _finish_request_locked(
        self,
        lock: GameSwitchLock,
        request_id: str,
        status: str,
        result: Mapping[str, object],
    ) -> dict[str, object]:
        self._require_exclusive_lock(lock)
        if status not in TERMINAL_RECEIPT_STATUSES:
            raise ValueError("terminal status が不正です")
        receipt = self.receipts.load(request_id)
        if receipt is None:
            raise StateCorruptError("完了対象のrequest receiptがありません")
        current_status = receipt.get("status")
        requested_result = copy.deepcopy(dict(result))
        if current_status in TERMINAL_RECEIPT_STATUSES:
            if current_status != status or receipt.get("result") != requested_result:
                raise RequestConflictError("terminal request resultを変更できません")
            return dict(receipt)
        updated = dict(receipt)
        updated["status"] = status
        updated["result"] = requested_result
        saved = self.receipts.save(updated)
        self.receipts.prune_terminal()
        return saved

    def finish_request(
        self,
        request_id: str,
        status: str,
        result: Mapping[str, object],
    ) -> dict[str, object]:
        with self.transaction() as transaction:
            return transaction.finish_request(request_id, status, result)


# ---------------------------------------------------------------------------
# P1: replace-mode coordinator
# ---------------------------------------------------------------------------
#
# State machine (design v2 §5):
#
#   switch/restart/rotate:
#     validating --accept--> preparing --preflight--> quiescing --stop old-->
#     starting --materialize--> probing --readiness/agent--> committing --commit-->
#     ready
#   start:  same sequence with no previous runtime to quiesce
#   stop:   validating --> quiescing --stop agent--> stopping --cleanup game--> idle
#
# Any pre-commit failure enters rolling_back: the candidate is cleaned up and
# the previous game is restored (re-lease when still alive, otherwise a fresh
# generation restart).  A failed restore leaves phase=failed with `previous`
# retained so recover() can retry.
#
# Canonical writes are never caught: a crash hook or I/O failure propagates and
# the durable atomic write leaves either the old or the new state.  Only
# adapter calls (preflight/materialize/readiness/cleanup/agent) are treated as
# recoverable step failures.

DEFAULT_REQUEST_TIMEOUT_S = 600.0
# Admission gate budget for corner start requests (#3174, plan A).  A request
# admitted with less remaining budget than drain + probe can never reach
# readiness before its deadline and instead chains doomed rollbacks
# (observed: the same request failing 4 times in a row).  Both constants are
# bounded values derived from the production game_switch.log measurement
# (2026-11-03, issuecomment-6605747649):
#  - drain estimate: begin->round_boundary_reached p95 352.4s (n=561), rounded
#    to 360s.  The max 734.5s is intentionally not baked in: it includes the
#    boundary pathology period fixed by #3172, and combining it with the 600s
#    request cap would make nearly every switch inadmissible.
#  - probe floor: recent successful materialize->restore max 37.5s
#    (2026-11-01+, n=3; samples 4.3/37.4/37.5s), rounded up to 40s.  The
#    all-period p95 of 5.7s is intentionally not used because the recent
#    resume path is far above it.
# 再確認は deploy 後 diagnostics（受入手順4）で行い、必要なら follow-up で
# 見直す。定数は設定化しない（#3174 の設計判断どおり）。
SWITCH_DRAIN_BUDGET_S = 360.0
SWITCH_PROBE_BUDGET_S = 40.0
SWITCH_MIN_START_BUDGET_S = SWITCH_DRAIN_BUDGET_S + SWITCH_PROBE_BUDGET_S
QUIESCE_VERIFY_TIMEOUT_S = 60.0
POLL_INTERVAL_S = 0.1
PREFLIGHT_TIMEOUT_S = 60.0
# An adapter may declare a longer ``preflight_timeout_s`` (e.g. one that
# generates its content in preflight); it is still bounded here and by the
# request deadline.
MAX_ADAPTER_PREFLIGHT_TIMEOUT_S = 480.0
ROUND_BOUNDARY_TIMEOUT_S = 3600.0
ROUND_REACQUIRE_TIMEOUT_S = 10.0
STOP_AGENT_TIMEOUT_S = 60.0
START_TIMEOUT_S = 60.0
AGENT_START_TIMEOUT_S = 60.0
CLEANUP_TIMEOUT_S = 120.0
PROBE_TIMEOUT_S = 5.0
AGENT_REPAIR_TIMEOUT_S = 30.0
# Identical agent-watchdog probe outcomes are emitted once and then
# suppressed for this window; a changed outcome re-emits immediately and a
# repeated outcome re-emits when the window elapses.  The 30s maintenance
# tick would otherwise append the same line ~115 times/hour to the
# append-only event log (#2937).
WATCHDOG_PROBE_REPEAT_S = 600.0
WATCHDOG_PROBE_STATE_FILE = "agent_watchdog_probe.json"
CANCEL_GRACE_S = 0.5
ROLLBACK_TIMEOUT_S = 120.0
# A single non-blocking writer acquisition at request entry is enough to
# turn transient contention (a stale driver finishing its rollback writes)
# into a spurious busy/in_progress for a request that would otherwise
# recover an expired drain immediately.  Retry briefly before degrading;
# genuine busyness (a live drain) outlasts this window by orders of
# magnitude (#1159).
ENTRY_ACQUIRE_RETRY_S = 1.0

ERROR_BUSY = "busy"
ERROR_QUEUED = "queued"
ERROR_REQUEST_CONFLICT = "request_conflict"
ERROR_INVALID_GAME = "invalid_game"
ERROR_ALREADY_ACTIVE = "already_active"
ERROR_NO_ACTIVE_GAME = "no_active_game"
ERROR_INVALID_ROTATION = "invalid_rotation"
ERROR_PREPARE_FAILED = "prepare_failed"
ERROR_QUIESCE_FAILED = "quiesce_failed"
ERROR_ROUND_BOUNDARY_UNSUPPORTED = "round_boundary_unsupported"
ERROR_START_FAILED = "start_failed"
ERROR_READINESS_TIMEOUT = "readiness_timeout"
ERROR_AGENT_START_FAILED = "agent_start_failed"
ERROR_ROLLBACK_FAILED = "rollback_failed"
# Fixed stages a previous-runtime restore can refuse at. A recover refusal used
# to leave only the generic ``rollback_failed`` code, so an operator could not
# tell which gate stopped the restore (g1163 2026-11-14: sorengame restore kept
# failing for hours with no stage evidence).
RESTORE_STAGE_FILE = "game-switch/restore_stage.json"
RESTORE_STAGES = frozenset({
    "unquiesced-runtime",
    "adapter-unavailable",
    "singleton-restart-refused",
    "alive-probe-failed",
    "readiness-failed",
    "singleton-recheck-failed",
    "agent-restart-failed",
    "continuation-unproven",
    "rollback-adapter-failed",
    "rollback-start-failed",
    # Replace-mode start sub-stages: materialize owns the Soren fresh-start,
    # readiness waits for the worker after it, agent-start re-issues the agent.
    "rollback-materialize-failed",
    "rollback-readiness-failed",
    "rollback-agent-start-failed",
})
ERROR_STATE_CORRUPT = "state_corrupt"
ERROR_RECOVERY_REQUIRED = "recovery_required"
ERROR_PROBE_FAILED = "probe_failed"
ERROR_TIMEOUT = "timeout"
ERROR_INTERNAL = "internal"
ERROR_SOURCE_FENCE_LOST = "source_fence_lost"

IN_PROGRESS_PHASES = frozenset(PHASES - {"idle", "ready", "failed", "recovery_required"})

EVENT_LOG_FILE = "logs/game_switch.log"
EVENT_SCHEMA_VERSION = 1

# Per-request log context, isolated by execution context: concurrent requests
# on one coordinator instance (threads, WebUI, …) must not overwrite each
# other's event identity even though the file lock serializes transitions.
_log_ctx_var: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "game_switch_log_ctx", default=None
)


def _log_ctx_get() -> dict:
    return dict(_log_ctx_var.get() or {})


class EventLog:
    """Append-only JSON Lines observability log (design v2 §9).

    One line per coordinator event with the request identity, transition
    context and outcome.  Best-effort: a failed write never breaks the
    request it describes.  No secrets, tokens, URLs or subprocess argv are
    ever recorded; details are truncated.
    """

    def __init__(self, state_dir: Path):
        self.path = Path(state_dir) / EVENT_LOG_FILE

    def emit(
        self,
        event: str,
        *,
        request_id: str = "",
        operation: str = "",
        from_game: str | None = None,
        to_game: str | None = None,
        target: str | None = None,
        generation: int | None = None,
        runtime_id: str | None = None,
        phase: str = "",
        result: str | None = None,
        error_code: str | None = None,
        detail: str | None = None,
        cleanup_pending: bool = False,
        duration_ms: int = 0,
    ) -> None:
        line = {
            "schema_version": EVENT_SCHEMA_VERSION,
            "timestamp": _utc_now(),
            "duration_ms": int(duration_ms),
            "event": event,
            "request_id": request_id,
            "operation": operation,
            "from_game": from_game,
            "to_game": to_game,
            "target": target if target is not None else to_game,
            "generation": generation,
            "runtime_id": runtime_id,
            "phase": phase,
            "result": result,
            "error_code": error_code,
            "detail": _sanitize_log_detail(detail) if detail else None,
            "cleanup_pending": bool(cleanup_pending),
        }
        try:
            _prepare_private_dir(self.path.parent)
            with self.path.open("a", encoding="utf-8") as stream:
                os.chmod(self.path, 0o600)
                stream.write(
                    json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n"
                )
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            pass

    def read_all(self) -> list[dict[str, object]]:
        """Return all recorded events (test/diagnostic helper)."""
        if not self.path.is_file():
            return []
        events = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    events.append(parsed)
        return events


@dataclass(frozen=True)
class StepTimeouts:
    """Per-step caps for adapter calls, each also bounded by the request
    deadline.  A cap keeps one hung adapter call from holding the exclusive
    game-switch lock forever (design v2 §5: individual limits per step)."""

    preflight_s: float = PREFLIGHT_TIMEOUT_S
    round_boundary_s: float = ROUND_BOUNDARY_TIMEOUT_S
    round_cancel_s: float = 5.0
    stop_agent_s: float = STOP_AGENT_TIMEOUT_S
    start_s: float = START_TIMEOUT_S
    agent_start_s: float = AGENT_START_TIMEOUT_S
    cleanup_s: float = CLEANUP_TIMEOUT_S
    probe_s: float = PROBE_TIMEOUT_S


def adapter_preflight_timeout(adapter, default: float) -> float:
    """The adapter's own preflight cap when it declares a valid one, else ``default``."""
    value = getattr(adapter, "preflight_timeout_s", None)
    if (type(value) in (int, float) and math.isfinite(value)
            and 0 < value <= MAX_ADAPTER_PREFLIGHT_TIMEOUT_S):
        return float(value)
    return default


class ReadinessTimeoutError(GameSwitchError):
    """The runtime did not become ready before its deadline."""


class DeadlineExceededError(GameSwitchError):
    """The request-wide deadline passed before a step could complete."""


class RoundBoundaryUnsupportedError(GameSwitchError):
    """The configured game requires a boundary, but its adapter has none."""

    def __init__(self, detail: str, *, request_started: bool = False):
        super().__init__(detail)
        # A missing capability is safe to roll back immediately.  Once an
        # adapter call was attempted, its durable request must be cancelled
        # before canonical state can leave ``draining``.
        self.request_started = request_started


class RoundBoundaryError(GameSwitchError):
    """The adapter rejected or failed to acknowledge a game boundary."""


class RoundBoundaryStateChangedError(GameSwitchError):
    """Canonical active/request identity changed while waiting for a boundary."""


@dataclass(frozen=True)
class RuntimeSpec:
    """Identity of one runtime, derived from canonical/receipt or allocated.

    ``adapter`` may be empty until the factory resolves the game; it is filled
    from the produced adapter's ``name`` before any canonical write.
    """

    game: str
    adapter: str
    generation: int
    runtime_id: str
    lease_id: str | None
    runtime_dir: Path
    game_window: str
    agent_window: str
    adapter_session: str

    @classmethod
    def from_runtime(
        cls, state_dir: Path, runtime: Mapping[str, object]
    ) -> "RuntimeSpec":
        generation = int(runtime["generation"])
        names = runtime_names(generation)
        runtime_id = validate_runtime_id(str(runtime["runtime_id"]))
        return cls(
            game=str(runtime["game"]),
            adapter=str(runtime["adapter"]),
            generation=generation,
            runtime_id=runtime_id,
            lease_id=runtime.get("lease_id"),
            runtime_dir=runtime_directory(state_dir, runtime_id),
            game_window=names.game_window,
            agent_window=names.agent_window,
            adapter_session=names.adapter_session,
        )


def runtime_state_dict(spec: RuntimeSpec, started_at: str) -> dict[str, object]:
    return {
        "game": spec.game,
        "adapter": spec.adapter,
        "generation": spec.generation,
        "runtime_id": spec.runtime_id,
        "lease_id": spec.lease_id,
        "game_window": spec.game_window,
        "agent_window": spec.agent_window,
        "adapter_session": spec.adapter_session,
        "started_at": started_at,
    }


@runtime_checkable
class CoordinatorAdapter(Protocol):
    """P1 adapter contract driven by :class:`GameSwitchCoordinator`.

    An instance is bound to exactly one runtime and must only touch that
    runtime's generation-specific resources (windows, sessions, runtime dir).

    Every call receives the request-wide monotonic deadline and must respect
    it: raise :class:`ReadinessTimeoutError` (or return promptly) once the
    deadline passes.  The coordinator additionally bounds each call in a
    worker thread and sets ``cancel`` when the step times out.  An adapter
    MUST stop its in-flight side effects once ``cancel`` is set: a late
    completion after a timeout would otherwise race with the coordinator's
    rollback and create a runtime that canonical no longer tracks.  A
    non-cooperative adapter that keeps running after cancel is a contract
    violation and its late side effects cannot be prevented by the
    coordinator.

    ``materialize_runtime`` must be idempotent per runtime: a retry or
    recovery may call it again for an already-created runtime.
    ``cleanup_runtime`` must tear down the whole runtime; the coordinator
    also calls ``stop_agent`` first whenever teardown ordering matters.
    """

    name: str
    agent_enabled: bool

    def preflight(self, deadline: float, cancel: threading.Event) -> None:
        """Validate the game definition and dependencies. Side-effect free."""

    def materialize_runtime(self, deadline: float, cancel: threading.Event) -> None:
        """Create this runtime's sessions/windows and ownership tags."""

    def readiness(self, deadline: float, cancel: threading.Event) -> None:
        """Raise :class:`ReadinessTimeoutError` unless ready by ``deadline``."""

    def alive(self, deadline: float, cancel: threading.Event) -> bool:
        """True while this runtime's game process/session still exists."""

    def cleanup_runtime(self, deadline: float, cancel: threading.Event) -> None:
        """Stop this runtime's own game process/session. Missing targets are
        treated as success, ownership mismatches are errors."""

    def start_agent(self, deadline: float, cancel: threading.Event) -> None:
        """Start this runtime's agent window bound to its runtime identity."""

    def stop_agent(self, deadline: float, cancel: threading.Event) -> None:
        """Stop this runtime's agent window. A missing target is success."""


class RoundBoundaryAdapter(Protocol):
    """Optional game-specific boundary capability.

    The method must return only after the current one-game unit has reached a
    safe terminal boundary.  It must not stop the runtime or start the next
    game.  ``requires_round_boundary`` is a game-definition policy flag; a
    missing method is tolerated for legacy games when it is false, but is a
    fail-closed unsupported result when it is true.

    Adapters may additionally expose ``requires_stop_boundary = True`` to
    apply this same drain-before-input-stop contract to an explicit stop.
    Absent that opt-in, legacy stop behavior remains unchanged.
    """

    requires_round_boundary: bool

    def request_round_boundary(
        self, request_id: str, deadline: float, cancel: threading.Event
    ) -> object:
        """Wait for this durable request's game boundary while input remains possible.

        Coordinators may continue accepting the legacy ``(deadline, cancel)``
        shape for optional adapters, but new implementations should bind the
        request id to their broker/lease before waiting.
        """

    def cancel_round_boundary(
        self, request_id: str, deadline: float, cancel: threading.Event
    ) -> object:
        """Cancel a durable boundary request without stopping the runtime."""


AdapterFactory = Callable[[RuntimeSpec], CoordinatorAdapter]
MirrorWriter = Callable[[Path, str | None], None]


@dataclass(frozen=True)
class SwitchResult:
    """Terminal or pending outcome of a coordinator request."""

    request_id: str
    operation: str
    status: str  # succeeded | rolled_back | failed | queued | in_progress | busy | request_conflict
    target: str | None
    from_game: str | None
    to_game: str | None
    generation: int | None
    error_code: str | None
    detail: str | None
    warnings: tuple[str, ...]
    cleanup_pending: bool
    receipt: Mapping[str, object] | None


def _result_from_receipt(
    receipt: Mapping[str, object],
    *,
    warnings: tuple[str, ...] = (),
    cleanup_pending: bool = False,
) -> SwitchResult:
    result = receipt.get("result") or {}
    return SwitchResult(
        request_id=str(receipt["request_id"]),
        operation=str(receipt["operation"]),
        status=str(receipt["status"]),
        target=receipt.get("target"),
        from_game=result.get("from_game"),
        to_game=result.get("to_game"),
        generation=receipt.get("generation"),
        # recovery 経路は last_result dict を直接渡すため top-level にフォールバックする。
        error_code=result.get("error_code", receipt.get("error_code")),
        detail=result.get("detail", receipt.get("detail")),
        warnings=tuple(warnings),
        cleanup_pending=bool(cleanup_pending or result.get("cleanup_pending")),
        receipt=copy.deepcopy(dict(receipt)),
    )


def atomic_write_text(path: Path, text: str, *, mode: int = 0o600) -> None:
    """Durably replace a private text file (used for the compat mirror)."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    temporary_path = Path(temporary)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        _fsync_directory(path.parent)
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


class _BoundaryCancelClaim:
    """One in-process claim for cancelling a request's round boundary (#2145).

    The first caller performs the adapter call and publishes its result; any
    concurrent caller waits for that result instead of invoking the adapter a
    second time. The claim lives as long as its coordinator instance, which is
    enough for the same-process stale-driver/recovery race; the durable
    draining identity re-checks keep covering cross-process writers.
    """

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: tuple[bool, str | None] | None = None

    def finish(self, result: tuple[bool, str | None]) -> None:
        self.result = result
        self.event.set()

    def wait(self, timeout: float) -> tuple[bool, str | None]:
        if not self.event.wait(timeout) or self.result is None:
            return False, "cancel_boundaryの結果を確認できません"
        return self.result


def _record_restore_stage(state_dir, stage: str) -> None:
    """Best-effort fixed-token marker for a refused previous-runtime restore."""

    if stage not in RESTORE_STAGES:
        return
    try:
        path = Path(state_dir) / RESTORE_STAGE_FILE
        _prepare_private_dir(path.parent)
        atomic_write_json(path, {"schema_version": 1, "stage": stage, "updated_at": _utc_now()})
    except Exception:
        pass


class GameSwitchCoordinator:
    """Replace-mode state machine over the P0 store (design v2 §5, §7)."""

    def __init__(
        self,
        store: GameSwitchStore,
        adapter_factory: AdapterFactory,
        *,
        mirror_writer: MirrorWriter | None = None,
        crash_hook: CrashHook | None = None,
        default_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S,
        quiesce_verify_timeout_s: float = QUIESCE_VERIFY_TIMEOUT_S,
        poll_interval_s: float = POLL_INTERVAL_S,
        step_timeouts: StepTimeouts | None = None,
        cancel_grace_s: float = CANCEL_GRACE_S,
        rollback_timeout_s: float = ROLLBACK_TIMEOUT_S,
        round_reacquire_timeout_s: float = ROUND_REACQUIRE_TIMEOUT_S,
        event_log: EventLog | None = None,
        post_commit: Callable[[str], None] | None = None,
        corner_owns_game: Callable[[str, str], bool] | None = None,
    ):
        self.store = store
        # (corner id, game) -> catalog 上の所属。text-game のように1コーナーが
        # 複数ゲームを持つ場合の yield 照合に使う。None なら完全一致のみ。
        self.corner_owns_game = corner_owns_game
        self.adapter_factory = adapter_factory
        self.crash_hook = crash_hook
        # Called with the committed game name right after a successful
        # start/switch commit.  It exists for cosmetic side effects that must
        # follow whichever game is actually running (the Twitch category), so
        # callers do not have to remember to run them on every switch path.
        self.post_commit = post_commit
        self.default_timeout_s = default_timeout_s
        self.quiesce_verify_timeout_s = quiesce_verify_timeout_s
        self.poll_interval_s = poll_interval_s
        self.step_timeouts = step_timeouts or StepTimeouts()
        self.cancel_grace_s = cancel_grace_s
        self.rollback_timeout_s = rollback_timeout_s
        self.round_reacquire_timeout_s = round_reacquire_timeout_s
        self.event_log = event_log or EventLog(store.state_dir)
        self.mirror_writer = mirror_writer
        self.mirror_path = store.state_dir / "current_game"
        # Evidence from the most recent _teardown_runtime call (Issue #1936).
        # The retiring loop is serial under the game-switch lock, so one slot
        # is enough: each teardown overwrites it and is read right after.
        self.last_teardown_evidence: TeardownEvidence | None = None
        # The adapter contract is "cancel the round boundary exactly once per
        # request". The stale driver's own failure path and a recovering switch
        # can both observe the same expired drain, so one caller claims the
        # request and any concurrent caller reuses its result (#2145).
        self._boundary_cancel_claims: dict[str, _BoundaryCancelClaim] = {}
        self._boundary_cancel_claims_lock = threading.Lock()

    def _log_reset(self, request_id: str, operation: str, target: str | None) -> None:
        _log_ctx_var.set(
            {
                "request_id": request_id,
                "operation": operation,
                "target": target,
                "from_game": None,
                "to_game": target,
                "generation": None,
                "runtime_id": None,
                "t0": time.monotonic(),
            }
        )

    def _log_update(self, **kwargs) -> None:
        ctx = _log_ctx_get()
        ctx.update(kwargs)
        _log_ctx_var.set(ctx)

    def _log(
        self,
        event: str,
        *,
        phase: str = "",
        result: str | None = None,
        error_code: str | None = None,
        detail: str | None = None,
        cleanup_pending: bool = False,
        **overrides,
    ) -> None:
        ctx = _log_ctx_get()
        ctx.update(overrides)
        t0 = ctx.pop("t0", None) or time.monotonic()
        self.event_log.emit(
            event,
            request_id=str(ctx.get("request_id") or ""),
            operation=str(ctx.get("operation") or ""),
            from_game=ctx.get("from_game"),
            to_game=ctx.get("to_game"),
            target=ctx.get("target"),
            generation=ctx.get("generation"),
            runtime_id=ctx.get("runtime_id"),
            phase=phase,
            result=result,
            error_code=error_code,
            detail=detail,
            cleanup_pending=cleanup_pending,
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    def _queued_result(
        self,
        receipt: Mapping[str, object],
        state: Mapping[str, object] | None = None,
    ) -> SwitchResult:
        active = state.get("active") if isinstance(state, Mapping) else None
        from_game = active.get("game") if isinstance(active, dict) else None
        return SwitchResult(
            request_id=str(receipt["request_id"]),
            operation=str(receipt["operation"]),
            status=QUEUED_RECEIPT_STATUS,
            target=receipt.get("target"),
            from_game=from_game if isinstance(from_game, str) else None,
            to_game=receipt.get("target") if isinstance(receipt.get("target"), str) else None,
            generation=receipt.get("generation"),
            error_code=ERROR_QUEUED,
            detail="ゲーム切替キューで順番待ちです",
            warnings=(),
            cleanup_pending=False,
            receipt=copy.deepcopy(dict(receipt)),
        )

    # --- public API --------------------------------------------------------

    def start(
        self,
        game: str,
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        payload: Mapping[str, object] | None = None,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        return self._execute(
            "start",
            game,
            request_id=request_id,
            timeout_s=timeout_s,
            payload=payload,
            allow_boundary_timeout_extension=allow_boundary_timeout_extension,
        )

    def stop(
        self,
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        payload: Mapping[str, object] | None = None,
    ) -> SwitchResult:
        return self._execute("stop", None, request_id=request_id, timeout_s=timeout_s, payload=payload)

    def switch(
        self,
        target: str,
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        payload: Mapping[str, object] | None = None,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        return self._execute(
            "switch",
            target,
            request_id=request_id,
            timeout_s=timeout_s,
            payload=payload,
            allow_boundary_timeout_extension=allow_boundary_timeout_extension,
        )

    def restart(
        self,
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        payload: Mapping[str, object] | None = None,
    ) -> SwitchResult:
        return self._execute("restart", None, request_id=request_id, timeout_s=timeout_s, payload=payload)

    def rotate(
        self,
        games: list[str],
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        payload: Mapping[str, object] | None = None,
    ) -> SwitchResult:
        if not isinstance(games, list) or not games:
            return SwitchResult(
                request_id=request_id or "",
                operation="rotate",
                status="failed",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_INVALID_ROTATION,
                detail="rotation games が空です",
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        try:
            games = [validate_game_name(game) for game in games]
        except NameValidationError as exc:
            return SwitchResult(
                request_id=request_id or "",
                operation="rotate",
                status="failed",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_INVALID_ROTATION,
                detail=_safe_detail(exc),
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        return self._execute(
            "rotate", None, games=games, request_id=request_id, timeout_s=timeout_s, payload=payload
        )

    def recover(
        self,
        *,
        timeout_s: float | None = None,
        abandon_program_view: bool = False,
        expected_snapshot: Mapping[str, object] | None = None,
        adopt_failed_candidate: bool = False,
    ) -> SwitchResult:
        self._log_reset("", "recover", None)
        deadline = time.monotonic() + (timeout_s if timeout_s is not None else self.default_timeout_s)
        # The writer is released during boundary waits, so a stale driver
        # finishing its rollback (or another recovery) can hold it for a few
        # milliseconds exactly when recover() enters.  One non-blocking attempt
        # would spuriously report busy here (#2145); retry briefly within the
        # caller's budget before degrading.  A genuinely live drain outlasts
        # this window, so real busyness still reports busy.
        acquire_until = time.monotonic() + min(
            ENTRY_ACQUIRE_RETRY_S, max(deadline - time.monotonic(), 0.0)
        )
        while True:
            try:
                with self.store.transaction() as tx:
                    if expected_snapshot is not None:
                        # An owner-only recovery can read a stable snapshot and a
                        # terminal game, but another legitimate switch may start
                        # before it acquires the canonical writer lock. Refuse to
                        # act on any changed state *inside* that same transaction.
                        # Do not log/surface either snapshot; runtime metadata
                        # belongs to the private store.
                        observed, missing = self.store.canonical.load()
                        if missing or observed != expected_snapshot:
                            self._log("rejected", phase="", result="failed",
                                      error_code=ERROR_SOURCE_FENCE_LOST)
                            return SwitchResult(
                                request_id="", operation="recover", status="failed",
                                target=None, from_game=None, to_game=None,
                                generation=None, error_code=ERROR_SOURCE_FENCE_LOST,
                                detail="recover source changed before execution",
                                warnings=(), cleanup_pending=True, receipt=None,
                            )
                    recovered = self._recover_locked(
                        tx, deadline=deadline, abandon_program_view=abandon_program_view,
                        adopt_failed_candidate=adopt_failed_candidate,
                    )
                    self._log(
                        "recovery_finished", phase="",
                        result=recovered.status, error_code=recovered.error_code,
                        cleanup_pending=recovered.cleanup_pending,
                    )
                    return recovered
            except GameSwitchBusyError as exc:
                now = time.monotonic()
                if now >= acquire_until:
                    self._log("rejected", phase="", result="busy", error_code=ERROR_BUSY)
                    return SwitchResult(
                        request_id="",
                        operation="recover",
                        status="busy",
                        target=None,
                        from_game=None,
                        to_game=None,
                        generation=None,
                        error_code=ERROR_BUSY,
                        detail=_safe_detail(exc),
                        warnings=(),
                        cleanup_pending=False,
                        receipt=None,
                    )
                time.sleep(min(self.poll_interval_s, max(acquire_until - now, 0.0)))

    def abandon_stalled_active(
        self,
        *,
        expected_snapshot: Mapping[str, object],
        expected_source: Mapping[str, object],
        abandonment_request_id: str,
        timeout_s: float | None = None,
    ) -> SwitchResult:
        """Retire one adapter-approved stalled active runtime without saving it.

        This is not a general force-stop.  The caller must pin the whole stable
        canonical snapshot and the exact runtime identity; the adapter must
        explicitly opt in to stalled abandonment.  Input is fenced first by
        the normal ``stop_agent`` teardown ordering, and canonical is changed
        only after the adapter proves that every runtime-owned process is gone.
        A partial teardown or an unprovable process scan therefore leaves the
        snapshot untouched and fail-closed.
        """

        self._log_reset("", "recover", None)
        deadline = time.monotonic() + (timeout_s if timeout_s is not None else self.default_timeout_s)
        identity_keys = {"game", "runtime_id", "generation", "lease_id"}
        if not isinstance(abandonment_request_id, str) or not abandonment_request_id:
            raise GameSwitchError("stalled abandonment request evidence id is invalid")

        def refused(error_code: str, detail: str, *, cleanup_pending: bool = False) -> SwitchResult:
            return SwitchResult(
                request_id="", operation="recover", status="failed", target=None,
                from_game=None, to_game=None, generation=None,
                error_code=error_code, detail=detail, warnings=(),
                cleanup_pending=cleanup_pending, receipt=None,
            )

        acquire_until = time.monotonic() + min(
            ENTRY_ACQUIRE_RETRY_S, max(deadline - time.monotonic(), 0.0)
        )
        while True:
            try:
                with self.store.transaction() as tx:
                    observed, missing = self.store.canonical.load()
                    if missing or observed != expected_snapshot:
                        self._log("rejected", phase="", result="failed",
                                  error_code=ERROR_SOURCE_FENCE_LOST)
                        return refused(ERROR_SOURCE_FENCE_LOST,
                                       "abandon source changed before execution")
                    if (not isinstance(expected_source, Mapping)
                            or set(expected_source) != identity_keys
                            or not isinstance(expected_source.get("game"), str)
                            or not expected_source.get("game")
                            or not isinstance(expected_source.get("runtime_id"), str)
                            or not expected_source.get("runtime_id")
                            or type(expected_source.get("generation")) is not int
                            or expected_source["generation"] < 1
                            or not isinstance(expected_source.get("lease_id"), str)
                            or not expected_source.get("lease_id")):
                        return refused(ERROR_SOURCE_FENCE_LOST,
                                       "stalled abandonment source identity is invalid")
                    active = observed.get("active")
                    if (observed.get("phase") != "ready"
                            or observed.get("operation") is not None
                            or observed.get("request_id") is not None
                            or observed.get("deadline_at") is not None
                            or observed.get("candidate") is not None
                            or observed.get("previous") is not None
                            or not isinstance(active, dict)
                            # The owner-approved exception is NetHack-only.  An
                            # adapter opt-in is necessary but never sufficient
                            # for another game to use unsaved abandonment.
                            or active.get("game") != "nethack"
                            or any(active.get(key) != expected_source.get(key)
                                   for key in identity_keys)):
                        return refused(ERROR_SOURCE_FENCE_LOST,
                                       "stalled abandonment source fence is unproven")
                    try:
                        adapter = self._make_adapter(
                            RuntimeSpec.from_runtime(self.store.state_dir, active), deadline
                        )
                    except Exception as exc:
                        return refused(ERROR_QUIESCE_FAILED,
                                       f"stalled abandonment adapter: {_safe_detail(exc)}",
                                       cleanup_pending=True)
                    if getattr(adapter, "supports_stalled_abandonment", False) is not True:
                        return refused(ERROR_QUIESCE_FAILED,
                                       "adapter does not permit stalled abandonment",
                                       cleanup_pending=True)

                    # ``_teardown_runtime`` deliberately calls stop_agent before
                    # cleanup: no input path for this generation may remain while
                    # the unsaved game is destroyed.  Even when that teardown
                    # cannot complete its own liveness probe, the broader exact
                    # process proof below is the authority for abandonment.
                    self._teardown_runtime(adapter, deadline)
                    gone = self._probe_processes_gone(adapter, deadline)
                    if gone is not True:
                        return refused(ERROR_QUIESCE_FAILED,
                                       "stalled runtime process absence is unproven",
                                       cleanup_pending=True)

                    abandoned = {key: active[key] for key in
                                 ("game", "runtime_id", "generation", "lease_id")}
                    last_result = {
                        "request_id": "",
                        "operation": "recover",
                        "status": "succeeded",
                        "from_game": active["game"],
                        "to_game": None,
                        "generation": active["generation"],
                        "abandoned_runtime": abandoned,
                        "abandonment_request_id": abandonment_request_id,
                        "abandonment_reason": "stalled",
                        "detail": "stalled runtimeをsaveせず破棄しました",
                    }
                    tx.transition(
                        {"ready"}, "idle",
                        updates={
                            "active": None,
                            "candidate": None,
                            "previous": None,
                            "operation": None,
                            "request_id": None,
                            "deadline_at": None,
                            "last_result": last_result,
                            "last_error": None,
                        },
                        crash_hook=self.crash_hook,
                    )
                    warnings: list[str] = []
                    cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
                    self._reconcile_dangling_receipt_locked(tx)
                    return SwitchResult(
                        request_id="", operation="recover", status="succeeded",
                        target=None, from_game=active["game"], to_game=None,
                        generation=active["generation"], error_code=None,
                        detail="stalled runtimeをsaveせず破棄しました",
                        warnings=tuple(warnings), cleanup_pending=cleanup_pending,
                        receipt=None,
                    )
            except GameSwitchBusyError as exc:
                now = time.monotonic()
                if now >= acquire_until:
                    self._log("rejected", phase="", result="busy", error_code=ERROR_BUSY)
                    return SwitchResult(
                        request_id="", operation="recover", status="busy", target=None,
                        from_game=None, to_game=None, generation=None,
                        error_code=ERROR_BUSY, detail=_safe_detail(exc), warnings=(),
                        cleanup_pending=False, receipt=None,
                    )
                time.sleep(min(self.poll_interval_s, max(acquire_until - now, 0.0)))

    def resume_queued(
        self,
        *,
        timeout_s: float | None = None,
    ) -> SwitchResult:
        """Claim and execute exactly the first durable FIFO request.

        Queue receipts intentionally do not contain executable payloads. They
        retain only the validated boundary-timeout policy and absolute hard
        deadline required to replay capped retro requests with the same
        identity. The automatic driver
        replays operations whose remaining identity is fully represented by
        the receipt (``start``, ``switch``, ``stop``, and ``restart``). An
        unsupported head is left untouched and reported as recovery-required
        instead of skipping it and violating FIFO order.
        """

        self._log_reset("", "resume_fifo", None)
        try:
            with self.store.transaction(blocking=False) as tx:
                state = self.store.canonical.initialize()
                phase = str(state.get("phase"))
                active = state.get("active")
                from_game = active.get("game") if isinstance(active, dict) else None
                if phase not in {"idle", "ready"}:
                    return SwitchResult(
                        request_id="",
                        operation="resume_fifo",
                        status="busy",
                        target=None,
                        from_game=from_game if isinstance(from_game, str) else None,
                        to_game=None,
                        generation=None,
                        error_code=ERROR_BUSY,
                        detail=f"canonical phase={phase} のためFIFOを開始できません",
                        warnings=(),
                        cleanup_pending=False,
                        receipt=None,
                    )
                # Orphan sweep: a request that died mid-flight stays
                # "accepted"/"allocating" forever and blocks every later
                # claim through the nonterminal-receipts gate.  A stable,
                # ownerless canonical means none of them can be a live
                # driver, so migrate them into the durable FIFO like the
                # orphaned-accepted path does and let the queue drain them
                # in order instead of deadlocking every caller.
                for receipt in list(self.store.receipts.receipts()):
                    if receipt.get("status") in {"allocating", "accepted"}:
                        self.store._requeue_request_locked(
                            tx.lock, str(receipt["request_id"])
                        )
                queued = self.store.receipts.queued()
                if not queued:
                    return SwitchResult(
                        request_id="",
                        operation="resume_fifo",
                        status="succeeded",
                        target=None,
                        from_game=from_game if isinstance(from_game, str) else None,
                        to_game=None,
                        generation=None,
                        error_code=None,
                        detail="ゲーム切替FIFOは空です",
                        warnings=(),
                        cleanup_pending=False,
                        receipt=None,
                    )
                head = copy.deepcopy(queued[0])
                hard_remaining_s = _wall_deadline_remaining_s(
                    head.get("hard_deadline_at")
                )
                if hard_remaining_s is not None and hard_remaining_s <= 0:
                    request_id = str(head.get("request_id") or "")
                    operation = str(head.get("operation") or "resume_fifo")
                    target = head.get("target")
                    result = {
                        "request_id": request_id,
                        "operation": operation,
                        "status": "failed",
                        "from_game": from_game if isinstance(from_game, str) else None,
                        "to_game": target if isinstance(target, str) else None,
                        "generation": head.get("generation"),
                        "error_code": ERROR_TIMEOUT,
                        "detail": "FIFO requestのhard deadlineがclaim前に終了しました",
                    }
                    saved = tx.finish_request(request_id, "failed", result)
                    return _result_from_receipt(saved)
        except GameSwitchBusyError as exc:
            return SwitchResult(
                request_id="",
                operation="resume_fifo",
                status="busy",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_BUSY,
                detail=_safe_detail(exc),
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )

        request_id = str(head.get("request_id") or "")
        operation = str(head.get("operation") or "")
        target = head.get("target")
        timeout = timeout_s
        hard_remaining_s = _wall_deadline_remaining_s(head.get("hard_deadline_at"))
        if hard_remaining_s is not None:
            requested_timeout = (
                self.default_timeout_s if timeout is None else float(timeout)
            )
            # The wall deadline can pass after the protected FIFO snapshot
            # but before this replay enters the claim transaction.  Never
            # feed a now-negative relative timeout into ``_execute``: doing
            # so raises before the exact queued head can reach the atomic
            # hard-deadline check in ``_accept_request_locked``.  A smallest
            # positive budget is only a transport to that check; the durable
            # absolute deadline remains authoritative and an expired head is
            # terminalized before adapter construction.
            timeout = max(min(requested_timeout, hard_remaining_s), 1e-9)
        allow_boundary_timeout_extension = head.get(
            "allow_boundary_timeout_extension", True
        )
        if operation == "start" and isinstance(target, str):
            return self.start(
                target,
                request_id=request_id,
                timeout_s=timeout,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
        if operation == "switch" and isinstance(target, str):
            return self.switch(
                target,
                request_id=request_id,
                timeout_s=timeout,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
        if operation == "stop" and target is None:
            return self.stop(request_id=request_id, timeout_s=timeout)
        if operation == "restart" and isinstance(target, str):
            return self.restart(request_id=request_id, timeout_s=timeout)
        return SwitchResult(
            request_id=request_id,
            operation=operation or "resume_fifo",
            status="failed",
            target=target if isinstance(target, str) else None,
            from_game=None,
            to_game=target if isinstance(target, str) else None,
            generation=head.get("generation"),
            error_code=ERROR_RECOVERY_REQUIRED,
            detail="FIFO先頭のrequestを安全に再実行できないため、先頭を保持しました",
            warnings=(),
            cleanup_pending=False,
            receipt=head,
        )

    def maintain_fifo(
        self,
        *,
        timeout_s: float | None = None,
    ) -> SwitchResult:
        """Recover an expired drain and keep the FIFO moving.

        This is deliberately narrower than :meth:`recover`: a live
        ``draining`` phase is read-only, and failed/recovery-required phases
        are not guessed at.  Once an expired drain is cancelled with an exact
        adapter acknowledgement, the first queued request is replayed outside
        the recovery transaction.  A later invocation continues with the next
        request, so only the FIFO head can be claimed at a time.
        """

        self._log_reset("", "maintain_fifo", None)
        recovered: SwitchResult | None = None
        try:
            with self.store.transaction(blocking=False) as tx:
                state = self.store.canonical.initialize()
                phase = str(state.get("phase"))
                active = state.get("active")
                from_game = active.get("game") if isinstance(active, dict) else None
                if phase == "draining":
                    if not _wall_deadline_expired(state.get("deadline_at")):
                        return SwitchResult(
                            request_id=str(state.get("request_id") or ""),
                            operation=str(state.get("operation") or "maintain_fifo"),
                            status="busy",
                            target=None,
                            from_game=from_game if isinstance(from_game, str) else None,
                            to_game=None,
                            generation=active.get("generation") if isinstance(active, dict) else None,
                            error_code=ERROR_BUSY,
                            detail="試合終了境界の待機中です。deadline前のdrainingには触れません",
                            warnings=(),
                            cleanup_pending=False,
                            receipt=None,
                        )
                    deadline = time.monotonic() + (
                        timeout_s if timeout_s is not None else self.default_timeout_s
                    )
                    recovered = self._recover_draining_locked(tx, state, deadline)
                    current, _migrated = self.store.canonical.load()
                    # A released drain must keep the FIFO moving from either
                    # landing state: ``ready`` when the old runtime was
                    # retained, ``idle`` when the death proof retired it.
                    if current.get("phase") not in {"ready", "idle"}:
                        return recovered
                elif phase in {"idle", "ready"}:
                    pass
                else:
                    if phase in IN_PROGRESS_PHASES and (
                        _wall_deadline_expired(state.get("deadline_at"))
                        or _stale_in_progress(state.get("updated_at"))
                    ):
                        # A crashed in-progress phase (e.g. a rollback whose
                        # driver died) can never finish on its own.  With an
                        # expired deadline or a stale in-progress write there
                        # is no live owner to protect, so reconcile it
                        # through the standard recover path under the same
                        # transaction and let the canonical reach a declared
                        # phase rather than wedge the FIFO watchdog forever.
                        # Calling self.recover() here would open a second
                        # transaction on the lock we already hold, so the
                        # locked reconcile runs on this transaction instead.
                        deadline = time.monotonic() + (
                            timeout_s
                            if timeout_s is not None
                            else self.default_timeout_s
                        )
                        return self._recover_locked(tx, deadline=deadline)
                    return SwitchResult(
                        request_id=str(state.get("request_id") or ""),
                        operation=str(state.get("operation") or "maintain_fifo"),
                        status="failed",
                        target=None,
                        from_game=from_game if isinstance(from_game, str) else None,
                        to_game=None,
                        generation=active.get("generation") if isinstance(active, dict) else None,
                        error_code=ERROR_RECOVERY_REQUIRED,
                        detail=f"canonical phase={phase} は自動FIFO復旧の対象外です",
                        warnings=(),
                        cleanup_pending=False,
                        receipt=None,
                    )
        except GameSwitchBusyError as exc:
            return SwitchResult(
                request_id="",
                operation="maintain_fifo",
                status="busy",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_BUSY,
                detail=_safe_detail(exc),
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )

        resumed = self.resume_queued(timeout_s=timeout_s)
        # _recover_draining_locked intentionally reports the cancelled switch
        # as ``failed/timeout``.  Keep that result visible when there was no
        # queued request, but prefer the newly claimed FIFO head when one was
        # actually resumed.
        if recovered is not None and not resumed.request_id:
            return recovered
        return resumed

    def _watchdog_probe_suppression(self, signature: str) -> int | None:
        """Persisted dedup for repeated agent-watchdog probe outcomes.

        The 30s maintenance tick and the corner loops call
        :meth:`repair_active_agent` from fresh processes, so repeat
        suppression is kept in a small state file rather than memory.
        Returns ``None`` when this outcome is a repeat still inside the
        suppression window (nothing should be logged).  Otherwise records
        the emission and returns how many repeats of the same outcome were
        suppressed since it was last emitted (0 for a new outcome).
        """

        path = Path(self.store.state_dir) / WATCHDOG_PROBE_STATE_FILE
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        now = dt.datetime.now(dt.timezone.utc)
        emitted_at: dt.datetime | None = None
        if previous.get("signature") == signature:
            try:
                emitted_at = dt.datetime.fromisoformat(
                    str(previous.get("emitted_at") or "").replace("Z", "+00:00")
                )
            except ValueError:
                emitted_at = None
            if emitted_at is not None and emitted_at.tzinfo is None:
                emitted_at = emitted_at.replace(tzinfo=dt.timezone.utc)
        try:
            suppressed = int(previous.get("suppressed") or 0)
        except (TypeError, ValueError):
            suppressed = 0
        if emitted_at is not None and (now - emitted_at).total_seconds() < WATCHDOG_PROBE_REPEAT_S:
            self._write_watchdog_probe_state(
                path,
                {
                    "signature": signature,
                    "emitted_at": str(previous.get("emitted_at")),
                    "suppressed": suppressed + 1,
                },
            )
            return None
        self._write_watchdog_probe_state(
            path,
            {"signature": signature, "emitted_at": _utc_now(), "suppressed": 0},
        )
        return suppressed if emitted_at is not None else 0

    def _write_watchdog_probe_state(self, path: Path, record: dict[str, object]) -> None:
        try:
            atomic_write_json(path, record)
        except OSError:
            # Probe logging is best-effort; a lost dedup marker only means
            # the next identical outcome is logged again.
            pass

    def repair_active_agent(
        self,
        *,
        game: str | None = None,
        timeout_s: float | None = None,
    ) -> bool | None:
        """Probe and, when necessary, restart only the active runtime's agent.

        ``alive`` proves that the game session still exists, but it does not
        prove that the generation-owned bot window is still running.  A
        corner can therefore remain ``active`` while the game waits forever
        for input.  This watchdog is intentionally narrower than ``recover``:
        it requires canonical ``ready`` state, keeps the active runtime and
        lease unchanged, and touches only that runtime's agent window.

        Return values are deliberately tri-state:

        * ``True``: no repair was needed, or the agent was restarted and
          observed alive;
        * ``False``: the agent was known dead but the game-specific repair
          failed;
        * ``None``: the state/capability was not safely repairable or was
          temporarily busy/unknown.  In this case no agent mutation is made.
        """

        self._log_reset("", "agent_watchdog", game)
        try:
            budget = AGENT_REPAIR_TIMEOUT_S if timeout_s is None else float(timeout_s)
        except (TypeError, ValueError):
            budget = AGENT_REPAIR_TIMEOUT_S
        if budget <= 0:
            return None
        deadline = time.monotonic() + budget

        def log_probe(
            *,
            result: str,
            error_code: str | None = None,
            detail: str | None = None,
        ) -> None:
            ctx = _log_ctx_get()
            signature = json.dumps(
                {
                    "result": result,
                    "error_code": error_code,
                    "detail": detail,
                    "from_game": ctx.get("from_game"),
                    "generation": ctx.get("generation"),
                    "runtime_id": ctx.get("runtime_id"),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            suppressed = self._watchdog_probe_suppression(signature)
            if suppressed is None:
                return
            if suppressed:
                note = f"同一結果を{suppressed}回分間引きました"
                detail = f"{detail}（{note}）" if detail else note
            self._log(
                "agent_watchdog",
                phase="ready",
                result=result,
                error_code=error_code,
                detail=detail,
            )

        try:
            with self.store.transaction(blocking=False):
                state = self.store.canonical.initialize()
                phase = str(state.get("phase"))
                active = state.get("active")
                active_game = active.get("game") if isinstance(active, dict) else None
                if phase != "ready" or not isinstance(active, dict) or not isinstance(active_game, str):
                    log_probe(
                        result="skipped",
                        error_code=ERROR_BUSY if phase not in {"idle", "ready"} else None,
                        detail=f"canonical phase={phase} にagent repairを適用できません",
                    )
                    return None
                if game is not None and active_game != game:
                    log_probe(result="skipped", detail="active gameが要求対象と一致しません")
                    return None

                spec = RuntimeSpec.from_runtime(self.store.state_dir, active)
                self._log_update(
                    from_game=active_game,
                    to_game=active_game,
                    target=active_game,
                    generation=spec.generation,
                    runtime_id=spec.runtime_id,
                )
                adapter = self._make_adapter(spec, deadline)
                if not bool(getattr(adapter, "agent_enabled", False)):
                    log_probe(result="not_required")
                    return True

                agent_alive = getattr(adapter, "agent_alive", None)
                stop_agent = getattr(adapter, "stop_agent", None)
                start_agent = getattr(adapter, "start_agent", None)
                if not all(callable(method) for method in (agent_alive, stop_agent, start_agent)):
                    log_probe(
                        result="unknown",
                        error_code=ERROR_PROBE_FAILED,
                        detail="active adapterにagent liveness/restart capabilityがありません",
                    )
                    return None

                try:
                    alive = self._call_adapter(
                        lambda cancel: agent_alive(deadline, cancel),
                        deadline,
                        self.step_timeouts.probe_s,
                        "agent_alive",
                    )
                except Exception as exc:  # noqa: BLE001 - probe is fail-closed
                    log_probe(
                        result="unknown",
                        error_code=ERROR_PROBE_FAILED,
                        detail=_safe_detail(exc),
                    )
                    return None
                if bool(alive):
                    log_probe(result="alive")
                    return True

                # Do not recreate an agent for a runtime whose game process
                # has also disappeared.  That case belongs to the normal
                # coordinator recovery path, not this game-only watchdog.
                if self._probe_alive(adapter, deadline) is not True:
                    log_probe(
                        result="unknown",
                        error_code=ERROR_PROBE_FAILED,
                        detail="active game runtimeの生存を確認できません",
                    )
                    return None

                try:
                    self._call_adapter(
                        lambda cancel: stop_agent(deadline, cancel),
                        deadline,
                        self.step_timeouts.stop_agent_s,
                        "stop_agent",
                    )
                    self._call_adapter(
                        lambda cancel: start_agent(deadline, cancel),
                        deadline,
                        self.step_timeouts.agent_start_s,
                        "start_agent",
                    )
                    # A freshly-created tmux window may need a short moment
                    # for the command to replace the shell.  Verify the
                    # result instead of declaring recovery from create_window
                    # alone.
                    for attempt in range(5):
                        alive = self._call_adapter(
                            lambda cancel: agent_alive(deadline, cancel),
                            deadline,
                            self.step_timeouts.probe_s,
                            "agent_alive",
                        )
                        if bool(alive):
                            log_probe(result="repaired")
                            return True
                        if attempt < 4:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            time.sleep(min(0.2, remaining))
                except Exception as exc:  # noqa: BLE001 - keep corner alive
                    log_probe(
                        result="failed",
                        error_code=ERROR_AGENT_START_FAILED,
                        detail=_safe_detail(exc),
                    )
                    return False

                log_probe(
                    result="failed",
                    error_code=ERROR_AGENT_START_FAILED,
                    detail="agent repair後の生存確認に失敗しました",
                )
                return False
        except GameSwitchBusyError as exc:
            log_probe(result="busy", error_code=ERROR_BUSY, detail=_safe_detail(exc))
            return None
        except Exception as exc:  # noqa: BLE001 - watchdog must not kill the corner
            log_probe(
                result="unknown",
                error_code=ERROR_PROBE_FAILED,
                detail=_safe_detail(exc),
            )
            return None

    # --- request plumbing --------------------------------------------------

    def _execute(
        self,
        operation: str,
        target: str | None,
        *,
        games: list[str] | None = None,
        request_id: str | None = None,
        timeout_s: float | None = None,
        payload: Mapping[str, object] | None = None,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        request_id = new_request_id() if request_id is None else validate_request_id(request_id)
        if operation == "restart":
            if target is not None:
                raise NameValidationError("restart にはtarget gameを指定できません")
            target = None  # resolved from the active runtime inside the lock
        else:
            operation, target = validate_request(operation, target)
        if not allow_boundary_timeout_extension:
            # The hard-cap policy is part of new request identity. A replay
            # that drops it fails closed instead of silently re-enabling a
            # game-specific round-boundary extension. Pre-deployment queued
            # receipts did not carry this marker; honor their old identity
            # while still applying the caller's hard cap during migration.
            legacy_payload = dict(payload or {})
            existing = self.store.receipts.load(request_id)
            legacy_operation = operation
            if (
                isinstance(existing, dict)
                and operation == "start"
                and existing.get("operation") == "switch"
                and existing.get("target") == target
            ):
                legacy_operation = "switch"
            legacy_matches = bool(
                isinstance(existing, dict)
                and existing.get("target") == target
                and existing.get("payload_hash")
                == _request_payload_hash(legacy_operation, target, legacy_payload)
            )
            if legacy_matches:
                payload = legacy_payload
            else:
                payload = {
                    **legacy_payload,
                    "_allow_boundary_timeout_extension": False,
                }
        if operation == "rotate":
            # The rotation list selects the target, so it must be part of the
            # request identity: a resend with a different list is a conflict.
            payload = {**(payload or {}), "rotation_games": list(games or [])}
        timeout = float(timeout_s if timeout_s is not None else self.default_timeout_s)
        if timeout <= 0:
            raise ValueError("timeout_s は正の値である必要があります")
        if type(allow_boundary_timeout_extension) is not bool:
            raise ValueError("allow_boundary_timeout_extension はboolである必要があります")
        deadline = time.monotonic() + timeout
        deadline_at = (
            dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=timeout)
        ).isoformat().replace("+00:00", "Z")
        self._log_reset(request_id, operation, target)
        self._log("requested", phase="requested")
        # The writer is released during boundary waits, so a stale driver
        # finishing its rollback can hold it for a few milliseconds exactly
        # when a recovery request enters.  One non-blocking attempt would
        # spuriously report busy/in_progress here (#1159); retry briefly
        # within the caller's budget before degrading.  A live drain
        # outlasts this window, so genuine busyness still reports busy.
        acquire_until = time.monotonic() + min(
            ENTRY_ACQUIRE_RETRY_S, max(deadline - time.monotonic(), 0.0)
        )
        while True:
            try:
                with self.store.transaction() as tx:
                    return self._execute_locked(
                        tx,
                        request_id,
                        operation,
                        target,
                        payload,
                        deadline,
                        deadline_at,
                        games=games,
                        allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                    )
            except GameSwitchBusyError:
                now = time.monotonic()
                if now >= acquire_until:
                    return self._classify_busy(request_id, operation, target, payload)
                time.sleep(min(self.poll_interval_s, acquire_until - now))

    def _classify_busy(
        self,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None,
    ) -> SwitchResult:
        if operation == "start":
            # start->switch fallback resend under lock contention: follow the
            # recorded switch receipt (same target and payload) instead of
            # conflicting on the caller's operation.
            receipt = self.store.receipts.load(request_id)
            if (
                receipt is not None
                and str(receipt["operation"]) == "switch"
                and receipt.get("target") == target
                and _request_payload_hash("switch", target, payload or {})
                == receipt.get("payload_hash")
            ):
                operation = "switch"
        if operation == "restart":
            # restart resolves its target inside the lock, so on lock
            # contention the target is unknown unless the request was
            # already accepted.  A fresh restart under contention is simply
            # busy (P0's validate_request would otherwise reject target=None).
            receipt = self.store.receipts.load(request_id)
            if receipt is None or receipt.get("target") is None:
                return SwitchResult(
                    request_id=request_id,
                    operation=operation,
                    status="busy",
                    target=None,
                    from_game=None,
                    to_game=None,
                    generation=None,
                    error_code=ERROR_BUSY,
                    detail="別のゲーム切替が進行中です",
                    warnings=(),
                    cleanup_pending=False,
                    receipt=None,
                )
            target = str(receipt["target"])
        try:
            classified = self.store.classify_request(request_id, operation, target, payload)
        except RequestConflictError as exc:
            return SwitchResult(
                request_id=request_id,
                operation=operation,
                status="request_conflict",
                target=target,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_REQUEST_CONFLICT,
                detail=_safe_detail(exc),
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        except GameSwitchBusyError as exc:
            return SwitchResult(
                request_id=request_id,
                operation=operation,
                status="busy",
                target=target,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_BUSY,
                detail=_safe_detail(exc),
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        if classified.status in TERMINAL_RECEIPT_STATUSES:
            return _result_from_receipt(classified.receipt)
        if classified.status == QUEUED_RECEIPT_STATUS:
            return self._queued_result(classified.receipt)
        return SwitchResult(
            request_id=request_id,
            operation=operation,
            status="in_progress",
            target=target,
            from_game=None,
            to_game=None,
            generation=classified.generation,
            error_code=None,
            detail="同じrequestが進行中です",
            warnings=(),
            cleanup_pending=False,
            receipt=copy.deepcopy(dict(classified.receipt)),
        )

    def _execute_locked(
        self,
        tx: GameSwitchTransaction,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None,
        deadline: float,
        deadline_at: str,
        *,
        games: list[str] | None = None,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        state = self.store.canonical.initialize()
        active = state.get("active")
        if isinstance(active, dict):
            self._log_update(from_game=active.get("game"))
        if operation == "restart" and target is None:
            existing_restart = self.store.receipts.load(request_id)
            if existing_restart is not None and existing_restart.get("target") is not None:
                target = str(existing_restart["target"])
            elif isinstance(active, dict) and isinstance(active.get("game"), str):
                target = str(active["game"])
        if state["phase"] in {"failed", "recovery_required"}:
            return SwitchResult(
                request_id=request_id,
                operation=operation,
                status="failed",
                target=target,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_RECOVERY_REQUIRED,
                detail="canonical stateの復旧が必要です (`docich recover`)",
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        if state["phase"] == "draining":
            # The driver which owns the drain may have released the writer
            # lock while the active game is still accepting input.  A retry
            # must observe that durable in-progress receipt, never enter the
            # generic recovery path and stop the active runtime underneath
            # the boundary wait.
            return self._handle_draining_request_locked(
                tx,
                state,
                request_id,
                operation,
                target,
                payload,
                deadline,
                deadline_at,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
        # A request_id that was already accepted fixes its operation and
        # target.  The only caller-side alias the coordinator sanctions is
        # the start->switch fallback resend under the SAME target and
        # payload: it follows the recorded switch receipt.  Any other
        # operation mismatch falls through and fails as request_conflict at
        # acceptance, per the receipt contract.
        existing = self.store.receipts.load(request_id)
        if existing is not None and operation == "start":
            recorded_operation = str(existing["operation"])
            recorded_target = existing.get("target")
            if recorded_operation == "switch" and recorded_target == target:
                if _request_payload_hash(
                    recorded_operation, recorded_target, payload or {}
                ) == existing.get("payload_hash"):
                    operation = "switch"
        queued = self.store.receipts.queued()
        if state["phase"] not in {"idle", "ready"} and existing is None:
            acceptance = tx.enqueue_request(
                request_id,
                operation,
                target,
                payload,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                hard_deadline_at=(
                    deadline_at if not allow_boundary_timeout_extension else None
                ),
            )
            return self._queued_result(acceptance.receipt, state)
        if queued and queued[0].get("request_id") != request_id:
            if existing is not None and existing.get("status") in TERMINAL_RECEIPT_STATUSES:
                return _result_from_receipt(existing)
            acceptance = tx.enqueue_request(
                request_id,
                operation,
                target,
                payload,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                hard_deadline_at=(
                    deadline_at if not allow_boundary_timeout_extension else None
                ),
            )
            return self._queued_result(acceptance.receipt, state)
        if (
            existing is not None
            and existing.get("status") == QUEUED_RECEIPT_STATUS
            and operation in {"start", "switch"}
            and isinstance(active, dict)
            and active.get("game") == target
            and not (payload is not None and "expected_source" in payload)
        ):
            result = {
                "request_id": request_id,
                "operation": operation,
                "status": "succeeded",
                "from_game": target,
                "to_game": target,
                "generation": existing.get("generation"),
                "detail": "既に起動中です",
            }
            saved = tx.finish_request(request_id, "succeeded", result)
            return _result_from_receipt(saved)
        if operation == "start":
            active = state.get("active")
            if active is not None:
                if active["game"] == target:
                    return SwitchResult(
                        request_id=request_id,
                        operation=operation,
                        status="succeeded",
                        target=target,
                        from_game=target,
                        to_game=target,
                        generation=active["generation"],
                        error_code=None,
                        detail="既に起動中です",
                        warnings=(),
                        cleanup_pending=False,
                        receipt=None,
                    )
                return SwitchResult(
                    request_id=request_id,
                    operation=operation,
                    status="failed",
                    target=target,
                    from_game=active["game"],
                    to_game=target,
                    generation=active["generation"],
                    error_code=ERROR_ALREADY_ACTIVE,
                    detail=f"{active['game']} が起動中です。switch を要求してください",
                    warnings=(),
                    cleanup_pending=False,
                    receipt=None,
                )
        if operation == "restart":
            # The target is fixed at first acceptance: a resend must keep the
            # recorded target so the payload hash matches and the request
            # converges to the same terminal result.
            existing_receipt = self.store.receipts.load(request_id)
            if existing_receipt is not None:
                target = existing_receipt.get("target")
                if target is None:
                    raise StateCorruptError("restart receiptにtargetが記録されていません")
            else:
                active = state.get("active")
                if active is None:
                    return SwitchResult(
                        request_id=request_id,
                        operation=operation,
                        status="failed",
                        target=None,
                        from_game=None,
                        to_game=None,
                        generation=None,
                        error_code=ERROR_NO_ACTIVE_GAME,
                        detail="実行中のゲームがありません",
                        warnings=(),
                        cleanup_pending=False,
                        receipt=None,
                    )
                target = active["game"]
        if (operation == "stop" and state.get("active") is None
                and not (payload is not None and "expected_source" in payload)):
            if existing is not None and existing.get("status") == QUEUED_RECEIPT_STATUS:
                result = {
                    "request_id": request_id,
                    "operation": operation,
                    "status": "succeeded",
                    "from_game": None,
                    "to_game": None,
                    "generation": existing.get("generation"),
                    "detail": "実行中のゲームはありません",
                }
                saved = tx.finish_request(request_id, "succeeded", result)
                return _result_from_receipt(saved)
            return SwitchResult(
                request_id=request_id,
                operation=operation,
                status="succeeded",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=None,
                detail="実行中のゲームはありません",
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        if operation == "rotate":
            current = state["active"]["game"] if state.get("active") else None
            rotate_target = next_rotation_game(games or [], current)
        else:
            rotate_target = None

        try:
            acceptance = tx.accept_request(
                request_id,
                operation,
                None if operation == "rotate" else target,
                payload,
                crash_hook=self.crash_hook,
            )
        except RequestConflictError as exc:
            return SwitchResult(
                request_id=request_id,
                operation=operation,
                status="request_conflict",
                target=target,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_REQUEST_CONFLICT,
                detail=_safe_detail(exc),
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        except StateCorruptError:
            reconciled = self._reconcile_stale_receipt(
                tx, request_id, operation, None if operation == "rotate" else target, payload,
                deadline=deadline,
            )
            if reconciled is not None:
                return reconciled
            raise
        if acceptance.status in TERMINAL_RECEIPT_STATUSES:
            return _result_from_receipt(acceptance.receipt)
        accepted_replay = acceptance.existing and not acceptance.claimed_from_queue
        hard_deadline_at = acceptance.receipt.get("hard_deadline_at")
        hard_remaining_s = _wall_deadline_remaining_s(hard_deadline_at)
        if hard_remaining_s is not None and not accepted_replay:
            if hard_remaining_s <= 0:
                current, _migrated = self.store.canonical.load()
                current_active = current.get("active")
                result = {
                    "request_id": request_id,
                    "operation": operation,
                    "status": "failed",
                    "from_game": (
                        current_active.get("game")
                        if isinstance(current_active, dict)
                        else None
                    ),
                    "to_game": target,
                    "generation": acceptance.generation,
                    "error_code": ERROR_TIMEOUT,
                    "detail": "FIFO requestのhard deadlineがclaim直後に終了しました",
                }
                tx.transition(
                    {"validating"},
                    "ready" if isinstance(current_active, dict) else "idle",
                    updates={
                        "operation": None,
                        "request_id": None,
                        "deadline_at": None,
                        "last_result": result,
                        "last_error": {
                            "error_code": ERROR_TIMEOUT,
                            "detail": result["detail"],
                        },
                    },
                    crash_hook=self.crash_hook,
                )
                saved = tx.finish_request(request_id, "failed", result)
                return _result_from_receipt(saved)
            deadline = min(deadline, time.monotonic() + hard_remaining_s)
            deadline_at = str(hard_deadline_at)
        # Receipt conflict/FIFO/replay rules run first. The source check is
        # atomic with teardown under this exclusive lock, and stale queued
        # restores finish durably without touching the current runtime.
        replay_phase = self.store.canonical.load()[0].get("phase")
        if accepted_replay and replay_phase != "validating":
            # Receipt identity/payload and driver ownership were verified above.
            # A dead accepted driver may already have detached its old active;
            # recover a transaction which already passed its source check.
            # Validating may have crashed before that check and stays fenced.
            # Converge fail-closed through the recovery path.
            recovered = self._recover_locked(tx, deadline=deadline)
            self._log(
                "recovery_finished", phase="",
                result=recovered.status, error_code=recovered.error_code,
                cleanup_pending=recovered.cleanup_pending,
            )
            return recovered
        if payload is not None and "expected_source" in payload:
            expected = payload["expected_source"]
            keys = ("game", "runtime_id", "generation", "lease_id")
            valid = (operation in {"stop", "switch"}
                     and isinstance(expected, dict) and set(expected) == set(keys)
                     and type(expected.get("generation")) is int and expected["generation"] > 0
                     and all(isinstance(expected.get(k), str) and expected[k]
                             for k in ("game", "runtime_id", "lease_id")))
            if not valid or not isinstance(active, dict) or any(active.get(k) != expected[k] for k in keys):
                result = {"request_id": request_id, "operation": operation, "status": "failed",
                          "from_game": active.get("game") if isinstance(active, dict) else None,
                          "to_game": target, "generation": acceptance.generation,
                          "error_code": ERROR_SOURCE_FENCE_LOST,
                          "detail": "expected source runtime identity no longer matches"}
                tx.transition({"validating"}, "ready" if active else "idle", updates={
                    "operation": None, "request_id": None, "deadline_at": None,
                    "last_result": result,
                    "last_error": {"error_code": result["error_code"], "detail": result["detail"]}},
                    crash_hook=self.crash_hook)
                saved = tx.finish_request(request_id, "failed", result)
                return _result_from_receipt(saved)
        if accepted_replay:
            # Validating replay passed the exact source fence above. Resolve
            # the dead accepted driver without launching a second operation.
            recovered = self._recover_locked(tx, deadline=deadline)
            self._log("recovery_finished", phase="", result=recovered.status,
                      error_code=recovered.error_code,
                      cleanup_pending=recovered.cleanup_pending)
            return recovered
        transition_target = rotate_target if rotate_target is not None else target
        if acceptance.claimed_from_queue and is_hanjuku(transition_target):
            # A queued/replayed Hanjuku switch runs below the corner's
            # prepare_start(): once its durable boundary decision is gone or
            # bound to another request, claim() can only fail inside
            # materialize_runtime and every replay leaves a doomed candidate
            # plus a retiring runtime (g1211/g1215, docich#4356).  Prove the
            # decision is still claimable for this exact request before
            # staging anything; the terminal ``failed``+``timeout`` receipt is
            # the same pre-launch shape the corner already settles.
            try:
                spec = self._candidate_spec(acceptance, transition_target)
                probe_adapter = self._make_adapter(spec, deadline)
                start_claimable = module(transition_target, "hanjuku_resume").start_claimable
                claimable = bool(start_claimable(probe_adapter, request_id))
            except Exception:
                # An unreadable decision is not proof that this request owns it.
                # Never stage a candidate on an indeterminate probe result.
                # Do not include exception text (which may contain local paths).
                claimable = False
            if not claimable:
                current, _migrated = self.store.canonical.load()
                current_active = current.get("active")
                result = {
                    "request_id": request_id,
                    "operation": operation,
                    "status": "failed",
                    "from_game": (
                        current_active.get("game")
                        if isinstance(current_active, dict)
                        else None
                    ),
                    "to_game": transition_target,
                    "generation": acceptance.generation,
                    "error_code": ERROR_TIMEOUT,
                    "detail": "queued/replayed Hanjuku switch has no claimable boundary decision",
                }
                tx.transition(
                    {"validating"},
                    "ready" if isinstance(current_active, dict) else "idle",
                    updates={
                        "operation": None,
                        "request_id": None,
                        "deadline_at": None,
                        "last_result": result,
                        "last_error": {
                            "error_code": ERROR_TIMEOUT,
                            "detail": result["detail"],
                        },
                    },
                    crash_hook=self.crash_hook,
                )
                saved = tx.finish_request(request_id, "failed", result)
                self._log(
                    "replay_decision_lost", phase="failed", result="failed",
                    error_code=ERROR_TIMEOUT, detail=result["detail"],
                )
                return _result_from_receipt(saved)
        self._log_update(
            target=transition_target,
            to_game=transition_target,
            generation=acceptance.generation,
            runtime_id=str(acceptance.receipt["runtime_id"]),
        )
        self._log("accepted", phase="validating")
        return self._run_operation_locked(
            tx,
            acceptance,
            operation,
            transition_target,
            deadline,
            deadline_at,
            allow_boundary_timeout_extension=allow_boundary_timeout_extension,
        )

    def _handle_draining_request_locked(
        self,
        tx: GameSwitchTransaction,
        state: Mapping[str, object],
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None,
        deadline: float,
        deadline_at: str,
        *,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        """Queue requests while an active runtime is awaiting a boundary.

        The current boundary owner remains authoritative.  New requests are
        durably appended and are claimed FIFO after the owner reaches a
        stable phase.  If the owner's durable deadline has expired, recover
        the exact boundary first; a failed recovery leaves the queued request
        intact for a later retry.
        """

        existing = self.store.receipts.load(request_id)
        canonical_request_id = state.get("request_id")
        if existing is None:
            if canonical_request_id == request_id:
                raise StateCorruptError(
                    "draining canonical requestに対応するreceiptがありません"
                )
            acceptance = tx.enqueue_request(
                request_id,
                operation,
                target,
                payload,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                hard_deadline_at=(
                    deadline_at if not allow_boundary_timeout_extension else None
                ),
            )
            queued = self._queued_result(acceptance.receipt, state)
            self._log_update(
                request_id=request_id,
                operation=operation,
                target=target,
            )
            self._log(
                "queued",
                phase="draining",
                result=QUEUED_RECEIPT_STATUS,
                error_code=ERROR_QUEUED,
                detail="先行するゲーム切替要求の完了後に処理します",
            )
            if _wall_deadline_expired(state.get("deadline_at")):
                recovered = self._recover_locked(tx, deadline=deadline)
                self._log(
                    "recovery_finished",
                    phase=str(self.store.canonical.load()[0].get("phase")),
                    result=recovered.status,
                    error_code=recovered.error_code,
                    cleanup_pending=recovered.cleanup_pending,
                )
                current, _migrated = self.store.canonical.load()
                if current.get("phase") == "ready":
                    return self._execute_locked(
                        tx,
                        request_id,
                        operation,
                        target,
                        payload,
                        deadline,
                        deadline_at,
                        allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                    )
            return queued

        recorded_operation = str(existing.get("operation"))
        recorded_target = existing.get("target")
        compare_operation = operation
        if operation == "restart" and recorded_operation == "restart":
            # restart's public API deliberately resolves its target only after
            # accepting the request.  During draining the receipt is the
            # authoritative target, so compare against its recorded operation.
            compare_operation = recorded_operation
            target = recorded_target
        elif operation == "start" and recorded_operation == "switch":
            # Preserve the existing start->switch resend alias used by the
            # non-draining path.
            compare_operation = recorded_operation

        expected_hash = _request_payload_hash(
            recorded_operation, recorded_target, payload or {}
        )
        if (
            compare_operation != recorded_operation
            or target != recorded_target
            or existing.get("payload_hash") != expected_hash
        ):
            return SwitchResult(
                request_id=request_id,
                operation=operation,
                status="request_conflict",
                target=target,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_REQUEST_CONFLICT,
                detail="同じrequest_idが異なるoperation/target/payloadで使用されています",
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        if existing.get("status") in TERMINAL_RECEIPT_STATUSES:
            return _result_from_receipt(existing)
        if (
            request_id != canonical_request_id
            and existing.get("status") != QUEUED_RECEIPT_STATUS
        ):
            # Before the FIFO implementation, a second caller could leave an
            # accepted receipt while the canonical driver waited at a round
            # boundary.  It never owned the canonical slot, so migrate it to
            # the same durable queue used by new callers before attempting
            # recovery or returning to the caller.
            existing = dict(tx.requeue_request(request_id).receipt)
        if existing.get("status") == QUEUED_RECEIPT_STATUS or _wall_deadline_expired(
            state.get("deadline_at")
        ):
            if _wall_deadline_expired(state.get("deadline_at")):
                recovered = self._recover_locked(tx, deadline=deadline)
                self._log(
                    "recovery_finished",
                    phase=str(self.store.canonical.load()[0].get("phase")),
                    result=recovered.status,
                    error_code=recovered.error_code,
                    cleanup_pending=recovered.cleanup_pending,
                )
                current, _migrated = self.store.canonical.load()
                if current.get("phase") == "ready":
                    return self._execute_locked(
                        tx,
                        request_id,
                        operation,
                        target,
                        payload,
                        deadline,
                        deadline_at,
                        allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                    )
            if existing.get("status") == QUEUED_RECEIPT_STATUS:
                return self._queued_result(existing, state)
        return SwitchResult(
            request_id=request_id,
            operation=recorded_operation,
            status="in_progress",
            target=recorded_target,
            from_game=state.get("active")["game"] if state.get("active") else None,
            to_game=recorded_target,
            generation=existing.get("generation"),
            error_code=None,
            detail="試合終了境界を待っています",
            warnings=(),
            cleanup_pending=False,
            receipt=copy.deepcopy(dict(existing)),
        )

    def _reconcile_stale_receipt(
        self,
        tx: GameSwitchTransaction,
        request_id: str,
        operation: str,
        target: str | None,
        payload: Mapping[str, object] | None,
        *, deadline: float,
    ) -> SwitchResult | None:
        """Repair a receipt left non-terminal by a crash after the commit
        write.  Only converges when canonical ``last_result`` names the same
        request; anything else fails closed with StateCorruptError."""
        state, _migrated = self.store.canonical.load()
        last_result = state.get("last_result")
        from_retirement = False
        for runtime in state.get("retiring") or []:
            proof = runtime.get("retirement")
            if isinstance(proof, dict) and proof.get("request_id") == request_id:
                last_result = committed_retirement_result(
                    runtime, self.store.receipts.load(request_id), require_terminal=False,
                )
                from_retirement = True
                break
        if (isinstance(last_result, dict) and last_result.get("source_runtime") is not None
                and last_result.get("request_id") == request_id and not from_retirement):
            raise StateCorruptError("正常退役のcommit markerがありません")
        if not isinstance(last_result, dict) or last_result.get("request_id") != request_id:
            return None
        status = last_result.get("status")
        if status not in TERMINAL_RECEIPT_STATUSES:
            return None
        receipt = self.store.receipts.load(request_id)
        if receipt is None or receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
            return None
        expected_hash = _request_payload_hash(operation, target, payload or {})
        if receipt.get("payload_hash") != expected_hash:
            raise RequestConflictError("同じrequest_idが異なるpayloadで使用されています")
        saved = tx.finish_request(request_id, str(status), dict(last_result))
        warnings: list[str] = []
        cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
        return _result_from_receipt(saved, warnings=tuple(warnings),
                                    cleanup_pending=cleanup_pending)

    def _run_operation_locked(
        self,
        tx: GameSwitchTransaction,
        acceptance: RequestAcceptance,
        operation: str,
        target: str | None,
        deadline: float,
        deadline_at: str,
        *,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        try:
            if operation == "stop":
                return self._stop_locked(tx, acceptance, deadline, deadline_at)
            if operation in {"start", "switch", "restart", "rotate"}:
                return self._switch_locked(
                    tx,
                    acceptance,
                    operation,
                    target,
                    deadline,
                    deadline_at,
                    allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                )
            raise InvalidTransitionError(f"coordinatorは operation {operation} を実行できません")
        except StateCorruptError:
            raise
        except InvalidTransitionError:
            raise
        except DeadlineExceededError as exc:
            return self._rollback_locked(
                tx,
                acceptance,
                deadline,
                target=target,
                error_code=ERROR_TIMEOUT,
                detail=_safe_detail(exc),
            )

    def _check_deadline(self, deadline: float) -> None:
        if time.monotonic() >= deadline:
            raise DeadlineExceededError("request deadline を超過しました")

    def _call_adapter(
        self,
        fn: Callable[[threading.Event], object],
        deadline: float,
        timeout_s: float,
        step_name: str,
    ) -> object:
        """Run one adapter call with a bounded wait.

        The call runs in a daemon worker so that a hung adapter cannot keep
        the exclusive lock forever: after ``timeout_s`` (bounded by the
        request deadline) the step fails with DeadlineExceededError and the
        coordinator rolls back while the lock is released.

        On timeout the ``cancel`` event passed to the adapter is set and the
        worker is given a short grace period to stop, so a cooperative
        adapter cannot complete its side effects after the rollback.  A
        worker still alive after the grace period is abandoned; its late
        side effects are the adapter's contract violation.
        """
        remaining = min(deadline - time.monotonic(), timeout_s)
        if remaining <= 0:
            raise DeadlineExceededError(f"adapter {step_name} のdeadlineを超過しました")
        cancel = threading.Event()
        result: list[object] = []
        error: list[BaseException] = []

        def run() -> None:
            try:
                result.append(fn(cancel))
            except BaseException as exc:  # noqa: BLE001 - re-raised in caller
                error.append(exc)

        worker = threading.Thread(
            target=run, name=f"docich-adapter-{step_name}", daemon=True
        )
        worker.start()
        worker.join(remaining)
        timed_out = False
        if worker.is_alive():
            timed_out = True
            cancel.set()
            worker.join(self.cancel_grace_s)
        if worker.is_alive():
            raise DeadlineExceededError(
                f"adapter {step_name} がtimeoutし、cancelにも応答しません"
            )
        if timed_out:
            raise DeadlineExceededError(f"adapter {step_name} がtimeoutしました")
        if error:
            raise error[0]
        return result[0] if result else None

    def _probe_alive(self, adapter: CoordinatorAdapter, deadline: float) -> bool | None:
        """Probe liveness; None means the probe itself failed (unknown).

        An unknown probe must not be treated as dead: the caller keeps the
        runtime tracked and fails closed instead of clearing it.
        """
        try:
            result = self._call_adapter(
                lambda cancel: adapter.alive(deadline, cancel), deadline, self.step_timeouts.probe_s, "alive"
            )
        except Exception:
            return None
        return bool(result)

    def _probe_processes_gone(
        self, adapter: CoordinatorAdapter, deadline: float
    ) -> bool | None:
        """Adapter death proof; only a conclusive True retires the runtime.

        Adapters may expose ``runtime_processes_gone`` (docich#4693): a
        fail-closed check that zero runtime-owned processes -- pane leaders,
        their descendants and env-tagged orphans -- are still alive.  ``None``
        covers a missing capability, a probe error and an inconclusive adapter
        answer; all of them must keep the conservative retained-active path
        because a stalled-but-live runtime is never a corpse.
        """

        method = getattr(adapter, "runtime_processes_gone", None)
        if not callable(method):
            return None
        try:
            result = self._call_adapter(
                lambda cancel: method(deadline, cancel),
                deadline,
                self.step_timeouts.probe_s,
                "runtime_processes_gone",
            )
        except Exception:
            return None
        if result is True:
            return True
        if result is False:
            return False
        return None

    def _make_adapter(self, spec: RuntimeSpec, deadline: float) -> CoordinatorAdapter:
        adapter = self._call_adapter(
            lambda cancel: self.adapter_factory(spec), deadline, self.step_timeouts.start_s, "factory"
        )
        if not isinstance(adapter, CoordinatorAdapter):
            raise GameSwitchError("adapter factory が CoordinatorAdapter を返していません")
        if not isinstance(adapter.name, str) or not adapter.name:
            raise GameSwitchError("adapter が name を返していません")
        if spec.adapter and adapter.name != spec.adapter:
            # A runtime recorded under one adapter kind must not be torn down
            # by another: fail closed instead of mis-cleaning.
            raise GameSwitchError(
                f"adapter種別が一致しません (canonical={spec.adapter}, factory={adapter.name})"
            )
        return adapter

    # --- start/switch/restart/rotate --------------------------------------

    def _round_boundary_required(self, adapter: CoordinatorAdapter) -> bool:
        """Read the optional game policy without changing P1 compatibility."""

        value = getattr(adapter, "requires_round_boundary", False)
        if type(value) is not bool:
            raise GameSwitchError("adapter.requires_round_boundary はboolである必要があります")
        return value

    def _boundary_timeout_override(self, adapter: CoordinatorAdapter) -> float | None:
        """Per-game boundary wait declared in [lifecycle] (None = default).

        A boundary-requiring game whose matches outlast the request-wide
        deadline declares boundary_timeout_s; the coordinator then extends
        only the boundary wait (never the other steps).
        """

        value = getattr(adapter, "round_boundary_timeout_s", None)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise GameSwitchError("adapter.round_boundary_timeout_s は秒数 (数値) が必要です")
        value = float(value)
        if not value > 0:
            raise GameSwitchError("adapter.round_boundary_timeout_s は正の秒数が必要です")
        return value

    def _materialize_timeout_s(self, adapter: CoordinatorAdapter) -> float:
        """Step cap for materialize_runtime (default: step_timeouts.start_s).

        Adapters whose runtime takes minutes to appear (e.g. soren91's Mac
        cold boot: Chrome start + Unity load + bot navigation, ~2min) may
        declare a numeric ``materialize_timeout_s``.  The cap never exceeds
        the request-wide deadline: ``_call_adapter`` bounds every step by
        ``min(deadline - now, timeout_s)``.
        """
        raw = getattr(adapter, "materialize_timeout_s", None)
        if raw is None:
            return self.step_timeouts.start_s
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise GameSwitchError("adapter.materialize_timeout_s は秒数 (数値) が必要です")
        value = float(raw)
        if not value > 0:
            raise GameSwitchError("adapter.materialize_timeout_s は正の秒数が必要です")
        return value

    @staticmethod
    def _invoke_round_boundary_method(
        method: Callable[..., object],
        request_id: str,
        deadline: float,
        cancel: threading.Event,
    ) -> object:
        """Invoke either the request-id aware or legacy boundary signature.

        The durable request id is part of the new boundary contract.  A small
        signature probe keeps older optional adapters source-compatible while
        avoiding a ``TypeError`` retry that could submit the same request
        twice after an adapter's own body failed with ``TypeError``.
        """

        candidates = (
            ((request_id, deadline, cancel), {}),
            ((deadline, cancel), {}),
            ((), {"request_id": request_id, "deadline": deadline, "cancel": cancel}),
            ((deadline, cancel), {"request_id": request_id}),
            ((request_id,), {"deadline": deadline, "cancel": cancel}),
        )
        try:
            signature = inspect.signature(method)
        except (TypeError, ValueError):
            # Native/builtin callables may not expose a signature.  The new
            # contract is the only safe default for such an adapter.
            return method(request_id, deadline, cancel)
        for args, kwargs in candidates:
            try:
                signature.bind(*args, **kwargs)
            except TypeError:
                continue
            return method(*args, **kwargs)
        # Produce the callable's own useful argument error when no supported
        # contract shape matches rather than silently dropping the request id.
        return method(request_id, deadline, cancel)

    def _await_round_boundary_locked(
        self,
        tx: GameSwitchTransaction,
        adapter: CoordinatorAdapter,
        old_active: Mapping[str, object],
        acceptance: RequestAcceptance,
        deadline: float,
        *,
        allow_timeout_extension: bool = True,
    ) -> float:
        """Wait for a game boundary with the writer lock released.

        Canonical ``draining`` state remains active/observable while the
        adapter waits.  Once the call returns, this method reacquires the
        writer and verifies every identity field before the caller is allowed
        to stop the old runtime.

        Returns the effective deadline for the rest of the transaction.  When
        the game declares ``boundary_timeout_s`` only the boundary wait is
        extended (canonical ``deadline_at`` is extended with it, before the
        lock is released, so a concurrent recovery honors the same window).
        Once the boundary is reached, the remaining steps get back the request
        budget that was left when the wait began, and ``deadline_at`` is
        shortened to match.
        """

        method = getattr(adapter, "request_round_boundary", None)
        required = self._round_boundary_required(adapter)
        if method is None:
            if required:
                raise RoundBoundaryUnsupportedError(
                    "このゲームは試合終了境界を要求しますがadapterが未対応です"
                )
            self._log("round_boundary_skipped", phase="draining")
            return deadline
        if not callable(method):
            raise RoundBoundaryUnsupportedError(
                "adapter.request_round_boundary がcallableではありません"
            )

        override_s = self._boundary_timeout_override(adapter)
        wait_deadline = deadline
        # The boundary wait is the only step the override extends.  Keep the
        # request budget that was left when the wait began for the remaining
        # stop/start/readiness steps (a hung candidate must roll back within
        # the ordinary budget, not hold the writer for the boundary window).
        remaining_before_wait = max(deadline - time.monotonic(), 0.0)
        if override_s is not None and allow_timeout_extension:
            extended = time.monotonic() + override_s
            if extended > wait_deadline:
                wait_deadline = extended
                extended_at = (
                    dt.datetime.now(dt.timezone.utc)
                    + dt.timedelta(seconds=override_s)
                ).isoformat().replace("+00:00", "Z")
                tx.transition(
                    {"draining"},
                    "draining",
                    updates={"deadline_at": extended_at},
                    crash_hook=self.crash_hook,
                )
                self._log(
                    "round_boundary_extended",
                    phase="draining",
                    detail=f"boundary_timeout_s={override_s}",
                )

        self._log("round_boundary_waiting", phase="draining")
        tx.release_for_wait()
        call_error: BaseException | None = None
        result: object = None
        # Reacquisition is a separate, strictly bounded safety window.  Do
        # not use ``max(request_deadline, grace)``: a long request deadline
        # would otherwise allow a stale driver to hold this transaction for
        # the entire request lifetime after the unlocked wait.
        try:
            try:
                result = self._call_adapter(
                    lambda cancel: self._invoke_round_boundary_method(
                        method, acceptance.request_id, wait_deadline, cancel
                    ),
                    wait_deadline,
                    override_s
                    if override_s is not None
                    else self.step_timeouts.round_boundary_s,
                    "round_boundary",
                )
            except BaseException as exc:  # reacquire before propagating
                call_error = exc
        finally:
            # A short emergency grace is deliberately independent of the
            # request deadline: canonical state must not be mutated without
            # reacquiring the writer after the unlocked adapter call.
            reacquire_deadline = time.monotonic() + max(self.round_reacquire_timeout_s, 0.1)
            tx.reacquire_for_wait(deadline=reacquire_deadline, poll_interval_s=self.poll_interval_s)
        if isinstance(call_error, RoundBoundaryUnsupportedError):
            # The adapter was callable, so an unsupported result raised from
            # its body follows the same cancel-before-ready rule as timeout
            # and rejection.  Missing/non-callable capability above remains
            # the only unsupported-before-request fast path.
            call_error.request_started = True
        if call_error is not None:
            raise call_error
        if result is False:
            raise RoundBoundaryError("adapterが試合終了境界をacknowledgeしませんでした")

        current, _migrated = self.store.canonical.load()
        if (
            current.get("phase") != "draining"
            or current.get("request_id") != acceptance.request_id
            or current.get("active") != dict(old_active)
            or current.get("candidate") is not None
            or current.get("previous") is not None
            or _wall_deadline_expired(current.get("deadline_at"))
        ):
            raise RoundBoundaryStateChangedError(
                "draining中にcanonicalのrequest/active identityが変化しました"
            )
        self._log("round_boundary_reached", phase="draining")
        if wait_deadline <= deadline:
            return wait_deadline
        post_deadline = min(wait_deadline, time.monotonic() + remaining_before_wait)
        post_deadline_at = (
            dt.datetime.now(dt.timezone.utc)
            + dt.timedelta(seconds=max(post_deadline - time.monotonic(), 0.0))
        ).isoformat().replace("+00:00", "Z")
        tx.transition(
            {"draining"},
            "draining",
            updates={"deadline_at": post_deadline_at},
            crash_hook=self.crash_hook,
        )
        self._log(
            "round_boundary_budget_restored",
            phase="draining",
            detail=f"remaining_s={remaining_before_wait:.1f}",
        )
        return post_deadline

    def _cancel_round_boundary_locked(
        self,
        tx: GameSwitchTransaction,
        adapter: CoordinatorAdapter | None,
        request_id: str,
    ) -> tuple[bool, str | None]:
        """Cancel an attempted boundary request before clearing ``draining``.

        Cancellation gets its own short deadline because the original switch
        deadline is normally the reason this path was entered.  Returning
        ``False`` keeps canonical state durable and recoverable instead of
        claiming that a stale boundary driver has gone away.
        """

        method = getattr(adapter, "cancel_round_boundary", None) if adapter else None
        if not callable(method):
            return False, "adapter.cancel_round_boundary がcallableではありません"
        before, _ = self.store.canonical.load()
        identity_keys = ("phase", "request_id", "active", "candidate", "previous")
        identity = {key: copy.deepcopy(before.get(key)) for key in identity_keys}
        if identity["phase"] != "draining" or identity["request_id"] != request_id:
            raise RoundBoundaryStateChangedError("cancel開始時にdraining identityが変化しました")
        # Exactly-once adapter cancellation (#2145): claim this request first.
        # The stale driver's failure path and a recovering switch can both pass
        # the identity check below, so a concurrent caller must reuse the
        # claimer's result instead of cancelling the same boundary again.
        with self._boundary_cancel_claims_lock:
            claim = self._boundary_cancel_claims.get(request_id)
            owner = claim is None
            if owner:
                claim = _BoundaryCancelClaim()
                self._boundary_cancel_claims[request_id] = claim
        if not owner:
            timeout = max(self.step_timeouts.round_cancel_s, 0.1)
            tx.release_for_wait()
            try:
                outcome = claim.wait(timeout)
            finally:
                tx.reacquire_for_wait(
                    deadline=time.monotonic() + max(self.round_reacquire_timeout_s, 0.1),
                    poll_interval_s=self.poll_interval_s,
                )
            current, _ = self.store.canonical.load()
            if any(current.get(key) != identity[key] for key in identity_keys):
                raise RoundBoundaryStateChangedError("cancel結果待機中にdraining identityが変化しました")
            return outcome
        try:
            outcome = self._cancel_round_boundary_once(tx, method, request_id)
        except BaseException:
            claim.finish((False, "cancel_boundaryの結果を確認できません"))
            self._retire_boundary_cancel_claim(request_id, claim)
            raise
        claim.finish(outcome)
        if outcome[0] is not True:
            # A refused cancellation keeps ``draining`` durable, so the same
            # request must stay retryable by the next recovery attempt.
            self._retire_boundary_cancel_claim(request_id, claim)
        return outcome

    def _retire_boundary_cancel_claim(self, request_id: str, claim: _BoundaryCancelClaim) -> None:
        with self._boundary_cancel_claims_lock:
            if self._boundary_cancel_claims.get(request_id) is claim:
                self._boundary_cancel_claims.pop(request_id, None)

    def _cancel_round_boundary_once(self, tx, method, request_id: str) -> tuple[bool, str | None]:
        """Perform the single claimed adapter cancellation for one request."""

        before, _ = self.store.canonical.load()
        identity_keys = ("phase", "request_id", "active", "candidate", "previous")
        identity = {key: copy.deepcopy(before.get(key)) for key in identity_keys}
        if identity["phase"] != "draining" or identity["request_id"] != request_id:
            raise RoundBoundaryStateChangedError("cancel開始時にdraining identityが変化しました")
        timeout = max(self.step_timeouts.round_cancel_s, 0.1)
        cancel_deadline = time.monotonic() + timeout
        call_error: BaseException | None = None
        result: object = None
        tx.release_for_wait()
        try:
            result = self._call_adapter(
                lambda cancel: self._invoke_round_boundary_method(
                    method, request_id, cancel_deadline, cancel
                ),
                cancel_deadline,
                timeout,
                "cancel_round_boundary",
            )
        except BaseException as exc:  # noqa: BLE001 - fail closed below
            call_error = exc
        finally:
            tx.reacquire_for_wait(
                deadline=time.monotonic() + max(self.round_reacquire_timeout_s, 0.1),
                poll_interval_s=self.poll_interval_s,
            )
        current, _ = self.store.canonical.load()
        if any(current.get(key) != identity[key] for key in identity_keys):
            raise RoundBoundaryStateChangedError("cancel待機中にdraining identityが変化しました")
        if call_error is not None:
            return False, _safe_detail(call_error)
        if result is False:
            return False, "adapterがcancel_round_boundaryをacknowledgeしませんでした"
        return True, None

    def _round_boundary_failure_locked(
        self,
        tx: GameSwitchTransaction,
        acceptance: RequestAcceptance,
        target: str,
        old_active: Mapping[str, object],
        old_adapter: CoordinatorAdapter | None = None,
        *,
        error_code: str,
        detail: str,
        cancel_boundary: bool = True,
    ) -> SwitchResult:
        """Abort a boundary wait while retaining the old active runtime.

        Once a callable boundary adapter was attempted, its exact request must
        be cancelled before the canonical phase can return to ``ready``.  A
        missing capability is the sole pre-request exception and can roll back
        immediately; failed cancellation leaves ``draining`` durable for
        explicit recovery.
        """

        state, _migrated = self.store.canonical.load()
        if (
            state.get("phase") != "draining"
            or state.get("request_id") != acceptance.request_id
            or state.get("active") != dict(old_active)
        ):
            # A concurrent recovery already terminally cancelled this drain
            # (or a newer request owns the canonical state).  This stale
            # driver must not touch canonical state, receipts, or the old
            # runtime.  Return the decided terminal receipt when this request
            # was recovered, else a stale failure bound to this request --
            # never mistake canonical state for a newer request.
            receipt = self.store.receipts.load(acceptance.request_id)
            if receipt is not None and receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
                return _result_from_receipt(receipt)
            return self._round_boundary_stale_result(
                acceptance,
                target,
                "round boundary失敗時にcanonical identityが変化しています",
            )

        if cancel_boundary:
            try:
                cancel_ok, cancel_detail = self._cancel_round_boundary_locked(
                    tx, old_adapter, acceptance.request_id
                )
            except (RoundBoundaryStateChangedError, DeadlineExceededError) as exc:
                return self._round_boundary_stale_result(
                    acceptance, target, f"boundary cancel後の再検証に失敗しました: {_safe_detail(exc)}"
                )
            if not cancel_ok:
                recovery_detail = (
                    f"{detail}; boundary requestのcancelに失敗しました"
                    + (f": {cancel_detail}" if cancel_detail else "")
                )
                recovery_result = {
                    "request_id": acceptance.request_id,
                    "operation": str(acceptance.receipt["operation"]),
                    "status": "failed",
                    "from_game": old_active["game"],
                    "to_game": target,
                    "generation": acceptance.generation,
                    "error_code": ERROR_RECOVERY_REQUIRED,
                    "detail": recovery_detail,
                }
                # Keep request_id/operation/active and the in-progress receipt
                # intact.  A later explicit recover() can retry the same
                # identity-bound cancellation; no stale boundary result may
                # turn this into a new switch.
                tx.transition(
                    {"draining"},
                    "draining",
                    updates={
                        "last_result": recovery_result,
                        "last_error": {
                            "error_code": ERROR_RECOVERY_REQUIRED,
                            "detail": recovery_detail,
                        },
                    },
                    crash_hook=self.crash_hook,
                )
                self._log(
                    "round_boundary_recovery_required",
                    phase="draining",
                    result="failed",
                    error_code=ERROR_RECOVERY_REQUIRED,
                    detail=recovery_detail,
                )
                return SwitchResult(
                    request_id=acceptance.request_id,
                    operation=str(acceptance.receipt["operation"]),
                    status="failed",
                    target=target,
                    from_game=old_active["game"],
                    to_game=target,
                    generation=acceptance.generation,
                    error_code=ERROR_RECOVERY_REQUIRED,
                    detail=recovery_detail,
                    warnings=(),
                    cleanup_pending=False,
                    receipt=copy.deepcopy(dict(acceptance.receipt)),
                )
        # A boundary can fail because the old runtime is already gone (for
        # example Hanjuku exited before terminal evidence, docich#3521).
        # Retaining that corpse as ``active`` leaves a dead game tracked as
        # live forever: nothing re-queues the drain, the presentation stays
        # stopped, and the orphaned agent keeps observation-retrying a
        # runtime nobody can reach.  Probe once on a fresh budget; only a
        # definitive "not alive" retires the runtime -- an unknown probe
        # keeps the conservative retained-active path below.
        if old_adapter is not None and self._probe_alive(
            old_adapter, time.monotonic() + self.step_timeouts.probe_s
        ) is False:
            return self._retire_dead_active_locked(
                tx,
                acceptance.request_id,
                str(acceptance.receipt["operation"]),
                acceptance.generation,
                target,
                old_active,
                old_adapter,
                state,
                error_code=error_code,
                detail=detail,
                boundary_cancelled=bool(cancel_boundary),
            )
        last_result = {
            "request_id": acceptance.request_id,
            "operation": str(acceptance.receipt["operation"]),
            "status": "failed",
            "from_game": old_active["game"],
            "to_game": target,
            "generation": acceptance.generation,
            "error_code": error_code,
            "detail": detail,
            "failure_phase": "round_boundary",
            "retained_active": copy.deepcopy(dict(old_active)),
            "boundary_cancelled": bool(cancel_boundary),
        }
        tx.transition(
            {"draining"},
            "ready",
            updates={
                "active": dict(old_active),
                "candidate": None,
                "previous": None,
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "last_result": last_result,
                "last_error": {"error_code": error_code, "detail": detail},
            },
            crash_hook=self.crash_hook,
        )
        receipt = tx.finish_request(acceptance.request_id, "failed", last_result)
        self._log(
            "round_boundary_failed",
            phase="ready",
            result="failed",
            error_code=error_code,
            detail=detail,
        )
        return _result_from_receipt(receipt)

    def _retire_dead_active_locked(
        self,
        tx: GameSwitchTransaction,
        request_id: str,
        operation: str,
        generation: int | None,
        target: str | None,
        old_active: Mapping[str, object],
        old_adapter: CoordinatorAdapter,
        state: Mapping[str, object],
        *,
        error_code: str,
        detail: str,
        boundary_cancelled: bool,
    ) -> SwitchResult:
        """Collect a boundary failure whose old runtime is confirmed dead.

        The retained-active path exists so a still-playing game survives a
        failed switch; a confirmed-dead runtime can never be drained again,
        so it is moved to ``retiring`` first (crash-safe tracking, retried by
        the normal recovery cleanup) and torn down immediately on a fresh
        budget -- the request deadline is typically spent by the failed
        boundary wait, same rule as rollback.  The canonical update must
        land before teardown: contained adapters refuse to clean a runtime
        still committed in ``active``/``previous`` (safe-boundary contract),
        so the runtime is uncommitted first and collected second.  A teardown
        that cannot be confirmed leaves the entry in ``retiring`` rather than
        re-publishing the corpse as active.
        """
        retiring_entry = {**dict(old_active), "cleanup_role": "failed_boundary_active"}
        tx.transition(
            {"draining"},
            "idle",
            updates={
                "active": None,
                "candidate": None,
                "previous": None,
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "retiring": [retiring_entry, *(state.get("retiring") or [])],
                "last_error": {"error_code": error_code, "detail": detail},
            },
            crash_hook=self.crash_hook,
        )
        torn_down = self._teardown_runtime(
            old_adapter, time.monotonic() + self.rollback_timeout_s
        )
        warnings: list[str] = []
        cleanup_pending = not torn_down
        if not torn_down:
            warnings.append("停止確認済みruntimeの回収を確認できませんでした")
        last_result = {
            "request_id": request_id,
            "operation": operation,
            "status": "failed",
            "from_game": old_active["game"],
            "to_game": target,
            "generation": generation,
            "error_code": error_code,
            "detail": detail,
            "failure_phase": "round_boundary",
            # The runtime was provably dead, so nothing is retained: the
            # restore-replay proof in retro_corner must not revive it.
            "retained_active": None,
            "active_retired": True,
            "boundary_cancelled": boundary_cancelled,
            "cleanup_pending": cleanup_pending,
        }
        tx.transition(
            {"idle"},
            "idle",
            updates={
                "retiring": (
                    list(state.get("retiring") or [])
                    if torn_down
                    else [retiring_entry, *(state.get("retiring") or [])]
                ),
                "last_result": last_result,
            },
            crash_hook=self.crash_hook,
        )
        receipt = tx.finish_request(request_id, "failed", last_result)
        if torn_down:
            self._write_retire_marker(retiring_entry, warnings, "idle")
            self._prune_browser_profiles(warnings)
        try:
            self._write_mirror(None)
        except Exception as exc:
            warnings.append(f"current_game mirror更新失敗: {_safe_detail(exc)}")
        self._log(
            "round_boundary_failed",
            phase="idle",
            result="failed",
            error_code=error_code,
            detail=detail,
            cleanup_pending=cleanup_pending,
        )
        return _result_from_receipt(
            receipt, warnings=tuple(warnings), cleanup_pending=cleanup_pending
        )

    def _round_boundary_stale_result(
        self,
        acceptance: RequestAcceptance,
        target: str,
        detail: str,
    ) -> SwitchResult:
        """Report a driver that cannot safely finish a durable drain.

        This path deliberately does not touch canonical state or the receipt:
        the old runtime remains tracked and a later explicit recovery can
        cancel the request after verifying the boundary worker is gone.
        """

        return SwitchResult(
            request_id=acceptance.request_id,
            operation=str(acceptance.receipt["operation"]),
            status="failed",
            target=target,
            from_game=None,
            to_game=target,
            generation=acceptance.generation,
            error_code=ERROR_RECOVERY_REQUIRED,
            detail=detail,
            warnings=(),
            cleanup_pending=False,
            receipt=copy.deepcopy(dict(acceptance.receipt)),
        )

    def _emit_post_commit(self, game: str) -> None:
        """Run the post-commit hook without ever failing a committed switch.

        The hook is best-effort and cosmetic (Twitch category).  A raising
        hook must not turn a successful switch into a failed one, so failures
        are only recorded in the switch log.
        """

        hook = self.post_commit
        if hook is None:
            return
        try:
            hook(game)
        except Exception as exc:
            self._log(
                "post_commit_failed",
                phase="ready",
                result="succeeded",
                detail=_safe_detail(exc),
            )

    def _switch_locked(
        self,
        tx: GameSwitchTransaction,
        acceptance: RequestAcceptance,
        operation: str,
        target: str,
        deadline: float,
        deadline_at: str,
        *,
        allow_boundary_timeout_extension: bool = True,
    ) -> SwitchResult:
        state, _migrated = self.store.canonical.load()
        old_active = state.get("active")
        spec = self._candidate_spec(acceptance, target)
        try:
            adapter = self._make_adapter(spec, deadline)
        except Exception as exc:
            return self._rollback_locked(
                tx,
                acceptance,
                deadline,
                target=target,
                error_code=_failure_code(exc, ERROR_INVALID_GAME),
                detail=_safe_detail(exc),
            )
        spec = replace(spec, adapter=adapter.name)

        self._check_deadline(deadline)
        tx.transition(
            {"validating"}, "preparing", updates={"deadline_at": deadline_at},
            crash_hook=self.crash_hook,
        )
        self._log("validated", phase="preparing")
        try:
            if getattr(adapter, "preflight_outside_lock", False) is True:
                # #7293 中期対応: preflight が高コストだが切替状態に依存しない
                # (canonical state を読み書きしないコンテンツ生成など) adapter は
                # preflight_outside_lock = True を宣言し、writer lock を保持せずに
                # 実行する。時事コーナーの Web 調査 + LLM チェーン (最大360秒) の
                # 間に手動切替・他コーナー切替・保守の recover() がブロックされる
                # のを防ぐため。round boundary 待機と同じく release → 実行 →
                # 短い独立猶予で reacquire → canonical identity の再検証、という
                # 既存の規律をそのまま使う。
                identity_keys = ("phase", "request_id", "active", "candidate", "previous")
                before, _before_missing = self.store.canonical.load()
                identity = {key: copy.deepcopy(before.get(key)) for key in identity_keys}
                preflight_error: BaseException | None = None
                tx.release_for_wait()
                try:
                    self._call_adapter(
                        lambda cancel: adapter.preflight(deadline, cancel),
                        deadline,
                        adapter_preflight_timeout(adapter, self.step_timeouts.preflight_s),
                        "preflight",
                    )
                except BaseException as exc:  # noqa: BLE001 - reacquire before handling
                    preflight_error = exc
                finally:
                    # canonical を writer なしで変更してはならないので、再取得は
                    # リクエスト deadline ではなく独立した短い猶予で行う
                    # (round boundary 待機と同じ。失敗時は in-progress のまま
                    # recovery へ委ねる)。
                    tx.reacquire_for_wait(
                        deadline=time.monotonic() + max(self.round_reacquire_timeout_s, 0.1),
                        poll_interval_s=self.poll_interval_s,
                    )
                current, _after_missing = self.store.canonical.load()
                if any(current.get(key) != identity[key] for key in identity_keys):
                    # ロック解放中に recovery 等が介入していた場合、canonical /
                    # receipt の状態はそちらが所有する。stale な driver から
                    # rollback や runtime 操作を行わない (boundary wait と同じ規則)。
                    receipt = self.store.receipts.load(acceptance.request_id)
                    if receipt is not None and receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
                        return _result_from_receipt(receipt)
                    return self._round_boundary_stale_result(
                        acceptance, target, "preflight中にcanonical identityが変化しました"
                    )
                if preflight_error is not None:
                    raise preflight_error
            else:
                self._call_adapter(
                    lambda cancel: adapter.preflight(deadline, cancel),
                    deadline,
                    adapter_preflight_timeout(adapter, self.step_timeouts.preflight_s),
                    "preflight",
                )
        except Exception as exc:
            return self._rollback_locked(
                tx,
                acceptance,
                deadline,
                target=target,
                error_code=_failure_code(exc, ERROR_PREPARE_FAILED),
                detail=_safe_detail(exc),
            )
        self._log("prepared", phase="preparing")
        self._check_deadline(deadline)

        yield_skip = False
        if old_active is not None:
            old_spec = RuntimeSpec.from_runtime(self.store.state_dir, old_active)
            try:
                old_adapter = self._make_adapter(old_spec, deadline)
            except Exception as exc:
                return self._rollback_locked(
                    tx,
                    acceptance,
                    deadline,
                    target=target,
                    error_code=ERROR_PREPARE_FAILED,
                    detail=f"old runtime adapter: {_safe_detail(exc)}",
                )
            boundary_method = getattr(old_adapter, "request_round_boundary", None)
            boundary_required = self._round_boundary_required(old_adapter)
            yield_skip = self._yield_skip_for_old_active(
                old_active, target, self.corner_owns_game)
            if yield_skip:
                # ADR 0009 段階4: broadcast yield 活性時は drain を待たず即座に
                # 配信面を明け渡し、sorengame の停止も行わない（バックグラウンド
                # 継続プレイ）。state machine 上は quiescing へ遷移するが、
                # stop_agent/cleanup/wait_stopped はすべてスキップする。
                self._log(
                    "yield_skip_drain",
                    phase="preparing",
                    detail="broadcast yield active; skipping round boundary and stop",
                )
                tx.transition(
                    {"preparing"}, "quiescing",
                    updates={"active": None, "previous": old_active},
                    crash_hook=self.crash_hook,
                )
            elif self._runtime_confirmed_dead(old_adapter, deadline):
                # Issue #3521: canonical active still tracks a runtime whose
                # game already exited (e.g. quiesce_failed left it behind and
                # presentation later went stopped).  A dead runtime has no
                # round boundary to wait for; reclaim it through the ordinary
                # quiesce path so stop_agent/cleanup collect the residue and
                # the switch proceeds instead of re-failing on a stale active.
                self._log(
                    "active_stale_reclaim",
                    phase="preparing",
                    detail="tracked active runtime is already dead; skipping round boundary",
                )
                tx.transition(
                    {"preparing"}, "quiescing",
                    updates={"active": None, "previous": old_active},
                    crash_hook=self.crash_hook,
                )
            elif callable(boundary_method) or boundary_required:
                tx.transition(
                    {"preparing"}, "draining",
                    crash_hook=self.crash_hook,
                )
                self._log("drain_started", phase="draining")
                try:
                    deadline = self._await_round_boundary_locked(
                        tx,
                        old_adapter,
                        old_active,
                        acceptance,
                        deadline,
                        allow_timeout_extension=allow_boundary_timeout_extension,
                    )
                except RoundBoundaryStateChangedError:
                    # A concurrent recovery may have terminally cancelled an
                    # expired drain after the writer was released.  It owns
                    # the resulting canonical/receipt state; never stop the
                    # runtime from this stale driver.
                    receipt = self.store.receipts.load(acceptance.request_id)
                    if receipt is not None and receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
                        return _result_from_receipt(receipt)
                    return self._round_boundary_stale_result(
                        acceptance, target, "draining中にcanonical identityが変化しました"
                    )
                except RoundBoundaryUnsupportedError as exc:
                    return self._round_boundary_failure_locked(
                        tx,
                        acceptance,
                        target,
                        old_active,
                        old_adapter,
                        error_code=ERROR_ROUND_BOUNDARY_UNSUPPORTED,
                        detail=_safe_detail(exc),
                        cancel_boundary=bool(getattr(exc, "request_started", False)),
                    )
                except ReadinessTimeoutError as exc:
                    return self._round_boundary_failure_locked(
                        tx,
                        acceptance,
                        target,
                        old_active,
                        old_adapter,
                        error_code=ERROR_TIMEOUT,
                        detail=_safe_detail(exc),
                    )
                except DeadlineExceededError as exc:
                    if tx.lock._file is None:
                        # We could not regain the writer after the unlocked
                        # adapter call.  Leave durable draining state
                        # untouched; recover() must explicitly cancel it
                        # before any stop.
                        return self._round_boundary_stale_result(
                            acceptance,
                            target,
                            f"draining後のlock再取得に失敗しました: {_safe_detail(exc)}",
                        )
                    return self._round_boundary_failure_locked(
                        tx,
                        acceptance,
                        target,
                        old_active,
                        old_adapter,
                        error_code=ERROR_TIMEOUT,
                        detail=_safe_detail(exc),
                    )
                except Exception as exc:
                    return self._round_boundary_failure_locked(
                        tx,
                        acceptance,
                        target,
                        old_active,
                        old_adapter,
                        error_code=ERROR_QUIESCE_FAILED,
                        detail=_safe_detail(exc),
                    )
                tx.transition(
                    {"draining"}, "quiescing",
                    updates={"active": None, "previous": old_active},
                    crash_hook=self.crash_hook,
                )
            else:
                # Legacy adapters without an explicit boundary capability
                # retain the pre-existing immediate-quiesce semantics.  New
                # game definitions opt into the guarded branch above.
                tx.transition(
                    {"preparing"}, "quiescing",
                    updates={"active": None, "previous": old_active},
                    crash_hook=self.crash_hook,
                )
            self._log("quiesce_started", phase="quiescing")
            if yield_skip:
                # ADR 0009 段階4: yield 時は stop_agent/cleanup/wait_stopped を
                # すべてスキップし、sorengame をバックグラウンドで継続させる。
                # runtime は retiring にも入れず、canonical state からは
                # 完全に外す（生存している runtime を停止済みとして追跡しない）。
                self._log(
                    "yield_skip_stop",
                    phase="quiescing",
                    detail="sorengame runtime spared for background play",
                )
            else:
                try:
                    self._call_adapter(
                        lambda cancel: old_adapter.stop_agent(deadline, cancel),
                        deadline,
                        self.step_timeouts.stop_agent_s,
                        "stop_agent",
                    )
                    self._call_adapter(
                        lambda cancel: old_adapter.cleanup_runtime(deadline, cancel),
                        deadline,
                        self.step_timeouts.cleanup_s,
                        "cleanup",
                    )
                except Exception as exc:
                    return self._rollback_locked(
                        tx,
                        acceptance,
                        deadline,
                        target=target,
                        error_code=_failure_code(exc, ERROR_QUIESCE_FAILED),
                        detail=_safe_detail(exc),
                    )
                if not self._wait_stopped(old_adapter, deadline):
                    return self._rollback_locked(
                        tx,
                        acceptance,
                        deadline,
                        target=target,
                        error_code=ERROR_QUIESCE_FAILED,
                        detail="旧runtimeの停止を確認できませんでした",
                    )
            self._log("quiesced", phase="quiescing")
        else:
            tx.transition({"preparing"}, "quiescing", crash_hook=self.crash_hook)
            self._log("quiesce_started", phase="quiescing")
            self._log("quiesced", phase="quiescing")

        candidate_rd = runtime_state_dict(spec, _utc_now())
        tx.transition(
            {"quiescing"}, "starting", updates={"candidate": candidate_rd},
            crash_hook=self.crash_hook,
        )
        try:
            self._call_adapter(
                lambda cancel: adapter.materialize_runtime(deadline, cancel),
                deadline,
                self._materialize_timeout_s(adapter),
                "materialize",
            )
        except Exception as exc:
            return self._rollback_locked(
                tx,
                acceptance,
                deadline,
                target=target,
                error_code=_failure_code(exc, ERROR_START_FAILED),
                detail=_safe_detail(exc),
            )
        self._log("candidate_started", phase="starting")
        self._check_deadline(deadline)

        tx.transition({"starting"}, "probing", crash_hook=self.crash_hook)
        self._log("probe_started", phase="probing")
        try:
            self._call_adapter(
                lambda cancel: adapter.readiness(deadline, cancel),
                deadline,
                max(deadline - time.monotonic(), 0.0),
                "readiness",
            )
        except Exception as exc:
            return self._rollback_locked(
                tx,
                acceptance,
                deadline,
                target=target,
                error_code=_failure_code(exc),
                detail=_safe_detail(exc),
            )
        self._log("ready", phase="probing")
        self._check_deadline(deadline)

        if adapter.agent_enabled:
            try:
                self._call_adapter(
                    lambda cancel: adapter.start_agent(deadline, cancel),
                    deadline,
                    self.step_timeouts.agent_start_s,
                    "start_agent",
                )
            except Exception as exc:
                return self._rollback_locked(
                    tx,
                    acceptance,
                    deadline,
                    target=target,
                    error_code=_failure_code(exc, ERROR_AGENT_START_FAILED),
                    detail=_safe_detail(exc),
                )
        self._log("agent_staged", phase="probing")
        self._check_deadline(deadline)

        state, _migrated = self.store.canonical.load()
        old_for_retiring = state.get("previous")
        retiring = state.get("retiring") or []
        from_game = old_active["game"] if old_active is not None else None
        last_result = {
            "request_id": acceptance.request_id,
            "operation": operation,
            "status": "succeeded",
            "from_game": from_game,
            "to_game": target,
            "generation": acceptance.generation,
            "source_runtime": ({k: old_for_retiring[k] for k in RUNTIME_IDENTITY_KEYS}
                               if old_for_retiring is not None else None),
            "active_runtime": {k: candidate_rd[k] for k in
                               ("game", "runtime_id", "generation", "lease_id")},
        }
        if old_for_retiring is not None and not yield_skip:
            # Publish source identity + R atomically with the new active.
            # Keep the complete commit result to reconcile a crash before
            # finish_request even if a subsequent recovery loses active.
            # ADR 0009 段階4: yield_skip 時は runtime が生存しているため
            # retiring に入れない（停止済みとして追跡しない）。
            retired = copy.deepcopy(old_for_retiring)
            retired["retirement"] = copy.deepcopy(last_result)
            retiring = [retired, *retiring]
        # The single atomic commit write is the commit point (design §5 E).
        tx.transition(
            {"probing"}, "ready",
            updates={
                "active": candidate_rd,
                "candidate": None,
                "previous": None,
                "retiring": retiring,
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "last_result": last_result,
                "last_error": None,
            },
            crash_hook=self.crash_hook,
        )
        receipt = tx.finish_request(acceptance.request_id, "succeeded", last_result)
        self._log("committed", phase="ready", result="succeeded")
        # Announce from the same commit that made this game the running one.
        # Doing it here (not in each corner) makes the category follow every
        # switch path, including a direct CLI switch or a corner whose owner
        # process was restarted mid-corner.
        self._emit_post_commit(target)
        warnings: list[str] = []
        cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
        return _result_from_receipt(receipt, warnings=tuple(warnings), cleanup_pending=cleanup_pending)

    def _candidate_spec(self, acceptance: RequestAcceptance, target: str) -> RuntimeSpec:
        receipt = acceptance.receipt
        generation = int(receipt["generation"])
        names = runtime_names(generation)
        runtime_id = str(receipt["runtime_id"])
        return RuntimeSpec(
            game=target,
            adapter="",
            generation=generation,
            runtime_id=runtime_id,
            lease_id=str(uuid.uuid4()),
            runtime_dir=runtime_directory(self.store.state_dir, runtime_id),
            game_window=names.game_window,
            agent_window=names.agent_window,
            adapter_session=names.adapter_session,
        )

    def _wait_stopped(self, adapter: CoordinatorAdapter, deadline: float) -> bool:
        """Confirm the runtime is gone.  An unknown probe (exception) is never
        treated as stopped, so a hang or probe failure fails the wait."""
        limit = min(deadline, time.monotonic() + self.quiesce_verify_timeout_s)
        while time.monotonic() < limit:
            if self._probe_alive(adapter, deadline) is False:
                return True
            time.sleep(self.poll_interval_s)
        return self._probe_alive(adapter, deadline) is False

    @staticmethod
    def _yield_skip_for_old_active(
        old_active: object,
        target: str | None = None,
        corner_owns_game: Callable[[str, str], bool] | None = None,
    ) -> bool:
        """ADR 0009 段階4: yield 活性かつ旧 active が sorengame なら drain/停止をスキップ。

        既定 OFF（yield ファイル不在）・fail-closed（読めなければ False）。
        broadcast_yield の活性化は corner_rotation の reconcile が行い、
        game_switch はその状態を読むだけで自分では activate しない。

        #7525: スキップは「yield を活性化したコーナーへ切り替える切替」だけに
        限る。状態ファイルが活性なまま別コーナー（手動割り込み・allowlist 外の
        コーナー等）へ切り替わると、drain/stop をすべて飛ばして
        sorengame がバックグラウンド残留し、AGENTS.md の資源解放契約に抵触
        していた。`SOREN_YIELD_MODE_ENABLED` を戻す緊急ロールバックでも
        スキップが効き続けないよう env フラグもここで確認する。

        コーナー id とゲーム名が一致するコーナー（hanjuku-hero 等）では
        ``state["corner"] == target`` がそのまま成立する。text-game のように
        複数サブゲームを持つコーナーでは target が個別ゲーム名になるため、
        ``corner_owns_game``（catalog の所属判定）で照合する。照合せずに drain へ
        倒すと、先に PiP へ縮んだ sorengame の試合終了まで中央が黒画面になる
        （2027-01-01 に chess-tui で約5分）。
        """
        if not isinstance(old_active, dict) or old_active.get("game") != "sorengame":
            return False
        try:
            from .yield_mode import HARD_EXCLUDED_CORNERS, YieldConfig
            if not YieldConfig.from_env().enabled:
                return False
            if isinstance(target, str) and target in HARD_EXCLUDED_CORNERS:
                return False
            from .yield_driver import read_yield_state
            state = read_yield_state()
            if not state:
                return False
            corner = state.get("corner")
            # コーナー id と切替 target（game 名）がずれるコーナー（meriken の
            # target は soren91）もスキップ対象にするため、状態の game キーでも
            # 照合する（旧 control script が game を残さない場合は corner 一致
            # のみに倒れる安全側）。
            game = state.get("game")
            if not isinstance(target, str) or not target:
                return False
            if corner == target or (isinstance(game, str) and game == target):
                return True
            return bool(
                corner_owns_game is not None
                and isinstance(corner, str) and corner
                and corner_owns_game(corner, target) is True
            )
        except Exception:
            return False

    def _runtime_confirmed_dead(self, adapter: CoordinatorAdapter, deadline: float) -> bool:
        """True only when the adapter's liveness probe cleanly reports death.

        ``alive() -> False`` is conclusive: window, pane and process are all
        gone (Issue #3521: presentation stopped while canonical ``active``
        still tracks the runtime).  ``_probe_alive`` already bounds the call
        by ``step_timeouts.probe_s`` -- the same budget the boundary-failure
        probe uses -- and returns a tri-state, so ``is False`` is the only
        conclusive verdict: a raised error or a timeout is inconclusive, not
        proof of death, and callers must keep the normal quiesce path in
        that case (docich#3529).
        """
        return self._probe_alive(adapter, deadline) is False

    def _teardown_runtime(self, adapter: CoordinatorAdapter, deadline: float) -> bool:
        """Stop agent and game, then confirm the runtime is actually gone.

        A cleanup that returns without raising is not enough: the runtime
        must be observed dead before the coordinator drops it from tracking.

        The teardown runs inside an evidence recorder (Issue #1936) so the
        events the caller emits can state *what* was stopped and *how* it was
        proven gone, instead of reporting a bare success or failure.
        """

        evidence = TeardownEvidence()
        try:
            # Bind the recorder to the adapter, not a contextvar: the
            # coordinator runs each step in its own worker thread and a thread
            # does not inherit the caller's contextvar values.
            bind_recorder(adapter, evidence)
            self._call_adapter(
                lambda cancel: adapter.stop_agent(deadline, cancel),
                deadline,
                self.step_timeouts.stop_agent_s,
                "stop_agent",
            )
            self._call_adapter(
                lambda cancel: adapter.cleanup_runtime(deadline, cancel),
                deadline,
                self.step_timeouts.cleanup_s,
                "cleanup",
            )
            stopped = self._wait_stopped(adapter, deadline)
        except Exception as exc:
            stopped = False
            evidence.error_code = _failure_code(exc, ERROR_INTERNAL)
            evidence.add_remark(str(exc))
        # The liveness probe is the proof of teardown, so it is recorded as
        # such: a confirmed-dead teardown reports how it was confirmed, and a
        # failed one reports why it could not be.
        evidence.confirmed = stopped
        if stopped:
            evidence.probe = "adapter.alive=false"
        else:
            evidence.probe = evidence.probe or "消滅を確認できませんでした"
        self.last_teardown_evidence = evidence
        return stopped

    # --- stop ---------------------------------------------------------------

    def _stop_locked(
        self,
        tx: GameSwitchTransaction,
        acceptance: RequestAcceptance,
        deadline: float,
        deadline_at: str,
    ) -> SwitchResult:
        state, _migrated = self.store.canonical.load()
        active = state.get("active")
        warnings: list[str] = []
        cleanup_pending = False
        if active is not None:
            try:
                adapter = self._make_adapter(RuntimeSpec.from_runtime(self.store.state_dir, active), deadline)
            except Exception as exc:
                return self._fail_locked(
                    tx,
                    acceptance,
                    deadline,
                    error_code=ERROR_QUIESCE_FAILED,
                    detail=f"old runtime adapter: {_safe_detail(exc)}",
                    keep_active=True,
                )
            if self._runtime_confirmed_dead(adapter, deadline):
                # Issue #3521: tracked active is already dead; there is no
                # boundary to drain and nothing to lose by reclaiming it here.
                self._log(
                    "active_stale_reclaim",
                    phase="validating",
                    detail="tracked active runtime is already dead; skipping round boundary",
                )
                tx.transition({"validating"}, "quiescing", crash_hook=self.crash_hook)
            elif getattr(adapter, "requires_stop_boundary", False):
                tx.transition({"validating"}, "draining",
                              updates={"deadline_at": deadline_at}, crash_hook=self.crash_hook)
                try:
                    deadline = self._await_round_boundary_locked(
                        tx, adapter, active, acceptance, deadline
                    )
                except RoundBoundaryStateChangedError:
                    receipt = self.store.receipts.load(acceptance.request_id)
                    if receipt is not None and receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
                        return _result_from_receipt(receipt)
                    return self._round_boundary_stale_result(
                        acceptance, None, "stop draining identity changed"
                    )
                except Exception as exc:
                    if tx.lock._file is None:
                        return self._round_boundary_stale_result(
                            acceptance, None, "stop draining writer lock unavailable"
                        )
                    unsupported = isinstance(exc, RoundBoundaryUnsupportedError)
                    error_code = (ERROR_ROUND_BOUNDARY_UNSUPPORTED if unsupported else
                                  ERROR_TIMEOUT if isinstance(exc, (ReadinessTimeoutError, DeadlineExceededError))
                                  else ERROR_QUIESCE_FAILED)
                    return self._round_boundary_failure_locked(
                        tx, acceptance, None, active, adapter,
                        error_code=error_code, detail=_safe_detail(exc),
                        cancel_boundary=(not unsupported or bool(getattr(exc, "request_started", False))),
                    )
                tx.transition({"draining"}, "quiescing", crash_hook=self.crash_hook)
            else:
                tx.transition({"validating"}, "quiescing", crash_hook=self.crash_hook)
            self._log("quiesce_started", phase="quiescing")
            try:
                self._call_adapter(
                    lambda cancel: adapter.stop_agent(deadline, cancel),
                    deadline,
                    self.step_timeouts.stop_agent_s,
                    "stop_agent",
                )
            except Exception as exc:
                return self._fail_locked(
                    tx,
                    acceptance,
                    deadline,
                    error_code=_failure_code(exc, ERROR_QUIESCE_FAILED),
                    detail=_safe_detail(exc),
                    keep_active=True,
                )
            tx.transition({"quiescing"}, "stopping", crash_hook=self.crash_hook)
            try:
                self._call_adapter(
                    lambda cancel: adapter.cleanup_runtime(deadline, cancel),
                    deadline,
                    self.step_timeouts.cleanup_s,
                    "cleanup",
                )
            except Exception as exc:
                return self._fail_locked(
                    tx,
                    acceptance,
                    deadline,
                    error_code=_failure_code(exc, ERROR_QUIESCE_FAILED),
                    detail=_safe_detail(exc),
                    keep_active=True,
                )
            if not self._wait_stopped(adapter, deadline):
                return self._fail_locked(
                    tx,
                    acceptance,
                    deadline,
                    error_code=ERROR_QUIESCE_FAILED,
                    detail="旧runtimeの停止を確認できませんでした",
                    keep_active=True,
                )
            self._log("quiesced", phase="stopping")
        else:
            tx.transition({"validating"}, "quiescing", crash_hook=self.crash_hook)
            tx.transition({"quiescing"}, "stopping", crash_hook=self.crash_hook)
        last_result = {
            "request_id": acceptance.request_id,
            "operation": "stop",
            "status": "succeeded",
            "from_game": active["game"] if active is not None else None,
            "to_game": None,
            "generation": active["generation"] if active is not None else None,
        }
        if active is not None:
            # The runtime this transaction actually quiesced and confirmed
            # stopped (above). Additive evidence only: cleanup completion is
            # proven later by an empty canonical ``retiring``, not claimed here.
            last_result["stopped_runtime"] = {
                key: active[key] for key in RUNTIME_IDENTITY_KEYS
            }
        tx.transition(
            {"stopping"}, "idle",
            updates={
                "active": None,
                "candidate": None,
                "previous": None,
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "last_result": last_result,
                "last_error": None,
            },
            crash_hook=self.crash_hook,
        )
        receipt = tx.finish_request(acceptance.request_id, "succeeded", last_result)
        self._log("committed", phase="idle", result="succeeded")
        cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
        return _result_from_receipt(receipt, warnings=tuple(warnings), cleanup_pending=cleanup_pending)

    # --- rollback / failure -------------------------------------------------

    def _rollback_locked(
        self,
        tx: GameSwitchTransaction,
        acceptance: RequestAcceptance,
        deadline: float,
        *,
        target: str | None = None,
        error_code: str,
        detail: str,
        warnings: list[str] | None = None,
    ) -> SwitchResult:
        warnings = list(warnings or [])
        cleanup_pending = False
        request_id = acceptance.request_id
        receipt = acceptance.receipt
        operation = str(receipt["operation"])
        target = receipt.get("target") if target is None else target
        generation = int(receipt["generation"])

        # Rollback runs on its own budget: the request-wide deadline is often
        # already spent when a step times out, and restoring the previous
        # game must not fail merely because the original request expired.
        deadline = time.monotonic() + self.rollback_timeout_s

        tx.transition(IN_PROGRESS_PHASES, "rolling_back", crash_hook=self.crash_hook)
        self._log("rollback_started", phase="rolling_back", error_code=error_code, detail=detail)
        state, _migrated = self.store.canonical.load()
        candidate = state.get("candidate")
        if candidate is not None:
            try:
                adapter = self._make_adapter(
                    RuntimeSpec.from_runtime(self.store.state_dir, candidate), deadline
                )
                torn_down = self._teardown_runtime(adapter, deadline)
            except Exception as exc:
                torn_down = False
            if not torn_down:
                cleanup_pending = True
                warnings.append("candidateの停止を確認できませんでした")
                # Keep the un-cleanable runtime durably tracked so recovery
                # retries it; otherwise the restore commit would forget it.
                tx.transition(
                    {"rolling_back"}, "rolling_back",
                    updates={
                        "candidate": None,
                        "retiring": [{**candidate, "cleanup_role": "failed_candidate"},
                                     *(state.get("retiring") or [])],
                    },
                    crash_hook=self.crash_hook,
                )
            else:
                state, _migrated = self.store.canonical.load()
                if state.get("candidate") is not None:
                    tx.transition(
                        {"rolling_back"}, "rolling_back",
                        updates={"candidate": None},
                        crash_hook=self.crash_hook,
                    )
            # 案c: hanjuku-hero の rollback 後、restore() 未成功かつ runtime
            # 停止確認済み（torn_down）の場合のみ rolled-back-unconsumed に
            # 遷移し、prepare() で pending 扱いしない。runtime 停止未確認
            # （torn_down=False）は claimed のまま（recovery-required）。
            # 判定は実測値 bool(torn_down) に1元化する。
            candidate_game = candidate.get("game")
            if is_hanjuku(candidate_game):
                # The claim artefact lives in the candidate's own package.
                transition_rollback_claim = module(
                    candidate_game, "hanjuku_resume").transition_rollback_claim
                from types import SimpleNamespace
                _g = SimpleNamespace(state_dir=self.store.state_dir)
                transition_rollback_claim(_g, runtime_stopped=bool(torn_down))

        state, _migrated = self.store.canonical.load()
        previous = state.get("previous") or state.get("active")
        if previous is None:
            # Nothing to restore (plain start with no previous game).
            return self._fail_locked(
                tx,
                acceptance,
                deadline,
                error_code=error_code,
                detail=detail,
                warnings=warnings,
                cleanup_pending=cleanup_pending,
            )
        if state.get("previous") is None:
            # Pre-quiesce failure: the rollback target still lives in active.
            # Track it as previous so a failed restore leaves recovery with a
            # durable reference to retry.
            tx.transition(
                {"rolling_back"}, "rolling_back",
                updates={"active": None, "previous": previous},
                crash_hook=self.crash_hook,
            )

        pending_out: list[bool] = []
        restored = self._restore_previous_locked(
            tx,
            request_id,
            operation,
            target,
            generation,
            previous,
            deadline,
            warnings=warnings,
            finish_receipt=True,
            cleanup_pending_out=pending_out,
            error_code=error_code,
            detail=detail,
        )
        cleanup_pending = cleanup_pending or any(pending_out)
        if restored is None:
            self._log(
                "rollback_failed", phase="rolling_back",
                result="failed", error_code=ERROR_ROLLBACK_FAILED,
                cleanup_pending=cleanup_pending,
            )
            return self._fail_locked(
                tx,
                acceptance,
                deadline,
                error_code=ERROR_ROLLBACK_FAILED,
                detail=f"rollback失敗 (原因: {error_code}: {detail})",
                warnings=warnings,
                cleanup_pending=cleanup_pending,
                keep_previous=True,
            )
        self._log("rollback_ready", phase="ready", result="rolled_back", cleanup_pending=cleanup_pending)
        return _result_from_receipt(
            restored,
            warnings=tuple(warnings),
            cleanup_pending=cleanup_pending,
        )

    def _restore_previous_locked(
        self,
        tx: GameSwitchTransaction,
        request_id: str,
        operation: str,
        target: str | None,
        generation: int,
        previous: Mapping[str, object],
        deadline: float,
        *,
        warnings: list[str],
        finish_receipt: bool = True,
        cleanup_pending_out: list[bool] | None = None,
        error_code: str | None = None,
        detail: str | None = None,
    ) -> Mapping[str, object] | None:
        """Restore the previous runtime.  Returns the terminal receipt when
        the restore commits, or None when the restore failed."""
        # A failed candidate may still be running (notably the external Soren
        # singleton). Tracking it as retiring is NOT proof that it stopped.
        # Both rollback and explicit recovery must finish cleanup before they
        # start/re-lease another game. Recovery retries leftovers first.
        state, _migrated = self.store.canonical.load()
        live_singleton_only = False
        if state.get("candidate") is None and state.get("retiring") and previous.get("adapter") == "soren":
            try:
                proof_adapter = self._make_adapter(RuntimeSpec.from_runtime(self.store.state_dir, previous), deadline)
                proof = getattr(proof_adapter, "can_restore_live_singleton", None)
                live_singleton_only = callable(proof) and self._call_adapter(
                    lambda cancel: proof(deadline, cancel), deadline,
                    self.step_timeouts.probe_s, "restore_singleton_identity",
                ) is True
            except Exception:
                live_singleton_only = False
        if state.get("candidate") is not None or (state.get("retiring") and not live_singleton_only):
            warnings.append("未停止runtimeがあるためpreviousの再起動を拒否しました")
            _record_restore_stage(self.store.state_dir, "unquiesced-runtime")
            if cleanup_pending_out is not None:
                cleanup_pending_out.append(True)
            return None
        # Issue a fresh lease up front and bind the adapter to it, so an
        # agent started by the restore carries the lease that canonical
        # active will publish (no lease mismatch on rollback).
        previous_spec = RuntimeSpec.from_runtime(self.store.state_dir, previous)
        new_lease = str(uuid.uuid4())
        previous_spec = replace(previous_spec, lease_id=new_lease)
        try:
            previous_adapter = self._make_adapter(previous_spec, deadline)
        except Exception as exc:
            warnings.append(f"previous adapter生成失敗: {_safe_detail(exc)}")
            _record_restore_stage(self.store.state_dir, "adapter-unavailable")
            return None
        previous_alive = self._probe_alive(previous_adapter, deadline)
        if live_singleton_only and previous_alive is not True:
            warnings.append("共有singletonの再起動は許可されていません")
            _record_restore_stage(self.store.state_dir, "singleton-restart-refused")
            return None
        if previous_alive is None:
            if previous_adapter.name == "program":
                # The synthetic PAPER dashboard has no game state and is always
                # replaceable. A stranded or ownership-mismatched session must
                # not pin the display black: tear it down best-effort and
                # restore the view as a fresh generation instead of failing
                # closed the way a real game runtime does.
                if self._teardown_runtime(previous_adapter, deadline):
                    warnings.append("program viewの生存確認不能をteardownして復旧")
                else:
                    warnings.append("program viewの生存確認不能 (teardown未確認)")
                previous_alive = False
            else:
                warnings.append("previous runtimeの生存確認ができません (probe失敗)")
                _record_restore_stage(self.store.state_dir, "alive-probe-failed")
                return None
        if previous_alive:
            # The runtime was quiescing: a living process is not necessarily a
            # ready game.  Verify readiness BEFORE re-issuing the agent so a
            # readiness failure cannot leave a fresh-lease agent behind.
            try:
                self._call_adapter(
                    lambda cancel: previous_adapter.stop_agent(deadline, cancel),
                    deadline,
                    self.step_timeouts.stop_agent_s,
                    "stop_agent",
                )
                self._call_adapter(
                    lambda cancel: previous_adapter.readiness(deadline, cancel),
                    deadline,
                    max(deadline - time.monotonic(), 0.0),
                    "readiness",
                )
            except Exception as exc:
                warnings.append(f"previous readiness確認失敗: {_safe_detail(exc)}")
                _record_restore_stage(self.store.state_dir, "readiness-failed")
                return None
            if live_singleton_only:
                try:
                    proven = self._call_adapter(
                        lambda cancel: proof(deadline, cancel), deadline,
                        self.step_timeouts.probe_s, "restore_singleton_recheck",
                    )
                except Exception:
                    proven = False
                if proven is not True:
                    warnings.append("共有singletonの復帰直前照合に失敗しました")
                    _record_restore_stage(self.store.state_dir, "singleton-recheck-failed")
                    return None
            # Persist the new lease in previous BEFORE starting the agent so
            # the new worker can await a canonical identity and the old lease
            # is fenced out immediately (design v2 §5 F / §6).
            restored_pending = dict(previous)
            restored_pending["lease_id"] = new_lease
            tx.transition(
                {"rolling_back", "failed"}, "rolling_back",
                updates={
                    "previous": restored_pending,
                    "operation": operation,
                    "request_id": request_id,
                },
                crash_hook=self.crash_hook,
            )
            if previous_adapter.agent_enabled:
                try:
                    self._call_adapter(
                        lambda cancel: previous_adapter.start_agent(deadline, cancel),
                        deadline,
                        self.step_timeouts.agent_start_s,
                        "start_agent",
                    )
                except Exception as exc:
                    # A restore is only complete when the agent is running
                    # again: an agent-enabled rollback must not publish a
                    # runtime whose agent is gone.
                    warnings.append(f"agent再起動失敗: {_safe_detail(exc)}")
                    _record_restore_stage(self.store.state_dir, "agent-restart-failed")
                    return None
            restored = dict(previous)
            restored["lease_id"] = new_lease
            last_result = {
                "request_id": request_id,
                "operation": operation,
                "status": "rolled_back",
                "from_game": previous["game"],
                "to_game": target,
                "generation": generation,
                "restored_generation": int(previous["generation"]),
                "error_code": error_code,
                "detail": detail,
            }
            tx.transition(
                {"rolling_back", "failed"}, "ready",
                updates={
                    "active": restored,
                    "candidate": None,
                    "previous": None,
                    "operation": None,
                    "request_id": None,
                    "deadline_at": None,
                    "last_result": last_result,
                    "last_error": {"error_code": error_code, "detail": detail},
                },
                crash_hook=self.crash_hook,
            )
            # Rollback restore commits a runtime: announce it like a switch
            # commit so the stream title follows the restored game. Without
            # this the adapter's pre-commit sync was the only writer (removed
            # 2026-11-05 for flap suppression), leaving e.g. sorengame on air
            # while soren91 was active.
            try:
                restored_game = restored.get("game") if isinstance(restored, dict) else None
                if isinstance(restored_game, str) and restored_game:
                    self._emit_post_commit(restored_game)
            except Exception:
                pass
            receipt_done = (
                tx.finish_request(request_id, "rolled_back", last_result) if finish_receipt else last_result
            )
            pending = self._finalize_locked(tx, deadline, warnings=warnings)
            if cleanup_pending_out is not None:
                cleanup_pending_out.append(pending)
            return receipt_done

        # A stopped game need not be restartable: NetHack without its save
        # would create a NEW adventure after death, not restore the old one.
        # Adapters may require positive continuation evidence. Do not allocate
        # a generation or start anything when that evidence is unknown.
        can_restore = getattr(previous_adapter, "can_restore_stopped_runtime", None)
        if callable(can_restore):
            try:
                allowed = self._call_adapter(
                    lambda cancel: can_restore(deadline, cancel),
                    deadline, self.step_timeouts.probe_s, "restore_continuity",
                )
            except Exception as exc:
                warnings.append(f"previousの継続証拠を確認できません: {_safe_detail(exc)}")
                _record_restore_stage(self.store.state_dir, "continuation-unproven")
                return None
            if allowed is not True:
                warnings.append("previousの継続証拠がないため新規ゲームへの置換を拒否しました")
                _record_restore_stage(self.store.state_dir, "continuation-unproven")
                return None

        # Replace mode: the previous game was stopped, so restore it as a
        # fresh generation (design §5 F).
        state, _migrated = self.store.canonical.load()
        restore_generation = int(state["next_generation"])
        runtime_id = new_runtime_id(restore_generation)
        names = runtime_names(restore_generation)
        rollback_spec = RuntimeSpec(
            game=str(previous["game"]),
            adapter=str(previous["adapter"]),
            generation=restore_generation,
            runtime_id=runtime_id,
            lease_id=str(uuid.uuid4()),
            runtime_dir=runtime_directory(self.store.state_dir, runtime_id),
            game_window=names.game_window,
            agent_window=names.agent_window,
            adapter_session=names.adapter_session,
        )
        rollback_rd = runtime_state_dict(rollback_spec, _utc_now())
        # Persist the generation allocation before any side effect.
        tx.transition(
            {"rolling_back", "failed"}, "rolling_back",
            updates={
                "next_generation": restore_generation + 1,
                "candidate": rollback_rd,
                "operation": operation,
                "request_id": request_id,
            },
            crash_hook=self.crash_hook,
        )
        try:
            adapter = self._make_adapter(rollback_spec, deadline)
        except Exception as exc:
            warnings.append(f"rollback adapter生成失敗: {_safe_detail(exc)}")
            _record_restore_stage(self.store.state_dir, "rollback-adapter-failed")
            return None
        start_stage = "rollback-start-failed"
        try:
            start_stage = "rollback-materialize-failed"
            self._call_adapter(
                lambda cancel: adapter.materialize_runtime(deadline, cancel),
                deadline,
                self._materialize_timeout_s(adapter),
                "materialize",
            )
            self._check_deadline(deadline)
            start_stage = "rollback-readiness-failed"
            self._call_adapter(
                lambda cancel: adapter.readiness(deadline, cancel),
                deadline,
                max(deadline - time.monotonic(), 0.0),
                "readiness",
            )
            if adapter.agent_enabled:
                start_stage = "rollback-agent-start-failed"
                self._call_adapter(
                    lambda cancel: adapter.start_agent(deadline, cancel),
                    deadline,
                    self.step_timeouts.agent_start_s,
                    "start_agent",
                )
        except Exception as exc:
            try:
                torn_down = self._teardown_runtime(adapter, deadline)
            except Exception:
                torn_down = False
            state, _migrated = self.store.canonical.load()
            if state.get("candidate") is not None:
                if torn_down:
                    tx.transition(
                        {"rolling_back"}, "rolling_back",
                        updates={"candidate": None},
                        crash_hook=self.crash_hook,
                    )
                else:
                    # Keep the rollback candidate tracked: it could not be
                    # confirmed stopped, so it must not vanish from canonical.
                    tx.transition(
                        {"rolling_back"}, "rolling_back",
                        updates={
                            "candidate": None,
                            "retiring": [{**state["candidate"], "cleanup_role": "failed_candidate"},
                                         *(state.get("retiring") or [])],
                        },
                        crash_hook=self.crash_hook,
                    )
            warnings.append(f"rollback起動失敗: {_safe_detail(exc)}")
            _record_restore_stage(self.store.state_dir, start_stage)
            return None
        last_result = {
            "request_id": request_id,
            "operation": operation,
            "status": "rolled_back",
            "from_game": previous["game"],
            "to_game": target,
            "generation": generation,
            "restored_generation": restore_generation,
            "error_code": error_code,
            "detail": detail,
        }
        tx.transition(
            {"rolling_back", "failed"}, "ready",
            updates={
                "active": rollback_rd,
                "candidate": None,
                "previous": None,
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "last_result": last_result,
                "last_error": {"error_code": error_code, "detail": detail},
            },
            crash_hook=self.crash_hook,
        )
        # Same as alive restore above: the rollback commits a runtime, so
        # announce it through the post-commit hook (flap fix 2026-11-05).
        try:
            rollback_game = rollback_rd.get("game") if isinstance(rollback_rd, dict) else None
            if isinstance(rollback_game, str) and rollback_game:
                self._emit_post_commit(rollback_game)
        except Exception:
            pass
        receipt_done = (
            tx.finish_request(request_id, "rolled_back", last_result) if finish_receipt else last_result
        )
        pending = self._finalize_locked(tx, deadline, warnings=warnings)
        if cleanup_pending_out is not None:
            cleanup_pending_out.append(pending)
        return receipt_done

    def _fail_locked(
        self,
        tx: GameSwitchTransaction,
        acceptance: RequestAcceptance,
        deadline: float,
        *,
        error_code: str,
        detail: str,
        warnings: list[str] | None = None,
        cleanup_pending: bool = False,
        keep_previous: bool = False,
        keep_active: bool = False,
    ) -> SwitchResult:
        warnings = list(warnings or [])
        state, _migrated = self.store.canonical.load()
        # Rollback clears ``active`` before restoring ``previous``.  A failed
        # restore must still name the game the request switched away from:
        # ``previous`` is that quiesced source runtime, and losing the identity
        # here writes ``from_game=None`` into the terminal receipt, which the
        # rotation evidence and owner recovery both reject as unproven.
        source = state.get("active") or state.get("previous")
        last_result = {
            "request_id": acceptance.request_id,
            "operation": str(acceptance.receipt["operation"]),
            "status": "failed",
            "from_game": source.get("game") if isinstance(source, dict) else None,
            "to_game": acceptance.receipt.get("target"),
            "generation": acceptance.generation,
            "error_code": error_code,
            "detail": detail,
            "cleanup_pending": True if cleanup_pending else None,
        }
        updates = {
            "active": state.get("active") if keep_active else None,
            "candidate": state.get("candidate"),
            "previous": state.get("previous") if keep_previous else None,
            "operation": None,
            "request_id": None,
            "deadline_at": None,
            "last_result": last_result,
            "last_error": {"error_code": error_code, "detail": detail},
        }
        tx.transition(
            IN_PROGRESS_PHASES | {"rolling_back"}, "failed",
            updates=updates,
            crash_hook=self.crash_hook,
        )
        receipt = tx.finish_request(acceptance.request_id, "failed", last_result)
        self._log(
            "failed", phase="failed", result="failed",
            error_code=error_code, detail=detail, cleanup_pending=cleanup_pending,
        )
        cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings) or cleanup_pending
        return _result_from_receipt(
            receipt,
            warnings=tuple(warnings),
            cleanup_pending=cleanup_pending,
        )

    def _finalize_locked(self, tx: GameSwitchTransaction, deadline: float, warnings: list[str]) -> bool:
        """Post-terminal housekeeping: mirror the active game and clean
        retiring runtimes.  Failures are warnings, never rollback reasons."""
        state, _migrated = self.store.canonical.load()
        active = state.get("active")
        try:
            self._write_mirror(active["game"] if active else None)
        except Exception as exc:
            warnings.append(f"current_game mirror更新失敗: {_safe_detail(exc)}")
        else:
            self._log("mirror_updated", phase=str(state.get("phase")))
        cleanup_pending = False
        retiring = list(state.get("retiring") or [])
        remaining: list[Mapping[str, object]] = []
        cleaned: list[Mapping[str, object]] = []
        for runtime in retiring:
            self._log(
                "cleanup_started", phase=str(state.get("phase")),
                generation=runtime.get("generation"),
                runtime_id=runtime.get("runtime_id"),
                detail=_retiring_targets_detail(runtime),
            )
            evidence: TeardownEvidence | None = None
            try:
                if "retirement" in runtime:
                    proof = runtime["retirement"]
                    if not isinstance(proof, dict):
                        raise StateCorruptError("retirement commitが不正です")
                    original = self.store.receipts.load(proof.get("request_id"))
                    result = committed_retirement_result(runtime, original, require_terminal=False)
                    if original["status"] == "accepted":
                        tx.finish_request(original["request_id"], "succeeded", result)
                adapter = self._make_adapter(
                    RuntimeSpec.from_runtime(self.store.state_dir, runtime), deadline
                )
                torn_down = self._teardown_runtime(adapter, deadline)
                evidence = self.last_teardown_evidence
            except Exception as exc:
                torn_down = False
                evidence = _evidence_from_exception(exc)
            if not torn_down and self._retiring_targets_absent(runtime):
                # A dead candidate leaves no tearable state; keep it in
                # retiring forever would wedge every later operation.
                torn_down = True
                self._log(
                    "cleanup_dead_runtime", phase=str(state.get("phase")),
                    generation=runtime.get("generation"),
                    runtime_id=runtime.get("runtime_id"),
                    detail=_teardown_detail(evidence, runtime),
                )
            if not torn_down:
                cleanup_pending = True
                remaining.append(runtime)
                warnings.append("retiring runtimeの停止を確認できませんでした")
                self._log(
                    "cleanup_failed", phase=str(state.get("phase")),
                    generation=runtime.get("generation"),
                    runtime_id=runtime.get("runtime_id"),
                    result="failed", cleanup_pending=True,
                    detail=_teardown_detail(evidence, runtime),
                )
            else:
                cleaned.append(runtime)
                self._log(
                    "cleaned", phase=str(state.get("phase")),
                    generation=runtime.get("generation"),
                    runtime_id=runtime.get("runtime_id"),
                    result="cleaned",
                    detail=_teardown_detail(evidence, runtime),
                )
                self._write_retire_marker(runtime, warnings, str(state.get("phase")))
        if len(remaining) != len(retiring):
            tx.transition(
                {state["phase"]}, str(state["phase"]),
                updates={"retiring": remaining},
                crash_hook=self.crash_hook,
            )
        if remaining:
            self._log(
                "cleanup_pending", phase=str(state.get("phase")),
                cleanup_pending=True,
                detail="未回収のretiring runtime=" + ",".join(
                    _retiring_label(runtime) for runtime in remaining
                ),
            )
        # Only runtimes whose teardown completed (removed from ``retiring``)
        # may be finalized: a runtime still in ``remaining`` may still have a
        # live bot whose hook would race this writer, and DNFing it would
        # discard an attempt that is still running.
        finalize_speedrun_attempts(self.store.state_dir, cleaned, warnings)
        self._prune_hanjuku_logs(warnings)
        self._prune_browser_profiles(warnings)
        return cleanup_pending

    def _retiring_targets_absent(self, runtime: Mapping[str, object]) -> bool:
        """True only when every recorded tmux target is provably gone.

        Strict probes keep tmux-unreachable from counting as absence, so a
        runtime we cannot verify stays pending instead of being dismissed.
        """
        targets = [
            ("window", runtime.get("game_window")),
            ("window", runtime.get("agent_window")),
            ("session", runtime.get("adapter_session")),
        ]
        recorded = [(kind, str(value)) for kind, value in targets if value]
        if not recorded:
            return False
        try:
            tmux = self._probe_tmux()
            for kind, value in recorded:
                exists = (tmux.window_target_exists(value, strict=True)
                          if kind == "window" else
                          tmux.session_target_exists(value, strict=True))
                if exists:
                    return False
        except Exception:
            return False
        return True

    @staticmethod
    def _probe_tmux():
        """Tmux wrapper for dead-runtime probes (test seam)."""
        from .tmux import Tmux
        return Tmux()

    def _write_retire_marker(self, runtime: Mapping[str, object], warnings: list[str], phase: str) -> None:
        """Common retire marker for every completed generation (docich#3122).

        Written only after teardown is confirmed, so the marker proves the
        generation was properly retired rather than abandoned. Housekeeping
        only: a marker failure is a warning, never a rollback reason.
        """
        runtime_id = runtime.get("runtime_id")
        try:
            if not isinstance(runtime_id, str):
                raise RetireMarkerError("invalid_runtime_id")
            write_retire_marker(self.store.state_dir, runtime_id)
        except Exception as exc:
            warnings.append(f"retire marker書き込み失敗: {_safe_detail(exc)}")
            return
        self._log(
            "retire_marker_written", phase=phase,
            generation=runtime.get("generation"),
            runtime_id=runtime_id,
        )

    def _prune_hanjuku_logs(self, warnings: list[str]) -> None:
        """Bounded retention for completed hanjuku decision/event logs (#3132).

        Original corner only: ``hanjuku_log_retention.GAME`` names exactly
        ``hanjuku-hero``.  Speedrun logs are intentionally not pruned for now
        (until the R2 archival path handles them); passing the canonical state
        here would have the original retention delete nothing for speedrun.

        Failures are warnings, never rollback reasons.
        """
        canonical = self.store.canonical
        try:
            result = prune_completed(canonical.state_dir, lambda: canonical.load()[0])
        except Exception as exc:
            warnings.append(f"hanjuku log retention失敗: {_safe_detail(exc)}")
            return
        if result.generations:
            self._log(
                "hanjuku_logs_pruned", result="pruned",
                detail=(f"generations={len(result.generations)} files={result.files_removed}"
                        f" bytes={result.bytes_removed} skipped={result.skipped}"),
            )
        elif result.skipped:
            self._log("hanjuku_logs_pruned", result="skipped", detail=f"skipped={result.skipped}")

    def _prune_browser_profiles(self, warnings: list[str]) -> None:
        """Bounded retention for retired runtime browser profiles (#6092).

        Deletes only ``browser-profile`` / ``*-browser-profile`` cache dirs
        from generations with the common retire marker, outside the newest
        three generations.  Evidence and live generations are untouched;
        failures are warnings, never rollback reasons.
        """
        canonical = self.store.canonical
        try:
            result = prune_browser_profiles(canonical.state_dir, lambda: canonical.load()[0])
        except Exception as exc:
            warnings.append(f"browser profile retention失敗: {_safe_detail(exc)}")
            return
        if result.generations:
            self._log(
                "browser_profiles_pruned", result="pruned",
                detail=(f"generations={len(result.generations)} profiles={result.profiles_removed}"
                        f" bytes={result.bytes_removed} skipped={result.skipped}"),
            )
        elif result.skipped:
            self._log("browser_profiles_pruned", result="skipped", detail=f"skipped={result.skipped}")

    def _retry_retiring_locked(
        self, tx: GameSwitchTransaction, deadline: float, warnings: list[str]
    ) -> bool:
        """Actively retry unprocessed retiring runtimes on recover().

        The ready branch calls _finalize_locked first, which already covers
        retiring cleanup there.  This helper is for branches that do not go
        through finalize — notably idle-with-retiring, where no other path
        would ever retry the cleanup.  Returns True when anything is still
        pending.
        """
        state, _migrated = self.store.canonical.load()
        if not state.get("retiring"):
            return False
        cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
        state, _migrated = self.store.canonical.load()
        if state.get("retiring"):
            self._log(
                "cleanup_pending", phase=str(state.get("phase")),
                cleanup_pending=True,
            )
        return cleanup_pending or bool(state.get("retiring"))

    def _write_mirror(self, game: str | None) -> None:
        if self.mirror_writer is not None:
            self.mirror_writer(self.mirror_path, game)
            return
        if game is None:
            try:
                self.mirror_path.unlink()
            except FileNotFoundError:
                pass
        else:
            atomic_write_text(self.mirror_path, f"{game}\n")

    def repair_mirror(self, tx: GameSwitchTransaction, warnings: list[str]) -> None:
        """Repair the compat mirror from canonical active (design v2 §1).

        The canonical JSON is the single source of truth; the mirror is
        best-effort.  A mirror write failure is recorded as a warning only
        and never rolls anything back.
        """
        state, _migrated = self.store.canonical.load()
        active = state.get("active")
        try:
            self._write_mirror(active["game"] if active else None)
        except Exception as exc:
            warnings.append(f"current_game mirror更新失敗: {_safe_detail(exc)}")
        else:
            self._log("mirror_repaired", phase=str(state.get("phase")))

    # --- recovery -----------------------------------------------------------

    def _recover_draining_locked(
        self,
        tx: GameSwitchTransaction,
        state: Mapping[str, object],
        deadline: float,
    ) -> SwitchResult:
        """Recover a crashed boundary driver without stopping the game.

        While the durable deadline is still live, recovery is read-only: the
        current game must keep accepting input and the original driver may
        still be waiting.  Once it has expired, explicitly cancel the drain
        and finish its receipt while retaining the same active runtime.  A
        stale adapter returning later will fail its identity check and cannot
        proceed to ``stop_agent``.
        """

        request_id = state.get("request_id")
        active = state.get("active")
        if not isinstance(request_id, str) or not isinstance(active, dict):
            raise StateCorruptError("draining stateにrequest_idまたはactiveがありません")
        receipt = self.store.receipts.load(request_id)
        if receipt is None:
            raise StateCorruptError("draining requestに対応するreceiptがありません")
        if not _wall_deadline_expired(state.get("deadline_at")):
            return SwitchResult(
                request_id=request_id,
                operation=str(state.get("operation") or receipt.get("operation") or "switch"),
                status="busy",
                target=receipt.get("target"),
                from_game=active.get("game"),
                to_game=receipt.get("target"),
                generation=receipt.get("generation"),
                error_code=ERROR_BUSY,
                detail="試合終了境界の待機中です。deadline後に明示recoverしてください",
                warnings=(),
                cleanup_pending=False,
                receipt=copy.deepcopy(dict(receipt)),
            )

        # Expiry alone is not enough to clear canonical state: an external
        # broker or a stale controller may still deliver a delayed boundary
        # acknowledgement.  Require the runtime-bound adapter to cancel the
        # exact request before making the old game stable again.
        try:
            adapter = self._make_adapter(
                RuntimeSpec.from_runtime(self.store.state_dir, active), deadline
            )
            cancel_ok, cancel_detail = self._cancel_round_boundary_locked(
                tx, adapter, request_id
            )
            if not cancel_ok:
                raise RoundBoundaryError(
                    cancel_detail or "adapterが期限切れdrainingのcancelをacknowledgeしませんでした"
                )
        except Exception as exc:
            return SwitchResult(
                request_id=request_id,
                operation=str(state.get("operation") or receipt.get("operation") or "switch"),
                status="failed",
                target=receipt.get("target"),
                from_game=active.get("game"),
                to_game=receipt.get("target"),
                generation=receipt.get("generation"),
                error_code=ERROR_RECOVERY_REQUIRED,
                detail=f"期限切れdrainingを安全に解除できません: {_safe_detail(exc)}",
                warnings=(),
                cleanup_pending=False,
                receipt=copy.deepcopy(dict(receipt)),
            )

        # The cancel was acknowledged.  When the adapter can additionally
        # prove that no runtime-owned process survives anywhere (docich#4693),
        # re-publishing that corpse as ``active`` would leave a dead game
        # tracked as live forever -- nothing re-queues the drain and rotation
        # never resumes.  Route the acknowledged drain through the same
        # retire path a boundary failure uses for a dead runtime: a probe
        # that is missing, inconclusive or sees a survivor keeps the
        # conservative retained-active path below.
        current_state, _migrated = self.store.canonical.load()
        if (
            self._probe_processes_gone(adapter, deadline) is True
            and current_state.get("phase") == "draining"
        ):
            return self._retire_dead_active_locked(
                tx,
                request_id,
                str(receipt.get("operation") or state.get("operation") or "switch"),
                receipt.get("generation"),
                receipt.get("target"),
                active,
                adapter,
                current_state,
                error_code=ERROR_TIMEOUT,
                detail="試合終了境界のdeadlineが経過し、runtimeの全process消滅を確認したため回収しました",
                boundary_cancelled=True,
            )

        last_result = {
            "request_id": request_id,
            "operation": str(receipt.get("operation") or state.get("operation") or "switch"),
            "status": "failed",
            "from_game": active.get("game"),
            "to_game": receipt.get("target"),
            "generation": receipt.get("generation"),
            "error_code": ERROR_TIMEOUT,
            "detail": "試合終了境界のdeadlineが経過したため待機を取り消しました",
            "failure_phase": "round_boundary",
            "retained_active": copy.deepcopy(active),
            "boundary_cancelled": True,
        }
        # Another recovery (e.g. the stale driver itself, or a concurrent
        # request) may have already transitioned canonical state out of
        # ``draining`` while this one released the writer lock during the
        # adapter cancel above.  In that case the transition is already done;
        # do not raise ``InvalidTransitionError`` (ready -> ready).  Finish
        # the receipt idempotently and report the same timeout result.
        if current_state.get("phase") == "draining":
            tx.transition(
                {"draining"},
                "ready",
                updates={
                    "active": copy.deepcopy(active),
                    "candidate": None,
                    "previous": None,
                    "operation": None,
                    "request_id": None,
                    "deadline_at": None,
                    "last_result": last_result,
                    "last_error": {
                        "error_code": ERROR_TIMEOUT,
                        "detail": last_result["detail"],
                    },
                },
                crash_hook=self.crash_hook,
            )
        saved = tx.finish_request(request_id, "failed", last_result)
        self._log(
            "drain_recovered_timeout",
            phase="ready",
            result="failed",
            error_code=ERROR_TIMEOUT,
            detail=last_result["detail"],
        )
        return _result_from_receipt(saved)

    def _recover_locked(
        self,
        tx: GameSwitchTransaction,
        *,
        deadline: float,
        abandon_program_view: bool = False,
        adopt_failed_candidate: bool = False,
    ) -> SwitchResult:
        from .adapters.base import AdapterError

        state = self.store.canonical.initialize()
        phase = state["phase"]
        warnings: list[str] = []
        request_id = state.get("request_id")
        self._log_update(
            request_id=str(request_id or _log_ctx_get().get("request_id") or ""),
            operation=str(state.get("operation") or _log_ctx_get().get("operation") or "recover"),
        )
        self._log("recovery_started", phase=str(phase))
        if phase == "draining":
            return self._recover_draining_locked(tx, state, deadline)
        if phase == "idle":
            self.repair_mirror(tx, warnings)
            self._reconcile_dangling_receipt_locked(tx)
            # idle + retiring: nothing else retries these cleanups, so do it
            # here and report whether anything is still pending.
            state, _migrated = self.store.canonical.load()
            cleanup_pending = False
            if state.get("retiring"):
                cleanup_pending = self._retry_retiring_locked(tx, deadline, warnings)
            return SwitchResult(
                request_id="",
                operation="recover",
                status="succeeded",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=None,
                detail="recovery は不要でした",
                warnings=tuple(warnings),
                cleanup_pending=cleanup_pending,
                receipt=None,
            )
        if phase == "recovery_required":
            return SwitchResult(
                request_id="",
                operation="recover",
                status="failed",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=ERROR_RECOVERY_REQUIRED,
                detail="canonical stateが壊れているため自動復旧できません",
                warnings=(),
                cleanup_pending=False,
                receipt=None,
            )
        if phase == "failed" and adopt_failed_candidate:
            return self._recover_adopt_failed_candidate_locked(tx, deadline, warnings)
        if phase == "failed":
            state, _migrated = self.store.canonical.load()
            cleanup_pending = self._cleanup_leftovers_locked(tx, state, deadline, warnings)
            state, _migrated = self.store.canonical.load()
            previous = state.get("previous")
            active = state.get("active")
            abandon = (
                abandon_program_view
                and isinstance(previous, Mapping)
                and previous.get("adapter") == "program"
                and active is None
            )
            released_terminal = None
            release_detail = None
            if (isinstance(previous, Mapping) and active is None and not cleanup_pending
                    and state.get("candidate") is None and not state.get("retiring")
                    and previous.get("adapter") == "retroarch"
                    and is_hanjuku(previous.get("game"))):
                try:
                    adapter = self._make_adapter(
                        RuntimeSpec.from_runtime(self.store.state_dir, previous), deadline)
                    verify = getattr(adapter, "can_release_terminal_previous", None)
                    releasable = bool(callable(verify) and self._call_adapter(
                            lambda cancel: verify(deadline, cancel), deadline,
                            self.step_timeouts.probe_s, "terminal_previous"))
                    release_reason = "terminal"
                    dead_verify = getattr(adapter, "can_release_dead_previous", None)
                    if not releasable and callable(dead_verify):
                        # The terminal boundary can never arrive when the
                        # runtime died first (tmux session loss).  Refusing
                        # forever is not fail-closed: it strands canonical in
                        # `failed` and stops the whole rotation.  Only an
                        # adapter that proves the runtime is gone may release
                        # it this way, and the proof is recorded.
                        releasable = bool(self._call_adapter(
                            lambda cancel: dead_verify(deadline, cancel), deadline,
                            self.step_timeouts.probe_s, "dead_previous"))
                        release_reason = "dead-runtime-no-boundary"
                    if releasable:
                        if not self._teardown_runtime(adapter, deadline):
                            raise AdapterError("terminal previous cleanup is unconfirmed")
                        released_terminal = {key: previous[key] for key in
                                             ("game", "runtime_id", "generation", "lease_id")}
                        release_detail = release_reason
                        abandon = True
                except Exception as exc:
                    return self._recover_fail_locked(
                        tx, state, warnings, _safe_detail(exc), ERROR_QUIESCE_FAILED)
            if (isinstance(previous, Mapping) and active is None and not abandon
                    and not cleanup_pending and state.get("candidate") is None
                    and not state.get("retiring")):
                # docich#6112: some adapters can never restore a stopped
                # runtime (NetHack refuses on purpose: the launcher would
                # create a NEW adventure instead of resuming). Recording such
                # a runtime as `previous` and failing the rollback therefore
                # strands canonical in `failed` forever: `recover` retries a
                # restore that is impossible by design, while `switch`,
                # `start` and `stop` all refuse a failed phase. Abandon the
                # previous only when the adapter says restore is impossible
                # AND every process of that runtime is provably gone.
                unrestorable = False
                death_proof = None
                try:
                    previous_adapter = self._make_adapter(
                        RuntimeSpec.from_runtime(self.store.state_dir, previous), deadline)
                except Exception:
                    previous_adapter = None
                if previous_adapter is not None:
                    refuse = getattr(previous_adapter, "can_restore_stopped_runtime", None)
                    if callable(refuse):
                        try:
                            unrestorable = self._call_adapter(
                                lambda cancel: refuse(deadline, cancel), deadline,
                                self.step_timeouts.probe_s, "restore_refused") is False
                        except Exception:
                            unrestorable = False
                    gone = getattr(previous_adapter, "runtime_processes_gone", None)
                    if unrestorable and callable(gone):
                        try:
                            death_proof = self._call_adapter(
                                lambda cancel: gone(deadline, cancel), deadline,
                                self.step_timeouts.probe_s, "previous_processes_gone")
                        except Exception:
                            death_proof = None
                if unrestorable and death_proof is True:
                    # docich#6125: abandoning `previous` without teardown
                    # leaves the runtime's tmux session/windows and resolver
                    # markers behind.  Confirm stop_agent + cleanup_runtime +
                    # liveness just like the hanjuku terminal path; an
                    # unconfirmed teardown keeps the failed phase and the
                    # previous seat instead of dropping it silently.
                    try:
                        if not self._teardown_runtime(previous_adapter, deadline):
                            raise AdapterError(
                                "unrestorable previousのteardownを確認できません")
                    except Exception as exc:
                        return self._recover_fail_locked(
                            tx, state, warnings, _safe_detail(exc),
                            ERROR_QUIESCE_FAILED)
                    abandon = True
                    released_terminal = {key: previous[key] for key in
                                         ("game", "runtime_id", "generation", "lease_id")}
                    release_detail = "restore-refused-runtime-gone"
            if previous is not None and not abandon:
                return self._recover_from_previous_locked(
                    tx, previous, deadline, warnings, cleanup_pending
                )
            if active is not None:
                return self._recover_stop_locked(tx, active, deadline, warnings, cleanup_pending)
            last_result = {
                "request_id": "",
                "operation": "recover",
                "status": "succeeded",
                "from_game": None,
                "to_game": None,
                "generation": None,
                "error_code": None,
                "detail": "failed状態から復旧しました",
            }
            if released_terminal is not None:
                prior = state.get("last_result") or {}
                last_result.update(released_terminal=released_terminal,
                                   released_reason=release_detail,
                                   restore_request_id=prior.get("request_id"))
            tx.transition(
                {"failed"}, "idle",
                updates={
                    "candidate": None,
                    "previous": None,
                    "operation": None,
                    "request_id": None,
                    "deadline_at": None,
                    "last_result": last_result,
                    "last_error": None,
                },
                crash_hook=self.crash_hook,
            )
            self.repair_mirror(tx, warnings)
            self._reconcile_dangling_receipt_locked(tx)
            return SwitchResult(
                request_id="",
                operation="recover",
                status="succeeded",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=None,
                detail="failed状態から復旧しました",
                warnings=tuple(warnings),
                cleanup_pending=cleanup_pending,
                receipt=None,
            )
        if phase == "ready":
            state, _migrated = self.store.canonical.load()
            active = state.get("active")
            if active is not None:
                try:
                    adapter = self._make_adapter(
                        RuntimeSpec.from_runtime(self.store.state_dir, active), deadline
                    )
                except Exception as exc:
                    adapter = None
                    warnings.append(f"active probe失敗 (adapter生成): {_safe_detail(exc)}")
                if adapter is not None:
                    try:
                        alive = self._probe_alive(adapter, deadline)
                    except Exception:
                        alive = None
                else:
                    alive = None
                if alive is False:
                    # The game process is gone, but the agent may still be
                    # alive.  Keep the runtime identity tracked and tear it
                    # down (stop_agent -> cleanup -> confirmed dead) before
                    # forgetting it; an unconfirmed teardown stays in
                    # retiring so recovery can retry.
                    try:
                        torn_down = self._teardown_runtime(adapter, deadline)
                    except Exception:
                        torn_down = False
                    cleanup_pending = not torn_down or bool(state.get("retiring"))
                    last_result = {
                        "request_id": "",
                        "operation": "recover",
                        "status": "failed",
                        "from_game": active["game"],
                        "to_game": None,
                        "generation": active["generation"],
                        "error_code": ERROR_START_FAILED,
                        "detail": "active runtimeが失われています",
                        "cleanup_pending": True if cleanup_pending else None,
                    }
                    updates = {
                        "active": None,
                        "candidate": state.get("candidate"),
                        "previous": state.get("previous"),
                        "last_result": last_result,
                        "last_error": {
                            "error_code": ERROR_START_FAILED,
                            "detail": "active runtimeが失われています",
                        },
                    }
                    if not torn_down:
                        updates["retiring"] = [active, *(state.get("retiring") or [])]
                    tx.transition(
                        {"ready"}, "failed",
                        updates=updates,
                        crash_hook=self.crash_hook,
                    )
                    try:
                        self._write_mirror(None)
                    except Exception as exc:
                        warnings.append(f"mirror修復失敗: {_safe_detail(exc)}")
                    return SwitchResult(
                        request_id="",
                        operation="recover",
                        status="failed",
                        target=None,
                        from_game=active["game"],
                        to_game=None,
                        generation=active["generation"],
                        error_code=ERROR_START_FAILED,
                        detail="active runtimeが失われています",
                        warnings=tuple(warnings),
                        cleanup_pending=cleanup_pending,
                        receipt=None,
                    )
                if alive is None:
                    # Probe failed: we do NOT know whether the runtime is
                    # alive.  Keep canonical untouched (active retained) and
                    # fail closed instead of clearing it.  Mirror repair is
                    # independent of liveness: canonical is readable and the
                    # active identity is fixed, so converge the mirror.
                    self.repair_mirror(tx, warnings)
                    return SwitchResult(
                        request_id="",
                        operation="recover",
                        status="failed",
                        target=None,
                        from_game=active["game"],
                        to_game=None,
                        generation=active["generation"],
                        error_code=ERROR_PROBE_FAILED,
                        detail="active runtimeの生存確認ができません (probe失敗)",
                        warnings=tuple(warnings),
                        cleanup_pending=False,
                        receipt=None,
                    )
            cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
            # NOTE: no second _retry_retiring_locked() here on purpose.
            # _finalize_locked already retried every retiring runtime in this
            # pass; retrying again would attempt the same cleanups twice
            # within one recover.  Branches that never reach finalize (idle
            # with retiring) use _retry_retiring_locked() instead.
            self._reconcile_dangling_receipt_locked(tx)
            return SwitchResult(
                request_id="",
                operation="recover",
                status="succeeded",
                target=None,
                from_game=None,
                to_game=None,
                generation=None,
                error_code=None,
                detail="ready状態を確認しました",
                warnings=tuple(warnings),
                cleanup_pending=cleanup_pending,
                receipt=None,
            )
        if state["operation"] == "stop":
            state, _migrated = self.store.canonical.load()
            active = state.get("active")
            if active is not None:
                try:
                    adapter = self._make_adapter(
                        RuntimeSpec.from_runtime(self.store.state_dir, active), deadline
                    )
                except Exception as exc:
                    return self._recover_fail_locked(
                        tx, state, warnings, "adapter生成に失敗しました", _safe_detail(exc)
                    )
                try:
                    self._call_adapter(
                        lambda cancel: adapter.stop_agent(deadline, cancel),
                        deadline,
                        self.step_timeouts.stop_agent_s,
                        "stop_agent",
                    )
                    self._call_adapter(
                        lambda cancel: adapter.cleanup_runtime(deadline, cancel),
                        deadline,
                        self.step_timeouts.cleanup_s,
                        "cleanup",
                    )
                except Exception as exc:
                    return self._recover_fail_locked(
                        tx, state, warnings, "stop再開に失敗しました", _safe_detail(exc)
                    )
                if not self._wait_stopped(adapter, deadline):
                    return self._recover_fail_locked(
                        tx,
                        state,
                        warnings,
                        "旧runtimeの停止を確認できません (runtimeを保持してfailedに留めます)",
                        ERROR_QUIESCE_FAILED,
                    )
            last_result = {
                "request_id": str(state.get("request_id") or ""),
                "operation": "stop",
                "status": "succeeded",
                "from_game": active["game"] if active is not None else None,
                "to_game": None,
                "generation": active["generation"] if active is not None else None,
            }
            tx.transition(
                IN_PROGRESS_PHASES, "idle",
                updates={
                    "active": None,
                    "candidate": None,
                    "previous": None,
                    "operation": None,
                    "request_id": None,
                    "deadline_at": None,
                    "last_result": last_result,
                    "last_error": None,
                },
                crash_hook=self.crash_hook,
            )
            request_id = state.get("request_id")
            if request_id is not None:
                self._finish_recovering_receipt(tx, str(request_id), "succeeded", last_result)
            self.repair_mirror(tx, warnings)
            return SwitchResult(
                request_id=str(request_id or ""),
                operation="recover",
                status="succeeded",
                target=None,
                from_game=last_result["from_game"],
                to_game=None,
                generation=last_result["generation"],
                error_code=None,
                detail="停止を完了しました",
                warnings=tuple(warnings),
                cleanup_pending=False,
                receipt=None,
            )
        # start/switch/restart/rotate crashed mid-transition: cleanup the
        # candidate and restore the previous game.
        request_id = state.get("request_id")
        receipt = self.store.receipts.load(str(request_id)) if request_id else None
        if receipt is None:
            raise StateCorruptError("進行中canonicalに対応するrequest receiptがありません")
        pseudo = RequestAcceptance(
            request_id=str(request_id),
            generation=int(receipt["generation"]),
            status="in_progress",
            existing=True,
            receipt=receipt,
        )
        return self._rollback_locked(
            tx,
            pseudo,
            deadline,
            error_code="recovery",
            detail="crash後にrecoveryで復旧しました",
        )

    def _recover_adopt_failed_candidate_locked(
        self,
        tx: GameSwitchTransaction,
        deadline: float,
        warnings: list[str],
    ) -> SwitchResult:
        """Publish a failed-but-running candidate as active instead of killing it.

        A rollback that could not stop the candidate leaves ``failed`` with
        ``previous`` held and the candidate in ``retiring``. When that
        candidate is in fact the live, wanted game, the ordinary recovery
        would stop it and restart ``previous``. This operator-selected path
        instead lets the adapter prove (canonical, immutable failed receipt,
        broker, processes) that it is the same running candidate, and only
        then commits it. Anything unproven leaves canonical untouched.
        """

        def refused(detail: str) -> SwitchResult:
            self._log("recovery_adopt_refused", phase="failed", detail=detail)
            return SwitchResult(
                request_id="", operation="recover", status="failed", target=None,
                from_game=None, to_game=None, generation=None,
                error_code=ERROR_RECOVERY_REQUIRED, detail=detail,
                warnings=tuple(warnings), cleanup_pending=True, receipt=None,
            )

        state, _migrated = self.store.canonical.load()
        previous = state.get("previous")
        retiring = state.get("retiring") or []
        if (state.get("phase") != "failed" or not isinstance(previous, Mapping)
                or state.get("active") is not None or state.get("candidate") is not None
                or len(retiring) != 1
                or retiring[0].get("cleanup_role") != "failed_candidate"):
            return refused("採用できるfailed candidateの形ではありません")
        failed = dict(retiring[0])
        try:
            adapter = self._make_adapter(RuntimeSpec.from_runtime(self.store.state_dir, failed), deadline)
        except Exception as exc:
            return refused(f"failed candidate adapter生成失敗: {_safe_detail(exc)}")
        adopt = getattr(adapter, "adopt_failed_candidate", None)
        if not callable(adopt):
            return refused("このadapterはfailed candidateの採用に対応していません")
        try:
            adopted_ok = self._call_adapter(
                lambda cancel: adopt(deadline, cancel), deadline,
                max(deadline - time.monotonic(), 0.0), "adopt_failed_candidate",
            )
        except Exception as exc:
            return refused(f"failed candidateの採用証明に失敗しました: {_safe_detail(exc)}")
        if adopted_ok is not True:
            return refused("failed candidateが稼働中の同一candidateであることを証明できません")
        # The adapter settled its own residue; canonical must be unchanged.
        current, _migrated = self.store.canonical.load()
        if current != state:
            return refused("採用の証明中にcanonical stateが変化しました")

        active = {k: v for k, v in failed.items() if k != "cleanup_role"}
        last_result = {
            "request_id": "",
            "operation": "recover",
            "status": "succeeded",
            "from_game": previous.get("game"),
            "to_game": active["game"],
            "generation": active["generation"],
            "active_runtime": {k: active[k] for k in
                               ("game", "runtime_id", "generation", "lease_id")},
            "error_code": None,
            "detail": "failed candidateを稼働中のまま採用しました",
        }
        # ``previous`` was already quiesced by the failed switch; retire it so
        # finalize confirms its resources are released (idempotent teardown).
        tx.transition(
            {"failed"}, "ready",
            updates={
                "active": active,
                "candidate": None,
                "previous": None,
                "retiring": [dict(previous)],
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "last_result": last_result,
                "last_error": None,
            },
            crash_hook=self.crash_hook,
        )
        self._log("committed", phase="ready", result="succeeded")
        self._emit_post_commit(active["game"])
        cleanup_pending = self._finalize_locked(tx, deadline, warnings=warnings)
        return SwitchResult(
            request_id="", operation="recover", status="succeeded", target=None,
            from_game=previous.get("game"), to_game=active["game"],
            generation=active["generation"], error_code=None,
            detail=last_result["detail"], warnings=tuple(warnings),
            cleanup_pending=cleanup_pending, receipt=None,
        )

    def _recover_from_previous_locked(
        self,
        tx: GameSwitchTransaction,
        previous: Mapping[str, object],
        deadline: float,
        warnings: list[str],
        cleanup_pending: bool,
    ) -> SwitchResult:
        state, _migrated = self.store.canonical.load()
        last_result = state.get("last_result")
        if not isinstance(last_result, dict):
            raise StateCorruptError("failed phaseの復旧に必要なlast_resultがありません")
        request_id = str(last_result.get("request_id") or "")
        operation = str(last_result.get("operation") or "recover")
        target = last_result.get("to_game")
        generation = last_result.get("generation")
        if not isinstance(generation, int):
            raise StateCorruptError("failed phaseの復旧に必要なgenerationがありません")
        # The restore is a rollback-style recovery: give it its own budget so
        # an expired request/recover deadline cannot block the restore.
        deadline = time.monotonic() + self.rollback_timeout_s
        pending_out: list[bool] = []
        restored = self._restore_previous_locked(
            tx,
            request_id,
            operation,
            target,
            generation,
            previous,
            deadline,
            warnings=warnings,
            finish_receipt=False,
            cleanup_pending_out=pending_out,
            error_code=str(last_result.get("error_code") or "recovery"),
            detail=str(last_result.get("detail") or "crash後にrecoveryで復旧しました"),
        )
        if restored is None:
            return self._recover_fail_locked(
                tx, state, warnings, "previous runtimeの復旧に失敗しました", "rollback_failed"
            )
        self._reconcile_dangling_receipt_locked(tx)
        current, _migrated = self.store.canonical.load()
        return _result_from_receipt(
            restored,
            warnings=tuple(warnings),
            cleanup_pending=bool(current.get("candidate") or current.get("retiring")) or any(pending_out),
        )

    def _recover_stop_locked(
        self,
        tx: GameSwitchTransaction,
        active: Mapping[str, object],
        deadline: float,
        warnings: list[str],
        cleanup_pending: bool,
    ) -> SwitchResult:
        try:
            adapter = self._make_adapter(
                RuntimeSpec.from_runtime(self.store.state_dir, active), deadline
            )
            self._call_adapter(
                lambda cancel: adapter.stop_agent(deadline, cancel),
                deadline,
                self.step_timeouts.stop_agent_s,
                "stop_agent",
            )
            self._call_adapter(
                lambda cancel: adapter.cleanup_runtime(deadline, cancel),
                deadline,
                self.step_timeouts.cleanup_s,
                "cleanup",
            )
        except Exception as exc:
            state, _migrated = self.store.canonical.load()
            return self._recover_fail_locked(
                tx, state, warnings, "stop再開に失敗しました", _safe_detail(exc)
            )
        if not self._wait_stopped(adapter, deadline):
            state, _migrated = self.store.canonical.load()
            return self._recover_fail_locked(
                tx,
                state,
                warnings,
                "旧runtimeの停止を確認できません (runtimeを保持してfailedに留めます)",
                ERROR_QUIESCE_FAILED,
            )
        last_result = {
            "request_id": "",
            "operation": "recover",
            "status": "succeeded",
            "from_game": active["game"],
            "to_game": None,
            "generation": active["generation"],
            "error_code": None,
            "detail": None,
        }
        tx.transition(
            {"failed"}, "idle",
            updates={
                "active": None,
                "candidate": None,
                "previous": None,
                "operation": None,
                "request_id": None,
                "deadline_at": None,
                "last_result": last_result,
                "last_error": None,
            },
            crash_hook=self.crash_hook,
        )
        try:
            self._write_mirror(None)
        except Exception as exc:
            warnings.append(f"mirror修復失敗: {_safe_detail(exc)}")
        self._reconcile_dangling_receipt_locked(tx)
        return SwitchResult(
            request_id="",
            operation="recover",
            status="succeeded",
            target=None,
            from_game=active["game"],
            to_game=None,
            generation=active["generation"],
            error_code=None,
            detail="停止を完了しました",
            warnings=tuple(warnings),
            cleanup_pending=cleanup_pending,
            receipt=None,
        )

    def _recover_fail_locked(
        self,
        tx: GameSwitchTransaction,
        state: Mapping[str, object],
        warnings: list[str],
        detail: str,
        error_code: str,
    ) -> SwitchResult:
        # A failed recovery is retryable.  Preserve the operation identity
        # from the failure being recovered; replacing it with an anonymous
        # ``recover`` result loses the generation/request needed by the next
        # recovery attempt and turns a transient readiness failure into
        # permanent canonical corruption.
        current, _migrated = self.store.canonical.load()
        cleanup_pending = bool(current.get("candidate") or current.get("retiring"))
        prior = state.get("last_result")
        prior = prior if isinstance(prior, Mapping) else {}
        last_result = {
            "request_id": str(state.get("request_id") or prior.get("request_id") or ""),
            "operation": str(prior.get("operation") or "recover"),
            "status": "failed",
            "from_game": prior.get("from_game"),
            "to_game": prior.get("to_game"),
            "generation": prior.get("generation"),
            "error_code": error_code,
            "detail": detail,
            "cleanup_pending": True if cleanup_pending else None,
        }
        try:
            # Transition from the phase the store holds *now*: a failed rollback
            # parks the canonical at ``rolling_back`` after the caller captured
            # ``state``, and a stale expected phase makes this settle silently
            # no-op (g1163 2026-11-14: recover left the canonical stuck at
            # rolling_back/rollback_failed with no driver left to finish it).
            tx.transition(
                {str(current["phase"])}, "failed",
                updates={
                    "last_result": last_result,
                    "last_error": {"error_code": error_code, "detail": detail},
                },
                crash_hook=self.crash_hook,
            )
        except InvalidTransitionError:
            pass
        return SwitchResult(
            request_id="",
            operation="recover",
            status="failed",
            target=None,
            from_game=None,
            to_game=None,
            generation=None,
            error_code=error_code,
            detail=detail,
            warnings=tuple(warnings),
            cleanup_pending=cleanup_pending,
            receipt=None,
        )

    def _cleanup_leftovers_locked(
        self,
        tx: GameSwitchTransaction,
        state: Mapping[str, object],
        deadline: float,
        warnings: list[str],
    ) -> bool:
        cleanup_pending = False
        candidate = state.get("candidate")
        if candidate is not None:
            try:
                adapter = self._make_adapter(
                    RuntimeSpec.from_runtime(self.store.state_dir, candidate), deadline
                )
                torn_down = self._teardown_runtime(adapter, deadline)
            except Exception as exc:
                torn_down = False
            if not torn_down:
                cleanup_pending = True
                warnings.append("candidateの停止を確認できませんでした")
                # A later restore commit would overwrite candidate with None,
                # losing track of this runtime.  Keep it durably tracked in
                # retiring so recovery/finalize retries the cleanup.
                current, _migrated = self.store.canonical.load()
                tx.transition(
                    {str(current["phase"])}, str(current["phase"]),
                    updates={
                        "candidate": None,
                        "retiring": [{**candidate, "cleanup_role": "failed_candidate"},
                                     *(current.get("retiring") or [])],
                    },
                    crash_hook=self.crash_hook,
                )
            else:
                state, _migrated = self.store.canonical.load()
                if state.get("candidate") is not None:
                    tx.transition(
                        {str(state["phase"])}, str(state["phase"]),
                        updates={"candidate": None},
                        crash_hook=self.crash_hook,
                    )
        # Failed candidates can already have been moved to retiring by an
        # earlier rollback. Retry those BEFORE trying to restore previous.
        return self._retry_retiring_locked(tx, deadline, warnings) or cleanup_pending

    def _finish_recovering_receipt(
        self,
        tx: GameSwitchTransaction,
        request_id: str,
        status: str,
        result: Mapping[str, object],
    ) -> None:
        receipt = self.store.receipts.load(request_id)
        if receipt is None or receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
            return
        tx.finish_request(request_id, status, result)

    def _reconcile_dangling_receipt_locked(self, tx: GameSwitchTransaction) -> None:
        """Finish a receipt left non-terminal by a crash between the terminal
        canonical write and finish_request, using canonical last_result."""
        state, _migrated = self.store.canonical.load()
        last_result = state.get("last_result")
        if not isinstance(last_result, dict):
            return
        # New normal retirements are reconciled in _finalize_locked from
        # their full commit/receipt identity. If that validation failed,
        # mutable last_result must not silently authorize the same receipt.
        if last_result.get("source_runtime") is not None:
            return
        status = last_result.get("status")
        if status not in TERMINAL_RECEIPT_STATUSES:
            return
        request_id = last_result.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return
        receipt = self.store.receipts.load(request_id)
        if receipt is None or receipt.get("status") in TERMINAL_RECEIPT_STATUSES:
            return
        tx.finish_request(request_id, str(status), dict(last_result))


def _failure_code(exc: BaseException, default: str = ERROR_START_FAILED) -> str:
    if isinstance(exc, ReadinessTimeoutError):
        return ERROR_READINESS_TIMEOUT
    if isinstance(exc, DeadlineExceededError):
        return ERROR_TIMEOUT
    return default


# --- teardown evidence rendering (Issue #1936) ---------------------------


def _retiring_label(runtime: Mapping[str, object]) -> str:
    """Short identity of a retiring runtime (``g339-ba49eb5b``)."""

    runtime_id = str(runtime.get("runtime_id") or "")
    generation = runtime.get("generation")
    return runtime_id or (f"gen={generation}" if generation is not None else "unknown")


def _retiring_targets_detail(runtime: Mapping[str, object]) -> str:
    """What a retiring runtime claims as its own tmux objects.

    Recorded at ``cleanup_started`` because the objects are still readable
    then; after the teardown they are gone, so the pre-teardown record is the
    only way to know which windows/session were meant to be reclaimed.
    """

    parts = [_retiring_label(runtime)]
    for key in ("game_window", "agent_window", "adapter_session"):
        value = runtime.get(key)
        if isinstance(value, str) and value:
            parts.append(f"{key}={value}")
    return " ".join(parts)


def finalize_speedrun_attempts(state_dir, runtimes, warnings=None) -> int:
    """Finalize RTA attempts for retiring hanjuku-speedrun runtimes only.

    The speedrun copy writes its split timer from a bot side effect; the
    common teardown closes the attempt when the corner ends for a reason the
    bot does not observe (operator stop, crash, switch).  ``hanjuku-hero`` is
    filtered out *before* the module is imported, so the original corner's
    path never touches the RTA package.

    ``runtimes`` must contain only entries whose teardown completed (already
    removed from ``retiring``); a runtime whose teardown failed may still have
    a live bot and must not be finalized.

    ``store.finalize_attempt`` is idempotent and reads the terminal reason
    from the runtime's own ``hanjuku_run.json``; a missing reason becomes a
    ``stopped`` DNF.  Failures are warnings, never rollback reasons.  After a
    successful finalize, the attempt's spool is collected and summarized by
    ``rta.spool.finalize_logs``; ended attempts of the same runtime whose
    manifest is still missing (a previous teardown stopped between the two
    steps) are collected too.  That is a side channel too, so a failure is
    reported as a warning and never stops the teardown.
    """
    targets = [
        runtime for runtime in (runtimes or ())
        if isinstance(runtime, Mapping) and runtime.get("game") == SPEEDRUN
    ]
    if not targets:
        return 0
    try:
        rta = module(SPEEDRUN, "rta")
        store = importlib.import_module(f"{rta.__name__}.store")
    except Exception as exc:  # pragma: no cover - packaging failure
        if warnings is not None:
            warnings.append(f"speedrun RTA store import failed: {_safe_detail(exc)}")
        return 0
    finalized = 0
    for runtime in targets:
        try:
            runtime_id = runtime.get("runtime_id")
            if not isinstance(runtime_id, str) or not runtime_id:
                raise ValueError("invalid runtime_id")
            runtime_dir = runtime_directory(Path(state_dir), runtime_id)
            result = store.finalize_attempt(runtime_dir)
            if result is not None:
                finalized += 1
            spool = importlib.import_module(f"{rta.__name__}.spool")
            # The spool collection runs after the attempt is durable.  It is a
            # side channel: a failure is a warning, never a rollback reason.
            attempts = []
            attempt_id = (result.get("attempt_id")
                          if isinstance(result, Mapping) else None)
            if (isinstance(attempt_id, str) and attempt_id
                    and result.get("runtime_id") == runtime_id
                    and result.get("status") in {"finished", "dnf"}):
                attempts.append(attempt_id)
            # A previous teardown may have finalized an attempt but died
            # before writing its manifest.  Collect only this runtime's
            # attempts; another runtime's logs are never touched.
            for row in store.load_attempts(runtime_dir):
                if not isinstance(row, Mapping):
                    continue
                if row.get("runtime_id") != runtime_id:
                    continue
                if row.get("status") not in {"finished", "dnf"}:
                    continue
                recovered_id = row.get("attempt_id")
                if not isinstance(recovered_id, str) or not recovered_id:
                    continue
                if recovered_id in attempts:
                    continue
                manifest_path = spool.attempt_dir(runtime_dir, recovered_id) / "manifest.json"
                if manifest_path.exists():
                    continue
                attempts.append(recovered_id)
            for target_attempt in attempts:
                try:
                    finalized_logs = spool.finalize_logs(runtime_dir, target_attempt)
                    if finalized_logs is False and warnings is not None:
                        warnings.append(
                            "speedrun RTA spool finalize returned False: "
                            f"{runtime_id} {target_attempt}")
                except Exception as exc:
                    if warnings is not None:
                        warnings.append(
                            f"speedrun RTA spool failed: {_safe_detail(exc)}")
            # Hand the ended attempts to the detached R2 archiver.  It is a
            # side channel: never wait for it and never fail the teardown.
            try:
                archive = importlib.import_module(f"{rta.__name__}.archive")
                archive.launch_pending(runtime_dir)
            except Exception as exc:
                if warnings is not None:
                    warnings.append(
                        f"speedrun RTA archive launch failed: {_safe_detail(exc)}")
        except Exception as exc:
            if warnings is not None:
                warnings.append(
                    f"speedrun RTA finalize failed: {_safe_detail(exc)}")
    return finalized


def _evidence_from_exception(exc: BaseException) -> TeardownEvidence:
    """Evidence for a teardown that could not even be started."""

    evidence = TeardownEvidence()
    evidence.error_code = _failure_code(exc, ERROR_INTERNAL)
    evidence.add_remark(str(exc))
    return evidence


def _teardown_detail(
    evidence: TeardownEvidence | None, runtime: Mapping[str, object]
) -> str:
    """Render teardown evidence as the event log's ``detail``.

    The rendered line always starts with the runtime identity so a log reader
    can group a ``cleanup_started`` / ``cleaned`` pair without cross-checking
    the other fields.  Evidence an adapter did not produce is simply absent.
    """

    label = _retiring_label(runtime)
    if evidence is None:
        return label
    rendered = evidence.render()
    return f"{label} {rendered}".strip()
