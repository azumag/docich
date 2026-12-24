"""docich#7840 follow-up: observation-entry markers and month-audit gap attribution.

A multi-minute gap means observe() was never invoked (upstream starvation),
was entered and never returned (an in-observe hang), or returned while the
downstream brain/audit stalled. Entry markers are written before the heavy
work and completions at the end, so comparing both streams at the moment the
gap closes classifies all three.
"""
from __future__ import annotations

import json

from docich.hanjuku_speedrun import hanjuku_run
from docich.hanjuku_speedrun.hanjuku import month_audit
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame

IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g998-gapattr',
            'generation': 998, 'lease_id': 'lease-gap'}


def _frame(seed: int = 7) -> Frame:
    return Frame(256, 224, bytes([seed % 251]) * (256 * 224 * 3))


def _prime(runtime, **extra):
    state = {**IDENTITY, 'frame_sha256': _frame(1).digest(), 'phase': 'dialogue',
             'name_entered': True, 'gameplay_seen': True, 'playing': True,
             'observations': 5, 'observed_monotonic': 1000.0, 'observed_at': 1000.0,
             'last_input_monotonic': 999.0, 'last_input_observations': 5}
    state.update(extra)
    (runtime / 'hanjuku_run.json').write_text(json.dumps(state))
    return state


def _entries(runtime):
    path = runtime / 'hanjuku_observe_entries.jsonl'
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_observe_writes_an_entry_marker_before_the_work(tmp_path):
    state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(), now=1001.0, wall=1001.0)
    assert state['observations'] == 1
    rows = _entries(tmp_path)
    assert len(rows) == 1
    assert rows[0]['event'] == 'observe_entry'
    assert rows[0]['at'] == 1001.0
    assert rows[0]['generation'] == 998


def test_the_completion_event_carries_the_generation(tmp_path):
    hanjuku_run.observe(tmp_path, IDENTITY, _frame(), now=1001.0, wall=1001.0)
    events = [json.loads(line) for line in
              (tmp_path / 'hanjuku_events.jsonl').read_text().splitlines() if line.strip()]
    done = [row for row in events if row.get('event') == 'observation']
    assert len(done) == 1
    assert done[0]['generation'] == 998


def test_every_observation_appends_one_entry(tmp_path):
    for tick in range(3):
        hanjuku_run.observe(tmp_path, IDENTITY, _frame(tick), now=1001.0 + tick, wall=1001.0 + tick)
    assert len(_entries(tmp_path)) == 3


def test_a_terminal_run_returns_before_writing_an_entry(tmp_path):
    _prime(tmp_path, terminal_reason='game_over', terminal_evidence='title_return_after_gameplay')
    before = len(_entries(tmp_path))
    hanjuku_run.observe(tmp_path, IDENTITY, _frame(), now=1001.0, wall=1001.0)
    assert len(_entries(tmp_path)) == before


def test_a_broken_entries_log_never_stops_the_observation(tmp_path):
    # A directory where the log file should be makes append_log fail; the
    # observation itself must still complete.
    (tmp_path / 'hanjuku_observe_entries.jsonl').mkdir()
    state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(), now=1001.0, wall=1001.0)
    assert state['observations'] == 1


def _audit_observed(gap_s, entries):
    observed = {'chapter': 2, 'month': '2ねん 20つき', 'first_at': 900.0,
                'last_at': 1000.0, 'observations': 40, 'max_gap_s': 0.0}
    return observed


def test_gap_without_entries_attributes_to_upstream(tmp_path):
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1000.0 + 90.0, runtime=tmp_path)
    rows = observed['gap_attributions']
    assert len(rows) == 1
    assert rows[0]['attribution'] == 'upstream_no_invocation'
    assert rows[0]['entries'] == 0
    assert rows[0]['gap_s'] == 90.0
    assert observed['max_gap_s'] == 90.0


def test_gap_with_entries_attributes_to_in_observe(tmp_path):
    # Mid-gap entries plus the closing observation's own entry at 1089.5:
    # the mid-gap ones are the evidence, the closing one is discounted.
    log = tmp_path / 'hanjuku_observe_entries.jsonl'
    with log.open('w') as stream:
        for at in (1010.0, 1025.0, 1040.0, 1089.5):
            stream.write(json.dumps({'event': 'observe_entry', 'at': at,
                                     'generation': 998}) + '\n')
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1090.0, runtime=tmp_path)
    rows = observed['gap_attributions']
    assert rows[0]['attribution'] == 'entered_not_completed'
    assert rows[0]['entries'] == 3


def test_the_closing_entry_alone_is_not_evidence(tmp_path):
    # Regression: every closing observation writes its entry before the audit
    # scans, so counting it would label every gap 'entered_not_completed'.
    log = tmp_path / 'hanjuku_observe_entries.jsonl'
    with log.open('w') as stream:
        stream.write(json.dumps({'event': 'observe_entry', 'at': 1089.5,
                                 'generation': 998}) + '\n')
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1090.0, runtime=tmp_path)
    rows = observed['gap_attributions']
    assert rows[0]['attribution'] == 'upstream_no_invocation'
    assert rows[0]['entries'] == 0


def test_a_short_gap_is_not_attributed(tmp_path):
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1030.0, runtime=tmp_path)
    assert observed.get('gap_attributions') is None


def test_attributions_are_bounded_and_reach_the_month_summary(tmp_path):
    observed = _audit_observed(0, [])
    for extra in range(5):
        last = float(observed['last_at'])
        month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                                 last + 100.0, runtime=tmp_path)
    assert len(observed['gap_attributions']) == 4
    summary = month_audit._month_summary(observed, observed['last_at'])
    assert len(summary['gap_attributions']) == 4
    assert summary['gap_attributions'][-1]['attribution'] == 'upstream_no_invocation'


def test_entries_outside_the_window_are_not_counted(tmp_path):
    log = tmp_path / 'hanjuku_observe_entries.jsonl'
    with log.open('w') as stream:
        # Before the gap and after the gap closes: neither proves anything
        # about what happened inside it.
        stream.write(json.dumps({'event': 'observe_entry', 'at': 950.0, 'generation': 998}) + '\n')
        stream.write(json.dumps({'event': 'observe_entry', 'at': 1095.0, 'generation': 998}) + '\n')
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1090.0, runtime=tmp_path)
    assert observed['gap_attributions'][0]['entries'] == 0
    assert observed['gap_attributions'][0]['attribution'] == 'upstream_no_invocation'


def _write_entries(runtime, rows, name='hanjuku_observe_entries.jsonl'):
    with (runtime / name).open('w') as stream:
        for row in rows:
            stream.write(json.dumps(row) + '\n')


def test_gap_with_entries_and_completions_attributes_to_post_observe(tmp_path):
    # observe() was entered and returned (completion per entry), yet the audit
    # never ran: the stall sits downstream of the adapter.
    _write_entries(tmp_path, [
        {'event': 'observe_entry', 'at': at, 'generation': 998}
        for at in (1010.0, 1025.0, 1089.5)])
    _write_entries(tmp_path, [
        {'event': 'observation', 'at': at, 'generation': 998}
        for at in (1011.0, 1026.0, 1089.9)], name='hanjuku_events.jsonl')
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1090.0, runtime=tmp_path)
    row = observed['gap_attributions'][0]
    assert row['attribution'] == 'post_observe_no_audit'
    assert row['entries'] == 2 and row['completions'] == 2


def test_entries_outnumbering_completions_mean_an_in_observe_hang(tmp_path):
    _write_entries(tmp_path, [
        {'event': 'observe_entry', 'at': at, 'generation': 998}
        for at in (1010.0, 1025.0, 1040.0, 1089.5)])
    # Only one of the three mid-gap observations ever returned.
    _write_entries(tmp_path, [
        {'event': 'observation', 'at': 1011.0, 'generation': 998},
        {'event': 'observation', 'at': 1089.9, 'generation': 998}], name='hanjuku_events.jsonl')
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき'}},
                             1090.0, runtime=tmp_path)
    row = observed['gap_attributions'][0]
    assert row['attribution'] == 'entered_not_completed'
    assert row['entries'] == 3 and row['completions'] == 1


def test_entries_from_an_older_generation_are_not_evidence(tmp_path):
    # The process that wrote these entries no longer exists; a fresh
    # generation stalling upstream must not inherit them as in-observe proof.
    _write_entries(tmp_path, [
        {'event': 'observe_entry', 'at': 1010.0, 'generation': 997},
        {'event': 'observe_entry', 'at': 1089.5, 'generation': 998}])
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき',
                                                   '_run_identity': dict(IDENTITY)}},
                             1090.0, runtime=tmp_path)
    row = observed['gap_attributions'][0]
    # generation 998 closing entry is discounted, the 997 entry filtered out.
    assert row['entries'] == 0
    assert row['attribution'] == 'upstream_no_invocation'


def test_completions_from_an_older_generation_are_not_evidence(tmp_path):
    _write_entries(tmp_path, [
        {'event': 'observe_entry', 'at': 1010.0, 'generation': 998},
        {'event': 'observe_entry', 'at': 1089.5, 'generation': 998}])
    _write_entries(tmp_path, [
        {'event': 'observation', 'at': 1011.0, 'generation': 997}], name='hanjuku_events.jsonl')
    observed = _audit_observed(0, [])
    month_audit._touch_month(observed, {'policy': {'chapter': 2, 'month': '2ねん 20つき',
                                                   '_run_identity': dict(IDENTITY)}},
                             1090.0, runtime=tmp_path)
    row = observed['gap_attributions'][0]
    assert row['attribution'] == 'entered_not_completed'
    assert row['completions'] == 0
