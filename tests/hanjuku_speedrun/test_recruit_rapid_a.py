"""Speedrun: the recruit scene is mashed up to the choice (g1841 19:55:04-19:55:38)."""
import pytest

from docich.actions import parse_actions
from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import month
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from .test_hanjuku_recruit_paid_stall import recruit_memory, text_frame


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def taps(actions):
    return sum(a.get('count', 1) for a in actions if a['type'] != 'wait')


def paid(**sub):
    return recruit_memory(presses=0, recruit_paid_gold=94, paid_candidates=True, **sub)


GREETING = ('ども! しょうぐんえんごかいのものです。', 'しょうぐんの ぼしゅうでございますね?')


def test_the_greeting_is_answered_through_the_notice(monkeypatch):
    monkeypatch.setattr(month, '_recruit_dialog_cash_ready', lambda *a: (True, {}))
    monkeypatch.setattr(month, '_recruit_egg_ready', lambda *a: True)
    mem = recruit_memory(presses=0)
    actions = policy.month_sub_step(text_frame(144, GREETING), mem)
    assert taps(actions) == 3 and _flow(mem)['month_sub']['confirm_sent'] is True


def test_no_fee_is_sent_without_the_cash(monkeypatch):
    monkeypatch.setattr(month, '_recruit_dialog_cash_ready', lambda *a: (False, {}))
    monkeypatch.setattr(month, '_recruit_egg_ready', lambda *a: True)
    actions = policy.month_sub_step(text_frame(144, GREETING), recruit_memory(presses=0))
    assert [a['buttons'] for a in actions] == [['b']]


@pytest.mark.parametrize('line', ['「おめにかかれて こうえいです。', 'それでは いってみましょう!',
                                  'ミュージック スタートッ!!'])
def test_the_pages_before_the_choice_are_mashed(line):
    actions = policy.month_sub_step(text_frame(94, (line,)), paid())
    assert taps(actions) == 6
    assert parse_actions(actions)


@pytest.mark.parametrize('line', ['「さ! だれか ひとり', '「おお! ありがたきしあわせ……',
                                  'エシャロットが はいかに くわわった!', 'エシャロットが'])
def test_one_press_a_page_from_the_choice_on(line):
    actions = policy.month_sub_step(text_frame(94, (line,)), paid())
    assert taps(actions) == 1


def test_blank_pages_after_the_choice_and_in_the_dance_are_held():
    for state in ({'recruit_picked': True}, {'recruit_dance': True}, {'recruit_blank_rapid': 2}):
        screen = text_frame(94, ())
        assert month._recruit_rapid_a(screen, _flow(paid(**state))['month_sub'], True) is None
    assert taps(month._recruit_rapid_a(text_frame(94, ()), _flow(paid())['month_sub'], True)) == 8


def test_the_other_corner_keeps_its_pace(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert taps(policy.month_sub_step(text_frame(94), paid())) == 1
