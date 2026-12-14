import os, re, subprocess, tempfile, time, unittest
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

    def run_helper(self, apply=False, stage=None, extra=None, env_override=None):
        env = dict(os.environ)
        env['APPLY'] = '1' if apply else '0'
        argv = ['bash', str(HELPER)]
        if stage:
            argv += ['--stage', stage]
        if not (extra and '--sys-tmp' in extra):
            argv += ['--sys-tmp', str(self.fake_sys_tmp)]
            env['STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP'] = '1'
        if env_override:
            env.update(env_override)
        if extra:
            argv += extra
        return subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60, check=False)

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
        r = self.run_helper(apply=True, extra=['--snap-cache-root', str(p)], env_override={'STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SNAP_CACHE_ROOT': '1'})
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


    def test_sys_tmp_test_artifacts_apply_removes_only_idle_fixed_prefixes(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        p = Path(tempdir.name)
        old = p / 'vmops-gw-oldtest'
        recent = p / 'pytest-of-user'
        other = p / 'vmops-other-oldtest'
        for path, age_days in ((old, 3), (recent, 0), (other, 3)):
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
        self.assertTrue(recent.exists())
        self.assertTrue(other.exists())
        self.assertIn('stage=sys_tmp_test_artifacts result=ok reason=none', applied.stdout)

    def test_sys_tmp_test_artifacts_rejects_custom_root_in_apply_without_test_gate(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        r = self.run_helper(apply=True, stage='sys_tmp_test_artifacts', extra=['--sys-tmp', tempdir.name])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('refusing non-default sys-tmp root', r.stderr)

    def test_payload_size(self):
        preamble = b"APPLY=0\n"
        payload = preamble + HELPER.read_bytes()
        self.assertLessEqual(len(payload), 16384)
        self.assertLessEqual(len(payload), 16000)


if __name__ == '__main__':
    unittest.main()
