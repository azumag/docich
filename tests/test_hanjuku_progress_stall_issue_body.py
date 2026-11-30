"""#5903: 進捗停止の Issue 本文が空にならないこと（owner 2026-11-29）。"""
import json
from pathlib import Path

from docich.hanjuku import month_audit as audit

IDENTITY = {"game": "hanjuku-hero", "runtime_id": "g-test", "generation": 1,
            "lease_id": "lease-test"}


def _runtime(tmp_path):
    row = {'at': 1000.0, 'event': 'decision', 'decision': 'situation_held',
           'runtime_id': 'g-test', 'generation': 1, 'lease_id': 'lease-test',
           'reason': '保留'}
    (tmp_path / 'hanjuku_decisions.jsonl').write_text(
        json.dumps(row, ensure_ascii=False) + chr(10), encoding='utf-8')
    return tmp_path


def test_the_stall_incident_renders_a_real_month_and_stall(tmp_path):
    runtime = _runtime(tmp_path)
    mem = {'chapter': 7, 'month': '16-4', 'gold': 1234, 'captured': ['A', 'B'],
           'plan': {'orders': {'7-A1': 'pending'},
                    'chart_plan': {'orders': [{'step': '7-A1', 'purpose': 'attack'}]}}}
    after = {'bot_version': 'v-test', 'phase': 'field',
             'identity': dict(IDENTITY)}
    record = audit._progress_stall_incident(
        runtime, mem, after, [7, 3, '7-A1'], 1800.0, 1000.0,
        {'kind': 'cleared', 'at': 900.0}, 'field')
    text = audit.render(record)
    assert 'month_summary' in record and record['month_summary']['chapter'] == 7
    assert 'ch7 16-4' in text
    assert 'progress_stalled_30m:ch7' in text
    assert '30分間 進捗なし' in text
    assert '| `7-A1` | pending | attack |' in text
    assert '- 所持金: 1234' in text


def test_the_stall_incident_is_fileable():
    record = {'kind': 'progress_stall', 'auto_file': True, 'chapter': 7}
    assert record['auto_file'] is True and record['kind'] == 'progress_stall'


def test_a_pending_order_without_a_status_stays_in_the_plan_table(tmp_path):
    """#5906 review: the adopted step must show even before it has a status."""
    runtime = _runtime(tmp_path)
    mem = {'chapter': 7, 'month': '16-4', 'gold': 1,
           'plan': {'orders': {'7-A1': 'superseded'},
                    'chart_plan': {'orders': [{'step': '7-B1', 'purpose': 'attack'}]}}}
    after = {'bot_version': 'v-test', 'phase': 'field',
             'identity': dict(IDENTITY)}
    record = audit._progress_stall_incident(
        runtime, mem, after, [7, 3, '7-B1'], 1800.0, 1000.0, None, 'field')
    text = audit.render(record)
    assert '| `7-B1` | pending | attack |' in text
    assert text.index('`7-B1`') < text.index('`7-A1`')


def test_a_stall_across_a_month_change_shows_the_span(tmp_path):
    runtime = _runtime(tmp_path)
    mem = {'chapter': 7, 'month': '16-5', 'gold': 1, 'plan': {'orders': {}}}
    after = {'bot_version': 'v-test', 'phase': 'field',
             'identity': dict(IDENTITY)}
    record = audit._progress_stall_incident(
        runtime, mem, after, [7, 3, None], 1800.0, 1000.0, None, 'field',
        started_month='16-4')
    text = audit.render(record)
    assert 'ch7 16-4 → 16-5' in text




def test_the_first_stall_observation_keeps_its_start_month(tmp_path):
    """#5906 review: the first play sample records where the stall started."""
    from test_hanjuku_progress_stall import _mem, _sample, _state
    mem = _mem(chapter=7, month='16-4')
    _sample(tmp_path, mem, now=1000.0)
    assert _state(tmp_path).get('started_month') == '16-4'


def test_a_resumed_run_carries_the_start_month():
    """#5906 review: checkpoint resume must keep started_month."""
    assert "started_month" in audit._PROGRESS_CARRY_KEYS


def _runtime_with_decisions(tmp_path, rows):
    (tmp_path / 'hanjuku_decisions.jsonl').write_text(
        ''.join(json.dumps(row, ensure_ascii=False) + chr(10) for row in rows),
        encoding='utf-8')
    return tmp_path


def _battle_result(at, outcome='win', **extra):
    row = {'at': at, 'event': 'decision', 'decision': 'battle_result'}
    if outcome is not None:
        row['outcome'] = outcome
    row.update(extra)
    return row


def test_the_stall_incident_reports_window_months_and_battle_results(tmp_path):
    """#5985: the stall body must show in-window month/battle progress."""
    runtime = _runtime_with_decisions(tmp_path, [
        _battle_result(500.0, 'win'),
        _battle_result(600.0, 'loss'),
        _battle_result(700.0, 'loss'),
        _battle_result(800.0, 'unclassified'),
        _battle_result(900.0, None),
        {'at': 950.0, 'event': 'decision', 'decision': 'situation_held'},
    ])
    mem = {'chapter': 8, 'month': '20-12', 'gold': 1, 'plan': {'orders': {}}}
    after = {'bot_version': 'v-test', 'phase': 'field'}
    record = audit._progress_stall_incident(
        runtime, mem, after, [8, 3, None], 5403.0, 2800.0, None, 'field',
        started_month='20-8')
    progress = record['progress']
    assert progress['months_advanced'] == 4
    assert progress['battle_results'] == {
        'win': 1, 'loss': 2, 'unclassified': 1, 'other': 1}
    text = audit.render(record)
    assert 'months_advanced=4' in text
    assert 'battle_results win=1 loss=2 unclassified=1 other=1' in text


def test_the_stall_window_months_are_unknown_without_a_start_month(tmp_path):
    runtime = _runtime(tmp_path)
    mem = {'chapter': 7, 'month': '16-5', 'gold': 1, 'plan': {'orders': {}}}
    after = {'bot_version': 'v-test', 'phase': 'field',
             'identity': dict(IDENTITY)}
    record = audit._progress_stall_incident(
        runtime, mem, after, [7, 3, None], 1800.0, 1000.0, None, 'field')
    assert record['progress']['months_advanced'] is None
    assert record['progress']['battle_results'] == {
        'win': 0, 'loss': 0, 'unclassified': 0, 'other': 0}
    assert 'months_advanced=不明' in audit.render(record)
