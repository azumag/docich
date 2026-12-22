"""Issue #6628: an attack landing on a castle already ours must not loop."""
from types import SimpleNamespace

import pytest

from docich.hanjuku.flows import map as m
from docich.hanjuku.os_layer.world import CAPTURE_READ_DELAY
from docich.hanjuku.state.regions import plan as _plan_region, flow as _flow
from docich.hanjuku_screen import Screen

STEP = 'I:c11:タタール>アエンタール:12'
TARGET = 'アエンタール'
FRAME = SimpleNamespace(width=256, height=224)
ORDER = {'step': STEP, 'general': 'ゼウス', 'source': 'タタール', 'target': TARGET,
         'purpose': 'attack', 'cards': []}


def memory(pending=None):
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'active': STEP,
           'orders': {STEP: 'pending'}, 'captured': ['タタール'],
           'lost': [TARGET], 'world_map_flags': {TARGET: 'enemy'},
           'world_map_pending': dict(pending or {}),
           'near_goal': {'step': STEP, 'goal': TARGET, 'mode': 'target'},
           'cursor': [100, 100]}
    _flow(mem)['sortie_attempt'] = {'step': STEP, 'target_seen': False}
    return mem


def picker(x=100, y=100):
    return Screen([], None, '', kind='map_target', marker=(x, y))


def install_target_doubles(monkeypatch, *, near_goal=True):
    monkeypatch.setattr(m, '_drop_stale_y_jump', lambda *_: False)
    monkeypatch.setattr(m, '_order', lambda mem: dict(ORDER))
    monkeypatch.setattr(m, '_hold_locked_boss', lambda *_: None)
    monkeypatch.setattr(m, '_broken_hero_order', lambda *_: False)
    monkeypatch.setattr(m, '_measured_goal', lambda *_args, **_kwargs: [100, 100])
    monkeypatch.setattr(m, '_hold_unrouted_sortie', lambda *_: None)
    monkeypatch.setattr(m, '_near_goal', lambda *_: near_goal)
    monkeypatch.setattr(m, '_align_on_roof', lambda *_: None)
    monkeypatch.setattr(m, '_want_y_jump', lambda *_: False)
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (104, 100), 'clipped': False}])


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_pending_own_flag_and_own_roof_confirm_capture_and_settle(monkeypatch):
    mem = memory({TARGET: 'own'})
    install_target_doubles(monkeypatch)

    actions = m.target_step(picker(), mem, FRAME)

    assert actions == [m.pad('b'), m.pad('b')]
    assert TARGET in mem['captured']
    assert TARGET not in mem['lost']
    assert mem['castle_ownership'][TARGET]['owner'] == 'own'
    assert mem['world_map_flags'][TARGET] == 'own'
    assert mem['world_map_pending'] == {}
    assert mem['roster_read_due'][TARGET] == mem['tick'] + CAPTURE_READ_DELAY
    assert _plan_region(mem)['orders'][STEP] == 'done'
    assert 'castle_owned_observed' in decisions(mem)
    assert 'sortie_settled_owned_target' in decisions(mem)
    assert 'align_failed' not in decisions(mem)


def test_own_roof_without_pending_flag_backs_out_for_world_map(monkeypatch):
    mem = memory()
    install_target_doubles(monkeypatch)
    mem['y_jumped'] = {STEP: TARGET}
    mem['y_jumped_res'] = {STEP: (0, 0)}

    actions = m.target_step(picker(), mem, FRAME)

    assert actions == [m.pad('b')]
    assert mem['world_map_due'] is True
    assert 'target_owner_mismatch' in decisions(mem)
    assert 'align_failed' not in decisions(mem)
    assert 'target_not_under_marker' not in decisions(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not (mem.get('target_cancel') or {}).get(STEP)
    assert 'near_goal' not in mem
    assert 'sortie_attempt' not in _flow(mem)
    assert not (mem.get('y_jumped') or {}).get(STEP)


def test_arrival_with_only_own_roof_uses_the_same_mismatch_backout(monkeypatch):
    mem = memory()
    install_target_doubles(monkeypatch, near_goal=False)
    monkeypatch.setattr(m, 'nav_step', lambda *_args, **_kwargs: 'arrived')
    monkeypatch.setattr(m, '_target_roof_under_marker', lambda *_: False)

    actions = m.target_step(picker(101, 100), mem, FRAME)

    assert actions == [m.pad('b')]
    assert mem['world_map_due'] is True
    assert 'target_owner_mismatch' in decisions(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'


# g1635 2026-12-11 ch12: the interim retake of アファニア (purpose 'retake')
# landed precisely on our own roof (エピィ had already recaptured it) and
# reopened the Y view 7-8 times per episode, because only 'attack' took the
# owner-mismatch exit.
RETAKE = {**ORDER, 'purpose': 'retake'}


def install_retake_doubles(monkeypatch, *, near_goal=True):
    install_target_doubles(monkeypatch, near_goal=near_goal)
    monkeypatch.setattr(m, '_order', lambda mem: dict(RETAKE))


def test_retake_landing_on_our_own_roof_backs_out_for_world_map(monkeypatch):
    mem = memory()
    install_retake_doubles(monkeypatch)
    mem['y_jumped'] = {STEP: TARGET}
    mem['y_jumped_res'] = {STEP: (-0.5, -1.0)}

    actions = m.target_step(picker(), mem, FRAME)

    assert actions == [m.pad('b')]
    assert mem['world_map_due'] is True
    assert 'target_owner_mismatch' in decisions(mem)
    assert 'align_failed' not in decisions(mem)
    mismatch = next(r for r in mem['_records'] if r['decision'] == 'target_owner_mismatch')
    assert mismatch['observed_metric']['purpose'] == 'retake'
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not (mem.get('y_jumped') or {}).get(STEP)


def test_retake_with_pending_own_flag_confirms_recapture_and_settles(monkeypatch):
    mem = memory({TARGET: 'own'})
    install_retake_doubles(monkeypatch)

    actions = m.target_step(picker(), mem, FRAME)

    assert actions == [m.pad('b'), m.pad('b')]
    assert TARGET in mem['captured']
    assert TARGET not in mem['lost']
    assert mem['world_map_flags'][TARGET] == 'own'
    assert _plan_region(mem)['orders'][STEP] == 'done'
    assert 'castle_owned_observed' in decisions(mem)
    assert 'sortie_settled_owned_target' in decisions(mem)
    assert 'align_failed' not in decisions(mem)


def test_retake_arrival_with_only_own_roof_uses_the_same_backout(monkeypatch):
    mem = memory()
    install_retake_doubles(monkeypatch, near_goal=False)
    monkeypatch.setattr(m, 'nav_step', lambda *_args, **_kwargs: 'arrived')
    monkeypatch.setattr(m, '_target_roof_under_marker', lambda *_: False)

    actions = m.target_step(picker(101, 100), mem, FRAME)

    assert actions == [m.pad('b')]
    assert 'target_owner_mismatch' in decisions(mem)


def test_a_move_never_takes_the_owner_mismatch_exit(monkeypatch):
    mem = memory()
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (104, 100), 'clipped': False}])
    move = {**ORDER, 'purpose': 'move'}
    assert not m._own_only_roof_near_marker(picker(), mem, FRAME, move, 24)
    assert m._own_only_roof_near_marker(picker(), mem, FRAME, RETAKE, 24)


def test_a_retake_beside_an_enemy_roof_is_not_a_mismatch(monkeypatch):
    mem = memory()
    roofs = [{'kind': 'own', 'target': (104, 100), 'clipped': False},
             {'kind': 'enemy', 'target': (96, 100), 'clipped': False}]
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: roofs)
    assert not m._own_only_roof_near_marker(picker(), mem, FRAME, RETAKE, 24)
    roofs.pop()
    assert m._own_only_roof_near_marker(picker(), mem, FRAME, RETAKE, 24)


# g1754 2026-12-22 23:12: a fight cut in while エピィ was aiming at the lost
# アファニア and a comrade took it back meanwhile. The order was thrown away, the
# picker stayed open through the next fights and the castle fell again.
def _landed(monkeypatch, order=RETAKE, *, roof=(100, 100), aligned='on', near_goal=True):
    install_target_doubles(monkeypatch, near_goal=near_goal)
    seen = []
    monkeypatch.setattr(m, '_order', lambda mem: dict(order))
    monkeypatch.setattr(m, '_align_on_roof', lambda s, mem, f, kinds, key: seen.append(kinds) or aligned)
    monkeypatch.setattr(m, 'castle_roofs', lambda _f: [{'kind': 'own', 'target': roof, 'clipped': False}])
    monkeypatch.setattr(m, 'departure_snapshot', lambda *_a: {})
    monkeypatch.setattr(m, '_deploy_context', lambda *_a, **_k: {'general': 'ゼウス'})
    mem = memory()
    mem['y_jumped'] = {STEP: TARGET}
    mem['y_jumped_res'] = {STEP: (-0.5, 1.0)}
    return mem, seen


@pytest.mark.parametrize('order', [ORDER, RETAKE])
def test_a_castle_that_became_ours_under_the_marker_is_reinforced(monkeypatch, order):
    mem, seen = _landed(monkeypatch, order)

    actions = m.target_step(picker(), mem, FRAME)

    assert m.pad('a') in actions and m.pad('b') not in actions
    assert seen == [('own',)]
    assert _flow(mem)['departure_request']['target'] == TARGET
    assert _flow(mem)['departure_request']['snapshot']['purpose'] == 'move'
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert mem['world_map_due'] is True
    assert 'sortie_target_reinforced' in decisions(mem)
    assert 'target_owner_mismatch' not in decisions(mem)


def test_the_marker_is_walked_onto_the_roof_before_reinforcing(monkeypatch):
    mem, _ = _landed(monkeypatch, roof=(112, 100), aligned=[m.pad('right')])
    assert m.target_step(picker(), mem, FRAME) == [m.pad('right')]
    assert 'departure_request' not in _flow(mem)


def test_an_estimated_arrival_beside_the_roof_is_not_confirmed(monkeypatch):
    mem, _ = _landed(monkeypatch, roof=(118, 100), aligned=None, near_goal=False)
    monkeypatch.setattr(m, 'nav_step', lambda *_a, **_k: 'arrived')
    assert m.pad('a') not in m.target_step(picker(), mem, FRAME)
    assert 'departure_request' not in _flow(mem)


def test_a_coarse_landing_never_reinforces_a_neighbour(monkeypatch):
    mem, _ = _landed(monkeypatch, aligned=None)
    mem['y_jumped_res'] = {STEP: (9, 0)}
    assert m.target_step(picker(), mem, FRAME) == [m.pad('b')]
    assert 'target_owner_mismatch' in decisions(mem)
