"""docich#5086/#5860: foreign field owners must not settle a recall wait.

The dispatch proof window stops while a departure, fresh sortie attempt,
foreign target jump, or launch-priority lane owns the field.  If that coverage
never ends, the bounded terminal is a preemption — including when the recall's
A already has a send receipt — rather than a (camp, castle) refusal.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.state.regions import flow as _flow, journal as _journal

FIELD = Screen([], None, '', kind='map')
WORLD = Screen([], None, '', kind='world_map')


def recall_mem(tick=1000, *, input_sent=False, stage='await_dispatch_stale'):
    mem = {'chapter': 9, 'tick': tick, '_records': []}
    _flow(mem)['recall'] = {'stage': stage, 'steps': 5,
                            'stale_steps': recall_flow.DISPATCH_STALE_STEP_LIMIT - 1,
                            'goal': 'アルマムーン', 'target': [280, 176],
                            'general': 'リーキ', 'a_inputs': 1,
                            'input_sent': input_sent}
    return mem


def dispatch(mem, screen=FIELD):
    return recall_flow._recall_dispatch_step(screen, mem, _flow(mem)['recall'])


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


def finish_blocked_window(mem, screen=FIELD):
    """Cross the coverage hold bound after the first foreign-owner frame."""
    mem['tick'] += recall_flow.RECALL_HOLD_TICK_LIMIT
    return dispatch(mem, screen)


def test_a_departure_request_stops_then_preempts_the_dispatch_window():
    mem = recall_mem()
    _flow(mem)['departure_request'] = {'step': 'A:run:M1'}
    assert dispatch(mem) is None
    recall = _flow(mem)['recall']
    assert recall['steps'] == 5
    assert 'dispatch_screens' not in recall

    assert finish_blocked_window(mem) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_preempted'
    assert 'recall' not in _flow(mem)
    # Same marker a scene cut leaves: retried soon, never a refused castle.
    assert _flow(mem)['recall_interrupted'] == 1000 + recall_flow.RECALL_HOLD_TICK_LIMIT
    assert decisions(mem) == ['camp_recall_preempted']
    terminal = mem['_records'][0]['observed_metric']
    assert terminal['owner_signals'] == ['departure_request']
    assert 'recall_goal_failures' not in _flow(mem)
    assert mem['uncertain'] is True


def test_a_live_sortie_confirmation_owns_and_stops_the_wait_frames():
    mem = recall_mem(tick=1000)
    _flow(mem)['sortie_attempt'] = {'step': 'A:run:M1', 'confirmation_tick': 900}
    assert dispatch(mem) is None
    assert _flow(mem)['recall']['steps'] == 5
    _flow(mem)['sortie_attempt']['confirmation_tick'] += recall_flow.RECALL_HOLD_TICK_LIMIT
    assert finish_blocked_window(mem) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_preempted'
    assert mem['_records'][0]['observed_metric']['owner_signals'] == ['sortie_attempt']
    assert 'camp_recall_preempted' in decisions(mem)


def test_a_nonstale_unsent_window_also_preempts_after_the_coverage_hold():
    mem = recall_mem(stage='await_dispatch')
    _flow(mem)['departure_request'] = {'step': 'A:run:M1'}
    assert dispatch(mem) is None
    assert finish_blocked_window(mem) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_preempted'
    assert 'camp_recall_preempted' in decisions(mem)
    assert 'camp_recall_unconfirmed' not in decisions(mem)


def test_a_bare_owned_map_after_the_owner_clears_still_accepts_the_dispatch():
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    _flow(mem)['departure_request'] = {'step': 'A:run:M1'}
    assert dispatch(mem) is None
    _flow(mem).pop('departure_request')
    assert dispatch(mem) == []
    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'dispatched'
    assert verification['picker_closed'] is True
    assert 'camp_recall_dispatched' in decisions(mem)


def test_a_foreign_target_jump_owns_and_preempts_the_window():
    mem = recall_mem()
    mem['y_jump'] = {'mode': 'target', 'step': 'A:x:My', 'goal': 'カバルッサ'}
    assert dispatch(mem) is None
    assert finish_blocked_window(mem) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_preempted'
    assert mem['_records'][0]['observed_metric']['owner_signals'] == ['y_jump']


def test_the_launch_priority_lane_owns_and_preempts_the_window(monkeypatch):
    mem = recall_mem()
    monkeypatch.setattr(recall_flow, 'active_sortie_launch_priority', lambda _mem: 'A:x:My')
    assert dispatch(mem) is None
    assert finish_blocked_window(mem) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_preempted'
    assert mem['_records'][0]['observed_metric']['owner_signals'] == ['launch_priority']


def test_scene_coverage_does_not_cancel_the_coverage_timeout_terminal():
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    _flow(mem)['recall']['scene_covered'] = True
    _flow(mem)['departure_request'] = {'step': 'A:run:M1'}
    text = Screen([], None, '', kind='text')
    assert dispatch(mem, text) is None
    assert finish_blocked_window(mem, text) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_preempted'


def test_battle_interruption_and_foreign_coverage_preempt_with_saved_receipt(monkeypatch):
    mem = recall_mem(input_sent=False, stage='await_dispatch')
    recall = _flow(mem)['recall']
    trace = {'decision_id': 'covered-receipt'}
    recall['request_trace'] = trace
    recall['requested_tick'] = mem['tick']

    recall_flow._mark_recall_interrupted(mem)
    assert _flow(mem)['recall_interrupted'] == mem['tick']
    _journal(mem)['_recall_inputs'] = {'request_trace': trace, 'a_inputs': 1}
    recall_flow._mark_recall_interrupted(mem)
    assert recall['input_sent'] is True
    assert recall['input_receipt_confirmed'] is True
    assert recall['scene_covered'] is True
    assert _flow(mem)['recall_interrupted'] == mem['tick']

    _journal(mem)['_recall_inputs'] = None
    monkeypatch.setattr(recall_flow, 'active_sortie_launch_priority', lambda _mem: 'A:x:My')
    text = Screen([], None, '', kind='text')
    assert dispatch(mem, text) is None
    assert finish_blocked_window(mem, text) == []

    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'dispatch_preempted'
    assert verification['input_sent'] is True
    assert verification['interrupted'] is True
    terminal = next(row for row in mem['_records']
                    if row['decision'] == 'camp_recall_preempted')
    metric = terminal['observed_metric']
    assert metric['input_receipt_confirmed'] is True
    assert metric['interrupted'] is True
    assert metric['owner_signals'] == ['launch_priority']
    assert metric['coverage_blocked_ticks'] == recall_flow.RECALL_HOLD_TICK_LIMIT
    assert 'camp_recall_unconfirmed' not in decisions(mem)


def test_a_stale_sortie_attempt_no_longer_owns_the_wait():
    mem = recall_mem(tick=1000)
    _flow(mem)['sortie_attempt'] = {'step': 'A:run:M1', 'confirmation_tick': 100}
    dispatch(mem)
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_unconfirmed'
    assert 'camp_recall_unconfirmed' in decisions(mem)
    assert 'camp_recall_preempted' not in decisions(mem)


def test_an_interrupted_sortie_attempt_does_not_own_the_wait():
    mem = recall_mem(tick=1000)
    _flow(mem)['sortie_attempt'] = {'step': 'A:run:M1', 'tick': 900, 'interrupted': True}
    dispatch(mem)
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_unconfirmed'


def test_an_unowned_wait_is_still_an_unconfirmed_dispatch():
    mem = recall_mem()
    dispatch(mem)
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_unconfirmed'
    assert 'camp_recall_unconfirmed' in decisions(mem)
    assert 'camp_recall_preempted' not in decisions(mem)


def test_a_sent_recall_under_foreign_ownership_is_preempted_not_arrival_failure():
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    _flow(mem)['departure_request'] = {'step': 'A:run:M1'}
    assert dispatch(mem, WORLD) is None
    assert finish_blocked_window(mem, WORLD) == []
    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'dispatch_preempted'
    assert verification['input_sent'] is True
    assert mem['roster_read_due']['アルマムーン'] == (
        1000 + recall_flow.RECALL_HOLD_TICK_LIMIT + recall_flow.RECALL_READ_DELAY)
    assert 'camp_recall_preempted' in decisions(mem)
    assert 'camp_recall_unconfirmed' not in decisions(mem)
    assert 'recall_goal_failures' not in _flow(mem)
    assert not any(r['decision'] == 'camp_recall_goal_failed' for r in mem['_records'])


def test_terminal_picker_identity_mismatch_is_preempted_and_gets_no_b():
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    recall = _flow(mem)['recall']
    recall['target_cell'] = [100, 100]
    picker = Screen([], None, '', kind='map_target', marker=(110, 100))
    assert dispatch(mem, picker) == []
    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'dispatch_preempted'
    terminal = next(r for r in mem['_records'] if r['decision'] == 'camp_recall_preempted')
    assert terminal['observed_metric']['owner_signals'] == ['identity_mismatch']
    assert terminal['observed_metric']['identity_mismatch'] is True
    assert 'recall_goal_failures' not in _flow(mem)


def test_a_hero_terminal_picker_without_target_identity_is_not_closed_but_retries():
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    mem['flow']['recall']['hero'] = True
    picker = Screen([], None, '', kind='map_target', marker=(100, 100))
    assert dispatch(mem, picker) == []
    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'dispatch_preempted'
    terminal = next(r for r in mem['_records'] if r['decision'] == 'camp_recall_preempted')
    assert terminal['observed_metric']['target_cell'] is None
    assert terminal['observed_metric']['identity_mismatch'] is True
    # The unproven picker is left alone, but the wait itself is bounded: the
    # next request cycle is a short interruption retry, not a permanent hold.
    assert _flow(mem)['recall_interrupted'] == mem['tick']
    assert mem['flow']['recall_skip_ticks'] == recall_flow.FORT_RETRY_TICKS


def test_an_escape_move_picker_identity_mismatch_is_preempted_not_unconfirmed():
    """docich#6495: a sortie-owned target picker must not file an escape defect."""
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    recall = _flow(mem)['recall']
    recall['escape_move'] = True
    recall['target_cell'] = [229, 32]
    picker = Screen([], None, '', kind='map_target', marker=(110, 100))
    assert dispatch(mem, picker) == []
    verification = _flow(mem)['escape_move_verification']
    assert verification['status'] == 'dispatch_preempted'
    assert verification['input_sent'] is True
    terminal = next(r for r in mem['_records'] if r['decision'] == 'camp_recall_preempted')
    assert terminal['observed_metric']['escape_move'] is True
    assert terminal['observed_metric']['owner_signals'] == ['identity_mismatch']
    assert terminal['observed_metric']['identity_mismatch'] is True
    assert '崖離脱' in terminal['reason']
    assert 'camp_escape_move_unconfirmed' not in decisions(mem)
    assert 'recall_verification' not in _flow(mem)


def test_terminal_b_is_allowed_only_on_the_proven_recall_picker():
    mem = recall_mem(input_sent=True, stage='await_dispatch')
    recall = _flow(mem)['recall']
    recall['target_cell'] = [100, 100]
    picker = Screen([], None, '', kind='map_target', marker=(102, 100))
    assert dispatch(mem, picker) == [pad('b')]
    verification = _flow(mem)['recall_verification']
    assert verification['status'] == 'arrival_unconfirmed'
    terminal = next(r for r in mem['_records'] if r['decision'] == 'camp_recall_unconfirmed')
    assert terminal['observed_metric']['owner_signals'] == []
    assert terminal['observed_metric']['identity_mismatch'] is False
    # Identity-clean input-sent unconfirmation keeps the existing failure accounting.
    assert _flow(mem)['recall_goal_failures']['280,176']['アルマムーン'] == 1
