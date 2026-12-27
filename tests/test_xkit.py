import subprocess
from types import SimpleNamespace
from unittest import TestCase, mock

from docich.xkit import XKit


class TestFindWindow(TestCase):
    def test_without_timeout_uses_immediate_search(self):
        result = SimpleNamespace(returncode=1, stdout="", stderr="")
        with mock.patch("docich.xkit.procs.run", return_value=result) as run:
            self.assertIsNone(XKit(":98").find_window("Chrom"))

        argv = run.call_args.args[0]
        self.assertEqual(argv[:2], ["xdotool", "search"])
        self.assertNotIn("--sync", argv)
        self.assertIsNone(run.call_args.kwargs["timeout"])

    def test_with_timeout_uses_sync_search_bounded_by_timeout(self):
        result = SimpleNamespace(returncode=0, stdout="123\n", stderr="")
        with mock.patch("docich.xkit.procs.run", return_value=result) as run:
            self.assertEqual(XKit(":99").find_window("docich-robots", timeout=0.25), "123")

        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], ["xdotool", "search", "--sync"])
        self.assertEqual(run.call_args.kwargs["timeout"], 0.25)

    def test_timeout_slice_is_treated_as_not_found_yet(self):
        with mock.patch(
            "docich.xkit.procs.run",
            side_effect=subprocess.TimeoutExpired(["xdotool"], 0.25),
        ):
            self.assertIsNone(XKit(":99").find_window("docich-present", timeout=0.25))


class TestDisplayReady(TestCase):
    def test_display_probe_is_bounded(self):
        result = SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch("docich.xkit.procs.run", return_value=result) as run:
            self.assertTrue(XKit(":99").display_ready())
        self.assertEqual(run.call_args.kwargs["timeout"], 3)

    def test_display_probe_timeout_is_not_ready(self):
        with mock.patch(
            "docich.xkit.procs.run",
            side_effect=subprocess.TimeoutExpired(["xdpyinfo"], 3),
        ):
            self.assertFalse(XKit(":99").display_ready())


class TestTapSeq(TestCase):
    def test_tap_seq_is_one_xdotool_invocation(self):
        result = SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch("docich.xkit.procs.run", return_value=result) as run:
            XKit(":98").tap_seq(["a"], hold_ms=50, gap_ms=50, count=3)
        self.assertEqual(run.call_count, 1)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:2], ["xdotool", "keydown"])
        self.assertEqual(argv.count("keydown"), 3)
        self.assertEqual(argv.count("keyup"), 3)
        self.assertEqual(argv.count("sleep"), 6)
        self.assertIn("0.050", argv)

    def test_tap_seq_releases_keys_instead_of_replaying_on_error(self):
        result = SimpleNamespace(returncode=1, stdout="", stderr="")
        with mock.patch("docich.xkit.procs.run", return_value=result):
            kit = XKit(":98")
            kit.tap = mock.Mock()
            kit.keyup = mock.Mock()
            kit.tap_seq(["a"], hold_ms=50, gap_ms=50, count=2)
        self.assertEqual(kit.tap.call_count, 0)
        kit.keyup.assert_called_once_with(["a"])

    def test_tap_seq_timeout_releases_keys(self):
        with mock.patch("docich.xkit.procs.run",
                        side_effect=subprocess.TimeoutExpired(["xdotool"], 3)):
            kit = XKit(":98")
            kit.keyup = mock.Mock()
            kit.tap_seq(["a"], hold_ms=50, gap_ms=50, count=2)
        kit.keyup.assert_called_once_with(["a"])

    def test_tap_seq_has_a_bounded_timeout(self):
        result = SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch("docich.xkit.procs.run", return_value=result) as run:
            XKit(":98").tap_seq(["a"], hold_ms=50, gap_ms=50, count=3)
        self.assertAlmostEqual(run.call_args.kwargs["timeout"], 3 * 100 / 1000.0 + 2.0)

    def test_tap_seq_in_background_starts_one_bounded_xdotool_process(self):
        process = mock.Mock()
        with mock.patch("docich.xkit.subprocess.Popen", return_value=process) as popen:
            result = XKit(":98").tap_seq_in_background(["space"], hold_ms=30, gap_ms=10, count=4)
        self.assertIs(result, process)
        argv = popen.call_args.args[0]
        self.assertEqual(argv.count("keydown"), 4)
        self.assertEqual(argv.count("keyup"), 4)
        self.assertIn("0.030", argv)
        self.assertIn("0.010", argv)
        self.assertEqual(popen.call_args.kwargs["env"]["DISPLAY"], ":98")
        self.assertIs(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)


if __name__ == "__main__":
    import unittest

    unittest.main()
