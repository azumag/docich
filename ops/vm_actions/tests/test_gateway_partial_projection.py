"""#4412 partial projection: hold only the Soren game core while an A/B runs.

A = an A/B-independent path (kick_chat_daemon.mjs), P = a protected path
(core/config.sh), Q = another independent path (show_status.sh). The gate is a
fake script under the live root; every other piece is a real git checkout.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ops.vm_actions.tests import _ab_gate_support

GATEWAY = Path(__file__).resolve().parents[1] / 'gateway.py'
spec = importlib.util.spec_from_file_location('gateway_partial_under_test', GATEWAY)
gw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)

SOREN = 'games/soviet_now'
A = 'kick_chat_daemon.mjs'
P = 'core/config.sh'
Q = 'show_status.sh'
E = 'broadcast/radio_engine.sh'
BASE_FILES = {A: 'a-v0\n', P: 'p-v0\n', Q: 'q-v0\n',
              E: 'e-v0\n',
              'docs/old.md': 'old-v0\n', 'lib/radio_x.py': 'radio-v0\n'}


def meta(text, mode=0o644):
    return {'sha256': hashlib.sha256(text.encode()).hexdigest(), 'mode': mode}


class Classification(unittest.TestCase):
    def test_protected(self):
        for rel in ('advice.md', 'advice91.md',
                    # Malformed paths fail closed.
                    None, './kick_chat.sh', '../', 'a/../strategy.py', '/abs', '', 'a\\b',
                    # Explicitly declared protected paths.
                    'prompts/improve_strategy.md', 'strategy_helpers/x.py', 'core/config.sh',
                    'strategy_new.py', 'eloop_new.sh', 'analyze_new.py', 'infra/cleanup.sh',
                    'data/x', 'memory/x', 'native/x', 'lib/ai_generate.sh',
                    'lib/ai_prepass_budget.sh', 'lib/model_output_guard.py',
                    'lib/corner_notice_state.py', 'screenshot_bridge.mjs',
                    'soviet_local.mjs', 'twitch_predictions.sh',
                    'lib/direct_overlay.mjs', 'lib/direct_broadcast_overlay.mjs',
                    'lib/mute_flag_reader.mjs', 'lib/twica_overlay_proxy.mjs',
                    'lib/chrome_launch_lock.mjs', 'lib/opencode_rate_limit_guard.py',
                    'lib/opencode_db_retention.sh',
                    # weather_audio_consumer.py loads outbound_queue_state.py at import,
                    # so it must never be projected ahead of state.py.
                    'lib/weather_audio_consumer.py',
                    'eloop_lib.sh', 'soren_loop.sh', 'strategy.py', 'strategy_runner.py',
                    'analyze_board.py', 'sorengame/x', 'strategy_versions/x.py',
                    'eloop.sh', 'eloop_improve.sh', 'strategy/ai.sh',
                    'strategy/improve.sh', 'strategy/regression.sh'):
            with self.subTest(rel=rel):
                self.assertTrue(gw._is_ab_protected_path(rel))
        self.assertTrue(gw._is_ab_protected_path(None))

    def test_independent(self):
        for rel in ('.github/workflows/x.yml', 'README.md', 'CLAUDE.md', 'docs/strategy.py',
                    'broadcast/radio_engine.sh', 'prompts/radio_news.md', 'prompts/viewer_title.md',
                    'kick_new.sh', 'twitch_chat.sh', 'youtube_chat.sh', 'voicevox_tts.sh',
                    'english_tts.sh', 'direct_stream.sh', 'soren91/x.mjs', 'lib/comment_x.py',
                    'status_dashboard.py',
                    'lib/direct_stream.py', 'tools/soren91_x.py',
                    'lib/jiji_breaking_archive.py',
                    # Well-formed paths with no AB_PROTECTED_* match are independent
                    # by default.
                    '.env', 'broadcast/new.sh', 'newdir/x.sh', 'game.txt',
                    'dir/kick_chat.sh', 'dir/voicevox_x.sh', 'prompts/ops_brief.md',
                    'workers/new_worker.sh', 'workers/unknown_worker.sh',
                    'workers/radio_worker.sh.old', 'workers/chat_worker.sh.old',
                    'workers/chat_worker_v2.sh', 'workers/sub/chat_worker.sh',
                    # A/B judges sorengame strategy arms only (owner, 2026-12-15).
                    # ADR 0006 delegation helpers (soviet_now#1066, #1067):
                    'workers/audio_worker.sh', 'lib/poll_wait.sh',
                    'lib/normalize_speech_text.py', 'lib/docich_queue_helper.py',
                    'lib/outbound_queue_order.py', 'lib/outbound_queue_state.py',
                    'lib/runtime_audio_fence.py',
                    # ADR 0006 PR 14 radio delegation (docich#7352): the worker,
                    # its grounding helper and every radio library it reaches.
                    'workers/radio_worker.sh', 'fetch_radio_grounding.py',
                    'broadcast/radio_state.sh', 'broadcast/radio_engine.sh',
                    'broadcast/radio_persona.sh', 'broadcast/radio_themes.sh',
                    'broadcast/radio_news.sh', 'broadcast/radio_news_context.sh',
                    'broadcast/radio_news_priority.sh', 'broadcast/radio_quality.sh',
                    'broadcast/radio_factcheck.sh', 'broadcast/radio_corners.sh',
                    'broadcast/radio_celebration.sh'):
            with self.subTest(rel=rel):
                self.assertFalse(gw._is_ab_protected_path(rel))

    def test_pr16_comment_delegation_files_are_independent(self):
        # ADR 0006 PR 16 comment delegation (scripts/comment/ from docich#7372):
        # the chat worker, the comment files PR 16 changes and the comment helpers
        # they reach are independent by default.
        for rel in ('workers/chat_worker.sh',
                    'broadcast/comment.sh', 'broadcast/comment_lib.sh',
                    'broadcast/comment_quality.sh', 'broadcast/comment_runtime_policy.sh',
                    'broadcast/comment_screen_context.sh',
                    'lib/comment_semantic_quality.py', 'lib/comment_bilingual.py',
                    'lib/comment_viewer_memory.py'):
            with self.subTest(rel=rel):
                self.assertFalse(gw._is_ab_protected_path(rel))


class LedgerValidation(unittest.TestCase):
    GOOD = {'projection_base': 'a' * 40, 'projection_deferred': {'reason': 'x'},
            'projection_advanced': {'schema': 1, 'to': 'b' * 40,
                                    'files': {SOREN: {A: meta('x'), 'docs/x': None}}}}

    def test_absent_ledger_is_empty(self):
        self.assertEqual(gw._advanced_files({}, SOREN), {})

    def test_valid_ledger(self):
        self.assertEqual(set(gw._advanced_files(self.GOOD, SOREN)), {A, 'docs/x'})

    def test_malformed_ledgers_fail_closed(self):
        def mutate(change):
            state = json.loads(json.dumps(self.GOOD))
            change(state)
            return state
        cases = [
            mutate(lambda s: s.pop('projection_deferred')),
            mutate(lambda s: s.pop('projection_base')),
            mutate(lambda s: s['projection_advanced'].update(schema=2)),
            mutate(lambda s: s['projection_advanced'].update(to='x')),
            mutate(lambda s: s['projection_advanced']['files'].update({'other': {}})),
            mutate(lambda s: s['projection_advanced']['files'][SOREN].update({'../x': None})),
            mutate(lambda s: s['projection_advanced']['files'][SOREN].update({A: {'sha256': 'x', 'mode': 420}})),
            mutate(lambda s: s['projection_advanced']['files'][SOREN].update({A: {'sha256': 'a' * 64}})),
            mutate(lambda s: s.update(projection_advanced=[])),
        ]
        for state in cases:
            with self.subTest(state=state):
                with self.assertRaisesRegex(ValueError, 'projection state invalid'):
                    gw._advanced_files(state, SOREN)


class PartialProjectionFixture(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {'VMOPS_TESTING': '1'})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.umask, os.umask(0o022))
        self.base = Path(tempfile.mkdtemp(prefix='vmops-partial-'))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.sub, self.root, self.cand, self.live = (
            self.base / n for n in ('sub', 'docich', 'candidate', 'live'))
        self.state = self.base / 'state'
        self.state.mkdir()
        self.live.mkdir()
        _ab_gate_support.install_clear_gate(self.live)
        self.init(self.sub)
        self.write(self.sub, BASE_FILES)
        self.sub_v0 = self.commit(self.sub)
        self.write(self.live, BASE_FILES)
        self.init(self.root)
        self.git(self.root, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(self.sub), SOREN)
        self.seed_base()
        self.base_sha = self.commit(self.root)
        self.cfg = {'state': str(self.state), 'repos': {'docich': {
            'production': str(self.root), 'mode': 'git', 'projections': {SOREN: str(self.live)}}}}
        self.state_path = gw.current_file(self.cfg, 'docich')
        gw.write_json(self.state_path, {'mode': 'git', 'sha': self.base_sha, 'previous_head': None})
        self.git(self.base, 'clone', '-q', str(self.root), str(self.cand))
        self.identity(self.cand)
        owned = mock.patch.object(gw, 'OWNED_SUBMODULES', {SOREN: str(self.sub)})
        owned.start()
        self.addCleanup(owned.stop)

    # -- fixture helpers ---------------------------------------------------
    def seed_base(self):
        """Extra baseline content, committed with parent-v1."""

    def restart(self):
        self.doCleanups()
        self.setUp()

    def git(self, cwd, *args):
        return subprocess.check_output(['git', '-C', str(cwd), *args], text=True,
                                       stderr=subprocess.DEVNULL).strip()

    def identity(self, path):
        self.git(path, 'config', 'user.email', 't@example.invalid')
        self.git(path, 'config', 'user.name', 'T')

    def init(self, path):
        path.mkdir()
        self.git(path, 'init', '-q')
        self.identity(path)

    def write(self, root, files):
        for rel, text in files.items():
            path = root / rel
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self, root, message='c'):
        self.git(root, 'add', '-A')
        self.git(root, 'commit', '-qm', message, '--allow-empty')
        return self.git(root, 'rev-parse', 'HEAD')

    def sub_commit(self, *commits):
        """Each mapping becomes one commit; returns the last sha."""
        for files in commits:
            self.write(self.sub, files)
            sha = self.commit(self.sub)
        return sha

    def release(self, *commits, sub_sha=None, parent_files=None):
        """Commit the gitlink bump on the candidate and stage its bundle."""
        if commits:
            sub_sha = self.sub_commit(*commits)
        if sub_sha:
            self.git(self.cand, 'update-index', '--cacheinfo', f'160000,{sub_sha},{SOREN}')
        if parent_files:
            self.write(self.cand, parent_files)
            self.git(self.cand, 'add', *parent_files)
        self.git(self.cand, 'commit', '-qm', 'bump', '--allow-empty')
        sha = self.git(self.cand, 'rev-parse', 'HEAD')
        bundle = gw.bundle_file(self.cfg, 'docich', sha)
        bundle.parent.mkdir(parents=True, exist_ok=True)
        self.git(self.cand, 'bundle', 'create', str(bundle), 'HEAD')
        return sha

    def gate(self, active):
        _ab_gate_support.set_gate_rc(self.live, 1 if active else 0)

    def deploy(self, sha):
        return gw.deploy_git(self.cfg, 'docich', sha)

    def held_deploy(self, *commits, **kwargs):
        self.gate(True)
        sha = self.release(*commits, **kwargs)
        return sha, self.deploy(sha)['projection']

    def current(self):
        return gw.read_json(self.state_path)

    def ledger(self):
        return self.current().get('projection_advanced', {}).get('files', {}).get(SOREN)

    def text(self, rel):
        return (self.live / rel).read_text()

    def two_advances(self):
        """A/B active: A -> v1 with P -> v1, then A -> v2."""
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        sha, projection = self.held_deploy({A: 'a-v2\n'})
        return sha, projection

    def pending_repair(self, rel=Q):
        live_text = self.text(rel)
        (self.live / rel).write_text('repaired\n')
        state = self.current()
        state['pending_repairs'] = [{'id': 'r1', 'status': 'active', 'projection': SOREN,
                                     'policy_id': 'p', 'files': {rel: {'before': meta(live_text),
                                                                       'after': meta('repaired\n')}}}]
        gw.write_json(self.state_path, state)



class PartialProjectionCase(PartialProjectionFixture):
    def test_partial_projection_advances_only_independent_paths(self):
        sha, projection = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        self.assertEqual(projection['status'], 'deferred')
        self.assertEqual(projection['to'], self.base_sha)
        self.assertEqual(projection['pending_to'], sha)
        self.assertEqual(projection['advanced'], {'status': 'applied', 'from': self.base_sha, 'to': sha,
                                                  'files': 1, 'held': 0, 'ledger': 1, 'error': None})
        self.assertEqual((self.text(A), self.text(P)), ('a-v1\n', 'p-v0\n'))
        state = self.current()
        self.assertEqual(self.ledger(), {A: meta('a-v1\n')})
        self.assertEqual(state['projection_base'], self.base_sha)
        self.assertEqual(state['projection_deferred']['to'], sha)
        self.assertNotIn('deployment_intent', state)
        status = gw.status_result(self.cfg, 'docich', 'production', sha)
        self.assertEqual(status['status'], 'configured')
        self.assertEqual(status['projection_advanced'], {'to': sha, 'ledger': 1})

    def test_second_partial_projection_uses_ledger_preimage(self):
        first, _ = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        sha, projection = self.held_deploy({A: 'a-v2\n'})
        self.assertEqual(projection['advanced'], {'status': 'applied', 'from': first, 'to': sha,
                                                  'files': 1, 'held': 0, 'ledger': 1, 'error': None})
        self.assertEqual(self.text(A), 'a-v2\n')
        self.assertEqual(self.ledger(), {A: meta('a-v2\n')})

    def test_protected_only_change_writes_nothing(self):
        second, _ = self.two_advances()
        with mock.patch.object(gw.projection_io.ProjectionPath, 'replace',
                               side_effect=AssertionError('wrote live')):
            sha, projection = self.held_deploy({P: 'p-v2\n'})
        self.assertEqual(projection['advanced'], {'status': 'none', 'from': second, 'to': second,
                                                  'files': 0, 'held': 0, 'ledger': 1, 'error': None})
        self.assertEqual(self.ledger(), {A: meta('a-v2\n')})
        self.assertEqual(self.current()['projection_advanced']['to'], second)
        self.assertEqual(self.current()['projection_deferred']['to'], sha)

    def test_reverted_path_is_written_back_and_leaves_the_ledger(self):
        self.two_advances()
        sha, projection = self.held_deploy({A: 'a-v0\n'})
        self.assertEqual(self.text(A), 'a-v0\n')
        self.assertEqual(projection['advanced']['status'], 'applied')
        self.assertEqual(projection['advanced']['ledger'], 0)
        self.assertNotIn('projection_advanced', self.current())
        self.assertIn('projection_deferred', self.current())

    def test_gitlink_rewound_to_base_restores_and_clears_everything(self):
        self.two_advances()
        sha = self.release(sub_sha=self.sub_v0)
        projection = self.deploy(sha)['projection']
        self.assertEqual(projection, {'status': 'applied', 'from': self.base_sha, 'to': sha})
        self.assertEqual((self.text(A), self.text(P)), ('a-v0\n', 'p-v0\n'))
        state = self.current()
        for key in ('projection_advanced', 'projection_base', 'projection_deferred'):
            self.assertNotIn(key, state)

    def test_full_projection_after_clear_converges_from_ledger(self):
        for name, extra in (('same', {}), ('newer', {A: 'a-v3\n'})):
            with self.subTest(name=name):
                if name == 'newer':
                    self.restart()
                self.two_advances()
                self.gate(False)
                sha = self.release(extra) if extra else self.release()
                projection = self.deploy(sha)['projection']
                self.assertEqual(projection, {'status': 'applied', 'from': self.base_sha, 'to': sha})
                self.assertEqual((self.text(A), self.text(P)),
                                 ('a-v3\n' if extra else 'a-v2\n', 'p-v1\n'))
                state = self.current()
                self.assertEqual(state['sha'], sha)
                for key in ('projection_advanced', 'projection_base', 'projection_deferred'):
                    self.assertNotIn(key, state)

    def test_full_projection_refuses_drift_on_ledger_path(self):
        self.two_advances()
        (self.live / A).write_text('a-v9\n')
        before_state = self.current()
        self.gate(False)
        sha = self.release()
        with self.assertRaisesRegex(ValueError, 'projection drift detected'):
            self.deploy(sha)
        self.assertEqual(self.text(A), 'a-v9\n')
        self.assertEqual(self.current(), before_state)

    def test_co_changed_independent_path_is_held(self):
        sha, projection = self.held_deploy({Q: 'q-v1\n', P: 'p-v1\n'}, {A: 'a-v1\n'})
        self.assertEqual(projection['advanced']['held'], 1)
        self.assertEqual(projection['advanced']['files'], 1)
        self.assertEqual((self.text(A), self.text(Q), self.text(P)), ('a-v1\n', 'q-v0\n', 'p-v0\n'))
        self.assertEqual(set(self.ledger()), {A})

    def test_co_changed_eval_sourced_path_is_not_held(self):
        # broadcast/radio_engine.sh is eval-sourced (no game judgement):
        # co-committing it with protected P must not defer it, while Q
        # (independent by default, not eval-sourced) stays held.
        sha, projection = self.held_deploy({E: 'e-v1\n', P: 'p-v1\n', Q: 'q-v1\n'})
        self.assertEqual(projection['advanced']['held'], 1)
        self.assertEqual(projection['advanced']['files'], 1)
        self.assertEqual((self.text(E), self.text(Q), self.text(P)), ('e-v1\n', 'q-v0\n', 'p-v0\n'))
        self.assertEqual(self.ledger(), {E: meta('e-v1\n')})
        # And it converges fully once the gate clears.
        self.gate(False)
        self.deploy(self.release())
        self.assertEqual((self.text(E), self.text(Q), self.text(P)), ('e-v1\n', 'q-v1\n', 'p-v1\n'))
        self.assertNotIn('projection_advanced', self.current())

    def test_deleted_eval_sourced_path_stays_held(self):
        # The held eloop_lib.sh still sources it, so the removal waits for P.
        _, projection = self.held_deploy({E: None, P: 'p-v1\n'}, {A: 'a-v1\n'})
        self.assertEqual(projection['advanced']['held'], 1)
        self.assertEqual(projection['advanced']['files'], 1)
        self.assertEqual((self.text(A), self.text(E), self.text(P)), ('a-v1\n', 'e-v0\n', 'p-v0\n'))
        self.assertEqual(set(self.ledger()), {A})
        self.gate(False)
        self.deploy(self.release())
        self.assertFalse((self.live / E).exists())
        self.assertEqual(self.text(P), 'p-v1\n')

    def test_merge_commit_does_not_couple_unrelated_mainline_commits(self):
        self.git(self.sub, 'checkout', '-q', '-b', 'feature')
        self.sub_commit({A: 'a-v1\n'})
        self.git(self.sub, 'checkout', '-q', '-')
        self.sub_commit({P: 'p-v1\n'}, {Q: 'q-v1\n'})
        self.git(self.sub, 'merge', '-q', '--no-ff', '-m', 'merge', 'feature')
        _, projection = self.held_deploy(sub_sha=self.git(self.sub, 'rev-parse', 'HEAD'))
        self.assertEqual(projection['advanced']['held'], 0)
        self.assertEqual(projection['advanced']['files'], 2)
        self.assertEqual((self.text(A), self.text(Q), self.text(P)), ('a-v1\n', 'q-v1\n', 'p-v0\n'))

    def test_merge_commit_with_protected_second_parent_holds_merged_independent_only(self):
        self.assertTrue(gw._is_ab_protected_path('twitch_predictions.sh'))
        self.assertTrue(gw._is_ab_protected_path('lib/bridge_recovery.sh'))
        self.assertTrue(gw._is_ab_protected_path('lib/mute_flag.py'))
        self.git(self.sub, 'checkout', '-q', '-b', 'side')
        self.sub_commit({P: 'p-v1\n'})
        self.sub_commit({Q: 'q-v1\n'})
        self.git(self.sub, 'checkout', '-q', '-')
        self.sub_commit({A: 'a-v1\n'})
        self.git(self.sub, 'merge', '-q', '--no-ff', '-m', 'merge side', 'side')
        _, projection = self.held_deploy(sub_sha=self.git(self.sub, 'rev-parse', 'HEAD'))
        self.assertEqual(projection['advanced']['held'], 1)
        self.assertEqual(projection['advanced']['files'], 1)
        self.assertEqual((self.text(A), self.text(Q), self.text(P)), ('a-v1\n', 'q-v0\n', 'p-v0\n'))
        self.assertEqual(set(self.ledger()), {A})

    def test_held_ledger_path_stays_put(self):
        self.held_deploy({Q: 'q-v1\n', P: 'p-v1\n'}, {A: 'a-v1\n'})
        self.held_deploy({A: 'a-v2\n', P: 'p-v2\n'})
        self.assertEqual(self.text(A), 'a-v1\n')
        self.assertEqual(self.ledger(), {A: meta('a-v1\n')})
        self.gate(False)
        self.deploy(self.release())
        self.assertEqual((self.text(A), self.text(Q), self.text(P)), ('a-v2\n', 'q-v1\n', 'p-v2\n'))

    def test_deletion_is_ledgered_as_null_and_converges(self):
        self.held_deploy({'docs/old.md': None, P: 'p-v1\n'}, {A: 'a-v1\n'})
        # Deleted together with P in one commit, so it is held.
        self.assertEqual(self.text('docs/old.md'), 'old-v0\n')
        self.gate(False)
        self.deploy(self.release())
        self.assertFalse((self.live / 'docs/old.md').exists())

        self.restart()
        self.held_deploy({P: 'p-v1\n'}, {'docs/old.md': None})
        self.assertFalse((self.live / 'docs/old.md').exists())
        self.assertEqual(self.ledger(), {'docs/old.md': None})
        self.gate(False)
        sha = self.release()
        self.assertEqual(self.deploy(sha)['projection']['status'], 'applied')
        self.assertFalse((self.live / 'docs/old.md').exists())
        self.assertNotIn('projection_advanced', self.current())

    def test_rename_into_protected_path_holds_both_sides(self):
        _, projection = self.held_deploy({'lib/radio_x.py': None, 'lib/jev_game_x.py': 'radio-v0\n'})
        self.assertEqual(projection['advanced']['status'], 'none')
        self.assertEqual(projection['advanced']['held'], 1)
        self.assertTrue((self.live / 'lib/radio_x.py').exists())
        self.assertFalse((self.live / 'lib/jev_game_x.py').exists())

    def test_pending_repair_refuses_partial_projection(self):
        self.pending_repair()
        _, projection = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        self.assertEqual(projection['advanced']['status'], 'refused')
        self.assertEqual(projection['advanced']['error'], 'pending_repair')
        self.assertEqual((self.text(A), self.text(Q)), ('a-v0\n', 'repaired\n'))
        self.assertNotIn('projection_advanced', self.current())

    def test_apply_time_refusal_takes_the_same_partial_path(self):
        sha = self.release({A: 'a-v1\n'}, {P: 'p-v1\n'})
        refusal = gw.ab_gate.GateRefused(gw.ab_gate.ACTIVE, 'active_ab')
        replaced = []
        real = gw.projection_io.ProjectionPath.replace

        def spy(binding, *args):
            replaced.append('/'.join(binding.parts))
            return real(binding, *args)

        with mock.patch.object(gw.ab_gate, 'check', side_effect=[gw.ab_gate.CLEAR, refusal]) as check, \
             mock.patch.object(gw.projection_io.ProjectionPath, 'replace', autospec=True, side_effect=spy):
            projection = self.deploy(sha)['projection']
        self.assertEqual(check.call_count, 2)
        self.assertEqual(replaced, [A])
        self.assertEqual(projection['status'], 'deferred')
        self.assertEqual(projection['advanced']['status'], 'applied')
        self.assertEqual((self.text(A), self.text(P)), ('a-v1\n', 'p-v0\n'))

    def test_apply_time_refusal_with_pending_repair_writes_nothing(self):
        self.pending_repair()
        sha = self.release({A: 'a-v1\n'}, {P: 'p-v1\n'})
        refusal = gw.ab_gate.GateRefused(gw.ab_gate.ACTIVE, 'active_ab')
        with mock.patch.object(gw.ab_gate, 'check', side_effect=[gw.ab_gate.CLEAR, refusal]), \
             mock.patch.object(gw.projection_io.ProjectionPath, 'replace',
                               side_effect=AssertionError('wrote live')):
            projection = self.deploy(sha)['projection']
        self.assertEqual(projection['advanced']['error'], 'pending_repair')
        self.assertEqual(self.text(A), 'a-v0\n')

    def test_diverged_gitlink_is_unpartitionable(self):
        self.git(self.sub, 'checkout', '-q', '-b', 'orphan')
        self.git(self.sub, 'reset', '-q', '--hard', self.sub_v0)
        self.git(self.sub, 'commit', '--amend', '-qm', 'rewritten')
        diverged = self.sub_commit({A: 'a-v1\n'}, {P: 'p-v1\n'})
        _, projection = self.held_deploy(sub_sha=diverged)
        self.assertEqual(projection['advanced']['status'], 'refused')
        self.assertEqual(projection['advanced']['error'], 'unpartitionable')
        self.assertEqual(self.text(A), 'a-v0\n')

    def test_oversized_co_change_log_is_unpartitionable(self):
        with mock.patch.object(gw, 'CO_CHANGE_LOG_OUTPUT_MAX', 16):
            _, projection = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        self.assertEqual(projection['advanced']['error'], 'unpartitionable')
        self.assertEqual(self.text(A), 'a-v0\n')

    def test_partial_drift_refuses_but_docich_deploys(self):
        (self.live / A).write_text('a-local\n')
        sha, projection = self.held_deploy({A: 'a-v1\n', Q: 'q-v1\n', 'docs/old.md': 'old-v1\n'},
                                           {P: 'p-v1\n'})
        self.assertEqual(projection['status'], 'deferred')
        self.assertEqual(projection['advanced']['status'], 'refused')
        self.assertEqual(projection['advanced']['error'], 'drift')
        self.assertEqual((self.text(A), self.text(Q)), ('a-local\n', 'q-v0\n'))
        self.assertEqual(self.current()['sha'], sha)

    def test_rollback_restores_ledger_preimage_and_state(self):
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        before_state = self.current()
        sha = self.release({A: 'a-v2\n', Q: 'q-v1\n'})
        real = gw.projection_io.ProjectionPath.replace
        calls = []

        def fail_second(binding, *args):
            calls.append(binding.parts)
            if len(calls) == 2:
                raise OSError('disk full')
            return real(binding, *args)

        with mock.patch.object(gw.projection_io.ProjectionPath, 'replace', autospec=True,
                               side_effect=fail_second):
            with self.assertRaises(OSError):
                self.deploy(sha)
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual((self.text(A), self.text(Q)), ('a-v1\n', 'q-v0\n'))
        self.assertEqual(self.current(), before_state)

    def test_existing_deferred_state_without_ledger_migrates(self):
        self.held_deploy({P: 'p-v1\n'})
        self.assertNotIn('projection_advanced', self.current())
        _, projection = self.held_deploy({A: 'a-v1\n'})
        self.assertEqual(projection['advanced']['status'], 'applied')
        self.assertEqual(self.text(A), 'a-v1\n')
        self.assertEqual(self.ledger(), {A: meta('a-v1\n')})

    def test_reclassified_ledger_path_is_left_alone_then_converges(self):
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        with mock.patch.object(gw, 'AB_PROTECTED_EXACT_PATHS', gw.AB_PROTECTED_EXACT_PATHS | {A}):
            self.held_deploy({A: 'a-v2\n'})
            self.assertEqual(self.text(A), 'a-v1\n')
            self.assertEqual(self.ledger(), {A: meta('a-v1\n')})
            self.gate(False)
            self.deploy(self.release())
        self.assertEqual(self.text(A), 'a-v2\n')
        self.assertNotIn('projection_advanced', self.current())

    def test_interrupted_partial_deploy_keeps_recovery_evidence(self):
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        snapshot = self.current()['projection_advanced']
        sha = self.release({A: 'a-v2\n'})
        with mock.patch.object(gw, '_verify_partial_convergence', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.deploy(sha)
        state = self.current()
        self.assertEqual(state['deployment_intent']['projection_mode'], 'partial')
        self.assertEqual(state['deployment_intent']['advanced_snapshot'], snapshot)
        with self.assertRaisesRegex(ValueError, 'deployment recovery required'):
            self.deploy(sha)
        self.assertEqual(gw.status_result(self.cfg, 'docich', 'production', sha)['status'],
                         'recovery_required')

    def test_invalid_ledger_writes_nothing(self):
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        state = self.current()
        state.pop('projection_deferred')
        gw.write_json(self.state_path, state)
        sha = self.release({A: 'a-v2\n'})
        head = self.git(self.root, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'projection state invalid'):
            self.deploy(sha)
        self.assertEqual(self.current(), state)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), head)
        self.assertEqual(self.text(A), 'a-v1\n')

    def test_reconcile_is_refused_before_any_helper(self):
        sha, _ = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        for keys in (('projection_advanced', 'projection_deferred'), ('projection_deferred',)):
            with self.subTest(keys=keys):
                state = {'mode': 'git', 'sha': sha,
                         **{k: self.current()[k] for k in keys}}
                gw.write_json(self.state_path, state)
                with mock.patch.object(gw, '_reconcile_payload', return_value=('a', 'b', 'c', [])), \
                     mock.patch.object(gw, '_reviewed_helper', side_effect=AssertionError('helper')):
                    with self.assertRaisesRegex(ValueError, 'projection deferred; deploy required'):
                        gw.reconcile_presynced(self.cfg, 'docich', 'production', sha)
        self.assertEqual(gw.reason_code(ValueError('projection deferred; deploy required')),
                         'projection_deferred')

    def test_rebaseline_keeps_the_ledger(self):
        sha, _ = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        ledger = self.current()['projection_advanced']
        later = self.release()
        gw.rebaseline_git(self.cfg, 'docich', later)
        self.assertEqual(self.current()['projection_advanced'], ledger)

    def test_review_uses_the_ledger_preimage(self):
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        sha = self.release({A: 'a-v2\n'})
        self.deploy(sha)
        # Stage the next candidate's objects without deploying it.
        newer = self.release({A: 'a-v3\n'})
        gw._stage_bundle_objects(self.cfg, self.root, gw.bundle_file(self.cfg, 'docich', newer), newer, sha)
        self.git(self.root / SOREN, '-c', 'protocol.file.allow=always', 'fetch', '-q', str(self.sub))
        review = gw._projection_review(self.cfg, 'docich', self.root, newer)
        self.assertNotIn(A, [e['path'] for e in review.get(SOREN, [])])
        (self.live / A).write_text('a-local\n')
        review = gw._projection_review(self.cfg, 'docich', self.root, newer)
        self.assertEqual([e for e in review[SOREN] if e['path'] == A],
                         [{'path': A, 'live_present': True, 'matches_new': False}])

    def test_monitored_path_metadata_follows_partial_projection(self):
        state = self.current()
        state['managed_projection_files'] = {SOREN: {A: meta('a-v0\n')}}
        gw.write_json(self.state_path, state)
        self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'})
        self.assertEqual(self.current()['managed_projection_files'], {SOREN: {A: meta('a-v1\n')}})
        self.held_deploy({A: 'a-v2\n'})
        self.assertEqual(self.text(A), 'a-v2\n')


class OpsBriefStaysAtBase(PartialProjectionFixture):
    """The rendered brief stays bound to projection_base during a partial projection."""

    BRIEF = 'ops/runtime_context/ops_brief.json'
    DESTINATION = 'prompts/ops_brief.md'

    def seed_base(self):
        old = gw.ops_brief.build(b'## 2026-01-01 old topic\n')
        self.write(self.root, {self.BRIEF: old.decode()})
        self.write(self.live, {self.DESTINATION: gw.ops_brief.render(old).decode()})

    def test_brief_is_projected_only_by_the_full_deploy(self):
        rendered = self.text(self.DESTINATION)
        new = gw.ops_brief.build(b'## 2026-02-02 new topic\n')
        _, projection = self.held_deploy({A: 'a-v1\n'}, {P: 'p-v1\n'},
                                         parent_files={self.BRIEF: new.decode()})
        self.assertEqual(projection['advanced']['status'], 'applied')
        self.assertEqual(self.text(self.DESTINATION), rendered)
        self.gate(False)
        self.deploy(self.release())
        self.assertEqual(self.text(self.DESTINATION).encode(), gw.ops_brief.render(new))


if __name__ == '__main__':
    unittest.main()
