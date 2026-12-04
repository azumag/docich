"""docich#6175: rc 66 from the submodule helper must preserve A/B refusal.

The helper uses rc 66 only for its own last-minute A/B gate refusal.  The
gateway re-checks the gate so a race with a just-cleared experiment remains a
generic reconcile refusal, but a still-refused gate must keep the fixed
``ab gate refused`` reason instead of collapsing into ``operation_rejected``.
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ops.vm_actions.gateway as gateway


class ReconcileAbGateRefusalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='vmops-reconcile-ab-')
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.state = base / 'state'
        self.state.mkdir()
        self.repo = base / 'docich'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', self.repo], check=True)
        subprocess.run(['git', '-C', self.repo, 'config', 'user.email', 'tests@example.invalid'], check=True)
        subprocess.run(['git', '-C', self.repo, 'config', 'user.name', 'vmops tests'], check=True)
        subprocess.run(['git', '-C', self.repo, 'commit', '--allow-empty', '-qm', 'initial'], check=True)
        self.sha = subprocess.check_output(
            ['git', '-C', self.repo, 'rev-parse', 'HEAD'], text=True,
        ).strip()
        self.cfg = {
            'state': str(self.state),
            'repos': {'docich': {'production': str(self.repo), 'mode': 'git'}},
        }

    def _run_reconcile(self, helper_rc, gate_results):
        payload = ('0' * 40, '1' * 40, '2' * 40, [])
        with mock.patch.object(gateway, '_reconcile_payload', return_value=payload), \
                mock.patch.object(gateway, '_reconcile_git', return_value=''), \
                mock.patch.object(gateway, '_reviewed_helper', side_effect=[b'root', b'sub']), \
                mock.patch.object(gateway, '_run_reviewed_helper', side_effect=[0, helper_rc]) as run_helper, \
                mock.patch.object(gateway, '_enforce_ab_gate', side_effect=gate_results) as enforce:
            with self.assertRaises(ValueError) as caught:
                gateway.reconcile_presynced(self.cfg, 'docich', 'production', self.sha)
        return str(caught.exception), enforce, run_helper

    def test_rc66_still_refused_recheck_raises_ab_gate_refused(self):
        reason, enforce, run_helper = self._run_reconcile(
            gateway.AB_GATE_HELPER_RC,
            [None, ValueError('ab gate refused')],
        )
        self.assertEqual(reason, 'ab gate refused')
        self.assertEqual(enforce.call_count, 2)
        self.assertTrue(enforce.call_args_list[1].args[2].endswith('-helper'))
        self.assertEqual(run_helper.call_count, 2)

    def test_rc66_cleared_recheck_falls_back_to_generic_refusal(self):
        reason, enforce, run_helper = self._run_reconcile(
            gateway.AB_GATE_HELPER_RC,
            [None, gateway.ab_gate.CLEAR],
        )
        self.assertEqual(reason, 'presynced reconcile refused')
        self.assertEqual(enforce.call_count, 2)
        self.assertEqual(run_helper.call_count, 2)

    def test_non_ab_helper_failure_stays_generic_without_recheck(self):
        reason, enforce, run_helper = self._run_reconcile(1, [None])
        self.assertEqual(reason, 'presynced reconcile refused')
        self.assertEqual(enforce.call_count, 1)
        self.assertEqual(run_helper.call_count, 2)


if __name__ == '__main__':
    unittest.main()
