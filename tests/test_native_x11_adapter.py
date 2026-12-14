"""Unit and smoke tests for the reusable native SDL/X11 adapters (issue #15)."""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from subprocess import TimeoutExpired
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config, state as state_mod  # noqa: E402
from docich.actions import Action  # noqa: E402
from docich.adapters import AdapterError, base, make_adapter, make_coordinator_adapter  # noqa: E402
from docich.adapters import native_x11  # noqa: E402
from docich.game_switch import DeadlineExceededError, ReadinessTimeoutError, RuntimeSpec  # noqa: E402
from docich.naming import runtime_names  # noqa: E402
from docich.tmux import PaneState, TmuxOwnership  # noqa: E402


class FakeXKit:
    def __init__(self, find_window_return: str | None = "0x1234"):
        self.calls: list[tuple] = []
        self.find_window_return = find_window_return

    def find_window(self, pattern, *, timeout=None):
        self.calls.append(("find_window", pattern, timeout))
        if isinstance(self.find_window_return, Exception):
            raise self.find_window_return
        return self.find_window_return

    def focus(self, window_id):
        self.calls.append(("focus", window_id))

    def tap(self, keys, hold_ms):
        self.calls.append(("tap", list(keys), hold_ms))

    def type_text(self, text):
        self.calls.append(("type_text", text))

    def mouse_click(self, x, y, button=1):
        self.calls.append(("mouse_click", x, y, button))

    def screenshot(self, out_path, width, height):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake-png")
        self.calls.append(("screenshot", str(out_path), width, height))
        return out_path


class FakeTmux:
    def __init__(self):
        self.windows: dict[str, tuple] = {}
        self.calls: list[tuple] = []
        self.created_env: list[tuple] = []
        self.pane_states = [PaneState(dead=False, pid=4321)]

    def _expected(self, ownership: TmuxOwnership) -> tuple:
        return (ownership.runtime_id, ownership.generation, ownership.role)

    def window_target_exists(self, target: str) -> bool:
        self.calls.append(("window_target_exists", target))
        return target in self.windows

    def create_window_owned(self, name, cmd, ownership, env=None):
        self.calls.append(("create_window_owned", name, list(cmd), self._expected(ownership)))
        self.created_env.append(("create_window_owned", name, dict(env or {})))
        target = f"docich:{name}"
        if target in self.windows:
            raise RuntimeError(f"duplicate window {target}")
        self.windows[target] = self._expected(ownership)

    def kill_window_owned(self, target, expected):
        self.calls.append(("kill_window_owned", target, self._expected(expected)))
        if target not in self.windows:
            return False
        del self.windows[target]
        return True

    def read_window_ownership(self, target):
        self.calls.append(("read_window_ownership", target))
        runtime_id, generation, role = self.windows[target]
        return TmuxOwnership(runtime_id=runtime_id, generation=generation, role=role)

    def pane_states_checked(self, target):
        self.calls.append(("pane_states_checked", target))
        return list(self.pane_states)


class NativeX11AdapterTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.repo_root = Path(self._tmpdir.name)
        self.g = config.load_global(self.repo_root)

    def _make_game(self, native_cfg: dict, *, name: str = "freedroid", title: str = "Freedroid"):
        return config.GameConfig(
            name=name,
            title=title,
            adapter="native",
            raw={"native": native_cfg},
            agent=config.GameAgentConfig(),
            path=self.repo_root / "config" / "games" / f"{name}.toml",
        )

    def _make_adapter(self, native_cfg: dict, *, xkit=None) -> native_x11.NativeX11Adapter:
        game = self._make_game(native_cfg)
        ctx = base.AdapterContext(
            g=self.g,
            game=game,
            state=state_mod.State(self.g),
            tmux=None,
            xkit=xkit or FakeXKit(),
        )
        return native_x11.NativeX11Adapter(ctx)

    def test_registry_resolves_native_adapter(self):
        game = self._make_game({"command": ["freedroid", "-w"]})
        adapter = make_adapter(self.g, game, xkit=FakeXKit())
        self.assertIsInstance(adapter, native_x11.NativeX11Adapter)

    def test_command_resolves_list_and_string_via_which(self):
        adapter_list = self._make_adapter({"command": ["freedroid", "-w"]})
        adapter_str = self._make_adapter({"command": "freedroid -w --sound"})
        with mock.patch("docich.adapters.native_x11.procs.which", return_value="/usr/games/freedroid"):
            self.assertEqual(adapter_list.command(), ["/usr/games/freedroid", "-w"])
            self.assertEqual(adapter_str.command(), ["/usr/games/freedroid", "-w", "--sound"])

    def test_command_missing_binary_raises_adapter_error(self):
        adapter = self._make_adapter({"command": ["missing-game-bin"]})
        with mock.patch("docich.adapters.native_x11.procs.which", return_value=None):
            with self.assertRaises(AdapterError):
                adapter.prepare()

    def test_env_preserves_display_and_pulse_sink_isolation(self):
        adapter = self._make_adapter(
            {
                "command": ["freedroid", "-w"],
                "sdl_software_render": True,
                "env": {"SDL_VIDEODRIVER": "x11"},
            }
        )
        env = adapter.env()
        self.assertEqual(env["DISPLAY"], ":98")
        self.assertEqual(env["PULSE_SINK"], "docich_sink")
        self.assertEqual(env["SDL_VIDEODRIVER"], "x11")
        self.assertEqual(env["SDL_RENDER_DRIVER"], "software")
        self.assertEqual(env["SDL_FRAMEBUFFER_ACCELERATION"], "0")

    def test_env_audio_disabled_uses_dummy_sdl_driver_without_pulse_sink(self):
        adapter = self._make_adapter({"command": ["freedroid", "-w"], "audio_enabled": False})
        env = adapter.env()
        self.assertNotIn("PULSE_SINK", env)
        self.assertEqual(env["SDL_AUDIODRIVER"], "dummy")

    def test_env_rejects_display_override(self):
        adapter = self._make_adapter(
            {"command": ["freedroid", "-w"], "env": {"DISPLAY": ":99"}}
        )
        with self.assertRaises(AdapterError):
            adapter.env()

    def test_observe_and_act_smoke(self):
        xkit = FakeXKit(find_window_return="0x999")
        adapter = self._make_adapter(
            {"command": ["freedroid", "-w"], "window_pattern": "Freedroid"},
            xkit=xkit,
        )
        obs = adapter.observe()
        self.assertEqual(obs.kind, "screenshot")
        self.assertEqual(obs.adapter, "native")
        self.assertTrue(Path(obs.screenshot).is_file())

        adapter.act(Action(type="key", keys=["Return"], hold_ms=80))
        adapter.act(Action(type="text", text="abc"))
        adapter.act(Action(type="mouse", x=100, y=200, button=1))
        adapter.act(Action(type="wait"))

        self.assertIn(("find_window", "Freedroid", None), xkit.calls)
        self.assertIn(("focus", "0x999"), xkit.calls)
        self.assertIn(("tap", ["Return"], 80), xkit.calls)
        self.assertIn(("type_text", "abc"), xkit.calls)
        self.assertIn(("mouse_click", 100, 200, 1), xkit.calls)

    def test_unknown_action_raises(self):
        adapter = self._make_adapter({"command": ["freedroid", "-w"]})
        with self.assertRaises(AdapterError):
            adapter.act(Action(type="gamepad"))


class NativeX11CoordinatorAdapterTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.repo_root = Path(self._tmpdir.name)
        self.g = config.load_global(self.repo_root)
        games_dir = self.repo_root / "config" / "games"
        games_dir.mkdir(parents=True)
        (games_dir / "freedroid.toml").write_text(
            '[game]\nname = "freedroid"\ntitle = "Freedroid"\nadapter = "native"\n\n'
            '[native]\ncommand = ["freedroid", "-w"]\nwindow_pattern = "Freedroid"\n'
            'projection_sdl_software_render = true\n'
            '[native.env]\nSDL_VIDEODRIVER = "x11"\n'
            '[native.readiness_probe]\ntype = "window"\nwindow_pattern = "Freedroid"\n',
            encoding="utf-8",
        )
        names = runtime_names(3)
        runtime_id = "g3-123456"
        self.spec = RuntimeSpec(
            game="freedroid",
            adapter="native",
            generation=3,
            runtime_id=runtime_id,
            lease_id=str(uuid.uuid4()),
            runtime_dir=self.repo_root / "run" / "runtimes" / runtime_id,
            game_window=names.game_window,
            agent_window=names.agent_window,
            adapter_session=names.adapter_session,
        )
        self.tmux = FakeTmux()
        self.xkit = FakeXKit(find_window_return="0x42")
        self.adapter = native_x11.NativeX11CoordinatorAdapter(
            self.g, config.load_game(self.g, "freedroid"), self.spec, xkit=self.xkit
        )
        self.adapter.tmux = self.tmux
        self.deadline = time.monotonic() + 10.0

    def test_make_coordinator_adapter_resolves_native(self):
        resolved = make_coordinator_adapter(self.g, self.spec)
        self.assertIsInstance(resolved, native_x11.NativeX11CoordinatorAdapter)

    def test_preflight_materialize_readiness_alive_and_cleanup_direct(self):
        with mock.patch("docich.adapters.native_x11.procs.which", return_value="/usr/games/freedroid"):
            self.adapter.preflight(self.deadline, None)
            self.adapter.materialize_runtime(self.deadline, None)

        self.assertTrue(self.spec.runtime_dir.is_dir())
        create_call = next(c for c in self.tmux.calls if c[0] == "create_window_owned")
        self.assertEqual(create_call[1], "game-g3")
        self.assertEqual(create_call[2], ["/usr/games/freedroid", "-w"])
        self.assertEqual(self.tmux.created_env[0][2]["DISPLAY"], ":98")
        self.assertEqual(self.tmux.created_env[0][2]["PULSE_SINK"], "docich_sink")
        self.assertEqual(self.tmux.created_env[0][2]["SDL_VIDEODRIVER"], "x11")

        self.adapter.readiness(self.deadline, None)
        self.assertTrue(self.adapter.alive(self.deadline, None))
        self.assertTrue(any(c[0] == "find_window" and c[1] == "Freedroid" for c in self.xkit.calls))

        self.adapter.cleanup_runtime(self.deadline, None)
        self.assertFalse(self.adapter.alive(self.deadline, None))

    def test_contained_viewport_wraps_command_in_presentation(self):
        self.g.display.viewport_x = 0
        self.g.display.viewport_y = 90
        self.g.display.viewport_width = 960
        self.g.display.viewport_height = 540
        adapter = native_x11.NativeX11CoordinatorAdapter(
            self.g, config.load_game(self.g, "freedroid"), self.spec, xkit=self.xkit
        )
        adapter.tmux = self.tmux

        with mock.patch("docich.adapters.native_x11.procs.which", side_effect=lambda name: f"/usr/bin/{name}"):
            adapter.preflight(self.deadline, None)
            adapter.materialize_runtime(self.deadline, None)

        create_call = next(c for c in self.tmux.calls if c[0] == "create_window_owned")
        cmd = create_call[2]
        self.assertIn("presentation.py", " ".join(cmd))
        self.assertIn("--window-pattern", cmd)
        self.assertEqual(cmd[cmd.index("--window-pattern") + 1], "Freedroid")
        self.assertIn("--projection-sdl-software-render", cmd)
        self.assertIn("--audio-sink", cmd)
        self.assertEqual(cmd[cmd.index("--audio-sink") + 1], "docich_sink")
        self.assertEqual(cmd[-2:], ["/usr/bin/freedroid", "-w"])

        adapter.readiness(self.deadline, None)
        self.assertTrue(
            any(c[0] == "find_window" and c[1] == "docich-present-g3-123456" for c in self.xkit.calls)
        )

    def test_readiness_times_out_when_window_missing(self):
        self.tmux.windows["docich:game-g3"] = ("g3-123456", 3, "game")
        self.xkit.find_window_return = None
        short_deadline = time.monotonic() + 0.05
        with self.assertRaises(ReadinessTimeoutError):
            self.adapter.readiness(short_deadline, None)

    def test_readiness_handles_xkit_timeout_and_cancel(self):
        self.tmux.windows["docich:game-g3"] = ("g3-123456", 3, "game")
        self.xkit.find_window_return = TimeoutExpired(cmd=["xdotool"], timeout=0.1)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(DeadlineExceededError):
            self.adapter.readiness(self.deadline, cancel)

    def test_start_and_stop_agent_windows(self):
        self.adapter.start_agent(self.deadline, None)
        self.assertIn("docich:agent-g3", self.tmux.windows)
        self.adapter.stop_agent(self.deadline, None)
        self.assertNotIn("docich:agent-g3", self.tmux.windows)


if __name__ == "__main__":
    unittest.main()
