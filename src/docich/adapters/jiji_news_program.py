"""Generation-owned shared-viewport program view for the 時事ニュースコーナー."""
from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from ..config import GameAgentConfig, GameConfig, GameLifecycleConfig
from ..game_switch import DeadlineExceededError, ReadinessTimeoutError, RuntimeSpec, atomic_write_json
from ..jiji_news_briefing import generate_briefing, web_material_collector
from ..jiji_news_corner import BRIEFING_DIRNAME, PAYLOAD_FILENAME
from ..jiji_news_view import DEFAULT_PORT, VIEW_NAME
from .base import AdapterError
from .cli_game import CliCoordinatorAdapter
from .program import ProgramViewAdapter, broadcast_browser_command, broadcast_view_session_env

READY_PATH = "/api/jiji-news"


def jiji_news_view_game_config() -> GameConfig:
    return GameConfig(
        name=VIEW_NAME,
        title="時事ニュースコーナー",
        adapter="program",
        raw={"cli": {"cols": 80, "rows": 24, "font": "monospace", "font_size": 18}},
        agent=GameAgentConfig(enabled=False),
        lifecycle=GameLifecycleConfig(require_round_boundary=False),
    )


def payload_path_for(g) -> Path:
    return Path(g.state_dir) / BRIEFING_DIRNAME / PAYLOAD_FILENAME


def _jiji_news_corner_section(g) -> dict:
    config_path = getattr(g, "config_path", None)
    if not config_path:
        return {}
    try:
        data = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    section = data.get("jiji_news_corner") if isinstance(data, dict) else None
    return section if isinstance(section, dict) else {}


def script_agents_for(g) -> str:
    value = _jiji_news_corner_section(g).get("script_agents", "")
    return value if isinstance(value, str) and len(value) <= 2000 else ""


class JijiNewsProgramViewAdapter(ProgramViewAdapter):
    def __init__(self, g, spec: RuntimeSpec):
        super().__init__(g, jiji_news_view_game_config(), spec)
        self.dashboard_kind = "html"
        self.dashboard_port = DEFAULT_PORT
        self.payload_path = payload_path_for(g)

    def _game_command(self) -> list[str]:
        return [
            sys.executable, "-m", "docich.jiji_news_view",
            "--payload-file", str(self.payload_path),
            "--port", str(self.dashboard_port),
            "--runtime-id", self.spec.runtime_id,
            "--generation", str(self.spec.generation),
            "--lease-id", self.spec.lease_id,
        ]

    def _game_session_env(self) -> dict[str, str]:
        return broadcast_view_session_env()

    def _viewer_command(self) -> list[str]:
        display = self.g.display
        # 時事ニュースは天気・衝立将棋と同じ放送専用の情報画面であり、
        # 共有ステータス帯の内側へ収める必要はない。X11全体が分かるときは
        # その世代だけフレーム全体を占有し、寸法不明のときだけ共有 viewport
        # （それも無ければブラウザ側だけ 960x540）へ退避する。
        full_width = int(getattr(display, "width", 0) or 0)
        full_height = int(getattr(display, "height", 0) or 0)
        if full_width > 0 and full_height > 0:
            present_x, present_y = 0, 0
            present_width, present_height = full_width, full_height
        else:
            present_x, present_y = display.viewport_x, display.viewport_y
            present_width, present_height = display.viewport_width, display.viewport_height

        browser_width = present_width if present_width > 0 else 960
        browser_height = present_height if present_height > 0 else 540
        command = broadcast_browser_command(
            f"http://127.0.0.1:{self.dashboard_port}/broadcast",
            window_size=(browser_width, browser_height),
            window_position=(0, 0),
            profile_dir=self.spec.runtime_dir / "jiji-news-browser-profile",
            label="jiji news HTML view",
        )
        if present_width > 0 and present_height > 0:
            return [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "presentation.py"),
                "--display", display.name,
                "--title", f"docich-present-{self.spec.runtime_id}",
                "--x", str(present_x),
                "--y", str(present_y),
                "--width", str(present_width),
                "--height", str(present_height),
                "--", *command,
            ]
        return command

    def preflight(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        try:
            payload = generate_briefing(
                self.g,
                script_agents=script_agents_for(self.g),
                material_collector=web_material_collector,
                mark_covered=False,
            )
        except Exception:
            payload = {"ok": False}
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise AdapterError("時事ニュース速報の未解説アーカイブがありません") from None
        atomic_write_json(self.payload_path, payload)
        super().preflight(deadline, cancel)

    def readiness(self, deadline: float, cancel) -> None:
        CliCoordinatorAdapter.readiness(self, deadline, cancel)
        url = f"http://127.0.0.1:{self.dashboard_port}{READY_PATH}"
        while True:
            self._check_active(deadline, cancel)
            try:
                with urlopen(url, timeout=min(2.0, max(0.05, deadline - monotonic()))) as response:
                    data = json.loads(response.read(192 * 1024))
                if (
                    response.status == 200
                    and isinstance(data, dict)
                    and data.get("ok") is True
                    and data.get("runtime_id") == self.spec.runtime_id
                    and data.get("generation") == self.spec.generation
                    and data.get("lease_id") == self.spec.lease_id
                    and type(data.get("slide_count")) is int
                    and 5 <= data["slide_count"] <= 7
                ):
                    return
            except (OSError, ValueError, URLError):
                pass
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError("jiji news view is not ready")
            if cancel is not None and cancel.is_set():
                raise DeadlineExceededError("jiji news view readiness was cancelled")
            sleep(min(0.25, remaining))


def make_jiji_news_view_adapter(g, spec: RuntimeSpec):
    if spec.game != VIEW_NAME:
        raise AdapterError(f"jiji news program view is not registered for {spec.game}")
    return JijiNewsProgramViewAdapter(g, spec)
