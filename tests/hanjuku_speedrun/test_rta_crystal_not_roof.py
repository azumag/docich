"""g2025 2027-01-01 16:26:46: two blue crystals made ヘリオポリス read as lost."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import castle_roofs
from docich.hanjuku_speedrun.hanjuku.os_layer.world import OWNER_CONFIRM, update_world

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
CURSOR = (140, 120)                 # on the castle itself, as SELECT left it


def saved(name):
    return read_png(FIXTURES / name)


def test_only_the_castle_and_the_house_are_roofs():
    roofs = castle_roofs(saved('g2025-heliopolis-crystals.png'))
    assert [r['kind'] for r in roofs] == ['own', 'own']
    assert [r['box'] for r in roofs if r.get('source') == 'sprite'] == [(130, 115, 165, 133)]


def test_the_cursor_over_the_castle_does_not_lose_it():
    frame = saved('g2025-heliopolis-crystals.png')
    mem = {'chapter': 12, 'tick': 1, 'captured': ['ヘリオポリス', 'ブラックランド'], 'uncertain': True,
           'cursor': [614, 484], '_records': []}
    screen = SimpleNamespace(kind='map', marker=None, cursor=CURSOR)
    for _ in range(OWNER_CONFIRM + 1):
        mem['tick'] += 1
        update_world(screen, mem, frame)
    assert 'ヘリオポリス' in mem['captured'] and not mem.get('lost')
    assert not [r for r in mem['_records'] if r['decision'] == 'castle_lost_observed']


@pytest.mark.parametrize('name', ['g1841-castle-look-diranda-3.png', 'g2025-encounter-mangosteen.png'])
def test_enemy_castles_are_still_roofs(name):
    assert 'enemy' in [r['kind'] for r in castle_roofs(saved(name))]
