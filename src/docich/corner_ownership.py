"""Fail-closed runtime generation binding for common rotation executions."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import time




class PrestartCancelled(Exception):
    """rotation の owner 作成前に、reviewed 復旧が中止した execution。"""


PRESTART_CANCEL_FILE = "corner_rotation_prestart_cancel.json"
PRESTART_CANCEL_SCHEMA = 1


def prestart_cancel_path(state_path):
    """rotation pre-owner 停止の固定 cancellation path。"""
    return Path(state_path).parent / PRESTART_CANCEL_FILE


def write_prestart_cancel(state_path, request_id: str, pid: int, at: float) -> None:
    """owner 作成前の execution だけへ向けた固定形 cancellation を書く。"""
    from .game_switch import atomic_write_json

    atomic_write_json(prestart_cancel_path(state_path), {
        "schema": PRESTART_CANCEL_SCHEMA,
        "request_id": request_id,
        "pid": pid,
        "at": at,
    })


def consume_prestart_cancel(state_path, request_id) -> bool:
    """この process に向けた cancellation だけを消費する。

    同じ request の retry は別 pid なので中止しない。古い行は single-flight
    rotation で旧 execution が既に終わっていることの証拠なので、次回へ残さず
    外す。ファイルが読めない場合は停止根拠にしない。
    """
    path = prestart_cancel_path(state_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return False
    if not isinstance(data, dict) or data.get("schema") != PRESTART_CANCEL_SCHEMA:
        return False
    if data.get("request_id") != request_id:
        return False
    try:
        path.unlink()
    except OSError:
        pass
    pid = data.get("pid")
    return type(pid) is int and not isinstance(pid, bool) and pid == os.getpid()


def owner_start_lock_path(state_path):
    """owner state 1件に対応する start 仲裁 lock の固定 path。"""
    state_path = Path(state_path)
    return state_path.parent / "locks" / f"{state_path.stem}-owner-start.lock"


@contextmanager
def owner_start_lock(state_path, *, timeout_s=2.0, sleep=time.sleep, clock=time.monotonic):
    """owner state の初回作成と外部復旧を直列化する。

    flock は保持プロセスが死ねば kernel が外す。したがって復旧側が lock を
    持ったまま落ちても、corner 起動側を永久に止めない。lock file 自体は
    空で、状態は保持しない。
    """
    path = owner_start_lock_path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    handle = path.open("a+", encoding="utf-8")
    acquired = False
    deadline = clock() + timeout_s
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if clock() >= deadline:
                    break
                sleep(0.05)
            else:
                acquired = True
                break
        try:
            yield acquired
        finally:
            if acquired:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def bind_runtime(store, state, target):
    if not state.get("rotation_request_id"):
        return
    canonical, _ = store.canonical.load()
    active = canonical.get("active") or {}
    runtime_id = active.get("runtime_id")
    if canonical.get("phase") != "ready" or active.get("game") != target or not runtime_id:
        raise RuntimeError("rotation runtime ownership unverified")
    expected = state.get("rotation_runtime_id")
    if expected is not None and runtime_id != expected:
        raise RuntimeError("rotation runtime generation changed")
    state["rotation_runtime_id"] = runtime_id


def verify_runtime(store, state, target):
    if not state.get("rotation_request_id"):
        return
    if not state.get("rotation_runtime_id"):
        raise RuntimeError("rotation runtime identity missing")
    bind_runtime(store, state, target)
