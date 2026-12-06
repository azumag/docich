"""An unsteered whole map must not stay open forever.

The raw frame digest of the world map changes on every observation (flags
blink, units march), so the no-input streak never accumulates there and the
generic backstop never fires. When every owner returns [] — the live stall
the owner reported as 「Yマップには移行するがカーソルがそのまま停止」 —
the escape alternates B (picker cancel) with Y (survey close).
"""
from pathlib import Path

from docich.hanjuku import orchestrator
from docich.hanjuku.os_layer import screen as screen_module
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import parse
from docich.hanjuku.flows import map as map_flow

FIX = Path(__file__).parent / 'fixtures/hanjuku'


def world_map_screen():
    screen = parse(read_png(FIX / 'g1075-world-map-cursor.png'))
    screen.kind = 'world_map'
    return screen


class DummyFrame:
    def digest(self):
        return 'world-map-frame'


def decide(mem, monkeypatch, kind='world_map'):
    monkeypatch.setattr(orchestrator, 'classify', lambda _frame: kind)
    monkeypatch.setattr(screen_module, 'parse', lambda _frame, phase=None: world_map_screen())
    return orchestrator.decide(DummyFrame(), {'phase': 'field', 'step': 0, 'policy': mem})


def stuck_owner(monkeypatch):
    monkeypatch.setattr(map_flow, 'world_map_step', lambda *args, **kwargs: [])


def memory():
    return {'chapter': 1, 'tick': 100, '_records': []}


def test_a_world_map_no_owner_steers_escapes_with_b_then_y(monkeypatch):
    mem = memory()
    stuck_owner(monkeypatch)
    for _ in range(orchestrator.WORLD_MAP_NO_INPUT_CLOSE - 1):
        actions, state = decide(mem, monkeypatch)
        assert not actions
        mem = state['policy']
    actions, state = decide(mem, monkeypatch)
    assert actions == [orchestrator.pad('b')]
    mem = state['policy']

    # The retry cadence is shorter once the episode is open, and the second
    # escape is Y (the owner-survey close).
    for _ in range(orchestrator.WORLD_MAP_NO_INPUT_RETRY - 1):
        actions, state = decide(mem, monkeypatch)
        assert not actions
        mem = state['policy']
    actions, state = decide(mem, monkeypatch)
    assert actions == [orchestrator.pad('y')]
    escape = next(r for r in state.get('_records') or []
                  if r['decision'] == 'world_map_no_input_escape')
    assert escape['observed_metric']['key'] in ('b', 'y')


def test_a_steered_world_map_never_escapes(monkeypatch):
    mem = memory()
    calls = {'n': 0}

    def steering(screen, mem_arg, frame):
        calls['n'] += 1
        return [orchestrator.pad('left')]

    monkeypatch.setattr(map_flow, 'world_map_step', steering)
    for _ in range(orchestrator.WORLD_MAP_NO_INPUT_CLOSE + 3):
        actions, state = decide(mem, monkeypatch)
        assert actions == [orchestrator.pad('left')]
        mem = state['policy']
    assert '_world_map_no_input' not in mem or not mem['_world_map_no_input'].get('count')
    assert not any(r['decision'] == 'world_map_no_input_escape' for r in state.get('_records') or [])


def test_leaving_the_world_map_drops_the_episode(monkeypatch):
    mem = memory()
    stuck_owner(monkeypatch)
    for _ in range(orchestrator.WORLD_MAP_NO_INPUT_CLOSE - 2):
        _actions, state = decide(mem, monkeypatch)
        mem = state['policy']
    assert mem.get('_world_map_no_input')

    monkeypatch.setattr(orchestrator, 'classify', lambda _frame: 'map')
    field = parse(read_png(FIX / 'g1075-world-map-cursor.png'))
    field.kind = 'map'
    monkeypatch.setattr(screen_module, 'parse', lambda _frame, phase=None: field)
    _actions, state = orchestrator.decide(DummyFrame(), {'phase': 'field', 'step': 0, 'policy': mem})
    assert '_world_map_no_input' not in state['policy']
