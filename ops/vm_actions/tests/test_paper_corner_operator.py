import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
AUTH = ROOT / 'ops/vm_actions/authorize_paper_corner.py'
WF = ROOT / '.github/workflows/paper-corner-operator.yml'
GENERIC_AUTH = ROOT / 'ops/vm_actions/authorize.py'
sys.path.insert(0, str(ROOT / 'src'))

from docich import paper_corner_operator as operator
from docich.adapters.program import PAPER_VIEW_NAME
from docich.paper_corner import PaperCornerError


def _window_ref(window_id, name='trading'):
    return SimpleNamespace(window_id=window_id, name=name)


class ReloadFakeTmux:
    session = 'docich'

    def __init__(self, pane_pids=(), *, remove_on_kill=True):
        self.refs = [_window_ref(window_id) for window_id, _pid in pane_pids]
        self.pane_pids = dict(pane_pids)
        self.remove_on_kill = remove_on_kill
        self.events = []
        self.created_count = 0

    def ensure_session(self):
        self.events.append('ensure')

    def window_refs_checked(self):
        return list(self.refs)

    def pane_states_for_window_checked(self, window_id):
        if window_id not in self.pane_pids:
            raise RuntimeError('no such window')
        return [SimpleNamespace(dead=False, pid=self.pane_pids[window_id])]

    def kill_window_id(self, window_id):
        self.events.append(('kill', window_id))
        if self.remove_on_kill:
            self.refs = [ref for ref in self.refs if ref.window_id != window_id]

    def new_window_checked(self, name, cmd):
        self.created_count += 1
        window_id = f'@{89 + self.created_count}'
        self.pane_pids[window_id] = 900 + self.created_count
        self.refs.append(_window_ref(window_id, name))
        self.events.append(('create', name, tuple(cmd)))
        return window_id


class PaperCornerAuthorizeTests(unittest.TestCase):
    def run_auth(self, **overrides):
        env = {
            'GITHUB_REPOSITORY': 'azumag/docich',
            'GITHUB_REPOSITORY_ID': '1327276249',
            'GITHUB_REPOSITORY_OWNER': 'azumag',
            'GITHUB_REPOSITORY_OWNER_ID': '9018513',
            'GITHUB_ACTOR': 'azumag',
            'GITHUB_ACTOR_ID': '9018513',
            'GITHUB_TRIGGERING_ACTOR': 'azumag',
            'GITHUB_REF': 'refs/heads/main',
            'GITHUB_REF_PROTECTED': 'true',
            'GITHUB_DEFAULT_BRANCH': 'main',
            'GITHUB_WORKFLOW_REF': 'azumag/docich/.github/workflows/paper-corner-operator.yml@refs/heads/main',
            'GITHUB_EVENT_NAME': 'workflow_dispatch',
            'GITHUB_EVENT_ACTION': '',
            'GITHUB_SHA': 'a' * 40,
            'GITHUB_ISSUE_NUMBER': '',
            'GITHUB_ISSUE_STATE': 'open',
            'GITHUB_ISSUE_AUTHOR': '',
            'GITHUB_ISSUE_AUTHOR_ID': '',
            'GITHUB_ISSUE_BODY': '',
            'INPUT_OPERATION': 'start',
            'INPUT_CONFIRM': 'production',
        }
        env.update(overrides)
        return subprocess.run(['python3', str(AUTH)], text=True, capture_output=True, env=env)

    def test_owner_dispatch_allows_start(self):
        p = self.run_auth()
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertNotIn('duration_minutes', data)
        self.assertEqual((data['operation'], data['target'], data['ref']), ('start', 'production', 'main'))

    def test_dispatch_does_not_require_issue_state(self):
        p = self.run_auth(GITHUB_ISSUE_STATE='')
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_non_owner_and_non_owner_rerun_fail_closed(self):
        self.assertNotEqual(self.run_auth(GITHUB_ACTOR='collab', GITHUB_ACTOR_ID='42').returncode, 0)
        self.assertNotEqual(self.run_auth(GITHUB_TRIGGERING_ACTOR='collab').returncode, 0)

    def test_requires_protected_main_and_main_workflow_copy(self):
        self.assertNotEqual(self.run_auth(GITHUB_REF_PROTECTED='false').returncode, 0)
        self.assertNotEqual(self.run_auth(GITHUB_REF='refs/heads/feature').returncode, 0)
        self.assertNotEqual(self.run_auth(GITHUB_WORKFLOW_REF='azumag/docich/.github/workflows/paper-corner-operator.yml@refs/heads/feature').returncode, 0)

    def test_dispatch_requires_production_confirmation(self):
        self.assertNotEqual(self.run_auth(INPUT_CONFIRM='').returncode, 0)
        self.assertNotEqual(self.run_auth(INPUT_OPERATION='exec').returncode, 0)

    def test_owner_issue_bridge_accepts_only_exact_command_issue_and_json(self):
        body = json.dumps({'operation': 'start', 'confirm': 'production', 'nonce': 'test-1'})
        p = self.run_auth(
            GITHUB_EVENT_NAME='issues',
            GITHUB_EVENT_ACTION='edited',
            GITHUB_ISSUE_NUMBER='293',
            GITHUB_ISSUE_AUTHOR='azumag',
            GITHUB_ISSUE_AUTHOR_ID='9018513',
            GITHUB_ISSUE_BODY=body,
            INPUT_OPERATION='', INPUT_CONFIRM='',
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn('duration_minutes', json.loads(p.stdout))
        self.assertNotEqual(self.run_auth(
            GITHUB_EVENT_NAME='issues', GITHUB_EVENT_ACTION='edited', GITHUB_ISSUE_NUMBER='999',
            GITHUB_ISSUE_AUTHOR='azumag', GITHUB_ISSUE_AUTHOR_ID='9018513', GITHUB_ISSUE_BODY=body,
        ).returncode, 0)
        # The former duration field is no longer part of the command schema.
        bad = json.dumps({'operation': 'start', 'duration_minutes': 15, 'confirm': 'production', 'nonce': 'x'})
        self.assertNotEqual(self.run_auth(
            GITHUB_EVENT_NAME='issues', GITHUB_EVENT_ACTION='edited', GITHUB_ISSUE_NUMBER='293',
            GITHUB_ISSUE_AUTHOR='azumag', GITHUB_ISSUE_AUTHOR_ID='9018513', GITHUB_ISSUE_BODY=bad,
        ).returncode, 0)

    def test_closed_command_issue_is_rejected(self):
        body = json.dumps({'operation': 'start', 'confirm': 'production', 'nonce': 'closed'})
        p = self.run_auth(
            GITHUB_EVENT_NAME='issues',
            GITHUB_EVENT_ACTION='edited',
            GITHUB_ISSUE_NUMBER='293',
            GITHUB_ISSUE_STATE='closed',
            GITHUB_ISSUE_AUTHOR='azumag',
            GITHUB_ISSUE_AUTHOR_ID='9018513',
            GITHUB_ISSUE_BODY=body,
            INPUT_OPERATION='', INPUT_CONFIRM='',
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('not open', p.stderr)


class PaperCornerOperatorTests(unittest.TestCase):
    def test_recover_stale_start_only_when_canonical_is_back_at_previous_game(self):
        manager = mock.Mock()
        manager._read_state.return_value = {'status': 'starting', 'previous_game': 'sorengame'}
        manager._active_game.return_value = 'sorengame'
        with mock.patch.object(operator, 'ManualPaperCornerManager', return_value=manager), \
             mock.patch.object(operator.time, 'time', return_value=123.0):
            self.assertTrue(operator._recover_stale_manual_state(object()))
        saved = manager.save.call_args.args[0]
        self.assertEqual(saved['status'], 'completed')
        self.assertEqual(saved['completed_at'], 123.0)
        self.assertIn('stale manual start recovered', saved['detail'])

    def test_recover_refuses_active_or_ambiguous_manual_state(self):
        manager = mock.Mock()
        manager._read_state.return_value = {'status': 'active', 'previous_game': 'sorengame'}
        manager._active_game.return_value = PAPER_VIEW_NAME
        with mock.patch.object(operator, 'ManualPaperCornerManager', return_value=manager):
            with self.assertRaises(PaperCornerError):
                operator._recover_stale_manual_state(object())
        manager._active_game.return_value = 'other-game'
        with mock.patch.object(operator, 'ManualPaperCornerManager', return_value=manager):
            with self.assertRaises(PaperCornerError):
                operator._recover_stale_manual_state(object())
        manager.save.assert_not_called()

    def _reload_config(self):
        repo = Path(tempfile.mkdtemp(prefix='paper-reload-'))
        config = repo / 'config.toml'
        fake_g = SimpleNamespace(
            trading=SimpleNamespace(paper_worker_enabled=True),
            state_dir=repo / 'state',
            repo_root=repo,
            config_path=config,
        )
        return config, fake_g

    def test_reload_waits_for_old_worker_before_recreating_window(self):
        config, fake_g = self._reload_config()
        tm = ReloadFakeTmux((('@1', 123),))
        events = tm.events

        def wait(pids, **kwargs):
            events.append(('wait', tuple(pids)))

        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, 'descendant_pids', return_value=[456]), \
             mock.patch.object(operator, '_worker_process_running', return_value=False), \
             mock.patch.object(operator, '_wait_for_worker_processes', side_effect=wait):
            result = operator.reload_worker(config, tmux=tm, sleep=lambda _seconds: None)

        self.assertEqual(result, {'status': 'reloaded', 'worker': 'trading'})
        self.assertLess(events.index(('kill', '@1')), events.index(('wait', (123, 456))))
        create_index = next(index for index, event in enumerate(events)
                            if isinstance(event, tuple) and event[0] == 'create')
        self.assertLess(events.index(('wait', (123, 456))), create_index)
        create_event = events[create_index]
        self.assertEqual(create_event[1], 'trading')
        self.assertEqual(create_event[2][1:], ('--config', str(config), 'run', 'trading'))

    def test_reload_collapses_duplicate_trading_windows_by_stable_id(self):
        config, fake_g = self._reload_config()
        tm = ReloadFakeTmux((('@1', 123), ('@2', 234)))
        events = tm.events

        def wait(pids, **kwargs):
            events.append(('wait', tuple(pids)))

        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, 'descendant_pids', return_value=[456, 567]), \
             mock.patch.object(operator, '_worker_process_running', return_value=False), \
             mock.patch.object(operator, '_wait_for_worker_processes', side_effect=wait):
            result = operator.reload_worker(config, tmux=tm, sleep=lambda _seconds: None)

        self.assertEqual(result, {'status': 'reloaded', 'worker': 'trading'})
        self.assertLess(events.index(('kill', '@1')), events.index(('wait', (123, 234, 456, 567))))
        self.assertLess(events.index(('kill', '@2')), events.index(('wait', (123, 234, 456, 567))))
        create_index = next(index for index, event in enumerate(events)
                            if isinstance(event, tuple) and event[0] == 'create')
        self.assertLess(events.index(('wait', (123, 234, 456, 567))), create_index)

    def test_reload_does_not_create_when_an_old_window_id_survives(self):
        _config, fake_g = self._reload_config()
        tm = ReloadFakeTmux((('@1', 123),), remove_on_kill=False)
        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, 'descendant_pids', return_value=[]), \
             mock.patch.object(operator, '_worker_process_running', return_value=False):
            with self.assertRaisesRegex(PaperCornerError, 'stop state cannot be verified'):
                operator.reload_worker(fake_g.config_path, tmux=tm)
        self.assertEqual(tm.created_count, 0)

    def test_reload_does_not_create_duplicate_when_old_worker_does_not_stop(self):
        _config, fake_g = self._reload_config()
        tm = ReloadFakeTmux((('@1', 123),))
        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, 'descendant_pids', return_value=[]), \
             mock.patch.object(operator, '_worker_process_running', return_value=True), \
             mock.patch.object(operator, '_wait_for_worker_processes',
                               side_effect=PaperCornerError('previous PAPER trading worker did not stop')):
            with self.assertRaises(PaperCornerError):
                operator.reload_worker(fake_g.config_path, tmux=tm)
        self.assertIn(('kill', '@1'), tm.events)
        self.assertEqual(tm.created_count, 0)

    def test_reload_does_not_kill_when_stop_state_is_unverifiable(self):
        _config, fake_g = self._reload_config()
        tm = ReloadFakeTmux((('@1', 123),))
        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, 'descendant_pids', return_value=[]), \
             mock.patch.object(operator, '_worker_process_running',
                               side_effect=PaperCornerError('stop state cannot be verified')):
            with self.assertRaises(PaperCornerError):
                operator.reload_worker(fake_g.config_path, tmux=tm)
        self.assertEqual(tm.events, ['ensure'])

    def test_worker_stop_wait_uses_pidfd_and_fails_closed_when_unknown(self):
        calls = []
        clock_values = iter([0.0, 0.0])

        def running(_pid):
            calls.append('running')
            return len(calls) == 1

        sleeps = []
        with mock.patch.object(operator, 'pidfd_process_running', side_effect=running):
            operator._wait_for_worker_processes(
                [123], timeout_s=1.0,
                clock=lambda: next(clock_values, 0.0),
                sleep_fn=sleeps.append,
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [operator.WORKER_STOP_POLL_S])

        with mock.patch.object(operator, 'pidfd_process_running', return_value=None):
            with self.assertRaises(PaperCornerError):
                operator._wait_for_worker_processes([123], timeout_s=0.0, clock=lambda: 0.0, sleep_fn=lambda _s: None)

        clock_values = iter([0.0, 1.0])
        with mock.patch.object(operator, 'pidfd_process_running', return_value=True):
            with self.assertRaisesRegex(PaperCornerError, 'did not stop'):
                operator._wait_for_worker_processes(
                    [123], timeout_s=0.5,
                    clock=lambda: next(clock_values),
                    sleep_fn=lambda _s: None,
                )

    def test_prepare_failure_classifier_emits_only_fixed_categories(self):
        base = Path(tempfile.mkdtemp(prefix='paper-op-diag-'))
        fake_g = SimpleNamespace(state_dir=base)
        cases = {
            'chromium が見つかりません (PAPER HTML dashboard)': 'chromium_missing',
            'Xvfb が見つかりません': 'xvfb_missing',
            'ffplay が見つかりません': 'ffplay_missing',
            'xdotool が見つかりません': 'xdotool_missing',
            'PAPER HTML dashboard server が応答しません': 'dashboard_server_timeout',
            'program view の dashboard window を特定できません': 'dashboard_window',
            'session ownershipが一致しません': 'ownership_mismatch',
            'preflight timeout': 'deadline',
            'unexpected private path token=SUPERSECRET': 'other_prepare_failure',
        }
        for detail, expected in cases.items():
            with self.subTest(expected=expected):
                (base / 'game_switch.json').write_text(json.dumps({
                    'last_result': {
                        'error_code': 'prepare_failed',
                        'to_game': PAPER_VIEW_NAME,
                        'detail': detail,
                    }
                }), encoding='utf-8')
                category = operator._classify_prepare_failure(fake_g)
                self.assertEqual(category, expected)
                self.assertIn(category, operator.DIAG_EXIT_CODES)
                self.assertNotIn('SUPERSECRET', category)

    def test_prepare_failure_classifier_rejects_unrelated_or_unreadable_state(self):
        base = Path(tempfile.mkdtemp(prefix='paper-op-diag-'))
        fake_g = SimpleNamespace(state_dir=base)
        self.assertEqual(operator._classify_prepare_failure(fake_g), 'state_unreadable')
        (base / 'game_switch.json').write_text(json.dumps({
            'last_result': {'error_code': 'start_failed', 'to_game': PAPER_VIEW_NAME, 'detail': 'boom'}
        }), encoding='utf-8')
        self.assertEqual(operator._classify_prepare_failure(fake_g), 'not_prepare_failure')

    def test_launcher_uses_fixed_argv_private_log_and_detached_session(self):
        base = Path(tempfile.mkdtemp(prefix='paper-op-'))
        state = base / 'state'
        repo = base / 'repo'
        state.mkdir(); repo.mkdir()
        config = repo / 'config.toml'; config.write_text('x')
        fake_g = SimpleNamespace(state_dir=state, repo_root=repo, config_path=config)
        proc = mock.Mock(pid=1234)
        proc.poll.return_value = None
        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, '_recover_stale_manual_state', return_value=False), \
             mock.patch.object(operator.subprocess, 'Popen', return_value=proc) as popen, \
             mock.patch.object(operator.time, 'sleep'):
            result = operator.launch(config)
        self.assertNotIn('duration_minutes', result)
        self.assertFalse(result['recovered_stale_state'])
        argv = popen.call_args.args[0]
        self.assertEqual(argv[1:3], ['-m', 'docich.paper_corner_manual'])
        self.assertEqual(argv[-1], 'start')
        self.assertEqual(argv[-3:-1], ['--config', str(config)])
        self.assertTrue(popen.call_args.kwargs['start_new_session'])
        logs = list((state / 'logs').glob('paper-manual-*.log'))
        self.assertEqual(len(logs), 1)
        self.assertEqual(stat.S_IMODE(logs[0].stat().st_mode), 0o600)

    def test_launcher_rejects_early_exit(self):
        base = Path(tempfile.mkdtemp(prefix='paper-op-'))
        state = base / 'state'; repo = base / 'repo'
        state.mkdir(); repo.mkdir()
        config = repo / 'config.toml'; config.write_text('x')
        fake_g = SimpleNamespace(state_dir=state, repo_root=repo, config_path=config)
        proc = mock.Mock(pid=1234)
        proc.poll.return_value = 0
        with mock.patch.object(operator, 'load_global', return_value=fake_g), \
             mock.patch.object(operator, '_recover_stale_manual_state', return_value=False), \
             mock.patch.object(operator.subprocess, 'Popen', return_value=proc), \
             mock.patch.object(operator.time, 'sleep'):
            with self.assertRaises(PaperCornerError):
                operator.launch(config)
        logs = list((state / 'logs').glob('paper-manual-*.log'))
        self.assertEqual(len(logs), 1)
        self.assertEqual(stat.S_IMODE(logs[0].stat().st_mode), 0o600)


class PaperCornerWorkflowPolicyTests(unittest.TestCase):
    def test_workflow_is_owner_only_fixed_operation(self):
        text = WF.read_text(encoding='utf-8')
        self.assertIn('github.actor_id == 9018513', text)
        self.assertIn("github.triggering_actor == 'azumag'", text)
        self.assertIn('github.ref_protected == true', text)
        self.assertIn('github.event.issue.number == 293', text)
        self.assertIn("github.event.issue.state == 'open'", text)
        self.assertIn('GITHUB_ISSUE_STATE: ${{ github.event.issue.state }}', text)
        self.assertIn('environment: vm-operations', text)
        self.assertIn('persist-credentials: false', text)
        self.assertIn('submodules: false', text)
        self.assertIn('StrictHostKeyChecking=yes', text)
        self.assertIn('ForwardAgent=no', text)
        self.assertIn('ClearAllForwardings=yes', text)
        self.assertIn('bin/docich-paper-corner-operator', text)
        self.assertIn('cd /home/ubuntu/docich', text)
        self.assertIn('/home/ubuntu/docich/bin/docich-paper-corner-operator', text)
        self.assertIn('/home/ubuntu/docich/config/docich.soren-live.toml', text)
        self.assertIn('id: start', text)
        self.assertIn('continue-on-error: true', text)
        self.assertIn('--diagnose-only', text)
        self.assertIn('PAPER start failed:', text)
        self.assertNotIn("printf 'bash bin/docich-paper-corner-operator", text)
        self.assertNotIn('pull_request_target:', text)
        self.assertNotIn('inputs.command', text)
        self.assertNotIn('event.comment.body', text)
        self.assertNotIn('last_result.detail', text)

    def test_public_repo_generic_arbitrary_exec_stays_disabled(self):
        text = GENERIC_AUTH.read_text(encoding='utf-8')
        self.assertIn("repo_private == 'false' and op == 'exec'", text)
        self.assertIn('arbitrary VM exec is disabled when the repository is public', text)


if __name__ == '__main__':
    unittest.main()
