"""Contract for the ``workflow-lint`` gate in ``ci.yml``.

#5997 merged a ``vm-operations.yml`` whose ``if:`` expression had one paren
too many: the file was valid YAML, so no check caught it, and the push deploy
on main stalled until #6002. ``yaml.safe_load`` cannot see expression errors,
so this gate runs actionlint — which validates workflow syntax and ``${{ }}``
expressions — over every file in ``.github/workflows`` and feeds the result
into ``ci-required``.
"""
from __future__ import annotations

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/ci.yml'


def _job() -> str:
    text = WORKFLOW.read_text()
    assert '\n  workflow-lint:\n' in text
    return text.split('\n  workflow-lint:\n', 1)[1].split('\n  test-scope:', 1)[0]


def _gate() -> str:
    text = WORKFLOW.read_text().split('  ci-required:\n', 1)[1]
    return text


def test_the_job_lints_every_workflow_file_not_only_changed_ones():
    job = _job()
    # Includes and reusable-workflow references break across files, so the
    # file list must cover the whole directory rather than a diff.
    assert '.github/workflows/*.yml' in job
    assert '.github/workflows/*.yaml' in job
    assert 'actionlint' in job


def test_the_actionlint_download_is_version_and_checksum_pinned():
    job = _job()
    version = re.search(r'ACTIONLINT_VERSION: \'([0-9.]+)\'', job)
    digest = re.search(r'ACTIONLINT_SHA256: \'([0-9a-f]{64})\'', job)
    assert version, 'ACTIONLINT_VERSION must be pinned'
    assert digest, 'ACTIONLINT_SHA256 must pin the linux_amd64 tarball'
    assert f'actionlint_{version.group(1)}_linux_amd64.tar.gz' in job
    assert 'sha256sum -c -' in job


def test_the_job_has_no_skip_condition():
    job = _job()
    # The job must run on every pull request, including workflow-only changes
    # that test-scope would mark suite=none.
    assert '\n    if:' not in job
    assert 'needs:' not in job


def test_ci_required_requires_the_lint_result():
    gate = _gate()
    assert 'workflow-lint' in gate.split('needs:', 1)[1].split('\n', 1)[0]
    assert 'LINT_RESULT: ${{ needs.workflow-lint.result }}' in gate
    assert '"$LINT_RESULT" = success' in gate


def test_the_lint_step_expands_both_yaml_extensions():
    # *.yaml must be in the glob even though the repository currently ships
    # only *.yml: a future .yaml workflow must not escape the gate.
    job = _job()
    assert 'files=(.github/workflows/*.yml .github/workflows/*.yaml)' in job
    assert '"${files[@]}"' in job
    assert 'shopt -s nullglob' in job
