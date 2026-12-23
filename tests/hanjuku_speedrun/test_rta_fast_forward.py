"""L+R doubles the field clock, and must never look like a decision."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_run
from docich.hanjuku_speedrun.hanjuku.flows import fast_forward

IDLE = {'_input_silence_count': fast_forward.QUIET_OBSERVATIONS}


def test_an_idle_map_is_fast_forwarded():
    hold, = fast_forward.step(IDLE, 'map', 'map', [])
    assert hold['buttons'] == ['l', 'r'] and hold['hold_ms'] == fast_forward.HOLD_MS


@pytest.mark.parametrize('mem, kind, previous, actions', [
    (IDLE, 'map', 'map', [{'type': 'pad', 'buttons': ['a']}]),      # a planned input
    ({'_input_silence_count': 1}, 'map', 'map', []),                # a settle wait
    ({}, 'map', 'map', []),
    (IDLE, 'unknown', 'map', []),
    (IDLE, 'map', 'world_map', []),
    ({**IDLE, 'battle': {'enemy': 'リーキ'}}, 'map', 'map', []),
])
def test_everything_else_keeps_its_input(mem, kind, previous, actions):
    assert fast_forward.step(mem, kind, previous, actions) is actions


def test_the_hold_is_not_an_answer_to_the_screen():
    both = SimpleNamespace(type='pad', buttons=['l', 'r'])
    assert hanjuku_run.is_fast_forward(both)
    assert not hanjuku_run.is_fast_forward(SimpleNamespace(type='pad', buttons=['l']))
    assert not hanjuku_run.is_fast_forward(SimpleNamespace(type='pad', buttons=['a']))
