import json
from pathlib import Path
import sys
import uuid
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.corner_adapters import CornerExecutionError, TsuitateCornerAdapter
from docich.corner_catalog import Corner
from docich.tsuitate_beta_control import ControlError
from docich.tsuitate_corner import TsuitateCornerError, TsuitateCornerManager
from docich.tsuitate_view import VIEW_NAME
from docich.hanjuku.state.regions import flow as _flow, journal as _journal


REQ = "11111111-1111-4111-8111-111111111111"


def _global(tmp_path):
    state = tmp_path / "run"
    state.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(state_dir=state, config_path=None)


def _status(state="stopped", **kw):
    value = {
        "state": state,
        "runId": None,
        "gameId": None,
        "brainVersion": "tsuitate-brain-v2",
        "completedGames": 0,
        "reservedGames": 0,
        "stopRequested": False,
        "readyForNextRun": state in {"stopped", "finished", "queue_timeout"},
    }
    value.update(kw)
    return value


def _active_state():
    identity = {
        "game": VIEW_NAME,
        "runtime_id": "g4-a1b2c3d4",
        "generation": 4,
        "lease_id": str(uuid.uuid4()),
    }
    return {
        "schema_version": 1,
        "game": VIEW_NAME,
        "status": "active",
        "rotation_request_id": REQ,
        "view_runtime_identity": identity,
        "beta_started": True,
        "started_at": 1000.0,
    }, identity


def _canonical(identity):
    return {
        "phase": "ready",
        "active": dict(identity),
        "candidate": None,
        "previous": None,
        "retiring": [],
    }


def _settled_result(**overrides):
    value = {"outcome": "win", "reason": "checkmate", "endedAt": "2026-10-06T00:05:00.000Z",
             "moveNumber": 9, "resultConfidence": "verified"}
    value.update(overrides)
    return value


def test_eligible_requires_ready_singleton(tmp_path):
    g = _global(tmp_path)
    manager = TsuitateCornerManager(g, coordinator=object(), control=lambda *_: _status())
    assert manager.eligible() is True
    manager.control = lambda *_: _status("paused", readyForNextRun=False)
    assert manager.eligible() is False


def test_start_is_idempotent_after_ambiguous_control_response(tmp_path):
    g = _global(tmp_path)
    calls = []
    phase = {"accepted": False}

    def control(action, run_id=None):
        calls.append((action, run_id))
        if action == "status":
            if phase["accepted"]:
                return _status("queued", runId=REQ, reservedGames=1, readyForNextRun=False)
            return _status()
        if action == "start":
            phase["accepted"] = True
            raise ControlError("control_timeout")
        raise AssertionError(action)

    manager = TsuitateCornerManager(g, coordinator=object(), control=control)
    state = {"schema_version": 1, "game": VIEW_NAME, "status": "active",
             "rotation_request_id": REQ, "beta_started": False}
    manager._save(state)

    assert manager._ensure_beta_started(state) == "queued"
    assert manager._ensure_beta_started(state) is None
    assert [action for action, _ in calls].count("start") == 1
    assert state["beta_started"] is True


def test_paused_result_blocks_corner_until_explicit_reconcile(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    state["rotation_request_id"] = REQ
    manager = TsuitateCornerManager(
        g, coordinator=object(),
        control=lambda *_: _status("paused", runId=REQ, readyForNextRun=False),
        sleep=lambda *_: None,
    )
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    restored = []
    monkeypatch.setattr(manager, "_restore", lambda *_args, **_kwargs: restored.append(True) or "completed")

    assert manager._wait_and_restore(state) == "queued"
    assert restored == []
    assert json.loads(manager.path.read_text())["beta_state"] == "paused"




def test_ambiguous_start_recovery_still_announces_the_opening(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    state.update(beta_started=False, previous_brain_version="tsuitate-brain-v36")
    published = []
    manager = TsuitateCornerManager(
        g, coordinator=object(),
        control=lambda *_: _status("finished", runId=REQ, brainVersion="tsuitate-brain-v37",
                                  completedGames=1, reservedGames=1,
                                  readyForNextRun=True),
        sleep=lambda *_: None,
        announce_intro=lambda g, *, request_id, brain_change=None, audio_enabled: (
            published.append(brain_change) or dict(_COUNTS)),
    )
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_restore", lambda *_a, **_k: "completed")

    assert manager._wait_and_restore(state) == "completed"
    assert len(published) == 1
    assert published[0] is not None and "前回はbrain v36、今回はv37です" in published[0]


def test_finished_match_restores_owned_view(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    manager = TsuitateCornerManager(
        g, coordinator=object(),
        control=lambda *_: _status(
            "finished", runId=REQ, completedGames=1, reservedGames=1,
            readyForNextRun=True,
        ),
        sleep=lambda *_: None,
    )
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    seen = []
    monkeypatch.setattr(
        manager, "_restore",
        lambda current, *, end_reason: seen.append((current, end_reason)) or "completed",
    )

    assert manager._wait_and_restore(state) == "completed"
    assert seen[0][1] == "game-completed"


def test_manual_stop_requests_beta_stop_before_restore(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    responses = iter([
        _status("playing", runId=REQ, reservedGames=1, readyForNextRun=False),
        _status("stopped", runId=REQ, reservedGames=1, readyForNextRun=True),
    ])
    calls = []

    def control(action, run_id=None):
        calls.append((action, run_id))
        if action == "stop":
            return _status("draining", runId=REQ, reservedGames=1, readyForNextRun=False)
        return next(responses)

    manager = TsuitateCornerManager(g, coordinator=object(), control=control, sleep=lambda *_: None)
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_stop_requested", lambda: True)
    seen = []
    monkeypatch.setattr(
        manager, "_restore",
        lambda current, *, end_reason: seen.append(end_reason) or "completed",
    )

    assert manager._wait_and_restore(state) == "completed"
    assert ("stop", REQ) in calls
    assert seen == ["manual"]


def test_manual_stop_before_beta_start_does_not_start_match(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    state["beta_started"] = False
    calls = []

    def control(action, run_id=None):
        calls.append((action, run_id))
        if action == "status":
            return _status()
        raise AssertionError(f"unexpected beta action: {action}")

    manager = TsuitateCornerManager(
        g, coordinator=object(), control=control, sleep=lambda *_: None
    )
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_stop_requested", lambda: True)
    restored = []
    monkeypatch.setattr(
        manager, "_restore",
        lambda current, *, end_reason: restored.append(end_reason) or "completed",
    )

    assert manager._wait_and_restore(state) == "completed"
    assert restored == ["manual"]
    assert calls == [("status", None)]


def test_finished_match_records_the_settled_result_for_this_run(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    manager = TsuitateCornerManager(
        g, coordinator=object(),
        control=lambda *_: _status("finished", runId=REQ, completedGames=1, reservedGames=1,
                                  readyForNextRun=True, gameResult=_settled_result()),
        sleep=lambda *_: None,
    )
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_restore", lambda *_a, **_k: "completed")

    assert manager._wait_and_restore(state) == "completed"
    saved = json.loads(manager.path.read_text())
    assert saved["beta_result"] == _settled_result()
    assert "yourPieces" not in saved["beta_result"]


@pytest.mark.parametrize("run_id,beta_state", [(None, "finished"), (REQ, "playing"), (REQ, "stopped")])
def test_result_is_not_recorded_without_a_settled_owned_match(tmp_path, run_id, beta_state):
    g = _global(tmp_path)
    state, _identity = _active_state()
    manager = TsuitateCornerManager(
        g, coordinator=object(),
        control=lambda *_: _status(beta_state, runId=run_id,
                                   completedGames=1 if beta_state == "finished" else 0,
                                   reservedGames=1, readyForNextRun=beta_state == "finished",
                                   gameResult=_settled_result()),
    )
    manager._save(state)

    assert manager._control_status(state) is not None
    assert json.loads(manager.path.read_text()).get("beta_result") is None


def test_result_from_another_run_fails_closed_without_recording_it(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    manager = TsuitateCornerManager(
        g, coordinator=object(),
        control=lambda *_: _status("finished", runId="other-run", completedGames=1,
                                   reservedGames=1, readyForNextRun=True,
                                   gameResult=_settled_result()),
        sleep=lambda *_: None,
    )
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))

    with pytest.raises(TsuitateCornerError, match="another run"):
        manager._wait_and_restore(state)
    assert json.loads(manager.path.read_text()).get("beta_result") is None


def test_match_deadline_stops_once_then_restores_with_its_own_reason(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    clock = {"now": 1000.0}
    calls = []
    responses = iter([
        _status("playing", runId=REQ, reservedGames=1, readyForNextRun=False),
        _status("draining", runId=REQ, reservedGames=1, readyForNextRun=False),
        _status("stopped", runId=REQ, reservedGames=1, readyForNextRun=True),
    ])

    def control(action, run_id=None):
        calls.append((action, run_id))
        if action == "stop":
            return _status("draining", runId=REQ, reservedGames=1, readyForNextRun=False)
        return next(responses)

    manager = TsuitateCornerManager(g, coordinator=object(), control=control,
                                    sleep=lambda *_: clock.__setitem__("now", clock["now"] + 60),
                                    poll_s=1.0, max_match_seconds=60)
    manager.clock = lambda: clock["now"]
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_stop_requested", lambda: False)
    seen = []
    monkeypatch.setattr(manager, "_restore",
                        lambda _s, *, end_reason: seen.append(end_reason) or "completed")

    # The bound is measured from the first active observation, so the very first
    # tick cannot already be expired.
    assert manager._wait_and_restore(state) == "completed"
    assert seen == ["match-timeout"]
    assert [action for action, _ in calls].count("stop") == 1
    saved = json.loads(manager.path.read_text())
    assert saved["beta_timeout_requested"] is True
    assert saved["beta_active_since"] == 1000.0


def test_operator_stop_wins_over_the_deadline_in_the_end_reason(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    state["beta_timeout_requested"] = True
    state["beta_active_since"] = 0.0
    clock = {"now": 100_000.0}
    responses = iter([
        _status("playing", runId=REQ, reservedGames=1, readyForNextRun=False),
        _status("stopped", runId=REQ, reservedGames=1, readyForNextRun=True),
    ])

    def control(action, run_id=None):
        if action == "stop":
            return _status("draining", runId=REQ, reservedGames=1, readyForNextRun=False)
        return next(responses)

    manager = TsuitateCornerManager(g, coordinator=object(), control=control,
                                    sleep=lambda *_: None, max_match_seconds=60)
    manager.clock = lambda: clock["now"]
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_stop_requested", lambda: True)
    seen = []
    monkeypatch.setattr(manager, "_restore",
                        lambda _s, *, end_reason: seen.append(end_reason) or "completed")

    assert manager._wait_and_restore(state) == "completed"
    assert seen == ["manual"]


def test_match_deadline_never_expires_before_the_match_is_active(tmp_path, monkeypatch):
    g = _global(tmp_path)
    state, identity = _active_state()
    manager = TsuitateCornerManager(g, coordinator=object(),
                                    control=lambda *_: _status("stopped", runId=REQ,
                                                                reservedGames=1, readyForNextRun=True),
                                    sleep=lambda *_: None, max_match_seconds=1)
    manager.clock = lambda: 10_000.0
    manager._save(state)
    monkeypatch.setattr(manager, "_canonical", lambda: _canonical(identity))
    monkeypatch.setattr(manager, "_stop_requested", lambda: False)
    monkeypatch.setattr(manager, "_restore", lambda *_a, **_k: "completed")

    assert manager._wait_and_restore(state) == "completed"
    saved = json.loads(manager.path.read_text())
    assert saved.get("beta_timeout_requested") is None
    assert saved.get("beta_active_since") is None


def test_out_of_range_max_match_seconds_is_rejected(tmp_path):
    g = _global(tmp_path)
    for bad in [0, -1, float("nan"), float("inf"), 86401, "600", True]:
        with pytest.raises(TsuitateCornerError, match="out of range"):
            TsuitateCornerManager(g, coordinator=object(), control=lambda *_: _status(),
                                  max_match_seconds=bad)


def test_rotation_adapter_loads_only_beta_control_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    env_file = home / ".config" / "docich" / "webui.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text(
        "DOCICH_BETA_CONTROL_SECRET=fixture-control-secret-12345678901234567890\n"
        "DOCICH_BETA_CONTROL_URL=https://docich-tsuitate-bot.fixture.workers.dev\n"
        "DOCICH_WEBUI_TOKEN=operator-secret-never-export\n"
        "OTHER_PRIVATE_VALUE=never-read\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))
    for key in ("DOCICH_BETA_CONTROL_SECRET", "DOCICH_BETA_CONTROL_URL",
                "DOCICH_WEBUI_TOKEN", "DOCICH_WEBUI_READONLY_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    adapter = TsuitateCornerAdapter(
        _global(tmp_path), Corner("tsuitate", "tsuitate", VIEW_NAME, manual_only=True)
    )
    captured = {}

    def eligible():
        import os
        captured["secret"] = os.environ.get("DOCICH_BETA_CONTROL_SECRET")
        captured["url"] = os.environ.get("DOCICH_BETA_CONTROL_URL")
        captured["webui"] = os.environ.get("DOCICH_WEBUI_TOKEN")
        captured["other"] = os.environ.get("OTHER_PRIVATE_VALUE")
        return True

    adapter.manager.eligible = eligible
    assert adapter.eligible() is True
    assert captured == {
        "secret": "fixture-control-secret-12345678901234567890",
        "url": "https://docich-tsuitate-bot.fixture.workers.dev",
        "webui": None,
        "other": None,
    }
    import os
    assert os.environ.get("DOCICH_BETA_CONTROL_SECRET") is None
    assert os.environ.get("DOCICH_BETA_CONTROL_URL") is None


def test_rotation_run_scope_carries_only_beta_control_env(tmp_path, monkeypatch):
    """The match — not just eligibility — runs with the control capability.

    ``TsuitateCornerManager`` calls status/start/stop from this process, and
    ``TsuitateProgramViewAdapter._game_session_env`` reads this same process
    environment while the switch materializes the view's tmux session.
    """
    home = tmp_path / "home"
    env_file = home / ".config" / "docich" / "webui.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text(
        "DOCICH_BETA_CONTROL_SECRET=fixture-control-secret-12345678901234567890\n"
        "DOCICH_BETA_CONTROL_URL=https://docich-tsuitate-bot.fixture.workers.dev\n"
        "DOCICH_WEBUI_TOKEN=operator-secret-never-export\n"
        "OTHER_PRIVATE_VALUE=never-read\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DOCICH_WEBUI_TOKEN", "operator-secret-never-export")
    for key in ("DOCICH_BETA_CONTROL_SECRET", "DOCICH_BETA_CONTROL_URL",
                "DOCICH_WEBUI_READONLY_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    adapter = TsuitateCornerAdapter(
        _global(tmp_path), Corner("tsuitate", "tsuitate", VIEW_NAME, manual_only=True)
    )
    captured = {}

    def run_rotation(request_id):
        import os
        captured["request_id"] = request_id
        captured["secret"] = os.environ.get("DOCICH_BETA_CONTROL_SECRET")
        captured["url"] = os.environ.get("DOCICH_BETA_CONTROL_URL")
        captured["webui"] = os.environ.get("DOCICH_WEBUI_TOKEN")
        captured["other"] = os.environ.get("OTHER_PRIVATE_VALUE")
        return "completed"

    adapter.manager.run_rotation = run_rotation
    assert adapter.run({"request_id": REQ}) == "completed"
    assert captured == {
        "request_id": REQ,
        "secret": "fixture-control-secret-12345678901234567890",
        "url": "https://docich-tsuitate-bot.fixture.workers.dev",
        "webui": "operator-secret-never-export",
        "other": None,
    }
    import os
    assert os.environ.get("DOCICH_BETA_CONTROL_SECRET") is None
    assert os.environ.get("DOCICH_BETA_CONTROL_URL") is None


def _failed_rollback_setup(tmp_path):
    """Craft the prod latch shape on disk: a start that failed *and* whose
    rollback failed (``rollback_failed``), since recovered by a later
    reviewed recovery back to the previous game."""
    from docich.game_switch import runtime_names

    g = _global(tmp_path)
    manager = TsuitateCornerManager(g, coordinator=object())
    request_id = str(uuid.uuid4())
    previous_identity = {
        "game": "sorengame",
        "runtime_id": "g1-abcdef",
        "generation": 1,
        "lease_id": str(uuid.uuid4()),
    }
    manager._save({
        "schema_version": 1,
        "game": VIEW_NAME,
        "status": "failed",
        "rotation_request_id": request_id,
        "start_request_id": request_id,
        "switch_request_id": request_id,
        "previous_game": "sorengame",
        "previous_runtime_identity": previous_identity,
        "requested_at": 1000.0,
        "starting_at": 1000.0,
        "completed_at": 1001.0,
        "last_error_code": "rollback_failed",
    })
    names = runtime_names(1)
    canonical = manager.store.initialize()
    canonical.update(phase="ready", next_generation=2, active={
        **previous_identity,
        "adapter": "cli",
        "game_window": names.game_window,
        "agent_window": names.agent_window,
        "adapter_session": names.adapter_session,
        "started_at": "2026-10-07T05:19:02Z",
    })
    manager.store.canonical.save(canonical)
    accepted = manager.store.accept_request(request_id, "switch", VIEW_NAME)
    result = {
        "request_id": request_id,
        "operation": "switch",
        "status": "failed",
        "from_game": None,
        "to_game": VIEW_NAME,
        "generation": accepted.generation,
        "error_code": "rollback_failed",
    }
    # The failed receipt never changed the owner: the previous game is still
    # the stable active runtime after the reviewed recovery.
    canonical, _ = manager.store.canonical.load()
    canonical.update(phase="ready", operation=None, request_id=None,
                     deadline_at=None, candidate=None, previous=None,
                     retiring=[], next_generation=accepted.generation + 1,
                     active={
                         **previous_identity,
                         "adapter": "cli",
                         "game_window": names.game_window,
                         "agent_window": names.agent_window,
                         "adapter_session": names.adapter_session,
                         "started_at": "2026-10-07T05:19:02Z",
                     },
                     last_result=result)
    manager.store.canonical.save(canonical)
    manager.store.finish_request(request_id, "failed", result)
    return manager, request_id, previous_identity


def test_rollback_failed_start_terminalizes_the_exact_previous_game(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)

    assert manager.reconcile_failed_start(request_id) is True

    state = json.loads(manager.path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "switch-terminal-before-corner-active"
    assert state["completed_at"] == 1001.0
    assert state["rotation_request_id"] == request_id
    # The terminal failed receipt is the evidence and is never rewritten.
    assert manager.store.receipts.load(request_id)["status"] == "failed"


def test_rollback_failed_start_stays_latched_when_another_game_owns_the_canonical(tmp_path):
    from docich.game_switch import runtime_names

    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    canonical, _ = manager.store.canonical.load()
    names = runtime_names(2)
    canonical["active"] = {
        "game": "nethack", "runtime_id": "g2-abcdef", "generation": 2,
        "lease_id": str(uuid.uuid4()), "adapter": "cli",
        "game_window": names.game_window, "agent_window": names.agent_window,
        "adapter_session": names.adapter_session,
        "started_at": "2026-10-07T05:20:00Z",
    }
    canonical["next_generation"] = 3
    manager.store.canonical.save(canonical)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_rollback_failed_start_stays_latched_when_the_previous_game_generation_regressed(tmp_path):
    manager, request_id, previous = _failed_rollback_setup(tmp_path)
    state = json.loads(manager.path.read_text())
    state["previous_runtime_identity"] = {**previous, "generation": 5}
    manager._save(state)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_rollback_failed_start_stays_latched_when_the_receipt_error_code_disagrees(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    receipt = manager.store.receipts.load(request_id)
    receipt["result"]["error_code"] = "start_failed"
    manager.store.receipts.save(receipt)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_rollback_failed_start_stays_latched_while_the_plane_needs_recovery(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    canonical, _ = manager.store.canonical.load()
    canonical.update(phase="failed", operation="switch", request_id=str(uuid.uuid4()),
                     deadline_at=None)
    manager.store.canonical.save(canonical)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_settle_released_failure_retires_the_recorded_failed_owner(tmp_path):
    # #1992: the rotation's released-skip path calls the settle with the
    # state's own recorded request once its ledger proof passes.
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)

    assert manager.settle_released_failure(request_id) is True

    state = json.loads(manager.path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "released-failure-before-retry"
    assert state["rotation_request_id"] == request_id
    assert "settle_refused_reason" not in state
    # The terminal receipt stays the evidence and is never rewritten.
    assert manager.store.receipts.load(request_id)["status"] == "failed"


def test_settle_released_failure_retires_when_the_receipt_was_pruned(tmp_path):
    # The regression this fix exists for: the 2026-10-16 receipt is old enough
    # for the bounded receipt store to prune, and delegating to
    # reconcile_failed_start (which demands it) latched the owner forever.
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    (manager.store.receipts.directory / f"{request_id}.json").unlink()
    assert manager.store.receipts.load(request_id) is None

    assert manager.settle_released_failure(request_id) is True

    assert json.loads(manager.path.read_text())["status"] == "interrupted"


def test_settle_released_failure_refuses_a_newer_requests_release(tmp_path):
    # #2352 discipline: a release record for a newer request of this corner
    # (the one run_rotation refused before any state write) is never
    # permission to retire the older recorded owner.
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    before = json.loads(manager.path.read_text())

    assert manager.settle_released_failure(str(uuid.uuid4())) is False
    state = json.loads(manager.path.read_text())
    assert state["status"] == before["status"] == "failed"
    assert state["settle_refused_reason"] == "other-owner"


def test_settle_released_failure_refuses_an_open_receipt(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    receipt = manager.store.receipts.load(request_id)
    receipt["status"] = "queued"
    receipt["result"] = None  # a non-terminal receipt carries no result
    manager.store.receipts.save(receipt)

    assert manager.settle_released_failure(request_id) is False
    state = json.loads(manager.path.read_text())
    assert state["status"] == "failed"
    assert state["settle_refused_reason"] == "receipt-open"


def test_settle_released_failure_refuses_while_the_view_owns_the_canonical(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    canonical, _ = manager.store.canonical.load()
    canonical["active"] = {**canonical["active"], "game": VIEW_NAME}
    manager.store.canonical.save(canonical)

    assert manager.settle_released_failure(request_id) is False
    state = json.loads(manager.path.read_text())
    assert state["status"] == "failed"
    assert state["settle_refused_reason"] == "canonical-owns-view"


def test_settle_released_failure_refuses_an_unstable_canonical(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    canonical, _ = manager.store.canonical.load()
    canonical.update(phase="failed", operation="switch", request_id=str(uuid.uuid4()),
                     deadline_at=None)
    manager.store.canonical.save(canonical)

    assert manager.settle_released_failure(request_id) is False
    state = json.loads(manager.path.read_text())
    assert state["status"] == "failed"
    assert state["settle_refused_reason"] in {"canonical-unstable", "canonical-busy"}


@pytest.mark.parametrize("active_key", ["started_at", "view_runtime_identity"])
def test_settle_released_failure_ignores_a_state_that_became_active(tmp_path, active_key):
    # Each activation guard is pinned on its own: the request still matches,
    # so only the guard under test can produce the refusal.
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    state = json.loads(manager.path.read_text())
    if active_key == "started_at":
        state["started_at"] = 1000.5
    else:
        state["view_runtime_identity"] = {"game": VIEW_NAME, "runtime_id": "g9-x",
                                          "generation": 9, "lease_id": str(uuid.uuid4())}
    manager._save(state)

    assert manager.settle_released_failure(request_id) is False
    state = json.loads(manager.path.read_text())
    assert state["status"] == "failed"
    assert state["settle_refused_reason"] == "became-active"


def test_settle_released_failure_ignores_a_terminal_state(tmp_path):
    # The recorded request still matches, so the status guard is what refuses.
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    state = json.loads(manager.path.read_text())
    state["status"] = "completed"
    manager._save(state)

    assert manager.settle_released_failure(request_id) is False
    state = json.loads(manager.path.read_text())
    assert state["status"] == "completed"
    assert state["settle_refused_reason"] == "not-failed"


def test_adapter_settle_released_failure_delegates_to_the_manager(tmp_path):
    manager, request_id, _previous = _failed_rollback_setup(tmp_path)
    adapter = TsuitateCornerAdapter(
        _global(tmp_path), Corner("tsuitate", "tsuitate", VIEW_NAME, manual_only=True)
    )
    assert adapter.state_path == manager.path

    assert adapter.settle_released_failure(request_id) is True

    assert json.loads(manager.path.read_text())["status"] == "interrupted"


def _runtime(identity, names):
    return {
        **identity,
        "adapter": "cli",
        "game_window": names.game_window,
        "agent_window": names.agent_window,
        "adapter_session": names.adapter_session,
        "started_at": "2026-10-07T05:19:02Z",
    }


def _rolled_back_setup(tmp_path, code=None):
    """Craft the production #2187 shape.

    The start switch exceeded its request-wide deadline, so game-switch ran the
    switch's own rollback and finished the receipt as ``rolled_back`` with
    ``error_code="timeout"`` (``game_switch._failure_code`` maps the deadline
    exception to ``ERROR_TIMEOUT``). The corner never became active and only
    the previous game owns the canonical.
    """
    from docich.game_switch import ERROR_TIMEOUT, runtime_names

    if code is None:
        code = ERROR_TIMEOUT
    g = _global(tmp_path)
    manager = TsuitateCornerManager(g, coordinator=object())
    previous_identity = {
        "game": "sorengame",
        "runtime_id": "g1-abcdef",
        "generation": 1,
        "lease_id": str(uuid.uuid4()),
    }
    manager._save({
        "schema_version": 1,
        "game": VIEW_NAME,
        "status": "failed",
        "rotation_request_id": REQ,
        "start_request_id": REQ,
        "switch_request_id": REQ,
        "previous_game": "sorengame",
        "previous_runtime_identity": previous_identity,
        "requested_at": 1000.0,
        "starting_at": 1000.0,
        "completed_at": 1001.0,
        "last_error_code": code,
    })
    names = runtime_names(1)
    canonical = manager.store.initialize()
    canonical.update(phase="ready", next_generation=2,
                     active=_runtime(previous_identity, names))
    manager.store.canonical.save(canonical)
    accepted = manager.store.accept_request(REQ, "switch", VIEW_NAME)
    result = {
        "request_id": REQ,
        "operation": "switch",
        "status": "rolled_back",
        "from_game": "sorengame",
        "to_game": VIEW_NAME,
        "generation": accepted.generation,
        "restored_generation": 1,
        "error_code": code,
        "detail": "request-wide deadline exceeded; rollback restored the previous game",
        "cleanup_pending": False,
    }
    canonical, _ = manager.store.canonical.load()
    canonical.update(phase="ready", operation=None, request_id=None, deadline_at=None,
                     candidate=None, previous=None, retiring=[],
                     next_generation=accepted.generation + 1,
                     active=_runtime(previous_identity, names),
                     last_result=result)
    manager.store.canonical.save(canonical)
    manager.store.finish_request(REQ, "rolled_back", result)
    return manager, REQ, previous_identity


def test_rolled_back_start_timeout_terminalizes_the_previous_game(tmp_path):
    """#2187: a deadline timeout that rolled back must clear the slot.

    Accepting only the four switch-step codes left this exact shape latched
    even though the receipt proved the previous game was restored.
    """
    manager, request_id, _previous = _rolled_back_setup(tmp_path)

    assert manager.reconcile_failed_start(request_id) is True

    state = json.loads(manager.path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "switch-terminal-before-corner-active"
    assert state["completed_at"] == 1001.0
    assert state["rotation_request_id"] == request_id
    # The terminal rolled-back receipt is the evidence and is never rewritten.
    assert manager.store.receipts.load(request_id)["status"] == "rolled_back"


def test_rolled_back_start_stays_latched_for_an_unreviewed_error_code(tmp_path):
    """Widening must stay bounded: only reviewed switch-start codes qualify."""
    manager, request_id, _previous = _rolled_back_setup(tmp_path, code="an_unreviewed_error_code")

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_rolled_back_start_timeout_stays_latched_when_another_game_owns_the_canonical(tmp_path):
    from docich.game_switch import runtime_names

    manager, request_id, _previous = _rolled_back_setup(tmp_path)
    canonical, _ = manager.store.canonical.load()
    names = runtime_names(2)
    canonical["active"] = {
        "game": "nethack", "runtime_id": "g2-abcdef", "generation": 2,
        "lease_id": str(uuid.uuid4()), "adapter": "cli",
        "game_window": names.game_window, "agent_window": names.agent_window,
        "adapter_session": names.adapter_session,
        "started_at": "2026-10-07T05:20:00Z",
    }
    canonical["next_generation"] = 3
    manager.store.canonical.save(canonical)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_rolled_back_start_timeout_stays_latched_while_cleanup_is_pending(tmp_path):
    manager, request_id, _previous = _rolled_back_setup(tmp_path)
    receipt = manager.store.receipts.load(request_id)
    receipt["result"]["cleanup_pending"] = True
    manager.store.receipts.save(receipt)

    assert manager.reconcile_failed_start(request_id) is False
    assert json.loads(manager.path.read_text())["status"] == "failed"


def test_rotation_adapter_rejects_control_secret_reusing_webui_token(tmp_path, monkeypatch):
    home = tmp_path / "home"
    env_file = home / ".config" / "docich" / "webui.env"
    env_file.parent.mkdir(parents=True)
    same = "shared-secret-that-must-not-be-reused-123456"
    env_file.write_text(
        f"DOCICH_BETA_CONTROL_SECRET={same}\n"
        "DOCICH_BETA_CONTROL_URL=https://docich-tsuitate-bot.fixture.workers.dev\n"
        f"DOCICH_WEBUI_TOKEN={same}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))
    for key in ("DOCICH_BETA_CONTROL_SECRET", "DOCICH_BETA_CONTROL_URL",
                "DOCICH_WEBUI_TOKEN", "DOCICH_WEBUI_READONLY_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    adapter = TsuitateCornerAdapter(
        _global(tmp_path), Corner("tsuitate", "tsuitate", VIEW_NAME, manual_only=True)
    )
    with pytest.raises(CornerExecutionError, match="must not reuse"):
        adapter.eligible()


def test_tsuitate_restore_replay_is_a_noop_without_a_recorded_restore(tmp_path):
    g = _global(tmp_path)
    manager = TsuitateCornerManager(g, coordinator=object(), control=lambda *_: _status())

    assert manager.recover_failed_restore() == "noop"

    state, _ = _active_state()
    state["status"] = "completed"
    manager._save(state)

    assert manager.recover_failed_restore() == "noop"


def test_tsuitate_restore_replay_waits_for_an_in_flight_switch(tmp_path):
    # #2199: a recorded failed restore is replayed by the common scheduler, but
    # never on top of another switch that still owns the slot.
    g = _global(tmp_path)
    manager = TsuitateCornerManager(g, coordinator=object(), control=lambda *_: _status())
    state, _identity = _active_state()
    restore_request_id = str(uuid.uuid4())
    state.update(status="restoring", restore_request_id=restore_request_id,
                 switch_request_id=restore_request_id)
    manager._save(state)
    manager._canonical = lambda: {"phase": "starting"}

    assert manager.recover_failed_restore() == "queued"


def _review_fixture():
    """A synthetic public replay in the site's flat ``__data.json`` shape."""
    table = [{"game": 1, "senteName": None, "goteName": None}, None]

    def add(value):
        table.append(value)
        return len(table) - 1

    move_refs = []
    for index in range(50):
        move_refs.append(add({"usi": add("7g7f"), "byColor": add("sente"),
                              "ms": add(300), "foulsBefore": add(0)}))
    game = {
        "id": add("fixtureGame01"), "result": add("gote_win"), "reason": add("foul_limit"),
        "moves": add(move_refs), "foulAttempts": add([]), "senteFouls": add(10),
        "goteFouls": add(0), "senteRatingBefore": add(1005), "senteRatingAfter": add(1003),
        "goteRatingBefore": add(1471), "goteRatingAfter": add(1473),
        "startedAt": add(["Date", "2026-10-14T20:36:48.743Z"]),
        "endedAt": add(["Date", "2026-10-14T20:38:05.153Z"]),
    }
    table[1] = game
    table[0]["senteName"] = add("DoCiAI")
    table[0]["goteName"] = add("kakuren_bot")
    return {"type": "data", "nodes": [{"type": "data", "data": [{"user": 1}, None]},
                                      {"type": "data", "data": table}]}



# --- narration: the corner introduction and the 感想戦 ----------------------

_COUNTS = {"overlay": {"sent": 1, "failed": 0, "skipped": 0},
           "speech": {"sent": 1, "failed": 0, "skipped": 0},
           "chat": {"sent": 1, "failed": 0, "skipped": 0}}


def test_corner_introduction_is_announced_once_at_activation(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    calls = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        announce_intro=lambda g, *, request_id, brain_change=None, audio_enabled: (
            calls.append((request_id, audio_enabled)) or dict(_COUNTS)),
    )
    manager._save(state)

    manager._announce_intro_once(state)
    manager._announce_intro_once(state)

    assert calls == [(REQ, True)]
    saved = json.loads(manager.path.read_text())
    assert saved["intro_request_id"] == REQ
    assert saved["overlay_announcements"] == {"sent": 1, "failed": 0, "skipped": 0}
    assert saved["narration"] == {"enqueued": 1, "delivery_failed": 0, "skipped": 0}
    assert saved["chat_announcements"] == {"sent": 1, "failed": 0, "skipped": 0}


def test_brain_update_note_is_included_once_in_the_opening(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(previous_brain_version="tsuitate-brain-v36",
                 beta_brainVersion="tsuitate-brain-v37")
    calls = []
    def intro(_g, *, request_id, brain_change=None, audio_enabled):
        calls.append((request_id, brain_change, audio_enabled))
        total = 2 if brain_change is not None else 1
        return {
            "overlay": {"sent": total, "failed": 0, "skipped": 0},
            "speech": {"sent": total, "failed": 0, "skipped": 0},
            "chat": {"sent": 1, "failed": 0, "skipped": 0},
        }

    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        announce_intro=intro,
    )
    manager._save(state)

    manager._announce_intro_once(state)
    manager._announce_intro_once(state)

    assert len(calls) == 1
    request_id, brain_change, audio_enabled = calls[0]
    assert request_id == REQ and audio_enabled is True
    assert brain_change is not None
    assert "前回はbrain v36、今回はv37です" in brain_change
    assert "新しい捕獲証拠" in brain_change
    saved = json.loads(manager.path.read_text())
    assert saved["brain_change"] == {
        "previous": "tsuitate-brain-v36", "current": "tsuitate-brain-v37",
    }
    assert saved["overlay_announcements"] == {"sent": 2, "failed": 0, "skipped": 0}
    assert saved["narration"] == {"enqueued": 2, "delivery_failed": 0, "skipped": 0}
    assert saved["chat_announcements"] == {"sent": 1, "failed": 0, "skipped": 0}


def test_brain_update_note_is_absent_without_a_forward_version_change(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(previous_brain_version="tsuitate-brain-v37",
                 beta_brainVersion="tsuitate-brain-v37")
    calls = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(),
        announce_intro=lambda g, *, request_id, brain_change=None, audio_enabled: (
            calls.append(brain_change) or dict(_COUNTS)),
    )
    manager._save(state)

    manager._announce_intro_once(state)

    assert calls == [None]
    assert "brain_change" not in json.loads(manager.path.read_text())


def test_previous_brain_version_is_carried_across_corner_requests(tmp_path, monkeypatch):
    g = _global(tmp_path)
    old_state, _identity = _active_state()
    old_state.update(status="completed", beta_brainVersion="tsuitate-brain-v36")
    manager = TsuitateCornerManager(g, coordinator=object(), control=lambda *_: _status())
    manager._save(old_state)
    monkeypatch.setattr(manager, "_canonical", lambda: {"phase": "idle", "active": None,
                                                        "candidate": None, "previous": None,
                                                        "retiring": []})
    state = manager._new_state(REQ, previous_state=old_state)

    assert state["previous_brain_version"] == "tsuitate-brain-v36"




def test_beta_start_announces_the_opening_with_the_starting_brain_version(tmp_path):
    g = _global(tmp_path)
    calls = []

    def control(action, run_id=None):
        calls.append((action, run_id))
        if action == "status":
            return _status(brainVersion="tsuitate-brain-v37")
        if action == "start":
            return _status("queued", runId=REQ, brainVersion="tsuitate-brain-v37",
                           reservedGames=1, readyForNextRun=False)
        raise AssertionError(action)

    published = []
    state, _identity = _active_state()
    state.update(beta_started=False, previous_brain_version="tsuitate-brain-v36")
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=control,
        announce_intro=lambda g, *, request_id, brain_change=None, audio_enabled: (
            published.append(brain_change) or dict(_COUNTS)),
    )
    manager._save(state)

    assert manager._ensure_beta_started(state) is None

    assert ("start", REQ) in calls
    assert len(published) == 1
    assert published[0] is not None and "前回はbrain v36、今回はv37です" in published[0]
    assert state["beta_brainVersion"] == "tsuitate-brain-v37"


def test_corner_introduction_is_silent_when_audio_is_off(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(),
        announce_intro=lambda g, *, request_id, brain_change=None, audio_enabled: dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_intro_once(state)

    saved = json.loads(manager.path.read_text())
    assert "narration" not in saved
    assert saved["overlay_announcements"]["sent"] == 1


def test_review_is_announced_once_from_the_verified_public_replay(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(
        beta_result=_settled_result(outcome="loss", reason="foul_limit", moveNumber=50),
        beta_game_id="fixtureGame01", beta_color="sente", beta_active_since=1000.0,
    )
    summary = {"gameId": "fixtureGame01", "color": "sente", "outcome": "loss",
               "reason": "foul_limit", "moveCount": 50, "ownMoves": 25,
               "opponentMoves": 25, "fouls": 10, "opponentFouls": 0, "foulAttempts": 10,
               "ratingBefore": 1005, "ratingAfter": 1003, "opponentName": "kakuren_bot",
               "own": {"totalMs": 9169, "maxMs": 1561}, "opponent": {"totalMs": 65641, "maxMs": 3418},
               "promotions": 8, "drops": 13, "lastMove": {"usi": "5g5h", "by": "gote", "ms": 3059}}
    reads, generated, published = [], [], []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        wait_boundary=lambda g: "quiet",
        read_review=lambda game_id, terminal, *, color: (
            reads.append((game_id, color, terminal.get("durationMs"))) or summary),
        review_text=lambda g, summary, terminal, *, agents: (
            generated.append((summary is not None, terminal.get("durationMs")))
            or ("AIは反則を重ねてしまいましたが、持ち時間の使い方は落ち着いていました。次は反則を減らして勝ちを狙います。", "ai")),
        announce_review=lambda g, text, *, request_id, body, audio_enabled: (
            published.append((request_id, text, body, audio_enabled)) or dict(_COUNTS)),
    )
    manager.clock = lambda: 1076.41
    manager._save(state)

    manager._announce_review_once(state)
    manager._announce_review_once(state)

    assert reads == [("fixtureGame01", "sente", 76410)]
    assert generated == [(True, 76410)]
    assert len(published) == 1 and published[0][0] == REQ
    assert published[0][1].startswith("AIは反則を重ねて")
    assert published[0][2].startswith("同志AIの負け / 反則回数上限負け / 50手")
    saved = json.loads(manager.path.read_text())
    assert saved["review"] == {"source": "replay", "kind": "ai", "failure": "ok",
                               "boundary": "quiet", "model_failure": "none",
                               "show": None, "moves": 50}
    assert saved["review_request_id"] == REQ
    # The raw move list, the board and the model prompt never reach the state.
    raw = manager.path.read_text()
    for forbidden in ("5g5h", "usi", "sfen", "prompt", "kakuren_bot"):
        assert forbidden not in raw


def test_review_falls_back_to_the_settled_result_without_a_replay(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(outcome="win", reason="checkmate"),
                 beta_game_id="fixtureGame01", beta_color="gote", beta_active_since=1000.0)
    published = []

    def broken_reader(*_args, **_kwargs):
        raise RuntimeError("site down")

    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(),
        read_review=broken_reader,
        review_text=lambda g, summary, terminal, *, agents: (
            "感想戦です。今回の対局は9手、同志AIの勝ち、終局理由は詰みでした。"
            "公開棋譜を確認できなかったため、結果だけをお伝えします。", "fallback"),
        announce_review=lambda g, text, *, request_id, body, audio_enabled: (
            published.append(text) or dict(_COUNTS)),
    )
    manager._save(state)

    manager._announce_review_once(state)

    assert published and published[0].startswith("感想戦です。")
    saved = json.loads(manager.path.read_text())
    assert saved["review"]["source"] == "result-only"
    assert saved["review"]["kind"] == "fallback"


def test_review_waits_for_a_settled_owned_result(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    published = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(),
        read_review=lambda *a, **k: {},
        announce_review=lambda *a, **k: published.append(1) or dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_review_once(state)

    assert published == []
    saved = json.loads(manager.path.read_text())
    assert "review_request_id" not in saved and "review" not in saved


def test_narration_options_are_validated(tmp_path):
    g = _global(tmp_path)
    for kwargs, message in [
        ({"audio_enabled": "yes"}, "audio_enabled"),
        ({"review_agents": 7}, "review_agents"),
        ({"announce_intro": "nope"}, "announce_intro"),
        ({"announce_review": 1}, "announce_review"),
        ({"read_review": object()}, "read_review"),
        ({"review_text": []}, "review_text"),
    ]:
        with pytest.raises(TsuitateCornerError, match=message):
            TsuitateCornerManager(g, coordinator=object(), control=lambda *_: _status(), **kwargs)


def test_announcement_counters_accumulate_over_the_run(tmp_path):
    """A delivered run shows two overlay events and two utterances."""
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0)
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        announce_intro=lambda g, *, request_id, brain_change=None, audio_enabled: dict(_COUNTS),
        read_review=lambda *a, **k: None,
        review_text=lambda g, summary, terminal, *, agents: (
            "感想戦です。今回の対局は9手、同志AIの勝ち、終局理由は詰みでした。"
            "持ち時間の使い方も落ち着いていました。次もお付き合いください。", "fallback"),
        announce_review=lambda g, text, *, request_id, body, audio_enabled: dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_intro_once(state)
    manager._announce_review_once(state)

    saved = json.loads(manager.path.read_text())
    assert saved["overlay_announcements"] == {"sent": 2, "failed": 0, "skipped": 0}
    assert saved["narration"] == {"enqueued": 2, "delivery_failed": 0, "skipped": 0}


def test_announcement_counters_survive_a_failed_sink(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        announce_intro=lambda *a, **k: {"overlay": {"sent": 0, "failed": 1, "skipped": 0},
                                        "speech": {"sent": 0, "failed": 1, "skipped": 0}},
    )
    manager._save(state)

    manager._announce_intro_once(state)

    saved = json.loads(manager.path.read_text())
    assert saved["overlay_announcements"] == {"sent": 0, "failed": 1, "skipped": 0}
    assert saved["narration"] == {"enqueued": 0, "delivery_failed": 1, "skipped": 0}
    assert saved["chat_announcements"] == {"sent": 0, "failed": 1, "skipped": 0}


def test_review_reads_the_public_replay_end_to_end(tmp_path, monkeypatch):
    """Regression: the corner must hand the game id to the identity check.

    The settled-result projection has no `gameId`, so passing it alone made every
    real 感想戦 fall back to the result-only text.  This test runs the real
    reader (only the HTTP fetch is stubbed) so the whole path is exercised.
    """
    from docich import tsuitate_review as review_module

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(
        beta_result={"outcome": "loss", "reason": "foul_limit",
                     "endedAt": "2026-10-14T20:38:05.153Z", "moveNumber": 50,
                     "resultConfidence": "verified"},
        beta_game_id="fixtureGame01", beta_color="sente", beta_active_since=1000.0,
    )
    payload = review_module.parse_review(_review_fixture(), "fixtureGame01")
    monkeypatch.setattr(review_module, "read_replay", lambda game_id, **kwargs: payload)
    published = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(),
        review_text=lambda g, summary, terminal, *, agents: (
            "感想戦です。今回は50手、反則10回で反則回数上限負けでした。"
            "持ち時間の使い方を見直して次につなげます。", "fallback"),
        announce_review=lambda g, text, *, request_id, body, audio_enabled: (
            published.append((text, body)) or dict(_COUNTS)),
    )
    manager._save(state)

    manager._announce_review_once(state)

    saved = json.loads(manager.path.read_text())
    assert saved["review"] == {"source": "replay", "kind": "fallback",
                               "failure": "ok", "boundary": "skipped",
                               "model_failure": "none", "show": None, "moves": 50}
    assert published and published[0][1].startswith("同志AIの負け / 反則回数上限負け / 50手")


def test_review_records_why_the_public_replay_was_unusable(tmp_path, monkeypatch):
    from docich import tsuitate_review as review_module

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result={"outcome": "loss", "reason": "foul_limit",
                              "endedAt": "2026-10-14T20:38:05.153Z", "moveNumber": 50},
                 beta_game_id="fixtureGame01", beta_color="sente", beta_active_since=1000.0)
    monkeypatch.setattr(review_module, "read_replay",
                        lambda game_id, **kwargs: (_ for _ in ()).throw(
                            review_module.ReviewError("site down")))
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(),
        review_text=lambda g, summary, terminal, *, agents: ("定型の感想戦です。" * 5, "fallback"),
        announce_review=lambda *a, **k: dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_review_once(state)

    saved = json.loads(manager.path.read_text())
    assert saved["review"]["source"] == "result-only"
    assert saved["review"]["failure"] == "read-failed"

    # Without a game id there is nothing to read at all.
    state.pop("review_request_id", None)
    state["beta_game_id"] = None
    manager._save(state)
    manager._announce_review_once(state)
    assert json.loads(manager.path.read_text())["review"]["failure"] == "invalid-game-id"


def _boundary_manager(tmp_path, *, audio_enabled, wait_boundary):
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0)
    published = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=audio_enabled,
        wait_boundary=wait_boundary,
        read_review=lambda *a, **k: None,
        review_text=lambda g, summary, terminal, *, agents: (
            "感想戦です。今回の対局は9手、同志AIの勝ち、終局理由は詰みでした。"
            "持ち時間の使い方も落ち着いていました。次もお付き合いください。", "fallback"),
        announce_review=lambda g, text, *, request_id, body, audio_enabled: (
            published.append(request_id) or dict(_COUNTS)),
    )
    manager._save(state)
    return manager, published


def test_review_waits_for_the_audio_boundary_before_speaking(tmp_path):
    calls = []

    def wait(g):
        calls.append(1)
        return "quiet"

    manager, published = _boundary_manager(tmp_path, audio_enabled=True, wait_boundary=wait)
    manager._announce_review_once(manager._read_state())

    assert calls == [1]
    assert published
    assert json.loads(manager.path.read_text())["review"]["boundary"] == "quiet"


def test_review_skips_the_boundary_wait_when_speech_is_off(tmp_path):
    calls = []

    def wait(g):
        calls.append(1)
        return "quiet"

    manager, published = _boundary_manager(tmp_path, audio_enabled=False, wait_boundary=wait)
    manager._announce_review_once(manager._read_state())

    assert calls == []
    assert published
    assert json.loads(manager.path.read_text())["review"]["boundary"] == "skipped"


def test_review_speaks_even_when_the_boundary_wait_fails(tmp_path):
    def broken(g):
        raise RuntimeError("queue unreadable")

    manager, published = _boundary_manager(tmp_path, audio_enabled=True, wait_boundary=broken)
    manager._announce_review_once(manager._read_state())

    assert published  # fail-open: the 感想戦 is never lost to a queue problem
    assert json.loads(manager.path.read_text())["review"]["boundary"] == "unavailable"

    def unexpected(g):
        return "later"

    manager, published = _boundary_manager(tmp_path, audio_enabled=True, wait_boundary=unexpected)
    manager._announce_review_once(manager._read_state())
    assert json.loads(manager.path.read_text())["review"]["boundary"] == "unavailable"


def test_boundary_outcome_vocabulary_matches_the_narration_module():
    from docich import tsuitate_narration as narration

    assert TsuitateCornerManager.BOUNDARY_OUTCOMES == narration.BOUNDARY_OUTCOMES


def test_review_records_why_the_model_prose_was_not_used(tmp_path):
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0)
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=False,
        read_review=lambda *a, **k: None,
        review_text=lambda g, summary, terminal, *, agents: (
            "定型の感想戦です。今回の対局は9手、同志AIの勝ち、終局理由は詰みでした。"
            "次もお付き合いください。", "fallback", "gate"),
        announce_review=lambda *a, **k: dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_review_once(manager._read_state())

    saved = json.loads(manager.path.read_text())
    assert saved["review"]["model_failure"] == "gate"
    assert saved["review"]["kind"] == "fallback"


def test_model_failure_vocabulary_matches_the_narration_module():
    from docich import tsuitate_narration as narration

    assert TsuitateCornerManager.MODEL_FAILURES == narration.MODEL_FAILURES


# --- 感想戦の棋譜ショー -----------------------------------------------------

def _show_kifu(move_count=5):
    from docich import shogi_board as sb

    sequence = [{"usi": "7g7f", "by": "sente", "ms": 120},
                {"usi": "3c3d", "by": "gote", "ms": 300},
                {"usi": "8h2b+", "by": "sente", "ms": 900},
                {"usi": "3a2b", "by": "gote", "ms": 1500},
                {"usi": "B*5b", "by": "sente", "ms": 4200}][:move_count]
    return {"kifu": {"moves": sb.annotate(sequence)}, "color": "sente"}


def test_review_show_steps_the_kifu_and_speaks_each_stretch(tmp_path):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0,
                 view_runtime_identity={"game": VIEW_NAME, "runtime_id": "g4-a1b2c3d4",
                                        "generation": 4, "lease_id": "lease"})
    spoken = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        sleep=lambda *_: None,
        read_kifu=lambda game_id, terminal, *, color: _show_kifu(),
        chunk_text=lambda g, moves, start, end: (f"{start}手目から{end}手目の解説です。", "fallback"),
        speak_chunk=lambda g, text, request_id: spoken.append(text),
        wait_boundary=lambda g: "quiet",
        announce_review=lambda *a, **k: dict(_COUNTS),
    )
    manager.clock = lambda: 1000.0
    manager._save(state)

    manager._announce_review_once(manager._read_state())

    payload = show.read_show(g.state_dir, runtime_id="g4-a1b2c3d4", generation=4)
    assert payload is not None
    assert payload["done"] is True
    assert payload["index"] == payload["move_count"] == 5
    assert payload["commentary"] == {"1": "1手目から5手目の解説です。"}
    assert spoken == ["1手目から5手目の解説です。", payload["ending"]["text"]]

    saved = json.loads(manager.path.read_text())
    assert saved["review"]["show"] == {"moves": 5, "board": True, "commentary_ai": 0,
                                       "commentary_fallback": 1, "seconds": 0}


def test_review_show_is_bounded_and_never_fails_the_corner(tmp_path):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0)
    clock = {"now": 1000.0}

    def sleep(seconds):
        clock["now"] += seconds

    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=False,
        sleep=sleep, clock=lambda: clock["now"],
        read_kifu=lambda game_id, terminal, *, color: _show_kifu(),
        chunk_text=lambda g, moves, start, end: ("区間の解説です。", "fallback"),
        wait_boundary=lambda g: "quiet",
        announce_review=lambda *a, **k: dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_review_once(manager._read_state())

    payload = show.read_show(g.state_dir)
    assert payload["done"] is True and payload["index"] == 5
    # The whole show is bounded by its own clock.
    assert clock["now"] - 1000.0 <= show.MAX_SHOW_SECONDS + show.STEP_SECONDS * 10

    # A kifu reader that raises leaves the show absent but still speaks.
    state.pop("review_request_id", None)
    broken = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        sleep=lambda *_: None,
        read_kifu=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("site down")),
        wait_boundary=lambda g: "quiet",
        announce_review=lambda *a, **k: dict(_COUNTS),
    )
    broken._save(state)
    broken._announce_review_once(broken._read_state())
    assert json.loads(broken.path.read_text())["review"]["show"] is None


def test_review_show_publishes_and_speaks_analysis_without_a_model(tmp_path):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_game_id="fixtureGame01", beta_color="sente")
    spoken = []
    manager = TsuitateCornerManager(
        g, coordinator=object(), audio_enabled=True, clock=lambda: 1000.0,
        sleep=lambda *_: None, read_kifu=lambda *a, **k: _show_kifu(),
        speak_chunk=lambda g, text, request_id: spoken.append(text),
        wait_boundary=lambda g: "quiet",
    )
    manager._save(state)
    result = manager._run_review_show(state, _settled_result(), None, "req-analysis")
    payload = show.read_show(g.state_dir)
    assert result["commentary_fallback"] == 1 and result["commentary_ai"] == 0
    assert payload["done"] and payload["index"] == 5
    assert spoken == [payload["commentary"]["1"], payload["ending"]["text"]]
    assert "交換の代償" in spoken[0] and "比較候補" in spoken[0]
    assert "最善手は判定していません" in spoken[0]


def _long_kifu(move_count=12):
    """A legal alternating pawn-push kifu long enough for two stretches."""
    from docich import shogi_board as sb

    moves = [{"usi": "7g7f", "by": "sente", "ms": 300},
             {"usi": "3c3d", "by": "gote", "ms": 300},
             {"usi": "6g6f", "by": "sente", "ms": 300},
             {"usi": "4c4d", "by": "gote", "ms": 300},
             {"usi": "5g5f", "by": "sente", "ms": 300},
             {"usi": "2c2d", "by": "gote", "ms": 300},
             {"usi": "4g4f", "by": "sente", "ms": 300},
             {"usi": "9c9d", "by": "gote", "ms": 300},
             {"usi": "3g3f", "by": "sente", "ms": 300},
             {"usi": "1c1d", "by": "gote", "ms": 300},
             {"usi": "2g2f", "by": "sente", "ms": 300},
             {"usi": "8c8d", "by": "gote", "ms": 300}][:move_count]
    annotated = sb.annotate(moves)
    assert len(annotated) == len(moves)
    return annotated


def test_review_show_aggregates_stretch_text_into_one_flow(tmp_path):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0,
                 view_runtime_identity={"game": VIEW_NAME, "runtime_id": "g4-a1b2c3d4",
                                        "generation": 4, "lease_id": "lease"})
    spoken = []
    summary = {"color": "sente", "own": {"totalMs": 9169}, "opponent": {"totalMs": 65641},
               "fouls": 10, "opponentFouls": 0, "promotions": 8, "drops": 13,
               "ratingBefore": 1005, "ratingAfter": 1003, "opponentName": "kakuren_bot"}
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        sleep=lambda *_: None, clock=lambda: 1000.0,
        read_review=lambda game_id, terminal, *, color: summary,
        read_kifu=lambda game_id, terminal, *, color: {"kifu": {"moves": _long_kifu()},
                                                       "color": "sente"},
        chunk_text=lambda g, moves, start, end: (f"{start}手目から{end}手目の解説です。"
                                                 "公開後の盤面での比較で、当時の見え方や最善手は判定していません。",
                                                 "fallback"),
        speak_chunk=lambda g, text, request_id: spoken.append(text),
        wait_boundary=lambda g: "quiet",
        announce_review=lambda *a, **k: dict(_COUNTS),
    )
    manager._save(state)

    manager._announce_review_once(manager._read_state())

    payload = show.read_show(g.state_dir, runtime_id=identity["runtime_id"],
                             generation=identity["generation"])
    # Both stretches speak, but the repeated disclaimer and template sentence
    # are said once, so the show reads as the game's flow instead of a loop.
    assert payload["commentary"]["1"] == ("1手目から6手目の解説です。"
                                          "公開後の盤面での比較で、当時の見え方や最善手は判定していません。")
    assert payload["commentary"]["7"] == "7手目から12手目の解説です。"
    assert spoken == [payload["commentary"]["1"], payload["commentary"]["7"], payload["ending"]["text"]]
    # The verified public facts ride along as the review screen's status strip.
    assert payload["status"] == {"rating": "1005→1003", "clock": "同志AI計9秒 / 相手計66秒",
                                 "fouls": "同志AI10回 / 相手0回", "shapes": "成り8回 / 打ち13回"}


def test_review_show_stops_for_a_foul_and_holds_the_ending(tmp_path, monkeypatch):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_game_id="fixtureGame01", beta_color="sente")
    detail = _show_kifu()
    detail["review"] = {"foulAttemptList": [
        {"moveNumber": 4, "by": "sente", "usi": "B*5c"},
    ]}
    writes = []
    real_write = show.write_show

    def record_write(state_dir, payload, **kwargs):
        writes.append({
            "index": kwargs.get("index"),
            "active_foul": dict(kwargs["active_foul"]) if kwargs.get("active_foul") else None,
            "ending": dict(kwargs["ending"]) if kwargs.get("ending") else None,
            "done": kwargs.get("done"),
        })
        return real_write(state_dir, payload, **kwargs)

    monkeypatch.setattr(show, "write_show", record_write)
    spoken, boundaries = [], []
    manager = TsuitateCornerManager(
        g, coordinator=object(), audio_enabled=True, clock=lambda: 1000.0,
        sleep=lambda *_: None, read_kifu=lambda *a, **k: detail,
        chunk_text=lambda g, moves, start, end: ("区間の解説です。", "fallback"),
        speak_chunk=lambda g, text, request_id: spoken.append(text),
        wait_boundary=lambda g: boundaries.append("wait") or "quiet",
    )

    result = manager._run_review_show(state, _settled_result(), None, "req-foul")

    assert result is not None
    foul_write = next(item for item in writes if item["active_foul"])
    assert foul_write["index"] == 3  # the board before the 4th accepted move
    assert foul_write["active_foul"]["reason"] == "occupied_drop"
    assert "5三に相手の歩がいた" in foul_write["active_foul"]["commentary"]
    clear_index = writes.index(foul_write) + 1
    assert writes[clear_index]["active_foul"] is None

    foul_text = foul_write["active_foul"]["commentary"]
    assert foul_text in spoken
    assert spoken[-1] == show.read_show(g.state_dir)["ending"]["text"]
    assert spoken.index(foul_text) < len(spoken) - 1
    assert boundaries  # foul speech, stretch speech and ending speech all align to the queue
    final = writes[-1]
    assert final["done"] is True and final["ending"]["active"] is True
    assert final["ending"]["label"] == "詰み"


def test_review_show_uses_fixed_display_holds_when_speech_is_off(tmp_path):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_game_id="fixtureGame01", beta_color="sente")
    detail = _show_kifu()
    detail["review"] = {"foulAttemptList": [
        {"moveNumber": 4, "by": "sente", "usi": "B*5c"},
    ]}
    clock = {"now": 1000.0}

    def sleep(seconds):
        clock["now"] += seconds

    manager = TsuitateCornerManager(
        g, coordinator=object(), audio_enabled=False, sleep=sleep,
        clock=lambda: clock["now"], read_kifu=lambda *a, **k: detail,
        chunk_text=lambda g, moves, start, end: ("区間の解説です。", "fallback"),
    )

    manager._run_review_show(state, _settled_result(), None, "req-silent")

    assert clock["now"] - 1000.0 >= show.FOUL_HOLD_SECONDS + show.ENDING_HOLD_SECONDS
    assert clock["now"] - 1000.0 <= show.MAX_SHOW_SECONDS + show.STEP_SECONDS * 10


def test_review_show_passes_chunk_selection_model_to_speech(tmp_path, monkeypatch):
    from docich import tsuitate_narration as narration
    from docich.trading import soren_output

    class ModelTuple(tuple):
        def __new__(cls):
            obj = super().__new__(cls, ("区間の解説です。", "ai"))
            obj.generation_model = "amd-api:DeepSeek-V4-Flash"
            return obj

    def fake_chunk(_g, agents, moves, start, end, *, bot_color=None):
        return ModelTuple()

    spoken = []

    def enqueue(g, text, *, context, speaker, generation_model=""):
        spoken.append((text, generation_model))

    monkeypatch.setattr(narration, "chunk_commentary", fake_chunk)
    monkeypatch.setattr(soren_output, "enqueue_audio_text", enqueue)
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_game_id="fixtureGame01", beta_color="sente")
    manager = TsuitateCornerManager(
        g, coordinator=object(), audio_enabled=True, clock=lambda: 1000.0,
        sleep=lambda *_: None, read_kifu=lambda *a, **k: _show_kifu(),
        wait_boundary=lambda g: "quiet",
    )

    result = manager._run_review_show(state, _settled_result(), None, "req-model")

    assert result["commentary_ai"] == 1
    assert spoken[0] == ("区間の解説です。", "amd-api:DeepSeek-V4-Flash")
    assert spoken[-1][1] == ""


def test_review_announcement_receives_the_winning_generation_model(tmp_path, monkeypatch):
    from docich import tsuitate_narration as narration

    class ReviewTuple(tuple):
        def __new__(cls):
            obj = super().__new__(cls, ("AIによる感想戦です。次は反則を減らします。", "ai", "none"))
            obj.generation_model = "amd-api:DeepSeek-V4-Flash"
            return obj

    published = []
    monkeypatch.setattr(narration, "review_text", lambda *a, **k: ReviewTuple())

    def announce(g, text, *, request_id, body, audio_enabled, generation_model=""):
        published.append((text, generation_model))
        return dict(_COUNTS)

    monkeypatch.setattr(narration, "announce_review", announce)
    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_result=_settled_result(), beta_game_id="fixtureGame01",
                 beta_color="sente", beta_active_since=1000.0)
    manager = TsuitateCornerManager(
        g, coordinator=object(), control=lambda *_: _status(), audio_enabled=True,
        wait_boundary=lambda g: "quiet", run_show=lambda *a, **k: None,
    )
    manager._save(state)

    manager._announce_review_once(manager._read_state())

    assert published == [("AIによる感想戦です。次は反則を減らします。", "amd-api:DeepSeek-V4-Flash")]


def test_review_show_passes_bot_color_to_chunk_commentary(tmp_path, monkeypatch):
    from docich import tsuitate_narration as narration

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_game_id="fixtureGame01", beta_color="sente")
    seen = []

    def fake_chunk(_g, agents, moves, start, end, *, bot_color=None):
        seen.append(bot_color)
        return "区間の解説です。", "fallback"

    monkeypatch.setattr(narration, "chunk_commentary", fake_chunk)
    manager = TsuitateCornerManager(
        g, coordinator=object(), audio_enabled=False, clock=lambda: 1000.0,
        sleep=lambda *_: None, read_kifu=lambda *a, **k: _show_kifu(),
    )

    result = manager._run_review_show(state, _settled_result(), None, "req-color")

    assert result is not None
    assert seen == ["sente"]


def test_review_show_speaks_each_foul_reason_only_once(tmp_path):
    from docich import tsuitate_show as show

    g = _global(tmp_path)
    state, _identity = _active_state()
    state.update(beta_game_id="fixtureGame01", beta_color="sente")
    detail = _show_kifu()
    attempt = {"moveNumber": 4, "by": "sente", "usi": "B*5c"}
    detail["review"] = {"foulAttemptList": [dict(attempt), dict(attempt)]}
    spoken, sleeps, boundaries = [], [], []
    manager = TsuitateCornerManager(
        g, coordinator=object(), audio_enabled=True, clock=lambda: 1000.0,
        sleep=lambda seconds: sleeps.append(seconds),
        read_kifu=lambda *a, **k: detail,
        chunk_text=lambda g, moves, start, end: ("区間の解説です。", "fallback"),
        speak_chunk=lambda g, text, request_id: spoken.append(text),
        wait_boundary=lambda g: boundaries.append("wait") or "quiet",
    )

    result = manager._run_review_show(state, _settled_result(), None, "req-repeat-foul")

    assert result is not None
    payload = show.read_show(g.state_dir)
    assert len(payload["fouls"]) == 2
    foul_text = payload["fouls"][0]["commentary"]
    assert spoken.count(foul_text) == 1
    assert payload["fouls"][0]["note"].startswith("同志AI ")
    assert min(show.FOUL_HOLD_SECONDS, 1.8) in sleeps
    assert len([text for text in spoken if text == "区間の解説です。"]) == 1
