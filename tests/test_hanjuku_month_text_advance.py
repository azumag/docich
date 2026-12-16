"""1-11 (2026-10-11): after the おねだり gift a message box stayed over the
month menu; down and B changed nothing and the bot held for 150 s."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import hanjuku_policy as policy
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import Canvas, MONTH_GRID

BODY = 'ありがとう! だいじにするね。'


def menu(on='しょうにん', body=BODY, choices=False):
    c = Canvas()
    c.text(48, 15, '1ねん 11のつき 163G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    if body:
        c.text(24, 183, body)
    if choices:
        c.text(184, 183, 'うむッ!')
        c.text(184, 199, 'いかんッ!')
    x, y = MONTH_GRID[on]
    c.hand(x - 22, y - 6)
    return parse(c.frame())


def stuck(mem, screen, label='へいしほじゅう'):
    """Drive the guarded navigation until it has cancelled and holds."""
    out = []
    for _ in range(policy.MENU_NAV_PRESS_LIMIT + 3):
        out.append(policy._month_menu_move(screen, mem, label))
    return out


def test_message_over_the_month_menu_is_advanced_with_a_once_navigation_is_stuck():
    screen = menu()
    assert screen.kind == 'month_menu' and policy._month_dialog_body(screen)
    mem = {'month': '1-11', '_records': []}
    moves = stuck(mem, screen)
    assert moves[:policy.MENU_NAV_PRESS_LIMIT] == [policy.pad('down')] * policy.MENU_NAV_PRESS_LIMIT
    assert moves[policy.MENU_NAV_PRESS_LIMIT] == [policy.pad('b')]
    assert moves[policy.MENU_NAV_PRESS_LIMIT + 1] == [policy.pad('a')]
    assert any(r['decision'] == 'month_text_advance' for r in mem['_records'])


def test_text_advance_is_bounded_per_message():
    screen = menu()
    mem = {'month': '1-11', '_records': []}
    presses = 0
    for _ in range(200):
        if policy._month_menu_move(screen, mem, 'へいしほじゅう') == [policy.pad('a')]:
            presses += 1
    assert presses == policy.MONTH_TEXT_ADVANCE_LIMIT


def test_plain_menu_without_text_still_holds():
    screen = menu(body=None)
    assert not policy._month_dialog_body(screen)
    mem = {'month': '1-11', '_records': []}
    moves = stuck(mem, screen)
    assert moves[:policy.MENU_NAV_PRESS_LIMIT] == [policy.pad('down')] * policy.MENU_NAV_PRESS_LIMIT
    assert moves[policy.MENU_NAV_PRESS_LIMIT] == [policy.pad('b')]
    # A stuck walk on a proven menu now escapes through the bounded blind
    # plan. The shorter cancel retry may move again after that plan is spent,
    # but it still never turns the unowned menu into an A confirm.
    assert [r['decision'] for r in mem['_records']][-1] == 'month_blind_nav'
    outputs = [policy._month_menu_move(screen, mem, 'へいしほじゅう')
               for _ in range(policy.MONTH_BLIND_NAV_LIMIT + 8)]
    assert [policy.pad('a')] not in outputs
    assert [] in outputs


def test_a_choice_is_never_confirmed_by_the_advance():
    screen = menu(choices=True)
    mem = {'month': '1-11', '_records': []}
    assert all(m != [policy.pad('a')] for m in stuck(mem, screen))


def test_tracked_monthly_flows_keep_their_own_handling():
    screen = menu()
    mem = {'month': '1-11', '_records': [], 'month_sub': {'kind': 'egg'}}
    outputs = stuck(mem, screen)
    assert [policy.pad('a')] not in outputs
    assert not any(r['decision'] == 'month_text_advance' for r in mem['_records'])


def test_a_partly_unread_choice_is_not_plain_text():
    # Review P2: one unread glyph in each of うむッ!/いかんッ! leaves a
    # known-only body without the words; it must not be advanced with A.
    from docich.hanjuku_font import TextLine, UNKNOWN
    screen = menu(body=None)
    screen.lines = [*screen.lines,
                    TextLine(183, ((184, 'う'), (192, UNKNOWN), (200, 'ッ'), (208, '!'))),
                    TextLine(199, ((184, 'い'), (192, UNKNOWN), (200, 'ん'), (208, 'ッ'), (216, '!')))]
    assert policy._month_dialog_body(screen)
    assert not (screen.has('うむッ') or screen.has('いかんッ'))
    mem = {'month': '1-11', '_records': []}
    assert all(m != [policy.pad('a')] for m in stuck(mem, screen))
    assert not any(r['decision'] == 'month_text_advance' for r in mem['_records'])


def test_window_frame_columns_do_not_block_the_advance():
    # g1105 43-5: the month-end resume notice's window frame read as unknown
    # tiles at x=0/x=248 on every row; the advance held [] until screen_stalled.
    from docich.hanjuku_font import TextLine, UNKNOWN
    screen = menu(body='しじを おえたら これで せんとうさいかいですじゃ!')
    screen.lines = [*screen.lines,
                    TextLine(167, ((0, UNKNOWN), (248, UNKNOWN))),
                    TextLine(191, ((0, UNKNOWN), (248, UNKNOWN)))]
    mem = {'month': '43-5', '_records': []}
    moves = stuck(mem, screen)
    assert [policy.pad('a')] in moves
    assert any(r['decision'] == 'month_text_advance' for r in mem['_records'])


def test_a_fully_unread_row_that_is_not_voicing_marks_blocks_the_advance():
    from docich.hanjuku_font import TextLine, UNKNOWN
    screen = menu()
    screen.lines = [*screen.lines,
                    TextLine(199, ((184, UNKNOWN), (192, UNKNOWN), (200, UNKNOWN)))]
    mem = {'month': '1-11', '_records': []}
    assert all(m != [policy.pad('a')] for m in stuck(mem, screen))


def test_voicing_marks_on_a_second_dialogue_line_do_not_block_the_advance():
    c = Canvas()
    c.text(48, 15, '26ねん 1のつき 8053G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    for x in (0, 248):
        for y in range(167, 215):
            c.put(x, y, (255, 255, 255))
    c.text(24, 183, 'それでは こうこくを うたせていただきます。')
    c.text(24, 199, 'すぐに きぼうしゃが あつまりますよ!')
    c.tile(120, 207, 0x0123456789ABCDEF)
    c.tile(128, 207, 0x0123456789ABCDEF)
    screen = parse(c.frame())
    assert screen.kind == 'month_menu' and screen.hand is None
    mem = {'month': '1-1', '_records': []}
    assert policy._month_menu_move(screen, mem, 'も〜おしまい!') == [policy.pad('a')]
    assert any(r['decision'] == 'month_text_advance' for r in mem['_records'])
    from docich.hanjuku_bot import decide
    actions, state = decide(c.frame(), {'policy': {'month': '1-1', 'chapter': 8}, 'phase': 'month_menu'})
    assert actions == [policy.pad('a')]
    assert any(r['decision'] == 'month_text_advance' for r in state['_records'])


def test_ignored_navigation_is_retried_after_a_short_hold_not_150_s():
    # 2026-10-11 1-11 / 2-1: moves and the cancel B were ignored right after
    # the month menu appeared; the hold lasted until the 150 s bot fallback.
    screen = menu(body=None)
    mem = {'month': '2-1', '_records': []}
    moves = [policy._month_menu_move(screen, mem, 'へいしほじゅう') for _ in range(30)]
    limit, hold = policy.MENU_NAV_PRESS_LIMIT, policy.MENU_NAV_RETRY_HOLD
    assert moves[:limit] == [policy.pad('down')] * limit
    assert moves[limit] == [policy.pad('b')]
    # Once cancelled, the blind rescue only positions the cursor. A is sent
    # on a later observation after the target row is actually visible.
    blind = moves[limit + 1]
    assert [a['buttons'][0] for a in blind if a.get('type') == 'pad'] == ['up'] * 4 + ['left', 'down']
    assert policy.pad('a') not in blind
    assert blind[-1] == {'type': 'wait', 'ms': policy.MONTH_BLIND_NAV_WAIT_MS}
    tail = moves[limit + 1 + policy.MONTH_BLIND_NAV_LIMIT:]
    hold_idx = next(i for i, m in enumerate(tail) if m == policy.pad('down'))
    assert all(m == [] for m in tail[:hold_idx])
    assert policy.pad('a') not in moves and [policy.pad('a')] not in moves
    assert any(r['decision'] == 'menu_nav_retry' for r in mem['_records'])
    # A cursor that finally moves ends the episode as usual.
    assert policy._month_menu_move(menu(on='へいしほじゅう', body=None), mem, 'へいしほじゅう') == 'here'
