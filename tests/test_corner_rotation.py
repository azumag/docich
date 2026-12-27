"""Offline contract tests; all execution and clocks injected, no paid/runtime IO."""
import contextlib
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docich.config import load_global
from docich.corner_catalog import Corner, configured_post_corner_gap_seconds, load_catalog, CornerCatalogError
from docich.corner_rotation import (
    CornerRotationManager,
    RotationError,
    DAY,
    ERROR_KINDS,
    HEARTBEAT_FRESH_S,
    _error_kind,
)
from docich.corner_adapters import CornerExecutionError


class Adapter:
    def __init__(self, g, corner):
        self.corner = corner
        self.available = True
        self.states = []

    def eligible(self):
        return self.available

    def observations(self):
        return self.states


class Executor:
    def __init__(self):
        self.calls = []
        self.result = "completed"

    def execute(self, adapter, request):
        self.calls.append(dict(request))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[corner_rotation]\nenabled=true\n[paths]\nstate_dir="run"\n')
    g = load_global(tmp_path, path)
    clock = [1000000.0]
    catalog = [Corner("retro", "game", "nsnake"), Corner("paper", "paper", "paper-view"),
               Corner("meriken", "meriken", "soren91")]
    executor = Executor()
    def make(items=None):
        return CornerRotationManager(g, clock=lambda: clock[0], seed="test-seed", catalog=catalog if items is None else items,
                                     adapter_factory=Adapter, executor=executor)
    return g, clock, catalog, executor, make


def state(manager):
    return json.loads(manager.path.read_text())


def test_tick_activates_yield_before_dispatching_allowlisted_corner(setup, tmp_path, monkeypatch):
    """A newly selected corner must yield before the same tick's game switch.

    The reconcile at the top of tick only sees reservations that existed
    before selection.  Without a second reconcile before execute(), the switch
    runs the legacy drain/stop path and sorengame is parked, so the next tick
    can only write broadcast_yield.json without any PiP window to show.
    """
    _, _, _, executor, make = setup
    state_file = tmp_path / "broadcast_yield.json"
    script = tmp_path / "control.sh"
    script.write_text(
        "#!/bin/bash\n"
        "exec python3 - \"$@\" <<'PY'\n"
        "import json, os, sys\n"
        f"state_file = {str(state_file)!r}\n"
        "action = sys.argv[1]\n"
        "if action == 'activate':\n"
        "    state = {'active': True, 'corner': sys.argv[2], 'expires_at': 9999999999}\n"
        "    if len(sys.argv) > 5 and sys.argv[4] == 'show' and sys.argv[5]:\n"
        "        state.update(pip_mode='show', pip_rect=sys.argv[5])\n"
        "    open(state_file, 'w').write(json.dumps(state))\n"
        "elif action == 'deactivate':\n"
        "    try: os.unlink(state_file)\n"
        "    except FileNotFoundError: pass\n"
        "PY\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SOREN_YIELD_MODE_ENABLED", "1")
    monkeypatch.setenv(
        "SOREN_YIELD_CORNER_ALLOWLIST",
        json.dumps({"retro": {"pip_mode": "show", "pip_rect": "default"}}),
    )
    monkeypatch.setenv("BROADCAST_YIELD_STATE_FILE", str(state_file))
    from docich import yield_driver

    monkeypatch.setattr(yield_driver, "DEFAULT_CONTROL_SCRIPT", str(script))
    observed = {}
    original_execute = executor.execute

    def execute(adapter, request):
        observed["state"] = (
            json.loads(state_file.read_text(encoding="utf-8"))
            if state_file.exists() else None
        )
        return original_execute(adapter, request)

    executor.execute = execute
    result = make([Corner("retro", "game", "nsnake")]).tick()

    assert result["status"] == "ready", result
    assert executor.calls and executor.calls[0]["corner"] == "retro"
    assert observed["state"] is not None, "yield was not active when game_switch ran"
    assert observed["state"]["corner"] == "retro"
    assert observed["state"]["pip_mode"] == "show"
    assert observed["state"]["pip_rect"]


def test_flat_live_catalog_and_financial_boundary():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    catalog = load_catalog(g)
    assert {c.id for c in catalog} == {"toire-go", "text-game",
                                     "nethack", "hanjuku-hero", "hanjuku-speedrun", "paper", "meriken",
                                     "weather", "tsuitate",
                                     "yosou-oh", "doushi-card", "puyo-corner", "mystery",
                                     "trpg-corner", "communist-law-simulator",
                                     "kenbun", "research-paper", "ai-civilization-observer", "jiji-news",
                                     "watch-streak"}
    assert all(c.live_eligible is False for c in catalog)
    # 2026-10-24 オーナー指示 (#2694) で自動抽選へ復帰。
    lawsim = next(c for c in catalog if c.id == "communist-law-simulator")
    assert lawsim.enabled and not lawsim.manual_only and lawsim.audio_enabled is True
    assert next(c for c in catalog if c.id == "hanjuku-hero").enabled
    # 2026-12-23 オーナー指示: スピードランを自動抽選へ組み入れる。
    speedrun = next(c for c in catalog if c.id == "hanjuku-speedrun")
    assert speedrun.enabled and not speedrun.manual_only
    assert speedrun.duration_class == "long"
    assert (speedrun.adapter, speedrun.game) == ("game", "hanjuku-speedrun")
    assert not any(c.id == "retro" for c in catalog)
    text_game = next(c for c in catalog if c.id == "text-game")
    assert text_game.adapter == "text_game" and text_game.game == "text-game"
    assert text_game.games == (
        "ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console",
        "robots", "gnurobots", "twenty48", "minesweeper", "sokoban", "connect4",
        "astroterm", "chess-tui", "pokete", "wumpus", "awkaster", "astra",
    )
    assert text_game.target_matches_by_game == {"nsnake": 1}
    assert text_game.duration_class == "short"
    assert next(c for c in catalog if c.id == "weather").duration_class == "very_short"
    assert next(c for c in catalog if c.id == "yosou-oh").duration_class == "very_short"
    assert next(c for c in catalog if c.id == "doushi-card").duration_class == "very_short"
    watch = next(c for c in catalog if c.id == "watch-streak")
    assert watch.duration_class == "very_short"
    assert (watch.adapter, watch.game, watch.duration_minutes) == (
        "watch_streak", "watch-streak-view", 5)
    assert next(c for c in catalog if c.id == "hanjuku-hero").duration_class == "long"
    assert next(c for c in catalog if c.id == "nethack").duration_class == "long"
    assert next(c for c in catalog if c.id == "mystery").duration_class == "short"
    assert all(c.target_matches is None for c in catalog)


def test_production_profile_marks_common_rotation_enabled_with_auto_tsuitate():
    from docich.corner_catalog import rotation_config

    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    raw = rotation_config(g)
    assert raw["enabled"] is True
    # 2026-12-27 interval アンケート「5分短く」(2/2票) の結果を既定値へ
    # 恒久化 (#8523): 30→25分間隔、短/中/長ギャップも1段短く。
    assert raw["interval_minutes"] == 25
    assert raw["short_gap_minutes"] == 10
    assert raw["very_short_gap_minutes"] == 5
    assert raw["medium_gap_minutes"] == 25
    assert raw["long_gap_minutes"] == 25
    assert configured_post_corner_gap_seconds(g, "short") == 600
    assert configured_post_corner_gap_seconds(g, "very_short") == 300
    assert configured_post_corner_gap_seconds(g, "medium") == 1500
    assert configured_post_corner_gap_seconds(g, "long") == 1500
    assert raw["prediction_hold_wait_minutes"] == 90
    assert raw["prediction_handoff_seconds"] == 0
    catalog = load_catalog(g)
    # 2026-10-18: mystery (#684) + lawsim (#697) 追加 → 16本。
    # #5584: geography-world (newcorner, DOCICH_NEW_CORNER_ENABLED ゲート) → 19本。
    # 2026-11-25: hanjuku-speedrun 追加 → 20本（manual-only）。
    # #1716: international-politics (newcorner, 同ゲート) → 21本。
    # #1717: english (newcorner, 同ゲート) → 22本。
    # text-game 親枠化で CLI 5枠が1枠になり 18本。時事ニュース追加で19本。
    # #1707: engineering (newcorner, 同ゲート) → 20本。
    # #1714: physics (newcorner, 同ゲート) → 21本。
    # #1710/#1711/#1712/#1713: architecture/electronics/info-eng/mega-infra → 25本。
    # #1719: world-history (newcorner, 同ゲート) → 26本。
    # #1706: research-paper (manual-only) → 27本。
    # #1705: ai-civilization-observer (manual-only) → 28本。
    # 2026-12-19 オーナー指示: 10個の newcorner 行を1つの見聞コーナー親枠へ統合 → 19本。
    # 2026-12-19: chart-659 廃止（paper コーナーと重複）→ 18本。
    # 2026-12-23: 連続視聴ランキング追加 → 19本。
    # 2026-12-27: トイレへGO追加 → 20本。
    assert len(catalog) == 20
    # 2026-12-19 オーナー指示: 連鎖パズル対戦は設計やり直しまで停止する。
    puyo = next(c for c in catalog if c.id == "puyo-corner")
    assert not puyo.enabled and puyo.manual_only and puyo.audio_enabled
    lawsim = next(c for c in catalog if c.id == "communist-law-simulator")
    # #2694: 2026-10-24 オーナー指示で manual_only を解除し自動抽選へ復帰。
    assert lawsim.enabled and not lawsim.manual_only
    weather = next(c for c in catalog if c.id == "weather")
    assert weather.enabled and weather.fetch_on_start
    assert weather.duration_minutes == 4 and weather.audio_enabled is True
    paper = next(c for c in catalog if c.id == "paper")
    assert paper.enabled is True
    assert paper.live_eligible is False
    tsuitate = next(c for c in catalog if c.id == "tsuitate")
    assert tsuitate.enabled is True and tsuitate.manual_only is False
    assert tsuitate.game == "tsuitate-view"
    yosou = next(c for c in catalog if c.id == "yosou-oh")
    # 2026-10-15 オーナー判断: 自動抽選に組み入れる（manual_only を解除）。
    assert yosou.enabled is True and yosou.manual_only is False
    assert yosou.audio_enabled is True
    assert (yosou.adapter, yosou.game) == ("yoso", "yosou-view")
    doushi = next(c for c in catalog if c.id == "doushi-card")
    # 2026-10-15 オーナー承認で有効化し、自動抽選の対象へ入れた（manual_only なし）。
    assert doushi.enabled is True and doushi.manual_only is False
    assert (doushi.adapter, doushi.game) == ("doushi", "doushi-view")
    # 2026-11-23 オーナー指示: 同志カード大賞を読み上げる（audio opt-in を有効化）。
    assert doushi.live_eligible is False and doushi.audio_enabled is True
    # duration_minutes 未指定は doushi_corner.DEFAULT_DURATION_MINUTES(2分) を使う。
    assert doushi.duration_minutes is None
    assert {c.id for c in catalog} >= {
        "text-game",
        "hanjuku-hero", "nethack", "paper", "meriken", "tsuitate", "yosou-oh",
        "doushi-card", "kenbun",
    }


def test_prediction_wait_config_is_bounded(tmp_path):
    from docich.corner_catalog import (
        prediction_handoff_seconds,
        prediction_hold_wait_seconds,
        rotation_config,
    )

    path = tmp_path / "config.toml"
    path.write_text(
        "[corner_rotation]\nenabled=true\n"
        "prediction_hold_wait_minutes=30\nprediction_handoff_seconds=60\n"
        "[paths]\nstate_dir=\"run\"\n",
        encoding="utf-8",
    )
    g = load_global(tmp_path, path)
    assert prediction_hold_wait_seconds(g) == 30 * 60
    assert prediction_handoff_seconds(g) == 60
    for key, literal in (
        ("prediction_hold_wait_minutes", "-1"),
        ("prediction_hold_wait_minutes", "181"),
        ("prediction_hold_wait_minutes", "true"),
        ("prediction_handoff_seconds", "-1"),
        ("prediction_handoff_seconds", "901"),
        ("prediction_handoff_seconds", "1.5"),
    ):
        path.write_text(
            f"[corner_rotation]\nenabled=true\n{key}={literal}\n"
            "[paths]\nstate_dir=\"run\"\n",
            encoding="utf-8",
        )
        with pytest.raises(CornerCatalogError):
            rotation_config(load_global(tmp_path, path))


def test_weather_known_corner_round_trips_through_ledger(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[paths]\nstate_dir="run"\n')
    g = load_global(tmp_path, path)
    g.state_dir.mkdir(parents=True)
    corner = Corner(
        "weather",
        "weather",
        "weather-view",
        duration_minutes=1,
    )
    manager = CornerRotationManager(
        g,
        clock=lambda: 1000.0,
        seed="weather-ledger",
        catalog=[corner],
        adapter_factory=Adapter,
        executor=Executor(),
    )
    saved = manager.load(1000.0)
    manager._remember_catalog(saved)
    manager.save(saved)

    restarted = CornerRotationManager(
        g,
        clock=lambda: 1001.0,
        seed="weather-ledger",
        catalog=[corner],
        adapter_factory=Adapter,
        executor=Executor(),
    )
    assert restarted.load(1001.0)["known_corners"]["weather"] == {
        "id": "weather",
        "adapter": "weather",
        "game": "weather-view",
    }


def test_common_rotation_tick_ignores_the_legacy_start_hour(tmp_path, monkeypatch):
    """Enabled common rotation owns selection; the legacy daily start_hour and
    mode must not make the legacy entry tick a no-op outside that hour."""
    import datetime as dt
    from zoneinfo import ZoneInfo

    from docich.retro_corner import RetroCornerManager, load_retro_corner_config

    path = tmp_path / "config.toml"
    path.write_text(
        '[paths]\nstate_dir="run"\n'
        '[retro_corner]\nenabled=true\nmode="daily"\nstart_hour=19\n'
        'duration_minutes=20\ntimezone="Asia/Tokyo"\ngames=["nsnake"]\n'
        '[corner_rotation]\nenabled=true\n'
        'corners=[{id="nsnake",adapter="game",game="nsnake"}]\n'
    )
    g = load_global(tmp_path, path)
    calls = []

    class FakeRotation:
        def __init__(self, _g):
            pass

        def tick(self):
            calls.append(True)
            return {"status": "ready"}

    monkeypatch.setattr("docich.corner_rotation.CornerRotationManager", FakeRotation)
    manager = RetroCornerManager(
        g,
        config=load_retro_corner_config(g),
        coordinator=object(),
        now=lambda: dt.datetime(2026, 9, 22, 3, 0, tzinfo=ZoneInfo("Asia/Tokyo")),
        sleep=lambda seconds: None,
        active_game_reader=lambda: None,
        ensure_runtime=lambda: None,
    )
    result = manager.tick()
    assert calls == [True]
    assert result.status == "ready"


@pytest.mark.parametrize("value", ["0", "101", "-1", "true", '"1"', "1.5", "[]"])
def test_catalog_rejects_invalid_match_targets(tmp_path, value):
    path = tmp_path / "config.toml"
    path.write_text('[corner_rotation]\ncorners=[{id="nsnake",adapter="game",game="nsnake",target_matches=' + value + '}]')
    with pytest.raises(CornerCatalogError, match="target_matches"):
        load_catalog(load_global(tmp_path, path))


@pytest.mark.parametrize(
    "fields",
    [
        'games=[]',
        'games=["nsnake","nsnake"]',
        'games=["NSNAKE"]',
        'games=["nsnake"],target_matches_by_game={"moon-buggy"=1}',
        'games=["nsnake"],target_matches_by_game={nsnake=0}',
        'games=["nsnake"],target_matches_by_game={nsnake=101}',
    ],
)
def test_catalog_rejects_invalid_text_game_rows(tmp_path, fields):
    path = tmp_path / "config.toml"
    path.write_text(
        '[corner_rotation]\ncorners=[{id="text-game",adapter="text_game",game="text-game",'
        + fields + '}]'
    )
    with pytest.raises(CornerCatalogError, match="text_game|target_matches_by_game"):
        load_catalog(load_global(tmp_path, path))


def test_catalog_rejects_text_game_fields_on_other_adapters_and_duplicate_rows(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[corner_rotation]\ncorners=['
        '{id="nsnake",adapter="game",game="nsnake",games=["nsnake"]}'
        ']'
    )
    with pytest.raises(CornerCatalogError, match="require text_game or kenbun adapter"):
        load_catalog(load_global(tmp_path, path))
    path.write_text(
        '[corner_rotation]\ncorners=['
        '{id="text-game",adapter="text_game",game="text-game",games=["nsnake"]},'
        '{id="nsnake",adapter="game",game="nsnake"}'
        ']'
    )
    with pytest.raises(CornerCatalogError, match="must not duplicate corner games"):
        load_catalog(load_global(tmp_path, path))


@pytest.mark.parametrize("adapter,game", [("paper", "paper-view"), ("meriken", "soren91"), ("nethack", "nethack")])
def test_non_match_adapters_reject_match_targets(tmp_path, adapter, game):
    path = tmp_path / "config.toml"
    path.write_text(f'[corner_rotation]\ncorners=[{{id="{game}",adapter="{adapter}",game="{game}",target_matches=1}}]')
    with pytest.raises(CornerCatalogError, match="target_matches"):
        load_catalog(load_global(tmp_path, path))


def test_match_targets_do_not_weight_eligible_count_or_interval(setup):
    _, _, catalog, _, make = setup
    manager = make([replace(catalog[0], target_matches=100), *catalog[1:]])
    assert manager.tick()["status"] == "ready"
    assert len(state(manager)["eligible"]) == 3
    assert state(manager)["interval_seconds"] == DAY / 3
    manager = make([replace(catalog[0], target_matches=1), *catalog[1:]])
    assert manager.tick()["reason"] == "not-due"
    assert state(manager)["interval_seconds"] == DAY / 3


def test_real_adapters_derive_live_eligible_count(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager
    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    monkeypatch.setattr("docich.adapters.retroarch.resolve_rom", lambda *_: ROOT / "vm-only.sfc")
    monkeypatch.setattr("docich.adapters.retroarch.resolve_core", lambda *_: "/vm-only/core.so")
    manager = CornerRotationManager(g)
    monkeypatch.setattr(manager.adapters["tsuitate"].manager, "control", lambda *_: {
        "state": "finished", "readyForNextRun": True,
    })
    eligible, excluded = manager._eligible()
    # 2026-12-19 オーナー指示: trpg/research/ai-civ は自動抽選対象、
    # 連鎖パズル対戦は設計やり直しまで停止。
    # 2026-12-23: hanjuku-speedrun を自動抽選へ追加。
    assert len(eligible) == 16
    assert {"toire-go", "hanjuku-speedrun", "paper", "meriken", "text-game", "nethack", "tsuitate",
            "yosou-oh", "doushi-card", "mystery", "communist-law-simulator",
            "watch-streak"} <= set(eligible)
    assert excluded == {
                        # docich#5584/#1716/#1717/#1707: the new corner adapters are ineligible
                        # while DOCICH_NEW_CORNER_ENABLED is off (default),
                        # recorded as adapter-unavailable, not auto-eligible.
                        "kenbun": "adapter-unavailable",
                        # 速報アーカイブが無い検証環境では fail-closed で不適格。
                        "jiji-news": "adapter-unavailable",
                        "puyo-corner": "disabled-or-paused",
                        "hanjuku-hero": "manual-only"}
    monkeypatch.setattr(manager.adapters["tsuitate"].manager, "control", lambda *_: {
        "state": "playing", "readyForNextRun": False,
    })
    eligible, excluded = manager._eligible()
    assert len(eligible) == 15 and "tsuitate" not in eligible
    assert excluded == {"tsuitate": "adapter-unavailable",
                        # docich#5584/#1716/#1717/#1707: flag OFF keeps the new corner rows
                        # adapter-unavailable (see the first assertion above).
                        "kenbun": "adapter-unavailable",
                        "jiji-news": "adapter-unavailable",
                        "puyo-corner": "disabled-or-paused",
                        "hanjuku-hero": "manual-only"}


def test_text_game_manual_queue_can_pin_one_subgame(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    manager = CornerRotationManager(g)
    queued = manager.queue_manual("nsnake")
    assert queued["corner"] == "text-game"
    assert json.loads((tmp_path / "corner_manual_queue.json").read_text())["game"] == "nsnake"
    assert manager.queue_manual("nsnake") == queued
    with pytest.raises(RotationError, match="another manual corner"):
        manager.queue_manual("bastet")


def test_text_game_parent_manual_queue_stays_unpinned(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    manager = CornerRotationManager(g)
    queued = manager.queue_manual("text-game")
    assert queued["corner"] == "text-game"
    assert "game" not in json.loads((tmp_path / "corner_manual_queue.json").read_text())


def test_text_game_parent_or_exact_subgame_can_review_and_cancel_pin(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    manager = CornerRotationManager(g)
    manager.queue_manual("nsnake")
    assert manager.cancel_queued_manual("text-game")["corner"] == "text-game"
    assert manager.cancel_queued_manual("nsnake")["corner"] == "text-game"
    with pytest.raises(RotationError, match="not queued"):
        manager.cancel_queued_manual("bastet")

    (tmp_path / "corner_manual_queue.json").unlink()
    trigger = 2_000_000_000
    manager.queue_manual("nsnake", trigger_at=trigger)
    assert manager.cancel_scheduled_manual("nsnake")["corner"] == "text-game"
    manager.queue_manual("nsnake", trigger_at=trigger)
    assert manager.cancel_scheduled_manual("text-game")["corner"] == "text-game"


def test_production_speedrun_is_in_the_lottery_and_bookable(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager
    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    monkeypatch.setattr("docich.adapters.retroarch.resolve_rom", lambda *_: ROOT / "vm-only.sfc")
    monkeypatch.setattr("docich.adapters.retroarch.resolve_core", lambda *_: "/vm-only/core.so")
    manager = CornerRotationManager(g)
    eligible, excluded = manager._eligible()
    assert "hanjuku-speedrun" in eligible
    # The frozen original corner stays manual-only.
    assert excluded["hanjuku-hero"] == "manual-only"
    queued = manager.queue_manual("hanjuku-speedrun")
    assert queued["corner"] == "hanjuku-speedrun"
    assert json.loads((tmp_path / "corner_manual_queue.json").read_text())["corner"] == "hanjuku-speedrun"


def test_adapter_config_disables_paper_and_meriken_from_effective_n(tmp_path, monkeypatch):
    from docich.paper_corner_fast import FastPaperCornerManager
    from docich.retro_corner import RetroCornerManager

    monkeypatch.setattr(
        RetroCornerManager,
        "_executable_exists",
        staticmethod(lambda _name: True),
    )
    monkeypatch.setattr(FastPaperCornerManager, "_require_outputs", lambda _self: None)

    config = replace(
        load_global(ROOT, ROOT / "config/docich.soren-live.toml"),
        state_dir=tmp_path,
    )
    manager = CornerRotationManager(config)

    paper = manager.adapters["paper"]
    meriken = manager.adapters["meriken"]
    paper.manager.enabled = False
    meriken.manager.config = replace(meriken.manager.config, enabled=False)

    eligible, excluded = manager._eligible()

    assert "paper" not in eligible
    assert "meriken" not in eligible
    assert excluded["paper"] == "adapter-unavailable"
    assert excluded["meriken"] == "adapter-unavailable"


def test_manual_meriken_start_scopes_runtime_environment(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import os
    from docich import corner_rotation

    config = replace(
        load_global(ROOT, ROOT / "config/docich.soren-live.toml"),
        state_dir=tmp_path,
    )
    env_file = tmp_path / "soren91.env"
    env_file.write_text(
        "SOREN91_MACOS_AGENT_BASE_URL=http://100.64.0.2:8787\n"
        "SOREN91_LOCAL_AGENT_TOKEN=manual-test-token\n"
        "SOREN91_OCI_TAILSCALE_IP=100.64.0.3\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DOCICH_SOREN91_ENV_FILE", str(env_file))
    for key in (
        "SOREN91_MACOS_AGENT_BASE_URL",
        "SOREN91_LOCAL_AGENT_TOKEN",
        "SOREN91_OCI_TAILSCALE_IP",
    ):
        monkeypatch.delenv(key, raising=False)

    captured = {}

    class Executor:
        def __init__(self):
            self.results = ["queued", "completed"]
            self.requests = []

        def execute(self, adapter, request):
            self.requests.append(dict(request))
            scope_factory = getattr(adapter, "runtime_environment", None)
            scope = scope_factory(request) if callable(scope_factory) else nullcontext()
            with scope:
                captured["inside"] = os.environ.get("SOREN91_LOCAL_AGENT_TOKEN")
                captured["capture"] = (
                    os.environ.get("SOREN91_CAPTURE_FORMAT"),
                    os.environ.get("SOREN91_REJECT_FRAME_DIAGNOSTICS"),
                )
            captured["after"] = os.environ.get("SOREN91_LOCAL_AGENT_TOKEN")
            captured["capture_after"] = (
                os.environ.get("SOREN91_CAPTURE_FORMAT"),
                os.environ.get("SOREN91_REJECT_FRAME_DIAGNOSTICS"),
            )
            result = self.results.pop(0)
            return result(adapter, request) if callable(result) else result

    original_manager = corner_rotation.CornerRotationManager
    holder = {}
    executor = Executor()
    clock = [1000000.0]

    def build_manager(g):
        if "manager" not in holder:
            holder["manager"] = original_manager(
                g,
                clock=lambda: clock[0],
                seed="manual-meriken-env",
                executor=executor,
            )
            holder["manager"]._eligible = lambda **_kwargs: (["meriken"], {})
        return holder["manager"]

    monkeypatch.setattr(corner_rotation, "CornerRotationManager", build_manager)
    from docich.soren91_corner_manual import ManualSoren91CornerManager
    manager = ManualSoren91CornerManager(config, capture_profile="rejected_png_v1")
    manager.capture_profile = "rejected_png_v1"

    result = corner_rotation.run_manual(config, manager, ["soren91"])

    assert result.status == "queued"
    pending = json.loads((tmp_path / "corner_rotation.json").read_text())
    assert pending["manual_pending"]["capture_profile"] == "rejected_png_v1"
    assert pending["manual_pending"]["capture_profile_expires_at"] == 1000060.0
    assert executor.requests[-1]["capture_profile"] == "rejected_png_v1"

    # A prompt common-rotation retry remains bound to the same fixed profile.
    manager.capture_profile = None
    clock[0] = 1000010.0
    result = corner_rotation.run_manual(config, manager, ["soren91"])
    assert result.status == "completed"
    assert executor.requests[-1]["capture_profile"] == "rejected_png_v1"

    # An expired unstarted one-shot profile cannot be re-dispatched. Once the
    # exact manual owner is stable and absent, rotation may release the stale
    # reservation safely.
    manager.capture_profile = "rejected_png_v1"
    executor.results.append("queued")
    clock[0] = 1000010.0
    result = corner_rotation.run_manual(config, manager, ["soren91"])
    assert result.status == "queued"
    clock[0] = 1000071.0
    with pytest.raises(RotationError, match="authorization expired"):
        corner_rotation.run_manual(config, manager, ["soren91"])
    holder["manager"].schedule_mode = "queue"
    executor.results.append("completed")
    outcome = holder["manager"].tick()
    assert outcome.get("reason") != "manual-capture-profile-expired"
    # The stale manual reservation is released, then the exhausted rotation
    # continues with its least-cooled corner (the same one, since it is the
    # only eligible corner).
    assert len(executor.requests) == 4
    assert executor.requests[-1]["corner"] == "meriken"
    assert executor.requests[-1].get("capture_profile") is None
    assert executor.requests[-1]["cooldown_exempt"] is True
    assert json.loads((tmp_path / "corner_rotation.json").read_text())["manual_pending"] is None

    manager.capture_profile = "rejected_png_v1"
    dispatched = []
    manager.run_rotation = lambda request_id: dispatched.append(request_id) or "completed"

    def expire_inside_executor(adapter, request):
        clock[0] = request["capture_profile_expires_at"] + 1
        return adapter.run(request)

    executor.results = [expire_inside_executor]
    result = corner_rotation.run_manual(config, manager, ["soren91"])
    assert result.status == "expired"
    assert dispatched == []
    assert json.loads((tmp_path / "corner_rotation.json").read_text())["manual_pending"] is None
    assert captured == {
        "inside": "manual-test-token",
        "capture": ("png", "1"),
        "after": None,
        "capture_after": (None, None),
    }


def test_expired_capture_profile_still_reconciles_an_on_time_restoring_run(setup):
    _, clock, _, _, make = setup
    manager = make()
    request_id = "41dd6742-7b1d-4f06-a4cd-78b75dd3bfcf"
    request = {
        "corner": "meriken", "state_file": "meriken_corner_manual.json",
        "request_id": request_id, "selected_at": clock[0],
        "capture_profile": "rejected_png_v1", "capture_profile_expires_at": clock[0] + 60,
    }
    current = manager.load(clock[0])
    current.update(manual_pending=request, status="waiting")
    manager.save(current)
    adapter = manager.adapters["meriken"]
    adapter.state_path = Path("meriken_corner_manual.json")
    adapter.manager = SimpleNamespace(run_rotation=lambda _request_id: None)
    adapter.states = [{
        "rotation_request_id": request_id, "status": "restoring", "started_at": clock[0] + 10,
    }]

    class ResumeExecutor:
        def __init__(self):
            self.calls = []

        def execute(self, target, persisted):
            self.calls.append(dict(persisted))
            target.states = [{
                "rotation_request_id": request_id, "status": "completed",
                "started_at": clock[0] + 10, "completed_at": clock[0] + 70,
            }]
            return "completed"

    executor = ResumeExecutor()
    manager.executor = executor
    clock[0] += 61
    result = manager.tick()
    assert result["status"] == "ready"
    assert executor.calls == [request]
    assert state(manager)["manual_pending"] is None


def test_expired_unstarted_capture_reservation_releases_and_rotation_continues(setup):
    from contextlib import nullcontext

    _, clock, _, executor, make = setup
    manager = make()
    request = {
        "corner": "meriken", "state_file": "soren91_corner_manual.json",
        "request_id": "c61a6685-5808-4ae4-b2df-211f03157893",
        "selected_at": clock[0], "capture_profile": "rejected_png_v1",
        "capture_profile_expires_at": clock[0] + 60,
    }
    current = manager.load(clock[0])
    current.update(manual_pending=request, status="waiting", next_due_at=clock[0])
    current["history"].append({"corner": "meriken", "at": clock[0], "source": "manual-reservation"})
    manager.save(current)

    class Store:
        class Canonical:
            @staticmethod
            def load():
                return {"phase": "ready", "active": {"game": "nsnake"}}, False

        canonical = Canonical()

        @staticmethod
        def lock(*, exclusive=False):
            return nullcontext()

    adapter = manager.adapters["meriken"]
    adapter.states = []
    owner = SimpleNamespace(state_path=Path("soren91_corner_manual.json"), store=Store())
    adapter._manager_for_state_file = lambda name: owner if name == owner.state_path.name else None

    clock[0] += 61
    result = manager.tick()
    assert result["status"] == "ready"
    assert result["result"] == "completed"
    assert state(manager)["manual_pending"] is None
    assert executor.calls and "capture_profile" not in executor.calls[-1]
    assert state(manager)["last_result"]["status"] == "completed"


def test_expired_capture_profile_commits_exact_terminal_observation_without_dispatch(setup):
    _, clock, _, executor, make = setup
    manager = make()
    request_id = "19ff10c5-d9a2-4bb8-bc3f-45b375449f12"
    request = {
        "corner": "meriken", "state_file": "meriken_corner_manual.json",
        "request_id": request_id, "selected_at": clock[0],
        "capture_profile": "rejected_png_v1", "capture_profile_expires_at": clock[0] + 60,
    }
    current = manager.load(clock[0])
    current.update(manual_pending=request, status="waiting")
    manager.save(current)
    manager.adapters["meriken"].states = [{
        "rotation_request_id": request_id, "status": "completed",
        "started_at": clock[0] + 10, "completed_at": clock[0] + 70,
    }]

    clock[0] += 61
    result = manager.tick()
    assert result["status"] == "ready"
    assert executor.calls == []
    assert state(manager)["manual_pending"] is None


def test_nethack_legacy_state_is_visible_to_unified_rotation(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    config = replace(
        load_global(ROOT, ROOT / "config/docich.soren-live.toml"),
        state_dir=tmp_path,
    )
    manager = CornerRotationManager(config, seed="nethack-state")
    assert manager.adapters["nethack"].state_path.name == "nethack_corner.json"

    (tmp_path / "nethack_corner.json").write_text(
        json.dumps({"status": "active", "started_at": 100.0}),
        encoding="utf-8",
    )

    result = manager.tick()

    assert result["reason"] == "other-corner-needs-finish-or-recovery"


def test_terminal_failed_manual_paper_state_does_not_pin_rotation(tmp_path, monkeypatch):
    from docich import corner_terminal
    from docich.corner_adapters import RetiredCornerObserver

    config = load_global(tmp_path)
    config.config_path.parent.mkdir(parents=True, exist_ok=True)
    config.config_path.write_text('')
    config.state_dir.mkdir(parents=True, exist_ok=True)
    (config.state_dir / "paper_corner_manual.json").write_text(json.dumps({
        "status": "failed",
        "game": None,
        "previous_game": "sorengame",
        "completed_at": 100.0,
        "last_error": "restore failed after the view was already gone",
    }))

    class Canonical:
        def load(self):
            return ({"phase": "ready", "active": {"game": "sorengame"}}, False)

    class Store:
        canonical = Canonical()

    monkeypatch.setattr(corner_terminal, "GameSwitchStore", lambda _path: Store())
    observer = RetiredCornerObserver(
        config,
        {"id": "retired-paper", "adapter": "paper", "game": "paper-view"},
    )

    [state] = list(observer.observations())
    assert state["status"] == "completed"

    manager = CornerRotationManager(
        config,
        catalog=[Corner("retro", "game", "nsnake")],
        adapter_factory=Adapter,
        executor=Executor(),
    )
    observed = manager.load(1000.0)
    observed["known_corners"] = {
        "retired-paper": {"id": "retired-paper", "adapter": "paper", "game": "paper-view"}
    }
    assert manager._observe(observed, 1000.0) is False


@pytest.mark.parametrize("retired", [False, True])
@pytest.mark.parametrize("game_field", [{}, {"game": None}, {"game": "paper-view"}])
@pytest.mark.parametrize("case", [
    "restored", "mismatch", "draining", "failed", "missing", "corrupt",
    "recovery-required", "error-code", "no-completion", "no-previous",
    "idle-restored", "idle-missing",
])
def test_paper_terminal_contract_through_rotation_tick(tmp_path, monkeypatch, retired, game_field, case):
    from docich import corner_terminal
    from docich.corner_adapters import PaperCornerAdapter

    path = tmp_path / "config.toml"
    # A short explicit medium-tier gap: the t=100 completion is 900s behind the
    # tick clock, so the reflected post-completion wait (#7423) is already over
    # while the corner itself stays inside its rolling cooldown.
    path.write_text('[corner_rotation]\nenabled=true\nmedium_gap_minutes=5\n[paths]\nstate_dir="run"\n')
    g = load_global(tmp_path, path)
    g.state_dir.mkdir(parents=True)
    paper_state = dict(status="failed", previous_game="sorengame", completed_at=100,
                       recovery_required=False, **game_field)
    canonical = {"phase": "ready", "active": {"game": "sorengame"}}
    if case == "mismatch":
        canonical["active"]["game"] = "nsnake"
    elif case in {"draining", "failed"}:
        canonical["phase"] = case
    elif case == "recovery-required":
        paper_state["recovery_required"] = True
    elif case == "error-code":
        paper_state["last_error_code"] = "recovery_required"
    elif case == "no-completion":
        paper_state.pop("completed_at")
    elif case == "no-previous":
        paper_state.pop("previous_game")
        canonical = {"phase": "idle", "active": None}
    elif case in {"idle-restored", "idle-missing"}:
        paper_state["previous_game"] = None
        canonical = {"phase": "idle", "active": None}
    state_path = g.state_dir / "paper_corner_manual.json"
    original = json.dumps(paper_state)
    state_path.write_text(original)

    def load():
        if case == "corrupt":
            raise ValueError("unreadable canonical")
        return canonical, case in {"missing", "idle-missing"}

    monkeypatch.setattr(corner_terminal, "GameSwitchStore", lambda _: SimpleNamespace(canonical=SimpleNamespace(load=load)))
    paper = PaperCornerAdapter.__new__(PaperCornerAdapter)
    paper.g = g
    paper.corner = Corner("paper", "paper", "paper-view")
    paper.manager = SimpleNamespace(path=g.state_dir / "paper_corner.json")
    paper.eligible = lambda: True
    catalog = [Corner("nsnake", "game", "nsnake")]
    if not retired:
        catalog.append(paper.corner)
    executor = Executor()
    manager = CornerRotationManager(
        g, clock=lambda: 1000, catalog=catalog, executor=executor,
        adapter_factory=lambda g, c: paper if c.adapter == "paper" else Adapter(g, c),
    )
    result = manager.tick()
    if case in {"restored", "idle-restored"}:
        assert result["status"] == "ready"
        assert executor.calls[0]["corner"] == "nsnake"
    else:
        assert result["reason"] == "other-corner-needs-finish-or-recovery"
        assert not executor.calls
    if case in {"restored", "idle-restored"}:
        assert json.loads(state_path.read_text()) == {**paper_state, "status": "completed"}
        canonical.update(phase="ready", active={"game": "nsnake"})
        # A later game's display must not resurrect the settled failure.
        assert manager._observe(manager.load(1000), 1000) is False
    else:
        assert state_path.read_text() == original


def test_unstable_failed_manual_paper_state_still_blocks_rotation(tmp_path, monkeypatch):
    from docich import corner_terminal
    from docich.corner_adapters import RetiredCornerObserver

    config = load_global(tmp_path)
    config.config_path.parent.mkdir(parents=True, exist_ok=True)
    config.config_path.write_text('')
    config.state_dir.mkdir(parents=True, exist_ok=True)
    (config.state_dir / "paper_corner_manual.json").write_text(json.dumps({
        "status": "failed",
        "game": None,
        "previous_game": "sorengame",
        "completed_at": 100.0,
    }))

    class Canonical:
        def load(self):
            return ({"phase": "draining", "active": {"game": "sorengame"}}, False)

    class Store:
        canonical = Canonical()

    monkeypatch.setattr(corner_terminal, "GameSwitchStore", lambda _path: Store())
    observer = RetiredCornerObserver(
        config,
        {"id": "retired-paper", "adapter": "paper", "game": "paper-view"},
    )

    [state] = list(observer.observations())
    assert state["status"] == "failed"

    manager = CornerRotationManager(
        config,
        catalog=[Corner("retro", "game", "nsnake")],
        adapter_factory=Adapter,
        executor=Executor(),
    )
    observed = manager.load(1000.0)
    observed["known_corners"] = {
        "retired-paper": {"id": "retired-paper", "adapter": "paper", "game": "paper-view"}
    }
    assert manager._observe(observed, 1000.0) is True


def test_recovered_paper_owner_allows_real_coordinator_slot_dispatch(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import time
    from docich import corner_boundary, corner_terminal
    from docich.corner_adapters import CornerExecutionCoordinator, PaperCornerAdapter

    path = tmp_path / "config.toml"
    # The recovered completion is only seconds old; a tiny explicit gap keeps
    # the reflected post-completion wait (#7423) already elapsed while the
    # corner itself remains inside its rolling cooldown.
    path.write_text('[corner_rotation]\nenabled=true\nmedium_gap_minutes=0.05\n[paths]\nstate_dir="run"\n')
    g = load_global(tmp_path, path)
    g.state_dir.mkdir(parents=True)
    paper_path = g.state_dir / "paper_corner_manual.json"
    original = json.dumps({"status": "failed", "game": None, "previous_game": "sorengame",
                           "completed_at": time.time() - 10, "recovery_required": False})
    paper_path.write_text(original)
    registry = tmp_path / "tmp/state" / corner_boundary.REGISTRY_FILE
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"owner_state": str(paper_path)}))
    canonical = {"phase": "ready", "active": {"game": "sorengame"}}
    store = SimpleNamespace(
        canonical=SimpleNamespace(load=lambda: (canonical, False)),
        lock=lambda **_: nullcontext(),
    )
    monkeypatch.setattr(corner_terminal, "GameSwitchStore", lambda _: store)
    monkeypatch.setattr(corner_boundary, "resolve_soren_root", lambda _: tmp_path)
    calls = []
    paper = PaperCornerAdapter.__new__(PaperCornerAdapter)
    paper.g, paper.corner = g, Corner("paper", "paper", "paper-view")
    paper.manager = SimpleNamespace(path=g.state_dir / "paper_corner.json")
    paper.eligible = lambda: True
    game = Adapter(g, Corner("nsnake", "game", "nsnake", target_matches=1))
    game.manager = SimpleNamespace(store=store)
    game.state_path = g.state_dir / "retro_corner.json"
    def run(request):
        calls.append(request)
        canonical["active"]["game"] = "nsnake" if len(calls) == 1 else "sorengame"
        return "queued" if len(calls) == 1 else "completed"
    game.run = run
    executor = CornerExecutionCoordinator(g, clock=time.time, sleep=lambda _: None, wait_seconds=-1)
    manager = CornerRotationManager(g, catalog=[game.corner, paper.corner], executor=executor,
                                    adapter_factory=lambda _, c: paper if c.adapter == "paper" else game)
    assert manager.tick()["status"] == "waiting"
    # The next tick must replay the queued request even while nsnake is active.
    assert manager.tick()["status"] == "ready"
    assert len(calls) == 2
    assert calls[0]["request_id"] == calls[1]["request_id"]
    assert calls[0]["corner"] == "nsnake"
    assert json.loads(registry.read_text())["owner_state"] == str(game.state_path)
    assert json.loads(paper_path.read_text()) == {**json.loads(original), "status": "completed"}


def test_busy_terminal_reconciliation_does_not_release_next_corner(setup):
    _, _, _, executor, make = setup
    manager = make()
    manager.adapters['paper'].reconcile_terminal_failures = lambda: False
    assert manager.tick()['reason'] == 'other-corner-needs-finish-or-recovery'
    assert not executor.calls


def test_removed_corner_keeps_improvement_release_gate(setup):
    _, clock, catalog, executor, make = setup
    manager = make()
    manager.tick()
    (manager.g.state_dir / "retro_corner.json").write_text(
        json.dumps({
            "status": "completed",
            "game": "nsnake",
            "completed_at": clock[0],
            "improve_job": {"spawned": True},
        }),
        encoding="utf-8",
    )
    clock[0] += DAY
    remaining = [corner for corner in catalog if corner.id != "retro"]

    result = make(remaining).tick()

    assert result["reason"] == "other-corner-needs-finish-or-recovery"
    assert len(executor.calls) == 1


def test_removed_corner_releases_after_its_own_terminal_improvement_failure(setup):
    _, clock, catalog, executor, make = setup
    manager = make()
    manager.tick()
    state_dir = manager.g.state_dir
    (state_dir / "retro_corner.json").write_text(
        json.dumps({
            "status": "completed",
            "game": "nsnake",
            "completed_at": clock[0],
            "improve_job": {"spawned": True},
        }),
        encoding="utf-8",
    )
    (state_dir / "corner_improve_nsnake.json").write_text(
        json.dumps({"status": "failed", "started_at": clock[0] + 1, "completed_at": clock[0] + 2}),
        encoding="utf-8",
    )
    clock[0] += DAY
    remaining = [corner for corner in catalog if corner.id != "retro"]

    result = make(remaining).tick()

    assert result["status"] == "ready"
    assert len(executor.calls) == 2


def test_policy_rejected_improvement_releases_next_corner(setup):
    # NInvaders' policy gate ends an improvement as ``rejected`` with a
    # completed_at stamp. That is terminal evidence: keeping the gate closed
    # wedges the whole rotation (2026-11-15 production incident).
    _, clock, catalog, executor, make = setup
    manager = make()
    manager.tick()
    state_dir = manager.g.state_dir
    (state_dir / "retro_corner.json").write_text(
        json.dumps({
            "status": "completed",
            "game": "nsnake",
            "completed_at": clock[0],
            "improve_job": {"spawned": True},
        }),
        encoding="utf-8",
    )
    (state_dir / "corner_improve_nsnake.json").write_text(
        json.dumps({"status": "rejected", "reason_code": "policy-invalid",
                    "phase": "llm", "started_at": clock[0] + 1,
                    "completed_at": clock[0] + 2}),
        encoding="utf-8",
    )
    clock[0] += DAY
    remaining = [corner for corner in catalog if corner.id != "retro"]

    result = make(remaining).tick()

    assert result["status"] == "ready"
    assert len(executor.calls) == 2


def test_policy_rejection_older_than_corner_end_still_blocks(setup):
    # The timestamp contract still proves the record belongs to this run.
    _, clock, catalog, executor, make = setup
    manager = make()
    manager.tick()
    state_dir = manager.g.state_dir
    (state_dir / "retro_corner.json").write_text(
        json.dumps({
            "status": "completed",
            "game": "nsnake",
            "completed_at": clock[0],
            "improve_job": {"spawned": True},
        }),
        encoding="utf-8",
    )
    (state_dir / "corner_improve_nsnake.json").write_text(
        json.dumps({"status": "rejected", "started_at": clock[0] - 1,
                    "completed_at": clock[0] - 0.5}),
        encoding="utf-8",
    )
    clock[0] += DAY
    remaining = [corner for corner in catalog if corner.id != "retro"]

    result = make(remaining).tick()

    assert result["reason"] == "other-corner-needs-finish-or-recovery"
    assert len(executor.calls) == 1


def test_failed_owner_without_recover_hook_releases_after_stale_proof(setup):
    """A failed adapter row with no owner-only hook must not block forever."""
    _, clock, _, executor, make = setup
    manager = make()
    manager.save(manager.load(clock[0]))
    manager.adapters["retro"].states = [{
        "status": "failed",
        "rotation_request_id": "stale-request",
        "started_at": clock[0] - 10,
        "completed_at": clock[0],
    }]
    manager._slot_reusable = lambda *_: True

    clock[0] += 1
    assert manager.tick()["status"] == "waiting"  # first failed drive: stale=1

    clock[0] = max(clock[0] + 1, (state(manager).get("next_due_at") or 0) + 1)
    manager.tick()

    final = state(manager)
    assert final["released_requests"]["retro"]["request_id"] == "stale-request"
    assert len(executor.calls) == 1


def _wedge_improvement_wait(setup):
    """Reproduce the #4333 wedge: a blocked improvement keeps the wait."""
    _, clock, catalog, executor, make = setup
    manager = make()
    manager.tick()
    state_dir = manager.g.state_dir
    (state_dir / "retro_corner.json").write_text(
        json.dumps({
            "status": "completed",
            "game": "nsnake",
            "completed_at": clock[0],
            "improve_job": {"spawned": True},
        }),
        encoding="utf-8",
    )
    (state_dir / "corner_improve_nsnake.json").write_text(
        json.dumps({"status": "rejected", "started_at": clock[0] - 1,
                    "completed_at": clock[0] - 0.5}),
        encoding="utf-8",
    )
    clock[0] += DAY
    remaining = [corner for corner in catalog if corner.id != "retro"]
    manager = make(remaining)
    return manager, clock, remaining


def test_wait_reason_since_survives_ticks_and_restart(setup):
    # #4333: reason_since marks when the current wait reason first appeared so
    # projections can age one unchanged reason past next_due_at. It must also
    # survive a fresh manager (production runs one process per timer tick).
    g, clock, catalog, executor, make = setup
    full_setup = (g, clock, catalog, executor, make)
    manager, clock, remaining = _wedge_improvement_wait(full_setup)

    assert manager.tick()["reason"] == "other-corner-needs-finish-or-recovery"
    since = state(manager)["reason_since"]
    assert since == clock[0]

    clock[0] += 120
    assert manager.tick()["reason"] == "other-corner-needs-finish-or-recovery"
    assert state(manager)["reason_since"] == since

    # A new manager over the same ledger keeps the stamp for the same reason.
    clock[0] += 120
    restarted = make(remaining)
    assert restarted.tick()["reason"] == "other-corner-needs-finish-or-recovery"
    assert state(restarted)["reason_since"] == since


def test_wait_reason_since_restamps_on_reason_change(setup):
    g, clock, catalog, executor, make = setup
    manager = make()
    ledger = {"schema_version": 1}
    ledger["reason"] = "not-due"
    manager.save(ledger)
    first = ledger["reason_since"]
    assert first == clock[0]
    clock[0] += 60
    manager.save(ledger)
    assert ledger["reason_since"] == first
    ledger["reason"] = "no-enabled-corner"
    manager.save(ledger)
    assert ledger["reason_since"] == clock[0]
    ledger["reason"] = None
    manager.save(ledger)
    assert ledger["reason_since"] is None


def test_overdue_wait_flags_the_wedged_reason(setup):
    from docich.corner_rotation import overdue_wait, OVERDUE_WAIT_WARN_S

    manager, clock, _remaining = _wedge_improvement_wait(setup)
    manager.tick()
    ledger = state(manager)
    assert ledger["status"] == "waiting"
    assert ledger["next_due_at"] < clock[0] - OVERDUE_WAIT_WARN_S
    # Inside the warn bound the reason is ambiguous with a healthy drain.
    assert overdue_wait(ledger, clock[0] + OVERDUE_WAIT_WARN_S - 1) is None
    probe = overdue_wait(ledger, clock[0] + OVERDUE_WAIT_WARN_S)
    assert probe["reason_age_sec"] == OVERDUE_WAIT_WARN_S
    assert probe["overdue_sec"] >= OVERDUE_WAIT_WARN_S


def test_overdue_wait_uses_bounded_prediction_thresholds():
    from docich.corner_rotation import (
        overdue_wait,
        PREDICTION_HANDOFF_OVERDUE_WARN_S,
        PREDICTION_HOLD_OVERDUE_WARN_S,
    )

    now = 100000.0

    def ledger(reason, age):
        return {
            "status": "waiting",
            "reason": reason,
            "next_due_at": now - age,
            "reason_since": now - age,
        }

    # A 24-minute prediction hold is inside the designed 90-180 minute bound.
    assert overdue_wait(ledger("prediction-hold", 24 * 60), now) is None
    edge = PREDICTION_HOLD_OVERDUE_WARN_S - 1
    assert overdue_wait(ledger("prediction-hold", edge), now) is None
    probe = overdue_wait(ledger("prediction-hold", PREDICTION_HOLD_OVERDUE_WARN_S), now)
    assert probe["reason_age_sec"] == int(PREDICTION_HOLD_OVERDUE_WARN_S)

    # The post-corner handoff is shorter, but still bounded beyond ten minutes.
    assert overdue_wait(ledger("prediction-handoff", 20 * 60), now) is None
    probe = overdue_wait(ledger("prediction-handoff", PREDICTION_HANDOFF_OVERDUE_WARN_S), now)
    assert probe["reason_age_sec"] == int(PREDICTION_HANDOFF_OVERDUE_WARN_S)


def test_overdue_wait_requires_both_due_and_unchanged_reason():
    from docich.corner_rotation import overdue_wait, OVERDUE_WAIT_WARN_S

    now = 100000.0
    base = {"status": "waiting", "reason": "all-corners-cooling-down"}
    # An old reason alone is not overdue while next_due_at is barely past.
    assert overdue_wait({**base, "next_due_at": now - OVERDUE_WAIT_WARN_S + 1,
                         "reason_since": now - 3600}, now) is None
    # Past due but the reason just changed.
    assert overdue_wait({**base, "next_due_at": now - 3600,
                         "reason_since": now - OVERDUE_WAIT_WARN_S + 1}, now) is None
    probe = overdue_wait({**base, "next_due_at": now - 3600,
                          "reason_since": now - 3600}, now)
    assert probe == {"overdue_sec": 3600, "reason_age_sec": 3600}
    # A pre-upgrade ledger without reason_since cannot prove continuity.
    assert overdue_wait({**base, "next_due_at": now - 3600}, now) is None
    # Only a waiting ledger with a reason is a wedge candidate.
    assert overdue_wait({"status": "ready", "next_due_at": 0}, now) is None
    assert overdue_wait({"status": "waiting", "next_due_at": 0,
                         "reason_since": 0}, now) is None


def test_initial_migration_observes_removed_legacy_corner(setup):
    g, clock, catalog, executor, make = setup
    state_dir = Path(g.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "retro_corner.json").write_text(json.dumps({
        "schema_version": 1,
        "status": "completed",
        "game": "nsnake",
        "completed_at": clock[0],
        "improve_job": {"spawned": True},
    }))
    remaining = [corner for corner in catalog if corner.id != "retro"]

    result = make(remaining).tick()

    assert result["reason"] == "other-corner-needs-finish-or-recovery"
    assert not executor.calls


@pytest.mark.parametrize("entry", [
    'id="paper",adapter="paper",game="paper-view",live_eligible=true',
    'id="paper",adapter="paper",game="paper-view",enabled="yes"',
    'id="x",adapter="unknown",game="x"',
])
def test_catalog_rejects_unsafe_or_unknown_entries(tmp_path, entry):
    path = tmp_path / "config.toml"
    path.write_text('[corner_rotation]\nenabled=true\ncorners=[{' + entry + '}]')
    with pytest.raises(CornerCatalogError):
        load_catalog(load_global(tmp_path, path))


@pytest.mark.parametrize("entry", [
    'id="paper",adapter="paper",game="paper-view",duration_class="tiny"',
    'id="paper",adapter="paper",game="paper-view",duration_class=15',
])
def test_catalog_rejects_unknown_duration_class(tmp_path, entry):
    path = tmp_path / "config.toml"
    path.write_text('[corner_rotation]\nenabled=true\ncorners=[{' + entry + '}]')
    with pytest.raises(CornerCatalogError):
        load_catalog(load_global(tmp_path, path))


@pytest.mark.parametrize("key", ["short_gap_minutes", "medium_gap_minutes", "long_gap_minutes"])
def test_rotation_config_rejects_invalid_duration_gap(tmp_path, key):
    path = tmp_path / "config.toml"
    path.write_text(f'[corner_rotation]\nenabled=true\n{key}=0\n')
    with pytest.raises(CornerCatalogError):
        load_catalog(load_global(tmp_path, path))


def test_completed_short_corner_uses_end_to_start_gap(setup):
    _, clock, catalog, executor, make = setup
    short = replace(catalog[0], duration_class="short")
    original_execute = executor.execute
    def slow_execute(adapter, request):
        adapter.states = [{
            "status": "completed", "rotation_request_id": request["request_id"],
            "started_at": clock[0], "completed_at": clock[0] + 500,
        }]
        clock[0] += 600
        return original_execute(adapter, request)
    executor.execute = slow_execute

    start = clock[0]
    manager = make([short])
    manager.configured_interval = 1800
    assert manager.tick()["status"] == "ready"
    finished = start + 600
    corner_finished = start + 500
    assert clock[0] == finished
    assert state(manager)["next_due_at"] == corner_finished + 900

    clock[0] = corner_finished + 899
    manager = make([short])
    manager.configured_interval = 1800
    assert manager.tick()["reason"] == "not-due"
    assert state(manager)["next_due_at"] == corner_finished + 900


def test_reconciled_completion_uses_completion_time_gap(setup):
    _, clock, catalog, _executor, make = setup
    short = replace(catalog[0], duration_class="short")
    manager = make([short])
    manager.configured_interval = 1800
    started = clock[0] - 1200
    completed = clock[0] - 30
    request_id = "00000000-0000-4000-8000-000000000001"
    ledger = manager.load(clock[0])
    manager.adapters[short.id].states = [{
        "status": "completed", "rotation_request_id": request_id,
        "started_at": started, "completed_at": completed,
    }]

    outcome = manager._resolve_reservation(
        ledger,
        {"corner": short.id, "request_id": request_id},
        clock[0], manual=False,
    )

    assert outcome["status"] == "ready"
    assert ledger["next_due_at"] == completed + 900


def test_pause_marker_changes_N_without_forgetting_history(setup):
    g, clock, _, executor, make = setup
    make().tick()
    selected = executor.calls[0]["corner"]
    paused = g.state_dir / "corners" / f"{selected}.paused"
    paused.parent.mkdir()
    paused.touch()
    clock[0] += DAY / 2
    manager = make()
    manager.tick()
    assert state(manager)["interval_seconds"] == DAY / 2
    paused.unlink()
    assert any(r["corner"] == selected for r in state(make())["history"])


def test_interval_rolling_exclusion_restart_and_no_registration_bias(setup):
    _, clock, catalog, executor, make = setup
    for index in range(3):
        manager = make(list(reversed(catalog)) if index % 2 else catalog)
        assert manager.tick()["status"] == "ready"
        saved = state(manager)
        assert saved["interval_seconds"] == DAY / 3
        assert saved["next_due_at"] == clock[0] + DAY / 3
        clock[0] += DAY / 3
    assert len({call["corner"] for call in executor.calls}) == 3
    # Exactly 24h after first run is eligible again.
    make().tick()
    assert executor.calls[3]["corner"] == executor.calls[0]["corner"]


def test_disabled_paused_unavailable_do_not_inflate_denominator(setup):
    _, _, catalog, executor, make = setup
    manager = make([replace(catalog[0], enabled=False), replace(catalog[1], paused=True), catalog[2]])
    assert manager.tick()["corner"] == "meriken"
    assert state(manager)["interval_seconds"] == DAY
    assert len(executor.calls) == 1


def test_unavailable_and_empty_candidates_restart_with_least_cooled(setup):
    _, clock, _, executor, make = setup
    manager = make()
    for adapter in manager.adapters.values():
        adapter.available = False
    assert manager.tick()["reason"] == "no-enabled-corner"
    assert not executor.calls
    saved = state(manager)
    saved["history"] = [dict(corner=c, at=clock[0], source="manual") for c in manager.adapters]
    manager.save(saved)
    # Every eligible corner is cooling, but the rotation no longer idles: the
    # least-cooled corner takes the next slot. All uses tie here, so the
    # stable corner-id tie-break applies.
    restarted = make().tick()
    assert restarted["status"] == "ready"
    assert restarted["corner"] == "meriken"
    assert len(executor.calls) == 1
    # The interval anchor still prevents a duplicate in the same slot.
    assert make().tick()["reason"] == "not-due"
    assert len(executor.calls) == 1


def test_all_cooling_corners_restart_with_the_least_cooled_corner(setup):
    g, clock, catalog, executor, make = setup
    manager = make()
    now = clock[0]
    manager.save({
        "schema_version": 1,
        "seed": "test-seed",
        "slot": 4,
        "last_seen_at": now - 1,
        "last_slot_at": now - 2 * DAY,
        "next_due_at": now - 60,
        "interval_seconds": DAY / len(catalog),
        "history": [
            {"corner": corner.id, "at": now - 3600, "source": "test"}
            for corner in catalog
        ],
        "pending": None,
        "status": "waiting",
        "known_corners": {},
    })

    result = manager.tick()

    assert result["status"] == "ready"
    assert result["corner"] == "meriken"
    assert state(manager)["next_due_at"] == now + DAY / len(catalog)
    assert len(executor.calls) == 1
    assert executor.calls[0]["cooldown_exempt"] is True


def test_queue_replay_preserves_identity_across_restart_and_catalog_change(setup):
    _, clock, catalog, executor, make = setup
    executor.result = "queued"
    manager = make()
    assert manager.tick()["status"] == "waiting"
    first = executor.calls[0]
    clock[0] += 60
    # Disabling after dispatch must still allow this execution's safe restore.
    manager = make([replace(c, enabled=False) for c in catalog])
    manager.adapters[first["corner"]].states = [{"status": "starting", "rotation_request_id": first["request_id"]}]
    executor.result = "completed"
    assert manager.tick()["status"] == "ready"
    assert executor.calls[1]["request_id"] == first["request_id"]
    assert executor.calls[1]["corner"] == first["corner"]
    assert state(manager)["history"][-1]["at"] == clock[0]


def test_slot_miss_coalesces_and_does_not_catch_up_in_burst(setup):
    _, clock, _, executor, make = setup
    make().tick()
    clock[0] += 20 * 3600
    manager = make()
    manager.tick()
    assert len(executor.calls) == 2
    assert state(manager)["next_due_at"] == clock[0] + DAY / 3
    assert manager.tick()["reason"] == "not-due"


def test_clock_regression_and_large_forward_jump_quarantine(setup):
    _, clock, _, executor, make = setup
    make().tick()
    clock[0] -= 1
    assert make().tick()["reason"] == "clock-regressed"
    clock[0] += 2 * DAY
    assert make().tick()["reason"] == "clock-gap-quarantine"
    clock[0] += DAY - 1
    assert make().tick()["reason"] == "clock-gap-quarantine"
    clock[0] += 1
    assert make().tick()["status"] == "ready"
    assert len(executor.calls) == 2


def _parked_slot(make, clock, *, hb_age=10.0, hb_corner=None, hb_request=None,
                 status='running'):
    """A rotation that was parked in a long corner when its process restarted."""
    manager = make()
    ledger = manager.load(clock[0])
    request_id = 'a5bc4982-7a86-46c9-bc82-37ab6413139f'
    ledger.update(status=status, reason=None,
                  last_seen_at=clock[0] - 25 * 3600,
                  pending={'corner': 'retro', 'phase': 'dispatched',
                           'selected_at': clock[0] - 26 * 3600,
                           'request_id': request_id, 'resume_latest': True})
    manager.save(ledger)
    manager.heartbeat_path.write_text(json.dumps({
        'schema': 1, 'corner': hb_corner or 'retro',
        'request_id': hb_request or request_id,
        'pid': 1, 'at': clock[0] - hb_age,
    }))
    return manager


def test_parked_slot_heartbeat_skips_clock_gap_quarantine(setup):
    _, clock, _, executor, make = setup
    manager = _parked_slot(make, clock)
    assert manager.tick()['status'] == 'ready'
    assert 'clock_hold_until' not in state(manager)
    assert executor.calls and executor.calls[0] == {
        'corner': 'retro', 'phase': 'dispatched',
        'selected_at': clock[0] - 26 * 3600,
        'request_id': 'a5bc4982-7a86-46c9-bc82-37ab6413139f',
        'resume_latest': True}


def test_stale_slot_heartbeat_still_quarantines(setup):
    _, clock, _, executor, make = setup
    manager = _parked_slot(make, clock, hb_age=HEARTBEAT_FRESH_S + 1)
    assert manager.tick()['reason'] == 'clock-gap-quarantine'
    assert state(manager)['clock_hold_until'] == clock[0] + DAY
    assert executor.calls == []


@pytest.mark.parametrize('kwargs', [
    {'hb_request': '7b489899-51fa-5cd1-a9ce-49ee5f8b1414'},
    {'hb_corner': 'paper'},
    {'status': 'waiting'},
])
def test_foreign_or_inactive_heartbeat_does_not_skip_quarantine(setup, kwargs):
    _, clock, _, executor, make = setup
    manager = _parked_slot(make, clock, **kwargs)
    assert manager.tick()['reason'] == 'clock-gap-quarantine'
    assert state(manager)['clock_hold_until'] == clock[0] + DAY
    assert executor.calls == []


def test_slot_writes_and_clears_its_heartbeat_while_executing(setup):
    _, _, _, _, make = setup
    manager = make()
    seen = {}

    class HeartbeatExecutor:
        def execute(self, adapter, request):
            seen['exists'] = manager.heartbeat_path.exists()
            seen['data'] = json.loads(manager.heartbeat_path.read_text())
            seen['request'] = request
            return 'completed'

    manager.executor = HeartbeatExecutor()
    manager.tick()
    assert seen['exists'] is True
    assert seen['data']['request_id'] == seen['request']['request_id']
    assert seen['data']['corner'] == seen['request']['corner']
    assert manager.heartbeat_path.exists() is False


def test_slot_running_past_quarantine_window_does_not_quarantine(setup):
    """A slot that owned the lock >24h is busy, not downtime."""
    _, clock, _, _, make = setup
    manager = make()

    class SlowExecutor:
        def execute(self, adapter, request):
            clock[0] += 30 * 3600
            return "completed"

    manager.executor = SlowExecutor()
    assert manager.tick()["status"] == "ready"
    result = make().tick()
    assert result.get("reason") != "clock-gap-quarantine"
    assert "clock_hold_until" not in state(make())


def test_long_slot_queued_retry_resumes_without_quarantine(setup):
    """A >24h slot ending queued keeps its pending resume, not a hold."""
    _, clock, _, executor, make = setup
    manager = make()
    executor.result = "queued"

    class SlowExecutor:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, adapter, request):
            clock[0] += 30 * 3600
            return self.inner.execute(adapter, request)

    manager.executor = SlowExecutor(executor)
    assert manager.tick()["status"] == "waiting"
    first = executor.calls[0]
    executor.result = "completed"
    result = make().tick()
    assert result.get("reason") != "clock-gap-quarantine"
    assert executor.calls[1]["request_id"] == first["request_id"]
    assert "clock_hold_until" not in state(make())


def test_resolved_long_slot_ledger_activity_skips_quarantine(setup):
    """Fresh ledger rows prove life even when last_seen_at stayed stale."""
    _, clock, _, executor, make = setup
    manager = make()
    ledger = manager.load(clock[0])
    ledger.update(
        status="ready", reason=None,
        last_seen_at=clock[0] - 30 * 3600,
        last_slot_at=clock[0] - 30 * 3600,
        last_result={"corner": "retro", "request_id": "req-1",
                     "status": "completed", "at": clock[0] - DAY / 3},
        history=[{"corner": "retro", "at": clock[0] - DAY / 3,
                  "source": "completion"}],
        next_due_at=clock[0] - 3500,
    )
    manager.save(ledger)
    result = manager.tick()
    assert result.get("reason") != "clock-gap-quarantine"
    assert "clock_hold_until" not in state(manager)
    assert executor.calls


def _quarantined_manual(make, clock, *, corner='hanjuku-hero', hold=DAY,
                       status='waiting', reason='clock-gap-quarantine', queued=True):
    manager = make()
    ledger = manager.load(clock[0])
    ledger.update(status=status, reason=reason,
                  clock_hold_until=clock[0] + hold)
    if queued:
        ledger['queued_manual'] = {
            'corner': corner, 'selected_at': clock[0],
            'request_id': '00000000-0000-0000-0000-000000000000'}
    manager.save(ledger)
    return manager


def test_clear_manual_clock_quarantine_removes_only_the_hold(setup):
    _, clock, _, executor, make = setup
    manager = _quarantined_manual(make, clock)
    before = state(manager)
    result = manager.clear_manual_clock_quarantine()
    assert result == {'status': 'cleared', 'corner': 'hanjuku-hero'}
    after = state(manager)
    assert 'clock_hold_until' not in after
    assert after['status'] == 'waiting' and after['reason'] == 'manual-clock-hold-cleared'
    assert after['queued_manual'] == before['queued_manual']
    assert executor.calls == []
    assert manager.clear_manual_clock_quarantine() == {'status': 'not_quarantined'}


@pytest.mark.parametrize('mutate,expected', [
    ({'reason': 'other'}, 'not_quarantined'),
    ({'status': 'recovery_required'}, 'recovery_required'),
    ({'hold': 0}, 'not_held'),
    ({'corner': 'nsnake'}, 'not_queued'),
    ({'queued': False}, 'not_queued'),
])
def test_clear_manual_clock_quarantine_fails_closed(setup, mutate, expected):
    _, clock, _, _, make = setup
    manager = _quarantined_manual(make, clock, **mutate)
    assert manager.clear_manual_clock_quarantine() == {'status': expected}
    assert 'clock_hold_until' in state(manager) or expected in (
        'recovery_required', 'not_quarantined')


def test_clear_manual_clock_quarantine_refuses_a_regressed_clock(setup):
    _, clock, _, _, make = setup
    manager = _quarantined_manual(make, clock)
    ledger = manager.load(clock[0])
    ledger['last_seen_at'] = clock[0] + 1
    manager.save(ledger)
    assert manager.clear_manual_clock_quarantine() == {'status': 'clock_regressed'}
    assert state(manager)['clock_hold_until'] == clock[0] + DAY


def test_clear_manual_clock_quarantine_is_busy_while_the_lock_is_held(setup):
    _, clock, _, _, make = setup
    _quarantined_manual(make, clock)
    owner = make()
    with owner.locked() as acquired:
        assert acquired
        assert make().clear_manual_clock_quarantine() == {'status': 'busy'}
    assert state(make())['clock_hold_until'] == clock[0] + DAY


def test_manual_running_blocks_and_completed_usage_imports_cooldown(setup):
    _, clock, _, executor, make = setup
    manager = make()
    manager.adapters["paper"].states = [{"status": "active", "started_at": clock[0]}]
    assert manager.tick()["reason"] == "other-corner-needs-finish-or-recovery"
    manager.adapters["paper"].states[0].update(status="completed", completed_at=clock[0])
    # #7423: the imported completion re-anchors the interval wait on its actual
    # end, so the next corner is not due until the medium-tier gap has elapsed.
    assert manager.tick()["reason"] == "not-due"
    assert not executor.calls
    clock[0] += DAY // 3 + 1
    manager.tick()
    assert executor.calls[0]["corner"] != "paper"


@pytest.mark.parametrize("status", ["failed", "restoring", "recovery_required", "starting"])
def test_unowned_execution_blocks_even_if_file_lock_is_free(setup, status):
    _, clock, _, executor, make = setup
    manager = make()
    manager.adapters["meriken"].states = [{"status": status, "started_at": clock[0]}]
    assert manager.tick()["status"] == "waiting"
    assert not executor.calls


def test_failure_does_not_drop_reserved_request_or_expose_exception(setup):
    _, _, _, executor, make = setup
    executor.result = RuntimeError("sensitive provider output")
    manager = make()
    with pytest.raises(RuntimeError):
        manager.tick()
    assert state(manager)["pending"]["request_id"] == executor.calls[0]["request_id"]
    assert "sensitive" not in manager.path.read_text()
    executor.result = "completed"
    assert make().tick()["status"] == "recovery_required"
    assert len(executor.calls) == 1


def test_running_state_without_request_owner_fails_closed(setup):
    _, clock, _, executor, make = setup
    manager = make()
    saved = manager.load(clock[0])
    saved["status"] = "running"
    manager.save(saved)

    with pytest.raises(RotationError, match="missing request owner"):
        manager.tick()
    assert not executor.calls


def test_corrupt_state_never_becomes_fresh_schedule(setup):
    _, _, _, executor, make = setup
    manager = make()
    manager.path.parent.mkdir(parents=True)
    manager.path.write_text('{"schema_version":99}')
    with pytest.raises(RotationError):
        manager.tick()
    assert not executor.calls


def test_missing_ledger_with_existing_rotation_execution_is_not_migrated(setup):
    _, clock, _, executor, make = setup
    manager = make()
    manager.adapters["paper"].states = [{"status": "completed", "rotation_request_id": "existing"}]
    with pytest.raises(RotationError, match="ledger missing"):
        manager.tick()
    assert not executor.calls


def test_migrate_history_and_reject_pending_legacy(setup):
    g, clock, _, executor, make = setup
    g.state_dir.mkdir(parents=True)
    legacy = g.state_dir / "retro_corner.json"
    history = [{"game": "nsnake", "selected_at": clock[0]}]
    legacy.write_text(json.dumps({"schema_version": 1, "status": "completed", "rotation": {"selection_history": history}}))
    manager = make()
    manager.tick()
    assert executor.calls[0]["corner"] != "retro"
    assert any(r["corner"] == "retro" for r in state(manager)["history"])


def test_seeded_order_is_independent_of_catalog_order(setup):
    _, clock, catalog, executor, make = setup
    manager = make()
    one = manager.load(clock[0])
    manager.tick()
    first = executor.calls[0]["corner"]
    manager.save(one)
    make(list(reversed(catalog))).tick()
    assert executor.calls[1]["corner"] == first


def test_single_flight_does_not_start_second_adapter(setup):
    _, _, _, executor, make = setup
    manager = make()
    with manager.locked():
        assert make().tick()["reason"] == "already-running"
    assert not executor.calls


def test_disabled_reserved_but_not_started_corner_stays_queued(setup):
    _, _, catalog, executor, make = setup
    executor.result = "queued"  # program lock wait, before adapter state exists
    make().tick()
    assert make([replace(c, enabled=False) for c in catalog]).tick()["reason"] == "selected-corner-disabled-or-paused"
    assert len(executor.calls) == 1


def test_late_actual_start_reanchors_next_slot(setup):
    _, clock, _, executor, make = setup
    executor.result = "queued"
    make().tick()
    first = executor.calls[0]
    clock[0] += 3600
    manager = make()
    manager.adapters[first["corner"]].states = [{"status": "active", "rotation_request_id": first["request_id"],
                                                "started_at": clock[0]}]
    executor.result = "completed"
    manager.tick()
    assert state(manager)["next_due_at"] == clock[0] + DAY / 3


def test_manual_run_does_not_shrink_the_active_round_interval(setup, monkeypatch):
    from docich import corner_rotation

    g, clock, catalog, _executor, make = setup
    initial = make()
    initial.tick()
    generated_interval = DAY / len(catalog)
    assert state(initial)["interval_seconds"] == generated_interval

    expanded = make(catalog + [Corner("weather", "weather", "weather-view")])
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: expanded)
    owner = SimpleNamespace(
        path=g.state_dir / "paper_corner_manual.json",
        run_rotation=lambda _request_id: "completed",
    )
    clock[0] += 10

    assert corner_rotation.run_manual(g, owner, ["paper-view"]) == "completed"

    saved = state(expanded)
    assert saved["interval_seconds"] == generated_interval
    assert saved["next_due_at"] == clock[0] + generated_interval


def test_manual_pending_dispatch_tolerates_a_dynamic_interval_without_eligible(setup):
    _g, clock, catalog, executor, make = setup
    manual_only = replace(catalog[0], manual_only=True)
    manager = make([manual_only,
                    replace(catalog[1], enabled=False), replace(catalog[2], enabled=False)])
    now = clock[0]
    ledger = manager.load(now)
    ledger["pending"] = {
        "corner": manual_only.id,
        "phase": "selected",
        "selected_at": now,
        "request_id": "0a774e68-0458-4f63-9a5f-b9ad2f2cf91d",
        "source": "manual",
    }
    ledger["interval_seconds"] = None
    manager.save(ledger)

    # With every automatic corner ineligible a dynamic 24h/N config has no
    # cadence to anchor; the transient dispatch fallback must not crash the
    # tick on the missing interval.
    outcome = manager.tick()

    assert outcome["status"] == "ready"
    assert executor.calls[0]["corner"] == manual_only.id


def test_stale_reuse_after_selection_does_not_wait_forever(setup):
    _g, clock, _catalog, executor, make = setup
    manager = make()
    manager.cooldown_seconds = 3600
    now = clock[0]
    saved = manager.load(now)
    saved["pending"] = {
        "corner": "paper",
        "phase": "selected",
        "selected_at": now - 10800,
        "request_id": "0a774e68-0458-4f63-9a5f-b9ad2f2cf91d",
        "cooldown_exempt": False,
    }
    saved["history"] = [
        {"corner": "paper", "at": now - 7200, "source": "manual-completion"},
    ]
    saved["status"] = "waiting"
    manager.save(saved)

    outcome = manager.tick()

    assert outcome["status"] == "ready"
    assert executor.calls[0]["corner"] == "paper"


@pytest.mark.parametrize("cooldown_exempt", [False, True])
def test_recent_reuse_after_selection_waits_for_cooldown(setup, cooldown_exempt):
    _g, clock, _catalog, executor, make = setup
    manager = make()
    manager.cooldown_seconds = 3600
    now = clock[0]
    saved = manager.load(now)
    saved["pending"] = {
        "corner": "paper",
        "phase": "selected",
        "selected_at": now - 900,
        "request_id": "0a774e68-0458-4f63-9a5f-b9ad2f2cf91d",
        "cooldown_exempt": cooldown_exempt,
    }
    saved["history"] = [
        {"corner": "paper", "at": now - 300, "source": "manual-completion"},
    ]
    saved["status"] = "waiting"
    manager.save(saved)

    outcome = manager.tick()

    assert outcome["reason"] == "selected-corner-cooling-down"
    assert executor.calls == []


def test_manual_queue_replay_uses_same_durable_request(setup, monkeypatch):
    from docich import corner_rotation
    g, _, _, executor, make = setup
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: make())
    manager = SimpleNamespace(path=g.state_dir / "paper_corner_manual.json")
    executor.result = "queued"
    assert corner_rotation.run_manual(g, manager, ["paper-view"]) == "queued"
    first = executor.calls[0]["request_id"]
    assert make().tick()["reason"] == "manual-request-needs-resume-or-recovery"
    executor.result = "completed"
    assert corner_rotation.run_manual(g, manager, ["paper-view"]) == "completed"
    assert executor.calls[1]["request_id"] == first
    assert state(make()).get("manual_pending") is None


@pytest.mark.parametrize("proven_rollback", [True, False])
def test_manual_failed_start_latches_only_without_exact_rollback_proof(
        setup, monkeypatch, proven_rollback):
    from docich import corner_rotation

    g, clock, _, executor, make = setup
    rotation = make()
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: rotation)
    owner = SimpleNamespace(path=g.state_dir / "soren91_corner_manual.json")
    adapter = rotation.adapters["meriken"]

    def reconcile(request_id, *, state_file=None):
        assert state_file == "soren91_corner_manual.json"
        if not proven_rollback:
            return False
        assert request_id == state(rotation)["manual_pending"]["request_id"]
        adapter.states = [{
            "status": "interrupted",
            "rotation_request_id": request_id,
            "started_at": clock[0] - 10,
            "completed_at": clock[0],
        }]
        return True

    adapter.reconcile_failed_start = reconcile

    def fail_dispatch(_adapter, request):
        adapter.states = [{
            "status": "failed",
            "rotation_request_id": request["request_id"],
            "started_at": clock[0] - 10,
            "completed_at": clock[0],
        }]
        raise RuntimeError("launch failed: private diagnostic text")

    executor.execute = fail_dispatch
    with pytest.raises(RuntimeError, match="launch failed"):
        corner_rotation.run_manual(g, owner, ["soren91"])

    final = state(rotation)
    assert "private diagnostic text" not in rotation.path.read_text()
    if proven_rollback:
        assert final["status"] == "ready"
        assert final["manual_pending"] is None
        assert final["last_result"]["status"] == "interrupted"
        assert any(row["corner"] == "meriken" and row["source"] == "manual-reservation"
                   for row in final["history"])
    else:
        assert final["status"] == "recovery_required"
        assert final["manual_pending"]["corner"] == "meriken"


def _fail_manual_start(setup, monkeypatch):
    """Drive a manual start into ``manual-execution-unverified``."""
    from docich import corner_rotation

    g, clock, _, executor, make = setup
    rotation = make()
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: rotation)
    owner = SimpleNamespace(path=g.state_dir / "soren91_corner_manual.json")
    adapter = rotation.adapters["meriken"]
    adapter.reconcile_failed_start = lambda request_id, **_: False

    def fail_dispatch(*_args):
        raise CornerExecutionError("launch failed")

    executor.execute = fail_dispatch
    with pytest.raises(CornerExecutionError, match="launch failed"):
        corner_rotation.run_manual(g, owner, ["soren91"])
    assert state(rotation)["status"] == "recovery_required"
    return clock, executor, rotation


def test_tick_releases_failed_manual_start_once_slot_is_proven_free(setup, monkeypatch):
    """A failed manual start must not stop the rotation until an operator acts."""
    clock, executor, rotation = _fail_manual_start(setup, monkeypatch)
    latched = state(rotation)
    request_id = latched["manual_pending"]["request_id"]
    rotation._slot_reusable = lambda *_: True
    rotation._leftover_corner_game = lambda *_: False
    clock[0] = max(clock[0] + 60, (latched.get("next_due_at") or 0) + 1)

    def next_corner(_adapter, request):
        executor.calls.append(dict(request))
        return "completed"

    executor.execute = next_corner
    calls = len(executor.calls)

    rotation.tick()

    final = state(rotation)
    assert final["status"] in {"ready", "running", "waiting"}
    assert final.get("manual_pending") is None
    row = final["failed_corners"][-1]
    assert row["corner"] == "meriken"
    assert row["request_id"] == request_id
    assert row["resolution"] == "released-unverified"
    assert row["reason_code"] == "failed-corner-slot-released"
    assert row["error_kind"] == "execution-error"
    assert isinstance(row["at"], float)
    assert any(row["corner"] == "meriken" and row["source"] == "failure"
               for row in final["history"])
    # The release is followed by the normal schedule in the same tick.
    assert len(executor.calls) == calls + 1
    assert executor.calls[-1]["corner"] != "meriken"


def test_tick_keeps_failed_manual_start_latched_while_slot_is_unproven(setup, monkeypatch):
    clock, executor, rotation = _fail_manual_start(setup, monkeypatch)
    request_id = state(rotation)["manual_pending"]["request_id"]
    rotation._slot_reusable = lambda *_: False
    rotation._leftover_corner_game = lambda *_: False
    clock[0] += 60
    calls = len(executor.calls)

    outcome = rotation.tick()

    final = state(rotation)
    assert outcome["status"] == "recovery_required"
    assert final["manual_pending"]["request_id"] == request_id
    assert len(executor.calls) == calls
    assert sum(1 for row in final["failed_corners"] if row["request_id"] == request_id) == 1


class _PlaneStore:
    """Minimal canonical store used by the plane-recovery contract tests."""

    def __init__(self, phase):
        self.phase = phase
        self.recover_succeeds = False
        self.canonical = SimpleNamespace(load=lambda: ({"phase": self.phase}, False))

    def lock(self, exclusive=False):  # noqa: ARG002 - contract shape
        return contextlib.nullcontext()


def _attach_plane(manager, phase="failed"):
    store = _PlaneStore(phase)
    calls = []

    class Coordinator:
        def recover(self, *, timeout_s=None):
            calls.append(timeout_s)
            if store.recover_succeeds:
                store.phase = "ready"
            return SimpleNamespace(status="succeeded" if store.recover_succeeds else "failed")

    manager.adapters["meriken"].manager = SimpleNamespace(
        store=store, coordinator=Coordinator(),
    )
    return store, calls


def test_tick_runs_bounded_plane_recovery_and_releases_manual(setup, monkeypatch):
    clock, executor, rotation = _fail_manual_start(setup, monkeypatch)
    latched = state(rotation)
    store, calls = _attach_plane(rotation, "failed")
    store.recover_succeeds = True
    rotation._slot_reusable = lambda *_: store.phase == "ready"
    rotation._leftover_corner_game = lambda *_: False
    clock[0] = max(clock[0] + 60, (latched.get("next_due_at") or 0) + 1)

    def next_corner(_adapter, request):
        executor.calls.append(dict(request))
        return "completed"

    executor.execute = next_corner

    rotation.tick()

    final = state(rotation)
    assert calls and isinstance(calls[0], float)
    assert final.get("manual_pending") is None
    assert "auto_plane_recovery" not in final
    assert any(row["corner"] == "meriken" and row["source"] == "failure"
               for row in final["history"])


def test_plane_recovery_is_bounded_and_keeps_the_latch(setup, monkeypatch):
    clock, _executor, rotation = _fail_manual_start(setup, monkeypatch)
    _store, calls = _attach_plane(rotation, "failed")
    rotation._slot_reusable = lambda *_: False
    rotation._leftover_corner_game = lambda *_: False

    for delta in (0.0, 301.0, 901.0, 1801.0):
        clock[0] += delta
        rotation.tick()

    final = state(rotation)
    assert len(calls) == 3
    assert final["status"] == "recovery_required"
    assert final["manual_pending"]["corner"] == "meriken"
    assert final["auto_plane_recovery"]["attempts"] == 3
    assert final["auto_plane_recovery"]["exhausted_recorded"] is True


def test_plane_recovery_does_not_race_an_inflight_switch(setup, monkeypatch):
    clock, _executor, rotation = _fail_manual_start(setup, monkeypatch)
    _store, calls = _attach_plane(rotation, "draining")
    rotation._slot_reusable = lambda *_: False
    rotation._leftover_corner_game = lambda *_: False
    clock[0] += 60

    rotation.tick()

    final = state(rotation)
    assert calls == []
    assert final["status"] == "recovery_required"
    assert final["manual_pending"]["corner"] == "meriken"
    assert "auto_plane_recovery" not in final


def test_manual_wait_reason_changes_do_not_prove_a_new_execution_failure(setup, monkeypatch):
    """A queued manual retry keeps historical error_kind and its reservation.

    Reproduce the two reported diagnostic reasons without production execution:
    timer observation must not consume or launch the manual slot by itself.
    """
    from docich import corner_rotation
    g, clock, _, executor, make = setup
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: make())
    manager = SimpleNamespace(path=g.state_dir / "paper_corner_manual.json")
    executor.result = CornerExecutionError("synthetic failure")
    with pytest.raises(CornerExecutionError):
        corner_rotation.run_manual(g, manager, ["paper-view"])
    failed = state(make())
    assert failed["error_kind"] == "execution-error"
    make().recover()
    executor.result = "queued"
    clock[0] += 3 * 3600 + 38 * 60
    assert corner_rotation.run_manual(g, manager, ["paper-view"]) == "queued"
    queued = state(make())
    assert queued["reason"] == "manual-execution-pending"
    assert make().tick()["reason"] == "manual-request-needs-resume-or-recovery"
    held = state(make())
    for observed in (queued, held):
        assert observed["status"] == "waiting"
        assert observed["pending"] is None
        assert observed["manual_pending"] == failed["manual_pending"]
        assert observed["error_kind"] == "execution-error"
        assert observed["last_slot_at"] == failed["last_slot_at"]
        assert observed["slot"] == failed["slot"]
    assert len(executor.calls) == 2
    assert executor.calls[0]["request_id"] == executor.calls[1]["request_id"]


def test_stop_reaches_owner_when_scheduler_lock_is_busy(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from docich import corner_rotation

    class BusyRotation:
        @contextmanager
        def locked(self):
            yield False

    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _g: BusyRotation())
    manager = SimpleNamespace(path=tmp_path / "paper_corner.json")
    manager.path.write_text(json.dumps({"status": "active"}))
    assert corner_rotation.stop_manual(
        SimpleNamespace(state_dir=tmp_path),
        manager,
        lambda: "stopped",
        busy_callback=lambda: "owner-stopped",
    ) == "owner-stopped"


def test_stop_queues_durable_request_while_owner_is_starting(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from docich import corner_rotation

    class BusyRotation:
        @contextmanager
        def locked(self):
            yield False

    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _g: BusyRotation())
    manager = SimpleNamespace(path=tmp_path / "paper_corner.json")
    manager.path.write_text(json.dumps({"status": "starting"}))
    g = SimpleNamespace(state_dir=tmp_path)
    assert corner_rotation.stop_manual(
        g,
        manager,
        lambda: "stopped",
        busy_callback=lambda: "owner-stopped",
    ) == "queued"
    marker = tmp_path / "corner-stop-requests" / manager.path.name
    marker_state = json.loads(marker.read_text())
    assert marker_state["state_file"] == manager.path.name
    assert isinstance(marker_state["requested_at"], (int, float))


def test_terminal_state_file_sweeps_a_stale_durable_stop_request(setup):
    """A marker for an already-terminal state file must not stop the next run (#4226).

    #4226: the failed corner's wait loop never consumed the durable stop
    request, so `corner-stop-requests/retro_corner.json` survived its owner
    and would have instantly stopped the next run on the same file.
    """
    g, clock, _, _, make = setup
    state_dir = Path(g.state_dir)
    marker_dir = state_dir / "corner-stop-requests"
    marker_dir.mkdir(parents=True)
    names = ("retro_corner.json", "retro_corner_manual.json", "paper_corner.json",
             "soren91_corner.json", "nethack_corner.json")
    for name in names:
        (marker_dir / name).write_text(json.dumps(
            {"state_file": name, "requested_at": clock[0] - 60}))
    # Terminal targets lose their marker; a live or unproven owner keeps it.
    (state_dir / "retro_corner.json").write_text(json.dumps({"status": "failed"}))
    (state_dir / "retro_corner_manual.json").write_text(json.dumps({"status": "interrupted"}))
    (state_dir / "paper_corner.json").write_text(json.dumps({"status": "completed"}))
    (state_dir / "soren91_corner.json").write_text(json.dumps({"status": "active"}))
    (state_dir / "nethack_corner.json").write_text("not-json")

    manager = make()
    for adapter in manager.adapters.values():
        adapter.available = False
    assert manager.tick()["reason"] == "no-enabled-corner"

    assert not (marker_dir / "retro_corner.json").exists()
    assert not (marker_dir / "retro_corner_manual.json").exists()
    assert not (marker_dir / "paper_corner.json").exists()
    assert (marker_dir / "soren91_corner.json").exists()
    assert (marker_dir / "nethack_corner.json").exists()


def test_corrupt_marker_for_a_terminal_file_is_swept_by_name(setup):
    """A corrupt marker still names the state file it stops (#4226)."""
    g, clock, _, _, make = setup
    state_dir = Path(g.state_dir)
    marker_dir = state_dir / "corner-stop-requests"
    marker_dir.mkdir(parents=True)
    (marker_dir / "retro_corner.json").write_text("not-json")
    (state_dir / "retro_corner.json").write_text(json.dumps({"status": "failed"}))

    manager = make()
    for adapter in manager.adapters.values():
        adapter.available = False
    manager.tick()

    assert not (marker_dir / "retro_corner.json").exists()


def test_orphaned_auto_restore_record_is_swept_when_its_reservation_is_gone(setup):
    """A settled reservation leaves no stale replay budget behind (#4226).

    #4226: the released slot kept `auto_restore` with a past next_attempt_at,
    which diagnostics then showed as a still-queued restore retry.
    """
    g, clock, _, _, make = setup
    manager = make()
    assert manager.tick()["result"] == "completed"
    ledger = state(manager)
    ledger["auto_restore"] = {"request_id": ledger["last_result"]["request_id"],
                              "corner": ledger["last_result"]["corner"],
                              "attempts": 1, "next_attempt_at": clock[0] - 1,
                              "last_status": "queued"}
    manager.path.write_text(json.dumps(ledger))

    for adapter in manager.adapters.values():
        adapter.available = False
    manager.tick()

    assert "auto_restore" not in state(manager)


def test_auto_restore_record_is_kept_while_its_reservation_is_live(setup):
    """The replay budget survives while its own reservation is still latched (#4226)."""
    g, clock, _, executor, make = setup
    executor.result = "queued"
    manager = make()
    assert manager.tick()["result"] == "queued"
    ledger = state(manager)
    request_id = ledger["pending"]["request_id"]
    ledger["auto_restore"] = {"request_id": request_id,
                              "corner": ledger["pending"]["corner"],
                              "attempts": 1, "next_attempt_at": clock[0] + 3600,
                              "last_status": "queued"}
    manager.path.write_text(json.dumps(ledger))

    for adapter in manager.adapters.values():
        adapter.available = False
    manager.tick()

    assert state(manager)["auto_restore"]["request_id"] == request_id


def _policy_config(root, *, mode=None, cooldown_hours=None, interval_minutes=None):
    root.mkdir(parents=True, exist_ok=True)
    lines = ["[corner_rotation]", "enabled=true"]
    if mode is not None:
        lines.append(f'schedule_mode="{mode}"')
    if cooldown_hours is not None:
        lines.append(f"cooldown_hours={cooldown_hours}")
    if interval_minutes is not None:
        if isinstance(interval_minutes, str):
            rendered = f'"{interval_minutes}"'
        elif isinstance(interval_minutes, bool):
            rendered = "true" if interval_minutes else "false"
        else:
            rendered = interval_minutes
        lines.append(f"interval_minutes={rendered}")
    path = root / "config.toml"
    path.write_text("\n".join(lines) + '\n[paths]\nstate_dir="run"\n')
    return load_global(root, path)


def _policy_manager(g, clock, executor):
    catalog = [Corner("retro", "game", "nsnake"), Corner("paper", "paper", "paper-view"),
               Corner("meriken", "meriken", "soren91")]
    return CornerRotationManager(g, clock=lambda: clock[0], seed="queue-seed",
                                 catalog=catalog, adapter_factory=Adapter, executor=executor)


def test_queue_mode_dispatches_back_to_back_without_interval(tmp_path):
    g = _policy_config(tmp_path, mode="queue")
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)

    picks = [manager.tick()["corner"] for _ in range(3)]

    assert len(executor.calls) == 3
    assert len(set(picks)) == 3
    assert state(manager)["interval_seconds"] is None
    assert state(manager)["next_due_at"] == clock[0]


def test_interval_mode_restarts_least_cooled_before_24h_cooldown(tmp_path):
    """Once every eligible corner has run, the 24h cooldown yields to the
    exhausted rotation: the least-cooled corner takes the next interval slot
    (owner decision 2026-11-22)."""

    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)

    picks = []
    for _ in range(3):
        picks.append(manager.tick()["corner"])
        clock[0] += 3600

    # t+3h: the interval is due and all three are inside the default 24h
    # cooldown. The first pick has the shortest remaining cooldown.
    restarted = manager.tick()

    assert restarted["status"] == "ready"
    assert restarted["corner"] == picks[0]
    assert executor.calls[-1]["cooldown_exempt"] is True
    assert state(manager)["next_due_at"] == clock[0] + 3600
    rows = {row["corner"]: row for row in state(manager)["history"]}
    # The relaxed start is still a normal history row, so the next cooldown
    # restarts from this run.
    assert rows[picks[0]]["at"] == clock[0]
    assert rows[picks[0]]["source"] == "completion"


def test_exhausted_rotation_notice_names_the_least_cooled_corner(tmp_path):
    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)

    picks = []
    for _ in range(3):
        picks.append(manager.tick()["corner"])
        clock[0] += 3600

    # Half an hour before the next slot, the sidebar is promised the exhausted
    # rotation's least-cooled corner, not an unknown/blank entry.
    clock[0] -= 1800
    waited = manager.tick()

    assert waited["reason"] == "not-due"
    notice = json.loads((Path(g.state_dir) / "next_corner.json").read_text())
    assert notice["source"] == "auto"
    assert notice["corner"] == picks[0]
    assert notice["due_at"] == 1000000.0 + 3 * 3600


def test_exhausted_rotation_does_not_pre_run_a_reserved_manual_corner(tmp_path):
    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)
    now = clock[0]

    # meriken is the least recently used corner, but its future manual slot
    # owns it: the automatic fallback must use the next candidate instead.
    manager.queue_manual("soren91", trigger_at=now + 1800)
    manager.save({
        "schema_version": 1,
        "seed": "queue-seed",
        "slot": 3,
        "last_seen_at": now - 1,
        "last_slot_at": None,
        "next_due_at": now,
        "interval_seconds": 3600,
        "history": [
            {"corner": "meriken", "at": now - 3 * 3600, "source": "test"},
            {"corner": "paper", "at": now - 2 * 3600, "source": "test"},
            {"corner": "retro", "at": now - 3600, "source": "test"},
        ],
        "pending": None,
        "status": "waiting",
        "known_corners": {},
    })

    result = manager.tick()

    assert result["status"] == "ready"
    assert result["corner"] == "paper"
    inbox = json.loads((Path(g.state_dir) / "corner_manual_queue.json").read_text())
    assert inbox["corner"] == "meriken"


def test_interval_mode_uses_the_configured_fixed_interval(tmp_path):
    """`interval_minutes` replaces the 24h/N target (#2187 follow-up)."""

    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)

    assert manager.tick()["status"] == "ready"
    saved = state(manager)
    assert saved["interval_seconds"] == 3600
    assert saved["next_due_at"] == clock[0] + 3600

    # Still inside the hour: no second pick.
    clock[0] += 59 * 60
    waited = manager.tick()
    assert waited["status"] == "waiting" and waited["reason"] == "not-due"
    assert len(executor.calls) == 1

    clock[0] += 60
    assert manager.tick()["status"] == "ready"
    assert len(executor.calls) == 2


def _seeded_idle_rotation_state(now, **overrides):
    base = {
        "schema_version": 1,
        "seed": "observe-seed",
        "slot": 3,
        "last_seen_at": now - 1,
        "last_slot_at": now - 5000,
        "next_due_at": now,
        "interval_seconds": 3600,
        "history": [],
        "pending": None,
        "status": "waiting",
        "known_corners": {},
        "last_result": {"corner": "retro", "request_id": "old-owned",
                        "status": "completed", "at": now - 5000},
    }
    base.update(overrides)
    return base


def test_observe_reflects_unowned_completion_into_last_result(tmp_path):
    """#7423: an unowned completion imported by `_observe` re-anchors the
    interval wait on the actual end instead of the stale owned result."""
    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)
    now = clock[0]
    manager.save(_seeded_idle_rotation_state(now))
    manager.adapters["paper"].states = [
        {"status": "completed", "started_at": now - 700, "completed_at": now - 400,
         "rotation_request_id": "external-1"}]

    result = manager.tick()

    # The stale result (ended 5000s ago) alone would make the slot due now;
    # the reflected completion (ended 400s ago) pushes the wait a full
    # medium-tier interval past the actual end.
    assert result["status"] == "waiting"
    assert result["reason"] == "not-due"
    assert not executor.calls
    saved = state(manager)
    assert saved["last_result"]["corner"] == "paper"
    assert saved["last_result"]["status"] == "completed"
    assert saved["last_result"]["at"] == now - 400
    assert saved["last_result"]["request_id"] == "external-1"
    assert saved["last_slot_at"] == now - 400
    assert saved["next_due_at"] == now - 400 + 3600


def test_observe_reflects_unowned_interruption_and_follows_up(tmp_path):
    """#7423: an unowned abnormal terminal outcome makes the next distinct
    corner due immediately, same as an owned failure."""
    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)
    now = clock[0]
    # The stale completion ended 500s ago: without the reflection the slot
    # would still wait most of its medium-tier interval. The unowned
    # interruption is the newer evidence and must make a distinct corner due
    # now; the follow-up completion then owns last_result itself.
    manager.save(_seeded_idle_rotation_state(
        now, last_result={"corner": "retro", "request_id": "old-owned",
                          "status": "completed", "at": now - 500}))
    manager.adapters["paper"].states = [
        {"status": "interrupted", "started_at": now - 700, "completed_at": now - 400}]

    result = manager.tick()

    assert result["status"] == "ready"
    assert result["corner"] != "paper"
    assert executor.calls
    rows = {row["corner"]: row for row in state(manager)["history"]}
    assert rows["paper"]["at"] == now - 400
    assert rows["paper"]["source"] == "execution"


def test_observe_older_unowned_completion_does_not_overwrite_newer_result(tmp_path):
    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)
    now = clock[0]
    manager.save(_seeded_idle_rotation_state(
        now, last_result={"corner": "retro", "request_id": "fresh",
                          "status": "completed", "at": now - 100}))
    manager.adapters["paper"].states = [
        {"status": "completed", "started_at": now - 700, "completed_at": now - 400}]

    manager.tick()

    saved = state(manager)
    assert saved["last_result"]["corner"] == "retro"
    assert saved["last_result"]["at"] == now - 100


def test_observe_idle_row_is_never_reflected(tmp_path):
    g = _policy_config(tmp_path, mode="interval", interval_minutes=60)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)
    now = clock[0]
    manager.save(_seeded_idle_rotation_state(now))
    manager.adapters["paper"].states = [
        {"status": "idle", "started_at": now - 700, "completed_at": now - 400}]

    manager.tick()

    assert state(manager)["last_result"]["corner"] == "retro"


def test_interval_mode_without_the_knob_keeps_the_24h_over_n_target(tmp_path):
    g = _policy_config(tmp_path, mode="interval")
    clock = [1000000.0]
    manager = _policy_manager(g, clock, Executor())

    manager.tick()

    assert state(manager)["interval_seconds"] == DAY / 3


def test_interval_minutes_is_bounded_and_numeric(tmp_path):
    from docich.corner_catalog import CornerCatalogError

    for value in (0, -1, 24 * 60 + 1, "60", True):
        with pytest.raises(CornerCatalogError):
            _policy_manager(_policy_config(tmp_path / f"v{value!r}", mode="interval",
                                           interval_minutes=value),
                            [1000000.0], Executor())
    # A valid boundary value is accepted.
    _policy_manager(_policy_config(tmp_path / "ok", mode="interval", interval_minutes=24 * 60),
                    [1000000.0], Executor())


def test_queue_mode_restarts_with_the_least_cooled_corner_when_empty(tmp_path):
    g = _policy_config(tmp_path, mode="queue", cooldown_hours=1)
    clock = [1000000.0]
    executor = Executor()
    manager = _policy_manager(g, clock, executor)

    picks = []
    for _ in range(3):
        picks.append(manager.tick()["corner"])
        clock[0] += 60

    # All three corners are still inside the 1h rolling cooldown. The exhausted
    # queue continues with the corner whose cooldown ends first (the first
    # pick), instead of waiting an hour.
    again = manager.tick()

    assert again["status"] == "ready"
    assert again["corner"] == picks[0]
    assert state(manager)["next_due_at"] == clock[0]
    assert len(executor.calls) == 4
    assert executor.calls[-1]["cooldown_exempt"] is True


@pytest.mark.parametrize("body", [
    'schedule_mode="bogus"',
    "cooldown_hours=0",
    "cooldown_hours=-1",
    'cooldown_hours="24"',
    "cooldown_hours=true",
])
def test_invalid_dispatch_policy_is_rejected(tmp_path, body):
    path = tmp_path / "config.toml"
    path.write_text(f'[corner_rotation]\nenabled=true\n{body}\n[paths]\nstate_dir="run"\n')
    with pytest.raises(CornerCatalogError):
        load_catalog(load_global(tmp_path, path))


def test_queue_mode_does_not_wait_for_improvement_jobs(tmp_path):
    from docich.corner_adapters import RetiredCornerObserver

    record = {"id": "nsnake", "adapter": "game", "game": "nsnake"}

    def observer_for(mode):
        root = tmp_path / mode
        g = _policy_config(root, mode=mode)
        state_dir = g.state_dir
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "retro_corner.json").write_text(json.dumps({
            "status": "completed", "game": "nsnake",
            "started_at": 1.0, "completed_at": 2.0,
            "improve_job": {"spawned": True, "date": "2026-09-10"},
        }), encoding="utf-8")
        return RetiredCornerObserver(g, record)

    # interval mode keeps the fail-closed improvement wait
    assert observer_for("interval").resources_released() is False
    # queue mode fires the next corner without waiting for the improvement job
    assert observer_for("queue").resources_released() is True


# --- operator-gated latch recovery (#986) ----------------------------------


def _latch(manager, executor, clock, error=None):
    """Drive tick() into the durable recovery_required latch."""
    executor.result = error if error is not None else RuntimeError("sensitive provider output")
    with pytest.raises(RuntimeError):
        manager.tick()
    executor.result = "completed"
    return state(manager)


def test_error_kind_pins_builtins_coding_bugs_as_unexpected():
    """A builtins coding bug must never read as a reviewed execution failure.

    #986's real ``TypeError`` was classified ``unexpected``; nothing pinned
    that, so a future change could relabel it as ``execution-error`` and hide
    a coding bug behind the corner's own failure path (#998).
    """
    for error in (TypeError("positional argument"), ValueError("invalid literal")):
        assert _error_kind(error) == "unexpected"
        assert _error_kind(error) in ERROR_KINDS
    # A corner-side failure still reads as the reviewed execution failing,
    # whether it is the NetHack-specific type or a bare RetroCornerError.
    assert _error_kind(CornerExecutionError("reviewed corner failure")) == "execution-error"
    # An explicit ``kind`` attribute always wins over module inspection.
    class Explicit(Exception):
        kind = "invalid-state"

    assert _error_kind(Explicit()) == "invalid-state"


def test_latch_records_a_fixed_error_kind_and_never_the_exception_text(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    assert latched["status"] == "recovery_required"
    assert latched["reason"] == "execution-or-state-unverified"
    assert latched["error_kind"] in ERROR_KINDS
    assert latched["error_kind"] == "unexpected"
    assert "sensitive" not in manager.path.read_text()


@pytest.mark.parametrize("error,expected", [
    (RuntimeError("provider output"), "unexpected"),
    ("execution-error-fixture", "execution-error"),
])
def test_latch_classifies_failures_into_fixed_kinds(setup, error, expected):
    from docich.corner_adapters import CornerExecutionError

    _, clock, _, executor, make = setup
    if isinstance(error, str):
        error = CornerExecutionError(error)
    manager = make()
    executor.result = error
    with pytest.raises(RuntimeError):
        manager.tick()
    latched = state(manager)
    assert latched["status"] == "recovery_required"
    assert latched["error_kind"] == expected
    assert latched["error_kind"] in ERROR_KINDS
    assert str(error) not in manager.path.read_text()


def test_recover_resumes_the_same_reservation_and_never_duplicates(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]
    history = [dict(row) for row in latched["history"]]
    calls = len(executor.calls)

    outcome = make().recover()
    assert outcome["status"] == "waiting"
    assert outcome["reason"] == "execution-pending"
    assert outcome["corner"] == corner_id

    resumed = state(make())
    assert resumed["status"] == "waiting"
    assert resumed["pending"]["request_id"] == request_id
    assert resumed["pending"]["phase"] == "dispatched"
    # request identity, history and cooldown are untouched by recovery
    assert resumed["history"] == history
    assert len(executor.calls) == calls

    result = make().tick()
    assert result == {"status": "ready", "corner": corner_id, "result": "completed"}
    final = state(make())
    assert final["status"] == "ready"
    assert final["pending"] is None
    assert len(executor.calls) == calls + 1
    assert executor.calls[-1]["request_id"] == request_id


def test_recover_commits_an_ended_reservation_without_relaunching(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]
    clock[0] += 60

    resumed = make()
    resumed.adapters[corner_id].states = [{
        "status": "completed",
        "rotation_request_id": request_id,
        "started_at": 1000010.0,
        "completed_at": 1000020.0,
    }]
    calls = len(executor.calls)
    outcome = resumed.recover()

    assert outcome == {"status": "ready", "corner": corner_id,
                       "result": "completed", "recovered": True}
    final = state(resumed)
    assert final["status"] == "ready"
    assert final["pending"] is None
    assert final["last_result"]["request_id"] == request_id
    assert final["last_slot_at"] == 1000020.0
    assert any(row["corner"] == corner_id and row["source"] == "completion"
               for row in final["history"])
    # no duplicate corner launch: the adapter already ended this request
    assert len(executor.calls) == calls


def test_recover_reconciles_an_exact_failed_start_without_relaunching(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]
    adapter = manager.adapters[corner_id]
    adapter.states = [{
        "status": "failed",
        "rotation_request_id": request_id,
        "started_at": clock[0] - 10,
        "completed_at": clock[0],
    }]
    reconciled = []
    resources_checked = []

    def reconcile(identity):
        assert identity == request_id
        reconciled.append(identity)
        adapter.states[0]["status"] = "interrupted"
        return True

    def resources_released():
        resources_checked.append(True)
        return True

    adapter.reconcile_failed_start = reconcile
    adapter.resources_released = resources_released
    calls = len(executor.calls)

    outcome = manager.recover()

    assert outcome == {"status": "ready", "corner": corner_id,
                       "result": "interrupted", "recovered": True}
    assert reconciled == [request_id]
    assert resources_checked == [True]
    final = state(manager)
    assert final["status"] == "ready"
    assert final["pending"] is None
    assert final["last_result"]["request_id"] == request_id
    assert final["last_result"]["status"] == "interrupted"
    assert final["next_due_at"] == clock[0]
    assert any(row["corner"] == corner_id and row["source"] == "completion"
               for row in final["history"])
    assert len(executor.calls) == calls

    eligible, _ = manager._eligible()
    notice = manager._next_corner_notice(final, clock[0], eligible)
    assert notice is not None
    assert notice[0] != corner_id
    assert notice[1] == clock[0]

    next_outcome = manager.tick()
    assert next_outcome["status"] == "ready", next_outcome
    assert next_outcome["corner"] != corner_id
    assert state(manager)["next_due_at"] > clock[0]
    assert manager.tick()["reason"] == "not-due"


def test_recover_keeps_failed_start_latched_until_corner_resources_are_released(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]
    adapter = manager.adapters[corner_id]
    adapter.states = [{
        "status": "failed",
        "rotation_request_id": request_id,
        "started_at": clock[0] - 10,
        "completed_at": clock[0],
    }]
    adapter.reconcile_failed_start = lambda identity: (
        adapter.states[0].update(status="interrupted") or identity == request_id
    )
    adapter.resources_released = lambda: False
    calls = len(executor.calls)

    with pytest.raises(RotationError, match="resources are not released"):
        manager.recover()

    final = state(manager)
    assert final["status"] == "recovery_required"
    assert final["pending"]["request_id"] == request_id
    assert len(executor.calls) == calls


def test_recover_never_launches_while_the_pending_corner_is_still_running(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]

    busy = make()
    busy.adapters[corner_id].states = [{
        "status": "active",
        "rotation_request_id": request_id,
        "started_at": clock[0] - 5,
    }]
    calls = len(executor.calls)
    with pytest.raises(RotationError, match="corner-level recovery"):
        busy.recover()
    refused = state(busy)
    assert refused["status"] == "recovery_required"
    # a refusal never overwrites the classification of the original latch
    assert refused["error_kind"] == "unexpected"
    assert len(executor.calls) == calls


def test_recover_refusal_preserves_original_reservation_and_history(setup, monkeypatch):
    _, clock, _, executor, make = setup
    manager = make()
    _latch(manager, executor, clock)
    before = state(manager)
    calls = len(executor.calls)

    def mutate_then_refuse(ledger, reservation, now, *, manual):
        ledger["pending"] = None
        ledger["history"].append(dict(corner="foreign", at=now))
        ledger["last_slot_at"] = now
        raise RotationError("synthetic refusal", kind="execution-unverified")

    monkeypatch.setattr(manager, "_resolve_reservation", mutate_then_refuse)
    with pytest.raises(RotationError):
        manager.recover()
    refused = state(manager)
    for key in ("pending", "history", "last_slot_at", "last_seen_at", "slot"):
        assert refused[key] == before[key]
    assert refused["status"] == "recovery_required"
    assert refused["error_kind"] == before["error_kind"]
    assert len(executor.calls) == calls


def test_recover_waits_while_another_corner_holds_the_program_slot(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]

    waiting = make()
    other = next(c.id for c in waiting.catalog if c.id != corner_id)
    waiting.adapters[other].states = [{"status": "active", "started_at": clock[0] - 5}]
    calls = len(executor.calls)
    outcome = waiting.recover()

    assert outcome == {"status": "waiting",
                       "reason": "other-corner-needs-finish-or-recovery"}
    kept = state(waiting)
    assert kept["pending"]["request_id"] == request_id
    assert kept["status"] == "waiting"
    assert len(executor.calls) == calls


def test_recover_requires_a_latched_state(setup):
    _, _, _, _, make = setup
    with pytest.raises(RotationError, match="not latched"):
        make().recover()


def test_recover_refuses_a_manual_reservation(setup):
    import uuid as uuid_mod

    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    latched["manual_pending"] = {
        "corner": "paper", "state_file": "paper_corner.json",
        "request_id": str(uuid_mod.uuid4()), "selected_at": clock[0],
    }
    manager.path.write_text(json.dumps(latched))
    with pytest.raises(RotationError, match="manual reservation"):
        make().recover()
    assert state(make())["status"] == "recovery_required"


def test_recover_reconciles_manual_failed_start_from_exact_rollback(setup):
    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="meriken")
    raw = state(manager)
    raw["manual_pending"]["state_file"] = "soren91_corner_manual.json"
    for row in raw["history"]:
        if row["corner"] == "meriken":
            row["source"] = "manual-reservation"
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["meriken"]
    adapter.state_path = Path(g.state_dir) / "soren91_corner.json"
    adapter.states = [{
        "status": "failed",
        "rotation_request_id": request_id,
        "started_at": clock[0] - 10,
        "completed_at": clock[0],
    }]
    reconciled = []
    resources_checked = []

    def reconcile(identity, *, state_file=None):
        assert identity == request_id
        assert state_file == "soren91_corner_manual.json"
        reconciled.append((identity, state_file))
        adapter.states[0]["status"] = "interrupted"
        return True

    adapter.reconcile_failed_start = reconcile
    adapter.resources_released = lambda: resources_checked.append(True) or True
    calls = len(executor.calls)

    outcome = manager.recover()

    assert outcome == {"status": "ready", "corner": "meriken",
                       "result": "interrupted", "recovered": True}
    assert reconciled == [(request_id, "soren91_corner_manual.json")]
    assert resources_checked == [True]
    final = state(manager)
    assert final["status"] == "ready"
    assert final["manual_pending"] is None
    assert final["last_result"]["request_id"] == request_id
    assert final["last_result"]["status"] == "interrupted"
    assert any(row["corner"] == "meriken" and row["source"] == "manual-reservation"
               for row in final["history"])
    assert len(executor.calls) == calls


def test_recover_keeps_manual_failed_start_latched_without_rollback_proof(setup):
    _, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="meriken")
    adapter = manager.adapters["meriken"]
    adapter.states = [{"status": "failed", "rotation_request_id": request_id}]
    adapter.reconcile_failed_start = lambda identity, **_: False
    calls = len(executor.calls)

    with pytest.raises(RotationError, match="corner-level recovery"):
        manager.recover()

    final = state(manager)
    assert final["status"] == "recovery_required"
    assert final["manual_pending"]["request_id"] == request_id
    assert len(executor.calls) == calls


def test_recover_retries_a_latch_that_has_no_reservation(setup):
    _, clock, _, executor, make = setup
    manager = make()
    assert manager.tick()["status"] == "ready"
    raw = state(manager)
    raw.update(status="recovery_required", reason="execution-or-state-unverified",
               error_kind="unexpected")
    manager.path.write_text(json.dumps(raw))

    assert make().recover() == {"status": "waiting", "reason": "recovery-retry"}
    assert state(make())["status"] == "waiting"


def test_recover_cli_refuses_with_a_fixed_message(tmp_path, capsys):
    from docich import corner_rotation

    state_dir = tmp_path / "run"
    state_dir.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(
        '[corner_rotation]\nenabled=true\n'
        f'[paths]\nstate_dir="{state_dir}"\n'
    )
    code = corner_rotation.main(["--config", str(config), "recover"])
    captured = capsys.readouterr()
    assert code == 2
    assert "corner rotation recovery refused: rotation state is not latched" in captured.err


def _latch_manual(make, executor, clock, corner="paper"):
    """Turn a latched automatic state into a latched manual reservation."""
    import uuid as uuid_mod

    manager = make()
    latched = _latch(manager, executor, clock)
    latched["pending"] = None
    latched["manual_pending"] = {
        "corner": corner, "state_file": f"{corner}_corner_manual.json",
        "request_id": str(uuid_mod.uuid4()), "selected_at": clock[0],
    }
    manager.path.write_text(json.dumps(latched))
    return manager, state(manager)["manual_pending"]["request_id"]


def test_recover_commits_a_finished_manual_reservation(setup):
    _, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock)
    clock[0] += 60
    manager.adapters["paper"].states = [{
        "status": "completed",
        "rotation_request_id": request_id,
        "started_at": 1000010.0,
        "completed_at": 1000020.0,
    }]
    calls = len(executor.calls)

    outcome = manager.recover()
    assert outcome == {"status": "ready", "corner": "paper",
                       "result": "completed", "recovered": True}
    final = state(manager)
    assert final["status"] == "ready"
    assert final["manual_pending"] is None
    assert final["last_result"]["request_id"] == request_id
    assert any(row["corner"] == "paper" and row["source"] == "manual-completion"
               for row in final["history"])
    assert len(executor.calls) == calls


def test_recover_returns_a_started_less_manual_reservation_to_the_operator(setup):
    _, clock, _, executor, make = setup
    manager, _ = _latch_manual(make, executor, clock)
    calls = len(executor.calls)

    outcome = manager.recover()
    assert outcome["status"] == "waiting"
    assert outcome["reason"] == "manual-request-needs-resume-or-recovery"
    kept = state(manager)
    assert kept["status"] == "waiting"
    # the operator's slot is kept, not deleted
    assert kept["manual_pending"] is not None
    assert kept["pending"] is None
    # and the automatic path stays parked until that manual start resumes it
    assert make().tick()["reason"] == "manual-request-needs-resume-or-recovery"
    assert state(make())["manual_pending"] is not None
    assert len(executor.calls) == calls


def test_tick_retries_queued_manual_restoration_with_same_request(setup):
    from types import SimpleNamespace

    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    raw = state(manager)
    raw.update(status="waiting", reason="manual-execution-pending")
    raw["manual_pending"]["state_file"] = "retro_corner.json"
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"
    adapter.manager = SimpleNamespace(run_rotation=lambda identity: None)
    adapter.states = [{
        "status": "restoring", "rotation_request_id": request_id,
        "started_at": clock[0] - 10,
    }]
    calls_before = len(executor.calls)

    retry_count = 0

    def resume_exact_request(observed_adapter, request):
        nonlocal retry_count
        retry_count += 1
        executor.calls.append(dict(request))
        assert observed_adapter is adapter
        if retry_count == 1:
            return "queued"
        observed_adapter.states = [{
            "status": "completed", "rotation_request_id": request_id,
            "started_at": clock[0] - 10, "completed_at": clock[0] - 1,
        }]
        return "completed"

    executor.execute = resume_exact_request
    first = manager.tick()
    assert first == {"status": "waiting", "reason": "manual-execution-pending"}
    assert state(manager)["manual_pending"]["request_id"] == request_id
    assert adapter.states[0]["status"] == "restoring"

    outcome = manager.tick()

    assert outcome == {"status": "ready", "corner": "retro",
                      "result": "completed", "recovered": True}
    assert executor.calls[calls_before:] == [raw["manual_pending"], raw["manual_pending"]]
    final = state(manager)
    assert final["manual_pending"] is None
    assert final["status"] == "ready"
    assert final["last_result"]["request_id"] == request_id
    assert any(row["corner"] == "retro" and row["source"] == "manual-completion"
               for row in final["history"])


def test_tick_does_not_commit_restoring_owner_without_terminal_corner_state(setup):
    from types import SimpleNamespace

    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    raw = state(manager)
    raw.update(status="waiting", reason="manual-execution-pending")
    raw["manual_pending"]["state_file"] = "retro_corner.json"
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"
    adapter.manager = SimpleNamespace(run_rotation=lambda identity: None)
    adapter.states = [{"status": "restoring", "rotation_request_id": request_id}]
    executor.execute = lambda observed_adapter, request: "completed"

    with pytest.raises(RotationError, match="needs corner-level recovery"):
        manager.tick()

    final = state(manager)
    assert final["status"] == "recovery_required"
    assert final["manual_pending"]["request_id"] == request_id


def test_tick_commits_exact_failed_game_start_without_relaunch(setup):
    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    raw = state(manager)
    raw.update(status="waiting", reason="manual-request-needs-resume-or-recovery")
    raw["manual_pending"]["state_file"] = "retro_corner.json"
    raw["history"].append({"corner": "retro", "at": clock[0] - 20,
                           "source": "manual-reservation"})
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"
    adapter.states = [{"status": "starting", "rotation_request_id": request_id,
                       "started_at": clock[0] - 10}]
    calls = []

    def reconcile(identity, *, state_file=None):
        assert state_file == "retro_corner.json"
        calls.append(identity)
        adapter.states = [{"status": "interrupted", "rotation_request_id": identity,
                           "started_at": clock[0] - 10,
                           "completed_at": clock[0] - 1}]
        return True

    adapter.reconcile_failed_start = reconcile
    for candidate in manager.adapters.values():
        candidate.available = False
    original_calls = len(executor.calls)
    outcome = manager.tick()

    assert outcome == {"status": "waiting", "reason": "no-enabled-corner"}
    assert calls == [request_id]
    final = state(manager)
    assert final.get("manual_pending") is None
    assert final["last_result"]["request_id"] == request_id
    assert final["last_result"]["status"] == "interrupted"
    assert any(row["source"] == "manual-reservation" and row["corner"] == "retro"
               for row in final["history"])
    assert len(executor.calls) == original_calls
    history = list(final["history"])
    assert manager.tick() == {"status": "waiting", "reason": "no-enabled-corner"}
    assert state(manager)["history"] == history
    assert calls == [request_id]


def test_tick_uses_post_reconcile_clock_for_new_terminal_timestamp(setup):
    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    raw = state(manager)
    raw.update(status="waiting", reason="manual-request-needs-resume-or-recovery")
    raw["manual_pending"]["state_file"] = "retro_corner.json"
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"
    adapter.states = [{"status": "starting", "rotation_request_id": request_id,
                       "started_at": clock[0] - 10}]

    def reconcile(identity, *, state_file=None):
        assert state_file == "retro_corner.json"
        clock[0] += 2
        adapter.states = [{"status": "interrupted", "rotation_request_id": identity,
                           "started_at": clock[0] - 12,
                           "completed_at": clock[0]}]
        return True

    adapter.reconcile_failed_start = reconcile
    for candidate in manager.adapters.values():
        candidate.available = False
    original_calls = len(executor.calls)

    assert manager.tick() == {"status": "waiting", "reason": "no-enabled-corner"}
    final = state(manager)
    assert final["status"] == "waiting"
    assert final["manual_pending"] is None
    assert final["last_result"]["request_id"] == request_id
    assert final["last_result"]["status"] == "interrupted"
    # #1064: settled_at is clamped to the tick's now, not the post-reconcile clock.
    assert final["last_seen_at"] <= clock[0]
    assert len(executor.calls) == original_calls
    assert manager.tick() == {"status": "waiting", "reason": "no-enabled-corner"}
    assert state(manager)["last_result"] == final["last_result"]
    assert len(executor.calls) == original_calls


def test_recover_commits_a_manual_slot_the_corner_terminalized_as_interrupted(setup):
    """#1044: after the corner's own operator step terminalizes a quiesce_failed
    manual start, the ordinary ledger step must commit the reservation — the
    same two-step sequence every other terminal corner result uses."""
    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    latched = state(manager)
    latched["manual_pending"]["state_file"] = "retro_corner.json"
    manager.path.write_text(json.dumps(latched))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"
    # The corner state the retro-corner operator step left behind: the switch
    # failed before launch, so the slot is terminal and was never relaunched.
    adapter.states = [{"status": "interrupted",
                       "rotation_request_id": request_id,
                       "started_at": clock[0] - 10,
                       "completed_at": clock[0] - 1}]
    adapter.reconcile_failed_start = lambda identity, **_kw: False
    calls = len(executor.calls)

    outcome = manager.recover()

    assert outcome == {"status": "ready", "corner": "retro",
                       "result": "interrupted", "recovered": True}
    final = state(manager)
    assert final["status"] == "ready"
    assert final["manual_pending"] is None
    assert final["last_result"]["request_id"] == request_id
    assert final["last_result"]["status"] == "interrupted"
    assert len(executor.calls) == calls


def test_tick_rejects_clock_regression_after_failed_start_reconciliation(setup):
    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    raw = state(manager)
    raw.update(status="waiting", reason="manual-request-needs-resume-or-recovery")
    raw["manual_pending"]["state_file"] = "retro_corner.json"
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"

    def reconcile(identity, *, state_file=None):
        assert state_file == "retro_corner.json"
        clock[0] -= 1
        adapter.states = [{"status": "interrupted", "rotation_request_id": identity,
                           "completed_at": clock[0]}]
        return True

    adapter.reconcile_failed_start = reconcile
    original_calls = len(executor.calls)
    with pytest.raises(RotationError, match="clock regressed"):
        manager.tick()
    kept = state(manager)
    assert kept["status"] == "recovery_required"
    assert kept["error_kind"] == "invalid-state"
    assert kept["manual_pending"]["request_id"] == request_id
    assert len(executor.calls) == original_calls


def test_tick_keeps_manual_game_start_when_terminal_proof_is_missing(setup):
    g, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock, corner="retro")
    raw = state(manager)
    raw.update(status="waiting", reason="manual-request-needs-resume-or-recovery")
    raw["manual_pending"]["state_file"] = "retro_corner.json"
    manager.path.write_text(json.dumps(raw))
    adapter = manager.adapters["retro"]
    adapter.state_path = Path(g.state_dir) / "retro_corner.json"
    adapter.states = [{"status": "starting", "rotation_request_id": request_id}]
    adapter.reconcile_failed_start = lambda _, **__: False
    original_calls = len(executor.calls)

    assert manager.tick()["reason"] == "manual-request-needs-resume-or-recovery"
    assert state(manager)["manual_pending"]["request_id"] == request_id
    assert len(executor.calls) == original_calls


def test_recover_refuses_a_running_manual_reservation(setup):
    _, clock, _, executor, make = setup
    manager, request_id = _latch_manual(make, executor, clock)
    manager.adapters["paper"].states = [{
        "status": "active",
        "rotation_request_id": request_id,
        "started_at": clock[0] - 5,
    }]
    with pytest.raises(RotationError, match="corner-level recovery"):
        manager.recover()
    assert state(manager)["status"] == "recovery_required"


def test_recover_refuses_whenever_any_own_observation_is_busy(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    request_id = latched["pending"]["request_id"]
    corner_id = latched["pending"]["corner"]
    # a terminal row first, a busy row second: ordering must not decide safety
    resumed = make()
    resumed.adapters[corner_id].states = [
        {"status": "completed", "rotation_request_id": request_id,
         "completed_at": clock[0] + 10},
        {"status": "active", "rotation_request_id": request_id,
         "started_at": clock[0] + 5},
    ]
    calls = len(executor.calls)
    with pytest.raises(RotationError, match="corner-level recovery"):
        resumed.recover()
    assert state(resumed)["status"] == "recovery_required"
    assert len(executor.calls) == calls


def test_recover_cli_fails_when_the_latch_remains(tmp_path, capsys):
    from docich import corner_rotation

    state_dir = tmp_path / "run"
    state_dir.mkdir()
    config = tmp_path / "disabled.toml"
    config.write_text(
        '[corner_rotation]\nenabled=false\n'
        f'[paths]\nstate_dir="{state_dir}"\n'
    )
    (state_dir / "corner_rotation.json").write_text(json.dumps({
        "schema_version": 1, "seed": "s", "slot": 3, "history": [],
        "pending": None, "status": "recovery_required",
        "reason": "execution-or-state-unverified",
        "next_due_at": 0.0, "last_seen_at": 0.0,
    }))
    code = corner_rotation.main(["--config", str(config), "recover"])
    captured = capsys.readouterr()
    assert code == 4
    assert "latch remains after recovery" in captured.err


def test_recover_rejects_clock_regression_before_touching_any_timestamp(setup):
    _, clock, _, executor, make = setup
    manager = make()
    latched = _latch(manager, executor, clock)
    # no reservation at all: the branch that refreshes last_seen_at
    latched["pending"] = None
    latched["last_seen_at"] = clock[0] + DAY / 2
    manager.path.write_text(json.dumps(latched))

    before = state(manager)
    with pytest.raises(RotationError, match="clock regressed"):
        make().recover()
    after = state(manager)
    assert after["status"] == "recovery_required"
    assert after["last_seen_at"] == before["last_seen_at"]


def _cli_env(tmp_path, *, enabled, body=None):
    from docich import corner_rotation

    state_dir = tmp_path / "run"
    state_dir.mkdir(exist_ok=True)
    config = tmp_path / "config.toml"
    config.write_text(
        f'[corner_rotation]\nenabled={"true" if enabled else "false"}\n'
        f'[paths]\nstate_dir="{state_dir}"\n'
    )
    if body is not None:
        (state_dir / "corner_rotation.json").write_text(body)
    return corner_rotation, config, state_dir


def _latched_ledger_text():
    return json.dumps({
        "schema_version": 1, "seed": "s", "slot": 3, "history": [],
        "pending": None, "status": "recovery_required",
        "reason": "execution-or-state-unverified",
        "next_due_at": 0.0, "last_seen_at": 0.0,
    })


def test_status_cli_names_an_initialization_failure(tmp_path, capsys):
    """The status probe must distinguish setup from ledger I/O (#4144)."""

    corner_rotation, config, _ = _cli_env(tmp_path, enabled=True)
    config.write_text("not = [valid\n")
    code = corner_rotation.main(["--config", str(config), "status"])
    captured = capsys.readouterr()
    assert code == 5
    assert captured.out == ""
    # A fixed literal only: the ConfigError text must not reach the operator.
    assert captured.err == "corner-rotation status: initialization failed\n"


def test_status_cli_names_a_ledger_read_failure(tmp_path, capsys):
    corner_rotation, config, state_dir = _cli_env(tmp_path, enabled=True)
    # A directory at the ledger path makes exists() true and read_text() fail.
    (state_dir / "corner_rotation.json").mkdir()
    code = corner_rotation.main(["--config", str(config), "status"])
    captured = capsys.readouterr()
    assert code == 6
    assert captured.out == ""
    assert captured.err == "corner-rotation status: ledger read failed\n"


def test_status_cli_prints_a_healthy_ledger_unchanged(tmp_path, capsys):
    corner_rotation, config, state_dir = _cli_env(tmp_path, enabled=True)
    (state_dir / "corner_rotation.json").write_text('{"status":"ready"}')
    code = corner_rotation.main(["--config", str(config), "status"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == '{"status":"ready"}\n'
    assert captured.err == ""


def test_recover_cli_cannot_claim_success_from_an_unreadable_ledger(tmp_path, capsys):
    corner_rotation, config, state_dir = _cli_env(
        tmp_path, enabled=False, body="{ not json")
    code = corner_rotation.main(["--config", str(config), "recover"])
    captured = capsys.readouterr()
    assert code == 4
    assert "latch remains after recovery" in captured.err
    assert '"latch_resolved":false' in captured.out.replace(" ", "")
    assert (state_dir / "corner_rotation.json").read_text() == "{ not json"


def test_recover_cli_fails_while_the_scheduler_lock_is_busy(tmp_path, capsys):
    import fcntl

    corner_rotation, config, state_dir = _cli_env(
        tmp_path, enabled=True, body=_latched_ledger_text())
    lock_dir = state_dir / "locks"
    lock_dir.mkdir()
    handle = (lock_dir / "corner-rotation.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        code = corner_rotation.main(["--config", str(config), "recover"])
        captured = capsys.readouterr()
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
    assert code == 4
    assert "already-running" in captured.out
    assert "latch remains after recovery" in captured.err
    # the unit is never restarted on this path: the script stops on non-zero
    assert json.loads((state_dir / "corner_rotation.json").read_text())["status"] == "recovery_required"


def test_recover_cli_reports_a_resolved_latch(tmp_path, capsys):
    corner_rotation, config, _ = _cli_env(
        tmp_path, enabled=True, body=_latched_ledger_text().replace(
            '"recovery_required"', '"waiting"').replace(
            '"execution-or-state-unverified"', '"not-due"'))
    code = corner_rotation.main(["--config", str(config), "recover"])
    captured = capsys.readouterr()
    assert code == 2  # not latched: refused before any claim of success
    assert "not latched" in captured.err


@pytest.mark.parametrize("corner_id,target", [("text-game", "ninvaders"), ("nethack", "nethack"), ("meriken", "soren91")])
def test_rotation_target_override_validation_matches_the_manager_signature(
        tmp_path, monkeypatch, corner_id, target):
    """A common rotation dispatch always passes the selected game (#986).

    ``RetroCornerManager._begin_locked`` calls ``_validate_games([target])``
    whenever a target override is present. A fixed single-game manager whose
    override accepted no argument therefore raised a TypeError before writing
    any corner state, which latched the entire rotation.
    """
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"),
                state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists",
                        staticmethod(lambda _: True))
    monkeypatch.setattr("docich.adapters.retroarch.resolve_rom",
                        lambda *_: ROOT / "vm-only.sfc")
    monkeypatch.setattr("docich.adapters.retroarch.resolve_core",
                        lambda *_: "/vm-only/core.so")
    catalog = {c.id: c for c in load_catalog(g)}
    corner = catalog[corner_id]
    manager = CornerRotationManager(g)
    adapter = manager.adapters[corner_id]
    assert isinstance(adapter.manager, RetroCornerManager)
    # the exact call _begin_locked makes for this dispatch
    adapter.manager._validate_games([target])


def test_latch_classifies_corner_side_errors_as_execution_error(setup):
    from docich.retro_corner import RetroCornerError

    _, clock, _, executor, make = setup
    manager = make()
    executor.result = RetroCornerError("retro corner対象は登録済みですが無効です: nethack")
    with pytest.raises(RetroCornerError):
        manager.tick()
    latched = state(manager)
    assert latched["status"] == "recovery_required"
    assert latched["error_kind"] == "execution-error"


def test_manual_start_ignores_the_rolling_cooldown_but_still_counts_usage(setup, monkeypatch):
    """Owner decision 2026-09-23: 手動起動は rolling cooldown を無視する。

    使用の記録は残すので、自動 rotation 側の cooldown 集計は今までどおり効く。
    latch / 自動pending / program slot の gate は変更しない。
    """
    from docich import corner_rotation

    g, clock, _, executor, make = setup
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: make())
    manager = SimpleNamespace(path=g.state_dir / "paper_corner_manual.json")
    executor.result = "completed"

    # 1回目の手動開始: 成功し、使用を cooldown へ記録する
    assert corner_rotation.run_manual(g, manager, ["paper-view"]) == "completed"
    ledger = state(make())
    assert any(row["corner"] == "paper" and row["source"] == "manual-reservation"
               for row in ledger["history"])
    assert not ledger.get("manual_pending")
    assert ledger["status"] == "ready"

    # cooldown 中でも2回目の手動開始は拒否されない
    assert corner_rotation.run_manual(g, manager, ["paper-view"]) == "completed"
    assert len(executor.calls) == 2

    # 記録は残るので、自動 rotation は interval 到達後も paper を選ばない
    clock[0] += DAY / 3 + 1
    before = len(executor.calls)
    result = make().tick()
    assert len(executor.calls) == before + 1
    assert result["corner"] != "paper"


def test_manual_start_still_refuses_disabled_corners_and_latches(setup, monkeypatch):
    from docich import corner_rotation

    g, _, _, executor, make = setup
    monkeypatch.setattr(corner_rotation, "CornerRotationManager", lambda _: make())
    manager = SimpleNamespace(path=g.state_dir / "paper_corner_manual.json")

    # cooldown を無視しても disabled/paused は選ばない（eligible gate は維持）
    # run_manual は毎回新しい manager を建てるため、クラス側の hook で擬似遮断する
    monkeypatch.setattr(type(make()), "_eligible",
                        lambda self: ([], {"paper": "disabled-or-paused"}))
    with pytest.raises(RotationError, match="no eligible manual corner"):
        corner_rotation.run_manual(g, manager, ["paper-view"])
    monkeypatch.undo()

    # latch 中は拒否（手動も fail-closed）
    executor.result = RuntimeError("boom")
    latched = make()
    with pytest.raises(RuntimeError):
        latched.tick()
    executor.result = "completed"
    with pytest.raises(RotationError, match="pending corner must finish"):
        corner_rotation.run_manual(g, manager, ["paper-view"])


def test_manual_only_corner_is_excluded_from_auto_but_can_be_queued(setup):
    _, _, _, executor, make = setup
    manual = Corner("tsuitate", "tsuitate", "tsuitate-view", manual_only=True)
    auto = Corner("retro", "game", "nsnake")
    manager = make([manual, auto])
    eligible, excluded = manager._eligible()
    assert eligible == ["retro"]
    assert excluded["tsuitate"] == "manual-only"
    queued = manager.queue_manual("tsuitate-view")
    assert queued["corner"] == "tsuitate"
    result = manager.tick()
    assert result["corner"] == "tsuitate"
    assert executor.calls[-1]["source"] == "manual"


def test_manual_queue_survives_restart_and_precedes_cooldown(setup):
    _, clock, _, executor, make = setup
    manager = make()
    # This corner was used just now, but owner manual requests bypass cooldown.
    initial = manager.load(clock[0])
    initial['history'] = [dict(corner='retro', at=clock[0], source='completion')]
    manager.save(initial)
    queued = manager.queue_manual('nsnake')
    assert manager.queue_manual('nsnake') == queued
    assert executor.calls == []
    result = make().tick()
    assert result['corner'] == 'retro'
    assert executor.calls[0]['request_id'] == queued['request_id']
    assert executor.calls[0]['source'] == 'manual'
    assert state(manager)['queued_manual'] is None
    assert state(manager)['pending'] is None


def test_manual_queue_preserves_live_reservation_and_waits_for_release(setup):
    _, clock, _, executor, make = setup
    manager = make()
    executor.result = 'queued'
    manager.tick()
    before = state(manager)['pending']
    other = next(c for c in manager.catalog if c.id != before['corner'])
    queued = manager.queue_manual(other.game)
    assert state(manager)['pending'] == before
    # Live resources owned by the earlier request prevent the queued start.
    manager.adapters[before['corner']].resources_released = lambda: False
    assert manager.tick()['reason'] == 'other-corner-needs-finish-or-recovery'
    assert len(executor.calls) == 1
    assert state(manager)['queued_manual'] == {k:queued[k] for k in ('corner','request_id')} | {'selected_at':clock[0]}
    manager.adapters[before['corner']].resources_released = lambda: True
    executor.result = 'completed'
    manager.tick()  # settles the existing request first
    assert executor.calls[-1]['request_id'] == before['request_id']
    manager.tick()
    assert executor.calls[-1]['request_id'] == queued['request_id']


def test_manual_queue_respects_pause_and_refuses_conflicting_request(setup):
    _, _, _, executor, make = setup
    manager = make()
    manager.queue_manual('nsnake')
    with pytest.raises(RotationError, match='already queued') as caught:
        manager.queue_manual('paper-view')
    assert caught.value.reason_code == 'manual_queue_conflict'
    manager.adapters['retro'].available = False
    assert manager.tick()['reason'] == 'queued-manual-disabled-or-paused'
    assert executor.calls == []
    assert state(manager)['queued_manual']['corner'] == 'retro'


def test_manual_queue_does_not_clear_recovery_latch(setup):
    _, clock, _, executor, make = setup
    manager = make()
    initial = manager.load(clock[0])
    initial.update(status='recovery_required', reason='execution-unverified')
    manager.save(initial)
    with pytest.raises(RotationError, match='recovery required') as caught:
        manager.queue_manual('nsnake')
    assert caught.value.reason_code == 'recovery_required'
    assert state(manager)['status'] == 'recovery_required'
    assert executor.calls == []


def test_manual_queue_is_available_while_execution_lock_is_held(setup):
    _, _, _, executor, make = setup
    owner = make()
    with owner.locked() as acquired:
        assert acquired
        request = make().queue_manual('nsnake')
        assert request['status'] == 'queued'
        assert owner._manual_queue_path.exists()
        assert executor.calls == []
    owner.tick()
    assert executor.calls[0]['request_id'] == request['request_id']
    assert not owner._manual_queue_path.exists()


def test_manual_queue_transfer_replay_is_idempotent(setup):
    _, clock, _, executor, make = setup
    manager = make()
    request = manager.queue_manual('nsnake')
    ledger = manager.load(clock[0])
    manager._import_manual_queue(ledger)
    assert manager.queue_manual('nsnake') == request
    # Simulate a crash after saving the transfer but before unlinking inbox.
    from docich.game_switch import atomic_write_json
    atomic_write_json(manager._manual_queue_path, ledger['queued_manual'])
    manager.tick()
    assert len(executor.calls) == 1
    assert executor.calls[0]['request_id'] == request['request_id']


def test_scheduled_manual_reserves_only_its_corner_before_trigger(setup):
    _, clock, _, executor, make = setup
    manager = make()
    trigger = clock[0] + 600
    scheduled = manager.queue_manual("nsnake", trigger_at=trigger)
    assert scheduled["status"] == "scheduled"
    assert scheduled["trigger_at"] == trigger
    assert manager._manual_queue_path.exists()

    # Automatic rotation keeps running, but never pre-runs the reserved corner.
    first = manager.tick()
    assert first["status"] == "ready"
    assert executor.calls[0].get("source") != "manual"
    assert executor.calls[0]["corner"] != "retro"
    assert manager._manual_queue_path.exists()

    clock[0] = trigger
    second = make().tick()
    assert second == {"status": "ready", "corner": "retro", "result": "completed"}
    assert executor.calls[-1]["source"] == "manual"
    assert executor.calls[-1]["request_id"] == scheduled["request_id"]
    assert executor.calls[-1]["trigger_at"] == trigger
    assert not manager._manual_queue_path.exists()


def test_scheduled_manual_is_the_next_due_when_no_other_auto_corner_exists(setup):
    _, clock, catalog, executor, make = setup
    manager = make([catalog[0]])
    trigger = clock[0] + 300
    manager.queue_manual("nsnake", trigger_at=trigger)

    outcome = manager.tick()

    assert outcome == {"status": "waiting", "reason": "scheduled-manual-not-due"}
    assert state(manager)["next_due_at"] == trigger
    assert executor.calls == []
    assert manager._manual_queue_path.exists()


def test_scheduled_manual_overdue_after_downtime_fires_once(setup):
    _, clock, catalog, executor, make = setup
    manager = make([catalog[0]])
    trigger = clock[0] + 60
    scheduled = manager.queue_manual("nsnake", trigger_at=trigger)
    clock[0] += 3600

    assert make().tick() == {"status": "ready", "corner": "retro", "result": "completed"}
    assert [c["request_id"] for c in executor.calls].count(scheduled["request_id"]) == 1

    # Same wall clock / next tick cannot replay the consumed request.
    make().tick()
    assert [c["request_id"] for c in executor.calls].count(scheduled["request_id"]) == 1


def test_scheduled_manual_duplicate_is_idempotent_but_time_change_conflicts(setup):
    _, clock, _, executor, make = setup
    manager = make()
    trigger = clock[0] + 600
    first = manager.queue_manual("nsnake", trigger_at=trigger)
    assert manager.queue_manual("nsnake", trigger_at=trigger) == first

    # Exact retries remain idempotent after the not-before time has arrived.
    clock[0] = trigger + 1
    assert manager.queue_manual("nsnake", trigger_at=trigger) == first

    with pytest.raises(RotationError, match="schedule is already queued") as changed:
        manager.queue_manual("nsnake", trigger_at=trigger + 60)
    assert changed.value.reason_code == "manual_queue_conflict"

    with pytest.raises(RotationError, match="schedule is already queued") as immediate:
        manager.queue_manual("nsnake")
    assert immediate.value.reason_code == "manual_queue_conflict"
    assert executor.calls == []


def test_scheduled_manual_can_be_cancelled_until_atomic_due_import(setup):
    _, clock, _, executor, make = setup
    manager = make()
    trigger = clock[0] + 600
    manager.queue_manual("nsnake", trigger_at=trigger)

    cancelled = manager.cancel_scheduled_manual("nsnake")
    assert cancelled == {"status": "cancelled", "corner": "retro", "trigger_at": trigger}
    assert not manager._manual_queue_path.exists()
    with pytest.raises(RotationError, match="not queued") as missing:
        manager.cancel_scheduled_manual("nsnake")
    assert missing.value.reason_code == "scheduled_request_missing"
    assert executor.calls == []


def test_scheduled_manual_due_import_is_no_longer_cancellable(setup):
    _, clock, _, _, make = setup
    manager = make()
    trigger = clock[0] + 60
    manager.queue_manual("nsnake", trigger_at=trigger)
    clock[0] = trigger
    ledger = manager.load(clock[0])
    assert manager._import_manual_queue(ledger, clock[0]) is None
    assert ledger["queued_manual"]["trigger_at"] == trigger

    with pytest.raises(RotationError, match="already imported") as imported:
        manager.cancel_scheduled_manual("nsnake")
    assert imported.value.reason_code == "scheduled_request_imported"


def test_scheduled_manual_rejects_past_and_timezone_naive_trigger(setup):
    _, clock, _, executor, make = setup
    manager = make()
    with pytest.raises(RotationError, match="in the past") as past:
        manager.queue_manual("nsnake", trigger_at=clock[0] - 1)
    assert past.value.reason_code == "scheduled_time_past"

    with pytest.raises(RotationError, match="invalid scheduled") as naive:
        manager.queue_manual("nsnake", trigger_at="2026-10-06T21:30:00")
    assert naive.value.reason_code == "invalid_scheduled_time"

    # Offset-aware input is normalized to an epoch before persistence.
    aware = manager.queue_manual("nsnake", trigger_at="2030-01-01T00:00:00+09:00")
    raw = json.loads(manager._manual_queue_path.read_text())
    assert type(raw["trigger_at"]) is float
    assert aware["trigger_at"] == raw["trigger_at"]
    assert executor.calls == []


def test_scheduled_manual_rechecks_eligibility_when_due(setup):
    _, clock, _, executor, make = setup
    manager = make()
    trigger = clock[0] + 60
    manager.queue_manual("nsnake", trigger_at=trigger)
    clock[0] = trigger
    manager.adapters["retro"].available = False

    outcome = manager.tick()

    assert outcome == {"status": "waiting", "reason": "queued-manual-disabled-or-paused"}
    assert state(manager)["queued_manual"]["corner"] == "retro"
    assert state(manager)["queued_manual"]["trigger_at"] == trigger
    assert executor.calls == []


@pytest.mark.parametrize('manual', [False, True])
def test_manual_queue_deduplicates_existing_same_corner_reservation(setup, manual):
    _, clock, _, executor, make = setup
    import uuid
    manager = make()
    initial = manager.load(clock[0])
    request = dict(corner='retro', selected_at=clock[0], request_id=str(uuid.uuid4()))
    if manual:
        request['state_file'] = 'retro_corner.json'
        initial['manual_pending'] = request
    else:
        request['phase'] = 'dispatched'
        initial['pending'] = request
    initial['status'] = 'running'
    manager.save(initial)
    result = manager.queue_manual('nsnake')
    assert result['request_id'] == request['request_id']
    assert not manager._manual_queue_path.exists()
    assert executor.calls == []


def test_reconcile_settled_at_is_clamped_to_tick_now():
    """#1064: a reconcile that writes completed_at a few ms after the tick's
    now must not latch adapter-timestamp. The settled_at is clamped to the
    tick's now so the observation never sees a future timestamp."""
    from types import SimpleNamespace
    from docich import corner_rotation

    g = SimpleNamespace(state_dir=None, config_path=None)
    manager = corner_rotation.CornerRotationManager.__new__(corner_rotation.CornerRotationManager)
    manager.g = g
    manager.catalog = {}
    manager.cooldown_seconds = 86400
    manager.lock = SimpleNamespace()
    manager.adapters = {}

    tick_now = 1700000000.0
    reconcile_now = tick_now + 0.0012  # 1.2ms after the tick's now

    class FakeClock:
        def __call__(self):
            return reconcile_now

    manager.clock = FakeClock()

    class FakeAdapter:
        def reconcile_failed_start(self, request_id, state_file=None):
            return True

        def resources_released(self):
            return True

    reservation = {"request_id": "req-1", "state_file": "/tmp/state.json"}
    settled = manager._reconcile_failed_start(
        FakeAdapter(), reservation, manual=True, now=tick_now
    )
    assert settled == tick_now


def test_resume_queue_is_explicit_single_request_before_normal_dispatch(setup):
    from unittest import mock
    g, clock, catalog, executor, make=setup
    item=Corner('hanjuku-hero','game','hanjuku-hero')
    manager=make([item])
    with mock.patch('docich.config.load_game',return_value=object()), mock.patch('docich.hanjuku_resume.prepare') as prepare, mock.patch('docich.hanjuku_resume.publish'):
        request=manager.queue_manual('hanjuku-hero',resume_latest=True)
        assert request['status']=='queued' and not executor.calls
        prepare.assert_called_once()
        assert prepare.call_args.args[2]['request_id']==request['request_id']
        assert manager.queue_manual('hanjuku-hero',resume_latest=True)==request
        prepare.assert_called_once()
        with pytest.raises(RotationError):manager.queue_manual('hanjuku-hero')
        manager.tick()
    assert executor.calls[0]['request_id']==request['request_id']
    assert executor.calls[0]['resume_latest'] is True
    assert executor.calls[0]['source']=='manual'


def test_failed_preservation_does_not_queue_fresh_game(setup):
    from unittest import mock
    g, clock, catalog, executor, make=setup
    manager=make([Corner('hanjuku-hero','game','hanjuku-hero')])
    with mock.patch('docich.config.load_game',return_value=object()), mock.patch('docich.hanjuku_resume.prepare',side_effect=RuntimeError('save failed')):
        with pytest.raises(RuntimeError):manager.queue_manual('hanjuku-hero',resume_latest=True)
    assert not manager._manual_queue_path.exists() and not executor.calls


@pytest.mark.parametrize('game,trigger', [('nsnake',None),('hanjuku-hero',1000001)])
def test_resume_rejects_unrelated_or_scheduled_requests(setup,game,trigger):
    *_,make=setup
    with pytest.raises(RotationError):make().queue_manual(game,resume_latest=True,trigger_at=trigger)


def test_paper_adapter_has_no_retro_style_failed_start_reconcile(tmp_path):
    from docich.corner_adapters import GameCornerAdapter
    from docich.corner_adapters import PaperCornerAdapter

    adapter = PaperCornerAdapter.__new__(PaperCornerAdapter)
    adapter.g = SimpleNamespace(state_dir=tmp_path)
    adapter.corner = Corner("paper", "paper", "paper-view")
    # FastPaperCornerManager has no `reconcile_failed_rotation_start`.
    adapter.manager = SimpleNamespace(path=tmp_path / "paper_corner.json")

    # PAPER terminalizes through `reconcile_terminal_failures` on the next tick;
    # it must answer the recovery request instead of raising (the inherited
    # retro-style lookup has no entry to call).
    assert adapter.reconcile_failed_start("11111111-1111-4111-8111-111111111111") is False
    assert adapter.reconcile_failed_start(
        "11111111-1111-4111-8111-111111111111",
        state_file="paper_corner_manual.json") is False
    with pytest.raises(AttributeError):
        GameCornerAdapter.reconcile_failed_start(adapter, "11111111-1111-4111-8111-111111111111")


def test_queued_manual_cancel_removes_inbox_request(setup):
    g, clock, _, executor, make = setup
    manager = make()
    manager.queue_manual('nsnake')
    review = manager.cancel_queued_manual('nsnake')
    assert review['status'] == 'eligible' and review['location'] == 'inbox'
    assert review['fingerprint'] and review['corner'] == 'retro'
    outcome = manager.cancel_queued_manual('nsnake', apply=True,
                                           expected=review['fingerprint'])
    assert outcome['status'] == 'cancelled' and outcome['location'] == 'inbox'
    assert not (Path(g.state_dir) / 'corner_manual_queue.json').exists()
    assert state(manager)['last_queued_manual_cancel']['reservation']['corner'] == 'retro'
    with pytest.raises(RotationError) as caught:
        manager.cancel_queued_manual('nsnake')
    assert caught.value.reason_code == 'queued_request_missing'
    assert executor.calls == []


def test_queued_manual_cancel_removes_imported_ledger_entry(setup):
    g, clock, _, executor, make = setup
    manager = make()
    executor.result = 'queued'
    manager.tick()
    live = state(manager)['pending']
    manager.queue_manual('paper-view')
    st = manager.load(clock[0])
    manager._import_manual_queue(st)
    assert state(manager)['queued_manual']['corner'] == 'paper'
    review = make().cancel_queued_manual('paper-view')
    assert review['location'] == 'ledger'
    outcome = make().cancel_queued_manual('paper-view', apply=True,
                                          expected=review['fingerprint'])
    assert outcome['status'] == 'cancelled'
    after = state(manager)
    assert after['queued_manual'] is None
    assert after['pending']['request_id'] == live['request_id']
    executor.result = 'completed'
    assert executor.calls[-1]['request_id'] == live['request_id']


def test_queued_manual_cancel_records_intent_while_execution_lock_held(setup):
    _, _, _, _, make = setup
    owner = make()
    owner.queue_manual('nsnake')
    with owner.locked() as acquired:
        assert acquired
        busy = make()
        review = busy.cancel_queued_manual('nsnake')
        assert review['status'] == 'eligible'
        assert review['via'] == 'intent'
        outcome = busy.cancel_queued_manual('nsnake', apply=True,
                                            expected=review['fingerprint'])
        assert outcome['status'] == 'cancel_requested'
    assert owner._manual_queue_path.exists()
    assert state(owner)['queued_manual_cancel']['expected'] == review['fingerprint']


def test_queued_manual_cancel_intent_commits_on_next_free_tick(setup):
    _, _, _, _, make = setup
    owner = make()
    owner.queue_manual('nsnake')
    with owner.locked() as acquired:
        assert acquired
        busy = make()
        review = busy.cancel_queued_manual('nsnake')
        outcome = busy.cancel_queued_manual('nsnake', apply=True,
                                            expected=review['fingerprint'])
        assert outcome['status'] == 'cancel_requested'
    after = make().tick()
    ledger = state(make())
    assert ledger['queued_manual'] is None
    assert ledger['queued_manual_cancel'] is None
    assert (ledger['last_queued_manual_cancel']['reason']
            == 'owner-cancelled-queued-reservation-cancelled')
    assert ledger['pending'] is None
    assert not owner._manual_queue_path.exists()


def test_future_manual_cancel_commits_before_freezing_the_next_round(setup):
    _, clock, _, executor, make = setup
    owner = make()
    owner.queue_manual('nsnake', trigger_at=clock[0] + 3600)
    with owner.locked() as acquired:
        assert acquired
        busy = make()
        review = busy.cancel_queued_manual('nsnake')
        outcome = busy.cancel_queued_manual(
            'nsnake', apply=True, expected=review['fingerprint'])
        assert outcome['status'] == 'cancel_requested'

    make().tick()

    ledger = state(owner)
    assert ledger['queued_manual_cancel'] is None
    assert ledger['queued_manual'] is None
    assert not owner._manual_queue_path.exists()
    assert executor.calls and executor.calls[0].get('source') != 'manual'
    round_corners = set(ledger['timetable']['entries'])
    round_corners.add(executor.calls[0]['corner'])
    assert round_corners == {'retro', 'paper', 'meriken'}


def test_queued_manual_cancel_intent_refuses_changed_reservation(setup):
    _, _, _, _, make = setup
    owner = make()
    owner.queue_manual('nsnake')
    with owner.locked() as acquired:
        assert acquired
        busy = make()
        review = busy.cancel_queued_manual('nsnake')
        outcome = busy.cancel_queued_manual('nsnake', apply=True,
                                            expected=review['fingerprint'])
        assert outcome['status'] == 'cancel_requested'
    # Re-queue a different reservation before the intent commits.
    owner._manual_queue_path.unlink()
    owner.queue_manual('paper-view')
    make().tick()
    ledger = state(make())
    assert ledger['queued_manual_cancel'] is None
    cancel = ledger['last_queued_manual_cancel']
    assert cancel['reason'] == 'owner-cancelled-queued-reservation-reservation_changed'
    # The refused intent names the re-queued reservation it declined to drop;
    # that same reservation then dispatched normally through the tick.
    assert cancel['reservation']['corner'] == 'paper'
    dispatched = (ledger.get('pending') or {}).get('request_id') or \
        (ledger.get('last_result') or {}).get('request_id')
    assert dispatched == cancel['reservation']['request_id']


def test_queued_manual_cancel_requires_reviewed_fingerprint(setup):
    _, _, _, _, make = setup
    manager = make()
    manager.queue_manual('nsnake')
    with pytest.raises(RotationError) as caught:
        manager.cancel_queued_manual('nsnake', apply=True)
    assert caught.value.reason_code == 'expected_reservation_required'
    review = manager.cancel_queued_manual('nsnake')
    with pytest.raises(RotationError) as caught:
        manager.cancel_queued_manual('nsnake', apply=True, expected='0' * 64)
    assert caught.value.reason_code == 'reservation_changed'
    assert manager._manual_queue_path.exists()


def test_queued_manual_cancel_refuses_dispatched_request(setup):
    _, clock, _, executor, make = setup
    manager = make()
    request = manager.queue_manual('nsnake')
    executor.result = 'queued'
    manager.tick()
    assert state(manager)['pending']['request_id'] == request['request_id']
    with pytest.raises(RotationError) as caught:
        manager.cancel_queued_manual('nsnake')
    assert caught.value.reason_code == 'queued_request_missing'
    executor.result = 'completed'


def test_hanjuku_resume_discard_unclaimed(setup):
    g, clock, _, _, make = setup
    import uuid as _uuid
    from docich import hanjuku_resume
    from docich.game_switch import atomic_write_json
    rid = str(_uuid.uuid4())
    assert hanjuku_resume.discard_unclaimed(g, rid) == 'absent'
    root = Path(g.state_dir) / 'hanjuku-resume'
    root.mkdir(parents=True, exist_ok=True)
    atomic_write_json(root / hanjuku_resume.REQUEST_FILE,
                      dict(schema=1, status='queued', request_id=rid,
                           corner='hanjuku-hero', selected_at=clock[0]))
    sealed = root / (rid + '.state')
    sealed.write_bytes(b'x')
    assert hanjuku_resume.discard_unclaimed(g, rid) == 'removed'
    assert not (root / hanjuku_resume.REQUEST_FILE).exists()
    assert not sealed.exists()
    atomic_write_json(root / hanjuku_resume.REQUEST_FILE,
                      dict(schema=1, status='claimed', request_id=rid,
                           corner='hanjuku-hero'))
    from docich.adapters.base import AdapterError
    with pytest.raises(AdapterError):
        hanjuku_resume.discard_unclaimed(g, rid)
    atomic_write_json(root / hanjuku_resume.REQUEST_FILE,
                      dict(schema=1, status='queued', request_id=str(_uuid.uuid4()),
                           corner='hanjuku-hero'))
    with pytest.raises(AdapterError):
        hanjuku_resume.discard_unclaimed(g, rid)


def test_preparent_individual_text_game_identities_migrate_to_pinned_parent(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    manager = CornerRotationManager(g)
    request_id = "12345678-1234-5678-1234-567812345678"
    ledger = {
        "schema_version": 1,
        "seed": "migration-seed",
        "slot": 3,
        "last_seen_at": 1000.0,
        "next_due_at": 1000.0,
        "last_slot_at": 990.0,
        "history": [{"corner": "nsnake", "at": 990.0, "source": "auto"}],
        "pending": {
            "corner": "nsnake", "phase": "dispatched", "request_id": request_id,
            "selected_at": 995.0,
        },
        "manual_pending": None,
        "queued_manual": None,
        "status": "running",
        "known_corners": {
            "nsnake": {"id": "nsnake", "adapter": "game", "game": "nsnake"},
            "text-game": {"id": "text-game", "adapter": "text_game", "game": "text-game"},
        },
        "failed_corners": [{
            "corner": "nsnake", "request_id": request_id, "at": 998.0,
            "resolution": "released-unverified",
        }],
        "released_requests": {"nsnake": {"request_id": request_id, "at": 998.0}},
    }
    manager.path.write_text(json.dumps(ledger))

    migrated = manager.load(1000.0)

    assert migrated["pending"]["corner"] == "text-game"
    assert migrated["pending"]["game"] == "nsnake"
    assert migrated["history"][0]["corner"] == "text-game"
    assert migrated["history"][0]["game"] == "nsnake"
    assert migrated["failed_corners"][0]["corner"] == "text-game"
    assert migrated["failed_corners"][0]["game"] == "nsnake"
    assert list(migrated["released_requests"]) == ["text-game"]
    assert "nsnake" not in migrated["known_corners"]


def test_preparent_manual_inbox_migrates_to_pinned_text_parent(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    manager = CornerRotationManager(g)
    request = {
        "corner": "nsnake",
        "request_id": "12345678-1234-5678-1234-567812345678",
        "selected_at": 1000.0,
    }
    (tmp_path / "corner_manual_queue.json").write_text(json.dumps(request))

    migrated = manager._read_manual_queue()

    assert migrated["corner"] == "text-game"
    assert migrated["game"] == "nsnake"


def test_text_game_pin_outside_parent_is_rejected(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    manager = CornerRotationManager(g)
    ledger = {
        "schema_version": 1, "seed": "migration-seed", "slot": 0,
        "last_seen_at": 1000.0, "next_due_at": 1000.0, "last_slot_at": None,
        "history": [], "manual_pending": None, "queued_manual": None,
        "pending": {
            "corner": "text-game", "game": "nethack", "phase": "selected",
            "request_id": "12345678-1234-5678-1234-567812345678",
            "selected_at": 999.0,
        },
        "status": "running",
    }
    manager.path.write_text(json.dumps(ledger))

    with pytest.raises(RotationError, match="does not belong"):
        manager.load(1000.0)


def test_text_game_manual_queue_rejects_a_paused_pinned_subgame(tmp_path, monkeypatch):
    from docich.retro_corner import RetroCornerManager

    g = replace(load_global(ROOT, ROOT / "config/docich.soren-live.toml"), state_dir=tmp_path)
    monkeypatch.setattr(RetroCornerManager, "_executable_exists", staticmethod(lambda _: True))
    paused = tmp_path / "corners" / "nsnake.paused"
    paused.parent.mkdir(parents=True)
    paused.write_text("")
    manager = CornerRotationManager(g)

    with pytest.raises(RotationError, match="no unique eligible manual corner"):
        manager.queue_manual("nsnake")
    assert manager.queue_manual("bastet")["corner"] == "text-game"



def test_text_game_retired_observer_matches_owned_subgames(tmp_path):
    from docich.corner_adapters import RetiredCornerObserver

    g = load_global(tmp_path)
    g.state_dir.mkdir(parents=True, exist_ok=True)
    (g.state_dir / "retro_corner.json").write_text(json.dumps({
        "status": "completed", "game": "nsnake",
    }))
    (g.state_dir / "retro_corner_manual.json").write_text(json.dumps({
        "status": "active", "game": "hanjuku-hero",
    }))
    observer = RetiredCornerObserver(g, {
        "id": "text-game", "adapter": "text_game", "game": "text-game",
        "games": ["ninvaders", "nsnake", "bastet"],
    })

    assert [state["game"] for state in observer.observations()] == ["nsnake"]
    assert [pair[1].name for pair in observer.improvement_path_sets()] == [
        "corner_improve_ninvaders.json", "corner_improve_nsnake.json", "corner_improve_bastet.json"]


def test_retired_chart_catalog_row_is_ignored_for_old_configs(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[corner_rotation]\ncorners=[\n"
        '{id="chart-659",adapter="chart",game="chart-659",enabled=true,audio_enabled=true},\n'
        '{id="nsnake",adapter="game",game="nsnake"}\n'
        "]\n[paths]\nstate_dir=\"run\"\n",
        encoding="utf-8",
    )
    catalog = load_catalog(load_global(tmp_path, path))
    assert [corner.id for corner in catalog] == ["nsnake"]
    assert all(corner.adapter != "chart" for corner in catalog)

    path.write_text(
        '[corner_rotation]\ncorners=[{id="removed",adapter="retired-unknown",game="retired-unknown"}]\n'
        '[paths]\nstate_dir="run"\n',
        encoding="utf-8",
    )
    with pytest.raises(CornerCatalogError, match="unsupported corner adapter"):
        load_catalog(load_global(tmp_path, path))


def _legacy_chart_ledger(**overrides):
    import uuid

    ledger = {
        "schema_version": 1,
        "seed": "legacy-chart-seed",
        "slot": 0,
        "last_seen_at": 1000.0,
        "next_due_at": 1000.0,
        "last_slot_at": None,
        "history": [],
        "pending": None,
        "manual_pending": None,
        "queued_manual": None,
        "status": "ready",
        "known_corners": {
            "chart-659": {"id": "chart-659", "adapter": "chart", "game": "chart-659"},
        },
    }
    ledger.update(overrides)
    if ledger["pending"] is not None and "request_id" not in ledger["pending"]:
        ledger["pending"]["request_id"] = str(uuid.uuid4())
    return ledger


def test_retired_chart_legacy_state_and_ledger_do_not_wedge_rotation(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[corner_rotation]\nenabled=true\n[paths]\nstate_dir="run"\n',
        encoding="utf-8",
    )
    g = load_global(tmp_path, path)
    g.state_dir.mkdir(parents=True)
    (g.state_dir / "chart_corner_659_runtime.json").write_text(json.dumps({
        "schema_version": 1,
        "game": "chart-659",
        "status": "active",
        "started_at": 900.0,
        "chart_runtime_identity": {
            "game": "chart-659", "runtime_id": "g1-abcdef12",
            "generation": 1, "lease_id": "legacy-lease",
        },
    }), encoding="utf-8")
    executor = Executor()
    manager = CornerRotationManager(
        g, clock=lambda: 1000.0, seed="legacy-chart-seed",
        catalog=[Corner("nsnake", "game", "nsnake")],
        adapter_factory=Adapter, executor=executor,
    )
    manager.path.write_text(json.dumps(_legacy_chart_ledger()), encoding="utf-8")

    result = manager.tick()

    assert result["status"] == "ready"
    assert executor.calls[0]["corner"] == "nsnake"
    assert state(manager)["known_corners"]["chart-659"]["adapter"] == "chart"


def test_retired_chart_old_requests_are_released_without_exception(tmp_path):
    import uuid

    path = tmp_path / "config.toml"
    path.write_text(
        '[corner_rotation]\nenabled=true\n[paths]\nstate_dir="run"\n',
        encoding="utf-8",
    )
    g = load_global(tmp_path, path)
    g.state_dir.mkdir(parents=True)
    executor = Executor()
    manager = CornerRotationManager(
        g, clock=lambda: 1000.0, seed="legacy-chart-seed",
        catalog=[Corner("nsnake", "game", "nsnake")],
        adapter_factory=Adapter, executor=executor,
    )
    request_id = str(uuid.uuid4())
    manager.path.write_text(json.dumps(_legacy_chart_ledger(
        status="running",
        pending={"corner": "chart-659", "phase": "dispatched",
                 "request_id": request_id, "selected_at": 900.0},
        queued_manual={"corner": "chart-659", "request_id": str(uuid.uuid4()),
                       "selected_at": 900.0},
    )), encoding="utf-8")
    (g.state_dir / "corner_manual_queue.json").write_text(json.dumps({
        "corner": "chart-659", "request_id": str(uuid.uuid4()),
        "selected_at": 900.0,
    }), encoding="utf-8")

    loaded = manager.load(1000.0)

    assert loaded["pending"] is None and loaded["queued_manual"] is None
    assert loaded["status"] == "waiting"
    result = manager.tick()
    assert result["status"] == "ready"
    assert executor.calls[0]["corner"] == "nsnake"
    assert not (g.state_dir / "corner_manual_queue.json").exists()


def test_retired_chart_corrupt_legacy_state_does_not_break_rotation(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[corner_rotation]\nenabled=true\n[paths]\nstate_dir="run"\n',
        encoding="utf-8",
    )
    g = load_global(tmp_path, path)
    g.state_dir.mkdir(parents=True)
    (g.state_dir / "chart_corner_659_runtime.json").write_text("not-json", encoding="utf-8")
    executor = Executor()
    manager = CornerRotationManager(
        g, clock=lambda: 1000.0, seed="legacy-chart-seed",
        catalog=[Corner("nsnake", "game", "nsnake")],
        adapter_factory=Adapter, executor=executor,
    )
    result = manager.tick()
    assert result["status"] == "ready"
    assert executor.calls[0]["corner"] == "nsnake"


def test_retired_chart_game_switch_adapter_is_teardown_only(tmp_path):
    import uuid

    from docich.adapters import make_coordinator_adapter
    from docich.adapters.base import AdapterError
    from docich.game_switch import RuntimeSpec
    from docich.naming import runtime_names

    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    g = SimpleNamespace(
        state_dir=tmp_path / "run",
        config_path=tmp_path / "docich.toml",
        repo_root=ROOT,
        display=SimpleNamespace(
            name=":98", width=1280, height=720,
            viewport_x=0, viewport_y=90, viewport_width=960, viewport_height=540,
        ),
    )
    names = runtime_names(1)
    spec = RuntimeSpec(
        game="chart-659", adapter="program", generation=1,
        runtime_id="g1-abcdef12", lease_id=str(uuid.uuid4()),
        runtime_dir=tmp_path / "run" / "runtimes" / "g1-abcdef12",
        game_window=names.game_window, agent_window=names.agent_window,
        adapter_session=names.adapter_session,
    )
    adapter = make_coordinator_adapter(g, spec)
    assert adapter.name == "program"
    with pytest.raises(AdapterError):
        adapter.preflight(1000.0, None)
    with pytest.raises(AdapterError):
        adapter.materialize_runtime(1000.0, None)


def test_observe_appends_terminal_occupancy_once(setup):
    g, clock, _, _, make = setup
    manager = make()
    state = manager.load(clock[0])
    manager.adapters["paper"].states = [{
        "status": "completed",
        "rotation_request_id": "req-paper-occupancy",
        "started_at": clock[0] - 240.0,
        "completed_at": clock[0],
    }]

    assert manager._observe(state, clock[0]) is False
    path = Path(g.state_dir) / "corner_occupancy.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["corner"] == "paper"
    assert rows[0]["request_id"] == "req-paper-occupancy"
    assert rows[0]["started_at"] == clock[0] - 240.0
    assert rows[0]["ended_at"] == clock[0]

    assert manager._observe(state, clock[0] + 1.0) is False
    rows_again = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows_again == rows


def test_occupancy_log_failure_does_not_block_observe(setup, monkeypatch, capsys):
    import docich.corner_rotation as rotation_module

    g, clock, _, _, make = setup
    manager = make()
    state = manager.load(clock[0])
    manager.adapters["paper"].states = [{
        "status": "completed",
        "rotation_request_id": "req-paper-occupancy-error",
        "started_at": clock[0] - 240.0,
        "completed_at": clock[0],
    }]

    def fail_append(*args, **kwargs):
        raise OSError("injected occupancy write failure")

    monkeypatch.setattr(rotation_module, "append_terminal_observation", fail_append)
    assert manager._observe(state, clock[0]) is False
    assert "occupancy log failed: OSError" in capsys.readouterr().err


def test_running_slot_restores_a_vanished_broadcast_yield(setup, monkeypatch):
    """2026-12-24: the yield was cleared mid-corner and stayed off."""
    import threading
    from docich import corner_rotation as rotation_module

    manager = setup[4]()
    pending = {'corner': 'hanjuku-speedrun', 'request_id': 'r1'}
    seen, called = [], threading.Event()

    def reconcile(state, **_kwargs):
        seen.append(state)
        called.set()

    monkeypatch.setattr(rotation_module, 'HEARTBEAT_INTERVAL_S', 0.01)
    monkeypatch.setattr(manager, '_reconcile_broadcast_yield', reconcile)
    with manager._slot_heartbeat(pending):
        assert called.wait(5)
    assert seen[0] == {'pending': pending}


def test_suite_never_points_at_the_production_yield_control():
    from docich import yield_driver

    assert yield_driver.DEFAULT_CONTROL_SCRIPT.startswith('/nonexistent/')
    assert yield_driver.deactivate_yield().ok is False
