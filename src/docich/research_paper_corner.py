"""Production lifecycle owner for the cross-disciplinary research paper corner.

Scheduling and shared program-slot arbitration stay in corner_rotation and
corner_adapters. GameSwitch owns boundary waits, runtime teardown, rollback,
and restoration; this module persists the research paper corner's request and
full runtime identity, plus the structured draft generation pipeline. This
corner runs a bounded duration display with overlay progression.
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
    GameSwitchStore,
    atomic_write_json,
)
from .new_corner_runtime import (
    RESEARCH_PAPER_SPEC,
    build_draft,
    citation_urls,
    load_corner_fixture,
    progress_frames,
    render_overlay,
    status_overlay_entry,
    validate_status,
)
from .overlay_queue import append_event, regenerate_overlay
from .research_paper_discovery import discover_candidates
from .research_paper_draft import generate_record
from .research_paper_primary import fetch_primary_paper
from .trading.soren_output import resolve_soren_root

RESEARCH_PAPER_VIEW_NAME = "research-paper-view"
STATE_FILENAME = "research_paper_corner.json"
MAX_DURATION_MINUTES = 14
MIN_DURATION_MINUTES = 1
RESTORE_RECOVERY_TIMEOUT_S = 420.0
RUNTIME_IDENTITY_KEYS = ("game", "runtime_id", "generation", "lease_id")
PENDING_SWITCH_STATUSES = frozenset({"queued", "in_progress", "busy"})
ROLLBACK_ERROR_CODES = frozenset({
    ERROR_AGENT_START_FAILED,
    ERROR_PREPARE_FAILED,
    ERROR_QUIESCE_FAILED,
    ERROR_READINESS_TIMEOUT,
    ERROR_START_FAILED,
    ERROR_TIMEOUT,
})


class ResearchPaperCornerError(RuntimeError):
    pass


def _identity(runtime, *, expected_game=None):
    if runtime is None:
        return None
    if not isinstance(runtime, dict):
        raise ResearchPaperCornerError("game-switch runtime identity is invalid")
    identity = {key: runtime.get(key) for key in RUNTIME_IDENTITY_KEYS}
    if (not all(isinstance(identity[key], str) and identity[key] for key in
                ("game", "runtime_id", "lease_id"))
            or type(identity["generation"]) is not int
            or identity["generation"] < 1
            or (expected_game is not None and identity["game"] != expected_game)):
        raise ResearchPaperCornerError("game-switch runtime identity is incomplete")
    return identity


def _stable(canonical):
    phase = canonical.get("phase")
    return (phase in {"idle", "ready"}
            and canonical.get("candidate") is None
            and canonical.get("previous") is None
            and not canonical.get("retiring"))


def _send_overlay(g, payload: dict) -> None:
    root = resolve_soren_root(g)
    try:
        append_event(root, payload, strict=True, regenerate=False)
        if not regenerate_overlay(root):
            raise ResearchPaperCornerError("Soren overlay regeneration failed")
    except Exception as exc:
        raise ResearchPaperCornerError("Soren overlay queue delivery failed") from exc


class ResearchPaperCornerManager:
    def __init__(self, g, *, duration_minutes=None, coordinator=None,
                 clock=time.time, sleep=time.sleep, poll_s=1.0):
        if duration_minutes is not None and (
                type(duration_minutes) is not int
                or not MIN_DURATION_MINUTES <= duration_minutes <= MAX_DURATION_MINUTES):
            raise ResearchPaperCornerError(
                f"research paper duration must be an integer from {MIN_DURATION_MINUTES} to {MAX_DURATION_MINUTES} minutes"
            )
        if type(poll_s) not in (int, float) or poll_s <= 0:
            raise ResearchPaperCornerError("research paper poll interval must be positive")
        self.g = g
        self.duration_minutes = duration_minutes
        self.clock, self.sleep, self.poll_s = clock, sleep, float(poll_s)
        self.path = Path(g.state_dir) / STATE_FILENAME
        self.state_path = self.path
        self.store = GameSwitchStore(g.state_dir)
        if coordinator is None:
            from .adapters import make_coordinator_adapter
            from .stream_category import commit_hook

            announce_running_game = commit_hook(g)

            def announce_after_commit(game):
                if game != RESEARCH_PAPER_VIEW_NAME:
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
        return True

    def _read_state(self):
        if not self.path.exists():
            return {"schema_version": 1, "status": "idle"}
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ResearchPaperCornerError("research paper corner state is unreadable") from exc
        if (not isinstance(state, dict) or state.get("schema_version") != 1
                or not isinstance(state.get("status"), str)):
            raise ResearchPaperCornerError("research paper corner state is invalid")
        return state

    def _save(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, state)

    def observations(self):
        if not self.path.exists():
            return []
        state = self._read_state()
        if state.get("game", RESEARCH_PAPER_VIEW_NAME) != RESEARCH_PAPER_VIEW_NAME:
            raise ResearchPaperCornerError("research paper corner state owner is invalid")
        return [state]

    def resources_released(self):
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
            raise ResearchPaperCornerError("game-switch requires recovery")
        active = canonical.get("active")
        if canonical.get("phase") == "idle":
            if active is not None:
                raise ResearchPaperCornerError("idle game-switch state has an active runtime")
            return None
        if canonical.get("phase") == "ready" and not isinstance(active, dict):
            raise ResearchPaperCornerError("ready game-switch state has no active runtime")
        if canonical.get("phase") == "draining" and not isinstance(active, dict):
            raise ResearchPaperCornerError("draining game-switch state has no active runtime")
        return _identity(active)

    @staticmethod
    def _request_id(value):
        try:
            parsed = uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ResearchPaperCornerError("rotation request identity is invalid") from exc
        if str(parsed) != value:
            raise ResearchPaperCornerError("rotation request identity is invalid")
        return value

    def _discovery_queries(self) -> list[str]:
        raw = self._raw_config()
        queries = raw.get("discovery_queries")
        if isinstance(queries, list) and queries:
            return [str(q) for q in queries[:3] if isinstance(q, str) and q.strip()]
        return [
            "arXiv new preprint surprising result 2026",
            "openreview.net recent paper novel method 2026",
            "biorxiv medrxiv preprint unexpected finding 2026",
        ]

    def _raw_config(self) -> dict:
        import tomllib
        if not getattr(self.g, "config_path", None) or not self.g.config_path.is_file():
            return {}
        raw = tomllib.loads(self.g.config_path.read_text()).get("research_paper_corner", {})
        return raw if isinstance(raw, dict) else {}

    def _run_discovery_primary_draft(self, request_id: str, now: float) -> dict:
        env = dict(os.environ)
        env["DOCICH_RESEARCH_PAPER_DISCOVERY_ENABLED"] = "1"
        env["DOCICH_RESEARCH_PAPER_PRIMARY_ENABLED"] = "1"
        env["DOCICH_RESEARCH_PAPER_DIRECT_ENABLED"] = "1"
        env["DOCICH_ALLOW_REAL_AI"] = "1"
        env["DOCICH_REPLY_WEB_SEARCH_ENABLED"] = "1"
        env["DOCICH_REPLY_WEB_SEARCH_BACKEND"] = "cloudflare"

        queries = self._discovery_queries()
        raw_config = self._raw_config()
        script_agents = raw_config.get("script_agents", "")
        if script_agents:
            env["DOCICH_PAPER_SCRIPT_DIRECT_ENABLED"] = "1"

        discovery = discover_candidates(
            queries,
            env=env,
            timeout_sec=45.0,
            clock=lambda: self.clock(),
        )
        if not discovery.ok or not discovery.candidates:
            raise ResearchPaperCornerError(f"discovery failed: {discovery.status}")

        candidate = discovery.candidates[0]

        primary = fetch_primary_paper(
            candidate,
            queries_used=discovery.queries_used,
            env=env,
            timeout_sec=30.0,
            clock=lambda: self.clock(),
        )
        if not primary.ok or primary.metadata is None or primary.bundle is None:
            raise ResearchPaperCornerError(f"primary fetch failed: {primary.status}")

        draft = generate_record(
            primary.metadata,
            primary.bundle,
            agents=script_agents or "cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8",
            env=env,
            timeout_sec=45.0,
            clock=lambda: self.clock(),
        )
        if not draft.ok or draft.record is None:
            raise ResearchPaperCornerError(f"draft generation failed: {draft.status}")

        record = dict(draft.record)
        record["rotation_request_id"] = request_id
        record["selected_at"] = now
        record["discovery_queries"] = list(discovery.queries_used)
        return record

    def _new_state(self, request):
        request_id = self._request_id(request.get("request_id"))
        canonical = self._canonical()
        if canonical is None:
            return None
        source = self._source(canonical)
        if source and source["game"] == RESEARCH_PAPER_VIEW_NAME:
            raise ResearchPaperCornerError("research paper view has no matching corner owner")
        now = self.clock()
        try:
            record = self._run_discovery_primary_draft(request_id, now)
        except ResearchPaperCornerError as exc:
            return {
                "schema_version": 1,
                "game": RESEARCH_PAPER_VIEW_NAME,
                "status": "interrupted",
                "rotation_request_id": request_id,
                "requested_at": request.get("selected_at", now),
                "completed_at": now,
                "end_reason": f"pipeline-failed: {exc}",
            }
        return {
            "schema_version": 1,
            "game": RESEARCH_PAPER_VIEW_NAME,
            "status": "starting",
            "rotation_request_id": request_id,
            "start_request_id": request_id,
            "switch_request_id": request_id,
            "previous_game": source["game"] if source else None,
            "previous_runtime_identity": source,
            "requested_at": request.get("selected_at", now),
            "starting_at": now,
            "paper_record": record,
        }

    def _mark_interrupted(self, state, reason):
        state.update(status="interrupted", completed_at=self.clock(), end_reason=reason)
        state.pop("switch_request_id", None)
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
            raise ResearchPaperCornerError("research paper start request owner is invalid")
        source = state.get("previous_runtime_identity")
        if source is None:
            result = self.coordinator.start(RESEARCH_PAPER_VIEW_NAME, request_id=request_id)
        else:
            result = self.coordinator.switch(
                RESEARCH_PAPER_VIEW_NAME,
                request_id=request_id,
                payload={"expected_source": source},
            )
        status = getattr(result, "status", None)
        if status in PENDING_SWITCH_STATUSES:
            state.update(status="starting", switch_status=status)
            self._save(state)
            return "queued"
        if status != "succeeded":
            state.update(
                status="failed",
                completed_at=self.clock(),
                last_error_code=getattr(result, "error_code", None) or "switch_failed",
            )
            self._save(state)
            raise ResearchPaperCornerError("research paper view start did not succeed")
        receipt = getattr(result, "receipt", None)
        result_body = receipt.get("result") if isinstance(receipt, dict) else None
        if (not isinstance(receipt, dict)
                or receipt.get("status") != "succeeded"
                or receipt.get("request_id") != request_id
                or receipt.get("target") != RESEARCH_PAPER_VIEW_NAME
                or receipt.get("operation") not in {"start", "switch"}
                or not isinstance(result_body, dict)
                or result_body.get("request_id") != request_id
                or result_body.get("status") != "succeeded"
                or result_body.get("to_game") != RESEARCH_PAPER_VIEW_NAME):
            raise ResearchPaperCornerError("research paper start receipt identity is invalid")
        identity = _identity(result_body.get("active_runtime"), expected_game=RESEARCH_PAPER_VIEW_NAME)
        if (identity is None
                or getattr(result, "request_id", None) != request_id
                or getattr(result, "to_game", None) != RESEARCH_PAPER_VIEW_NAME
                or getattr(result, "generation", None) != identity["generation"]
                or receipt.get("generation") != identity["generation"]):
            raise ResearchPaperCornerError("research paper start result identity does not match receipt")
        canonical = self._canonical()
        if canonical is None:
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
        state.update(
            status="active",
            paper_runtime_identity=identity,
            started_at=started,
            ends_at=started + self.duration_minutes * 60,
        )
        state.pop("starting_runtime_identity", None)
        self._save(state)
        return "queued" if canonical.get("phase") == "draining" else None

    @staticmethod
    def _matches_active(canonical, identity):
        if canonical is None or not isinstance(canonical.get("active"), dict):
            return False
        try:
            actual = _identity(canonical["active"])
        except ResearchPaperCornerError:
            return False
        return actual == identity

    def _send_overlay_update(self, state):
        record = state.get("paper_record")
        if not record:
            return
        try:
            overlay = render_overlay(record, RESEARCH_PAPER_SPEC.corner_id)
            frames = progress_frames(record, RESEARCH_PAPER_SPEC.corner_id)
            status_entry = status_overlay_entry(record, RESEARCH_PAPER_SPEC.corner_id)
            validate_status(record, frames, RESEARCH_PAPER_SPEC.corner_id)
        except Exception as exc:
            raise ResearchPaperCornerError(f"overlay render failed: {exc}") from exc

        _send_overlay(self.g, {
            "ts": int(self.clock()),
            "category": "system",
            "level": "info",
            "title": overlay["title"],
            "body": overlay["summary"] or "研究論文コーナーを開始します",
            "source_id": f"research-paper:{state.get('rotation_request_id')}:overlay",
        })

        for frame in frames:
            _send_overlay(self.g, {
                "ts": int(self.clock()),
                "category": "system",
                "level": "info",
                "title": frame["heading"],
                "body": frame["text"][:400],
                "source_id": f"research-paper:{state.get('rotation_request_id')}:frame:{frame['index']}",
            })

        _send_overlay(self.g, {
            "ts": int(self.clock()),
            "category": "system",
            "level": "info",
            "title": status_entry["title"],
            "body": f"コーナー進行: {status_entry['startIndex']+1}/{status_entry['totalFrames']} 章",
            "source_id": f"research-paper:{state.get('rotation_request_id')}:status",
        })

    def _wait_and_restore(self, state):
        paper_identity = state.get("paper_runtime_identity")
        if (not isinstance(paper_identity, dict)
                or set(paper_identity) != set(RUNTIME_IDENTITY_KEYS)
                or paper_identity.get("game") != RESEARCH_PAPER_VIEW_NAME):
            raise ResearchPaperCornerError("research paper runtime owner identity is missing")
        self._send_overlay_update(state)

        while True:
            if self._stop_requested():
                return self._restore(state, end_reason="manual")
            canonical = self._canonical()
            if canonical is None:
                self.sleep(min(self.poll_s, max(0.05, state["ends_at"] - self.clock())))
                continue
            phase = canonical.get("phase")
            if phase == "draining" and self._matches_active(canonical, paper_identity):
                self._save(state)
                return "queued"
            if phase in {"stopping", "starting", "rolling_back"}:
                identities = []
                for key in ("active", "previous", "candidate"):
                    item = canonical.get(key)
                    if isinstance(item, dict):
                        try:
                            identities.append(_identity(item))
                        except ResearchPaperCornerError:
                            continue
                if paper_identity in identities:
                    self._save(state)
                    return "queued"
            if not _stable(canonical):
                raise ResearchPaperCornerError("research paper runtime ownership is in an unsafe switch phase")
            if not self._matches_active(canonical, paper_identity):
                return self._mark_interrupted(state, "operator-moved-during-research-paper")
            remaining = state.get("ends_at")
            if type(remaining) not in (int, float) or remaining < 0:
                raise ResearchPaperCornerError("research paper end time is invalid")
            remaining = remaining - self.clock()
            if remaining <= 0:
                return self._restore(state)
            self.sleep(min(self.poll_s, remaining))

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
                or result.get("from_game") != RESEARCH_PAPER_VIEW_NAME
                or result.get("to_game") != state.get("previous_game")
                or result.get("status") != "succeeded"):
            return False
        return self._restored_owner_matches(state, canonical, result)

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
        except ResearchPaperCornerError:
            return False
        return expected is not None and actual == expected

    def _restore(self, state, *, end_reason="duration", timeout_s=None,
                 allow_boundary_timeout_extension=True):
        from .game_switch import ERROR_SOURCE_FENCE_LOST

        paper_identity = state.get("paper_runtime_identity")
        if (not isinstance(paper_identity, dict)
                or set(paper_identity) != set(RUNTIME_IDENTITY_KEYS)
                or paper_identity.get("game") != RESEARCH_PAPER_VIEW_NAME):
            raise ResearchPaperCornerError("research paper runtime owner identity is missing before restore")
        if state.get("status") != "restoring":
            state.update(status="restoring", restore_requested_at=self.clock(), end_reason=end_reason)
            state["restore_request_id"] = str(uuid.uuid4())
            state["switch_request_id"] = state["restore_request_id"]
            self._save(state)
        else:
            end_reason = state.get("end_reason", end_reason)
        request_id = state.get("restore_request_id")
        if not isinstance(request_id, str) or request_id != state.get("switch_request_id"):
            raise ResearchPaperCornerError("research paper restore request owner is invalid")
        canonical = self._canonical()
        if canonical is None:
            return "queued"
        if self._restore_receipt_finished(state, canonical):
            result = self.store.receipts.load(request_id)["result"]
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
        if canonical.get("phase") == "draining" and self._matches_active(canonical, paper_identity):
            pass
        elif not (_stable(canonical) and self._matches_active(canonical, paper_identity)):
            if _stable(canonical):
                return self._mark_interrupted(state, "operator-moved-before-restore")
            raise ResearchPaperCornerError("research paper restore source is not the owned runtime")

        previous = state.get("previous_game")
        payload = {"expected_source": paper_identity}
        if previous is None:
            result = self.coordinator.stop(request_id=request_id, payload=payload,
                                           timeout_s=timeout_s)
        else:
            result = self.coordinator.switch(
                previous, request_id=request_id, payload=payload, timeout_s=timeout_s,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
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
            raise ResearchPaperCornerError("research paper runtime restore did not succeed")
        canonical = self._canonical()
        if canonical is None:
            state.update(status="restoring", switch_status="queued")
            self._save(state)
            return "queued"
        result_data = getattr(result, "receipt", None)
        result_body = result_data.get("result") if isinstance(result_data, dict) else None
        if (not isinstance(result_body, dict)
                or result_body.get("from_game") != RESEARCH_PAPER_VIEW_NAME
                or result_body.get("to_game") != previous
                or not self._restored_owner_matches(state, canonical, result_body)):
            raise ResearchPaperCornerError("research paper restore result has no matching canonical owner")
        restored = _identity(canonical["active"]) if isinstance(canonical.get("active"), dict) else None
        state.update(status="completed", completed_at=self.clock(), end_reason=end_reason,
                     restored_runtime_identity=restored)
        state.pop("switch_request_id", None)
        state.pop("switch_status", None)
        self._save(state)
        self._clear_stop_request()
        return "completed"

    def recover_failed_restore(self):
        state = self._read_state()
        if state.get("status") != "restoring":
            return "noop"
        request_id = state.get("restore_request_id")
        if not isinstance(request_id, str) or request_id != state.get("switch_request_id"):
            return "noop"
        record = state.get("restore_recovery")
        if not isinstance(record, dict) or not isinstance(record.get("request_id"), str):
            record = {"request_id": str(uuid.uuid4()), "original_request_id": request_id,
                      "created_at": self.clock()}
            state["restore_recovery"] = record
            self._save(state)
        if state.get("restore_request_id") != record["request_id"]:
            state["restore_request_id"] = record["request_id"]
            state["switch_request_id"] = record["request_id"]
            self._save(state)
        canonical = self._canonical()
        if canonical is None or canonical.get("phase") in {"stopping", "starting", "rolling_back"}:
            return "queued"
        return self._restore(state, end_reason=state.get("end_reason", "game-completed"),
                             timeout_s=RESTORE_RECOVERY_TIMEOUT_S,
                             allow_boundary_timeout_extension=False)

    def run_rotation(self, request_id):
        if self.duration_minutes is None:
            raise ResearchPaperCornerError("research paper duration is required for the opt-in catalog entry")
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
                        raise ResearchPaperCornerError("research paper start owner has no matching switch request")
                    try:
                        receipt = self.store.receipts.load(switch_request_id)
                    except Exception:
                        raise ResearchPaperCornerError("research paper start receipt cannot be verified") from None
                    if receipt is None:
                        return self._mark_interrupted(state, "operator-stopped-before-start")
                result = self._dispatch_start(state)
                if result is not None:
                    return result
            elif status == "active":
                return self._wait_and_restore(state)
            elif status == "restoring":
                return self._restore(state)
            else:
                raise ResearchPaperCornerError("research paper rotation owner needs recovery")
        else:
            if state.get("status") not in {"idle", "completed", "interrupted"}:
                raise ResearchPaperCornerError("another research paper execution owns the state")
            if not self._stop_requested():
                state = self._new_state({"request_id": request_id})
                if state is None:
                    return "queued"
                if state.get("status") == "interrupted":
                    self._save(state)
                    return "completed"
                if self._stop_requested():
                    return self._mark_interrupted(state, "operator-stopped-before-start")
                self._save(state)
                result = self._dispatch_start(state)
                if result is not None:
                    return result
        return self._wait_and_restore(state)

    def reconcile_failed_start(self, request_id):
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
                        or receipt.get("target") != RESEARCH_PAPER_VIEW_NAME
                        or receipt.get("request_id") != request_id
                        or not isinstance(result, dict)
                        or result.get("request_id") != request_id
                        or result.get("to_game") != RESEARCH_PAPER_VIEW_NAME
                        or receipt.get("status") not in {"failed", "rolled_back"}):
                    return False
                code = result.get("error_code")
                if (state.get("status") == "failed"
                        and state.get("last_error_code") != code):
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
                    if isinstance(active, dict) and active.get("game") == RESEARCH_PAPER_VIEW_NAME:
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
                state.update(status="interrupted", completed_at=state.get("completed_at", self.clock()),
                             end_reason="switch-terminal-before-corner-active")
                state.pop("switch_request_id", None)
                state.pop("switch_status", None)
                self._save(state)
                self._clear_stop_request()
                return True
        except (OSError, ValueError, GameSwitchBusyError, ResearchPaperCornerError):
            return False

    def stop(self):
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