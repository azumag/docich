#!/usr/bin/env python3
"""Configure reviewed WILDCARD parallel settings in production .env.

Sets:
  WILDCARD_ENABLED=1
  WILDCARD_PARALLEL_ENABLED=1
  WILDCARD_PARALLEL_MAX_WORKERS=2
  WILDCARD_PARALLEL_JOBS=6
  WILDCARD_PARALLEL_HEADLESS=1
  WILDCARD_PARALLEL_RENDER_FPS=15
  IMPROVE_KEEP_MAIN_GAME_RUNNING=0  (free the main game during WILDCARD evaluation)

Only these fixed keys are changed. A private backup is written before an atomic
rewrite, and the effective values are verified after sourcing .env/config.sh.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path("/home/ubuntu/soren")
ENV_PATH = ROOT / ".env"
REPORT = Path("/tmp/docich-soren-wildcard-parallel.json")

KEYS = (
    ("WILDCARD_ENABLED", "1"),
    ("WILDCARD_PARALLEL_ENABLED", "1"),
    ("WILDCARD_PARALLEL_MAX_WORKERS", "2"),
    ("WILDCARD_PARALLEL_JOBS", "6"),
    ("WILDCARD_PARALLEL_HEADLESS", "1"),
    ("WILDCARD_PARALLEL_RENDER_FPS", "15"),
    ("IMPROVE_KEEP_MAIN_GAME_RUNNING", "0"),
)
MAX_ENV_BYTES = 4 * 1024 * 1024


def _read_env(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("env_contract")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ENV_BYTES:
            raise ValueError("env_contract")
        raw = os.read(fd, MAX_ENV_BYTES + 1)
        if len(raw) > MAX_ENV_BYTES:
            raise ValueError("env_contract")
        return raw
    finally:
        os.close(fd)


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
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


def _parse_env(raw: bytes) -> dict:
    values = {}
    for line in raw.decode("utf-8", "ignore").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if re.fullmatch(r"[A-Z_][A-Z0-9_]*", key):
            values[key] = value
    return values


def _rewrite_env(raw: bytes) -> bytes:
    lines = raw.decode("utf-8", "ignore").splitlines()
    wanted = dict(KEYS)
    out = []
    seen = set()
    for line in lines:
        if line.startswith("#") or "=" not in line:
            out.append(line)
            continue
        key = line.split("=", 1)[0]
        if key in wanted:
            if key in seen:
                continue
            out.append(f"{key}={wanted[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, value in KEYS:
        if key not in seen:
            out.append(f"{key}={value}")
    return ("\n".join(out) + "\n").encode("utf-8")


def _effective_values() -> tuple[str, str, bool, str, str]:
    script = r'''
set -euo pipefail
cd /home/ubuntu/soren
set -a
. ./.env
set +a
ELOOP_LIB_DIR=/home/ubuntu/soren
export ELOOP_LIB_DIR
log() { :; }
source ./core/config.sh >/dev/null 2>&1
source ./core/helpers.sh >/dev/null 2>&1
printf 'MAX=%s\n' "${WILDCARD_PARALLEL_MAX_WORKERS:-}"
printf 'JOBS=%s\n' "${WILDCARD_PARALLEL_JOBS:-}"
printf 'HEADLESS=%s\n' "${WILDCARD_PARALLEL_HEADLESS:-}"
printf 'FPS=%s\n' "${WILDCARD_PARALLEL_RENDER_FPS:-}"
if _improve_keep_main_game_running; then printf 'KEEP=1\n'; else printf 'KEEP=0\n'; fi
'''
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c", script],
        cwd="/home/ubuntu/soren",
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise ValueError("effective_check_failed")
    maximum = jobs = headless = fps = ""
    keep = None
    for line in result.stdout.splitlines():
        if line.startswith("MAX="):
            maximum = line[4:]
        elif line.startswith("JOBS="):
            jobs = line[5:]
        elif line.startswith("HEADLESS="):
            headless = line[9:]
        elif line.startswith("FPS="):
            fps = line[4:]
        elif line.startswith("KEEP="):
            keep = line[5:] == "1"
    if keep is None:
        raise ValueError("effective_check_failed")
    return maximum, jobs, keep, headless, fps


def _empty_report(apply=False):
    return {
        "schema": 1,
        "operation": "soren_wildcard_parallel",
        "apply": bool(apply),
        "completed_at": int(time.time()),
        "status": "refused",
        "reason": "unexpected_failure",
        "changed_keys": 0,
        "backup_created": False,
        "max_workers_matches": False,
        "jobs_matches": False,
        "keep_main_matches": False,
        "headless_matches": False,
        "render_fps_matches": False,
        "effective_max_workers_matches": False,
        "effective_jobs_matches": False,
        "effective_keep_main_matches": False,
        "effective_headless_matches": False,
        "effective_render_fps_matches": False,
        "wildcard_enabled": False,
        "wildcard_parallel_enabled": False,
    }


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
    report = _empty_report()
    try:
        raw = _read_env(ENV_PATH)
        env = _parse_env(raw)
        new_raw = _rewrite_env(raw)
        changed = new_raw != raw
        report["changed_keys"] = sum(1 for key, value in KEYS if env.get(key) != value)
        report["wildcard_enabled"] = env.get("WILDCARD_ENABLED", "0") == "1"
        report["wildcard_parallel_enabled"] = env.get("WILDCARD_PARALLEL_ENABLED", "1") == "1"
        if changed:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            backup_dir = ROOT / "tmp" / "state" / "repair_backups"
            backup_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
            backup = backup_dir / f"soren_env_wildcard_parallel_{stamp}_{os.getpid()}"
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            report["backup_created"] = True
            _atomic_write(ENV_PATH, new_raw, stat.S_IMODE(ENV_PATH.stat().st_mode))
            env = _parse_env(new_raw)
        report["max_workers_matches"] = env.get("WILDCARD_PARALLEL_MAX_WORKERS") == "2"
        report["jobs_matches"] = env.get("WILDCARD_PARALLEL_JOBS") == "6"
        report["keep_main_matches"] = env.get("IMPROVE_KEEP_MAIN_GAME_RUNNING") == "0"
        report["headless_matches"] = env.get("WILDCARD_PARALLEL_HEADLESS") == "1"
        report["render_fps_matches"] = env.get("WILDCARD_PARALLEL_RENDER_FPS") == "15"
        report["wildcard_enabled"] = env.get("WILDCARD_ENABLED", "0") == "1"
        report["wildcard_parallel_enabled"] = env.get("WILDCARD_PARALLEL_ENABLED", "1") == "1"
        if not (report["wildcard_enabled"] and report["max_workers_matches"]
                and report["jobs_matches"] and report["keep_main_matches"]
                and report["headless_matches"] and report["render_fps_matches"]):
            report["status"] = "refused"
            report["reason"] = "invalid_state"
        else:
            maximum, jobs, keep, headless, fps = _effective_values()
            report["effective_max_workers_matches"] = maximum == "2"
            report["effective_jobs_matches"] = jobs == "6"
            report["effective_keep_main_matches"] = keep is False
            report["effective_headless_matches"] = headless == "1"
            report["effective_render_fps_matches"] = fps == "15"
            if not (report["effective_max_workers_matches"] and report["effective_jobs_matches"]
                    and report["effective_keep_main_matches"]
                    and report["effective_headless_matches"]
                    and report["effective_render_fps_matches"]):
                report["status"] = "refused"
                report["reason"] = "effective_mismatch"
            else:
                report["status"] = "applied" if changed else "already_configured"
                report["reason"] = "applied" if changed else "already_configured"
        report["completed_at"] = int(time.time())
        _write_report(report)
        return 0
    except ValueError as exc:
        report["reason"] = str(exc) if str(exc) in {
            "env_contract", "effective_check_failed", "effective_mismatch"
        } else "invalid_state"
        report["completed_at"] = int(time.time())
        _write_report(report)
        return 0
    except Exception:
        report["completed_at"] = int(time.time())
        try:
            _write_report(report)
        except Exception:
            return 4
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
