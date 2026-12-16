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


def test_deferred_restart_for_independent_chat_commit_without_protected_cochange():
    data = comparison(['twitch_chat_daemon.sh', 'tests/test_twitch_chat_daemon_authz.sh'],
                      commits=[{'sha': C1}, {'sha': NEW}])
    details = {
        C1: detail(C1, [entry('README.md')]),
        NEW: detail(NEW, [entry('twitch_chat_daemon.sh'), entry('tests/test_twitch_chat_daemon_authz.sh')]),
    }
    assert module.classify_deferred(data, details, OLD, NEW) == 'restart'


def test_deferred_skips_non_eval_chat_path_held_by_protected_cochange():
    data = comparison(['twitch_chat_daemon.sh', 'core/config.sh'])
    details = {NEW: detail(NEW, [entry('twitch_chat_daemon.sh'), entry('core/config.sh')])}
    assert module.classify_deferred(data, details, OLD, NEW) == 'skip'


def test_deferred_cochange_hold_survives_a_later_independent_commit():
    data = comparison(['twitch_chat_daemon.sh'], commits=[{'sha': C1}, {'sha': NEW}])
    details = {
        C1: detail(C1, [entry('twitch_chat_daemon.sh'), entry('core/config.sh')]),
        NEW: detail(NEW, [entry('twitch_chat_daemon.sh')]),
    }
    assert module.classify_deferred(data, details, OLD, NEW) == 'skip'


def test_deferred_allows_eval_sourced_comment_despite_protected_cochange():
    data = comparison(['broadcast/comment.sh', 'core/config.sh'])
    details = {NEW: detail(NEW, [entry('broadcast/comment.sh'), entry('core/config.sh')])}
    assert module.classify_deferred(data, details, OLD, NEW) == 'restart'


def test_deferred_holds_removed_eval_sourced_comment_with_protected_cochange():
    data = comparison(['broadcast/comment.sh', 'core/config.sh'])
    details = {NEW: detail(NEW, [entry('broadcast/comment.sh', 'removed'), entry('core/config.sh')])}
    assert module.classify_deferred(data, details, OLD, NEW) == 'skip'


def test_deferred_never_treats_protected_shared_runtime_as_projected():
    data = comparison(['core/config.sh'])
    details = {NEW: detail(NEW, [entry('core/config.sh')])}
    assert module.classify_deferred(data, details, OLD, NEW) == 'skip'


@pytest.mark.parametrize('mutate', [
    lambda data, details: details.pop(NEW),
    lambda data, details: details[NEW].update(sha=C1),
    lambda data, details: details[NEW].update(files=[]),
    lambda data, details: details[NEW].update(files=[entry('x')] * 300),
])
def test_deferred_unverified_detail_is_unknown_not_restart(mutate):
    data = comparison(['twitch_chat_daemon.sh'])
    details = {NEW: detail(NEW, [entry('twitch_chat_daemon.sh')])}
    mutate(data, details)
    assert module.classify_deferred(data, details, OLD, NEW) == 'unknown'


def test_deferred_diverged_or_too_many_commits_is_not_proof():
    data = comparison(['twitch_chat_daemon.sh'])
    data.update(status='diverged', ahead_by=2, behind_by=1)
    details = {NEW: detail(NEW, [entry('twitch_chat_daemon.sh')])}
    assert module.classify_deferred(data, details, OLD, NEW) == 'skip'

    many = [{'sha': f'{i:040x}'} for i in range(50)] + [{'sha': NEW}]
    data = comparison(['twitch_chat_daemon.sh'], commits=many)
    details = {item['sha']: detail(item['sha'], [entry('twitch_chat_daemon.sh')]) for item in many}
    assert module.classify_deferred(data, details, OLD, NEW) == 'skip'
