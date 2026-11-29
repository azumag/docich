from docich.hanjuku.state.regions import flow as _state_flow
"""v353: a deferred repair waits for idle map time and can never hold sorties.

g1097 2026-11-02: no sortie left for tick 33014-47460 (about 4.6 hours) with
four lost castles and idle generals at home. The base and mechanical charts
were both fine; ``map_step`` was simply never reached.
"""
from pathlib import Path

import pytest

from docich.hanjuku.flows import house
from docich.hanjuku.flows import map as map_flow
from docich.hanjuku.os_layer import navigation, phase as phase_module
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import castle_roofs, parse
from docich.hanjuku.strategy import goals

# The production default pauses repair goals (EGG_REPAIR_DISABLED); these
# tests exercise the repair machinery, so they opt back in.
import pytest as _pytest


@_pytest.fixture(autouse=True)
def _repair_goals_enabled(monkeypatch):
    monkeypatch.setattr(goals, 'EGG_REPAIR_DISABLED', False)

from docich.hanjuku_screen import Screen

FIXTURES = Path(__file__).parent / 'fixtures' / 'hanjuku'
STARVED = FIXTURES / 'g1097-map-sortie-starved.png'


def map_screen():
    return Screen([], None, '', kind='map')


def idle_mem():
    mem = {'chapter': 1, 'tick': 100, 'month': '1-6', '_records': [],
           'recruit_field_scan_attempts': {'scope': [1, '1-6'], 'count': 2},
           'house_field_scan': {'scope': [1, '1-6'], 'tick': 95},
           'house_eggs': {'ゼウス': {'broken': True}},
           'captured': ['カストーラ'], 'garrison': {'カストーラ': ['ゼウス']}}
    goals.refresh(mem)
    return mem


def records(mem, decision):
    return [r for r in mem['_records'] if r['decision'] == decision]


def starved_frame():
    frame = read_png(STARVED).resized()
    return frame, parse(frame, phase=phase_module.classify(frame))


def test_lifetime_alignment_count_blocks_every_later_repair(monkeypatch):
    """An exhausted budget cannot send another correction to a far roof."""
    frame, screen = starved_frame()
    assert screen.kind == 'map'
    # Pin the former offset as a synthetic servo input. The real Lv5 sprite
    # now produces one lower-centred target, tested separately below.
    monkeypatch.setattr(navigation, 'castle_roofs', lambda _: [
        {'kind': 'own', 'box': (98, 83, 127, 101), 'clipped': False, 'target': (112, 93)}])
    stale = {'align_steps': {'HOUSE:source': 838}}
    assert navigation._align_on_roof(screen, stale, frame, {'own'}, 'HOUSE:source') is None
    fresh = {'align_steps': {}}
    assert navigation._align_on_roof(screen, fresh, frame, {'own'}, 'HOUSE:source')


def test_native_large_castle_within_arrival_tolerance_clears_stale_budget():
    frame, screen = starved_frame()
    roofs = castle_roofs(frame)
    assert [(r['kind'], r['level'], r['target']) for r in roofs] == [('own', 5, (112, 111))]
    assert screen.cursor == (108, 104)
    stale = {'align_steps': {'HOUSE:source': 838}}
    assert navigation._align_on_roof(screen, stale, frame, {'own'}, 'HOUSE:source') == 'on'
    assert 'HOUSE:source' not in stale['align_steps']


@pytest.mark.parametrize('next_phase, key', [
    ('castle_open', 'HOUSE:source'),
    ('income_open', 'HOUSE:income'),
])
def test_each_castle_jump_gets_its_own_alignment_budget(monkeypatch, next_phase, key):
    from docich.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'world_cursor', lambda frame: (10.0, 20.0))
    monkeypatch.setattr(readers, 'world_flags', lambda *a: {})
    mem = {'house': {'phase': 'castle_view', 'age': 0}, 'chapter': 5,
           'align_steps': {key: 838, 'other': 2}}
    actions = house._view_move(Screen([], None, '', kind='world_map'), mem, object(),
                               (10.0, 20.0), next_phase)
    assert actions and _state_flow(mem)['house']['phase'] == next_phase
    assert mem['align_steps'] == {'other': 2}


def test_repair_goal_waits_until_map_step_found_no_order():
    """The ledger's bypass is for idle map time, not for any quiet frame."""
    mem = idle_mem()
    assert house.step(map_screen(), mem, None) is None
    assert 'house' not in mem
    assert not records(mem, 'house_goal_dispatch')

    goals.note_map_idle(mem)
    mem['tick'] += 1
    assert house.step(map_screen(), mem, None) is not None
    assert _state_flow(mem)['house']['phase'] == 'open_roster'
    assert records(mem, 'house_goal_dispatch')


def test_stale_idle_mark_does_not_open_the_bypass():
    mem = idle_mem()
    goals.note_map_idle(mem)
    mem['tick'] += goals.MAP_IDLE_WINDOW + 1
    assert house.step(map_screen(), mem, None) is None
    assert not records(mem, 'house_goal_dispatch')


def test_map_step_with_no_order_marks_idle_and_a_ready_order_does_not(monkeypatch):
    monkeypatch.setattr(map_flow, '_off_chart', lambda mem: None)
    monkeypatch.setattr(map_flow, 'next_order', lambda mem: None)
    monkeypatch.setattr(map_flow, 'camp_recall_step', lambda *a: None)
    monkeypatch.setattr(map_flow, '_world_map_wanted', lambda mem: False)
    monkeypatch.setattr(map_flow, 'update_world', lambda *a: None)
    mem = {'chapter': 5, 'tick': 900, '_records': [], 'select_focus_tick': 900}
    assert map_flow.map_step(map_screen(), mem, None) == []
    assert goals.map_idle(mem)

    monkeypatch.setattr(map_flow, 'next_order', lambda m: (_ for _ in ()).throw(AssertionError('stop')))
    busy = {'chapter': 5, 'tick': 900, '_records': [], 'select_focus_tick': 900}
    with pytest.raises(AssertionError, match='stop'):
        map_flow.map_step(map_screen(), busy, None)
    assert not goals.map_idle(busy)


def test_a_world_map_that_y_does_not_close_is_left_with_b(monkeypatch):
    """g1097 07:36:47: 33 Y presses on the picker a battle had left open."""
    monkeypatch.setattr(map_flow, 'world_flags', lambda *a: {'アルマムーン': 'own'})
    monkeypatch.setattr(map_flow, '_apply_world_flags', lambda *a: None)
    monkeypatch.setattr(map_flow, 'world_markers', lambda frame: [])
    screen = Screen([], None, '', kind='world_map')
    mem = {'chapter': 5, 'tick': 100, '_records': []}
    pressed = []
    for _ in range(map_flow.WORLD_MAP_CLOSE_LIMIT + 1):
        pressed.extend(map_flow.world_map_step(screen, mem, object()))
        mem['tick'] += 1
    assert [a['buttons'] for a in pressed] == [['y']] * map_flow.WORLD_MAP_CLOSE_LIMIT + [['b']]
    assert records(mem, 'world_map_picker_escape')


def test_separate_surveys_never_add_up_to_an_escape(monkeypatch):
    monkeypatch.setattr(map_flow, 'world_flags', lambda *a: {'アルマムーン': 'own'})
    monkeypatch.setattr(map_flow, '_apply_world_flags', lambda *a: None)
    monkeypatch.setattr(map_flow, 'world_markers', lambda frame: [])
    screen = Screen([], None, '', kind='world_map')
    mem = {'chapter': 5, 'tick': 100, '_records': []}
    for _ in range(map_flow.WORLD_MAP_CLOSE_LIMIT * 3):
        assert map_flow.world_map_step(screen, mem, object())[0]['buttons'] == ['y']
        mem['tick'] += 200

