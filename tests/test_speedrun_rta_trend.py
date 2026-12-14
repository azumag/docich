"""PB-progression / run-history trend report (``rta.trend``).

Synthetic history rows only; no real records or production data are read.
"""
from __future__ import annotations

import csv
import io
import json

import pytest

from docich.hanjuku_speedrun.rta import trend

BASE_MS = 1795000000000


def _row(number, status, total, *, pb_eligible=True, segments=None,
         bot_version='v1', dnf_reason=None):
    return {
        'attempt_id': f'a{number:04d}-g1-abc123',
        'attempt_no': number,
        'status': status,
        'result': status,
        'started_at_ms': BASE_MS + number * 1000,
        'ended_at_ms': BASE_MS + number * 100_000,
        'total_ms': total,
        'pb_eligible': pb_eligible,
        'bot_version': bot_version,
        'chart_edition': 'c1',
        'dnf_reason': dnf_reason,
        'segments_ms': segments if segments is not None else [1000] * 12,
    }


def _write_history(data_dir, rows):
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / 'attempts.jsonl').write_text(
        ''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')


@pytest.fixture
def history(tmp_path):
    data = tmp_path / 'data'
    _write_history(data, [
        _row(1, 'finished', 360_000_000, segments=[3000] + [1000] * 11),
        _row(2, 'dnf', 100_000, dnf_reason='game_over',
             segments=[2000] + [1000] * 11),
        _row(3, 'finished', 350_000_000, segments=[3000] + [1000] * 11),
        # Faster than the PB but explicitly ineligible: never becomes PB.
        _row(4, 'finished', 340_000_000, pb_eligible=False,
             segments=[3000] + [1000] * 11),
        _row(5, 'finished', 345_000_000, bot_version='v2',
             segments=[3000] + [1000] * 11),
    ])
    return data


def test_collect_computes_pb_progression_and_gold(history):
    stats = trend.collect(history)

    assert stats['finished_count'] == 4
    assert stats['dnf_count'] == 1
    assert [e['attempt_no'] for e in stats['pb_progression']] == [1, 3, 5]
    assert stats['pb']['total_ms'] == 345_000_000
    assert stats['pb']['attempt_no'] == 5
    assert stats['pb']['source'] == 'history'
    # Gold segment 1 comes from the DNF attempt #2 (confirmed single
    # segments count even when the attempt later DNFs).
    assert stats['gold'][0] == {'segment_ms': 2000,
                                 'attempt_id': 'a0002-g1-abc123'}
    assert stats['gold_ms'][1] == 1000
    assert stats['sum_of_best_ms'] == 2000 + 1000 * 11


def test_records_json_stays_authoritative_for_pb_and_gold(history):
    (history / 'records.json').write_text(json.dumps({
        'schema': 1, 'game': 'hanjuku-speedrun', 'next_attempt_no': 6,
        'pb': {'attempt_id': 'a0003-g1-abc123', 'attempt_no': 3,
               'total_ms': 349_000_000, 'segments_ms': [1000] * 12},
        'gold_segments': (
            [{'segment_ms': 900, 'attempt_id': 'a0003-g1-abc123',
              'at_ms': BASE_MS}] + [None] * 11),
        'gold_segments_ms': [900] + [None] * 11,
        'sum_of_best_ms': None,
        'updated_at_ms': BASE_MS,
    }), encoding='utf-8')

    stats = trend.collect(history)

    assert stats['pb']['source'] == 'records'
    assert stats['pb']['total_ms'] == 349_000_000
    assert stats['gold_source'] == 'records'
    assert stats['gold'][0]['segment_ms'] == 900
    # Derived progression still describes the history itself.
    assert [e['attempt_no'] for e in stats['pb_progression']] == [1, 3, 5]


def test_segment_values_fall_back_to_non_merged_splits(tmp_path):
    data = tmp_path / 'data'
    row = _row(1, 'finished', 100_000)
    del row['segments_ms']
    row['splits'] = [
        {'index': 0, 'segment_ms': 5000, 'merged': True},
        {'index': 2, 'segment_ms': 7000},
    ]
    _write_history(data, [row])

    stats = trend.collect(data)

    assert stats['entries'][0]['segments_ms'][0] is None
    assert stats['entries'][0]['segments_ms'][2] == 7000


def test_csv_rows_track_best_and_delta(history):
    rows = list(csv.DictReader(
        io.StringIO(trend.render_csv(trend.collect(history)))))

    assert [row['attempt_no'] for row in rows] == ['1', '2', '3', '4', '5']
    assert rows[0]['pb_updated'] == 'true'
    assert rows[0]['best_total_ms'] == '360000000'
    assert rows[1]['status'] == 'dnf'
    assert rows[1]['dnf_reason'] == 'game_over'
    assert rows[1]['best_total_ms'] == '360000000'
    assert rows[2]['delta_to_best_ms'] == '-10000000'
    # The ineligible faster finish neither updates nor chases the PB.
    assert rows[3]['pb_updated'] == 'false'
    assert rows[3]['best_total_ms'] == '350000000'
    assert rows[3]['delta_to_best_ms'] == ''
    assert rows[4]['seg1_ms'] == '3000'
    assert rows[4]['bot_version'] == 'v2'


def test_markdown_summarizes_progression_and_recent(history):
    text = trend.render_markdown(trend.collect(history))

    assert '現在のPB' in text
    assert '| #3 |' in text
    assert 'DNF game_over' in text
    assert 'Sum of Best' in text
    assert '区間ベストの出所: history' in text


def test_html_chart_escapes_and_marks_pb_and_dnf(tmp_path):
    data = tmp_path / 'data'
    _write_history(data, [
        _row(1, 'finished', 360_000_000, bot_version='<script>x</script>'),
        _row(2, 'dnf', 100_000, dnf_reason='stalled'),
        _row(3, 'finished', 350_000_000),
    ])

    page = trend.render_html(trend.collect(data))

    assert '<svg' in page and '<polyline' in page and '<circle' in page
    assert '✕' in page
    assert '<script>x</script>' not in page
    assert '&lt;script&gt;' in page
    assert '<html lang="ja" translate="no">' in page


def test_html_chart_with_a_single_finished_attempt(tmp_path):
    data = tmp_path / 'data'
    _write_history(data, [_row(1, 'finished', 360_000_000)])

    page = trend.render_html(trend.collect(data))

    assert '<svg' in page and '<polyline' in page


def test_empty_history_renders_empty_states(tmp_path):
    data = tmp_path / 'data'
    _write_history(data, [])

    stats = trend.collect(data)

    assert stats['entries'] == []
    assert '試走履歴がありません' in trend.render_markdown(stats)
    csv_text = trend.render_csv(stats)
    assert csv_text.startswith('attempt_no,attempt_id,')
    assert len(csv_text.strip().splitlines()) == 1
    assert '完走記録が無いため' in trend.render_html(stats)


def test_run_formats_and_output_rules(history, tmp_path, capsys):
    assert trend.run(['--data-dir', str(history), '--format', 'csv']) == 0
    out = capsys.readouterr().out
    assert out.startswith('attempt_no,attempt_id,')

    output = tmp_path / 'trend.html'
    assert trend.run(['--data-dir', str(history), '--format', 'html',
                      '--output', str(output)]) == 0
    assert '<svg' in output.read_text(encoding='utf-8')

    # Writing inside the data directory is refused.
    inside = history / 'trend.md'
    assert trend.run(['--data-dir', str(history), '--output',
                      str(inside)]) == 2
    assert not inside.exists()

    # A missing data directory is a fixed-code failure, not a traceback.
    assert trend.run(['--data-dir', str(tmp_path / 'missing')]) == 1
    assert 'error: no_data' in capsys.readouterr().err
