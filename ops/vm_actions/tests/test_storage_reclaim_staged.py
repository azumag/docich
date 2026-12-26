import gzip, json, os, re, subprocess, sys, tempfile, time, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / 'ops' / 'vm_actions' / 'storage_reclaim_staged.sh'
STAGES = ['journal_vacuum','apt_clean','snap_disabled','snapd_cache','docker_prune','logrotate_install','logrotate_run','sys_tmp_test_artifacts']
GRAMMAR = re.compile(r'^stage=(?:' + '|'.join(STAGES) + r') result=(?:ok|failed) reason=(?:none|sudo_denied|command_failed|not_present|skipped)$')

class StagedTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.fake_sys_tmp = Path(self.tempdir.name) / 'sys-tmp'
        self.fake_sys_tmp.mkdir()

    def run_helper(self, apply=False, stage=None, extra=None, env_override=None, cwd=None):
        env = dict(os.environ)
        env['APPLY'] = '1' if apply else '0'
        argv = ['/bin/bash', '--noprofile', '--norc', '-euo', 'pipefail', str(HELPER)]
        if stage:
            argv += ['--stage', stage]
        if not (extra and '--sys-tmp' in extra):
            argv += ['--sys-tmp', str(self.fake_sys_tmp)]
            env['STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP'] = '1'
        if env_override:
            env.update(env_override)
        if extra:
            argv += extra
        return subprocess.run(argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60, check=False)

    def test_all_stage_lines_match_grammar(self):
        r = self.run_helper()
        self.assertEqual(r.returncode, 0, r.stderr)
        stage_lines = [ln for ln in r.stdout.splitlines() if ln.startswith('stage=')]
        self.assertEqual(len(stage_lines), len(STAGES))
        for ln in stage_lines:
            self.assertRegex(ln, GRAMMAR)

    def test_stage_filter_runs_only_requested_stage(self):
        r = self.run_helper(stage='journal_vacuum')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('stage=journal_vacuum', r.stdout)
        for s in STAGES:
            if s != 'journal_vacuum':
                self.assertNotIn('stage=' + s, r.stdout)

    def test_journal_stage_rotates_before_vacuum(self):
        r = self.run_helper(stage='journal_vacuum')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('CMD sudo -n journalctl --rotate --vacuum-size=200M', r.stdout)
        text = HELPER.read_text(encoding='utf-8')
        self.assertIn('sudo -n journalctl --rotate --vacuum-size=200M', text)
        self.assertNotIn('sudo -n journalctl --vacuum-size=200M', text)

    def test_snap_cache_age_gate(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old = p / 'old.blob'
        new = p / 'new.blob'
        old.write_text('x')
        new.write_text('x')
        old_mtime = time.time() - 10 * 86400
        os.utime(old, (old_mtime, old_mtime))
        r = self.run_helper(apply=True, stage='snapd_cache', extra=['--snap-cache-root', str(p)], env_override={'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SNAP_CACHE_ROOT': '1'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())


    def test_snap_cache_root_rejected_in_apply_mode(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        (p / 'old.blob').write_text('x')
        r = self.run_helper(apply=True, extra=['--snap-cache-root', str(p)])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('refusing non-default snap cache root', r.stderr)

    def test_gateway_stdin_payload_fits_cap(self):
        preamble = b"APPLY=1\nSTORAGE_RECLAIM_RECORD=1\nSTORAGE_RECLAIM_RUN=99999999999-99\n"
        payload = preamble + HELPER.read_bytes()
        self.assertLessEqual(len(payload), 16384,
                             f"helper + preamble = {len(payload)} bytes")

    def test_gateway_stdin_errexit_keeps_ineligible_candidates_nonfatal(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        recent = p / 'vmops-gw-recent'
        recent.mkdir()
        payload = b'APPLY=0\n' + HELPER.read_bytes()
        r = subprocess.run(
            ['/bin/bash', '--noprofile', '--norc', '-euo', 'pipefail', '-s', '--', '--stage', 'sys_tmp_test_artifacts', '--sys-tmp', str(p)],
            input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, check=False)
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors='replace'))
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=skipped', r.stdout.decode(errors='replace'))

    def test_sys_tmp_test_artifacts_apply_removes_only_idle_fixed_prefixes(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old = p / 'vmops-gw-oldtest'
        recent = p / 'vmops-gw-recenttest'
        yield_old = p / 'broadcast-yield-test-a1B2c3'
        overlay_old = p / 'docich-shared-overlay-Z9y8x7'
        critical_old = p / 'soren91-critical-shots-reset-a1B2c3'
        stage_old = p / 'docich-stage-owner-a1B2c3'
        history_old = p / 'soren91-history-session-evidence-a1B2c3'
        evaluate_old = p / 'evaluate-deadline-ok-a1B2c3'
        lifecycle_old = p / 'game-lifecycle-node-invalid-a1B2c3'
        report_old = p / 's91-report-a1B2c3'
        legacy_old = p / 'legacy-soviet-now-abc123_x'
        shadow_old = p / 'golden-docich-shadow-abc123_x'
        malformed = p / 'broadcast-yield-test-a1B2c3x'
        pytest_parent = p / 'pytest-of-user'
        other = p / 'vmops-other-oldtest'
        for path, age_days in ((old, 3), (recent, 0), (yield_old, 3), (overlay_old, 3),
                               (critical_old, 3), (stage_old, 3),
                               (history_old, 3), (evaluate_old, 3),
                               (lifecycle_old, 3), (report_old, 3),
                               (legacy_old, 3), (shadow_old, 3),
                               (malformed, 3), (pytest_parent, 3), (other, 3)):
            path.mkdir()
            data = path / 'data.bin'
            data.write_text('x')
            stamp = time.time() - age_days * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        dry = self.run_helper(stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(old.exists())
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertFalse(old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(yield_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(overlay_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(critical_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(stage_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(history_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(evaluate_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(lifecycle_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(report_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(legacy_old.exists(), applied.stdout + applied.stderr)
        self.assertFalse(shadow_old.exists(), applied.stdout + applied.stderr)
        self.assertTrue(malformed.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(pytest_parent.exists())
        self.assertTrue((pytest_parent / 'data.bin').exists())
        self.assertTrue(other.exists())
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)

    def test_sys_tmp_test_artifacts_apply_removes_only_exact_idle_runtime_scratch_dirs(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        accepted = (
            p / 'soren-bilingual-tts.a1B2c3',
            p / 'eloop_radio_candidate_a1B2c3D4',
            p / 'docich-radio-abc123_x',
            p / 'soren-repair-model-abc123_x',
            p / 'vm-repair-broker-z9y8x7w6',
            p / 'soren91-launcher-qwe123_x',
            p / 'docich-web-batch-abc123_x',
            p / 'docich-web-direct-z9y8x7w6',
            p / 'docich-research-abc123_x',
            p / 'docich-paper-ai-canary-z9y8x7w6',
            p / 'hanjuku-preview-abc123_x',
            p / 'hanjuku-recipient-z9y8x7w6',
            p / 'n04b-repro-abc123_x',
            p / 'docich-say-text-z9y8x7w6',
        )
        recent = p / 'soren-bilingual-tts.qweRT6'
        smoke_results = p / 'retro-smoke.oldA12'
        malformed = p / 'eloop_radio_parse_a1B2c3D4x'
        uppercase_python_suffix = p / 'docich-chat-ABC123_x'
        malformed_helper = p / 'docich-web-batch-abc123_xextra'
        uppercase_helper_suffix = p / 'vm-repair-broker-ABC123_x'
        aged_paths = [(item, 3) for item in accepted]
        aged_paths.extend(((recent, 0), (smoke_results, 3), (malformed, 3), (uppercase_python_suffix, 3),
                         (malformed_helper, 3), (uppercase_helper_suffix, 3)))
        for path, age_days in aged_paths:
            path.mkdir()
            data = path / 'data.bin'
            data.write_text('x')
            stamp = time.time() - age_days * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        for path in accepted:
            self.assertFalse(path.exists(), applied.stdout + applied.stderr)
        self.assertTrue(recent.exists())
        self.assertTrue(smoke_results.exists())
        self.assertTrue(malformed.exists())
        self.assertTrue(uppercase_python_suffix.exists())
        self.assertTrue(malformed_helper.exists())
        self.assertTrue(uppercase_helper_suffix.exists())
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)

    def test_sys_tmp_test_artifacts_apply_removes_only_seven_day_reproducible_dirs(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old_sudachi = p / 'sudachi-venv'
        old_pytest = p / 'pytest-9-venv-docich6802'
        recent_docich = p / 'docich-pr6268-inspect'
        rescue = p / 'worktree-rescue-20261206'
        for path, age_days in ((old_sudachi, 8), (old_pytest, 8), (recent_docich, 3), (rescue, 10)):
            path.mkdir()
            data = path / 'data.bin'
            data.write_text('x')
            stamp = time.time() - age_days * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertFalse(old_sudachi.exists(), applied.stdout + applied.stderr)
        self.assertFalse(old_pytest.exists(), applied.stdout + applied.stderr)
        self.assertTrue(recent_docich.exists())
        self.assertTrue(rescue.exists())
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)

    def test_sys_tmp_test_artifacts_removes_pytest_venvs_after_one_idle_day_only(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old_pytest = p / 'pytest-9-venv-docich6802'
        recent_pytest = p / 'pytest-10-venv-docich7108'
        sudachi = p / 'sudachi-venv'
        for path, age_days in ((old_pytest, 2), (recent_pytest, 0.5), (sudachi, 3)):
            path.mkdir()
            data = path / 'data.bin'
            data.write_text('x')
            stamp = time.time() - age_days * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertFalse(old_pytest.exists(), applied.stdout + applied.stderr)
        self.assertTrue(recent_pytest.exists())
        self.assertTrue(sudachi.exists())

    def test_sys_tmp_test_artifacts_apply_removes_only_seven_day_cache_files(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old_feat = p / 'feat72_cache.pkl'
        old_bitbank = p / 'bitbank_jpy_5m_3d.json'
        recent = p / 'ohlcv43_cache.pkl'
        other = p / 'strategy_cache.pkl'
        for path, age_days in ((old_feat, 8), (old_bitbank, 8), (recent, 3), (other, 8)):
            path.write_text('x')
            stamp = time.time() - age_days * 86400
            os.utime(path, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        dry = self.run_helper(stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(old_feat.exists())
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertFalse(old_feat.exists(), applied.stdout + applied.stderr)
        self.assertFalse(old_bitbank.exists(), applied.stdout + applied.stderr)
        self.assertTrue(recent.exists())
        self.assertTrue(other.exists())
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)

    def test_sys_tmp_test_artifacts_apply_batches_candidates(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        paths = []
        for index in range(130):
            path = p / f'vmops-gw-batch{index:03d}'
            path.mkdir()
            data = path / 'data.bin'
            data.write_text('x')
            stamp = time.time() - 3 * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
            paths.append(path)
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)
        self.assertTrue(all(not path.exists() for path in paths))

    def test_sys_tmp_test_artifacts_removes_idle_devin_overflow_children_of_any_size(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        root = p / 'devin-overflows-1001'
        old = root / 'shell-old'
        recent = root / 'abcdef12'
        small = root / 'shell-small'
        outside = p / 'shell-outside'
        for path, age_days, size in ((old, 3, 70000), (recent, 0, 70000), (small, 3, 10), (outside, 3, 70000)):
            path.mkdir(parents=True)
            data = path / 'content.txt'
            data.write_text('x' * size)
            stamp = time.time() - age_days * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertFalse(old.exists(), applied.stdout + applied.stderr)
        self.assertTrue(recent.exists())
        self.assertFalse(small.exists())
        self.assertTrue(outside.exists())
        self.assertTrue(root.exists())

    def test_sys_tmp_test_artifacts_never_follows_a_symlinked_overflow_root(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        real_root = p / 'real-overflow'
        victim = real_root / 'shell-old'
        victim.mkdir(parents=True)
        data = victim / 'content.txt'
        data.write_text('x' * 70000)
        stamp = time.time() - 3 * 86400
        os.utime(data, (stamp, stamp))
        os.utime(victim, (stamp, stamp))
        (p / 'devin-overflows-1001').symlink_to(real_root, target_is_directory=True)
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(victim.exists(), applied.stdout + applied.stderr)
        self.assertTrue(data.exists())

    @unittest.skipUnless(os.path.isdir('/proc'), 'cwd reference test requires Linux')
    def test_sys_tmp_test_artifacts_deletes_only_unreferenced_candidates(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old = p / 'vmops-gw-cwdinuse'
        idle = p / 'vmops-config-idle'
        for path in (old, idle):
            path.mkdir()
            data = path / 'data.bin'
            data.write_text('x')
            stamp = time.time() - 3 * 86400
            os.utime(data, (stamp, stamp))
            os.utime(path, (stamp, stamp))
        proc = subprocess.Popen(
            [sys.executable, '-c', 'import time; time.sleep(30)'],
            cwd=str(old), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                cwd = os.readlink(f'/proc/{proc.pid}/cwd')
            except OSError:
                cwd = ''
            expected_cwd = os.path.realpath(str(old))
            if cwd == expected_cwd or cwd.startswith(expected_cwd + '/'):
                break
            time.sleep(0.05)
        else:
            self.fail(f'child process did not expose candidate cwd: poll={proc.poll()} cwd={cwd!r} expected={expected_cwd!r}')
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        r = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(old.exists(), r.stdout + r.stderr)
        self.assertFalse(idle.exists(), r.stdout + r.stderr)
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', r.stdout)

    @unittest.skipUnless(os.path.isdir('/proc'), 'fd reference test requires Linux')
    def test_sys_tmp_test_artifacts_keeps_process_fd_reference(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old = p / 'vmops-gw-fdinuse'
        old.mkdir()
        data = old / 'data.bin'
        data.write_text('x')
        stamp = time.time() - 3 * 86400
        os.utime(data, (stamp, stamp))
        os.utime(old, (stamp, stamp))
        child_env = dict(os.environ)
        child_env['CANDIDATE_DATA'] = str(data)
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
            if os.path.realpath(str(data)) in targets:
                fd_open = True
                break
            time.sleep(0.05)
        self.assertTrue(fd_open, 'child process did not expose candidate fd')
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        r = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(old.exists(), r.stdout + r.stderr)
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=skipped', r.stdout)

    def test_sys_tmp_test_artifacts_rejects_custom_root_in_apply_without_test_gate(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        r = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', tempdir.name])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('refusing non-default sys-tmp root', r.stderr)


    def test_sys_tmp_text_artifacts_are_compressed_losslessly_and_inputs_kept(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        eval_dir = p / 'tsuitate-exp'
        variant_dir = p / 'tsuitate-variant-labs'
        eval_dir.mkdir()
        variant_dir.mkdir()
        payload = (b'{"values":[' + b'1,' * 35000 + b'0]}')
        in_dir = eval_dir / 'result.json'
        in_variant = variant_dir / 'threshold02.pkl'
        loose = p / 'ab-case.json'
        tsuitate_eval = p / 'tsuitate-eval-candidates12-deadbeef.json'
        devin_eval = p / 'devin-eval-sweep1.json'
        dsh_ab = p / 'dsh-ab-v28.json'
        eval_final = p / 'eval-v25-final.json'
        day_old_eval = p / 'eval-v26-final.json'
        devin_export = p / 'devin-export-20261215.json'
        recent = p / 'exp-recent.json'
        evidence = p / 'decisions-6306.jsonl'
        runtime_json = p / 'decisions-6306r-previous.json'
        ops_log = p / 'vmops-49613626485.log'
        recent_evidence = p / 'audit-6307.jsonl'
        tsuitate_records = p / 'tsuitate-records-6306.json'
        generator = eval_dir / 'brain-variant.js'
        png = p / 'pursuit-1.png'
        for path in (in_dir, in_variant, loose, tsuitate_eval, devin_eval, dsh_ab,
                     eval_final, day_old_eval, devin_export, recent, evidence, runtime_json,
                     ops_log, recent_evidence, tsuitate_records, generator, png):
            path.write_bytes(payload)
        for path, age_days in ((in_dir, 4), (in_variant, 4), (loose, 4),
                               (tsuitate_eval, 4), (devin_eval, 4), (dsh_ab, 4),
                               (eval_final, 4), (day_old_eval, 1.5), (devin_export, 10),
                               (recent, 0.5), (evidence, 10),
                               (runtime_json, 10), (ops_log, 4), (recent_evidence, 2),
                               (tsuitate_records, 10), (generator, 4), (png, 10)):
            stamp = time.time() - age_days * 86400
            os.utime(path, (stamp, stamp))
        eval_dir_stamp = int(time.time() - 2 * 86400)
        variant_dir_stamp = int(time.time() - 2.5 * 86400)
        os.utime(eval_dir, (eval_dir_stamp, eval_dir_stamp))
        os.utime(variant_dir, (variant_dir_stamp, variant_dir_stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)
        for deleted in (tsuitate_eval, tsuitate_records):
            self.assertFalse(deleted.exists(), applied.stdout + applied.stderr)
            self.assertFalse(Path(str(deleted) + '.gz').exists(), deleted)
        for original in (in_dir, in_variant, loose, devin_eval, dsh_ab,
                         eval_final, day_old_eval, evidence, runtime_json, ops_log):
            self.assertFalse(original.exists(), applied.stdout + applied.stderr)
            compressed = Path(str(original) + '.gz')
            self.assertTrue(compressed.exists())
            self.assertEqual(gzip.decompress(compressed.read_bytes()), payload)
        for kept in (devin_export, recent, recent_evidence, generator, png):
            self.assertTrue(kept.exists(), kept)
            self.assertFalse(Path(str(kept) + '.gz').exists(), kept)
        self.assertTrue(eval_dir.exists())
        self.assertTrue(variant_dir.exists())
        self.assertLessEqual(abs(eval_dir.stat().st_mtime - eval_dir_stamp), 1)
        self.assertLessEqual(abs(variant_dir.stat().st_mtime - variant_dir_stamp), 1)

    def test_sys_tmp_eval_output_compresses_when_started_outside_checkout(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        original = p / 'eval-v25-final.json'
        payload = b'x' * 70000
        original.write_bytes(payload)
        stamp = time.time() - 4 * 86400
        os.utime(original, (stamp, stamp))
        env = {
            'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1',
            'STORAGE_RECLAIM_SCANNER': str(ROOT / 'ops' / 'vm_actions' / 'scan_sys_tmp_test_artifacts.py'),
        }
        applied = self.run_helper(
            apply=True,
            stage='sys_tmp_test_artifacts',
            extra=['--sys-tmp', str(p)],
            env_override=env,
            cwd=tempdir.name,
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        compressed = Path(str(original) + '.gz')
        self.assertTrue(compressed.exists(), applied.stdout + applied.stderr)
        self.assertEqual(gzip.decompress(compressed.read_bytes()), payload)

    def test_sys_tmp_eval_output_never_overwrites_existing_gzip(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        original = p / 'ab-case.json'
        compressed = p / 'ab-case.json.gz'
        original.write_bytes(b'x' * 70000)
        compressed.write_bytes(b'existing')
        stamp = time.time() - 4 * 86400
        os.utime(original, (stamp, stamp))
        env = {'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP': '1'}
        applied = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', str(p)], env_override=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(original.exists())
        self.assertEqual(compressed.read_bytes(), b'existing')

    def test_record_writes_bounded_evidence(self):
        state = Path(self.tempdir.name) / 'stage-evidence.json'
        writer = ROOT / 'ops' / 'vm_actions' / 'record_storage_stage_evidence.py'
        env = {
            'STORAGE_RECLAIM_RECORD': '1',
            'STORAGE_RECLAIM_STAGE_STATE': str(state),
            'STORAGE_RECLAIM_EVIDENCE_WRITER': str(writer),
            'STORAGE_RECLAIM_RUN': '123456789-1',
        }
        r = self.run_helper(stage='journal_vacuum', env_override=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(state.read_text(encoding='utf-8'))
        self.assertEqual(data['schema'], 1)
        self.assertEqual(data['operation'], 'storage_reclaim_staged')
        self.assertFalse(data['apply'])
        self.assertEqual(data['run'], '123456789-1')
        self.assertEqual(set(data['stages']), {'journal_vacuum'})
        self.assertIn(data['stages']['journal_vacuum']['result'], {'ok', 'failed'})
        self.assertIn(data['stages']['journal_vacuum']['reason'], {'none', 'sudo_denied', 'command_failed', 'not_present', 'skipped'})
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)

    def test_logrotate_is_found_and_allowed_under_gateway_path(self):
        # The gateway runs helpers with PATH=/usr/local/bin:/usr/bin:/bin.
        text = HELPER.read_text(encoding='utf-8')
        path_line = text.index('PATH="$PATH:/usr/sbin:/sbin"')
        self.assertLess(path_line, text.index('command -v logrotate'))
        stanza = text.split('/opencode.log {', 1)[1].split('}', 1)[0]
        self.assertIn('su ubuntu ubuntu', stanza)

    def test_payload_size(self):
        preamble = b"APPLY=0\nSTORAGE_RECLAIM_RECORD=1\nSTORAGE_RECLAIM_RUN=12345678901234567890-12\n"
        payload = preamble + HELPER.read_bytes()
        self.assertLessEqual(len(payload), 16384)
        self.assertLessEqual(len(payload), 16000)


if __name__ == '__main__':
    unittest.main()
