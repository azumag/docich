"""Bounded lifecycle owner for ``new_corner_runtime`` view corners (#5584).

One generic manager serves every corner registered in ``CORNER_SPECS``; the
catalog row's ``id`` selects the spec and ``<id>-view`` selects the program
view. Scheduling and shared program-slot arbitration stay in corner_rotation
and corner_adapters. GameSwitch owns boundary waits, runtime teardown,
rollback and restoration; this module only persists the corner's request, the
full runtime identity and a fixed end time. It never computes content during
the display window (the program adapter produced and contract-validated the
record before the switch committed) and never talks to Twitch.

All rows share the single state file ``new_corner.json``; ``state["game"]``
records which view owns it, so a second row can never start while the first
still holds a non-terminal state. Generic production rows (real material
collection + ``CORNER:*`` generation) stay behind
``DOCICH_NEW_CORNER_ENABLED`` by default. A custom corner whose reviewed
feature gate lives in its own config section may explicitly opt out of that
generic flag while reusing only this lifecycle owner.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import uuid
from pathlib import Path

from .game_switch import (
    ERROR_AGENT_START_FAILED,
    ERROR_PREPARE_FAILED,
    ERROR_QUIESCE_FAILED,
    ERROR_READINESS_TIMEOUT,
    ERROR_ROLLBACK_FAILED,
    ERROR_SOURCE_FENCE_LOST,
    ERROR_START_FAILED,
    ERROR_TIMEOUT,
    GameSwitchBusyError,
    GameSwitchCoordinator,
    GameSwitchError,
    GameSwitchStore,
    TERMINAL_RECEIPT_STATUSES,
    atomic_write_json,
)
from .new_corner_production import production_enabled
from .runtime_audio_fence import MAX_LIFETIME_S
from .new_corner_view import ACTIVE_FRAME_FILENAME, view_name_for

STATE_FILENAME = "new_corner.json"
#: ``new_corner.json`` 内の runtime identity 鍵（diagnostics 投影が
#: 稼働中 runtime を辿るための固定名）。
RUNTIME_IDENTITY_KEY = "new_corner_runtime_identity"
DEFAULT_DURATION_MINUTES = 4
MAX_DURATION_MINUTES = 14
RUNTIME_IDENTITY_KEYS = ("game", "runtime_id", "generation", "lease_id")
PENDING_SWITCH_STATUSES = frozenset({"queued", "in_progress", "busy"})
ROLLBACK_ERROR_CODES = frozenset({
    ERROR_AGENT_START_FAILED,
    ERROR_PREPARE_FAILED,
    ERROR_QUIESCE_FAILED,
    ERROR_READINESS_TIMEOUT,
    ERROR_START_FAILED,
    # The request-wide deadline expiring during the start switch reports
    # ``timeout`` and still runs the switch's own rollback; the rolled-back
    # receipt plus the stable previous owner is the same terminal proof (#2187).
    ERROR_TIMEOUT,
})


class NewCornerError(RuntimeError):
    """A fixed, non-sensitive new-corner lifecycle failure."""


def _identity(runtime, *, expected_game=None):
    if runtime is None:
        return None
    if not isinstance(runtime, dict):
        raise NewCornerError("game-switch runtime identity is invalid")
    identity = {key: runtime.get(key) for key in RUNTIME_IDENTITY_KEYS}
    if (not all(isinstance(identity[key], str) and identity[key] for key in
                ("game", "runtime_id", "lease_id"))
            or type(identity["generation"]) is not int
            or identity["generation"] < 1
            or (expected_game is not None and identity["game"] != expected_game)):
        raise NewCornerError("game-switch runtime identity is incomplete")
    return identity


def _stable(canonical):
    phase = canonical.get("phase")
    return (phase in {"idle", "ready"}
            and canonical.get("candidate") is None
            and canonical.get("previous") is None
            and not canonical.get("retiring"))


class NewCornerManager:
    """Run one bounded new-corner display under the shared GameSwitch slot."""

    def __init__(self, g, corner_id, *, duration_minutes=DEFAULT_DURATION_MINUTES,
                 audio_enabled=False, coordinator=None, clock=time.time,
                 sleep=time.sleep, poll_s=1.0, require_production_flag=True,
                 production_corner_enabled=True):
        self.corner_id = corner_id
        self.view_name = view_name_for(corner_id)
        if type(duration_minutes) is not int or not 1 <= duration_minutes <= MAX_DURATION_MINUTES:
            raise NewCornerError(
                f"new-corner duration must be an integer from 1 to {MAX_DURATION_MINUTES} minutes")
        if type(audio_enabled) is not bool:
            raise NewCornerError("new-corner audio_enabled must be a boolean")
        if type(poll_s) not in (int, float) or poll_s <= 0:
            raise NewCornerError("new-corner poll interval must be positive")
        if type(require_production_flag) is not bool:
            raise NewCornerError("new-corner production-flag gate must be a boolean")
        if type(production_corner_enabled) is not bool:
            raise NewCornerError("new-corner per-corner production gate must be a boolean")
        self.g = g
        self.duration_minutes = duration_minutes
        self.audio_enabled = audio_enabled
        self.clock, self.sleep, self.poll_s = clock, sleep, float(poll_s)
        self.require_production_flag = require_production_flag
        self.production_corner_enabled = production_corner_enabled
        self.path = Path(g.state_dir) / STATE_FILENAME
        self.state_path = self.path
        self.store = GameSwitchStore(g.state_dir)
        if coordinator is None:
            from .adapters import make_coordinator_adapter
            from .corner_catalog import corner_game_matcher
            from .stream_category import commit_hook

            coordinator = GameSwitchCoordinator(
                self.store,
                lambda spec: make_coordinator_adapter(g, spec),
                post_commit=commit_hook(g),
                # Kenbun corners switch to their concrete ``*-view`` game,
                # not to the catalog row id.  Without the ownership matcher a
                # yield-active sorengame would be drained as if this were an
                # unrelated manual corner once such a row becomes eligible.
                corner_owns_game=corner_game_matcher(g),
            )
        self.coordinator = coordinator

    def production_gate_open(self):
        return (not self.require_production_flag
                or (self.production_corner_enabled and production_enabled(os.environ)))

    def eligible(self):
        return self.duration_minutes is not None and self.production_gate_open()

    def _read_state(self):
        if not self.path.exists():
            return {"schema_version": 1, "status": "idle"}
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise NewCornerError("new-corner state is unreadable") from exc
        if (not isinstance(state, dict) or state.get("schema_version") != 1
                or not isinstance(state.get("status"), str)):
            raise NewCornerError("new-corner state is invalid")
        return state

    def _save(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, state)

    def observations(self):
        if not self.path.exists():
            return []
        state = self._read_state()
        if state.get("game") != self.view_name:
            # Shared file owned by another new-corner row: nothing of ours to
            # observe; the owning manager reports it.
            return []
        return [state]

    def resources_released(self):
        # GameSwitch owns every view process and browser child; no detached
        # new-corner worker exists.
        return True

    def _canonical(self):
        try:
            with self.store.lock(exclusive=False):
                return self.store.canonical.load()[0]
        except GameSwitchBusyError:
            return None

    @staticmethod
    def _source(canonical):
        if canonical.get("phase") not in {"idle", "ready", "draining"}:
            raise NewCornerError("game-switch requires recovery")
        active = canonical.get("active")
        if canonical.get("phase") == "idle":
            if active is not None:
                raise NewCornerError("idle game-switch state has an active runtime")
            return None
        if not isinstance(active, dict):
            raise NewCornerError("active game-switch state has no runtime")
        return _identity(active)

    @staticmethod
    def _request_id(value):
        try:
            parsed = uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise NewCornerError("rotation request identity is invalid") from exc
        if str(parsed) != value:
            raise NewCornerError("rotation request identity is invalid")
        return value

    def _new_state(self, request_id):
        canonical = self._canonical()
        if canonical is None:
            return None
        source = self._source(canonical)
        if source and source["game"] == self.view_name:
            raise NewCornerError("new-corner view has no matching corner owner")
        now = self.clock()
        return {
            "schema_version": 1,
            "game": self.view_name,
            "corner": self.corner_id,
            "status": "starting",
            "rotation_request_id": request_id,
            "start_request_id": request_id,
            "switch_request_id": request_id,
            "previous_game": source["game"] if source else None,
            "previous_runtime_identity": source,
            "requested_at": now,
            "starting_at": now,
            "duration_minutes": self.duration_minutes,
        }

    def _mark_interrupted(self, state, reason):
        self._cancel_narration()
        state.update(status="interrupted", completed_at=self.clock(), end_reason=reason)
        state.pop("switch_request_id", None)
        state.pop("switch_status", None)
        self._save(state)
        self._clear_stop_request()
        return "completed"

    def _clear_stop_request(self):
        from .corner_rotation import clear_rotation_stop_request

        clear_rotation_stop_request(self.g, self.path)

    def _stop_requested(self):
        from .corner_rotation import rotation_stop_requested

        return rotation_stop_requested(self.g, self.path)

    def _dispatch_start(self, state):
        request_id = state.get("start_request_id")
        if not isinstance(request_id, str) or request_id != state.get("rotation_request_id"):
            raise NewCornerError("new-corner start request owner is invalid")
        source = state.get("previous_runtime_identity")
        if source is None:
            result = self.coordinator.start(self.view_name, request_id=request_id)
        else:
            result = self.coordinator.switch(
                self.view_name,
                request_id=request_id,
                payload={"expected_source": source},
            )
        status = getattr(result, "status", None)
        if status in PENDING_SWITCH_STATUSES:
            state.update(status="starting", switch_status=status)
            self._save(state)
            return "queued"
        if status != "succeeded":
            code = getattr(result, "error_code", None) or "switch_failed"
            state.update(
                status="failed",
                completed_at=self.clock(),
                last_error_code=code,
                start_failure_code=code if code in ROLLBACK_ERROR_CODES else None,
            )
            self._save(state)
            raise NewCornerError("new-corner view start did not succeed")
        receipt = getattr(result, "receipt", None)
        result_body = receipt.get("result") if isinstance(receipt, dict) else None
        if (not isinstance(receipt, dict)
                or receipt.get("status") != "succeeded"
                or receipt.get("request_id") != request_id
                or receipt.get("target") != self.view_name
                or receipt.get("operation") not in {"start", "switch"}
                or not isinstance(result_body, dict)
                or result_body.get("request_id") != request_id
                or result_body.get("status") != "succeeded"
                or result_body.get("to_game") != self.view_name):
            raise NewCornerError("new-corner start receipt identity is invalid")
        identity = _identity(result_body.get("active_runtime"), expected_game=self.view_name)
        if (identity is None
                or getattr(result, "request_id", None) != request_id
                or getattr(result, "to_game", None) != self.view_name
                or getattr(result, "generation", None) != identity["generation"]
                or receipt.get("generation") != identity["generation"]):
            raise NewCornerError("new-corner start result identity does not match receipt")
        canonical = self._canonical()
        if canonical is None:
            # The receipt is already terminal and proves the exact candidate
            # identity. Keep the write-ahead owner until canonical state can
            # be read and reconciled against it.
            state.update(status="starting", switch_status="in_progress",
                         starting_runtime_identity=identity)
            self._save(state)
            return "queued"
        active = canonical.get("active")
        if (canonical.get("phase") in {"ready", "draining"}
                and isinstance(active, dict)
                and _identity(active) == identity):
            pass
        elif _stable(canonical):
            return self._mark_interrupted(state, "operator-moved-after-start")
        else:
            state.update(status="starting", switch_status="in_progress",
                         starting_runtime_identity=identity)
            self._save(state)
            return "queued"
        try:
            started = dt.datetime.fromisoformat(
                str(receipt.get("updated_at")).replace("Z", "+00:00")
            ).timestamp()
        except (TypeError, ValueError, OverflowError):
            started = self.clock()
        state.pop("switch_request_id", None)
        state.pop("switch_status", None)
        state.pop("starting_runtime_identity", None)
        state.update(
            status="active",
            new_corner_runtime_identity=identity,
            started_at=started,
            ends_at=started + self.duration_minutes * 60,
        )
        self._save(state)
        self._init_narration(state)
        return "queued" if canonical.get("phase") == "draining" else None

    def _payload_file(self, identity):
        try:
            from .naming import runtime_directory

            runtime_id = identity.get("runtime_id") if isinstance(identity, dict) else None
            if not isinstance(runtime_id, str) or not runtime_id:
                return None
            return runtime_directory(Path(self.g.state_dir), runtime_id) / "new_corner_record.json"
        except Exception:
            return None

    def _active_frame_file(self, state):
        path = self._payload_file(state.get(RUNTIME_IDENTITY_KEY))
        return path.with_name(ACTIVE_FRAME_FILENAME) if path is not None else None

    def _read_payload(self, state):
        path = self._payload_file(state.get(RUNTIME_IDENTITY_KEY))
        if path is None:
            return None
        try:
            from .new_corner_view import load_payload

            return load_payload(path)
        except Exception:
            return None

    def _cancel_narration(self):
        try:
            from .new_corner_narration import cancel_pending

            return cancel_pending(self.g)
        except Exception:
            return 0

    def _write_active_frame(self, state, frame_index, speaking):
        try:
            from .new_corner_narration import write_active_frame

            path = self._active_frame_file(state)
            if path is not None:
                write_active_frame(path, frame_index, speaking, clock=self.clock)
        except Exception:
            pass

    def _voice_queue_observable(self):
        try:
            from .new_corner_narration import voice_queue_dir

            return voice_queue_dir(self.g).is_dir()
        except Exception:
            return False

    def _narration_audio_finished(self, pending):
        now = self.clock()
        timeout_at = pending.get("timeout_at")
        if type(timeout_at) in (int, float) and now >= timeout_at:
            return True
        if pending.get("wait") == "queue":
            try:
                from .new_corner_narration import voice_items_in_flight

                return voice_items_in_flight(self.g) == 0
            except Exception:
                return True
        fallback_until = pending.get("fallback_until")
        return type(fallback_until) not in (int, float) or now >= fallback_until

    def _init_narration(self, state):
        if not self.audio_enabled:
            return
        request_id = state.get("rotation_request_id")
        if not isinstance(request_id, str) or state.get("announce_request_id") == request_id:
            return
        state["announce_request_id"] = request_id
        state["narration_next_frame"] = 0
        state["narration_slides_completed"] = 0
        state["narration"] = {"enqueued": 0, "delivery_failed": 0, "skipped": 0, "frames": 0}
        self._save(state)
        self._narrate_due(state)

    def _narrate_due(self, state):
        """Publish and narrate at most one frame after the prior audio drains."""
        if not self.audio_enabled:
            return
        try:
            payload = self._read_payload(state)
            frames = payload.get("frames") if isinstance(payload, dict) else None
            if not isinstance(frames, list) or not frames:
                state["narration_error"] = "payload-unavailable"
                self._save(state)
                return
            state.pop("narration_error", None)
            frame_count = len(frames)
            state["narration_frame_count"] = frame_count

            pending = state.get("narration_pending")
            if isinstance(pending, dict):
                pending_index = pending.get("frame_index")
                if type(pending_index) is not int or isinstance(pending_index, bool):
                    pending_index = 0
                if self._narration_audio_finished(pending):
                    self._write_active_frame(state, pending_index, False)
                    state["narration_slides_completed"] = max(
                        int(state.get("narration_slides_completed", 0) or 0), pending_index + 1)
                    state["narration_next_frame"] = pending_index + 1
                    state.pop("narration_pending", None)
                    self._save(state)
                else:
                    self._write_active_frame(state, pending_index, pending.get("speaking") is True)
                    return
            elif pending is not None:
                state.pop("narration_pending", None)
                self._save(state)

            idx = state.get("narration_next_frame", 0)
            if type(idx) is not int or isinstance(idx, bool) or idx < 0:
                idx = 0
            if idx >= frame_count:
                state["narration_completed"] = True
                self._save(state)
                return

            from .new_corner_narration import (
                VOICE_DRAIN_TIMEOUT_S,
                estimated_speech_seconds,
                frame_narration_text,
                speech,
            )

            frame = frames[idx] if isinstance(frames[idx], dict) else {}
            speech_text = frame_narration_text(frame)
            fallback_seconds = estimated_speech_seconds(speech_text) or 12.0
            now = self.clock()
            ends_at = state.get("ends_at")
            if type(ends_at) in (int, float) and now + fallback_seconds > ends_at:
                state["narration_cutoff"] = True
                self._save(state)
                return

            request_id = state.get("rotation_request_id")
            request = f"{request_id}:{idx}" if isinstance(request_id, str) else f"frame:{idx}"
            identity = state.get(RUNTIME_IDENTITY_KEY)
            fence = None
            if isinstance(identity, dict) and type(ends_at) in (int, float):
                # The sink intentionally caps a fence lifetime at 120 s: it is
                # a start gate for one queued utterance, not the whole corner.
                # Keep a small encode/validation margin while retaining the
                # corner end as the outer bound.
                fence_expiry = min(ends_at, now + max(1.0, MAX_LIFETIME_S - 5.0))
                fence = {**identity, "expires_at": fence_expiry}
            speech_status = speech(
                self.g, speech_text, audio_enabled=True, request_id=request,
                runtime_fence=fence,
            )
            narr = state.get("narration")
            if not isinstance(narr, dict):
                narr = {"enqueued": 0, "delivery_failed": 0, "skipped": 0, "frames": 0}
            if speech_status == "sent":
                narr["enqueued"] = narr.get("enqueued", 0) + 1
            elif speech_status == "failed":
                narr["delivery_failed"] = narr.get("delivery_failed", 0) + 1
            else:
                narr["skipped"] = narr.get("skipped", 0) + 1
            narr["frames"] = idx + 1
            state["narration"] = narr

            queue_observable = speech_status == "sent" and self._voice_queue_observable()
            state["narration_pending"] = {
                "frame_index": idx,
                "speaking": speech_status == "sent",
                "wait": "queue" if queue_observable else "estimate",
                "started_at": now,
                "fallback_until": now + fallback_seconds,
                "timeout_at": now + max(VOICE_DRAIN_TIMEOUT_S, fallback_seconds + 5.0),
            }
            self._write_active_frame(state, idx, speech_status == "sent")
            self._save(state)
        except Exception:
            pass

    @staticmethod
    def _matches_active(canonical, identity):
        if canonical is None or not isinstance(canonical.get("active"), dict):
            return False
        try:
            actual = _identity(canonical["active"])
        except NewCornerError:
            return False
        return actual == identity

    def _wait_and_restore(self, state):
        identity = state.get(RUNTIME_IDENTITY_KEY)
        if (not isinstance(identity, dict)
                or set(identity) != set(RUNTIME_IDENTITY_KEYS)
                or identity.get("game") != self.view_name):
            raise NewCornerError("new-corner runtime owner identity is missing")
        while True:
            if self._stop_requested():
                return self._restore(state, end_reason="manual")
            canonical = self._canonical()
            if canonical is None:
                self._narrate_due(state)
                ends_at = state.get("ends_at")
                wait = self.poll_s if type(ends_at) not in (int, float) else max(0.05, ends_at - self.clock())
                self.sleep(min(self.poll_s, wait))
                continue
            phase = canonical.get("phase")
            if phase == "draining" and self._matches_active(canonical, identity):
                # Another owner has begun a GameSwitch request. Let that durable
                # request finish, then decide from the stable canonical owner.
                return "queued"
            if phase in {"stopping", "starting", "rolling_back"}:
                identities = []
                for key in ("active", "previous", "candidate"):
                    item = canonical.get(key)
                    if isinstance(item, dict):
                        try:
                            identities.append(_identity(item))
                        except NewCornerError:
                            continue
                if identity in identities:
                    return "queued"
            if not _stable(canonical):
                raise NewCornerError("new-corner runtime ownership is in an unsafe switch phase")
            if not self._matches_active(canonical, identity):
                return self._mark_interrupted(state, "operator-moved-during-new-corner")
            self._narrate_due(state)
            ends_at = state.get("ends_at")
            if type(ends_at) not in (int, float) or isinstance(ends_at, bool) or ends_at < 0:
                raise NewCornerError("new-corner end time is invalid")
            if state.get("narration_completed") is True:
                return self._restore(state, end_reason="audio-completed")
            remaining = ends_at - self.clock()
            if remaining <= 0:
                return self._restore(state, end_reason="duration")
            self.sleep(min(self.poll_s, remaining))

    def _restored_owner_matches(self, state, canonical, result):
        previous = state.get("previous_game")
        if previous is None:
            return (result.get("operation") == "stop"
                    and canonical.get("phase") == "idle"
                    and canonical.get("active") is None
                    and _stable(canonical))
        active = canonical.get("active")
        if (result.get("operation") != "switch"
                or result.get("generation") is None
                or canonical.get("phase") != "ready"
                or not isinstance(active, dict)
                or active.get("game") != previous
                or active.get("generation") != result.get("generation")
                or not _stable(canonical)):
            return False
        try:
            expected = _identity(result.get("active_runtime"), expected_game=previous)
            actual = _identity(active, expected_game=previous)
        except NewCornerError:
            return False
        return expected is not None and actual == expected

    def _restore_receipt_finished(self, state, canonical):
        request_id = state.get("restore_request_id")
        if not isinstance(request_id, str):
            return False
        try:
            receipt = self.store.receipts.load(request_id)
        except Exception:
            return False
        if (not isinstance(receipt, dict) or receipt.get("status") != "succeeded"
                or receipt.get("request_id") != request_id):
            return False
        result = receipt.get("result")
        if (not isinstance(result, dict)
                or result.get("from_game") != self.view_name
                or result.get("to_game") != state.get("previous_game")
                or result.get("status") != "succeeded"):
            return False
        return self._restored_owner_matches(state, canonical, result)

    def _restore(self, state, *, end_reason="duration"):
        self._cancel_narration()
        identity = state.get(RUNTIME_IDENTITY_KEY)
        if (not isinstance(identity, dict)
                or set(identity) != set(RUNTIME_IDENTITY_KEYS)
                or identity.get("game") != self.view_name):
            raise NewCornerError("new-corner runtime owner identity is missing before restore")
        if state.get("status") != "restoring":
            state.update(status="restoring", restore_requested_at=self.clock(), end_reason=end_reason)
            state["restore_request_id"] = str(uuid.uuid4())
            state["switch_request_id"] = state["restore_request_id"]
            self._save(state)
        else:
            end_reason = state.get("end_reason", end_reason)
        request_id = state.get("restore_request_id")
        if not isinstance(request_id, str) or request_id != state.get("switch_request_id"):
            raise NewCornerError("new-corner restore request owner is invalid")
        canonical = self._canonical()
        if canonical is None:
            return "queued"
        if self._restore_receipt_finished(state, canonical):
            state.update(status="completed", completed_at=self.clock(), end_reason=end_reason,
                         restored_runtime_identity=(
                             _identity(canonical["active"])
                             if isinstance(canonical.get("active"), dict) else None
                         ))
            state.pop("switch_request_id", None)
            state.pop("switch_status", None)
            self._save(state)
            self._clear_stop_request()
            return "completed"
        if canonical.get("phase") == "draining" and self._matches_active(canonical, identity):
            pass  # GameSwitch accepts a durable request behind the active drain.
        elif not (_stable(canonical) and self._matches_active(canonical, identity)):
            if _stable(canonical):
                return self._mark_interrupted(state, "operator-moved-before-restore")
            raise NewCornerError("new-corner restore source is not the owned runtime")

        previous = state.get("previous_game")
        payload = {"expected_source": identity}
        if previous is None:
            result = self.coordinator.stop(request_id=request_id, payload=payload)
        else:
            result = self.coordinator.switch(previous, request_id=request_id, payload=payload)
        status = getattr(result, "status", None)
        if status in PENDING_SWITCH_STATUSES:
            state.update(status="restoring", switch_status=status)
            self._save(state)
            return "queued"
        if status == "failed" and getattr(result, "error_code", None) == ERROR_SOURCE_FENCE_LOST:
            return self._mark_interrupted(state, "operator-moved-before-restore")
        if status != "succeeded":
            state.update(status="restoring", last_error_code=getattr(result, "error_code", None))
            self._save(state)
            raise NewCornerError("new-corner runtime restore did not succeed")
        canonical = self._canonical()
        if canonical is None:
            state.update(status="restoring", switch_status="queued")
            self._save(state)
            return "queued"
        receipt = getattr(result, "receipt", None)
        result_body = receipt.get("result") if isinstance(receipt, dict) else None
        if (not isinstance(result_body, dict)
                or result_body.get("from_game") != self.view_name
                or result_body.get("to_game") != previous
                or not self._restored_owner_matches(state, canonical, result_body)):
            raise NewCornerError("new-corner restore result has no matching canonical owner")
        restored = _identity(canonical["active"]) if isinstance(canonical.get("active"), dict) else None
        state.update(status="completed", completed_at=self.clock(), end_reason=end_reason,
                     restored_runtime_identity=restored)
        state.pop("switch_request_id", None)
        state.pop("switch_status", None)
        self._save(state)
        self._clear_stop_request()
        return "completed"

    def run_rotation(self, request_id):
        request_id = self._request_id(request_id)
        state = self._read_state()
        if state.get("rotation_request_id") == request_id and state.get("game") == self.view_name:
            status = state.get("status")
            if status in {"completed", "interrupted"}:
                return "completed"
            if status == "starting":
                if self._stop_requested():
                    switch_request_id = state.get("switch_request_id")
                    if (not isinstance(switch_request_id, str)
                            or switch_request_id != state.get("start_request_id")):
                        raise NewCornerError("new-corner start owner has no matching switch request")
                    try:
                        receipt = self.store.receipts.load(switch_request_id)
                    except Exception:
                        raise NewCornerError("new-corner start receipt cannot be verified") from None
                    if receipt is None:
                        # A stop marker can cancel a write-ahead reservation only
                        # before GameSwitch has durably accepted it.
                        return self._mark_interrupted(state, "operator-stopped-before-start")
                    # Accepted/queued/succeeded receipts are durable owners:
                    # replay the same request id instead of starting a new one.
                result = self._dispatch_start(state)
                if result is not None:
                    return result
            elif status == "active":
                return self._wait_and_restore(state)
            elif status == "restoring":
                return self._restore(state)
            else:
                raise NewCornerError("new-corner rotation owner needs recovery")
        else:
            if state.get("status") not in {"idle", "completed", "interrupted"}:
                raise NewCornerError("another new-corner execution owns the state")
            if not self.production_gate_open():
                raise NewCornerError("new-corner production path is disabled")
            state = self._new_state(request_id)
            if state is None:
                return "queued"
            if self._stop_requested():
                return self._mark_interrupted(state, "operator-stopped-before-start")
            self._save(state)
            result = self._dispatch_start(state)
            if result is not None:
                return result
        return self._wait_and_restore(state)

    def reconcile_failed_start(self, request_id):
        """Commit only a terminal receipt that proves this view never started."""
        try:
            request_id = self._request_id(request_id)
            with self.store.lock(exclusive=False):
                state = self._read_state()
                if (state.get("status") not in {"starting", "failed"}
                        or state.get("game") != self.view_name
                        or state.get("rotation_request_id") != request_id
                        or state.get("start_request_id") != request_id
                        or state.get("switch_request_id") != request_id):
                    return False
                receipt = self.store.receipts.load(request_id)
                canonical, missing = self.store.canonical.load()
                if receipt is None or missing:
                    return False
                result = receipt.get("result")
                previous = state.get("previous_runtime_identity")
                previous_game = state.get("previous_game")
                if (receipt.get("operation") not in {"start", "switch"}
                        or receipt.get("target") != self.view_name
                        or receipt.get("request_id") != request_id
                        or not isinstance(result, dict)
                        or result.get("request_id") != request_id
                        or result.get("to_game") != self.view_name
                        or receipt.get("status") not in {"failed", "rolled_back"}):
                    return False
                code = result.get("error_code")
                if state.get("status") == "failed" and state.get("last_error_code") != code:
                    return False
                if receipt.get("status") == "rolled_back":
                    restored_generation = result.get("restored_generation")
                    if (result.get("status") != "rolled_back"
                            or result.get("from_game") != previous_game
                            or code not in ROLLBACK_ERROR_CODES
                            or type(restored_generation) is not int
                            or result.get("generation") != receipt.get("generation")
                            or result.get("cleanup_pending") not in (None, False)
                            or canonical.get("phase") != "ready"
                            or not isinstance(canonical.get("active"), dict)
                            or canonical["active"].get("game") != previous_game
                            or type(canonical["active"].get("generation")) is not int
                            or canonical["active"]["generation"] < restored_generation
                            or canonical.get("candidate") is not None
                            or canonical.get("previous") is not None
                            or canonical.get("retiring")):
                        return False
                    _identity(canonical["active"], expected_game=previous_game)
                elif code == ERROR_SOURCE_FENCE_LOST:
                    if not _stable(canonical):
                        return False
                    active = canonical.get("active")
                    if isinstance(active, dict) and active.get("game") == self.view_name:
                        return False
                    if previous is None:
                        if previous_game is not None:
                            return False
                    elif not isinstance(previous, dict):
                        return False
                elif code == ERROR_QUIESCE_FAILED:
                    if (not _stable(canonical)
                            or previous is None
                            or not isinstance(canonical.get("active"), dict)
                            or _identity(canonical["active"]) != previous):
                        return False
                elif code == ERROR_ROLLBACK_FAILED:
                    # The start failed *and* its own rollback failed. Accept a
                    # terminal ``failed`` receipt only together with canonical
                    # state that proves the previous owner finished restoring.
                    if (result.get("status") != "failed"
                            or result.get("from_game") not in (None, previous_game)
                            or previous_game is None
                            or not _stable(canonical)
                            or not isinstance(canonical.get("active"), dict)
                            or canonical["active"].get("game") != previous_game
                            or type(canonical["active"].get("generation")) is not int
                            or canonical["active"]["generation"] < 1):
                        return False
                    _identity(canonical["active"], expected_game=previous_game)
                    if isinstance(previous, dict):
                        prior_generation = previous.get("generation")
                        if (type(prior_generation) is not int
                                or canonical["active"]["generation"] < prior_generation):
                            return False
                else:
                    return False
                state.update(status="interrupted",
                             completed_at=state.get("completed_at", self.clock()),
                             end_reason="switch-terminal-before-corner-active",
                             start_failure_code=(
                                 code if code in ROLLBACK_ERROR_CODES else None))
                state.pop("switch_request_id", None)
                state.pop("switch_status", None)
                self._save(state)
                self._clear_stop_request()
                return True
        except (OSError, ValueError, GameSwitchBusyError, NewCornerError):
            return False

    def settle_released_failure(self, request_id):
        """Retire an old failed owner after rotation proved its slot released.

        A released failure remains in the rotation audit, but the shared
        corner state file must become terminal before a later request can use
        it. Recheck the shared plane under its lock because the rotation's
        release proof and this write are separate operations.
        """
        try:
            request_id = self._request_id(request_id)
            with self.store.lock(exclusive=True):
                state = self._read_state()
                if (state.get("status") != "failed"
                        or state.get("game") != self.view_name
                        or state.get("rotation_request_id") != request_id
                        or state.get("started_at") is not None
                        or state.get(RUNTIME_IDENTITY_KEY) is not None):
                    return False
                canonical, missing = self.store.canonical.load()
                if missing or not _stable(canonical):
                    return False
                if (canonical.get("operation") is not None
                        or canonical.get("request_id") is not None
                        or canonical.get("deadline_at") is not None):
                    return False
                active = _identity(canonical.get("active"))
                if active is None or active["game"] == self.view_name:
                    return False
                receipt = self.store.receipts.load(request_id)
                if (isinstance(receipt, dict)
                        and receipt.get("status") not in TERMINAL_RECEIPT_STATUSES):
                    return False
                queued = self.store.receipts.queued()
                if not isinstance(queued, list) or any(
                        isinstance(row, dict) and row.get("request_id") == request_id
                        for row in queued):
                    return False
                state.update(status="interrupted",
                             completed_at=state.get("completed_at") or self.clock(),
                             end_reason="released-failure-before-retry")
                self._save(state)
                self._clear_stop_request()
                return True
        except (OSError, ValueError, GameSwitchError, NewCornerError):
            return False

    def stop(self):
        """Request a durable early finish; the running owner performs restore."""
        from .corner_catalog import rotation_enabled
        from .corner_rotation import stop_manual

        def request_stop():
            state = self._read_state()
            if (state.get("status") not in {"starting", "active", "restoring"}
                    or state.get("game") != self.view_name):
                return "not-active"
            from .corner_rotation import STOP_REQUEST_DIR
            path = Path(self.g.state_dir) / STOP_REQUEST_DIR / self.path.name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write_json(path, {"state_file": self.path.name, "requested_at": self.clock()})
            return "queued"

        if rotation_enabled(self.g):
            return stop_manual(self.g, self, request_stop)
        return request_stop()
