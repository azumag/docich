"""Soren deadline misplacements become audit evidence only when a safe alternative existed."""
from __future__ import annotations

import importlib.util
import json
import os
import time
from pathlib import Path

from docich import soren_deadline_audit as audit
from docich.hanjuku import month_audit


def piece(pid, ptype, x, y, r=None):
    row = {'id': pid, 'type': ptype, 'x': x, 'y': y}
    if r is not None:
        row['r'] = r
    return row


def high_support(x=0.0):
    return piece(f'high-{x}', 8, x, 2.8, 0.8)


def crossing_transition(supports=None, decision_x=0.0):
    supports = supports if supports is not None else [high_support()]
    support = min(supports, key=lambda row: abs(row['x'] - decision_x))
    radius = 0.207
    contact = radius + support['r']
    dx = abs(decision_x - support['x'])
    y = support['y'] + (contact * contact - dx * dx) ** 0.5
    placed = piece('new-piece', 1, decision_x, y, radius)
    before = [dict(row) for row in supports]
    after = [*before, placed]
    prev = {
        'state_snapshot': {'pieces': before},
        'decision_x': decision_x,
        'next_type': 1,
        'turn': 41,
        'score': 123,
        'piece_count': len(before),
        'decision_reason': 'synthetic high-stack choice',
    }
    curr = {'state_snapshot': {'pieces': after}, 'turn': 42}
    return prev, curr


def monitor_event(prev, curr, ts=1700000000):
    event = audit.evaluate_transition(prev, curr)
    assert event is not None
    return {'ts': ts, 'detector': 'actual_snapshot_geometry',
            'decision_had_safety_override': True, **event}


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows),
                    encoding='utf-8')


def test_transition_flags_crossing_only_because_a_safe_floor_alternative_exists():
    prev, curr = crossing_transition()
    event = audit.evaluate_transition(prev, curr)
    assert event is not None
    assert event['status'] == 'inappropriate'
    assert event['actual_new_piece']['top_y'] > audit.DEADLINE_Y
    assert event['best_lower_alternative']['top_y'] <= audit.DEADLINE_Y
    assert event['lower_candidate_count'] > 0


def test_knife_edge_graze_inflates_landing_estimate():
    # docich#7420: type13 タワー (x=-2.15, y=2.67, r=1.566) に対し x=0.0 は
    # 接触判定を +0.026 だけ外れるナイフエッジ。厳密モデルでは不接触だが、
    # graze 補正でタワー上への転がり停止を保守的に見積もる。
    tower = piece('tower', 13, -2.15, 2.67, 1.566)
    strict_contact = 0.558 + 1.566
    dx = abs(0.0 - (-2.15))
    assert dx > strict_contact  # ナイフエッジ: 厳密には不接触
    assert dx < strict_contact + audit.GRAZE_MARGIN_X
    estimate = audit._landing_at_x([tower], 0.0, 0.558)
    assert estimate['top_y'] > audit.DEADLINE_Y
    assert estimate['support_id'] == 'tower'
    # 十分に離れたレーンは補正の影響を受けない
    far = audit._landing_at_x([tower], 2.5, 0.558)
    assert far['top_y'] < audit.DEADLINE_Y
    assert far['support_id'] is None


def test_transition_with_no_safe_alternative_is_appropriate_and_not_an_incident():
    supports = [high_support(x) for x in (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)]
    for index, row in enumerate(supports):
        row['id'] = f'wall-{index}'
    prev, curr = crossing_transition(supports=supports)
    event = audit.evaluate_transition(prev, curr)
    assert event is not None
    assert event['status'] == 'appropriate'
    assert event['best_lower_alternative'] is None
    assert event['merge_alternative_improves_top'] is False


def merge_only_crossing_transition():
    """A merge may improve the top while every landing still crosses deadline."""
    pieces = [
        piece(f'blocker-{index}', 10, round(-3.0 + index * 0.6, 2), 2.15, 0.9)
        for index in range(11)
    ]
    pieces.append(piece('merge-target', 8, -2.43, 2.53, 0.777))
    placed = piece('new-piece', 8, -2.42, 4.22, 0.831)
    before = [dict(row) for row in pieces]
    after = [*before, placed]
    prev = {
        'state_snapshot': {'pieces': before},
        'decision_x': -3.0,
        'next_type': 8,
        'turn': 93,
        'score': 1798,
        'piece_count': len(before),
        'decision_reason': 'DEADLINE_GUARD_DIRECT_MERGE_CROSSING',
        'decision_crosses_deadline': True,
    }
    curr = {'state_snapshot': {'pieces': after}, 'turn': 94}
    return prev, curr


def test_merge_that_still_crosses_deadline_is_not_a_safe_alternative():
    # docich#5942 recurrence ad77b51d7977d9955509: the only alternative was a
    # merge at x=-2.8 with estimated top 4.926, still above deadline 3.38.
    # That is lower than the actual 5.051 but is not the issue's "safe place".
    prev, curr = merge_only_crossing_transition()
    event = audit.evaluate_transition(prev, curr)
    assert event is not None
    assert event['best_merge_alternative']['top_y'] > audit.DEADLINE_Y
    assert event['merge_alternative_improves_top'] is True
    assert event['lower_candidate_count'] == 0
    assert event['status'] == 'appropriate'
    assert audit.assess_event({
        **event,
        'kind': 'deadline_misplacement_check',
        'status': 'inappropriate',
        'ts': 1796715144,
    }) is None

    legacy_merge_only = {
        'kind': 'deadline_misplacement_check',
        'status': 'inappropriate',
        'ts': 1796715145,
        'deadline_y': audit.DEADLINE_Y,
        'actual_new_piece': {'id': 'p', 'type': 8, 'x': -2.42, 'y': 4.22, 'r': 0.831, 'top_y': 5.051},
        'best_lower_alternative': None,
        'best_merge_alternative': {'x': -2.8, 'landing_y': 4.095, 'top_y': 4.926},
        'merge_alternative_improves_top': True,
    }
    assert audit.assess_event(legacy_merge_only) is None


def test_an_in_air_snapshot_is_not_a_landed_misplacement():
    prev, curr = crossing_transition()
    after = curr['state_snapshot']['pieces']
    after[-1]['y'] = 6.0
    assert audit.evaluate_transition(prev, curr) is None


def test_additive_safety_override_does_not_change_event_identity(tmp_path):
    prev, curr = crossing_transition()
    with_flag = monitor_event(prev, curr)
    without_flag = dict(with_flag)
    without_flag.pop('decision_had_safety_override')
    assert audit.event_identity(with_flag) == audit.event_identity(without_flag)

    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [without_flag, with_flag])
    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, now=2500)
    assert result['confirmed'] == 1
    assert result['duplicates'] == 1
    assert len(month_audit.load_incidents(runtime)) == 1


def test_scan_records_confirmed_event_once_and_rendering_is_soren_specific(tmp_path):
    prev, curr = crossing_transition()
    good = monitor_event(prev, curr)
    wall = [high_support(x) for x in (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)]
    for index, row in enumerate(wall):
        row['id'] = f'wall-{index}'
    no_alt_prev, no_alt_curr = crossing_transition(supports=wall)
    ignored = monitor_event(no_alt_prev, no_alt_curr, ts=1700000001)
    log = tmp_path / 'logs' / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [good, ignored])
    with log.open('a', encoding='utf-8') as stream:
        stream.write('{not json\n')

    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, now=2000)
    assert result['status'] == 'ok'
    assert result['malformed'] == 1
    assert result['confirmed'] == 1
    assert result['ignored'] == 1
    assert result['recorded'] == 1

    incidents = month_audit.load_incidents(runtime)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['kind'] == 'soren_deadline_misplacement'
    assert incident['auto_file'] is True
    assert incident['fingerprint'] == audit.FINGERPRINT
    assert incident['soren_event']['verification'] == 'independent_geometry'
    assert incident['soren_event']['best_lower_alternative']['top_y'] <= audit.DEADLINE_Y
    assert incident['soren_event']['prev_pieces']
    assert incident['soren_event']['curr_pieces']

    title = month_audit._issue_title(incident)
    body = month_audit.render(incident)
    comment = month_audit.render_comment(incident)
    assert title.startswith('[ソ連ゲーム]')
    assert '安全な配置先がある' in title
    assert '### 安全だった代替' in body
    assert '半熟英雄' not in title
    assert '再発: 安全な配置先がある' in comment
    # Recurrence comments must carry the event occurrence time (JST) so a
    # delayed filing cannot be mistaken for a fresh recurrence (docich#5942).
    assert '- 発生: 2023-11-15T07:13:20+09:00' in comment

    second = audit.scan_log(log, runtime, now=2100)
    assert second['confirmed'] == 0
    assert second['duplicates'] == 2
    assert len(month_audit.load_incidents(runtime)) == 1


def test_snapshot_backed_monitor_false_positive_is_rejected_by_independent_geometry(tmp_path):
    prev, curr = crossing_transition()
    event = monitor_event(prev, curr)
    event['curr_pieces'][-1]['y'] = 6.0
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [event])
    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, now=3000)
    assert result['confirmed'] == 0
    assert result['ignored'] == 1
    assert month_audit.load_incidents(runtime) == []


def test_legacy_event_without_snapshots_uses_monitor_status_only_when_safe_alternative_is_present(tmp_path):
    legacy = {
        'ts': 1700000100,
        'kind': 'deadline_misplacement_check',
        'status': 'inappropriate',
        'turn': 9,
        'next_turn': 10,
        'decision_x': 0.0,
        'deadline_y': audit.DEADLINE_Y,
        'actual_new_piece': {'id': 'p', 'type': 1, 'x': 0.0, 'y': 3.5, 'r': 0.207, 'top_y': 3.707},
        'best_lower_alternative': {'x': -2.0, 'top_y': -4.7, 'support_id': None},
    }
    assert audit.assess_event(legacy)['verification'] == 'monitor_status'
    no_alternative = dict(legacy, ts=1700000101, best_lower_alternative=None,
                          merge_alternative_improves_top=False, best_merge_alternative=None)
    assert audit.assess_event(no_alternative) is None

    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [legacy, no_alternative])
    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, now=4000)
    assert result['confirmed'] == 1
    assert result['ignored'] == 1
    incidents = month_audit.load_incidents(runtime)
    assert len(incidents) == 1
    assert incidents[0]['soren_event']['verification'] == 'monitor_status'


def test_spawn_reuses_existing_detached_issue_filer(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(audit.month_audit, 'spawn_issue_filer',
                        lambda path, record: calls.append((path, record)) or True)
    prev, curr = crossing_transition()
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [monitor_event(prev, curr)])
    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, spawn=True, now=5000)
    assert result['reported'] == 1
    assert len(calls) == 1
    assert calls[0][0] == runtime
    assert calls[0][1]['kind'] == 'soren_deadline_misplacement'


def test_dry_run_reports_without_writing_incident_or_state(tmp_path):
    prev, curr = crossing_transition()
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [monitor_event(prev, curr)])
    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, dry_run=True, now=6000)
    assert result['confirmed'] == 1
    assert result['incidents'][0]['incident_id'].startswith('soren-deadline-')
    assert not (runtime / audit.STATE_FILE).exists()
    assert month_audit.load_incidents(runtime) == []


class FakeGh:
    def __init__(self, issues=None, comments=None):
        self.issues = issues if issues is not None else []
        self.comments = comments if comments is not None else []
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ['auth', 'status']:
            return 0, '', ''
        if args[:2] == ['issue', 'list']:
            state = args[args.index('--state') + 1] if '--state' in args else 'open'
            issues = list(self.issues)
            if state != 'all':
                issues = [issue for issue in issues
                          if str(issue.get('state') or 'open').lower() == state]
            return 0, json.dumps(issues), ''
        if args[:2] == ['issue', 'view']:
            return 0, json.dumps({'comments': self.comments}), ''
        if args[:2] == ['issue', 'comment']:
            return 0, 'https://github.com/azumag/docich/issues/1#c', ''
        return 1, '', 'unexpected'


def scan_one(tmp_path, monkeypatch=None):
    prev, curr = crossing_transition()
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [monitor_event(prev, curr)])
    runtime = tmp_path / 'audit'
    result = audit.scan_log(log, runtime, now=7000)
    assert result['recorded'] == 1
    return runtime


def test_soren_incident_occurrence_comments_have_a_one_hour_cooldown(tmp_path):
    runtime = scan_one(tmp_path)
    record = month_audit.load_incidents(runtime)[0]
    issue = {'number': 7,
             'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    now = 1700007200
    comments = [{'body': '<!-- hanjuku-month-audit occurrence=other-episode -->',
                 'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 600))}]
    gh = FakeGh(issues=[issue], comments=comments)
    result = month_audit.file_issue(runtime, gh=gh, scanner=lambda path: True, now=now)
    assert result['status'] == 'cooldown'
    assert month_audit.COMMENT_COOLDOWN_BY_KIND['soren_deadline_misplacement'] == 3600


def test_audit_record_failure_is_contained_and_later_events_continue(tmp_path, monkeypatch):
    prev, curr = crossing_transition()
    first = monitor_event(prev, curr, ts=1700000200)
    second = dict(first)
    second['ts'] = 1700000201
    second['turn'] = 43
    second['next_turn'] = 44
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [first, second])
    runtime = tmp_path / 'audit'
    original = audit.month_audit.record_incident
    calls = []

    def flaky_record(path, record):
        calls.append(record['incident_id'])
        if len(calls) == 1:
            raise audit.month_audit.AuditError('synthetic')
        return original(path, record)

    monkeypatch.setattr(audit.month_audit, 'record_incident', flaky_record)
    result = audit.scan_log(log, runtime, now=8000)
    assert result['errors'] == 1
    assert result['error_types'] == ['AuditError']
    assert result['recorded'] == 1
    assert len(month_audit.load_incidents(runtime)) == 1


def test_unexpected_scan_exception_is_fail_open_and_bounded(monkeypatch, tmp_path):
    def broken(*args, **kwargs):
        raise RuntimeError('synthetic secret-free failure')

    monkeypatch.setattr(audit, 'scan_log', broken)
    result = audit.scan_log_fail_open(tmp_path / 'log', tmp_path / 'audit')
    assert result['status'] == 'scan_error'
    assert result['error_type'] == 'RuntimeError'
    assert 'synthetic secret-free failure' not in json.dumps(result)


def test_diagnostics_projects_only_a_tiny_scan_liveness_summary(tmp_path):
    runtime = scan_one(tmp_path)
    root = Path(__file__).resolve().parents[1]
    collector_path = root / 'ops/vm_actions/collect_diagnostics.py'
    spec = importlib.util.spec_from_file_location('collect_diagnostics', collector_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    soren = tmp_path / 'soren'
    target = soren / 'tmp/state/soren_deadline_audit'
    target.mkdir(parents=True)
    state_source = runtime / audit.STATE_FILE
    (target / audit.STATE_FILE).write_text(state_source.read_text(), encoding='utf-8')

    projection = module._collect_soren_deadline_audit(soren, 7060)
    assert projection['present'] is True
    assert projection['readable'] is True
    assert projection['tracked_events'] == 1
    assert projection['last_scan']['at'] == 7000
    assert projection['last_scan']['age_sec'] == 60
    assert projection['last_scan']['status'] == 'ok'
    assert projection['last_scan']['confirmed'] == 1
    assert projection['latest_incident_status'] == 'log_empty_or_unreadable'
    assert projection['audit_log_tail_lines'] == 0
    assert 'error_types' not in projection['last_scan']
    assert len(json.dumps(projection, separators=(',', ':')).encode()) < 220
    assert str(tmp_path) not in json.dumps(projection)


def test_diagnostics_projects_recent_incident_boards_without_text_or_piece_ids(tmp_path):
    runtime = scan_one(tmp_path)
    root = Path(__file__).resolve().parents[1]
    collector_path = root / 'ops/vm_actions/collect_diagnostics.py'
    spec = importlib.util.spec_from_file_location('collect_diagnostics', collector_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    record = month_audit.load_incidents(runtime)[0]
    soren = tmp_path / 'soren'
    target = soren / 'tmp/state/soren_deadline_audit'
    target.mkdir(parents=True)
    (target / audit.STATE_FILE).write_text((runtime / audit.STATE_FILE).read_text(), encoding='utf-8')
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        (runtime / f'{month_audit.LOG_NAME}.jsonl').read_text(), encoding='utf-8')

    projection = module._collect_soren_deadline_audit(soren, record['created_at'] + 60)
    assert projection['latest_incident_status'] == 'ok'
    assert projection['audit_log_tail_lines'] == 1
    incident = projection['latest_incident']
    assert incident['incident_id'] == record['incident_id']
    assert incident['piece_fields'] == ['index', 'type', 'x', 'y', 'r']
    assert incident['turn'] == 41
    assert incident['next_turn'] == 42
    assert incident['decision_x'] == 0.0
    assert incident['actual_new_piece']['type'] == 1
    assert incident['chosen_estimate']['support_index'] == 0
    assert incident['best_lower_alternative']['top_y'] <= incident['deadline_y']
    assert incident['decision_had_safety_override'] is True
    assert len(incident['prev_pieces']) == 1
    assert len(incident['curr_pieces']) == 2
    assert all(type(row[0]) is int for row in incident['prev_pieces'] + incident['curr_pieces'])
    rendered = json.dumps(projection, separators=(',', ':'))
    assert 'synthetic high-stack choice' not in rendered
    assert 'high-0.0' not in rendered
    assert 'new-piece' not in rendered
    assert str(tmp_path) not in rendered
    assert len(rendered.encode()) < 12000

    from ops.vm_actions import corner_health
    monitor_render = corner_health._deadline_incident_render(
        {'latest_incident': incident})
    assert monitor_render
    assert not any(ch.isdigit() for ch in monitor_render)
    encoded_items = json.loads(monitor_render)
    assert encoded_items and encoded_items[0].startswith(corner_health.DEADLINE_ENCODED_PREFIX)
    decode_digits = str.maketrans('ABCDEFGHIJ', '0123456789')
    monitor_incident = json.loads(
        encoded_items[0][len(corner_health.DEADLINE_ENCODED_PREFIX):].translate(decode_digits))
    assert monitor_incident['incident_id'] == record['incident_id']
    assert monitor_incident['chosen_estimate']['support_index'] == 0
    assert monitor_incident['decision_had_safety_override'] is True

    stale = module._collect_soren_deadline_audit(
        soren, record['created_at'] + module.SOREN_DEADLINE_INCIDENT_DETAIL_MAX_AGE_SEC + 1)
    assert 'latest_incident' not in stale
    assert stale['latest_incident_status'] == 'stale_record'


def _deadline_collector_module():
    root = Path(__file__).resolve().parents[1]
    collector_path = root / 'ops/vm_actions/collect_diagnostics.py'
    spec = importlib.util.spec_from_file_location('collect_diagnostics', collector_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy_deadline_runtime(runtime, soren):
    target = soren / 'tmp/state/soren_deadline_audit'
    target.mkdir(parents=True)
    (target / audit.STATE_FILE).write_text((runtime / audit.STATE_FILE).read_text(), encoding='utf-8')
    return target


def test_diagnostics_backfills_positive_safety_override_from_copied_reason(tmp_path):
    runtime = scan_one(tmp_path)
    module = _deadline_collector_module()
    record = month_audit.load_incidents(runtime)[0]
    record['soren_event'].pop('decision_had_safety_override', None)
    record['soren_event']['decision_reason'] = 'RUNTIME_DEADLINE_SAFETY_OVERRIDE synthetic'
    soren = tmp_path / 'soren'
    target = _copy_deadline_runtime(runtime, soren)
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        json.dumps(record, separators=(',', ':')) + '\n', encoding='utf-8')

    projection = module._collect_soren_deadline_audit(soren, record['created_at'] + 60)
    incident = projection['latest_incident']
    assert incident['decision_had_safety_override'] is True
    assert 'safety_override_rescan' not in projection
    rendered = json.dumps(projection, separators=(',', ':'))
    assert 'RUNTIME_DEADLINE_SAFETY_OVERRIDE' not in rendered
    assert 'synthetic' not in rendered


def test_diagnostics_backfills_safety_override_from_history_merge_trace(tmp_path):
    runtime = scan_one(tmp_path)
    module = _deadline_collector_module()
    record = month_audit.load_incidents(runtime)[0]
    record['soren_event'].pop('decision_had_safety_override', None)
    soren = tmp_path / 'soren'
    target = _copy_deadline_runtime(runtime, soren)
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        json.dumps(record, separators=(',', ':')) + '\n', encoding='utf-8')
    history_dir = soren / 'game_history'
    history_dir.mkdir(parents=True)
    history = history_dir / '20261226_010000_score0200.jsonl'
    original_record = {
        'turn': 41,
        'score': 123,
        'piece_count': 1,
        'decision_x': 0.0,
        'decision_reason': 'MERGE_POLICY_REDIRECT',
        'state_snapshot': {'pieces': [
            # Two-decimal history rows and four-decimal audit rows can differ
            # at a quantization boundary while still describing the same piece.
            {'id': 'high-0.0', 'type': 8, 'x': 0.005, 'y': 2.8, 'r': 0.8005},
        ]},
        'decision_risk_top_y_after_drop': 3.61,
        'decision_top_y_after_drop': 3.2,
        'decision_motion_margin': 0.125,
        'decision_pocket_divergence': 1.4567,
        'decision_merge_contact_overlap': 0.034,
        'decision_wall_hang_top_y': 3.52,
        'decision_covers_nextnext_open_target': True,
        'decision_covers_nextnext_open_target_id': 77,
        'rescue_merge_lane_count': 2,
        'rescue_merge_direct_count': 1,
        'rescue_merge_best_x': -0.25,
        'rescue_merge_best_top_y': 2.875,
        'deadline_candidate_count': 146,
        'deadline_safe_candidate_count': 89,
        'deadline_clean_candidate_count': 89,
        'reactor_reactive_pairs': 4,
        'danger_piece_count': 2,
        'deadline_crossed': True,
        'merge_available': False,
        'best_merge_grade': 'NO',
        'decision_crosses_deadline': True,
        'decision_strategy_deadline_risk': True,
        'decision_merge_result_crosses_deadline': False,
        'danger_merge_available': False,
        'danger_direct_merge_available': False,
        'reason_tags': {'main': 'HEIGHT_CONTROL', 'aux': ['NO_MERGE', 'CROSSING']},
        'settle': {'fast_drop': True, 'awake': 3, 'max_speed': 42.125},
        'merge_opportunity_trace': {
            'from_reason': 'RUNTIME_DEADLINE_SAFETY_OVERRIDE original',
            'outcome': 'selected',
        },
    }
    history.write_text(json.dumps(original_record, separators=(',', ':')) + '\n', encoding='utf-8')
    os.utime(history, (record['created_at'] + 30, record['created_at'] + 30))

    projection = module._collect_soren_deadline_audit(soren, record['created_at'] + 60)
    incident = projection['latest_incident']
    assert incident['decision_had_safety_override'] is True
    assert incident['decision_risk_top_y_after_drop'] == 3.61
    assert incident['decision_top_y_after_drop'] == 3.2
    assert incident['decision_motion_margin'] == 0.125
    assert incident['decision_pocket_divergence'] == 1.4567
    assert incident['decision_merge_contact_overlap'] == 0.034
    assert incident['decision_wall_hang_top_y'] == 3.52
    assert incident['decision_covers_nextnext_open_target'] is True
    assert 'decision_covers_nextnext_open_target_id' not in incident
    assert incident['rescue_merge_lane_count'] == 2
    assert incident['rescue_merge_direct_count'] == 1
    assert incident['rescue_merge_best_x'] == -0.25
    assert incident['rescue_merge_best_top_y'] == 2.875
    assert incident['deadline_candidate_count'] == 146
    assert incident['deadline_safe_candidate_count'] == 89
    assert incident['deadline_clean_candidate_count'] == 89
    assert incident['reactor_reactive_pairs'] == 4
    assert incident['danger_piece_count'] == 2
    assert incident['deadline_crossed'] is True
    assert incident['merge_available'] is False
    assert incident['best_merge_grade'] == 'no'
    assert incident['decision_crosses_deadline'] is True
    assert incident['decision_strategy_deadline_risk'] is True
    assert incident['decision_merge_result_crosses_deadline'] is False
    assert incident['danger_merge_available'] is False
    assert incident['danger_direct_merge_available'] is False
    assert incident['reason_tags'] == {'main': 'height_control', 'aux': ['no_merge', 'crossing']}
    assert 'decision_reason' not in incident
    assert incident['settle_fast_drop'] is True
    assert incident['settle_awake'] == 3
    assert incident['settle_max_speed'] == 42.125
    assert incident['merge_opportunity_outcome'] == 'selected'
    assert 'safety_override_rescan' not in projection
    rendered = json.dumps(projection, separators=(',', ':'))
    assert 'RUNTIME_DEADLINE_SAFETY_OVERRIDE' not in rendered
    assert 'MERGE_POLICY_REDIRECT' not in rendered
    assert '20261226' not in rendered
    assert str(tmp_path) not in rendered


def test_deadline_history_context_projects_fixed_enforcement_shape_only():
    root = Path(__file__).resolve().parents[1]
    collector_path = root / 'ops/vm_actions/collect_diagnostics.py'
    spec = importlib.util.spec_from_file_location('collect_diagnostics', collector_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    context = module._deadline_history_decision_context({
        'decision_reason': 'HEIGHT_CONTROL_NO_MERGE',
        'reason_tags': {'main': 'HEIGHT_CONTROL', 'aux': ['NO_MERGE']},
        'deadline_candidate_count': 146,
        'deadline_safe_candidate_count': 89,
        'deadline_clean_candidate_count': 89,
        'decision_crosses_deadline': True,
        'decision_strategy_deadline_risk': True,
        'merge_available': False,
        'best_merge_grade': 'DIRECT',
    })
    assert context['reason_tags'] == {'main': 'height_control', 'aux': ['no_merge']}
    assert context['deadline_clean_candidate_count'] == 89
    assert context['decision_crosses_deadline'] is True
    assert context['best_merge_grade'] == 'direct'
    assert 'decision_reason' not in context

    invalid = module._deadline_history_decision_context({
        'reason_tags': {'main': 'HEIGHT_CONTROL', 'aux': ['free form text']},
        'best_merge_grade': 'UNKNOWN',
    })
    assert 'reason_tags' not in invalid
    assert 'best_merge_grade' not in invalid


def test_diagnostics_history_rescan_can_prove_no_safety_override(tmp_path):
    runtime = scan_one(tmp_path)
    module = _deadline_collector_module()
    record = month_audit.load_incidents(runtime)[0]
    record['soren_event'].pop('decision_had_safety_override', None)
    soren = tmp_path / 'soren'
    target = _copy_deadline_runtime(runtime, soren)
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        json.dumps(record, separators=(',', ':')) + '\n', encoding='utf-8')
    history_dir = soren / 'game_history'
    history_dir.mkdir(parents=True)
    history = history_dir / '20261226_010000_score0200.jsonl'
    original_record = {
        'turn': 41,
        'score': 123,
        'piece_count': 1,
        'decision_x': 0.0,
        'decision_reason': 'HEIGHT_CONTROL',
        'state_snapshot': {'pieces': [
            {'id': 'high-0.0', 'type': 8, 'x': 0.0, 'y': 2.8, 'r': 0.8},
        ]},
    }
    history.write_text(json.dumps(original_record, separators=(',', ':')) + '\n', encoding='utf-8')
    os.utime(history, (record['created_at'] + 30, record['created_at'] + 30))

    projection = module._collect_soren_deadline_audit(soren, record['created_at'] + 60)
    incident = projection['latest_incident']
    assert incident['decision_had_safety_override'] is False
    assert incident['merge_opportunity_outcome'] == 'none'
    assert 'decision_risk_top_y_after_drop' not in incident
    assert 'settle_fast_drop' not in incident
    assert 'safety_override_rescan' not in projection
    assert 'HEIGHT_CONTROL' not in json.dumps(projection, separators=(',', ':'))


def test_diagnostics_history_rescan_rejects_same_numbers_on_a_different_board(tmp_path):
    runtime = scan_one(tmp_path)
    module = _deadline_collector_module()
    record = month_audit.load_incidents(runtime)[0]
    record['soren_event'].pop('decision_had_safety_override', None)
    soren = tmp_path / 'soren'
    target = _copy_deadline_runtime(runtime, soren)
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        json.dumps(record, separators=(',', ':')) + '\n', encoding='utf-8')
    history_dir = soren / 'game_history'
    history_dir.mkdir(parents=True)
    history = history_dir / '20261226_010000_score0200.jsonl'
    original_record = {
        'turn': 41,
        'score': 123,
        'piece_count': 1,
        'decision_x': 0.0,
        'decision_reason': 'RUNTIME_DEADLINE_SAFETY_OVERRIDE wrong board',
        'state_snapshot': {'pieces': [
            {'id': 'other', 'type': 8, 'x': 1.0, 'y': 2.8, 'r': 0.8},
        ]},
    }
    history.write_text(json.dumps(original_record, separators=(',', ':')) + '\n', encoding='utf-8')
    os.utime(history, (record['created_at'] + 30, record['created_at'] + 30))

    projection = module._collect_soren_deadline_audit(soren, record['created_at'] + 60)
    incident = projection['latest_incident']
    assert 'decision_had_safety_override' not in incident


def test_diagnostics_skips_unusable_newer_incident_to_find_valid_board(tmp_path):
    runtime = scan_one(tmp_path)
    root = Path(__file__).resolve().parents[1]
    collector_path = root / 'ops/vm_actions/collect_diagnostics.py'
    spec = importlib.util.spec_from_file_location('collect_diagnostics', collector_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    record = month_audit.load_incidents(runtime)[0]
    invalid = dict(record)
    invalid['created_at'] = float(record['created_at']) + 10
    invalid['soren_event'] = None
    soren = tmp_path / 'soren'
    target = soren / 'tmp/state/soren_deadline_audit'
    target.mkdir(parents=True)
    (target / audit.STATE_FILE).write_text((runtime / audit.STATE_FILE).read_text(), encoding='utf-8')
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        json.dumps(record, separators=(',', ':')) + '\n' +
        json.dumps(invalid, separators=(',', ':')) + '\n',
        encoding='utf-8')

    projection = module._collect_soren_deadline_audit(soren, record['created_at'] + 60)
    assert projection['latest_incident_status'] == 'ok'
    assert projection['latest_incident']['incident_id'] == record['incident_id']
    assert projection['latest_incident']['skipped_unusable_records'] == 1


def test_diagnostics_projects_multiple_recent_incident_boards_newest_first(tmp_path):
    runtime = scan_one(tmp_path)
    root = Path(__file__).resolve().parents[1]
    collector_path = root / 'ops/vm_actions/collect_diagnostics.py'
    spec = importlib.util.spec_from_file_location('collect_diagnostics', collector_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    older = month_audit.load_incidents(runtime)[0]
    newer = json.loads(json.dumps(older))
    newer['created_at'] = float(older['created_at']) + 20
    newer['incident_id'] = older['incident_id'][:-1] + ('0' if older['incident_id'][-1] != '0' else '1')
    newer['soren_event']['turn'] = int(newer['soren_event']['turn']) + 1
    soren = tmp_path / 'soren'
    target = soren / 'tmp/state/soren_deadline_audit'
    target.mkdir(parents=True)
    (target / audit.STATE_FILE).write_text((runtime / audit.STATE_FILE).read_text(), encoding='utf-8')
    (target / f'{month_audit.LOG_NAME}.jsonl').write_text(
        json.dumps(older, separators=(',', ':')) + '\n' +
        json.dumps(newer, separators=(',', ':')) + '\n',
        encoding='utf-8')

    projection = module._collect_soren_deadline_audit(soren, older['created_at'] + 60)
    assert projection['latest_incident_status'] == 'ok'
    assert projection['latest_incident']['incident_id'] == newer['incident_id']
    assert projection['recent_incidents'][0]['incident_id'] == older['incident_id']


def test_systemd_timer_and_deploy_hook_wire_the_fail_open_spawn_scanner():
    root = Path(__file__).resolve().parents[1]
    service = (root / 'scripts/systemd/docich-soren-deadline-audit.service').read_text()
    timer = (root / 'scripts/systemd/docich-soren-deadline-audit.timer').read_text()
    ensure = (root / 'ops/vm_actions/ensure_soren_deadline_audit_timer.sh').read_text()
    deploy = (root / '.github/workflows/vm-operations.yml').read_text()
    ci = (root / '.github/workflows/vm-operations-ci.yml').read_text()

    assert 'Type=oneshot' in service
    assert 'ExecStart=/usr/bin/python3 -m docich.soren_deadline_audit --soren-root /home/ubuntu/soren scan --spawn' in service
    assert 'Environment=PYTHONPATH=__DOCICH_ROOT__/src' in service
    assert 'TimeoutStartSec=90' in service
    assert 'OnCalendar=*:0/5' in timer
    assert 'Persistent=true' in timer
    assert 'docich-soren-deadline-audit.service' in ensure
    assert 'docich-soren-deadline-audit.timer' in ensure
    assert 'systemctl --user enable --now "$timer"' in ensure
    assert 'systemctl --user start "$service"' in ensure
    assert 'ensure_soren_deadline_audit_timer.sh' in deploy
    assert 'ensure_soren_deadline_audit_timer.sh' in ci


def test_missing_log_still_leaves_last_scan_liveness_state(tmp_path):
    runtime = tmp_path / 'audit'
    result = audit.scan_log(tmp_path / 'missing.jsonl', runtime, now=7100)
    assert result['status'] == 'missing_log'
    state = audit.load_state(runtime / audit.STATE_FILE)
    assert state['last_scan']['at'] == 7100
    assert state['last_scan']['status'] == 'missing_log'


def _clone_event(event):
    return json.loads(json.dumps(event))


def test_confirmed_events_survive_a_busy_ignored_tail(tmp_path):
    prev, curr = crossing_transition()
    good = monitor_event(prev, curr)
    wall = [high_support(x) for x in (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)]
    for index, row in enumerate(wall):
        row['id'] = f'wall-{index}'
    no_alt_prev, no_alt_curr = crossing_transition(supports=wall)
    ignored = monitor_event(no_alt_prev, no_alt_curr, ts=1700000001)
    rows = [good]
    for index in range(600):
        row = _clone_event(ignored)
        row['turn'] = 1000 + index
        row['next_turn'] = 1001 + index
        row['ts'] = 1700000002 + index
        rows.append(row)
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, rows)
    runtime = tmp_path / 'audit'

    first = audit.scan_log(log, runtime, now=9000)
    assert first['confirmed'] == 1
    assert first['ignored'] == 600
    assert first['recorded'] == 1

    second = audit.scan_log(log, runtime, now=9100)
    assert second['confirmed'] == 0
    assert second['recorded'] == 0
    assert second['duplicates'] == len(rows)
    assert len(month_audit.load_incidents(runtime)) == 1


def test_existing_incident_log_is_a_dedupe_boundary_after_state_loss(tmp_path):
    runtime = scan_one(tmp_path)
    (runtime / audit.STATE_FILE).unlink()
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'

    second = audit.scan_log(log, runtime, now=7100)

    assert second['confirmed'] == 0
    assert second['recorded'] == 0
    assert second['duplicates'] == 1
    assert len(month_audit.load_incidents(runtime)) == 1


def test_scan_spawns_at_most_one_detached_issue_filer(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(audit.month_audit, 'spawn_issue_filer',
                        lambda path, record: calls.append((path, record)) or True)
    prev, curr = crossing_transition()
    first = monitor_event(prev, curr)
    second = _clone_event(first)
    second['turn'] = 43
    second['next_turn'] = 44
    second['ts'] = 1700000001
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [first, second])
    runtime = tmp_path / 'audit'

    result = audit.scan_log(log, runtime, spawn=True, now=9200)

    assert result['recorded'] == 2
    assert result['reported'] == 1
    assert len(calls) == 1


def test_scan_drains_unfiled_incidents_one_per_later_scan(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(audit.month_audit, 'spawn_issue_filer',
                        lambda path, record: calls.append((path, record)) or True)
    prev, curr = crossing_transition()
    first = monitor_event(prev, curr)
    second = _clone_event(first)
    second['turn'] = 43
    second['next_turn'] = 44
    second['ts'] = 1700000001
    log = tmp_path / 'deadline_misplacement_monitor.jsonl'
    write_jsonl(log, [first, second])
    runtime = tmp_path / 'audit'

    first_scan = audit.scan_log(log, runtime, spawn=True, now=9200)
    second_scan = audit.scan_log(log, runtime, spawn=True, now=9300)
    third_scan = audit.scan_log(log, runtime, spawn=True, now=9400)

    assert first_scan['recorded'] == 2
    assert first_scan['reported'] == 1
    assert second_scan['recorded'] == 0
    assert second_scan['reported'] == 1
    assert third_scan['recorded'] == 0
    assert third_scan['reported'] == 0
    assert len(calls) == 2
    assert len(month_audit.load_incidents(runtime)) == 2
