"""無人復旧: いつ動き、何回で止まり、何には触れないか。"""
from __future__ import annotations

import json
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
        self.worker = ar.AutoRecovery(
            self.state_dir, ROOT, self.soren, self.coordinator,
            rotation_enabled=lambda: self.enabled, clock=lambda: self.now,
            run_script=self._script,
            release_pause=lambda: self.released.append(1) or "completed:released")
        self.worker.detect = lambda: (
            self.worker._classify(self.plane, self.receipts), self.plane)

    def _script(self, name):
        self.scripts.append(name)
        return self.script_code

    def tick(self, advance=0.0):
        self.now += advance
        return self.worker.tick()

    def rotation(self, **state):
        (self.state_dir / "corner_rotation.json").write_text(json.dumps(state))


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


def test_ready_plane_is_never_recovered(h):
    # ready での recover は生存判定を誤ると進行中の試合を落とす。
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
    assert "docich-auto-recovery.service docich-auto-recovery.timer" in ensure.read_text()
    assert "stream-raid" not in ensure.read_text()
    for path in (ROOT / "bin/docich-auto-recovery", ensure):
        assert path.stat().st_mode & 0o111
    for name in ("vm-operations.yml", "vm-operations-ci.yml"):
        assert "ops/vm_actions/ensure_auto_recovery_timer.sh" in (
            ROOT / ".github/workflows" / name).read_text()
    for name in ("recover_corner_rotation.sh", "recover_soren_yield.sh"):
        assert (ROOT / "ops/vm_actions" / name).is_file()
