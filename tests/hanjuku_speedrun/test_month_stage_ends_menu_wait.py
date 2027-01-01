"""The month's stage ends the wait for a castle menu (g2025 2027-01-01 09:32:01, v2563)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows.map import MENU_OPEN_GRACE_READS
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g-test', 'generation': 1, 'lease_id': 'month-stage'}


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _play(name, count, chapter=10):
    """Repeat one real frame while the castle menu is awaited."""
    state = {'policy': {'chapter': chapter, 'expect_menu': True, 'expect_menu_reads': 5}}
    frame, sent, seen = read_png(FRAMES / name).resized(), [], []
    for _ in range(count):
        actions, state = decide(frame, state, run_identity=IDENTITY)
        sent.append(actions)
        seen += [r['decision'] for r in state['_records']]
    return sent, seen, state['policy']


def test_the_real_month_dialogue_is_advanced_before_the_grace_runs_out():
    sent, seen, mem = _play('g2025-month-stage-after-battle-4.png', 3)
    assert any(a.get('buttons') == ['a'] for actions in sent for a in actions)
    assert 'menu_open_wait' not in seen and 'castle_menu_open_expired' not in seen
    assert 'expect_menu' not in mem


@pytest.mark.parametrize('name', [
    'g2025-month-stage-after-battle-2.png',      # the curtain: nothing readable yet
    'g1874-castle-list-ch4.png',                 # the field's own list: dated with the chapter
    'g1190-ch4-castle-status-panel.png',         # a general's status: dated with the chapter
])
def test_other_frames_keep_the_bounded_wait(name):
    _, _, mem = _play(name, 3, chapter=4)
    assert mem.get('expect_menu') is True
    assert mem['expect_menu_reads'] == 8 < MENU_OPEN_GRACE_READS


def test_the_emergency_switch_keeps_the_old_wait(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    sent, _, mem = _play('g2025-month-stage-after-battle-4.png', 3)
    assert sent == [[], [], []]
    assert mem.get('expect_menu') is True
