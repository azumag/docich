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


class _Keys:
    def __init__(self):
        self.log = []

    def hold_in_background(self, keys, ms):
        self.log.append(('hold', tuple(keys), ms))
        return SimpleNamespace(cancel=lambda *, release: self.log.append(('cancel', release)))

    def tap(self, keys, ms):
        self.log.append(('tap', tuple(keys)))


def test_the_wait_stays_held_until_another_button_is_pressed(monkeypatch):
    from docich.actions import Action
    from docich.adapters.retroarch import RetroArchAdapter
    adapter = object.__new__(RetroArchAdapter)
    keys = _Keys()
    adapter.ctx = SimpleNamespace(xkit=keys, game=SimpleNamespace(name='hanjuku-speedrun'))
    monkeypatch.setattr(adapter, '_ensure_focus', lambda: None)
    monkeypatch.setattr(adapter, '_resolved_buttons', lambda: {b: (b, b) for b in 'lra'})
    wait = Action(type='pad', buttons=['l', 'r'], hold_ms=2000)
    adapter._act(wait)
    adapter._act(wait)
    adapter._act(Action(type='pad', buttons=['a']))
    adapter._act(Action(type='pad', buttons=['a']))
    assert keys.log == [('hold', ('l', 'r'), 2500), ('cancel', False), ('hold', ('l', 'r'), 2500),
                        ('cancel', True), ('tap', ('a',)), ('tap', ('a',))]
    keys.log.clear()
    adapter.ctx.game.name = 'hanjuku-hero'
    adapter._act(wait)
    assert keys.log == [('tap', ('l', 'r'))]


def test_a_text_hold_stays_down_while_the_next_frame_is_read(monkeypatch):
    from docich.actions import Action
    from docich.adapters import retroarch
    adapter = object.__new__(retroarch.RetroArchAdapter)
    keys, slept = _Keys(), []
    adapter.ctx = SimpleNamespace(xkit=keys, game=SimpleNamespace(name='hanjuku-speedrun'))
    monkeypatch.setattr(adapter, '_ensure_focus', lambda: None)
    monkeypatch.setattr(adapter, '_resolved_buttons', lambda: {b: (b, b) for b in 'lrab'})
    monkeypatch.setattr(retroarch, 'time', SimpleNamespace(sleep=slept.append))
    text = Action(type='pad', buttons=['a'], hold_ms=1500)
    adapter._act(text)
    adapter._act(text)
    # The held A must not be left down under the field's L+R wait.
    adapter._act(Action(type='pad', buttons=['l', 'r'], hold_ms=2000))
    adapter._act(Action(type='pad', buttons=['b'], hold_ms=1000))
    assert keys.log == [('hold', ('a',), 2500), ('cancel', True), ('hold', ('a',), 2500), ('cancel', True),
                        ('hold', ('l', 'r'), 2500), ('cancel', True), ('tap', ('b',))]
    gap = retroarch.RELEASE_GAP_S
    assert slept == [1.5, gap, 1.5, gap, gap]
    keys.log.clear()
    adapter.ctx.game.name = 'hanjuku-hero'
    adapter._act(text)
    assert keys.log == [('tap', ('a',))]


def test_a_hold_that_just_ended_by_itself_still_leaves_the_gap(monkeypatch):
    from docich.actions import Action
    from docich.adapters import retroarch
    adapter = object.__new__(retroarch.RetroArchAdapter)
    slept = []
    adapter.ctx = SimpleNamespace(xkit=_Keys(), game=SimpleNamespace(name='hanjuku-speedrun'))
    monkeypatch.setattr(retroarch, 'time', SimpleNamespace(sleep=slept.append))
    ended = SimpleNamespace(poll=lambda: 0)
    from docich.xkit import BackgroundHold
    adapter._background_hold = (BackgroundHold(adapter.ctx.xkit, ['a'], ended), ('a',))
    adapter._act(Action(type='wait'))
    adapter._act(Action(type='wait'))
    assert slept == [retroarch.RELEASE_GAP_S]


def test_a_background_hold_releases_only_what_is_still_held(monkeypatch):
    from docich.xkit import BackgroundHold
    released = []
    xkit = SimpleNamespace(keyup=released.append)

    def process(code):
        return SimpleNamespace(poll=lambda: code, kill=lambda: None, wait=lambda: 0)
    BackgroundHold(xkit, ['q', 'w'], process(None)).cancel(release=True)
    BackgroundHold(xkit, ['q', 'w'], process(None)).cancel(release=False)
    BackgroundHold(xkit, ['q', 'w'], process(0)).cancel(release=True)     # already released itself
    assert released == [['w', 'q']]
