"""Resolve which unit owns the common fallback BGM service (ADR 0006 PR 17).

``DOCICH_BGM_OWNER`` is the staged ownership flag. ``soren`` (and the legacy
alias ``soviet``) select ``soren-bgm.service``; ``docich`` selects
``docich-bgm.service``. An unset owner defaults to ``soren`` so existing
operations do not change before the explicit cutover.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Callable, Mapping, Optional

OWNER_ENV_KEY = "DOCICH_BGM_OWNER"
SOREN_UNIT = "soren-bgm.service"
DOCICH_UNIT = "docich-bgm.service"
UNITS = (SOREN_UNIT, DOCICH_UNIT)
DEFAULT_ENV_FILE = Path("/home/ubuntu/soren/.env")


class BgmOwnerError(ValueError):
    """The BGM owner flag or observed unit state cannot be resolved safely."""


_PROBE = Callable[[str], "bool | None"]
_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?" + re.escape(OWNER_ENV_KEY) + r"=(.*?)\s*$")


def normalize_owner(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text == "docich":
        return "docich"
    if text in {"soren", "soviet"}:
        return "soren"
    raise BgmOwnerError(f"invalid {OWNER_ENV_KEY} value")


def owner_unit(owner: str) -> str:
    if owner == "docich":
        return DOCICH_UNIT
    if owner == "soren":
        return SOREN_UNIT
    raise BgmOwnerError(f"unknown bgm owner {owner!r}")


def _dotenv_owner(env_file) -> Optional[str]:
    try:
        lines = Path(env_file).read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    value = None
    for line in lines:
        match = _ASSIGNMENT.match(line)
        if match:
            value = match.group(1)
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
    return normalize_owner(value) if value is not None else None


def _probe_active(probe: _PROBE, unit: str) -> bool:
    try:
        return probe(unit) is True
    except Exception:
        return False


def resolve_unit(*, environ: Optional[Mapping[str, str]] = None, env_file=None, probe: Optional[_PROBE] = None) -> str:
    """Resolve the ops target unit without ever exposing environment values.

    Precedence: explicit environment > runtime .env > the single active unit
    reported by probe > safe legacy default ``soren``. Both units active is a
    split-brain and fails closed.
    """
    env = os.environ if environ is None else environ
    owner = normalize_owner(env.get(OWNER_ENV_KEY)) if OWNER_ENV_KEY in env else None
    if owner is None and env_file is not None:
        owner = _dotenv_owner(env_file)
    if owner is None and probe is not None:
        active = [unit for unit in UNITS if _probe_active(probe, unit)]
        if len(active) > 1:
            raise BgmOwnerError("both bgm units are active")
        if active:
            return active[0]
    return owner_unit(owner or "soren")


def systemctl_probe(run=None) -> _PROBE:
    import subprocess

    runner = subprocess.run if run is None else run

    def probe(unit: str) -> bool:
        try:
            done = runner(["systemctl", "is-active", "--quiet", unit], capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return getattr(done, "returncode", 1) == 0

    return probe


def main(argv=None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="resolve the active BGM owner unit")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--print-owner", action="store_true")
    args = parser.parse_args(argv)
    try:
        unit = resolve_unit(env_file=args.env_file, probe=systemctl_probe())
    except BgmOwnerError:
        return 2
    if args.print_owner:
        print("docich" if unit == DOCICH_UNIT else "soren")
    else:
        print(unit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
