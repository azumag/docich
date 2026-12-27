from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
RECEIPT = TOOLS / "clip_receipt.py"
QUEUE_SCRIPT = TOOLS / "record_clip_queue.py"

sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("record_clip_queue_under_test", QUEUE_SCRIPT)
assert spec is not None and spec.loader is not None
record_queue = importlib.util.module_from_spec(spec)
spec.loader.exec_module(record_queue)


class chdir:
    def __init__(self, path: Path):
        self.path = path
        self.old = Path.cwd()

    def __enter__(self):
        os.chdir(self.path)

    def __exit__(self, *args):
        os.chdir(self.old)


def prepare_work(tmp_path: Path, *, first_rc: str = "0") -> tuple[Path, Path]:
    queue = tmp_path / "tmp/clip_queue"
    (queue / "record_pending").mkdir(parents=True)
    event_id = "a" * 64
    event = {
        "schema": 1,
        "event_id": event_id,
        "event_kind": "record",
        "event_msg": "record headline",
        "created_at": time.time(),
        "delay": 0,
        "game_id": "",
        "record": {"game": "bastet", "metric": "score", "value": 12, "previous": 11},
    }
    event_path = queue / "record_pending" / f"record_{event_id}.json"
    event_path.write_text(json.dumps(event), encoding="utf-8")
    clip = tmp_path / "twitch_clip.sh"
    clip.write_text(
        "#!/usr/bin/env bash\n"
        "receipt=\"$3\"\n"
        "case \"$receipt\" in /*) ;; *) exit 42 ;; esac\n"
        "count_file=clip_attempts\n"
        "count=0\n"
        "[ ! -f \"$count_file\" ] || count=$(cat \"$count_file\")\n"
        "count=$((count + 1))\n"
        "printf '%s\\n' \"$count\" > \"$count_file\"\n"
        f"python3 {str(RECEIPT)!r} \"$receipt\" creating || exit 1\n"
        "if [ \"$count\" -eq 1 ] && [ \"${CLIP_FIRST_RC:-0}\" = \"75\" ]; then\n"
        f"  python3 {str(RECEIPT)!r} \"$receipt\" retryable || exit 1\n"
        "  exit 75\n"
        "fi\n"
        f"python3 {str(RECEIPT)!r} \"$receipt\" accepted TestClip || exit 1\n"
        f"python3 {str(RECEIPT)!r} \"$receipt\" ready TestClip https://clips.twitch.tv/TestClip || exit 1\n",
        encoding="utf-8",
    )
    clip.chmod(0o755)
    return queue, event_path


def run_process(work: Path, queue: Path, **env_extra):
    old = {key: os.environ.get(key) for key in env_extra}
    os.environ.update(env_extra)
    try:
        with chdir(work):
            record_queue.process(queue)
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def receipt_for(queue: Path):
    return queue / "receipts" / ("a" * 64 + ".json")


def test_receipt_accepts_ready_public_clip_url(tmp_path):
    path = tmp_path / "receipt.json"
    result = subprocess.run(
        [sys.executable, str(RECEIPT), str(path), "ready", "TestClip", "https://clips.twitch.tv/TestClip"],
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["phase"] == "ready"
    assert row["clip_id"] == "TestClip"
    assert row["clip_url"] == "https://clips.twitch.tv/TestClip"


def test_receipt_rejects_nonpublic_clip_url_without_exception_detail(tmp_path):
    path = tmp_path / "receipt.json"
    result = subprocess.run(
        [sys.executable, str(RECEIPT), str(path), "ready", "TestClip", "https://evil.example/TestClip"],
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert result.stderr.decode() == "clip receipt unavailable\n"
    assert not path.exists()


def test_retryable_record_post_is_retried_once_without_duplicate_done_event(tmp_path):
    queue, event_path = prepare_work(tmp_path)
    run_process(tmp_path, queue, CLIP_FIRST_RC="75", TWITCH_CLIP_ENABLED="1")
    assert event_path.exists()
    row = json.loads(receipt_for(queue).read_text(encoding="utf-8"))
    assert row["phase"] == "retryable"
    row["updated_at"] = time.time() - 10
    receipt_for(queue).write_text(json.dumps(row), encoding="utf-8")

    run_process(tmp_path, queue, CLIP_FIRST_RC="75", TWITCH_CLIP_ENABLED="1")
    assert not event_path.exists()
    assert (queue / "done" / event_path.name).exists()
    row = json.loads(receipt_for(queue).read_text(encoding="utf-8"))
    assert row["phase"] == "ready"
    assert row["post_attempts"] == 2
    assert (tmp_path / "clip_attempts").read_text(encoding="utf-8") == "2\n"


def test_disabled_record_is_completed_without_invoking_clip_script(tmp_path):
    queue, event_path = prepare_work(tmp_path)
    run_process(tmp_path, queue, TWITCH_CLIP_ENABLED="0")
    assert not event_path.exists()
    assert (queue / "done" / event_path.name).exists()
    assert json.loads(receipt_for(queue).read_text(encoding="utf-8"))["phase"] == "disabled"
    assert not (tmp_path / "clip_attempts").exists()


def test_stale_record_expires_without_invoking_clip_script(tmp_path):
    queue, event_path = prepare_work(tmp_path)
    row = json.loads(event_path.read_text(encoding="utf-8"))
    row["created_at"] = time.time() - 30
    event_path.write_text(json.dumps(row), encoding="utf-8")
    run_process(tmp_path, queue, TWITCH_CLIP_ENABLED="1")
    assert not event_path.exists()
    assert (queue / "done" / event_path.name).exists()
    assert json.loads(receipt_for(queue).read_text(encoding="utf-8"))["phase"] == "expired"
    assert not (tmp_path / "clip_attempts").exists()
