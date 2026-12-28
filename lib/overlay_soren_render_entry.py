"""Broadcast entry point for the unified Soren overlay renderer.

This module is intentionally tiny and lives under ``lib/overlay_`` so the
machine-row preservation adapter deploys with the broadcast UI.  Corner stats
and text are already canonical-loaded by ``status_dashboard`` itself; this
entry point only installs adapters that still wrap the dashboard output.
"""
from __future__ import annotations

import os
import sys

CHECKOUT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _runtime_root() -> str:
    for name in ("SOREN_ROOT", "ELOOP_LIB_DIR"):
        value = os.environ.get(name)
        if value and os.path.isdir(value):
            return os.path.abspath(value)
    return os.getcwd()


def _append_import_root(path: str) -> None:
    if path not in sys.path:
        sys.path.append(path)


def _promote_import_root(path: str) -> None:
    while path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)


RUNTIME_ROOT = _runtime_root()
_append_import_root(CHECKOUT_ROOT)
_promote_import_root(RUNTIME_ROOT)

from lib.overlay_machine_rows import install_machine_row_preservation
from lib import soren_overlay_render


def main() -> int:
    try:
        import status_dashboard
    except Exception:
        # The renderer has its own fail-open fallback when the dashboard cannot
        # be imported; a bad operator env var must not take down OPS HTML too.
        status_dashboard = None
    if status_dashboard is not None:
        install_machine_row_preservation(status_dashboard)
    return soren_overlay_render.main([sys.argv[0], *sys.argv[1:]])


if __name__ == '__main__':
    raise SystemExit(main())
