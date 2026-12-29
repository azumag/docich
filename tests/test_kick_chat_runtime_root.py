"""Runtime-root separation contract for the canonical Kick chat command."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "kick_chat.sh"


def _env(soren_root: Path, **updates: object) -> dict[str, str]:
    env = os.environ.copy()
    env["SOREN_ROOT"] = str(soren_root)
    env["CHAT_INGEST_OVERLAY_NOTIFY"] = "0"
    env.update({key: str(value) for key, value in updates.items()})
    return env


def test_missing_soren_root_fails_closed(tmp_path: Path) -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), "status"],
        cwd="/",
        env=_env(tmp_path / "missing"),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 78
    assert "SOREN_ROOT" in result.stderr


def test_fetch_writes_chat_state_under_soren_root(tmp_path: Path) -> None:
    soren = tmp_path / "soren"
    chat_dir = soren / "tmp" / ".kick_chat"
    chat_dir.mkdir(parents=True)
    (chat_dir / "raw.log").write_text("id=m1\tviewer1: こんにちは\n", encoding="utf-8")
    (chat_dir / "last_offset").write_text("0\n", encoding="utf-8")

    result = subprocess.run(
        ["bash", str(SCRIPT), "fetch"],
        cwd="/",
        env=_env(soren),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    outfile = soren / "tmp" / "kick_comments.txt"
    assert "viewer1: こんにちは" in outfile.read_text(encoding="utf-8")
    assert (chat_dir / "pending.log").exists()
    assert not (ROOT / "tmp" / "kick_comments.txt").exists()
    assert not (ROOT / "tmp" / ".kick_chat").exists()


def test_explore_mode_still_exits_before_runtime_work(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    env = _env(missing, EXPLORE_MODE="1")
    result = subprocess.run(
        ["bash", str(SCRIPT), "fetch"],
        cwd="/",
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0
    assert result.stderr == ""

def test_daemon_delegated_import_uses_exact_canonical_realpath(tmp_path: Path) -> None:
    daemon = (ROOT / "kick_chat_daemon.mjs").resolve()
    importer = tmp_path / "import-delegated.mjs"
    importer.write_text(
        "process.env.KICK_CHAT_DAEMON_DELEGATED = " + json.dumps(str(daemon)) + ";\n"
        "await import(" + json.dumps(daemon.as_uri()) + ");\n",
        encoding="utf-8",
    )
    chat_dir = tmp_path / "chat"
    env = os.environ.copy()
    env.update(
        {
            "KICK_CHANNEL": "delegated-test",
            "KICK_CHATROOM_ID": "1",
            "KICK_CHAT_DIR": str(chat_dir),
            "KICK_PUSHER_URL_OVERRIDE": "ws://127.0.0.1:9/app/test",
            "CHAT_INGEST_OVERLAY_NOTIFY": "0",
        }
    )
    process = subprocess.Popen(
        ["node", str(importer)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not (chat_dir / "daemon_state.json").exists():
            if process.poll() is not None:
                break
            time.sleep(0.05)
        assert (chat_dir / "daemon_state.json").exists()
    finally:
        if process.poll() is None:
            process.terminate()
        stdout, stderr = process.communicate(timeout=5)
    assert process.returncode == 0, stderr
    assert "起動" in (chat_dir / "daemon.log").read_text(encoding="utf-8")

