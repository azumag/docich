"""v2298: the Y view's blue cursor is not an enemy flag on the castle under it."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.readers import world_flags
from docich.hanjuku_speedrun.hanjuku_screen import Screen

FIXTURES = Path(__file__).parent.parent / 'fixtures/hanjuku'


@pytest.mark.parametrize('name,castle', [
    ('g1075-ch3-y-view-boss-skull.png', 'パタゴーヌ'), ('g1075-world-map-land-cursor.png', 'グリン')])
def test_a_castle_under_the_cursor_is_not_lost(name, castle):
    frame = read_png(FIXTURES / name)
    flags = world_flags(frame, 3)
    assert flags[castle] == 'enemy'                       # what the cursor's blue reads as
    others = [c for c, kind in flags.items() if kind == 'enemy' and c != castle]
    mem = {'chapter': 3, 'captured': [castle, *others], 'lost': [], '_records': [], 'tick': 100}
    screen = Screen([], None, '', kind='world_map')
    for _ in range(3):                                    # a loss needs two reads in a row
        map_flow.world_map_step(screen, mem, frame)
        mem['tick'] += 1
    assert castle in mem['captured'] and castle not in mem['lost']
    assert set(others) <= set(mem['lost'])                # an uncovered enemy flag still counts
