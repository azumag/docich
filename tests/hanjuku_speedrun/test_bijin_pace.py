"""美女の会話は文字が止まるまでAを送らない（g1841 2026-12-24 09:02）。"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import prompts
from docich.hanjuku_speedrun.hanjuku_pixels import read_png

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku-monthly-visitor'
A = [prompts.pad('a')]


def frame(name):
    return read_png(FIXTURES / f'{name}_g1841.png').resized()


@pytest.mark.parametrize('name,seen', [('bijin', True), ('bijin_wink', True),
                                       ('sugiyama', False), ('recruits', False)])
def test_only_the_beauty_is_recognised(name, seen):
    assert prompts.bijin_on_stage(frame(name)) is seen


def page(text, hand=None):
    return SimpleNamespace(kind='text', hand=hand, lines=[
        SimpleNamespace(y=135, cells=tuple((24 + 8 * i, c) for i, c in enumerate(text)))])


def test_a_growing_line_gets_no_a():
    mem = {'_records': []}
    for text in ('「ど', '「どうし', '「どうしさま', '「どうしさま きょうは'):
        assert prompts.bijin_pace_step(page(text), mem, visitor=True) == []
    assert [r['decision'] for r in mem['_records']] == ['bijin_on_stage']


def test_a_settled_page_is_turned_once():
    mem = {'_records': []}
    got = [prompts.bijin_pace_step(page('「どうしさま'), mem, visitor=True) for _ in range(5)]
    assert got == [[], [], A, [], []]


def test_a_settled_page_is_not_pressed_twice_in_a_row():
    # g1841: if the choice opens between the observation and the press, the
    # press accepts its default. A page that stays on screen after the first
    # A must not be pressed again within a few observations, or the race is
    # re-opened; the slow exhaustion path is the only retry.
    mem = {'_records': []}
    got = [prompts.bijin_pace_step(page('「どうしさま'), mem, visitor=True) for _ in range(11)]
    assert sum(bool(actions) for actions in got) == 1


def test_a_dropped_page_turn_is_retried_by_exhaustion_only():
    mem = {'_records': []}
    got = [prompts.bijin_pace_step(page('「どうしさま'), mem, visitor=True)
           for _ in range(prompts.BIJIN_PACE_MAX + 3)]
    assert sum(bool(actions) for actions in got) == 2


def test_a_page_change_rearms_the_settle_press():
    mem = {'_records': []}
    for _ in range(3):
        prompts.bijin_pace_step(page('「どうしさま'), mem, visitor=True)
    got = [prompts.bijin_pace_step(page('おねがいがあるの'), mem, visitor=True) for _ in range(3)]
    assert got == [[], [], A]


def test_a_frame_without_pixels_is_not_the_beauty():
    assert prompts.bijin_on_stage(SimpleNamespace()) is False
    assert prompts.bijin_on_stage(SimpleNamespace(width=256, height=224)) is False


def test_a_blank_page_is_bounded():
    mem = {'_records': []}
    got = [prompts.bijin_pace_step(page(''), mem, visitor=True) for _ in range(prompts.BIJIN_PACE_MAX)]
    assert got[-1] == A and not any(got[:-1])


def test_other_visitors_are_not_slowed():
    mem = {'_records': [], 'bijin_pace': {'page': 'x', 'same': 1, 'waits': 1}}
    assert prompts.bijin_pace_step(page('「どーも'), mem, visitor=False) is None
    assert 'bijin_pace' not in mem


def test_the_audience_is_not_a_page():
    state = {'policy': {'chapter': 2, 'month': '2-3', 'tick': 1000}}
    sent = []
    for _ in range(5):
        actions, state = orchestrator.decide(frame('bijin_wink'), state)[:2]
        sent += [a for a in actions if a.get('type') == 'pad']
    assert not sent


def test_the_measured_frame_sends_no_a():
    state = {'policy': {'chapter': 2, 'month': '2-3', 'tick': 1000}}
    actions, _ = orchestrator.decide(frame('bijin'), state)[:2]
    assert not any(a.get('type') == 'pad' for a in actions)


def test_the_blond_hero_in_a_story_scene_is_not_her():
    # A mark left by an earlier frame must not hold the story either (09:26-09:39).
    state = {'policy': {'chapter': 2, 'month': '2-7', 'tick': 1000,
                        'bijin_pace': {'page': 'x', 'same': 0, 'waits': 0}}}
    _, state = orchestrator.decide(frame('hero_story'), state)[:2]
    assert not any(r['decision'] == 'bijin_on_stage' for r in state['_records'])
    assert 'bijin_pace' not in (state['policy'].get('flow') or {}) and 'bijin_pace' not in state['policy']


def last_question():
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
    return parse(frame('bijin_dislike'))


def test_the_last_question_is_answered_at_once():
    # 「そんなに いや?」 うむッ!/たりめーだ!: both refuse; the bot waited 135 s here.
    screen = last_question()
    assert 'たりめーだ!' in screen.text
    actions = prompts.bijin_guard_step(screen, {'tick': 5, '_records': []}, phase='concert', visitor=True)
    assert actions[0] == prompts.pad('down')


def test_an_unknown_pair_of_answers_is_refused_by_position(monkeypatch):
    monkeypatch.setattr(prompts, 'BIJIN_DECLINE_TOKENS', ('いかんッ',))
    screen, mem = last_question(), {'tick': 5, '_records': []}
    got = [prompts.bijin_guard_step(screen, mem, phase='concert', visitor=True)
           for _ in range(prompts.BIJIN_UNKNOWN_LABEL_HOLD + 1)]
    assert not any(got[:-1])
    assert got[-1] == [prompts.pad('down')]
