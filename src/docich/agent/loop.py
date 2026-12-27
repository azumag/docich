"""Observe -> brain -> act loop (architecture.md §6)."""
from __future__ import annotations

import signal
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import brains
from . import telemetry as telemetry_mod
from ..hanjuku_family import ORIGINAL, is_hanjuku, is_original
from ..adapters import make_adapter
from ..config import GlobalConfig, load_game
from .fence import (
    AgentFence,
    FenceLost,
    active_fence,
    check_fence,
    read_canonical,
    resolve_fence,
    shared_section,
)


def _check_loop_fence(fence: AgentFence, state_dir) -> None:
    check_fence(fence, active_fence(state_dir))


def _flush_telemetry(tel, *, force: bool = False) -> None:
    # Telemetry is observation-side: a failed state write must never stop gameplay.
    try:
        tel.flush(force=force)
    except OSError as exc:
        print(f"[agent] 警告: telemetry の書き出しに失敗しました: {exc}", flush=True)


def _timed_observe(adapter, tel):
    start = tel.now()
    try:
        return adapter.observe()
    finally:
        tel.add_time("observe_s", start)
        tel.count("observes")


def _describe_action(action) -> str:
    kind = getattr(action, "type", "")
    if kind == "text":
        return f"key:{getattr(action, 'text', '')}"
    if kind == "key":
        return "key:" + "+".join(str(k) for k in getattr(action, "keys", []) or [])
    if kind == "special":
        return f"special:{getattr(action, 'key', '')}"
    if kind == "pad":
        return "pad:" + "+".join(str(b) for b in getattr(action, "buttons", []) or [])
    if kind == "wait":
        return f"wait:{int(getattr(action, 'ms', 0))}ms"
    return kind or "action"


def _write_action_log(state_dir, game_name: str, lines) -> None:
    """Append bounded action-log lines for the broadcast overlay feed.

    Observation-side only: a write failure must never stop gameplay.  The file
    is kept to a bounded tail so a long corner cannot grow it without limit.
    """
    if state_dir is None or not lines:
        return
    try:
        path = Path(state_dir) / str(game_name) / "action_log.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for line in lines:
                fh.write(str(line) + "\n")
        try:
            content = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        if len(content) > 200:
            path.write_text("\n".join(content[-200:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def _run_iteration(adapter, brain, interval_ms: int, *, fence=None, state_dir=None,
                   telemetry=None, game_name: str | None = None) -> int:
    """Run a single observe -> decide -> act cycle, returning the action count.

    When a fence is bound, the canonical state is resolved first: a worker
    matching canonical active runs the cycle with the per-step fence checks
    (observe and each non-wait action execute under the shared game-switch
    lock); a worker matching only the not-yet-active candidate/previous awaits
    activation without observing or acting; anything else raises terminal
    FenceLost.  Brain inference and wait actions stay outside the shared lock.
    FenceLost must not be swallowed by the caller's catch-log-continue policy.
    All other exceptions raised by observe()/decide()/act() propagate to the
    caller (run_agent), which owns the catch-log-continue policy so a single bad
    cycle never kills the loop.
    """
    tel = telemetry if telemetry is not None else telemetry_mod.DISABLED
    tel.count("cycles")
    if fence is not None:
        if resolve_fence(fence, read_canonical(state_dir)) != "run":
            tel.count("awaits")
            time.sleep(max(interval_ms, 0) / 1000)
            return 0

        lock_start = tel.now()

        def _observe():
            # Re-check only after the shared lock is held so a coordinator
            # transition cannot begin between the fence check and observation.
            tel.add_time("fence_lock_s", lock_start)
            _check_loop_fence(fence, state_dir)
            return _timed_observe(adapter, tel)

        obs = shared_section(state_dir, _observe)
    else:
        obs = _timed_observe(adapter, tel)

    # #1469: durably publish the Hanjuku logic generation this agent executed,
    # so the corner can prove both observers share one generation before it
    # takes a new-policy-dependent teardown.  Observation-side only: a
    # publication failure must not stop gameplay.  It is not free either: the
    # corner reads that missing record as absent *evidence* ('partial', #2180),
    # not as a legacy runtime, and holds the new-policy stall teardown until the
    # publication lands.
    # Non-Hanjuku observations carry no published runtime (the trampoline is a
    # no-op), but the call site stays for every game, as before.
    from ..hanjuku_family import hotload
    publish_start = tel.now()
    try:
        hotload(game_name if is_hanjuku(game_name) else ORIGINAL).publish_observation(
            obs, 'agent')
    except Exception as exc:
        tel.count("hotload_publish_failures")
        print(f"[agent] 警告: Hanjuku logic generation を公開できませんでした: {exc}", flush=True)
    finally:
        tel.add_time("hotload_publish_s", publish_start)

    decide_start = tel.now()
    acts = brain.decide(obs)
    tel.add_time("decide_s", decide_start)
    tel.count("decides")
    # This opt-in is deliberately limited to the stateful NetHack brain.
    # Other brains retain their existing observation/action protocol.
    guarded = isinstance(brain, brains.NethackPolicyBrain)
    completed = 0
    sent_actions: list[str] = []
    act_start = tel.now()
    cycle_finished = False
    try:
        if fence is not None:
            _check_loop_fence(fence, state_dir)

        for action in acts:
            if action.type == "wait":
                time.sleep(max(action.ms, 0) / 1000)
                tel.count("waits")
                completed += 1
                continue

            tel.count("acts")

            def _act(single=action):
                # Fresh capture, context check, send and acknowledgement share
                # the lease lock. No sidecar/LLM runs between check and send.
                if fence is not None:
                    _check_loop_fence(fence, state_dir)
                if guarded:
                    fresh = adapter.observe()
                    if fence is not None:
                        _check_loop_fence(fence, state_dir)
                    canonical = read_canonical(state_dir) if state_dir is not None else None
                    if not brain.validate_action(single, fresh, canonical=canonical):
                        return False
                adapter.act(single)
                sent_actions.append(_describe_action(single))
                if guarded:
                    brain.action_sent(single)
                return True

            # An unfenced CLI invocation with a state_dir still needs the
            # same lock for the save-boundary ownership check.
            locked_send = fence is not None or (guarded and state_dir is not None)
            sent = shared_section(state_dir, _act) if locked_send else _act()
            completed += int(sent)
        tel.count("actions_completed", completed)
        cycle_finished = True
        return completed
    finally:
        log_lines = [
            f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {desc}"
            for desc in sent_actions
        ]
        if cycle_finished or sent_actions:
            logged_count = completed if cycle_finished else len(sent_actions)
            log_lines.append(f"--- {logged_count} 件のアクションを実行 ---")
            _write_action_log(state_dir, game_name or "agent", log_lines)
        tel.add_time("act_s", act_start)
        if guarded:
            # Includes fresh rejection, observe/act errors and terminal fence
            # loss. None of those creates an unsent pending/blocked move.
            brain.discard_action_plan()


def _maybe_periodic_savestate(game, adapter, clock) -> None:
    """Save the emulator state every ``periodic_savestate_s`` (opt-in).

    A run that never saves loses everything since launch when the corner
    restarts: g1163 recovered only the state captured at 23:14 after nine
    hours of play (2026-11-10). Games without the lifecycle key are untouched.
    """
    lifecycle = getattr(game, 'lifecycle', None)
    interval = getattr(lifecycle, 'periodic_savestate_s', None)
    if type(interval) is not int or interval <= 0:
        return
    now = time.monotonic()
    if clock['last'] and now - clock['last'] < interval:
        return
    clock['last'] = now
    port = getattr(adapter, '_network_port', None)
    if port is None:
        return
    try:
        from . import netcmd  # noqa: F401  (kept local for the adapter path)
    except Exception:
        pass
    try:
        from ..netcmd import send_ra_cmd
        send_ra_cmd('SAVE_STATE', port=port(), wait_reply_s=.2)
    except Exception as exc:                      # never break the play loop
        print(f"[agent] 警告: periodical savestate に失敗しました: {exc}", flush=True)


def run_agent(
    g: GlobalConfig,
    name: str,
    *,
    runtime_id: str | None = None,
    generation: int | None = None,
    lease_id: str | None = None,
) -> None:
    game = load_game(g, name)
    fence = None
    if runtime_id is not None or generation is not None or lease_id is not None:
        if runtime_id is None or generation is None or lease_id is None:
            raise ValueError(
                "runtime_id / generation / lease_id はすべて指定してください"
            )
        fence = AgentFence(
            game=name, runtime_id=runtime_id, generation=generation, lease_id=lease_id
        )
    adapter = make_adapter(g, game, fence=fence)
    interval_ms = game.agent.interval_ms or g.agent.default_interval_ms
    brain = brains.build_brain(g, game)
    # #2832 Stage 1: opt-in via DOCICH_AGENT_TELEMETRY (default off, no-op).
    tel = telemetry_mod.AgentTelemetry.from_env(g.state_dir, name, game.agent.brain)
    # Adapter/brain code below the loop (ffmpeg capture, brain subprocess) is
    # counted through the process-local binding added in #3287.
    telemetry_mod.set_active(tel)
    # #4228: the run is the primary prediction owner. A fenced Hanjuku agent
    # starts one best-effort ticker whose identity is this exact runtime, so a
    # corner observe loop that never starts (or stops before its first tick)
    # cannot leave the viewers without a wager. The common timer still adopts
    # the canonical runtime as a fallback.
    if (fence is not None and is_original(game.name)
            and isinstance(fence.lease_id, str) and fence.lease_id):
        try:
            # Original corner only: speedrun has no owner prediction ticker.
            from ..hanjuku_predictions import start_owner_ticker  # family: original-only
            start_owner_ticker(g, {
                'game': fence.game,
                'runtime_id': fence.runtime_id,
                'generation': fence.generation,
                'lease_id': fence.lease_id,
            })
        except Exception as exc:
            print(f"[agent] 警告: Hanjuku 予想 ticker を開始できませんでした: {exc}", flush=True)

    # tmux/systemd termination otherwise uses Python's default SIGTERM/SIGHUP
    # behavior, which exits without running finally blocks.  Convert those two
    # shutdown signals into SystemExit on the main thread so the adapter can
    # release held browser keys and kill bounded xdotool streams before the
    # process disappears.  Non-main-thread embedding keeps the caller's signal
    # policy unchanged because Python signal handlers are process-global.
    previous_signal_handlers = {}
    signals_installed = threading.current_thread() is threading.main_thread()

    def _raise_system_exit(signum, _frame):
        raise SystemExit(128 + signum)

    if signals_installed:
        for signum in (signal.SIGTERM, signal.SIGHUP):
            previous_signal_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, _raise_system_exit)

    save_clock = {'last': 0.0}
    try:
        while True:
            t0 = time.monotonic()
            effective_interval = interval_ms
            try:
                n = _run_iteration(adapter, brain, interval_ms, fence=fence, state_dir=g.state_dir,
                                   telemetry=tel, game_name=name)
                next_interval = getattr(brain, "observation_interval_ms", None)
                if type(next_interval) is int and 200 <= next_interval <= 1500:
                    effective_interval = next_interval
                print(
                    f"[agent] {game.name}: {n} 件のアクションを実行しました (brain={game.agent.brain})",
                    flush=True,
                )
            except FenceLost as exc:
                # Terminal: this worker's activation is gone.  Exit with the
                # distinct code instead of re-entering the supervise restart loop.
                print(f"[agent] fence を失いました。終了します: {exc.detail}", flush=True)
                _flush_telemetry(tel, force=True)
                raise
            except Exception as exc:
                # observe/act/brain のいずれの例外もここで一括して握りつぶし、次のイテレーションへ進む。
                print(f"[agent] 警告: {game.name} のループでエラーが発生しました: {exc}", flush=True)

            _maybe_periodic_savestate(game, adapter, save_clock)
            _flush_telemetry(tel)
            elapsed_s = time.monotonic() - t0
            remaining_s = max(effective_interval / 1000 - elapsed_s, 0)
            time.sleep(remaining_s)

    finally:
        # Input cleanup precedes brain shutdown: a browser adapter can have
        # live background key streams even when the brain is only a subprocess
        # wrapper.  Both hooks are best-effort so one broken cleanup cannot
        # leave the other owned resource running.
        cleanup = getattr(adapter, "cleanup", None)
        if callable(cleanup):
            try:
                cleanup()
            except Exception as exc:
                print(f"[agent] 警告: adapter cleanup に失敗しました: {exc}", flush=True)
        close = getattr(brain, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        if signals_installed:
            for signum, previous in previous_signal_handlers.items():
                signal.signal(signum, previous)
