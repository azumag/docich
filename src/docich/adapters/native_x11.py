"""Reusable native SDL/X11 game adapters (issue #15).

Supports launching native X11/SDL applications directly on Xvfb (or inside
``presentation.py`` when a broadcast viewport is configured) without hardcoding
game-specific logic.  Audio is routed to ``g.audio.sink_name`` via
``PULSE_SINK`` so Soren production audio isolation is preserved.
"""
from __future__ import annotations

import shlex
import sys
import time
from pathlib import Path
from subprocess import TimeoutExpired

from .. import procs
from ..actions import Action
from ..game_switch import DeadlineExceededError, ReadinessTimeoutError, RuntimeSpec
from ..presentation import SDL_SOFTWARE_RENDER_ENV
from ..tmux import SESSION, Tmux, TmuxOwnership
from ..xkit import XKit
from .base import Adapter, AdapterError, Observation

READY_POLL_S = 0.4
READY_IO_TIMEOUT_S = 0.1


# --- shared [native] helpers -----------------------------------------------


def native_raw(game) -> dict:
    raw = game.raw.get("native", {})
    if not isinstance(raw, dict):
        raise AdapterError("[native] はテーブルである必要があります")
    return raw


def native_command_list(game) -> list[str]:
    raw = native_raw(game)
    cmd = raw.get("command")
    if isinstance(cmd, list):
        argv = [str(part).strip() for part in cmd]
        if not argv or not argv[0]:
            raise AdapterError("[native] command は空でないリストである必要があります")
        return argv
    if isinstance(cmd, str):
        text = cmd.strip()
        if not text:
            raise AdapterError("[native] command は空にできません")
        try:
            argv = shlex.split(text)
        except ValueError as exc:
            raise AdapterError(f"[native] command の構文が不正です: {exc}") from exc
        if not argv or not argv[0]:
            raise AdapterError("[native] command は空にできません")
        return argv
    raise AdapterError("[native] command は文字列または文字列リストで指定してください")


def _resolve_executable(binary: str) -> str:
    path = Path(binary)
    if path.is_absolute():
        if not path.is_file():
            raise AdapterError(f"コマンドが見つかりません: {binary}")
        return str(path)
    resolved = procs.which(binary)
    if not resolved:
        raise AdapterError(
            f"コマンドが見つかりません: {binary} (PATH を確認してください。/usr/games も探索します)"
        )
    return resolved


def resolve_native_command(game) -> list[str]:
    argv = native_command_list(game)
    resolved = _resolve_executable(argv[0])
    return [resolved, *argv[1:]]


def native_window_pattern(game) -> str:
    raw = native_raw(game)
    pattern = raw.get("window_pattern")
    if pattern is None:
        return str(game.title or game.name)
    if not isinstance(pattern, str) or not pattern.strip():
        raise AdapterError("[native] window_pattern は空でない文字列である必要があります")
    return pattern.strip()


def _bool_option(raw: dict, key: str, default: bool) -> bool:
    value = raw.get(key, default)
    if type(value) is not bool:
        raise AdapterError(f"[native] {key} は true または false である必要があります")
    return value


def native_audio_enabled(g, game) -> bool:
    raw = native_raw(game)
    return bool(g.audio.enabled) and _bool_option(raw, "audio_enabled", True)


def native_sdl_software_render(game) -> bool:
    return _bool_option(native_raw(game), "sdl_software_render", False)


def native_projection_sdl_software_render(game) -> bool:
    return _bool_option(native_raw(game), "projection_sdl_software_render", False)


def native_env(g, game) -> dict[str, str]:
    raw = native_raw(game)
    extra = raw.get("env", {})
    if extra is None:
        extra = {}
    if not isinstance(extra, dict):
        raise AdapterError("[native] env はテーブルである必要があります")

    env: dict[str, str] = {"DISPLAY": g.display.name}
    if native_audio_enabled(g, game):
        env["PULSE_SINK"] = g.audio.sink_name
    else:
        env["SDL_AUDIODRIVER"] = "dummy"

    if native_sdl_software_render(game):
        env.update(SDL_SOFTWARE_RENDER_ENV)

    for key, value in extra.items():
        if not isinstance(key, str) or not key.strip() or "\x00" in key:
            raise AdapterError(f"[native] env のキーが不正です: {key!r}")
        if key == "DISPLAY":
            raise AdapterError(
                "[native] env で DISPLAY は上書きできません (display 設定に従います)"
            )
        if not isinstance(value, str) or "\x00" in value:
            raise AdapterError(f"[native] env.{key} は文字列である必要があります")
        env[key] = value
    return env


def native_readiness_probe(game) -> dict:
    raw = native_raw(game)
    probe = raw.get("readiness_probe")
    if probe is None:
        return {"type": "window"}
    if not isinstance(probe, dict):
        raise AdapterError("[native] readiness_probe はテーブルである必要があります")
    probe_type = probe.get("type", "window")
    if probe_type not in ("window", "process"):
        raise AdapterError(
            f"[native] readiness_probe.type が不正です: {probe_type!r} (対応: window/process)"
        )
    if probe_type == "window" and "window_pattern" in probe:
        wp = probe.get("window_pattern")
        if not isinstance(wp, str) or not wp.strip():
            raise AdapterError(
                "[native] readiness_probe.window_pattern は空でない文字列である必要があります"
            )
    return dict(probe, type=probe_type)


def validate_native_preflight(g, game) -> None:
    """Side-effect free validation of the [native] definition."""
    resolve_native_command(game)
    native_window_pattern(game)
    native_env(g, game)
    native_projection_sdl_software_render(game)
    native_readiness_probe(game)


def _docich_bin() -> str:
    return str(Path(__file__).resolve().parents[3] / "bin" / "docich")


# --- Legacy Adapter --------------------------------------------------------


class NativeX11Adapter(Adapter):
    """Legacy adapter for direct Xvfb SDL/X11 games (`docich start/obs/send`)."""

    name = "native"

    def prepare(self) -> None:
        validate_native_preflight(self.ctx.g, self.ctx.game)

    def command(self) -> list[str]:
        return resolve_native_command(self.ctx.game)

    def env(self) -> dict:
        return native_env(self.ctx.g, self.ctx.game)

    def observe(self) -> Observation:
        self._check_fence()
        d = self.ctx.g.display
        out_path = self.ctx.state.screenshots_dir / "latest.png"
        result = self.ctx.xkit.screenshot(out_path, d.width, d.height)
        return Observation(
            game=self.ctx.game.name,
            title=self.ctx.game.title,
            adapter=self.name,
            ts=time.time(),
            kind="screenshot",
            screenshot=str(result),
        )

    def _focus(self) -> None:
        pattern = native_window_pattern(self.ctx.game)
        window_id = self.ctx.xkit.find_window(pattern)
        if window_id is None:
            print(
                f"docich: 警告: '{pattern}' ウィンドウが見つかりません (フォーカスをスキップします)",
                file=sys.stderr,
            )
            return
        self.ctx.xkit.focus(window_id)

    def act(self, action: Action) -> None:
        self._check_fence()
        if action.type == "key":
            self._focus()
            self.ctx.xkit.tap(action.keys, action.hold_ms)
            return
        if action.type == "text":
            self._focus()
            self.ctx.xkit.type_text(action.text)
            return
        if action.type == "mouse":
            self.ctx.xkit.mouse_click(action.x, action.y, action.button)
            return
        if action.type == "wait":
            return
        raise AdapterError(f"native アダプタは action type '{action.type}' に対応していません")


# --- Runtime-aware Coordinator Adapter -------------------------------------


class NativeX11CoordinatorAdapter:
    """Runtime-aware SDL/X11 adapter for GameSwitchCoordinator."""

    name = "native"

    def __init__(self, g, game, spec: RuntimeSpec, *, xkit=None):
        self.g = g
        self.game = game
        self.spec = spec
        self.tmux = Tmux()
        self.xkit = xkit if xkit is not None else XKit(g.display.name)
        self.agent_enabled = game.agent.enabled
        self.requires_round_boundary = game.lifecycle.require_round_boundary
        if not self.requires_round_boundary:
            self.request_round_boundary = None
            self.cancel_round_boundary = None

    def _contained(self) -> bool:
        d = self.g.display
        return d.viewport_width > 0 and d.viewport_height > 0

    def _presentation_title(self) -> str:
        return f"docich-present-{self.spec.runtime_id}"

    def _presentation_path(self) -> Path:
        return self.spec.runtime_dir / "presentation.json"

    def _ownership(self, role: str) -> TmuxOwnership:
        return TmuxOwnership(
            runtime_id=self.spec.runtime_id,
            generation=self.spec.generation,
            role=role,
        )

    def _check_active(self, deadline: float, cancel) -> None:
        if cancel is not None and cancel.is_set():
            raise DeadlineExceededError("adapter call はcancelされました")
        if time.monotonic() >= deadline:
            raise DeadlineExceededError("adapter call のdeadlineを超過しました")

    def _game_window_target(self) -> str:
        return f"{SESSION}:{self.spec.game_window}"

    def _agent_window_target(self) -> str:
        return f"{SESSION}:{self.spec.agent_window}"

    def _verify_window_ownership(self, target: str, role: str) -> None:
        expected = self._ownership(role)
        actual = self.tmux.read_window_ownership(target)
        if actual != expected:
            raise AdapterError(
                f"window ownershipが一致しません (expected={expected}, actual={actual})"
            )

    def _game_command(self) -> list[str]:
        command = resolve_native_command(self.game)
        if not self._contained():
            return command
        d = self.g.display
        audio_enabled = native_audio_enabled(self.g, self.game)
        return [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "presentation.py"),
            "--display", d.name,
            "--title", self._presentation_title(),
            "--x", str(d.viewport_x),
            "--y", str(d.viewport_y),
            "--width", str(d.viewport_width),
            "--height", str(d.viewport_height),
            "--window-pattern", native_window_pattern(self.game),
            "--runtime-state", str(self._presentation_path()),
            "--reproject-on-player-loss",
            *(["--projection-sdl-software-render"]
              if native_projection_sdl_software_render(self.game) else []),
            *(["--audio-sink", self.g.audio.sink_name] if audio_enabled else []),
            "--",
            *command,
        ]

    def _agent_command(self) -> list[str]:
        cmd = [
            _docich_bin(), "--config", str(self.g.config_path),
            "run", "agent", self.spec.game,
        ]
        if (
            self.spec.runtime_id is not None
            and self.spec.generation is not None
            and self.spec.lease_id is not None
        ):
            cmd += [
                "--runtime-id", str(self.spec.runtime_id),
                "--generation", str(self.spec.generation),
                "--lease-id", str(self.spec.lease_id),
            ]
        return cmd

    def _poll_wait(self, deadline: float, cancel, timeout_message: str) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReadinessTimeoutError(timeout_message)
        wait_s = min(remaining, READY_POLL_S)
        if cancel is not None:
            if cancel.wait(wait_s):
                raise ReadinessTimeoutError("adapter call はcancelされました")
        else:
            time.sleep(wait_s)

    # --- CoordinatorAdapter contract -------------------------------------

    def preflight(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        validate_native_preflight(self.g, self.game)
        if self._contained():
            for binary in ("Xvfb", "ffplay", "xdotool"):
                if procs.which(binary) is None:
                    raise AdapterError(f"コマンドが見つかりません: {binary}")
        if self.agent_enabled and not Path(_docich_bin()).is_file():
            raise AdapterError(f"docich executable が見つかりません: {_docich_bin()}")
        self._check_active(deadline, cancel)

    def materialize_runtime(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        self.spec.runtime_dir.mkdir(parents=True, exist_ok=True)
        self._check_active(deadline, cancel)

        target = self._game_window_target()
        if self.tmux.window_target_exists(target):
            self._verify_window_ownership(target, "game")
            return
        self._check_active(deadline, cancel)
        self.tmux.create_window_owned(
            self.spec.game_window,
            self._game_command(),
            self._ownership("game"),
            env=native_env(self.g, self.game),
        )
        self._check_active(deadline, cancel)

    def readiness(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            raise ReadinessTimeoutError("game windowがありません")
        self._verify_window_ownership(target, "game")
        states = self.tmux.pane_states_checked(target)
        if any(pane.dead for pane in states):
            raise ReadinessTimeoutError("game paneがdeadです")

        probe = native_readiness_probe(self.game)
        if probe["type"] == "process":
            return

        pattern = (
            self._presentation_title()
            if self._contained()
            else str(probe.get("window_pattern") or native_window_pattern(self.game))
        )
        timeout_message = f"期待するwindowが見つかりません: {pattern}"
        while True:
            if cancel is not None and cancel.is_set():
                raise ReadinessTimeoutError("adapter call はcancelされました")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError(timeout_message)
            states = self.tmux.pane_states_checked(target)
            if any(pane.dead for pane in states):
                raise ReadinessTimeoutError("game paneがdeadです")
            try:
                window_id = self.xkit.find_window(
                    pattern, timeout=min(remaining, READY_IO_TIMEOUT_S)
                )
            except TimeoutExpired:
                window_id = None
            if window_id is not None:
                return
            self._poll_wait(deadline, cancel, timeout_message)

    def alive(self, deadline: float, cancel) -> bool:
        self._check_active(deadline, cancel)
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            return False
        self._verify_window_ownership(target, "game")
        states = self.tmux.pane_states_checked(target)
        return not any(pane.dead for pane in states)

    def cleanup_runtime(self, deadline: float, cancel) -> None:
        for name, role in (
            (self.spec.agent_window, "agent"),
            (self.spec.game_window, "game"),
        ):
            self._check_active(deadline, cancel)
            target = f"{SESSION}:{name}"
            if self.tmux.window_target_exists(target):
                self._check_active(deadline, cancel)
                self.tmux.kill_window_owned(target, self._ownership(role))

    def start_agent(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        target = self._agent_window_target()
        if self.tmux.window_target_exists(target):
            self._verify_window_ownership(target, "agent")
            return
        self._check_active(deadline, cancel)
        self.tmux.create_window_owned(
            self.spec.agent_window,
            self._agent_command(),
            self._ownership("agent"),
        )
        self._check_active(deadline, cancel)

    def stop_agent(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        target = self._agent_window_target()
        if self.tmux.window_target_exists(target):
            self._check_active(deadline, cancel)
            self.tmux.kill_window_owned(target, self._ownership("agent"))
