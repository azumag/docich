"""Offline report tests for the speedrun RTA spool (synthetic data only)."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path

from docich.hanjuku_speedrun.rta import archive, report, report_segments, spool


def write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False, sort_keys=True),
                    encoding='utf-8')


def write_trace(root, rows, *, name='trace.jsonl'):
    spool_dir = Path(root) / 'spool'
    spool_dir.mkdir(parents=True, exist_ok=True)
    with (spool_dir / name).open('w', encoding='utf-8') as stream:
        for row in rows:
            if isinstance(row, str):
                stream.write(row + '\n')
            else:
                stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def segment(index=0, end_index=None, *, segment_ms=10_000, cumulative_ms=10_000,
            phase_ms=None, battles=2, months=None, observations=3,
            verdict='gold', source='chapter_end_save'):
    end_index = index if end_index is None else end_index
    return {
        'index': index,
        'end_index': end_index,
        'merged': end_index > index,
        'segment_ms': segment_ms,
        'cumulative_ms': cumulative_ms,
        'verdict': verdict,
        'source': source,
        'phase_ms': phase_ms if phase_ms is not None else {'field': 7_000, 'battle': 3_000},
        'battles': battles,
        'sorties': None,
        'sortie_failures': None,
        'months': months if months is not None else ['1月', '2月'],
        'hold_ms': None,
        'stall_ms': None,
        'llm_wait_ms': None,
        'bot_versions': ['v1'],
        'observations': observations,
    }


def manifest(attempt_id, **overrides):
    document = {
        'schema': 1,
        'game': 'hanjuku-speedrun',
        'attempt_id': attempt_id,
        'attempt_no': 1,
        'status': 'finished',
        'result': 'finished',
        'total_ms': 25_000,
        'dnf_reason': None,
        'env': 'local',
        'bot_versions': ['v1'],
        'chart_editions': ['speedrun'],
        'docich_commit': 'a' * 40,
        'pb_updated': False,
        'dropped': None,
    }
    document.update(overrides)
    return document


def make_bundle(root, attempt_id, *, segments_document=True, manifest_document=True,
                segments=None, trace_rows=None, manifest_overrides=None,
                segments_overrides=None):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if manifest_document:
        write_json(root / 'manifest.json',
                   manifest(attempt_id, **(manifest_overrides or {})))
    if segments_document:
        document = {
            'schema': 1,
            'game': 'hanjuku-speedrun',
            'attempt_id': attempt_id,
            'segments': segments if segments is not None else [
                segment(0, segment_ms=10_000, cumulative_ms=10_000),
                segment(1, segment_ms=15_000, cumulative_ms=25_000,
                        phase_ms={'field': 10_000, 'battle': 5_000},
                        battles=3, months=['2月', '3月'], observations=2),
            ],
        }
        document.update(segments_overrides or {})
        write_json(root / 'segments.json', document)
    if trace_rows is not None:
        write_trace(root, trace_rows)
    return root


def run_report(args, capsys):
    status = report.run(args)
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_segments_bundle_outputs_overview_table_and_improvement_hints(tmp_path, capsys):
    rows = [
        {'elapsed_ms': 0, 'phase': 'field', 'month': '1月', 'battles_started': 1,
         'hold_reason': '画像待ち', 'decisions': ['order_start'], 'bot_version': 'v1',
         'chart_edition': 'speedrun'},
        {'elapsed_ms': 1_000, 'phase': 'field', 'month': '1月', 'battles_started': 2,
         'hold_reason': '画像待ち', 'decisions': ['order_start']},
        {'elapsed_ms': 2_000, 'phase': 'battle', 'month': '2月', 'battles_started': 3,
         'hold_reason': None, 'decisions': ['battle_result']},
        {'elapsed_ms': 33_000, 'phase': 'battle', 'month': '2月', 'battles_started': 3},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a1', trace_rows=rows)
    status, out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0
    assert err == ''
    assert '# 半熟英雄スピードラン 試走レポート' in out
    assert '`attempt_no`: 1' in out
    assert '| 1話 | 0:00:10.000 |' in out
    assert '2話' in out
    assert '| 1話 | 0:00:00.000 | 0:00:02.000 | 画像待ち |' in out
    assert '0:00:31.000' in out
    assert 'order_start' in out
    assert f'—（未計測）（{report.OLD_SEGMENTS_REASON}）' in out
    assert '出撃の失敗' in out


def test_bundle_without_segments_falls_back_to_trace_totals(tmp_path, capsys):
    rows = [
        {'elapsed_ms': 1_000, 'phase': 'field', 'month': '1月',
         'battles_started': 4, 'bot_version': 'v1', 'chart_edition': 'speedrun'},
        {'elapsed_ms': 4_000, 'phase': 'field', 'month': '2月',
         'battles_started': 7, 'bot_version': 'v2', 'chart_edition': 'speedrun'},
        {'elapsed_ms': 8_000, 'phase': 'battle', 'month': '2月',
         'battles_started': 9, 'bot_version': 'v2', 'chart_edition': 'speedrun'},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a1', segments_document=False,
                       trace_rows=rows)
    status, out, _err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0
    assert '区間情報なし' in out
    assert 'トレース全体の集計' in out
    assert '観測数: 3' in out
    assert '1月, 2月' in out
    assert '戦闘数: 5' in out
    assert 'v1, v2' in out
    assert '| field | 0:00:07.000 |' in out
    # The final observation has no following elapsed time, so no duration is
    # invented for its battle phase.
    assert '| battle |' not in out.split('### トレース全体の集計', 1)[1].split('## 改善の目星', 1)[0]
    assert '## 区間表' not in out


def tree_snapshot(root):
    """Files (mtime+hash), directories (including empty ones), and links."""
    root = Path(root)
    snapshot = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            snapshot[relative] = ('link', os.readlink(path),
                                  path.lstat().st_mtime_ns)
        elif path.is_dir():
            snapshot[relative] = ('dir', path.stat().st_mtime_ns)
        elif path.is_file():
            snapshot[relative] = ('file', path.stat().st_mtime_ns,
                                  hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            snapshot[relative] = ('other', path.lstat().st_mtime_ns)
    return snapshot


def make_data_dir_attempt(data_dir, attempt_id):
    data_dir = Path(data_dir)
    write_json(data_dir / 'timer.json', {
        'attempt_id': attempt_id,
        'attempt_no': 7,
        'status': 'dnf',
        'result': 'dnf',
        'total_ms': 25_000,
        'bot_version': 'v7',
        'chart_edition': 'speedrun',
        'splits': [
            {'index': 0, 'end_index': 0, 'segment_ms': 10_000,
             'cumulative_ms': 10_000, 'verdict': 'gold',
             'source': 'chapter_end_save'},
        ],
    })
    attempt = spool.attempt_dir_in(data_dir, attempt_id)
    write_trace(attempt, [
        {'elapsed_ms': 0, 'phase': 'field', 'month': '1月',
         'battles_started': 1, 'bot_version': 'v7'},
        {'elapsed_ms': 5_000, 'phase': 'battle', 'month': '1月',
         'battles_started': 3, 'bot_version': 'v7'},
    ])
    return attempt


def test_documented_trace_observation_count_is_authoritative_when_present(tmp_path, capsys):
    root = make_bundle(tmp_path / 'bundle', 'a1', trace_rows=[],
                       segments_overrides={'trace_observations': 42})
    status, out, _err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0
    assert '`trace_observations`: 42' in out


def test_data_dir_computes_segments_in_memory_with_zero_writes(tmp_path, capsys):
    data_dir = tmp_path / 'speedrun-data'
    attempt = make_data_dir_attempt(data_dir, 'a-writecheck')
    before = tree_snapshot(attempt)
    before_data_files = tree_snapshot(data_dir)
    status, out, err = run_report(
        ['--attempt', 'a-writecheck', '--data-dir', str(data_dir)], capsys)
    assert status == 0, err
    assert '## 区間表' in out
    assert '| 1話 | 0:00:10.000 |' in out
    assert '`attempt_no`: 7' in out
    assert tree_snapshot(attempt) == before
    assert tree_snapshot(data_dir) == before_data_files
    assert not (attempt / 'segments.json').exists()


def test_build_segments_output_matches_compute_plus_timestamp(tmp_path):
    data_dir = tmp_path / 'speedrun-data'
    attempt = make_data_dir_attempt(data_dir, 'a-build')
    computed = report_segments.compute_segments_at(data_dir, 'a-build')
    expected_computed = {
        'schema': 1,
        'game': 'hanjuku-speedrun',
        'attempt_id': 'a-build',
        'attempt_no': 7,
        'runtime_id': None,
        'generation': None,
        'status': 'dnf',
        'result': 'dnf',
        'started_at_ms': None,
        'ended_at_ms': None,
        'total_ms': 25_000,
        'bot_version': 'v7',
        'chart_edition': 'speedrun',
        'bot_versions': ['v7'],
        'chart_editions': ['speedrun'],
        'trace_observations': 2,
        'segments': [{
            'index': 0,
            'end_index': 0,
            'merged': False,
            'segment_ms': 10_000,
            'cumulative_ms': 10_000,
            'start_cumulative_ms': 0,
            'verdict': 'gold',
            'source': 'chapter_end_save',
            'phase_ms': {'battle': 5_000, 'field': 5_000},
            'battles': 2,
            'sorties': None,
            'sortie_failures': None,
            'months': ['1月'],
            'hold_ms': None,
            'stall_ms': None,
            'llm_wait_ms': None,
            'bot_versions': ['v7'],
            'observations': 2,
        }],
        'measurement': {'logs': 'absent', 'llm': 'deferred'},
        'dropped': None,
    }
    assert computed == expected_computed
    written_document = report_segments.build_segments_at(data_dir, 'a-build')
    assert 'built_at_ms' in written_document
    assert type(written_document['built_at_ms']) is int
    expected = dict(computed)
    expected['built_at_ms'] = written_document['built_at_ms']
    assert written_document == expected
    on_disk = json.loads((attempt / 'segments.json').read_text(encoding='utf-8'))
    assert on_disk == written_document
    assert written_document['segments'][0]['phase_ms'] == {'battle': 5_000, 'field': 5_000}
    assert written_document['segments'][0]['battles'] == 2


def test_scan_trace_closes_holds_on_change_and_eof_and_bounds_top(tmp_path):
    root = tmp_path / 'bundle'
    rows = [
        {'elapsed_ms': 0, 'hold_reason': 'A'},
        {'elapsed_ms': 1_000, 'hold_reason': 'A'},
        {'elapsed_ms': 2_000, 'hold_reason': None},
        {'elapsed_ms': 2_100, 'hold_reason': 'B'},
        {'elapsed_ms': 3_000, 'hold_reason': 'B'},
    ]
    write_trace(root, rows)
    scan = report.scan_trace(root / 'spool', [], top=1)
    assert len(scan['holds']) == 1
    assert scan['holds'][0]['reason'] == 'A'
    # A runs until the first non-hold observation at 2000 ms.
    assert scan['holds'][0]['duration_ms'] == 2_000
    assert scan['hold_reasons']['A'] == {'total_ms': 2_000, 'count': 1}
    # B is closed at EOF by the final held observation.
    assert scan['hold_reasons']['B'] == {'total_ms': 900, 'count': 1}


def test_scan_trace_reason_switch_reversed_time_and_gap(tmp_path):
    root = tmp_path / 'bundle'
    rows = [
        {'elapsed_ms': 10_000, 'hold_reason': 'A'},
        {'elapsed_ms': 11_000, 'hold_reason': 'B'},
        {'elapsed_ms': 5_000, 'hold_reason': 'B'},
        {'elapsed_ms': 40_000, 'hold_reason': None},
    ]
    write_trace(root, rows)
    scan = report.scan_trace(root / 'spool', [], top=10)
    by_reason = {item['reason']: item for item in scan['holds']}
    assert by_reason['A']['duration_ms'] == 1_000
    # The pre-reversal single-row B has no measured end time and is not recorded
    # as a synthetic 0 ms hold; the post-reversal B runs 5_000 -> 40_000 ms.
    assert by_reason['B']['duration_ms'] == 35_000
    assert scan['hold_reasons']['B'] == {'total_ms': 35_000, 'count': 1}
    assert any(item['duration_ms'] == 35_000 for item in scan['gaps'])


def test_top_gap_decisions_and_fixed_unmeasured_sortie_output(tmp_path, capsys):
    rows = [
        {'elapsed_ms': 0, 'decisions': ['x', 'y']},
        {'elapsed_ms': 31_000, 'decisions': ['x']},
        {'elapsed_ms': 63_000, 'decisions': ['z']},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a1', trace_rows=rows)
    status, out, _ = run_report(
        ['--attempt', 'a1', '--bundle', str(root), '--top', '1'], capsys)
    assert status == 0
    assert '| 未確定区間（3話〜） | 0:00:31.000 | 0:00:32.000 |' in out
    assert f'出撃の失敗\n\n—（未計測）（{report.OLD_SEGMENTS_REASON}）' in out
    scan = report.scan_trace(root / 'spool', [], top=1)
    assert len(scan['gaps']) == 1
    assert scan['gaps'][0]['duration_ms'] == 32_000
    assert scan['decisions']['x'] == 2


def compare_bundles(tmp_path, *, a_segments=None, b_segments=None,
                    a_manifest=None, b_manifest=None):
    a = make_bundle(tmp_path / 'a', 'new-a', segments=a_segments,
                    manifest_overrides=a_manifest or {})
    b = make_bundle(tmp_path / 'b', 'old-b', segments=b_segments,
                    manifest_overrides=b_manifest or {})
    return a, b


def test_compare_outputs_differences_versions_charts_and_total(tmp_path, capsys):
    a_segments = [segment(0, segment_ms=10_000, cumulative_ms=10_000,
                          phase_ms={'field': 7_000, 'battle': 3_000}, battles=4,
                          months=['1月', '2月'])]
    b_segments = [segment(0, segment_ms=8_000, cumulative_ms=8_000,
                          phase_ms={'field': 5_000, 'battle': 3_000}, battles=2,
                          months=['1月'])]
    a, b = compare_bundles(
        tmp_path, a_segments=a_segments, b_segments=b_segments,
        a_manifest={'total_ms': 10_000, 'bot_versions': ['v2'],
                    'chart_editions': ['speedrun-v2']},
        b_manifest={'total_ms': 8_000, 'bot_versions': ['v1'],
                    'chart_editions': ['speedrun']},
    )
    status, out, err = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0, err
    assert '差 (対象 - 比較)' in out
    assert '+0:00:02.000' in out
    assert '対象のみ: v2' in out
    assert '比較のみ: v1' in out
    assert 'chart_editions が異なる' in out
    assert '比較不能（環境が違う' not in out
    assert '戦闘数の差' in out
    assert '| 1話 | 0:00:10.000 | 0:00:08.000 | +0:00:02.000 |' in out


def test_compare_warns_on_environment_and_merged_range_mismatch(tmp_path, capsys):
    a_segments = [segment(0, end_index=0, segment_ms=10_000, cumulative_ms=10_000)]
    b_segments = [segment(0, end_index=1, segment_ms=20_000, cumulative_ms=20_000)]
    a, b = compare_bundles(
        tmp_path, a_segments=a_segments, b_segments=b_segments,
        a_manifest={'env': 'local'}, b_manifest={'env': 'soren'})
    status, out, _ = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0
    assert '⚠ 比較不能（環境が違う: A=local, B=soren）' in out
    assert '比較不能（結合範囲が食い違う）' in out


def test_compare_dnf_uses_only_common_confirmed_prefix_and_no_total_diff(tmp_path, capsys):
    a_segments = [
        segment(0, segment_ms=10_000, cumulative_ms=10_000),
        segment(1, segment_ms=15_000, cumulative_ms=25_000),
    ]
    b_segments = [segment(0, segment_ms=9_000, cumulative_ms=9_000)]
    a, b = compare_bundles(
        tmp_path, a_segments=a_segments, b_segments=b_segments,
        a_manifest={'status': 'dnf', 'result': 'dnf', 'total_ms': 25_000},
        b_manifest={'status': 'finished', 'result': 'finished', 'total_ms': 9_000})
    status, out, _ = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0
    total_section = out.split('## 合計タイムの差', 1)[1].split('## 区間ごとの差', 1)[0]
    assert '—（未計測）' in total_section
    assert '| 1話 | 0:00:10.000 | 0:00:09.000 | +0:00:01.000 |' in out
    diff_section = out.split('## 区間ごとの差', 1)[1].split('## 対象 A の概要', 1)[0]
    assert '| 2話 | 0:00:15.000 | —（未計測） | 片方のみ（比較不能） |' in diff_section


def test_argument_and_id_validation_errors_have_no_traceback(tmp_path, capsys):
    root = make_bundle(tmp_path / 'bundle', 'a1')
    cases = [
        ['--attempt', '../bad', '--bundle', str(root)],
        ['--attempt', 'bad/id', '--bundle', str(root)],
        ['--attempt', 'a1', '--data-dir', str(tmp_path), '--bundle', str(root)],
        ['--attempt', 'a1', '--bundle', str(root), '--top', '0'],
        ['--attempt', 'a1', '--compare-bundle', str(root)],
        ['--attempt', 'a1', '--compare', 'a2', '--compare-bundle', str(root)],
        ['--attempt', 'a1', '--bundle', str(root), '--compare', 'a2'],
    ]
    for args in cases:
        status, out, err = run_report(args, capsys)
        assert status == 2, (args, status, out, err)
        assert out == ''
        assert err.startswith('error: ')
        assert 'Traceback' not in err


def test_bundle_manifest_id_mismatch_and_output_inside_attempt_rejected(tmp_path, capsys):
    root = make_bundle(tmp_path / 'bundle', 'real-id')
    status, _out, err = run_report(
        ['--attempt', 'other-id', '--bundle', str(root)], capsys)
    assert status == 2
    assert 'attempt_id_mismatch' in err

    status, _out, err = run_report(
        ['--attempt', 'real-id', '--bundle', str(root),
         '--output', str(root / 'report.md')], capsys)
    assert status == 2
    assert 'output_inside_attempt_directory' in err

    outside = tmp_path / 'outside.md'
    status, _out, err = run_report(
        ['--attempt', 'real-id', '--bundle', str(root), '--output', str(outside)],
        capsys)
    assert status == 0
    assert outside.read_text(encoding='utf-8').startswith('# 半熟英雄スピードラン')
    assert not (root / 'report.md').exists()


def test_output_lexical_symlink_inside_attempt_is_rejected(tmp_path, capsys):
    root = make_bundle(tmp_path / 'bundle', 'a1')
    outside = tmp_path / 'outside-target.md'
    link = root / 'linked-output.md'
    os.symlink(outside, link)
    status, _out, err = run_report(
        ['--attempt', 'a1', '--bundle', str(root), '--output', str(link)], capsys)
    assert status == 2
    assert 'output_inside_attempt_directory' in err
    assert not outside.exists()


def test_missing_or_empty_input_is_exit_one_without_traceback(tmp_path, capsys):
    status, out, err = run_report(
        ['--attempt', 'missing', '--bundle', str(tmp_path / 'missing')], capsys)
    assert status == 1
    assert out == ''
    assert err.startswith('error: input_not_readable')
    assert 'Traceback' not in err

    empty = tmp_path / 'empty'
    empty.mkdir()
    status, _out, err = run_report(
        ['--attempt', 'empty', '--bundle', str(empty)], capsys)
    assert status == 1
    assert 'input_not_readable' in err


def test_broken_gzip_json_lines_and_symlinked_inputs_are_safe(tmp_path, capsys):
    root = tmp_path / 'bundle'
    make_bundle(root, 'a1', trace_rows=[
        '{broken json',
        {'elapsed_ms': 0, 'decisions': ['ok']},
    ])
    spool_dir = root / 'spool'
    (spool_dir / 'trace-0001.jsonl.gz').write_bytes(b'not a gzip stream')
    with gzip.open(spool_dir / 'trace-0002.jsonl.gz', 'wt', encoding='utf-8') as stream:
        stream.write(json.dumps({'elapsed_ms': 1, 'decisions': ['gz-ok']}) + '\n')
    target = tmp_path / 'target-trace.jsonl'
    target.write_text('{"elapsed_ms": 999999, "decisions": ["evil"], "note": "outside-secret"}\n',
                      encoding='utf-8')
    os.symlink(target, spool_dir / 'zztrace.jsonl')
    status, out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0, err
    assert 'ok' in out
    assert 'gz-ok' in out
    assert 'evil' not in out
    assert 'outside-secret' not in out
    assert 'outside-secret' not in err


def test_symlinked_manifest_segments_and_trace_are_not_followed(tmp_path, capsys):
    root = tmp_path / 'bundle'
    root.mkdir()
    outside = tmp_path / 'outside.json'
    write_json(outside, {'attempt_id': 'a1', 'result': 'finished',
                         'note': 'outside-secret'})
    os.symlink(outside, root / 'manifest.json')
    os.symlink(outside, root / 'segments.json')
    real_trace = tmp_path / 'real-trace.jsonl'
    real_trace.write_text('{"elapsed_ms": 0, "note": "outside-secret"}\n',
                          encoding='utf-8')
    spool_dir = root / 'spool'
    spool_dir.mkdir()
    os.symlink(real_trace, spool_dir / 'trace.jsonl')
    status, out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 1
    assert 'input_not_readable' in err
    assert 'outside-secret' not in out
    assert 'outside-secret' not in err


def test_none_is_unmeasured_not_zero_and_long_duration_format(tmp_path, capsys):
    total = 102 * 3_600_000 + 3 * 60_000 + 4 * 1_000 + 5
    segments = [segment(0, segment_ms=None, cumulative_ms=None,
                        phase_ms={}, battles=None, months=[], observations=0)]
    root = make_bundle(
        tmp_path / 'bundle', 'a1', segments=segments,
        manifest_overrides={
            'total_ms': total,
            'dnf_reason': None,
            'dropped': {'types': {'frames': {'files': 2, 'bytes': 100},
                                  'trace': {'files': 0, 'bytes': 0},
                                  'logs': {'files': 1, 'bytes': 20}},
                        'over_cap': True},
        })
    status, out, _ = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0
    assert '`total_ms`: 102:03:04.005' in out
    assert '| 1話 | —（未計測） | —（未計測） |' in out
    assert '| 1話 | 0:00:00.000 |' not in out
    assert '⚠ トレースまたはログが欠けている' in out
    assert '| frames | 2 | 100 |' in out
    assert '| logs | 1 | 20 |' in out


def test_report_does_not_call_archive_load_config(tmp_path, capsys, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError('archive.load_config must not be called')

    monkeypatch.setattr(archive, 'load_config', forbidden)
    root = make_bundle(tmp_path / 'bundle', 'a1')
    status, _out, _err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0


def test_data_dir_requires_compare_bundle_only_in_bundle_mode(tmp_path, capsys):
    data_dir = tmp_path / 'data'
    attempt = make_data_dir_attempt(data_dir, 'a1')
    other = make_data_dir_attempt(data_dir, 'a2')
    assert attempt != other
    status, _out, err = run_report([
        '--attempt', 'a1', '--data-dir', str(data_dir),
        '--compare', 'a2', '--compare-bundle', str(other),
    ], capsys)
    assert status == 2
    assert 'compare_bundle_requires_bundle_mode' in err


def history_row(attempt_id, **overrides):
    row = {
        'attempt_id': attempt_id,
        'attempt_no': 8,
        'status': 'dnf',
        'result': 'dnf',
        'total_ms': 25_000,
        'bot_version': 'v8',
        'chart_edition': 'speedrun',
        'splits': [
            {'index': 0, 'end_index': 0, 'segment_ms': 10_000,
             'cumulative_ms': 10_000, 'verdict': 'gold',
             'source': 'chapter_end_save'},
        ],
    }
    row.update(overrides)
    return row


def test_output_inside_data_directory_is_rejected_without_writes(tmp_path, capsys):
    data_dir = tmp_path / 'speedrun-data'
    attempt = make_data_dir_attempt(data_dir, 'a-output')
    (data_dir / 'attempts.jsonl').write_text(
        json.dumps(history_row('a-output')) + '\n', encoding='utf-8')
    other = spool.attempt_dir_in(data_dir, 'other-attempt')
    other.mkdir(parents=True)
    write_json(other / 'segments.json', {'attempt_id': 'other-attempt', 'segments': []})
    before = tree_snapshot(data_dir)

    cases = [
        (data_dir, 'output_inside_data_directory'),
        (data_dir / 'attempts.jsonl', 'output_inside_data_directory'),
        (data_dir / 'timer.json', 'output_inside_data_directory'),
        # APFS and other case-insensitive filesystems resolve this spelling to
        # the real attempts/ tree even though the bytes of the path differ.
        (data_dir / 'Attempts' / 'out.md', 'output_inside_data_directory'),
        (other / 'segments.json', 'output_inside_data_directory'),
        (attempt / 'report.md', 'output_inside_attempt_directory'),
    ]
    for output, code in cases:
        status, out, err = run_report([
            '--attempt', 'a-output', '--data-dir', str(data_dir),
            '--output', str(output),
        ], capsys)
        assert status == 2, (output, status, out, err)
        assert out == ''
        assert f'error: {code}' in err
    assert tree_snapshot(data_dir) == before


def test_data_dir_corrupt_history_is_readonly_and_leaves_no_repair_files(tmp_path, capsys):
    data_dir = tmp_path / 'speedrun-data'
    data_dir.mkdir()
    write_json(data_dir / 'timer.json', history_row('other-attempt'))
    (data_dir / 'attempts.jsonl').write_text(
        json.dumps(history_row('a-corrupt')) + '\n{broken json\n',
        encoding='utf-8')
    attempt = spool.attempt_dir_in(data_dir, 'a-corrupt')
    write_trace(attempt, [
        {'elapsed_ms': 0, 'phase': 'field', 'month': '1月',
         'battles_started': 1, 'bot_version': 'v8'},
        {'elapsed_ms': 5_000, 'phase': 'battle', 'month': '1月',
         'battles_started': 3, 'bot_version': 'v8'},
    ])
    (data_dir / 'empty-directory').mkdir()
    before = tree_snapshot(data_dir)

    status, out, err = run_report(
        ['--attempt', 'a-corrupt', '--data-dir', str(data_dir)], capsys)
    assert status == 0, err
    assert '## 区間表' in out
    assert tree_snapshot(data_dir) == before
    assert not list(data_dir.glob('attempts.jsonl.corrupt-*'))
    assert not (data_dir / 'attempts.jsonl.lock').exists()


def test_bundle_mode_makes_zero_writes_to_input_tree(tmp_path, capsys):
    root = make_bundle(tmp_path / 'bundle', 'a1', trace_rows=[
        {'elapsed_ms': 0, 'phase': 'field'},
        {'elapsed_ms': 1_000, 'phase': 'field'},
    ])
    (root / 'empty-directory').mkdir()
    before = tree_snapshot(root)
    status, _out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0, err
    assert tree_snapshot(root) == before


def test_compare_mode_makes_zero_writes_to_both_input_trees(tmp_path, capsys):
    a, b = compare_bundles(tmp_path)
    (a / 'empty-a').mkdir()
    (b / 'empty-b').mkdir()
    before_a = tree_snapshot(a)
    before_b = tree_snapshot(b)
    status, _out, err = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0, err
    assert tree_snapshot(a) == before_a
    assert tree_snapshot(b) == before_b


def test_dnf_tail_uses_unconfirmed_segment_for_holds_gaps_and_decisions(tmp_path, capsys):
    segments = [segment(0, segment_ms=10_000, cumulative_ms=10_000)]
    rows = [
        {'elapsed_ms': 5_000, 'decisions': ['confirmed-choice']},
        {'elapsed_ms': 11_000, 'hold_reason': 'post-dnf-hold',
         'decisions': ['tail-choice']},
        {'elapsed_ms': 13_000, 'hold_reason': 'post-dnf-hold'},
        {'elapsed_ms': 14_000, 'hold_reason': None},
        {'elapsed_ms': 45_000, 'decisions': ['tail-choice']},
        {'elapsed_ms': None, 'decisions': ['untimed-choice']},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a1', segments=segments, trace_rows=rows)
    status, out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0, err

    holds = out.split('### 長い保留', 1)[1].split('### 月数の多い章', 1)[0]
    assert '| 未確定区間（2話〜） | 0:00:11.000 | 0:00:03.000 | post-dnf-hold |' in holds
    gaps = out.split('### 観測の抜け', 1)[1].split('### 判断名の頻度', 1)[0]
    assert '| 未確定区間（2話〜） | 0:00:14.000 | 0:00:31.000 |' in gaps

    decisions = out.split('### 判断名の頻度', 1)[1].split('### 出撃の失敗', 1)[0]
    assert '| 1話 | confirmed-choice | 1 |' in decisions
    assert '| 未確定区間（2話〜） | tail-choice | 2 |' in decisions
    assert '| 全体 | untimed-choice | 1 |' in decisions
    assert decisions.index('| 1話 | confirmed-choice | 1 |') < decisions.index(
        '| 未確定区間（2話〜） | tail-choice | 2 |') < decisions.index(
        '| 全体 | untimed-choice | 1 |')


def test_phase_total_over_segment_time_is_marked_and_explained(tmp_path, capsys):
    segments = [segment(0, segment_ms=10_000, cumulative_ms=10_000,
                        phase_ms={'field': 8_000, 'battle': 8_000})]
    root = make_bundle(tmp_path / 'bundle', 'a1', segments=segments)
    status, out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0, err
    assert '⚠ 合計超過' in out
    assert 'phase 別の合計が区間タイムを超える場合' in out
    assert 'field 0:00:08.000 (80.0%)' in out


def test_compare_phase_diff_uses_union_and_marks_unobserved_segments(tmp_path, capsys):
    a_segments = [segment(0, segment_ms=600_005, cumulative_ms=600_005,
                          phase_ms={'field': 5, 'battle': 600_000},
                          observations=1)]
    b_segments = [segment(0, segment_ms=4, cumulative_ms=4,
                          phase_ms={'field': 4}, observations=1)]
    a, b = compare_bundles(tmp_path, a_segments=a_segments, b_segments=b_segments)
    status, out, err = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0, err
    diff_section = out.split('## 区間ごとの差', 1)[1].split('## 対象 A の概要', 1)[0]
    assert 'battle +0:10:00.000' in diff_section
    assert diff_section.index('battle +0:10:00.000') < diff_section.index('field +0:00:00.001')

    missing = segment(0, phase_ms={}, observations=0)
    measured = segment(0, phase_ms={'field': 1}, observations=1)
    assert report._phase_diff_top(missing, measured) == report.MISSING
    missing_without_count = segment(0, phase_ms={}, observations=None)
    assert report._phase_diff_top(measured, missing_without_count) == report.MISSING


def test_empty_months_are_unmeasured_in_single_and_comparison_tables(tmp_path, capsys):
    segments = [segment(0, months=[])]
    root = make_bundle(tmp_path / 'bundle', 'a1', segments=segments)
    status, out, err = run_report(['--attempt', 'a1', '--bundle', str(root)], capsys)
    assert status == 0, err
    table = out.split('## 区間表', 1)[1].split('注:', 1)[0]
    row = next(line for line in table.splitlines() if line.startswith('| 1話 |'))
    fields = [part.strip() for part in row.split('|')]
    assert fields[7] == '—（未計測）'
    months_section = out.split('### 月数の多い章', 1)[1].split('### 観測の抜け', 1)[0]
    assert '該当なし。' in months_section

    a, b = compare_bundles(
        tmp_path / 'compare',
        a_segments=[segment(0, months=[])],
        b_segments=[segment(0, months=['1月'])])
    status, out, err = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0, err
    diff_section = out.split('## 区間ごとの差', 1)[1].split('## 対象 A の概要', 1)[0]
    row = next(line for line in diff_section.splitlines() if line.startswith('| 1話 |'))
    fields = [part.strip() for part in row.split('|')]
    assert fields[7] == '—（未計測）'
    assert '+0' not in fields[7]


def test_untimed_reason_switch_does_not_create_false_zero_hold(tmp_path):
    root = tmp_path / 'bundle'
    rows = [
        {'elapsed_ms': 1_000, 'hold_reason': 'uncertain'},
        # This untimed reason switch cannot establish the end of the hold.
        {'elapsed_ms': None, 'hold_reason': 'other'},
        {'elapsed_ms': 2_000, 'hold_reason': 'measured'},
        {'elapsed_ms': 3_000, 'hold_reason': 'measured'},
        # Here a measured continuation exists, so the last measured time is a
        # conservative end rather than a fabricated zero-length interval.
        {'elapsed_ms': None, 'hold_reason': None},
    ]
    write_trace(root, rows)
    scan = report.scan_trace(root / 'spool', [], top=10)
    assert 'uncertain' not in scan['hold_reasons']
    assert scan['hold_reasons']['measured'] == {'total_ms': 1_000, 'count': 1}
    assert all(item['reason'] != 'uncertain' for item in scan['holds'])


def test_reversed_time_row_keeps_phase_baseline_for_next_row(tmp_path):
    root = tmp_path / 'bundle'
    rows = [
        {'elapsed_ms': 10_000, 'phase': 'before-reversal'},
        {'elapsed_ms': 5_000, 'phase': 'reversed-phase'},
        {'elapsed_ms': 7_000, 'phase': 'next-phase'},
    ]
    write_trace(root, rows)
    scan = report.scan_trace(root / 'spool', [], top=10)
    assert scan['phase_ms']['reversed-phase'] == 2_000
    assert 'before-reversal' not in scan['phase_ms']


def test_compare_one_sided_segment_is_listed_as_not_comparable(tmp_path, capsys):
    a_segments = [
        segment(0, segment_ms=10_000, cumulative_ms=10_000),
        segment(1, segment_ms=15_000, cumulative_ms=25_000),
    ]
    b_segments = [segment(0, segment_ms=9_000, cumulative_ms=9_000)]
    a, b = compare_bundles(tmp_path, a_segments=a_segments, b_segments=b_segments)
    status, out, err = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0, err
    diff_section = out.split('## 区間ごとの差', 1)[1].split('## 対象 A の概要', 1)[0]
    assert '| 2話 | 0:00:15.000 | —（未計測） | 片方のみ（比較不能） |' in diff_section


def test_compare_environment_warning_distinguishes_missing_from_different(tmp_path, capsys):
    a, b = compare_bundles(
        tmp_path, a_manifest={'env': 'local'}, b_manifest={'env': None})
    status, out, err = run_report([
        '--attempt', 'new-a', '--bundle', str(a),
        '--compare', 'old-b', '--compare-bundle', str(b),
    ], capsys)
    assert status == 0, err
    assert '⚠ 片方の環境が未計測（A=local, B=—（未計測））' in out
    assert '⚠ 比較不能（環境が違う' not in out


def test_data_dir_attempts_directory_symlink_is_rejected_without_leaking_target(tmp_path, capsys):
    data_dir = tmp_path / 'speedrun-data'
    data_dir.mkdir()
    outside = tmp_path / 'outside-secret-target'
    outside.mkdir()
    os.symlink(outside, data_dir / 'attempts')
    status, out, err = run_report(
        ['--attempt', 'a1', '--data-dir', str(data_dir)], capsys)
    assert status == 2
    assert 'unsafe_attempts_directory' in err
    assert 'outside-secret-target' not in out
    assert 'outside-secret-target' not in err


def test_data_dir_can_report_without_attempt_directory_from_timer_or_history(tmp_path, capsys):
    for source_kind in ('timer', 'history'):
        data_dir = tmp_path / source_kind
        data_dir.mkdir()
        if source_kind == 'timer':
            write_json(data_dir / 'timer.json', history_row('a-missing-dir'))
        else:
            (data_dir / 'attempts.jsonl').write_text(
                json.dumps(history_row('a-missing-dir')) + '\n', encoding='utf-8')
        before = tree_snapshot(data_dir)
        status, out, err = run_report(
            ['--attempt', 'a-missing-dir', '--data-dir', str(data_dir)], capsys)
        assert status == 0, (source_kind, err)
        assert '## 区間表' in out
        assert '| 1話 | 0:00:10.000 |' in out
        assert not spool.attempt_dir_in(data_dir, 'a-missing-dir').exists()
        assert tree_snapshot(data_dir) == before


def test_gap_boundary_is_strictly_greater_than_gap_ms(tmp_path):
    root = tmp_path / 'bundle'
    write_trace(root, [
        {'elapsed_ms': 0},
        {'elapsed_ms': 30_000},
        {'elapsed_ms': 60_001},
    ])
    scan = report.scan_trace(root / 'spool', [], top=10, gap_ms=30_000)
    assert [item['duration_ms'] for item in scan['gaps']] == [30_001]


def test_top_applies_within_each_decision_segment(tmp_path, capsys):
    segments = [
        segment(0, segment_ms=10_000, cumulative_ms=10_000),
        segment(1, segment_ms=15_000, cumulative_ms=25_000),
    ]
    rows = [
        {'elapsed_ms': 1_000, 'decisions': ['early-major']},
        {'elapsed_ms': 2_000, 'decisions': ['early-major', 'early-minor']},
        {'elapsed_ms': 11_000, 'decisions': ['late-major']},
        {'elapsed_ms': 12_000, 'decisions': ['late-major', 'late-minor']},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a1', segments=segments, trace_rows=rows)
    status, out, err = run_report(
        ['--attempt', 'a1', '--bundle', str(root), '--top', '1'], capsys)
    assert status == 0, err
    decisions = out.split('### 判断名の頻度', 1)[1].split('### 出撃の失敗', 1)[0]
    assert '| 区間 | 判断名 | 出現観測数 |' in decisions
    assert '| 1話 | early-major | 2 |' in decisions
    assert '| 2話 | late-major | 2 |' in decisions
    assert 'early-minor' not in decisions
    assert 'late-minor' not in decisions


def test_scan_trace_attributes_interval_time_to_previous_decisions(tmp_path):
    root = tmp_path / 'bundle'
    segments = [
        segment(0, segment_ms=2_000, cumulative_ms=2_000),
        segment(1, segment_ms=4_000, cumulative_ms=6_000),
    ]
    rows = [
        {'elapsed_ms': 0, 'decisions': ['a', 'b']},
        {'elapsed_ms': 1_000, 'decisions': ['a']},
        {'elapsed_ms': 3_000, 'decisions': ['b']},
        {'elapsed_ms': None, 'decisions': ['untimed']},
        {'elapsed_ms': 6_000},
    ]
    write_trace(root, rows)
    scan = report.scan_trace(root / 'spool', segments, top=10)
    assert scan['decision_ms'] == {'a': 2_500, 'b': 3_500}
    assert scan['decision_ms_by_segment'][(0, 0)] == {'a': 2_500, 'b': 500}
    assert scan['decision_ms_by_segment'][(1, 1)] == {'b': 3_000}


def test_scan_trace_decision_time_resets_on_reversed_time(tmp_path):
    root = tmp_path / 'bundle'
    rows = [
        {'elapsed_ms': 0, 'decisions': ['a']},
        {'elapsed_ms': 1_000, 'decisions': ['b']},
        {'elapsed_ms': 500, 'decisions': ['c']},
        {'elapsed_ms': 1_500, 'decisions': ['c']},
    ]
    write_trace(root, rows)
    scan = report.scan_trace(root / 'spool', [], top=10)
    assert scan['decision_ms'] == {'a': 1_000, 'c': 1_000}
    assert 'b' not in scan['decision_ms']


def test_decision_time_section_splits_and_applies_top_per_segment(tmp_path, capsys):
    segments = [
        segment(0, segment_ms=10_000, cumulative_ms=10_000),
        segment(1, segment_ms=15_000, cumulative_ms=25_000),
    ]
    rows = [
        {'elapsed_ms': 0, 'decisions': ['order_start']},
        {'elapsed_ms': 5_000, 'decisions': ['battle_result']},
        {'elapsed_ms': 12_000, 'decisions': ['order_start']},
        {'elapsed_ms': 20_000},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a1', segments=segments, trace_rows=rows)
    status, out, err = run_report(
        ['--attempt', 'a1', '--bundle', str(root), '--top', '1'], capsys)
    assert status == 0, err
    section = out.split('### 判断名別の所要時間', 1)[1]
    assert '| 1話 | battle_result | 0:00:07.000 |' in section
    assert '| 2話 | order_start | 0:00:08.000 |' in section
    assert '| 1話 | order_start |' not in section
    assert '等分' in section


def test_build_segments_writer_keeps_history_quarantine_and_repair(tmp_path):
    data_dir = tmp_path / 'speedrun-data'
    data_dir.mkdir()
    write_json(data_dir / 'timer.json', history_row('other-attempt'))
    row = history_row('a-repair')
    (data_dir / 'attempts.jsonl').write_text(
        json.dumps(row) + '\n{broken json\n', encoding='utf-8')

    document = report_segments.build_segments_at(data_dir, 'a-repair')
    assert document['attempt_no'] == row['attempt_no']
    assert list(data_dir.glob('attempts.jsonl.corrupt-*'))
    repaired = (data_dir / 'attempts.jsonl').read_text(encoding='utf-8')
    assert '{broken json' not in repaired
    assert json.loads(repaired.strip())['attempt_id'] == 'a-repair'


def test_type_error_is_internal_not_input_not_readable(tmp_path, capsys, monkeypatch):
    data_dir = tmp_path / 'speedrun-data'
    make_data_dir_attempt(data_dir, 'a-type-error')

    def broken_compute(*_args, **_kwargs):
        raise TypeError('synthetic internal type error')

    monkeypatch.setattr(report_segments, 'compute_segments_at', broken_compute)
    status, out, err = run_report(
        ['--attempt', 'a-type-error', '--data-dir', str(data_dir)], capsys)
    assert status == 1
    assert out == ''
    assert err.startswith('error: internal')
    assert 'input_not_readable' not in err


def test_single_row_eof_hold_not_recorded_as_zero_and_post_ch12_label(tmp_path, capsys):
    ch12 = segment(11, end_index=11, segment_ms=5_000, cumulative_ms=100_000)
    rows = [
        {'elapsed_ms': 102_000, 'hold_reason': 'ending_hold', 'decisions': ['ending_wait']},
    ]
    root = make_bundle(tmp_path / 'bundle', 'a-ch12', segments=[ch12], trace_rows=rows)
    scan = report.scan_trace(root / 'spool', [ch12], top=10)
    assert scan['holds'] == []
    assert scan['hold_reasons'] == {}
    status, out, _ = run_report(
        ['--attempt', 'a-ch12', '--bundle', str(root)], capsys)
    assert status == 0
    assert '第12話以降' in out
    assert '13話' not in out


def test_bundle_in_live_data_dir_symlink_parent_and_compare_bundle_output_rejected(tmp_path, capsys):
    data_dir = tmp_path / 'live-data'
    attempt_a = data_dir / 'attempts' / 'a1'
    make_bundle(attempt_a, 'a1')
    attempts_jsonl = data_dir / 'attempts.jsonl'
    attempts_jsonl.write_text('{"attempt_id":"a1"}\n', encoding='utf-8')
    compare_b = make_bundle(tmp_path / 'bundle-b', 'b1')

    # 1) --bundle pointing at <data>/attempts/<id> still protects <data>/attempts.jsonl
    status, _, err = run_report(
        ['--attempt', 'a1', '--bundle', str(attempt_a),
         '--output', str(attempts_jsonl)], capsys)
    assert status == 2
    assert 'output_inside_data_directory' in err
    assert attempts_jsonl.read_text(encoding='utf-8') == '{"attempt_id":"a1"}\n'

    # 2) --output via a symlink parent resolving inside the protected root
    parent_link = tmp_path / 'link-to-data'
    parent_link.symlink_to(data_dir)
    status, _, err = run_report(
        ['--attempt', 'a1', '--bundle', str(attempt_a),
         '--output', str(parent_link / 'out.md')], capsys)
    assert status == 2
    assert 'output_inside_data_directory' in err
    assert not (data_dir / 'out.md').exists()

    # 3) --output inside --compare-bundle is rejected
    status, _, err = run_report(
        ['--attempt', 'a1', '--compare', 'b1',
         '--bundle', str(attempt_a), '--compare-bundle', str(compare_b),
         '--output', str(compare_b / 'out.md')], capsys)
    assert status == 2
    assert 'output_inside_attempt_directory' in err
    assert not (compare_b / 'out.md').exists()
