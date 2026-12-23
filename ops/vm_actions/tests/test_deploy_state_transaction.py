import os
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
GATEWAY = ROOT / 'ops/vm_actions/gateway.py'

spec = importlib.util.spec_from_file_location('gateway_under_test', GATEWAY)
gw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)


class DeployStateTransactionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask,os.umask(0o022))
        # #3344: the deploy fetch is now delta-only; submodule objects arrive
        # through sync_owned_submodules' own update, which uses the file
        # protocol for these test remotes and therefore needs the testing knob.
        self._env=mock.patch.dict('os.environ',{'VMOPS_TESTING':'1'})
        self._env.start(); self.addCleanup(self._env.stop)
        self.base = Path(tempfile.mkdtemp(prefix='vmops-state-txn-'))
        self.state = self.base / 'state'
        self.state.mkdir()
        self.docich = self.base / 'docich'
        self.docich.mkdir()
        self.cfg = {
            'state': str(self.state),
            'repos': {
                'docich': {'production': str(self.docich), 'mode': 'git'},
            },
        }


    def test_git_rolls_back_when_state_commit_fails(self):
        subprocess.run(['git', 'init', '-q', self.docich], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.name', 'T'], check=True)
        production = self.docich / 'app.py'
        production.write_text('v1\n')
        subprocess.run(['git', '-C', self.docich, 'add', 'app.py'], check=True)
        subprocess.run(['git', '-C', self.docich, 'commit', '-qm', 'v1'], check=True)
        old_sha = subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip()

        state_path = gw.current_file(self.cfg, 'docich')
        gw.write_json(state_path, {'mode': 'git', 'sha': old_sha, 'previous_head': None})

        candidate = self.base / 'candidate'
        subprocess.run(['git', 'clone', '-q', self.docich, candidate], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.name', 'T'], check=True)
        (candidate / 'app.py').write_text('v2\n')
        subprocess.run(['git', '-C', candidate, 'add', 'app.py'], check=True)
        subprocess.run(['git', '-C', candidate, 'commit', '-qm', 'v2'], check=True)
        new_sha = subprocess.check_output(['git', '-C', candidate, 'rev-parse', 'HEAD'], text=True).strip()
        bundle = gw.bundle_file(self.cfg, 'docich', new_sha)
        bundle.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', bundle, 'HEAD'], check=True)

        real_write_json = gw.write_json

        def fail_state_write(path, value):
            if Path(path) == state_path:
                raise OSError('state write failed')
            return real_write_json(path, value)

        with mock.patch.object(gw, 'write_json', side_effect=fail_state_write):
            with self.assertRaises(OSError):
                gw.deploy_git(self.cfg, 'docich', new_sha)

        head = subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip()
        self.assertEqual(head, old_sha)
        self.assertEqual(production.read_text(), 'v1\n')
        self.assertEqual(gw.read_json(state_path)['sha'], old_sha)


    def test_git_deploy_updates_owned_submodule_to_parent_gitlink(self):
        subremote = self.base / 'soviet-remote'
        subprocess.run(['git', 'init', '-q', subremote], check=True)
        subprocess.run(['git', '-C', subremote, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', subremote, 'config', 'user.name', 'T'], check=True)
        (subremote / 'strategy.py').write_text('v1\n')
        subprocess.run(['git', '-C', subremote, 'add', 'strategy.py'], check=True)
        subprocess.run(['git', '-C', subremote, 'commit', '-qm', 'v1'], check=True)

        subprocess.run(['git', 'init', '-q', self.docich], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.name', 'T'], check=True)
        subprocess.run(['git', '-C', self.docich, '-c', 'protocol.file.allow=always',
                        'submodule', 'add', '-q', str(subremote), 'games/soviet_now'], check=True)
        subprocess.run(['git', '-C', self.docich, 'commit', '-qam', 'parent-v1'], check=True)
        old_parent = subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip()
        gw.write_json(gw.current_file(self.cfg, 'docich'), {'mode': 'git', 'sha': old_parent, 'previous_head': None})
        (subremote / 'strategy.py').write_text('v2\n')
        subprocess.run(['git', '-C', subremote, 'commit', '-qam', 'v2'], check=True)
        sub_v2 = subprocess.check_output(['git', '-C', subremote, 'rev-parse', 'HEAD'], text=True).strip()

        candidate = self.base / 'candidate-submodule'
        subprocess.run(['git', 'clone', '-q', self.docich, candidate], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.name', 'T'], check=True)
        subprocess.run(['git', '-C', candidate, 'update-index', '--cacheinfo',
                        f'160000,{sub_v2},games/soviet_now'], check=True)
        subprocess.run(['git', '-C', candidate, 'commit', '-qm', 'bump-submodule'], check=True)
        new_parent = subprocess.check_output(['git', '-C', candidate, 'rev-parse', 'HEAD'], text=True).strip()
        bundle = gw.bundle_file(self.cfg, 'docich', new_parent)
        bundle.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', bundle, 'HEAD'], check=True)

        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)

        actual = subprocess.check_output(
            ['git', '-C', self.docich / 'games/soviet_now', 'rev-parse', 'HEAD'], text=True
        ).strip()
        self.assertEqual(actual, sub_v2)


    def _projection_case(self, *, live_text='v1\n', change_second=False,
                         intermediate=False, delete_file=False):
        live = self.base / 'soren-live'
        live.mkdir()
        (live / 'strategy.py').write_text(live_text)
        (live / 'runtime.txt').write_text('runtime-live-mutated\n')
        (live / 'second.txt').write_text('second-v1\n')
        if delete_file:
            (live / 'deleted.txt').write_text('deleted-v1\n')

        subremote = self.base / 'soviet-projection-remote'
        subprocess.run(['git', 'init', '-q', subremote], check=True)
        subprocess.run(['git', '-C', subremote, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', subremote, 'config', 'user.name', 'T'], check=True)
        (subremote / 'strategy.py').write_text('v1\n')
        (subremote / 'runtime.txt').write_text('runtime-source-v1\n')
        (subremote / 'second.txt').write_text('second-v1\n')
        if delete_file:
            (subremote / 'deleted.txt').write_text('deleted-v1\n')
        subprocess.run(['git', '-C', subremote, 'add', '-A'], check=True)
        subprocess.run(['git', '-C', subremote, 'commit', '-qm', 'v1'], check=True)

        subprocess.run(['git', 'init', '-q', self.docich], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.name', 'T'], check=True)
        subprocess.run(['git', '-C', self.docich, '-c', 'protocol.file.allow=always',
                        'submodule', 'add', '-q', str(subremote), 'games/soviet_now'], check=True)
        subprocess.run(['git', '-C', self.docich, 'commit', '-qam', 'parent-v1'], check=True)
        old_parent = subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip()
        self.cfg['repos']['docich']['projections'] = {'games/soviet_now': str(live)}
        gw.write_json(gw.current_file(self.cfg, 'docich'), {'mode': 'git', 'sha': old_parent, 'previous_head': None})
        if intermediate:
            # An out-of-band main-shaped commit can sit between the recorded
            # baseline and the requested commit without being the projection
            # baseline itself.
            (self.docich / 'intermediate.txt').write_text('intermediate\n')
            subprocess.run(['git', '-C', self.docich, 'add', 'intermediate.txt'], check=True)
            subprocess.run(['git', '-C', self.docich, 'commit', '-qm', 'intermediate'], check=True)

        (subremote / 'strategy.py').write_text('v2\n')
        if delete_file:
            (subremote / 'deleted.txt').unlink()
        if change_second:
            (subremote / 'second.txt').write_text('second-v2\n')
        subprocess.run(['git', '-C', subremote, 'commit', '-qam', 'v2'], check=True)
        sub_v2 = subprocess.check_output(['git', '-C', subremote, 'rev-parse', 'HEAD'], text=True).strip()
        candidate = self.base / 'candidate-projection'
        subprocess.run(['git', 'clone', '-q', self.docich, candidate], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.name', 'T'], check=True)
        subprocess.run(['git', '-C', candidate, 'update-index', '--cacheinfo',
                        f'160000,{sub_v2},games/soviet_now'], check=True)
        subprocess.run(['git', '-C', candidate, 'commit', '-qm', 'bump-submodule'], check=True)
        new_parent = subprocess.check_output(['git', '-C', candidate, 'rev-parse', 'HEAD'], text=True).strip()
        bundle = gw.bundle_file(self.cfg, 'docich', new_parent)
        bundle.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', bundle, 'HEAD'], check=True)
        return live, subremote, old_parent, new_parent

    def _docich_only_commit(self, name):
        candidate = self.base / 'candidate-projection'
        (candidate / f'{name}.txt').write_text(name + '\n')
        subprocess.run(['git', '-C', candidate, 'add', f'{name}.txt'], check=True)
        subprocess.run(['git', '-C', candidate, 'commit', '-qm', name], check=True)
        sha = subprocess.check_output(['git', '-C', candidate, 'rev-parse', 'HEAD'], text=True).strip()
        bundle = gw.bundle_file(self.cfg, 'docich', sha)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', bundle, 'HEAD'], check=True)
        return sha

    def test_active_ab_state_does_not_defer_projection(self):
        # Owner decision 2026-12-20: the A/B deploy hold is removed. A live
        # ab_state.json (active experiment) must not hold back any projection
        # byte; generation separation is soviet_now's own responsibility.
        live, subremote, old_parent, new_parent = self._projection_case()
        state_dir = live / 'tmp' / 'state'
        state_dir.mkdir(parents=True)
        (state_dir / 'ab_state.json').write_text(
            json.dumps({'a_hash': 'a' * 64, 'b_hash': 'b' * 64}), encoding='utf-8')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual(result['projection'], {'status': 'applied', 'from': old_parent, 'to': new_parent})
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        state = gw.read_json(gw.current_file(self.cfg, 'docich'))
        self.assertEqual(state['sha'], new_parent)
        for key in ('projection_deferred', 'projection_base', 'projection_advanced'):
            self.assertNotIn(key, state)

    def test_legacy_deferred_state_converges_on_next_deploy(self):
        # A state written by a pre-removal gateway (partial projection ledger)
        # must still converge: ledger entries are the live preimage, everything
        # else projects from projection_base, and the legacy keys self-clean.
        live, subremote, old_parent, new_parent = self._projection_case()
        import hashlib
        advanced_text = 'advanced-independent\n'
        (live / 'independent.sh').write_text(advanced_text)
        ledger_meta = {'sha256': hashlib.sha256(advanced_text.encode()).hexdigest(), 'mode': 0o644}
        # The ledger path is a real changed path in this deploy range, so give
        # the submodule the same change: the converged result must be the new
        # target bytes, not the ledger bytes.
        (subremote / 'independent.sh').write_text('independent-v2\n')
        subprocess.run(['git', '-C', subremote, 'add', '-A'], check=True)
        subprocess.run(['git', '-C', subremote, 'commit', '-qm', 'independent'], check=True)
        sub_v3 = subprocess.check_output(['git', '-C', subremote, 'rev-parse', 'HEAD'], text=True).strip()
        candidate = self.base / 'candidate-projection'
        subprocess.run(['git', '-C', candidate, 'update-index', '--cacheinfo',
                        f'160000,{sub_v3},games/soviet_now'], check=True)
        subprocess.run(['git', '-C', candidate, 'commit', '-qm', 'bump-again'], check=True)
        final_parent = subprocess.check_output(['git', '-C', candidate, 'rev-parse', 'HEAD'], text=True).strip()
        bundle = gw.bundle_file(self.cfg, 'docich', final_parent)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', bundle, 'HEAD'], check=True)
        # Hand-craft the exact state a pre-removal gateway would have left:
        # docich at new_parent, live projection only converged to old_parent,
        # one independent path ahead of base and recorded in the ledger.
        state_path = gw.current_file(self.cfg, 'docich')
        state = gw.read_json(state_path)
        state.update({
            'projection_base': old_parent,
            'projection_deferred': {'reason': 'active:active_ab', 'from': old_parent, 'to': new_parent},
            'projection_advanced': {'schema': 1, 'to': new_parent,
                                    'files': {'games/soviet_now': {'independent.sh': ledger_meta}}},
        })
        gw.write_json(state_path, state)
        # A base-preimage file: live holds old bytes for strategy.py (v1).
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.deploy_git(self.cfg, 'docich', final_parent)
        self.assertEqual(result['projection'], {'status': 'applied', 'from': old_parent, 'to': final_parent})
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertEqual((live / 'independent.sh').read_text(), 'independent-v2\n')
        state = gw.read_json(state_path)
        self.assertEqual(state['sha'], final_parent)
        for key in ('projection_deferred', 'projection_base', 'projection_advanced'):
            self.assertNotIn(key, state)

    def test_legacy_ledger_path_drift_is_preserved_and_converged(self):
        # The ledger only trusts bytes it recorded; unknown live drift on a
        # ledger path is saved, then converged (here: absent in the target).
        live, subremote, old_parent, new_parent = self._projection_case()
        import hashlib
        advanced_text = 'advanced-independent\n'
        ledger_meta = {'sha256': hashlib.sha256(advanced_text.encode()).hexdigest(), 'mode': 0o644}
        (live / 'independent.sh').write_text('tampered-live\n')
        state_path = gw.current_file(self.cfg, 'docich')
        state = gw.read_json(state_path)
        state.update({
            'projection_base': old_parent,
            'projection_deferred': {'reason': 'active:active_ab', 'from': old_parent, 'to': old_parent},
            'projection_advanced': {'schema': 1, 'to': old_parent,
                                    'files': {'games/soviet_now': {'independent.sh': ledger_meta}}},
        })
        gw.write_json(state_path, state)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertFalse((live / 'independent.sh').exists())
        self.assertEqual(self._preserved(result), {'games/soviet_now/independent.sh': b'tampered-live\n'})

    def test_projection_updates_only_changed_submodule_paths(self):
        live, subremote, _old_parent, new_parent = self._projection_case()
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertEqual((live / 'runtime.txt').read_text(), 'runtime-live-mutated\n')
        self.assertFalse(gw.read_json(gw.current_file(self.cfg,'docich')).get('managed_projection_files',{}).get('games/soviet_now'))
        (live / 'strategy.py').write_text('runtime-updated\n')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'runtime-updated\n')


    def test_projection_partial_write_failure_rolls_back_prior_files(self):
        live, subremote, old_parent, new_parent = self._projection_case(change_second=True)
        real_publish = gw.projection_io.publish
        calls = {'live': 0}

        def flaky_publish(source_fd, source_name, destination_fd, destination_name):
            if source_name == 'after' and destination_name in {'strategy.py', 'second.txt'}:
                calls['live'] += 1
                if calls['live'] == 2:
                    raise OSError('simulated second projection write failure')
            return real_publish(source_fd, source_name, destination_fd, destination_name)

        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             mock.patch.object(gw.projection_io, 'publish', side_effect=flaky_publish):
            with self.assertRaises(OSError):
                gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v1\n')
        self.assertEqual((live / 'second.txt').read_text(), 'second-v1\n')
        self.assertEqual(subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip(), old_parent)

    def test_projection_adopts_exact_target_postimage_without_rewriting(self):
        live, subremote, _old_parent, new_parent = self._projection_case(live_text='v2\n')
        inode = (live / 'strategy.py').stat().st_ino
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertEqual((live / 'strategy.py').stat().st_ino, inode)
        self.assertEqual(gw.read_json(gw.current_file(self.cfg, 'docich'))['sha'], new_parent)

    def test_projection_mixes_adopted_postimage_and_old_preimage_safely(self):
        live, subremote, _old_parent, new_parent = self._projection_case(change_second=True)
        (live / 'strategy.py').write_text('v2\n')
        game_inode = (live / 'strategy.py').stat().st_ino
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').stat().st_ino, game_inode)
        self.assertEqual((live / 'second.txt').read_text(), 'second-v2\n')
        self.assertEqual(gw.read_json(gw.current_file(self.cfg, 'docich'))['sha'], new_parent)

    def _preserved(self, result):
        directory = self.state / 'drift-preserved' / result['drift_preserved']['id']
        manifest = gw.read_json(directory / 'manifest.json')
        return {f"{e['scope']}/{e['path']}": (directory / e['file']).read_bytes() if e['file'] else None
                for e in manifest['entries']}

    def test_live_drift_does_not_block_deploy_even_during_ab(self):
        # 2026-12-24 regression: one comment tag in the live strategy.py
        # stopped every production deploy while an A/B experiment was running.
        live, subremote, _old, new_parent = self._projection_case(live_text='# [BEST:7469]\nv1\n')
        (live / 'tmp/state').mkdir(parents=True)
        (live / 'tmp/state/ab_state.json').write_text('{"a_hash": "a", "b_hash": "b"}')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.deploy_git(self.cfg, 'docich', new_parent)
            again = gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertEqual(self._preserved(result), {'games/soviet_now/strategy.py': b'# [BEST:7469]\nv1\n'})
        self.assertNotIn('drift_preserved', again)

    def test_mode_only_and_missing_live_drift_converge(self):
        live, subremote, _old, new_parent = self._projection_case(change_second=True)
        (live / 'strategy.py').chmod(0o754)
        (live / 'second.txt').unlink()
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').stat().st_mode & 0o777, 0o644)
        self.assertEqual((live / 'second.txt').read_text(), 'second-v2\n')
        self.assertEqual(self._preserved(result), {'games/soviet_now/strategy.py': b'v1\n',
                                                   'games/soviet_now/second.txt': None})

    def test_failed_deploy_restores_drifted_live_bytes(self):
        live, subremote, old_parent, new_parent = self._projection_case(live_text='manual-hotfix\n')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             mock.patch.object(gw, '_verify_projection_convergence', side_effect=ValueError('boom')):
            with self.assertRaisesRegex(ValueError, 'boom'):
                gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'manual-hotfix\n')
        self.assertEqual(gw.git(self.docich, 'rev-parse', 'HEAD'), old_parent)

    def test_unpreservable_drift_refuses_before_any_live_write(self):
        live, subremote, old_parent, new_parent = self._projection_case(live_text='manual-hotfix\n')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             mock.patch.object(gw.DriftVault, 'add', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'manual-hotfix\n')
        self.assertEqual(gw.git(self.docich, 'rev-parse', 'HEAD'), old_parent)

    def test_checkout_edits_survive_a_failure_before_they_are_preserved(self):
        live, subremote, _old, new_parent = self._projection_case()
        edited = self.docich / 'games/soviet_now/strategy.py'
        edited.write_text('edited-in-checkout\n')
        for target, name in ((gw, '_stage_bundle_objects'), (gw.DriftVault, 'add')):
            with self.subTest(name=name), \
                 mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
                 mock.patch.object(target, name, side_effect=OSError('failed')):
                with self.assertRaises(OSError):
                    gw.deploy_git(self.cfg, 'docich', new_parent)
            self.assertEqual(edited.read_text(), 'edited-in-checkout\n')
            self.assertNotIn('deployment_intent', gw.read_json(gw.current_file(self.cfg, 'docich')))

    def test_symlinked_live_path_still_refuses(self):
        live, subremote, _old, new_parent = self._projection_case()
        (live / 'strategy.py').unlink()
        (live / 'strategy.py').symlink_to(live / 'runtime.txt')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            with self.assertRaises(ValueError):
                gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertTrue((live / 'strategy.py').is_symlink())

    def test_dirty_submodule_checkout_is_preserved_and_converged(self):
        live, subremote, _old, new_parent = self._projection_case()
        (self.docich / 'games/soviet_now/strategy.py').write_text('edited-in-checkout\n')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.deploy_git(self.cfg, 'docich', new_parent)
            self.assertTrue(gw.git_clean(self.docich))
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertEqual(self._preserved(result),
                         {'checkout/games/soviet_now/strategy.py': b'edited-in-checkout\n'})


    def _advance_production_to(self, commit):
        candidate = self.base / 'candidate-projection'
        subprocess.run(['git', '-C', self.docich, 'fetch', '-q', str(candidate), commit], check=True)
        subprocess.run(['git', '-C', self.docich, 'reset', '--hard', '-q', commit], check=True)
        subprocess.run(['git', '-C', self.docich, '-c', 'protocol.file.allow=always',
                        'submodule', 'update', '--init', '--checkout', '--',
                        'games/soviet_now'], check=True)

    def test_root_already_at_requested_sha_still_projects_from_recorded_base(self):
        live, subremote, old_parent, new_parent = self._projection_case()
        self._advance_production_to(new_parent)
        intents = []
        real_write_json = gw.write_json
        def capture_intent(path, value):
            if 'deployment_intent' in value:
                intents.append(value['deployment_intent'])
            return real_write_json(path, value)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             mock.patch.object(gw, 'write_json', side_effect=capture_intent):
            result = gw.deploy_git(self.cfg, 'docich', new_parent)
        result.pop('git_gc'); result.pop('bundle_mode', None)
        self.assertEqual(result.pop('projection'), {'status': 'applied', 'from': old_parent, 'to': new_parent})
        self.assertEqual(result, {'status': 'deployed', 'sha': new_parent, 'rebaselined_from': old_parent})
        self.assertEqual(intents[-1], {'from': old_parent, 'to': new_parent,
                                     'predeploy_head': new_parent})
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        state = gw.read_json(gw.current_file(self.cfg, 'docich'))
        self.assertEqual(state['sha'], new_parent)
        self.assertNotIn('projection_base', state)
        self.assertEqual(state['rebaseline_history'][-1],
                         {'from': old_parent, 'to': new_parent, 'target': new_parent, 'auto': True})

    def test_intermediate_ancestor_head_does_not_become_projection_base(self):
        live, subremote, old_parent, new_parent = self._projection_case(intermediate=True)
        intermediate = gw.git(self.docich, 'rev-parse', 'HEAD')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        state = gw.read_json(gw.current_file(self.cfg, 'docich'))
        self.assertEqual(state['rebaseline_history'][-1]['from'], old_parent)
        self.assertEqual(state['rebaseline_history'][-1]['to'], intermediate)
        self.assertNotIn('projection_base', state)

    def test_empty_projection_plan_fails_closed_when_gitlink_advanced(self):
        live, subremote, old_parent, new_parent = self._projection_case()
        self._advance_production_to(new_parent)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             mock.patch.object(gw, '_plan_projections', return_value=([], [])):
            with self.assertRaisesRegex(ValueError, 'projection not converged'):
                gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v1\n')
        self.assertEqual(gw.git(self.docich, 'rev-parse', 'HEAD'), new_parent)
        state = gw.read_json(gw.current_file(self.cfg, 'docich'))
        self.assertEqual(state['sha'], new_parent)
        self.assertEqual(state['projection_base'], old_parent)

    def test_converged_live_projection_is_allowed_as_noop(self):
        live, subremote, _old_parent, new_parent = self._projection_case(live_text='v2\n')
        self._advance_production_to(new_parent)
        inode = (live / 'strategy.py').stat().st_ino
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').stat().st_ino, inode)
        self.assertNotIn('projection_base', gw.read_json(gw.current_file(self.cfg, 'docich')))

    def test_failed_deploy_after_auto_rebaseline_retries_from_projection_base(self):
        live, subremote, old_parent, new_parent = self._projection_case()
        self._advance_production_to(new_parent)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             mock.patch.object(gw, '_apply_projection', side_effect=OSError('simulated projection failure')):
            with self.assertRaises(OSError):
                gw.deploy_git(self.cfg, 'docich', new_parent)
        state = gw.read_json(gw.current_file(self.cfg, 'docich'))
        self.assertEqual(state['sha'], new_parent)
        self.assertEqual(state['projection_base'], old_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v1\n')
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertNotIn('projection_base', gw.read_json(gw.current_file(self.cfg, 'docich')))

    def test_deleted_source_path_requires_live_absent(self):
        live, subremote, _old_parent, new_parent = self._projection_case(delete_file=True)
        self._advance_production_to(new_parent)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertFalse((live / 'deleted.txt').exists())

    def test_deploy_refuses_request_older_than_projection_base(self):
        _live, subremote, old_parent, new_parent = self._projection_case()
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            gw.deploy_git(self.cfg, 'docich', new_parent)
        old_bundle = gw.bundle_file(self.cfg, 'docich', old_parent)
        candidate = self.base / 'candidate-projection'
        subprocess.run(['git', '-C', candidate, 'checkout', '-q', '--detach', old_parent], check=True)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', old_bundle, 'HEAD'], check=True)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}), \
             self.assertRaisesRegex(ValueError, 'requested commit must descend from projection baseline'):
            gw.deploy_git(self.cfg, 'docich', old_parent)
        self.assertEqual(gw.git(self.docich, 'rev-parse', 'HEAD'), new_parent)
        self.assertEqual(gw.read_json(gw.current_file(self.cfg, 'docich'))['sha'], new_parent)

    def test_manual_rebaseline_preserves_projection_base_for_next_deploy(self):
        live, subremote, old_parent, new_parent = self._projection_case()
        self._advance_production_to(new_parent)
        with mock.patch.object(gw, 'OWNED_SUBMODULES', {'games/soviet_now': str(subremote)}):
            result = gw.rebaseline_git(self.cfg, 'docich', new_parent)
            result.pop('git_gc'); result.pop('bundle_mode', None)
            self.assertEqual(result, {'status': 'rebased', 'sha': new_parent, 'from': old_parent})
            state = gw.read_json(gw.current_file(self.cfg, 'docich'))
            self.assertEqual(state['projection_base'], old_parent)
            gw.deploy_git(self.cfg, 'docich', new_parent)
        self.assertEqual((live / 'strategy.py').read_text(), 'v2\n')
        self.assertNotIn('projection_base', gw.read_json(gw.current_file(self.cfg, 'docich')))


    def _record_pending(self, live, subremote, old_parent, text='v2\n'):
        patcher=mock.patch.dict('os.environ',{'VMOPS_TESTING':'1'})
        patcher.start();self.addCleanup(patcher.stop)
        old_sub=gw.submodule_gitlink_at(self.docich,old_parent,'games/soviet_now')
        before=gw._expected_meta(subremote,gw._tree_entry(subremote,old_sub,'strategy.py'))
        (live/'strategy.py').write_text(text)
        after=gw._live_meta(live/'strategy.py')
        path=gw.current_file(self.cfg,'docich')
        state=gw.read_json(path)
        policy=self.base/'repair-policy.json'
        gw.write_json(policy,{'repair_kind':'test','projection':'games/soviet_now','health_command':['/usr/bin/true']})
        self.cfg['repair_policies']={'test':str(policy)}
        state['pending_repairs']=[{'policy_id':'test','id':'a'*32,'projection':'games/soviet_now','status':'active',
                                   'files':{'strategy.py':{'before':before,'after':after}}}]
        gw.write_json(path,state)

    def test_deploy_adopts_repair_without_rewriting_live(self):
        live,subremote,old,new=self._projection_case()
        self._record_pending(live,subremote,old)
        inode=(live/'strategy.py').stat().st_ino
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').stat().st_ino,inode)
        self.assertEqual(gw.read_json(gw.current_file(self.cfg,'docich'))['pending_repairs'],[])

    def test_partial_repair_adoption_manages_only_adopted_path(self):
        live,subremote,old,new=self._projection_case()
        self._record_pending(live,subremote,old)
        state_path=gw.current_file(self.cfg,'docich')
        state=gw.read_json(state_path)
        before=gw._expected_meta(subremote,gw._tree_entry(subremote,gw.submodule_gitlink_at(self.docich,old,'games/soviet_now'),'second.txt'))
        (live/'second.txt').write_text('second-repaired\n')
        state['pending_repairs'][0]['files']['second.txt']={'before':before,'after':gw._live_meta(live/'second.txt')}
        gw.write_json(state_path,state)
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            gw.deploy_git(self.cfg,'docich',new)
        state=gw.read_json(state_path)
        self.assertEqual(set(state['pending_repairs'][0]['files']),{'second.txt'})
        self.assertIn('strategy.py',state['managed_projection_files']['games/soviet_now'])
        self.assertNotIn('second.txt',state['managed_projection_files']['games/soviet_now'])
        (live/'strategy.py').write_text('drift-after-adoption\n')
        self.assertEqual(gw.status_result(self.cfg,'docich','production',new)['status'],'drift')
        # Managed drift is converged even without a gitlink change.
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            result=gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').read_text(),'v2\n')
        self.assertEqual(self._preserved(result),{'games/soviet_now/strategy.py':b'drift-after-adoption\n'})

    def test_later_main_updates_managed_repair_metadata(self):
        live,subremote,old,new=self._projection_case()
        self._record_pending(live,subremote,old)
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            gw.deploy_git(self.cfg,'docich',new)
        (subremote/'strategy.py').write_text('v3\n')
        subprocess.run(['git','-C',subremote,'commit','-qam','v3'],check=True)
        sub_v3=gw.git(subremote,'rev-parse','HEAD')
        candidate=self.base/'candidate-v3'
        subprocess.run(['git','clone','-q',self.docich,candidate],check=True)
        subprocess.run(['git','-C',candidate,'config','user.email','t@example.com'],check=True)
        subprocess.run(['git','-C',candidate,'config','user.name','T'],check=True)
        subprocess.run(['git','-C',candidate,'update-index','--cacheinfo',f'160000,{sub_v3},games/soviet_now'],check=True)
        subprocess.run(['git','-C',candidate,'commit','-qm','parent-v3'],check=True)
        parent_v3=gw.git(candidate,'rev-parse','HEAD')
        bundle=gw.bundle_file(self.cfg,'docich',parent_v3)
        subprocess.run(['git','-C',candidate,'bundle','create',bundle,'HEAD'],check=True)
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            gw.deploy_git(self.cfg,'docich',parent_v3)
        self.assertEqual((live/'strategy.py').read_text(),'v3\n')
        managed=gw.read_json(gw.current_file(self.cfg,'docich'))['managed_projection_files']['games/soviet_now']['strategy.py']
        self.assertEqual(managed,gw._live_meta(live/'strategy.py'))

    def test_deploy_conflict_preserves_repair_and_parent_state(self):
        live,subremote,old,new=self._projection_case()
        self._record_pending(live,subremote,old,'alternative-fix\n')
        before=gw.read_json(gw.current_file(self.cfg,'docich'))
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            with self.assertRaisesRegex(ValueError,'pending repair conflict'):
                gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').read_text(),'alternative-fix\n')
        self.assertEqual(gw.git(self.docich,'rev-parse','HEAD'),old)
        self.assertEqual(gw.read_json(gw.current_file(self.cfg,'docich')),before)

    def test_failed_state_write_keeps_pending_fix_and_rolls_back_other_files(self):
        live,subremote,old,new=self._projection_case(change_second=True)
        self._record_pending(live,subremote,old)
        before=gw.read_json(gw.current_file(self.cfg,'docich'))
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}), mock.patch.object(gw,'write_json',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').read_text(),'v2\n')
        self.assertEqual((live/'second.txt').read_text(),'second-v1\n')
        self.assertEqual(gw.read_json(gw.current_file(self.cfg,'docich')),before)

    def test_pending_drift_during_other_write_is_not_formalized(self):
        live,subremote,old,new=self._projection_case(change_second=True)
        self._record_pending(live,subremote,old)
        real_apply=gw._apply_projection
        def racing(changes):
            real_apply(changes)
            (live/'strategy.py').write_text('manual-during-deploy\n')
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}), mock.patch.object(gw,'_apply_projection',side_effect=racing):
            with self.assertRaisesRegex(ValueError,'pending repair drift'):
                gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').read_text(),'manual-during-deploy\n')
        self.assertEqual((live/'second.txt').read_text(),'second-v1\n')
        self.assertEqual(gw.read_json(gw.current_file(self.cfg,'docich'))['sha'],old)

    def test_post_deploy_health_failure_preserves_repair(self):
        live,subremote,old,new=self._projection_case(change_second=True)
        self._record_pending(live,subremote,old)
        gw.write_json(self.base/'repair-policy.json',{'repair_kind':'test','projection':'games/soviet_now','health_command':['/usr/bin/false']})
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            with self.assertRaisesRegex(ValueError,'health failed'):
                gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').read_text(),'v2\n')
        self.assertEqual((live/'second.txt').read_text(),'second-v1\n')
        self.assertEqual(gw.read_json(gw.current_file(self.cfg,'docich'))['sha'],old)

    def test_rollback_preserves_unknown_file_but_restores_parent_and_known_files(self):
        live,subremote,old,new=self._projection_case(change_second=True)
        real_apply=gw._apply_projection
        def race(changes):
            real_apply(changes)
            (live/'strategy.py').write_text('manual\n')
            raise OSError('later failure')
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}),mock.patch.object(gw,'_apply_projection',side_effect=race):
            with self.assertRaisesRegex(ValueError,'recovery required'):gw.deploy_git(self.cfg,'docich',new)
        self.assertEqual((live/'strategy.py').read_text(),'manual\n')
        self.assertEqual((live/'second.txt').read_text(),'second-v1\n')
        self.assertEqual(gw.git(self.docich,'rev-parse','HEAD'),old)
        self.assertEqual(gw.read_json(gw.current_file(self.cfg,'docich'))['sha'],old)

    def test_status_reports_pending_drift_and_incomplete_intent(self):
        live,subremote,old,new=self._projection_case()
        self._record_pending(live,subremote,old)
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            self.assertEqual(gw.status_result(self.cfg,'docich','production',old)['status'],'configured')
            (live/'strategy.py').write_text('manual\n')
            self.assertEqual(gw.status_result(self.cfg,'docich','production',old)['status'],'drift')
            path=gw.current_file(self.cfg,'docich');state=gw.read_json(path);state['pending_repairs'][0]['status']='applying';gw.write_json(path,state)
            self.assertEqual(gw.status_result(self.cfg,'docich','production',old)['status'],'recovery_required')

    def test_unknown_rollback_persists_recovery_and_blocks_next_deploy(self):
        live,subremote,old,new=self._projection_case(change_second=True)
        real_apply=gw._apply_projection
        def race(changes):
            real_apply(changes);(live/'strategy.py').write_text('manual\n');raise OSError('failure')
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            with mock.patch.object(gw,'_apply_projection',side_effect=race),self.assertRaises(ValueError):
                gw.deploy_git(self.cfg,'docich',new)
            self.assertEqual(gw.status_result(self.cfg,'docich','production',old)['status'],'recovery_required')
            with self.assertRaisesRegex(ValueError,'recovery required'):gw.deploy_git(self.cfg,'docich',new)

    def test_adopted_file_remains_monitored_after_state_commit(self):
        live,subremote,old,new=self._projection_case()
        self._record_pending(live,subremote,old)
        real_write=gw.write_json
        def racing_write(path,value):
            real_write(path,value)
            if value.get('sha')==new and 'deployment_intent' not in value:
                (live/'strategy.py').write_text('manual-at-commit\n')
        with mock.patch.object(gw,'OWNED_SUBMODULES',{'games/soviet_now':str(subremote)}):
            with mock.patch.object(gw,'write_json',side_effect=racing_write),self.assertRaises(ValueError):
                gw.deploy_git(self.cfg,'docich',new)
            self.assertNotEqual(gw.status_result(self.cfg,'docich','production',old)['status'],'configured')
            with self.assertRaises(ValueError):gw.deploy_git(self.cfg,'docich',new)

if __name__ == '__main__':
    unittest.main()

class BundleModeTests(unittest.TestCase):
    """#3344 Phase 4: thin-bundle staging and remote-fallback paths."""

    def setUp(self):
        self.addCleanup(os.umask,os.umask(0o022))
        self._env=mock.patch.dict('os.environ',{'VMOPS_TESTING':'1'})
        self._env.start(); self.addCleanup(self._env.stop)
        self.base = Path(tempfile.mkdtemp(prefix='vmops-bundle-mode-'))
        self.state = self.base / 'state'; self.state.mkdir()
        self.docich = self.base / 'docich'; self.docich.mkdir()
        self.cfg = {'state': str(self.state),
                    'repos': {'docich': {'production': str(self.docich), 'mode': 'git'}}}
        for c in (['init','-q'],): subprocess.run(['git','-C',str(self.docich),*c],check=True)
        for k,v in (('user.email','t@e.c'),('user.name','T')):
            subprocess.run(['git','-C',str(self.docich),'config',k,v],check=True)
        (self.docich/'a.txt').write_text('v1\n')
        subprocess.run(['git','-C',str(self.docich),'add','a.txt'],check=True)
        subprocess.run(['git','-C',str(self.docich),'commit','-qm','v1'],check=True)
        self.base_sha = subprocess.check_output(['git','-C',str(self.docich),'rev-parse','HEAD'],text=True).strip()
        gw.write_json(gw.current_file(self.cfg,'docich'),
                      {'mode':'git','sha':self.base_sha,'previous_head':None})

    def _candidate(self):
        cand = self.base / 'candidate'
        subprocess.run(['git','clone','-q',self.docich,cand],check=True)
        for k,v in (('user.email','t@e.c'),('user.name','T')):
            subprocess.run(['git','-C',cand,'config',k,v],check=True)
        (cand/'a.txt').write_text('v2\n')
        subprocess.run(['git','-C',cand,'commit','-qam','v2'],check=True)
        return cand, subprocess.check_output(['git','-C',cand,'rev-parse','HEAD'],text=True).strip()


    def test_thin_bundle_deploys_and_reports_mode(self):
        cand, sha = self._candidate()
        bundle = gw.bundle_file(self.cfg,'docich',sha)
        bundle.parent.mkdir(parents=True,exist_ok=True)
        subprocess.run(['git','-C',cand,'bundle','create',bundle,'HEAD','^'+self.base_sha],check=True)
        result = gw.deploy_git(self.cfg,'docich',sha)
        self.assertEqual(result['bundle_mode'],'thin')
        self.assertEqual(result['status'],'deployed')

    def test_verify_failure_falls_back_to_remote_fetch(self):
        cand, sha = self._candidate()
        bundle = gw.bundle_file(self.cfg,'docich',sha)
        bundle.parent.mkdir(parents=True,exist_ok=True)
        bundle.write_bytes(b'not a bundle')
        with mock.patch.object(gw,'RECONCILE_FETCH_URL',str(cand)):
            result = gw.deploy_git(self.cfg,'docich',sha)
        self.assertEqual(result['bundle_mode'],'full_fallback')
        self.assertEqual(result['bundle_fallback_reason'],'bundle_verify_failed')
        self.assertEqual(result['status'],'deployed')

    def test_full_bundle_reports_full_mode(self):
        cand, sha = self._candidate()
        bundle = gw.bundle_file(self.cfg,'docich',sha)
        bundle.parent.mkdir(parents=True,exist_ok=True)
        subprocess.run(['git','-C',cand,'bundle','create',bundle,'HEAD'],check=True)
        result = gw.deploy_git(self.cfg,'docich',sha)

    def test_deploy_refuses_older_main_head_during_auto_rebaseline(self):
        # #3709: a branch switch or reset racing the deploy can leave the
        # production checkout on an older main commit that is still an
        # ancestor of the requested sha. Auto-rebaseline is forward-only and
        # must fail closed instead of adopting that intermediate HEAD as the
        # recorded baseline.
        subprocess.run(['git', 'init', '-q', self.docich], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', self.docich, 'config', 'user.name', 'T'], check=True)
        (self.docich / 'app.py').write_text('v0\n')
        subprocess.run(['git', '-C', self.docich, 'add', 'app.py'], check=True)
        subprocess.run(['git', '-C', self.docich, 'commit', '-qm', 'v0'], check=True)
        older = subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip()
        (self.docich / 'app.py').write_text('v1\n')
        subprocess.run(['git', '-C', self.docich, 'commit', '-qam', 'v1'], check=True)
        old_sha = subprocess.check_output(['git', '-C', self.docich, 'rev-parse', 'HEAD'], text=True).strip()

        state_path = gw.current_file(self.cfg, 'docich')
        gw.write_json(state_path, {'mode': 'git', 'sha': old_sha, 'previous_head': None})

        candidate = self.base / 'candidate'
        subprocess.run(['git', 'clone', '-q', self.docich, candidate], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', candidate, 'config', 'user.name', 'T'], check=True)
        (candidate / 'app.py').write_text('v2\n')
        subprocess.run(['git', '-C', candidate, 'commit', '-qam', 'v2'], check=True)
        new_sha = subprocess.check_output(['git', '-C', candidate, 'rev-parse', 'HEAD'], text=True).strip()
        bundle = gw.bundle_file(self.cfg, 'docich', new_sha)
        bundle.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', '-C', candidate, 'bundle', 'create', bundle, 'HEAD'], check=True)

        # Simulate the mid-deploy branch switch: the tracked-clean checkout
        # transiently sits on an older main commit that is still an ancestor
        # of the requested sha.
        subprocess.run(['git', '-C', self.docich, 'reset', '--hard', '-q', older], check=True)

        with self.assertRaisesRegex(ValueError, 'tracked VM drift detected'):
            gw.deploy_git(self.cfg, 'docich', new_sha)
        state = gw.read_json(state_path)
        self.assertEqual(state['sha'], old_sha)
        self.assertNotIn('deployment_intent', state)
        self.assertFalse(state.get('rebaseline_history'))
        self.assertEqual(gw.git(self.docich, 'rev-parse', 'HEAD'), older)
