"""Recurring bot failures file one issue through the monthly-audit pipeline.

The bot is a stateless process per observation, so the counter lives in
``hanjuku_faults.json`` beside the other runtime evidence. The issue itself
reuses ``month_audit.record_incident`` + ``spawn_issue_filer``: fingerprint
dedupe, comment cooldown, secret scan and the ``auto-generated`` label stay in
one place (bot's existing implementation; docich#5421).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from docich.hanjuku import fault_issue, month_audit as audit


def runtime(tmp_path):
    directory = tmp_path / 'runtimes' / 'g1-abcd1234'
    directory.mkdir(parents=True)
    return directory


def spawns(monkeypatch):
    calls = []
    monkeypatch.setattr(fault_issue.month_audit, 'spawn_issue_filer',
                        lambda path, record: calls.append(record) or True)
    return calls


def test_the_same_exception_is_counted_until_it_recurs(tmp_path, monkeypatch):
    calls = spawns(monkeypatch)
    rt = runtime(tmp_path)
    results = [fault_issue.note_fault(
        rt, signature='TypeError@navigation.py:642:_y_jump_step',
        detail="TypeError('cannot unpack non-iterable NoneType object')",
        chapter=4, now=1000 + index) for index in range(3)]
    assert [row['status'] for row in results] == ['counted', 'counted', 'reported']
    incidents = audit.load_incidents(rt)
    assert len(incidents) == 1
    record = incidents[0]
    assert record['kind'] == 'brain_error'
    assert record['auto_file'] is True
    assert record['confidence'] == 'high'
    assert record['signature'].endswith('_y_jump_step')
    assert record['fault']['count'] == 3
    assert calls == [record]
    assert 'brain例外' in audit._issue_title(record)
    assert '### brain例外' in audit.render(record)


def test_a_fourth_occurrence_does_not_file_a_second_issue(tmp_path, monkeypatch):
    spawns(monkeypatch)
    rt = runtime(tmp_path)
    for index in range(4):
        result = fault_issue.note_fault(rt, signature='ValueError@recall.py:1:f',
                                        now=1000 + index)
    assert result['status'] == 'counted'
    assert len(audit.load_incidents(rt)) == 1


def test_the_same_signature_after_the_cooldown_files_a_comment_episode(tmp_path, monkeypatch):
    spawns(monkeypatch)
    rt = runtime(tmp_path)
    for index in range(3):
        fault_issue.note_fault(rt, signature='TypeError@navigation.py:642:_y_jump_step',
                               now=1000 + index)
    later = int(1000 + fault_issue.FAULT_COOLDOWN_SECONDS + 100)
    results = [fault_issue.note_fault(
        rt, signature='TypeError@navigation.py:642:_y_jump_step',
        now=later + index, window=fault_issue.FAULT_WINDOW_SECONDS * 100)
        for index in range(3)]
    assert results[0]['status'] == 'reported'
    assert results[-1]['status'] == 'counted'     # cooldown restarted
    incidents = audit.load_incidents(rt)
    assert len(incidents) == 2
    assert incidents[0]['fingerprint'] == incidents[1]['fingerprint']
    assert incidents[0]['incident_id'] != incidents[1]['incident_id']


def test_occurrences_outside_the_window_start_a_new_episode(tmp_path, monkeypatch):
    calls = spawns(monkeypatch)
    rt = runtime(tmp_path)
    for index in range(3):
        fault_issue.note_fault(rt, signature='TypeError@a.py:1:f',
                               now=1000 + index)
    assert len(calls) == 1
    # far apart: the count restarts, so one later failure is not a recurrence
    result = fault_issue.note_fault(
        rt, signature='TypeError@a.py:1:f',
        now=1000 + fault_issue.FAULT_WINDOW_SECONDS + 10)
    assert result['status'] == 'counted'
    assert result['count'] == 1
    assert len(calls) == 1


def test_recurring_recall_yjump_failures_are_reported(tmp_path, monkeypatch):
    calls = spawns(monkeypatch)
    rt = runtime(tmp_path)
    record = {'decision': 'y_jump_failed', 'chart_step': 'RECALL',
              'resulting_event': 'cursor_stationary', 'target': 'ボス',
              'reason': '移動入力後も検出カーソルが動かない'}
    for index in range(3):
        fault_issue.note_decision_faults(rt, [record], chapter=4,
                                         month='8-1', now=2000 + index)
    incidents = audit.load_incidents(rt)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['kind'] == 'y_jump_stall'
    assert incident['fault']['signature'] == 'y_jump_failed:RECALL:cursor_stationary'
    assert '帰還Yジャンプ' in audit._issue_title(incident)
    assert calls == [incident]


def test_a_sortie_yjump_failure_is_not_mistaken_for_the_recall(tmp_path, monkeypatch):
    calls = spawns(monkeypatch)
    rt = runtime(tmp_path)
    record = {'decision': 'y_jump_failed', 'chart_step': '4-B2',
              'resulting_event': 'cursor_stationary'}
    for index in range(3):
        fault_issue.note_decision_faults(rt, [record], chapter=4, now=3000 + index)
    assert calls == []
    assert audit.load_incidents(rt) == []


def test_the_counter_file_is_bounded_and_malformed_state_is_tolerated(tmp_path):
    rt = runtime(tmp_path)
    for index in range(fault_issue.FAULT_ENTRIES + 8):
        fault_issue.note_fault(rt, signature=f'TypeError@a.py:{index}:f',
                               now=1000 + index)
    saved = json.loads((rt / fault_issue.FAULTS_FILE).read_text(encoding='utf-8'))
    assert len(saved['entries']) <= fault_issue.FAULT_ENTRIES
    (rt / fault_issue.FAULTS_FILE).write_text('{not json', encoding='utf-8')
    result = fault_issue.note_fault(rt, signature='TypeError@a.py:1:f', now=4000)
    assert result['status'] == 'counted'
    assert result['count'] == 1


def test_oversized_counter_state_is_rejected_after_a_bounded_read(tmp_path):
    rt = runtime(tmp_path)
    path = rt / fault_issue.FAULTS_FILE
    path.write_bytes(
        b'{"schema":1,"entries":{}}'
        + b" " * (fault_issue.FAULTS_READ_LIMIT + 1)
    )
    result = fault_issue.note_fault(
        rt, signature="TypeError@a.py:1:f", now=9000
    )
    assert result["status"] == "counted"
    assert result["count"] == 1
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["entries"]["TypeError@a.py:1:f"]["count"] == 1
    assert path.stat().st_size < fault_issue.FAULTS_READ_LIMIT


def test_exception_signature_uses_fallback_without_traceback():
    exc = TypeError("unraised")
    signature = fault_issue.exception_signature(exc, "fallback.py:12:handler")
    assert signature == "TypeError@fallback.py:12:handler"


def test_exception_signature_names_the_class_and_innermost_frame():
    try:
        raise TypeError('cannot unpack non-iterable NoneType object')
    except TypeError as exc:
        signature = fault_issue.exception_signature(exc, 'fallback')
    assert signature.startswith('TypeError@test_hanjuku_fault_issue.py:')
    assert signature.endswith('test_exception_signature_names_the_class_and_innermost_frame')


class FakeGh:
    def __init__(self):
        self.calls = []
        self.body = None

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ['auth', 'status']:
            return 0, '', ''
        if args[:2] == ['issue', 'list']:
            return 0, json.dumps([]), ''
        if args[:2] == ['issue', 'create']:
            index = args.index('--body-file')
            self.body = Path(args[index + 1]).read_text(encoding='utf-8')
            return 0, 'https://github.com/azumag/docich/issues/1', ''
        return 1, '', 'unexpected'


def test_the_existing_filer_creates_the_issue_with_labels(tmp_path, monkeypatch):
    spawns(monkeypatch)
    rt = runtime(tmp_path)
    for index in range(3):
        fault_issue.note_fault(rt, signature='TypeError@navigation.py:642:_y_jump_step',
                               chapter=4, now=5000 + index)
    gh = FakeGh()
    result = audit.file_issue(rt, gh=gh, scanner=lambda path: True,
                              now=time.time())
    assert result['status'] == 'created'
    create = [call for call in gh.calls if call[:2] == ['issue', 'create']][0]
    assert '--label' in create and 'auto-generated' in create
    title = create[create.index('--title') + 1]
    assert 'brain例外で入力停止が再発' in title
    assert '<!-- hanjuku-month-audit fingerprint=' in gh.body
    assert '### brain例外' in gh.body


def test_merchant_cards_unbought_is_reported_on_the_first_month(tmp_path, monkeypatch):
    calls = spawns(monkeypatch)
    rt = runtime(tmp_path)
    record = {'decision': 'merchant_cards_unbought', 'month': '1-5',
              'deviation_reason': 'unknown_stock',
              'observed_metric': {'gold': 1200, 'merchant_spendable_start': 1100,
                                  'lineup_state': 'unknown',
                                  'bargain_skip_reason': 'unknown_stock'}}
    fault_issue.note_decision_faults(rt, [record], chapter=1, month='1-5', now=7000)
    incidents = audit.load_incidents(rt)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['kind'] == fault_issue.KIND_MERCHANT_CARDS_UNBOUGHT
    assert incident['fault']['count'] == 1
    assert '資金十分なのに月の切り札購入なし' in audit._issue_title(incident)
    rendered = audit.render(incident)
    assert '月の切り札未購入' in rendered
    assert '不明状態自体を直すべき欠陥なので起票を阻害しない' in rendered
    assert calls == [incident]
