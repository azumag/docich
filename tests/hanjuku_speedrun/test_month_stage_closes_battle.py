"""The month's stage closes a fight decided just before it (g2025 2026-12-31 23:25:27)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
HEADER = {'chapter': None, 'year': 3, 'month': 10, 'gold': 12}


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**over):
    return {'ally': 'ガルバンゾー', 'enemy': 'アルテミス', 'castle': 'カルーン', 'side': 'defense',
            'ally_hp': 30, 'enemy_hp': 0, 'start_ally_hp': 30, 'start_enemy_hp': 49,
            'ally_hp_positive_seen': True, 'summon_scene': True, **over}


def _play(cur, first=1):
    """The panel at HP 0, the fade, the curtain picture, then the dated stage."""
    state, seen = {'policy': {'chapter': 5, 'captured': ['カルーン'], 'battle': cur}}, []
    for number in range(first, 5):
        frame = read_png(FRAMES / f'g2025-month-stage-after-battle-{number}.png').resized()
        _, state = decide(frame, state)
        seen += state['_records']
    return seen, state['policy']


def test_the_real_frames_settle_the_win_on_the_first_stage_page():
    seen, mem = _play(_fight())
    assert 'battle' not in mem
    decisions = [r['decision'] for r in seen]
    assert decisions.index('month_stage_battle_closed') < decisions.index('battle_result')
    assert next(r for r in seen if r['decision'] == 'battle_result')['outcome'] == 'win'
    assert 'カルーン' in mem['captured']


def test_an_undecided_fight_stays_open_on_the_same_stage():
    assert 'battle' in _play(_fight(enemy_hp=20), first=2)[1]


def _close(cur, kind='text', header=HEADER, panel=None):
    mem = {'chapter': 5, 'tick': 9, '_records': [], 'battle': cur}
    return battle.close_battle_at_month_stage(mem, SimpleNamespace(kind=kind, header=header, battle=panel, text=''))


@pytest.mark.parametrize(('over', 'view', 'closed'), [
    ({}, {}, True),
    ({'text_stale_n': 1}, {}, False),
    ({'enemy_hp': 5}, {}, False),
    ({'enemy': 'だいじん'}, {}, False),
    ({'enemy_hp': 5, 'ally_hp': 0, 'ally_hp_unread': True, 'ally_hp_positive_seen': False}, {}, False),
    ({}, {'header': None}, False),
    ({}, {'kind': 'unknown'}, False),
    ({}, {'panel': object()}, False),
])
def test_only_a_decided_fight_under_the_dated_header_is_closed(over, view, closed):
    assert _close(_fight(**{'text_stale_n': 3, **over}), **view) is closed
