import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('restart_scope', ROOT / 'ops/vm_actions/soren_restart_scope.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
OLD, NEW = 'a' * 40, 'b' * 40


def comparison(paths):
    return dict(base_commit={'sha': OLD}, merge_base_commit={'sha': OLD},
                commits=[{'sha': NEW}], status='ahead', ahead_by=1, behind_by=0,
                files=[{'filename': p, 'status': 'modified'} for p in paths])


def test_only_exact_bgm_files_skip_shared_radio_restart():
    assert module.classify(comparison(['bgm_worker.sh', 'tests/test_bgm_worker.py']), OLD, NEW) == 'bgm-only'
    assert module.classify(comparison(['bgm_worker.sh', 'core/config.sh']), OLD, NEW) == 'other'
    assert module.classify(comparison(['workers/radio_worker.sh']), OLD, NEW) == 'other'


def test_truncated_or_renamed_file_lists_cannot_skip():
    assert module.classify(comparison(['bgm_worker.sh'] * 300), OLD, NEW) == 'other'
    data = comparison(['bgm_worker.sh'])
    data['files'][0]['previous_filename'] = 'core/config.sh'
    assert module.classify(data, OLD, NEW) == 'other'


@pytest.mark.parametrize('field,value', [
    ('files', []),
    ('base_commit', {'sha': NEW}),
    ('commits', [{'sha': OLD}]),
    # docich#6106: an unreadable or unexpected status must fail, not silently
    # become a restart.
    ('status', None),
    ('status', 'bogus'),
    ('behind_by', 'x'),
    ('ahead_by', True),
    ('commits', 'nope'),
    ('base_commit', None),
    ('base_commit', 'a' * 40),
    ('files', ['bgm_worker.sh']),
])
def test_unverified_comparisons_fail_before_any_restart(field, value):
    data = comparison(['bgm_worker.sh'])
    data[field] = value
    with pytest.raises(ValueError):
        module.classify(data, OLD, NEW)


def test_a_diverged_answer_with_a_mismatched_head_is_rejected():
    # The file list of a comparison that does not end at ``after`` belongs to
    # some other diff, so it can never justify a restart decision.
    data = comparison(['bgm_worker.sh'])
    data['status'] = 'diverged'
    data['ahead_by'] = 6
    data['behind_by'] = 2
    data['commits'] = [{'sha': OLD}]
    with pytest.raises(ValueError):
        module.classify(data, OLD, NEW)


def test_a_gitlink_jump_off_main_history_forces_a_restart():
    # docich#6099: a recorded gitlink can point at a PR-branch commit that
    # a squash merge kept out of main, so the jump reads as diverged. The
    # file scope is then unknowable, and the safe answer is a restart
    # (never a skip), not a failed deploy.
    diverged = comparison(['bgm_worker.sh', 'tests/test_bgm_worker.py'])
    diverged.update(status='diverged', ahead_by=6, behind_by=2)
    assert module.classify(diverged, OLD, NEW) == 'other'

    shifted = comparison(['bgm_worker.sh', 'tests/test_bgm_worker.py'])
    shifted['behind_by'] = 1
    assert module.classify(shifted, OLD, NEW) == 'other'


def test_an_ahead_answer_without_ahead_commits_is_rejected():
    # docich#6127: status 'ahead' with ahead_by == 0 is an inconsistent
    # answer and must fail rather than classify.
    data = comparison(['bgm_worker.sh'])
    data['ahead_by'] = 0
    with pytest.raises(ValueError):
        module.classify(data, OLD, NEW)


def test_a_rollback_answer_forces_a_restart():
    # A behind-only comparison carries no commits of its own. For a
    # rollback the merge base is the rolled-back head, so it must equal
    # ``after`` (docich#6127).
    data = comparison([])
    data.update(status='behind', ahead_by=0, behind_by=3, commits=[],
                merge_base_commit={'sha': NEW})
    assert module.classify(data, OLD, NEW) == 'other'


@pytest.mark.parametrize('merge_base', [
    {'sha': OLD},
    {'sha': 'c' * 40},
    None,
    'not-a-dict',
])
def test_a_behind_answer_with_an_unverified_merge_base_is_rejected(merge_base):
    # docich#6127: a behind answer whose merge_base_commit does not match
    # ``after`` is not a verified rollback and must fail.
    data = comparison([])
    data.update(status='behind', ahead_by=0, behind_by=3, commits=[],
                merge_base_commit=merge_base)
    with pytest.raises(ValueError):
        module.classify(data, OLD, NEW)


def test_a_behind_answer_with_ahead_commits_is_rejected():
    data = comparison(['bgm_worker.sh'])
    data.update(status='behind', ahead_by=2, behind_by=3, commits=[],
                merge_base_commit={'sha': NEW})
    with pytest.raises(ValueError):
        module.classify(data, OLD, NEW)
