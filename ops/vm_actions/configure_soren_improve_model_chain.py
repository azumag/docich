#!/usr/bin/env python3
"""Set the reviewed Soren improvement model chains in production .env.

Peak:     opencode-go:muse-ember-1.1 -> opencode-go:deepseek-v4.1-flash -> opencode-go:subq-savant-free
Off-peak: opencode-go:deepseek-v4.1-flash -> opencode-go:muse-ember-1.1 -> opencode-go:subq-savant-free

The helper updates only the reviewed improvement chain and stagnation
settings in /home/ubuntu/soren/.env, creates a private backup, verifies the
effective chains at peak/off-peak test times and the effective stagnation
settings after sourcing config.sh/helpers.sh, and best-effort probes the
OpenCode Go model list for the DeepSeek 1214 release. No arbitrary input is
accepted.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path("/home/ubuntu/soren")
ENV_PATH = ROOT / ".env"
REPORT = Path("/tmp/docich-soren-improve-chain.json")

OFFPEAK_CHAIN = (
    "opencode-go:deepseek-v4.1-flash,"
    "opencode-go:muse-ember-1.1,"
    "opencode-go:subq-savant-free"
)
PEAK_CHAIN = (
    "opencode-go:muse-ember-1.1,"
    "opencode-go:deepseek-v4.1-flash,"
    "opencode-go:subq-savant-free"
)
KEYS = (
    ("MODEL_IMPROVE_LIST", OFFPEAK_CHAIN),
    ("MODEL_IMPROVE_PEAK_LIST", PEAK_CHAIN),
    ("IMPROVE_PEAK_CHAIN_ENABLED", "1"),
    ("IMPROVE_ANALYZE_CMD_TIMEOUT_SEC", "1100"),
    ("AB_ON_ROOT_DRIFT", "rebase"),
    ("ARCHIVE_RESTART_ENABLED", "1"),
    ("WILDCARD_AI_ESCALATE_ENABLED", "1"),
    ("WILDCARD_ESCAPE_AI_SEED_ENABLED", "1"),
    ("MIN_GAMES_FOR_BEST_ROLLBACK", "30"),
)
KEY_VALUES = dict(KEYS)
STAGNATION_MATCH_KEYS = (
    "analyze_timeout_matches",
    "ab_drift_rebase_matches",
    "archive_restart_matches",
    "escape_toggles_match",
    "rollback_min_games_matches",
)
MAX_ENV_BYTES = 4 * 1024 * 1024
MODELS_URL = "https://opencode.ai/zen/go/v1/models"
MODEL_ID_RE = re.compile(r"[A-Za-z0-9._:/-]{1,120}\Z")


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


def _env_matches(env: dict) -> dict:
    return {
        "offpeak_matches": env.get("MODEL_IMPROVE_LIST") == OFFPEAK_CHAIN,
        "peak_matches": env.get("MODEL_IMPROVE_PEAK_LIST") == PEAK_CHAIN,
        "peak_enabled": env.get("IMPROVE_PEAK_CHAIN_ENABLED") == "1",
        "analyze_timeout_matches": (
            env.get("IMPROVE_ANALYZE_CMD_TIMEOUT_SEC")
            == KEY_VALUES["IMPROVE_ANALYZE_CMD_TIMEOUT_SEC"]
        ),
        "ab_drift_rebase_matches": (
            env.get("AB_ON_ROOT_DRIFT") == KEY_VALUES["AB_ON_ROOT_DRIFT"]
        ),
        "archive_restart_matches": (
            env.get("ARCHIVE_RESTART_ENABLED")
            == KEY_VALUES["ARCHIVE_RESTART_ENABLED"]
        ),
        "escape_toggles_match": (
            env.get("WILDCARD_AI_ESCALATE_ENABLED")
            == KEY_VALUES["WILDCARD_AI_ESCALATE_ENABLED"]
            and env.get("WILDCARD_ESCAPE_AI_SEED_ENABLED")
            == KEY_VALUES["WILDCARD_ESCAPE_AI_SEED_ENABLED"]
        ),
        "rollback_min_games_matches": (
            env.get("MIN_GAMES_FOR_BEST_ROLLBACK")
            == KEY_VALUES["MIN_GAMES_FOR_BEST_ROLLBACK"]
        ),
    }


def _apply_matches(report: dict, env: dict) -> None:
    report.update(_env_matches(env))
    report["stagnation_settings_match"] = all(
        report[key] for key in STAGNATION_MATCH_KEYS
    )


def _effective_chains() -> tuple:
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
printf 'PEAK=%s\n' "$(PEAK_HOURS_TEST_NOW=1200 _get_improve_agents)"
printf 'OFFPEAK=%s\n' "$(PEAK_HOURS_TEST_NOW=0300 _get_improve_agents)"
printf 'ENABLED=%s\n' "${IMPROVE_PEAK_CHAIN_ENABLED:-}"
printf 'ANALYZE_TIMEOUT=%s\n' "${IMPROVE_ANALYZE_CMD_TIMEOUT_SEC:-}"
printf 'AB_DRIFT=%s\n' "${AB_ON_ROOT_DRIFT:-}"
printf 'ARCHIVE_RESTART=%s\n' "${ARCHIVE_RESTART_ENABLED:-}"
printf 'AI_ESCALATE=%s\n' "${WILDCARD_AI_ESCALATE_ENABLED:-}"
printf 'ESCAPE_SEED=%s\n' "${WILDCARD_ESCAPE_AI_SEED_ENABLED:-}"
printf 'ROLLBACK_MIN_GAMES=%s\n' "${MIN_GAMES_FOR_BEST_ROLLBACK:-}"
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
    peak = offpeak = ""
    enabled = False
    analyze_timeout = ab_drift = archive_restart = ""
    ai_escalate = escape_seed = rollback_min_games = ""
    for line in result.stdout.splitlines():
        if line.startswith("PEAK="):
            peak = line[5:]
        elif line.startswith("OFFPEAK="):
            offpeak = line[8:]
        elif line.startswith("ENABLED="):
            enabled = line[8:] == "1"
        elif line.startswith("ANALYZE_TIMEOUT="):
            analyze_timeout = line[16:]
        elif line.startswith("AB_DRIFT="):
            ab_drift = line[9:]
        elif line.startswith("ARCHIVE_RESTART="):
            archive_restart = line[16:]
        elif line.startswith("AI_ESCALATE="):
            ai_escalate = line[12:]
        elif line.startswith("ESCAPE_SEED="):
            escape_seed = line[12:]
        elif line.startswith("ROLLBACK_MIN_GAMES="):
            rollback_min_games = line[19:]
    return (
        peak, offpeak, enabled,
        analyze_timeout, ab_drift, archive_restart,
        ai_escalate, escape_seed, rollback_min_games,
    )


def _probe_deepseek(env: dict) -> dict:
    key = env.get("OPENCODE_GO_API_KEY", "")
    result = {
        "models_probe_status": "no_key",
        "deepseek_model_present": False,
        "deepseek_1214_observed": False,
        "deepseek_model_count": 0,
        "deepseek_model_ids": [],
    }
    if not key:
        return result
    request = urllib.request.Request(
        MODELS_URL,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            result["models_probe_status"] = "parse_error"
            return result
        data = json.loads(raw.decode("utf-8"))
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            result["models_probe_status"] = "parse_error"
            return result
        ids = []
        for item in items:
            if isinstance(item, dict):
                model_id = item.get("id") or item.get("name")
            else:
                model_id = item
            if isinstance(model_id, str) and MODEL_ID_RE.fullmatch(model_id):
                ids.append(model_id)
        deepseek_ids = [model_id for model_id in ids if "deepseek" in model_id.lower()]
        result["deepseek_model_count"] = len(deepseek_ids)
        result["deepseek_model_ids"] = sorted(set(deepseek_ids))[:8]
        result["deepseek_model_present"] = any(
            "deepseek-v4.1-flash" in model_id or "deepseek-v4-1-flash" in model_id
            for model_id in deepseek_ids
        )
        result["deepseek_1214_observed"] = any(
            "1214" in model_id for model_id in deepseek_ids
        )
        result["models_probe_status"] = "ok"
    except urllib.error.HTTPError as exc:
        result["models_probe_status"] = f"http_{exc.code}"
    except urllib.error.URLError:
        result["models_probe_status"] = "network_error"
    except TimeoutError:
        result["models_probe_status"] = "timeout"
    except (OSError, ValueError, UnicodeDecodeError):
        result["models_probe_status"] = "parse_error"
    return result


def _empty_report(apply=False):
    return {
        "schema": 1,
        "operation": "soren_improve_chain",
        "apply": bool(apply),
        "completed_at": int(time.time()),
        "status": "refused",
        "reason": "unexpected_failure",
        "changed_keys": 0,
        "backup_created": False,
        "offpeak_matches": False,
        "peak_matches": False,
        "peak_enabled": False,
        "effective_peak_matches": False,
        "effective_offpeak_matches": False,
        "stagnation_settings_match": False,
        "effective_stagnation_settings_match": False,
        "analyze_timeout_matches": False,
        "ab_drift_rebase_matches": False,
        "archive_restart_matches": False,
        "escape_toggles_match": False,
        "rollback_min_games_matches": False,
        "effective_analyze_timeout_matches": False,
        "effective_ab_drift_rebase_matches": False,
        "effective_archive_restart_matches": False,
        "effective_escape_toggles_match": False,
        "effective_rollback_min_games_matches": False,
        "models_probe_status": "no_key",
        "deepseek_model_present": False,
        "deepseek_1214_observed": False,
        "deepseek_model_count": 0,
        "deepseek_model_ids": [],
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
        report["changed_keys"] = sum(
            1 for key, value in KEYS if env.get(key) != value
        )
        _apply_matches(report, env)
        if changed:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            backup_dir = ROOT / "tmp" / "state" / "repair_backups"
            backup_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
            fd, backup_name = tempfile.mkstemp(
                prefix=f"soren_env_improve_chain_{stamp}_{os.getpid()}_",
                dir=str(backup_dir),
            )
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(backup_name, 0o600)
            report["backup_created"] = True
            _atomic_write(ENV_PATH, new_raw, stat.S_IMODE(ENV_PATH.stat().st_mode))
            env = _parse_env(new_raw)
            _apply_matches(report, env)
        if not (
            report["offpeak_matches"]
            and report["peak_matches"]
            and report["peak_enabled"]
            and report["stagnation_settings_match"]
        ):
            report["status"] = "refused"
            report["reason"] = "invalid_state"
        else:
            (
                peak, offpeak, enabled,
                analyze_timeout, ab_drift, archive_restart,
                ai_escalate, escape_seed, rollback_min_games,
            ) = _effective_chains()
            report["effective_peak_matches"] = peak == PEAK_CHAIN and enabled
            report["effective_offpeak_matches"] = offpeak == OFFPEAK_CHAIN
            report["effective_analyze_timeout_matches"] = (
                analyze_timeout == KEY_VALUES["IMPROVE_ANALYZE_CMD_TIMEOUT_SEC"]
            )
            report["effective_ab_drift_rebase_matches"] = (
                ab_drift == KEY_VALUES["AB_ON_ROOT_DRIFT"]
            )
            report["effective_archive_restart_matches"] = (
                archive_restart == KEY_VALUES["ARCHIVE_RESTART_ENABLED"]
            )
            report["effective_escape_toggles_match"] = (
                ai_escalate == KEY_VALUES["WILDCARD_AI_ESCALATE_ENABLED"]
                and escape_seed == KEY_VALUES["WILDCARD_ESCAPE_AI_SEED_ENABLED"]
            )
            report["effective_rollback_min_games_matches"] = (
                rollback_min_games == KEY_VALUES["MIN_GAMES_FOR_BEST_ROLLBACK"]
            )
            report["effective_stagnation_settings_match"] = all(
                report[f"effective_{key}"] for key in STAGNATION_MATCH_KEYS
            )
            if not (
                report["effective_peak_matches"]
                and report["effective_offpeak_matches"]
                and report["effective_stagnation_settings_match"]
            ):
                report["status"] = "refused"
                report["reason"] = "effective_mismatch"
            else:
                report["status"] = "applied" if changed else "already_configured"
                report["reason"] = "applied" if changed else "already_configured"
        probe = _probe_deepseek(env)
        report.update(probe)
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
