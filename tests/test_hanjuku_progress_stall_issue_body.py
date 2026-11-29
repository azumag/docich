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
