"""A transfer aimed at our castle that fell meanwhile (g2025 2027-01-01 00:46:10, ジュメルズ)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import map as m
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse

FRAME = read_png(Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g2025-fallen-target-jumeruz.png').resized()
STEP, TARGET = 'A:relay', 'ジュメルズ'
ORDER = {'step': STEP, 'general': 'リーキ', 'source': 'アイアイエー', 'target': TARGET, 'purpose': 'move', 'cards': []}


def _mem(pending=True, **extra):
    return {'chapter': 5, 'tick': 100, '_records': [], 'captured': [TARGET, 'アイアイエー'], 'lost': [],
            'plan': {'active': STEP, 'orders': {STEP: 'pending'}},
            'world_map_flags': {TARGET: 'own'}, 'world_map_pending': {TARGET: 'enemy'} if pending else {},
            'y_jumped': {STEP: TARGET}, 'y_jumped_res': {STEP: [-0.5, 1.0]}, **extra}


def _respond(mem, order=ORDER):
    return m._target_owner_mismatch_response(parse(FRAME), mem, order, FRAME, m.ALIGN_RADIUS)


def test_the_enemy_roof_is_the_second_reading_of_the_loss():
    mem = _mem()
    assert _respond(mem) == [m.pad('b')]
    assert TARGET not in mem['captured'] and TARGET in mem['lost']
    assert mem['plan']['orders'][STEP] == 'failed' and mem['plan']['active'] is None
    assert STEP not in (mem.get('y_jumped') or {})
    assert [r['decision'] for r in mem['_records']].count('castle_lost_observed') == 1


def test_a_first_reading_only_asks_for_the_whole_map():
    mem = _mem(pending=False)
    assert _respond(mem) == [m.pad('b')]
    assert TARGET in mem['captured'] and mem['world_map_pending'] == {TARGET: 'enemy'}
    assert mem['world_map_due'] is True and mem['plan']['orders'][STEP] == 'pending'


@pytest.mark.parametrize('over', [{'y_jumped_res': {STEP: [9, 9]}}, {'y_jumped': {}}, {'captured': ['アイアイエー']}])
def test_a_rough_landing_or_an_enemy_castle_keeps_the_old_path(over):
    mem = _mem(**over)
    assert _respond(mem) is None and mem['plan']['orders'][STEP] == 'pending'


def test_our_own_roof_beside_the_marker_is_no_loss(monkeypatch):
    roofs = m.castle_roofs(FRAME)
    monkeypatch.setattr(m, 'castle_roofs', lambda frame: [*roofs, {**roofs[0], 'kind': 'own', 'clipped': True}])
    assert _respond(_mem()) is None


def test_the_home_castle_is_left_to_its_own_rules():
    home = chart.home_castle(5)
    mem = _mem(y_jumped={STEP: home})
    assert _respond(mem, {**ORDER, 'target': home}) is None
