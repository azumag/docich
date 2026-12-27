"""Shutdown cleanup contract for the otherwise-infinite agent loop."""
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.agent import loop  # noqa: E402


class TestRunAgentCleanup(unittest.TestCase):
    def _run_until_keyboard_interrupt(self, adapter, brain, tmp):
        game = SimpleNamespace(
            name="toire-go",
            agent=SimpleNamespace(interval_ms=250, brain="command"),
        )
        g = SimpleNamespace(
            state_dir=Path(tmp),
            agent=SimpleNamespace(default_interval_ms=500),
        )
        with mock.patch.object(loop, "load_game", return_value=game), \
                mock.patch.object(loop, "make_adapter", return_value=adapter), \
                mock.patch.object(loop.brains, "build_brain", return_value=brain), \
                mock.patch.object(loop, "_run_iteration", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                loop.run_agent(g, "toire-go")

    def test_keyboard_interrupt_cleans_adapter_before_closing_brain(self):
        calls = []
        adapter = SimpleNamespace(cleanup=lambda: calls.append("adapter"))
        brain = SimpleNamespace(close=lambda: calls.append("brain"))
        with tempfile.TemporaryDirectory() as tmp:
            self._run_until_keyboard_interrupt(adapter, brain, tmp)
        self.assertEqual(calls, ["adapter", "brain"])

    def test_adapter_cleanup_failure_does_not_skip_brain_close(self):
        calls = []

        def broken_cleanup():
            calls.append("adapter")
            raise RuntimeError("boom")

        adapter = SimpleNamespace(cleanup=broken_cleanup)
        brain = SimpleNamespace(close=lambda: calls.append("brain"))
        with tempfile.TemporaryDirectory() as tmp:
            self._run_until_keyboard_interrupt(adapter, brain, tmp)
        self.assertEqual(calls, ["adapter", "brain"])

    def test_shutdown_signal_handlers_are_restored_after_cleanup(self):
        before_term = signal.getsignal(signal.SIGTERM)
        before_hup = signal.getsignal(signal.SIGHUP)
        adapter = SimpleNamespace(cleanup=lambda: None)
        brain = SimpleNamespace(close=lambda: None)
        with tempfile.TemporaryDirectory() as tmp:
            self._run_until_keyboard_interrupt(adapter, brain, tmp)
        self.assertEqual(signal.getsignal(signal.SIGTERM), before_term)
        self.assertEqual(signal.getsignal(signal.SIGHUP), before_hup)


if __name__ == "__main__":
    unittest.main()
