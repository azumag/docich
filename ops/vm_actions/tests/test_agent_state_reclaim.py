import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / 'ops' / 'vm_actions' / 'agent_state_reclaim.py'

spec = importlib.util.spec_from_file_location('agent_state_reclaim', HELPER)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class AgentStateReclaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        self.root_debug = Path(self.tmp.name) / 'root-debug'
        self.root_debug.mkdir()
        self.now = time.time()

    def write_old(self, rel, size=10, age_days=3):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        stamp = self.now - age_days * 86400
        os.utime(path, (stamp, stamp))
        return path

    def test_apply_deletes_only_old_regular_log_files(self):
        old_t3 = self.write_old('.t3/userdata/logs/server.trace.ndjson.1')
        old_provider = self.write_old('.t3/userdata/logs/provider/events.old.jsonl')
        old_devin = self.write_old('.local/share/devin/cli/logs/devin_old.log.gz')
        recent = self.write_old('.local/share/devin/cli/logs/devin_new.log', age_days=0)
        hidden = self.write_old('.t3/userdata/logs/.lock', age_days=5)
        db = self.write_old('.t3/userdata/statev2.sqlite', age_days=30)
        db2 = self.write_old('.local/share/devin/cli/sessions.db', age_days=30)
        with mock.patch.object(helper, '_process_references', return_value=set()), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            summary = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=True, cutoff_hours=48, now=self.now)
        for removed in (old_t3, old_provider, old_devin):
            self.assertFalse(removed.exists())
        for kept in (recent, hidden, db, db2):
            self.assertTrue(kept.exists())
        self.assertEqual(summary['logs']['files'], 3)
        self.assertGreaterEqual(summary['logs']['bytes'], 30)

    def test_referenced_log_and_symlink_roots_are_kept(self):
        old = self.write_old('.t3/userdata/logs/active.log')
        victim = Path(self.tmp.name) / 'victim'
        victim.mkdir()
        target = victim / 'keep.log'
        target.write_text('x')
        old_stamp = self.now - 5 * 86400
        os.utime(target, (old_stamp, old_stamp))
        link = self.home / '.t3/userdata/logs/link.log'
        link.symlink_to(target)
        other_home = Path(self.tmp.name) / 'home2'
        other_home.mkdir()
        linked_logs = other_home / '.t3/userdata/logs'
        linked_logs.parent.mkdir(parents=True)
        linked_logs.symlink_to(victim)
        with mock.patch.object(helper, '_process_references', return_value={str(old.resolve())}), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            summary = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=True, cutoff_hours=48, now=self.now)
            rejected = helper.run(
                home_root=str(other_home), root_debug=str(self.root_debug),
                apply=True, cutoff_hours=48, now=self.now)
        self.assertTrue(old.exists())
        self.assertTrue(target.exists())
        self.assertTrue(link.is_symlink())
        self.assertEqual(summary['logs']['files'], 0)  # referenced log and symlink target kept
        self.assertEqual(rejected['logs']['errors'], 1)
        self.assertTrue(target.exists())

    def test_scratch_uses_newest_entry_cutoff_and_reference_guard(self):
        old = self.home / '.t3/scratch/old'
        old.mkdir(parents=True)
        old_file = old / 'a.bin'
        old_file.write_bytes(b'x' * 100)
        stamp = self.now - 3 * 86400
        os.utime(old_file, (stamp, stamp))
        os.utime(old, (stamp, stamp))
        recent = self.home / '.t3/scratch/recent'
        recent.mkdir(parents=True)
        (recent / 'a.bin').write_text('x')
        mixed = self.home / '.t3/scratch/mixed'
        mixed.mkdir(parents=True)
        (mixed / 'old.bin').write_text('x')
        (mixed / 'new.bin').write_text('x')
        os.utime(mixed / 'old.bin', (stamp, stamp))
        os.utime(mixed / 'new.bin', (self.now, self.now))
        os.utime(mixed, (self.now, self.now))
        referenced = self.home / '.t3/scratch/referenced'
        referenced.mkdir(parents=True)
        (referenced / 'a.bin').write_text('x')
        os.utime(referenced / 'a.bin', (stamp, stamp))
        os.utime(referenced, (stamp, stamp))
        with mock.patch.object(helper, '_process_references',
                               return_value={str(referenced / 'a.bin')}), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            summary = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=True, cutoff_hours=48, now=self.now)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(mixed.exists())
        self.assertTrue(referenced.exists())
        self.assertEqual(summary['scratch']['dirs'], 1)
        self.assertEqual(summary['scratch']['bytes'], 100)

    def test_versions_keep_current_newest_and_referenced(self):
        old_versions = [
            ('.t3/runtime/versions/0.1.15/t3', '0.1.15'),
            ('.t3/runtime/versions/0.1.16/t3', '0.1.16'),
            ('.t3/runtime/versions/0.1.13/t3', '0.1.13'),
        ]
        created = {}
        for rel, version in old_versions:
            created[version] = self.write_old(rel)
        unit = self.home / '.config/systemd/user/t3code.service'
        unit.parent.mkdir(parents=True)
        unit.write_text(
            f'ExecStart={self.home}/.t3/runtime/versions/0.1.16/t3 launcher\n')
        for version in ('3000.15.14', '3000.16.16', '3000.17.16', '3000.17.20'):
            created[version] = self.write_old(
                f'.local/share/devin/cli/_versions/{version}/bin/devin')
        devin_root = self.home / '.local/share/devin/cli/_versions'
        (devin_root / 'current').symlink_to('3000.17.20')
        for version in ('3000.16.16', '3000.17.16', '3000.17.20'):
            created['tools-' + version] = self.write_old(
                f'.t3/tools/devin/{version}/bin/devin')
        old_stamp = self.now - 3 * 86400
        for rel in helper.VERSION_ROOTS:
            root = self.home / rel
            if not root.exists():
                continue
            for cur, dirs, _files in os.walk(root):
                for name in dirs:
                    os.utime(Path(cur) / name, (old_stamp, old_stamp))
                os.utime(cur, (old_stamp, old_stamp))
        refs = {
            str(self.home / '.t3/runtime/versions/0.1.13/t3'),
            str(self.home / '.local/share/devin/cli/_versions/3000.15.14/bin/devin'),
        }
        with mock.patch.object(helper, '_process_references', return_value=refs):
            summary = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=True, cutoff_hours=48, now=self.now)
        self.assertTrue(created['0.1.16'].exists())
        self.assertTrue(created['0.1.13'].exists())
        self.assertFalse(created['0.1.15'].exists())
        self.assertTrue(created['3000.17.20'].exists())
        self.assertTrue(created['3000.15.14'].exists())
        self.assertFalse(created['3000.16.16'].exists())
        self.assertFalse(created['3000.17.16'].exists())
        self.assertTrue(created['tools-3000.17.20'].exists())
        self.assertFalse(created['tools-3000.16.16'].exists())
        self.assertFalse(created['tools-3000.17.16'].exists())
        self.assertEqual(summary['versions']['dirs'], 5)

    def test_root_debug_dry_run_then_apply_and_symlink_refusal(self):
        (self.root_debug / 'nested').mkdir()
        (self.root_debug / 'nested' / 'debug').write_bytes(b'x' * 11)
        with mock.patch.object(helper, '_process_references', return_value=set()), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            dry = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=False, cutoff_hours=48, now=self.now)
        self.assertEqual(dry['root_debug']['found'], 1)
        self.assertEqual(dry['root_debug']['bytes'], 11)
        self.assertTrue(self.root_debug.exists())
        with mock.patch.object(helper, '_process_references', return_value=set()), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            applied = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=True, cutoff_hours=48, now=self.now)
        self.assertFalse(self.root_debug.exists())
        self.assertEqual(applied['root_debug']['found'], 1)

    def test_cli_dry_run_is_json_and_does_not_delete(self):
        old = self.write_old('.t3/userdata/logs/server.log')
        with mock.patch.object(helper, '_process_references', return_value=set()), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            summary = helper.run(
                home_root=str(self.home), root_debug=str(self.root_debug),
                apply=False, cutoff_hours=48, now=self.now)
        self.assertTrue(old.exists())
        self.assertEqual(summary['schema'], helper.SCHEMA)
        self.assertEqual(summary['logs']['files'], 1)
        payload = json.dumps(summary, sort_keys=True)
        self.assertNotIn(str(self.home), payload)
        self.assertNotIn('server.log', payload)

    def test_maps_line_target_handles_plain_rows(self):
        row = ('00400000-00452000 r-xp 00000000 08:01 1234'
               '                          /usr/bin/python3.10\n')
        self.assertEqual(helper._maps_line_target(row), '/usr/bin/python3.10')
        # Rows without a pathname (anonymous mappings) protect nothing.
        anon = '00452000-00453000 rw-p 00000000 00:00 0\n'
        self.assertIsNone(helper._maps_line_target(anon))
        # Non-absolute special files such as [heap]/[stack] protect nothing.
        heap = '00e0c000-00e2d000 rw-p 00000000 00:00 0               [heap]\n'
        self.assertIsNone(helper._maps_line_target(heap))

    def test_maps_line_target_handles_deleted_and_whitespace_paths(self):
        # #7198: the previous rsplit(None, 1) parsing read only the final
        # token, so both of these rows dropped out of the protected refs.
        deleted = ('7f1a2b000000-7f1a2b100000 r-xp 00000000 08:01 55'
                   '                  /home/u/bin/agent worker (deleted)\n')
        self.assertEqual(
            helper._maps_line_target(deleted), '/home/u/bin/agent worker')
        plain_deleted = ('7f1a2b000000-7f1a2b100000 r-xp 00000000 08:01 55'
                         '            /home/u/bin/agent (deleted)\n')
        self.assertEqual(helper._maps_line_target(plain_deleted), '/home/u/bin/agent')
        spaced = ('7f1a2b000000-7f1a2b100000 r-xp 00000000 08:01 55'
                  '                    /home/u/my logs/active log.so\n')
        self.assertEqual(
            helper._maps_line_target(spaced), '/home/u/my logs/active log.so')

    def test_root_debug_sudo_denial_is_distinguished(self):
        # #7198: a missing sudoers entry must not look identical to a clean
        # VM. `test -d` fails silently for an absent directory, while sudo
        # itself writes a diagnostic when it refuses the command.
        def fake_run(cmd, **kwargs):
            completed = mock.Mock()
            completed.stdout = ''
            if cmd[:2] == ['sudo', '-n'] and 'test' in cmd:
                completed.returncode = 1
                completed.stderr = 'sudo: a password is required\n'
            else:
                completed.returncode = 0
                completed.stderr = ''
            return completed
        with mock.patch.object(helper.subprocess, 'run', side_effect=fake_run), \
                mock.patch.object(helper, '_process_references', return_value=set()), \
                mock.patch.object(helper, '_systemd_unit_text', return_value=''):
            result = helper._reclaim_root_debug(helper.DEFAULT_ROOT_DEBUG, apply=False)
        self.assertTrue(result.get('sudo_denied'))
        self.assertEqual(result['errors'], 0)
        # A silent exit-1 (directory genuinely absent) reports no sudo flag.
        def absent_run(cmd, **kwargs):
            completed = mock.Mock()
            completed.stdout = ''
            completed.stderr = ''
            completed.returncode = 1 if cmd[:2] == ['sudo', '-n'] else 0
            return completed
        with mock.patch.object(helper.subprocess, 'run', side_effect=absent_run):
            result = helper._reclaim_root_debug(helper.DEFAULT_ROOT_DEBUG, apply=False)
        self.assertNotIn('sudo_denied', result)


if __name__ == '__main__':
    unittest.main()
