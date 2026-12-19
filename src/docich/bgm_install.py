"""Place (never start) docich-bgm.service and report cutover preconditions.

The only mutation supported is ``--install --confirm-unit-placement``: install
the reviewed unit file and run ``systemctl daemon-reload``. This tool never
enables, starts, stops, restarts or disables either BGM unit and never edits
``.env``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable, Sequence

from .bgm_owner import (
    DEFAULT_ENV_FILE,
    DOCICH_UNIT,
    OWNER_ENV_KEY,
    SOREN_UNIT,
    BgmOwnerError,
    normalize_owner,
    resolve_unit,
    systemctl_probe,
)

BGM_INSTALL_CONTRACT_VERSION = 1
UNIT_NAME = DOCICH_UNIT
LEGACY_UNIT_NAME = SOREN_UNIT
DEFAULT_HOME = Path("/home/ubuntu")
READONLY_SYSTEMCTL = frozenset({"is-enabled", "is-active"})
MUTATING_SYSTEMCTL = frozenset({"daemon-reload"})
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class InstallRefused(RuntimeError):
    pass


class Paths:
    def __init__(self, home: Path = DEFAULT_HOME, unit_dir: Path = Path("/etc/systemd/system")) -> None:
        self.home = Path(home)
        self.docich_root = self.home / "docich"
        self.soren_root = self.home / "soren"
        self.unit_source = self.docich_root / "deploy/docich-bgm" / UNIT_NAME
        self.unit_target = Path(unit_dir) / UNIT_NAME
        self.legacy_unit_source = self.soren_root / "deploy/soren-bgm" / LEGACY_UNIT_NAME
        self.legacy_unit_target = Path(unit_dir) / LEGACY_UNIT_NAME
        self.legacy_pulse_guard = self.soren_root / "wait_soren_bgm_pulse.sh"
        self.runner = self.docich_root / "bin/docich-bgm-run"
        self.pulse_guard = self.docich_root / "bin/docich-bgm-wait-pulse"
        self.env_file = Path(DEFAULT_ENV_FILE) if self.home == DEFAULT_HOME else self.soren_root / ".env"


def sha256_of(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _run(argv: Sequence[str], run: Runner):
    try:
        return run(list(argv), capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _systemctl_value(unit: str, verb: str, run: Runner) -> str:
    if verb not in READONLY_SYSTEMCTL:
        raise AssertionError(verb)
    done = _run(["systemctl", verb, unit], run)
    if done is None:
        return "unavailable"
    return (done.stdout or "").strip().splitlines()[0] if (done.stdout or "").strip() else "unknown"


def _dotenv_assignment(env_file: Path):
    pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(OWNER_ENV_KEY) + r"=(.*?)\s*$")
    value = None
    for line in Path(env_file).read_text(encoding="utf-8", errors="ignore").splitlines():
        match = pattern.match(line)
        if match:
            value = match.group(1)
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
    return value


def _env_owner_enum(env_file: Path) -> str:
    try:
        raw = _dotenv_assignment(env_file)
    except OSError:
        return "unset"
    if raw is None:
        return "unset"
    try:
        return normalize_owner(raw) or "unset"
    except BgmOwnerError:
        return "invalid"


def _resolved_unit(paths: Paths, run: Runner) -> str:
    try:
        return resolve_unit(environ={}, env_file=paths.env_file, probe=systemctl_probe(run))
    except Exception:
        return "unresolved"


def collect_status(paths: Paths, run: Runner = subprocess.run) -> dict[str, object]:
    source_hash = sha256_of(paths.unit_source)
    installed_hash = sha256_of(paths.unit_target)
    legacy_source_hash = sha256_of(paths.legacy_unit_source)
    legacy_installed_hash = sha256_of(paths.legacy_unit_target)
    return {
        "contract": BGM_INSTALL_CONTRACT_VERSION,
        "unit": {
            "source_sha256": source_hash,
            "installed": installed_hash is not None,
            "matches_source": installed_hash is not None and installed_hash == source_hash,
            "enabled": _systemctl_value(UNIT_NAME, "is-enabled", run),
            "active": _systemctl_value(UNIT_NAME, "is-active", run),
        },
        "legacy_unit": {
            "name": LEGACY_UNIT_NAME,
            "source_sha256": legacy_source_hash,
            "installed": legacy_installed_hash is not None,
            "matches_source": legacy_installed_hash is not None and legacy_installed_hash == legacy_source_hash,
            "enabled": _systemctl_value(LEGACY_UNIT_NAME, "is-enabled", run),
            "active": _systemctl_value(LEGACY_UNIT_NAME, "is-active", run),
        },
        "legacy_pulse_guard_executable": paths.legacy_pulse_guard.is_file() and os.access(paths.legacy_pulse_guard, os.X_OK),
        "runner_executable": paths.runner.is_file() and os.access(paths.runner, os.X_OK),
        "pulse_guard_executable": paths.pulse_guard.is_file() and os.access(paths.pulse_guard, os.X_OK),
        "env": {"owner": _env_owner_enum(paths.env_file)},
        "resolved_unit": _resolved_unit(paths, run),
    }


def print_config(paths: Paths) -> dict[str, object]:
    return {
        "contract": BGM_INSTALL_CONTRACT_VERSION,
        "unit_source": str(paths.unit_source),
        "unit_target": str(paths.unit_target),
        "legacy_unit_source": str(paths.legacy_unit_source),
        "legacy_unit_target": str(paths.legacy_unit_target),
        "legacy_pulse_guard": str(paths.legacy_pulse_guard),
        "runner": str(paths.runner),
        "pulse_guard": str(paths.pulse_guard),
        "env_file": str(paths.env_file),
        "env_key": OWNER_ENV_KEY,
        "owner_units": {"soren": SOREN_UNIT, "docich": DOCICH_UNIT},
        "mutations": {"--install --confirm-unit-placement": ["install unit file", "systemctl daemon-reload"]},
        "never_does": ["enable", "start", "restart", "stop", "disable", "edit .env", "touch PulseAudio"],
    }


def check_unit_source(paths: Paths) -> str:
    try:
        text = paths.unit_source.read_text(encoding="utf-8")
    except OSError:
        raise InstallRefused("unit source is missing") from None
    expected_start = "ExecStart=/home/ubuntu/docich/bin/docich-bgm-run"
    expected_pre = "ExecStartPre=/home/ubuntu/docich/bin/docich-bgm-wait-pulse"
    for needle in (
        expected_start,
        expected_pre,
        "Requires=user@1001.service",
        "After=user@1001.service",
        "SuccessExitStatus=75",
        "RestartPreventExitStatus=75 2",
        "Environment=PULSE_SERVER=unix:/run/user/1001/pulse/native",
    ):
        if needle not in text:
            raise InstallRefused(f"unit source lacks {needle}")
    for forbidden in ("pulseaudio --start", "autospawn = yes", "autospawn=yes"):
        if forbidden in text:
            raise InstallRefused(f"unit source contains {forbidden!r}")
    if not (paths.runner.is_file() and os.access(paths.runner, os.X_OK)):
        raise InstallRefused("runner is not executable")
    if not (paths.pulse_guard.is_file() and os.access(paths.pulse_guard, os.X_OK)):
        raise InstallRefused("pulse guard is not executable")
    return text


def install_unit(paths: Paths, *, confirm_unit_placement: bool, run: Runner = subprocess.run) -> dict[str, object]:
    if not confirm_unit_placement:
        raise InstallRefused("--install requires --confirm-unit-placement")
    text = check_unit_source(paths)
    source_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    target_hash = sha256_of(paths.unit_target)
    if target_hash is not None and target_hash != source_hash:
        raise InstallRefused("a different unit is already installed; refusing to overwrite")
    if target_hash != source_hash:
        done = _run(["sudo", "install", "-o", "root", "-g", "root", "-m", "0644", str(paths.unit_source), str(paths.unit_target)], run)
        if done is None or done.returncode != 0:
            raise InstallRefused("unit installation failed")
    done = _run(["sudo", "systemctl", "daemon-reload"], run)
    if done is None or done.returncode != 0:
        raise InstallRefused("systemctl daemon-reload failed")
    return {"installed": True, "matches_source": True, "daemon_reloaded": True}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="place or inspect docich-bgm.service without starting it")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--print-config", action="store_true")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--confirm-unit-placement", action="store_true")
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME, help=argparse.SUPPRESS)
    parser.add_argument("--unit-dir", type=Path, default=Path("/etc/systemd/system"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    paths = Paths(args.home, args.unit_dir)
    try:
        if args.print_config:
            print(json.dumps(print_config(paths), ensure_ascii=False, sort_keys=True))
            return 0
        if args.status:
            print(json.dumps(collect_status(paths), ensure_ascii=False, sort_keys=True))
            return 0
        if args.install:
            result = install_unit(paths, confirm_unit_placement=args.confirm_unit_placement)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0
    except InstallRefused as exc:
        print(f"docich-bgm-install: {exc}", file=sys.stderr)
        return 2
    parser.print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
