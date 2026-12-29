"""美女の会話は待たずに送り、急に開いた選択肢では断りを選ぶ（g1841 2026-12-24 09:02、12-25 02:10）。"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import prompts
from docich.hanjuku_speedrun.hanjuku_pixels import read_png

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku-monthly-visitor'
A = [prompts.pad('a')]


def buttons(actions):
    return [a['buttons'][0] for a in actions or () if a.get('type') == 'pad']


def frame(name):
    return read_png(FIXTURES / f'{name}_g1841.png').resized()


@pytest.mark.parametrize('name,seen', [('bijin', True), ('bijin_wink', True),
                                       ('sugiyama', False), ('recruits', False),
                                       # docich#8497: the blond wandering warrior must not
                                       # fire her detection (he steals the duel screens).
                                       ('hero_story', False)])
def test_only_the_beauty_is_recognised(name, seen):
    assert prompts.bijin_on_stage(frame(name)) is seen


def page(gold):
    return SimpleNamespace(kind='text', hand=None, lines=[], text='「どうしさま', header={'gold': gold})


@pytest.mark.parametrize('gold', [348, None])
def test_every_observation_turns_the_page_with_the_cursor_on_the_refusal(gold):
    mem = {'_records': []}
    for _ in range(3):
        assert buttons(prompts.bijin_pace_step(page(gold), mem, visitor=True)) == ['down', 'a']
    assert [r['decision'] for r in mem['_records']] == ['bijin_on_stage']


def test_an_unreadable_frame_between_her_pages_gets_no_bare_a():
    # g1841 2026-12-25 02:37:06: the generic A accepted her request here.
    mem = {'_records': [], 'tick': 10}
    prompts.bijin_pace_step(page(480), mem, visitor=True)
    blank = SimpleNamespace(kind='unknown', hand=None, lines=[], text='', header=None)
    mem['tick'] = 11
    assert buttons(prompts.bijin_pace_step(blank, mem, visitor=False)) == ['down', 'a']
    mem['tick'] = 20
    assert prompts.bijin_pace_step(blank, mem, visitor=False) is None and 'bijin_pace' not in mem


def test_with_the_gold_for_her_house_the_default_answer_is_taken():
    assert prompts.bijin_pace_step(page(1200), {'_records': []}, visitor=True) == A


def test_a_frame_without_pixels_is_not_the_beauty():
    assert prompts.bijin_on_stage(SimpleNamespace()) is False
    assert prompts.bijin_on_stage(SimpleNamespace(width=256, height=224)) is False


def test_other_visitors_are_not_slowed():
    mem = {'_records': [], 'bijin_pace': {'page': 'x', 'same': 1, 'waits': 1}}
    assert prompts.bijin_pace_step(page(348), mem, visitor=False) is None
    assert 'bijin_pace' not in mem


@pytest.mark.parametrize('name', ['bijin', 'bijin_wink'])
def test_the_measured_frames_never_send_a_bare_a(name):
    state, sent = {'policy': {'chapter': 2, 'month': '2-3', 'tick': 1000}}, []
    for _ in range(5):
        actions, state = orchestrator.decide(frame(name), state)[:2]
        sent += buttons(actions)
    assert sent == ['down', 'a'] * 5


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


@pytest.mark.parametrize('name,cheap', [('bijin_dislike', True), ('bijin', False), ('bijin_wink', False),
                                        ('sugiyama', False), ('recruits', False)])
def test_the_stout_beggar_is_told_from_the_beauty(name, cheap):
    assert prompts.cheap_beggar_on_stage(frame(name)) is cheap


def test_the_stout_beggars_pages_get_the_default_answer():
    mem = {'_records': []}
    assert prompts.bijin_pace_step(page(480), mem, visitor=True, cheap=True) == A
    assert prompts.bijin_pace_step(page(480), mem, visitor=True) == A       # she stays the same one
    assert buttons(prompts.bijin_pace_step(page(10), {'_records': []}, visitor=True, cheap=True)) == ['down', 'a']


@pytest.mark.parametrize('labels,gold,variant', [
    (('うむッ!', 'いかんッ!'), 480, 'accept_cheap_beggar'),
    (('うむッ!', 'いかんッ!'), 10, 'decline_bijin_below_floor'),
    (('うんデヘヘ!', 'けえんな!'), 480, 'decline_bijin_below_floor')])
def test_her_first_question_is_accepted_and_the_beauty_is_refused(monkeypatch, labels, gold, variant):
    screen, mem = last_question(), {'tick': 5, '_records': []}
    screen.header['gold'] = gold
    monkeypatch.setattr(prompts, '_options', lambda _s: [(184, 183, labels[0]), (184, 199, labels[1])])
    monkeypatch.setattr(prompts, 'menu_to', lambda _s, label, **_k: next(
        ('here' for word in labels if word.startswith(label)), None))
    prompts.bijin_guard_step(screen, mem, phase='concert', visitor=True)
    assert [r['strategy_variant'] for r in mem['_records'] if r['decision'] == 'prompt'] == [variant]
