"""ADR 0009 段階4: game_switch の yield スキップ配線テスト。

broadcast yield が活性かつ旧 active が sorengame の場合:
- drain（round boundary wait）をスキップする
- stop_agent/cleanup_runtime/wait_stopped をスキップする
- runtime を retiring に入れない

既定 OFF（yield 非活性）では従来どおり drain+stop が行われる。
"""
import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.game_switch import GameSwitchCoordinator, GameSwitchStore, StepTimeouts  # noqa: E402


class YieldTrackingAdapter:
    """drain/stop が呼ばれたかを記録するモックアダプタ。"""

    agent_enabled = False

    def __init__(self, spec):
        self.spec = spec
        self.name = "soren" if spec.game == "sorengame" else "cli"
        self.requires_round_boundary = spec.game == "sorengame"
        self.round_boundary_timeout_s = 5.0 if spec.game == "sorengame" else None
        self.live = False
        self.drain_called = False
        self.stop_agent_called = False
        self.cleanup_called = False

    def preflight(self, deadline, cancel):
        pass

    def materialize_runtime(self, deadline, cancel):
        self.live = True

    def readiness(self, deadline, cancel):
        pass

    def alive(self, deadline, cancel):
        return self.live

    def cleanup_runtime(self, deadline, cancel):
        self.cleanup_called = True
        self.live = False

    def start_agent(self, deadline, cancel):
        return None

    def stop_agent(self, deadline, cancel):
        self.stop_agent_called = True

    def request_round_boundary(self, request_id, deadline, cancel):
        self.drain_called = True

    def cancel_round_boundary(self, request_id, deadline, cancel):
        return True


def _make_coordinator(tmp_path, adapters_tracker):
    def factory(spec):
        if spec.game not in adapters_tracker:
            adapters_tracker[spec.game] = YieldTrackingAdapter(spec)
        return adapters_tracker[spec.game]

    return GameSwitchCoordinator(
        GameSwitchStore(tmp_path / "run"), factory,
        default_timeout_s=10.0, quiesce_verify_timeout_s=0.3, poll_interval_s=0.01,
        round_reacquire_timeout_s=0.3,
        step_timeouts=StepTimeouts(
            preflight_s=1.0, round_boundary_s=3.0, stop_agent_s=1.0,
            start_s=1.0, agent_start_s=1.0, cleanup_s=1.0, probe_s=0.3,
        ),
    )


def _write_yield_state(tmp_path, *, active=True, corner="weather-view", game=None):
    """yield 状態ファイルを書く。

    #7525: game_switch は切替先 target と state の corner（または game キー）が
    一致するときだけスキップするため、テストの corner は切替先
    （weather-view）に揃える。
    """
    state_file = tmp_path / "broadcast_yield.json"
    import time
    state = {
        "active": active,
        "corner": corner,
        "activated_at": time.time(),
        "expires_at": time.time() + 3600,
    }
    if game is not None:
        state["game"] = game
    state_file.write_text(json.dumps(state), encoding="utf-8")
    return str(state_file)


@pytest.fixture()
def yield_env(tmp_path, monkeypatch):
    """yield 状態ファイルパスと有効化フラグを環境変数で差し替える。"""
    state_file = _write_yield_state(tmp_path, active=True)
    monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", state_file)
    monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")
    return state_file


@pytest.fixture()
def no_yield_env(tmp_path, monkeypatch):
    """yield 状態ファイルが存在しない環境。"""
    monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", str(tmp_path / "nonexistent.json"))
    return str(tmp_path / "nonexistent.json")


class TestYieldSkipDrainAndStop:
    """yield 活性時に drain+stop がスキップされることを検証。"""

    def test_yield_active_skips_drain_and_stop_for_sorengame(self, tmp_path, yield_env):
        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        # まず sorengame を起動
        result = coord.start("sorengame", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"
        sorengame_adapter = trackers["sorengame"]
        assert sorengame_adapter.live

        # weather-view に切替（yield 活性）
        result = coord.switch("weather-view", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"

        # drain+stop がスキップされた
        assert not sorengame_adapter.drain_called, "drain should be skipped when yield is active"
        assert not sorengame_adapter.stop_agent_called, "stop_agent should be skipped"
        assert not sorengame_adapter.cleanup_called, "cleanup should be skipped"
        # sorengame は still running（停止されていない）
        assert sorengame_adapter.live, "sorengame should still be running"

    def test_yield_active_sorengame_not_in_retiring(self, tmp_path, yield_env):
        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        coord.start("sorengame", request_id=str(uuid.uuid4()))
        coord.switch("weather-view", request_id=str(uuid.uuid4()))

        # canonical state を確認: retiring に sorengame がいない
        with coord.store.lock(exclusive=False):
            canonical, _ = coord.store.canonical.load()
        retiring = canonical.get("retiring") or []
        retiring_games = [r.get("game") for r in retiring]
        assert "sorengame" not in retiring_games, (
            f"sorengame should not be in retiring when yield is active, got {retiring_games}"
        )

    def test_no_yield_normal_drain_and_stop(self, tmp_path, no_yield_env):
        """既定 OFF: yield 非活性なら従来どおり drain+stop。"""
        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        coord.start("sorengame", request_id=str(uuid.uuid4()))
        sorengame_adapter = trackers["sorengame"]

        result = coord.switch("weather-view", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"

        # drain+stop が実行された
        assert sorengame_adapter.drain_called, "drain should be called when yield is inactive"
        assert sorengame_adapter.stop_agent_called, "stop_agent should be called"
        assert sorengame_adapter.cleanup_called, "cleanup should be called"
        assert not sorengame_adapter.live, "sorengame should be stopped"

    def test_yield_active_non_sorengame_unaffected(self, tmp_path, yield_env):
        """yield 活性でも旧 active が sorengame 以外なら従来どおり。"""
        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        # nethack を起動（sorengame ではない）
        coord.start("nethack", request_id=str(uuid.uuid4()))
        nethack_adapter = trackers["nethack"]

        result = coord.switch("weather-view", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"

        # nethack には yield が適用されない（stop される）
        assert nethack_adapter.stop_agent_called, "non-sorengame should be stopped normally"
        assert nethack_adapter.cleanup_called, "non-sorengame cleanup should run"

    def test_yield_inactive_file_normal_behavior(self, tmp_path, monkeypatch):
        """yield ファイルが inactive なら通常動作。"""
        state_file = tmp_path / "broadcast_yield.json"
        import time
        state_file.write_text(json.dumps({
            "active": False,
            "corner": "weather-view",
            "activated_at": time.time() - 100,
            "expires_at": time.time() + 3600,
        }), encoding="utf-8")
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", str(state_file))
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")

        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        coord.start("sorengame", request_id=str(uuid.uuid4()))
        sorengame_adapter = trackers["sorengame"]

        result = coord.switch("weather-view", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"
        assert sorengame_adapter.drain_called, "drain should proceed when yield is inactive"

    def test_yield_expired_file_normal_behavior(self, tmp_path, monkeypatch):
        """yield ファイルが期限切れなら通常動作。"""
        state_file = tmp_path / "broadcast_yield.json"
        import time
        state_file.write_text(json.dumps({
            "active": True,
            "corner": "weather-view",
            "activated_at": time.time() - 7200,
            "expires_at": time.time() - 100,  # expired
        }), encoding="utf-8")
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", str(state_file))
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")

        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        coord.start("sorengame", request_id=str(uuid.uuid4()))
        sorengame_adapter = trackers["sorengame"]

        result = coord.switch("weather-view", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"
        assert sorengame_adapter.drain_called, "drain should proceed when yield is expired"

    def test_yield_broken_file_normal_behavior(self, tmp_path, monkeypatch):
        """yield ファイルが壊れていれば通常動作（fail-open-to-normal）。"""
        state_file = tmp_path / "broadcast_yield.json"
        state_file.write_text("{broken json", encoding="utf-8")
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", str(state_file))
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")

        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        coord.start("sorengame", request_id=str(uuid.uuid4()))
        sorengame_adapter = trackers["sorengame"]

        result = coord.switch("weather-view", request_id=str(uuid.uuid4()))
        assert result.status == "succeeded"
        assert sorengame_adapter.drain_called, "drain should proceed when yield file is broken"


class TestYieldSkipHelper:
    """_yield_skip_for_old_active の単体テスト。"""

    def test_sorengame_with_yield_active(self, tmp_path, yield_env):
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "weather-view") is True

    def test_sorengame_without_yield(self, tmp_path, no_yield_env):
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "weather-view") is False

    def test_non_sorengame_with_yield(self, tmp_path, yield_env):
        old_active = {"game": "nethack", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "weather-view") is False

    def test_none_old_active(self, tmp_path, yield_env):
        assert GameSwitchCoordinator._yield_skip_for_old_active(None, "weather-view") is False

    def test_non_dict_old_active(self, tmp_path, yield_env):
        assert GameSwitchCoordinator._yield_skip_for_old_active("sorengame", "weather-view") is False

    def test_soren91_never_yields(self, tmp_path, yield_env):
        """soren91 は yield 対象外（game 名が sorengame ではないため）。"""
        old_active = {"game": "soren91", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "weather-view") is False

    def test_mismatched_target_does_not_skip(self, tmp_path, yield_env):
        """#7525: yield が別コーナー向けに活性なとき、非一致 target ではスキップしない。

        状態ファイルが活性なまま手動割り込み等で別コーナーへ切り替わると、
        drain/stop を飛ばして sorengame がバックグラウンド残留していた。
        """
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "hanjuku-hero") is False

    def test_soren91_target_skips_drain(self, tmp_path, monkeypatch):
        """切替先が soren91（yield 活性コーナーと一致）ならスキップする。

        2026-12-27 owner 指示で soren91/meriken の hard 除外は解除され、
        soren91 コーナー中も sorengame を PiP で並行稼働する。
        """
        state_file = _write_yield_state(tmp_path, active=True, corner="soren91")
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", state_file)
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "soren91") is True

    def test_meriken_corner_skips_drain_via_game_key(self, tmp_path, monkeypatch):
        """corner id meriken の yield 状態は game キー経由で target=soren91 に一致する。

        soren91 コーナー（id=meriken, game=soren91）への切替では game_switch の
        target は game 名 soren91 になる。状態ファイルの game キーで照合しないと
        drain/stop が走り、PiP 並行稼働の sorengame が止まってしまう。
        """
        state_file = _write_yield_state(
            tmp_path, active=True, corner="meriken", game="soren91")
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", state_file)
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "soren91") is True

    def test_empty_target_never_skips_via_empty_game_key(self, tmp_path, monkeypatch):
        """破損 state で game:"" が残っていても、空 target に一致してスキップしない。"""
        state_file = _write_yield_state(
            tmp_path, active=True, corner="weather", game="")
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", state_file)
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "") is False

    def test_env_disabled_does_not_skip(self, tmp_path, monkeypatch):
        """#7525: SOREN_YIELD_MODE_ENABLED 無効化後はスキップが効き続けない。

        緊急ロールバックでフラグを戻しても状態ファイルが残る間スキップが
        継続していた。env フラグを game_switch でも確認する。
        """
        state_file = _write_yield_state(tmp_path, active=True)
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", state_file)
        monkeypatch.delenv("SOREN_YIELD_MODE_ENABLED", raising=False)
        old_active = {"game": "sorengame", "generation": 1}
        assert GameSwitchCoordinator._yield_skip_for_old_active(old_active, "weather-view") is False


ROOT = Path(__file__).resolve().parents[1]


class TestNestedCornerGames:
    """text-game: 切替先は個別ゲーム名、yield 状態は親コーナー名になる。"""

    OLD = {"game": "sorengame", "generation": 1}

    @pytest.fixture(autouse=True)
    def _text_game_yield(self, tmp_path, monkeypatch):
        monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", _write_yield_state(
            tmp_path, corner="text-game", game="text-game"))
        monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")

    @staticmethod
    def _production():
        from docich.config import load_global
        return load_global(ROOT, ROOT / "config" / "docich.soren-live.toml")

    def test_subgame_switch_is_immediate_and_soren_can_return(self, tmp_path):
        from docich.corner_catalog import corner_game_matcher
        trackers = {}
        coord = _make_coordinator(tmp_path, trackers)
        coord.corner_owns_game = corner_game_matcher(self._production())
        assert coord.start("sorengame", request_id=str(uuid.uuid4())).status == "succeeded"
        soren = trackers["sorengame"]
        assert coord.switch("chess-tui", request_id=str(uuid.uuid4())).status == "succeeded"
        assert not soren.drain_called
        assert not soren.stop_agent_called
        assert not soren.cleanup_called
        assert soren.live
        assert coord.switch("sorengame", request_id=str(uuid.uuid4())).status == "succeeded"

    def test_unowned_target_still_drains(self):
        from docich.corner_catalog import corner_game_matcher
        owns = corner_game_matcher(self._production())
        skip = GameSwitchCoordinator._yield_skip_for_old_active
        assert skip(self.OLD, "nethack", owns) is False
        assert skip(self.OLD, "chess-tui") is False

    def test_matcher_failure_still_drains(self):
        def broken(_corner, _game):
            raise ValueError("catalog unavailable")
        assert GameSwitchCoordinator._yield_skip_for_old_active(
            self.OLD, "chess-tui", broken) is False

    def test_production_coordinators_are_wired(self):
        from docich.cli import _coordinator
        from docich.retro_corner import RetroCornerManager
        g = self._production()
        for coordinator in (RetroCornerManager(g).coordinator, _coordinator(g)):
            assert coordinator.corner_owns_game("text-game", "chess-tui") is True
            assert coordinator.corner_owns_game("text-game", "nethack") is False

    def test_every_yielding_corner_matches_all_its_games(self, tmp_path):
        from docich.corner_catalog import corner_game_matcher, load_catalog
        from docich.yield_mode import YieldConfig, decide_corner_yield
        g = self._production()
        owns = corner_game_matcher(g)
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        checked = []
        for corner in load_catalog(g):
            if not decide_corner_yield(corner.id, config, adapter=corner.adapter).yields:
                continue
            _write_yield_state(tmp_path, corner=corner.id, game=corner.game)
            for game in corner.games or (corner.game,):
                assert GameSwitchCoordinator._yield_skip_for_old_active(
                    self.OLD, game, owns) is True, (corner.id, game)
                checked.append(game)
        assert "chess-tui" in checked
