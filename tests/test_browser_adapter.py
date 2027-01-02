import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config, state as state_mod  # noqa: E402
from docich.actions import Action  # noqa: E402
from docich.adapters import base  # noqa: E402
from docich.adapters import browser  # noqa: E402


class FakeBackgroundProcess:
    def __init__(self):
        self.active = True
        self.killed = False

    def poll(self):
        return None if self.active else 0

    def wait(self, timeout=None):
        self.active = False
        return 0

    def kill(self):
        self.killed = True
        self.active = False


class FakeXKit:
    def __init__(self, find_window_return: str | None = "0xabc"):
        self.calls: list[tuple] = []
        self.background_processes: list[FakeBackgroundProcess] = []
        self.find_window_return = find_window_return

    def find_window(self, pattern):
        self.calls.append(("find_window", pattern))
        return self.find_window_return

    def focus(self, window_id):
        self.calls.append(("focus", window_id))

    def tap(self, keys, hold_ms):
        self.calls.append(("tap", list(keys), hold_ms))

    def tap_seq(self, keys, hold_ms=100, gap_ms=50, count=1):
        self.calls.append(("tap_seq", list(keys), hold_ms, gap_ms, count))

    def tap_seq_in_background(self, keys, hold_ms=100, gap_ms=50, count=1):
        self.calls.append(("tap_seq_in_background", list(keys), hold_ms, gap_ms, count))
        process = FakeBackgroundProcess()
        self.background_processes.append(process)
        return process

    def keyup(self, keys):
        self.calls.append(("keyup", list(keys)))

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

    def place_undecorated(self, window_id, x, y, width, height, *, timeout=5.0, cancel=None):
        self.calls.append(("place_undecorated", window_id, x, y, width, height, timeout))
        return True


class BrowserAdapterTestBase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.repo_root = Path(self._tmpdir.name)
        self.g = config.load_global(self.repo_root)

    def tearDown(self):
        self._tmpdir.cleanup()

    def _make_ctx(self, *, browser_raw: dict, xkit=None, fence=None) -> base.AdapterContext:
        game = config.GameConfig(
            name="sorengame",
            title="soren game",
            adapter="browser",
            raw={"browser": browser_raw},
            agent=config.GameAgentConfig(),
            path=self.repo_root / "config" / "games" / "sorengame.toml",
        )
        state = state_mod.State(self.g)
        return base.AdapterContext(
            g=self.g, game=game, state=state, tmux=None,
            xkit=xkit or FakeXKit(), fence=fence,
        )


class TestCommandBuild(BrowserAdapterTestBase):
    def test_playwright_chromium_is_fallback_when_system_browser_is_absent(self):
        root = self.repo_root / "playwright-browsers"
        older = root / "chromium-1000" / "chrome-linux" / "chrome"
        newer_not_executable = root / "chromium-1001" / "chrome-linux" / "chrome"
        for binary in (older, newer_not_executable):
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"fake-browser")
        older.chmod(0o755)
        newer_not_executable.chmod(0o644)
        (root / "chromium-headless-shell-2000" / "chrome-linux" / "chrome").parent.mkdir(parents=True)
        bogus = root / "9999" / "chrome-linux" / "chrome"
        bogus.parent.mkdir(parents=True)
        bogus.write_bytes(b"fake-browser")
        bogus.chmod(0o755)
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game"})
        with mock.patch.object(browser.procs, "which", return_value=None), \
                mock.patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": str(root)}):
            self.assertEqual(browser.resolve_browser_binary(ctx.game), str(older))

    def test_basic_command_structure(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"})
        adapter = browser.BrowserAdapter(ctx)
        cmd = adapter.command()

        self.assertEqual(cmd[0], "/usr/bin/chromium")
        self.assertIn(f"--window-size={self.g.display.width},{self.g.display.height}", cmd)
        self.assertIn("--window-position=0,0", cmd)
        self.assertIn("--no-first-run", cmd)
        self.assertIn("--disable-infobars", cmd)
        self.assertIn("--disable-session-crashed-bubble", cmd)
        self.assertIn("--autoplay-policy=no-user-gesture-required", cmd)
        self.assertIn("--disable-translate", cmd)
        self.assertIn("--disable-features=Translate,TranslateUI,BackForwardCache", cmd)
        self.assertTrue(any(a.startswith("--user-data-dir=") for a in cmd))
        self.assertIn("--kiosk", cmd)
        self.assertEqual(cmd[-1], "https://example.invalid/game")

    def test_viewport_command_uses_broadcast_rectangle(self):
        self.g.display.viewport_x = 0
        self.g.display.viewport_y = 90
        self.g.display.viewport_width = 960
        self.g.display.viewport_height = 540
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "use_viewport": True,
        })
        cmd = browser.BrowserAdapter(ctx).command()
        self.assertIn("--window-size=960,540", cmd)
        self.assertIn("--window-position=0,90", cmd)
        self.assertIn("--app=https://example.invalid/game", cmd)
        self.assertNotIn("--kiosk", cmd)
        self.assertNotIn(f"--window-size={self.g.display.width},{self.g.display.height}", cmd)

    def test_viewport_requires_positive_display_viewport(self):
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "use_viewport": True,
        })
        with self.assertRaises(base.AdapterError):
            browser.BrowserAdapter(ctx).command()

    def test_fit_game_canvas_preflight_must_be_boolean(self):
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "fit_game_canvas": "yes",
        })
        with self.assertRaises(base.AdapterError):
            browser.validate_browser_preflight(ctx.game)

    def test_canvas_backing_size_preflight_validation(self):
        for size in ("640x420", [640], [640, 0], [640, "420"], [True, 420]):
            ctx = self._make_ctx(browser_raw={
                "url": "https://example.invalid/game",
                "binary": "/bin/sh",
                "fit_game_canvas": True,
                "canvas_backing_size": size,
            })
            with self.assertRaises(base.AdapterError, msg=repr(size)):
                browser.validate_browser_preflight(ctx.game)

        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/bin/sh",
            "fit_game_canvas": True,
            "canvas_backing_size": [640, 420],
        })
        browser.validate_browser_preflight(ctx.game)

    def test_canvas_backing_size_requires_fit_game_canvas(self):
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/bin/sh",
            "canvas_backing_size": [640, 420],
        })
        with self.assertRaises(base.AdapterError):
            browser.validate_browser_preflight(ctx.game)

    def test_scroll_guard_install_passes_canvas_backing_size(self):
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "fit_game_canvas": True,
            "canvas_backing_size": [640, 420],
        })
        adapter = object.__new__(browser.BrowserCoordinatorAdapter)
        adapter.game = ctx.game
        adapter.spec = mock.Mock(
            generation=3,
            runtime_id="g3-abcdef",
            runtime_dir=self.repo_root / "runtimes" / "g3-abcdef",
        )
        completed = mock.Mock(returncode=0)
        with mock.patch.object(browser.procs, "which", return_value="/usr/bin/node"), \
                mock.patch.object(browser.procs, "run_cancellable", return_value=completed) as run:
            adapter._install_game_key_scroll_guard("https://example.invalid/game", 1.0)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[-5:], ["1", "0", "640", "420", "1000"])
        self.assertLessEqual(run.call_args.kwargs["timeout"], 2.0)
        # The state file must follow the coordinator's exact runtime_dir,
        # because that is the runtime identity the fenced screenshot agent reads.
        hook_state = adapter.spec.runtime_dir / browser.BROWSER_HOOK_STATE_FILE
        self.assertTrue(hook_state.is_file())
        self.assertIn('"fit_game_canvas":true', hook_state.read_text(encoding="utf-8"))

    def test_scroll_guard_exit_grace_stays_within_small_readiness_slice(self):
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "fit_game_canvas": True,
            "canvas_backing_size": [640, 420],
        })
        adapter = object.__new__(browser.BrowserCoordinatorAdapter)
        adapter.game = ctx.game
        adapter.spec = mock.Mock(
            generation=3,
            runtime_id="g3-abcdef",
            runtime_dir=self.repo_root / "runtimes" / "g3-abcdef",
        )
        completed = mock.Mock(returncode=0)
        with mock.patch.object(browser.procs, "which", return_value="/usr/bin/node"), \
                mock.patch.object(browser.procs, "run_cancellable", return_value=completed) as run:
            adapter._install_game_key_scroll_guard("https://example.invalid/game", 0.4)
        self.assertEqual(run.call_args.args[0][-1], "400")
        self.assertLessEqual(run.call_args.kwargs["timeout"], 0.8)

    def test_fit_game_canvas_helper_script_preserves_injected_expression(self):
        script = (
            Path(__file__).resolve().parents[1]
            / "scripts" / "browser" / "prevent_game_key_scroll.mjs"
        )
        text = script.read_text(encoding="utf-8")
        self.assertIn("body > *:not(.emscripten_border)", text)
        # HSP text measurement uses these hidden helper nodes; hiding them makes
        # gameplay HUD text disappear even though sprites still render.
        self.assertIn(":not(#hsp3dishFontCanvas):not(#hsp3dishFontDiv)", text)
        self.assertIn("window.innerWidth / baseWidth", text)
        self.assertIn("canvas.style.width", text)
        self.assertIn("CANVAS_BACKING_WIDTH", text)
        self.assertIn("const hspBackingPrebootSource", text)
        self.assertIn("Page.addScriptToEvaluateOnNewDocument", text)
        self.assertIn("Page.reload", text)
        self.assertIn('item.name === "runWithFS"', text)
        self.assertIn("ENV.HSP_SX = String(WIDTH)", text)
        self.assertIn("retainedPrebootSockets.push(ws)", text)
        self.assertIn("finish(false, true)", text)
        self.assertNotIn("canvas.height = CANVAS_BACKING_HEIGHT", text)
        self.assertIn("image-rendering: pixelated", text)
        self.assertIn("background-color: black !important", text)
        self.assertIn("position: fixed !important", text)
        self.assertIn("align-items: center !important", text)
        self.assertIn("justify-content: center !important", text)
        self.assertIn("html { background-color: black !important; }", text)
        self.assertIn("new MutationObserver(fitCanvas)", text)
        self.assertIn('attributeFilter: ["width", "height"]', text)
        # The outer Node template literal must preserve a literal backslash-n in
        # the injected page expression; one backslash is expanded before CDP
        # evaluation and makes the expression a syntax error.
        self.assertIn('].join("\\\\n");', text)
        self.assertIn("const PREVENT_GAME_KEY_SCROLL", text)
        self.assertIn("PREVENT_GAME_KEY_SCROLL && !window.__docichGameKeyScrollGuard", text)
        self.assertIn('PREVENT_GAME_KEY_SCROLL && "scrollRestoration" in history', text)

    def test_kiosk_false_omits_flag(self):
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium", "kiosk": False}
        )
        adapter = browser.BrowserAdapter(ctx)
        cmd = adapter.command()
        self.assertNotIn("--kiosk", cmd)
        self.assertEqual(cmd[-1], "https://example.invalid/game")

    def test_extra_args_are_inserted_before_kiosk_and_url(self):
        ctx = self._make_ctx(
            browser_raw={
                "url": "https://example.invalid/game",
                "binary": "/usr/bin/chromium",
                "extra_args": ["--mute-audio", "--disable-gpu"],
            }
        )
        adapter = browser.BrowserAdapter(ctx)
        cmd = adapter.command()
        self.assertIn("--mute-audio", cmd)
        self.assertIn("--disable-gpu", cmd)
        i_extra = cmd.index("--mute-audio")
        i_kiosk = cmd.index("--kiosk")
        i_url = cmd.index("https://example.invalid/game")
        self.assertLess(i_extra, i_kiosk)
        self.assertLess(i_kiosk, i_url)

    def test_missing_url_without_launch_command_raises(self):
        ctx = self._make_ctx(browser_raw={"binary": "/usr/bin/chromium"})
        adapter = browser.BrowserAdapter(ctx)
        with self.assertRaises(base.AdapterError):
            adapter.command()

    def test_viewport_observation_publishes_window_geometry_only(self):
        self.g.display.viewport_x = 0
        self.g.display.viewport_y = 90
        self.g.display.viewport_width = 960
        self.g.display.viewport_height = 540
        xkit = FakeXKit()
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "use_viewport": True,
        }, xkit=xkit)
        observation = browser.BrowserAdapter(ctx).observe()
        self.assertEqual(observation.meta, {
            "browser_window": {"x": 0, "y": 90, "width": 960, "height": 540},
        })

    def test_viewport_observation_reverifies_placement_after_interval(self):
        self.g.display.viewport_x = 0
        self.g.display.viewport_y = 90
        self.g.display.viewport_width = 960
        self.g.display.viewport_height = 540
        xkit = FakeXKit()
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "use_viewport": True,
            "window_pattern": "game-window",
        }, xkit=xkit)
        adapter = browser.BrowserAdapter(ctx)
        adapter.observe()
        self.assertNotIn("place_undecorated", [call[0] for call in xkit.calls])
        adapter._next_viewport_verify_at = 0.0
        adapter.observe()
        placements = [call for call in xkit.calls if call[0] == "place_undecorated"]
        self.assertEqual(placements, [(
            "place_undecorated", "0xabc", 0, 90, 960, 540,
            browser.VIEWPORT_REPAIR_TIMEOUT_S,
        )])
        adapter.observe()
        self.assertEqual(
            len([call for call in xkit.calls if call[0] == "place_undecorated"]),
            1,
        )

    def test_viewport_observation_marks_fitted_game_canvas_only_after_hook_install(self):
        self.g.display.viewport_x = 0
        self.g.display.viewport_y = 90
        self.g.display.viewport_width = 960
        self.g.display.viewport_height = 540
        fence = mock.Mock(runtime_id="g1-abcdef", generation=1)
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "use_viewport": True,
            "fit_game_canvas": True,
        }, fence=fence)
        adapter = browser.BrowserAdapter(ctx)
        with mock.patch.object(browser.BrowserAdapter, "_check_fence", lambda _self: None):
            observation = adapter.observe()
        self.assertNotIn("browser_fit_game_canvas", observation.meta)
        runtime_dir = browser.runtime_directory(self.g.state_dir, "g1-abcdef")
        browser._write_browser_hook_state(runtime_dir, fence, True)
        with mock.patch.object(browser.BrowserAdapter, "_check_fence", lambda _self: None):
            observation = adapter.observe()
        self.assertEqual(observation.meta["browser_fit_game_canvas"], True)
        mismatched = mock.Mock(runtime_id="g1-abcdef", generation=2)
        browser._write_browser_hook_state(runtime_dir, mismatched, True)
        with mock.patch.object(browser.BrowserAdapter, "_check_fence", lambda _self: None):
            observation = adapter.observe()
        self.assertNotIn("browser_fit_game_canvas", observation.meta)

    def test_fitted_game_canvas_publishes_geometry_without_viewport(self):
        fence = mock.Mock(runtime_id="g1-abcdef", generation=1)
        ctx = self._make_ctx(browser_raw={
            "url": "https://example.invalid/game",
            "binary": "/usr/bin/chromium",
            "fit_game_canvas": True,
        }, fence=fence)
        runtime_dir = browser.runtime_directory(self.g.state_dir, "g1-abcdef")
        browser._write_browser_hook_state(runtime_dir, fence, True)
        with mock.patch.object(browser.BrowserAdapter, "_check_fence", lambda _self: None):
            observation = browser.BrowserAdapter(ctx).observe()
        self.assertEqual(observation.meta["browser_window"], {
            "x": 0,
            "y": 0,
            "width": self.g.display.width,
            "height": self.g.display.height,
        })
        self.assertEqual(observation.meta["browser_fit_game_canvas"], True)




class TestLaunchCommandOverride(BrowserAdapterTestBase):
    def test_launch_command_is_returned_verbatim(self):
        ctx = self._make_ctx(
            browser_raw={"launch_command": ["bash", "-lc", "cd ~/soren && ./start.sh"]}
        )
        adapter = browser.BrowserAdapter(ctx)
        cmd = adapter.command()
        self.assertEqual(cmd, ["bash", "-lc", "cd ~/soren && ./start.sh"])

    def test_launch_command_skips_binary_and_url_requirements(self):
        # url も binary も無くてもエラーにならないこと (launch_command 優先)
        ctx = self._make_ctx(browser_raw={"launch_command": ["echo", "hi"]})
        adapter = browser.BrowserAdapter(ctx)
        cmd = adapter.command()
        self.assertEqual(cmd, ["echo", "hi"])

    def test_prepare_skips_binary_resolution_when_launch_command_set(self):
        ctx = self._make_ctx(browser_raw={"launch_command": ["echo", "hi"]})
        adapter = browser.BrowserAdapter(ctx)
        with mock.patch("docich.adapters.browser.procs.which", return_value=None) as which_mock:
            adapter.prepare()  # should not raise even though "which" would fail
        which_mock.assert_not_called()
        self.assertTrue((ctx.state.state_dir / "browser-profile").is_dir())


class TestBinaryAutoDetection(BrowserAdapterTestBase):
    def test_auto_picks_first_found_candidate(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "auto"})
        adapter = browser.BrowserAdapter(ctx)

        def fake_which(name):
            return "/usr/bin/chromium-browser" if name == "chromium-browser" else None

        with mock.patch("docich.adapters.browser.procs.which", side_effect=fake_which):
            adapter.prepare()
        cmd = adapter.command()
        self.assertEqual(cmd[0], "/usr/bin/chromium-browser")

    def test_auto_failure_raises_adapter_error(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "auto"})
        adapter = browser.BrowserAdapter(ctx)
        with mock.patch("docich.adapters.browser.procs.which", return_value=None):
            with self.assertRaises(base.AdapterError) as ctx_err:
                adapter.prepare()
        msg = str(ctx_err.exception)
        self.assertIn("chromium", msg)

    def test_explicit_binary_skips_auto_detection(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "/opt/chrome/chrome"})
        adapter = browser.BrowserAdapter(ctx)
        with mock.patch("docich.adapters.browser.procs.which", return_value=None) as which_mock:
            adapter.prepare()
        which_mock.assert_not_called()
        self.assertEqual(adapter.command()[0], "/opt/chrome/chrome")


class TestPrepare(BrowserAdapterTestBase):
    def test_prepare_creates_profile_dir(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"})
        adapter = browser.BrowserAdapter(ctx)
        adapter.prepare()
        self.assertTrue((ctx.state.state_dir / "browser-profile").is_dir())


class TestObserve(BrowserAdapterTestBase):
    def test_observe_returns_screenshot_kind(self):
        xkit = FakeXKit()
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        obs = adapter.observe()
        self.assertEqual(obs.kind, "screenshot")
        self.assertIsNone(obs.text)
        self.assertEqual(obs.adapter, "browser")
        self.assertEqual(obs.screenshot, str(ctx.state.screenshots_dir / "latest.png"))


class TestAct(BrowserAdapterTestBase):
    def test_key_action_focuses_then_taps(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="key", keys=["Tab"], hold_ms=100))
        self.assertIn(("find_window", browser.DEFAULT_WINDOW_PATTERN), xkit.calls)
        self.assertIn(("focus", "0x42"), xkit.calls)
        self.assertIn(("tap", ["Tab"], 100), xkit.calls)

    def test_key_action_uses_custom_window_pattern(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={
                "url": "https://example.invalid/game",
                "binary": "/usr/bin/chromium",
                "window_pattern": "soren",
            },
            xkit=xkit,
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="key", keys=["Tab"], hold_ms=100))
        self.assertIn(("find_window", "soren"), xkit.calls)

    def test_tap_seq_action_focuses_then_repeats_keys(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="tap_seq", keys=["space"], hold_ms=30, gap_ms=20, count=12))
        self.assertIn(("focus", "0x42"), xkit.calls)
        self.assertIn(("tap_seq", ["space"], 30, 20, 12), xkit.calls)


    def test_background_tap_seq_duration_includes_xdotool_command_overhead(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        action = Action(type="tap_seq", keys=["space"], hold_ms=5, gap_ms=5,
                        count=500, background=True)
        before = browser.time.monotonic()
        adapter.act(action)
        after = browser.time.monotonic()
        end = adapter._background_taps[(("space",), 5, 5, 500)][2]
        nominal = 500 * (5 + 5) / 1000.0
        estimated = 500 * (5 + 5 + browser.TAP_SEQ_XDOTOOL_OVERHEAD_MS_PER_TAP) / 1000.0
        self.assertGreater(end - after, nominal)
        self.assertLessEqual(end - before, estimated + 0.1)
        self.assertGreaterEqual(end - after, estimated - 0.1)

    def test_background_tap_seq_keeps_one_process_and_allows_independent_streams(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        run = Action(type="tap_seq", keys=["Right", "space"], hold_ms=30, gap_ms=10,
                     count=65, background=True)
        shift = Action(type="tap_seq", keys=["Shift_L"], hold_ms=100, gap_ms=200,
                       count=9, background=True)
        adapter.act(run)
        adapter.act(shift)
        adapter.act(run)
        adapter.act(shift)
        self.assertEqual(len(xkit.background_processes), 2)
        self.assertEqual(
            xkit.calls.count(("tap_seq_in_background", ["Right", "space"], 30, 10, 65)), 1
        )
        self.assertEqual(
            xkit.calls.count(("tap_seq_in_background", ["Shift_L"], 100, 200, 9)), 1
        )


    def test_overlapping_background_tap_seq_replaces_older_stream(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="tap_seq", keys=["Right", "space"], hold_ms=30, gap_ms=10,
                           count=65, background=True))
        adapter.act(Action(type="tap_seq", keys=["space"], hold_ms=20, gap_ms=20,
                           count=10, background=True))
        self.assertFalse(xkit.background_processes[0].active)
        self.assertEqual(len(xkit.background_processes), 2)

    def test_background_tap_seq_renews_after_process_exit(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        action = Action(type="tap_seq", keys=["space"], hold_ms=30, gap_ms=10,
                        count=65, background=True)
        adapter.act(action)
        xkit.background_processes[0].active = False
        adapter.act(action)
        self.assertEqual(len(xkit.background_processes), 2)

    def test_background_tap_seq_short_overrun_is_retried_without_killing_input(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        action = Action(type="tap_seq", keys=["space"], hold_ms=30, gap_ms=10,
                        count=1, background=True)
        adapter.act(action)

        class OverrunningProcess:
            def poll(self):
                return None

            def wait(self, timeout=None):
                raise browser.TimeoutExpired("xdotool", timeout or 0)

            def kill(self):
                raise AssertionError("short overrun must not kill the bounded stream")

        adapter._background_taps[next(iter(adapter._background_taps))] = (
            ["space"], OverrunningProcess(), browser.time.monotonic() + 0.1
        )
        adapter.act(action)
        self.assertEqual(len(xkit.background_processes), 1)
        self.assertFalse(any(c[0] == "keyup" for c in xkit.calls))
        stored_process = adapter._background_taps[next(iter(adapter._background_taps))][1]
        self.assertIsInstance(stored_process, OverrunningProcess)

    def test_background_tap_seq_long_overrun_is_killed_as_stuck(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        action = Action(type="tap_seq", keys=["space"], hold_ms=10, gap_ms=0,
                        count=1, background=True)
        adapter.act(action)

        class StuckProcess:
            def __init__(self):
                self.killed = False

            def poll(self):
                return None

            def wait(self, timeout=None):
                if self.killed:
                    return 0
                raise browser.TimeoutExpired("xdotool", timeout or 0)

            def kill(self):
                self.killed = True

        stuck = StuckProcess()
        key = next(iter(adapter._background_taps))
        adapter._background_taps[key] = (["space"], stuck, browser.time.monotonic() - 3.0)
        with self.assertRaises(browser.AdapterError):
            adapter.act(action)
        self.assertTrue(stuck.killed)
        self.assertIn(("keyup", ["space"]), xkit.calls)
        self.assertEqual(adapter._background_taps, {})

    def test_background_tap_seq_stuck_process_still_releases_key_when_kill_wait_times_out(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        action = Action(type="tap_seq", keys=["space"], hold_ms=10, gap_ms=0,
                        count=1, background=True)
        adapter.act(action)

        class NeverExitingProcess:
            def __init__(self):
                self.killed = False

            def poll(self):
                return None

            def wait(self, timeout=None):
                raise browser.TimeoutExpired("xdotool", timeout or 0)

            def kill(self):
                self.killed = True

        stuck = NeverExitingProcess()
        key = next(iter(adapter._background_taps))
        adapter._background_taps[key] = (["space"], stuck, browser.time.monotonic() - 3.0)
        with self.assertRaises(browser.AdapterError):
            adapter.act(action)
        self.assertTrue(stuck.killed)
        self.assertIn(("keyup", ["space"]), xkit.calls)
        self.assertEqual(adapter._background_taps, {})

    def test_key_action_cancels_background_tap_seq_before_finish_input(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="tap_seq", keys=["Right", "space"], hold_ms=30, gap_ms=10,
                           count=65, background=True))
        adapter.act(Action(type="key", keys=["Down"], hold_ms=100))
        self.assertFalse(xkit.background_processes[0].active)
        self.assertIn(("keyup", ["space", "Right"]), xkit.calls)
        keyup_index = xkit.calls.index(("keyup", ["space", "Right"]))
        tap_index = xkit.calls.index(("tap", ["Down"], 100))
        self.assertLess(keyup_index, tap_index)

    def test_pad_style_tap_seq_fails_closed(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"})
        adapter = browser.BrowserAdapter(ctx)
        with self.assertRaises(base.AdapterError):
            adapter.act(Action(type="tap_seq", buttons=["a"], hold_ms=30, gap_ms=20, count=2))

    def test_text_action_focuses_then_types(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="text", text="hello"))
        self.assertIn(("focus", "0x42"), xkit.calls)
        self.assertIn(("type_text", "hello"), xkit.calls)

    def test_mouse_action_clicks_without_focus_call(self):
        xkit = FakeXKit(find_window_return="0x42")
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="mouse", x=10, y=20, button=1))
        self.assertIn(("mouse_click", 10, 20, 1), xkit.calls)
        self.assertFalse(any(c[0] == "focus" for c in xkit.calls))

    def test_missing_window_skips_focus_without_raising(self):
        xkit = FakeXKit(find_window_return=None)
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="key", keys=["Tab"]))  # should not raise
        self.assertFalse(any(c[0] == "focus" for c in xkit.calls))

    def test_wait_action_is_noop(self):
        xkit = FakeXKit()
        ctx = self._make_ctx(
            browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"}, xkit=xkit
        )
        adapter = browser.BrowserAdapter(ctx)
        adapter.act(Action(type="wait", ms=100))
        self.assertEqual(xkit.calls, [])

    def test_pad_and_special_raise(self):
        ctx = self._make_ctx(browser_raw={"url": "https://example.invalid/game", "binary": "/usr/bin/chromium"})
        adapter = browser.BrowserAdapter(ctx)
        with self.assertRaises(base.AdapterError):
            adapter.act(Action(type="pad", buttons=["a"]))
        with self.assertRaises(base.AdapterError):
            adapter.act(Action(type="special", key="Escape"))


if __name__ == "__main__":
    unittest.main()
