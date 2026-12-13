"""Sortie/hold/stall measurement from the spooled speedrun logs (synthetic data)."""
from __future__ import annotations

import gzip
import itertools
import json
import os

import pytest

from docich.hanjuku_speedrun.rta import report, report_segments, spool, store

BASE_MS = 1_700_000_000_000
BASE_S = BASE_MS // 1000
RUNTIME = 'g1-abc123'
ATTEMPT = 'a0001-' + RUNTIME
PRESS = [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}]
FIELDS = ('sorties', 'sortie_failures', 'hold_ms', 'stall_ms')
DEAD_PID = 999_999_999


@pytest.fixture(autouse=True)
def _production_environment(monkeypatch):
    monkeypatch.delenv(store.ENVIRONMENT_ENV, raising=False)
    monkeypatch.delenv(store.DATA_DIR_ENV, raising=False)


def write_timer(data_dir, *, env='soren', ended_s=1_000, generation=1):
    """Two segments: 0-100 s and 100-1000 s."""
    data_dir.mkdir(parents=True, exist_ok=True)
    document = {
        'attempt_id': ATTEMPT,
        'attempt_no': 1,
        'runtime_id': RUNTIME,
        'env': env,
        'status': 'dnf',
        'result': 'dnf',
        'started_at_ms': BASE_MS,
        'ended_at_ms': BASE_MS + ended_s * 1000,
        'total_ms': ended_s * 1000,
        'splits': [
            {'index': 0, 'end_index': 0, 'segment_ms': 100_000,
             'cumulative_ms': 100_000},
            {'index': 1, 'end_index': 1, 'segment_ms': 900_000,
             'cumulative_ms': 1_000_000},
        ],
    }
    if generation is not None:
        document['generation'] = generation
    (data_dir / 'timer.json').write_text(json.dumps(document), encoding='utf-8')


def identity(generation=1, runtime_id=RUNTIME, game='hanjuku-speedrun'):
    return {'game': game, 'runtime_id': runtime_id, 'generation': generation,
            'lease_id': 'lease'}


def plan(second, actions=(), *, generation=1, reasons=()):
    return {'schema': 1, 'event': 'action_plan', 'at': BASE_S + second,
            **identity(generation),
            'decision_id': f'{RUNTIME}:{generation}:{second}',
            'planned_actions': list(actions), 'reason_decisions': list(reasons)}


def decision(second, name, step, **extra):
    row = {'schema': 1, 'event': 'decision', 'at': BASE_S + second,
           **identity(), 'decision_id': f'{RUNTIME}:1:{second}',
           'decision': name, 'chart_step': step}
    row.update(extra)
    return row


def observation(second, unchanged, *, playing=True):
    return {'event': 'observation', 'at': BASE_S + second,
            'frame_sha256': f'frame-{second}', 'playing': playing,
            'frame_unchanged_seconds': unchanged}


def gzip_deterministic(data):
    return gzip.compress(data, mtime=0)


def encode(rows):
    return ''.join(
        json.dumps(row, separators=(',', ':'), sort_keys=True) + '\n'
        for row in rows).encode('utf-8')


def spool_path(data_dir):
    path = spool.spool_dir_in(data_dir, ATTEMPT)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_logs(data_dir, decisions=(), events=()):
    directory = spool_path(data_dir)
    (directory / 'decisions-0001.jsonl').write_bytes(
        encode(decisions or [plan(0, PRESS)]))
    (directory / 'events-0001.jsonl').write_bytes(
        encode(events or [observation(0, 0)]))
    return directory


def compute(data_dir):
    return report_segments.compute_segments_at(data_dir, ATTEMPT)


def values(document, field):
    return [segment[field] for segment in document['segments']]


def assert_unmeasured(document, reason):
    assert document['measurement'] == {'logs': reason, 'llm': 'deferred'}
    for field in FIELDS + ('llm_wait_ms',):
        assert values(document, field) == [None, None], field


def test_sorties_skip_moves_and_count_each_step_once(tmp_path):
    write_timer(tmp_path)
    write_logs(tmp_path, decisions=[
        plan(0, PRESS),
        decision(10, 'order_start', 'M', purpose='move'),
        decision(20, 'order_launched', 'M'),
        decision(30, 'order_start', 'A', purpose=None),
        decision(40, 'order_launched_unconfirmed', 'A'),
        # Confirmed later, in the next segment: still the same sortie.
        decision(150, 'order_launched', 'A'),
        decision(160, 'order_start', 'B', purpose='attack'),
        decision(200, 'order_launched', 'B'),
        decision(210, 'order_launched', 'B'),
        # Its order_start was lost with an older log: counted.
        decision(230, 'order_launched', 'C'),
    ])
    document = compute(tmp_path)
    assert document['measurement'] == {'logs': 'ok', 'llm': 'deferred'}
    assert values(document, 'sorties') == [1, 2]
    assert values(document, 'sortie_failures') == [0, 0]
    assert values(document, 'llm_wait_ms') == [None, None]


def test_every_order_failed_record_counts_and_only_from_decisions(tmp_path):
    write_timer(tmp_path)
    write_logs(
        tmp_path,
        decisions=[
            plan(0, PRESS, reasons=['order_failed', 'order_launched']),
            decision(50, 'order_failed', 'A'),
            decision(60, 'order_failed', 'A'),
            decision(300, 'order_failed', 'B'),
        ],
        events=[
            observation(0, 0),
            # The events log mirrors sortie decisions; they are not counted.
            {'event': 'sortie_decision', 'at': BASE_S + 70, **identity(),
             'decision': 'order_failed', 'chart_step': 'A'},
        ])
    document = compute(tmp_path)
    assert values(document, 'sortie_failures') == [2, 1]
    assert values(document, 'sorties') == [0, 0]


def test_hold_is_capped_and_does_not_cross_a_generation(tmp_path):
    # No generation on the attempt, so both generations belong to it.
    write_timer(tmp_path, generation=None)
    write_logs(tmp_path, decisions=[
        plan(0),
        plan(0),                          # repeated row of one decision
        plan(10, PRESS),
        plan(20),                         # 40 s gap: capped at 30 s
        plan(60, PRESS),
        plan(70),                         # next plan is another generation
        plan(75, generation=2),           # 5 s
        plan(80, PRESS, generation=2),
        plan(95, generation=2),           # 10 s, charged to where it began
        plan(105, PRESS, generation=2),
        plan(120, generation=2),          # last row: no end is known
    ])
    assert values(compute(tmp_path), 'hold_ms') == [55_000, 0]


def test_stall_adds_the_whole_length_of_episodes_over_a_minute(tmp_path):
    write_timer(tmp_path)
    write_logs(tmp_path, events=[
        observation(1, 30),
        observation(2, 59),               # never reaches 60 s
        observation(3, 0),
        observation(20, 61),              # 61 s
        observation(30, 15),
        observation(40, 0),
        observation(400, 300),            # 300 s
        observation(500, 70),
        observation(510, 80),             # 80 s, closed by not playing
        observation(520, 200, playing=False),
        observation(530, 65),             # 65 s
        observation(530, 65),             # repeated row
    ])
    assert values(compute(tmp_path), 'stall_ms') == [61_000, 445_000]


def test_rows_outside_the_window_or_of_another_runtime_are_ignored(tmp_path):
    write_timer(tmp_path)
    foreign = [
        {**decision(55, 'order_launched', 'X'), **identity(runtime_id='g9-other')},
        {**decision(56, 'order_launched', 'Y'), **identity(generation=2)},
        {**decision(57, 'order_failed', 'Z'), **identity(game='hanjuku-hero')},
    ]
    # An earlier attempt of the same runtime, and a driver restarted after the
    # end, leave rows with the same identity: normal, not a clock problem.
    write_logs(
        tmp_path,
        decisions=[
            plan(-100), decision(-90, 'order_launched', 'old'),
            decision(-80, 'order_failed', 'old'),
            plan(0, PRESS),
            decision(50, 'order_launched', 'A'),
            *foreign,
            plan(1_100), plan(1_110, PRESS),
            decision(1_120, 'order_launched', 'late'),
        ],
        events=[observation(-50, 500), observation(0, 0),
                observation(1_100, 900)])
    document = compute(tmp_path)
    assert document['measurement']['logs'] == 'ok'
    assert values(document, 'sorties') == [1, 0]
    assert values(document, 'sortie_failures') == [0, 0]
    assert values(document, 'hold_ms') == [0, 0]
    assert values(document, 'stall_ms') == [0, 0]


@pytest.mark.parametrize('offset, expected', [(0, 300_000), (1.5, 300_000), (10, 0)])
def test_the_terminal_stall_row_at_the_end_is_counted(tmp_path, offset, expected):
    write_timer(tmp_path, ended_s=400)
    write_logs(tmp_path, events=[observation(400 + offset, 300.0)])
    assert values(compute(tmp_path), 'stall_ms') == [0, expected]


def sortie_rows():
    return [plan(0, PRESS), decision(50, 'order_failed', 'A')]


def test_plain_log_wins_over_a_partial_gzip(tmp_path):
    write_timer(tmp_path)
    directory = write_logs(tmp_path, decisions=sortie_rows())
    (directory / 'decisions-0001.jsonl.gz').write_bytes(
        gzip_deterministic(encode(sortie_rows()))[:20])
    (directory / 'decisions-0001.jsonl.gz.lock').write_text(str(os.getpid()))
    document = compute(tmp_path)
    assert document['measurement']['logs'] == 'ok'
    assert values(document, 'sortie_failures') == [1, 0]


def compressed_only(tmp_path, data):
    write_timer(tmp_path)
    directory = write_logs(tmp_path)
    (directory / 'decisions-0001.jsonl').unlink()
    (directory / 'decisions-0001.jsonl.gz').write_bytes(data)
    return directory


@pytest.mark.parametrize('lock_pid', [None, DEAD_PID])
def test_compressed_log_is_read_with_or_without_a_stale_lock(tmp_path, lock_pid):
    directory = compressed_only(tmp_path, gzip_deterministic(encode(sortie_rows())))
    lock = directory / 'decisions-0001.jsonl.gz.lock'
    if lock_pid is not None:
        lock.write_text(str(lock_pid))
    document = compute(tmp_path)
    assert document['measurement']['logs'] == 'ok'
    assert values(document, 'sortie_failures') == [1, 0]
    # The offline reader never reaps locks.
    assert lock.exists() is (lock_pid is not None)


def test_compressed_log_with_a_running_gzip_is_not_read(tmp_path):
    directory = compressed_only(tmp_path, gzip_deterministic(encode(sortie_rows())))
    (directory / 'decisions-0001.jsonl.gz.lock').write_text(str(os.getpid()))
    assert_unmeasured(compute(tmp_path), 'read_error')


@pytest.mark.parametrize('data', [
    gzip_deterministic(encode(sortie_rows()))[:-12],
    b'not gzip at all',
    gzip_deterministic(b'{"event":"action_plan",broken\n'),
    gzip_deterministic(b'\xff\xfe\n'),
])
def test_a_damaged_log_leaves_every_measurement_null(tmp_path, data):
    compressed_only(tmp_path, data)
    assert_unmeasured(compute(tmp_path), 'read_error')


def test_an_oversized_line_is_a_read_error(tmp_path, monkeypatch):
    monkeypatch.setattr(report_segments, 'MAX_LOG_LINE_CHARS', 16)
    write_timer(tmp_path)
    write_logs(tmp_path)
    assert_unmeasured(compute(tmp_path), 'read_error')


@pytest.mark.parametrize('text', [
    json.dumps({'types': {'logs': {'files': 1, 'bytes': 10}}}),
    '{broken',
])
def test_dropped_logs_keep_only_the_trace_measurements(tmp_path, text):
    write_timer(tmp_path)
    directory = write_logs(tmp_path)
    (directory / 'trace.jsonl').write_bytes(encode([
        {'elapsed_ms': 1_000, 'phase': 'field', 'battles_started': 1},
        {'elapsed_ms': 4_000, 'phase': 'field', 'battles_started': 3},
    ]))
    (directory / 'dropped.json').write_text(text)
    document = compute(tmp_path)
    assert_unmeasured(document, 'dropped')
    assert document['segments'][0]['battles'] == 2
    assert document['segments'][0]['phase_ms']['field'] > 0


def test_dropped_frames_alone_do_not_block_the_measurement(tmp_path):
    write_timer(tmp_path)
    directory = write_logs(tmp_path)
    (directory / 'dropped.json').write_text(json.dumps({'types': {
        'frames': {'files': 3, 'bytes': 30}, 'logs': {'files': 0, 'bytes': 0}}}))
    assert compute(tmp_path)['measurement']['logs'] == 'ok'


@pytest.mark.parametrize('decisions', [
    [plan(121, PRESS)],
    [decision(10, 'order_launched', 'A')],
])
def test_a_missing_beginning_of_the_logs_is_dropped(tmp_path, decisions):
    write_timer(tmp_path)
    write_logs(tmp_path, decisions=decisions)
    assert_unmeasured(compute(tmp_path), 'dropped')


def test_a_local_attempt_is_not_measured(tmp_path):
    write_timer(tmp_path, env='local')
    write_logs(tmp_path)
    assert_unmeasured(compute(tmp_path), 'local_clock')


@pytest.mark.parametrize('missing', [
    ['decisions-0001.jsonl'],
    ['events-0001.jsonl'],
    ['decisions-0001.jsonl', 'events-0001.jsonl'],
])
def test_missing_logs_are_absent(tmp_path, missing):
    write_timer(tmp_path)
    directory = write_logs(tmp_path)
    for name in missing:
        (directory / name).unlink()
    assert_unmeasured(compute(tmp_path), 'absent')


def test_line_cap_is_a_budget_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(report_segments, 'MAX_LOG_LINES', 1)
    write_timer(tmp_path)
    write_logs(tmp_path)
    assert_unmeasured(compute(tmp_path), 'budget')


def test_only_the_teardown_build_has_a_deadline(tmp_path, monkeypatch):
    runtime = tmp_path / 'run-soren-live' / 'runtimes' / RUNTIME
    runtime.mkdir(parents=True)
    data_dir = store.data_dir(runtime)
    write_timer(data_dir)
    write_logs(data_dir)
    # Every clock reading is 100 s after the previous one.
    monkeypatch.setattr(report_segments, '_clock',
                        itertools.count(0, 100).__next__)
    assert_unmeasured(report_segments.build_segments(runtime, ATTEMPT), 'budget')
    assert compute(data_dir)['measurement']['logs'] == 'ok'
    rebuilt = report_segments.build_segments_at(data_dir, ATTEMPT)
    assert rebuilt['measurement']['logs'] == 'ok'


def test_finalize_logs_measures_the_runtime_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(spool, 'compress_pending', lambda *_args: 0)
    runtime = tmp_path / 'run-soren-live' / 'runtimes' / RUNTIME
    runtime.mkdir(parents=True)
    write_timer(store.data_dir(runtime))
    (runtime / 'hanjuku_decisions.previous.jsonl').write_bytes(encode([
        plan(0), plan(10, PRESS),
        decision(20, 'order_start', 'A'),
    ]))
    (runtime / 'hanjuku_decisions.jsonl').write_bytes(encode([
        decision(30, 'order_launched', 'A'),
    ]))
    (runtime / 'hanjuku_events.jsonl').write_bytes(encode([observation(40, 90)]))
    assert spool.finalize_logs(runtime, ATTEMPT) is True
    document = json.loads(
        report_segments.segments_path(runtime, ATTEMPT).read_text())
    assert document['measurement']['logs'] == 'ok'
    assert values(document, 'sorties') == [1, 0]
    assert values(document, 'hold_ms') == [10_000, 0]
    assert values(document, 'stall_ms') == [90_000, 0]


def snapshot(root):
    return {path.relative_to(root).as_posix():
            (path.stat().st_mtime_ns,
             path.read_bytes() if path.is_file() else None)
            for path in sorted(root.rglob('*'))}


def test_offline_measurement_writes_nothing(tmp_path):
    directory = compressed_only(tmp_path, gzip_deterministic(encode(sortie_rows())))
    (directory / 'decisions-0001.jsonl.gz.lock').write_text(str(DEAD_PID))
    before = snapshot(tmp_path)
    assert compute(tmp_path)['measurement']['logs'] == 'ok'
    assert snapshot(tmp_path) == before


def report_bundle(root, attempt_id, measured, *, logs='ok'):
    root.mkdir(parents=True)
    segment = {'index': 0, 'end_index': 0, 'segment_ms': 10_000,
               'cumulative_ms': 10_000, 'phase_ms': {}, 'observations': 1,
               'llm_wait_ms': None, **dict(zip(FIELDS, measured))}
    document = {'schema': 1, 'attempt_id': attempt_id, 'segments': [segment]}
    if logs is not None:
        document['measurement'] = {'logs': logs, 'llm': 'deferred'}
    (root / 'segments.json').write_text(json.dumps(document), encoding='utf-8')
    return str(root)


def run_report(args, capsys):
    status = report.run(args)
    captured = capsys.readouterr()
    assert status == 0, captured.err
    return captured.out


def test_report_shows_the_measured_columns_and_failures(tmp_path, capsys):
    root = report_bundle(tmp_path / 'a', 'a1', (3, 2, 4_000, 61_000))
    out = run_report(['--attempt', 'a1', '--bundle', root], capsys)
    assert '| 出撃 | 出撃失敗 | 保留 | 停滞 | LLM待ち |' in out
    assert '| 3 | 2 | 0:00:04.000 | 0:01:01.000 | —（未計測） |' in out
    assert 'は未計測:' not in out
    failures = out.split('### 出撃の失敗', 1)[1]
    assert '| 1話 | 2 | 3 |' in failures


@pytest.mark.parametrize('logs, reason', [
    *report.UNMEASURED_REASONS.items(),
    (None, report.OLD_SEGMENTS_REASON),
    ('surprise-code', report.UNKNOWN_REASON),
])
def test_report_explains_why_values_are_missing(tmp_path, capsys, logs, reason):
    root = report_bundle(tmp_path / 'a', 'a1', (None,) * 4, logs=logs)
    out = run_report(['--attempt', 'a1', '--bundle', root], capsys)
    assert f'出撃・出撃失敗・保留・停滞は未計測: {reason}。' in out
    assert f'### 出撃の失敗\n\n—（未計測）（{reason}）' in out
    assert 'surprise-code' not in out


def test_report_compares_the_measured_values(tmp_path, capsys):
    a = report_bundle(tmp_path / 'a', 'a1', (3, 2, 4_000, 61_000))
    b = report_bundle(tmp_path / 'b', 'b1', (1, 0, 1_000, None))
    out = run_report(['--attempt', 'a1', '--bundle', a,
                      '--compare', 'b1', '--compare-bundle', b], capsys)
    section = out.split('## 区間ごとの差', 1)[1].split('## 対象 A の概要', 1)[0]
    assert '| 出撃の差 | 出撃失敗の差 | 保留の差 | 停滞の差 |' in section
    assert '| +2 | +2 | +0:00:03.000 | —（未計測） |' in section
