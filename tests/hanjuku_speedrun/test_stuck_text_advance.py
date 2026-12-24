"""g1841 2026-12-24 17:39: the story after the last 四季王 got no A for two minutes."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator as O
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen

FRAME = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku_speedrun/ch4_epilogue_puppet_line.png'
SEED = {'enemy': None, 'enemy_expected': '四季王', 'ally': 'アポロン', 'panel': 'boss_entry_seed',
        'precombat': True, 'summon_scene': True, 'castle': '四季王城(北西)', 'side': 'attack',
        'entry_evidence': 'measured_boss_entry', 'cards_used': [], 'cards_selected': [],
        'cards_missing': [], 'cards_unclassified': [], 'plan': None}


def test_the_real_frame_is_advanced_again_and_again():
    frame, state, pressed = read_png(FRAME), {'policy': {'chapter': 4, 'battle': dict(SEED)}}, []
    for _ in range(3 * O.STUCK_TEXT_OBSERVATIONS):
        actions, state = O.decide(frame, state)
        pressed += [a['buttons'] for a in actions if a.get('type') == 'pad']
    assert pressed.count(['a']) >= 2


@pytest.mark.parametrize('extra', [{'text': 'たまごを つかいますか?'}, {'kind': 'yes_no'}])
def test_a_choice_is_never_answered(extra):
    screen = Screen([], (131, 105, 140, 115), **{'text': '「おれは もうダメさ', 'kind': 'text', **extra})
    mem = {'battle': dict(SEED)}
    assert all(O.stuck_text_advance_step(screen, mem, []) is None for _ in range(30))
