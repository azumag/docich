import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCANNER = ROOT / 'ops/vm_actions/scan_sys_tmp_test_artifacts.py'

spec = importlib.util.spec_from_file_location('scan_sys_tmp_test_artifacts_tested', SCANNER)
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


def sparse_file(path, size):
    with open(path, 'wb') as handle:
        handle.seek(size - 1)
        handle.write(b'\0')


def age(path, days):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


class ScanSysTmpTestArtifactsTest(unittest.TestCase):
    def test_classify_candidate_covers_every_fixed_reclaim_family(self):
        root = Path('/tmp')
        cases = {
            'vmops-gw-old': ('test_artifact', 'delete'),
            'docich-tts-abc123_x': ('runtime_scratch_dir', 'delete'),
            'pytest-abc-venv': ('pytest_run', 'delete'),
            'sudachi-venv': ('reproducible_env', 'delete'),
            'feat1_cache.pkl': ('cache_file', 'delete'),
            'exp-loose.json': ('evaluation_artifact', 'compress'),
            'decisions-123r.jsonl': ('runtime_evidence_file', 'compress'),
            'vmops_watch.log': ('agent_log_file', 'compress'),
            'devin-overflows-abc/child': ('devin_overflow', 'delete'),
            'tsuitate-exp/foo.json': ('evaluation_artifact', 'compress'),
            'tsuitate-v41-sweep2': ('tsuitate_work', 'delete'),
            'tsuitate-eval-exp1.json.gz': ('tsuitate_work', 'delete'),
            'tsuitate-eval-exp1.json': ('tsuitate_work', 'delete'),
        }
        for rel, expected in cases.items():
            with self.subTest(rel=rel):
                self.assertEqual(scanner.classify_candidate(root, root / rel), expected)
                self.assertTrue(scanner._valid_candidate(root, root / rel))

        for rel in ('plain-workdir', 'my-tsuitate-notes', 'tsuitate-other/foo.json', 'devin-overflows-abc/child/grand', '../outside'):
            with self.subTest(rel=rel, invalid=True):
                self.assertIsNone(scanner.classify_candidate(root, root / rel))

    def run_scanner(self, *args):
        return subprocess.run(
            [sys.executable, str(SCANNER), *map(str, args)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)

    def test_scan_outputs_only_owned_idle_fixed_shape_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            overflow = root / 'devin-overflows-1001'
            old = overflow / 'shell-old'
            recent = overflow / 'shell-recent'
            small = overflow / 'shell-small'
            direct = root / 'vmops-gw-old'
            for path in (old, recent, small):
                path.mkdir(parents=True)
            direct.mkdir()
            sparse_file(old / 'content.txt', 70000)
            sparse_file(recent / 'content.txt', 70000)
            sparse_file(small / 'content.txt', 10)
            (direct / 'data.bin').write_text('x')
            for path in (old, small, direct):
                for child in path.iterdir():
                    age(child, 3)
                age(path, 3)
            malformed_direct = root / 'vmops-gw-'
            malformed_overflow = root / 'devin-overflows-'
            malformed_child = malformed_overflow / 'shell-old'
            malformed_child.mkdir(parents=True)
            malformed_direct.mkdir()
            sparse_file(malformed_child / 'content.txt', 70000)
            for path in (malformed_child / 'content.txt', malformed_child, malformed_overflow, malformed_direct):
                age(path, 3)

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(old), os.path.realpath(small), os.path.realpath(direct)})

    def test_scan_outputs_only_exact_ephemeral_test_dirs(self):
        prefixes = (
            'broadcast-yield-test',
            'burial-evidence',
            'burial-evidence-cli',
            'docich-browser-owner',
            'docich-context',
            'docich-owned-broadcast',
            'docich-shared-overlay',
            'docich-speedrun-timer',
            'docich-stage-owner',
            'docich-visibility',
            'evaluate-deadline',
            'evaluate-deadline-jev',
            'evaluate-deadline-ok',
            'game-lifecycle-node',
            'game-lifecycle-node-identity',
            'game-lifecycle-node-invalid',
            'game-observation',
            'golden-docich-shadow',
            'legacy-soviet-now',
            'paper-improve-overlay',
            's91-profile',
            's91-report',
            'soren-ab-overlay',
            'soren-no-ab-overlay',
            'soren-broadcast-improve',
            'soren-broadcast-nethack',
            'soren-broadcast-overlay',
            'soren-broadcast-system-metrics',
            'soren-direct-overlay',
            'soren-docich-state',
            'soren-overlay-selection',
            'soren-vis',
            'soren91-audio-admission',
            'soren91-bootstrap',
            'soren91-calibration',
            'soren91-comment-variation',
            'soren91-critical-shots',
            'soren91-critical-shots-fallback',
            'soren91-critical-shots-reset',
            'soren91-critical-shots-skip',
            'soren91-critical-shots-duplicate',
            'soren91-history-report',
            'soren91-history-session',
            'soren91-history-session-evidence',
            'soren91-jev-follow',
            'soren91-jev-queue',
            'soren91-jev-rename',
            'soren91-latency',
            'soren91-mute',
            'soren91-old-anchor',
            'soren91-outside',
            'soren91-reject-frames',
            'soren91-retention',
            'soren91-retention-outside',
            'soren91-session-shots',
            'soviet-static-build',
            'soviet-static-external',
            'stage-docich',
            'stale-mute-e2e',
            'twica-legacy',
            'twica-policy',
            'twica-roles',
            'twica-real',
            'yield-startup',
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            positives = tuple(
                root / (f'{prefix}-abc123_x' if prefix in {
                    'golden-docich-shadow', 'legacy-soviet-now'}
                        else f'{prefix}-a1B2c3')
                for prefix in prefixes)
            negatives = (
                root / 'broadcast-yield-test-qweRT6',
                root / 'broadcast-yield-test-a1B2c',
                root / 'docich-shared-overlay-Z9y8x7_extra',
                root / 'cdp-host-smoke-a1B2c3',
                root / 'golden-docich-shadow-abc123_x9',
                root / 'legacy-soviet-now-ABC123_x',
                root / 'unreviewed-test-a1B2c3',
                root / 'kick_daemon_test_pusher-a1B2c3',
                root / 'soren91-critical-shots-move-a1B2c3',
            )
            for path in positives + negatives:
                path.mkdir()
                data = path / 'data.bin'
                data.write_text('x')
                age(data, 3)
                age(path, 3)
            recent = negatives[0]
            stamp = time.time()
            os.utime(recent / 'data.bin', (stamp, stamp))
            os.utime(recent, (stamp, stamp))

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(path) for path in positives})

    def test_scan_outputs_only_exact_idle_runtime_scratch_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            positives = (
                root / 'soren-english-tts.a1B2c3',
                root / 'eloop_radio_factcheck_a1B2c3D4',
                root / 'docich-tts-abc123_x',
                root / 'docich-overlay-z9y8x7w6',
                root / 'soren-repair-model-abc123_x',
                root / 'vm-repair-broker-z9y8x7w6',
                root / 'soren91-launcher-qwe123_x',
                root / 'docich-comment-canary-abc123_x',
                root / 'docich-web-material-z9y8x7w6',
                root / 'docich-web-batch-abc123_x',
                root / 'docich-bot-weights-z9y8x7w6',
                root / 'docich-paper-primary-abc123_x',
                root / 'docich-ninvaders-cand-z9y8x7w6',
                root / 'docich-say-text-abc123_x',
            )
            negatives = (
                root / 'soren-english-tts.a1B2c',
                root / 'docich-tts-abc123_x-extra',
                root / 'docich-chat-ABC123_x',
                root / 'eloop_radio_parse_a1B2c3D4x',
                root / 'retro-smoke.oldA12',
                root / 'soren-repair-model-abc123_x-extra',
                root / 'vm-repair-broker-ABC123_x',
                root / 'docich-web-batch-abc123_xextra',
            )
            recent = root / 'soren-english-tts.qweRT6'
            for path in positives + negatives + (recent,):
                path.mkdir()
                data = path / 'data.bin'
                data.write_text('x')
                age(data, 3)
                age(path, 3)
            stamp = time.time()
            os.utime(recent / 'data.bin', (stamp, stamp))
            os.utime(recent, (stamp, stamp))

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(path) for path in positives})

    def test_scan_reproducible_dirs_apply_policy_idle_windows(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_sudachi = root / 'sudachi-venv'
            old_pytest = root / 'pytest-9-venv-docich6802'
            recent_pytest = root / 'pytest-10-venv-docich7108'
            recent_docich = root / 'docich-pr6268-inspect'
            rescue = root / 'worktree-rescue-20261206'
            for path, days in ((old_sudachi, 8), (old_pytest, 2), (recent_pytest, 0.5),
                               (recent_docich, 3), (rescue, 10)):
                path.mkdir()
                data = path / 'data.bin'
                data.write_text('x')
                age(data, days)
                age(path, days)

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(old_sudachi), os.path.realpath(old_pytest)})

    def test_scan_cache_files_require_seven_idle_days_and_single_link(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_feat = root / 'feat72_cache.pkl'
            old_ohlcv = root / 'ohlcv43_cache.pkl'
            old_bitbank = root / 'bitbank_jpy_5m_3d.json'
            old_free = root / 'free_strategy_lab_ohlcv_cache.json'
            recent = root / 'feat73_cache.pkl'
            hardlinked = root / 'ohlcv44_cache.pkl'
            hardlink_copy = root / 'ohlcv44-copy.pkl'
            other = root / 'strategy_cache.pkl'
            for path in (old_feat, old_ohlcv, old_bitbank, old_free, recent, hardlinked, other):
                path.write_bytes(b'x')
            os.link(hardlinked, hardlink_copy)
            for path in (old_feat, old_ohlcv, old_bitbank, old_free, hardlinked, other):
                age(path, 8)
            age(recent, 3)

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(old_feat), os.path.realpath(old_ohlcv),
                os.path.realpath(old_bitbank), os.path.realpath(old_free)})

    def test_scan_rejects_recent_nested_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            candidate = root / 'devin-overflows-1001' / 'shell-old'
            nested = candidate / 'nested'
            nested.mkdir(parents=True)
            sparse_file(candidate / 'content.txt', 70000)
            (nested / 'fresh').write_text('x')
            stamp = time.time() - 3 * 86400
            os.utime(candidate / 'content.txt', (stamp, stamp))
            os.utime(nested, (stamp, stamp))
            os.utime(candidate, (stamp, stamp))

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '')

    @unittest.skipUnless(os.path.isdir('/proc'), 'refs mode requires Linux procfs')
    def test_refs_outputs_candidate_referenced_by_process_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            candidate = root / 'vmops-gw-cwdinuse'
            idle = root / 'vmops-gw-idle'
            candidate.mkdir()
            idle.mkdir()
            proc = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(30)'],
                cwd=str(candidate), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
            deadline = time.time() + 5
            expected = os.path.realpath(candidate)
            while time.time() < deadline:
                try:
                    cwd = os.readlink(f'/proc/{proc.pid}/cwd')
                except OSError:
                    cwd = ''
                if cwd == expected:
                    break
                time.sleep(0.05)
            else:
                self.fail('child process did not expose candidate cwd')

            result = subprocess.run(
                ['sudo', '-n', sys.executable, str(SCANNER), '--sys-tmp', str(root),
                 '--refs', str(candidate), str(idle)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [os.path.realpath(candidate)])


    @unittest.skipUnless(os.path.isdir('/proc'), 'scan-ready mode requires Linux procfs')
    def test_scan_ready_filters_process_cwd_reference(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            referenced = root / 'vmops-gw-cwdinuse'
            idle = root / 'vmops-gw-idle'
            for path in (referenced, idle):
                path.mkdir()
                data = path / 'data.bin'
                data.write_text('x')
                age(data, 3)
                age(path, 3)
            proc = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(30)'],
                cwd=str(referenced), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
            deadline = time.time() + 5
            expected = os.path.realpath(referenced)
            while time.time() < deadline:
                try:
                    cwd = os.readlink(f'/proc/{proc.pid}/cwd')
                except OSError:
                    cwd = ''
                if cwd == expected:
                    break
                time.sleep(0.05)
            else:
                self.fail('child process did not expose candidate cwd')

            result = subprocess.run(
                ['sudo', '-n', sys.executable, str(SCANNER), '--sys-tmp', str(root),
                 '--scan-ready', '--owner-uid', str(os.geteuid())],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [os.path.realpath(idle)])


    def test_scan_selects_only_tsuitate_work_idle_for_three_days(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / 'tsuitate-v41-sweep2'
            old_file = root / 'tsuitate-v41-notes.md'
            old_eval_dir = root / 'tsuitate-exp'
            recent = root / 'tsuitate-v43-sweep1'
            touched_inside = root / 'tsuitate-candidates'
            checkout = root / 'tsuitate-worktree'
            hardlinked = root / 'tsuitate-linked.json'
            unrelated = root / 'my-tsuitate-notes'
            for directory in (old_dir, old_eval_dir, recent, touched_inside, checkout, unrelated):
                directory.mkdir()
                (directory / 'result.json').write_bytes(b'x' * 70000)
            (checkout / '.git').write_text('gitdir: elsewhere')
            old_file.write_text('x')
            hardlinked.write_text('x')
            os.link(hardlinked, root / 'other-link')
            (root / 'tsuitate-link').symlink_to(unrelated, target_is_directory=True)
            for path in root.rglob('*'):
                if not path.is_symlink():
                    age(path, 4)
            for path in (recent / 'result.json', recent):
                age(path, 2)
            age(touched_inside / 'result.json', 2)

            result = self.run_scanner('--sys-tmp', root)

            self.assertEqual(result.returncode, 0, result.stderr)
            # The whole idle directory supersedes compressing its contents.
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(path) for path in (old_dir, old_file, old_eval_dir)})

    def test_oversized_tsuitate_tree_is_kept_without_stopping_the_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            large = root / 'tsuitate-large'
            other = root / 'vmops-gw-old'
            for directory in (large, other):
                directory.mkdir()
            for index in range(5):
                (large / str(index)).write_text('x')
                age(large / str(index), 4)
            for directory in (large, other):
                age(directory, 4)
            limit = scanner.MAX_ENTRIES_PER_CANDIDATE
            self.addCleanup(setattr, scanner, 'MAX_ENTRIES_PER_CANDIDATE', limit)
            scanner.MAX_ENTRIES_PER_CANDIDATE = 3
            self.assertEqual(scanner.scan(root), [os.path.realpath(other)])

    @unittest.skipUnless(os.path.isdir('/proc'), 'scan-ready mode requires Linux procfs')
    def test_scan_ready_keeps_tsuitate_directory_in_use(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            used = root / 'tsuitate-used'
            idle = root / 'tsuitate-idle'
            for directory in (used, idle):
                directory.mkdir()
                (directory / 'data.json').write_text('x')
                age(directory / 'data.json', 4)
                age(directory, 4)
            with open(used / 'data.json', encoding='utf-8'):
                result = subprocess.run(
                    ['sudo', '-n', sys.executable, str(SCANNER), '--sys-tmp', str(root),
                     '--scan-ready', '--owner-uid', str(os.geteuid())],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [os.path.realpath(idle)])


    def test_tsuitate_work_gate_summary_has_fixed_reject_counts_without_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            idle = root / 'tsuitate-idle'
            not_idle = root / 'tsuitate-recent-inside'
            checkout = root / 'tsuitate-checkout'
            hardlinked = root / 'tsuitate-hardlinked.json'
            symlink = root / 'tsuitate-link'
            unrelated = root / 'plain-workdir'
            for directory in (idle, not_idle, checkout, unrelated):
                directory.mkdir()
                (directory / 'result.json').write_text('x')
            (checkout / '.git').write_text('gitdir: elsewhere')
            hardlinked.write_text('x')
            os.link(hardlinked, root / 'other-link')
            symlink.symlink_to(idle, target_is_directory=True)
            for path in root.rglob('*'):
                if not path.is_symlink():
                    age(path, 4)
            for path in (idle, not_idle, checkout, unrelated, hardlinked):
                age(path, 4)
            age(not_idle / 'result.json', 1)

            summary = scanner.summarize_tsuitate_work_gate(root, os.geteuid())

            self.assertTrue(summary['scan_complete'])
            self.assertEqual(summary['reference_gate'], 'required')
            self.assertEqual(summary['idle_seconds'], scanner.TSUITATE_WORK_IDLE_SECONDS)
            self.assertEqual(summary['seen_count'], 5)
            self.assertEqual(summary['pre_reference_candidate_count'], 1)
            self.assertEqual(summary['reject_not_idle_count'], 1)
            self.assertEqual(summary['reject_not_idle_root_count'], 0)
            self.assertEqual(summary['reject_not_idle_descendant_count'], 1)
            self.assertEqual(summary['first_not_idle_probe_age_1d_3d_count'], 1)
            self.assertEqual(summary['first_not_idle_probe_age_lt1h_count'], 0)
            self.assertEqual(summary['first_not_idle_probe_age_future_count'], 0)
            self.assertEqual(summary['reject_git_present_count'], 1)
            self.assertEqual(summary['reject_hardlink_count'], 1)
            self.assertEqual(summary['reject_type_count'], 1)
            self.assertEqual(summary['reject_owner_count'], 0)
            self.assertEqual(summary['reject_scan_incomplete_count'], 0)
            rendered = str(summary)
            for path in (idle, not_idle, checkout, hardlinked, symlink):
                self.assertNotIn(str(path), rendered)
                self.assertNotIn(path.name, rendered)

    def test_tsuitate_work_gate_summary_splits_root_and_descendant_idle_probes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            recent_root = root / 'tsuitate-recent-root'
            future_child = root / 'tsuitate-future-child'
            for directory in (recent_root, future_child):
                directory.mkdir()
                child = directory / 'result.json'
                child.write_text('x')
                age(child, 4)
                age(directory, 4)
            os.utime(recent_root, None)
            future_stamp = time.time() + 3600
            os.utime(future_child / 'result.json', (future_stamp, future_stamp))

            summary = scanner.summarize_tsuitate_work_gate(root, os.geteuid())

            self.assertTrue(summary['scan_complete'])
            self.assertEqual(summary['seen_count'], 2)
            self.assertEqual(summary['reject_not_idle_count'], 2)
            self.assertEqual(summary['reject_not_idle_root_count'], 1)
            self.assertEqual(summary['reject_not_idle_descendant_count'], 1)
            self.assertEqual(summary['first_not_idle_probe_age_lt1h_count'], 1)
            self.assertEqual(summary['first_not_idle_probe_age_future_count'], 1)
            self.assertEqual(summary['first_not_idle_probe_age_1h_1d_count'], 0)
            self.assertEqual(summary['first_not_idle_probe_age_1d_3d_count'], 0)


    def test_tsuitate_work_gate_summary_marks_oversized_tree_scan_incomplete(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            large = root / 'tsuitate-large'
            large.mkdir()
            for index in range(4):
                (large / str(index)).write_text('x')
                age(large / str(index), 4)
            age(large, 4)
            limit = scanner.MAX_ENTRIES_PER_CANDIDATE
            self.addCleanup(setattr, scanner, 'MAX_ENTRIES_PER_CANDIDATE', limit)
            scanner.MAX_ENTRIES_PER_CANDIDATE = 3

            summary = scanner.summarize_tsuitate_work_gate(root, os.geteuid())

            self.assertFalse(summary['scan_complete'])
            self.assertEqual(summary['seen_count'], 1)
            self.assertEqual(summary['reject_scan_incomplete_count'], 1)
            self.assertEqual(summary['reject_not_idle_count'], 0)
            self.assertEqual(summary['pre_reference_candidate_count'], 0)

    def test_tsuitate_work_gate_summary_counts_wrong_owner_before_idle_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            idle = root / 'tsuitate-idle'
            idle.mkdir()
            (idle / 'result.json').write_text('x')
            age(idle / 'result.json', 4)
            age(idle, 4)

            summary = scanner.summarize_tsuitate_work_gate(root, os.geteuid() + 1)

            self.assertTrue(summary['scan_complete'])
            self.assertEqual(summary['seen_count'], 1)
            self.assertEqual(summary['reject_owner_count'], 1)
            self.assertEqual(summary['pre_reference_candidate_count'], 0)

    def test_scan_outputs_idle_compressible_text_artifacts_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            loose = root / 'ab-case.json'
            tsuitate_eval = root / 'tsuitate-eval-candidates12-deadbeef.json'
            tsuitate_ab = root / 'tsuitate-ab-v29-dropfwd4.json'
            replaylab = root / 'tsuitate-v29-replaylab-independent.json'
            devin_eval = root / 'devin-eval-sweep1.json'
            dsh_ab = root / 'dsh-ab-v28.json'
            eval_final = root / 'eval-v25-final.json'
            day_old_eval = root / 'eval-v26-final.json'
            devin_export = root / 'devin-export-20261215.json'
            dsh_evidence = root / 'dsh-burial-evidence.json'
            recent = root / 'exp-recent.json'
            small = root / 'lab-small.json'
            evidence = root / 'decisions-6306.jsonl'
            runtime_json = root / 'decisions-6306r-previous.json'
            ops_log = root / 'vmops-49613626485.log'
            recent_evidence = root / 'audit-6307.jsonl'
            tsuitate_records = root / 'tsuitate-records-6306.json'
            png = root / 'pursuit-1.png'
            eval_dir = root / 'tsuitate-exp'
            dated_dir = root / 'tsuitate-eval-20261215-verify'
            unrelated = root / 'issue-round-20261206'
            for directory in (eval_dir, dated_dir, unrelated):
                directory.mkdir()
            in_dir = eval_dir / 'result.json'
            in_dated = dated_dir / 'result.pkl'
            generator = eval_dir / 'brain-variant.js'
            has_gz = eval_dir / 'already.json'
            unrelated_json = unrelated / 'result.json'
            for path in (loose, tsuitate_eval, tsuitate_ab, replaylab, devin_eval,
                         dsh_ab, eval_final, day_old_eval, devin_export, dsh_evidence,
                         recent, small, evidence, runtime_json, ops_log, recent_evidence,
                         tsuitate_records, png, in_dir, in_dated,
                         generator, has_gz, unrelated_json):
                path.write_bytes(b'x' * 70000)
            (eval_dir / 'already.json.gz').write_bytes(b'gz')
            for path, days in ((loose, 4), (tsuitate_eval, 4), (tsuitate_ab, 4),
                               (replaylab, 4), (devin_eval, 4), (dsh_ab, 4),
                               (eval_final, 4), (day_old_eval, 1.5),
                               (devin_export, 10), (dsh_evidence, 10),
                               (recent, 0.5), (small, 4), (evidence, 10),
                               (runtime_json, 10), (ops_log, 4), (recent_evidence, 2),
                               (tsuitate_records, 10), (png, 10), (in_dir, 4),
                               (in_dated, 4), (generator, 4), (has_gz, 4),
                               (unrelated_json, 4)):
                age(path, days)
            small.write_bytes(b'x')

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(loose), os.path.realpath(tsuitate_eval),
                os.path.realpath(tsuitate_ab), os.path.realpath(replaylab),
                os.path.realpath(devin_eval), os.path.realpath(dsh_ab),
                os.path.realpath(eval_final), os.path.realpath(day_old_eval),
                os.path.realpath(evidence), os.path.realpath(tsuitate_records),
                os.path.realpath(runtime_json), os.path.realpath(ops_log),
                os.path.realpath(in_dir), os.path.realpath(in_dated)})

    @unittest.skipUnless(os.path.isdir('/proc'), 'scan-ready mode requires Linux procfs')
    def test_scan_ready_filters_process_fd_reference_for_eval_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            referenced = root / 'ab-referenced.json'
            idle = root / 'ab-idle.json'
            for path in (referenced, idle):
                path.write_bytes(b'x' * 70000)
                age(path, 4)
            child_env = dict(os.environ)
            child_env['CANDIDATE_DATA'] = str(referenced)
            proc = subprocess.Popen(
                [sys.executable, '-c', 'import os,time; os.open(os.environ["CANDIDATE_DATA"], os.O_RDONLY); time.sleep(30)'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_env)
            self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
            deadline = time.time() + 5
            fd_open = False
            while time.time() < deadline:
                fd_dir = f'/proc/{proc.pid}/fd'
                try:
                    targets = [os.readlink(os.path.join(fd_dir, fd)) for fd in os.listdir(fd_dir)]
                except OSError:
                    targets = []
                if os.path.realpath(str(referenced)) in targets:
                    fd_open = True
                    break
                time.sleep(0.05)
            self.assertTrue(fd_open, 'child process did not expose candidate fd')

            result = subprocess.run(
                ['sudo', '-n', sys.executable, str(SCANNER), '--sys-tmp', str(root),
                 '--scan-ready', '--owner-uid', str(os.geteuid())],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [os.path.realpath(idle)])

    def test_refs_rejects_shape_outside_fixed_allowlist(self):
        with tempfile.TemporaryDirectory() as td:
            result = self.run_scanner('--sys-tmp', td, '--refs', Path(td) / 'unrelated')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
