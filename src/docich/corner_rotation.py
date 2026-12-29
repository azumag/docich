"""Durable 24/N corner selection, independent of corner execution adapters."""
from __future__ import annotations

import argparse
from copy import deepcopy
from contextlib import contextmanager, nullcontext
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import uuid

from .corner_occupancy import TERMINAL_OUTCOMES, append_terminal_observation, parse_timestamp
from .corner_ownership import PrestartCancelled
from .corner_catalog import (
    DURATION_CLASSES,
    MAX_PREDICTION_HANDOFF_SECONDS,
    MAX_PREDICTION_HOLD_WAIT_MINUTES,
    RETIRED_ADAPTERS,
    RETIRED_CORNER_IDS,
    configured_interval_seconds,
    configured_post_corner_gap_seconds,
    cooldown_seconds,
    load_catalog,
    prediction_handoff_seconds,
    prediction_hold_wait_seconds,
    rotation_enabled,
    schedule_mode,
)
from . import corner_notice, corner_timetable, corner_tuning
from .corner_adapters import (
    make_corner_adapter,
    CornerExecutionCoordinator,
    CornerExecutionError,
    RetiredCornerObserver,
)
from .game_switch import TERMINAL_RECEIPT_STATUSES, atomic_write_json
from .hanjuku_family import ORIGINAL, is_hanjuku, is_original, module

DAY = 86400.0
MANUAL_CAPTURE_PROFILE_TTL = 60.0
STOP_REQUEST_DIR = "corner-stop-requests"
# Durable rotation ledger file name inside ``state_dir``. Adapters that must
# re-read the release record of their own failed owner import this constant
# instead of duplicating the path (#2352).
LEDGER_FILE = "corner_rotation.json"
BUSY = {"waiting", "starting", "active", "restoring", "preparing", "recovery_required", "failed"}
# A slot runs inside the tick that selected it, so ``last_seen_at`` cannot move
# while a corner owns the lock. A restart after a corner longer than DAY would
# then look like downtime and quarantine a slot that never stopped. The slot
# writes this bounded record while it runs: a restart within
# HEARTBEAT_FRESH_S resumes, an older record still falls into the quarantine.
HEARTBEAT_FILE = "corner_rotation_heartbeat.json"
HEARTBEAT_SCHEMA = 1
HEARTBEAT_INTERVAL_S = 30.0
HEARTBEAT_FRESH_S = 180.0
# The advance notice is spoken once for a slot that just ended; a corner end
# older than this (a restart, or an improvement lane that ran long) is not
# "just now" and stays silent on the audio queue.
NOTICE_SPEAK_WINDOW_S = 1800.0
NOTICE_SPOKEN_STATUSES = frozenset({"completed", "interrupted", "expired"})
# A ledger can sit in ``waiting`` with a healthy-looking reason long after its
# slot was due when a post-corner job never reaches a terminal record
# (#4333). ``save`` stamps ``reason_since`` when the persisted reason changes;
# a wait that is BOTH this far past ``next_due_at`` and unchanged for this
# long is reported as overdue by diagnostics and the WebUI overlay.
OVERDUE_WAIT_WARN_S = 600.0
# Prediction holds are bounded by design: a contested 48-game prediction may
# legitimately hold the due corner for the configured hold window. The generic
# ten-minute wedge probe therefore uses the maximum configured bound plus the
# normal grace for those two reasons; other waits keep #4333's short threshold.
PREDICTION_HOLD_OVERDUE_WARN_S = MAX_PREDICTION_HOLD_WAIT_MINUTES * 60.0 + OVERDUE_WAIT_WARN_S
PREDICTION_HANDOFF_OVERDUE_WARN_S = MAX_PREDICTION_HANDOFF_SECONDS + OVERDUE_WAIT_WARN_S
TERMINAL = {"idle", "completed", "interrupted", "expired"}
# ``stop_manual`` writes a durable stop marker only after observing a live
# (starting/active/restoring) owner, so a marker whose target state file now
# reads a terminal status can never be consumed by the run it named. Left in
# place it would instantly stop the next run on the same file (#4226).
STOP_REQUEST_TERMINAL_STATUSES = TERMINAL | {"failed"}
STOP_REQUEST_SWEEP_LIMIT = 64


def _corner_has_game(corner, game):
    """True when a catalog row owns ``game`` directly or as a nested subgame."""

    if corner.game == game:
        return True
    if corner.adapter in {"text_game", "kenbun"}:
        return game in corner.games
    return False


# Fixed latch taxonomy (#986). The exception text is never persisted: provider
# or config output can carry credentials or generated content. Diagnostics and
# operators only ever see one of these categories. Keep in sync with
# ops/vm_actions/collect_diagnostics.py ROTATION_ERROR_KINDS (regression-tested).
ERROR_KINDS = frozenset({
    "adapter-state",
    "adapter-timestamp",
    "catalog-mismatch",
    "execution-error",
    "execution-unverified",
    "invalid-state",
    "unexpected",
})

# One corner's failed start/end must not stop every other corner (#2187). A
# failure whose own terminal evidence cannot be proven is still released as
# soon as the *shared* program slot is provably free of that request: the
# reservation is settled, the failed use stays in the rolling cooldown, and a
# fixed anomaly row records what happened. Only an unprovable shared slot keeps
# the fail-closed latch, because then no corner can start safely.
LEDGER_ERROR_KINDS = frozenset({
    "adapter-state",
    "adapter-timestamp",
    "catalog-mismatch",
    "invalid-state",
})
FAILED_CORNER_LIMIT = 16
TIMETABLE_SKIP_LIMIT = 32
TIMETABLE_SKIP_REASONS = frozenset({
    "not-eligible", "reserved-manual", "reused-after-freeze",
})
# The per-corner record that keeps one released failure from blocking the
# rotation even after the bounded audit list rolls over.
RELEASED_CORNER_LIMIT = 32
RELEASED_REASON = "failed-corner-slot-released"
# Fixed resolutions for the `failed_corners` ledger rows; diagnostics projects
# only these values (ops/vm_actions/collect_diagnostics.py).
FAILED_CORNER_RESOLUTIONS = frozenset({"released", "released-unverified", "recovery-required"})
FAILED_CORNER_REASONS = frozenset({
    RELEASED_REASON,
    "execution-or-state-unverified",
    # The plane was reclaimed from an already finished corner whose own game
    # could not be restored; the rotation continues, the base game is recorded
    # as not restored so it stays fixable (#2187).
    "base-game-unrestored",
    "restore-recovery-exhausted",
    # A Hanjuku run latched its terminal reason but the corner process that
    # must tear it down stopped updating its state file: nobody owns the
    # teardown (#3599). Detection only -- the fences, leases and the hotload
    # generation gate belong to the absent owner, so the timer must not adopt
    # the teardown itself.
    "terminal-owner-absent",
    # Written by the fixed owner-only stale-owner release operation (#3682):
    # the release evidence had left every durable record and the operator
    # re-created it after re-proving the shared slot.
    "stale-owner-admin-released",
})
# A corner state file is rewritten every ~2 s while its manager is alive and
# the hotload grace plus teardown paths are bounded near a minute, so a file
# this old while a terminal run is still 'active' means the owner is gone,
# not merely slow (the observed gap in #3599 was ~30 min).
TERMINAL_OWNER_STALE_SECONDS = 300.0

# A failed corner *end* can leave the corner's own game on screen, so the
# shared slot is not free and releasing the reservation would abandon the
# background game. The reviewed, bounded restore replay is then run by the
# timer itself, but only within this budget: a permanently failing restore
# retries a few times with backoff and then keeps the latch for the operator
# (#2187, owner decision 2026-10-14).
AUTO_RESTORE_ATTEMPT_LIMIT = 3
AUTO_RESTORE_BACKOFF_SECONDS = (300.0, 900.0, 2700.0)
# A latched reservation whose corner owner never reached a terminal state is
# the raise-case twin of the post-crash resume: the latch itself proves the
# executing tick already left ``execute()``, so no process can still be
# driving that owner, and the corner's own resumable state machine may be
# re-entered through the normal tick instead of losing the slot. The budget
# mirrors the restore replay: a corner that deterministically raises retries
# a few times with backoff and then keeps the latch for the operator.
AUTO_RESUME_ATTEMPT_LIMIT = 3
AUTO_RESUME_BACKOFF_SECONDS = (300.0, 900.0, 2700.0)
AUTO_RESUME_OWNER_STATUSES = frozenset({"waiting", "starting", "active", "restoring", "preparing"})
AUTO_RESTORE_STATUSES = frozenset({"succeeded", "queued", "failed", "noop", "interrupted",
                                   "completed", "unknown", "none"})
# Fixed detail codes a reviewed restore replay can report back. ``last_status``
# alone cannot tell an unproven replay (``restore-failure-unproven``) apart
# from a non-candidate (``not-a-restore-failure``), which is exactly the
# difference between "keep waiting" and "this path can never settle" (#2479).
# Only these values are recorded; a free-text detail is stored as ``unknown``.
# Keep in sync with ops/vm_actions/collect_diagnostics.py.
AUTO_RESTORE_DETAILS = frozenset({
    "not-a-restore-failure",
    "restore-failure-unproven",
    "restore-recovery-record-unproven",
    "restore-prepared-source-unproven",
    "restore-recovery-landing-unproven",
    "restore-replay-source-unproven",
    "restore-recovery-unproven",
    "already released by rotation",
    "bounded restore replay already terminal failed",
    "terminal restore already failed; not replayed",
    "terminal restore landing is not confirmed",
    "terminal restore proof refused",
    "terminal Hanjuku release was not confirmed",
    "canonical stateの照合待ちです",
    "canonicalと切替cleanupの完了を待っています",
    "restoreのlockまたは証跡照合待ちです",
    "同じrestore requestの受付待ちです",
    "同じrestore requestの完了を待っています",
    "restore再実行のreceiptとcleanupの照合待ちです",
    "restore再実行のlockまたは証跡照合待ちです",
    "restore終端とcleanupを確認してinterruptedとして確定しました",
    "期限切れ後もgame switchが処理中のため終端を待ちます",
})
# Fixed reasons a bounded restore replay was skipped without spending an
# attempt (#6029, PR #6032). The durable ``auto_restore_skip`` record carries
# the ``reason``; the diagnostics projection mirrors this set.
AUTO_RESTORE_SKIP_REASONS = frozenset({"plane_phase_parked"})
# Fixed outcomes of the released-owner settle the adapter answers each tick
# (#2479): ``released-owner-unretired`` alone cannot tell a deferred
# retirement (proved, retried next tick) apart from an owner no hook can
# ever retire. Keep in sync with ops/vm_actions/collect_diagnostics.py.
RELEASED_SETTLE_OUTCOMES = frozenset({"retired", "deferred", "unretirable"})
# A failed switch may park the shared game-switch plane itself in a terminal
# failure (for example a failed candidate that cannot be cleaned while the
# base singleton is busy). The timer retries the reviewed coordinator recovery
# inside this budget; only stable terminal phases are touched, so an in-flight
# switch is never raced. Exhaustion keeps the latch for the operator.
AUTO_PLANE_RECOVERY_ATTEMPT_LIMIT = 3
AUTO_PLANE_RECOVERY_BACKOFF_SECONDS = (300.0, 900.0, 1800.0)
AUTO_PLANE_RECOVERY_TIMEOUT_S = 120.0
AUTO_PLANE_RECOVERY_PHASES = frozenset({"failed", "recovery_required"})


class RotationError(RuntimeError):
    """A fail-closed rotation failure carrying a fixed, persistable category."""

    kind = "invalid-state"

    def __init__(self, message, *, kind=None, reason_code=None):
        super().__init__(message)
        if kind is not None and kind in ERROR_KINDS:
            self.kind = kind
        self.reason_code = reason_code


def _error_kind(exc):
    """Map a latch cause to a fixed category; never return exception text.

    Note the asymmetry is deliberate and load-bearing: a coding bug defined
    *outside* ``docich.*`` (``TypeError``/``ValueError`` and friends) stays
    ``unexpected``, while every corner-side failure -- whether it is
    ``NethackCornerError`` or a bare ``RetroCornerError`` (soren91) -- means
    the reviewed execution itself failed and reads ``execution-error`` (#998).
    """
    kind = getattr(exc, "kind", None)
    if isinstance(kind, str) and kind in ERROR_KINDS:
        return kind
    # Corner-side failures (retro/nethack/paper/soren91 errors) all mean the
    # execution itself failed; everything else -- a coding bug such as a
    # TypeError, an OS error, a provider crash -- stays "unexpected" (#986).
    if isinstance(exc, CornerExecutionError) or (
        (type(exc).__module__ or "").startswith("docich.")
    ):
        return "execution-error"
    return "unexpected"


def finite_positive_seconds(value):
    """True for a real positive finite interval, never bool/None/NaN/corrupt."""

    return (type(value) in (int, float) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def timestamp(value):
    if isinstance(value, str):
        parsed = dt.datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise RotationError("timestamp requires timezone")
        value = parsed.timestamp()
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise RotationError("invalid timestamp")
    return float(value)


def _stop_request_path(g, state_path):
    return Path(g.state_dir) / STOP_REQUEST_DIR / Path(state_path).name


def rotation_stop_requested(g, state_path):
    path = _stop_request_path(g, state_path)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return True
    return isinstance(data, dict) and data.get("state_file") == Path(state_path).name


def clear_rotation_stop_request(g, state_path):
    path = _stop_request_path(g, state_path)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        # A stale marker is fail-closed and will be retried by the next owner.
        return False
    return True


def failure_followup_corner(state):
    """The corner whose abnormal terminal outcome makes another corner due now."""

    result = state.get("last_result")
    if (isinstance(result, dict)
            and result.get("status") in {"interrupted", "expired", "unverified", "failed"}
            and isinstance(result.get("corner"), str)):
        return result["corner"]
    return None


def failure_followup_due(state) -> bool:
    """Whether the last corner outcome makes the next distinct corner due now."""

    return failure_followup_corner(state) is not None


def _without_corners(corners, *excluded):
    blocked = {corner for corner in excluded if isinstance(corner, str)}
    return [corner for corner in corners if corner not in blocked]


def failure_retry_exclusion(state, eligible):
    """Avoid an instant same-corner retry when a distinct follow-up exists."""

    failed = failure_followup_corner(state)
    if failed is not None and any(corner != failed for corner in eligible):
        return failed
    return None


def overdue_wait(state, now, *, warn_after=OVERDUE_WAIT_WARN_S):
    """Overdue-wait probe for read-only projections of the ledger (#4333).

    A wait is overdue when it is BOTH at least ``warn_after`` seconds past
    ``next_due_at`` and still on the same ``reason`` it held ``warn_after``
    seconds ago. Normal waits change reason or dispatch before both hold.
    Returns ``{"overdue_sec", "reason_age_sec"}`` when overdue, else ``None``.
    ``reason_since`` is stamped by ``CornerRotationManager.save`` — a ledger
    written before it existed cannot prove the reason's age and reports
    ``None`` until the next save stamps it.
    """
    if not isinstance(state, dict) or state.get("status") != "waiting":
        return None
    if not isinstance(state.get("reason"), str) or not state["reason"]:
        return None
    try:
        due = timestamp(state.get("next_due_at"))
        since = timestamp(state.get("reason_since"))
    except (RotationError, ValueError, OverflowError, OSError):
        return None
    threshold = warn_after
    if state["reason"] == "prediction-hold":
        threshold = max(threshold, PREDICTION_HOLD_OVERDUE_WARN_S)
    elif state["reason"] == "prediction-handoff":
        threshold = max(threshold, PREDICTION_HANDOFF_OVERDUE_WARN_S)
    overdue = now - due
    age = now - since
    if overdue < threshold or age < threshold:
        return None
    return {"overdue_sec": int(overdue), "reason_age_sec": int(age)}


class CornerRotationManager:
    def __init__(self, g, *, clock=time.time, sleep=time.sleep, seed=None,
                 catalog=None, adapter_factory=make_corner_adapter, executor=None,
                 prediction_guard=None, prediction_state=None, speech=None,
                 timetable_sender=None):
        self.g, self.clock = g, clock
        self.catalog = tuple(load_catalog(g) if catalog is None else catalog)
        self.corners_by_id = {c.id: c for c in self.catalog}
        self.adapters = {c.id: adapter_factory(g, c) for c in self.catalog}
        self.executor = executor or CornerExecutionCoordinator(g, clock=clock, sleep=sleep)
        self.seed = seed
        # Dispatch policy and rolling cooldown are configuration, not state:
        # flipping schedule_mode must not rewrite the durable ledger.
        self.schedule_mode = schedule_mode(g)
        self.cooldown_seconds = cooldown_seconds(g)
        # Fixed interval-mode cadence, or None for the 24h/N target.
        self.configured_interval = configured_interval_seconds(g)
        base_gaps = {
            duration_class: configured_post_corner_gap_seconds(g, duration_class)
            for duration_class in DURATION_CLASSES
        }
        self._tuning = corner_tuning.read(g)
        gap_overrides = {
            duration_class: minutes * 60.0
            for duration_class, minutes in self._tuning["gaps"].items()
        }
        self.explicit_post_corner_gap_seconds = {
            duration_class: (gap_overrides[duration_class]
                             if duration_class in gap_overrides
                             else base_gaps[duration_class])
            for duration_class in DURATION_CLASSES
        }
        self.prediction_hold_wait_seconds = prediction_hold_wait_seconds(g)
        self.prediction_handoff_seconds = prediction_handoff_seconds(g)
        self.path = Path(g.state_dir) / LEDGER_FILE
        self.lock_path = Path(g.state_dir) / "locks/corner-rotation.lock"
        # Bounded probe: an in-flight Soren prediction holds the corner
        # boundary, so the announced start time cannot be promised.
        # ``prediction_guard`` is the legacy bool injector; ``prediction_state``
        # returns the richer snapshot (in_flight + remaining_games + worker).
        self._prediction_guard = prediction_guard
        self._prediction_state = prediction_state
        # Delivery is injected so tests never touch the shared audio queue.
        self._speech = speech
        # Chat delivery is likewise injected in tests. Production resolves the
        # ordinary outbound queue lazily so importing this module has no VM dependency.
        self._timetable_sender = timetable_sender
        # The wait reason most recently seen in this ledger (set by ``load``,
        # advanced by ``save``). ``save`` compares the state's reason against
        # it to keep ``reason_since`` at the moment the reason first appeared.
        self._saved_reason = None
        self._occupancy_logged = set()

    def _boost_for(self, corner_id, at):
        boost = self._tuning.get("boosts", {}).get(corner_id)
        if isinstance(boost, dict) and (
                boost.get("until") is None or boost.get("until", 0) > at):
            return boost
        return None

    def _cooldown_for(self, corner_id, at):
        boost = self._boost_for(corner_id, at)
        factor = float(boost.get("cooldown_factor", 1.0)) if boost else 1.0
        return max(0.0, self.cooldown_seconds * factor)

    def _active_boost_ids(self, at):
        return [
            corner for corner in self._tuning.get("boosts", {})
            if self._boost_for(corner, at) is not None
        ]

    @contextmanager
    def locked(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.lock_path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def save(self, state):
        """Persist the ledger, stamping when the current wait reason began.

        ``reason`` alone cannot separate a healthy wait from a wedge: the same
        literals also appear during normal drains. ``reason_since`` lets
        diagnostics and the overlay age one unchanged reason past
        ``next_due_at`` (#4333).
        """
        reason = state.get("reason")
        since = state.get("reason_since")
        if reason is None:
            state["reason_since"] = None
        elif (reason != self._saved_reason
                or type(since) not in (int, float) or not math.isfinite(since)):
            state["reason_since"] = timestamp(self.clock())
        self._saved_reason = reason
        atomic_write_json(self.path, state)

    @property
    def heartbeat_path(self):
        return Path(self.g.state_dir) / HEARTBEAT_FILE

    def _write_heartbeat(self, pending):
        """Best-effort liveness record for the slot this process is running."""
        try:
            atomic_write_json(self.heartbeat_path, {
                "schema": HEARTBEAT_SCHEMA,
                "corner": pending.get("corner"),
                "request_id": pending.get("request_id"),
                "pid": os.getpid(),
                "at": self.clock(),
            })
        except Exception:
            return

    @contextmanager
    def _slot_heartbeat(self, pending):
        """Keep proving this process is alive while the slot blocks.

        The ledger itself cannot be refreshed here: its lock is held by this
        same tick. A separate bounded record is enough to tell a parked slot
        from downtime when the next tick starts after a restart.
        """
        stop = threading.Event()
        self._write_heartbeat(pending)

        def beat():
            while not stop.wait(HEARTBEAT_INTERVAL_S):
                self._write_heartbeat(pending)
                # The rotation lock is ours for the whole slot, so no other tick
                # may restore a broadcast yield that vanished mid-corner
                # (2026-12-24 21:13: PiP gone and Soren BGM on air for 13 min).
                self._reconcile_broadcast_yield({"pending": pending})

        thread = threading.Thread(target=beat, name="corner-rotation-heartbeat",
                                  daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=5.0)
            try:
                self.heartbeat_path.unlink()
            except OSError:
                pass

    def _heartbeat_proves_parked_slot(self, state, now):
        """True when this ledger's pending slot was alive just before the gap.

        Only a fresh heartbeat for the exact pending request counts, so a
        real stop longer than the freshness window still quarantines.
        """
        if state.get("status") != "running":
            return False
        pending = state.get("pending")
        if not isinstance(pending, dict):
            return False
        try:
            data = json.loads(self.heartbeat_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return False
        if not isinstance(data, dict) or data.get("schema") != HEARTBEAT_SCHEMA:
            return False
        if data.get("corner") != pending.get("corner"):
            return False
        if data.get("request_id") != pending.get("request_id"):
            return False
        at = data.get("at")
        if type(at) not in (int, float) or isinstance(at, bool):
            return False
        age = now - float(at)
        return 0 <= age <= HEARTBEAT_FRESH_S

    def _last_proven_alive_at(self, state):
        """Newest timestamp this ledger itself wrote, or ``None``.

        ``last_seen_at`` cannot move while one tick owns a slot longer than
        the quarantine window, so a gap measured from it alone cannot tell a
        dead rotation from a live one that was simply busy. The same live
        process leaves fresh durable rows when the slot resolves
        (``last_result``, history entries, a re-anchored ``last_slot_at``,
        reservation timestamps), so the honest "last seen alive" signal is
        the newest of them. Every field is written by this code with
        ``self.clock()``; a process that stayed dead writes nothing new, so
        genuine downtime and forward clock jumps still quarantine.
        """
        stamps = [state.get("last_seen_at"), state.get("last_slot_at")]
        result = state.get("last_result")
        if isinstance(result, dict):
            stamps.append(result.get("at"))
        history = state.get("history")
        if isinstance(history, list):
            stamps.extend(
                row.get("at") for row in history if isinstance(row, dict)
            )
        for key in ("pending", "manual_pending"):
            reservation = state.get(key)
            if isinstance(reservation, dict):
                stamps.append(reservation.get("selected_at"))
        proven = []
        for value in stamps:
            try:
                proven.append(timestamp(value))
            except Exception:
                continue
        return max(proven) if proven else None


    def _nested_parent_by_subgame(self):
        """Map nested and pre-parent identity names to their parent row."""

        parents = {}
        for corner in getattr(self, "catalog", ()):
            if corner.adapter not in {"text_game", "kenbun"}:
                continue
            for game in corner.games:
                parents[game] = corner
                if corner.adapter == "kenbun" and game.endswith("-view"):
                    # Individual new-corner catalog rows used the bare topic id
                    # (for example geography-world) while the durable pin is the
                    # concrete view name. Accept that old identity only during
                    # migration; new requests still carry the exact nested game.
                    parents[game.removesuffix("-view")] = corner
        return parents

    @staticmethod
    def _nested_pin_for_identity(parent, identity):
        if identity in parent.games:
            return identity
        if parent.adapter == "kenbun" and isinstance(identity, str):
            view = f"{identity}-view"
            if view in parent.games:
                return view
        return None

    def _migrate_nested_identity(self, state):
        """Upgrade pre-parent individual CLI corner identities in memory.

        Production once had one catalog row per CLI game.  A config deploy can
        land while one of those rows is selected, queued, or present only in
        cooldown/release audit state.  Keep that exact in-flight subgame as a
        pin under the new parent instead of discarding the owner or making the
        retry randomly choose another game.  The original name is retained in
        the optional ``game`` field; ``corner`` becomes the catalog identity.
        """

        parents = self._nested_parent_by_subgame()
        if not parents or not isinstance(state, dict):
            return state

        def migrate_obj(value):
            if not isinstance(value, dict):
                return value
            parent = parents.get(value.get("corner"))
            if parent is None:
                return value
            old = value["corner"]
            if value.get("game") not in (None, old):
                return value
            pin = self._nested_pin_for_identity(parent, old)
            if pin is None:
                return value
            migrated = dict(value)
            migrated["corner"] = parent.id
            migrated["game"] = pin
            return migrated

        for key in (
            "pending", "manual_pending", "queued_manual", "last_result",
            "auto_restore", "auto_plane_recovery", "last_restoring_drive",
            "auto_restore_skip",
        ):
            if key in state:
                state[key] = migrate_obj(state[key])
        for key in ("history", "failed_corners"):
            rows = state.get(key)
            if isinstance(rows, list):
                state[key] = [migrate_obj(row) for row in rows]
        for key in ("released_requests", "released_settle_outcomes"):
            rows = state.get(key)
            if not isinstance(rows, dict):
                continue
            migrated = {}
            for corner, row in rows.items():
                parent = parents.get(corner)
                target = parent.id if parent is not None else corner
                if target in migrated:
                    old_at = migrated[target].get("at", 0) if isinstance(migrated[target], dict) else 0
                    new_at = row.get("at", 0) if isinstance(row, dict) else 0
                    if new_at < old_at:
                        continue
                migrated[target] = row
            state[key] = migrated
        known = state.get("known_corners")
        if isinstance(known, dict):
            for old in parents:
                # The current parent adapter observes the same concrete retro
                # state. Keeping the removed individual row as a second retired
                # observer would double-count one owner and miss release rows
                # that were migrated to the parent key.
                known.pop(old, None)
        return state

    def _validate_request_game_owner(self, request):
        """Fail closed when an optional pinned game escapes its catalog row."""

        game = request.get("game")
        if game is None:
            return
        row = next((c for c in self.catalog if c.id == request.get("corner")), None)
        if row is not None and not _corner_has_game(row, game):
            raise RotationError("request game does not belong to its corner")

    def _initial_known_corners(self):
        """Seed the migration ledger from pre-catalog corner state files.

        A catalog can be edited before the first unified state is written. In
        that case the current rows alone cannot identify an old active corner
        or an unfinished improvement job. Keep the legacy state visible as a
        retired observer until it reaches a terminal, released state.
        """
        known = {
            corner.id: {
                "id": corner.id,
                "adapter": corner.adapter,
                "game": corner.game,
                **({"games": list(corner.games)} if corner.adapter in {"text_game", "kenbun"} else {}),
            }
            for corner in self.catalog
        }
        current_by_game = {corner.game: corner for corner in self.catalog}
        for corner in self.catalog:
            if corner.adapter in {"text_game", "kenbun"}:
                current_by_game.update((game, corner) for game in corner.games)
        legacy = (
            ("retro_corner.json", "game", None),
            ("paper_corner.json", "paper", ("paper", "paper-view")),
            ("paper_corner_manual.json", "paper", ("paper", "paper-view")),
            ("soren91_corner.json", "meriken", ("meriken", "soren91")),
            ("nethack_corner.json", "nethack", ("nethack", "nethack")),
            # Retired chart-659: preserve old state visibility for the
            # compatibility observer after the catalog row is removed.
            ("chart_corner_659_runtime.json", "chart", ("chart-659", "chart-659")),
        )
        for filename, adapter, fixed_identity in legacy:
            path = Path(self.g.state_dir) / filename
            if not path.exists():
                continue
            try:
                raw = json.loads(path.read_text())
            except (OSError, ValueError):
                # A file that cannot be read cannot seed a trustworthy
                # observer: the retired observer reads the same file and
                # would only fail closed on every later tick. Skipping it
                # here lets the migration finish; the durable stop-marker
                # sweep stays fail-closed on a target it cannot read (#4226).
                continue
            if not isinstance(raw, dict):
                continue
            if fixed_identity is not None:
                corner_id, game = fixed_identity
                known.setdefault(corner_id, {"id": corner_id, "adapter": adapter, "game": game})
                continue
            game = raw.get("game")
            if not isinstance(game, str) or not game:
                continue
            current = current_by_game.get(game)
            if current is not None:
                known.setdefault(current.id, {
                    "id": current.id,
                    "adapter": current.adapter,
                    "game": current.game,
                })
            else:
                known.setdefault(game, {"id": game, "adapter": adapter, "game": game})
        return known

    def load(self, now):
        """Load the ledger and remember the reason it last persisted."""
        state = self._load(now)
        self._saved_reason = state.get("reason")
        return state

    def _load(self, now):
        if not self.path.exists():
            if any(raw.get("rotation_request_id") for adapter in self.adapters.values()
                   for raw in adapter.observations()):
                raise RotationError("rotation ledger missing; explicit recovery required")
            state = dict(schema_version=1, seed=str(self.seed if self.seed is not None else secrets.token_hex(32)),
                         slot=0, last_seen_at=now, next_due_at=now, last_slot_at=None,
                         history=[], pending=None, status="ready", migration="legacy-imported",
                         known_corners=self._initial_known_corners())
            # Import rolling history even for disabled/removed entries. Never
            # reset cooldown because catalog ordering or eligibility changed.
            old = Path(self.g.state_dir) / "retro_corner.json"
            if old.exists():
                legacy = json.loads(old.read_text())
                if not isinstance(legacy, dict):
                    raise RotationError("legacy state requires explicit recovery")
                if legacy.get("schema_version") != 1:
                    # A file left by a run that already ended, carrying no
                    # rotation payload, has nothing to migrate: the dead
                    # owner can never finish and no cooldown history exists
                    # to import (#4226). A live or unproven owner -- or a
                    # rotation payload in an unknown shape -- still requires
                    # an explicit recovery.
                    if (legacy.get("rotation")
                            or legacy.get("status") not in STOP_REQUEST_TERMINAL_STATUSES):
                        raise RotationError("legacy state requires explicit recovery")
                    return state
                rotation = legacy.get("rotation", {})
                if not isinstance(rotation, dict):
                    raise RotationError("invalid legacy rotation")
                if rotation.get("pending") or legacy.get("status") in BUSY:
                    raise RotationError("finish legacy pending execution before migration")
                for item in rotation.get("selection_history", []):
                    game = item["game"]
                    corner_id = next((c.id for c in self.catalog if c.game == game), None)
                    parent = self._nested_parent_by_subgame().get(game)
                    if corner_id is None and parent is not None:
                        corner_id = parent.id
                    if corner_id is None:
                        corner_id = game
                    row = dict(corner=corner_id, at=timestamp(item["selected_at"]), source="legacy")
                    if corner_id != game:
                        row["game"] = game
                    state["history"].append(row)
                if rotation.get("next_due_at"):
                    state["next_due_at"] = max(now, timestamp(rotation["next_due_at"]))
            return state
        state = json.loads(self.path.read_text())
        if not isinstance(state, dict) or state.get("schema_version") != 1:
            raise RotationError("unsupported rotation state; explicit recovery required")
        if (not isinstance(state.get("seed"), str) or not state["seed"]
                or type(state.get("slot")) is not int or state["slot"] < 0
                or not isinstance(state.get("history"), list)
                or state.get("status") not in {"ready", "waiting", "running", "recovery_required"}):
            raise RotationError("invalid rotation state")
        state = self._migrate_nested_identity(state)
        if state.get("timetable") is not None:
            try:
                state["timetable"] = corner_timetable.validate_ledger(state["timetable"])
            except (TypeError, ValueError) as exc:
                raise RotationError("invalid rotation timetable") from exc
        state = self._retire_removed_corner_requests(state, now)
        known = state.get("known_corners")
        if known is not None:
            if not isinstance(known, dict):
                raise RotationError("invalid known corner ledger")
            for record in known.values():
                if (not isinstance(record, dict)
                        or not isinstance(record.get("id"), str)
                        or record.get("adapter") not in RetiredCornerObserver.STATE_FILES
                        or not isinstance(record.get("game"), str)):
                    raise RotationError("invalid known corner identity")
        if (state.get("status") == "running"
                and state.get("pending") is None
                and state.get("manual_pending") is None):
            raise RotationError("running state missing request owner")
        for key in ("next_due_at", "last_seen_at"):
            timestamp(state[key])
        if state.get("last_slot_at") is not None:
            timestamp(state["last_slot_at"])
        for row in state["history"]:
            if not isinstance(row.get("corner"), str):
                raise RotationError("invalid cooldown identity")
            timestamp(row["at"])
        request = state.get("pending")
        if request is not None:
            if (not isinstance(request, dict) or request.get("phase") not in {"selected", "dispatched"}
                    or not isinstance(request.get("corner"), str)
                    or ("game" in request and not isinstance(request.get("game"), str))):
                raise RotationError("invalid pending request")
            self._validate_request_game_owner(request)
            uuid.UUID(request["request_id"])
            timestamp(request["selected_at"])
        manual = state.get("manual_pending")
        if manual is not None:
            if (not isinstance(manual, dict) or not isinstance(manual.get("corner"), str)
                    or not isinstance(manual.get("state_file"), str)
                    or ("game" in manual and not isinstance(manual.get("game"), str))
                    or Path(manual["state_file"]).name != manual["state_file"]):
                raise RotationError("invalid manual pending request")
            self._validate_request_game_owner(manual)
            uuid.UUID(manual["request_id"])
            timestamp(manual["selected_at"])
            if manual.get("capture_profile") is not None:
                if manual.get("capture_profile") != "rejected_png_v1":
                    raise RotationError("manual pending capture profile is unsupported")
                timestamp(manual.get("capture_profile_expires_at"))
        queued = state.get("queued_manual")
        if queued is not None:
            if (not isinstance(queued, dict) or not isinstance(queued.get("corner"), str)
                    or ("game" in queued and not isinstance(queued.get("game"), str))):
                raise RotationError("invalid queued manual request")
            self._validate_request_game_owner(queued)
            uuid.UUID(queued["request_id"])
            timestamp(queued["selected_at"])
            if queued.get("trigger_at") is not None:
                timestamp(queued["trigger_at"])
        return state

    def _retire_removed_corner_requests(self, state, now):
        """Release legacy reservations that name a retired corner.

        An old ledger written before chart-659 retirement can still hold it in
        pending/manual_pending/queued_manual. The removed adapter cannot run,
        so clear those reservations with a fixed audit result instead of
        raising catalog-mismatch every tick or wedging recovery.
        """
        known = state.get("known_corners") or {}

        def retired_corner_id(corner):
            if corner in RETIRED_CORNER_IDS:
                return True
            record = known.get(corner) if isinstance(known, dict) else None
            return isinstance(record, dict) and record.get("adapter") in RETIRED_ADAPTERS

        def retired(value):
            return isinstance(value, dict) and retired_corner_id(value.get("corner"))

        changed = False
        for key in ("pending", "manual_pending", "queued_manual"):
            request = state.get(key)
            if retired(request):
                state[key] = None
                state["last_result"] = {
                    "corner": request.get("corner"),
                    "request_id": request.get("request_id"),
                    "status": "interrupted",
                    "at": now,
                    "reason": "retired-corner",
                }
                changed = True
        timetable = state.get("timetable")
        if isinstance(timetable, dict) and isinstance(timetable.get("entries"), list):
            current_corners = {corner.id for corner in self.catalog}
            entries = [
                corner for corner in timetable["entries"]
                if corner in current_corners and not retired_corner_id(corner)
            ]
            if len(entries) != len(timetable["entries"]):
                if entries:
                    migrated = dict(timetable)
                    migrated["entries"] = entries
                    markers = timetable.get("history_markers")
                    if isinstance(markers, dict):
                        migrated["history_markers"] = {
                            corner: markers.get(corner) for corner in entries
                        }
                    state["timetable"] = migrated
                else:
                    state.pop("timetable", None)
        if retired(state.get("queued_manual_cancel")):
            state["queued_manual_cancel"] = None
            changed = True
        if changed and state.get("status") == "running":
            state.update(status="waiting", reason="retired-corner-request-dropped")
        return state

    @contextmanager
    def _manual_queue_lock(self):
        # Independent of the execution lock, which a live corner may hold for
        # its entire match. This lock protects only the tiny durable inbox.
        path = Path(self.g.state_dir) / "corner-manual-queue.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    @property
    def _manual_queue_path(self):
        return Path(self.g.state_dir) / "corner_manual_queue.json"

    def _read_manual_queue(self):
        if not self._manual_queue_path.exists():
            return None
        request = json.loads(self._manual_queue_path.read_text())
        if (not isinstance(request, dict) or not isinstance(request.get("corner"), str)):
            raise RotationError(
                "invalid manual queue inbox", reason_code="state_unavailable"
            )
        if request.get("corner") in RETIRED_CORNER_IDS:
            # Drop a queued request from a retired corner instead of raising
            # catalog-mismatch or reserving a slot that can never run.
            try:
                self._manual_queue_path.unlink()
            except OSError:
                pass
            return None
        parent = self._nested_parent_by_subgame().get(request.get("corner"))
        if parent is not None and request.get("game") in (None, request["corner"]):
            pin = self._nested_pin_for_identity(parent, request["corner"])
            if pin is not None:
                request = dict(request)
                request["game"] = pin
                request["corner"] = parent.id
        self._validate_request_game_owner(request)
        uuid.UUID(request["request_id"])
        timestamp(request["selected_at"])
        if request.get("trigger_at") is not None:
            timestamp(request["trigger_at"])
        return request

    def _import_manual_queue(self, state, now=None):
        """Transfer a due manual inbox into the rotation ledger.

        Future scheduled requests intentionally remain in the independent inbox
        so they neither block automatic rotation nor require the execution lock
        to cancel. The same inbox lock makes due-transfer vs cancellation atomic.
        """
        with self._manual_queue_lock():
            request = self._read_manual_queue()
            if request is None:
                return False
            if now is None:
                now = timestamp(self.clock())
            trigger_at = request.get("trigger_at")
            if trigger_at is not None and now < timestamp(trigger_at):
                return request
            current = state.get("queued_manual")
            if current is not None and current != request:
                raise RotationError(
                    "conflicting manual queue ownership",
                    reason_code="manual_queue_conflict",
                )
            state["queued_manual"] = request
            self.save(state)  # durable transfer before removing the inbox
            self._manual_queue_path.unlink()
            return None

    def queue_manual(self, game, *, trigger_at=None, resume_latest=False, new_game=False,
                     resume_from=None):
        """Queue one owner request, optionally with a not-before trigger.

        Immediate requests preserve the existing behavior. A future trigger is
        durable but stays in the tiny inbox until due, so automatic rotation
        continues normally before that time. Eligibility and pauses apply at
        reservation and again at dispatch; cooldown is bypassed.
        """
        # resume/new-game are original-corner-only features (checkpoint
        # transfer and a fresh chapter 1); speedrun does not use them.
        if type(resume_latest) is not bool or (resume_latest and (
                not is_original(game) or trigger_at is not None)):
            raise RotationError('invalid resume request', reason_code='invalid_value')
        if resume_from is not None and (
                not is_original(game) or not isinstance(resume_from, str)
                or resume_latest or new_game or trigger_at is not None
                or not resume_from.startswith('g')):
            raise RotationError('invalid explicit resume request', reason_code='invalid_value')
        if type(new_game) is not bool or (new_game and (
                not is_original(game) or resume_latest or trigger_at is not None)):
            raise RotationError('invalid new game request', reason_code='invalid_value')
        if not rotation_enabled(self.g):
            raise RotationError(
                "common corner rotation is disabled", reason_code="rotation_disabled"
            )
        with self._manual_queue_lock():
            now = timestamp(self.clock())
            requested_trigger = None
            if trigger_at is not None:
                try:
                    requested_trigger = timestamp(trigger_at)
                except RotationError as exc:
                    raise RotationError(
                        "invalid scheduled manual trigger",
                        reason_code="invalid_scheduled_time",
                    ) from exc
            state = self.load(now)  # atomic ledger read; never edit execution state

            # A retry of the exact scheduled reservation is read-only and
            # idempotent even after its trigger becomes due. Check this before
            # rejecting newly-created schedules in the past (#1759 review).
            all_choice_rows = [c for c in self.catalog if _corner_has_game(c, game)]
            all_choices = [c.id for c in all_choice_rows]
            if requested_trigger is not None and len(all_choices) == 1:
                chosen_existing = all_choices[0]
                existing = self._read_manual_queue() or state.get("queued_manual")
                pending_existing = state.get("pending")
                if (existing is None and isinstance(pending_existing, dict)
                        and pending_existing.get("source") == "manual"):
                    existing = pending_existing
                if isinstance(existing, dict):
                    existing_trigger = existing.get("trigger_at")
                    if existing_trigger is not None:
                        existing_trigger = timestamp(existing_trigger)
                    existing_row = next((c for c in all_choice_rows if c.id == chosen_existing), None)
                    expected_game = (game if existing_row is not None and game != existing_row.game else None)
                    if (existing.get("corner") == chosen_existing
                            and existing.get("game") == expected_game
                            and existing_trigger == requested_trigger):
                        return {
                            "status": "scheduled",
                            "corner": chosen_existing,
                            "request_id": existing["request_id"],
                            "trigger_at": requested_trigger,
                        }

            if requested_trigger is not None and requested_trigger < now:
                raise RotationError(
                    "scheduled manual trigger is in the past",
                    reason_code="scheduled_time_past",
                )
            if state["status"] == "recovery_required":
                raise RotationError(
                    "corner recovery required before manual reservation",
                    reason_code="recovery_required",
                )
            if now < state["last_seen_at"]:
                raise RotationError("clock regressed", reason_code="clock_regressed")
            eligible, _ = self._eligible(include_manual_only=True)
            choice_rows = [c for c in self.catalog if _corner_has_game(c, game) and c.id in eligible]
            choices = [c.id for c in choice_rows]
            if len(choices) != 1:
                raise RotationError(
                    "no unique eligible manual corner", reason_code="hanjuku_not_eligible"
                )
            chosen = choices[0]
            chosen_row = next(c for c in choice_rows if c.id == chosen)
            requested_subgame = game if game != chosen_row.game else None
            if (requested_subgame is not None
                    and not self._pinned_manual_subgame_eligible(
                        {"corner": chosen, "game": requested_subgame})):
                raise RotationError(
                    "no unique eligible manual corner", reason_code="hanjuku_not_eligible"
                )
            queued = self._read_manual_queue() or state.get("queued_manual")
            pending = state.get("manual_pending") or state.get("pending") or {}
            if (queued is None and requested_trigger is None
                    and (pending.get("source") == "manual"
                         or pending.get("corner") == chosen)):
                queued = pending
            if queued is not None:
                existing_trigger = queued.get("trigger_at")
                if existing_trigger is not None:
                    existing_trigger = timestamp(existing_trigger)
                if (queued["corner"] != chosen or queued.get("game") != requested_subgame
                        or existing_trigger != requested_trigger
                        or bool(queued.get("resume_latest")) != resume_latest
                        or bool(queued.get("new_game")) != new_game):
                    raise RotationError(
                        "another manual corner or schedule is already queued",
                        reason_code="manual_queue_conflict",
                    )
            else:
                queued = dict(corner=chosen, selected_at=now, request_id=str(uuid.uuid4()))
                if requested_subgame is not None:
                    queued["game"] = requested_subgame
                if new_game:
                    # Preserve the intent until dispatch, after the current
                    # program slot ends. Never alter its checkpoint request.
                    queued['new_game'] = True
                if requested_trigger is not None:
                    queued["trigger_at"] = requested_trigger
                if resume_from is not None:
                    queued['resume_from'] = resume_from
                if resume_latest or resume_from is not None:
                    # Original-only by the queue_manual gate above.
                    resume = module(game, 'hanjuku_resume')
                    from .config import load_game
                    queued = resume.recover_prepared(self.g, chosen) or dict(
                        queued, resume_latest=resume_latest or resume_from is not None)
                    resume.prepare(self.g, load_game(self.g, game), queued)
                atomic_write_json(self._manual_queue_path, queued)
            if resume_latest or resume_from is not None:
                module(game, 'hanjuku_resume').publish(self.g, queued)
            result = {"status": ("scheduled" if requested_trigger is not None
                                  and requested_trigger > now else "queued"),
                      "corner": chosen, "request_id": queued["request_id"]}
            if requested_trigger is not None:
                result["trigger_at"] = requested_trigger
            return result

    def clear_manual_clock_quarantine(self, game=ORIGINAL):
        """Clear a clock-gap hold for one already-queued manual corner.

        The hold is a downtime safety, not a game switch. This operator only
        removes clock_hold_until after proving the ledger is waiting on that
        hold, no reservation is live, the clock has not regressed, and the
        durable queue names this corner. The normal tick then processes the
        queue through the existing reservation/game-boundary gates.
        """
        if not is_original(game):
            raise RotationError(
                'unsupported manual clock quarantine', reason_code='invalid_value'
            )
        with self.locked() as acquired:
            if not acquired:
                return {'status': 'busy'}
            now = timestamp(self.clock())
            state = self.load(now)
            if now < state.get('last_seen_at', 0):
                return {'status': 'clock_regressed'}
            if state.get('status') == 'recovery_required':
                return {'status': 'recovery_required'}
            if (state.get('status') == 'running' or state.get('pending') is not None
                    or state.get('manual_pending') is not None):
                return {'status': 'busy'}
            if state.get('reason') != 'clock-gap-quarantine':
                return {'status': 'not_quarantined'}
            hold = state.get('clock_hold_until')
            if type(hold) not in (int, float) or not hold > now:
                return {'status': 'not_held'}
            queued = state.get('queued_manual')
            if not isinstance(queued, dict) or queued.get('corner') != game:
                return {'status': 'not_queued'}
            state.pop('clock_hold_until', None)
            state.update(status='waiting', reason='manual-clock-hold-cleared')
            self.save(state)
            return {'status': 'cleared', 'corner': game}

    @staticmethod
    def _manual_request_matches_game(row, request, game):
        """Whether one queued request is the caller's corner/game reservation.

        A concrete text subgame pin must match exactly. The parent name may
        cancel either an unpinned parent reservation or one of its owned
        subgame pins; both are the same catalog corner and otherwise could not
        be cancelled from the parent control.
        """
        if not isinstance(request, dict):
            return False
        actual = request.get("game")
        if game != row.game:
            return actual == game
        return actual is None or (row.adapter in {"text_game", "kenbun"} and actual in row.games)

    def cancel_scheduled_manual(self, game):
        """Cancel only a still-in-inbox scheduled request.

        Once the timer has atomically imported a due request into the ledger,
        cancellation must not race its execution. The normal stop/recovery path
        owns it from that point onward.
        """
        if not rotation_enabled(self.g):
            raise RotationError(
                "common corner rotation is disabled", reason_code="rotation_disabled"
            )
        with self._manual_queue_lock():
            now = timestamp(self.clock())
            state = self.load(now)
            rows = [c for c in self.catalog if _corner_has_game(c, game)]
            if len(rows) != 1:
                raise RotationError(
                    "scheduled manual corner is unavailable",
                    reason_code="scheduled_request_missing",
                )
            row = rows[0]
            chosen = row.id
            request = self._read_manual_queue()
            if request is None:
                imported = state.get("queued_manual")
                if (isinstance(imported, dict) and imported.get("corner") == chosen
                        and self._manual_request_matches_game(row, imported, game)
                        and imported.get("trigger_at") is not None):
                    raise RotationError(
                        "scheduled manual request was already imported",
                        reason_code="scheduled_request_imported",
                    )
                raise RotationError(
                    "scheduled manual request is not queued",
                    reason_code="scheduled_request_missing",
                )
            if (request.get("corner") != chosen or request.get("trigger_at") is None
                    or not self._manual_request_matches_game(row, request, game)):
                raise RotationError(
                    "scheduled manual request does not match",
                    reason_code="scheduled_request_missing",
                )
            self._manual_queue_path.unlink()
            return {"status": "cancelled", "corner": chosen,
                    "trigger_at": timestamp(request["trigger_at"])}


    def _pinned_manual_subgame_eligible(self, request):
        """A concrete text-game pin must itself be playable, not just its parent."""

        if not isinstance(request, dict) or request.get("game") is None:
            return True
        adapter = self.adapters.get(request.get("corner"))
        checker = getattr(adapter, "subgame_eligible", None)
        return checker(request["game"]) if callable(checker) else True

    @staticmethod
    def _queued_manual_fingerprint(request):
        return hashlib.sha256(json.dumps(
            request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _queued_manual_reservation(self, state, game):
        """Validated queued manual reservation, or raise RotationError."""
        rows = [c for c in self.catalog if _corner_has_game(c, game)]
        if len(rows) != 1:
            raise RotationError(
                "queued manual corner is unavailable",
                reason_code="queued_request_missing",
            )
        row = rows[0]
        chosen = row.id
        inbox = self._read_manual_queue()
        queued = state.get("queued_manual")
        if inbox is not None and queued is not None and inbox != queued:
            raise RotationError(
                "conflicting manual queue ownership",
                reason_code="manual_queue_conflict",
            )
        request = queued if isinstance(queued, dict) else inbox
        if (not isinstance(request, dict) or request.get("corner") != chosen
                or not self._manual_request_matches_game(row, request, game)):
            raise RotationError(
                "queued manual request is not queued",
                reason_code="queued_request_missing",
            )
        request_id = str(uuid.UUID(request["request_id"]))
        timestamp(request["selected_at"])
        if request.get("trigger_at") is not None:
            timestamp(request["trigger_at"])
        for in_flight in (state.get("pending"), state.get("manual_pending")):
            if (isinstance(in_flight, dict)
                    and in_flight.get("request_id") == request_id):
                raise RotationError(
                    "queued manual request was already dispatched",
                    reason_code="already_dispatched",
                )
        return chosen, inbox, queued, request, request_id

    def _drop_queued_manual_artifacts(self, request, request_id):
        """Discard the unclaimed resume artifact for a cancelled reservation."""
        if request.get("resume_latest") is not True:
            return None
        from .adapters.base import AdapterError
        # Original-only: only the original corner can queue a resume request
        # (the queue_manual gate refuses it for speedrun).
        from .hanjuku_resume import discard_unclaimed  # family: original-only
        try:
            return discard_unclaimed(self.g, request_id)
        except AdapterError as exc:
            raise RotationError(
                "checkpoint artifact unsafe to discard",
                reason_code="artifact_unverified",
            ) from exc

    def cancel_queued_manual(self, game, *, expected=None, apply=False, now=None):
        """Cancel one manual reservation before its dispatch.

        Covers both the durable inbox record and an imported ``queued_manual``,
        for immediate and due scheduled requests alike. Once a tick promotes
        the request to ``pending``/``manual_pending`` the stop/recovery path
        owns it and this refuses.

        A live corner holds the execution lock for its whole slot, so the
        promotion path is locked out at the same time: a queued request
        cannot move while the lock is held. When the lock is busy the request
        is instead reviewed under the inbox lock and a durable
        ``queued_manual_cancel`` intent is recorded; the next free tick
        re-validates the fingerprint and commits the removal, so the feature
        works exactly while a corner is running.
        """
        if apply and not (isinstance(expected, str) and len(expected) == 64
                          and all(c in "0123456789abcdef" for c in expected)):
            raise RotationError(
                "queued manual cancellation requires the reviewed fingerprint",
                reason_code="expected_reservation_required",
            )
        if not rotation_enabled(self.g):
            raise RotationError(
                "common corner rotation is disabled", reason_code="rotation_disabled"
            )
        with self.locked() as acquired:
            if acquired:
                return self._cancel_queued_manual_locked(
                    game, expected=expected, apply=apply, now=now)
        return self._queued_manual_cancel_intent(
            game, expected=expected, apply=apply, now=now)

    def _cancel_queued_manual_locked(self, game, *, expected, apply, now):
        with self._manual_queue_lock():
            if now is None:
                now = timestamp(self.clock())
            state = self.load(now)
            if state["status"] == "recovery_required":
                raise RotationError(
                    "corner recovery required before queued manual cancellation",
                    reason_code="recovery_required",
                )
            if now < state["last_seen_at"]:
                raise RotationError("clock regressed", reason_code="clock_regressed")
            chosen, inbox, queued, request, request_id = \
                self._queued_manual_reservation(state, game)
            fingerprint = self._queued_manual_fingerprint(request)
            location = ("both" if inbox is not None and queued is not None
                        else "ledger" if queued is not None else "inbox")
            if not apply:
                return {"status": "eligible", "corner": chosen,
                        "location": location, "fingerprint": fingerprint}
            if fingerprint != expected:
                raise RotationError(
                    "queued manual reservation changed since review",
                    reason_code="reservation_changed",
                )
            artifact = self._drop_queued_manual_artifacts(request, request_id)
            if inbox is not None:
                self._manual_queue_path.unlink()
            state["queued_manual"] = None
            # Retain the cancelled request privately for audit. Cooldown,
            # history, pauses and every runtime/receipt remain untouched.
            state["last_queued_manual_cancel"] = {
                "reservation": request, "at": now,
                "reason": "owner-cancelled-queued-reservation"}
            self.save(state)
            self._clear_notice()
            result = {"status": "cancelled", "corner": chosen,
                      "location": location}
            if artifact is not None:
                result["resume_artifact"] = artifact
            return result

    def _queued_manual_cancel_intent(self, game, *, expected, apply, now):
        """Reviewed cancel intent while a live slot holds the execution lock."""
        with self._manual_queue_lock():
            if now is None:
                now = timestamp(self.clock())
            state = self.load(now)
            if state["status"] == "recovery_required":
                raise RotationError(
                    "corner recovery required before queued manual cancellation",
                    reason_code="recovery_required",
                )
            if now < state["last_seen_at"]:
                raise RotationError("clock regressed", reason_code="clock_regressed")
            chosen, inbox, queued, request, request_id = \
                self._queued_manual_reservation(state, game)
            fingerprint = self._queued_manual_fingerprint(request)
            location = ("both" if inbox is not None and queued is not None
                        else "ledger" if queued is not None else "inbox")
            if not apply:
                return {"status": "eligible", "corner": chosen,
                        "location": location, "fingerprint": fingerprint,
                        "via": "intent"}
            if fingerprint != expected:
                raise RotationError(
                    "queued manual reservation changed since review",
                    reason_code="reservation_changed",
                )
            state["queued_manual_cancel"] = {
                "expected": expected, "request_id": request_id, "at": now,
                "corner": chosen}
            self.save(state)
            return {"status": "cancel_requested", "corner": chosen,
                    "location": location}

    def _commit_queued_manual_cancel(self, state, intent, now):
        """Commit (or refuse) a recorded queued-manual cancel intent.

        Runs only in the free-slot tick path, where the execution lock proves
        no dispatch is in flight and the inbox lock serializes this removal
        against any concurrent cancel request.
        """
        with self._manual_queue_lock():
            inbox = self._read_manual_queue()
            queued = state.get("queued_manual")
            request = queued if isinstance(queued, dict) else inbox
            outcome = "already_dispatched"
            artifact = None
            if (isinstance(request, dict)
                    and self._queued_manual_fingerprint(request)
                    == intent.get("expected")):
                if request.get("resume_latest") is True:
                    try:
                        artifact = self._drop_queued_manual_artifacts(
                            request, intent["request_id"])
                    except RotationError:
                        # Unsafe artifact: keep the intent for review rather
                        # than either cancelling or silently dropping it.
                        return
                if inbox is not None:
                    self._manual_queue_path.unlink()
                state["queued_manual"] = None
                outcome = "cancelled"
            elif isinstance(request, dict):
                outcome = "reservation_changed"
            state["queued_manual_cancel"] = None
            state["last_queued_manual_cancel"] = {
                "reservation": (request if isinstance(request, dict)
                                else {"request_id": intent.get("request_id")}),
                "at": now,
                "reason": f"owner-cancelled-queued-reservation-{outcome}"}

    def _remember_catalog(self, state):
        known = state.setdefault("known_corners", {})
        if not isinstance(known, dict):
            raise RotationError("invalid known corner ledger")
        for corner in self.catalog:
            current = {"id": corner.id, "adapter": corner.adapter, "game": corner.game}
            if corner.adapter in {"text_game", "kenbun"}:
                current["games"] = list(corner.games)
            previous = known.get(corner.id)
            if (isinstance(previous, dict)
                    and (previous.get("adapter"), previous.get("game"),
                         tuple(previous.get("games") or ()))
                    != (corner.adapter, corner.game,
                        tuple(corner.games if corner.adapter in {"text_game", "kenbun"} else ()))):
                retired_key = f"retired:{corner.id}:{previous.get('game', 'unknown')}"
                known.setdefault(retired_key, previous)
            known[corner.id] = current

    def _sweep_terminal_stop_requests(self):
        """Invalidate durable stop markers whose target run is already over (#4226).

        A marker is only ever created while its target state file shows a live
        owner, so a marker whose target now reads a terminal status can never
        be consumed by the run it named -- and would instantly stop the next
        run on the same file at its first wait-loop check. The sweep is
        bounded and best-effort: an unreadable or unproven target keeps its
        marker (fail closed), and a corrupt marker still names the state file
        it stops, so it is swept by filename too.
        """
        request_dir = Path(self.g.state_dir) / STOP_REQUEST_DIR
        try:
            markers = sorted(request_dir.glob("*.json"))[:STOP_REQUEST_SWEEP_LIMIT]
        except OSError:
            return
        for marker in markers:
            try:
                raw = json.loads((Path(self.g.state_dir) / marker.name).read_text())
            except (OSError, ValueError):
                continue
            if (not isinstance(raw, dict)
                    or raw.get("status") not in STOP_REQUEST_TERMINAL_STATUSES):
                continue
            try:
                marker.unlink()
            except OSError:
                pass

    @staticmethod
    def _sweep_orphaned_auto_restore(state):
        """Drop a still-pending restore-replay budget once its reservation is gone (#4226).

        The record is only actionable while the exact request it belongs to is
        still latched as ``pending``/``manual_pending``. A released or
        committed reservation leaves a record that still reads as a queued
        retry -- attempts remain and no replay outcome settled it -- behind
        as a stale diagnostic; a later reservation starts its own budget. A
        record that already reached its outcome (the replay succeeded, or the
        bounded attempts were spent) is audit of finished work, not a queued
        retry, so it stays.
        """
        record = state.get("auto_restore")
        if not isinstance(record, dict):
            return
        for key in ("pending", "manual_pending"):
            owner = state.get(key)
            if (isinstance(owner, dict)
                    and owner.get("request_id") == record.get("request_id")):
                return
        attempts = record.get("attempts")
        if (record.get("last_status") == "succeeded"
                or (type(attempts) is int
                    and attempts >= AUTO_RESTORE_ATTEMPT_LIMIT)):
            return
        state.pop("auto_restore", None)

    def _notice_unowned_terminal(self, state, corner_id, adapter, raw, now):
        """Flag a Hanjuku terminal whose corner process is gone (#3599).

        The manager that observes a run also tears it down; when that process
        dies, ``hanjuku_run.json`` keeps its terminal latch while the corner
        state file stays 'active' forever and every later tick just waits.
        The timer cannot safely adopt the teardown (fences, leases and the
        hotload generation gate belong to the absent owner), so it records a
        bounded anomaly the operator can act on instead.
        """
        if raw.get("status") != "active" or not is_hanjuku(raw.get("game")):
            return
        reason = raw.get("end_reason")
        if reason not in {"game_over", "screen_stalled", "input_stalled", "game_clear", "battle_stalemate"}:
            # The manager may have died before it ever saw the terminal; check
            # the durable run record itself when a runtime is known.
            runtime_id = raw.get("bot_runtime_id")
            if not isinstance(runtime_id, str) or not runtime_id:
                return
            try:
                from .naming import runtime_directory
                from .retroarch_boundary import read_record
                record = read_record(
                    runtime_directory(Path(self.g.state_dir), runtime_id)
                    / "hanjuku_run.json")
            except Exception as exc:
                print(f"[corner-rotation] terminal owner runtime read failed: {type(exc).__name__}",
                      file=sys.stderr)
                return
            if record.get("runtime_id") != runtime_id:
                return
            reason = record.get("terminal_reason")
            if reason not in {"game_over", "screen_stalled", "input_stalled", "game_clear", "battle_stalemate"}:
                return
        path = getattr(adapter, "state_path", None)
        if path is None:
            return
        path = Path(path)
        # Both the scheduled and the manual manager write their own file every
        # observation tick; whichever is newest is the corner's heartbeat.
        siblings = [path, path.with_name(path.stem + "_manual.json")]
        try:
            newest = max(p.stat().st_mtime for p in siblings if p.exists())
        except ValueError:
            return
        except OSError:
            return
        if now - newest < TERMINAL_OWNER_STALE_SECONDS:
            return
        self._record_failed_corner_once(
            state,
            {"corner": corner_id,
             "request_id": (raw.get("rotation_request_id")
                            or raw.get("bot_runtime_id") or "unknown")},
            resolution="recovery-required",
            error_kind="execution-unverified", now=now,
            reason_code="terminal-owner-absent")

    def _observers(self, state):
        observers = dict(self.adapters)
        known = state.get("known_corners") or {}
        current_ids = set(self.adapters)
        for key, record in known.items():
            if key in current_ids:
                continue
            observers[key] = RetiredCornerObserver(self.g, record)
        return observers

    def _observe(self, state, now):
        """Import manual usage; unknown or orphaned execution blocks selection."""

        # Every dispatch is preceded by this observation pass, so a stale stop
        # marker or replay budget left by a dead run is invalidated before the
        # same state file can be reused (#4226).
        self._sweep_terminal_stop_requests()
        self._sweep_orphaned_auto_restore(state)
        pending = state.get("pending")
        rows = state.get("released_requests")
        released_requests = rows if isinstance(rows, dict) else {}
        busy = False
        # State files whose released owner could not be retired this tick. The
        # shared state file keeps an older request alive, so dispatching another
        # corner on the same file would only fail again and push that request's
        # release evidence out of the bounded audit (#2354 review).
        self._unretired_released_paths = set()
        unretired = self._unretired_released_paths
        for corner_id, adapter in self._observers(state).items():
            reconcile = getattr(adapter, "reconcile_terminal_failures", None)
            if callable(reconcile) and reconcile() is False:
                busy = True
            history_id = getattr(adapter, "corner_id", corner_id)
            released = getattr(adapter, "resources_released", None)
            if released is not None and not released():
                busy = True
            for raw in adapter.observations():
                status = raw.get("status", "idle")
                if status not in BUSY | TERMINAL:
                    raise RotationError("unknown adapter state", kind="adapter-state")
                self._record_corner_occupancy(history_id, raw, now)
                try:
                    self._notice_unowned_terminal(state, corner_id, adapter, raw, now)
                except Exception as exc:
                    print(f"[corner-rotation] terminal owner check failed: {type(exc).__name__}",
                          file=sys.stderr)
                own = pending and raw.get("rotation_request_id") == pending["request_id"]
                if status in BUSY and not own:
                    if status in {"restoring", "failed"}:
                        # A crashed finish parks the record at ``restoring``
                        # (or ``failed`` when the restore switch lost) forever:
                        # no pending reservation owns it and the legacy
                        # restoring retry tick is unreachable while rotation is
                        # enabled. The adapter hook replays the recorded
                        # restore inside its own bounds; on a refusal it
                        # records last_error_code and the row simply stays
                        # busy (fail closed, same as a latch).
                        hook = ("recover_failed_restore" if status == "restoring"
                                else "recover_failed")
                        runner = getattr(adapter, hook, None)
                        outcome = "no-hook"
                        if callable(runner):
                            try:
                                outcome = runner()
                            except Exception as exc:
                                outcome = type(exc).__name__
                        # The corner's own last_error_code is invisible while
                        # the drive never fires (e.g. a held state lock), so
                        # the ledger keeps the last observed outcome too.
                        result = (outcome if isinstance(outcome, str)
                                  else getattr(outcome, "status", "unknown"))
                        drive = {"at": now, "corner": corner_id,
                                 "result": result}
                        previous_drive = state.get("last_restoring_drive")
                        stale = 1
                        # ``no-hook`` is a failed drive too: an adapter with no
                        # owner-only recover entry can never retire this row
                        # itself, so without this the stale proof never reaches
                        # the slot-release path and the rotation waits forever
                        # (2026-11-16 production: a failed manual start left a
                        # ``waiting`` rotation that no operator command owned).
                        if (status == "failed"
                                and result in {"noop", "failed", "no-hook"}
                                and isinstance(previous_drive, dict)
                                and previous_drive.get("corner") == corner_id
                                and previous_drive.get("result")
                                    in {"noop", "failed", "no-hook"}):
                            stale = int(previous_drive.get("stale", 1)) + 1
                        drive["stale"] = stale
                        state["last_restoring_drive"] = drive
                        # A ``failed`` slot whose own recover keeps refusing or
                        # failing is dead by evidence: keep it audited but let
                        # the release proof below free the rotation instead of
                        # wedging every later corner forever (the skip still
                        # requires _slot_reusable, so a live remnant stays
                        # fail-closed).
                        if status == "failed" and stale >= 2:
                            self._mark_released_request(
                                state, corner_id,
                                raw.get("rotation_request_id"), now)
                            # The snapshot above was taken before this row;
                            # re-read it so the same tick can skip the released
                            # failure instead of waiting one more tick.
                            released_requests = state.get("released_requests") or {}
                    # A released failure must not keep stopping the rotation,
                    # but only while the shared slot still proves that exact
                    # request left nothing behind (#2187). The proof is
                    # re-evaluated here, so a later owner stops the skip.
                    request_id = raw.get("rotation_request_id")
                    entry = released_requests.get(corner_id)
                    audited_release = any(
                        isinstance(row, dict)
                        and row.get("corner") == corner_id
                        and row.get("request_id") == request_id
                        and row.get("resolution") == "released-unverified"
                        for row in (state.get("failed_corners") or [])
                    )
                    # A deferred retirement pins its verified release record in
                    # the corner state, which the bounded audit cannot evict.
                    # Without it the last proof for a deferred request would be
                    # lost while other corners keep failing (#2354 review).
                    pinned = raw.get("released_settle_pending")
                    pinned_release = (isinstance(pinned, dict)
                                      and pinned.get("request_id") == request_id
                                      and pinned.get("corner_id") == corner_id)
                    released = (isinstance(request_id, str)
                                and ((isinstance(entry, dict)
                                      and entry.get("request_id") == request_id)
                                     or audited_release or pinned_release)
                                and self._slot_reusable(adapter, {"request_id": request_id,
                                                                  "corner": corner_id}))
                    if not released:
                        busy = True
                    else:
                        outcome = self._settle_released_failure(adapter, request_id)
                        if outcome is None:
                            # Deferred retirement: the settle is waiting on
                            # durable evidence nothing else drives anymore --
                            # a parked canonical phase or the recorded
                            # post-finish restore request whose original
                            # driver already exited (#6029). Give each its own
                            # bounded, durable recovery so the defer cannot
                            # outlive the evidence it waits on. Both are
                            # best-effort and never loosen the settle proofs.
                            self._run_auto_plane_recovery(
                                state,
                                {"request_id": request_id, "corner": corner_id},
                                adapter, now)
                            resume = getattr(
                                adapter, "resume_released_restore_request", None)
                            if callable(resume):
                                try:
                                    resume()
                                except Exception:
                                    pass
                        self._record_released_settle_outcome(
                            state, corner_id, request_id, outcome, now)
                        if outcome is not True and corner_id in self.adapters:
                            # The owner still holds this shared state file:
                            # either retirement is proved but deferred (None)
                            # or no hook can retire it (False, e.g. an adapter
                            # whose manager never learned the settle). A new
                            # dispatch on the same file only fails again and
                            # evicts this request's release evidence from the
                            # bounded audit (#2354 review, #3682).
                            path = getattr(adapter, "state_path", None)
                            if path is not None:
                                unretired.add(Path(path))
                        if outcome is not None:
                            # The same proof also retires the registry row this
                            # corner left behind, so the skip is real at the
                            # shared program slot and not only in this ledger.
                            # Re-running it every tick is what clears a row
                            # written before the release learned to do it,
                            # without an SSH recovery (#2282). A deferred
                            # retirement (None) keeps the row until the owner
                            # is gone.
                            self._release_program_owner(adapter)
                # Use actual start AND completion; a delayed queued start can
                # never become eligible 24h after its much earlier selection.
                stamps = [timestamp(raw[key]) for key in ("started_at", "completed_at") if raw.get(key) is not None]
                if stamps:
                    # Clamp to the tick's now: a reconcile that writes
                    # completed_at a few ms after the tick's now must not
                    # latch adapter-timestamp (#1064).
                    stamp = min(max(stamps), now)
                    previous = max((r["at"] for r in state["history"] if r["corner"] == history_id), default=-1)
                    if stamp > previous:
                        state["history"].append(dict(corner=history_id, at=stamp, source="execution"))
                    # #7423: an unowned terminal outcome is still the newest end
                    # evidence for the shared slot. Reflect it into
                    # last_result/last_slot_at so interval due times and the
                    # failure follow-up anchor on the actual end instead of a
                    # stale owned result; owned rows converge through their own
                    # completion paths. The comparison is independent of the
                    # history append above so a ledger written before this
                    # reflection existed still heals on the next tick.
                    if status in {"completed", "interrupted", "expired"} and not own:
                        result = state.get("last_result")
                        try:
                            result_at = (timestamp(result["at"])
                                         if isinstance(result, dict)
                                         and result.get("at") is not None else -1)
                        except Exception:
                            result_at = -1
                        request_id = raw.get("rotation_request_id")
                        request_id = request_id if isinstance(request_id, str) else None
                        # The same terminal event is re-observed every tick;
                        # once it is reflected (or an owned completion path
                        # already wrote the identical event), re-writing it
                        # would only make the clamped ``at`` drift forward and
                        # clobber metadata like ``reason``. Genuinely newer
                        # evidence still replaces the record.
                        same_event = (isinstance(result, dict)
                                      and result.get("corner") == history_id
                                      and result.get("status") == status
                                      and result.get("request_id") == request_id)
                        if stamp > result_at and not same_event:
                            reflected = {"corner": history_id, "status": status, "at": stamp}
                            if request_id is not None:
                                reflected["request_id"] = request_id
                            state["last_result"] = reflected
                            try:
                                last_slot = (timestamp(state["last_slot_at"])
                                             if state.get("last_slot_at") is not None else -1)
                            except Exception:
                                last_slot = -1
                            state["last_slot_at"] = max(last_slot, stamp)
        return busy

    def _record_corner_occupancy(self, corner_id, raw, now):
        """Best-effort measurement row; never gates or alters rotation."""
        started = parse_timestamp(raw.get("started_at"))
        ended = parse_timestamp(raw.get("ended_at"))
        if ended is None:
            ended = parse_timestamp(raw.get("completed_at"))
        if raw.get("status") not in TERMINAL_OUTCOMES or started is None or ended is None:
            return
        key = (corner_id, started, ended)
        if key in self._occupancy_logged:
            return
        try:
            append_terminal_observation(self.g.state_dir, corner_id, raw, recorded_at=now)
        except Exception as exc:
            print(f"[corner-rotation] occupancy log failed: {type(exc).__name__}",
                  file=sys.stderr)
        else:
            self._occupancy_logged.add(key)

    def _state_path_blocked(self, corner_id):
        """True while this corner's shared state file holds an unretired owner."""

        unretired = getattr(self, "_unretired_released_paths", None)
        if not unretired:
            return False
        adapter = self.adapters.get(corner_id)
        path = getattr(adapter, "state_path", None)
        return path is not None and Path(path) in unretired

    def _target_interval(self, eligible):
        """Interval-mode target cadence: configured value, else 24h/N (or None)."""

        if self.configured_interval is not None:
            return self.configured_interval
        return DAY / len(eligible) if eligible else None

    def _fixed_round_interval(self, state, eligible):
        """Active-round cadence base: never shrink it, but allow it to lengthen.

        The post-corner gaps and the legacy start-anchored fallback both derive
        from the interval policy.  While a fixed round is active, a dynamic
        24h/N derivation must not shrink mid-round when more corners become
        eligible; a longer target (fewer eligible corners) still wins.
        """
        current = self._target_interval(eligible)
        if state.get("timetable") is None:
            return current
        captured = state.get("interval_seconds")
        if not (type(captured) in (int, float) and not isinstance(captured, bool)
                and math.isfinite(captured) and captured > 0):
            return current
        captured = float(captured)
        if (type(current) in (int, float) and not isinstance(current, bool)
                and math.isfinite(current) and current > 0):
            return max(captured, float(current))
        return captured

    def _completion_gap_seconds(self, corner_id, eligible=None, state=None):
        """Post-completion gap for one catalog corner.

        Explicit ``*_gap_minutes`` values are authoritative. Without them the
        legacy interval policy remains the base: medium and long use the full
        target interval, short uses half of it. That preserves the 24h/N
        behavior of configs which never opted into the owner-facing tiers.
        While a fixed round is active the derivation uses the round's captured
        cadence base, so a growing eligible set cannot shrink the round's gaps.
        """
        corner = self.corners_by_id.get(corner_id)
        duration_class = getattr(corner, "duration_class", "medium")
        explicit = self.explicit_post_corner_gap_seconds.get(duration_class)
        if explicit is not None:
            gap = explicit
        else:
            if eligible is None:
                eligible, _ = self._eligible()
            if state is not None:
                interval = self._fixed_round_interval(state, eligible)
            else:
                interval = self._target_interval(eligible)
            if interval is None:
                # No currently eligible corner means no automatic dispatch either;
                # keep the dormant ledger inert rather than making it immediately due.
                return DAY
            if duration_class == "very_short":
                gap = interval / 4.0
            else:
                gap = interval / 2.0 if duration_class == "short" else interval
        boost = self._boost_for(corner_id, timestamp(self.clock()))
        if boost is not None:
            gap = max(60.0, gap * float(boost.get("gap_factor", 1.0)))
        return gap

    def _completion_due_at(self, corner_id, finished, eligible=None, state=None):
        """Next due time after one corner completed normally.

        The owner-facing interval tiers are end-to-start gaps rather than a
        start-to-start cadence: a long corner must not consume the following
        Soren interval merely because it occupied the screen for hours.
        Unknown/removed catalog entries conservatively use the medium tier.
        """
        return timestamp(finished) + self._completion_gap_seconds(corner_id, eligible, state=state)

    def _request_completed_at(self, adapter, request_id, fallback):
        """Best durable completion timestamp for an exact request, clamped to now."""
        values = []
        for raw in adapter.observations():
            if (raw.get("rotation_request_id") == request_id
                    and raw.get("completed_at") is not None):
                values.append(timestamp(raw["completed_at"]))
        if not values:
            return timestamp(fallback)
        return min(max(values), timestamp(fallback))

    def _interval_next_due_at(self, state, eligible):
        """Resolve the authoritative interval-mode due time for a free slot.

        ``last_result`` is durable evidence of the corner that most recently
        ended. A normal completion anchors the wait at its completion time so
        the tiered gap survives process restarts; abnormal outcomes are made
        due immediately by their terminal handling instead.  Rows without
        completion evidence keep the legacy start-plus-interval anchor, which
        uses the fixed round's cadence base while a round is active.
        """
        result = state.get("last_result")
        if (isinstance(result, dict) and result.get("status") == "completed"
                and isinstance(result.get("corner"), str)
                and result.get("at") is not None):
            return self._completion_due_at(
                result["corner"], timestamp(result["at"]), eligible, state=state)
        if state.get("last_slot_at") is not None:
            interval = self._fixed_round_interval(state, eligible)
            if interval is not None:
                return timestamp(state["last_slot_at"]) + interval
            stored = state.get("interval_seconds")
            if finite_positive_seconds(stored):
                return timestamp(state["last_slot_at"]) + stored
        return timestamp(state["next_due_at"])

    def _eligible(self, *, include_manual_only=False):
        result, excluded = [], {}
        for corner in sorted(self.catalog, key=lambda c: c.id):
            if not corner.enabled or corner.paused or (Path(self.g.state_dir) / "corners" / f"{corner.id}.paused").exists():
                excluded[corner.id] = "disabled-or-paused"
                continue
            if self._state_path_blocked(corner.id):
                # A released owner on this shared state file could not be
                # retired yet; starting another corner on the same file would
                # fail again and evict its release evidence (#2354 review).
                excluded[corner.id] = "released-owner-unretired"
                continue
            if corner.manual_only and not include_manual_only:
                excluded[corner.id] = "manual-only"
                continue
            try:
                available = self.adapters[corner.id].eligible()
            except Exception:
                available = False
            if available:
                result.append(corner.id)
            else:
                excluded[corner.id] = "adapter-unavailable"
        return result, excluded

    def _least_cooled_corner(self, history, eligible, reserved_corner=None, *, at=None):
        """The eligible corner that has waited longest, weighted by boosts.

        The rolling cooldown is the basic rule, but it must not leave the
        rotation idle after every eligible corner has been used.  When no
        corner is past cooldown, the slot goes to the corner with the largest
        ``elapsed / cooldown_factor``: the least recently used one without a
        boost, and about twice as often for a corner boosted by 0.5.  Do not
        rank by remaining cooldown: a halved cooldown stays the shortest right
        after the boosted corner ran, which repeated it back to back
        (2026-12-29).  The last use is the newest history row for that corner
        (reservation, completion, manual use or failure all count).  ``None``
        means no eligible corner has a recorded use.  Ties are broken by corner
        id so the choice is stable across restarts and does not depend on
        catalog order.
        """

        eligible = set(eligible)
        latest = {}
        for row in history:
            corner = row.get("corner")
            if corner not in eligible or corner == reserved_corner:
                continue
            used_at = row["at"]
            if corner not in latest or used_at > latest[corner]:
                latest[corner] = used_at
        if not latest:
            return None
        at = timestamp(self.clock()) if at is None else at

        def weighted_wait(corner):
            boost = self._boost_for(corner, at)
            factor = float(boost.get("cooldown_factor", 1.0)) if boost else 1.0
            return (at - latest[corner]) / factor

        return min(latest, key=lambda corner: (-weighted_wait(corner), corner))

    # --- advance notice for the next corner ---------------------------------
    # The next corner is decided before it is due (the same seeded ranking the
    # dispatcher uses) so the broadcast can promise it.  The published record
    # is the only thing the broadcast sidebar reads: the seed, the slot and the
    # request UUIDs never leave this ledger.
    def _auto_candidates(self, state, eligible, at, reserved_corner):
        """Eligible auto corners whose rolling cooldown is clear at ``at``."""
        recent = set()
        eligible_set = set(eligible)
        for row in state["history"]:
            corner = row.get("corner")
            if (corner in eligible_set
                    and row["at"] > at - self._cooldown_for(corner, at)):
                recent.add(corner)
        return [c for c in eligible if c not in recent and c != reserved_corner]

    def _rank(self, state, corner):
        # Seeded independent random ranking is stable across restart and
        # catalog order, without persisting interpreter RNG state.
        return hashlib.sha256(
            f'{state["seed"]}:{state["slot"]}:{corner}'.encode()
        ).digest()

    def _pick(self, state, candidates):
        return min(candidates, key=lambda corner: self._rank(state, corner))

    @staticmethod
    def _timetable_entries(state):
        return corner_timetable.ledger_entries(state.get("timetable"))

    def _auto_notice_due_at(self, state, now, eligible):
        """Anchor the next automatic slot the way the dispatcher does.

        Normal completions use their post-corner gap and legacy rows fall back
        to start+interval; an abnormal terminal outcome makes a distinct
        follow-up due immediately.
        """
        if failure_followup_corner(state) is not None:
            return now
        if state.get("last_slot_at") is not None:
            return self._interval_next_due_at(state, eligible)
        return timestamp(state["next_due_at"])

    def _auto_notice_choice(self, state, now, eligible, reserved_corner=None, *,
                            allow_planned=True):
        """Choose the next automatic corner without consulting a fixed timetable."""
        planned = None
        if allow_planned:
            planned = self._planned_notice(state, now, eligible, reserved_corner)
        due_at = self._auto_notice_due_at(state, now, eligible)
        if planned is not None:
            # The promised corner survives, but its clock is re-anchored the
            # same way the dispatcher computes it: a completion or failure
            # after the original announcement must not leave a stale time on
            # the viewer-facing card.
            return planned[0], due_at, "auto"
        candidates = self._auto_candidates(
            state, eligible, max(due_at, now), reserved_corner
        )
        if not candidates:
            least_cooled = self._least_cooled_corner(
                state["history"],
                _without_corners(eligible, reserved_corner, failure_retry_exclusion(state, eligible)),
                at=max(due_at, now) if due_at is not None else now,
            )
            if least_cooled is not None:
                candidates = [least_cooled]
        if due_at is not None and candidates:
            return self._pick(state, candidates), due_at, "auto"
        return None

    def _maybe_generate_timetable(self, state, now, eligible, future_manual=None, *,
                                  ignore_planned=False):
        """Build one fixed automatic-corner round in memory, or ``None``.

        The caller owns the atomic save.  A future scheduled manual corner is
        excluded because that manual run is effectively its turn in this round;
        an immediate/due manual takes the slot first, so generation waits.
        """
        if self.schedule_mode != "interval" or not eligible:
            return None
        if self._active_boost_ids(now):
            # A temporary popular-corner boost needs the cooldown shortening
            # to affect selection, which the fixed once-per-round timetable
            # cannot express; fall back to rolling cooldown selection.
            return None
        if state.get("pending") is not None or state.get("manual_pending") is not None:
            return None
        if state.get("timetable") is not None:
            return None
        queued = future_manual if isinstance(future_manual, dict) else state.get("queued_manual")
        reserved_corner = None
        if isinstance(queued, dict):
            trigger_at = queued.get("trigger_at")
            if trigger_at is None or now >= timestamp(trigger_at):
                return None
            reserved_corner = queued.get("corner")
        roster = [corner for corner in eligible if corner != reserved_corner]
        if not roster:
            return None
        decision = self._auto_notice_choice(
            state, now, eligible, reserved_corner,
            allow_planned=not ignore_planned,
        )
        if decision is None:
            return None
        head, due_at, _source = decision
        if head not in roster:
            return None
        interval = self._target_interval(eligible)
        if interval is None or interval <= 0:
            return None
        first_at = max(timestamp(due_at), now)
        entries = corner_timetable.simulate_order(
            seed=state["seed"], first_slot=state["slot"], roster=roster,
            first=head, first_at=first_at, interval=interval,
            cooldown=self.cooldown_seconds, history=state["history"],
        )
        history_markers = {corner: None for corner in entries}
        for row in state["history"]:
            corner = row.get("corner")
            if corner in history_markers and (
                    history_markers[corner] is None or row["at"] > history_markers[corner]):
                history_markers[corner] = float(row["at"])
        record = {
            "schema": corner_timetable.SCHEMA,
            "entries": entries,
            "generated_at": float(now),
            "announcement_key": uuid.uuid4().hex,
            "history_markers": history_markers,
        }
        state["timetable"] = record
        return record

    def _send_timetable_chat(self, text, delivery_key):
        if self._timetable_sender is not None:
            self._timetable_sender(text, delivery_key)
            return
        if os.environ.get("DOCICH_DISABLE_TIMETABLE_CHAT") == "1":
            return
        from .trading.soren_output import enqueue_chat

        enqueue_chat(
            self.g, text, source="corner-timetable", delivery_key=delivery_key,
        )

    def _announce_timetable_once(self, record):
        """Best-effort one-shot schedule post; never retry any part."""
        try:
            parts = corner_timetable.schedule_chunks(record["entries"])
            parts.append(corner_timetable.explanation_text(self.clock()))
            parts = [corner_timetable.validate_chat_part(part) for part in parts]
        except Exception:
            return
        key = record.get("announcement_key", "unknown")
        for index, part in enumerate(parts, start=1):
            try:
                self._send_timetable_chat(part, f"corner-timetable:{key}:{index}")
            except Exception:
                break

    def _sync_timetable_projection(self, state, now):
        """Repair the public projection from durable state; never affect dispatch."""
        try:
            if self.schedule_mode != "interval":
                corner_timetable.clear_projection(self.g.state_dir)
            else:
                corner_timetable.sync_projection(
                    self.g.state_dir, self._timetable_entries(state), now,
                )
        except Exception:
            pass

    def _clear_timetable_projection(self):
        try:
            corner_timetable.clear_projection(self.g.state_dir)
        except Exception:
            pass

    def _ensure_timetable(self, state, now, eligible, future_manual, *, busy):
        """Generate, durably claim, project, and announce one new round."""
        if busy or not self._sorengame_on_air():
            return None
        record = self._maybe_generate_timetable(state, now, eligible, future_manual)
        if record is None:
            return None
        self.save(state)
        self._sync_timetable_projection(state, now)
        self._announce_timetable_once(record)
        return record

    @staticmethod
    def _timetable_entry_reused_after_freeze(state, markers, corner):
        uses = [row["at"] for row in state["history"] if row.get("corner") == corner]
        baseline = markers.get(corner)
        return bool(uses) if baseline is None else any(at > baseline for at in uses)

    def _timetable_notice_head(self, state, reserved_corner):
        entries = self._timetable_entries(state)
        if not entries:
            return None
        record = state.get("timetable")
        markers = record.get("history_markers", {}) if isinstance(record, dict) else {}
        for corner in entries:
            if (corner != reserved_corner
                    and not self._timetable_entry_reused_after_freeze(state, markers, corner)):
                return corner
        return None

    def _consume_timetable_choice(self, state, eligible, reserved_corner, now):
        """Consume skips plus the first entry still safe to run as promised.

        The fixed round is authoritative: a corner is not invalidated merely
        because another catalog row became newly attractive after the roster was
        frozen.  Cooldown ordering was already applied by the shadow simulation.
        What does invalidate an entry is a hard visibility/reservation change or
        real use newer than the history marker captured at generation (manual or
        out-of-band execution).  Returns ``(chosen, exhausted, cooldown_exempt)``.
        """
        entries = self._timetable_entries(state)
        if not entries:
            return None, False, False
        record = state.get("timetable")
        markers = record.get("history_markers", {}) if isinstance(record, dict) else {}
        eligible_set = set(eligible)
        chosen = None
        tail = []
        skipped = []
        for corner in entries:
            if chosen is None:
                reused_after_freeze = self._timetable_entry_reused_after_freeze(
                    state, markers, corner,
                )
                if (corner in eligible_set and corner != reserved_corner
                        and not reused_after_freeze):
                    chosen = corner
                else:
                    if corner not in eligible_set:
                        reason = "not-eligible"
                    elif corner == reserved_corner:
                        reason = "reserved-manual"
                    else:
                        reason = "reused-after-freeze"
                    skipped.append((corner, reason))
                # Entries before the first valid one are this dispatch's skips;
                # deliberately do not carry them into the tail.
            else:
                tail.append(corner)
        for corner, reason in skipped:
            self._record_timetable_skip(state, corner, reason, now)
        if chosen is None:
            state.pop("timetable", None)
            return None, True, False
        if tail:
            state["timetable"]["entries"] = tail
            if isinstance(state["timetable"].get("history_markers"), dict):
                old_markers = state["timetable"]["history_markers"]
                state["timetable"]["history_markers"] = {
                    corner: old_markers.get(corner) for corner in tail
                }
        else:
            state.pop("timetable", None)
        cooling = any(
            row.get("corner") == chosen
            and row["at"] > now - self._cooldown_for(chosen, now)
            for row in state["history"]
        )
        return chosen, False, cooling

    def _planned_notice(self, state, now, eligible, reserved_corner=None):
        """The already-published corner while it is still a valid candidate.

        An announcement that viewers have seen does not flip because a corner
        became eligible after it was made; it is re-drawn only when the corner
        stopped being selectable (paused, cooling at the announced time, or a
        manual reservation now excludes it).
        """
        current = corner_notice.read(self.g)
        if current is None or current.get("source") != "auto":
            return None
        if now - current["updated_at"] > corner_notice.MAX_AGE_SECONDS:
            # A plan the timer stopped refreshing is not a promise any more.
            return None
        due_at = timestamp(current["due_at"])
        at = max(due_at, now)
        candidates = self._auto_candidates(state, eligible, at, reserved_corner)
        if current["corner"] in candidates:
            return current["corner"], due_at, "auto"
        least_pool = _without_corners(eligible, reserved_corner, failure_retry_exclusion(state, eligible))
        if not candidates and self._least_cooled_corner(
                state["history"], least_pool, at=at) == current["corner"]:
            # The exhausted rotation promised the least-cooled corner; keep
            # that promise until another corner becomes the least cooled.
            return current["corner"], due_at, "auto"
        return None

    def _next_corner_notice(self, state, now, eligible, future_manual=None):
        """The corner that will start next, decided ahead of its due time.

        The same rules as dispatch: an interval cadence anchors the time, and
        when every eligible corner is still cooling the least-cooled one is
        scheduled (instead of idling until its cooldown ends). A scheduled
        manual reservation is announced when it comes before the next automatic
        slot. ``None`` means there is nothing to promise (queue mode fires as
        soon as the slot is free, or no corner is eligible).
        """
        manual = None
        queued = future_manual if isinstance(future_manual, dict) else state.get("queued_manual")
        if isinstance(queued, dict) and queued.get("trigger_at") is not None:
            manual = (queued["corner"], timestamp(queued["trigger_at"]), "manual")
        reserved_corner = manual[0] if manual is not None else None
        auto = None
        if self.schedule_mode == "interval" and eligible:
            entries = self._timetable_entries(state)
            if entries:
                head = self._timetable_notice_head(state, reserved_corner)
                if head is not None:
                    # The fixed round decides the order, never a timing
                    # compressed by long corners; the clock is the
                    # dispatcher's own anchor.
                    due_at = self._auto_notice_due_at(state, now, eligible)
                    auto = (head, due_at, "auto")
                else:
                    auto = self._auto_notice_choice(state, now, eligible, reserved_corner)
            else:
                auto = self._auto_notice_choice(state, now, eligible, reserved_corner)
        if manual is not None and (auto is None or manual[1] <= auto[1]):
            return manual
        return auto

    def _sorengame_on_air(self):
        """True unless the shared game switch has another game on screen.

        The notice belongs to sorengame; a one-off manual corner or a special
        view that is not this ledger's own slot must not carry a promise about
        the rolling rotation. An unreadable ledger keeps the rotation's own
        slot as the only gate (the tick already proves no pending slot).
        """
        try:
            from .stream_category import BACKGROUND_GAME

            raw = json.loads((Path(self.g.state_dir) / "game_switch.json").read_text())
        except (OSError, ValueError, UnicodeError):
            return True
        except Exception:
            return True
        active = raw.get("active") if isinstance(raw, dict) else None
        game = active.get("game") if isinstance(active, dict) else None
        if not isinstance(game, str) or not game:
            return True
        return game == BACKGROUND_GAME

    @staticmethod
    def _empty_prediction():
        return {
            "in_flight": False,
            "worker_running": False,
            "remaining_games": None,
            "started_at": None,
        }

    def _prediction_snapshot(self):
        """Bounded prediction view for the notice and dispatch hold."""
        if self._prediction_state is not None:
            try:
                raw = self._prediction_state()
            except Exception:
                return self._empty_prediction()
            if not isinstance(raw, dict):
                raw = {"in_flight": bool(raw)}
            remaining = raw.get("remaining_games")
            if (type(remaining) is not int or isinstance(remaining, bool)
                    or not 0 <= remaining <= 100):
                remaining = None
            started = raw.get("started_at")
            if (type(started) not in (int, float) or isinstance(started, bool)
                    or not math.isfinite(started) or started <= 0):
                started = None
            return {
                "in_flight": bool(raw.get("in_flight")),
                # An injected snapshot is a test double: the worker is part of
                # the simulated state unless the caller says otherwise.
                "worker_running": bool(raw.get("worker_running", True)),
                "remaining_games": remaining,
                "started_at": started,
            }
        if self._prediction_guard is not None:
            try:
                in_flight = bool(self._prediction_guard())
            except Exception:
                in_flight = False
            return {
                "in_flight": in_flight,
                "worker_running": False,
                "remaining_games": None,
                "started_at": None,
            }
        try:
            from .corner_boundary import prediction_snapshot
            from .trading.soren_output import resolve_soren_root

            raw = prediction_snapshot(resolve_soren_root(self.g) / "tmp/state")
        except Exception:
            return self._empty_prediction()
        if not isinstance(raw, dict):
            return self._empty_prediction()
        return {
            "in_flight": bool(raw.get("in_flight")),
            "worker_running": bool(raw.get("worker_running")),
            "remaining_games": raw.get("remaining_games"),
            "started_at": raw.get("started_at"),
        }

    def _prediction_worker_running(self):
        """True while the prediction worker can still create a prediction."""
        if self._prediction_state is not None:
            return bool(self._prediction_snapshot().get("worker_running"))
        if self._prediction_guard is not None:
            # The legacy bool injector cannot distinguish a stopped worker;
            # pending is a new state, so keep it off for those tests.
            return False
        try:
            from .corner_boundary import prediction_worker_running
            from .trading.soren_output import resolve_soren_root

            return bool(prediction_worker_running(resolve_soren_root(self.g) / "tmp/state"))
        except Exception:
            return False

    def _prediction_pending_after_slot(self, state, now):
        """True during the short window where the next prediction starts first."""
        if self.prediction_handoff_seconds <= 0:
            return False
        result = state.get("last_result")
        if not isinstance(result, dict):
            return False
        if result.get("status") not in NOTICE_SPOKEN_STATUSES:
            return False
        try:
            ended = timestamp(result.get("at"))
        except Exception:
            return False
        if not 0 <= now - ended <= self.prediction_handoff_seconds:
            return False
        snapshot = self._prediction_snapshot()
        if snapshot["in_flight"]:
            return False
        return self._prediction_worker_running()

    def _prediction_hold_expired(self, state, snapshot, now):
        """True when a stuck prediction must stop holding the dispatch."""
        started = snapshot.get("started_at")
        if started is None:
            # No bounded start time: fall back to the slot that ended (the
            # prediction normally starts right after it), then to the first
            # tick that observed the hold. Never invent a deadline from an old
            # result, but never hold forever either.
            result = state.get("last_result")
            if isinstance(result, dict):
                try:
                    started = timestamp(result.get("at"))
                except Exception:
                    started = None
        if started is None:
            since = state.get("prediction_hold_since")
            if (type(since) not in (int, float) or isinstance(since, bool)
                    or not math.isfinite(since) or since <= 0):
                since = now
                state["prediction_hold_since"] = now
            started = since
        if self.prediction_hold_wait_seconds <= 0:
            return True
        return now - started > self.prediction_hold_wait_seconds

    def _prediction_dispatch_hold(self, state, now):
        """Return a wait reason while a prediction owns the next auto slot.

        Only an automatic dispatch is held: a queued/manual reservation keeps
        its operator contract. The prediction deadline is a safety valve; when
        it is exceeded the normal boundary path runs and can still expire.
        """
        notice = corner_notice.read(self.g)
        if (notice is not None and notice.get("hold") == "prediction-pending"
                and notice.get("source") == "auto"):
            return "prediction-handoff"
        snapshot = self._prediction_snapshot()
        if not snapshot["in_flight"]:
            state.pop("prediction_hold_since", None)
            return None
        if self._prediction_hold_expired(state, snapshot, now):
            state["prediction_hold_timeout_at"] = max(
                float(state.get("prediction_hold_timeout_at") or 0), now)
            return None
        return "prediction-hold"

    def _sync_notice(self, state, now, eligible, future_manual=None):
        """Publish (or clear) the advance notice; speak it once after a slot.

        Never raises: a broadcast projection that cannot be written must not
        affect selection, execution or recovery.
        """
        try:
            if state.get("pending") is not None or state.get("manual_pending") is not None:
                corner_notice.clear(self.g)
                return None
            if not self._sorengame_on_air():
                # Another corner or view owns the screen: sorengame is not on.
                corner_notice.clear(self.g)
                return None
            decision = self._next_corner_notice(state, now, eligible, future_manual)
            if decision is None:
                corner_notice.clear(self.g)
                return None
            corner, due_at, source = decision
            # A prediction can hold the slot past its planned clock. That is
            # exactly when the card must stay (the viewer needs to know what
            # is next), so the "too close to promise" withdrawal only applies
            # to a normal slot that is about to start. A short post-corner
            # window announces "予想開始待ち" and lets the prediction start
            # before a clock is promised again.
            snapshot = self._prediction_snapshot()
            hold = None
            remaining = None
            if snapshot["in_flight"]:
                hold = "prediction"
                remaining = snapshot["remaining_games"]
            elif (source == "auto"
                    and timestamp(due_at) - now >= self.prediction_handoff_seconds
                    and self._prediction_pending_after_slot(state, now)):
                hold = "prediction-pending"
            current = corner_notice.read(self.g)
            if (hold is None
                    and timestamp(due_at) - now < corner_notice.MIN_LEAD_SECONDS
                    and (current is None or current.get("corner") != corner)):
                # Too close to promise, and never a fresh promise after the
                # fact: the dispatcher starts it in this or the next tick.
                corner_notice.clear(self.g)
                return None
            record = corner_notice.publish(
                self.g, corner=corner, due_at=due_at, source=source, now=now,
                hold=hold, remaining_games=remaining,
            )
        except Exception:
            return None
        try:
            self._speak_notice_once(state, record, now)
        except Exception:
            pass
        return record

    def _speak_notice_once(self, state, record, now):
        """Speak the notice once for the slot that just ended (best effort)."""
        result = state.get("last_result")
        if not isinstance(result, dict) or record is None or record.get("hold"):
            return
        if result.get("status") not in NOTICE_SPOKEN_STATUSES:
            return
        request_id = result.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return
        if state.get("notice_spoken_for") == request_id:
            return
        try:
            ended_at = timestamp(result.get("at"))
            due_at = timestamp(record.get("due_at"))
        except Exception:
            return
        if not 0 <= now - ended_at <= NOTICE_SPEAK_WINDOW_S:
            return
        if due_at - now < corner_notice.MIN_LEAD_SECONDS:
            return
        # Marked before delivery: a paused or missing queue must not make every
        # following tick retry the same line.
        state["notice_spoken_for"] = request_id
        speech = self._speech
        if speech is None:
            from .trading.soren_output import enqueue_audio_text

            speech = lambda text: enqueue_audio_text(  # noqa: E731
                self.g, text, context="corner_notice",
                dedup_scope=f"corner-notice:{request_id}",
            )
        try:
            speech(corner_notice.speech_text(record, now))
        except Exception:
            return

    def _clear_notice(self):
        try:
            corner_notice.clear(self.g)
        except Exception:
            pass

    def _reconcile_failed_start(self, adapter, reservation, *, manual, now):
        """Prove a failed start rolled back before terminalizing its reservation."""

        reconcile = getattr(adapter, "reconcile_failed_start", None)
        request_id = reservation.get("request_id")
        if not callable(reconcile) or not isinstance(request_id, str):
            return None
        if manual:
            state_file = reservation.get("state_file")
            if not isinstance(state_file, str):
                return None
            reconciled = reconcile(request_id, state_file=state_file)
        else:
            reconciled = reconcile(request_id)
        if not reconciled:
            return None

        # Clamp to the tick's now: a reconcile that writes completed_at a
        # few ms after the tick's now would latch adapter-timestamp (#1064).
        settled_at = min(timestamp(self.clock()), now)
        if settled_at < now:
            raise RotationError("clock regressed", kind="invalid-state")
        resources_released = getattr(adapter, "resources_released", None)
        if callable(resources_released) and not resources_released():
            raise RotationError("pending corner resources are not released",
                                kind="execution-unverified")
        return settled_at

    def _commit_verified_failed_start(self, state, reservation, adapter, *, manual, now):
        """Commit only after the adapter proved the exact start rolled back."""

        settled_at = self._reconcile_failed_start(
            adapter, reservation, manual=manual, now=now
        )
        if settled_at is None:
            return None
        state["last_seen_at"] = settled_at
        return self._resolve_reservation(
            state, reservation, settled_at, manual=manual
        )

    def _corner_game(self, adapter):
        corner = getattr(adapter, "corner", None)
        game = getattr(corner, "game", None)
        return game if isinstance(game, str) and game else None

    def _corner_owned_games(self, adapter):
        corner = getattr(adapter, "corner", None)
        if getattr(corner, "adapter", None) in {"text_game", "kenbun"}:
            return set(getattr(corner, "games", ()) or ())
        game = self._corner_game(adapter)
        return {game} if game is not None else set()

    def _finished_owner(self, adapter, request_id):
        """Prove the corner that still holds the plane has already ended (#2187).

        A shared slot held by a *finished* corner is reclaimable: game-switch
        can quiesce that leftover runtime and switch away from it, which is
        exactly what the next corner does. A slot held by a corner that never
        started, or that may still be live, is not reclaimable.
        """

        if not isinstance(request_id, str) or not request_id or adapter is None:
            return False
        try:
            observations = list(adapter.observations())
        except Exception:
            return False
        for raw in observations:
            if not isinstance(raw, dict) or raw.get("rotation_request_id") != request_id:
                continue
            status = raw.get("status")
            if status in {"completed", "interrupted", "expired", "idle"}:
                return True
            if status == "failed":
                # A failed *end* records the run it finished; a failed start
                # never started and must keep its fail-closed latch.
                return raw.get("started_at") is not None
        return False

    def _leftover_corner_game(self, adapter, reservation):
        """True when the plane is held by this corner's own, already ended run."""

        games = self._corner_owned_games(adapter)
        request_id = (reservation or {}).get("request_id")
        if not games or not isinstance(request_id, str) or not request_id:
            return False
        manager = getattr(adapter, "manager", None)
        store = getattr(manager, "store", None)
        if store is None:
            return False
        try:
            with store.lock(exclusive=False):
                canonical, missing = store.canonical.load()
        except Exception:
            return False
        if missing or not isinstance(canonical, dict):
            return False
        active = canonical.get("active")
        if not isinstance(active, dict) or active.get("game") not in games:
            return False
        return self._finished_owner(adapter, request_id)

    def _slot_reusable(self, adapter, reservation):
        """Prove the shared program slot is free of one failed request (#2187).

        A failed corner is released only when the shared plane itself proves it
        holds nothing from this request: canonical is settled on a stable
        runtime that is not this corner's game, nothing is in flight
        (operation/request/deadline/candidate/previous/retiring), the exact
        request's receipt is terminal or absent, no queued FIFO row carries it,
        and the adapter's own resource-release contract passes. Any unknown,
        unreadable or differently-owned state fails closed.
        """
        request_id = (reservation or {}).get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return False
        manager = getattr(adapter, "manager", None)
        store = getattr(manager, "store", None)
        if store is None:
            return False
        try:
            with store.lock(exclusive=False):
                canonical, missing = store.canonical.load()
                receipt = store.receipts.load(request_id)
                queued_fn = getattr(store.receipts, "queued", None)
                queued = queued_fn() if callable(queued_fn) else None
        except Exception:
            return False
        if missing or not isinstance(canonical, dict):
            return False
        if canonical.get("phase") not in {"idle", "ready"}:
            return False
        if canonical.get("operation") is not None or canonical.get("request_id") is not None:
            return False
        if canonical.get("deadline_at") is not None:
            return False
        if (canonical.get("candidate") is not None
                or canonical.get("previous") is not None
                or canonical.get("retiring")):
            return False
        active = canonical.get("active")
        if not isinstance(active, dict):
            return False
        if any(not isinstance(active.get(key), str) or not active[key]
               for key in ("game", "runtime_id", "lease_id")):
            return False
        if type(active.get("generation")) is not int or active["generation"] < 1:
            return False
        games = self._corner_owned_games(adapter)
        if active["game"] in games:
            # The plane still owns this corner's game. That is reusable only
            # when the corner that owns it has already ended: a finished
            # runtime is a leftover game-switch can quiesce and switch away
            # from, so the rotation must not stop for it (#2187). A corner that
            # never started or may still be live is never reclaimed.
            if not self._finished_owner(adapter, request_id):
                return False
        if isinstance(receipt, dict) and receipt.get("status") not in TERMINAL_RECEIPT_STATUSES:
            return False
        if isinstance(queued, list):
            for row in queued:
                if isinstance(row, dict) and row.get("request_id") == request_id:
                    return False
        released = getattr(adapter, "resources_released", None)
        if callable(released):
            try:
                if not released():
                    return False
            except Exception:
                return False
        return True

    def _record_failed_corner(self, state, reservation, *, resolution, error_kind, now,
                              reason_code=None):
        """Append one bounded, fixed-shape anomaly row for an operator to fix."""

        rows = state.get("failed_corners")
        if not isinstance(rows, list):
            rows = []
        rows.append({
            "corner": reservation.get("corner"),
            "request_id": reservation.get("request_id"),
            "at": now,
            "resolution": resolution if resolution in FAILED_CORNER_RESOLUTIONS else "recovery-required",
            "reason_code": (reason_code if reason_code in FAILED_CORNER_REASONS else
                            (RELEASED_REASON if resolution == "released-unverified"
                             else "execution-or-state-unverified")),
            "error_kind": error_kind if error_kind in ERROR_KINDS else "unexpected",
        })
        state["failed_corners"] = rows[-FAILED_CORNER_LIMIT:]

    def _record_timetable_skip(self, state, corner, reason, now):
        """Append one bounded fixed-shape row for a consumed timetable skip.

        A skip is not use history: recording it in ``history`` would reset the
        rolling cooldown for a corner that never started.  This ledger exists
        only so a silently discarded fixed-round promise can be reconstructed.
        """
        if reason not in TIMETABLE_SKIP_REASONS:
            return
        rows = state.get("timetable_skips")
        if not isinstance(rows, list):
            rows = []
        rows.append({"corner": corner, "reason": reason, "at": now})
        state["timetable_skips"] = rows[-TIMETABLE_SKIP_LIMIT:]

    def _record_failed_corner_once(self, state, reservation, *, resolution, error_kind, now,
                                   reason_code=None):
        """Record the anomaly only once per request.

        The latch is re-evaluated every tick, so the failure must stay
        diagnosable without appending a row per minute (#2187).
        """

        request_id = reservation.get("request_id")
        rows = state.get("failed_corners")
        if isinstance(rows, list) and any(
                isinstance(row, dict) and row.get("request_id") == request_id
                for row in rows):
            return
        self._record_failed_corner(state, reservation, resolution=resolution,
                                   error_kind=error_kind, now=now, reason_code=reason_code)

    def _auto_restore_budget(self, state, pending, now):
        """Return (allowed, record) for the bounded timer restore replay.

        The budget belongs to one pending request: a new reservation starts a
        fresh budget, and the attempt count plus the next allowed time are
        durable so a restart cannot turn the cap into an unbounded loop.
        """

        record = state.get("auto_restore")
        if (not isinstance(record, dict)
                or record.get("request_id") != pending.get("request_id")):
            record = {"request_id": pending.get("request_id"),
                      "corner": pending.get("corner"),
                      "attempts": 0,
                      "next_attempt_at": now,
                      "last_status": None,
                      "last_detail": None,
                      "exhausted_recorded": False}
            state["auto_restore"] = record
        attempts = record.get("attempts")
        if type(attempts) is not int or attempts < 0:
            attempts = 0
            record["attempts"] = 0
        if attempts >= AUTO_RESTORE_ATTEMPT_LIMIT:
            return False, record
        next_at = record.get("next_attempt_at")
        if isinstance(next_at, (int, float)) and not isinstance(next_at, bool) and now < next_at:
            return False, record
        return True, record

    def _run_auto_restore_recovery(self, state, pending, adapter, now, *, manual=False):
        """Replay the reviewed restore recovery once, inside its own budget.

        Returns a settled outcome when the replay made the reservation
        committable; otherwise ``None`` keeps the latch and the next tick
        retries after the backoff (until the cap records the exhaustion).
        """

        runner = getattr(adapter, "recover_failed_restore", None)
        if not callable(runner):
            return None
        # A plane parked in a terminal phase makes every restore replay a
        # deterministic noop or queued answer: the replay never performs
        # canonical recovery itself, so running it now only burns this
        # request's bounded attempts and can leave a misleading
        # ``restore-recovery-exhausted`` row behind (#2479). The plane
        # recovery below owns the parked phase; the durable budget (attempt
        # count and backoff per request) is spent only once the replay can
        # actually land.
        plane_phase = self._plane_phase(adapter)
        if plane_phase in AUTO_PLANE_RECOVERY_PHASES:
            # docich#6029: this early return used to spend nothing and record
            # nothing, so a stalled corner showed only repeated noops in the
            # audit trail and the reason could not be reconstructed. Keep the
            # skip (and the phase that caused it) in the request's durable
            # record without touching the attempt budget.
            # Kept out of ``auto_restore`` itself: that record owns the replay
            # budget, and a parked plane must not burn or reset it (#2479).
            state['auto_restore_skip'] = {
                'request_id': pending.get('request_id'),
                'corner': pending.get('corner'),
                'reason': 'plane_phase_parked',
                'plane_phase': (plane_phase if isinstance(plane_phase, str) else None),
                'at': now,
            }
            return None
        allowed, record = self._auto_restore_budget(state, pending, now)
        if not allowed:
            attempts = record.get("attempts")
            if (type(attempts) is int and attempts >= AUTO_RESTORE_ATTEMPT_LIMIT
                    and not record.get("exhausted_recorded")):
                record["exhausted_recorded"] = True
                state["auto_restore"] = record
                self._record_failed_corner(
                    state, pending, resolution="recovery-required",
                    error_kind=state.get("error_kind") or "execution-unverified", now=now,
                    reason_code="restore-recovery-exhausted",
                )
            return None
        try:
            recovered = runner()
        except Exception:
            recovered = None
        status = getattr(recovered, "status", None) if recovered is not None else None
        if status is None and isinstance(recovered, str):
            status = recovered
        detail = getattr(recovered, "detail", None) if recovered is not None else None
        attempts = int(record.get("attempts") or 0) + 1
        record.update(attempts=attempts,
                      last_status=status if status in AUTO_RESTORE_STATUSES else
                      ("none" if status is None else "unknown"),
                      # The fixed detail code is what separates an unproven
                      # replay from a non-candidate (#2479); free text stays
                      # out of the durable record.
                      last_detail=(detail if detail in AUTO_RESTORE_DETAILS else
                                   ("unknown" if isinstance(detail, str) and detail
                                    else None)),
                      next_attempt_at=now + AUTO_RESTORE_BACKOFF_SECONDS[
                          min(attempts, len(AUTO_RESTORE_BACKOFF_SECONDS)) - 1])
        state["auto_restore"] = record
        try:
            return self._commit_verified_failed_start(
                state, pending, adapter, manual=manual, now=now
            )
        except Exception:
            return None

    def _auto_plane_recovery_budget(self, state, reservation, now):
        """Return (allowed, record) for the bounded plane-recovery replay.

        The budget belongs to one reservation: a new request starts a fresh
        budget, and the attempt count plus the next allowed time are durable so
        a restart cannot turn the cap into an unbounded recovery loop.
        """

        record = state.get("auto_plane_recovery")
        if (not isinstance(record, dict)
                or record.get("request_id") != reservation.get("request_id")):
            record = {"request_id": reservation.get("request_id"),
                      "corner": reservation.get("corner"),
                      "attempts": 0,
                      "next_attempt_at": now,
                      "last_status": None,
                      "exhausted_recorded": False}
            state["auto_plane_recovery"] = record
        attempts = record.get("attempts")
        if type(attempts) is not int or attempts < 0:
            attempts = 0
            record["attempts"] = 0
        if attempts >= AUTO_PLANE_RECOVERY_ATTEMPT_LIMIT:
            return False, record
        next_at = record.get("next_attempt_at")
        if isinstance(next_at, (int, float)) and not isinstance(next_at, bool) and now < next_at:
            return False, record
        return True, record

    def _plane_phase(self, adapter):
        """Read the shared plane's phase without taking its writer lock."""

        store = getattr(getattr(adapter, "manager", None), "store", None)
        if store is None:
            return None
        try:
            with store.lock(exclusive=False):
                canonical, missing = store.canonical.load()
        except Exception:
            return None
        if missing or not isinstance(canonical, dict):
            return None
        phase = canonical.get("phase")
        return phase if isinstance(phase, str) else None

    def _run_auto_plane_recovery(self, state, reservation, adapter, now):
        """Run at most one reviewed plane recovery for a parked failure.

        Only a stable terminal canonical phase is touched: an in-flight switch
        has its own driver and must not be raced. The coordinator recovery is
        the same reviewed path the owner runs by hand (it never starts a
        corner), and every attempt is bounded and durable. Returns True when an
        attempt ran so the caller can re-prove the slot.
        """

        coordinator = getattr(getattr(adapter, "manager", None), "coordinator", None)
        if not callable(getattr(coordinator, "recover", None)):
            return False
        if self._plane_phase(adapter) not in AUTO_PLANE_RECOVERY_PHASES:
            return False
        allowed, record = self._auto_plane_recovery_budget(state, reservation, now)
        if not allowed:
            return False
        try:
            result = coordinator.recover(timeout_s=AUTO_PLANE_RECOVERY_TIMEOUT_S)
        except Exception:
            result = None
        status = getattr(result, "status", None) if result is not None else None
        if status is None and isinstance(result, str):
            status = result
        attempts = int(record.get("attempts") or 0) + 1
        record.update(attempts=attempts,
                      last_status=status if isinstance(status, str) and status else "unknown",
                      next_attempt_at=now + AUTO_PLANE_RECOVERY_BACKOFF_SECONDS[
                          min(attempts, len(AUTO_PLANE_RECOVERY_BACKOFF_SECONDS)) - 1])
        state["auto_plane_recovery"] = record
        if attempts >= AUTO_PLANE_RECOVERY_ATTEMPT_LIMIT and not record.get("exhausted_recorded"):
            record["exhausted_recorded"] = True
            self._record_failed_corner_once(
                state, reservation, resolution="recovery-required",
                error_kind=state.get("error_kind") or "execution-unverified", now=now,
            )
        return True

    def _mark_released_request(self, state, corner, request_id, now):
        """Remember one released failure per corner so `_observe` can skip it.

        The audit list is bounded, but a stale BUSY record can outlive it; the
        per-corner row is what keeps the rotation moving until another owner
        genuinely takes the shared slot.
        """

        released = state.get("released_requests")
        if not isinstance(released, dict):
            released = {}
        allowed = set(self.adapters) | set((state.get("known_corners") or {}))
        released = {key: value for key, value in released.items() if key in allowed}
        released[corner] = {"request_id": request_id, "at": now}
        if len(released) > RELEASED_CORNER_LIMIT:
            for key in sorted(released, key=lambda k: released[k].get("at", 0))[
                    :len(released) - RELEASED_CORNER_LIMIT]:
                released.pop(key, None)
        state["released_requests"] = released

    def _release_program_owner(self, adapter):
        """Clear the stale program registry row naming a released corner (#2282).

        Never raises: the release itself is already settled, and a row that
        cannot be cleared only keeps the existing (fixed) blocking behaviour.
        """
        state_path = getattr(adapter, "state_path", None)
        if state_path is None:
            return False
        try:
            from .corner_boundary import release_program_owner
            return release_program_owner(self.g, state_path)
        except Exception:
            return False

    def _record_released_settle_outcome(self, state, corner_id, request_id, outcome, now):
        """Keep the last settle answer per corner, durably (#2479).

        ``released-owner-unretired`` alone cannot tell a deferred retirement
        (``None``: proved, retried next tick) from an owner no hook can ever
        retire (``False``). The per-corner row mirrors
        ``released_requests``: one bounded entry per corner, dropped once the
        corner leaves the adapter and the known-corner records.
        """

        rows = state.get("released_settle_outcomes")
        if not isinstance(rows, dict):
            rows = {}
        allowed = set(self.adapters) | set((state.get("known_corners") or {}))
        rows = {key: value for key, value in rows.items() if key in allowed}
        rows[corner_id] = {
            "request_id": request_id,
            "at": now,
            "outcome": ("retired" if outcome is True
                        else "deferred" if outcome is None
                        else "unretirable"),
        }
        state["released_settle_outcomes"] = rows

    @staticmethod
    def _settle_released_failure(adapter, request_id):
        """Ask the adapter to retire a released owner and read its answer.

        ``True`` means the owner is retired. ``None`` means the adapter proved
        the release but cannot retire the owner yet, so the shared state file
        must stay out of selection and the same settle is retried. ``False``
        (also for an adapter without the hook, or a raising one) means the
        owner stays on the file: the released failure is skipped for other
        corners, but this shared state file stays out of selection so a
        failing re-dispatch cannot evict the release evidence (#3682).
        """

        settle = getattr(adapter, "settle_released_failure", None)
        if not callable(settle):
            return False
        try:
            outcome = settle(request_id)
        except Exception:
            return False
        if outcome is True or outcome is False or outcome is None:
            return outcome
        return False

    def _release_failed_corner(self, state, reservation, adapter, *, error_kind, now,
                               base_unrestored=False, manual=False):
        """Settle an unproven failure without stopping the rotation.

        Only the shared-slot proof gates this. Adapters may retire their own
        failed owner after rechecking that proof; the failed rotation remains
        in the audit either way.
        The failed use is recorded in history so the rolling cooldown applies
        and the corner returns at its normal cadence. ``base_unrestored`` marks
        the case where the plane was reclaimed from a finished corner whose own
        game could not be restored, so the operator can still fix the base.
        A released manual reservation is dropped from ``manual_pending`` only;
        its request and failure stay in the audit, so an operator can still see
        that the start did not run.
        """

        # docich#6029: ask the adapter to retire the released owner *before*
        # the ledger row is written. The old order recorded
        # ``released-unverified`` and only then settled, so a settle that
        # succeeded in the same tick still left the audit claiming the release
        # was unproven (11-26: nethack_corner.json ended ``interrupted`` with
        # ``released-failure-after-corner-finished`` while the row said
        # ``released-unverified``). ``released`` states exactly what the
        # adapter proved; ``None``/``False`` keep the old wording.
        settled = self._settle_released_failure(adapter, reservation.get("request_id"))
        resolution = "released" if settled is True else "released-unverified"
        self._record_failed_corner(state, reservation, resolution=resolution,
                                   error_kind=error_kind, now=now,
                                   reason_code="base-game-unrestored" if base_unrestored else None)
        self._mark_released_request(state, reservation["corner"], reservation.get("request_id"), now)
        # The registry is the only thing the shared program slot reads, and it
        # still names this corner's own state file. Leaving the row there makes
        # ``_owner_free`` observe the untouched ``failed`` record as BUSY and
        # livelock every later corner for as long as the release stands
        # (#2282). The slot proof above already established that nothing from
        # this request is in flight, so the row is stale by construction.
        self._release_program_owner(adapter)
        state["history"].append(dict(corner=reservation["corner"], at=now, source="failure"))
        if manual:
            state["manual_pending"] = None
        else:
            state["pending"] = None
        self._sweep_orphaned_auto_restore(state)
        state.pop("auto_plane_recovery", None)
        # Advance the watermark exactly like the operator recovery does: a long
        # latch must not fall into the clock-gap quarantine below (#986).
        state["last_seen_at"] = now
        state.update(status="waiting", reason=RELEASED_REASON,
                     next_due_at=now,
                     last_result={"corner": reservation["corner"],
                                  "request_id": reservation["request_id"],
                                  "status": "unverified", "at": now})
        return {"status": "waiting", "corner": reservation["corner"],
                "reason": RELEASED_REASON, "result": "unverified"}

    def _auto_resume_budget(self, state, reservation, now):
        """Return (allowed, record) for the bounded execution resume.

        The budget belongs to one reservation: a new request starts a fresh
        budget, and the attempt count plus the next allowed time are durable
        so a restart cannot turn the cap into an unbounded loop.
        """

        record = state.get("auto_resume")
        if (not isinstance(record, dict)
                or record.get("request_id") != reservation.get("request_id")):
            record = {"request_id": reservation.get("request_id"),
                      "corner": reservation.get("corner"),
                      "attempts": 0,
                      "next_attempt_at": now,
                      "exhausted_recorded": False}
            state["auto_resume"] = record
        attempts = record.get("attempts")
        if type(attempts) is not int or attempts < 0:
            attempts = 0
            record["attempts"] = 0
        if attempts >= AUTO_RESUME_ATTEMPT_LIMIT:
            return False, record
        next_at = record.get("next_attempt_at")
        if isinstance(next_at, (int, float)) and not isinstance(next_at, bool) and now < next_at:
            return False, record
        return True, record

    def _release_for_execution_resume(self, state, reservation, adapter, now, *, manual=False):
        """Unlatch a reservation whose corner execution is provably undriven.

        The latch is written only after ``execute()`` raised or the process
        died, so a non-terminal owner row for this exact request can no
        longer have a live driver: re-entering the reservation through the
        normal tick replays the corner's own crash-resume state machine
        (``run_rotation`` resumes ``starting``/``active``/``restoring``)
        instead of losing the slot. The proof is the same one the
        post-crash resume relies on. Bounded per request; exhaustion keeps
        the latch exactly like before.
        """

        if adapter is None:
            return None
        request_id = reservation.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return None
        try:
            rows = list(adapter.observations())
        except Exception:
            return None
        owned = [raw for raw in rows
                 if isinstance(raw, dict) and raw.get("rotation_request_id") == request_id]
        if not any(raw.get("status") in AUTO_RESUME_OWNER_STATUSES for raw in owned):
            return None
        allowed, record = self._auto_resume_budget(state, reservation, now)
        if not allowed:
            return None
        record["attempts"] += 1
        backoff = AUTO_RESUME_BACKOFF_SECONDS[
            min(record["attempts"], len(AUTO_RESUME_BACKOFF_SECONDS)) - 1]
        record["next_attempt_at"] = now + backoff
        record["last_released_at"] = now
        # Hand the unchanged reservation back to the normal tick, exactly like
        # the never-started recovery path does: the dispatch history row keeps
        # the corner inside its rolling cooldown, and the re-execution resumes
        # the corner's own state machine rather than relaunching it.
        state.update(last_seen_at=now, status="waiting", reason="execution-resume")
        return {"status": "waiting", "corner": reservation.get("corner"),
                "reason": "execution-resume", "resumed": True}

    def _auto_release_latch(self, state, now):
        """Try to clear a corner-failure latch without an operator (#2187).

        Returns the tick outcome when the reservation was settled; ``None``
        keeps the latch. Three proofs are tried in order: an exact terminal
        rollback commit, the reviewed bounded restore replay (only for an end
        failure that still owns the corner's game), and the shared slot proof.
        Nothing here starts a corner, drops history or bypasses the program
        slot.

        A manual reservation is retried too (owner decision, 2026-11-16): a
        failed manual start must not stop the rotation until an operator runs
        ``corner-rotation recover``. The reservation is still not dropped
        silently: only the same terminal/slot proofs that release an automatic
        failure may release it, and the release keeps the failure row and the
        cooldown history. A manual corner that is still running (or may be)
        never passes ``_slot_reusable`` and keeps the latch.
        """

        pending = state.get("pending")
        manual = state.get("manual_pending")
        if isinstance(pending, dict) and manual is None:
            reservation, is_manual = pending, False
        elif isinstance(manual, dict) and pending is None:
            reservation, is_manual = manual, True
        else:
            # No reservation, or an inconsistent pair: an operator has to look.
            return None
        adapter = self.adapters.get(reservation.get("corner"))
        if adapter is None:
            return None
        try:
            outcome = self._commit_verified_failed_start(
                state, reservation, adapter, manual=is_manual, now=now
            )
        except Exception:
            outcome = None
        if outcome is not None:
            return outcome
        kind = state.get("error_kind") or "execution-unverified"
        # A finished corner whose own game is still on screen does not block
        # the rotation: the slot is reclaimable. Try the reviewed restore
        # recovery first (bounded by the per-request budget) so the base game
        # stays honest, then hand the slot to the next corner regardless.
        leftover = self._leftover_corner_game(adapter, reservation)
        if leftover:
            replayed = self._run_auto_restore_recovery(
                state, reservation, adapter, now, manual=is_manual
            )
            if replayed is not None:
                return replayed
        if self._slot_reusable(adapter, reservation):
            return self._release_failed_corner(
                state, reservation, adapter, error_kind=kind, now=now,
                base_unrestored=leftover, manual=is_manual,
            )
        # The plane itself may be parked in a terminal failure (the failing
        # switch rolled back into ``failed``). Retry the reviewed coordinator
        # recovery within its own budget; when it settles the plane the next
        # proofs can release the failed corner without an operator.
        if self._run_auto_plane_recovery(state, reservation, adapter, now):
            try:
                outcome = self._commit_verified_failed_start(
                    state, reservation, adapter, manual=is_manual, now=now
                )
            except Exception:
                outcome = None
            if outcome is not None:
                return outcome
            if self._slot_reusable(adapter, reservation):
                return self._release_failed_corner(
                    state, reservation, adapter, error_kind=kind, now=now,
                    base_unrestored=self._leftover_corner_game(adapter, reservation),
                    manual=is_manual,
                )
        outcome = self._release_for_execution_resume(state, reservation, adapter,
                                                     now, manual=is_manual)
        if outcome is not None:
            return outcome
        # Keep the latch, but the failure must stay recorded for the operator
        # even when the tick only re-reads the latch (#2187).
        self._record_failed_corner_once(state, reservation,
                                        resolution="recovery-required",
                                        error_kind=kind, now=now)
        return None

    @staticmethod
    def _expired_capture_has_no_live_owner(reservation, adapter):
        """Prove an expired PNG reservation never entered the manual owner.

        The common rotation lock excludes a live manual dispatcher. Still
        require the exact manual state's adapter and a read lock on its shared
        GameSwitch ledger; busy, missing, malformed, or unknown state is not
        enough evidence to release the slot.
        """
        if adapter is None:
            return False
        resolve_state = getattr(adapter, "_manager_for_state_file", None)
        if not callable(resolve_state):
            return False
        manager = resolve_state(reservation.get("state_file"))
        if manager is None or getattr(manager, "state_path", None) is None:
            return False
        if manager.state_path.name != reservation.get("state_file"):
            return False
        store = getattr(manager, "store", None)
        if store is None:
            return False
        try:
            from .game_switch import GameSwitchBusyError
            with store.lock(exclusive=False):
                canonical, _migrated = store.canonical.load()
            return canonical.get("phase") in {"idle", "ready"}
        except (GameSwitchBusyError, OSError, ValueError, KeyError, TypeError):
            return False

    def _reconcile_broadcast_yield(self, state, *, mutations_allowed=True):
        """ADR 0009 段階 4: allowlist 対象コーナー占有中は broadcast yield を活性化する。

        観測ベースの reconcile（状態機械に介入しない）:
        - pending / manual_pending の予約があって yield 決定が出るコーナーなら活性化、
          それ以外では非活性化する。activate は TTL つきで、万が一 deactivate を
          逃しても状態は自然に失効する（fail-closed）。
        - 既定 OFF (YieldConfig.enabled=False) では決定が常に legacy になり、
          ドライバ呼び出しは一度も発生しない。従来挙動は一切変わらない。
        - すべての失敗は飲み込む: rotation の tick を止めてはいけない。
        """
        try:
            from .yield_mode import YieldConfig, decide_corner_yield
            config = YieldConfig.from_env()
            if not config.enabled:
                # #7525: 緊急ロールバックで SOREN_YIELD_MODE_ENABLED を戻しても、
                # 活性中の broadcast_yield.json は最大 TTL（既定6時間）残り、
                # game_switch の drain/stop スキップが効き続けていた。無効化時は
                # 活性な状態を解除してから抜ける。ただし lock 未取得の read-only
                # reconcile では解除せず、lock 保持経路へ委ねる。ファイル不在では
                # deactivate は無副作用なので、既定 OFF の運用では何も変わらない。
                from . import yield_driver
                if mutations_allowed and yield_driver.yield_active():
                    yield_driver.deactivate_yield()
                return
            corner = None
            for key in ("pending", "manual_pending"):
                reservation = state.get(key)
                if isinstance(reservation, dict) and reservation.get("corner"):
                    corner = reservation["corner"]
                    break
            adapter = None
            game = None
            if corner:
                for spec in (getattr(self, "catalog", None) or ()):
                    if spec.id == corner:
                        adapter = spec.adapter
                        game = getattr(spec, "game", None)
                        break
            else:
                g = getattr(self, "g", None)
                state_dir = getattr(g, "state_dir", None)
                if state_dir:
                    try:
                        from .game_switch import GameSwitchStore
                        store = GameSwitchStore(Path(state_dir))
                        with store.lock(exclusive=False):
                            canonical, _migrated = store.canonical.load()
                    except Exception:
                        return
                    phase = canonical.get("phase")
                    if phase == "idle":
                        corner = None
                    elif phase == "ready":
                        active = canonical.get("active")
                        active_game = active.get("game") if isinstance(active, dict) else None
                        if (not isinstance(active_game, str) or not active_game
                                or active_game == "sorengame"):
                            corner = None
                        else:
                            matches = []
                            for spec in (getattr(self, "catalog", None) or ()):
                                spec_adapter = getattr(spec, "adapter", None)
                                if spec_adapter in {"text_game", "kenbun"}:
                                    matched = active_game in (getattr(spec, "games", None) or ())
                                else:
                                    matched = getattr(spec, "game", None) == active_game
                                if matched:
                                    matches.append(spec)
                            if len(matches) > 1:
                                return
                            if len(matches) == 1:
                                corner = matches[0].id
                                adapter = matches[0].adapter
                                game = getattr(matches[0], "game", None)
                    else:
                        return
            decision = decide_corner_yield(corner or "", config, adapter=adapter)
            from . import yield_driver
            current = yield_driver.read_yield_state()
            if decision.yields:
                # 既に活性でもコーナーまたは pip 指定が変わったなら張り直す
                # （activate は冪等に上書きする）。pip_mode=show のコーナーへ
                # 切り替わったのに hidden のまま残る事故を防ぐ。
                wants_rect = decision.pip_rect if decision.pip_mode == "show" else None
                current_rect = current.get("pip_rect") if current.get("pip_mode") == "show" else None
                target_changed = (
                    (not current)
                    or current.get("corner") != decision.corner
                    or current_rect != wants_rect
                    or (game and current.get("game") != game)
                )
                if target_changed:
                    # docich#7599: ロック未取得の already-running 経路（state={}）では
                    # pending が見えず corner=None に倒れるため、activate/deactivate を
                    # 呼ぶとロック保持中の正当な切替と競合する。read-only 経路では
                    # ロック保持者に譲り、activate/deactivate は行わない。
                    if mutations_allowed:
                        if (current
                                and current.get("corner") == decision.corner
                                and current_rect == wants_rect
                                and game
                                and current.get("game") != game):
                            # game キーの欠損・ずれだけなら activate（Twitch
                            # 予想キャンセル・pip ensure）を飛ばして状態だけ
                            # 直列化して補正する。旧 control script が game を
                            # 残さない混在期に毎 tick activate が走るのを防ぐ。
                            patched = yield_driver.set_yield_state_game(
                                decision.corner, game)
                            if not patched.ok:
                                yield_driver.activate_yield(
                                    decision.corner,
                                    pip_mode=decision.pip_mode,
                                    pip_rect=decision.pip_rect,
                                    game=game,
                                )
                        else:
                            yield_driver.activate_yield(
                                decision.corner,
                                pip_mode=decision.pip_mode,
                                pip_rect=decision.pip_rect,
                                game=game,
                            )
                elif yield_driver.yield_renewal_due(current):
                    res = yield_driver.renew_yield(decision.corner)
                    # renew 失敗時の activate 復帰もロック保持経路に限る。
                    if not res.ok and mutations_allowed:
                        yield_driver.activate_yield(
                            decision.corner,
                            pip_mode=decision.pip_mode,
                            pip_rect=decision.pip_rect,
                            game=game,
                        )
            else:
                if current and mutations_allowed:
                    yield_driver.deactivate_yield()
        except Exception:
            return

    def tick(self):
        # The stream's title/category are announced by a game-switch commit,
        # but nothing commits a runtime restored outside the plane (failed
        # restore, manual ``failed -> idle`` repair, re-started background
        # game, corner stop back to no seat).  Without this the displaced
        # corner's metadata stays on air indefinitely (#2673).  Divergence-only
        # and best-effort: it must never block a rotation tick.
        try:
            from .stream_category import reconcile_stream_metadata
            reconcile_stream_metadata(self.g)
        except Exception:
            pass
        # The live run owns prediction creation (run-side agent primary). This
        # timer is the fallback: when the canonical active Hanjuku runtime has
        # a fresh observed run, tick_active adopts its identity and can create
        # the round even if the corner observe loop never started. With no live
        # run it behaves exactly like the old identity-less settlement tick.
        # Resolved through the hot-load trampoline (#3838) so a predictions
        # deploy reaches the long-lived corner worker without a restart.
        from . import hanjuku_hotload  # family: original-only
        from .soren_predictions import tick as soren_prediction_tick
        prediction_module = hanjuku_hotload.module('hanjuku_predictions')
        prediction_tick = getattr(prediction_module, 'tick_active', None)
        if callable(prediction_tick):
            prediction_tick(self.g)
        else:
            # Rolling deploy: an older hot-loaded copy has no adoption entry.
            prediction_module.tick(self.g)
        # 予想王 (#933): Soren の resolve 済み row を台帳へ記録する。best-effort で、
        # 失敗しても rotation の tick は止めない。
        soren_prediction_tick(self.g)
        # Speedrun RTA wager: this timer settles it after the corner retreats,
        # even with rotation disabled. Best-effort; never blocks a tick.
        try:
            from .hanjuku_speedrun.rta import predictions as rta_predictions
            rta_predictions.tick(self.g)
        except Exception:
            pass
        if not rotation_enabled(self.g):
            self._clear_timetable_projection()
            return {"status": "disabled"}
        with self.locked() as acquired:
            if not acquired:
                # 他の tick / 子プロセスが corner-rotation.lock を保持中でも、
                # game_switch.json の canonical state から yield の TTL 延長・
                # 自己復旧だけは best-effort で継続する。
                self._reconcile_broadcast_yield({}, mutations_allowed=False)
                return {"status": "waiting", "reason": "already-running"}
            now = timestamp(self.clock())
            state = self.load(now)
            if self.schedule_mode != "interval" or self._active_boost_ids(now):
                state.pop("timetable", None)
            self._remember_catalog(state)
            # Terminal corner state invalidates the durable records a dead run
            # left behind: a stale stop marker must not instantly stop the next
            # run on the same file, and a released replay budget is no longer
            # actionable (#4226). Both sweeps run before the latch path so a
            # recovery_required tick cleans them too.
            self._sweep_terminal_stop_requests()
            self._sweep_orphaned_auto_restore(state)
            self._reconcile_broadcast_yield(state)
            if state["status"] == "recovery_required":
                # A corner failure must not stop the other corners once the
                # shared slot is provably free; the timer retries this every
                # tick, so a latch usually clears itself without an operator.
                outcome = self._auto_release_latch(state, now)
                # The retry can add the durable anomaly row and the bounded
                # restore-replay budget, so persist even when it keeps the latch.
                self.save(state)
                if outcome is None:
                    # A latched rotation cannot promise a start time.
                    self._clear_notice()
                    self._clear_timetable_projection()
                    return {"status": "recovery_required", "reason": state.get("reason")}
            future_manual = self._import_manual_queue(state, now)
            if now < state["last_seen_at"]:
                self._clear_notice()
                self._clear_timetable_projection()
                return self._wait(state, "clock-regressed")
            last_alive = self._last_proven_alive_at(state)
            if last_alive is None or now - last_alive > DAY:
                # A large jump is indistinguishable from downtime without a
                # trusted time source: quarantine one full day, don't erase use.
                # A slot parked in this process is not downtime; its heartbeat
                # proves the process was alive until the restart, and a slot
                # that ran past the window leaves fresh ledger rows proving
                # the same after it resolves.
                if not self._heartbeat_proves_parked_slot(state, now):
                    state["clock_hold_until"] = now + DAY
            state["last_seen_at"] = now
            if now < state.get("clock_hold_until", 0):
                self._clear_notice()
                self._clear_timetable_projection()
                return self._wait(state, "clock-gap-quarantine")
            try:
                manual = state.get("manual_pending")
                # A diagnostic profile is a one-shot authorization, not a
                # standing preference on the durable manual reservation. Never
                # dispatch it after its short window; release only when the
                # exact manual owner and GameSwitch ledger prove it never began.
                if (manual is not None
                        and manual.get("capture_profile") == "rejected_png_v1"
                        and now > timestamp(manual["capture_profile_expires_at"])):
                    adapter = self.adapters.get(manual.get("corner"))
                    outcome = self._commit_verified_failed_start(
                        state, manual, adapter, manual=True, now=now
                    )
                    if outcome is not None:
                        self.save(state)
                        return outcome
                    owned = ([raw for raw in adapter.observations()
                              if raw.get("rotation_request_id") == manual.get("request_id")]
                             if adapter is not None else [])
                    finished = any(raw.get("status") in TERMINAL for raw in owned)
                    started_in_window = any(
                        raw.get("status") in BUSY and raw.get("started_at") is not None
                        and timestamp(raw["started_at"]) <= timestamp(manual["capture_profile_expires_at"])
                        for raw in owned
                    )
                    if not finished and not started_in_window:
                        if (owned or self._observe(state, now)
                                or not self._expired_capture_has_no_live_owner(manual, adapter)):
                            return self._wait(state, "manual-capture-profile-expired")
                        state["manual_pending"] = None
                        state.update(status="ready", reason=None,
                                     last_result={"corner": manual["corner"],
                                                  "request_id": manual["request_id"],
                                                  "status": "expired", "at": now})
                        manual = None
                # A failed switch may leave a retro start and its manual slot
                # parked even after game-switch has returned to the old game.
                # Only the game adapter can prove the exact terminal receipt
                # and stable canonical owner; never infer this from age alone.
                if manual is not None:
                    adapter = self.adapters.get(manual.get("corner"))
                    manager = getattr(adapter, "manager", None)
                    run_rotation = getattr(manager, "run_rotation", None)
                    state_path = getattr(adapter, "state_path", None)
                    if (callable(run_rotation) and state_path is not None
                            and state_path.name == manual.get("state_file")):
                        owned = [raw for raw in adapter.observations()
                                 if raw.get("rotation_request_id") == manual.get("request_id")]
                        if len(owned) > 1:
                            raise RotationError("ambiguous restoring manual owner",
                                                kind="execution-unverified")
                        if owned and owned[0].get("status") == "restoring":
                            # Replay the exact reservation through the common
                            # program-slot and GameSwitchCoordinator gates.
                            with self._slot_heartbeat(manual):
                                resumed = self.executor.execute(adapter, manual)
                            # The slot just proved this process lived through
                            # whatever gap last_seen_at could not record while
                            # the lock was held; keep the watermark truthful.
                            state["last_seen_at"] = max(
                                state["last_seen_at"], timestamp(self.clock()))
                            resumed_status = (resumed if isinstance(resumed, str)
                                              else getattr(resumed, "status", None))
                            if resumed_status in {"completed", "interrupted"}:
                                settled_at = timestamp(self.clock())
                                if settled_at < now:
                                    raise RotationError("clock regressed", kind="invalid-state")
                                now = settled_at
                                outcome = self._resolve_reservation(
                                    state, manual, now, manual=True
                                )
                                self.save(state)
                                return outcome
                            if resumed_status in {"queued", "waiting", "already-running"}:
                                return self._wait(state, "manual-execution-pending")
                            raise RotationError("manual restoring retry unverified",
                                                kind="execution-unverified")
                    outcome = self._commit_verified_failed_start(
                        state, manual, adapter, manual=True, now=now
                    )
                    if outcome is not None:
                        now = state["last_seen_at"]
                        manual = None
                        self.save(state)
                busy = self._observe(state, now)
                if manual is not None:
                    adapter = self.adapters.get(manual.get("corner"))
                    completed = adapter is not None and any(
                        raw.get("rotation_request_id") == manual.get("request_id") and raw.get("status") == "completed"
                        for raw in adapter.observations()
                    )
                    if not completed:
                        return self._wait(state, "manual-request-needs-resume-or-recovery")
                    outcome = self._resolve_reservation(state, manual, now, manual=True)
                    self.save(state)
                    return outcome
                eligible, excluded = self._eligible()
                manual_eligible, _ = self._eligible(include_manual_only=True)
                try:
                    from . import corner_poll
                    corner_poll.tick(self.g, now=now, eligible=eligible)
                except Exception:
                    pass
                interval = self._fixed_round_interval(state, eligible)
                state.update(
                    eligible=eligible, excluded=excluded,
                    # interval_seconds only describes the interval policy; the
                    # queue policy has no cadence (cooldown is the only gate).
                    interval_seconds=interval if self.schedule_mode == "interval" else None,
                )
                pending = state.get("pending")
                # Commit a reviewed queued-manual cancellation before freezing a
                # round or making any dispatch decision with the reservation.
                # The inbox may still hold a future schedule, so refresh the
                # local view after the commit rather than using the pre-cancel
                # copy imported at the top of this tick.
                if not busy:
                    cancel_intent = state.get("queued_manual_cancel")
                    if isinstance(cancel_intent, dict):
                        self._commit_queued_manual_cancel(state, cancel_intent, now)
                        future_manual = self._import_manual_queue(state, now)
                # A fixed round is created as soon as the next automatic corner
                # can be decided, not when the slot is already due.  Its durable
                # save is also the one-shot chat-announcement claim.
                self._ensure_timetable(state, now, eligible, future_manual, busy=busy)
                self._sync_timetable_projection(state, now)
                # Publish (or withdraw) the next-corner notice before any wait
                # or dispatch below, so a promise never outlives its slot.
                self._sync_notice(state, now, eligible, future_manual)
                if busy:
                    # Persist before the wait: the restoring-drive outcome and
                    # history rows collected this tick must not evaporate when
                    # the wedge is exactly what we are trying to observe.
                    self.save(state)
                    return self._wait(state, "other-corner-needs-finish-or-recovery")
                queued = state.get("queued_manual")
                queued_due = True
                if queued is not None and queued.get("trigger_at") is not None:
                    queued_due = now >= timestamp(queued["trigger_at"])
                if pending is None and queued is not None and queued_due:
                    if queued["corner"] not in self.adapters:
                        raise RotationError("queued manual corner removed", kind="catalog-mismatch")
                    if (queued["corner"] not in manual_eligible
                            or not self._pinned_manual_subgame_eligible(queued)):
                        return self._wait(state, "queued-manual-disabled-or-paused")
                    pending = dict(queued, phase="selected", source="manual")
                    state["pending"] = pending
                    state["queued_manual"] = None
                    state["slot"] += 1
                    self.save(state)  # atomically transfer queued ownership
                    self._clear_notice()
                if pending is None:
                    if not eligible:
                        return self._wait(state, "no-enabled-corner")
                    if self.schedule_mode == "interval":
                        immediate_failure_followup = failure_followup_due(state)
                        if state.get("last_slot_at") is not None and not immediate_failure_followup:
                            state["next_due_at"] = self._interval_next_due_at(state, eligible)
                        if immediate_failure_followup:
                            state["next_due_at"] = now
                        if now < state["next_due_at"]:
                            return self._wait(state, "not-due")
                    else:
                        # Queue dispatch: the next eligible corner fires as soon
                        # as the shared slot is free; next_due_at is informational
                        # (now, because the exhausted rotation continues with the
                        # least-cooled corner instead of waiting for a cooldown).
                        state["next_due_at"] = now
                    # An announced/predicted slot is not dispatched into the
                    # prediction boundary: the notice already says it starts
                    # after the prediction (or waits for the prediction to
                    # begin). The normal 10-minute boundary wait would expire
                    # a 48-game prediction, so wait here instead (bounded).
                    hold_reason = self._prediction_dispatch_hold(state, now)
                    if hold_reason is not None:
                        self.save(state)
                        return self._wait(state, hold_reason)
                    # A future manual schedule reserves only its own corner:
                    # automatic rotation may keep using every other eligible
                    # corner, but must not pre-run the scheduled corner itself.
                    reserved_corner = (
                        future_manual.get("corner")
                        if isinstance(future_manual, dict) else None
                    )
                    candidates = self._auto_candidates(
                        state, eligible, now, reserved_corner
                    )
                    cooldown_exempt = False
                    if not candidates:
                        # Every eligible corner is still cooling. Do not idle
                        # until the first cooldown expires: the exhausted
                        # rotation continues with the least-cooled corner in
                        # the next slot (owner decision 2026-11-22). This is
                        # the only case that may start a corner before its
                        # rolling cooldown has elapsed.
                        least_cooled = self._least_cooled_corner(
                            state["history"],
                            _without_corners(eligible, reserved_corner, failure_retry_exclusion(state, eligible)),
                            at=now,
                        )
                        if least_cooled is not None:
                            candidates = [least_cooled]
                            cooldown_exempt = True
                    if not candidates:
                        # Only the reserved manual corner is eligible (its
                        # schedule starts it), or no use history exists yet.
                        trigger_due = None
                        if isinstance(future_manual, dict):
                            trigger_due = timestamp(future_manual["trigger_at"])
                        if trigger_due is not None:
                            state["next_due_at"] = trigger_due
                            return self._wait(state, "scheduled-manual-not-due")
                        return self._wait(state, "all-corners-cooling-down")
                    chosen = None
                    if self._timetable_entries(state):
                        # A fixed round is authoritative once generated; cooldown
                        # ordering was already applied by its shadow simulation.
                        # Entries invalidated by post-freeze manual use, pauses or
                        # catalog changes are consumed as skips only here, never
                        # pre-emptively by the advance notice.
                        chosen, _exhausted, timetable_cooling = self._consume_timetable_choice(
                            state, eligible, reserved_corner, now,
                        )
                        if chosen is not None:
                            cooldown_exempt = timetable_cooling
                    if chosen is None:
                        # The advance notice decided this corner before it was due
                        # (the dashboard has already promised it). Honour that
                        # decision whenever the corner is still a valid candidate;
                        # re-draw only when the candidate set invalidated it.
                        announced = corner_notice.read(self.g)
                        planned = (announced.get("corner")
                                   if announced and announced.get("source") == "auto" else None)
                        chosen = planned if planned in candidates else self._pick(state, candidates)
                    pending = dict(corner=chosen, phase="selected", selected_at=now,
                                   cooldown_exempt=cooldown_exempt,
                                   request_id=str(uuid.uuid5(uuid.NAMESPACE_URL,
                                       f'corner:{state["seed"]}:{state["slot"]}:{chosen}')))
                    state["pending"] = pending
                    state["slot"] += 1
                    self.save(state)  # write-ahead reservation, before any side effect
                    self._sync_timetable_projection(state, now)
                    # The stream leaves sorengame now: withdraw the notice until
                    # the next slot ends and a new one can be decided.
                    self._clear_notice()
                if pending["corner"] not in self.adapters:
                    raise RotationError("pending corner removed from catalog",
                                        kind="catalog-mismatch")
                adapter = self.adapters[pending["corner"]]
                owned = any(raw.get("rotation_request_id") == pending["request_id"]
                            for raw in adapter.observations())
                pending_eligible = manual_eligible if pending.get("source") == "manual" else eligible
                if pending["corner"] not in pending_eligible and not owned:
                    return self._wait(state, "selected-corner-disabled-or-paused")
                if pending["phase"] == "selected":
                    if pending["corner"] not in pending_eligible:
                        return self._wait(state, "selected-corner-disabled-or-paused")
                    # Re-check cooldown after importing concurrent/manual
                    # activity. The exhausted-rotation choice is the deliberate
                    # exception: it is already the least-cooled candidate.
                    if pending.get("source") != "manual":
                        selected_at = timestamp(pending["selected_at"])
                        reused_while_cooling = any(
                            r["corner"] == pending["corner"]
                            and r["at"] > selected_at
                            and r["at"] > now - self._cooldown_for(pending["corner"], now)
                            for r in state["history"]
                        )
                        cooling = any(
                            r["corner"] == pending["corner"]
                            and r["at"] > now - self._cooldown_for(pending["corner"], now)
                            for r in state["history"]
                        )
                        if reused_while_cooling or (cooling and not pending.get("cooldown_exempt")):
                            return self._wait(state, "selected-corner-cooling-down")
                    pending["phase"] = "dispatched"
                    state["last_slot_at"] = now
                    transient_interval = state["interval_seconds"]
                    if not finite_positive_seconds(transient_interval):
                        # A dynamic-interval ledger with no eligible corner has
                        # no cadence to anchor; the value is informational while
                        # this pending runs and is recomputed at its terminal.
                        transient_interval = 0
                    state["next_due_at"] = (
                        now + transient_interval
                        if self.schedule_mode == "interval" else now
                    )
                    source = "manual-reservation" if pending.get("source") == "manual" else "reservation"
                    state["history"].append(dict(corner=pending["corner"], at=now, source=source))
                if pending.get("source") != "manual":
                    # A prediction may have started after this pending was
                    # reserved; hold it here too instead of spending the
                    # boundary wait and expiring the slot.
                    hold_reason = self._prediction_dispatch_hold(state, now)
                    if hold_reason is not None:
                        self.save(state)
                        return self._wait(state, hold_reason)
                state.update(status="running", reason=None)
                self.save(state)
                # 新規予約はこの tick で選ばれた直後に同じ tick で
                # game_switch へ渡る。冒頭の reconcile は予約が無い状態を
                # 見ているため、ここで予約コーナーを反映してから yield を
                # 活性化する。これを怠ると sorengame が legacy の drain/stop
                # 経路で停止し、次の tick で yield を張っても PiP は起動しない。
                self._reconcile_broadcast_yield(state)
                with self._slot_heartbeat(pending):
                    result = self.executor.execute(adapter, pending)
                # The slot just proved this process lived through whatever gap
                # last_seen_at could not record while the lock was held; keep
                # the watermark truthful for every outcome branch below.
                state["last_seen_at"] = max(
                    state["last_seen_at"], timestamp(self.clock()))
                status = result if isinstance(result, str) else result.status
                for raw in adapter.observations():
                    self._record_corner_occupancy(pending["corner"], raw, timestamp(self.clock()))
                    if raw.get("rotation_request_id") == pending["request_id"] and raw.get("started_at") is not None:
                        actual_start = timestamp(raw["started_at"])
                        state["last_slot_at"] = max(state["last_slot_at"], actual_start)
                        if finite_positive_seconds(state["interval_seconds"]):
                            state["next_due_at"] = state["last_slot_at"] + state["interval_seconds"]
                if status == "completed":
                    finished = self._request_completed_at(
                        adapter, pending["request_id"], timestamp(self.clock()))
                    state["history"].append(dict(corner=pending["corner"], at=max(now, finished), source="completion"))
                    state.update(pending=None, status="ready", last_result={"corner": pending["corner"],
                                 "request_id": pending["request_id"], "status": status, "at": finished})
                    if self.schedule_mode == "interval":
                        state["next_due_at"] = self._completion_due_at(pending["corner"], finished, eligible, state=state)
                    self._sweep_orphaned_auto_restore(state)
                    # Compact only old history, after successful execution; retain
                    # at least the last use of every ID including removed entries.
                    latest = {}
                    for row in state["history"]:
                        if row["at"] >= latest.get(row["corner"], {}).get("at", -1):
                            latest[row["corner"]] = row
                    state["history"] = list(latest.values())
                elif status in {"queued", "waiting", "already-running"}:
                    state.update(status="waiting", reason="execution-pending")
                elif (self._slot_reusable(adapter, pending)
                      and not self._leftover_corner_game(adapter, pending)):
                    # The corner failed with no terminal proof, but the shared
                    # slot provably holds nothing from it: record the anomaly
                    # and let the next corner run (#2187). A plane still held by
                    # a *finished* run is reclaimed by the next tick, which
                    # first replays the reviewed restore recovery.
                    outcome = self._release_failed_corner(
                        state, pending, adapter,
                        error_kind="execution-unverified", now=now,
                    )
                    self.save(state)
                    return outcome
                else:
                    raise RotationError("execution requires recovery",
                                        kind="execution-unverified")
                self.save(state)
                return {"status": state["status"], "corner": pending["corner"], "result": status}
            except PrestartCancelled:
                # The unattended recovery cancelled this execution before any
                # owner state or game-switch request existed. That is neither a
                # corner failure nor proof that the reservation is unusable:
                # keep the same request and let the next timer tick retry it.
                state["last_seen_at"] = timestamp(self.clock())
                return self._wait(state, "execution-pending")
            except Exception as exc:
                # A failed dispatch need not block every later corner when its
                # exact request has a terminal rollback receipt and the prior
                # canonical runtime is stable, nor when the shared slot itself
                # provably holds nothing from the failed request (#2187).
                # Unknown outcomes with an unprovable shared slot remain latched.
                pending = state.get("pending")
                manual = state.get("manual_pending")
                reservation = None
                if not (pending is not None and manual is not None):
                    reservation = pending if pending is not None else manual
                    if isinstance(reservation, dict):
                        adapter = self.adapters.get(reservation.get("corner"))
                        try:
                            outcome = self._commit_verified_failed_start(
                                state, reservation, adapter,
                                manual=manual is not None, now=now,
                            )
                        except Exception as recovery_error:
                            error = recovery_error
                        else:
                            if outcome is not None:
                                self.save(state)
                                return outcome
                            error = exc
                    else:
                        error = exc
                else:
                    error = exc
                kind = _error_kind(error)
                failed_adapter = (self.adapters.get(pending.get("corner"))
                                  if pending is not None else None)
                if (pending is not None and manual is None
                        and kind not in LEDGER_ERROR_KINDS
                        and self._slot_reusable(failed_adapter, pending)
                        and not self._leftover_corner_game(failed_adapter, pending)):
                    outcome = self._release_failed_corner(
                        state, pending, failed_adapter,
                        error_kind=kind, now=now,
                    )
                    self.save(state)
                    return outcome
                # Keep the failed corner diagnosable even while the shared slot
                # stays unproven: the row is the operator's starting point.
                if isinstance(reservation, dict):
                    self._record_failed_corner_once(state, reservation,
                                                    resolution="recovery-required",
                                                    error_kind=kind, now=now)
                # Do not persist exception text: provider/config errors may carry
                # output or credentials. The pending request remains inspectable.
                state.update(status="recovery_required",
                             reason="execution-or-state-unverified",
                             error_kind=kind)
                self.save(state)
                raise

    def recover(self):
        """Resolve a latched reservation without bypassing fail-closed gates (#986).

        This is the operator-triggered counterpart of the early return in
        ``tick()``. It never edits the ledger by hand, never drops the
        reservation and never starts a second execution:

        - a reservation (automatic ``pending`` or ``manual_pending``) whose own
          adapter observation is already terminal is committed from that
          observation (request identity, history and cooldown preserved, no
          duplicate launch);
        - an automatic reservation that never started is handed back to the
          normal tick path as ``waiting``/``execution-pending``, which
          re-validates game-switch phase, the program slot, cooldown and
          ownership before any side effect and re-latches with a fixed
          ``error_kind`` if the cause persists;
        - an automatic failed start is terminalized only when its adapter
          reconciles the exact rolled-back switch receipt, stable prior runtime,
          cleanup state and released corner resources;
        - a reservation whose corner is still running or itself needs corner
          recovery, an inconsistent ledger, and a manual reservation that has
          no terminal observation yet, stay latched and fail closed. For the
          manual case the corner's own manual stop/recover must run first;
          this method then observes that terminal state and commits it.
        """
        if not rotation_enabled(self.g):
            return {"status": "disabled"}
        with self.locked() as acquired:
            if not acquired:
                # 他の tick / 子プロセスが corner-rotation.lock を保持中でも、
                # game_switch.json の canonical state から yield の TTL 延長・
                # 自己復旧だけは best-effort で継続する。
                self._reconcile_broadcast_yield({}, mutations_allowed=False)
                return {"status": "waiting", "reason": "already-running"}
            now = timestamp(self.clock())
            state = self.load(now)
            recover_snapshot = deepcopy(state)
            self._remember_catalog(state)
            if state["status"] != "recovery_required":
                raise RotationError("rotation state is not latched", kind="invalid-state")
            # Every branch below may refresh last_seen_at, so clock regression
            # is rejected before any of them can move a timestamp backwards.
            if now < state["last_seen_at"]:
                raise RotationError("clock regressed", kind="invalid-state")
            pending = state.get("pending")
            manual = state.get("manual_pending")
            if pending is not None and manual is not None:
                raise RotationError("manual reservation is inconsistent with the automatic one",
                                    kind="invalid-state")
            reservation = pending if isinstance(pending, dict) else manual
            if reservation is None:
                # Latched before any reservation existed: retry through the
                # normal path, which re-derives selection and re-latches with
                # a fixed error_kind if the cause is still present.
                state.update(last_seen_at=now, status="waiting", reason="recovery-retry")
                self.save(state)
                return {"status": "waiting", "reason": "recovery-retry"}
            if reservation.get("corner") not in self.adapters:
                raise RotationError("pending corner removed from catalog",
                                    kind="catalog-mismatch")
            commit_started = False
            guard = None
            guard_entered = False
            terminal_verified = None
            try:
                # A failed automatic start can already have a terminal
                # rolled-back game-switch receipt while its corner state still
                # says ``failed``. Let only that adapter reconcile the exact
                # request against the receipt and stable canonical owner; no
                # retry or new execution is started by this path.
                adapter = self.adapters[reservation["corner"]]
                guard = getattr(adapter, "recovery_guard", None) if manual is None else None
                with (guard(reservation) if callable(guard) else nullcontext()) as terminal_verified:
                    guard_entered = True
                    outcome = None
                    if terminal_verified is not True:
                        outcome = self._commit_verified_failed_start(
                            state, reservation, adapter, manual=manual is not None, now=now
                        )
                    if outcome is None:
                        outcome = self._resolve_reservation(state, reservation, now,
                                                           manual=manual is not None)
                    # A persistence failure must never enter the refusal
                    # writer with a consumed pending reservation/history.
                    # Atomic save may have failed before or after replace;
                    # leave its durable outcome intact and let the next read
                    # determine whether this same reservation committed.
                    commit_started = True
                    self.save(state)
                    return outcome
            except Exception as exc:
                if (commit_started or terminal_verified is True
                        or (callable(guard) and not guard_entered)):
                    # Legacy proof binds the original ledger including error
                    # metadata. A transient guard refusal cannot mutate that
                    # input and make the same proof permanently unretryable.
                    raise
                # A refusal must not overwrite the classification of the
                # original latch: that is the evidence operators diagnose from.
                refused = deepcopy(recover_snapshot)
                refused.update(status="recovery_required",
                               reason="execution-or-state-unverified")
                if refused.get("error_kind") is None:
                    refused["error_kind"] = _error_kind(exc)
                self.save(refused)
                raise

    def _resolve_reservation(self, state, reservation, now, *, manual):
        corner_id = reservation["corner"]
        adapter = self.adapters[corner_id]
        owned = [raw for raw in adapter.observations()
                 if raw.get("rotation_request_id") == reservation.get("request_id")]
        # Any own busy observation blocks, so the enumeration order of the
        # canonical and the manual state file can never decide the outcome.
        if any(raw.get("status", "idle") in BUSY for raw in owned):
            # The corner is running or needs its own recovery. Launching again
            # here would duplicate the corner.
            raise RotationError("pending execution needs corner-level recovery",
                                kind="execution-unverified")
        if not owned:
            if manual:
                # The manual attempt never recorded an execution here, so no
                # corner-side state can ever carry this request id. Return the
                # reservation to the operator exactly like a mid-run handoff:
                # ``tick()`` then parks on manual-request-needs-resume-or-
                # recovery (no automatic corner starts) until the same manual
                # start resumes this request or a manual stop/recover and the
                # game-switch receipt prove it finished. Dropping the
                # reservation here would silently delete an operator's slot.
                state.update(last_seen_at=now, status="waiting",
                             reason="manual-request-needs-resume-or-recovery")
                return {"status": "waiting", "corner": corner_id,
                        "reason": "manual-request-needs-resume-or-recovery"}
            if self._observe(state, now):
                state.update(last_seen_at=now, status="waiting",
                             reason="other-corner-needs-finish-or-recovery")
                return {"status": "waiting",
                        "reason": "other-corner-needs-finish-or-recovery"}
            # Hand the unchanged reservation back to the timer tick. The history
            # row written at dispatch keeps this corner inside its rolling
            # cooldown either way, so a resume can never bypass cooldown.
            state.update(last_seen_at=now, status="waiting", reason="execution-pending")
            return {"status": "waiting", "corner": corner_id,
                    "reason": "execution-pending", "resumed": True}

        def stamp(raw):
            values = [timestamp(raw[key]) for key in ("completed_at", "started_at")
                      if raw.get(key) is not None]
            return max(values) if values else -1.0

        raw = max(owned, key=stamp)
        observed = raw.get("status", "idle")
        if observed not in TERMINAL:
            raise RotationError("unknown adapter state", kind="adapter-state")
        # Clamp to the tick's now: a reconcile that writes completed_at a few
        # ms after the tick's now must not latch adapter-timestamp (#1064).
        finished = min(timestamp(raw["completed_at"])
                       if raw.get("completed_at") is not None else now, now)
        started = raw.get("started_at")
        if started is not None:
            stamp_at = timestamp(started)
            previous = (timestamp(state["last_slot_at"])
                        if state.get("last_slot_at") is not None else stamp_at)
            state["last_slot_at"] = max(previous, stamp_at, finished)
        # Commit the observed terminal result: request identity and the
        # dispatch reservation stay in history, so cooldown still counts.
        if manual:
            state["manual_pending"] = None
            if observed == "completed":
                state["history"].append(
                    dict(corner=corner_id, at=max(now, finished),
                         source="manual-completion"))
        else:
            state["pending"] = None
            state["history"].append(
                dict(corner=corner_id, at=max(now, finished), source="completion"))
        self._sweep_orphaned_auto_restore(state)
        state.pop("auto_plane_recovery", None)
        state_update = dict(last_seen_at=now, status="ready", reason=None,
                            last_result={"corner": corner_id,
                                         "request_id": reservation["request_id"],
                                         "status": observed, "at": finished})
        if observed == "completed" and self.schedule_mode == "interval":
            state_update["next_due_at"] = self._completion_due_at(corner_id, finished, state=state)
        # A corner that could not start or ended abnormally must not leave the
        # stream idle until the ordinary interval. Keep the failed corner in
        # its rolling cooldown, but make the next distinct corner due now.
        if observed in {"interrupted", "expired"}:
            state_update["next_due_at"] = now
        state.update(**state_update)
        return {"status": "ready", "corner": corner_id,
                "result": observed, "recovered": True}

    def _wait(self, state, reason):
        state.update(status="waiting", reason=reason)
        self.save(state)
        return {"status": "waiting", "reason": reason}


def stop_manual(g, manager, callback, *, busy_callback=None):
    """Stop through the common lock, or the owner state if a run is active.

    A long-running corner owns the scheduler lock while its adapter waits for
    a boundary or drains content. Refusing an operator stop in that window
    would strand the owner. The manager-specific state/coordinator path is the
    fallback and still fails closed on an unverified runtime owner.
    """
    rotation = CornerRotationManager(g)
    with rotation.locked() as acquired:
        if acquired:
            return callback()
    state_path = getattr(manager, "state_path", None) or getattr(manager, "path", None)
    if state_path is None:
        return busy_callback() if busy_callback is not None else callback()
    try:
        current = json.loads(Path(state_path).read_text()) if Path(state_path).exists() else {}
    except (OSError, ValueError):
        current = {"status": "recovery_required"}
    # An already-active owner can be stopped through its manager-specific
    # coordinator path even while the common lock is held.  A starting owner
    # must instead receive a durable marker: direct stop has no runtime to
    # restore yet, and the marker is consumed once the start reaches active.
    if busy_callback is not None and current.get("status") != "starting":
        return busy_callback()
    if current.get("status") not in {"starting", "active", "restoring"}:
        return callback()
    request_path = _stop_request_path(g, state_path)
    request_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write_json(request_path, {
        "state_file": Path(state_path).name,
        "requested_at": time.time(),
    })
    return "queued"


def main(argv=None):
    from .config import load_global
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    parser.add_argument("command", choices=["tick", "status", "recover"])
    args = parser.parse_args(argv)
    try:
        manager = CornerRotationManager(
            load_global(Path(__file__).resolve().parents[2], args.config)
        )
    except Exception:
        if args.command != "status":
            raise
        # `status` is the read-only probe the recovery script uses to verify
        # the reservation. Name the failing stage with a fixed literal so the
        # caller can distinguish setup from ledger I/O, and never echo the
        # exception text (it may carry provider output or credentials).
        print("corner-rotation status: initialization failed", file=sys.stderr)
        return 5
    if args.command == "status":
        try:
            body = manager.path.read_text() if manager.path.exists() else "{}"
        except (OSError, UnicodeError):
            print("corner-rotation status: ledger read failed", file=sys.stderr)
            return 6
        print(body)
        return 0
    elif args.command == "recover":
        # Operator-gated recovery (#986). RotationError messages are fixed
        # literals from this module; unexpected exception text is never printed
        # because it may carry provider output or credentials.
        try:
            outcome = manager.recover()
        except RotationError as exc:
            print(f"corner rotation recovery refused: {exc}", file=sys.stderr)
            return 2
        except Exception:
            print("corner rotation recovery failed; see error_kind in the rotation state",
                  file=sys.stderr)
            return 3
        # Success means the durable latch is gone, not that recovery was
        # attempted: a busy lock or a disabled rotation leaves it in place and
        # must fail the owner-only operation instead of reporting success. An
        # existing ledger that cannot be read cannot prove the latch is gone
        # either (a missing ledger has no latch to resolve).
        if not manager.path.exists():
            resolved = True
        else:
            try:
                persisted = json.loads(manager.path.read_text())
            except (OSError, ValueError):
                persisted = None
            resolved = (isinstance(persisted, dict)
                        and persisted.get("status") != "recovery_required")
        print(json.dumps({**outcome, "latch_resolved": resolved}, sort_keys=True))
        if not resolved:
            print("corner rotation latch remains after recovery", file=sys.stderr)
            return 4
        return 0
    else:
        print(json.dumps(manager.tick(), sort_keys=True))
    return 0


def run_manual(g, manager, games):
    """Serialize legacy/manual entries with automatic rotation; account usage.

    Manual commands keep their original state files and execution options. A
    crash leaves the write-ahead reservation and adapter state for recovery.

    Manual selection deliberately ignores the rolling cooldown (owner decision,
    2026-09-23: 手動起動は cooldown を無視) so the one-off runners can start a
    corner on demand for testing and operations. Usage is still appended to the
    history below, so automatic dispatch and cooldown accounting are unchanged;
    the latch/pending gates, the common lock and the program slot still apply.
    """
    from types import SimpleNamespace
    from dataclasses import replace
    from .retro_corner import CornerResult, RetroCornerManager
    rotation = CornerRotationManager(g)
    requested_capture_profile = getattr(manager, "capture_profile", None)
    if requested_capture_profile not in {None, "rejected_png_v1"}:
        raise RotationError("unsupported manual capture profile")
    if requested_capture_profile and (
        list(games) != ["soren91"]
        or getattr(manager, "state_path", Path()).name != "soren91_corner_manual.json"
    ):
        raise RotationError("PNG rejected-frame profile is Soren91-manual only")
    with rotation.locked() as acquired:
        if not acquired:
            raise RotationError("common corner coordinator is busy")
        now = timestamp(rotation.clock())
        state = rotation.load(now)
        rotation._remember_catalog(state)
        if state["status"] == "recovery_required" or state.get("pending"):
            raise RotationError("pending corner must finish or recover before manual start")
        if now < state["last_seen_at"]:
            raise RotationError("clock regressed")
        eligible, _ = rotation._eligible()
        interval_seconds = (rotation._fixed_round_interval(state, eligible)
                            if rotation.schedule_mode == "interval" else None)
        state.update(
            eligible=eligible,
            interval_seconds=interval_seconds,
        )
        path = getattr(manager, "state_path", None) or manager.path
        def matching_pairs(corner):
            if corner.adapter in {"text_game", "kenbun"}:
                return [(corner, game) for game in corner.games
                        if game in games
                        and rotation._pinned_manual_subgame_eligible(
                            {"corner": corner.id, "game": game})]
            if corner.game in games:
                return [(corner, corner.game)]
            return []

        request = state.get("manual_pending")
        if request is not None:
            pairs = [pair for c in rotation.catalog if c.id == request.get("corner")
                     for pair in matching_pairs(c)]
            if not pairs or request.get("state_file") != path.name:
                raise RotationError("manual pending owner mismatch")
            chosen = pairs[0][0]
            pinned = request.get("game")
            pair_games = {game for _, game in pairs}
            if pinned is not None:
                if pinned not in pair_games:
                    raise RotationError("manual pending owner mismatch")
                selected_game = pinned
            elif len(pair_games) == 1:
                selected_game = next(iter(pair_games))
            else:
                raise RotationError("manual pending owner mismatch")
            if not rotation._pinned_manual_subgame_eligible(
                    {"corner": chosen.id, "game": selected_game}):
                raise RotationError("reserved manual corner is disabled")
            stored_profile = request.get("capture_profile")
            if stored_profile not in {None, "rejected_png_v1"}:
                raise RotationError("manual pending capture profile is unsupported")
            if (stored_profile == "rejected_png_v1"
                    and now > timestamp(request["capture_profile_expires_at"])):
                raise RotationError("manual capture profile authorization expired; recover the reservation")
            if requested_capture_profile and stored_profile != requested_capture_profile:
                raise RotationError("manual pending capture profile does not match")
            if chosen.id not in eligible and not any(
                raw.get("rotation_request_id") == request["request_id"]
                for raw in rotation.adapters[chosen.id].observations()
            ):
                raise RotationError("reserved manual corner is disabled")
        else:
            if rotation._observe(state, now):
                raise RotationError("pending corner must finish or recover before manual start")
            pairs = [
                pair for c in rotation.catalog
                if c.id in eligible and not rotation._state_path_blocked(c.id)
                for pair in matching_pairs(c)
            ]
            if not pairs:
                raise RotationError("no eligible manual corner")
            chosen, selected_game = min(
                pairs,
                key=lambda pair: hashlib.sha256(
                    f'{state["seed"]}:{state["slot"]}:{pair[0].id}:{pair[1]}'.encode()
                ).digest(),
            )
            request = dict(corner=chosen.id, selected_at=now, request_id=str(uuid.uuid4()), state_file=path.name)
            if selected_game != chosen.game:
                request["game"] = selected_game
            if requested_capture_profile:
                request["capture_profile"] = requested_capture_profile
                request["capture_profile_expires_at"] = now + MANUAL_CAPTURE_PROFILE_TTL
            state["manual_pending"] = request
            state["slot"] += 1
            state["history"].append(dict(corner=chosen.id, at=now, source="manual-reservation"))
            state["last_slot_at"] = now
            state["next_due_at"] = (now + interval_seconds
                                    if rotation.schedule_mode == "interval"
                                    and finite_positive_seconds(interval_seconds) else now)
        # Limit multi-game retro manual starts to the same reserved selection.
        if hasattr(manager, "config"):
            overrides = {"games": [selected_game]}
            for key in ("daily_each_game", "randomize_start"):
                if hasattr(manager.config, key):
                    overrides[key] = False
            manager.config = replace(manager.config, **overrides)
        state.update(last_seen_at=now, status="running")
        rotation.save(state)
        # 手動起動も同じ tick で game_switch へ渡るため、予約を保存した直後に
        # yield を収束させてから実行する（自動予約と同じ順序契約）。
        rotation._reconcile_broadcast_yield(state)
        selected_adapter = rotation.adapters[chosen.id]

        def run_reserved_manual(request):
            if (request.get("capture_profile") == "rejected_png_v1"
                    and timestamp(rotation.clock()) > timestamp(request["capture_profile_expires_at"])):
                return "capture-profile-expired"
            if isinstance(manager, RetroCornerManager):
                # Record the trusted manual entry as this run's origin.
                return manager.run_rotation(request["request_id"], origin="manual")
            return manager.run_rotation(request["request_id"])

        selected_environment = getattr(selected_adapter, "runtime_environment", None)

        def runtime_environment(request):
            """Apply the selected adapter's execution scope to the manual manager.

            Automatic rotation executes the adapter's own manager, so mutating
            that manager inside ``runtime_environment`` is enough. A manual
            runner is a separate manager instance even when it shares the same
            target/env contract; mirror the bounded target while the adapter
            scope is active, then restore the runner's durable config object.
            """
            if not callable(selected_environment):
                return nullcontext()

            @contextmanager
            def scoped():
                with selected_environment(request):
                    if not isinstance(manager, RetroCornerManager):
                        yield
                        return
                    raw_target = os.environ.get("DOCICH_TARGET_MATCHES")
                    try:
                        target = int(raw_target) if raw_target is not None else None
                    except ValueError:
                        target = None
                    if target is None or not 1 <= target <= 100:
                        yield
                        return
                    previous_config = manager.config
                    if previous_config.target_matches != target:
                        manager.config = replace(manager.config, target_matches=target)
                    try:
                        yield
                    finally:
                        manager.config = previous_config

            return scoped()

        adapter = SimpleNamespace(
            manager=manager,
            state_path=path,
            run=run_reserved_manual,
            runtime_environment=runtime_environment,
        )
        try:
            with rotation._slot_heartbeat(request):
                result = rotation.executor.execute(adapter, request)
            # Same watermark truth as the timer path: a manual slot that ran
            # past the quarantine window is not downtime either.
            state["last_seen_at"] = max(
                state["last_seen_at"], timestamp(rotation.clock()))
            status = result if isinstance(result, str) else result.status
            if status == "capture-profile-expired":
                owned = [raw for raw in selected_adapter.observations()
                         if raw.get("rotation_request_id") == request["request_id"]]
                if (owned or rotation._observe(state, timestamp(rotation.clock()))
                        or not rotation._expired_capture_has_no_live_owner(request, selected_adapter)):
                    raise RotationError("expired capture profile has unresolved execution ownership",
                                        kind="execution-unverified")
                expired_at = timestamp(rotation.clock())
                state["manual_pending"] = None
                state.update(last_seen_at=expired_at, status="ready", reason=None,
                             last_result={"corner": chosen.id, "request_id": request["request_id"],
                                          "status": "expired", "at": expired_at})
                rotation.save(state)
                return CornerResult("expired", game=selected_game)
            state.update(status="waiting", reason="manual-execution-pending")
            if status == "completed":
                finished = rotation._request_completed_at(
                    selected_adapter, request["request_id"], timestamp(rotation.clock()))
                state["history"].append(dict(corner=chosen.id, at=finished, source="manual-completion"))
                state["last_slot_at"] = max(now, finished)
                state["last_result"] = {"corner": chosen.id, "request_id": request["request_id"],
                                        "status": "completed", "at": finished}
                if eligible:
                    state["next_due_at"] = (
                        rotation._completion_due_at(chosen.id, finished, eligible, state=state)
                        if rotation.schedule_mode == "interval" else finished
                    )
                state.update(status="ready", reason=None)
                state.pop("manual_pending", None)
            elif status not in {"queued", "waiting", "already-running"}:
                try:
                    outcome = rotation._commit_verified_failed_start(
                        state, request, selected_adapter, manual=True, now=now
                    )
                except Exception as recovery_error:
                    error_kind = _error_kind(recovery_error)
                else:
                    if outcome is not None:
                        rotation.save(state)
                        return result
                    error_kind = "execution-unverified"
                state.update(status="recovery_required",
                             reason="manual-execution-unverified",
                             error_kind=error_kind)
            rotation.save(state)
            if isinstance(result, str) and hasattr(manager, "state_path"):
                return CornerResult(result, game=selected_game)
            return result
        except Exception as exc:
            error = exc
            try:
                outcome = rotation._commit_verified_failed_start(
                    state, request, selected_adapter, manual=True, now=now
                )
            except Exception as recovery_error:
                error = recovery_error
                outcome = None
            if outcome is not None:
                rotation.save(state)
                raise
            state.update(status="recovery_required",
                         reason="manual-execution-unverified",
                         error_kind=_error_kind(error))
            rotation.save(state)
            raise


if __name__ == "__main__":
    raise SystemExit(main())
