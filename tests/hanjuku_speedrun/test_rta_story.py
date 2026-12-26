"""Story pages are turned in bursts only where nothing can be asked."""
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import story
from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from docich.hanjuku_speedrun.hanjuku_screen import parse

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


FIXTURES = Path(__file__).parents[1] / 'fixtures/hanjuku'
# The last fight's record outlives it: its summon pacing withholds the A too.
CURTAIN = {'chapter': 2, 'story_scene': 'boss', 'boss_hp_seen': {'castle': 'ボス', 'hp': 40}}
FIGHT = {'battle': {'castle': 'ボス', 'side': 'attack', 'ally': 'アテナ', 'enemy': 'ボス', 'summon_scene': True}}


@pytest.mark.parametrize('extra', [{}, {'chapter_transition_pending': True}, FIGHT])
@pytest.mark.parametrize('name', ['g1874-story-tv-puppet-lamp', 'g1874-story-tv-puppet-bye'])
def test_the_puppet_on_the_tv_is_not_a_cursor(name, extra):
    # g1874 2026-12-26 13:41:04-13:41:37: four pages of the chapter's end took 33 s.
    frame = read_png(FIXTURES / f'{name}.png').resized()
    screen = parse(frame)
    assert screen.kind == 'text' and screen.hand is not None and not screen.menu_rows
    actions, _ = decide(frame, {'phase': 'dialogue', 'policy': copy.deepcopy({**CURTAIN, **extra})})
    assert sum(a.get('buttons') == ['a'] for a in actions) == story.TAPS


@pytest.mark.parametrize('name', ['g749-hero-athena-30354', 'g1190-load-screen', 'g719-priest-list'])
def test_a_hand_without_the_tv_still_stops_the_burst(name):
    frame = read_png(FIXTURES / f'{name}.png').resized()
    screen = parse(frame)
    assert screen.hand is not None
    assert story.step(screen, dict(CURTAIN), 'dialogue', 'text', [], frame=frame) is None


@pytest.mark.parametrize('hp', [None, 1])
def test_the_burst_ends_with_the_stage_before_a_king(hp):
    # g1874 2026-12-26 17:04:07: キッシュ lost half her HP to a こうげき nobody chose.
    mem = {'chapter': 4, **({'boss_hp_seen': {'castle': '四季王城(北東)', 'hp': hp}} if hp else {})}
    story.step(PAGE, mem, 'event', 'boss_attack_started', A)
    stage, hall = (read_png(FIXTURES / f'g1874-king-{name}.png') for name in ('stage-last-page', 'hall-before-box'))
    turned, _ = decide(stage, {'phase': 'concert', 'policy': copy.deepcopy(mem)})
    assert sum(a.get('buttons') == ['a'] for a in turned) == story.TAPS
    mem['story_scene'] = 'boss'
    assert story.step(PAGE, mem, 'event', 'unknown', []) is None
    assert story.step(PAGE, mem, 'dialogue', 'text', A) is None
    # Without a record the king's name on the stage already stops the A in the dark.
    state = {'phase': 'concert', 'policy': {'chapter': 4}}
    for frame in (stage, hall, hall):
        actions, state = decide(frame, state)
    assert actions == []


def test_another_boss_talking_in_his_hall_gets_one_held_press():
    mem = {'chapter': 6}
    story.step(PAGE, mem, 'event', 'boss_attack_started', A)
    held = story.step(PAGE, mem, 'dialogue', 'text', A)
    assert len(held) == 1 and held[0]['hold_ms'] >= 500
    assert story.step(PAGE, mem, 'event', 'unknown', []) is None
