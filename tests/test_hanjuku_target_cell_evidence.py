"""A dead-reckoned cell match alone never confirms a sortie target.

g1190 2026-11-16 (local, chapter 9, サヌト>オシロガ): ``target_cell_accepted``
fired with the camera estimate on オシロガ's cell while the picker's marker
stood over the sea north of the island (no castle on screen). The general
walked to the coast and camped - the owner's "出撃先の指定座標が曖昧で、敵城を
うまく捉えられず、崖際にキャンプを作ってしまっている". The cell match now needs
evidence on screen: a Y jump to the target, or a castle roof by the marker.
"""
from pathlib import Path

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import map as m
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_screen import Screen

SEA = Path(__file__).parent / 'fixtures' / 'hanjuku' / 'g1190-ch9-target-marker-over-sea-565.png'
STEP = 'I:c9:サヌト>オシロガ:78'


def memory():
    cell = list(chart.castles(9)['オシロガ'])
    return {'chapter': 9, 'tick': 1000, '_records': [], 'cursor': cell,
            'captured': ['ハヤク', 'タオ', 'サヌト']}


def order():
    return {'step': STEP, 'source': 'サヌト', 'target': 'オシロガ', 'purpose': 'attack'}


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_a_cell_match_with_the_marker_over_the_sea_is_not_confirmed():
    mem = memory()
    screen = Screen([], None, '', kind='map_target', marker=(215, 25))
    with chart.map_context(mem):
        actions = m._unverified_target(screen, mem, order(), read_png(SEA))
    assert actions != [m.pad('a')]
    assert 'target_cell_accepted' not in decisions(mem)
    assert 'target_not_under_marker' in decisions(mem)


def test_a_cell_match_after_a_y_jump_to_the_target_is_confirmed():
    mem = memory()
    mem['y_jumped'] = {STEP: 'オシロガ'}
    screen = Screen([], None, '', kind='map_target', marker=(215, 25))
    with chart.map_context(mem):
        actions = m._unverified_target(screen, mem, order(), read_png(SEA))
    assert actions == [m.pad('a')]
    assert 'target_cell_accepted' in decisions(mem)


def test_owned_move_does_not_accept_the_source_castle_roof(monkeypatch):
    source, target = 'タプロベイン', 'マランマ'
    step = 'A:test:self-target'
    target_cell = list(chart.castles(11)[target])
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'cursor': target_cell,
           'captured': [source, target]}
    order = {'step': step, 'source': source, 'target': target, 'purpose': 'move'}
    screen = Screen([], None, '', kind='map_target', marker=(100, 100))
    frame = object()
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (100, 100), 'clipped': False}])
    monkeypatch.setattr(m, 'observed_cursor_cell',
                        lambda *_args: list(chart.castles(11)[source]))

    with chart.map_context(mem):
        assert m._target_roof_under_marker(screen, mem, frame, order) is False
        actions = m._unverified_target(screen, mem, order, frame)

    assert actions != [m.pad('a')]
    assert 'target_cell_accepted' not in decisions(mem)
    assert 'target_not_under_marker' in decisions(mem)


def test_owned_move_accepts_the_target_castle_roof_constellation(monkeypatch):
    source, target = 'タプロベイン', 'マランマ'
    step = 'A:test:exact-target'
    target_cell = list(chart.castles(11)[target])
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'cursor': target_cell,
           'captured': [source, target]}
    order = {'step': step, 'source': source, 'target': target, 'purpose': 'move'}
    screen = Screen([], None, '', kind='map_target', marker=(100, 100))
    frame = object()
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (100, 100), 'clipped': False}])
    monkeypatch.setattr(m, 'observed_cursor_cell',
                        lambda *_args: list(chart.castles(11)[target]))

    with chart.map_context(mem):
        assert m._target_roof_under_marker(screen, mem, frame, order) is True
        actions = m._unverified_target(screen, mem, order, frame)

    assert actions == [m.pad('a')]
    assert 'target_cell_accepted' in decisions(mem)


def test_owned_move_without_an_exact_constellation_is_not_confirmed(monkeypatch):
    source, target = 'タプロベイン', 'マランマ'
    step = 'A:test:unknown-target-roof'
    target_cell = list(chart.castles(11)[target])
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'cursor': target_cell,
           'captured': [source, target]}
    order = {'step': step, 'source': source, 'target': target, 'purpose': 'move'}
    screen = Screen([], None, '', kind='map_target', marker=(100, 100))
    frame = object()
    monkeypatch.setattr(m, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (100, 100), 'clipped': False}])
    monkeypatch.setattr(m, 'observed_cursor_cell', lambda *_args: None)

    with chart.map_context(mem):
        assert m._target_roof_under_marker(screen, mem, frame, order) is False
        actions = m._unverified_target(screen, mem, order, frame)

    assert actions != [m.pad('a')]
    assert 'target_cell_accepted' not in decisions(mem)
    assert 'target_not_under_marker' in decisions(mem)
