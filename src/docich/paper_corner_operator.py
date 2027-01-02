"""Owner-only fixed operations for the content-driven PAPER corner/runtime."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .adapters.program import PAPER_VIEW_NAME
from .config import ConfigError, load_global
from .paper_corner import PaperCornerError, trading_window_lock
from .paper_corner_manual import ManualPaperCornerManager
from .process_tree import descendant_pids, pidfd_process_running
from .tmux import Tmux, TmuxError

STARTUP_GRACE_SECONDS = 1.0
WORKER_STOP_TIMEOUT_S = 5.0
WORKER_STOP_POLL_S = 0.05
# The production gateway withholds child stdout/stderr.  Like the smoke-test
# helpers, reload therefore communicates its failure category only through a
# bounded numeric exit code.  These codes are fixed operational categories,
# never derived from runtime text, paths, process details or log content.
RELOAD_EXIT_CODES = {
    "disabled": 60,
    "existing_state_unverifiable": 61,
    "stop_state_unverifiable": 62,
    "previous_worker_still_running": 63,
    "window_create_failed": 64,
    "start_missing": 65,
    "new_state_unverifiable": 66,
    "startup_exited": 67,
}


class ReloadWorkerError(PaperCornerError):
    """PAPER reload failure carrying one fixed public exit category."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.reload_exit_code = RELOAD_EXIT_CODES[category]


# Diagnose-only mode deliberately communicates only a fixed category through
# the process exit code. The gateway withholds child stdout/stderr in production,
# so no game-switch detail, path, environment value or log body crosses the VM
# boundary. Keep these stable for the owner-only workflow mapping.
DIAG_EXIT_CODES = {
    "chromium_missing": 41,
    "xvfb_missing": 42,
    "ffplay_missing": 43,
    "xdotool_missing": 44,
    "dashboard_server_timeout": 45,
    "dashboard_window": 46,
    "ownership_mismatch": 47,
    "deadline": 48,
    "other_prepare_failure": 49,
    "not_prepare_failure": 50,
    "state_unreadable": 51,
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docich-paper-corner-operator")
    parser.add_argument("--config", metavar="PATH", required=True)
    parser.add_argument("--diagnose-only", action="store_true")
    parser.add_argument("--reload-worker", action="store_true")
    return parser


def _classify_prepare_failure(g) -> str:
    """Classify the latest PAPER prepare failure without returning raw detail."""
    try:
        data = json.loads((Path(g.state_dir) / "game_switch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return "state_unreadable"
    if not isinstance(data, dict):
        return "state_unreadable"
    last = data.get("last_result")
    if not isinstance(last, dict):
        return "not_prepare_failure"
    if last.get("error_code") != "prepare_failed" or last.get("to_game") != PAPER_VIEW_NAME:
        return "not_prepare_failure"
    detail = last.get("detail")
    if not isinstance(detail, str):
        return "other_prepare_failure"
    lowered = detail.lower()
    if "chromium" in lowered and ("見つかりません" in detail or "not found" in lowered):
        return "chromium_missing"
    if "xvfb" in lowered and ("見つかりません" in detail or "not found" in lowered):
        return "xvfb_missing"
    if "ffplay" in lowered and ("見つかりません" in detail or "not found" in lowered):
        return "ffplay_missing"
    if "xdotool" in lowered and ("見つかりません" in detail or "not found" in lowered):
        return "xdotool_missing"
    if "dashboard server" in lowered:
        return "dashboard_server_timeout"
    if "dashboard window" in lowered:
        return "dashboard_window"
    if "ownership" in lowered:
        return "ownership_mismatch"
    if "deadline" in lowered or "timeout" in lowered or "タイムアウト" in detail:
        return "deadline"
    return "other_prepare_failure"


def _diagnose(config_path: Path) -> int:
    g = load_global(_repo_root(), config_path)
    category = _classify_prepare_failure(g)
    return DIAG_EXIT_CODES[category]


def _recover_stale_manual_state(g) -> bool:
    """Recover only a provably stale manual state before a new owner start.

    A previous prepare failure can leave the manual state at ``starting`` even
    though the canonical game-switch transaction rolled back to the recorded
    previous game.  In that exact state it is safe to close the abandoned
    manual session without stopping/restarting anything.  Any ambiguous state
    remains fail-closed.
    """
    manager = ManualPaperCornerManager(g)
    state = manager._read_state()
    if state.get("status") not in ("starting", "active"):
        return False
    current = manager._active_game()
    previous = state.get("previous_game")
    if current == PAPER_VIEW_NAME:
        raise PaperCornerError("manual PAPER corner is already active")
    if current != previous:
        raise PaperCornerError("stale manual PAPER state cannot be safely recovered")
    state.update(
        status="completed",
        completed_at=time.time(),
        last_error=None,
        detail="stale manual start recovered before owner retry",
    )
    manager.save(state)
    return True


def _worker_process_running(pid: int) -> bool:
    """Tri-state pidfd liveness with the unknown direction failing closed."""
    running = pidfd_process_running(pid)
    if running is None:
        raise ReloadWorkerError("stop_state_unverifiable", "PAPER trading worker stop state cannot be verified")
    return running


def _wait_for_worker_processes(
    pids: list[int],
    *,
    timeout_s: float = WORKER_STOP_TIMEOUT_S,
    clock=time.monotonic,
    sleep_fn=time.sleep,
) -> None:
    """Wait until every captured process in the replaced pane tree is dead.

    ``tmux kill-window`` returns after the window is removed, not after every
    process in that pane has finished closing its ledger and network sockets.
    Starting the replacement on timing alone can therefore overlap two workers
    or make the replacement exit during startup.  The pidfd check is required
    rather than optional: if the platform cannot prove death, the reload must
    stop before creating a duplicate worker.
    """
    deadline = clock() + max(0.0, timeout_s)
    while True:
        remaining = [pid for pid in pids if _worker_process_running(pid)]
        if not remaining:
            return
        if clock() >= deadline:
            raise ReloadWorkerError("previous_worker_still_running", "previous PAPER trading worker did not stop")
        sleep_fn(WORKER_STOP_POLL_S)


def reload_worker(config_path: Path, *, tmux: Tmux | None = None, sleep=time.sleep) -> dict[str, object]:
    """Restart the PAPER trading worker under the shared window lifecycle lock."""
    g = load_global(_repo_root(), config_path)
    if not getattr(g.trading, "paper_worker_enabled", False):
        raise ReloadWorkerError("disabled", "PAPER trading worker is disabled")
    lock_entered = False
    try:
        with trading_window_lock(g):
            lock_entered = True
            return _reload_worker_unlocked(g, tmux=tmux, sleep=sleep)
    except Exception as exc:
        if lock_entered or isinstance(exc, ReloadWorkerError):
            raise
        # The fixed exit-code contract is the only production-visible reload
        # diagnostic.  A lock-path/permission failure happens before any tmux
        # state can be trusted, so it belongs to the same fail-closed category
        # as an unverifiable existing worker rather than the legacy generic 2.
        raise ReloadWorkerError(
            "existing_state_unverifiable",
            "PAPER trading worker state cannot be verified",
        ) from exc


def _reload_worker_unlocked(g, *, tmux: Tmux | None = None, sleep=time.sleep) -> dict[str, object]:
    """Restart only the PAPER trading worker so it imports the reviewed main.

    The worker is paper-only and all balances/positions live in the persistent
    SQLite ledger/state directory, not the process.  No game, stream, radio,
    display, broker credential, or live-order path is touched here.
    """
    tm = tmux if tmux is not None else Tmux()
    tm.ensure_session()
    try:
        trading_refs = [ref for ref in tm.window_refs_checked() if ref.name == "trading"]
    except Exception as exc:
        raise ReloadWorkerError(
            "existing_state_unverifiable",
            "existing PAPER trading worker state cannot be verified",
        ) from exc
    existed = bool(trading_refs)
    if existed:
        try:
            old_states = [
                pane
                for ref in trading_refs
                for pane in tm.pane_states_for_window_checked(ref.window_id)
            ]
        except Exception as exc:
            # Do not destroy the only existing worker when even its replacement
            # ordering cannot be verified.  A failed probe is operational noise;
            # killing first would turn it into an avoidable worker outage.
            raise ReloadWorkerError(
                "existing_state_unverifiable",
                "existing PAPER trading worker state cannot be verified",
            ) from exc
        root_pids = [pane.pid for pane in old_states if type(getattr(pane, "pid", None)) is int]
        # tmux starts the window command through a shell.  Depending on shell
        # exec optimisation, the pane leader can therefore exit while the
        # Python worker child is still closing its ledger/network sockets.
        # Snapshot the whole pre-kill descendant tree; waiting only for the
        # pane leader would recreate the overlap this reload is meant to avoid.
        old_pids = list(dict.fromkeys([*root_pids, *descendant_pids(root_pids)]))
        # Prove the death-check mechanism before the destructive operation;
        # after the window is gone there is no safe rollback if pidfds are
        # unavailable.  The result itself is irrelevant here because even an
        # already-dead pane is harmless to wait on.
        for pid in old_pids:
            _worker_process_running(pid)
        # tmux names are not unique: once two ``trading`` windows exist, every
        # name-targeted pane/kill operation fails as ambiguous and an unchecked
        # legacy kill can silently leave both workers behind.  Address each
        # enumerated stable window ID instead, then re-list before creating the
        # replacement.  Individual kill errors are intentionally ignored here
        # (the window may have exited naturally); the exact post-kill ID set is
        # the safety gate.
        old_window_ids = {ref.window_id for ref in trading_refs}
        for ref in trading_refs:
            tm.kill_window_id(ref.window_id)
        try:
            remaining_ids = {ref.window_id for ref in tm.window_refs_checked()}
        except Exception as exc:
            raise ReloadWorkerError(
                "stop_state_unverifiable",
                "PAPER trading worker stop state cannot be verified",
            ) from exc
        if old_window_ids & remaining_ids:
            raise ReloadWorkerError(
                "stop_state_unverifiable",
                "PAPER trading worker stop state cannot be verified",
            )
        _wait_for_worker_processes(old_pids)

    bin_path = str(Path(g.repo_root) / "bin" / "docich")
    try:
        created_window_id = tm.new_window_checked(
            "trading",
            [bin_path, "--config", str(g.config_path), "run", "trading"],
        )
    except TmuxError as exc:
        raise ReloadWorkerError("window_create_failed", "PAPER trading worker window could not be created") from exc
    sleep(STARTUP_GRACE_SECONDS)
    try:
        new_refs = [ref for ref in tm.window_refs_checked() if ref.name == "trading"]
    except Exception as exc:
        raise ReloadWorkerError("new_state_unverifiable", "PAPER trading worker state cannot be verified") from exc
    if not new_refs:
        raise ReloadWorkerError("start_missing", "PAPER trading worker did not start")
    if len(new_refs) != 1 or new_refs[0].window_id != created_window_id:
        # A concurrent corner start or an uncleared stale window must not be
        # mistaken for the process this reload created.  The creation command
        # returns a stable tmux ID precisely so this check stays exact.
        raise ReloadWorkerError("new_state_unverifiable", "PAPER trading worker state cannot be verified")
    try:
        states = tm.pane_states_for_window_checked(created_window_id)
    except Exception as exc:
        raise ReloadWorkerError("new_state_unverifiable", "PAPER trading worker state cannot be verified") from exc
    if not states or any(getattr(pane, "dead", True) for pane in states):
        raise ReloadWorkerError("startup_exited", "PAPER trading worker exited during startup")
    return {"status": "reloaded" if existed else "started", "worker": "trading"}


def launch(config_path: Path) -> dict[str, object]:
    g = load_global(_repo_root(), config_path)
    recovered = _recover_stale_manual_state(g)
    log_dir = Path(g.state_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(log_dir, 0o700)
    operation_id = f"paper-manual-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    log_path = log_dir / f"{operation_id}.log"
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    argv = [
        sys.executable,
        "-m",
        "docich.paper_corner_manual",
        "--config",
        str(g.config_path),
        "start",
    ]
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(Path(g.repo_root).parent),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(Path(g.repo_root) / "src"),
    }
    try:
        with os.fdopen(fd, "ab", closefd=True) as log:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=str(g.repo_root),
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        time.sleep(STARTUP_GRACE_SECONDS)
        if proc.poll() is not None:
            raise PaperCornerError("PAPER manual runner exited during startup")
    except Exception:
        # Preserve the private 0600 log when startup fails.  The owner-only VM
        # gateway intentionally withholds production exec output, so deleting
        # this file would also delete the only evidence needed for diagnosis.
        # The path/content are never emitted to Actions by this operator.
        raise
    return {
        "status": "started",
        "operation_id": operation_id,
        "recovered_stale_state": recovered,
        "pid": proc.pid,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config_path = Path(args.config)
        if args.diagnose_only and args.reload_worker:
            raise PaperCornerError("exactly one PAPER operation is required")
        if args.diagnose_only:
            return _diagnose(config_path)
        if args.reload_worker:
            result = reload_worker(config_path)
        else:
            result = launch(config_path)
    except PaperCornerError as exc:
        print(f"docich: エラー: {exc}", file=sys.stderr)
        return getattr(exc, "reload_exit_code", 2)
    except (ConfigError, OSError, ValueError) as exc:
        print(f"docich: エラー: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
