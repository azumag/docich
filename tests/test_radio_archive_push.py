"""Contracts for the canonical radio archive push command."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "radio" / "radio_archive_push.sh"


def _write_backup(runtime: Path, date: str, stem: str, text: str = "テスト原稿") -> None:
    directory = runtime / "backups" / "radio_scripts" / date
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{stem}.txt").write_text(text, encoding="utf-8")
    (directory / f"{stem}.history").write_text("history", encoding="utf-8")
    (directory / f"{stem}.meta.json").write_text("{}", encoding="utf-8")


def _run(runtime: Path, *args: str, repo: Path | None = None, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(runtime),
        "SOREN_ROOT": str(runtime),
        "RADIO_ARCHIVE_ENABLED": "1",
        "RADIO_ARCHIVE_GIT_ENABLED": "1",
        "RADIO_ARCHIVE_RCLONE_ENABLED": "0",
        "RADIO_ARCHIVE_GIT_BRANCH": "main",
        "RADIO_ARCHIVE_STATE_FILE": str(runtime / "tmp" / "state" / "radio_archive_pushed.json"),
    }
    if repo is not None:
        env["RADIO_ARCHIVE_GIT_REPO"] = str(repo)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )


def _commit_count(remote: Path) -> int:
    result = subprocess.run(
        ["git", "--git-dir", str(remote), "rev-list", "--count", "HEAD"],
        text=True,
        capture_output=True,
        check=False,
    )
    return int(result.stdout.strip() or "0") if result.returncode == 0 else 0


def test_push_is_idempotent_dry_run_has_no_side_effect_and_state_stays_in_runtime_root(tmp_path):
    runtime = tmp_path / "runtime"
    remote = tmp_path / "remote.git"
    runtime.mkdir()
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(remote)], check=True, capture_output=True)
    _write_backup(runtime, "20260824", "radio_1_test")

    first = _run(runtime, "--now", repo=remote)
    assert first.returncode == 0, first.stderr
    assert "push succeeded" in first.stderr + first.stdout
    assert _commit_count(remote) == 1

    second = _run(runtime, "--now", repo=remote)
    assert second.returncode == 0, second.stderr
    assert "no changes to push" in second.stderr + second.stdout
    assert _commit_count(remote) == 1

    _write_backup(runtime, "20260824", "radio_2_test", "new script")
    dry = _run(runtime, "--dry-run", repo=remote)
    assert dry.returncode == 0, dry.stderr
    assert "dry-run" in dry.stderr + dry.stdout
    assert _commit_count(remote) == 1

    pushed = _run(runtime, "--now", repo=remote)
    assert pushed.returncode == 0, pushed.stderr
    assert _commit_count(remote) == 2

    state_path = runtime / "tmp" / "state" / "radio_archive_pushed.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["last_status"] == "ok"
    assert state["last_file_count"] == 6
    assert type(state["last_push_at"]) is int
    assert not (ROOT / "tmp" / "state" / "radio_archive_pushed.json").exists()

    dated = _run(runtime, "--date", "20260824", "--dry-run", repo=remote)
    assert dated.returncode == 0, dated.stderr
    assert "20260824" in dated.stderr + dated.stdout


def test_public_main_guard_with_unset_branch_exits_2_not_unbound(tmp_path):
    """docich#8736 item6: ブランチ未設定でも unbound variable ではなくガード終了する。"""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    _write_backup(runtime, "20260824", "radio_1_test")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(runtime),
        "SOREN_ROOT": str(runtime),
        "RADIO_ARCHIVE_ENABLED": "1",
        "RADIO_ARCHIVE_GIT_ENABLED": "1",
        "RADIO_ARCHIVE_RCLONE_ENABLED": "0",
        # RADIO_ARCHIVE_GIT_BRANCH は意図的に未設定
        "RADIO_ARCHIVE_GIT_REPO": "https://github.com/azumag/soviet_now.git",
        "RADIO_ARCHIVE_STATE_FILE": str(runtime / "tmp" / "state" / "radio_archive_pushed.json"),
    }
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--dry-run"],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=60,
    )
    assert proc.returncode == 2
    assert "refusing to push" in proc.stderr + proc.stdout
    assert "unbound variable" not in proc.stderr + proc.stdout


def test_public_main_guard_disabled_and_empty_backup_are_fail_closed_or_noop(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    _write_backup(runtime, "20260824", "radio_1_test")

    guard = _run(
        runtime,
        "--dry-run",
        extra_env={"RADIO_ARCHIVE_GIT_REPO": "https://github.com/azumag/soviet_now.git"},
    )
    assert guard.returncode == 2
    assert "refusing to push" in guard.stderr + guard.stdout

    disabled = _run(runtime, "--now", extra_env={"RADIO_ARCHIVE_ENABLED": "0"})
    assert disabled.returncode == 0
    assert "disabled" in disabled.stderr + disabled.stdout

    empty = tmp_path / "empty-runtime"
    (empty / "backups" / "radio_scripts").mkdir(parents=True)
    no_files = _run(empty, "--now")
    assert no_files.returncode == 0
    assert "no files to archive" in no_files.stderr + no_files.stdout


def test_date_filter_limits_the_mirror_even_when_rsync_is_available(tmp_path):
    if shutil.which("rsync") is None:
        pytest.skip("rsync is unavailable")
    runtime = tmp_path / "runtime"
    remote = tmp_path / "remote.git"
    runtime.mkdir()
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(remote)], check=True, capture_output=True)
    _write_backup(runtime, "20260825", "radio_in_scope")
    _write_backup(runtime, "20260826", "radio_out_of_scope")

    result = _run(runtime, "--date", "20260825", "--now", repo=remote)
    assert result.returncode == 0, result.stderr
    tree = subprocess.run(
        ["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", "HEAD"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    assert "backups/radio_scripts/20260825/radio_in_scope.txt" in tree
    assert "20260826" not in tree


def test_date_filter_limits_rclone_destination(tmp_path):
    runtime = tmp_path / "runtime"
    bin_dir = tmp_path / "bin"
    args_file = tmp_path / "rclone-args"
    runtime.mkdir()
    bin_dir.mkdir()
    _write_backup(runtime, "20260825", "radio_in_scope")
    _write_backup(runtime, "20260826", "radio_out_of_scope")
    fake = bin_dir / "rclone"
    fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$RCLONE_ARGS_FILE\"\n", encoding="utf-8")
    fake.chmod(0o755)

    result = _run(
        runtime,
        "--date",
        "20260825",
        "--now",
        extra_env={
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            "RCLONE_ARGS_FILE": str(args_file),
            "RADIO_ARCHIVE_GIT_ENABLED": "0",
            "RADIO_ARCHIVE_RCLONE_ENABLED": "1",
            "RADIO_ARCHIVE_RCLONE_REMOTE": "oci",
            "RADIO_ARCHIVE_RCLONE_BUCKET": "archive-bucket",
        },
    )
    assert result.returncode == 0, result.stderr
    args = args_file.read_text(encoding="utf-8").splitlines()
    assert args[0] == "copy"
    assert args[1].endswith("backups/radio_scripts/20260825")
    assert args[2] == "oci:archive-bucket/radio_scripts/20260825/"



def test_missing_runtime_root_fails_closed(tmp_path):
    missing = tmp_path / "missing"
    result = _run(missing, "--now")
    assert result.returncode == 78
    assert "SOREN_ROOT" in result.stderr
