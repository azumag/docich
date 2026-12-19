"""Fail-closed playback fence for runtime-bound narration; never accepts runtime paths.

The fence binds one queued narration line to a single game-switch runtime
identity (``game``, ``runtime_id``, ``generation``, ``lease_id``) plus a short
wall-clock lifetime.  A line may only *start* while that runtime is still the
canonical active one and still live, so narration queued by a stopped or
superseded run can never be spoken after the corner moved on.

Every game that wants runtime-bound narration registers here with the file
that holds its live-run record inside ``<state_dir>/runtimes/<runtime_id>/``.
The canonical state file and the runtime directory layout are the same for all
of them, so one implementation covers them all.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

KEYS = ('game', 'runtime_id', 'generation', 'lease_id')

# The wall clock bounds when a queued line may *start*; see check().
MAX_LIFETIME_S = 120

RUNTIME_ID_PATTERN = re.compile(r'g[1-9][0-9]*-[a-f0-9]{6,32}')
LEASE_ID_PATTERN = re.compile(r'[A-Za-z0-9_-]{1,128}')

# Terminal phases of the TRPG session state machine.  A session that reached
# one of them has ended, so its narration must not be spoken.
TRPG_TERMINAL_PHASES = frozenset({'END', 'FAILED', 'TIMEOUT'})


def _hanjuku_live(run):
    if run.get('terminal_reason') or run.get('terminal_candidate') or run.get('playing') is not True:
        raise ValueError('terminal or inactive run')


def _trpg_live(run):
    state = run.get('state')
    phase = state.get('phase') if isinstance(state, dict) else None
    if not isinstance(phase, str) or not phase or phase in TRPG_TERMINAL_PHASES:
        raise ValueError('terminal or inactive run')


def _chart_live(run):
    pid = run.get('pid')
    if run.get('status') != 'active' or type(pid) is not int or pid < 1:
        raise ValueError('terminal or inactive run')
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        raise ValueError('terminal or inactive run') from None
    except PermissionError:
        pass


def _new_corner_live(corner_id):
    def check(run):
        if run.get('corner') != corner_id or run.get('status') != 'active':
            raise ValueError('terminal or inactive run')
    return check


# Keep this tuple in sync with new_corner_runtime.CORNER_SPECS. The helper is
# copied into the audio runtime as one standalone file, so it cannot import the
# registry here; tests compare the two lists in the repository.
NEW_CORNER_IDS = (
    'world-history',
    'research-paper',
    'engineering',
    'information_engineering',
    'electronics',
    'architecture',
    'meriken-economics',
    'meriken-business',
    'mega-infrastructure',
    'physics',
    'english',
    'international-politics',
    'geography-world',
    'math',
    'ai-civilization-observer',
)


# game -> (run record file name, liveness predicate)
GAMES = {
    'hanjuku-hero': ('hanjuku_run.json', _hanjuku_live),  # family: original-only
    'trpg-view': ('trpg_session.json', _trpg_live),
    'chart-659': ('chart_view_runtime.json', _chart_live),
}
GAMES.update({
    f'{corner_id}-view': ('new_corner_runtime.json', _new_corner_live(corner_id))
    for corner_id in NEW_CORNER_IDS
})


def validate(value, *, enforce_expiry=True):
    if not isinstance(value, dict) or set(value) != {*KEYS, 'expires_at'}:
        raise ValueError('invalid fence keys')
    if value['game'] not in GAMES:
        raise ValueError('unsupported game')
    if not isinstance(value['runtime_id'], str) or not RUNTIME_ID_PATTERN.fullmatch(value['runtime_id']):
        raise ValueError('invalid runtime id')
    if type(value['generation']) is not int or value['generation'] < 1:
        raise ValueError('invalid generation')
    if not isinstance(value['lease_id'], str) or not LEASE_ID_PATTERN.fullmatch(value['lease_id']):
        raise ValueError('invalid lease')
    expiry = value['expires_at']
    if type(expiry) not in (float, int) or not math.isfinite(expiry):
        raise ValueError('invalid lifetime')
    # The wall clock bounds when a queued line may *start*; see check().
    if enforce_expiry:
        now = time.time()
        if not now < expiry <= now + MAX_LIFETIME_S:
            raise ValueError('expired or excessive lifetime')
    return value


# Per-game byte cap on a run record.  Hanjuku records stay small, but a TRPG
# session embeds the reviewed scenario at top level and inside its state, so a
# valid session can exceed the generic 64 KiB budget (docich caps it at 2 MiB).
MAX_RECORD_BYTES = {
    'hanjuku-hero': 65536,  # family: original-only
    'trpg-view': 2 * 1024 * 1024,
}


def read(path, *, max_bytes=65536):
    if path.is_symlink() or path.stat().st_size > max_bytes:
        raise ValueError('unsafe record')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('invalid record')
    return value


def sidecar(target):
    path = Path(target)
    if path.suffix in ('.txt', '.playing'):
        path = path.with_suffix('')
    return Path(str(path) + '.runtime_fence.json')


def required(target):
    name = Path(target).name
    return (any(source in name for source in ('_hanjuku_commentary.', '_hanjuku:commentary.', '_trpg:', '_new-corner:', '_chart:chart-659.'))
            or sidecar(target).exists() or sidecar(target).is_symlink())


def active(canonical, value, *, enforce_expiry=True):
    validate(value, enforce_expiry=enforce_expiry)
    state = read(canonical)
    runtime = state.get('active')
    if state.get('phase') != 'ready' or not isinstance(runtime, dict):
        raise ValueError('not active')
    if any(type(runtime.get(key)) is not type(value[key]) or runtime.get(key) != value[key] for key in KEYS):
        raise ValueError('fence lost')
    root = canonical.parent / 'runtimes'
    directory = root / value['runtime_id']
    if root.is_symlink() or directory.is_symlink():
        raise ValueError('unsafe runtime')
    run_file, live = GAMES[value['game']]
    run = read(directory / run_file, max_bytes=MAX_RECORD_BYTES.get(value['game'], 65536))
    if any(type(run.get(key)) is not type(value[key]) or run.get(key) != value[key] for key in KEYS):
        raise ValueError('run identity lost')
    live(run)


def _switch_lock(canonical):
    path = canonical.parent / 'locks' / 'game-switch.lock'
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('unsafe lock')
    return path


# Two things must not cut a line that is already speaking (measured on
# production 2026-09-25, both producing mid-sentence cuts):
#  * a coordinator tick takes the exclusive switch lock for a moment (two
#    ~100ms bursts per minute from the FIFO and rotation timers), which made
#    this helper exit 75 while playback was in progress;
#  * wall-clock expiry, which is a start gate (check()) and not a kill switch.
# A failure that outlasts both budgets is a real transition or a lost run and
# still drops the player, so the fence stays fail-closed.
LOCK_BURST_S = 0.5
MONITOR_GRACE_S = 1.0


@contextlib.contextmanager
def locked(canonical, *, budget_s=0.0):
    path = _switch_lock(canonical)
    deadline = time.monotonic() + budget_s
    # Read-only existing lock: an absent canonical control plane fails closed.
    while True:
        stream = path.open('rb')
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            break
        except OSError:
            stream.close()
            if time.monotonic() >= deadline:
                raise
            time.sleep(.05)
    try:
        yield
    finally:
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def monitor(canonical, value):
    """Re-check liveness while the child speaks; one bad reading never cuts.

    Identity, phase and terminal state are still enforced, but only once they
    stay failed across the grace window. Expiry is deliberately not checked
    here: it already gated starting this line (check()).
    """
    deadline = time.monotonic() + MONITOR_GRACE_S
    while True:
        try:
            with locked(canonical, budget_s=LOCK_BURST_S):
                active(canonical, value, enforce_expiry=False)
            return
        except InterruptedError:
            raise
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(.2)


def check(canonical, target):
    if not required(target):
        return
    with locked(canonical):
        active(canonical, read(sidecar(target)))


def play(canonical, target, command):
    """Launch atomically with the fence; stop only this owned child on fence loss."""
    value = read(sidecar(target))
    # Shell playback wrappers may ignore TERM; our child must not inherit that.
    def interrupted(_signum, _frame):
        raise InterruptedError('playback interrupted')
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    child = None
    try:
        with locked(canonical):
            active(canonical, value)
            # Defer signals across Popen assignment so finally always knows
            # the child it owns, including interruption during process spawn.
            mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT})
            try:
                child = subprocess.Popen(command, start_new_session=True,
                                         preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, mask))
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        while child.poll() is None:
            time.sleep(.1)
            # Do not hold the switch lock while playback is in progress. A
            # transition or a lost/terminal run drops only this narration's
            # player, and only after the grace window: neither a brief
            # exclusive burst nor the wall-clock expiry cuts a line already
            # speaking (expiry gates starting it, see check()).
            monitor(canonical, value)
        return child.returncode
    finally:
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()


def main():
    try:
        operation = sys.argv[1]
        if operation == 'encode':
            value = validate(json.loads(sys.argv[2]))
            print(json.dumps(value, separators=(',', ':'), sort_keys=True))
            return 0
        canonical, target = Path(sys.argv[2]), sys.argv[3]
        if operation == 'check':
            check(canonical, target)
            return 0
        if operation == 'play' and sys.argv[4] == '--':
            return play(canonical, target, sys.argv[5:])
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        # Never echo narration, runtime identifiers, or arbitrary input.
        return 75
    return 75


if __name__ == '__main__':
    sys.exit(main())
