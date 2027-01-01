import gzip
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / 'ops' / 'vm_actions' / 'sys_tmp_artifact_reclaim.py'

spec = importlib.util.spec_from_file_location('sys_tmp_artifact_reclaim', HELPER)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class SysTmpArtifactReclaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sys_tmp = Path(self.tmp.name).resolve()
        self.owner = os.geteuid()

    def canonical(self, path):
        return os.path.realpath(path)

    def run_helper(self, paths, apply=False):
        with mock.patch.object(helper, '_scan_ready', return_value=[self.canonical(p) for p in paths]):
            return helper.run(
                sys_tmp=str(self.sys_tmp), apply=apply,
                owner_uid=self.owner, use_sudo=False)

    def write_file(self, rel, size=70000):
        path = self.sys_tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        return path

    def test_apply_deletes_only_reviewed_delete_shapes(self):
        direct = self.sys_tmp / 'vmops-gw-old'
        direct.mkdir()
        (direct / 'data.bin').write_bytes(b'x' * 100)
        overflow = self.sys_tmp / 'devin-overflows-1001' / 'shell-old'
        overflow.mkdir(parents=True)
        (overflow / 'content.txt').write_bytes(b'x' * 200)
        cache = self.write_file('feat72_cache.pkl', size=100)
        unknown = self.sys_tmp / 'other-worktree'
        unknown.mkdir()
        (unknown / 'data.bin').write_text('keep')

        summary = self.run_helper([direct, overflow, cache], apply=True)

        self.assertFalse(direct.exists())
        self.assertFalse(overflow.exists())
        self.assertFalse(cache.exists())
        self.assertTrue(unknown.exists())
        self.assertEqual(summary['delete']['entries'], 3)
        self.assertEqual(summary['delete']['bytes'], 400)
        self.assertEqual(summary['scan']['errors'], 0)

    def test_apply_deletes_exact_ephemeral_test_dirs(self):
        broadcast = self.sys_tmp / 'broadcast-yield-test-a1B2c3'
        overlay = self.sys_tmp / 'docich-shared-overlay-Z9y8x7'
        critical = self.sys_tmp / 'soren91-critical-shots-reset-a1B2c3'
        legacy = self.sys_tmp / 'legacy-soviet-now-abc123_x'
        malformed = self.sys_tmp / 'broadcast-yield-test-a1B2c3x'
        malformed_python = self.sys_tmp / 'legacy-soviet-now-ABC123_x'
        for path in (broadcast, overlay, critical, legacy, malformed, malformed_python):
            path.mkdir()
            (path / 'data.bin').write_bytes(b'x' * 100)

        summary = self.run_helper([broadcast, overlay, critical, legacy], apply=True)

        self.assertFalse(broadcast.exists())
        self.assertFalse(overlay.exists())
        self.assertFalse(critical.exists())
        self.assertFalse(legacy.exists())
        self.assertTrue(malformed.exists())
        self.assertTrue(malformed_python.exists())
        self.assertEqual(summary['scan']['errors'], 0)
        self.assertEqual(summary['delete']['entries'], 4)
        self.assertEqual(summary['delete']['bytes'], 400)

    def test_apply_deletes_exact_runtime_scratch_dirs(self):
        scratch = self.sys_tmp / 'docich-tts-abc123_x'
        helper_dir = self.sys_tmp / 'soren91-launcher-z9y8x7w6'
        malformed = self.sys_tmp / 'docich-tts-abc123_x-extra'
        for path in (scratch, helper_dir, malformed):
            path.mkdir()
            (path / 'data.bin').write_bytes(b'x' * 100)

        summary = self.run_helper([scratch, helper_dir], apply=True)

        self.assertFalse(scratch.exists())
        self.assertFalse(helper_dir.exists())
        self.assertTrue(malformed.exists())
        self.assertEqual(summary['scan']['errors'], 0)
        self.assertEqual(summary['delete']['entries'], 2)
        self.assertEqual(summary['delete']['bytes'], 200)

    def test_apply_deletes_idle_tsuitate_work(self):
        sweep = self.sys_tmp / 'tsuitate-v41-sweep2'
        sweep.mkdir()
        (sweep / 'result.json').write_bytes(b'x' * 100)
        note = self.write_file('tsuitate-v41-notes.md', size=50)

        summary = self.run_helper([sweep, note], apply=True)

        self.assertFalse(sweep.exists())
        self.assertFalse(note.exists())
        self.assertEqual(summary['scan']['errors'], 0)
        self.assertEqual(summary['delete']['entries'], 2)
        self.assertEqual(summary['delete']['bytes'], 150)

    def test_malformed_ephemeral_name_is_fail_closed(self):
        valid = self.sys_tmp / 'broadcast-yield-test-a1B2c3'
        malformed = self.sys_tmp / 'broadcast-yield-test-a1B2c3x'
        for path in (valid, malformed):
            path.mkdir()
            (path / 'data.bin').write_bytes(b'x' * 100)

        summary = self.run_helper([valid, malformed], apply=True)

        self.assertTrue(valid.exists())
        self.assertTrue(malformed.exists())
        self.assertEqual(summary['scan']['errors'], 1)
        self.assertEqual(summary['delete']['entries'], 0)

    def test_dry_run_reports_without_mutating(self):
        direct = self.sys_tmp / 'vmops-config-old'
        direct.mkdir()
        (direct / 'data.bin').write_bytes(b'x' * 100)
        evidence = self.write_file('evidence-6306-decisions.jsonl')

        summary = self.run_helper([direct, evidence], apply=False)

        self.assertTrue(direct.exists())
        self.assertTrue(evidence.exists())
        self.assertFalse(Path(str(evidence) + '.gz').exists())
        self.assertEqual(summary['delete']['entries'], 1)
        self.assertEqual(summary['compress']['files'], 1)
        self.assertEqual(summary['compress']['input_bytes'], 70000)
        self.assertNotIn(str(self.sys_tmp), json.dumps(summary))
        self.assertNotIn('vmops-config-old', json.dumps(summary))

    def test_apply_compresses_loose_and_eval_tree_artifacts(self):
        loose = self.write_file('vmops-49613626485.log')
        evidence = self.write_file('decisions-6306r-previous.json')
        eval_file = self.write_file('tsuitate-exp/result.json')
        eval_dir = eval_file.parent
        old_eval_dir_time = time.time() - 4 * 86400
        os.utime(eval_dir, (old_eval_dir_time, old_eval_dir_time))

        summary = self.run_helper([loose, evidence, eval_file], apply=True)

        for original in (loose, evidence, eval_file):
            self.assertFalse(original.exists())
            gz_path = Path(str(original) + '.gz')
            self.assertTrue(gz_path.exists())
            with gzip.open(gz_path, 'rb') as handle:
                self.assertEqual(handle.read(1), b'x')
        self.assertEqual(summary['compress']['files'], 3)
        self.assertEqual(summary['compress']['input_bytes'], 210000)
        self.assertGreater(summary['compress']['output_bytes'], 0)
        self.assertLess(summary['compress']['output_bytes'], 210000)
        self.assertLessEqual(abs(eval_dir.stat().st_mtime - old_eval_dir_time), 1)

    def test_invalid_scan_output_is_fail_closed_without_touching_valid_entries(self):
        invalid = self.sys_tmp / 'other-worktree'
        invalid.mkdir()
        (invalid / 'data.bin').write_text('keep')
        valid = self.sys_tmp / 'vmops-gw-valid'
        valid.mkdir()
        (valid / 'data.bin').write_text('x')
        outside = Path(self.tmp.name).parent / 'outside'

        summary = self.run_helper([invalid, outside, valid], apply=True)

        self.assertTrue(invalid.exists())
        self.assertTrue(valid.exists())
        self.assertEqual(summary['scan']['errors'], 2)
        self.assertEqual(summary['delete']['entries'], 0)

    def test_hardlinked_cache_delete_candidate_is_not_mutated(self):
        cache = self.write_file('feat72_cache.pkl', size=100)
        other = self.sys_tmp / 'feat72-copy.pkl'
        os.link(cache, other)

        summary = self.run_helper([cache], apply=True)

        self.assertTrue(cache.exists())
        self.assertTrue(other.exists())
        self.assertEqual(summary['delete']['errors'], 1)
        self.assertEqual(summary['delete']['entries'], 0)

    def test_symlink_candidate_is_rejected_before_mutation(self):
        victim = self.write_file('victim.log')
        link = self.sys_tmp / 'vmops-gw-link'
        link.symlink_to(victim)

        summary = self.run_helper([link], apply=True)

        self.assertTrue(link.is_symlink())
        self.assertTrue(victim.exists())
        self.assertEqual(summary['scan']['errors'], 1)
        self.assertEqual(summary['delete']['entries'], 0)

    def test_nested_symlink_is_unlinked_without_touching_target(self):
        victim = self.write_file('victim.log')
        direct = self.sys_tmp / 'vmops-gw-nested-link'
        direct.mkdir()
        (direct / 'data.bin').write_text('x')
        (direct / 'link').symlink_to(victim)

        summary = self.run_helper([direct], apply=True)

        self.assertFalse(direct.exists())
        self.assertTrue(victim.exists())
        self.assertEqual(victim.read_bytes(), b'x' * 70000)
        self.assertEqual(summary['delete']['entries'], 1)

    def test_hardlinked_compressible_candidate_is_not_mutated(self):
        compressible = self.write_file('audit-6307.jsonl')
        hardlink = self.sys_tmp / 'audit-6308.jsonl'
        os.link(compressible, hardlink)

        summary = self.run_helper([compressible], apply=True)

        self.assertTrue(compressible.exists())
        self.assertTrue(hardlink.exists())
        self.assertFalse(Path(str(compressible) + '.gz').exists())
        self.assertEqual(summary['compress']['errors'], 1)

    def test_existing_gzip_and_too_small_file_are_not_mutated(self):
        already = self.write_file('decisions-6306.jsonl')
        Path(str(already) + '.gz').write_bytes(b'existing')
        small = self.write_file('audit-6307.jsonl', size=100)

        summary = self.run_helper([already, small], apply=True)

        self.assertTrue(already.exists())
        self.assertTrue(small.exists())
        self.assertEqual(Path(str(already) + '.gz').read_bytes(), b'existing')
        self.assertEqual(summary['compress']['errors'], 2)

    def test_sys_tmp_parent_mtime_is_not_restored_for_loose_files(self):
        loose = self.write_file('audit-6307.jsonl')
        old_ns = 1_300_000_000_000_000_000
        os.utime(self.sys_tmp, ns=(old_ns, old_ns))

        summary = self.run_helper([loose], apply=True)

        self.assertEqual(summary['compress']['files'], 1)
        self.assertNotEqual(self.sys_tmp.stat().st_mtime_ns, old_ns)

    def test_parent_replacement_does_not_receive_original_mtime(self):
        eval_file = self.write_file('tsuitate-exp/result.json')
        parent = eval_file.parent
        moved = self.sys_tmp / 'tsuitate-exp-moved'
        old_time = time.time() - 4 * 86400
        os.utime(parent, (old_time, old_time))
        original_ns = parent.stat().st_mtime_ns

        def replace_parent(*_args, **_kwargs):
            os.rename(parent, moved)
            parent.mkdir()
            replacement_time = time.time() - 86400
            os.utime(parent, (replacement_time, replacement_time))
            marker = moved / 'mutation-marker'
            marker.write_text('x')
            marker.unlink()
            return mock.Mock(returncode=0)

        with mock.patch.object(helper.subprocess, 'run', side_effect=replace_parent):
            helper._compress_candidate(
                self.canonical(eval_file), self.owner, self.sys_tmp,
            )

        replacement_ns = parent.stat().st_mtime_ns
        self.assertNotEqual(replacement_ns, original_ns)
        self.assertEqual(moved.stat().st_mtime_ns, original_ns)

    def test_scan_failure_is_fail_closed(self):
        direct = self.sys_tmp / 'vmops-gw-old'
        direct.mkdir()
        with mock.patch.object(helper, '_scan_ready', return_value=None):
            summary = helper.run(
                sys_tmp=str(self.sys_tmp), apply=True,
                owner_uid=self.owner, use_sudo=False)
        self.assertTrue(direct.exists())
        self.assertEqual(summary['scan']['errors'], 1)
        self.assertEqual(summary['delete']['entries'], 0)

    def test_compression_budget_defers_remaining_files(self):
        first = self.write_file('audit-6307.jsonl')
        second = self.write_file('audit-6308.jsonl')
        with mock.patch.object(helper, 'MAX_COMPRESS_INPUT_BYTES_PER_RUN', 70000):
            summary = self.run_helper([first, second], apply=True)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(summary['compress']['files'], 1)
        self.assertEqual(summary['compress']['deferred_files'], 1)

    def test_scan_command_uses_fixed_sudo_scan_ready_contract(self):
        completed = mock.Mock(returncode=0, stdout='')
        with mock.patch.object(helper.subprocess, 'run', return_value=completed) as run:
            result = helper._scan_ready('/tmp', Path('/x/scanner.py'), 1000)
        self.assertEqual(result, [])
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ['sudo', '-n'])
        self.assertIn('--scan-ready', command)
        self.assertIn('--owner-uid', command)
        self.assertEqual(command[-1], '1000')


if __name__ == '__main__':
    unittest.main()
