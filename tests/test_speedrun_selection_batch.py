"""Move+confirm batches on fully visible menu paths."""
from docich.hanjuku.flows import month, prompts
from docich.hanjuku.os_layer.commands import (MENU_NAV_RELEASE_MS, menu_confirm_batch,
                                             menu_navigation_feedback, menu_navigation_reading,
                                             menu_to, pad)
from docich.hanjuku_speedrun.hanjuku.flows import month as speed_month, prompts as speed_prompts
from docich.hanjuku_speedrun.hanjuku.os_layer import commands as speed_commands
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import Screen

IDENT = {'game': 'hanjuku-speedrun', 'runtime_id': 'runtime', 'generation': 1, 'lease_id': 'lease'}
ORIGINAL_IDENT = {**IDENT, 'game': 'hanjuku-hero'}
WAIT = {'type': 'wait', 'ms': MENU_NAV_RELEASE_MS}


def line(y, text, x=64):
    return TextLine(y, tuple((x + index * 8, ch) for index, ch in enumerate(text)))


def batch(direction, count, *, confirm=False):
    actions = [pad(direction)]
    for _ in range(count - 1):
        actions.extend([dict(WAIT), pad(direction)])
    if confirm:
        actions.extend([dict(WAIT), pad('a')])
    return actions


def speed_batch(direction, count, *, confirm=False):
    wait = {'type': 'wait', 'ms': speed_commands.MENU_NAV_RELEASE_MS}
    actions = [speed_commands.pad(direction)]
    for _ in range(count - 1):
        actions.extend([dict(wait), speed_commands.pad(direction)])
    if confirm:
        actions.extend([dict(wait), speed_commands.pad('a')])
    return actions


def memory(identity=IDENT):
    return {'_run_identity': identity, 'chapter': 1, 'month': '1-1', 'tick': 10,
            '_records': []}


def month_screen(rows=None):
    if rows is None:
        lines = [line(47, 'しょうにん', 48), line(63, 'へいしほじゅう', 48),
                 line(79, 'ちくじょう', 48), line(95, 'も〜おしまい!', 128)]
    else:
        lines = [line(47 + index * 16, label) for index, label in enumerate(rows)]
    return Screen(lines, (26, 41, 46, 54), '', kind='month_menu')


def yes_no_screen():
    lines = [line(167, '100Gでいい?', 184),
             line(183, 'うむッ!', 184), line(199, 'いかんッ!', 184)]
    return Screen(lines, (162, 177, 182, 190), '100Gでいい?', kind='yes_no')


def test_month_menu_batches_the_complete_visible_move_and_confirm():
    screen = month_screen()
    mem = memory()
    actions = speed_month._month_menu_move(screen, mem, 'も〜おしまい!')
    speed_wait = {'type': 'wait', 'ms': speed_commands.MENU_NAV_RELEASE_MS}
    assert actions == [speed_commands.pad('down'), dict(speed_wait), speed_commands.pad('down'),
                       dict(speed_wait), speed_commands.pad('down'), dict(speed_wait),
                       speed_commands.pad('right'), dict(speed_wait), speed_commands.pad('a')]
    assert mem['month_select_opened'] == 'も〜おしまい!'
    assert speed_month._month_opened(actions, mem, 'も〜おしまい!') is True
    assert 'month_select_opened' not in mem


def test_month_menu_transaction_rows_keep_fresh_frame_confirmation():
    mem = memory()
    actions = speed_month._month_menu_move(month_screen(), mem, 'へいしほじゅう')
    assert actions == speed_commands.pad('down')
    assert 'month_select_opened' not in mem


def test_month_menu_batching_is_shared_by_the_original_corner():
    screen = month_screen()
    mem = memory(ORIGINAL_IDENT)
    actions = month._month_menu_move(screen, mem, 'も〜おしまい!')
    assert actions == [pad('down'), dict(WAIT), pad('down'), dict(WAIT), pad('down'),
                       dict(WAIT), pad('right'), dict(WAIT), pad('a')]
    assert mem['month_select_opened'] == 'も〜おしまい!'


def test_incomplete_horizontal_or_irregular_paths_never_attach_a_confirm():
    mem = memory()
    wide = month_screen()
    wide.lines.append(line(79, 'よこ', 168))
    horizontal = menu_to(wide, 'よこ')
    assert menu_confirm_batch(wide, 'よこ', horizontal, mem) is None

    irregular = month_screen(('へいしほじゅう', 'しょうにん', 'も〜おしまい!'))
    irregular.lines = [line(47, 'へいしほじゅう'), line(63, 'しょうにん'), line(95, 'も〜おしまい!')]
    move = month.guarded_menu_to(irregular, mem, 'も〜おしまい!', key='test_nav')
    assert menu_confirm_batch(irregular, 'も〜おしまい!', move, mem) is None

    long_rows = tuple(f'こうぼう{index}' for index in range(8))
    long_screen = month_screen(long_rows)
    long_move = month.guarded_menu_to(long_screen, mem, 'こうぼう7', key='test_nav')
    assert len(long_move) == 11  # the six-press movement cap is still incomplete
    assert menu_confirm_batch(long_screen, 'こうぼう7', long_move, mem) is None


def test_month_grid_confirm_batch_gets_fast_feedback():
    screen = month_screen()
    mem = memory()
    speed_wait = {'type': 'wait', 'ms': speed_commands.MENU_NAV_RELEASE_MS}
    speed_actions = [speed_commands.pad('down'), dict(speed_wait), speed_commands.pad('right'),
                     dict(speed_wait), speed_commands.pad('a')]
    assert speed_commands.menu_navigation_feedback(feedback_state(screen, mem), speed_actions) is True
    actions = [pad('down'), dict(WAIT), pad('right'), dict(WAIT), pad('a')]
    assert menu_navigation_feedback(feedback_state(screen, memory(ORIGINAL_IDENT)), actions) is True


def test_decline_prompt_batches_adjacent_move_and_confirm_for_speedrun():
    actions = speed_prompts.yes_no_step(yes_no_screen(), memory())
    assert actions == speed_batch('down', 1, confirm=True)


def test_decline_prompt_batching_is_shared_by_the_original_corner():
    actions = prompts.yes_no_step(yes_no_screen(), memory(ORIGINAL_IDENT))
    assert actions == batch('down', 1, confirm=True)


def feedback_state(screen, mem):
    reading = menu_navigation_reading(screen)
    return {'step': 8, 'screen_kind': screen.kind, 'policy': mem,
            'menu_navigation_reading': {**reading, 'step': 8}}


def test_move_confirm_batch_gets_fast_feedback_in_both_corners():
    screen = yes_no_screen()
    actions = batch('down', 1, confirm=True)
    assert menu_navigation_feedback(feedback_state(screen, memory()), actions) is True
    assert menu_navigation_feedback(feedback_state(screen, memory(ORIGINAL_IDENT)), actions) is True


def test_feedback_rejects_malformed_confirm_batches_even_for_speedrun():
    screen = yes_no_screen()
    state = feedback_state(screen, memory())
    wrong_release = [pad('down'), {'type': 'wait', 'ms': 50}, pad('a')]
    wrong_button = [pad('down'), dict(WAIT), pad('b')]
    long_hold = [pad('down'), dict(WAIT), {**pad('a'), 'hold_ms': 200}]
    malformed_move = [{'type': 'pad', 'buttons': [], 'hold_ms': 100}, dict(WAIT), pad('a')]
    assert speed_commands.menu_navigation_feedback(state, malformed_move) is False
    assert speed_commands.menu_navigation_feedback(state, wrong_release) is False
    assert speed_commands.menu_navigation_feedback(state, wrong_button) is False
    assert speed_commands.menu_navigation_feedback(state, long_hold) is False
