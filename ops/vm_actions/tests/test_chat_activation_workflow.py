from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
WF = ROOT / '.github/workflows/vm-operations.yml'


class ChatActivationWorkflowTest(unittest.TestCase):
    def test_deploy_hook_uses_fixed_workers_and_verified_scope(self):
        workflow = WF.read_text(encoding='utf-8')
        self.assertIn('Restart chat workers after reviewed chat runtime update', workflow)
        step = workflow.split('Restart chat workers after reviewed chat runtime update', 1)[1].split('- name:', 1)[0]
        self.assertIn('cat control/ops/vm_actions/restart_chat_kick_workers.sh |', step)
        self.assertIn('exec docich production $SHA', step)
        self.assertIn('soren_chat_activation_scope.py applied', step)
        # Owner decision 2026-12-20: deploys are never deferred, so the
        # activation scope is always the applied projection range.
        self.assertNotIn('soren_chat_activation_scope.py deferred', step)
        self.assertNotIn('extract_compare_commit_shas.py', step)
        self.assertNotIn('SOREN_ADVANCED', step)
        self.assertNotIn('VM_COMMAND', step)
        # The one-shot epoch is per push.
        self.assertIn('git -C candidate diff --quiet "$BEFORE_SHA" "$SHA" -- ops/vm_actions/chat_worker_restart_epoch', step)
        self.assertIn('ops/vm_actions/chat_worker_restart_epoch', step)
        self.assertIn('kick_chat.sh kick_chat_daemon.mjs scripts/kick/kick_worker.sh', step)

    def test_epoch_file_is_bounded_fixed_content(self):
        self.assertRegex((ROOT / 'ops/vm_actions/chat_worker_restart_epoch').read_text(encoding='ascii'), r'\A[0-9]+\n\Z')


if __name__ == '__main__':
    unittest.main()
