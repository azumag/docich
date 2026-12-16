import json
import subprocess
import tempfile
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
WF = ROOT / '.github/workflows/vm-operations.yml'
EXTRACT = ROOT / 'ops/vm_actions/extract_compare_commit_shas.py'


class ChatActivationWorkflowTest(unittest.TestCase):
    def test_deploy_hook_uses_fixed_workers_and_verified_scope(self):
        workflow = WF.read_text(encoding='utf-8')
        self.assertIn('Restart chat workers after reviewed chat runtime update', workflow)
        step = workflow.split('Restart chat workers after reviewed chat runtime update', 1)[1].split('- name:', 1)[0]
        self.assertIn('cat control/ops/vm_actions/restart_chat_kick_workers.sh |', step)
        self.assertIn('exec docich production $SHA', step)
        self.assertIn('soren_chat_activation_scope.py applied', step)
        self.assertIn('soren_chat_activation_scope.py deferred', step)
        self.assertIn('extract_compare_commit_shas.py', step)
        self.assertIn('SOREN_ADVANCED_FILES', step)
        self.assertIn('SOREN_ADVANCED_FROM', step)
        self.assertIn('SOREN_ADVANCED_TO', step)
        self.assertIn('scope_base_sha="$SOREN_ADVANCED_FROM"', step)
        self.assertNotIn('VM_COMMAND', step)
        # The one-shot epoch is per push. During partial projection the Soren
        # scope uses only bytes newly advanced by this deploy, not the broad
        # projection range that would repeat already-activated restarts.
        self.assertIn('git -C candidate diff --quiet "$BEFORE_SHA" "$SHA" -- ops/vm_actions/chat_worker_restart_epoch', step)
        self.assertIn('ops/vm_actions/chat_worker_restart_epoch', step)

    def test_epoch_file_is_bounded_fixed_content(self):
        self.assertRegex((ROOT / 'ops/vm_actions/chat_worker_restart_epoch').read_text(encoding='ascii'), r'\A[0-9]+\n\Z')

    def test_extract_compare_commit_shas_outputs_only_hex_shas(self):
        sha = 'a' * 40
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'compare.json'
            path.write_text(json.dumps({'commits': [{'sha': sha}], 'total_commits': 1}), encoding='utf-8')
            result = subprocess.run(['python3', str(EXTRACT), str(path)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, sha + '\n')

    def test_extract_compare_commit_shas_rejects_unbounded_or_malformed_input(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'compare.json'
            path.write_text(json.dumps({'commits': [{'sha': 'not-a-sha'}], 'total_commits': 1}), encoding='utf-8')
            result = subprocess.run(['python3', str(EXTRACT), str(path)], text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
