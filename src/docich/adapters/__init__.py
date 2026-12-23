"""Lazy adapter registry: resolve game.adapter -> Adapter subclass by import path."""
from __future__ import annotations

import importlib

from .base import Adapter, AdapterContext, AdapterError, Observation
from ..config import load_game
from ..game_switch import RuntimeSpec
from ..state import State
from ..tmux import Tmux
from ..xkit import XKit

_REGISTRY = {
    "retroarch": "docich.adapters.retroarch:RetroArchAdapter",
    "cli": "docich.adapters.cli_game:CliGameAdapter",
    "browser": "docich.adapters.browser:BrowserAdapter",
    "native": "docich.adapters.native_x11:NativeX11Adapter",
}

# P2: runtime-aware adapters for the GameSwitchCoordinator (design v2 §4).
_COORDINATOR_REGISTRY = {
    "cli": "docich.adapters.cli_game:CliCoordinatorAdapter",
    "retroarch": "docich.adapters.retroarch:RetroArchCoordinatorAdapter",
    "browser": "docich.adapters.browser:BrowserCoordinatorAdapter",
    "native": "docich.adapters.native_x11:NativeX11CoordinatorAdapter",
    "soren": "docich.adapters.soren:SorenCoordinatorAdapter",
    "soren91": "docich.adapters.soren91_graceful:Soren91GracefulCoordinatorAdapter",
}


def make_adapter(g, game, *, state=None, tmux=None, xkit=None, fence=None) -> Adapter:
    spec = _REGISTRY.get(game.adapter)
    if spec is None:
        raise AdapterError(
            f"未知のアダプタです: {game.adapter} (使用可能: {', '.join(sorted(_REGISTRY))})"
        )
    module_name, _, class_name = spec.partition(":")

    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise AdapterError(
            f"アダプタ '{game.adapter}' は未実装です ({module_name} の import に失敗: {exc})"
        ) from exc

    try:
        adapter_cls = getattr(module, class_name)
    except AttributeError as exc:
        raise AdapterError(
            f"アダプタ '{game.adapter}' の実装が不正です ({module_name} に {class_name} がありません)"
        ) from exc

    if state is None:
        state = State(g)
    if tmux is None:
        tmux = Tmux()
    if xkit is None:
        xkit = XKit(g.display.name)

    ctx = AdapterContext(g=g, game=game, state=state, tmux=tmux, xkit=xkit, fence=fence)
    return adapter_cls(ctx)


def make_coordinator_adapter(g, spec: RuntimeSpec):
    """Resolve a game's runtime-aware adapter bound to ``spec``.

    The game definition is loaded from ``spec.game`` and the adapter kind is
    taken from ``[game].adapter``.  An unknown or not-yet-runtime-aware kind
    fails closed with AdapterError.
    """
    # Reserved program views are not games and must survive coordinator
    # recovery/restoration initiated by a different corner.
    if spec.game == "external-video-view":
        from .external_video_program import make_external_video_adapter
        return make_external_video_adapter(g, spec)
    if spec.game in ("stock-paper-view", "fx-paper-view"):
        from ..trading.markets.program import make_market_view_adapter
        return make_market_view_adapter(g, spec)
    if spec.game == "paper-view":
        from .program import make_program_view_adapter
        return make_program_view_adapter(g, spec)
    if spec.game == "weather-view":
        from .weather_program import make_weather_view_adapter
        return make_weather_view_adapter(g, spec)
    if spec.game == "chart-659":
        # Retired view: keep a teardown-only adapter so an older persisted
        # GameSwitch runtime can be stopped/recovered without an import error.
        from .retired_chart_program import make_retired_chart_view_adapter
        return make_retired_chart_view_adapter(g, spec)
    if spec.game == "tsuitate-view":
        from .tsuitate_program import make_tsuitate_view_adapter
        return make_tsuitate_view_adapter(g, spec)
    if spec.game == "yosou-view":
        from .yoso_program import make_yoso_view_adapter
        return make_yoso_view_adapter(g, spec)
    if spec.game == "watch-streak-view":
        from .watch_streak_program import make_watch_streak_view_adapter
        return make_watch_streak_view_adapter(g, spec)
    if spec.game == "doushi-view":
        from .doushi_program import make_doushi_view_adapter
        return make_doushi_view_adapter(g, spec)
    if spec.game == "othello-view":
        from .othello_program import make_othello_view_adapter
        return make_othello_view_adapter(g, spec)
    if spec.game == "puyo-view":
        from .puyo_program import make_puyo_view_adapter
        return make_puyo_view_adapter(g, spec)
    if spec.game == "mystery-view":
        from .mystery_program import make_mystery_view_adapter
        return make_mystery_view_adapter(g, spec)
    if spec.game == "trpg-view":
        from .trpg_program import make_trpg_view_adapter
        return make_trpg_view_adapter(g, spec)
    if spec.game == "lawsim-view":
        from .lawsim_program import make_lawsim_view_adapter
        return make_lawsim_view_adapter(g, spec)
    if spec.game == "jiji-news-view":
        from .jiji_news_program import make_jiji_news_view_adapter
        return make_jiji_news_view_adapter(g, spec)
    if spec.game == "ai-civilization-observer-view":
        from .ai_civ_observer_program import make_ai_civ_observer_view_adapter
        return make_ai_civ_observer_view_adapter(g, spec)
    if spec.game == "research-paper-view":
        from .research_paper_program import make_research_paper_view_adapter
        return make_research_paper_view_adapter(g, spec)
    if spec.game.endswith("-view"):
        # data-driven program views for every new_corner_runtime corner (#5584)
        from ..new_corner_runtime import CORNER_SPECS
        if spec.game.removesuffix("-view") in CORNER_SPECS:
            from .new_corner_program import make_new_corner_view_adapter
            return make_new_corner_view_adapter(g, spec)
    game = load_game(g, spec.game)
    # NetHack remains a normal CLI game for legacy obs/send and for existing
    # installations.  The save-safe coordinator lifecycle is an explicit
    # per-game opt-in so merely naming a CLI game "nethack" never changes its
    # process contract or starts requiring distro-specific save paths.
    if spec.game == "nethack" and game.adapter == "cli":
        nethack_raw = game.raw.get("nethack") if isinstance(game.raw, dict) else None
        if nethack_raw is not None and not isinstance(nethack_raw, dict):
            raise AdapterError("[nethack] はtableである必要があります")
        if isinstance(nethack_raw, dict):
            persistent_run = nethack_raw.get("persistent_run", False)
            if type(persistent_run) is not bool:
                raise AdapterError("nethack.persistent_run はtrue/falseで指定してください")
            if persistent_run:
                from .nethack import NethackCoordinatorAdapter
                return NethackCoordinatorAdapter(g, game, spec)
    spec_name = _COORDINATOR_REGISTRY.get(game.adapter)
    if spec_name is None:
        raise AdapterError(
            f"adapter '{game.adapter}' はまだ runtime-aware 化されていません "
            f"(対応: {', '.join(sorted(_COORDINATOR_REGISTRY))})"
        )
    module_name, _, class_name = spec_name.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise AdapterError(
            f"アダプタ '{game.adapter}' は未実装です ({module_name} の import に失敗: {exc})"
        ) from exc
    try:
        adapter_cls = getattr(module, class_name)
    except AttributeError as exc:
        raise AdapterError(
            f"アダプタ '{game.adapter}' の実装が不正です ({module_name} に {class_name} がありません)"
        ) from exc
    return adapter_cls(g, game, spec)


__all__ = [
    "Adapter",
    "AdapterContext",
    "AdapterError",
    "Observation",
    "make_adapter",
    "make_coordinator_adapter",
]
