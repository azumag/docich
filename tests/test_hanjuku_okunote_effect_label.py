"""#2989: the text after a chosen okunote candidate is its effect, not an unread menu.

g1075-1d5f65e9 2026-10-29 JST, リグア defense, レモン 27 vs ビシソワーズ 13:
g1075-okunote-parent-1..4 (14:35:48-50, scroll x3 then おくのて),
g1075-okunote-candidates-1..3 (14:35:51-52, てぶくろ / ブンシーンもどき /
リューキシもどき), g1075-okunote-effect-1..2 (14:35:54/59, the effect
dialogue) and g1075-okunote-return (14:36:05, ビシソワーズ 0). Production
recorded battle_okunote_egg_menu_unread at 14:35:59 although the choice was
made and the battle was won. g1075-okunote-enemy-egg-1..3 (14:14:36-41) are
the opposite: the enemy's たまごをつかう and summon chant right after our B,
before any okunote menu appeared, so that one stays an unread menu.

v2145: the chosen candidate's effect is fast-forwarded like other battle text.
"""
from pathlib import Path

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.flows import battle_menus, okunote
from docich.hanjuku.os_layer.commands import BATTLE_TEXT_HOLD_A_FRAMES, hold_a
from docich.hanjuku.flows.okunote import _scope
from docich.hanjuku.os_layer.phase import classify
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import parse
from docich.hanjuku_screen import Battle, Screen

FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'hanjuku'
HOLD = hold_a(BATTLE_TEXT_HOLD_A_FRAMES)
WAIT = {'type': 'wait', 'ms': 50}
UNREAD, EFFECT = 'battle_okunote_egg_menu_unread', 'battle_okunote_effect_text_limit'


def native(name):
    frame = read_png(FIXTURES / f'g1075-okunote-{name}.png')
    return parse(frame, phase=classify(frame))


def lemon():
    return {'chapter': 3, 'tick': 500, 'battle': {
        'enemy': 'ビシソワーズ', 'ally': 'レモン', 'castle': 'リグア', 'side': 'defense',
        'start_enemy_hp': 27, 'enemy_hp': 13, 'start_ally_hp': 27, 'ally_hp': 27,
        'step': None, 'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
        'card_evidence_version': 1, 'planned_cards': [], 'okunote_only_observed': True,
        'defender_enemy_hp_drop': 14,
        'survival': {'opens': 1, 'menu_ticks': 0, 'cards_checked': 0,
                     'cards_attempted': [], 'egg_attempted': False, 'exhausted': True}}}


def step(screen, mem):
    actions = p.defender_egg_pending_step(screen, mem)
    if actions is None and screen.kind == 'battle_menu':
        actions = p.battle_menu_step(screen, mem)
    elif actions is None and screen.kind == 'okunote_menu':
        actions = p.okunote_step(screen, mem)
    return actions


def choose(mem):
    """The production menu walk up to and including the candidate A."""
    names = ['parent-1', 'parent-2', 'parent-3', 'parent-4',
             'candidates-1', 'candidates-2', 'candidates-3']
    return [step(native(n), mem) for n in names]


def decisions(mem, name):
    return [r for r in mem.get('_records', []) if r['decision'] == name]


def text_frames(mem, screens):
    return [step(s, mem) for s in screens]


EFFECT_TEXT = ['effect-1'] * 4 + ['effect-2'] * 5


def test_native_choice_then_effect_dialogue_keeps_inputs_and_is_not_an_unread_menu():
    mem = lemon()
    assert [a[0]['buttons'] for a in choose(mem)] == [['down']] * 3 + [['a']] + [['down']] * 2 + [['a']]
    assert decisions(mem, 'battle_okunote_select')[-1]['choice'] == 'リューキシもどき'
    # Two more observations of the closing candidate list, then the dialogue.
    assert [step(native('candidates-3'), mem) for _ in range(2)] == [[WAIT]] * 2
    # v2145: the effect is a message box, so it is fast-forwarded from the
    # first readable frame instead of being waited out and closed with B.
    assert text_frames(mem, [native(n) for n in EFFECT_TEXT]) == [[HOLD]] * 9
    assert not decisions(mem, EFFECT) and not decisions(mem, UNREAD)
    ret = native('return')
    assert (ret.kind, ret.battle.ally, ret.battle.enemy, ret.battle.enemy_hp) == (
        'battle', 'レモン', 'ビシソワーズ', 0)
    assert p.defender_egg_pending_step(ret, mem) is None


def summon_chosen():
    mem = lemon()
    cur = mem['battle']
    cur.update(egg_battle=True, enemy_summon_observed=True, summon_scene=True)
    cur['okunote_summon_preempt'] = {
        'opens': 1, 'recorded': True, 'selected': True, 'stage': 'selected'}
    okunote.selected(mem, cur, candidate=True)
    return mem


def unreadable():
    return Screen([], None, '', kind='unknown')


def test_unreadable_frames_after_the_choice_stay_bounded_and_are_not_an_unread_menu():
    # docich#6528: the summon preempt must own these frames too, or the corner
    # reaches the input-stall terminal.
    mem = summon_chosen()
    assert [p.defender_egg_pending_step(unreadable(), mem) for _ in range(9)] == [
        [WAIT]] * 8 + [[p.pad('b')]]
    assert len(decisions(mem, EFFECT)) == 1 and not decisions(mem, UNREAD)
    assert p.defender_egg_pending_step(unreadable(), mem) == [p.pad('b')]


@pytest.mark.parametrize('release', [
    lambda: native('effect-2'),
    lambda: Screen([], None, '', kind='monster_menu'),
], ids=['readable-dialogue', 'readable-box'])
def test_a_summon_battle_stops_closing_once_a_readable_screen_returns(release):
    # g1754 2026-12-22 15:45:31-15:49:06: one timeout left close_pending set
    # for the whole summon battle and B replaced every later fast forward.
    mem = summon_chosen()
    for _ in range(9):
        p.defender_egg_pending_step(unreadable(), mem)
    guard = mem['battle']['okunote_summon_preempt']
    assert guard['close_pending'] is True
    p.defender_egg_pending_step(release(), mem)
    assert 'close_pending' not in guard
    assert p.defender_egg_pending_step(native('effect-2'), mem) == [HOLD]
    assert p.defender_egg_pending_step(unreadable(), mem) is None


def test_the_summon_pace_still_keeps_the_effect_hold_off_the_next_skill_box():
    mem = summon_chosen()
    screen = native('effect-2')
    sent = []
    for _ in range(battle_menus.SUMMON_DIALOGUE_LOOKS):
        actions = p.defender_egg_pending_step(screen, mem)
        assert actions == [HOLD]
        sent.append(battle_menus.summon_dialogue_pace(
            screen, mem, 'dialogue', 'text', actions, 'same'))
    assert sent == [[]] * (battle_menus.SUMMON_DIALOGUE_LOOKS - 1) + [[HOLD]]


def test_a_summon_battle_without_the_pace_latch_gets_it_back():
    mem = summon_chosen()
    mem['battle'].pop('summon_scene')
    p.defender_egg_pending_step(native('effect-2'), mem)
    assert mem['battle']['summon_scene'] is True


@pytest.mark.parametrize('frame', ['candidates-3', 'enemy-egg-1'])
def test_a_list_or_command_box_read_as_text_is_not_effect_dialogue(frame):
    screen = native(frame)
    screen.kind, screen.menu_cursor = 'text', None
    assert p.defender_egg_pending_step(screen, chosen()) == [WAIT]


def kashu_opening():
    mem = {'chapter': 3, 'tick': 400, 'battle': {
        'enemy': 'カシュー', 'ally': 'クミン', 'castle': 'アルマムーン', 'side': 'defense',
        'start_enemy_hp': 39, 'enemy_hp': 37, 'start_ally_hp': 27, 'ally_hp': 27,
        'step': None, 'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
        'card_evidence_version': 1, 'planned_cards': [], 'okunote_only_observed': True,
        'okunote_egg_preempt': {'opens': p.DEFENDER_EGG_OPEN_LIMIT, 'stage': 'opening', 'reason': 'unmeasured_clash_guard_exhausted'}}}
    return mem


def unread_after(mem, screens):
    guard = mem['battle'].get('okunote_egg_preempt')
    if guard is not None:
        guard['opens'] = p.DEFENDER_EGG_OPEN_LIMIT  # terminal unread: no reopen budget left (#2953)
    actions = text_frames(mem, screens)
    assert actions == [[WAIT]] * 8 + [[p.pad('b')]]
    assert len(decisions(mem, UNREAD)) == 1 and not decisions(mem, EFFECT)


def chosen():
    mem = lemon()
    choose(mem)
    return mem


def _native_enemy_egg_before_any_menu():
    mem = kashu_opening()
    frames = [native('enemy-egg-1')] * 3 + [native('enemy-egg-2')] * 3 + [native('enemy-egg-3')] * 3
    assert [f.kind for f in frames] == ['text'] * 9
    return mem, frames


def _parent_chosen_but_list_never_read():
    mem = lemon()
    for n in ['parent-1', 'parent-2', 'parent-3', 'parent-4']:
        step(native(n), mem)
    assert mem['battle']['okunote_attempt']['phase'] == 'parent_selected'
    return mem, [native('effect-2')] * 9


def _scoped(**changes):
    def build():
        mem = chosen()
        mem['battle']['okunote_attempt']['scope'] = _scope(mem, {**mem['battle'], **changes})
        return mem, [native('effect-2')] * 9
    return build


def _attempt(value):
    def build():
        mem = chosen()
        mem['battle']['okunote_attempt'] = value
        return mem, [native('effect-2')] * 9
    return build


def _other_run():
    mem = chosen()
    scope = list(mem['battle']['okunote_attempt']['scope'])
    scope[0] = 'other-run'
    mem['battle']['okunote_attempt']['scope'] = scope
    return mem, [native('effect-2')] * 9


def _menu_stage_unknown_frames():
    mem = lemon()
    step(native('parent-1'), mem)
    assert mem['battle']['okunote_egg_preempt']['stage'] == 'menu'
    return mem, [Screen([], None, '', kind='unknown')] * 9


@pytest.mark.parametrize('build', [
    _native_enemy_egg_before_any_menu,
    _parent_chosen_but_list_never_read,
    _scoped(enemy='カシュー'),
    _scoped(castle='アルマムーン'),
    _attempt(True),
    _attempt({'phase': 'candidate_selected'}),
    _other_run,
    _menu_stage_unknown_frames,
], ids=['native-enemy-egg-first', 'parent-only', 'other-enemy', 'other-castle',
        'attempt-not-dict', 'attempt-without-scope', 'other-run', 'menu-stage-unknown'])
def test_without_this_battles_chosen_candidate_the_limit_stays_an_unread_menu(build):
    mem, frames = build()
    unread_after(mem, frames)


def test_combat_return_after_the_choice_never_reaches_the_text_limit():
    mem = chosen()
    live = Screen([], None, '', kind='battle', battle=Battle('ビシソワーズ', 9, 'レモン', 27))
    p.battle_step(live, mem)
    assert 'okunote_attempt' not in mem['battle']
    assert not decisions(mem, EFFECT) and not decisions(mem, UNREAD)
