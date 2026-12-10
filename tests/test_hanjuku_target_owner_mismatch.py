"""Issue #6628: an attack landing on a castle already ours must not loop."""
from types import SimpleNamespace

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
