"""Teardown-only compatibility adapter for a pre-retirement chart-659 runtime.

The chart commentary corner was removed from the corner catalog. An existing
GameSwitch canonical state written before that retirement can still name
``chart-659``; the coordinator must be able to resolve and clean up that old
view instead of failing with an unknown-game error. This adapter never starts
the retired view again: preflight/materialize/readiness fail closed, while the
inherited ownership-checked cleanup and liveness helpers remain available.
"""
from __future__ import annotations

from ..config import GameAgentConfig, GameConfig, GameLifecycleConfig
from .base import AdapterError
from .cli_game import CliCoordinatorAdapter

VIEW_NAME = "chart-659"


def retired_chart_view_game_config() -> GameConfig:
    return GameConfig(
        name=VIEW_NAME,
        title="チャート解説コーナー（廃止）",
        adapter="program",
        raw={"cli": {"cols": 80, "rows": 24, "font": "monospace", "font_size": 18}},
        agent=GameAgentConfig(enabled=False),
        lifecycle=GameLifecycleConfig(require_round_boundary=False),
    )


class RetiredChartProgramViewAdapter(CliCoordinatorAdapter):
    """Resolve an old chart-659 view only for teardown/recovery."""

    name = "program"

    def __init__(self, g, spec):
        super().__init__(g, retired_chart_view_game_config(), spec)
        self.agent_enabled = False
        self.requires_round_boundary = False
        self.request_round_boundary = None
        self.cancel_round_boundary = None

    @staticmethod
    def _retired(*_args, **_kwargs):
        raise AdapterError("chart-659 コーナーは廃止済みです")

    preflight = _retired
    materialize_runtime = _retired
    readiness = _retired

    def _game_command(self):
        self._retired()

    def _viewer_command(self):
        self._retired()


def make_retired_chart_view_adapter(g, spec):
    if spec.game != VIEW_NAME:
        raise AdapterError(f"retired chart view is not registered for {spec.game}")
    return RetiredChartProgramViewAdapter(g, spec)
