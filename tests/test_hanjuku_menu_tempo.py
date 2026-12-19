"""Basic menu tempo and strict move+confirm batching contracts."""
from docich.hanjuku.os_layer.commands import (
    MENU_NAV_BATCH_MAX, MENU_NAV_RELEASE_MS, MENU_NAV_RETRY_HOLD,
    MERCHANT_LIST_BATCH_MAX, MERCHANT_LIST_PAD_FRAMES,
    MERCHANT_LIST_PAD_HOLD_MS, MERCHANT_LIST_RELEASE_MS, PAD_TAP_HOLD_MS,
    VISIBLE_LIST_RELEASE_MS,
    menu_confirm_actions, menu_confirm_batch, menu_move, pad)
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import Screen


def line(y, text, x=64):
    return TextLine(y, tuple((x + index * 8, ch) for index, ch in enumerate(text)))


def yes_no_screen():
    lines = [line(167, '100Gでいい?', 184),
             line(183, 'うむッ!', 184), line(199, 'いかんッ!', 184)]
    return Screen(lines, (162, 177, 182, 190), '100Gでいい?', kind='yes_no')


def rows_screen(rows, hand_y=47):
    lines = [line(y, word) for y, word in rows]
    return Screen(lines, (26, hand_y - 6, 46, hand_y + 7), '', kind='month_menu')


def test_general_tempo_stays_short_and_merchant_keeps_its_calibrated_tempo():
    assert pad('down')['hold_ms'] == 67 == PAD_TAP_HOLD_MS
    assert MENU_NAV_RELEASE_MS == 40
    assert VISIBLE_LIST_RELEASE_MS == 35
    assert MERCHANT_LIST_BATCH_MAX == 3
    assert MERCHANT_LIST_PAD_FRAMES == 6
    assert MERCHANT_LIST_PAD_HOLD_MS == 100
    assert MERCHANT_LIST_RELEASE_MS == 50
    assert MENU_NAV_RETRY_HOLD == 2
    assert pad('a', 48)['hold_ms'] == 800  # explicit long-hold callers are unchanged


def test_confirm_actions_batches_a_complete_strictly_read_move():
    actions = menu_confirm_actions(yes_no_screen(), 'いかんッ!', {})
    assert actions == [pad('down'), {'type': 'wait', 'ms': MENU_NAV_RELEASE_MS}, pad('a')]


def test_confirm_actions_falls_back_to_a_single_move_without_strict_coordinates():
    screen = rows_screen([(47, 'あ'), (63, 'い'), (79, 'う')], hand_y=55)
    screen.hand = (42, 49, 62, 62)  # between rows: positioned, but no readable row label
    assert menu_move(screen, 'い') == pad('down')
    assert menu_confirm_actions(screen, 'い', {}) == [pad('down')]

    missing = yes_no_screen()
    missing.hand = None
    assert menu_confirm_actions(missing, 'いかんッ!', {}) is None


def test_irregular_or_capped_paths_never_attach_a_confirm():
    irregular = rows_screen([(47, 'あ'), (63, 'い'), (95, 'う')])
    move = menu_move(irregular, 'う')
    assert menu_confirm_batch(irregular, 'う', move, {}) is None

    rows = [(47 + index * 16, f'こうぼう{index}') for index in range(MENU_NAV_BATCH_MAX + 2)]
    long_screen = rows_screen(rows)
    long_move = menu_move(long_screen, f'こうぼう{MENU_NAV_BATCH_MAX + 1}')
    assert menu_confirm_batch(long_screen, f'こうぼう{MENU_NAV_BATCH_MAX + 1}', long_move, {}) is None
    fallback = menu_confirm_actions(long_screen, f'こうぼう{MENU_NAV_BATCH_MAX + 1}', {})
    assert fallback == long_move
    assert all(action.get('buttons') != ['a'] for action in fallback if isinstance(action, dict))

def test_duplicate_target_rows_are_ambiguous_and_never_attach_a_confirm():
    screen = rows_screen([(47, 'あ'), (63, 'い'), (79, 'い')], hand_y=47)
    move = menu_move(screen, 'い')
    assert menu_confirm_batch(screen, 'い', move, {}) is None
    assert menu_confirm_actions(screen, 'い', {}) == [move]

def test_fixed_month_grid_does_not_confuse_same_prefix_labels():
    from docich.hanjuku.flows.month import _month_menu_row_col
    lines = [
        line(47, 'しょうにん', 48), line(47, 'しょうぐんぼしゅう', 144),
        line(63, 'へいしほじゅう', 48), line(63, 'しょうぐんかいこ', 144),
    ]
    screen = Screen(lines, (26, 41, 46, 54), '', kind='month_menu')
    assert _month_menu_row_col(screen, 'しょうぐんぼしゅう') == (0, 1)
    assert _month_menu_row_col(screen, 'しょうぐんかいこ') == (1, 1)
