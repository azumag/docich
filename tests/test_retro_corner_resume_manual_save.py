"""docich#4250 (a): a round_boundary timeout re-arms the manual save request."""
import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_retro_corner import RetroCornerTestBase

from docich.naming import runtime_directory, runtime_names
from docich.retroarch_boundary import MANUAL_SAVE_FILE, matches


class ResumeManualSaveTests(RetroCornerTestBase):
    def setUp(self):
        super().setUp()
        (self.root / "config/games/hanjuku-hero.toml").write_text(
            '[game]\nname="hanjuku-hero"\ntitle="Hanjuku"\nadapter="retroarch"\n'
            '[retroarch]\nrom="games/roms/hanjuku-hero.sfc"\n'
            '[hanjuku]\nscript_bot=true\n'
            '[lifecycle]\nrequire_round_boundary=true\n'
            '[agent]\nenabled=true\n',
            encoding="utf-8",
        )

    def _identity(self, generation=1):
        return {"game": "hanjuku-hero", "runtime_id": f"g{generation}-abcdef",
                "generation": generation, "lease_id": str(uuid.uuid4())}

    def _canonical(self, mgr, identity, last_result):
        canonical = mgr.store.initialize()
        names = runtime_names(identity["generation"])
        canonical.update(phase="ready", next_generation=identity["generation"] + 1,
                         active=dict(identity, adapter="retroarch",
                                     game_window=names.game_window,
                                     agent_window=names.agent_window,
                                     adapter_session=names.adapter_session,
                                     started_at="2026-09-23T12:00:00Z"),
                         last_result=last_result)
        mgr.store.canonical.save(canonical)
        return canonical

    def _manager(self):
        mgr, _coordinator = self.manager(["hanjuku-hero"])
        return mgr

    def _state(self, identity):
        return {"game": "hanjuku-hero", "bot_identity": identity,
                "bot_runtime_id": identity["runtime_id"], "switch_request_id": None}

    def _boundary_failure(self, identity):
        return {"request_id": str(uuid.uuid4()), "operation": "switch", "status": "failed",
                "from_game": "hanjuku-hero", "to_game": "sorengame", "generation": 2,
                "error_code": "timeout", "failure_phase": "round_boundary",
                "retained_active": dict(identity), "boundary_cancelled": True}

    def test_a_retained_boundary_timeout_rearms_the_manual_save(self):
        mgr = self._manager()
        identity = self._identity()
        self._canonical(mgr, identity, self._boundary_failure(identity))
        state = self._state(identity)
        request_id = str(uuid.uuid4())
        written = mgr._prepare_resume_manual_save(state, request_id, identity)
        assert written is True
        manual = json.loads(
            (runtime_directory(self.g.state_dir, identity["runtime_id"]) / MANUAL_SAVE_FILE)
            .read_text(encoding="utf-8"))
        spec = type("Spec", (), {})()
        spec.runtime_id = identity["runtime_id"]
        spec.generation = identity["generation"]
        spec.game = identity["game"]
        spec.lease_id = identity["lease_id"]
        assert matches(manual, spec, request_id) is True
        assert manual["allow_unsaved_stop"] is True
        assert matches(manual, spec, str(uuid.uuid4())) is False

    def test_a_normal_failure_does_not_write_a_record(self):
        mgr = self._manager()
        identity = self._identity()
        failure = {"status": "failed", "failure_phase": "start", "from_game": "hanjuku-hero"}
        self._canonical(mgr, identity, failure)
        assert mgr._prepare_resume_manual_save(self._state(identity), str(uuid.uuid4()), identity) is False
        assert not (runtime_directory(self.g.state_dir, identity["runtime_id"])
                    / MANUAL_SAVE_FILE).exists()

    def test_an_uncancelled_boundary_failure_does_not_write(self):
        mgr = self._manager()
        identity = self._identity()
        failure = self._boundary_failure(identity)
        failure["boundary_cancelled"] = False
        self._canonical(mgr, identity, failure)
        assert mgr._prepare_resume_manual_save(self._state(identity), str(uuid.uuid4()), identity) is False

    def test_a_different_retained_source_does_not_write(self):
        mgr = self._manager()
        identity = self._identity()
        failure = self._boundary_failure(identity)
        failure["retained_active"] = dict(identity, generation=99, runtime_id="g99-abcdef")
        self._canonical(mgr, identity, failure)
        assert mgr._prepare_resume_manual_save(self._state(identity), str(uuid.uuid4()), identity) is False

    def test_a_non_ready_canonical_phase_does_not_write(self):
        mgr = self._manager()
        identity = self._identity()
        canonical = self._canonical(mgr, identity, self._boundary_failure(identity))
        canonical["phase"] = "draining"
        canonical["operation"] = "switch"
        canonical["request_id"] = str(uuid.uuid4())
        mgr.store.canonical.save(canonical)
        assert mgr._prepare_resume_manual_save(self._state(identity), str(uuid.uuid4()), identity) is False

    def test_a_non_scripted_game_does_not_write(self):
        mgr = self._manager()
        identity = self._identity()
        self._canonical(mgr, identity, self._boundary_failure(identity))
        state = {"game": "sorengame", "bot_identity": identity}
        assert mgr._prepare_resume_manual_save(state, str(uuid.uuid4()), identity) is False
