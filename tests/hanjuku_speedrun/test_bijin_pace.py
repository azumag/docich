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


def test_a_frame_without_pixels_is_not_the_beauty():
    assert prompts.bijin_on_stage(SimpleNamespace()) is False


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


def test_a_turned_page_is_only_retried_after_the_bounded_wait():
    mem = {'_records': []}
    got = [prompts.bijin_pace_step(page('「どうしさま'), mem, visitor=True)
           for _ in range(3 + prompts.BIJIN_PACE_MAX)]
    assert got[:3] == [[], [], A]
    assert got[3:-1] == [[]] * (prompts.BIJIN_PACE_MAX - 1)
    assert got[-1] == A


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
