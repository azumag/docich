"""Which systemd unit owns the shared overlay right now (ADR 0006 stage 3).

Two units can exist on the host while the migration is staged:

* ``soren-shared-overlay.service`` — the legacy soviet_now owner
  (``start_shared_overlay_service.sh``), still the production default,
* ``docich-shared-overlay.service`` — the docich-owned replacement whose
  runner exits ``75`` until ``DOCICH_SHARED_OVERLAY_OWNER=docich``.

``DOCICH_SHARED_OVERLAY_OWNER`` in the runtime ``.env`` is the authoritative
switch: ``docich`` selects the docich unit, ``soren`` (and the legacy alias
``soviet``) selects the soren unit, and an unset value falls back to probing
which unit is actually active before defaulting to ``soren``.  Any other
value is a configuration error and fails closed instead of guessing.

Only enums and unit names are produced here — no environment dump, no
secret values.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Callable, Mapping, Optional

OWNER_ENV_KEY = "DOCICH_SHARED_OVERLAY_OWNER"
SOREN_UNIT = "soren-shared-overlay.service"
DOCICH_UNIT = "docich-shared-overlay.service"
UNITS = (SOREN_UNIT, DOCICH_UNIT)
DEFAULT_ENV_FILE = Path("/home/ubuntu/soren/.env")


class SharedOverlayOwnerError(ValueError):
    """The owner flag or the observed unit state cannot be resolved safely."""


_PROBE = Callable[[str], "bool | None"]

_ASSIGNMENT = re.compile(
    r"^\s*(?:export\s+)?" + re.escape(OWNER_ENV_KEY) + r"=(.*?)\s*$"
)


def normalize_owner(value) -> Optional[str]:
    """``docich`` | ``soren`` | ``None`` (unset). Raises on any other value."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text == "docich":
        return "docich"
    if text in {"soren", "soviet"}:
        return "soren"
    raise SharedOverlayOwnerError(f"invalid {OWNER_ENV_KEY} value")


def owner_unit(owner: str) -> str:
    if owner == "docich":
        return DOCICH_UNIT
    if owner == "soren":
        return SOREN_UNIT
    raise SharedOverlayOwnerError(f"unknown shared overlay owner {owner!r}")


def _dotenv_owner(env_file) -> Optional[str]:
    """Last plain assignment of the owner key; ``None`` when absent/unreadable."""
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
        # An unreadable unit state is "unknown", never "active".
        return False


def resolve_unit(*, environ: Optional[Mapping[str, str]] = None,
                 env_file=None, probe: Optional[_PROBE] = None) -> str:
    """Target unit name for ops tools.

    Precedence: explicit environment value > ``.env`` value > the single
    active unit reported by ``probe`` > the ``soren`` default.  An explicit
    ``soren`` therefore wins over a still-running docich unit (rollback in
    progress), while an unset flag honors whichever unit is actually up.
    Both units active at once is a split-brain and fails closed.
    """
    env = os.environ if environ is None else environ
    owner = None
    if OWNER_ENV_KEY in env:
        owner = normalize_owner(env.get(OWNER_ENV_KEY))
    if owner is None and env_file is not None:
        owner = _dotenv_owner(env_file)
    if owner is None and probe is not None:
        active = [unit for unit in UNITS if _probe_active(probe, unit)]
        if len(active) > 1:
            raise SharedOverlayOwnerError(
                "both shared overlay units are active")
        if active:
            return active[0]
    return owner_unit(owner or "soren")


def systemctl_probe(run=None) -> _PROBE:
    """``probe(unit) -> bool`` backed by ``systemctl is-active --quiet``.

    Read-only; transport failures report ``False`` so resolution falls back
    to the configured owner instead of hanging on a dead bus.
    """
    import subprocess

    runner = subprocess.run if run is None else run

    def probe(unit: str) -> bool:
        try:
            done = runner(["systemctl", "is-active", "--quiet", unit],
                          capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return getattr(done, "returncode", 1) == 0

    return probe
