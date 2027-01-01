"""The user-bus environment every ``systemd-run --user`` spawn depends on (#947)."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.procs import OutputLimitExceeded, run_bounded_output, run_cancellable, user_bus_env  # noqa: E402


class UserBusEnvTest(unittest.TestCase):
    def test_missing_runtime_dir_defaults_to_the_uid_runtime_dir(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            env = user_bus_env()
        self.assertEqual(env["XDG_RUNTIME_DIR"], f"/run/user/{os.getuid()}")

    def test_configured_values_are_never_overwritten(self):
        source = {
            "XDG_RUNTIME_DIR": "/tmp/runtime",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/runtime/custom-bus",
        }
        env = user_bus_env(source)
        self.assertEqual(env["XDG_RUNTIME_DIR"], "/tmp/runtime")
        self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], "unix:path=/tmp/runtime/custom-bus")

    def test_session_bus_address_follows_the_runtime_dir_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            env = user_bus_env({"XDG_RUNTIME_DIR": str(runtime)})
            self.assertNotIn("DBUS_SESSION_BUS_ADDRESS", env)
            socket = runtime / "bus"
            socket.write_bytes(b"")
            env = user_bus_env({"XDG_RUNTIME_DIR": str(runtime)})
            self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], f"unix:path={socket}")

    def test_input_mapping_is_not_mutated(self):
        source: dict = {}
        user_bus_env(source)
        self.assertEqual(source, {})

    def test_runtime_dir_without_a_bus_socket_stays_address_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            os.chmod(runtime, stat.S_IRWXU)
            env = user_bus_env({"XDG_RUNTIME_DIR": str(runtime)})
            self.assertEqual(env["XDG_RUNTIME_DIR"], str(runtime))
            self.assertNotIn("DBUS_SESSION_BUS_ADDRESS", env)


class BoundedOutputTest(unittest.TestCase):
    def test_output_at_the_cap_is_returned(self):
        result = run_bounded_output(
            [sys.executable, "-c", "print('abcd', end='')"],
            max_output_bytes=4,
            timeout=2,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"abcd")

    def test_output_over_the_cap_is_stopped_and_rejected(self):
        with self.assertRaises(OutputLimitExceeded):
            run_bounded_output(
                [
                    sys.executable,
                    "-c",
                    "import sys; sys.stdout.write('x' * 1000000); sys.stdout.flush()",
                ],
                max_output_bytes=32,
                timeout=2,
            )

    def test_timeout_kills_a_slow_child(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_bounded_output(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                max_output_bytes=32,
                timeout=0.05,
            )

    def test_bool_is_not_accepted_as_a_size_or_timeout(self):
        with self.assertRaises(ValueError):
            run_bounded_output(
                [sys.executable, "-c", "pass"],
                max_output_bytes=True,
                timeout=1,
            )
        with self.assertRaises(ValueError):
            run_bounded_output(
                [sys.executable, "-c", "pass"],
                max_output_bytes=1,
                timeout=True,
            )


class RunCancellableTest(unittest.TestCase):
    def test_returns_code_and_stdout(self):
        result = run_cancellable([sys.executable, "-c", "print('ok'); raise SystemExit(3)"], timeout=30)
        self.assertEqual((result.returncode, result.stdout), (3, "ok\n"))

    def _assert_stops_quickly(self, *, timeout, cancel=None):
        spawned = []
        real_popen = subprocess.Popen

        def popen(*args, **kwargs):
            spawned.append(real_popen(*args, **kwargs))
            return spawned[-1]

        started = time.monotonic()
        with mock.patch("docich.procs.subprocess.Popen", side_effect=popen):
            result = run_cancellable(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                timeout=timeout, cancel=cancel,
            )
        self.assertIsNone(result)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsNotNone(spawned[0].returncode)  # killed and reaped

    def test_timeout_kills_the_child(self):
        self._assert_stops_quickly(timeout=0.2)

    def test_cancel_kills_the_child_before_its_timeout(self):
        cancel = threading.Event()
        timer = threading.Timer(0.2, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        self._assert_stops_quickly(timeout=50, cancel=cancel)

    def test_timeout_kills_the_whole_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "child.pid"
            script = (
                "import subprocess,sys,time,pathlib;"
                f"child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid));"
                "time.sleep(60)"
            )
            result = run_cancellable(
                [sys.executable, "-c", script], timeout=0.5,
            )
            self.assertIsNone(result)
            child_pid = int(pid_file.read_text())

            def child_state():
                try:
                    stat_text = Path(f"/proc/{child_pid}/stat").read_text()
                except (FileNotFoundError, ProcessLookupError):
                    return "missing"
                return stat_text.rpartition(")")[2].split()[0]

            for _ in range(40):
                if child_state() in ("missing", "Z"):
                    break
                time.sleep(0.05)
            self.assertIn(child_state(), ("missing", "Z"))

    def test_invalid_utf8_output_is_replaced_not_raised(self):
        result = run_cancellable(
            [sys.executable, "-c", "import os; os.write(1, b'bad:\\xff\\n')"],
            timeout=5,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("bad:", result.stdout)


if __name__ == "__main__":
    unittest.main()
