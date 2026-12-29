"""Canonical YouTube chat helper runtime-root and acknowledgement contract."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "youtube_chat.sh"
MSG_TARGET = "LCC.EhwKGkNOMnNpZXU2bUpjREZYSEE1d01kajBZOUJB"
MSG_KEEP = "LCC.EhwKGkNOMnNpZXU2bUpjREZYSEE1d01kajBZOUJC"


def _env(runtime: Path, chat_dir: Path, out: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "SOREN_ROOT": str(runtime),
            "DOCICH_ROOT": str(ROOT),
            "YOUTUBE_CHAT_DIR": str(chat_dir),
            "YOUTUBE_CHAT_OUTFILE": str(out),
            "CHAT_INGEST_OVERLAY_NOTIFY": "0",
        }
    )
    return env


def _run(argv: list[str], runtime: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *argv],
        cwd=runtime,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=20,
    )


def test_status_uses_runtime_root_and_does_not_write_canonical_state(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    env = _env(runtime, tmp_path / "chat", tmp_path / "comments.txt")
    env.pop("YOUTUBE_CHAT_DIR", None)
    result = _run(["status"], runtime, env)
    assert result.returncode == 0, result.stderr
    assert "enabled=0" in result.stdout
    assert (runtime / "tmp" / ".youtube_chat").is_dir()
    assert not (ROOT / "tmp" / ".youtube_chat").exists()


def test_fetch_then_plain_ack_drains_the_full_width_row(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    chat_dir = tmp_path / "chat"
    runtime.mkdir()
    chat_dir.mkdir()
    out = tmp_path / "comments.txt"
    (chat_dir / "raw.log").write_text(
        f"id={MSG_TARGET}\tuser-id=UCgp4KyXL8FMudv1grbBpqvg\tlogin=UCgp4KyXL8FMudv1grbBpqvg\t"
        "display=@Empire.of.japan81\tflags=\t@Empire.of.japan81: ソ連配信？！\n",
        encoding="utf-8",
    )
    env = _env(runtime, chat_dir, out)

    fetched = _run(["fetch"], runtime, env)
    assert fetched.returncode == 0, fetched.stderr
    assert out.read_text(encoding="utf-8") == "@Empire.of.japan81: ソ連配信?!\n"
    assert "ソ連配信？！" in (chat_dir / "pending.log").read_text(encoding="utf-8")

    batch = tmp_path / "batch.txt"
    batch.write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
    ack = _run(["ack-batch", str(batch)], runtime, env)
    assert ack.returncode == 0, ack.stderr
    assert (chat_dir / "pending.log").read_text(encoding="utf-8") == ""


def test_ack_batch_uses_message_id_across_nfkc_text_changes(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    chat_dir = tmp_path / "chat"
    runtime.mkdir()
    chat_dir.mkdir()
    out = tmp_path / "comments.txt"
    (chat_dir / "raw.log").write_text(
        f"id={MSG_TARGET}\tuser-id=uid-1\tlogin=alice\tdisplay=Alice\tflags=\tAlice: わ～！（5回目）\n"
        f"id={MSG_KEEP}\tuser-id=uid-2\tlogin=bob\tdisplay=Bob\tflags=\tBob: わ～！（5回目）\n",
        encoding="utf-8",
    )
    env = _env(runtime, chat_dir, out)

    fetched = _run(["fetch"], runtime, env)
    assert fetched.returncode == 0, fetched.stderr
    assert "Alice: わ~!(5回目)" in out.read_text(encoding="utf-8")

    batch = tmp_path / "batch.txt"
    batch.write_text("Alice: わ~!(5回目)\n", encoding="utf-8")
    emitted = subprocess.run(
        [
            "python3",
            str(ROOT / "lib" / "comment_viewer_memory.py"),
            "emit-ack-batch",
            "--metadata",
            f"{out}.viewer_meta.jsonl",
            "--batch",
            str(batch),
            "--out",
            str(batch),
        ],
        cwd=runtime,
        text=True,
        capture_output=True,
        check=False,
        timeout=20,
    )
    assert emitted.returncode == 0, emitted.stderr
    assert batch.read_text(encoding="utf-8") == f"id={MSG_TARGET}\tAlice: わ~!(5回目)\n"

    ack = _run(["ack-batch", str(batch)], runtime, env)
    assert ack.returncode == 0, ack.stderr
    pending = (chat_dir / "pending.log").read_text(encoding="utf-8")
    assert MSG_TARGET not in pending
    assert MSG_KEEP in pending


def test_fetch_metadata_keeps_the_provider_message_id(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    chat_dir = tmp_path / "chat"
    runtime.mkdir()
    chat_dir.mkdir()
    out = tmp_path / "comments.txt"
    (chat_dir / "raw.log").write_text(
        f"id={MSG_TARGET}\tuser-id=uid-1\tlogin=alice\tdisplay=Alice\tflags=\tAlice: こんにちは\n",
        encoding="utf-8",
    )
    env = _env(runtime, chat_dir, out)

    fetched = _run(["fetch"], runtime, env)
    assert fetched.returncode == 0, fetched.stderr
    metadata = [
        json.loads(line)
        for line in Path(f"{out}.viewer_meta.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert metadata[0]["message_id"] == MSG_TARGET
    assert metadata[0]["source"] == "youtube"
