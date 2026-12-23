"""Target roof walk evidence: skip the Y jump only for a geometrically identified roof.

Owner 2026-12-24: unnecessary whole-map jumps. The walk is allowed only when
the visible roof projects through the camera transform onto the goal cell, so
a same-colour neighbour or a lone wrong castle cannot pass (the 2026-11-16
lone-roof/clipped-roof failure shape), while the corridor-adjacent target does.
"""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import map as m
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation
from docich.hanjuku_speedrun.hanjuku.os_layer.navigation import (
    ROOF_WALK_IDENT_PX, ROOF_WALK_SCREEN_PX, target_roof_walk_evidence)
from docich.hanjuku_speedrun.hanjuku_screen import Screen

FRAME = SimpleNamespace(width=256, height=224)
ORDER = {'step': 'X', 'general': 'ゼウス', 'source': 'タタール', 'target': 'アエンタール',
         'purpose': 'attack', 'cards': []}

# Camera geometry shared by the unit tests: marker at screen (100, 100) sits on
# world (300, 300), so the transform is (200, 200) and the goal (340, 340)
# appears on screen at (140, 140) — 40 px per axis from the marker.
SCREEN_POS = (100, 100)
WORLD_POS = [300, 300]
GOAL = [340, 340]
TARGET_ROOF_SCREEN = (140, 140)


def roof(kind='enemy', target=TARGET_ROOF_SCREEN, clipped=False, **extra):
    return {'kind': kind, 'target': target, 'clipped': clipped, **extra}


def picker(x=SCREEN_POS[0], y=SCREEN_POS[1]):
    return Screen([], None, '', kind='map_target', marker=(x, y))


def see(monkeypatch, *roofs):
    monkeypatch.setattr(navigation, 'castle_roofs', lambda _frame: list(roofs))
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: list(roofs))


def mem(**extra):
    return {'chapter': 1, 'tick': 100, 'cursor': list(WORLD_POS), '_records': [], **extra}


def evidence(monkeypatch, screen=None, memory=None, order=None, goal=GOAL, kinds=('enemy',), roofs=None):
    if roofs is None:
        roofs = list(navigation.castle_roofs(FRAME))
    return target_roof_walk_evidence(screen or picker(), memory if memory is not None else mem(),
                                     FRAME, order or dict(ORDER), goal, kinds, roofs)


def test_the_identified_target_roof_is_walked_to(monkeypatch):
    see(monkeypatch, roof())
    found = evidence(monkeypatch)
    assert found is not None and found['target'] == list(TARGET_ROOF_SCREEN) or found['target'] == TARGET_ROOF_SCREEN


def test_no_marker_or_frame_fails_closed(monkeypatch):
    see(monkeypatch, roof())
    assert evidence(monkeypatch, screen=Screen([], None, '', kind='map_target')) is None
    assert target_roof_walk_evidence(picker(), mem(), None, dict(ORDER), GOAL, ('enemy',), [roof()]) is None


def test_boss_targets_always_jump(monkeypatch):
    see(monkeypatch, roof())
    order = {**ORDER, 'target': 'ボス'}
    assert evidence(monkeypatch, order=order) is None


def test_uncertain_or_missing_cursor_fails_closed(monkeypatch):
    see(monkeypatch, roof())
    assert evidence(monkeypatch, memory=mem(uncertain=True)) is None
    unsure = mem()
    unsure.pop('cursor')
    assert evidence(monkeypatch, memory=unsure) is None


def test_a_second_same_kind_roof_is_ambiguous(monkeypatch):
    see(monkeypatch, roof(), roof(target=(150, 140)))
    assert evidence(monkeypatch) is None


def test_a_clipped_or_unproven_roof_is_no_proof(monkeypatch):
    see(monkeypatch, roof(clipped=True))
    assert evidence(monkeypatch) is None
    unclipped_unknown = {'kind': 'enemy', 'target': list(TARGET_ROOF_SCREEN)}
    see(monkeypatch, unclipped_unknown)
    assert evidence(monkeypatch) is None


def test_the_wrong_owner_kind_is_not_walked_to(monkeypatch):
    see(monkeypatch, roof(kind='own'))
    assert evidence(monkeypatch) is None


def test_another_kind_in_range_does_not_block_the_identified_roof(monkeypatch):
    see(monkeypatch, roof(), roof(kind='own', target=(120, 120)))
    assert evidence(monkeypatch) is not None


def test_a_roof_beyond_walk_range_jumps(monkeypatch):
    far = (TARGET_ROOF_SCREEN[0] + ROOF_WALK_SCREEN_PX, TARGET_ROOF_SCREEN[1])
    see(monkeypatch, roof(target=far))
    assert evidence(monkeypatch) is None


def test_a_lone_same_kind_roof_off_the_goal_cell_is_not_the_target(monkeypatch):
    # The review shape: the only visible enemy roof belongs to a neighbouring
    # castle, 40 px of world away from the goal. Colour and uniqueness pass;
    # the geometric projection must not.
    shifted = (TARGET_ROOF_SCREEN[0] + ROOF_WALK_IDENT_PX + 20, TARGET_ROOF_SCREEN[1])
    see(monkeypatch, roof(target=shifted))
    assert evidence(monkeypatch) is None


def test_the_projection_tolerance_boundary(monkeypatch):
    inside = (TARGET_ROOF_SCREEN[0] + ROOF_WALK_IDENT_PX, TARGET_ROOF_SCREEN[1])
    see(monkeypatch, roof(target=inside))
    assert evidence(monkeypatch) is not None
    outside = (TARGET_ROOF_SCREEN[0] + ROOF_WALK_IDENT_PX + 1, TARGET_ROOF_SCREEN[1])
    see(monkeypatch, roof(target=outside))
    assert evidence(monkeypatch) is None


def test_a_missing_goal_or_malformed_cursor_fails_closed(monkeypatch):
    see(monkeypatch, roof())
    assert evidence(monkeypatch, goal=None) is None
    assert evidence(monkeypatch, memory=mem(cursor=[1])) is None
    assert evidence(monkeypatch, memory=mem(cursor='bad')) is None


# --- integration through target_step ----------------------------------------

from docich.hanjuku_speedrun import hanjuku_chart as chart


def target_order():
    found = next((o for o in chart.orders(1) if o['step'] == '1-A3'), None)
    return found or chart.orders(1)[0]


def target_mem(goal):
    """World cursor 60 px west of the goal: beyond Y_JUMP_FAR, so without roof
    evidence the jump fires — the wasteful-jump window the owner reported."""
    return {'chapter': 1, 'tick': 20, 'orders': {}, '_records': [],
            'cursor': [goal[0] - 60, goal[1]], 'garrison': {}}


def target_screen_geometry(goal, memory):
    """The screen roof position consistent with the cursor's camera transform,
    for a picker marker at screen (100, 100)."""
    world = memory['cursor']
    return (goal[0] - world[0] + 100, goal[1] - world[1] + 100)


def test_positive_evidence_suppresses_the_jump(monkeypatch):
    order = target_order()
    goal = chart.aim_cell(1, order['source'], order['target'])
    memory = target_mem(goal)
    memory['active'] = order['step']
    memory['orders'] = {order['step']: 'pending'}
    screen_pos = target_screen_geometry(goal, memory)
    assert abs(screen_pos[0] - 100) <= ROOF_WALK_SCREEN_PX and abs(screen_pos[1] - 100) <= ROOF_WALK_SCREEN_PX
    see(monkeypatch, roof(target=screen_pos))
    monkeypatch.setattr(m, 'nav_step', lambda *_a, **_k: ['walk'])
    m.target_step(picker(), memory, FRAME)
    assert not memory.get('y_jump'), 'the jump must not open while the roof is identified'
    assert not (memory.get('y_jumps') or {}).get(f"{order['step']}:target")
    walked = [r for r in memory['_records'] if r.get('decision') == 'target_roof_walk']
    assert walked, 'the jump veto is recorded once for the monthly audit'
    assert walked[0]['observed_metric']['roof'] == list(screen_pos)


def test_the_veto_is_recorded_once_per_target(monkeypatch):
    order = target_order()
    goal = chart.aim_cell(1, order['source'], order['target'])
    memory = target_mem(goal)
    memory['active'] = order['step']
    memory['orders'] = {order['step']: 'pending'}
    screen_pos = target_screen_geometry(goal, memory)
    see(monkeypatch, roof(target=screen_pos))
    monkeypatch.setattr(m, 'nav_step', lambda *_a, **_k: ['walk'])
    m.target_step(picker(), memory, FRAME)
    m.target_step(picker(), memory, FRAME)
    walked = [r for r in memory['_records'] if r.get('decision') == 'target_roof_walk']
    assert len(walked) == 1


def test_a_geometrically_wrong_roof_still_jumps(monkeypatch):
    order = target_order()
    goal = chart.aim_cell(1, order['source'], order['target'])
    memory = target_mem(goal)
    memory['active'] = order['step']
    memory['orders'] = {order['step']: 'pending'}
    screen_pos = target_screen_geometry(goal, memory)
    wrong = (screen_pos[0] + ROOF_WALK_IDENT_PX + 30, screen_pos[1])
    if abs(wrong[0] - 100) > ROOF_WALK_SCREEN_PX:
        wrong = (screen_pos[0], screen_pos[1] + ROOF_WALK_IDENT_PX + 30)
    see(monkeypatch, roof(target=wrong))
    monkeypatch.setattr(m, 'nav_step', lambda *_a, **_k: ['walk'])
    m.target_step(picker(), memory, FRAME)
    assert memory.get('y_jump'), 'a roof that is not the target castle must fall back to the jump'


def test_no_roof_visible_still_jumps(monkeypatch):
    order = target_order()
    goal = chart.aim_cell(1, order['source'], order['target'])
    memory = target_mem(goal)
    memory['active'] = order['step']
    memory['orders'] = {order['step']: 'pending'}
    see(monkeypatch)
    monkeypatch.setattr(m, 'nav_step', lambda *_a, **_k: ['walk'])
    m.target_step(picker(), memory, FRAME)
    assert memory.get('y_jump'), 'without visible evidence the jump is unchanged'
