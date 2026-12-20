"""Bounded lifecycle owner for the read-only 時事ニュースコーナー program view.

Scheduling and shared program-slot arbitration stay in corner_rotation and
corner_adapters. GameSwitch owns boundary waits, runtime teardown, rollback and
restoration; this module only persists the corner's request, the full runtime
identity and a fixed end time. It never fetches during the display window
(the program adapter fetched and validated the briefing before the switch
committed), never talks to Twitch and never writes briefings into state.

The catalog entry is enabled for the rolling rotation and can also be reserved
from the WebUI manual queue. It ends early after all slides finish, and always
ends on the reviewed duration bound or an explicit stop.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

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
from .jiji_news_view import PROGRESS_FILENAME, VIEW_NAME

STATE_FILENAME = "jiji_news_corner.json"
BRIEFING_DIRNAME = "jiji-news"
PAYLOAD_FILENAME = "jiji_news_payload.json"
#: ``jiji_news_corner.json`` 内の runtime identity 鍵（``_announce_once`` が payload の
#: 箇所を辿るために jiji_news_narration と共有する固定名）。
RUNTIME_IDENTITY_KEY = "jiji_news_runtime_identity"
DEFAULT_DURATION_MINUTES = 9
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


class JijiNewsCornerError(RuntimeError):
    """A fixed, non-sensitive 時事ニュースコーナー corner lifecycle failure."""


def _identity(runtime, *, expected_game=None):
    if runtime is None:
        return None
    if not isinstance(runtime, dict):
        raise JijiNewsCornerError("game-switch runtime identity is invalid")
    identity = {key: runtime.get(key) for key in RUNTIME_IDENTITY_KEYS}
    if (not all(isinstance(identity[key], str) and identity[key] for key in
                ("game", "runtime_id", "lease_id"))
            or type(identity["generation"]) is not int
            or identity["generation"] < 1
            or (expected_game is not None and identity["game"] != expected_game)):
        raise JijiNewsCornerError("game-switch runtime identity is incomplete")
    return identity


def _stable(canonical):
    phase = canonical.get("phase")
    return (phase in {"idle", "ready"}
            and canonical.get("candidate") is None
            and canonical.get("previous") is None
            and not canonical.get("retiring"))


class JijiNewsCornerManager:
    """Run one bounded 時事ニュースコーナー display under the shared GameSwitch slot."""

    def __init__(self, g, *, duration_minutes=DEFAULT_DURATION_MINUTES, coordinator=None,
                 audio_enabled=False, speaker=None, soren_root=None, payload_file=None,
                 clock=time.time, sleep=time.sleep, poll_s=1.0):
        if (type(duration_minutes) is not int
                or not 1 <= duration_minutes <= MAX_DURATION_MINUTES):
            raise JijiNewsCornerError(
                f"jiji_news duration must be an integer from 1 to {MAX_DURATION_MINUTES} minutes")
        if type(poll_s) not in (int, float) or poll_s <= 0:
            raise JijiNewsCornerError("jiji_news poll interval must be positive")
        if type(audio_enabled) is not bool:
            raise JijiNewsCornerError("jiji_news audio setting must be boolean")
        self.g = g
        self.duration_minutes = duration_minutes
        self.audio_enabled = audio_enabled
        self.speaker = speaker
        self.soren_root = Path(soren_root) if soren_root is not None else None
        self.payload_file = (Path(payload_file) if payload_file is not None
                             else Path(g.state_dir) / BRIEFING_DIRNAME / PAYLOAD_FILENAME)
        self.clock, self.sleep, self.poll_s = clock, sleep, float(poll_s)
        self.path = Path(g.state_dir) / STATE_FILENAME
        self.state_path = self.path
        self.store = GameSwitchStore(g.state_dir)
        if coordinator is None:
            from .adapters import make_coordinator_adapter
            from .stream_category import commit_hook

            announce_running_game = commit_hook(g)

            def announce_after_commit(game):
                # The synthetic view has no reviewed category/title mapping.
                # Keep the displaced game's metadata while it is on screen; the
                # normal hook runs again after restoration.
                if game != VIEW_NAME:
                    announce_running_game(game)

            coordinator = GameSwitchCoordinator(
                self.store,
                lambda spec: make_coordinator_adapter(g, spec),
                post_commit=announce_after_commit,
            )
        self.coordinator = coordinator

    def eligible(self):
        if self.duration_minutes is None:
            return False
        try:
            from .jiji_news_briefing import (
                ARCHIVE_RELATIVE_PATH, load_covered_ids, read_breaking_archive,
                select_uncovered,
            )
            from .trading.soren_output import resolve_soren_root

            root = self.soren_root or resolve_soren_root(self.g)
            records = read_breaking_archive(
                Path(root) / ARCHIVE_RELATIVE_PATH,
                now=self.clock(), clock=self.clock,
            )
            return bool(select_uncovered(records, load_covered_ids(Path(self.g.state_dir))))
        except Exception:
            return False

    def _payload_path(self):
        return Path(self.payload_file)

    def _progress_path(self):
        return self._payload_path().with_name(PROGRESS_FILENAME)

    def _read_payload(self):
        try:
            from .jiji_news_view import load_payload

            return load_payload(self._payload_path())
        except Exception:
            return None

    def _read_state(self):
        if not self.path.exists():
            return {"schema_version": 1, "status": "idle"}
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise JijiNewsCornerError("jiji_news corner state is unreadable") from exc
        if (not isinstance(state, dict) or state.get("schema_version") != 1
                or not isinstance(state.get("status"), str)):
            raise JijiNewsCornerError("jiji_news corner state is invalid")
        return state

    def _save(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, state)

    def observations(self):
        if not self.path.exists():
            return []
        state = self._read_state()
        if state.get("game", VIEW_NAME) != VIEW_NAME:
            raise JijiNewsCornerError("jiji_news corner state owner is invalid")
        return [state]

    def resources_released(self):
        # GameSwitch owns every view process and browser child; no detached
        # jiji_news worker exists.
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
            raise JijiNewsCornerError("game-switch requires recovery")
        active = canonical.get("active")
        if canonical.get("phase") == "idle":
            if active is not None:
                raise JijiNewsCornerError("idle game-switch state has an active runtime")
            return None
        if not isinstance(active, dict):
            raise JijiNewsCornerError("active game-switch state has no runtime")
        return _identity(active)

    @staticmethod
    def _request_id(value):
        try:
            parsed = uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise JijiNewsCornerError("rotation request identity is invalid") from exc
        if str(parsed) != value:
            raise JijiNewsCornerError("rotation request identity is invalid")
        return value

    def _new_state(self, request_id):
        canonical = self._canonical()
        if canonical is None:
            return None
        source = self._source(canonical)
        if source and source["game"] == VIEW_NAME:
            raise JijiNewsCornerError("jiji_news view has no matching corner owner")
        now = self.clock()
        return {
            "schema_version": 1,
            "game": VIEW_NAME,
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

    def _stamp_completion_observability(self, state, completed_at):
        """Keep end reason, slide progress and elapsed time diagnosable."""
        start = (state.get("active_observed_at") or state.get("started_at")
                 or state.get("starting_at") or state.get("requested_at"))
        if type(start) in (int, float) and type(completed_at) in (int, float):
            state["actual_elapsed_seconds"] = round(max(0.0, completed_at - start), 3)
        for key in ("narration_slide_count", "narration_slides_completed"):
            value = state.get(key, 0)
            state[key] = value if type(value) is int and value >= 0 else 0

    def _mark_interrupted(self, state, reason):
        self._cancel_narration()
        completed_at = self.clock()
        self._stamp_completion_observability(state, completed_at)
        state.update(status="interrupted", completed_at=completed_at, end_reason=reason)
        self._mark_covered_if_needed(state)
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
            raise JijiNewsCornerError("jiji_news start request owner is invalid")
        source = state.get("previous_runtime_identity")
        if source is None:
            result = self.coordinator.start(VIEW_NAME, request_id=request_id)
        else:
            result = self.coordinator.switch(
                VIEW_NAME,
                request_id=request_id,
                payload={"expected_source": source},
            )
        status = getattr(result, "status", None)
        if status in PENDING_SWITCH_STATUSES:
            state.update(status="starting", switch_status=status)
            self._save(state)
            return "queued"
        if status != "succeeded":
            completed_at = self.clock()
            self._stamp_completion_observability(state, completed_at)
            state.update(
                status="failed",
                completed_at=completed_at,
                last_error_code=getattr(result, "error_code", None) or "switch_failed",
            )
            self._save(state)
            raise JijiNewsCornerError("jiji_news view start did not succeed")
        receipt = getattr(result, "receipt", None)
        result_body = receipt.get("result") if isinstance(receipt, dict) else None
        if (not isinstance(receipt, dict)
                or receipt.get("status") != "succeeded"
                or receipt.get("request_id") != request_id
                or receipt.get("target") != VIEW_NAME
                or receipt.get("operation") not in {"start", "switch"}
                or not isinstance(result_body, dict)
                or result_body.get("request_id") != request_id
                or result_body.get("status") != "succeeded"
                or result_body.get("to_game") != VIEW_NAME):
            raise JijiNewsCornerError("jiji_news start receipt identity is invalid")
        identity = _identity(result_body.get("active_runtime"), expected_game=VIEW_NAME)
        if (identity is None
                or getattr(result, "request_id", None) != request_id
                or getattr(result, "to_game", None) != VIEW_NAME
                or getattr(result, "generation", None) != identity["generation"]
                or receipt.get("generation") != identity["generation"]):
            raise JijiNewsCornerError("jiji_news start result identity does not match receipt")
        canonical = self._canonical()
        if canonical is None:
            # The receipt is already terminal and proves the exact candidate
            # identity. Keep the write-ahead owner until canonical state can be
            # read and reconciled against it.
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
            jiji_news_runtime_identity=identity,
            started_at=started,
            active_observed_at=self.clock(),
            ends_at=started + self.duration_minutes * 60,
            hard_ends_at=started + MAX_DURATION_MINUTES * 60,
        )
        self._save(state)
        self._announce_once(state)
        return "queued" if canonical.get("phase") == "draining" else None

    def _audio_observer_g(self):
        """Config-shaped view used only to resolve this manager's explicit Soren root."""
        if self.soren_root is None:
            return self.g
        return SimpleNamespace(
            webui=SimpleNamespace(soren_root=str(self.soren_root)),
            repo_root=getattr(self.g, "repo_root", Path.cwd()),
            state_dir=getattr(self.g, "state_dir", None),
        )

    def _cancel_narration(self):
        try:
            from .jiji_news_narration import cancel_pending, voice_queue_dir

            return cancel_pending(self._audio_observer_g(), queue_dir=voice_queue_dir(self._audio_observer_g()))
        except Exception:
            return 0

    def _write_progress(self, slide_index, speaking):
        try:
            from .jiji_news_narration import write_progress

            write_progress(self._progress_path(), slide_index, speaking, clock=self.clock)
        except Exception:
            pass

    def _voice_queue_observable(self):
        try:
            from .jiji_news_narration import voice_queue_dir

            return voice_queue_dir(self._audio_observer_g()).is_dir()
        except Exception:
            return False

    def _narration_audio_status(self, pending):
        try:
            from .jiji_news_narration import playback_wait_status

            return playback_wait_status(self._audio_observer_g(), pending, clock=self.clock)
        except Exception:
            # If the exact playback observer itself is broken, the corner has no
            # evidence that the slide was read. Retry instead of silently
            # advancing; the bounded corner hard-stop remains the liveness escape.
            return "failed"

    def _mark_covered_if_needed(self, state):
        if state.get("covered_marked") is True:
            return
        slide_count = state.get("narration_slide_count", 0)
        completed = state.get("narration_slides_completed", 0)
        if type(slide_count) is not int or slide_count <= 0:
            return
        if type(completed) is not int or completed < 0:
            completed = 0
        majority = completed * 2 >= slide_count
        normal_completion = (state.get("status") == "completed"
                             and state.get("end_reason") in {"audio-completed", "slides-completed", "duration"})
        if not normal_completion and not majority:
            return
        ids = state.get("archive_ids")
        if not isinstance(ids, list) or any(not isinstance(item, str) or not item for item in ids):
            return
        try:
            from .jiji_news_briefing import load_covered_ids, save_covered_ids

            existing = load_covered_ids(Path(self.g.state_dir))
            save_covered_ids(Path(self.g.state_dir), sorted(existing) + list(ids))
            state["covered_marked"] = True
        except Exception:
            pass

    def _announce_once(self, state):
        """Initialize slide narration once per corner request."""
        request_id = state.get("rotation_request_id")
        if not isinstance(request_id, str) or state.get("announce_request_id") == request_id:
            return
        state["announce_request_id"] = request_id
        payload = self._read_payload()
        if payload is None:
            state["narration_error"] = "payload-unavailable"
            self._save(state)
            return
        state.pop("narration_error", None)
        state["archive_ids"] = list(payload.get("archive_ids") or [])
        state["narration_slide_count"] = len(payload.get("slides") or [])
        state["narration_next_slide"] = 0
        state["narration_slides_completed"] = 0
        state["narration_enqueue_attempts"] = {}
        state["overlay_announcements"] = {"sent": 0, "failed": 0, "skipped": 0}
        state["narration"] = {"enqueued": 0, "delivery_failed": 0, "skipped": 0, "slides": 0}
        self._save(state)
        self._narrate_due(state)

    def _narrate_due(self, state):
        """Advance at most one slide after its own narration has finished."""
        try:
            payload = self._read_payload()
            if payload is None:
                state["narration_error"] = "payload-unavailable"
                self._save(state)
                return
            slides = payload.get("slides") or []
            slide_count = len(slides)
            state["narration_slide_count"] = slide_count
            pending = state.get("narration_pending")
            if isinstance(pending, dict):
                pending_index = pending.get("slide_index")
                if type(pending_index) is not int or isinstance(pending_index, bool):
                    pending_index = 0
                if pending.get("wait") == "enqueue-retry":
                    retry_at = pending.get("retry_at")
                    if type(retry_at) in (int, float) and self.clock() < retry_at:
                        self._write_progress(pending_index, False)
                        return
                    state.pop("narration_pending", None)
                    self._save(state)
                else:
                    audio_status = self._narration_audio_status(pending)
                    if audio_status == "finished":
                        self._write_progress(pending_index, False)
                        state["narration_slides_completed"] = max(
                            int(state.get("narration_slides_completed", 0) or 0), pending_index + 1)
                        state["narration_next_slide"] = pending_index + 1
                        state.pop("narration_pending", None)
                        self._save(state)
                    elif audio_status == "failed":
                        from .jiji_news_narration import ENQUEUE_RETRY_SECONDS

                        narr = state.get("narration")
                        if not isinstance(narr, dict):
                            narr = {"enqueued": 0, "delivery_failed": 0, "skipped": 0, "slides": 0}
                        narr["playback_retried"] = narr.get("playback_retried", 0) + 1
                        state["narration"] = narr
                        state["narration_next_slide"] = pending_index
                        state["narration_pending"] = {
                            "slide_index": pending_index,
                            "speaking": False,
                            "wait": "enqueue-retry",
                            "retry_reason": "playback-not-completed",
                            "retry_at": self.clock() + ENQUEUE_RETRY_SECONDS,
                            "started_at": self.clock(),
                        }
                        self._write_progress(pending_index, False)
                        self._save(state)
                        return
                    else:
                        self._write_progress(pending_index, pending.get("speaking") is True)
                        return
            elif pending is not None:
                state.pop("narration_pending", None)
                self._save(state)

            idx = state.get("narration_next_slide", 0)
            if type(idx) is not int or isinstance(idx, bool) or idx < 0:
                idx = 0
            if idx >= slide_count:
                state["narration_completed"] = True
                if "narration_completed_at" not in state:
                    state["narration_completed_at"] = self.clock()
                    if self.audio_enabled:
                        from .jiji_news_narration import PLAYBACK_TAIL_SECONDS

                        state["narration_tail_until"] = self.clock() + PLAYBACK_TAIL_SECONDS
                self._save(state)
                return
            slide = slides[idx]
            started = self.clock()
            request_id = state.get("rotation_request_id")
            attempts = state.get("narration_enqueue_attempts")
            if not isinstance(attempts, dict):
                attempts = {}
            attempt_key = str(idx)
            attempt = attempts.get(attempt_key, 0)
            if type(attempt) is not int or isinstance(attempt, bool) or attempt < 0:
                attempt = 0
            attempt += 1
            attempts[attempt_key] = attempt
            state["narration_enqueue_attempts"] = attempts
            # A retry is a new legitimate occurrence, not a duplicate of the
            # dropped playback. Keep the dedup scope distinct even within the
            # sink's short same-text suppression window.
            self._save(state)
            request = (f"{request_id}:{idx}:try{attempt}" if isinstance(request_id, str)
                       else f"slide:{idx}:try{attempt}")
            speech_text = slide.get("speech_text") if isinstance(slide.get("speech_text"), str) else ""
            speaking = False
            speech_status = "skipped"
            before_items = set()
            played_log_offset = 0
            queue_name = None
            if self.audio_enabled:
                from .jiji_news_narration import (
                    ENQUEUE_RETRY_SECONDS, find_new_voice_item,
                    find_voice_item_by_dedup_scope,
                    played_log_offset as current_played_log_offset,
                    speech, speech_dedup_scope, voice_item_snapshot,
                )

                observer_g = self._audio_observer_g()
                try:
                    before_items = voice_item_snapshot(observer_g)
                    played_log_offset = current_played_log_offset(observer_g)
                except Exception:
                    before_items = set()
                    played_log_offset = 0
                speech_status = speech(
                    observer_g, speech_text, audio_enabled=True, speaker=self.speaker,
                    request_id=request,
                    generation_model=payload.get("generation_model", ""),
                )
                if speech_status == "sent":
                    try:
                        from .jiji_news_briefing import sanitize_speech_text

                        clean_speech_text = sanitize_speech_text(speech_text)
                        scope = speech_dedup_scope(request)
                        queue_name = find_voice_item_by_dedup_scope(observer_g, scope, clean_speech_text)
                        if queue_name is None:
                            queue_name = find_new_voice_item(observer_g, before_items, clean_speech_text)
                    except Exception:
                        queue_name = None
                speaking = speech_status == "sent" and isinstance(queue_name, str) and bool(queue_name)
            narr = state.get("narration")
            if not isinstance(narr, dict):
                narr = {"enqueued": 0, "delivery_failed": 0, "skipped": 0, "slides": 0}
            if speaking:
                narr["enqueued"] = narr.get("enqueued", 0) + 1
            elif speech_status == "sent":
                narr["enqueue_unconfirmed"] = narr.get("enqueue_unconfirmed", 0) + 1
            elif speech_status == "failed":
                narr["delivery_failed"] = narr.get("delivery_failed", 0) + 1
            else:
                narr["skipped"] = narr.get("skipped", 0) + 1
            narr["slides"] = idx + 1
            state["narration"] = narr

            if self.audio_enabled and (speech_status == "failed" or (speech_status == "sent" and not speaking)):
                state["narration_next_slide"] = idx
                state["narration_pending"] = {
                    "slide_index": idx,
                    "speaking": False,
                    "wait": "enqueue-retry",
                    "retry_reason": "enqueue-not-accepted" if speech_status == "sent" else "enqueue-failed",
                    "retry_at": started + ENQUEUE_RETRY_SECONDS,
                    "started_at": started,
                }
                self._write_progress(idx, False)
                self._save(state)
                return

            from .jiji_news_narration import (
                MUTED_SLIDE_SECONDS, estimated_speech_seconds,
                playback_timeout_seconds,
            )

            if self.audio_enabled:
                fallback_seconds = estimated_speech_seconds(speech_text) or MUTED_SLIDE_SECONDS
            else:
                fallback_seconds = MUTED_SLIDE_SECONDS
            queue_observable = speaking and self._voice_queue_observable()
            state["narration_pending"] = {
                "slide_index": idx,
                "speaking": speaking,
                "wait": ("playback" if speaking and queue_name
                         else "queue" if queue_observable else "estimate"),
                "queue_name": queue_name,
                "played_log_offset": played_log_offset,
                "started_at": started,
                "fallback_until": started + fallback_seconds,
                "timeout_at": started + playback_timeout_seconds(speech_text),
            }
            self._write_progress(idx, speaking)
            self._save(state)
        except Exception:
            pass

    @staticmethod
    def _matches_active(canonical, identity):
        if canonical is None or not isinstance(canonical.get("active"), dict):
            return False
        try:
            actual = _identity(canonical["active"])
        except JijiNewsCornerError:
            return False
        return actual == identity

    def _wait_and_restore(self, state):
        identity = state.get("jiji_news_runtime_identity")
        if (not isinstance(identity, dict)
                or set(identity) != set(RUNTIME_IDENTITY_KEYS)
                or identity.get("game") != VIEW_NAME):
            raise JijiNewsCornerError("jiji_news runtime owner identity is missing")
        while True:
            if self._stop_requested():
                return self._restore(state, end_reason="manual")
            canonical = self._canonical()
            if canonical is None:
                ends_at = state.get("ends_at")
                self._narrate_due(state)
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
                        except JijiNewsCornerError:
                            continue
                if identity in identities:
                    return "queued"
            if not _stable(canonical):
                raise JijiNewsCornerError("jiji_news runtime ownership is in an unsafe switch phase")
            if not self._matches_active(canonical, identity):
                return self._mark_interrupted(state, "operator-moved-during-jiji_news")
            ends_at = state.get("ends_at")
            if type(ends_at) not in (int, float) or isinstance(ends_at, bool) or ends_at < 0:
                raise JijiNewsCornerError("jiji_news end time is invalid")
            self._narrate_due(state)
            if state.get("narration_error") == "payload-unavailable":
                return self._restore(state, end_reason="payload-unavailable")
            if state.get("narration_completed") is True:
                tail_until = state.get("narration_tail_until")
                if self.audio_enabled and type(tail_until) in (int, float) and self.clock() < tail_until:
                    self.sleep(min(self.poll_s, tail_until - self.clock()))
                    continue
                reason = "audio-completed" if self.audio_enabled else "slides-completed"
                return self._restore(state, end_reason=reason)
            now = self.clock()
            remaining = ends_at - now
            if remaining <= 0:
                hard_ends_at = state.get("hard_ends_at")
                started_at = state.get("started_at")
                if type(hard_ends_at) not in (int, float) and type(started_at) in (int, float):
                    hard_ends_at = started_at + MAX_DURATION_MINUTES * 60
                    state["hard_ends_at"] = hard_ends_at
                    self._save(state)
                narration_incomplete = state.get("narration_completed") is not True
                if (self.audio_enabled and narration_incomplete
                        and type(hard_ends_at) in (int, float) and now < hard_ends_at):
                    self.sleep(min(self.poll_s, hard_ends_at - now))
                    continue
                reason = "max-duration" if self.audio_enabled and narration_incomplete else "duration"
                return self._restore(state, end_reason=reason)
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
        except JijiNewsCornerError:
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
                or result.get("from_game") != VIEW_NAME
                or result.get("to_game") != state.get("previous_game")
                or result.get("status") != "succeeded"):
            return False
        return self._restored_owner_matches(state, canonical, result)

    def _restore(self, state, *, end_reason="duration"):
        self._cancel_narration()
        identity = state.get("jiji_news_runtime_identity")
        if (not isinstance(identity, dict)
                or set(identity) != set(RUNTIME_IDENTITY_KEYS)
                or identity.get("game") != VIEW_NAME):
            raise JijiNewsCornerError("jiji_news runtime owner identity is missing before restore")
        if state.get("status") != "restoring":
            state.update(status="restoring", restore_requested_at=self.clock(), end_reason=end_reason)
            state["restore_request_id"] = str(uuid.uuid4())
            state["switch_request_id"] = state["restore_request_id"]
            self._save(state)
        else:
            end_reason = state.get("end_reason", end_reason)
        request_id = state.get("restore_request_id")
        if not isinstance(request_id, str) or request_id != state.get("switch_request_id"):
            raise JijiNewsCornerError("jiji_news restore request owner is invalid")
        canonical = self._canonical()
        if canonical is None:
            return "queued"
        if self._restore_receipt_finished(state, canonical):
            completed_at = self.clock()
            self._stamp_completion_observability(state, completed_at)
            state.update(status="completed", completed_at=completed_at, end_reason=end_reason,
                         restored_runtime_identity=(
                             _identity(canonical["active"])
                             if isinstance(canonical.get("active"), dict) else None
                         ))
            self._mark_covered_if_needed(state)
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
            raise JijiNewsCornerError("jiji_news restore source is not the owned runtime")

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
            raise JijiNewsCornerError("jiji_news runtime restore did not succeed")
        canonical = self._canonical()
        if canonical is None:
            state.update(status="restoring", switch_status="queued")
            self._save(state)
            return "queued"
        receipt = getattr(result, "receipt", None)
        result_body = receipt.get("result") if isinstance(receipt, dict) else None
        if (not isinstance(result_body, dict)
                or result_body.get("from_game") != VIEW_NAME
                or result_body.get("to_game") != previous
                or not self._restored_owner_matches(state, canonical, result_body)):
            raise JijiNewsCornerError("jiji_news restore result has no matching canonical owner")
        restored = _identity(canonical["active"]) if isinstance(canonical.get("active"), dict) else None
        completed_at = self.clock()
        self._stamp_completion_observability(state, completed_at)
        state.update(status="completed", completed_at=completed_at, end_reason=end_reason,
                     restored_runtime_identity=restored)
        self._mark_covered_if_needed(state)
        state.pop("switch_request_id", None)
        state.pop("switch_status", None)
        self._save(state)
        self._clear_stop_request()
        return "completed"

    def run_rotation(self, request_id):
        request_id = self._request_id(request_id)
        state = self._read_state()
        if state.get("rotation_request_id") == request_id:
            status = state.get("status")
            if status in {"completed", "interrupted"}:
                return "completed"
            if status == "starting":
                if self._stop_requested():
                    switch_request_id = state.get("switch_request_id")
                    if (not isinstance(switch_request_id, str)
                            or switch_request_id != state.get("start_request_id")):
                        raise JijiNewsCornerError("jiji_news start owner has no matching switch request")
                    try:
                        receipt = self.store.receipts.load(switch_request_id)
                    except Exception:
                        raise JijiNewsCornerError("jiji_news start receipt cannot be verified") from None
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
                raise JijiNewsCornerError("jiji_news rotation owner needs recovery")
        else:
            if state.get("status") not in {"idle", "completed", "interrupted"}:
                raise JijiNewsCornerError("another jiji_news execution owns the state")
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
                        or receipt.get("target") != VIEW_NAME
                        or receipt.get("request_id") != request_id
                        or not isinstance(result, dict)
                        or result.get("request_id") != request_id
                        or result.get("to_game") != VIEW_NAME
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
                    if isinstance(active, dict) and active.get("game") == VIEW_NAME:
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
                            or canonical["active"].get("generation") < 1):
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
                             end_reason="switch-terminal-before-corner-active")
                state.pop("switch_request_id", None)
                state.pop("switch_status", None)
                self._save(state)
                self._clear_stop_request()
                return True
        except (OSError, ValueError, GameSwitchBusyError, JijiNewsCornerError):
            return False

    def settle_released_failure(self, request_id):
        """Retire an old failed owner after rotation proved its slot released.

        A released failure remains in the rotation audit, but the single
        corner state file must become terminal before a later request can use
        it. Recheck the shared plane under its lock because the rotation's
        release proof and this write are separate operations.
        """
        try:
            request_id = self._request_id(request_id)
            with self.store.lock(exclusive=True):
                state = self._read_state()
                if (state.get("status") != "failed"
                        or state.get("rotation_request_id") != request_id
                        or state.get("started_at") is not None
                        or state.get("jiji_news_runtime_identity") is not None):
                    return False
                canonical, missing = self.store.canonical.load()
                if missing or not _stable(canonical):
                    return False
                if (canonical.get("operation") is not None
                        or canonical.get("request_id") is not None
                        or canonical.get("deadline_at") is not None):
                    return False
                active = _identity(canonical.get("active"))
                if active is None or active["game"] == VIEW_NAME:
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
        except (OSError, ValueError, GameSwitchError, JijiNewsCornerError):
            return False

    def stop(self):
        """Request a durable early finish; the running owner performs restore."""
        from .corner_catalog import rotation_enabled
        from .corner_rotation import stop_manual

        def request_stop():
            state = self._read_state()
            if state.get("status") not in {"starting", "active", "restoring"}:
                return "not-active"
            from .corner_rotation import STOP_REQUEST_DIR
            path = Path(self.g.state_dir) / STOP_REQUEST_DIR / self.path.name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write_json(path, {"state_file": self.path.name, "requested_at": self.clock()})
            return "queued"

        if rotation_enabled(self.g):
            return stop_manual(self.g, self, request_stop)
        return request_stop()
