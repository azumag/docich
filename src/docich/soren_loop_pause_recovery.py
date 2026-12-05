"""Release the loop pause owned by a consumed, succeeded switch (issue #2061).

The lifecycle broker parks ``tmp/state/soren_loop.paused`` for the request that
stopped Soren, and ``tmp/state/game_lifecycle/loop_pause.json`` is the only
durable proof of that ownership.  When candidate cleanup replaced that request,
the marker survived with no path that could clear it: ``fresh-start`` only
releases the pause of its own request, and ``recover_soren_game`` refuses while
any pause exists.  Readiness and rollback then time out.

This module releases exactly that one marker, and only when every guard below
proves the original owner and that no game is running:

- the canonical game switch is in a stable failure phase with no active seat,
  so releasing the park cannot start Soren underneath a live game;
- a Soren failed candidate is still seated (the recovery this release feeds);
- the lifecycle broker holds no request/ack record: the proven recovery
  archives them (cancel then fresh-start) before releasing, and a non-empty
  broker would race that handover's own pause handling;
- the marker body and its ownership record name the same request R, and the
  record positively claims it created the marker;
- R's immutable receipt is a *succeeded* switch/rotate whose recorded result
  moved the switch away from ``sorengame``, and R is no longer the canonical
  live request (it is consumed);
- docich#6112/#6125: when no seat remains at all, a terminal request that
  provably owned the park may also release it -- either the succeeded
  ``sorengame`` departure whose failed restore later settled to ``idle``, or
  a failed switch/rotate receipt whose recorded result still names
  ``sorengame`` on either end with a known terminal error code;
- the marker is copied to a private backup before it is removed.

Nothing else is touched: no canonical ledger, no resource/ack/request record,
no worker pid, no systemd unit, and no shared display/audio/stream service.
The supervisor alone decides whether to start a fresh loop.

``tmp/state/soren_loop.resumed`` is deliberately left alone.  It is the
adapter-side snapshot #2396 writes for cross-instance recovery, not broker
state, and its recovery is fail-closed on a request-id mismatch, so a stale
snapshot cannot adopt a later request.  Removing it here would widen this
operator's blast radius past the one marker it proves.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import uuid
from pathlib import Path

from .game_switch import GameSwitchBusyError, GameSwitchStore, StateCorruptError


RELEASE_PHASES = frozenset({"failed", "recovery_required"})
SOURCE_GAME = "sorengame"
RECEIPT_OPERATIONS = frozenset({"switch", "rotate"})
REASONS = frozenset(
    {
        "canonical_unavailable",
        "phase_not_releasable",
        "game_still_active",
        "no_soren_candidate",
        "handover_in_flight",
        "pause_not_owned",
        "receipt_not_owner",
        "unexpected_failure",
    }
)
# One fixed exit code per refusal reason, so the owner-only workflow can report
# the reason verbatim without publishing VM-private output.  The 7x range is
# local to this operation; the value carries no meaning for any other one.
REASON_EXIT_CODES = {
    "canonical_unavailable": 70,
    "phase_not_releasable": 71,
    "game_still_active": 72,
    "no_soren_candidate": 73,
    "handover_in_flight": 77,
    "pause_not_owned": 74,
    "receipt_not_owner": 75,
    "unexpected_failure": 76,
}


class LoopPauseReleaseRefused(RuntimeError):
    """Fixed refusal; the message is a member of ``REASONS``."""


def _reason(value: object) -> str:
    return value if type(value) is str and value in REASONS else "unexpected_failure"


def incomplete_result(reason: object = "unexpected_failure") -> dict:
    """Fixed, public-safe schema; unobserved facts are null, never success."""
    return {
        "status": "incomplete",
        "reason": _reason(reason),
        "released": None,
        "ownership_proven": False,
        "backup": None,
    }


def completed_result() -> dict:
    return {
        "status": "completed",
        "reason": "released",
        "released": "soren_loop_pause",
        "ownership_proven": True,
        "backup": "private",
    }


def exit_code(result: object) -> int:
    """0 for a completed release, otherwise the fixed code for its reason."""
    if isinstance(result, dict) and result.get("status") == "completed":
        return 0
    reason = result.get("reason") if isinstance(result, dict) else None
    return REASON_EXIT_CODES[_reason(reason)]


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _soren_seat(runtime: object) -> bool:
    return (
        isinstance(runtime, dict)
        and runtime.get("game") == SOURCE_GAME
        and runtime.get("adapter") == "soren"
    )


def _failed_candidate_entry(seat: object) -> bool:
    """A retiring entry the coordinator itself marked as the failed candidate.

    Anything else in ``retiring`` -- a plain runtime dict, a differently
    marked role such as ``failed_boundary_active``, or a non-dict entry --
    may still be a live runtime pending teardown, so callers must treat it
    as a blocker rather than filter it away (docich#6218).
    """
    return isinstance(seat, dict) and seat.get("cleanup_role") == "failed_candidate"


def _marker_owner(marker: Path) -> str | None:
    """The lifecycle request the pause marker names, or None when it is not ours.

    A marker another writer created (operator stop, legacy file) never carries
    the ``lifecycle:<request_id>`` form, so it is never adopted here.
    """
    try:
        value = marker.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    prefix = "lifecycle:"
    if not value.startswith(prefix):
        return None
    owner = value[len(prefix):]
    if not owner:
        return None
    try:
        uuid.UUID(owner)
    except (ValueError, TypeError, AttributeError):
        return None
    return owner


def _broker_handover_in_flight(marker: Path) -> bool:
    """True when the lifecycle broker still holds a request or ack record.

    The proven #2061 recovery archives the broker records (cancel then
    fresh-start) *before* releasing the loop pause.  A non-empty broker means a
    handover is still live or parked, and releasing the park then would race
    that handover's own stop/pause handling, so this refuses instead.
    """
    lifecycle = marker.parent / "game_lifecycle"
    return any((lifecycle / name).is_file() for name in ("request.json", "ack.json"))


#: A switch that died before it could consume its own park leaves the marker
#: behind with no candidate to prove against (docich#6112).  Only a terminal
#: failure of the request that *stopped* Sorengame may release it, and only
#: while canonical holds no live seat at all.
FAILED_RELEASE_CODES = frozenset({"rollback_failed", "timeout", "quiesce_failed",
                                   "start_failed", "readiness_timeout"})
FAILED_RELEASE_PHASES = frozenset({"failed", "recovery_required", "idle"})


def _failed_departure_receipt(receipt: dict, result: dict) -> bool:
    """A terminal failure of a switch that still names ``sorengame``.

    The real #6112 shapes are a failed ``<other> -> sorengame`` restore
    (``to_game == "sorengame"``) and a failed ``sorengame -> <other>``
    departure (``from_game == "sorengame"``); either endpoint proves the dead
    request is the one that could have parked the loop.
    """
    return (
        receipt.get("status") == "failed"
        and result.get("status") == "failed"
        and (
            result.get("from_game") == SOURCE_GAME
            or result.get("to_game") == SOURCE_GAME
        )
        and result.get("error_code") in FAILED_RELEASE_CODES
    )


def _succeeded_departure_receipt(receipt: dict, result: dict) -> bool:
    """The succeeded ``sorengame -> <other>`` switch that parked the loop.

    After the later failed restore settled, canonical is ``idle`` with no
    seat, so the consumed-switch proof above (which needs a Soren candidate)
    cannot fire; this receipt shape is the only remaining proof of ownership.
    """
    return (
        receipt.get("status") == "succeeded"
        and result.get("status") == "succeeded"
        and result.get("from_game") == SOURCE_GAME
        and result.get("to_game") != SOURCE_GAME
    )


def _failed_switch_owner(canonical, store, marker, record) -> str:
    """Prove the park belongs to a switch that failed and can never return.

    The consumed-switch proof needs a succeeded receipt and a Soren
    candidate seat.  A rollback failure has neither: the candidate was
    cleaned up and the receipt is `failed`.  That combination used to strand
    `tmp/state/soren_loop.paused` forever (2026-12-03: three hours of a
    stopped Sorengame, released only by hand).  Releasing is safe here
    because canonical holds no active seat, no candidate and no retiring
    runtime, and the owning request is terminal - nothing can be resumed
    underneath a game.

    Raises ``LoopPauseReleaseRefused`` with the precise reason instead of
    collapsing every failure into ``None`` (docich#6125).
    """
    phase = canonical.get("phase")
    if phase not in FAILED_RELEASE_PHASES:
        raise LoopPauseReleaseRefused("phase_not_releasable")
    if canonical.get("candidate") is not None or canonical.get("retiring"):
        # Any remaining seat means a runtime may still be live or adoptable.
        raise LoopPauseReleaseRefused("game_still_active")
    if _broker_handover_in_flight(marker):
        raise LoopPauseReleaseRefused("handover_in_flight")
    owner = _marker_owner(marker)
    if owner is None:
        raise LoopPauseReleaseRefused("pause_not_owned")
    ownership = _read_json(record)
    if (not isinstance(ownership, dict) or ownership.get("request_id") != owner
            or ownership.get("loop_marker_created") is not True):
        raise LoopPauseReleaseRefused("pause_not_owned")
    try:
        receipt = store.receipts.load(owner)
    except (StateCorruptError, OSError, ValueError) as exc:
        raise LoopPauseReleaseRefused("receipt_not_owner") from exc
    if not isinstance(receipt, dict) or receipt.get("request_id") != owner:
        raise LoopPauseReleaseRefused("receipt_not_owner")
    result = receipt.get("result")
    if (not isinstance(result, dict) or result.get("request_id") != owner
            or result.get("operation") not in RECEIPT_OPERATIONS):
        raise LoopPauseReleaseRefused("receipt_not_owner")
    if canonical.get("request_id") == owner:
        # The owning request is still the live canonical request, so it is
        # not a consumed switch and its own fresh-start must release the park.
        raise LoopPauseReleaseRefused("receipt_not_owner")
    if _failed_departure_receipt(receipt, result):
        return owner
    if phase == "idle" and _succeeded_departure_receipt(receipt, result):
        # docich#6112: the succeeded sorengame departure owned the park, and
        # the failed restore that followed has already settled to idle.
        return owner
    raise LoopPauseReleaseRefused("receipt_not_owner")


def prove_owner(canonical: object, store: GameSwitchStore, marker: Path, record: Path) -> str:
    """Return the proven owning request, or refuse without mutating anything."""
    if not isinstance(canonical, dict):
        raise LoopPauseReleaseRefused("canonical_unavailable")
    phase = canonical.get("phase")
    if phase not in RELEASE_PHASES and phase not in FAILED_RELEASE_PHASES:
        raise LoopPauseReleaseRefused("phase_not_releasable")
    if canonical.get("active") is not None:
        # A live seat means a game is running; releasing the park here would
        # start Soren underneath it.
        raise LoopPauseReleaseRefused("game_still_active")
    if _soren_seat(canonical.get("previous")):
        raise LoopPauseReleaseRefused("game_still_active")
    # Only the candidate seat and retiring entries the coordinator marked as
    # the failed candidate feed the consumed-switch proof.  Any other retiring
    # runtime is still pending teardown and may be live, so it keeps the park
    # via the failed-switch path's ``game_still_active`` refusal (docich#6140).
    retiring = canonical.get("retiring") or []
    # docich#6218: rollback prepends ``{**candidate, "cleanup_role":
    # "failed_candidate"}`` onto an *existing* retiring list, so a failed
    # candidate can share the array with another game's runtime whose teardown
    # is still pending (or a non-dict entry from a corrupt write).  The
    # consumed-switch proof below must not see through that mix: any entry
    # that is not a dict marked ``failed_candidate`` may be live, so it
    # refuses unconditionally before the release path is entered.
    if any(not _failed_candidate_entry(seat) for seat in retiring):
        raise LoopPauseReleaseRefused("game_still_active")
    seats = [canonical.get("candidate")] + [
        seat for seat in retiring if _failed_candidate_entry(seat)
    ]
    if phase in RELEASE_PHASES and any(_soren_seat(seat) for seat in seats):
        # The consumed-switch proof: a Soren failed candidate is still
        # seated (the recovery this release feeds) and R's receipt is a
        # succeeded move away from Sorengame.
        if _broker_handover_in_flight(marker):
            # Archive the broker records first, exactly as the proven recovery did.
            raise LoopPauseReleaseRefused("handover_in_flight")

        owner = _marker_owner(marker)
        if owner is None:
            raise LoopPauseReleaseRefused("pause_not_owned")
        ownership = _read_json(record)
        if (
            not isinstance(ownership, dict)
            or ownership.get("request_id") != owner
            or ownership.get("loop_marker_created") is not True
        ):
            # Only a record that positively claims it created this exact marker
            # proves the lifecycle owns the pause (issue #2061).
            raise LoopPauseReleaseRefused("pause_not_owned")

        try:
            receipt = store.receipts.load(owner)
        except (StateCorruptError, OSError, ValueError) as exc:
            raise LoopPauseReleaseRefused("receipt_not_owner") from exc
        if not isinstance(receipt, dict) or receipt.get("status") != "succeeded":
            raise LoopPauseReleaseRefused("receipt_not_owner")
        if receipt.get("request_id") != owner:
            raise LoopPauseReleaseRefused("receipt_not_owner")
        result = receipt.get("result")
        if (
            not isinstance(result, dict)
            or result.get("status") != "succeeded"
            or result.get("request_id") != owner
            or result.get("operation") not in RECEIPT_OPERATIONS
            or result.get("from_game") != SOURCE_GAME
            or result.get("to_game") == SOURCE_GAME
        ):
            # The proof must be a succeeded move *away* from Sorengame: the park
            # belongs to the switch that stopped it, not to any later one.
            raise LoopPauseReleaseRefused("receipt_not_owner")
        if canonical.get("request_id") == owner:
            # The owning request is still the live canonical request, so it is not
            # a consumed switch and its own fresh-start must release the park.
            raise LoopPauseReleaseRefused("receipt_not_owner")
        return owner
    # docich#6112: a switch that rolled back has no candidate left, but its
    # terminal failure may still own this park. Release only on that proof,
    # which now also covers the real #6112 receipt shapes (docich#6125).
    return _failed_switch_owner(canonical, store, marker, record)


def _backup(marker: Path, directory: Path, *, clock) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    stamp = dt.datetime.fromtimestamp(clock(), dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    payload = marker.read_bytes()
    path = directory / f"loop-pause-release-{stamp}-{uuid.uuid4().hex[:8]}.paused"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


class OrphanedLoopPauseRelease:
    """Fixed owner-only release of a consumed switch's loop pause."""

    def __init__(self, state_dir, soren_root, *, clock=time.time):
        self.state_dir = Path(state_dir)
        self.soren_root = Path(soren_root)
        self.clock = clock
        self.store = GameSwitchStore(self.state_dir)

    def run(self) -> dict:
        marker = self.soren_root / "tmp" / "state" / "soren_loop.paused"
        record = self.soren_root / "tmp" / "state" / "game_lifecycle" / "loop_pause.json"
        try:
            # The exclusive lock keeps a concurrent switch from changing the
            # canonical seats between the proof and the release.  It is held
            # only for the decision and the single unlink.
            with self.store.lock(exclusive=True):
                canonical, missing = self.store.canonical.load()
                if missing:
                    raise LoopPauseReleaseRefused("canonical_unavailable")
                prove_owner(canonical, self.store, marker, record)
                _backup(marker, self.soren_root / "tmp" / "debug", clock=self.clock)
                marker.unlink()
        except LoopPauseReleaseRefused as exc:
            return incomplete_result(str(exc))
        except GameSwitchBusyError:
            return incomplete_result("canonical_unavailable")
        except (OSError, ValueError, RuntimeError, StateCorruptError):
            return incomplete_result("unexpected_failure")
        return completed_result()
