import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WF = ROOT / '.github/workflows/vm-operations.yml'


class RadioActivationWorkflowTest(unittest.TestCase):
    def test_deploy_hook_uses_fixed_worker_and_verified_scope(self):
        workflow = WF.read_text(encoding='utf-8')
        self.assertIn('Restart radio worker after reviewed Soren runtime update', workflow)
        step = workflow.split('Restart radio worker after reviewed Soren runtime update', 1)[1].split('- name:', 1)[0]
        self.assertIn('cat control/ops/vm_actions/restart_radio_worker.sh |', step)
        self.assertIn('exec docich production $SHA', step)
        self.assertIn('soren_restart_scope.py', step)
        self.assertIn('soren_radio_activation_scope.py deferred', step)
        self.assertIn('extract_compare_commit_shas.py', step)
        self.assertIn('SOREN_ADVANCED_FILES', step)
        self.assertIn('SOREN_ADVANCED_FROM', step)
        self.assertIn('SOREN_ADVANCED_TO', step)
        self.assertIn('scope_base_sha="$SOREN_ADVANCED_FROM"', step)
        self.assertNotIn('VM_COMMAND', step)
        # Full projection keeps the historical broad fail-closed scope. Partial
        # projection uses only bytes advanced by this deploy so old radio history
        # cannot retrigger a resident-worker replacement.
        self.assertIn('== applied &&', step)
        self.assertIn('== deferred ]]; then', step)
        # The epoch is a one-shot push decision and is not compared with the
        # deferred projection base, which would repeat it on unrelated deploys.
        self.assertIn('push_before_sha="$BEFORE_SHA"', step)
        self.assertIn('git -C candidate diff --quiet "$push_before_sha" "$SHA" -- ops/vm_actions/radio_worker_restart_epoch', step)
        self.assertNotIn('git -C candidate diff --quiet "$scope_base_sha" "$SHA" -- ops/vm_actions/radio_worker_restart_epoch', step)
        # The one-shot epoch must be evaluated even when this push advanced no
        # Soren files at all; otherwise the activation rollout itself would be
        # skipped before the epoch comparison.
        self.assertLess(
            step.index('ops/vm_actions/radio_worker_restart_epoch'),
            step.index('scope_base_sha="$BEFORE_SHA"'),
        )
        self.assertLess(step.index('restart_required=0'), step.index('scope_base_sha="$BEFORE_SHA"'))

    def test_epoch_file_is_bounded_fixed_timestamp(self):
        self.assertRegex(
            (ROOT / 'ops/vm_actions/radio_worker_restart_epoch').read_text(encoding='ascii'),
            r'\A20[0-9]{2}-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-5][0-9][+-][0-2][0-9]:[0-5][0-9]\n\Z',
        )


if __name__ == '__main__':
    unittest.main()
