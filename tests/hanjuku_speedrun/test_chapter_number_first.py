"""The next chapter's first map reads the chapter number first (g2025 2027-01-01 11:11:04, v2564)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.strategy import campaign
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g-test', 'generation': 1, 'lease_id': 'chapter-number'}
FIRST_MAP, MAIN_MENU = 'g2025-ch11-first-map.png', 'g2025-ch11-main-menu-header.png'


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _departed():
    """Chapter 10 is over: its starter party has just left."""
    mem = {'chapter': 10, 'tick': 5}
    campaign.finish_chapter(mem)
    mem.pop('_records', None)
    mem['world_map_due'] = True
    return {'policy': mem}


def _see(name, state):
    actions, state = decide(read_png(FRAMES / name).resized(), state, run_identity=IDENTITY)
    return actions, state, [r['decision'] for r in state['_records']]


def test_the_first_map_opens_the_menu_and_its_header_gives_the_chapter():
    actions, state, seen = _see(FIRST_MAP, _departed())
    assert actions[0]['buttons'] == ['x']
    assert 'chapter_number_open' in seen and 'world_map_open' not in seen
    _, state, seen = _see(MAIN_MENU, state)
    assert 'chapter_seen' in seen
    assert state['policy']['chapter'] == 11
    assert 'chapter_number_unread' not in state['policy']
    _, _, seen = _see(FIRST_MAP, state)
    assert 'chapter_number_open' not in seen       # the number is known now


def test_a_menu_that_never_opens_gives_the_map_back():
    state, opened = _departed(), 0
    for _ in range(4):
        _, state, seen = _see(FIRST_MAP, state)
        opened += seen.count('chapter_number_open')
    assert opened == campaign.CHAPTER_NUMBER_READS


def test_an_ordinary_map_and_the_emergency_switch_are_unchanged(monkeypatch):
    _, _, seen = _see(FIRST_MAP, {'policy': {'chapter': 11, 'tick': 5}})
    assert 'chapter_number_open' not in seen
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    _, _, seen = _see(FIRST_MAP, _departed())
    assert 'chapter_number_open' not in seen
