"""g2025 2027-01-01 16:48:55-16:49:03: the empty box after an okunote is its effect."""
from pathlib import Path

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import okunote
from docich.hanjuku_speedrun.hanjuku.flows.battle_menus import OKUNOTE_EFFECT_PLAY_LIMIT
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import BATTLE_TEXT_HOLD_A_FRAMES, hold_a
from docich.hanjuku_speedrun.hanjuku.os_layer.phase import classify
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
WAIT = [{'type': 'wait', 'ms': 50}]


def native(name):
    frame = read_png(FIXTURES / name)
    phase = classify(frame)
    return parse(frame, phase=phase), phase


def chosen():
    mem = {'chapter': 12, 'tick': 500, '_records': [], 'battle': {
        'enemy': 'ビシソワーズ', 'ally': 'バーミセリ', 'castle': 'アファニア', 'side': 'defense',
        'start_enemy_hp': 27, 'enemy_hp': 27, 'start_ally_hp': 89, 'ally_hp': 89, 'step': None,
        'cards_used': [], 'cards_selected': [], 'cards_unclassified': [], 'planned_cards': [],
        'egg_battle': True, 'enemy_summon_observed': True, 'summon_scene': True,
        'okunote_summon_preempt': {'opens': 1, 'recorded': True, 'selected': True, 'stage': 'selected'}}}
    okunote.selected(mem, mem['battle'], candidate=True)
    return mem


def limits(mem):
    return [r for r in mem['_records'] if r['decision'] == 'battle_okunote_effect_text_limit']


def test_the_empty_box_after_the_effect_lines_is_waited_out():
    mem = chosen()
    line, phase = native('g2025-okunote-effect-line.png')
    assert line.kind == 'text'
    assert p.defender_egg_pending_step(line, mem, phase=phase) == [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    empty, phase = native('g2025-okunote-effect-empty-box.png')
    assert (empty.kind, phase) == ('unknown', 'dialogue')
    assert [p.defender_egg_pending_step(empty, mem, phase=phase) for _ in range(12)] == [WAIT] * 12
    assert not limits(mem)


def test_a_screen_that_really_stopped_is_still_bounded():
    mem = chosen()
    line, phase = native('g2025-okunote-effect-line.png')
    p.defender_egg_pending_step(line, mem, phase=phase)
    empty, phase = native('g2025-okunote-effect-empty-box.png')
    for _ in range(OKUNOTE_EFFECT_PLAY_LIMIT + 8):
        assert p.defender_egg_pending_step(empty, mem, phase=phase) == WAIT
    assert p.defender_egg_pending_step(empty, mem, phase=phase) == [p.pad('b')]
    assert len(limits(mem)) == 1


def test_an_empty_box_before_any_effect_line_keeps_the_short_bound():
    mem = chosen()
    empty, phase = native('g2025-okunote-effect-empty-box.png')
    for _ in range(8):
        assert p.defender_egg_pending_step(empty, mem, phase=phase) == WAIT
    assert p.defender_egg_pending_step(empty, mem, phase=phase) == [p.pad('b')]
