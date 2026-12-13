#!/usr/bin/env python3
"""Restart only the active Hanjuku gameplay agent in its owned runtime window.

This is a narrow production operation: it does not change canonical game
state, the RetroArch game window, the stream layout, or the corner schedule.
The generation-owned adapter performs the bounded stop and recreates the same
agent window with the currently deployed ``run agent`` code, which is how
``brains.py`` / ``loop.py`` changes reach the live corner without touching
the game, the presenter, or the encoder.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time

ROOT = Path("/home/ubuntu/docich")
CONFIG = ROOT / "config/docich.soren-live.toml"
# The production host also runs the stream stack, so the restarted
# window can take longer than 30s to appear under load (2026-11-30
# deploy e8ddc462: the agent was live on v1676 minutes later, but the
# 30s window had already failed the step). Verify for a minute.
VERIFY_SECONDS = 60.0
VERIFY_INTERVAL_SECONDS = 0.5


class RestartRefused(RuntimeError):
    pass


def _agent_alive(adapter, deadline: float, cancel) -> bool:
    """Liveness of the agent window only; the game window is not consulted."""
    probe = getattr(adapter, "agent_alive", None)
    if callable(probe):
        return probe(deadline, cancel)
    target = adapter._agent_window_target()
    if not adapter.tmux.window_target_exists(target):
        return False
    adapter._verify_window_ownership(target, "agent")
    states = adapter.tmux.pane_states_checked(target)
    return not any(pane.dead for pane in states)



def _last_state(adapter) -> str:
    """Best-effort shape of the failed restart without leaking identifiers."""
    target = getattr(adapter, "_agent_window_target", None)
    try:
        target = target() if callable(target) else None
    except Exception:
        return "unknown"
    if not target:
        return "no_target"
    exists = getattr(getattr(adapter, "tmux", None), "window_target_exists", None)
    try:
        return "window_exists" if exists and exists(target) else "window_missing"
    except Exception:
        return "unknown"


def restart_adapter(adapter, *, now=time.monotonic, sleep=time.sleep,
                    verify_seconds=VERIFY_SECONDS,
                    verify_interval=VERIFY_INTERVAL_SECONDS,
                    alive=_agent_alive):
    """Gracefully recycle one already-bound Hanjuku adapter agent."""
    initial_alive = bool(alive(adapter, now() + 5.0, None))

    adapter.stop_agent(now() + 12.0, None)
    adapter.start_agent(now() + 20.0, None)

    deadline = now() + verify_seconds
    while now() < deadline:
        if alive(adapter, min(deadline, now() + 5.0), None):
            return {
                "status": "completed",
                "previous_alive": initial_alive,
                "agent_alive": True,
            }
        sleep(min(verify_interval, max(0.0, deadline - now())))
    # Keep the distinction the operator needs: a window that never appeared is
    # a different failure from one that appeared and immediately died.
    raise RestartRefused("agent_not_live_after_restart:" + _last_state(adapter))


def _active_adapter(*, root=ROOT, config=CONFIG):
    root = Path(root)
    if Path.cwd().resolve() != root.resolve():
        raise RestartRefused("fixed_production_root_required")

    sys.path.insert(0, str(root / "src"))
    from docich.adapters import make_coordinator_adapter
    from docich.config import load_global
    from docich.game_switch import GameSwitchStore, RuntimeSpec
    from docich.hanjuku_family import is_hanjuku

    g = load_global(root, config)
    canonical, _needs_write = GameSwitchStore(g.state_dir).canonical.load()
    if canonical.get("phase") != "ready":
        return None, "canonical_not_ready"
    active = canonical.get("active")
    if not isinstance(active, dict) or not is_hanjuku(active.get("game")):
        return None, "hanjuku_not_active"

    spec = RuntimeSpec.from_runtime(g.state_dir, active)
    adapter = make_coordinator_adapter(g, spec)
    if not getattr(adapter, "agent_enabled", False):
        return None, "hanjuku_agent_disabled"
    return adapter, None


def main() -> int:
    adapter, reason = _active_adapter()
    if adapter is None:
        print(json.dumps({"status": "noop", "reason": reason}, sort_keys=True))
        return 0
    result = restart_adapter(adapter)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RestartRefused as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}, sort_keys=True))
        raise SystemExit(1) from None
    except Exception:
        # Keep runtime identifiers, paths, host details and credentials out of
        # workflow output. The operation is fail-closed and diagnostics remain
        # available through the existing private VM/evidence paths.
        print(json.dumps({"status": "failed", "reason": "unexpected_failure"}, sort_keys=True))
        raise SystemExit(1) from None
