"""Owner 2026-12-23: クリア後は半熟のIssueを発行しない。設定で入れ直せる。"""
import json
from unittest import mock

from docich import hanjuku_finale, corner_issue_setting as maintenance
from docich.hanjuku import month_audit

RECORD = {'auto_file': True, 'incident_id': 'abc', 'kind': 'progress_stall'}


def runtime(tmp_path):
    path = tmp_path / 'runtimes' / 'g9-abcdef01'
    path.mkdir(parents=True)
    return path


def spawned(path, monkeypatch):
    monkeypatch.delenv('DOCICH_DISABLE_ISSUE_FILER', raising=False)
    with mock.patch.object(month_audit.subprocess, 'Popen') as popen:
        month_audit.spawn_issue_filer(path, RECORD)
    return popen.called


def test_issues_are_filed_until_turned_off_and_again_after_on(tmp_path, monkeypatch, capsys):
    path = runtime(tmp_path)
    assert spawned(path, monkeypatch)
    assert maintenance.main(['--state-dir', str(tmp_path), 'issues', 'off']) == 0
    assert not spawned(path, monkeypatch)
    gh = mock.Mock(side_effect=AssertionError('gh must not run'))
    assert month_audit.file_issue(path, gh=gh) == {'status': 'disabled'}
    assert maintenance.main(['--state-dir', str(tmp_path), 'issues', 'on']) == 0
    assert spawned(path, monkeypatch)
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['issues_enabled'] == {
        'hanjuku-hero': True, 'hanjuku-speedrun': True}


def test_the_soren_audit_is_not_held_back(tmp_path, monkeypatch):
    maintenance.set_issues(tmp_path, False)
    audit_dir = tmp_path / 'tmp' / 'deadline-audit'
    audit_dir.mkdir(parents=True)
    assert spawned(audit_dir, monkeypatch)


def test_the_clear_turns_issues_off_once_and_keeps_an_operator_choice(tmp_path):
    path = runtime(tmp_path)
    identity = {'game': 'hanjuku-hero', 'runtime_id': path.name,
                'generation': 9, 'lease_id': 'lease'}
    hanjuku_finale.record_clear(path, identity, 'a' * 64)
    assert maintenance.issues_enabled(tmp_path) is False
    maintenance.set_issues(tmp_path, True)
    maintenance.after_clear(path, 'hanjuku-hero')
    assert maintenance.issues_enabled(tmp_path) is True


def test_the_speedrun_has_its_own_setting(tmp_path):
    path = runtime(tmp_path)
    maintenance.after_clear(path, 'hanjuku-speedrun')
    assert not (tmp_path / maintenance.FILE).exists()
    maintenance.after_clear(path, 'hanjuku-hero')
    assert maintenance.runtime_issues_enabled(path, 'hanjuku-speedrun')
    maintenance.set_issues(tmp_path, False, 'hanjuku-speedrun')
    maintenance.set_issues(tmp_path, True, 'hanjuku-hero')
    assert not maintenance.runtime_issues_enabled(path, 'hanjuku-speedrun')
    assert maintenance.runtime_issues_enabled(path, 'hanjuku-hero')


def test_a_broken_setting_file_keeps_filing(tmp_path):
    (tmp_path / maintenance.FILE).write_text('{')
    assert maintenance.issues_enabled(tmp_path) is True


def test_speedrun_issue_titles_are_told_apart():
    title = '[半熟英雄] 画面停滞でコーナー停止: ch3'
    assert maintenance.issue_title_for('hanjuku-hero', title) == title
    assert maintenance.issue_title_for('hanjuku-speedrun', title) == (
        '[半熟英雄スピードラン] 画面停滞でコーナー停止: ch3')
