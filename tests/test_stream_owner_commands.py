#!/usr/bin/env python3
"""Tests for the shell stream-owner command contract."""

from __future__ import annotations

from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "stream_owner_commands.sh"


def run_bash(body: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f'source "{HELPER}"\n{body}'],
        text=True,
        capture_output=True,
        timeout=10,
    )


class StreamOwnerCommandsTests(unittest.TestCase):
    def test_docich_owner_projects_supervisor_stop_and_pause_marker(self):
        result = run_bash(
            "stream_owner_defaults docich /tmp/soren /tmp/docich\n"
            'printf "%s\\n%s\\n%s\\n" "$STREAM_OWNER_STOP_CMD" "$STREAM_OWNER_RUN_CMD" "$STREAM_OWNER_PAUSE_MARKER"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "env PYTHONPATH=/tmp/docich/src python3 -m docich.stream_supervisor --root /tmp/soren stop\n"
            "true\n"
            "tmp/state/docich_stream.paused\n",
        )

    def test_retired_soren_owner_fails_closed(self):
        result = run_bash("stream_owner_defaults soren /tmp/soren /tmp/docich")
        self.assertNotEqual(result.returncode, 0)

    def test_unknown_owner_fails_closed(self):
        result = run_bash("stream_owner_defaults both /tmp/soren /tmp/docich")
        self.assertNotEqual(result.returncode, 0)

    def test_legacy_runner_stop_is_not_projected(self):
        text = HELPER.read_text(encoding="utf-8")
        self.assertNotIn("python3 lib/direct_stream.py stop", text)
        self.assertIn("docich.stream_supervisor", text)


if __name__ == "__main__":
    unittest.main()
