"""No-forward-progress alert for actual play (docich#5884).

The corner owns the clock: only resting observations while playing advance it,
and only a higher cleared count, a never-before-held castle name, or a first
chart order launch resets it.  The counter and baselines live under the state
directory so a resume generation can carry them.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich import hanjuku_chart
from docich import hanjuku_progress_stall as stall
from docich.hanjuku import fault_issue, month_audit as audit

IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g999-abcdef01',
            'generation': 999, 'lease_id': 'lease-progress'}
NEXT_IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1000-abcdef02',
                 'generation': 1000, 'lease_id': 'lease-progress-2'}
RUN = {'playing': True, 'gameplay_seen': True, 'phase': 'field',
       'terminal_reason': None, 'terminal_candidate': None}


def _bot(*, chapter=4, captured=(), orders=None, evidence=None,
         month='1-1', trace=IDENTITY, stats=None):
    policy = {
        'chapter': chapter,
        'month': month,
        'captured': list(captured),
        'plan': {'orders': dict(orders or {})},
        'stats': dict(stats or {}),
    }
    if evidence is not None:
        policy['chapter_evidence'] = evidence
    return {'decision_trace': dict(trace), 'policy': policy, 'bot_version': 'v-test'}


def _runtime(state_dir: Path, identity=IDENTITY):
    path = state_dir / 'runtimes' / identity['runtime_id']
    path.mkdir(parents=True, exist_ok=True)
    return path


def _tick(state_dir, runtime, bot, now, identity=IDENTITY, **run):
    merged = dict(RUN)
    merged.update(run)
    return stall.tick(SimpleNamespace(state_dir=state_dir), 'hanjuku-hero',
                      runtime, merged, identity, bot, now=now)


def _state(state_dir: Path):
    return json.loads((state_dir / stall.FILE).read_text(encoding='utf-8'))


def _seed_state(state_dir: Path, identity=IDENTITY, **overrides):
    values = {
        'schema': stall.SCHEMA,
        'game': stall.GAME,
        'runtime_id': identity['runtime_id'],
        'generation': identity['generation'],
        'accumulated_s': 0.0,
        'last_wall': 0.0,
        'cleared_max': 0,
        'chapters': {'4': {'castles': [], 'orders': []}},
        'latch': None,
        'last_progress': None,
        'generations': [identity['generation']],
        'updated_at': 0.0,
    }
    values.update(overrides)
    (state_dir / stall.FILE).write_text(json.dumps(values), encoding='utf-8')


# --- no clock movement ----------------------------------------------------

def test_playing_false_does_not_advance_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 1800, playing=False)
    assert _state(tmp_path)['accumulated_s'] == 0


def test_gameplay_not_seen_does_not_advance_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 1800, gameplay_seen=False)
    assert _state(tmp_path)['accumulated_s'] == 0


def test_observation_gap_over_fifteen_seconds_is_not_counted(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 16)
    assert _state(tmp_path)['accumulated_s'] == 0
    _tick(tmp_path, runtime, _bot(), 26)
    assert _state(tmp_path)['accumulated_s'] == 10


def test_a_missing_bot_snapshot_does_not_move_or_reset_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 10)
    before = _state(tmp_path)['accumulated_s']
    assert before == 10
    assert _tick(tmp_path, runtime, None, 20)['status'] == 'bot_unavailable'
    assert _state(tmp_path)['accumulated_s'] == before


def test_trace_identity_mismatch_does_not_move_or_reset_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 10)
    assert _state(tmp_path)['accumulated_s'] == 10
    other = dict(IDENTITY, lease_id='another-lease')
    _tick(tmp_path, runtime, _bot(trace=other), 20)
    assert _state(tmp_path)['accumulated_s'] == 10


def test_missing_policy_does_not_move_or_reset_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 10)
    assert _state(tmp_path)['accumulated_s'] == 10
    _tick(tmp_path, runtime, {'decision_trace': dict(IDENTITY)}, 20)
    assert _state(tmp_path)['accumulated_s'] == 10


# --- not progress ---------------------------------------------------------

def test_losing_and_retaking_a_castle_is_not_progress(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(captured=['A', 'B']), 0)
    _tick(tmp_path, runtime, _bot(captured=['A']), 10)
    result = _tick(tmp_path, runtime, _bot(captured=['A', 'B']), 20)
    assert result['progress'] is None
    assert _state(tmp_path)['accumulated_s'] == 20


def test_retaking_the_home_castle_is_not_progress(tmp_path):
    # The home castle is owned from the start and normally absent from
    # ``captured``; a recapture appends its name, which is not a first capture.
    home = hanjuku_chart.home_castle(1)
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(chapter=1, captured=['A']), 0)
    _tick(tmp_path, runtime, _bot(chapter=1, captured=['A']), 10)
    result = _tick(tmp_path, runtime, _bot(chapter=1, captured=['A', home]), 20)
    assert result['progress'] is None
    assert _state(tmp_path)['accumulated_s'] == 20


def test_home_castle_in_the_first_baseline_is_not_progress(tmp_path):
    home = hanjuku_chart.home_castle(1)
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(chapter=2, captured=['A']), 0)
    _tick(tmp_path, runtime, _bot(chapter=1, captured=['A']), 10)
    result = _tick(tmp_path, runtime, _bot(chapter=1, captured=['A', home]), 20)
    assert result['progress'] is None


def test_a_pause_does_not_add_the_paused_gap_on_resume(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(), 0)
    _tick(tmp_path, runtime, _bot(), 10)
    assert _state(tmp_path)['accumulated_s'] == 10
    _tick(tmp_path, runtime, _bot(), 14, playing=False)
    _tick(tmp_path, runtime, _bot(), 20)
    # The first active observation after the pause only starts a new interval.
    assert _state(tmp_path)['accumulated_s'] == 10
    _tick(tmp_path, runtime, _bot(), 26)
    assert _state(tmp_path)['accumulated_s'] == 16


def test_a_chapter_rollback_is_not_progress(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(chapter=3, evidence='castle'), 0)
    result = _tick(tmp_path, runtime, _bot(chapter=2, evidence='castle'), 10)
    assert result['progress'] is None
    assert _state(tmp_path)['accumulated_s'] == 10


def test_mechanical_step_ids_are_not_progress(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(chapter=1, orders={'_mechanical_step_1': 'launched'}), 0)
    result = _tick(tmp_path, runtime,
                   _bot(chapter=1, orders={'_mechanical_step_2': 'launched'}), 10)
    assert result['progress'] is None
    assert _state(tmp_path)['accumulated_s'] == 10


def test_month_passage_and_losses_are_diagnostics_only(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(month='1-1', stats={'losses': 0}), 0)
    result = _tick(tmp_path, runtime,
                   _bot(month='1-2', stats={'losses': 3}), 10)
    assert result['progress'] is None
    assert _state(tmp_path)['accumulated_s'] == 10


# --- progress -------------------------------------------------------------

def test_a_new_castle_resets_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(captured=['A']), 0)
    result = _tick(tmp_path, runtime, _bot(captured=['A', 'B']), 10)
    assert result['progress'] == 'castle'
    assert _state(tmp_path)['accumulated_s'] == 0


def test_a_higher_cleared_count_resets_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    _tick(tmp_path, runtime, _bot(chapter=2, captured=['A']), 0)
    result = _tick(tmp_path, runtime,
                   _bot(chapter=2, captured=['A'], evidence='castle'), 10)
    assert result['progress'] == 'cleared'
    assert _state(tmp_path)['accumulated_s'] == 0


def test_the_first_launch_of_a_chart_order_resets_the_clock(tmp_path):
    runtime = _runtime(tmp_path)
    step = hanjuku_chart.orders(4)[0]['step']
    _tick(tmp_path, runtime, _bot(orders={}), 0)
    result = _tick(tmp_path, runtime, _bot(orders={step: 'launched'}), 10)
    assert result['progress'] == 'chart_step'
    assert _state(tmp_path)['accumulated_s'] == 0


# --- one alert per episode, repeat after six hours of play ----------------

def test_thirty_minutes_of_play_files_exactly_one_incident(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(stall.fault_issue, 'note_fault',
                        lambda *a, **kw: calls.append(kw) or {'status': 'reported'})
    runtime = _runtime(tmp_path)
    for now in range(0, 1801, 15):
        _tick(tmp_path, runtime, _bot(), now)
    assert len(calls) == 1
    called = calls[0]
    assert called['kind'] == fault_issue.KIND_PROGRESS_STALL
    assert called['signature'] == 'progress_stall:ch4'
    assert isinstance(called['detail'], str) and called['detail']
    assert called['threshold'] == 1
    # Elapsed since this episode started: ignores the previous episode's
    # reported_at while still suppressing a duplicate of this one.
    assert called['cooldown'] == 1800.0
    assert called['progress']['accumulated_s'] == 1800.0
    assert called['progress']['chapter'] == 4
    assert called['progress']['month'] == '1-1'
    # A later tick in the same episode must not file again.
    _tick(tmp_path, runtime, _bot(), 1815)
    _tick(tmp_path, runtime, _bot(), 1830)
    assert len(calls) == 1


def test_one_episode_latches_and_repeats_after_six_hours_of_play(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(stall.fault_issue, 'note_fault',
                        lambda *a, **kw: calls.append(kw) or {'status': 'reported'})
    runtime = _runtime(tmp_path)
    _seed_state(tmp_path, accumulated_s=23399.0, last_wall=0.0,
                latch={'signature': 'progress_stall:ch4', 'chapter': 4,
                       'reported': True, 'reported_at': 0.0,
                       'accumulated_s': 1800.0, 'next_report_at': 23400.0})
    _tick(tmp_path, runtime, _bot(), 1)
    assert len(calls) == 1
    assert calls[0]['cooldown'] == 21600
    assert _state(tmp_path)['latch']['next_report_at'] == 45000.0
    _tick(tmp_path, runtime, _bot(), 2)
    assert len(calls) == 1


def test_cooldowns_match_the_six_hour_repeat(tmp_path):
    assert fault_issue.PROGRESS_STALL_COOLDOWN_SECONDS == 6 * 3600
    assert audit.COMMENT_COOLDOWN_BY_KIND['progress_stall'] == 21600


def test_a_failed_filing_is_not_marked_reported(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(stall.fault_issue, 'note_fault',
                        lambda *a, **kw: calls.append(kw) or {'status': 'fault_write_failed'})
    runtime = _runtime(tmp_path)
    for now in range(0, 1801, 15):
        _tick(tmp_path, runtime, _bot(), now)
    assert len(calls) == 1
    latch = _state(tmp_path)['latch']
    assert latch['reported'] is False
    assert latch['next_report_at'] == 2100.0
    for now in range(1815, 2100, 15):
        _tick(tmp_path, runtime, _bot(), now)
    assert len(calls) == 1
    _tick(tmp_path, runtime, _bot(), 2100)
    assert len(calls) == 2


def test_a_state_save_failure_does_not_file_the_same_episode_twice(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    runtime = _runtime(tmp_path)
    for now in range(0, 1791, 15):
        _tick(tmp_path, runtime, _bot(), now)
    state = _state(tmp_path)
    state['accumulated_s'] = 1799.0
    state['last_wall'] = 1799.0
    (tmp_path / stall.FILE).write_text(json.dumps(state), encoding='utf-8')

    def fail(*args, **kwargs):
        raise OSError('state disk full')

    monkeypatch.setattr(stall, 'atomic_write_json', fail)
    _tick(tmp_path, runtime, _bot(), 1800)
    assert len(audit.load_incidents(runtime)) == 1
    # The latch could not be persisted, but the episode-start cooldown still
    # keeps the incident from being filed again by the next ticks.
    for now in (1801, 1802, 1803, 1810):
        _tick(tmp_path, runtime, _bot(), now)
    assert len(audit.load_incidents(runtime)) == 1


def test_a_real_note_fault_rearms_a_second_episode_after_progress(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    runtime = _runtime(tmp_path)
    for now in range(0, 1801, 15):
        _tick(tmp_path, runtime, _bot(captured=['A']), now)
    incidents = audit.load_incidents(runtime)
    assert len(incidents) == 1
    assert incidents[0]['kind'] == 'progress_stall'
    assert '前進（章・城・チャート）を観測しない' in incidents[0]['confidence_reasons'][0]
    # Same episode: less than six hours of play adds no incident.
    for now in range(1815, 3601, 15):
        _tick(tmp_path, runtime, _bot(captured=['A']), now)
    assert len(audit.load_incidents(runtime)) == 1
    # New castle re-arms the clock; a second 30 minutes is a new episode and
    # must not be suppressed by the first incident's reported_at cooldown.
    _tick(tmp_path, runtime, _bot(captured=['A', 'B']), 3615)
    for now in range(3630, 5416, 15):
        _tick(tmp_path, runtime, _bot(captured=['A', 'B']), now)
    incidents = audit.load_incidents(runtime)
    assert len(incidents) == 2
    assert incidents[1]['created_at'] == 5415.0
    faults = json.loads((runtime / fault_issue.FAULTS_FILE).read_text(encoding='utf-8'))
    assert faults['entries']['progress_stall:ch4']['reported_at'] == 5415.0


# --- persistence across a resume generation -------------------------------

def test_a_resume_generation_carries_the_accumulated_play(tmp_path):
    _seed_state(tmp_path, accumulated_s=600.0, last_wall=600.0)
    newer = _runtime(tmp_path, NEXT_IDENTITY)
    (newer / 'hanjuku_resume.json').write_text(json.dumps({
        'schema': 1, 'status': 'verified', 'request_id': 'r',
        'start_mode': 'resume',
        'source_boundary': {'outcome': 'screen_stalled',
                            'runtime_id': IDENTITY['runtime_id'],
                            'generation': IDENTITY['generation']},
    }), encoding='utf-8')
    _tick(tmp_path, newer, _bot(trace=NEXT_IDENTITY), 610, identity=NEXT_IDENTITY)
    state = _state(tmp_path)
    assert state['runtime_id'] == NEXT_IDENTITY['runtime_id']
    assert state['accumulated_s'] == 600  # cross-runtime gap is not play
    assert state['generations'] == [999, 1000]


def test_resume_from_another_runtime_does_not_carry(tmp_path):
    saved = {'game': 'hanjuku-hero', 'runtime_id': 'g11-abcdef11',
             'generation': 11, 'lease_id': 'lease-11'}
    source = {'game': 'hanjuku-hero', 'runtime_id': 'g10-abcdef10',
              'generation': 10, 'lease_id': 'lease-10'}
    resumed = {'game': 'hanjuku-hero', 'runtime_id': 'g12-abcdef12',
               'generation': 12, 'lease_id': 'lease-12'}
    _seed_state(tmp_path, identity=saved, accumulated_s=1500.0, last_wall=1500.0,
                chapters={'1': {'castles': ['A'], 'orders': []},
                          '4': {'castles': ['B'], 'orders': []}})
    newer = _runtime(tmp_path, resumed)
    (newer / 'hanjuku_resume.json').write_text(json.dumps({
        'schema': 1, 'status': 'verified', 'request_id': 'r',
        'start_mode': 'resume',
        'source_boundary': {'outcome': 'screen_stalled',
                            'runtime_id': source['runtime_id'],
                            'generation': source['generation']},
    }), encoding='utf-8')
    _tick(tmp_path, newer, _bot(trace=resumed), 1510, identity=resumed)
    state = _state(tmp_path)
    assert state['accumulated_s'] == 0
    assert set(state['chapters']) == {'4'}


@pytest.mark.parametrize('receipt', [
    {'start_mode': 'fresh', 'source_boundary': {'outcome': 'suspended'}},
    {'start_mode': 'fresh', 'source_boundary': None},
    {'start_mode': 'fresh', 'source_boundary': {'outcome': 'manual_forced_stop'}},
    {'start_mode': 'fresh', 'source_boundary': {'outcome': 'game_over'}},
    {'start_mode': 'fresh', 'new_game': True},
    {'start_mode': 'resume', 'new_game': True},
    {},
])
def test_fresh_boots_and_missing_receipts_reset_the_accumulation(tmp_path, receipt):
    _seed_state(tmp_path, accumulated_s=600.0, last_wall=600.0)
    newer = _runtime(tmp_path, NEXT_IDENTITY)
    (newer / 'hanjuku_resume.json').write_text(
        json.dumps({'schema': 1, 'status': 'verified', **receipt}), encoding='utf-8')
    _tick(tmp_path, newer, _bot(trace=NEXT_IDENTITY), 610, identity=NEXT_IDENTITY)
    assert _state(tmp_path)['accumulated_s'] == 0


def test_a_generation_not_ahead_of_the_saved_one_resets(tmp_path):
    _seed_state(tmp_path, identity=NEXT_IDENTITY, accumulated_s=600.0, last_wall=600.0)
    older = _runtime(tmp_path, IDENTITY)
    _tick(tmp_path, older, _bot(), 610)
    state = _state(tmp_path)
    assert state['accumulated_s'] == 0
    assert state['runtime_id'] == IDENTITY['runtime_id']


def test_a_runtime_without_a_resume_receipt_resets(tmp_path):
    _seed_state(tmp_path, accumulated_s=600.0, last_wall=600.0)
    newer = _runtime(tmp_path, NEXT_IDENTITY)
    _tick(tmp_path, newer, _bot(trace=NEXT_IDENTITY), 610, identity=NEXT_IDENTITY)
    assert _state(tmp_path)['accumulated_s'] == 0


def test_not_original_game_does_nothing(tmp_path):
    result = stall.tick(SimpleNamespace(state_dir=tmp_path), 'hanjuku-speedrun',
                        _runtime(tmp_path), RUN, IDENTITY, _bot(), now=0)
    assert result['status'] == 'not_original'
    assert not (tmp_path / stall.FILE).exists()


def test_a_chart_order_in_an_abolished_chapter_is_not_progress(tmp_path, monkeypatch):
    monkeypatch.delenv(hanjuku_chart.SPEEDRUN_CHART_ENV, raising=False)
    runtime = _runtime(tmp_path)
    step = hanjuku_chart.all_orders(3)[0]['step']
    assert hanjuku_chart.speedrun_enabled(3) is False
    _tick(tmp_path, runtime, _bot(chapter=3, orders={}), 0)
    result = _tick(tmp_path, runtime, _bot(chapter=3, orders={step: 'launched'}), 10)
    assert result['progress'] is None
    assert _state(tmp_path)['accumulated_s'] == 10


# --- integration ----------------------------------------------------------

def test_the_incident_body_carries_the_progress_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    runtime = _runtime(tmp_path)
    for now in range(0, 1801, 15):
        _tick(tmp_path, runtime, _bot(captured=['A'], stats={'wins': 4, 'losses': 1}), now)
    result = audit.file_issue(runtime, dry_run=True)
    assert result['status'] == 'dry_run'
    assert '実プレイ30分間進捗なし' in result['title']
    assert 'ch4' in result['title']
    assert '実プレイ累積: 1800' in result['body']
    assert '- 詳細:' in result['body']
    assert '実プレイ1800秒間' in result['body']
    assert '保持した城' in result['body']
    assert '最後の前進' in result['body']
    assert 'progress_stall' in result['body']
