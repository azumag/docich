"""Common adapter lifecycle tests using local state and fake game processes."""
import datetime as dt
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_retro_corner import RetroCornerTestBase
from docich.retro_corner import RetroCornerError
from docich.corner_adapters import (
    GameCornerAdapter, TextGameCornerAdapter, CornerExecutionCoordinator, CornerExecutionError,
)
from docich.corner_catalog import Corner
from docich.corner_ownership import verify_runtime


class TestRotationGameExecution(RetroCornerTestBase):
    def test_catalog_match_target_controls_end_of_game_and_restoration(self):
        from docich.config import load_global
        from docich.corner_catalog import load_catalog
        root = Path(__file__).resolve().parents[1]
        production = load_global(root, root / "config/docich.soren-live.toml")
        catalog = {c.id: c for c in load_catalog(production)}
        text_corner = catalog["text-game"]
        for game, expected in (("nsnake", 1), ("ninvaders", 3)):
            with self.subTest(game=game):
                game_path = self.root / "config/games" / f"{game}.toml"
                game_path.write_text(f'[game]\nname="{game}"\ntitle="{game}"\nadapter="cli"\n'
                                     '[corner]\nself_play=true\n')
                adapter = GameCornerAdapter(production, replace(text_corner, adapter="game", game=game))
                self.cfg = replace(adapter.manager.config, games=[game], target_matches=expected)
                current = ["sorengame"]
                started = self.now_value
                score = self.g.state_dir / "scores" / f"{game}.jsonl"
                score.parent.mkdir(parents=True, exist_ok=True)
                score.write_text(json.dumps({"game": game, "ts": started.timestamp() - 1}) + "\n"
                                 + json.dumps({"game": "other", "ts": started.timestamp()}) + "\n")
                completed = []

                def finish_match(seconds):
                    self.now_value += dt.timedelta(seconds=seconds)
                    completed.append(1)
                    assert len(completed) <= expected, "corner waited past configured matches"
                    with score.open("a") as stream:
                        stream.write(json.dumps({"game": game, "ts": self.now_value.timestamp()}) + "\n")

                mgr, coord = self.manager(current, sleep=finish_match)
                mgr._chat = Mock()
                mgr._stream_game = Mock()
                mgr._repair_active_agent = Mock(return_value=True)
                mgr.store.canonical.load = lambda: ({"phase": "ready", "active": {
                    "game": current[0], "runtime_id": "g1-test"}}, False)
                result = mgr.run_rotation(f"match-target-{game}", game)
                assert result.status == "completed"
                assert mgr._read_state()["target_matches"] == expected
                assert len(completed) == expected
                assert coord.calls == [("switch", game), ("switch", "sorengame")]
                assert current == ["sorengame"]
                assert (self.now_value - started).total_seconds() < 60

    def execution(self):
        current = [None]
        mgr, coord = self.manager(current)
        mgr._chat = Mock()
        mgr._stream_game = Mock()
        mgr.store.canonical.load = lambda: ({
            "phase": "ready" if current[0] else "idle",
            "active": {"game": current[0], "runtime_id": "g1-test"} if current[0] else None,
        }, False)
        mgr._wait_and_finish = lambda state: mgr._finish_locked(state, mgr._local_now())
        return mgr, coord, current

    def test_persisted_request_replays_without_duplicate_start(self):
        mgr, coord, current = self.execution()
        calls = []
        def start(game, request_id=None):
            calls.append((game, request_id))
            if len(calls) == 1:
                return SimpleNamespace(status="queued")
            current[0] = game
            return SimpleNamespace(status="succeeded")
        coord.start = start
        assert mgr.run_rotation("same-request").status == "queued"
        assert mgr._read_state()["switch_request_id"] == "same-request"
        assert mgr.run_rotation("same-request").status == "completed"
        assert calls == [("robots", "same-request"), ("robots", "same-request")]
        assert mgr.run_rotation("same-request").status == "completed"
        assert len(calls) == 2
        assert coord.calls == [("stop", None)]

    def test_unknown_stop_fails_without_claiming_completion(self):
        mgr, coord, _ = self.execution()
        coord.stop = lambda **kw: SimpleNamespace(status="failed", detail="old-child-unverified")
        with pytest.raises(RetroCornerError):
            mgr.run_rotation("stop-fails")
        assert mgr._read_state()["status"] == "failed"

    def test_unowned_or_failed_state_never_starts_another_corner(self):
        mgr, coord, _ = self.execution()
        mgr._write_state({"schema_version": 1, "status": "failed", "game": "robots"})
        with pytest.raises(RetroCornerError, match="owner mismatch"):
            mgr.run_rotation("other")
        assert not coord.calls

    def test_same_game_different_generation_is_not_restored(self):
        mgr, coord, current = self.execution()
        mgr._wait_and_finish = lambda state: mgr._state_result(state)
        assert mgr.run_rotation("identity").status == "active"
        mgr.store.canonical.load = lambda: ({"phase": "ready", "active": {
            "game": "robots", "runtime_id": "g2-another-owner"}}, False)
        with pytest.raises(RuntimeError, match="generation changed"):
            mgr.run_rotation("identity")
        assert coord.calls == [("start", "robots")]

    def test_restoring_same_game_different_generation_is_not_stopped(self):
        mgr, coord, _ = self.execution()
        mgr._wait_and_finish = lambda state: mgr._state_result(state)
        assert mgr.run_rotation("restore-identity").status == "active"
        state = mgr._read_state()
        state["status"] = "restoring"
        mgr._write_state(state)
        mgr.store.canonical.load = lambda: ({"phase": "ready", "active": {
            "game": "robots", "runtime_id": "g2-another-owner"}}, False)

        with pytest.raises(RuntimeError, match="generation changed"):
            mgr._finish_locked(state, mgr._local_now())
        assert coord.calls == [("start", "robots")]


def test_improvement_terminal_evidence_is_required(tmp_path):
    corner = Corner("snake", "game", "nsnake")
    adapter = GameCornerAdapter.__new__(GameCornerAdapter)
    adapter.g = SimpleNamespace(state_dir=tmp_path)
    adapter.corner = corner
    adapter.observations = lambda: [{"completed_at": 100, "improve_job": {"spawned": True}}]
    assert adapter.resources_released() is False
    _, path = adapter.improvement_paths()
    path.write_text(json.dumps({"status": "running", "started_at": 101}))
    assert adapter.resources_released() is False
    path.write_text(json.dumps({"status": "kept", "started_at": 99}))
    assert adapter.resources_released() is False
    path.write_text(json.dumps({"status": "kept", "started_at": 101}))
    assert adapter.resources_released() is True


def test_failed_improvement_releases_only_with_fresh_terminal_evidence(tmp_path):
    corner = Corner("snake", "game", "nsnake")
    adapter = GameCornerAdapter.__new__(GameCornerAdapter)
    adapter.g = SimpleNamespace(state_dir=tmp_path)
    adapter.corner = corner
    adapter.observations = lambda: [{"completed_at": 100, "improve_job": {"spawned": True}}]
    _, path = adapter.improvement_paths()
    path.write_text(json.dumps({"status": "failed", "started_at": 101, "completed_at": 102}))
    assert adapter.resources_released() is True
    path.write_text(json.dumps({"status": "failed", "started_at": 99, "completed_at": 102}))
    assert adapter.resources_released() is False
    path.write_text(json.dumps({"status": "failed", "started_at": 101}))
    assert adapter.resources_released() is False
    path.write_text(json.dumps({"status": "failed", "started_at": 101, "completed_at": 100}))
    assert adapter.resources_released() is False
    path.write_text(json.dumps({"status": "failed", "started_at": 101, "completed_at": 102,
                                "recovery_required": True}))
    assert adapter.resources_released() is False
    path.write_text(json.dumps({"status": "running", "started_at": 101}))
    assert adapter.resources_released() is False


@pytest.mark.parametrize("configured", [None, 7])
def test_game_adapter_inherits_global_match_target_when_omitted(tmp_path, configured):
    from docich.config import load_global
    path = tmp_path / "config.toml"
    path.write_text('[retro_corner]\ngames=["nsnake"]\n' + (
        f'target_matches={configured}\n' if configured is not None else ''
    ))
    adapter = GameCornerAdapter(load_global(tmp_path, path), Corner("nsnake", "game", "nsnake"))
    assert adapter.manager.config.target_matches == (configured or 3)


def test_game_adapter_reconciles_only_the_reserved_manual_state_file(tmp_path, monkeypatch):
    from docich import soren91_corner_manual

    corner = Corner("meriken", "meriken", "soren91")
    main_reconcile = Mock(return_value=False)
    manual_reconcile = Mock(return_value=True)
    adapter = GameCornerAdapter.__new__(GameCornerAdapter)
    adapter.g = SimpleNamespace(state_dir=tmp_path)
    adapter.corner = corner
    adapter.manager = SimpleNamespace(
        state_path=tmp_path / "soren91_corner.json",
        reconcile_failed_rotation_start=main_reconcile,
    )
    manual_manager = SimpleNamespace(
        state_path=tmp_path / "soren91_corner_manual.json",
        reconcile_failed_rotation_start=manual_reconcile,
    )
    monkeypatch.setattr(
        soren91_corner_manual, "ManualSoren91CornerManager", lambda _g: manual_manager
    )

    assert adapter.reconcile_failed_start(
        "exact-request", state_file="soren91_corner_manual.json"
    ) is True
    manual_reconcile.assert_called_once_with("exact-request")
    main_reconcile.assert_not_called()
    assert adapter.reconcile_failed_start(
        "other-request", state_file="../soren91_corner_manual.json"
    ) is False


def test_runtime_environment_uses_persisted_target_for_resumed_request(tmp_path, monkeypatch):
    from docich.config import load_global

    path = tmp_path / "config.toml"
    path.write_text('[retro_corner]\ngames=["nsnake"]\ntarget_matches=3\n')
    g = load_global(tmp_path, path)
    adapter = GameCornerAdapter(g, Corner("nsnake", "game", "nsnake", target_matches=3))
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "status": "starting", "rotation_request_id": "req-1", "target_matches": 1,
    }))
    monkeypatch.delenv("DOCICH_TARGET_MATCHES", raising=False)
    monkeypatch.delenv("NSNAKE_MAX_MATCHES", raising=False)
    with adapter.runtime_environment({"request_id": "req-1"}):
        assert os.environ["DOCICH_TARGET_MATCHES"] == "1"
        assert os.environ["NSNAKE_MAX_MATCHES"] == "1"
    assert "DOCICH_TARGET_MATCHES" not in os.environ
    assert "NSNAKE_MAX_MATCHES" not in os.environ

    adapter.target_matches = 1
    adapter.state_path.write_text(json.dumps({
        "status": "active", "rotation_request_id": "req-2", "target_matches": 3,
    }))
    with adapter.runtime_environment({"request_id": "req-2"}):
        assert os.environ["DOCICH_TARGET_MATCHES"] == "3"
        assert os.environ["NSNAKE_MAX_MATCHES"] == "3"


def test_moon_buggy_ab_runtime_environment_caps_to_remaining_matches(tmp_path, monkeypatch):
    from docich import moon_buggy_ab
    from docich.config import load_global

    path = tmp_path / "config.toml"
    path.write_text('[retro_corner]\ngames=["moon-buggy"]\ntarget_matches=3\n')
    g = load_global(tmp_path, path)
    corner = Corner("moon-buggy", "game", "moon-buggy", target_matches=3)
    adapter = GameCornerAdapter(g, corner)
    moon_buggy_ab.stage(
        g.state_dir, {"laser_period": 7.0}, {"laser_period": 8.0},
        source_date="2026-09-24", headless_baseline_mean=10.0,
        headless_candidate_mean=5.0,
    )
    selected = moon_buggy_ab.select_arm(g.state_dir)
    moon_buggy_ab.record_score(g.state_dir, Path(g.state_dir) / "scores.jsonl", 20)
    request_id = "12345678-1234-5678-1234-567812345678"
    for name in (
        "DOCICH_TARGET_MATCHES", "MOONBUGGY_MAX_MATCHES",
        "DOCICH_MOON_BUGGY_AB_STATE", "DOCICH_MOON_BUGGY_AB_ACTIVE",
        "DOCICH_MOON_BUGGY_AB_REQUEST",
    ):
        monkeypatch.delenv(name, raising=False)
    original_config = adapter.manager.config

    with adapter.runtime_environment({"request_id": request_id}):
        assert os.environ["DOCICH_TARGET_MATCHES"] == "3"
        assert os.environ["MOONBUGGY_MAX_MATCHES"] == "3"
        assert os.environ["DOCICH_MOON_BUGGY_AB_STATE"] == str(moon_buggy_ab.state_path(g.state_dir))
        assert os.environ["DOCICH_MOON_BUGGY_AB_ACTIVE"] == str(moon_buggy_ab.active_path(g.state_dir))
        assert os.environ["DOCICH_MOON_BUGGY_AB_REQUEST"] == request_id
        assert adapter.manager.config.target_matches == 3
    assert adapter.manager.config == original_config
    assert moon_buggy_ab.pending_matches(g.state_dir) == 3
    assert selected["arm"] == "A"


def test_moon_buggy_ab_staged_improvement_is_terminal_for_rotation(tmp_path):
    from docich.corner_adapters import _improvement_released

    status_path = tmp_path / "corner_improve_moon-buggy.json"
    status_path.write_text(json.dumps({
        "status": "ab-staged",
        "started_at": "2026-09-24T00:02:00+00:00",
    }))
    corner_state = {"completed_at": "2026-09-24T00:01:00+00:00"}
    assert _improvement_released(status_path, corner_state)


@pytest.mark.parametrize("adapter_name", ["paper", "nethack"])
def test_adapters_without_game_match_target_have_no_runtime_environment_side_effect(adapter_name):
    from docich.corner_adapters import NethackCornerAdapter, PaperCornerAdapter

    adapter_cls = {"paper": PaperCornerAdapter, "nethack": NethackCornerAdapter}[adapter_name]
    adapter = adapter_cls.__new__(adapter_cls)
    with adapter.runtime_environment({"request_id": "no-target"}):
        pass


def test_game_coordinator_unsafe_phase_never_calls_adapter(tmp_path):
    from docich.game_switch import GameSwitchStore
    store = GameSwitchStore(tmp_path)
    store.canonical.load = lambda: ({"phase": "failed"}, False)
    adapter = SimpleNamespace(manager=SimpleNamespace(store=store), run=Mock())
    coordinator = CornerExecutionCoordinator(SimpleNamespace(), clock=lambda: 100, sleep=lambda _: None)
    with pytest.raises(CornerExecutionError):
        coordinator.execute(adapter, {"selected_at": 100})
    adapter.run.assert_not_called()


def test_meriken_env_file_is_scoped_to_adapter_execution(tmp_path, monkeypatch):
    from docich.corner_adapters import MerikenCornerAdapter

    env_file = tmp_path / "soren91.env"
    env_file.write_text(
        "SOREN91_MACOS_AGENT_BASE_URL='http://100.64.0.2:8787'\n"
        "SOREN91_LOCAL_AGENT_TOKEN=secret-token\n"
        "export SOREN91_OCI_TAILSCALE_IP=100.64.0.3\n"
        "SOREN91_WINDOWS_AGENT_BASE_URL=http://100.64.0.4:8787\n"
        "SOREN91_WINDOWS_AGENT_TOKEN=windows-token\n"
        "UNRELATED_SECRET=not-loaded\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DOCICH_SOREN91_ENV_FILE", str(env_file))
    for key in (*MerikenCornerAdapter.ENV_KEYS, "UNRELATED_SECRET"):
        monkeypatch.delenv(key, raising=False)

    adapter = MerikenCornerAdapter.__new__(MerikenCornerAdapter)
    with adapter.runtime_environment():
        assert os.environ["SOREN91_MACOS_AGENT_BASE_URL"] == "http://100.64.0.2:8787"
        assert os.environ["SOREN91_LOCAL_AGENT_TOKEN"] == "secret-token"
        assert os.environ["SOREN91_OCI_TAILSCALE_IP"] == "100.64.0.3"
        assert os.environ["SOREN91_WINDOWS_AGENT_BASE_URL"] == "http://100.64.0.4:8787"
        assert os.environ["SOREN91_WINDOWS_AGENT_TOKEN"] == "windows-token"
        assert "UNRELATED_SECRET" not in os.environ
    for key in MerikenCornerAdapter.ENV_KEYS:
        assert key not in os.environ


def test_paper_rotation_replays_same_request_and_remains_non_live(tmp_path, monkeypatch):
    from test_paper_corner import setup, manager, FakeResult
    g = setup(tmp_path)
    now = [100.0]
    mgr = manager(g, clock=lambda: now[0], overlay=lambda *a, **k: None,
                  speech=lambda *a, **k: None, stream_paper=lambda: None)
    mgr._ensure_fallback_script = lambda state: None
    mgr._next_narration_item = lambda state, index: {
        "key": f"script:{index}", "text": f"slot {index}", "source": "fallback"
    }
    mgr._wait_for_speech = lambda state: True
    mgr._refresh_paper_flag = lambda state: None
    mgr._clear_paper_flag = lambda: None
    mgr._spawn_improve_once = lambda state: None
    current = [None]
    calls = []
    def start(game, request_id=None):
        calls.append(request_id)
        if len(calls) == 1:
            return FakeResult("queued")
        current[0] = game
        return FakeResult()
    mgr.coordinator.start = start
    mgr.coordinator.stop = lambda **kw: FakeResult()
    mgr._active_game = lambda: current[0]
    mgr.store.canonical.load = lambda: ({"phase": "ready", "active": {
        "game": current[0], "runtime_id": "g1-paper"}}, False)
    assert mgr.run_rotation("paper-request") == "queued"
    assert mgr._read_state()["live_eligible"] is False
    assert mgr.run_rotation("paper-request") == "completed"
    assert calls == ["paper-request", "paper-request"]
    assert mgr.run_rotation("paper-request") == "completed"
    assert len(calls) == 2


TEXT_GAMES = (
    "ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console",
    "robots", "gnurobots", "twenty48", "minesweeper", "sokoban", "connect4",
    "astroterm", "chess-tui", "pokete", "wumpus", "awkaster", "astra",
)


def _text_game_adapter(tmp_path, monkeypatch, *, playable=TEXT_GAMES):
    from docich.config import load_global

    path = tmp_path / "config.toml"
    path.write_text(
        '[paths]\nstate_dir="run"\n'
        '[retro_corner]\ngames=["ninvaders","nsnake","bastet","moon-buggy","pacman4console","robots","gnurobots","twenty48","minesweeper","sokoban","connect4","astroterm","chess-tui","pokete","wumpus","awkaster","astra"]\n'
    )
    corner = Corner(
        "text-game", "text_game", "text-game",
        games=TEXT_GAMES, target_matches_by_game={"nsnake": 1},
    )
    adapter = TextGameCornerAdapter(load_global(tmp_path, path), corner)
    monkeypatch.setattr(adapter.manager, "_playable_games", lambda: list(playable))
    return adapter


def test_text_game_selection_is_deterministic_and_stable_for_retry(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    request_id = "text-request-1"
    selected = adapter._select_game(request_id)
    assert selected in TEXT_GAMES
    assert adapter._select_game(request_id) == selected

    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({
        "status": "starting", "rotation_request_id": request_id, "game": selected,
    }))
    assert adapter._select_game(request_id) == selected


def test_text_game_selection_avoids_previous_subgame_when_alternatives_exist(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({"status": "completed", "game": "nsnake"}))
    assert adapter._select_game("text-request-2") != "nsnake"


def test_text_game_selection_excludes_paused_and_unplayable_games(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    nsnake_request = next(
        f"text-request-{index}" for index in range(200)
        if adapter._select_game(f"text-request-{index}") == "nsnake"
    )
    corners = tmp_path / "run" / "corners"
    corners.mkdir(parents=True)
    (corners / "nsnake.paused").write_text("")
    assert adapter._select_game(nsnake_request) != "nsnake"
    assert adapter.eligible() is True

    monkeypatch.setattr(adapter.manager, "_playable_games", lambda: ["nsnake"])
    assert adapter.eligible() is False


def test_text_game_manual_pin_keeps_individual_manual_runner_compatible(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    assert adapter._select_game("manual-request", pinned="nsnake") == "nsnake"
    with pytest.raises(CornerExecutionError):
        adapter._select_game("manual-request", pinned="nethack")


def test_text_game_pending_moon_buggy_ab_is_prioritized(tmp_path, monkeypatch):
    from docich import moon_buggy_ab

    adapter = _text_game_adapter(tmp_path, monkeypatch)
    request_id = next(
        f"text-request-{index}" for index in range(200)
        if adapter._select_game(f"text-request-{index}") != "moon-buggy"
    )
    moon_buggy_ab.stage(
        tmp_path / "run", {"laser_period": 7.0}, {"laser_period": 8.0},
        source_date="2026-12-24", headless_baseline_mean=10.0,
        headless_candidate_mean=12.0,
    )
    assert adapter._select_game(request_id) == "moon-buggy"

    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({"status": "completed", "game": "moon-buggy"}))
    assert adapter._select_game(f"{request_id}-next") == "moon-buggy"
    adapter.state_path.unlink()

    adapter.state_path.write_text(json.dumps({
        "status": "starting", "rotation_request_id": request_id, "game": "ninvaders",
    }))
    assert adapter._select_game(request_id) == "ninvaders"
    adapter.state_path.unlink()

    assert adapter._select_game(request_id, pinned="nsnake") == "nsnake"
    corners = tmp_path / "run" / "corners"
    corners.mkdir(parents=True, exist_ok=True)
    (corners / "moon-buggy.paused").write_text("")
    assert adapter._select_game(request_id) != "moon-buggy"


def test_text_game_terminal_moon_buggy_ab_is_not_prioritized(tmp_path, monkeypatch):
    from docich import moon_buggy_ab

    adapter = _text_game_adapter(tmp_path, monkeypatch)
    request_id = next(
        f"text-request-{index}" for index in range(200)
        if adapter._select_game(f"text-request-{index}") != "moon-buggy"
    )
    original = adapter._select_game(request_id)
    state_dir = tmp_path / "run"
    moon_buggy_ab.stage(
        state_dir, {"laser_period": 7.0}, {"laser_period": 8.0},
        source_date="2026-12-24", headless_baseline_mean=10.0,
        headless_candidate_mean=12.0,
    )
    scorelog = state_dir / "scores.jsonl"
    for score in (10, 12, 11, 13):
        moon_buggy_ab.select_arm(state_dir)
        moon_buggy_ab.record_score(state_dir, scorelog, score)
    assert moon_buggy_ab.pending_matches(state_dir) is None
    assert adapter._select_game(request_id) == original


def test_text_game_invalid_moon_buggy_ab_state_does_not_wedge_selection(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    state_dir = tmp_path / "run"
    state_dir.mkdir(parents=True)
    (state_dir / "moon_buggy_ab.json").write_text('{"broken": true}')
    selected = adapter._select_game("text-request-invalid-ab")
    assert selected in TEXT_GAMES


def test_text_game_nsnake_target_is_scoped_to_runtime(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    monkeypatch.setattr(adapter, "_select_game", lambda _request_id, pinned=None: "nsnake")
    monkeypatch.delenv("DOCICH_TARGET_MATCHES", raising=False)
    monkeypatch.delenv("NSNAKE_MAX_MATCHES", raising=False)
    original = adapter.manager.config
    with adapter.runtime_environment({"request_id": "target-request"}):
        assert os.environ["DOCICH_TARGET_MATCHES"] == "1"
        assert os.environ["NSNAKE_MAX_MATCHES"] == "1"
        assert adapter.manager.config.target_matches == 1
    assert adapter.manager.config == original
    assert "DOCICH_TARGET_MATCHES" not in os.environ
    assert "NSNAKE_MAX_MATCHES" not in os.environ


def test_text_game_gnurobots_target_is_scoped_to_runtime(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    monkeypatch.setattr(adapter, "_select_game", lambda _request_id, pinned=None: "gnurobots")
    for name in ("DOCICH_TARGET_MATCHES", "GNUROBOTS_MAX_MATCHES"):
        monkeypatch.delenv(name, raising=False)
    original = adapter.manager.config
    with adapter.runtime_environment({"request_id": "target-request"}):
        assert os.environ["DOCICH_TARGET_MATCHES"] == "3"
        assert os.environ["GNUROBOTS_MAX_MATCHES"] == "3"
    assert adapter.manager.config == original
    assert "DOCICH_TARGET_MATCHES" not in os.environ
    assert "GNUROBOTS_MAX_MATCHES" not in os.environ


def test_text_game_moon_buggy_abba_environment_is_preserved(tmp_path, monkeypatch):
    from docich import moon_buggy_ab

    adapter = _text_game_adapter(tmp_path, monkeypatch)
    monkeypatch.setattr(adapter, "_select_game", lambda _request_id, pinned=None: "moon-buggy")
    moon_buggy_ab.stage(
        tmp_path / "run", {"laser_period": 7.0}, {"laser_period": 8.0},
        source_date="2026-09-24", headless_baseline_mean=10.0,
        headless_candidate_mean=5.0,
    )
    moon_buggy_ab.select_arm(tmp_path / "run")
    moon_buggy_ab.record_score(tmp_path / "run", tmp_path / "run" / "scores.jsonl", 20)
    request_id = "12345678-1234-5678-1234-567812345678"
    for name in (
        "DOCICH_TARGET_MATCHES", "MOONBUGGY_MAX_MATCHES",
        "DOCICH_MOON_BUGGY_AB_STATE", "DOCICH_MOON_BUGGY_AB_ACTIVE",
        "DOCICH_MOON_BUGGY_AB_REQUEST",
    ):
        monkeypatch.delenv(name, raising=False)
    with adapter.runtime_environment({"request_id": request_id}):
        assert os.environ["DOCICH_TARGET_MATCHES"] == "3"
        assert os.environ["MOONBUGGY_MAX_MATCHES"] == "3"
        assert os.environ["DOCICH_MOON_BUGGY_AB_STATE"] == str(moon_buggy_ab.state_path(tmp_path / "run"))
        assert os.environ["DOCICH_MOON_BUGGY_AB_ACTIVE"] == str(moon_buggy_ab.active_path(tmp_path / "run"))
        assert os.environ["DOCICH_MOON_BUGGY_AB_REQUEST"] == request_id
        assert adapter.manager.config.target_matches == 3


def test_production_individual_manual_runner_reserves_text_parent_with_exact_game(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from docich import corner_rotation
    from docich.config import load_global
    from docich.retro_corner import RetroCornerManager
    from docich.retro_corner_manual import ManualRetroCornerManager

    root = Path(__file__).resolve().parents[1]
    g = replace(load_global(root, root / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _name: True))

    captured = {}

    class Executor:
        def execute(self, adapter, request):
            captured["request"] = dict(request)
            scope_factory = getattr(adapter, "runtime_environment", None)
            scope = scope_factory(request) if callable(scope_factory) else nullcontext()
            with scope:
                captured["target"] = os.environ.get("DOCICH_TARGET_MATCHES")
                captured["nsnake_target"] = os.environ.get("NSNAKE_MAX_MATCHES")
                captured["manager_target"] = adapter.manager.config.target_matches
            return "completed"

    original_manager = corner_rotation.CornerRotationManager
    holder = {}

    def build_manager(config):
        if "manager" not in holder:
            holder["manager"] = original_manager(
                config, clock=lambda: 1000000.0, seed="manual-text-game", executor=Executor(),
            )
            holder["manager"]._eligible = lambda **_kwargs: (["text-game"], {})
        return holder["manager"]

    monkeypatch.setattr(corner_rotation, "CornerRotationManager", build_manager)
    manager = ManualRetroCornerManager(g, game="nsnake")
    result = corner_rotation.run_manual(g, manager, ["nsnake"])

    assert result.status == "completed"
    assert result.game == "nsnake"
    assert captured["request"]["corner"] == "text-game"
    assert captured["request"]["game"] == "nsnake"
    assert captured["target"] == "1"
    assert captured["nsnake_target"] == "1"
    assert captured["manager_target"] == 1
    assert manager.config.games == ["nsnake"]
    assert manager.config.target_matches == 3
    ledger = json.loads((tmp_path / "corner_rotation.json").read_text())
    assert ledger["history"][-1]["corner"] == "text-game"


def test_text_game_observations_are_limited_to_owned_subgames(tmp_path, monkeypatch):
    adapter = _text_game_adapter(tmp_path, monkeypatch)
    adapter.state_path.parent.mkdir(parents=True, exist_ok=True)
    adapter.state_path.write_text(json.dumps({"status": "completed", "game": "nsnake"}))
    manual = adapter.state_path.with_name("retro_corner_manual.json")
    manual.write_text(json.dumps({"status": "completed", "game": "nethack"}))

    states = list(adapter.observations())

    assert len(states) == 1
    assert states[0]["game"] == "nsnake"



def test_production_individual_manual_runner_rejects_paused_text_subgame(tmp_path, monkeypatch):
    from docich import corner_rotation
    from docich.config import load_global
    from docich.corner_rotation import RotationError
    from docich.retro_corner import RetroCornerManager
    from docich.retro_corner_manual import ManualRetroCornerManager

    root = Path(__file__).resolve().parents[1]
    g = replace(load_global(root, root / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _name: True))
    paused = tmp_path / "corners" / "nsnake.paused"
    paused.parent.mkdir(parents=True)
    paused.write_text("")

    manager = ManualRetroCornerManager(g, game="nsnake")
    with pytest.raises(RotationError, match="no eligible manual corner"):
        corner_rotation.run_manual(g, manager, ["nsnake"])
    assert not (tmp_path / "corner_rotation.json").exists() or 'nsnake' not in json.loads(
        (tmp_path / "corner_rotation.json").read_text()).get("manual_pending", {}).values()
