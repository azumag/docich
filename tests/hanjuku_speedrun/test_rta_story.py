"""Story pages are turned in bursts only where nothing can be asked."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import story

A = [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]
B = [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 67}]
PAGE = SimpleNamespace(hand=None)


def test_a_new_game_turns_pages_until_the_first_map():
    mem = {}
    burst = story.step(PAGE, mem, 'dialogue', 'text', A)
    assert sum(a.get('buttons') == ['a'] for a in burst) == story.TAPS
    assert all(a['type'] == 'wait' or a['buttons'] == ['a'] for a in burst)
    mem['chapter'] = 1
    assert story.step(PAGE, mem, 'field', 'map', []) is None
    assert story.step(PAGE, mem, 'dialogue', 'text', A) is None


def test_the_boss_scene_stops_at_the_panel_and_returns_with_the_curtain():
    mem = {'chapter': 1}
    assert story.step(PAGE, mem, 'dialogue', 'text', A) is None
    story.step(PAGE, mem, 'event', 'boss_attack_started', A)
    assert story.step(PAGE, mem, 'dialogue', 'text', A)
    assert story.step(PAGE, mem, 'battle', 'battle', []) is None
    assert story.step(PAGE, mem, 'dialogue', 'text', A) is None
    assert story.step(PAGE, mem, 'concert', 'text', A)


@pytest.mark.parametrize('screen, mem, actions, guarded', [
    (SimpleNamespace(hand=(1, 1)), {}, A, False),          # a choice is on screen
    (PAGE, {}, B, False),                                  # the plan is not an A
    (PAGE, {}, A, True),                                   # another flow holds the input
    (PAGE, {'bijin_gift_hold': True}, [], False),          # a held gift request
    (PAGE, {'bijin_guard': {'chosen': False}}, A, False),
    (PAGE, {'starter_party': {'selected': []}}, A, False),  # the party is being picked
])
def test_anything_that_could_be_a_question_keeps_its_own_pacing(screen, mem, actions, guarded):
    assert story.step(screen, mem, 'dialogue', 'text', actions, guarded=guarded) is None


def test_the_switch_returns_the_single_press(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert story.step(PAGE, {}, 'dialogue', 'text', A) is None


def test_the_opening_ends_at_the_first_map_even_after_a_chapter_transition():
    # g1841 2026-12-24: the mark survived into chapter 2, so the unread frame
    # after every Y press got eight A presses that closed the map again.
    mem = {'chapter': 2, 'chapter_transition_pending': True, 'story_scene': 'opening'}
    assert story.step(PAGE, mem, 'dialogue', 'text', A)
    assert story.step(PAGE, mem, 'field', 'map', []) is None
    assert story.step(PAGE, mem, 'event', 'unknown', []) is None
    mem['chapter_transition_pending'] = True        # the next chapter's end
    assert story.step(PAGE, mem, 'dialogue', 'text', A)


def test_a_boss_already_met_is_fought_not_read():
    # g1841 chapter 6 (2026-12-24 22:51): the bursts picked こうげき in every
    # command box and ココット died with three ビッグウェイブ unused.
    mem = {'chapter': 6, 'boss_hp_seen': {'castle': 'ボス', 'hp': 1457}}
    story.step(PAGE, mem, 'event', 'boss_attack_started', A)
    assert story.step(PAGE, mem, 'dialogue', 'unknown', []) is None
    assert story.step(PAGE, mem, 'concert', 'unknown', []) is None      # the red flash
    mem['boss_hp_seen']['hp'] = 40
    assert story.step(PAGE, mem, 'concert', 'text', A)                  # the curtain


def test_the_first_line_of_the_fight_ends_the_boss_speech():
    mem = {'chapter': 6}
    story.step(PAGE, mem, 'event', 'boss_attack_started', A)
    assert story.step(PAGE, mem, 'dialogue', 'text', A)
    line = SimpleNamespace(hand=None, text='ラズベリー の こうげき！')
    assert story.step(line, mem, 'dialogue', 'text', A) is None
    assert story.step(PAGE, mem, 'dialogue', 'unknown', []) is None
