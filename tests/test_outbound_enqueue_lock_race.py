import os
from pathlib import Path
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import outbound_queue_state as queue_state


def test_stale_lock_recovery_never_has_two_holders(tmp_path):
    for trial in range(4):
        queue = tmp_path / f"queue-{trial}"
        queue.mkdir()
        stale_lock = queue / queue_state.LOCK_DIR
        stale_lock.mkdir()
        old = time.time() - 60
        os.utime(stale_lock, (old, old))

        barrier = threading.Barrier(12)
        holder_lock = threading.Lock()
        active = 0
        max_active = 0
        acquired = 0

        def worker():
            nonlocal active, max_active, acquired
            barrier.wait(timeout=5)
            handle = queue_state._acquire_enqueue_lock(queue)
            if handle is None:
                return
            with holder_lock:
                active += 1
                acquired += 1
                max_active = max(max_active, active)
            time.sleep(0.03)
            with holder_lock:
                active -= 1
            queue_state._release_enqueue_lock(handle)

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert not any(thread.is_alive() for thread in threads)
        assert acquired > 0
        assert max_active == 1


def test_concurrent_stale_recovery_preserves_capacity_limit(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    stale_lock = queue / queue_state.LOCK_DIR
    stale_lock.mkdir()
    old = time.time() - 60
    os.utime(stale_lock, (old, old))

    env = os.environ.copy()
    for key in list(env):
        if key.startswith("OUTBOUND_CHAT_"):
            env.pop(key)
    env.update(
        OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC="30",
        OUTBOUND_CHAT_ITEM_TTL_SEC="3600",
        OUTBOUND_CHAT_MAX_COUNT="1",
        OUTBOUND_CHAT_MAX_BYTES=str(256 * 1024),
        OUTBOUND_CHAT_HIGH_WATERMARK_PCT="100",
        OUTBOUND_CHAT_LOW_WATERMARK_PCT="0",
    )
    helper = Path(queue_state.__file__).resolve()
    children = []
    for index in range(8):
        children.append(subprocess.Popen(
            [
                sys.executable, str(helper), "enqueue",
                "--queue-dir", queue,
                "--message", f"message-{index}",
                "--source", "race-test",
                "--priority", "5",
                "--delivery-key", f"race-{index}",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ))
    results = []
    for child in children:
        stdout, stderr = child.communicate(timeout=10)
        assert child.returncode == 0, stderr
        results.append(stdout.strip())
    assert results.count("accepted") == 1
    assert set(results) <= {"accepted", "deferred"}
    assert len(list((queue / "pending").glob("*.msg"))) == 1


def test_stale_tokenized_lock_is_recovered_and_reacquired(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    lock = queue / queue_state.LOCK_DIR
    lock.mkdir()
    token = queue_state._new_lock_owner_token()
    assert queue_state._write_lock_owner_token(lock, token)
    old = time.time() - 60
    os.utime(lock / token, (old, old))
    os.utime(lock, (old, old))

    handle = queue_state._acquire_enqueue_lock(queue)
    assert handle is not None
    assert handle[0] == lock
    assert handle[1] != token
    queue_state._release_enqueue_lock(handle)
    assert not lock.exists()


def test_fresh_tokenless_lock_is_not_stale_recovered(tmp_path, monkeypatch):
    monkeypatch.setattr(queue_state, "_LOCK_TIMEOUT_SEC", 0.12)
    queue = tmp_path / "queue"
    queue.mkdir()
    lock = queue / queue_state.LOCK_DIR
    lock.mkdir()

    assert queue_state._acquire_enqueue_lock(queue) is None
    assert lock.is_dir()


def test_recovery_leaves_a_fresh_owner_token_lock_in_place(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    lock = queue / queue_state.LOCK_DIR
    lock.mkdir()
    token = queue_state._new_lock_owner_token()
    assert queue_state._write_lock_owner_token(lock, token)
    old = time.time() - 60
    os.utime(lock, (old, old))

    queue_state._recover_stale_enqueue_lock(queue, lock, time.time())
    assert (lock / token).is_file()


def test_release_after_token_loss_does_not_remove_recreated_lock(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    handle = queue_state._acquire_enqueue_lock(queue)
    assert handle is not None
    lock, token, _identity = handle

    (lock / token).unlink()
    lock.rmdir()
    lock.mkdir()
    queue_state._release_enqueue_lock(handle)
    assert lock.is_dir()
    lock.rmdir()
