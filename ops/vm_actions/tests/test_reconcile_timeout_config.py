"""docich#6175: the reviewed-helper timeout is a validated config knob.

The default stays 600 seconds; ``reconcile_timeout_seconds`` in the gateway
config must be an int within [60, 3600] and anything else fails config load
closed. The reconcile operation must thread the configured value into both
reviewed helper invocations.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ops.vm_actions.gateway as gateway


class ReconcileTimeoutValidationTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'VMOPS_TESTING': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.base = Path(tempfile.mkdtemp(prefix='vmops-timeout-'))
        self.state = self.base / 'state'
        self.state.mkdir()
        self.doc = self.base / 'docich'
        self.doc.mkdir()
        subprocess.run(['git', 'init', '-q', self.doc], check=True)

    def _write_config(self, extra):
        cfg = {'state': str(self.state), 'repos': {'docich': {'production': str(self.doc), 'mode': 'git'}}}
        cfg.update(extra)
        path = self.base / 'config.json'
        path.write_text(json.dumps(cfg))
        return path

    def _load(self, extra):
        return gateway.load_config(self._write_config(extra))

    def test_absent_key_uses_default(self):
        cfg = self._load({})
        self.assertNotIn('reconcile_timeout_seconds', cfg)
        self.assertEqual(gateway._reconcile_timeout(cfg), gateway.RECONCILE_TIMEOUT)

    def test_boundary_values_accepted(self):
        for value in (gateway.RECONCILE_TIMEOUT_MIN, 600, gateway.RECONCILE_TIMEOUT_MAX):
            with self.subTest(value=value):
                cfg = self._load({'reconcile_timeout_seconds': value})
                self.assertEqual(gateway._reconcile_timeout(cfg), value)

    def test_invalid_values_rejected_at_load(self):
        for value in (0, 59, 3601, -1, '600', 600.5, True, None, [600], {'seconds': 600}):
            with self.subTest(value=value):
                if value is None:
                    # A present-but-null key is not the same as an absent key.
                    extra = {'reconcile_timeout_seconds': None}
                else:
                    extra = {'reconcile_timeout_seconds': value}
                with self.assertRaises(ValueError):
                    self._load(extra)

    def test_manual_config_falls_back_to_default(self):
        # Configs that never passed through load_config (unit-test fixtures)
        # must not crash the use site and must not widen the budget.
        for value in ('600', 600.5, True, 0, 99999):
            with self.subTest(value=value):
                self.assertEqual(gateway._reconcile_timeout({'reconcile_timeout_seconds': value}),
                                 gateway.RECONCILE_TIMEOUT)


class ReconcileTimeoutPlumbingTests(unittest.TestCase):
    def test_run_reviewed_helper_passes_timeout_to_subprocess(self):
        script = b'raise SystemExit(0)\n'
        with tempfile.TemporaryFile() as log:
            with mock.patch.object(gateway.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess(args=[], returncode=0)
                gateway._run_reviewed_helper(script, ['a', 'b'], log, timeout=1200)
        self.assertEqual(run.call_args.kwargs.get('timeout'), 1200)

    def test_run_reviewed_helper_default_timeout_unchanged(self):
        script = b'raise SystemExit(0)\n'
        with tempfile.TemporaryFile() as log:
            with mock.patch.object(gateway.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess(args=[], returncode=0)
                gateway._run_reviewed_helper(script, ['a'], log)
        self.assertEqual(run.call_args.kwargs.get('timeout'), gateway.RECONCILE_TIMEOUT)

    def test_post_op_git_gc_uses_passed_timeout(self):
        with tempfile.TemporaryDirectory(prefix='vmops-gc-') as base:
            base = Path(base)
            state = base / 'state'
            state.mkdir()
            cfg = {'state': str(state)}
            script = b'import json; print(json.dumps({"gc": "skipped_interval"}))\n'
            with mock.patch.object(gateway, '_reviewed_helper', return_value=script), \
                    mock.patch.object(gateway.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess(
                    args=[], returncode=0, stdout=b'{"gc": "skipped_interval"}\n')
                verdict = gateway._post_op_git_gc(cfg, 'docich', base, '0' * 40, 'grace', timeout=1500)
        self.assertEqual(run.call_args.kwargs.get('timeout'), 1500)
        self.assertEqual(verdict.get('gc'), 'skipped_interval')


if __name__ == '__main__':
    unittest.main()
