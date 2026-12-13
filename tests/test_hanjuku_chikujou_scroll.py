"""Four-row windows must not limit monthly building to four holdings."""
from pathlib import Path
from dataclasses import replace

import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse
from test_hanjuku_multi_chikujou import castles, memory, month, open_build, quote, result
from docich.hanjuku.state.regions import flow as _flow, world as _world

NAMES = ('アルマムーン', 'ナキューメラ', 'キカンドン', 'ジョンリギ', 'ゴーメン', 'スペンソニア')
FRAME = Path(__file__).parent / 'fixtures/hanjuku/g684-chikujou-four-rows.png'


def holdings(names=NAMES, **shop):
    mem = memory(**shop)
    mem['captured'] = list(names[1:])
    _world(mem)['garrison'] = {c: ['どうし' if i == 0 else 'ゼウス'] for i, c in enumerate(names)}
    return mem


def test_native_first_page_scrolls_when_its_four_castles_were_tried():
    frame = read_png(FRAME)
    assert frame.digest() == '3badd632b656aed835037aaa629c48200870f4853278f6300f90eed47a2c07d9'
    screen = parse(frame)
    mem = holdings(key='3-9')
    mem['month'] = '3-9'
    sub = _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '3-9', 'chikujou_version': 2,
                              'rows_tried': list(NAMES[:4]), 'presses': 0, 'left_menu': True}
    assert policy.month_sub_step(screen, mem) == [policy.pad('down')]
    assert not sub.get('chosen') and not sub.get('declined')
    assert mem['_records'][-1]['decision'] == 'chikujou_scroll'
    assert mem['_records'][-1]['observed_metric']['visible'] == list(NAMES[:4])


@pytest.mark.parametrize('chapter,names', [(1, NAMES[:5]), (1, NAMES),
                                          (5, policy.chart.CASTLE_NAMES[5][:-1])])
def test_all_holdings_receive_distinct_receipts_through_a_four_row_window(chapter, names):
    mem = holdings(names)
    mem['chapter'] = chapter
    gold = 200
    for _ in names:
        sub = open_build(mem, gold)
        index = offset = 0
        for _ in range(20):
            visible = names[offset:offset + 4]
            screen = castles(on=names[index], names=visible)
            action = policy.month_sub_step(screen, mem)
            if action == [policy.pad('a')]:
                break
            assert action in ([policy.pad('down')], [policy.pad('up')])
            index = max(0, min(len(names) - 1, index + (1 if action == [policy.pad('down')] else -1)))
            offset = max(min(offset, index), index - 3)
        else:
            pytest.fail('No observed castle selected within one traversal')
        chosen = sub['chosen']
        assert chosen == names[index]
        assert chosen not in mem['shop'].get('chikujou_tried', [])
        assert policy.month_sub_step(quote(chosen, gold, 5), mem) == [policy.pad('a')]
        assert policy.month_sub_step(result(chosen), mem) == [policy.pad('a')]
        assert policy.month_sub_step(screen, mem) == [policy.pad('b')]
        gold -= 5
        assert policy._finish_month_sub(month(gold), mem, mem['shop']) is True
    upgrades = mem['shop']['chikujou_upgrades']
    assert {u['castle'] for u in upgrades} == set(names)
    assert len(upgrades) == len(names) and mem['shop']['chikujou'] == 'done'
    assert all(u['gold_before'] - u['gold_after'] == u['cost'] == 5 for u in upgrades)
    assert any(r['decision'] == 'chikujou_scroll' for r in mem['_records'])


def test_a_catalog_end_requires_the_extreme_buildable_row_and_cursor():
    labels = policy._chikujou_name_labels(1)
    values = list(labels.values())
    rows = [(16, 39 + i * 16, values[i]) for i in range(4)]
    assert policy._chikujou_catalog_end(labels, rows, rows[0], 'up')
    assert not policy._chikujou_catalog_end(labels, rows, rows[0], 'down')
    interior = [(16, 39 + i * 16, values[i + 1]) for i in range(4)]
    assert not policy._chikujou_catalog_end(labels, interior, interior[-1], 'down')
    bottom = [(16, 39 + i * 16, values[-5 + i]) for i in range(4)]
    assert bottom[-1][2] == values[-2]  # the final catalog row is the boss site, not a build row
    assert policy._chikujou_catalog_end(labels, bottom, bottom[-1], 'down')
    assert not policy._chikujou_catalog_end(labels, bottom, bottom[0], 'down')
    boss_bottom = [(16, 39 + i * 16, values[-4 + i]) for i in range(4)]
    assert boss_bottom[-1][2] == values[-1]
    assert not policy._chikujou_catalog_end(labels, boss_bottom, boss_bottom[-1], 'down')


def test_catalog_end_uses_the_owned_member_range_not_the_full_catalog():
    # docich#5993: the owned-only build list can end before the chapter
    # catalog's last ordinary castle (chapter 8's ひめじ may be unowned).
    labels = policy._chikujou_name_labels(8)
    values = list(labels.values())
    members = values[3:8]
    top = [(16, 39 + i * 16, members[i]) for i in range(4)]
    bottom = [(16, 39 + i * 16, members[1 + i]) for i in range(4)]
    assert policy._chikujou_catalog_end(labels, top, top[0], 'up') is False
    assert policy._chikujou_catalog_end(labels, top, top[0], 'up', members=members)
    assert policy._chikujou_catalog_end(labels, bottom, bottom[-1], 'down') is False
    assert policy._chikujou_catalog_end(labels, bottom, bottom[-1], 'down', members=members)
    assert not policy._chikujou_catalog_end(labels, bottom, bottom[0], 'down', members=members)


def test_an_interior_candidate_in_a_noncontiguous_window_gets_a_direction():
    labels = policy._chikujou_name_labels(12)
    rows = [(16, 39 + i * 16, name) for i, name in enumerate(
        ('ワフェルダ', 'ブラックランド', 'ユーフォニア', 'アトランテ'))]
    assert policy._chikujou_scan_direction(labels, rows, ('バラタリア',), None) == 'up'
    assert policy._chikujou_scan_direction(labels, rows, ('ラグナグ',), None) == 'down'
    assert policy._chikujou_scan_direction(labels, rows, ('バラタリア', 'ラグナグ'), None) == 'down'
    assert policy._chikujou_scan_direction(labels, rows, ('バラタリア', 'ラグナグ'), 'up') == 'up'


def test_a_noncontiguous_window_does_not_reverse_away_from_an_interior_candidate():
    names = policy.chart.CASTLE_NAMES[12][:-2]  # through ファンゴル; ディランダ was not a holding here
    mem = holdings(names=names)
    mem['chapter'] = 12
    sub = open_build(mem)
    sub['rows_tried'] = ['アトランテ', 'アファニア', 'アルマムーン', 'ファンゴル',
                         'ブラックランド', 'ヘリオポリス', 'ユーフォニア', 'ワフェルダ']
    first = castles(on='アトランテ', names=('ワフェルダ', 'ブラックランド', 'ユーフォニア', 'アトランテ'))
    assert policy.month_sub_step(first, mem) == [policy.pad('down')]
    # The next observed window makes both hidden candidates catalog-above.
    # Once a press committed the scan, that catalog reclassification must not
    # reverse the direction before a physical end probe (docich#5803).
    second = castles(on='ヘリオポリス', names=('ユーフォニア', 'アトランテ', 'アファニア', 'ヘリオポリス'))
    assert policy.month_sub_step(second, mem) == [policy.pad('down')]
    third = castles(on='ラグナグ', names=('アトランテ', 'アファニア', 'ヘリオポリス', 'ラグナグ'))
    assert policy.month_sub_step(third, mem) == [policy.pad('a')]
    assert sub['chosen'] == 'ラグナグ'


def test_the_scan_moves_up_toward_untried_rows_above_the_window():
    mem = holdings()
    sub = open_build(mem)
    visible = [NAMES[1], NAMES[3], NAMES[4], NAMES[5]]  # canonical ch1 rows 2-5
    sub['rows_tried'] = list(visible)                  # アルマムーン/キカンドン are still untried
    screen = castles(on=NAMES[5], names=visible)
    assert policy.month_sub_step(screen, mem) == [policy.pad('up')]
    record = mem['_records'][-1]
    assert record['decision'] == 'chikujou_scroll'
    assert record['month'] == '1-7'
    assert record['observed_metric']['action'] == 'up'
    assert not sub.get('aborted')


def test_ignored_scroll_inputs_reverse_and_wait_without_confirming_hidden_castles():
    mem = holdings()
    sub = open_build(mem)
    sub['rows_tried'] = list(NAMES[:4])
    screen = castles(on=NAMES[3], names=NAMES[:4])
    for _ in range(policy.MENU_NAV_PRESS_LIMIT):
        assert policy.month_sub_step(screen, mem) == [policy.pad('down')]
    for _ in range(policy.MENU_NAV_PRESS_LIMIT):
        assert policy.month_sub_step(screen, mem) == [policy.pad('up')]
    assert policy.month_sub_step(screen, mem) == []
    assert policy.month_sub_step(screen, mem) == []
    assert policy.month_sub_step(screen, mem) == [policy.pad('down')]
    assert not sub.get('aborted') and not sub.get('chosen') and not sub.get('confirm_sent')
    assert sub['rows_tried'] == list(NAMES[:4])
    assert any(r['decision'] == 'chikujou_scroll_stalled' for r in mem['_records'])
    assert not mem['shop'].get('chikujou_upgrades')


@pytest.mark.parametrize('bad', ['hand', 'row', 'layout', 'duplicate'])
def test_unread_or_ambiguous_list_never_scrolls_or_confirms(bad):
    mem = holdings()
    sub = open_build(mem)
    sub['rows_tried'] = list(NAMES[:4])
    screen = castles(names=NAMES[:4])
    if bad == 'hand':
        screen.hand = None
    elif bad == 'row':
        screen.lines.pop()
    elif bad == 'layout':
        screen.lines[-1] = replace(screen.lines[-1], y=screen.lines[-1].y + 8)
    else:
        screen.lines[-1] = screen.lines[0]
    for _ in range(policy.CHIKUJOU_WAIT_LIMIT - 1):
        assert policy.month_sub_step(screen, mem) == []
    assert policy.month_sub_step(screen, mem) == [policy.pad('b')]
    assert sub['aborted'] and not sub.get('chosen')


def test_a_wrapping_list_has_a_total_scroll_bound_even_when_the_hand_moves():
    mem = holdings()
    sub = open_build(mem)
    sub['rows_tried'] = list(NAMES[:4])
    limit = len(policy.chart.CASTLE_NAMES[1]) + 4
    for i in range(limit):
        assert policy.month_sub_step(castles(on=NAMES[i % 4], names=NAMES[:4]), mem) == [policy.pad('down')]
    assert policy.month_sub_step(castles(names=NAMES[:4]), mem) == [policy.pad('b')]
    assert sub['aborted'] and not sub.get('chosen')
    # The hold record is followed by the chikujou_unseen evidence record
    # (docich#5993: the unseen-candidate ledger note is part of the hold
    # handling), so locate the hold record instead of assuming it is last.
    held = [r for r in mem['_records'] if r['decision'] == 'chikujou_held'][-1]
    assert held['month'] == '1-7'
    assert held['deviation_reason'] == 'castle_scan_exhausted'
    hold = mem['shop']['chikujou_last_hold']
    assert hold['deviation_reason'] == 'castle_scan_exhausted'
    assert hold['month'] == '1-7'
    assert set(hold['unseen']) == {NAMES[4], NAMES[5]}
    ledger = _world(mem)['chikujou_unseen']
    assert {entry['castle'] for entry in ledger.values()} == {NAMES[4], NAMES[5]}
    assert all(entry['month'] == '1-7' for entry in ledger.values())
    assert any(r['decision'] == 'chikujou_unseen' for r in mem['_records'])


def test_unseen_candidates_leave_the_ledger_once_their_row_is_seen():
    from docich.hanjuku.flows import month as month_flow
    mem = holdings()
    sub = open_build(mem)
    state = {'seen_keys': [], 'presses': 36}
    month_flow._note_chikujou_unseen(mem, sub, list(NAMES), state)
    ledger = _world(mem)['chikujou_unseen']
    assert len(ledger) == len(NAMES)
    state['seen_keys'] = [policy._chikujou_castle_key(NAMES[0])]
    month_flow._note_chikujou_unseen(mem, sub, list(NAMES), state)
    ledger = _world(mem)['chikujou_unseen']
    assert policy._chikujou_castle_key(NAMES[0]) not in ledger
    assert len(ledger) == len(NAMES) - 1
    assert all(entry['count'] == 2 for entry in ledger.values())


def test_unseen_ledger_feeds_the_castle_status_survey():
    from docich.hanjuku.flows import house as house_flow
    mem = holdings()
    mem['captured'] = list(NAMES)
    _world(mem)['chikujou_unseen'] = {
        policy._chikujou_castle_key(NAMES[4]): {'castle': NAMES[4], 'count': 1}}
    sources = house_flow._unseen_castle_sources(mem)
    assert sources == [NAMES[4]]


def test_scrolled_selection_still_declines_a_quote_that_spends_reserved_wages():
    mem = holdings()
    sub = open_build(mem, 45)
    sub['rows_tried'] = list(NAMES[:4])
    assert policy.month_sub_step(castles(names=NAMES[:4]), mem) == [policy.pad('down')]
    assert policy.month_sub_step(castles(on=NAMES[4], names=NAMES[1:5]), mem) == [policy.pad('a')]
    assert sub['chosen'] == NAMES[4]
    assert policy.month_sub_step(quote(NAMES[4], 45, 18, on='いかんッ!'), mem) == [policy.pad('a')]
    assert sub['declined'] and not sub.get('confirm_sent')


def test_a_pending_launch_defers_the_castle_scroll():
    # owner 2026-11-27 (#5696/#5702): 出撃の開始から発射確認までの間は、
    # 築城一覧の探索を1回で打ち切って発射確認へ時間を回す。
    from docich.hanjuku.flows import month as month_flow
    frame = read_png(FRAME)
    screen = parse(frame)
    mem = holdings(key='3-9')
    mem['month'] = '3-9'
    step = 'A:3:M1'
    order = {'step': step, 'purpose': 'retake', 'source': 'ヘリオポリス',
             'target': 'ラグナグ', 'general': 'デュオニソス', 'cards': [], 'note': '奪還'}
    mem['sortie_launch_pending'] = step
    from docich.hanjuku.state.regions import plan as _plan_region
    _plan_region(mem)['chart_plan'] = {'orders': [order]}
    _plan_region(mem)['orders'] = {step: 'pending'}
    _plan_region(mem)['active'] = step
    sub = _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '3-9', 'chikujou_version': 2,
                              'rows_tried': list(NAMES[:4]), 'presses': 1, 'gold_before': 150,
                              'build_scroll': {'presses': 1}, 'left_menu': True}
    assert month_flow._chikujou_scroll(screen, mem, sub) == [policy.pad('b')]
    assert sub.get('declined') and sub.get('aborted')
    record = mem['_records'][-1]
    assert record['decision'] == 'chikujou_deferred_sortie'
    assert record['observed_metric']['step'] == 'A:3:M1'

    # 出撃への譲渡は同月の築城を終端にしない。月メニューへ戻った精算で check に残り、
    # 次の月メニュー巡回で一覧を開き直せる。
    assert policy._finish_month_sub(month(150), mem, mem['shop']) is True
    assert mem['shop']['chikujou'] == 'check'
    assert policy._month_chikujou(month(150), mem, mem['shop']) == [policy.pad('a')]


def test_a_settled_sortie_retry_does_not_defer_the_castle_scroll():
    from docich.hanjuku.flows import month as month_flow
    frame = read_png(FRAME)
    screen = parse(frame)
    mem = holdings(key='3-9')
    mem['month'] = '3-9'
    mem['tick'] = 1000
    step = 'A:3:M1'
    order = {'step': step, 'purpose': 'retake', 'source': 'ヘリオポリス',
             'target': 'ラグナグ', 'general': 'デュオニソス', 'cards': [], 'note': '奪還'}
    mem['sortie_launch_pending'] = step
    from docich.hanjuku.state.regions import plan as _plan_region
    _plan_region(mem)['chart_plan'] = {'orders': [order]}
    _plan_region(mem)['orders'] = {step: 'pending'}
    _world(mem)['launched_orders'] = {step: dict(order)}
    _flow(mem)['sortie_attempt'] = {'step': step, 'target_seen': True,
                                    'confirmation_tick': 800, 'interrupted': True}
    _flow(mem)['launch_probe'] = {step: {'general': order['general'], 'source': order['source'],
                                         'target': order['target'], 'reads': 1,
                                         'confirmation_tick': 800}}
    sub = _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '3-9', 'chikujou_version': 2,
                              'rows_tried': list(NAMES[:4]), 'presses': 1,
                              'build_scroll': {'presses': 1}, 'left_menu': True}
    assert month_flow._chikujou_scroll(screen, mem, sub) == [policy.pad('down')]
    assert not sub.get('declined') and not sub.get('aborted')
    assert not any(r['decision'] == 'chikujou_deferred_sortie' for r in mem.get('_records') or [])
    assert 'sortie_launch_pending' not in mem
    assert step not in (_flow(mem).get('launch_probe') or {})


def test_without_a_pending_launch_the_scroll_continues():
    from docich.hanjuku.flows import month as month_flow
    frame = read_png(FRAME)
    screen = parse(frame)
    mem = holdings(key='3-9')
    mem['month'] = '3-9'
    sub = _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '3-9', 'chikujou_version': 2,
                              'rows_tried': list(NAMES[:4]), 'presses': 1,
                              'left_menu': True}
    assert month_flow._chikujou_scroll(screen, mem, sub) == [policy.pad('down')]
    assert not sub.get('declined')


def test_the_deferral_count_is_bounded_per_month(monkeypatch):
    # owner 2026-11-27 (#5733): 出撃の多い月に毎回築城を譲ると「築城可能なまま月一終了」
    # になるため、月内の打ち切り回数に上限を置く。
    from docich.hanjuku.flows import month as month_flow
    monkeypatch.setattr(month_flow, 'active_sortie_launch_priority', lambda mem: 'A:3:M1')
    frame = read_png(FRAME)
    screen = parse(frame)
    mem = holdings(key='3-9')
    mem['month'] = '3-9'
    sub = _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '3-9', 'chikujou_version': 2,
                              'rows_tried': list(NAMES[:4]), 'presses': 1, 'gold_before': 150,
                              'build_scroll': {'presses': 1}, 'left_menu': True}
    for _ in range(month_flow.CHIKUJOU_DEFER_LIMIT):
        assert month_flow._chikujou_scroll(screen, mem, sub) == [policy.pad('b')]
        assert policy._finish_month_sub(month(150), mem, mem['shop']) is True
        assert mem['shop']['chikujou'] == 'check'
        assert policy._month_chikujou(month(150), mem, mem['shop']) == [policy.pad('a')]
        sub = _flow(mem)['month_sub']
        sub['build_scroll'] = {'presses': 1}
    # 上限に達したら、発射待ちでも通常の探索へ戻る
    assert month_flow._chikujou_scroll(screen, mem, sub) == [policy.pad('down')]
    assert mem['chikujou_defer']['count'] == month_flow.CHIKUJOU_DEFER_LIMIT


def test_month_sub_abort_keeps_the_castle_scan_state():
    # docich#6234: 月一終了時の month_sub_abort が築城走査の内部状態を残し、
    # 方向振動とラベル照合落ちを次回の診断で切り分けられるようにする。
    mem = holdings()
    sub = open_build(mem)
    sub['rows_tried'] = list(NAMES[:4])
    sub['build_scroll'] = {'schema': 3, 'direction': 'down', 'mode': 'scan',
                           'presses': 51, 'same': 0, 'since_new_row': 7,
                           'input_episodes': 0, 'wait': 0,
                           'end_down': False, 'end_up': True,
                           'catalog_unreliable': True,
                           'seen_keys': [policy._chikujou_castle_key(NAMES[0])],
                           'seen': [NAMES[0]]}
    sub['presses'] = policy.CHIKUJOU_SUB_LIMIT
    assert policy.month_sub_step(castles(on=NAMES[3], names=NAMES[:4]), mem) == [policy.pad('b')]
    assert sub['aborted']
    record = [r for r in mem['_records'] if r['decision'] == 'month_sub_abort'][-1]
    metric = record['observed_metric']
    assert metric['text']
    scroll = metric['build_scroll']
    assert scroll['direction'] == 'down'
    assert scroll['mode'] == 'scan'
    assert scroll['presses'] == 51
    assert scroll['since_new_row'] == 7
    assert scroll['end_up'] is True and scroll['end_down'] is False
    assert scroll['catalog_unreliable'] is True
    assert scroll['seen_keys'] == [policy._chikujou_castle_key(NAMES[0])]
    assert scroll['seen'] == [NAMES[0]]


def test_month_sub_abort_records_an_absent_castle_scan_state():
    # 走査が一度も走っていない（build_scroll 未作成）abort でも記録は落ちない。
    mem = holdings()
    sub = open_build(mem)
    sub['rows_tried'] = list(NAMES[:4])
    sub['presses'] = policy.CHIKUJOU_SUB_LIMIT
    assert policy.month_sub_step(castles(on=NAMES[3], names=NAMES[:4]), mem) == [policy.pad('b')]
    assert sub['aborted']
    record = [r for r in mem['_records'] if r['decision'] == 'month_sub_abort'][-1]
    assert record['observed_metric']['build_scroll'] is None
