"""Regression: camp recheck keeps ownership through いどう→Y_ROUTE on world_map."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import camp_recheck, map as map_flow
from docich.hanjuku.os_layer import navigation as nav
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.navigation import Y_JUMP_OFFSET
from docich.hanjuku.os_layer.readers import WORLD_MAP_OFFSET
from docich.hanjuku.state.recall_phases import RecallStage
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku_screen import Screen


WORLD = Screen([], None, '', kind='world_map')
IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'yroute-test', 'generation': 1, 'lease_id': 'test'}


class Frame:
    def __init__(self, serial=0):
        self.serial = serial

    def digest(self):
        self.serial += 1
        return f'frame-{self.serial}'


def view_xy(castle):
    x, y = chart.castles(1)[castle]
    ox, oy = Y_JUMP_OFFSET[1]
    return (x / 8 + ox, y / 8 + oy)


def memory(owner):
    mem = {'chapter': 1, 'tick': 10, '_records': [], '_run_identity': dict(IDENTITY),
           'captured': ['アルマムーン', 'キカンドン']}
    state = {
        'stage': RecallStage.DEST, 'steps': 0, 'reads': 0,
        'general': 'ゼウス', 'target': [100, 100], 'map_y_route': True,
        'picker_goal': 'アルマムーン', 'destination_selected': True,
        'retreat_recheck': owner == 'retreat', 'anonymous_recheck': owner == 'anonymous',
        'arrival_check_only': False,
    }
    if owner == 'retreat':
        state.update(identity=dict(IDENTITY), chapter=1, recheck_tick=0)
    else:
        state.update(anonymous_identity=dict(IDENTITY), anonymous_chapter=1)
    _flow(mem)['camp_recheck'] = state
    return mem


def patch_world(monkeypatch, cursor):
    flags = {name: 'own' for name in ('アルマムーン', 'キカンドン', 'ジョンリギ', 'ゴーメン')}
    monkeypatch.setattr(map_flow, 'world_cursor', lambda *_: cursor)
    monkeypatch.setattr(map_flow, 'world_flags', lambda *_: flags)
    monkeypatch.setattr(map_flow, 'world_markers', lambda *_: [])
    monkeypatch.setattr(nav, 'world_cursor', lambda *_: cursor)
    monkeypatch.setattr(nav, 'world_flags', lambda *_: flags)


@pytest.mark.parametrize('owner', ['retreat', 'anonymous'])
def test_camp_recheck_y_route_keeps_owner_and_moves_g_cursor(monkeypatch, owner):
    mem = memory(owner)
    state = _flow(mem)['camp_recheck']
    patch_world(monkeypatch, view_xy('キカンドン'))

    actions = map_flow.world_map_step(WORLD, mem, Frame())

    assert state['stage'] == RecallStage.Y_ROUTE
    assert _flow(mem)['camp_recheck'] is state
    assert actions and all('y' not in action.get('buttons', ()) for action in actions)
    assert any(set(action.get('buttons', ())) & {'left', 'right', 'up', 'down'} for action in actions)
    assert mem['y_jump']['step'] == 'RECALL' and mem['y_jump']['goal'] == 'アルマムーン'
    assert camp_recheck.interrupt(WORLD, mem) is False
    assert _flow(mem)['camp_recheck'] is state

    patch_world(monkeypatch, view_xy('アルマムーン'))
    assert map_flow.world_map_step(WORLD, mem, Frame()) == [pad('a')]
    assert mem['y_jumped']['RECALL'] == 'アルマムーン'
    assert _flow(mem)['camp_recheck'] is state


def test_map_y_route_does_not_resend_y_on_already_open_world_map(monkeypatch):
    mem = memory('anonymous')
    patch_world(monkeypatch, view_xy('キカンドン'))

    actions = map_flow.world_map_step(WORLD, mem, Frame())

    assert actions != [pad('y')]
    assert all('y' not in action.get('buttons', ()) for action in actions)
    assert mem['y_jumps']['RECALL:target'] == 1
    assert mem['y_jump']['moves'] == 1


def test_deferring_y_route_owner_drops_orphaned_recall_jump():
    mem = memory('anonymous')
    state = _flow(mem)['camp_recheck']
    state['stage'] = RecallStage.Y_ROUTE
    mem['y_jump'] = {'step': 'RECALL', 'goal': 'アルマムーン', 'mode': 'target', 'moves': 0, 'wait': 0}

    camp_recheck._defer(mem, state, 'test cleanup')

    assert 'camp_recheck' not in _flow(mem)
    assert 'y_jump' not in mem


def test_world_map_failure_pops_the_camp_recheck_owner_key(monkeypatch):
    mem = memory('anonymous')
    patch_world(monkeypatch, None)
    monkeypatch.setattr(map_flow, 'world_flags', lambda *_: {'アルマムーン': 'enemy'})

    assert map_flow.world_map_step(WORLD, mem, Frame()) == [pad('b')]
    assert 'camp_recheck' not in _flow(mem)
    assert 'recall' not in _flow(mem)
