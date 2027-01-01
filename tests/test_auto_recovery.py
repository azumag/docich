"""無人復旧: いつ動き、何回で止まり、何には触れないか。"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich import auto_recovery as ar
from docich.game_switch import GameSwitchStore

ROOT = Path(__file__).resolve().parents[1]


class Coordinator:
    def __init__(self):
        self.calls = []

    def recover(self, *, timeout_s, expected_snapshot):
        self.calls.append(("recover", expected_snapshot["phase"]))
        return SimpleNamespace(status="succeeded", error_code=None)

    def start(self, game, *, timeout_s):
        self.calls.append(("start", game))
        return SimpleNamespace(status="failed", error_code="timeout")


class Harness:
    def __init__(self, tmp_path):
        self.state_dir = tmp_path / "run"
        self.soren = tmp_path / "soren"
        (self.soren / "tmp/state/game_lifecycle").mkdir(parents=True)
        self.store = GameSwitchStore(self.state_dir)
        with self.store.lock(exclusive=True):
            self.store.canonical.initialize()
        self.now = 1_000_000.0
        self.scripts = []
        self.script_code = 0
        self.released = []
        self.enabled = True
        self.coordinator = Coordinator()
        self.receipts = [{"operation": "switch", "status": "failed", "updated_at": "2"}]
        self.plane = {"phase": "idle", "active": None, "retiring": []}
        self.dead = False
        self.muted = False
        self.stopped_units = []
        self.switch_fifo_restarts = 0
        self.rotation_signals = []
        self.proc = tmp_path / "proc"
        self.proc.mkdir()
        self.env = self.soren / ".env"
        self.env.write_text("SOREN_GAME_BGM_VOLUME_PCT=30\n")
        self.worker = ar.AutoRecovery(
            self.state_dir, ROOT, self.soren, self.coordinator,
            rotation_enabled=lambda: self.enabled, clock=lambda: self.now,
            run_script=self._script,
            release_pause=lambda: self.released.append(1) or "completed:released",
            runtime_dead=lambda active: self.dead, bgm_muted=lambda: self.muted,
            owner_state_file=self._owner_state_file,
            rotation_unit_stopper=self._stop_unit,
            switch_fifo_restarter=self._restart_switch_fifo,
            proc_root=self.proc)
        self.worker.detect = lambda: (
            self.worker._classify(self.plane, self.receipts), self.plane)

    def _script(self, name):
        self.scripts.append(name)
        return self.script_code

    def _owner_state_file(self, corner):
        if corner == "meriken":
            return self.state_dir / "soren91_corner.json"
        return None

    def _stop_unit(self, unit):
        self.stopped_units.append(unit)
        return 0

    def _restart_switch_fifo(self):
        self.switch_fifo_restarts += 1
        return 0

    def tick(self, advance=0.0):
        self.now += advance
        return self.worker.tick()

    def deadline(self, offset_s):
        return dt.datetime.fromtimestamp(
            self.now + offset_s, tz=dt.timezone.utc).isoformat()

    def board(self, state, age):
        path = self.soren / "game_state.json"
        path.write_text(json.dumps({"state": state}))
        os.utime(path, (self.now - age, self.now - age))

    def rotation(self, **state):
        (self.state_dir / "corner_rotation.json").write_text(json.dumps(state))

    def switch_waiting_plane(self, phase, deadline_at,
                             request_id="12345678-1234-5678-1234-567812345678"):
        runtime = {
            "game": "nethack", "adapter": "test", "generation": 1,
            "runtime_id": "g1-abcdef", "lease_id": None,
            "game_window": "game-g1", "agent_window": "agent-g1",
            "adapter_session": "docich-game-g1",
            "started_at": "2026-01-01T00:00:00+00:00",
        }
        self.plane = {"phase": phase, "active": runtime, "retiring": [],
                      "request_id": request_id, "deadline_at": deadline_at}
        canonical, _ = self.store.canonical.load()
        canonical.update(phase=phase, operation="switch", request_id=request_id,
                         deadline_at=deadline_at, active=runtime, candidate=None,
                         previous=None, retiring=[], next_generation=2)
        self.store.canonical.save(canonical)

    def rotation_heartbeat(self, request_id="r1", corner="meriken", at=None, pid=4321):
        (self.state_dir / "corner_rotation_heartbeat.json").write_text(json.dumps({
            "schema": 1, "corner": corner, "request_id": request_id, "pid": pid,
            "at": self.now if at is None else at}))

    def unowned_meriken_rotation(self, request_id="r1"):
        self.rotation(status="running", pending={
            "corner": "meriken", "phase": "dispatched", "request_id": request_id})
        self.rotation_heartbeat(request_id=request_id)
        self.worker._rotation_unit_name = lambda pid: "docich-corner-rotation.service"


    def overdue_meriken_rotation(self, request_id="r1", *, ends_at=None, owner_status="active", game="soren91"):
        self.rotation(status="running", pending={
            "corner": "meriken", "phase": "dispatched", "request_id": request_id})
        self.rotation_heartbeat(request_id=request_id)
        if ends_at is None:
            ends_at = self.now - 1
        (self.state_dir / "soren91_corner.json").write_text(json.dumps({
            "rotation_request_id": request_id,
            "status": owner_status,
            "game": game,
            "rotation_runtime_id": "g1-abcdef",
            "ends_at": ends_at,
        }))
        runtime = {
            "game": game, "adapter": "test", "generation": 1,
            "runtime_id": "g1-abcdef", "lease_id": None,
            "game_window": "game-g1", "agent_window": "agent-g1",
            "adapter_session": "docich-game-g1",
            "started_at": "2026-01-01T00:00:00+00:00",
        }
        self.plane = {
            "phase": "ready",
            "active": runtime,
            "candidate": None,
            "previous": None,
            "retiring": [],
        }
        canonical, _ = self.store.canonical.load()
        canonical.update(phase="ready", active=runtime, next_generation=2)
        self.store.canonical.save(canonical)
        self.worker._rotation_unit_name = lambda pid: "docich-corner-rotation.service"


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


def test_detect_reads_the_real_store(tmp_path):
    h = Harness(tmp_path)
    del h.worker.detect
    fault, plane = h.worker.detect()
    # 一度も起動していない plane は失敗ではない。
    assert fault is None and plane["phase"] == "idle"


def test_incident_20261224_cleans_up_then_restarts_the_base_game(h):
    h.plane["retiring"] = [{"runtime_id": "g1819-260a5147"}]
    assert h.tick()["status"] == "waiting"
    assert h.coordinator.calls == []
    assert h.tick(120)["last_result"] == "succeeded:ok"
    h.plane["retiring"] = []
    assert h.tick(60)["status"] == "waiting"
    h.tick(120)
    assert h.coordinator.calls == [("recover", "idle"), ("start", "sorengame")]


def test_attempts_are_capped_even_when_failures_alternate(h):
    for _ in range(400):
        h.plane["phase"] = "failed" if h.plane["phase"] == "idle" else "idle"
        h.tick(0)
        h.tick(700)
    assert h.coordinator.calls.count(("start", "sorengame")) == ar.ATTEMPT_LIMIT
    assert h.coordinator.calls.count(("recover", "failed")) == ar.ATTEMPT_LIMIT
    assert h.tick()["status"] == "exhausted"


def test_budget_returns_only_after_a_healthy_stretch(h):
    h.tick()
    h.tick(120)
    active = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    failed, h.plane = h.plane, active
    assert h.tick(60)["status"] == "healthy"
    h.plane = failed
    assert h.tick(60)["attempts"] == 1
    h.plane = active
    h.tick(60)
    h.tick(ar.HEALTHY_RESET_S)
    h.plane = failed
    assert h.tick(60)["attempts"] == 0


def test_operator_stop_and_manual_pause_are_respected(h):
    h.receipts.append({"operation": "stop", "status": "succeeded", "updated_at": "3"})
    assert h.tick()["status"] == "healthy"
    h.receipts.pop()
    (h.soren / "tmp/state/soren_loop.paused").write_text("operator")
    assert h.tick(600)["status"] == "healthy"
    assert h.coordinator.calls == [] and h.released == []


def test_queued_request_is_not_overtaken(h):
    h.receipts.append({"operation": "switch", "status": "queued", "updated_at": "1"})
    assert h.tick()["status"] == "healthy"


def test_orphaned_lifecycle_pause_uses_the_proving_release(h):
    (h.soren / "tmp/state/soren_loop.paused").write_text("lifecycle:abc\n")
    h.tick()
    assert h.tick(180)["rule"] == "loop-pause"
    assert h.released == [1]


def test_unowned_dispatched_rotation_is_stopped_only_after_grace(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    assert h.tick()["status"] == "waiting"
    h.now += 899
    h.rotation_heartbeat()
    assert h.tick()["status"] == "waiting"
    h.now += 1
    h.rotation_heartbeat()
    result = h.tick()
    assert result["status"] == "attempted"
    assert result["rule"] == "rotation-unowned"
    assert result["last_result"] == "stop:0"
    assert h.stopped_units == ["docich-corner-rotation.service"]
    assert h.rotation_signals == []
    cancel = json.loads((h.state_dir / "corner_rotation_prestart_cancel.json").read_text())
    assert cancel["request_id"] == "r1"
    assert cancel["pid"] == 4321


@pytest.mark.parametrize("owner, stopped", [
    ({"rotation_request_id": "r1", "status": "completed"}, False),
    ({"rotation_request_id": "older", "status": "active"}, False),
    ({"rotation_request_id": "older", "status": "restoring"}, False),
    ({"rotation_request_id": "older", "status": "failed"}, False),
    ({"rotation_request_id": "older", "status": "completed"}, True),
    ({"rotation_request_id": "older", "status": "interrupted"}, True),
])
def test_unowned_rotation_stop_requires_terminal_or_absent_owner(h, owner, stopped):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    h.tick()
    h.now += 900
    h.rotation_heartbeat()
    result = h.tick()
    if stopped:
        assert result["last_result"] == "stop:0"
        assert h.stopped_units == ["docich-corner-rotation.service"]
    else:
        assert result["status"] == "healthy"
        assert h.stopped_units == []


def test_unowned_rotation_stop_fails_closed_on_unreadable_owner(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    (h.state_dir / "soren91_corner.json").write_text("{")
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_unowned_rotation_stop_refuses_a_different_reservation(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation(request_id="new")
    assert h.worker._stop_unowned_rotation("old") == "refused:proof-lost"
    assert h.stopped_units == []


def test_unowned_rotation_attempts_accumulate_across_process_retries(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    h.tick()
    h.now += 900
    h.rotation_heartbeat()
    assert h.tick()["attempts"] == 1

    h.rotation_heartbeat(pid=9876)
    assert h.tick()["status"] == "waiting"
    h.now += 900
    h.rotation_heartbeat(pid=9876)
    result = h.tick()
    assert result["status"] == "attempted"
    assert result["attempts"] == 2
    records = json.loads((h.state_dir / "auto_recovery.json").read_text())["records"]
    assert list(records) == ["rotation-unowned|r1"]


def test_rotation_poll_waits_for_a_new_process_start_grace(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    key = "rotation-unowned|r1"
    (h.state_dir / "auto_recovery.json").write_text(json.dumps({
        "current": "rotation-unowned|r1:4321", "since": h.now,
        "records": {key: {"attempts": ar.ATTEMPT_LIMIT,
                          "next_attempt_at": 0.0, "last_result": "stop:0"}},
        "polls": []}))
    assert h.tick()["status"] == "waiting"
    h.now += 899
    h.rotation_heartbeat()
    assert h.tick()["status"] == "waiting"
    h.now += 1
    h.rotation_heartbeat()
    assert h.tick()["status"] == "exhausted"


def test_unowned_rotation_retry_with_a_new_process_is_a_new_fault(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    assert h.tick()["status"] == "waiting"
    h.rotation_heartbeat(pid=9876)
    saved_before = json.loads((h.state_dir / "auto_recovery.json").read_text())
    h.tick()
    saved_after = json.loads((h.state_dir / "auto_recovery.json").read_text())
    assert saved_before["current"] == "rotation-unowned|r1:4321"
    assert saved_after["current"] == "rotation-unowned|r1:9876"
    assert saved_after["since"] == h.now


def test_unowned_rotation_requires_fresh_exact_heartbeat(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    h.rotation_heartbeat(at=h.now - 181)
    h.tick()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_old_reservation_still_gives_each_process_the_full_grace(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    state = json.loads((h.state_dir / "corner_rotation.json").read_text())
    state["pending"]["selected_at"] = h.now - 1000
    (h.state_dir / "corner_rotation.json").write_text(json.dumps(state))
    assert h.tick()["status"] == "waiting"
    assert h.stopped_units == []


@pytest.mark.parametrize("unit", [
    "docich-corner-rotation.service",
    "docich-retro-corner.service",
    "docich-paper-corner.service",
])
def test_rotation_unit_name_comes_from_the_pid_cgroup(h, unit):
    proc = h.proc / "4321"
    proc.mkdir()
    (proc / "cgroup").write_text(
        f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{unit}\n")
    assert h.worker._rotation_unit_name(4321) == unit


def test_rotation_unit_name_refuses_manual_or_unreadable_processes(h):
    proc = h.proc / "4321"
    proc.mkdir()
    (proc / "cgroup").write_text("0::/user.slice/user-1000.slice/session-1.scope\n")
    assert h.worker._rotation_unit_name(4321) is None
    assert h.worker._rotation_unit_name(9999) is None


def test_unowned_rotation_revalidates_before_stopping(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    h.tick()
    h.now += 900
    h.rotation_heartbeat()

    (h.state_dir / "soren91_corner.json").write_text(json.dumps({
        "rotation_request_id": "r1", "status": "starting"}))
    assert h.worker._stop_unowned_rotation("r1:4321") == "refused:proof-lost"
    assert h.stopped_units == []


def test_unowned_rotation_revalidates_inside_the_owner_start_lock(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    proofs = iter(["r1:4321", None])
    h.worker._unowned_rotation_prestart = lambda rotation: next(proofs)
    assert h.worker._stop_unowned_rotation("r1:4321") == "refused:proof-lost"
    assert h.rotation_signals == []
    assert h.stopped_units == []


def test_prestart_cancel_is_consumed_only_by_the_target_process(tmp_path):
    from docich.corner_ownership import (
        consume_prestart_cancel, prestart_cancel_path, write_prestart_cancel)

    state_path = tmp_path / "run" / "soren91_corner.json"
    state_path.parent.mkdir()
    write_prestart_cancel(state_path, "r1", os.getpid(), 100.0)
    assert consume_prestart_cancel(state_path, "r1") is True
    assert not prestart_cancel_path(state_path).exists()

    write_prestart_cancel(state_path, "r1", os.getpid() + 1, 100.0)
    assert consume_prestart_cancel(state_path, "r1") is False
    assert not prestart_cancel_path(state_path).exists()

    write_prestart_cancel(state_path, "other", os.getpid(), 100.0)
    assert consume_prestart_cancel(state_path, "r1") is False
    assert prestart_cancel_path(state_path).exists()


def test_owner_start_lock_excludes_overlapping_writers_and_releases(tmp_path):
    from docich.corner_ownership import owner_start_lock

    state_path = tmp_path / "run" / "soren91_corner.json"
    fast_sleep = lambda _: None
    with owner_start_lock(state_path, timeout_s=0.01, sleep=fast_sleep) as first:
        assert first is True
        with owner_start_lock(state_path, timeout_s=0.01, sleep=fast_sleep) as second:
            assert second is False
    with owner_start_lock(state_path, timeout_s=0.01, sleep=fast_sleep) as after_release:
        assert after_release is True


def test_owner_state_resolver_is_limited_to_write_ahead_adapters(tmp_path):
    spec = SimpleNamespace(adapter="meriken")
    path = tmp_path / "soren91_corner.json"
    resolve = ar.make_owner_state_file_resolver(
        {"meriken": spec}, lambda row: SimpleNamespace(state_path=path))
    assert resolve("meriken") == path

    other = SimpleNamespace(adapter="weather")
    resolve = ar.make_owner_state_file_resolver(
        {"weather": other}, lambda row: SimpleNamespace(state_path=path))
    assert resolve("weather") is None
    assert resolve("missing") is None

    resolve = ar.make_owner_state_file_resolver(
        {"meriken": spec}, lambda row: (_ for _ in ()).throw(RuntimeError("boom")))
    assert resolve("meriken") is None


def test_unowned_rotation_fails_closed_on_symlinked_owner_file(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.unowned_meriken_rotation()
    target = h.state_dir / "elsewhere.json"
    target.write_text("{}")
    (h.state_dir / "soren91_corner.json").symlink_to(target)
    assert h.tick()["status"] == "healthy"
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_systemctl_stop_uses_fixed_command_and_minimal_environment(h, monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ar.subprocess, "run", fake_run)
    monkeypatch.setenv("UNIT_TEST_ONLY", "unit-test-value")
    assert h.worker._systemctl_stop_rotation_unit("docich-corner-rotation.service") == 0
    args, kwargs = calls[0]
    assert args[0] == ["systemctl", "--user", "stop", "docich-corner-rotation.service"]
    assert kwargs["timeout"] == ar.SYSTEMCTL_STOP_TIMEOUT_S
    assert kwargs["env"]["PATH"] == "/usr/local/bin:/usr/bin:/bin"
    assert "UNIT_TEST_ONLY" not in kwargs["env"]


def test_overdue_active_rotation_is_stopped_only_after_grace(h):
    h.overdue_meriken_rotation()
    assert h.tick()["status"] == "waiting"
    h.now += ar.ROTATION_EXECUTE_OVERDUE_GRACE_S - 1
    h.rotation_heartbeat()
    assert h.tick()["status"] == "waiting"
    h.now += 1
    h.rotation_heartbeat()
    result = h.tick()
    assert result["status"] == "attempted"
    assert result["rule"] == "rotation-execute-overdue"
    assert result["last_result"] == "stop:0"
    assert h.stopped_units == ["docich-corner-rotation.service"]
    assert not (h.state_dir / "corner_rotation_prestart_cancel.json").exists()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    assert owner["status"] == "active"


def test_overdue_rotation_waits_for_the_owner_deadline(h):
    h.overdue_meriken_rotation(ends_at=h.now + 60)
    assert h.tick()["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_accepts_iso_owner_deadline(h):
    h.overdue_meriken_rotation(ends_at="1970-01-01T00:00:01+00:00")
    assert h.tick()["status"] == "waiting"
    h.now += ar.ROTATION_EXECUTE_OVERDUE_GRACE_S
    h.rotation_heartbeat()
    assert h.tick()["rule"] == "rotation-execute-overdue"


@pytest.mark.parametrize("plane_update", [
    {"phase": "draining"},
    {"candidate": {"runtime_id": "other"}},
    {"previous": {"runtime_id": "other"}},
    {"retiring": [{"runtime_id": "other"}]},
    {"active": {"game": "soren91", "runtime_id": "other"}},
])
def test_overdue_rotation_fails_closed_while_switch_or_runtime_is_unproven(h, plane_update):
    h.overdue_meriken_rotation()
    h.plane.update(plane_update)
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_does_not_stop_terminal_or_nonactive_owner(h):
    h.overdue_meriken_rotation(owner_status="restoring")
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_uses_explicit_hard_end_for_write_ahead_view_owner(h):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner.pop("rotation_runtime_id")
    owner.pop("ends_at")
    owner["hard_ends_at"] = h.now - 1
    owner["weather_runtime_identity"] = {
        "game": "soren91", "runtime_id": "g1-abcdef",
        "generation": 1, "lease_id": None,
    }
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    assert h.tick()["status"] == "waiting"
    h.now += ar.ROTATION_EXECUTE_OVERDUE_GRACE_S
    h.rotation_heartbeat()
    assert h.tick()["last_result"] == "stop:0"


@pytest.mark.parametrize("snapshot_key", [
    "previous_runtime_identity",
    "starting_runtime_identity",
    "restored_runtime_identity",
    "restore_source_runtime_identity",
])
def test_overdue_rotation_ignores_lifecycle_runtime_snapshots(h, snapshot_key):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner.pop("rotation_runtime_id")
    owner.pop("ends_at")
    owner["hard_ends_at"] = h.now - 1
    active_proof = {
        "game": "soren91", "runtime_id": "g1-abcdef",
        "generation": 1, "lease_id": None,
    }
    owner[snapshot_key] = dict(active_proof)
    owner["weather_runtime_identity"] = {
        "game": "soren91", "runtime_id": "g2-current",
        "generation": 2, "lease_id": None,
    }
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_requires_active_game_to_match_owner_game(h):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner.pop("rotation_runtime_id")
    owner.pop("ends_at")
    owner["hard_ends_at"] = h.now - 1
    owner["weather_runtime_identity"] = {
        "game": "robots", "runtime_id": "g1-abcdef",
        "generation": 1, "lease_id": None,
    }
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    h.plane["active"]["game"] = "robots"
    canonical, _ = h.store.canonical.load()
    canonical["active"]["game"] = "robots"
    h.store.canonical.save(canonical)
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_ignores_unregistered_identity_key(h):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner.pop("rotation_runtime_id")
    owner.pop("ends_at")
    owner["hard_ends_at"] = h.now - 1
    owner["custom_runtime_identity"] = {
        "game": "soren91", "runtime_id": "g1-abcdef",
        "generation": 1, "lease_id": None,
    }
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_ignores_soft_ends_without_retro_runtime_binding(h):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner.pop("rotation_runtime_id")
    owner["custom_runtime_identity"] = {
        "game": "soren91", "runtime_id": "g1-abcdef",
        "generation": 1, "lease_id": None,
    }
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_ignores_soft_ends_with_empty_retro_runtime_binding(h):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner["rotation_runtime_id"] = ""
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_requires_fresh_exact_heartbeat(h):
    h.overdue_meriken_rotation()
    h.rotation_heartbeat(at=h.now - 181)
    h.tick()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_overdue_rotation_revalidates_proof_before_stopping(h):
    h.overdue_meriken_rotation()
    owner = json.loads((h.state_dir / "soren91_corner.json").read_text())
    owner["status"] = "restoring"
    (h.state_dir / "soren91_corner.json").write_text(json.dumps(owner))
    assert h.worker._stop_overdue_rotation("r1:4321") == "refused:proof-lost"
    assert h.stopped_units == []


def test_overdue_rotation_attempts_accumulate_across_process_retries(h):
    h.overdue_meriken_rotation()
    h.tick()
    h.now += ar.ROTATION_EXECUTE_OVERDUE_GRACE_S
    h.rotation_heartbeat()
    assert h.tick()["attempts"] == 1

    h.rotation_heartbeat(pid=9876)
    assert h.tick()["status"] == "waiting"
    h.now += ar.ROTATION_EXECUTE_OVERDUE_GRACE_S
    h.rotation_heartbeat(pid=9876)
    result = h.tick()
    assert result["status"] == "attempted"
    assert result["attempts"] == 2
    records = json.loads((h.state_dir / "auto_recovery.json").read_text())["records"]
    assert list(records) == ["rotation-execute-overdue|r1"]


def test_overdue_rotation_never_uses_hanjuku_initial_ends_at(h):
    h.overdue_meriken_rotation(game="hanjuku-hero")
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_execution_state_resolver_is_not_limited_to_write_ahead_adapters(tmp_path):
    path = tmp_path / "weather_corner.json"
    resolve = ar.make_execution_state_file_resolver(
        {"weather": SimpleNamespace(adapter="weather")},
        lambda row: SimpleNamespace(state_path=path))
    assert resolve("weather") == path
    assert resolve("missing") is None


def test_overdue_rotation_fails_closed_on_symlinked_owner_file(h):
    h.overdue_meriken_rotation()
    target = h.state_dir / "elsewhere.json"
    target.write_text("{}")
    (h.state_dir / "soren91_corner.json").unlink()
    (h.state_dir / "soren91_corner.json").symlink_to(target)
    h.tick()
    h.rotation_heartbeat()
    assert h.tick(10000)["status"] == "healthy"
    assert h.stopped_units == []


def test_rotation_latch_runs_the_operator_script_after_ten_minutes(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.rotation(status="recovery_required", pending={"request_id": "r1"})
    h.tick()
    assert h.tick(599)["status"] == "waiting"
    assert h.tick(1)["last_result"] == "exit:0"
    assert h.scripts == ["recover_corner_rotation.sh"]


@pytest.mark.parametrize("phase", ["draining", "starting", "rolling_back", "recovery_required"])
def test_in_flight_or_corrupt_plane_is_never_touched(h, phase):
    h.plane["phase"] = phase
    h.rotation(status="recovery_required", pending={"request_id": "r1"})
    h.tick()
    assert h.tick(100000)["status"] == "healthy"
    assert h.coordinator.calls == [] and h.scripts == []


@pytest.mark.parametrize("phase", ["draining", "quiescing", "stopping"])
def test_expired_waiting_plane_uses_the_fifo_fallback_after_grace(h, phase):
    h.switch_waiting_plane(phase, h.deadline(-1))
    assert h.tick()["status"] == "waiting"
    assert h.tick(ar.SWITCH_EXPIRED_FALLBACK_GRACE_S - 1)["status"] == "waiting"
    result = h.tick(1)
    assert result["status"] == "attempted"
    assert result["rule"] == "switch-fifo-expired"
    assert result["last_result"] == "restart:0"
    assert h.switch_fifo_restarts == 1
    assert h.coordinator.calls == []
    assert h.scripts == []


def test_expired_waiting_plane_is_detected_and_restarted_while_writer_lock_is_busy(h):
    request_id = "12345678-1234-5678-1234-567812345678"
    h.switch_waiting_plane("quiescing", h.deadline(-1), request_id)
    with h.store.lock(exclusive=True):
        fault, plane = ar.AutoRecovery.detect(h.worker)
        assert fault is not None
        assert fault.rule == "switch-fifo-expired"
        assert fault.signature == request_id
        assert plane["phase"] == "quiescing"
        assert h.worker._restart_switch_fifo_if_still_expired(request_id) == "restart:0"
    assert h.switch_fifo_restarts == 1


def test_lockless_fallback_does_not_widen_detection_to_an_unexpired_switch(h):
    h.switch_waiting_plane("draining", h.deadline(3600))
    with h.store.lock(exclusive=True):
        with pytest.raises(ar.GameSwitchBusyError):
            ar.AutoRecovery.detect(h.worker)
    assert h.switch_fifo_restarts == 0


def test_switch_fifo_grace_survives_waiting_phase_transitions(h):
    deadline = h.deadline(-1)
    h.switch_waiting_plane("draining", deadline)
    assert h.tick()["status"] == "waiting"
    assert h.tick(500)["status"] == "waiting"
    h.switch_waiting_plane("quiescing", deadline)
    assert h.tick(399)["status"] == "waiting"
    assert h.tick(1)["last_result"] == "restart:0"
    assert h.switch_fifo_restarts == 1


def test_switch_fifo_restart_is_refused_once_the_expired_proof_is_gone(h):
    request_id = "12345678-1234-5678-1234-567812345678"
    h.switch_waiting_plane("draining", h.deadline(-1), request_id)
    canonical, _ = h.store.canonical.load()
    canonical.update(phase="ready", operation=None, request_id=None, deadline_at=None)
    h.store.canonical.save(canonical)
    assert h.worker._restart_switch_fifo_if_still_expired(request_id) == "refused:proof-lost"
    assert h.switch_fifo_restarts == 0


def test_switch_fifo_restart_uses_the_reviewed_user_unit_without_blocking(h, monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ar.subprocess, "run", run)
    assert h.worker._systemctl_restart_switch_fifo() == 0
    assert len(calls) == 2
    timer_cmd, timer_kwargs = calls[0]
    service_cmd, service_kwargs = calls[1]
    assert timer_cmd == ["systemctl", "--user", "enable", "--now",
                         "docich-game-switch-fifo.timer"]
    assert service_cmd == ["systemctl", "--user", "--no-block", "restart",
                           "docich-game-switch-fifo.service"]
    for kwargs in (timer_kwargs, service_kwargs):
        assert kwargs["timeout"] == ar.SYSTEMCTL_NO_BLOCK_TIMEOUT_S
        assert kwargs["stdin"] is ar.subprocess.DEVNULL
        assert kwargs["stdout"] is ar.subprocess.DEVNULL
        assert kwargs["stderr"] is ar.subprocess.DEVNULL


def test_switch_fifo_restart_still_restarts_the_service_when_timer_enable_fails(h, monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=1 if cmd[-1].endswith(".timer") else 0)

    monkeypatch.setattr(ar.subprocess, "run", run)
    assert h.worker._systemctl_restart_switch_fifo() == 1
    assert len(calls) == 2
    assert calls[1][-1] == "docich-game-switch-fifo.service"


def test_unexpired_waiting_plane_is_left_to_the_primary_fifo_watchdog(h):
    # The fake clock is intentionally advanced far beyond the fallback grace to
    # prove that an unexpired deadline never enters this recovery.  Keep the
    # deadline beyond that advance; 3600 seconds would itself expire and test
    # the opposite branch.
    h.switch_waiting_plane("draining", h.deadline(200000))
    h.tick()
    assert h.tick(100000)["status"] == "healthy"
    assert h.coordinator.calls == []


@pytest.mark.parametrize("deadline_at", ["not-a-time", "2020-01-01T00:00:00"])
def test_unproven_waiting_plane_deadline_is_never_touched(h, deadline_at):
    h.switch_waiting_plane("draining", deadline_at)
    h.tick()
    assert h.tick(100000)["status"] == "healthy"
    assert h.coordinator.calls == []


def test_healthy_ready_plane_is_never_recovered(h):
    # 死亡を証明できない ready に recover を掛けると、進行中の試合を落とし得る。
    h.plane = {"phase": "ready", "active": {"game": "sorengame"},
               "retiring": [{"runtime_id": "g1-aaaaaaaa"}]}
    h.tick()
    assert h.tick(100000)["status"] == "healthy"
    assert h.coordinator.calls == []


def test_yield_unpark_stops_at_a_not_applicable_corner(h):
    h.plane = {"phase": "ready", "retiring": [],
               "active": {"game": "hanjuku-hero", "runtime_id": "g2-bbbbbbbb"}}
    (h.soren / "tmp/state/game_lifecycle/ack.json").write_text(
        json.dumps({"status": "stopped", "request_id": "x"}))
    h.script_code = 81
    h.tick()
    assert h.tick(300)["last_result"] == "exit:81"
    assert h.tick(5000)["status"] == "exhausted"
    assert h.scripts == ["recover_soren_yield.sh"]


@pytest.mark.parametrize("phase", ["ready", "draining"])
@pytest.mark.parametrize("state,limit", [("MOVE", 1800), ("STOP", 600), ("GAMEOVER", 600)])
def test_frozen_soren_board_is_restarted(h, phase, state, limit):
    h.plane = {"phase": phase, "active": {"game": "sorengame"}, "retiring": []}
    h.board(state, limit - 1)
    assert h.tick()["status"] == "healthy"
    h.board(state, limit)
    h.tick()
    assert h.tick(60)["rule"] == "soren-round"
    assert h.scripts == ["recover_soren_round.sh"]


def test_old_board_is_ignored_while_another_corner_is_on_air(h):
    h.plane = {"phase": "ready", "active": {"game": "robots", "runtime_id": "g3-cccccccc"},
               "retiring": []}
    h.board("GAMEOVER", 100000)
    h.tick()
    assert h.tick(100000)["status"] == "healthy"
    assert h.scripts == []


@pytest.mark.parametrize("game,expected", [
    ("hanjuku-hero", ([], ["recover_hanjuku_runtime.sh"])),
    ("robots", ([("recover", "ready")], [])),
])
def test_provably_dead_runtime_is_recovered(h, game, expected):
    h.plane = {"phase": "ready", "active": {"game": game, "runtime_id": "g3-cccccccc"},
               "retiring": []}
    h.dead = True
    h.tick()
    assert h.tick(299)["status"] == "waiting"
    h.tick(1)
    assert (h.coordinator.calls, h.scripts) == expected


DEAD_ACTIVE = {
    "game": "robots", "adapter": "cli", "generation": 3,
    "runtime_id": "g3-cccccccc", "lease_id": "x",
    "game_window": "game-g3", "agent_window": "agent-g3",
    "adapter_session": "docich-game-g3", "started_at": "2026-12-24T00:00:00Z"}


def _proving_worker(h, adapter, alive):
    worker = ar.AutoRecovery(h.state_dir, ROOT, h.soren, h.coordinator,
                             rotation_enabled=lambda: True)
    h.coordinator.step_timeouts = SimpleNamespace(probe_s=5.0)
    h.coordinator._make_adapter = lambda spec, deadline: adapter
    h.coordinator._call_adapter = lambda call, deadline, step_s, name: call(None)
    h.coordinator._probe_alive = lambda adapter, deadline: alive
    return worker


@pytest.mark.parametrize("alive,gone,dead", [
    (False, True, True), (False, None, False), (False, False, False),
    (None, True, False), (True, True, False),
])
def test_runtime_death_needs_both_proofs(h, alive, gone, dead):
    worker = _proving_worker(h, object(), alive)
    h.coordinator._probe_processes_gone = lambda adapter, deadline: gone
    assert worker._runtime_dead(DEAD_ACTIVE) is dead


@pytest.mark.parametrize("alive,proof,dead", [
    (False, True, True), (False, False, False), (None, True, False), (True, True, False),
])
def test_retroarch_death_uses_its_own_proof(h, alive, proof, dead):
    adapter = SimpleNamespace(runtime_provably_dead=lambda deadline, cancel: proof)
    worker = _proving_worker(h, adapter, alive)
    # RetroArch には無い証明なので、参照されても成立しない。
    h.coordinator._probe_processes_gone = lambda adapter, deadline: None
    assert worker._runtime_dead(DEAD_ACTIVE) is dead


def test_retroarch_adapter_still_exposes_the_death_proof():
    from docich.adapters.retroarch import RetroArchCoordinatorAdapter
    assert callable(RetroArchCoordinatorAdapter.runtime_provably_dead)


class Polls:
    def __init__(self):
        self.created, self.ended = [], []
        self.status, self.votes, self.error = "ACTIVE", [0, 0], None

    def create(self, title, choices, duration_s):
        if self.error:
            raise self.error
        assert len(title) <= 60 and all(len(choice) <= 25 for choice in choices)
        self.created.append(title)
        return [{"id": f"p{len(self.created)}"}]

    def list(self, poll_id):
        if self.error:
            raise self.error
        return [{"id": poll_id, "status": self.status,
                 "choices": [{"votes": vote} for vote in self.votes]}]

    def end(self, poll_id):
        self.ended.append(poll_id)


def _exhausted(h):
    """base-game の復旧を上限まで失敗させる。"""
    polls = Polls()
    h.worker._poll_client = lambda: polls
    h.tick()
    for wait in (120, *ar.BACKOFF):
        assert h.tick(wait)["status"] == "attempted"
    assert len(h.coordinator.calls) == ar.ATTEMPT_LIMIT and polls.created == []
    return polls


@pytest.mark.parametrize("votes,retried", [
    ([3, 1], True), ([1, 1], False), ([0, 0], False), ([1, 2], False)])
def test_viewers_decide_one_more_attempt(h, votes, retried):
    polls = _exhausted(h)
    assert h.tick(60)["status"] == "polling"
    assert h.tick(60)["status"] == "polling"
    polls.status, polls.votes = "COMPLETED", votes
    assert h.tick(60)["status"] == ("attempted" if retried else "exhausted")
    assert len(h.coordinator.calls) == ar.ATTEMPT_LIMIT + retried
    # 票1回で試すのは1回だけ。聞き直しは2時間後。
    assert h.tick(3600)["status"] == "exhausted"
    assert len(polls.created) == 1
    assert h.tick(3600)["status"] == "polling"
    assert len(h.coordinator.calls) == ar.ATTEMPT_LIMIT + retried


def test_rejected_poll_is_asked_again_but_lost_response_is_not(h):
    from docich.mystery_api import APIError
    polls = _exhausted(h)
    polls.error = APIError("rejected", rejected=True)
    assert h.tick(60)["status"] == "exhausted"
    polls.error = APIError("transport")
    assert h.tick(60)["status"] == "exhausted"
    polls.error = None
    assert h.tick(60)["status"] == "exhausted"
    assert polls.created == []


def test_poll_is_closed_when_the_fault_clears(h):
    polls = _exhausted(h)
    h.tick(60)
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    assert h.tick(60)["status"] == "healthy"
    h.tick(60)
    assert polls.ended == ["p1"]


def test_disabled_polls_leave_the_fault_exhausted(h):
    _exhausted(h)
    h.worker._poll_client = lambda: None
    assert h.tick(60)["status"] == "exhausted"


def test_poll_labels_cover_every_rule():
    source = (ROOT / "src/docich/auto_recovery.py").read_text()
    import re
    rules = set(re.findall(r'Fault\(\s*"([a-z-]+)"', source)) | {"hanjuku-dead", "dead-runtime"}
    assert rules == set(ar.POLL_LABELS)


def _saved_polls(h):
    return json.loads((h.state_dir / "auto_recovery.json").read_text())["polls"]


def _health(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}


def test_poll_history_records_votes_and_recovery(h):
    polls = _exhausted(h)
    h.tick(60)
    polls.status, polls.votes = "COMPLETED", [1, 2]
    # 追跡が終わった後の次の回でも、結果は読み捨てない。
    h.tick(1800)
    h.tick(7200)
    first, second = _saved_polls(h)
    assert (first["decision"], first["yes"], first["no"]) == ("wait", 1, 2)
    assert second["incident"] == first["incident"] and second["decision"] == "open"
    _health(h)
    h.tick(60)
    first, second = _saved_polls(h)
    assert second["decision"] == "cancelled" and second["recovered_at"] == int(h.now)


def test_unended_poll_is_given_up(h):
    _exhausted(h)
    h.tick(60)
    assert h.tick(ar.POLL_STALE_S + 1)["status"] == "exhausted"
    assert _saved_polls(h)[0]["decision"] == "unreadable"


def _issue_tools(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "ops/vm_actions"))
    import auto_recovery_issue
    import collect_diagnostics
    return auto_recovery_issue, collect_diagnostics


class Gh:
    def __init__(self):
        self.issues, self.calls = [], []

    def __call__(self, args):
        self.calls.append(args[1])
        if args[1] == "list":
            return json.dumps(self.issues)
        value = {name: args[args.index(name) + 1] for name in ("--title", "--body")
                 if name in args}
        if args[1] == "create":
            self.issues.append({"number": len(self.issues) + 1, "state": "OPEN",
                                "title": value["--title"], "body": value["--body"]})
            return f"https://github.com/o/r/issues/{len(self.issues)}\n"
        issue = self.issues[int(args[2]) - 1]
        if args[1] == "edit":
            issue["body"] = value["--body"]
        else:
            issue["state"] = "CLOSED"
        return ""


def test_poll_result_reaches_one_issue_and_closes_on_recovery(h, monkeypatch):
    issue_tool, diagnostics = _issue_tools(monkeypatch)
    monkeypatch.setattr(diagnostics, "_program_state_dir", lambda: h.state_dir)
    gh = Gh()

    def sync():
        gh.calls.clear()
        section = diagnostics._collect_auto_recovery()
        issue_tool.sync(gh, repo="o/r", log=lambda line: None,
                        document={"diagnostics": {"auto_recovery": section}})
        return [call for call in gh.calls if call != "list"]

    polls = _exhausted(h)
    h.tick(60)
    assert sync() == []  # 投票中は載せない。
    polls.status, polls.votes = "COMPLETED", [3, 1]
    h.tick(60)
    assert sync() == ["create"] and sync() == []
    assert "| 3 | 1 | もう一度復旧を試した |" in gh.issues[0]["body"]
    assert "ソ連ゲームの停止" in gh.issues[0]["title"]
    _health(h)
    h.tick(60)
    assert sync() == ["edit", "close"] and sync() == []
    assert len(gh.issues) == 1


def test_recovered_before_the_first_sync_is_still_recorded(monkeypatch):
    issue_tool, _ = _issue_tools(monkeypatch)
    gh = Gh()
    poll = {"incident": 1, "asked_at": 1, "rule": "bgm-mute", "decision": "retry",
            "yes": 2, "no": 0, "recovered_at": 300}
    issue_tool.sync(gh, repo="o/r", log=lambda line: None,
                    document={"diagnostics": {"auto_recovery": {"polls": [poll]}}})
    assert gh.calls == ["list", "list", "create", "close"]


def test_unreadable_diagnostics_leave_issues_alone(tmp_path, monkeypatch):
    issue_tool, _ = _issue_tools(monkeypatch)
    path = tmp_path / "d.json"
    path.write_text(json.dumps({"diagnostics": {"auto_recovery": {"status": "output_omitted"}}}))
    gh = Gh()
    assert issue_tool.main(["--diagnostics", str(path), "--repo", "o/r"], runner=gh) == 2
    assert gh.calls == []


def test_diagnostics_drop_unknown_poll_values(h, monkeypatch):
    _, diagnostics = _issue_tools(monkeypatch)
    monkeypatch.setattr(diagnostics, "_program_state_dir", lambda: h.state_dir)
    good = {"incident": 1, "asked_at": 1, "rule": "bgm-mute", "decision": "wait",
            "yes": 0, "no": 0, "recovered_at": None}
    (h.state_dir / "auto_recovery.json").write_text(json.dumps({"polls": [
        good, {**good, "rule": "x"}, {**good, "yes": "text"}, "row"]}))
    assert diagnostics._collect_auto_recovery()["polls"] == [good]


def test_poll_vocabulary_matches_the_publisher(monkeypatch):
    issue_tool, diagnostics = _issue_tools(monkeypatch)
    assert issue_tool.LABELS == ar.POLL_LABELS
    assert diagnostics.AUTO_RECOVERY_RULES == set(ar.POLL_LABELS)
    assert diagnostics.AUTO_RECOVERY_DECISIONS == {"open", *issue_tool.DECISIONS}
    assert diagnostics.AUTO_RECOVERY_POLL_MAX == ar.POLL_HISTORY


def _follow(results):
    left, slept = list(results), []

    def tick():
        value = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(value, Exception):
            raise value
        return {"status": value}
    final = ar.follow(tick, sleep=slept.append, clock=lambda: float(sum(slept)))
    return final["status"], slept


def test_healthy_run_checks_once():
    assert _follow(["healthy"]) == ("healthy", [])


def test_fault_is_followed_to_recovery_within_one_run():
    from docich.game_switch import GameSwitchBusyError
    assert _follow(["waiting", "attempted", GameSwitchBusyError("x"), "healthy"]) == (
        "healthy", [60.0] * 3)


def test_follow_stops_when_exhausted_or_out_of_time():
    assert _follow(["exhausted"]) == ("exhausted", [])
    final, slept = _follow(["waiting"])
    assert final == "waiting" and sum(slept) == ar.FOLLOW_LIMIT_S


def _on_air(h):
    h.plane = {"phase": "ready", "active": {"game": "sorengame"}, "retiring": []}
    h.muted = True


def test_unintended_bgm_mute_is_released(h):
    _on_air(h)
    h.tick()
    assert h.tick(120)["rule"] == "bgm-mute"
    assert h.scripts == ["recover_bgm_mute.sh"]


@pytest.mark.parametrize("intent", ["volume", "flag", "unreadable"])
def test_configured_silence_is_kept(h, intent):
    _on_air(h)
    if intent == "volume":
        h.env.write_text("SOREN_GAME_BGM_VOLUME_PCT=30\nSOREN_GAME_BGM_VOLUME_PCT='0'\n")
    elif intent == "flag":
        (h.soren / "tmp/mute_local_bgm").touch()
    else:
        h.env.unlink()
    h.tick()
    assert h.tick(100000)["status"] == "healthy"
    assert h.scripts == []


def test_crash_during_an_attempt_keeps_the_count(h):
    def boom(**_kwargs):
        raise KeyboardInterrupt
    h.plane["phase"] = "failed"
    h.coordinator.recover = boom
    h.tick()
    with pytest.raises(KeyboardInterrupt):
        h.tick(600)
    assert h.tick(1)["attempts"] == 1


def test_disable_file_stops_everything(h):
    h.plane["phase"] = "failed"
    (h.state_dir / ar.DISABLE_FILE).touch()
    assert h.tick()["status"] == "disabled"


def test_units_wrapper_and_deploy_wiring():
    service = (ROOT / "scripts/systemd/docich-auto-recovery.service").read_text()
    timer = (ROOT / "scripts/systemd/docich-auto-recovery.timer").read_text()
    ensure = ROOT / "ops/vm_actions/ensure_auto_recovery_timer.sh"
    assert "__DOCICH_ROOT__/bin/docich-auto-recovery --config" in service
    assert "Type=oneshot" in service
    assert "Unit=docich-auto-recovery.service" in timer
    assert "OnUnitInactiveSec=30min" in timer
    assert "docich-auto-recovery.service docich-auto-recovery.timer" in ensure.read_text()
    assert "stream-raid" not in ensure.read_text()
    fifo_ensure = ROOT / "ops/vm_actions/ensure_game_switch_fifo_timer.sh"
    assert "docich-game-switch-fifo.service docich-game-switch-fifo.timer" in fifo_ensure.read_text()
    assert "stream-raid" not in fifo_ensure.read_text()
    for path in (ROOT / "bin/docich-auto-recovery", ensure, fifo_ensure):
        assert path.stat().st_mode & 0o111
    for name in ("vm-operations.yml", "vm-operations-ci.yml"):
        workflow = (ROOT / ".github/workflows" / name).read_text()
        assert "ops/vm_actions/ensure_auto_recovery_timer.sh" in workflow
        assert "ops/vm_actions/ensure_game_switch_fifo_timer.sh" in workflow
    for name in ("recover_corner_rotation.sh", "recover_soren_yield.sh", "recover_soren_round.sh",
                 "recover_hanjuku_runtime.sh", "recover_bgm_mute.sh"):
        assert (ROOT / "ops/vm_actions" / name).is_file()
