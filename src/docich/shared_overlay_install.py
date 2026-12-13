"""Place (never start) docich-shared-overlay.service, and report cutover preconditions.

ADR 0006 stage 3 / migration ledger PR 6b mirrors ``docich.stream_install``:
placing the unit is a separate, reviewed step from the owner-flag cutover, so
this tool does exactly one mutation and nothing else:

* ``--install --confirm-unit-placement``: copy the reviewed unit to
  ``/etc/systemd/system`` (root:root 0644) and ``systemctl daemon-reload``.
  It never runs ``enable``, ``start``, ``restart``, ``stop`` or ``disable``,
  never edits ``.env``, never touches Xvfb, the encoder, PulseAudio or the
  legacy ``soren-shared-overlay.service``. A different already-installed unit
  is never overwritten.
* ``--status`` and ``--print-config`` are read-only and print only enums,
  booleans, hashes and reachability — never environment values, URLs with
  credentials, or service output.

All external effects go through injectable callables so the tests need
neither root nor systemd.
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
import urllib.request
from typing import Callable, Mapping, Sequence

from .shared_overlay_owner import (
    DEFAULT_ENV_FILE,
    DOCICH_UNIT,
    OWNER_ENV_KEY,
    SOREN_UNIT,
    SharedOverlayOwnerError,
    normalize_owner,
    resolve_unit,
    systemctl_probe,
)

SHARED_OVERLAY_INSTALL_CONTRACT_VERSION = 1
UNIT_NAME = DOCICH_UNIT
LEGACY_UNIT_NAME = SOREN_UNIT
HEALTH_URL = "http://127.0.0.1:8092/healthz"
X11_SOCKET = Path("/tmp/.X11-unix/X99")
DEFAULT_HOME = Path("/home/ubuntu")
READONLY_SYSTEMCTL = frozenset({"is-enabled", "is-active", "show", "cat"})
# The only systemctl verbs this tool may ever send through sudo.
MUTATING_SYSTEMCTL = frozenset({"daemon-reload"})
Runner = Callable[..., "subprocess.CompletedProcess[str]"]
Fetch = Callable[[str, float], "tuple[bool, dict | None]"]


class InstallRefused(RuntimeError):
    """A precondition failed; nothing was changed."""


class Paths:
    def __init__(self, home: Path = DEFAULT_HOME, unit_dir: Path = Path("/etc/systemd/system")) -> None:
        self.home = Path(home)
        self.docich_root = self.home / "docich"
        self.soren_root = self.home / "soren"
        self.unit_source = self.docich_root / "deploy/docich-shared-overlay" / UNIT_NAME
        self.unit_target = Path(unit_dir) / UNIT_NAME
        self.runner = self.docich_root / "bin/docich-shared-overlay-run"
        self.env_file = Path(DEFAULT_ENV_FILE) if home == DEFAULT_HOME else self.soren_root / ".env"
        self.x11_socket = X11_SOCKET
        self.health_url = HEALTH_URL


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def sha256_of(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _run(argv: Sequence[str], run: Runner) -> "subprocess.CompletedProcess[str] | None":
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


def _env_owner_enum(env_file: Path) -> str:
    """The owner flag as an enum only; secret values are never read out."""
    try:
        raw = _dotenv_assignment(env_file)
    except OSError:
        return "unset"
    if raw is None:
        return "unset"
    try:
        return normalize_owner(raw) or "unset"
    except SharedOverlayOwnerError:
        return "invalid"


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


def _health(fetch: Fetch, url: str) -> dict:
    """``{"reachable": bool, "ready": bool}`` — never the response body."""
    try:
        ok, payload = fetch(url, 2.0)
    except Exception:
        return {"reachable": False, "ready": False}
    if not ok or not isinstance(payload, dict):
        return {"reachable": bool(ok), "ready": False}
    return {"reachable": True,
            "ready": payload.get("ready") is True}


def default_fetch(url: str, timeout: float) -> "tuple[bool, dict | None]":
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            import json as _json
            return True, _json.loads(response.read(8193).decode("utf-8"))
    except Exception:
        return False, None


def collect_status(paths: Paths, run: Runner = subprocess.run,
                   fetch: Fetch = default_fetch) -> dict[str, object]:
    """Read-only snapshot of the cutover preconditions. Enums/booleans only."""
    source_hash = sha256_of(paths.unit_source)
    installed_hash = sha256_of(paths.unit_target)
    probe = systemctl_probe(run)
    state = {
        "contract": SHARED_OVERLAY_INSTALL_CONTRACT_VERSION,
        "unit": {
            "source_sha256": source_hash,
            "installed": installed_hash is not None,
            "matches_source": installed_hash is not None and installed_hash == source_hash,
            "enabled": _systemctl_value(UNIT_NAME, "is-enabled", run),
            "active": _systemctl_value(UNIT_NAME, "is-active", run),
        },
        "legacy_unit": {
            "name": LEGACY_UNIT_NAME,
            "enabled": _systemctl_value(LEGACY_UNIT_NAME, "is-enabled", run),
            "active": _systemctl_value(LEGACY_UNIT_NAME, "is-active", run),
        },
        "runner_executable": _safe_is_file(paths.runner) and os.access(paths.runner, os.X_OK),
        "env": {"owner": _env_owner_enum(paths.env_file)},
        "resolved_unit": _resolved_unit(paths, run),
        "x11_display_socket": _safe_exists(paths.x11_socket),
        "healthz": _health(fetch, paths.health_url),
    }
    return state


def _resolved_unit(paths: Paths, run: Runner) -> str:
    """The unit ops tools would target; ``unresolved`` on owner errors."""
    try:
        return resolve_unit(environ={}, env_file=paths.env_file,
                            probe=systemctl_probe(run))
    except SharedOverlayOwnerError:
        return "unresolved"
    except Exception:
        return "unresolved"


def print_config(paths: Paths) -> dict[str, object]:
    return {
        "contract": SHARED_OVERLAY_INSTALL_CONTRACT_VERSION,
        "unit_source": str(paths.unit_source),
        "unit_target": str(paths.unit_target),
        "runner": str(paths.runner),
        "env_file": str(paths.env_file),
        "env_key": OWNER_ENV_KEY,
        "owner_units": {"soren": SOREN_UNIT, "docich": DOCICH_UNIT},
        "mutations": {
            "--install --confirm-unit-placement": [
                "install unit file (root:root 0644)", "systemctl daemon-reload"],
        },
        "never_does": ["enable", "start", "restart", "stop", "disable",
                       "edit .env", "touch Xvfb/X11", "touch the encoder, "
                       "PulseAudio or the legacy soren-shared-overlay.service"],
    }


def check_unit_source(paths: Paths) -> str:
    """The reviewed unit must be the shape the migration defines; returns its text."""
    try:
        text = paths.unit_source.read_text(encoding="utf-8")
    except OSError:
        raise InstallRefused("unit source is missing") from None
    for forbidden in ("EnvironmentFile", "ExecStartPre", "pulseaudio", "rtmp://"):
        if forbidden in text:
            raise InstallRefused(f"unit source contains {forbidden!r}")
    exec_start = re.search(r"^ExecStart=(\S+)\s*$", text, re.M)
    expected = DEFAULT_HOME / "docich/bin/docich-shared-overlay-run"
    if not exec_start or Path(exec_start.group(1)) != expected:
        raise InstallRefused("ExecStart is not the reviewed wrapper path")
    for needle in ("Restart=always", "SuccessExitStatus=75",
                   "RestartPreventExitStatus=75 2", "Type=simple"):
        if needle not in text:
            raise InstallRefused(f"unit source lacks {needle}")
    if not (_safe_is_file(paths.runner) and os.access(paths.runner, os.X_OK)):
        raise InstallRefused("the wrapper is not an executable file")
    return text


def install_unit(
    paths: Paths,
    *,
    confirm: bool,
    run: Runner = subprocess.run,
    sudo: Sequence[str] = ("sudo", "-n"),
    analyze: bool = True,
    require_default_home: bool = True,
) -> dict[str, object]:
    """``require_default_home=False`` exists for tests only; the CLI never sets it."""
    if not confirm:
        raise InstallRefused("--confirm-unit-placement is required")
    if require_default_home and paths.home != DEFAULT_HOME:
        raise InstallRefused("unexpected install root")
    check_unit_source(paths)
    source_hash = sha256_of(paths.unit_source)
    installed_hash = sha256_of(paths.unit_target)
    try:
        if paths.unit_target.is_symlink():
            raise InstallRefused("the installed unit path is a symlink")
    except OSError:
        pass
    if installed_hash == source_hash:
        return {"unit": "unchanged", "daemon_reload": False}
    if installed_hash is not None:
        raise InstallRefused(
            "a different docich-shared-overlay.service is already installed; "
            "inspect it first")
    if analyze:
        verify = _run(["systemd-analyze", "verify", str(paths.unit_source)], run)
        if verify is not None and verify.returncode != 0:
            raise InstallRefused("systemd-analyze verify rejected the unit")
    for argv in (
        [*sudo, "install", "-o", "root", "-g", "root", "-m", "0644",
         str(paths.unit_source), str(paths.unit_target)],
        [*sudo, "systemctl", "daemon-reload"],
    ):
        if argv[len(sudo)] == "systemctl" and argv[len(sudo) + 1] not in MUTATING_SYSTEMCTL:
            raise AssertionError(argv)
        done = _run(argv, run)
        if done is None or done.returncode != 0:
            raise InstallRefused(f"{argv[len(sudo)]} failed")
    if sha256_of(paths.unit_target) != source_hash:
        raise InstallRefused("the installed unit does not match the source after install")
    return {"unit": "installed", "daemon_reload": True,
            "enabled": False, "started": False}


def main(argv: Sequence[str] | None = None, *, paths: Paths | None = None,
         run: Runner = subprocess.run, fetch: Fetch = default_fetch,
         environ: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="docich.shared_overlay_install",
        description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true",
                       help="read-only snapshot of the cutover preconditions")
    group.add_argument("--print-config", action="store_true",
                       help="print paths, the owner mapping and mutations (read-only)")
    group.add_argument("--install", action="store_true",
                       help="place the unit file and daemon-reload (never start)")
    parser.add_argument("--confirm-unit-placement", action="store_true")
    args = parser.parse_args(argv)
    env = os.environ if environ is None else environ
    use = paths or Paths(
        home=Path(env.get("DOCICH_SHARED_OVERLAY_HOME") or DEFAULT_HOME),
        unit_dir=Path(env.get("DOCICH_SHARED_OVERLAY_UNIT_DIR") or "/etc/systemd/system"))
    sudo = tuple((env.get("DOCICH_SHARED_OVERLAY_SUDO") or "sudo -n").split())
    try:
        if args.status:
            result = collect_status(use, run, fetch)
        elif args.print_config:
            result = print_config(use)
        else:
            result = install_unit(use, confirm=args.confirm_unit_placement,
                                  run=run, sudo=sudo)
    except InstallRefused as exc:
        print(f"shared_overlay_install: refused: {exc}", file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
