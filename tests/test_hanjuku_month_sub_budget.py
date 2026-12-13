"""owner 2026-11-28: 出撃未着手の月は月一メニューの処理を打ち切る。"""
from docich.hanjuku.flows import month as month_flow
from docich.hanjuku.state.regions import flow as _flow


def test_over_budget_when_no_sortie_started_this_month():
    mem = {'month': '4-12', 'sortie_started_month': None,
           'month_sub_opens': {'month': '4-12', 'count': month_flow.MONTH_SUB_OPEN_LIMIT}}
    assert month_flow._month_sub_over_budget(mem) is True


def test_not_over_budget_before_the_limit():
    mem = {'month': '4-12',
           'month_sub_opens': {'month': '4-12', 'count': month_flow.MONTH_SUB_OPEN_LIMIT - 1}}
    assert month_flow._month_sub_over_budget(mem) is False


def test_not_over_budget_after_a_sortie_started():
    mem = {'month': '4-12', 'sortie_started_month': '4-12',
           'month_sub_opens': {'month': '4-12', 'count': 20}}
    assert month_flow._month_sub_over_budget(mem) is False


def test_the_counter_resets_each_month():
    mem = {'month': '5-1', 'month_sub_opens': {'month': '4-12', 'count': 9}}
    month_flow._note_month_sub_open(mem)
    assert _flow(mem)['month_sub_opens'] == {'month': '5-1', 'count': 1}


def _budget_mem(month='1-11'):
    return {'month': month, '_records': [], 'tick': 1,
            'month_sub_opens': {'month': month, 'count': month_flow.MONTH_SUB_OPEN_LIMIT}}


def _pad_buttons(actions):
    return [button for action in actions if action.get('type') == 'pad'
            for button in action.get('buttons') or []]


def test_over_budget_exits_through_the_month_end_row_not_b():
    from docich import hanjuku_policy as policy
    from docich.hanjuku_screen import parse
    from test_hanjuku_chart_bot import month_canvas

    mem = _budget_mem()
    screen = parse(month_canvas(163, on='しょうにん', month=11))
    actions = month_flow.month_step(screen, mem)
    assert actions != [policy.pad('b')]
    assert 'b' not in _pad_buttons(actions)
    assert actions[-1] == policy.pad('a')
    assert mem['month_exit'] is True
    assert any(r['decision'] == 'month_sub_deferred_sortie' for r in mem['_records'])


def test_over_budget_already_on_the_exit_row_confirms_once():
    from docich import hanjuku_policy as policy
    from docich.hanjuku_screen import parse
    from test_hanjuku_chart_bot import month_canvas

    mem = _budget_mem()
    screen = parse(month_canvas(163, on='も〜おしまい!', month=11))
    assert month_flow.month_step(screen, mem) == [policy.pad('a')]
    assert mem['month_exit'] is True


def test_over_budget_blind_navigation_positions_then_confirms_the_exit_row():
    from docich import hanjuku_policy as policy
    from docich.hanjuku_screen import parse
    from test_hanjuku_chart_bot import Canvas, MONTH_GRID

    def hint_menu(on=None):
        c = Canvas()
        c.text(48, 15, '1ねん 11のつき 163G')
        for label, (x, y) in MONTH_GRID.items():
            c.text(x, y, label)
        c.text(176, 199, 'じゅうじキー')
        if on is None:
            c.hand(180, 191)
        else:
            x, y = MONTH_GRID[on]
            c.hand(x - 22, y - 6)
        return parse(c.frame())

    mem = _budget_mem()
    mem['month_nav'] = {'cancel_sent': True}
    actions = month_flow.month_step(hint_menu(), mem)
    buttons = _pad_buttons(actions)
    assert buttons == ['up'] * 4 + ['right'] + ['down'] * 3
    assert 'a' not in buttons and 'b' not in buttons
    assert mem['month_blind_nav']['label'] == 'も〜おしまい!'

    confirmed = month_flow.month_step(hint_menu(on='も〜おしまい!'), mem)
    assert confirmed == [policy.pad('a')]
    assert mem['month_exit'] is True
    assert any(r['decision'] == 'month_blind_nav_confirmed' for r in mem['_records'])


def test_recruit_goodbye_foreground_is_closed_before_the_overbudget_exit():
    from docich import hanjuku_policy as policy
    from docich.hanjuku_screen import parse
    from test_hanjuku_chart_bot import Canvas, MONTH_GRID

    c = Canvas()
    c.text(48, 15, '1ねん 11のつき 163G')
    for label, (x, y) in MONTH_GRID.items():
        c.text(x, y, label)
    c.text(24, 183, month_flow.RECRUIT_GOODBYE)
    screen = parse(c.frame())
    mem = _budget_mem()
    assert month_flow.month_step(screen, mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'month_recruit_goodbye'
    assert not mem.get('month_exit')
