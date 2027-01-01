#!/usr/bin/env python3
"""Tests for the OpenCode hidden-retry guard."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUARD = ROOT / 'lib/opencode_rate_limit_guard.py'

class GuardTests(unittest.TestCase):
    def run_guard(self, script, timeout='3'):
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d) / 'cli.py'
            stub.write_text(script)
            return subprocess.run([sys.executable, str(GUARD), timeout, sys.executable, str(stub)], capture_output=True, text=True, timeout=8)

    def test_rate_limit_does_not_wait_for_cli_retry(self):
        start = time.monotonic()
        result = self.run_guard('import sys,time\nprint(\'timestamp=x level=ERROR message="stream error" error.error="AI_APICallError: Rate limit exceeded. Please try again later."\',file=sys.stderr,flush=True)\ntime.sleep(30)')
        self.assertEqual(result.returncode, 79, result.stderr)
        self.assertLess(time.monotonic()-start, 2)
        self.assertIn('rate limit', result.stderr)

    def test_timeout_kills_owned_grandchild(self):
        with tempfile.TemporaryDirectory() as d:
            marker = pathlib.Path(d)/'escaped'
            child = 'import time,pathlib; time.sleep(0.7); pathlib.Path(' + repr(str(marker)) + ').write_text("leaked")'
            script = 'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",' + repr(child) + ']); time.sleep(30)'
            result = self.run_guard(script, '0.2')
            self.assertEqual(result.returncode, 124)
            time.sleep(0.8)
            self.assertFalse(marker.exists(), 'CLI grandchild survived timeout')

    def test_success_preserves_only_answer(self):
        result = self.run_guard('import sys\nprint("timestamp=x level=INFO secret=DO_NOT_FORWARD",file=sys.stderr)\nprint("はい")')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'はい\n')
        self.assertNotIn('DO_NOT_FORWARD', result.stderr)

    def test_answer_mentioning_rate_limit_is_not_error(self):
        result = self.run_guard('print("Rate limit exceeded is an error message.")')
        self.assertEqual(result.returncode, 0)

    def test_real_timeout_is_not_rate_limit(self):
        result = self.run_guard('import time\ntime.sleep(30)', '0.2')
        self.assertEqual(result.returncode, 124)

    def test_oversized_structured_line_tail_is_not_forwarded(self):
        script = (
            'import sys,time\n'
            "sys.stderr.write('level=INFO secret=' + 'A'*262200)\n"
            'sys.stderr.flush()\n'
            'time.sleep(0.2)\n'
            "sys.stderr.write('LEAKED_TAIL\\n')\n"
            'sys.stderr.flush()\n'
        )
        result = self.run_guard(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('LEAKED_TAIL', result.stderr)
        self.assertNotIn('secret=', result.stderr)

    def test_selector_register_failure_still_kills_owned_process_group(self):
        spec = importlib.util.spec_from_file_location('rate_guard_test_module', GUARD)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as d:
            pid_file = pathlib.Path(d) / 'pid'
            child_script = 'import os,pathlib,time; pathlib.Path(' + repr(str(pid_file)) + ').write_text(str(os.getpid())); time.sleep(30)'
            class BrokenSelector:
                def register(self, *_args):
                    raise OSError('register failed')
                def close(self):
                    pass
            original_selector = module.selectors.DefaultSelector
            original_popen = module.subprocess.Popen
            def syncing_popen(*args, **kwargs):
                process = original_popen(*args, **kwargs)
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    # Path.write_text creates an empty file before the child
                    # finishes writing into it.  Wait for content so the test
                    # never races the child's own write on a loaded CI shard.
                    if pid_file.exists() and pid_file.read_text():
                        break
                    time.sleep(0.01)
                return process
            module.selectors.DefaultSelector = BrokenSelector
            module.subprocess.Popen = syncing_popen
            try:
                with self.assertRaises(OSError):
                    module.run(1, [sys.executable, '-c', child_script])
            finally:
                module.selectors.DefaultSelector = original_selector
                module.subprocess.Popen = original_popen
            pid = int(pid_file.read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_other_cli_error_remains_failure(self):
        result = self.run_guard('import sys\nprint("Error: invalid model",file=sys.stderr)\nsys.exit(1)')
        self.assertEqual(result.returncode, 1)
        self.assertIn('invalid model', result.stderr)

if __name__ == '__main__': unittest.main()
