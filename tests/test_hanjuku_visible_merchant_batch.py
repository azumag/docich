"""Native priced rows can batch movement; budgets and fresh confirmation remain."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from docich.hanjuku.flows.shop import shop_step
from docich.hanjuku.os_layer import commands
from docich.hanjuku.os_layer.font import UNKNOWN
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import parse
from test_hanjuku_menu_cursor_tempo import entry, state
from test_hanjuku_visible_castle_batch import taps


MERCHANT_RELEASE = {'type': 'wait', 'ms': commands.MERCHANT_LIST_RELEASE_MS}


def merchant_pad(button):
    return commands.pad(button, commands.MERCHANT_LIST_PAD_FRAMES)


def merchant_taps(button, count):
    actions = [merchant_pad(button)]
    for _ in range(count - 1):
        actions += [dict(MERCHANT_RELEASE), merchant_pad(button)]
    return actions


def confirm_taps(button, count):
    return merchant_taps(button, count) + [dict(MERCHANT_RELEASE), merchant_pad('a')]

FIX = Path(__file__).parent / 'fixtures/hanjuku'
NAMES = ['デッドガン', 'ノリウツール', 'ブレイコウ', 'クースカン',
         'ブンシーン', 'ゼンマイン', 'ミックミー', 'ファイアーボイス']
FRAMES = {0: 'top', 3: 'row3', 4: 'row4', 6: 'row6', 7: 'bottom'}


def native(index=0):
    return parse(read_png(FIX / f'local-shop-list-{FRAMES[index]}.png'))


def memory(target=NAMES[-1], quantity=1):
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'local-ui-calibration',
                'generation': 1, 'lease_id': 'synthetic'}
    return {'chapter': 9, 'month': '22-7', 'tick': 100, '_run_identity': identity,
            'recruit_roster': {'identity': identity, 'chapter': 9, 'month': '22-7',
                'tick': 90, 'complete': True, 'names': ['どうし'], 'wages': {'どうし': 0}},
            'shop': {'key': '22-7', 'items': [[target, quantity]], 'reserve': 0,
                     'bargain_listing_planned': True, 'bargain_planned': True, 'egg': 'done',
                     # These batching contracts start after the catalogue scan;
                     # all eight rows of this fixture are already visible.
                     'listing_scan_complete': True}}


def test_catalogue_scan_moves_one_row_per_observation():
    mem = memory()
    mem['shop'].pop('listing_scan_complete', None)
    screen = native()
    assert shop_step(screen, mem) == [merchant_pad('down')]
    assert mem['shop']['listing_scan']['presses'] == 1


def test_full_visible_catalogue_stops_at_cursor_wrap_and_returns_upward():
    """An exactly window-sized catalogue must not loop to the 48-press cap."""
    mem = memory()
    mem['shop'].pop('listing_scan_complete', None)
    assert shop_step(native(0), mem) == [merchant_pad('down')]
    for index in (3, 4, 6, 7):
        assert shop_step(native(index), mem) == [merchant_pad('down')]
        assert mem['shop'].get('listing_scan_complete') is not True
    # Down on the bottom row of an unscrolled full catalogue wraps to the top.
    # That proof completes the scan; since every row is visible, bottom is one
    # up press away rather than another full downward trip.
    assert shop_step(native(0), mem) == [merchant_pad('up')]
    scan = mem['shop']['listing_scan']
    assert scan['no_scroll_wrap'] is True
    assert mem['shop']['listing_scan_complete'] is True
    assert scan['presses'] < 8


def test_completed_unscrolled_catalogue_uses_the_short_reverse_wrap():
    mem = memory()
    mem['shop']['listing_scan'] = {'complete': True, 'no_scroll_wrap': True,
                                   'seen': {name: 1 for name in NAMES}, 'order': list(NAMES)}
    assert shop_step(native(0), mem) == [merchant_pad('up')]
    mem = memory(target=NAMES[0])
    mem['shop']['listing_scan'] = {'complete': True, 'no_scroll_wrap': True,
                                   'seen': {name: 1 for name in NAMES}, 'order': list(NAMES)}
    assert shop_step(native(7), mem) == [merchant_pad('down')]


def test_a_dead_reverse_wrap_input_falls_back_to_visible_row_movement():
    mem = memory()
    mem['shop']['listing_scan'] = {'complete': True, 'no_scroll_wrap': True,
                                   'seen': {name: 1 for name in NAMES}, 'order': list(NAMES)}
    assert shop_step(native(0), mem) == [merchant_pad('up')]
    assert shop_step(native(0), mem) == [merchant_pad('up')]
    assert shop_step(native(0), mem) == [merchant_pad('down')]
    assert mem['shop']['listing_scan']['reverse_wrap_failed'] is True


@pytest.mark.parametrize('origin,target,direction,count', [(0, 7, 'down', 3), (0, 3, 'down', 3),
    (3, 7, 'down', 3), (6, 0, 'up', 3), (7, 0, 'up', 3), (7, 4, 'up', 3)])
def test_native_paths_have_bounded_taps_with_releases_and_fresh_feedback(origin, target, direction, count):
    screen = native(origin)
    before = deepcopy(screen)
    assert commands.menu_navigation_reading(screen)['cursor'] == [128, 39 + 16 * origin]
    actions = commands.merchant_list_batch(screen, NAMES[target])
    assert actions == merchant_taps(direction, count)
    assert entry.observation_interval_ms(state(screen), actions) == 250
    assert screen == before
    # shop_list polls every transition (moves, select A, exit B) at 250 ms;
    # over/under-budget batches no longer fall back to the slow interval.
    assert entry.observation_interval_ms(state(screen), merchant_taps(direction, 3)) == 250
    assert entry.observation_interval_ms(state(screen), [commands.pad(direction)]*3) == 250
    for b in ('a', 'b'):
        assert entry.observation_interval_ms(state(screen), [commands.pad(b)]) == 250


def test_native_seven_row_trip_reobserves_before_the_final_confirm():
    mem = memory()
    for index, actions in [(0, [merchant_pad('down')]), (3, [merchant_pad('down')]),
                          (6, [merchant_pad('down')]), (7, [merchant_pad('a')])]:
        screen = native(index)
        assert shop_step(screen, mem) == actions
        assert entry.observation_interval_ms(state(screen), actions) == 250
        assert mem['shop']['want'] == [NAMES[-1], 1, 22]
        assert mem['shop']['items'] == [[NAMES[-1], 1]]
        assert not mem['shop'].get('bought') and not mem['shop'].get('last_buy')
        assert not mem.get('card_bought_since_read')


@pytest.mark.parametrize('landed', [0, 3, 6, 7])
def test_lost_or_extra_inputs_are_corrected_from_the_actual_next_cursor(landed):
    mem = memory(target=NAMES[4])
    assert shop_step(native(), mem) == [merchant_pad('down')]
    actions = shop_step(native(landed), mem)
    expected = [merchant_pad('down')] if landed in (0, 3) else [merchant_pad('up')]
    assert actions == expected
    assert not any(a.get('buttons') == ['a'] for a in actions)
    assert shop_step(native(4), mem) == [merchant_pad('a')]


@pytest.mark.parametrize('change', ['missing_row', 'missing_after_cap', 'unknown_name',
    'missing_price', 'unknown_price', 'zero_price', 'price_gap', 'duplicate_row', 'duplicate_name',
    'duplicate_cell', 'wrong_pane', 'no_hand', 'wrong_hand', 'wrong_kind'])
def test_ambiguous_or_unpriced_paths_never_batch(change):
    screen = native()
    if change in ('missing_row', 'missing_after_cap'):
        screen.lines = [l for l in screen.lines if l.y != (55 if change == 'missing_row' else 119)]
    elif change == 'duplicate_row':
        screen.lines.append(next(l for l in screen.lines if l.y == 55))
    elif change == 'duplicate_name':
        line = next(l for l in screen.lines if l.y == 39)
        screen.lines = [replace(line, y=55) if l.y == 55 else l for l in screen.lines]
    elif change in ('no_hand', 'wrong_hand', 'wrong_kind'):
        if change == 'no_hand': screen.hand = None
        elif change == 'wrong_hand': screen.hand = (146, 33, 166, 46)
        else: screen.kind = 'text'
    else:
        line = next(l for l in screen.lines if l.y == 55)
        if change == 'duplicate_cell': cells = line.cells + ((128, 'ノ'),)
        elif change == 'wrong_pane': cells = tuple((x-8 if 128 <= x < 192 else x, ch) for x, ch in line.cells)
        elif change == 'price_gap': cells = tuple((200 if x == 208 else x, ch) for x, ch in line.cells)
        elif change == 'missing_price': cells = tuple((x, ch) for x, ch in line.cells if x < 192)
        else:
            x = 128 if change == 'unknown_name' else 208
            char = '0' if change == 'zero_price' else UNKNOWN
            cells = tuple((cx, char if cx == x else ch) for cx, ch in line.cells)
        screen.lines = [replace(l, cells=cells) if l.y == 55 else l for l in screen.lines]
    assert commands.merchant_list_batch(screen, NAMES[-1]) is None


@pytest.mark.parametrize('prompt', ['おいくつ', 'よろしいでっか', 'なりまんな', 'みせじまい', 'もてない'])
def test_foreground_messages_cannot_borrow_the_visible_price_list(prompt):
    screen = native()
    screen.text += prompt
    assert commands.merchant_list_batch(screen, NAMES[-1]) is None


def test_native_quantity_panel_keeps_its_own_digit_cursor_and_never_batches_list_moves():
    screen = parse(read_png(FIX / 'local-shop-list-quantity.png'))
    assert screen.kind == 'shop_quantity'
    assert commands.menu_navigation_reading(screen)['menu'] == 'merchant_quantity'
    assert commands.merchant_list_batch(screen, NAMES[-1]) is None
    assert entry.observation_interval_ms(state(screen), taps('down', 3)) == 250


@pytest.mark.parametrize('change', ['reserved_gold', 'wrong_month', 'holding_cap'])
def test_budget_month_and_holding_gates_still_run_before_the_batch(change):
    mem = memory()
    if change == 'reserved_gold': mem['shop']['reserve'] = 184
    elif change == 'wrong_month': mem['shop']['key'] = '22-6'
    else: mem['card_stock'] = {NAMES[-1]: 99}
    assert shop_step(native(), mem) == [commands.pad('b')]
    assert not mem['shop'].get('bought')


def test_returning_frame_rechecks_price_and_quantity_without_creating_a_purchase():
    mem = memory(quantity=99)
    assert shop_step(native(), mem) == [merchant_pad('down')]
    assert mem['shop']['want'] == [NAMES[-1], 8, 22]  # 184 // 22
    screen = native(7)
    screen.header['gold'] = 21
    assert shop_step(screen, mem) == [commands.pad('b')]
    assert not mem['shop'].get('bought') and not mem['shop'].get('last_buy')


def test_latest_visible_price_reclamps_the_quantity_before_opening_the_editor():
    mem = memory(quantity=99)
    assert shop_step(native(), mem) == [merchant_pad('down')]
    screen = native(7)
    screen.lines = [replace(l, cells=tuple((x, '4' if x == 200 else '0' if x == 208 else ch)
                         for x, ch in l.cells)) if l.y == 151 else l for l in screen.lines]
    assert shop_step(screen, mem) == [merchant_pad('a')]
    assert mem['shop']['want'] == [NAMES[-1], 4, 40]
    assert not mem['shop'].get('bought') and not mem['shop'].get('last_buy')


def test_native_frame_reaches_the_entry_cadence_with_a_fresh_merchant_context():
    from docich.hanjuku_bot import decide
    frame = read_png(FIX / 'local-shop-list-top.png')
    mem = memory()
    actions, observed = decide(frame, {'policy': mem}, run_identity=mem['_run_identity'])
    assert actions == [merchant_pad('down')]
    assert observed['menu_navigation_reading']['menu'] == 'merchant_list'
    assert observed['menu_navigation_reading']['step'] == observed['step']
    assert entry.observation_interval_ms(observed, actions) == 250
    assert not observed['policy']['shop'].get('bought')
