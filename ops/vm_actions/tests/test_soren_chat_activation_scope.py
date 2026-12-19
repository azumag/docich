import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    'chat_activation_scope', ROOT / 'ops/vm_actions/soren_chat_activation_scope.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
OLD, NEW = 'a' * 40, 'b' * 40
C1, C2 = 'c' * 40, 'd' * 40


def comparison(paths, commits=None):
    commits = [{'sha': NEW}] if commits is None else commits
    return dict(base_commit={'sha': OLD}, merge_base_commit={'sha': OLD},
                commits=commits, total_commits=len(commits), status='ahead', ahead_by=len(commits), behind_by=0,
                files=[{'filename': p, 'status': 'modified'} for p in paths])


def detail(sha, entries):
    return {'sha': sha, 'files': entries}


def entry(path, status='modified'):
    return {'filename': path, 'status': status}


def test_chat_runtime_path_classification_is_fixed_and_excludes_tests_docs():
    assert module.is_chat_runtime_path('twitch_chat_daemon.sh')
    assert module.is_chat_runtime_path('lib/comment_viewer_memory.py')
    assert module.is_chat_runtime_path('prompts/comment_response.md')
    assert module.is_chat_runtime_path('workers/kick_worker.sh')
    assert not module.is_chat_runtime_path('tests/test_twitch_chat_daemon_authz.sh')
    assert not module.is_chat_runtime_path('docs/chat.md')
    assert not module.is_chat_runtime_path('../twitch_chat.sh')


def test_applied_restart_only_for_chat_runtime_or_unknown_comparison():
    assert module.classify_applied(comparison(['twitch_chat_daemon.sh']), OLD, NEW) == 'restart'
    assert module.classify_applied(comparison(['README.md']), OLD, NEW) == 'skip'
    bad = comparison(['README.md'])
    bad['commits'] = [{'sha': OLD}]
    assert module.classify_applied(bad, OLD, NEW) == 'restart'

    truncated = comparison(['README.md'])
    truncated['files'] = [entry('README.md')] * 300
    assert module.classify_applied(truncated, OLD, NEW) == 'restart'
