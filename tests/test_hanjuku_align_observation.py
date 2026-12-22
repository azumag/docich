"""Roof alignment diagnosis, and trusting a precise Y landing with no roof near."""
import json
from types import SimpleNamespace

import pytest

from docich.hanjuku.flows import map as m
from docich.hanjuku.os_layer import navigation
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku_screen import Screen

STEP = 'I:c11:タタール>アエンタール:12'
TARGET = 'アエンタール'
FRAME = SimpleNamespace(width=256, height=224)
ORDER = {'step': STEP, 'general': 'ゼウス', 'source': 'タタール', 'target': TARGET,
         'purpose': 'attack', 'cards': []}


def roof(kind='enemy', target=(100, 100), clipped=False, **extra):
    return {'kind': kind, 'target': target, 'clipped': clipped, **extra}


def picker(x=100, y=100):
    return Screen([], None, '', kind='map_target', marker=(x, y))


def see(monkeypatch, *roofs):
    monkeypatch.setattr(navigation, 'castle_roofs', lambda _frame: list(roofs))
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: list(roofs))


def align(mem, screen=None, frame=FRAME, kinds=('enemy',)):
    return navigation._align_on_roof(screen or picker(), mem, frame, kinds, 'k')


# --- what _align_on_roof records ------------------------------------------

@pytest.mark.parametrize('screen,frame,cursor', [
    (Screen([], None, '', kind='map_target'), FRAME, None),
    (picker(), None, [100, 100]),
], ids=['no-marker', 'no-frame'])
def test_no_cursor_or_frame_is_recorded_without_reading_roofs(monkeypatch, screen, frame, cursor):
    monkeypatch.setattr(navigation, 'castle_roofs', lambda _frame: pytest.fail('read'))
    mem = {}
    assert align(mem, screen, frame) is None
    seen = mem['_align_observation']
    assert (seen['outcome'], seen['cursor'], seen['roof_count'], seen['roofs']) == (
        'no_cursor', cursor, 0, [])


def test_no_roof_at_all_is_recorded_as_winter(monkeypatch):
    see(monkeypatch)
    mem = {}
    assert align(mem) == 'on'
    assert mem['_align_observation'] == {
        'cursor': [100, 100], 'kinds': ['enemy'], 'outcome': 'winter_on', 'roof_count': 0,
        'near_expected': 0, 'near_any': 0, 'roofs': []}


def test_only_a_far_roof_is_no_near(monkeypatch):
    see(monkeypatch, roof(target=(200, 100)))
    mem = {}
    assert align(mem) is None
    seen = mem['_align_observation']
    assert (seen['outcome'], seen['roof_count'], seen['near_expected'], seen['near_any']) == (
        'no_near', 1, 0, 0)
    assert seen['roofs'] == [{'kind': 'enemy', 'target': [200, 100], 'dx': 100, 'dy': 0,
                              'clipped': False, 'source': 'colour'}]


@pytest.mark.parametrize('clipped', [False, True])
def test_a_near_roof_of_the_other_owner_counts_as_near_any(monkeypatch, clipped):
    see(monkeypatch, roof('own', (104, 100), clipped))
    mem = {}
    assert align(mem) is None
    seen = mem['_align_observation']
    assert (seen['outcome'], seen['near_expected'], seen['near_any']) == ('no_near', 0, 1)


def test_on_and_servo_are_recorded(monkeypatch):
    see(monkeypatch, roof())
    mem = {}
    assert align(mem) == 'on'
    assert mem['_align_observation']['outcome'] == 'on'
    assert align(mem, picker(86, 100))
    seen = mem['_align_observation']
    assert (seen['outcome'], seen['near_expected'], seen['near_any']) == ('servo', 1, 1)


@pytest.mark.parametrize('x,result,outcome', [
    (94, 'on', 'stall_on'), (80, None, 'stall_none')])
def test_a_stalled_servo_is_recorded(monkeypatch, x, result, outcome):
    see(monkeypatch, roof())
    mem = {}
    align(mem, picker(x))
    align(mem, picker(x))
    assert align(mem, picker(x)) == result
    assert mem['_align_observation']['outcome'] == outcome


@pytest.mark.parametrize('xs,result,outcome', [
    ((80, 88, 94, 95), 'on', 'limit_on'), ((72, 76, 80, 84), None, 'limit_none')])
def test_the_correction_limit_is_recorded(monkeypatch, xs, result, outcome):
    # ALIGN_LIMIT=3 correcting steps are sent while the offset shrinks; the
    # observation after the third correction takes the limit branch.
    see(monkeypatch, roof())
    mem = {}
    for x in xs[:-1]:
        assert align(mem, picker(x))
        assert mem['_align_observation']['outcome'] == 'servo'
    assert align(mem, picker(xs[-1])) == result
    assert mem['_align_observation']['outcome'] == outcome


def test_roofs_are_nearest_first_bounded_labelled_and_json_safe(monkeypatch):
    far = [roof(target=(100 + 10 * i, 100)) for i in range(11, 3, -1)]
    see(monkeypatch, *far,
        roof(target=(120, 100), source='sprite'),
        roof(target=(110, 100), palette='gold'),
        roof('own', (130, 100)))
    mem = {}
    align(mem, kinds={'own', 'enemy'})
    seen = mem['_align_observation']
    assert seen['kinds'] == ['enemy', 'own']
    assert seen['roof_count'] == 11 and len(seen['roofs']) == 8
    assert [r['dx'] for r in seen['roofs']] == [10, 20, 30, 40, 50, 60, 70, 80]
    assert [r['source'] for r in seen['roofs'][:3]] == ['gold', 'sprite', 'colour']
    assert json.loads(json.dumps(seen)) == seen


# --- the sortie target branch ---------------------------------------------

def memory(*, residual=(0, 0), captured=('タタール',)):
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'active': STEP,
           'orders': {STEP: 'pending'}, 'captured': list(captured),
           'world_map_pending': {},
           'near_goal': {'step': STEP, 'goal': TARGET, 'mode': 'target'},
           'cursor': [100, 100],
           'y_jumped': {STEP: TARGET}, 'y_jumped_res': {STEP: list(residual)}}
    _flow(mem)['sortie_attempt'] = {'step': STEP, 'target_seen': False}
    return mem


def install_target_doubles(monkeypatch, order=ORDER):
    monkeypatch.setattr(m, '_drop_stale_y_jump', lambda *_: False)
    monkeypatch.setattr(m, '_order', lambda mem: dict(order))
    monkeypatch.setattr(m, '_hold_locked_boss', lambda *_: None)
    monkeypatch.setattr(m, '_broken_hero_order', lambda *_: False)
    monkeypatch.setattr(m, '_measured_goal', lambda *_args, **_kwargs: [100, 100])
    monkeypatch.setattr(m, '_hold_unrouted_sortie', lambda *_: None)
    monkeypatch.setattr(m, '_near_goal', lambda *_: True)
    monkeypatch.setattr(m, '_want_y_jump', lambda *_: False)
    monkeypatch.setattr(m, 'nav_step', lambda *_args, **_kwargs: [m.pad('left')])
    monkeypatch.setattr(m, '_deploy_input', lambda _screen, _mem, _order, actions, _why: actions)
    monkeypatch.setattr(m, '_deploy_context', lambda *_args, **_kwargs: {'general': 'ゼウス'})
    monkeypatch.setattr(m, 'departure_snapshot', lambda *_: {})


def record(mem, decision):
    found = [r for r in mem['_records'] if r['decision'] == decision]
    return found[0] if found else None


def test_precise_landing_with_only_a_far_own_castle_is_trusted(monkeypatch):
    mem = memory()
    install_target_doubles(monkeypatch)
    see(monkeypatch, roof('own', (200, 100)))

    assert m.target_step(picker(), mem, FRAME) == [m.pad('a')]

    trusted = record(mem, 'align_trusted_landing')['observed_metric']
    assert (trusted['outcome'], trusted['near_any'], trusted['y_jumped'],
            trusted['y_jumped_res'], trusted['chapter']) == ('no_near', 0, TARGET, [0, 0], 11)
    assert record(mem, 'align_failed') is None
    assert record(mem, 'sortie_departure_requested') is not None
    assert mem['cursor'] == [100, 100] and mem['uncertain'] is False
    assert 'near_goal' not in mem


def test_coarse_landing_fails_and_carries_the_diagnosis(monkeypatch):
    mem = memory(residual=(8, 0))
    install_target_doubles(monkeypatch)
    see(monkeypatch, roof('own', (200, 100)))

    assert m.target_step(picker(), mem, FRAME) == [m.pad('left')]

    failed = record(mem, 'align_failed')['observed_metric']
    assert (failed['outcome'], failed['near_any'], failed['y_jumped_res'], failed['chapter']) == (
        'no_near', 0, [8, 0], 11)
    assert failed['roofs'][0]['kind'] == 'own'
    assert record(mem, 'align_trusted_landing') is None


def test_a_coarse_landing_by_a_whole_own_castle_takes_the_owner_mismatch_path(monkeypatch):
    mem = memory(residual=(8, 0))
    install_target_doubles(monkeypatch)
    see(monkeypatch, roof('own', (104, 100)))

    assert m.target_step(picker(), mem, FRAME) == [m.pad('b')]
    assert record(mem, 'target_owner_mismatch') is not None
    assert record(mem, 'align_trusted_landing') is None
    assert record(mem, 'align_failed') is None


def test_a_clipped_own_castle_nearby_is_not_trusted(monkeypatch):
    mem = memory()
    install_target_doubles(monkeypatch)
    see(monkeypatch, roof('own', (104, 100), clipped=True))

    m.target_step(picker(), mem, FRAME)

    assert record(mem, 'align_failed')['observed_metric']['near_any'] == 1
    assert record(mem, 'align_trusted_landing') is None


def test_a_move_to_our_own_castle_is_not_trusted(monkeypatch):
    mem = memory(captured=('タタール', TARGET))
    install_target_doubles(monkeypatch, {**ORDER, 'purpose': 'move'})
    see(monkeypatch, roof('enemy', (200, 100)))

    m.target_step(picker(), mem, FRAME)

    assert record(mem, 'align_failed')['observed_metric']['kinds'] == ['own']
    assert record(mem, 'align_trusted_landing') is None


def test_an_alignment_that_left_no_observation_is_not_trusted(monkeypatch):
    mem = memory()
    install_target_doubles(monkeypatch)
    see(monkeypatch)
    monkeypatch.setattr(m, '_align_on_roof', lambda *_: None)

    m.target_step(picker(), mem, FRAME)

    failed = record(mem, 'align_failed')['observed_metric']
    assert failed == {'y_jumped': TARGET, 'y_jumped_res': [0, 0], 'chapter': 11}


def test_the_boss_is_never_trusted(monkeypatch):
    mem = memory()
    assert m._trust_precise_landing(mem, ORDER, {'near_any': 0})
    monkeypatch.setattr(m.chart, 'is_boss_castle', lambda _name: True)
    assert not m._trust_precise_landing(mem, ORDER, {'near_any': 0})
