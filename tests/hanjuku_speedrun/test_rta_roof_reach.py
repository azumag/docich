"""A jump onto the castle's own cell walks to its roof a little further off (g2059 2027-01-02 06:05:08, v2585)."""
import itertools

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import map as m
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation
from .test_hanjuku_align_observation import (FRAME, ORDER, TARGET, install_target_doubles, memory, picker, record,
                                             roof, see)

MOVE = {**ORDER, 'purpose': 'move'}
LIVE = ('own', (128, 143))              # the marker stood at (128, 112)


def _land(monkeypatch, *roofs, order=MOVE, captured=('タタール', TARGET), residual=(-0.8, 1.0)):
    mem = memory(captured=captured, residual=residual)
    install_target_doubles(monkeypatch, order)
    see(monkeypatch, *roofs)
    return mem, m.target_step(picker(128, 112), mem, FRAME)


def test_the_live_landing_walks_down_to_our_roof(monkeypatch):
    mem, actions = _land(monkeypatch, roof(*LIVE))
    assert actions == [m.pad('down', 16)]
    assert record(mem, 'align_failed') is None and mem['near_goal']['goal'] == TARGET
    assert m.target_step(picker(128, 143), mem, FRAME) == [m.pad('a')]


def test_an_attack_walks_to_the_enemy_roof_instead_of_trusting_the_cell(monkeypatch):
    mem, actions = _land(monkeypatch, roof('enemy', (128, 143)), order=ORDER, captured=('タタール',))
    assert actions == [m.pad('down', 16)]
    assert record(mem, 'align_trusted_landing') is None


@pytest.mark.parametrize('roofs, extra', [
    ([roof(*LIVE)], {'residual': (-0.8, 2.0)}),                       # a coarse landing proves no castle
    ([roof('own', (128, 153))], {}),                                  # 41 px
    ([roof('own', (128, 143), clipped=True)], {}),
    ([roof('enemy', (128, 143))], {}),
    ([roof(*LIVE), roof('enemy', (100, 112 - 38))], {}),              # two to choose from
])
def test_otherwise_the_jump_is_made_again(monkeypatch, roofs, extra):
    mem, _ = _land(monkeypatch, *roofs, **extra)
    assert record(mem, 'align_failed')['observed_metric']['outcome'] == 'no_near'


def test_no_other_castle_is_in_reach_of_a_precise_landing():
    for chapter in range(1, 13):
        cells = [cell for cell in chart.castles(chapter).values() if cell]
        assert all(max(abs(a[0] - b[0]), abs(a[1] - b[1])) > 2 * navigation.PRECISE_ALIGN_RADIUS
                   for a, b in itertools.combinations(cells, 2))
