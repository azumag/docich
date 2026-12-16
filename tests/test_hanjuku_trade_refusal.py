"""Recognized trade confirmations cannot borrow a monthly acceptance owner.

Synthetic glyph/hand compositions only; no ROM, process or input transport.
"""
from pathlib import Path
import sys

import pytest
from docich.hanjuku.state.regions import flow as _flow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_policy as policy
from docich.hanjuku_bot import NO_INPUT_HOLD_MAX, classify, decide
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import Canvas, GREEN, _fewer_generals_than_castles_memory
from test_hanjuku_month_foreground import monthly_canvas, monthly_memory


def move_confirm(direction):
    return [policy.pad(direction), {'type': 'wait', 'ms': policy.MENU_NAV_RELEASE_MS}, policy.pad('a')]


def confirmation(*, background=False, cursor='accept', trade=True, both_choices=True,
                 prompt='しょうぐんをぼしゅうしますか?', gold=None):
    canvas = monthly_canvas() if background else Canvas((50, 30, 10))
    if gold is not None:
        for y in range(15, 23):
            for x in range(48, 208):
                canvas.put(x, y, (50, 30, 10))
        canvas.text(48, 15, f'2ねん11のつき{gold}G')
    if not background:
        # A dialogue panel without merchant/monthly green rectangles above it.
        for y in range(128, 207):
            for x in range(18, 236):
                canvas.put(x, y, GREEN)
    if trade:
        # Strong ally offered up, with the literal トレード token lost to OCR.
        canvas.text(24, 135, 'そちらのゼウスしょうぐんと')
        canvas.text(24, 151, 'わがぐんのイキのいいの')
    else:
        canvas.text(24, 151, prompt)
    canvas.text(184, 183, 'うむッ!')
    if both_choices:
        canvas.text(184, 199, 'いかんッ!')
    if cursor in ('accept', 'ambiguous'):
        canvas.hand(162, 177)
    if cursor in ('decline', 'ambiguous'):
        canvas.hand(162, 193)
    return canvas.frame()


def owned_state(owner):
    mem = monthly_memory()
    if owner == 'recruit':
        # A genuine recruitment-capable owner: confirmed recovery and a
        # complete same-month roster with fewer generals than owned castles.
        observed = _fewer_generals_than_castles_memory()
        observed['month'] = mem['month']
        observed['recruit_roster']['month'] = mem['month']
        for income in observed['castle_income'].values():
            income['month'] = mem['month']
        mem.update(observed)
        mem['shop'] = {'key': '2-11', 'egg': 'not_needed'}
        _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 60, 'presses': 0,
                            'key': '2-11', 'left_menu': True}
    elif owner == 'month_exit':
        mem['month_exit'] = True
    return {'policy': mem}


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('owner', [None, 'recruit', 'month_exit'])
def test_trade_refusal_overrides_monthly_acceptance_owner(background, owner):
    state = owned_state(owner)
    actions, state = decide(confirmation(background=background), state)
    assert actions == move_confirm('down')
    assert not any(row['decision'] == 'month_sub_step' for row in state['_records'])

    refusal = [row for row in state['_records']
               if row['strategy_variant'] == 'decline_general_trade']
    assert len(refusal) == 1 and refusal[0]['choice'] == 'いかんッ!'
    # Refusal cannot declare recruitment, monthly exit or a payment complete.
    assert state['policy']['gold'] == 59
    if owner == 'recruit':
        assert _flow(state['policy'])['month_sub']['presses'] == 0
        assert not _flow(state['policy'])['month_sub'].get('recruit_paid_gold')
    elif owner == 'month_exit':
        assert state['policy']['month_exit'] is True


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('owner', [None, 'recruit', 'month_exit'])
@pytest.mark.parametrize('cursor', ['missing', 'ambiguous'])
def test_trade_with_unreadable_cursor_never_falls_back_to_accept(background, owner, cursor):
    frame = confirmation(background=background, cursor=cursor)
    screen = parse(frame)
    assert classify(frame) == ('month_menu' if background else 'dialogue')
    assert screen.hand is None and screen.selected is None
    state = owned_state(owner)
    actions, state = decide(frame, state)
    assert actions == []
    assert any(row['decision'] == 'situation_held' for row in state['_records'])

    state['no_input_frames'] = [frame.digest()]
    state['no_input_streak'] = NO_INPUT_HOLD_MAX
    actions, state = decide(frame, state)
    assert actions == [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 100}]
    # docich#6053/#6058: an unowned month_menu leaves through the bounded
    # month_menu_unowned_escape path instead of the generic
    # no_input_fallback. Both are a deliberate, recorded B.
    decisions = [row['decision'] for row in state['_records']]
    assert 'no_input_fallback' in decisions or 'month_menu_unowned_escape' in decisions


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('owner', ['recruit', 'month_exit'])
@pytest.mark.parametrize('prompt', [
    'しょうぐんをぼしゅうしますか?',
    'よろしいですかな?',
    'これでもうみせじまいしますが',
    'たまごをつかいますか?',
    'ごあいてをしましょうか?',
])
def test_nontrade_confirmation_keeps_monthly_acceptance_owner(background, owner, prompt):
    # A regular recruit or owned monthly-exit confirmation is still accepted.
    state = owned_state(owner)
    gold = 180 if owner == 'recruit' else None
    if owner == 'recruit':
        # An unpaid approval must keep both its 50G fee and 30G wages.
        _flow(state['policy'])['month_sub']['gold_before'] = gold
    frame = confirmation(background=background, trade=False, prompt=prompt, gold=gold)
    if gold is not None:
        assert parse(frame).header['gold'] == gold
    actions, state = decide(frame, state)
    if owner == 'recruit' and background and prompt == 'これでもうみせじまいしますが':
        # Both background and foreground hands are present: the closing
        # choice is unreadable. A recruitment receipt cannot guess it.
        assert policy.menu_to(parse(frame), 'うむッ!') is None
        assert actions == []
        assert _flow(state['policy'])['month_sub']['recruit_foreign_screen']
    else:
        assert actions == [policy.pad('a')]
    assert not any(row['strategy_variant'] == 'decline_general_trade'
                   for row in state['_records'])


def test_trade_words_without_both_choices_do_not_take_over_recruit_dialogue():
    frame = confirmation(both_choices=False)
    actions, state = decide(frame, owned_state('recruit'))
    assert actions == [policy.pad('a')]
    assert _flow(state['policy'])['month_sub']['presses'] == 1
    assert not any(row['strategy_variant'] == 'decline_general_trade'
                   for row in state['_records'])


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('gold', [49, 59, 60, None])
def test_nontrade_unpaid_recruit_confirmation_still_checks_its_balance(background, gold):
    frame = confirmation(background=background, trade=False, gold=gold)
    actions, state = decide(frame, owned_state('recruit'))
    expected = ([] if gold is None and not background else
                [policy.pad('b')] if gold in (49, 59) or (gold is None and background) else [policy.pad('a')])
    assert actions == expected
    assert not _flow(state['policy'])['month_sub'].get('recruit_paid_gold')
    assert not any(row['strategy_variant'] == 'decline_general_trade'
                   for row in state['_records'])
