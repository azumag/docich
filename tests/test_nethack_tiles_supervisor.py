import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.broadcast_view import BROADCAST_TRANSLATE_ARGS  # noqa: E402
from docich.nethack_spectator_live import ActiveRuntime  # noqa: E402
from docich.nethack_tiles_supervisor import (  # noqa: E402
    NethackTilesSupervisor,
    _parser,
    browser_binary,
    manifest_matches,
    presentation_window_pattern,
)


class _FakeProcess:
    pid = 34567

    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode


class NethackTilesSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="nethack-tiles-")
        self.root = Path(self.tmp.name)
        self.runtime = ActiveRuntime(
            runtime_id="g9-abcdef",
            generation=9,
            adapter_session="docich-game-g9",
            game_window="game-g9",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def supervisor(self, **options):
        runtime_dir = self.root / "runtimes" / self.runtime.runtime_id
        runtime_dir.mkdir(parents=True, exist_ok=True)
        return NethackTilesSupervisor(
            state_dir=self.root / "state",
            runtime_dir=runtime_dir,
            manifest_path=runtime_dir / "nethack_tiles.json",
            presentation_state_path=runtime_dir / "presentation.json",
            runtime=self.runtime,
            **options,
        )

    def test_board_style_argument_is_optional_and_defaults_to_3d(self):
        argv = [
            "--state-dir", "state", "--runtime-dir", "runtime", "--manifest", "m.json",
            "--presentation-state", "p.json", "--runtime-id", "g9-abcdef",
            "--generation", "9", "--adapter-session", "docich-game-g9",
            "--game-window", "game-g9", "--cols", "80", "--rows", "24",
            "--font", "monospace", "--font-size", "18",
            "--window-title", "docich-present-g9-abcdef",
        ]
        self.assertEqual(_parser().parse_args(argv).board_style, "3d")
        self.assertEqual(_parser().parse_args(argv + ["--board-style", "2d"]).board_style, "2d")
        with self.assertRaises(ValueError):
            self.supervisor(board_style="4d")

    def test_frame_service_serves_the_configured_board(self):
        for board_style, has_3d_board in (("3d", True), ("2d", False)):
            with self.subTest(board_style=board_style):
                supervisor = self.supervisor(board_style=board_style)
                supervisor._start_frame_service()
                try:
                    with urlopen(supervisor._server.url, timeout=2) as response:
                        page = response.read().decode("utf-8")
                finally:
                    self.assertTrue(supervisor._stop_frame_service())
                self.assertEqual("window.DocichBoard3D = function" in page, has_3d_board)

    def test_manifest_requires_exact_generation_owned_runtime(self):
        value = {
            "schema_version": 1,
            "runtime_id": self.runtime.runtime_id,
            "generation": self.runtime.generation,
            "adapter_session": self.runtime.adapter_session,
            "game_window": self.runtime.game_window,
        }
        self.assertTrue(manifest_matches(value, runtime=self.runtime))
        value["generation"] += 1
        self.assertFalse(manifest_matches(value, runtime=self.runtime))

    def test_browser_command_is_loopback_only_and_runtime_profile_scoped(self):
        supervisor = self.supervisor()
        supervisor._which = lambda name: "/usr/bin/chromium" if name == "chromium" else None
        command = supervisor._browser_command(43210)
        self.assertEqual(command[0], "/usr/bin/chromium")
        self.assertIn("--app=http://127.0.0.1:43210/", command)
        self.assertIn("--disable-background-networking", command)
        self.assertIn("--disable-extensions", command)
        profile = Path(
            next(arg.split("=", 1)[1] for arg in command if arg.startswith("--user-data-dir="))
        )
        self.assertEqual(profile.parent, supervisor.runtime_dir)
        self.assertFalse(any("remote-debugging" in arg for arg in command))
        # Repository standard: no browser translation tip over the stream.
        for argument in BROADCAST_TRANSLATE_ARGS:
            self.assertIn(argument, command)

    def test_browser_binary_prefers_installed_google_chrome(self):
        calls = []
        paths = {
            "google-chrome-stable": "/usr/bin/google-chrome-stable",
            "chromium": "/usr/bin/chromium",
        }

        def which(name):
            calls.append(name)
            return paths.get(name)

        self.assertEqual(browser_binary(which), "/usr/bin/google-chrome-stable")
        self.assertEqual(calls, ["google-chrome-stable"])

    def test_presentation_window_pattern_is_exact_except_known_browser_suffixes(self):
        title = "docich.present-g9-abcdef"
        pattern = presentation_window_pattern(title)
        self.assertNotIn(r"\-", pattern)
        self.assertIsNotNone(re.fullmatch(pattern, title))
        self.assertIsNotNone(
            re.fullmatch(pattern, f"{title} - Google Chrome")
        )
        self.assertIsNotNone(
            re.fullmatch(pattern, f"{title} - Chromium Web Browser")
        )
        self.assertIsNone(re.fullmatch(pattern, f"{title} - Firefox"))
        self.assertIsNone(re.fullmatch(pattern, "xdocich.present-g9-abcdef"))
        with self.assertRaises(ValueError):
            presentation_window_pattern("viewer.*")

    def test_window_lookup_prefers_unique_window_owned_by_child_process(self):
        supervisor = object.__new__(NethackTilesSupervisor)
        supervisor._which = lambda _name: "/usr/bin/xdotool"
        supervisor.window_title = "docich-present-g9-abcdef"
        process = _FakeProcess()
        result = subprocess.CompletedProcess(
            ["xdotool"], 0, stdout="0x123\n", stderr=""
        )
        with mock.patch(
            "docich.nethack_tiles_supervisor.subprocess.run", return_value=result
        ) as run:
            self.assertEqual(supervisor._window_id(process), "0x123")
        self.assertEqual(
            run.call_args.args[0],
            ["/usr/bin/xdotool", "search", "--onlyvisible", "--pid", "34567"],
        )

    def test_window_lookup_falls_back_to_unique_runtime_title_without_pid_metadata(self):
        supervisor = object.__new__(NethackTilesSupervisor)
        supervisor._which = lambda _name: "/usr/bin/xdotool"
        supervisor.window_title = "docich-present-g9-abcdef"
        process = _FakeProcess()
        results = [
            subprocess.CompletedProcess(["xdotool"], 1, stdout="", stderr=""),
            subprocess.CompletedProcess(["xdotool"], 0, stdout="0x456\n", stderr=""),
        ]
        with mock.patch(
            "docich.nethack_tiles_supervisor.subprocess.run", side_effect=results
        ) as run:
            self.assertEqual(supervisor._window_id(process), "0x456")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            run.call_args.args[0],
            [
                "/usr/bin/xdotool", "search", "--onlyvisible", "--name",
                presentation_window_pattern(supervisor.window_title),
            ],
        )

    def test_browser_window_wait_failure_distinguishes_exit_from_missing_window(self):
        process = _FakeProcess()
        self.assertEqual(
            NethackTilesSupervisor._window_wait_failure_reason(process),
            "browser_window_missing",
        )
        process.returncode = 1
        self.assertEqual(
            NethackTilesSupervisor._window_wait_failure_reason(process),
            "browser_exited",
        )

    def test_server_failure_falls_back_once_and_records_owned_tty(self):
        supervisor = self.supervisor()
        process = _FakeProcess()
        supervisor._stop_frame_service = mock.Mock(return_value=True)
        supervisor._start_tty = mock.Mock(side_effect=lambda: setattr(supervisor, "_tty", process))

        self.assertTrue(supervisor._fallback("server_start_failed"))
        record = json.loads(supervisor.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "fallback_tty")
        self.assertEqual(record["mode"], "tty")
        self.assertEqual(record["reason"], "server_start_failed")
        self.assertEqual(record["tty_pid"], process.pid)

        self.assertFalse(supervisor._fallback("browser_exited"))
        final = json.loads(supervisor.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(final["status"], "failed")
        supervisor._start_tty.assert_called_once()

    def test_fallback_start_failure_is_terminal_and_sanitized(self):
        supervisor = self.supervisor()
        supervisor._stop_frame_service = mock.Mock(return_value=True)
        supervisor._start_tty = mock.Mock(side_effect=RuntimeError("secret/path/browser argv"))

        self.assertFalse(supervisor._fallback("projection_failed"))
        record = json.loads(supervisor.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["reason"], "fallback_start_failed")
        self.assertNotIn("secret", json.dumps(record))
        self.assertNotIn("argv", json.dumps(record))

    def test_failed_browser_stop_retains_handle_and_never_marks_cleanup_complete(self):
        supervisor = self.supervisor()
        browser = _FakeProcess()
        supervisor._browser = browser
        supervisor._browser_start_ticks = 456
        supervisor._browser_pgid = browser.pid
        supervisor._start_frame_service = mock.Mock(
            side_effect=RuntimeError("server_start_failed")
        )
        supervisor._stop_process = mock.Mock(side_effect=lambda process: process is None)
        supervisor._stop_frame_service = mock.Mock(return_value=True)
        supervisor._start_tty = mock.Mock()
        supervisor.stop()

        self.assertEqual(supervisor.run(), 1)
        self.assertIs(supervisor._browser, browser)
        supervisor._start_tty.assert_not_called()
        record = json.loads(supervisor.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "cleanup_failed")
        self.assertFalse(record["cleanup_complete"])
        self.assertEqual(record["browser_pid"], browser.pid)
        self.assertEqual(record["browser_start_ticks"], 456)
        self.assertEqual(record["browser_pgid"], browser.pid)

    def test_manifest_group_rejects_recycled_pid_without_signalling(self):
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            from docich.nethack_tiles_supervisor import _proc_start_ticks, stop_manifest_process_group

            start_ticks = _proc_start_ticks(process.pid)
            if start_ticks is None:
                self.skipTest("procfs process identity is unavailable")
            with mock.patch(
                "docich.nethack_tiles_supervisor.os.killpg"
            ) as killpg:
                self.assertFalse(
                    stop_manifest_process_group(
                        process.pid,
                        start_ticks + 1,
                        process.pid,
                        deadline=time.monotonic() + 1,
                    )
                )
                killpg.assert_not_called()
            self.assertIsNone(process.poll())
        finally:
            process.terminate()
            process.wait(timeout=3)

    def test_manifest_group_cleanup_uses_only_isolated_fixture_process(self):
        if not Path("/proc").is_dir():
            self.skipTest("manifest process-group recovery requires procfs")
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)",
            ],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            from docich.nethack_tiles_supervisor import _proc_start_ticks, stop_manifest_process_group

            start_ticks = _proc_start_ticks(process.pid)
            self.assertIsNotNone(start_ticks)
            self.assertTrue(
                stop_manifest_process_group(
                    process.pid,
                    start_ticks,
                    process.pid,
                    deadline=time.monotonic() + 4,
                )
            )
            process.wait(timeout=1)
            self.assertIsNotNone(process.returncode)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=3)

    def test_manifest_group_cleanup_does_not_signal_after_deadline(self):
        with (
            mock.patch(
                "docich.nethack_tiles_supervisor._proc_group_members",
                return_value=[{"state": "S", "pgid": 34567, "sid": 34567}],
            ),
            mock.patch("docich.nethack_tiles_supervisor.os.killpg") as killpg,
        ):
            from docich.nethack_tiles_supervisor import stop_manifest_process_group

            self.assertFalse(
                stop_manifest_process_group(
                    34567,
                    1234,
                    34567,
                    deadline=time.monotonic() - 1,
                )
            )
            killpg.assert_not_called()

    def test_manifest_group_rejects_reused_session_when_leader_is_gone(self):
        saved_members = [
            {"pid": 34567, "start_ticks": 100, "pgid": 34567, "sid": 34567},
            {"pid": 34568, "start_ticks": 200, "pgid": 34567, "sid": 34567},
        ]
        replacement_member = {
            "pid": 34569,
            "state": "S",
            "start_ticks": 300,
            "pgid": 34567,
            "sid": 34567,
        }
        with (
            mock.patch("docich.nethack_tiles_supervisor._proc_identity", return_value=None),
            mock.patch(
                "docich.nethack_tiles_supervisor._proc_group_members",
                side_effect=[[replacement_member], [replacement_member]],
            ),
            mock.patch("docich.nethack_tiles_supervisor.os.killpg") as killpg,
        ):
            from docich.nethack_tiles_supervisor import stop_manifest_process_group

            self.assertFalse(
                stop_manifest_process_group(
                    34567,
                    100,
                    34567,
                    deadline=time.monotonic() + 1,
                    saved_members=saved_members,
                )
            )
            killpg.assert_not_called()

    def test_manifest_group_continues_only_for_a_saved_live_member(self):
        saved_members = [
            {"pid": 34567, "start_ticks": 100, "pgid": 34567, "sid": 34567},
            {"pid": 34568, "start_ticks": 200, "pgid": 34567, "sid": 34567},
        ]
        saved_child = {
            "pid": 34568,
            "state": "S",
            "start_ticks": 200,
            "pgid": 34567,
            "sid": 34567,
        }
        with (
            mock.patch("docich.nethack_tiles_supervisor._proc_identity", return_value=None),
            mock.patch(
                "docich.nethack_tiles_supervisor._proc_group_members",
                side_effect=[[saved_child], [saved_child], []],
            ),
            mock.patch("docich.nethack_tiles_supervisor.os.killpg") as killpg,
        ):
            from docich.nethack_tiles_supervisor import stop_manifest_process_group

            self.assertTrue(
                stop_manifest_process_group(
                    34567,
                    100,
                    34567,
                    deadline=time.monotonic() + 1,
                    saved_members=saved_members,
                )
            )
            killpg.assert_called_once_with(34567, signal.SIGTERM)

    def test_manifest_refresh_does_not_adopt_a_reused_group(self):
        supervisor = self.supervisor()
        browser = _FakeProcess()
        supervisor._browser = browser
        supervisor._browser_start_ticks = 100
        supervisor._browser_pgid = browser.pid
        original_members = [
            {"pid": browser.pid, "start_ticks": 100, "pgid": browser.pid, "sid": browser.pid},
            {"pid": browser.pid + 1, "start_ticks": 200, "pgid": browser.pid, "sid": browser.pid},
        ]
        supervisor._browser_members = list(original_members)
        replacement_member = {
            "pid": browser.pid + 2,
            "state": "S",
            "start_ticks": 300,
            "pgid": browser.pid,
            "sid": browser.pid,
        }
        with (
            mock.patch("docich.nethack_tiles_supervisor._proc_identity", return_value=None),
            mock.patch(
                "docich.nethack_tiles_supervisor._proc_group_members",
                return_value=[replacement_member],
            ),
        ):
            supervisor._refresh_process_members(browser=True)
        self.assertEqual(supervisor._browser_members, original_members)

    def test_manifest_refresh_extends_only_a_proven_surviving_group(self):
        supervisor = self.supervisor()
        browser = _FakeProcess()
        supervisor._browser = browser
        supervisor._browser_start_ticks = 100
        supervisor._browser_pgid = browser.pid
        saved_member = {
            "pid": browser.pid + 1,
            "start_ticks": 200,
            "pgid": browser.pid,
            "sid": browser.pid,
        }
        supervisor._browser_members = [
            {"pid": browser.pid, "start_ticks": 100, "pgid": browser.pid, "sid": browser.pid},
            saved_member,
        ]
        current = [
            {"pid": browser.pid + 1, "state": "S", **saved_member},
            {
                "pid": browser.pid + 2,
                "state": "S",
                "start_ticks": 300,
                "pgid": browser.pid,
                "sid": browser.pid,
            },
        ]
        with (
            mock.patch("docich.nethack_tiles_supervisor._proc_identity", return_value=None),
            mock.patch(
                "docich.nethack_tiles_supervisor._proc_group_members", return_value=current
            ),
        ):
            supervisor._refresh_process_members(browser=True)
        self.assertEqual(len(supervisor._browser_members), 3)
        self.assertEqual(supervisor._browser_members[-1]["pid"], browser.pid + 2)

    def test_manifest_persists_owned_group_member_identities(self):
        if not Path("/proc").is_dir():
            self.skipTest("manifest process-group identities require procfs")
        supervisor = self.supervisor()
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            supervisor._browser = process
            supervisor._record_process_identity(process, browser=True)
            supervisor._write_manifest()
            record = json.loads(supervisor.manifest_path.read_text(encoding="utf-8"))
            self.assertIn(
                {
                    "pid": process.pid,
                    "start_ticks": supervisor._browser_start_ticks,
                    "pgid": process.pid,
                    "sid": process.pid,
                },
                record["browser_members"],
            )
        finally:
            NethackTilesSupervisor._stop_process(process)
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=3)

    def test_owned_process_group_cleanup_is_bounded(self):
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.assertTrue(NethackTilesSupervisor._stop_process(process))
        self.assertIsNotNone(process.poll())

    def test_cleanup_kills_descendant_that_ignores_term(self):
        script = (
            "import signal, subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', "
            "'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)']); "
            "time.sleep(30)"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", script],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.1)
        try:
            try:
                os.killpg(process.pid, 0)
            except PermissionError:
                # Some managed macOS sandboxes allow targeted TERM/KILL but
                # forbid the POSIX existence probe. The Ubuntu CI runner does
                # support it and exercises the full descendant cleanup path.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    pass
                self.skipTest("sandbox denies process-group existence probes")
            stopped = NethackTilesSupervisor._stop_process(process)
            if not stopped:
                try:
                    os.killpg(process.pid, 0)
                except PermissionError:
                    self.skipTest("sandbox denies process-group probes after leader exit")
            self.assertTrue(stopped)
            self.assertIsNotNone(process.poll())
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()


def test_proc_identity_treats_a_process_exiting_mid_read_as_gone():
    from docich import nethack_tiles_supervisor as supervisor

    with mock.patch.object(supervisor.Path, "read_text", side_effect=ProcessLookupError(3, "gone")):
        assert supervisor._proc_identity(4242) is None
